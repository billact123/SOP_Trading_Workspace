"""第一阶段：离线指标数值、因果性和动态股票池。"""
import math
import random
from datetime import date, datetime, timedelta, timezone
from statistics import fmean, pstdev
from types import SimpleNamespace as NS

import pytest

if __package__:
    from . import vwap_complement_indicators as v
else:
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
