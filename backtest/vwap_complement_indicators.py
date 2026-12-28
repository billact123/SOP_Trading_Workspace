"""离线日线与 4H 收盘指标。每份原始行情独立建缓存，不共享截断前后的状态。"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cached_property
from typing import NamedTuple

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

if __package__:
    from . import run_dir3_cta_cert as d
else:
    import run_dir3_cta_cert as d


class Bar(NamedTuple):
    high: float
    low: float
    close: float
    volume: float
    year: int
    month: int
    week: tuple[int, int] | None

    @property
    def tp(self):
        return (self.high + self.low + self.close) / 3


def _bar(raw, market):
    if market == "US":
        return Bar(raw["high"], raw["low"], raw["close"], raw["volume"],
                   raw["year"], raw["month"], None)
    dt = datetime.fromtimestamp(raw.open_ms / 1000, timezone.utc)
    return Bar(raw.high, raw.low, raw.close, raw.volume, dt.year, dt.month, dt.isocalendar()[:2])


def _volume(v):
    return v if math.isfinite(v) and v > 0 else 0.0


class Anchor(NamedTuple):
    anchor_id: int = -1
    start_idx: int = -1
    confirm_idx: int = -1
    direction: int = 0
    vol_bars: int = 0
    volume: float = 0.0
    vwap: float = math.nan
    sigma: float = math.nan

    def ready(self, close, atr, min_warmup):
        return (self.anchor_id >= 0 and self.vol_bars >= min_warmup
                and close > 0 and math.isfinite(atr) and atr > 0 and self.sigma > .25 * atr)


@dataclass
class _Moments:
    volume: float = 0.0
    mean: float = 0.0
    m2: float = 0.0
    count: int = 0

    def add(self, bar):
        v = _volume(bar.volume)
        if v:
            self.volume += v
            tp = bar.tp
            delta = tp - self.mean
            self.mean += v / self.volume * delta
            self.m2 += v * delta * (tp - self.mean)
            self.count += 1


def _anchors(bars, period, swing_len):
    anchor_id = -1
    direction = 0
    previous = None
    for i, b in enumerate(bars):
        reset = False
        if period == "SWING":
            if i >= swing_len - 1:
                # 从新到旧扫描，并列时 max/min 均保留最近一柱。
                window = range(i, i - swing_len, -1)
                hi = max(window, key=lambda j: bars[j].high)
                lo = min(window, key=lambda j: bars[j].low)
                candidate = int(i == hi) - int(i == lo)
                if candidate and candidate != direction:
                    direction = candidate
                    start = lo if direction == 1 else hi
                    reset = True
        else:
            key = (b.year, b.month)
            if period == "QUARTER":
                key = b.year, (b.month - 1) // 3
            elif period == "WEEK":
                key = b.week
            if previous != key:
                start, previous, reset = i, key, True
        if reset:
            anchor_id += 1
            confirm = i
            state = _Moments()
            # 只重建当前确认柱的累计状态，之前交付的快照不变。
            for j in range(start, i):
                state.add(bars[j])
        if anchor_id < 0:
            yield Anchor()
            continue
        state.add(b)
        yield Anchor(anchor_id, start, confirm, direction, state.count, state.volume,
                     state.mean if state.volume else math.nan,
                     math.sqrt(max(0., state.m2 / state.volume)) if state.volume else math.nan)


def band_cross(prev, cur, prev_close, close, prev_atr, atr, *, min_warmup, k=2.0):
    """仅返回偏离带回归方向，市场限制及订单护栏由调用方检查。"""
    if (prev.anchor_id != cur.anchor_id or not prev.ready(prev_close, prev_atr, min_warmup)
            or not cur.ready(close, atr, min_warmup)):
        return 0
    if prev_close < prev.vwap - k * prev.sigma and cur.vwap - k * cur.sigma <= close < cur.vwap:
        return 1
    if prev_close > prev.vwap + k * prev.sigma and cur.vwap < close <= cur.vwap + k * cur.sigma:
        return -1
    return 0


def _rolling_poc(bars, length, bins):
    """逐窗独立分箱。分批向量化，按时间顺序累加，精确并列才比较距离。"""
    result = np.full(len(bars), np.nan)
    if len(bars) < length:
        return tuple(result.tolist())
    windows = [sliding_window_view(np.asarray(col, dtype=float), length) for col in (
        [b.low for b in bars], [b.high for b in bars], [b.close for b in bars],
        [_volume(b.volume) for b in bars])]
    for offset in range(0, len(windows[0]), 512):
        low, high, close, v = (w[offset:offset + 512] for w in windows)
        left = np.where(v > 0, low, np.inf).min(axis=1)
        right = np.where(v > 0, high, -np.inf).max(axis=1)
        rows = np.flatnonzero(right > left)
        if not len(rows):
            continue
        tp = (high[rows, -1] + low[rows, -1] + close[rows, -1]) / 3
        left = left[rows, None]
        width = (right[rows, None] - left) / bins
        edges = left + width * np.arange(bins + 1)
        centers = left + width * (np.arange(bins) + .5)
        totals = np.zeros_like(centers)
        for j in range(length):
            lo, hi, vol = low[rows, j, None], high[rows, j, None], v[rows, j, None]
            overlap = np.minimum(hi, edges[:, 1:]) - np.maximum(lo, edges[:, :-1])
            fraction = np.maximum(0., overlap) / np.where(hi > lo, hi - lo, 1.)
            totals += vol * fraction
            flat = np.flatnonzero((hi == lo) & (vol > 0))
            if len(flat):
                index = np.floor((close[rows[flat], j] - left[flat, 0]) / width[flat, 0])
                totals[flat, index.clip(0, bins - 1).astype(int)] += vol[flat, 0]
        tied = totals == totals.max(axis=1, keepdims=True)
        best = np.where(tied, abs(centers - tp[:, None]), np.inf).argmin(axis=1)
        result[offset + rows + length - 1] = centers[np.arange(len(rows)), best]
    return tuple(result.tolist())


class LiquidityVoid(NamedTuple):
    z_vol: tuple[float, ...]
    z_ret: tuple[float, ...]
    vol_floored_count: int

    def feature(self, i, side):
        vol, ret = self.z_vol[i], side * self.z_ret[i]
        if not (math.isfinite(vol) and math.isfinite(ret)):
            return "WARMUP_NA", math.nan
        value = ret if vol <= -.5 else 0.
        if value >= 1.5:
            return "LV_SAME", value
        if value <= -1.5:
            return "LV_OPPOSITE", value
        return "LV_NONE", value


def _z60(values):
    out = np.full(len(values), np.nan)
    if len(values) >= 60:
        windows = sliding_window_view(values, 60)
        std = windows.std(axis=1, ddof=0)
        np.divide(values[59:] - windows.mean(axis=1), std, out=out[59:], where=std > 1e-12)
    return tuple(out.tolist())


def liquidity_void(bars):
    volume = np.array([_volume(b.volume) for b in bars], dtype=float)
    count = int(np.count_nonzero(volume < 1e-12))
    volume = np.maximum(volume, 1e-12)
    vs = np.full(len(bars), np.nan)
    if len(bars) >= 30:
        vs[29:] = np.log(volume[29:]) - np.log(sliding_window_view(volume, 30).mean(axis=1))
    close = np.array([b.close for b in bars], dtype=float)
    ret = np.full(len(bars), np.nan)
    valid = (close[1:] > 0) & (close[:-1] > 0)
    ret[1:][valid] = np.log(close[1:][valid] / close[:-1][valid])
    return LiquidityVoid(_z60(vs), _z60(ret), count)


def wilder_rsi(values):
    out = [math.nan] * len(values)
    up = down = 0.
    for i in range(1, len(values)):
        delta = values[i] - values[i-1]
        u, v = max(0., delta), max(0., -delta)
        if i <= 14:
            up += u
            down += v
            if i < 14:
                continue
            up /= 14
            down /= 14
        else:
            up = (13 * up + u) / 14
            down = (13 * down + v) / 14
        if down == 0:
            out[i] = 50. if up == 0 else 100.
        else:
            out[i] = 100 - 100 / (1 + up / down)
    return tuple(out)


class SmartMoney(NamedTuple):
    pvi: tuple[float, ...]
    nvi: tuple[float, ...]
    srsi: tuple[float, ...]
    drsi: tuple[float, ...]
    sm_diff: tuple[float, ...]
    sm_ratio: tuple[float, ...]

    def feature(self, i, side):
        value = side * self.sm_diff[i]
        if not math.isfinite(value):
            return "WARMUP_NA", math.nan, math.nan
        label = "SM_ALIGNED" if value >= .10 else "SM_ADVERSE" if value <= -.10 else "SM_NEUTRAL"
        return label, value, side * math.log(self.sm_ratio[i])


def smart_money(bars):
    pvi, nvi = [], []
    p = n = 1000.
    for i, b in enumerate(bars):
        v = _volume(b.volume)
        if i and b.close > 0 and bars[i-1].close > 0:
            ratio = b.close / bars[i-1].close
            if v > last_v:
                p = max(1e-6, p * ratio)
            elif v < last_v:
                n = max(1e-6, n * ratio)
        pvi.append(p)
        nvi.append(n)
        last_v = v
    # 缩量侧 NVI 对应聪明钱，放量侧 PVI 对应对照侧。
    srsi, drsi = wilder_rsi(nvi), wilder_rsi(pvi)
    return SmartMoney(tuple(pvi), tuple(nvi), srsi, drsi,
                      tuple((s - r) / 100 for s, r in zip(srsi, drsi)),
                      tuple((s + 10) / (r + 10) for s, r in zip(srsi, drsi)))


class NarrowRange(NamedTuple):
    nr7: tuple[bool | None, ...]
    nr7_in_3: tuple[bool | None, ...]
    zero_range_count: int
    tie_count: int


def narrow_range(bars):
    ranges = [b.high - b.low for b in bars]
    nr7, recent = [None] * len(bars), [None] * len(bars)
    zeros = ties = 0
    for i in range(6, len(bars)):
        prior = min(ranges[i-6:i])
        zeros += int(ranges[i] <= 0)
        ties += int(ranges[i] == prior)
        nr7[i] = 0 < ranges[i] < prior
        if i >= 8:
            recent[i] = any(nr7[i-2:i+1])
    return NarrowRange(tuple(nr7), tuple(recent), zeros, ties)


class Indicators:
    """一个实例只对应一个市场、标的及不可变行情快照，截断重建须新建实例。"""

    def __init__(self, market, symbol, raw_bars):
        if market not in ("US", "CR"):
            raise ValueError(market)
        self.market, self.symbol = market, symbol
        self.bars = tuple(_bar(b, market) for b in raw_bars)
        self._anchors = {}
        self._poc = {}

    def anchors(self, period, swing_len=None):
        allowed = ("MONTH", "QUARTER") if self.market == "US" else ("MONTH", "WEEK")
        if period == "SWING":
            if swing_len is None:
                swing_len = 20 if self.market == "US" else 30
            if swing_len < 1:
                raise ValueError(swing_len)
        elif period not in allowed or swing_len is not None:
            raise ValueError((period, swing_len))
        key = period, swing_len
        if key not in self._anchors:
            self._anchors[key] = tuple(_anchors(self.bars, period, swing_len))
        return self._anchors[key]

    def poc(self, poc_len=40, poc_bins=24):
        if poc_len < 1 or poc_bins < 1:
            raise ValueError((poc_len, poc_bins))
        key = poc_len, poc_bins
        if key not in self._poc:
            self._poc[key] = _rolling_poc(self.bars, *key)
        return self._poc[key]

    @cached_property
    def liquidity(self):
        return liquidity_void(self.bars)

    @cached_property
    def money(self):
        return smart_money(self.bars)

    @cached_property
    def narrow(self):
        return narrow_range(self.bars)


@dataclass
class PointFigure:
    """输入为格数。单股用对数格，广度用线性格，反转均需三格。"""

    b_min: int | None = None
    b_max: int | None = None
    col: int | None = None
    col_ext: int | None = None
    prev_x_top: int | None = None
    prev_o_bot: int | None = None
    bullish: bool | None = None

    def update(self, grid):
        up, dn = math.floor(grid), math.ceil(grid)
        if self.b_min is None:
            self.b_min = self.b_max = up
        elif self.col is None:
            if up >= self.b_min + 3 and up - self.b_min >= self.b_max - dn:
                self.col, self.col_ext = 1, up
            elif dn <= self.b_max - 3:
                self.col, self.col_ext = -1, dn
            else:
                self.b_max = max(self.b_max, up)
                self.b_min = min(self.b_min, dn)
        elif self.col == 1:
            if up > self.col_ext:
                self.col_ext = up
            elif dn <= self.col_ext - 3:
                self.prev_x_top = self.col_ext
                self.col, self.col_ext = -1, dn
        else:
            if dn < self.col_ext:
                self.col_ext = dn
            elif up >= self.col_ext + 3:
                self.prev_o_bot = self.col_ext
                self.col, self.col_ext = 1, up
        if self.col == 1 and self.prev_x_top is not None and self.col_ext > self.prev_x_top:
            self.bullish = True
        if self.col == -1 and self.prev_o_bot is not None and self.col_ext < self.prev_o_bot:
            self.bullish = False
        return self.bullish


def stock_bullish(closes):
    state = PointFigure()
    delta = math.log(1.0108)
    return tuple(state.update(math.log(c) / delta) if math.isfinite(c) and c > 0 else None
                 for c in closes)


class BpiDay(NamedTuple):
    date: str
    valid_count: int
    raw_bpi: float
    bpi_col: int | None
    last_o_min_raw: float | None
    turn_age: int | None
    group: str


def _bpi_group(i, qqq, raw, col, last_o_min, age):
    if not math.isfinite(raw[i]):
        return "WARMUP_NA"
    if col == 1 and last_o_min is not None and last_o_min <= 30 and age is not None and age <= 5:
        return "BPI_PANIC_TURN"
    if i >= 19 and qqq[i] >= max(qqq[i-19:i+1]):
        peak = max(x for x in raw[i-19:i+1] if math.isfinite(x))
        if peak >= 70 and (raw[i] <= peak - 6 or col == -1):
            return "BPI_TOP_DIV"
    if raw[i] <= 30:
        return "BPI_LOW_30"
    if raw[i] >= 70:
        return "BPI_HIGH_70"
    return "BPI_MID"


def bpi_days(dates, qqq, counts):
    """counts 按 QQQ 交易日给出（看涨股数，有效股数）。无效日不推进点数图。"""
    state = PointFigure()
    last_o_min = age = None
    raw, days = [], []
    for i, (ds, (bulls, valid)) in enumerate(zip(dates, counts, strict=True)):
        value = 100. * bulls / valid if valid >= 10 else math.nan
        raw.append(value)
        if valid >= 10:
            prev = state.col
            state.update(value / 2.)
            if prev == -1 and state.col == 1:
                age = 0
            elif age is not None:
                age += 1
            if state.col == -1:
                last_o_min = value if prev != -1 else min(last_o_min, value)
        group = _bpi_group(i, qqq, raw, state.col, last_o_min, age)
        days.append(BpiDay(ds, valid, value, state.col, last_o_min, age, group))
    return tuple(days)


class Breadth:
    """每次加载或截断后单独构造。两个池共用本次输入的单股全历史点数图。"""

    def __init__(self, data, market="US"):
        if market not in ("US", "CR"):
            raise ValueError(market)
        self.skipped_reason = "us_only_breadth" if market == "CR" else None
        self._pools = {}
        self._states = {}
        self._days = {}
        if not self.skipped_reason:
            self._qqq = data["QQQUSDT"]
            self._pools = d.ref.make_us_pools(data)

    def history(self, pool="PIT_TOP30_27Y"):
        if self.skipped_reason:
            return ()
        if pool not in ("PIT_TOP30_27Y", "Q4_NEW34"):
            raise ValueError(pool)
        if pool not in self._days:
            symbols = [u for u in self._pools[pool] if u.symbol != "QQQUSDT"
                       and u.cat not in ("etf_inv", "etf_pos")]
            for u in symbols:
                if u.symbol not in self._states:
                    self._states[u.symbol] = stock_bullish(u.close)
            dates = [b["date"] for b in self._qqq.bars]
            self._days[pool] = bpi_days(dates, self._qqq.close, self._counts(symbols, pool))
        return self._days[pool]

    def _counts(self, symbols, pool):
        year = None
        members = symbols
        for b in self._qqq.bars:
            ds = b["date"]
            if pool == "PIT_TOP30_27Y" and b["year"] != year:
                year = b["year"]
                allowed = d.pit_top30(symbols, ds)
                members = [u for u in symbols if u.symbol in allowed]
            bulls = valid = 0
            for u in members:
                i = u.by_date.get(ds)
                if i is not None:
                    flag = self._states[u.symbol][i]
                    if flag is not None:
                        valid += 1
                        bulls += int(flag)
            yield bulls, valid

    def at_entry(self, entry_date, pool="PIT_TOP30_27Y"):
        """返回信号日和信号日前一交易日的快照，绝不回填缺失日。"""
        if self.skipped_reason:
            return None, None
        i = self._qqq.by_date[entry_date]
        days = self.history(pool)
        return days[i-1] if i >= 1 else None, days[i-2] if i >= 2 else None
