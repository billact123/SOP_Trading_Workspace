"""A1_US_150 吊灯封顶专项回归。只使用合成日线、临时 SQLite 和离线委托。"""

import math
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import Mock

import pytest
import yaml

from bot import runner
from bot.core.indicators import calc_atr
from bot.core.models import Bar, ExecutionResult, OrderPlan, PositionRecord, SignalCandidate, SymbolConfig
from bot.core.strategy_us_v3b import (
    StrategyUsV3B,
    StrategyUsV4,
    _effective_trail_atr,
    _sanitize_positive_float,
)
from bot.exchange import binance_equity_spot
from bot.exchange.binance_equity_spot import BinanceAPIError, BinanceEquitySpotAdapter
from bot.storage.state_db import StateDB
from bot.tests.test_pre_live_batch1_us import OfflineBroker


SYM = "NVDAUSDT"
CFG = SymbolConfig(SYM, "NVDA", "nvda.us", "英伟达", "tech_us")
DAY = "2026-12-15"
CAP = {"dc_trail_atr_cap_mult": 1.5}


def position(**changes):
    pos = PositionRecord(SYM, CFG.cn_name, "A", 10, 98, 90, 90, None, 110, "CLIENT_GUARD", "",
                         "2026-01-01", entry_atr=4.0)
    return replace(pos, **changes)


def bar(i, o=116, h=120, low=112, c=116):
    day = date(2026, 1, 1) + timedelta(days=i)
    return Bar(i * 86400000, (i + 1) * 86400000 - 1, day.isoformat(), day.year, o, h, low, c, 1000)


def evaluate(bars, pos, in_pool=True, cap=1.5, qqq=None):
    qqq = bars if qqq is None else qqq
    return StrategyUsV4({"dc_trail_atr_cap_mult": cap}).evaluate_post_close(
        {SYM: bars}, qqq, qqq, qqq, [CFG] if in_pool else [], {SYM: pos},
    )


@pytest.mark.parametrize("cur,cap,eff,sl", [(8, 1.5, 6, 99), (6, 1.5, 6, 99),
                                            (4, 1.5, 4, 106), (8, 0, 8, 92)])
def test_fixed_trails(cur, cap, eff, sl):
    assert _effective_trail_atr(cur, 4, cap) == eff
    bars = [bar(i, 118, 120, 120 - cur, 118) for i in range(220)]
    update, = evaluate(bars, position(), cap=cap).trailing_updates
    assert (update.new_sl, update.new_peak_fav) == (sl, 120)


@pytest.mark.parametrize("bad", [None, "坏数据", "NaN", math.nan, math.inf, -math.inf, 0, -1])
def test_bad_values_never_reach_storage_or_generate_stop(tmp_path, bad):
    assert _sanitize_positive_float(bad) == 0.0
    assert math.isnan(_effective_trail_atr(bad, 4, 1.5))
    assert _effective_trail_atr(8, bad, 1.5) == 8
    assert _effective_trail_atr(8, 4, bad) == 8
    assert StrategyUsV4({"dc_trail_atr_cap_mult": bad}).dc_trail_atr_cap_mult == 0
    db = StateDB(tmp_path / "bad.db")
    assert db.open_new_position(position(entry_atr=bad))
    assert db.update_open_position(position(entry_atr=bad))
    with db._connect() as conn:
        assert conn.execute("SELECT entry_atr FROM positions").fetchone()[0] == 0.0


@pytest.mark.parametrize("in_pool", [True, False])
@pytest.mark.parametrize("cap,expected", [(1.5, 99), (0, 92)])
def test_qqq_lag_matches_physical_truncation(in_pool, cap, expected):
    qqq = [bar(i) for i in range(220)]
    future = [bar(220, 120, 999, 1, 900), bar(221, 900, 1500, 2, 1200)]
    baseline = evaluate(qqq, position(), in_pool, cap)
    lag = evaluate(qqq + future, position(), in_pool, cap, qqq)
    assert lag.signal_date == qqq[-1].date_str
    assert lag.trailing_updates == baseline.trailing_updates
    update, = lag.trailing_updates
    assert (update.new_peak_fav, update.new_sl) == (120, expected)
    assert not lag.peak_updates and not lag.new_candidates
    for missing in (qqq[:-1], qqq[:-1] + future, [bar(i) for i in range(220, 440)]):
        result = evaluate(missing, position(), in_pool, cap, qqq)
        assert not result.trailing_updates and not result.peak_updates


@pytest.mark.parametrize("in_pool", [True, False])
def test_peak_without_relaxing_stop_or_moving_on_entry(in_pool):
    bars = [bar(i) for i in range(220)]
    for pos in (position(cur_sl=99), position(cur_sl=106), position(entry_date=bars[-1].date_str)):
        result = evaluate(bars, pos, in_pool)
        assert not result.trailing_updates
        assert result.peak_updates == {SYM: 120}
    flat = [bar(i, 120, 120, 120, 120) for i in range(220)]
    assert not evaluate(flat, position(), in_pool).trailing_updates


def test_legacy_migration_twice_and_short_compatibility(tmp_path):
    path = tmp_path / "legacy.db"
    db = StateDB(path)
    db.open_new_position(position())
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE positions DROP COLUMN entry_atr")
    for _ in range(2):
        db = StateDB(path)
        with db._connect() as conn:
            col, = [r for r in conn.execute("PRAGMA table_info(positions)") if r["name"] == "entry_atr"]
            assert (col["type"], col["notnull"], col["dflt_value"]) == ("REAL", 1, "0.0")
        old = db.get_open_positions()[SYM]
        assert old.entry_atr == 0
        assert evaluate([bar(i) for i in range(220)], old).trailing_updates[0].new_sl == 92
    short = PositionRecord("BTCUSDT", "比特币", "A", 2, 100, 110, 110, None, 95, "", "", DAY,
                           0, False, "", "OPEN", -1, "旧位置参数")
    assert short.created_at == "旧位置参数" and short.entry_atr == 0
    assert db.open_new_position(short)
    assert db.update_open_position(short)
    saved = db.get_open_positions()[short.symbol]
    assert (saved.direction, saved.entry_atr) == (-1, 0)


def test_partial_close_stale_writes_and_reopen(tmp_path):
    db = StateDB(tmp_path / "cycle.db")
    pos = position()
    assert db.open_new_position(pos)
    assert db.apply_close_position_atomic(pos, DAY, 101, 3, 0, 0, "部分", False, 7)[0]
    rest = db.get_open_positions()[SYM]
    assert (rest.qty, rest.entry_atr) == (7, 4)
    assert db.apply_close_position_atomic(rest, DAY, 101, 7, 0, 0, "全部", True)[0]
    assert not db.update_open_position(pos)
    assert not db.upsert_position(pos)
    assert not db.get_open_positions()
    for atr in (7.5, 0):
        assert db.open_new_position(position(entry_atr=atr))
        assert db.get_open_positions()[SYM].entry_atr == atr
        db.mark_position_closed(SYM)


def test_simulation_uses_signal_atr_and_ignores_entry_high():
    bars = [bar(i, 96, 98, 94, 96) for i in range(220)]
    bars += [
        bar(220, 97, 100, 96, 99),    # 突破，信号 ATR=4，初始止损 91
        bar(221, 100, 157, 97, 116),  # 入场日 ATR=8，最高价不计入模拟峰值
        bar(222),
        bar(223, 116, 117, 90, 95),
    ]
    assert calc_atr(bars)[220:223] == [4, 8, 8]
    benchmark = [bar(i, 100, 104, 96, 100 + i / 100) for i in range(len(bars))]
    vix = [bar(i, 18, 19, 17, 18) for i in range(len(bars))]
    for cap, expected in ((1.5, 99), (0, 92)):
        strat = StrategyUsV3B({"dc_trail_atr_cap_mult": cap, "enable_c": False})
        trades, violations = strat.simulate_symbol_history(
            SYM, CFG.cn_name, CFG.category, bars, benchmark, benchmark, vix,
        )
        trade, = trades
        assert violations == 0
        assert (trade.eng, trade.sig_idx, trade.entry_idx, trade.exit_idx) == ("A", 220, 221, 223)
        assert (trade.initial_sl, trade.exit_price) == (91, expected)


def test_template_and_default():
    path = Path(__file__).resolve().parents[1] / "config" / "settings.example.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))["strategy_us_v4"]
    assert StrategyUsV3B().dc_trail_atr_cap_mult == StrategyUsV4().dc_trail_atr_cap_mult == 0.0
    assert cfg["dc_trail_atr_cap_mult"] == 1.5
    assert StrategyUsV4(cfg).dc_trail_atr_cap_mult == 1.5


class TrailBroker(OfflineBroker):
    # 复用真实买一价判定，行情、提交、成交回报全由离线替身提供。
    replace_stop_loss_atomic = BinanceEquitySpotAdapter.replace_stop_loss_atomic


def make_engine(path):
    settings = {"capital": {}, "execution": {"venue": "equity_spot"}, "liquidity": {}, "strategy_us_v4": CAP}
    return runner.SopBotEngine(settings, {}, [CFG], "paper", StateDB(path), TrailBroker(), None, Mock())


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "is_us_settlement_blackout_now", lambda: False)
    return make_engine(tmp_path / "us.db")


def save_signal(engine):
    signal = SignalCandidate("2026-12-14", SYM, CFG.cn_name, CFG.category, "A", 100, 92, 4, 4, 0.3)
    engine.db.save_pending_signals([signal], DAY, approval_status="AUTO")


def sell_result(quantity, filled):
    return ExecutionResult(
        filled > 0, SYM, "CLOSE", filled_qty=filled, avg_price=98 if filled else 0,
        requested_qty=quantity, is_partial=0 < filled < quantity,
        order_status="FILLED" if filled == quantity else "EXPIRED",
    )


@pytest.mark.parametrize("late_sell", [None, 0, 3])
def test_immediate_and_late_fills(engine, late_sell):
    save_signal(engine)
    intents = []

    def send(**kwargs):
        intent = engine._get_pending_buy_orders()[kwargs["client_order_id"]]
        intents.append((intent["status"], intent["entry_atr"], kwargs["qty"]))
        if late_sell is not None:
            engine._flatten_epoch += 1
            engine.broker.close_position_protective.return_value = sell_result(kwargs["qty"], late_sell)
        engine.broker._poll_order_detail.return_value = ("FILLED", kwargs["qty"], 100)
        return "order"

    engine.broker._place_equity_order.side_effect = send
    result = engine._run_market_open_locked(exec_date_override=DAY)
    assert len(intents) == 1, result
    status, atr, qty = intents[0]
    assert (status, atr) == ("SUBMITTING", 4)
    assert not engine._get_pending_buy_orders()
    pos = engine.db.get_open_positions()[SYM]
    assert (pos.entry_atr, pos.qty) == (4, qty - (late_sell or 0))
    if late_sell is None:
        assert result["opened"][0]["symbol"] == SYM
        engine.broker.close_position_protective.assert_not_called()
    else:
        assert not result["opened"]
        engine.broker.close_position_protective.assert_called_once()


@pytest.mark.parametrize("existing,expected", [(0, 4), (5, 5)])
def test_late_fill_merges_without_erasing_entry_atr(engine, existing, expected):
    engine.db.open_new_position(position(entry_atr=existing))
    engine.broker.close_position_protective.return_value = sell_result(10, 3)
    spec = engine.broker.get_contract_specs([SYM])[SYM]
    assert engine._close_late_buy(position(), spec, 0.0015, "", 0) == (3, 7)
    pos = engine.db.get_open_positions()[SYM]
    assert (pos.qty, pos.entry_atr) == (17, expected)


@pytest.mark.parametrize("callback,final,expected", [
    ("4", 0, 4), (None, 4, 4), (math.nan, 4, 4), ("bad", math.inf, 0),
])
def test_finish_with_or_without_callback(engine, callback, final, expected):
    keys, submitted, _ = engine._buy_callbacks(DAY, 92, CFG.cn_name, entry_atr=callback)
    if callback is not None:
        submitted({"symbol": SYM, "client_order_id": "cid", "engine": "A", "qty": 10})
        assert engine._get_pending_buy_orders()["cid"]["entry_atr"] == _sanitize_positive_float(callback)
    res = ExecutionResult(False, SYM, "EQUITY_OPEN_PENDING_UNKNOWN", order_id="oid",
                          unresolved_qty=10, client_order_id="cid")
    engine._finish_buy_submission(res, keys, SYM, "A", 100, DAY, 92, CFG.cn_name, entry_atr=final)
    assert engine._get_pending_buy_orders()["cid"]["entry_atr"] == expected
    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    assert restarted._reconcile_pending_buy_orders()["resolved"] == ["cid"]
    assert restarted.db.get_open_positions()[SYM].entry_atr == expected


@pytest.mark.parametrize("extra", [{}, {"entry_atr": 0}, {"entry_atr": "bad"}, {"entry_atr": "Inf"},
                                    {"entry_atr": 6}])
def test_restart_delta_and_duplicate_reconciliation(engine, extra):
    save_signal(engine)
    engine.broker._poll_order_detail.return_value = ("PARTIALLY_FILLED", 4, 100)
    engine._run_market_open_locked(exec_date_override=DAY)
    pending = engine._get_pending_buy_orders()
    rec, = pending.values()
    assert (rec["recorded_filled_qty"], rec.pop("entry_atr")) == (4, 4)
    rec.update(extra)
    engine._save_pending_buy_orders(pending)
    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    assert restarted._reconcile_pending_buy_orders()["resolved"] == list(pending)
    assert not restarted._reconcile_pending_buy_orders()["resolved"]
    saved = restarted.db.get_open_positions()[SYM]
    assert (saved.qty, saved.entry_atr) == (10, 4)
    with restarted.db._connect() as conn:
        assert [r[0] for r in conn.execute("SELECT qty FROM execution_fills ORDER BY id")] == [4, 6]


@pytest.mark.parametrize("extra", [{}, {"entry_atr": None}, {"entry_atr": "异常"}, {"entry_atr": math.nan}])
def test_legacy_pending_buy_still_opens(engine, extra):
    engine._upsert_pending_buy_order({"order_id": "old", "symbol": SYM, "engine": "A", **extra})
    engine.broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    assert engine._reconcile_pending_buy_orders()["resolved"] == ["old"]
    assert engine.db.get_open_positions()[SYM].entry_atr == 0


@pytest.mark.parametrize("filled", [10, 0, 3])
def test_bid_breaches_only_capped_stop(engine, filled):
    bars = [bar(i) for i in range(220)]
    engine.db.open_new_position(position())
    engine.broker.get_book_ticker.return_value = (98, 98.01)  # 未封顶 92 < 买一 98 < 封顶 99
    engine.broker.close_position_protective.return_value = sell_result(10, filled)
    result = engine._run_post_close_locked(
        prefetched_data=(bars, bars, bars, {SYM: bars}, {}), skip_watchdog=True, record_snapshot=False,
    )
    assert result["trailing_updates"][0]["new_sl"] == 99
    engine.broker.close_position_protective.assert_called_once()
    with engine.db._connect() as conn:
        assert conn.execute("SELECT COALESCE(SUM(qty), 0) FROM trade_history").fetchone()[0] == filled
    positions = engine.db.get_open_positions()
    if filled == 10:
        assert SYM not in positions
    else:
        pos = positions[SYM]
        assert (pos.qty, pos.cur_sl, pos.peak_fav, pos.entry_atr) == (10 - filled, 99, 120, 4)


def post_close(engine, bars, qqq=None):
    qqq = bars if qqq is None else qqq
    return engine._run_post_close_locked(
        prefetched_data=(qqq, qqq, qqq, {SYM: bars}, {}), skip_watchdog=True, record_snapshot=False,
    )


@pytest.mark.parametrize("in_pool", [True, False])
def test_pre_entry_qqq_cannot_move_peak_or_sell(engine, in_pool):
    bars = [bar(i) for i in range(222)]
    engine.universe = [CFG] if in_pool else []
    pos = position(entry_date=bars[-1].date_str)
    engine.db.open_new_position(pos)
    engine.broker.get_book_ticker.return_value = (98, 98.01)
    before = engine.db.get_open_positions()[SYM]
    assert not post_close(engine, bars, bars[:-2])["trailing_updates"]
    assert engine.db.get_open_positions()[SYM] == before
    assert not post_close(engine, bars)["trailing_updates"]
    assert engine.db.get_open_positions()[SYM] == replace(before, peak_fav=120, trail_date=pos.entry_date)
    engine.broker.get_book_ticker.assert_not_called()
    engine.broker.close_position_protective.assert_not_called()


@pytest.mark.parametrize("date_key", ["last_post_close_date", "last_post_close_sig_date"])
def test_regressed_close_cannot_mix_saved_peak_with_earlier_atr(engine, date_key):
    bars = [bar(i, 118, 120, 116, 118) for i in range(220)]
    later = bars + [bar(220, 118, 140, 108, 130)]  # ATR 从 4 变为 6
    engine.db.open_new_position(position())
    engine.broker.get_book_ticker.return_value = (130, 131)
    assert post_close(engine, later)["trailing_updates"][0]["new_sl"] == 119
    last = later[-1].date_str
    before = engine.db.get_open_positions()[SYM]
    assert (before.peak_fav, before.cur_sl) == (140, 119)
    for key in ("last_post_close_date", "last_post_close_sig_date"):
        assert engine.db.get_state(key) == last
        if key != date_key:
            engine.db.set_state(key, "")
    restarted = make_engine(engine.db.db_path)
    restarted.broker.get_book_ticker.return_value = (124, 125)
    assert post_close(restarted, later)["skipped_duplicate"]
    result = post_close(restarted, bars)
    assert result["skipped_regression"] and "倒退" in result["reason"]
    assert restarted.db.get_state(date_key) == last
    assert restarted.db.get_open_positions()[SYM] == before
    restarted.broker.get_book_ticker.assert_not_called()
    restarted.broker.close_position_protective.assert_not_called()


@pytest.mark.parametrize("in_pool", [True, False])
def test_future_inside_history_and_non_increasing_dates(in_pool):
    bars = [bar(i, 118, 120, 116, 118) for i in range(220)]
    mixed = bars[:-1] + [bar(225, 120, 999, 1, 500)] + bars[-1:]
    clean = evaluate(bars, position(), in_pool)
    result = evaluate(mixed, position(), in_pool, qqq=bars)
    assert result.trailing_updates == clean.trailing_updates
    assert result.trailing_updates[0].new_sl == 106
    for invalid in (bars[:-3] + [bars[-2], bars[-3], bars[-1]], bars[:-1] + bars[-2:]):
        result = evaluate(invalid, position(), in_pool, qqq=bars)
        assert not result.trailing_updates and not result.peak_updates
        assert "非严格递增" in result.diagnostics[SYM]


@pytest.mark.parametrize("in_pool", [True, False])
def test_infinite_high_cannot_pollute_next_close(engine, in_pool):
    engine.universe = [CFG] if in_pool else []
    engine.db.open_new_position(position())
    bars = [bar(i) for i in range(221)]
    bad = bars[:-2] + [bar(219, h=math.inf)]
    engine.broker.get_book_ticker.return_value = (105, 106)
    assert not post_close(engine, bad)["trailing_updates"]
    assert engine.db.get_open_positions()[SYM].peak_fav == 110
    engine.broker.get_book_ticker.assert_not_called()
    assert post_close(engine, bars)["trailing_updates"][0]["new_sl"] == 99
    saved = engine.db.get_open_positions()[SYM]
    assert (saved.peak_fav, saved.cur_sl) == (120, 99)
    engine.broker.close_position_protective.assert_not_called()


@pytest.mark.parametrize("bad", [math.inf, -math.inf, math.nan, 0, -1])
def test_invalid_peak_and_high(bad):
    bars = [bar(i) for i in range(220)]
    for result in (evaluate(bars, position(peak_fav=bad)),
                   evaluate(bars[:-1] + [bar(219, h=bad)], position())):
        assert not result.peak_updates and not result.trailing_updates


@pytest.mark.parametrize("mult", [-math.inf, 15, 16])
def test_nonfinite_zero_or_negative_stop_is_never_submitted(mult):
    bars = [bar(i) for i in range(220)]
    strat = StrategyUsV4({"dc_trail_atr": mult})
    result = strat.evaluate_post_close({SYM: bars}, bars, bars, bars, [CFG], {SYM: position(cur_sl=-10)})
    assert not result.trailing_updates


def test_runner_rejects_invalid_peak_update(engine):
    bars = [bar(i) for i in range(220)]
    engine.db.open_new_position(position())
    result = evaluate(bars, position(cur_sl=105))
    result.peak_updates[SYM] = math.inf
    engine.strategy.evaluate_post_close = Mock(return_value=result)
    post_close(engine, bars)
    assert engine.db.get_open_positions()[SYM].peak_fav == 110


def test_concurrent_legacy_migration(tmp_path):
    path = tmp_path / "legacy_concurrent.db"
    db = StateDB(path)
    db.open_new_position(position())
    with db._connect() as conn:
        conn.execute("ALTER TABLE positions DROP COLUMN entry_atr")
    barrier = Barrier(2)

    def initialize():
        barrier.wait(timeout=10)
        return StateDB(path).get_open_positions()[SYM].entry_atr

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(initialize) for _ in range(2)]
        assert [f.result(timeout=20) for f in futures] == [0.0, 0.0]
    with db._connect() as conn:
        assert [r["name"] for r in conn.execute("PRAGMA table_info(positions)")].count("entry_atr") == 1


def pending_partial_buy(engine):
    pos = position(qty=4, entry_price=100)
    engine.db.open_new_position(pos)
    engine.db.record_execution_fill(pos.entry_date, SYM, "A", "OPEN", 100, 100, 4)
    engine._upsert_pending_buy_order({
        "symbol": SYM, "engine": "A", "client_order_id": "cid", "order_id": "oid",
        "recorded_filled_qty": 4, "exec_date": pos.entry_date, "initial_sl": 90, "entry_atr": 4,
    })
    engine.broker._poll_order_detail.return_value = ("FILLED", 10, 100)


def opening_fills(db):
    with db._connect() as conn:
        return [r[0] for r in conn.execute("SELECT qty FROM execution_fills WHERE side='OPEN' ORDER BY id")]


@pytest.mark.parametrize("sold,remaining", [(4, 6), (0, 10), (1, 9)])
def test_exit_defers_concurrent_buy_reconciliation(engine, sold, remaining):
    pending_partial_buy(engine)
    bars = [bar(i) for i in range(220)]
    quoting, resume = Event(), Event()

    def quote(sym):
        assert sym in engine._active_exit_syms and not engine._op_lock._is_owned()
        quoting.set()
        assert resume.wait(10)
        return 98, 98.01

    engine.broker.get_book_ticker.side_effect = quote
    engine.broker.close_position_protective.return_value = sell_result(4, sold)
    with ThreadPoolExecutor(max_workers=2) as pool:
        closing = pool.submit(post_close, engine, bars)
        try:
            assert quoting.wait(10)
            result = pool.submit(engine._reconcile_pending_buy_orders).result(timeout=5)
            assert not result["resolved"] and len(result["still_pending"]) == 1
            assert engine._get_pending_buy_orders()["cid"]["recorded_filled_qty"] == 4
            assert engine.db.get_open_positions()[SYM].qty == 4
        finally:
            resume.set()
        assert closing.result(timeout=10)["trailing_updates"][0]["new_sl"] == 99
    engine.broker.close_position_protective.assert_called_once()
    assert not engine._active_exit_syms
    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    assert restarted._reconcile_pending_buy_orders()["resolved"] == ["cid"]
    saved = restarted.db.get_open_positions()[SYM]
    assert (saved.qty, saved.cur_sl, saved.peak_fav, saved.entry_atr) == (remaining, 99, 120, 4)
    assert opening_fills(restarted.db) == [4, 6]


@pytest.mark.parametrize("sold,remaining", [(4, 6), (0, 10), (1, 9)])
def test_exit_rereads_latest_quantity_after_quote(engine, sold, remaining):
    engine.db.open_new_position(position(qty=4))

    def sell(sym, qty, spec):
        assert qty == 4 and not engine._op_lock._is_owned()
        # 模拟报价期间已有另一写入者提交了新数量。
        assert engine.db.update_open_position(position(qty=10))
        return sell_result(qty, sold)

    engine.broker.get_book_ticker.return_value = (98, 98.01)
    engine.broker.close_position_protective.side_effect = sell
    post_close(engine, [bar(i) for i in range(220)])
    saved = engine.db.get_open_positions()[SYM]
    assert (saved.qty, saved.cur_sl, saved.peak_fav) == (remaining, 99, 120)


@pytest.mark.parametrize("trigger", [
    "AFTER UPDATE OF qty ON positions",
    "AFTER UPDATE ON bot_state WHEN NEW.key='pending_buy_orders_json'",
    "BEFORE INSERT ON execution_fills",
    "AFTER INSERT ON execution_fills",
])
def test_reconciliation_failure_rolls_back_and_restarts_once(engine, trigger):
    pending_partial_buy(engine)
    engine._upsert_pending_buy_order({"symbol": "OTHER", "client_order_id": "other", "order_id": "other"})
    before = engine._get_pending_buy_orders()
    with engine.db._connect() as conn:
        conn.execute(f"CREATE TRIGGER inject {trigger} BEGIN SELECT RAISE(ABORT, 'interrupted'); END")
    with pytest.raises(sqlite3.IntegrityError, match="interrupted"):
        engine._reconcile_pending_buy_orders()
    restarted = make_engine(engine.db.db_path)
    assert restarted.db.get_open_positions()[SYM].qty == 4
    assert restarted._get_pending_buy_orders() == before
    assert opening_fills(restarted.db) == [4]
    with restarted.db._connect() as conn:
        conn.execute("DROP TRIGGER inject")
    restarted.broker._poll_order_detail.side_effect = lambda oid, **kw: (
        ("FILLED", 10, 100) if oid == "oid" else ("NEW", 0, 0)
    )
    assert restarted._reconcile_pending_buy_orders()["resolved"] == ["cid"]
    assert not restarted._reconcile_pending_buy_orders()["resolved"]
    assert list(restarted._get_pending_buy_orders()) == ["other"]
    saved = restarted.db.get_open_positions()[SYM]
    assert (saved.qty, saved.entry_atr) == (10, 4)
    assert opening_fills(restarted.db) == [4, 6]


def test_buy_snapshot_consumed_once_across_two_instances(engine):
    pending_partial_buy(engine)
    order = engine._get_pending_buy_orders()["cid"]
    other = StateDB(engine.db.db_path)
    barrier = Barrier(2)

    def reconcile(db):
        barrier.wait(timeout=10)
        return db.apply_pending_buy_fill_atomic("cid", order, 10.0, 100, DAY, 0.3, SYM)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(reconcile, db) for db in (engine.db, other)]
        assert sorted(f.result(timeout=20) for f in futures) == [False, True]
    assert not engine._get_pending_buy_orders()
    assert engine.db.get_open_positions()[SYM].qty == 10
    assert opening_fills(engine.db) == [4, 6]


def test_new_position_and_pending_order_rollback_together(engine):
    engine._upsert_pending_buy_order({"symbol": SYM, "order_id": "first", "engine": "A", "entry_atr": 4})
    engine.broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    with engine.db._connect() as conn:
        conn.execute("""CREATE TRIGGER inject BEFORE INSERT ON execution_fills
                        BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="interrupted"):
        engine._reconcile_pending_buy_orders()
    restarted = make_engine(engine.db.db_path)
    assert not restarted.db.get_open_positions() and not opening_fills(restarted.db)
    assert "first" in restarted._get_pending_buy_orders()
    with restarted.db._connect() as conn:
        conn.execute("DROP TRIGGER inject")
    restarted.broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    assert restarted._reconcile_pending_buy_orders()["resolved"] == ["first"]
    saved = restarted.db.get_open_positions()[SYM]
    assert (saved.qty, saved.entry_atr) == (10, 4)
    assert opening_fills(restarted.db) == [10]


def inject_failure(db, trigger):
    with db._connect() as conn:
        conn.execute(f"CREATE TRIGGER interrupt {trigger} BEGIN SELECT RAISE(ABORT, 'injected'); END")


def remove_failure(db):
    with db._connect() as conn:
        conn.execute("DROP TRIGGER interrupt")


@pytest.mark.parametrize("late_sold", [None, 1])
@pytest.mark.parametrize("trigger", [
    "AFTER INSERT ON positions",
    """AFTER UPDATE ON bot_state WHEN NEW.key='pending_buy_orders_json'
       AND NEW.value LIKE '%"recorded_filled_qty": 4%'""",
    "BEFORE INSERT ON execution_fills",
])
def test_first_partial_buy_crash_at_market_open(engine, monkeypatch, trigger, late_sold):
    save_signal(engine)
    monkeypatch.setattr(runner, "compute_order_plan", lambda **kw: OrderPlan(
        True, SYM, "A", qty=10, initial_sl=92, target_notional=1000,
    ))

    def submit(**kwargs):
        if late_sold is not None:
            engine._flatten_epoch += 1
            engine.broker.close_position_protective.return_value = sell_result(4, late_sold)
        return "buy"

    engine.broker._place_equity_order.side_effect = submit
    engine.broker._poll_order_detail.return_value = ("PARTIALLY_FILLED", 4, 100)
    inject_failure(engine.db, trigger)
    result = engine.run_market_open(exec_date_override=DAY)
    assert "injected" in result["skipped"][0]["reason"]
    assert not engine.db.get_open_positions() and not opening_fills(engine.db)
    rec, = engine._get_pending_buy_orders().values()
    assert rec["recorded_filled_qty"] == 0 and rec["qty"] == 6
    assert not engine._can_submit_new_buy()
    with engine.db._connect() as conn:
        assert not conn.execute("SELECT 1 FROM bot_state WHERE key GLOB 'US_INITIAL:*'").fetchone()
    remove_failure(engine.db)

    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    assert restarted._reconcile_pending_buy_orders()["resolved"]
    assert not restarted._reconcile_pending_buy_orders()["resolved"]
    saved = restarted.db.get_open_positions()[SYM]
    assert (saved.qty, saved.entry_atr) == (10 - (late_sold or 0), 4)
    # 首次事务整体回滚，终态累计量一次补录，不重放首批 4 股。
    assert opening_fills(restarted.db) == [10]
    with restarted.db._connect() as conn:
        assert conn.execute("SELECT COUNT(DISTINCT idempotency_key) FROM execution_fills WHERE side='OPEN'").fetchone()[0] == 1
        assert not conn.execute("SELECT 1 FROM bot_state WHERE key GLOB 'US_INITIAL:*'").fetchone()


def configure_trail_sell(engine, first):
    engine.broker.get_book_ticker.return_value = (98, 98.01)
    engine.broker.close_position_protective.return_value = replace(
        sell_result(4, first), order_id="sell", order_status="FILLED" if first == 4 else "NEW",
        unresolved_qty=4 - first,
    )


def restart_watchdog(engine, buy_cumulative=10):
    restarted = make_engine(engine.db.db_path)
    restarted.broker.get_exchange_positions.return_value = {SYM: {"qty": 6}}
    restarted.broker._poll_order_detail.side_effect = lambda oid, **kw: (
        ("FILLED", 4, 98) if oid == "sell" else ("FILLED", buy_cumulative, 100)
    )
    restarted.run_watchdog(skip_yield_sync=True)
    assert not restarted._get_pending_sell_orders() and not restarted._get_pending_buy_orders()
    return restarted


def assert_protected_balance(engine, sig_date):
    saved = engine.db.get_open_positions()[SYM]
    assert (saved.qty, saved.cur_sl, saved.peak_fav, saved.trail_date, saved.entry_atr) == (6, 99, 120, sig_date, 4)
    assert opening_fills(engine.db) == [4, 6]
    with engine.db._connect() as conn:
        assert conn.execute("SELECT SUM(qty) FROM trade_history").fetchone()[0] == 4
        assert conn.execute("SELECT SUM(qty) FROM execution_fills WHERE side='SL_CLOSE'").fetchone()[0] == 4


@pytest.mark.parametrize("first", [4, 0, 1])
@pytest.mark.parametrize("last_tier_only", [False, True])
def test_immediate_or_delayed_sell_then_remaining_buy_guard(engine, first, last_tier_only):
    pending_partial_buy(engine)
    if last_tier_only:
        engine._upsert_pending_buy_order({"client_order_id": "cid", "recorded_filled_qty": 0, "qty": 6})
    configure_trail_sell(engine, first)
    bars = [bar(i) for i in range(220)]
    result = post_close(engine, bars)
    assert result["trailing_updates"][0]["new_sl"] == 99
    rec = engine._get_pending_buy_orders()["cid"]
    assert (rec["trail_sl"], rec["trail_peak"], rec["trail_date"]) == (99, 120, bars[-1].date_str)
    if first != 4:
        assert engine._get_pending_sell_orders()[SYM]["recorded_filled_qty"] == first
    restarted = restart_watchdog(engine, 6 if last_tier_only else 10)
    assert_protected_balance(restarted, bars[-1].date_str)
    restarted.broker.get_book_ticker.return_value = (98, 98.01)
    restarted.broker.close_position_protective.return_value = replace(sell_result(6, 6), order_id="guard")
    result = restarted.run_client_sl_guard(force_session_open=True)
    assert result["triggered"][0]["filled_qty"] == 6
    restarted.broker.close_position_protective.assert_called_once()
    assert not restarted.db.get_open_positions()


@pytest.mark.parametrize("trigger", [
    "AFTER UPDATE ON bot_state WHEN NEW.key='pending_buy_orders_json'",
    "AFTER UPDATE OF status ON positions WHEN NEW.status='CLOSED'",
    "AFTER INSERT ON trade_history",
    "BEFORE INSERT ON execution_fills WHEN NEW.side='SL_CLOSE'",
])
def test_confirmed_trail_sell_rolls_back_atomically(engine, trigger):
    pending_partial_buy(engine)
    configure_trail_sell(engine, 4)
    bars = [bar(i) for i in range(220)]
    inject_failure(engine.db, trigger)
    assert post_close(engine, bars)["trail_incomplete"] == [SYM]
    assert not engine.db.get_state("last_post_close_sig_date")
    assert not engine._get_pending_sell_orders()
    assert "trail_sl" not in engine._get_pending_buy_orders()["cid"]
    saved = engine.db.get_open_positions()[SYM]
    assert (saved.qty, saved.cur_sl, saved.peak_fav, saved.trail_date) == (4, 90, 110, "")
    assert not engine.db.get_recent_trades()
    remove_failure(engine.db)
    with engine.db._connect() as conn:
        assert not conn.execute("SELECT 1 FROM execution_fills WHERE side='SL_CLOSE'").fetchone()


@pytest.mark.parametrize("buy_first", [True, False])
def test_two_instances_interleaved_buy_and_sell(engine, monkeypatch, buy_first):
    pending_partial_buy(engine)
    configure_trail_sell(engine, 4)
    bars = [bar(i) for i in range(220)]
    other = make_engine(engine.db.db_path)
    other.broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    # 故意让一方拿到旧快照，另一实例在前者取得 SQLite 写锁之前提交。
    target, method = ((engine.db, "apply_us_trail_atomic") if buy_first
                      else (other.db, "apply_pending_buy_fill_atomic"))
    original = getattr(target, method)
    paused, resume = Event(), Event()

    def wait_before_transaction(*args, **kwargs):
        paused.set()
        assert resume.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(target, method, wait_before_transaction)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = (pool.submit(post_close, engine, bars) if buy_first
                else pool.submit(other._reconcile_pending_buy_orders))
        try:
            assert paused.wait(10)
            if buy_first:
                assert other._reconcile_pending_buy_orders()["resolved"] == ["cid"]
                assert engine.db.get_open_positions()[SYM].qty == 10
            else:
                assert "trail_incomplete" not in post_close(engine, bars)
                assert not engine.db.get_open_positions()
        finally:
            resume.set()
        task.result(timeout=10)
    other._reconcile_pending_buy_orders()
    assert not engine._get_pending_buy_orders()
    assert not engine._reconcile_pending_buy_orders()["resolved"]
    assert_protected_balance(other, bars[-1].date_str)


def test_only_matching_entry_batch_inherits_monotone_trail(engine):
    pending_partial_buy(engine)
    order = engine._get_pending_buy_orders()["cid"]
    for key, extra in [
        ("sibling", {"recorded_filled_qty": 0, "trail_sl": 101, "trail_peak": 121}),
        ("old", {"exec_date": "2025-10-01"}), ("core", {"engine": "CORE"}),
        ("other", {"symbol": "OTHER"}),
    ]:
        engine._upsert_pending_buy_order({**order, **extra, "client_order_id": key})
    engine.broker.get_book_ticker.return_value = (110, 111)
    bars = [bar(i) for i in range(220)]
    post_close(engine, bars)
    orders = engine._get_pending_buy_orders()
    assert orders["cid"]["trail_sl"] == 99
    assert orders["sibling"]["trail_date"] == bars[-1].date_str
    assert (orders["sibling"]["trail_sl"], orders["sibling"]["trail_peak"]) == (101, 121)
    assert all("trail_sl" not in orders[key] for key in ("old", "core", "other"))


@pytest.mark.parametrize("peak_only", [False, True])
def test_public_close_interrupt_before_date_commit_then_regression(engine, peak_only):
    earlier = [bar(i, 118, 120, 116, 118) for i in range(223)]
    later = earlier + [bar(223, 118, 140, 108, 130)]
    assert (earlier[-1].date_str, later[-1].date_str) == ("2026-08-11", "2026-08-12")
    assert calc_atr(later)[-2:] == [4, 6]
    engine.db.open_new_position(position(cur_sl=119 if peak_only else 90))
    for key in ("last_post_close_date", "last_post_close_sig_date"):
        engine.db.set_state(key, "2026-08-10")
    engine.broker.get_exchange_positions.return_value = {SYM: {"qty": 10}}
    engine.broker.get_book_ticker.return_value = (130, 131)
    engine.fetcher = Mock()
    engine.fetcher.fetch_universe_daily.return_value = (later, later, later, {SYM: later}, {})
    inject_failure(engine.db, "BEFORE UPDATE ON bot_state WHEN NEW.key='last_post_close_sig_date'")
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        engine.run_post_close()
    remove_failure(engine.db)
    saved = engine.db.get_open_positions()[SYM]
    assert (saved.peak_fav, saved.cur_sl, saved.trail_date) == (140, 119, "2026-08-12")
    assert engine.db.get_state("last_post_close_date") == "2026-08-10"
    assert engine.db.get_state("last_post_close_sig_date") == "2026-08-10"
    restarted = make_engine(engine.db.db_path)
    restarted.broker.get_exchange_positions.return_value = {SYM: {"qty": 10}}
    restarted.broker.get_book_ticker.return_value = (124, 125)
    restarted.fetcher = Mock()
    restarted.fetcher.fetch_universe_daily.return_value = (earlier, earlier, earlier, {SYM: earlier}, {})
    assert not restarted.run_post_close()["trailing_updates"]
    restarted.broker.get_book_ticker.assert_not_called()
    restarted.broker.close_position_protective.assert_not_called()
    after = restarted.db.get_open_positions()[SYM]
    assert (after.qty, after.peak_fav, after.cur_sl, after.trail_date) == (10, 140, 119, "2026-08-12")


def test_trail_date_migration_monotone_updates_and_new_batch(tmp_path):
    path = tmp_path / "legacy_trail.db"
    db = StateDB(path)
    db.open_new_position(position())
    with db._connect() as conn:
        conn.execute("ALTER TABLE positions DROP COLUMN trail_date")
    for _ in range(2):
        db = StateDB(path)
        assert db.get_open_positions()[SYM].trail_date == ""
    assert db.update_open_position(position(trail_date=DAY))
    for update in (db.update_open_position, db.upsert_position):
        update(position(trail_date="2026-12-01"))
        assert db.get_open_positions()[SYM].trail_date == DAY
    db.mark_position_closed(SYM)
    db.open_new_position(position(entry_date="2026-12-17"))
    assert db.get_open_positions()[SYM].trail_date == ""


def test_delayed_sell_commit_failure_keeps_progress_until_retry(engine):
    pending_partial_buy(engine)
    configure_trail_sell(engine, 1)
    bars = [bar(i) for i in range(220)]
    post_close(engine, bars)
    engine.broker._poll_order_detail.return_value = ("FILLED", 4, 98)
    inject_failure(engine.db, "AFTER INSERT ON trade_history")
    rec = engine._reconcile_pending_sell_orders()[SYM]
    assert rec["recorded_filled_qty"] == 1
    assert engine.db.get_open_positions()[SYM].qty == 3
    assert len(engine.db.get_recent_trades()) == 1
    remove_failure(engine.db)
    restarted = restart_watchdog(engine)
    assert_protected_balance(restarted, bars[-1].date_str)


def test_stale_buy_poll_cannot_revive_consumed_order(engine):
    pending_partial_buy(engine)
    stale = engine._get_pending_buy_orders()["cid"]
    other = make_engine(engine.db.db_path)
    other.broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    assert other._reconcile_pending_buy_orders()["resolved"] == ["cid"]
    assert not engine.db.patch_pending_buy("cid", {"status": "NEW"}, expected=stale)
    assert not engine._get_pending_buy_orders()
    assert opening_fills(engine.db) == [4, 6]


@pytest.mark.parametrize("status", ["FILLED", "CANCELED", "EXPIRED", "REJECTED"])
def test_wallet_closed_trail_clears_only_matching_terminal_sell(engine, status):
    engine.db.open_new_position(position(qty=4))
    # 走真实适配器的撤单和钱包差额补记路径，所有外部调用均由离线替身提供。
    broker = engine.broker
    broker.get_book_ticker.return_value = (98, 98.01)
    broker.cancel_all_orders = Mock()
    broker._get_funding_symbol_balance.side_effect = [(Decimal(q), Decimal(0), True) for q in (4, 0)]
    broker.close_position_protective = BinanceEquitySpotAdapter.close_position_protective.__get__(broker)
    post_close(engine, [bar(i) for i in range(220)])
    assert not engine.db.get_open_positions()
    rec = engine._get_pending_sell_orders()[SYM]
    assert (rec["status"], rec["recorded_filled_qty"]) == ("NEW", 4)
    broker._place_equity_order.assert_called_once()
    assert not engine._can_submit_new_buy() and not engine._try_begin_symbol_exit(SYM)
    assert not engine._apply_trail_sell({**rec, "order_id": "stale"}, 0, 98, DAY)
    assert not engine._apply_trail_sell(rec, 1, 98, DAY)
    assert engine._get_pending_sell_orders()[SYM] == rec

    engine.broker._poll_order_detail.return_value = (status, 4, 98)
    inject_failure(engine.db, "AFTER UPDATE ON bot_state WHEN NEW.key='pending_sell_orders_json'")
    assert engine._reconcile_pending_sell_orders()[SYM] == rec
    remove_failure(engine.db)
    assert not engine._reconcile_pending_sell_orders()
    assert not engine._reconcile_pending_sell_orders()
    assert engine._can_submit_new_buy() and engine._try_begin_symbol_exit(SYM)
    engine._end_symbol_exit(SYM)
    assert not engine.db.get_open_positions()
    with engine.db._connect() as conn:
        for table in ("trade_history", "execution_fills"):
            assert tuple(conn.execute(f"SELECT COUNT(*), SUM(qty) FROM {table}").fetchone()) == (1, 4)


def test_guard_ignores_failed_buy_while_another_sell_is_pending(engine):
    pending_partial_buy(engine)
    configure_trail_sell(engine, 0)
    post_close(engine, [bar(i) for i in range(220)])
    assert SYM in engine._get_pending_sell_orders()
    engine.db.open_new_position(position(symbol="OTHER", cur_sl=99))
    engine.broker._poll_order_detail.return_value = ("NEW", 0, 0)
    engine.broker.close_position_protective.return_value = replace(sell_result(10, 10), symbol="OTHER")
    engine.db.set_state("US_INITIAL:broken", "invalid")
    inject_failure(engine.db, "BEFORE INSERT ON execution_fills WHEN NEW.side='OPEN'")
    result = engine.run_client_sl_guard(force_session_open=True)
    assert result["triggered"][0]["symbol"] == "OTHER"
    assert set(engine.db.get_open_positions()) == {SYM}
    assert engine._get_pending_buy_orders()["cid"]["recorded_filled_qty"] == 4
    assert all(call.args[0] == "sell" for call in engine.broker._poll_order_detail.call_args_list)


@pytest.mark.parametrize("new_entry", ["2026-08-12", "2026-08-10"])
def test_old_peak_cannot_cross_reopened_batch(engine, monkeypatch, new_entry):
    engine.db.open_new_position(position(cur_sl=105))
    evaluate_close = engine.strategy.evaluate_post_close

    def reopen_after_evaluation(*args, **kwargs):
        result = evaluate_close(*args, **kwargs)
        assert result.signal_date == "2026-08-11" and result.peak_updates[SYM] == 120
        assert not result.trailing_updates
        engine.db.mark_position_closed(SYM)
        engine.db.open_new_position(position(entry_date=new_entry, peak_fav=100))
        return result

    with monkeypatch.context() as patch:
        patch.setattr(engine.strategy, "evaluate_post_close", reopen_after_evaluation)
        post_close(engine, [bar(i) for i in range(223)])
    saved = engine.db.get_open_positions()[SYM]
    assert (saved.peak_fav, saved.trail_date, saved.cur_sl) == (100, "", 90)
    engine.broker.get_book_ticker.return_value = (98, 98.01)
    post_close(engine, [bar(i, 100, 104, 96, 100) for i in range(225)])
    engine.broker.close_position_protective.assert_not_called()
    assert engine.db.get_open_positions()[SYM].cur_sl == 90


@pytest.mark.parametrize("sl", [0, 99])
def test_db_rejects_trail_before_entry(engine, sl):
    engine.db.open_new_position(position(entry_date="2026-08-12", peak_fav=100))
    assert not engine.db.apply_us_trail_atomic(SYM, "2026-08-12", "2026-08-11", 120, sl)
    saved = engine.db.get_open_positions()[SYM]
    assert (saved.peak_fav, saved.trail_date, saved.cur_sl) == (100, "", 90)


@pytest.mark.parametrize("terminal_qty", [0, 6])
def test_prior_tier_survives_uncommitted_buy_with_empty_last_tier(engine, terminal_qty):
    keys, submitted, _ = engine._buy_callbacks(DAY, 92, CFG.cn_name, entry_atr=4)
    submitted({"symbol": SYM, "client_order_id": "cid", "engine": "A", "qty": 6})
    result = ExecutionResult(True, SYM, "EQUITY_OPEN_PENDING_UNKNOWN", filled_qty=4, avg_price=100,
                             unresolved_qty=6, order_id="oid", client_order_id="cid")
    key, progress, _ = engine._finish_buy_submission(result, keys, SYM, "A", 101, DAY, 92, CFG.cn_name)
    assert progress == 0
    inject_failure(engine.db, "BEFORE INSERT ON execution_fills")
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        engine.db.apply_initial_buy_fill_atomic(
            position(qty=4, entry_date=DAY, entry_price=100), key, progress, "oid", 100, 0, "首档", 4,
        )
    remove_failure(engine.db)
    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("CANCELED", terminal_qty, 102 if terminal_qty else 0)
    assert restarted._reconcile_pending_buy_orders()["resolved"] == [key]
    assert not restarted._reconcile_pending_buy_orders()["resolved"]
    saved = restarted.db.get_open_positions()[SYM]
    assert (saved.qty, saved.entry_atr) == (4 + terminal_qty, 4)
    assert saved.entry_price == pytest.approx((400 + 102 * terminal_qty) / saved.qty)
    assert opening_fills(restarted.db) == [4 + terminal_qty]


@pytest.mark.parametrize("total,first,last", [(0.3, 0.1, 0.2), (4.1, 3.0, 1.1)])
def test_fractional_wallet_sell_terminal_after_restart(engine, monkeypatch, total, first, last):
    monkeypatch.setattr("bot.exchange.binance_equity_spot.is_nyse_rth_now", lambda: False)
    engine.db.open_new_position(position(qty=total))
    broker = engine.broker
    spec = replace(broker.get_contract_specs([SYM])[SYM], step_size=0.1, min_qty=0.1)
    broker.get_contract_specs = Mock(return_value={SYM: spec})
    broker.get_book_ticker.return_value = (98, 98.01)
    broker.cancel_all_orders = Mock()
    broker._get_funding_symbol_balance.side_effect = [
        (Decimal(str(q)), Decimal(0), True) for q in (total, last, 0)
    ]
    broker._poll_order_detail.side_effect = [
        ("CANCELED", first, 98), ("NEW", 0, 0), ("NEW", 0, 0),
    ]
    broker.close_position_protective = BinanceEquitySpotAdapter.close_position_protective.__get__(broker)
    post_close(engine, [bar(i) for i in range(220)])
    assert broker._place_equity_order.call_count == 2
    assert not engine.db.get_open_positions()
    rec = engine._get_pending_sell_orders()[SYM]
    assert rec["recorded_filled_qty"] == last
    assert Decimal(str(last)) == Decimal(str(total)) - Decimal(str(first))
    assert not engine._apply_trail_sell(rec, 2e-8, 98, DAY)
    assert not engine._can_submit_new_buy()
    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("FILLED", last, 98)
    assert not restarted._reconcile_pending_sell_orders()
    assert not restarted._reconcile_pending_sell_orders()
    assert restarted._can_submit_new_buy() and restarted._try_begin_symbol_exit(SYM)
    restarted._end_symbol_exit(SYM)
    with restarted.db._connect() as conn:
        for table in ("trade_history", "execution_fills"):
            assert tuple(conn.execute(f"SELECT COUNT(*), SUM(qty) FROM {table}").fetchone()) == (1, total)


def run_tiered_buy(engine, monkeypatch, qty):
    save_signal(engine)
    monkeypatch.setattr(runner, "compute_order_plan", lambda **kw: OrderPlan(
        True, SYM, "A", qty=qty, initial_sl=92, target_notional=qty * 101,
    ))
    spec = replace(engine.broker.get_contract_specs([SYM])[SYM], step_size=0.1, min_qty=0.1)
    engine.broker.get_contract_specs = Mock(return_value={SYM: spec})
    return engine.run_market_open(exec_date_override=DAY)


@pytest.mark.parametrize("legacy", [False, True])
def test_fractional_buy_terminal_after_restart(engine, monkeypatch, legacy):
    engine.broker._poll_order_detail.side_effect = [
        ("PARTIALLY_FILLED", 1, 100), ("CANCELED", 1, 100),
        ("PARTIALLY_FILLED", 0.3, 100), ("NEW", 0.3, 100),
    ]
    run_tiered_buy(engine, monkeypatch, 2)
    (key, rec), = engine._get_pending_buy_orders().items()
    assert (rec["order_id"], rec["qty"]) == ("two", 0.7)
    if legacy:
        engine.db.patch_pending_buy(key, {"recorded_filled_qty": 1.0 - 0.7})
    else:
        assert rec["recorded_filled_qty"] == 0.3
    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("CANCELED", 0.29, 100)
    assert restarted._reconcile_pending_buy_orders()["still_pending"]
    assert not restarted._can_submit_new_buy()
    restarted.broker._poll_order_detail.return_value = ("CANCELED", 0.3, 100)
    assert restarted._reconcile_pending_buy_orders()["resolved"] == [key]
    assert not restarted._get_pending_buy_orders() and restarted._can_submit_new_buy()
    assert restarted.db.get_open_positions()[SYM].qty == 1.3
    assert opening_fills(restarted.db) == [1.3]


@pytest.mark.parametrize("last", [0, 6])
def test_second_poll_failure_preserves_first_buy(engine, monkeypatch, last):
    # 额外中断首档即时入账，保留原有的末档终态合并恢复验证。
    inject_failure(engine.db, "BEFORE INSERT ON execution_fills WHEN NEW.side='OPEN'")
    interrupt_second_buy(engine, monkeypatch)
    remove_failure(engine.db)
    (key, rec), = engine._get_pending_buy_orders().items()
    assert (rec["order_id"], rec["qty"], rec["prior_filled_qty"], rec["prior_fill_price"]) == ("two", 6, 4, 99)
    assert "replace_key" not in rec and not opening_fills(engine.db)
    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("FILLED" if last else "CANCELED", last, 100 if last else 0)
    assert restarted._reconcile_pending_buy_orders()["resolved"] == [key]
    assert not restarted._reconcile_pending_buy_orders()["resolved"]
    assert restarted._can_submit_new_buy()
    saved = restarted.db.get_open_positions()[SYM]
    assert (saved.qty, saved.entry_atr, saved.cur_sl, saved.sl_order_id) == (4 + last, 4, 92, "CLIENT_GUARD")
    assert saved.entry_price == (396 + last * 100) / saved.qty
    assert opening_fills(restarted.db) == [4 + last]


def test_guard_partial_close_preserves_concurrent_peak(engine):
    engine.db.open_new_position(position(cur_sl=105))
    selling, resume = Event(), Event()

    def sell(symbol, qty, spec, slip):
        assert qty == 10
        selling.set()
        assert resume.wait(10)
        return sell_result(10, 3)

    engine.broker.get_book_ticker.return_value = (98, 98.01)
    engine.broker.close_position_protective.side_effect = sell
    with ThreadPoolExecutor(max_workers=1) as pool:
        guard = pool.submit(engine.run_client_sl_guard, force_session_open=True)
        try:
            assert selling.wait(10)
            post_close(engine, [bar(i) for i in range(223)])
            assert engine.db.get_open_positions()[SYM].peak_fav == 120
        finally:
            resume.set()
        assert guard.result(timeout=10)["triggered"][0]["filled_qty"] == 3
    saved = engine.db.get_open_positions()[SYM]
    assert (saved.qty, saved.peak_fav, saved.trail_date, saved.entry_atr, saved.cur_sl) == (
        7, 120, "2026-08-11", 4, 105,
    )
    engine.broker.get_book_ticker.return_value = (110, 110.01)
    post_close(engine, [bar(i, 110, 112, 108, 110) for i in range(224)])
    assert engine.db.get_open_positions()[SYM].cur_sl == 106
    engine.broker.close_position_protective.assert_called_once()


def test_partial_close_uses_live_batch_quantity_and_protection(engine):
    old = position()
    live = replace(old, qty=12, cur_sl=105, peak_fav=120, trail_date=DAY, sl_order_id="live", entry_atr=5)
    engine.db.open_new_position(live)
    stale = replace(old, entry_date="2025-12-31")
    assert engine.db.apply_close_position_atomic(stale, DAY, 98, 3, 0, 0, "旧批次", False, 7) == (False, 0.0)
    assert not engine.db.get_recent_trades()
    assert engine.db.apply_close_position_atomic(old, DAY, 98, 3, 0, 0, "同批次", False, 7)[0]
    saved = engine.db.get_open_positions()[SYM]
    assert (saved.qty, saved.cur_sl, saved.peak_fav, saved.trail_date, saved.sl_order_id, saved.entry_atr) == (
        9, 105, 120, DAY, "live", 5,
    )


@pytest.mark.parametrize("initial_failure", [False, True])
def test_tier_replacement_rollback_keeps_first_order(engine, monkeypatch, initial_failure, caplog):
    engine.broker._poll_order_detail.return_value = ("CANCELED", 4, 99)
    inject_failure(engine.db, """AFTER UPDATE ON bot_state WHEN NEW.key='pending_buy_orders_json'
                                  AND NEW.value LIKE '%prior_filled_qty%'""")
    # 二档登记回滚后应立即保护首档。仅在首次入账也失败时才需要重启恢复。
    if initial_failure:
        monkeypatch.setattr(engine.db, "apply_initial_buy_fill_atomic", Mock(side_effect=OSError("首次入账失败")))
    result = run_tiered_buy(engine, monkeypatch, 10)
    assert "第二档买入准备失败" in caplog.text and "injected" in caplog.text
    engine.broker._place_equity_order.assert_called_once()
    if initial_failure:
        assert "首次入账失败" in result["skipped"][0]["reason"]
        (key, rec), = engine._get_pending_buy_orders().items()
        assert rec["order_id"] == "one" and not opening_fills(engine.db)
    else:
        assert result["opened"] and not engine._get_pending_buy_orders()
        assert engine.db.get_open_positions()[SYM].qty == 4 and opening_fills(engine.db) == [4]
    remove_failure(engine.db)
    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("CANCELED", 4, 99)
    assert restarted._reconcile_pending_buy_orders()["resolved"] == ([key] if initial_failure else [])
    assert restarted.db.get_open_positions()[SYM].qty == 4
    assert opening_fills(restarted.db) == [4]


@pytest.mark.parametrize("other", [True, False])
def test_tier_retry_other_order_or_explicit_rejection(engine, monkeypatch, other):
    def poll(oid, **kwargs):
        if other:
            engine._upsert_pending_buy_order({"symbol": "OTHER", "order_id": "other"})
        return "CANCELED", 4, 99

    engine.broker._poll_order_detail.side_effect = poll
    engine.broker._place_equity_order.side_effect = ["one", BinanceAPIError(-1013, "明确拒绝", 400)]
    run_tiered_buy(engine, monkeypatch, 10)
    assert engine.broker._place_equity_order.call_count == (1 if other else 2)
    assert list(engine._get_pending_buy_orders()) == (["other"] if other else [])
    assert engine._can_submit_new_buy() == (not other)
    assert engine.db.get_open_positions()[SYM].qty == 4
    assert opening_fills(engine.db) == [4]


@pytest.mark.parametrize("sold", [1, 4])
def test_trail_db_tolerates_terminal_roundoff_without_new_trade(engine, sold):
    engine.db.open_new_position(position(qty=4))
    configure_trail_sell(engine, sold)
    engine.broker.close_position_protective.return_value = replace(
        engine.broker.close_position_protective.return_value, order_status="NEW",
    )
    post_close(engine, [bar(i) for i in range(220)])
    rec = engine._get_pending_sell_orders()[SYM]
    assert engine.db.apply_us_trail_atomic(
        SYM, rec["entry_date"], rec["trail_date"], rec["trail_peak"], rec["cur_sl"],
        sell=rec, filled=1e-8, price=98, trade_date=DAY, estimate_fee=engine._estimate_leg_fee,
    )
    assert not engine._get_pending_sell_orders()
    assert len(engine.db.get_recent_trades()) == 1
    if sold == 4:
        assert not engine.db.get_open_positions()
    else:
        assert engine.db.get_open_positions()[SYM].qty == 3


def interrupt_second_buy(engine, monkeypatch):
    engine.broker._poll_order_detail.side_effect = [
        ("PARTIALLY_FILLED", 4, 99), ("CANCELED", 4, 99), RuntimeError("second poll"),
    ]
    result = run_tiered_buy(engine, monkeypatch, 10)
    assert "second poll" in result["skipped"][0]["reason"]
    engine.broker._poll_order_detail.side_effect = None
    engine.broker._poll_order_detail.return_value = ("NEW", 0, 0)


def flatten_wallet(engine, qty):
    engine.broker.get_exchange_positions.return_value = {SYM: {"qty": qty}}
    engine.broker.close_position_protective.return_value = sell_result(qty, qty)
    result = engine.flatten_all_positions()
    assert result["closed"][0]["qty"] == qty
    engine.broker.get_exchange_positions.return_value = {}


@pytest.mark.parametrize("last", [0, 6])
def test_flatten_prior_then_terminal_buy(engine, monkeypatch, last):
    interrupt_second_buy(engine, monkeypatch)
    flatten_wallet(engine, 4)
    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("FILLED" if last else "CANCELED", last, 100)
    assert restarted._reconcile_pending_buy_orders()["resolved"]
    assert not restarted._reconcile_pending_buy_orders()["resolved"]
    assert not restarted._get_pending_buy_orders()
    assert {s: p.qty for s, p in restarted.db.get_open_positions().items()} == ({SYM: 6} if last else {})
    assert opening_fills(restarted.db) == ([4, 6] if last else [4])


def test_flatten_unrecorded_delta_cannot_reopen(engine):
    pending_partial_buy(engine)
    # 已确认的部分成交会立即入账，查单须仍停在 4 股，才能模拟钱包先到账 2 股。
    engine.broker._poll_order_detail.return_value = ("PARTIALLY_FILLED", 4, 100)
    flatten_wallet(engine, 6)
    assert engine._get_pending_buy_orders()["cid"]["late_closed_qty"] == 2
    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("FILLED", 6, 100)
    assert restarted._reconcile_pending_buy_orders()["resolved"] == ["cid"]
    assert not restarted._reconcile_pending_buy_orders()["resolved"]
    assert not restarted.db.get_open_positions()
    assert opening_fills(restarted.db) == [4, 2]
    restarted.broker.get_book_ticker.return_value = (80, 81)
    restarted.run_client_sl_guard(force_session_open=True)
    restarted.broker.close_position_protective.assert_not_called()


@pytest.mark.parametrize("restart_before_booking", [False, True])
def test_prior_buy_protected_while_second_new(engine, monkeypatch, restart_before_booking):
    if restart_before_booking:
        inject_failure(engine.db, "BEFORE INSERT ON execution_fills WHEN NEW.side='OPEN'")
    interrupt_second_buy(engine, monkeypatch)
    if restart_before_booking:
        assert not opening_fills(engine.db) and not engine.db.get_open_positions()
        remove_failure(engine.db)
    else:
        assert opening_fills(engine.db) == [4]
        assert engine.db.get_open_positions()[SYM].cur_sl == 92
    restarted = make_engine(engine.db.db_path)
    restarted.broker.get_exchange_positions.return_value = {SYM: {"qty": 4}}
    restarted.broker._poll_order_detail.return_value = ("NEW", 0, 0)
    for _ in range(2):
        rec, = restarted._reconcile_pending_buy_orders()["still_pending"]
        assert "prior_filled_qty" not in rec and "prior_fill_price" not in rec
        assert rec["order_id"] == "two" and not restarted._can_submit_new_buy()
    saved = restarted.db.get_open_positions()[SYM]
    assert (saved.qty, saved.entry_price, saved.cur_sl, saved.entry_atr) == (4, 99, 92, 4)
    restarted.broker.get_book_ticker.return_value = (89, 89.01)
    restarted.broker.close_position_protective.return_value = sell_result(4, 4)
    assert restarted.run_client_sl_guard(force_session_open=True)["triggered"][0]["filled_qty"] == 4
    assert not restarted.db.get_open_positions()
    restarted.broker._poll_order_detail.return_value = ("FILLED", 6, 100)
    assert restarted._reconcile_pending_buy_orders()["resolved"]
    assert not restarted._reconcile_pending_buy_orders()["resolved"]
    assert restarted.db.get_open_positions()[SYM].qty == 6
    assert opening_fills(restarted.db) == [4, 6]


@pytest.mark.parametrize("wallet_qty,reported", [(10, 10), (6, 4)])
def test_flatten_during_buy_report_sells_once(engine, monkeypatch, wallet_qty, reported):
    broker = engine.broker
    paused, resume = Event(), Event()
    wallet = 0
    sales = []

    def place(side, qty, **kwargs):
        nonlocal wallet
        if side == "BUY":
            assert qty == 10
            wallet += wallet_qty
        else:
            sales.append(qty)
            if qty > wallet:
                raise BinanceAPIError(-1013, "余额不足", 400)
            wallet -= qty
        return side

    def poll(oid, timeout_sec):
        if oid == "BUY":
            if timeout_sec == 0.5:
                return "NEW", 0, 0
            paused.set()
            assert resume.wait(10)
            if reported < 10:
                return "PARTIALLY_FILLED", reported, 100
            return "FILLED", reported, 100
        return "FILLED", wallet_qty, 100

    broker.cancel_all_orders = Mock()
    broker._place_equity_order.side_effect = place
    broker._poll_order_detail.side_effect = poll
    broker.get_exchange_positions.side_effect = lambda: {SYM: {"qty": wallet}} if wallet else {}
    broker._get_funding_symbol_balance.side_effect = lambda sym, *, fast=False: (Decimal(str(wallet)), Decimal(0), True)
    broker._get_funding_symbol_qty.side_effect = lambda sym: wallet
    broker.close_position_protective = BinanceEquitySpotAdapter.close_position_protective.__get__(broker)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(run_tiered_buy, engine, monkeypatch, 10)
        try:
            assert paused.wait(10) and wallet == wallet_qty
            assert engine.flatten_all_positions()["closed"][0]["qty"] == wallet_qty
            assert wallet == 0
        finally:
            resume.set()
        task.result(timeout=10)
    assert sales == [wallet_qty] and wallet == 0
    assert not engine.db.get_open_positions() and opening_fills(engine.db) == [reported]
    if reported < wallet_qty:
        rec, = engine._get_pending_buy_orders().values()
        assert rec["late_closed_qty"] == wallet_qty - reported
        restarted = make_engine(engine.db.db_path)
        restarted.broker._poll_order_detail.return_value = ("CANCELED", wallet_qty, 100)
        assert restarted._reconcile_pending_buy_orders()["resolved"]
        assert opening_fills(engine.db) == [reported, wallet_qty - reported]
    assert not engine.db.get_open_positions() and not engine._get_pending_buy_orders()


@pytest.mark.parametrize("local_qty", [0, 4])
def test_flatten_credit_and_ledger_rollback_together(engine, local_qty):
    if local_qty:
        pending_partial_buy(engine)
    else:
        engine._upsert_pending_buy_order({
            "symbol": SYM, "engine": "A", "client_order_id": "cid", "order_id": "oid", "qty": 10,
        })
    engine.broker._poll_order_detail.return_value = ("NEW", 0, 0)
    engine.broker.get_exchange_positions.return_value = {SYM: {"qty": 6}}
    engine.broker.close_position_protective.return_value = sell_result(6, 6)
    inject_failure(engine.db, """AFTER UPDATE ON bot_state WHEN NEW.key='pending_buy_orders_json'
                                  AND NEW.value LIKE '%late_closed_qty%'""")
    result = engine.flatten_all_positions()
    assert not result["closed"] and any("injected" in item["reason"] for item in result["failed"])
    assert "late_closed_qty" not in engine._get_pending_buy_orders()["cid"]
    assert sum(pos.qty for pos in engine.db.get_open_positions().values()) == local_qty
    assert not engine.db.get_recent_trades()
    with engine.db._connect() as conn:
        assert not conn.execute("SELECT 1 FROM execution_fills WHERE side='CLOSE'").fetchone()


@pytest.mark.parametrize("credited,net", [(1, 3), (6, 0)])
def test_prior_booking_consumes_only_covered_shares(engine, credited, net):
    engine._upsert_pending_buy_order({
        "symbol": SYM, "engine": "A", "client_order_id": "cid", "order_id": "oid", "qty": 6,
        "exec_date": DAY, "prior_filled_qty": 4, "prior_fill_price": 99, "late_closed_qty": credited,
        "initial_sl": 92, "entry_atr": 4, "trail_peak": 120, "trail_sl": 105, "trail_date": DAY,
    })
    before = engine._get_pending_buy_orders()["cid"]
    engine.broker._poll_order_detail.return_value = ("NEW", 0, 0)
    assert engine._try_begin_symbol_exit(SYM)
    assert engine._reconcile_pending_buy_orders()["still_pending"]
    engine._end_symbol_exit(SYM)
    assert not opening_fills(engine.db)
    rec, = engine._reconcile_pending_buy_orders()["still_pending"]
    assert not engine.db.apply_pending_buy_prior_fill_atomic("cid", before, DAY, 0, "旧快照")
    assert rec.get("late_closed_qty", 0) == max(0, credited - 4)
    assert sum(p.qty for p in engine.db.get_open_positions().values()) == net
    engine.broker._poll_order_detail.return_value = ("FILLED", 6, 100)
    assert engine._reconcile_pending_buy_orders()["resolved"] == ["cid"]
    saved = engine.db.get_open_positions()[SYM]
    assert (saved.qty, saved.cur_sl, saved.peak_fav, saved.trail_date, saved.entry_atr) == (10 - credited, 105, 120, DAY, 4)
    assert opening_fills(engine.db) == [4, 6]


def test_late_buy_limits_sale_to_free_wallet(engine):
    spec = engine.broker.get_contract_specs([SYM])[SYM]
    engine.broker.get_exchange_positions.return_value = {SYM: {"qty": 3}}
    engine.broker.close_position_protective.return_value = sell_result(3, 3)
    assert engine._close_late_buy(position(), spec, 0.0015, "", 0, "oid", already_flattened=4) == (3, 3)
    engine.broker.close_position_protective.assert_called_once_with(SYM, 3, spec, 0.0015)
    assert engine.db.get_open_positions()[SYM].qty == 3
    assert opening_fills(engine.db) == [10]


def check_delayed_flatten(engine, local):
    if local:
        pending_partial_buy(engine)
    else:
        engine._upsert_pending_buy_order({
            "symbol": SYM, "engine": "A", "client_order_id": "cid", "order_id": "oid",
            "qty": 10, "initial_sl": 92, "entry_atr": 4, "exec_date": DAY,
        })
    engine.broker._poll_order_detail.return_value = ("NEW", 0, 0)
    engine.broker.get_exchange_positions.return_value = {SYM: {"qty": 6}}
    engine.broker.close_position_protective.return_value = replace(
        sell_result(6, 0), order_id="sell", order_status="NEW", unresolved_qty=6,
    )
    assert engine.flatten_all_positions()["pending_orders"]
    assert engine._get_pending_sell_orders()[SYM]["recorded_filled_qty"] == 0
    engine.broker.close_position_protective.assert_called_once()
    assert engine.broker.close_position_protective.call_args.args[1] == 6

    restarted = make_engine(engine.db.db_path)
    wallet = 6

    def poll(oid, **kwargs):
        nonlocal wallet
        if oid == "sell":
            wallet -= 6
            return "FILLED", 6, 98
        assert oid == "oid"
        return "FILLED", 6, 100

    restarted.broker._poll_order_detail.side_effect = poll
    restarted.broker.get_exchange_positions.side_effect = lambda: {SYM: {"qty": wallet}} if wallet else {}
    assert not restarted._reconcile_pending_sell_orders()
    assert restarted._get_pending_buy_orders()["cid"]["late_closed_qty"] == 6 - local
    assert not restarted.db.get_open_positions()
    for _ in range(2):
        restarted.run_watchdog(skip_yield_sync=True)
    assert not restarted._get_pending_buy_orders() and not restarted._get_pending_sell_orders()
    assert wallet == 0 and not restarted.db.get_open_positions()
    assert opening_fills(restarted.db) == ([4, 2] if local else [6])
    with restarted.db._connect() as conn:
        assert [row[0] for row in conn.execute("SELECT qty FROM execution_fills WHERE side='CLOSE'")] == [6]
        assert [row[0] for row in conn.execute("SELECT qty FROM trade_history")] == ([4] if local else [])
    restarted.broker.get_book_ticker.return_value = (85, 86)
    restarted.run_client_sl_guard(force_session_open=True)
    restarted.broker.close_position_protective.assert_not_called()


def test_delayed_flatten_before_buy_terminal(engine):
    check_delayed_flatten(engine, 0)


def test_delayed_flatten_exceeds_local_position(engine):
    check_delayed_flatten(engine, 4)


def check_terminal_flatten_race(engine, monkeypatch, after_settled):
    paused, resume = Event(), Event()
    broker = engine.broker
    wallet = 0
    sales = []

    def place(side, qty, **kwargs):
        nonlocal wallet
        if side == "BUY":
            wallet += qty
        else:
            sales.append(qty)
            if qty > wallet:
                raise BinanceAPIError(-1013, "余额不足", 400)
            wallet -= qty
        return side

    def pause_after(fn):
        def wrapped(*args, **kwargs):
            result = fn(*args, **kwargs)
            paused.set()
            assert resume.wait(10)
            return result
        return wrapped

    if after_settled:
        callbacks = engine._buy_callbacks

        def with_barrier(*args, **kwargs):
            keys, submitted, settled = callbacks(*args, **kwargs)
            return keys, submitted, pause_after(settled)

        monkeypatch.setattr(engine, "_buy_callbacks", with_barrier)
    else:
        monkeypatch.setattr(engine, "_finish_buy_submission", pause_after(engine._finish_buy_submission))
    broker.cancel_all_orders = Mock()
    broker._place_equity_order.side_effect = place
    broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    broker.get_exchange_positions.side_effect = lambda: {SYM: {"qty": wallet}} if wallet else {}
    broker._get_funding_symbol_balance.side_effect = lambda sym, *, fast=False: (Decimal(str(wallet)), Decimal(0), True)
    broker._get_funding_symbol_qty.side_effect = lambda sym: wallet
    broker.close_position_protective = BinanceEquitySpotAdapter.close_position_protective.__get__(broker)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(run_tiered_buy, engine, monkeypatch, 10)
        try:
            assert paused.wait(10) and wallet == 10
            assert engine._get_pending_buy_orders()
            assert engine.flatten_all_positions()["closed"][0]["qty"] == 10
            rec, = engine._get_pending_buy_orders().values()
            assert rec["late_closed_qty"] == 10
        finally:
            resume.set()
        assert not task.result(timeout=10)["opened"]
    assert sales == [10] and wallet == 0 and not engine.db.get_open_positions()
    assert opening_fills(engine.db) == [10]
    assert not engine._get_pending_buy_orders() and not engine._get_pending_sell_orders()


def test_flatten_after_terminal_buy_callback(engine, monkeypatch):
    check_terminal_flatten_race(engine, monkeypatch, True)


def test_flatten_after_finish_buy_submission(engine, monkeypatch):
    check_terminal_flatten_race(engine, monkeypatch, False)


def test_terminal_buy_initial_failure_restart(engine, monkeypatch):
    engine.broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    inject_failure(engine.db, "BEFORE INSERT ON execution_fills WHEN NEW.side='OPEN'")
    result = run_tiered_buy(engine, monkeypatch, 10)
    assert "injected" in result["skipped"][0]["reason"]
    assert not engine.db.get_open_positions() and not opening_fills(engine.db)
    rec, = engine._get_pending_buy_orders().values()
    assert rec["order_id"] == "one" and rec["recorded_filled_qty"] == 0
    remove_failure(engine.db)
    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    restarted.broker.get_exchange_positions.return_value = {SYM: {"qty": 10}}
    for _ in range(2):
        assert not restarted.run_watchdog(skip_yield_sync=True)["orphans"]
    assert not restarted._get_pending_buy_orders() and opening_fills(restarted.db) == [10]
    pos = restarted.db.get_open_positions()[SYM]
    assert (pos.qty, pos.cur_sl, pos.entry_atr) == (10, 92, 4)


def test_last_tier_partial_guard_covers_all_shares(engine, monkeypatch):
    interrupt_second_buy(engine, monkeypatch)
    engine.broker.get_exchange_positions.return_value = {SYM: {"qty": 6}}
    engine.broker._poll_order_detail.return_value = ("PARTIALLY_FILLED", 2, 100)
    for _ in range(2):
        assert not engine.run_watchdog(skip_yield_sync=True)["orphans"]
        rec, = engine._get_pending_buy_orders().values()
        assert rec["recorded_filled_qty"] == 2 and not engine._can_submit_new_buy()
        pos = engine.db.get_open_positions()[SYM]
        assert (pos.qty, pos.cur_sl, pos.entry_atr) == (6, 92, 4)
    engine.broker.get_book_ticker.return_value = (89, 89.01)
    engine.broker.close_position_protective.return_value = sell_result(6, 6)
    assert engine.run_client_sl_guard(force_session_open=True)["triggered"][0]["filled_qty"] == 6
    assert engine.broker.close_position_protective.call_args.args[1] == 6
    engine.broker.get_exchange_positions.return_value = {}
    engine.broker._poll_order_detail.return_value = ("CANCELED", 2, 100)
    assert not engine.run_watchdog(skip_yield_sync=True)["orphans"]
    assert not engine.db.get_open_positions() and not engine._get_pending_buy_orders()
    assert opening_fills(engine.db) == [4, 2]


def test_last_tier_partial_credit_and_terminal_delta(engine, monkeypatch):
    interrupt_second_buy(engine, monkeypatch)
    flatten_wallet(engine, 7)
    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("PARTIALLY_FILLED", 2, 100)
    for _ in range(2):
        rec, = restarted._reconcile_pending_buy_orders()["still_pending"]
        assert (rec["recorded_filled_qty"], rec["late_closed_qty"]) == (2, 1)
        assert not restarted.db.get_open_positions() and opening_fills(restarted.db) == [4, 2]
    restarted.broker._poll_order_detail.return_value = ("FILLED", 6, 100)
    restarted.broker.get_exchange_positions.return_value = {SYM: {"qty": 3}}
    for _ in range(2):
        assert not restarted.run_watchdog(skip_yield_sync=True)["orphans"]
    assert not restarted._get_pending_buy_orders()
    assert restarted.db.get_open_positions()[SYM].qty == 3
    assert opening_fills(restarted.db) == [4, 2, 4]


def assert_pending_protection(engine, qty):
    rec, = engine._get_pending_buy_orders().values()
    assert rec["recorded_filled_qty"] == 2 and not engine._can_submit_new_buy()
    pos = engine.db.get_open_positions()[SYM]
    assert (pos.qty, pos.entry_atr, pos.initial_sl, pos.cur_sl, pos.sl_order_id) == (
        qty, 4, 92, 92, "CLIENT_GUARD",
    )
    return rec


def trigger_pending_buy_guard(engine, qty):
    engine.broker.get_exchange_positions.return_value = {SYM: {"qty": qty}}
    engine.broker.get_book_ticker.return_value = (89, 89.01)
    engine.broker.close_position_protective.return_value = sell_result(qty, qty)
    assert engine.run_client_sl_guard(force_session_open=True)["triggered"][0]["filled_qty"] == qty
    assert engine.broker.close_position_protective.call_count == 1
    assert engine.broker.close_position_protective.call_args.args[1] == qty
    assert not engine.db.get_open_positions()


def test_r8_01_first_tier_recheck_timeout_guard(engine, monkeypatch):
    engine.broker._poll_order_detail.side_effect = [
        ("PARTIALLY_FILLED", 2, 100), TimeoutError("撤单复查超时"),
    ]
    run_tiered_buy(engine, monkeypatch, 10)
    rec = assert_pending_protection(engine, 2)
    assert (rec["order_id"], rec["status"], rec["qty"]) == ("one", "UNKNOWN", 8)
    assert rec["reserved_notional"] == pytest.approx(8 * rec["limit_price"])
    assert engine.db.get_open_positions()[SYM].entry_price == 100
    assert opening_fills(engine.db) == [2]
    assert engine.broker._place_equity_order.call_count == 1
    trigger_pending_buy_guard(engine, 2)


def test_r8_02_last_tier_recheck_timeout_guard(engine, monkeypatch):
    # 使用真实轮询，末档已读到部分成交后请求异常，撤单与复查也分别失败。
    broker = engine.broker
    first = dict(status="CANCELED", filledQty="4", avgFilledPrice="99")
    broker._signed_request = Mock(side_effect=[
        first, first, dict(status="PARTIALLY_FILLED", filledQty="2", avgFilledPrice="100"),
        BinanceAPIError(-1007, "查单异常", 503), TimeoutError("撤单复查超时"),
    ])
    broker._poll_order_detail = BinanceEquitySpotAdapter._poll_order_detail.__get__(broker)
    broker._cancel_order.side_effect = [True, TimeoutError("撤单超时")]
    run_tiered_buy(engine, monkeypatch, 10)
    rec = assert_pending_protection(engine, 6)
    assert (rec["order_id"], rec["status"], rec["qty"]) == ("two", "UNKNOWN", 4)
    assert broker._signed_request.call_count == 5 and broker._cancel_order.call_count == 2
    assert engine.db.get_open_positions()[SYM].entry_price == pytest.approx(596 / 6)
    assert opening_fills(engine.db) == [6]
    trigger_pending_buy_guard(engine, 6)


def test_r8_03_recheck_timeout_terminal_delta_and_credit_once(engine, monkeypatch):
    engine.broker._poll_order_detail.side_effect = [
        ("PARTIALLY_FILLED", 4, 99), ("CANCELED", 4, 99),
        ("PARTIALLY_FILLED", 2, 100), TimeoutError("撤单复查超时"),
    ]
    run_tiered_buy(engine, monkeypatch, 10)
    assert_pending_protection(engine, 6)
    engine.broker._poll_order_detail.side_effect = None
    engine.broker._poll_order_detail.return_value = ("PARTIALLY_FILLED", 2, 100)
    flatten_wallet(engine, 7)
    (key, rec), = engine._get_pending_buy_orders().items()
    assert rec["late_closed_qty"] == 1
    restarted = make_engine(engine.db.db_path)
    restarted.broker._poll_order_detail.return_value = ("FILLED", 6, 100)
    assert restarted._reconcile_pending_buy_orders()["resolved"] == [key]
    assert not restarted._reconcile_pending_buy_orders()["resolved"]
    assert restarted.db.get_open_positions()[SYM].qty == 3
    assert opening_fills(restarted.db) == [6, 4]
    assert engine.broker.close_position_protective.call_count == 1


def test_r8_04_history_partial_after_detail_timeout_guard(engine, monkeypatch):
    interrupt_second_buy(engine, monkeypatch)
    engine.broker.get_exchange_positions.return_value = {SYM: {"qty": 6}}
    engine.broker._poll_order_detail.side_effect = TimeoutError("详情超时")
    engine.broker._lookup_order_in_history = Mock(return_value=dict(
        status="PARTIALLY_FILLED", executedQty="2", avgPrice="100",
    ))
    for _ in range(2):
        assert not engine.run_watchdog(skip_yield_sync=True)["orphans"]
        assert_pending_protection(engine, 6)
        assert opening_fills(engine.db) == [4, 2]
    trigger_pending_buy_guard(engine, 6)


def test_r8_05_regressed_history_cannot_clear_partial(engine, monkeypatch, caplog):
    interrupt_second_buy(engine, monkeypatch)
    engine.broker._poll_order_detail.return_value = ("PARTIALLY_FILLED", 2, 100)
    engine.broker._lookup_order_in_history = Mock(return_value=dict(
        status="CANCELED", filledQty="0", avgFilledPrice="98",
    ))
    for _ in range(2):
        assert not engine._reconcile_pending_buy_orders()["resolved"]
        assert assert_pending_protection(engine, 6)["status"] == "PARTIALLY_FILLED"
    assert "成交量回退" in caplog.text
    assert opening_fills(engine.db) == [4, 2]
    assert engine.db.get_open_positions()[SYM].entry_price == pytest.approx(596 / 6)


def test_r8_06_terminal_convergence_reopens_buy_gate(engine, monkeypatch):
    interrupt_second_buy(engine, monkeypatch)
    key, = engine._get_pending_buy_orders()
    engine.db.patch_pending_buy(key, {"order_id": ""})
    engine.broker.get_open_orders.return_value = [dict(
        symbol=SYM, side="BUY", clientOrderId=key, orderId="two",
        status="PARTIALLY_FILLED", filledQty="2", avgFilledPrice="100",
    )]
    engine.broker._poll_order_detail.return_value = ("CANCELED", 0, 0)
    history = engine.broker._lookup_order_in_history = Mock(return_value=dict(status="CANCELED", filledQty="0"))
    assert engine._reconcile_pending_buy_orders()["still_pending"]
    assert_pending_protection(engine, 6)
    history.assert_called_once()
    # 已入账进度仍高于详情时要继续查历史，正常终态收敛后无需额外请求。
    assert engine._reconcile_pending_buy_orders()["still_pending"]
    assert history.call_count == 2
    history.return_value = dict(status="CANCELED", filledQty="3", avgFilledPrice="100")
    engine.broker._poll_order_detail.return_value = ("CANCELED", 3, 100)
    engine.broker.get_exchange_positions.return_value = {SYM: {"qty": 7}}
    for _ in range(2):
        assert not engine.run_watchdog(skip_yield_sync=True)["orphans"]
    assert history.call_count == 2
    assert not engine._get_pending_buy_orders() and engine._can_submit_new_buy()
    assert opening_fills(engine.db) == [4, 2, 1]
    assert engine.db.get_open_positions()[SYM].qty == engine.broker.get_exchange_positions()[SYM]["qty"] == 7


@pytest.fixture
def r9_adapter(engine, monkeypatch):
    # 仅在适配器模块内推进轮询时间，详情、历史、活动单均从离线原始响应解析。
    clock = Mock()
    clock.time.return_value = 1_800_000_000.0

    def advance(seconds):
        clock.time.return_value += seconds

    clock.sleep.side_effect = advance
    monkeypatch.setattr(binance_equity_spot, "time", clock)
    adapter = BinanceEquitySpotAdapter([CFG])
    adapter._signed_request = Mock()
    engine.broker._poll_order_detail = adapter._poll_order_detail
    engine.broker._lookup_order_in_history = adapter._lookup_order_in_history
    engine.broker._lookup_order_by_client_id_in_history = adapter._lookup_order_by_client_id_in_history
    return adapter


def r9_pending_second(engine, monkeypatch, adapter, *, send_timeout=False):
    first = dict(status="CANCELED", filledQty="4", avgFilledPrice="99")
    adapter._signed_request.side_effect = [first, first, TimeoutError("末档详情超时")]
    if send_timeout:
        engine.broker._place_equity_order.side_effect = ["one", TimeoutError("末档发送超时")]
    run_tiered_buy(engine, monkeypatch, 10)
    assert opening_fills(engine.db) == [4]
    (key, rec), = engine._get_pending_buy_orders().items()
    assert rec["order_id"] == ("" if send_timeout else "two")
    assert not engine._can_submit_new_buy()
    return key


@pytest.mark.parametrize("failure", [TimeoutError("重报价超时"), {}], ids=["timeout", "empty"])
def test_r9_01_requote_failure_protects_first_fill(engine, monkeypatch, r9_adapter, failure, caplog):
    broker = engine.broker
    first = dict(status="CANCELED", filledQty="4", avgFilledPrice="99")
    r9_adapter._signed_request.return_value = first
    r9_adapter._market_get = Mock(return_value=dict(bidPrice="99.99", askPrice="100"))
    broker.get_book_ticker.side_effect = r9_adapter.get_book_ticker

    def place(**kwargs):
        r9_adapter._market_get.side_effect = [failure]
        return "one"

    broker._place_equity_order.side_effect = place
    assert run_tiered_buy(engine, monkeypatch, 10)["opened"]
    assert "第二档买入准备失败" in caplog.text
    broker._place_equity_order.assert_called_once()
    assert not engine._get_pending_buy_orders() and opening_fills(engine.db) == [4]
    pos = engine.db.get_open_positions()[SYM]
    assert (pos.qty, pos.entry_price, pos.cur_sl, pos.sl_order_id) == (4, 99, 92, "CLIENT_GUARD")
    broker.get_book_ticker.side_effect = None
    trigger_pending_buy_guard(engine, 4)


def test_r9_02_unknown_positive_delta_guard(engine, monkeypatch, r9_adapter):
    r9_pending_second(engine, monkeypatch, r9_adapter)
    for _ in range(2):
        r9_adapter._signed_request.side_effect = [
            dict(status="PARTIALLY_FILLED", filledQty="2", avgFilledPrice="100"),
            TimeoutError("详情超时"), {"rows": []},
        ]
        assert engine._reconcile_pending_buy_orders()["still_pending"]
        assert r9_adapter._signed_request.call_args.args[1].endswith("/history")
        assert_pending_protection(engine, 6)
        assert opening_fills(engine.db) == [4, 2]
    trigger_pending_buy_guard(engine, 6)


@pytest.mark.parametrize("source", ["filled", "missing", "history_missing"])
def test_r9_03_raw_open_order_blocks_zero_cancel(engine, monkeypatch, r9_adapter, source):
    key = r9_pending_second(engine, monkeypatch, r9_adapter, send_timeout=True)
    fields = dict(avgFilledPrice="100", avgPrice="100", limitPrice="100.25")
    if source == "filled":
        fields.update(filledQty="2", executedQty="2")
    raw = dict(symbol="NVDA", side="BUY", orderId="two", clientOrderId=key,
               status="PARTIALLY_FILLED", quantity="6", **fields)
    zero = dict(orderId="two", status="CANCELED", filledQty="0")

    # 历史无量时，首轮详情超时，第二轮再收到零量终态。
    hist = zero
    if source == "history_missing":
        hist = dict(raw, executedQty="")
        raw["status"] = "NEW"
    details = Mock(side_effect=[TimeoutError("详情超时"), zero] if source == "history_missing" else [zero, zero])

    def request(method, path, params=None):
        if path.endswith("/detail"):
            return details()
        if path.endswith("/open-orders"):
            return {"data": [raw]}
        return {"rows": [hist]}

    r9_adapter._signed_request.side_effect = request
    engine.broker.get_open_orders = r9_adapter.get_open_orders
    row, = engine.broker.get_open_orders(SYM)
    assert {k: row.get(k) for k in fields} == fields
    for _ in range(2):
        rec, = engine._reconcile_pending_buy_orders()["still_pending"]
        assert rec["order_id"] == "two" and not engine._can_submit_new_buy()
        if source == "filled":
            assert_pending_protection(engine, 6)
            assert opening_fills(engine.db) == [4, 2]
        else:
            assert rec["recorded_filled_qty"] == 0 and opening_fills(engine.db) == [4]


def r9_history_regression(engine, adapter):
    zero = dict(orderId="two", status="CANCELED", filledQty="0")
    adapter._signed_request.reset_mock()
    adapter._signed_request.side_effect = [
        dict(status="PARTIALLY_FILLED", filledQty="2", avgFilledPrice="100"),
        BinanceAPIError(486218, "Order not found", 400), {"rows": [zero]}, {"rows": [zero]},
    ]
    assert engine._reconcile_pending_buy_orders()["still_pending"]
    assert [c.args[1].rsplit("/", 1)[-1] for c in adapter._signed_request.call_args_list] == [
        "detail", "detail", "history", "history",
    ]
    assert_pending_protection(engine, 6)
    assert opening_fills(engine.db) == [4, 2]


def test_r9_04_history_regression_after_486218(engine, monkeypatch, r9_adapter):
    r9_pending_second(engine, monkeypatch, r9_adapter)
    r9_history_regression(engine, r9_adapter)


def test_r9_05_cancel_regression_stops_second_tier(engine, monkeypatch, r9_adapter):
    broker = engine.broker

    def detail(method, path, params):
        if broker._cancel_order.called:
            return dict(status="CANCELED", filledQty="0")
        return dict(status="PARTIALLY_FILLED", filledQty="2", avgFilledPrice="99")

    r9_adapter._signed_request.side_effect = detail
    run_tiered_buy(engine, monkeypatch, 10)
    broker._cancel_order.assert_called_once_with("one")
    broker._place_equity_order.assert_called_once()
    rec = assert_pending_protection(engine, 2)
    assert (rec["status"], rec["order_id"], rec["qty"]) == ("PARTIALLY_FILLED", "one", 8)
    assert rec["reserved_notional"] == pytest.approx(8 * rec["limit_price"])
    assert opening_fills(engine.db) == [2]


def test_r9_06_terminal_delta_matches_wallet_once(engine, monkeypatch, r9_adapter):
    key = r9_pending_second(engine, monkeypatch, r9_adapter)
    r9_history_regression(engine, r9_adapter)
    r9_adapter._signed_request.side_effect = [
        dict(status="FILLED", filledQty="0"), dict(status="CANCELED", executedQty="3", avgPrice="100"),
    ]
    engine.broker.get_exchange_positions.return_value = {SYM: {"qty": 7}}
    assert engine._reconcile_pending_buy_orders()["resolved"] == [key]
    assert not engine._reconcile_pending_buy_orders()["resolved"]
    assert not engine._get_pending_buy_orders() and engine._can_submit_new_buy()
    assert opening_fills(engine.db) == [4, 2, 1]
    assert engine.db.get_open_positions()[SYM].qty == engine.broker.get_exchange_positions()[SYM]["qty"] == 7


@pytest.mark.parametrize(
    "partial_qty,zero_source",
    [("", "detail"), ("", "history"), ("", "timeout_history"), ("0", "detail"), ("0", "history")],
)
def test_r10_01_486218_missing_partial_qty_blocks_zero_cancel(
    engine, monkeypatch, r9_adapter, partial_qty, zero_source,
):
    key = r9_pending_second(engine, monkeypatch, r9_adapter, send_timeout=True)
    raw_new = dict(symbol="NVDA", side="BUY", orderId="two", clientOrderId=key,
                   status="NEW", quantity="6", limitPrice="100.25")
    missing_partial = dict(orderId="two", status="PARTIALLY_FILLED", executedQty=partial_qty, avgPrice="100")
    zero_cancel = dict(orderId="two", status="CANCELED", filledQty="0")
    final_3 = dict(orderId="two", status="CANCELED", executedQty="3", avgPrice="100")

    if zero_source == "detail":
        detail_seq = [BinanceAPIError(486218, "Order not found", 400), zero_cancel]
        hist_seq = [{"rows": [missing_partial]}, {"rows": [zero_cancel]}]
    elif zero_source == "timeout_history":
        detail_seq = [BinanceAPIError(486218, "Order not found", 400), TimeoutError("详情超时")]
        hist_seq = [{"rows": [missing_partial]}, {"rows": [zero_cancel]}]
    else:
        detail_seq = [BinanceAPIError(486218, "Order not found", 400),
                      BinanceAPIError(486218, "Order not found", 400)]
        hist_seq = [{"rows": [missing_partial]}, {"rows": [zero_cancel]}, {"rows": [zero_cancel]}]
    details = Mock(side_effect=detail_seq)
    hists = Mock(side_effect=hist_seq)

    def request(method, path, params=None):
        if path.endswith("/open-orders"):
            return {"data": [raw_new]}
        if path.endswith("/detail"):
            return details()
        return hists()

    r9_adapter._signed_request.side_effect = request
    engine.broker.get_open_orders = r9_adapter.get_open_orders

    rec, = engine._reconcile_pending_buy_orders()["still_pending"]
    assert rec["order_id"] == "two"
    assert rec["status"] == "PARTIALLY_FILLED"
    assert not engine._can_submit_new_buy()
    assert opening_fills(engine.db) == [4]

    # 下一轮收敛至可信累计成交 3 股（总 7 股），正确补差并解除门禁，守护完整卖出 7 股。
    r9_adapter._signed_request.side_effect = [final_3]
    engine.broker.get_exchange_positions.return_value = {SYM: {"qty": 7}}
    assert engine._reconcile_pending_buy_orders()["resolved"] == [key]
    assert not engine._get_pending_buy_orders() and engine._can_submit_new_buy()
    assert opening_fills(engine.db) == [4, 3]
    assert engine.db.get_open_positions()[SYM].qty == 7
    trigger_pending_buy_guard(engine, 7)


@pytest.mark.parametrize(
    "partial_qty,repoll_source",
    [("", "detail"), ("", "history"), ("0", "detail"), ("0", "history")],
)
def test_r12_01_second_tier_missing_partial_cancel_repoll(
    engine, monkeypatch, r9_adapter, partial_qty, repoll_source,
):
    first = dict(status="CANCELED", filledQty="4", avgFilledPrice="99")
    missing_partial = dict(orderId="two", status="PARTIALLY_FILLED", executedQty=partial_qty, avgPrice="100")
    zero_cancel = dict(orderId="two", status="CANCELED", filledQty="0")
    final_3 = dict(orderId="two", status="CANCELED", executedQty="3", avgPrice="100")

    if repoll_source == "detail":
        detail_seq = [first, first, BinanceAPIError(486218, "Order not found", 400),
                      TimeoutError("详情超时"), zero_cancel]
        hist_seq = [{"rows": [missing_partial]}, {"rows": [zero_cancel]}]
    else:
        detail_seq = [first, first, BinanceAPIError(486218, "Order not found", 400),
                      TimeoutError("详情超时"), BinanceAPIError(486218, "Order not found", 400)]
        hist_seq = [{"rows": [missing_partial]}, {"rows": [zero_cancel]}, {"rows": [zero_cancel]}]
    details = Mock(side_effect=detail_seq)
    hists = Mock(side_effect=hist_seq)

    def request(method, path, params=None):
        if path.endswith("/detail"):
            return details()
        return hists()

    r9_adapter._signed_request.side_effect = request
    run_tiered_buy(engine, monkeypatch, 10)
    assert opening_fills(engine.db) == [4]
    (key, rec), = engine._get_pending_buy_orders().items()
    assert rec["order_id"] == "two"
    assert rec["status"] == "PARTIALLY_FILLED"
    assert not engine._can_submit_new_buy()

    # 下一轮收敛至可信累计成交 3 股（总 7 股），正确补差并解除门禁，守护完整卖出 7 股。
    r9_adapter._signed_request.side_effect = [final_3]
    engine.broker.get_exchange_positions.return_value = {SYM: {"qty": 7}}
    assert engine._reconcile_pending_buy_orders()["resolved"] == [key]
    assert not engine._get_pending_buy_orders() and engine._can_submit_new_buy()
    assert opening_fills(engine.db) == [4, 3]
    assert engine.db.get_open_positions()[SYM].qty == 7
    trigger_pending_buy_guard(engine, 7)
