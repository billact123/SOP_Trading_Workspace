"""阶段一病理序列与本地 BTC 四小时历史回归。"""

import csv
from dataclasses import FrozenInstanceError, fields, is_dataclass, replace
from datetime import datetime, timezone
from math import inf, isnan, nan, nextafter
from pathlib import Path

import pytest

if __package__:
    from . import chan_fib_core as c
else:
    import chan_fib_core as c


def bar(i, low, high=None):
    high = low if high is None else high
    mid = (low + high) / 2
    return c.BarInput(i, i, mid, high, low, mid)


def wave(*turns):
    """相邻拐点相距三柱，首尾各补一根确认所需的柱。"""
    prices = [turns[0] + (1 if turns[0] < turns[1] else -1), turns[0]]
    for a, b in zip(turns, turns[1:]):
        prices.extend(((2 * a + b) / 3, (a + 2 * b) / 3, b))
    return prices + [turns[-1] + (1 if turns[-1] < turns[-2] else -1)]


def replay(prices, *, sign=1, stride=1, atr14=nan, **kwargs):
    engine = c.ChanFibEngine(**kwargs)
    snaps = [engine.update(bar(i * stride, sign * x), atr14=atr14)
             for i, x in enumerate(prices)]
    return engine, snaps


def ranges(*pairs):
    engine = c.ChanFibEngine()
    return engine, [engine.update(bar(i, low, high)) for i, (low, high) in enumerate(pairs)]


# 一、包含方向及极值来源
def test_empty_single_flat_and_equal():
    e = c.ChanFibEngine()
    assert e.merged_bars == e.fractals == e.finalized_strokes == ()
    first = e.update(bar(7, 3))
    assert first.merged_bar == c.MergedBar(0, 3, 3, 7, 7, 7, 7)
    assert e.update(bar(8, 3)).merged_bar == replace(first.merged_bar, end_idx=8)
    assert len(e.merged_bars) == 1 and not e.fractals


def test_up_nested_inside_outside_and_ties():
    e, s = ranges((1, 9), (2, 8), (3, 7), (1, 10), (0, 11), (4, 11), (4, 12), (4, 12))
    assert s[2].merged_bar == c.MergedBar(0, 9, 3, 0, 2, 0, 2)
    assert s[4].merged_bar == c.MergedBar(0, 11, 3, 0, 4, 4, 2)
    assert e.merged_bars == (c.MergedBar(0, 12, 4, 0, 7, 6, 5),)
    assert not e.fractals


def test_down_nested_inside_outside_and_ties():
    e, s = ranges((4, 12), (2, 9), (3, 8), (4, 7), (1, 10), (0, 11), (0, 6), (-1, 6))
    assert s[3].merged_bar == c.MergedBar(1, 7, 2, 1, 3, 3, 1)
    assert s[5].merged_bar == c.MergedBar(1, 7, 0, 1, 5, 3, 5)
    assert e.merged_bars == (s[0].merged_bar, c.MergedBar(1, 6, -1, 1, 7, 6, 7))
    assert not e.fractals


# 二、三柱确认，右柱的连续反包不重发或撤销
@pytest.mark.parametrize("sign,kind", [(1, "TOP"), (-1, "BOTTOM")])
def test_confirm_after_merged_extreme_and_right_engulfing(sign, kind):
    pairs = [(1, 4), (5, 8), (4, 10), (6, 10), (2, 7), (1, 12), (0, 14), (-1, 16)]
    e, s = ranges(*(tuple(sorted((sign * a, sign * b))) for a, b in pairs))
    assert all(x.fractal is None for x in s[:4] + s[5:])
    assert e.fractals == (c.Fractal(kind, 10 * sign, 2, 1, 4),)
    assert s[4].fractal is s[-1].anchor is e.fractals[0]
    assert len(e.merged_bars) == 3
    assert e.merged_bars[1] is s[3].merged_bar
    assert (s[-1].merged_bar.high, s[-1].merged_bar.low) == ((7, -1) if sign == 1 else (1, -7))


# 三、首锚点、合法开区间、在途笔延伸与冻结
@pytest.mark.parametrize("minimum,gap,valid", [
    (3, 2, False), (3, 3, True), (3, 4, True), (4, 3, False), (4, 4, True),
])
def test_spacing_counts_merged_bars(minimum, gap, valid):
    prices = [1, 0, 0, *range(1, gap + 1), gap - 1]
    e, s = replay(prices, stride=10, min_bi_delta=minimum)
    assert len(e.fractals) == 2 and e.fractals[1].m_idx - e.fractals[0].m_idx == gap
    assert (s[-1].active_bi is not None) == valid
    assert s[-1].anchor == (None if valid else e.fractals[0])
    assert e.finalized_strokes == ()


@pytest.mark.parametrize("sign", [1, -1])
def test_only_strictly_more_extreme_replaces_anchor(sign):
    # 间距 4 才能让第二个顶（距首锚 3）仍属短间距，单独验证首锚替换。
    e, s = replay([2, 1, 3, 1, 2, 0, 2, 4, 5, 6, 5], sign=sign, min_bi_delta=4)
    assert s[4].anchor is s[2].anchor
    assert s[6].anchor == e.fractals[4]
    assert s[-1].active_bi == c.ActiveBi(s[6].anchor, e.fractals[-1], sign, 10)


@pytest.mark.parametrize("sign", [1, -1])
def test_bi_extend_ignore_short_reverse_then_finalize(sign):
    e, s = replay([1, 0, 2, 3, 6, 4, 7, 5, 4, 2, 3], sign=sign)
    first = s[5].active_bi
    assert s[6].active_bi is first and s[6].finalized_stroke is None
    extended = s[7].active_bi
    assert first.end.price == sign * 6 and extended.end.price == sign * 7
    assert extended.start is first.start and extended.confirm_idx == 7
    stroke, = e.finalized_strokes
    assert stroke is s[10].finalized_stroke
    assert (stroke.extreme_start_idx, stroke.extreme_end_idx, stroke.confirm_idx,
            stroke.finalize_idx) == (1, 6, 7, 10)
    assert stroke.direction == sign and stroke.end is s[-1].active_bi.start
    assert s[-1].active_bi.direction == -sign
    assert all(x.finalized_stroke is None for x in s[:-1])


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("gap", [3, 4])
def test_mode1_double_breach_extends_then_reverses(sign, gap):
    e, s = replay([1, 0, 1, 2, 3, 6, -1, 7, 5, 4, 3, 2, 4], sign=sign, min_bi_delta=gap)
    old = s[6].active_bi
    assert s[7].active_bi is old and s[7].fractal.price == -sign
    assert old.start.price == 0 and old.end.price == 6 * sign
    assert s[8].active_bi == c.ActiveBi(old.start, s[8].fractal, sign, 8)
    stroke, = e.finalized_strokes
    assert stroke is s[12].finalized_stroke
    assert (stroke.end.price, stroke.confirm_idx, stroke.finalize_idx) == (7 * sign, 8, 12)
    assert s[12].active_bi == c.ActiveBi(stroke.end, s[12].fractal, -sign, 12)


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("gap", [3, 4])
def test_mode2_short_spike_does_not_block_inside_reversal(sign, gap):
    # 短间距尖刺 2 被忽略，后续底 4 仍在区间内，恰好满足间距即反转。
    prices = [1, 0, 1, 2, 3, 6, 2, 5] + ([4.5] if gap == 4 else []) + [4, 5]
    e, s = replay(prices, sign=sign, min_bi_delta=gap)
    assert s[7].active_bi is s[6].active_bi
    start, end = s[6].fractal, s[-1].fractal
    assert end.m_idx - start.m_idx == gap and e.interval_valid(start, end, -sign)
    for bad in (start.price, start.price + sign):
        assert not e.interval_valid(start, replace(end, price=bad), -sign)
    assert s[-1].finalized_stroke.end is start
    assert s[-1].active_bi == c.ActiveBi(start, end, -sign, len(prices) - 1)


@pytest.mark.parametrize("gap,count,zones", [(3, 1300, 97), (4, 1001, 77)])
def test_btc_4h_all_prefixes_remain_live(gap, count, zones):
    path = Path(__file__).parent / "data/v6_longterm/crypto_BTCUSDT_4h.csv"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        bars = [c.BarInput(i, int(row["close_time"]),
                           *(float(row[k]) for k in ("open", "high", "low", "close")))
                for i, row in enumerate(csv.DictReader(stream))]
    full = c.ChanFibEngine(gap)
    history = [full.update(b) for b in bars]
    assert len(history) == 12973
    if gap == 3:
        assert history[141].active_bi.start.price == 31405
        assert history[141].active_bi.end.price == 33125.75
        assert history[143].fractal.price == 30914.2
        assert history[143].active_bi is history[141].active_bi
        assert history[144].merged_bar.high == 33730
        assert history[146].active_bi.end.price == 33863.09
        assert history[152].finalized_stroke.end.price == 34880
        assert history[152].active_bi.direction == c.DOWN
    # 另一实例逐根喂入，每次在读取下一根前核对当前前缀的新快照。
    prefix = c.ChanFibEngine(gap)
    years, zone_years = set(), set()
    for b, published in zip(bars, history):
        current = prefix.update(b)
        assert current == published
        day = datetime.fromtimestamp(b.timestamp / 1000, timezone.utc).date()
        if current.finalized_stroke:
            years.add(day.year)
        if current.zhongshu and current.zhongshu.birth_idx == b.idx:
            zone_years.add(day.year)
    assert day.isoformat() == "2026-12-03"
    assert years == zone_years == set(range(2021, 2027))
    assert prefix.finalized_strokes == full.finalized_strokes
    assert len(full.finalized_strokes) == count and history[-1].zhongshu.zs_id == zones


def test_interval_ignores_raw_wick_removed_by_merge():
    e, s = ranges((2, 3), (0, 1), (2, 4), (-5, 5), (3, 6), (5, 8), (4, 7))
    assert e.merged_bars[2].low == 2 and s[3].bar.low == -5
    assert s[-1].active_bi.direction == c.UP


# 四、中枢诞生、边界、恢复与更换
def test_zero_width_does_not_create_zone_then_sliding_window_birth():
    _, s = replay(wave(0, 10, 4, 15, 10, 14, 11))
    # 首三笔 [0,10]、[4,10]、[4,15] 的正常正宽交集。
    assert s[14].zhongshu == c.Zhongshu(1, 4, 10, 0, 15, 14, 14, 3, None)
    _, s = replay(wave(0, 10, -4, 0, -2, 3))
    assert s[14].zhongshu is None
    assert s[17].zhongshu == c.Zhongshu(1, -2, 0, -4, 10, 17, 17, 3, 1)


@pytest.mark.parametrize("sign", [1, -1])
def test_zone_touch_and_continuous_extension(sign):
    _, s = replay(wave(0, 10, 4, 8, 5, 20, 8, 22, 7), sign=sign)
    z = s[14].zhongshu
    assert z.n_strokes == 3 and z.birth_idx == 14
    for n, i in enumerate((17, 20, 23, 26), 4):
        now = s[i].zhongshu
        assert (now.zd, now.zg, now.zs_id) == (z.zd, z.zg, 1)
        assert now.n_strokes == n and now.last_update_idx == i
        assert not s[i].outside_strokes
    assert (now.dd, now.gg) == ((0, 22) if sign == 1 else (-22, 0))


def test_reentry_discards_candidates_and_old_departure():
    _, s = replay(wave(0, 10, 4, 8, 5, 20, 12, 22, 7, 21, 13, 25))
    assert s[20].zhongshu is s[26].zhongshu
    assert [len(s[i].outside_strokes) for i in (23, 26, 29, 32, 35)] == [1, 2, 0, 0, 1]
    assert s[29].zhongshu == replace(s[20].zhongshu, gg=22, n_strokes=6, last_update_idx=29)
    assert s[29].departures[0].dep_id != s[26].departures[0].dep_id
    assert s[-1].zhongshu.zs_id == 1


@pytest.mark.parametrize("sign", [1, -1])
def test_disjoint_replacement_only_after_three_outside_strokes(sign):
    e, s = replay(wave(0, 10, 4, 8, 5, 20, 14, 22, 15, 24), sign=sign)
    assert [x.stroke_id for x in s[26].outside_strokes] == [6, 7]
    assert s[26].zhongshu.zs_id == 1 and not s[29].outside_strokes
    bounds = (15, 20, 14, 22) if sign == 1 else (-20, -15, -22, -14)
    assert s[29].zhongshu == c.Zhongshu(2, *bounds, 29, 29, 3, 5)
    assert e._entry_stroke(sign) is e.finalized_strokes[4]
    assert e._entry_stroke(-sign) is e.finalized_strokes[5]
    assert all(dep.zs_id == 2 for dep in s[29].departures)


def test_outside_zero_width_rolls_forward_and_restarts_both_directions():
    _, s = replay(wave(0, 10, 4, 8, 5, 20, 14, 22, 20, 24, 19))
    assert s[29].zhongshu.zs_id == 1
    assert [x.stroke_id for x in s[29].outside_strokes] == [6, 7, 8]
    # 末三笔首次只相交于 20。再进一笔，新交集为 [20,22]。
    assert s[32].zhongshu == c.Zhongshu(2, 20, 22, 14, 24, 32, 32, 3, 6)
    assert not s[32].outside_strokes
    assert [(d.zs_id, d.direction, d.extreme_price) for d in s[32].departures] == [
        (2, 1, 24), (2, -1, 19),
    ]


# 五、离开、斐波那契回调与三买/三卖
@pytest.mark.parametrize("sign", [1, -1])
def test_same_bar_breach_cancels_new_departure(sign):
    _, s = replay(wave(0, 10, 4, 8, 5, 20)[:-1] + [3, 1, 2], sign=sign)
    assert s[17].active_bi.end.price == 20 * sign
    assert all(not x.departures and not x.three_buy for x in s[17:])


@pytest.mark.parametrize("sign", [1, -1])
def test_fractal_refresh_without_new_bi(sign):
    _, s = replay(wave(0, 10, 4, 8, 5, 20, 12)[:-1] + [24, 13, 23, 14], sign=sign)
    assert s[20].active_bi is s[21].active_bi
    assert s[23].finalized_stroke.end is s[20].active_bi.end
    assert s[23].active_bi.end.price == 23 * sign
    dep, = s[20].departures
    assert s[21].departures == (replace(dep, extreme_price=24 * sign, extreme_idx=20),)
    assert s[21].departures == s[23].departures


@pytest.mark.parametrize("sign", [1, -1])
def test_departure_activation_refresh_consumption_and_breach(sign):
    _, s = replay(wave(0, 10, 4, 8, 5, 20, 12, 22, 13) + [4, 3], sign=sign)
    assert not s[16].departures
    first, = s[17].departures
    assert first.extreme_price == sign * 20 and not first.consumed_3buy
    assert s[20].three_buy == c.ThreeBuy(1, first.dep_id + 1, sign, s[20].fractal, 0.5)
    dep, = s[20].departures
    assert dep.consumed_3buy and dep.extreme_idx == 16
    assert s[23].departures == (replace(dep, extreme_price=sign * 22, extreme_idx=22),)
    assert s[26].three_buy is None and s[27].departures == s[23].departures
    assert not s[28].departures
    assert sum(x.three_buy is not None for x in s) == 1


@pytest.mark.parametrize("sign", [1, -1])
def test_unfinished_bi_pullback_then_higher_fractal_refresh(sign):
    _, s = replay(wave(0, 10, 4, 8, 5, 20)[:-1] + [12, 22, 13, 17], sign=sign)
    assert s[18].finalized_stroke is None
    assert s[18].three_buy.dep_id == s[17].departures[0].dep_id
    assert s[19].departures[0].extreme_idx == 18
    assert s[20].three_buy is None and s[20].departures[0].consumed_3buy


@pytest.mark.parametrize("sign", [1, -1])
def test_fib_ratio_edges_timing_zero_denominator_and_strict_boundary(sign):
    dep = c.DepartureState(1, 1, sign, sign * 1000, 5, 0 if sign == 1 else -382,
                           382 if sign == 1 else 0)
    f = c.Fractal("BOTTOM" if sign == 1 else "TOP", sign * 618, 6, 6, 7)
    b = bar(7, sign * 650)
    assert c.three_buy_event(dep, f, b).fib_ret == 0.382
    assert c.three_buy_event(dep, replace(f, price=sign * 619), b) is None
    edge = replace(f, price=sign * 382)
    assert c.three_buy_event(dep, edge, b) is None
    assert c.three_buy_event(dep, edge, b, delta=0.25, atr14=4).fib_ret == 0.618
    assert c.three_buy_event(dep, replace(f, extreme_idx=5), b) is None
    assert c.three_buy_event(dep, replace(f, confirm_idx=6), b) is None
    assert c.three_buy_event(replace(dep, extreme_price=0), f, b) is None
    assert c.three_buy_event(replace(dep, consumed_3buy=True), f, b) is None


@pytest.mark.parametrize("sign", [1, -1])
def test_tolerance_requires_atr_and_strict_close(sign):
    prices = wave(0, 10, 4, 8, 5, 12, 7)[:-1] + [9]
    for atr, valid in ((None, False), (nan, False), (inf, False), (3.99, False), (4, True)):
        _, s = replay(prices, sign=sign, delta=0.25, atr14=atr, f_hi=0.786)
        assert (s[-1].three_buy is not None) == valid
    _, s = replay(prices[:-1] + [8], sign=sign, delta=0.25, atr14=4, f_hi=0.786)
    assert s[-1].three_buy is None


@pytest.mark.parametrize("sign", [1, -1])
def test_tiny_zone_scale_floor_and_missing_atr(sign):
    z = c.Zhongshu(1, 0, 1e-12, 0, 1, 10, 10, 3, None)
    peak = (z.zg if sign == 1 else z.zd) + sign * 3
    assert c.fib_extension(z, sign, peak, 2) == 3
    assert isnan(c.fib_extension(z, sign, peak, nan))
    assert isnan(c.fib_extension(replace(z, zg=0), sign, peak, 0))


# 六、MACD 预热、同向闭区间、唯一入笔与背驰
def test_macd_sma_seed_signal_warmup_and_zero_area():
    e, s = replay([10] * 33 + [37, 10])
    assert all(not x.macd_valid and isnan(x.macd_hist) for x in s[:33])
    # 前八个 DIF 为 0，第九个 DIF 在第 34 根才进入信号线首个均值。
    dif = 27 * (2 / 13 - 2 / 27)
    assert s[33].macd_valid and s[33].macd_hist == pytest.approx(dif * 8 / 9)
    assert isnan(e.macd_area(32, 34, 1))
    assert e.macd_area(33, 33, 1) == s[33].macd_hist
    assert e.macd_area(33, 33, -1) == 0
    flat, snaps = replay([3] * 40)
    assert snaps[33].macd_hist == flat.macd_area(33, 39, 1) == 0


def test_macd_custom_periods_seed_nonconstant_and_sparse_indices():
    # EMA2 从 1.5 起步，EMA3 从 7/3 起步，首个信号为两个 DIF 的均值。
    e, s = replay([1, 2, 4, 8, 1], macd_fast=2, macd_slow=3, macd_signal=2, stride=7)
    fast = 1.5 + (4 - 1.5) * 2 / 3
    slow = 7 / 3
    dif1 = fast - slow
    dif2 = (fast + (8 - fast) * 2 / 3) - (slow + (8 - slow) / 2)
    assert not s[2].macd_valid and s[3].macd_hist == pytest.approx((dif2 - dif1) / 2)
    assert s[3].macd_hist > 0 > s[4].macd_hist
    assert e.macd_area(21, 28, 1) == s[3].macd_hist
    assert e.macd_area(21, 28, -1) == -s[4].macd_hist


@pytest.mark.parametrize("sign", [1, -1])
def test_area_threshold_strict_innovation_and_unavailable(sign):
    e, s = replay(wave(0, 10, 4, 8, 5, 20), sign=sign)
    first = e.finalized_strokes[0]
    f = s[-1].fractal
    assert isnan(first.macd_area) and s[-1].divergence is None
    assert not c._diverges(first, f, 0)
    assert not c._diverges(replace(first, macd_area=0), f, 0)
    entry = replace(first, macd_area=20)
    assert not c._diverges(entry, f, nan)
    assert not c._diverges(entry, f, 17)
    assert c._diverges(entry, f, nextafter(17, 0))
    assert not c._diverges(entry, replace(f, price=10 * sign), 0)


@pytest.mark.parametrize("sign", [1, -1])
def test_default_macd_entry_fallback_and_raw_inclusive_area(sign):
    prices = [1] * 34 + wave(0, 20, 4, 16, 14, 21, 18, 23, 15)
    e, s = replay(prices, sign=sign, stride=7)
    assert e._entry_stroke(sign) is e.finalized_strokes[0]
    assert e._entry_stroke(-sign) is e.finalized_strokes[1]
    assert not s[51].divergence
    event = s[57].divergence
    assert event.direction == sign and event.stroke_in_id == 1
    assert event.confirm_idx == 57 * 7
    assert event.area_in == sum(max(sign * x.macd_hist, 0) for x in s[35:39])
    assert event.area_out == sum(max(sign * x.macd_hist, 0) for x in s[53:57])
    assert event.area_out == s[60].finalized_stroke.macd_area
    assert not s[58].divergence


@pytest.mark.parametrize("sign", [1, -1])
def test_extension_rechecks_divergence_and_one_shot_guard(sign):
    prices = [1] * 34 + wave(0, 20, 4, 16, 14, 21) + [22, 21, 21.5, 20]
    _, s = replay(prices, sign=sign, macd_fast=2, macd_slow=4, macd_signal=2)
    assert [x.bar.idx for x in s if x.divergence] == [51, 53]
    assert s[53].active_bi.end.price == 22 * sign and s[55].fractal.price == 21.5 * sign
    old = c.TrailGuard(3.0)
    assert old.advance(s[51], -sign, 40 * sign, 2, 2, 2.5) is old
    assert old.advance(s[51], sign, 40 * sign, nan, 2, 2.5) is old
    assert old.advance(s[51], sign, 39 * sign, 2, 2, 2.5) is old
    assert old.advance(s[52], sign, 40 * sign, 2, 2, 2.5) is old
    new = old.advance(s[51], sign, 40 * sign, 2, 2, 2.5)
    assert not old.c_guard_used and new == c.TrailGuard(2.5, True)
    assert new.advance(s[53], sign, 41 * sign, 2, 2, 2.25) is new
    assert old.next_stop(sign, 20 * sign, 40 * sign, 4) == 28 * sign
    assert new.next_stop(sign, 20 * sign, 40 * sign, 4) == 30 * sign
    assert new.next_stop(sign, 20 * sign, 40 * sign, 4, a1_entry_atr=2) == 32.5 * sign
    assert new.next_stop(sign, 35 * sign, 40 * sign, 4, a1_entry_atr=2) == 35 * sign


# 七、每个时点独立起跑，替换未来，递归验证发布对象
def assert_frozen(value):
    if is_dataclass(value):
        assert value.__dataclass_params__.frozen
        for field in fields(value):
            assert_frozen(getattr(value, field.name))
    elif isinstance(value, tuple):
        for item in value:
            assert_frozen(item)
    else:
        assert value is None or isinstance(value, (int, float, str))


def test_all_prefixes_extreme_future_and_immutable_publication():
    prices = [1] * 34 + wave(0, 10, 4, 8, 5, 20, 12, 22, 15, 24, 17, 25)
    e, published = replay(prices)
    for n in range(1, len(prices) + 1):
        fresh, prefix = replay(prices[:n])
        assert prefix == published[:n]
        assert fresh.fractals == tuple(x.fractal for x in prefix if x.fractal)
        assert fresh.finalized_strokes == tuple(x.finalized_stroke for x in prefix if x.finalized_stroke)
        alternative, snaps = replay(prices[:n] + [1e9, -1e9, 2e9, -2e9, 0])
        assert snaps[:n] == prefix
        assert alternative.finalized_strokes[:len(fresh.finalized_strokes)] == fresh.finalized_strokes
        assert_frozen(published[n - 1])
    for obj, key in ((published[-1], "anchor"), (e.fractals[0], "price"),
                     (e.finalized_strokes[0], "high"), (published[-1].zhongshu, "zd"),
                     (published[-1].active_bi, "end"), (published[54].departures[0], "dep_id")):
        with pytest.raises(FrozenInstanceError):
            setattr(obj, key, None)
    assert isinstance(e.merged_bars, tuple)
    with pytest.raises(TypeError):
        e.merged_bars[0] = None


# 八、数据异常，拒绝无效输入不得推进任何状态
@pytest.mark.parametrize("field", ["open", "high", "low", "close"])
@pytest.mark.parametrize("bad", [nan, inf, -inf, None])
def test_invalid_price_even_on_first_bar(field, bad):
    e = c.ChanFibEngine()
    with pytest.raises(ValueError):
        e.update(replace(bar(0, 2), **{field: bad}))
    assert not e.merged_bars and e.update(bar(0, 2)) == c.ChanFibEngine().update(bar(0, 2))


@pytest.mark.parametrize("change", [
    {"idx": 39}, {"idx": 37}, {"timestamp": 39}, {"timestamp": 38}, {"timestamp": "40"},
    {"high": 1}, {"low": 5}, {"open": 5}, {"close": 1}, {"high": 1, "low": 4},
])
def test_bad_bar_does_not_advance_state(change):
    e, _ = replay(range(40))
    control, _ = replay(range(40))
    with pytest.raises(ValueError):
        e.update(replace(bar(40, 2, 4), **change))
    assert e.update(bar(40, 2, 4)) == control.update(bar(40, 2, 4))


def test_string_timestamp_strict_order_and_gaps_without_synthetic_bars():
    e = c.ChanFibEngine()
    e.update(replace(bar(90, 2), timestamp="2024-06-15 12:00"))
    for stamp in ("2024-06-15 12:00", "2024-06-15 08:00", ""):
        with pytest.raises(ValueError):
            e.update(replace(bar(100, 3), timestamp=stamp))
    s = e.update(replace(bar(1000, 3), timestamp="2024-07-01 12:00"))
    assert len(e.merged_bars) == 2 and not s.macd_valid and s.fractal is None
