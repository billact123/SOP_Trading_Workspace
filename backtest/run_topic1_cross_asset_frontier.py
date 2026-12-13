"""课题一深度回测研究：跨赛道资金配比、调仓带宽与第三类低相关独立资产前沿。

严格遵守工作区洁净室与零未来函数纪律：
1. 直接复用 backtest/audit_2adb957_cleanroom/cleanroom_core.py 核心引擎，全部单腿断言 lookahead_violations == 0；
2. 对第三类资产 200 日均线顺势策略执行物理截断测试，断言截断前后重叠日期净值误差严格为 0.0；
3. 内置与 results_deployed_a96ebae_master.json 现网 65/35 基准的同源校验断言；
4. 输出完整机器可读结果至 backtest/results_topic1_cross_asset_frontier.json。
"""
from __future__ import annotations

import csv
import json
import math
import random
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
    agg_utc_1d,
    build_clean_btc_atrp_map,
    build_clean_spy_r63,
    build_clean_us_macro,
    clean_splice_crypto,
    load_all_clean_us_data,
    load_crypto_4h_csv,
    load_funding_csv,
    run_clean_crypto,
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


def load_daily_asset_csv(path: Path, max_date: Optional[str] = None) -> Tuple[List[str], List[float]]:
    """读取日线 CSV（优先使用 adjclose 复权收盘价，否则使用 close），按日期升序去重。"""
    rows: Dict[str, float] = {}
    with path.open("r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            ot_ms = int(float(r["open_time"]))
            d_str = datetime.fromtimestamp(ot_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
            if max_date and d_str > max_date:
                continue
            val_str = r.get("adjclose") or r.get("close")
            if not val_str:
                continue
            px = float(val_str)
            if px > 0:
                rows[d_str] = px
    dates = sorted(rows.keys())
    closes = [rows[d] for d in dates]
    return dates, closes


def build_third_asset_curve(
    path: Path,
    mode: str = "BH",  # "BH" | "SMA200"
    cash_apr: float = 0.04,
    switch_fee_side: float = 0.0005,
    max_date: Optional[str] = None,
) -> Dict[str, Any]:
    """构建第三类独立资产（黄金/美债）每日净值曲线（严格因果，无任何未来数据）。"""
    dates, closes = load_daily_asset_csv(path, max_date=max_date)
    if len(dates) < 210:
        return {}
    eq: List[float] = [10000.0]
    in_asset = True if mode == "BH" else False
    idle_fracs: List[float] = [0.0 if in_asset else 1.0]

    for i in range(1, len(dates)):
        # 严格只使用截至昨日 (i-1) 的信息决定今日 (i) 的持仓状态
        prev_in = in_asset
        if mode == "SMA200":
            if i - 1 >= 199:
                sma200 = sum(closes[i - 200 : i]) / 200.0
                target_in = closes[i - 1] > sma200
            else:
                target_in = False
        else:
            target_in = True

        fee_mult = 1.0
        if target_in != prev_in:
            # 切换当日支付单边交易+滑点成本
            fee_mult = 1.0 - switch_fee_side
        in_asset = target_in

        if in_asset:
            r = (closes[i] / closes[i - 1] - 1.0)
            eq.append(eq[-1] * fee_mult * max(0.01, 1.0 + r))
            idle_fracs.append(0.0)
        else:
            # 持有美元现金，按日计入保守生息
            r_cash = cash_apr / 365.25
            eq.append(eq[-1] * fee_mult * (1.0 + r_cash))
            idle_fracs.append(1.0)

    res = summarize_curve(dates, eq, bars_per_year=252.0)
    res["_dates"] = dates
    res["_eq"] = eq
    res["_idle"] = idle_fracs
    return res


def run_multi_asset_portfolio(
    legs: List[Dict[str, Any]],
    start_date: str,
    end_date: Optional[str] = None,
    rebalance_mode: str = "BAND",  # "BAND" | "NONE" | "SEMIANNUAL"
    drift_band: float = 0.08,
    max_transfer_pct: float = 0.15,
    transfer_fee: float = 0.0005,
    add_yield: bool = False,
    us_earn_apr: float = 0.04,
    cr_earn_apr: float = 0.045,
) -> Dict[str, Any]:
    """通用多资产（2腿/3腿/4腿）联合组合模拟器。

    legs 每项结构:
      {
        "name": "us" | "cr" | "gold" | "tlt" | "ief",
        "weight": float,
        "dates": List[str],
        "eq": List[float],
        "idle": List[float],  # 仅美股/加密生效；第三类资产本身已包含策略/现金状态
      }
    """
    active_legs = [lg for lg in legs if lg["weight"] > 1e-9]
    w_sum = sum(lg["weight"] for lg in active_legs)
    assert abs(w_sum - 1.0) < 1e-6, f"权重之和必须为 1.0，实际为 {w_sum}"

    maps: List[Dict[str, Tuple[float, float]]] = []
    for lg in active_legs:
        m: Dict[str, Tuple[float, float]] = {}
        ds = lg["dates"]
        eqs = lg["eq"]
        idles = lg.get("idle") or [0.0] * len(ds)
        for i, d in enumerate(ds):
            if d >= start_date and (end_date is None or d <= end_date):
                m[d] = (eqs[i], idles[i])
        maps.append(m)

    all_days = sorted(set().union(*[set(m.keys()) for m in maps]))
    first_both = next((d for d in all_days if all(d in m for m in maps)), None)
    if not first_both:
        return {}
    # 若指定 end_date 则截断至 end_date；未指定时与 cleanroom_core.run_clean_joint 保持完全一致
    all_days = [d for d in all_days if d >= first_both and (end_date is None or d <= end_date)]

    vals = [10000.0 * lg["weight"] for lg in active_legs]
    prev_state = [m[first_both] for m in maps]

    out_dates: List[str] = [first_both]
    out_eq: List[float] = [10000.0]
    paired_rows: List[Tuple[str, List[float]]] = []
    rebal_count = 0
    last_semi_tag = f"{first_both[:4]}-{'H1' if int(first_both[5:7]) <= 6 else 'H2'}"

    for d in all_days[1:]:
        rets: List[float] = []
        for idx, lg in enumerate(active_legs):
            prev_eq, prev_idle = prev_state[idx]
            r = 0.0
            if d in maps[idx]:
                cur_eq, cur_idle = maps[idx][d]
                r = (cur_eq / prev_eq - 1.0) if prev_eq > 0 else 0.0
                prev_state[idx] = (cur_eq, cur_idle)
            # 严格使用 t-1 期末闲置比例计入当日生息
            if add_yield:
                if lg["name"] == "us":
                    r += (us_earn_apr / 365.25) * prev_idle
                elif lg["name"] == "cr":
                    r += (cr_earn_apr / 365.25) * (0.85 * prev_idle)
            rets.append(r)
            vals[idx] *= max(0.01, 1.0 + r)

        paired_rows.append((d, rets))
        tot = sum(vals)

        do_rebal = False
        if tot > 1e-6:
            if rebalance_mode == "BAND":
                if len(active_legs) == 2:
                    # 两腿完全对齐 cleanroom_core.run_clean_joint: abs(w1 - target1) >= drift_band
                    w_cr = vals[1] / tot
                    if abs(w_cr - active_legs[1]["weight"]) >= drift_band:
                        do_rebal = True
                else:
                    # 多腿：任一腿权重偏离其目标权重 >= drift_band 即触发再平衡
                    for idx, lg in enumerate(active_legs):
                        if abs(vals[idx] / tot - lg["weight"]) >= drift_band:
                            do_rebal = True
                            break
            elif rebalance_mode == "SEMIANNUAL":
                cur_tag = f"{d[:4]}-{'H1' if int(d[5:7]) <= 6 else 'H2'}"
                if cur_tag != last_semi_tag:
                    do_rebal = True
                    last_semi_tag = cur_tag

        if do_rebal:
            if len(active_legs) == 2:
                diff_c = vals[1] - tot * active_legs[1]["weight"]
                amt = min(abs(diff_c), tot * max_transfer_pct)
                if amt >= 10.0:
                    fee = amt * transfer_fee
                    if diff_c > 0:
                        vals[1] -= amt
                        vals[0] += (amt - fee)
                    else:
                        vals[0] -= amt
                        vals[1] += (amt - fee)
                    rebal_count += 1
            else:
                # 多腿再平衡：从超配腿按比例向低配腿划转，总单次划转额不超过总净值 max_transfer_pct
                diffs = [vals[idx] - tot * lg["weight"] for idx, lg in enumerate(active_legs)]
                surplus = sum(df for df in diffs if df > 0)
                deficit = sum(-df for df in diffs if df < 0)
                gross_move = min(surplus, deficit, tot * max_transfer_pct)
                if gross_move >= 10.0 and surplus > 1e-6 and deficit > 1e-6:
                    for idx, df in enumerate(diffs):
                        if df > 0:
                            vals[idx] -= gross_move * (df / surplus)
                        elif df < 0:
                            amt_in = gross_move * ((-df) / deficit)
                            vals[idx] += amt_in * (1.0 - transfer_fee)
                    rebal_count += 1
            tot = sum(vals)

        out_dates.append(d)
        out_eq.append(tot)

    res = summarize_curve(out_dates, out_eq, bars_per_year=365.25)
    res["rebal_count"] = rebal_count
    res["end_date"] = out_dates[-1]
    res["_dates"] = out_dates
    res["_eq"] = out_eq
    res["_paired"] = paired_rows
    return res


def coupled_multi_bootstrap(
    paired_noh1: List[Tuple[str, List[float]]],
    leg_names: List[str],
    weights: List[float],
    drift_band: float = 0.08,
    max_transfer_pct: float = 0.15,
    transfer_fee: float = 0.0005,
    block_days: int = 30,
    horizon_days: int = 1825,
    runs: int = 2000,
    seed: int = 20261213,
) -> Dict[str, Any]:
    """真正耦合多资产 5 年 30 天块抽样压力测试（美股/加密独立维护各自 H1 自动减速与熔断）。"""
    rnd = random.Random(seed)
    n = len(paired_noh1)
    yrs = horizon_days / 365.25
    us_idx = leg_names.index("us") if "us" in leg_names else -1
    cr_idx = leg_names.index("cr") if "cr" in leg_names else -1

    dds: List[float] = []
    cagrs: List[float] = []
    rebals: List[int] = []
    maxu_list: List[float] = []
    maxc_list: List[float] = []
    max_uws_m: List[float] = []
    us_trip = cr_trip = any_trip = 0

    for _ in range(runs):
        seq: List[Tuple[str, List[float]]] = []
        while len(seq) < horizon_days:
            k = rnd.randrange(0, max(1, n - block_days))
            seq.extend(paired_noh1[k : k + block_days])

        vals = list(weights)
        us_nav = us_pk = 1.0
        cr_nav = cr_pk = 1.0
        tot_pk = 1.0
        max_dd = 0.0
        max_u = max_c = 0.0
        rb_cnt = 0
        uw_days = 0
        max_uw_days = 0

        for _, raw_rets in seq[:horizon_days]:
            rets = list(raw_rets)
            if us_idx >= 0:
                dd_u = (us_pk - us_nav) / us_pk if us_pk > 0 else 0.0
                um = 0.35 if dd_u >= 0.22 else (0.65 if dd_u >= 0.15 else 1.0)
                rets[us_idx] *= um
                us_nav *= max(0.01, 1.0 + rets[us_idx])
                if us_nav > us_pk:
                    us_pk = us_nav
                du = (us_pk - us_nav) / us_pk * 100.0
                if du > max_u:
                    max_u = du

            if cr_idx >= 0:
                dd_c = (cr_pk - cr_nav) / cr_pk if cr_pk > 0 else 0.0
                cm = 0.35 if dd_c >= 0.28 else (0.65 if dd_c >= 0.18 else 1.0)
                rets[cr_idx] *= cm
                cr_nav *= max(0.01, 1.0 + rets[cr_idx])
                if cr_nav > cr_pk:
                    cr_pk = cr_nav
                dc = (cr_pk - cr_nav) / cr_pk * 100.0
                if dc > max_c:
                    max_c = dc

            for idx, r in enumerate(rets):
                vals[idx] *= max(0.01, 1.0 + r)

            tot = sum(vals)
            if tot > 1e-9:
                if len(weights) == 2:
                    if abs(vals[1] / tot - weights[1]) >= drift_band:
                        diff_c = vals[1] - tot * weights[1]
                        amt = min(abs(diff_c), tot * max_transfer_pct)
                        fee = amt * transfer_fee
                        if diff_c > 0:
                            vals[1] -= amt
                            vals[0] += (amt - fee)
                        else:
                            vals[0] -= amt
                            vals[1] += (amt - fee)
                        rb_cnt += 1
                        tot = sum(vals)
                else:
                    if any(abs(vals[i] / tot - weights[i]) >= drift_band for i in range(len(weights))):
                        diffs = [vals[i] - tot * weights[i] for i in range(len(weights))]
                        surplus = sum(df for df in diffs if df > 0)
                        deficit = sum(-df for df in diffs if df < 0)
                        gross = min(surplus, deficit, tot * max_transfer_pct)
                        if surplus > 1e-9 and deficit > 1e-9 and gross > 0:
                            for i, df in enumerate(diffs):
                                if df > 0:
                                    vals[i] -= gross * (df / surplus)
                                elif df < 0:
                                    vals[i] += gross * ((-df) / deficit) * (1.0 - transfer_fee)
                            rb_cnt += 1
                            tot = sum(vals)

            if tot >= tot_pk:
                tot_pk = tot
                uw_days = 0
            else:
                uw_days += 1
                if uw_days > max_uw_days:
                    max_uw_days = uw_days
                dd = (tot_pk - tot) / tot_pk
                if dd > max_dd:
                    max_dd = dd

        dds.append(max_dd * 100.0)
        cagrs.append((tot ** (1.0 / yrs) - 1.0) * 100.0)
        rebals.append(rb_cnt)
        maxu_list.append(max_u)
        maxc_list.append(max_c)
        max_uws_m.append(max_uw_days / 30.4375)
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
    max_uws_m.sort()
    return {
        "runs": runs,
        "med_cagr_pct": round(cagrs[runs // 2], 2),
        "p10_cagr_pct": round(cagrs[int(0.10 * runs)], 2),
        "p50_dd_pct": round(dds[runs // 2], 2),
        "p95_dd_pct": round(dds[int(0.95 * runs)], 2),
        "p99_dd_pct": round(dds[int(0.99 * runs)], 2),
        "p95_uw_months": round(max_uws_m[int(0.95 * runs)], 1),
        "us_trip_35_pct": round(us_trip / runs * 100.0, 2),
        "cr_trip_40_pct": round(cr_trip / runs * 100.0, 2),
        "any_trip_pct": round(any_trip / runs * 100.0, 2),
        "avg_rebals_5y": round(sum(rebals) / runs, 1),
    }


def calc_corr_matrix(
    us_res: Dict[str, Any],
    cr_res: Dict[str, Any],
    third_map: Dict[str, Dict[str, Any]],
    start_date: str = "2021-01-01",
) -> Dict[str, Any]:
    """计算各资产日收益率相关系数矩阵，以及 2022 熊市与 2020-03 危机期表现。"""
    series: Dict[str, Dict[str, float]] = {}

    def to_ret_map(res: Dict[str, Any]) -> Dict[str, float]:
        ds = res["_dates"]
        eq = res["_eq"]
        out: Dict[str, float] = {}
        for i in range(1, len(ds)):
            if ds[i] >= start_date and eq[i - 1] > 0:
                out[ds[i]] = eq[i] / eq[i - 1] - 1.0
        return out

    series["美股策略"] = to_ret_map(us_res)
    series["加密策略"] = to_ret_map(cr_res)
    for nm, obj in third_map.items():
        if obj:
            series[nm] = to_ret_map(obj)

    names = list(series.keys())
    matrix: Dict[str, Dict[str, float]] = {n: {} for n in names}
    for i, a in enumerate(names):
        for j, b in enumerate(names):
            if i == j:
                matrix[a][b] = 1.0
                continue
            common = sorted(set(series[a].keys()) & set(series[b].keys()))
            if len(common) < 30:
                matrix[a][b] = 0.0
                continue
            xs = [series[a][d] for d in common]
            ys = [series[b][d] for d in common]
            mx = sum(xs) / len(xs)
            my = sum(ys) / len(ys)
            num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
            den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
            matrix[a][b] = round(num / den, 4) if den > 1e-12 else 0.0

    # 2022 股币双熊期（2022-01-01 ~ 2022-12-31）各单腿收益
    y2022_ret: Dict[str, float] = {}
    for nm, rmap in series.items():
        v = 1.0
        for d, r in sorted(rmap.items()):
            if "2022-01-01" <= d <= "2022-12-31":
                v *= (1.0 + r)
        y2022_ret[nm] = round((v - 1.0) * 100.0, 2)

    return {"corr_2021_plus": matrix, "ret_2022_bear_pct": y2022_ret}


def main() -> None:
    t0 = time.time()
    all_us = load_all_clean_us_data()
    qqq = all_us["QQQUSDT"]
    spy = all_us["SPYUSDT"]
    vix = all_us["VIX"]
    regimes, sh_map = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)

    q4_new34 = [all_us[sym] for sym in Q4_NEW34_SYMS if sym in all_us]
    pit_broad = [
        s for sym, s in all_us.items()
        if sym not in ("QQQUSDT", "SPYUSDT", "VIX") and s.cat not in ("macro", "etf_pos", "etf_inv", "gold")
    ]

    def cfg_us_s2(code: str, **kw: Any) -> CleanUsCfg:
        p = dict(code=code, risk_pct=0.015, fee_side=0.0005, dd_throttle=True, sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD")
        p.update(kw)
        return CleanUsCfg(**p)

    us_q4 = run_clean_us(q4_new34, qqq, regimes, sh_map, spy63, cfg_us_s2("US_Q4"), "2017-01-01", "2026-12-31")
    us_pit = run_clean_us(pit_broad, qqq, regimes, sh_map, spy63, cfg_us_s2("US_PIT", pit_mode="PIT_TOP30_DV_ANNUAL"), "2017-01-01", "2026-12-31")
    us_q4_noh1 = run_clean_us(q4_new34, qqq, regimes, sh_map, spy63, cfg_us_s2("US_Q4_NOH1", dd_throttle=False), "2017-01-01", "2026-12-31")
    us_pit_noh1 = run_clean_us(pit_broad, qqq, regimes, sh_map, spy63, cfg_us_s2("US_PIT_NOH1", dd_throttle=False, pit_mode="PIT_TOP30_DV_ANNUAL"), "2017-01-01", "2026-12-31")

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

    cr_main = run_clean_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr_s2("CR_MAIN_20BP"))
    cr_oos = run_clean_crypto(coins_o, atrp_o, fund_oos, ms_2018, ms_2021, cfg_cr_s2("CR_OOS_20BP"))
    cr_main_noh1 = run_clean_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr_s2("CR_MAIN_NOH1", dd_throttle=False))

    sp_d, sp_eq, sp_fr = clean_splice_crypto(cr_oos, cr_main)

    # 强制单腿零未来函数断言
    for nm, obj in (("us_q4", us_q4), ("us_pit", us_pit), ("cr_main", cr_main), ("cr_oos", cr_oos)):
        assert obj.get("lookahead_violations", 0) == 0, f"Lookahead violation in {nm}"

    # ── 第三类独立资产加载与零偷看未来截断断言 ──
    gold_path = ROOT / "backtest" / "data" / "us_v2_expand" / "gold_XAUUSDT_1d.csv"
    tlt_path = ROOT / "backtest" / "data" / "tbill_etf" / "TLT_1d.csv"
    ief_path = ROOT / "backtest" / "data" / "tbill_etf" / "IEF_1d.csv"

    gold_bh = build_third_asset_curve(gold_path, mode="BH")
    gold_sma = build_third_asset_curve(gold_path, mode="SMA200", cash_apr=0.04, switch_fee_side=0.0005)
    tlt_bh = build_third_asset_curve(tlt_path, mode="BH") if tlt_path.exists() else {}
    tlt_sma = build_third_asset_curve(tlt_path, mode="SMA200", cash_apr=0.04, switch_fee_side=0.0005) if tlt_path.exists() else {}
    ief_bh = build_third_asset_curve(ief_path, mode="BH") if ief_path.exists() else {}

    # 物理截断防偷看未来检验（截断至 2022-06-30 与 2024-06-30）
    for cut in ("2022-06-30", "2024-06-30"):
        g_cut = build_third_asset_curve(gold_path, mode="SMA200", cash_apr=0.04, switch_fee_side=0.0005, max_date=cut)
        for i, d in enumerate(g_cut["_dates"]):
            assert abs(g_cut["_eq"][i] - gold_sma["_eq"][i]) < 1e-12, f"Gold SMA200 lookahead at {d}"
        if tlt_sma:
            t_cut = build_third_asset_curve(tlt_path, mode="SMA200", cash_apr=0.04, switch_fee_side=0.0005, max_date=cut)
            for i, d in enumerate(t_cut["_dates"]):
                assert abs(t_cut["_eq"][i] - tlt_sma["_eq"][i]) < 1e-12, f"TLT SMA200 lookahead at {d}"

    # ── 同源校验：必须与 results_deployed_a96ebae_master.json 中 65/35 高度一致 ──
    leg_us_q4 = {"name": "us", "weight": 0.65, "dates": us_q4["_dates"], "eq": us_q4["_eq"], "idle": us_q4["_idle_frac"]}
    leg_cr_5y = {"name": "cr", "weight": 0.35, "dates": cr_main["_dates"], "eq": cr_main["_eq"], "idle": cr_main["_free_frac"]}
    baseline_chk = run_multi_asset_portfolio([leg_us_q4, leg_cr_5y], "2021-01-01", rebalance_mode="BAND", drift_band=0.08, add_yield=False)
    master_path = ROOT / "backtest" / "results_deployed_a96ebae_master.json"
    if master_path.exists():
        master = json.loads(master_path.read_text(encoding="utf-8"))
        m_j5 = master["joint_5y"]["J5_A96_Q4_NOYIELD"]
        assert abs(baseline_chk["cagr_pct"] - m_j5["cagr_pct"]) < 0.05, f"CAGR mismatch: {baseline_chk['cagr_pct']} vs {m_j5['cagr_pct']}"
        assert abs(baseline_chk["maxdd_pct"] - m_j5["maxdd_pct"]) < 0.05, f"MaxDD mismatch: {baseline_chk['maxdd_pct']} vs {m_j5['maxdd_pct']}"

    # ── 通用助手：同时在 5.9年(Q4_34, PIT_30) 与 8.9年(Q4_34, PIT_30) 运行 ──
    def eval_config(
        code: str,
        w_us: float,
        w_cr: float,
        third_items: List[Tuple[str, float, Dict[str, Any]]],  # [(name, weight, curve_obj), ...]
        rebal_mode: str = "BAND",
        drift_band: float = 0.08,
        add_yield: bool = False,
        end_date_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        out: Dict[str, Any] = {"code": code, "w_us": w_us, "w_cr": w_cr, "third": [(n, w) for n, w, _ in third_items], "rebal_mode": rebal_mode, "drift_band": drift_band}
        for tag, u_obj, s_date, c_ds, c_eq, c_fr in (
            ("5y_q4", us_q4, "2021-01-01", cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"]),
            ("5y_pit", us_pit, "2021-01-01", cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"]),
            ("8y_q4", us_q4, "2018-01-01", sp_d, sp_eq, sp_fr),
            ("8y_pit", us_pit, "2018-01-01", sp_d, sp_eq, sp_fr),
        ):
            legs = [
                {"name": "us", "weight": w_us, "dates": u_obj["_dates"], "eq": u_obj["_eq"], "idle": u_obj["_idle_frac"]},
                {"name": "cr", "weight": w_cr, "dates": c_ds, "eq": c_eq, "idle": c_fr},
            ]
            for nm, wt, obj in third_items:
                legs.append({"name": nm, "weight": wt, "dates": obj["_dates"], "eq": obj["_eq"], "idle": obj["_idle"]})
            r = run_multi_asset_portfolio(legs, s_date, end_date=end_date_override, rebalance_mode=rebal_mode, drift_band=drift_band, add_yield=add_yield)
            out[tag] = strip_priv(r)
        return out

    # ── 实验 A：双赛道美股/加密配比梯度（偏离 8% 调仓，纯交易 + 含保守生息）──
    exp_a_ratios = [(0.80, 0.20), (0.75, 0.25), (0.70, 0.30), (0.65, 0.35), (0.60, 0.40), (0.55, 0.45), (0.50, 0.50)]
    exp_a_noyield = [eval_config(f"R_{int(wu*100)}_{int(wc*100)}", wu, wc, [], "BAND", 0.08, False) for wu, wc in exp_a_ratios]
    exp_a_yield = [eval_config(f"RY_{int(wu*100)}_{int(wc*100)}", wu, wc, [], "BAND", 0.08, True) for wu, wc in exp_a_ratios]

    # ── 实验 B：65/35 跨赛道调仓带宽梯度 ──
    exp_b_bands = [
        ("NONE", "NONE", 0.0),
        ("BAND_05", "BAND", 0.05),
        ("BAND_08", "BAND", 0.08),
        ("BAND_12", "BAND", 0.12),
        ("BAND_15", "BAND", 0.15),
        ("SEMIANNUAL", "SEMIANNUAL", 0.0),
    ]
    exp_b = [eval_config(code, 0.65, 0.35, [], rm, db, False) for code, rm, db in exp_b_bands]

    # ── 实验 C：引入第三类低相关独立资产（统一对齐共同末日 2026-11-30 以便与 65/35 基准公平对比）──
    common_end = gold_bh["_dates"][-1]
    exp_c_base_aligned = eval_config("BASE_65_35_ALIGNED", 0.65, 0.35, [], "BAND", 0.08, False, end_date_override=common_end)
    exp_c_base_aligned_y = eval_config("BASE_65_35_ALIGNED_Y", 0.65, 0.35, [], "BAND", 0.08, True, end_date_override=common_end)

    third_triples = [(0.60, 0.30, 0.10), (0.55, 0.30, 0.15), (0.55, 0.25, 0.20), (0.50, 0.35, 0.15), (0.50, 0.30, 0.20)]
    exp_c_gold_bh = [eval_config(f"GOLD_BH_{int(wu*100)}_{int(wc*100)}_{int(wt*100)}", wu, wc, [("gold_bh", wt, gold_bh)], "BAND", 0.08, False, end_date_override=common_end) for wu, wc, wt in third_triples]
    exp_c_gold_sma = [eval_config(f"GOLD_SMA_{int(wu*100)}_{int(wc*100)}_{int(wt*100)}", wu, wc, [("gold_sma", wt, gold_sma)], "BAND", 0.08, False, end_date_override=common_end) for wu, wc, wt in third_triples]
    exp_c_gold_sma_y = [eval_config(f"GOLD_SMA_Y_{int(wu*100)}_{int(wc*100)}_{int(wt*100)}", wu, wc, [("gold_sma", wt, gold_sma)], "BAND", 0.08, True, end_date_override=common_end) for wu, wc, wt in third_triples]

    exp_c_bonds: List[Dict[str, Any]] = []
    if tlt_bh:
        exp_c_bonds.append(eval_config("TLT_BH_60_30_10", 0.60, 0.30, [("tlt_bh", 0.10, tlt_bh)], "BAND", 0.08, False, end_date_override=common_end))
        exp_c_bonds.append(eval_config("TLT_BH_55_30_15", 0.55, 0.30, [("tlt_bh", 0.15, tlt_bh)], "BAND", 0.08, False, end_date_override=common_end))
        exp_c_bonds.append(eval_config("TLT_SMA_55_30_15", 0.55, 0.30, [("tlt_sma", 0.15, tlt_sma)], "BAND", 0.08, False, end_date_override=common_end))
        exp_c_bonds.append(eval_config("MIX_55_25_10G_10T", 0.55, 0.25, [("gold_sma", 0.10, gold_sma), ("tlt_sma", 0.10, tlt_sma)], "BAND", 0.08, False, end_date_override=common_end))
    if ief_bh:
        exp_c_bonds.append(eval_config("IEF_BH_55_30_15", 0.55, 0.30, [("ief_bh", 0.15, ief_bh)], "BAND", 0.08, False, end_date_override=common_end))

    # ── 相关系数与 2022 熊市对照 ──
    corr_info = calc_corr_matrix(
        us_q4,
        cr_main,
        {
            "黄金长持": gold_bh,
            "黄金200日均线顺势": gold_sma,
            "长期美债TLT": tlt_bh,
            "长期美债200日顺势": tlt_sma,
            "中期美债IEF": ief_bh,
        },
        start_date="2021-01-01",
    )

    # ── 实验 D：2,000 次 5 年联动随机切块压力模拟（使用无 H1 原始日收益 + 路径内动态 H1）──
    boot_cases = [
        ("BOOT_70_30_Q4", us_q4_noh1, [("us", 0.70, None), ("cr", 0.30, None)]),
        ("BOOT_65_35_Q4", us_q4_noh1, [("us", 0.65, None), ("cr", 0.35, None)]),
        ("BOOT_60_40_Q4", us_q4_noh1, [("us", 0.60, None), ("cr", 0.40, None)]),
        ("BOOT_55_30_15_GOLD_BH", us_q4_noh1, [("us", 0.55, None), ("cr", 0.30, None), ("gold_bh", 0.15, gold_bh)]),
        ("BOOT_55_30_15_GOLD_SMA", us_q4_noh1, [("us", 0.55, None), ("cr", 0.30, None), ("gold_sma", 0.15, gold_sma)]),
        ("BOOT_60_30_10_GOLD_SMA", us_q4_noh1, [("us", 0.60, None), ("cr", 0.30, None), ("gold_sma", 0.10, gold_sma)]),
        ("BOOT_65_35_PIT", us_pit_noh1, [("us", 0.65, None), ("cr", 0.35, None)]),
        ("BOOT_55_30_15_GOLD_SMA_PIT", us_pit_noh1, [("us", 0.55, None), ("cr", 0.30, None), ("gold_sma", 0.15, gold_sma)]),
    ]
    exp_d: Dict[str, Any] = {}
    for bcode, u_nh, leg_specs in boot_cases:
        legs: List[Dict[str, Any]] = []
        for nm, wt, obj in leg_specs:
            if nm == "us":
                legs.append({"name": "us", "weight": wt, "dates": u_nh["_dates"], "eq": u_nh["_eq"], "idle": u_nh["_idle_frac"]})
            elif nm == "cr":
                legs.append({"name": "cr", "weight": wt, "dates": cr_main_noh1["_dates"], "eq": cr_main_noh1["_eq"], "idle": cr_main_noh1["_free_frac"]})
            else:
                legs.append({"name": nm, "weight": wt, "dates": obj["_dates"], "eq": obj["_eq"], "idle": obj["_idle"]})
        sim = run_multi_asset_portfolio(legs, "2021-01-01", end_date=common_end, rebalance_mode="NONE", add_yield=False)
        exp_d[bcode] = coupled_multi_bootstrap(
            sim["_paired"],
            [x[0] for x in leg_specs],
            [x[1] for x in leg_specs],
            drift_band=0.08,
            runs=2000,
            seed=20261213,
        )

    out = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "elapsed_sec": round(time.time() - t0, 2),
        "common_end_date": common_end,
        "lookahead_check": "ALL_ZERO_VIOLATIONS_PASSED",
        "baseline_sync_check": strip_priv(baseline_chk),
        "third_asset_standalone": {
            "gold_bh_5y": strip_priv(summarize_curve([d for d in gold_bh["_dates"] if "2021-01-01" <= d <= common_end], [gold_bh["_eq"][i] for i, d in enumerate(gold_bh["_dates"]) if "2021-01-01" <= d <= common_end], 252.0)),
            "gold_sma_5y": strip_priv(summarize_curve([d for d in gold_sma["_dates"] if "2021-01-01" <= d <= common_end], [gold_sma["_eq"][i] for i, d in enumerate(gold_sma["_dates"]) if "2021-01-01" <= d <= common_end], 252.0)),
            "tlt_bh_5y": strip_priv(summarize_curve([d for d in tlt_bh["_dates"] if "2021-01-01" <= d <= common_end], [tlt_bh["_eq"][i] for i, d in enumerate(tlt_bh["_dates"]) if "2021-01-01" <= d <= common_end], 252.0)) if tlt_bh else {},
            "tlt_sma_5y": strip_priv(summarize_curve([d for d in tlt_sma["_dates"] if "2021-01-01" <= d <= common_end], [tlt_sma["_eq"][i] for i, d in enumerate(tlt_sma["_dates"]) if "2021-01-01" <= d <= common_end], 252.0)) if tlt_sma else {},
            "ief_bh_5y": strip_priv(summarize_curve([d for d in ief_bh["_dates"] if "2021-01-01" <= d <= common_end], [ief_bh["_eq"][i] for i, d in enumerate(ief_bh["_dates"]) if "2021-01-01" <= d <= common_end], 252.0)) if ief_bh else {},
        },
        "corr_and_2022": corr_info,
        "exp_a_ratios_noyield": exp_a_noyield,
        "exp_a_ratios_yield": exp_a_yield,
        "exp_b_bands": exp_b,
        "exp_c_base_aligned": exp_c_base_aligned,
        "exp_c_base_aligned_yield": exp_c_base_aligned_y,
        "exp_c_gold_bh": exp_c_gold_bh,
        "exp_c_gold_sma": exp_c_gold_sma,
        "exp_c_gold_sma_yield": exp_c_gold_sma_y,
        "exp_c_bonds": exp_c_bonds,
        "exp_d_bootstrap": exp_d,
    }
    out_path = ROOT / "backtest" / "results_topic1_cross_asset_frontier.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "status": "OK",
        "elapsed_sec": out["elapsed_sec"],
        "common_end_date": common_end,
        "baseline_sync_5y_q4": {"cagr": baseline_chk["cagr_pct"], "maxdd": baseline_chk["maxdd_pct"]},
        "corr_and_2022": corr_info,
        "exp_d_bootstrap": exp_d,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
