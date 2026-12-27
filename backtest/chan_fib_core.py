"""逐根收盘确认的缠论结构与斐波那契事件。仅使用标准库。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import isfinite, nan
from typing import Literal, TypeGuard

UP, DOWN = 1, -1


@dataclass(frozen=True, slots=True)
class BarInput:
    idx: int
    timestamp: int | str
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True, slots=True)
class MergedBar:
    m_idx: int
    high: float
    low: float
    start_idx: int
    end_idx: int
    high_idx: int
    low_idx: int


@dataclass(frozen=True, slots=True)
class Fractal:
    kind: Literal["TOP", "BOTTOM"]
    price: float
    extreme_idx: int
    m_idx: int
    confirm_idx: int


@dataclass(frozen=True, slots=True)
class ActiveBi:
    start: Fractal
    end: Fractal
    direction: int
    confirm_idx: int


@dataclass(frozen=True, slots=True)
class Stroke:
    stroke_id: int
    direction: int
    start: Fractal
    end: Fractal
    high: float
    low: float
    extreme_start_idx: int
    extreme_end_idx: int
    confirm_idx: int
    finalize_idx: int
    macd_area: float


@dataclass(frozen=True, slots=True)
class Zhongshu:
    zs_id: int
    zd: float
    zg: float
    dd: float
    gg: float
    birth_idx: int
    last_update_idx: int
    n_strokes: int
    entry_stroke_id: int | None


@dataclass(frozen=True, slots=True)
class DepartureState:
    dep_id: int
    zs_id: int
    direction: int
    extreme_price: float
    extreme_idx: int
    anchor_low: float
    anchor_high: float
    consumed_3buy: bool = False


@dataclass(frozen=True, slots=True)
class ThreeBuy:
    zs_id: int
    dep_id: int
    direction: int
    pullback: Fractal
    fib_ret: float


@dataclass(frozen=True, slots=True)
class Divergence:
    direction: int
    stroke_in_id: int
    area_in: float
    area_out: float
    confirm_idx: int


@dataclass(frozen=True, slots=True)
class FrozenSnapshot:
    """事件字段仅在当柱发布一次。历史序列可从引擎按需取得元组。"""

    bar: BarInput
    merged_bar: MergedBar
    fractal: Fractal | None
    anchor: Fractal | None
    active_bi: ActiveBi | None
    finalized_stroke: Stroke | None
    zhongshu: Zhongshu | None
    outside_strokes: tuple[Stroke, ...]
    departures: tuple[DepartureState, ...]
    three_buy: ThreeBuy | None
    macd_valid: bool
    macd_hist: float
    divergence: Divergence | None


def _valid_atr(value: float | None) -> TypeGuard[float]:
    return value is not None and isfinite(value) and value >= 0


def three_buy_event(dep: DepartureState, f: Fractal, bar: BarInput, *,
                    delta: float = 0.0, atr14: float | None = None,
                    f_lo: float = 0.382, f_hi: float = 0.618) -> ThreeBuy | None:
    """单次脱离的三买或三卖判定。仅有容差时才依赖外部当柱 ATR。"""
    d = dep.direction
    if (dep.consumed_3buy or f.confirm_idx != bar.idx or f.extreme_idx <= dep.extreme_idx
            or f.kind != ("BOTTOM" if d == UP else "TOP")):
        return None
    base, edge = ((dep.anchor_low, dep.anchor_high) if d == UP
                  else (dep.anchor_high, dep.anchor_low))
    denom = d * (dep.extreme_price - base)
    if denom <= 0:
        return None
    if delta == 0:
        if d * (f.price - edge) <= 0:
            return None
    elif (delta < 0 or not isfinite(delta) or not _valid_atr(atr14)
          or d * f.price < d * edge - delta * atr14 or d * (bar.close - edge) <= 0):
        return None
    fib_ret = d * (dep.extreme_price - f.price) / denom
    if f_lo <= fib_ret <= f_hi:
        return ThreeBuy(dep.zs_id, dep.dep_id, d, f, fib_ret)
    return None


def fib_extension(zs: Zhongshu, direction: int, peak_fav: float, atr14: float | None) -> float:
    if not _valid_atr(atr14) or not isfinite(peak_fav):
        return nan
    edge = zs.zg if direction == UP else zs.zd
    scale = max(zs.zg - zs.zd, 0.5 * atr14)
    return direction * (peak_fav - edge) / scale if scale > 0 else nan


@dataclass(frozen=True, slots=True)
class TrailGuard:
    """每个持仓独立保存。收盘后更新，所得倍数只供下一根使用。"""

    trail_mult: float
    c_guard_used: bool = False

    def advance(self, snap: FrozenSnapshot, direction: int, peak_fav: float,
                atr14: float | None, k_ext: float, trail_tight: float) -> TrailGuard:
        event, zs = snap.divergence, snap.zhongshu
        if (self.c_guard_used or zs is None or event is None
                or event.direction != direction or event.confirm_idx != snap.bar.idx):
            return self
        if fib_extension(zs, direction, peak_fav, atr14) >= k_ext:
            return TrailGuard(min(self.trail_mult, trail_tight), True)
        return self

    def next_stop(self, direction: int, old_stop: float, peak_fav: float,
                  atr14: float | None, *, a1_entry_atr: float | None = None) -> float:
        """纯数值计算。仅启用美股 A1 时传入入场 ATR。"""
        if not _valid_atr(atr14) or not isfinite(peak_fav):
            return old_stop
        if a1_entry_atr is not None:
            if not _valid_atr(a1_entry_atr):
                return old_stop
            atr14 = min(atr14, 1.5 * a1_entry_atr)
        candidate = peak_fav - direction * self.trail_mult * atr14
        return max(old_stop, candidate) if direction == UP else min(old_stop, candidate)


class _EMA:
    def __init__(self, period: int):
        self.period = period
        self.alpha = 2.0 / (period + 1)
        self.count = 0
        self.total = 0.0
        self.value = nan

    def update(self, x: float) -> float:
        if self.count < self.period:
            self.count += 1
            self.total += x
            if self.count == self.period:
                self.value = self.total / self.period
        else:
            self.value += self.alpha * (x - self.value)
        return self.value


def _more_extreme(f: Fractal, old: Fractal) -> bool:
    return f.price > old.price if f.kind == "TOP" else f.price < old.price


def _diverges(stroke: Stroke, end: Fractal, area_out: float) -> bool:
    if not isfinite(stroke.macd_area) or stroke.macd_area <= 0 or not isfinite(area_out):
        return False
    new_extreme = end.price > stroke.high if stroke.direction == UP else end.price < stroke.low
    return new_extreme and area_out < 0.85 * stroke.macd_area


class ChanFibEngine:
    """每个标的、周期和回调条件独立实例化。原始索引允许跳号。"""

    def __init__(self, min_bi_delta: int = 3, macd_fast: int = 12,
                 macd_slow: int = 26, macd_signal: int = 9, *,
                 delta: float = 0.0, f_lo: float = 0.382, f_hi: float = 0.618):
        if any(type(n) is not int or n < 1
               for n in (min_bi_delta, macd_fast, macd_slow, macd_signal)):
            raise ValueError("间距与周期必须为正整数")
        if macd_fast >= macd_slow:
            raise ValueError("快线周期必须小于慢线周期")
        if not all(map(isfinite, (delta, f_lo, f_hi))) or delta < 0 or f_lo > f_hi:
            raise ValueError("回调参数无效")
        self.min_bi_delta = min_bi_delta
        self._delta, self._f_lo, self._f_hi = delta, f_lo, f_hi
        self._fast, self._slow, self._signal = map(_EMA, (macd_fast, macd_slow, macd_signal))
        self._last: BarInput | None = None
        self._positions: dict[int, int] = {}
        self._hist: list[float] = []
        self._merged: list[MergedBar] = []
        self._fractals: list[Fractal] = []
        self._anchor: Fractal | None = None
        self._active: ActiveBi | None = None
        self._strokes: list[Stroke] = []
        self._zs: Zhongshu | None = None
        self._outside: tuple[Stroke, ...] = ()
        self._departures: dict[int, DepartureState] = {}
        self._dep_id = 0

    @property
    def merged_bars(self) -> tuple[MergedBar, ...]:
        return tuple(self._merged)

    @property
    def fractals(self) -> tuple[Fractal, ...]:
        return tuple(self._fractals)

    @property
    def finalized_strokes(self) -> tuple[Stroke, ...]:
        return tuple(self._strokes)

    def _validate(self, bar: BarInput) -> None:
        if type(bar.idx) is not int or type(bar.timestamp) not in (int, str) or bar.timestamp == "":
            raise ValueError("索引或时间戳无效")
        prev = self._last
        if prev and (bar.idx <= prev.idx or type(bar.timestamp) is not type(prev.timestamp)
                     or bar.timestamp <= prev.timestamp):
            raise ValueError("索引和同类型时间戳必须严格递增")
        prices = (bar.open, bar.high, bar.low, bar.close)
        if any(not isinstance(p, (float, int)) or not isfinite(p) for p in prices):
            raise ValueError("开高低收必须是有限数")
        if bar.high < bar.low or bar.high < max(bar.open, bar.close) or bar.low > min(bar.open, bar.close):
            raise ValueError("开高低收区间无效")

    def _macd(self, bar: BarInput) -> float:
        dif = self._fast.update(bar.close) - self._slow.update(bar.close)
        hist = dif - self._signal.update(dif) if isfinite(dif) else nan
        # 预热期间统一使用同一个 nan，便于不可变快照逐前缀比较。
        if not isfinite(hist):
            hist = nan
        self._positions[bar.idx] = len(self._hist)
        self._hist.append(hist)
        return hist

    def macd_area(self, start_idx: int, end_idx: int, direction: int) -> float:
        """原始柱闭区间，跳号不补柱。"""
        start, end = self._positions[start_idx], self._positions[end_idx]
        if start > end or direction not in (UP, DOWN):
            raise ValueError("面积区间或方向无效")
        values = self._hist[start:end + 1]
        if not all(map(isfinite, values)):
            return nan
        return sum(max(direction * value, 0.0) for value in values)

    def _merge(self, bar: BarInput) -> Fractal | None:
        m = self._merged
        h, l, idx = bar.high, bar.low, bar.idx
        if m:
            last = m[-1]
            if (h <= last.high and l >= last.low) or (h >= last.high and l <= last.low):
                up = len(m) < 2 or (last.high, last.low) > (m[-2].high, m[-2].low)
                take_h = h > last.high if up else h < last.high
                take_l = l > last.low if up else l < last.low
                m[-1] = MergedBar(last.m_idx, h if take_h else last.high,
                                  l if take_l else last.low, last.start_idx, idx,
                                  idx if take_h else last.high_idx,
                                  idx if take_l else last.low_idx)
                return None
        m.append(MergedBar(len(m), h, l, idx, idx, idx, idx))
        if len(m) < 3:
            return None
        left, mid, right = m[-3:]
        if mid.high > max(left.high, right.high) and mid.low > max(left.low, right.low):
            return Fractal("TOP", mid.high, mid.high_idx, mid.m_idx, idx)
        if mid.low < min(left.low, right.low) and mid.high < min(left.high, right.high):
            return Fractal("BOTTOM", mid.low, mid.low_idx, mid.m_idx, idx)
        return None

    def interval_valid(self, start_f: Fractal, end_f: Fractal, direction: int) -> bool:
        if end_f.m_idx - start_f.m_idx < self.min_bi_delta:
            return False
        low, high = (start_f, end_f) if direction == UP else (end_f, start_f)
        if low.kind != "BOTTOM" or high.kind != "TOP" or high.price <= low.price:
            return False
        return all(self._merged[j].low >= low.price and self._merged[j].high <= high.price
                   for j in range(start_f.m_idx + 1, end_f.m_idx))

    def _advance_bi(self, f: Fractal) -> Stroke | None:
        active = self._active
        end = active.end if active else self._anchor
        if end is None:
            self._anchor = f
            return None
        if f.kind == end.kind:
            if _more_extreme(f, end):
                if active is None:
                    self._anchor = f
                elif self.interval_valid(active.start, f, active.direction):
                    self._active = ActiveBi(active.start, f, active.direction, f.confirm_idx)
            return None

        direction = UP if f.kind == "TOP" else DOWN
        if not self.interval_valid(end, f, direction):
            return None
        self._anchor = None
        self._active = ActiveBi(end, f, direction, f.confirm_idx)
        if active is None:
            return None
        start = active.start
        area = self.macd_area(start.extreme_idx, end.extreme_idx, active.direction)
        stroke = Stroke(len(self._strokes) + 1, active.direction, start, end,
                        max(start.price, end.price), min(start.price, end.price),
                        start.extreme_idx, end.extreme_idx, end.confirm_idx, f.confirm_idx, area)
        self._strokes.append(stroke)
        return stroke

    def _advance_zs(self, stroke: Stroke) -> None:
        zs = self._zs
        idx = stroke.finalize_idx
        if zs is not None:
            if stroke.low <= zs.zg and stroke.high >= zs.zd:
                self._zs = replace(zs, dd=min(zs.dd, stroke.low), gg=max(zs.gg, stroke.high),
                                   n_strokes=zs.n_strokes + 1, last_update_idx=idx)
                self._outside = ()
                self._departures.clear()
                return
            self._outside += (stroke,)
            if len(self._outside) < 3:
                return
        if len(self._strokes) < 3:
            return
        # 有旧中枢时，此时末三笔必然全部在外，不能复用再进入前的笔。
        last = self._strokes[-3:]
        lows, highs = [s.low for s in last], [s.high for s in last]
        zd, zg = max(lows), min(highs)
        if zg <= zd or (zs and not (zd > zs.zg or zg < zs.zd)):
            return
        entry = self._strokes[-4].stroke_id if len(self._strokes) >= 4 else None
        self._zs = Zhongshu(zs.zs_id + 1 if zs else 1, zd, zg, min(lows), max(highs),
                            idx, idx, 3, entry)
        self._outside = ()
        self._departures.clear()

    def _advance_departures(self, bar: BarInput, f: Fractal | None,
                            stroke: Stroke | None, atr14: float | None) -> ThreeBuy | None:
        zs, active = self._zs, self._active
        if zs is None:
            return None
        # 中枢已先行更新，旧脱离态已清理。当柱新终结笔和新在途笔均可触发。
        confirmed = active if active and active.confirm_idx == bar.idx else None
        for bi in (stroke, confirmed):
            if bi is None:
                continue
            d, end = bi.direction, bi.end
            edge = zs.zg if d == UP else zs.zd
            if d not in self._departures and d * (end.price - edge) > 0:
                self._dep_id += 1
                self._departures[d] = DepartureState(self._dep_id, zs.zs_id, d, end.price,
                                                     end.extreme_idx, zs.zd, zs.zg)
        event = None
        for d, dep in tuple(self._departures.items()):
            if (bar.low < zs.zd if d == UP else bar.high > zs.zg):
                del self._departures[d]
                continue
            if f is None:
                continue
            if f.kind == ("TOP" if d == UP else "BOTTOM"):
                if d * (f.price - dep.extreme_price) > 0:
                    self._departures[d] = replace(dep, extreme_price=f.price, extreme_idx=f.extreme_idx)
            else:
                event = three_buy_event(dep, f, bar, delta=self._delta, atr14=atr14,
                                        f_lo=self._f_lo, f_hi=self._f_hi)
                if event:
                    self._departures[d] = replace(dep, consumed_3buy=True)
        return event

    def _entry_stroke(self, direction: int) -> Stroke | None:
        zs = self._zs
        if zs is None:
            return None
        # 笔编号从 1 起。诞生三笔方向交替，必覆盖两个方向。
        first = zs.entry_stroke_id or 0
        if first and self._strokes[first - 1].direction == direction:
            return self._strokes[first - 1]
        return next((s for s in self._strokes[first:first + 3] if s.direction == direction), None)

    def _divergence(self, f: Fractal | None) -> Divergence | None:
        active = self._active
        if not active or f is None or active.end != f or self._zs is None:
            return None
        entry = self._entry_stroke(active.direction)
        if entry is None:
            return None
        area = self.macd_area(active.start.extreme_idx, f.extreme_idx, active.direction)
        if _diverges(entry, f, area):
            return Divergence(active.direction, entry.stroke_id, entry.macd_area, area, f.confirm_idx)
        return None

    def update(self, bar: BarInput, *, atr14: float | None = None) -> FrozenSnapshot:
        """处理已收盘的原始柱。容差大于零时需传入截至该柱的 ATR14。"""
        self._validate(bar)
        hist = self._macd(bar)
        f = self._merge(bar)
        stroke = None
        if f is not None:
            self._fractals.append(f)
            stroke = self._advance_bi(f)
            if stroke is not None:
                self._advance_zs(stroke)
        event = self._advance_departures(bar, f, stroke, atr14)
        self._last = bar
        return FrozenSnapshot(
            bar=bar, merged_bar=self._merged[-1], fractal=f, anchor=self._anchor,
            active_bi=self._active, finalized_stroke=stroke, zhongshu=self._zs,
            outside_strokes=self._outside, departures=tuple(self._departures.values()),
            three_buy=event, macd_valid=isfinite(hist), macd_hist=hist,
            divergence=self._divergence(f),
        )
