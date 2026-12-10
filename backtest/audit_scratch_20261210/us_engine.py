"""独立洁净室审计引擎（美股线）：不 import 任何 bot/ 或既有回测代码。

复刻对象：run_us_v4_27y_and_breaker_cert.ps1 的 RunDailyMtm 组合撮合，
并额外提供：
  - "cert"  口径（C# 认证引擎原样）：sigA = close>hh40 & close>ema200，无 close>open
  - "live"  口径（Pine v4 / bot strategy_us_v3b）：close>hh40 & close>ema100 & close>open
用于量化三端口径漂移。
"""
from __future__ import annotations

import csv
import json
import math
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone

DATA = os.path.join(os.path.dirname(__file__), "..", "data", "us_27y_audit")


def load_csv(path):
    bars = []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        for row in r:
            ot = int(row["open_time"])
            dt = datetime.fromtimestamp(ot / 1000.0, tz=timezone.utc)
            bars.append(
                {
                    "ot": ot,
                    "date": dt.strftime("%Y-%m-%d"),
                    "year": dt.year,
                    "open": float(row["open"]),
                    "high": float(row["high"]),
                    "low": float(row["low"]),
                    "close": float(row["close"]),
                    "volume": float(row["volume"]),
                }
            )
    return bars


def sma(src, n):
    out = [math.nan] * len(src)
    s = 0.0
    for i, x in enumerate(src):
        s += x
        if i >= n:
            s -= src[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ema(src, n):
    out = [math.nan] * len(src)
    if len(src) < n:
        return out
    prev = sum(src[:n]) / n
    out[n - 1] = prev
    a = 2.0 / (n + 1.0)
    for i in range(n, len(src)):
        prev = a * src[i] + (1 - a) * prev
        out[i] = prev
    return out


def atr(bars, n=14):
    m = len(bars)
    tr = [0.0] * m
    for i in range(m):
        if i == 0:
            tr[i] = bars[i]["high"] - bars[i]["low"]
        else:
            pc = bars[i - 1]["close"]
            tr[i] = max(bars[i]["high"] - bars[i]["low"], abs(bars[i]["high"] - pc), abs(bars[i]["low"] - pc))
    out = [math.nan] * m
    if m < n:
        return out
    r = sum(tr[:n]) / n
    out[n - 1] = r
    for i in range(n, m):
        r = (r * (n - 1) + tr[i]) / n
        out[i] = r
    return out


def rsi(src, n):
    m = len(src)
    out = [math.nan] * m
    if m <= n:
        return out
    ag = al = 0.0
    for i in range(1, n + 1):
        d = src[i] - src[i - 1]
        if d > 0:
            ag += d
        else:
            al += -d
    ag /= n
    al /= n
    out[n] = 100.0 if al == 0 else (0.0 if ag == 0 else 100.0 - 100.0 / (1 + ag / al))
    for i in range(n + 1, m):
        d = src[i] - src[i - 1]
        ag = (ag * (n - 1) + (d if d > 0 else 0.0)) / n
        al = (al * (n - 1) + (-d if d < 0 else 0.0)) / n
        out[i] = 100.0 if al == 0 else (0.0 if ag == 0 else 100.0 - 100.0 / (1 + ag / al))
    return out


def highest_prev(src, n):
    out = [math.nan] * len(src)
    for i in range(n, len(src)):
        out[i] = max(src[i - n : i])
    return out


@dataclass
class Sym:
    symbol: str
    cat: str
    bars: list
    close: list
    high: list
    low: list
    vol: list
    sma5: list
    ema20: list
    ema50: list
    ema100: list
    ema200: list
    atr14: list
    rsi2: list
    rsi7: list
    hh40: list
    volsma20: list
    atrpct: list
    by_date: dict = field(default_factory=dict)


def build(symbol, cat, bars):
    c = [b["close"] for b in bars]
    h = [b["high"] for b in bars]
    l = [b["low"] for b in bars]
    v = [b["volume"] for b in bars]
    a = atr(bars, 14)
    s = Sym(
        symbol=symbol, cat=cat, bars=bars, close=c, high=h, low=l, vol=v,
        sma5=sma(c, 5), ema20=ema(c, 20), ema50=ema(c, 50), ema100=ema(c, 100),
        ema200=ema(c, 200), atr14=a, rsi2=rsi(c, 2), rsi7=rsi(c, 7),
        hh40=highest_prev(h, 40), volsma20=sma(v, 20),
        atrpct=[(a[i] / c[i] * 100.0) if (not math.isnan(a[i]) and c[i] > 0) else math.nan for i in range(len(c))],
    )
    s.by_date = {b["date"]: i for i, b in enumerate(bars)}
    return s


def macro_regimes(qqq: Sym, vix: Sym, vix_thr=28.0):
    e50 = qqq.ema50
    e200 = qqq.ema200
    reg = {}
    vmap = vix.by_date
    for i, b in enumerate(qqq.bars):
        ds = b["date"]
        if math.isnan(e50[i]) or math.isnan(e200[i]):
            reg[ds] = 2
            continue
        vi = vmap.get(ds)
        vix_high = (vi is not None) and (vix[i] < 0) if False else False
        if vi is not None:
            vix_high = vix.close[vi] >= vix_thr
        else:
            vix_high = False
        qc = b["close"]
        if qc < e200[i] and e50[i] < e200[i]:
            reg[ds] = -1
        elif qc > e50[i] and e50[i] > e200[i] and not vix_high:
            reg[ds] = 2
        else:
            reg[ds] = 1
    return reg


def spy_r63_map(spy: Sym):
    out = {}
    c = spy.close
    for i, b in enumerate(spy.bars):
        out[b["date"]] = (c[i] / c[i - 63] - 1.0) if (i >= 63 and c[i - 63] > 0) else math.nan
    return out


@dataclass
class Cfg:
    risk_pct: float = 0.015
    max_single_pct: float = 0.50
    max_total_lev: float = 1.0
    enable_b: bool = False
    core_enabled: bool = True
    deadband: float = 0.05
    min_atr_pct: float = 2.5
    dc_trail_atr: float = 3.5
    fee_side: float = 0.0005
    breaker_dd: float = 0.0
    breaker_core_mult: float = 1.0
    resume_days: int = 20
    cooldown: int = 3
    entry_mode: str = "cert"          # cert | live
    heat_cap: float = 0.0             # 组合总在险风险上限（0=关闭）
    dd_throttle: bool = False         # 渐进式回撤降档
    throttle_d1: float = 0.12
    throttle_d2: float = 0.20
    throttle_m1: float = 0.65
    throttle_m2: float = 0.35
    throttle_proba: bool = False
    min_price_dollar: float = 0.0     # 低价股过滤（美元）
    pit_universe: dict | None = None  # {date: set(symbol)} 按时点选池
    slip_side: float = 0.0            # 单边滑点（如 0.0020 = 20bp）
    enable_c: bool = True             # 引擎 C 开关（消融实验）


def run(pool, qqq, regimes, spy63, cfg: Cfg, start, end, track_daily=True):
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in pool}
    cash = 10000.0
    core_qty = 0.0
    active = {}   # sym -> pos
    last_sig = {}
    pending = []
    peak = 10000.0
    maxdd = 0.0
    peak_i = 0
    maxuw = 0
    trades = 0
    sat_entries = 0
    core_rebals = 0
    trips = 0
    latched = False
    latched_days = 0
    eq_series = []
    rets = []
    prev_eq = 10000.0
    sum_util = 0.0
    sum_qqq = 0.0
    heat_violations = 0
    blocked_by_heat = 0
    pnl_by_sym = {}
    pnl_by_eng = {}
    wins = 0
    loss = 0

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
            q_ = active[sym]["qty"]
            px_ = us.bars[si]["open"] * (1 - cfg.slip_side)
            pnl_ = q_ * px_ * (1 - cfg.fee_side) - q_ * active[sym]["entry"] * (1 + cfg.fee_side)
            pnl_by_sym[sym] = pnl_by_sym.get(sym, 0.0) + pnl_
            pnl_by_eng[active[sym]["eng"]] = pnl_by_eng.get(active[sym]["eng"], 0.0) + pnl_
            if pnl_ > 0:
                wins += 1
                loss += 0
            else:
                loss += 1
            cash += q_ * px_ * (1 - cfg.fee_side)
            del active[sym]
            trades += 1

        # 2) bear shield liquidation
        sh_frac = 1.0 if prev_reg == 2 else (0.5 if prev_reg == 1 else 0.0)
        if cfg.core_enabled and sh_frac <= 0.0 and core_qty > 0:
            cash += core_qty * qb["open"] * (1 - cfg.fee_side)
            core_qty = 0.0
            core_rebals += 1

        # 3) breaker recovery
        if latched:
            latched_days += 1
            if latched_days >= cfg.resume_days and prev_reg == 2:
                latched = False
                open_eq = cash + core_qty * qb["open"]
                for p in active.values():
                    us = by[p["symbol"]]
                    si = us.by_date.get(ds)
                    px = us.bars[si]["open"] if si is not None else p["entry"]
                    open_eq += p["qty"] * px
                peak = open_eq

        # 4) entries at open
        if (not latched) and pending:
            open_eq = cash + core_qty * qb["open"]
            sat_not = 0.0
            for p in active.values():
                us = by[p["symbol"]]
                si = us.by_date.get(ds)
                px = us.bars[si]["open"] if si is not None else p["entry"]
                open_eq += p["qty"] * px
                sat_not += p["qty"] * px
            base_eq = open_eq

            # dynamic throttle multiplier
            risk_mult = 1.0
            if cfg.dd_throttle:
                dd_now = (peak - open_eq) / peak if peak > 0 else 0.0
                if dd_now >= cfg.throttle_d2:
                    risk_mult = cfg.throttle_m2
                elif dd_now >= cfg.throttle_d1:
                    risk_mult = cfg.throttle_m1
                if cfg.throttle_proba:
                    risk_mult = min(risk_mult, 0.50)

            pending.sort(key=lambda x: -x["rs"])
            cntA = sum(1 for p in active.values() if p["eng"] == "A")
            cntB = sum(1 for p in active.values() if p["eng"] == "B")
            cntC = sum(1 for p in active.values() if p["eng"] == "C")
            # portfolio heat: sum of open risk as % of equity
            heat = sum(p["risk_pct"] for p in active.values())
            for c in pending:
                if c["symbol"] in active or len(active) >= 8:
                    continue
                if c["eng"] == "A" and cntA >= 4:
                    continue
                if c["eng"] == "B" and cntB >= (2 if cfg.enable_b else 0):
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
                if cfg.min_price_dollar > 0 and ent < cfg.min_price_dollar:
                    continue
                if cfg.pit_universe is not None:
                    allowed = cfg.pit_universe.get(ds)
                    if allowed is not None and c["symbol"] not in allowed:
                        continue
                # heat gate
                this_risk_pct = cfg.risk_pct * risk_mult
                if cfg.heat_cap > 0 and (heat + this_risk_pct) > cfg.heat_cap + 1e-12:
                    blocked_by_heat += 1
                    continue
                risk_usd = base_eq * this_risk_pct
                target = min((risk_usd / sd) * ent, min(base_eq * cfg.max_single_pct, max(0.0, base_eq * cfg.max_total_lev - sat_not)))
                if target < 50.0:
                    continue
                need = target * (1 + cfg.fee_side)
                if cash < need and cfg.core_enabled and core_qty > 0:
                    deficit = need - cash
                    sq = min(core_qty, deficit / (qb["open"] * (1 - cfg.fee_side)))
                    if sq > 0:
                        cash += sq * qb["open"] * (1 - cfg.fee_side)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0
                        core_rebals += 1
                afford = cash / (1 + cfg.fee_side)
                final = min(target, afford)
                if final < 50.0:
                    continue
                qty = final / ent
                cash -= final * (1 + cfg.fee_side)
                active[c["symbol"]] = {
                    "symbol": c["symbol"], "eng": c["eng"], "qty": qty, "entry": ent,
                    "sl": c["sl"], "cur_sl": c["sl"], "peak": ent, "tp": c["tp"],
                    "entry_i": si, "hold": 0, "pending_exit": False,
                    "risk_pct": (this_risk_pct if False else risk_usd / max(base_eq, 1e-9)),
                }
                sat_not += final
                heat += risk_usd / max(base_eq, 1e-9)
                sat_entries += 1
                if c["eng"] == "A":
                    cntA += 1
                elif c["eng"] == "B":
                    cntB += 1
                else:
                    cntC += 1
                if cfg.heat_cap > 0:
                    heat_violations = max(heat_violations, 0)
        pending = []

        # 5) QQQ core sweep
        if cfg.core_enabled and not latched and sh_frac > 0:
            open_eq = cash + core_qty * qb["open"]
            sat_val = 0.0
            for p in active.values():
                us = by[p["symbol"]]
                si = us.by_date.get(ds)
                px = us.bars[si]["open"] if si is not None else p["entry"]
                open_eq += p["qty"] * px
                sat_val += p["qty"] * px
            cur_q = core_qty * qb["open"]
            free = max(0.0, open_eq - sat_val)
            tgt = free * sh_frac
            diff = tgt - cur_q
            if (cur_q <= 1e-6 and tgt >= cfg.deadband * open_eq) or abs(diff) >= cfg.deadband * open_eq:
                if diff > 0:
                    buy = min(diff, cash / (1 + cfg.fee_side))
                    if buy >= 50.0:
                        core_qty += buy / qb["open"]
                        cash -= buy * (1 + cfg.fee_side)
                        core_rebals += 1
                elif core_qty > 0:
                    sell = min(-diff, cur_q)
                    sq = min(core_qty, sell / qb["open"])
                    if sq > 0:
                        cash += sq * qb["open"] * (1 - cfg.fee_side)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0
                        core_rebals += 1

        # 6) intrabar SL/TP
        closed = []
        for sym, p in active.items():
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None or si <= p["entry_i"]:
                continue
            b = us.bars[si]
            hit_sl = b["low"] <= p["cur_sl"]
            hit_tp = p["tp"] > 0 and b["high"] >= p["tp"]
            if hit_sl or hit_tp:
                if hit_sl and hit_tp:
                    # 保守假设：同一根 K 先触发止损（与 C# 的 hitSl 优先一致）
                    ex = min(b["open"], p["cur_sl"]) if b["open"] <= p["cur_sl"] else p["cur_sl"]
                elif hit_sl:
                    ex = min(b["open"], p["cur_sl"]) if b["open"] <= p["cur_sl"] else p["cur_sl"]
                else:
                    ex = max(b["open"], p["tp"]) if b["open"] >= p["tp"] else p["tp"]
                ex *= (1.0 - cfg.slip_side)
                pnl_ = p["qty"] * ex * (1 - cfg.fee_side) - p["qty"] * p["entry"] * (1 + cfg.fee_side)
                pnl_by_sym[sym] = pnl_by_sym.get(sym, 0.0) + pnl_
                pnl_by_eng[p["eng"]] = pnl_by_eng.get(p["eng"], 0.0) + pnl_
                if pnl_ > 0:
                    wins += 1
                else:
                    loss += 1
                cash += p["qty"] * ex * (1 - cfg.fee_side)
                closed.append(sym)
                trades += 1
        for s in closed:
            del active[s]

        # 7) close MTM + breaker
        close_eq = cash + core_qty * qb["close"]
        close_sat = 0.0
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            px = us.bars[si]["close"] if si is not None else p["entry"]
            close_eq += p["qty"] * px
            close_sat += p["qty"] * px
        if close_eq > peak:
            peak = close_eq
            peak_i = di
        dd = (peak - close_eq) / peak if peak > 0 else 0.0
        if dd > maxdd:
            maxdd = dd
        if di - peak_i > maxuw:
            maxuw = di - peak_i
        qv = core_qty * qb["close"]
        if close_eq > 0:
            sum_util += (close_sat + qv) / close_eq
            sum_qqq += qv / close_eq
        eq_series.append(close_eq)
        if di > 0:
            rets.append((close_eq - prev_eq) / prev_eq)
        prev_eq = close_eq

        if cfg.breaker_dd > 0 and (not latched) and dd >= cfg.breaker_dd:
            latched = True
            trips += 1
            latched_days = 0
            if cfg.core_enabled and core_qty > 0 and cfg.breaker_core_mult < 0.999:
                keep = max(0.0, cfg.breaker_core_mult)
                sq = core_qty * (1 - keep)
                if sq > 0:
                    cash += sq * qb["close"] * (1 - cfg.fee_side)
                    core_qty -= sq
                    if core_qty < 1e-8:
                        core_qty = 0.0
                    core_rebals += 1

        # 8) post-close updates + signals
        for us in pool:
            si = us.by_date.get(ds)
            if si is None:
                continue
            b = us.bars[si]
            p = active.get(us.symbol)
            if p is not None:
                if si > p["entry_i"]:
                    p["hold"] += 1
                    if p["eng"] == "A" and not math.isnan(us.atr14[si]):
                        if b["high"] > p["peak"]:
                            p["peak"] = b["high"]
                        nsl = p["peak"] - cfg.dc_trail_atr * us.atr14[si]
                        if nsl > p["cur_sl"]:
                            p["cur_sl"] = nsl
                    elif p["eng"] == "C":
                        if (not math.isnan(us.sma5[si]) and b["close"] > us.sma5[si]) or p["hold"] >= 10:
                            p["pending_exit"] = True
                continue
            if latched:
                continue
            if cfg.core_enabled and us.symbol == "QQQUSDT":
                continue
            if si < 200 or math.isnan(us.ema200[si]) or math.isnan(us.atr14[si]) or us.atr14[si] <= 0:
                continue
            if math.isnan(us.hh40[si]) or math.isnan(us.rsi2[si]) or math.isnan(us.sma5[si]):
                continue
            if math.isnan(us.atrpct[si]) or us.atrpct[si] < cfg.min_atr_pct:
                continue
            ls = last_sig.get(us.symbol)
            if ls is not None and (di - ls < cfg.cooldown):
                continue

            reg = regimes.get(ds, 2)
            myr = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
            spr = spy63.get(ds, math.nan)
            rs_ok = math.isnan(spr) or (not math.isnan(myr) and myr >= spr)
            rs_val = (myr - spr) if (not math.isnan(myr) and not math.isnan(spr)) else 0.0
            is_etf = us.cat == "etf_pos"
            reg1_ok = (reg != 1) or (rs_val >= 0.15)
            vol_ok = (not math.isnan(us.volsma20[si])) and us.volsma20[si] > 0 and b["volume"] >= 1.2 * us.volsma20[si]

            sigA = False
            if (not is_etf) and reg >= 1 and reg1_ok and vol_ok and rs_ok and b["close"] > us.hh40[si]:
                if cfg.entry_mode == "cert":
                    sigA = b["close"] > us.ema200[si]
                else:
                    sigA = b["close"] > us.ema100[si] and b["close"] > b["open"]
            sigB = cfg.enable_b and is_etf and reg == 2 and b["close"] > us.ema100[si] and us.ema50[si] > us.ema100[si] and rs_ok and b["low"] <= us.ema20[si] and b["close"] > us.ema20[si] and b["close"] > b["open"] and (not math.isnan(us.rsi7[si])) and us.rsi7[si] < 40.0
            sigC = cfg.enable_c and reg == 2 and b["close"] > us.ema200[si] and us.rsi2[si] <= 3.0

            if sigA:
                pending.append({"symbol": us.symbol, "eng": "A", "sl": b["close"] - 2.0 * us.atr14[si], "atr": us.atr14[si], "rs": rs_val, "tp": 0.0})
                last_sig[us.symbol] = di
            elif sigB:
                pending.append({"symbol": us.symbol, "eng": "B", "sl": b["low"] - 1.5 * us.atr14[si], "atr": us.atr14[si], "rs": rs_val, "tp": b["close"] + 2.5 * (b["close"] - (b["low"] - 1.5 * us.atr14[si]))})
                last_sig[us.symbol] = di
            elif sigC:
                pending.append({"symbol": us.symbol, "eng": "C", "sl": b["close"] - 3.0 * us.atr14[si], "atr": us.atr14[si], "rs": rs_val, "tp": 0.0})
                last_sig[us.symbol] = di

    return {
        "trades": trades, "sat_entries": sat_entries, "core_rebals": core_rebals,
        "trips": trips, "eq": eq_series, "rets": rets, "dates": dates,
        "maxdd": maxdd, "maxuw_days": maxuw,
        "avg_util": (sum_util / len(dates) * 100) if dates else 0.0,
        "avg_qqq": (sum_qqq / len(dates) * 100) if dates else 0.0,
        "heat_blocked": blocked_by_heat,
        "pnl_by_sym": pnl_by_sym, "pnl_by_eng": pnl_by_eng,
        "wins": wins, "losses": loss,
    }


def metrics(res, rf=0.0):
    eq = res["eq"]
    rets = res["rets"]
    if not eq:
        return {}
    n = len(eq)
    yrs = max(0.25, n / 252.0)
    fin = eq[-1]
    ret = fin / 10000.0 - 1.0
    cagr = (fin / 10000.0) ** (1.0 / yrs) - 1.0
    maxdd = res["maxdd"]
    peak = eq[0]
    dds = []
    for v in eq:
        peak = max(peak, v)
        dds.append((peak - v) / peak)
    ulcer = math.sqrt(sum(d * d for d in dds) / len(dds)) if dds else 0.0
    mean = sum(rets) / len(rets) if rets else 0.0
    sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets)) if rets else 0.0
    sharpe = (mean / sd * math.sqrt(252)) if sd > 1e-12 else 0.0
    dn = [r for r in rets if r < 0]
    dsd = math.sqrt(sum(r * r for r in dn) / len(dn)) if dn else 0.0
    sortino = (mean / dsd * math.sqrt(252)) if dsd > 1e-12 else 0.0
    srt = sorted(rets)
    def cvar(q):
        k = max(1, int(len(srt) * (1 - q)))
        tail = srt[:k]
        return sum(tail) / len(tail) if tail else 0.0
    # yearly
    ds = res["dates"]
    yearly = {}
    yr_open = {}
    for i, d in enumerate(ds):
        y = d[:4]
        if y not in yr_open:
            yr_open[y] = eq[i - 1] if i > 0 else 10000.0
        yearly[y] = eq[i]
    yr_ret = {y: (yearly[y] / yr_open[y] - 1.0) * 100 for y in yearly if yr_open[y] > 0}
    pnl = res.get("pnl_by_sym", {})
    tot = sum(pnl.values())
    top = sorted(pnl.items(), key=lambda x: -x[1])
    top2 = sum(v for _, v in top[:2])
    return {
        "ret_pct": ret * 100, "cagr_pct": cagr * 100, "maxdd_pct": maxdd * 100,
        "calmar": (cagr * 100 / (maxdd * 100)) if maxdd > 1e-9 else 0.0,
        "sharpe": sharpe, "sortino": sortino, "ulcer": ulcer * 100,
        "maxuw_days": res["maxuw_days"], "maxuw_months": res["maxuw_days"] / 21.0,
        "cvar95_daily_pct": cvar(0.95) * 100, "cvar99_daily_pct": cvar(0.99) * 100,
        "trades": res["trades"], "trips": res["trips"],
        "avg_util_pct": res["avg_util"], "avg_qqq_pct": res["avg_qqq"],
        "heat_blocked": res["heat_blocked"],
        "yearly": yr_ret,
        "top2_pnl_share_pct": (top2 / tot * 100) if abs(tot) > 1e-9 else 0.0,
        "top5": [(s, round(v / max(abs(tot), 1e-9) * 100, 1)) for s, v in top[:5]],
        "pnl_by_eng": {k: round(v / max(abs(tot), 1e-9) * 100, 1) for k, v in res.get("pnl_by_eng", {}).items()},
        "win_rate_pct": res.get("wins", 0) / max(1, res["trades"]) * 100,
    }


def load_all():
    meta = json.load(open(os.path.join(DATA, "meta_27y.json"), encoding="utf-8-sig"))
    syms = {}
    tags = {}
    for it in meta["items"]:
        sym = it["symbol"]
        csvname = it["csv"]
        path = os.path.join(DATA, csvname)
        if not os.path.exists(path):
            continue
        bars = load_csv(path)
        if len(bars) < 300:
            continue
        syms[sym] = build(sym, it.get("cat", ""), bars)
        tags[sym] = set(it.get("tags", []))
    return syms, tags, meta
