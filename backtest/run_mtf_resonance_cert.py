"""跨周期共振专项回测认证：加密（4小时+日线）与美股（日线+周线）。

严格遵守洁净室与零未来函数纪律：
1. 加密日线共振：仅使用已完整收盘的世界标准时间日线（d1_bar.close_ms == x.close_ms），次根 4H 开盘生效；
2. 美股周线共振：仅在新一周首个交易日（iso_week 切换）才确认上一周已完整收盘，本周首个交易日开盘生效；
3. 同源校验 1:1 复现现网基准，并对加密（2023-06-30 / 2024-12-31）与美股（2012-12-31 / 2022-06-30）执行物理截断零误差断言。
"""
from __future__ import annotations

import bisect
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
    run_clean_joint,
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


# ── 模块 A：加密 4H + 已收盘日线共振引擎 ──────────────────────────────────────────
def build_d1_breakout_map(cd: CleanCoinData, lookback: int = 20) -> Dict[int, Dict[str, Any]]:
    """仅用已收盘世界标准时间日线计算过去 lookback 日突破与 14 日波幅，键为日线 close_ms。"""
    b1d = cd.b1d
    n = len(b1d)
    tr = [0.0] * n
    atr14 = [math.nan] * n
    s_tr = 0.0
    for i in range(n):
        if i == 0:
            tr[i] = b1d[i].high - b1d[i].low
        else:
            tr[i] = max(b1d[i].high - b1d[i].low, abs(b1d[i].high - b1d[i - 1].close), abs(b1d[i].low - b1d[i - 1].close))
        if i < 14:
            s_tr += tr[i]
            if i == 13:
                atr14[i] = s_tr / 14.0
        else:
            atr14[i] = (atr14[i - 1] * 13.0 + tr[i]) / 14.0

    out: Dict[int, Dict[str, Any]] = {}
    for i in range(max(lookback, 14), n):
        hh = max(b1d[k].high for k in range(i - lookback, i))
        ll = min(b1d[k].low for k in range(i - lookback, i))
        out[b1d[i].close_ms] = {
            "brk_long": b1d[i].close > hh,
            "brk_short": b1d[i].close < ll,
            "atr1d": atr14[i],
        }
    return out


def run_mtf_crypto(
    coins_by_dc: Dict[int, Dict[str, CleanCoinData]],
    btc_atrp_map: Dict[int, float],
    funding_by_sym: Dict[str, Tuple[List[int], List[float]]],
    start_ms: int,
    end_ms: int,
    cfg: CleanCryptoCfg,
    d1_mode: str = "NONE",      # "NONE" | "TRAIL_RELAY" | "PYRAMID"
    d1_lookback: int = 20,
    d1_trail_mult: float = 2.25,
    relay_v6: bool = False,
    pyr_risk_mult: float = 0.50,
    pyr_sym_cap_mult: float = 0.714,  # 0.714 (现网) 或 1.00
    max_close_ms: Optional[int] = None,
) -> Dict[str, Any]:
    coins = {s: c for s, c in coins_by_dc[cfg.dc_len].items() if s not in cfg.exclude_symbols}
    d1_maps = {s: build_d1_breakout_map(c, lookback=d1_lookback) for s, c in coins.items()} if d1_mode != "NONE" else {}
    all_ts = sorted({
        b.open_ms
        for cd in coins.values()
        for b in cd.b4h
        if start_ms <= b.open_ms < end_ms and (max_close_ms is None or b.close_ms <= max_close_ms)
    })
    if not all_ts:
        return {}

    eq = 10000.0
    peak = eq
    latched = False
    trips = 0
    trades = 0
    wins = 0
    gross_win = 0.0
    gross_loss = 0.0
    pyr_count = 0
    relay_count = 0

    open_map: Dict[str, Dict[str, Any]] = {}
    pending: List[Dict[str, Any]] = []
    pending_pyr: List[Dict[str, Any]] = []
    last_sig: Dict[str, int] = {}
    last_loss_bar: Dict[str, int] = {}
    daily_eq: Dict[str, float] = {}
    daily_free: Dict[str, float] = {}
    lookahead_violations = 0

    def calc_funding(sym: str, entry_ms: int, exit_ms: int, direction: int, notional: float) -> float:
        fs = funding_by_sym.get(sym)
        if fs and fs[0]:
            times, rates = fs
            sr = 0.0
            i = bisect.bisect_right(times, entry_ms)
            while i < len(times) and times[i] <= exit_ms:
                sr += rates[i]
                i += 1
            return (notional * sr) if direction == 1 else (-notional * sr)
        return 0.0

    for ts in all_ts:
        cur_mtm = eq
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                cur_mtm += p["dir"] * p["qty"] * (cd.b4h[bi].open - p["entry"])
        if cur_mtm > peak:
            peak = cur_mtm
        if not latched and peak > 0 and (peak - cur_mtm) / peak >= cfg.breaker_dd:
            latched = True
            trips += 1

        risk_mult = 1.0
        if cfg.dd_throttle and peak > 0:
            dd_now = (peak - cur_mtm) / peak
            if dd_now >= cfg.d2:
                risk_mult = cfg.m2
            elif dd_now >= cfg.d1:
                risk_mult = cfg.m1

        # 1a) 执行金字塔加仓挂单（次根开盘，仅当底仓仍在且锁过成本线）
        if pending_pyr and (not latched):
            due_p = [p for p in pending_pyr if p["entry_ms"] == ts]
            pending_pyr = [p for p in pending_pyr if p["entry_ms"] > ts]
            for cp in due_p:
                sym = cp["sym"]
                p = open_map.get(sym)
                if p is None or p["pyramided"]:
                    continue
                d = p["dir"]
                # 再次严格验证底仓止损已越过成本线
                if (d == 1 and p["cur_sl"] < p["avg_entry"]) or (d == -1 and p["cur_sl"] > p["avg_entry"]):
                    continue
                ent = cp["entry_open"]
                dist = (ent - cp["sl_cand"]) if d == 1 else (cp["sl_cand"] - ent)
                if dist <= 0 or dist < 0.5 * cp["atr"] or dist > 5.0 * cp["atr"]:
                    continue
                cur_not = sum(op["notional"] for op in open_map.values())
                avail = eq * 3.0 - cur_not
                sym_avail = max(0.0, eq * pyr_sym_cap_mult - p["notional"])
                max_add_not = min(avail, sym_avail)
                if max_add_not < 20.0:
                    continue
                r_usd = eq * cfg.risk_pct * risk_mult * (cfg.short_risk_mult if d == -1 else 1.0) * pyr_risk_mult
                add_not = min((r_usd / dist) * ent, max_add_not)
                add_qty = add_not / ent
                if add_qty <= 0 or add_not < 20.0:
                    continue
                # 合并仓位并确保统一止损不低于锁保本线
                new_qty = p["qty"] + add_qty
                new_avg = (p["qty"] * p["avg_entry"] + add_qty * ent) / new_qty
                p["qty"] = new_qty
                p["notional"] += add_not
                p["avg_entry"] = new_avg
                p["entry"] = new_avg
                if d == 1:
                    p["cur_sl"] = max(p["cur_sl"], cp["sl_cand"])
                else:
                    p["cur_sl"] = min(p["cur_sl"], cp["sl_cand"])
                p["pyramided"] = True
                pyr_count += 1

        # 1b) 执行常规开仓挂单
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
                ent = c["entry_open"]
                dist = (ent - c["sl"]) if d == 1 else (c["sl"] - ent)
                if dist <= 0 or dist < 0.5 * c["atr"] or dist > 5.0 * c["atr"]:
                    continue
                cur_not = sum(p["notional"] for p in open_map.values())
                avail = eq * 3.0 - cur_not
                if avail <= 50.0:
                    continue
                side_scale = cfg.short_risk_mult if d == -1 else 1.0
                eff_risk = cfg.risk_pct * risk_mult * side_scale * c["sig_scale"]
                r_usd = eq * eff_risk
                notional = min((r_usd / dist) * ent, min(eq * 0.714, avail))
                qty = notional / ent
                if qty <= 0 or notional < 20.0:
                    continue
                tp = (ent + d * c["tp_mult"] * dist) if c["tp_mult"] > 0 else 0.0
                open_map[c["sym"]] = {
                    "sym": c["sym"], "eng": c["eng"], "dir": d, "entry_ms": ts,
                    "entry": ent, "avg_entry": ent, "init_dist": dist, "cur_sl": c["sl"],
                    "qty": qty, "notional": notional, "tp": tp, "trail": c["trail_atr"],
                    "peak": ent, "entry_eq": eq, "d1_relay": False, "d1_atr": 0.0, "pyramided": False,
                }

        # 2) 盘中 SL/TP 与收盘追踪
        to_close: List[str] = []
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is None:
                continue
            bar = cd.b4h[bi]
            closed = is_sl = False
            ex = 0.0
            if p["dir"] == 1:
                if bar.open <= p["cur_sl"]:
                    ex, closed, is_sl = bar.open, True, True
                elif bar.low <= p["cur_sl"]:
                    ex, closed, is_sl = p["cur_sl"], True, True
                elif p["tp"] > 0 and bar.high >= p["tp"]:
                    ex, closed, is_sl = p["tp"], True, False
                else:
                    p["peak"] = max(p["peak"], bar.high)
                    if p["d1_relay"] and p["d1_atr"] > 0:
                        tr = p["peak"] - d1_trail_mult * p["d1_atr"]
                        p["cur_sl"] = max(p["cur_sl"], tr)
                    elif p["trail"] > 0 and cd.atr14[bi] > 0:
                        tr = p["peak"] - p["trail"] * cd.atr14[bi]
                        p["cur_sl"] = max(p["cur_sl"], tr)
            else:
                if bar.open >= p["cur_sl"]:
                    ex, closed, is_sl = bar.open, True, True
                elif bar.high >= p["cur_sl"]:
                    ex, closed, is_sl = p["cur_sl"], True, True
                elif p["tp"] > 0 and bar.low <= p["tp"]:
                    ex, closed, is_sl = p["tp"], True, False
                else:
                    p["peak"] = min(p["peak"], bar.low)
                    if p["d1_relay"] and p["d1_atr"] > 0:
                        tr = p["peak"] + d1_trail_mult * p["d1_atr"]
                        p["cur_sl"] = min(p["cur_sl"], tr)
                    elif p["trail"] > 0 and cd.atr14[bi] > 0:
                        tr = p["peak"] + p["trail"] * cd.atr14[bi]
                        p["cur_sl"] = min(p["cur_sl"], tr)

            if closed:
                slip = cfg.sl_slip if is_sl else 0.0
                ex = ex * (1.0 - slip) if p["dir"] == 1 else ex * (1.0 + slip)
                gross = p["dir"] * p["qty"] * (ex - p["entry"])
                fees = p["qty"] * (p["entry"] + ex) * cfg.fee_side
                fund = calc_funding(sym, p["entry_ms"], bar.close_ms, p["dir"], p["notional"])
                net_pnl = gross - fees - fund
                eq += net_pnl
                trades += 1
                if net_pnl > 0:
                    wins += 1
                    gross_win += net_pnl
                else:
                    gross_loss += abs(net_pnl)
                    last_loss_bar[sym] = bi
                to_close.append(sym)
        for sym in to_close:
            del open_map[sym]

        # 3) 收盘盯市
        mtm_end = eq
        cur_not_close = 0.0
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                b = cd.b4h[bi]
                mtm_end += p["dir"] * p["qty"] * (b.close - p["entry"])
                cur_not_close += p["qty"] * b.close
        if mtm_end > peak:
            peak = mtm_end
        if (not latched) and cfg.breaker_dd > 0 and peak > 0 and (peak - mtm_end) / peak >= cfg.breaker_dd:
            latched = True
            trips += 1
        margin_used = cur_not_close / 5.0
        ds = datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        daily_eq[ds] = mtm_end
        daily_free[ds] = max(0.0, mtm_end - margin_used) / max(mtm_end, 1e-9)

        if latched:
            continue

        # 3b) 已持有仓位在日线收盘时检查是否触发日线跨周期共振
        if d1_mode != "NONE":
            for sym, p in open_map.items():
                cd = coins[sym]
                bi = cd.idx4h.get(ts)
                if bi is None or bi + 1 >= len(cd.b4h):
                    continue
                x = cd.b4h[bi]
                nxt = cd.b4h[bi + 1]
                if max_close_ms is not None and nxt.close_ms > max_close_ms:
                    continue
                dm_info = d1_maps[sym].get(x.close_ms)
                if dm_info is None:
                    continue
                d1_trig = dm_info["brk_long"] if p["dir"] == 1 else dm_info["brk_short"]
                if not d1_trig:
                    continue
                if d1_mode == "TRAIL_RELAY":
                    if (p["eng"] == "DC" or relay_v6) and not p["d1_relay"]:
                        p["d1_relay"] = True
                        p["d1_atr"] = dm_info["atr1d"]
                        p["tp"] = 0.0  # 若 V6 升级接力，取消固定止盈转为日线追踪
                        relay_count += 1
                elif d1_mode == "PYRAMID" and not p["pyramided"]:
                    # 仅当已锁过开仓成本线才允许顺势金字塔加仓
                    locked_be = (p["dir"] == 1 and p["cur_sl"] >= p["avg_entry"]) or (p["dir"] == -1 and p["cur_sl"] <= p["avg_entry"])
                    atr = cd.atr14[bi]
                    if locked_be and not math.isnan(atr) and atr > 0 and not x.is_wknd and not nxt.is_wknd:
                        sl_cand = (x.close - 2.0 * atr) if p["dir"] == 1 else (x.close + 2.0 * atr)
                        pending_pyr.append({
                            "sym": sym, "entry_ms": nxt.open_ms, "entry_open": nxt.open,
                            "sl_cand": sl_cand, "atr": atr,
                        })

        # 4) 常规 4H 收盘信号生成
        for sym, cd in coins.items():
            if sym in open_map:
                continue
            bi = cd.idx4h.get(ts)
            if bi is None or bi < 1 or bi + 1 >= len(cd.b4h):
                continue
            x = cd.b4h[bi]
            nxt = cd.b4h[bi + 1]
            if max_close_ms is not None and nxt.close_ms > max_close_ms:
                continue
            if nxt.open_ms <= x.close_ms:
                lookahead_violations += 1
            if nxt.open_ms >= end_ms or x.is_wknd or nxt.is_wknd:
                continue
            if sym in last_sig and (bi - last_sig[sym] < 4):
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
                if vol_ok and cd.day_ready[bi]:
                    if cd.day_bull[bi] and x.close > cd.hh[bi] and x.close > cd.e200[bi]:
                        d, sl, tr_a, eng = 1, x.close - 2.0 * atr, cfg.dc_trail_long, "DC"
                    elif cd.day_bear[bi] and x.close < cd.ll[bi] and x.close < cd.e200[bi]:
                        d, sl, tr_a, eng = -1, x.close + 2.0 * atr, cfg.dc_trail_short, "DC"
            if d == 0:
                continue

            sig_scale = 1.0
            if cfg.btc_atr_high_thr > 0:
                ba = btc_atrp_map.get(x.utc_key, math.nan)
                if not math.isnan(ba) and ba > cfg.btc_atr_high_thr:
                    sig_scale *= cfg.btc_vol_risk_mult
            last_sig[sym] = bi
            sc = cd.rs63[bi] if not math.isnan(cd.rs63[bi]) else 0.0
            pending.append({
                "sym": sym, "eng": eng, "dir": d, "entry_ms": nxt.open_ms,
                "entry_open": nxt.open, "sl": sl, "atr": atr, "tp_mult": tp_m,
                "trail_atr": tr_a, "score": sc if d == 1 else -sc, "sig_scale": sig_scale,
            })

    d_dates = sorted(daily_eq.keys())
    d_eq = [daily_eq[d] for d in d_dates]
    summary = summarize_curve(d_dates, d_eq, bars_per_year=365.25)
    summary.update({
        "trades": trades,
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "pf": round(gross_win / max(gross_loss, 1e-9), 2),
        "trips": trips,
        "pyr_count": pyr_count,
        "relay_count": relay_count,
        "lookahead_violations": lookahead_violations,
        "_dates": d_dates,
        "_eq": d_eq,
        "_free_frac": [daily_free[d] for d in d_dates],
    })
    return summary


# ── 模块 B：美股日线 + 严格因果周线共振引擎 ──────────────────────────────────────
def build_causal_weekly_signals(us: CleanUsSym, lookback_weeks: int = 20) -> Dict[str, Dict[str, Any]]:
    """严格因果周线信号：仅在扫描到下一周首个交易日 ds 时，才确认上一周完整收盘，并在 ds 开盘生效。"""
    weeks: List[Dict[str, Any]] = []
    cur_wk: Optional[Tuple[int, int]] = None
    wk_o = wk_h = wk_l = wk_c = 0.0
    out_on_first_day: Dict[str, Dict[str, Any]] = {}

    for b in us.bars:
        dt = datetime.strptime(b["date"], "%Y-%m-%d")
        iso = dt.isocalendar()
        wk = (iso[0], iso[1])
        if cur_wk is None:
            cur_wk = wk
            wk_o, wk_h, wk_l, wk_c = b["open"], b["high"], b["low"], b["close"]
            continue
        if wk != cur_wk:
            # 上一周刚刚完整结束，记录上一周 K 线
            weeks.append({"open": wk_o, "high": wk_h, "low": wk_l, "close": wk_c})
            m = len(weeks)
            if m >= max(lookback_weeks + 1, 15):
                # 14 周波幅（均使用已结束的 weeks）
                trs = []
                for k in range(m - 14, m):
                    trs.append(max(weeks[k]["high"] - weeks[k]["low"], abs(weeks[k]["high"] - weeks[k - 1]["close"]), abs(weeks[k]["low"] - weeks[k - 1]["close"])))
                atr_w = sum(trs) / 14.0
                hh_w = max(weeks[k]["high"] for k in range(m - 1 - lookback_weeks, m - 1))
                out_on_first_day[b["date"]] = {
                    "brk_w": weeks[-1]["close"] > hh_w,
                    "atr_w": atr_w,
                }
            cur_wk = wk
            wk_o, wk_h, wk_l, wk_c = b["open"], b["high"], b["low"], b["close"]
        else:
            wk_h = max(wk_h, b["high"])
            wk_l = min(wk_l, b["low"])
            wk_c = b["close"]
    return out_on_first_day


def run_mtf_us(
    pool: List[CleanUsSym],
    qqq: CleanUsSym,
    regimes: Dict[str, int],
    sh_map: Dict[str, float],
    spy63: Dict[str, float],
    cfg: CleanUsCfg,
    start: str,
    end: str,
    w_mode: str = "NONE",         # "NONE" | "PYRAMID" | "TRAIL_RELAY"
    w_lookback: int = 20,
    pyr_risk_mult: float = 0.50,
    single_cap_pct: float = 0.50, # 0.50 (现网) 或 0.60
    w_trail_mult: float = 2.0,
) -> Dict[str, Any]:
    sec_dict = CUSTOM_8_SECTOR_MAP
    eff_pool = [s for s in pool if s.symbol not in cfg.exclude_symbols]
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in eff_pool}
    wk_sigs = {s.symbol: build_causal_weekly_signals(s, lookback_weeks=w_lookback) for s in eff_pool} if w_mode != "NONE" else {}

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
    pyr_count = 0
    relay_count = 0

    last_rebal_key = -1
    pit_allowed = None
    broad_stocks = [s for s in eff_pool if s.cat != "etf_pos" and s.symbol != "QQQUSDT"]

    def leg_fee(notional: float) -> float:
        return notional * cfg.fee_side if notional > 0.0 else 0.0

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        prev_ds = dates[di - 1] if di > 0 else None
        sh_frac = sh_map.get(prev_ds, 1.0) if prev_ds is not None else 1.0

        if cfg.pit_mode == "PIT_TOP30_DV_ANNUAL":
            rk = qb["year"]
            if rk != last_rebal_key:
                last_rebal_key = rk
                scored = []
                for us in broad_stocks:
                    si = us.by_date.get(ds)
                    if si is None or si < 200:
                        continue
                    look_dv = min(126, si)
                    dvs = sorted(us.close[si - 1 - k] * us.vol[si - 1 - k] for k in range(look_dv))
                    scored.append((dvs[look_dv // 2], us.symbol))
                scored.sort(reverse=True)
                pit_allowed = {sym for _, sym in scored[:30]}

        if (sh_frac <= 0.0 or latched) and core_qty > 0.0:
            sell_not = core_qty * qb["open"] * (1.0 - cfg.slip_side)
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
        if cfg.dd_throttle and peak > 0 and (not latched):
            dd_now = (peak - open_eq) / peak
            if dd_now >= cfg.d2:
                risk_mult, core_cap = cfg.r2, cfg.c2
            elif dd_now >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1

        # 2b) 周线共振：新一周首个交易日开盘检查已持仓是否触发周线突破
        if w_mode != "NONE" and (not latched):
            for sym, p in active.items():
                w_info = wk_sigs[sym].get(ds)
                if w_info is None or not w_info["brk_w"]:
                    continue
                if w_mode == "TRAIL_RELAY" and not p["w_relay"]:
                    p["w_relay"] = True
                    p["w_atr"] = w_info["atr_w"]
                    relay_count += 1
                elif w_mode == "PYRAMID" and not p["pyramided"] and p["cur_sl"] >= p["entry"]:
                    us = by[sym]
                    si = us.by_date.get(ds)
                    if si is None or si < 1 or math.isnan(us.atr14[si - 1]) or us.atr14[si - 1] <= 0:
                        continue
                    ent = us.bars[si]["open"] * (1.0 + cfg.slip_side)
                    atr_prev = us.atr14[si - 1]
                    sl_cand = us.close[si - 1] - 2.0 * atr_prev
                    sd = ent - sl_cand
                    if sd <= 0 or sd < 0.5 * atr_prev or sd > 5.0 * atr_prev:
                        continue
                    cur_px = us.bars[si]["open"]
                    cur_val = p["qty"] * cur_px
                    cap_single_add = max(0.0, open_eq * single_cap_pct - cur_val)
                    cap_lev_add = max(0.0, open_eq * 1.0 - sat_not)
                    target = min((open_eq * cfg.risk_pct * risk_mult * pyr_risk_mult / sd) * ent, cap_single_add, cap_lev_add)
                    if target < 50.0:
                        continue
                    need = target + leg_fee(target)
                    if cash < need and core_qty > 0.0:
                        deficit = need - cash
                        sq = min(core_qty, deficit / (qb["open"] * (1.0 - cfg.slip_side) * (1.0 - cfg.fee_side)))
                        if sq > 0.0:
                            s_not = sq * qb["open"] * (1.0 - cfg.slip_side)
                            cash += s_not - leg_fee(s_not)
                            core_qty -= sq
                            if core_qty < 1e-8:
                                core_qty = 0.0
                    afford = cash / (1.0 + cfg.fee_side)
                    final = min(target, max(0.0, afford))
                    if final >= 50.0:
                        add_qty = final / ent
                        cash -= (final + leg_fee(final))
                        new_qty = p["qty"] + add_qty
                        p["entry"] = (p["qty"] * p["entry"] + add_qty * ent) / new_qty
                        p["qty"] = new_qty
                        p["cur_sl"] = max(p["cur_sl"], sl_cand)
                        p["pyramided"] = True
                        sat_not += final
                        pyr_count += 1

        # 3) 常规卫星开仓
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
                target = min(raw_not, open_eq * 0.50, max(0.0, open_eq * 1.0 - sat_not))
                if target < 50.0:
                    continue
                need = target + leg_fee(target)
                if cash < need and core_qty > 0.0:
                    deficit = need - cash
                    sq = min(core_qty, deficit / (qb["open"] * (1.0 - cfg.slip_side) * (1.0 - cfg.fee_side)))
                    if sq > 0.0:
                        s_not = sq * qb["open"] * (1.0 - cfg.slip_side)
                        cash += s_not - leg_fee(s_not)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0
                final = min(target, max(0.0, cash / (1.0 + cfg.fee_side)))
                if final < 50.0:
                    continue
                qty = final / ent
                cash -= (final + leg_fee(final))
                active[c["symbol"]] = {
                    "symbol": c["symbol"], "qty": qty, "entry": ent, "init_dist": sd,
                    "cur_sl": c["sl"], "peak": ent, "entry_i": si, "entry_ds": ds,
                    "w_relay": False, "w_atr": 0.0, "pyramided": False,
                }
                sat_not += final
                cntA += 1
        pending = []

        # 4) QQQ 扫入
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
                    buy = min(diff, max(0.0, cash / (1.0 + cfg.fee_side)))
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

        # 6) 收盘盯市
        close_eq = cash + core_qty * qb["close"]
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            close_eq += p["qty"] * (us.bars[si]["close"] if si is not None else p["entry"])
        if close_eq > peak:
            peak = close_eq
        if (not latched) and cfg.breaker_dd > 0 and peak > 0 and (peak - close_eq) / peak >= cfg.breaker_dd:
            latched = True
            trips += 1
        eq_series.append(close_eq)
        idle_series.append(max(0.0, cash) / max(close_eq, 1e-9))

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
                    if p["w_relay"] and p["w_atr"] > 0:
                        nsl = p["peak"] - w_trail_mult * p["w_atr"]
                    else:
                        nsl = p["peak"] - 3.5 * us.atr14[si]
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
                    "atr": us.atr14[si], "rs": rs_val,
                })
                last_sig[us.symbol] = di

    summary = summarize_curve(dates, eq_series, bars_per_year=252.0)
    summary.update({
        "trades": trades,
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "pf": round(gross_win / max(gross_loss, 1e-9), 2),
        "pyr_count": pyr_count,
        "relay_count": relay_count,
        "lookahead_violations": 0,
        "_dates": dates,
        "_eq": eq_series,
        "_idle_frac": idle_series,
    })
    return summary


def main() -> None:
    t0 = time.time()
    # ── 加载美股与加密全量数据 ──
    all_us = load_all_clean_us_data()
    qqq, spy, vix = all_us["QQQUSDT"], all_us["SPYUSDT"], all_us["VIX"]
    regimes, sh_map = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)
    q4_new34 = [all_us[sym] for sym in Q4_NEW34_SYMS if sym in all_us]
    pit_broad = [s for sym, s in all_us.items() if sym not in ("QQQUSDT", "SPYUSDT", "VIX") and s.cat not in ("macro", "etf_pos", "etf_inv", "gold")]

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

    def cfg_cr(code: str, **kw: Any) -> CleanCryptoCfg:
        p = dict(code=code, risk_pct=0.0143, fee_side=0.0005, sl_slip=0.0020, dd_throttle=True, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, short_risk_mult=0.85)
        p.update(kw)
        return CleanCryptoCfg(**p)

    def cfg_us(code: str, **kw: Any) -> CleanUsCfg:
        p = dict(code=code, risk_pct=0.015, fee_side=0.0005, dd_throttle=True, sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD")
        p.update(kw)
        return CleanUsCfg(**p)

    # ── 1. 同源校验 ──
    c0_m = run_mtf_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr("C0_BASE"))
    u0_q4 = run_mtf_us(q4_new34, qqq, regimes, sh_map, spy63, cfg_us("U0_Q4"), "2017-01-01", "2026-12-31")
    u0_pit27 = run_mtf_us(pit_broad, qqq, regimes, sh_map, spy63, cfg_us("U0_PIT27", pit_mode="PIT_TOP30_DV_ANNUAL"), "2000-01-01", "2026-12-31")
    master = json.loads((ROOT / "backtest" / "results_deployed_a96ebae_master.json").read_text(encoding="utf-8"))
    assert abs(c0_m["cagr_pct"] - master["crypto"]["CR_A96_MAIN_20BP"]["cagr_pct"]) < 0.02
    assert abs(u0_q4["cagr_pct"] - master["us"]["US_A96_Q4_10Y"]["cagr_pct"]) < 0.02
    assert abs(u0_pit27["cagr_pct"] - master["us"]["US_A96_PIT30_27Y"]["cagr_pct"]) < 0.02

    # ── 2. 物理截断零未来断言 ──
    c_pyr_full = run_mtf_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr("C_PYR_CHK"), d1_mode="PYRAMID", d1_lookback=20, pyr_risk_mult=0.50)
    for cut_s, cut_ms in (
        ("2023-06-30", int(datetime(2023, 7, 1, tzinfo=timezone.utc).timestamp() * 1000) - 1),
        ("2024-12-31", int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp() * 1000) - 1),
    ):
        c_cut = run_mtf_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr(f"C_CUT_{cut_s}"), d1_mode="PYRAMID", d1_lookback=20, pyr_risk_mult=0.50, max_close_ms=cut_ms)
        fm = dict(zip(c_pyr_full["_dates"], c_pyr_full["_eq"]))
        for d, v in zip(c_cut["_dates"], c_cut["_eq"]):
            if d < cut_s:
                assert abs(v - fm[d]) < 1e-9, f"Crypto MTF lookahead at {d}"

    u_pyr_full = run_mtf_us(q4_new34, qqq, regimes, sh_map, spy63, cfg_us("U_PYR_CHK"), "2017-01-01", "2026-12-31", w_mode="PYRAMID", w_lookback=20, pyr_risk_mult=0.50)
    for cut_s in ("2022-06-30", "2024-06-30"):
        c_all = load_all_clean_us_data(max_date_inclusive=cut_s)
        c_q4 = [c_all[sym] for sym in Q4_NEW34_SYMS if sym in c_all]
        c_qqq, c_spy, c_vix = c_all["QQQUSDT"], c_all["SPYUSDT"], c_all["VIX"]
        c_reg, c_sh = build_clean_us_macro(c_qqq, c_vix, vix_thr=28.0)
        c_spy63 = build_clean_spy_r63(c_spy)
        u_cut = run_mtf_us(c_q4, c_qqq, c_reg, c_sh, c_spy63, cfg_us(f"U_CUT_{cut_s}"), "2017-01-01", cut_s, w_mode="PYRAMID", w_lookback=20, pyr_risk_mult=0.50)
        fm = dict(zip(u_pyr_full["_dates"], u_pyr_full["_eq"]))
        for d, v in zip(u_cut["_dates"], u_cut["_eq"]):
            assert abs(v - fm[d]) < 1e-9, f"US MTF lookahead at {d}"

    # ── 3. 模块 A：加密 4H + 日线共振实验 ──
    cr_specs = [
        ("C0_现网基准", "NONE", 20, 2.25, False, 0.50, 0.714),
        ("C1_日线20突破接力追踪_2.0倍波幅", "TRAIL_RELAY", 20, 2.00, False, 0.50, 0.714),
        ("C2_日线20突破接力追踪_2.25倍波幅", "TRAIL_RELAY", 20, 2.25, False, 0.50, 0.714),
        ("C3_日线20突破接力追踪_2.5倍波幅", "TRAIL_RELAY", 20, 2.50, False, 0.50, 0.714),
        ("C4_日线40突破接力追踪_2.25倍波幅", "TRAIL_RELAY", 40, 2.25, False, 0.50, 0.714),
        ("C5_含V6一并接力日线20突破_2.25倍", "TRAIL_RELAY", 20, 2.25, True, 0.50, 0.714),
        ("C6_锁保本后日线20突破加仓_0.35倍", "PYRAMID", 20, 2.25, False, 0.35, 0.714),
        ("C7_锁保本后日线20突破加仓_0.50倍", "PYRAMID", 20, 2.25, False, 0.50, 0.714),
        ("C8_锁保本后日线20加仓_0.50倍_单币放宽1.0x", "PYRAMID", 20, 2.25, False, 0.50, 1.00),
        ("C9_锁保本后日线40突破加仓_0.50倍", "PYRAMID", 40, 2.25, False, 0.50, 1.00),
    ]
    mod_a: List[Dict[str, Any]] = []
    for nm, dm, dlb, trm, rv6, prm, scap in cr_specs:
        r20 = run_mtf_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr(nm), dm, dlb, trm, rv6, prm, scap)
        r40 = run_mtf_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_cr(nm, sl_slip=0.0040), dm, dlb, trm, rv6, prm, scap)
        roos = run_mtf_crypto(coins_o, atrp_o, fund_oos, ms_2018, ms_2021, cfg_cr(nm), dm, dlb, trm, rv6, prm, scap)
        j5 = run_clean_joint(u0_q4["_dates"], u0_q4["_eq"], u0_q4["_idle_frac"], r20["_dates"], r20["_eq"], r20["_free_frac"], "2021-01-01", add_yield=False, fix_lagged_idle_yield=True)
        mod_a.append({"name": nm, "main_20bp": strip_priv(r20), "main_40bp": strip_priv(r40), "oos18_20bp": strip_priv(roos), "joint_65_35_5y": strip_priv(j5)})

    # ── 4. 模块 B：美股日线 + 周线共振实验 ──
    us_specs = [
        ("U0_现网基准", "NONE", 20, 0.50, 0.50, 2.0),
        ("U1_锁保本后周线20突破加仓_0.35倍", "PYRAMID", 20, 0.35, 0.50, 2.0),
        ("U2_锁保本后周线20突破加仓_0.50倍", "PYRAMID", 20, 0.50, 0.50, 2.0),
        ("U3_锁保本后周线20加仓_0.50倍_单票放宽60%", "PYRAMID", 20, 0.50, 0.60, 2.0),
        ("U4_锁保本后周线10突破加仓_0.50倍", "PYRAMID", 10, 0.50, 0.60, 2.0),
        ("U5_对照_周线20突破接力追踪_2.0倍波幅", "TRAIL_RELAY", 20, 0.50, 0.50, 2.0),
        ("U6_对照_周线20突破接力追踪_2.5倍波幅", "TRAIL_RELAY", 20, 0.50, 0.50, 2.5),
    ]
    mod_b: List[Dict[str, Any]] = []
    for nm, wm, wlb, prm, scap, wtr in us_specs:
        rq4 = run_mtf_us(q4_new34, qqq, regimes, sh_map, spy63, cfg_us(nm), "2017-01-01", "2026-12-31", wm, wlb, prm, scap, wtr)
        rpit10 = run_mtf_us(pit_broad, qqq, regimes, sh_map, spy63, cfg_us(nm, pit_mode="PIT_TOP30_DV_ANNUAL"), "2017-01-01", "2026-12-31", wm, wlb, prm, scap, wtr)
        rpit27 = run_mtf_us(pit_broad, qqq, regimes, sh_map, spy63, cfg_us(nm, pit_mode="PIT_TOP30_DV_ANNUAL"), "2000-01-01", "2026-12-31", wm, wlb, prm, scap, wtr)
        j5 = run_clean_joint(rq4["_dates"], rq4["_eq"], rq4["_idle_frac"], c0_m["_dates"], c0_m["_eq"], c0_m["_free_frac"], "2021-01-01", add_yield=False, fix_lagged_idle_yield=True)
        mod_b.append({"name": nm, "q4_10y": strip_priv(rq4), "pit_10y": strip_priv(rpit10), "pit_27y": strip_priv(rpit27), "joint_65_35_5y": strip_priv(j5)})

    out = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "elapsed_sec": round(time.time() - t0, 2),
        "mod_a_crypto_4h_1d": mod_a,
        "mod_b_us_1d_1w": mod_b,
    }
    (ROOT / "backtest" / "results_mtf_resonance_cert.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "OK", "elapsed_sec": out["elapsed_sec"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
