"""A1（波动率封顶吊灯）与 H1（波动率压缩突破）零未来函数洁净室认证引擎。

严格纪律：
1. 零修改 bot/、pine/、cleanroom_core.py 等任何生产文件；
2. 基线模式下断言与 cleanroom_core.run_clean_us / run_clean_crypto 逐日净值误差 == 0.0；
3. 美股双截点（2012-12-31 / 2022-06-30）与加密双截点（2023-06-30 / 2024-12-31）物理切片原始数据断言误差 == 0.0；
4. 单变量先行：先独立测 A1（美股/加密）与 H1（美股），再测 A1+H1 组合；
5. 输出完整 JSON 至 backtest/results_a1_h1_cert.json。
"""
from __future__ import annotations

import bisect
import json
import math
import random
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
    DATA_US_27Y,
    OOS6,
    OFFICIAL_GICS11_SECTOR_MAP,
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
    cr_highest_prev,
    cr_rma,
    load_all_clean_us_data,
    load_crypto_4h_csv,
    load_funding_csv,
    run_clean_crypto,
    run_clean_joint,
    run_clean_us,
    summarize_curve,
)

# 复用现网权威 Q4_NEW34 池定义
Q4_NEW34_SYMS: List[str] = [
    "NVDAUSDT", "AAPLUSDT", "MSFTUSDT", "AMZNUSDT", "GOOGLUSDT", "METAUSDT",
    "AVGOUSDT", "TSLAUSDT", "TSMUSDT", "CRWDUSDT", "PDDUSDT", "PLTRUSDT",
    "AMDUSDT", "QCOMUSDT", "ARMUSDT", "MUUSDT", "DELLUSDT", "MRVLUSDT",
    "QQQUSDT", "SPYUSDT", "IWMUSDT", "SMHUSDT", "SOXLUSDT", "TQQQUSDT",
    "LLYUSDT", "MRNAUSDT", "WMTUSDT", "CCLUSDT", "JPMUSDT", "GSUSDT",
    "RKTUSDT", "XOMUSDT", "CATUSDT", "NFLXUSDT",
]

US_POOLS = ("Q4_NEW34", "CRASHED_50", "LEGACY_27Y", "PIT_TOP30_27Y")
US_START = {"Q4_NEW34": "2017-01-01", "CRASHED_50": "2017-01-01", "LEGACY_27Y": "2000-01-01", "PIT_TOP30_27Y": "2000-01-01"}
US_END = "2026-12-31"

US_CRISIS_WINDOWS = {
    "2000-2002科网": ("2000-01-01", "2002-12-31"),
    "2008金融危机": ("2008-01-01", "2008-12-31"),
    "2020疫情": ("2020-02-01", "2020-04-30"),
    "2022加息熊": ("2022-01-01", "2022-12-31"),
}


def strip_priv(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if not k.startswith("_")}


# ── 1. 严格因果 H1 指标预计算（仅使用 <= t 的历史） ────────────────────────────


def precompute_h1_features(
    us: CleanUsSym,
    dc_shorts: Tuple[int, ...] = (15, 20, 25),
    rank_win: int = 252,
) -> Dict[str, Any]:
    """为单只美股标的严格因果预计算 ATR14/ATR60 比值、252 日分位与短周期前高 HH_short。"""
    n = len(us.bars)
    tr = [0.0] * n
    highs = [0.0] * n
    for i, b in enumerate(us.bars):
        highs[i] = b["high"]
        if i == 0:
            tr[i] = b["high"] - b["low"]
        else:
            pc = us.bars[i - 1]["close"]
            tr[i] = max(b["high"] - b["low"], abs(b["high"] - pc), abs(b["low"] - pc))
    atr60 = cr_rma(tr, 60)
    vol_ratio = [math.nan] * n
    for i in range(n):
        if (not math.isnan(us.atr14[i])) and (not math.isnan(atr60[i])) and atr60[i] > 0.0:
            vol_ratio[i] = us.atr14[i] / atr60[i]

    # 严格因果：信号日 si 的压缩分位仅看 prev_r = vol_ratio[si-1] 在 vol_ratio[si-1-rank_win : si-1] 中的秩
    # （即窗口 [si-rank_win, si-1] 共 rank_win 根，全部严格 < si）
    comp_rank: List[float] = [math.nan] * n
    for si in range(rank_win + 1, n):
        prev_r = vol_ratio[si - 1]
        if math.isnan(prev_r):
            continue
        win = vol_ratio[si - rank_win : si]
        if any(math.isnan(v) for v in win):
            continue
        cnt_le = sum(1 for v in win if v <= prev_r)
        comp_rank[si] = cnt_le / float(rank_win)

    hh_map = {dlen: cr_highest_prev(highs, dlen) for dlen in dc_shorts}
    return {"vol_ratio": vol_ratio, "comp_rank": comp_rank, "hh_map": hh_map}


def build_h1_extras(
    all_us: Dict[str, CleanUsSym],
    dc_shorts: Tuple[int, ...] = (15, 20, 25),
) -> Dict[str, Dict[str, Any]]:
    return {
        sym: precompute_h1_features(us, dc_shorts=dc_shorts)
        for sym, us in all_us.items()
        if us.cat not in ("macro", "gold", "etf_inv")
    }


# ── 2. 美股 A1 / H1 洁净室引擎（1:1 复刻 run_clean_us） ────────────────────────


def run_us_a1_h1(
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
    h1_dc_short: Optional[int] = None,
    h1_pct_q: Optional[float] = None,
    h1_extras: Optional[Dict[str, Dict[str, Any]]] = None,
    record_details: bool = False,
) -> Dict[str, Any]:
    """扩展自 cleanroom_core.run_clean_us；当 a1_cap_mult/h1_* 为 None 时与原函数逐日误差严格 0.0。"""
    sec_dict = OFFICIAL_GICS11_SECTOR_MAP if cfg.sector_map_mode == "GICS11" else CUSTOM_8_SECTOR_MAP
    eff_pool = [s for s in pool if s.symbol not in cfg.exclude_symbols]
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in eff_pool}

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
    entry_trace: List[Tuple[str, str, float, float, int]] = []
    sum_entry_risk_pct = 0.0
    entry_cnt = 0
    capped_by_50pct_cnt = 0
    capped_by_100lev_cnt = 0

    # A1 / H1 诊断统计
    a1_cap_active_bars = 0
    a1_capped_syms: Set[str] = set()
    a1_capped_trades = 0
    h1_comp_bars_ge25 = 0
    h1_incremental_signals = 0
    h1_base_hh40_signals = 0

    last_rebal_key = -1
    pit_allowed: Optional[Set[str]] = None
    broad_stocks = [s for s in eff_pool if s.cat != "etf_pos" and s.symbol != "QQQUSDT"]

    def leg_fee(notional: float) -> float:
        if notional <= 0.0:
            return 0.0
        f = notional * cfg.fee_side
        return max(cfg.min_leg_fee_usd, f) if cfg.min_leg_fee_usd > 0 else f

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

        # 3) 卫星次日开盘成交
        if pending and (not latched):
            pending.sort(key=lambda x: (-x["rs"], x["symbol"]))
            cntA = len(active)
            for c in pending:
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
                elif cfg.tilt_mode == "RS_CUSTOM":
                    r_t = cfg.rs_hi_risk if c["rs"] >= cfg.rs_hi_thr else (cfg.rs_lo_risk if c["rs"] < cfg.rs_lo_thr else cfg.rs_mid_risk)
                    tilt_scale = r_t / cfg.risk_pct
                elif cfg.tilt_mode == "ER63_MILD":
                    ev = c.get("er63", math.nan)
                    if not math.isnan(ev):
                        tilt_scale = (1.75 / 1.50) if ev >= 0.35 else ((1.20 / 1.50) if ev < 0.20 else 1.0)

                risk_usd = open_eq * cfg.risk_pct * risk_mult * sec_scale * tilt_scale
                raw_not = (risk_usd / sd) * ent
                cap_single = open_eq * 0.50
                cap_lev = max(0.0, open_eq * 1.0 - sat_not)
                if raw_not > cap_single:
                    capped_by_50pct_cnt += 1
                if min(raw_not, cap_single) > cap_lev:
                    capped_by_100lev_cnt += 1
                target = min(raw_not, min(cap_single, cap_lev))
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
                    "was_a1_capped": False, "is_h1_inc": bool(c.get("is_h1_inc", False)),
                }
                sat_not += final
                cntA += 1
                sum_entry_risk_pct += eff_r_no_h1 * 100.0
                entry_cnt += 1
                if record_details:
                    entry_trace.append((ds, c["symbol"], round(c["rs"], 6), round(eff_r_no_h1 * risk_mult, 6), sec_cnt))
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
                ex = (min(b["open"], p["cur_sl"]) if is_gap else p["cur_sl"]) * (1.0 - cfg.slip_side)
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
                if p["was_a1_capped"]:
                    a1_capped_trades += 1
                if record_details:
                    trade_log.append({
                        "sym": sym, "sec": p["sec"], "sec_cnt": p["sec_cnt_at_entry"],
                        "entry_ds": p["entry_ds"], "exit_ds": ds,
                        "rs_at_sig": round(p["rs_at_sig"], 4),
                        "budget_risk_pct": round(p["budget_risk_pct"], 3),
                        "pnl_usd": round(pnl, 2),
                        "pnl_pct_eq": round(pnl / max(p["entry_eq"], 1e-9) * 100.0, 3),
                        "ret_pct": round((ex / p["entry"] - 1.0) * 100.0, 2),
                        "r_mult": round((ex - p["entry"]) / max(p["init_dist"], 1e-9), 3),
                        "is_gap_sl": is_gap,
                        "a1_capped": p["was_a1_capped"],
                        "is_h1_inc": p["is_h1_inc"],
                    })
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

        # 7) 收盘后移损与信号扫描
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
                if si > p["entry_i"] and not math.isnan(us.atr14[si]):
                    if b["high"] > p["peak"]:
                        p["peak"] = b["high"]
                    eff_atr = us.atr14[si]
                    if a1_cap_mult is not None:
                        cap_atr = a1_cap_mult * p["entry_atr"]
                        if eff_atr > cap_atr:
                            eff_atr = cap_atr
                            a1_cap_active_bars += 1
                            p["was_a1_capped"] = True
                            a1_capped_syms.add(us.symbol)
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

            use_comp = False
            hh_thr = us.hh40[si]
            if h1_dc_short is not None and h1_pct_q is not None and h1_extras is not None:
                ex_feat = h1_extras.get(us.symbol)
                if ex_feat is not None:
                    rk = ex_feat["comp_rank"][si]
                    if not math.isnan(rk) and rk <= h1_pct_q:
                        h1_comp_bars_ge25 += 1
                        hh_s = ex_feat["hh_map"][h1_dc_short][si]
                        if not math.isnan(hh_s):
                            use_comp = True
                            hh_thr = hh_s

            if (not is_etf) and (reg >= 1) and reg1_ok and vol_ok and b["close"] > us.ema100[si] and b["close"] > b["open"] and rs_ok and b["close"] > hh_thr:
                is_inc = bool(use_comp and (b["close"] <= us.hh40[si]))
                if is_inc:
                    h1_incremental_signals += 1
                else:
                    h1_base_hh40_signals += 1
                pending.append({
                    "symbol": us.symbol, "sl": b["close"] - 2.0 * us.atr14[si],
                    "atr": us.atr14[si], "rs": rs_val, "er63": us.er63[si],
                    "sig_si": si, "sig_ds": ds, "is_h1_inc": is_inc,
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
        "capped_by_50pct_cnt": capped_by_50pct_cnt,
        "capped_by_100lev_cnt": capped_by_100lev_cnt,
        "a1_cap_active_bars": a1_cap_active_bars,
        "a1_capped_trades": a1_capped_trades,
        "h1_comp_bars_ge25": h1_comp_bars_ge25,
        "h1_base_hh40_signals": h1_base_hh40_signals,
        "h1_incremental_signals": h1_incremental_signals,
        "pnl_by_sym": {k: round(v, 2) for k, v in pnl_by_sym.items()},
        "_dates": dates,
        "_eq": eq_series,
        "_idle_frac": idle_series,
        "_trade_log": trade_log,
        "_entry_trace": entry_trace,
    })
    return summary


# ── 3. 加密 A1 洁净室引擎（1:1 复刻 run_clean_crypto，V6 100% 隔离不动） ───────


def run_crypto_a1(
    coins_by_dc: Dict[int, Dict[str, CleanCoinData]],
    btc_atrp_map: Dict[int, float],
    funding_by_sym: Dict[str, Tuple[List[int], List[float]]],
    start_ms: int,
    end_ms: int,
    cfg: CleanCryptoCfg,
    *,
    a1_cap_mult: Optional[float] = None,
    record_details: bool = False,
) -> Dict[str, Any]:
    """扩展自 cleanroom_core.run_clean_crypto；仅对 DC 追踪止损施加 A1 封顶，V6 零改动。"""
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

    open_map: Dict[str, Dict[str, Any]] = {}
    pending: List[Dict[str, Any]] = []
    last_sig: Dict[str, int] = {}
    last_loss_bar: Dict[str, int] = {}

    daily_eq: Dict[str, float] = {}
    daily_free: Dict[str, float] = {}
    bars_4h_eq: List[float] = []
    pnl_by_sym: Dict[str, float] = {s: 0.0 for s in coins}
    trades_by_sym: Dict[str, int] = {s: 0 for s in coins}
    trade_log: List[Dict[str, Any]] = []
    signal_trace: List[Tuple[int, str, int, float]] = []

    a1_cap_active_bars = 0
    a1_capped_trades = 0
    be_armed_trades = 0
    be_immediate_breach_bars = 0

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

    def get_causal_fund(sym: str, close_ms: int, n_p: int) -> Optional[float]:
        fs = funding_by_sym.get(sym)
        if not fs or not fs[0]:
            return None
        times, rates = fs
        idx = bisect.bisect_right(times, close_ms) - 1
        if idx < 0 or (close_ms - times[idx] > 24 * 3600 * 1000):
            return None
        st = max(0, idx - n_p + 1)
        w = rates[st : idx + 1]
        return sum(w) / len(w) if w else None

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
                r_usd = eq * eff_risk
                notional = min((r_usd / dist) * ent, min(eq * 0.714, avail))
                qty = notional / ent
                if qty <= 0 or notional < 20.0:
                    continue
                tp = (ent + d * c["tp_mult"] * dist) if c["tp_mult"] > 0 else 0.0
                open_map[c["sym"]] = {
                    "sym": c["sym"], "eng": c["eng"], "dir": d, "entry_ms": ts,
                    "entry": ent, "init_dist": dist, "entry_atr": c["atr"],
                    "cur_sl": c["sl"], "qty": qty, "notional": notional,
                    "tp": tp, "trail": c["trail_atr"], "peak": ent,
                    "be_armed": False, "entry_eq": eq, "was_a1_capped": False,
                }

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
                    eff_atr = cd.atr14[bi]
                    if a1_cap_mult is not None:
                        cap_atr = a1_cap_mult * p["entry_atr"]
                        if eff_atr > cap_atr:
                            eff_atr = cap_atr
                            a1_cap_active_bars += 1
                            p["was_a1_capped"] = True
                    tr = p["peak"] - p["trail"] * eff_atr
                    if (not closed) and tr > p["cur_sl"]:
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
                    eff_atr = cd.atr14[bi]
                    if a1_cap_mult is not None:
                        cap_atr = a1_cap_mult * p["entry_atr"]
                        if eff_atr > cap_atr:
                            eff_atr = cap_atr
                            a1_cap_active_bars += 1
                            p["was_a1_capped"] = True
                    tr = p["peak"] + p["trail"] * eff_atr
                    if (not closed) and tr < p["cur_sl"]:
                        p["cur_sl"] = tr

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
                if p["was_a1_capped"]:
                    a1_capped_trades += 1
                pnl_by_sym[sym] = pnl_by_sym.get(sym, 0.0) + net_pnl
                trades_by_sym[sym] = trades_by_sym.get(sym, 0) + 1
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
                        "a1_capped": p["was_a1_capped"], "exit_tag": exit_tag,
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
        bars_4h_eq.append(mtm)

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
                        d, sl, tr_a, eng = 1, x.close - 2.0 * atr, cfg.dc_trail_long, "DC"
                    elif cd.day_bear[bi] and x.close < cd.ll[bi] and x.close < cd.e200[bi]:
                        d, sl, tr_a, eng = -1, x.close + 2.0 * atr, cfg.dc_trail_short, "DC"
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
            if record_details:
                signal_trace.append((ts, sym, d, round(sig_scale, 6)))
            pending.append({
                "sym": sym, "eng": eng, "dir": d, "entry_ms": nxt.open_ms,
                "entry_open": nxt.open, "sl": sl, "atr": atr, "tp_mult": tp_m,
                "trail_atr": tr_a, "score": sc if d == 1 else -sc, "sig_scale": sig_scale,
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
        "a1_cap_active_bars": a1_cap_active_bars,
        "a1_capped_trades": a1_capped_trades,
        "be_armed_trades": be_armed_trades,
        "be_immediate_breach_bars": be_immediate_breach_bars,
        "pnl_by_sym": {k: round(v, 2) for k, v in pnl_by_sym.items()},
        "trades_by_sym": trades_by_sym,
        "_dates": d_dates,
        "_eq": d_eq,
        "_free_frac": [daily_free[d] for d in d_dates],
        "_4h_eq": bars_4h_eq,
        "_trade_log": trade_log,
        "_signal_trace": signal_trace,
    })
    return summary


# ── 4. 辅助统计：区间切片 / 前 5% 大赢家配对 / 熔断块抽样 ──────────────────────


def slice_window_ret_dd(dates: List[str], eq: List[float], start: str, end: str) -> Dict[str, float]:
    pts = [(d, v) for d, v in zip(dates, eq) if start <= d <= end]
    if len(pts) < 2:
        return {"ret_pct": 0.0, "maxdd_pct": 0.0}
    vs = [v for _, v in pts]
    ret = (vs[-1] / vs[0] - 1.0) * 100.0
    pk = vs[0]
    mdd = 0.0
    for v in vs:
        if v > pk:
            pk = v
        dd = (pk - v) / pk * 100.0
        if dd > mdd:
            mdd = dd
    return {"ret_pct": round(ret, 2), "maxdd_pct": round(mdd, 2)}


def paired_top5_winner_check(
    base_trades: List[Dict[str, Any]],
    cand_trades: List[Dict[str, Any]],
    key_field: str = "entry_ds",
    metric_field: str = "pnl_pct_eq",
) -> Dict[str, Any]:
    """红线 #5：配对比较基线盈利前 5% 大赢家的净收益变化。"""
    if not base_trades:
        return {"top_n": 0, "base_sum": 0.0, "cand_sum": 0.0, "chg_pct": 0.0, "matched": 0, "pass_redline5": True}
    ranked = sorted(base_trades, key=lambda t: t[metric_field], reverse=True)
    top_n = max(1, math.ceil(len(ranked) * 0.05))
    top_base = ranked[:top_n]
    cand_map = {(t["sym"], t[key_field]): t for t in cand_trades}
    base_sum = 0.0
    cand_sum = 0.0
    matched = 0
    for bt in top_base:
        base_sum += float(bt[metric_field])
        ct = cand_map.get((bt["sym"], bt[key_field]))
        if ct is not None:
            cand_sum += float(ct[metric_field])
            matched += 1
    chg_pct = ((cand_sum - base_sum) / abs(base_sum) * 100.0) if abs(base_sum) > 1e-9 else 0.0
    return {
        "top_n": top_n,
        "matched": matched,
        "base_sum_pct": round(base_sum, 3),
        "cand_sum_pct": round(cand_sum, 3),
        "chg_pct": round(chg_pct, 2),
        "pass_redline5": chg_pct >= -10.0,
    }


def coupled_bootstrap_5000(
    paired_noh1: List[Tuple[str, float, float, float, float]],
    runs: int = 5000,
    seed: int = 20261213,
) -> Dict[str, Any]:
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
    us_trip = cr_trip = any_trip = 0
    for _ in range(runs):
        seq: List[Tuple[str, float, float, float, float]] = []
        while len(seq) < 1825:
            k = rnd.randrange(0, max(1, n - 30))
            seq.extend(paired_noh1[k : k + 30])
        us_nav = us_pk = cr_nav = cr_pk = 1.0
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
            max_u = max(max_u, (us_pk - us_nav) / us_pk * 100.0)
            max_c = max(max_c, (cr_pk - cr_nav) / cr_pk * 100.0)
        ut = max_u >= 35.0
        ct = max_c >= 40.0
        if ut:
            us_trip += 1
        if ct:
            cr_trip += 1
        if ut or ct:
            any_trip += 1
    base["us_p_trip_35"] = round(us_trip / runs * 100.0, 2)
    base["cr_p_trip_40"] = round(cr_trip / runs * 100.0, 2)
    base["any_leg_trip_pct"] = round(any_trip / runs * 100.0, 2)
    return base


def load_crypto_bundle(max_date_inclusive: Optional[str] = None) -> Dict[str, Any]:
    max_ms = None
    if max_date_inclusive is not None:
        dt = datetime.strptime(max_date_inclusive, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        max_ms = int(dt.timestamp() * 1000) + 86399999

    main_4h = {s: load_crypto_4h_csv(DATA_CRYPTO_4H / f"crypto_{s}_4h.csv", max_date_inclusive) for s in CORE6}
    oos_4h = {s: load_crypto_4h_csv(DATA_CRYPTO_AUDIT / f"oos18_{s}_4h.csv", max_date_inclusive) for s in OOS6}

    btc1d_main = agg_utc_1d(main_4h["BTCUSDT"])
    btc1d_oos = agg_utc_1d(oos_4h["BTCUSDT"])
    coins_main = {40: {s: CleanCoinData(s, b, btc1d_main, 40) for s, b in main_4h.items() if b}}
    coins_oos = {40: {s: CleanCoinData(s, b, btc1d_oos, 40) for s, b in oos_4h.items() if b}}
    btc_atrp_main = build_clean_btc_atrp_map(main_4h["BTCUSDT"])
    btc_atrp_oos = build_clean_btc_atrp_map(oos_4h["BTCUSDT"])
    funding_main = {s: load_funding_csv(DATA_CRYPTO_AUDIT / f"funding_{s}.csv", max_ms) for s in CORE6}
    return {
        "coins_main": coins_main,
        "coins_oos": coins_oos,
        "btc_atrp_main": btc_atrp_main,
        "btc_atrp_oos": btc_atrp_oos,
        "funding_main": funding_main,
    }


def make_us_pools(all_us: Dict[str, CleanUsSym]) -> Dict[str, List[CleanUsSym]]:
    q4 = [all_us[s] for s in Q4_NEW34_SYMS if s in all_us]

    def mix(tag: str) -> List[CleanUsSym]:
        extra = [s for s in all_us.values() if tag in s.tags]
        return list({s.symbol: s for s in q4 + extra}.values())

    broad = [
        s for sym, s in all_us.items()
        if sym not in ("QQQUSDT", "SPYUSDT", "VIX") and s.cat not in ("macro", "etf_pos", "etf_inv", "gold")
    ]
    return {"Q4_NEW34": q4, "CRASHED_50": mix("crashed19"), "LEGACY_27Y": mix("legacy2000"), "PIT_TOP30_27Y": broad}


def evaluate_redlines(
    label: str,
    base_j59: Dict[str, Any],
    cand_j59: Dict[str, Any],
    base_j89: Dict[str, Any],
    cand_j89: Dict[str, Any],
    high_fric_delta_cagr: float,
    high_fric_delta_dd: float,
    trips_delta: int,
    top5_pass: Optional[bool],
    plateau_pass: bool,
) -> Dict[str, Any]:
    r1_no_new_breaker = trips_delta <= 0
    dd_chg_59 = cand_j59["maxdd_pct"] - base_j59["maxdd_pct"]
    dd_chg_89 = cand_j89["maxdd_pct"] - base_j89["maxdd_pct"]
    r2_joint_dd_ok = (dd_chg_59 <= 1.0) and (dd_chg_89 <= 1.0)
    cagr_chg_59 = cand_j59["cagr_pct"] - base_j59["cagr_pct"]
    cagr_chg_89 = cand_j89["cagr_pct"] - base_j89["cagr_pct"]
    r3_tradeoff_ok = not (
        (cagr_chg_59 < -0.5 and (base_j59["maxdd_pct"] - cand_j59["maxdd_pct"]) < 2.0)
        or (cagr_chg_89 < -0.5 and (base_j89["maxdd_pct"] - cand_j89["maxdd_pct"]) < 2.0)
    )
    r4_fric_ok = not (high_fric_delta_cagr < 0.0 and high_fric_delta_dd >= -0.5)
    r5_top5_ok = True if top5_pass is None else bool(top5_pass)
    r6_plateau_ok = bool(plateau_pass)
    all_ok = r1_no_new_breaker and r2_joint_dd_ok and r3_tradeoff_ok and r4_fric_ok and r5_top5_ok and r6_plateau_ok
    return {
        "label": label,
        "r1_no_new_breaker": r1_no_new_breaker,
        "r2_joint_dd_le_1pp": r2_joint_dd_ok,
        "r3_cagr_tradeoff": r3_tradeoff_ok,
        "r4_high_friction": r4_fric_ok,
        "r5_top5_winners": r5_top5_ok,
        "r6_plateau": r6_plateau_ok,
        "dd_chg_59": round(dd_chg_59, 2),
        "dd_chg_89": round(dd_chg_89, 2),
        "cagr_chg_59": round(cagr_chg_59, 2),
        "cagr_chg_89": round(cagr_chg_89, 2),
        "verdict": "Go" if all_ok else "No-Go",
    }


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
    h1_extras = build_h1_extras(all_us, dc_shorts=(15, 20, 25))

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

    # ── 1) 基线 1:1 零误差校验 ──
    print("[2/7] 执行基线 1:1 零误差断言...")
    for p in US_POOLS:
        uc = make_us_cfg(f"CHK_{p}", pit=(p == "PIT_TOP30_27Y"))
        ref = run_clean_us(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END)
        got = run_us_a1_h1(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END)
        max_err = max(abs(a - b) for a, b in zip(ref["_eq"], got["_eq"]))
        assert max_err == 0.0 and ref["trades"] == got["trades"] and ref["trips"] == got["trips"], (p, max_err)
    cc_ref = run_clean_crypto(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg("CHK_CR"))
    cc_got = run_crypto_a1(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg("CHK_CR"))
    cr_max_err = max(abs(a - b) for a, b in zip(cc_ref["_eq"], cc_got["_eq"]))
    assert cr_max_err == 0.0 and cc_ref["trades"] == cc_got["trades"] and cc_ref["trips"] == cc_got["trips"], cr_max_err
    print("   ✅ 美股四池 + 加密主段基线误差严格 == 0.0")

    # ── 2) 物理截断零未来函数校验 ──
    print("[3/7] 执行美股/加密双截点物理截断零未来函数校验...")
    trunc_checks: Dict[str, Any] = {}
    for cut in ("2012-12-31", "2022-06-30"):
        full_u = run_us_a1_h1(
            pools["PIT_TOP30_27Y"], qqq, reg, sh_map, spy63,
            make_us_cfg("FULL", pit=True), "2000-01-01", US_END,
            a1_cap_mult=1.50, h1_dc_short=20, h1_pct_q=0.20, h1_extras=h1_extras,
        )
        all_cut = load_all_clean_us_data(max_date_inclusive=cut)
        r_cut, sh_cut = build_clean_us_macro(all_cut["QQQUSDT"], all_cut["VIX"], vix_thr=28.0)
        spy_cut = build_clean_spy_r63(all_cut["SPYUSDT"])
        p_cut = make_us_pools(all_cut)["PIT_TOP30_27Y"]
        ex_cut = build_h1_extras(all_cut, dc_shorts=(15, 20, 25))
        res_cut = run_us_a1_h1(
            p_cut, all_cut["QQQUSDT"], r_cut, sh_cut, spy_cut,
            make_us_cfg("CUT", pit=True), "2000-01-01", cut,
            a1_cap_mult=1.50, h1_dc_short=20, h1_pct_q=0.20, h1_extras=ex_cut,
        )
        full_map = dict(zip(full_u["_dates"], full_u["_eq"]))
        err = max(abs(full_map[d] - v) for d, v in zip(res_cut["_dates"], res_cut["_eq"]))
        assert err == 0.0, f"US 截断误差非零 ({cut}): {err}"
        trunc_checks[f"US_PIT_A1_H1@{cut}"] = err

    for cut in ("2023-06-30", "2024-12-31"):
        full_c = run_crypto_a1(
            cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"],
            ms_2021, ms_2027, make_cr_cfg("FULL_CR"), a1_cap_mult=1.50,
        )
        cut_b = load_crypto_bundle(max_date_inclusive=cut)
        cut_end_ms = int(datetime.strptime(cut, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) + 86399999
        res_c = run_crypto_a1(
            cut_b["coins_main"], cut_b["btc_atrp_main"], cut_b["funding_main"],
            ms_2021, cut_end_ms + 1, make_cr_cfg("CUT_CR"), a1_cap_mult=1.50,
        )
        full_cm = dict(zip(full_c["_dates"], full_c["_eq"]))
        err_c = max(abs(full_cm[d] - v) for d, v in zip(res_c["_dates"], res_c["_eq"]))
        assert err_c == 0.0, f"Crypto 截断误差非零 ({cut}): {err_c}"
        trunc_checks[f"CR_MAIN_A1@{cut}"] = err_c
    print("   ✅ 四组物理截断重算误差全部严格 == 0.0")

    # ── 3) A1 美股 4 池高原 + 危机 + 前 5% 赢家 + 高摩擦 ──
    print("[4/7] 运行美股 A1 波动率封顶高原认证...")
    us_a1_caps = (None, 1.00, 1.25, 1.50, 1.75, 2.00)
    us_a1_results: Dict[str, Dict[str, Any]] = {}
    us_base_details: Dict[str, Dict[str, Any]] = {}
    for cap in us_a1_caps:
        key = "BASE" if cap is None else f"A1_{int(round(cap * 100))}"
        us_a1_results[key] = {}
        for p in US_POOLS:
            uc = make_us_cfg(f"{key}_{p}", pit=(p == "PIT_TOP30_27Y"))
            r = run_us_a1_h1(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END, a1_cap_mult=cap, record_details=True)
            item = strip_priv(r)
            item["crisis"] = {
                ck: slice_window_ret_dd(r["_dates"], r["_eq"], cs, ce)
                for ck, (cs, ce) in US_CRISIS_WINDOWS.items()
                if cs >= US_START[p]
            }
            if cap is None:
                us_base_details[p] = r
            else:
                item["top5_check"] = paired_top5_winner_check(us_base_details[p]["_trade_log"], r["_trade_log"])
            us_a1_results[key][p] = item

    # 美股高摩擦对比（BASE vs A1_150 vs H1_20_20 vs COMBO）
    us_friction: Dict[str, Dict[str, Any]] = {}
    fric_specs = {
        "base_5_5": (0.0005, 0.0005),
        "double_10_10": (0.0010, 0.0010),
        "plus10bp_5_15": (0.0005, 0.0015),
    }
    for fname, (ff, fs) in fric_specs.items():
        us_friction[fname] = {}
        for cand_k, (a1m, hs, hq) in {
            "BASE": (None, None, None),
            "A1_150": (1.50, None, None),
            "H1_20_20": (None, 20, 0.20),
            "COMBO_A1_H1": (1.50, 20, 0.20),
        }.items():
            us_friction[fname][cand_k] = {}
            for p in ("Q4_NEW34", "PIT_TOP30_27Y"):
                uc = make_us_cfg(f"{cand_k}_{fname}_{p}", fee=ff, slip=fs, pit=(p == "PIT_TOP30_27Y"))
                r = run_us_a1_h1(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END, a1_cap_mult=a1m, h1_dc_short=hs, h1_pct_q=hq, h1_extras=h1_extras)
                us_friction[fname][cand_k][p] = strip_priv(r)

    # ── 4) H1 美股 2D 9 组高原 + 诊断 ──
    print("[5/7] 运行美股 H1 波动率压缩突破 9 组 2D 高原...")
    h1_grid: Dict[str, Dict[str, Any]] = {}
    for dlen in (15, 20, 25):
        for q in (0.15, 0.20, 0.25):
            key = f"H1_{dlen}_{int(round(q * 100))}"
            h1_grid[key] = {}
            for p in US_POOLS:
                uc = make_us_cfg(f"{key}_{p}", pit=(p == "PIT_TOP30_27Y"))
                r = run_us_a1_h1(
                    pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END,
                    h1_dc_short=dlen, h1_pct_q=q, h1_extras=h1_extras, record_details=True,
                )
                item = strip_priv(r)
                item["crisis"] = {
                    ck: slice_window_ret_dd(r["_dates"], r["_eq"], cs, ce)
                    for ck, (cs, ce) in US_CRISIS_WINDOWS.items()
                    if cs >= US_START[p]
                }
                if (dlen, q) == (20, 0.20):
                    item["top5_check"] = paired_top5_winner_check(us_base_details[p]["_trade_log"], r["_trade_log"])
                h1_grid[key][p] = item

    # COMBO A1_150 + H1_20_20（单测美股四池）
    us_combo: Dict[str, Any] = {}
    for p in US_POOLS:
        uc = make_us_cfg(f"COMBO_{p}", pit=(p == "PIT_TOP30_27Y"))
        r = run_us_a1_h1(
            pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END,
            a1_cap_mult=1.50, h1_dc_short=20, h1_pct_q=0.20, h1_extras=h1_extras, record_details=True,
        )
        item = strip_priv(r)
        item["crisis"] = {
            ck: slice_window_ret_dd(r["_dates"], r["_eq"], cs, ce)
            for ck, (cs, ce) in US_CRISIS_WINDOWS.items()
            if cs >= US_START[p]
        }
        item["top5_check"] = paired_top5_winner_check(us_base_details[p]["_trade_log"], r["_trade_log"])
        us_combo[p] = item

    # ── 5) 加密 A1 高原 + 2021 + 前 5% 赢家 + 高摩擦 ──
    print("[6/7] 运行加密 A1（仅 DC40，V6 隔离）高原与高摩擦压测...")
    cr_a1_results: Dict[str, Dict[str, Any]] = {}
    cr_base_main_det = run_crypto_a1(
        cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"],
        ms_2021, ms_2027, make_cr_cfg("CR_BASE"), record_details=True,
    )
    for cap in (None, 1.00, 1.25, 1.50, 1.75, 2.00):
        key = "BASE" if cap is None else f"A1_{int(round(cap * 100))}"
        rm = run_crypto_a1(
            cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"],
            ms_2021, ms_2027, make_cr_cfg(f"{key}_MAIN"), a1_cap_mult=cap, record_details=True,
        )
        ro = run_crypto_a1(
            cr_bundle["coins_oos"], cr_bundle["btc_atrp_oos"], {},
            ms_2018, ms_2021, make_cr_cfg(f"{key}_OOS", oos=True), a1_cap_mult=cap,
        )
        rm_40 = run_crypto_a1(
            cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"],
            ms_2021, ms_2027, make_cr_cfg(f"{key}_SL40", sl_slip=0.0040), a1_cap_mult=cap,
        )
        rm_x10 = run_crypto_a1(
            cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"],
            ms_2021, ms_2027, make_cr_cfg(f"{key}_EX10", sl_slip=0.0020, extra_exit_slip=0.0010), a1_cap_mult=cap,
        )
        im = strip_priv(rm)
        im["year_2021"] = slice_window_ret_dd(rm["_dates"], rm["_eq"], "2021-01-01", "2021-12-31")
        if cap is not None:
            im["top5_check"] = paired_top5_winner_check(
                cr_base_main_det["_trade_log"], rm["_trade_log"], key_field="entry_ms"
            )
        cr_a1_results[key] = {
            "main_59": im,
            "oos_18_20": strip_priv(ro),
            "sl40_59": strip_priv(rm_40),
            "extra10bp_59": strip_priv(rm_x10),
        }

    # ── 6) 跨赛道 65/35 + H5b ±8% 联合与 5,000 次耦合块抽样 ──
    print("[7/7] 运行 65/35 + H5b 联合重放与 5,000 次耦合块抽样...")
    joint_cases = {
        "BASE": (None, None, None, None),
        "A1_US_150": (1.50, None, None, None),
        "A1_CR_150": (None, None, None, 1.50),
        "A1_BOTH_150": (1.50, None, None, 1.50),
        "H1_US_20_20": (None, 20, 0.20, None),
        "COMBO_A1_H1": (1.50, 20, 0.20, 1.50),
    }
    joint_out: Dict[str, Any] = {}
    for p in ("Q4_NEW34", "PIT_TOP30_27Y"):
        joint_out[p] = {}
        for jname, (us_a1, h1_d, h1_q, cr_a1) in joint_cases.items():
            # 带 H1 降档的真实联合净值
            u_h1 = run_us_a1_h1(
                pools[p], qqq, reg, sh_map, spy63,
                make_us_cfg(f"J_{jname}_{p}", pit=(p == "PIT_TOP30_27Y"), dd_throttle=True),
                "2017-01-01", US_END, a1_cap_mult=us_a1, h1_dc_short=h1_d, h1_pct_q=h1_q, h1_extras=h1_extras,
            )
            cm_h1 = run_crypto_a1(
                cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"],
                ms_2021, ms_2027, make_cr_cfg(f"JC_{jname}", dd_throttle=True), a1_cap_mult=cr_a1,
            )
            co_h1 = run_crypto_a1(
                cr_bundle["coins_oos"], cr_bundle["btc_atrp_oos"], {},
                ms_2018, ms_2021, make_cr_cfg(f"JCO_{jname}", dd_throttle=True, oos=True), a1_cap_mult=cr_a1,
            )
            j59 = run_clean_joint(
                u_h1["_dates"], u_h1["_eq"], u_h1["_idle_frac"],
                cm_h1["_dates"], cm_h1["_eq"], cm_h1["_free_frac"],
                start_date="2021-01-01", rebalance_mode="H5B",
                target_cr_w=0.35, drift_band=0.08, max_transfer_pct=0.15,
            )
            sp_d, sp_eq, sp_free = clean_splice_crypto(co_h1, cm_h1)
            j89 = run_clean_joint(
                u_h1["_dates"], u_h1["_eq"], u_h1["_idle_frac"],
                sp_d, sp_eq, sp_free,
                start_date="2018-01-01", rebalance_mode="H5B",
                target_cr_w=0.35, drift_band=0.08, max_transfer_pct=0.15,
            )

            # 无 H1 降档的原始序列供真正耦合 5,000 次块抽样（避免双重 H1）
            u_noh1 = run_us_a1_h1(
                pools[p], qqq, reg, sh_map, spy63,
                make_us_cfg(f"JN_{jname}_{p}", pit=(p == "PIT_TOP30_27Y"), dd_throttle=False),
                "2017-01-01", US_END, a1_cap_mult=us_a1, h1_dc_short=h1_d, h1_pct_q=h1_q, h1_extras=h1_extras,
            )
            cm_noh1 = run_crypto_a1(
                cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"],
                ms_2021, ms_2027, make_cr_cfg(f"JCN_{jname}", dd_throttle=False), a1_cap_mult=cr_a1,
            )
            um_eq = dict(zip(u_noh1["_dates"], u_noh1["_eq"]))
            um_fr = dict(zip(u_noh1["_dates"], u_noh1["_idle_frac"]))
            cm_m = dict(zip(cm_noh1["_dates"], cm_noh1["_eq"]))
            cf_m = dict(zip(cm_noh1["_dates"], cm_noh1["_free_frac"]))
            common = sorted(set(um_eq) & set(cm_m))
            paired = []
            for i in range(1, len(common)):
                d0, d1 = common[i - 1], common[i]
                ru = (um_eq[d1] / um_eq[d0]) - 1.0
                rc = (cm_m[d1] / cm_m[d0]) - 1.0
                paired.append((d1, ru, um_fr[d0], rc, cf_m[d0]))
            boot = coupled_bootstrap_5000(paired, runs=5000, seed=20261213)
            joint_out[p][jname] = {
                "j59": strip_priv(j59),
                "j89": strip_priv(j89),
                "boot_5000": boot,
            }

    # ── 7) 六条预注册一票否决红线客观裁决 ──
    redlines: Dict[str, Any] = {}
    bj59 = joint_out["Q4_NEW34"]["BASE"]["j59"]
    bj89 = joint_out["Q4_NEW34"]["BASE"]["j89"]
    # A1 美股 1.50
    us_a1_plat = all(
        us_a1_results[k]["PIT_TOP30_27Y"]["cagr_pct"] >= us_a1_results["BASE"]["PIT_TOP30_27Y"]["cagr_pct"]
        for k in ("A1_125", "A1_150", "A1_175")
    ) or all(
        us_a1_results[k]["Q4_NEW34"]["calmar"] >= us_a1_results["BASE"]["Q4_NEW34"]["calmar"]
        for k in ("A1_125", "A1_150", "A1_175")
    )
    redlines["A1_US_150"] = evaluate_redlines(
        "A1_US_150", bj59, joint_out["Q4_NEW34"]["A1_US_150"]["j59"],
        bj89, joint_out["Q4_NEW34"]["A1_US_150"]["j89"],
        us_friction["double_10_10"]["A1_150"]["Q4_NEW34"]["cagr_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["cagr_pct"],
        us_friction["double_10_10"]["A1_150"]["Q4_NEW34"]["maxdd_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["maxdd_pct"],
        sum(us_a1_results["A1_150"][p]["trips"] - us_a1_results["BASE"][p]["trips"] for p in US_POOLS),
        all(us_a1_results["A1_150"][p]["top5_check"]["pass_redline5"] for p in US_POOLS),
        us_a1_plat,
    )
    # A1 加密 1.50
    cr_a1_plat = all(
        cr_a1_results[k]["main_59"]["calmar"] >= cr_a1_results["BASE"]["main_59"]["calmar"]
        for k in ("A1_125", "A1_150", "A1_175")
    )
    redlines["A1_CR_150"] = evaluate_redlines(
        "A1_CR_150", bj59, joint_out["Q4_NEW34"]["A1_CR_150"]["j59"],
        bj89, joint_out["Q4_NEW34"]["A1_CR_150"]["j89"],
        cr_a1_results["A1_150"]["sl40_59"]["cagr_pct"] - cr_a1_results["BASE"]["sl40_59"]["cagr_pct"],
        cr_a1_results["A1_150"]["sl40_59"]["maxdd_pct"] - cr_a1_results["BASE"]["sl40_59"]["maxdd_pct"],
        cr_a1_results["A1_150"]["main_59"]["trips"] - cr_a1_results["BASE"]["main_59"]["trips"],
        cr_a1_results["A1_150"]["main_59"]["top5_check"]["pass_redline5"],
        cr_a1_plat,
    )
    # H1 美股 (20, 0.20)
    h1_neighbors = ("H1_15_20", "H1_20_20", "H1_25_20", "H1_20_15", "H1_20_25")
    h1_pos_cnt = sum(
        1 for k in h1_neighbors
        if h1_grid[k]["PIT_TOP30_27Y"]["calmar"] > us_a1_results["BASE"]["PIT_TOP30_27Y"]["calmar"]
    )
    redlines["H1_US_20_20"] = evaluate_redlines(
        "H1_US_20_20", bj59, joint_out["Q4_NEW34"]["H1_US_20_20"]["j59"],
        bj89, joint_out["Q4_NEW34"]["H1_US_20_20"]["j89"],
        us_friction["double_10_10"]["H1_20_20"]["Q4_NEW34"]["cagr_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["cagr_pct"],
        us_friction["double_10_10"]["H1_20_20"]["Q4_NEW34"]["maxdd_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["maxdd_pct"],
        sum(h1_grid["H1_20_20"][p]["trips"] - us_a1_results["BASE"][p]["trips"] for p in US_POOLS),
        None,
        h1_pos_cnt >= 3,
    )
    # COMBO A1+H1
    redlines["COMBO_A1_H1"] = evaluate_redlines(
        "COMBO_A1_H1", bj59, joint_out["Q4_NEW34"]["COMBO_A1_H1"]["j59"],
        bj89, joint_out["Q4_NEW34"]["COMBO_A1_H1"]["j89"],
        us_friction["double_10_10"]["COMBO_A1_H1"]["Q4_NEW34"]["cagr_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["cagr_pct"],
        us_friction["double_10_10"]["COMBO_A1_H1"]["Q4_NEW34"]["maxdd_pct"] - us_friction["double_10_10"]["BASE"]["Q4_NEW34"]["maxdd_pct"],
        sum(us_combo[p]["trips"] - us_a1_results["BASE"][p]["trips"] for p in US_POOLS)
        + (cr_a1_results["A1_150"]["main_59"]["trips"] - cr_a1_results["BASE"]["main_59"]["trips"]),
        all(us_combo[p]["top5_check"]["pass_redline5"] for p in US_POOLS),
        us_a1_plat and (h1_pos_cnt >= 3),
    )

    out_path = ROOT / "backtest" / "results_a1_h1_cert.json"
    payload = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "elapsed_sec": round(time.time() - t0, 2),
            "truncation_checks": trunc_checks,
            "baseline_parity_error": 0.0,
        },
        "us_a1": us_a1_results,
        "us_h1_grid": h1_grid,
        "us_combo_a1_h1": us_combo,
        "us_friction": us_friction,
        "crypto_a1": cr_a1_results,
        "joint_65_35": joint_out,
        "redlines": redlines,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成！耗时 {payload['meta']['elapsed_sec']}s -> {out_path}")
    for k, rv in redlines.items():
        print(f"  [{k}] verdict={rv['verdict']} | dCAGR59={rv['cagr_chg_59']:+.2f}pp dDD59={rv['dd_chg_59']:+.2f}pp | dCAGR89={rv['cagr_chg_89']:+.2f}pp dDD89={rv['dd_chg_89']:+.2f}pp")


if __name__ == "__main__":
    main()
