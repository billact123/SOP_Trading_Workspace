"""第四轮独立洁净室审计（P0–P3 全量修复）与 H1 渐进式回撤降档 / H5b ±8% 跨赛道再平衡单测。"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import pytest

from bot.core.capital_ledger import apply_manual_capital_flow, sync_capital_and_nav
from bot.core.models import AccountSnapshot, Bar, ContractSpec, ExecutionResult, PositionRecord, SignalCandidate, SymbolConfig
from bot.core.portfolio import compute_dd_throttle_multipliers, rank_and_filter_candidates
from bot.core.rebalance_monitor import evaluate_cross_account_rebalance, format_rebalance_card, try_read_latest_equity_from_db
from bot.core.strategy_crypto_v7 import StrategyCryptoV7, compute_crypto_order_plan, make_bar_4h
from bot.core.strategy_us_v3b import StrategyUsV4
from bot.crypto_runner import CryptoBotEngine
from bot.data.calendar_us import now_et, set_clock_offset_ms
from bot.data.market_data import DataIntegrityError, MarketDataFetcher
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.exchange.binance_futures import BinanceFuturesAdapter
from bot.notify.telegram_bot import TelegramNotifier
from bot.runner import SopBotEngine
from bot.storage.state_db import StateDB


class _CaptureNotifier(TelegramNotifier):
    def __init__(self) -> None:
        super().__init__(bot_token="", chat_id="")
        self.messages: List[str] = []
        self.callbacks: List[str] = []

    def send_message(self, text: str, reply_markup=None) -> bool:  # type: ignore[override]
        self.messages.append(text)
        return True

    def answer_callback_query(self, callback_query_id: str, text: str) -> bool:  # type: ignore[override]
        self.callbacks.append(text)
        return True

    def clear_inline_buttons(self, message_id: int) -> bool:  # type: ignore[override]
        return True


def test_p0_1_full_withdraw_dust_and_redeposit_never_false_breaker(tmp_path: Path):
    """P0-1: 全额提现残留 $0.05 尘埃绝不爆炸 NAV，盈利清仓后重入金开启新纪元不触发幽灵熔断；真亏损仍触发熔断。"""
    class _Broker:
        def __init__(self, bal: float) -> None:
            self.bal = bal
            self.flows: List[Dict] = []

        def get_account_snapshot(self) -> AccountSnapshot:
            return AccountSnapshot(self.bal, self.bal, 0.0, 0.0, 0)

        def get_capital_flows(self, start_time_ms=None):
            return list(self.flows)

        def get_funding_income(self, start_time_ms=None):
            return []

    # 场景 1A：全额提现残留 $0.05 尘埃 -> 跌至 $0.03 不得产生 NAV=5,000,000 或误触发熔断
    db_a = StateDB(str(tmp_path / "p0_1a.db"))
    br_a = _Broker(10000.0)
    nt_a = _CaptureNotifier()
    sync_capital_and_nav(db_a, br_a, nt_a, "live", "US", 0.0, 0.35)

    t0 = int(time.time() * 1000) + 5000
    br_a.bal = 0.05
    br_a.flows.append({"external_id": "WD:all_dust", "ts_ms": t0, "amount_usdt": -9999.95, "asset": "USDC", "source": "SUB"})
    st_dust1 = sync_capital_and_nav(db_a, br_a, nt_a, "live", "US", 0.0, 0.35)
    assert st_dust1.nav < 10.0
    assert st_dust1.peak_nav < 10.0
    assert st_dust1.tripped is False

    br_a.bal = 0.03
    st_dust2 = sync_capital_and_nav(db_a, br_a, nt_a, "live", "US", 0.0, 0.35)
    assert st_dust2.tripped is False
    assert st_dust2.dd_pct == 0.0

    # 场景 1B：盈利至 NAV=1.80 -> 清仓全额提现至 $0 -> 重新入金 $10,000 开启新纪元 (NAV=1.0, peak_nav=1.0, tripped=False)
    db_b = StateDB(str(tmp_path / "p0_1b.db"))
    br_b = _Broker(10000.0)
    nt_b = _CaptureNotifier()
    sync_capital_and_nav(db_b, br_b, nt_b, "live", "US", 0.0, 0.35)
    br_b.bal = 18000.0
    st_prof = sync_capital_and_nav(db_b, br_b, nt_b, "live", "US", 0.0, 0.35)
    assert abs(st_prof.peak_nav - 1.80) < 1e-6

    br_b.bal = 0.0
    br_b.flows.append({"external_id": "WD:clean_all", "ts_ms": t0 + 1000, "amount_usdt": -18000.0, "asset": "USDC", "source": "SUB"})
    st_zero = sync_capital_and_nav(db_b, br_b, nt_b, "live", "US", 0.0, 0.35)
    assert st_zero.tripped is False

    br_b.bal = 10000.0
    br_b.flows.append({"external_id": "DEP:redep", "ts_ms": t0 + 2000, "amount_usdt": 10000.0, "asset": "USDC", "source": "SUB"})
    st_redep = sync_capital_and_nav(db_b, br_b, nt_b, "live", "US", 0.0, 0.35)
    assert abs(st_redep.nav - 1.0) < 1e-6
    assert abs(st_redep.peak_nav - 1.0) < 1e-6
    assert st_redep.tripped is False

    # 场景 1C：正常交易真实亏损 40%（无提现）仍必须精准触发熔断
    br_b.bal = 6000.0
    st_loss = sync_capital_and_nav(db_b, br_b, nt_b, "live", "US", 0.0, 0.35)
    assert st_loss.tripped is True
    assert abs(st_loss.dd_pct - 0.40) < 1e-4


def test_p0_2_and_p2_1_simple_earn_included_and_sapi_85d_chunked():
    """P0-2 & P2-1: Simple Earn 活期余额计入总净值不误触熔断，且 >90 天 SAPI 流水自动 85 天切片防死锁。"""
    uni = [SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "纳指100", "etf_pos")]
    adapter = BinanceEquitySpotAdapter(universe=uni, api_key="k", api_secret="s")
    earn_state = {"fail": False, "amt": 8000.0}
    seen_chunks: List[tuple] = []

    def fake_signed(method, path, params=None):
        p = dict(params or {})
        if path == "/sapi/v1/asset/get-funding-asset":
            return [{"asset": "USDC", "free": "2000.0", "locked": "0.0", "freeze": "0.0"}]
        if path == "/sapi/v3/asset/getUserAsset":
            return []
        if path == "/sapi/v1/simple-earn/flexible/position":
            if earn_state["fail"]:
                raise RuntimeError("simple earn timeout")
            return {"rows": [{"asset": "USDC", "totalAmount": str(earn_state["amt"])}]}
        if path == "/sapi/v1/equity/unsettled-balance":
            return []
        if path == "/sapi/v1/sub-account/transfer/subUserHistory":
            seen_chunks.append((p.get("startTime"), p.get("endTime")))
            return [{"tranId": "T1", "asset": "USDC", "qty": "500", "type": 1, "time": p.get("startTime", 1000)}]
        return []

    adapter._signed_request = fake_signed  # type: ignore[method-assign]
    snap = adapter.get_account_snapshot()
    assert abs(snap.total_margin_balance - 10000.0) < 1e-6
    assert abs(snap.available_balance - 2000.0) < 1e-6  # 下单可用余额仍严格仅计 Funding

    # 若之前有 >1U 活期余额，接口突然超时必须抛 RuntimeError 中止快照防误触熔断
    earn_state["fail"] = True
    with pytest.raises(RuntimeError, match="Simple Earn"):
        adapter.get_account_snapshot()

    # P2-1: 200 天前起点必须自动切成 3 段 <=85 天窗口，且重复 tranId 幂等去重
    now_ms = int(time.time() * 1000)
    flows = adapter.get_capital_flows(start_time_ms=now_ms - 200 * 86400 * 1000)
    assert len(seen_chunks) >= 3
    for cs, ce in seen_chunks:
        assert cs is not None and ce is not None
        assert (ce - cs) <= 85 * 86400 * 1000 + 1000
    assert len([f for f in flows if f["external_id"] == "SUB:T1"]) == 1


def test_p1_1_post_close_fetch_does_not_block_15s_sl_guard(tmp_path: Path):
    """P1-1: run_post_close 拉取行情期间不持有 _op_lock，15 秒止损守护可并发立即执行。"""
    db = StateDB(str(tmp_path / "p1_1.db"))
    entered_fetch = threading.Event()
    release_fetch = threading.Event()
    sl_guard_finished = threading.Event()

    class _SlowFetcher:
        def fetch_universe_daily(self, universe, macro_cfg):
            entered_fetch.set()
            release_fetch.wait(timeout=3.0)
            raise RuntimeError("stop_after_lock_test")

    class _DummyBroker:
        supports_native_stop_loss = False
        def get_exchange_positions(self): return {}
        def get_open_orders(self, symbol=None): return []
        def get_account_snapshot(self): return AccountSnapshot(10000.0, 10000.0, 0.0, 0.0, 0)
        def get_capital_flows(self, start_time_ms=None): return []
        def get_funding_income(self, start_time_ms=None): return []

    eng = SopBotEngine(
        {"execution": {"mode": "paper"}, "capital": {"max_dd_breaker_pct": 0.35}, "strategy_us_v4": {}},
        {}, [], "paper", db, _DummyBroker(), _SlowFetcher(), _CaptureNotifier(),  # type: ignore[arg-type]
    )

    def _run_pc():
        try:
            eng.run_post_close(dry_run=True)
        except RuntimeError:
            pass

    t = threading.Thread(target=_run_pc)
    t.start()
    assert entered_fetch.wait(timeout=2.0)

    def _run_sl():
        eng.run_client_sl_guard(force_session_open=True)
        sl_guard_finished.set()

    t_sl = threading.Thread(target=_run_sl)
    t_sl.start()
    # 止损守护必须在拉取行情释放前 (<0.5s) 即刻完成，绝不被阻塞
    assert sl_guard_finished.wait(timeout=0.5)
    release_fetch.set()
    t.join(timeout=2.0)
    t_sl.join(timeout=2.0)


def test_p1_2_peak_fav_persisted_before_sl_moves():
    """P1-2: 加密 DC40 与美股引擎 A 在初期上涨尚未推动止损时即输出 peak_updates，波动收敛后精确推进止损。"""
    strat_cr = StrategyCryptoV7({"max_slots": 3, "dc_trail_atr": 3.5})
    base_ms = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    bars = []
    for i in range(230):
        # 前 220 根宽波动 (ATR ~ 4)，第 221 根冲高 105.0，随后 9 根窄幅横盘 (ATR 收敛至 ~2.5)
        om = base_ms + i * 14400 * 1000
        cm = om + 14400 * 1000 - 1
        if i == 220:
            bars.append(make_bar_4h(om, cm, 100.0, 105.0, 99.0, 102.0, 1000.0))
        elif i > 220:
            bars.append(make_bar_4h(om, cm, 101.0, 101.5, 100.5, 101.0, 1000.0))
        else:
            bars.append(make_bar_4h(om, cm, 100.0, 102.0, 98.0, 100.0, 1000.0))

    pos = PositionRecord(
        symbol="BTCUSDT", cn_name="比特币", engine="DC", qty=1.0,
        entry_price=100.0, initial_sl=92.0, cur_sl=92.0, tp_price=None,
        peak_fav=100.0, sl_order_id="ALGO:1", tp_order_id="", entry_date="2025-01-01", direction=1,
    )
    ev1 = strat_cr.evaluate_4h_close({"BTCUSDT": bars[:221]}, {"BTCUSDT": "比特币"}, {"BTCUSDT": pos})
    assert ev1.trailing_updates == []  # 105 - 3.5 * ~4 = 91 < 92，尚未推动 SL
    assert ev1.peak_updates.get("BTCUSDT") == 105.0  # 但 peak_fav=105 必须被捕获落盘！

    # 模拟落盘 peak_fav=105 后，ATR 收敛到第 230 根 -> 止损顺利上移超过 92
    pos.peak_fav = ev1.peak_updates["BTCUSDT"]
    ev2 = strat_cr.evaluate_4h_close({"BTCUSDT": bars}, {"BTCUSDT": "比特币"}, {"BTCUSDT": pos})
    assert len(ev2.trailing_updates) == 1
    assert ev2.trailing_updates[0].new_sl > 92.0


def test_p1_3_fast_verify_fills_clears_ghost_slot_on_first_tick(tmp_path: Path):
    """P1-3: 定期 run_watchdog() 保持 2-tick 防抖；4H 前置 run_watchdog(fast_verify_fills=True) 查到真实平仓成交 0 延迟释放槽位并撤单。"""
    db = StateDB(str(tmp_path / "p1_3.db"))
    db.open_new_position(
        PositionRecord(
            symbol="SOLUSDT", cn_name="索拉纳", engine="V6", qty=10.0,
            entry_price=140.0, initial_sl=130.0, cur_sl=130.0, tp_price=151.5,
            peak_fav=140.0, sl_order_id="ALGO:SL", tp_order_id="ALGO:TP", entry_date="2026-12-09", direction=1,
        )
    )
    canceled: List[str] = []

    class _Broker:
        def get_exchange_positions(self): return {}
        def get_open_orders(self, symbol=None): return [{"symbol": "SOLUSDT", "orderId": "ALGO:SL", "type": "STOP_MARKET"}]
        def cancel_all_orders(self, sym): canceled.append(sym)
        def get_account_snapshot(self): return AccountSnapshot(7100.0, 7100.0, 0.0, 0.0, 0)
        def get_capital_flows(self, start_time_ms=None): return []
        def get_funding_income(self, start_time_ms=None): return []
        def get_recent_exit_fill(self, sym, since_ms, direction=1):
            return {"avg_price": 151.5, "filled_qty": 10.0, "fee_usdt": 0.75}

    eng = CryptoBotEngine(
        {"execution": {"mode": "live"}, "capital": {"max_dd_breaker_pct": 0.40}, "strategy_crypto_v7": {"max_slots": 3}},
        "BTCUSDT", {"SOLUSDT": "索拉纳"}, "live", db, _Broker(), _CaptureNotifier(),  # type: ignore[arg-type]
    )
    # 1) 默认周期巡检保持 2-tick
    assert eng.run_watchdog()["closed"] == []
    assert len(db.get_open_positions()) == 1
    # 2) 前置扫描 fast_verify_fills=True 立即 0 延迟核销 + 撤残单
    r_fast = eng.run_watchdog(fast_verify_fills=True)
    assert r_fast["closed"] == ["SOLUSDT"]
    assert "SOLUSDT" in canceled
    assert len(db.get_open_positions()) == 0


def test_p1_4_and_p1_6_candidate_fallthrough_and_offhours_stub_quote_filter(tmp_path: Path):
    """P1-4 候选队列不前置截断允许替补顺延；P1-6 夜盘宽点差虚价买一不触发误止损。"""
    cands = [
        SignalCandidate("2026-12-09", f"S{i}USDT", f"股{i}", "stock", "A", 100.0, 95.0, 2.5, 2.5, 0.5 - i * 0.05, "brk")
        for i in range(6)
    ]
    kept = rank_and_filter_candidates(cands, {}, max_total_slots=8, cap_a=4, pre_truncate=False)
    assert len(kept) == 6  # 保留第 5/6 名作为跳空拒单时的顺延替补

    # P1-6: 非 RTH 夜盘 bid1=88 (<= SL 90), ask1=96 -> spread=8.3% > 0.8% 且 mid=92 > SL=90 -> 必须过滤不误平
    db = StateDB(str(tmp_path / "p1_6.db"))
    db.open_new_position(
        PositionRecord(
            symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=5.0,
            entry_price=100.0, initial_sl=90.0, cur_sl=90.0, tp_price=None,
            peak_fav=100.0, sl_order_id="CLIENT", tp_order_id="", entry_date="2026-12-09",
        )
    )
    closed_calls: List[str] = []

    class _NightBroker:
        supports_native_stop_loss = False
        def get_contract_specs(self, syms):
            return {"NVDAUSDT": ContractSpec("NVDAUSDT", "TRADING", "EQUITY", 0.01, 0.001, 0.001, 1.0)}
        def get_book_ticker(self, sym):
            return (88.0, 96.0)  # 夜盘宽点差空盘虚价买一
        def close_position_protective(self, sym, qty, spec, slip):
            closed_calls.append(sym)
            return ExecutionResult(True, sym, "CLOSE", filled_qty=qty, avg_price=88.0)

    eng = SopBotEngine(
        {"execution": {"mode": "live", "sl_guard_rth_only": False}, "capital": {"max_dd_breaker_pct": 0.35}, "strategy_us_v4": {}},
        {}, [], "live", db, _NightBroker(), None, _CaptureNotifier(),  # type: ignore[arg-type]
    )
    # 模拟处于 23/5 夜盘（非 NYSE RTH）
    import bot.runner as runner_mod
    orig_rth, orig_235 = runner_mod.is_nyse_rth_now, runner_mod.is_us_equity_23x5_open
    try:
        runner_mod.is_nyse_rth_now = lambda dt_et=None: False
        runner_mod.is_us_equity_23x5_open = lambda dt_et=None: True
        res = eng.run_client_sl_guard(force_session_open=False)
        assert res["triggered"] == []
        assert closed_calls == []
    finally:
        runner_mod.is_nyse_rth_now = orig_rth
        runner_mod.is_us_equity_23x5_open = orig_235


def test_h1_dd_throttle_probation_and_h5b_rebalance_monitor(tmp_path: Path):
    """H1 渐进式回撤降档 + P1-7 重启 50% 试运行期 (+10% 自动解除) + H5b ±8% 跨赛道再平衡计算。"""
    # H1_US
    assert compute_dd_throttle_multipliers(0.10, None, 0.15, 0.22, 0.75, 0.50)[:2] == (1.0, 1.0)
    assert compute_dd_throttle_multipliers(0.16, None, 0.15, 0.22, 0.75, 0.50)[:2] == (0.65, 0.75)
    assert compute_dd_throttle_multipliers(0.25, None, 0.15, 0.22, 0.75, 0.50)[:2] == (0.35, 0.50)
    # H1a Crypto + Probation cap
    assert compute_dd_throttle_multipliers(0.05, None, 0.18, 0.28, probation_active=True)[0] == 0.50
    assert compute_dd_throttle_multipliers(0.29, None, 0.18, 0.28, probation_active=True)[0] == 0.35

    # P1-7: 试运行期满 +10% 自动解除
    db = StateDB(str(tmp_path / "h1_prob.db"))
    db.set_state("resume_probation_active", "1")
    db.set_state("resume_probation_anchor_nav", "1.00000000")
    nt = _CaptureNotifier()
    eng = CryptoBotEngine(
        {"execution": {"mode": "paper"}, "capital": {"risk_per_trade": 0.0143, "max_dd_breaker_pct": 0.40}},
        "BTCUSDT", {}, "paper", db, None, nt,  # type: ignore[arg-type]
    )
    from bot.core.capital_ledger import NavStatus
    ns_low = NavStatus(10500, 10500, 1.05, 1.05, 10500, 10000, 10000, 500, 0.0, False)
    assert eng._resolve_risk_throttle(ns_low)[0] == 0.50
    ns_rec = NavStatus(11050, 11050, 1.105, 1.105, 11050, 10000, 10000, 1050, 0.0, False)
    assert eng._resolve_risk_throttle(ns_rec)[0] == 1.0
    assert db.get_state("resume_probation_active") == "0"
    assert any("重启试运行期满" in m for m in nt.messages)

    # H5b: 65/35 ±8% 带宽再平衡判定
    r_ok = evaluate_cross_account_rebalance(63000.0, 37000.0)
    assert r_ok["needs_rebalance"] is False
    r_hi = evaluate_cross_account_rebalance(55000.0, 45000.0)
    assert r_hi["needs_rebalance"] is True
    assert r_hi["transfer_direction"] == "CRYPTO_TO_US"
    assert abs(r_hi["transfer_amount_usdt"] - 10000.0) < 0.01
    assert "加密超配" in format_rebalance_card(r_hi)

    # 只读跨库读取
    db.set_state("nav_last_equity", "12345.67")
    assert abs((try_read_latest_equity_from_db(str(tmp_path / "h1_prob.db")) or 0.0) - 12345.67) < 0.01


def test_p2_and_p3_closures(tmp_path: Path, monkeypatch, caplog):
    """覆盖 P2-2 / P2-4 / P2-5 / P2-6 / P3-1 / P3-2 / P3-3 全部工程收口。"""
    # P2-2: TwelveData 单日 >25% 异动触发双源核验并拦截未复权拆股脏数据
    fetcher = MarketDataFetcher(cache_dir=str(tmp_path / "md"), provider="twelvedata", twelvedata_api_key="dummy_key")
    monkeypatch.setattr(fetcher, "fetch_twelvedata_daily", lambda t: [
        Bar(1, 2, "2026-12-08", 2026, 200.0, 202.0, 198.0, 200.0, 1000.0),
        Bar(3, 4, "2026-12-09", 2026, 100.0, 101.0, 99.0, 100.0, 2000.0),  # 疑似 1拆2 未复权
    ])
    monkeypatch.setattr(fetcher, "fetch_stooq_latest_close", lambda s: ("2026-12-09", 201.0))
    with pytest.raises(DataIntegrityError, match="TwelveData"):
        fetcher.fetch_and_validate("NVDA", "nvda.us")

    # P2-4 + P3-2: Multi-Assets BFUSD 告警 + expected_qty 多单部分平仓 VWAP 聚合
    fa = BinanceFuturesAdapter(api_key="k", api_secret="s")
    monkeypatch.setattr(fa, "_signed_request", lambda m, p, params=None: (
        {"multiAssetsMargin": False, "totalMarginBalance": "5000", "availableBalance": "5000", "totalUnrealizedProfit": "0",
         "assets": [{"asset": "BFUSD", "walletBalance": "3000.0"}], "positions": []}
        if p == "/fapi/v2/account"
        else [
            {"side": "SELL", "orderId": 101, "time": 1000, "qty": "1.0", "price": "100.0", "commission": "0.05", "commissionAsset": "USDT", "realizedPnl": "5.0"},
            {"side": "SELL", "orderId": 102, "time": 2000, "qty": "1.0", "price": "110.0", "commission": "0.05", "commissionAsset": "USDT", "realizedPnl": "10.0"},
        ]
    ))
    with caplog.at_level(logging.WARNING):
        fa.get_account_snapshot()
    assert any("multiAssetsMargin=false" in r.message for r in caplog.records)
    fill_multi = fa.get_recent_exit_fill("ETHUSDT", since_ms=500, direction=1, expected_qty=2.0)
    assert fill_multi is not None
    assert abs(fill_multi["filled_qty"] - 2.0) < 1e-6
    assert abs(fill_multi["avg_price"] - 105.0) < 1e-6
    assert abs(fill_multi["fee_usdt"] - 0.10) < 1e-6

    # P2-6: 加密未截断时严格执行 min_risk_ratio 校验 + actual_risk_pct 统一为小数制
    spec_big = ContractSpec("BTCUSDT", "TRADING", "PERPETUAL", 0.1, 1.0, 1.0, 5.0)
    p_low_ratio = compute_crypto_order_plan(
        real_equity=10000.0, capital_cap_usdt=0.0, symbol="BTCUSDT", engine="V6", direction=1,
        entry_est=100.0, initial_sl=27.0, atr14=36.0, current_total_notional=0.0, spec=spec_big,
        risk_per_trade=0.0143, min_risk_ratio=0.70,
    )
    assert p_low_ratio.accepted is False
    spec_ok = ContractSpec("ETHUSDT", "TRADING", "PERPETUAL", 0.01, 0.001, 0.001, 5.0)
    p_ok = compute_crypto_order_plan(
        real_equity=10000.0, capital_cap_usdt=0.0, symbol="ETHUSDT", engine="V6", direction=1,
        entry_est=3000.0, initial_sl=2800.0, atr14=100.0, current_total_notional=0.0, spec=spec_ok,
        risk_per_trade=0.0143,
    )
    assert p_ok.accepted is True
    assert 0.01 < p_ok.actual_risk_pct < 0.02  # 小数制 (~0.0143)，不再是 1.43

    # P2-5: 美股 semi_auto 开盘窗口已过拒绝事后批准
    db_us = StateDB(str(tmp_path / "p2_5.db"))
    db_us.save_pending_signals(
        [SignalCandidate("2026-12-08", "NVDAUSDT", "英伟达", "stock", "A", 140.0, 130.0, 5.0, 3.5, 0.2, "brk")],
        "2026-12-09", approval_status="PENDING_APPROVAL",
    )
    sig_id = int(db_us.get_pending_signals("2026-12-09")[0]["id"])
    db_us.set_state("last_market_open_date", "2026-12-09")
    nt_us = _CaptureNotifier()
    eng_us = SopBotEngine(
        {"execution": {"mode": "semi_auto"}, "capital": {"max_dd_breaker_pct": 0.35}, "strategy_us_v4": {}},
        {}, [], "semi_auto", db_us, None, None, nt_us,  # type: ignore[arg-type]
    )
    res_cb = eng_us.handle_telegram_update({
        "callback_query": {"id": "cb1", "data": f"APPROVE:{sig_id}", "message": {"message_id": 10}}
    })
    assert res_cb == "EXPIRED"

    # P3-1: 加密月报幂等防重
    db_cr = StateDB(str(tmp_path / "p3_1.db"))
    nt_cr = _CaptureNotifier()
    eng_cr = CryptoBotEngine(
        {"execution": {"mode": "paper"}, "capital": {"max_dd_breaker_pct": 0.40}},
        "BTCUSDT", {}, "paper", db_cr, None, nt_cr,  # type: ignore[arg-type]
    )
    eng_cr.run_monthly_report("2026-11", force=False)
    r_dup = eng_cr.run_monthly_report("2026-11", force=False)
    assert r_dup.get("skipped_duplicate") is True
    assert len(nt_cr.messages) == 1

    # P3-3: 时钟偏移生效并归零恢复
    t_before = now_et()
    set_clock_offset_ms(3600 * 1000)
    t_after = now_et()
    set_clock_offset_ms(0)
    assert (t_after - t_before).total_seconds() > 3500.0
