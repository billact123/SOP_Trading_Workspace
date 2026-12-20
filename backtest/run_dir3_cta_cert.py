"""方向 3，第一阶段。仅依赖洁净室数据、指标、联合引擎和 A1 池定义。"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path
from bisect import bisect_right
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from itertools import product

import numpy as np

if __package__:
    from . import run_a1_h1_cert as ref
else:
    import run_a1_h1_cert as ref
import cleanroom_core as cr


@dataclass(frozen=True)
class Model:
    code: str = "BASE"
    a1: bool = False
    short: int = 20
    fast: float = 2.5
    theta: float = 2.0
    target: float = 1.0
    c_max: float = .05
    band: float = .015
    thresholds: tuple = (.40, .65)
    agg: str = "avg_corr"

    @property
    def channels(self):
        if self.code.startswith("3A"):
            return (self.short, 40, 80) if self.code.endswith("3T") else (self.short, 40)
        return (40,)

    @property
    def affects_crypto(self):
        return self.code.startswith(("3A", "3B"))

    @property
    def strict(self):
        return self.affects_crypto or self.code == "STRICT_BASE"

    @property
    def independent(self):
        return self.code.startswith("3A2")


CENTERS = {k: Model(k) for k in (
    "3A1_2T", "3A1_3T", "3A2_2T", "3A2_3T", "3B-1", "3B-2",
    "3C-1", "3C-2", "3D-1", "3D-2")}
BASE = Model()
STRICT_BASE = Model("STRICT_BASE")
A1_US_150 = Model("A1_US_150", a1=True)


def grid(code):
    m = CENTERS[code]
    if code.startswith("3A"):
        return [replace(m, short=s, fast=f) for s, f in product(
            (15, 20, 25), (2., 2.5, 3.) if m.independent else (2.5,))]
    if code == "3B-1":
        return [replace(m, theta=t, target=g) for t, g in product((1.5, 2., 2.5), (1., 1.25))]
    if code == "3B-2":
        return [replace(m, c_max=c) for c in (.04, .05, .06)]
    if code == "3C-1":
        return [replace(m, band=b) for b in (.01, .015, .02)]
    if code.startswith("3D"):
        return [replace(m, thresholds=t, agg=a) for t, a in product(
            ((.35, .60), (.40, .65), (.45, .70)), ("avg_corr", "max_corr"))]
    return [m]


def us_cfg(pit=False, raw=False, **kwargs):
    return replace(cr.CleanUsCfg(tilt_mode="RS_MILD", slip_side=.0005,
                   sector_scales=(1., .8, .6), dd_throttle=not raw,
                   breaker_dd=0. if raw else .35,
                   pit_mode="PIT_TOP30_DV_ANNUAL" if pit else "NONE"), **kwargs)


def crypto_cfg(oos=False, raw=False, **kwargs):
    return replace(cr.CleanCryptoCfg(btc_atr_high_thr=.06, short_risk_mult=.85,
                   dd_throttle=not raw, breaker_dd=0. if raw else .40,
                   synthetic_8h_fund_rate=.0001 if oos else None), **kwargs)


@dataclass(frozen=True)
class Signal:
    sym: str
    time: str | int
    d: int
    atr: float
    sl: float
    tiers: tuple
    score: float
    eng: str = "A"
    scale: float = 1.0
    addition: bool = False


@dataclass
class Leg:
    tier: int
    qty: float
    entry: float
    cur_sl: float
    peak: float
    entry_i: int
    start: str | int
    trail_mult: float
    atr0: float
    qty0: float
    notional: float
    tp: float = 0.

    @property
    def v0(self):
        return self.qty0 * self.atr0


@dataclass
class Position:
    sym: str
    eng: str
    d: int
    start: str | int
    entry_i: int
    equity: float
    r_star: float
    states: list
    tranches: list = field(default_factory=list)
    used: float = 0.
    debits: list = field(default_factory=list)
    net: float = 0.
    marked: float = 0.
    cut: float | None = None

    @property
    def qty(self):
        return sum(x.qty for x in self.tranches)

    @property
    def notional(self):
        return sum(x.notional for x in self.tranches)

    @property
    def entry(self):
        return self.tranches[0].entry if len(self.tranches) == 1 else self.notional / self.qty

    def mark(self, price, time, log):
        # 每根只登记本生命周期累计净损益的变化，跨窗口持仓不会重复计入。
        value = self.net + sum(self.d * x.qty * (price - x.entry) for x in self.tranches)
        log.changes.append((time, self.sym, self.d, self.eng, value - self.marked, self.equity))
        self.marked = value


@dataclass
class Journal:
    slot_bars: int = 0
    qqq_weight_sum: float = 0.
    macro_switches: int = 0
    corr_pairs: int = 0
    corr_neutral: int = 0
    corr_scales: list = field(default_factory=list)
    orders: list = field(default_factory=list)
    exits: list = field(default_factory=list)
    lives: list = field(default_factory=list)
    changes: list = field(default_factory=list)

    def finish(self, p, t):
        p.states = ["UNFILLED" if s == "PENDING" else s for s in p.states]
        p.mark(0., t, self)
        self.lives.append(dict(sym=p.sym, eng=p.eng, d=p.d, start=p.start, end=t,
                               net=p.net, equity=p.equity, used=p.used, r_star=p.r_star,
                               excess_loss=max(0., -p.net - p.used), states=tuple(p.states)))


def available(p, hits):
    return tuple(i for i in hits if p is None or p.states[i] == "UNFILLED")


def reserve(p, order):
    if p:
        for i in order.tiers:
            assert p.states[i] == "UNFILLED"
            p.states[i] = "PENDING"


def release(p, order):
    # 仅次根有效，未成交直接回到 UNFILLED。
    if p:
        for i in order.tiers:
            if p.states[i] == "PENDING":
                p.states[i] = "UNFILLED"


def size(order, p, ent, risk, room, minimum, m):
    """同根各档等权，先合并裁剪再按权重分摊。"""
    dist = order.d * (ent - order.sl)
    if not (ent > 0 and .5 * order.atr <= dist <= 5 * order.atr and dist > 0):
        return 0.
    if order.addition != bool(p) or (p and (p.eng != order.eng or p.d != order.d)):
        return 0.
    if not order.tiers or available(p, order.tiers) != order.tiers:
        return 0.
    count = 1 if order.eng == "V6" else len(m.channels)
    if count == 1:
        target = min((risk / dist) * ent, room)
    else:
        total, used = (p.r_star, p.used) if p else (risk, 0.)
        n = len(order.tiers)
        debits = p.debits if p else []
        budget = min(min(total / count, risk / count) * n, total - used)
        target = min((budget / dist) * ent, room)
        # 浮点除法再乘回时也不能越过计划风险上限。
        while target >= minimum:
            q = target / ent / n
            if (q * dist <= min(total / count, risk / count)
                    and math.fsum(debits + [q * dist] * n) <= total):
                break
            target = math.nextafter(target, 0.)
    return target if target >= minimum else 0.


def fill(book, log, order, ent, amount, risk, equity, t, i, m, fee):
    p = book.get(order.sym)
    v6 = order.eng == "V6"
    count = 1 if v6 else len(m.channels)
    if p is None:
        p = Position(order.sym, order.eng, order.d, t, i, equity, risk, ["UNFILLED"] * count)
        book[order.sym] = p
    n = len(order.tiers)
    qty = amount / ent / n
    dist = order.d * (ent - order.sl)
    p.debits.extend([qty * dist] * n)
    p.used = math.fsum(p.debits)
    if count > 1:
        assert p.used <= p.r_star
    for j in order.tiers:
        assert p.states[j] == "UNFILLED"
        p.states[j] = "FILLED"
        trail = (m.fast, 3.5, 4.)[j] if m.independent else 3.5
        tp = ent + order.d * 1.15 * dist if v6 else 0.
        p.tranches.append(Leg(j, qty, ent, order.sl, ent, i, t, 0. if v6 else trail,
                              order.atr, qty, amount / n, tp))
    if count > 1 and not m.independent:
        # 统一止损和峰值，保留分笔成本及资金费起算时点。
        better = max if p.d == 1 else min
        sl = better(x.cur_sl for x in p.tranches)
        peak = better(x.peak for x in p.tranches)
        for x in p.tranches:
            x.cur_sl, x.peak = sl, peak
    log.orders.append(dict(time=t, sym=p.sym, d=p.d, eng=p.eng, tiers=order.tiers,
                           addition=order.addition, entry_i=p.entry_i, amount=amount, fee=fee, used=p.used,
                           r_star=p.r_star, risk=risk, dist=dist, qty=qty * n))
    return p


def trail_position(p, m, high, low, atr, i):
    if p.eng == "V6" or not math.isfinite(atr):
        return
    for x in p.tranches:
        anchor = x if m.independent else p.tranches[0]
        if p.eng == "A" and i <= anchor.entry_i:
            continue
        eff = min(atr, 1.5 * anchor.atr0) if m.a1 and p.eng == "A" else atr
        better = max if p.d == 1 else min
        x.peak = better(x.peak, high if p.d == 1 else low)
        x.cur_sl = better(x.cur_sl, x.peak - p.d * x.trail_mult * eff)


def cut_target(p, m, close, atr, equity):
    if p.eng == "V6" or m.code not in ("3B-1", "3B-2"):
        return None
    x, = p.tranches
    if p.d * (close - x.entry) <= 0:
        return None
    if m.code == "3B-1":
        if not x.qty * atr > m.theta * x.v0:
            return None
        raw = m.target * x.v0 / atr
    else:
        dist = max(0., p.d * (close - x.cur_sl))
        if not (equity > 0 and dist > 0 and x.qty * dist / equity > m.c_max):
            return None
        raw = .70 * m.c_max * equity / dist
    target = min(x.qty, max(.25 * x.qty0, raw))
    delta = x.qty - target
    if delta / x.qty >= .10 and delta * close >= (50 if p.eng == "A" else 20):
        return target
    return None


def funding(rates, start, end, d, notional, synthetic):
    if rates:
        times, values = rates
        a, b = bisect_right(times, start), bisect_right(times, end)
        if b > a:
            rate = 0.
            for v in values[a:b]:
                rate += v  # 与洁净室逐笔相加顺序一致
            return d * notional * rate
    return d * notional * ((end // 28800000 - start // 28800000) * (synthetic or 0.))


def settle(p, x, price, t, tag, cfg, log, rates=None, remaining=0.):
    """返回现金变动。加密残仓未付资金费仍从原成交时点算，仅按残余名义结算。"""
    q = x.qty - remaining
    us = p.eng == "A"
    slip = cfg.slip_side if us else cfg.extra_all_exit_slip + (cfg.sl_slip if tag.startswith("SL") else 0.)
    ex = price * (1. - p.d * slip)
    notional = x.notional if not remaining else x.notional * (q / x.qty)
    gross = p.d * q * (ex - x.entry)
    fees = q * (x.entry + ex) * cfg.fee_side
    fund = 0. if us else funding(rates, x.start, t, p.d, notional, cfg.synthetic_8h_fund_rate)
    net = gross - fees - fund
    p.net += net
    log.exits.append(dict(sym=p.sym, d=p.d, eng=p.eng, tier=x.tier, time=t, start=x.start,
                          tag=tag, qty=q, ex=ex, gross=gross, fees=fees, funding=fund,
                          net=net, notional=notional, floor=remaining == .25 * x.qty0,
                          turnover=q * ex / p.equity))
    if remaining:
        x.qty = remaining
        x.notional -= notional
    else:
        p.tranches.remove(x)
        p.states[x.tier] = "CLOSED"
        if not p.tranches:
            log.finish(p, t)
    return q * ex - q * ex * cfg.fee_side if us else net


def open_actions(p, price, t, cfg, log, rates=None):
    cash = 0.
    target, p.cut = p.cut, None
    if price is None:
        return cash
    for x in list(p.tranches):
        if p.d * (price - x.cur_sl) <= 0:
            cash += settle(p, x, price, t, "SL_GAP", cfg, log, rates)
    if p.tranches and target is not None:
        cash += settle(p, p.tranches[0], price, t, "CUT", cfg, log, rates, target)
    return cash


SCORES = ((0., -1), (.25, 1), (.50, 1), (.75, 2), (1., 2))


def macro_step(m, close, e50, e200, vix, bear):
    ok = vix is None or vix < 28.
    if m.code == "3C-2":
        score = int(close > e200) + int(e50 > e200) + int(close > e50) + int(ok)
        sh, reg = SCORES[score]
        return reg, sh, None
    if bear is None:
        bear = close < e200 and e50 < e200
    elif bear:
        bear = not (close > e200 * (1 + m.band) or e50 >= e200)
    else:
        bear = close < e200 * (1 - m.band) and e50 < e200
    if bear:
        return -1, 0., bear
    return (2, 1., bear) if close > e50 > e200 and ok else (1, .5, bear)


def macro(qqq, vix, m):
    if not m.code.startswith("3C"):
        return cr.build_clean_us_macro(qqq, vix)
    reg, sh, bear = {}, {}, None
    for ds, i in qqq.by_date.items():
        if math.isnan(qqq.ema200[i]) or math.isnan(qqq.ema50[i]):
            reg[ds], sh[ds] = 2, 1.
            continue
        vi = vix.by_date.get(ds)
        reg[ds], sh[ds], bear = macro_step(
            m, qqq.close[i], qqq.ema50[i], qqq.ema200[i],
            None if vi is None else vix.close[vi], bear)
    return reg, sh


def pair_corr(a, b, log=None):
    def neutral():
        if log is not None:
            log.corr_neutral += 1
        return .50

    if log is not None:
        log.corr_pairs += 1
    a, b = (np.asarray(x[-61:], dtype=float) for x in (a, b))
    if len(a) != len(b):
        raise ValueError("市场日历未对齐")
    valid = np.isfinite(a) & np.isfinite(b) & (a > 0) & (b > 0)
    k = valid[1:] & valid[:-1]
    if k.sum() < 30:
        return neutral()
    with np.errstate(all="ignore"):
        x, y = (v[1:][k] / v[:-1][k] - 1 for v in (a, b))
        if np.ptp(x) == 0 or np.ptp(y) == 0:
            return neutral()
        r = np.corrcoef(x, y)[0, 1]
    return float(r) if np.isfinite(r) else neutral()


def corr_scale(m, sym, active, by, calendar, log=None):
    peers = sorted(set(active) - {sym, "QQQUSDT", "QQQ"})
    if not peers:
        return 1.

    def prices(s):
        u = by[s]
        return [u.close[u.by_date[d]] if d in u.by_date else math.nan for d in calendar[-61:]]

    xs = prices(sym)
    vals = [pair_corr(xs, prices(s), log) for s in peers]
    r = max(vals) if m.agg == "max_corr" else sum(vals) / len(vals)
    lo, hi = m.thresholds
    return .60 if r >= hi else .80 if r >= lo else 1.


def sector_scale(m, sector, corr):
    if m.code == "3D-1":
        return corr
    if m.code == "3D-2":
        return max(.5, sector * corr)
    return sector


def pit_top30(pool, ds):
    scores = []
    for u in pool:
        i = u.by_date.get(ds)
        if u.cat == "etf_pos" or u.symbol == "QQQUSDT" or i is None or i < 200:
            continue
        dv = sorted(u.close[k] * u.vol[k] for k in range(i - 126, i))
        scores.append((dv[63], u.symbol))  # 与洁净室一致，偶数取上中位
    return {sym for _, sym in sorted(scores, reverse=True)[:30]}


def us_signal(u, i, ds, reg, sp, m, p):
    if (reg < 1 or i < 200 or u.cat == "etf_pos" or u.symbol == "QQQUSDT"
            or not u.atrpct[i] >= 2.5 or not u.volsma20[i] > 0
            or not u.vol[i] >= 1.2 * u.volsma20[i]):
        return None
    b = u.bars[i]
    if not (b["close"] > u.ema100[i] and b["close"] > b["open"]
            and u.atr14[i] > 0 and u.close[i-63] > 0
            and all(map(math.isfinite, (u.ema200[i], u.rsi2[i], u.sma5[i], u.hh40[i])))):
        return None
    rs = u.close[i] / u.close[i-63] - 1. - sp if math.isfinite(sp) else 0.
    if rs < 0 or (reg == 1 and rs < .15):
        return None
    hits = available(p, (j for j, n in enumerate(m.channels)
                         if b["close"] > (u.hh40[i] if n == 40 else max(u.high[i-n:i]))))
    if hits:
        return Signal(u.symbol, ds, 1, u.atr14[i], b["close"] - 2 * u.atr14[i],
                      hits, rs, addition=bool(p))


def us_run(data, pool="Q4_NEW34", m=BASE, *, start=None, end=ref.US_END, cfg=None):
    pit = pool == "PIT_TOP30_27Y"
    cfg = cfg or us_cfg(pit)
    start = start or ref.US_START[pool]
    symbols = [u for u in ref.make_us_pools(data)[pool] if u.symbol not in cfg.exclude_symbols]
    by = {u.symbol: u for u in symbols}
    qqq = data["QQQUSDT"]
    regimes, shares = macro(qqq, data["VIX"], m)
    spy = cr.build_clean_spy_r63(data["SPYUSDT"])
    calendar = list(qqq.by_date)
    dates = [d for d in calendar if start <= d <= end]
    active, last_sig, pending = {}, {}, []
    eqs, idle, log = [], [], Journal()
    cash = peak = 10000.
    core = 0.
    latched = False
    allowed = year = None
    # 仅补档和削峰需要前置跳空处理，宏观与相关性单独变更时保留基线顺序。
    gap_first = m.strict
    sectors = cr.CUSTOM_8_SECTOR_MAP
    fee, slip = cfg.fee_side, cfg.slip_side

    def valuation(total, key):
        sats = 0.
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            price = u.bars[i][key] if i is not None else p.entry
            total += p.qty * price
            sats += p.qty * price
            if key == "close":
                p.mark(price, ds, log)
        return total, sats

    def sell_core(q):
        nonlocal core, cash
        sold = q * op * (1. - slip)
        cash += sold - sold * fee
        core -= q
        if core < 1e-8:
            core = 0.

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        op = qb["open"]
        frac = shares[dates[di-1]] if di else 1.
        if cfg.pit_mode == "PIT_TOP30_DV_ANNUAL" and year != qb["year"]:
            year = qb["year"]
            allowed = pit_top30(symbols, ds)
        if (frac <= 0 or latched) and core > 0:
            sell_core(core)
        if gap_first:
            for sym, p in list(active.items()):
                u = by[sym]
                i = u.by_date.get(ds)
                price = u.bars[i]["open"] if i is not None else None
                cash += open_actions(p, price, ds, cfg, log)
                if not p.tranches:
                    del active[sym]
        equity, sat = valuation(cash + core * op, "open")
        risk_mult = core_cap = 1.
        if cfg.dd_throttle and not latched:
            dd = (peak - equity) / peak
            if dd >= cfg.d2:
                risk_mult, core_cap = cfg.r2, cfg.c2
            elif dd >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1

        for o in sorted(pending, key=lambda s: (-s.score, s.sym)):
            sym = o.sym
            p = active.get(sym)
            release(p, o)
            if (latched or (not p and len(active) >= cfg.max_slots_a)
                    or (allowed is not None and sym not in allowed)):
                continue
            sec = sectors.get(sym, "其他")
            cnt = sum(s != sym and sectors.get(s, "其他") == sec for s in active)
            u = by[sym]
            i = u.by_date.get(ds)
            if i is None or cnt >= cfg.max_per_sector:
                continue
            px = u.bars[i]["open"]
            ent = px * (1. + slip)
            scale = sector_scale(m, cfg.sector_scales[min(cnt, 2)], o.scale)
            tilt = 1.75 / 1.50 if o.score >= .30 else (1.20 / 1.50 if o.score < .10 else 1.)
            risk = equity * cfg.risk_pct * risk_mult * scale * tilt
            room = min(equity * .50 - (p.qty * px if p else 0.), equity - sat)
            target = size(o, p, ent, risk, room, 50., m)
            if target < 50:
                continue
            need = target + target * fee
            if cash < need and core > 0:
                sq = min(core, (need - cash) / (op * (1 - slip) * (1 - fee)))
                # 保留洁净室卖出单价先算滑点的运算顺序。
                sold = sq * (op * (1 - slip))
                cash += sold - sold * fee
                core -= sq
                if core < 1e-8:
                    core = 0.
            amount = min(target, cash / (1 + fee))
            if amount < 50:
                continue
            cash -= amount + amount * fee
            fill(active, log, o, ent, amount, risk, equity, ds, i, m, amount * fee)
            sat += amount
        pending = []
        share = min(frac, core_cap)
        if not latched and share > 0:
            eq2, sats = valuation(cash + core * op, "open")
            current = core * op
            target = max(0., eq2 - sats) * share
            diff = target - current
            if (current <= 1e-6 and target >= .05 * eq2) or abs(diff) >= .05 * eq2:
                if diff > 0:
                    buy = min(diff, cash / (1. + fee))
                    if buy >= 50:
                        core += buy / (op * (1. + slip))
                        cash -= buy + buy * fee
                elif core > 0:
                    sell_core(min(core, min(-diff, current) / op))

        for sym, p in list(active.items()):
            u = by[sym]
            i = u.by_date.get(ds)
            if i is None:
                continue
            b = u.bars[i]
            for x in list(p.tranches):
                if i <= (x.entry_i if m.independent else p.entry_i):
                    continue
                if b["low"] <= x.cur_sl:
                    gap = b["open"] <= x.cur_sl
                    cash += settle(p, x, min(b["open"], x.cur_sl), ds,
                                   "SL_GAP" if gap else "SL_HIT", cfg, log)
            if not p.tranches:
                del active[sym]
        _, sats = valuation(0., "close")
        eq = cash + core * qb["close"] + sats
        peak = max(peak, eq)
        latched |= cfg.breaker_dd > 0 and (peak - eq) / peak >= cfg.breaker_dd
        log.slot_bars += len(active)
        log.qqq_weight_sum += core * qb["close"] / eq if eq > 0 else 0.
        if di and shares[ds] != shares[dates[di - 1]]:
            log.macro_switches += 1
        eqs.append(eq)
        idle.append(max(0., cash) / max(eq, 1e-9))
        if latched:
            continue
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            if i is not None:
                trail_position(p, m, u.high[i], u.low[i], u.atr14[i], i)
                p.cut = cut_target(p, m, u.close[i], u.atr14[i], eq)
        if regimes[ds] < 1:
            continue
        for u in symbols:
            sym = u.symbol
            p = active.get(sym)
            if (p and "UNFILLED" not in p.states) or di - last_sig.get(sym, -3) < 3:
                continue
            if allowed is not None and sym not in allowed:
                continue
            i = u.by_date.get(ds)
            if i is None:
                continue
            o = us_signal(u, i, ds, regimes[ds], spy.get(ds, math.nan), m, p)
            if o:
                if m.code.startswith("3D"):
                    o = replace(o, scale=corr_scale(m, sym, active, by, calendar[max(0, qi-60):qi+1], log))
                    log.corr_scales.append(o.scale)
                reserve(p, o)
                pending.append(o)
                last_sig[sym] = di
    return result(m, cfg, dates, eqs, latched, log, active, _idle_frac=idle)


H4 = 14400000


def ms(date):
    return int(datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp() * 1000)


def v6_direction(cd, bi, x, atr):
    # 沿用洁净室 V6 的反转信号，独立于 DC 的通道和追踪参数。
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
            return 1
        elif t_s and e_s and x.close < hi and x.close < x.open and cd.rsi7[bi] < cd.rsi7[bi - 1] and x.close <= cd.e200[bi]:
            return -1
    return 0


def crypto_signal(cd, i, p, m, cfg, btc):
    x = cd.b4h[i]
    atr = cd.atr14[i]
    if i < 1 or x.is_wknd or not atr > 0 or not math.isfinite(cd.e200[i]):
        return None
    # 只使用日历，周五末根不向周六发单。
    if datetime.fromtimestamp((x.open_ms + H4) / 1000, timezone.utc).weekday() >= 5:
        return None
    if p and (p.eng != "DC" or "UNFILLED" not in p.states):
        return None
    d = v6_direction(cd, i, x, atr) if not p else 0
    if d:
        eng, tiers = "V6", (0,)
    else:
        eng = "DC"
        if not (cd.day_ready[i] and x.volume >= cfg.dc_vol_mult * cd.vol_sma20[i]):
            return None
        if cd.day_bull[i] and x.close > cd.e200[i]:
            d = 1
        elif cd.day_bear[i] and x.close < cd.e200[i]:
            d = -1
        else:
            return None
        if p and p.d != d:
            return None

        def broken(n):
            if i < n:
                return False
            if n == 40:
                return x.close > cd.hh[i] if d == 1 else x.close < cd.ll[i]
            prev = cd.b4h[i-n:i]
            return x.close > max(b.high for b in prev) if d == 1 else x.close < min(b.low for b in prev)

        tiers = available(p, (j for j, n in enumerate(m.channels) if broken(n)))
        if not tiers:
            return None
    scale = cfg.btc_vol_risk_mult if btc.get(x.utc_key, math.nan) > cfg.btc_atr_high_thr else 1.
    score = d * cd.rs63[i] if math.isfinite(cd.rs63[i]) else 0.
    return Signal(cd.sym, x.open_ms, d, atr, x.close - d * 2. * atr,
                  tiers, score, eng, scale, bool(p))


def crypto_run(bundle, m=BASE, *, oos=False, cfg=None, start=None, end=None):
    cfg = cfg or crypto_cfg(oos)
    key = "oos" if oos else "main"
    coins = {s: cd for s, cd in bundle["coins_" + key][40].items() if s not in cfg.exclude_symbols}
    btc = bundle["btc_atrp_" + key]
    rates = {} if oos else bundle["funding_main"]
    start = ms(start or ("2018-01-01" if oos else "2021-01-01"))
    end = ms(end or ("2021-01-01" if oos else "2027-01-01"))
    strict = m.strict
    times = sorted({b.open_ms for cd in coins.values() for b in cd.b4h if start <= b.open_ms < end})
    cash = peak = 10000.
    active, last, pending = {}, {}, []
    daily, free, curve = {}, {}, []
    log = Journal()
    latched = False
    previous = None
    for t in times:
        # 未见到下根行情则自动撤单。先处理旧仓开盘事件，不访问本根高低价。
        if strict:
            for sym, p in list(active.items()):
                cd = coins[sym]
                i = cd.idx4h.get(t)
                if previous is not None and t != previous + H4:
                    p.cut = None
                op = cd.b4h[i].open if i is not None else None
                cash += open_actions(p, op, t, cfg, log, rates.get(sym))
                if not p.tranches:
                    del active[sym]
        previous = t
        mtm = cash
        for sym, p in active.items():
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is not None:
                mtm += p.d * p.qty * (cd.b4h[i].open - p.entry)
        risk_mult = 1.
        if cfg.dd_throttle and not latched:
            dd = (peak - mtm) / peak
            risk_mult = cfg.m2 if dd >= cfg.d2 else (cfg.m1 if dd >= cfg.d1 else 1.)

        pending.sort(key=lambda o: (-o.score, o.sym if strict else ""))
        for o in pending:
            sym = o.sym
            p = active.get(sym)
            release(p, o)
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if (i is None or t != o.time + H4 or latched
                    or (not p and len(active) >= 3)):
                continue
            peers = [v for s, v in active.items() if s != sym]
            count = sum(v.d == o.d for v in peers)
            if count >= cfg.max_same_dir or (o.eng == "DC" and
                    sum(v.eng == "DC" for v in peers) >= cfg.dc_max_slots):
                continue
            avail = cash * 3. - sum(v.notional for v in active.values())
            if avail <= 50:
                continue
            ent = cd.b4h[i].open
            room = min(cash * .714 - (p.notional if p else 0.), avail)
            eff = (cfg.risk_pct * risk_mult * cfg.same_dir_scales[min(count, 2)]
                   * (cfg.dc_risk_mult if o.eng == "DC" else 1.)
                   * (cfg.short_risk_mult if o.d < 0 else 1.) * o.scale)
            risk = cash * eff
            amount = size(o, p, ent, risk, room, 20., m)
            if amount:
                fill(active, log, o, ent, amount, risk, cash, t, i, m, amount * cfg.fee_side)
        pending = []

        for sym, p in list(active.items()):
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is None:
                continue
            b = cd.b4h[i]
            for x in list(p.tranches):
                if p.d * (b.open - x.cur_sl) <= 0:
                    tag, price = "SL_GAP", b.open
                elif (b.low <= x.cur_sl if p.d > 0 else b.high >= x.cur_sl):
                    tag, price = "SL_HIT", x.cur_sl
                elif x.tp > 0 and (b.high >= x.tp if p.d > 0 else b.low <= x.tp):
                    tag = "TP"
                    price = max(b.open, x.tp) if p.d > 0 else min(b.open, x.tp)
                else:
                    continue
                when = t if strict and (tag == "SL_GAP" or (tag == "TP" and price == b.open)) else b.close_ms
                cash += settle(p, x, price, when, tag, cfg, log, rates.get(sym))
            if not p.tranches:
                del active[sym]

        eq, notional = cash, 0.
        for sym, p in active.items():
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is not None:
                b = cd.b4h[i]
                eq += p.d * p.qty * (b.close - p.entry)
                notional += p.qty * b.close
                p.mark(b.close, b.close_ms, log)
            else:
                p.mark(p.entry, t + H4 - 1, log)
        peak = max(peak, eq)
        latched |= cfg.breaker_dd > 0 and (peak - eq) / peak >= cfg.breaker_dd
        ds = datetime.fromtimestamp(t / 1000, timezone.utc).date().isoformat()
        daily[ds] = eq
        free[ds] = max(0., eq - notional / 5.) / max(eq, 1e-9)
        log.slot_bars += len(active)
        curve.append(eq)
        for sym, p in active.items():
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is not None:
                b = cd.b4h[i]
                trail_position(p, m, b.high, b.low, cd.atr14[i], i)
                if not latched:
                    p.cut = cut_target(p, m, b.close, cd.atr14[i], eq)
        if latched:
            continue
        for sym, cd in coins.items():
            i = cd.idx4h.get(t)
            if i is None or i - last.get(sym, -4) < 4:
                continue
            p = active.get(sym)
            o = crypto_signal(cd, i, p, m, cfg, btc)
            if o:
                reserve(p, o)
                pending.append(o)
                last[sym] = i
    return result(m, cfg, list(daily), list(daily.values()), latched, log, active,
                  _free_frac=list(free.values()), _4h_eq=curve, _times=times)


def metrics(eq, annual=365.25):
    v = np.asarray(eq, dtype=float)
    if len(v) < 2 or not np.isfinite(v).all() or min(v) <= 0:
        return dict(cagr_pct=math.nan, maxdd_pct=math.nan, ret_pct=math.nan)
    pk = np.maximum.accumulate(v)
    ratio = float(v[-1] / v[0])
    return dict(cagr_pct=(ratio ** (1 / max(.25, len(v) / annual)) - 1) * 100,
                maxdd_pct=float(((pk - v) / pk).max()) * 100, ret_pct=(ratio - 1) * 100)


def result(m, cfg, dates, eq, latched, log, active, **extra):
    return dict(code=m.code, trips=int(latched), trades=len(log.lives),
                _dates=dates, _eq=eq, _journal=log, _active=active, _cfg=cfg,
                _trade_log=log.lives, net_funding_usd=sum(x["funding"] for x in log.exits),
                **metrics(eq, 252. if "_idle_frac" in extra else 365.25), **extra)


def splice(oos, main):
    dates, eq, free = cr.clean_splice_crypto(oos, main)
    return dict(_dates=dates, _eq=eq, _free_frac=free, **metrics(eq))


def joint(us, crypto, start="2021-01-01"):
    r = cr.run_clean_joint(us["_dates"], us["_eq"], us["_idle_frac"],
                           crypto["_dates"], crypto["_eq"], crypto["_free_frac"],
                           start, rebalance_mode="H5B", target_cr_w=.35, drift_band=.08,
                           max_transfer_pct=.15, transfer_fee=.0005)
    r.update(metrics(r.get("_eq", [])))
    return r


def crisis_windows(r):
    return {name: metrics([v for d, v in zip(r["_dates"], r["_eq"]) if lo <= d <= hi], 252.)
            for name, (lo, hi) in ref.US_CRISIS_WINDOWS.items()}


def independent_59(data, bundle, m=BASE, *, raw=True):
    crypto = crypto_run(bundle, m, cfg=crypto_cfg(raw=raw))
    out = {}
    for label, pool in (("Q4_59", "Q4_NEW34"), ("PIT_59", "PIT_TOP30_27Y")):
        us = us_run(data, pool, m, start="2021-01-01", cfg=us_cfg(label == "PIT_59", raw))
        out[label] = dict(us=us, crypto=crypto, joint=joint(us, crypto))
    return out


def winner_check(base, candidate, *, normalized=True):
    """固定 BASE 原生窗口。默认按各生命周期首笔净值归一，也可查美元口径。"""
    b, x = base["_journal"], candidate["_journal"]
    k = max(1, math.ceil(.05 * len(b.lives)))

    def gain(life):
        eq = life["equity"] if normalized else 1.
        return life["net"] / eq if eq > 0 else math.nan

    if any(not math.isfinite(gain(life)) for life in b.lives):
        return dict(k=0, base=math.nan, candidate=math.nan, loss=math.nan, passed=False, windows=[])
    ranked = sorted(b.lives, key=gain, reverse=True)[:k]
    ref_sum = math.fsum(map(gain, ranked))
    changes = {}
    for t, sym, d, eng, delta, equity in x.changes:
        scale = equity if normalized else 1.
        changes.setdefault((sym, d, eng), []).append((t, delta / scale if scale > 0 else math.nan))
    windows = []
    for life in ranked:
        key = life["sym"], life["d"], life["eng"]
        val = math.fsum(v for t, v in changes.get(key, []) if life["start"] <= t <= life["end"])
        windows.append((key, life["start"], life["end"], gain(life), val))
    cand_sum = math.fsum(w[-1] for w in windows)
    loss = 1 - cand_sum / ref_sum if ref_sum > 0 and math.isfinite(ref_sum) else math.nan
    return dict(k=len(windows), base=ref_sum, candidate=cand_sum, loss=loss,
                passed=math.isfinite(loss) and loss <= .05, windows=windows)


def block_indices(n, runs=5000, horizon=1825, block=30, seed=20261213):
    if n < block or min(block, runs, horizon) < 1:
        raise ValueError("抽样窗口不足")
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, n - block + 1, (runs, math.ceil(horizon / block)), dtype=np.int32)
    return (starts[:, :, None] + np.arange(block, dtype=np.int32)).reshape(runs, -1)[:, :horizon]


def simulate_paths(returns, indices):
    """输入为按日对齐的两列收益，按时间递推、路径维度向量化。"""
    r = np.asarray(returns, dtype=float)
    idx = np.asarray(indices)
    if (r.ndim != 2 or r.shape[1] != 2 or not np.isfinite(r).all()
            or idx.ndim != 2 or not idx.size or idx.min() < 0 or idx.max() >= len(r)):
        raise ValueError("无效的路径输入")
    n, horizon = idx.shape
    nav = np.ones((2, n))
    peaks = nav.copy()
    val = np.repeat([[6500.], [3500.]], n, axis=1)
    dd = np.zeros_like(nav)
    trips = np.zeros_like(nav, dtype=bool)
    peak = np.full(n, 10000.)
    mdd = np.zeros(n)
    counts = np.zeros(n, dtype=np.int32)
    first, second, limit = (np.asarray(x)[:, None] for x in ((.15, .18), (.22, .28), (.35, .40)))
    ru, rc = np.ascontiguousarray(r.T)
    for ix in np.ascontiguousarray(idx.T):
        mult = np.where(dd >= second, .35, np.where(dd >= first, .65, 1.))
        mult[trips] = 0.
        factor = np.maximum(.01, 1. + np.array([ru[ix], rc[ix]]) * mult)
        nav *= factor
        val *= factor
        np.maximum(peaks, nav, out=peaks)
        dd = (peaks - nav) / peaks
        trips |= dd >= limit
        us, crypto = val
        total = us + crypto
        diff = crypto - total * .35
        amount = np.minimum(np.abs(diff), total * .15)
        hit = (np.abs(crypto / total - .35) >= .08) & (amount >= 10.)
        amount[~hit] = 0.
        net = amount - amount * .0005
        us += np.where(diff > 0, net, -amount)
        crypto += np.where(diff > 0, -amount, net)
        counts += hit
        total = us + crypto
        np.maximum(peak, total, out=peak)
        np.maximum(mdd, (peak - total) / peak, out=mdd)
    return dict(final=total, cagr_pct=((total / 10000.) ** (365.25 / horizon) - 1.) * 100.,
                mdd_pct=mdd * 100., us_trip=trips[0], cr_trip=trips[1], rebals=counts)


def path_stats(paths):
    dd = paths["mdd_pct"]
    return dict(p99_mdd=float(np.sort(dd)[int(.99 * len(dd))]),
                p_trip=float(np.mean(paths["us_trip"] | paths["cr_trip"])),
                median_cagr=float(np.median(paths["cagr_pct"])))


def coupled(base, candidate, indices=None):
    a, b = base["_paired"], candidate["_paired"]
    if not a or [s[0] for s in a] != [s[0] for s in b]:
        raise ValueError("耦合抽样日历为空或不一致")
    if indices is None:
        indices = block_indices(len(a))
    paths = [simulate_paths([(s[1], s[3]) for s in pairs], indices) for pairs in (a, b)]
    return compare_paths(*paths)


def compare_paths(base, candidate):
    paths = (base, candidate)
    ref_stats, cand_stats = map(path_stats, paths)
    x, y = (p["final"] for p in paths)
    return dict(base=ref_stats, candidate=cand_stats, p_win=float(np.mean(y > x)),
                p_tie=float(np.mean(y == x)), delta_p99=cand_stats["p99_mdd"] - ref_stats["p99_mdd"],
                delta_trip=cand_stats["p_trip"] - ref_stats["p_trip"], runs=len(x))


@dataclass(frozen=True)
class Delta:
    cagr: float
    mdd: float
    trips: int = 0

    @property
    def valid(self):
        return all(map(math.isfinite, (self.cagr, self.mdd, self.trips)))


def difference(base, candidate):
    # 禁止读取参考摘要里已舍入的收益率。
    annual = 252. if "_idle_frac" in base else 365.25
    if (not base["_dates"] or base["_dates"] != candidate["_dates"]
            or any(len(r["_dates"]) != len(r["_eq"]) for r in (base, candidate))):
        return Delta(math.nan, math.nan)
    a, b = (metrics(r["_eq"], annual) for r in (base, candidate))
    return Delta(b["cagr_pct"] - a["cagr_pct"], b["maxdd_pct"] - a["maxdd_pct"],
                 candidate.get("trips", 0) - base.get("trips", 0))


US_STRESS = ("Q4_5+15", "Q4_10+10", "PIT_5+15", "PIT_10+10")
CR_STRESS = ("SL40", "SL20+EX10")


def stress_pass(s):
    return (s.get("runs") == 5000
            and all(math.isfinite(s.get(k, math.nan)) for k in ("p_win", "p_tie", "delta_p99", "delta_trip"))
            and .90 <= s["p_win"] <= 1 and 0 <= s["p_tie"] <= 1
            and s["p_win"] + s["p_tie"] <= 1
            and s["delta_p99"] <= 0 and s["delta_trip"] <= 0)


def redlines(m, *, joint_q4, joint_pit, legacy, oos, crypto_error, friction,
             pit, pit59, winner_losses, neighbors, stress, defensive=False):
    """各增量单位为百分点，赢家损伤率及概率用小数。邻点传入同向改善布尔值。"""
    center = CENTERS[m.code]
    affected = m.affects_crypto

    def defense(d):
        return d.valid and d.mdd <= -1. and d.cagr >= -.30

    def long_ok(d):
        return d.valid and d.cagr >= 0 and d.mdd <= .50

    def positive(d):
        return d.valid and (defense(d) if defensive else d.cagr > 0)

    g1 = all(defense(d) if defensive else d.valid and d.cagr >= .30 and d.mdd <= 0
             for d in (joint_q4, joint_pit))
    g2 = long_ok(legacy) and (long_ok(oos) if affected else
                             crypto_error == 0. and oos == Delta(0., 0.))
    keys = US_STRESS + (CR_STRESS if affected else ())
    g3 = all(k in friction and friction[k].valid and friction[k].trips <= 0
             and (friction[k].cagr > 0 or (defensive and defense(friction[k]))) for k in keys)
    g4 = positive(pit) and positive(pit59)
    g5 = bool(winner_losses) and all(math.isfinite(v) and v <= .05 for v in winner_losses)
    expected = set(grid(m.code)) - {center}
    g6 = (set(neighbors) == expected and all(isinstance(v, (bool, np.bool_)) for v in neighbors.values())
          and sum(neighbors.values()) >= math.ceil(2 * len(expected) / 3)) if expected else None
    g7 = all(k in stress and stress_pass(stress[k]) for k in ("Q4_59", "PIT_59"))
    gates = [g1, g2, g3, g4, g5, g6, g7]
    eligible = m == center and all(v for v in gates if v is not None)
    return dict(gates=[bool(v) if v is not None else None for v in gates],
                go=eligible and not defensive, defensive=eligible and defensive)


Q4, PIT = "Q4_NEW34", "PIT_TOP30_27Y"
SHORT = ("Q4_59", "PIT_59")
LONG = ("Q4_89", "PIT_89")
CONTROL = {"BASE": BASE, "STRICT_BASE": STRICT_BASE, "A1_ONLY": A1_US_150,
           "STRICT_A1": replace(STRICT_BASE, a1=True)}


def diagnostics(r):
    log = r["_journal"]
    entries = [e for e in log.orders if e["eng"] != "V6"]
    n = sum(not e["addition"] for e in entries)
    filled = [sum(j in e["tiers"] for e in entries) for j in range(3)]
    cuts = [e for e in log.exits if e["tag"] == "CUT"]
    return dict(
        starts=n, filled=filled, tier_pct=[100 * x / n for x in filled] if n else None,
        additions=sum(e["addition"] for e in entries),
        mean_slots=log.slot_bars / len(r.get("_4h_eq", r["_dates"])),
        excess_loss_usd=sum(v["excess_loss"] for v in log.lives),
        cuts=len(cuts), cut_usd=sum(e["qty"] * e["ex"] for e in cuts),
        turnover=sum(e["turnover"] for e in cuts), floor_hits=sum(e["floor"] for e in cuts),
        switches=log.macro_switches, qqq_mean=log.qqq_weight_sum / len(r["_dates"]),
        pairs=log.corr_pairs, neutral=log.corr_neutral,
        fallback=log.corr_neutral / log.corr_pairs if log.corr_pairs else None,
        mean_scale=sum(log.corr_scales) / len(log.corr_scales) if log.corr_scales else None)


def brief(r):
    fields = ("cagr_pct", "maxdd_pct", "ret_pct", "trades", "trips", "net_funding_usd", "rebal_count")
    return dict(start=r["_dates"][0], end=r["_dates"][-1], bars=len(r["_dates"]),
                **{k: r[k] for k in fields if k in r})


def max_error(a, b):
    if a["_dates"] != b["_dates"]:
        raise ValueError("基准日期与候选不匹配")
    fields = ["_eq"]
    if "_4h_eq" in a:
        if a["_times"] != b["_times"]:
            raise ValueError("加密时间轴不匹配")
        fields.extend(("_4h_eq", "_free_frac"))
    return max(float(np.max(np.abs(np.subtract(a[k], b[k])))) for k in fields)


def changes(a, b):
    return {k: asdict(difference(a[k], b[k])) for k in b}


def run_markets(data, bundle, m):
    legs = {p: us_run(data, p, m) for p in ref.US_POOLS}
    legs["CORE6"] = crypto_run(bundle, m)
    legs["OOS6"] = crypto_run(bundle, m, oos=True)
    legs["CR_89"] = splice(legs["OOS6"], legs["CORE6"])
    # 两个期限各从首年独立起跑。另存 A1 参考的 2017 年起算美股历史作敏感性对照。
    combined = {}
    for label, pool in (("Q4", Q4), ("PIT", PIT)):
        for suffix, start, cr_key in (("59", "2021-01-01", "CORE6"), ("89", "2018-01-01", "CR_89")):
            us = us_run(data, pool, m, start=start)
            combined[f"{label}_{suffix}"] = joint(us, legs[cr_key], start)
        history = legs[Q4] if pool == Q4 else us_run(data, pool, m, start="2017-01-01")
        combined[label + "_59_from2017"] = joint(history, legs["CORE6"])
        combined[label + "_89_from2017"] = joint(history, legs["CR_89"], "2018-01-01")
    return legs, combined


def high_friction(data, bundle, m):
    runs = {}
    for name, pool in (("Q4", Q4), ("PIT", PIT)):
        for fee, slip in ((5, 15), (10, 10)):
            cfg = us_cfg(pool == PIT, fee_side=fee / 10000, slip_side=slip / 10000)
            runs[f"{name}_{fee}+{slip}"] = us_run(data, pool, m, cfg=cfg)
    for name, sl, extra in (("SL40", .004, 0.), ("SL20+EX10", .002, .001)):
        runs[name] = crypto_run(bundle, m, cfg=crypto_cfg(sl_slip=sl, extra_all_exit_slip=extra))
    return runs


class Sampling:
    """所有模型、两个池和两条腿共享同一日历和索引矩阵。"""
    calendar = indices = None

    def run(self, data, bundle, m):
        samples = independent_59(data, bundle, m, raw=True)
        paths, inputs = {}, {}
        for key, sample in samples.items():
            inputs[key] = {}
            for leg in ("us", "crypto"):
                r = sample[leg]
                cfg = r["_cfg"]
                if (cfg.dd_throttle or cfg.breaker_dd or r["trips"]
                        or not r["_dates"][0].startswith("2021-01")):
                    raise ValueError("压力测试输入携带历史锁存或起点不符")
                inputs[key][leg] = dict(**brief(r), dd_throttle=cfg.dd_throttle,
                                        breaker_dd=cfg.breaker_dd)
            paired = sample["joint"]["_paired"]
            dates = [v[0] for v in paired]
            if self.calendar is None:
                self.calendar = dates
                self.indices = block_indices(len(dates))
            if dates != self.calendar:
                raise ValueError("压力测试日历不一致")
            paths[key] = simulate_paths([(v[1], v[3]) for v in paired], self.indices)
        return paths, inputs


def direction(ds, defensive):
    if defensive:
        return all(d["mdd"] <= -1. and d["cagr"] >= -.30 for d in ds)
    return all(d["cagr"] > 0 and d["mdd"] <= 0 for d in ds)


def plateau(data, bundle, m, center, reference):
    points, votes = [], {"attack": {}, "defense": {}}
    for n in grid(m.code):
        if n == m:
            stats, delta = center["joint"], center["delta_joint"]
        else:
            samples = independent_59(data, bundle, n, raw=False)
            curves = {k: item["joint"] for k, item in samples.items()}
            delta = changes(reference, curves)
            stats = {k: brief(r) for k, r in curves.items()}
        pair = [delta[k] for k in SHORT]
        flags = {key: direction(pair, key == "defense") for key in votes}
        if n != m:
            for key in votes:
                votes[key][n] = flags[key]
        points.append(dict(model=asdict(n), center=n == m, joint={k: stats[k] for k in SHORT},
                           delta={k: delta[k] for k in SHORT}, **flags))
    count = len(points) - 1
    return dict(points=points, neighbors=count, need=math.ceil(2 * count / 3),
                **{k: sum(v.values()) for k, v in votes.items()}), votes


def classify(m, row, votes):
    def check(defensive):
        d = row["delta_joint"]
        legs = row["delta_legs"]
        return redlines(m, joint_q4=Delta(**d["Q4_59"]), joint_pit=Delta(**d["PIT_59"]),
                        legacy=Delta(**legs["LEGACY_27Y"]), oos=Delta(**legs["OOS6"]),
                        crypto_error=row["crypto_error"],
                        friction={k: Delta(**v) for k, v in row["delta_friction"].items()},
                        pit=Delta(**legs[PIT]), pit59=Delta(**d["PIT_59"]),
                        winner_losses=[v["loss"] for v in row["winners_base"].values()],
                        neighbors=votes["defense" if defensive else "attack"],
                        stress=row["stress"], defensive=defensive)
    a, b = check(False), check(True)
    return dict(attack=a["gates"], defense=b["gates"],
                verdict="进攻型" if a["go"] else "防守型" if b["defensive"] else "No-Go")


def paired_stats(a, b):
    return {key: compare_paths(a[key], b[key]) for key in SHORT}


def winner_sets(ref_legs, legs):
    return {k: winner_check(ref_legs[k], r) for k, r in legs.items() if "_journal" in r}


def summarize_case(m, runs, benchmarks, reference):
    legs, combined, friction, paths = runs
    ref_legs, ref_joint, ref_friction, ref_paths = benchmarks[reference]
    original, base_joint, base_friction, base_paths = benchmarks["BASE"]
    errors = {k: max_error(original[k], legs[k]) for k in ("CORE6", "OOS6", "CR_89")}
    errors.update({k: max_error(base_friction[k], friction[k]) for k in CR_STRESS})
    if not m.strict and max(errors.values()) != 0.:
        raise AssertionError("未受影响的加密腿出现差异")
    return dict(model=asdict(m), reference=reference,
                legs={k: brief(r) for k, r in legs.items()},
                joint={k: brief(r) for k, r in combined.items()},
                delta_joint=changes(ref_joint, combined), vs_base=changes(base_joint, combined),
                delta_legs=changes(ref_legs, legs),
                friction={k: brief(r) for k, r in friction.items()},
                delta_friction=changes(ref_friction, friction),
                crypto_errors_vs_base=errors, crypto_error=max(errors.values()),
                crisis=crisis_windows(legs[PIT]),
                diagnostics={k: diagnostics(r) for k, r in legs.items() if "_journal" in r},
                winners_base=winner_sets(original, legs), winners_matched=winner_sets(ref_legs, legs),
                stress=paired_stats(ref_paths, paths), stress_vs_base=paired_stats(base_paths, paths))


def main():
    started = time.perf_counter()
    elapsed = {}
    rows, benchmarks = {}, {}
    sampling = Sampling()

    def timed(label, fn, *args):
        t = time.perf_counter()
        value = fn(*args)
        elapsed[label] = elapsed.get(label, 0.) + time.perf_counter() - t
        return value

    data = timed("load", cr.load_all_clean_us_data)
    bundle = timed("load", ref.load_crypto_bundle)
    cases = {**CONTROL, **CENTERS, **{"A1+" + k: replace(m, a1=True) for k, m in CENTERS.items()}}
    for name, m in cases.items():
        t = time.perf_counter()
        module = "controls" if name in CONTROL else "interactions" if m.a1 else m.code[:2]
        legs, combined = timed(module, run_markets, data, bundle, m)
        friction = timed("friction", high_friction, data, bundle, m)
        paths, inputs = timed("stress", sampling.run, data, bundle, m)
        runs = legs, combined, friction, paths
        if name in CONTROL:
            benchmarks[name] = runs
            reference = "STRICT_BASE" if name == "STRICT_A1" else "BASE"
        elif m.a1:
            reference = "STRICT_A1" if m.strict else "A1_ONLY"
        else:
            reference = "STRICT_BASE" if m.strict else "BASE"
        row = timed("statistics", summarize_case, m, runs, benchmarks, reference)
        rows[name] = row
        row["stress_inputs"] = inputs
        if name in CENTERS:
            row["plateau"], votes = timed("grid", plateau, data, bundle, m, row, benchmarks[reference][1])
            row["redlines"] = classify(m, row, votes)
        elif name not in CONTROL:
            row["vs_A1_ONLY"] = changes(benchmarks["A1_ONLY"][1], combined)
            row["a1_marginal"] = {}
            row["interaction"] = {}
            for key, values in row["joint"].items():
                solo = rows[m.code]
                row["a1_marginal"][key] = {
                    f: values[f] - solo["joint"][key][f] for f in ("cagr_pct", "maxdd_pct")}
                row["interaction"][key] = {
                    f: row["delta_joint"][key][f] - solo["delta_joint"][key][f] for f in ("cagr", "mdd")}
        row["elapsed_s"] = time.perf_counter() - t
        print(f"{name}  用时 {row['elapsed_s']:.2f} 秒，累计 {time.perf_counter()-started:.2f} 秒", flush=True)

    bridge = {}
    for k, b in benchmarks["BASE"][0].items():
        strict = benchmarks["STRICT_BASE"][0][k]
        bridge[k] = dict(max_abs_usd=float(np.max(np.abs(np.subtract(b["_eq"], strict["_eq"])))),
                         first_diff=next((d for d, x, y in zip(b["_dates"], b["_eq"], strict["_eq"])
                                          if x != y), None))
    grid_size = sum(len(rows[k]["plateau"]["points"]) for k in CENTERS)
    assert grid_size == 49
    output = dict(controls=list(CONTROL), centers=list(CENTERS), grid_size=grid_size,
                  sampling=dict(seed=20261213, runs=5000, block=30, horizon=1825,
                                start=sampling.calendar[0], end=sampling.calendar[-1],
                                observations=len(sampling.calendar), shared=True),
                  rules=dict(primary=list(SHORT), long=list(LONG), winner_reference="BASE",
                             stress_raw=True, plateau_attack="两池年化正增且回撤不增",
                             plateau_defense="两池回撤降至少1个百分点且年化损失不超过0.30个百分点"),
                  bridge=bridge, cases=rows, elapsed_s=elapsed)
    elapsed["total"] = time.perf_counter() - started
    path = Path(__file__).with_name("results_dir3_cta_cert.json")
    path.write_text(json.dumps(output, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf8")
    print("分模块耗时（秒）", elapsed, flush=True)


if __name__ == "__main__":
    main()
