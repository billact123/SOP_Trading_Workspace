"""逐柱消费已确认的缠论结构，独立发布一、二、三买卖。"""

from __future__ import annotations

from dataclasses import dataclass, replace

if __package__:
    from . import chan_fib_core as c
else:
    import chan_fib_core as c


@dataclass(frozen=True, slots=True)
class PureDepartureState:
    dep_id: int
    zs_id: int
    direction: int
    extreme_price: float
    extreme_idx: int


@dataclass(frozen=True, slots=True)
class PureThreeBuy:
    zs_id: int
    dep_id: int
    direction: int
    pullback: c.Fractal
    confirm_idx: int


@dataclass(frozen=True, slots=True)
class PureOneBuy:
    zs_id: int
    stroke_in_id: int
    direction: int
    f1: c.Fractal
    confirm_idx: int


@dataclass(frozen=True, slots=True)
class PureTwoBuy:
    f1: c.Fractal
    rebound: c.Fractal
    f2: c.Fractal
    direction: int
    confirm_idx: int


@dataclass(frozen=True, slots=True)
class TwoBuySetup:
    """rebound 为空时等待反弹，确认后等待二次回踩。"""

    first: PureOneBuy
    rebound: c.Fractal | None = None


@dataclass(frozen=True, slots=True)
class PureChanSnapshot:
    bar: c.BarInput
    fractal: c.Fractal | None
    active_bi: c.ActiveBi | None
    finalized_stroke: c.Stroke | None
    zhongshu: c.Zhongshu | None
    divergence: c.Divergence | None
    departures: tuple[PureDepartureState, ...]
    consumed_3b: frozenset[tuple[int, int, int]]
    pending_2b: tuple[TwoBuySetup, ...]
    one_buy: PureOneBuy | None
    two_buy: PureTwoBuy | None
    three_buy: PureThreeBuy | None


def _edge(zs: c.Zhongshu, direction: int) -> float:
    return zs.zg if direction == c.UP else zs.zd


class PureChanTracker:
    """每个标的、周期、笔间距独立实例化，逐根传入同一引擎的收盘快照。"""

    def __init__(self):
        self._last_idx: int | None = None
        self._zs: c.Zhongshu | None = None
        self._dep_id = 0
        self._departures: dict[int, PureDepartureState] = {}
        self._consumed_3b: frozenset[tuple[int, int, int]] = frozenset()
        self._consumed_1b: set[tuple[int, int, int]] = set()
        self._pending: dict[int, TwoBuySetup] = {}

    def _advance_three(self, bar: c.BarInput, zs: c.Zhongshu | None, f: c.Fractal | None,
                       stroke: c.Stroke | None, active: c.ActiveBi | None) -> PureThreeBuy | None:
        # 核心在延伸及换枢时都发布新的中枢值。先清旧态，再用当柱两类笔重判。
        if zs != self._zs:
            self._departures.clear()
            self._zs = zs
        if zs is None:
            return None
        for bi in (stroke, active):
            if bi is None:
                continue
            d, end = bi.direction, bi.end
            if d not in self._departures and d * (end.price - _edge(zs, d)) > 0:
                self._dep_id += 1
                self._departures[d] = PureDepartureState(
                    self._dep_id, zs.zs_id, d, end.price, end.extreme_idx)

        event = None
        for d, dep in tuple(self._departures.items()):
            # 原始柱反向击穿优先于回踩，即使脱离也在本柱建立。
            if (bar.low < zs.zd if d == c.UP else bar.high > zs.zg):
                del self._departures[d]
                continue
            if f is None or f.extreme_idx <= dep.extreme_idx:
                continue
            if f.kind == ("TOP" if d == c.UP else "BOTTOM"):
                if d * (f.price - dep.extreme_price) > 0:
                    self._departures[d] = replace(dep, extreme_price=f.price,
                                                  extreme_idx=f.extreme_idx)
                continue
            key = (dep.zs_id, dep.dep_id, d)
            if key not in self._consumed_3b and d * (f.price - _edge(zs, d)) > 0:
                event = PureThreeBuy(*key, f, bar.idx)
                self._consumed_3b = self._consumed_3b.union((key,))
        return event

    def _one(self, zs: c.Zhongshu | None, f: c.Fractal,
             div: c.Divergence | None) -> PureOneBuy | None:
        if zs is None or div is None:
            return None
        if div.direction == c.DOWN and f.kind == "BOTTOM" and f.price < zs.zd:
            d = c.UP
        elif div.direction == c.UP and f.kind == "TOP" and f.price > zs.zg:
            d = c.DOWN
        else:
            return None
        key = (zs.zs_id, div.stroke_in_id, d)
        if key in self._consumed_1b:
            return None
        self._consumed_1b.add(key)
        return PureOneBuy(*key, f, f.confirm_idx)

    def _advance_two(self, f: c.Fractal) -> PureTwoBuy | None:
        event = None
        for d, setup in tuple(self._pending.items()):
            f1, rebound = setup.first.f1, setup.rebound
            if f.m_idx - f1.m_idx > 40:
                del self._pending[d]
                continue
            if f.m_idx <= (rebound or f1).m_idx:
                continue
            improved = d * (f.price - f1.price) > 0
            if f.kind != f1.kind:
                if rebound is None and improved:
                    self._pending[d] = replace(setup, rebound=f)
            elif not improved:
                del self._pending[d]
            elif rebound is not None:
                event = PureTwoBuy(f1, rebound, f, d, f.confirm_idx)
                del self._pending[d]
        return event

    def update(self, snap: c.FrozenSnapshot) -> PureChanSnapshot:
        bar, zs = snap.bar, snap.zhongshu
        if self._last_idx is not None and bar.idx <= self._last_idx:
            raise ValueError("原始柱索引必须严格递增")
        f, div = snap.fractal, snap.divergence
        stroke, active = snap.finalized_stroke, snap.active_bi
        if f is not None and f.confirm_idx != bar.idx:
            f = None
        if div is not None and div.confirm_idx != bar.idx:
            div = None
        if stroke is not None and stroke.finalize_idx != bar.idx:
            stroke = None
        if active is not None and active.confirm_idx > bar.idx:
            active = None
        new_bi = active if active and active.confirm_idx == bar.idx else None
        three = self._advance_three(bar, zs, f, stroke, new_bi)
        one = two = None
        if f is not None:
            # 先结算已有两侧候选，再由本柱新确认的一买卖启动同向下一轮。
            two = self._advance_two(f)
            one = self._one(zs, f, div)
            if one is not None:
                self._pending[one.direction] = TwoBuySetup(one)
        self._last_idx = bar.idx
        return PureChanSnapshot(
            bar=bar, fractal=f, active_bi=active, finalized_stroke=stroke,
            zhongshu=zs, divergence=div, departures=tuple(self._departures.values()),
            consumed_3b=self._consumed_3b, pending_2b=tuple(self._pending.values()),
            one_buy=one, two_buy=two, three_buy=three,
        )
