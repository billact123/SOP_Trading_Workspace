"""1:1 复刻 Pine Script v5 与 C# 回测引擎的技术指标计算模块（零未来函数）。"""

from __future__ import annotations

import math
from typing import List, Sequence

from bot.core.models import Bar


def calc_sma(src: Sequence[float], length: int) -> List[float]:
    """简单移动平均 SMA（与 Pine ta.sma 完全一致）。"""
    n = len(src)
    res = [math.nan] * n
    if length <= 0 or n < length:
        return res
    s = 0.0
    for i in range(n):
        s += src[i]
        if i >= length:
            s -= src[i - length]
        if i >= length - 1:
            res[i] = s / length
    return res


def calc_ema(src: Sequence[float], length: int) -> List[float]:
    """指数移动平均 EMA（前 length 根 SMA 起步，与 Pine ta.ema 完全一致）。"""
    n = len(src)
    res = [math.nan] * n
    if length <= 0 or n < length:
        return res
    prev = sum(src[:length]) / length
    res[length - 1] = prev
    alpha = 2.0 / (length + 1.0)
    for i in range(length, n):
        prev = alpha * src[i] + (1.0 - alpha) * prev
        res[i] = prev
    return res


def calc_atr(bars: Sequence[Bar], length: int = 14) -> List[float]:
    """Wilder RMA 平均真实波幅 ATR（与 Pine ta.atr 完全一致）。"""
    n = len(bars)
    res = [math.nan] * n
    if n == 0 or length <= 0:
        return res
    tr = [0.0] * n
    tr[0] = bars[0].high - bars[0].low
    for i in range(1, n):
        tr[i] = max(
            bars[i].high - bars[i].low,
            abs(bars[i].high - bars[i - 1].close),
            abs(bars[i].low - bars[i - 1].close),
        )
    if n < length:
        return res
    rma = sum(tr[:length]) / length
    res[length - 1] = rma
    for i in range(length, n):
        rma = (rma * (length - 1) + tr[i]) / length
        res[i] = rma
    return res


def calc_rsi(src: Sequence[float], length: int) -> List[float]:
    """Wilder RMA 相对强弱指数 RSI（与 Pine ta.rsi 完全一致）。"""
    n = len(src)
    res = [math.nan] * n
    if length <= 0 or n <= length:
        return res
    ag = 0.0
    al = 0.0
    for i in range(1, length + 1):
        d = src[i] - src[i - 1]
        if d > 0.0:
            ag += d
        else:
            al += -d
    ag /= length
    al /= length
    if al == 0.0:
        res[length] = 100.0
    elif ag == 0.0:
        res[length] = 0.0
    else:
        res[length] = 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(length + 1, n):
        d = src[i] - src[i - 1]
        ag = (ag * (length - 1) + (d if d > 0.0 else 0.0)) / length
        al = (al * (length - 1) + (-d if d < 0.0 else 0.0)) / length
        if al == 0.0:
            res[i] = 100.0
        elif ag == 0.0:
            res[i] = 0.0
        else:
            res[i] = 100.0 - 100.0 / (1.0 + ag / al)
    return res


def calc_highest_prev(high: Sequence[float], length: int) -> List[float]:
    """前 length 根 K 线最高价（不含当前 K 线，与 Pine ta.highest(high, length)[1] 一致）。"""
    n = len(high)
    res = [math.nan] * n
    for i in range(length, n):
        res[i] = max(high[i - length : i])
    return res


def align_by_date(
    target_bars: Sequence[Bar],
    src_bars: Sequence[Bar],
    src_vals: Sequence[float],
) -> List[float]:
    """零未来函数按日期对齐：仅使用 src_date <= target_date 的最新已收盘值。"""
    n = len(target_bars)
    res = [math.nan] * n
    j = -1
    m = len(src_bars)
    for i in range(n):
        td = target_bars[i].date_str
        while j + 1 < m and src_bars[j + 1].date_str <= td:
            j += 1
        if j >= 0:
            res[i] = src_vals[j]
    return res
