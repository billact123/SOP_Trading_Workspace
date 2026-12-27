"""纯缠论信号的结构隔离、镜像状态机及逐前缀回归。"""

import csv
from dataclasses import FrozenInstanceError, dataclass, replace
from pathlib import Path

import pytest

if __package__:
    from . import chan_fib_core as c, pure_chan_signals as p
else:
    import chan_fib_core as c
    import pure_chan_signals as p


@dataclass(frozen=True, slots=True)
class Structure:
    """仅暴露契约允许的六个字段，读取其他字段会立即失败。"""

    bar: c.BarInput
    zhongshu: c.Zhongshu | None
    fractal: c.Fractal | None = None
    active_bi: c.ActiveBi | None = None
    finalized_stroke: c.Stroke | None = None
    divergence: c.Divergence | None = None


@pytest.fixture(params=[1, -1], ids=["long", "short"])
def d(request):
    return request.param


def bar(i, price):
    return c.BarInput(i, i, price, price, price, price)


def frame(d, i, price=100, **fields):
    lo, hi = sorted((90 * d, 110 * d))
    zs = c.Zhongshu(1, lo, hi, lo, hi, 1, 1, 3, None)
    return Structure(bar(i, d * price), zs, **fields)


def turn(d, price, i, m):
    return c.Fractal("BOTTOM" if d == 1 else "TOP", d * price, i - 1, m, i)


def rebound(d, price, i, m):
    return turn(-d, -price, i, m)


def first(d, i=100, price=80, m=10, stroke_id=7):
    return frame(d, i, fractal=turn(d, price, i, m),
                 divergence=c.Divergence(-d, stroke_id, 10, 3, i))


def breakout(d, price=130, i=20):
    end = rebound(d, price, i, 12)
    return c.ActiveBi(turn(d, 95, i - 6, 6), end, d, i)


def finalized(bi, i):
    a, b = bi.start, bi.end
    return c.Stroke(9, bi.direction, a, b, max(a.price, b.price), min(a.price, b.price),
                    a.extreme_idx, b.extreme_idx, bi.confirm_idx, i, 2.0)


def test_one_strict_boundary_kind_and_current_confirmation(d):
    good = first(d)
    bad = [
        replace(good, zhongshu=None),
        replace(good, fractal=None),
        replace(good, divergence=None),
        replace(good, divergence=replace(good.divergence, confirm_idx=99)),
        replace(good, fractal=replace(good.fractal, confirm_idx=101)),
        replace(good, fractal=rebound(d, 80, 100, 10)),
        first(d, price=90),
        first(d, price=91),
    ]
    for sample in bad:
        tracker = p.PureChanTracker()
        snap = tracker.update(sample)
        assert snap.one_buy is None and not snap.pending_2b
        valid = first(d, 102)
        assert tracker.update(valid).one_buy == p.PureOneBuy(1, 7, d, valid.fractal, 102)


def test_one_consumes_by_zone_entry_stroke_and_side(d):
    t = p.PureChanTracker()
    assert t.update(first(d)).one_buy
    assert t.update(first(d, 101, 79, 11)).one_buy is None
    assert t.update(first(d, 102, 78, 12, 8)).one_buy.stroke_in_id == 8
    opposite = frame(d, 103, fractal=rebound(d, 120, 103, 13),
                     divergence=c.Divergence(d, 8, 10, 2, 103))
    both = t.update(opposite)
    assert both.one_buy.direction == -d
    assert {s.first.direction for s in both.pending_2b} == {1, -1}
    new = first(d, 104, 77, 14)
    assert t.update(replace(new, zhongshu=replace(new.zhongshu, zs_id=2))).one_buy.zs_id == 2


def test_finalized_stroke_alone_never_seeds_two(d):
    t = p.PureChanTracker()
    bi = c.ActiveBi(rebound(d, 115, 85, 3), turn(d, 80, 95, 10), -d, 95)
    stroke = finalized(bi, 100)
    assert not t.update(frame(d, 100, finalized_stroke=stroke)).pending_2b
    t.update(frame(d, 110, fractal=rebound(d, 105, 110, 18)))
    assert t.update(frame(d, 120, fractal=turn(d, 85, 120, 20))).two_buy is None


def test_two_strict_rebound_chronology_merged_limit_and_single_use(d):
    t = p.PureChanTracker()
    start = t.update(first(d))
    for i, price, m in [(110, 100, 10), (120, 80, 12), (130, 79, 14)]:
        assert t.update(frame(d, i, fractal=rebound(d, price, i, m))).pending_2b == start.pending_2b
    up = rebound(d, 105, 160, 17)
    waiting = t.update(frame(d, 160, fractal=up))
    assert waiting.pending_2b == (p.TwoBuySetup(start.one_buy, up),)
    for i, f in [(170, turn(d, 85, 170, 17)), (180, turn(d, 85, 179, 18)),
                 (190, rebound(d, 106, 190, 19))]:
        s = t.update(frame(d, i, fractal=f))
        assert s.two_buy is None and s.pending_2b == waiting.pending_2b
    f2 = turn(d, 81, 300, 50)
    hit = t.update(frame(d, 300, fractal=f2))
    assert hit.two_buy == p.PureTwoBuy(start.one_buy.f1, up, f2, d, 300)
    assert hit.pending_2b == ()
    t.update(frame(d, 301, fractal=rebound(d, 106, 301, 51)))
    assert t.update(frame(d, 302, fractal=turn(d, 85, 302, 52))).two_buy is None


@pytest.mark.parametrize("after_rebound", [False, True])
@pytest.mark.parametrize("price,m", [(79, 20), (80, 20), (81, 51)])
def test_two_invalidates_in_both_states(d, after_rebound, price, m):
    t = p.PureChanTracker()
    t.update(first(d))
    if after_rebound:
        t.update(frame(d, 110, fractal=rebound(d, 105, 110, 16)))
    s = t.update(frame(d, 160, fractal=turn(d, price, 160, m)))
    assert s.two_buy is None and not s.pending_2b
    assert not t.update(first(d, 170, 78, 53)).pending_2b


def test_two_can_finish_as_new_one_starts(d):
    t = p.PureChanTracker()
    a = t.update(first(d))
    t.update(frame(d, 110, fractal=rebound(d, 105, 110, 16)))
    b = t.update(first(d, 120, 85, 20, 8))
    assert b.two_buy.f1 == a.one_buy.f1 and b.two_buy.f2 == b.one_buy.f1
    assert b.pending_2b == (p.TwoBuySetup(b.one_buy),)


def test_three_only_new_bi_and_strict_breakout(d):
    t = p.PureChanTracker()
    assert not t.update(frame(d, 20, active_bi=breakout(d, 110))).departures
    assert not t.update(frame(d, 21, active_bi=breakout(d))).departures
    assert not t.update(frame(d, 22, active_bi=breakout(d, i=23))).departures
    assert not t.update(replace(frame(d, 23, active_bi=breakout(d, i=23)), zhongshu=None)).departures
    assert not t.update(frame(d, 24, fractal=turn(d, 115, 24, 16))).three_buy


def test_three_finalization_gate_and_same_bar_pullback(d):
    t = p.PureChanTracker()
    stroke = finalized(breakout(d), 30)
    for i in (19, 20, 29):
        s = t.update(frame(d, i, finalized_stroke=stroke))
        assert not s.departures and s.finalized_stroke is None
    f = turn(d, 129, 30, 18)
    hit = t.update(frame(d, 30, fractal=f, finalized_stroke=stroke))
    assert hit.finalized_stroke is stroke
    assert hit.three_buy == p.PureThreeBuy(1, 1, d, f, 30)
    assert hit.consumed_3b == frozenset({(1, 1, d)})
    assert not t.update(frame(d, 31, 89)).departures
    assert not t.update(frame(d, 32, finalized_stroke=stroke)).departures


def test_three_refresh_extreme_and_consume_without_rearming(d):
    t = p.PureChanTracker()
    a = t.update(frame(d, 20, active_bi=breakout(d)))
    assert a.departures == (p.PureDepartureState(1, 1, d, 130 * d, 19),)
    b = t.update(frame(d, 22, fractal=rebound(d, 140, 22, 14)))
    assert b.departures == (p.PureDepartureState(1, 1, d, 140 * d, 21),)
    for i, f in [(23, replace(turn(d, 125, 23, 15), extreme_idx=21)),
                 (24, turn(d, 126, 23, 16)), (25, turn(d, 110, 25, 17)),
                 (26, turn(d, 109, 26, 18))]:
        miss = t.update(frame(d, i, fractal=f))
        assert miss.three_buy is None and not miss.consumed_3b
    f = turn(d, 139, 27, 19)
    hit = t.update(frame(d, 27, fractal=f))
    assert hit.three_buy == p.PureThreeBuy(1, 1, d, f, 27)
    bi = breakout(d, 150, 28)
    fresh = t.update(frame(d, 28, fractal=bi.end, active_bi=bi))
    assert fresh.departures[0].dep_id == 1 and fresh.departures[0].extreme_idx == 27
    again = t.update(frame(d, 29, fractal=turn(d, 125, 29, 21)))
    assert again.three_buy is None and again.consumed_3b == frozenset({(1, 1, d)})
    assert not a.consumed_3b and not b.consumed_3b


def test_three_opposite_breach_precedes_emission_and_allows_new_departure(d):
    t = p.PureChanTracker()
    assert not t.update(frame(d, 20, 89, active_bi=breakout(d))).departures
    touch = t.update(frame(d, 21, 90, active_bi=breakout(d, i=21)))
    assert touch.departures
    s = t.update(frame(d, 22, 89, fractal=turn(d, 120, 22, 14)))
    assert not s.departures and not s.three_buy and not s.consumed_3b
    assert not t.update(frame(d, 23, active_bi=breakout(d, i=21))).departures
    new = t.update(frame(d, 24, active_bi=breakout(d, i=24)))
    assert new.departures[0].dep_id > touch.departures[0].dep_id


def test_both_new_directions_then_wick_cancels_only_one(d):
    t = p.PureChanTracker()
    stroke = finalized(breakout(d), 30)
    active = c.ActiveBi(stroke.end, turn(d, 75, 30, 18), -d, 30)
    s = t.update(frame(d, 30, active_bi=active, fractal=active.end, finalized_stroke=stroke))
    assert [(dep.dep_id, dep.direction) for dep in s.departures] == [(1, d), (2, -d)]
    # 收盘仍在中枢内，仅影线越过反向边界。
    wick = frame(d, 31)
    lo, hi = sorted((89 * d, 100 * d))
    after = t.update(replace(wick, bar=replace(wick.bar, low=lo, high=hi)))
    assert after.departures == (s.departures[1],)


@pytest.mark.parametrize("zs_id", [1, 2])
def test_three_zone_extension_or_replacement_clears_then_rechecks(d, zs_id):
    t = p.PureChanTracker()
    old = t.update(frame(d, 20, active_bi=breakout(d)))
    updated = replace(old.zhongshu, zs_id=zs_id, last_update_idx=30, n_strokes=4)
    f = turn(d, 120, 30, 18)
    now = replace(frame(d, 30, fractal=f), zhongshu=updated)
    assert not t.update(now).departures
    t = p.PureChanTracker()
    t.update(frame(d, 20, active_bi=breakout(d)))
    t.update(frame(d, 25, fractal=turn(d, 115, 25, 16)))
    s = t.update(replace(now, finalized_stroke=finalized(breakout(d), 30)))
    assert s.three_buy == p.PureThreeBuy(zs_id, 2, d, f, 30)
    assert s.consumed_3b == frozenset({(1, 1, d), (zs_id, 2, d)})


def test_duplicate_or_reversed_input_does_not_advance(d):
    t = p.PureChanTracker()
    t.update(frame(d, 20, active_bi=breakout(d)))
    for i in (20, 19):
        with pytest.raises(ValueError):
            t.update(frame(d, i, 89))
    assert t.update(frame(d, 21, fractal=turn(d, 125, 21, 13))).three_buy


def replay(prices, gap):
    engine, tracker = c.ChanFibEngine(gap), p.PureChanTracker()
    return [tracker.update(engine.update(bar(i * 7, x))) for i, x in enumerate(prices)]


@pytest.mark.parametrize("gap", [3, 4, 5])
def test_every_prefix_from_fresh_engine_and_extreme_future(d, gap):
    turns = [0, 20, 4, 16, 14, 21, 18, 23, 15, 22, 16, 25, 24, 28, 25, 29]
    prices = [d] * 35
    for a, b in zip(turns, turns[1:]):
        prices.extend(d * (a + (b - a) * i / gap) for i in range(gap))
    prices.extend([29 * d, 28 * d])
    full = replay(prices, gap)
    assert any(s.one_buy and s.one_buy.direction == -d for s in full)
    assert any(s.three_buy and s.three_buy.direction == d for s in full)
    if gap == 3:
        assert full[63].two_buy.f1 == full[57].one_buy.f1
        assert full[63].two_buy.direction == -d
    for n, s in enumerate(full, 1):
        assert replay(prices[:n], gap) == full[:n]
        assert replay(prices[:n] + [1e9, -1e9, 2e9], gap)[:n] == full[:n]
        if s.finalized_stroke:
            assert s.finalized_stroke.finalize_idx == s.bar.idx
        for event in (s.one_buy, s.two_buy, s.three_buy):
            if event:
                assert event.confirm_idx == s.bar.idx
                with pytest.raises(FrozenInstanceError):
                    event.direction = 0
    hit = next(s for s in full if s.three_buy)
    assert isinstance(hit.consumed_3b, frozenset)
    with pytest.raises(FrozenInstanceError):
        hit.departures[0].extreme_idx = 0
    with pytest.raises(FrozenInstanceError):
        hit.three_buy = None


@pytest.mark.parametrize("gap", [3, 4, 5])
def test_btc_4h_unique_consumption_and_independent_events(gap):
    path = Path(__file__).parent / "data/v6_longterm/crypto_BTCUSDT_4h.csv"
    engine, tracker = c.ChanFibEngine(gap), p.PureChanTracker()
    ones, twos, threes = set(), set(), set()
    simultaneous = 0
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for i, row in enumerate(csv.DictReader(stream)):
            b = c.BarInput(i, int(row["close_time"]),
                           *(float(row[k]) for k in ("open", "high", "low", "close")))
            s = tracker.update(engine.update(b))
            if s.two_buy:
                two = s.two_buy
                assert two.f1 in ones and two.f1 not in twos
                assert two.f1.m_idx < two.rebound.m_idx < two.f2.m_idx <= two.f1.m_idx + 40
                assert two.direction * (two.f2.price - two.f1.price) > 0
                assert two.f2.confirm_idx == two.confirm_idx == i
                twos.add(two.f1)
            if s.one_buy:
                ones.add(s.one_buy.f1)
            if s.three_buy:
                three = s.three_buy
                key = (three.zs_id, three.dep_id, three.direction)
                assert key not in threes and key in s.consumed_3b
                assert three.pullback.confirm_idx == three.confirm_idx == i
                threes.add(key)
                simultaneous += int(s.two_buy is not None)
    assert i + 1 == 12973
    assert simultaneous > 0 and threes == s.consumed_3b
