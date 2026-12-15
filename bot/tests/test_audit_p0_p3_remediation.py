"""2026-12-09 独立审计 P0 (E1-E7) + P3 + 安全整改全量单测套件。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

from bot.core.capital_ledger import apply_manual_capital_flow, sync_capital_and_nav
from bot.core.models import AccountSnapshot, Bar, ContractSpec, ExecutionResult, PositionRecord, SignalCandidate, SymbolConfig
from bot.core.strategy_us_v3b import StrategyUsV4
from bot.crypto_runner import CryptoBotEngine, build_crypto_engine
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.exchange.binance_futures import BinanceFuturesAdapter
from bot.notify.telegram_bot import TelegramNotifier
from bot.runner import SopBotEngine
from bot.storage.state_db import StateDB
from bot.web.dashboard import _read_db_overview, render_dashboard_html


def _spec(sym: str = "BTCUSDT") -> ContractSpec:
    return ContractSpec(
        symbol=sym, status="TRADING", contract_type="PERPETUAL",
        tick_size=0.01, step_size=0.001, min_qty=0.001, min_notional=5.0,
    )


def test_e1_futures_order_enforces_result_and_queries_on_timeout():
    """E1: 开仓/平仓必须带 newOrderRespType=RESULT，且下单超时时先查 origClientOrderId 不重复下单。"""
    adapter = BinanceFuturesAdapter(api_key="k", api_secret="s")
    spec = _spec("BTCUSDT")
    post_calls: List[Dict] = []
    get_calls: List[Dict] = []

    def fake_signed(method, path, params=None):
        p = dict(params or {})
        if path == "/fapi/v1/order" and method == "POST":
            post_calls.append(p)
            assert p.get("newOrderRespType") == "RESULT"
            if len(post_calls) == 1:
                raise RuntimeError("simulated read timeout after order accepted")
            return {"orderId": f"OID_{len(post_calls)}", "status": "FILLED", "executedQty": p.get("quantity", "0"), "avgPrice": "50000.0"}
        if path == "/fapi/v1/order" and method == "GET":
            get_calls.append(p)
            return {"orderId": "OID_1", "status": "FILLED", "executedQty": "0.1", "avgPrice": "50000.0"}
        if path == "/fapi/v1/algoOrder" and method == "POST":
            return {"algoId": "ALGO_SL_1", "algoStatus": "NEW"}
        return {"ok": True}

    adapter._signed_request = fake_signed
    adapter.get_book_ticker = lambda s: (49999.0, 50000.0)
    res = adapter.open_position_with_protection("BTCUSDT", "DC", 0.1, 48000.0, spec, direction=1)
    assert res.success is True
    assert res.filled_qty == pytest.approx(0.1)
    # 首单超时后通过 GET 查单确认已成交，绝不发起第二笔开仓 POST（第 2 个 POST 是挂 SL 止损单）
    ent_posts = [c for c in post_calls if c.get("type") == "LIMIT"]
    assert len(ent_posts) == 1
    assert len(get_calls) == 1 and "origClientOrderId" in get_calls[0]


def test_e2_v6_tp_exception_does_not_drop_db_and_watchdog_rescues_orphan_and_tp(tmp_path: Path):
    """E2: V6 挂止盈异常不阻断开仓成功返回；看门狗能自动捕获孤儿仓补损、补挂缺失止盈并二次确认平仓。"""
    adapter = BinanceFuturesAdapter(api_key="k", api_secret="s")
    spec = _spec("ETHUSDT")

    def fake_signed(method, path, params=None):
        p = dict(params or {})
        if path == "/fapi/v1/order" and method == "POST":
            return {"orderId": "OID_OK", "status": "FILLED", "executedQty": p.get("quantity", "0"), "avgPrice": "3000.0"}
        if path == "/fapi/v1/algoOrder" and method == "POST":
            if p.get("type") == "TAKE_PROFIT_MARKET":
                raise RuntimeError("-2021 Order would immediately trigger")
            return {"algoId": "SL_OK", "algoStatus": "NEW"}
        return {"ok": True}

    adapter._signed_request = fake_signed
    adapter.get_book_ticker = lambda s: (3000.0, 3000.5)
    res = adapter.open_position_with_protection("ETHUSDT", "V6", 1.0, 2900.0, spec, pull_tp_r=1.15, direction=1)
    assert res.success is True
    assert res.sl_order_id == "ALGO:SL_OK"
    assert res.tp_order_id == ""

    # 测试看门狗孤儿仓补损 + V6 止盈补挂
    db = StateDB(str(tmp_path / "crypto.db"))
    db.upsert_position(
        PositionRecord(
            symbol="ETHUSDT", cn_name="以太坊", engine="V6", qty=1.0,
            entry_price=3000.0, initial_sl=2900.0, cur_sl=2900.0, tp_price=3115.0,
            peak_fav=3000.0, sl_order_id="SL1", tp_order_id="", entry_date="2026-12-09", direction=1,
        )
    )
    tp_placed = []
    sl_placed = []

    class FakeBroker:
        def get_exchange_positions(self):
            return {
                "ETHUSDT": {"qty": 1.0, "entryPrice": 3000.0, "markPrice": 3010.0},
                "SOLUSDT": {"qty": -10.0, "entryPrice": 150.0, "markPrice": 149.0},
            }
        def get_open_orders(self):
            return [{"symbol": "ETHUSDT", "type": "STOP_MARKET", "orderId": "SL1"}]
        def get_contract_specs(self, syms):
            return {s: _spec(s) for s in syms}
        def replace_stop_loss_atomic(self, sym, qty, old_id, new_sl, spec, wt, pp, direction=1):
            sl_placed.append((sym, direction, new_sl))
            return ExecutionResult(True, sym, "TRAIL_UPDATE", sl_order_id="SL_RESCUE")
        def place_take_profit_order(self, sym, eng, qty, tp_px, spec, wt, pp, direction=1):
            tp_placed.append((sym, tp_px))
            return "TP_RESCUE"
        def get_account_snapshot(self):
            return AccountSnapshot(7000.0, 5000.0, 0.0, 4500.0, 2)
        def get_capital_flows(self, start_time_ms=None):
            return []
        def get_funding_income(self, start_time_ms=None):
            return []

    settings = {
        "capital": {"capital_cap_usdt": 0.0, "max_dd_breaker_pct": 0.40, "dd_warn_pct": 0.35},
        "execution": {"sl_working_type": "CONTRACT_PRICE", "sl_price_protect": True},
        "strategy_crypto_v7": {"max_slots": 3},
    }
    eng = CryptoBotEngine(settings, "BTCUSDT", {"ETHUSDT": "以太坊", "SOLUSDT": "索拉纳"}, "live", db, FakeBroker(), TelegramNotifier("", ""))
    out = eng.run_watchdog()
    assert "SOLUSDT" in out["orphans"]
    assert "ETHUSDT:TP" in out["rescued"]
    assert any(x[0] == "SOLUSDT" and x[1] == -1 for x in sl_placed)
    assert any(x[0] == "ETHUSDT" for x in tp_placed)
    assert "SOLUSDT" in db.get_open_positions()


def test_e3_equity_wallet_error_raises_and_watchdog_requires_two_confirmations(tmp_path: Path):
    """E3: 美股钱包读取失败必须抛错（绝不返空列表），看门狗异常中止对账且连续 2 次确认无仓才平仓。"""
    uni = [SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us")]
    adapter = BinanceEquitySpotAdapter(universe=uni, api_key="k", api_secret="s")
    adapter._signed_request = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("502 Bad Gateway"))
    with pytest.raises(RuntimeError, match="读取钱包余额全部失败"):
        adapter.get_exchange_positions()

    db = StateDB(str(tmp_path / "us.db"))
    db.upsert_position(
        PositionRecord(
            symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=10.0,
            entry_price=120.0, initial_sl=110.0, cur_sl=110.0, tp_price=None,
            peak_fav=125.0, sl_order_id="CLIENT_GUARD", tp_order_id="", entry_date="2026-12-01",
        )
    )

    class FlakyBroker:
        supports_native_stop_loss = False
        def __init__(self):
            self.fail = True
            self.empty = False
        def get_exchange_positions(self):
            if self.fail:
                raise RuntimeError("wallet timeout")
            return {} if self.empty else {"NVDAUSDT": {"qty": 10.0}}
        def get_open_orders(self):
            return []
        def cancel_all_orders(self, sym):
            return None
        def get_recent_exit_fill(self, sym, since_ms, direction=1):
            return {"avg_price": 111.5, "filled_qty": 10.0, "fee_usdt": 1.1}
        def get_last_price(self, sym):
            return 111.5
        def get_account_snapshot(self):
            return AccountSnapshot(10000.0, 10000.0, 0.0, 0.0, 0)
        def get_capital_flows(self, start_time_ms=None):
            return []
        def get_funding_income(self, start_time_ms=None):
            return []

    brk = FlakyBroker()
    settings = {"capital": {"capital_cap_usdt": 0.0, "max_dd_breaker_pct": 0.35}, "execution": {}, "strategy_us_v4": {}}
    eng = SopBotEngine(settings, {}, uni, "live", db, brk, None, TelegramNotifier("", ""))

    # 1) API 异常：中止对账，持仓完好无损
    r1 = eng.run_watchdog()
    assert "error" in r1
    assert "NVDAUSDT" in db.get_open_positions()

    # 2) 首次返回无仓：不立刻平仓，等二次确认
    brk.fail = False
    brk.empty = True
    r2 = eng.run_watchdog()
    assert r2["closed"] == []
    assert "NVDAUSDT" in db.get_open_positions()

    # 3) 第二次仍无仓：确认平仓并采用真实成交价 111.5
    r3 = eng.run_watchdog()
    assert r3["closed"] == ["NVDAUSDT"]
    assert "NVDAUSDT" not in db.get_open_positions()


def test_e4_equity_partial_fill_keeps_remaining_position_open(tmp_path: Path):
    """E4: 美股夜盘部分成交时按 filled_qty 扣减，剩余仓位保持 OPEN 不变裸仓。"""
    uni = [SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us")]
    db = StateDB(str(tmp_path / "us_e4.db"))
    db.upsert_position(
        PositionRecord(
            symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=10.0,
            entry_price=120.0, initial_sl=110.0, cur_sl=110.0, tp_price=None,
            peak_fav=125.0, sl_order_id="CLIENT_GUARD", tp_order_id="", entry_date="2026-12-01",
        )
    )

    class PartialBroker:
        supports_native_stop_loss = False
        def get_contract_specs(self, syms):
            return {"NVDAUSDT": _spec("NVDAUSDT")}
        def get_book_ticker(self, sym):
            return (108.0, 108.5)  # deep breach (< 110 * 0.995)
        def close_position_protective(self, sym, qty, spec, slip=0.0015):
            return ExecutionResult(True, sym, "EQUITY_CLOSE_EXTENDED", filled_qty=4.0, avg_price=107.8, requested_qty=qty, is_partial=True)

    settings = {"capital": {"max_dd_breaker_pct": 0.35}, "execution": {"sl_guard_rth_only": False}, "strategy_us_v4": {}}
    eng = SopBotEngine(settings, {}, uni, "live", db, PartialBroker(), None, TelegramNotifier("", ""))
    out = eng.run_client_sl_guard(force_session_open=True)
    assert len(out["triggered"]) == 1
    assert out["triggered"][0]["fully_closed"] is False
    rem_pos = db.get_open_positions().get("NVDAUSDT")
    assert rem_pos is not None
    assert rem_pos.qty == pytest.approx(6.0)


def test_e5_breaker_latches_and_liquidates_qqq_core_and_requires_resume_confirm(tmp_path: Path):
    """E5: 美股回撤触发 35% 熔断时永久锁存 paused=1、按 breaker_core_target_mult=0.0 同步清零 QQQ，且 /resume 需二次确认。"""
    uni = [SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "纳指100", "etf_pos")]
    db = StateDB(str(tmp_path / "us_e5.db"))
    db.save_nav_state_atomic(shares=10000.0, peak_nav=1.0, net_principal=10000.0, last_equity=10000.0, last_sync_ms=1, peak_equity=10000.0)
    db.set_state("nav_initialized", "1")
    db.upsert_position(
        PositionRecord(
            symbol="QQQUSDT", cn_name="纳指100", engine="CORE", qty=10.0,
            entry_price=500.0, initial_sl=0.0, cur_sl=0.0, tp_price=None,
            peak_fav=500.0, sl_order_id="MACRO_SHIELD", tp_order_id="", entry_date="2026-12-01",
        )
    )
    sold_calls = []

    class CrashBroker:
        supports_native_stop_loss = False
        def get_exchange_positions(self):
            return {"QQQUSDT": {"qty": 10.0}}
        def get_open_orders(self):
            return []
        def get_account_snapshot(self):
            return AccountSnapshot(6200.0, 1200.0, 0.0, 5000.0, 1)  # 38% DD -> trips 35%
        def get_contract_specs(self, syms):
            return {"QQQUSDT": _spec("QQQUSDT")}
        def get_book_ticker(self, sym):
            return (500.0, 500.2)
        def close_position_protective(self, sym, qty, spec, slip=0.0015):
            sold_calls.append((sym, qty))
            return ExecutionResult(True, sym, "CLOSE", filled_qty=qty, avg_price=500.0, requested_qty=qty, is_partial=False)
        def get_capital_flows(self, start_time_ms=None):
            return []
        def get_funding_income(self, start_time_ms=None):
            return []

    settings = {
        "capital": {"capital_cap_usdt": 0.0, "max_dd_breaker_pct": 0.35},
        "execution": {},
        "strategy_us_v4": {},
        "core_sweep": {"enabled": True, "symbol": "QQQUSDT", "breaker_core_target_mult": 0.0},
    }
    eng = SopBotEngine(settings, {}, uni, "paper", db, CrashBroker(), None, TelegramNotifier("", ""))
    eng.run_watchdog()
    assert db.is_paused() is True
    assert db.get_state("breaker_latched") == "1"
    assert len(sold_calls) == 1 and sold_calls[0][1] == pytest.approx(10.0)
    assert "QQQUSDT" not in db.get_open_positions()

    # /resume 在熔断锁存下必须弹二次确认而非直接恢复
    act = eng.handle_telegram_update({"message": {"text": "/resume"}})
    assert act == "RESUME_PROMPTED"
    assert db.is_paused() is True


def test_e6_mode_and_venue_isolation_guard(tmp_path: Path):
    """E6: paper 切换到 live 共用同一数据库直接拒绝，传入 allow_reset=True 才备份并重置。"""
    db = StateDB(str(tmp_path / "iso.db"))
    db.check_or_bind_runtime_identity("paper", "equity_spot")
    with pytest.raises(RuntimeError, match="模式隔离拦截"):
        db.check_or_bind_runtime_identity("live", "equity_spot", allow_reset=False)
    res = db.check_or_bind_runtime_identity("live", "equity_spot", allow_reset=True)
    assert res["mode"] == "live"


def test_e7_crypto_semi_auto_approve_and_reject_callbacks(tmp_path: Path):
    """E7: 加密 semi_auto 点击 APPROVE 真正开仓落库，点击 REJECT 标记跳过。"""
    db = StateDB(str(tmp_path / "crypto_e7.db"))
    cand1 = SignalCandidate("2026-12-09", "BTCUSDT", "比特币", "crypto", "DC", 100000.0, 96000.0, 2000.0, 2.0, 0.1, direction=1)
    cand2 = SignalCandidate("2026-12-09", "ETHUSDT", "以太坊", "crypto", "V6", 3000.0, 3150.0, 75.0, 2.5, -0.1, direction=-1)
    db.save_pending_signals([cand1, cand2], "2026-12-09", approval_status="PENDING_APPROVAL")
    rows = db.get_pending_signals("2026-12-09")
    id_btc = next(r["id"] for r in rows if r["symbol"] == "BTCUSDT")
    id_eth = next(r["id"] for r in rows if r["symbol"] == "ETHUSDT")

    class FakeCryptoBroker:
        permissions_verified = True
        def get_exchange_positions(self):
            return {}
        def get_open_orders(self):
            return []
        def get_capital_flows(self, start_time_ms=None):
            return []
        def get_funding_income(self, start_time_ms=None):
            return []
        def get_contract_specs(self, syms):
            return {s: _spec(s) for s in syms}
        def get_book_ticker(self, sym):
            return (100000.0, 100010.0) if sym == "BTCUSDT" else (3000.0, 3001.0)
        def get_account_snapshot(self):
            return AccountSnapshot(10000.0, 10000.0, 0.0, 0.0, 0)
        def ensure_account_settings(self, sym, lev, mt):
            return None
        def open_position_with_protection(self, symbol, engine, qty, initial_sl, spec, **kw):
            return ExecutionResult(True, symbol, "OPEN", filled_qty=qty, avg_price=100010.0, order_id="O1", sl_order_id="S1", order_status="FILLED")

    settings = {
        "capital": {"capital_cap_usdt": 0.0, "risk_per_trade": 0.0143, "max_single_notional_pct": 0.714, "max_total_leverage": 3.0},
        "execution": {"semi_auto_timeout_minutes": 30},
        "liquidity": {"max_spread_pct": 0.002},
        "strategy_crypto_v7": {"max_slots": 3, "v6_tp_r": 1.15},
    }
    eng = CryptoBotEngine(settings, "BTCUSDT", {"BTCUSDT": "比特币", "ETHUSDT": "以太坊"}, "semi_auto", db, FakeCryptoBroker(), TelegramNotifier("", ""))

    r_rej = eng.handle_telegram_update({"callback_query": {"id": "cb1", "data": f"REJECT:{id_eth}", "message": {"message_id": 1}}})
    assert r_rej == "REJECTED"
    assert db.get_pending_signal_by_id(id_eth)["approval_status"] == "REJECTED"

    r_app = eng.handle_telegram_update({"callback_query": {"id": "cb2", "data": f"APPROVE:{id_btc}", "message": {"message_id": 2}}})
    assert r_app == "APPROVED"
    assert "BTCUSDT" in db.get_open_positions()


def test_p3_manual_vs_official_flow_dedup_and_full_month_dashboard_and_tg_auth(tmp_path: Path):
    """P3: 手动与官方出入金去重、看板突破 LIMIT 120 全月查询与模式徽章、Telegram from.id 拦截仍推进 offset。"""
    db = StateDB(str(tmp_path / "p3.db"))
    db.check_or_bind_runtime_identity("semi_auto", "equity_spot")

    class FlowBroker:
        def get_account_snapshot(self):
            return AccountSnapshot(11000.0, 11000.0, 0.0, 0.0, 0)
        def get_capital_flows(self, start_time_ms=None):
            now_ms = int(datetime.now(tz=timezone.utc).timestamp() * 1000)
            return [{"external_id": "FT:DUP1", "ts_ms": now_ms, "amount_usdt": 1000.0, "asset": "USDT", "source": "BINANCE_TRANSFER"}]
        def get_funding_income(self, start_time_ms=None):
            return []

    brk = FlowBroker()
    db.save_nav_state_atomic(shares=10000.0, peak_nav=1.0, net_principal=10000.0, last_equity=10000.0, last_sync_ms=1, peak_equity=10000.0)
    db.set_state("nav_initialized", "1")
    apply_manual_capital_flow(db, brk, "live", 1000.0, note="手动登记")
    nav_st = sync_capital_and_nav(db, brk, None, "live", "TEST", 0.0, 0.35, notify_flows=False)
    # 官方流水与刚手动登记的 +1000U 去重，不得重复计为 +2000U
    assert nav_st.new_flows == []
    assert nav_st.net_principal == pytest.approx(11000.0)

    # 看板全月快照不受 LIMIT 120 截断（写入 150 条当月快照，月初 10000 -> 月末 11490）
    ym = datetime.now(tz=timezone.utc).strftime("%Y-%m")
    for i in range(150):
        eq_v = 10000.0 + i * 10.0
        nav_v = eq_v / 10000.0
        db.record_equity_snapshot(eq_v, eq_v, eq_v, 0.0, 0.0, 0, nav=nav_v, peak_nav=nav_v, shares=10000.0, net_principal=10000.0)
    with db._connect() as conn:
        conn.execute("UPDATE equity_snapshots SET ts = ? || '-01T00:00:00Z'", (ym,))
    ov = _read_db_overview(db.db_path)
    # 完整月首条是 10000，末条是 11490 -> twr 约 +14.9%（若被 LIMIT 120 截断则起点会变成 10300，仅约 +11.55%）
    assert ov["monthly"]["twr_ret_pct"] == pytest.approx(14.9, abs=0.1)
    html_out = render_dashboard_html(ov, [])
    assert "SEMI_AUTO" in html_out

    # Telegram from.id 白名单拦截仍推进 last_seen_update_id
    tg = TelegramNotifier(bot_token="fake:tok", chat_id="100", allowed_user_ids=["999"])

    class FakeResp:
        def raise_for_status(self): pass
        def json(self):
            return {"result": [
                {"update_id": 501, "message": {"chat": {"id": 100}, "from": {"id": 888}, "text": "/flatten"}},
                {"update_id": 502, "message": {"chat": {"id": 100}, "from": {"id": 999}, "text": "/status"}},
            ]}

    tg.session.get = lambda *a, **kw: FakeResp()
    allowed = tg.poll_updates()
    assert len(allowed) == 1 and allowed[0]["update_id"] == 502
    assert tg.last_seen_update_id == 502


def test_p3_engine_c_does_not_exit_on_same_entry_day():
    """P3: 引擎 C 入场当日收盘不提前触发 close > SMA5 平仓，与回测次日评估 1:1 对齐。"""
    strat = StrategyUsV4({"enable_b": False})
    bars = [
        Bar(i * 86400000, i * 86400000 + 1, f"2026-01-{i+1:02d}" if i < 28 else f"2026-{(i//28)+1:02d}-{(i%28)+1:02d}", 2026, 100.0, 105.0, 99.0, 104.0, 1e6)
        for i in range(220)
    ]
    sig_date = bars[-1].date_str
    pos_same_day = PositionRecord("NVDAUSDT", "英伟达", "C", 1.0, 100.0, 90.0, 90.0, None, 104.0, "", "", entry_date=sig_date, hold_days=0)
    uni = [SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us")]
    ev = strat.evaluate_post_close({"NVDAUSDT": bars}, bars, bars, bars, uni, {"NVDAUSDT": pos_same_day})
    assert ev.exit_plans == []


def test_p2_live_evaluate_and_daily_mtm_portfolio_parity():
    """P2/P1: 验证 simulate_portfolio 逐日盯市回撤口径输出及实盘 evaluate_4h_close 零报错路径。"""
    from bot.core.strategy_crypto_v7 import StrategyCryptoV7, make_bar_4h
    from bot.core.strategy_us_v3b import BacktestTrade

    strat = StrategyUsV4({"enable_b": False})
    bars = [
        Bar(i * 86400000, i * 86400000 + 86399999, f"2025-01-{(i%28)+1:02d}", 2025, 100.0, 102.0, 95.0, 96.0 if i == 5 else 100.0, 1e6)
        for i in range(10)
    ]
    tr = BacktestTrade(
        symbol="NVDAUSDT", cn_name="英伟达", cat="tech_us", eng="A",
        sig_idx=0, entry_idx=1, exit_idx=8,
        entry_ms=bars[1].open_time_ms, exit_ms=bars[8].open_time_ms,
        entry_date=bars[1].date_str, exit_date=bars[8].date_str,
        entry_year=2025, exit_year=2025,
        entry_price=100.0, exit_price=102.0, initial_sl=98.0, risk_dist=2.0,
        hold_days=7.0, gross_r=1.0, fee_r=0.05, rs63_at_sig=0.2, atr_pct_at_sig=3.0,
    )
    res = strat.simulate_portfolio([tr], bars_by_symbol={"NVDAUSDT": bars}, min_year=2025, max_year=2025, risk_per_trade=0.015)
    assert "dailyMtmMaxDdPct" in res
    # 第 5 日浮亏 -4 / 2 = -2R -> 逐日盯市回撤应 >= 2.5%（平仓结算口径回撤为 0%）
    assert res["maxDdPct"] == 0.0
    assert res["dailyMtmMaxDdPct"] >= 2.5

    # 验证加密实盘 evaluate_4h_close 调用路径正常返回
    c_strat = StrategyCryptoV7({})
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    b4 = [make_bar_4h(t0 + i * 14400000, t0 + (i + 1) * 14400000 - 1, 100.0 + i * 0.05, 101.0 + i * 0.05, 99.5 + i * 0.05, 100.5 + i * 0.05, 1000.0) for i in range(300)]
    ev_c = c_strat.evaluate_4h_close({"BTCUSDT": b4}, {"BTCUSDT": "比特币"}, {}, {}, benchmark_symbol="BTCUSDT")
    assert ev_c.bar_open_ms == b4[-1].open_time_ms



def test_algo_open_orders_merge_and_cancel_all_orders():
    """验证币安 Algo Order API: get_open_orders 合并普通挂单与 Algo 条件单，cancel_all_orders 双端全撤。"""
    adapter = BinanceFuturesAdapter(api_key="k", api_secret="s", base_url="https://demo-fapi.binance.com")
    assert adapter.base_url == "https://demo-fapi.binance.com"
    calls: List[tuple] = []

    def fake_signed(method, path, params=None):
        p = dict(params or {})
        calls.append((method, path, p))
        if method == "GET" and path == "/fapi/v1/openOrders":
            return [{"symbol": "BTCUSDT", "orderId": 101, "type": "LIMIT", "side": "SELL"}]
        if method == "GET" and path == "/fapi/v1/openAlgoOrders":
            return [
                {
                    "symbol": "BTCUSDT",
                    "algoId": 88801,
                    "orderType": "STOP_MARKET",
                    "side": "SELL",
                    "triggerPrice": "60000.0",
                }
            ]
        return {"code": 200, "msg": "success"}

    adapter._signed_request = fake_signed
    merged = adapter.get_open_orders("BTCUSDT")
    assert len(merged) == 2
    assert merged[0]["type"] == "LIMIT"
    assert merged[1]["type"] == "STOP_MARKET"
    assert merged[1]["orderId"] == "ALGO:88801"
    assert merged[1]["stopPrice"] == "60000.0"
    assert merged[1]["isAlgo"] is True

    calls.clear()
    adapter.cancel_all_orders("BTCUSDT")
    paths = [(m, p) for m, p, _ in calls]
    assert ("DELETE", "/fapi/v1/allOpenOrders") in paths
    assert ("DELETE", "/fapi/v1/algoOpenOrders") in paths


def test_verify_futures_testnet_url_guard():
    """验证测试网演练脚本严禁连接实盘 fapi.binance.com，仅放行官方测试网基址。"""
    from bot.verify_futures_testnet import validate_testnet_url

    assert validate_testnet_url("https://demo-fapi.binance.com/") == "https://demo-fapi.binance.com"
    assert validate_testnet_url("https://testnet.binancefuture.com") == "https://testnet.binancefuture.com"
    with pytest.raises(RuntimeError, match="安全拦截"):
        validate_testnet_url("https://fapi.binance.com")
    with pytest.raises(RuntimeError, match="安全拦截"):
        validate_testnet_url("https://api.binance.com")


def test_verify_equity_spot_micro_notional_guard():
    """验证 3B-2 美股极小额实单脚本严格限制名义金额在 [6, 25] USDC 内。"""
    from bot.verify_equity_spot_micro import validate_micro_notional

    assert validate_micro_notional(10.0) == 10.0
    with pytest.raises(RuntimeError, match="安全拦截"):
        validate_micro_notional(30.0)
    with pytest.raises(RuntimeError, match="安全拦截"):
        validate_micro_notional(2.0)
