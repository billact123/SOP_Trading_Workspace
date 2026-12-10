"""独立复测现网真实 H1 渐进式动态回撤降档参数（美股 H1_US 15%/22% + 加密 H1a/H1b 18%/28%）。

严格复用 audit_scratch_20261210 独立数据与指标模块，只读生产代码，不修改任何 bot/ 策略文件。
"""
from __future__ import annotations

import bisect
import json
import math
import os
import random
import sys
from dataclasses import dataclass
from datetime import datetime, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, ROOT)

import us_engine as ue
import crypto_engine as ce


@dataclass
class UsH1Cfg:
    label: str
    risk_pct: float = 0.015
    fee_side: float = 0.0005
    slip_side: float = 0.0
    dd_throttle: bool = False
    d1: float = 0.15
    d2: float = 0.22
    r1: float = 0.65
    r2: float = 0.35
    c1: float = 0.75
    c2: float = 0.50


def run_us_live_h1(pool, qqq, regimes, spy63, cfg: UsH1Cfg, start: str, end: str):
    """独立美股日线撮合（严格 live 口径：EMA100 + 阳线，精确复现 H1_US 的卫星风险乘数 + QQQ 上限乘数）。"""
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in pool}
    cash = 10000.0
    core_qty = 0.0
    active = {}
    last_sig = {}
    pending = []
    peak = 10000.0
    maxdd = 0.0
    peak_i = 0
    maxuw = 0
    trades = 0
    throttle_days_t1 = 0
    throttle_days_t2 = 0
    eq_series = []
    rets = []
    prev_eq = 10000.0

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        prev_reg = regimes.get(dates[di - 1], 2) if di > 0 else 2

        # 1) pending C exits at open
        for sym in [s for s, p in active.items() if p["pending_exit"]]:
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None:
                continue
            ex = us.bars[si]["open"] * (1.0 - cfg.slip_side)
            cash += active[sym]["qty"] * ex * (1.0 - cfg.fee_side)
            del active[sym]
            trades += 1

        # 2) bear shield liquidation of QQQ
        sh_frac = 1.0 if prev_reg == 2 else (0.5 if prev_reg == 1 else 0.0)
        if sh_frac <= 0.0 and core_qty > 0.0:
            cash += core_qty * qb["open"] * (1.0 - cfg.slip_side) * (1.0 - cfg.fee_side)
            core_qty = 0.0

        # Compute open equity & H1 multipliers (matches bot/runner.py _resolve_risk_throttle)
        open_eq = cash + core_qty * qb["open"]
        sat_not = 0.0
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            px = us.bars[si]["open"] if si is not None else p["entry"]
            open_eq += p["qty"] * px
            sat_not += p["qty"] * px

        risk_mult = 1.0
        core_cap = 1.0
        if cfg.dd_throttle and peak > 0:
            dd_now = (peak - open_eq) / peak
            if dd_now >= cfg.d2:
                risk_mult, core_cap = cfg.r2, cfg.c2
                throttle_days_t2 += 1
            elif dd_now >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1
                throttle_days_t1 += 1

        # 3) satellite entries at open
        if pending:
            pending.sort(key=lambda x: -x["rs"])
            cntA = sum(1 for p in active.values() if p["eng"] == "A")
            cntC = sum(1 for p in active.values() if p["eng"] == "C")
            for c in pending:
                if c["symbol"] in active or len(active) >= 8:
                    continue
                if c["eng"] == "A" and cntA >= 4:
                    continue
                if c["eng"] == "C" and cntC >= 2:
                    continue
                us = by[c["symbol"]]
                si = us.by_date.get(ds)
                if si is None:
                    continue
                ent = us.bars[si]["open"] * (1.0 + cfg.slip_side)
                sd = ent - c["sl"]
                if sd <= 0 or sd < 0.5 * c["atr"] or sd > 5.0 * c["atr"]:
                    continue
                risk_usd = open_eq * cfg.risk_pct * risk_mult
                target = min((risk_usd / sd) * ent, min(open_eq * 0.50, max(0.0, open_eq * 1.0 - sat_not)))
                if target < 50.0:
                    continue
                need = target * (1.0 + cfg.fee_side)
                if cash < need and core_qty > 0.0:
                    deficit = need - cash
                    q_sell_px = qb["open"] * (1.0 - cfg.slip_side)
                    sq = min(core_qty, deficit / (q_sell_px * (1.0 - cfg.fee_side)))
                    if sq > 0.0:
                        cash += sq * q_sell_px * (1.0 - cfg.fee_side)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0
                afford = cash / (1.0 + cfg.fee_side)
                final = min(target, afford)
                if final < 50.0:
                    continue
                qty = final / ent
                cash -= final * (1.0 + cfg.fee_side)
                active[c["symbol"]] = {
                    "symbol": c["symbol"], "eng": c["eng"], "qty": qty, "entry": ent,
                    "cur_sl": c["sl"], "peak": ent, "entry_i": si, "hold": 0, "pending_exit": False,
                }
                sat_not += final
                if c["eng"] == "A":
                    cntA += 1
                else:
                    cntC += 1
        pending = []

        # 4) QQQ core sweep (exact bot/runner.py line 427: shield_frac = min(shield_frac, core_cap))
        eff_sh = min(sh_frac, core_cap) if (sh_frac > 0.0 and core_cap < 1.0) else sh_frac
        if eff_sh > 0.0:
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
                    buy = min(diff, cash / (1.0 + cfg.fee_side))
                    if buy >= 50.0:
                        core_qty += buy / (qb["open"] * (1.0 + cfg.slip_side))
                        cash -= buy * (1.0 + cfg.fee_side)
                elif core_qty > 0.0:
                    sell = min(-diff, cur_q)
                    sq = min(core_qty, sell / qb["open"])
                    if sq > 0.0:
                        cash += sq * qb["open"] * (1.0 - cfg.slip_side) * (1.0 - cfg.fee_side)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0

        # 5) intrabar SL
        closed = []
        for sym, p in active.items():
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None or si <= p["entry_i"]:
                continue
            b = us.bars[si]
            if b["low"] <= p["cur_sl"]:
                ex = (min(b["open"], p["cur_sl"]) if b["open"] <= p["cur_sl"] else p["cur_sl"]) * (1.0 - cfg.slip_side)
                cash += p["qty"] * ex * (1.0 - cfg.fee_side)
                closed.append(sym)
                trades += 1
        for s in closed:
            del active[s]

        # 6) close MTM
        close_eq = cash + core_qty * qb["close"]
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            px = us.bars[si]["close"] if si is not None else p["entry"]
            close_eq += p["qty"] * px
        if close_eq > peak:
            peak = close_eq
            peak_i = di
        dd = (peak - close_eq) / peak if peak > 0 else 0.0
        if dd > maxdd:
            maxdd = dd
        if di - peak_i > maxuw:
            maxuw = di - peak_i

        eq_series.append(close_eq)
        if di > 0:
            rets.append((close_eq - prev_eq) / prev_eq)
        prev_eq = close_eq

        # 7) post-close signals (exact live parity: EMA100 + close > open)
        reg = regimes.get(ds, 2)
        sp_r = spy63.get(ds, math.nan)
        for us in pool:
            si = us.by_date.get(ds)
            if si is None:
                continue
            b = us.bars[si]
            if us.symbol in active:
                p = active[us.symbol]
                if si > p["entry_i"]:
                    p["hold"] += 1
                    if p["eng"] == "A" and not math.isnan(us.atr14[si]):
                        if b["high"] > p["peak"]:
                            p["peak"] = b["high"]
                        nsl = p["peak"] - 3.5 * us.atr14[si]
                        if nsl > p["cur_sl"]:
                            p["cur_sl"] = nsl
                    elif p["eng"] == "C":
                        if (not math.isnan(us.sma5[si]) and b["close"] > us.sma5[si]) or p["hold"] >= 10:
                            p["pending_exit"] = True
                continue
            if us.symbol == "QQQUSDT":
                continue
            if (si < 200 or math.isnan(us.ema100[si]) or math.isnan(us.ema200[si])
                    or math.isnan(us.atr14[si]) or us.atr14[si] <= 0
                    or math.isnan(us.hh40[si]) or math.isnan(us.rsi2[si]) or math.isnan(us.sma5[si])):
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

            sigA = (not is_etf) and (reg >= 1) and reg1_ok and vol_ok and b["close"] > us.ema100[si] and b["close"] > b["open"] and rs_ok and b["close"] > us.hh40[si]
            sigC = (reg == 2) and b["close"] > us.ema200[si] and us.rsi2[si] <= 3.0
            if sigA:
                pending.append({"symbol": us.symbol, "eng": "A", "sl": b["close"] - 2.0 * us.atr14[si], "atr": us.atr14[si], "rs": rs_val})
                last_sig[us.symbol] = di
            elif sigC:
                pending.append({"symbol": us.symbol, "eng": "C", "sl": b["close"] - 3.0 * us.atr14[si], "atr": us.atr14[si], "rs": rs_val})
                last_sig[us.symbol] = di

    yrs = len(eq_series) / 252.0
    fin = eq_series[-1] / 10000.0
    cagr = (fin ** (1.0 / yrs) - 1.0) * 100.0 if yrs > 0 else 0.0
    dd_pct = maxdd * 100.0
    calmar = cagr / dd_pct if dd_pct > 0 else 0.0
    avg = sum(rets) / len(rets) if rets else 0.0
    sd = math.sqrt(sum((x - avg) ** 2 for x in rets) / max(1, len(rets) - 1)) if rets else 0.0
    sharpe = (avg / sd) * math.sqrt(252.0) if sd > 0 else 0.0
    return {
        "cagr_pct": round(cagr, 2),
        "maxdd_pct": round(dd_pct, 2),
        "calmar": round(calmar, 2),
        "sharpe": round(sharpe, 2),
        "maxuw_months": round(maxuw / 21.0, 1),
        "trades": trades,
        "throttle_days_t1": throttle_days_t1,
        "throttle_days_t2": throttle_days_t2,
        "rets": rets,
    }


def run_crypto_h1(bars_by_sym, funding_by_sym, start_ms: int, end_ms: int, risk_pct: float, sl_slip: float, dd_throttle: bool, d1=0.18, d2=0.28, m1=0.65, m2=0.35):
    """独立加密 4H 组合引擎（精确复现 H1a/H1b 渐进回撤降档 + 真实 8H 资金费率）。"""
    btc_1d = ce.aggregate_utc_daily(bars_by_sym["BTCUSDT"])
    coins = {s: ce.CoinPrecomputed(s, b, btc_1d) for s, b in bars_by_sym.items()}
    all_ts = sorted({b.open_time_ms for bl in bars_by_sym.values() for b in bl if start_ms <= b.open_time_ms < end_ms})

    eq = 10000.0
    peak = eq
    maxdd = 0.0
    trades = 0
    wins = 0
    open_map = {}
    pending = []
    last_sig = {}
    rets = []
    prev_eq = eq
    peak_i = 0
    maxuw = 0
    t1_bars = 0
    t2_bars = 0

    def funding_of(sym, entry_ms, exit_ms, direction, notional):
        fs = funding_by_sym.get(sym)
        if not fs:
            return 0.0
        times, rates = fs
        i = bisect.bisect_right(times, entry_ms)
        sr = 0.0
        while i < len(times) and times[i] <= exit_ms:
            sr += rates[i]
            i += 1
        return (notional * sr) if direction == 1 else (-notional * sr)

    for di, ts in enumerate(all_ts):
        # Current MTM for H1 throttle check before entries
        cur_mtm = eq
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                cur_mtm += p["dir"] * p["qty"] * (cd.b4h[bi].open - p["entry"])
        risk_mult = 1.0
        if dd_throttle and peak > 0:
            dd_now = (peak - cur_mtm) / peak
            if dd_now >= d2:
                risk_mult = m2
                t2_bars += 1
            elif dd_now >= d1:
                risk_mult = m1
                t1_bars += 1

        if pending:
            due = sorted([p for p in pending if p["entry_ms"] == ts], key=lambda x: -x["score"])
            pending = [p for p in pending if p["entry_ms"] > ts]
            for c in due:
                if c["sym"] in open_map or len(open_map) >= 3:
                    continue
                d = c["dir"]
                ent = c["entry_open"]
                dist = (ent - c["sl"]) if d == 1 else (c["sl"] - ent)
                if dist <= 0 or dist < 0.5 * c["atr"] or dist > 5.0 * c["atr"]:
                    continue
                cur_not = sum(p["notional"] for p in open_map.values())
                avail = eq * 3.0 - cur_not
                if avail <= 50:
                    continue
                r_usd = eq * risk_pct * risk_mult
                raw_not = (r_usd / dist) * ent
                cap = min(eq * 0.714, avail)
                notional = min(raw_not, cap)
                qty = notional / ent
                if qty <= 0 or notional < 20:
                    continue
                tp = (ent + d * c["tp_mult"] * dist) if c["tp_mult"] > 0 else 0.0
                open_map[c["sym"]] = {
                    "sym": c["sym"], "eng": c["eng"], "dir": d, "entry_ms": ts,
                    "entry": ent, "cur_sl": c["sl"], "qty": qty, "notional": notional,
                    "tp": tp, "trail": c["trail_atr"], "peak": ent,
                }

        to_close = []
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
                    ex, closed = (bar.open if bar.open >= p["tp"] else p["tp"]), True
                elif p["trail"] > 0 and not math.isnan(cd.h_atr14[bi]):
                    if bar.high > p["peak"]:
                        p["peak"] = bar.high
                    tr = p["peak"] - p["trail"] * cd.h_atr14[bi]
                    if tr > p["cur_sl"]:
                        p["cur_sl"] = tr
            else:
                if bar.open >= p["cur_sl"]:
                    ex, closed, is_sl = bar.open, True, True
                elif bar.high >= p["cur_sl"]:
                    ex, closed, is_sl = p["cur_sl"], True, True
                elif p["tp"] > 0 and bar.low <= p["tp"]:
                    ex, closed = (bar.open if bar.open <= p["tp"] else p["tp"]), True
                elif p["trail"] > 0 and not math.isnan(cd.h_atr14[bi]):
                    if bar.low < p["peak"]:
                        p["peak"] = bar.low
                    tr = p["peak"] + p["trail"] * cd.h_atr14[bi]
                    if tr < p["cur_sl"]:
                        p["cur_sl"] = tr
            if closed:
                if is_sl:
                    ex = ex * (1.0 - sl_slip) if p["dir"] == 1 else ex * (1.0 + sl_slip)
                gross = p["dir"] * p["qty"] * (ex - p["entry"])
                fees = p["qty"] * (p["entry"] + ex) * 0.0005
                fund = funding_of(sym, p["entry_ms"], bar.close_time_ms, p["dir"], p["notional"])
                eq += gross - fees - fund
                trades += 1
                if gross - fees - fund > 0:
                    wins += 1
                to_close.append(sym)
        for s in to_close:
            del open_map[s]

        mtm = eq
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                mtm += p["dir"] * p["qty"] * (cd.b4h[bi].close - p["entry"])
        if mtm > peak:
            peak = mtm
            peak_i = di
        dd = (peak - mtm) / peak if peak > 0 else 0.0
        if dd > maxdd:
            maxdd = dd
        if di - peak_i > maxuw:
            maxuw = di - peak_i
        if di > 0:
            rets.append((mtm - prev_eq) / prev_eq)
        prev_eq = mtm

        # signals (1:1 identical to crypto_engine.py)
        for sym, cd in coins.items():
            if sym in open_map:
                continue
            bi = cd.idx4h.get(ts)
            if bi is None or bi < 1 or bi + 1 >= len(cd.b4h):
                continue
            x = cd.b4h[bi]
            nxt = cd.b4h[bi + 1]
            if nxt.open_time_ms >= end_ms or x.is_weekend_utc or nxt.is_weekend_utc:
                continue
            if sym in last_sig and (bi - last_sig[sym] < 4):
                continue
            atr = cd.h_atr14[bi]
            if math.isnan(atr) or atr <= 0 or math.isnan(cd.h_e200[bi]):
                continue
            d = 0
            sl = tp_m = tr_a = 0.0
            eng = "V6"
            if (not math.isnan(cd.h_bb_m[bi]) and not math.isnan(cd.h_bb_s[bi])
                    and not math.isnan(cd.h_rsi7[bi]) and not math.isnan(cd.h_rsi7[bi - 1])
                    and abs(x.close - x.open) <= 2.2 * atr
                    and (1.8 * cd.h_bb_s[bi] / atr) >= 1.6
                    and not math.isnan(cd.h_day_adx14[bi]) and cd.h_day_adx14[bi] >= 25.0):
                t_l = (not cd.h_day_ready[bi]) or cd.h_day_bull[bi]
                t_s = (not cd.h_day_ready[bi]) or cd.h_day_bear[bi]
                lo, hi = cd.h_bb_m[bi] - 1.8 * cd.h_bb_s[bi], cd.h_bb_m[bi] + 1.8 * cd.h_bb_s[bi]
                lo1, hi1 = cd.h_bb_m[bi - 1] - 1.8 * cd.h_bb_s[bi - 1], cd.h_bb_m[bi - 1] + 1.8 * cd.h_bb_s[bi - 1]
                e_l = (x.low <= lo or cd.b4h[bi - 1].low <= lo1) and min(cd.h_rsi7[bi], cd.h_rsi7[bi - 1]) <= 30.0
                e_s = (x.high >= hi or cd.b4h[bi - 1].high >= hi1) and max(cd.h_rsi7[bi], cd.h_rsi7[bi - 1]) >= 70.0
                if t_l and e_l and x.close > lo and x.close > x.open and cd.h_rsi7[bi] > cd.h_rsi7[bi - 1] and x.close >= cd.h_e200[bi]:
                    d, sl, tp_m, eng = 1, x.close - 2.0 * atr, 1.15, "V6"
                elif t_s and e_s and x.close < hi and x.close < x.open and cd.h_rsi7[bi] < cd.h_rsi7[bi - 1] and x.close <= cd.h_e200[bi]:
                    d, sl, tp_m, eng = -1, x.close + 2.0 * atr, 1.15, "V6"
            if d == 0 and not math.isnan(cd.hh40[bi]) and not math.isnan(cd.ll40[bi]):
                vol_ok = not math.isnan(cd.h_vol_sma20[bi]) and x.volume >= 1.2 * cd.h_vol_sma20[bi]
                if vol_ok and cd.h_day_ready[bi] and cd.h_day_bull[bi] and x.close > cd.hh40[bi] and x.close > cd.h_e200[bi]:
                    d, sl, tr_a, eng = 1, x.close - 2.0 * atr, 3.5, "DC"
                elif vol_ok and cd.h_day_ready[bi] and cd.h_day_bear[bi] and x.close < cd.ll40[bi] and x.close < cd.h_e200[bi]:
                    d, sl, tr_a, eng = -1, x.close + 2.0 * atr, 3.5, "DC"
            if d != 0:
                last_sig[sym] = bi
                sc = cd.h_rs63[bi] if not math.isnan(cd.h_rs63[bi]) else 0.0
                pending.append({"sym": sym, "eng": eng, "dir": d, "entry_ms": nxt.open_time_ms,
                                "entry_open": nxt.open, "sl": sl, "atr": atr, "tp_mult": tp_m,
                                "trail_atr": tr_a, "score": sc if d == 1 else -sc})

    yrs = len(all_ts) / (365.25 * 6.0)
    fin = prev_eq / 10000.0
    cagr = (fin ** (1.0 / yrs) - 1.0) * 100.0 if yrs > 0 else 0.0
    dd_pct = maxdd * 100.0
    calmar = cagr / dd_pct if dd_pct > 0 else 0.0
    return {
        "cagr_pct": round(cagr, 2),
        "maxdd_pct": round(dd_pct, 2),
        "calmar": round(calmar, 2),
        "maxuw_months": round(maxuw / (30.0 * 6.0), 1),
        "trades": trades,
        "wr_pct": round(wins / max(1, trades) * 100.0, 1),
        "t1_bars": t1_bars,
        "t2_bars": t2_bars,
        "rets": rets,
    }


def boot_paths(base_rets, block: int, horizon: int, runs: int = 2000, seed: int = 20261210, dyn_throttle=None):
    """移动块抽样；可选 dyn_throttle=(d1, d2, m1, m2) 在每条抽样路径上动态施加 H1 降档，诚实对比尾部回撤概率。"""
    rnd = random.Random(seed)
    n = len(base_rets)
    dds = []
    cagrs = []
    ann_bars = 252.0 if block == 30 else (365.25 * 6.0)
    yrs = horizon / ann_bars
    for _ in range(runs):
        seq = []
        while len(seq) < horizon:
            k = rnd.randrange(0, n - block)
            seq.extend(base_rets[k : k + block])
        eq = 1.0
        pk = 1.0
        mx = 0.0
        for r in seq[:horizon]:
            mult = 1.0
            if dyn_throttle is not None and pk > 0:
                d1, d2, m1, m2 = dyn_throttle
                cur_dd = (pk - eq) / pk
                if cur_dd >= d2:
                    mult = m2
                elif cur_dd >= d1:
                    mult = m1
            eq *= max(0.01, 1.0 + r * mult)
            if eq > pk:
                pk = eq
            dd = (pk - eq) / pk
            if dd > mx:
                mx = dd
        dds.append(mx * 100.0)
        cagrs.append((eq ** (1.0 / yrs) - 1.0) * 100.0)
    dds.sort()
    cagrs.sort()
    def q(arr, p):
        return round(arr[min(len(arr) - 1, int(p * len(arr)))], 2)
    return {
        "med_cagr": q(cagrs, 0.50),
        "p50_dd": q(dds, 0.50),
        "p95_dd": q(dds, 0.95),
        "p99_dd": q(dds, 0.99),
        "p_ge_35": round(sum(1 for d in dds if d >= 35.0) / runs * 100.0, 1),
        "p_ge_40": round(sum(1 for d in dds if d >= 40.0) / runs * 100.0, 1),
    }


def main():
    syms, tags, _ = ue.load_all()
    qqq = syms["QQQUSDT"]
    spy = syms["SPYUSDT"]
    vix = syms["VIX"]
    regimes = ue.macro_regimes(qqq, vix)
    spy63 = ue.spy_r63_map(spy)
    main34 = [syms[s] for s in sorted(tags) if "main34" in tags[s] and s != "VIX" and s in syms]
    hyb27 = [syms[s] for s in sorted(tags) if ("main34" in tags[s] or "legacy2000" in tags[s]) and s != "VIX" and s in syms]

    us_cfgs = [
        ("US_V0_NO_H1", UsH1Cfg("美股无H1基线")),
        ("US_H1_PROD_15_22", UsH1Cfg("美股现网H1(15/22+QQQ降档)", dd_throttle=True, d1=0.15, d2=0.22, r1=0.65, r2=0.35, c1=0.75, c2=0.50)),
        ("US_H1_SAT_ONLY_15_22", UsH1Cfg("美股H1仅降卫星(15/22,QQQ不降)", dd_throttle=True, d1=0.15, d2=0.22, r1=0.65, r2=0.35, c1=1.0, c2=1.0)),
        ("US_H1_RELAX_18_25", UsH1Cfg("美股宽松H1(18/25+QQQ 80/60)", dd_throttle=True, d1=0.18, d2=0.25, r1=0.65, r2=0.35, c1=0.80, c2=0.60)),
        ("US_R5_12_20", UsH1Cfg("第五轮测试版(12/20仅卫星)", dd_throttle=True, d1=0.12, d2=0.20, r1=0.65, r2=0.35, c1=1.0, c2=1.0)),
        ("US_V0_2X_STRESS", UsH1Cfg("美股无H1(2倍费+20bp滑)", fee_side=0.0010, slip_side=0.0020)),
        ("US_H1_PROD_2X_STRESS", UsH1Cfg("美股现网H1(2倍费+20bp滑)", fee_side=0.0010, slip_side=0.0020, dd_throttle=True, d1=0.15, d2=0.22, r1=0.65, r2=0.35, c1=0.75, c2=0.50)),
    ]

    us_out = {}
    print("=== 美股线现网 H1 真实参数独立复测 ===")
    us_base_rets_10 = None
    us_base_rets_27 = None
    for cid, c in us_cfgs:
        r10 = run_us_live_h1(main34, qqq, regimes, spy63, c, "2017-01-01", "2026-12-31")
        r27 = run_us_live_h1(hyb27, qqq, regimes, spy63, c, "2000-01-01", "2026-12-31")
        r00 = run_us_live_h1(hyb27, qqq, regimes, spy63, c, "2000-01-01", "2016-12-31")
        if cid == "US_V0_NO_H1":
            us_base_rets_10 = r10["rets"]
            us_base_rets_27 = r27["rets"]
        b10 = boot_paths(r10["rets"], block=30, horizon=1260, runs=2000)
        b27 = boot_paths(r27["rets"], block=30, horizon=1260, runs=2000)
        us_out[cid] = {
            "label": c.label,
            "m10": {k: v for k, v in r10.items() if k != "rets"},
            "m27": {k: v for k, v in r27.items() if k != "rets"},
            "m00_16": {k: v for k, v in r00.items() if k != "rets"},
            "boot10_static": b10,
            "boot27_static": b27,
        }
        print(
            f"  {cid:<22} | 10Y: {r10['cagr_pct']:5.2f}% / DD {r10['maxdd_pct']:5.2f}% / Cal {r10['calmar']:.2f} "
            f"| 27Y: {r27['cagr_pct']:5.2f}% / DD {r27['maxdd_pct']:5.2f}% / Cal {r27['calmar']:.2f} "
            f"| OOS: {r00['cagr_pct']:5.2f}% / DD {r00['maxdd_pct']:5.2f}% "
            f"| Boot27 P95={b27['p95_dd']:4.1f}% P>=35={b27['p_ge_35']:4.1f}%"
        )

    # Dynamic in-path bootstrap on US baseline returns (models H1 scaling dynamically during extreme bootstrapped drawdowns)
    us_dyn_boot = {
        "NO_H1_27Y": boot_paths(us_base_rets_27, block=30, horizon=1260, runs=2000, dyn_throttle=None),
        "H1_PROD_15_22_27Y": boot_paths(us_base_rets_27, block=30, horizon=1260, runs=2000, dyn_throttle=(0.15, 0.22, 0.70, 0.42)),
        "H1_RELAX_18_25_27Y": boot_paths(us_base_rets_27, block=30, horizon=1260, runs=2000, dyn_throttle=(0.18, 0.25, 0.72, 0.47)),
    }
    print("--- 美股动态路径块抽样 (27年路径, 5年窗口, 2000次) ---")
    for k, v in us_dyn_boot.items():
        print(f"  {k:<22} | 中位年化={v['med_cagr']:5.2f}% | P50={v['p50_dd']:4.1f}% | P95={v['p95_dd']:4.1f}% | P99={v['p99_dd']:4.1f}% | P>=35%={v['p_ge_35']:4.1f}% | P>=40%={v['p_ge_40']:4.1f}%")

    # Crypto section
    bars_c = ce.load_core6()
    fund_c = {s: ce.load_funding(s) for s in bars_c}
    t0 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    t1 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    cr_cfgs = [
        ("CR_143_NO_H1_20bp", "加密 1.43% 无H1 (20bp滑点)", 0.0143, 0.0020, False),
        ("CR_H1A_PROD_143_20bp", "加密 1.43% 现网H1a (18/28, 20bp)", 0.0143, 0.0020, True),
        ("CR_115_NO_H1_20bp", "加密 1.15% 无H1 (20bp滑点)", 0.0115, 0.0020, False),
        ("CR_H1B_115_20bp", "加密 1.15% H1b (18/28, 20bp)", 0.0115, 0.0020, True),
        ("CR_143_NO_H1_40bp", "加密 1.43% 无H1 (40bp压力)", 0.0143, 0.0040, False),
        ("CR_H1A_PROD_143_40bp", "加密 1.43% 现网H1a (40bp压力)", 0.0143, 0.0040, True),
        ("CR_115_NO_H1_40bp", "加密 1.15% 无H1 (40bp压力)", 0.0115, 0.0040, False),
        ("CR_H1B_115_40bp", "加密 1.15% H1b (40bp压力)", 0.0115, 0.0040, True),
    ]
    cr_out = {}
    cr_base_143_rets = None
    cr_base_115_rets = None
    print("\n=== 加密线现网 H1a / H1b 真实参数独立复测 (2021-2026) ===")
    for cid, lbl, r_pct, sl_s, use_h1 in cr_cfgs:
        rc = run_crypto_h1(bars_c, fund_c, t0, t1, r_pct, sl_s, use_h1)
        if cid == "CR_143_NO_H1_20bp":
            cr_base_143_rets = rc["rets"]
        elif cid == "CR_115_NO_H1_20bp":
            cr_base_115_rets = rc["rets"]
        bc = boot_paths(rc["rets"], block=180, horizon=int(5 * 365.25 * 6), runs=2000)
        cr_out[cid] = {
            "label": lbl,
            "hist": {k: v for k, v in rc.items() if k != "rets"},
            "boot_static": bc,
        }
        print(
            f"  {cid:<24} | 年化={rc['cagr_pct']:5.2f}% | DD={rc['maxdd_pct']:5.2f}% | Cal={rc['calmar']:.2f} "
            f"| UW={rc['maxuw_months']:4.1f}m | 笔={rc['trades']:3d} | 静态Boot P95={bc['p95_dd']:4.1f}% P>=40={bc['p_ge_40']:4.1f}%"
        )

    cr_dyn_boot = {
        "CR_143_NO_H1_DYN": boot_paths(cr_base_143_rets, block=180, horizon=int(5 * 365.25 * 6), runs=2000, dyn_throttle=None),
        "CR_143_H1A_DYN": boot_paths(cr_base_143_rets, block=180, horizon=int(5 * 365.25 * 6), runs=2000, dyn_throttle=(0.18, 0.28, 0.65, 0.35)),
        "CR_115_NO_H1_DYN": boot_paths(cr_base_115_rets, block=180, horizon=int(5 * 365.25 * 6), runs=2000, dyn_throttle=None),
        "CR_115_H1B_DYN": boot_paths(cr_base_115_rets, block=180, horizon=int(5 * 365.25 * 6), runs=2000, dyn_throttle=(0.18, 0.28, 0.65, 0.35)),
    }
    print("--- 加密动态路径块抽样 (5年窗口, 180根4H块, 2000次) ---")
    for k, v in cr_dyn_boot.items():
        print(f"  {k:<22} | 中位年化={v['med_cagr']:5.2f}% | P50={v['p50_dd']:4.1f}% | P95={v['p95_dd']:4.1f}% | P99={v['p99_dd']:4.1f}% | P>=35%={v['p_ge_35']:4.1f}% | P>=40%={v['p_ge_40']:4.1f}%")

    out_path = os.path.join(os.path.dirname(__file__), "prod_h1_verification.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"us": us_out, "us_dyn_boot": us_dyn_boot, "crypto": cr_out, "crypto_dyn_boot": cr_dyn_boot}, f, ensure_ascii=False, indent=2)
    print(f"\n✅ 复测结果已保存 -> {out_path}")


if __name__ == "__main__":
    main()
