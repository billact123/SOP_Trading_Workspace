"""甲二：加密成交量按交易时段标准化（完整七项红线离线洁净室认证）。

严格纪律：
1. 纯离线研究，零改动生产机器人、Pine、密钥或既有认证快照；
2. 基线模式下与 cleanroom_core.run_clean_crypto 逐日及逐 4H 误差严格 0.0（CORE6 与 OOS6）；
   美股未受影响腿与 run_dir_b_us_alpha_expansion.reference_us(..., BASE_A1) 误差严格 0.0；
3. 双轨并行：
   - 轨道 A（优先主推）：保留原 vol >= 1.2 * vol_sma20 门槛 100% 不变，仅按同 UTC 小时
     历史工作日相对量能 r_tod 对 DC40 做风险分层（固定 1.10x/0.85x 与严格因果等平均风险对照）；
   - 轨道 B（机制验证）：四重混杂拆离（Iso-1 排当柱、Iso-2 拉长跨度 120 柱、Iso-3 同小时均量
     含/不含周末、Iso-4 同小时百分位 P75 与双因子），并重放全部信号、4 根冷却与 3 槽竞争；
4. 完整登记全部 33 组预注册试验（轨道 A 18 组 + 轨道 B 15 组），进攻轨与防守轨独立裁决。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from itertools import product
from pathlib import Path
from statistics import mean
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
BACKTEST_DIR = ROOT / "backtest"
if str(BACKTEST_DIR) not in sys.path:
    sys.path.insert(0, str(BACKTEST_DIR))

import run_dir_b_us_alpha_expansion as b  # noqa: E402

cr, ref, legacy = b.cr, b.ref, b.legacy
RESULT_PATH = Path(__file__).with_name("results_exp_jia2_crypto_tod_volume.json")
NY_TZ = ZoneInfo("America/New_York")
H4 = legacy.H4

WINDOWS = (15, 20, 30)
THRS = (1.0, 1.2, 1.4)
FRICTION_SCENARIOS = (
    ("base_5_sl20", 0.0005, 0.0020, 0.0),
    ("high_sl40", 0.0005, 0.0040, 0.0),
    ("high_sl20_ex10", 0.0005, 0.0020, 0.0010),
    ("high_fee10_sl20", 0.0010, 0.0020, 0.0),
)


@dataclass(frozen=True)
class Jia2Spec:
    mode: str  # "BASE" | "TIER" | "EQ" | "ISO1" | "ISO2" | "ISO3_WKDAY" | "ISO3_ALL" | "ISO4_P75" | "ISO4_DUAL" | "ISO4_STRICT"
    window: int = 20
    thr: float = 1.2
    hi_mult: float = 1.10
    lo_mult: float = 0.85
    prior_n: float = 5.0

    @property
    def is_track_a(self) -> bool:
        return self.mode in ("TIER", "EQ")

    @property
    def is_track_b(self) -> bool:
        return self.mode.startswith("ISO")

    @property
    def label(self) -> str:
        if self.mode == "BASE":
            return "BASE"
        if self.mode == "TIER":
            return f"A2_R1_TIER_W{self.window}_T{self.thr:.1f}"
        if self.mode == "EQ":
            return f"A2_R1_EQ_W{self.window}_T{self.thr:.1f}"
        if self.mode == "ISO3_WKDAY":
            return f"B_ISO3_TOD_WKDAY_W{self.window}_K{self.thr:.1f}"
        mapping = {
            "ISO1": "B_ISO1_EXCL_CUR",
            "ISO2": "B_ISO2_SPAN120",
            "ISO3_ALL": "B_ISO3_TOD_ALLDAYS",
            "ISO4_P75": "B_ISO4_PCTL_P75",
            "ISO4_DUAL": "B_ISO4_DUAL_AND",
            "ISO4_STRICT": "B_ISO4_STRICT_AND",
        }
        return mapping[self.mode]


@dataclass
class CoinVolFeats:
    hr: List[int]
    is_dst: List[bool]
    orig_ratio: List[float]
    iso1_ratio: List[float]
    iso2_ratio: List[float]
    tod_wkday_ratio: Dict[int, List[float]]
    tod_all_ratio: List[float]
    tod_wkday_p75: List[Optional[bool]]


def _is_us_dst(open_ms: int) -> bool:
    dt = datetime.fromtimestamp(open_ms / 1000.0, tz=timezone.utc).astimezone(NY_TZ)
    return bool(dt.dst() and dt.dst() != timedelta(0))


def build_vol_features(coins: Dict[str, Any]) -> Dict[str, CoinVolFeats]:
    """严格因果计算全部成交量特征（历史窗口均严格排除当前柱 i）。"""
    out: Dict[str, CoinVolFeats] = {}
    for sym, cd in coins.items():
        n = len(cd.b4h)
        hrs: List[int] = [0] * n
        dsts: List[bool] = [False] * n
        orig_r: List[float] = [math.nan] * n
        iso1_r: List[float] = [math.nan] * n
        iso2_r: List[float] = [math.nan] * n
        tod_wk: Dict[int, List[float]] = {w: [math.nan] * n for w in WINDOWS}
        tod_all: List[float] = [math.nan] * n
        tod_p75: List[Optional[bool]] = [None] * n

        hist_all_bars: deque[float] = deque(maxlen=20)
        hist_wkday_120: deque[float] = deque(maxlen=120)
        hist_hr_wkday: Dict[int, List[float]] = defaultdict(list)
        hist_hr_all: Dict[int, List[float]] = defaultdict(list)

        for i, x in enumerate(cd.b4h):
            hr = (x.open_ms // 3600000) % 24
            hrs[i] = hr
            dsts[i] = _is_us_dst(x.open_ms)
            v = x.volume

            if not math.isnan(cd.vol_sma20[i]) and cd.vol_sma20[i] > 0.0:
                orig_r[i] = v / cd.vol_sma20[i]
            if len(hist_all_bars) == 20:
                m1 = mean(hist_all_bars)
                if m1 > 0.0:
                    iso1_r[i] = v / m1
            if len(hist_wkday_120) == 120:
                m2 = mean(hist_wkday_120)
                if m2 > 0.0:
                    iso2_r[i] = v / m2

            pw = hist_hr_wkday[hr]
            for w in WINDOWS:
                if len(pw) >= w:
                    mw = mean(pw[-w:])
                    if mw > 0.0:
                        tod_wk[w][i] = v / mw
            if len(pw) >= 20:
                q75 = float(np.quantile(pw[-20:], 0.75))
                tod_p75[i] = v >= q75

            pa = hist_hr_all[hr]
            if len(pa) >= 20:
                ma = mean(pa[-20:])
                if ma > 0.0:
                    tod_all[i] = v / ma

            # 更新历史缓存必须在读取之后，严格排除当前柱 i
            hist_all_bars.append(v)
            hist_hr_all[hr].append(v)
            if not x.is_wknd:
                hist_wkday_120.append(v)
                pw.append(v)

        out[sym] = CoinVolFeats(
            hr=hrs,
            is_dst=dsts,
            orig_ratio=orig_r,
            iso1_ratio=iso1_r,
            iso2_ratio=iso2_r,
            tod_wkday_ratio=tod_wk,
            tod_all_ratio=tod_all,
            tod_wkday_p75=tod_p75,
        )
    return out


def dc_vol_pass(cd: Any, feats: CoinVolFeats, i: int, spec: Jia2Spec, dc_vol_mult: float) -> bool:
    x = cd.b4h[i]
    if spec.mode in ("BASE", "TIER", "EQ"):
        return not math.isnan(cd.vol_sma20[i]) and x.volume >= dc_vol_mult * cd.vol_sma20[i]
    if spec.mode == "ISO1":
        r = feats.iso1_ratio[i]
        return math.isfinite(r) and r >= spec.thr
    if spec.mode == "ISO2":
        r = feats.iso2_ratio[i]
        return math.isfinite(r) and r >= spec.thr
    if spec.mode == "ISO3_WKDAY":
        r = feats.tod_wkday_ratio[spec.window][i]
        return math.isfinite(r) and r >= spec.thr
    if spec.mode == "ISO3_ALL":
        r = feats.tod_all_ratio[i]
        return math.isfinite(r) and r >= spec.thr
    if spec.mode == "ISO4_P75":
        return feats.tod_wkday_p75[i] is True
    if spec.mode == "ISO4_DUAL":
        r_orig = feats.orig_ratio[i]
        r_tod = feats.tod_wkday_ratio[20][i]
        return math.isfinite(r_orig) and r_orig >= 1.0 and math.isfinite(r_tod) and r_tod >= 1.2
    if spec.mode == "ISO4_STRICT":
        r_orig = feats.orig_ratio[i]
        r_tod = feats.tod_wkday_ratio[20][i]
        return math.isfinite(r_orig) and r_orig >= 1.2 and math.isfinite(r_tod) and r_tod >= 1.2
    raise ValueError(f"未知模式: {spec.mode}")


def _crypto_signal_jia2(
    cd: Any,
    feats: CoinVolFeats,
    i: int,
    p: Any,
    cfg: Any,
    btc: Dict[int, float],
    spec: Jia2Spec,
) -> Tuple[Optional[Any], Optional[bool]]:
    """返回 (Signal 或 None, tod_high_flag: True/False/None)。"""
    x = cd.b4h[i]
    atr = cd.atr14[i]
    if i < 1 or x.is_wknd or not atr > 0.0 or not math.isfinite(cd.e200[i]):
        return None, None
    if datetime.fromtimestamp((x.open_ms + H4) / 1000.0, timezone.utc).weekday() >= 5:
        return None, None
    if p and (p.eng != "DC" or "UNFILLED" not in p.states):
        return None, None
    d = legacy.v6_direction(cd, i, x, atr) if not p else 0
    tod_flag: Optional[bool] = None
    if d:
        eng, tiers = "V6", (0,)
    else:
        eng = "DC"
        if not (cd.day_ready[i] and dc_vol_pass(cd, feats, i, spec, cfg.dc_vol_mult)):
            return None, None
        if cd.day_bull[i] and x.close > cd.e200[i]:
            d = 1
        elif cd.day_bear[i] and x.close < cd.e200[i]:
            d = -1
        else:
            return None, None
        if p and p.d != d:
            return None, None
        if i < 40 or not (x.close > cd.hh[i] if d == 1 else x.close < cd.ll[i]):
            return None, None
        tiers = legacy.available(p, (0,))
        if not tiers:
            return None, None
        if spec.is_track_a:
            r_tod = feats.tod_wkday_ratio[spec.window][i]
            if math.isfinite(r_tod):
                tod_flag = (r_tod >= spec.thr)
    scale = cfg.btc_vol_risk_mult if btc.get(x.utc_key, math.nan) > cfg.btc_atr_high_thr else 1.0
    score = d * cd.rs63[i] if math.isfinite(cd.rs63[i]) else 0.0
    sig = legacy.Signal(
        cd.sym, x.open_ms, d, atr, x.close - d * 2.0 * atr,
        tiers, score, eng, scale, bool(p),
    )
    return sig, tod_flag


def crypto_run_jia2(
    bundle: Dict[str, Any],
    feats_map: Dict[str, CoinVolFeats],
    spec: Jia2Spec,
    *,
    oos: bool = False,
    cfg: Optional[Any] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> Dict[str, Any]:
    """1:1 复刻 legacy.crypto_run(BASE) 并支持轨道 A 分层与轨道 B 替换重放。"""
    cfg = cfg or legacy.crypto_cfg(oos)
    key = "oos" if oos else "main"
    coins = {s: cd for s, cd in bundle["coins_" + key][40].items() if s not in cfg.exclude_symbols}
    btc = bundle["btc_atrp_" + key]
    rates = {} if oos else bundle["funding_main"]
    lo = legacy.ms(start or ("2018-01-01" if oos else "2021-01-01"))
    hi = legacy.ms(end or ("2021-01-01" if oos else "2027-01-01"))
    times = sorted({bar.open_ms for cd in coins.values() for bar in cd.b4h if lo <= bar.open_ms < hi})

    cash = peak = 10000.0
    active: Dict[str, Any] = {}
    last: Dict[str, int] = {}
    pending: List[Tuple[Any, Optional[bool]]] = []
    daily: Dict[str, float] = {}
    free: Dict[str, float] = {}
    curve: List[float] = []
    log = legacy.Journal()
    latched = False

    # 因果计数（严格仅用 < t 已成交 DC）
    dc_hi_cnt = 0
    dc_lo_cnt = 0
    dc_warm_cnt = 0
    dc_tod_mults: List[float] = []
    risk_sum = 0.0
    turnover_notional = 0.0
    total_exec_cost_usd = 0.0
    raw_signal_keys: Set[Tuple[str, int, str, int]] = set()
    fill_records: Dict[Tuple[str, int, str, int], Dict[str, Any]] = {}

    for t in times:
        mtm = cash
        for sym, p in active.items():
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is not None:
                mtm += p.d * p.qty * (cd.b4h[i].open - p.entry)
        risk_mult = 1.0
        if cfg.dd_throttle and not latched:
            dd = (peak - mtm) / peak
            risk_mult = cfg.m2 if dd >= cfg.d2 else (cfg.m1 if dd >= cfg.d1 else 1.0)

        # 当日/当柱因果等平均风险乘数重缩放（严格基于 < t 历史已成交 DC）
        if spec.mode == "EQ":
            p_hi = (spec.prior_n + dc_hi_cnt) / (2.0 * spec.prior_n + dc_hi_cnt + dc_lo_cnt)
            raw_avg = p_hi * spec.hi_mult + (1.0 - p_hi) * spec.lo_mult
            eq_hi_m = spec.hi_mult / raw_avg
            eq_lo_m = spec.lo_mult / raw_avg
        else:
            eq_hi_m = spec.hi_mult
            eq_lo_m = spec.lo_mult

        bar_hi_add = 0
        bar_lo_add = 0

        pending.sort(key=lambda item: (-item[0].score, ""))
        for o, tod_flag in pending:
            sym = o.sym
            p = active.get(sym)
            legacy.release(p, o)
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is None or t != o.time + H4 or latched or (not p and len(active) >= 3):
                continue
            peers = [v for s, v in active.items() if s != sym]
            count = sum(v.d == o.d for v in peers)
            if count >= cfg.max_same_dir or (o.eng == "DC" and sum(v.eng == "DC" for v in peers) >= cfg.dc_max_slots):
                continue
            avail = cash * 3.0 - sum(v.notional for v in active.values())
            if avail <= 50.0:
                continue
            ent = cd.b4h[i].open
            room = min(cash * 0.714 - (p.notional if p else 0.0), avail)

            tod_m = 1.0
            if o.eng == "DC" and spec.is_track_a:
                if tod_flag is True:
                    tod_m = eq_hi_m
                elif tod_flag is False:
                    tod_m = eq_lo_m

            eff = (
                cfg.risk_pct * risk_mult * cfg.same_dir_scales[min(count, 2)]
                * (cfg.dc_risk_mult if o.eng == "DC" else 1.0)
                * (cfg.short_risk_mult if o.d < 0 else 1.0)
                * o.scale * tod_m
            )
            risk = cash * eff
            amount = legacy.size(o, p, ent, risk, room, 20.0, legacy.BASE)
            if amount:
                legacy.fill(active, log, o, ent, amount, risk, cash, t, i, legacy.BASE, amount * cfg.fee_side)
                turnover_notional += amount
                total_exec_cost_usd += amount * cfg.fee_side
                fill_records[(sym, t, o.eng, o.d)] = dict(sym=sym, entry_ms=t, eng=o.eng, d=o.d, notional=amount, risk=risk)
                if o.eng == "DC":
                    dc_tod_mults.append(tod_m)
                    if tod_flag is True:
                        bar_hi_add += 1
                    elif tod_flag is False:
                        bar_lo_add += 1
                    else:
                        dc_warm_cnt += 1

        dc_hi_cnt += bar_hi_add
        dc_lo_cnt += bar_lo_add
        pending = []

        for sym, p in list(active.items()):
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is None:
                continue
            bar = cd.b4h[i]
            for x in list(p.tranches):
                if p.d * (bar.open - x.cur_sl) <= 0.0:
                    tag, price = "SL_GAP", bar.open
                elif (bar.low <= x.cur_sl if p.d > 0 else bar.high >= x.cur_sl):
                    tag, price = "SL_HIT", x.cur_sl
                elif x.tp > 0.0 and (bar.high >= x.tp if p.d > 0 else bar.low <= x.tp):
                    tag = "TP"
                    price = max(bar.open, x.tp) if p.d > 0 else min(bar.open, x.tp)
                else:
                    continue
                cash += legacy.settle(p, x, price, bar.close_ms, tag, cfg, log, rates.get(sym))
                ex_rec = log.exits[-1]
                turnover_notional += ex_rec["qty"] * ex_rec["ex"]
                slip = cfg.extra_all_exit_slip + (cfg.sl_slip if tag.startswith("SL") else 0.0)
                total_exec_cost_usd += ex_rec["qty"] * price * slip + ex_rec["qty"] * ex_rec["ex"] * cfg.fee_side
            if not p.tranches:
                del active[sym]

        eq, notional = cash, 0.0
        for sym, p in active.items():
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is not None:
                bar = cd.b4h[i]
                eq += p.d * p.qty * (bar.close - p.entry)
                notional += p.qty * bar.close
                p.mark(bar.close, bar.close_ms, log)
                risk_sum += sum(x.qty * max(0.0, p.d * (bar.close - x.cur_sl)) for x in p.tranches) / max(eq, 1e-9)
            else:
                p.mark(p.entry, t + H4 - 1, log)
        peak = max(peak, eq)
        latched |= cfg.breaker_dd > 0.0 and (peak - eq) / peak >= cfg.breaker_dd
        ds = datetime.fromtimestamp(t / 1000.0, timezone.utc).date().isoformat()
        daily[ds] = eq
        free[ds] = max(0.0, eq - notional / 5.0) / max(eq, 1e-9)
        log.slot_bars += len(active)
        curve.append(eq)

        for sym, p in active.items():
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is not None:
                bar = cd.b4h[i]
                legacy.trail_position(p, legacy.BASE, bar.high, bar.low, cd.atr14[i], i)
        if latched:
            continue
        for sym, cd in coins.items():
            i = cd.idx4h.get(t)
            if i is None or i - last.get(sym, -4) < 4:
                continue
            p = active.get(sym)
            o, tod_flag = _crypto_signal_jia2(cd, feats_map[sym], i, p, cfg, btc, spec)
            if o:
                pending.append((o, tod_flag))
                last[sym] = i
                raw_signal_keys.add((sym, o.time + H4, o.eng, o.d))

    lives = log.lives
    wins = [lv["net"] for lv in lives if lv["net"] > 0.0]
    losses = [-lv["net"] for lv in lives if lv["net"] <= 0.0]
    avg_win = mean(wins) if wins else 0.0
    avg_loss = mean(losses) if losses else 0.0
    avg_eq = mean(curve) if curve else 10000.0
    years = max(len(daily) / 365.25, 0.25)
    v6_fills = sum(1 for k in fill_records if k[2] == "V6")
    dc_fills = sum(1 for k in fill_records if k[2] == "DC")

    diag = dict(
        win_rate_pct=round(100.0 * len(wins) / len(lives), 3) if lives else 0.0,
        payoff_ratio=round(avg_win / avg_loss, 4) if avg_loss > 0.0 else None,
        avg_risk_pct=round(100.0 * risk_sum / max(len(times), 1), 4),
        avg_dc_tod_mult=round(mean(dc_tod_mults), 4) if dc_tod_mults else 1.0,
        dc_fills=dc_fills,
        v6_fills=v6_fills,
        dc_high_tod_fills=dc_hi_cnt,
        dc_low_tod_fills=dc_lo_cnt,
        dc_warmup_fills=dc_warm_cnt,
        annual_turnover=round(turnover_notional / avg_eq / years, 4),
        exec_cost_pct_eq=round(100.0 * total_exec_cost_usd / avg_eq / years, 4),
    )

    r = legacy.result(
        legacy.BASE, cfg, list(daily), list(daily.values()), latched, log, active,
        _free_frac=list(free.values()), _4h_eq=curve, _times=times,
    )
    r["diagnostics"] = diag
    r["_raw_signal_keys"] = raw_signal_keys
    r["_fill_records"] = fill_records
    return r


def pure_raw_dc_signal_set(
    bundle: Dict[str, Any],
    feats_map: Dict[str, CoinVolFeats],
    spec: Jia2Spec,
    *,
    oos: bool = False,
) -> Set[Tuple[str, int, str, int]]:
    """不考虑持仓、槽位与冷却的纯原始 DC 信号集合（用于识别过滤丢单与新增信号）。"""
    key = "oos" if oos else "main"
    coins = bundle["coins_" + key][40]
    cfg = legacy.crypto_cfg(oos)
    btc = bundle["btc_atrp_" + key]
    lo = legacy.ms("2018-01-01" if oos else "2021-01-01")
    hi = legacy.ms("2021-01-01" if oos else "2027-01-01")
    out: Set[Tuple[str, int, str, int]] = set()
    for sym, cd in coins.items():
        ft = feats_map[sym]
        for i, x in enumerate(cd.b4h):
            if not (lo <= x.open_ms < hi):
                continue
            o, _ = _crypto_signal_jia2(cd, ft, i, None, cfg, btc, spec)
            if o and o.eng == "DC":
                out.add((sym, o.time + H4, o.eng, o.d))
    return out


def summarize_curve_full(dates: List[str], eq: List[float], annual_days: float, extras: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    m = cr.summarize_curve(dates, eq, bars_per_year=annual_days)
    out = dict(
        start_date=dates[0],
        end_date=dates[-1],
        days=len(eq),
        cagr_pct=round(float(m["cagr_pct"]), 4),
        maxdd_pct=round(float(m["maxdd_pct"]), 4),
        sharpe=round(float(m["sharpe"]), 4),
        calmar=round(float(m["calmar"]), 4),
        maxuw_months=round(float(m["maxuw_months"]), 2),
    )
    if extras:
        out.update(extras)
    return out


def delta_metrics(cand: Dict[str, Any], base: Dict[str, Any]) -> Dict[str, Any]:
    return dict(
        cagr_pp=round(cand["cagr_pct"] - base["cagr_pct"], 4),
        maxdd_pp=round(cand["maxdd_pct"] - base["maxdd_pct"], 4),
        sharpe_diff=round(cand["sharpe"] - base["sharpe"], 4),
        calmar_diff=round(cand["calmar"] - base["calmar"], 4),
        maxuw_months_diff=round(cand["maxuw_months"] - base["maxuw_months"], 2),
    )


def splice_crypto(oos_r: Dict[str, Any], main_r: Dict[str, Any]) -> Dict[str, Any]:
    if oos_r["_dates"][-1] >= main_r["_dates"][0]:
        raise ValueError("加密拼接区间重叠")
    ratio = oos_r["_eq"][-1] / main_r["_eq"][0]
    return dict(
        _dates=oos_r["_dates"] + main_r["_dates"],
        _eq=oos_r["_eq"] + [v * ratio for v in main_r["_eq"]],
        _free_frac=oos_r["_free_frac"] + main_r["_free_frac"],
    )


def _life_map(run_r: Dict[str, Any]) -> Dict[Tuple[str, int, str, int], Dict[str, Any]]:
    out: Dict[Tuple[str, int, str, int], Dict[str, Any]] = {}
    for lv in run_r["_journal"].lives:
        k = (lv["sym"], lv["start"], lv["eng"], lv["d"])
        out[k] = lv
    return out


def _group_stats(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not items:
        return dict(n=0, dc_n=0, v6_n=0, win_pct=0.0, mean_pct=0.0, sum_pct=0.0)
    vals = [100.0 * lv["net"] / max(lv["equity"], 1e-9) for lv in items]
    return dict(
        n=len(items),
        dc_n=sum(1 for lv in items if lv["eng"] == "DC"),
        v6_n=sum(1 for lv in items if lv["eng"] == "V6"),
        win_pct=round(100.0 * sum(1 for v in vals if v > 0.0) / len(vals), 2),
        mean_pct=round(mean(vals), 4),
        sum_pct=round(math.fsum(vals), 4),
    )


def decompose_four_classes(
    base_r: Dict[str, Any],
    cand_r: Dict[str, Any],
    base_pure_dc: Set[Tuple[str, int, str, int]],
    cand_pure_dc: Set[Tuple[str, int, str, int]],
) -> Dict[str, Any]:
    """将已平仓交易按 (sym, entry_ms, eng, dir) 严格划分为四类并校验恒等式。"""
    bm = _life_map(base_r)
    cm = _life_map(cand_r)
    bk = set(bm)
    ck = set(cm)
    retained_keys = bk & ck
    lost_keys = bk - ck
    gained_keys = ck - bk

    retained = [bm[k] for k in sorted(retained_keys)]
    lost = [bm[k] for k in sorted(lost_keys)]
    lost_by_filter = [bm[k] for k in sorted(lost_keys) if k[2] == "DC" and k not in cand_pure_dc]
    lost_by_slot_cd = [bm[k] for k in sorted(lost_keys) if not (k[2] == "DC" and k not in cand_pure_dc)]
    added_new_sig = [cm[k] for k in sorted(gained_keys) if k[2] == "DC" and k not in base_pure_dc]
    slot_sub = [cm[k] for k in sorted(gained_keys) if not (k[2] == "DC" and k not in base_pure_dc)]

    assert len(retained) + len(lost) == len(bm)
    assert len(lost_by_filter) + len(lost_by_slot_cd) == len(lost)
    assert len(retained) + len(added_new_sig) + len(slot_sub) == len(ck)

    return dict(
        base_trades=len(bm),
        cand_trades=len(ck),
        retained=_group_stats(retained),
        lost=_group_stats(lost),
        lost_by_filter=_group_stats(lost_by_filter),
        lost_by_slot_or_cd=_group_stats(lost_by_slot_cd),
        added_new_signal=_group_stats(added_new_sig),
        slot_substituted=_group_stats(slot_sub),
    )


def compute_tod_diagnostics(
    bundle: Dict[str, Any],
    feats_main: Dict[str, CoinVolFeats],
    base_main: Dict[str, Any],
) -> Dict[str, Any]:
    """统计工作日同 UTC 小时通过率（与 reproduce.py 精确对齐）及美东夏/冬令时拆分。"""
    coins = bundle["coins_main"][40]
    lo_ds = base_main["_dates"][0]
    hi_ds = base_main["_dates"][-1]
    rates: Dict[int, List[Tuple[bool, bool, bool, bool, bool, bool]]] = defaultdict(list)
    dst_rates: Dict[str, Dict[int, List[Tuple[bool, bool]]]] = {"EDT": defaultdict(list), "EST": defaultdict(list)}
    entry_dst_map: Dict[Tuple[str, int], Tuple[int, bool]] = {}

    for sym, cd in coins.items():
        ft = feats_main[sym]
        for i, x in enumerate(cd.b4h[:-1]):
            if x.is_wknd:
                continue
            nxt = cd.b4h[i + 1]
            if nxt.is_wknd or not (lo_ds <= x.date_str <= hi_ds):
                continue
            if not (cd.vol_sma20[i] > 0.0 and math.isfinite(ft.tod_wkday_ratio[20][i])):
                continue
            hr = ft.hr[i]
            orig_ok = x.volume / cd.vol_sma20[i] >= 1.2
            iso1_ok = math.isfinite(ft.iso1_ratio[i]) and ft.iso1_ratio[i] >= 1.2
            iso2_ok = math.isfinite(ft.iso2_ratio[i]) and ft.iso2_ratio[i] >= 1.2
            tod_wk_ok = ft.tod_wkday_ratio[20][i] >= 1.2
            tod_all_ok = math.isfinite(ft.tod_all_ratio[i]) and ft.tod_all_ratio[i] >= 1.2
            p75_ok = ft.tod_wkday_p75[i] is True
            rates[hr].append((orig_ok, iso1_ok, iso2_ok, tod_wk_ok, tod_all_ok, p75_ok))
            tag = "EDT" if ft.is_dst[i] else "EST"
            dst_rates[tag][hr].append((orig_ok, tod_wk_ok))
            entry_dst_map[(sym, nxt.open_ms)] = (hr, ft.is_dst[i])

    hourly_table: Dict[str, Dict[str, float]] = {}
    for hr in sorted(rates):
        cols = list(zip(*rates[hr]))
        hourly_table[f"{hr:02d}"] = dict(
            n=len(rates[hr]),
            orig_pct=round(100.0 * mean(cols[0]), 3),
            iso1_excl_cur_pct=round(100.0 * mean(cols[1]), 3),
            iso2_span120_pct=round(100.0 * mean(cols[2]), 3),
            iso3_tod_wkday_pct=round(100.0 * mean(cols[3]), 3),
            iso3_tod_alldays_pct=round(100.0 * mean(cols[4]), 3),
            iso4_p75_pct=round(100.0 * mean(cols[5]), 3),
        )

    dst_hourly: Dict[str, Dict[str, Dict[str, float]]] = {}
    for tag in ("EDT", "EST"):
        dst_hourly[tag] = {}
        for hr in sorted(dst_rates[tag]):
            cols = list(zip(*dst_rates[tag][hr]))
            dst_hourly[tag][f"{hr:02d}"] = dict(
                n=len(dst_rates[tag][hr]),
                orig_pct=round(100.0 * mean(cols[0]), 3),
                tod_wkday_pct=round(100.0 * mean(cols[1]), 3),
            )

    dc_by_dst: Dict[str, List[float]] = {"EDT": [], "EST": []}
    for lv in base_main["_journal"].lives:
        if lv["eng"] != "DC":
            continue
        info = entry_dst_map.get((lv["sym"], lv["start"]))
        if info is not None:
            tag = "EDT" if info[1] else "EST"
            dc_by_dst[tag].append(100.0 * lv["net"] / max(lv["equity"], 1e-9))

    dc_dst_summary = {
        tag: dict(
            n=len(vals),
            win_pct=round(100.0 * sum(1 for v in vals if v > 0.0) / len(vals), 2) if vals else 0.0,
            mean_pct=round(mean(vals), 4) if vals else 0.0,
        )
        for tag, vals in dc_by_dst.items()
    }
    return dict(hourly_pass_rates=hourly_table, dst_hourly_pass_rates=dst_hourly, base_dc_by_dst=dc_dst_summary)


def _eval_joint_4(
    us_legs: Dict[Tuple[str, str], Dict[str, Any]],
    main_r: Dict[str, Any],
    oos_r: Dict[str, Any],
) -> Dict[str, Any]:
    spliced = splice_crypto(oos_r, main_r)
    out: Dict[str, Any] = {}
    for term, start in b.TERMS.items():
        cr_leg = main_r if term == "59" else spliced
        for label in ("Q4", "PIT"):
            key = f"{label}_{term}"
            j_r = b.joint(us_legs[(label, term)], cr_leg, start)
            out[key] = summarize_curve_full(j_r["_dates"], j_r["_eq"], 365.25)
    return out


def _eval_winner_loss(base_r: Dict[str, Any], cand_r: Dict[str, Any]) -> Tuple[float, int]:
    wc = legacy.winner_check(base_r, cand_r)
    loss_pct = round(100.0 * wc["loss"], 4) if math.isfinite(wc["loss"]) else 100.0
    return loss_pct, int(wc["k"])


def _evaluate_candidate_core(
    bundle: Dict[str, Any],
    feats_main: Dict[str, CoinVolFeats],
    feats_oos: Dict[str, CoinVolFeats],
    us_legs: Dict[Tuple[str, str], Dict[str, Any]],
    raw_us_map: Dict[str, Dict[str, Any]],
    sampler: b.Sampling,
    base_joint_by_cost: Dict[str, Any],
    base_main_by_cost: Dict[str, Any],
    base_oos_by_cost: Dict[str, Any],
    base_raw_paths: Dict[str, Any],
    base_pure_dc_main: Set[Tuple[str, int, str, int]],
    base_pure_dc_oos: Set[Tuple[str, int, str, int]],
    spec: Jia2Spec,
) -> Dict[str, Any]:
    cost_results: Dict[str, Any] = {}
    cand_main_base = None
    cand_oos_base = None

    for cname, fee_s, sl_s, ex_s in FRICTION_SCENARIOS:
        cfg_m = legacy.crypto_cfg(False, fee_side=fee_s, sl_slip=sl_s, extra_all_exit_slip=ex_s)
        cfg_o = legacy.crypto_cfg(True, fee_side=fee_s, sl_slip=sl_s, extra_all_exit_slip=ex_s)
        cm = crypto_run_jia2(bundle, feats_main, spec, oos=False, cfg=cfg_m)
        co = crypto_run_jia2(bundle, feats_oos, spec, oos=True, cfg=cfg_o)
        if cname == "base_5_sl20":
            cand_main_base, cand_oos_base = cm, co
        j4 = _eval_joint_4(us_legs, cm, co)
        bj4 = base_joint_by_cost[cname]
        bm = base_main_by_cost[cname]
        bo = base_oos_by_cost[cname]
        cm_s = summarize_curve_full(cm["_dates"], cm["_eq"], 365.25, {"trades": cm["trades"], "trips": cm["trips"], **cm["diagnostics"]})
        co_s = summarize_curve_full(co["_dates"], co["_eq"], 365.25, {"trades": co["trades"], "trips": co["trips"], **co["diagnostics"]})
        bm_s = summarize_curve_full(bm["_dates"], bm["_eq"], 365.25, {"trades": bm["trades"], "trips": bm["trips"], **bm["diagnostics"]})
        bo_s = summarize_curve_full(bo["_dates"], bo["_eq"], 365.25, {"trades": bo["trades"], "trips": bo["trips"], **bo["diagnostics"]})
        cost_results[cname] = dict(
            joint={k: dict(metrics=j4[k], delta=delta_metrics(j4[k], bj4[k])) for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89")},
            core6=dict(cand=cm_s, delta=delta_metrics(cm_s, bm_s)),
            oos6=dict(cand=co_s, delta=delta_metrics(co_s, bo_s)),
        )

    assert cand_main_base is not None and cand_oos_base is not None
    w_loss_main, w_k_main = _eval_winner_loss(base_main_by_cost["base_5_sl20"], cand_main_base)
    w_loss_oos, w_k_oos = _eval_winner_loss(base_oos_by_cost["base_5_sl20"], cand_oos_base)

    # 红线 7：5,000 路径耦合块抽样
    raw_cr = crypto_run_jia2(bundle, feats_main, spec, oos=False, cfg=legacy.crypto_cfg(False, raw=True))
    stress_out: Dict[str, Any] = {}
    for label in ("Q4", "PIT"):
        cand_paths = sampler.paths(raw_us_map[label], raw_cr)
        cmp_p = b.compare_paths(base_raw_paths[label], cand_paths)
        stress_out[label] = dict(
            win_pct=round(float(cmp_p["p_win"] * 100.0), 3),
            delta_median_cagr_pp=round(float(cmp_p["delta_median"]), 4),
            delta_p50_mdd_pp=round(float(cmp_p["delta_p50"]), 4),
            delta_p95_mdd_pp=round(float(cmp_p["delta_p95"]), 4),
            delta_p99_mdd_pp=round(float(cmp_p["delta_p99"]), 4),
            delta_trip_pp=round(float(cmp_p["delta_trip"] * 100.0), 4),
        )

    decomp_main = None
    decomp_oos = None
    if spec.is_track_b:
        cand_pure_main = pure_raw_dc_signal_set(bundle, feats_main, spec, oos=False)
        cand_pure_oos = pure_raw_dc_signal_set(bundle, feats_oos, spec, oos=True)
        decomp_main = decompose_four_classes(base_main_by_cost["base_5_sl20"], cand_main_base, base_pure_dc_main, cand_pure_main)
        decomp_oos = decompose_four_classes(base_oos_by_cost["base_5_sl20"], cand_oos_base, base_pure_dc_oos, cand_pure_oos)

    return dict(
        label=spec.label,
        mode=spec.mode,
        window=spec.window,
        thr=spec.thr,
        cost_scenarios=cost_results,
        winner_top5_core6=dict(loss_pct=w_loss_main, k=w_k_main),
        winner_top5_oos6=dict(loss_pct=w_loss_oos, k=w_k_oos),
        stress_5000=stress_out,
        decomp_core6=decomp_main,
        decomp_oos6=decomp_oos,
    )


def _judge_gates(entry: Dict[str, Any], off_votes: Optional[int], def_votes: Optional[int]) -> Dict[str, Any]:
    b0 = entry["cost_scenarios"]["base_5_sl20"]
    j0 = b0["joint"]

    def _g1_off(jmap):
        return (
            jmap["Q4_59"]["delta"]["cagr_pp"] >= 0.30
            and jmap["PIT_59"]["delta"]["cagr_pp"] >= 0.30
            and jmap["Q4_59"]["delta"]["maxdd_pp"] <= 0.20
            and jmap["PIT_59"]["delta"]["maxdd_pp"] <= 0.20
            and jmap["Q4_89"]["delta"]["cagr_pp"] >= 0.0
            and jmap["PIT_89"]["delta"]["cagr_pp"] >= 0.0
        )

    def _g1_def(jmap):
        return (
            jmap["Q4_59"]["delta"]["maxdd_pp"] <= -1.00
            and jmap["PIT_59"]["delta"]["maxdd_pp"] <= -1.00
            and jmap["Q4_89"]["delta"]["maxdd_pp"] <= -0.50
            and jmap["PIT_89"]["delta"]["maxdd_pp"] <= -0.50
            and all(jmap[k]["delta"]["cagr_pp"] >= -0.30 for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89"))
        )

    g1_off = _g1_off(j0)
    g1_def = _g1_def(j0)

    oos_d = b0["oos6"]["delta"]
    no_new_oos_trip = b0["oos6"]["cand"]["trips"] == 0
    g2_off = no_new_oos_trip and oos_d["cagr_pp"] >= 0.0 and oos_d["maxdd_pp"] <= 0.50
    g2_def = no_new_oos_trip and oos_d["maxdd_pp"] <= -0.50 and oos_d["cagr_pp"] >= -0.30

    no_new_trips = all(
        entry["cost_scenarios"][cn]["core6"]["cand"]["trips"] == 0
        and entry["cost_scenarios"][cn]["oos6"]["cand"]["trips"] == 0
        for cn in entry["cost_scenarios"]
    )
    g3_off = no_new_trips and all(_g1_off(entry["cost_scenarios"][cn]["joint"]) for cn in entry["cost_scenarios"])
    g3_def = no_new_trips and all(_g1_def(entry["cost_scenarios"][cn]["joint"]) for cn in entry["cost_scenarios"])

    c6_d = b0["core6"]["delta"]
    g4_off = c6_d["cagr_pp"] > 0.0 and j0["PIT_59"]["delta"]["cagr_pp"] >= 0.30 and j0["PIT_59"]["delta"]["maxdd_pp"] <= 0.20
    g4_def = c6_d["maxdd_pp"] <= -0.50 and c6_d["cagr_pp"] >= -0.30 and j0["PIT_59"]["delta"]["maxdd_pp"] <= -1.00

    g5 = entry["winner_top5_core6"]["loss_pct"] <= 5.0
    g6_off = (off_votes >= 6) if off_votes is not None else False
    g6_def = (def_votes >= 6) if def_votes is not None else False

    st = entry["stress_5000"]
    g7_off = all(
        st[p]["win_pct"] >= 85.0
        and st[p]["delta_p99_mdd_pp"] <= 0.0
        and st[p]["delta_trip_pp"] <= 0.0
        for p in ("Q4", "PIT")
    )
    g7_def = all(
        st[p]["delta_p50_mdd_pp"] <= -0.50
        and st[p]["delta_p95_mdd_pp"] <= -0.50
        and st[p]["delta_p99_mdd_pp"] <= -0.50
        and st[p]["delta_trip_pp"] <= 0.0
        and st[p]["delta_median_cagr_pp"] >= -0.30
        for p in ("Q4", "PIT")
    )

    off_gates = {"G1": g1_off, "G2": g2_off, "G3": g3_off, "G4": g4_off, "G5": g5, "G6": g6_off, "G7": g7_off}
    def_gates = {"G1": g1_def, "G2": g2_def, "G3": g3_def, "G4": g4_def, "G5": g5, "G6": g6_def, "G7": g7_def}
    if off_votes is None:
        off_verdict = "N/A_CONTROL"
        def_verdict = "N/A_CONTROL"
    else:
        off_verdict = "Go" if all(off_gates.values()) else "No-Go"
        def_verdict = "Go" if all(def_gates.values()) else "No-Go"
    verdict = "Go" if (off_verdict == "Go" or def_verdict == "Go") else ("No-Go" if off_votes is not None else "CONTROL")
    return dict(
        verdict=verdict,
        offensive_gates=off_gates,
        defensive_gates=def_gates,
        offensive_failed=[k for k, v in off_gates.items() if not v],
        defensive_failed=[k for k, v in def_gates.items() if not v],
    )


def calculate() -> Dict[str, Any]:
    bundle = ref.load_crypto_bundle()
    us_data = cr.load_all_clean_us_data()
    feats_main = build_vol_features(bundle["coins_main"][40])
    feats_oos = build_vol_features(bundle["coins_oos"][40])

    # 1. 基线零误差校验（加密 CORE6 / OOS6 + 美股 4 窗口）
    base_spec = Jia2Spec("BASE")
    for oos in (False, True):
        key = "oos" if oos else "main"
        coins = bundle["coins_" + key][40]
        rates = {} if oos else bundle["funding_main"]
        lo, hi = (legacy.ms(s) for s in (("2018-01-01", "2021-01-01") if oos else ("2021-01-01", "2027-01-01")))
        oracle = cr.run_clean_crypto(bundle["coins_" + key], bundle["btc_atrp_" + key], rates, lo, hi, legacy.crypto_cfg(oos))
        oracle["_times"] = sorted({bar.open_ms for cd in coins.values() for bar in cd.b4h if lo <= bar.open_ms < hi})
        actual = crypto_run_jia2(bundle, feats_oos if oos else feats_main, base_spec, oos=oos)
        b.exact_curve(oracle, actual, idle="_free_frac", intraday=True)

    us_legs: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for term, start in b.TERMS.items():
        for label, pool in (("Q4", b.Q4), ("PIT", b.PIT)):
            actual = b.us_run(us_data, pool, b.BASE_A1, start=start, end=b.END)
            expected = b.reference_us(us_data, pool, b.BASE_A1, start=start, end=b.END)
            b.check_us(expected, actual)
            us_legs[(label, term)] = actual

    # 2. 基线摩擦情景与 5,000 路径
    base_main_by_cost: Dict[str, Any] = {}
    base_oos_by_cost: Dict[str, Any] = {}
    base_joint_by_cost: Dict[str, Any] = {}
    for cname, fee_s, sl_s, ex_s in FRICTION_SCENARIOS:
        bm = crypto_run_jia2(bundle, feats_main, base_spec, oos=False, cfg=legacy.crypto_cfg(False, fee_side=fee_s, sl_slip=sl_s, extra_all_exit_slip=ex_s))
        bo = crypto_run_jia2(bundle, feats_oos, base_spec, oos=True, cfg=legacy.crypto_cfg(True, fee_side=fee_s, sl_slip=sl_s, extra_all_exit_slip=ex_s))
        base_main_by_cost[cname] = bm
        base_oos_by_cost[cname] = bo
        base_joint_by_cost[cname] = _eval_joint_4(us_legs, bm, bo)

    raw_us_map = {
        label: b.us_run(us_data, pool, b.BASE_A1, start=b.TERMS["59"], end=b.END, raw=True)
        for label, pool in (("Q4", b.Q4), ("PIT", b.PIT))
    }
    raw_cr_base = crypto_run_jia2(bundle, feats_main, base_spec, oos=False, cfg=legacy.crypto_cfg(False, raw=True))
    sampler = b.Sampling()
    base_raw_paths = {label: sampler.paths(raw_us_map[label], raw_cr_base) for label in ("Q4", "PIT")}

    base_pure_dc_main = pure_raw_dc_signal_set(bundle, feats_main, base_spec, oos=False)
    base_pure_dc_oos = pure_raw_dc_signal_set(bundle, feats_oos, base_spec, oos=True)

    # 3. 三个 3x3 网格中心家族（共 27 组试验）
    registry_trials: List[Dict[str, Any]] = []
    families: Dict[str, Any] = {}
    for fkey, mode in (("A2_R1_TIER", "TIER"), ("A2_R1_EQ", "EQ"), ("B_ISO3_TOD_WKDAY", "ISO3_WKDAY")):
        center_spec = Jia2Spec(mode=mode, window=20, thr=1.2)
        center_entry = _evaluate_candidate_core(
            bundle, feats_main, feats_oos, us_legs, raw_us_map, sampler,
            base_joint_by_cost, base_main_by_cost, base_oos_by_cost, base_raw_paths,
            base_pure_dc_main, base_pure_dc_oos, center_spec,
        )

        grid_rows: List[Dict[str, Any]] = []
        off_votes = 0
        def_votes = 0
        bj0 = base_joint_by_cost["base_5_sl20"]
        for w, thr in product(WINDOWS, THRS):
            sp = Jia2Spec(mode=mode, window=w, thr=thr)
            is_center = (w == 20 and thr == 1.2)
            if is_center:
                g4 = {k: center_entry["cost_scenarios"]["base_5_sl20"]["joint"][k]["delta"] for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89")}
            else:
                cm = crypto_run_jia2(bundle, feats_main, sp, oos=False)
                co = crypto_run_jia2(bundle, feats_oos, sp, oos=True)
                j4 = _eval_joint_4(us_legs, cm, co)
                g4 = {k: delta_metrics(j4[k], bj0[k]) for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89")}
            off_ok = g4["Q4_59"]["cagr_pp"] > 0.0 and g4["PIT_59"]["cagr_pp"] > 0.0
            def_ok = (
                g4["Q4_59"]["maxdd_pp"] < 0.0 and g4["PIT_59"]["maxdd_pp"] < 0.0
                and g4["Q4_59"]["cagr_pp"] >= -0.50 and g4["PIT_59"]["cagr_pp"] >= -0.50
            )
            if not is_center:
                off_votes += int(off_ok)
                def_votes += int(def_ok)
            grid_rows.append(dict(
                label=sp.label, window=w, thr=thr, is_center=is_center,
                delta_joint=g4, off_vote=off_ok, def_vote=def_ok,
            ))
            registry_trials.append(dict(
                label=sp.label, family=fkey, is_center=is_center,
                q4_59_cagr_pp=g4["Q4_59"]["cagr_pp"], q4_59_mdd_pp=g4["Q4_59"]["maxdd_pp"],
                pit_59_cagr_pp=g4["PIT_59"]["cagr_pp"], pit_59_mdd_pp=g4["PIT_59"]["maxdd_pp"],
            ))

        judged = _judge_gates(center_entry, off_votes, def_votes)
        center_entry.update(judged)
        center_entry["plateau_votes"] = dict(offensive=off_votes, defensive=def_votes, required=6, total_neighbors=8)
        center_entry["grid"] = grid_rows
        families[fkey] = center_entry

    # 4. 轨道 B 六组独立混杂拆离与双因子对照（共 6 组试验）
    controls: Dict[str, Any] = {}
    control_modes = ("ISO1", "ISO2", "ISO3_ALL", "ISO4_P75", "ISO4_DUAL", "ISO4_STRICT")
    for mode in control_modes:
        sp = Jia2Spec(mode=mode, window=20, thr=1.2)
        c_entry = _evaluate_candidate_core(
            bundle, feats_main, feats_oos, us_legs, raw_us_map, sampler,
            base_joint_by_cost, base_main_by_cost, base_oos_by_cost, base_raw_paths,
            base_pure_dc_main, base_pure_dc_oos, sp,
        )
        c_entry.update(_judge_gates(c_entry, None, None))
        controls[sp.label] = c_entry
        j0 = c_entry["cost_scenarios"]["base_5_sl20"]["joint"]
        registry_trials.append(dict(
            label=sp.label, family="TRACK_B_ISOLATION", is_center=False,
            q4_59_cagr_pp=j0["Q4_59"]["delta"]["cagr_pp"], q4_59_mdd_pp=j0["Q4_59"]["delta"]["maxdd_pp"],
            pit_59_cagr_pp=j0["PIT_59"]["delta"]["cagr_pp"], pit_59_mdd_pp=j0["PIT_59"]["delta"]["maxdd_pp"],
        ))

    tod_diag = compute_tod_diagnostics(bundle, feats_main, base_main_by_cost["base_5_sl20"])

    bm0 = base_main_by_cost["base_5_sl20"]
    bo0 = base_oos_by_cost["base_5_sl20"]
    return dict(
        experiment_registry=dict(
            task_id="20261224_jia2_crypto_tod_volume",
            category="strategy_certification",
            total_trials=len(registry_trials),
            passed_centers=[k for k, v in families.items() if v["verdict"] == "Go"],
            failed_centers=[k for k, v in families.items() if v["verdict"] != "Go"],
            trials=registry_trials,
            note="轨道 A 保留原放量门槛做同小时相对量能风险分层（TIER 与因果等风险 EQ 共 18 组），轨道 B 做四重混杂拆离与替换重放（ISO3 网格 9 组 + 6 组独立对照），合计 33 组全部如实登记。",
        ),
        baseline_summary=dict(
            joint_base_5_sl20=base_joint_by_cost["base_5_sl20"],
            core6_base_5_sl20=summarize_curve_full(bm0["_dates"], bm0["_eq"], 365.25, {"trades": bm0["trades"], "trips": bm0["trips"], **bm0["diagnostics"]}),
            oos6_base_5_sl20=summarize_curve_full(bo0["_dates"], bo0["_eq"], 365.25, {"trades": bo0["trades"], "trips": bo0["trips"], **bo0["diagnostics"]}),
        ),
        tod_diagnostics=tod_diag,
        families=families,
        track_b_controls=controls,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="运行全量认证并写入 JSON 快照")
    mode.add_argument("--verify", action="store_true", help="复算并与已保存 JSON 逐字段比对")
    args = parser.parse_args()

    t0 = time.perf_counter()
    result = calculate()
    elapsed = round(time.perf_counter() - t0, 2)

    if args.write:
        RESULT_PATH.write_text(
            json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        print(f"已写入 {RESULT_PATH.name}（耗时 {elapsed}s）")
    else:
        expected = json.loads(RESULT_PATH.read_text(encoding="utf-8"))
        if result != expected:
            raise ValueError("甲二复算结果与冻结快照不一致")
        print(f"甲二 --verify 校验通过，全部字段与快照完全一致（耗时 {elapsed}s）")

    for fkey, fam in result["families"].items():
        j0 = fam["cost_scenarios"]["base_5_sl20"]["joint"]
        print(
            f"{fkey}: 裁决={fam['verdict']} | "
            f"Q4_59={j0['Q4_59']['delta']['cagr_pp']:+.2f}/{j0['Q4_59']['delta']['maxdd_pp']:+.2f} | "
            f"PIT_59={j0['PIT_59']['delta']['cagr_pp']:+.2f}/{j0['PIT_59']['delta']['maxdd_pp']:+.2f} | "
            f"赢家损伤={fam['winner_top5_core6']['loss_pct']:.2f}% | "
            f"高原票(攻/防)={fam['plateau_votes']['offensive']}/{fam['plateau_votes']['defensive']}/8"
        )
    for ckey, ctl in result["track_b_controls"].items():
        j0 = ctl["cost_scenarios"]["base_5_sl20"]["joint"]
        print(
            f"  对照 {ckey}: "
            f"Q4_59={j0['Q4_59']['delta']['cagr_pp']:+.2f}/{j0['Q4_59']['delta']['maxdd_pp']:+.2f} | "
            f"PIT_59={j0['PIT_59']['delta']['cagr_pp']:+.2f}/{j0['PIT_59']['delta']['maxdd_pp']:+.2f} | "
            f"赢家损伤={ctl['winner_top5_core6']['loss_pct']:.2f}%"
        )


if __name__ == "__main__":
    main()
