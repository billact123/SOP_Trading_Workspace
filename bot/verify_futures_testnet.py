"""币安 U 本位永续测试网（Demo Futures / Testnet）7 步全链路真单闭环验证工具。

安全红线：
1. 强制白名单校验 base_url，仅允许 demo-fapi.binance.com / testnet.binancefuture.com，严禁接触实盘 fapi.binance.com。
2. 仅读取独立环境变量 BINANCE_TESTNET_API_KEY / BINANCE_TESTNET_API_SECRET，绝不读取生产密钥。
3. 使用临时目录 SQLite 库与静默通知器，绝不污染生产数据库与生产 Telegram。
4. 全程 try...finally 兜底：若任意步骤异常，自动撤单并市价平掉残留测试仓位。

用法：
  BINANCE_TESTNET_API_KEY=xxx BINANCE_TESTNET_API_SECRET=yyy \
    python -m bot.verify_futures_testnet --symbol BTCUSDT --notional 150
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Tuple

from bot.core.models import PositionRecord
from bot.core.portfolio import floor_to_step
from bot.crypto_runner import CryptoBotEngine
from bot.exchange.binance_futures import BinanceFuturesAdapter
from bot.notify.telegram_bot import TelegramNotifier
from bot.storage.state_db import StateDB

ALLOWED_TESTNET_URLS = {
    "https://demo-fapi.binance.com",
    "https://testnet.binancefuture.com",
}


def validate_testnet_url(url: str) -> str:
    clean = str(url or "").strip().rstrip("/")
    if clean not in ALLOWED_TESTNET_URLS:
        raise RuntimeError(
            f"安全拦截：拒绝非测试网地址 '{clean}'！仅允许 {sorted(ALLOWED_TESTNET_URLS)}"
        )
    return clean


def _compute_test_qty(price: float, target_notional: float, step_size: float, min_qty: float, min_notional: float) -> float:
    req_notional = max(float(target_notional), float(min_notional) * 1.10, 110.0)
    raw_qty = req_notional / max(price, 1e-9)
    qty = floor_to_step(raw_qty, step_size)
    while qty < min_qty or qty * price < max(min_notional * 1.05, 105.0):
        qty = round(qty + step_size, 10)
    return qty


def run_testnet_verification(
    api_key: str,
    api_secret: str,
    base_url: str = "https://demo-fapi.binance.com",
    symbol: str = "BTCUSDT",
    notional: float = 150.0,
    proxy_url: str = "",
) -> List[Tuple[str, bool, str]]:
    safe_url = validate_testnet_url(base_url)
    if not api_key or not api_secret:
        raise RuntimeError("请先通过环境变量 BINANCE_TESTNET_API_KEY 与 BINANCE_TESTNET_API_SECRET 传入测试网密钥。")

    adapter = BinanceFuturesAdapter(
        api_key=api_key,
        api_secret=api_secret,
        proxy_url=proxy_url,
        base_url=safe_url,
        use_algo_conditional=True,
    )
    results: List[Tuple[str, bool, str]] = []

    # 1) 连通性与账号快照
    offset_ms = adapter.sync_server_time()
    specs = adapter.get_contract_specs([symbol])
    if symbol not in specs:
        raise RuntimeError(f"测试网未找到合约规格: {symbol}")
    spec = specs[symbol]
    acc = adapter.get_account_snapshot()
    if acc.total_margin_balance <= 0:
        raise RuntimeError(f"测试网可用保证金余额不足: {acc.total_margin_balance}")
    results.append(
        (
            "1. 连通性与账户快照",
            True,
            f"url={safe_url}, 时间偏移={offset_ms}ms, 模拟余额={acc.total_margin_balance:.2f} USDT",
        )
    )

    # 2) 杠杆、全仓与洁净持仓前提检查
    existing_pos = adapter.get_exchange_positions()
    if symbol in existing_pos and abs(float(existing_pos[symbol].get("qty", 0.0))) > 0:
        raise RuntimeError(
            f"安全中止：测试网 {symbol} 已有存量持仓 ({existing_pos[symbol]['qty']})，请先手动平仓或改用 --symbol ETHUSDT。"
        )
    adapter.ensure_account_settings(symbol, leverage=5, margin_type="CROSSED")
    results.append(("2. 杠杆与全仓初始化", True, f"{symbol} 单向持仓 + 5x 全仓就绪"))

    try:
        # 3) 做多 V6 开仓 + E1 newOrderRespType=RESULT + Algo SL/TP 挂单
        last_px = adapter.get_last_price(symbol)
        qty = _compute_test_qty(last_px, notional, spec.step_size, spec.min_qty, spec.min_notional)
        init_sl_long = last_px * 0.97
        res_open = adapter.open_position_with_protection(
            symbol=symbol,
            engine="V6",
            qty=qty,
            initial_sl=init_sl_long,
            spec=spec,
            entry_slippage_pct=0.003,
            retry_slippage_pct=0.005,
            pull_tp_r=1.15,
            sl_working_type="CONTRACT_PRICE",
            sl_price_protect=True,
            direction=1,
        )
        if not res_open.success or res_open.filled_qty <= 0 or res_open.avg_price <= 0:
            raise RuntimeError(f"做多 V6 开仓失败或未返回真实成交: {res_open}")
        if not res_open.sl_order_id.startswith("ALGO:") or not res_open.tp_order_id.startswith("ALGO:"):
            raise RuntimeError(f"未返回预期 ALGO 止损/止盈单号: sl={res_open.sl_order_id}, tp={res_open.tp_order_id}")

        time.sleep(1.0)
        open_orders = adapter.get_open_orders(symbol)
        sl_orders = [o for o in open_orders if o.get("type") in ("STOP_MARKET", "STOP")]
        tp_orders = [o for o in open_orders if o.get("type") in ("TAKE_PROFIT_MARKET", "TAKE_PROFIT")]
        if not sl_orders or not tp_orders:
            raise RuntimeError(f"开仓后未在 openAlgoOrders 查到完整 SL/TP: open_orders={open_orders}")
        results.append(
            (
                "3. 做多 V6 开仓 + E1 RESULT + Algo SL/TP",
                True,
                f"qty={res_open.filled_qty}, avg={res_open.avg_price:.2f}, SL={res_open.sl_order_id}, TP={res_open.tp_order_id}",
            )
        )

        # 4) 原子移动止损（先挂新 Algo SL 再撤旧 Algo SL）
        new_sl_long = res_open.avg_price * 0.975
        res_trail = adapter.replace_stop_loss_atomic(
            symbol=symbol,
            pos_qty=res_open.filled_qty,
            old_sl_order_id=res_open.sl_order_id,
            new_sl=new_sl_long,
            spec=spec,
            sl_working_type="CONTRACT_PRICE",
            sl_price_protect=True,
            direction=1,
        )
        if not res_trail.success or not res_trail.sl_order_id or res_trail.sl_order_id == res_open.sl_order_id:
            raise RuntimeError(f"原子移动止损失败: {res_trail}")
        time.sleep(1.0)
        open_orders_after_trail = adapter.get_open_orders(symbol)
        sl_after_trail = [o for o in open_orders_after_trail if o.get("type") in ("STOP_MARKET", "STOP")]
        if len(sl_after_trail) != 1 or str(sl_after_trail[0].get("orderId")) != res_trail.sl_order_id:
            raise RuntimeError(f"移损后活跃 SL 数量或单号不匹配: expected={res_trail.sl_order_id}, actual={sl_after_trail}")
        results.append(
            (
                "4. 原子移动止损（先挂新再撤旧）",
                True,
                f"旧SL={res_open.sl_order_id} -> 新SL={res_trail.sl_order_id} @ {new_sl_long:.2f}",
            )
        )

        # 5) E2 看门狗孤儿仓补损 + V6 漏止盈自动补挂
        with tempfile.TemporaryDirectory(prefix="sop_testnet_") as tmpdir:
            tmp_db = StateDB(Path(tmpdir) / "testnet.db")
            sd = max(1e-6, res_open.avg_price - init_sl_long)
            tp_px = res_open.avg_price + 1.15 * sd
            tmp_db.upsert_position(
                PositionRecord(
                    symbol=symbol,
                    cn_name=symbol,
                    engine="V6",
                    qty=res_open.filled_qty,
                    entry_price=res_open.avg_price,
                    initial_sl=init_sl_long,
                    cur_sl=new_sl_long,
                    tp_price=tp_px,
                    peak_fav=res_open.avg_price,
                    sl_order_id=res_trail.sl_order_id,
                    tp_order_id=res_open.tp_order_id,
                    entry_date=datetime.now(tz=timezone.utc).strftime("%Y-%m-%d"),
                    hold_days=0,
                    direction=1,
                )
            )
            # 刻意清空所有挂单，制造“无保护孤儿仓 + 缺失 V6 止盈”
            adapter.cancel_all_orders(symbol)
            time.sleep(1.0)
            if adapter.get_open_orders(symbol):
                raise RuntimeError("测试前置失败：cancel_all_orders 后仍有残留挂单")

            test_settings: Dict = {
                "runtime": {"mode": "live"},
                "execution": {
                    "sl_working_type": "CONTRACT_PRICE",
                    "sl_price_protect": True,
                    "v6_tp_r": 1.15,
                    "sl_slippage_alert_window": 30,
                    "sl_slippage_alert_pct": 0.003,
                },
                "risk": {
                    "risk_per_trade": 0.0143,
                    "max_dd_breaker_pct": 0.40,
                    "dd_warn_pct": 0.35,
                    "capital_cap_usdt": 0.0,
                },
                "capital_ledger": {"auto_sync_exchange_flows": False, "auto_sync_funding_fee": False},
            }
            engine = CryptoBotEngine(
                settings=test_settings,
                benchmark_symbol="BTCUSDT",
                cn_names={symbol: symbol},
                mode="live",
                db=tmp_db,
                broker=adapter,
                notifier=TelegramNotifier(bot_token="", chat_id=""),
            )
            wd_res = engine.run_watchdog()
            time.sleep(1.0)
            rescued_orders = adapter.get_open_orders(symbol)
            rescued_sl = [o for o in rescued_orders if o.get("type") in ("STOP_MARKET", "STOP")]
            rescued_tp = [o for o in rescued_orders if o.get("type") in ("TAKE_PROFIT_MARKET", "TAKE_PROFIT")]
            if not rescued_sl or not rescued_tp:
                raise RuntimeError(f"E2 看门狗未能补齐 SL/TP: wd={wd_res}, orders={rescued_orders}")
            results.append(
                (
                    "5. E2 看门狗孤儿补损 + V6 止盈补挂",
                    True,
                    f"自动补挂 SL={rescued_sl[0].get('orderId')} & TP={rescued_tp[0].get('orderId')}",
                )
            )

        # 6) 保护性平仓 + E3 userTrades 真实平仓成交均价校验
        since_ms = int(time.time() * 1000) - 60_000
        res_close = adapter.close_position_protective(
            symbol=symbol, pos_qty=res_open.filled_qty, spec=spec, exit_slippage_pct=0.003, direction=1
        )
        if not res_close.success or res_close.filled_qty <= 0:
            raise RuntimeError(f"做多保护性平仓失败: {res_close}")
        time.sleep(1.0)
        rem_pos = adapter.get_exchange_positions()
        if symbol in rem_pos and abs(float(rem_pos[symbol].get("qty", 0.0))) > 0:
            raise RuntimeError(f"平仓后测试网仍有残留多头持仓: {rem_pos[symbol]}")
        rem_orders = adapter.get_open_orders(symbol)
        if rem_orders:
            raise RuntimeError(f"平仓后测试网仍有残留挂单: {rem_orders}")
        exit_fill = adapter.get_recent_exit_fill(symbol, since_ms=since_ms, direction=1)
        if not exit_fill or float(exit_fill.get("avg_price", 0.0)) <= 0:
            raise RuntimeError(f"E3 userTrades 未能查询到真实平仓成交: {exit_fill}")
        results.append(
            (
                "6. 保护性平仓 + E3 userTrades 真实均价",
                True,
                f"平仓均价={exit_fill['avg_price']:.2f}, 数量={exit_fill['qty']}, 盈亏={exit_fill.get('realized_pnl', 0.0):.4f} USDT",
            )
        )

        # 7) 做空 DC40 开仓 + BUY STOP_MARKET 止损 + 平仓清理
        last_px2 = adapter.get_last_price(symbol)
        qty2 = _compute_test_qty(last_px2, notional, spec.step_size, spec.min_qty, spec.min_notional)
        init_sl_short = last_px2 * 1.03
        res_short = adapter.open_position_with_protection(
            symbol=symbol,
            engine="DC40",
            qty=qty2,
            initial_sl=init_sl_short,
            spec=spec,
            entry_slippage_pct=0.003,
            retry_slippage_pct=0.005,
            sl_working_type="CONTRACT_PRICE",
            sl_price_protect=True,
            direction=-1,
        )
        if not res_short.success or res_short.filled_qty <= 0 or not res_short.sl_order_id.startswith("ALGO:"):
            raise RuntimeError(f"做空 DC40 开仓失败: {res_short}")
        if res_short.tp_order_id:
            raise RuntimeError(f"DC40 不应挂固定止盈单，却返回: {res_short.tp_order_id}")
        time.sleep(1.0)
        short_orders = adapter.get_open_orders(symbol)
        buy_sl = [o for o in short_orders if o.get("type") in ("STOP_MARKET", "STOP") and o.get("side") == "BUY"]
        if not buy_sl:
            raise RuntimeError(f"做空后未查到 BUY STOP_MARKET 止损单: {short_orders}")
        res_close_s = adapter.close_position_protective(
            symbol=symbol, pos_qty=res_short.filled_qty, spec=spec, exit_slippage_pct=0.003, direction=-1
        )
        if not res_close_s.success:
            raise RuntimeError(f"做空平仓失败: {res_close_s}")
        time.sleep(1.0)
        final_pos = adapter.get_exchange_positions()
        final_orders = adapter.get_open_orders(symbol)
        if (symbol in final_pos and abs(float(final_pos[symbol].get("qty", 0.0))) > 0) or final_orders:
            raise RuntimeError(f"最终清理未归零: pos={final_pos.get(symbol)}, orders={final_orders}")
        results.append(
            (
                "7. 做空 DC40 开平仓与最终零残留校验",
                True,
                f"空单均价={res_short.avg_price:.2f}, SL={res_short.sl_order_id}, 最终持仓=0 & 挂单=0",
            )
        )
    finally:
        # 兜底清理：无论成功与否，确保测试网无残留测试挂单和仓位
        try:
            adapter.cancel_all_orders(symbol)
        except Exception:
            pass
        try:
            pos_map = adapter.get_exchange_positions()
            if symbol in pos_map:
                rem_amt = float(pos_map[symbol].get("qty", 0.0))
                if abs(rem_amt) > 0:
                    direction = 1 if rem_amt > 0 else -1
                    adapter._emergency_market_flatten(symbol, abs(rem_amt), spec, direction=direction)
        except Exception:
            pass

    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="币安 U 本位永续测试网 7 步全链路真单闭环验证")
    parser.add_argument(
        "--base-url",
        type=str,
        default=os.getenv("BINANCE_TESTNET_BASE_URL", "https://demo-fapi.binance.com"),
        help="测试网 API 基址（仅允许 demo-fapi.binance.com 或 testnet.binancefuture.com）",
    )
    parser.add_argument("--symbol", type=str, default="BTCUSDT")
    parser.add_argument("--notional", type=float, default=150.0)
    parser.add_argument("--proxy", type=str, default=os.getenv("HTTPS_PROXY", ""))
    args = parser.parse_args()

    api_key = os.getenv("BINANCE_TESTNET_API_KEY", "").strip()
    api_secret = os.getenv("BINANCE_TESTNET_API_SECRET", "").strip()

    try:
        rows = run_testnet_verification(
            api_key=api_key,
            api_secret=api_secret,
            base_url=args.base_url,
            symbol=args.symbol.upper(),
            notional=float(args.notional),
            proxy_url=args.proxy,
        )
    except Exception as exc:
        print(f"\n❌ 测试网实单闭环验证失败: {exc}", file=sys.stderr)
        sys.exit(1)

    print("\n================ 币安永续测试网 7 步全链路验收报告 ================")
    for name, ok, detail in rows:
        flag = "✅ PASS" if ok else "❌ FAIL"
        print(f"{flag} | {name} | {detail}")
    print("==================================================================")
    print(f"🎉 全部 {len(rows)}/{len(rows)} 项测试网真单闭环验收通过！")


if __name__ == "__main__":
    main()
