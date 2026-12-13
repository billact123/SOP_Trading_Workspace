"""现网最新基线（a96ebae：Q4 新 34 股池 + 方案 2 动态定仓 U1+U4_MILD / C1+C3 + H1 + H5b）
全周期、去幸存者偏差、双腿耦合块抽样权威基准引擎。

核心纪律：
1. 直接复用独立洁净室核心引擎 cleanroom_core.py，严格零未来函数（全部断言 lookahead_violations == 0）；
2. 使用修复后的真实集合标签（legacy2000 / crashed19）与最新 Q4_NEW34 / 99 股 PIT_TOP30_DV；
3. 使用真正耦合双腿 H1 + H5b 动态块抽样（彻底消除旧脚本双重套 H1 失真），并采用严格 t-1 滞后闲置生息口径；
4. 输出完整机器可读结果至 backtest/results_deployed_a96ebae_master.json。
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
CR_DIR = ROOT / "backtest" / "audit_2adb957_cleanroom"
if str(CR_DIR) not in sys.path:
    sys.path.insert(0, str(CR_DIR))

from cleanroom_core import (  # noqa: E402
    CORE6,
    DATA_CRYPTO_4H,
    DATA_CRYPTO_AUDIT,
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
    coupled_joint_block_bootstrap,
    load_all_clean_us_data,
    load_crypto_4h_csv,
    load_funding_csv,
    run_clean_crypto,
    run_clean_joint,
    run_clean_us,
    summarize_curve,
)

Q4_NEW34_SYMS: List[str] = [
    "NVDAUSDT", "AAPLUSDT", "MSFTUSDT", "AMZNUSDT", "GOOGLUSDT", "METAUSDT",
    "AVGOUSDT", "TSLAUSDT", "TSMUSDT", "CRWDUSDT", "PDDUSDT", "PLTRUSDT",
    "AMDUSDT", "QCOMUSDT", "ARMUSDT", "MUUSDT", "DELLUSDT", "MRVLUSDT",
    "QQQUSDT", "SPYUSDT", "IWMUSDT", "SMHUSDT", "SOXLUSDT", "TQQQUSDT",
    "LLYUSDT", "MRNAUSDT", "WMTUSDT", "CCLUSDT", "JPMUSDT", "GSUSDT",
    "RKTUSDT", "XOMUSDT", "CATUSDT", "NFLXUSDT",
]


def strip_priv(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if not k.startswith("_")}


def run_qqq_bh(qqq: CleanUsSym, start: str, end: str) -> Dict[str, Any]:
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    p0 = qqq.bars[qqq.by_date[dates[0]]]["open"]
    eq = [10000.0 * qqq.bars[qqq.by_date[d]]["close"] / p0 for d in dates]
    res = summarize_curve(dates, eq, bars_per_year=252.0)
    res["code"] = "QQQ_BH"
    return res


def run_btc_bh(btc_bars: List[Any], start_ms: int, end_ms: int) -> Dict[str, Any]:
    daily: Dict[str, float] = {}
    p0 = None
    for b in btc_bars:
        if start_ms <= b.open_ms < end_ms:
            if p0 is None:
                p0 = b.open
            daily[b.date_str] = 10000.0 * b.close / p0
    ds = sorted(daily.keys())
    res = summarize_curve(ds, [daily[d] for d in ds], bars_per_year=365.25)
    res["code"] = "BTC_BH"
    return res


def coupled_bootstrap_with_breakers(
    paired_noh1: List[Tuple[str, float, float, float, float]],
    runs: int = 2000,
    seed: int = 20261213,
) -> Dict[str, Any]:
    """在真正耦合 H1 + H5b 块抽样下，同时统计联合回撤与两子账号 5 年触及 35%/40% 熔断概率。"""
    import random

    base = coupled_joint_block_bootstrap(
        paired_noh1,
        block_days=30,
        horizon_days=1825,
        runs=runs,
        seed=seed,
        apply_leg_h1=True,
        target_cr_w=0.35,
        drift_band=0.08,
        max_transfer_pct=0.15,
        transfer_fee=0.0005,
    )
    rnd = random.Random(seed)
    n = len(paired_noh1)
    us_trip = 0
    cr_trip = 0
    any_trip = 0
    us_dds: List[float] = []
    cr_dds: List[float] = []
    for _ in range(runs):
        seq: List[Tuple[str, float, float, float, float]] = []
        while len(seq) < 1825:
            k = rnd.randrange(0, max(1, n - 30))
            seq.extend(paired_noh1[k : k + 30])
        us_nav = us_pk = 1.0
        cr_nav = cr_pk = 1.0
        max_u = max_c = 0.0
        for _, ru_raw, _, rc_raw, _ in seq[:1825]:
            dd_u = (us_pk - us_nav) / us_pk if us_pk > 0 else 0.0
            us_m = 0.35 if dd_u >= 0.22 else (0.65 if dd_u >= 0.15 else 1.0)
            dd_c = (cr_pk - cr_nav) / cr_pk if cr_pk > 0 else 0.0
            cr_m = 0.35 if dd_c >= 0.28 else (0.65 if dd_c >= 0.18 else 1.0)
            us_nav *= max(0.01, 1.0 + ru_raw * us_m)
            cr_nav *= max(0.01, 1.0 + rc_raw * cr_m)
            if us_nav > us_pk:
                us_pk = us_nav
            if cr_nav > cr_pk:
                cr_pk = cr_nav
            du = (us_pk - us_nav) / us_pk * 100.0
            dc = (cr_pk - cr_nav) / cr_pk * 100.0
            if du > max_u:
                max_u = du
            if dc > max_c:
                max_c = dc
        us_dds.append(max_u)
        cr_dds.append(max_c)
        ut = max_u >= 35.0
        ct = max_c >= 40.0
        if ut:
            us_trip += 1
        if ct:
            cr_trip += 1
        if ut or ct:
            any_trip += 1
    us_dds.sort()
    cr_dds.sort()
    base["us_p_trip_35"] = round(us_trip / runs * 100.0, 2)
    base["cr_p_trip_40"] = round(cr_trip / runs * 100.0, 2)
    base["any_leg_trip_pct"] = round(any_trip / runs * 100.0, 2)
    base["us_p95_dd"] = round(us_dds[int(0.95 * runs)], 2)
    base["cr_p95_dd"] = round(cr_dds[int(0.95 * runs)], 2)
    return base


def main() -> None:
    t0 = time.time()
    all_us = load_all_clean_us_data()
    qqq = all_us["QQQUSDT"]
    spy = all_us["SPYUSDT"]
    vix = all_us["VIX"]
    regimes, sh_map = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)

    old34 = [s for s in all_us.values() if "main34" in s.tags]
    q4_new34 = [all_us[sym] for sym in Q4_NEW34_SYMS if sym in all_us]
    assert len(q4_new34) == 34, f"Q4_NEW34 数量异常: {len(q4_new34)}"

    legacy_only = [s for s in all_us.values() if "legacy2000" in s.tags]
    crashed_only = [s for s in all_us.values() if "crashed19" in s.tags]
    indep34 = [s for s in all_us.values() if "indep34" in s.tags]
    assert len(legacy_only) == 16 and len(crashed_only) == 17 and len(indep34) == 34

    true_crashmix_old = list({s.symbol: s for s in (old34 + crashed_only)}.values())
    true_crashmix_q4 = list({s.symbol: s for s in (q4_new34 + crashed_only)}.values())
    true_hyb27_q4 = list({s.symbol: s for s in (q4_new34 + legacy_only)}.values())
    true_hyb27_old = list({s.symbol: s for s in (old34 + legacy_only)}.values())
    pit_broad = [
        s for sym, s in all_us.items()
        if sym not in ("QQQUSDT", "SPYUSDT", "VIX") and s.cat not in ("macro", "etf_pos", "etf_inv", "gold")
    ]

    # ── 1. 美股全维度对照：a96ebae (方案 2 U1+U4_MILD + H1_US) vs ef3b079 (固定 1.50% + H1_US) ──
    def cfg_us_s2(code: str, **kw: Any) -> CleanUsCfg:
        p = dict(code=code, risk_pct=0.015, fee_side=0.0005, dd_throttle=True, sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD")
        p.update(kw)
        return CleanUsCfg(**p)

    def cfg_us_ef(code: str, **kw: Any) -> CleanUsCfg:
        p = dict(code=code, risk_pct=0.015, fee_side=0.0005, dd_throttle=True, sector_scales=(1.0, 1.0, 1.0), tilt_mode="NONE")
        p.update(kw)
        return CleanUsCfg(**p)

    us_runs: Dict[str, Any] = {
        "US_A96_Q4_10Y": run_clean_us(q4_new34, qqq, regimes, sh_map, spy63, cfg_us_s2("US_A96_Q4_10Y"), "2017-01-01", "2026-12-31"),
        "US_EF_Q4_10Y": run_clean_us(q4_new34, qqq, regimes, sh_map, spy63, cfg_us_ef("US_EF_Q4_10Y"), "2017-01-01", "2026-12-31"),
        "US_A96_Q4_STRESS_10Y": run_clean_us(q4_new34, qqq, regimes, sh_map, spy63, cfg_us_s2("US_A96_Q4_STRESS_10Y", fee_side=0.0010, slip_side=0.0020), "2017-01-01", "2026-12-31"),
        "US_A96_Q4_GICS11_10Y": run_clean_us(q4_new34, qqq, regimes, sh_map, spy63, cfg_us_s2("US_A96_Q4_GICS11_10Y", sector_map_mode="GICS11"), "2017-01-01", "2026-12-31"),
        "US_A96_OLD34_10Y": run_clean_us(old34, qqq, regimes, sh_map, spy63, cfg_us_s2("US_A96_OLD34_10Y"), "2017-01-01", "2026-12-31"),
        "US_EF_OLD34_10Y": run_clean_us(old34, qqq, regimes, sh_map, spy63, cfg_us_ef("US_EF_OLD34_10Y"), "2017-01-01", "2026-12-31"),
        "US_A96_TRUE_CRASH_Q4_10Y": run_clean_us(true_crashmix_q4, qqq, regimes, sh_map, spy63, cfg_us_s2("US_A96_TRUE_CRASH_Q4_10Y"), "2017-01-01", "2026-12-31"),
        "US_EF_TRUE_CRASH_Q4_10Y": run_clean_us(true_crashmix_q4, qqq, regimes, sh_map, spy63, cfg_us_ef("US_EF_TRUE_CRASH_Q4_10Y"), "2017-01-01", "2026-12-31"),
        "US_A96_TRUE_CRASH_OLD_10Y": run_clean_us(true_crashmix_old, qqq, regimes, sh_map, spy63, cfg_us_s2("US_A96_TRUE_CRASH_OLD_10Y"), "2017-01-01", "2026-12-31"),
        "US_A96_INDEP34_10Y": run_clean_us(indep34, qqq, regimes, sh_map, spy63, cfg_us_s2("US_A96_INDEP34_10Y"), "2017-01-01", "2026-12-31"),
        "US_A96_HYB27_Q4_27Y": run_clean_us(true_hyb27_q4, qqq, regimes, sh_map, spy63, cfg_us_s2("US_A96_HYB27_Q4_27Y"), "2000-01-01", "2026-12-31"),
        "US_EF_HYB27_Q4_27Y": run_clean_us(true_hyb27_q4, qqq, regimes, sh_map, spy63, cfg_us_ef("US_EF_HYB27_Q4_27Y"), "2000-01-01", "2026-12-31"),
        "US_A96_HYB27_Q4_OOS0016": run_clean_us(true_hyb27_q4, qqq, regimes, sh_map, spy63, cfg_us_s2("US_A96_HYB27_Q4_OOS0016"), "2000-01-01", "2016-12-31"),
        "US_A96_HYB27_OLD_27Y": run_clean_us(true_hyb27_old, qqq, regimes, sh_map, spy63, cfg_us_s2("US_A96_HYB27_OLD_27Y"), "2000-01-01", "2026-12-31"),
        "US_A96_PIT30_10Y": run_clean_us(pit_broad, qqq, regimes, sh_map, spy63, cfg_us_s2("US_A96_PIT30_10Y", pit_mode="PIT_TOP30_DV_ANNUAL"), "2017-01-01", "2026-12-31"),
        "US_EF_PIT30_10Y": run_clean_us(pit_broad, qqq, regimes, sh_map, spy63, cfg_us_ef("US_EF_PIT30_10Y", pit_mode="PIT_TOP30_DV_ANNUAL"), "2017-01-01", "2026-12-31"),
        "US_A96_PIT30_27Y": run_clean_us(pit_broad, qqq, regimes, sh_map, spy63, cfg_us_s2("US_A96_PIT30_27Y", pit_mode="PIT_TOP30_DV_ANNUAL"), "2000-01-01", "2026-12-31"),
        "US_EF_PIT30_27Y": run_clean_us(pit_broad, qqq, regimes, sh_map, spy63, cfg_us_ef("US_EF_PIT30_27Y", pit_mode="PIT_TOP30_DV_ANNUAL"), "2000-01-01", "2026-12-31"),
        "US_A96_PIT30_OOS0016": run_clean_us(pit_broad, qqq, regimes, sh_map, spy63, cfg_us_s2("US_A96_PIT30_OOS0016", pit_mode="PIT_TOP30_DV_ANNUAL"), "2000-01-01", "2016-12-31"),
        "US_QQQ_BH_10Y": run_qqq_bh(qqq, "2017-01-01", "2026-12-31"),
        "US_QQQ_BH_27Y": run_qqq_bh(qqq, "2000-01-01", "2026-12-31"),
    }
    # 无 H1 原始净值序列（专供耦合块抽样，绝不双重套 H1）
    us_q4_noh1 = run_clean_us(q4_new34, qqq, regimes, sh_map, spy63, cfg_us_s2("US_Q4_NOH1", dd_throttle=False), "2017-01-01", "2026-12-31")
    us_pit_noh1 = run_clean_us(pit_broad, qqq, regimes, sh_map, spy63, cfg_us_s2("US_PIT_NOH1", dd_throttle=False, pit_mode="PIT_TOP30_DV_ANNUAL"), "2017-01-01", "2026-12-31")

    # ── 2. 加密全维度对照：a96ebae (1.43% + H1a + C1+C3) vs ef3b079 (固定 1.43% + H1a) ──
    bars_main = {s: load_crypto_4h_csv(DATA_CRYPTO_4H / f"crypto_{s}_4h.csv") for s in CORE6}
    bars_oos = {s: load_crypto_4h_csv(DATA_CRYPTO_AUDIT / f"oos18_{s}_4h.csv") for s in OOS6}
    fund_main = {s: load_funding_csv(DATA_CRYPTO_AUDIT / f"funding_{s}.csv") for s in CORE6}
    fund_oos = {s: load_funding_csv(DATA_CRYPTO_AUDIT / f"funding_{s}.csv") for s in OOS6}

    btc1d_m = agg_utc_1d(bars_main["BTCUSDT"])
    coins_m = {40: {s: CleanCoinData(s, b, btc1d_m, 40) for s, b in bars_main.items()}}
    atrp_m = build_clean_btc_atrp_map(bars_main["BTCUSDT"])

    btc1d_o = agg_utc_1d(bars_oos["BTCUSDT"])
    coins_o = {40: {s: CleanCoinData(s, b, btc1d_o, 40) for s, b in bars_oos.items()}}
    atrp_o = build_clean_btc_atrp_map(bars_oos["BTCUSDT"])

    ms_2018 = int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    def cfg_cr_s2(code: str, **kw: Any) -> CleanCryptoCfg:
        p = dict(code=code, risk_pct=0.0143, fee_side=0.0005, sl_slip=0.0020, dd_throttle=True, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, short_risk_mult=0.85, dc_be_r=0.0)
        p.update(kw)
        return CleanCryptoCfg(**p)

    def cfg_cr_ef(code: str, **kw: Any) -> CleanCryptoCfg:
        p = dict(code=code, risk_pct=0.0143, fee_side=0.0005, sl_slip=0.0020, dd_throttle=True, btc_atr_high_thr=0.0, short_risk_mult=1.0, dc_be_r=0.0)
        p.update(kw)
        return CleanCryptoCfg(**p)

    cr_runs: Dict[str, Any] = {
        "CR_A96_MAIN_20BP": run_clean_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr_s2("CR_A96_MAIN_20BP")),
        "CR_EF_MAIN_20BP": run_clean_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr_ef("CR_EF_MAIN_20BP")),
        "CR_A96_MAIN_30BP": run_clean_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr_s2("CR_A96_MAIN_30BP", sl_slip=0.0030)),
        "CR_A96_MAIN_40BP": run_clean_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr_s2("CR_A96_MAIN_40BP", sl_slip=0.0040)),
        "CR_EF_MAIN_40BP": run_clean_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr_ef("CR_EF_MAIN_40BP", sl_slip=0.0040)),
        "CR_A96_MAIN_2XFEE": run_clean_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr_s2("CR_A96_MAIN_2XFEE", fee_side=0.0010)),
        "CR_A96_STEADY115_MAIN": run_clean_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr_s2("CR_A96_STEADY115_MAIN", risk_pct=0.0115)),
        "CR_A96_OOS18_20BP": run_clean_crypto(coins_o, atrp_o, fund_oos, ms_2018, ms_2021, cfg_cr_s2("CR_A96_OOS18_20BP")),
        "CR_EF_OOS18_20BP": run_clean_crypto(coins_o, atrp_o, fund_oos, ms_2018, ms_2021, cfg_cr_ef("CR_EF_OOS18_20BP")),
        "CR_A96_OOS18_40BP": run_clean_crypto(coins_o, atrp_o, fund_oos, ms_2018, ms_2021, cfg_cr_s2("CR_A96_OOS18_40BP", sl_slip=0.0040)),
        "CR_A96_STEADY115_OOS18": run_clean_crypto(coins_o, atrp_o, fund_oos, ms_2018, ms_2021, cfg_cr_s2("CR_A96_STEADY115_OOS18", risk_pct=0.0115)),
        "CR_BTC_BH_MAIN": run_btc_bh(bars_main["BTCUSDT"], ms_2021, ms_2027),
        "CR_BTC_BH_OOS18": run_btc_bh(bars_oos["BTCUSDT"], ms_2018, ms_2021),
    }
    cr_main_noh1 = run_clean_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr_s2("CR_A96_NOH1", dd_throttle=False))

    # ── 3. 跨赛道 65/35 + H5b 联合（严格 t-1 滞后闲置生息，对比 Q4_NEW34 / PIT_TOP30 / OLD34）──
    u_q4 = us_runs["US_A96_Q4_10Y"]
    u_q4_ef = us_runs["US_EF_Q4_10Y"]
    u_q4_str = us_runs["US_A96_Q4_STRESS_10Y"]
    u_pit = us_runs["US_A96_PIT30_10Y"]
    u_pit_ef = us_runs["US_EF_PIT30_10Y"]
    u_old = us_runs["US_A96_OLD34_10Y"]

    c_m = cr_runs["CR_A96_MAIN_20BP"]
    c_m_ef = cr_runs["CR_EF_MAIN_20BP"]
    c_m_str = cr_runs["CR_A96_MAIN_40BP"]
    c_m_st = cr_runs["CR_A96_STEADY115_MAIN"]

    joint_5y = {
        "J5_A96_Q4_NOYIELD": run_clean_joint(u_q4["_dates"], u_q4["_eq"], u_q4["_idle_frac"], c_m["_dates"], c_m["_eq"], c_m["_free_frac"], "2021-01-01", add_yield=False, fix_lagged_idle_yield=True),
        "J5_A96_Q4_YIELD": run_clean_joint(u_q4["_dates"], u_q4["_eq"], u_q4["_idle_frac"], c_m["_dates"], c_m["_eq"], c_m["_free_frac"], "2021-01-01", add_yield=True, fix_lagged_idle_yield=True),
        "J5_EF_Q4_NOYIELD": run_clean_joint(u_q4_ef["_dates"], u_q4_ef["_eq"], u_q4_ef["_idle_frac"], c_m_ef["_dates"], c_m_ef["_eq"], c_m_ef["_free_frac"], "2021-01-01", add_yield=False, fix_lagged_idle_yield=True),
        "J5_A96_Q4_STRESS": run_clean_joint(u_q4_str["_dates"], u_q4_str["_eq"], u_q4_str["_idle_frac"], c_m_str["_dates"], c_m_str["_eq"], c_m_str["_free_frac"], "2021-01-01", add_yield=False, fix_lagged_idle_yield=True),
        "J5_A96_Q4_STEADY115": run_clean_joint(u_q4["_dates"], u_q4["_eq"], u_q4["_idle_frac"], c_m_st["_dates"], c_m_st["_eq"], c_m_st["_free_frac"], "2021-01-01", add_yield=False, fix_lagged_idle_yield=True),
        "J5_A96_PIT30_NOYIELD": run_clean_joint(u_pit["_dates"], u_pit["_eq"], u_pit["_idle_frac"], c_m["_dates"], c_m["_eq"], c_m["_free_frac"], "2021-01-01", add_yield=False, fix_lagged_idle_yield=True),
        "J5_A96_PIT30_YIELD": run_clean_joint(u_pit["_dates"], u_pit["_eq"], u_pit["_idle_frac"], c_m["_dates"], c_m["_eq"], c_m["_free_frac"], "2021-01-01", add_yield=True, fix_lagged_idle_yield=True),
        "J5_EF_PIT30_NOYIELD": run_clean_joint(u_pit_ef["_dates"], u_pit_ef["_eq"], u_pit_ef["_idle_frac"], c_m_ef["_dates"], c_m_ef["_eq"], c_m_ef["_free_frac"], "2021-01-01", add_yield=False, fix_lagged_idle_yield=True),
        "J5_A96_OLD34_NOYIELD": run_clean_joint(u_old["_dates"], u_old["_eq"], u_old["_idle_frac"], c_m["_dates"], c_m["_eq"], c_m["_free_frac"], "2021-01-01", add_yield=False, fix_lagged_idle_yield=True),
    }

    sp_d, sp_eq, sp_fr = clean_splice_crypto(cr_runs["CR_A96_OOS18_20BP"], cr_runs["CR_A96_MAIN_20BP"])
    sp_d_ef, sp_eq_ef, sp_fr_ef = clean_splice_crypto(cr_runs["CR_EF_OOS18_20BP"], cr_runs["CR_EF_MAIN_20BP"])
    sp_d_str, sp_eq_str, sp_fr_str = clean_splice_crypto(cr_runs["CR_A96_OOS18_40BP"], cr_runs["CR_A96_MAIN_40BP"])

    joint_8y = {
        "J8_A96_Q4_NOYIELD": run_clean_joint(u_q4["_dates"], u_q4["_eq"], u_q4["_idle_frac"], sp_d, sp_eq, sp_fr, "2018-01-01", add_yield=False, fix_lagged_idle_yield=True),
        "J8_A96_Q4_YIELD": run_clean_joint(u_q4["_dates"], u_q4["_eq"], u_q4["_idle_frac"], sp_d, sp_eq, sp_fr, "2018-01-01", add_yield=True, fix_lagged_idle_yield=True),
        "J8_EF_Q4_NOYIELD": run_clean_joint(u_q4_ef["_dates"], u_q4_ef["_eq"], u_q4_ef["_idle_frac"], sp_d_ef, sp_eq_ef, sp_fr_ef, "2018-01-01", add_yield=False, fix_lagged_idle_yield=True),
        "J8_A96_Q4_STRESS": run_clean_joint(u_q4_str["_dates"], u_q4_str["_eq"], u_q4_str["_idle_frac"], sp_d_str, sp_eq_str, sp_fr_str, "2018-01-01", add_yield=False, fix_lagged_idle_yield=True),
        "J8_A96_PIT30_NOYIELD": run_clean_joint(u_pit["_dates"], u_pit["_eq"], u_pit["_idle_frac"], sp_d, sp_eq, sp_fr, "2018-01-01", add_yield=False, fix_lagged_idle_yield=True),
        "J8_A96_PIT30_YIELD": run_clean_joint(u_pit["_dates"], u_pit["_eq"], u_pit["_idle_frac"], sp_d, sp_eq, sp_fr, "2018-01-01", add_yield=True, fix_lagged_idle_yield=True),
        "J8_EF_PIT30_NOYIELD": run_clean_joint(u_pit_ef["_dates"], u_pit_ef["_eq"], u_pit_ef["_idle_frac"], sp_d_ef, sp_eq_ef, sp_fr_ef, "2018-01-01", add_yield=False, fix_lagged_idle_yield=True),
    }

    # ── 4. 2,000 次真正耦合 H1+H5b 动态块抽样（彻底无双重 H1 失真）──
    pair_q4 = run_clean_joint(us_q4_noh1["_dates"], us_q4_noh1["_eq"], us_q4_noh1["_idle_frac"], cr_main_noh1["_dates"], cr_main_noh1["_eq"], cr_main_noh1["_free_frac"], "2021-01-01", rebalance_mode="NONE", add_yield=False, fix_lagged_idle_yield=True)["_paired"]
    pair_pit = run_clean_joint(us_pit_noh1["_dates"], us_pit_noh1["_eq"], us_pit_noh1["_idle_frac"], cr_main_noh1["_dates"], cr_main_noh1["_eq"], cr_main_noh1["_free_frac"], "2021-01-01", rebalance_mode="NONE", add_yield=False, fix_lagged_idle_yield=True)["_paired"]

    coupled_boot = {
        "BOOT_Q4_A96_5Y": coupled_bootstrap_with_breakers(pair_q4, runs=2000, seed=20261213),
        "BOOT_PIT30_A96_5Y": coupled_bootstrap_with_breakers(pair_pit, runs=2000, seed=20261214),
    }

    # ── 5. 强制零未来函数断言 ──
    for k, v in us_runs.items():
        assert v.get("lookahead_violations", 0) == 0, f"US lookahead in {k}"
    for k, v in cr_runs.items():
        assert v.get("lookahead_violations", 0) == 0, f"Crypto lookahead in {k}"

    out = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "version_tag": "a96ebae",
        "elapsed_sec": round(time.time() - t0, 2),
        "pool_counts": {
            "q4_new34": len(q4_new34),
            "old34": len(old34),
            "legacy2000": len(legacy_only),
            "crashed19": len(crashed_only),
            "indep34": len(indep34),
            "true_crashmix_q4": len(true_crashmix_q4),
            "true_hyb27_q4": len(true_hyb27_q4),
            "pit_broad_non_etf": len(pit_broad),
        },
        "us": {k: strip_priv(v) for k, v in us_runs.items()},
        "crypto": {k: strip_priv(v) for k, v in cr_runs.items()},
        "joint_5y": {k: strip_priv(v) for k, v in joint_5y.items()},
        "joint_8y": {k: strip_priv(v) for k, v in joint_8y.items()},
        "coupled_boot": coupled_boot,
    }
    out_path = ROOT / "backtest" / "results_deployed_a96ebae_master.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "status": "OK",
        "elapsed_sec": out["elapsed_sec"],
        "pool_counts": out["pool_counts"],
        "us_q4_10y": {k: out["us"]["US_A96_Q4_10Y"][k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades")},
        "us_pit_10y": {k: out["us"]["US_A96_PIT30_10Y"][k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades")},
        "us_pit_27y": {k: out["us"]["US_A96_PIT30_27Y"][k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades")},
        "cr_main_20bp": {k: out["crypto"]["CR_A96_MAIN_20BP"][k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades")},
        "cr_main_40bp": {k: out["crypto"]["CR_A96_MAIN_40BP"][k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades")},
        "j5_q4": {k: out["joint_5y"]["J5_A96_Q4_NOYIELD"][k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe", "maxuw_months")},
        "j5_q4_yield": {k: out["joint_5y"]["J5_A96_Q4_YIELD"][k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe", "maxuw_months")},
        "j5_pit30": {k: out["joint_5y"]["J5_A96_PIT30_NOYIELD"][k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe", "maxuw_months")},
        "j8_pit30": {k: out["joint_8y"]["J8_A96_PIT30_NOYIELD"][k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe", "maxuw_months")},
        "boot_q4": coupled_boot["BOOT_Q4_A96_5Y"],
        "boot_pit30": coupled_boot["BOOT_PIT30_A96_5Y"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
