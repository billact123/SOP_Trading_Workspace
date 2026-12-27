"""纯缠论只读认证。默认生成独立证据，--verify 从本地原始行情重新回放核验。"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from itertools import product
from pathlib import Path
from statistics import median

import numpy as np

if __package__:
    from . import run_fib_chan_phase1_cert as prior
    from .pure_chan_signals import PureChanTracker, PureChanSnapshot
else:
    import run_fib_chan_phase1_cert as prior
    from pure_chan_signals import PureChanTracker, PureChanSnapshot

chan, g = prior.chan, prior.g
d, ref, cr = g.d, g.ref, g.cr
us_cfg, crypto_cfg = d.us_cfg, d.crypto_cfg
Q4, CRASH, LEGACY, PIT = ref.US_POOLS
CORE, OOS = "CORE6", "OOS6"
US_END, CR_END = "2026-12-07", "2026-12-03"

load_us, load_crypto = prior.load_us, prior.load_crypto
WINDOWS, JOINT_WINDOWS = prior.WINDOWS, prior.JOINT_WINDOWS
SAMPLING, CALENDAR = prior.SAMPLING, prior.CALENDAR
require, canonical, digest = prior.require, prior.canonical, prior.digest
curve, describe, check_exact = prior.curve, prior.describe, prior.check_exact
winner_check, winner_loss = prior.winner_check, prior.winner_loss
increments, costs, case_id = prior.increments, prior.costs, prior.case_id
priority, risk_limit, budget, size = prior.priority, prior.risk_limit, prior.budget, prior.size
exit_price = prior.exit_price
SCHEMA = "pure_chan_phase2_v1"
RESULT = Path(__file__).with_name("results_pure_chan_phase2_cert.json")
ZG, ZD = STOPS = ("CHAN_ZS_SL_ZG", "CHAN_ZS_SL_ZD")
FILTER, TILT = "CHAN_OH_FILTER", "CHAN_OH_TILT"
BREAK, SELL = MACRO = ("CHAN_MACRO_BREAK", "CHAN_MACRO_3SELL")
POS, FRACTAL = V6 = ("CHAN_V6_ZS_POS", "CHAN_V6_FRACTAL")
ONE, TWO, THREE, COMBO = SOLO = ("CHAN_1BUY", "CHAN_2BUY", "CHAN_3BUY", "CHAN_123_COMBO")
SCALE, FIXED = "FIXED_SCALE", "FIXED_QTY"
LEGACY_STOP = "LEGACY_STOP_DIAGNOSTIC"
GAPS = (3, 4, 5)
PARAMS = {
    ZG: (.25, .50, .75), ZD: (.25, .50, .75),
    FILTER: (-.5, 0., .5), TILT: (.40, .60, .75),
    BREAK: (0., .5, 1.), SELL: (.50, 0.),
    POS: ((1., .60), (.85, .50), (1., 0.)), FRACTAL: (0., .50, .70),
}


@dataclass(frozen=True)
class Model:
    code: str = "BASE"
    side: str = "both"
    params: tuple = ()
    a1: bool = False
    min_bi_delta: int = 4
    control: str = ""
    scale: float = 1.

    @property
    def us(self):
        return self.side in ("us_only", "both")

    @property
    def crypto(self):
        return self.side in ("cr_only", "both")


BASE = Model()
BASE_A1 = Model("BASE_A1", a1=True)
BASELINES = (BASE, BASE_A1)

def grid(m):
    for gap, value in product((1, 2, 3) if m.code == FRACTAL else GAPS, PARAMS[m.code]):
        if m.code == FRACTAL:
            yield replace(m, params=(gap, value))
        else:
            yield replace(m, min_bi_delta=gap, params=value if m.code == POS else (value,))


CENTERS = {code: Model(code, "cr_only" if code in V6 else "us_only",
                       (2, .5) if code == FRACTAL else values[1] if code == POS else (values[1],))
           for code, values in PARAMS.items()}
EXPERIMENTS = tuple(replace(m, side=side) for m in CENTERS.values()
                    for side in ((m.side,) if m.code in MACRO + V6 else prior.SIDES))


def paired(m, baseline):
    if baseline not in BASELINES:
        raise ValueError("未知对照组")
    return replace(m, a1=baseline.a1)



def controls(m):
    if m.code in STOPS:
        yield replace(m, control=FIXED)
    if m.code in (TILT, POS, FRACTAL):
        for w in prior.SCALES:
            yield replace(m, control=SCALE, scale=w)


def matrix():
    """编号与冻结顺序绑定，中心只计算一次。拆分和敏感性不参与投票。"""
    for base in BASELINES:
        for exp in EXPERIMENTS:
            m = paired(exp, base)
            key = case_id(m)
            yield key, m, "center"
            for i, p in enumerate(grid(m)):
                if p != m:
                    yield f"{key}/grid/{i}", p, "neighbor"
            for i, p in enumerate(controls(m)):
                yield f"{key}/control/{i}", p, "control"



def projection(m, us):
    if us:
        return replace(m, side="us_only") if m.us and m not in BASELINES else (BASE_A1 if m.a1 else BASE)
    return replace(m, side="cr_only", a1=False) if m.crypto and m not in BASELINES else BASE



@dataclass(frozen=True, slots=True)
class Frame:
    snap: PureChanSnapshot
    bottom: int | None
    top: int | None


def structures(asset, m):
    """原始输入对象隔离缓存，每个标的只保留一组笔间距。"""
    gap = m.min_bi_delta
    cached = getattr(asset, "_pure_frames", None)
    if cached and cached[0] == gap:
        return cached[1]
    engine, tracker = chan.ChanFibEngine(gap), PureChanTracker()
    if hasattr(asset, "b4h"):
        bars = (chan.BarInput(i, b.close_ms, b.open, b.high, b.low, b.close)
                for i, b in enumerate(asset.b4h))
    else:
        bars = (chan.BarInput(i, b["date"], b["open"], b["high"], b["low"], b["close"])
                for i, b in enumerate(asset.bars))
    out, raw = [], []
    bottom = top = None
    for b in bars:
        structure = engine.update(b)
        # 活性检查只检查核心成笔与首锚推进，不参与信号决策。
        raw.append(prior.Frame(structure, None, None))
        pure = tracker.update(structure)
        if pure.fractal:
            if pure.fractal.kind == "BOTTOM":
                bottom = pure.fractal.confirm_idx
            else:
                top = pure.fractal.confirm_idx
        out.append(Frame(pure, bottom, top))
    asset._pure_frames = gap, tuple(out), prior.stroke_activity(raw, gap)
    return asset._pure_frames[1]


@dataclass(frozen=True, slots=True)
class MacroState:
    zs_id: int | None = None
    qqq_chan_warn: bool = False
    qqq_3sell_active: bool = False


def macro_step(old, pure, atr, regime, m):
    z, close = pure.zhongshu, pure.bar.close
    if not z:
        return MacroState(), regime
    reset = old.zs_id != z.zs_id or close > z.zg
    buf = m.params[0] if m.code == BREAK else .5
    warn = (not reset and old.qqq_chan_warn) or close < z.zd - buf * atr
    sell = (not reset and old.qqq_3sell_active) or (
        pure.three_buy is not None and pure.three_buy.direction == -1)
    if m.code == BREAK and warn and regime == 2:
        regime = 1
    if m.code == SELL and sell and regime >= 1:
        regime = 1 if m.params[0] == .5 else -1
    return MacroState(z.zs_id, warn, sell), regime


def macro_series(qqq, vix, m):
    regimes, shares = cr.build_clean_us_macro(qqq, vix)
    history = {}
    if m.us and m.code in MACRO:
        state = MacroState()
        for i, frame in enumerate(structures(qqq, m)):
            date = frame.snap.bar.timestamp
            native = regimes[date]
            state, effective = macro_step(state, frame.snap, qqq.atr14[i], native, m)
            history[date] = (state, native, effective, frame.snap.departures)
            regimes[date] = effective
            shares[date] = {2: 1., 1: .5, -1: 0.}[effective]
    return regimes, shares, history


def support(o, pure, code, beta):
    z, d, close = pure.zhongshu, o.d, pure.bar.close
    if not z or d * (close - (z.zg if d > 0 else z.zd)) <= 0:
        return o.sl
    anchor = z.zg if (code == ZG) == (d > 0) else z.zd
    stop = anchor - d * beta * o.atr
    if d * (stop - o.sl) > 0 and d * (close - d * .5 * o.atr - stop) >= 0:
        return stop
    return o.sl


def overhead(o, pure, pad):
    z = pure.zhongshu
    if not z:
        return False
    return (pure.bar.close <= z.zg + pad * o.atr if o.d > 0
            else pure.bar.close >= z.zd - pad * o.atr)


def weight(o, frame, m):
    if (o.eng == "V6") != (m.code in V6):
        return 1.
    if m.control == SCALE:
        return m.scale
    pure = frame.snap
    if m.code == FILTER:
        return 0. if overhead(o, pure, m.params[0]) else 1.
    if m.code == TILT:
        return m.params[0] if overhead(o, pure, 0.) else 1.
    if m.code == FRACTAL:
        length, w = m.params
        idx = frame.bottom if o.d > 0 else frame.top
        return 1. if idx is not None and pure.bar.idx - length < idx <= pure.bar.idx else w
    if m.code == POS and pure.zhongshu:
        z, close = pure.zhongshu, pure.bar.close
        if close > z.zg:
            return 1. if o.d > 0 else m.params[1]
        if close < z.zd:
            return 1. if o.d < 0 else m.params[1]
        return m.params[0]
    return 1.


@dataclass(frozen=True)
class Order(prior.Order):
    confirmed_at: int | str | None = None


def enter(book, log, o, ent, amount, risk, equity, t, i, fee, clipped, throttle, reduced):
    p = prior.enter(book, log, o, ent, amount, risk, equity, t, i, fee, clipped, throttle, reduced)
    # 部分历史 4H 柱因停市提前收盘。入场排期用开盘标签，配对用真实收盘时间。
    p.origin["signal_time"] = log.orders[-1]["signal_time"] = o.confirmed_at
    return p


def signal(native, frame, m):
    if not native:
        return None
    o = Order(**vars(native), confirmed_at=frame.snap.bar.timestamp)
    if not (m.us if o.eng == "A" else m.crypto):
        return o
    if m.code == LEGACY_STOP and o.eng != "V6" and frame.snap.zhongshu:
        z = frame.snap.zhongshu
        stop = (z.zg if o.d > 0 else z.zd) - o.d * .5 * o.atr
        if o.d * (stop - o.sl) > 0:
            return replace(o, original_sl=o.sl, sl=stop, fixed_qty=m.control == FIXED)
        return o
    if m.code in STOPS and o.eng != "V6":
        stop = support(o, frame.snap, m.code, m.params[0])
        if stop != o.sl:
            return replace(o, original_sl=o.sl, sl=stop, fixed_qty=m.control == FIXED)
    w = weight(o, frame, m)
    require(0 <= w <= 1, "乘数越界")
    return replace(o, mult=w)


def independent(asset, i, frame, m, us):
    pure = frame.snap
    events = {THREE: pure.three_buy, TWO: pure.two_buy, ONE: pure.one_buy}
    ev = next(filter(None, events.values()), None) if m.code == COMBO else events[m.code]
    atr = asset.atr14[i]
    if ev is None or not atr > 0:
        return None
    side = ev.direction
    if us:
        if side < 0 or asset.symbol == "QQQUSDT" or asset.cat == "etf_inv":
            return None
        sym, t = asset.symbol, pure.bar.timestamp
    else:
        if not (asset.day_bull if side > 0 else asset.day_bear)[i]:
            return None
        sym, t = asset.sym, asset.b4h[i].open_ms
    return Order(sym, t, side, atr, pure.bar.close - side * 2 * atr, (0,), 0.,
                 "A" if us else "DC", source=m.code, confirmed_at=pure.bar.timestamp)


class Journal(prior.Journal):
    def __init__(self, trace):
        super().__init__(trace)
        self.filtered = []

    def queue(self, order, pending, last, index):
        if order is None:
            return
        self.signals.append(order)
        if order.mult == 0:
            self.filtered.append(order)
            return
        pending.append(order)
        last[order.sym] = index


def reject(o, ent):
    dist = o.d * (ent - o.sl)
    if dist <= 0:
        return "gap_through"
    if dist < .5 * o.atr:
        return "sd_too_tight"
    return "sd_too_wide" if dist > 5 * o.atr else "below_min_notional"


def trail(p, m, frame, atr, i, log):
    if p.eng == "V6" or (p.eng == "A" and i <= p.entry_i) or not math.isfinite(atr):
        return
    x, = p.tranches
    b = frame.snap.bar
    x.peak = max(x.peak, b.high) if p.d == 1 else min(x.peak, b.low)
    if m.a1 and p.eng == "A":
        atr = min(atr, 1.5 * x.atr0)
    stop = x.peak - p.d * x.trail_mult * atr
    x.cur_sl = max(x.cur_sl, stop) if p.d == 1 else min(x.cur_sl, stop)


def result(m, cfg, dates, eqs, latched, log, active, frames, **extra):
    r = prior.result(m, cfg, dates, eqs, latched, log, active, frames, **extra)
    if m not in BASELINES and (m.us if "_idle_frac" in r else m.crypto):
        for o in log.orders:
            limit = (.0175 if o["eng"] == "A" else .0143) * o["throttle"]
            require(o["actual_risk_pct"] <= limit and o["risk"] / o["equity"] <= limit, "风险越界")
    return r


# 账户时序与浮点运算顺序沿用 run_growth_frontier_cert，实验只在明确的干预点生效。
def us_run(data, pool="Q4_NEW34", m=BASE, *, start=None, end=US_END, cfg=None, trace=False):
    pit = pool == "PIT_TOP30_27Y"
    cfg = cfg or us_cfg(pit)
    start = start or ref.US_START[pool]
    symbols = [u for u in ref.make_us_pools(data)[pool] if u.symbol not in cfg.exclude_symbols]
    by = {u.symbol: u for u in symbols}
    qqq = data["QQQUSDT"]
    regimes, shares, history = macro_series(qqq, data["VIX"], m)
    solo = m.code in SOLO
    spy = cr.build_clean_spy_r63(data["SPYUSDT"])
    calendar = list(qqq.by_date)
    dates = [d for d in calendar if start <= d <= end]
    active, last_sig, pending = {}, {}, []
    eqs, idle, log = [], [], Journal(trace)
    cash = peak = 10000.
    core = 0.
    latched = False
    allowed = year = None
    frames = {u.symbol: structures(u, m) for u in symbols}
    reproduce = m in BASELINES or not m.us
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
                log.mark_position(p, price, ds)
        return total, sats

    def sell_core(q):
        nonlocal core, cash
        sold = q * op * (1. - slip)
        log.core_orders.append((ds, -q, sold, sold * fee))
        cash += sold - sold * fee
        core -= q
        if core < 1e-8:
            core = 0.

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        op = qb["open"]
        frac = shares[dates[di-1]] if di else 1.
        if solo:
            frac = 0.
        elif not di and m.code in MACRO and qi:
            frac = shares[calendar[qi-1]]
        if cfg.pit_mode == "PIT_TOP30_DV_ANNUAL" and year != qb["year"]:
            year = qb["year"]
            allowed = d.pit_top30(symbols, ds)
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

        for o in sorted(pending, key=priority):
            sym = o.sym
            p = active.get(sym)
            if (latched or p or len(active) >= cfg.max_slots_a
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
            if solo:
                scale = tilt = 1.
            native = equity * cfg.risk_pct * risk_mult * scale * tilt
            risk, clipped = budget(o, equity, cfg.risk_pct * risk_mult * scale * tilt,
                                   risk_mult, native, reproduce=reproduce)
            room = min(equity * .50, equity - sat)
            target = size(o, ent, risk, room, 50., equity=None if reproduce and not clipped else equity,
                          throttle=risk_mult)
            if target < 50:
                log.rejected.append((ds, o, reject(o, ent)))
                continue
            capacity = (cash + core * (op * (1 - slip)) * (1 - fee)) / (1 + fee)
            reduced = o.mult < 1 and target < min(capacity, size(o, ent, native, room, 50.))
            need = target + target * fee
            if cash < need and core > 0:
                sq = min(core, (need - cash) / (op * (1 - slip) * (1 - fee)))
                # 保留洁净室卖出单价先算滑点的运算顺序。
                sold = sq * (op * (1 - slip))
                log.core_orders.append((ds, -sq, sold, sold * fee))
                cash += sold - sold * fee
                core -= sq
                if core < 1e-8:
                    core = 0.
            amount = min(target, cash / (1 + fee))
            if amount < 50:
                log.rejected.append((ds, o, "below_min_notional"))
                continue
            cash -= amount + amount * fee
            enter(active, log, o, ent, amount, risk, equity, ds, i, amount * fee,
                  clipped, risk_mult, reduced)
            sat += amount
        pending = []
        share = min(frac, core_cap)
        eq2, sats = valuation(cash + core * op, "open")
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
                        qty = buy / (op * (1. + slip))
                        log.core_orders.append((ds, qty, buy, buy * fee))
                        core += qty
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
                if i <= p.entry_i:
                    continue
                if b["low"] <= x.cur_sl:
                    gap = b["open"] <= x.cur_sl
                    cash += d.settle(p, x, min(b["open"], x.cur_sl), ds,
                                   "SL_GAP" if gap else "SL_HIT", cfg, log)
                    log.exits[-1].update(**p.origin)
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
        if not latched:
            for sym, p in active.items():
                u = by[sym]
                i = u.by_date.get(ds)
                if i is not None:
                    trail(p, m, frames[sym][i], u.atr14[i], i, log)
        log.state(ds, active, cash, peak, latched, core, allowed)
        if latched or regimes[ds] < 1:
            continue
        for u in symbols:
            sym = u.symbol
            p = active.get(sym)
            if p or di - last_sig.get(sym, -3) < 3:
                continue
            if allowed is not None and sym not in allowed:
                continue
            i = u.by_date.get(ds)
            if i is None:
                continue
            sp = spy.get(ds, math.nan)
            frame = frames[sym][i]
            if solo:
                o = independent(u, i, frame, m, True)
            else:
                o = signal(d.us_signal(u, i, ds, regimes[ds], sp, d.BASE, None), frame, m)
            log.queue(o, pending, last_sig, di)
    return result(m, cfg, dates, eqs, latched, log, active, frames, _idle_frac=idle,
                  _macro=history, _regimes=regimes)


def crypto_run(bundle, m=BASE, *, oos=False, cfg=None, start=None, end=None, trace=False):
    cfg = cfg or crypto_cfg(oos)
    solo = m.code in SOLO
    key = "oos" if oos else "main"
    coins = {s: cd for s, cd in bundle["coins_" + key][40].items() if s not in cfg.exclude_symbols}
    btc = bundle["btc_atrp_" + key]
    rates = {} if oos else bundle["funding_main"]
    start = d.ms(start or ("2018-01-01" if oos else "2021-01-01"))
    end = d.ms(end or ("2021-01-01" if oos else "2027-01-01"))
    frames = {sym: structures(cd, m) for sym, cd in coins.items()}
    reproduce = m in BASELINES or not m.crypto
    times = sorted({b.open_ms for cd in coins.values() for b in cd.b4h if start <= b.open_ms < end})
    cash = peak = 10000.
    active, last, pending = {}, {}, []
    daily, free, curve = {}, {}, []
    log = Journal(trace)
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

        for o in sorted(pending, key=priority):
            sym = o.sym
            p = active.get(sym)
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if (i is None or t != o.time + d.H4 or latched
                    or p or len(active) >= 3):
                continue
            peers = [v for s, v in active.items() if s != sym]
            count = sum(v.d == o.d for v in peers)
            if not solo and (count >= cfg.max_same_dir or (o.eng == "DC" and
                    sum(v.eng == "DC" for v in peers) >= cfg.dc_max_slots)):
                continue
            avail = cash * 3. - sum(v.notional for v in active.values())
            if avail <= 50:
                continue
            ent = cd.b4h[i].open
            room = min(cash * .714, avail)
            eff = (cfg.risk_pct * risk_mult * cfg.same_dir_scales[min(count, 2)]
                   * (cfg.dc_risk_mult if o.eng == "DC" else 1.)
                   * (cfg.short_risk_mult if o.d < 0 else 1.) * o.scale)
            if solo:
                eff = .0143 * risk_mult
            risk, clipped = budget(o, cash, eff, risk_mult, cash * eff, reproduce=reproduce)
            amount = size(o, ent, risk, room, 20., equity=None if reproduce and not clipped else cash,
                          throttle=risk_mult)
            if amount:
                reduced = o.mult < 1 and amount < size(o, ent, cash * eff, room, 20.)
                enter(active, log, o, ent, amount, risk, cash, t, i, amount * cfg.fee_side,
                      clipped, risk_mult, reduced)
            else:
                log.rejected.append((t, o, reject(o, ent)))
        pending = []

        for sym, p in list(active.items()):
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is None:
                continue
            b = cd.b4h[i]
            for x in list(p.tranches):
                hit = exit_price(p.d, x, b)
                if hit:
                    tag, price = hit
                    cash += d.settle(p, x, price, b.close_ms, tag, cfg, log, rates.get(sym))
                    log.exits[-1].update(**p.origin)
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
                log.mark_position(p, b.close, b.close_ms)
            else:
                log.mark_position(p, p.entry, t + d.H4 - 1)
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
                trail(p, m, frames[sym][i], cd.atr14[i], i, log)
        log.state(t, active, cash, peak, latched)
        if latched:
            continue
        for sym, cd in coins.items():
            i = cd.idx4h.get(t)
            if i is None or sym in active or i - last.get(sym, -4) < 4:
                continue
            frame = frames[sym][i]
            if solo:
                b = cd.b4h[i]
                if b.is_wknd or datetime.fromtimestamp((t + d.H4) / 1000, timezone.utc).weekday() >= 5:
                    continue
                o = independent(cd, i, frame, m, False)
            else:
                # 原生函数只选一次引擎，过滤 V6 后不回退 DC，也不更新冷却。
                o = signal(d.crypto_signal(cd, i, None, d.BASE, cfg, btc), frame, m)
            log.queue(o, pending, last, i)
    return result(m, cfg, list(daily), list(daily.values()), latched, log, active, frames,
                  _free_frac=list(free.values()), _4h_eq=curve, _times=times)


class Study(prior.Study):
    def leg(self, name, m):
        if name in ref.US_POOLS:
            return us_run(self.data, name, m)
        if name not in (CORE, OOS):
            raise ValueError("未注册单腿")
        return crypto_run(self.bundle, m, oos=name == OOS)


    def joint(self, m, key, *, raw=False, check=False):
        label, term = key.split("_")
        pool, start = g.POOLS[label], g.TERMS[term]
        u = us_run(self.data, pool, m, start=start, end=CR_END, cfg=us_cfg(pool == PIT, raw))
        c = crypto_run(self.bundle, m, cfg=crypto_cfg(raw=raw))
        if term == "89":
            c = d.splice(crypto_run(self.bundle, m, oos=True, cfg=crypto_cfg(True, raw)), c)
        j = g.joint(u, c, start)
        if check:
            u0 = self.reference_us(pool, m, start, CR_END)
            check_exact(u, u0)
            j0 = cr.run_clean_joint(u0["_dates"], u0["_eq"], u0["_idle_frac"],
                                    c["_dates"], c["_eq"], c["_free_frac"], start)
            check_exact(j, j0)
        if (j["start"], j["end"]) != JOINT_WINDOWS[key]:
            raise ValueError("联合日历错位")
        return j

    def friction(self, m):
        rows = {}
        if m.us:
            for label, pool in g.POOLS.items():
                for fee, slip in ((5, 15), (10, 10)):
                    cfg = us_cfg(pool == PIT, fee_side=fee / 10000, slip_side=slip / 10000)
                    rows[f"{label}_{fee}+{slip}"] = us_run(self.data, pool, m, cfg=cfg)
        if m.crypto:
            for key, sl, extra in (("SL40", .004, 0.), ("SL20+EX10", .002, .001)):
                cfg = crypto_cfg(sl_slip=sl, extra_all_exit_slip=extra)
                rows[key] = crypto_run(self.bundle, m, cfg=cfg)
        return rows


    def case(self, exp, baseline=BASE_A1):
        """与全矩阵共用证据采集、主基准赢家窗口及裁决逻辑。"""
        m = paired(exp, baseline)
        key = case_id(m)
        subset = [item for item in matrix() if item[0].split("/")[:3] == key.split("/")]
        require(any(x == m for _, x, _ in subset), "仅接受已注册中心")
        evidence = harvest(self, subset)
        return dict(inputs=evidence, results=derive(evidence, subset))


def liveness(study):
    pools = ref.make_us_pools(study.data)
    groups = {k: {u.symbol: u for u in pools[k]} for k in (Q4, PIT)}
    groups.update({CORE: study.bundle["coins_main"][40], OOS: study.bundle["coins_oos"][40],
                   "QQQ": {"QQQUSDT": study.data["QQQUSDT"]}})
    rows = {}
    for gap in GAPS:
        model = replace(BASE, min_bi_delta=gap)
        for pool, assets in groups.items():
            details = {}
            for sym, asset in assets.items():
                structures(asset, model)
                details[sym] = asset._pure_frames[2]
            counts = [r["strokes"] for r in details.values()]
            dead = sum(r["deadlocked"] for r in details.values())
            require(not dead and counts and min(counts) > 0, f"{pool} 间距 {gap} 成笔活性异常")
            rows[f"{pool}/{gap}"] = dict(symbols=len(details), median_strokes=median(counts),
                                         min_strokes=min(counts), deadlocks=dead,
                                         max_stall=max(r["max_stall"] for r in details.values()),
                                         details=details)
    return rows


def life_key(o):
    return o["sym"], o["d"], o["eng"], o["signal_time"], o["entry_time"]


def signal_key(o, t):
    return o.sym, o.d, o.eng, o.confirmed_at, t


def ledger(r):
    log = r["_journal"]
    fills = {life_key(o): o for o in log.orders}
    require(len(fills) == len(log.orders), "生命周期键重复")
    return dict(fills=fills, closed={life_key(x): x for x in log.lives},
                rejected={signal_key(o, t): reason for t, o, reason in log.rejected},
                end=r["_eq"][-1])


def attribution(base, fixed, trial):
    """同入场以基准数量归一固定组净损益。未配对、未平仓和核心仓影响归入路径项。"""
    reasons = ("gap_through", "sd_too_tight", "sd_too_wide", "below_min_notional")
    counts = dict.fromkeys(reasons, 0)
    gap = early = sizing = 0.
    for k, reason in trial["rejected"].items():
        counts[reason] += 1
        if reason != "below_min_notional" and k in base["closed"]:
            gap -= base["closed"][k]["net"]
    for k in sorted(base["closed"].keys() & fixed["closed"].keys() & trial["closed"].keys()):
        if trial["fills"][k]["sl"] == base["fills"][k]["sl"]:
            continue
        a, f, b = (book["closed"][k] for book in (base, fixed, trial))
        same_qty = f["net"] * (base["fills"][k]["qty"] / fixed["fills"][k]["qty"])
        if f["end"] <= a["end"]:
            early += same_qty - a["net"]
        if b["end"] == f["end"]:
            sizing += b["net"] - same_qty
    delta = trial["end"] - base["end"]
    return dict(**counts, gap_reject_pnl_delta=gap, early_stop_pnl_delta=early,
                sizing_pnl_delta=sizing, path_residual_delta=delta - gap - early - sizing,
                total_delta=delta)


def episodes(flags):
    previous = False
    days = runs = 0
    for active in flags:
        runs += int(active and not previous)
        days += int(active)
        previous = active
    return dict(episodes=runs, days=days)


def measure(m, r, official):
    if m.code in MACRO:
        return episodes(r["_regimes"][t] < official["_regimes"][t] for t in r["_dates"])
    base = {life_key(o): o for o in official["_journal"].orders}
    if m.code == FILTER or (m.code in V6 and m.params[-1] == 0 and not m.control):
        skipped = {signal_key(o, None)[:-1] for o in r["_journal"].filtered}
        return sum(k[:-1] in skipped for k in base)
    changes = 0
    for o in r["_journal"].orders:
        a = base.get(life_key(o))
        if a is None:
            continue
        if m.code in STOPS:
            changes += int(o["sl"] != a["sl"])
        elif o["mult"] < 1 and o["qty"] != a["qty"]:
            changes += 1
    return changes


def sample_gate(m, counts):
    keys = ((Q4, PIT) if m.us else ()) + ((CORE,) if m.crypto else ())
    if m.code in MACRO:
        return all(isinstance(counts.get(k), dict) and
                   all(type(counts[k].get(field)) is int and counts[k][field] >= limit
                       for field, limit in (("episodes", 5), ("days", 20))) for k in (Q4, PIT))
    return bool(keys) and all(type(counts.get(k)) is int and counts[k] >= 20 for k in keys)


def diagnostics(m, r, official, legacy):
    """以主基线已成交的突破信号为统一分母，另列实际过滤路径。"""
    frames = r["_frames"]
    entries = {life_key(x)[:-1]: x for x in official["_journal"].orders}
    signals = {signal_key(o, None)[:-1]: o for o in official["_journal"].signals}
    rejected_keys = {signal_key(o, t) for t, o, _ in legacy["_journal"].rejected
                     if o.original_sl is not None}
    old = total = overlap = rejected = exact = 0
    for key in sorted(entries):
        o = signals[key]
        if o.eng == "V6":
            continue
        fill = entries[key]
        pure = frames[o.sym][fill["entry_i"] - 1].snap
        require(pure.bar.timestamp == key[-1], "突破时间错位")
        total += 1
        exact += int(overhead(o, pure, -.5))
        if life_key(fill) in rejected_keys:
            rejected += 1
            old += int(overhead(o, pure, -.5))
        overlap += int(overhead(o, pure, m.params[0]) and any(
            support(o, pure, code, .5) != o.sl for code in STOPS))
    return dict(native_breakouts=total, legacy_reversed=old, legacy_rejected=rejected,
                legacy_all_rejects=len(rejected_keys), exact_filter=exact, support_overlap=overlap)


def crises(r):
    rows = {}
    for key, (lo, hi) in ref.US_CRISIS_WINDOWS.items():
        items = [(t, v) for t, v in zip(r["_dates"], r["_eq"]) if lo <= t <= hi]
        if items:
            regimes = [r["_regimes"][t] for t, _ in items]
            rows[key] = dict(**d.metrics([v for _, v in items], 252.),
                             switches=sum(a != b for a, b in zip(regimes, regimes[1:])))
    return rows


def standalone_stats(r, official):
    require(r["_dates"] == official["_dates"], "独立账本日历错位")
    def daily(row):
        eq = np.asarray(row["_eq"])
        return np.diff(eq) / eq[:-1]
    x, y = daily(r), daily(official)
    profits = [life["net"] for life in r["_journal"].lives]
    pos, neg = [p for p in profits if p > 0], [-p for p in profits if p < 0]
    n = math.ceil(.05 * len(profits))
    annual = 252 if "_idle_frac" in r else 365.25
    return dict(**describe(r),
                sharpe=float(x.mean() / x.std() * math.sqrt(annual)) if x.std() else None,
                calmar=r["cagr_pct"] / r["maxdd_pct"] if r["maxdd_pct"] else None,
                win_rate=len(pos) / len(profits) if profits else None,
                payoff=float(np.mean(pos) / np.mean(neg)) if pos and neg else None,
                top5_share=sum(sorted(pos, reverse=True)[:n]) / sum(pos) if pos else None,
                correlation=float(np.corrcoef(x, y)[0, 1]) if x.std() and y.std() else None)


def redlines(m, *, baseline, joints, legs, unchanged, friction, winners, neighbors,
             counts, defensive=False):
    """阶段二只算前六项，缺少压测时不签发。增量单位为百分点。"""
    def valid(x):
        return isinstance(x, d.Delta) and x.valid

    def short(x):
        return valid(x) and (x.mdd <= -1 and x.cagr >= -.30 if defensive
                             else x.cagr >= .30 and x.mdd <= .20)

    def protect(x):
        return valid(x) and (x.mdd <= -.50 and x.cagr >= -.30 if defensive else x.cagr > 0)

    def history(x):
        return protect(x) if defensive else valid(x) and x.cagr >= 0 and x.mdd <= .50

    g1 = all(short(joints.get(k)) for k in g.SHORT) and all(
        protect(joints.get(k)) if defensive else valid(joints.get(k)) and joints[k].cagr >= 0
        for k in g.LONG)
    g2 = ((history(legs.get(LEGACY)) if m.us else unchanged.get("us") == 0.)
          and (history(legs.get(OOS)) if m.crypto else unchanged.get("crypto") == 0.))
    costs = (d.US_STRESS if m.us else ()) + (d.CR_STRESS if m.crypto else ())
    g3 = all(protect(friction.get(k)) and friction[k].trips <= 0 for k in costs)
    g4 = (short(joints.get("PIT_59")) and (not m.us or protect(legs.get(PIT)))
          and (not m.crypto or protect(legs.get(CORE))))
    g5 = all(k in winners and math.isfinite(winners[k]) and winners[k] <= .05 for k in WINDOWS)
    expected = set(grid(m)) - {m} if m.code in PARAMS else set()
    complete = bool(expected) and set(neighbors) == expected and all(
        valid(pair.get(k)) for pair in neighbors.values() for k in g.SHORT)
    votes = sum(all(short(pair[k]) for k in g.SHORT) for pair in neighbors.values()) if complete else 0
    formal = m in [paired(x, baseline) for x in EXPERIMENTS]
    g6 = formal and complete and votes >= math.ceil(2 * len(expected) / 3)
    enough = sample_gate(m, counts)
    gates = [g1, g2, g3, g4, g5, g6]
    return dict(gates=gates, votes=votes, eligible=baseline == BASE_A1 and enough and all(gates),
                status="证据不足" if not enough else "待压测" if formal and baseline == BASE_A1
                else "仅对照", go=False)


def judge(m, baseline, stats, neighbors, defensive):
    def deltas(items):
        return {k: d.Delta(**v) for k, v in items.items()}

    stage = redlines(m, baseline=baseline, defensive=defensive, joints=deltas(stats["joints"]),
                     legs=deltas(stats["legs"]), friction=deltas(stats["friction"]),
                     counts=stats["counts"], unchanged=stats["unchanged"],
                     winners={k: v["loss"] for k, v in stats["winners"].items()},
                     neighbors={p: deltas(x) for p, x in neighbors.items()})
    gates = stage["gates"] + [all(g.stress_pass(stats["stress"][k], defensive) for k in g.SHORT)]
    gates[5] = gates[5] and all(gates[:5]) and gates[6]
    return dict(gates=gates, votes=stage["votes"], neighbors=len(neighbors),
                needed=math.ceil(2 * len(neighbors) / 3),
                go=stage["eligible"] and all(gates))



def harvest(study, subset=None):
    """按市场复用完全相同的输入。每个起跑日、费用和原始风控开关分别建账。"""
    registry = list(matrix()) if subset is None else subset
    activity = liveness(study) if subset is None else {}
    official = {k: study.leg(k, BASE_A1) for k in WINDOWS}
    ranking = {k: [[x["sym"], x["d"], x["eng"], x["start"], x["end"], x["net"], x["equity"]]
                   for x in r["_journal"].lives if x["source"] == prior.NATIVE]
               for k, r in official.items()}
    # 后续只用主基线交易和宏观日历，不跨组持有结构序列。
    for r in official.values():
        r.pop("_frames")
    caches, books, standalone = {}, {}, {}

    def cached(key, fn):
        if key not in caches:
            caches[key] = fn()
        return caches[key]

    def market(m, us):
        keys = ref.US_POOLS if us else (CORE, OOS)
        legs, wins, crypto = {}, {}, {}
        for k in keys:
            r = study.leg(k, m)
            if m in BASELINES or (m.code in STOPS and m.min_bi_delta == 4 and m.params == (.5,)):
                books[m, k] = ledger(r)
            legs[k] = dict(describe(r), curve_hash=digest([r["_dates"], r["_eq"], r.get("_4h_eq")]))
            row = legs[k]
            if m not in BASELINES:
                row["interventions"] = measure(m, r, official[k])
            if m.code == FILTER:
                def old_run():
                    old = study.leg(k, Model(LEGACY_STOP, a1=True, min_bi_delta=m.min_bi_delta))
                    return {"_journal": old["_journal"]}
                legacy = cached(("legacy", k, m.min_bi_delta), old_run)
                row["diagnostic"] = diagnostics(m, r, official[k], legacy)
            if us and (m.code in MACRO or m in BASELINES):
                row["crises"] = crises(r)
            wins[k] = [w[-1] for w in winner_check(official[k], r)["windows"]]
            if not us:
                crypto[k] = curve(r)
        if us:
            inputs = {k: curve(us_run(study.data, g.POOLS[k.split("_")[0]], m,
                                      start=g.TERMS[k[-2:]], end=CR_END)) for k in JOINT_WINDOWS}
        else:
            inputs = {"59": crypto[CORE], "89": d.splice(crypto[OOS], crypto[CORE])}
        return legs, wins, inputs

    def raw(m, pool):
        if pool:
            r = us_run(study.data, pool, m, start=g.TERMS["59"], end=CR_END,
                       cfg=us_cfg(pool == PIT, raw=True))
        else:
            r = crypto_run(study.bundle, m, cfg=crypto_cfg(raw=True))
        require(not r["_cfg"].dd_throttle and not r["_cfg"].breaker_dd and not r["trips"],
                "抽样前原始风控未关闭")
        return curve(r)

    def collect(m, full):
        u, c = projection(m, True), projection(m, False)
        ul, uw, ui = cached(("us", u), lambda: market(u, True))
        cl, cw, ci = cached(("crypto", c), lambda: market(c, False))
        joints = {k: describe(g.joint(ui[k], ci[k[-2:]], g.TERMS[k[-2:]])) for k in JOINT_WINDOWS}
        row = dict(legs={**ul, **cl}, joints=joints)
        if full:
            row["winners"] = {**uw, **cw}
            row["friction"] = {k: describe(r) for k, r in study.friction(m).items()}
            row["returns"] = {}
            coin = cached(("raw", c), lambda: raw(c, None))
            for label, pool in g.POOLS.items():
                stock = cached(("raw", pool, u), lambda: raw(u, pool))
                pairs = g.joint(stock, coin, g.TERMS["59"])["_paired"]
                require([x[0] for x in pairs] == CALENDAR, "耦合日历错位")
                row["returns"][label + "_59"] = [[x[1], x[3]] for x in pairs]
        return row

    bases = {}
    for base in BASELINES:
        reference = study.baseline(base) if subset is None else {}
        row = collect(base, True)
        for key, values in reference.items():
            actual = (row["legs"] if key in WINDOWS else row["joints"])[key]
            require(all(actual[k] == v for k, v in values.items()), "独立建账复现失败")
        bases[base.code] = row
        if reference:
            print(base.code, "六单腿与四联合复现误差 0.0", flush=True)


    rows = {}
    for gap in GAPS:
        if subset is None and gap in (3, 4):
            for code in SOLO:
                m = Model(code, a1=True, min_bi_delta=gap)
                standalone[f"{code}/{gap}"] = {
                    k: standalone_stats(study.leg(k, m), official[k])
                    for k in (Q4, PIT, LEGACY, CORE, OOS)}
        for key, model, role in registry:
            if model.min_bi_delta != gap:
                continue
            rows[key] = dict(model=asdict(model), role=role, **collect(model, role == "center"))
            if len(rows) % 20 == 0:
                print("已完成回放", len(rows), flush=True)

    attribution_rows = {}
    for key, m, role in registry:
        if role != "center" or m.code not in STOPS:
            continue
        base = BASE_A1 if m.a1 else BASE
        attribution_rows[key] = {}
        for k in WINDOWS:
            us = k in ref.US_POOLS
            if not (m.us if us else m.crypto):
                continue
            trial = projection(m, us)
            attribution_rows[key][k] = attribution(
                books[projection(base, us), k], books[replace(trial, control=FIXED), k], books[trial, k])
    return dict(baselines=bases, trials=rows, native=ranking, standalone=standalone,
                fixed_qty=attribution_rows, sampling=SAMPLING, calendar=CALENDAR,
                fingerprints=study.hashes, liveness=activity)


def derive(data, subset=None):
    """仅使用原始回放证据，独立重建配对路径、差值、票数和裁决。"""
    registry = list(matrix()) if subset is None else subset
    require(set(data["trials"]) == {k for k, _, _ in registry}, "矩阵缺项")
    require(data["sampling"] == SAMPLING and data["calendar"] == CALENDAR, "压测配置错误")
    indices = d.block_indices(len(CALENDAR), **SAMPLING)
    paths = {}
    def simulate(returns):
        key = digest(returns)
        if key not in paths:
            paths[key] = d.simulate_paths(returns, indices)
        return paths[key]

    deltas, verdicts = {}, {}
    for key, m, role in registry:
        base = data["baselines"]["BASE_A1" if m.a1 else "BASE"]
        trial = data["trials"][key]
        deltas[key] = {k: increments(base[k], trial[k]) for k in ("legs", "joints")}
        if role == "center":
            deltas[key]["friction"] = increments(base["friction"], trial["friction"])

    for baseline in BASELINES:
        base = data["baselines"][baseline.code]
        for exp in EXPERIMENTS:
            m = paired(exp, baseline)
            key = case_id(m)
            if key not in deltas:
                continue
            trial = data["trials"][key]
            unchanged = {}
            for market, keys, affected in (("us", ref.US_POOLS, m.us), ("crypto", (CORE, OOS), m.crypto)):
                if not affected:
                    require(all(base["legs"][k] == trial["legs"][k] for k in keys),
                            f"{key} 未受影响市场发生变化")
                    unchanged[market] = 0.
            stats = dict(**deltas[key], unchanged=unchanged,
                         counts={k: v["interventions"] for k, v in trial["legs"].items()},
                         winners={k: winner_loss(data["native"][k], v) for k, v in trial["winners"].items()},
                         stress={k: g.compare_paths(simulate(base["returns"][k]),
                                                   simulate(trial["returns"][k])) for k in g.SHORT})
            neighbors = {p: {k: deltas[f"{key}/grid/{i}"]["joints"][k] for k in g.SHORT}
                         for i, p in enumerate(grid(m)) if p != m}
            attack, defense = (judge(m, baseline, stats, neighbors, v) for v in (False, True))
            enough = sample_gate(m, stats["counts"])
            status = ("证据不足" if not enough else "仅对照" if baseline != BASE_A1
                      else "Go" if attack["go"] or defense["go"] else "No-Go")
            verdicts[key] = dict(attack=attack, defense=defense, enough=enough, status=status,
                                 winners=stats["winners"], stress=stats["stress"], unchanged=unchanged)
    samples = {key: sample_gate(m, {k: r["interventions"] for k, r in data["trials"][key]["legs"].items()})
               for key, m, role in registry if role != "control"}
    return dict(samples=samples, indices_sha256=hashlib.sha256(indices.tobytes()).hexdigest(),
                deltas=deltas, verdicts=verdicts)



def document(study):
    data = harvest(study)
    return dict(schema_version=SCHEMA, inputs=data, inputs_sha256=digest(data), results=derive(data))


def verify(path=RESULT):
    """先校验封装和指纹，再从原始行情独立重放全部证据与七项裁决。"""
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "重复字段")
        return obj

    try:
        doc = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
        require(set(doc) == {"schema_version", "inputs", "inputs_sha256", "results"}
                and doc["schema_version"] == SCHEMA, "版本或顶层字段错误")
        data = doc["inputs"]
        require(digest(data) == doc["inputs_sha256"], "证据摘要不符")
        require(set(data["trials"]) == {key for key, _, _ in matrix()}, "矩阵缺项")
        require(data["fingerprints"] == prior.fingerprints(prior.us_files() + prior.crypto_files()),
                "行情指纹过期")
        canonical(doc["results"])
        replay = harvest(Study())
        require(canonical(replay) == canonical(data), "重放证据不符")
        require(canonical(derive(replay)) == canonical(doc["results"]), "独立重算裁决不符")
        return doc
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError) as exc:
        raise ValueError("认证文件损坏") from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    if parser.parse_args().verify:
        doc = verify()
        print("独立复核通过")
    else:
        doc = document(Study())
        RESULT.write_text(canonical(doc) + "\n", encoding="utf-8")
    for exp in EXPERIMENTS:
        key = case_id(paired(exp, BASE_A1))
        print(key, doc["results"]["verdicts"][key]["status"])


if __name__ == "__main__":
    main()
