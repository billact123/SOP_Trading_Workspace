"""A2（失败突破早退）与 A3（竞争相关性排序）零未来函数洁净室认证引擎（含 A1_US_150 耦合评估）。

严格纪律：
1. 零修改 bot/、pine/、cleanroom_core.py、run_a1_h1_cert.py 等任何现有文件；
2. 基线模式下断言与 cleanroom_core.run_clean_us / run_clean_crypto 逐日净值误差 == 0.0；
3. 美股双截点（2012-12-31 / 2022-06-30）与加密双截点（2023-06-30 / 2024-12-31）物理切片原始数据断言误差 == 0.0；
4. 单变量先行：先分别独立认证 A2（美股/加密）与 A3（美股），再与已锁定的 A1_US_150 耦合对比；
5. 输出完整 JSON 至 backtest/results_a2_a3_cert.json。
"""
from __future__ import annotations

import bisect
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
CR_DIR = ROOT / "backtest" / "audit_2adb957_cleanroom"
for _p in (str(CR_DIR), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from cleanroom_core import (  # noqa: E402
    CORE6,
    CUSTOM_8_SECTOR_MAP,
    OFFICIAL_GICS11_SECTOR_MAP,
    CleanCoinData,
    CleanCryptoCfg,
    CleanUsCfg,
    CleanUsSym,
    build_clean_spy_r63,
    build_clean_us_macro,
    clean_splice_crypto,
    load_all_clean_us_data,
    run_clean_crypto,
    run_clean_joint,
    run_clean_us,
    summarize_curve,
)
from run_a1_h1_cert import (  # noqa: E402
    US_CRISIS_WINDOWS,
    US_END,
    US_POOLS,
    US_START,
    coupled_bootstrap_5000,
    evaluate_redlines,
    load_crypto_bundle,
    make_us_pools,
    paired_top5_winner_check,
    run_us_a1_h1,
    slice_window_ret_dd,
    strip_priv,
)


# ── 1. 严格因果 60 日收益率相关性计算（仅使用 < ds 历史） ──────────────────────


def build_ret_maps(all_us: Dict[str, CleanUsSym]) -> Dict[str, Dict[str, float]]:
    """为每只美股构建 date -> 当日收益率映射（使用 prev_close -> close）。"""
    out: Dict[str, Dict[str, float]] = {}
    for sym, us in all_us.items():
        rm: Dict[str, float] = {}
        for i in range(1, len(us.bars)):
            c0 = us.close[i - 1]
            c1 = us.close[i]
            if c0 > 0.0 and math.isfinite(c0) and math.isfinite(c1):
                rm[us.bars[i]["date"]] = (c1 / c0) - 1.0
        out[sym] = rm
    return out


def causal_pair_corr(
    sym_a: str,
    sym_b: str,
    prior_dates: List[str],
    ret_maps: Dict[str, Dict[str, float]],
    cache: Dict[Tuple[str, str, str], float],
    min_obs: int = 30,
) -> float:
    """基于严格早于决策日的 prior_dates（最多 60 日）计算 Pearson 相关系数，带记忆化缓存。"""
    if sym_a == sym_b:
        return 1.0
    if not prior_dates:
        return 0.0
    last_d = prior_dates[-1]
    k = (sym_a, sym_b, last_d) if sym_a < sym_b else (sym_b, sym_a, last_d)
    hit = cache.get(k)
    if hit is not None:
        return hit
    ra_map = ret_maps.get(sym_a)
    rb_map = ret_maps.get(sym_b)
    if not ra_map or not rb_map:
        cache[k] = 0.0
        return 0.0
    xs: List[float] = []
    ys: List[float] = []
    for d in prior_dates:
        va = ra_map.get(d)
        vb = rb_map.get(d)
        if va is not None and vb is not None:
            xs.append(va)
            ys.append(vb)
    n = len(xs)
    if n < min_obs:
        cache[k] = 0.0
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    num = 0.0
    dx2 = 0.0
    dy2 = 0.0
    for x, y in zip(xs, ys):
        dx = x - mx
        dy = y - my
        num += dx * dy
        dx2 += dx * dx
        dy2 += dy * dy
    den = math.sqrt(dx2 * dy2)
    rho = (num / den) if den > 1e-12 else 0.0
    cache[k] = rho
    return rho


def rs_percentiles(cands: List[Dict[str, Any]]) -> Dict[str, float]:
    """计算竞争候选的横截面 RS63 分位（0.0..1.0，平局取平均秩）。"""
    m = len(cands)
    if m <= 1:
        return {c["symbol"]: 1.0 for c in cands}
    ordered = sorted(cands, key=lambda x: (x["rs"], x["symbol"]))
    out: Dict[str, float] = {}
    i = 0
    while i < m:
        j = i + 1
        while j < m and ordered[j]["rs"] == ordered[i]["rs"]:
            j += 1
        avg_rank = 0.5 * (i + (j - 1))
        pct = avg_rank / float(m - 1)
        for k in range(i, j):
            out[ordered[k]["symbol"]] = pct
        i = j
    return out


# ── 2. 美股 A1 / A2 / A3 洁净室引擎（1:1 复刻 run_clean_us） ───────────────────


def run_us_a2_a3(
    pool: List[CleanUsSym],
    qqq: CleanUsSym,
    regimes: Dict[str, int],
    sh_map: Dict[str, float],
    spy63: Dict[str, float],
    cfg: CleanUsCfg,
    start: str,
    end: str,
    *,
    a1_cap_mult: Optional[float] = None,
    a2_window: Optional[int] = None,
    a2_consec: int = 2,
    a3_corr_lam: Optional[float] = None,
    ret_maps: Optional[Dict[str, Dict[str, float]]] = None,
    corr_cache: Optional[Dict[Tuple[str, str, str], float]] = None,
    record_details: bool = False,
) -> Dict[str, Any]:
    """扩展自 cleanroom_core.run_clean_us；支持单变量或组合开启 A1 / A2 / A3。"""
    sec_dict = OFFICIAL_GICS11_SECTOR_MAP if cfg.sector_map_mode == "GICS11" else CUSTOM_8_SECTOR_MAP
    eff_pool = [s for s in pool if s.symbol not in cfg.exclude_symbols]
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    all_qqq_dates = [b["date"] for b in qqq.bars]
    by = {s.symbol: s for s in eff_pool}
    if a3_corr_lam is not None and ret_maps is None:
        ret_maps = build_ret_maps({s.symbol: s for s in eff_pool})
    local_cache: Dict[Tuple[str, str, str], float] = corr_cache if corr_cache is not None else {}

    cash = 10000.0
    core_qty = 0.0
    active: Dict[str, Dict[str, Any]] = {}
    last_sig: Dict[str, int] = {}
    pending: List[Dict[str, Any]] = []
    peak = 10000.0
    latched = False
    trips = 0
    trades = 0
    wins = 0
    gross_win = 0.0
    gross_loss = 0.0
    eq_series: List[float] = []
    idle_series: List[float] = []
    pnl_by_sym: Dict[str, float] = {}
    trade_log: List[Dict[str, Any]] = []
    sum_entry_risk_pct = 0.0
    entry_cnt = 0

    # A1 / A2 / A3 诊断统计
    a1_capped_trades = 0
    a2_exit_trades = 0
    a2_exit_rs: List[float] = []
    a2_false_exits_20d = 0
    a3_compete_days = 0
    a3_order_changed_days = 0

    last_rebal_key = -1
    pit_allowed: Optional[Set[str]] = None
    broad_stocks = [s for s in eff_pool if s.cat != "etf_pos" and s.symbol != "QQQUSDT"]

    def leg_fee(notional: float) -> float:
        if notional <= 0.0:
            return 0.0
        f = notional * cfg.fee_side
        return max(cfg.min_leg_fee_usd, f) if cfg.min_leg_fee_usd > 0 else f

    def close_position_record(sym: str, p: Dict[str, Any], ds: str, si: Optional[int], ex_raw: float, is_gap: bool, tag: str) -> None:
        nonlocal cash, trades, wins, gross_win, gross_loss, a1_capped_trades, a2_exit_trades, a2_false_exits_20d
        ex = ex_raw * (1.0 - cfg.slip_side)
        ex_not = p["qty"] * ex
        ent_not = p["qty"] * p["entry"]
        pnl = (ex_not - leg_fee(ex_not)) - (ent_not + leg_fee(ent_not))
        pnl_by_sym[sym] = pnl_by_sym.get(sym, 0.0) + pnl
        if pnl > 0:
            wins += 1
            gross_win += pnl
        else:
            gross_loss += abs(pnl)
        cash += ex_not - leg_fee(ex_not)
        trades += 1
        r_mult = (ex - p["entry"]) / max(p["init_dist"], 1e-9)
        if p.get("was_a1_capped"):
            a1_capped_trades += 1
        if tag == "A2_FAIL_EXIT":
            a2_exit_trades += 1
            a2_exit_rs.append(r_mult)
            if si is not None:
                us = by[sym]
                target_rebound = p["entry"] + 2.0 * p["init_dist"]
                end_j = min(len(us.bars), si + 21)
                if any(us.close[j] >= target_rebound for j in range(si + 1, end_j)):
                    a2_false_exits_20d += 1
        if record_details:
            trade_log.append({
                "sym": sym, "sec": p["sec"], "sec_cnt": p["sec_cnt_at_entry"],
                "entry_ds": p["entry_ds"], "exit_ds": ds,
                "rs_at_sig": round(p["rs_at_sig"], 4),
                "budget_risk_pct": round(p["budget_risk_pct"], 3),
                "pnl_usd": round(pnl, 2),
                "pnl_pct_eq": round(pnl / max(p["entry_eq"], 1e-9) * 100.0, 3),
                "ret_pct": round((ex / p["entry"] - 1.0) * 100.0, 2),
                "r_mult": round(r_mult, 3),
                "is_gap_sl": is_gap,
                "exit_tag": tag,
            })

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        prev_ds = dates[di - 1] if di > 0 else None
        sh_frac = sh_map.get(prev_ds, 1.0) if prev_ds is not None else 1.0

        # PIT 选池更新（严格只使用 < si 的历史数据）
        if cfg.pit_mode in ("PIT_TOP30_DV_ANNUAL", "PIT_TOP30_DV_SEMI", "PIT_TOP30_DV_VOL"):
            semi = cfg.pit_mode == "PIT_TOP30_DV_SEMI"
            rk = (qb["year"] * 10 + (1 if qb["month"] <= 6 else 2)) if semi else qb["year"]
            if rk != last_rebal_key:
                last_rebal_key = rk
                scored: List[Tuple[float, str]] = []
                for us in broad_stocks:
                    si = us.by_date.get(ds)
                    if si is None or si < 200:
                        continue
                    look_dv = min(126, si)
                    dvs = sorted(us.close[si - 1 - k] * us.vol[si - 1 - k] for k in range(look_dv))
                    med_dv = dvs[look_dv // 2]
                    if cfg.pit_mode == "PIT_TOP30_DV_VOL":
                        look_v = min(60, si)
                        aps = [us.atrpct[si - 1 - k] for k in range(look_v) if not math.isnan(us.atrpct[si - 1 - k])]
                        if not aps or (sum(aps) / len(aps)) < 2.0:
                            continue
                    scored.append((med_dv, us.symbol))
                scored.sort(reverse=True)
                pit_allowed = {sym for _, sym in scored[:30]}

        # 0) A2 开盘优先平仓（次日 09:32 腾槽与释放现金）
        if a2_window is not None:
            a2_due = [s for s, p in active.items() if p.get("pending_a2_exit")]
            for sym in a2_due:
                p = active[sym]
                us = by[sym]
                si = us.by_date.get(ds)
                if si is None:
                    continue
                op_px = us.bars[si]["open"]
                close_position_record(sym, p, ds, si, op_px, op_px <= p["cur_sl"], "A2_FAIL_EXIT")
                del active[sym]

        # 1) 深熊或熔断清零 QQQ
        if (sh_frac <= 0.0 or latched) and core_qty > 0.0:
            sell_not = core_qty * qb["open"] * (1.0 - cfg.slip_side)
            cash += sell_not - leg_fee(sell_not)
            core_qty = 0.0

        # 2) 开盘净值与 H1_US 降档
        open_eq = cash + core_qty * qb["open"]
        sat_not = 0.0
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            px = us.bars[si]["open"] if si is not None else p["entry"]
            open_eq += p["qty"] * px
            sat_not += p["qty"] * px

        risk_mult, core_cap = 1.0, 1.0
        if cfg.dd_throttle and peak > 0 and (not latched):
            dd_now = (peak - open_eq) / peak
            if dd_now >= cfg.d2:
                risk_mult, core_cap = cfg.r2, cfg.c2
            elif dd_now >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1

        # 3) 卫星次日开盘成交（A3 仅在候选数 > 空槽时激活）
        if pending and (not latched):
            base_sorted = sorted(pending, key=lambda x: (-x["rs"], x["symbol"]))
            cntA = len(active)
            free_slots = cfg.max_slots_a - cntA
            elig = [
                c for c in base_sorted
                if c["symbol"] not in active
                and (pit_allowed is None or c["symbol"] in pit_allowed)
                and by[c["symbol"]].by_date.get(ds) is not None
            ]
            use_a3 = (a3_corr_lam is not None) and (free_slots > 0) and (len(elig) > free_slots)
            if use_a3:
                a3_compete_days += 1
                pct_map = rs_percentiles(elig)
                prior_dates = all_qqq_dates[max(0, qi - 60) : qi]
                remaining = list(elig)
                base_pick_syms = [c["symbol"] for c in elig[:free_slots]]
                chosen_syms: List[str] = []
                while remaining and cntA < cfg.max_slots_a:
                    best_idx = 0
                    best_key: Optional[Tuple[float, float, str]] = None
                    active_syms = list(active.keys())
                    for idx, cand in enumerate(remaining):
                        sym = cand["symbol"]
                        if active_syms and ret_maps is not None:
                            rho_max = max(
                                causal_pair_corr(sym, a_sym, prior_dates, ret_maps, local_cache)
                                for a_sym in active_syms
                            )
                        else:
                            rho_max = 0.0
                        sc = pct_map[sym] - float(a3_corr_lam) * max(0.0, rho_max)
                        key = (-sc, -cand["rs"], sym)
                        if best_key is None or key < best_key:
                            best_key = key
                            best_idx = idx
                    c = remaining.pop(best_idx)
                    sec = sec_dict.get(c["symbol"], "其他")
                    sec_cnt = sum(1 for p in active.values() if sec_dict.get(p["symbol"], "其他") == sec)
                    if sec_cnt >= cfg.max_per_sector:
                        continue
                    us = by[c["symbol"]]
                    si = us.by_date.get(ds)
                    if si is None:
                        continue
                    ent = us.bars[si]["open"] * (1.0 + cfg.slip_side)
                    sd = ent - c["sl"]
                    if sd <= 0 or sd < 0.5 * c["atr"] or sd > 5.0 * c["atr"]:
                        continue
                    sec_scale = cfg.sector_scales[min(sec_cnt, 2)]
                    tilt_scale = (1.75 / 1.50) if c["rs"] >= 0.30 else ((1.20 / 1.50) if c["rs"] < 0.10 else 1.0)
                    risk_usd = open_eq * cfg.risk_pct * risk_mult * sec_scale * tilt_scale
                    raw_not = (risk_usd / sd) * ent
                    target = min(raw_not, min(open_eq * 0.50, max(0.0, open_eq * 1.0 - sat_not)))
                    if target < 50.0:
                        continue
                    need = target + leg_fee(target)
                    if cash < need and core_qty > 0.0:
                        deficit = need - cash
                        q_sell_px = qb["open"] * (1.0 - cfg.slip_side)
                        sq = min(core_qty, deficit / (q_sell_px * (1.0 - cfg.fee_side)))
                        if sq > 0.0:
                            s_not = sq * q_sell_px
                            cash += s_not - leg_fee(s_not)
                            core_qty -= sq
                            if core_qty < 1e-8:
                                core_qty = 0.0
                    afford = (cash - cfg.min_leg_fee_usd) if (cfg.min_leg_fee_usd > 0 and cash * cfg.fee_side < cfg.min_leg_fee_usd) else (cash / (1.0 + cfg.fee_side))
                    final = min(target, max(0.0, afford))
                    if final < 50.0:
                        continue
                    qty = final / ent
                    cash -= (final + leg_fee(final))
                    eff_r_no_h1 = cfg.risk_pct * sec_scale * tilt_scale
                    active[c["symbol"]] = {
                        "symbol": c["symbol"], "qty": qty, "entry": ent, "init_dist": sd,
                        "entry_atr": c["atr"], "cur_sl": c["sl"], "peak": ent,
                        "entry_i": si, "entry_ds": ds, "entry_eq": open_eq,
                        "rs_at_sig": c["rs"], "sec": sec, "sec_cnt_at_entry": sec_cnt,
                        "budget_risk_pct": eff_r_no_h1 * risk_mult * 100.0,
                        "breakout_b": c["breakout_b"], "consec_fail": 0,
                        "pending_a2_exit": False, "was_a1_capped": False,
                    }
                    sat_not += final
                    cntA += 1
                    sum_entry_risk_pct += eff_r_no_h1 * 100.0
                    entry_cnt += 1
                    chosen_syms.append(c["symbol"])
                if chosen_syms != base_pick_syms[: len(chosen_syms)]:
                    a3_order_changed_days += 1
            else:
                for c in base_sorted:
                    if c["symbol"] in active or cntA >= cfg.max_slots_a:
                        continue
                    if pit_allowed is not None and c["symbol"] not in pit_allowed:
                        continue
                    sec = sec_dict.get(c["symbol"], "其他")
                    sec_cnt = sum(1 for p in active.values() if sec_dict.get(p["symbol"], "其他") == sec)
                    if sec_cnt >= cfg.max_per_sector:
                        continue
                    us = by[c["symbol"]]
                    si = us.by_date.get(ds)
                    if si is None:
                        continue
                    ent = us.bars[si]["open"] * (1.0 + cfg.slip_side)
                    sd = ent - c["sl"]
                    if sd <= 0 or sd < 0.5 * c["atr"] or sd > 5.0 * c["atr"]:
                        continue
                    sec_scale = cfg.sector_scales[min(sec_cnt, 2)]
                    tilt_scale = 1.0
                    if cfg.tilt_mode == "RS_MILD":
                        tilt_scale = (1.75 / 1.50) if c["rs"] >= 0.30 else ((1.20 / 1.50) if c["rs"] < 0.10 else 1.0)
                    elif cfg.tilt_mode == "RS_STRONG":
                        tilt_scale = (2.00 / 1.50) if c["rs"] >= 0.30 else ((1.00 / 1.50) if c["rs"] < 0.10 else 1.0)
                    risk_usd = open_eq * cfg.risk_pct * risk_mult * sec_scale * tilt_scale
                    raw_not = (risk_usd / sd) * ent
                    target = min(raw_not, min(open_eq * 0.50, max(0.0, open_eq * 1.0 - sat_not)))
                    if target < 50.0:
                        continue
                    need = target + leg_fee(target)
                    if cash < need and core_qty > 0.0:
                        deficit = need - cash
                        q_sell_px = qb["open"] * (1.0 - cfg.slip_side)
                        sq = min(core_qty, deficit / (q_sell_px * (1.0 - cfg.fee_side)))
                        if sq > 0.0:
                            s_not = sq * q_sell_px
                            cash += s_not - leg_fee(s_not)
                            core_qty -= sq
                            if core_qty < 1e-8:
                                core_qty = 0.0
                    afford = (cash - cfg.min_leg_fee_usd) if (cfg.min_leg_fee_usd > 0 and cash * cfg.fee_side < cfg.min_leg_fee_usd) else (cash / (1.0 + cfg.fee_side))
                    final = min(target, max(0.0, afford))
                    if final < 50.0:
                        continue
                    qty = final / ent
                    cash -= (final + leg_fee(final))
                    eff_r_no_h1 = cfg.risk_pct * sec_scale * tilt_scale
                    active[c["symbol"]] = {
                        "symbol": c["symbol"], "qty": qty, "entry": ent, "init_dist": sd,
                        "entry_atr": c["atr"], "cur_sl": c["sl"], "peak": ent,
                        "entry_i": si, "entry_ds": ds, "entry_eq": open_eq,
                        "rs_at_sig": c["rs"], "sec": sec, "sec_cnt_at_entry": sec_cnt,
                        "budget_risk_pct": eff_r_no_h1 * risk_mult * 100.0,
                        "breakout_b": c["breakout_b"], "consec_fail": 0,
                        "pending_a2_exit": False, "was_a1_capped": False,
                    }
                    sat_not += final
                    cntA += 1
                    sum_entry_risk_pct += eff_r_no_h1 * 100.0
                    entry_cnt += 1
        pending = []

        # 4) QQQ 核卫扫入
        eff_sh = min(sh_frac, core_cap) if (sh_frac > 0.0 and core_cap < 1.0) else sh_frac
        if (not latched) and eff_sh > 0.0:
            open_eq2 = cash + core_qty * qb["open"]
            sat_val = 0.0
            for p in active.values():
                us = by[p["symbol"]]
                si = us.by_date.get(ds)
                px = us.bars[si]["open"] if si is not None else p["entry"]
                open_eq2 += p["qty"] * px
                sat_val += p["qty"] * px
            cur_q = core_qty * qb["open"]
            free = max(0.0, open_eq2 - sat_val)
            tgt = free * eff_sh
            diff = tgt - cur_q
            if (cur_q <= 1e-6 and tgt >= 0.05 * open_eq2) or abs(diff) >= 0.05 * open_eq2:
                if diff > 0.0:
                    afford_q = (cash - cfg.min_leg_fee_usd) if (cfg.min_leg_fee_usd > 0 and cash * cfg.fee_side < cfg.min_leg_fee_usd) else (cash / (1.0 + cfg.fee_side))
                    buy = min(diff, max(0.0, afford_q))
                    if buy >= 50.0:
                        core_qty += buy / (qb["open"] * (1.0 + cfg.slip_side))
                        cash -= (buy + leg_fee(buy))
                elif core_qty > 0.0:
                    sell = min(-diff, cur_q)
                    sq = min(core_qty, sell / qb["open"])
                    if sq > 0.0:
                        s_not = sq * qb["open"] * (1.0 - cfg.slip_side)
                        cash += s_not - leg_fee(s_not)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0

        # 5) 盘中硬止损
        closed: List[str] = []
        for sym, p in active.items():
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None or si <= p["entry_i"]:
                continue
            b = us.bars[si]
            if b["low"] <= p["cur_sl"]:
                is_gap = b["open"] <= p["cur_sl"]
                ex_raw = min(b["open"], p["cur_sl"]) if is_gap else p["cur_sl"]
                close_position_record(sym, p, ds, si, ex_raw, is_gap, "SL_GAP" if is_gap else "SL_HIT")
                closed.append(sym)
        for s in closed:
            del active[s]

        # 6) 收盘盯市
        qqq_val = core_qty * qb["close"]
        sat_close = 0.0
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            px = us.bars[si]["close"] if si is not None else p["entry"]
            sat_close += p["qty"] * px
        close_eq = cash + qqq_val + sat_close
        if close_eq > peak:
            peak = close_eq
        if (not latched) and cfg.breaker_dd > 0 and peak > 0 and (peak - close_eq) / peak >= cfg.breaker_dd:
            latched = True
            trips += 1

        eq_series.append(close_eq)
        idle_series.append(max(0.0, cash) / max(close_eq, 1e-9))

        # 7) 收盘后移损、A2 失败突破检测与信号扫描
        if latched:
            continue
        reg = regimes.get(ds, 2)
        sp_r = spy63.get(ds, math.nan)
        for us in eff_pool:
            si = us.by_date.get(ds)
            if si is None:
                continue
            b = us.bars[si]
            if us.symbol in active:
                p = active[us.symbol]
                # A2：前 a2_window 根完整交易日（入场当日收盘为第 1 根）
                if a2_window is not None and not p.get("pending_a2_exit"):
                    bars_held = si - p["entry_i"] + 1
                    if 1 <= bars_held <= a2_window:
                        if b["close"] < p["breakout_b"]:
                            p["consec_fail"] += 1
                            if p["consec_fail"] >= a2_consec:
                                p["pending_a2_exit"] = True
                        else:
                            p["consec_fail"] = 0
                if si > p["entry_i"] and not math.isnan(us.atr14[si]):
                    if b["high"] > p["peak"]:
                        p["peak"] = b["high"]
                    eff_atr = us.atr14[si]
                    if a1_cap_mult is not None:
                        cap_atr = a1_cap_mult * p["entry_atr"]
                        if eff_atr > cap_atr:
                            eff_atr = cap_atr
                            p["was_a1_capped"] = True
                    nsl = p["peak"] - 3.5 * eff_atr
                    if nsl > p["cur_sl"]:
                        p["cur_sl"] = nsl
                continue
            if us.symbol == "QQQUSDT":
                continue
            if pit_allowed is not None and us.symbol not in pit_allowed:
                continue
            if (
                si < 200 or math.isnan(us.ema100[si]) or math.isnan(us.ema200[si])
                or math.isnan(us.atr14[si]) or us.atr14[si] <= 0
                or math.isnan(us.hh40[si]) or math.isnan(us.rsi2[si]) or math.isnan(us.sma5[si])
            ):
                continue
            if math.isnan(us.atrpct[si]) or us.atrpct[si] < 2.5:
                continue
            if us.symbol in last_sig and (di - last_sig[us.symbol] < 3):
                continue
            my_r = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
            rs_ok = math.isnan(sp_r) or (not math.isnan(my_r) and my_r >= sp_r)
            rs_val = (my_r - sp_r) if (not math.isnan(my_r) and not math.isnan(sp_r)) else 0.0
            is_etf = us.cat == "etf_pos"
            reg1_ok = (reg != 1) or (rs_val >= 0.15)
            vol_ok = (not math.isnan(us.volsma20[si]) and us.volsma20[si] > 0 and b["volume"] >= 1.2 * us.volsma20[si])
            if (not is_etf) and (reg >= 1) and reg1_ok and vol_ok and b["close"] > us.ema100[si] and b["close"] > b["open"] and rs_ok and b["close"] > us.hh40[si]:
                pending.append({
                    "symbol": us.symbol, "sl": b["close"] - 2.0 * us.atr14[si],
                    "atr": us.atr14[si], "rs": rs_val, "er63": us.er63[si],
                    "breakout_b": us.hh40[si], "sig_si": si, "sig_ds": ds,
                })
                last_sig[us.symbol] = di

    summary = summarize_curve(dates, eq_series, bars_per_year=252.0)
    summary.update({
        "code": cfg.code,
        "trades": trades,
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "profit_factor": round(gross_win / max(gross_loss, 1e-9), 2),
        "trips": trips,
        "avg_entry_risk_pct": round(sum_entry_risk_pct / max(1, entry_cnt), 3),
        "a1_capped_trades": a1_capped_trades,
        "a2_exit_trades": a2_exit_trades,
        "a2_avg_exit_r": round(sum(a2_exit_rs) / len(a2_exit_rs), 3) if a2_exit_rs else 0.0,
        "a2_false_exit_20d_pct": round(a2_false_exits_20d / len(a2_exit_rs) * 100.0, 1) if a2_exit_rs else 0.0,
        "a3_compete_days": a3_compete_days,
        "a3_order_changed_days": a3_order_changed_days,
        "_dates": dates,
        "_eq": eq_series,
        "_idle_frac": idle_series,
        "_trade_log": trade_log,
    })
    return summary


# ── 3. 加密 A2 洁净室引擎（仅作用于 DC40，多空镜像，V6 100% 隔离） ──────────────


def run_crypto_a2(
    coins_by_dc: Dict[int, Dict[str, CleanCoinData]],
    btc_atrp_map: Dict[int, float],
    funding_by_sym: Dict[str, Tuple[List[int], List[float]]],
    start_ms: int,
    end_ms: int,
    cfg: CleanCryptoCfg,
    *,
    a2_window: Optional[int] = None,
    a2_consec: int = 2,
    a2_exit_sl_slip: bool = False,
    record_details: bool = False,
) -> Dict[str, Any]:
    coins = {s: c for s, c in coins_by_dc[cfg.dc_len].items() if s not in cfg.exclude_symbols}
    all_ts = sorted({b.open_ms for cd in coins.values() for b in cd.b4h if start_ms <= b.open_ms < end_ms})

    eq = 10000.0
    peak = eq
    latched = False
    trips = 0
    trades = 0
    wins = 0
    gross_win = 0.0
    gross_loss = 0.0
    total_funding = 0.0
    a2_exit_trades = 0
    a2_exit_rs: List[float] = []

    open_map: Dict[str, Dict[str, Any]] = {}
    pending: List[Dict[str, Any]] = []
    last_sig: Dict[str, int] = {}
    last_loss_bar: Dict[str, int] = {}

    daily_eq: Dict[str, float] = {}
    daily_free: Dict[str, float] = {}
    trade_log: List[Dict[str, Any]] = []

    def calc_funding(sym: str, entry_ms: int, exit_ms: int, direction: int, notional: float) -> float:
        fs = funding_by_sym.get(sym)
        has_real = False
        sr = 0.0
        if fs and fs[0]:
            times, rates = fs
            i = bisect.bisect_right(times, entry_ms)
            while i < len(times) and times[i] <= exit_ms:
                sr += rates[i]
                has_real = True
                i += 1
        if has_real:
            return (notional * sr) if direction == 1 else (-notional * sr)
        if cfg.synthetic_8h_fund_rate is not None and exit_ms > entry_ms:
            eight_h = 8 * 3600 * 1000
            first_settle = ((entry_ms // eight_h) + 1) * eight_h
            n_settles = max(0, (exit_ms - first_settle) // eight_h + 1) if exit_ms >= first_settle else 0
            tot_r = n_settles * cfg.synthetic_8h_fund_rate
            if cfg.synthetic_fund_short_receives:
                return (notional * tot_r) if direction == 1 else (-notional * tot_r)
            return notional * abs(tot_r)
        return 0.0

    for ts in all_ts:
        cur_mtm = eq
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                cur_mtm += p["dir"] * p["qty"] * (cd.b4h[bi].open - p["entry"])
        risk_mult = 1.0
        if cfg.dd_throttle and peak > 0 and (not latched):
            dd_now = (peak - cur_mtm) / peak
            if dd_now >= cfg.d2:
                risk_mult = cfg.m2
            elif dd_now >= cfg.d1:
                risk_mult = cfg.m1

        # 0) A2 开盘优先平仓（释放槽位）
        if a2_window is not None:
            a2_due = [s for s, p in open_map.items() if p.get("pending_a2_exit")]
            for sym in a2_due:
                p = open_map[sym]
                cd = coins[sym]
                bi = cd.idx4h.get(ts)
                if bi is None:
                    continue
                bar = cd.b4h[bi]
                ex = bar.open
                slip = (cfg.sl_slip if a2_exit_sl_slip else 0.0) + cfg.extra_all_exit_slip
                if slip != 0.0:
                    ex = ex * (1.0 - slip) if p["dir"] == 1 else ex * (1.0 + slip)
                gross = p["dir"] * p["qty"] * (ex - p["entry"])
                fees = p["qty"] * (p["entry"] + ex) * cfg.fee_side
                fund = calc_funding(sym, p["entry_ms"], bar.open_ms, p["dir"], p["notional"])
                net_pnl = gross - fees - fund
                eq += net_pnl
                total_funding += fund
                trades += 1
                a2_exit_trades += 1
                r_m = (p["dir"] * (ex - p["entry"])) / max(p["init_dist"], 1e-9)
                a2_exit_rs.append(r_m)
                if net_pnl > 0:
                    wins += 1
                    gross_win += net_pnl
                else:
                    gross_loss += abs(net_pnl)
                    last_loss_bar[sym] = bi
                if record_details:
                    trade_log.append({
                        "sym": sym, "eng": p["eng"], "dir": p["dir"],
                        "entry_ms": p["entry_ms"], "exit_ms": bar.open_ms,
                        "date": bar.date_str, "net_pnl": net_pnl,
                        "pnl_pct_eq": net_pnl / max(p["entry_eq"], 1e-9) * 100.0,
                        "r_mult": r_m, "exit_tag": "A2_FAIL_EXIT",
                    })
                del open_map[sym]

        # 1) 执行挂单
        if pending and (not latched):
            due = sorted([p for p in pending if p["entry_ms"] == ts], key=lambda x: -x["score"])
            pending = [p for p in pending if p["entry_ms"] > ts]
            for c in due:
                if c["sym"] in open_map or len(open_map) >= 3:
                    continue
                d = c["dir"]
                same_dir_cnt = sum(1 for op in open_map.values() if op["dir"] == d)
                if same_dir_cnt >= cfg.max_same_dir:
                    continue
                if c["eng"] == "DC":
                    dc_cnt = sum(1 for op in open_map.values() if op["eng"] == "DC")
                    if dc_cnt >= cfg.dc_max_slots:
                        continue
                ent = c["entry_open"]
                dist = (ent - c["sl"]) if d == 1 else (c["sl"] - ent)
                if dist <= 0 or dist < 0.5 * c["atr"] or dist > 5.0 * c["atr"]:
                    continue
                cur_not = sum(p["notional"] for p in open_map.values())
                avail = eq * 3.0 - cur_not
                if avail <= 50.0:
                    continue
                dir_scale = cfg.same_dir_scales[min(same_dir_cnt, 2)]
                eng_scale = cfg.dc_risk_mult if c["eng"] == "DC" else 1.0
                side_scale = cfg.short_risk_mult if d == -1 else 1.0
                eff_risk = cfg.risk_pct * risk_mult * dir_scale * eng_scale * side_scale * c["sig_scale"]
                notional = min((eq * eff_risk / dist) * ent, min(eq * 0.714, avail))
                qty = notional / ent
                if qty <= 0 or notional < 20.0:
                    continue
                tp = (ent + d * c["tp_mult"] * dist) if c["tp_mult"] > 0 else 0.0
                bi_ent = coins[c["sym"]].idx4h.get(ts, 0)
                open_map[c["sym"]] = {
                    "sym": c["sym"], "eng": c["eng"], "dir": d, "entry_ms": ts, "entry_bi": bi_ent,
                    "entry": ent, "init_dist": dist, "cur_sl": c["sl"],
                    "qty": qty, "notional": notional, "tp": tp, "trail": c["trail_atr"],
                    "peak": ent, "entry_eq": eq, "breakout_b": c["breakout_b"],
                    "consec_fail": 0, "pending_a2_exit": False,
                }

        # 2) 盘中 SL/TP 与收盘追踪 / A2 检测
        to_close: List[str] = []
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is None:
                continue
            bar = cd.b4h[bi]
            closed = is_sl = False
            ex = 0.0
            exit_tag = ""
            if p["dir"] == 1:
                if bar.open <= p["cur_sl"]:
                    ex, closed, is_sl, exit_tag = bar.open, True, True, "SL_GAP"
                elif bar.low <= p["cur_sl"]:
                    ex, closed, is_sl, exit_tag = p["cur_sl"], True, True, "SL_HIT"
                elif p["tp"] > 0 and bar.high >= p["tp"]:
                    ex, closed, exit_tag = (bar.open if bar.open >= p["tp"] else p["tp"]), True, "TP"
                elif p["trail"] > 0 and not math.isnan(cd.atr14[bi]):
                    if bar.high > p["peak"]:
                        p["peak"] = bar.high
                    tr = p["peak"] - p["trail"] * cd.atr14[bi]
                    if tr > p["cur_sl"]:
                        p["cur_sl"] = tr
            else:
                if bar.open >= p["cur_sl"]:
                    ex, closed, is_sl, exit_tag = bar.open, True, True, "SL_GAP"
                elif bar.high >= p["cur_sl"]:
                    ex, closed, is_sl, exit_tag = p["cur_sl"], True, True, "SL_HIT"
                elif p["tp"] > 0 and bar.low <= p["tp"]:
                    ex, closed, exit_tag = (bar.open if bar.open <= p["tp"] else p["tp"]), True, "TP"
                elif p["trail"] > 0 and not math.isnan(cd.atr14[bi]):
                    if bar.low < p["peak"]:
                        p["peak"] = bar.low
                    tr = p["peak"] + p["trail"] * cd.atr14[bi]
                    if tr < p["cur_sl"]:
                        p["cur_sl"] = tr

            if (not closed) and a2_window is not None and p["eng"] == "DC" and p["breakout_b"] is not None:
                bars_held = bi - p["entry_bi"] + 1
                if 1 <= bars_held <= a2_window:
                    failed = (bar.close < p["breakout_b"]) if p["dir"] == 1 else (bar.close > p["breakout_b"])
                    if failed:
                        p["consec_fail"] += 1
                        if p["consec_fail"] >= a2_consec:
                            p["pending_a2_exit"] = True
                    else:
                        p["consec_fail"] = 0

            if closed:
                slip = (cfg.sl_slip if is_sl else 0.0) + cfg.extra_all_exit_slip
                if slip != 0.0:
                    ex = ex * (1.0 - slip) if p["dir"] == 1 else ex * (1.0 + slip)
                gross = p["dir"] * p["qty"] * (ex - p["entry"])
                fees = p["qty"] * (p["entry"] + ex) * cfg.fee_side
                fund = calc_funding(sym, p["entry_ms"], bar.close_ms, p["dir"], p["notional"])
                net_pnl = gross - fees - fund
                eq += net_pnl
                total_funding += fund
                trades += 1
                if net_pnl > 0:
                    wins += 1
                    gross_win += net_pnl
                else:
                    gross_loss += abs(net_pnl)
                    last_loss_bar[sym] = bi
                if record_details:
                    trade_log.append({
                        "sym": sym, "eng": p["eng"], "dir": p["dir"],
                        "entry_ms": p["entry_ms"], "exit_ms": bar.close_ms,
                        "date": bar.date_str, "net_pnl": net_pnl,
                        "pnl_pct_eq": net_pnl / max(p["entry_eq"], 1e-9) * 100.0,
                        "r_mult": (p["dir"] * (ex - p["entry"])) / max(p["init_dist"], 1e-9),
                        "exit_tag": exit_tag,
                    })
                to_close.append(sym)
        for s in to_close:
            del open_map[s]

        mtm = eq
        cur_not_close = 0.0
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                mtm += p["dir"] * p["qty"] * (cd.b4h[bi].close - p["entry"])
                cur_not_close += p["qty"] * cd.b4h[bi].close
        if mtm > peak:
            peak = mtm
        if (not latched) and cfg.breaker_dd > 0 and peak > 0 and (peak - mtm) / peak >= cfg.breaker_dd:
            latched = True
            trips += 1

        margin_used = cur_not_close / 5.0
        dt_str = datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        daily_eq[dt_str] = mtm
        daily_free[dt_str] = max(0.0, mtm - margin_used) / max(mtm, 1e-9)

        if latched:
            continue
        for sym, cd in coins.items():
            if sym in open_map:
                continue
            bi = cd.idx4h.get(ts)
            if bi is None or bi < 1 or bi + 1 >= len(cd.b4h):
                continue
            x = cd.b4h[bi]
            nxt = cd.b4h[bi + 1]
            if nxt.open_ms >= end_ms or x.is_wknd or nxt.is_wknd:
                continue
            if sym in last_sig and (bi - last_sig[sym] < 4):
                continue
            if cfg.loss_cooldown_bars > 4 and sym in last_loss_bar and (bi - last_loss_bar[sym] < cfg.loss_cooldown_bars):
                continue
            atr = cd.atr14[bi]
            if math.isnan(atr) or atr <= 0.0 or math.isnan(cd.e200[bi]):
                continue
            d = 0
            sl = tp_m = tr_a = 0.0
            eng = "V6"
            brk_b: Optional[float] = None
            if (
                not math.isnan(cd.bb_m[bi]) and not math.isnan(cd.bb_s[bi])
                and not math.isnan(cd.rsi7[bi]) and not math.isnan(cd.rsi7[bi - 1])
                and abs(x.close - x.open) <= 2.2 * atr
                and (1.8 * cd.bb_s[bi] / atr) >= 1.6
                and not math.isnan(cd.day_adx14[bi]) and cd.day_adx14[bi] >= 25.0
            ):
                t_l = (not cd.day_ready[bi]) or cd.day_bull[bi]
                t_s = (not cd.day_ready[bi]) or cd.day_bear[bi]
                lo = cd.bb_m[bi] - 1.8 * cd.bb_s[bi]
                hi = cd.bb_m[bi] + 1.8 * cd.bb_s[bi]
                lo1 = cd.bb_m[bi - 1] - 1.8 * cd.bb_s[bi - 1]
                hi1 = cd.bb_m[bi - 1] + 1.8 * cd.bb_s[bi - 1]
                e_l = (x.low <= lo or cd.b4h[bi - 1].low <= lo1) and min(cd.rsi7[bi], cd.rsi7[bi - 1]) <= 30.0
                e_s = (x.high >= hi or cd.b4h[bi - 1].high >= hi1) and max(cd.rsi7[bi], cd.rsi7[bi - 1]) >= 70.0
                if t_l and e_l and x.close > lo and x.close > x.open and cd.rsi7[bi] > cd.rsi7[bi - 1] and x.close >= cd.e200[bi]:
                    d, sl, tp_m, eng = 1, x.close - 2.0 * atr, 1.15, "V6"
                elif t_s and e_s and x.close < hi and x.close < x.open and cd.rsi7[bi] < cd.rsi7[bi - 1] and x.close <= cd.e200[bi]:
                    d, sl, tp_m, eng = -1, x.close + 2.0 * atr, 1.15, "V6"
            if d == 0 and not math.isnan(cd.hh[bi]) and not math.isnan(cd.ll[bi]):
                vol_ok = not math.isnan(cd.vol_sma20[bi]) and x.volume >= cfg.dc_vol_mult * cd.vol_sma20[bi]
                adx_ok = (cfg.dc_min_adx <= 0.0) or (not math.isnan(cd.day_adx14[bi]) and cd.day_adx14[bi] >= cfg.dc_min_adx)
                if vol_ok and adx_ok and cd.day_ready[bi]:
                    if cd.day_bull[bi] and x.close > cd.hh[bi] and x.close > cd.e200[bi]:
                        d, sl, tr_a, eng, brk_b = 1, x.close - 2.0 * atr, cfg.dc_trail_long, "DC", cd.hh[bi]
                    elif cd.day_bear[bi] and x.close < cd.ll[bi] and x.close < cd.e200[bi]:
                        d, sl, tr_a, eng, brk_b = -1, x.close + 2.0 * atr, cfg.dc_trail_short, "DC", cd.ll[bi]
            if d == 0:
                continue

            sig_scale = 1.0
            if cfg.btc_atr_low_thr > 0 or cfg.btc_atr_high_thr > 0:
                ba = btc_atrp_map.get(x.utc_key, math.nan)
                if not math.isnan(ba):
                    if (cfg.btc_atr_low_thr > 0 and ba < cfg.btc_atr_low_thr) or (cfg.btc_atr_high_thr > 0 and ba > cfg.btc_atr_high_thr):
                        sig_scale *= cfg.btc_vol_risk_mult

            last_sig[sym] = bi
            sc = cd.rs63[bi] if not math.isnan(cd.rs63[bi]) else 0.0
            pending.append({
                "sym": sym, "eng": eng, "dir": d, "entry_ms": nxt.open_ms,
                "entry_open": nxt.open, "sl": sl, "atr": atr, "tp_mult": tp_m,
                "trail_atr": tr_a, "score": sc if d == 1 else -sc,
                "sig_scale": sig_scale, "breakout_b": brk_b,
            })

    d_dates = sorted(daily_eq.keys())
    d_eq = [daily_eq[d] for d in d_dates]
    summary = summarize_curve(d_dates, d_eq, bars_per_year=365.25)
    summary.update({
        "code": cfg.code,
        "trades": trades,
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "profit_factor": round(gross_win / max(gross_loss, 1e-9), 2),
        "trips": trips,
        "net_funding_usd": round(total_funding, 2),
        "a2_exit_trades": a2_exit_trades,
        "a2_avg_exit_r": round(sum(a2_exit_rs) / len(a2_exit_rs), 3) if a2_exit_rs else 0.0,
        "_dates": d_dates,
        "_eq": d_eq,
        "_free_frac": [daily_free[d] for d in d_dates],
        "_trade_log": trade_log,
    })
    return summary


# ── 4. 主认证流程 ─────────────────────────────────────────────────────────────


def main() -> None:
    t0 = time.time()
    print("[1/7] 加载美股 27Y 与加密多周期洁净室数据...")
    all_us = load_all_clean_us_data()
    qqq = all_us["QQQUSDT"]
    spy = all_us["SPYUSDT"]
    vix = all_us["VIX"]
    reg, sh_map = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)
    pools = make_us_pools(all_us)
    ret_maps = build_ret_maps(all_us)
    corr_cache: Dict[Tuple[str, str, str], float] = {}

    cr_bundle = load_crypto_bundle()
    ms_2018 = int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    def make_us_cfg(code: str, *, fee: float = 0.0005, slip: float = 0.0005, dd_throttle: bool = True, pit: bool = False) -> CleanUsCfg:
        return CleanUsCfg(
            code=code, tilt_mode="RS_MILD", sector_scales=(1.0, 0.80, 0.60),
            pit_mode="PIT_TOP30_DV_ANNUAL" if pit else "NONE",
            dd_throttle=dd_throttle, fee_side=fee, slip_side=slip,
        )

    def make_cr_cfg(code: str, *, sl_slip: float = 0.0020, fee: float = 0.0005, extra_exit_slip: float = 0.0, dd_throttle: bool = True, oos: bool = False) -> CleanCryptoCfg:
        return CleanCryptoCfg(
            code=code, risk_pct=0.0143, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70,
            short_risk_mult=0.85, sl_slip=sl_slip, fee_side=fee, extra_all_exit_slip=extra_exit_slip,
            dd_throttle=dd_throttle, dc_be_r=0.0, synthetic_8h_fund_rate=0.0001 if oos else None,
        )

    # 1) 基线与 A1_US_150 零误差校验
    print("[2/7] 执行基线与 A1_US_150 1:1 零误差校验...")
    for p in US_POOLS:
        uc = make_us_cfg(f"CHK_{p}", pit=(p == "PIT_TOP30_27Y"))
        ref = run_clean_us(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END)
        got = run_us_a2_a3(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END)
        assert max(abs(a - b) for a, b in zip(ref["_eq"], got["_eq"])) == 0.0 and ref["trades"] == got["trades"]
        a1_ref = run_us_a1_h1(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END, a1_cap_mult=1.50)
        a1_got = run_us_a2_a3(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END, a1_cap_mult=1.50)
        assert max(abs(a - b) for a, b in zip(a1_ref["_eq"], a1_got["_eq"])) == 0.0 and a1_ref["trades"] == a1_got["trades"]
    cref = run_clean_crypto(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg("CHK_CR"))
    cgot = run_crypto_a2(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg("CHK_CR"))
    assert max(abs(a - b) for a, b in zip(cref["_eq"], cgot["_eq"])) == 0.0 and cref["trades"] == cgot["trades"]
    print("   ✅ 美股四池 + A1_US_150 + 加密主段误差全部严格 == 0.0")

    # 2) 物理截断零未来函数校验
    print("[3/7] 执行双截点物理截断零未来函数校验...")
    trunc_checks: Dict[str, float] = {}
    for cut in ("2012-12-31", "2022-06-30"):
        rf = run_us_a2_a3(
            pools["PIT_TOP30_27Y"], qqq, reg, sh_map, spy63, make_us_cfg("F", pit=True),
            "2000-01-01", US_END, a1_cap_mult=1.50, a2_window=3, a3_corr_lam=0.25,
            ret_maps=ret_maps, corr_cache={},
        )
        ac = load_all_clean_us_data(max_date_inclusive=cut)
        rc, shc = build_clean_us_macro(ac["QQQUSDT"], ac["VIX"], vix_thr=28.0)
        sc = build_clean_spy_r63(ac["SPYUSDT"])
        pc = make_us_pools(ac)["PIT_TOP30_27Y"]
        rmc = build_ret_maps(ac)
        r_cut = run_us_a2_a3(
            pc, ac["QQQUSDT"], rc, shc, sc, make_us_cfg("C", pit=True),
            "2000-01-01", cut, a1_cap_mult=1.50, a2_window=3, a3_corr_lam=0.25,
            ret_maps=rmc, corr_cache={},
        )
        fm = dict(zip(rf["_dates"], rf["_eq"]))
        err = max(abs(fm[d] - v) for d, v in zip(r_cut["_dates"], r_cut["_eq"]))
        assert err == 0.0, (cut, err)
        trunc_checks[f"US_PIT_A1_A2_A3@{cut}"] = err

    for cut in ("2023-06-30", "2024-12-31"):
        cf = run_crypto_a2(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg("CF"), a2_window=3)
        cb = load_crypto_bundle(max_date_inclusive=cut)
        end_ms = int(datetime.strptime(cut, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) + 86400000
        cc = run_crypto_a2(cb["coins_main"], cb["btc_atrp_main"], cb["funding_main"], ms_2021, end_ms, make_cr_cfg("CC"), a2_window=3)
        cfm = dict(zip(cf["_dates"], cf["_eq"]))
        err_c = max(abs(cfm[d] - v) for d, v in zip(cc["_dates"], cc["_eq"]))
        assert err_c == 0.0, (cut, err_c)
        trunc_checks[f"CR_MAIN_A2@{cut}"] = err_c
    print("   ✅ 四组物理截断重算误差全部严格 == 0.0")

    # 3) 美股 A2 高原（BASE / W=3,4,5 / W=3,c=1）
    print("[4/7] 运行美股 A2 失败突破早退高原...")
    us_base_det: Dict[str, Dict[str, Any]] = {}
    us_a2: Dict[str, Dict[str, Any]] = {}
    for label, win, cons in (("BASE", None, 2), ("A2_W3_C2", 3, 2), ("A2_W4_C2", 4, 2), ("A2_W5_C2", 5, 2), ("A2_W3_C1", 3, 1)):
        us_a2[label] = {}
        for p in US_POOLS:
            uc = make_us_cfg(f"{label}_{p}", pit=(p == "PIT_TOP30_27Y"))
            r = run_us_a2_a3(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END, a2_window=win, a2_consec=cons, record_details=True)
            item = strip_priv(r)
            item["crisis"] = {ck: slice_window_ret_dd(r["_dates"], r["_eq"], cs, ce) for ck, (cs, ce) in US_CRISIS_WINDOWS.items() if cs >= US_START[p]}
            if label == "BASE":
                us_base_det[p] = r
            else:
                item["top5_check"] = paired_top5_winner_check(us_base_det[p]["_trade_log"], r["_trade_log"])
            us_a2[label][p] = item

    # 4) 美股 A3 高原（lam = 0.15, 0.25, 0.35, 0.50）
    print("[5/7] 运行美股 A3 竞争相关性排序高原...")
    us_a3: Dict[str, Dict[str, Any]] = {}
    for lam in (0.15, 0.25, 0.35, 0.50):
        key = f"A3_L{int(round(lam * 100))}"
        us_a3[key] = {}
        for p in US_POOLS:
            uc = make_us_cfg(f"{key}_{p}", pit=(p == "PIT_TOP30_27Y"))
            r = run_us_a2_a3(
                pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END,
                a3_corr_lam=lam, ret_maps=ret_maps, corr_cache=corr_cache, record_details=True,
            )
            item = strip_priv(r)
            item["crisis"] = {ck: slice_window_ret_dd(r["_dates"], r["_eq"], cs, ce) for ck, (cs, ce) in US_CRISIS_WINDOWS.items() if cs >= US_START[p]}
            item["top5_check"] = paired_top5_winner_check(us_base_det[p]["_trade_log"], r["_trade_log"])
            us_a3[key][p] = item

    # 美股 A1_US_150 与耦合组合 + 高摩擦
    us_combos: Dict[str, Dict[str, Any]] = {}
    for cname, (a1m, a2w, a3l) in {
        "A1_US_150": (1.50, None, None),
        "A1_A2_US": (1.50, 3, None),
        "A1_A3_US": (1.50, None, 0.25),
        "A1_A2_A3_US": (1.50, 3, 0.25),
    }.items():
        us_combos[cname] = {}
        for p in US_POOLS:
            uc = make_us_cfg(f"{cname}_{p}", pit=(p == "PIT_TOP30_27Y"))
            r = run_us_a2_a3(
                pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END,
                a1_cap_mult=a1m, a2_window=a2w, a3_corr_lam=a3l,
                ret_maps=ret_maps, corr_cache=corr_cache, record_details=True,
            )
            item = strip_priv(r)
            item["crisis"] = {ck: slice_window_ret_dd(r["_dates"], r["_eq"], cs, ce) for ck, (cs, ce) in US_CRISIS_WINDOWS.items() if cs >= US_START[p]}
            item["top5_check"] = paired_top5_winner_check(us_base_det[p]["_trade_log"], r["_trade_log"])
            us_combos[cname][p] = item

    us_friction: Dict[str, Dict[str, Any]] = {}
    for fname, (ff, fs) in {"base_5_5": (0.0005, 0.0005), "double_10_10": (0.0010, 0.0010), "plus10bp_5_15": (0.0005, 0.0015)}.items():
        us_friction[fname] = {}
        for cname, (a1m, a2w, a3l) in {
            "BASE": (None, None, None),
            "A1_US_150": (1.50, None, None),
            "A2_W3_C2": (None, 3, None),
            "A3_L25": (None, None, 0.25),
            "A1_A2_US": (1.50, 3, None),
            "A1_A3_US": (1.50, None, 0.25),
        }.items():
            us_friction[fname][cname] = {}
            for p in ("Q4_NEW34", "PIT_TOP30_27Y"):
                uc = make_us_cfg(f"{cname}_{fname}_{p}", fee=ff, slip=fs, pit=(p == "PIT_TOP30_27Y"))
                r = run_us_a2_a3(
                    pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END,
                    a1_cap_mult=a1m, a2_window=a2w, a3_corr_lam=a3l,
                    ret_maps=ret_maps, corr_cache=corr_cache,
                )
                us_friction[fname][cname][p] = strip_priv(r)

    # 5) 加密 A2 高原（仅 DC40，V6 隔离）
    print("[6/7] 运行加密 A2 失败突破早退高原与高摩擦压测...")
    cr_base_det = run_crypto_a2(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg("CB"), record_details=True)
    cr_a2: Dict[str, Dict[str, Any]] = {}
    for label, win, cons, sl_on_a2 in (
        ("BASE", None, 2, False),
        ("A2_W3_C2", 3, 2, False),
        ("A2_W4_C2", 4, 2, False),
        ("A2_W5_C2", 5, 2, False),
        ("A2_W3_C1", 3, 1, False),
        ("A2_W3_SLSLIP", 3, 2, True),
    ):
        rm = run_crypto_a2(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg(f"{label}_M"), a2_window=win, a2_consec=cons, a2_exit_sl_slip=sl_on_a2, record_details=True)
        ro = run_crypto_a2(cr_bundle["coins_oos"], cr_bundle["btc_atrp_oos"], {}, ms_2018, ms_2021, make_cr_cfg(f"{label}_O", oos=True), a2_window=win, a2_consec=cons, a2_exit_sl_slip=sl_on_a2)
        rm_40 = run_crypto_a2(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg(f"{label}_S40", sl_slip=0.0040), a2_window=win, a2_consec=cons, a2_exit_sl_slip=sl_on_a2)
        rm_x10 = run_crypto_a2(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg(f"{label}_EX10", sl_slip=0.0020, extra_exit_slip=0.0010), a2_window=win, a2_consec=cons, a2_exit_sl_slip=sl_on_a2)
        im = strip_priv(rm)
        im["year_2021"] = slice_window_ret_dd(rm["_dates"], rm["_eq"], "2021-01-01", "2021-12-31")
        if label != "BASE":
            im["top5_check"] = paired_top5_winner_check(cr_base_det["_trade_log"], rm["_trade_log"], key_field="entry_ms")
        cr_a2[label] = {"main_59": im, "oos_18_20": strip_priv(ro), "sl40_59": strip_priv(rm_40), "extra10bp_59": strip_priv(rm_x10)}

    # 6) 65/35 + H5b ±8% 联合重放与 5,000 次耦合块抽样
    print("[7/7] 运行 65/35 + H5b 联合重放与 5,000 次耦合块抽样...")
    joint_specs = {
        "BASE": (None, None, None, None),
        "A1_US_150": (1.50, None, None, None),
        "A2_US_3": (None, 3, None, None),
        "A2_CR_3": (None, None, None, 3),
        "A2_BOTH_3": (None, 3, None, 3),
        "A3_US_25": (None, None, 0.25, None),
        "A1_A2_US": (1.50, 3, None, None),
        "A1_A3_US": (1.50, None, 0.25, None),
        "A1_A2_A3_US": (1.50, 3, 0.25, None),
    }
    joint_out: Dict[str, Dict[str, Any]] = {}
    for p in ("Q4_NEW34", "PIT_TOP30_27Y"):
        joint_out[p] = {}
        for jn, (a1m, a2w, a3l, cr_a2w) in joint_specs.items():
            u_h1 = run_us_a2_a3(
                pools[p], qqq, reg, sh_map, spy63, make_us_cfg(f"J_{jn}_{p}", pit=(p == "PIT_TOP30_27Y"), dd_throttle=True),
                "2017-01-01", US_END, a1_cap_mult=a1m, a2_window=a2w, a3_corr_lam=a3l,
                ret_maps=ret_maps, corr_cache=corr_cache,
            )
            cm_h1 = run_crypto_a2(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg(f"JC_{jn}", dd_throttle=True), a2_window=cr_a2w)
            co_h1 = run_crypto_a2(cr_bundle["coins_oos"], cr_bundle["btc_atrp_oos"], {}, ms_2018, ms_2021, make_cr_cfg(f"JCO_{jn}", dd_throttle=True, oos=True), a2_window=cr_a2w)
            j59 = run_clean_joint(u_h1["_dates"], u_h1["_eq"], u_h1["_idle_frac"], cm_h1["_dates"], cm_h1["_eq"], cm_h1["_free_frac"], start_date="2021-01-01", rebalance_mode="H5B", target_cr_w=0.35, drift_band=0.08, max_transfer_pct=0.15)
            sp_d, sp_eq, sp_free = clean_splice_crypto(co_h1, cm_h1)
            j89 = run_clean_joint(u_h1["_dates"], u_h1["_eq"], u_h1["_idle_frac"], sp_d, sp_eq, sp_free, start_date="2018-01-01", rebalance_mode="H5B", target_cr_w=0.35, drift_band=0.08, max_transfer_pct=0.15)

            u_noh1 = run_us_a2_a3(
                pools[p], qqq, reg, sh_map, spy63, make_us_cfg(f"JN_{jn}_{p}", pit=(p == "PIT_TOP30_27Y"), dd_throttle=False),
                "2017-01-01", US_END, a1_cap_mult=a1m, a2_window=a2w, a3_corr_lam=a3l,
                ret_maps=ret_maps, corr_cache=corr_cache,
            )
            cm_noh1 = run_crypto_a2(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg(f"JCN_{jn}", dd_throttle=False), a2_window=cr_a2w)
            um_eq = dict(zip(u_noh1["_dates"], u_noh1["_eq"]))
            um_fr = dict(zip(u_noh1["_dates"], u_noh1["_idle_frac"]))
            cm_m = dict(zip(cm_noh1["_dates"], cm_noh1["_eq"]))
            cf_m = dict(zip(cm_noh1["_dates"], cm_noh1["_free_frac"]))
            common = sorted(set(um_eq) & set(cm_m))
            paired = [(common[i], um_eq[common[i]] / um_eq[common[i - 1]] - 1.0, um_fr[common[i - 1]], cm_m[common[i]] / cm_m[common[i - 1]] - 1.0, cf_m[common[i - 1]]) for i in range(1, len(common))]
            boot = coupled_bootstrap_5000(paired, runs=5000, seed=20261213)
            joint_out[p][jn] = {"j59": strip_priv(j59), "j89": strip_priv(j89), "boot_5000": boot}

    # 7) 六条预注册红线裁决
    bj59 = joint_out["Q4_NEW34"]["BASE"]["j59"]
    bj89 = joint_out["Q4_NEW34"]["BASE"]["j89"]
    redlines: Dict[str, Any] = {}
    a2_us_plat = sum(1 for k in ("A2_W3_C2", "A2_W4_C2", "A2_W5_C2") if us_a2[k]["Q4_NEW34"]["calmar"] >= us_a2["BASE"]["Q4_NEW34"]["calmar"]) >= 2
    redlines["A2_US_3"] = evaluate_redlines(
        "A2_US_3", bj59, joint_out["Q4_NEW34"]["A2_US_3"]["j59"], bj89, joint_out["Q4_NEW34"]["A2_US_3"]["j89"],
        us_friction["double_10_10"]["A2_W3_C2"]["Q4_NEW34"]["cagr_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["cagr_pct"],
        us_friction["double_10_10"]["A2_W3_C2"]["Q4_NEW34"]["maxdd_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["maxdd_pct"],
        sum(us_a2["A2_W3_C2"][p]["trips"] - us_a2["BASE"][p]["trips"] for p in US_POOLS),
        all(us_a2["A2_W3_C2"][p]["top5_check"]["pass_redline5"] for p in US_POOLS),
        a2_us_plat,
    )
    a2_cr_plat = sum(1 for k in ("A2_W3_C2", "A2_W4_C2", "A2_W5_C2") if cr_a2[k]["main_59"]["calmar"] >= cr_a2["BASE"]["main_59"]["calmar"]) >= 2
    redlines["A2_CR_3"] = evaluate_redlines(
        "A2_CR_3", bj59, joint_out["Q4_NEW34"]["A2_CR_3"]["j59"], bj89, joint_out["Q4_NEW34"]["A2_CR_3"]["j89"],
        cr_a2["A2_W3_C2"]["sl40_59"]["cagr_pct"] - cr_a2["BASE"]["sl40_59"]["cagr_pct"],
        cr_a2["A2_W3_C2"]["sl40_59"]["maxdd_pct"] - cr_a2["BASE"]["sl40_59"]["maxdd_pct"],
        cr_a2["A2_W3_C2"]["main_59"]["trips"] - cr_a2["BASE"]["main_59"]["trips"],
        cr_a2["A2_W3_C2"]["main_59"]["top5_check"]["pass_redline5"],
        a2_cr_plat,
    )
    a3_plat = sum(1 for k in ("A3_L15", "A3_L25", "A3_L35") if us_a3[k]["PIT_TOP30_27Y"]["calmar"] >= us_a2["BASE"]["PIT_TOP30_27Y"]["calmar"]) >= 2
    redlines["A3_US_25"] = evaluate_redlines(
        "A3_US_25", bj59, joint_out["Q4_NEW34"]["A3_US_25"]["j59"], bj89, joint_out["Q4_NEW34"]["A3_US_25"]["j89"],
        us_friction["double_10_10"]["A3_L25"]["Q4_NEW34"]["cagr_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["cagr_pct"],
        us_friction["double_10_10"]["A3_L25"]["Q4_NEW34"]["maxdd_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["maxdd_pct"],
        sum(us_a3["A3_L25"][p]["trips"] - us_a2["BASE"][p]["trips"] for p in US_POOLS),
        all(us_a3["A3_L25"][p]["top5_check"]["pass_redline5"] for p in US_POOLS),
        a3_plat,
    )
    redlines["A1_A2_US"] = evaluate_redlines(
        "A1_A2_US", bj59, joint_out["Q4_NEW34"]["A1_A2_US"]["j59"], bj89, joint_out["Q4_NEW34"]["A1_A2_US"]["j89"],
        us_friction["double_10_10"]["A1_A2_US"]["Q4_NEW34"]["cagr_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["cagr_pct"],
        us_friction["double_10_10"]["A1_A2_US"]["Q4_NEW34"]["maxdd_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["maxdd_pct"],
        sum(us_combos["A1_A2_US"][p]["trips"] - us_a2["BASE"][p]["trips"] for p in US_POOLS),
        all(us_combos["A1_A2_US"][p]["top5_check"]["pass_redline5"] for p in US_POOLS),
        True,
    )
    redlines["A1_A3_US"] = evaluate_redlines(
        "A1_A3_US", bj59, joint_out["Q4_NEW34"]["A1_A3_US"]["j59"], bj89, joint_out["Q4_NEW34"]["A1_A3_US"]["j89"],
        us_friction["double_10_10"]["A1_A3_US"]["Q4_NEW34"]["cagr_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["cagr_pct"],
        us_friction["double_10_10"]["A1_A3_US"]["Q4_NEW34"]["maxdd_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["maxdd_pct"],
        sum(us_combos["A1_A3_US"][p]["trips"] - us_a2["BASE"][p]["trips"] for p in US_POOLS),
        all(us_combos["A1_A3_US"][p]["top5_check"]["pass_redline5"] for p in US_POOLS),
        True,
    )

    out_path = ROOT / "backtest" / "results_a2_a3_cert.json"
    payload = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "elapsed_sec": round(time.time() - t0, 2),
            "truncation_checks": trunc_checks,
            "baseline_parity_error": 0.0,
        },
        "us_a2": us_a2,
        "us_a3": us_a3,
        "us_combos": us_combos,
        "us_friction": us_friction,
        "crypto_a2": cr_a2,
        "joint_65_35": joint_out,
        "redlines": redlines,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成！耗时 {payload['meta']['elapsed_sec']}s -> {out_path}")
    for k, rv in redlines.items():
        print(f"  [{k}] verdict={rv['verdict']} | dCAGR59={rv['cagr_chg_59']:+.2f}pp dDD59={rv['dd_chg_59']:+.2f}pp | dCAGR89={rv['cagr_chg_89']:+.2f}pp dDD89={rv['dd_chg_89']:+.2f}pp")


if __name__ == "__main__":
    main()
