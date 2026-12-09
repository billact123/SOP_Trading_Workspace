"""币安普通美股现货（equity_spot · tokenize=false）极小额实单闭环验证工具（步骤 3B-2）。

安全红线：
1. 硬上限保护：单次名义金额严格限制在 [6.0, 25.0] USDC（默认 10.0 USDC），绝不放大仓位。
2. 必须显式传入 --confirm-live 才发起实单；未传时仅做只读余额与盘口预检。
3. 全程不触碰生产数据库 sop_bot.db，不发 Telegram 通知。
4. 全程 try...finally 兜底：若中途报错，自动卖出残留测试股数并打印钱包状态。

用法：
  python -m bot.verify_equity_spot_micro --symbol QQQUSDT --notional 10 --confirm-live
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any, Dict, List

from bot.core.portfolio import floor_to_step
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.runner import load_configs

MIN_MICRO_NOTIONAL = 6.0
MAX_MICRO_NOTIONAL = 25.0


def validate_micro_notional(notional: float) -> float:
    val = float(notional)
    if val < MIN_MICRO_NOTIONAL or val > MAX_MICRO_NOTIONAL:
        raise RuntimeError(
            f"安全拦截：极小额实单验证金额必须在 [{MIN_MICRO_NOTIONAL}, {MAX_MICRO_NOTIONAL}] USDC 之间，拒绝 {val}！"
        )
    return val


def _dump_wallets(adapter: BinanceEquitySpotAdapter, label: str) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    for path in ("/sapi/v1/asset/get-funding-asset", "/sapi/v3/asset/getUserAsset"):
        try:
            rows = adapter._signed_request("POST", path)
            nz = [
                {
                    "asset": r.get("asset"),
                    "free": r.get("free"),
                    "locked": r.get("locked"),
                }
                for r in (rows if isinstance(rows, list) else [])
                if isinstance(r, dict)
                and (float(r.get("free", 0.0) or 0.0) + float(r.get("locked", 0.0) or 0.0)) > 1e-8
            ]
            out[path] = nz
        except Exception as exc:
            out[path] = [{"error": str(exc)}]
    print(f"[{label}] 钱包非零资产明细: {json.dumps(out, ensure_ascii=False)}", flush=True)
    return out


def _dump_order_detail(adapter: BinanceEquitySpotAdapter, order_id: str, label: str) -> None:
    if not order_id:
        return
    try:
        raw = adapter._signed_request("GET", "/sapi/v1/equity/order/detail", {"orderId": order_id})
        print(f"[{label}] 原始订单详情 JSON: {json.dumps(raw, ensure_ascii=False)}", flush=True)
    except Exception as exc:
        hist_row = adapter._lookup_order_in_history(order_id)
        if hist_row:
            print(f"[{label}] 回退订单历史 JSON: {json.dumps(hist_row, ensure_ascii=False)}", flush=True)
        else:
            print(f"[{label}] 查询原始订单详情异常: {exc}", flush=True)


def run_micro_verification(
    symbol: str = "QQQUSDT",
    notional: float = 10.0,
    confirm_live: bool = False,
    sell_existing: bool = False,
) -> None:
    target_notional = validate_micro_notional(notional)
    settings, _, universe = load_configs()
    net = settings.get("network", {})
    api_key = os.getenv("BINANCE_API_KEY", "").strip()
    api_secret = os.getenv("BINANCE_API_SECRET", "").strip()
    if not api_key or not api_secret:
        raise RuntimeError("缺少 BINANCE_API_KEY 或 BINANCE_API_SECRET 环境变量。")

    adapter = BinanceEquitySpotAdapter(
        universe=universe,
        api_key=api_key,
        api_secret=api_secret,
        proxy_url=net.get("proxy_url", ""),
        tokenize=False,
    )

    sym = symbol.upper()
    print(f"=== [步骤 1/5] 前置余额、规格与实时盘口核验 ({sym}, 目标 {target_notional:.2f} USDC) ===", flush=True)
    specs = adapter.get_contract_specs([sym])
    if sym not in specs:
        raise RuntimeError(f"美股现货未找到合约规格: {sym}")
    spec = specs[sym]
    bid1, ask1 = adapter.get_book_ticker(sym)
    print(f"盘口报价: bid={bid1:.4f}, ask={ask1:.4f}, 点差={(ask1 - bid1) / max(bid1, 1e-9) * 100:.4f}%", flush=True)
    _dump_wallets(adapter, "买入前")
    snap_before = adapter.get_account_snapshot()
    pos_before = adapter.get_exchange_positions()
    print(f"买入前净值快照: {snap_before}", flush=True)
    print(f"买入前已识别美股持仓: {pos_before}", flush=True)

    if not confirm_live:
        print("ℹ️ 当前为只读预检模式（未传 --confirm-live），未发送任何实盘订单。", flush=True)
        return

    if sell_existing:
        if sym not in pos_before or abs(float(pos_before[sym].get("qty", 0.0))) <= 1e-8:
            raise RuntimeError(f"未在账户检测到 {sym} 存量持仓，无需卖出。")
        sell_qty = float(pos_before[sym]["qty"])
        if sell_qty * bid1 > MAX_MICRO_NOTIONAL * 1.2:
            raise RuntimeError(
                f"安全拦截：存量持仓市值 ({sell_qty * bid1:.2f} USDC) 超过极小额上限，拒绝自动卖出！"
            )
        print(f"\n=== [步骤 4/5] 保护性卖出存量测试股数 ({sym}, qty={sell_qty:.9f}) ===", flush=True)
        res_close = adapter.close_position_protective(
            symbol=sym,
            pos_qty=sell_qty,
            spec=spec,
            exit_slippage_pct=0.005,
        )
        print(f"卖出结果: {res_close}", flush=True)
        _dump_order_detail(adapter, res_close.order_id, "卖出单")
        if not res_close.success or res_close.filled_qty <= 0:
            raise RuntimeError(f"保护性卖出未成交: {res_close}")

        print("\n=== [步骤 5/5] 卖出后 T+1 未结算资金 & 零残留校验 ===", flush=True)
        time.sleep(2.0)
        try:
            raw_unsettled = adapter._signed_request("GET", "/sapi/v1/equity/unsettled-balance")
            print(f"[卖出后] 原始 unsettled-balance JSON: {json.dumps(raw_unsettled, ensure_ascii=False)}", flush=True)
        except Exception as exc:
            print(f"[卖出后] 查询 unsettled-balance 异常: {exc}", flush=True)
        _dump_wallets(adapter, "卖出后")
        pos_final = adapter.get_exchange_positions()
        snap_final = adapter.get_account_snapshot()
        print(f"最终识别到的美股持仓: {pos_final}", flush=True)
        print(f"最终净值快照: {snap_final}", flush=True)
        print(
            f"\n🎉 3B-2 美股现货极小额卖出闭环完成！卖出前净值={snap_before.total_margin_balance:.4f} -> 最终净值={snap_final.total_margin_balance:.4f}",
            flush=True,
        )
        return

    if sym in pos_before and abs(float(pos_before[sym].get("qty", 0.0))) > 1e-8:
        raise RuntimeError(f"安全中止：当前账户已持有 {sym} ({pos_before[sym]['qty']})，请先清空后再做极小额测试。")
    if snap_before.available_balance < target_notional * 1.05:
        raise RuntimeError(
            f"可用稳定币余额不足：当前 {snap_before.available_balance:.2f}，需要至少 {target_notional * 1.05:.2f} USDC。"
        )

    buy_qty = floor_to_step(target_notional / ask1, spec.step_size)
    while buy_qty < spec.min_qty or buy_qty * ask1 < max(target_notional, spec.min_notional * 1.05):
        buy_qty = round(buy_qty + max(spec.step_size, 1e-6), 9)

    filled_buy_qty = 0.0
    try:
        print(f"\n=== [步骤 2/5] 发起极小额实单买入 ({sym}, qty={buy_qty:.6f}, 约 {buy_qty * ask1:.2f} USDC) ===", flush=True)
        res_open = adapter.open_position_with_protection(
            symbol=sym,
            engine="CORE",
            qty=buy_qty,
            initial_sl=round(ask1 * 0.95, 2),
            spec=spec,
            entry_slippage_pct=0.003,
            retry_slippage_pct=0.006,
        )
        print(f"买入结果: {res_open}", flush=True)
        _dump_order_detail(adapter, res_open.order_id, "买入单")
        if not res_open.success or res_open.filled_qty <= 0:
            raise RuntimeError(f"极小额买入未成交: {res_open}")
        filled_buy_qty = res_open.filled_qty

        print("\n=== [步骤 3/5] 买入后钱包资产归属 & 持仓识别核验 ===", flush=True)
        time.sleep(2.0)
        _dump_wallets(adapter, "买入后")
        pos_after_buy = adapter.get_exchange_positions()
        snap_after_buy = adapter.get_account_snapshot()
        print(f"买入后识别到的美股持仓: {pos_after_buy}", flush=True)
        print(f"买入后净值快照: {snap_after_buy}", flush=True)

        sell_qty = filled_buy_qty
        if sym in pos_after_buy and float(pos_after_buy[sym].get("qty", 0.0)) > 0:
            sell_qty = min(sell_qty, float(pos_after_buy[sym]["qty"]))

        print(f"\n=== [步骤 4/5] 立即保护性卖出平仓 ({sym}, qty={sell_qty:.6f}) ===", flush=True)
        res_close = adapter.close_position_protective(
            symbol=sym,
            pos_qty=sell_qty,
            spec=spec,
            exit_slippage_pct=0.005,
        )
        print(f"卖出结果: {res_close}", flush=True)
        _dump_order_detail(adapter, res_close.order_id, "卖出单")
        if not res_close.success or res_close.filled_qty <= 0:
            raise RuntimeError(f"保护性卖出未成交: {res_close}")
        filled_buy_qty = max(0.0, filled_buy_qty - res_close.filled_qty)

        print("\n=== [步骤 5/5] 卖出后 T+1 未结算资金 & 零残留校验 ===", flush=True)
        time.sleep(2.0)
        try:
            raw_unsettled = adapter._signed_request("GET", "/sapi/v1/equity/unsettled-balance")
            print(f"[卖出后] 原始 unsettled-balance JSON: {json.dumps(raw_unsettled, ensure_ascii=False)}", flush=True)
        except Exception as exc:
            print(f"[卖出后] 查询 unsettled-balance 异常: {exc}", flush=True)
        _dump_wallets(adapter, "卖出后")
        pos_final = adapter.get_exchange_positions()
        snap_final = adapter.get_account_snapshot()
        print(f"最终识别到的美股持仓: {pos_final}", flush=True)
        print(f"最终净值快照: {snap_final}", flush=True)
        print(
            f"\n🎉 3B-2 美股现货极小额实单闭环完成！买入前净值={snap_before.total_margin_balance:.4f} -> 最终净值={snap_final.total_margin_balance:.4f}",
            flush=True,
        )
    finally:
        # 兜底清理：若中途异常且有残留股数，立即尝试卖出
        try:
            pos_chk = adapter.get_exchange_positions()
            rem = float(pos_chk.get(sym, {}).get("qty", 0.0) or 0.0)
            if rem >= spec.min_qty and rem * bid1 >= spec.min_notional:
                print(f"⚠️ 兜底清理残留持仓 {sym} qty={rem:.6f} ...", flush=True)
                adapter.close_position_protective(sym, rem, spec, exit_slippage_pct=0.01)
        except Exception as exc:
            print(f"⚠️ 兜底清理异常（请手动核查币安账户）: {exc}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="币安普通美股现货 极小额(6~25 USDC) 实单闭环验证")
    parser.add_argument("--symbol", type=str, default="QQQUSDT")
    parser.add_argument("--notional", type=float, default=10.0)
    parser.add_argument("--confirm-live", action="store_true", help="显式确认发起真实极小额买卖单")
    parser.add_argument("--sell-existing", action="store_true", help="仅卖出当前已持有的极小额测试股数并验收 T+1 未结算资金")
    args = parser.parse_args()
    try:
        run_micro_verification(
            symbol=args.symbol,
            notional=args.notional,
            confirm_live=args.confirm_live,
            sell_existing=args.sell_existing,
        )
    except Exception as exc:
        print(f"\n❌ 3B-2 美股现货极小额验证失败: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
