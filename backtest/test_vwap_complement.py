"""离线指标、动态股票池及 VWAP 互补账户回放。"""
import hashlib
import math
import random
import subprocess
from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import fmean, pstdev
from types import SimpleNamespace as NS

import numpy as np
import pytest

if __package__:
    from . import run_vwap_complement_cert as cert
    from . import vwap_complement_engine as e
    from . import vwap_complement_indicators as v
else:
    import run_vwap_complement_cert as cert
    import vwap_complement_engine as e
    import vwap_complement_indicators as v


def bar(c=10., volume=1., *, lo=None, hi=None, year=2024, month=1):
    return dict(high=c if hi is None else hi, low=c if lo is None else lo,
                close=c, volume=volume, year=year, month=month)


def us(bars):
    return v.Indicators("US", "TEST", bars)


def sample(n):
    rng = random.Random(20261228)
    bars = []
    for i in range(n):
        c = rng.uniform(20, 80)
        bars.append(bar(c, 0 if i % 11 == 0 else rng.uniform(.01, 100),
                        lo=c-rng.random(), hi=c+rng.random(), month=1 + i // 25 % 12))
    return bars


@pytest.mark.parametrize("period", ["MONTH", "QUARTER", "SWING"])
def test_welford_vs_two_pass_every_bar(period):
    series = us(sample(350))
    for i, a in enumerate(series.anchors(period)):
        if a.anchor_id < 0:
            assert math.isnan(a.vwap) and math.isnan(a.sigma)
            continue
        valid = [b for b in series.bars[a.start_idx:i+1] if b.volume > 0]
        assert a.vol_bars == len(valid)
        if not valid:
            assert math.isnan(a.vwap) and math.isnan(a.sigma)
            continue
        total = math.fsum(b.volume for b in valid)
        mean = math.fsum((b.high + b.low + b.close) / 3 * b.volume for b in valid) / total
        var = math.fsum(b.volume * (b.tp - mean)**2 for b in valid) / total
        assert a.volume == pytest.approx(total, rel=1e-14)
        assert a.vwap == pytest.approx(mean, rel=1e-14)
        assert a.sigma == pytest.approx(math.sqrt(var), abs=1e-12)


def test_calendar_zero_nonfinite_and_stable_large_prices():
    bars = [bar(1, 0), bar(2, -1), bar(1e9, 2), bar(8, math.nan), bar(4, math.inf),
            bar(5, 0), bar(1e9+2, 2), bar(8, month=2), bar(9, month=4),
            bar(10, year=2025, month=4)]
    s = us(bars)
    m, q = s.anchors("MONTH"), s.anchors("QUARTER")
    assert [x.anchor_id for x in m] == [0]*7 + [1, 2, 3]
    assert [x.anchor_id for x in q] == [0]*8 + [1, 2]
    assert all(math.isnan(x.vwap) and math.isnan(x.sigma) and x.vol_bars == 0 for x in m[:2])
    assert m[2:6] == (m[2],)*4
    assert (m[6].vwap, m[6].sigma, m[6].vol_bars) == (1e9+1, 1., 2)
    assert (m[7].vwap, m[7].sigma, m[7].vol_bars) == (8., 0., 1)


def test_crypto_iso_week_and_month_use_utc_open():
    times = ["2020-12-31T20", "2021-01-01T00", "2021-01-03T20", "2021-01-04T00",
             "2021-02-01T00"]
    bars = [NS(open_ms=int(datetime.fromisoformat(t).replace(tzinfo=timezone.utc).timestamp()*1000),
               high=10, low=8, close=9, volume=1) for t in times]
    s = v.Indicators("CR", "BTCUSDT", bars)
    assert [a.anchor_id for a in s.anchors("MONTH")] == [0, 1, 1, 1, 2]
    assert [a.anchor_id for a in s.anchors("WEEK")] == [0, 0, 0, 1, 2]
    with pytest.raises(ValueError):
        s.anchors("QUARTER")
    with pytest.raises(ValueError):
        us([]).anchors("WEEK")


def test_swing_recent_ties_outside_first_confirmation_and_flip():
    bars = [bar(5, hi=h, lo=l) for h, l in
            [(8, 2), (8, 2), (9, 1), (8, 1), (10, 2), (10, 2), (11, 0),
             (11, 1), (9, 2), (9, -1), (8, -1)]]
    a = us(bars).anchors("SWING", 4)
    assert [x.anchor_id for x in a] == [-1]*3 + [0, 1, 1, 1, 1, 1, 2, 2]
    assert a[3][:4] == (0, 2, 3, -1)
    assert a[4][:4] == (1, 3, 4, 1)
    assert a[6][:4] == a[4][:4] and a[6].vol_bars == 4
    assert a[9][:4] == (2, 7, 9, -1)
    assert a[9].vol_bars == 3
    assert a[9].vwap == pytest.approx(sum((b["high"]+b["low"]+5)/3 for b in bars[7:10])/3)
    for i in range(len(bars)+1):
        assert us(bars[:i]).anchors("SWING", 4) == a[:i]
    assert all(x.anchor_id == -1 for x in us([bar()]*6).anchors("SWING", 3))


def test_swing_outside_then_inside_stays_inactive_until_one_sided_break():
    bars = [bar(5, hi=h, lo=l) for h, l in [(7, 3), (8, 2), (9, 1), (8, 2), (9, 2)]]
    snapshots = us(bars).anchors("SWING", 3)
    assert all(a.anchor_id == -1 and math.isnan(a.vwap) and math.isnan(a.sigma)
               for a in snapshots[:4])
    assert snapshots[4][:5] == (0, 2, 4, 1, 3)


@pytest.mark.parametrize("side", [1, -1])
def test_band_cross_requires_same_ready_anchor_and_strict_outside(side):
    a = v.Anchor(0, 1, 5, 1, 5, 15., 100., 2.)
    before, now = 100 - side*5, 100 - side*4

    def cross(prev=a, cur=a, c0=before, c1=now, atr0=1., atr1=1.):
        return v.band_cross(prev, cur, c0, c1, atr0, atr1, min_warmup=5)

    assert cross() == side
    assert cross(cur=a._replace(anchor_id=1)) == 0
    assert cross(c0=now) == cross(c1=100) == 0
    assert cross(prev=a._replace(vol_bars=4)) == cross(cur=a._replace(vol_bars=4)) == 0
    assert cross(atr0=8.) == cross(atr1=math.nan) == cross(atr1=0.) == 0


@pytest.mark.parametrize("price, expected", [(0, .5), (1, 1.5), (2, 2.5), (4, 3.5)])
def test_poc_flat_internal_edges_right_endpoint_and_invalid_volume(price, expected):
    bars = [bar(2, 4, lo=0, hi=4), bar(price, 7), bar(10, 0, lo=-100, hi=100),
            bar(20, math.inf), bar(200, math.nan), bar(-1, -10)]
    values = us(bars).poc(6, 4)
    assert all(math.isnan(x) for x in values[:-1])
    assert values[-1] == expected


def test_poc_overlap_exact_ties_and_empty_ranges():
    assert us([bar(1, lo=0, hi=4), bar(3, lo=2, hi=4)]).poc(2, 4)[-1] == 2.5
    assert us([bar(4, lo=0, hi=4)]).poc(1, 4)[0] == 2.5
    assert us([bar(2, lo=0, hi=4)]).poc(1, 4)[0] == 1.5
    assert us([bar(0, 1+1e-14), bar(4)]).poc(2, 4)[-1] == .5
    for bars in ([bar()]*4, [bar(2, 0, lo=1, hi=3)]*4):
        assert all(math.isnan(x) for x in us(bars).poc(2, 4))


def brute_poc(window, bins):
    valid = [b for b in window if b.volume > 0]
    left, right = min(b.low for b in valid), max(b.high for b in valid)
    width = (right - left) / bins
    vol = [0.] * bins
    for b in valid:
        for m in range(bins):
            overlap = min(b.high, left + (m+1)*width) - max(b.low, left + m*width)
            vol[m] += b.volume * (max(0., overlap) / (b.high - b.low))
    centers = [left + (i+.5)*width for i in range(bins)]
    best = min(range(bins), key=lambda m: (-vol[m], abs(centers[m]-window[-1].tp), m))
    return centers[best]


def test_poc_default_vs_scalar_across_batches_cache_isolation_and_truncation():
    bars = sample(600)
    s = us(bars)
    full = s.poc()
    assert full is s.poc(40, 24) and full is not s.poc(40, 16)
    assert s.anchors("SWING") is s.anchors("SWING", 20)
    for i in [39, 40, 100, 550, 551, 552, 599]:
        assert full[i] == brute_poc(s.bars[i-39:i+1], 24)
    cut = us(bars[:555])
    assert cut.poc()[39:] == full[39:555]
    assert cut.anchors("MONTH") == s.anchors("MONTH")[:555]
    bars[45]["volume"] = 1e8
    assert us(bars).anchors("MONTH")[45] != s.anchors("MONTH")[45]
    assert us(bars).poc()[45] != full[45]


def test_liquidity_floor_population_zscore_and_invalid_windows():
    bars = sample(101)
    for i, value in enumerate([0, -1, math.nan, math.inf, 1e-15], 96):
        bars[i]["volume"] = value
    lv = us(bars).liquidity
    volumes = [b["volume"] if math.isfinite(b["volume"]) and b["volume"] >= 1e-12
               else 1e-12 for b in bars]
    assert lv.vol_floored_count == volumes.count(1e-12)
    assert all(math.isnan(x) for x in lv.z_vol[:88] + lv.z_ret[:60])
    assert all(map(math.isfinite, lv.z_vol[88:] + lv.z_ret[60:]))
    for i in (88, 96, 100):
        vs = [math.log(volumes[j])-math.log(fmean(volumes[j-29:j+1])) for j in range(i-59, i+1)]
        ret = [math.log(bars[j]["close"]/bars[j-1]["close"]) for j in range(i-59, i+1)]
        for values, actual in [(vs, lv.z_vol[i]), (ret, lv.z_ret[i])]:
            assert actual == pytest.approx((values[-1] - fmean(values)) / pstdev(values), abs=1e-12)
    flat = us([bar()]*100).liquidity
    assert math.isnan(flat.z_ret[-1]) and math.isnan(flat.z_vol[-1])
    assert flat.feature(99, 1)[0] == "WARMUP_NA"
    exact = v.LiquidityVoid((-.5, -.49), (1.5, 2.), 0)
    assert exact.feature(0, 1) == ("LV_SAME", 1.5)
    assert exact.feature(0, -1) == ("LV_OPPOSITE", -1.5)
    assert exact.feature(1, 1) == ("LV_NONE", 0.)


def test_wilder_seed_recurrence_and_limits():
    rsi = v.wilder_rsi([10., 12., 11.] + [11.]*12 + [10.])
    assert all(math.isnan(x) for x in rsi[:14])
    assert rsi[14] == pytest.approx(100*2/3)
    assert rsi[15] == pytest.approx(100*26/(26+13+14))
    assert v.wilder_rsi(range(15))[-1] == 100.
    assert v.wilder_rsi(range(15, 0, -1))[-1] == 0.
    assert v.wilder_rsi([7]*15)[-1] == 50.


def test_smart_money_volume_comparison_floor_and_zero_prices():
    bars = [bar(10, 1), bar(20, 2), bar(10, 0), bar(5, math.nan), bar(20, -1),
            bar(0, 1), bar(10, 0), bar(1e-15, 2)]
    m = us(bars).money
    assert m.pvi == (1000., 2000., 2000., 2000., 2000., 2000., 2000., 1e-6)
    assert m.nvi == (1000., 1000.) + (500.,)*6
    assert m.feature(7, 1)[0] == "WARMUP_NA"
    constant = us([bar(10, 0)]*15).money
    assert constant.feature(14, 1) == ("SM_NEUTRAL", 0., 0.)


@pytest.mark.parametrize("side", [1, -1])
def test_bounded_money_both_extremes_and_direction(side):
    m = us([bar(100 - side*(i % 2), 1 + i % 2) for i in range(40)]).money
    assert m.srsi[14] == (100 if side == 1 else 0)
    assert m.drsi[14] == (0 if side == 1 else 100)
    assert m.sm_diff[14:] == (float(side),)*26
    assert m.sm_ratio[-1] == (11. if side == 1 else 10/110)
    assert m.feature(39, side) == ("SM_ALIGNED", 1., pytest.approx(math.log(11)))
    assert m.feature(39, -side)[0] == "SM_ADVERSE"


def test_nr7_strict_tie_zero_exclusion_three_and_no_lookahead():
    bars = [bar(1, lo=1, hi=1+r) for r in [7, 6, 5, 4, 3, 2, 1, 1, 2, 2, 0, .5, .4]]
    n = us(bars).narrow
    assert n.nr7 == (None,)*6 + (True,) + (False,)*6
    assert n.nr7_in_3 == (None,)*8 + (True,) + (False,)*4
    assert (n.zero_range_count, n.tie_count) == (1, 1)
    for i in range(len(bars)+1):
        cut = us(bars[:i]).narrow
        assert cut.nr7 == n.nr7[:i] and cut.nr7_in_3 == n.nr7_in_3[:i]


def test_all_three_features_exact_prefix():
    bars = sample(170)
    full = us(bars)
    for end in (1, 14, 60, 88, 89, 129):
        cut = us(bars[:end])
        assert cut.narrow.nr7 == full.narrow.nr7[:end]
        assert cut.narrow.nr7_in_3 == full.narrow.nr7_in_3[:end]
        for actual, expected in [(cut.money, full.money), (cut.liquidity, full.liquidity)]:
            for short, long in zip(actual, expected):
                if isinstance(short, tuple):
                    assert short == pytest.approx(long[:end], abs=0., rel=0., nan_ok=True)


def price(grid):
    return 1.0108 ** (grid + .2)


def test_point_figure_first_direction_double_top_bottom_and_missing():
    state = v.PointFigure()
    for g in [400.1, 401.1, 398.9]:
        assert state.update(g) is None and state.col is None
    state.update(402.1)
    assert (state.col, state.col_ext) == (1, 402)
    state.update(399.1)
    assert state.col == 1
    state.update(399.)
    assert (state.col, state.prev_x_top, state.col_ext) == (-1, 402, 399)
    assert state.update(402.) is None
    assert state.update(403.) is True
    assert state.update(399.) is True
    assert state.update(398.) is False
    closes = [0, price(400), price(405), price(400), price(406),
              math.nan, price(406), price(399)]
    assert v.stock_bullish(closes) == (None, None, None, None, True, None, True, False)


def test_bpi_freeze_panic_duration_top_div_priority_and_warmup():
    # 先从 80 跌入 O 柱，最低 24，反转后缺一天不推进年龄。
    counts = [(8, 10)]*17 + [(3, 10), (6, 25), (3, 10), (9, 9)] + [(4, 10)]*8
    days = v.bpi_days(range(len(counts)), list(range(len(counts))), counts)
    assert days[17].group == "BPI_LOW_30" and days[18].last_o_min_raw == 24.
    assert days[19].group == "BPI_PANIC_TURN" and days[19].turn_age == 0
    assert math.isnan(days[20].raw_bpi) and days[20].group == "WARMUP_NA"
    assert days[20][3:6] == days[19][3:6]
    assert days[25].turn_age == 5 and days[25].group == "BPI_PANIC_TURN"
    assert days[26].turn_age == 6 and days[26].group == "BPI_TOP_DIV"
    falling = v.bpi_days(range(29), list(reversed(range(29))), counts)
    assert falling[26].group == "BPI_MID"
    counts = [(8, 10)]*19 + [(7, 10)]*20
    days = v.bpi_days(range(39), list(range(39)), counts)
    assert days[19].group == "BPI_TOP_DIV" and days[19].bpi_col == -1
    assert days[-1].group == "BPI_TOP_DIV"
    flat = v.bpi_days(range(20), [10]*20, [(7, 10)]*20)
    assert flat[-1].group == "BPI_HIGH_70"


def test_bpi_top_div_includes_current_day_and_expires_after_twenty():
    # 第 19 日恰好比窗口高点低 6 个百分点，第 20 日高点移出。
    counts = [(7, 10)] + [(16, 25)]*20
    days = v.bpi_days(range(21), list(range(21)), counts)
    assert days[18].group == "BPI_MID"
    assert days[19].group == "BPI_TOP_DIV"
    assert days[20].group == "BPI_MID"


def symbol(name, dates, closes, volumes, cat="stock"):
    return NS(symbol=name, cat=cat, tags=set(), close=closes, vol=volumes,
              bars=[dict(date=ds, year=int(ds[:4])) for ds in dates],
              by_date={ds: i for i, ds in enumerate(dates)})


def universe(end=414):
    # 每个年度的首根 QQQ 柱分别落在 0、201、402。成分股在首次入池前已完成双顶。
    dates = [(date(year, 1, 2) + timedelta(days=i)).isoformat()
             for year in (2022, 2023, 2024) for i in range(201)][:end]
    data = {}
    names = v.d.ref.Q4_NEW34_SYMS[:10] + [f"S{i}" for i in range(21)]
    for j, name in enumerate(names):
        grid = [400, 405, 400, 406] + [406]*(end-4)
        volumes = [100.] * end
        if j == 29:
            volumes = [20. if i < 201 else 1. for i in range(end)]
        elif j == 30:
            grid[250:] = [399]*(end-250)
            volumes = [1. if i < 201 else 20. for i in range(end)]
        ds = list(dates)
        if j == 0 and end > 404:
            for seq in (grid, volumes, ds):
                seq.pop(404)
        data[name] = symbol(name, ds, list(map(price, grid)), volumes)
    for name, cat in [("QQQUSDT", "etf_pos"), ("SOXLUSDT", "etf_pos"), ("TQQQUSDT", "etf_inv")]:
        data[name] = symbol(name, dates, [price(g) for g in [400, 405, 400, 406]+[406]*(end-4)],
                            [1e6]*end, cat)
    return data


def test_pit_rebalance_out_of_pool_history_and_q4_exclusions(monkeypatch):
    calls = []
    original = v.d.pit_top30

    def observed(symbols, ds):
        calls.append(ds)
        return original(symbols, ds)

    monkeypatch.setattr(v.d, "pit_top30", observed)
    data = universe()
    breadth = v.Breadth(data)
    pit, q4 = breadth.history(), breadth.history("Q4_NEW34")
    assert breadth.history() is pit
    assert calls == ["2022-01-02", "2023-01-02", "2024-01-02"]
    assert pit[200].valid_count == 0 and math.isnan(pit[200].raw_bpi)
    assert pit[201].valid_count == 30 and pit[201].raw_bpi == pit[401].raw_bpi == 100.
    assert pit[402].valid_count == 30 and pit[402].raw_bpi == 2900/30
    assert pit[404].valid_count == 29 and pit[405].valid_count == 30
    assert q4[403].valid_count == q4[405].valid_count == 10
    assert q4[404].valid_count == 9 and math.isnan(q4[404].raw_bpi)
    assert breadth.at_entry(q4[405].date, "Q4_NEW34") == (q4[404], q4[403])
    assert breadth.at_entry(pit[0].date) == (None, None)
    assert breadth.at_entry(pit[1].date) == (pit[0], None)


@pytest.mark.parametrize("pool", ["PIT_TOP30_27Y", "Q4_NEW34"])
def test_bpi_independent_physical_prefix_both_lags(pool):
    full = v.Breadth(universe())
    for end in [401, 403, 405, 407]:
        cut = v.Breadth(universe(end))
        days = cut.history(pool)
        assert days is not full.history(pool)
        assert days == full.history(pool)[:end]
        assert cut.at_entry(days[-1].date, pool) == full.at_entry(days[-1].date, pool)
        assert cut.at_entry(days[-1].date, pool) == (days[-2], days[-3])


def test_crypto_breadth_not_applicable():
    skipped = v.Breadth(None, market="CR")
    assert skipped.skipped_reason == "us_only_breadth"
    assert skipped.history() == () and skipped.at_entry(None) == (None, None)


# 阶段 2A：独立原始数据与洁净室参考账户。
US = e.VWAP_CENTERS["VWAP_US_CAL_BAND"]
CR = e.VWAP_CENTERS["VWAP_CR_CAL_BAND"]
H4 = e.d.H4


@pytest.fixture(scope="module")
def study():
    return e.prev.Study()


@pytest.fixture(scope="module")
def crypto_reference():
    raw = e.ref.load_crypto_bundle()
    return {pool: e.cr.run_clean_crypto(
        raw["coins_" + key], raw["btc_atrp_" + key],
        {} if oos else raw["funding_main"],
        e.d.ms("2018-01-01" if oos else "2021-01-01"),
        e.d.ms("2021-01-01" if oos else "2027-01-01"), e.d.crypto_cfg(oos))
        for key, pool, oos in (("main", e.CORE, False), ("oos", e.OOS, True))}


@pytest.mark.parametrize("baseline", [e.BASE_A1, e.BASE], ids=lambda x: x.code)
@pytest.mark.parametrize("pool", [*e.ref.US_POOLS, e.CORE, e.OOS])
def test_vwap_exact_daily_baselines(study, crypto_reference, baseline, pool):
    if pool in e.ref.US_POOLS:
        expected = study.reference_us(pool, baseline)
        actual = e.us_run_vwap(study.data, pool, baseline=baseline)
    else:
        expected = crypto_reference[pool]
        actual = e.crypto_run_vwap(study.bundle, baseline=baseline, oos=pool == e.OOS)
    e.prev.check_exact(actual, expected)
    assert actual["_dates"] == expected["_dates"]
    assert max(abs(a-b) for a, b in zip(actual["_eq"], expected["_eq"], strict=True)) == 0.
    assert actual["code"] == baseline.code and not actual["interventions"]


@pytest.mark.parametrize("pool", [e.Q4, e.CORE])
def test_unaffected_replay_identity_and_injected_error(study, pool):
    raw = study.data if pool == e.Q4 else study.bundle
    base = e.us_run_vwap(raw) if pool == e.Q4 else e.crypto_run_vwap(raw)
    trial = e.rerun_unaffected(base, raw, pool)
    assert e.check_unaffected(base, trial) == 0.
    assert base is not trial and base["_eq"] is not trial["_eq"]
    with pytest.raises(ValueError, match="账户复用"):
        e.check_unaffected(base, base)
    for key in ("_eq", "_journal", "_trade_log", "_active"):
        with pytest.raises(ValueError, match=key):
            e.check_unaffected(base, {**trial, key: base[key]})
    trial["_eq"][20] += 1e-9
    with pytest.raises(ValueError, match="净值偏差"):
        e.check_unaffected(base, trial)


@pytest.mark.parametrize("code", sorted(e.VWAP_CENTERS))
def test_real_center_execution(study, code):
    p = e.VWAP_CENTERS[code]
    us_market = p.market == "US"
    assert len(e.VWAP_CENTERS) == 8 and p.code == code
    assert (p.k, p.sl_atr, p.poc_len, p.poc_bins) == (2., 1.5, 40, 24)
    assert (p.max_hold_bars, p.min_warmup_bars, p.cap_comp, p.r_comp) == (
        (15, 5, 2, .005) if us_market else (24, 10, 1, .0075))
    if p.anchor == "SWING":
        assert p.swing_len == (20 if us_market else 30)
    else:
        assert p.period == ("QUARTER" if us_market else "MONTH")
    if us_market:
        leg = e.us_run_vwap(study.data, e.Q4, p, trace=True)
    else:
        leg = e.crypto_run_vwap(study.bundle, p, trace=True)
    log = leg["_journal"]
    comp = [o for o in log.orders if o["source"] != e.NATIVE]
    assert comp and all(o["branch"] == code and o["max_hold_bars"] == p.max_hold_bars for o in comp)
    for o in comp:
        assert (o["source"], o["eng"]) == ((e.US_COMP, "A") if us_market else (e.CR_COMP, "VWAP"))
        assert o["actual_risk_pct"] <= (.0175 if us_market else .0143) * o["throttle"]
        if us_market:
            assert o["d"] == 1 and o["sym"] != "QQQUSDT"
            assert study.data[o["sym"]].cat not in ("etf_pos", "etf_inv")
    if us_market:
        assert all(cash >= 0 and min(native, comp_mv, core) >= 0
                   for _, cash, native, comp_mv, core in log.open_audit)
    else:
        assert all(amount <= .714*eq and used <= 3*eq and n <= 3 and k <= 1
                   for _, eq, amount, used, n, k in log.open_audit)
        assert leg["_times"][-1] == e.d.ms("2026-12-03")


def anchor(target=104., sigma=2., bars=10):
    return v.Anchor(0, 0, 0, 0, bars, 100., target, sigma)


def test_signal_warmup_dispersion_stock_pool_space_and_poc():
    asset = NS(symbol="X", cat="stock", bars=[dict(date="D")]*201, close=[100.]*201,
               atr14=[2.5]*201)
    frame = e.Frame([anchor(104., 1.)]*200 + [anchor()], None)

    def signal(p=US, i=200, prior=1):
        return e.comp_signal(asset, i, frame, p, prior=prior)

    assert signal().sl == 96.25 and signal().tp_price == 104.
    assert signal(i=199) is signal(prior=2) is signal(replace(US, scope="BEAR_ONLY")) is None
    asset.symbol = "QQQUSDT"
    assert signal() is None
    asset.symbol = "X"
    for asset.cat in ("etf_inv", "etf_pos"):
        assert signal() is None
    asset.cat = "stock"
    asset.atr14[200] = 2.499
    assert signal() is None
    asset.atr14[200] = 2.5
    for a in (anchor(bars=4), anchor(sigma=.625), anchor(101.249)):
        frame.anchors[-1] = a
        assert signal() is None
    frame.anchors[-1] = anchor(101.25, bars=5)
    assert signal().d == 1
    frame = e.Frame([anchor(bars=0)]*200 + [anchor(101.25, bars=5)], [100.]*200 + [99.])
    poc = replace(US, mode="POC")
    assert signal(poc).d == 1
    frame.poc[-2] = math.nan
    assert signal(poc) is None
    frame.poc[-2:] = [100., 101.]
    frame.anchors[-1] = anchor(96.)
    assert signal(poc) is None  # 美股不能做空


@pytest.mark.parametrize("side", [1, -1])
def test_entry_distance_and_tp_thresholds(side):
    o = e.Order("X", 0, side, 2., 100.-side*3., (0,), 0., tp_price=100.+side*2.)
    assert e.entry_rejection(o, 100.+side*1.5) is None
    assert e.entry_rejection(o, 100.+side*1.501) == "gap_past_vwap_tp"
    assert e.entry_rejection(o, o.sl) == "gap_through"
    assert e.entry_rejection(o, o.sl+side*.999) == "sd_too_tight"
    assert e.entry_rejection(o, o.sl+side) is None
    far = replace(o, tp_price=100.+side*20.)
    assert e.entry_rejection(far, o.sl+side*10) is None
    assert e.entry_rejection(far, o.sl+side*10.001) == "sd_too_wide"


def fake_us(monkeypatch, *, params=US, n=5, names=("X",), regimes=None, share=.5,
            opens=None, lows=None, highs=None, missing=(), pit=False, native=None):
    dates = ["2024-12-30", "2024-12-31"] + [f"2025-01-{i:02d}" for i in range(2, n)]
    reg = dict(zip(dates, regimes or [1]*n, strict=True))
    q = NS(by_date={ds: i for i, ds in enumerate(dates)},
           bars=[dict(year=int(ds[:4]), open=100., close=100.) for ds in dates])
    assets = []
    for sym in names:
        u = NS(symbol=sym, cat="stock", by_date={}, bars=[None]*200,
               high=[101.]*(200+n), low=[99.]*(200+n), close=[100.]*(200+n), atr14=[4.]*(200+n))
        for i, ds in enumerate(dates):
            if i in missing:
                continue
            u.by_date[ds] = len(u.bars)
            u.bars.append(dict(date=ds, open=(opens or {}).get(i, 100.), close=100.,
                               high=(highs or {}).get(i, 101.), low=(lows or {}).get(i, 99.)))
        assets.append(u)
    pool = e.PIT if pit else e.Q4
    monkeypatch.setattr(e.ref, "make_us_pools", lambda data: {pool: assets})
    shares = dict(zip(dates, share, strict=True)) if isinstance(share, list) else dict.fromkeys(dates, share)
    monkeypatch.setattr(e.cr, "build_clean_us_macro", lambda *args: (reg, shares))
    monkeypatch.setattr(e.cr, "build_clean_spy_r63", lambda *args: {})
    monkeypatch.setattr(e.d, "us_signal", native or (lambda *args: None))
    # 相邻两柱形成一次带内回归，开盘后目标即使变化也不能回写仓位。
    frame = e.Frame([anchor(104., 1.5)]*201 + [anchor(104., 2.)] + [anchor(110., 2.)]*n, None)
    monkeypatch.setattr(e, "prepare", lambda *args: frame)
    data = {"QQQUSDT": q, "VIX": None, "SPYUSDT": None}
    return e.us_run_vwap(data, pool, params, start=dates[0], trace=True)["_journal"]


def test_us_core_cash_priority_slots_and_native(monkeypatch):
    fully_invested = fake_us(monkeypatch, share=1.)
    assert not fully_invested.orders and not fully_invested.last_comp
    assert fully_invested.rejected[0][2] == "below_min_notional"
    assert all(q > 0 for _, q, *_ in fully_invested.core_orders)
    log = fake_us(monkeypatch, names=("Z", "X", "Y"), share=.94)
    assert [o["sym"] for o in log.orders] == ["X"]
    assert log.orders[0]["amount"] < 600.
    assert log.rejected[0][2] == "below_min_notional"
    # 首日满仓后按 94% 正常减仓，互补撮合不得再卖核心。
    assert [ds for ds, q, *_ in log.core_orders if q < 0] == ["2024-12-31"]
    assert all(cash >= 0. for _, cash, *_ in log.open_audit)
    assert log.last_comp == {"X": 2}
    log = fake_us(monkeypatch, names=("Z", "X", "Y"))
    assert [o["sym"] for o in log.orders] == ["X", "Y"]
    assert log.rejected[0][2] == "slots"

    def native(u, i, ds, *args):
        if u.symbol == "Z" and i == 201:
            return e.d.Signal("Z", ds, 1, 4., 94., (0,), .2)

    log = fake_us(monkeypatch, names=("X", "Z"), native=native, params=replace(US, cap_comp=1))
    assert [o["source"] for o in log.orders] == [e.NATIVE, e.US_COMP]
    assert log.last_native == {"Z": 1} and log.last_comp == {"X": 2}
    assert all(o["eng"] == "A" for o in log.orders)


def test_us_core_liquidation_between_native_and_comp(monkeypatch):
    fills = []
    original = e.enter

    def observed(active, log, o, *args):
        fills.append((o.source, [ds for ds, q, *_ in log.core_orders if q < 0]))
        return original(active, log, o, *args)

    def native(u, i, ds, *args):
        if u.symbol == "Z" and i == 201:
            return e.d.Signal("Z", ds, 1, 4., 94., (0,), .2)

    monkeypatch.setattr(e, "enter", observed)
    fake_us(monkeypatch, names=("Z", "X"), native=native, share=[.5, 0., 0., 0., 0.])
    assert fills == [(src, ["2024-12-31", "2025-01-02"]) for src in (e.NATIVE, e.US_COMP)]
    fills.clear()
    fake_us(monkeypatch, names=("Z", "X"), native=native, share=[.7, .5, .5, .5, .5])
    assert fills == [(e.NATIVE, ["2024-12-31"]), (e.US_COMP, ["2024-12-31", "2025-01-02"])]


def test_us_next_open_regime_missing_and_annual_change(monkeypatch):
    calls = []

    def allowed(symbols, ds):
        calls.append(ds)
        return {"X"} if ds.startswith("2024") else set()

    monkeypatch.setattr(e.d, "pit_top30", allowed)
    log = fake_us(monkeypatch, pit=True)
    assert calls == ["2024-12-30", "2025-01-02"]
    assert not log.last_comp and log.rejected[0][2] == "pit_removed"
    log = fake_us(monkeypatch, missing=(2,))
    assert not log.orders and not log.last_comp and log.rejected[0][2] == "missing_next_bar"
    log = fake_us(monkeypatch, regimes=[1, 2, 1, 1, 1])
    assert not log.orders and log.rejected[0][2] == "regime_or_breaker"
    assert not fake_us(monkeypatch, regimes=[2, 1, 1, 1, 1]).signals


def test_us_fixed_exit_priority_and_count_only_available_bars(monkeypatch):
    log = fake_us(monkeypatch, lows={2: 94.}, highs={2: 106.})
    assert log.lives[0]["hold_bars"] == 1 and log.exits[0]["tag"] == "SL_HIT"
    log = fake_us(monkeypatch, opens={3: 105.}, highs={3: 106.}, lows={3: 93.})
    assert log.exits[0]["tag"] == "SL_HIT" and log.exits[0]["tp_price"] == 104.
    log = fake_us(monkeypatch, highs={3: 104.})
    assert log.exits[0]["tag"] == "TP" and log.lives[0]["hold_bars"] == 2
    log = fake_us(monkeypatch, params=replace(US, max_hold_bars=2), missing=(3,))
    assert log.exits[0]["tag"] == "TIME_STOP" and log.exits[0]["time"] == "2025-01-04"


def always_signal(asset, i, frame, params, *, prior=None, scale=1.):
    if params.market == "US":
        if not e.legacy.in_scope(params, prior):
            return None
        t = asset.bars[i]["date"]
        return e.Order(asset.symbol, t, 1, 4., 94., (0,), 0., source=e.US_COMP,
                       blind=prior, confirmed_at=t, tp_price=104.)
    b = asset.b4h[i]
    return e.Order(asset.sym, b.open_ms, 1, 4., 94., (0,), 0., "VWAP", scale,
                   source=e.CR_COMP, confirmed_at=b.close_ms, blind="ADX_LT_25", tp_price=104.)


def test_us_rejection_not_cooled_and_three_days_from_fill(monkeypatch):
    monkeypatch.setattr(e, "comp_signal", always_signal)
    log = fake_us(monkeypatch, n=8, params=replace(US, max_hold_bars=1), opens={2: 103.})
    assert log.rejected[0][2] == "gap_past_vwap_tp"  # 计入买入滑点后不足一倍价格单位
    assert [o["time"] for o in log.orders] == ["2025-01-03", "2025-01-07"]
    assert log.last_comp == {"X": 7} and not log.last_native


def fake_crypto(monkeypatch, *, start="2024-01-01", n=4, names=("X",), params=CR,
                adx=None, missing=(), changes=None, rates=None, oos=False, native=None,
                btc_vol=.04, side=1):
    first = e.d.ms(start)
    coins = {}
    for name in names:
        bars = []
        for i in range(n):
            if i in missing:
                continue
            t = first + i * H4
            dt = datetime.fromtimestamp(t/1000, timezone.utc)
            b = NS(open_ms=t, close_ms=t+H4-1, utc_key=int(dt.strftime("%Y%m%d")),
                   is_wknd=dt.weekday() >= 5, open=100., high=101., low=99., close=100.)
            vars(b).update((changes or {}).get(i, {}))
            bars.append(b)
        coins[name] = NS(sym=name, b4h=bars, idx4h={b.open_ms: i for i, b in enumerate(bars)},
                         day_adx14=adx or [20.]*n, atr14=[4.]*n)
    key = "oos" if oos else "main"
    raw = {"coins_"+key: {40: coins}, "btc_atrp_"+key: {b.utc_key: btc_vol for b in bars},
           "funding_main": {"X": rates} if rates else {}}
    monkeypatch.setattr(e.d, "crypto_signal", native or (lambda *args: None))
    target = 100. + side*4.
    frame = e.Frame([anchor(target, 1.5), anchor(target)] + [anchor(100.+side*12.)]*n, None)
    monkeypatch.setattr(e, "prepare", lambda *args: frame)
    return e.crypto_run_vwap(raw, params, start=start, oos=oos, trace=True)["_journal"]


@pytest.mark.parametrize("adx", [25., math.nan, math.inf])
def test_crypto_cross_utc_adx_signal_and_open(monkeypatch, adx):
    log = fake_crypto(monkeypatch, start="2024-01-01 16:00", adx=[20., 20., adx, 20.])
    assert log.rejected[0][2] == "adx_or_weekend" and not log.last_comp
    log = fake_crypto(monkeypatch, start="2024-01-01 16:00", adx=[20., adx, 20., 20.])
    assert not log.signals


def test_crypto_weekend_missing_and_four_fill_bars(monkeypatch):
    log = fake_crypto(monkeypatch, start="2024-01-05 16:00")
    assert not log.orders and log.rejected[0][2] == "adx_or_weekend"
    assert not fake_crypto(monkeypatch, start="2024-01-06").signals
    log = fake_crypto(monkeypatch, missing=(2,))
    assert log.rejected[0][2] == "missing_next_bar" and not log.last_comp
    monkeypatch.setattr(e, "comp_signal", always_signal)
    log = fake_crypto(monkeypatch, n=8, params=replace(CR, max_hold_bars=1),
                      changes={1: dict(open=103.1, high=104.)})
    assert log.rejected[0][2] == "gap_past_vwap_tp"
    assert [o["entry_i"] for o in log.orders] == [2, 7]
    assert log.last_comp == {"X": 7} and not log.last_native


@pytest.mark.parametrize("eng", ["DC", "V6"])
def test_crypto_native_first_and_caps(monkeypatch, eng):
    def native(cd, i, *args):
        if cd.sym == "Z" and i == 1:
            return e.d.Signal(cd.sym, cd.b4h[i].open_ms, 1, 4., 92., (0,), -1., eng)

    for cap in (1, 2):
        log = fake_crypto(monkeypatch, names=("Y", "X", "Z"), native=native,
                          params=replace(CR, cap_comp=cap))
        assert [o.sym for o in log.signals] == ["Z", "X", "Y"]
        assert [o["sym"] for o in log.orders] == ["Z", "X", "Y"][:cap+1]
        assert log.orders[0]["eng"] == eng and log.orders[0]["source"] == e.NATIVE
        assert len(log.last_comp) == cap and log.last_native == {"Z": 1}
        assert log.open_audit[-1][-2:] == (1+cap, cap)


def test_crypto_short_risk_and_stop_first(monkeypatch):
    log = fake_crypto(monkeypatch, btc_vol=.061, side=-1,
                      changes={2: dict(high=106., low=96.)})
    o, = log.orders
    assert o["d"] == -1 and o["sl"] == 106. and o["tp_price"] == 96.
    assert o["risk"] == pytest.approx(10000*.0075*.7*.85)
    assert log.lives[0]["hold_bars"] == 1 and log.exits[0]["tag"] == "SL_HIT"


@pytest.mark.parametrize("last, tag, at_open", [
    (dict(open=93., low=92.), "SL_GAP", True),
    (dict(open=105., high=106.), "TP", True),
    (dict(open=105., high=106., low=94.), "SL_HIT", False),
    (dict(high=104.), "TP", False),
    (dict(low=94.), "SL_HIT", False),
    ({}, "TIME_STOP", False),
])
def test_crypto_funding_actual_interval_and_exit_clock(monkeypatch, last, tag, at_open):
    entry = e.d.ms("2024-01-01 08:00")
    opening, closing = entry + H4, entry + 2*H4 - 1
    rates = ([entry, entry+7, opening, opening+1, closing, closing+1],
             [.1, .001, -.0002, .0003, .0004, .2])
    log = fake_crypto(monkeypatch, params=replace(CR, max_hold_bars=2),
                      changes={3: last}, rates=rates)
    x, = log.exits
    assert (x["tag"], x["time"], x["start"]) == (tag, opening if at_open else closing, entry)
    assert x["funding"] == pytest.approx(x["notional"] * (.0008 if at_open else .0015))
    assert x["tp_price"] == 104. and log.lives[0]["hold_bars"] == 2
    assert sum(row[-1] for row in log.flows) == pytest.approx(x["net"])


def test_crypto_oos_synthetic_and_real_core_irregular_funding(study, monkeypatch):
    log = fake_crypto(monkeypatch, start="2019-01-01", oos=True, n=5,
                      params=replace(CR, max_hold_bars=3))
    x, = log.exits
    assert x["funding"] == pytest.approx(.0001*x["notional"])
    times, rates = study.bundle["funding_main"]["SOLUSDT"]
    j = next(i for i in range(1, len(times)) if times[i]-times[i-1] < 6*3600000)
    amount = e.d.funding((times, rates), times[j-2], times[j], 1, 10000., None)
    assert amount == 10000.*(rates[j-1]+rates[j])


def test_crypto_real_short_bar_schedule_and_attribution(study):
    cd = study.bundle["coins_oos"][40]["BTCUSDT"]
    i = next(i for i, b in enumerate(cd.b4h[:-1]) if b.open_ms >= e.d.ms("2018-01-01")
             and b.close_ms < b.open_ms+H4-1 and cd.b4h[i+1].open_ms == b.open_ms+H4
             and not b.is_wknd and not cd.b4h[i+1].is_wknd)
    b, nxt = cd.b4h[i:i+2]
    # 保留真实开收盘时刻和价格，仅构造必定触发的 POC、锚点与低 ADX。
    atr = max(abs(nxt.open-b.close)*2, b.close*.02)
    asset = NS(sym=cd.sym, b4h=cd.b4h, idx4h=cd.idx4h, day_adx14=[20.]*(i+2), atr14=[atr]*(i+2))
    frame = e.Frame([anchor(b.close+atr, atr)]*(i+1),
                    [math.nan]*(i-1)+[cd.b4h[i-1].close, b.close-atr])
    p = replace(CR, mode="POC")
    o = e.comp_signal(asset, i, frame, p)
    assert o.time == b.open_ms and o.confirmed_at == b.close_ms
    assert o.confirmed_at + 1 < nxt.open_ms
    cfg = e.d.crypto_cfg(True)
    log = e.Journal(True, cfg)
    log.pending.append(o)
    e.match_crypto(log, {}, {cd.sym: asset}, nxt.open_ms, 10000., 1., e._model(p, e.BASE_A1, "CR"), cfg)
    assert log.orders[0]["time"] == nxt.open_ms
    assert log.orders[0]["signal_time"] == b.close_ms


def test_vwap_params_and_market_isolation():
    pair = e.VwapCombo(us=US, cr=CR)
    assert pair.us == US and pair.cr == CR
    with pytest.raises(ValueError):
        e.VwapCombo(us=CR)
    with pytest.raises(ValueError):
        e.crypto_run_vwap({}, US)
    with pytest.raises(ValueError):
        e.us_run_vwap({}, params=CR)
    for invalid in (dict(r_comp=.02), dict(cap_comp=3), dict(period="WEEK")):
        with pytest.raises(ValueError):
            replace(US, **invalid)


def test_real_core_funding_per_fill_and_oos_weekly(study):
    for oos, period in [(False, "MONTH"), (True, "WEEK")]:
        # 仅对实际仓位复核资金费，独立按原始时间戳进行区间筛选。
        leg = e.crypto_run_vwap(study.bundle, replace(CR, period=period), oos=oos)
        exits = [x for x in leg["_journal"].exits if x["source"] == e.CR_COMP]
        assert exits
        for x in exits:
            if oos:
                rate = (x["time"] // (2*H4) - x["start"] // (2*H4)) * .0001
            else:
                times, values = study.bundle["funding_main"][x["sym"]]
                rate = math.fsum(r for t, r in zip(times, values) if x["start"] < t <= x["time"])
            assert x["funding"] == pytest.approx(x["d"] * x["notional"] * rate, abs=1e-12)


# 阶段 2B：从截断原始数据独立回放全部正式中心。
def test_verify_truncations_all_six_dates(study):
    rows = e.verify_truncations()
    assert set(rows) == {"2012-12-31", "2022-06-30", "2019-12-31 23:59", "2023-06-30 23:59",
                         "2024-06-15 12:00", "2024-12-31 23:59"}
    assert sum(map(len, rows.values())) == 24
    for cut, group in rows.items():
        market = "US" if cut in e.US_CUTS else "CR"
        assert set(group) == {k for k, p in e.VWAP_CENTERS.items() if p.market == market}
        for row in group.values():
            assert row["max_error"] == 0. and row["flows"] > 0 and row["symbols"] > 0
            if market == "US":
                assert row["last"] == cut
                # 单股与广度从上市历史开始预热，账户从 2000 年开始。
                days = study.data["QQQUSDT"].by_date[cut] + 1
                assert row["breadth"] == {e.Q4: days, e.PIT: days}
                assert days > row["bars"]
            else:
                assert row["limit"] == e.d.ms(cut) + (-1 if cut.endswith("12:00") else 59999)
                assert row["last"] + H4 - 1 == row["limit"]
                assert row["skipped_reason"] == "us_only_breadth"
                if cut == e.OOS_CUT:
                    assert not row["funding_last"]
                else:
                    assert len(row["funding_last"]) == 6 and max(row["funding_last"].values()) <= row["limit"]


def test_grid_ablation_dual_counts_and_single_variable():
    main, neighbors, ablations = [], [], []
    for code, center in e.VWAP_CENTERS.items():
        group = list(e.vwap_grid(code))
        nearby = e.vwap_neighbors(center)
        controls = list(e.vwap_ablations(code))
        main.extend(group)
        neighbors.extend(nearby)
        ablations.extend(controls)
        assert len(group) == (24 if center.anchor == "CALENDAR" else 36)
        assert group.count(center) == 1 and set(group) == {center, *nearby}
        assert {p.r_comp for p in group} == {.005, .0075}
        assert {p.sl_atr for p in group} == {1.5, 2.}
        if center.anchor == "SWING":
            assert {p.swing_len for p in group} == ({15, 20, 30} if center.market == "US" else {20, 30, 42})
        if center.mode == "BAND":
            assert {p.k for p in group} == {1.5, 2., 2.5}
        else:
            assert {p.poc_len for p in group} == {30, 40, 60}
        assert all(sum(vars(p)[k] != val for k, val in vars(center).items()) == 1 for p in controls)
    assert len(e.VWAP_CENTERS) == 8 and len(main) == len(set(main)) == 240
    assert len(neighbors) == len(set(neighbors)) == 232
    assert len(ablations) == len(set(ablations)) == 44 and set(main).isdisjoint(ablations)
    assert sum(p.market == "US" for p in ablations) == 24
    duals = e.vwap_calendar_duals()
    assert len(set(duals)) == len(duals) == 4 and set(duals) <= set(neighbors)
    assert all(p.period == ("MONTH" if p.market == "US" else "WEEK") for p in duals)


def test_cache_isolation_and_effective_keys():
    data = [dict(b, date=str(i), open=b["close"]) for i, b in enumerate(sample(100))]
    asset = NS(symbol="X", bars=data)
    cache = e.IndicatorCache()
    p = replace(US, mode="POC")
    a = e.prepare(asset, p, cache)
    b = e.prepare(asset, replace(p, sl_atr=2., r_comp=.0075), cache)
    assert a.poc is b.poc and a.anchors is b.anchors
    c = e.prepare(asset, replace(p, period="MONTH"), cache)
    assert c.anchors is not a.anchors and c.poc is a.poc
    c = e.prepare(asset, replace(p, poc_len=60), cache)
    assert c.anchors is a.anchors and c.poc is not a.poc
    assert e.prepare(NS(symbol="Y", bars=data), p, cache).poc is not a.poc
    assert e.prepare(asset, p, e.IndicatorCache()).poc is not a.poc
    data[44]["volume"] = 1e8
    b = e.prepare(asset, p, cache)
    assert a.poc is not b.poc and a.anchors[44] != b.anchors[44]


def gate_inputs(p):
    def delta():
        return dict(calmar=.021, sharpe=.01, cagr_pct=-.2, maxdd_pct=.2, trips=0)

    points = e.combo_neighbors(p) if isinstance(p, e.VwapCombo) else e.vwap_neighbors(p)
    return dict(joints={k: delta() for k in e.gates.JOINT},
                legs={k: delta() for k in e.legacy.WINDOWS},
                unchanged=dict.fromkeys(e.legacy.WINDOWS, 0.),
                blind={e.Q4: 1., e.PIT: 1., e.CORE: 1., "correlation": .349},
                friction={k: delta() for k in e.d.US_STRESS + e.d.CR_STRESS},
                winners=dict.fromkeys(e.legacy.WINDOWS, .05),
                counts={"a": {e.Q4: 20, e.PIT: 20}, "b": {e.CORE: 20}},
                neighbors=[(x, dict.fromkeys(e.gates.SHORT, .001)) for x in points],
                paths={k: dict(runs=5000, days=2159, sampling=e.gates.SAMPLING.copy(),
                               invalid_zero_mdd_count=0, delta_p50_calmar=.001, delta_p99_mdd=0.,
                               delta_trip=0., p_calmar_win=.65, p_tie=.35) for k in e.gates.SHORT})


US_SW = e.VWAP_CENTERS["VWAP_US_SWING_POC"]
CR_SW = e.VWAP_CENTERS["VWAP_CR_SWING_BAND"]


@pytest.mark.parametrize("p,n,threshold", [(US, 23, 16), (CR_SW, 35, 24),
    (e.VwapCombo(US, CR), 46, 31), (e.VwapCombo(US, CR_SW), 58, 39),
    (e.VwapCombo(US_SW, CR), 58, 39), (e.VwapCombo(US_SW, CR_SW), 70, 47)])
def test_vwap_vote_boundary(p, n, threshold):
    proof = gate_inputs(p)
    pairs = proof["neighbors"]
    assert len(pairs) == len(dict(pairs)) == n
    if isinstance(p, e.VwapCombo):
        assert all((x.us == p.us) != (x.cr == p.cr) for x, _ in pairs)
    for _, row in pairs[threshold:]:
        row["PIT_59"] = 0.
    result = e.judge_vwap(p, **proof)
    assert result["passed"] and result["votes"] == result["needed"] == threshold
    pairs[threshold-1][1]["Q4_59"] = 0.
    assert not e.judge_vwap(p, **proof)["gates"]["5"]


def test_vwap_bad_evidence_and_unaffected():
    proof = gate_inputs(US)
    with pytest.raises(ValueError, match="BASE_A1"):
        e.judge_vwap(US, **proof, baseline=e.BASE)
    pairs = proof["neighbors"]
    for bad in (pairs[:-1], pairs+[pairs[0]], pairs[:-1]+[pairs[0]],
                pairs[:-1]+[(next(e.vwap_ablations(US.code)), pairs[0][1])]):
        with pytest.raises(ValueError, match="邻点"):
            e.judge_vwap(US, **{**proof, "neighbors": bad})
    proof["unchanged"][e.CORE] = 1e-9
    assert not e.judge_vwap(US, **proof)["gates"]["2"]


def test_combo_requires_both_markets_and_all_gate_inputs():
    p = e.VwapCombo(US, CR)
    for key in e.d.US_STRESS + e.d.CR_STRESS:
        proof = gate_inputs(p)
        del proof["friction"][key]
        assert not e.judge_vwap(p, **proof)["gates"]["3"]
    for gate, group, key, field, bad in [
            ("1", "joints", "PIT_59", "calmar", .02),
            ("2", "legs", e.OOS, "calmar", None),
            ("3", "friction", "SL40", "trips", 1),
            ("5", "counts", "a", e.PIT, 19),
            ("5", "counts", "b", e.CORE, 19),
            ("6", "paths", "Q4_59", "p_calmar_win", .64999999),
            ("6", "paths", "PIT_59", "invalid_zero_mdd_count", 1)]:
        proof = gate_inputs(p)
        proof[group][key][field] = bad
        assert not e.judge_vwap(p, **proof)["gates"][gate]
    for key in (e.PIT, e.Q4, e.CORE, "correlation"):
        proof = gate_inputs(p)
        proof["blind"][key] = .35 if key == "correlation" else 0.
        assert not e.judge_vwap(p, **proof)["gates"]["2"]
    proof = gate_inputs(p)
    proof["winners"][e.OOS] = .050000001
    assert not e.judge_vwap(p, **proof)["gates"]["4"]


def test_combo_selection_lexical_and_numeric_ties():
    skipped = {"skipped_reason": "fewer_than_2_markets_passed"}
    results = {p.code: e.judge_vwap(p, **gate_inputs(p)) for p in (US_SW, US)}
    assert e.select_vwap_combo(results) == skipped
    results[CR.code] = e.judge_vwap(CR, **gate_inputs(CR))
    results[CR.code]["gates"]["6"] = False
    assert e.select_vwap_combo(results) == skipped
    results[CR.code]["gates"]["6"] = True
    assert e.select_vwap_combo(results) == e.VwapCombo(US, CR)
    results[US_SW.code]["calmar"]["PIT_89"] = .1
    assert e.select_vwap_combo(results).us == US_SW
    results[US.code]["calmar"]["PIT_59"] = .04
    assert e.select_vwap_combo(results).us == US


@pytest.mark.parametrize("pool", e.ref.US_POOLS)
def test_us_no_comp_fills_exact(study, pool):
    base = e.us_run_vwap(study.data, pool)
    trial = e.us_run_vwap(study.data, pool, replace(US, min_warmup_bars=100000))
    assert trial["interventions"] == 0 and e.check_unaffected(base, trial) == 0.


@pytest.mark.parametrize("pool", [e.CORE, e.OOS])
def test_crypto_no_comp_fills_exact(study, pool):
    base = e.crypto_run_vwap(study.bundle, oos=pool == e.OOS)
    trial = e.crypto_run_vwap(study.bundle, replace(CR, min_warmup_bars=100000), oos=pool == e.OOS)
    assert trial["interventions"] == 0 and not trial["_journal"].last_comp
    assert e.check_unaffected(base, trial) == 0.0
    if pool == e.CORE:
        for key in e.gates.SHORT:
            stock = cert.stock_window(study.data, key, e.BASE_A1)
            start = cert.g.TERMS["59"]
            a = cert.g.joint(stock, base, start)
            b = cert.g.joint(stock, trial, start)
            assert e.gates.difference(a, b)["calmar"] == 0.0


def test_combo_strict_json_and_pit_tiebreak():
    with pytest.raises(ValueError, match="重复键"):
        e.select_vwap_combo('{"x":1,"x":2}')
    with pytest.raises(ValueError, match="非有限数"):
        e.select_vwap_combo('{"x":NaN}')
    results = {p.code: e.judge_vwap(p, **gate_inputs(p)) for p in (US, US_SW, CR)}
    results[US.code]["calmar"].update(Q4_59=.05, PIT_59=.03)
    results[US_SW.code]["calmar"].update(Q4_59=.03, PIT_59=.05)
    assert e.select_vwap_combo(results) == e.VwapCombo(US_SW, CR)


def test_actual_paired_gates_and_independence(study):
    base, trial = {}, {}
    for pool in e.ref.US_POOLS:
        base[pool] = e.us_run_vwap(study.data, pool)
        trial[pool] = e.rerun_unaffected(base[pool], study.data, pool)
    for pool in (e.CORE, e.OOS):
        base[pool] = e.crypto_run_vwap(study.bundle, oos=pool == e.OOS)
        trial[pool] = e.crypto_run_vwap(study.bundle, CR, oos=pool == e.OOS)
    proof = e.gate_deltas(base, trial, CR)
    assert proof["unchanged"] == dict.fromkeys(e.ref.US_POOLS, 0.)
    assert proof["counts"]["b"][e.CORE] > 0
    assert proof["blind"]["diagnostics"][e.CORE]["year_2021"]["fills"] >= 0
    assert set(proof["winners"]) == set(e.legacy.WINDOWS)
    trial[e.PIT]["_eq"][10] += 1e-9
    with pytest.raises(ValueError, match="净值偏差"):
        e.gate_deltas(base, trial, CR)


def test_actual_coupled_short_windows(study):
    def replay(params):
        return {k: e.vwap_account(study.data, study.bundle, k, params, raw=True)
                for k in e.gates.SHORT}

    base, trial = replay(None), replay(CR)
    paths = e.coupled_paths(base, trial)
    for k in e.gates.SHORT:
        assert e.check_unaffected(base[k]["us"], trial[k]["us"]) == 0.
        assert paths[k]["days"] == 2159 and paths[k]["runs"] == 5000
        assert paths[k]["sampling"] == dict(runs=5000, seed=20261213, block=30, horizon=1825)


# 阶段 2C：用独立的完整回归及显式投影核验偏回归。
def test_fwl_ols_hc3_and_freedman_lane():
    rng = np.random.default_rng(77)
    x = rng.normal(size=(53, 3))
    f = 2*x[:, 0] + rng.normal(size=53)
    y = .16*f + x[:, 2] + rng.normal(size=53) * (1 + abs(x[:, 1]))
    actual = e.fwl(y, x, f)
    z = np.column_stack((np.ones(len(y)), x, f))
    inverse = np.linalg.inv(z.T @ z)
    beta = inverse @ z.T @ y
    errors = y - z @ beta
    leverage = np.diag(z @ inverse @ z.T)
    meat = z.T @ np.diag((errors / (1-leverage))**2) @ z
    t = beta[-1] / np.sqrt((inverse @ meat @ inverse)[-1, -1])
    ctrl = z[:, :-1]
    m = np.eye(len(y)) - ctrl @ np.linalg.pinv(ctrl)
    ey, ef = m @ y, m @ f
    r = np.corrcoef(ey, ef)[0, 1]
    rng = np.random.default_rng(20261228)
    perm = np.array([rng.permutation(ey) for _ in range(5000)])
    ep = (y - ey + perm) @ m.T
    stats = ep @ ef / np.linalg.norm(ep, axis=1) / np.linalg.norm(ef)
    assert actual["status"] == "ok"
    assert actual["beta_raw"] == pytest.approx(beta[-1], abs=1e-12)
    assert actual["beta_std"] == pytest.approx(beta[-1]*f.std()/y.std(), abs=1e-12)
    assert actual["t_hc3"] == pytest.approx(t, abs=1e-12)
    assert actual["r_partial"] == pytest.approx(r, abs=1e-12)
    assert actual["p_perm_partial"] == (1 + np.count_nonzero(abs(stats) >= abs(r))) / 5001


def test_fwl_insufficient_singular_high_leverage_and_exact_fit():
    rng = np.random.default_rng(4)
    x, f, y = rng.normal(size=(40, 3)), rng.normal(size=40), rng.normal(size=40)
    assert e.fwl(y[:29], x[:29], f[:29])["status"] == "insufficient_sample"
    for fit in (e.fwl(y, x, x[:, 1]), e.fwl(y, x, np.ones(40)),
                e.fwl(y, x, np.eye(40)[0]), e.fwl(x[:, 1] + f, x, f),
                e.fwl(y, np.column_stack((x, x[:, 0])), f)):
        assert fit["status"] == "degenerate"
        for key in ("beta_raw", "beta_std", "r_partial", "t_hc3", "p_perm_partial"):
            assert fit[key] is None


def test_bh_daily_and_univariate_permutations():
    assert e.bh_fdr([.04, .001, .03, .8, .03]) == pytest.approx([.05, .005, .05, .8, .05])
    assert e.bh_fdr([]) == []
    rng = np.random.default_rng(19)
    x, f, y = rng.normal(size=(80, 3)), rng.normal(size=80), rng.normal(size=80)
    daily = e.daily_fwl(np.arange(80)//2, y, x, f)
    expected = e.fwl(y.reshape(40, 2).mean(1), x.reshape(40, 2, 3).mean(1), f.reshape(40, 2).mean(1))
    assert daily == expected and daily["n"] == 40
    a, b = [0, 1, 2], [1, 3, 4]
    diff = e.permutation_difference(a, b)
    rng = np.random.default_rng(20261228)
    hits = 0
    for _ in range(5000):
        s = rng.permutation(a + b)
        hits += abs(s[:3].mean() - s[3:].mean()) >= abs(np.mean(a) - np.mean(b))
    assert diff["p_perm"] == (1 + hits)/5001
    assert e.permutation_difference([], b)["p_perm"] is None
    assert e.permutation_difference([1, 1], b)["p_perm"] is None


def test_signal_close_attribution_breadth_controls_and_winners(study):
    reader = e.Attribution(study)
    us = e.us_run_vwap(study.data)
    report = reader.report(e.Q4, us, "A")
    lives = us["_journal"].lives
    assert report["fills"] == report["closed_valid"] + report["open_count"]
    assert report["top5_native_overlap"] == math.ceil(.05 * len(lives))
    features = report["features"]
    for name, ref in [("LV", "LV_NONE"), ("SM_DIFF", "SM_NEUTRAL"), ("NR7", "NON_NR7"),
                      ("NR7_IN_3", "NON_NR7_IN_3")]:
        assert features[name]["reference"] == ref
        assert features[name]["closed_valid"] + features[name]["na_count"] == len(lives)
    assert "SM_ALIGNED_vs_SM_ADVERSE" in features["SM_DIFF"]["contrasts"]
    life = lives[-1]
    row = reader.sample(e.Q4, life, False)
    u = study.data[life["sym"]]
    i = u.by_date[life["signal_time"]]
    assert row["r"] == life["net"] / life["used"]
    assert row["controls"][0] == u.close[i]/u.close[i-63] - 1 - reader.spy[life["signal_time"]]
    for pool, label in [(e.PIT, "PIT"), (e.Q4, "Q4")]:
        days = reader.breadth.history(pool)
        j = study.data["QQQUSDT"].by_date[life["signal_time"]]
        for offset, suffix in enumerate(("SIGNAL", "PRIOR")):
            key = f"BPI_{label}_{suffix}"
            assert row["features"][key] == (days[j-offset].group, days[j-offset].raw_bpi)
            assert features[key]["reference"] == "BPI_MID"
    crypto = e.crypto_run_vwap(study.bundle, CR)
    report = reader.report(e.CORE, crypto, CR.code)
    assert report["features"]["BPI"] == {"skipped_reason": "us_only_breadth"}
    assert report["top5_native_overlap"] is None
    life = next(x for x in crypto["_journal"].lives if x["source"] == e.CR_COMP)
    sample = reader.sample(e.CORE, life, False)
    cd = study.bundle["coins_main"][40][life["sym"]]
    idx = cd.idx4h[life["entry_time"]] - 1
    b = cd.b4h[idx]
    assert sample["controls"] == (life["d"]*cd.rs63[idx], cd.atr14[idx]/b.close,
                                  study.bundle["btc_atrp_main"][b.utc_key], cd.day_adx14[idx])
    with pytest.raises(ValueError, match="信号时刻"):
        reader.sample(e.CORE, dict(life, signal_time=life["signal_time"]+1), False)


def test_warmup_denominator_and_small_strata():
    rows = [dict(date=str(i), controls=[i], winner=False, r=float(i),
                 features={"NR7": ("NR7", 1.) if i else ("WARMUP_NA", math.nan)}) for i in range(20)]
    x = e._feature_report(rows, "NR7", e.STRATA["NR7"], False)
    assert x["closed_valid"] == 19 and x["na_count"] == 1
    assert x["status"] == "below_min_closed_20" and x["fwl"]["status"] == "insufficient_sample"
    assert x["groups"]["NR7"]["mean_r"] == 10.
    assert x["groups"]["NR7"]["win_rate"] == 1.
    assert x["groups"]["NON_NR7"]["win_rate"] is None
    rows[1]["r"], rows[2]["r"] = -1., 0.
    assert e._feature_report(rows, "NR7", e.STRATA["NR7"], False)["groups"]["NR7"]["win_rate"] == 17/19


def test_source_hash_normalizes_crlf_only(monkeypatch):
    original = Path.read_bytes
    lf = b"first\nsecond\n"
    for data in (lf, lf.replace(b"\n", b"\r\n"), b"first\rsecond\n"):
        monkeypatch.setattr(Path, "read_bytes", lambda f: data if f.name == Path(cert.__file__).name
                            else original(f))
        sources = cert.configuration({})["sources"]
        assert sources[Path(cert.__file__).name] == hashlib.sha256(
            lf if b"\r\n" in data else data).hexdigest()


def test_report_data_boundaries_and_frozen_comparisons(study):
    bounds = cert.data_boundaries(study)
    assert bounds["pit_universe"] == 99
    assert (bounds["oos_short"], bounds["oos_punctual"]) == (80, 38)
    assert bounds["sol_under_6h"] == 101
    assert bounds["core_last_ms"] == e.d.ms("2026-12-03 04:00") - 1
    assert {s: n for s, n in bounds["us_zero_volume"].items() if n} == {
        "AMDUSDT": 1, "TDOCUSDT": 1, "GILDUSDT": 4}
    assert {s: n for s, n in bounds["oos_zero_volume"].items() if n} == {
        "BTCUSDT": 1, "ETHUSDT": 1}
    history = cert.historical_comparisons()
    for name, blocked in (("chan_complement_phase3", (37, 28)), ("rt19_sfp_complement", (30, 12))):
        pools = history[f"results_{name}_cert.json"]
        assert tuple(pools[k]["blocked"] for k in (e.CORE, e.OOS)) == blocked


@pytest.mark.parametrize("autocrlf", ["true", "false"])
def test_vwap_git_checkout_fingerprints(tmp_path, monkeypatch, autocrlf):
    # 临时索引只放本课题的输入、认证文件和实际属性规则，不改工作树。
    root = e.cr.ROOT_DIR
    result = cert.RESULT.relative_to(root)
    raw = cert.RESULT.read_bytes()
    saved = cert.h.strict_json(raw.decode("utf-8"))
    inputs = saved["config"]["inputs"]
    assert len(inputs) == 125
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", "-c", "core.autocrlf=" + autocrlf, *args], cwd=repo,
                       check=True, capture_output=True)

    git("init", "-q")
    for rel in [".gitattributes", result, *inputs]:
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((root / rel).read_bytes().replace(b"\r\n", b"\n"))
    git("add", "-f", ".")
    git("checkout-index", "--all", "--prefix=checkout/")
    tree = repo / "checkout"
    checked = tree / result
    assert checked.read_bytes() == raw == cert.serialize(saved)
    for key in ("DATA_US_27Y", "DATA_CRYPTO_4H", "DATA_CRYPTO_AUDIT"):
        monkeypatch.setattr(e.cr, key, tree / getattr(e.cr, key).relative_to(root))
    monkeypatch.setattr(e.cr, "ROOT_DIR", tree)
    for rel in inputs:
        assert (b"\r\n" in (tree / rel).read_bytes()) == (autocrlf == "true")
    assert cert.input_fingerprints() == inputs
    # 仅省略成功路径的长耗时回放，保留正式输入指纹核对和严格字节比较。
    monkeypatch.setattr(cert, "document", lambda: saved)
    cert.verify(checked)
    for bad in (raw.replace(b"\n", b"\r\n"), b"\xef\xbb\xbf" + raw):
        checked.write_bytes(bad)
        with pytest.raises(ValueError):
            cert.verify(checked)
    checked.write_bytes(raw)
    path = cert.p.prior.crypto_files()[0]
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="原始输入指纹不一致"):
        cert.verify(checked)


@pytest.fixture(scope="module")
def cert_fixture():
    # 只替换耗时的全量计算入口，保留正式 JSON 解析、硬计数与完整逐字节比较。
    cfg = cert.configuration(cert.input_fingerprints())
    doc = dict(schema=cert.SCHEMA, config=cfg, baselines={}, trials={}, combo={},
               verdicts={k: {"passed": False} for k in cert.CENTERS},
               truncations={cut: {str(i): {"max_error": 0.} for i in range(4)} for cut in cfg["cutoffs"]},
               attribution={k: dict(reports={str(i): {} for i in range(n)})
                            for k, n in (("native", 10), ("vwap", 24))})
    for base in cert.BASELINES:
        doc["baselines"][base.code] = dict(max_errors=dict.fromkeys(
            (*e.legacy.WINDOWS, *e.gates.JOINT), 0.))
        rows = doc["trials"][base.code] = {}
        for key, point, role in cert.points(base):
            full = base == e.BASE_A1 or role != "neighbor"
            rows[key] = dict(baseline=base.code, params=point, role=role,
                             legs=dict.fromkeys(e.legacy.WINDOWS, {}),
                             joints=dict.fromkeys(e.gates.JOINT if full else e.gates.SHORT, {}))
    return cert.normalize(doc)


@pytest.mark.parametrize("field", ["verdict", "section", "neighbor", "duplicate_point",
                                   "fingerprint", "rehashed", "baseline", "cut"])
def test_verify_rejects_tampering(tmp_path, monkeypatch, cert_fixture, field):
    path = tmp_path / "evidence.json"
    monkeypatch.setattr(cert, "document", lambda: cert_fixture)
    path.write_bytes(cert.serialize(cert_fixture))
    cert.verify(path)
    altered = deepcopy(cert_fixture)
    rows = altered["trials"]["BASE_A1"]
    if field == "verdict":
        altered["verdicts"][US.code]["passed"] = True
    elif field == "section":
        del altered["attribution"]
    elif field == "neighbor":
        del rows[US.code+"_N00"]
    elif field == "duplicate_point":
        rows[US.code+"_N01"] = rows[US.code+"_N00"]
    elif field == "fingerprint":
        inputs = altered["config"]["inputs"]
        inputs[next(iter(inputs))] = "b"*64
    elif field == "rehashed":
        rows[US.code]["legs"][e.PIT] = {"curve_sha256": cert.prior.digest([1., 2.])}
    elif field == "baseline":
        altered["baselines"]["BASE"]["max_errors"][e.CORE] = 1e-9
    else:
        altered["truncations"][e.OOS_CUT]["0"]["max_error"] = 1e-9
    path.write_bytes(cert.serialize(altered))
    with pytest.raises(ValueError):
        cert.verify(path)


@pytest.mark.parametrize("text", ['{"x":0,"x":1}', '{"x":NaN}', '{"x":1e999}', '{"x":Infinity}'])
def test_verify_strict_json(tmp_path, text):
    path = tmp_path / "evidence.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        cert.verify(path)
