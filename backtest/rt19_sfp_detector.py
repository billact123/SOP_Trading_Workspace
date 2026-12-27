"""RT19 纯价格检测与基于真实主动成交量的套牢量代理，仅使用已收盘柱。"""
from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Iterator, NamedTuple, Sequence

PIVOT_LENGTHS = (4, 5, 6)
M5 = 300_000
H4 = 48 * M5


@dataclass(frozen=True, slots=True)
class Pivot:
    pivot_idx: int
    confirm_idx: int
    level: float


@dataclass(frozen=True, slots=True)
class SfpEvent:
    idx: int
    pivot_len: int
    bearish: Pivot | None
    bullish: Pivot | None
    opposite_level: float | None  # 信号柱收盘后最近的对侧活跃价位

    @property
    def direction(self) -> int:
        return int(self.bullish is not None) - int(self.bearish is not None)

    @property
    def target(self) -> float | None:
        if not self.direction:
            return None  # 双向仅保留原始证据
        return (self.bullish or self.bearish).level


def _scan(bars, pivot_len: int) -> Iterator[SfpEvent | None]:
    """按有效柱位置扫描。只在右侧第 L 根收盘后确认居中拐点。"""
    if pivot_len < 1:
        raise ValueError("拐点周期必须为正")
    highs, lows = [], []
    for i, bar in enumerate(bars):
        top, bottom = max(bar.open, bar.close), min(bar.open, bar.close)
        # 实体越过的价位也要注销，但不能作为插针目标。
        bear = bull = None
        kept_highs, kept_lows = [], []
        for p in highs:
            if bar.high <= p.level:
                kept_highs.append(p)
            elif top < p.level and (bear is None or p.level < bear.level):
                bear = p
        for p in lows:
            if bar.low >= p.level:
                kept_lows.append(p)
            elif bottom > p.level and (bull is None or p.level > bull.level):
                bull = p
        highs, lows = kept_highs, kept_lows

        j = i - pivot_len
        if j >= pivot_len:
            center = bars[j]
            neighbors = bars[j-pivot_len:j] + bars[j+1:i+1]
            if all(center.high > b.high for b in neighbors):
                highs.append(Pivot(j, i, center.high))
            if all(center.low < b.low for b in neighbors):
                lows.append(Pivot(j, i, center.low))
        if bear or bull:
            opposite = None
            if bear and not bull:
                opposite = max((p.level for p in lows), default=None)
            elif bull and not bear:
                opposite = min((p.level for p in highs), default=None)
            yield SfpEvent(i, pivot_len, bear, bull, opposite)
        else:
            yield None


def detect_sfp(bars, pivot_len: int = 5) -> Iterator[SfpEvent]:
    return (event for event in _scan(bars, pivot_len) if event is not None)


def candidate_windows(bars, start_ms: int, end_ms: int) -> dict[int, dict[int, SfpEvent]]:
    """左闭右开。预热参与拐点计算，窗口按开盘毫秒去重，保留各周期及双向事件。"""
    closed = [b for b in bars if b.close_ms < end_ms]
    windows = {}
    for length in PIVOT_LENGTHS:
        for event in detect_sfp(closed, length):
            ts = closed[event.idx].open_ms
            if ts >= start_ms:
                windows.setdefault(ts, {})[length] = event
    return dict(sorted(windows.items()))


@dataclass(frozen=True, slots=True)
class RejectionZone:
    event: SfpEvent
    tip: float
    display_width: float | None

    @property
    def failure_direction(self) -> int:
        return -self.event.direction


class ZoneState(NamedTuple):
    idx: int
    active: tuple[RejectionZone, ...]
    failed: tuple[RejectionZone, ...]  # 失效方向为原事件方向的反向


def rejection_zones(bars, pivot_len: int = 5, atr14=None) -> Iterator[ZoneState]:
    """每柱收盘快照。次柱起检查 12 根，宽度仅供记录，不参与击穿判定。"""
    active = []
    for i, event in enumerate(_scan(bars, pivot_len)):
        bar = bars[i]
        kept, failed = [], []
        for zone in active:
            if zone.event.direction * (bar.close - zone.tip) < 0:
                failed.append(zone)
            elif i - zone.event.idx < 12:
                kept.append(zone)
        if event and event.direction:
            width = None
            if atr14 is not None and i >= 19:
                avg = math.fsum(atr14[i-19:i+1]) / 20
                if math.isfinite(avg):
                    width = 0.25 * avg
            tip = bar.high if event.direction < 0 else bar.low
            kept.append(RejectionZone(event, tip, width))
        active = kept
        yield ZoneState(i, tuple(active), tuple(failed))


class Bar5m(NamedTuple):
    bar_4h_ms: int
    open_time: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    taker_buy_base_volume: float
    close_time: int


def validate_window(ts: int, rows: Sequence[Bar5m]) -> None:
    if len(rows) != 48:
        raise ValueError(f"{ts} 窗口应有 48 根，实有 {len(rows)} 根")
    for i, row in enumerate(rows):
        start = ts + i * M5
        if (row.bar_4h_ms, row.open_time, row.close_time) != (ts, start, start + M5 - 1):
            raise ValueError(f"{ts} 第 {i+1} 根时间错位")
        if (not all(math.isfinite(x) and x >= 0 for x in row[2:8])
                or row.taker_buy_base_volume > row.volume + 1e-12
                or not row.low <= min(row.open, row.close) <= max(row.open, row.close) <= row.high):
            raise ValueError(f"{ts} 第 {i+1} 根行情数值非法")


@dataclass(frozen=True, slots=True)
class VolumeEvidence:
    rel_trap_vol: float
    signed_rel_trap_vol: float
    causal_pct_rank: float | None

    def accepts(self, vol_mode: str, vol_mult: float) -> bool:
        if vol_mode == "CAUSAL_PCT_RANK":
            return self.causal_pct_rank is not None and self.causal_pct_rank >= 0.50
        if vol_mode == "SIGNED_VOL":
            return self.signed_rel_trap_vol >= vol_mult
        if vol_mode == "TAKER":
            return self.rel_trap_vol >= vol_mult
        raise ValueError(f"未知量能模式 {vol_mode}")


class VolumeHistory:
    """每个原始事件按时间仅评估一次，各门槛共用结果。子柱量包含未越过目标价的成交。"""

    def __init__(self):
        self.history = defaultdict(lambda: deque(maxlen=100))
        self.warmup_losses = defaultdict(int)
        self._last_idx = {}

    def evaluate(self, market: str, symbol: str, bars, event: SfpEvent,
                 rows: Sequence[Bar5m], *, anomaly_quarantined: bool) -> VolumeEvidence | None:
        i, level = event.idx, event.target
        validate_window(bars[i].open_ms, rows)
        if bars[i].close_ms != rows[-1].close_time:
            raise ValueError("信号柱与 5m 窗口收盘时间不符")
        if level is None or anomaly_quarantined or i < 19:
            return None
        volumes = [b.volume for b in bars[i-19:i+1]]
        if not all(math.isfinite(v) for v in volumes):
            return None
        try:
            avg = math.fsum(volumes) / 20
        except OverflowError:
            return None
        if not math.isfinite(avg) or avg <= 0:
            return None
        if event.direction < 0:
            pierced = [r for r in rows if r.high > level]
            trapped = math.fsum(r.taker_buy_base_volume for r in pierced)
            signed = math.fsum(r.volume for r in pierced if r.close > r.open)
        else:
            pierced = [r for r in rows if r.low < level]
            trapped = math.fsum(max(0., r.volume - r.taker_buy_base_volume) for r in pierced)
            signed = math.fsum(r.volume for r in pierced if r.close < r.open)
        rel = trapped / avg
        signed_rel = signed / avg
        if not math.isfinite(rel) or not math.isfinite(signed_rel):
            return None
        key = market, symbol, event.direction, event.pivot_len
        if i <= self._last_idx.get(key, -1):
            raise ValueError("同组量能事件必须严格递增，每个事件仅可入队一次")
        q = self.history[key]
        rank = None
        if len(q) == q.maxlen:
            rank = sum(x < rel for x in q) / len(q)
        else:
            self.warmup_losses[key] += 1
        q.append(rel)
        self._last_idx[key] = i
        return VolumeEvidence(rel, signed_rel, rank)
