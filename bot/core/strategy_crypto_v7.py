"""SOP_Crypto_v7（V7_VOL12_NOWKND）4H 多空双引擎策略内核与 1:1 历史对账引擎。

冻结认证规则（严格零未来函数）：
- 死锁核心 6 主流币 U 本位永续：BTC/ETH/SOL/BNB/LINK/SUI，全局 3 槽上限，同币单仓；
- 已收盘 UTC 4H K 线 + 严格因果已收盘 UTC 日线（day_key < bar_day_key）；
- 屏蔽 UTC 周六/周日新开仓（信号柱与次根开盘柱均不得落入 UTC 周末），同币信号冷却 4 根 4H（16h）；
- 引擎 1（V6 + 日线 ADX14 >= 25）：BB(20, 1.8σ) 展开 >= 1.6*ATR、实体 <= 2.2*ATR、日线顺势 + 4H EMA200 顺势 + RSI7 回勾，SL = 2.0*ATR，TP = 1.15R；
- 引擎 2（DC40 放量突破）：Vol >= 1.2*SMA20(Vol)、日线顺势 + 4H EMA200 顺势、突破前 40 根高/低点，SL = 2.0*ATR，每 4H 收盘 3.5*ATR 追踪移损；
- 多候选按方向性 RS63（多头 +RS63 / 空头 -RS63）降序排槽；止损距护栏 0.5*ATR <= dist <= 5.0*ATR。
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from bot.core.models import ContractSpec, OrderPlan, PositionRecord, SignalCandidate, TrailingUpdatePlan
from bot.core.portfolio import floor_to_step


@dataclass
class Bar4H:
    """标准 UTC 4H K 线结构。"""

    open_time_ms: int
    close_time_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    utc_key: int
    date_str: str
    is_weekend_utc: bool


@dataclass
class CryptoEvalResult:
    """单次 4H 收盘扫描总输出。"""

    bar_open_ms: int
    bar_time_utc: str
    is_weekend_blocked: bool
    trailing_updates: List[TrailingUpdatePlan] = field(default_factory=list)
    new_candidates: List[SignalCandidate] = field(default_factory=list)
    raw_signal_symbols: List[str] = field(default_factory=list)
    diagnostics: Dict[str, str] = field(default_factory=dict)
    peak_updates: Dict[str, float] = field(default_factory=dict)
    btc_daily_atr_pct: float = math.nan
    btc_daily_date: str = ""


def make_bar_4h(open_ms: int, close_ms: int, o: float, h: float, l: float, c: float, v: float) -> Bar4H:
    dt = datetime.fromtimestamp(open_ms / 1000.0, tz=timezone.utc)
    return Bar4H(
        open_time_ms=open_ms,
        close_time_ms=close_ms,
        open=o,
        high=h,
        low=l,
        close=c,
        volume=v,
        utc_key=dt.year * 10000 + dt.month * 100 + dt.day,
        date_str=dt.strftime("%Y-%m-%d"),
        is_weekend_utc=(dt.weekday() >= 5),
    )


def _sma(arr: List[float], length: int) -> List[float]:
    n = len(arr)
    out = [math.nan] * n
    s = 0.0
    vc = 0
    for i, x in enumerate(arr):
        if not math.isnan(x):
            s += x
            vc += 1
        else:
            s = 0.0
            vc = 0
            continue
        if i >= length and not math.isnan(arr[i - length]):
            s -= arr[i - length]
        if vc >= length:
            out[i] = s / length
    return out


def _ema(arr: List[float], length: int) -> List[float]:
    n = len(arr)
    out = [math.nan] * n
    k = 2.0 / (length + 1.0)
    s = 0.0
    c = 0
    seeded = False
    for i, x in enumerate(arr):
        if math.isnan(x):
            s = 0.0
            c = 0
            seeded = False
            continue
        if not seeded:
            s += x
            c += 1
            if c == length:
                out[i] = s / length
                seeded = True
        else:
            out[i] = k * x + (1.0 - k) * out[i - 1]
    return out


def _rma(arr: List[float], length: int) -> List[float]:
    n = len(arr)
    out = [math.nan] * n
    s = 0.0
    c = 0
    seeded = False
    for i, x in enumerate(arr):
        if math.isnan(x):
            s = 0.0
            c = 0
            seeded = False
            continue
        if not seeded:
            s += x
            c += 1
            if c == length:
                out[i] = s / length
                seeded = True
        else:
            out[i] = (out[i - 1] * (length - 1) + x) / length
    return out


def _stdev_pop(arr: List[float], length: int) -> List[float]:
    n = len(arr)
    out = [math.nan] * n
    for i in range(length - 1, n):
        s = 0.0
        ok = True
        for j in range(i - length + 1, i + 1):
            v = arr[j]
            if math.isnan(v):
                ok = False
                break
            s += v
        if not ok:
            continue
        m = s / length
        sq = 0.0
        for j in range(i - length + 1, i + 1):
            d = arr[j] - m
            sq += d * d
        out[i] = math.sqrt(sq / length)
    return out


def _atr(bars: List[Bar4H], length: int) -> List[float]:
    n = len(bars)
    tr = [0.0] * n
    for i in range(n):
        if i == 0:
            tr[i] = bars[i].high - bars[i].low
        else:
            pc = bars[i - 1].close
            tr[i] = max(bars[i].high - bars[i].low, abs(bars[i].high - pc), abs(bars[i].low - pc))
    return _rma(tr, length)


def _adx(bars: List[Bar4H], length: int) -> List[float]:
    n = len(bars)
    tr = [0.0] * n
    dm_p = [0.0] * n
    dm_m = [0.0] * n
    for i in range(n):
        if i == 0:
            tr[i] = bars[i].high - bars[i].low
            continue
        pc = bars[i - 1].close
        tr[i] = max(bars[i].high - bars[i].low, abs(bars[i].high - pc), abs(bars[i].low - pc))
        up = bars[i].high - bars[i - 1].high
        dn = bars[i - 1].low - bars[i].low
        dm_p[i] = up if (up > dn and up > 0.0) else 0.0
        dm_m[i] = dn if (dn > up and dn > 0.0) else 0.0
    atr = _rma(tr, length)
    sm_p = _rma(dm_p, length)
    sm_m = _rma(dm_m, length)
    dx = [math.nan] * n
    for i in range(n):
        if not math.isnan(atr[i]) and atr[i] > 0.0 and not math.isnan(sm_p[i]) and not math.isnan(sm_m[i]):
            pdi = 100.0 * sm_p[i] / atr[i]
            mdi = 100.0 * sm_m[i] / atr[i]
            s = pdi + mdi
            dx[i] = (100.0 * abs(pdi - mdi) / s) if s > 0.0 else 0.0
    return _rma(dx, length)


def _rsi(closes: List[float], length: int) -> List[float]:
    n = len(closes)
    g = [0.0] * n
    l = [0.0] * n
    for i in range(1, n):
        d = closes[i] - closes[i - 1]
        g[i] = d if d > 0.0 else 0.0
        l[i] = -d if d < 0.0 else 0.0
    ag = _rma(g, length)
    al = _rma(l, length)
    out = [math.nan] * n
    for i in range(n):
        if not math.isnan(ag[i]) and not math.isnan(al[i]):
            if al[i] == 0.0:
                out[i] = 50.0 if ag[i] == 0.0 else 100.0
            else:
                out[i] = 100.0 - 100.0 / (1.0 + ag[i] / al[i])
    return out


def _highest_prev(arr: List[float], length: int) -> List[float]:
    n = len(arr)
    out = [math.nan] * n
    for i in range(length, n):
        out[i] = max(arr[i - length : i])
    return out


def _lowest_prev(arr: List[float], length: int) -> List[float]:
    n = len(arr)
    out = [math.nan] * n
    for i in range(length, n):
        out[i] = min(arr[i - length : i])
    return out


def aggregate_utc_daily(bars_4h: List[Bar4H]) -> List[Bar4H]:
    """将 4H K 线按 UTC 自然日聚合为日线（保持与 C# 回测引擎 100% 一致）。"""
    out: List[Bar4H] = []
    cur_d = -1
    acc: Optional[Bar4H] = None
    for b in bars_4h:
        dk = b.utc_key
        if cur_d != -1 and dk != cur_d and acc is not None:
            out.append(acc)
        if dk != cur_d or acc is None:
            acc = Bar4H(
                open_time_ms=b.open_time_ms,
                close_time_ms=b.close_time_ms,
                open=b.open,
                high=b.high,
                low=b.low,
                close=b.close,
                volume=b.volume,
                utc_key=dk,
                date_str=b.date_str,
                is_weekend_utc=b.is_weekend_utc,
            )
            cur_d = dk
        else:
            if b.high > acc.high:
                acc.high = b.high
            if b.low < acc.low:
                acc.low = b.low
            acc.close = b.close
            acc.close_time_ms = b.close_time_ms
            acc.volume += b.volume
    if acc is not None:
        out.append(acc)
    return out


class CoinPrecomputed:
    """单币种 4H + 严格因果已收盘 UTC 日线指标预计算容器。"""

    def __init__(
        self,
        sym: str,
        bars_4h: List[Bar4H],
        btc_1d: List[Bar4H],
        bb_len: int = 20,
        rsi_len: int = 7,
        dc_len: int = 40,
    ) -> None:
        self.sym = sym
        self.b4h = bars_4h
        self.b1d = aggregate_utc_daily(bars_4h)
        m = len(self.b1d)
        dc = [b.close for b in self.b1d]
        d_e10 = _ema(dc, 10)
        d_e34 = _ema(dc, 34)
        d_adx = _adx(self.b1d, 14)

        d_rs63 = [0.0] * m
        btc_by_key = {b.utc_key: idx for idx, b in enumerate(btc_1d)}
        for i in range(63, m):
            my_r = (dc[i] - dc[i - 63]) / dc[i - 63]
            bi = btc_by_key.get(self.b1d[i].utc_key, -1)
            if bi >= 63:
                d_rs63[i] = my_r - (btc_1d[bi].close - btc_1d[bi - 63].close) / btc_1d[bi - 63].close
            else:
                d_rs63[i] = my_r

        n = len(bars_4h)
        hc = [b.close for b in bars_4h]
        hh = [b.high for b in bars_4h]
        hl = [b.low for b in bars_4h]
        hv = [b.volume for b in bars_4h]
        self.idx4h = {b.open_time_ms: i for i, b in enumerate(bars_4h)}
        self.h_e200 = _ema(hc, 200)
        self.h_atr14 = _atr(bars_4h, 14)
        self.h_bb_m = _sma(hc, max(2, int(bb_len)))
        self.h_bb_s = _stdev_pop(hc, max(2, int(bb_len)))
        self.h_rsi7 = _rsi(hc, max(2, int(rsi_len)))
        self.h_vol_sma20 = _sma(hv, 20)
        self.hh40 = _highest_prev(hh, max(2, int(dc_len)))
        self.ll40 = _lowest_prev(hl, max(2, int(dc_len)))

        self.h_day_ready = [False] * n
        self.h_day_bull = [False] * n
        self.h_day_bear = [False] * n
        self.h_day_adx14 = [math.nan] * n
        self.h_rs63 = [0.0] * n
        ptr = -1
        for i in range(n):
            key = bars_4h[i].utc_key
            while ptr + 1 < m and self.b1d[ptr + 1].utc_key < key:
                ptr += 1
            if ptr >= 0:
                self.h_day_adx14[i] = d_adx[ptr]
                self.h_rs63[i] = d_rs63[ptr]
                if not math.isnan(d_e10[ptr]) and not math.isnan(d_e34[ptr]):
                    self.h_day_ready[i] = True
                    self.h_day_bull[i] = dc[ptr] > d_e34[ptr] and d_e10[ptr] > d_e34[ptr]
                    self.h_day_bear[i] = dc[ptr] < d_e34[ptr] and d_e10[ptr] < d_e34[ptr]


class StrategyCryptoV7:
    """SOP_Crypto_v7（V7_VOL12_NOWKND）实盘策略评估器。"""

    def __init__(self, cfg: Optional[Dict] = None) -> None:
        c = cfg or {}
        self.max_slots = int(c.get("max_slots", 3))
        self.cooldown_bars = int(c.get("cooldown_bars", 4))
        self.block_weekend_utc = bool(c.get("block_weekend_utc", True))
        self.bb_len = int(c.get("bb_len", 20))
        self.bb_mult = float(c.get("bb_mult", 1.8))
        self.bb_expand_ratio = float(c.get("bb_expand_ratio", 1.6))
        self.rsi_len = int(c.get("rsi_len", 7))
        self.dc_len = int(c.get("dc_len", 40))
        self.max_body_atr = float(c.get("max_body_atr", 2.2))
        self.daily_adx_min = float(c.get("daily_adx_min", 25.0))
        self.v6_sl_atr = float(c.get("v6_sl_atr", 2.0))
        self.v6_tp_r = float(c.get("v6_tp_r", 1.15))
        self.dc_vol_mult = float(c.get("dc_vol_mult", 1.2))
        self.dc_sl_atr = float(c.get("dc_sl_atr", 2.0))
        self.dc_trail_atr = float(c.get("dc_trail_atr", 3.5))
        self.min_sd_atr = float(c.get("min_sd_atr", 0.5))
        self.max_sd_atr = float(c.get("max_sd_atr", 5.0))

    @property
    def name(self) -> str:
        return "SOP_Crypto_v7"

    def evaluate_4h_close(
        self,
        bars_by_sym: Dict[str, List[Bar4H]],
        cn_names: Dict[str, str],
        active_positions: Dict[str, PositionRecord],
        last_signal_open_ms: Optional[Dict[str, int]] = None,
        benchmark_symbol: str = "BTCUSDT",
    ) -> CryptoEvalResult:
        """在每根 UTC 4H K 线刚收盘后评估：DC 追踪移损 + 新开仓候选（按方向性 RS63 排序）。"""
        btc_bars = bars_by_sym.get(benchmark_symbol) or []
        if len(btc_bars) < 210:
            raise ValueError(f"基准 {benchmark_symbol} 4H K 线不足 ({len(btc_bars)} < 210)")
        btc_1d = aggregate_utc_daily(btc_bars)
        latest_bar = btc_bars[-1]
        btc_atrp, btc_d_str = compute_causal_btc_daily_atr_pct(btc_1d, latest_bar.utc_key)
        bar_open_ms = latest_bar.open_time_ms
        next_open_ms = bar_open_ms + 4 * 3600 * 1000
        next_is_wknd = datetime.fromtimestamp(next_open_ms / 1000.0, tz=timezone.utc).weekday() >= 5
        wknd_blocked = self.block_weekend_utc and (latest_bar.is_weekend_utc or next_is_wknd)
        bar_time_utc = datetime.fromtimestamp(bar_open_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

        res = CryptoEvalResult(
            bar_open_ms=bar_open_ms,
            bar_time_utc=bar_time_utc,
            is_weekend_blocked=wknd_blocked,
            btc_daily_atr_pct=btc_atrp,
            btc_daily_date=btc_d_str,
        )
        last_sig_map = last_signal_open_ms or {}
        four_h_ms = 4 * 3600 * 1000

        raw_cands: List[Tuple[float, SignalCandidate]] = []
        for sym, b4h in bars_by_sym.items():
            if len(b4h) < 50:
                continue
            cd = CoinPrecomputed(sym, b4h, btc_1d, bb_len=self.bb_len, rsi_len=self.rsi_len, dc_len=self.dc_len)
            bi = cd.idx4h.get(bar_open_ms)
            if bi is None or bi < 1:
                continue
            bar = cd.b4h[bi]
            atr = cd.h_atr14[bi]
            cn = cn_names.get(sym, sym)

            # 1) 已持仓管理：DC 引擎双向 3.5*ATR 追踪止损
            pos = active_positions.get(sym)
            if pos is not None:
                if pos.engine == "DC" and not math.isnan(atr) and atr > 0.0:
                    d = 1 if getattr(pos, "direction", 1) >= 0 else -1
                    if d == 1:
                        new_peak = max(pos.peak_fav, bar.high)
                        cand_sl = new_peak - self.dc_trail_atr * atr
                        if cand_sl > pos.cur_sl:
                            res.trailing_updates.append(
                                TrailingUpdatePlan(
                                    symbol=sym,
                                    cn_name=cn,
                                    old_sl=pos.cur_sl,
                                    new_sl=cand_sl,
                                    new_peak_fav=new_peak,
                                    locked_profit=(cand_sl > pos.entry_price),
                                    sl_order_id=pos.sl_order_id,
                                )
                            )
                        elif new_peak > pos.peak_fav:
                            res.peak_updates[sym] = new_peak
                    else:
                        new_peak = min(pos.peak_fav, bar.low)
                        cand_sl = new_peak + self.dc_trail_atr * atr
                        if cand_sl < pos.cur_sl:
                            res.trailing_updates.append(
                                TrailingUpdatePlan(
                                    symbol=sym,
                                    cn_name=cn,
                                    old_sl=pos.cur_sl,
                                    new_sl=cand_sl,
                                    new_peak_fav=new_peak,
                                    locked_profit=(cand_sl < pos.entry_price),
                                    sl_order_id=pos.sl_order_id,
                                )
                            )
                        elif new_peak < pos.peak_fav:
                            res.peak_updates[sym] = new_peak
                continue

            # 2) 新开仓信号检测（周末禁止新开仓 + 冷却检查）
            if wknd_blocked:
                continue
            prev_sig_ms = last_sig_map.get(sym, 0)
            if prev_sig_ms > 0 and (bar_open_ms - prev_sig_ms) < self.cooldown_bars * four_h_ms:
                continue
            if math.isnan(atr) or atr <= 0.0 or math.isnan(cd.h_e200[bi]):
                continue

            direction = 0
            sl = 0.0
            eng = ""
            reason = ""

            # 引擎 1：V6 + 日线 ADX14 >= 25
            if (
                not math.isnan(cd.h_bb_m[bi])
                and not math.isnan(cd.h_bb_s[bi])
                and not math.isnan(cd.h_rsi7[bi])
                and not math.isnan(cd.h_rsi7[bi - 1])
                and abs(bar.close - bar.open) <= self.max_body_atr * atr
                and (self.bb_mult * cd.h_bb_s[bi] / atr) >= self.bb_expand_ratio
                and not math.isnan(cd.h_day_adx14[bi])
                and cd.h_day_adx14[bi] >= self.daily_adx_min
            ):
                t_l = (not cd.h_day_ready[bi]) or cd.h_day_bull[bi]
                t_s = (not cd.h_day_ready[bi]) or cd.h_day_bear[bi]
                lo = cd.h_bb_m[bi] - self.bb_mult * cd.h_bb_s[bi]
                hi = cd.h_bb_m[bi] + self.bb_mult * cd.h_bb_s[bi]
                lo1 = cd.h_bb_m[bi - 1] - self.bb_mult * cd.h_bb_s[bi - 1]
                hi1 = cd.h_bb_m[bi - 1] + self.bb_mult * cd.h_bb_s[bi - 1]
                e_l = (bar.low <= lo or cd.b4h[bi - 1].low <= lo1) and min(cd.h_rsi7[bi], cd.h_rsi7[bi - 1]) <= 30.0
                e_s = (bar.high >= hi or cd.b4h[bi - 1].high >= hi1) and max(cd.h_rsi7[bi], cd.h_rsi7[bi - 1]) >= 70.0
                if t_l and e_l and bar.close > lo and bar.close > bar.open and cd.h_rsi7[bi] > cd.h_rsi7[bi - 1] and bar.close >= cd.h_e200[bi]:
                    direction = 1
                    sl = bar.close - self.v6_sl_atr * atr
                    eng = "V6"
                    reason = f"V6多头回踩(ADX={cd.h_day_adx14[bi]:.1f},RSI7={cd.h_rsi7[bi]:.1f})"
                elif t_s and e_s and bar.close < hi and bar.close < bar.open and cd.h_rsi7[bi] < cd.h_rsi7[bi - 1] and bar.close <= cd.h_e200[bi]:
                    direction = -1
                    sl = bar.close + self.v6_sl_atr * atr
                    eng = "V6"
                    reason = f"V6空头反抽(ADX={cd.h_day_adx14[bi]:.1f},RSI7={cd.h_rsi7[bi]:.1f})"

            # 引擎 2：DC40 放量突破
            if direction == 0 and not math.isnan(cd.hh40[bi]) and not math.isnan(cd.ll40[bi]):
                vol_ok = (not math.isnan(cd.h_vol_sma20[bi])) and cd.h_vol_sma20[bi] > 0 and bar.volume >= self.dc_vol_mult * cd.h_vol_sma20[bi]
                t_l = cd.h_day_ready[bi] and cd.h_day_bull[bi]
                t_s = cd.h_day_ready[bi] and cd.h_day_bear[bi]
                if vol_ok and t_l and bar.close > cd.hh40[bi] and bar.close > cd.h_e200[bi]:
                    direction = 1
                    sl = bar.close - self.dc_sl_atr * atr
                    eng = "DC"
                    reason = f"DC40放量做多({bar.volume/cd.h_vol_sma20[bi]:.2f}x)"
                elif vol_ok and t_s and bar.close < cd.ll40[bi] and bar.close < cd.h_e200[bi]:
                    direction = -1
                    sl = bar.close + self.dc_sl_atr * atr
                    eng = "DC"
                    reason = f"DC40放量做空({bar.volume/cd.h_vol_sma20[bi]:.2f}x)"

            if direction != 0:
                score = cd.h_rs63[bi] if direction == 1 else -cd.h_rs63[bi]
                cand = SignalCandidate(
                    signal_date=bar_time_utc,
                    symbol=sym,
                    cn_name=cn,
                    category="crypto_core",
                    engine=eng,
                    signal_close=bar.close,
                    initial_sl=sl,
                    atr14=atr,
                    atr_pct=(atr / bar.close * 100.0) if bar.close > 0 else 0.0,
                    rs63=score,
                    reason=reason,
                    direction=direction,
                )
                raw_cands.append((score, cand))

        raw_cands.sort(key=lambda x: x[0], reverse=True)
        res.raw_signal_symbols = [c.symbol for _, c in raw_cands]
        rem_slots = max(0, self.max_slots - len(active_positions))
        # P1-4: 保留完整已排序候选队列，由执行层在价差/止损距/算仓校验通过后按 rem_slots 动态填满
        res.new_candidates = [c for _, c in raw_cands] if rem_slots > 0 else []
        return res


def compute_causal_btc_daily_atr_pct(btc_1d: List[Bar4H], bar_utc_key: int) -> Tuple[float, str]:
    """严格因果计算最近一根已完全收盘 UTC 日线（utc_key < bar_utc_key）的 BTC ATR14 / Close。"""
    if not btc_1d:
        return math.nan, ""
    atr14 = _atr(btc_1d, 14)
    closed_idx = -1
    for idx, dbar in enumerate(btc_1d):
        if dbar.utc_key < bar_utc_key:
            closed_idx = idx
        else:
            break
    if closed_idx < 0:
        return math.nan, ""
    a_val = atr14[closed_idx]
    c_val = btc_1d[closed_idx].close
    if math.isnan(a_val) or c_val <= 0.0:
        return math.nan, btc_1d[closed_idx].date_str
    return a_val / c_val, btc_1d[closed_idx].date_str


def resolve_crypto_entry_risk(
    base_risk: float,
    throttle_mult: float,
    direction: int,
    btc_daily_atr_pct: float,
    sizing_cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[float, Dict[str, Any]]:
    """方案 2（加密线 C1_BTCVOL_HIGH + C3_SHORT_RISK_085）：仅缩放新开仓单笔风险，不改信号/止损/止盈。

    - C1_BTCVOL_HIGH: 严格因果已收盘 UTC 日线 BTC ATR14/Close > 6.0% 时，新开仓风险乘 0.70x；
    - C3_SHORT_RISK_085: 空头单笔风险乘 0.85x（多头保持 1.00x）；
    - 与 H1a 回撤降档及熔断重启 50% 试运行期 throttle_mult 叠乘，并受 base_risk * throttle_mult 硬上限约束。
    """
    cfg = sizing_cfg if isinstance(sizing_cfg, dict) else {}
    enabled = cfg.get("enabled", True) is not False
    d = 1 if direction >= 0 else -1
    btc_thr = float(cfg.get("btc_atr_high_thr", 0.060))
    btc_mult_cfg = float(cfg.get("btc_vol_risk_mult", 0.70))
    short_mult_cfg = float(cfg.get("short_risk_mult", 0.85))

    vol_mult = 1.0
    side_mult = 1.0
    c1_triggered = False
    c3_triggered = False
    tags: List[str] = []

    if enabled:
        if (
            btc_thr > 0.0
            and not math.isnan(btc_daily_atr_pct)
            and btc_daily_atr_pct > btc_thr
        ):
            vol_mult = btc_mult_cfg
            c1_triggered = True
            tags.append(f"BTC高波{vol_mult:.2f}x")
        if d == -1 and abs(short_mult_cfg - 1.0) > 1e-9:
            side_mult = short_mult_cfg
            c3_triggered = True
            tags.append(f"空头{side_mult:.2f}x")

    max_cap = max(0.0, float(base_risk) * float(throttle_mult))
    raw_eff = max(0.0, float(base_risk) * float(throttle_mult) * vol_mult * side_mult)
    eff_risk = min(raw_eff, max_cap) if enabled else max_cap
    return eff_risk, {
        "enabled": enabled,
        "base_risk": float(base_risk),
        "throttle_mult": float(throttle_mult),
        "vol_mult": vol_mult,
        "side_mult": side_mult,
        "combined_scheme2_mult": round(vol_mult * side_mult, 6),
        "c1_triggered": c1_triggered,
        "c3_triggered": c3_triggered,
        "btc_daily_atr_pct": None if math.isnan(btc_daily_atr_pct) else round(float(btc_daily_atr_pct), 6),
        "btc_atr_high_thr": btc_thr,
        "effective_risk": round(eff_risk, 8),
        "tag": "·".join(tags) if tags else "标准1.00x",
    }


def compute_crypto_order_plan(
    real_equity: float,
    capital_cap_usdt: float,
    symbol: str,
    engine: str,
    direction: int,
    entry_est: float,
    initial_sl: float,
    atr14: float,
    current_total_notional: float,
    spec: ContractSpec,
    risk_per_trade: float = 0.0143,
    max_single_notional_pct: float = 0.714,
    max_total_leverage: float = 3.0,
    min_risk_ratio: float = 0.50,
    max_risk_ratio: float = 1.35,
    min_sd_atr: float = 0.5,
    max_sd_atr: float = 5.0,
) -> OrderPlan:
    """多空双向动态算仓（capital_cap_usdt=0 时按子账号全额净值无上限自动复利）。"""
    d = 1 if direction >= 0 else -1
    eff_eq = min(real_equity, capital_cap_usdt) if (capital_cap_usdt and capital_cap_usdt > 0) else real_equity
    if eff_eq <= 0 or entry_est <= 0:
        return OrderPlan(False, symbol, engine, reject_reason="有效净值或报价异常", direction=d)

    sd = d * (entry_est - initial_sl)
    if sd <= 0:
        return OrderPlan(False, symbol, engine, reject_reason=f"开仓价已击穿止损({entry_est:.4f} vs {initial_sl:.4f})", direction=d)
    if atr14 > 0 and sd < min_sd_atr * atr14:
        return OrderPlan(False, symbol, engine, reject_reason=f"止损距过近({sd/atr14:.2f}ATR < {min_sd_atr}ATR)", direction=d)
    if atr14 > 0 and sd > max_sd_atr * atr14:
        return OrderPlan(False, symbol, engine, reject_reason=f"止损距过宽({sd/atr14:.2f}ATR > {max_sd_atr}ATR)", direction=d)

    avail_not = eff_eq * max_total_leverage - current_total_notional
    if avail_not <= 50.0:
        return OrderPlan(False, symbol, engine, reject_reason="总名义杠杆额度已满", direction=d)

    r_usd = eff_eq * risk_per_trade
    raw_qty = r_usd / sd
    raw_not = raw_qty * entry_est
    cap_not = min(eff_eq * max_single_notional_pct, avail_not)
    target_not = min(raw_not, cap_not)
    qty = floor_to_step(target_not / entry_est, spec.step_size)
    if qty < spec.min_qty or qty * entry_est < max(spec.min_notional, 20.0):
        return OrderPlan(False, symbol, engine, reject_reason=f"下单量低于最小精度/名义额({qty} / {qty*entry_est:.1f}U)", direction=d)

    actual_not = qty * entry_est
    actual_risk = qty * sd
    risk_ratio = actual_risk / max(1e-9, r_usd)
    was_capped = target_not < raw_not - 1e-6
    if risk_ratio > max_risk_ratio:
        return OrderPlan(False, symbol, engine, reject_reason=f"精度畸变风险比超上限({risk_ratio:.2f}x > {max_risk_ratio:.2f}x)", direction=d)
    if (not was_capped) and (risk_ratio < min_risk_ratio):
        return OrderPlan(False, symbol, engine, reject_reason=f"小资金精度受限风险比不足({risk_ratio:.2f}x < {min_risk_ratio:.2f}x)", direction=d)
    if was_capped and risk_ratio < 0.25:
        return OrderPlan(False, symbol, engine, reject_reason=f"杠杆上限截断后风险比过低({risk_ratio:.2f}x < 0.25x)", direction=d)

    return OrderPlan(
        accepted=True,
        symbol=symbol,
        engine=engine,
        qty=qty,
        entry_est=entry_est,
        initial_sl=initial_sl,
        target_notional=actual_not,
        actual_risk_usd=actual_risk,
        actual_risk_pct=round(actual_risk / eff_eq, 6),
        direction=d,
    )


def run_crypto_v7_backtest_parity(
    bars_by_sym: Dict[str, List[Bar4H]],
    funding_by_sym: Dict[str, Tuple[List[int], List[float]]],
    start_ms: int,
    end_ms: int,
    risk_pct: float = 0.01,
    fee_side: float = 0.0005,
    sl_slip: float = 0.0020,
) -> Dict[str, float]:
    """纯 Python 1:1 历史对账回测函数（用于 pytest 核验与 C# 认证引擎 0.00% 一致）。"""
    btc_1d = aggregate_utc_daily(bars_by_sym["BTCUSDT"])
    coins = {s: CoinPrecomputed(s, b, btc_1d) for s, b in bars_by_sym.items()}
    all_ts = sorted({b.open_time_ms for b_list in bars_by_sym.values() for b in b_list if start_ms <= b.open_time_ms < end_ms})

    eq = 10000.0
    peak_eq = eq
    max_dd = 0.0
    trades = 0
    open_map: Dict[str, Dict] = {}
    pending: List[Dict] = []
    last_sig: Dict[str, int] = {}

    def _sum_funding(sym: str, entry_ms: int, exit_ms: int, direction: int, notional: float) -> float:
        fs = funding_by_sym.get(sym)
        if not fs:
            return 0.0
        times, rates = fs
        idx = bisect.bisect_right(times, entry_ms)
        sr = 0.0
        while idx < len(times) and times[idx] <= exit_ms:
            sr += rates[idx]
            idx += 1
        return (notional * sr) if direction == 1 else (-notional * sr)

    for ts in all_ts:
        if pending:
            due = sorted([p for p in pending if p["entry_ms"] == ts], key=lambda x: x["score"], reverse=True)
            pending = [p for p in pending if p["entry_ms"] > ts]
            for cnd in due:
                if cnd["sym"] in open_map or len(open_map) >= 3:
                    continue
                d = cnd["dir"]
                dist = (cnd["entry_open"] - cnd["sl"]) if d == 1 else (cnd["sl"] - cnd["entry_open"])
                if dist <= 0.0 or dist < 0.5 * cnd["atr"] or dist > 5.0 * cnd["atr"]:
                    continue
                cur_not = sum(p["notional"] for p in open_map.values())
                avail = eq * 2.0 - cur_not
                if avail <= 50.0:
                    continue
                qty = (eq * risk_pct) / dist
                notional = qty * cnd["entry_open"]
                cap = min(eq * 0.50, avail)
                if notional > cap:
                    notional = cap
                    qty = notional / cnd["entry_open"]
                if qty <= 0.0 or notional < 20.0:
                    continue
                tp_px = (cnd["entry_open"] + d * cnd["tp_mult"] * dist) if cnd["tp_mult"] > 0 else 0.0
                open_map[cnd["sym"]] = {
                    "sym": cnd["sym"], "eng": cnd["eng"], "dir": d, "entry_ms": ts,
                    "entry": cnd["entry_open"], "cur_sl": cnd["sl"], "qty": qty,
                    "notional": notional, "tp_px": tp_px, "trail_atr": cnd["trail_atr"],
                    "peak_fav": cnd["entry_open"],
                }

        to_close = []
        for sym, pos in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is None:
                continue
            bar = cd.b4h[bi]
            closed = False
            is_sl = False
            ex_px = 0.0
            if pos["dir"] == 1:
                if bar.open <= pos["cur_sl"]:
                    ex_px, closed, is_sl = bar.open, True, True
                elif bar.low <= pos["cur_sl"]:
                    ex_px, closed, is_sl = pos["cur_sl"], True, True
                elif pos["tp_px"] > 0 and bar.high >= pos["tp_px"]:
                    ex_px, closed = (bar.open if bar.open >= pos["tp_px"] else pos["tp_px"]), True
                elif pos["trail_atr"] > 0 and not math.isnan(cd.h_atr14[bi]):
                    if bar.high > pos["peak_fav"]:
                        pos["peak_fav"] = bar.high
                    tr = pos["peak_fav"] - pos["trail_atr"] * cd.h_atr14[bi]
                    if tr > pos["cur_sl"]:
                        pos["cur_sl"] = tr
            else:
                if bar.open >= pos["cur_sl"]:
                    ex_px, closed, is_sl = bar.open, True, True
                elif bar.high >= pos["cur_sl"]:
                    ex_px, closed, is_sl = pos["cur_sl"], True, True
                elif pos["tp_px"] > 0 and bar.low <= pos["tp_px"]:
                    ex_px, closed = (bar.open if bar.open <= pos["tp_px"] else pos["tp_px"]), True
                elif pos["trail_atr"] > 0 and not math.isnan(cd.h_atr14[bi]):
                    if bar.low < pos["peak_fav"]:
                        pos["peak_fav"] = bar.low
                    tr = pos["peak_fav"] + pos["trail_atr"] * cd.h_atr14[bi]
                    if tr < pos["cur_sl"]:
                        pos["cur_sl"] = tr
            if closed:
                if is_sl:
                    ex_px = ex_px * (1.0 - sl_slip) if pos["dir"] == 1 else ex_px * (1.0 + sl_slip)
                gross = pos["dir"] * pos["qty"] * (ex_px - pos["entry"])
                fees = pos["qty"] * (pos["entry"] + ex_px) * fee_side
                fund = _sum_funding(sym, pos["entry_ms"], bar.close_time_ms, pos["dir"], pos["notional"])
                eq += gross - fees - fund
                trades += 1
                to_close.append(sym)
        for s in to_close:
            del open_map[s]

        mtm = eq
        for sym, pos in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                mtm += pos["dir"] * pos["qty"] * (cd.b4h[bi].close - pos["entry"])
        if mtm > peak_eq:
            peak_eq = mtm
        dd = (peak_eq - mtm) / peak_eq if peak_eq > 0 else 0.0
        if dd > max_dd:
            max_dd = dd

        for sym, cd in coins.items():
            if sym in open_map:
                continue
            bi = cd.idx4h.get(ts)
            if bi is None or bi < 1 or bi + 1 >= len(cd.b4h):
                continue
            x = cd.b4h[bi]
            nxt = cd.b4h[bi + 1]
            if nxt.open_time_ms >= end_ms or x.is_weekend_utc or nxt.is_weekend_utc:
                continue
            if sym in last_sig and (bi - last_sig[sym] < 4):
                continue
            eff = cd.h_atr14[bi]
            if math.isnan(eff) or eff <= 0.0 or math.isnan(cd.h_e200[bi]):
                continue
            d = 0
            sl = 0.0
            tp_m = 0.0
            tr_a = 0.0
            eng = "V6"
            if (
                not math.isnan(cd.h_bb_m[bi]) and not math.isnan(cd.h_bb_s[bi])
                and not math.isnan(cd.h_rsi7[bi]) and not math.isnan(cd.h_rsi7[bi - 1])
                and abs(x.close - x.open) <= 2.2 * eff
                and (1.8 * cd.h_bb_s[bi] / eff) >= 1.6
                and not math.isnan(cd.h_day_adx14[bi]) and cd.h_day_adx14[bi] >= 25.0
            ):
                t_l = (not cd.h_day_ready[bi]) or cd.h_day_bull[bi]
                t_s = (not cd.h_day_ready[bi]) or cd.h_day_bear[bi]
                lo, hi = cd.h_bb_m[bi] - 1.8 * cd.h_bb_s[bi], cd.h_bb_m[bi] + 1.8 * cd.h_bb_s[bi]
                lo1, hi1 = cd.h_bb_m[bi - 1] - 1.8 * cd.h_bb_s[bi - 1], cd.h_bb_m[bi - 1] + 1.8 * cd.h_bb_s[bi - 1]
                e_l = (x.low <= lo or cd.b4h[bi - 1].low <= lo1) and min(cd.h_rsi7[bi], cd.h_rsi7[bi - 1]) <= 30.0
                e_s = (x.high >= hi or cd.b4h[bi - 1].high >= hi1) and max(cd.h_rsi7[bi], cd.h_rsi7[bi - 1]) >= 70.0
                if t_l and e_l and x.close > lo and x.close > x.open and cd.h_rsi7[bi] > cd.h_rsi7[bi - 1] and x.close >= cd.h_e200[bi]:
                    d, sl, tp_m, eng = 1, x.close - 2.0 * eff, 1.15, "V6"
                elif t_s and e_s and x.close < hi and x.close < x.open and cd.h_rsi7[bi] < cd.h_rsi7[bi - 1] and x.close <= cd.h_e200[bi]:
                    d, sl, tp_m, eng = -1, x.close + 2.0 * eff, 1.15, "V6"
            if d == 0 and not math.isnan(cd.hh40[bi]) and not math.isnan(cd.ll40[bi]):
                vol_ok = not math.isnan(cd.h_vol_sma20[bi]) and x.volume >= 1.2 * cd.h_vol_sma20[bi]
                if vol_ok and cd.h_day_ready[bi] and cd.h_day_bull[bi] and x.close > cd.hh40[bi] and x.close > cd.h_e200[bi]:
                    d, sl, tr_a, eng = 1, x.close - 2.0 * eff, 3.5, "DC"
                elif vol_ok and cd.h_day_ready[bi] and cd.h_day_bear[bi] and x.close < cd.ll40[bi] and x.close < cd.h_e200[bi]:
                    d, sl, tr_a, eng = -1, x.close + 2.0 * eff, 3.5, "DC"
            if d != 0:
                last_sig[sym] = bi
                pending.append({
                    "sym": sym, "eng": eng, "dir": d, "entry_ms": nxt.open_time_ms,
                    "entry_open": nxt.open, "sl": sl, "atr": eff,
                    "score": cd.h_rs63[bi] if d == 1 else -cd.h_rs63[bi],
                    "tp_mult": tp_m, "trail_atr": tr_a,
                })

    return {
        "trades": trades,
        "ret_pct": round((eq / 10000.0 - 1.0) * 100.0, 2),
        "max_dd_pct": round(max_dd * 100.0, 2),
    }
