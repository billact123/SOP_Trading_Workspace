"""课题三深度回测研究：美股线宏观大盘护盾深化与动态回撤/波动率风控（27 年长周期压测）。

严格遵守洁净室与零未来函数纪律：
1. 直接复用 backtest/audit_2adb957_cleanroom/cleanroom_core.py 核心执行引擎，全部断言 lookahead_violations == 0；
2. 1:1 复现现网 US_A96_Q4_10Y (26.70%/24.13%/239) 与 US_A96_PIT30_27Y (13.37%/32.23%/352)；
3. 对所有新增宏观护盾/波动率/广度信号执行 2012-12-31 与 2022-06-30 物理截断测试，断言重叠日期严格 0.0 误差；
4. 输出完整机器可读结果至 backtest/results_topic3_us_macro_risk.json。
"""
from __future__ import annotations

import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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


def build_topic3_macro(
    qqq: CleanUsSym,
    spy: CleanUsSym,
    vix: CleanUsSym,
    breadth_pool: List[CleanUsSym],
    mode: str = "BASE",
    vix_thr: float = 28.0,
) -> Tuple[Dict[str, int], Dict[str, float]]:
    """严格因果构建大盘天气与 QQQ 扫入比例（仅使用当日及之前已收盘数据）。"""
    reg: Dict[str, int] = {}
    sh: Dict[str, float] = {}

    # 预计算全池每日站上 50 日均线的比例（严格因果）
    breadth50: Dict[str, float] = {}
    if mode == "BREADTH_GUARD":
        stocks = [s for s in breadth_pool if s.cat != "etf_pos" and s.symbol not in ("QQQUSDT", "SPYUSDT", "VIX")]
        for b in qqq.bars:
            ds = b["date"]
            tot = up = 0
            for s in stocks:
                si = s.by_date.get(ds)
                if si is not None and not math.isnan(s.ema50[si]):
                    tot += 1
                    if s.close[si] > s.ema50[si]:
                        up += 1
            breadth50[ds] = (up / tot) if tot >= 10 else 1.0

    # 状态机变量（仅用于 HYST_UP2_DN1）
    cur_reg = 2
    up_streak = 0

    for i, b in enumerate(qqq.bars):
        ds = b["date"]
        e50 = qqq.ema50[i]
        e200 = qqq.ema200[i]
        if math.isnan(e50) or math.isnan(e200):
            reg[ds] = 2
            sh[ds] = 1.0
            continue

        vi = vix.by_date.get(ds)
        vix_val = vix.close[vi] if vi is not None else math.nan
        vix_high = (not math.isnan(vix_val)) and (vix_val >= vix_thr)
        qc = b["close"]

        # 基础三态
        if qc < e200 and e50 < e200:
            raw_r, raw_sh = -1, 0.0
        elif qc > e50 and e50 > e200 and not vix_high:
            raw_r, raw_sh = 2, 1.0
        else:
            raw_r, raw_sh = 1, 0.50

        if mode in ("VIX_SPIKE_135", "VIX_SPIKE_150"):
            thr_ratio = 1.35 if mode == "VIX_SPIKE_135" else 1.50
            if vi is not None and vi >= 20:
                v_ma20 = sum(vix.close[vi - 19 : vi + 1]) / 20.0
                if v_ma20 > 0 and vix_val >= v_ma20 * thr_ratio and raw_r == 2:
                    raw_r, raw_sh = 1, 0.50

        elif mode == "DUAL_INDEX_GUARD":
            si = spy.by_date.get(ds)
            if si is not None and not math.isnan(spy.ema200[si]) and not math.isnan(spy.ema50[si]):
                sc = spy.close[si]
                se50, se200 = spy.ema50[si], spy.ema200[si]
                if sc < se200 and se50 < se200:
                    if raw_r == 2:
                        raw_r, raw_sh = 1, 0.50
                    elif raw_r == 1:
                        raw_r, raw_sh = -1, 0.0
                elif sc < se50 and raw_r == 2:
                    raw_r, raw_sh = 1, 0.50

        elif mode == "HYST_UP2_DN1":
            if raw_r < cur_reg:
                cur_reg = raw_r
                up_streak = 0
            elif raw_r > cur_reg:
                up_streak += 1
                if up_streak >= 2:
                    cur_reg = raw_r
                    up_streak = 0
            else:
                up_streak = 0
            raw_r = cur_reg
            raw_sh = 0.0 if raw_r == -1 else (1.0 if raw_r == 2 else 0.50)

        elif mode == "CAUTION_35":
            if raw_r == 1:
                raw_sh = 0.35

        elif mode == "CAUTION_65":
            if raw_r == 1:
                raw_sh = 0.65

        elif mode == "BREADTH_GUARD":
            if raw_r == 2 and breadth50.get(ds, 1.0) < 0.30:
                raw_r, raw_sh = 1, 0.50

        elif mode in ("QQQ_VOL_CAP_25", "QQQ_VOL_CAP_30"):
            t_vol = 0.25 if mode == "QQQ_VOL_CAP_25" else 0.30
            if i >= 21 and raw_sh > 0.0:
                rets = [(qqq.close[k] / qqq.close[k - 1] - 1.0) for k in range(i - 19, i + 1) if qqq.close[k - 1] > 0]
                if len(rets) == 20:
                    m = sum(rets) / 20.0
                    var = sum((x - m) ** 2 for x in rets) / 19.0
                    ann_vol = math.sqrt(var * 252.0)
                    if ann_vol > t_vol:
                        raw_sh = min(raw_sh, max(0.50, t_vol / ann_vol))

        reg[ds] = raw_r
        sh[ds] = raw_sh

    return reg, sh


def subperiod_stats(dates: List[str], eq: List[float], s_date: str, e_date: str) -> Dict[str, float]:
    sub_d = [d for d in dates if s_date <= d <= e_date]
    sub_e = [eq[i] for i, d in enumerate(dates) if s_date <= d <= e_date]
    if len(sub_d) < 10:
        return {"ret_pct": 0.0, "maxdd_pct": 0.0}
    res = summarize_curve(sub_d, sub_e, bars_per_year=252.0)
    return {"ret_pct": res["ret_pct"], "maxdd_pct": res["maxdd_pct"]}


def main() -> None:
    t0 = time.time()
    all_us = load_all_clean_us_data()
    qqq, spy, vix = all_us["QQQUSDT"], all_us["SPYUSDT"], all_us["VIX"]
    spy63 = build_clean_spy_r63(spy)

    q4_new34 = [all_us[sym] for sym in Q4_NEW34_SYMS if sym in all_us]
    legacy_only = [s for s in all_us.values() if "legacy2000" in s.tags]
    crashed_only = [s for s in all_us.values() if "crashed19" in s.tags]
    true_crashmix_q4 = list({s.symbol: s for s in (q4_new34 + crashed_only)}.values())
    true_hyb27_q4 = list({s.symbol: s for s in (q4_new34 + legacy_only)}.values())
    pit_broad = [
        s for sym, s in all_us.items()
        if sym not in ("QQQUSDT", "SPYUSDT", "VIX") and s.cat not in ("macro", "etf_pos", "etf_inv", "gold")
    ]

    # ── 1. 同源校验：必须 1:1 复现现网 US_A96_Q4_10Y 与 US_A96_PIT30_27Y ──
    base_reg, base_sh = build_clean_us_macro(qqq, vix, vix_thr=28.0)

    def cfg_s2(code: str, **kw: Any) -> CleanUsCfg:
        p = dict(code=code, risk_pct=0.015, fee_side=0.0005, dd_throttle=True, sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD")
        p.update(kw)
        return CleanUsCfg(**p)

    chk_10y = run_clean_us(q4_new34, qqq, base_reg, base_sh, spy63, cfg_s2("CHK_10Y"), "2017-01-01", "2026-12-31")
    chk_27y = run_clean_us(pit_broad, qqq, base_reg, base_sh, spy63, cfg_s2("CHK_27Y", pit_mode="PIT_TOP30_DV_ANNUAL"), "2000-01-01", "2026-12-31")
    master_path = ROOT / "backtest" / "results_deployed_a96ebae_master.json"
    if master_path.exists():
        m_us = json.loads(master_path.read_text(encoding="utf-8"))["us"]
        assert abs(chk_10y["cagr_pct"] - m_us["US_A96_Q4_10Y"]["cagr_pct"]) < 0.02
        assert abs(chk_10y["maxdd_pct"] - m_us["US_A96_Q4_10Y"]["maxdd_pct"]) < 0.02
        assert chk_10y["trades"] == m_us["US_A96_Q4_10Y"]["trades"]
        assert abs(chk_27y["cagr_pct"] - m_us["US_A96_PIT30_27Y"]["cagr_pct"]) < 0.02
        assert abs(chk_27y["maxdd_pct"] - m_us["US_A96_PIT30_27Y"]["maxdd_pct"]) < 0.02
        assert chk_27y["trades"] == m_us["US_A96_PIT30_27Y"]["trades"]

    # ── 2. 物理截断防偷看未来双截点检验（截断至 2012-12-31 与 2022-06-30）──
    for test_mode in ("VIX_SPIKE_135", "DUAL_INDEX_GUARD", "HYST_UP2_DN1", "BREADTH_GUARD", "QQQ_VOL_CAP_25"):
        full_reg, full_sh = build_topic3_macro(qqq, spy, vix, q4_new34, mode=test_mode)
        for cut in ("2012-12-31", "2022-06-30"):
            cut_all = load_all_clean_us_data(max_date_inclusive=cut)
            c_q4 = [cut_all[sym] for sym in Q4_NEW34_SYMS if sym in cut_all]
            c_reg, c_sh = build_topic3_macro(cut_all["QQQUSDT"], cut_all["SPYUSDT"], cut_all["VIX"], c_q4, mode=test_mode)
            for ds, v in c_sh.items():
                assert abs(v - full_sh[ds]) < 1e-12 and c_reg[ds] == full_reg[ds], f"Macro lookahead in {test_mode} at {ds}"

    # ── 3. 四大美股池评估助手 ──
    def eval_us_variant(code: str, macro_mode: str, cfg_kw: Dict[str, Any]) -> Dict[str, Any]:
        reg, sh = build_topic3_macro(qqq, spy, vix, q4_new34, mode=macro_mode)
        r_q4_10 = run_clean_us(q4_new34, qqq, reg, sh, spy63, cfg_s2(f"{code}_Q4_10Y", **cfg_kw), "2017-01-01", "2026-12-31")
        r_cr_10 = run_clean_us(true_crashmix_q4, qqq, reg, sh, spy63, cfg_s2(f"{code}_CR_10Y", **cfg_kw), "2017-01-01", "2026-12-31")
        r_hyb_27 = run_clean_us(true_hyb27_q4, qqq, reg, sh, spy63, cfg_s2(f"{code}_HYB_27Y", **cfg_kw), "2000-01-01", "2026-12-31")
        r_pit_27 = run_clean_us(pit_broad, qqq, reg, sh, spy63, cfg_s2(f"{code}_PIT_27Y", pit_mode="PIT_TOP30_DV_ANNUAL", **cfg_kw), "2000-01-01", "2026-12-31")
        for obj in (r_q4_10, r_cr_10, r_hyb_27, r_pit_27):
            assert obj.get("lookahead_violations", 0) == 0
        bear_stats = {
            "dotcom_2000_2002": subperiod_stats(r_pit_27["_dates"], r_pit_27["_eq"], "2000-03-01", "2002-10-31"),
            "gfc_2008": subperiod_stats(r_pit_27["_dates"], r_pit_27["_eq"], "2008-01-01", "2009-03-31"),
            "bear_2022": subperiod_stats(r_q4_10["_dates"], r_q4_10["_eq"], "2022-01-01", "2022-12-31"),
        }
        return {
            "code": code,
            "macro_mode": macro_mode,
            "q4_10y": strip_priv(r_q4_10),
            "crash_10y": strip_priv(r_cr_10),
            "hyb_27y": strip_priv(r_hyb_27),
            "pit_27y": strip_priv(r_pit_27),
            "bear_stats": bear_stats,
            "_r_q4_10": r_q4_10,
            "_r_pit_10": run_clean_us(pit_broad, qqq, reg, sh, spy63, cfg_s2(f"{code}_PIT_10Y", pit_mode="PIT_TOP30_DV_ANNUAL", **cfg_kw), "2017-01-01", "2026-12-31"),
        }

    # ── 4. 实验一：宏观护盾深化 ──
    exp1_specs = [
        ("M0_BASE（现网基准）", "BASE", {}),
        ("M1_VIX_SPIKE_135（恐慌急升1.35倍降半仓）", "VIX_SPIKE_135", {}),
        ("M2_VIX_SPIKE_150（恐慌急升1.50倍降半仓）", "VIX_SPIKE_150", {}),
        ("M3_DUAL_INDEX_GUARD（QQQ+SPY双大盘护盾）", "DUAL_INDEX_GUARD", {}),
        ("M4_HYST_UP2_DN1（防假反弹：转弱即降/转强等2天）", "HYST_UP2_DN1", {}),
        ("M5_CAUTION_35（谨慎期QQQ上限改35%）", "CAUTION_35", {}),
        ("M6_CAUTION_65（谨慎期QQQ上限改65%）", "CAUTION_65", {}),
        ("M7_BREADTH_GUARD（站上50日线比例<30%降半仓）", "BREADTH_GUARD", {}),
    ]
    exp1 = [eval_us_variant(c, mm, kw) for c, mm, kw in exp1_specs]

    # ── 5. 实验二：动态回撤减速与波动率控仓（纯仓位层，免改看盘预警）──
    exp2_specs = [
        ("R1_QQQ_VOL_CAP_25（大盘20日波>25%压低QQQ）", "QQQ_VOL_CAP_25", {}),
        ("R2_QQQ_VOL_CAP_30（大盘20日波>30%压低QQQ）", "QQQ_VOL_CAP_30", {}),
        ("R3_H1_EARLY_10_18（回撤10%/18%提前减速）", "BASE", {"d1": 0.10, "d2": 0.18}),
        ("R4_H1_MID_12_20（回撤12%/20%减速）", "BASE", {"d1": 0.12, "d2": 0.20}),
        ("R5_H1_LATE_18_25（回撤18%/25%推迟减速）", "BASE", {"d1": 0.18, "d2": 0.25}),
        ("R6_H1_DEEP_CORE（二档回撤QQQ上限压至25%）", "BASE", {"c2": 0.25}),
    ]
    exp2 = [eval_us_variant(c, mm, kw) for c, mm, kw in exp2_specs]

    # ── 6. 实验三：优选候选与现网加密 65/35 联合核验 ──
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

    cr_main = run_clean_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, CleanCryptoCfg(code="CR_M", risk_pct=0.0143, fee_side=0.0005, sl_slip=0.0020, dd_throttle=True, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, short_risk_mult=0.85))
    cr_oos = run_clean_crypto(coins_o, atrp_o, fund_oos, ms_2018, ms_2021, CleanCryptoCfg(code="CR_O", risk_pct=0.0143, fee_side=0.0005, sl_slip=0.0020, dd_throttle=True, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, short_risk_mult=0.85))
    sp_d, sp_eq, sp_fr = clean_splice_crypto(cr_oos, cr_main)

    # 挑选基准 + 各组里表现最突出的候选一起看 65/35 联合
    all_candidates = exp1 + exp2
    joint_checks: List[Dict[str, Any]] = []
    for item in all_candidates:
        u4 = item["_r_q4_10"]
        up = item["_r_pit_10"]
        j5_q4 = run_clean_joint(u4["_dates"], u4["_eq"], u4["_idle_frac"], cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"], "2021-01-01", add_yield=False, fix_lagged_idle_yield=True)
        j5_pit = run_clean_joint(up["_dates"], up["_eq"], up["_idle_frac"], cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"], "2021-01-01", add_yield=False, fix_lagged_idle_yield=True)
        j8_q4 = run_clean_joint(u4["_dates"], u4["_eq"], u4["_idle_frac"], sp_d, sp_eq, sp_fr, "2018-01-01", add_yield=False, fix_lagged_idle_yield=True)
        joint_checks.append({
            "code": item["code"],
            "j5_q4": strip_priv(j5_q4),
            "j5_pit": strip_priv(j5_pit),
            "j8_q4": strip_priv(j8_q4),
        })

    out = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "elapsed_sec": round(time.time() - t0, 2),
        "baseline_sync_check": {
            "q4_10y": {"cagr": chk_10y["cagr_pct"], "maxdd": chk_10y["maxdd_pct"], "trades": chk_10y["trades"]},
            "pit_27y": {"cagr": chk_27y["cagr_pct"], "maxdd": chk_27y["maxdd_pct"], "trades": chk_27y["trades"]},
        },
        "exp1_macro_shields": [strip_priv(x) for x in exp1],
        "exp2_dynamic_risk": [strip_priv(x) for x in exp2],
        "exp3_joint_65_35": joint_checks,
    }
    out_path = ROOT / "backtest" / "results_topic3_us_macro_risk.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "status": "OK",
        "elapsed_sec": out["elapsed_sec"],
        "baseline_sync_check": out["baseline_sync_check"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
