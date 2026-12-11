"""SOP_US_v4 选池阶段「防慢爬 / 避扫损」因子 27 年零未来函数实证认证脚本。

严格只读生产代码，基于现网 ef3b079 SOP_US_v4 B 1.5% 口径（A4/B0/C0 + QQQ 核卫 + H1_US + 35% 熔断 + 5bp 费 + 5bp 滑点）：
  - Part 1: 单票级跨年预测力（Persistence）检验（2001-2016 样本外 vs 2017-2026 近十年，Spearman Rank IC + 三分位对照）
  - Part 2: 组合级反慢爬过滤器消融（MAIN34 10年含QQQ/纯卫星 + HYB27 27年 + 2000-2016 样本外 + 独立蓝筹34池）
  - Part 3: 宽池（90+只非ETF正股）按时点季度 PIT 选池对照（2002-2016 样本外 + 2017-2026 近十年）
  - 全程强制 LookaheadViolations == 0 断言
"""
from __future__ import annotations

import json
import math
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
SCRATCH_DIR = ROOT / "backtest" / "audit_scratch_20261210"
sys.path.insert(0, str(SCRATCH_DIR))
sys.path.insert(0, str(ROOT))

import us_engine as ue  # noqa: E402


@dataclass
class SymFactors:
    atr_med63: List[float]
    atr_med126: List[float]
    smooth63: List[float]
    smooth126: List[float]
    dv63: List[float]
    # 严格因果的近 2 年已结突破事件列表: (t0, t_res_follow, follow_win, t_res_mfe, mfe15_atr)
    bk_events: List[Tuple[int, int, int, int, float]]


def _rolling_smoothness(closes: List[float], window: int) -> List[float]:
    """O(N) 精确计算 calc_trend_smoothness（ER_up + 对数回归 R²，0-100）。"""
    n = len(closes)
    out = [math.nan] * n
    if n <= window or window < 10:
        return out
    m = window + 1
    mx = (m - 1) / 2.0
    sxx = sum((k - mx) ** 2 for k in range(m))

    # 预计算 log(close) 与 |dc| 前缀和
    logs = [math.log(x) if x > 0 else 0.0 for x in closes]
    abs_dc = [0.0] * n
    for i in range(1, n):
        abs_dc[i] = abs(closes[i] - closes[i - 1])

    p_abs = [0.0] * (n + 1)
    p_y = [0.0] * (n + 1)
    p_y2 = [0.0] * (n + 1)
    p_iy = [0.0] * (n + 1)
    for i in range(n):
        y = logs[i]
        p_abs[i + 1] = p_abs[i] + abs_dc[i]
        p_y[i + 1] = p_y[i] + y
        p_y2[i + 1] = p_y2[i] + y * y
        p_iy[i + 1] = p_iy[i] + i * y

    for i in range(window, n):
        s0 = i - window
        if closes[s0] <= 0 or closes[i] <= 0:
            out[i] = 0.0
            continue
        net = closes[i] - closes[s0]
        path = p_abs[i + 1] - p_abs[s0 + 1]
        er_up = (net / path) if (net > 0 and path > 1e-12) else 0.0

        sy = p_y[i + 1] - p_y[s0]
        sy2 = p_y2[i + 1] - p_y2[s0]
        siy = p_iy[i + 1] - p_iy[s0]
        # sum_{k=0..m-1} k * y_{s0+k} = sum_{j=s0..i} (j - s0) * y_j = siy - s0 * sy
        sxy_raw = siy - s0 * sy
        my = sy / m
        sxy = sxy_raw - mx * sy
        syy = sy2 - m * my * my
        if sxx > 1e-12 and syy > 1e-12 and sxy > 0:
            r2_up = min(1.0, max(0.0, (sxy * sxy) / (sxx * syy)))
        else:
            r2_up = 0.0
        er_norm = min(1.0, max(0.0, er_up / 0.40))
        out[i] = (0.5 * er_norm + 0.5 * r2_up) * 100.0
    return out


def _rolling_median(vals: List[float], window: int) -> List[float]:
    n = len(vals)
    out = [math.nan] * n
    for i in range(window - 1, n):
        seg = [x for x in vals[i - window + 1 : i + 1] if not math.isnan(x)]
        if seg:
            seg.sort()
            out[i] = seg[len(seg) // 2]
    return out


def _rolling_mean_dv(closes: List[float], vols: List[float], window: int = 63) -> List[float]:
    n = len(closes)
    out = [math.nan] * n
    s = 0.0
    for i in range(n):
        dv = closes[i] * vols[i]
        s += dv
        if i >= window:
            s -= closes[i - window] * vols[i - window]
        if i >= window - 1:
            out[i] = s / window
    return out


def precompute_factors(us: ue.Sym) -> SymFactors:
    n = len(us.bars)
    atr_med63 = _rolling_median(us.atrpct, 63)
    atr_med126 = _rolling_median(us.atrpct, 126)
    sm63 = _rolling_smoothness(us.close, 63)
    sm126 = _rolling_smoothness(us.close, 126)
    dv63 = _rolling_mean_dv(us.close, us.vol, 63)

    # 严格因果的历史 40 日突破体测事件（不含未来函数：使用事件时必须校验 t_res < si）
    bk_events: List[Tuple[int, int, int, int, float]] = []
    last_t0 = -999
    for t0 in range(200, n - 2):
        if t0 - last_t0 < 3:
            continue
        if (
            math.isnan(us.ema100[t0])
            or math.isnan(us.atr14[t0])
            or us.atr14[t0] <= 0
            or math.isnan(us.hh40[t0])
            or math.isnan(us.volsma20[t0])
            or us.volsma20[t0] <= 0
            or math.isnan(us.atrpct[t0])
            or us.atrpct[t0] < 2.5
        ):
            continue
        b = us.bars[t0]
        if not (
            b["close"] > us.hh40[t0]
            and b["close"] > us.ema100[t0]
            and b["close"] > b["open"]
            and b["volume"] >= 1.2 * us.volsma20[t0]
        ):
            continue
        atr0 = us.atr14[t0]
        sl = b["close"] - 2.0 * atr0
        ent = us.bars[t0 + 1]["open"]
        sd = ent - sl
        if sd < 0.5 * atr0 or sd > 5.0 * atr0:
            continue
        last_t0 = t0

        tgt2 = ent + 2.0 * atr0
        t_res_follow = min(n - 1, t0 + 60)
        follow_win = 0
        for k in range(t0 + 1, min(n, t0 + 61)):
            bk = us.bars[k]
            hit_sl = bk["low"] <= sl
            hit_tp = bk["high"] >= tgt2
            if hit_sl:
                follow_win = 0
                t_res_follow = k
                break
            if hit_tp:
                follow_win = 1
                t_res_follow = k
                break

        t_res_mfe = t0 + 15
        if t_res_mfe < n:
            max_h = max(us.bars[k]["high"] for k in range(t0 + 1, t_res_mfe + 1))
            mfe15_atr = (max_h - ent) / atr0
        else:
            t_res_mfe = n + 999
            mfe15_atr = math.nan

        bk_events.append((t0, t_res_follow, follow_win, t_res_mfe, mfe15_atr))

    return SymFactors(atr_med63, atr_med126, sm63, sm126, dv63, bk_events)


def query_bk_fitness(fac: SymFactors, si: int, lookback_bars: int = 504) -> Tuple[int, float, int, float]:
    """严格因果查询 si 之前已结清的近 2 年突破延续率与 15 日平均顺向推进（MFE15/ATR）。"""
    n_f = 0
    w_f = 0
    n_m = 0
    s_m = 0.0
    min_t0 = si - lookback_bars
    for t0, tr_f, fw, tr_m, mfe in fac.bk_events:
        if t0 >= si:
            break
        if t0 < min_t0:
            continue
        if tr_f < si:
            n_f += 1
            w_f += fw
        if tr_m < si and not math.isnan(mfe):
            n_m += 1
            s_m += mfe
    f_rate = (w_f / n_f) if n_f > 0 else math.nan
    mfe_avg = (s_m / n_m) if n_m > 0 else math.nan
    return n_f, f_rate, n_m, mfe_avg


def spearman_ic(xs: List[float], ys: List[float]) -> float:
    n = len(xs)
    if n < 10:
        return math.nan

    def _ranks(arr: List[float]) -> List[float]:
        order = sorted(range(n), key=lambda k: arr[k])
        rk = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and arr[order[j + 1]] == arr[order[i]]:
                j += 1
            avg_r = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                rk[order[k]] = avg_r
            i = j + 1
        return rk

    rx = _ranks(xs)
    ry = _ranks(ys)
    mx = sum(rx) / n
    my = sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return (num / den) if den > 1e-12 else 0.0


def run_part1_persistence(
    all_stocks: List[ue.Sym],
    factors: Dict[str, SymFactors],
    regimes: Dict[str, int],
    spy63: Dict[str, float],
) -> Dict[str, Any]:
    """Part 1: 每年末计算 5 大反慢爬特征，检验其对「下一年真实引擎 A 表现」的跨年预测力。"""
    records: List[Dict[str, Any]] = []
    lookahead_violations = 0

    for us in all_stocks:
        fac = factors[us.symbol]
        # 按年份索引 bar 区间
        by_yr: Dict[int, List[int]] = {}
        for idx, b in enumerate(us.bars):
            by_yr.setdefault(b["year"], []).append(idx)

        for yr in sorted(by_yr.keys()):
            if yr < 2001 or yr > 2026:
                continue
            prev_idxs = by_yr.get(yr - 1)
            cur_idxs = by_yr.get(yr)
            if not prev_idxs or not cur_idxs:
                continue
            si_prev = prev_idxs[-1]
            if si_prev < 200:
                continue

            # 年末因果特征
            atr126 = fac.atr_med126[si_prev]
            sm63 = fac.smooth63[si_prev]
            sm126 = fac.smooth126[si_prev]
            nf, frate, nm, mfe15 = query_bk_fitness(fac, si_prev, 504)

            # 模拟下一年 yr 的单票引擎 A 交易
            trades_r: List[float] = []
            whipsaws = 0
            losses = 0
            active = None
            pending = None
            last_sig = -999
            n_bars = len(us.bars)

            for si in cur_idxs:
                b = us.bars[si]
                ds = b["date"]
                # 1) 次日开盘入场
                if pending is not None and active is None:
                    if si != pending["sig_si"] + 1:
                        lookahead_violations += 1
                    ent = b["open"] * 1.0005
                    sd = ent - pending["sl"]
                    if 0.5 * pending["atr"] <= sd <= 5.0 * pending["atr"]:
                        active = {
                            "entry": ent,
                            "init_sd": sd,
                            "cur_sl": pending["sl"],
                            "peak": b["high"],
                            "entry_si": si,
                        }
                    pending = None

                # 2) 盘中/持仓止损
                if active is not None:
                    hit_sl = b["low"] <= active["cur_sl"]
                    if hit_sl:
                        ex = min(b["open"], active["cur_sl"]) * 0.9995
                        fee = (active["entry"] + ex) * 0.0005
                        r_val = (ex - active["entry"] - fee) / active["init_sd"]
                        trades_r.append(r_val)
                        if r_val <= 0:
                            losses += 1
                            # 扫损踏空：出场后 20 交易日内收盘涨回入场价 +5%
                            fut_end = min(n_bars, si + 21)
                            if any(us.bars[k]["close"] >= active["entry"] * 1.05 for k in range(si + 1, fut_end)):
                                whipsaws += 1
                        active = None
                    else:
                        if si > active["entry_si"]:
                            if b["high"] > active["peak"]:
                                active["peak"] = b["high"]
                            if not math.isnan(us.atr14[si]):
                                nsl = active["peak"] - 3.5 * us.atr14[si]
                                if nsl > active["cur_sl"]:
                                    active["cur_sl"] = nsl
                    continue

                # 3) 收盘出信号
                if si < 200 or (si - last_sig) < 3:
                    continue
                if (
                    math.isnan(us.ema100[si])
                    or math.isnan(us.atr14[si])
                    or us.atr14[si] <= 0
                    or math.isnan(us.hh40[si])
                    or math.isnan(us.volsma20[si])
                    or us.volsma20[si] <= 0
                    or math.isnan(us.atrpct[si])
                    or us.atrpct[si] < 2.5
                ):
                    continue
                reg = regimes.get(ds, 2)
                if reg < 1:
                    continue
                sp_r = spy63.get(ds, math.nan)
                my_r = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
                if (not math.isnan(sp_r)) and (math.isnan(my_r) or my_r < sp_r):
                    continue
                rs_val = (my_r - sp_r) if (not math.isnan(my_r) and not math.isnan(sp_r)) else 0.0
                if reg == 1 and rs_val < 0.15:
                    continue
                if (
                    b["volume"] >= 1.2 * us.volsma20[si]
                    and b["close"] > us.hh40[si]
                    and b["close"] > us.ema100[si]
                    and b["close"] > b["open"]
                ):
                    pending = {"sig_si": si, "sl": b["close"] - 2.0 * us.atr14[si], "atr": us.atr14[si]}
                    last_sig = si

            # 年末若有未平仓，按年末收盘盯市算 R
            if active is not None:
                ex = us.bars[cur_idxs[-1]]["close"] * 0.9995
                fee = (active["entry"] + ex) * 0.0005
                r_val = (ex - active["entry"] - fee) / active["init_sd"]
                trades_r.append(r_val)
                if r_val <= 0:
                    losses += 1

            if not trades_r:
                continue
            wins = sum(1 for r in trades_r if r > 0)
            records.append(
                {
                    "year": yr,
                    "symbol": us.symbol,
                    "atr_med126": atr126,
                    "smooth63": sm63,
                    "smooth126": sm126,
                    "bk_follow_2y": frate if nf >= 2 else math.nan,
                    "bk_mfe15_2y": mfe15 if nm >= 2 else math.nan,
                    "n_trades": len(trades_r),
                    "wins": wins,
                    "losses": losses,
                    "whipsaws": whipsaws,
                    "sum_r": sum(trades_r),
                    "avg_r": sum(trades_r) / len(trades_r),
                    "wr": wins / len(trades_r),
                    "whip_rate": (whipsaws / losses) if losses > 0 else 0.0,
                    "sum_pos_r": sum(r for r in trades_r if r > 0),
                    "sum_neg_r": sum(abs(r) for r in trades_r if r <= 0),
                }
            )

    assert lookahead_violations == 0, f"Part 1 未来函数违规: {lookahead_violations}"

    def _analyze_period(sub: List[Dict[str, Any]]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        f_names = ["atr_med126", "smooth63", "smooth126", "bk_follow_2y", "bk_mfe15_2y"]
        for fn in f_names:
            valid = [r for r in sub if not math.isnan(r[fn])]
            if len(valid) < 30:
                continue
            xs = [r[fn] for r in valid]
            ic_r = spearman_ic(xs, [r["avg_r"] for r in valid])
            ic_wr = spearman_ic(xs, [r["wr"] for r in valid])
            ic_whip = spearman_ic(xs, [r["whip_rate"] for r in valid])
            valid.sort(key=lambda r: r[fn])
            k1 = len(valid) // 3
            k2 = (2 * len(valid)) // 3
            buckets = {"低1/3": valid[:k1], "中1/3": valid[k1:k2], "高1/3": valid[k2:]}
            b_stats = {}
            for bn, arr in buckets.items():
                nt = sum(x["n_trades"] for x in arr)
                nw = sum(x["wins"] for x in arr)
                nl = sum(x["losses"] for x in arr)
                nwh = sum(x["whipsaws"] for x in arr)
                sp = sum(x["sum_pos_r"] for x in arr)
                sn = sum(x["sum_neg_r"] for x in arr)
                sr = sum(x["sum_r"] for x in arr)
                b_stats[bn] = {
                    "samples": len(arr),
                    "trades": nt,
                    "wr_pct": round(nw / max(1, nt) * 100.0, 1),
                    "avg_r": round(sr / max(1, nt), 3),
                    "pf": round(sp / max(1e-9, sn), 2),
                    "whip_rate_pct": round(nwh / max(1, nl) * 100.0, 1),
                }
            out[fn] = {
                "n_obs": len(valid),
                "ic_avg_r": round(ic_r, 4),
                "ic_wr": round(ic_wr, 4),
                "ic_whip": round(ic_whip, 4),
                "buckets": b_stats,
            }
        return out

    return {
        "oos_2001_2016": _analyze_period([r for r in records if 2001 <= r["year"] <= 2016]),
        "recent_2017_2026": _analyze_period([r for r in records if 2017 <= r["year"] <= 2026]),
        "full_2001_2026": _analyze_period(records),
    }


@dataclass
class FilterCfg:
    code: str
    label: str
    core_enabled: bool = True
    min_atr_pct: float = 2.5
    max_atr_pct: float = 999.0
    min_smooth63: float = -1.0
    min_smooth126: float = -1.0
    min_bk_follow: float = -1.0
    min_bk_mfe15: float = -1.0
    min_bk_samples: int = 2
    pit_map: Optional[Dict[str, Set[str]]] = None


def run_portfolio(
    pool: List[ue.Sym],
    factors: Dict[str, SymFactors],
    qqq: ue.Sym,
    regimes: Dict[str, int],
    spy63: Dict[str, float],
    cfg: FilterCfg,
    start: str,
    end: str,
) -> Dict[str, Any]:
    """现网 ef3b079 SOP_US_v4 B 1.5% (A4/B0/C0 + QQQ核卫 + H1_US + 35%熔断 + 5bp费 + 5bp滑点) 精确回测。"""
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in pool}
    cash = 10000.0
    core_qty = 0.0
    active: Dict[str, Dict[str, Any]] = {}
    last_sig: Dict[str, int] = {}
    pending: List[Dict[str, Any]] = []
    peak = 10000.0
    maxdd = 0.0
    eq_curve: List[float] = []
    rets: List[float] = []
    closed_trades: List[Dict[str, Any]] = []
    lookahead_violations = 0
    breaker_halted = False
    fee_side = 0.0005
    slip_side = 0.0005

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        prev_reg = regimes.get(dates[di - 1], 2) if di > 0 else 2
        prev_eq = eq_curve[-1] if eq_curve else 10000.0
        cur_dd = (peak - prev_eq) / peak if peak > 0 else 0.0

        # H1_US 渐进式动态回撤降档 (15%/22% -> 0.65/0.35 风险, 0.75/0.50 QQQ)
        if cur_dd >= 0.22:
            r_mult, c_mult = 0.35, 0.50
        elif cur_dd >= 0.15:
            r_mult, c_mult = 0.65, 0.75
        else:
            r_mult, c_mult = 1.0, 1.0

        # 1) 深熊清零 QQQ 核心仓
        sh_frac = (1.0 if prev_reg == 2 else (0.5 if prev_reg == 1 else 0.0)) * c_mult
        if cfg.core_enabled and (sh_frac <= 0.0 or breaker_halted) and core_qty > 0.0:
            cash += core_qty * qb["open"] * (1.0 - slip_side) * (1.0 - fee_side)
            core_qty = 0.0

        # 2) 开盘执行待开仓卫星候选（按 RS63 降序，上限 4 槽）
        if pending and (not breaker_halted):
            pending.sort(key=lambda x: -x["rs"])
            cur_eq_open = cash + core_qty * qb["open"]
            for sym_a, p in active.items():
                si_a = by[sym_a].by_date.get(ds)
                cur_eq_open += p["qty"] * (by[sym_a].bars[si_a]["open"] if si_a is not None else p["entry"])

            for cand in pending:
                if len(active) >= 4:
                    break
                sym = cand["symbol"]
                if sym in active:
                    continue
                us = by[sym]
                si = us.by_date.get(ds)
                if si is None:
                    continue
                if si != cand["sig_si"] + 1:
                    lookahead_violations += 1
                ent = us.bars[si]["open"] * (1.0 + slip_side)
                sd = ent - cand["sl"]
                if sd <= 0 or sd < 0.5 * cand["atr"] or sd > 5.0 * cand["atr"]:
                    continue
                risk_usd = cur_eq_open * 0.015 * r_mult
                qty = risk_usd / sd
                max_notional = cur_eq_open * 0.50
                if qty * ent > max_notional:
                    qty = max_notional / ent
                need = qty * ent * (1.0 + fee_side)
                if need > cash and cfg.core_enabled and core_qty > 0.0:
                    deficit = need - cash
                    q_px = qb["open"] * (1.0 - slip_side) * (1.0 - fee_side)
                    sell_q = min(core_qty, deficit / max(q_px, 1e-9))
                    if sell_q > 0:
                        cash += sell_q * q_px
                        core_qty -= sell_q
                        if core_qty < 1e-8:
                            core_qty = 0.0
                if need > cash:
                    qty = (cash / (1.0 + fee_side)) / ent
                    need = qty * ent * (1.0 + fee_side)
                if qty * ent < 50.0 or qty <= 0:
                    continue
                cash -= need
                active[sym] = {
                    "qty": qty,
                    "entry": ent,
                    "init_sd": sd,
                    "cur_sl": cand["sl"],
                    "peak": us.bars[si]["high"],
                    "entry_si": si,
                    "entry_di": di,
                }
        pending = []

        # 3) QQQ 核卫再平衡（5% 死区）
        if cfg.core_enabled and (not breaker_halted) and sh_frac > 0.0:
            sat_val = 0.0
            for sym_a, p in active.items():
                si_a = by[sym_a].by_date.get(ds)
                sat_val += p["qty"] * (by[sym_a].bars[si_a]["open"] if si_a is not None else p["entry"])
            tot_open = cash + core_qty * qb["open"] + sat_val
            idle = max(0.0, tot_open - sat_val)
            tgt_qqq = idle * sh_frac
            cur_qqq = core_qty * qb["open"]
            diff = tgt_qqq - cur_qqq
            if tot_open > 0 and abs(diff) / tot_open >= 0.05:
                if diff > 0:
                    buy_usd = min(diff, cash / (1.0 + fee_side))
                    if buy_usd >= 50.0:
                        core_qty += buy_usd / (qb["open"] * (1.0 + slip_side))
                        cash -= buy_usd * (1.0 + fee_side)
                else:
                    sell_q = min(core_qty, (-diff) / qb["open"])
                    if sell_q > 0:
                        cash += sell_q * qb["open"] * (1.0 - slip_side) * (1.0 - fee_side)
                        core_qty -= sell_q
                        if core_qty < 1e-8:
                            core_qty = 0.0

        # 4) 盘中止损检查
        to_close: List[str] = []
        for sym_a, p in active.items():
            us = by[sym_a]
            si = us.by_date.get(ds)
            if si is None:
                continue
            b = us.bars[si]
            if b["low"] <= p["cur_sl"]:
                ex = min(b["open"], p["cur_sl"]) * (1.0 - slip_side)
                proceeds = p["qty"] * ex * (1.0 - fee_side)
                cash += proceeds
                pnl = proceeds - p["qty"] * p["entry"] * (1.0 + fee_side)
                r_val = (ex - p["entry"]) / p["init_sd"]
                whip = False
                if pnl <= 0:
                    fut_end = min(len(us.bars), si + 21)
                    if any(us.bars[k]["close"] >= p["entry"] * 1.05 for k in range(si + 1, fut_end)):
                        whip = True
                closed_trades.append(
                    {"symbol": sym_a, "pnl": pnl, "r": r_val, "exit_di": di, "whipsaw": whip}
                )
                to_close.append(sym_a)
            elif si > p["entry_si"]:
                if b["high"] > p["peak"]:
                    p["peak"] = b["high"]
                if not math.isnan(us.atr14[si]):
                    nsl = p["peak"] - 3.5 * us.atr14[si]
                    if nsl > p["cur_sl"]:
                        p["cur_sl"] = nsl
        for sym_a in to_close:
            active.pop(sym_a, None)

        # 5) 逐日盯市与 35% 熔断
        mtm = cash + core_qty * qb["close"]
        for sym_a, p in active.items():
            si_a = by[sym_a].by_date.get(ds)
            mtm += p["qty"] * (by[sym_a].bars[si_a]["close"] if si_a is not None else p["entry"])
        if mtm > peak:
            peak = mtm
        dd = (peak - mtm) / peak if peak > 0 else 0.0
        if dd > maxdd:
            maxdd = dd
        if dd >= 0.35:
            breaker_halted = True
        if eq_curve:
            rets.append((mtm / eq_curve[-1]) - 1.0)
        eq_curve.append(mtm)

        # 6) 收盘扫描新信号（严格应用 PIT 选池与反慢爬过滤器）
        reg = regimes.get(ds, 2)
        sp_r = spy63.get(ds, math.nan)
        allowed_syms = cfg.pit_map.get(ds) if cfg.pit_map is not None else None
        for us in pool:
            if us.cat == "etf_pos" or (cfg.core_enabled and us.symbol == "QQQUSDT"):
                continue
            if allowed_syms is not None and us.symbol not in allowed_syms:
                continue
            if us.symbol in active:
                continue
            si = us.by_date.get(ds)
            if si is None or si < 200:
                continue
            if di - last_sig.get(us.symbol, -999) < 3:
                continue
            if (
                math.isnan(us.ema100[si])
                or math.isnan(us.atr14[si])
                or us.atr14[si] <= 0
                or math.isnan(us.hh40[si])
                or math.isnan(us.volsma20[si])
                or us.volsma20[si] <= 0
                or math.isnan(us.atrpct[si])
            ):
                continue
            if us.atrpct[si] < cfg.min_atr_pct or us.atrpct[si] > cfg.max_atr_pct:
                continue
            b = us.bars[si]
            my_r = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
            if (not math.isnan(sp_r)) and (math.isnan(my_r) or my_r < sp_r):
                continue
            rs_val = (my_r - sp_r) if (not math.isnan(my_r) and not math.isnan(sp_r)) else 0.0
            if reg < 1 or (reg == 1 and rs_val < 0.15):
                continue
            if not (
                b["volume"] >= 1.2 * us.volsma20[si]
                and b["close"] > us.hh40[si]
                and b["close"] > us.ema100[si]
                and b["close"] > b["open"]
            ):
                continue

            # 反慢爬过滤条件（严格因果 <= si）
            fac = factors[us.symbol]
            if cfg.min_smooth63 >= 0.0:
                sm = fac.smooth63[si]
                if math.isnan(sm) or sm < cfg.min_smooth63:
                    continue
            if cfg.min_smooth126 >= 0.0:
                sm = fac.smooth126[si]
                if math.isnan(sm) or sm < cfg.min_smooth126:
                    continue
            if cfg.min_bk_follow >= 0.0 or cfg.min_bk_mfe15 >= 0.0:
                nf, frate, nm, mfe15 = query_bk_fitness(fac, si, 504)
                if cfg.min_bk_follow >= 0.0 and nf >= cfg.min_bk_samples:
                    if math.isnan(frate) or frate < cfg.min_bk_follow:
                        continue
                if cfg.min_bk_mfe15 >= 0.0 and nm >= cfg.min_bk_samples:
                    if math.isnan(mfe15) or mfe15 < cfg.min_bk_mfe15:
                        continue

            pending.append(
                {
                    "symbol": us.symbol,
                    "sl": b["close"] - 2.0 * us.atr14[si],
                    "atr": us.atr14[si],
                    "rs": rs_val,
                    "sig_si": si,
                }
            )
            last_sig[us.symbol] = di

    assert lookahead_violations == 0, f"检测到未来函数违规: {lookahead_violations}"

    n_days = len(eq_curve)
    yrs = max(0.25, n_days / 252.0)
    ret_pct = (eq_curve[-1] / 10000.0 - 1.0) * 100.0
    cagr_pct = ((eq_curve[-1] / 10000.0) ** (1.0 / yrs) - 1.0) * 100.0
    calmar = (cagr_pct / (maxdd * 100.0)) if maxdd > 1e-6 else 0.0
    mu = sum(rets) / len(rets) if rets else 0.0
    sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / len(rets)) if rets else 0.0
    sharpe = (mu / sd * math.sqrt(252.0)) if sd > 1e-12 else 0.0

    n_tr = len(closed_trades)
    wins = [t for t in closed_trades if t["pnl"] > 0]
    losses = [t for t in closed_trades if t["pnl"] <= 0]
    gw = sum(t["pnl"] for t in wins)
    gl = sum(abs(t["pnl"]) for t in losses)
    pf = (gw / gl) if gl > 1e-9 else 0.0
    wr = (len(wins) / n_tr * 100.0) if n_tr > 0 else 0.0
    whip_rate = (sum(1 for t in losses if t["whipsaw"]) / len(losses) * 100.0) if losses else 0.0

    # 最大连亏 & 同票 90 交易日内连损次数
    max_ls = 0
    cur_ls = 0
    last_loss_di: Dict[str, int] = {}
    same_sym_consec = 0
    for t in closed_trades:
        if t["pnl"] <= 0:
            cur_ls += 1
            if cur_ls > max_ls:
                max_ls = cur_ls
            prev_di = last_loss_di.get(t["symbol"])
            if prev_di is not None and (t["exit_di"] - prev_di) <= 90:
                same_sym_consec += 1
            last_loss_di[t["symbol"]] = t["exit_di"]
        else:
            cur_ls = 0
            last_loss_di.pop(t["symbol"], None)

    return {
        "code": cfg.code,
        "label": cfg.label,
        "ret_pct": round(ret_pct, 1),
        "cagr_pct": round(cagr_pct, 1),
        "maxdd_pct": round(maxdd * 100.0, 2),
        "calmar": round(calmar, 2),
        "sharpe": round(sharpe, 2),
        "trades": n_tr,
        "wr_pct": round(wr, 1),
        "pf": round(pf, 2),
        "max_loss_streak": max_ls,
        "same_sym_whipsaw_90d": same_sym_consec,
        "whip_rate_pct": round(whip_rate, 1),
        "lookahead_violations": lookahead_violations,
    }


def build_pit_maps(
    all_stocks: List[ue.Sym],
    factors: Dict[str, SymFactors],
    qqq: ue.Sym,
    start: str,
    end: str,
    top_k: int = 28,
) -> Dict[str, Dict[str, Set[str]]]:
    """每季首交易日（严格用上一交易日数据，零未来函数）为 5 套 PIT 选池方案生成当日允许标的集合。"""
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    modes = ["PIT_LIQ", "PIT_ATR30_LIQ", "PIT_SMOOTH", "PIT_BK_FITNESS", "PIT_NO_JAGGED"]
    maps: Dict[str, Dict[str, Set[str]]] = {m: {} for m in modes}
    cur_sets: Dict[str, Set[str]] = {m: set() for m in modes}
    last_q = ""

    for di, ds in enumerate(dates):
        yr = ds[:4]
        mo = int(ds[5:7])
        q_key = f"{yr}-Q{(mo - 1) // 3 + 1}"
        if q_key != last_q:
            last_q = q_key
            ref_ds = dates[di - 1] if di > 0 else ds
            cands = []
            for us in all_stocks:
                si = us.by_date.get(ref_ds)
                if si is None or si < 200:
                    continue
                fac = factors[us.symbol]
                dv = fac.dv63[si]
                atr126 = fac.atr_med126[si]
                sm63 = fac.smooth63[si]
                if math.isnan(dv) or dv <= 0 or math.isnan(atr126):
                    continue
                nf, frate, nm, mfe15 = query_bk_fitness(fac, si, 504)
                cands.append(
                    {
                        "symbol": us.symbol,
                        "dv": dv,
                        "atr126": atr126,
                        "sm63": 0.0 if math.isnan(sm63) else sm63,
                        "nf": nf,
                        "frate": 0.5 if (nf < 2 or math.isnan(frate)) else frate,
                        "mfe15": 2.5 if (nm < 2 or math.isnan(mfe15)) else mfe15,
                    }
                )
            by_liq = sorted(cands, key=lambda x: -x["dv"])
            cur_sets["PIT_LIQ"] = {x["symbol"] for x in by_liq[:top_k]}

            liq_atr30 = [x for x in by_liq if x["atr126"] >= 3.0]
            cur_sets["PIT_ATR30_LIQ"] = {x["symbol"] for x in liq_atr30[:top_k]}

            top55 = by_liq[:55]
            by_sm = sorted(top55, key=lambda x: (-x["sm63"], -x["dv"]))
            cur_sets["PIT_SMOOTH"] = {x["symbol"] for x in by_sm[:top_k]}

            by_bk = sorted(top55, key=lambda x: (-(x["frate"] * 0.6 + min(5.0, x["mfe15"]) / 5.0 * 0.4), -x["dv"]))
            cur_sets["PIT_BK_FITNESS"] = {x["symbol"] for x in by_bk[:top_k]}

            no_jag = [
                x
                for x in by_liq
                if x["atr126"] >= 2.5 and not (x["nf"] >= 3 and x["frate"] < 0.35)
            ]
            cur_sets["PIT_NO_JAGGED"] = {x["symbol"] for x in no_jag[:top_k]}

        for m in modes:
            maps[m][ds] = cur_sets[m]
    return maps


def main() -> None:
    t0 = time.time()
    syms, tags, _meta = ue.load_all()
    qqq = syms["QQQUSDT"]
    spy = syms["SPYUSDT"]
    vix = syms["VIX"]
    regimes = ue.macro_regimes(qqq, vix, vix_thr=28.0)
    spy63 = ue.spy_r63_map(spy)

    all_non_etf = [
        s for sym, s in syms.items()
        if s.cat not in ("macro", "etf_pos", "etf_inv", "gold") and sym not in ("QQQUSDT", "SPYUSDT", "VIX")
    ]
    main34 = [s for sym, s in syms.items() if "main34" in tags[sym]]
    blue34 = [s for sym, s in syms.items() if "indep34" in tags[sym]]

    print(f"加载完成: 全部非ETF正股={len(all_non_etf)} 只, main34={len(main34)}, indep34={len(blue34)}")
    factors: Dict[str, SymFactors] = {}
    for sym, s in syms.items():
        if sym == "VIX":
            continue
        factors[sym] = precompute_factors(s)
    print(f"因果因子预计算完成 ({time.time() - t0:.1f}s)")

    # Part 1: 跨年预测力真相
    part1 = run_part1_persistence(all_non_etf, factors, regimes, spy63)

    # Part 2: 组合级消融
    cfgs = [
        FilterCfg("V0_BASE", "现网基线 (ATR≥2.5%)"),
        FilterCfg("F1_ATR30", "提高波动门槛 (ATR≥3.0%)", min_atr_pct=3.0),
        FilterCfg("F2_ATR30_70", "中高弹性区间 (3.0%≤ATR≤7.0%)", min_atr_pct=3.0, max_atr_pct=7.0),
        FilterCfg("F3_SM63_25", "过滤极锯齿 (ER63+R²≥25)", min_smooth63=25.0),
        FilterCfg("F4_SM63_40", "较强平滑过滤 (ER63+R²≥40)", min_smooth63=40.0),
        FilterCfg("F5_SM126_25", "半年平滑过滤 (ER126+R²≥25)", min_smooth126=25.0),
        FilterCfg("F6_BK_FOLLOW40", "近2年突破延续率≥40%", min_bk_follow=0.40),
        FilterCfg("F7_BK_MFE25", "近2年突破15日推进≥2.5ATR", min_bk_mfe15=2.5),
        FilterCfg("F8_COMBO", "组合 (ATR≥3.0% + 平滑≥25)", min_atr_pct=3.0, min_smooth63=25.0),
    ]
    part2: Dict[str, List[Dict[str, Any]]] = {
        "main34_10y_core": [],
        "main34_10y_sat_only": [],
        "main34_27y_core": [],
        "main34_oos_00_16": [],
        "blue34_10y_core": [],
    }
    for c in cfgs:
        part2["main34_10y_core"].append(run_portfolio(main34, factors, qqq, regimes, spy63, c, "2017-01-01", "2026-12-31"))
        c_sat = FilterCfg(**{**c.__dict__, "core_enabled": False})
        part2["main34_10y_sat_only"].append(run_portfolio(main34, factors, qqq, regimes, spy63, c_sat, "2017-01-01", "2026-12-31"))
        part2["main34_27y_core"].append(run_portfolio(main34, factors, qqq, regimes, spy63, c, "2000-01-01", "2026-12-31"))
        part2["main34_oos_00_16"].append(run_portfolio(main34, factors, qqq, regimes, spy63, c, "2000-01-01", "2016-12-31"))
        part2["blue34_10y_core"].append(run_portfolio(blue34, factors, qqq, regimes, spy63, c, "2017-01-01", "2026-12-31"))

    # Part 3: 宽池按时点季度 PIT 选池对照
    pit_maps_full = build_pit_maps(all_non_etf, factors, qqq, "2002-01-01", "2026-12-31", top_k=28)
    pit_labels = {
        "PIT_LIQ": "基线：流动性 Top28",
        "PIT_ATR30_LIQ": "避低波慢牛：流动性 Top28 且 ATR126≥3.0%",
        "PIT_SMOOTH": "追丝滑：流动性 Top55 按平滑度取 Top28",
        "PIT_BK_FITNESS": "按近2年突破延续率+MFE15 取 Top28",
        "PIT_NO_JAGGED": "剔除近2年高扫损(<35%)与低波(<2.5%)后取 Top28",
    }
    part3: Dict[str, List[Dict[str, Any]]] = {"pit_oos_02_16": [], "pit_10y_17_26": [], "pit_25y_02_26": []}
    for code, lbl in pit_labels.items():
        pc = FilterCfg(code, lbl, pit_map=pit_maps_full[code])
        part3["pit_oos_02_16"].append(run_portfolio(all_non_etf, factors, qqq, regimes, spy63, pc, "2002-01-01", "2016-12-31"))
        part3["pit_10y_17_26"].append(run_portfolio(all_non_etf, factors, qqq, regimes, spy63, pc, "2017-01-01", "2026-12-31"))
        part3["pit_25y_02_26"].append(run_portfolio(all_non_etf, factors, qqq, regimes, spy63, pc, "2002-01-01", "2026-12-31"))

    out_path = ROOT / "backtest" / "results_us_v4_anti_whipsaw_selection_cert.json"
    out_path.write_text(
        json.dumps({"part1_persistence": part1, "part2_ablation": part2, "part3_pit": part3}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"\n全部实验完成 ({time.time() - t0:.1f}s)，已落盘 {out_path}")
    print("\n=== PART 1: 单票跨年预测力 (2001-2026 全样本) ===")
    for fn, st in part1["full_2001_2026"].items():
        b_low = st["buckets"]["低1/3"]
        b_mid = st["buckets"]["中1/3"]
        b_hi = st["buckets"]["高1/3"]
        print(
            f"{fn:<14} N={st['n_obs']:<4} IC(AvgR)={st['ic_avg_r']:+.4f} IC(WR)={st['ic_wr']:+.4f} IC(Whip)={st['ic_whip']:+.4f} | "
            f"低1/3: WR={b_low['wr_pct']}% PF={b_low['pf']} Whip={b_low['whip_rate_pct']}% | "
            f"中1/3: WR={b_mid['wr_pct']}% PF={b_mid['pf']} Whip={b_mid['whip_rate_pct']}% | "
            f"高1/3: WR={b_hi['wr_pct']}% PF={b_hi['pf']} Whip={b_hi['whip_rate_pct']}%"
        )

    print("\n=== PART 2: MAIN34 近10年(含QQQ) vs 2000-2016 样本外 ===")
    for r10, roos, rsat in zip(part2["main34_10y_core"], part2["main34_oos_00_16"], part2["main34_10y_sat_only"]):
        print(
            f"{r10['code']:<15} 10Y={r10['ret_pct']:+7.1f}% DD={r10['maxdd_pct']:5.2f}% Cal={r10['calmar']:4.2f} "
            f"WR={r10['wr_pct']:4.1f}% 同票连损={r10['same_sym_whipsaw_90d']:2d} 踏空={r10['whip_rate_pct']:4.1f}% | "
            f"纯卫星={rsat['ret_pct']:+6.1f}% | OOS(00-16)={roos['ret_pct']:+6.1f}% DD={roos['maxdd_pct']:5.2f}% 同票连损={roos['same_sym_whipsaw_90d']:2d}"
        )

    print("\n=== PART 3: 宽池季度 PIT 选池对照 (2002-2016 样本外 vs 2017-2026 近10年) ===")
    for roos, r10 in zip(part3["pit_oos_02_16"], part3["pit_10y_17_26"]):
        print(
            f"{r10['code']:<15} OOS(02-16)={roos['ret_pct']:+6.1f}% DD={roos['maxdd_pct']:5.2f}% Cal={roos['calmar']:4.2f} 同票连损={roos['same_sym_whipsaw_90d']:2d} | "
            f"10Y(17-26)={r10['ret_pct']:+7.1f}% DD={r10['maxdd_pct']:5.2f}% Cal={r10['calmar']:4.2f} WR={r10['wr_pct']:4.1f}% 同票连损={r10['same_sym_whipsaw_90d']:2d}"
        )


if __name__ == "__main__":
    main()
