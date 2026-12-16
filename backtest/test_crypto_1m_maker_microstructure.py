"""无网络依赖的合成路径及冻结数据回归测试。"""
import math
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_crypto_1m_maker_microstructure as m
from run_deployed_a96ebae_master_backtest import coupled_bootstrap_with_breakers


def signal(d=1, eng="V6"):
    return m.Signal("BTCUSDT", 0, 14400000, 10, eng, d, 100 - d * 4, 2, 1, 0)


FLAT = m.Minute(100, 100, 100, 100)
WIDE = m.Minute(100, 101, 99, 100)
CFG = m.Config(m.FB, 2, 0, 5)


@pytest.mark.parametrize("d", [1, -1])
def test_zero_offset_requires_trade_through(d):
    rows = [FLAT, WIDE, FLAT]
    assert m.execute(signal(d), rows, CFG) == m.Fill("maker", 1, 100)
    assert m.execute(signal(d), rows, replace(CFG, touch=True)).minute == 0


@pytest.mark.parametrize("d", [1, -1])
def test_nonzero_touch_and_strict(d):
    cfg = replace(CFG, off=5)
    px = 100 * (1 - d * .0005)
    touch = m.Minute(100, max(100, px), min(100, px), px)
    assert m.execute(signal(d), [touch, FLAT, WIDE], cfg).kind == "fallback"
    fill = m.execute(signal(d), [touch], replace(cfg, touch=True))
    assert fill == m.Fill("maker", 0, px) and fill.fee == .0002


@pytest.mark.parametrize("d", [1, -1])
def test_timeout_uses_open_not_extreme(d):
    px = 100 + d
    fill = m.execute(signal(d), [FLAT, FLAT, m.Minute(px, 120, 80, 110)], CFG)
    assert fill == m.Fill("fallback", 2, px * (1 + d * .0005), 100)
    assert fill.fee == .0005


def test_skip_never_reads_timeout_bar():
    assert m.execute(signal(), [FLAT, FLAT], replace(CFG, mode=m.SKIP)).kind == "skipped"


@pytest.mark.parametrize("price", [95, 96, 96.9, 106])
def test_fallback_rechecks_actual_distance(price):
    assert m.execute(signal(), [FLAT, FLAT, m.Minute(*([price] * 4))], CFG).kind == "fallback_aborted"


def test_reprice_sizing_tp_and_bounds():
    s = signal()
    assert m.valid_distance(s, 97) and m.valid_distance(s, 106)
    p = m.open_trade(s, m.Fill("fallback", 2, 102), 10000, 1, 30000)
    assert p.qty == pytest.approx(143 / 6)
    assert p.tp == pytest.approx(102 + 1.15 * 6)
    assert p.entry_ms == s.entry_ms + 120000


@pytest.mark.parametrize("d", [1, -1])
def test_fill_minute_ignores_take_profit(d):
    high = m.Minute(100, 108, 99, 101) if d == 1 else m.Minute(100, 101, 92, 99)
    args = (0, d, 100 - d * 4, 100 + d * 5, 100)
    assert m.minute_path([high, FLAT], *args)[0] == 0
    assert m.minute_path([high, high], *args)[:3] == (100 + d * 5, False, 1)


@pytest.mark.parametrize("d", [1, -1])
@pytest.mark.parametrize("minute", [0, 1])
def test_stop_precedes_tp(d, minute):
    rows = [FLAT] * minute + [m.Minute(100, 110, 90, 100)]
    sl = 100 - d * 4
    assert m.minute_path(rows, 0, d, sl, 100 + d * 5, 100)[:3] == (sl, True, minute)


def test_pre_fill_range_excluded_and_last_minute_included():
    rows = [m.Minute(100, 130, 80, 100)] + [FLAT] * 238 + [WIDE]
    assert m.minute_path(rows, 1, 1, 96, 0, 100) == (0, False, None, 101)
    assert m.minute_path(rows, 1, -1, 104, 0, 100) == (0, False, None, 99)


@pytest.mark.parametrize("mode,eng", [(m.HV, "V6"), (m.HD, "DC")])
def test_hybrid_dispatch(mode, eng):
    cfg = replace(CFG, mode=mode)
    for e in ("V6", "DC"):
        f = m.execute(signal(eng=e), [WIDE], cfg)
        assert f.kind == ("maker" if eng == e else "taker")


def test_group_stats_exclude_aborts_from_realized_r():
    r = m.Run(CFG)
    for i, pnl in enumerate([80, -40, None]):
        s = signal()._replace(sig_ms=i)
        if pnl is None:
            r.attempts[s] = m.Fill("fallback_aborted", 2, 0, 15)
            continue
        f = r.attempts[s] = m.Fill("maker", 1, 100)
        r.trades[s] = m.Trade(s, f, 10, 1000, 96, 105, 100, 99, 100, pnl, pnl < 0)
    g = m.groups(r)
    a = g["maker"]
    assert a["share_pct"] == pytest.approx(200 / 3)
    assert a["win_pct"] == a["first_sl_pct"] == 50
    assert a["mean_r"] == .5 and a["payoff_r"] == 2
    assert g["fallback_aborted"]["mean_r"] is None
    assert g["fallback_aborted"]["chase_bp"] == 15


def test_pairing_includes_missed_signals():
    r, b = m.Run(CFG), m.Run(replace(CFG, mode=m.TAKER))
    s, t = signal(), signal(-1)
    b.trades[s] = m.Trade(s, m.Fill("taker", 0, 100), 10, 1000, 96, 105, 100, pnl=1)
    b.trades[t] = m.Trade(t, m.Fill("taker", 0, 100), 10, 1000, 104, 95, 100, pnl=2)
    r.trades[s] = m.Trade(s, m.Fill("maker", 1, 100), 10, 1000, 96, 105, 100, pnl=1.8)
    stats = m.paired(r, b)
    assert stats["matched_net_bp"] == 8
    assert stats["net_bp"] == -6 and stats["missed_cost_bp"] == 10
    assert stats["fee_bp"] + stats["improvement_bp"] - stats["chase_bp"] - (
        stats["selection_cost_bp"] + stats["missed_cost_bp"]) == stats["net_bp"]


@pytest.fixture(scope="module")
def market():
    return m.load_market()


def test_all_windows_are_reconciled(market):
    assert market.audit["rows"] == 533040
    assert market.audit["exact"] == 2219
    assert {(s, d["date"]) for s, v in market.audit["coins"].items() for d in v["discrepancies"]} == {
        ("BTCUSDT", "2024-10-28"), ("SOLUSDT", "2023-11-10")}


def test_4h_daily_parity(market):
    r = m.simulate(market, m.Config(m.FOUR))
    assert m.check_reference(market, r) == dict(days=2163, trades=862, max_abs_eq_diff=0.0)
    assert round(m.summary(r)["cagr_pct"], 2) == 42.20


@pytest.mark.parametrize("cut,days,windows", [("2022-06-30", 546, 559), ("2024-06-30", 1277, 1214)])
def test_physical_truncation(market, cut, days, windows):
    item, = m.physical_checks(market, (10, 0), [cut])
    assert item["windows"] == windows
    assert item["removed"]["1m"] == (2221 - windows) * 240
    assert len(item["checks"]) == 6
    for row in item["checks"]:
        assert row["signals_equal"] and row["fills_equal"]
        assert row["days"] == days and row["max_abs_eq_diff"] == 0.0


def test_bootstrap_matches_scalar_reference():
    pairs = [(str(i), .038 * math.cos(i / 5), 0, .05 * math.sin(i / 9), 0) for i in range(360)]
    expected = coupled_bootstrap_with_breakers(pairs, runs=64, seed=m.SEED)
    actual = m.bootstrap(pairs, runs=64)
    for key in ("p50_dd", "p95_dd", "p99_dd", "med_cagr", "any_leg_trip_pct"):
        assert round(actual[key], 2) == expected[key]
    assert round(actual["avg_rebals_5y"], 1) == expected["avg_rebals_5y"] > 0
    assert round(actual["us_trip_pct"], 2) == expected["us_p_trip_35"]
    assert round(actual["cr_trip_pct"], 2) == expected["cr_p_trip_40"]


def test_neighbors_exclude_self_at_edge():
    assert set(m.neighbors((10, 0))) == {(5, 0), (5, 2), (10, 2), (15, 0), (15, 2)}


def test_dc_trail_updates_only_after_entry_bar_close():
    s = signal(eng="DC")
    r = m.Run(CFG)
    p = m.open_trade(s, m.Fill("maker", 1, 100), 10000, 1, 30000)
    market = m.Market({}, {}, {s.sym: ([], [])}, {s.sym: {s.entry_ms: [
        m.Minute(100, 150, 90, 100), WIDE, m.Minute(100, 110, 99, 104)]}}, [], {})
    m.advance(market, p, s.entry_ms, None, 2, r)
    assert p.peak == 110 and p.sl == 103 and not p.exit_ms
    assert m.four_hour_path(FLAT, 1, p.sl, 0, p.peak, True)[:2] == (100, True)


def test_short_stop_slippage_and_funding_time():
    s = signal(-1)
    r = m.Run(CFG)
    p = m.open_trade(s, m.Fill("maker", 1, 100), 10000, 1, 30000)
    times = [p.entry_ms - 1, p.entry_ms, p.entry_ms + 1, p.entry_ms + m.MINUTE]
    market = m.Market({}, {}, {s.sym: (times, [.1, .1, .001, .1])},
                      {s.sym: {s.entry_ms: [FLAT, m.Minute(100, 105, 90, 101)]}}, [], {})
    m.advance(market, p, s.entry_ms, None, 2, r)
    assert p.exit_px == 104 * 1.002 and p.first_sl
    assert r.fund == -p.notional * .001
    assert r.fee == pytest.approx(p.qty * (100 * .0002 + p.exit_px * .0005))


def test_gate4_uses_bootstrap_and_rejects_any_tail_increase():
    best = (10, 0)
    strict, adverse, joint = {}, [], []
    for slip in (0, 5):
        for stop in (20, 30):
            for pt in [best] + m.neighbors(best):
                strict[pt, slip, stop] = dict(lift_pp=1, dd_delta_pp=.2, calmar_delta=0)
            adverse.append(dict(timeout=10, off=0, slip=slip, stop=stop, touch=False,
                                paired=dict(net_bp=1, matched_net_bp=1)))
        for name in ("Q4_NEW34", "PIT_TOP30"):
            for mode in (m.TAKER, m.FB):
                boot = dict(p95_dd=20, p99_dd=25, any_leg_trip_pct=2, med_calmar=1 + (mode == m.FB))
                joint.append(dict(universe=name, mode=mode, slip=slip, bootstrap=boot,
                                  calmar=1 + (mode == m.TAKER)))
    checks = [dict(cutoff=cut, checks=[dict(max_abs_eq_diff=0., signals_equal=True,
                                           fills_equal=True)] * 6) for cut in m.CUTS]
    args = best, strict, adverse, joint, checks, dict(windows=2221, exact=2219)
    assert m.assess(*args)[1] == "Go"
    strict[best, 0, 20]["lift_pp"] = 0
    assert m.assess(*args)[1] == "Conditional-Go"
    joint[-1]["bootstrap"]["p99_dd"] += .0001
    assert m.assess(*args)[1] == "No-Go"

