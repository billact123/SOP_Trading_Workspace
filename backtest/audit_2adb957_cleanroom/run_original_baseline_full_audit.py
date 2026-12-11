"""现网原版生产基线（SOP_US_v4 B 1.5% [A4/B0/C0 + Q4_NEW34 + H1_US] + SOP_Crypto_v7 @ 1.43% [H1a] + 跨赛道 65/35 + H5b）
全维度对抗式独立洁净室风险/收益审计脚本。

硬性洁净室红线：
1. 严禁 import 任何既有回测脚本（run_deployed_ef3b079_master_backtest / us_engine / Phase 1-3 脚本）及任何 bot/ 生产模块；
2. 完全基于原始 CSV 数据与 cleanroom_core.py 独立原语从零计算；
3. 输出完整机器可读证据至 backtest/audit_2adb957_cleanroom/original_baseline_audit_results.json。
"""
from __future__ import annotations

import csv
import json
import math
import random
import shutil
import statistics
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

THIS_DIR = Path(__file__).resolve().parent
ROOT_DIR = THIS_DIR.parents[1]
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from cleanroom_core import (  # noqa: E402
    CORE6,
    DATA_CRYPTO_4H,
    DATA_CRYPTO_AUDIT,
    DATA_US_27Y,
    OOS6,
    CleanCoinData,
    CleanCryptoCfg,
    CleanUsCfg,
    CleanUsSym,
    agg_utc_1d,
    build_clean_btc_atrp_map,
    build_clean_spy_r63,
    build_clean_us_macro,
    clean_splice_crypto,
    load_all_clean_us_data,
    load_crypto_4h_csv,
    load_funding_csv,
    run_clean_crypto,
    run_clean_joint,
    run_clean_us,
    summarize_curve,
)

FORBIDDEN_MODULES = {
    "run_deployed_ef3b079_master_backtest",
    "us_engine",
    "run_crypto_v7_phase1_research",
    "run_us_v4_phase2_research",
    "run_joint_phase3_diagnostics",
}

Q4_NEW34_SYMS: List[str] = [
    "NVDAUSDT", "AAPLUSDT", "MSFTUSDT", "AMZNUSDT", "GOOGLUSDT", "METAUSDT",
    "AVGOUSDT", "TSLAUSDT", "TSMUSDT", "CRWDUSDT", "PDDUSDT", "PLTRUSDT",
    "AMDUSDT", "QCOMUSDT", "ARMUSDT", "MUUSDT", "DELLUSDT", "MRVLUSDT",
    "QQQUSDT", "SPYUSDT", "IWMUSDT", "SMHUSDT", "SOXLUSDT", "TQQQUSDT",
    "LLYUSDT", "MRNAUSDT", "WMTUSDT", "CCLUSDT", "JPMUSDT", "GSUSDT",
    "RKTUSDT", "XOMUSDT", "CATUSDT", "NFLXUSDT",
]


def assert_cleanroom_isolation() -> None:
    for mod_name in list(sys.modules.keys()):
        if mod_name in FORBIDDEN_MODULES or mod_name == "bot" or mod_name.startswith("bot."):
            raise AssertionError(f"洁净室违规：检测到已加载禁止模块 {mod_name}")


def strip_priv(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if not k.startswith("_")}


def calc_trade_tail_stats(trade_log: List[Dict[str, Any]]) -> Dict[str, Any]:
    """提取单笔交易占账户净值盈亏%与R倍数的完整尾部风险分布。"""
    if not trade_log:
        return {}
    eq_pcts = sorted(float(t["pnl_pct_eq"]) for t in trade_log)
    r_mults = sorted(float(t["r_mult"]) for t in trade_log)
    losses = [x for x in eq_pcts if x < 0]
    wins = [x for x in eq_pcts if x > 0]
    n_loss = len(losses)

    def _pctile_worst(arr_asc: List[float], q_tail: float) -> float:
        if not arr_asc:
            return 0.0
        idx = max(0, min(len(arr_asc) - 1, int(math.floor((1.0 - q_tail) * len(arr_asc)))))
        return round(arr_asc[idx], 3)

    worst5 = sorted(trade_log, key=lambda x: float(x["pnl_pct_eq"]))[:5]
    best5 = sorted(trade_log, key=lambda x: -float(x["pnl_pct_eq"]))[:5]
    gap_sl_cnt = sum(1 for t in trade_log if t.get("is_gap_sl") or t.get("exit_tag") == "SL_GAP")

    return {
        "total_trades": len(trade_log),
        "win_count": len(wins),
        "loss_count": n_loss,
        "gap_sl_count": gap_sl_cnt,
        "avg_win_eq_pct": round(sum(wins) / len(wins), 3) if wins else 0.0,
        "avg_loss_eq_pct": round(sum(losses) / n_loss, 3) if losses else 0.0,
        "loss_p90_eq_pct": _pctile_worst(losses, 0.90),
        "loss_p95_eq_pct": _pctile_worst(losses, 0.95),
        "loss_p99_eq_pct": _pctile_worst(losses, 0.99),
        "worst_trade_eq_pct": round(eq_pcts[0], 3),
        "best_trade_eq_pct": round(eq_pcts[-1], 3),
        "worst_trade_r": round(r_mults[0], 3),
        "best_trade_r": round(r_mults[-1], 3),
        "cnt_loss_gt_1_5pct_eq": sum(1 for x in eq_pcts if x <= -1.5),
        "cnt_loss_gt_2_0pct_eq": sum(1 for x in eq_pcts if x <= -2.0),
        "cnt_loss_gt_2_5pct_eq": sum(1 for x in eq_pcts if x <= -2.5),
        "cnt_loss_gt_3_0pct_eq": sum(1 for x in eq_pcts if x <= -3.0),
        "worst5_trades": [
            {
                "sym": t.get("sym"),
                "date": t.get("exit_ds") or t.get("date"),
                "pnl_pct_eq": round(float(t["pnl_pct_eq"]), 3),
                "r_mult": round(float(t["r_mult"]), 3),
                "tag": ("GAP_SL" if t.get("is_gap_sl") else t.get("exit_tag", "SL")),
            }
            for t in worst5
        ],
        "best5_trades": [
            {
                "sym": t.get("sym"),
                "date": t.get("exit_ds") or t.get("date"),
                "pnl_pct_eq": round(float(t["pnl_pct_eq"]), 3),
                "r_mult": round(float(t["r_mult"]), 3),
            }
            for t in best5
        ],
    }


def run_qqq_bh_clean(qqq: CleanUsSym, start: str, end: str) -> Dict[str, Any]:
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    p0 = qqq.bars[qqq.by_date[dates[0]]]["open"]
    eq = [10000.0 * qqq.bars[qqq.by_date[d]]["close"] / p0 for d in dates]
    out = summarize_curve(dates, eq, bars_per_year=252.0)
    out["code"] = "QQQ_BH"
    return out


def run_btc_bh_clean(btc_bars: List[Any], start_ms: int, end_ms: int) -> Dict[str, Any]:
    daily: Dict[str, float] = {}
    p0: Optional[float] = None
    for b in btc_bars:
        if start_ms <= b.open_ms < end_ms:
            if p0 is None:
                p0 = b.open
            daily[b.date_str] = 10000.0 * b.close / p0
    d_dates = sorted(daily.keys())
    out = summarize_curve(d_dates, [daily[d] for d in d_dates], bars_per_year=365.25)
    out["code"] = "BTC_BH"
    return out


def physical_truncation_audit_v0(
    us_pool_q4: List[CleanUsSym],
    ms_2018: int,
    ms_2021: int,
) -> Dict[str, Any]:
    """模块 2：对现网原版 V0_BASE 进行物理磁盘 CSV 截断零未来函数校验（4 加密截点 + 4 美股 Q4_NEW34 截点）。"""
    out: Dict[str, Any] = {"crypto_v0": [], "us_q4_v0": []}

    # 1) 加密 V0_BASE 全量基准
    bars_main_full = {s: load_crypto_4h_csv(DATA_CRYPTO_4H / f"crypto_{s}_4h.csv") for s in CORE6}
    bars_oos_full = {s: load_crypto_4h_csv(DATA_CRYPTO_AUDIT / f"oos18_{s}_4h.csv") for s in OOS6}
    fund_main_full = {s: load_funding_csv(DATA_CRYPTO_AUDIT / f"funding_{s}.csv") for s in CORE6}
    fund_oos_full = {s: load_funding_csv(DATA_CRYPTO_AUDIT / f"funding_{s}.csv") for s in OOS6}

    btc1d_m = agg_utc_1d(bars_main_full["BTCUSDT"])
    coins_m = {40: {s: CleanCoinData(s, b, btc1d_m, 40) for s, b in bars_main_full.items()}}
    atrp_m = build_clean_btc_atrp_map(bars_main_full["BTCUSDT"])
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    full_cr_main = run_clean_crypto(coins_m, atrp_m, fund_main_full, ms_2021, ms_2027, CleanCryptoCfg("V0_BASE"), record_details=True)
    btc1d_o = agg_utc_1d(bars_oos_full["BTCUSDT"])
    coins_o = {40: {s: CleanCoinData(s, b, btc1d_o, 40) for s, b in bars_oos_full.items()}}
    atrp_o = build_clean_btc_atrp_map(bars_oos_full["BTCUSDT"])
    full_cr_oos = run_clean_crypto(coins_o, atrp_o, fund_oos_full, ms_2018, ms_2021, CleanCryptoCfg("V0_BASE"), record_details=True)

    tmp_dir = Path(tempfile.mkdtemp(prefix="sop_orig_trunc_"))
    try:
        for cutoff_date, is_oos in [
            ("2019-06-30", True),
            ("2022-06-30", False),
            ("2023-12-31", False),
            ("2025-03-31", False),
        ]:
            sub = tmp_dir / f"cr_{cutoff_date}"
            sub.mkdir(parents=True, exist_ok=True)
            syms = OOS6 if is_oos else CORE6
            src_dir = DATA_CRYPTO_AUDIT if is_oos else DATA_CRYPTO_4H
            prefix = "oos18_" if is_oos else "crypto_"
            cutoff_end_ms = int(datetime.strptime(cutoff_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) + 86400 * 1000

            trunc_bars = {}
            trunc_fund = {}
            for s in syms:
                src_p = src_dir / f"{prefix}{s}_4h.csv"
                dst_p = sub / f"{prefix}{s}_4h.csv"
                with open(src_p, "r", encoding="utf-8-sig", newline="") as fin, open(dst_p, "w", encoding="utf-8", newline="") as fout:
                    rd = csv.DictReader(fin)
                    wr = csv.DictWriter(fout, fieldnames=rd.fieldnames)
                    wr.writeheader()
                    for row in rd:
                        if int(row["open_time"]) < cutoff_end_ms:
                            wr.writerow(row)
                trunc_bars[s] = load_crypto_4h_csv(dst_p)

                f_src = DATA_CRYPTO_AUDIT / f"funding_{s}.csv"
                f_dst = sub / f"funding_{s}.csv"
                if f_src.exists():
                    with open(f_src, "r", encoding="utf-8-sig", newline="") as fin, open(f_dst, "w", encoding="utf-8", newline="") as fout:
                        rd = csv.DictReader(fin)
                        wr = csv.DictWriter(fout, fieldnames=rd.fieldnames)
                        wr.writeheader()
                        for row in rd:
                            if int(row["fundingTime"]) <= cutoff_end_ms:
                                wr.writerow(row)
                    trunc_fund[s] = load_funding_csv(f_dst)
                else:
                    trunc_fund[s] = ([], [])

            b1d_t = agg_utc_1d(trunc_bars["BTCUSDT"])
            c_t = {40: {s: CleanCoinData(s, b, b1d_t, 40) for s, b in trunc_bars.items()}}
            atrp_t = build_clean_btc_atrp_map(trunc_bars["BTCUSDT"])
            st_ms = ms_2018 if is_oos else ms_2021
            tr_res = run_clean_crypto(c_t, atrp_t, trunc_fund, st_ms, cutoff_end_ms, CleanCryptoCfg("V0_BASE"), record_details=True)

            ref_res = full_cr_oos if is_oos else full_cr_main
            ref_eq_map = dict(zip(ref_res["_dates"], ref_res["_eq"]))
            max_eq_diff = 0.0
            for d_str, eq_v in zip(tr_res["_dates"], tr_res["_eq"]):
                if d_str < cutoff_date and d_str in ref_eq_map:
                    max_eq_diff = max(max_eq_diff, abs(eq_v - ref_eq_map[d_str]))

            # 校验最后一个被截断的信号柱之前全部信号 100% 一致
            safe_sig_end = cutoff_end_ms - 4 * 3600 * 1000
            ref_sigs = [x for x in ref_res["_signal_trace"] if x[0] < safe_sig_end]
            tr_sigs = [x for x in tr_res["_signal_trace"] if x[0] < safe_sig_end]
            sig_mismatches = 0 if ref_sigs == tr_sigs else abs(len(ref_sigs) - len(tr_sigs)) + sum(1 for a, b in zip(ref_sigs, tr_sigs) if a != b)

            out["crypto_v0"].append({
                "cutoff": cutoff_date,
                "segment": "OOS18" if is_oos else "MAIN",
                "compared_days": sum(1 for d in tr_res["_dates"] if d < cutoff_date),
                "compared_signals": len(tr_sigs),
                "max_equity_abs_diff": round(max_eq_diff, 10),
                "signal_mismatches": sig_mismatches,
            })

        # 2) 美股 V0_BASE (现网 Q4_NEW34 池, 2000-2026) 物理截断校验
        all_us_full = load_all_clean_us_data(DATA_US_27Y)
        qqq_f = all_us_full["QQQUSDT"]
        spy_f = all_us_full["SPYUSDT"]
        vix_f = all_us_full["VIX"]
        reg_f, sh_f = build_clean_us_macro(qqq_f, vix_f)
        spy63_f = build_clean_spy_r63(spy_f)
        q4_full_pool = [all_us_full[s] for s in Q4_NEW34_SYMS if s in all_us_full]
        ref_us = run_clean_us(q4_full_pool, qqq_f, reg_f, sh_f, spy63_f, CleanUsCfg("V0_BASE"), "2000-01-01", "2026-12-31", record_details=True)
        ref_us_eq = dict(zip(ref_us["_dates"], ref_us["_eq"]))

        for cutoff_date in ["2008-09-30", "2020-03-31", "2022-06-30", "2025-03-31"]:
            sub_u = tmp_dir / f"us_{cutoff_date}"
            sub_u.mkdir(parents=True, exist_ok=True)
            shutil.copy2(DATA_US_27Y / "meta_27y.json", sub_u / "meta_27y.json")
            cutoff_end_ms = int(datetime.strptime(cutoff_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) + 86400 * 1000
            for csv_p in DATA_US_27Y.glob("*.csv"):
                dst_p = sub_u / csv_p.name
                with open(csv_p, "r", encoding="utf-8-sig", newline="") as fin, open(dst_p, "w", encoding="utf-8", newline="") as fout:
                    rd = csv.DictReader(fin)
                    wr = csv.DictWriter(fout, fieldnames=rd.fieldnames)
                    wr.writeheader()
                    for row in rd:
                        ot = int(row["open_time"])
                        ds = datetime.fromtimestamp(ot / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
                        if ds <= cutoff_date:
                            wr.writerow(row)
            tr_all = load_all_clean_us_data(sub_u)
            qqq_t = tr_all["QQQUSDT"]
            spy_t = tr_all["SPYUSDT"]
            vix_t = tr_all["VIX"]
            reg_t, sh_t = build_clean_us_macro(qqq_t, vix_t)
            spy63_t = build_clean_spy_r63(spy_t)
            q4_tr_pool = [tr_all[s] for s in Q4_NEW34_SYMS if s in tr_all]
            tr_us = run_clean_us(q4_tr_pool, qqq_t, reg_t, sh_t, spy63_t, CleanUsCfg("V0_BASE"), "2000-01-01", cutoff_date, record_details=True)

            max_eq_diff = 0.0
            for d_str, eq_v in zip(tr_us["_dates"], tr_us["_eq"]):
                if d_str <= cutoff_date and d_str in ref_us_eq:
                    max_eq_diff = max(max_eq_diff, abs(eq_v - ref_us_eq[d_str]))
            ref_ent = [x for x in ref_us["_entry_trace"] if x[0] <= cutoff_date]
            tr_ent = [x for x in tr_us["_entry_trace"] if x[0] <= cutoff_date]
            ent_mismatch = 0 if ref_ent == tr_ent else abs(len(ref_ent) - len(tr_ent)) + sum(1 for a, b in zip(ref_ent, tr_ent) if a != b)

            out["us_q4_v0"].append({
                "cutoff": cutoff_date,
                "compared_days": len(tr_us["_dates"]),
                "compared_entries": len(tr_ent),
                "max_equity_abs_diff": round(max_eq_diff, 10),
                "entry_mismatches": ent_mismatch,
            })
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return out


def realistic_coupled_bootstrap(
    us_dates_h1: List[str],
    us_eq_h1: List[float],
    cr_dates_h1: List[str],
    cr_eq_h1: List[float],
    us_dates_raw: List[str],
    us_eq_raw: List[float],
    cr_dates_raw: List[str],
    cr_eq_raw: List[float],
    start_date: str,
    runs: int = 5000,
    block_days: int = 30,
    horizon_days: int = 1825,
    seed: int = 20261212,
    mode: str = "LAGGED_INERTIA_H1",  # DIRECT_H1 | INSTANT_H1 | LAGGED_INERTIA_H1
    target_cr_w: float = 0.35,
    drift_band: float = 0.08,
    max_transfer_pct: float = 0.15,
    transfer_fee: float = 0.0005,
) -> Dict[str, Any]:
    """5,000 次双腿耦合动态块抽样（同时统计美股子账号触及 35% 熔断概率、加密子账号触及 40% 熔断概率及联合组合回撤分布）。
    LAGGED_INERTIA_H1: 建模存量卫星仓位惯性（H1 仅缩减新开仓与 QQQ 上限 0.75/0.50，按 12 日指数衰减过渡至目标乘数，消除瞬时缩放乐观偏差）。
    """
    if mode == "DIRECT_H1":
        u_map = {d: us_eq_h1[i] for i, d in enumerate(us_dates_h1) if d >= start_date}
        c_map = {d: cr_eq_h1[i] for i, d in enumerate(cr_dates_h1) if d >= start_date}
    else:
        u_map = {d: us_eq_raw[i] for i, d in enumerate(us_dates_raw) if d >= start_date}
        c_map = {d: cr_eq_raw[i] for i, d in enumerate(cr_dates_raw) if d >= start_date}

    all_days = sorted(set(u_map.keys()) | set(c_map.keys()))
    first_both = next((d for d in all_days if d in u_map and d in c_map), None)
    if not first_both:
        return {}
    all_days = [d for d in all_days if d >= first_both]

    paired: List[Tuple[float, float]] = []
    pu = u_map[first_both]
    pc = c_map[first_both]
    for d in all_days[1:]:
        ru = 0.0
        rc = 0.0
        if d in u_map:
            cu = u_map[d]
            ru = (cu / pu - 1.0) if pu > 0 else 0.0
            pu = cu
        if d in c_map:
            cc = c_map[d]
            rc = (cc / pc - 1.0) if pc > 0 else 0.0
            pc = cc
        paired.append((ru, rc))

    rnd = random.Random(seed)
    n = len(paired)
    yrs = horizon_days / 365.25

    joint_dds: List[float] = []
    us_leg_dds: List[float] = []
    cr_leg_dds: List[float] = []
    cagrs: List[float] = []
    us_trip_35 = 0
    cr_trip_40 = 0
    either_trip = 0

    alpha_us = 1.0 - math.exp(-1.0 / 12.0)  # 美股平均持仓/换手惯性 ~12 日历日
    alpha_cr = 1.0 - math.exp(-1.0 / 4.0)   # 加密 4H 双引擎平均持仓惯性 ~4 日历日

    for _ in range(runs):
        seq: List[Tuple[float, float]] = []
        while len(seq) < horizon_days:
            k = rnd.randrange(0, max(1, n - block_days))
            seq.extend(paired[k : k + block_days])

        us_val = 1.0 - target_cr_w
        cr_val = target_cr_w
        us_nav = 1.0
        us_pk = 1.0
        cr_nav = 1.0
        cr_pk = 1.0
        tot_pk = 1.0
        max_j_dd = 0.0
        max_u_dd = 0.0
        max_c_dd = 0.0
        eff_u_mult = 1.0
        eff_c_mult = 1.0

        for ru_raw, rc_raw in seq[:horizon_days]:
            if mode == "DIRECT_H1":
                u_m, c_m = 1.0, 1.0
            else:
                dd_u = (us_pk - us_nav) / us_pk if us_pk > 0 else 0.0
                # 美股核卫：约一半风险来自卫星(0.65/0.35)、一半来自 QQQ(0.75/0.50) -> 综合目标敞口乘数 ~0.70 / 0.425
                if mode == "LAGGED_INERTIA_H1":
                    tgt_u = 0.425 if dd_u >= 0.22 else (0.70 if dd_u >= 0.15 else 1.0)
                    eff_u_mult = eff_u_mult + alpha_us * (tgt_u - eff_u_mult)
                    u_m = eff_u_mult
                else:
                    u_m = 0.35 if dd_u >= 0.22 else (0.65 if dd_u >= 0.15 else 1.0)

                dd_c = (cr_pk - cr_nav) / cr_pk if cr_pk > 0 else 0.0
                if mode == "LAGGED_INERTIA_H1":
                    tgt_c = 0.35 if dd_c >= 0.28 else (0.65 if dd_c >= 0.18 else 1.0)
                    eff_c_mult = eff_c_mult + alpha_cr * (tgt_c - eff_c_mult)
                    c_m = eff_c_mult
                else:
                    c_m = 0.35 if dd_c >= 0.28 else (0.65 if dd_c >= 0.18 else 1.0)

            ru = ru_raw * u_m
            rc = rc_raw * c_m
            us_val *= max(0.01, 1.0 + ru)
            cr_val *= max(0.01, 1.0 + rc)
            us_nav *= max(0.01, 1.0 + ru)
            cr_nav *= max(0.01, 1.0 + rc)
            if us_nav > us_pk:
                us_pk = us_nav
            if cr_nav > cr_pk:
                cr_pk = cr_nav
            u_dd_now = (us_pk - us_nav) / us_pk
            c_dd_now = (cr_pk - cr_nav) / cr_pk
            if u_dd_now > max_u_dd:
                max_u_dd = u_dd_now
            if c_dd_now > max_c_dd:
                max_c_dd = c_dd_now

            tot = us_val + cr_val
            if tot > 1e-9:
                cr_w = cr_val / tot
                if abs(cr_w - target_cr_w) >= drift_band:
                    diff_c = cr_val - tot * target_cr_w
                    amt = min(abs(diff_c), tot * max_transfer_pct)
                    fee = amt * transfer_fee
                    if diff_c > 0:
                        cr_val -= amt
                        us_val += (amt - fee)
                    else:
                        us_val -= amt
                        cr_val += (amt - fee)
                    tot = us_val + cr_val
            if tot > tot_pk:
                tot_pk = tot
            j_dd = (tot_pk - tot) / tot_pk if tot_pk > 0 else 0.0
            if j_dd > max_j_dd:
                max_j_dd = j_dd

        joint_dds.append(max_j_dd * 100.0)
        us_leg_dds.append(max_u_dd * 100.0)
        cr_leg_dds.append(max_c_dd * 100.0)
        cagrs.append((tot ** (1.0 / yrs) - 1.0) * 100.0)
        u_tr = max_u_dd >= 0.35
        c_tr = max_c_dd >= 0.40
        if u_tr:
            us_trip_35 += 1
        if c_tr:
            cr_trip_40 += 1
        if u_tr or c_tr:
            either_trip += 1

    joint_dds.sort()
    us_leg_dds.sort()
    cr_leg_dds.sort()
    cagrs.sort()

    def _q(arr: List[float], p: float) -> float:
        return round(arr[min(len(arr) - 1, int(p * len(arr)))], 2)

    return {
        "mode": mode,
        "runs": runs,
        "med_cagr_pct": _q(cagrs, 0.50),
        "p10_cagr_pct": _q(cagrs, 0.10),
        "p90_cagr_pct": _q(cagrs, 0.90),
        "joint_p50_dd_pct": _q(joint_dds, 0.50),
        "joint_p90_dd_pct": _q(joint_dds, 0.90),
        "joint_p95_dd_pct": _q(joint_dds, 0.95),
        "joint_p99_dd_pct": _q(joint_dds, 0.99),
        "joint_prob_dd_ge_20_pct": round(sum(1 for x in joint_dds if x >= 20.0) / runs * 100.0, 2),
        "joint_prob_dd_ge_25_pct": round(sum(1 for x in joint_dds if x >= 25.0) / runs * 100.0, 2),
        "joint_prob_dd_ge_30_pct": round(sum(1 for x in joint_dds if x >= 30.0) / runs * 100.0, 2),
        "joint_prob_dd_ge_35_pct": round(sum(1 for x in joint_dds if x >= 35.0) / runs * 100.0, 2),
        "us_leg_p95_dd_pct": _q(us_leg_dds, 0.95),
        "us_leg_p99_dd_pct": _q(us_leg_dds, 0.99),
        "us_leg_trip_35_prob_pct": round(us_trip_35 / runs * 100.0, 2),
        "cr_leg_p95_dd_pct": _q(cr_leg_dds, 0.95),
        "cr_leg_p99_dd_pct": _q(cr_leg_dds, 0.99),
        "cr_leg_trip_40_prob_pct": round(cr_trip_40 / runs * 100.0, 2),
        "either_leg_breaker_prob_pct": round(either_trip / runs * 100.0, 2),
    }


def simulate_dual_black_swan_shock_matrix() -> List[Dict[str, Any]]:
    """股币双杀瞬时黑天鹅休克矩阵：
    评估在满仓敞口（美股 100% 名义满仓含卫星+QQQ；加密 3 槽满仓 2.08x 历史峰值杠杆 vs 1.20x 常态满槽杠杆）
    遭遇隔夜/周末美股跳空穿止损 + 加密瞬时闪崩穿原生止损时的单日极端净值冲击。
    """
    rows = []
    # 美股单仓平均初始止损距 ~6.5%（1.5%风险 -> ~23%名义仓位；4槽满仓或卫星+QQQ合计100%敞口且零杠杆）
    # 加密 3 槽满仓：单笔风险 1.43%，平均止损距 ~3.6% -> 单槽名义 ~40%，3槽常态 ~1.20x，历史峰值杠杆 2.08x
    scenarios = [
        ("常态压力（类似 2022 鹰派加息单日共振暴跌）", -0.06, -0.10, 0.0040, 1.20),
        ("中度股币双杀（类似 2024-08 日元套息平仓闪崩）", -0.10, -0.18, 0.0080, 1.50),
        ("重度流动性危机（类似 2020-03-12 熔断+加密腰斩）", -0.15, -0.30, 0.0200, 1.80),
        ("极端末日假设（周末地缘核爆：美股周一跳空-25% + 加密峰值杠杆闪崩-40%）", -0.25, -0.40, 0.0350, 2.08),
    ]
    for name, us_gap, cr_crash, cr_sl_slip, cr_lev in scenarios:
        # 美股现货：零杠杆(1.0x)，周末/隔夜跳空直接越过客户端 15s 止损（无服务端挂单也无法在休市成交），全额吃跳空跌幅
        us_leg_loss_pct = abs(us_gap) * 100.0
        # 加密永续：有币安撮合引擎原生 STOP_MARKET 保护（平均止损距 3.6% -> 3槽合计约 3*1.43% = 4.29% 理论止损），
        # 加上极端插针滑点 cr_sl_slip * cr_lev + 双边手续费 0.10% * cr_lev
        cr_base_sl_loss = min(abs(cr_crash) * cr_lev, 3 * 0.0143 + cr_lev * (cr_sl_slip + 0.0010))
        cr_leg_loss_pct = cr_base_sl_loss * 100.0
        # 若极端交易所宕机导致原生 STOP_MARKET 完全未触发的裸吃上限（仅作极限下界披露）
        cr_unprotected_loss_pct = min(100.0, abs(cr_crash) * cr_lev * 100.0)

        joint_normal_sl_loss_pct = 0.65 * us_leg_loss_pct + 0.35 * cr_leg_loss_pct
        joint_worst_unprot_pct = 0.65 * us_leg_loss_pct + 0.35 * cr_unprotected_loss_pct
        rows.append({
            "scenario": name,
            "us_overnight_gap_pct": round(us_gap * 100.0, 1),
            "cr_flash_crash_pct": round(cr_crash * 100.0, 1),
            "assumed_cr_gross_lev": cr_lev,
            "assumed_cr_sl_slippage_bps": round(cr_sl_slip * 10000),
            "us_subaccount_day_shock_pct": round(-us_leg_loss_pct, 2),
            "cr_subaccount_with_native_sl_shock_pct": round(-cr_leg_loss_pct, 2),
            "joint_65_35_shock_with_native_sl_pct": round(-joint_normal_sl_loss_pct, 2),
            "joint_65_35_extreme_sl_failure_pct": round(-joint_worst_unprot_pct, 2),
            "triggers_us_35_breaker": us_leg_loss_pct >= 35.0,
            "triggers_cr_40_breaker": cr_leg_loss_pct >= 40.0,
        })
    return rows


def main() -> None:
    t0 = time.time()
    assert_cleanroom_isolation()

    # ── 0. 加载原始 CSV 数据 ────────────────────────────────────────────────────
    all_us = load_all_clean_us_data(DATA_US_27Y)
    qqq = all_us["QQQUSDT"]
    spy = all_us["SPYUSDT"]
    vix = all_us["VIX"]
    regimes, sh_map = build_clean_us_macro(qqq, vix)
    spy63 = build_clean_spy_r63(spy)

    pool_old34 = [s for s in all_us.values() if "main34" in s.tags]
    pool_q4_new34 = [all_us[sym] for sym in Q4_NEW34_SYMS if sym in all_us]
    pool_true_hyb50 = [s for s in all_us.values() if ("main34" in s.tags or "legacy2000" in s.tags)]
    pool_true_crash51 = [s for s in all_us.values() if ("main34" in s.tags or "crashed19" in s.tags)]
    pool_q4_crash51 = list({s.symbol: s for s in (pool_q4_new34 + [x for x in all_us.values() if "crashed19" in x.tags])}.values())
    pool_indep34 = [s for s in all_us.values() if "indep34" in s.tags]
    pool_broad99 = [s for s in all_us.values() if s.symbol != "VIX"]

    bars_main = {s: load_crypto_4h_csv(DATA_CRYPTO_4H / f"crypto_{s}_4h.csv") for s in CORE6}
    bars_oos = {s: load_crypto_4h_csv(DATA_CRYPTO_AUDIT / f"oos18_{s}_4h.csv") for s in OOS6}
    fund_main = {s: load_funding_csv(DATA_CRYPTO_AUDIT / f"funding_{s}.csv") for s in CORE6}
    fund_oos = {s: load_funding_csv(DATA_CRYPTO_AUDIT / f"funding_{s}.csv") for s in OOS6}

    btc1d_m = agg_utc_1d(bars_main["BTCUSDT"])
    coins_main = {40: {s: CleanCoinData(s, b, btc1d_m, 40) for s, b in bars_main.items()}}
    atrp_main = build_clean_btc_atrp_map(bars_main["BTCUSDT"])

    btc1d_o = agg_utc_1d(bars_oos["BTCUSDT"])
    coins_oos = {40: {s: CleanCoinData(s, b, btc1d_o, 40) for s, b in bars_oos.items()}}
    atrp_oos = build_clean_btc_atrp_map(bars_oos["BTCUSDT"])

    ms_2018 = int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    # ── 1. 对照现网官方基准 results_deployed_ef3b079_master.json 独立复现与纠偏 ──
    ef_json = json.loads((ROOT_DIR / "backtest" / "results_deployed_ef3b079_master.json").read_text(encoding="utf-8-sig"))

    us_old34_10y = run_clean_us(pool_old34, qqq, regimes, sh_map, spy63, CleanUsCfg("US_OLD34_10Y"), "2017-01-01", "2026-12-31", record_details=True)
    us_old34_noh1_10y = run_clean_us(pool_old34, qqq, regimes, sh_map, spy63, CleanUsCfg("US_OLD34_NOH1_10Y", dd_throttle=False), "2017-01-01", "2026-12-31")
    us_q4_10y = run_clean_us(pool_q4_new34, qqq, regimes, sh_map, spy63, CleanUsCfg("US_Q4_NEW34_10Y"), "2017-01-01", "2026-12-31", record_details=True)
    us_q4_noh1_10y = run_clean_us(pool_q4_new34, qqq, regimes, sh_map, spy63, CleanUsCfg("US_Q4_NEW34_NOH1_10Y", dd_throttle=False), "2017-01-01", "2026-12-31")
    us_q4_21_26 = run_clean_us(pool_q4_new34, qqq, regimes, sh_map, spy63, CleanUsCfg("US_Q4_NEW34_21_26"), "2021-01-01", "2026-12-31", record_details=True)

    us_true_crash51_10y = run_clean_us(pool_true_crash51, qqq, regimes, sh_map, spy63, CleanUsCfg("US_TRUE_CRASH51_10Y"), "2017-01-01", "2026-12-31", record_details=True)
    us_q4_crash51_10y = run_clean_us(pool_q4_crash51, qqq, regimes, sh_map, spy63, CleanUsCfg("US_Q4_CRASH51_10Y"), "2017-01-01", "2026-12-31", record_details=True)
    us_true_hyb50_27y = run_clean_us(pool_true_hyb50, qqq, regimes, sh_map, spy63, CleanUsCfg("US_TRUE_HYB50_27Y"), "2000-01-01", "2026-12-31", record_details=True)
    us_true_hyb50_oos = run_clean_us(pool_true_hyb50, qqq, regimes, sh_map, spy63, CleanUsCfg("US_TRUE_HYB50_00_16"), "2000-01-01", "2016-12-31", record_details=True)
    us_old34_bug_27y = run_clean_us(pool_old34, qqq, regimes, sh_map, spy63, CleanUsCfg("US_BUGGY_OLD34_27Y"), "2000-01-01", "2026-12-31")
    us_indep34_10y = run_clean_us(pool_indep34, qqq, regimes, sh_map, spy63, CleanUsCfg("US_INDEP34_10Y"), "2017-01-01", "2026-12-31", record_details=True)
    us_indep34_27y = run_clean_us(pool_indep34, qqq, regimes, sh_map, spy63, CleanUsCfg("US_INDEP34_27Y"), "2000-01-01", "2026-12-31")

    # PIT 95股宽池去幸存者偏差基准（年选 Top30 成交额 vs 年选 Top30 成交额+ATR>=2%）
    us_pit_27y = run_clean_us(pool_broad99, qqq, regimes, sh_map, spy63, CleanUsCfg("US_PIT_TOP30_27Y", pit_mode="PIT_TOP30_DV_ANNUAL"), "2000-01-01", "2026-12-31", record_details=True)
    us_pit_noh1_27y = run_clean_us(pool_broad99, qqq, regimes, sh_map, spy63, CleanUsCfg("US_PIT_TOP30_NOH1_27Y", dd_throttle=False, pit_mode="PIT_TOP30_DV_ANNUAL"), "2000-01-01", "2026-12-31")
    us_pit_noh1_raw_18_26 = run_clean_us(pool_broad99, qqq, regimes, sh_map, spy63, CleanUsCfg("US_PIT_TOP30_NOH1_RAW_18_26", dd_throttle=False, breaker_dd=0.0, pit_mode="PIT_TOP30_DV_ANNUAL"), "2018-01-01", "2026-12-31")
    us_pit_00_16 = run_clean_us(pool_broad99, qqq, regimes, sh_map, spy63, CleanUsCfg("US_PIT_TOP30_00_16", pit_mode="PIT_TOP30_DV_ANNUAL"), "2000-01-01", "2016-12-31")
    us_pit_10y = run_clean_us(pool_broad99, qqq, regimes, sh_map, spy63, CleanUsCfg("US_PIT_TOP30_10Y", pit_mode="PIT_TOP30_DV_ANNUAL"), "2017-01-01", "2026-12-31", record_details=True)
    us_pit_vol_27y = run_clean_us(pool_broad99, qqq, regimes, sh_map, spy63, CleanUsCfg("US_PIT_TOP30_VOL_27Y", pit_mode="PIT_TOP30_DV_VOL"), "2000-01-01", "2026-12-31")
    us_pit_vol_10y = run_clean_us(pool_broad99, qqq, regimes, sh_map, spy63, CleanUsCfg("US_PIT_TOP30_VOL_10Y", pit_mode="PIT_TOP30_DV_VOL"), "2017-01-01", "2026-12-31")

    qqq_10y = run_qqq_bh_clean(qqq, "2017-01-01", "2026-12-31")
    qqq_27y = run_qqq_bh_clean(qqq, "2000-01-01", "2026-12-31")
    qqq_00_16 = run_qqq_bh_clean(qqq, "2000-01-01", "2016-12-31")

    # ── 2. 美股小资金 $0.17 最低单边底费损耗与滑点矩阵 + Leave-Top-Out ──────────
    min_fee_scale_audit = []
    for us_init_usd in [1000, 2000, 3000, 5000, 13000, 32500, 65000]:
        # 引擎内部初始资金固定 10,000 -> 等比例缩放单边最低佣金 = 0.17 * (10000 / us_init_usd)
        scaled_min_fee = 0.17 * (10000.0 / us_init_usd)
        r_mf = run_clean_us(pool_q4_new34, qqq, regimes, sh_map, spy63, CleanUsCfg(f"MINFEE_{us_init_usd}", min_leg_fee_usd=scaled_min_fee), "2017-01-01", "2026-12-31")
        min_fee_scale_audit.append({
            "us_subaccount_init_usd": us_init_usd,
            "implied_total_portfolio_65_35_usd": round(us_init_usd / 0.65),
            "cagr_pct": r_mf["cagr_pct"],
            "cagr_drag_vs_no_minfee_pct": round(r_mf["cagr_pct"] - us_q4_10y["cagr_pct"], 2),
            "ret_pct": r_mf["ret_pct"],
            "maxdd_pct": r_mf["maxdd_pct"],
            "calmar": r_mf["calmar"],
        })

    us_slippage_matrix = []
    for fee_m, slip_bp in [(1.0, 0), (1.0, 10), (1.0, 20), (2.0, 20), (2.0, 35)]:
        r_sl = run_clean_us(
            pool_q4_new34, qqq, regimes, sh_map, spy63,
            CleanUsCfg(f"Q4_FEE{fee_m}X_SLIP{slip_bp}", fee_side=0.0005 * fee_m, slip_side=slip_bp * 1e-4),
            "2017-01-01", "2026-12-31",
        )
        us_slippage_matrix.append({
            "fee_mult": fee_m,
            "per_side_slip_bps": slip_bp,
            "cagr_pct": r_sl["cagr_pct"],
            "maxdd_pct": r_sl["maxdd_pct"],
            "calmar": r_sl["calmar"],
            "sharpe": r_sl["sharpe"],
        })

    q4_sorted_pnl = sorted(us_q4_10y["pnl_by_sym"].items(), key=lambda x: -x[1])
    top1_q4 = {q4_sorted_pnl[0][0]} if q4_sorted_pnl else set()
    top2_q4 = {s for s, _ in q4_sorted_pnl[:2]}
    top5_q4 = {s for s, _ in q4_sorted_pnl[:5]}
    us_q4_ex_top1 = run_clean_us(pool_q4_new34, qqq, regimes, sh_map, spy63, CleanUsCfg("Q4_EX_TOP1", exclude_symbols=top1_q4), "2017-01-01", "2026-12-31")
    us_q4_ex_top2 = run_clean_us(pool_q4_new34, qqq, regimes, sh_map, spy63, CleanUsCfg("Q4_EX_TOP2", exclude_symbols=top2_q4), "2017-01-01", "2026-12-31")
    us_q4_ex_top5 = run_clean_us(pool_q4_new34, qqq, regimes, sh_map, spy63, CleanUsCfg("Q4_EX_TOP5", exclude_symbols=top5_q4), "2017-01-01", "2026-12-31")

    # ── 3. 加密原版 V0_BASE (1.43% + H1a) 全周期、合成资金费、滑点矩阵与拆解 ────
    cr_main = run_clean_crypto(coins_main, atrp_main, fund_main, ms_2021, ms_2027, CleanCryptoCfg("CR_V0_MAIN"), record_details=True)
    cr_main_noh1 = run_clean_crypto(coins_main, atrp_main, fund_main, ms_2021, ms_2027, CleanCryptoCfg("CR_NOH1_MAIN", dd_throttle=False))
    cr_main_115 = run_clean_crypto(coins_main, atrp_main, fund_main, ms_2021, ms_2027, CleanCryptoCfg("CR_115_H1B_MAIN", risk_pct=0.0115))
    btc_bh_main = run_btc_bh_clean(bars_main["BTCUSDT"], ms_2021, ms_2027)

    cr_oos_raw = run_clean_crypto(coins_oos, atrp_oos, fund_oos, ms_2018, ms_2021, CleanCryptoCfg("CR_V0_OOS18_RAW0"), record_details=True)
    cr_oos_noh1 = run_clean_crypto(coins_oos, atrp_oos, fund_oos, ms_2018, ms_2021, CleanCryptoCfg("CR_NOH1_OOS18_SYN1BP", dd_throttle=False, synthetic_8h_fund_rate=0.0001))
    cr_oos_syn1bp = run_clean_crypto(coins_oos, atrp_oos, fund_oos, ms_2018, ms_2021, CleanCryptoCfg("CR_V0_OOS18_SYN1BP", synthetic_8h_fund_rate=0.0001), record_details=True)
    cr_oos_syn2bp = run_clean_crypto(coins_oos, atrp_oos, fund_oos, ms_2018, ms_2021, CleanCryptoCfg("CR_V0_OOS18_SYN2BP", synthetic_8h_fund_rate=0.0002))
    cr_oos_syn2bp_adv = run_clean_crypto(coins_oos, atrp_oos, fund_oos, ms_2018, ms_2021, CleanCryptoCfg("CR_V0_OOS18_SYN2BP_BOTH_PAY", synthetic_8h_fund_rate=0.0002, synthetic_fund_short_receives=False))
    btc_bh_oos = run_btc_bh_clean(bars_oos["BTCUSDT"], ms_2018, ms_2021)

    cr_slippage_matrix = []
    for fee_m, sl_bp in [(1.0, 10), (1.0, 20), (1.0, 30), (1.0, 40), (1.0, 60), (2.0, 20), (2.0, 40)]:
        r_cs = run_clean_crypto(
            coins_main, atrp_main, fund_main, ms_2021, ms_2027,
            CleanCryptoCfg(f"CR_FEE{fee_m}X_SL{sl_bp}", fee_side=0.0005 * fee_m, sl_slip=sl_bp * 1e-4),
        )
        cr_slippage_matrix.append({
            "fee_mult": fee_m,
            "sl_slip_bps": sl_bp,
            "cagr_pct": r_cs["cagr_pct"],
            "maxdd_pct": r_cs["maxdd_pct"],
            "calmar": r_cs["calmar"],
            "sharpe": r_cs["sharpe"],
            "profit_factor": r_cs["profit_factor"],
        })

    # 加密单币归因、引擎与多空归因、Leave-One-Coin-Out
    cr_leave_one_out = {}
    for sym in CORE6:
        if sym == "BTCUSDT":
            continue
        r_lo = run_clean_crypto(coins_main, atrp_main, fund_main, ms_2021, ms_2027, CleanCryptoCfg(f"CR_EX_{sym}", exclude_symbols={sym}))
        cr_leave_one_out[f"EX_{sym}"] = {k: r_lo[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades")}

    cr_eng_dir_attr = {"by_engine": {}, "by_direction": {}, "by_coin": {}}
    for eng_k in ("V6", "DC"):
        sub_t = [t for t in cr_main["_trade_log"] if t["eng"] == eng_k]
        w_t = [t for t in sub_t if t["net_pnl"] > 0]
        l_t = [t for t in sub_t if t["net_pnl"] <= 0]
        cr_eng_dir_attr["by_engine"][eng_k] = {
            "trades": len(sub_t),
            "win_rate_pct": round(len(w_t) / max(1, len(sub_t)) * 100.0, 1),
            "net_pnl_usd": round(sum(t["net_pnl"] for t in sub_t), 2),
            "profit_factor": round(sum(t["net_pnl"] for t in w_t) / max(1e-9, abs(sum(t["net_pnl"] for t in l_t))), 2),
        }
    for dir_v, dir_lbl in ((1, "LONG"), (-1, "SHORT")):
        sub_t = [t for t in cr_main["_trade_log"] if t["dir"] == dir_v]
        w_t = [t for t in sub_t if t["net_pnl"] > 0]
        l_t = [t for t in sub_t if t["net_pnl"] <= 0]
        cr_eng_dir_attr["by_direction"][dir_lbl] = {
            "trades": len(sub_t),
            "win_rate_pct": round(len(w_t) / max(1, len(sub_t)) * 100.0, 1),
            "net_pnl_usd": round(sum(t["net_pnl"] for t in sub_t), 2),
            "profit_factor": round(sum(t["net_pnl"] for t in w_t) / max(1e-9, abs(sum(t["net_pnl"] for t in l_t))), 2),
        }
    tot_cr_pnl = sum(cr_main["pnl_by_sym"].values())
    for sym in CORE6:
        p_u = cr_main["pnl_by_sym"].get(sym, 0.0)
        cr_eng_dir_attr["by_coin"][sym] = {
            "trades": cr_main["trades_by_sym"].get(sym, 0),
            "net_pnl_usd": round(p_u, 2),
            "pnl_share_pct": round(p_u / max(1e-9, tot_cr_pnl) * 100.0, 1),
        }

    # ── 4. 跨赛道 65/35 + H5b 联合组合多底层池 × 多生息环境真实全景表 ──────────
    sp_d_raw, sp_eq_raw, sp_fr_raw = clean_splice_crypto(cr_oos_raw, cr_main)
    sp_d_syn1, sp_eq_syn1, sp_fr_syn1 = clean_splice_crypto(cr_oos_syn1bp, cr_main)
    sp_d_noh1, sp_eq_noh1, sp_fr_noh1 = clean_splice_crypto(cr_oos_noh1, cr_main_noh1)

    joint_matrix = {
        # (A) 5.3Y 严格实盘重叠段 (2021-01 .. 2026-04/12)
        "5Y_Q4_NEW34_NO_YIELD": run_clean_joint(
            us_q4_10y["_dates"], us_q4_10y["_eq"], us_q4_10y["_idle_frac"],
            cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"],
            "2021-01-01", rebalance_mode="H5B", add_yield=False,
        ),
        "5Y_Q4_NEW34_YIELD_CONSERVATIVE_20_25": run_clean_joint(
            us_q4_10y["_dates"], us_q4_10y["_eq"], us_q4_10y["_idle_frac"],
            cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"],
            "2021-01-01", rebalance_mode="H5B", add_yield=True, fix_lagged_idle_yield=True,
            us_earn_apr=0.020, cr_earn_apr=0.025,
        ),
        "5Y_Q4_NEW34_YIELD_HIGH_40_45": run_clean_joint(
            us_q4_10y["_dates"], us_q4_10y["_eq"], us_q4_10y["_idle_frac"],
            cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"],
            "2021-01-01", rebalance_mode="H5B", add_yield=True, fix_lagged_idle_yield=True,
            us_earn_apr=0.040, cr_earn_apr=0.045,
        ),
        "5Y_Q4_NEW34_NO_REBAL_BH": run_clean_joint(
            us_q4_10y["_dates"], us_q4_10y["_eq"], us_q4_10y["_idle_frac"],
            cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"],
            "2021-01-01", rebalance_mode="NONE", add_yield=False,
        ),
        "5Y_OLD34_EF3B079_EXACT": run_clean_joint(
            us_old34_10y["_dates"], us_old34_10y["_eq"], us_old34_10y["_idle_frac"],
            cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"],
            "2021-01-01", rebalance_mode="H5B", add_yield=False,
        ),
        "5Y_TRUE_CRASH51_NO_YIELD": run_clean_joint(
            us_true_crash51_10y["_dates"], us_true_crash51_10y["_eq"], us_true_crash51_10y["_idle_frac"],
            cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"],
            "2021-01-01", rebalance_mode="H5B", add_yield=False,
        ),
        "5Y_PIT_TOP30_NO_YIELD": run_clean_joint(
            us_pit_10y["_dates"], us_pit_10y["_eq"], us_pit_10y["_idle_frac"],
            cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"],
            "2021-01-01", rebalance_mode="H5B", add_yield=False,
        ),
        "5Y_PIT_TOP30_YIELD_CONSERVATIVE_20_25": run_clean_joint(
            us_pit_10y["_dates"], us_pit_10y["_eq"], us_pit_10y["_idle_frac"],
            cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"],
            "2021-01-01", rebalance_mode="H5B", add_yield=True, fix_lagged_idle_yield=True,
            us_earn_apr=0.020, cr_earn_apr=0.025,
        ),
        "5Y_INDEP34_NO_YIELD": run_clean_joint(
            us_indep34_10y["_dates"], us_indep34_10y["_eq"], us_indep34_10y["_idle_frac"],
            cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"],
            "2021-01-01", rebalance_mode="H5B", add_yield=False,
        ),
        # (B) 8.9Y 跨牛熊拼接全周期 (2018-01 .. 2026-12，OOS18 计入 1bp/8H 合成资金费)
        "8Y_Q4_NEW34_SYN1BP_NO_YIELD": run_clean_joint(
            us_q4_10y["_dates"], us_q4_10y["_eq"], us_q4_10y["_idle_frac"],
            sp_d_syn1, sp_eq_syn1, sp_fr_syn1,
            "2018-01-01", rebalance_mode="H5B", add_yield=False,
        ),
        "8Y_PIT_TOP30_SYN1BP_NO_YIELD": run_clean_joint(
            us_pit_27y["_dates"], us_pit_27y["_eq"], us_pit_27y["_idle_frac"],
            sp_d_syn1, sp_eq_syn1, sp_fr_syn1,
            "2018-01-01", rebalance_mode="H5B", add_yield=False,
        ),
        "8Y_PIT_TOP30_SYN1BP_YIELD_20_25": run_clean_joint(
            us_pit_27y["_dates"], us_pit_27y["_eq"], us_pit_27y["_idle_frac"],
            sp_d_syn1, sp_eq_syn1, sp_fr_syn1,
            "2018-01-01", rebalance_mode="H5B", add_yield=True, fix_lagged_idle_yield=True,
            us_earn_apr=0.020, cr_earn_apr=0.025,
        ),
        "8Y_OLD34_EF3B079_EXACT_RAW0": run_clean_joint(
            us_old34_10y["_dates"], us_old34_10y["_eq"], us_old34_10y["_idle_frac"],
            sp_d_raw, sp_eq_raw, sp_fr_raw,
            "2018-01-01", rebalance_mode="H5B", add_yield=False,
        ),
    }

    # 校验与 ef3b079 JSON 的精确复现误差
    ef_parity = {
        "US_DEPLOYED_10Y_OLD34": {
            "ef3b079": {k: ef_json["us"]["US_DEPLOYED_10Y"][k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "trades")},
            "cleanroom": {k: us_old34_10y[k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "trades")},
            "max_abs_diff": round(max(abs(ef_json["us"]["US_DEPLOYED_10Y"][k] - us_old34_10y[k]) for k in ("ret_pct", "cagr_pct", "maxdd_pct")), 4),
        },
        "CR_DEPLOYED_MAIN": {
            "ef3b079": {k: ef_json["crypto"]["CR_DEPLOYED_MAIN"][k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "trades", "net_funding_usd")},
            "cleanroom": {k: cr_main[k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "trades", "net_funding_usd")},
            "max_abs_diff": round(max(abs(ef_json["crypto"]["CR_DEPLOYED_MAIN"][k] - cr_main[k]) for k in ("ret_pct", "cagr_pct", "maxdd_pct", "net_funding_usd")), 4),
        },
        "JOINT_5Y_H5B_OLD34": {
            "ef3b079": {k: ef_json["joint_5y"]["P_65_35_H5B_DEPLOYED"][k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "rebal_count")},
            "cleanroom": {k: joint_matrix["5Y_OLD34_EF3B079_EXACT"][k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "rebal_count")},
            "max_abs_diff": round(max(abs(ef_json["joint_5y"]["P_65_35_H5B_DEPLOYED"][k] - joint_matrix["5Y_OLD34_EF3B079_EXACT"][k]) for k in ("ret_pct", "cagr_pct", "maxdd_pct")), 4),
        },
        "EF3B079_EXPOSED_DISTORTIONS": {
            "us_crashmix_10y_reported_as_old34": {
                "ef3b079_buggy_crashmix": {k: ef_json["us"]["US_CRASHMIX_10Y"][k] for k in ("cagr_pct", "maxdd_pct", "calmar", "trades")},
                "cleanroom_true_crash51": {k: us_true_crash51_10y[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "trades")},
                "cleanroom_q4_crash51": {k: us_q4_crash51_10y[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "trades")},
            },
            "us_hyb27_reported_as_old34": {
                "ef3b079_buggy_hyb27": {k: ef_json["us"]["US_DEPLOYED_27Y"][k] for k in ("cagr_pct", "maxdd_pct", "calmar", "trades")},
                "cleanroom_true_hyb50_27y": {k: us_true_hyb50_27y[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "trades")},
                "ef3b079_buggy_oos_00_16": {k: ef_json["us"]["US_DEPLOYED_OOS_00_16"][k] for k in ("cagr_pct", "maxdd_pct", "calmar", "trades")},
                "cleanroom_true_hyb50_00_16": {k: us_true_hyb50_oos[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "trades")},
            },
        },
    }

    # ── 5. 5,000 次耦合动态块抽样（对比瞬时 H1 vs 仓位惯性 H1 vs 去幸存者 PIT 池）──
    coupled_boot = {
        "Q4_5Y_LAGGED_INERTIA_H1": realistic_coupled_bootstrap(
            us_q4_10y["_dates"], us_q4_10y["_eq"], cr_main["_dates"], cr_main["_eq"],
            us_q4_noh1_10y["_dates"], us_q4_noh1_10y["_eq"], cr_main_noh1["_dates"], cr_main_noh1["_eq"],
            "2021-01-01", runs=5000, mode="LAGGED_INERTIA_H1",
        ),
        "Q4_5Y_DIRECT_H1_CURVE": realistic_coupled_bootstrap(
            us_q4_10y["_dates"], us_q4_10y["_eq"], cr_main["_dates"], cr_main["_eq"],
            us_q4_noh1_10y["_dates"], us_q4_noh1_10y["_eq"], cr_main_noh1["_dates"], cr_main_noh1["_eq"],
            "2021-01-01", runs=5000, mode="DIRECT_H1",
        ),
        "Q4_5Y_INSTANT_H1_OPTIMISTIC": realistic_coupled_bootstrap(
            us_q4_10y["_dates"], us_q4_10y["_eq"], cr_main["_dates"], cr_main["_eq"],
            us_q4_noh1_10y["_dates"], us_q4_noh1_10y["_eq"], cr_main_noh1["_dates"], cr_main_noh1["_eq"],
            "2021-01-01", runs=5000, mode="INSTANT_H1",
        ),
        "PIT_8Y_LAGGED_INERTIA_H1": realistic_coupled_bootstrap(
            us_pit_27y["_dates"], us_pit_27y["_eq"], sp_d_syn1, sp_eq_syn1,
            us_pit_noh1_raw_18_26["_dates"], us_pit_noh1_raw_18_26["_eq"], sp_d_noh1, sp_eq_noh1,
            "2018-01-01", runs=5000, mode="LAGGED_INERTIA_H1",
        ),
        "PIT_8Y_DIRECT_H1_CURVE": realistic_coupled_bootstrap(
            us_pit_27y["_dates"], us_pit_27y["_eq"], sp_d_syn1, sp_eq_syn1,
            us_pit_noh1_raw_18_26["_dates"], us_pit_noh1_raw_18_26["_eq"], sp_d_noh1, sp_eq_noh1,
            "2018-01-01", runs=5000, mode="DIRECT_H1",
        ),
    }

    # ── 6. 物理删未来检验（现网原版 V0_BASE）────────────────────────────────────
    phys_trunc = physical_truncation_audit_v0(pool_q4_new34, ms_2018, ms_2021)

    # ── 7. 尾部单笔亏损分布与双线黑天鹅休克矩阵 ────────────────────────────────
    tail_risk = {
        "US_Q4_NEW34_10Y": calc_trade_tail_stats(us_q4_10y["_trade_log"]),
        "US_TRUE_CRASH51_10Y": calc_trade_tail_stats(us_true_crash51_10y["_trade_log"]),
        "US_TRUE_HYB50_27Y": calc_trade_tail_stats(us_true_hyb50_27y["_trade_log"]),
        "US_PIT_TOP30_27Y": calc_trade_tail_stats(us_pit_27y["_trade_log"]),
        "CR_V0_MAIN_5Y": calc_trade_tail_stats(cr_main["_trade_log"]),
        "CR_V0_OOS18_SYN1BP": calc_trade_tail_stats(cr_oos_syn1bp["_trade_log"]),
    }
    black_swan_matrix = simulate_dual_black_swan_shock_matrix()

    assert_cleanroom_isolation()

    results = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "elapsed_sec": round(time.time() - t0, 2),
        "cleanroom_isolated": True,
        "ef3b079_parity_and_distortions": ef_parity,
        "physical_csv_truncation_v0": phys_trunc,
        "us_original_v0": {
            "Q4_NEW34_10Y": strip_priv(us_q4_10y),
            "Q4_NEW34_NOH1_10Y": strip_priv(us_q4_noh1_10y),
            "Q4_NEW34_21_26": strip_priv(us_q4_21_26),
            "OLD34_10Y": strip_priv(us_old34_10y),
            "OLD34_NOH1_10Y": strip_priv(us_old34_noh1_10y),
            "TRUE_CRASH51_10Y": strip_priv(us_true_crash51_10y),
            "Q4_CRASH51_10Y": strip_priv(us_q4_crash51_10y),
            "TRUE_HYB50_27Y": strip_priv(us_true_hyb50_27y),
            "TRUE_HYB50_00_16_OOS": strip_priv(us_true_hyb50_oos),
            "BUGGY_OLD34_27Y": strip_priv(us_old34_bug_27y),
            "INDEP34_10Y": strip_priv(us_indep34_10y),
            "INDEP34_27Y": strip_priv(us_indep34_27y),
            "PIT_TOP30_27Y": strip_priv(us_pit_27y),
            "PIT_TOP30_NOH1_27Y": strip_priv(us_pit_noh1_27y),
            "PIT_TOP30_00_16_OOS": strip_priv(us_pit_00_16),
            "PIT_TOP30_10Y": strip_priv(us_pit_10y),
            "PIT_TOP30_VOL_27Y": strip_priv(us_pit_vol_27y),
            "PIT_TOP30_VOL_10Y": strip_priv(us_pit_vol_10y),
            "QQQ_BH_10Y": strip_priv(qqq_10y),
            "QQQ_BH_27Y": strip_priv(qqq_27y),
            "QQQ_BH_00_16": strip_priv(qqq_00_16),
            "Q4_LEAVE_TOP_OUT_10Y": {
                "top5_contributors_usd": q4_sorted_pnl[:5],
                "EX_TOP1": {k: us_q4_ex_top1[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades")},
                "EX_TOP2": {k: us_q4_ex_top2[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades")},
                "EX_TOP5": {k: us_q4_ex_top5[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades")},
            },
            "small_capital_017_min_fee_audit": min_fee_scale_audit,
            "slippage_fee_matrix_q4_10y": us_slippage_matrix,
        },
        "crypto_original_v0": {
            "MAIN_5Y_143_H1A": strip_priv(cr_main),
            "MAIN_5Y_143_NOH1": strip_priv(cr_main_noh1),
            "MAIN_5Y_115_H1B": strip_priv(cr_main_115),
            "BTC_BH_MAIN": strip_priv(btc_bh_main),
            "OOS18_RAW0_FUNDING": strip_priv(cr_oos_raw),
            "OOS18_SYN1BP_FUNDING": strip_priv(cr_oos_syn1bp),
            "OOS18_SYN2BP_FUNDING": strip_priv(cr_oos_syn2bp),
            "OOS18_SYN2BP_BOTH_SIDES_PAY": strip_priv(cr_oos_syn2bp_adv),
            "BTC_BH_OOS18": strip_priv(btc_bh_oos),
            "slippage_fee_matrix_main": cr_slippage_matrix,
            "attribution_main": cr_eng_dir_attr,
            "leave_one_coin_out_main": cr_leave_one_out,
        },
        "joint_original_65_35_h5b": {k: strip_priv(v) for k, v in joint_matrix.items()},
        "coupled_bootstrap_5000": coupled_boot,
        "single_trade_tail_risk": tail_risk,
        "dual_black_swan_shock_matrix": black_swan_matrix,
    }

    out_path = THIS_DIR / "original_baseline_audit_results.json"
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "status": "OK",
        "elapsed_sec": results["elapsed_sec"],
        "output": str(out_path),
        "us_q4_10y_cagr_dd": [us_q4_10y["cagr_pct"], us_q4_10y["maxdd_pct"], us_q4_10y["calmar"]],
        "us_pit_27y_cagr_dd": [us_pit_27y["cagr_pct"], us_pit_27y["maxdd_pct"], us_pit_27y["calmar"]],
        "us_pit_10y_cagr_dd": [us_pit_10y["cagr_pct"], us_pit_10y["maxdd_pct"], us_pit_10y["calmar"]],
        "cr_main_cagr_dd": [cr_main["cagr_pct"], cr_main["maxdd_pct"], cr_main["calmar"]],
        "cr_oos18_syn1bp_cagr_dd": [cr_oos_syn1bp["cagr_pct"], cr_oos_syn1bp["maxdd_pct"], cr_oos_syn1bp["calmar"]],
        "joint_5y_q4_noyield": [joint_matrix["5Y_Q4_NEW34_NO_YIELD"]["cagr_pct"], joint_matrix["5Y_Q4_NEW34_NO_YIELD"]["maxdd_pct"], joint_matrix["5Y_Q4_NEW34_NO_YIELD"]["calmar"]],
        "joint_5y_pit_noyield": [joint_matrix["5Y_PIT_TOP30_NO_YIELD"]["cagr_pct"], joint_matrix["5Y_PIT_TOP30_NO_YIELD"]["maxdd_pct"], joint_matrix["5Y_PIT_TOP30_NO_YIELD"]["calmar"]],
        "joint_8y_pit_syn1bp_noyield": [joint_matrix["8Y_PIT_TOP30_SYN1BP_NO_YIELD"]["cagr_pct"], joint_matrix["8Y_PIT_TOP30_SYN1BP_NO_YIELD"]["maxdd_pct"], joint_matrix["8Y_PIT_TOP30_SYN1BP_NO_YIELD"]["calmar"]],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
