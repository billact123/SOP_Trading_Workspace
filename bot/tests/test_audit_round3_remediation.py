"""三轮审计整改全量回归单测：覆盖 6 项 P1（R3-P1-1..6）与关键 P2（R3-P2-1..12）。"""

from __future__ import annotations

import base64
import json
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, time as dtime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from bot.core.capital_ledger import apply_manual_capital_flow, sync_capital_and_nav
from bot.core.models import (
    AccountSnapshot,
    Bar,
    ContractSpec,
    ExecutionResult,
    PositionRecord,
    SymbolConfig,
)
from bot.core.strategy_us_v3b import StrategyUsV4
from bot.crypto_runner import CryptoBotEngine, touch_daemon_heartbeat as crypto_touch_hb
from bot.data.calendar_us import ET_TZ, is_us_equity_23x5_open
from bot.data.market_data import MarketDataFetcher
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.exchange.binance_futures import BinanceFuturesAdapter
from bot.notify.telegram_bot import TelegramNotifier
from bot.runner import SopBotEngine, touch_daemon_heartbeat as us_touch_hb
from bot.storage.state_db import StateDB
from bot.web.dashboard import _read_db_overview, create_dashboard_server


class _CaptureNotifier:
    def __init__(self) -> None:
        self.messages: List[str] = []
        self.last_poll_succeeded: bool = True
        self.last_seen_update_id: Optional[int] = None

    def send_message(self, text: str, reply_markup=None) -> bool:
        self.messages.append(text)
        return True

    def flush(self, timeout: float = 5.0) -> None:
        return None


def test_r3_p1_1_flow_api_error_disables_peak_nav_update_and_breaker(tmp_path: Path):
    """R3-P1-1: 流水接口部分/全部报错时标记 flow_sync_degraded=True，禁更 peak_nav、禁触发熔断且首启不锁 nav_initialized。"""
    db_first = StateDB(str(tmp_path / "first_boot.db"))

    class _DegradedBroker:
        def __init__(self) -> None:
            self.balance = 10000.0
            self.last_flow_fetch_had_error = False

        def get_capital_flows(self, start_time_ms=None):
            self.last_flow_fetch_had_error = True
            return []

        def get_funding_income(self, start_time_ms=None):
            return []

        def get_account_snapshot(self):
            return AccountSnapshot(self.balance, self.balance, 0.0, 0.0, 0)

    b1 = _DegradedBroker()
    st_first = sync_capital_and_nav(db_first, b1, _CaptureNotifier(), "live", "SOP_US_v4", 0.0, 0.35)
    assert st_first.flow_sync_degraded is True
    assert db_first.get_state("nav_initialized", "") == ""

    # 已建账库遭遇流水分片异常：模拟转入 +10000 但划转接口报错（防止 peak_nav 被污染）
    db_live = StateDB(str(tmp_path / "live_degraded.db"))
    b2 = _DegradedBroker()
    b2.last_flow_fetch_had_error = False

    class _CleanThenFailBroker(_DegradedBroker):
        def __init__(self) -> None:
            super().__init__()
            self.fail_flows = False

        def get_capital_flows(self, start_time_ms=None):
            if self.fail_flows:
                self.last_flow_fetch_had_error = True
                return []
            self.last_flow_fetch_had_error = False
            return []

    bf = _CleanThenFailBroker()
    sync_capital_and_nav(db_live, bf, _CaptureNotifier(), "live", "SOP_US_v4", 0.0, 0.35)
    assert db_live.get_state("nav_initialized", "") == "1"
    sync_ms_clean = db_live.get_state("nav_last_sync_ms", "0")

    # 发生大额入金但流水接口异常 -> peak_nav 不得被拉高至 2.0，且 nav_last_sync_ms 不推进
    bf.fail_flows = True
    bf.balance = 20000.0
    st_dep_err = sync_capital_and_nav(db_live, bf, _CaptureNotifier(), "live", "SOP_US_v4", 0.0, 0.35)
    assert st_dep_err.flow_sync_degraded is True
    assert abs(st_dep_err.peak_nav - 1.0) < 1e-6
    assert db_live.get_state("nav_last_sync_ms", "0") == sync_ms_clean

    # 发生大额提现 -50% 但流水接口抛异常 -> 不得误触发 35% 熔断
    def _raise_flows(start_time_ms=None):
        raise RuntimeError("API 502")

    bf.get_capital_flows = _raise_flows  # type: ignore[method-assign]
    bf.balance = 5000.0
    st_wd_err = sync_capital_and_nav(db_live, bf, _CaptureNotifier(), "live", "SOP_US_v4", 0.0, 0.35)
    assert st_wd_err.flow_sync_degraded is True
    assert st_wd_err.tripped is False


def test_r3_p1_2_legacy_nav_init_ms_and_uninit_manual_deposit(tmp_path: Path):
    """R3-P1-2: 存量库缺失 nav_init_ms 自动补齐；未建账 live 库执行 /deposit 不得双倍份额。"""
    db_path = tmp_path / "legacy_missing_init_ms.db"
    db = StateDB(str(db_path))
    db.record_equity_snapshot(10000.0, 10000.0, 10000.0, 0.0, 0.0, 0, nav=1.0, peak_nav=1.0, shares=10000.0, net_principal=10000.0)
    db.set_state("nav_initialized", "1")
    db.set_state("nav_shares", "10000.0")
    db.set_state("nav_backfilled_v2", "1")
    with db._connect() as conn:
        conn.execute("DELETE FROM bot_state WHERE key = 'nav_init_ms'")

    db_reopened = StateDB(str(db_path))
    assert int(float(db_reopened.get_state("nav_init_ms", "0"))) > 0

    # 未建账 live 库先执行 /deposit 10000（此时交易所 balance 已包含这 10000）
    db_new = StateDB(str(tmp_path / "fresh_manual.db"))

    class _StaticLiveBroker:
        def __init__(self, bal: float) -> None:
            self.bal = bal

        def get_account_snapshot(self):
            return AccountSnapshot(self.bal, self.bal, 0.0, 0.0, 0)

    res = apply_manual_capital_flow(db_new, _StaticLiveBroker(10000.0), "live", 10000.0)
    assert abs(res["shares"] - 10000.0) < 1e-4
    assert abs(res["nav"] - 1.0) < 1e-6
    assert abs(res["net_principal"] - 10000.0) < 1e-4


def test_r3_p1_3_equity_spot_fdusd_busd_and_freeze_balance(monkeypatch):
    """R3-P1-3: 美股现货快照纳入 FDUSD/BUSD 与 freeze 余额计入总净值，available_balance 仍严格仅计 Funding free。"""
    uni = [SymbolConfig(symbol="NVDAUSDT", yahoo="NVDA", stooq="nvda.us", cn_name="英伟达", category="tech_us")]
    adapter = BinanceEquitySpotAdapter(uni, api_key="k", api_secret="s")

    def fake_signed(method: str, path: str, params=None) -> Any:
        if path == "/sapi/v1/asset/get-funding-asset":
            return [
                {"asset": "USDC", "free": "4000.0", "locked": "500.0", "freeze": "200.0"},
                {"asset": "FDUSD", "free": "1000.0", "locked": "0.0", "freeze": "100.0"},
            ]
        if path == "/sapi/v3/asset/getUserAsset":
            return [{"asset": "BUSD", "free": "300.0", "locked": "0.0", "freeze": "0.0"}]
        if path == "/sapi/v1/equity/unsettled-balance":
            return [{"asset": "FDUSD", "unsettledBalance": "50.0"}]
        return []

    monkeypatch.setattr(adapter, "_signed_request", fake_signed)
    snap = adapter.get_account_snapshot()
    # available_balance = Funding free = 4000 + 1000 = 5000
    assert abs(snap.available_balance - 5000.0) < 1e-6
    # total_margin_balance = 4700 + 1100 + 300 + 50 = 6150
    assert abs(snap.total_margin_balance - 6150.0) < 1e-6


def test_r3_p1_4_sl_guard_isolation_and_wallet_delta_no_double_sell(tmp_path: Path, monkeypatch):
    """R3-P1-4: 15s 守护单只平仓抛异常不阻断其余持仓止损；延长盘查单 0 成交时按资金钱包减幅补记，严禁重卖。"""
    db = StateDB(str(tmp_path / "sl_guard.db"))
    for sym in ("NVDAUSDT", "AAPLUSDT"):
        db.open_new_position(
            PositionRecord(
                symbol=sym, cn_name=sym, engine="A", qty=5.0, entry_price=150.0,
                initial_sl=140.0, cur_sl=145.0, tp_price=None, peak_fav=152.0,
                sl_order_id="CLIENT_GUARD", tp_order_id="", entry_date="2026-12-01",
            )
        )

    class _FailFirstBroker:
        supports_native_stop_loss = False

        def __init__(self) -> None:
            self.closed: List[str] = []

        def get_contract_specs(self, symbols=None):
            return {
                s: ContractSpec(s, "TRADING", "US_EQUITY_SPOT", 0.01, 0.001, 0.001, 5.0)
                for s in (symbols or [])
            }

        def get_book_ticker(self, symbol: str):
            # 深击穿 (>0.5%) 单次立即平仓
            return (140.0, 140.1)

        def close_position_protective(self, symbol: str, pos_qty: float, spec: ContractSpec, exit_slippage_pct: float = 0.0015):
            if symbol == "AAPLUSDT":
                raise RuntimeError("AAPL simulated network failure")
            self.closed.append(symbol)
            return ExecutionResult(True, symbol, "EQUITY_CLOSE_EXTENDED", filled_qty=pos_qty, avg_price=140.0)

    brk = _FailFirstBroker()
    notifier = _CaptureNotifier()
    eng = SopBotEngine(
        {"execution": {"mode": "live", "venue": "equity_spot"}, "capital": {"max_dd_breaker_pct": 0.35}},
        {}, [], "live", db, brk, None, notifier,
    )
    res = eng.run_client_sl_guard(force_session_open=True)
    assert brk.closed == ["NVDAUSDT"]
    assert len(res["triggered"]) == 1
    assert db.get_open_positions()["AAPLUSDT"].qty == 5.0
    assert any("AAPLUSDT" in m for m in notifier.messages)

    # 验证延长时段查单滞后返回 0 时，通过资金钱包股数扣减精准识别已成交，禁止第二档重卖
    uni = [SymbolConfig(symbol="NVDAUSDT", yahoo="NVDA", stooq="nvda.us", cn_name="英伟达", category="tech_us")]
    adapter = BinanceEquitySpotAdapter(uni, api_key="k", api_secret="s")
    monkeypatch.setattr("bot.exchange.binance_equity_spot.is_nyse_rth_now", lambda: False)
    monkeypatch.setattr(adapter, "cancel_all_orders", lambda s: None)
    monkeypatch.setattr(adapter, "get_book_ticker", lambda s: (140.0, 140.1))

    funding_reads = {"n": 0}
    place_calls: List[Dict[str, Any]] = []

    def fake_signed(method: str, path: str, params=None):
        if path == "/sapi/v1/asset/get-funding-asset":
            funding_reads["n"] += 1
            assert funding_reads["n"] == 1 + len(place_calls)
            # 第1次(下单前) 10 股，第2次(Tier-1 查单后) 已减少为 0 股
            qty_str = "10.0" if funding_reads["n"] == 1 else "0.0"
            return [{"asset": "EQ_NVDA", "stockTicker": "NVDA", "free": qty_str, "locked": "0"}]
        if path == "/sapi/v1/equity/order/place":
            place_calls.append(dict(params or {}))
            return {"status": "S", "orderId": "S1"}
        if path in ("/sapi/v1/equity/order/detail", "/sapi/v1/equity/order/history"):
            return {"status": "NEW", "filledQty": "0", "avgFilledPrice": "0"}
        return {}

    monkeypatch.setattr(adapter, "_signed_request", fake_signed)
    spec = ContractSpec("NVDAUSDT", "TRADING", "US_EQUITY_SPOT", 0.01, 0.001, 0.001, 5.0)
    close_res = adapter.close_position_protective("NVDAUSDT", 10.0, spec)
    assert close_res.success is True
    assert funding_reads["n"] == 2
    assert abs(close_res.filled_qty - 10.0) < 1e-6
    assert len(place_calls) == 1  # 严禁发第二笔重复卖单


def test_r3_p1_5_and_6_cold_start_macro_guard_and_core_cash_freeing_clamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """R3-P1-5 & R3-P1-6: 空 last_macro_json 禁买 QQQ；卫星腾挪小额资金不低于 minNotional 且支持卖后 maxAfford 重截断。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    db = StateDB(str(tmp_path / "core_guard.db"))
    uni = [
        SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "纳指100ETF", "etf_pos"),
        SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us"),
    ]

    class _CoreCashBroker:
        supports_native_stop_loss = False

        def __init__(self) -> None:
            self.avail = 970.0
            self.equity = 10000.0
            self.core_sold_qty = 0.0
            self.opened_by_sym: Dict[str, float] = {}

        def get_contract_specs(self, symbols=None):
            return {
                "QQQUSDT": ContractSpec("QQQUSDT", "TRADING", "US_EQUITY_SPOT", 0.01, 0.001, 0.001, 5.0),
                "NVDAUSDT": ContractSpec("NVDAUSDT", "TRADING", "US_EQUITY_SPOT", 0.01, 0.001, 0.001, 5.0),
            }

        def get_book_ticker(self, symbol: str):
            return (500.0, 500.05) if symbol == "QQQUSDT" else (100.0, 100.0)

        def get_account_snapshot(self):
            return AccountSnapshot(self.equity, self.avail, 0.0, 9000.0, 1)

        def get_exchange_positions(self):
            rem = 18.0 - self.core_sold_qty
            return {"QQQUSDT": {"qty": rem, "entryPrice": 480.0}} if rem > 1e-8 else {}

        def get_24h_quote_volumes(self):
            return {"NVDAUSDT": 500_000_000.0, "QQQUSDT": 500_000_000.0}

        def get_open_orders(self, symbol=None):
            return []

        def ensure_account_settings(self, *args, **kwargs):
            return None

        def close_position_protective(self, symbol: str, pos_qty: float, spec: ContractSpec, exit_slippage_pct: float = 0.0015):
            self.core_sold_qty += pos_qty
            self.avail += pos_qty * 500.0
            return ExecutionResult(True, symbol, "EQUITY_CLOSE_EXTENDED", filled_qty=pos_qty, avg_price=500.0)

        def open_position_with_protection(self, symbol: str, engine: str, qty: float, initial_sl: float, spec: ContractSpec, **kwargs):
            self.opened_by_sym[symbol] = qty
            return ExecutionResult(True, symbol, "OPEN", filled_qty=qty, avg_price=100.0, sl_order_id="CLIENT_GUARD")

    brk = _CoreCashBroker()
    settings = {
        "execution": {"mode": "live", "venue": "equity_spot", "entry_retry_slippage_pct": 0.0025},
        "capital": {"capital_cap_usdt": 0.0, "risk_per_trade": 0.015, "max_single_notional_pct": 0.10, "max_total_leverage": 1.0},
        "core_sweep": {"enabled": True, "symbol": "QQQUSDT"},
        "liquidity": {"max_spread_pct": 0.01},
        "strategy_us_v4": {"cap_a": 4, "cap_b": 0, "cap_c": 2},
    }
    eng = SopBotEngine(settings, {}, uni, "live", db, brk, None, _CaptureNotifier())

    # 1) R3-P1-5: last_macro_json 为空时不得冷启动买入 QQQ
    reb = eng._rebalance_core_sweep("2026-12-09", dry_run=False)
    assert reb["action"] == "SKIP_MACRO_UNINITIALIZED"

    # 2) R3-P1-6a: 小额资金缺口 (< minNotional 5U) 时按 minNotional*1.02 卖出 QQQ 补足后全额成交
    db.set_state("last_macro_json", json.dumps({"regime": 2}))
    db.open_new_position(
        PositionRecord("QQQUSDT", "纳指100ETF", "CORE", 18.0, 480.0, 0.0, 0.0, None, 500.0, "MACRO_SHIELD", "", "2026-12-01")
    )
    brk.avail = 1001.0  # need_cash ~ 1003.75U, deficit ~ 2.75U < 5U min_notional
    from bot.core.models import SignalCandidate

    cand_a = SignalCandidate(
        signal_date="2026-12-08", symbol="NVDAUSDT", cn_name="英伟达", category="tech_us", engine="A",
        signal_close=100.0, initial_sl=85.0, atr14=4.0, atr_pct=4.0, rs63=0.1, sma5=99.0, reason="突破",
    )
    db.save_pending_signals([cand_a], "2026-12-09", approval_status="AUTO")
    open_res_a = eng.run_market_open(exec_date_override="2026-12-09")
    assert len(open_res_a["opened"]) == 1
    assert brk.core_sold_qty * 500.0 >= 5.0
    assert abs(brk.opened_by_sym["NVDAUSDT"] - 10.0) < 1e-6

    # 3) R3-P1-6b: 无 QQQ 补足且余额略低时按 maxAfford 截断放行而非整单被拒
    db.mark_position_closed("NVDAUSDT")
    db.mark_position_closed("QQQUSDT")
    brk.core_sold_qty = 18.0
    brk.avail = 995.0
    brk.opened_by_sym.clear()
    cand_b = SignalCandidate(
        signal_date="2026-12-09", symbol="NVDAUSDT", cn_name="英伟达", category="tech_us", engine="A",
        signal_close=100.0, initial_sl=85.0, atr14=4.0, atr_pct=4.0, rs63=0.1, sma5=99.0, reason="突破",
    )
    db.save_pending_signals([cand_b], "2026-12-10", approval_status="AUTO")
    open_res = eng.run_market_open(exec_date_override="2026-12-10")
    assert len(open_res["opened"]) == 1
    assert 9.8 <= brk.opened_by_sym["NVDAUSDT"] < 10.0  # 被 maxAfford 截断而非被 10.0 拒单


def test_r3_p2_1_to_12_cooldown_data_calendar_futures_tg_and_dashboard(tmp_path: Path, monkeypatch):
    """集中回归 R3-P2-1..12: 冷却持久化、TwelveData 未收盘柱、VIX 备源、23/5 休市、userTrades 最新单、TG flush/积压、跨月净值与看板 503。"""
    # 1) R3-P2-2 Calendar: 19:00-20:00 ET 清算时段 & 全天休市日
    assert is_us_equity_23x5_open(datetime(2026, 12, 8, 19, 30, tzinfo=ET_TZ)) is False
    assert is_us_equity_23x5_open(datetime(2026, 12, 8, 20, 30, tzinfo=ET_TZ)) is True
    assert is_us_equity_23x5_open(datetime(2026, 12, 25, 11, 0, tzinfo=ET_TZ)) is False  # Christmas holiday

    # 2) R3-P2-2 MarketDataFetcher VIX 异常回退备源
    fetcher = MarketDataFetcher(cache_dir=str(tmp_path / "ohlcv"), provider="auto")
    monkeypatch.setattr(fetcher, "fetch_fred_vix_daily", lambda: [Bar(1, 2, "2026-12-08", 2026, 999.0, 999.0, 999.0, 999.0, 0.0)])
    monkeypatch.setattr(fetcher, "fetch_yahoo_daily", lambda t: [Bar(1, 2, "2026-12-08", 2026, 18.5, 18.5, 18.5, 18.5, 0.0)])
    v_bars, v_note = fetcher.fetch_and_validate("^VIX", strict_vix_range=True, expected_date="2026-12-08")
    assert v_bars[-1].close == 18.5
    assert "Yahoo" in v_note

    # 3) R3-P2-3 BinanceFuturesAdapter.get_recent_exit_fill 仅聚合最新 closing orderId 且忽略 BNB 手续费单位
    f_adapter = BinanceFuturesAdapter(api_key="k", api_secret="s")
    monkeypatch.setattr(
        f_adapter,
        "_signed_request",
        lambda m, p, params=None: [
            {"side": "SELL", "orderId": 100, "time": 1000, "qty": "1.0", "price": "100.0", "commission": "0.05", "commissionAsset": "USDT"},
            {"side": "SELL", "orderId": 200, "time": 2000, "qty": "2.0", "price": "110.0", "commission": "0.002", "commissionAsset": "BNB"},
        ],
    )
    fill = f_adapter.get_recent_exit_fill("ETHUSDT", since_ms=500, direction=1)
    assert fill is not None
    assert abs(fill["avg_price"] - 110.0) < 1e-6
    assert abs(fill["filled_qty"] - 2.0) < 1e-6
    assert fill["fee_usdt"] == 0.0  # BNB 不混作 USDT

    # 4) R3-P2-6 & R3-P2-7 Telegram flush 等待在途任务完成 + 首启拉取失败不设 tg_offset_initialized
    tg = TelegramNotifier(bot_token="123:abc", chat_id="999", async_queue=True)
    finished = {"done": False}

    def slow_send(text, reply_markup=None):
        time.sleep(0.12)
        finished["done"] = True
        return True

    tg._send_sync = slow_send  # type: ignore[method-assign]
    tg.send_message("test flush")
    tg.flush(timeout=2.0)
    assert finished["done"] is True

    db_tg = StateDB(str(tmp_path / "tg_fail.db"))
    tg.last_poll_succeeded = False
    tg.poll_updates = lambda offset=None: []  # type: ignore[method-assign]
    eng_cr = CryptoBotEngine({"execution": {"mode": "paper"}, "capital": {"max_dd_breaker_pct": 0.40}}, "BTCUSDT", {}, "paper", db_tg, None, tg)
    assert eng_cr.process_telegram_updates() == 0
    assert db_tg.get_state("tg_offset_initialized", "") == ""

    # 5) R3-P2-9 跨月 23:55 -> 00:05 快照与流水窗口对齐 + R3-P3-3 剔除 pending_* 与拒绝占位密码
    db_m_path = tmp_path / "cross_month.db"
    db_m = StateDB(str(db_m_path))
    ym_now = datetime.now(tz=timezone.utc).strftime("%Y-%m")
    y_i, m_i = int(ym_now[:4]), int(ym_now[5:7])
    prev_ym = f"{y_i - 1:04d}-12" if m_i == 1 else f"{y_i:04d}-{m_i - 1:02d}"
    with db_m._connect() as conn:
        # 上月末最后快照 10000U
        conn.execute(
            "INSERT INTO equity_snapshots(ts, real_equity, effective_equity, peak_equity, dd_pct, total_notional, leverage, active_count, nav, peak_nav, shares, net_principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"{prev_ym}-28T23:50:00Z", 10000.0, 10000.0, 10000.0, 0.0, 0.0, 0.0, 0, 1.0, 1.0, 10000.0, 10000.0),
        )
        # 上月末 23:55 入金 +1000U（在上月快照之后、本月快照之前）
        conn.execute(
            "INSERT INTO capital_flows(ts, flow_date, direction, amount_usdt, asset, source, external_id, nav_before, shares_delta, equity_after, note, created_at) VALUES (?, ?, 'DEPOSIT', 1000.0, 'USDT', 'BINANCE_TRANSFER', 'FT:CM1', 1.0, 1000.0, 11000.0, '跨月补仓', ?)",
            (f"{prev_ym}-28T23:55:00Z", f"{prev_ym}-28", f"{prev_ym}-28T23:55:00Z"),
        )
        # 本月首张快照 11000U（无交易盈亏）
        conn.execute(
            "INSERT INTO equity_snapshots(ts, real_equity, effective_equity, peak_equity, dd_pct, total_notional, leverage, active_count, nav, peak_nav, shares, net_principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"{ym_now}-01T00:05:00Z", 11000.0, 11000.0, 11000.0, 0.0, 0.0, 0.0, 0, 1.0, 1.0, 11000.0, 11000.0),
        )
    db_m.set_state("pending_resume_json", '{"token":"secret123"}')
    attr = db_m.get_monthly_attribution(ym_now)
    assert abs(attr["strategy_pnl_usdt"]) < 1e-6
    ov = _read_db_overview(db_m_path)
    assert "pending_resume_json" not in ov["state"]
    assert abs(ov["monthly"]["strategy_pnl_usdt"]) < 1e-6

    with pytest.raises(ValueError):
        create_dashboard_server("127.0.0.1", 0, str(db_m_path), str(tmp_path), "admin", "请改为至少12位强密码")

    # 6) R3-P2-11 StateDB._connect() 自动 close() 验证
    with db_m._connect() as c_chk:
        c_chk.execute("SELECT 1").fetchone()
    with pytest.raises(sqlite3.ProgrammingError):
        c_chk.execute("SELECT 1")

    # 7) R3-P2-1 美股 3 日冷却接线：raw_signal_symbols 次日被冷却拦截
    base_dt = datetime(2026, 1, 2, tzinfo=timezone.utc)
    us_bars: List[Bar] = []
    for k in range(220):
        d = base_dt.fromordinal(base_dt.toordinal() + k)
        ts_ms = int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)
        px = 100.0 + k * 0.2
        us_bars.append(Bar(ts_ms, ts_ms + 86399999, d.strftime("%Y-%m-%d"), d.year, px - 1.0, px + 2.0, px - 2.0, px, 1_000_000.0))
    # 制造最后一根大阳线放量唐奇安突破
    last_b = us_bars[-1]
    us_bars[-1] = Bar(last_b.open_time_ms, last_b.close_time_ms, last_b.date_str, last_b.year, last_b.close + 1.0, last_b.close + 15.0, last_b.close, last_b.close + 14.0, 5_000_000.0)
    qqq_v = [Bar(b.open_time_ms, b.close_time_ms, b.date_str, b.year, 400.0 + idx * 0.1, 401.0 + idx * 0.1, 399.0 + idx * 0.1, 400.0 + idx * 0.1, 1_000_000.0) for idx, b in enumerate(us_bars)]
    spy_v = [Bar(b.open_time_ms, b.close_time_ms, b.date_str, b.year, 500.0, 501.0, 499.0, 500.0, 1_000_000.0) for b in us_bars]
    vix_v = [Bar(b.open_time_ms, b.close_time_ms, b.date_str, b.year, 15.0, 15.5, 14.5, 15.0, 0.0) for b in us_bars]
    strat_v4 = StrategyUsV4({"min_atr_pct": 1.0, "cooldown_bars": 3})
    uni_v4 = [SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us")]
    ev1 = strat_v4.evaluate_post_close({"NVDAUSDT": us_bars}, qqq_v, spy_v, vix_v, uni_v4, {}, last_signal_dates={})
    assert "NVDAUSDT" in ev1.raw_signal_symbols
    ev2 = strat_v4.evaluate_post_close({"NVDAUSDT": us_bars}, qqq_v, spy_v, vix_v, uni_v4, {}, last_signal_dates={"NVDAUSDT": us_bars[-2].date_str})
    assert ev2.new_candidates == []


def test_r3_p3_7_and_8_daemon_heartbeat_and_atomic_idempotent_close(tmp_path: Path):
    """R3-P3-7 & R3-P3-8: 验证双线调度器心跳写入，以及平仓原子事务与幂等键防重放（同日多笔部分成交不互拦）。"""
    hb_us = tmp_path / "hb_us"
    hb_cr = tmp_path / "hb_cr"
    assert us_touch_hb(str(hb_us)) == str(hb_us)
    assert crypto_touch_hb(str(hb_cr)) == str(hb_cr)
    assert hb_us.exists() and int(hb_us.read_text(encoding="utf-8")) > 0
    assert hb_cr.exists() and int(hb_cr.read_text(encoding="utf-8")) > 0

    db = StateDB(str(tmp_path / "atomic_close.db"))
    pos = PositionRecord(
        symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=10.0,
        entry_price=100.0, initial_sl=90.0, cur_sl=95.0, tp_price=None,
        peak_fav=112.0, sl_order_id="CLIENT_GUARD", tp_order_id="", entry_date="2026-12-08",
    )
    db.open_new_position(pos)

    # 1) 同日两笔合法部分平仓均成功写入且不互相冲突
    ok1, _ = db.apply_close_position_atomic(
        pos=pos, exit_date="2026-12-09", exit_price=110.0, filled_qty=4.0,
        fee_usdt=0.44, funding_usdt=0.0, exit_reason="部分减仓1",
        is_fully_closed=False, remaining_qty=6.0, record_fill=True,
        idempotency_key="US_CLOSE:NVDAUSDT:OID1:10.0:4.0",
    )
    assert ok1 is True
    assert abs(db.get_open_positions()["NVDAUSDT"].qty - 6.0) < 1e-6

    # 2) 重复重放同一幂等键直接拦截
    ok_dup, _ = db.apply_close_position_atomic(
        pos=pos, exit_date="2026-12-09", exit_price=110.0, filled_qty=4.0,
        fee_usdt=0.44, funding_usdt=0.0, exit_reason="部分减仓1",
        is_fully_closed=False, remaining_qty=6.0, record_fill=True,
        idempotency_key="US_CLOSE:NVDAUSDT:OID1:10.0:4.0",
    )
    assert ok_dup is False

    # 3) 全平其余 6 股后状态变为 CLOSED，再重放也不得重复记入 trade_history / execution_fills
    pos.qty = 6.0
    ok2, _ = db.apply_close_position_atomic(
        pos=pos, exit_date="2026-12-09", exit_price=112.0, filled_qty=6.0,
        fee_usdt=0.67, funding_usdt=0.0, exit_reason="追踪止损全平",
        is_fully_closed=True, remaining_qty=0.0, record_fill=True,
        idempotency_key="US_CLOSE:NVDAUSDT:OID2:6.0:6.0",
    )
    assert ok2 is True
    assert "NVDAUSDT" not in db.get_open_positions()

    ok_after_closed, _ = db.apply_close_position_atomic(
        pos=pos, exit_date="2026-12-09", exit_price=112.0, filled_qty=6.0,
        fee_usdt=0.67, funding_usdt=0.0, exit_reason="重复全平",
        is_fully_closed=True, remaining_qty=0.0, record_fill=True,
        idempotency_key="US_CLOSE:NVDAUSDT:OID3:6.0:6.0",
    )
    assert ok_after_closed is False
    assert len(db.get_recent_trades(10)) == 2
