"""互补研究第一阶段。纯信号、原生订单和洁净室清算均复用已审版本。"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from itertools import product

if __package__:
    from . import run_pure_chan_phase2_cert as prev
else:
    import run_pure_chan_phase2_cert as prev

d, g, cr, ref = prev.d, prev.g, prev.cr, prev.ref
Q4, CRASH, LEGACY, PIT = ref.US_POOLS
CORE, OOS = prev.CORE, prev.OOS
WINDOWS, JOINT_WINDOWS = prev.WINDOWS, prev.JOINT_WINDOWS
load_us, load_crypto = prev.load_us, prev.load_crypto
us_cfg, crypto_cfg = d.us_cfg, d.crypto_cfg
structures, require = prev.structures, prev.require
NATIVE, BEAR, CHOP = "NATIVE", "CHAN_BEAR_COMP", "CHAN_CHOP_COMP"
A, B = "CHAN_US_BEAR_IDLE", "CHAN_CR_CHOP_ADX"
C1, C2, C3 = "C1_US_OH_FILTER", "C2_US_OH_TILT", "C3_US_OH_PLUS_ZGSL"
COMBO = "ABC_COMBO"
LEVERAGE_BASIS = "开仓时按已结算权益的三倍减去全部存量入场名义额"


@dataclass(frozen=True)
class Bear:
    min_bi_delta: int = 4
    scope: str = "BEAR_AND_WARN"
    r_comp: float = .0075
    tp_r: float = 2.


@dataclass(frozen=True)
class Chop:
    min_bi_delta: int = 4
    r_chop: float = .0100
    tp_r: float = 1.5


@dataclass(frozen=True)
class Overhead:
    code: str
    min_bi_delta: int = 4
    pad: float = 0.
    w_oh: float = .5
    mode: str = "FILTER"
    beta: float = .5
    fixed_qty: bool = False
    fixed_scale: float | None = None


@dataclass(frozen=True)
class Model:
    a: Bear | None = None
    b: Chop | None = None
    c: Overhead | None = None
    a1: bool = True

    @property
    def routes(self):
        return tuple(k for k in "abc" if getattr(self, k))

    @property
    def code(self):
        if len(self.routes) > 1:
            return COMBO
        if self.c:
            return self.c.code
        if self.a or self.b:
            return A if self.a else B
        return "BASE_A1" if self.a1 else "BASE"


BASE_A1, BASE = Model(), Model(a1=False)
BASELINES = (BASE_A1, BASE)
CENTERS = {A: Model(a=Bear()), B: Model(b=Chop()),
           **{k: Model(c=Overhead(k)) for k in (C1, C2, C3)}}


def grid(code):
    """每次只生成一条路线的唯一参数点，含正式中心。"""
    gaps = (3, 4)
    if code == A:
        for args in product(gaps, ("BEAR_ONLY", "BEAR_AND_WARN"), (.005, .0075)):
            yield Bear(*args)
    elif code == B:
        for args in product(gaps, (.0075, .01), (1.25, 1.5, 2.)):
            yield Chop(*args)
    elif code == C1:
        for gap, pad in product(gaps, (-.5, 0.)):
            yield Overhead(code, gap, pad=pad)
    elif code == C2:
        for gap, w in product(gaps, (.4, .5, .65)):
            yield Overhead(code, gap, w_oh=w)
    elif code == C3:
        for gap, mode, beta in product(gaps, ("FILTER", "TILT50"), (.25, .5, .75)):
            yield Overhead(code, gap, mode=mode, beta=beta)
    else:
        raise ValueError("未注册路线")


def neighbors(m):
    for route in m.routes:
        center = getattr(m, route)
        code = {"a": A, "b": B}.get(route) or center.code
        require(center == getattr(CENTERS[code], route), "邻域必须以正式中心为锚")
        for point in grid(code):
            if point != center:
                yield replace(m, **{route: point})


def controls(m):
    if m.c and m.c.code == C2:
        for w in (.75, .85, .95, 1.):
            yield replace(m, c=replace(m.c, fixed_scale=w))
    if m.c and m.c.code == C3:
        yield replace(m, c=replace(m.c, fixed_qty=True))


@dataclass(frozen=True)
class Order(prev.Order):
    signal_bar_zs: prev.chan.Zhongshu | None = None
    confirm_fractal: prev.chan.Fractal | None = None
    blind: int | str | None = None
    branch: str = ""


def native_signal(signal, snap, c=None):
    if not signal:
        return None
    if getattr(signal, "source", NATIVE) != NATIVE:
        return signal
    o = Order(**vars(signal), confirmed_at=snap.bar.timestamp)
    if c is None or o.eng != "A":
        return o
    if c.fixed_scale is not None:
        return replace(o, mult=c.fixed_scale)
    if prev.overhead(o, snap, c.pad if c.code == C1 else 0.):
        w = c.w_oh if c.code == C2 else .5 if c.code == C3 and c.mode == "TILT50" else 0.
        return replace(o, mult=w, branch="overhead")
    if c.code == C3:
        stop = prev.support(o, snap, prev.ZG, c.beta)
        if stop != o.sl:
            return replace(o, sl=stop, original_sl=o.sl, fixed_qty=c.fixed_qty, branch="support")
    return o


def in_scope(a, regime):
    return regime == -1 or (a.scope == "BEAR_AND_WARN" and regime == 1)


def low_adx(cd, i):
    adx = cd.day_adx14[i]
    return math.isfinite(adx) and adx < 25. and not cd.b4h[i].is_wknd


def comp_signal(asset, i, snap, params, regime=None, btc_vol=0.):
    us = isinstance(params, Bear)
    event = snap.two_buy or snap.one_buy
    if not event:
        return None
    side, close, atr = event.direction, snap.bar.close, asset.atr14[i]
    if not (math.isfinite(atr) and atr > 0 and close > 0):
        return None
    f = event.f2 if snap.two_buy else event.f1
    if us:
        if (not in_scope(params, regime) or i < 200 or side != 1 or atr / close < .025
                or asset.symbol == "QQQUSDT" or asset.cat == "etf_inv"):
            return None
        sl = min(close - 1.5 * atr, f.price - .5 * atr)
        sym, t, tag, scale = asset.symbol, snap.bar.timestamp, regime, 1.
    else:
        if not low_adx(asset, i):
            return None
        sl = close - side * 2. * atr
        sym, t, tag = asset.sym, asset.b4h[i].open_ms, "ADX_LT_25"
        scale = .7 if btc_vol > .06 else 1.
    return Order(sym, t, side, atr, sl, (0,), 0., "A" if us else CHOP, scale,
                 source=BEAR if us else CHOP, confirmed_at=snap.bar.timestamp,
                 signal_bar_zs=snap.zhongshu, confirm_fractal=f, blind=tag,
                 branch="2BUY" if snap.two_buy else "1BUY")


def target_price(o, entry, tp_r):
    sd = o.d * (entry - o.sl)
    z = o.signal_bar_zs
    if z:
        mid = .5 * (z.zd + z.zg)
        if (mid > entry + .5 * sd if o.source == BEAR else o.d * (mid - entry) >= .5 * sd):
            return mid
    return entry + o.d * tp_r * sd


def enter(active, log, o, ent, amount, risk, equity, t, i, fee, clipped, throttle, reduced,
          params=None):
    p = prev.enter(active, log, o, ent, amount, risk, equity, t, i, fee, clipped, throttle, reduced)
    p.source = o.source
    p.flow_value = 0.
    p.entry_fee = fee
    p.last_close = ent
    p.origin.update(branch=o.branch, blind=o.blind)
    if params:
        x, = p.tranches
        x.tp = target_price(o, ent, params.tp_r)
        x.trail_mult = 0.
        p.hold_bars = 0
        p.origin.update(signal_bar_zs=o.signal_bar_zs, confirm_fractal=o.confirm_fractal,
                        init_sl=o.sl, fill_sd=o.d * (ent - o.sl), tp_price=x.tp,
                        max_hold_bars=20 if o.source == BEAR else 48)
        log.interventions.add((o.sym, t))
    log.orders[-1].update(p.origin)
    return p


def comp_exit(p, bar):
    """只在有有效行情时调用，入场柱也判定。"""
    p.hold_bars += 1
    x, = p.tranches
    hit = prev.exit_price(p.d, x, bar)
    if hit:
        return hit
    if p.hold_bars == p.origin["max_hold_bars"]:
        return "TIME_STOP", bar.close


class Journal(prev.Journal):
    def __init__(self, trace, cfg, rates=None):
        super().__init__(trace)
        self.cfg, self.rates = cfg, rates or {}
        self.flows, self.conflicts, self.open_audit = [], [], []
        self.last_native, self.last_comp, self.pending = {}, {}, []

    def conflict(self, t, order, reason, planned=None, actual=0.):
        self.conflicts.append((t, order, reason, planned, actual))

    def record(self, p, t, value):
        self.flows.append((t, p.sym, p.start, p.source, p.origin["blind"], value - p.flow_value))
        p.flow_value = value

    def mark_position(self, p, price, t):
        super().mark_position(p, price, t)
        p.last_close = price
        cost = p.entry_fee
        if p.eng != "A":
            cost += d.funding(self.rates.get(p.sym), p.start, t, p.d, p.notional,
                              self.cfg.synthetic_8h_fund_rate)
        self.record(p, t, p.marked - cost)
        return cost

    def finish(self, p, t):
        super().finish(p, t)
        self.record(p, t, p.net)
        if p.source != NATIVE:
            self.lives[-1].update(hold_bars=p.hold_bars, exit_reason=self.exits[-1]["tag"])

    def snapshot(self, t, active, cash, peak, latched, core=0., allowed=None):
        if self.states is None:
            return
        self.state(t, active, cash, peak, latched, core, allowed)
        remaining = tuple((s, p.origin["max_hold_bars"] - p.hold_bars, p.origin["tp_price"])
                          for s, p in active.items() if p.source != NATIVE)
        self.states[-1] += (tuple(self.pending), self.last_native.copy(),
                            self.last_comp.copy(), remaining)


def finish(m, cfg, dates, eqs, latched, log, active, frames, **extra):
    require(len(dates) == len(eqs) > 0, "回放日历为空或错位")
    changed = (m.a or m.c) if "_idle_frac" in extra else m.b
    if changed:
        for o in log.orders:
            cap = (.0175 if o["eng"] == "A" else .0143) * o["throttle"]
            require(max(o["actual_risk_pct"], o["risk"] / o["equity"]) <= cap, "单笔风险越界")
    resized = sum(actual > 0 for *_, actual in log.conflicts)
    return prev.prior.result(m, cfg, dates, eqs, latched, log, active, frames,
                             comp_blocked_native_count=len(log.conflicts) - resized,
                             comp_resized_native_count=resized, **extra)


def core_delta(equity, native_mv, comp_mv, current, share):
    if share <= 0:
        return -current
    raw = max(0., equity - native_mv) * share
    target = raw if raw < current else min(raw, max(0., equity - native_mv - comp_mv))
    diff = target - current
    if raw >= current:
        diff = max(0., diff)
    return diff if abs(diff) >= .05 * equity else 0.


def affordable(cash, fee):
    amount = max(0., cash) / (1. + fee)
    while amount > 0 and amount + amount * fee > cash:
        amount = math.nextafter(amount, 0.)
    return amount


def enqueue(log, o):
    if o is not None:
        log.signals.append(o)
        log.pending.append(o)


def queue_us(log, active, symbols, allowed, frames, bear_frames, m, di, ds, regime, prior, sp):
    eligible = []
    for u in symbols:
        sym = u.symbol
        i = u.by_date.get(ds)
        if i is None or (allowed is not None and sym not in allowed):
            continue
        p = active.get(sym)
        if p and p.source == NATIVE:
            continue
        if regime >= 1 and di - log.last_native.get(sym, -3) >= 3:
            native = d.us_signal(u, i, ds, regime, sp, d.BASE, None)
            if native:
                o = native_signal(native, frames[sym][i].snap, m.c)
                if p and o.mult:
                    log.conflict(ds, o, "symbol")
                elif not p:
                    log.queue(o, log.pending, log.last_native, di)
        if m.a and not p and in_scope(m.a, prior):
            eligible.append((u, i))
    queued = {o.sym for o in log.pending}
    for u, i in sorted(eligible, key=lambda pair: pair[0].symbol):
        if u.symbol not in queued:
            enqueue(log, comp_signal(u, i, bear_frames[u.symbol][i].snap, m.a, prior))


def us_run(data, pool=Q4, m=BASE, *, start=None, end=prev.US_END, cfg=None, trace=False):
    cfg = cfg or us_cfg(pool == PIT)
    start = start or ref.US_START[pool]
    symbols = [u for u in ref.make_us_pools(data)[pool] if u.symbol not in cfg.exclude_symbols]
    by = {u.symbol: u for u in symbols}
    qqq = data["QQQUSDT"]
    regimes, shares = cr.build_clean_us_macro(qqq, data["VIX"])
    spy = cr.build_clean_spy_r63(data["SPYUSDT"])
    calendar = list(qqq.by_date)
    dates = [ds for ds in calendar if start <= ds <= end]
    active, eqs, idle, log = {}, [], [], Journal(trace, cfg)
    cash = peak = 10000.
    core, latched = 0., False
    allowed = year = None
    params = m.c or m.a or Bear()
    frames = {s: structures(u, params) for s, u in by.items()}
    bear_frames = frames
    if m.a and m.a.min_bi_delta != params.min_bi_delta:
        bear_frames = {s: structures(u, m.a) for s, u in by.items()}
    reproduce = not (m.a or m.c)
    sectors = cr.CUSTOM_8_SECTOR_MAP
    fee, slip = cfg.fee_side, cfg.slip_side

    def valuation(total, key):
        native = comp = 0.
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            fallback = p.entry if p.source == NATIVE else p.last_close
            price = u.bars[i][key] if i is not None else fallback
            total += p.qty * price
            if p.source == NATIVE:
                native += p.qty * price
            else:
                comp += p.qty * price
            if key == "close":
                log.mark_position(p, price, ds)
        return total, native, comp

    def sell_core(q, *, financing=False):
        nonlocal core, cash
        # 两种卖出路径分别保持洁净室的乘法顺序。
        sold = q * (op * (1. - slip)) if financing else q * op * (1. - slip)
        log.core_orders.append((ds, -q, sold, sold * fee))
        cash += sold - sold * fee
        core -= q
        if core < 1e-8:
            core = 0.

    def available_cash():
        return cash / (1. + fee) if reproduce else affordable(cash, fee)

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        op = qb["open"]
        prior = regimes[calendar[qi-1]] if qi else 2
        frac = shares[calendar[qi-1]] if qi and (di or m.a) else 1.
        if cfg.pit_mode == "PIT_TOP30_DV_ANNUAL" and year != qb["year"]:
            year = qb["year"]
            allowed = d.pit_top30(symbols, ds)
        if (frac <= 0 or latched) and core > 0:
            sell_core(core)
        equity, sat, comp_mv = valuation(cash + core * op, "open")
        risk_mult = core_cap = 1.
        if cfg.dd_throttle and not latched:
            dd = (peak - equity) / peak
            if dd >= cfg.d2:
                risk_mult, core_cap = cfg.r2, cfg.c2
            elif dd >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1

        # 原生先成交，可卖出核心仓。互补仓不计入原生行业、槽位。
        native_syms = [s for s, p in active.items() if p.source == NATIVE]
        for o in sorted((v for v in log.pending if v.source == NATIVE), key=prev.priority):
            sym = o.sym
            if (latched or sym in active or len(native_syms) >= min(4, cfg.max_slots_a)
                    or (allowed is not None and sym not in allowed)):
                continue
            sec = sectors.get(sym, "其他")
            cnt = sum(sectors.get(s, "其他") == sec for s in native_syms)
            u = by[sym]
            i = u.by_date.get(ds)
            if i is None or cnt >= cfg.max_per_sector:
                continue
            ent = u.bars[i]["open"] * (1. + slip)
            scale = cfg.sector_scales[min(cnt, 2)]
            tilt = 1.75 / 1.50 if o.score >= .30 else (1.20 / 1.50 if o.score < .10 else 1.)
            native = equity * cfg.risk_pct * risk_mult * scale * tilt
            risk, clipped = prev.budget(o, equity, cfg.risk_pct * risk_mult * scale * tilt,
                                        risk_mult, native, reproduce=reproduce)
            room = min(equity * .50, equity - sat)
            target = prev.size(o, ent, risk, room, 50., equity=None if reproduce and not clipped else equity,
                               throttle=risk_mult)
            if target < 50:
                log.rejected.append((ds, o, prev.reject(o, ent)))
                continue
            capacity = (cash + core * (op * (1 - slip)) * (1 - fee)) / (1 + fee)
            reduced = o.mult < 1 and target < min(capacity, prev.size(o, ent, native, room, 50.))
            need = target + target * fee
            if cash < need and core > 0:
                sell_core(min(core, (need - cash) / (op * (1 - slip) * (1 - fee))), financing=True)
            amount = min(target, available_cash())
            if comp_mv and target > capacity:
                planned = min(target, capacity + comp_mv / (1 + fee))
                if planned >= 50 and planned > amount:
                    log.conflict(ds, o, "cash", planned, amount if amount >= 50 else 0.)
            if amount < 50:
                log.rejected.append((ds, o, "below_min_notional"))
                continue
            cash -= amount + amount * fee
            enter(active, log, o, ent, amount, risk, equity, ds, i, amount * fee,
                  clipped, risk_mult, reduced)
            sat += amount
            native_syms.append(sym)

        # 核心调仓先于互补买入；卖侧只看未扣减互补仓的原始目标。
        eq2, sats, comp_mv = valuation(cash + core * op, "open")
        share = 0. if latched else min(frac, core_cap)
        diff = core_delta(eq2, sats, comp_mv, core * op, share)
        if diff > 0:
            buy = min(diff, available_cash())
            if buy >= 50:
                qty = buy / (op * (1. + slip))
                log.core_orders.append((ds, qty, buy, buy * fee))
                core += qty
                cash -= buy + buy * fee
        elif diff < 0:
            sell_core(core if share <= 0 else min(core, -diff / op))

        for o in log.pending:
            if o.source != BEAR or latched or not in_scope(m.a, prior) or not in_scope(m.a, o.blind):
                continue
            if (o.sym in active or len(active) - len(native_syms) >= 2
                    or (allowed is not None and o.sym not in allowed)):
                continue
            u = by[o.sym]
            i = u.by_date.get(ds)
            if i is None:
                continue
            eq, native_mv, comp_mv = valuation(cash + core * op, "open")
            ent = u.bars[i]["open"] * (1. + slip)
            risk = eq * m.a.r_comp * risk_mult
            room = min(available_cash(), max(0., eq - native_mv - core * op - comp_mv))
            amount = prev.size(o, ent, risk, room, 50., equity=eq, throttle=risk_mult)
            if not amount:
                log.rejected.append((ds, o, prev.reject(o, ent)))
                continue
            cash -= amount + amount * fee
            enter(active, log, o, ent, amount, risk, eq, ds, i, amount * fee,
                  False, risk_mult, False, m.a)
        log.pending.clear()
        if m.a:
            require(cash >= 0., "现货现金透支")
            if trace:
                _, native_mv, comp_mv = valuation(0., "open")
                log.open_audit.append((ds, cash, native_mv, comp_mv, core * op))

        # 当日低价、到期收盘价只能在全部开盘撮合后使用。
        for sym, p in list(active.items()):
            u = by[sym]
            i = u.by_date.get(ds)
            if i is None:
                continue
            b = u.bars[i]
            x, = p.tranches
            if p.source == BEAR:
                hit = comp_exit(p, bear_frames[sym][i].snap.bar)
            else:
                if i <= p.entry_i or b["low"] > x.cur_sl:
                    continue
                hit = ("SL_GAP" if b["open"] <= x.cur_sl else "SL_HIT", min(b["open"], x.cur_sl))
            if hit:
                tag, price = hit
                cash += d.settle(p, x, price, ds, tag, cfg, log)
                log.exits[-1].update(p.origin, exit_reason=tag)
                del active[sym]

        _, sats, comp_mv = valuation(0., "close")
        eq = cash + core * qb["close"] + sats + comp_mv
        peak = max(peak, eq)
        latched |= cfg.breaker_dd > 0 and (peak - eq) / peak >= cfg.breaker_dd
        log.slot_bars += len(active)
        log.qqq_weight_sum += core * qb["close"] / eq if eq > 0 else 0.
        if di and shares[ds] != shares[dates[di - 1]]:
            log.macro_switches += 1
        eqs.append(eq)
        idle.append(max(0., cash) / max(eq, 1e-9))
        if not latched:
            for sym, p in active.items():
                u = by[sym]
                i = u.by_date.get(ds)
                if i is not None and p.source == NATIVE:
                    prev.trail(p, m, frames[sym][i], u.atr14[i], i, log)
            queue_us(log, active, symbols, allowed, frames, bear_frames, m, di, ds,
                     regimes[ds], prior, spy.get(ds, math.nan))
        log.snapshot(ds, active, cash, peak, latched, core, allowed)
    return finish(m, cfg, dates, eqs, latched, log, active, frames, _idle_frac=idle,
                  _regimes=regimes, _bear_frames=bear_frames)


def queue_crypto(log, active, coins, frames, m, cfg, btc, t):
    candidates = []
    for sym, cd in coins.items():
        i = cd.idx4h.get(t)
        p = active.get(sym)
        if i is None or (p and p.source == NATIVE):
            continue
        if i - log.last_native.get(sym, -4) >= 4:
            native = d.crypto_signal(cd, i, None, d.BASE, cfg, btc)
            if native:
                o = native_signal(native, frames[sym][i].snap)
                if p:
                    log.conflict(t, o, "symbol")
                else:
                    log.queue(o, log.pending, log.last_native, i)
                continue
        if m.b and not p and i - log.last_comp.get(sym, -4) >= 4 and low_adx(cd, i):
            candidates.append((sym, i))
    for sym, i in sorted(candidates):
        cd = coins[sym]
        vol = btc.get(cd.b4h[i].utc_key, math.nan)
        enqueue(log, comp_signal(cd, i, frames[sym][i].snap, m.b, btc_vol=vol))


def match_crypto(log, active, coins, t, cash, risk_mult, m, cfg):
    for o in sorted(log.pending, key=prev.priority):
        cd = coins[o.sym]
        i = cd.idx4h.get(t)
        comp = o.source == CHOP
        if i is None or t != o.time + d.H4 or o.sym in active:
            continue
        if comp and not low_adx(cd, i):
            log.rejected.append((t, o, "adx_or_weekend"))
            continue
        peers = list(active.values())
        chops = [p for p in peers if p.source == CHOP]
        if comp and len(chops) >= 2:
            continue
        count = sum(p.d == o.d for p in peers)
        if not comp and o.eng == "DC" and sum(p.eng == "DC" for p in peers) >= cfg.dc_max_slots:
            continue
        # 与洁净室相同，现金权益扣已平仓费用，存量按开仓名义额。
        avail = cash * 3. - sum(p.notional for p in peers)
        ent = cd.b4h[i].open
        if comp:
            eff = m.b.r_chop * o.scale * (.85 if o.d < 0 else 1.) * risk_mult
        else:
            eff = (cfg.risk_pct * risk_mult * cfg.same_dir_scales[min(count, 2)]
                   * (cfg.dc_risk_mult if o.eng == "DC" else 1.)
                   * (cfg.short_risk_mult if o.d < 0 else 1.) * o.scale)
        risk, clipped = prev.budget(o, cash, eff, risk_mult, cash * eff, reproduce=not m.b)

        def sized(room):
            if room <= 50:
                return 0.
            return prev.size(o, ent, risk, min(cash * .714, room), 20.,
                             equity=cash if m.b or clipped else None, throttle=risk_mult)

        full = len(peers) >= 3 or (not comp and count >= cfg.max_same_dir)
        amount = 0. if full else sized(avail)
        if not comp and chops and count - sum(p.d == o.d for p in chops) < cfg.max_same_dir:
            planned = sized(avail + sum(p.notional for p in chops))
            if planned > amount:
                log.conflict(t, o, "slots" if full else "leverage", planned, amount)
        if not amount:
            reason = "slots" if full else "leverage" if avail <= 50 else prev.reject(o, ent)
            log.rejected.append((t, o, reason))
            continue
        enter(active, log, o, ent, amount, risk, cash, t, i, amount * cfg.fee_side,
              clipped, risk_mult, False, m.b if comp else None)
        if comp:
            log.last_comp[o.sym] = i
        used = sum(p.notional for p in active.values())
        require(amount <= .714 * cash and used <= 3. * cash, "加密名义额越界")
        if log.states is not None:
            log.open_audit.append((t, cash, amount, used, len(active), len(chops) + int(comp)))
    log.pending.clear()


def crypto_run(bundle, m=BASE, *, oos=False, cfg=None, start=None, end=None, trace=False):
    cfg = cfg or crypto_cfg(oos)
    key = "oos" if oos else "main"
    coins = {s: cd for s, cd in bundle["coins_" + key][40].items() if s not in cfg.exclude_symbols}
    btc = bundle["btc_atrp_" + key]
    rates = {} if oos else bundle["funding_main"]
    start = d.ms(start or ("2018-01-01" if oos else "2021-01-01"))
    end = d.ms(end or ("2021-01-01" if oos else "2027-01-01"))
    frames = {sym: structures(cd, m.b or Chop()) for sym, cd in coins.items()}
    times = sorted({b.open_ms for cd in coins.values() for b in cd.b4h if start <= b.open_ms < end})
    cash = peak = 10000.
    active, daily, free, curve = {}, {}, {}, []
    log = Journal(trace, cfg, rates)
    latched = False
    for t in times:
        mtm = cash
        for sym, p in active.items():
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is not None:
                mtm += p.d * p.qty * (cd.b4h[i].open - p.entry)
            elif p.source == CHOP:
                mtm += p.d * p.qty * (p.last_close - p.entry)
            if p.source == CHOP:
                mtm -= p.entry_fee + d.funding(rates.get(sym), p.start, t, p.d, p.notional,
                                               cfg.synthetic_8h_fund_rate)
        risk_mult = 1.
        if cfg.dd_throttle and not latched:
            dd = (peak - mtm) / peak
            risk_mult = cfg.m2 if dd >= cfg.d2 else (cfg.m1 if dd >= cfg.d1 else 1.)
        if not latched:
            match_crypto(log, active, coins, t, cash, risk_mult, m, cfg)

        for sym, p in list(active.items()):
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is None:
                continue
            b = cd.b4h[i]
            x, = p.tranches
            hit = comp_exit(p, b) if p.source == CHOP else prev.exit_price(p.d, x, b)
            if hit:
                tag, price = hit
                # 跳空成交有确切开盘时刻，不能多扣开盘后才落账的资金费。
                # 其余盘中触价沿用洁净室的收盘时间标签。
                at_open = tag == "SL_GAP" or (tag == "TP" and p.d * (b.open - x.tp) >= 0)
                exit_ms = b.open_ms if p.source == CHOP and at_open else b.close_ms
                cash += d.settle(p, x, price, exit_ms, tag, cfg, log, rates.get(sym))
                log.exits[-1].update(p.origin, exit_reason=tag)
                del active[sym]

        eq, notional = cash, 0.
        for sym, p in active.items():
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is not None:
                b = cd.b4h[i]
                price, stamp = b.close, b.close_ms
            else:
                price = p.last_close if p.source == CHOP else p.entry
                stamp = t + d.H4 - 1
            if i is not None or p.source == CHOP:
                eq += p.d * p.qty * (price - p.entry)
                notional += p.qty * price
            cost = log.mark_position(p, price, stamp)
            if p.source == CHOP:
                eq -= cost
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
            if i is not None and p.source == NATIVE:
                prev.trail(p, m, frames[sym][i], cd.atr14[i], i, log)
        if not latched:
            queue_crypto(log, active, coins, frames, m, cfg, btc, t)
        log.snapshot(t, active, cash, peak, latched)
    return finish(m, cfg, list(daily), list(daily.values()), latched, log, active, frames,
                  _free_frac=list(free.values()), _4h_eq=curve, _times=times,
                  leverage_basis=LEVERAGE_BASIS)


def account(data, bundle, m, key, *, raw=False):
    require(key in JOINT_WINDOWS, "未知联合窗")
    label, term = key.split("_")
    pool, start = g.POOLS[label], g.TERMS[term]
    u = us_run(data, pool, m, start=start, end=prev.CR_END, cfg=us_cfg(pool == PIT, raw))
    c = crypto_run(bundle, m, cfg=crypto_cfg(raw=raw))
    if term == "89":
        c = d.splice(crypto_run(bundle, m, oos=True, cfg=crypto_cfg(True, raw)), c)
    j = g.joint(u, c, start)
    require((j["start"], j["end"]) == JOINT_WINDOWS[key], "联合日历错位")
    return dict(us=u, crypto=c, joint=j)


def c_samples(official, trial):
    """过滤按主基准真实成交；降权、支撑按配对后实际变更的生命周期。"""
    base = prev.ledger(official)
    filtered = {prev.signal_key(o, None)[:-1] for o in trial["_journal"].filtered}
    skipped = {k for k, o in base["fills"].items() if o["source"] == NATIVE and k[:-1] in filtered}
    overhead, support = skipped.copy(), set()
    for k, o in prev.ledger(trial)["fills"].items():
        a = base["fills"].get(k)
        if not a or o["source"] != NATIVE:
            continue
        if o["branch"] == "overhead" and o["qty"] != a["qty"]:
            overhead.add(k)
        if o["branch"] == "support" and o["sl"] != a["sl"]:
            support.add(k)
    # 未平仓也有已发生的盯市损益，不能假设其反事实贡献为零。
    skipped_entries = {(k[0], k[-1]) for k in skipped}
    filtered_pnl = math.fsum(delta for _, sym, start, source, _, delta in official["_journal"].flows
                             if source == NATIVE and (sym, start) in skipped_entries)
    return dict(count=len(overhead | support), overhead_branch_count=len(overhead),
                support_sl_branch_count=len(support),
                filtered_counterfactual_pnl_delta=-filtered_pnl)


def attribution(base, fixed, trial):
    """沿用三账本配对；被过滤的信号没有拒单，反事实项只披露、不重复累加。"""
    books = []
    for r in (base, fixed, trial):
        book = prev.ledger(r)
        for field in ("fills", "closed"):
            book[field] = {k: v for k, v in book[field].items() if v["source"] == NATIVE}
        book["rejected"] = {prev.signal_key(o, t): reason for t, o, reason in r["_journal"].rejected
                            if o.source == NATIVE}
        books.append(book)
    out = prev.attribution(*books)
    out.update(c_samples(base, trial))
    total = math.fsum(out[k] for k in ("gap_reject_pnl_delta", "early_stop_pnl_delta",
                                       "sizing_pnl_delta", "path_residual_delta"))
    require(abs(total - out["total_delta"]) < 1e-6, "固定数量四项归因不闭合")
    return out
