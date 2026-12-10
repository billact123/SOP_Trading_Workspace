"""独立洁净室审计引擎（加密线）：仅复用已逐行核对的指标预处理，组合撮合自行实现。"""
from __future__ import annotations

import bisect
import csv
import json
import math
import os
import random
import sys
from datetime import datetime, timezone

ROOT = r"D:/WORKING/SOP_Trading_Workspace"
sys.path.insert(0, ROOT)
from bot.core.strategy_crypto_v7 import Bar4H, CoinPrecomputed, aggregate_utc_daily  # noqa: E402

D4 = os.path.join(ROOT, "backtest", "data", "v6_longterm")
FUND = os.path.join(ROOT, "backtest", "data", "crypto_v8_audit")
CORE6 = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "LINKUSDT", "SUIUSDT"]


def load4h(path):
    out = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        for row in r:
            ot = int(row["open_time"])
            ct = int(row["close_time"])
            out.append(make(ot, ct, float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"]), float(row["volume"])))
    return out


def make(ot, ct, o, h, l, c, v):
    dt = datetime.fromtimestamp(ot / 1000.0, tz=timezone.utc)
    return Bar4H(ot, ct, o, h, l, c, v, dt.year * 10000 + dt.month * 100 + dt.day, dt.strftime("%Y-%m-%d"), dt.weekday() >= 5)


def load_funding(sym):
    p = os.path.join(FUND, f"funding_{sym}.csv")
    times, rates = [], []
    if not os.path.exists(p):
        return times, rates
    with open(p, encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        for row in r:
            times.append(int(row["fundingTime"]))
            rates.append(float(row["fundingRate"]))
    return times, rates


def load_core6():
    bars = {}
    for s in CORE6:
        p = os.path.join(D4, f"crypto_{s}_4h.csv")
        if os.path.exists(p):
            bars[s] = load4h(p)
    return bars


def run(bars_by_sym, funding_by_sym, start_ms, end_ms, cfg):
    btc_1d = aggregate_utc_daily(bars_by_sym["BTCUSDT"])
    coins = {s: CoinPrecomputed(s, b, btc_1d) for s, b in bars_by_sym.items()}
    all_ts = sorted({b.open_time_ms for bl in bars_by_sym.values() for b in bl if start_ms <= b.open_time_ms < end_ms})

    eq = 10000.0
    peak = eq
    maxdd = 0.0
    trades = 0
    wins = 0
    open_map = {}
    pending = []
    last_sig = {}
    eq_series = []
    rets = []
    prev_eq = eq
    trips = 0
    latched = False
    total_funding = 0.0
    gross_win = 0.0
    gross_loss = 0.0
    engine_counts = {"V6": 0, "DC": 0}
    peak_i = 0
    maxuw = 0
    sum_heat = 0.0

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
        if latched and cfg["breaker_dd"] > 0:
            # resume never in-sample unless drawdown recovers; simple: stay latched
            pass

        if pending and not latched:
            due = sorted([p for p in pending if p["entry_ms"] == ts], key=lambda x: -x["score"])
            pending = [p for p in pending if p["entry_ms"] > ts]
            for c in due:
                if c["sym"] in open_map or len(open_map) >= cfg["max_slots"]:
                    continue
                d = c["dir"]
                ent = c["entry_open"]
                dist = (ent - c["sl"]) if d == 1 else (c["sl"] - ent)
                if dist <= 0 or dist < 0.5 * c["atr"] or dist > 5.0 * c["atr"]:
                    continue
                cur_not = sum(p["notional"] for p in open_map.values())
                avail = eq * cfg["max_total_lev"] - cur_not
                if avail <= 50:
                    continue
                r_usd = eq * cfg["risk_pct"]
                raw_not = (r_usd / dist) * ent
                cap = min(eq * cfg["max_single"], avail)
                notional = min(raw_not, cap)
                qty = notional / ent
                if qty <= 0 or notional < 20:
                    continue
                tp = (ent + d * c["tp_mult"] * dist) if c["tp_mult"] > 0 else 0.0
                open_map[c["sym"]] = {"sym": c["sym"], "eng": c["eng"], "dir": d, "entry_ms": ts,
                                      "entry": ent, "cur_sl": c["sl"], "qty": qty, "notional": notional,
                                      "tp": tp, "trail": c["trail_atr"], "peak": ent, "risk_pct": r_usd / eq}
                engine_counts[c["eng"]] += 1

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
                    ex = ex * (1 - cfg["sl_slip"]) if p["dir"] == 1 else ex * (1 + cfg["sl_slip"])
                gross = p["dir"] * p["qty"] * (ex - p["entry"])
                fees = p["qty"] * (p["entry"] + ex) * cfg["fee_side"]
                fund = funding_of(sym, p["entry_ms"], bar.close_time_ms, p["dir"], p["notional"])
                total_funding += fund
                eq += gross - fees - fund
                trades += 1
                if gross - fees - fund > 0:
                    wins += 1
                    gross_win += gross - fees - fund
                else:
                    gross_loss += -(gross - fees - fund)
                to_close.append(sym)
        for s in to_close:
            del open_map[s]

        mtm = eq
        heat = 0.0
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                mtm += p["dir"] * p["qty"] * (cd.b4h[bi].close - p["entry"])
            heat += p["risk_pct"]
        sum_heat += heat
        if mtm > peak:
            peak = mtm
            peak_i = di
        dd = (peak - mtm) / peak if peak > 0 else 0.0
        if dd > maxdd:
            maxdd = dd
        if di - peak_i > maxuw:
            maxuw = di - peak_i

        if cfg["breaker_dd"] > 0 and (not latched) and dd >= cfg["breaker_dd"]:
            latched = True
            trips += 1

        eq_series.append(mtm)
        if di > 0:
            rets.append((mtm - prev_eq) / prev_eq)
        prev_eq = mtm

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
            sl = 0.0
            tp_m = 0.0
            tr_a = 0.0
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
                pending.append({"sym": sym, "eng": eng, "dir": d, "entry_ms": nxt.open_time_ms,
                                "entry_open": nxt.open, "sl": sl, "atr": atr,
                                "score": cd.h_rs63[bi] if d == 1 else -cd.h_rs63[bi],
                                "tp_mult": tp_m, "trail_atr": tr_a})

    return {"eq": eq_series, "rets": rets, "trades": trades, "wins": wins, "trips": trips,
            "maxdd": maxdd, "maxuw": maxuw, "funding": total_funding,
            "gross_win": gross_win, "gross_loss": gross_loss,
            "avg_heat": sum_heat / max(1, len(all_ts)), "engine_counts": engine_counts}


def metrics(r):
    eq = r["eq"]
    rets = r["rets"]
    n = len(eq)
    yrs = max(0.25, n / 2190.0)  # 4H bars per year
    fin = eq[-1]
    cagr = (fin / 10000.0) ** (1.0 / yrs) - 1.0
    maxdd = r["maxdd"]
    pk = eq[0]
    dds = []
    for v in eq:
        pk = max(pk, v)
        dds.append((pk - v) / pk)
    ulcer = math.sqrt(sum(d * d for d in dds) / len(dds))
    m = sum(rets) / len(rets)
    sd = math.sqrt(sum((x - m) ** 2 for x in rets) / len(rets))
    sharpe = m / sd * math.sqrt(2190) if sd > 1e-12 else 0.0
    dn = [x for x in rets if x < 0]
    dsd = math.sqrt(sum(x * x for x in dn) / len(dn)) if dn else 0.0
    sortino = m / dsd * math.sqrt(2190) if dsd > 1e-12 else 0.0
    return {"ret_pct": (fin / 10000 - 1) * 100, "cagr_pct": cagr * 100, "maxdd_pct": maxdd * 100,
            "calmar": cagr * 100 / (maxdd * 100) if maxdd > 1e-9 else 0,
            "sharpe": sharpe, "sortino": sortino, "ulcer": ulcer * 100,
            "maxuw_months": r["maxuw"] / 152.0, "trades": r["trades"],
            "wr_pct": r["wins"] / max(1, r["trades"]) * 100,
            "pf": r["gross_win"] / r["gross_loss"] if r["gross_loss"] > 0 else 99,
            "funding_usd": r["funding"], "trips": r["trips"], "avg_heat_pct": r["avg_heat"] * 100}


def boot(rets, block=180, runs=2000, horizon=5475, seed=11):
    rnd = random.Random(seed)
    n = len(rets)
    dds = []
    for _ in range(runs):
        seq = []
        while len(seq) < horizon:
            k = rnd.randrange(0, n - block)
            seq.extend(rets[k:k + block])
        eq = 1.0
        pk = 1.0
        mx = 0.0
        for x in seq[:horizon]:
            eq *= (1 + x)
            pk = max(pk, eq)
            mx = max(mx, (pk - eq) / pk)
        dds.append(mx)
    dds.sort()
    q = lambda p: dds[min(len(dds) - 1, int(p * len(dds)))] * 100
    return {"p50": q(.5), "p90": q(.9), "p95": q(.95), "p99": q(.99),
            "prob_ge_25": sum(1 for d in dds if d >= .25) / len(dds) * 100,
            "prob_ge_35": sum(1 for d in dds if d >= .35) / len(dds) * 100,
            "prob_ge_40": sum(1 for d in dds if d >= .40) / len(dds) * 100}


if __name__ == "__main__":
    bars = load_core6()
    fund = {s: load_funding(s) for s in bars}
    start = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    end = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    BASE = dict(max_slots=3, risk_pct=0.0143, max_single=0.714, max_total_lev=3.0,
                fee_side=0.0005, sl_slip=0.0020, breaker_dd=0.40)
    out = {}
    for name, over in [
        ("base_1_43", {}),
        ("risk_1_07", {"risk_pct": 0.0107}),
        ("risk_1_20", {"risk_pct": 0.0120}),
        ("risk_1_60", {"risk_pct": 0.0160}),
        ("slip_0", {"sl_slip": 0.0}),
        ("slip_40bp", {"sl_slip": 0.0040}),
        ("fee_2x", {"fee_side": 0.0010}),
        ("slots_2", {"max_slots": 2}),
        ("slots_4", {"max_slots": 4}),
        ("lev_2x", {"max_total_lev": 2.0, "max_single": 0.55}),
        ("tp_1_5R", None),
        ("no_breaker", {"breaker_dd": 0.0}),
        ("breaker_35", {"breaker_dd": 0.35}),
    ]:
        if over is None:
            continue
        cfg = dict(BASE)
        cfg.update(over)
        r = run(bars, fund, start, end, cfg)
        m = metrics(r)
        out[name] = m
        print(name, json.dumps({k: round(v, 2) if isinstance(v, float) else v for k, v in m.items()}), flush=True)
    b = boot(run(bars, fund, start, end, BASE)["rets"])
    out["boot_base"] = b
    print("boot_base", json.dumps({k: round(v, 1) for k, v in b.items()}))
    json.dump(out, open(os.path.join(os.path.dirname(__file__), "crypto.json"), "w"), indent=1)
