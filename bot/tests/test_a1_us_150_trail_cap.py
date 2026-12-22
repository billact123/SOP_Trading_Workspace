"""A1_US_150 吊灯封顶专项回归。只使用合成日线、临时 SQLite 和离线委托。"""

import math
import sqlite3
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from bot import runner
from bot.core.indicators import calc_atr
from bot.core.models import Bar, ExecutionResult, PositionRecord, SignalCandidate, SymbolConfig
from bot.core.strategy_us_v3b import (
    StrategyUsV3B,
    StrategyUsV4,
    _effective_trail_atr,
    _sanitize_positive_float,
)
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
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
