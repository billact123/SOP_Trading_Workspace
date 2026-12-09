"""SOP_Crypto_v7 1:1 历史对账单测 + 多空双向期货适配器 + 方案 B 进取档全额复利/滑点告警单测。"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

from bot.core.models import AccountSnapshot, ContractSpec, ExecutionResult, PositionRecord
from bot.core.strategy_crypto_v7 import (
    Bar4H,
    compute_crypto_order_plan,
    make_bar_4h,
    run_crypto_v7_backtest_parity,
)
from bot.crypto_runner import CryptoBotEngine
from bot.exchange.binance_futures import BinanceFuturesAdapter
from bot.exchange.paper_broker import PaperBrokerAdapter
from bot.notify.telegram_bot import TelegramNotifier
from bot.storage.state_db import StateDB

ROOT = Path(__file__).resolve().parents[2]
LONG_DIR = ROOT / "backtest" / "data" / "v6_longterm"
AUDIT_DIR = ROOT / "backtest" / "data" / "crypto_v8_audit"
CORE6 = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "LINKUSDT", "SUIUSDT"]


def _load_4h_csv(path: Path) -> List[Bar4H]:
    bars: List[Bar4H] = []
    with open(path, "r", encoding="utf-8") as f:
        rdr = csv.reader(f)
        next(rdr, None)
        for row in rdr:
            if len(row) < 7:
                continue
            bars.append(
                make_bar_4h(
                    int(row[0]), int(row[1]),
                    float(row[2]), float(row[3]), float(row[4]), float(row[5]), float(row[6]),
                )
            )
    return bars


def _load_funding_csv(path: Path) -> Tuple[List[int], List[float]]:
    ts: List[int] = []
    rs: List[float] = []
    with open(path, "r", encoding="utf-8") as f:
        rdr = csv.reader(f)
        next(rdr, None)
        for row in rdr:
            if len(row) < 2:
                continue
            ts.append(int(row[0]))
            rs.append(float(row[1]))
    return ts, rs


def test_crypto_v7_python_1to1_historical_parity():
    """验证 Python 版 SOP_Crypto_v7 与 C# 认证引擎在 5.3 年真实 8H 资金费 + 0.20% 滑点下 1:1 精确对齐。"""
    if not (LONG_DIR / "crypto_BTCUSDT_4h.csv").exists():
        pytest.skip("容器轻量镜像不含 backtest/ 历史大文件，跳过本地全历史对账")

    bars_by_sym = {s: _load_4h_csv(LONG_DIR / f"crypto_{s}_4h.csv") for s in CORE6}
    funding_by_sym = {s: _load_funding_csv(AUDIT_DIR / f"funding_{s}.csv") for s in CORE6}
    start_ms = int(datetime(2021, 8, 1, tzinfo=timezone.utc).timestamp() * 1000)
    end_ms = int(datetime(2026, 12, 4, tzinfo=timezone.utc).timestamp() * 1000)

    res = run_crypto_v7_backtest_parity(bars_by_sym, funding_by_sym, start_ms, end_ms)
    assert res["trades"] == 790
    assert abs(res["ret_pct"] - 407.48) < 0.5
    assert abs(res["max_dd_pct"] - 23.71) < 0.1


def test_binance_futures_short_open_tp_trail_and_emergency_flatten():
    """验证 BinanceFuturesAdapter 多空双向改造：做空开仓、BUY 止损、V6 止盈、空头下移止损与击穿平仓。"""
    adapter = BinanceFuturesAdapter(api_key="k", api_secret="s")
    spec = ContractSpec(
        symbol="ETHUSDT", status="TRADING", contract_type="PERPETUAL",
        tick_size=0.01, step_size=0.001, min_qty=0.001, min_notional=5.0,
    )
    calls: List[Tuple[str, str, Dict]] = []

    def fake_signed(method, path, params=None):
        p = dict(params or {})
        calls.append((method, path, p))
        if path == "/fapi/v1/order" and method == "POST":
            # 严格模拟真实币安 U 本位永续行为：未传 newOrderRespType=RESULT 时默认返回 ACK (executedQty=0)
            if p.get("newOrderRespType") != "RESULT":
                return {"orderId": f"OID_{len(calls)}", "status": "NEW", "executedQty": "0", "avgPrice": "0.00"}
            return {"orderId": f"OID_{len(calls)}", "status": "FILLED", "executedQty": p.get("quantity", "0"), "avgPrice": "3000.0"}
        if path == "/fapi/v1/algoOrder" and method == "POST":
            assert p.get("algoType") == "CONDITIONAL"
            assert len(str(p.get("clientAlgoId", ""))) <= 32
            return {"algoId": 9000 + len(calls), "algoStatus": "NEW"}
        if path == "/fapi/v1/algoOrder" and method == "DELETE":
            assert "symbol" not in p
            return {"algoId": p.get("algoId"), "code": 200}
        return {"ok": True}

    adapter._signed_request = fake_signed
    adapter.get_book_ticker = lambda sym: (3000.0, 3000.5)
    adapter.get_last_price = lambda sym: 2920.0

    # 1) 做空 V6 开仓：SELL 开仓 + Algo BUY STOP_MARKET 止损 + Algo BUY TAKE_PROFIT_MARKET 止盈
    res = adapter.open_position_with_protection(
        symbol="ETHUSDT", engine="V6", qty=1.0, initial_sl=3100.0, spec=spec,
        pull_tp_r=1.15, direction=-1,
    )
    assert res.success is True
    assert res.sl_order_id.startswith("ALGO:")
    assert res.tp_order_id.startswith("ALGO:")
    assert calls[0][1] == "/fapi/v1/order" and calls[0][2]["side"] == "SELL"
    assert calls[1][1] == "/fapi/v1/algoOrder" and calls[1][2]["side"] == "BUY" and calls[1][2]["type"] == "STOP_MARKET"
    assert calls[2][1] == "/fapi/v1/algoOrder" and calls[2][2]["side"] == "BUY" and calls[2][2]["type"] == "TAKE_PROFIT_MARKET"
    assert float(calls[2][2]["triggerPrice"]) == pytest.approx(2885.0, abs=0.05)

    # 2) 空头追踪止损正常下移（last_px=2920 < new_sl=3050）
    calls.clear()
    res_t = adapter.replace_stop_loss_atomic("ETHUSDT", 1.0, "ALGO:OLD_SL", 3050.0, spec, direction=-1)
    assert res_t.success is True
    assert res_t.action == "TRAIL_UPDATE"
    assert calls[0][1] == "/fapi/v1/algoOrder" and calls[0][2]["side"] == "BUY" and calls[0][2]["type"] == "STOP_MARKET"
    assert calls[1][0] == "DELETE" and calls[1][1] == "/fapi/v1/algoOrder" and calls[1][2]["algoId"] == "OLD_SL"

    # 3) 空头最新价已反弹击穿新止损（last_px=3060 >= 3050*0.999）→ 直接 BUY 平仓
    calls.clear()
    adapter.get_last_price = lambda sym: 3060.0
    res_b = adapter.replace_stop_loss_atomic("ETHUSDT", 1.0, "OLD_SL", 3050.0, spec, direction=-1)
    assert res_b.action == "TRAIL_BREACHED_CLOSE"
    assert any(c[2].get("side") == "BUY" and c[2].get("reduceOnly") == "true" for c in calls)


def test_scale_independent_sizing_for_arbitrary_capital():
    """验证 capital_cap_usdt=0 时，从 7k 到 35k 到 175k 加密子账号完全按比例无上限自动复利定仓。"""
    spec = ContractSpec(
        symbol="BTCUSDT", status="TRADING", contract_type="PERPETUAL",
        tick_size=0.1, step_size=0.001, min_qty=0.001, min_notional=5.0,
    )
    p7k = compute_crypto_order_plan(7000.0, 0.0, "BTCUSDT", "DC", -1, 100000.0, 105000.0, 2500.0, 0.0, spec, risk_per_trade=0.0143)
    p35k = compute_crypto_order_plan(35000.0, 0.0, "BTCUSDT", "DC", -1, 100000.0, 105000.0, 2500.0, 0.0, spec, risk_per_trade=0.0143)
    p175k = compute_crypto_order_plan(175000.0, 0.0, "BTCUSDT", "DC", -1, 100000.0, 105000.0, 2500.0, 0.0, spec, risk_per_trade=0.0143)
    assert p7k.accepted and p35k.accepted and p175k.accepted
    assert p7k.direction == -1
    assert abs(p35k.qty / p7k.qty - 5.0) < 0.05
    assert abs(p175k.qty / p35k.qty - 5.0) < 0.02


def test_crypto_paper_short_sl_tp_and_30trade_slippage_alert(tmp_path: Path):
    """验证 paper 模式空头止损实时触发记账 + 连续 30 笔止损均滑点 >30bps 触发 Telegram 告警。"""
    db = StateDB(str(tmp_path / "crypto.db"))

    class _FakePublic:
        supports_native_stop_loss = True
        price = 100.0

        def get_contract_specs(self, symbols=None):
            return {
                "SOLUSDT": ContractSpec(
                    symbol="SOLUSDT", status="TRADING", contract_type="PERPETUAL",
                    tick_size=0.01, step_size=0.01, min_qty=0.01, min_notional=5.0,
                )
            }

        def get_book_ticker(self, symbol: str):
            return (self.price - 0.05, self.price)

        def get_last_price(self, symbol: str):
            return self.price

        def get_24h_quote_volumes(self):
            return {"SOLUSDT": 500_000_000.0}

    pub = _FakePublic()
    broker = PaperBrokerAdapter(db, pub, initial_equity=7000.0)
    sent: List[str] = []
    notifier = TelegramNotifier(bot_token="", chat_id="")
    notifier.send_message = lambda text, reply_markup=None: (sent.append(text) or True)

    settings = {
        "execution": {"mode": "paper", "telegram_poll_enabled": True},
        "capital": {"capital_cap_usdt": 0.0, "risk_per_trade": 0.0143, "max_dd_breaker_pct": 0.40},
        "strategy_crypto_v7": {"max_slots": 3},
        "monitoring": {"sl_slippage_alert_window": 30, "sl_slippage_alert_bps": 30.0},
    }
    eng = CryptoBotEngine(settings, "BTCUSDT", {"SOLUSDT": "索拉纳"}, "paper", db, broker, notifier)

    # 预先写入 29 笔 40 bps 的历史止损滑点记录
    for _ in range(29):
        db.record_execution_fill("2026-12-01", "SOLUSDT", "DC", "SL_CLOSE", 100.0, 99.60, 1.0, 0.05, "模拟盘原生止损触发")

    # 写入 1 笔空头持仓（entry=100, sl=105），模拟实时价格跳升至 105.5（触发空头止损且产生 >40bps 滑点）
    db.upsert_position(
        PositionRecord(
            symbol="SOLUSDT", cn_name="索拉纳", engine="DC", qty=2.0,
            entry_price=100.0, initial_sl=105.0, cur_sl=105.0, tp_price=None,
            peak_fav=98.0, sl_order_id="PAPER_SL_1", tp_order_id="",
            entry_date="2026-12-07", direction=-1,
        )
    )
    pub.price = 105.5
    res = eng.run_paper_sl_tp_guard()
    assert len(res["triggered"]) == 1
    assert len(db.get_open_positions()) == 0
    trades = db.get_recent_trades(5)
    assert len(trades) == 1
    assert trades[0]["net_pnl_usdt"] < 0  # 空头止损亏损
    assert any("止损滑点红线告警" in m for m in sent)
    assert eng.handle_telegram_update({"message": {"text": "/status"}}) == "STATUS"
