"""洁净室独立审计执行脚本（第二部分：模块 3 多重检验/DSR/PBO/Walk-Forward、模块 5 美股尾损/GICS11/PIT宽池、模块 6 耦合块抽样与水下期滑点脆弱度）。"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np

from cleanroom_core import (
    CORE6,
    CUSTOM_8_SECTOR_MAP,
    DATA_CRYPTO_4H,
    DATA_CRYPTO_AUDIT,
    DATA_US_27Y,
    OFFICIAL_GICS11_SECTOR_MAP,
    OOS6,
    ROOT_DIR,
    CleanCoinData,
    CleanCryptoCfg,
    CleanUsCfg,
    CleanUsSym,
    agg_utc_1d,
    build_clean_btc_atrp_map,
    build_clean_spy_r63,
    build_clean_us_macro,
    clean_splice_crypto,
    compute_cscv_pbo,
    compute_deflated_sharpe_ratio,
    compute_multiple_testing_pvalues,
    coupled_joint_block_bootstrap,
    load_all_clean_us_data,
    load_crypto_4h_csv,
    load_funding_csv,
    run_clean_crypto,
    run_clean_joint,
    run_clean_us,
    summarize_curve,
)

HERE = Path(__file__).resolve().parent


def _composite_score(cand: Dict[str, Any], base: Dict[str, Any]) -> float:
    d_calmar = (cand["calmar"] - base["calmar"]) / max(base["calmar"], 0.01)
    d_sharpe = (cand["sharpe"] - base["sharpe"]) / max(base["sharpe"], 0.01)
    d_dd = (base["maxdd_pct"] - cand["maxdd_pct"]) / max(base["maxdd_pct"], 0.01)
    d_uw = (base["maxuw_months"] - cand["maxuw_months"]) / max(base["maxuw_months"], 0.1)
    d_cagr = (cand["cagr_pct"] - base["cagr_pct"]) / max(base["cagr_pct"], 0.01)
    stab = 0.35 * d_calmar + 0.25 * d_sharpe + 0.25 * d_dd + 0.15 * d_uw
    return round((0.65 * stab + 0.35 * d_cagr) * 100.0, 2)


def _estimate_effective_trials(rets_dict: Dict[str, List[float]]) -> float:
    """用相关系数矩阵特征值有效秩（Participation Ratio / Prado N_eff）估算独立试验数。"""
    codes = list(rets_dict.keys())
    T = min(len(v) for v in rets_dict.values())
    R = np.column_stack([np.asarray(rets_dict[c][:T], dtype=float) for c in codes])
    std = np.std(R, axis=0, ddof=1)
    valid = std > 1e-12
    R = R[:, valid]
    if R.shape[1] <= 1:
        return 1.0
    corr = np.corrcoef(R, rowvar=False)
    corr = np.nan_to_num(corr, nan=0.0)
    eigvals = np.linalg.eigvalsh(corr)
    eigvals = np.maximum(eigvals, 0.0)
    s1 = float(np.sum(eigvals))
    s2 = float(np.sum(eigvals ** 2))
    # Participation ratio = (sum lambda)^2 / sum(lambda^2)
    return round((s1 * s1) / max(s2, 1e-12), 2)


def _build_us_macro_variant(
    qqq: CleanUsSym,
    vix: CleanUsSym,
    pool: List[CleanUsSym],
    macro_mode: str,
    vix_thr: float,
) -> Tuple[Dict[str, int], Dict[str, float]]:
    """洁净室独立构建 Phase 2 全部宏观变体，用于完整 62 候选多重检验矩阵回放。"""
    if macro_mode == "BASE":
        return build_clean_us_macro(qqq, vix, vix_thr=vix_thr)
    stocks = [s for s in pool if s.cat != "etf_pos" and s.symbol != "QQQUSDT"]
    b200: Dict[str, float] = {}
    b50: Dict[str, float] = {}
    if macro_mode.startswith("BREADTH"):
        for qb in qqq.bars:
            ds = qb["date"]
            n2 = ok2 = n5 = ok5 = 0
            for s in stocks:
                si = s.by_date.get(ds)
                if si is None:
                    continue
                if not math.isnan(s.ema200[si]):
                    n2 += 1
                    if s.close[si] > s.ema200[si]:
                        ok2 += 1
                if not math.isnan(s.ema50[si]):
                    n5 += 1
                    if s.close[si] > s.ema50[si]:
                        ok5 += 1
            b200[ds] = (ok2 / n2) if n2 >= 5 else math.nan
            b50[ds] = (ok5 / n5) if n5 >= 5 else math.nan

    dates: List[str] = []
    raw_r: List[int] = []
    raw_s: List[float] = []
    for i, b in enumerate(qqq.bars):
        ds = b["date"]
        dates.append(ds)
        e50, e200 = qqq.ema50[i], qqq.ema200[i]
        if math.isnan(e50) or math.isnan(e200):
            raw_r.append(2)
            raw_s.append(1.0)
            continue
        vi = vix.by_date.get(ds)
        vh = (vi is not None) and (vix.close[vi] >= vix_thr)
        qc = b["close"]
        if qc < e200 and e50 < e200:
            if macro_mode == "FAST_RECOVER" and qc > e50:
                r, sh = 1, 0.50
            else:
                r, sh = -1, 0.0
        elif qc > e50 and e50 > e200 and not vh:
            r, sh = 2, 1.0
        else:
            r, sh = 1, 0.50
            if macro_mode == "SMOOTH_75" and qc > e200:
                sh = 0.75
            elif macro_mode == "SMOOTH_70_35":
                sh = 0.70 if qc > e200 else 0.35
            elif macro_mode == "SMOOTH_80_40":
                sh = 0.80 if qc > e200 else 0.40
        if macro_mode == "BREADTH_BOOST" and r == 1 and not math.isnan(b200.get(ds, math.nan)) and b200[ds] >= 0.60:
            sh = 0.75
        elif macro_mode == "BREADTH_GUARD" and r == 2 and not math.isnan(b50.get(ds, math.nan)) and b50[ds] < 0.40:
            sh = 0.75
        raw_r.append(r)
        raw_s.append(sh)

    if macro_mode in ("HYST_2D", "HYST_3D", "HYST_UP2_DN1", "HYST_UP1_DN2"):
        up_n = 3 if macro_mode == "HYST_3D" else (2 if macro_mode in ("HYST_2D", "HYST_UP2_DN1") else 1)
        dn_n = 3 if macro_mode == "HYST_3D" else (2 if macro_mode in ("HYST_2D", "HYST_UP1_DN2") else 1)
        cr, cs = raw_r[0], raw_s[0]
        pr, pc = cr, 0
        out_r, out_s = {}, {}
        for i, ds in enumerate(dates):
            rr = raw_r[i]
            if rr == cr:
                pr, pc = cr, 0
            else:
                if rr == pr:
                    pc += 1
                else:
                    pr, pc = rr, 1
                if pc >= (up_n if rr > cr else dn_n):
                    cr = rr
                    cs = 1.0 if cr == 2 else (0.5 if cr == 1 else 0.0)
                    pc = 0
            out_r[ds], out_s[ds] = cr, cs
        return out_r, out_s

    return dict(zip(dates, raw_r)), dict(zip(dates, raw_s))


def _run_us_candidate_generic(
    pool: List[CleanUsSym],
    qqq: CleanUsSym,
    vix: CleanUsSym,
    spy63: Dict[str, float],
    raw_cfg: Dict[str, Any],
    start: str,
    end: str,
) -> Dict[str, Any]:
    """支持全量 62 个 Phase 2 候选（含 U2/U3/BE）的洁净室回放器（用于构造完整多重检验收益矩阵）。"""
    macro_mode = raw_cfg.get("macro_mode", "BASE")
    vix_thr = float(raw_cfg.get("vix_thr", 28.0))
    reg_m, sh_m = _build_us_macro_variant(qqq, vix, pool, macro_mode, vix_thr)
    d1_init = bool(raw_cfg.get("d1_close_init", False))
    be_r = float(raw_cfg.get("be_r", 0.0))

    if (not d1_init) and be_r <= 0.0:
        cc = CleanUsCfg(
            code=raw_cfg["code"],
            risk_pct=float(raw_cfg.get("risk_pct", 0.015)),
            fee_side=float(raw_cfg.get("fee_side", 0.0005)),
            slip_side=float(raw_cfg.get("slip_side", 0.0)),
            dd_throttle=bool(raw_cfg.get("dd_throttle", True)),
            max_per_sector=int(raw_cfg.get("max_per_sector", 99)),
            sector_scales=tuple(raw_cfg.get("sector_scales", [1.0, 1.0, 1.0])),
            max_slots_a=int(raw_cfg.get("max_slots_a", 4)),
            tilt_mode=str(raw_cfg.get("tilt_mode", "NONE")),
            rs_hi_thr=float(raw_cfg.get("rs_hi_thr", 0.30)),
            rs_lo_thr=float(raw_cfg.get("rs_lo_thr", 0.10)),
            rs_hi_risk=float(raw_cfg.get("rs_hi_risk", 0.0175)),
            rs_mid_risk=float(raw_cfg.get("rs_mid_risk", 0.0150)),
            rs_lo_risk=float(raw_cfg.get("rs_lo_risk", 0.0120)),
        )
        return run_clean_us(pool, qqq, reg_m, sh_m, spy63, cc, start, end)

    # U3 D1_CLOSE_INIT 或 BE_150/200 分支（洁净室独立实现）
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in pool}
    cash, core_qty, peak = 10000.0, 0.0, 10000.0
    latched = False
    active: Dict[str, Dict[str, Any]] = {}
    last_sig: Dict[str, int] = {}
    pending: List[Dict[str, Any]] = []
    eq_series: List[float] = []
    fee_s = float(raw_cfg.get("fee_side", 0.0005))
    slip_s = float(raw_cfg.get("slip_side", 0.0))
    gap_extra = float(raw_cfg.get("d1_extra_gap_slip", 0.0))
    cat_atr = float(raw_cfg.get("d1_cat_atr", 3.5))
    risk_p = float(raw_cfg.get("risk_pct", 0.015))
    sec_scales = tuple(raw_cfg.get("sector_scales", [1.0, 1.0, 1.0]))
    max_sec = int(raw_cfg.get("max_per_sector", 99))
    max_slots = int(raw_cfg.get("max_slots_a", 4))
    t_mode = str(raw_cfg.get("tilt_mode", "NONE"))

    for di, ds in enumerate(dates):
        qb = qqq.bars[qqq.by_date[ds]]
        sh_frac = sh_m.get(dates[di - 1], 1.0) if di > 0 else 1.0
        for sym in [s for s, p in active.items() if p["pend_ex"]]:
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None:
                continue
            ex = us.bars[si]["open"] * (1.0 - slip_s - gap_extra)
            cash += active[sym]["qty"] * ex * (1.0 - fee_s)
            del active[sym]
        if (sh_frac <= 0.0 or latched) and core_qty > 0.0:
            cash += core_qty * qb["open"] * (1.0 - slip_s) * (1.0 - fee_s)
            core_qty = 0.0
        open_eq = cash + core_qty * qb["open"]
        sat_not = 0.0
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            px = us.bars[si]["open"] if si is not None else p["entry"]
            open_eq += p["qty"] * px
            sat_not += p["qty"] * px
        rm, cc_cap = 1.0, 1.0
        if peak > 0 and not latched:
            dd_n = (peak - open_eq) / peak
            if dd_n >= 0.22:
                rm, cc_cap = 0.35, 0.50
            elif dd_n >= 0.15:
                rm, cc_cap = 0.65, 0.75
        if pending and not latched:
            pending.sort(key=lambda x: -x["rs"])
            cntA = len(active)
            for c in pending:
                if c["symbol"] in active or cntA >= max_slots:
                    continue
                sec = CUSTOM_8_SECTOR_MAP.get(c["symbol"], "其他")
                sc_cnt = sum(1 for p in active.values() if CUSTOM_8_SECTOR_MAP.get(p["symbol"], "其他") == sec)
                if sc_cnt >= max_sec:
                    continue
                us = by[c["symbol"]]
                si = us.by_date.get(ds)
                if si is None:
                    continue
                ent = us.bars[si]["open"] * (1.0 + slip_s)
                sd = ent - c["sl"]
                if sd <= 0 or sd < 0.5 * c["atr"] or sd > 5.0 * c["atr"]:
                    continue
                ts_m = 1.0
                if t_mode == "RS_MILD":
                    ts_m = (1.75 / 1.50) if c["rs"] >= 0.30 else ((1.20 / 1.50) if c["rs"] < 0.10 else 1.0)
                elif t_mode == "RS_STRONG":
                    ts_m = (2.00 / 1.50) if c["rs"] >= 0.30 else ((1.00 / 1.50) if c["rs"] < 0.10 else 1.0)
                r_usd = open_eq * risk_p * rm * sec_scales[min(sc_cnt, 2)] * ts_m
                tgt = min((r_usd / sd) * ent, min(open_eq * 0.50, max(0.0, open_eq - sat_not)))
                if tgt < 50.0:
                    continue
                need = tgt * (1.0 + fee_s)
                if cash < need and core_qty > 0.0:
                    q_px = qb["open"] * (1.0 - slip_s)
                    sq = min(core_qty, (need - cash) / (q_px * (1.0 - fee_s)))
                    if sq > 0.0:
                        cash += sq * q_px * (1.0 - fee_s)
                        core_qty = max(0.0, core_qty - sq)
                fin = min(tgt, cash / (1.0 + fee_s))
                if fin < 50.0:
                    continue
                cash -= fin * (1.0 + fee_s)
                active[c["symbol"]] = {
                    "symbol": c["symbol"], "qty": fin / ent, "entry": ent, "init_dist": sd,
                    "cur_sl": c["sl"], "cat_sl": ent - cat_atr * c["atr"], "peak": ent,
                    "entry_i": si, "pend_ex": False,
                }
                sat_not += fin
                cntA += 1
        pending = []
        eff_sh = min(sh_frac, cc_cap) if (sh_frac > 0.0 and cc_cap < 1.0) else sh_frac
        if (not latched) and eff_sh > 0.0:
            oe2 = cash + core_qty * qb["open"]
            sv = 0.0
            for p in active.values():
                us = by[p["symbol"]]
                si = us.by_date.get(ds)
                px = us.bars[si]["open"] if si is not None else p["entry"]
                oe2 += p["qty"] * px
                sv += p["qty"] * px
            cq = core_qty * qb["open"]
            tg_q = max(0.0, oe2 - sv) * eff_sh
            df = tg_q - cq
            if (cq <= 1e-6 and tg_q >= 0.05 * oe2) or abs(df) >= 0.05 * oe2:
                if df > 0.0:
                    b_u = min(df, cash / (1.0 + fee_s))
                    if b_u >= 50.0:
                        core_qty += b_u / (qb["open"] * (1.0 + slip_s))
                        cash -= b_u * (1.0 + fee_s)
                elif core_qty > 0.0:
                    sq = min(core_qty, min(-df, cq) / qb["open"])
                    if sq > 0.0:
                        cash += sq * qb["open"] * (1.0 - slip_s) * (1.0 - fee_s)
                        core_qty = max(0.0, core_qty - sq)
        cl_s = []
        for sym, p in active.items():
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None or si <= p["entry_i"]:
                continue
            b = us.bars[si]
            trig = p["cur_sl"] if ((not d1_init) or (p["cur_sl"] >= p["entry"])) else p["cat_sl"]
            if b["low"] <= trig:
                ex = (min(b["open"], trig) if b["open"] <= trig else trig) * (1.0 - slip_s)
                cash += p["qty"] * ex * (1.0 - fee_s)
                cl_s.append(sym)
        for s in cl_s:
            del active[s]
        ce = cash + core_qty * qb["close"]
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            ce += p["qty"] * (us.bars[si]["close"] if si is not None else p["entry"])
        if ce > peak:
            peak = ce
        if (not latched) and peak > 0 and (peak - ce) / peak >= 0.35:
            latched = True
        eq_series.append(ce)
        if latched:
            continue
        reg = reg_m.get(ds, 2)
        sp_r = spy63.get(ds, math.nan)
        for us in pool:
            si = us.by_date.get(ds)
            if si is None:
                continue
            b = us.bars[si]
            if us.symbol in active:
                p = active[us.symbol]
                if si > p["entry_i"]:
                    if d1_init and p["cur_sl"] < p["entry"] and b["close"] <= p["cur_sl"]:
                        p["pend_ex"] = True
                        continue
                    if not math.isnan(us.atr14[si]):
                        if b["high"] > p["peak"]:
                            p["peak"] = b["high"]
                        nsl = p["peak"] - 3.5 * us.atr14[si]
                        if be_r > 0 and (p["peak"] - p["entry"]) >= be_r * p["init_dist"]:
                            nsl = max(nsl, p["entry"] + 0.10 * p["init_dist"])
                        if nsl > p["cur_sl"]:
                            p["cur_sl"] = nsl
                continue
            if us.symbol == "QQQUSDT" or si < 200 or math.isnan(us.ema100[si]) or math.isnan(us.ema200[si]) or math.isnan(us.atr14[si]) or us.atr14[si] <= 0 or math.isnan(us.hh40[si]) or math.isnan(us.rsi2[si]) or math.isnan(us.sma5[si]):
                continue
            if math.isnan(us.atrpct[si]) or us.atrpct[si] < 2.5 or (us.symbol in last_sig and di - last_sig[us.symbol] < 3):
                continue
            my_r = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
            rs_ok = math.isnan(sp_r) or (not math.isnan(my_r) and my_r >= sp_r)
            rs_v = (my_r - sp_r) if (not math.isnan(my_r) and not math.isnan(sp_r)) else 0.0
            if (us.cat != "etf_pos") and reg >= 1 and ((reg != 1) or rs_v >= 0.15) and (not math.isnan(us.volsma20[si]) and us.volsma20[si] > 0 and b["volume"] >= 1.2 * us.volsma20[si]) and b["close"] > us.ema100[si] and b["close"] > b["open"] and rs_ok and b["close"] > us.hh40[si]:
                pending.append({"symbol": us.symbol, "sl": b["close"] - 2.0 * us.atr14[si], "atr": us.atr14[si], "rs": rs_v})
                last_sig[us.symbol] = di

    out = summarize_curve(dates, eq_series, bars_per_year=252.0)
    out["_dates"] = dates
    out["_eq"] = eq_series
    return out


def _tail_distribution(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not trades:
        return {}
    losses_eq = sorted(t["pnl_pct_eq"] for t in trades if t["pnl_pct_eq"] < 0)
    all_eq = sorted(t["pnl_pct_eq"] for t in trades)
    all_r = sorted(t["r_mult"] for t in trades)
    gap_sls = [t for t in trades if t.get("is_gap_sl") and t["pnl_pct_eq"] < 0]

    def _q_worst(arr: List[float], tail_q: float) -> float:
        # tail_q=0.10 -> 最差10%分位(对应亏损分布P90)
        if not arr:
            return 0.0
        idx = max(0, min(len(arr) - 1, int(len(arr) * tail_q)))
        return round(arr[idx], 3)

    worst5 = sorted(trades, key=lambda x: x["pnl_pct_eq"])[:5]
    return {
        "total_trades": len(trades),
        "losing_trades": len(losses_eq),
        "gap_sl_losing_trades": len(gap_sls),
        "all_trades_p90_loss_eq_pct": _q_worst(all_eq, 0.10),
        "all_trades_p95_loss_eq_pct": _q_worst(all_eq, 0.05),
        "all_trades_p99_loss_eq_pct": _q_worst(all_eq, 0.01),
        "losing_only_p90_eq_pct": _q_worst(losses_eq, 0.10),
        "losing_only_p95_eq_pct": _q_worst(losses_eq, 0.05),
        "losing_only_p99_eq_pct": _q_worst(losses_eq, 0.01),
        "worst_single_eq_pct": round(all_eq[0], 3),
        "p99_worst_r_mult": _q_worst(all_r, 0.01),
        "worst_single_r_mult": round(all_r[0], 3),
        "trades_worse_than_minus_2pct_eq": sum(1 for x in all_eq if x <= -2.0),
        "trades_worse_than_minus_2_5pct_eq": sum(1 for x in all_eq if x <= -2.5),
        "worst5_trades": [
            {
                "sym": w["sym"], "entry": w["entry_ds"], "exit": w["exit_ds"],
                "rs_sig": w["rs_at_sig"], "budget_risk_pct": w["budget_risk_pct"],
                "pnl_pct_eq": w["pnl_pct_eq"], "r_mult": w["r_mult"], "ret_pct": w["ret_pct"], "gap": w["is_gap_sl"],
            }
            for w in worst5
        ],
    }


def run_part2() -> Dict[str, Any]:
    ms_2018 = int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2022 = int(datetime(2022, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2024 = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    ref_p1 = json.loads((ROOT_DIR / "backtest" / "results_crypto_v7_phase1.json").read_text(encoding="utf-8"))
    ref_p2 = json.loads((ROOT_DIR / "backtest" / "results_us_v4_phase2.json").read_text(encoding="utf-8"))

    # 加载加密与美股原始数据
    bars_m = {s: load_crypto_4h_csv(DATA_CRYPTO_4H / f"crypto_{s}_4h.csv") for s in CORE6}
    bars_o = {s: load_crypto_4h_csv(DATA_CRYPTO_AUDIT / f"oos18_{s}_4h.csv") for s in OOS6}
    fund_m = {s: load_funding_csv(DATA_CRYPTO_AUDIT / f"funding_{s}.csv") for s in CORE6}
    fund_o = {s: load_funding_csv(DATA_CRYPTO_AUDIT / f"funding_{s}.csv") for s in OOS6}
    btc_1d_m = agg_utc_1d(bars_m["BTCUSDT"])
    btc_1d_o = agg_utc_1d(bars_o["BTCUSDT"])
    atrp_m = build_clean_btc_atrp_map(bars_m["BTCUSDT"])
    atrp_o = build_clean_btc_atrp_map(bars_o["BTCUSDT"])
    coins_m = {dl: {s: CleanCoinData(s, b, btc_1d_m, dc_len=dl) for s, b in bars_m.items()} for dl in (40, 50, 60)}
    coins_o = {dl: {s: CleanCoinData(s, b, btc_1d_o, dc_len=dl) for s, b in bars_o.items()} for dl in (40, 50, 60)}

    us_syms = load_all_clean_us_data(DATA_US_27Y)
    qqq, spy, vix = us_syms["QQQUSDT"], us_syms["SPYUSDT"], us_syms["VIX"]
    reg_base, sh_base = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)

    main34 = [s for s in us_syms.values() if "main34" in s.tags]
    hyb27 = [s for s in us_syms.values() if ("main34" in s.tags or "legacy2000" in s.tags)]
    crash53 = [s for s in us_syms.values() if ("main34" in s.tags or "crashed19" in s.tags)]
    indep34 = [s for s in us_syms.values() if "indep34" in s.tags]
    # 全部 95 只正股宽池（排除 VIX、ETF 以及 Q4 补拉的不在原始 meta_27y 95 池中的 4 只，同时另测 99 只含 Q4 宽池）
    broad95 = [s for s in us_syms.values() if s.symbol != "VIX" and s.cat != "etf_pos" and "q4_new" not in s.tags]
    q4_out = {"ORCLUSDT", "BABAUSDT", "COSTUSDT", "BRKBUSDT", "INTCUSDT"}
    q4_in = [us_syms[k] for k in ("CRWDUSDT", "PDDUSDT", "CCLUSDT", "RKTUSDT", "MRNAUSDT")]
    q4_new34 = [s for s in main34 if s.symbol not in q4_out] + q4_in

    # ══════════════════════════════════════════════════════════════════════════
    # 模块 3：多重检验偏差、DSR、White's Reality Check、CSCV-PBO 与冻结 Walk-Forward
    # ══════════════════════════════════════════════════════════════════════════
    # 3.1 构建加密全部 73 个候选配置（40 主表 + 33 高原）
    cr_all_cfgs: Dict[str, Tuple[str, CleanCryptoCfg]] = {}
    for code, entry in ref_p1["experiments"].items():
        d = entry["cfg"]
        cr_all_cfgs[code] = (
            d["group"],
            CleanCryptoCfg(
                code=code,
                risk_pct=d["risk_pct"], fee_side=d["fee_side"], sl_slip=d["sl_slip"],
                max_same_dir=d["max_same_dir"], same_dir_scales=tuple(d["same_dir_scales"]),
                loss_cooldown_bars=d["loss_cooldown_bars"], btc_atr_low_thr=d["btc_atr_low_thr"],
                btc_atr_high_thr=d["btc_atr_high_thr"], btc_vol_risk_mult=d["btc_vol_risk_mult"],
                dc_len=d["dc_len"], dc_min_adx=d["dc_min_adx"], dc_vol_mult=d["dc_vol_mult"],
                dc_trail_long=d["dc_trail_long"], dc_trail_short=d["dc_trail_short"],
                dc_be_r=d["dc_be_r"], dc_max_slots=d["dc_max_slots"], dc_risk_mult=d["dc_risk_mult"],
                fund_mode=d["fund_mode"], fund_thr=d["fund_thr"], fund_scale_mult=d["fund_scale_mult"],
                short_risk_mult=d["short_risk_mult"],
            ),
        )
    for t in (0.050, 0.055, 0.060, 0.065, 0.070):
        for m in (0.60, 0.70, 0.80):
            cd = f"PL_BTC_{int(t*1000)}_{int(m*100)}"
            cr_all_cfgs[cd] = ("高原C1", CleanCryptoCfg(code=cd, btc_atr_high_thr=t, btc_vol_risk_mult=m))
    for r in (1.15, 1.25, 1.35, 1.50, 1.65, 1.80, 2.00):
        cd = f"PL_BE_{int(r*100)}"
        cr_all_cfgs[cd] = ("高原C2", CleanCryptoCfg(code=cd, dc_be_r=r))
    for s in (0.75, 0.80, 0.85, 0.90, 0.95):
        cd = f"PL_SH_{int(s*100)}"
        cr_all_cfgs[cd] = ("高原C3", CleanCryptoCfg(code=cd, short_risk_mult=s))
    for t in (0.00020, 0.00025, 0.00030, 0.00035, 0.00040, 0.00050):
        cd = f"PL_FS_{int(t*100000)}"
        cr_all_cfgs[cd] = ("高原C3", CleanCryptoCfg(code=cd, fund_mode="AVG3_SCALE", fund_thr=t))

    cr_rets_main: Dict[str, List[float]] = {}
    cr_rets_9y: Dict[str, List[float]] = {}
    cr_sr_non_ann_main: List[float] = []
    cr_sr_non_ann_9y: List[float] = []
    cr_runs_main: Dict[str, Dict[str, Any]] = {}
    cr_runs_oos: Dict[str, Dict[str, Any]] = {}

    for code, (_, c_obj) in cr_all_cfgs.items():
        rm = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, c_obj)
        ro = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, c_obj)
        cr_runs_main[code] = rm
        cr_runs_oos[code] = ro
        cr_rets_main[code] = rm["_rets"]
        sp_d, sp_e, _ = clean_splice_crypto(ro, rm)
        sp_sum = summarize_curve(sp_d, sp_e, bars_per_year=365.25)
        cr_rets_9y[code] = sp_sum["_rets"]
        arr_m = np.asarray(rm["_rets"], dtype=float)
        arr_9 = np.asarray(sp_sum["_rets"], dtype=float)
        cr_sr_non_ann_main.append(float(np.mean(arr_m) / (np.std(arr_m, ddof=1) + 1e-12)))
        cr_sr_non_ann_9y.append(float(np.mean(arr_9) / (np.std(arr_9, ddof=1) + 1e-12)))

    cr_neff_main = _estimate_effective_trials(cr_rets_main)
    cr_dsr = {
        "n_total_trials": len(cr_all_cfgs),
        "n_effective_trials_eigen": cr_neff_main,
        "COMBO_ALL3_main_N73": compute_deflated_sharpe_ratio(cr_rets_main["COMBO_ALL3"], cr_sr_non_ann_main, len(cr_all_cfgs), 365.25),
        "COMBO_ALL3_main_Neff": compute_deflated_sharpe_ratio(cr_rets_main["COMBO_ALL3"], cr_sr_non_ann_main, max(2, round(cr_neff_main)), 365.25),
        "COMBO_ALL3_9y_N73": compute_deflated_sharpe_ratio(cr_rets_9y["COMBO_ALL3"], cr_sr_non_ann_9y, len(cr_all_cfgs), 365.25),
        "C1_BTCVOL_HIGH_main_N73": compute_deflated_sharpe_ratio(cr_rets_main["C1_BTCVOL_HIGH"], cr_sr_non_ann_main, len(cr_all_cfgs), 365.25),
        "C2_DC_BE_150_main_N73": compute_deflated_sharpe_ratio(cr_rets_main["C2_DC_BE_150"], cr_sr_non_ann_main, len(cr_all_cfgs), 365.25),
        "C3_SHORT_RISK_085_main_N73": compute_deflated_sharpe_ratio(cr_rets_main["C3_SHORT_RISK_085"], cr_sr_non_ann_main, len(cr_all_cfgs), 365.25),
    }
    cr_mt_main = compute_multiple_testing_pvalues(
        cr_rets_main["V0_BASE"],
        {k: v for k, v in cr_rets_main.items() if k != "V0_BASE"},
        block_len=30, n_boot=2000, seed=20261211,
    )
    cr_mt_9y = compute_multiple_testing_pvalues(
        cr_rets_9y["V0_BASE"],
        {k: v for k, v in cr_rets_9y.items() if k != "V0_BASE"},
        block_len=30, n_boot=2000, seed=20261211,
    )
    cr_pbo_main = compute_cscv_pbo(cr_rets_main, n_slices=10, bars_per_year=365.25)
    cr_pbo_9y = compute_cscv_pbo(cr_rets_9y, n_slices=12, bars_per_year=365.25)

    # 加密严格 Anchored Walk-Forward（截点1: 2020-12-31 盲测 2021-2026；截点2: 2021-12-31 盲测 2022-2026；截点3: 2023-12-31 盲测 2024-2026）
    single_cr_codes = [k for k, (g, _) in cr_all_cfgs.items() if g in ("C1同向风控", "C2降频提质", "C3费率多空")]

    def _eval_crypto_wf(is_mode: str) -> Dict[str, Any]:
        # is_mode: "2018_2020" | "2018_2021" | "2021_2023"
        def _run_slice(cfg_obj: CleanCryptoCfg, is_40: bool = False) -> Tuple[Dict[str, Any], Dict[str, Any]]:
            c_use = CleanCryptoCfg(**{**cfg_obj.__dict__, "sl_slip": 0.0040 if is_40 else 0.0020})
            if is_mode == "2018_2020":
                r_is = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, c_use)
                r_oos = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, c_use)
            elif is_mode == "2018_2021":
                ro_0 = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, c_use)
                rm_21 = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2022, c_use)
                sd_is, se_is, _ = clean_splice_crypto(ro_0, rm_21)
                r_is = summarize_curve(sd_is, se_is, 365.25)
                r_oos = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2022, ms_2027, c_use)
            else:  # 2021_2023 -> 2024_2026
                r_is = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2024, c_use)
                r_oos = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2024, ms_2027, c_use)
            return r_is, r_oos

        b_is20, b_oos20 = _run_slice(CleanCryptoCfg(code="V0_BASE"), False)
        b_is40, _ = _run_slice(CleanCryptoCfg(code="V0_BASE"), True)

        picks = {}
        for grp in ("C1同向风控", "C2降频提质", "C3费率多空"):
            cands = []
            for cd in single_cr_codes:
                g, co = cr_all_cfgs[cd]
                if g != grp:
                    continue
                ri20, _ = _run_slice(co, False)
                ri40, _ = _run_slice(co, True)
                sc20 = _composite_score(ri20, b_is20)
                sc40 = _composite_score(ri40, b_is40)
                if sc20 > 0:
                    cands.append((0.6 * sc20 + 0.4 * sc40, cd))
            cands.sort(reverse=True)
            picks[grp] = cands[0][1] if cands else "NONE"

        # 合并 IS 自动选出的三方向冠军
        base_d = CleanCryptoCfg(code="WF_AUTO").__dict__.copy()
        def_d = CleanCryptoCfg(code="WF_AUTO").__dict__
        for p_cd in picks.values():
            if p_cd != "NONE":
                src_d = cr_all_cfgs[p_cd][1].__dict__
                for k, v in src_d.items():
                    if k != "code" and v != def_d[k]:
                        base_d[k] = v
        wf_cfg = CleanCryptoCfg(**base_d)
        _, wf_oos = _run_slice(wf_cfg, False)
        _, all3_oos = _run_slice(cr_all_cfgs["COMBO_ALL3"][1], False)
        return {
            "auto_selected_at_cutoff": picks,
            "base_oos": {k: b_oos20[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "wf_auto_combo_oos": {k: wf_oos[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "fixed_combo_all3_oos": {k: all3_oos[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
        }

    cr_walk_forward = {
        "freeze_2020_12_31_blind_2021_2026": _eval_crypto_wf("2018_2020"),
        "freeze_2021_12_31_blind_2022_2026": _eval_crypto_wf("2018_2021"),
        "freeze_2023_12_31_blind_2024_2026": _eval_crypto_wf("2021_2023"),
    }

    # 3.2 构建美股全部 62 个候选配置（38 主表 + 24 高原/对照）
    us_all_raw_cfgs: Dict[str, Dict[str, Any]] = {}
    for code, entry in ref_p2["experiments"].items():
        us_all_raw_cfgs[code] = dict(entry["cfg"])
    for s2, s3 in ((0.90, 0.75), (0.85, 0.65), (0.80, 0.60), (0.75, 0.50), (0.70, 0.40)):
        cd = f"PL_SEC_{int(s2*100)}_{int(s3*100)}"
        us_all_raw_cfgs[cd] = {"code": cd, "group": "高原U1", "sector_scales": [1.0, s2, s3]}
    for v in (20, 22, 24, 25, 26, 28, 30):
        cd = f"PL_VIX_{v}"
        us_all_raw_cfgs[cd] = {"code": cd, "group": "高原U2", "vix_thr": float(v)}
    extra_u4_specs = [
        ("CTRL_FLAT_150", {"risk_pct": 0.0150}),
        ("CTRL_FLAT_165", {"risk_pct": 0.0165}),
        ("CTRL_FLAT_175", {"risk_pct": 0.0175}),
        ("CTRL_FLAT_185", {"risk_pct": 0.0185}),
        ("PL_RS_NEUT_MILD", {"tilt_mode": "RS_CUSTOM", "rs_hi_thr": 0.30, "rs_lo_thr": 0.10, "rs_hi_risk": 0.0165, "rs_mid_risk": 0.0135, "rs_lo_risk": 0.0105}),
        ("PL_RS_NEUT_STR", {"tilt_mode": "RS_CUSTOM", "rs_hi_thr": 0.30, "rs_lo_thr": 0.10, "rs_hi_risk": 0.0175, "rs_mid_risk": 0.0130, "rs_lo_risk": 0.0095}),
        ("PL_RS_MILD_25_10", {"tilt_mode": "RS_CUSTOM", "rs_hi_thr": 0.25, "rs_lo_thr": 0.10, "rs_hi_risk": 0.0175, "rs_mid_risk": 0.0150, "rs_lo_risk": 0.0120}),
        ("PL_RS_MILD_30_10", {"tilt_mode": "RS_CUSTOM", "rs_hi_thr": 0.30, "rs_lo_thr": 0.10, "rs_hi_risk": 0.0175, "rs_mid_risk": 0.0150, "rs_lo_risk": 0.0120}),
        ("PL_RS_MILD_35_15", {"tilt_mode": "RS_CUSTOM", "rs_hi_thr": 0.35, "rs_lo_thr": 0.15, "rs_hi_risk": 0.0175, "rs_mid_risk": 0.0150, "rs_lo_risk": 0.0120}),
        ("PL_RS_STR_30_10", {"tilt_mode": "RS_CUSTOM", "rs_hi_thr": 0.30, "rs_lo_thr": 0.10, "rs_hi_risk": 0.0200, "rs_mid_risk": 0.0150, "rs_lo_risk": 0.0100}),
        ("COMBO_ALL_MILD", {"sector_scales": [1.0, 0.80, 0.60], "vix_thr": 25.0, "tilt_mode": "RS_MILD"}),
        ("COMBO_ALL_NEUT", {"sector_scales": [1.0, 0.80, 0.60], "vix_thr": 25.0, "tilt_mode": "RS_CUSTOM", "rs_hi_thr": 0.30, "rs_lo_thr": 0.10, "rs_hi_risk": 0.0175, "rs_mid_risk": 0.0130, "rs_lo_risk": 0.0095}),
    ]
    for cd, kw in extra_u4_specs:
        us_all_raw_cfgs[cd] = {"code": cd, "group": "高原U4", **kw}

    us_rets_10y: Dict[str, List[float]] = {}
    us_rets_27y: Dict[str, List[float]] = {}
    us_sr_10y: List[float] = []
    us_sr_27y: List[float] = []
    for code, rc in us_all_raw_cfgs.items():
        r10 = _run_us_candidate_generic(main34, qqq, vix, spy63, rc, "2017-01-01", "2026-12-31")
        r27 = _run_us_candidate_generic(hyb27, qqq, vix, spy63, rc, "2000-01-01", "2026-12-31")
        us_rets_10y[code] = r10["_rets"]
        us_rets_27y[code] = r27["_rets"]
        a10 = np.asarray(r10["_rets"], dtype=float)
        a27 = np.asarray(r27["_rets"], dtype=float)
        us_sr_10y.append(float(np.mean(a10) / (np.std(a10, ddof=1) + 1e-12)))
        us_sr_27y.append(float(np.mean(a27) / (np.std(a27, ddof=1) + 1e-12)))

    us_neff_10y = _estimate_effective_trials(us_rets_10y)
    us_neff_27y = _estimate_effective_trials(us_rets_27y)
    us_dsr = {
        "n_total_trials": len(us_all_raw_cfgs),
        "n_effective_trials_10y": us_neff_10y,
        "n_effective_trials_27y": us_neff_27y,
        "COMBO_U1_U4_10y_N62": compute_deflated_sharpe_ratio(us_rets_10y["COMBO_U1_U4"], us_sr_10y, len(us_all_raw_cfgs), 252.0),
        "COMBO_U1_U4_10y_Neff": compute_deflated_sharpe_ratio(us_rets_10y["COMBO_U1_U4"], us_sr_10y, max(2, round(us_neff_10y)), 252.0),
        "COMBO_U1_U4_27y_N62": compute_deflated_sharpe_ratio(us_rets_27y["COMBO_U1_U4"], us_sr_27y, len(us_all_raw_cfgs), 252.0),
        "U1_SECSCALE_80_10y_N62": compute_deflated_sharpe_ratio(us_rets_10y["U1_SECSCALE_80"], us_sr_10y, len(us_all_raw_cfgs), 252.0),
        "U4_RS_TILT_STRONG_10y_N62": compute_deflated_sharpe_ratio(us_rets_10y["U4_RS_TILT_STRONG"], us_sr_10y, len(us_all_raw_cfgs), 252.0),
        "U4_RS_TILT_MILD_10y_N62": compute_deflated_sharpe_ratio(us_rets_10y["U4_RS_TILT_MILD"], us_sr_10y, len(us_all_raw_cfgs), 252.0),
    }
    us_mt_10y = compute_multiple_testing_pvalues(
        us_rets_10y["V0_BASE"],
        {k: v for k, v in us_rets_10y.items() if k != "V0_BASE"},
        block_len=20, n_boot=2000, seed=20261211,
    )
    us_mt_27y = compute_multiple_testing_pvalues(
        us_rets_27y["V0_BASE"],
        {k: v for k, v in us_rets_27y.items() if k != "V0_BASE"},
        block_len=20, n_boot=2000, seed=20261211,
    )
    us_pbo_10y = compute_cscv_pbo(us_rets_10y, n_slices=10, bars_per_year=252.0)
    us_pbo_27y = compute_cscv_pbo(us_rets_27y, n_slices=12, bars_per_year=252.0)

    # 美股严格 Anchored Walk-Forward（截点1: 2016-12-31 盲测 2017-2026；截点2: 2021-12-31 盲测 2022-2026）
    single_us_codes = [
        k for k, entry in ref_p2["experiments"].items()
        if entry["cfg"]["group"] in ("U1行业风控", "U2宏观护盾", "U3收盘止损", "U4槽位仓位") and "GAP" not in k
    ]

    def _eval_us_wf(cutoff_year: int) -> Dict[str, Any]:
        is_start, is_end = "2000-01-01", f"{cutoff_year}-12-31"
        oos_start, oos_end = f"{cutoff_year + 1}-01-01", "2026-12-31"
        b_is = _run_us_candidate_generic(hyb27, qqq, vix, spy63, us_all_raw_cfgs["V0_BASE"], is_start, is_end)
        b_oos_hyb = _run_us_candidate_generic(hyb27, qqq, vix, spy63, us_all_raw_cfgs["V0_BASE"], oos_start, oos_end)
        b_oos_m34 = _run_us_candidate_generic(main34, qqq, vix, spy63, us_all_raw_cfgs["V0_BASE"], oos_start, oos_end)

        picks = {}
        for grp in ("U1行业风控", "U2宏观护盾", "U3收盘止损", "U4槽位仓位"):
            cands = []
            for cd in single_us_codes:
                rc = us_all_raw_cfgs[cd]
                if rc.get("group") != grp:
                    continue
                ri = _run_us_candidate_generic(hyb27, qqq, vix, spy63, rc, is_start, is_end)
                sc = _composite_score(ri, b_is)
                if sc > 0 and ri["calmar"] >= b_is["calmar"] * 0.95:
                    cands.append((sc, cd))
            cands.sort(reverse=True)
            picks[grp] = cands[0][1] if cands else "NONE"

        # 合并全方向冠军 + 仅 U1/U4 冠军（不含宏观/止损改动的仓位层冠军）
        def _merge_raw(p_list: List[str]) -> Dict[str, Any]:
            m_cfg = dict(us_all_raw_cfgs["V0_BASE"])
            m_cfg["code"] = "WF_AUTO"
            def_c = us_all_raw_cfgs["V0_BASE"]
            for p_cd in p_list:
                if p_cd != "NONE":
                    for k, v in us_all_raw_cfgs[p_cd].items():
                        if k not in ("code", "group", "label") and v != def_c.get(k):
                            m_cfg[k] = v
            return m_cfg

        wf_all_cfg = _merge_raw(list(picks.values()))
        wf_u1u4_cfg = _merge_raw([picks["U1行业风控"], picks["U4槽位仓位"]])
        wf_all_oos_m34 = _run_us_candidate_generic(main34, qqq, vix, spy63, wf_all_cfg, oos_start, oos_end)
        wf_u1u4_oos_m34 = _run_us_candidate_generic(main34, qqq, vix, spy63, wf_u1u4_cfg, oos_start, oos_end)
        fixed_u1u4_oos_m34 = _run_us_candidate_generic(main34, qqq, vix, spy63, us_all_raw_cfgs["COMBO_U1_U4"], oos_start, oos_end)
        fixed_u1u4_oos_hyb = _run_us_candidate_generic(hyb27, qqq, vix, spy63, us_all_raw_cfgs["COMBO_U1_U4"], oos_start, oos_end)
        return {
            "auto_selected_at_cutoff": picks,
            "base_oos_main34": {k: b_oos_m34[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "wf_auto_all4_oos_main34": {k: wf_all_oos_m34[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "wf_auto_u1u4_oos_main34": {k: wf_u1u4_oos_m34[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "fixed_combo_u1_u4_oos_main34": {k: fixed_u1u4_oos_m34[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "base_oos_hyb27": {k: b_oos_hyb[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "fixed_combo_u1_u4_oos_hyb27": {k: fixed_u1u4_oos_hyb[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
        }

    us_walk_forward = {
        "freeze_2016_12_31_blind_2017_2026": _eval_us_wf(2016),
        "freeze_2021_12_31_blind_2022_2026": _eval_us_wf(2021),
    }

    # ══════════════════════════════════════════════════════════════════════════
    # 模块 5：美股 COMBO_U1_U4 尾部风险、Leave-Top2-Out、官方 GICS 11 行业与 PIT 95 宽池检验
    # ══════════════════════════════════════════════════════════════════════════
    # 5.1 单笔亏损尾部风险分布（MAIN34 10Y / HYB27 27Y / CRASHMIX53 10Y）
    tail_cfgs = [
        ("V0_BASE", CleanUsCfg(code="V0_BASE")),
        ("U4_RS_TILT_STRONG_ONLY", CleanUsCfg(code="U4_STRONG", tilt_mode="RS_STRONG")),
        ("COMBO_U1_U4_STRONG", CleanUsCfg(code="COMBO_U1_U4", sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG")),
        ("COMBO_U1_U4_MILD", CleanUsCfg(code="COMBO_U1_U4_MILD", sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD")),
    ]
    tail_risk_audit: Dict[str, Dict[str, Any]] = {}
    for p_tag, p_list, s_d in [
        ("MAIN34_10Y", main34, "2017-01-01"),
        ("HYB27_27Y", hyb27, "2000-01-01"),
        ("CRASHMIX53_10Y", crash53, "2017-01-01"),
    ]:
        tail_risk_audit[p_tag] = {}
        for c_lbl, c_obj in tail_cfgs:
            r_det = run_clean_us(p_list, qqq, reg_base, sh_base, spy63, c_obj, s_d, "2026-12-31", record_details=True)
            tail_risk_audit[p_tag][c_lbl] = _tail_distribution(r_det["_trade_log"])

    # 5.2 Leave-One-Out & Leave-Top2-Out 妖股依赖度压测（10Y 与 27Y）
    r_b10_det = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(), "2017-01-01", "2026-12-31", record_details=True)
    r_u10_det = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG"), "2017-01-01", "2026-12-31", record_details=True)
    r_u27_det = run_clean_us(hyb27, qqq, reg_base, sh_base, spy63, CleanUsCfg(sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG"), "2000-01-01", "2026-12-31", record_details=True)

    top10y_syms = sorted(r_u10_det["pnl_by_sym"].items(), key=lambda x: -x[1])
    top27y_syms = sorted(r_u27_det["pnl_by_sym"].items(), key=lambda x: -x[1])
    delta_by_sym_10y = sorted(
        [(s, round(r_u10_det["pnl_by_sym"].get(s, 0.0) - r_b10_det["pnl_by_sym"].get(s, 0.0), 2)) for s in set(r_u10_det["pnl_by_sym"]) | set(r_b10_det["pnl_by_sym"])],
        key=lambda x: -x[1],
    )

    loo_tests_10y = {}
    t1_10, t2_10 = top10y_syms[0][0], top10y_syms[1][0]
    for tag_drop, drop_set in [
        ("FULL_POOL", set()),
        (f"EX_TOP1_{t1_10}", {t1_10}),
        (f"EX_TOP2_{t1_10}_{t2_10}", {t1_10, t2_10}),
        ("EX_NVDAUSDT", {"NVDAUSDT"}),
        ("EX_MRVLUSDT", {"MRVLUSDT"}),
        ("EX_DELLUSDT", {"DELLUSDT"}),
        ("EX_PLTRUSDT", {"PLTRUSDT"}),
    ]:
        rb = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(exclude_symbols=drop_set), "2017-01-01", "2026-12-31")
        ru_str = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG", exclude_symbols=drop_set), "2017-01-01", "2026-12-31")
        ru_mld = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD", exclude_symbols=drop_set), "2017-01-01", "2026-12-31")
        loo_tests_10y[tag_drop] = {
            "base": {"cagr": rb["cagr_pct"], "dd": rb["maxdd_pct"], "calmar": rb["calmar"], "sharpe": rb["sharpe"]},
            "u1u4_strong": {"cagr": ru_str["cagr_pct"], "dd": ru_str["maxdd_pct"], "calmar": ru_str["calmar"], "sharpe": ru_str["sharpe"]},
            "u1u4_mild": {"cagr": ru_mld["cagr_pct"], "dd": ru_mld["maxdd_pct"], "calmar": ru_mld["calmar"], "sharpe": ru_mld["sharpe"]},
        }

    t1_27, t2_27 = top27y_syms[0][0], top27y_syms[1][0]
    loo_tests_27y = {}
    for tag_drop, drop_set in [
        ("FULL_HYB27", set()),
        (f"EX_TOP1_{t1_27}", {t1_27}),
        (f"EX_TOP2_{t1_27}_{t2_27}", {t1_27, t2_27}),
    ]:
        rb = run_clean_us(hyb27, qqq, reg_base, sh_base, spy63, CleanUsCfg(exclude_symbols=drop_set), "2000-01-01", "2026-12-31")
        ru_str = run_clean_us(hyb27, qqq, reg_base, sh_base, spy63, CleanUsCfg(sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG", exclude_symbols=drop_set), "2000-01-01", "2026-12-31")
        ru_mld = run_clean_us(hyb27, qqq, reg_base, sh_base, spy63, CleanUsCfg(sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD", exclude_symbols=drop_set), "2000-01-01", "2026-12-31")
        loo_tests_27y[tag_drop] = {
            "base": {"cagr": rb["cagr_pct"], "dd": rb["maxdd_pct"], "calmar": rb["calmar"], "sharpe": rb["sharpe"]},
            "u1u4_strong": {"cagr": ru_str["cagr_pct"], "dd": ru_str["maxdd_pct"], "calmar": ru_str["calmar"], "sharpe": ru_str["sharpe"]},
            "u1u4_mild": {"cagr": ru_mld["cagr_pct"], "dd": ru_mld["maxdd_pct"], "calmar": ru_mld["calmar"], "sharpe": ru_mld["sharpe"]},
        }

    # 5.3 官方标准 GICS 11 行业映射 vs 自定义 8 行业敏感度审计
    gics11_vs_custom8 = {}
    for map_mode in ("CUSTOM8", "GICS11"):
        for c_name, sc_t, t_m in [
            ("V0_BASE", (1.0, 1.0, 1.0), "NONE"),
            ("U1_SECSCALE_80", (1.0, 0.80, 0.60), "NONE"),
            ("COMBO_U1_U4_STRONG", (1.0, 0.80, 0.60), "RS_STRONG"),
            ("COMBO_U1_U4_MILD", (1.0, 0.80, 0.60), "RS_MILD"),
        ]:
            if map_mode == "GICS11" and c_name == "V0_BASE":
                continue
            key = f"{c_name}__{map_mode}"
            co = CleanUsCfg(code=key, sector_scales=sc_t, sector_map_mode=map_mode, tilt_mode=t_m)
            co_st = CleanUsCfg(**{**co.__dict__, "fee_side": 0.0010, "slip_side": 0.0020})
            rm10 = run_clean_us(main34, qqq, reg_base, sh_base, spy63, co, "2017-01-01", "2026-12-31")
            rst10 = run_clean_us(main34, qqq, reg_base, sh_base, spy63, co_st, "2017-01-01", "2026-12-31")
            rh27 = run_clean_us(hyb27, qqq, reg_base, sh_base, spy63, co, "2000-01-01", "2026-12-31")
            roos = run_clean_us(hyb27, qqq, reg_base, sh_base, spy63, co, "2000-01-01", "2016-12-31")
            rind = run_clean_us(indep34, qqq, reg_base, sh_base, spy63, co, "2017-01-01", "2026-12-31")
            rq4 = run_clean_us(q4_new34, qqq, reg_base, sh_base, spy63, co, "2017-01-01", "2026-12-31")
            gics11_vs_custom8[key] = {
                "avg_risk_10y": rm10["avg_entry_risk_pct"],
                "m10": {k: rm10[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
                "st10_cagr": rst10["cagr_pct"],
                "h27": {k: rh27[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
                "oos_calmar": roos["calmar"],
                "ind10_calmar": rind["calmar"],
                "q4new34_10y": {k: rq4[k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            }

    # 5.4 Q4_NEW34 10Y 小幅跑输逐因子与逐标的尸检（+879.3% vs +908.6%）
    q4_b = run_clean_us(q4_new34, qqq, reg_base, sh_base, spy63, CleanUsCfg(), "2017-01-01", "2026-12-31", record_details=True)
    q4_u1_only = run_clean_us(q4_new34, qqq, reg_base, sh_base, spy63, CleanUsCfg(sector_scales=(1.0, 0.80, 0.60)), "2017-01-01", "2026-12-31", record_details=True)
    q4_u4s_only = run_clean_us(q4_new34, qqq, reg_base, sh_base, spy63, CleanUsCfg(tilt_mode="RS_STRONG"), "2017-01-01", "2026-12-31", record_details=True)
    q4_u4m_only = run_clean_us(q4_new34, qqq, reg_base, sh_base, spy63, CleanUsCfg(tilt_mode="RS_MILD"), "2017-01-01", "2026-12-31", record_details=True)
    q4_u1u4s = run_clean_us(q4_new34, qqq, reg_base, sh_base, spy63, CleanUsCfg(sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG"), "2017-01-01", "2026-12-31", record_details=True)
    q4_u1u4m = run_clean_us(q4_new34, qqq, reg_base, sh_base, spy63, CleanUsCfg(sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD"), "2017-01-01", "2026-12-31", record_details=True)

    q4_sym_diffs = sorted(
        [(s, round(q4_u1u4s["pnl_by_sym"].get(s, 0.0) - q4_b["pnl_by_sym"].get(s, 0.0), 2), round(q4_b["pnl_by_sym"].get(s, 0.0), 2), round(q4_u1u4s["pnl_by_sym"].get(s, 0.0), 2))
         for s in set(q4_b["pnl_by_sym"]) | set(q4_u1u4s["pnl_by_sym"])],
        key=lambda x: x[1],
    )
    # 核查新换入 5 股中 RS>=30% 被赋予 2.0% 风险时的盈亏情况
    q4_new5_high_rs_trades = [
        t for t in q4_u1u4s["_trade_log"]
        if t["sym"] in {"CRWDUSDT", "PDDUSDT", "CCLUSDT", "RKTUSDT", "MRNAUSDT"} and t["rs_at_sig"] >= 0.30
    ]
    q4_forensic_autopsy = {
        "ablation_2x2_on_q4new34_10y": {
            "V0_BASE": {k: q4_b[k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "U1_SECSCALE_80_ONLY": {k: q4_u1_only[k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "U4_RS_STRONG_ONLY": {k: q4_u4s_only[k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "U4_RS_MILD_ONLY": {k: q4_u4m_only[k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "COMBO_U1_U4_STRONG": {k: q4_u1u4s[k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "COMBO_U1_U4_MILD": {k: q4_u1u4m[k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe")},
        },
        "worst_5_symbol_deltas_u1u4_minus_base_usd": q4_sym_diffs[:6],
        "best_5_symbol_deltas_u1u4_minus_base_usd": list(reversed(q4_sym_diffs[-5:])),
        "new5_rs_ge_30_trades_count": len(q4_new5_high_rs_trades),
        "new5_rs_ge_30_losing_count": sum(1 for t in q4_new5_high_rs_trades if t["pnl_usd"] < 0),
        "new5_rs_ge_30_net_pnl_usd": round(sum(t["pnl_usd"] for t in q4_new5_high_rs_trades), 2),
        "new5_rs_ge_30_sample_losses": sorted([t for t in q4_new5_high_rs_trades if t["pnl_usd"] < 0], key=lambda x: x["pnl_pct_eq"])[:5],
    }

    # 5.5 Point-in-Time (PIT) 95 股宽池动态选池去幸存者偏差测试（27Y / OOS 00-16 / 10Y）
    pit_audit: Dict[str, Any] = {"broad_stock_count": len(broad95), "modes": {}}
    for p_mode in ("PIT_TOP30_DV_ANNUAL", "PIT_TOP30_DV_SEMI", "PIT_TOP30_DV_VOL", "NONE_ALL95"):
        actual_pm = "NONE" if p_mode == "NONE_ALL95" else p_mode
        pit_audit["modes"][p_mode] = {}
        for pr_tag, s_d, e_d in [
            ("27Y_00_26", "2000-01-01", "2026-12-31"),
            ("OOS_00_16", "2000-01-01", "2016-12-31"),
            ("10Y_17_26", "2017-01-01", "2026-12-31"),
        ]:
            row_res = {}
            for c_tag, sc_t, sec_m, t_m in [
                ("V0_BASE", (1.0, 1.0, 1.0), "CUSTOM8", "NONE"),
                ("U1_ONLY_CUSTOM8", (1.0, 0.80, 0.60), "CUSTOM8", "NONE"),
                ("U4_STRONG_ONLY", (1.0, 1.0, 1.0), "CUSTOM8", "RS_STRONG"),
                ("U4_MILD_ONLY", (1.0, 1.0, 1.0), "CUSTOM8", "RS_MILD"),
                ("COMBO_U1_U4_STRONG", (1.0, 0.80, 0.60), "CUSTOM8", "RS_STRONG"),
                ("COMBO_U1_U4_MILD", (1.0, 0.80, 0.60), "CUSTOM8", "RS_MILD"),
                ("COMBO_U1_U4_GICS11", (1.0, 0.80, 0.60), "GICS11", "RS_STRONG"),
            ]:
                rp = run_clean_us(
                    broad95, qqq, reg_base, sh_base, spy63,
                    CleanUsCfg(code=c_tag, sector_scales=sc_t, sector_map_mode=sec_m, tilt_mode=t_m, pit_mode=actual_pm),
                    s_d, e_d,
                )
                row_res[c_tag] = {
                    "cagr_pct": rp["cagr_pct"], "maxdd_pct": rp["maxdd_pct"],
                    "calmar": rp["calmar"], "sharpe": rp["sharpe"], "trades": rp["trades"],
                }
            pit_audit["modes"][p_mode][pr_tag] = row_res

    # ══════════════════════════════════════════════════════════════════════════
    # 模块 6：跨赛道 65/35 + H5b 耦合块抽样、非静态池 8.9Y 拼接与 11.3 月水下期脆弱度审判
    # ══════════════════════════════════════════════════════════════════════════
    # 6.1 准备 NO_H1 双腿配对日收益供真正耦合块抽样（路径内实时执行双腿 H1 降档 + H5b 再平衡）
    us_noh1_base = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(dd_throttle=False), "2017-01-01", "2026-12-31")
    us_noh1_u1u4 = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(dd_throttle=False, sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG"), "2017-01-01", "2026-12-31")
    us_noh1_mild = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(dd_throttle=False, sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD"), "2017-01-01", "2026-12-31")

    cr_noh1_base_m = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, CleanCryptoCfg(dd_throttle=False))
    cr_noh1_base_o = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, CleanCryptoCfg(dd_throttle=False))
    cr_noh1_all3_m = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, CleanCryptoCfg(dd_throttle=False, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, dc_be_r=1.50, short_risk_mult=0.85))
    cr_noh1_all3_o = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, CleanCryptoCfg(dd_throttle=False, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, dc_be_r=1.50, short_risk_mult=0.85))

    sp_noh1_base = clean_splice_crypto(cr_noh1_base_o, cr_noh1_base_m)
    sp_noh1_all3 = clean_splice_crypto(cr_noh1_all3_o, cr_noh1_all3_m)

    coupled_boot_results = {}
    for jb_code, u_nh, c_m_nh, c_sp_nh in [
        ("BASE_BOTH", us_noh1_base, cr_noh1_base_m, sp_noh1_base),
        ("UPG_CRYPTO_ONLY", us_noh1_base, cr_noh1_all3_m, sp_noh1_all3),
        ("UPG_US_ONLY", us_noh1_u1u4, cr_noh1_base_m, sp_noh1_base),
        ("UPG_BOTH_MILD", us_noh1_mild, cr_noh1_all3_m, sp_noh1_all3),
        ("UPG_BOTH_STRONG", us_noh1_u1u4, cr_noh1_all3_m, sp_noh1_all3),
    ]:
        j5_pair = run_clean_joint(u_nh["_dates"], u_nh["_eq"], u_nh["_idle_frac"], c_m_nh["_dates"], c_m_nh["_eq"], c_m_nh["_free_frac"], "2021-01-01", "H5B", False)["_paired"]
        j8_pair = run_clean_joint(u_nh["_dates"], u_nh["_eq"], u_nh["_idle_frac"], c_sp_nh[0], c_sp_nh[1], c_sp_nh[2], "2018-01-01", "H5B", False)["_paired"]
        coupled_boot_results[jb_code] = {
            "coupled_5y_with_leg_h1_and_h5b": coupled_joint_block_bootstrap(j5_pair, 30, 1825, 2000, 20261211, apply_leg_h1=True),
            "coupled_8y_with_leg_h1_and_h5b": coupled_joint_block_bootstrap(j8_pair, 30, 1825, 2000, 20261211, apply_leg_h1=True),
        }

    # 6.2 去静态池幸存者溢价的 8.9Y (2018-2026) & 5.9Y (2021-2026) 联合压测（HYB27 / INDEP34 / PIT_TOP30_DV_ANNUAL）
    sp_h1_base = clean_splice_crypto(cr_runs_oos["V0_BASE"], cr_runs_main["V0_BASE"])
    sp_h1_all3 = clean_splice_crypto(cr_runs_oos["COMBO_ALL3"], cr_runs_main["COMBO_ALL3"])

    non_survivorship_joint = {}
    for u_pool_name, u_pool_list, pm in [
        ("STATIC_OLD34_REF", main34, "NONE"),
        ("HYB27_MIXED", hyb27, "NONE"),
        ("INDEP34_BLUECHIP", indep34, "NONE"),
        ("PIT_TOP30_DV_ANNUAL_95", broad95, "PIT_TOP30_DV_ANNUAL"),
        ("Q4_NEW34_CURRENT", q4_new34, "NONE"),
    ]:
        ub = run_clean_us(u_pool_list, qqq, reg_base, sh_base, spy63, CleanUsCfg(pit_mode=pm), "2017-01-01", "2026-12-31")
        uu_str = run_clean_us(u_pool_list, qqq, reg_base, sh_base, spy63, CleanUsCfg(sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG", pit_mode=pm), "2017-01-01", "2026-12-31")
        uu_mld = run_clean_us(u_pool_list, qqq, reg_base, sh_base, spy63, CleanUsCfg(sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD", pit_mode=pm), "2017-01-01", "2026-12-31")

        j8_b = run_clean_joint(ub["_dates"], ub["_eq"], ub["_idle_frac"], sp_h1_base[0], sp_h1_base[1], sp_h1_base[2], "2018-01-01", "H5B", False)
        j8_s = run_clean_joint(uu_str["_dates"], uu_str["_eq"], uu_str["_idle_frac"], sp_h1_all3[0], sp_h1_all3[1], sp_h1_all3[2], "2018-01-01", "H5B", False)
        j8_m = run_clean_joint(uu_mld["_dates"], uu_mld["_eq"], uu_mld["_idle_frac"], sp_h1_all3[0], sp_h1_all3[1], sp_h1_all3[2], "2018-01-01", "H5B", False)
        j5_b = run_clean_joint(ub["_dates"], ub["_eq"], ub["_idle_frac"], cr_runs_main["V0_BASE"]["_dates"], cr_runs_main["V0_BASE"]["_eq"], cr_runs_main["V0_BASE"]["_free_frac"], "2021-01-01", "H5B", False)
        j5_s = run_clean_joint(uu_str["_dates"], uu_str["_eq"], uu_str["_idle_frac"], cr_runs_main["COMBO_ALL3"]["_dates"], cr_runs_main["COMBO_ALL3"]["_eq"], cr_runs_main["COMBO_ALL3"]["_free_frac"], "2021-01-01", "H5B", False)
        j5_m = run_clean_joint(uu_mld["_dates"], uu_mld["_eq"], uu_mld["_idle_frac"], cr_runs_main["COMBO_ALL3"]["_dates"], cr_runs_main["COMBO_ALL3"]["_eq"], cr_runs_main["COMBO_ALL3"]["_free_frac"], "2021-01-01", "H5B", False)

        non_survivorship_joint[u_pool_name] = {
            "8_9y_base": {k: j8_b[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "maxuw_months")},
            "8_9y_upg_strong": {k: j8_s[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "maxuw_months")},
            "8_9y_upg_mild": {k: j8_m[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "maxuw_months")},
            "5_9y_base": {k: j5_b[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "maxuw_months")},
            "5_9y_upg_strong": {k: j5_s[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "maxuw_months")},
            "5_9y_upg_mild": {k: j5_m[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "maxuw_months")},
        }

    # 6.3 最长水下期（19.1 月 -> 11.3 月）临界跳变尸检与滑点扰动敏感度测试（±2bp / ±5bp / ±10bp & 不同起算日）
    u_s0 = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG"), "2017-01-01", "2026-12-31")
    c_s0 = cr_runs_main["COMBO_ALL3"]
    j5_0 = run_clean_joint(u_s0["_dates"], u_s0["_eq"], u_s0["_idle_frac"], c_s0["_dates"], c_s0["_eq"], c_s0["_free_frac"], "2021-01-01", "H5B", False)
    j5_map = dict(zip(j5_0["_dates"], j5_0["_eq"]))
    pk_2021 = max(v for d, v in j5_map.items() if "2021-01-01" <= d <= "2021-12-31")
    pk_2021_date = next(d for d, v in j5_map.items() if v == pk_2021)
    hi_2022_mid = max(v for d, v in j5_map.items() if "2022-05-01" <= d <= "2022-08-31")
    hi_2022_date = next(d for d, v in j5_map.items() if v == hi_2022_mid)
    surplus_pct_2022 = round((hi_2022_mid / pk_2021 - 1.0) * 100.0, 4)

    underwater_slippage_sensitivity = []
    for extra_bps in (-5, 0, 1, 2, 3, 5, 10):
        slip_add = extra_bps * 1e-4
        us_sl = max(0.0, 0.0 + slip_add)
        cr_sl = max(0.0, 0.0020 + slip_add)
        u_p = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG", slip_side=us_sl), "2017-01-01", "2026-12-31")
        c_p = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, CleanCryptoCfg(btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, dc_be_r=1.50, short_risk_mult=0.85, sl_slip=cr_sl, extra_all_exit_slip=max(0.0, slip_add)))
        jp = run_clean_joint(u_p["_dates"], u_p["_eq"], u_p["_idle_frac"], c_p["_dates"], c_p["_eq"], c_p["_free_frac"], "2021-01-01", "H5B", False)
        jm = dict(zip(jp["_dates"], jp["_eq"]))
        p21 = max(v for d, v in jm.items() if "2021-01-01" <= d <= "2021-12-31")
        h22 = max(v for d, v in jm.items() if "2022-05-01" <= d <= "2022-08-31")
        underwater_slippage_sensitivity.append({
            "extra_trade_slip_bps": extra_bps,
            "cagr_pct": jp["cagr_pct"],
            "maxdd_pct": jp["maxdd_pct"],
            "calmar": jp["calmar"],
            "maxuw_months": jp["maxuw_months"],
            "mid2022_vs_2021peak_pct": round((h22 / p21 - 1.0) * 100.0, 3),
        })

    underwater_startdate_sensitivity = []
    for st_d in ("2018-01-01", "2019-01-01", "2020-01-01", "2021-01-01", "2021-04-01", "2021-07-01"):
        jst = run_clean_joint(u_s0["_dates"], u_s0["_eq"], u_s0["_idle_frac"], sp_h1_all3[0], sp_h1_all3[1], sp_h1_all3[2], st_d, "H5B", False)
        jm = dict(zip(jst["_dates"], jst["_eq"]))
        p21 = max(v for d, v in jm.items() if d <= "2021-12-31")
        h22 = max(v for d, v in jm.items() if "2022-05-01" <= d <= "2022-08-31")
        underwater_startdate_sensitivity.append({
            "start_date": st_d,
            "maxuw_months": jst["maxuw_months"],
            "mid2022_vs_pre2022peak_pct": round((h22 / p21 - 1.0) * 100.0, 3),
        })

    return {
        "module3_statistical_trial": {
            "crypto_dsr": cr_dsr,
            "crypto_multiple_testing_main": {
                "n_candidates": cr_mt_main["n_candidates"],
                "global_wrc_p": cr_mt_main["global_wrc_p"],
                "global_max_t_p": cr_mt_main["global_max_t_p"],
                "key_rules": {k: cr_mt_main["per_code"][k] for k in ("COMBO_ALL3", "COMBO_C1_C2", "C1_BTCVOL_HIGH", "C2_DC_BE_150", "C3_SHORT_RISK_085")},
            },
            "crypto_multiple_testing_9y": {
                "global_wrc_p": cr_mt_9y["global_wrc_p"],
                "global_max_t_p": cr_mt_9y["global_max_t_p"],
                "key_rules": {k: cr_mt_9y["per_code"][k] for k in ("COMBO_ALL3", "COMBO_C1_C2", "C1_BTCVOL_HIGH", "C2_DC_BE_150", "C3_SHORT_RISK_085")},
            },
            "crypto_cscv_pbo_main": cr_pbo_main,
            "crypto_cscv_pbo_9y": cr_pbo_9y,
            "crypto_anchored_walk_forward": cr_walk_forward,
            "us_dsr": us_dsr,
            "us_multiple_testing_10y": {
                "n_candidates": us_mt_10y["n_candidates"],
                "global_wrc_p": us_mt_10y["global_wrc_p"],
                "global_max_t_p": us_mt_10y["global_max_t_p"],
                "key_rules": {k: us_mt_10y["per_code"][k] for k in ("COMBO_U1_U4", "U1_SECSCALE_80", "U4_RS_TILT_STRONG", "U4_RS_TILT_MILD")},
            },
            "us_multiple_testing_27y": {
                "global_wrc_p": us_mt_27y["global_wrc_p"],
                "global_max_t_p": us_mt_27y["global_max_t_p"],
                "key_rules": {k: us_mt_27y["per_code"][k] for k in ("COMBO_U1_U4", "U1_SECSCALE_80", "U4_RS_TILT_STRONG", "U4_RS_TILT_MILD")},
            },
            "us_cscv_pbo_10y": us_pbo_10y,
            "us_cscv_pbo_27y": us_pbo_27y,
            "us_anchored_walk_forward": us_walk_forward,
        },
        "module5_us_deep_audit": {
            "single_trade_tail_risk": tail_risk_audit,
            "top_contributors_10y_u1u4": top10y_syms[:6],
            "top_delta_contributors_10y": delta_by_sym_10y[:6],
            "leave_top_out_10y": loo_tests_10y,
            "leave_top_out_27y": loo_tests_27y,
            "gics11_vs_custom8_sensitivity": gics11_vs_custom8,
            "q4_new34_10y_forensic_autopsy": q4_forensic_autopsy,
            "pit_95_broad_universe_audit": pit_audit,
        },
        "module6_joint_and_fragility": {
            "coupled_multi_asset_bootstrap": coupled_boot_results,
            "non_survivorship_joint_matrix": non_survivorship_joint,
            "underwater_11_3m_fragility": {
                "peak_2021_date": pk_2021_date,
                "peak_2021_eq": round(pk_2021, 2),
                "mid_2022_high_date": hi_2022_date,
                "mid_2022_high_eq": round(hi_2022_mid, 2),
                "mid_2022_surplus_over_2021_peak_pct": surplus_pct_2022,
                "slippage_perturbation": underwater_slippage_sensitivity,
                "inception_date_sensitivity": underwater_startdate_sensitivity,
            },
        },
    }


if __name__ == "__main__":
    res = run_part2()
    out_p = HERE / "audit_part2.json"
    out_p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {out_p}")
