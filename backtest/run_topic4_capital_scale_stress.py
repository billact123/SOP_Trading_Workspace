"""课题四收官研究：双线真实滑点与 2 万–50 万美元不同资金规模压力测试。

严格遵守洁净室与零未来函数纪律：
1. 复用 cleanroom_core.py 现网引擎与 topic1/topic2 已验证无前瞻逻辑；
2. 覆盖 5 档资金体量（2万 / 5万 / 10万 / 25万 / 50万美元），美股真实带入各档美股子账号本金与单边最低 $0.17 底费；
3. 覆盖 7 套核心配比与风险架构（含 65/35、50/50、35/65 配合 1.43%/1.15%/1.00% 加密风险及 55/30/15 黄金）；
4. 输出 2,000 次 5 年联动块抽样下的中位年化、九成五最坏回撤、跌超 25% 概率及任一子账号撞熔断概率。
"""
from __future__ import annotations

import json
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
CR_DIR = ROOT / "backtest" / "audit_2adb957_cleanroom"
BT_DIR = ROOT / "backtest"
for p in (str(CR_DIR), str(BT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from cleanroom_core import (  # noqa: E402
    CORE6,
    DATA_CRYPTO_4H,
    DATA_CRYPTO_AUDIT,
    CleanCoinData,
    CleanCryptoCfg,
    CleanUsCfg,
    agg_utc_1d,
    build_clean_btc_atrp_map,
    build_clean_spy_r63,
    build_clean_us_macro,
    load_all_clean_us_data,
    load_crypto_4h_csv,
    load_funding_csv,
    run_clean_us,
    summarize_curve,
)
from run_topic1_cross_asset_frontier import (  # noqa: E402
    Q4_NEW34_SYMS,
    build_third_asset_curve,
    run_multi_asset_portfolio,
)
from run_topic2_crypto_frontier import run_topic2_crypto  # noqa: E402


def strip_priv(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if not k.startswith("_")}


def scale_bootstrap(
    paired_noh1: List[Tuple[str, List[float]]],
    leg_names: List[str],
    weights: List[float],
    runs: int = 2000,
    seed: int = 20261213,
) -> Dict[str, Any]:
    """2,000 次 5 年联动块抽样，专门统计跌超 25% 概率、九成五最坏回撤与撞熔断概率。"""
    rnd = random.Random(seed)
    n = len(paired_noh1)
    yrs = 1825 / 365.25
    us_idx = leg_names.index("us") if "us" in leg_names else -1
    cr_idx = leg_names.index("cr") if "cr" in leg_names else -1

    dds: List[float] = []
    cagrs: List[float] = []
    dd25_cnt = 0
    us_trip = cr_trip = any_trip = 0

    for _ in range(runs):
        seq: List[Tuple[str, List[float]]] = []
        while len(seq) < 1825:
            k = rnd.randrange(0, max(1, n - 30))
            seq.extend(paired_noh1[k : k + 30])

        vals = list(weights)
        us_nav = us_pk = 1.0
        cr_nav = cr_pk = 1.0
        tot_pk = 1.0
        max_dd = max_u = max_c = 0.0

        for _, raw_rets in seq[:1825]:
            rets = list(raw_rets)
            if us_idx >= 0:
                dd_u = (us_pk - us_nav) / us_pk if us_pk > 0 else 0.0
                um = 0.35 if dd_u >= 0.22 else (0.65 if dd_u >= 0.15 else 1.0)
                rets[us_idx] *= um
                us_nav *= max(0.01, 1.0 + rets[us_idx])
                if us_nav > us_pk:
                    us_pk = us_nav
                max_u = max(max_u, (us_pk - us_nav) / us_pk * 100.0)
            if cr_idx >= 0:
                dd_c = (cr_pk - cr_nav) / cr_pk if cr_pk > 0 else 0.0
                cm = 0.35 if dd_c >= 0.28 else (0.65 if dd_c >= 0.18 else 1.0)
                rets[cr_idx] *= cm
                cr_nav *= max(0.01, 1.0 + rets[cr_idx])
                if cr_nav > cr_pk:
                    cr_pk = cr_nav
                max_c = max(max_c, (cr_pk - cr_nav) / cr_pk * 100.0)

            for idx, r in enumerate(rets):
                vals[idx] *= max(0.01, 1.0 + r)

            tot = sum(vals)
            if tot > 1e-9:
                if len(weights) == 2:
                    if abs(vals[1] / tot - weights[1]) >= 0.08:
                        diff_c = vals[1] - tot * weights[1]
                        amt = min(abs(diff_c), tot * 0.15)
                        fee = amt * 0.0005
                        if diff_c > 0:
                            vals[1] -= amt
                            vals[0] += (amt - fee)
                        else:
                            vals[0] -= amt
                            vals[1] += (amt - fee)
                        tot = sum(vals)
                else:
                    if any(abs(vals[i] / tot - weights[i]) >= 0.08 for i in range(len(weights))):
                        diffs = [vals[i] - tot * weights[i] for i in range(len(weights))]
                        surplus = sum(df for df in diffs if df > 0)
                        deficit = sum(-df for df in diffs if df < 0)
                        gross = min(surplus, deficit, tot * 0.15)
                        if surplus > 1e-9 and deficit > 1e-9 and gross > 0:
                            for i, df in enumerate(diffs):
                                if df > 0:
                                    vals[i] -= gross * (df / surplus)
                                elif df < 0:
                                    vals[i] += gross * ((-df) / deficit) * (1.0 - 0.0005)
                            tot = sum(vals)

            if tot > tot_pk:
                tot_pk = tot
            max_dd = max(max_dd, (tot_pk - tot) / tot_pk * 100.0)

        dds.append(max_dd)
        cagrs.append((tot ** (1.0 / yrs) - 1.0) * 100.0)
        if max_dd >= 25.0:
            dd25_cnt += 1
        ut = max_u >= 35.0
        ct = max_c >= 40.0
        if ut:
            us_trip += 1
        if ct:
            cr_trip += 1
        if ut or ct:
            any_trip += 1

    dds.sort()
    cagrs.sort()
    return {
        "med_cagr_pct": round(cagrs[runs // 2], 2),
        "p50_dd_pct": round(dds[runs // 2], 2),
        "p95_dd_pct": round(dds[int(0.95 * runs)], 2),
        "p_dd_over_25_pct": round(dd25_cnt / runs * 100.0, 2),
        "any_trip_pct": round(any_trip / runs * 100.0, 2),
        "us_trip_pct": round(us_trip / runs * 100.0, 2),
        "cr_trip_pct": round(cr_trip / runs * 100.0, 2),
    }


def main() -> None:
    t0 = time.time()
    all_us = load_all_clean_us_data()
    qqq, spy, vix = all_us["QQQUSDT"], all_us["SPYUSDT"], all_us["VIX"]
    regimes, sh_map = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)
    q4_new34 = [all_us[sym] for sym in Q4_NEW34_SYMS if sym in all_us]

    bars_main = {s: load_crypto_4h_csv(DATA_CRYPTO_4H / f"crypto_{s}_4h.csv") for s in CORE6}
    fund_main = {s: load_funding_csv(DATA_CRYPTO_AUDIT / f"funding_{s}.csv") for s in CORE6}
    btc1d_m = agg_utc_1d(bars_main["BTCUSDT"])
    coins_m = {40: {s: CleanCoinData(s, b, btc1d_m, 40) for s, b in bars_main.items()}}
    atrp_m = build_clean_btc_atrp_map(bars_main["BTCUSDT"])

    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    gold_path = ROOT / "backtest" / "data" / "us_v2_expand" / "gold_XAUUSDT_1d.csv"
    gold_bh = build_third_asset_curve(gold_path, mode="BH")
    common_end = gold_bh["_dates"][-1]

    # ── 5 档资金规模与透明滑点假设 ──
    # 注：按美股约 50% 配比折算最低 $0.17 底费对 10,000 基准的等效值（0.17 * 10000 / us_capital）
    tiers = [
        {"tier": "2万美元（起步试跑）", "cap_usd": 20000, "us_slip_bp": 2, "cr_ent_bp": 3, "cr_sl_bp": 20},
        {"tier": "5万美元（成长主力）", "cap_usd": 50000, "us_slip_bp": 3, "cr_ent_bp": 5, "cr_sl_bp": 25},
        {"tier": "10万美元（标准主力）", "cap_usd": 100000, "us_slip_bp": 5, "cr_ent_bp": 8, "cr_sl_bp": 30},
        {"tier": "25万美元（中大资金）", "cap_usd": 250000, "us_slip_bp": 10, "cr_ent_bp": 12, "cr_sl_bp": 35},
        {"tier": "50万美元（超大资金）", "cap_usd": 500000, "us_slip_bp": 15, "cr_ent_bp": 16, "cr_sl_bp": 45},
    ]

    # ── 7 套组合架构 ──
    configs = [
        ("65/35_现网标准(加密1.43%)", 0.65, 0.35, 0.0, 0.0143),
        ("65/35_现网稳健(加密1.15%)", 0.65, 0.35, 0.0, 0.0115),
        ("50/50_均衡进取(加密1.43%)", 0.50, 0.50, 0.0, 0.0143),
        ("50/50_均衡稳健(加密1.15%)", 0.50, 0.50, 0.0, 0.0115),
        ("35/65_高加密激进(加密1.43%)", 0.35, 0.65, 0.0, 0.0143),
        ("35/65_高加密护盾(加密1.00%)", 0.35, 0.65, 0.0, 0.0100),
        ("55/30/15_黄金压舱(加密1.15%)", 0.55, 0.30, 0.15, 0.0115),
    ]

    results: List[Dict[str, Any]] = []
    cr_cache: Dict[Tuple[int, int, float, bool], Dict[str, Any]] = {}
    us_cache: Dict[Tuple[int, float, bool], Dict[str, Any]] = {}

    for tr in tiers:
        us_slip = tr["us_slip_bp"] * 1e-4
        cr_ent = tr["cr_ent_bp"] * 1e-4
        cr_sl = tr["cr_sl_bp"] * 1e-4
        tier_rows: List[Dict[str, Any]] = []

        for cname, wu, wc, wg, cr_risk in configs:
            # 折算美股子账号真实资金对应的等效 $0.17 底费
            us_real_usd = max(1000.0, tr["cap_usd"] * wu)
            eq_min_fee = 0.17 * (10000.0 / us_real_usd)

            ukey_h1 = (tr["us_slip_bp"], round(eq_min_fee, 4), True)
            ukey_nh = (tr["us_slip_bp"], round(eq_min_fee, 4), False)
            if ukey_h1 not in us_cache:
                us_cache[ukey_h1] = run_clean_us(q4_new34, qqq, regimes, sh_map, spy63, CleanUsCfg(code="U_H1", risk_pct=0.015, fee_side=0.0005, min_leg_fee_usd=eq_min_fee, slip_side=us_slip, dd_throttle=True, sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD"), "2017-01-01", "2026-12-31")
                us_cache[ukey_nh] = run_clean_us(q4_new34, qqq, regimes, sh_map, spy63, CleanUsCfg(code="U_NH", risk_pct=0.015, fee_side=0.0005, min_leg_fee_usd=eq_min_fee, slip_side=us_slip, dd_throttle=False, sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD"), "2017-01-01", "2026-12-31")
            u_h1 = us_cache[ukey_h1]
            u_nh = us_cache[ukey_nh]

            ckey_h1 = (tr["cr_ent_bp"], tr["cr_sl_bp"], cr_risk, True)
            ckey_nh = (tr["cr_ent_bp"], tr["cr_sl_bp"], cr_risk, False)
            if ckey_h1 not in cr_cache:
                cr_cache[ckey_h1] = run_topic2_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, CleanCryptoCfg(code="C_H1", risk_pct=cr_risk, fee_side=0.0005, sl_slip=cr_sl, dd_throttle=True, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, short_risk_mult=0.85), entry_slip=cr_ent)
                cr_cache[ckey_nh] = run_topic2_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, CleanCryptoCfg(code="C_NH", risk_pct=cr_risk, fee_side=0.0005, sl_slip=cr_sl, dd_throttle=False, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, short_risk_mult=0.85), entry_slip=cr_ent)
            c_h1 = cr_cache[ckey_h1]
            c_nh = cr_cache[ckey_nh]

            legs_h1 = [
                {"name": "us", "weight": wu, "dates": u_h1["_dates"], "eq": u_h1["_eq"], "idle": u_h1["_idle_frac"]},
                {"name": "cr", "weight": wc, "dates": c_h1["_dates"], "eq": c_h1["_eq"], "idle": c_h1["_free_frac"]},
            ]
            legs_nh = [
                {"name": "us", "weight": wu, "dates": u_nh["_dates"], "eq": u_nh["_eq"], "idle": u_nh["_idle_frac"]},
                {"name": "cr", "weight": wc, "dates": c_nh["_dates"], "eq": c_nh["_eq"], "idle": c_nh["_free_frac"]},
            ]
            end_ovr = common_end if wg > 0 else None
            if wg > 0:
                legs_h1.append({"name": "gold", "weight": wg, "dates": gold_bh["_dates"], "eq": gold_bh["_eq"], "idle": gold_bh["_idle"]})
                legs_nh.append({"name": "gold", "weight": wg, "dates": gold_bh["_dates"], "eq": gold_bh["_eq"], "idle": gold_bh["_idle"]})

            j5_pure = run_multi_asset_portfolio(legs_h1, "2021-01-01", end_date=end_ovr, rebalance_mode="BAND", drift_band=0.08, add_yield=False)
            j5_yield = run_multi_asset_portfolio(legs_h1, "2021-01-01", end_date=end_ovr, rebalance_mode="BAND", drift_band=0.08, add_yield=True)
            j5_nh = run_multi_asset_portfolio(legs_nh, "2021-01-01", end_date=end_ovr, rebalance_mode="NONE", add_yield=False)
            boot = scale_bootstrap(j5_nh["_paired"], [lg["name"] for lg in legs_nh], [lg["weight"] for lg in legs_nh], runs=2000, seed=20261213)

            tier_rows.append({
                "config": cname,
                "pure_5y": strip_priv(j5_pure),
                "yield_5y": strip_priv(j5_yield),
                "boot_5y": boot,
            })

        results.append({"tier_info": tr, "rows": tier_rows})

    out = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "elapsed_sec": round(time.time() - t0, 2),
        "tiers": results,
    }
    (ROOT / "backtest" / "results_topic4_capital_scale_stress.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "OK", "elapsed_sec": out["elapsed_sec"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
