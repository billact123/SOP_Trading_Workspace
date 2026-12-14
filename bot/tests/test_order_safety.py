"""故障注入与下单安全单测：挂止损失败自救、原子先挂新再撤旧、防-2021击穿、看门狗清残单与幂等防重。"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from bot.core.models import AccountSnapshot, ContractSpec, ExecutionResult, PositionRecord, SymbolConfig
from bot.exchange.base import BrokerAdapter
from bot.exchange.binance_futures import BinanceFuturesAdapter
from bot.notify.telegram_bot import TelegramNotifier
from bot.runner import SopBotEngine
from bot.storage.state_db import StateDB


def _spec(symbol: str = "NVDAUSDT") -> ContractSpec:
    return ContractSpec(symbol, "TRADING", "TRADIFI_PERPETUAL", 0.01, 0.01, 0.01, 5.0)


def test_entry_sl_fail_triggers_emergency_flatten(monkeypatch):
    """故障注入：开仓成交后挂止损连续 3 次失败 -> 必须立刻市价平仓自救！"""
    adapter = BinanceFuturesAdapter(api_key="k", api_secret="s")
    calls: List[Tuple[str, str, Dict]] = []

    monkeypatch.setattr(adapter, "get_book_ticker", lambda sym: (149.9, 150.0))

    state = {"flattened": False}

    def fake_signed(method: str, path: str, params: Optional[Dict] = None):
        p = dict(params or {})
        calls.append((method, path, p))
        if path == "/fapi/v1/order" and p.get("type") == "LIMIT":
            return {"orderId": "1001", "status": "FILLED", "executedQty": "1.0", "avgPrice": "150.0"}
        if path in ("/fapi/v1/algoOrder", "/fapi/v1/order") and p.get("type") == "STOP_MARKET":
            raise RuntimeError("模拟交易所挂止损超时")
        if path == "/fapi/v1/order" and p.get("type") == "MARKET":
            state["flattened"] = True
            return {"orderId": "9999", "status": "FILLED", "executedQty": "1.0", "avgPrice": "149.8"}
        if path == "/fapi/v2/positionRisk":
            return [{
                "symbol": "NVDAUSDT",
                "positionAmt": "0" if state["flattened"] else "1.0",
                "entryPrice": "0" if state["flattened"] else "150.0",
            }]
        return {}

    monkeypatch.setattr(adapter, "_signed_request", fake_signed)
    res = adapter.open_position_with_protection("NVDAUSDT", "A", 1.0, 140.0, _spec())
    assert not res.success
    assert res.emergency_flattened is True
    # 确认最后一次下单是市价减仓平仓，且最后一次调用为 positionRisk 归零核验
    order_calls = [c for c in calls if c[0] == "POST" and c[1] == "/fapi/v1/order"]
    assert order_calls[-1][2]["type"] == "MARKET"
    assert order_calls[-1][2]["side"] == "SELL"
    assert order_calls[-1][2]["reduceOnly"] == "true"
    assert calls[-1][1] == "/fapi/v2/positionRisk"


def test_replace_sl_atomic_order_new_before_cancel(monkeypatch):
    """验证引擎 A 追踪止损上移严格遵循：先挂新 STOP_MARKET 成功 -> 再撤旧单。"""
    adapter = BinanceFuturesAdapter(api_key="k", api_secret="s")
    seq: List[str] = []

    monkeypatch.setattr(adapter, "get_last_price", lambda sym: 180.0)

    def fake_signed(method: str, path: str, params: Optional[Dict] = None):
        p = dict(params or {})
        if method == "POST" and path == "/fapi/v1/algoOrder" and p.get("type") == "STOP_MARKET":
            seq.append("PLACE_NEW_SL")
            return {"algoId": "SL_NEW_2"}
        if method == "DELETE" and path == "/fapi/v1/algoOrder":
            seq.append(f"CANCEL_OLD_{p.get('algoId')}")
            return {"algoId": p.get("algoId")}
        return {}

    monkeypatch.setattr(adapter, "_signed_request", fake_signed)
    res = adapter.replace_stop_loss_atomic("NVDAUSDT", 1.0, "ALGO:SL_OLD_1", 165.0, _spec())
    assert res.success
    assert res.sl_order_id == "ALGO:SL_NEW_2"
    assert seq == ["PLACE_NEW_SL", "CANCEL_OLD_SL_OLD_1"]


def test_replace_sl_breached_avoids_2021_and_closes(monkeypatch):
    """验证盘后最新价已跌穿新追踪止损时，直接保护性平仓而非触发 -2021 报错。"""
    adapter = BinanceFuturesAdapter(api_key="k", api_secret="s")
    monkeypatch.setattr(adapter, "get_last_price", lambda sym: 164.5)
    closed_flag = {"called": False}

    def fake_close(sym, qty, spec, exit_slippage_pct=0.0015):
        closed_flag["called"] = True
        return ExecutionResult(True, sym, "CLOSE", filled_qty=qty, avg_price=164.4)

    monkeypatch.setattr(adapter, "close_position_protective", fake_close)
    res = adapter.replace_stop_loss_atomic("NVDAUSDT", 1.0, "SL_OLD_1", 165.0, _spec())
    assert closed_flag["called"] is True
    assert res.action == "TRAIL_BREACHED_CLOSE"


class _DummyBroker(BrokerAdapter):
    def __init__(self) -> None:
        self.cancelled_syms: List[str] = []

    def get_contract_specs(self, symbols=None):
        return {"SOXLUSDT": _spec("SOXLUSDT")}

    def get_24h_quote_volumes(self):
        return {"SOXLUSDT": 500_000_000.0}

    def get_book_ticker(self, symbol):
        return (44.9, 45.0)

    def get_last_price(self, symbol):
        return 45.0

    def get_account_snapshot(self):
        return AccountSnapshot(1050.0, 1050.0, 0.0, 0.0, 0)

    def get_exchange_positions(self):
        return {}  # 模拟引擎 B 已被 24H 止盈平掉

    def get_open_orders(self, symbol=None):
        return [{"symbol": "SOXLUSDT", "orderId": "SL_LEFT", "type": "STOP_MARKET"}]

    def ensure_account_settings(self, symbol, leverage=5, margin_type="CROSSED"):
        return None

    def open_position_with_protection(self, *args, **kwargs):
        return ExecutionResult(True, "SOXLUSDT", "OPEN")

    def replace_stop_loss_atomic(self, *args, **kwargs):
        return ExecutionResult(True, "SOXLUSDT", "TRAIL_UPDATE")

    def close_position_protective(self, *args, **kwargs):
        return ExecutionResult(True, "SOXLUSDT", "CLOSE")

    def cancel_all_orders(self, symbol):
        self.cancelled_syms.append(symbol)


def test_watchdog_cleans_residual_order_and_frees_slot(tmp_path):
    """验证看门狗检测到引擎 B 止盈平仓后，自动撤销残余止损单并释放槽位。"""
    db = StateDB(str(tmp_path / "test.db"))
    db.upsert_position(
        PositionRecord(
            symbol="SOXLUSDT",
            cn_name="三倍做多芯片",
            engine="B",
            qty=10.0,
            entry_price=35.0,
            initial_sl=31.0,
            cur_sl=31.0,
            tp_price=45.0,
            peak_fav=45.0,
            sl_order_id="SL_LEFT",
            tp_order_id="TP_FILLED",
            entry_date="2026-12-01",
        )
    )
    broker = _DummyBroker()
    settings = {
        "execution": {"mode": "paper"},
        "capital": {"capital_cap_usdt": 1000.0, "max_dd_breaker_pct": 0.15},
        "strategy_us_v3b": {},
        "liquidity": {},
    }
    engine = SopBotEngine(
        settings=settings,
        macro_cfg={},
        universe=[SymbolConfig("SOXLUSDT", "SOXL", "soxl.us", "三倍做多芯片", "etf_pos")],
        mode="paper",
        db=db,
        broker=broker,
        fetcher=None,  # type: ignore[arg-type]
        notifier=TelegramNotifier(bot_token="", chat_id=""),
    )
    # E3 二次确认机制：首次无仓不提前误平，连续第二次确认后才撤销残单并释放槽位
    res1 = engine.run_watchdog()
    assert res1["closed"] == []
    assert len(db.get_open_positions()) == 1
    res = engine.run_watchdog()
    assert "SOXLUSDT" in res["closed"]
    assert "SOXLUSDT" in broker.cancelled_syms
    assert len(db.get_open_positions()) == 0
