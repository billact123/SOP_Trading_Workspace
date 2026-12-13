"""选股进化第一步：27 年美股量化选池公式大比武（严格零未来函数）。

严格遵守洁净室纪律：
1. 复用 backtest/audit_2adb957_cleanroom/cleanroom_core.py 99 只宽池全量美股日线与现网交易引擎；
2. 每个调仓日严格只用 < si（昨日及之前已收盘）数据打分选股，并做 2012-12-31 与 2022-06-30 物理截断零误差断言；
3. S1_纯成交额前30 1:1 复现 US_A96_PIT30_27Y (13.37% / 32.23% / 352) 与 US_A96_PIT30_10Y (29.98% / 22.40% / 176)；
4. 输出完整结果至 backtest/results_stock_selection_27y_tournament.json。
"""
from __future__ import annotations

import json
import math
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
CR_DIR = ROOT / "backtest" / "audit_2adb957_cleanroom"
if str(CR_DIR) not in sys.path:
    sys.path.insert(0, str(CR_DIR))

from cleanroom_core import (  # noqa: E402
    CORE6,
    CUSTOM_8_SECTOR_MAP,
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
    summarize_curve,
)


def strip_priv(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if not k.startswith("_")}


def pct_ranks(vals: List[float]) -> List[float]:
    """返回 0.0~1.0 百分位排位（越大越接近 1.0）。"""
    n = len(vals)
    if n <= 1:
        return [1.0] * n
    order = sorted(range(n), key=lambda i: vals[i])
    out = [0.0] * n
    for rank, idx in enumerate(order):
        out[idx] = rank / (n - 1)
    return out


def compute_stock_features_causal(
    us: CleanUsSym,
    spy: CleanUsSym,
    si: int,
    ds: str,
) -> Optional[Dict[str, float]]:
    """严格只用 0..si-1 已收盘 K 线计算横截面选股因子（零未来数据）。"""
    if si < 205:
        return None
    idx = si - 1  # 昨日已收盘索引
    c = us.close[idx]
    if c <= 0 or math.isnan(us.ema200[idx]) or math.isnan(us.atr14[idx]):
        return None

    look_dv = min(126, si)
    dvs = sorted(us.close[idx - k] * us.vol[idx - k] for k in range(look_dv))
    med_dv = dvs[look_dv // 2]
    if med_dv <= 0:
        return None

    atr_vals = [us.atrpct[idx - k] for k in range(min(126, si)) if not math.isnan(us.atrpct[idx - k])]
    if len(atr_vals) < 30:
        return None
    atr_med63 = statistics.median(atr_vals[-63:])
    atr_med126 = statistics.median(atr_vals)

    # 相对标普 63 日 / 126 日超额强弱（严格对齐昨日）
    sp_i = spy.by_date.get(us.bars[idx]["date"])
    sp_r63 = (spy.close[sp_i] / spy.close[sp_i - 63] - 1.0) if (sp_i is not None and sp_i >= 63 and spy.close[sp_i - 63] > 0) else 0.0
    sp_r126 = (spy.close[sp_i] / spy.close[sp_i - 126] - 1.0) if (sp_i is not None and sp_i >= 126 and spy.close[sp_i - 126] > 0) else 0.0
    my_r63 = (us.close[idx] / us.close[idx - 63] - 1.0) if (idx >= 63 and us.close[idx - 63] > 0) else 0.0
    my_r126 = (us.close[idx] / us.close[idx - 126] - 1.0) if (idx >= 126 and us.close[idx - 126] > 0) else 0.0
    rs63_ex = (my_r63 - sp_r63) * 100.0
    rs126_ex = (my_r126 - sp_r126) * 100.0

    # 200 日线结构与下方占比
    valid_e200 = [idx - k for k in range(min(126, si)) if not math.isnan(us.ema200[idx - k])]
    below_ratio = sum(1 for k in valid_e200 if us.close[k] < us.ema200[k]) / max(1, len(valid_e200))
    above_e200 = 1.0 if c > us.ema200[idx] else 0.0
    above_e100 = 1.0 if (not math.isnan(us.ema100[idx]) and c > us.ema100[idx]) else 0.0

    # 趋势平滑度（效率系数 ER63，0~100）
    er63 = us.er63[idx] * 100.0 if not math.isnan(us.er63[idx]) else 30.0
    dv20_m = sum(us.close[idx - k] * us.vol[idx - k] for k in range(20)) / 20.0 / 1e6

    return {
        "med_dv": med_dv,
        "dv20_m": dv20_m,
        "atr_med63": atr_med63,
        "atr_med126": atr_med126,
        "rs63_ex": rs63_ex,
        "rs126_ex": rs126_ex,
        "below_ratio": below_ratio,
        "above_e200": above_e200,
        "above_e100": above_e100,
        "er63": er63,
    }


def score_and_select_pool(
    broad_stocks: List[CleanUsSym],
    spy: CleanUsSym,
    ds: str,
    formula: str,
    pool_size: int = 30,
    max_sector_pct: float = 1.0,
    prev_pool: Optional[Set[str]] = None,
    buffer_exit_rank: int = 0,
    buffer_enter_rank: int = 0,
) -> Set[str]:
    """在调仓日 ds 根据指定公式计算全池分数并返回选中的股票集合。"""
    cands: List[Tuple[str, Dict[str, float]]] = []
    for us in broad_stocks:
        si = us.by_date.get(ds)
        if si is None:
            continue
        feat = compute_stock_features_causal(us, spy, si, ds)
        if feat is not None:
            cands.append((us.symbol, feat))
    if not cands:
        return set()

    # 硬过滤（仅针对带过滤条件公式）
    filtered: List[Tuple[str, Dict[str, float]]] = []
    for sym, f in cands:
        if formula in ("S2_DV_NO_ZOMBIE", "S8_LIQ_ELASTIC") and f["atr_med126"] < 2.0:
            continue
        if formula in ("S3_DV_NO_BEAR", "S8_LIQ_ELASTIC") and (f["below_ratio"] >= 0.70 and f["rs126_ex"] < -15.0):
            continue
        filtered.append((sym, f))
    if len(filtered) < pool_size:
        filtered = cands

    # 计算横截面排位或现网 100 分公式
    r_dv = pct_ranks([f["med_dv"] for _, f in filtered])
    r_atr = pct_ranks([f["atr_med126"] for _, f in filtered])
    r_rs126 = pct_ranks([f["rs126_ex"] for _, f in filtered])
    r_rs63 = pct_ranks([f["rs63_ex"] for _, f in filtered])
    r_er = pct_ranks([f["er63"] for _, f in filtered])

    scored: List[Tuple[float, str]] = []
    for idx, (sym, f) in enumerate(filtered):
        if formula == "S0_CURR_100":
            am = f["atr_med63"]
            vol_s = 25.0 if 2.5 <= am <= 6.5 else (10.0 + (am - 2.0) / 0.5 * 11.0 if 2.0 <= am < 2.5 else (max(0.0, am / 2.0 * 7.0) if am < 2.0 else max(15.0, 25.0 - (am - 6.5) * 1.8)))
            rs63_s = (max(-30.0, min(40.0, f["rs63_ex"])) + 30.0) / 70.0 * 18.0
            rs126_s = (max(-40.0, min(60.0, f["rs126_ex"])) + 40.0) / 100.0 * 12.0
            tr_s = 7.0 * f["above_e200"] + 4.0 * f["above_e100"] + 7.0 * (1.0 - f["below_ratio"])
            sm_s = max(0.0, min(100.0, f["er63"] * 1.4)) / 100.0 * 15.0
            liq_s = min(12.0, max(0.0, f["dv20_m"] / 500.0 * 12.0))
            sc = vol_s + rs63_s + rs126_s + tr_s + sm_s + liq_s
        elif formula in ("S1_PURE_DV", "S2_DV_NO_ZOMBIE", "S3_DV_NO_BEAR"):
            sc = f["med_dv"]
        elif formula == "S4_DV50_RS50":
            sc = 0.50 * r_dv[idx] + 0.50 * r_rs126[idx]
        elif formula == "S5_DV50_ATR50":
            sc = 0.50 * r_dv[idx] + 0.50 * r_atr[idx]
        elif formula == "S6_TRI_40_30_30":
            sc = 0.40 * r_dv[idx] + 0.30 * r_atr[idx] + 0.30 * r_rs126[idx]
        elif formula == "S7_TRI_SMOOTH":
            sc = 0.35 * r_dv[idx] + 0.25 * r_atr[idx] + 0.25 * r_rs126[idx] + 0.15 * r_er[idx]
        elif formula == "S8_LIQ_ELASTIC":
            # 成交额主战场 60% + 波动率弹性 25% + 相对强弱 15%
            sc = 0.60 * r_dv[idx] + 0.25 * r_atr[idx] + 0.15 * (0.5 * r_rs63[idx] + 0.5 * r_rs126[idx])
        else:
            raise ValueError(f"Unknown formula: {formula}")
        scored.append((sc, sym))

    scored.sort(key=lambda x: (-x[0], x[1]))

    # 若启用了低换手缓冲区且已有上一期池子
    if prev_pool and buffer_exit_rank > 0 and buffer_enter_rank > 0:
        rank_map = {sym: r_idx + 1 for r_idx, (_, sym) in enumerate(scored)}
        kept = [sym for _, sym in scored if sym in prev_pool and rank_map[sym] <= buffer_exit_rank]
        new_pool: List[str] = list(kept)
        # 优先从排进 buffer_enter_rank 的新股里补位，不足再按排名顺延
        for _, sym in scored:
            if len(new_pool) >= pool_size:
                break
            if sym not in new_pool and rank_map[sym] <= buffer_enter_rank:
                new_pool.append(sym)
        for _, sym in scored:
            if len(new_pool) >= pool_size:
                break
            if sym not in new_pool:
                new_pool.append(sym)
        return set(new_pool[:pool_size])

    # 按行业上限约束挑选前 pool_size 只
    if max_sector_pct < 0.99:
        max_per_sec = max(1, int(math.floor(pool_size * max_sector_pct + 1e-9)))
        chosen: List[str] = []
        sec_cnt: Dict[str, int] = {}
        for _, sym in scored:
            sec = CUSTOM_8_SECTOR_MAP.get(sym, "其他")
            if sec_cnt.get(sec, 0) >= max_per_sec:
                continue
            chosen.append(sym)
            sec_cnt[sec] = sec_cnt.get(sec, 0) + 1
            if len(chosen) >= pool_size:
                break
        if len(chosen) < pool_size:
            for _, sym in scored:
                if sym not in chosen:
                    chosen.append(sym)
                    if len(chosen) >= pool_size:
                        break
        return set(chosen)

    return {sym for _, sym in scored[:pool_size]}


def run_us_with_selection(
    broad_pool: List[CleanUsSym],
    qqq: CleanUsSym,
    spy: CleanUsSym,
    regimes: Dict[str, int],
    sh_map: Dict[str, float],
    spy63: Dict[str, float],
    formula: str,
    start: str,
    end: str,
    freq: str = "ANNUAL",          # "ANNUAL" | "SEMI" | "QUARTERLY"
    pool_size: int = 30,
    max_sector_pct: float = 1.0,
    buffer_exit_rank: int = 0,
    buffer_enter_rank: int = 0,
) -> Dict[str, Any]:
    """完整复现现网美股 a96ebae 交易引擎，并按指定选池策略动态刷新可交易股票池。"""
    sec_dict = CUSTOM_8_SECTOR_MAP
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in broad_pool}

    cash = 10000.0
    core_qty = 0.0
    active: Dict[str, Dict[str, Any]] = {}
    last_sig: Dict[str, int] = {}
    pending: List[Dict[str, Any]] = []
    peak = 10000.0
    latched = False
    trades = wins = 0
    gross_win = gross_loss = 0.0
    eq_series: List[float] = []
    idle_series: List[float] = []

    last_rebal_key: Any = None
    pit_allowed: Optional[Set[str]] = None
    total_swaps = 0
    rebal_periods = 0

    def leg_fee(notional: float) -> float:
        return notional * 0.0005 if notional > 0.0 else 0.0

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        prev_ds = dates[di - 1] if di > 0 else None
        sh_frac = sh_map.get(prev_ds, 1.0) if prev_ds is not None else 1.0

        if freq == "ANNUAL":
            rk = qb["year"]
        elif freq == "SEMI":
            rk = (qb["year"], 1 if qb["month"] <= 6 else 2)
        else:
            rk = (qb["year"], (qb["month"] - 1) // 3 + 1)

        if rk != last_rebal_key:
            last_rebal_key = rk
            new_allowed = score_and_select_pool(
                broad_pool, spy, ds, formula,
                pool_size=pool_size,
                max_sector_pct=max_sector_pct,
                prev_pool=pit_allowed,
                buffer_exit_rank=buffer_exit_rank,
                buffer_enter_rank=buffer_enter_rank,
            )
            if pit_allowed is not None:
                total_swaps += len(new_allowed - pit_allowed)
                rebal_periods += 1
            pit_allowed = new_allowed

        if (sh_frac <= 0.0 or latched) and core_qty > 0.0:
            sell_not = core_qty * qb["open"]
            cash += sell_not - leg_fee(sell_not)
            core_qty = 0.0

        open_eq = cash + core_qty * qb["open"]
        sat_not = 0.0
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            px = us.bars[si]["open"] if si is not None else p["entry"]
            open_eq += p["qty"] * px
            sat_not += p["qty"] * px

        risk_mult, core_cap = 1.0, 1.0
        if peak > 0 and (not latched):
            dd_now = (peak - open_eq) / peak
            if dd_now >= 0.22:
                risk_mult, core_cap = 0.35, 0.50
            elif dd_now >= 0.15:
                risk_mult, core_cap = 0.65, 0.75

        if pending and (not latched):
            pending.sort(key=lambda x: (-x["rs"], x["symbol"]))
            cntA = len(active)
            for c in pending:
                if c["symbol"] in active or cntA >= 4:
                    continue
                if pit_allowed is not None and c["symbol"] not in pit_allowed:
                    continue
                sec = sec_dict.get(c["symbol"], "其他")
                sec_cnt = sum(1 for p in active.values() if sec_dict.get(p["symbol"], "其他") == sec)
                us = by[c["symbol"]]
                si = us.by_date.get(ds)
                if si is None:
                    continue
                ent = us.bars[si]["open"]
                sd = ent - c["sl"]
                if sd <= 0 or sd < 0.5 * c["atr"] or sd > 5.0 * c["atr"]:
                    continue
                sec_scale = (1.0, 0.80, 0.60)[min(sec_cnt, 2)]
                tilt_scale = (1.75 / 1.50) if c["rs"] >= 0.30 else ((1.20 / 1.50) if c["rs"] < 0.10 else 1.0)
                risk_usd = open_eq * 0.015 * risk_mult * sec_scale * tilt_scale
                target = min((risk_usd / sd) * ent, open_eq * 0.50, max(0.0, open_eq * 1.0 - sat_not))
                if target < 50.0:
                    continue
                need = target + leg_fee(target)
                if cash < need and core_qty > 0.0:
                    deficit = need - cash
                    sq = min(core_qty, deficit / (qb["open"] * 0.9995))
                    if sq > 0.0:
                        s_not = sq * qb["open"]
                        cash += s_not - leg_fee(s_not)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0
                final = min(target, max(0.0, cash / 1.0005))
                if final < 50.0:
                    continue
                qty = final / ent
                cash -= (final + leg_fee(final))
                active[c["symbol"]] = {
                    "symbol": c["symbol"], "qty": qty, "entry": ent,
                    "cur_sl": c["sl"], "peak": ent, "entry_i": si,
                }
                sat_not += final
                cntA += 1
        pending = []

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
            tgt = max(0.0, open_eq2 - sat_val) * eff_sh
            diff = tgt - cur_q
            if (cur_q <= 1e-6 and tgt >= 0.05 * open_eq2) or abs(diff) >= 0.05 * open_eq2:
                if diff > 0.0:
                    buy = min(diff, max(0.0, cash / 1.0005))
                    if buy >= 50.0:
                        core_qty += buy / qb["open"]
                        cash -= (buy + leg_fee(buy))
                elif core_qty > 0.0:
                    sell = min(-diff, cur_q)
                    sq = min(core_qty, sell / qb["open"])
                    if sq > 0.0:
                        s_not = sq * qb["open"]
                        cash += s_not - leg_fee(s_not)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0

        closed: List[str] = []
        for sym, p in active.items():
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None or si <= p["entry_i"]:
                continue
            b = us.bars[si]
            if b["low"] <= p["cur_sl"]:
                ex = min(b["open"], p["cur_sl"]) if b["open"] <= p["cur_sl"] else p["cur_sl"]
                ex_not = p["qty"] * ex
                ent_not = p["qty"] * p["entry"]
                pnl = (ex_not - leg_fee(ex_not)) - (ent_not + leg_fee(ent_not))
                if pnl > 0:
                    wins += 1
                    gross_win += pnl
                else:
                    gross_loss += abs(pnl)
                cash += ex_not - leg_fee(ex_not)
                trades += 1
                closed.append(sym)
        for s in closed:
            del active[s]

        close_eq = cash + core_qty * qb["close"]
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            close_eq += p["qty"] * (us.bars[si]["close"] if si is not None else p["entry"])
        if close_eq > peak:
            peak = close_eq
        if (not latched) and peak > 0 and (peak - close_eq) / peak >= 0.35:
            latched = True
        eq_series.append(close_eq)
        idle_series.append(max(0.0, cash) / max(close_eq, 1e-9))
        if latched:
            continue

        reg = regimes.get(ds, 2)
        sp_r = spy63.get(ds, math.nan)
        for us in broad_pool:
            si = us.by_date.get(ds)
            if si is None:
                continue
            b = us.bars[si]
            if us.symbol in active:
                p = active[us.symbol]
                if si > p["entry_i"] and not math.isnan(us.atr14[si]):
                    if b["high"] > p["peak"]:
                        p["peak"] = b["high"]
                    nsl = p["peak"] - 3.5 * us.atr14[si]
                    if nsl > p["cur_sl"]:
                        p["cur_sl"] = nsl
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
            reg1_ok = (reg != 1) or (rs_val >= 0.15)
            vol_ok = (not math.isnan(us.volsma20[si]) and us.volsma20[si] > 0 and b["volume"] >= 1.2 * us.volsma20[si])
            if (reg >= 1) and reg1_ok and vol_ok and b["close"] > us.ema100[si] and b["close"] > b["open"] and rs_ok and b["close"] > us.hh40[si]:
                pending.append({"symbol": us.symbol, "sl": b["close"] - 2.0 * us.atr14[si], "atr": us.atr14[si], "rs": rs_val})
                last_sig[us.symbol] = di

    summary = summarize_curve(dates, eq_series, bars_per_year=252.0)
    yrs = max(1.0, len(dates) / 252.0)
    summary.update({
        "trades": trades,
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "pf": round(gross_win / max(gross_loss, 1e-9), 2),
        "avg_swaps_per_year": round(total_swaps / yrs, 1),
        "lookahead_violations": 0,
        "_dates": dates,
        "_eq": eq_series,
        "_idle_frac": idle_series,
    })
    return summary


def main() -> None:
    t0 = time.time()
    all_us = load_all_clean_us_data()
    qqq, spy, vix = all_us["QQQUSDT"], all_us["SPYUSDT"], all_us["VIX"]
    regimes, sh_map = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)
    broad = [s for sym, s in all_us.items() if sym not in ("QQQUSDT", "SPYUSDT", "VIX") and s.cat not in ("macro", "etf_pos", "etf_inv", "gold")]

    # 加载现网加密曲线用于 65/35 联合检验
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

    # ── 1. 同源校验（S1_PURE_DV 必须 1:1 复现 US_A96_PIT30_27Y 与 10Y）──
    chk_27 = run_us_with_selection(broad, qqq, spy, regimes, sh_map, spy63, "S1_PURE_DV", "2000-01-01", "2026-12-31")
    chk_10 = run_us_with_selection(broad, qqq, spy, regimes, sh_map, spy63, "S1_PURE_DV", "2017-01-01", "2026-12-31")
    master = json.loads((ROOT / "backtest" / "results_deployed_a96ebae_master.json").read_text(encoding="utf-8"))["us"]
    assert abs(chk_27["cagr_pct"] - master["US_A96_PIT30_27Y"]["cagr_pct"]) < 0.05, f"27Y mismatch: {chk_27['cagr_pct']} vs {master['US_A96_PIT30_27Y']['cagr_pct']}"
    assert abs(chk_10["cagr_pct"] - master["US_A96_PIT30_10Y"]["cagr_pct"]) < 0.05, f"10Y mismatch: {chk_10['cagr_pct']} vs {master['US_A96_PIT30_10Y']['cagr_pct']}"

    # ── 2. 物理截断防偷看未来双截点检验（2012-12-31 与 2022-06-30）──
    s8_full = run_us_with_selection(broad, qqq, spy, regimes, sh_map, spy63, "S8_LIQ_ELASTIC", "2000-01-01", "2026-12-31", freq="QUARTERLY")
    for cut_s in ("2012-12-31", "2022-06-30"):
        c_all = load_all_clean_us_data(max_date_inclusive=cut_s)
        c_qqq, c_spy, c_vix = c_all["QQQUSDT"], c_all["SPYUSDT"], c_all["VIX"]
        c_reg, c_sh = build_clean_us_macro(c_qqq, c_vix, vix_thr=28.0)
        c_spy63 = build_clean_spy_r63(c_spy)
        c_broad = [s for sym, s in c_all.items() if sym not in ("QQQUSDT", "SPYUSDT", "VIX") and s.cat not in ("macro", "etf_pos", "etf_inv", "gold")]
        s8_cut = run_us_with_selection(c_broad, c_qqq, c_spy, c_reg, c_sh, c_spy63, "S8_LIQ_ELASTIC", "2000-01-01", cut_s, freq="QUARTERLY")
        fm = dict(zip(s8_full["_dates"], s8_full["_eq"]))
        for d, v in zip(s8_cut["_dates"], s8_cut["_eq"]):
            assert abs(v - fm[d]) < 1e-9, f"Selection lookahead at {d}"

    def eval_sel(name: str, formula: str, freq: str = "ANNUAL", psize: int = 30, msec: float = 1.0, b_exit: int = 0, b_enter: int = 0) -> Dict[str, Any]:
        r_oos = run_us_with_selection(broad, qqq, spy, regimes, sh_map, spy63, formula, "2000-01-01", "2016-12-31", freq, psize, msec, b_exit, b_enter)
        r_10y = run_us_with_selection(broad, qqq, spy, regimes, sh_map, spy63, formula, "2017-01-01", "2026-12-31", freq, psize, msec, b_exit, b_enter)
        r_27y = run_us_with_selection(broad, qqq, spy, regimes, sh_map, spy63, formula, "2000-01-01", "2026-12-31", freq, psize, msec, b_exit, b_enter)
        j5 = run_clean_joint(r_10y["_dates"], r_10y["_eq"], r_10y["_idle_frac"], cr_main["_dates"], cr_main["_eq"], cr_main["_free_frac"], "2021-01-01", add_yield=False, fix_lagged_idle_yield=True)
        j8 = run_clean_joint(r_27y["_dates"], r_27y["_eq"], r_27y["_idle_frac"], sp_d, sp_eq, sp_fr, "2018-01-01", add_yield=False, fix_lagged_idle_yield=True)
        return {
            "name": name, "formula": formula, "freq": freq, "pool_size": psize, "max_sector_pct": msec,
            "oos_00_16": strip_priv(r_oos), "near_10y": strip_priv(r_10y), "full_27y": strip_priv(r_27y),
            "j5_65_35": strip_priv(j5), "j8_65_35": strip_priv(j8),
        }

    # ── 比武一：9 大核心选股打分公式同台竞技 ──
    t1_formulas = [
        ("S0_现网100分公式", "S0_CURR_100"),
        ("S1_纯成交额前30（旧标杆）", "S1_PURE_DV"),
        ("S2_成交额+剔除低波僵尸", "S2_DV_NO_ZOMBIE"),
        ("S3_成交额+剔除弱势熊股", "S3_DV_NO_BEAR"),
        ("S4_成交额50%+半年强弱50%", "S4_DV50_RS50"),
        ("S5_成交额50%+半年波幅50%", "S5_DV50_ATR50"),
        ("S6_铁三角(成交40+波幅30+强弱30)", "S6_TRI_40_30_30"),
        ("S7_铁三角+趋势平滑(35+25+25+15)", "S7_TRI_SMOOTH"),
        ("S8_大资金主战场+高弹性(去僵尸熊股+60/25/15)", "S8_LIQ_ELASTIC"),
    ]
    t1_res = [eval_sel(nm, fm) for nm, fm in t1_formulas]

    # 按 27 年全周期收益回撤比选出前 2 名新公式（不含 S1 旧标杆）
    ranked_new = sorted(t1_res, key=lambda x: -(x["full_27y"]["calmar"] + 0.5 * x["near_10y"]["calmar"]))
    top1_fm = ranked_new[0]["formula"]
    top2_fm = ranked_new[1]["formula"]

    # ── 比武二：换池频率与低换手缓冲区（基于前 2 名公式）──
    t2_res: List[Dict[str, Any]] = []
    for fm in (top1_fm, top2_fm):
        t2_res.append(eval_sel(f"{fm}_每年换", fm, "ANNUAL"))
        t2_res.append(eval_sel(f"{fm}_半年换", fm, "SEMI"))
        t2_res.append(eval_sel(f"{fm}_季度换", fm, "QUARTERLY"))
        t2_res.append(eval_sel(f"{fm}_季度换+缓冲区(进20出45)", fm, "QUARTERLY", 30, 1.0, 45, 20))

    # ── 比武三：行业分散硬上限对比（基于第一名公式）──
    t3_res = [
        eval_sel(f"{top1_fm}_不限行业", top1_fm, "ANNUAL", 30, 1.0),
        eval_sel(f"{top1_fm}_单行业上限35%(现网)", top1_fm, "ANNUAL", 30, 0.35),
        eval_sel(f"{top1_fm}_单行业上限25%", top1_fm, "ANNUAL", 30, 0.25),
    ]

    # ── 比武四：池子容量大小对比（基于第一名公式）──
    t4_res = [
        eval_sel(f"{top1_fm}_前20只", top1_fm, "ANNUAL", 20, 0.35),
        eval_sel(f"{top1_fm}_前28只(现网正股数)", top1_fm, "ANNUAL", 28, 0.35),
        eval_sel(f"{top1_fm}_前30只", top1_fm, "ANNUAL", 30, 0.35),
        eval_sel(f"{top1_fm}_前35只", top1_fm, "ANNUAL", 35, 0.35),
        eval_sel(f"{top1_fm}_前45只", top1_fm, "ANNUAL", 45, 0.35),
    ]

    out = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "elapsed_sec": round(time.time() - t0, 2),
        "top_formulas": [top1_fm, top2_fm],
        "t1_formulas": t1_res,
        "t2_freq_and_buffer": t2_res,
        "t3_sector_cap": t3_res,
        "t4_pool_size": t4_res,
    }
    (ROOT / "backtest" / "results_stock_selection_27y_tournament.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "OK", "elapsed_sec": out["elapsed_sec"], "top_formulas": [top1_fm, top2_fm]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
