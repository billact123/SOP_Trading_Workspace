"""洁净室独立审计执行脚本（第一部分：模块 1 独立复现与代码漂移、模块 2 物理删未来、模块 4 加密微观结构、模块 7 Q4 数据质量）。"""
from __future__ import annotations

import csv
import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

from cleanroom_core import (
    CORE6,
    DATA_CRYPTO_4H,
    DATA_CRYPTO_AUDIT,
    DATA_US_27Y,
    OOS6,
    ROOT_DIR,
    CleanCoinData,
    CleanCryptoCfg,
    CleanUsCfg,
    agg_utc_1d,
    build_clean_btc_atrp_map,
    build_clean_spy_r63,
    build_clean_us_macro,
    clean_splice_crypto,
    load_all_clean_us_data,
    load_crypto_4h_csv,
    load_funding_csv,
    load_us_1d_csv,
    run_clean_crypto,
    run_clean_joint,
    run_clean_us,
)

HERE = Path(__file__).resolve().parent


def _prep_crypto_env(
    d4_dir: Path,
    audit_dir: Path,
    syms: List[str],
    is_oos: bool,
    max_date_inclusive: str | None = None,
) -> Tuple[Dict[int, Dict[str, CleanCoinData]], Dict[int, float], Dict[str, Tuple[List[int], List[float]]]]:
    max_ms = None
    if max_date_inclusive is not None:
        dt = datetime.strptime(max_date_inclusive, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        max_ms = int(dt.timestamp() * 1000) + 86399999
    bars_map = {}
    fund_map = {}
    for s in syms:
        p = (audit_dir / f"oos18_{s}_4h.csv") if is_oos else (d4_dir / f"crypto_{s}_4h.csv")
        bars_map[s] = load_crypto_4h_csv(p, max_date_inclusive=max_date_inclusive)
        fund_map[s] = load_funding_csv(audit_dir / f"funding_{s}.csv", max_ms_inclusive=max_ms)
    btc_1d = agg_utc_1d(bars_map["BTCUSDT"])
    atrp = build_clean_btc_atrp_map(bars_map["BTCUSDT"])
    coins = {40: {s: CleanCoinData(s, b, btc_1d, dc_len=40) for s, b in bars_map.items()}}
    return coins, atrp, fund_map


def run_part1() -> Dict[str, Any]:
    ms_2018 = int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    # 加载原报告 JSON（仅作对账目标，不调用其任何代码）
    ref_p1 = json.loads((ROOT_DIR / "backtest" / "results_crypto_v7_phase1.json").read_text(encoding="utf-8"))
    ref_p2 = json.loads((ROOT_DIR / "backtest" / "results_us_v4_phase2.json").read_text(encoding="utf-8"))
    ref_p3 = json.loads((ROOT_DIR / "backtest" / "results_joint_phase3.json").read_text(encoding="utf-8"))

    # ══════════════════════════════════════════════════════════════════════════
    # 模块 1：独立洁净室复现 & 代码漂移核查
    # ══════════════════════════════════════════════════════════════════════════
    coins_m, atrp_m, fund_m = _prep_crypto_env(DATA_CRYPTO_4H, DATA_CRYPTO_AUDIT, CORE6, is_oos=False)
    coins_o, atrp_o, fund_o = _prep_crypto_env(DATA_CRYPTO_4H, DATA_CRYPTO_AUDIT, OOS6, is_oos=True)

    cr_base_cfg = CleanCryptoCfg(code="V0_BASE")
    cr_all3_cfg = CleanCryptoCfg(
        code="COMBO_ALL3",
        btc_atr_high_thr=0.060,
        btc_vol_risk_mult=0.70,
        dc_be_r=1.50,
        short_risk_mult=0.85,
    )

    cr_base_main = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, cr_base_cfg, record_details=True)
    cr_base_m40 = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, CleanCryptoCfg(**{**cr_base_cfg.__dict__, "sl_slip": 0.0040}))
    cr_base_oos = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, cr_base_cfg, record_details=True)
    cr_base_o40 = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, CleanCryptoCfg(**{**cr_base_cfg.__dict__, "sl_slip": 0.0040}))

    cr_all3_main = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, cr_all3_cfg, record_details=True)
    cr_all3_m40 = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, CleanCryptoCfg(**{**cr_all3_cfg.__dict__, "sl_slip": 0.0040}))
    cr_all3_f2 = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, CleanCryptoCfg(**{**cr_all3_cfg.__dict__, "fee_side": 0.0010}))
    cr_all3_oos = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, cr_all3_cfg, record_details=True)
    cr_all3_o40 = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, CleanCryptoCfg(**{**cr_all3_cfg.__dict__, "sl_slip": 0.0040}))

    # 美股数据加载与复现
    us_syms = load_all_clean_us_data(DATA_US_27Y)
    qqq = us_syms["QQQUSDT"]
    spy = us_syms["SPYUSDT"]
    vix = us_syms["VIX"]
    reg_base, sh_base = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)

    main34 = [s for s in us_syms.values() if "main34" in s.tags]
    hyb27 = [s for s in us_syms.values() if ("main34" in s.tags or "legacy2000" in s.tags)]
    crash53 = [s for s in us_syms.values() if ("main34" in s.tags or "crashed19" in s.tags)]
    indep34 = [s for s in us_syms.values() if "indep34" in s.tags]
    q4_out = {"ORCLUSDT", "BABAUSDT", "COSTUSDT", "BRKBUSDT", "INTCUSDT"}
    q4_in = [us_syms[k] for k in ("CRWDUSDT", "PDDUSDT", "CCLUSDT", "RKTUSDT", "MRNAUSDT")]
    q4_new34 = [s for s in main34 if s.symbol not in q4_out] + q4_in
    legacy_only = [s for s in us_syms.values() if "legacy2000" in s.tags and "main34" not in s.tags]
    hyb27_q4 = list({s.symbol: s for s in (q4_new34 + legacy_only)}.values())

    us_base_cfg = CleanUsCfg(code="V0_BASE")
    us_u1u4_cfg = CleanUsCfg(code="COMBO_U1_U4", sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG")
    us_mild_cfg = CleanUsCfg(code="US_U1_U4_MILD", sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD")

    us_base_10y = run_clean_us(main34, qqq, reg_base, sh_base, spy63, us_base_cfg, "2017-01-01", "2026-12-31", record_details=True)
    us_base_st10 = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(**{**us_base_cfg.__dict__, "fee_side": 0.0010, "slip_side": 0.0020}), "2017-01-01", "2026-12-31")
    us_base_27y = run_clean_us(hyb27, qqq, reg_base, sh_base, spy63, us_base_cfg, "2000-01-01", "2026-12-31")
    us_u1u4_10y = run_clean_us(main34, qqq, reg_base, sh_base, spy63, us_u1u4_cfg, "2017-01-01", "2026-12-31", record_details=True)
    us_u1u4_st10 = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(**{**us_u1u4_cfg.__dict__, "fee_side": 0.0010, "slip_side": 0.0020}), "2017-01-01", "2026-12-31")
    us_u1u4_27y = run_clean_us(hyb27, qqq, reg_base, sh_base, spy63, us_u1u4_cfg, "2000-01-01", "2026-12-31")
    us_u1u4_oos = run_clean_us(hyb27, qqq, reg_base, sh_base, spy63, us_u1u4_cfg, "2000-01-01", "2016-12-31")
    us_u1u4_ind = run_clean_us(indep34, qqq, reg_base, sh_base, spy63, us_u1u4_cfg, "2017-01-01", "2026-12-31")
    us_u1u4_cr53 = run_clean_us(crash53, qqq, reg_base, sh_base, spy63, us_u1u4_cfg, "2017-01-01", "2026-12-31")

    us_q4_base_10y = run_clean_us(q4_new34, qqq, reg_base, sh_base, spy63, us_base_cfg, "2017-01-01", "2026-12-31", record_details=True)
    us_q4_u1u4_10y = run_clean_us(q4_new34, qqq, reg_base, sh_base, spy63, us_u1u4_cfg, "2017-01-01", "2026-12-31", record_details=True)

    # 联合复现
    sp_base = clean_splice_crypto(cr_base_oos, cr_base_main)
    sp_all3 = clean_splice_crypto(cr_all3_oos, cr_all3_main)
    j5_base = run_clean_joint(us_base_10y["_dates"], us_base_10y["_eq"], us_base_10y["_idle_frac"], cr_base_main["_dates"], cr_base_main["_eq"], cr_base_main["_free_frac"], "2021-01-01", "H5B", False)
    j5_upg = run_clean_joint(us_u1u4_10y["_dates"], us_u1u4_10y["_eq"], us_u1u4_10y["_idle_frac"], cr_all3_main["_dates"], cr_all3_main["_eq"], cr_all3_main["_free_frac"], "2021-01-01", "H5B", False)
    j5_upg_y = run_clean_joint(us_u1u4_10y["_dates"], us_u1u4_10y["_eq"], us_u1u4_10y["_idle_frac"], cr_all3_main["_dates"], cr_all3_main["_eq"], cr_all3_main["_free_frac"], "2021-01-01", "H5B", True, fix_lagged_idle_yield=False)
    j5_upg_y_fixed = run_clean_joint(us_u1u4_10y["_dates"], us_u1u4_10y["_eq"], us_u1u4_10y["_idle_frac"], cr_all3_main["_dates"], cr_all3_main["_eq"], cr_all3_main["_free_frac"], "2021-01-01", "H5B", True, fix_lagged_idle_yield=True)
    j8_base = run_clean_joint(us_base_10y["_dates"], us_base_10y["_eq"], us_base_10y["_idle_frac"], sp_base[0], sp_base[1], sp_base[2], "2018-01-01", "H5B", False)
    j8_upg = run_clean_joint(us_u1u4_10y["_dates"], us_u1u4_10y["_eq"], us_u1u4_10y["_idle_frac"], sp_all3[0], sp_all3[1], sp_all3[2], "2018-01-01", "H5B", False)

    def _cmp_row(name: str, clean: Dict[str, Any], ref: Dict[str, Any], extra_keys: Tuple[str, ...] = ()) -> Dict[str, Any]:
        keys = ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe", "maxuw_months") + extra_keys
        diffs = {}
        for k in keys:
            if k in clean and k in ref:
                diffs[k] = {"clean": clean[k], "reported": ref[k], "diff": round(clean[k] - ref[k], 6)}
        return {"scenario": name, "metrics": diffs}

    repro_table = [
        _cmp_row("加密 V0_BASE 主段(21-26,20bp)", cr_base_main, ref_p1["experiments"]["V0_BASE"]["main"], ("trades", "net_funding_usd")),
        _cmp_row("加密 COMBO_ALL3 主段(21-26,20bp)", cr_all3_main, ref_p1["experiments"]["COMBO_ALL3"]["main"], ("trades", "net_funding_usd")),
        _cmp_row("加密 COMBO_ALL3 高滑点(40bp)", cr_all3_m40, ref_p1["experiments"]["COMBO_ALL3"]["main40"], ("trades", "net_funding_usd")),
        _cmp_row("加密 COMBO_ALL3 样本外(OOS18)", cr_all3_oos, ref_p1["experiments"]["COMBO_ALL3"]["oos"], ("trades", "net_funding_usd")),
        _cmp_row("美股 V0_BASE 主池10Y(17-26)", us_base_10y, ref_p2["experiments"]["V0_BASE"]["m10"], ("trades",)),
        _cmp_row("美股 COMBO_U1_U4 主池10Y(17-26)", us_u1u4_10y, ref_p2["experiments"]["COMBO_U1_U4"]["m10"], ("trades",)),
        _cmp_row("美股 COMBO_U1_U4 混合27Y(00-26)", us_u1u4_27y, ref_p2["experiments"]["COMBO_U1_U4"]["h27"], ("trades",)),
        _cmp_row("美股 COMBO_U1_U4 样本外(00-16)", us_u1u4_oos, ref_p2["experiments"]["COMBO_U1_U4"]["oos"], ("trades",)),
        _cmp_row("美股 Q4_NEW34 + COMBO_U1_U4 (10Y)", us_q4_u1u4_10y, ref_p3["q4_pool_comparison"]["Q4NEW34_U1U4_10Y"], ("trades",)),
        _cmp_row("联合 BASE_BOTH 5.9Y纯交易", j5_base, ref_p3["joint_5y"]["BASE_BOTH"]["pure"], ("rebal_count",)),
        _cmp_row("联合 UPG_BOTH_STRONG 5.9Y纯交易", j5_upg, ref_p3["joint_5y"]["UPG_BOTH_STRONG"]["pure"], ("rebal_count",)),
        _cmp_row("联合 UPG_BOTH_STRONG 8.9Y纯交易", j8_upg, ref_p3["joint_8y"]["UPG_BOTH_STRONG"]["pure"], ("rebal_count",)),
    ]

    # 代码漂移实测 1：美股现货 equity_spot $0.17 单边最低佣金摩擦影响（$10,000 起始本金）
    us_base_minfee17 = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(code="BASE_MINFEE17", min_leg_fee_usd=0.17), "2017-01-01", "2026-12-31")
    us_u1u4_minfee17 = run_clean_us(main34, qqq, reg_base, sh_base, spy63, CleanUsCfg(code="U1U4_MINFEE17", sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG", min_leg_fee_usd=0.17), "2017-01-01", "2026-12-31")

    code_drifts = {
        "us_min_fee_017_impact_10k_start": {
            "base_no_minfee_cagr": us_base_10y["cagr_pct"],
            "base_minfee017_cagr": us_base_minfee17["cagr_pct"],
            "u1u4_no_minfee_cagr": us_u1u4_10y["cagr_pct"],
            "u1u4_minfee017_cagr": us_u1u4_minfee17["cagr_pct"],
        },
        "us_position_cap_truncations_10y": {
            "base_50pct_cap_hits": us_base_10y["capped_by_50pct_cnt"],
            "base_100lev_cap_hits": us_base_10y["capped_by_100lev_cnt"],
            "u1u4_50pct_cap_hits": us_u1u4_10y["capped_by_50pct_cnt"],
            "u1u4_100lev_cap_hits": us_u1u4_10y["capped_by_100lev_cnt"],
        },
        "joint_yield_same_day_idle_overwrite_drift": {
            "reported_eod_idle_ret_pct": j5_upg_y["ret_pct"],
            "reported_eod_idle_cagr_pct": j5_upg_y["cagr_pct"],
            "fixed_lagged_idle_ret_pct": j5_upg_y_fixed["ret_pct"],
            "fixed_lagged_idle_cagr_pct": j5_upg_y_fixed["cagr_pct"],
            "ret_diff_pct": round(j5_upg_y_fixed["ret_pct"] - j5_upg_y["ret_pct"], 4),
        },
        "phase3_run_cr_daily_dropped_cfg_fields": [
            "max_same_dir", "same_dir_scales", "loss_cooldown_bars", "btc_atr_low_thr",
            "dc_min_adx", "dc_vol_mult", "dc_trail_long", "dc_trail_short",
            "dc_max_slots", "dc_risk_mult", "fund_mode",
        ],
    }

    # ══════════════════════════════════════════════════════════════════════════
    # 模块 2：物理截断 CSV 删未来检验（写临时物理截断 CSV 到磁盘并重新加载）
    # ══════════════════════════════════════════════════════════════════════════
    tmp_dir = HERE / "_tmp_physical_trunc"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    def _write_physically_truncated_crypto(cutoff_date: str, is_oos: bool) -> Path:
        sub = tmp_dir / f"cr_{cutoff_date}_{'oos' if is_oos else 'main'}"
        sub.mkdir(parents=True, exist_ok=True)
        syms = OOS6 if is_oos else CORE6
        cutoff_ms_end = int(datetime.strptime(cutoff_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) + 86399999
        for s in syms:
            src = (DATA_CRYPTO_AUDIT / f"oos18_{s}_4h.csv") if is_oos else (DATA_CRYPTO_4H / f"crypto_{s}_4h.csv")
            dst = sub / src.name
            with open(src, "r", encoding="utf-8-sig", newline="") as fin, open(dst, "w", encoding="utf-8", newline="") as fout:
                rd = csv.reader(fin)
                wr = csv.writer(fout)
                hdr = next(rd)
                wr.writerow(hdr)
                for row in rd:
                    if int(row[0]) <= cutoff_ms_end:
                        wr.writerow(row)
            fsrc = DATA_CRYPTO_AUDIT / f"funding_{s}.csv"
            if fsrc.exists():
                fdst = sub / fsrc.name
                with open(fsrc, "r", encoding="utf-8-sig", newline="") as fin, open(fdst, "w", encoding="utf-8", newline="") as fout:
                    rd = csv.reader(fin)
                    wr = csv.writer(fout)
                    wr.writerow(next(rd))
                    for row in rd:
                        if int(row[0]) <= cutoff_ms_end:
                            wr.writerow(row)
        return sub

    def _write_physically_truncated_us(cutoff_date: str) -> Path:
        sub = tmp_dir / f"us_{cutoff_date}"
        sub.mkdir(parents=True, exist_ok=True)
        shutil.copy2(DATA_US_27Y / "meta_27y.json", sub / "meta_27y.json")
        cutoff_ms_end = int(datetime.strptime(cutoff_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) + 86399999
        for csv_p in DATA_US_27Y.glob("us27y_*_1d.csv"):
            dst = sub / csv_p.name
            with open(csv_p, "r", encoding="utf-8-sig", newline="") as fin, open(dst, "w", encoding="utf-8", newline="") as fout:
                rd = csv.reader(fin)
                wr = csv.writer(fout)
                wr.writerow(next(rd))
                for row in rd:
                    if int(row[0]) <= cutoff_ms_end:
                        wr.writerow(row)
        return sub

    lookahead_table: List[Dict[str, Any]] = []

    for c_date, is_oos_flag, ref_run, s_ms, e_ms in [
        ("2019-06-30", True, cr_all3_oos, ms_2018, ms_2021),
        ("2022-06-30", False, cr_all3_main, ms_2021, ms_2027),
        ("2023-12-31", False, cr_all3_main, ms_2021, ms_2027),
        ("2025-03-31", False, cr_all3_main, ms_2021, ms_2027),
    ]:
        t_sub = _write_physically_truncated_crypto(c_date, is_oos_flag)
        c_tr, a_tr, f_tr = _prep_crypto_env(t_sub, t_sub, OOS6 if is_oos_flag else CORE6, is_oos=is_oos_flag)
        r_tr = run_clean_crypto(c_tr, a_tr, f_tr, s_ms, e_ms, cr_all3_cfg, record_details=True)

        full_eq_map = dict(zip(ref_run["_dates"], ref_run["_eq"]))
        max_eq_diff = 0.0
        for d, v in zip(r_tr["_dates"], r_tr["_eq"]):
            if d <= c_date:
                max_eq_diff = max(max_eq_diff, abs(v - full_eq_map[d]))

        # 核对严格早于截点最后一根 4H 柱（最后一根因无次日 00:00 柱不入 pending，对 <= c_date 零影响）的全部信号与 BTC 高波乘数
        last_4h_ms = int(datetime.strptime(c_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) + 20 * 3600 * 1000
        sig_full = [x for x in ref_run["_signal_trace"] if x[0] < last_4h_ms]
        sig_tr = [x for x in r_tr["_signal_trace"] if x[0] < last_4h_ms]
        sig_mismatch = sum(1 for a, b in zip(sig_full, sig_tr) if a != b) + abs(len(sig_full) - len(sig_tr))
        lookahead_table.append({
            "asset_and_strategy": "加密 COMBO_ALL3",
            "cutoff_date": c_date,
            "days_checked": len(r_tr["_dates"]),
            "signals_checked": len(sig_tr),
            "max_equity_abs_diff": max_eq_diff,
            "signal_or_mult_mismatch": sig_mismatch,
            "trunc_end_equity": round(r_tr["_eq"][-1], 6),
            "full_at_cutoff_equity": round(full_eq_map[c_date], 6),
        })

    # 先跑 HYB27 全量带细节供 2008 / 2020 截点核对
    us_u1u4_27y_det = run_clean_us(hyb27, qqq, reg_base, sh_base, spy63, us_u1u4_cfg, "2000-01-01", "2026-12-31", record_details=True)
    for u_date, start_d, use_hyb, ref_u in [
        ("2008-09-30", "2000-01-01", True, us_u1u4_27y_det),
        ("2020-03-31", "2017-01-01", False, us_u1u4_10y),
        ("2022-06-30", "2017-01-01", False, us_u1u4_10y),
        ("2025-03-31", "2017-01-01", False, us_u1u4_10y),
    ]:
        u_sub = _write_physically_truncated_us(u_date)
        tr_syms = load_all_clean_us_data(u_sub)
        tr_qqq, tr_spy, tr_vix = tr_syms["QQQUSDT"], tr_syms["SPYUSDT"], tr_syms["VIX"]
        tr_reg, tr_sh = build_clean_us_macro(tr_qqq, tr_vix, vix_thr=28.0)
        tr_spy63 = build_clean_spy_r63(tr_spy)
        tr_pool = [s for s in tr_syms.values() if (("main34" in s.tags or "legacy2000" in s.tags) if use_hyb else ("main34" in s.tags))]
        r_utr = run_clean_us(tr_pool, tr_qqq, tr_reg, tr_sh, tr_spy63, us_u1u4_cfg, start_d, "2026-12-31", record_details=True)

        full_ueq = dict(zip(ref_u["_dates"], ref_u["_eq"]))
        max_ueq_diff = 0.0
        for d, v in zip(r_utr["_dates"], r_utr["_eq"]):
            if d <= u_date:
                max_ueq_diff = max(max_ueq_diff, abs(v - full_ueq[d]))
        ent_full = [x for x in ref_u["_entry_trace"] if x[0] <= u_date]
        ent_tr = [x for x in r_utr["_entry_trace"] if x[0] <= u_date]
        ent_mismatch = sum(1 for a, b in zip(ent_full, ent_tr) if a != b) + abs(len(ent_full) - len(ent_tr))
        lookahead_table.append({
            "asset_and_strategy": f"美股 COMBO_U1_U4 ({'HYB27' if use_hyb else 'MAIN34'})",
            "cutoff_date": u_date,
            "days_checked": len(r_utr["_dates"]),
            "signals_checked": len(ent_tr),
            "max_equity_abs_diff": max_ueq_diff,
            "signal_or_mult_mismatch": ent_mismatch,
            "trunc_end_equity": round(r_utr["_eq"][-1], 6),
            "full_at_cutoff_equity": round(full_ueq[u_date], 6),
        })

    shutil.rmtree(tmp_dir, ignore_errors=True)

    # ══════════════════════════════════════════════════════════════════════════
    # 模块 4：加密 COMBO_ALL3 微观结构、-2021 盘中击穿、OOS18 资金费与逐币拆解
    # ══════════════════════════════════════════════════════════════════════════
    # 4.1 C2_DC_BE_150 盘内先冲高 >=1.5R 后收盘跌破 +0.1R (-2021 / 实盘立即市价平仓) vs 保守收盘 >=1.5R
    be_modes_cmp = {}
    for m_name, m_code in [
        ("HIGH_WICK_ORIG", "HIGH_WICK"),
        ("HIGH_WICK_LIVE_BREACH", "HIGH_WICK_LIVE_BREACH"),
        ("CLOSE_CONFIRMED_150R", "CLOSE_CONFIRMED"),
    ]:
        c_only_be = CleanCryptoCfg(code=f"C2_{m_name}", dc_be_r=1.50, be_trigger_mode=m_code)
        c_all3_m = CleanCryptoCfg(code=f"ALL3_{m_name}", btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, dc_be_r=1.50, short_risk_mult=0.85, be_trigger_mode=m_code)
        r_be_m = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, c_only_be, record_details=True)
        r_be_40 = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, CleanCryptoCfg(**{**c_only_be.__dict__, "sl_slip": 0.0040}))
        r_be_o = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, c_only_be)
        r_a3_m = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, c_all3_m, record_details=True)
        r_a3_40 = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, CleanCryptoCfg(**{**c_all3_m.__dict__, "sl_slip": 0.0040}))
        r_a3_o = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, c_all3_m)
        be_modes_cmp[m_name] = {
            "c2_only": {
                "main_cagr": r_be_m["cagr_pct"], "main_dd": r_be_m["maxdd_pct"], "main_calmar": r_be_m["calmar"],
                "main_sharpe": r_be_m["sharpe"], "sl40_cagr": r_be_40["cagr_pct"], "oos_calmar": r_be_o["calmar"],
                "be_armed_trades": r_be_m["be_armed_trades"], "immediate_breach_bars": r_be_m["be_immediate_breach_bars"],
            },
            "combo_all3": {
                "main_cagr": r_a3_m["cagr_pct"], "main_dd": r_a3_m["maxdd_pct"], "main_calmar": r_a3_m["calmar"],
                "main_sharpe": r_a3_m["sharpe"], "sl40_cagr": r_a3_40["cagr_pct"], "oos_calmar": r_a3_o["calmar"],
                "be_armed_trades": r_a3_m["be_armed_trades"], "immediate_breach_bars": r_a3_m["be_immediate_breach_bars"],
            },
        }

    # 保本缓冲敏感度 (+0.00R / +0.05R / +0.10R / +0.15R / +0.20R / +0.30R)
    be_offset_sensitivity = []
    for buf in (0.00, 0.05, 0.10, 0.15, 0.20, 0.30):
        c_buf = CleanCryptoCfg(code=f"ALL3_BUF_{int(buf*100)}", btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, dc_be_r=1.50, dc_be_offset_r=buf, short_risk_mult=0.85)
        rm = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, c_buf)
        r40 = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, CleanCryptoCfg(**{**c_buf.__dict__, "sl_slip": 0.0040}))
        ro = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, c_buf)
        be_offset_sensitivity.append({
            "be_offset_r": buf, "main_cagr": rm["cagr_pct"], "main_dd": rm["maxdd_pct"],
            "main_calmar": rm["calmar"], "sl40_cagr": r40["cagr_pct"], "oos_calmar": ro["calmar"],
        })

    # 4.2 OOS18 历史资金费率覆盖率审计 + 合成资金费压力测试
    oos18_funding_coverage = {}
    total_8h_slots_18_20 = (ms_2021 - ms_2018) // (8 * 3600 * 1000)
    for s in OOS6:
        ts_f, rt_f = fund_o[s]
        in_18_20 = [t for t in ts_f if ms_2018 <= t < ms_2021]
        first_dt = datetime.fromtimestamp(ts_f[0] / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") if ts_f else "MISSING_FILE"
        oos18_funding_coverage[s] = {
            "file_exists": bool(ts_f),
            "first_funding_date": first_dt,
            "records_in_2018_2020": len(in_18_20),
            "expected_8h_slots_2018_2020": total_8h_slots_18_20,
            "coverage_pct_2018_2020": round(len(in_18_20) / total_8h_slots_18_20 * 100.0, 1),
        }

    oos18_funding_stress = []
    for sc_name, rate_8h, short_rec in [
        ("原始部分历史CSV(无表记0)", None, True),
        ("缺失期补标准正费率(+1bp/8h,多付空收)", 0.0001, True),
        ("缺失期补狂牛高费率(+2bp/8h,多付空收)", 0.0002, True),
        ("缺失期补逆向逼空负费率(-1bp/8h,空付多收)", -0.0001, True),
        ("缺失期补双向惩罚扣费(多空均扣1bp/8h)", 0.0001, False),
        ("缺失期补极端双向惩罚(多空均扣2bp/8h)", 0.0002, False),
    ]:
        rb = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, CleanCryptoCfg(synthetic_8h_fund_rate=rate_8h, synthetic_fund_short_receives=short_rec))
        rc3 = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, CleanCryptoCfg(short_risk_mult=0.85, synthetic_8h_fund_rate=rate_8h, synthetic_fund_short_receives=short_rec))
        ra3 = run_clean_crypto(coins_o, atrp_o, fund_o, ms_2018, ms_2021, CleanCryptoCfg(btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, dc_be_r=1.50, short_risk_mult=0.85, synthetic_8h_fund_rate=rate_8h, synthetic_fund_short_receives=short_rec))
        oos18_funding_stress.append({
            "scenario": sc_name,
            "base": {"cagr": rb["cagr_pct"], "dd": rb["maxdd_pct"], "calmar": rb["calmar"], "fund_usd": rb["net_funding_usd"]},
            "c3_short085": {"cagr": rc3["cagr_pct"], "dd": rc3["maxdd_pct"], "calmar": rc3["calmar"], "fund_usd": rc3["net_funding_usd"]},
            "combo_all3": {"cagr": ra3["cagr_pct"], "dd": ra3["maxdd_pct"], "calmar": ra3["calmar"], "fund_usd": ra3["net_funding_usd"]},
        })

    # 4.3 核心 6 币逐币收益增量与 Leave-One-Coin-Out 压测
    per_coin_delta = {}
    for s in CORE6:
        b_pnl = cr_base_main["pnl_by_sym"][s]
        a_pnl = cr_all3_main["pnl_by_sym"][s]
        per_coin_delta[s] = {
            "base_trades": cr_base_main["trades_by_sym"][s],
            "all3_trades": cr_all3_main["trades_by_sym"][s],
            "base_pnl_usd": b_pnl,
            "all3_pnl_usd": a_pnl,
            "delta_pnl_usd": round(a_pnl - b_pnl, 2),
        }

    leave_one_coin_out = {}
    for drop_s in ("SUIUSDT", "SOLUSDT", "BNBUSDT", "ETHUSDT", "LINKUSDT"):
        rb_drop = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, CleanCryptoCfg(exclude_symbols={drop_s}))
        ra_drop = run_clean_crypto(coins_m, atrp_m, fund_m, ms_2021, ms_2027, CleanCryptoCfg(btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, dc_be_r=1.50, short_risk_mult=0.85, exclude_symbols={drop_s}))
        leave_one_coin_out[f"EX_{drop_s}"] = {
            "base_cagr": rb_drop["cagr_pct"], "base_dd": rb_drop["maxdd_pct"], "base_calmar": rb_drop["calmar"],
            "all3_cagr": ra_drop["cagr_pct"], "all3_dd": ra_drop["maxdd_pct"], "all3_calmar": ra_drop["calmar"],
        }

    # ══════════════════════════════════════════════════════════════════════════
    # 模块 7：Q4 新补拉 4 股（CRWD / PDD / CCL / RKT）+ MRNA 数据质量与复权对齐核查
    # ══════════════════════════════════════════════════════════════════════════
    cache_dir = ROOT_DIR / "bot" / "data" / "ohlcv_cache"
    q4_data_audit = {}
    for tk in ("CRWD", "PDD", "CCL", "RKT", "MRNA", "QQQ"):
        p_27y = DATA_US_27Y / f"us27y_{tk}_1d.csv"
        p_bot = cache_dir / f"{tk}_1d.csv"
        b27 = {b["date"]: b for b in load_us_1d_csv(p_27y)} if p_27y.exists() else {}
        dates27 = sorted(b27.keys())
        max_jump_pct = 0.0
        max_jump_date = ""
        for i in range(1, len(dates27)):
            c0 = b27[dates27[i - 1]]["close"]
            c1 = b27[dates27[i]]["close"]
            jp = abs(c1 / c0 - 1.0) * 100.0 if c0 > 0 else 0.0
            if jp > max_jump_pct:
                max_jump_pct = jp
                max_jump_date = dates27[i]

        overlap_info: Dict[str, Any] = {"bot_cache_exists": p_bot.exists()}
        if p_bot.exists():
            bbot: Dict[str, Dict[str, float]] = {}
            with open(p_bot, "r", encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    ds = row.get("date") or row.get("datetime") or ""
                    if not ds and "open_time" in row:
                        ds = datetime.fromtimestamp(int(row["open_time"]) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
                    ds = ds[:10]
                    if ds:
                        bbot[ds] = {"close": float(row["close"]), "open": float(row["open"]), "volume": float(row.get("volume", 0.0) or 0.0)}
            common_d = sorted(set(b27.keys()) & set(bbot.keys()))
            c_diffs = [abs(b27[d]["close"] - bbot[d]["close"]) / max(bbot[d]["close"], 1e-9) * 100.0 for d in common_d]
            o_diffs = [abs(b27[d]["open"] - bbot[d]["open"]) / max(bbot[d]["open"], 1e-9) * 100.0 for d in common_d]
            overlap_info.update({
                "bot_bars": len(bbot),
                "bot_start": min(bbot.keys()) if bbot else "",
                "bot_end": max(bbot.keys()) if bbot else "",
                "overlap_days": len(common_d),
                "max_close_diff_pct": round(max(c_diffs), 5) if c_diffs else None,
                "median_close_diff_pct": round(sorted(c_diffs)[len(c_diffs) // 2], 5) if c_diffs else None,
                "max_open_diff_pct": round(max(o_diffs), 5) if o_diffs else None,
            })

        q4_data_audit[tk] = {
            "us27y_bars": len(dates27),
            "us27y_start": dates27[0] if dates27 else "",
            "us27y_end": dates27[-1] if dates27 else "",
            "max_daily_abs_move_pct": round(max_jump_pct, 2),
            "max_daily_move_date": max_jump_date,
            "overlap_vs_bot_cache": overlap_info,
        }

    return {
        "module1_reproduction": repro_table,
        "module1_code_drifts": code_drifts,
        "module2_physical_truncation": lookahead_table,
        "module4_crypto_microstructure": {
            "be_execution_modes": be_modes_cmp,
            "be_offset_sensitivity": be_offset_sensitivity,
            "oos18_funding_coverage": oos18_funding_coverage,
            "oos18_synthetic_funding_stress": oos18_funding_stress,
            "per_coin_attribution": per_coin_delta,
            "leave_one_coin_out": leave_one_coin_out,
        },
        "module7_q4_data_quality": q4_data_audit,
    }


if __name__ == "__main__":
    res = run_part1()
    out_p = HERE / "audit_part1.json"
    out_p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {out_p}")
