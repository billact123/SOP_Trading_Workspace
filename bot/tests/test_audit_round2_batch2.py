"""2026-12-09 二轮审计批次 2（U-1~U-7 / U-10~U-11 / C-1~C-5）专项回归单测。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from bot.core.models import (
    AccountSnapshot,
    Bar,
    ContractSpec,
    ExecutionResult,
    MacroState,
    PositionRecord,
    PostCloseEvaluation,
    SymbolConfig,
    TrailingUpdatePlan,
)
from bot.core.strategy_crypto_v7 import CryptoEvalResult, make_bar_4h
from bot.crypto_runner import CryptoBotEngine
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.exchange.binance_futures import BinanceAPIError, BinanceFuturesAdapter
from bot.runner import SopBotEngine
from bot.storage.state_db import StateDB


class _DummyNotifier:
    def __init__(self) -> None:
        self.messages: List[str] = []

    def send_message(self, text: str, reply_markup=None) -> bool:
        self.messages.append(text)
        return True

    def answer_callback_query(self, cb_id: str, text: str = "") -> bool:
        return True

    def clear_inline_buttons(self, msg_id: int) -> bool:
        return True


def _us_spec(sym: str = "NVDAUSDT") -> ContractSpec:
    return ContractSpec(sym, "TRADING", "US_EQUITY_SPOT", 0.01, 1e-6, 1e-6, 5.0, 2, 6)


def _fut_spec(sym: str = "BTCUSDT") -> ContractSpec:
    return ContractSpec(sym, "TRADING", "PERPETUAL", 0.01, 0.001, 0.001, 5.0)


def test_u6_c5_monotonic_position_cannot_resurrect_closed_and_rlock_coverage(tmp_path: Path):
    """U-6/C-5: 已平仓位绝不能被旧 PositionRecord 覆写复活；仅 open_new_position 可开启新仓。"""
    db = StateDB(str(tmp_path / "u6_c5.db"))
    pos = PositionRecord(
        symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=5.0,
        entry_price=140.0, initial_sl=130.0, cur_sl=132.0, tp_price=None,
        peak_fav=145.0, sl_order_id="CLIENT_GUARD", tp_order_id="", entry_date="2026-12-08",
    )
    assert db.open_new_position(pos) is True
    assert "NVDAUSDT" in db.get_open_positions()

    # 模拟并发线程先平仓
    db.mark_position_closed("NVDAUSDT")
    assert "NVDAUSDT" not in db.get_open_positions()

    # 旧对象尝试通过 update_open_position 或默认 upsert_position 更新，均必须被拦截（0 行更新、绝不复活）
    pos.cur_sl = 136.0
    assert db.update_open_position(pos) is False
    assert db.upsert_position(pos) is False
    assert "NVDAUSDT" not in db.get_open_positions()

    # 真正的新开仓通过 open_new_position 才能重新建仓
    pos_new = PositionRecord(
        symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=3.0,
        entry_price=150.0, initial_sl=140.0, cur_sl=140.0, tp_price=None,
        peak_fav=150.0, sl_order_id="CLIENT_GUARD", tp_order_id="", entry_date="2026-12-09",
    )
    assert db.open_new_position(pos_new) is True
    assert db.get_open_positions()["NVDAUSDT"].qty == pytest.approx(3.0)

    # 验证 SopBotEngine 与 CryptoBotEngine 均具备可重入 _op_lock
    eng_us = SopBotEngine({"execution": {}, "capital": {}, "strategy_us_v4": {}}, {}, [], "paper", db, None, None, _DummyNotifier())  # type: ignore[arg-type]
    eng_cr = CryptoBotEngine({"execution": {}, "capital": {}, "strategy_crypto_v7": {}}, "BTCUSDT", {"BTCUSDT": "比特币"}, "paper", db, None, _DummyNotifier())  # type: ignore[arg-type]
    with eng_us._op_lock:
        assert eng_us._op_lock.acquire(blocking=False)
        eng_us._op_lock.release()
    with eng_cr._op_lock:
        assert eng_cr._op_lock.acquire(blocking=False)
        eng_cr._op_lock.release()


def test_u1_u11_us_post_close_trail_breach_zero_fill_keeps_open_and_isolates_errors(tmp_path: Path):
    """U-1/U-11: 收盘移损单只异常不中断其余标的与落库；TRAIL_BREACHED_CLOSE 零成交时绝不删仓并更新 cur_sl。"""
    db = StateDB(str(tmp_path / "u1_u11.db"))
    notifier = _DummyNotifier()
    pos_err = PositionRecord("AAPLUSDT", "苹果", "A", 4.0, 200.0, 190.0, 192.0, None, 210.0, "CLIENT_GUARD", "", "2026-12-01")
    pos_breach = PositionRecord("NVDAUSDT", "英伟达", "A", 5.0, 140.0, 130.0, 132.0, None, 146.0, "CLIENT_GUARD", "", "2026-12-01")
    db.open_new_position(pos_err)
    db.open_new_position(pos_breach)

    class DummyFetcher:
        def fetch_universe_daily(self, universe, macro_cfg):
            b = [Bar(0, 1, "2026-12-09", 2026, 100.0, 101.0, 99.0, 100.0, 1e6)]
            return b, b, b, {"AAPLUSDT": b, "NVDAUSDT": b}, {}

    class TrailBroker:
        supports_native_stop_loss = False

        def get_exchange_positions(self):
            return {"AAPLUSDT": {"qty": 4.0}, "NVDAUSDT": {"qty": 5.0}}

        def get_open_orders(self):
            return []

        def get_account_snapshot(self):
            return AccountSnapshot(10000.0, 8000.0, 0.0, 2000.0, 2)

        def get_capital_flows(self, start_time_ms=None):
            return []

        def get_funding_income(self, start_time_ms=None):
            return []

        def get_contract_specs(self, syms):
            return {s: _us_spec(s) for s in syms}

        def replace_stop_loss_atomic(self, sym, qty, old_id, new_sl, spec, wt, pp):
            if sym == "AAPLUSDT":
                raise RuntimeError("quote timeout on AAPL")
            # 模拟夜盘激进限价零成交
            return ExecutionResult(False, sym, "TRAIL_BREACHED_CLOSE", filled_qty=0.0, avg_price=0.0, message="夜盘零成交")

    uni = [
        SymbolConfig("AAPLUSDT", "AAPL", "aapl.us", "苹果", "tech_us"),
        SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us"),
    ]
    eng = SopBotEngine({"execution": {}, "capital": {"max_dd_breaker_pct": 0.35}, "strategy_us_v4": {}}, {}, uni, "live", db, TrailBroker(), DummyFetcher(), notifier)
    eng.strategy.evaluate_post_close = lambda *a, **kw: PostCloseEvaluation(
        signal_date="2026-12-09",
        macro=MacroState("2026-12-09", 500.0, 495.0, 480.0, 15.0, 2, "强牛"),
        trailing_updates=[
            TrailingUpdatePlan("AAPLUSDT", "苹果", 192.0, 195.0, 212.0, True, "CLIENT_GUARD"),
            TrailingUpdatePlan("NVDAUSDT", "英伟达", 132.0, 138.0, 148.0, True, "CLIENT_GUARD"),
        ],
        exit_plans=[],
        new_candidates=[],
    )

    out = eng.run_post_close(dry_run=False)
    assert out["signal_date"] == "2026-12-09"
    assert db.get_state("last_post_close_date") == "2026-12-09"
    open_now = db.get_open_positions()
    assert "AAPLUSDT" in open_now
    assert "NVDAUSDT" in open_now
    assert open_now["NVDAUSDT"].cur_sl == pytest.approx(138.0)
    assert any("收盘击穿平仓未成交" in m for m in notifier.messages)


def test_u2_u5_u7_equity_spot_partial_wallet_fail_wallet_delta_dedup_and_guard_cache_alert(tmp_path: Path, monkeypatch):
    """U-2/U-5/U-7: 资金钱包单点报错中止；异步索引延迟通过钱包差额防第二档重买；15s守护缓存specs并连续20次报价异常告警。"""
    uni = [SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us")]
    adapter = BinanceEquitySpotAdapter(uni, api_key="k", api_secret="s", tokenize=False)
    monkeypatch.setattr("bot.exchange.binance_equity_spot.is_nyse_rth_now", lambda: True)
    monkeypatch.setattr("bot.exchange.binance_equity_spot.time.sleep", lambda _: None)

    # 1) U-2: funding 报错、spot 返回 [] -> 必须整体抛错（绝不误判空仓/净值暴跌）
    def fake_signed_partial_fail(method, path, params=None):
        if path == "/sapi/v1/asset/get-funding-asset":
            raise RuntimeError("funding 503")
        return []

    adapter._signed_request = fake_signed_partial_fail
    with pytest.raises(RuntimeError, match="部分失败"):
        adapter.get_account_snapshot()

    # 2) U-5: 第1档下单后 detail 始终查不到 (filled=0)，但资金钱包已实际到账 10 股 -> 绝不发起第2档重复下单
    place_calls: List[Dict[str, Any]] = []
    wallet_state = {"qty": 0.0}
    adapter.get_book_ticker = lambda sym: (100.0, 100.0)

    def fake_signed_u5(method, path, params=None):
        if path == "/sapi/v1/asset/get-funding-asset":
            return [{"asset": "EQ_NVDA", "stockTicker": "NVDA", "free": str(wallet_state["qty"]), "locked": "0"}]
        if path == "/sapi/v1/equity/order/place":
            place_calls.append(dict(params or {}))
            wallet_state["qty"] = 10.0  # 交易所已成交并入账资金钱包
            return {"status": "S", "orderId": "OID_ASYNC_1"}
        if path in ("/sapi/v1/equity/order/detail", "/sapi/v1/equity/order/history", "/sapi/v1/equity/order/cancel"):
            raise BinanceAPIError(486218, "Order not found")
        return {}

    adapter._signed_request = fake_signed_u5
    adapter._poll_order_detail = lambda oid, timeout_sec=10.0: ("NEW", 0.0, 0.0)  # type: ignore[method-assign]
    res_buy = adapter.open_position_with_protection("NVDAUSDT", "A", 10.0, 92.0, _us_spec("NVDAUSDT"))
    assert res_buy.success is True
    assert res_buy.filled_qty == pytest.approx(10.0)
    assert len(place_calls) == 1  # 第二档未重复下单

    # 3) U-7: 15s 守护缓存 specs（25 次仅调用 1 次 get_contract_specs），连续 20 次报价失败发 Telegram 告警并写心跳
    db = StateDB(str(tmp_path / "u7.db"))
    db.open_new_position(
        PositionRecord("NVDAUSDT", "英伟达", "A", 5.0, 140.0, 130.0, 130.0, None, 145.0, "CLIENT_GUARD", "", "2026-12-08")
    )
    notifier = _DummyNotifier()
    spec_calls = {"n": 0}

    class BrokenQuoteBroker:
        supports_native_stop_loss = False

        def get_contract_specs(self, syms):
            spec_calls["n"] += 1
            return {"NVDAUSDT": _us_spec("NVDAUSDT")}

        def get_book_ticker(self, sym):
            raise RuntimeError("quote timeout")

    eng = SopBotEngine({"execution": {"sl_guard_rth_only": False}, "capital": {}, "strategy_us_v4": {}}, {}, uni, "live", db, BrokenQuoteBroker(), None, notifier)  # type: ignore[arg-type]
    for _ in range(25):
        eng.run_client_sl_guard(force_session_open=True)

    assert spec_calls["n"] == 1
    assert db.get_state("sl_guard_last_heartbeat_utc") != ""
    assert db.get_state("sl_guard_quote_fail_streak") == "25"
    assert sum(1 for m in notifier.messages if "15s止损守护报价异常" in m) == 1


def test_u3_u4_paused_allows_derisk_and_breaker_core_retries_until_done(tmp_path: Path):
    """U-3/U-4: 暂停期仍执行宏观 50% 降档与深熊清零；熔断首次清 QQQ 失败后持久保留 breaker_core_done=0 并自动重试至完成。"""
    db = StateDB(str(tmp_path / "u3_u4.db"))
    notifier = _DummyNotifier()
    db.save_nav_state_atomic(
        shares=10000.0, peak_nav=1.0, net_principal=10000.0, last_equity=10000.0,
        last_sync_ms=1000, peak_equity=10000.0, nav_init_ms=1000, mark_initialized=True,
    )
    db.open_new_position(
        PositionRecord("QQQUSDT", "纳指100", "CORE", 20.0, 500.0, 0.0, 0.0, None, 500.0, "MACRO_SHIELD", "", "2026-12-01")
    )

    class CoreBroker:
        supports_native_stop_loss = False

        def __init__(self) -> None:
            self.qqq_qty = 20.0
            self.eq = 10000.0
            self.fail_sell = False

        def get_exchange_positions(self):
            return {"QQQUSDT": {"qty": self.qqq_qty}} if self.qqq_qty > 0 else {}

        def get_open_orders(self):
            return []

        def get_contract_specs(self, syms):
            return {s: _us_spec(s) for s in syms}

        def get_book_ticker(self, sym):
            return (500.0, 500.1)

        def get_last_price(self, sym):
            return 500.0

        def get_account_snapshot(self):
            return AccountSnapshot(self.eq, self.eq - self.qqq_qty * 500.0, 0.0, self.qqq_qty * 500.0, 1 if self.qqq_qty > 0 else 0)

        def get_capital_flows(self, start_time_ms=None):
            return []

        def get_funding_income(self, start_time_ms=None):
            return []

        def close_position_protective(self, sym, qty, spec, slip=0.0015):
            if self.fail_sell:
                raise RuntimeError("weekend market closed")
            sold = min(qty, self.qqq_qty)
            self.qqq_qty = max(0.0, self.qqq_qty - sold)
            return ExecutionResult(True, sym, "CLOSE", filled_qty=sold, avg_price=500.0, requested_qty=qty)

    brk = CoreBroker()
    uni = [SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "纳指100", "etf_pos")]
    settings = {
        "execution": {"venue": "equity_spot"},
        "capital": {"capital_cap_usdt": 0.0, "max_dd_breaker_pct": 0.35},
        "strategy_us_v4": {},
        "core_sweep": {"enabled": True, "symbol": "QQQUSDT", "rebalance_deadband_pct": 0.05, "breaker_core_target_mult": 0.0},
    }
    eng = SopBotEngine(settings, {}, uni, "paper", db, brk, None, notifier)  # type: ignore[arg-type]

    # 1) U-3: 人工 /pause 后，宏观转 Regime=1 (50%) 仍减仓一半 QQQ
    eng.handle_telegram_update({"message": {"text": "/pause"}})
    db.set_state("last_macro_json", json.dumps({"regime": 1, "regime_text": "顶部早警"}))
    r_half = eng.run_market_open(dry_run=False, exec_date_override="2026-12-08")
    assert r_half["core_rebalance"]["action"] == "SELL"
    assert db.get_open_positions()["QQQUSDT"].qty == pytest.approx(10.0, abs=0.05)

    # 2) U-4: 回撤 38% 触发熔断，但首次卖出 QQQ 因休市抛异常 -> breaker_core_done=0
    brk.eq = 6200.0
    brk.fail_sell = True
    eng.run_watchdog()
    assert db.get_state("breaker_latched") == "1"
    assert db.get_state("breaker_core_done") == "0"
    assert "QQQUSDT" in db.get_open_positions()

    # 即使之后净值小幅反弹至回撤 30%（tripped=False），只要开盘恢复交易就必须自动补清 QQQ 直至 breaker_core_done=1
    brk.eq = 7000.0
    brk.fail_sell = False
    r_retry = eng.run_market_open(dry_run=False, exec_date_override="2026-12-09")
    assert r_retry["halted"]
    assert "QQQUSDT" not in db.get_open_positions()
    assert db.get_state("breaker_core_done") == "1"


def test_u10_us_flatten_all_partial_fill_and_per_symbol_isolation(tmp_path: Path):
    """U-10: 美股 flatten_all_positions 逐只异常隔离 + 部分成交扣减保持 OPEN。"""
    db = StateDB(str(tmp_path / "u10.db"))
    notifier = _DummyNotifier()
    db.open_new_position(PositionRecord("AAPLUSDT", "苹果", "A", 4.0, 200.0, 190.0, 190.0, None, 205.0, "CLIENT_GUARD", "", "2026-12-08"))
    db.open_new_position(PositionRecord("NVDAUSDT", "英伟达", "A", 10.0, 140.0, 130.0, 130.0, None, 145.0, "CLIENT_GUARD", "", "2026-12-08"))

    class FlattenBroker:
        supports_native_stop_loss = False

        def get_exchange_positions(self):
            return {"AAPLUSDT": {"qty": 4.0}, "NVDAUSDT": {"qty": 10.0}}

        def get_contract_specs(self, syms):
            return {s: _us_spec(s) for s in syms}

        def get_book_ticker(self, sym):
            return (142.0, 142.1)

        def get_account_snapshot(self):
            return AccountSnapshot(10000.0, 9000.0, 0.0, 1000.0, 1)

        def close_position_protective(self, sym, qty, spec, slip=0.0015):
            if sym == "AAPLUSDT":
                raise RuntimeError("502 on AAPL")
            return ExecutionResult(True, sym, "EQUITY_CLOSE_EXTENDED", filled_qty=4.0, avg_price=142.0, requested_qty=qty, is_partial=True)

    eng = SopBotEngine({"execution": {}, "capital": {}, "strategy_us_v4": {}}, {}, [], "live", db, FlattenBroker(), None, notifier)  # type: ignore[arg-type]
    res = eng.flatten_all_positions("单测全平")
    assert len(res["closed"]) == 1 and res["closed"][0]["symbol"] == "NVDAUSDT"
    assert any(x["symbol"] == "AAPLUSDT" for x in res["failed"])
    assert any(x["symbol"] == "NVDAUSDT" for x in res["failed"])  # 部分成交剩余仍在 failed 提醒中
    open_now = db.get_open_positions()
    assert "AAPLUSDT" in open_now
    assert open_now["NVDAUSDT"].qty == pytest.approx(6.0)


def test_c1_c2_c3_c4_crypto_close_before_cancel_tristate_query_emergency_orphan_and_partial_trail(tmp_path: Path, monkeypatch):
    """C-1~C-4: 先平仓后撤单、三态查单 positionRisk 对账、紧急平仓全败不崩溃落库 ORPHAN、4H 击穿部分成交与全平隔离。"""
    monkeypatch.setattr("bot.exchange.binance_futures.time.sleep", lambda _: None)

    # 1) C-1: 平仓抛错绝不撤止损单；完全平仓成功后再撤单
    ad_c1 = BinanceFuturesAdapter(api_key="k", api_secret="s")
    ad_c1.get_book_ticker = lambda sym: (100.0, 100.1)  # type: ignore[method-assign]
    cancel_calls: List[str] = []
    ad_c1.cancel_all_orders = lambda sym: cancel_calls.append(sym)  # type: ignore[method-assign]
    ad_c1.cancel_flat_orders = lambda sym: cancel_calls.append(sym)  # type: ignore[method-assign]
    ad_c1._signed_request = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("503 on close"))  # type: ignore[method-assign]
    r_fail = ad_c1.close_position_protective("BTCUSDT", 1.0, _fut_spec("BTCUSDT"))
    assert r_fail.success is False
    assert cancel_calls == []  # 原 Algo 止损单完整保留

    seq_c1: List[str] = []
    ad_c1.cancel_all_orders = lambda sym: seq_c1.append("CANCEL")  # type: ignore[method-assign]
    ad_c1.cancel_flat_orders = lambda sym: seq_c1.append("CANCEL")  # type: ignore[method-assign]

    def fake_ok_close(method, path, params=None):
        if path == "/fapi/v2/positionRisk":
            return [{"symbol": "BTCUSDT", "positionAmt": "0", "entryPrice": "0"}]
        if method == "POST" and path == "/fapi/v1/order":
            seq_c1.append("CLOSE")
            return {"orderId": "1", "status": "FILLED", "executedQty": "1.0", "avgPrice": "100.0"}
        return {}

    ad_c1._signed_request = fake_ok_close  # type: ignore[method-assign]
    r_ok = ad_c1.close_position_protective("BTCUSDT", 1.0, _fut_spec("BTCUSDT"))
    assert r_ok.success is True
    assert seq_c1 == ["CLOSE", "CANCEL"]

    # 2) C-2: 开仓超时 + 查单连续 UNKNOWN -> 通过 positionRisk 前后差额对账确认成交并挂止损（P0-02 阻断追单，返回 OPEN_UNKNOWN_BLIND）
    ad_c2 = BinanceFuturesAdapter(api_key="k", api_secret="s")
    ad_c2.get_book_ticker = lambda sym: (50000.0, 50001.0)  # type: ignore[method-assign]
    risk_calls = {"n": 0}
    sl_placed: List[Dict[str, Any]] = []
    ent_posts = {"n": 0}

    def fake_c2(method, path, params=None):
        p = dict(params or {})
        if path == "/fapi/v2/positionRisk":
            risk_calls["n"] += 1
            return [{"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "50000.5"}]
        if path == "/fapi/v1/order" and method == "POST":
            ent_posts["n"] += 1
            raise RuntimeError("read timeout")
        if path == "/fapi/v1/order" and method == "GET":
            raise RuntimeError("query 504")
        if path == "/fapi/v1/algoOrder" and method == "POST":
            sl_placed.append(p)
            return {"algoId": "SL_RECON_1"}
        return {}

    ad_c2._signed_request = fake_c2  # type: ignore[method-assign]
    res_c2 = ad_c2.open_position_with_protection("BTCUSDT", "DC", 0.1, 48000.0, _fut_spec("BTCUSDT"), direction=1)
    assert res_c2.success is False
    assert res_c2.action == "OPEN_UNKNOWN_BLIND"
    assert res_c2.filled_qty == pytest.approx(0.1)
    assert ent_posts["n"] == 1
    assert len(sl_placed) == 1
    assert res_c2.sl_order_id == "ALGO:SL_RECON_1"

    # 3) C-3 + C-4: 挂止损 3 次失败且紧急市价平仓也失败 -> 返回 OPEN_NAKED_EMERGENCY_FAILED 不崩溃，落库 ORPHAN + CRITICAL 告警
    ad_c3 = BinanceFuturesAdapter(api_key="k", api_secret="s")
    ad_c3.get_book_ticker = lambda sym: (50000.0, 50001.0)  # type: ignore[method-assign]

    def fake_c3(method, path, params=None):
        p = dict(params or {})
        if path == "/fapi/v2/positionRisk":
            return []
        if path == "/fapi/v1/order" and method == "POST" and p.get("type") == "LIMIT":
            return {"orderId": "ENT_1", "status": "FILLED", "executedQty": "0.1", "avgPrice": "50000.0"}
        if path == "/fapi/v1/algoOrder":
            raise RuntimeError("SL rejected")
        if path == "/fapi/v1/order" and method == "POST" and p.get("type") == "MARKET":
            raise RuntimeError("Emergency flatten failed")
        return {}

    ad_c3._signed_request = fake_c3  # type: ignore[method-assign]
    res_c3 = ad_c3.open_position_with_protection("BTCUSDT", "DC", 0.1, 48000.0, _fut_spec("BTCUSDT"), direction=1)
    assert res_c3.success is False
    assert res_c3.action == "OPEN_NAKED_EMERGENCY_FAILED"
    assert res_c3.emergency_flattened is False

    # 验证 C-4: 加密 4H 击穿部分成交保持 OPEN + 零成交保持 OPEN + flatten_all 异常隔离
    db_c = StateDB(str(tmp_path / "c4.db"))
    notifier_c = _DummyNotifier()
    db_c.open_new_position(PositionRecord("BTCUSDT", "比特币", "DC", 1.0, 50000.0, 48000.0, 48500.0, None, 52000.0, "SL1", "", "2026-12-08", direction=1))
    db_c.open_new_position(PositionRecord("ETHUSDT", "以太坊", "DC", 2.0, 3000.0, 2850.0, 2880.0, None, 3100.0, "SL2", "", "2026-12-08", direction=1))

    class PartialCryptoBroker:
        permissions_verified = True

        def __init__(self):
            self.ex_pos: Dict[str, Dict[str, Any]] = {"BTCUSDT": {"qty": 1.0}, "ETHUSDT": {"qty": 2.0}}
            self.orders: List[Dict[str, Any]] = [
                {"symbol": "BTCUSDT", "side": "SELL", "type": "STOP_MARKET", "status": "NEW", "reduceOnly": True, "origQty": "1.0", "stopPrice": "48500.0", "orderId": "SL1"},
                {"symbol": "ETHUSDT", "side": "SELL", "type": "STOP_MARKET", "status": "NEW", "reduceOnly": True, "origQty": "2.0", "stopPrice": "2880.0", "orderId": "SL2"},
            ]

        def get_exchange_positions(self):
            return {k: dict(v) for k, v in self.ex_pos.items()}

        def get_open_orders(self, symbol=None):
            if symbol is None:
                return [dict(o) for o in self.orders]
            return [dict(o) for o in self.orders if o["symbol"] == symbol]

        def cancel_all_orders(self, sym):
            self.orders = [o for o in self.orders if o["symbol"] != sym]

        def cancel_verified(self, order):
            oid = order.get("orderId")
            self.orders = [o for o in self.orders if o.get("orderId") != oid]

        def get_contract_specs(self, syms):
            return {s: _fut_spec(s) for s in syms}

        def get_24h_quote_volumes(self):
            return {"BTCUSDT": 1e9, "ETHUSDT": 1e9}

        def get_book_ticker(self, sym):
            return (48900.0, 48910.0)

        def get_account_snapshot(self):
            return AccountSnapshot(10000.0, 8000.0, 0.0, 2000.0, len(self.ex_pos))

        def get_capital_flows(self, start_time_ms=None):
            return []

        def get_funding_income(self, start_time_ms=None):
            return []

        def get_klines(self, sym, interval="4h", limit=1500):
            t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
            return [{"open_time_ms": t0 + i * 14400000, "close_time_ms": t0 + (i + 1) * 14400000 - 1, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000.0} for i in range(10)]

        def replace_stop_loss_atomic(self, sym, qty, old_id, new_sl, spec, wt, pp, direction=1):
            if sym == "BTCUSDT":
                self.ex_pos["BTCUSDT"]["qty"] = 0.6
                return ExecutionResult(True, sym, "TRAIL_BREACHED_CLOSE", filled_qty=0.4, avg_price=48900.0, requested_qty=qty, is_partial=True, order_status="EXPIRED")
            return ExecutionResult(False, sym, "TRAIL_BREACHED_CLOSE", filled_qty=0.0, avg_price=0.0, message="平仓未成交", order_status="EXPIRED")

        def close_position_protective(self, sym, qty, spec, slip=0.0015, direction=1):
            if sym == "ETHUSDT":
                raise RuntimeError("ETH flatten error")
            self.ex_pos.pop(sym, None)
            self.orders = [o for o in self.orders if o["symbol"] != sym]
            return ExecutionResult(True, sym, "CLOSE", filled_qty=qty, avg_price=48800.0, requested_qty=qty, order_status="FILLED")

    eng_c = CryptoBotEngine(
        {"execution": {}, "capital": {"max_dd_breaker_pct": 0.40, "dd_warn_pct": 0.35}, "strategy_crypto_v7": {"max_slots": 3}},
        "BTCUSDT", {"BTCUSDT": "比特币", "ETHUSDT": "以太坊"}, "live", db_c, PartialCryptoBroker(), notifier_c,  # type: ignore[arg-type]
    )
    eng_c.strategy.evaluate_4h_close = lambda *a, **kw: CryptoEvalResult(  # type: ignore[method-assign]
        bar_open_ms=9999999999999,
        bar_time_utc="2026-12-09 12:00 UTC",
        is_weekend_blocked=False,
        trailing_updates=[
            TrailingUpdatePlan("BTCUSDT", "比特币", 48500.0, 49000.0, 52000.0, True, "SL1"),
            TrailingUpdatePlan("ETHUSDT", "以太坊", 2880.0, 2920.0, 3100.0, True, "SL2"),
        ],
        new_candidates=[],
    )
    eng_c.run_4h_cycle(dry_run=False)
    open_c = db_c.get_open_positions()
    assert open_c["BTCUSDT"].qty == pytest.approx(0.6)  # 部分成交扣减后仍 OPEN
    assert open_c["ETHUSDT"].qty == pytest.approx(2.0)  # 零成交保持 OPEN

    # flatten_all 异常隔离：ETHUSDT 抛错不影响 BTCUSDT 正常平仓与落库
    f_res = eng_c.flatten_all_positions("单测全平")
    assert len(f_res["closed"]) == 1 and f_res["closed"][0]["symbol"] == "BTCUSDT"
    assert any(x["symbol"] == "ETHUSDT" for x in f_res["failed"])
    assert "BTCUSDT" not in db_c.get_open_positions()
    assert "ETHUSDT" in db_c.get_open_positions()
