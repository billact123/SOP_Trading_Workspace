"""三路增长前沿的单次回放、双基线配对及分阶段认证。"""
from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path
from functools import lru_cache
from bisect import bisect_left, bisect_right
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from itertools import groupby, product
from statistics import pstdev

import numpy as np

if __package__:
    from . import run_dir3_cta_cert as d
    from .fetch_defensive_metals_27y import OUT, load_defensive_asset_csv
else:
    import run_dir3_cta_cert as d
    from fetch_defensive_metals_27y import OUT, load_defensive_asset_csv

cr, ref = d.cr, d.ref
us_cfg, crypto_cfg = d.us_cfg, d.crypto_cfg
Delta, difference, winner_check = d.Delta, d.difference, d.winner_check
block_indices, simulate_paths = d.block_indices, d.simulate_paths
GOLD, SILVER, ENERGY = "GOLD_27Y", "SILVER_27Y", "XLE_27Y"
T1 = ("T1_GOLD_EMA100", "T1_PM_INVVOL", "T1_PM_MOM", "T1_BEAR_ONLY_PM")
XLE = "T1_PM_XLE_MOM"
F1, F2, F3 = FISH = ("T2_F1_PCT_ATR_CAP", "T2_F2_PROFIT_RATCHET", "T2_F3_BLOWOFF_TIGHTEN")
M1, M2, M3, M4 = T3 = ("T3_M1_BTC_ALIGN", "T3_M2_CR_RS_TILT", "T3_M3_V6_TP_UPG", "T3_M4_CR_BREADTH")
FIXED_SCALES = (.90, 1., 1.05, 1.10)


@dataclass(frozen=True)
class Model:
    code: str = "BASE"
    side: str = "us_only"
    a1: bool = False
    length: int = 100
    def_mult: float = .75
    slv_cap: float = .35
    roc: int = 63
    k: float = 1.5
    trigger: float = 5.
    tight: float = 2.5
    ext: float = .25
    hi: float = 1.1
    lo: float = .70
    tp: float = 1.5
    fixed: float | None = None

    @property
    def sweep(self):
        return self.code in (*T1, XLE)

    @property
    def silver_cap(self):
        return .5 if self.code in (T1[2], XLE) else self.slv_cap

    @property
    def us(self):
        return self.sweep or self.code in FISH and self.side != "cr_only"

    @property
    def crypto(self):
        return self.code in T3 or self.code in FISH and self.side != "us_only"


BASE = Model()
BASE_A1 = Model("BASE_A1", a1=True)
CENTERS = {s: Model(s) for s in (*T1, *FISH)}
CENTERS.update({s: Model(s, "cr_only") for s in T3})
CENTERS[M2] = replace(CENTERS[M2], hi=1.2, lo=.8)
EXPERIMENTS = tuple(replace(m, side=side) for m in CENTERS.values()
                    for side in (("us_only", "cr_only", "both") if m.code in FISH else (m.side,)))


def paired(m, baseline):
    if baseline not in (BASE, BASE_A1):
        raise ValueError("未知基线")
    return replace(m, a1=baseline.a1 and not (m.code == F1 and m.us))


def grid(m):
    code = m.code
    if code in T1:
        param, values = {T1[1]: ("slv_cap", (.25, .35, .5)), T1[2]: ("roc", (42, 63, 84))
                         }.get(code, ("def_mult", (.5, .75, 1.)))
        return [replace(m, length=n, **{param: x}) for n, x in product((50, 100, 150, 200), values)]
    if code == F1:
        return [replace(m, k=k) for k in (1.25, 1.5, 1.75, 2.)]
    if code == F2:
        return [replace(m, trigger=r, tight=t) for r, t in product((4, 5, 6, 8), (2.25, 2.5, 2.75))]
    if code == F3:
        return [replace(m, ext=e, tight=t) for e, t in product((.2, .25, .3, .35), (2.25, 2.5))]
    if code == M3:
        return [replace(m, tp=t) for t in (1.3, 1.4, 1.5, 1.65, 1.8)]
    weights = {M1: ((1.05, .75), (1.1, .7), (1.15, .65), (1., .6), (1., 0.)),
               M2: ((1.15, .85), (1.2, .8), (1.25, .75)),
               M4: ((1.05, .8), (1.1, .7), (1.15, .65), (1., .65))}
    return [replace(m, hi=h, lo=l) for h, l in weights[code]]


class Asset:
    def __init__(self, rows, m):
        self.rows = rows
        self.dates = sorted(rows)
        self.close = [rows[t][-1] for t in self.dates]
        self.ema = cr.cr_ema(self.close, m.length)
        self.returns = [b / a - 1 for a, b in zip(self.close, self.close[1:])]

    def before(self, date):
        return bisect_left(self.dates, date) - 1

    def price(self, date, close=False):
        if date in self.rows:
            return self.rows[date][-1 if close else 0]
        i = self.before(date)
        return self.close[i] if i >= 0 else 0.


def weights(assets, date, regime, m):
    if regime == 2 or (m.code == T1[3] and regime != -1):
        return {}
    scores = {}
    for sym, a in assets.items():
        i = a.before(date)
        if i < 0 or not a.close[i] > a.ema[i]:
            continue
        if m.code in (T1[2], XLE):
            roc = a.close[i] / a.close[i-m.roc] - 1 if i >= m.roc else 0.
            if roc > 0:
                scores[sym] = roc
        else:
            vol = pstdev(a.returns[i-20:i]) if i >= 20 else 0.
            scores[sym] = 1 / vol if vol > 0 else 0.
    if not scores:
        return {}
    if m.code in (T1[2], XLE):
        top = sorted(scores, key=lambda s: (-scores[s], s))[:2]
        w = dict(zip(top, (.7, .3) if len(top) == 2 else (1.,)))
    else:
        if not all(scores.values()):
            scores = dict.fromkeys(scores, 1.)
        w = {s: v / sum(scores.values()) for s, v in scores.items()}
    cap = m.silver_cap
    if w.get(SILVER, 0.) > cap:
        for s in w.keys() - {SILVER}:
            w[s] += w[SILVER] - cap
        w[SILVER] = cap
    return w


class Sweep:
    """现金由主账本持有，防御子账只记录数量与逐笔现金流。"""
    def __init__(self, m, rows=None, cost=.001):
        keys = (GOLD,) if m.code == T1[0] else (GOLD, SILVER)
        if m.code == XLE:
            keys += (ENERGY,)
        self.assets = {s: Asset(rows[s] if rows is not None else
                                load_defensive_asset_csv(OUT / (s + ".csv")), m) for s in keys}
        self.qty = dict.fromkeys(keys, 0.)
        self.m, self.cost = m, cost
        self.fills, self.history = [], []

    def value(self, date, close=False):
        return sum(self.qty[s] * a.price(date, close) for s, a in self.assets.items())

    def trade(self, date, s, amount, cash, reason):
        if date not in self.assets[s].rows:
            return cash
        price = self.assets[s].price(date)
        mv = self.qty[s] * price
        amount = max(-mv, min(amount, cash / (1 + self.cost)))
        if not amount:
            return cash
        self.qty[s] = (mv + amount) / price
        fee = abs(amount) * self.cost
        self.fills.append((date, s, amount, fee, reason))
        return max(0., cash - (amount + fee))

    def raise_cash(self, date, cash, need, reason):
        for s in self.assets:
            if cash >= need:
                break
            cash = self.trade(date, s, (cash - need) / (1 - self.cost), cash, reason)
        return cash

    def rebalance(self, date, cash, equity, free, qqq, regime, share, latched):
        budget = 0. if latched or regime == 2 else free * max(0., 1 - share) * self.m.def_mult
        target = min(budget, max(0., free - qqq))
        w = weights(self.assets, date, regime, self.m) if target else {}
        orders = []
        silver_order = 0.
        for s, a in self.assets.items():
            if date not in a.rows:
                continue
            tgt = target * w.get(s, 0.)
            diff = tgt - self.qty[s] * a.price(date)
            if tgt == 0 or abs(diff) >= .05 * equity:
                if s == SILVER:
                    silver_order = diff
                else:
                    orders.append((diff, s))

        # 先结算其他资产卖单，再按可成交的买单估算白银上限。缺报价的持仓只盯市。
        buys = []
        for diff, s in sorted(orders):
            if diff < 0:
                cash = self.trade(date, s, diff, cash, "调仓")
            elif diff > 0:
                buys.append((diff, s))

        silver = self.assets.get(SILVER)
        if silver and date in silver.rows:
            cap = self.m.silver_cap
            current = self.qty[SILVER] * silver.price(date)
            other = sum(self.qty[s] * a.price(date) for s, a in self.assets.items() if s != SILVER)
            planned = sum(diff for diff, _ in buys)
            # S <= cap * min(目标总额, 其他市值 + S)。若买入受现金限制，
            # 卖出一元白银仅可净买 q 元其他资产，联立求出卖后可保留的最大 S。
            q = (1 - self.cost) / (1 + self.cost)
            funded = cap * (other + cash / (1 + self.cost) + q * current) / (1 - cap + cap * q)
            limit = min(cap * target, cap * (other + planned) / (1 - cap), funded)
            projected = other + min(planned, cash / (1 + self.cost))
            excess = current > limit or (current > 0 and (
                current / target > cap or current / (projected + current) > cap))
            if excess or silver_order < 0:
                # 留出浮点乘除的舍入余量，不能让成交后的占比向上越界。
                ceiling = max(0., limit - 16 * math.ulp(max(current, limit)))
                diff = min(silver_order, ceiling - current)
                cash = self.trade(date, SILVER, diff, cash, "硬上限" if diff < silver_order else "调仓")
                silver_order = 0.

        for diff, s in buys:
            cash = self.trade(date, s, diff, cash, "调仓")
        if silver_order > 0:
            # 买入只依赖其他资产实际成交额，禁止用未成交目标扩大分母。
            other = sum(self.qty[s] * a.price(date) for s, a in self.assets.items() if s != SILVER)
            limit = min(cap * target, cap * other / (1 - cap))
            room = max(0., limit - current - 16 * math.ulp(limit))
            cash = self.trade(date, SILVER, min(silver_order, room), cash, "调仓")
        if silver and date in silver.rows:
            held = self.qty[SILVER] * silver.price(date)
            if held and (not target or held / target > cap or held / self.value(date) > cap):
                raise ArithmeticError(f"{date} 白银实际成交后超限")
        return cash


def enter(book, log, order, ent, amount, risk, equity, t, i, fee, signal_close, m):
    p = d.fill(book, log, order, ent, amount, risk, equity, t, i, d.BASE, fee)
    x = p.tranches[0]
    x.entry_atrp = order.atr / signal_close
    x.risk_dist = abs(ent - order.sl)
    if p.eng == "V6" and m.code == M3:
        x.tp = ent + p.d * m.tp * x.risk_dist
    return p


def trail(p, m, high, low, close, atr, ema20, i):
    us = p.eng == "A"
    if p.eng == "V6" or (us and i <= p.entry_i) or not math.isfinite(atr):
        return
    x = p.tranches[0]
    direction = p.d
    better = max if direction == 1 else min
    x.peak = better(x.peak, high if direction == 1 else low)
    eff = min(atr, 1.5 * x.atr0) if us and m.a1 else atr
    mult = 3.5
    if m.code in FISH and (m.us if us else m.crypto):
        mfe = direction * (x.peak - x.entry) / x.risk_dist
        if m.code == F1:
            eff = min(atr / close, m.k * x.entry_atrp) * close
        elif m.code == F2 and mfe >= m.trigger:
            mult = m.tight
        elif m.code == F3 and mfe >= 3 and ema20 > 0 and direction * (close / ema20 - 1) >= m.ext:
            mult = m.tight
    x.cur_sl = better(x.cur_sl, x.peak - direction * mult * eff)


def us_run(data, pool="Q4_NEW34", m=BASE, *, start=None, end=ref.US_END, cfg=None, assets=None, def_cost=.001):
    pit = pool == "PIT_TOP30_27Y"
    cfg = cfg or us_cfg(pit)
    start = start or ref.US_START[pool]
    symbols = [u for u in ref.make_us_pools(data)[pool] if u.symbol not in cfg.exclude_symbols]
    by = {u.symbol: u for u in symbols}
    qqq = data["QQQUSDT"]
    regimes, shares = cr.build_clean_us_macro(qqq, data["VIX"])
    spy = cr.build_clean_spy_r63(data["SPYUSDT"])
    calendar = list(qqq.by_date)
    dates = [d for d in calendar if start <= d <= end]
    active, last_sig, pending = {}, {}, []
    eqs, idle, log = [], [], d.Journal()
    cash = peak = 10000.
    core = 0.
    latched = False
    allowed = year = None
    sweep = Sweep(m, assets, def_cost) if m.sweep else None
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
            allowed = d.pit_top30(symbols, ds)
        regime = regimes[dates[di-1]] if di else 2
        if sweep:
            equity, sat = valuation(cash + core * op + sweep.value(ds), "open")
            latched |= cfg.breaker_dd > 0 and (peak - equity) / peak >= cfg.breaker_dd
            if latched:
                cash = sweep.raise_cash(ds, cash, math.inf, "熔断")
                if core > 0:
                    sell_core(core)
            for sym, p in list(active.items()):
                u = by[sym]
                i = u.by_date.get(ds)
                price = u.bars[i]["open"] if i is not None else None
                cash += d.open_actions(p, price, ds, cfg, log)
                if not p.tranches:
                    del active[sym]
            _, sat = valuation(0., "open")
        else:
            if (frac <= 0 or latched) and core > 0:
                sell_core(core)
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
            scale = cfg.sector_scales[min(cnt, 2)]
            tilt = 1.75 / 1.50 if o.score >= .30 else (1.20 / 1.50 if o.score < .10 else 1.)
            risk = equity * cfg.risk_pct * risk_mult * scale * tilt
            room = min(equity * .50 - (p.qty * px if p else 0.), equity - sat)
            target = d.size(o, p, ent, risk, room, 50., d.BASE)
            if target < 50:
                continue
            need = target + target * fee
            if sweep and cash < need:
                cash = sweep.raise_cash(ds, cash, need, "卫星")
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
            if sweep:
                cash = max(0., cash)
            enter(active, log, o, ent, amount, risk, equity, ds, i, amount * fee,
                  u.close[u.by_date[o.time]], m)
            sat += amount
        pending = []
        share = min(frac, core_cap)
        def_mv = sweep.value(ds) if sweep else 0.
        eq2, sats = valuation(cash + core * op + def_mv, "open")
        free = max(0., eq2 - sats)
        if latched or share <= 0:
            if core > 0:
                sell_core(core)
        else:
            current = core * op
            target = free * share
            diff = target - current
            if (current <= 1e-6 and target >= .05 * eq2) or abs(diff) >= .05 * eq2:
                if diff > 0:
                    buy = min(diff, cash / (1. + fee))
                    if buy >= 50:
                        core += buy / (op * (1. + slip))
                        cash -= buy + buy * fee
                elif core > 0:
                    sell_core(min(core, min(-diff, current) / op))

        if sweep:
            cash = sweep.rebalance(ds, max(0., cash), equity, free, core * op, regime, frac, latched)
            sweep.history.append((ds, cash, core * op, sats, sweep.value(ds), regime, latched))

        for sym, p in list(active.items()):
            u = by[sym]
            i = u.by_date.get(ds)
            if i is None:
                continue
            b = u.bars[i]
            for x in list(p.tranches):
                if i <= p.entry_i:
                    continue
                if b["low"] <= x.cur_sl:
                    gap = b["open"] <= x.cur_sl
                    cash += d.settle(p, x, min(b["open"], x.cur_sl), ds,
                                   "SL_GAP" if gap else "SL_HIT", cfg, log)
            if not p.tranches:
                del active[sym]
        _, sats = valuation(0., "close")
        eq = cash + core * qb["close"] + sats
        if sweep:
            eq += sweep.value(ds, True)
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
                trail(p, m, u.high[i], u.low[i], u.close[i], u.atr14[i], u.ema20[i], i)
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
            o = d.us_signal(u, i, ds, regimes[ds], spy.get(ds, math.nan), d.BASE, p)
            if o:
                pending.append(o)
                last_sig[sym] = di
    return d.result(m, cfg, dates, eqs, latched, log, active, _idle_frac=idle, _sweep=sweep)


@dataclass(frozen=True)
class Daily:
    trend: int | None = None
    rs: float | None = None


def daily_features(coins):
    """按 UTC 日聚合六根已收盘柱。值只投递到次日，缺日不延用旧信号。"""
    tables = {}
    for sym, cd in coins.items():
        closes = {}
        for day, group in groupby(cd.b4h, key=lambda b: b.open_ms // 86400000):
            bars = list(group)
            if len(bars) == 6 and all(b.open_ms == day * 86400000 + j * d.H4
                                      and b.close_ms == b.open_ms + d.H4 - 1
                                      for j, b in enumerate(bars)):
                closes[day] = bars[-1].close
        tables[sym] = closes
    btc = tables.get("BTCUSDT", {})
    features = {}
    for sym, rows in tables.items():
        days, prices = list(rows), list(rows.values())
        fast, slow = cr.cr_ema(prices, 10), cr.cr_ema(prices, 34)
        for i, day in enumerate(days):
            trend = rs = None
            if i >= 33:
                trend = int(fast[i] > slow[i]) - int(fast[i] < slow[i])
            if i >= 63 and day in btc and days[i-63] in btc:
                rs = prices[i] / prices[i-63] - btc[day] / btc[days[i-63]]
            features.setdefault(day + 1, {})[sym] = Daily(trend, rs)
    return features


def risk_weight(m, sym, direction, snapshot):
    if m.fixed is not None:
        if m.fixed not in FIXED_SCALES or m.code not in (M1, M2, M4):
            raise ValueError("未注册的固定风险对照")
        return m.fixed
    if m.code == M1 and sym != "BTCUSDT":
        trend = snapshot.get("BTCUSDT", Daily()).trend
        if trend:
            return m.hi if trend == direction else m.lo
    if m.code == M2:
        valid = [s for s, x in snapshot.items() if x.rs is not None and math.isfinite(x.rs)]
        if len(valid) >= 3 and sym in valid:
            valid.sort(key=lambda s: (-direction * snapshot[s].rs, s))
            k = max(1, len(valid) // 3)
            return m.hi if sym in valid[:k] else m.lo if sym in valid[-k:] else 1.
    if m.code == M4:
        trends = [x.trend for x in snapshot.values() if x.trend is not None]
        if trends:
            ratio = trends.count(direction) / len(trends)
            return m.hi if ratio >= .8 else m.lo if ratio < .4 else 1.
    return 1.


def crypto_run(bundle, m=BASE, *, oos=False, cfg=None, start=None, end=None):
    cfg = cfg or crypto_cfg(oos)
    key = "oos" if oos else "main"
    coins = {s: cd for s, cd in bundle["coins_" + key][40].items() if s not in cfg.exclude_symbols}
    btc = bundle["btc_atrp_" + key]
    rates = {} if oos else bundle["funding_main"]
    start = d.ms(start or ("2018-01-01" if oos else "2021-01-01"))
    end = d.ms(end or ("2021-01-01" if oos else "2027-01-01"))
    features = daily_features(coins) if m.code in (M1, M2, M4) else {}
    ema = {s: cr.cr_ema([b.close for b in cd.b4h], 20) for s, cd in coins.items()} if (
        m.code == F3 and m.crypto) else {}
    theory, filled = [], []
    times = sorted({b.open_ms for cd in coins.values() for b in cd.b4h if start <= b.open_ms < end})
    cash = peak = 10000.
    active, last, pending = {}, {}, []
    daily, free, curve = {}, {}, []
    log = d.Journal()
    latched = False
    for t in times:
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

        for o, mult in sorted(pending, key=lambda pair: -pair[0].score):
            sym = o.sym
            p = active.get(sym)
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if (i is None or t != o.time + d.H4 or latched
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
            risk = cash * eff * mult
            amount = d.size(o, p, ent, risk, room, 20., d.BASE)
            if amount:
                enter(active, log, o, ent, amount, risk, cash, t, i, amount * cfg.fee_side,
                      cd.b4h[cd.idx4h[o.time]].close, m)
                log.orders[-1].update(risk_mult=mult, equity=cash, total_notional=sum(
                    v.notional for v in active.values()))
                filled.append(mult)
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
                cash += d.settle(p, x, price, b.close_ms, tag, cfg, log, rates.get(sym))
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
                p.mark(p.entry, t + d.H4 - 1, log)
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
                trail(p, m, b.high, b.low, b.close, cd.atr14[i], ema[sym][i] if ema else math.nan, i)
        if latched:
            continue
        for sym, cd in coins.items():
            i = cd.idx4h.get(t)
            if i is None or i - last.get(sym, -4) < 4:
                continue
            p = active.get(sym)
            o = d.crypto_signal(cd, i, p, d.BASE, cfg, btc)
            if o:
                mult = risk_weight(m, sym, o.d, features.get(t // 86400000, {}))
                theory.append(mult)
                last[sym] = i
                if mult > 0:
                    pending.append((o, mult))
    return d.result(m, cfg, list(daily), list(daily.values()), latched, log, active,
                  avg_risk_mult_theory=math.fsum(theory) / len(theory) if theory else math.nan,
                  avg_risk_mult_filled=math.fsum(filled) / len(filled) if filled else math.nan,
                  signals=len(theory), zero_weight=theory.count(0.),
                  _free_frac=list(free.values()), _4h_eq=curve, _times=times)


def joint(us, crypto, start, apr=0.):
    if not us["_dates"] or not crypto["_dates"]:
        raise ValueError("联合账户缺少有效样本")
    if apr not in (0., .02, .04):
        raise ValueError("未注册生息档")
    end = min(us["_dates"][-1], crypto["_dates"][-1])

    def inputs(leg, idle):
        n = bisect_right(leg["_dates"], end)
        return [leg[k][:n] for k in ("_dates", "_eq", idle)]

    r = cr.run_clean_joint(*inputs(us, "_idle_frac"), *inputs(crypto, "_free_frac"),
                           start, fix_lagged_idle_yield=True, add_yield=bool(apr),
                           us_earn_apr=apr, cr_earn_apr=0.)
    if not r:
        raise ValueError("两腿无重叠交易日")
    r.update(d.metrics(r["_eq"]), start=r["_dates"][0], end=r["_dates"][-1], apr=apr)
    return r


def account(data, bundle, pool, m=BASE, *, long=False, raw=False, apr=0., assets=None):
    start = "2018-01-01" if long else "2021-01-01"
    main = crypto_run(bundle, m, cfg=crypto_cfg(raw=raw))
    crypto = main
    if long:
        oos = crypto_run(bundle, m, oos=True, cfg=crypto_cfg(True, raw))
        crypto = d.splice(oos, main)
    us = us_run(data, pool, m, start=start, end=crypto["_dates"][-1],
                cfg=us_cfg(pool == "PIT_TOP30_27Y", raw), assets=assets)
    return dict(us=us, crypto=crypto, joint=joint(us, crypto, start, apr))


class Sampling:
    """同一对象跨池和模型复用种子、日历及块索引。"""
    def __init__(self, runs=5000):
        self.runs = runs
        self.calendar = None

    def paths(self, sample):
        for leg in ("us", "crypto"):
            r = sample[leg]
            cfg = r["_cfg"]
            if (cfg.dd_throttle or cfg.breaker_dd or r["trips"]
                    or not r["_dates"][0].startswith("2021-01")):
                raise ValueError("抽样输入必须从 2021 年独立起跑且关闭降档和熔断")
        pairs = sample["joint"]["_paired"]
        dates = [v[0] for v in pairs]
        if self.calendar is None:
            self.indices = block_indices(len(dates), runs=self.runs)
            self.calendar = dates
        if dates != self.calendar or sample["joint"]["apr"]:
            raise ValueError("抽样日历或生息口径不一致")
        return simulate_paths([(v[1], v[3]) for v in pairs], self.indices)


def compare_paths(base, candidate):
    n = len(base["final"])
    if not n or any(len(v) != n or not np.isfinite(v).all()
                    for paths in (base, candidate) for v in paths.values()):
        raise ValueError("空路径、非有限值或路径数不一致")
    r = d.compare_paths(base, candidate)
    for pct in (50, 95):
        i = int(n * pct / 100)
        r[f"delta_p{pct}"] = float(np.sort(candidate["mdd_pct"])[i] - np.sort(base["mdd_pct"])[i])
    r["delta_median"] = r["candidate"]["median_cagr"] - r["base"]["median_cagr"]
    return r


SHORT = ("Q4_59", "PIT_59")
LONG = ("Q4_89", "PIT_89")
METAL_STRESS = ("Q4_DEF_10+15", "PIT_DEF_10+15")


def stress_pass(row, defensive):
    keys = ("delta_p99", "delta_trip", "delta_p50", "delta_p95", "delta_median", "p_win")
    if not row or row.get("runs") != 5000 or not all(
            row.get(k) is not None and math.isfinite(row[k]) for k in keys):
        return False
    if row["delta_trip"] > 0 or not 0 <= row["p_win"] <= 1:
        return False
    if defensive:
        return max(row["delta_p50"], row["delta_p95"], row["delta_p99"]) <= -.50 and (
            row["delta_median"] >= -.30)
    return row["p_win"] >= .85 and row["delta_p99"] <= 0


def redlines(m, *, joints, legs, unchanged, friction, winners, neighbors, stress,
             yield2=None, defensive=False, baseline=BASE_A1):
    """各增量为百分点，损伤率、概率为小数。BASE 只作增量对照。"""
    def valid(x):
        return isinstance(x, Delta) and x.valid

    def short(x):
        return valid(x) and (x.mdd <= -1 and x.cagr >= -.30 if defensive
                             else x.cagr >= .30 and x.mdd <= .20)

    def protect(x):
        return valid(x) and (x.mdd <= -.5 and x.cagr >= -.30 if defensive else x.cagr > 0)

    def history(x):
        return protect(x) if defensive else valid(x) and x.cagr >= 0 and x.mdd <= .50

    def longer(x):
        return protect(x) if defensive else valid(x) and x.cagr >= 0

    g1 = all(short(joints.get(k)) for k in SHORT) and all(longer(joints.get(k)) for k in LONG)
    if m.sweep:
        extra = yield2 or {}
        g1 &= all((short if defensive else protect)(extra.get(k)) for k in SHORT)
        if defensive:
            g1 &= all(longer(extra.get(k)) for k in LONG)
    markets = (("us", "LEGACY_27Y", "PIT_TOP30_27Y", m.us), ("crypto", "OOS6", "CORE6", m.crypto))
    g2 = all(history(legs.get(key)) if affected else unchanged.get(name) == 0.
             for name, key, _, affected in markets)
    costs = ((d.US_STRESS if m.us else ()) + (d.CR_STRESS if m.crypto else ())
             + (METAL_STRESS if m.sweep else ()))
    g3 = all(protect(friction.get(k)) and friction[k].trips <= 0 for k in costs)
    g4 = short(joints.get("PIT_59")) and all(protect(legs.get(key))
                                             for _, _, key, affected in markets if affected)
    g5 = bool(winners) and all(x is not None and math.isfinite(x) and x <= .05 for x in winners)
    expected = set(grid(m)) - {m}
    complete = set(neighbors) == expected and all(
        pair is not None and valid(pair.get(k)) for pair in neighbors.values() for k in SHORT)
    votes = 0
    if complete:
        for pair in neighbors.values():
            votes += all((pair[k].mdd < 0 and pair[k].cagr >= -.50) if defensive
                         else pair[k].cagr > 0 for k in SHORT)
    center = m in (paired(x, baseline) for x in EXPERIMENTS)
    g6 = center and complete and votes >= math.ceil(2 * len(expected) / 3)
    g7 = all(stress_pass(stress.get(k), defensive) for k in SHORT)
    gates = [bool(x) for x in (g1, g2, g3, g4, g5, g6, g7)]
    return dict(gates=gates, votes=votes, defensive=defensive,
                go=baseline == BASE_A1 and all(gates))


# 第二阶段只编排冻结模型。单腿保留完整历史，联合腿按各自起跑日重建。
RESULT = Path(__file__).with_name("results_growth_frontier_cert.json")
POOLS = {"Q4": "Q4_NEW34", "PIT": "PIT_TOP30_27Y"}
TERMS = {"59": "2021-01-01", "89": "2018-01-01"}
YIELDS = {"pure": 0., "idle2": .02, "idle4": .04}
BASELINES = (BASE, BASE_A1)


def describe(r):
    row = d.brief(r)
    if "_4h_eq" in r:
        row.update(bars_4h=len(r["_4h_eq"]), fills=len(r["_journal"].orders))
        for key in ("signals", "zero_weight", "avg_risk_mult_theory", "avg_risk_mult_filled"):
            row[key] = r[key]
    sweep = r.get("_sweep")
    if sweep:
        row.update(defense_fills=len(sweep.fills), defense_cost=sum(x[3] for x in sweep.fills),
                   invested_opens=sum(x[4] > 0 for x in sweep.history),
                   min_open_cash=min(x[1] for x in sweep.history))
    return row


def summary(rows):
    return {k: describe(r) for k, r in rows.items()}


def deltas(a, b):
    return {k: difference(a[k], v) for k, v in b.items()}


def crisis(legs):
    # 保留危机前历史持仓，只对窗口内的净值重新计量。
    windows = {}
    for name, (lo, hi) in ref.US_CRISIS_WINDOWS.items():
        windows[name] = {}
        for key, leg in legs.items():
            if leg["_dates"][0][:4] > lo[:4] or leg["_dates"][-1] < hi:
                continue
            dates, eq = leg["_dates"], leg["_eq"]
            i, j = bisect_left(dates, lo), bisect_right(dates, hi)
            windows[name][key] = dict(start=dates[i], end=dates[j-1],
                                      **d.metrics(eq[i:j], 252. if "_idle_frac" in leg else 365.25))
    return windows


def quantiles(paths):
    dd = np.sort(paths["mdd_pct"])
    return {**d.path_stats(paths), "p50_mdd": float(dd[len(dd)//2]),
            "p95_mdd": float(dd[int(.95 * len(dd))])}


class Study:
    def __init__(self):
        self.meta = json.loads((OUT / "metadata.json").read_text(encoding="utf-8"))
        for section, prefix in (("raw", "raw_"), ("assets", "")):
            for name, info in self.meta[section].items():
                path = OUT / f"{prefix}{name}.csv"
                if hashlib.sha256(path.read_bytes()).hexdigest() != info["sha256"]:
                    raise ValueError(f"数据校验失败 {name}")
        self.assets = {k: load_defensive_asset_csv(OUT / f"{k}.csv") for k in self.meta["assets"]}
        self.native = {k: load_defensive_asset_csv(OUT / f"raw_{s}.csv")
                       for k, s in ((GOLD, "GLD"), (SILVER, "SLV"))}
        self.data = cr.load_all_clean_us_data()
        self.bundle = ref.load_crypto_bundle()
        self.sampler = Sampling()
        self.refs = {}

    def us(self, pool, m, *, start=None, end=ref.US_END, raw=False, assets=None, cost=.001, **fees):
        cfg = us_cfg(pool == POOLS["PIT"], raw, **fees)
        return us_run(self.data, pool, m, start=start, end=end, cfg=cfg,
                      assets=self.assets if assets is None else assets, def_cost=cost)

    def combined(self, m, legs, terms=TERMS, yields=YIELDS):
        out = {k: {} for k in yields}
        for term in terms:
            start = TERMS[term]
            c = legs["CORE6"] if term == "59" else d.splice(legs["OOS6"], legs["CORE6"])
            for label, pool in POOLS.items():
                u = self.us(pool, m, start=start, end=c["_dates"][-1])
                for key, apr in yields.items():
                    out[key][label + "_" + term] = joint(u, c, start, apr)
        return out

    def costs(self, m):
        runs = {}
        if m.us or m in BASELINES:
            for key, pool in POOLS.items():
                for fee, slip in ((5, 15), (10, 10)):
                    runs[f"{key}_{fee}+{slip}"] = self.us(
                        pool, m, fee_side=fee / 10000, slip_side=slip / 10000)
                if m.sweep or m in BASELINES:
                    runs[key + "_DEF_10+15"] = self.us(pool, m, cost=.0025)
        if m.crypto or m in BASELINES:
            for key, sl, extra in (("SL40", .004, 0.), ("SL20+EX10", .002, .001)):
                runs[key] = crypto_run(self.bundle, m, cfg=crypto_cfg(sl_slip=sl, extra_all_exit_slip=extra))
        return runs

    def paths(self, m, crypto_model=None):
        c = crypto_run(self.bundle, crypto_model or m, cfg=crypto_cfg(raw=True))
        out = {}
        for label, pool in POOLS.items():
            u = self.us(pool, m, start=TERMS["59"], end=c["_dates"][-1], raw=True)
            j = joint(u, c, TERMS["59"])
            out[label + "_59"] = self.sampler.paths(dict(us=u, crypto=c, joint=j))
        return out

    def markets(self, m):
        legs = {k: self.us(k, m) for k in ref.US_POOLS}
        legs.update(CORE6=crypto_run(self.bundle, m), OOS6=crypto_run(self.bundle, m, oos=True))
        return legs, self.combined(m, legs), self.costs(m), self.paths(m)

    @staticmethod
    def snapshot(markets):
        legs, joints, friction, paths = markets
        return dict(legs=summary(legs), joint={k: summary(v) for k, v in joints.items()},
                    friction=summary(friction), crisis=crisis(legs),
                    paths={k: quantiles(p) for k, p in paths.items()})

    @lru_cache(maxsize=32)
    def short_crypto(self, m):
        # A1 和美股方向不改变加密回放，邻点只缓存日线联合输入。
        r = crypto_run(self.bundle, m)
        return {k: r[k] for k in ("_dates", "_eq", "_free_frac", "signals", "zero_weight",
                                  "avg_risk_mult_filled", "avg_risk_mult_theory")}

    def plateau(self, m, baseline):
        bench = self.refs[baseline][1]["pure"]
        neighbors, rows = {}, []
        for n in grid(m):
            if n == m:
                continue
            cm = replace(n, a1=False, side="cr_only") if n.crypto else BASE
            c = self.short_crypto(cm)
            runs = self.combined(n, {"CORE6": c}, ("59",), {"pure": 0.})["pure"]
            neighbors[n] = deltas(bench, runs)
            rows.append(dict(model=asdict(n), joint=summary(runs), delta=neighbors[n],
                             risk={k: v for k, v in c.items() if not k.startswith("_")}))
        return neighbors, rows

    def case(self, exp, baseline):
        m = paired(exp, baseline)
        bench, ref_joint, ref_cost, ref_paths = self.refs[baseline]
        markets = self.markets(m)
        legs, joints, friction, paths = markets
        errors = {k: d.max_error(bench[k], r) for k, r in legs.items()}
        unchanged = {"us": max(errors[k] for k in ref.US_POOLS),
                     "crypto": max(errors[k] for k in ("CORE6", "OOS6"))}
        wins = {k: winner_check(bench[k], r) for k, r in legs.items()}
        stress = {k: compare_paths(ref_paths[k], paths[k]) for k in SHORT}
        dj = {k: deltas(ref_joint[k], v) for k, v in joints.items()}
        dl, df = deltas(bench, legs), deltas(ref_cost, friction)
        neighbors, rows = self.plateau(m, baseline)
        gates = {key: redlines(m, baseline=baseline, joints=dj["pure"], yield2=dj["idle2"],
                               legs=dl, unchanged=unchanged, friction=df, stress=stress,
                               winners=[r["loss"] for r in wins.values()], neighbors=neighbors,
                               defensive=key == "defense") for key in ("attack", "defense")}
        return dict(model=asdict(m), reference=baseline.code, **self.snapshot(markets),
                    delta_joint=dj, delta_legs=dl, delta_friction=df, max_abs_diff=errors,
                    winners=wins, stress=stress, neighbors=rows, gates=gates,
                    go=any(x["go"] for x in gates.values()))


    def diagnostics(self, baseline):
        legs, joints, _, _ = self.refs[baseline]
        native, extra, fixed = {}, {}, {}
        for key, pool in POOLS.items():
            for name, asset in (("XLE", ENERGY), ("DBC", "DBC")):
                # DBC 与 XLE 角色互换，仅用于扩展诊断。
                m = paired(Model(XLE), baseline)
                row = self.us(pool, m, assets={**self.assets, ENERGY: self.assets[asset]})
                extra[f"{key}_{name}"] = dict(leg=describe(row), delta=difference(legs[pool], row))
        for name, start, codes in (("GLD", "2005-01-01", T1[:1]), ("SLV", "2007-01-01", T1)):
            for pool in ("LEGACY_27Y", POOLS["PIT"]):
                ref_leg = self.us(pool, baseline, start=start)
                group = native[f"{name}_{pool}"] = dict(baseline=describe(ref_leg), models={})
                for code in codes:
                    m = paired(CENTERS[code], baseline)
                    r = self.us(pool, m, start=start, assets=self.native)
                    group["models"][code] = dict(leg=describe(r), delta=difference(ref_leg, r))
        # 固定倍数覆盖全部信号，M1、M2、M4 共享同一批独立对照。
        for scale in FIXED_SCALES:
            m = replace(paired(CENTERS[M1], baseline), fixed=scale)
            controls = dict(CORE6=crypto_run(self.bundle, m), OOS6=crypto_run(self.bundle, m, oos=True))
            pure = self.combined(m, controls, yields={"pure": 0.})["pure"]
            fixed[str(scale)] = dict(legs=summary(controls), delta_legs=deltas(legs, controls),
                                     joint=summary(pure), delta_joint=deltas(joints["pure"], pure))
        return dict(native=native, extended=extra, fixed=fixed)

    def interactions(self, eligible):
        # 仅交叉已通过的独立美股、加密单腿；无优胜项时不事后挑选替代品。
        pairs = {}
        for u, c in product(eligible, repeat=2):
            if u.side != "us_only" or c.side != "cr_only":
                continue
            ref_joint, paths = self.refs[BASE_A1][1], self.refs[BASE_A1][3]
            legs = dict(CORE6=crypto_run(self.bundle, c), OOS6=crypto_run(self.bundle, c, oos=True))
            joint_runs = self.combined(u, legs)
            cand = self.paths(u, c)
            pairs[u.code + "+" + c.code] = dict(
                joint={k: summary(v) for k, v in joint_runs.items()},
                delta_joint={k: deltas(ref_joint[k], v) for k, v in joint_runs.items()},
                stress={k: compare_paths(paths[k], cand[k]) for k in SHORT})
        return dict(eligible=[asdict(m) for m in eligible], pairs=pairs)


def run_matrix():
    t = time.perf_counter()
    study = Study()
    results = dict(metadata=study.meta, baselines={}, cases={}, diagnostics={},
                   sampling=dict(seed=20261213, runs=5000, block=30, horizon=1825),
                   crisis_windows=ref.US_CRISIS_WINDOWS)
    eligible = []
    for b in BASELINES:
        study.refs[b] = study.markets(b)
        results["baselines"][b.code] = study.snapshot(study.refs[b])
        print(b.code, "ready", flush=True)
    for i, exp in enumerate(EXPERIMENTS, 1):
        key = exp.code + "/" + exp.side
        cases = results["cases"][key] = {}
        for b in BASELINES:
            row = cases[b.code] = study.case(exp, b)
            if row["go"]:
                eligible.append(paired(exp, b))
            print(i, b.code, key, row["go"], round(time.perf_counter()-t, 1), flush=True)
    for b in BASELINES:
        results["diagnostics"][b.code] = study.diagnostics(b)
    results["interactions"] = study.interactions(eligible)
    sampler = study.sampler
    results["sampling"].update(first=sampler.calendar[0], last=sampler.calendar[-1],
                               n=len(sampler.calendar),
                               index_sha256=hashlib.sha256(sampler.indices.tobytes()).hexdigest())
    content = json.dumps(results, default=asdict, ensure_ascii=False, allow_nan=False, indent=2)
    RESULT.write_text(content + "\n", encoding="utf-8")
    print("completed", len(results["cases"]), "eligible", len(eligible),
          "seconds", round(time.perf_counter()-t, 2), flush=True)



def verify_matrix(data):
    """从导出的原始指标独立核算增量，检查冻结样本、邻点和判定是否齐全。"""
    def require(ok, name):
        if not ok:
            raise ValueError(f"验收不通过 {name}")

    def check_delta(a, b, delta):
        require((a["start"], a["end"], a["bars"]) == (b["start"], b["end"], b["bars"]),
                "对照日历")
        require(delta == dict(cagr=b["cagr_pct"] - a["cagr_pct"],
                              mdd=b["maxdd_pct"] - a["maxdd_pct"],
                              trips=b.get("trips", 0) - a.get("trips", 0)), "未舍入增量")

    def unpack(rows):
        return {key: Delta(**v) for key, v in rows.items()}

    def check_finite(value):
        if isinstance(value, dict):
            for item in value.values():
                check_finite(item)
        elif isinstance(value, (tuple, list)):
            for item in value:
                check_finite(item)
        elif isinstance(value, float):
            require(math.isfinite(value), "非有限数值")

    check_finite(data)
    leg_keys = {*ref.US_POOLS, "CORE6", "OOS6"}
    sample = data["sampling"]
    indices = block_indices(sample["n"])
    require((sample["seed"], sample["runs"], sample["block"], sample["horizon"]) ==
            (20261213, 5000, 30, 1825), "抽样规格")
    require(sample["index_sha256"] == hashlib.sha256(indices.tobytes()).hexdigest(), "共享索引")
    require(len(data["cases"]) == 17, "中心数")
    eligible = []
    for b in BASELINES:
        bench = data["baselines"][b.code]
        require(set(bench["legs"]) == leg_keys, "基线六个单腿")
        require(set(bench["paths"]) == set(SHORT), "基线路径")
        diag = data["diagnostics"][b.code]
        require(set(map(float, diag["fixed"])) == set(FIXED_SCALES), "固定风险对照")
        require(len(diag["extended"]) == 4 and
                sum(len(v["models"]) for v in diag["native"].values()) == 10, "扩展及原生段")
        for k, x in diag["fixed"]["1.0"]["delta_legs"].items():
            require(Delta(**x) == Delta(0., 0.), f"等权复现 {k}")
        count = 0
        for exp in EXPERIMENTS:
            key = exp.code + "/" + exp.side
            row = data["cases"][key][b.code]
            m = paired(exp, b)
            require(row["model"] == asdict(m) and row["reference"] == b.code, key)
            for field in ("legs", "delta_legs", "max_abs_diff", "winners"):
                require(set(row.get(field, {})) == leg_keys, f"{key} 六个单腿 {field}")
            for field in ("paths", "stress"):
                require(set(row.get(field, {})) == set(SHORT), f"{key} 两池压力 {field}")
            require(set(row["crisis"]) == set(ref.US_CRISIS_WINDOWS), "危机窗口")
            for name, window in row["crisis"].items():
                require({"LEGACY_27Y", POOLS["PIT"]} <= window.keys(), name)
            for mode in YIELDS:
                for k in SHORT + LONG:
                    r = row["joint"][mode][k]
                    require(r["start"][:7] == TERMS[k[-2:]][:7] and r["end"] == sample["last"], k)
                    check_delta(bench["joint"][mode][k], r, row["delta_joint"][mode][k])
            costs = ((d.US_STRESS if m.us else ()) + (d.CR_STRESS if m.crypto else ())
                     + (METAL_STRESS if m.sweep else ()))
            require(set(row["friction"]) == set(costs), "高摩擦")
            for group in ("legs", "friction"):
                for k, v in row[group].items():
                    check_delta(bench[group][k], v, row["delta_" + group][k])
            err = row["max_abs_diff"]
            unchanged = dict(us=max(err[k] for k in ref.US_POOLS),
                             crypto=max(err[k] for k in ("CORE6", "OOS6")))
            require((m.us or unchanged["us"] == 0.) and (m.crypto or unchanged["crypto"] == 0.),
                    "未受影响市场")
            for k, stats in row["winners"].items():
                require(len(stats["windows"]) == stats["k"] == max(
                    1, math.ceil(.05 * bench["legs"][k]["trades"])), "赢家窗口数量")
                require(all(len(win) == 5 for win in stats["windows"]), "赢家窗口字段")
                base = math.fsum(win[3] for win in stats["windows"])
                candidate = math.fsum(win[4] for win in stats["windows"])
                require(base > 0 and stats["base"] == base and stats["candidate"] == candidate,
                        f"{k} 赢家贡献合计")
                loss = 1 - candidate / base
                require(stats["loss"] == loss and stats["passed"] == (loss <= .05), "赢家损伤")
            ns = row["neighbors"]
            count += len(ns) + 1
            neighbors = {Model(**x["model"]): unpack(x["delta"]) for x in ns}
            require(len(neighbors) == len(ns) and set(neighbors) == set(grid(m)) - {m}, "邻点")
            for point in ns:
                for k in SHORT:
                    check_delta(bench["joint"]["pure"][k], point["joint"][k], point["delta"][k])
            for k in SHORT:
                s = row["stress"][k]
                require(s["runs"] == 5000 and 0 <= s["p_win"] <= 1, "路径数或胜率")
                a, b_path = bench["paths"][k], row["paths"][k]
                for side, source in (("base", a), ("candidate", b_path)):
                    require(all(s[side].get(x) == source[x]
                                for x in ("p99_mdd", "p_trip", "median_cagr")), "压力摘要")
                for field, x in (("p50", "p50_mdd"), ("p95", "p95_mdd"), ("p99", "p99_mdd"),
                                 ("trip", "p_trip"), ("median", "median_cagr")):
                    require(s.get("delta_" + field) == b_path[x] - a[x], x)
            for mode in ("attack", "defense"):
                verdict = redlines(m, baseline=b, joints=unpack(row["delta_joint"]["pure"]),
                                   yield2=unpack(row["delta_joint"]["idle2"]), neighbors=neighbors,
                                   legs=unpack(row["delta_legs"]), unchanged=unchanged,
                                   friction=unpack(row["delta_friction"]), stress=row["stress"],
                                   winners=[v["loss"] for v in row["winners"].values()],
                                   defensive=mode == "defense")
                require(row["gates"][mode] == verdict, key + mode)
            require(row["go"] == any(v["go"] for v in row["gates"].values()), key)
            if row["go"]:
                eligible.append(asdict(m))
        require(count == 137, "网格点数")
    require(data["interactions"]["eligible"] == eligible, "优胜集合")
    print("verified: 17 directions, 34 pairs, 274 grid points, 68 x 5000 paths")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true", help="只复核已有矩阵")
    if not parser.parse_args().verify:
        run_matrix()
    verify_matrix(json.loads(RESULT.read_text(encoding="utf-8")))
