"""缠论与斐波那契洁净室认证。支持全量生成和独立复核。"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta, timezone
from itertools import product
from pathlib import Path
from statistics import median

if __package__:
    from . import chan_fib_core as chan, run_growth_frontier_cert as g
else:
    import chan_fib_core as chan
    import run_growth_frontier_cert as g

d, ref, cr = g.d, g.ref, g.cr
us_cfg, crypto_cfg = d.us_cfg, d.crypto_cfg
Q4, CRASH, LEGACY, PIT = ref.US_POOLS
CORE, OOS = "CORE6", "OOS6"
US_END, CR_END = "2026-12-07", "2026-12-03"
NATIVE, CHAN = "NATIVE", "CHAN_3BUY"
V6, TILT, SL, GUARD, BUY = "D_V6_FIB_TILT", "A_ZS_TILT", "A_ZS_SL", "C_TRAIL_GUARD", "B_FIB_3BUY"
FIXED, SCALE = "A_ZS_SL_FIXED_QTY", "FIXED_SCALE"
GOLD = (.382, .618)
BANDS = (GOLD, (.250, .486), (.514, .750))
SCALES = (.75, .85, .95, 1.)
SIDES = ("us_only", "cr_only", "both")
PARAMS = {
    V6: ((1., .90, .65), (1., .85, .55), (1., .80, .45), (1., 1., .50), (1., 1., 0.)),
    TILT: tuple(product(((1., 1.618), (1.618, 2.618), (2.618, 4.236)), (.55, .65, .75))),
    SL: ((.25,), (.50,), (.75,)),
    GUARD: tuple(product((1.618, 2.618, 4.236), (2.25, 2.50, 2.75))),
    BUY: tuple(product((0., .25, .50), ((.236, .618), GOLD, (.382, .786)))),
}


@dataclass(frozen=True)
class Model:
    code: str = "BASE"
    side: str = "both"
    params: tuple = ()
    a1: bool = False
    min_bi_delta: int = 3
    band: tuple = GOLD

    @property
    def us(self):
        return self.side in ("us_only", "both")

    @property
    def crypto(self):
        return self.side in ("cr_only", "both")


BASE = Model()
BASE_A1 = Model("BASE_A1", a1=True)
BASELINES = (BASE, BASE_A1)
CENTERS = {code: Model(code, "cr_only" if code == V6 else "us_only", PARAMS[code][i])
           for code, i in ((V6, 1), (TILT, 4), (SL, 1), (GUARD, 4), (BUY, 1))}
EXPERIMENTS = tuple(replace(m, side=side) for m in CENTERS.values()
                    for side in (("cr_only",) if m.code == V6 else SIDES[:2] if m.code == BUY else SIDES))


def paired(m, baseline):
    if baseline not in BASELINES:
        raise ValueError("未知对照组")
    return replace(m, a1=baseline.a1)


def grid(m):
    return tuple(replace(m, params=p) for p in PARAMS[m.code])


def controls(m):
    """中心点的拆分、固定风险、等宽区间与老笔对照，均不参加邻点投票。"""
    if m.code != BUY:
        yield replace(m, min_bi_delta=4)
    if m.code == SL:
        yield replace(m, code=FIXED)
    if m.code in (TILT, V6):
        for w in SCALES:
            yield replace(m, code=SCALE, params=(w, m.code))
    for band in BANDS[1:]:
        if m.code == V6:
            yield replace(m, band=band)
        if m.code == BUY:
            yield replace(m, params=(0., band))


def us_files():
    root = cr.DATA_US_27Y
    meta = root / "meta_27y.json"
    items = json.loads(meta.read_text(encoding="utf-8-sig"))["items"]
    if len(items) != 102 or len({x["symbol"] for x in items}) != len(items):
        raise ValueError("美股原始清单不完整或重复")
    return [meta, *(root / x["csv"] for x in items),
            *(root / f"us27y_{tk}_1d.csv" for tk in ("CRWD", "PDD", "CCL", "RKT"))]


def crypto_files():
    return [*(cr.DATA_CRYPTO_4H / f"crypto_{s}_4h.csv" for s in cr.CORE6),
            *(cr.DATA_CRYPTO_AUDIT / f"oos18_{s}_4h.csv" for s in cr.OOS6),
            *(cr.DATA_CRYPTO_AUDIT / f"funding_{s}.csv" for s in cr.CORE6)]


def fingerprints(paths):
    return {p.relative_to(cr.ROOT_DIR).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in paths}


def load_us(cut=US_END, hashes=None):
    digest = fingerprints(us_files())
    if hashes is not None:
        hashes.update(digest)
    data = cr.load_all_clean_us_data(max_date_inclusive=min(cut, US_END))
    if cut >= US_END and (len(data) != 106 or not set(ref.Q4_NEW34_SYMS) <= data.keys()):
        raise ValueError("美股原始行情不完整")
    return data


DAY = 86400000


def completed_days(bars, limit):
    # 先切除尚未结束的 UTC 日，再聚合，日线指标不接收当日残柱。
    closed_until = (limit + 1) // DAY * DAY
    return cr.agg_utc_1d([b for b in bars if b.close_ms < closed_until])


def relative63(daily):
    return {b.utc_key: (b.close - daily[i-63].close) / daily[i-63].close
            for i, b in enumerate(daily) if i >= 63}


class CoinData:
    """沿用洁净室指标，分别准备已收盘的 4H 和日线输入。"""
    def __init__(self, sym, bars, daily, btc_rs):
        self.sym, self.b4h, self.b1d = sym, bars, daily
        self.idx4h = {b.open_ms: i for i, b in enumerate(bars)}
        closes = [b.close for b in bars]
        self.e200 = cr.cr_ema(closes, 200)
        self.atr14 = cr.cr_atr_4h(bars, 14)
        self.bb_m = cr.cr_sma(closes, 20)
        self.bb_s = cr.cr_stdev_pop(closes, 20)
        self.rsi7 = cr.cr_rsi_closes(closes, 7)
        self.vol_sma20 = cr.cr_sma([b.volume for b in bars], 20)
        self.hh = cr.cr_highest_prev([b.high for b in bars], 40)
        self.ll = cr.cr_lowest_prev([b.low for b in bars], 40)
        dc = [b.close for b in daily]
        fast, slow = cr.cr_ema(dc, 10), cr.cr_ema(dc, 34)
        adx, rs = cr.cr_adx_4h(daily, 14), relative63(daily)
        self.day_ready, self.day_bull, self.day_bear = [], [], []
        self.day_adx14, self.rs63 = [], []
        j = -1
        for bar in bars:
            while j+1 < len(daily) and daily[j+1].utc_key < bar.utc_key:
                j += 1
            ready = j >= 0 and math.isfinite(fast[j]) and math.isfinite(slow[j])
            self.day_ready.append(ready)
            self.day_bull.append(ready and dc[j] > slow[j] and fast[j] > slow[j])
            self.day_bear.append(ready and dc[j] < slow[j] and fast[j] < slow[j])
            self.day_adx14.append(adx[j] if j >= 0 else math.nan)
            k = daily[j].utc_key if j >= 0 else None
            self.rs63.append(rs[k] - btc_rs.get(k, 0.) if k in rs else 0.)


def load_crypto(cut="2026-12-03 23:59", hashes=None):
    """UTC 截点取已收盘 4H 柱。23:59 包含该分钟末，12:00 不含新开柱。"""
    digest = fingerprints(crypto_files())
    if hashes is not None:
        hashes.update(digest)
    limit = min(d.ms(cut) + (59999 if cut.endswith("23:59") else 0),
                d.ms("2026-12-04") - 1)
    bundle = {}
    for key, syms, root, prefix in (("main", cr.CORE6, cr.DATA_CRYPTO_4H, "crypto"),
                                     ("oos", cr.OOS6, cr.DATA_CRYPTO_AUDIT, "oos18")):
        end = min(limit, d.ms("2021-01-01") - 1) if key == "oos" else limit
        raw = {}
        for sym in syms:
            bars = cr.load_crypto_4h_csv(root / f"{prefix}_{sym}_4h.csv")
            raw[sym] = [b for b in bars if b.close_ms <= end]
            if not raw[sym]:
                raise ValueError(f"{key} {sym} 无有效行情")
        btc = raw["BTCUSDT"]
        daily = completed_days(btc, end)
        btc_rs = relative63(daily)
        coins = {s: CoinData(s, bars, completed_days(bars, end), btc_rs) for s, bars in raw.items()}
        bundle["coins_" + key] = {40: coins}
        atr = cr.cr_atr_4h(daily, 14)
        keys = sorted({b.utc_key for b in btc})
        bundle["btc_atrp_" + key] = {k: atr[i-1] / daily[i-1].close if i else math.nan
                                      for i, k in enumerate(keys)}
    bundle["funding_main"] = {
        s: cr.load_funding_csv(cr.DATA_CRYPTO_AUDIT / f"funding_{s}.csv", limit) for s in cr.CORE6}
    return bundle


@dataclass(frozen=True, slots=True)
class Frame:
    snap: chan.FrozenSnapshot
    up: chan.Stroke | None
    down: chan.Stroke | None


def structures(asset, m):
    """只缓存该输入对象的确定性结构，截断重载后不会复用长序列。"""
    delta, (lo, hi) = m.params if m.code == BUY else (0., GOLD)
    key = m.min_bi_delta, delta, lo, hi
    cache = vars(asset).setdefault("_fib_frames", {})
    if key in cache:
        return cache[key]
    engine = chan.ChanFibEngine(m.min_bi_delta, delta=delta, f_lo=lo, f_hi=hi)
    last = {1: None, -1: None}
    out = []
    if hasattr(asset, "b4h"):
        bars = (chan.BarInput(i, b.close_ms, b.open, b.high, b.low, b.close)
                for i, b in enumerate(asset.b4h))
    else:
        bars = (chan.BarInput(i, b["date"], b["open"], b["high"], b["low"], b["close"])
                for i, b in enumerate(asset.bars))
    for bar in bars:
        snap = engine.update(bar, atr14=asset.atr14[bar.idx])
        if snap.finalized_stroke:
            last[snap.finalized_stroke.direction] = snap.finalized_stroke
        out.append(Frame(snap, last[1], last[-1]))
    # 网格切换时只保留最近一组，避免内存随参数数量增长。
    cache.clear()
    cache[key] = tuple(out)
    return cache[key]


@dataclass(frozen=True)
class Order(d.Signal):
    source: str = NATIVE
    structure_id: tuple = ()
    mult: float = 1.
    original_sl: float | None = None
    fixed_qty: bool = False
    maturity: tuple = ()


def tilt(m, o, frame):
    z, b, side = frame.snap.zhongshu, frame.snap.bar, o.d
    if m.code == SCALE:
        w, target = m.params
        return w if (o.eng == "V6") == (target == V6) else 1.
    if m.code == V6 and o.eng == "V6":
        s = frame.up if side == 1 else frame.down
        if s is None or s.high <= s.low:
            return 1.
        price = b.low if side == 1 else b.high
        retrace = side * (s.end.price - price) / (s.high - s.low)
        broken = z and (price < z.zd if side == 1 else price > z.zg)
        gold, mid, deep = m.params
        if broken or retrace > .786:
            return deep
        return gold if m.band[0] <= retrace <= m.band[1] else mid
    if m.code == TILT and o.eng != "V6" and z:
        (hi, far), w = m.params
        ext = side * (b.close - (z.zg if side == 1 else z.zd)) / max(z.zg - z.zd, o.atr)
        return 1. if ext <= hi else (1 + w) / 2 if ext <= far else w
    return 1.


def signal(native, frame, m, *, sym, t, atr, score=0., scale=1., us=False):
    snap = frame.snap
    z = snap.zhongshu
    enabled = m.us if us else m.crypto
    if native:
        o = Order(**vars(native), structure_id=(z.zs_id,) if z else (),
                  maturity=(z.n_strokes, (z.zg - z.zd) / atr) if z and native.eng != "V6" else ())
        if not enabled:
            return o
        if m.code in (SL, FIXED) and z and o.eng != "V6":
            stop = (z.zg if o.d == 1 else z.zd) - o.d * m.params[0] * atr
            if o.d * (stop - o.sl) > 0:
                return replace(o, sl=stop, original_sl=o.sl, fixed_qty=m.code == FIXED)
        return replace(o, mult=tilt(m, o, frame))
    event = snap.three_buy
    if not enabled or m.code != BUY or not event or not atr > 0 or (us and event.direction < 0):
        return None
    side = event.direction
    stop = (min if side == 1 else max)(snap.bar.close - side * 2 * atr,
                                       event.pullback.price - side * .5 * atr)
    return Order(sym, t, side, atr, stop, (0,), score, "A" if us else "DC", scale,
                 source=CHAN, structure_id=(event.zs_id, event.dep_id))


def priority(o):
    return (o.source != NATIVE, -o.score, o.sym if o.eng == "A" else "")


def risk_limit(o, throttle):
    return (.0175 if o.eng == "A" else .0143) * throttle


def budget(o, equity, dynamic_pct, throttle, native_amount, *, reproduce=False):
    """保留基准乘法顺序。实验乘数先作用，再按降档后的百分比封顶。"""
    if not 0 <= o.mult <= 1:
        raise ValueError("实验风险乘数越界")
    cap = risk_limit(o, throttle)
    clipped = dynamic_pct * o.mult > cap
    amount = native_amount * o.mult
    if clipped or not reproduce:
        amount = min(amount, equity * cap)
        while amount / equity > cap:
            amount = math.nextafter(amount, 0.)
    return amount, clipped


def size(o, ent, risk, room, minimum, *, equity=None, throttle=1.):
    dist = o.d * (ent - o.sl)
    if not (ent > 0 and dist > 0 and .5 * o.atr <= dist <= 5 * o.atr):
        return 0.
    denom = o.d * (ent - o.original_sl) if o.fixed_qty else dist
    if denom <= 0:
        return 0.
    amount = min(risk / denom * ent, room)
    if equity is not None:
        cap = risk_limit(o, throttle)
        amount = min(amount, equity * cap / dist * ent)
        while amount >= minimum and amount / ent * dist / equity > cap:
            amount = math.nextafter(amount, 0.)
    return amount if amount >= minimum else 0.


class Journal(d.Journal):
    def __init__(self, trace):
        super().__init__()
        self.signals = []
        self.states = [] if trace else None
        self.interventions = set()
        self.clips = 0
        self.rejected = []
        self.extra_changes = []
        self.core_orders = []

    def finish(self, p, t):
        super().finish(p, t)
        self.lives[-1].update(**p.origin, maturity=p.maturity, guard=p.c_guard_used)
        self.isolate(p)

    def isolate(self, p):
        # 胜者窗口仅保留原生逐柱损益增量，独立记录探索持仓。
        if p.origin["source"] != NATIVE:
            self.extra_changes.append(self.changes.pop())

    def mark_position(self, p, price, t):
        p.mark(price, t, self)
        self.isolate(p)

    def state(self, t, active, cash, peak, latched, core=0., allowed=None):
        if self.states is not None:
            positions = tuple((sym, p.d, p.eng, p.start, p.equity, p.used, p.c_guard_used,
                               tuple(p.origin.items()), tuple(vars(p.tranches[0]).items()))
                              for sym, p in active.items())
            self.states.append((t, cash, peak, latched, core, positions,
                                frozenset(allowed) if allowed is not None else None))


def enter(book, log, o, ent, amount, risk, equity, t, i, fee, clipped, throttle, reduced):
    if o.sym in book:
        raise ValueError("禁止同标的加仓")
    p = d.fill(book, log, o, ent, amount, risk, equity, t, i, d.BASE, fee)
    confirmed = o.time if o.eng == "A" else o.time + d.H4 - 1
    p.origin = dict(source=o.source, structure_id=o.structure_id, signal_time=confirmed, entry_time=t)
    p.maturity = o.maturity
    p.c_guard_used = False
    log.clips += int(clipped)
    log.orders[-1].update(**p.origin, mult=o.mult, equity=equity, throttle=throttle,
                          actual_risk_pct=p.used / equity, sl=o.sl, clipped=clipped)
    if o.source == CHAN or o.original_sl is not None or reduced:
        log.interventions.add((p.sym, t))
    return p


def trail(p, m, frame, atr, i, log):
    if p.eng == "V6" or (p.eng == "A" and i <= p.entry_i) or not math.isfinite(atr):
        return
    x, = p.tranches
    snap = frame.snap
    x.peak = max(x.peak, snap.bar.high) if p.d == 1 else min(x.peak, snap.bar.low)
    guard = chan.TrailGuard(x.trail_mult, p.c_guard_used)
    if m.code == GUARD and (m.us if p.eng == "A" else m.crypto):
        guard = guard.advance(snap, p.d, x.peak, atr, *m.params)
        if guard.c_guard_used:
            log.interventions.add((p.sym, p.start))
            p.c_guard_used = True
            x.trail_mult = guard.trail_mult
    x.cur_sl = guard.next_stop(p.d, x.cur_sl, x.peak, atr,
                                a1_entry_atr=x.atr0 if m.a1 and p.eng == "A" else None)


def result(m, cfg, dates, eqs, latched, log, active, frames, **extra):
    def avg(values):
        return math.fsum(values) / len(values) if values else None
    return d.result(m, cfg, dates, eqs, latched, log, active,
                    avg_risk_mult_theory=avg([o.mult for o in log.signals]),
                    avg_risk_mult_filled=avg([o["mult"] for o in log.orders]),
                    actual_risk_pct_mean=avg([o["actual_risk_pct"] for o in log.orders]),
                    cap_clip_count=log.clips, interventions=len(log.interventions),
                    signals=len(log.signals), fills=len(log.orders), _frames=frames, **extra)


def exit_price(side, x, b):
    """加密入场柱即检查旧止损，止损先于止盈。"""
    if side * (b.open - x.cur_sl) <= 0:
        return "SL_GAP", b.open
    if b.low <= x.cur_sl if side > 0 else b.high >= x.cur_sl:
        return "SL_HIT", x.cur_sl
    if x.tp > 0 and (b.high >= x.tp if side > 0 else b.low <= x.tp):
        return "TP", max(b.open, x.tp) if side > 0 else min(b.open, x.tp)


# 账户时序与浮点运算顺序沿用 run_growth_frontier_cert，实验只在明确的干预点生效。
def us_run(data, pool="Q4_NEW34", m=BASE, *, start=None, end=US_END, cfg=None, trace=False):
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
            native = equity * cfg.risk_pct * risk_mult * scale * tilt
            risk, clipped = budget(o, equity, cfg.risk_pct * risk_mult * scale * tilt,
                                   risk_mult, native, reproduce=reproduce)
            room = min(equity * .50, equity - sat)
            target = size(o, ent, risk, room, 50., equity=None if reproduce and not clipped else equity,
                          throttle=risk_mult)
            if target < 50:
                log.rejected.append((ds, o))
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
            native = d.us_signal(u, i, ds, regimes[ds], sp, d.BASE, None)
            if not native and (i < 200 or not frames[sym][i].snap.three_buy):
                continue
            rs = u.close[i] / u.close[i-63] - 1. - sp if math.isfinite(sp) and u.close[i-63] > 0 else 0.
            o = signal(native, frames[sym][i], m, sym=sym, t=ds, atr=u.atr14[i], score=rs, us=True)
            if o:
                log.signals.append(o)
                pending.append(o)
                last_sig[sym] = di
    return result(m, cfg, dates, eqs, latched, log, active, frames, _idle_frac=idle)


def crypto_run(bundle, m=BASE, *, oos=False, cfg=None, start=None, end=None, trace=False):
    cfg = cfg or crypto_cfg(oos)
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
            if count >= cfg.max_same_dir or (o.eng == "DC" and
                    sum(v.eng == "DC" for v in peers) >= cfg.dc_max_slots):
                continue
            avail = cash * 3. - sum(v.notional for v in active.values())
            if avail <= 50:
                continue
            ent = cd.b4h[i].open
            room = min(cash * .714, avail)
            eff = (cfg.risk_pct * risk_mult * cfg.same_dir_scales[min(count, 2)]
                   * (cfg.dc_risk_mult if o.eng == "DC" else 1.)
                   * (cfg.short_risk_mult if o.d < 0 else 1.) * o.scale)
            risk, clipped = budget(o, cash, eff, risk_mult, cash * eff, reproduce=reproduce)
            amount = size(o, ent, risk, room, 20., equity=None if reproduce and not clipped else cash,
                          throttle=risk_mult)
            if amount:
                reduced = o.mult < 1 and amount < size(o, ent, cash * eff, room, 20.)
                enter(active, log, o, ent, amount, risk, cash, t, i, amount * cfg.fee_side,
                      clipped, risk_mult, reduced)
            else:
                log.rejected.append((t, o))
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
            native = d.crypto_signal(cd, i, None, d.BASE, cfg, btc)
            frame = frames[sym][i]
            if not native and not frame.snap.three_buy:
                continue
            b = cd.b4h[i]
            if b.is_wknd or datetime.fromtimestamp((t + d.H4) / 1000, timezone.utc).weekday() >= 5:
                continue
            scale = cfg.btc_vol_risk_mult if btc.get(b.utc_key, math.nan) > cfg.btc_atr_high_thr else 1.
            score = frame.snap.three_buy.direction * cd.rs63[i] if not native else native.score
            o = signal(native, frame, m, sym=sym, t=t, atr=cd.atr14[i], score=score, scale=scale)
            if o:
                log.signals.append(o)
                last[sym] = i
                pending.append(o)
    return result(m, cfg, list(daily), list(daily.values()), latched, log, active, frames,
                  _free_frac=list(free.values()), _4h_eq=curve, _times=times)


def winner_check(base, candidate):
    """Journal.changes 只保存原生损益，探索来源在独立流水中。"""
    native = [x for x in base["_journal"].lives if x["source"] == NATIVE]
    return d.winner_check({"_journal": d.Journal(lives=native)}, candidate)


def maturity(r):
    groups = defaultdict(list)
    for life in r["_journal"].lives:
        if life["source"] != NATIVE or not life["maturity"] or not life["used"] > 0:
            continue
        n, height = life["maturity"]
        key = ("3" if n == 3 else "4-5" if n <= 5 else ">=6",
               "<1" if height < 1 else "1-2" if height < 2 else ">=2")
        groups[key].append(life["net"] / life["used"])
    return [dict(n_zs=k[0], height=k[1], count=len(v), mean_r=math.fsum(v)/len(v),
                 win_rate=sum(x > 0 for x in v)/len(v)) for k, v in sorted(groups.items())]


def sample_gate(m, counts):
    keys = ((Q4, PIT) if m.us else ()) + ((CORE,) if m.crypto else ())
    return bool(keys) and all(type(counts.get(k)) is int and counts[k] >= 20 for k in keys)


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
    formal = m.code != BUY and m in [paired(x, baseline) for x in EXPERIMENTS]
    g6 = formal and complete and votes >= math.ceil(2 * len(expected) / 3)
    enough = sample_gate(m, counts)
    gates = [g1, g2, g3, g4, g5, g6]
    return dict(gates=gates, votes=votes, eligible=baseline == BASE_A1 and enough and all(gates),
                status="证据不足" if not enough else "待压测" if formal and baseline == BASE_A1
                else "仅对照", go=False)


WINDOWS = {Q4: ("2017-01-03", US_END), CRASH: ("2017-01-03", US_END),
           LEGACY: ("2000-01-03", US_END), PIT: ("2000-01-03", US_END),
           CORE: ("2021-01-01", CR_END), OOS: ("2018-01-01", "2020-12-31")}
JOINT_WINDOWS = {k: ("2021-01-04" if k in g.SHORT else "2018-01-02", CR_END)
                 for k in g.SHORT + g.LONG}


def check_exact(r, ref_run):
    for k in ("_dates", "_eq", "trips", "trades", "_idle_frac", "_free_frac", "_4h_eq", "rebal_count"):
        if k in ref_run and r[k] != ref_run[k]:
            raise AssertionError(f"基线复现失败 {k}")
    if not r["_dates"]:
        raise AssertionError("基线样本为空")


def describe(r):
    fields = ("cagr_pct", "maxdd_pct", "trades", "trips", "signals", "fills", "interventions",
              "avg_risk_mult_theory", "avg_risk_mult_filled", "cap_clip_count", "actual_risk_pct_mean")
    return dict(start=r["_dates"][0], end=r["_dates"][-1], days=len(r["_dates"]),
                **{k: r[k] for k in fields if k in r})


class Study:
    def __init__(self):
        self.hashes = {}
        self.data = load_us(hashes=self.hashes)
        self.bundle = load_crypto(hashes=self.hashes)

    def leg(self, name, m):
        if name in ref.US_POOLS:
            return us_run(self.data, name, m)
        if name not in (CORE, OOS):
            raise ValueError("未注册单腿")
        return crypto_run(self.bundle, m, oos=name == OOS)

    def reference_us(self, pool, m, start=None, end=US_END):
        q = self.data["QQQUSDT"]
        args = (ref.make_us_pools(self.data)[pool], q, *cr.build_clean_us_macro(q, self.data["VIX"]),
                cr.build_clean_spy_r63(self.data["SPYUSDT"]), us_cfg(pool == PIT),
                start or ref.US_START[pool], end)
        return ref.run_us_a1_h1(*args, a1_cap_mult=1.5) if m.a1 else cr.run_clean_us(*args)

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

    def case(self, exp, baseline):
        """单项完整回放接口，含各自独立起跑的邻点、摩擦与不受影响市场。"""
        m = paired(exp, baseline)
        a, b = ({k: self.leg(k, x) for k in WINDOWS} for x in (baseline, m))
        bench = {k: self.joint(baseline, k) for k in JOINT_WINDOWS}
        trial = {k: self.joint(m, k) for k in JOINT_WINDOWS}
        costs, changed = self.friction(baseline), self.friction(m)
        neighbors = {p: {k: d.difference(bench[k], self.joint(p, k)) for k in g.SHORT}
                     for p in grid(m) if p != m} if m.code in PARAMS else {}
        wins = {k: winner_check(a[k], b[k]) for k in WINDOWS}
        inputs = dict(baseline=baseline, neighbors=neighbors,
                      counts={k: r["interventions"] for k, r in b.items()},
                      legs={k: d.difference(a[k], b[k]) for k in WINDOWS},
                      joints={k: d.difference(bench[k], trial[k]) for k in JOINT_WINDOWS},
                      unchanged={market: max(d.max_error(a[k], b[k]) for k in keys)
                                 for market, keys in (("us", ref.US_POOLS), ("crypto", (CORE, OOS)))},
                      winners={k: w["loss"] for k, w in wins.items()},
                      friction={k: d.difference(costs[k], r) for k, r in changed.items()})
        return dict(inputs=inputs, winners=wins, legs={k: describe(r) for k, r in b.items()},
                    attack=redlines(m, **inputs), defense=redlines(m, defensive=True, **inputs))

    def baseline(self, m):
        rows = {}
        for k in WINDOWS:
            r = self.leg(k, m)
            if k in ref.US_POOLS:
                reference = self.reference_us(k, m)
            else:
                key = "main" if k == CORE else "oos"
                reference = cr.run_clean_crypto(
                    self.bundle["coins_" + key], self.bundle["btc_atrp_" + key],
                    self.bundle["funding_main"] if k == CORE else {}, d.ms(WINDOWS[k][0]),
                    d.ms("2026-12-04" if k == CORE else "2021-01-01"), crypto_cfg(k == OOS))
            check_exact(r, reference)
            rows[k] = describe(r)
        for k in JOINT_WINDOWS:
            rows[k] = describe(self.joint(m, k, check=True))
        return rows

    def generate(self):
        # 阶段缓存只覆盖双基线和样本门禁市场的中心干预，不输出正式全矩阵。
        bases, coverage = {}, {}
        for baseline in BASELINES:
            bases[baseline.code] = self.baseline(baseline)
            for x in EXPERIMENTS:
                m = paired(x, baseline)
                keys = ((Q4, PIT) if m.us else ()) + ((CORE,) if m.crypto else ())
                rows = {k: describe(self.leg(k, m)) for k in keys}
                coverage[case_id(m)] = dict(rows=rows, enough=sample_gate(
                    m, {k: r["interventions"] for k, r in rows.items()}))
        return dict(stage=2, fingerprints=self.hashes, baselines=bases, coverage=coverage)


def case_id(m):
    return "/".join(("BASE_A1" if m.a1 else "BASE", m.code, m.side))


CACHE = Path(__file__).parent / "__pycache__" / "fib_chan_p2.json"


def canonical(data):
    return json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":"))


def save(data, path=CACHE):
    path.parent.mkdir(exist_ok=True)
    envelope = dict(payload=data, checksum=hashlib.sha256(canonical(data).encode()).hexdigest())
    path.write_text(canonical(envelope), encoding="utf-8")


def verify_cache(path=CACHE):
    """只核验阶段缓存的结构、完整性、数据时效与样本门禁。"""
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("重复字段")
        return obj

    def require(ok):
        if not ok:
            raise ValueError("阶段缓存校验失败")

    def row(r, window, joint=False):
        fields = {"start", "end", "days", "cagr_pct", "maxdd_pct"}
        counters = {"trades", "trips", "signals", "fills", "interventions", "cap_clip_count"}
        rates = {"avg_risk_mult_theory", "avg_risk_mult_filled", "actual_risk_pct_mean"}
        require(set(r) == (fields if joint else fields | counters | rates))
        require((r["start"], r["end"]) == window and type(r["days"]) is int and r["days"] > 0)
        for k in set(r) - {"start", "end"}:
            require(type(r[k]) in (float, int) and math.isfinite(r[k]))
        if not joint:
            require(all(type(r[k]) is int and r[k] >= 0 for k in counters))
            require(r["interventions"] <= r["fills"] <= r["signals"])
            require(all(0 <= r[k] <= 1 for k in rates))

    try:
        doc = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
        require(set(doc) == {"payload", "checksum"})
        data = doc["payload"]
        require(hashlib.sha256(canonical(data).encode()).hexdigest() == doc["checksum"])
        require(set(data) == {"stage", "fingerprints", "baselines", "coverage"} and data["stage"] == 2)
        require(data["fingerprints"] == fingerprints(us_files() + crypto_files()))
        require(set(data["baselines"]) == {m.code for m in BASELINES})
        for rows in data["baselines"].values():
            require(set(rows) == WINDOWS.keys() | JOINT_WINDOWS.keys())
            for k, window in {**WINDOWS, **JOINT_WINDOWS}.items():
                row(rows[k], window, k in JOINT_WINDOWS)
        models = [paired(x, b) for b in BASELINES for x in EXPERIMENTS]
        require(set(data["coverage"]) == {case_id(m) for m in models})
        for m in models:
            case = data["coverage"][case_id(m)]
            require(set(case) == {"rows", "enough"})
            rows = case["rows"]
            require(set(rows) == ({Q4, PIT} if m.us else set()) | ({CORE} if m.crypto else set()))
            for k, r in rows.items():
                row(r, WINDOWS[k])
            require(case["enough"] is sample_gate(m, {k: r["interventions"] for k, r in rows.items()}))
        return data
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("损坏的阶段缓存") from exc


RESULT = Path(__file__).with_name("results_fib_chan_phase1_cert.json")
SAMPLING = dict(runs=5000, seed=20261213, block=30, horizon=1825)
CALENDAR = [(date(2021, 1, 5) + timedelta(days=i)).isoformat() for i in range(2159)]


def require(condition, message):
    if not condition:
        raise ValueError(message)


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


def costs(m):
    return (d.US_STRESS if m.us else ()) + (d.CR_STRESS if m.crypto else ())


def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def curve(r):
    # 联合只需要已独立建账的该窗口余额，不保留交易日志和整段结构缓存。
    return {k: r[k] for k in ("_dates", "_eq", "_idle_frac", "_free_frac") if k in r}


def projection(m, us):
    if us:
        return replace(m, side="us_only") if m.us and m not in BASELINES else (BASE_A1 if m.a1 else BASE)
    return replace(m, side="cr_only", a1=False) if m.crypto and m not in BASELINES else BASE


def stroke_activity(frames, gap):
    """逐次核对 v2.1 必须推进的事件，长时间没有合法分型本身不算死锁。"""
    previous = None
    count = stalled = longest = missed = covered = 0
    last = None
    for frame in frames:
        snap = frame.snap
        f = snap.fractal
        if f is not None:
            active = previous.active_bi if previous else None
            end = active.end if active else previous.anchor if previous else None
            if end is None:
                missed += snap.anchor != f
            else:
                same = f.kind == end.kind
                better = f.price > end.price if f.kind == "TOP" else f.price < end.price
                if better and (same or f.m_idx - end.m_idx >= gap):
                    if same and not active:
                        advanced = snap.anchor == f
                    else:
                        advanced = snap.active_bi is not None and snap.active_bi.end == f
                        if active and not same:
                            advanced = advanced and snap.finalized_stroke is not None
                    missed += not advanced
        if snap.finalized_stroke is None:
            stalled += 1
            longest = max(longest, stalled)
        else:
            count += 1
            stalled = 0
            last = snap.bar.timestamp
        covered += snap.zhongshu is not None
        previous = snap
    return dict(bars=len(frames), strokes=count, last_finalize=last, max_stall=longest,
                trailing_stall=stalled, missed_transitions=missed, zone_bars=covered,
                deadlocked=missed > 0)


def liveness(study):
    """覆盖结构引擎实际接收的全部原始柱，包括建账前预热和末尾未终结段。"""
    pools = ref.make_us_pools(study.data)
    groups = {k: {u.symbol: u for u in pools[k]} for k in (Q4, PIT)}
    groups.update({CORE: study.bundle["coins_main"][40], OOS: study.bundle["coins_oos"][40]})
    rows = {}
    for gap in (4, 3):
        model = replace(BASE, min_bi_delta=gap)
        for pool, assets in groups.items():
            details = {sym: stroke_activity(structures(asset, model), gap)
                       for sym, asset in assets.items()}
            counts = [r["strokes"] for r in details.values()]
            dead = sum(r["deadlocked"] for r in details.values())
            require(not dead and counts and min(counts) > 0, f"{pool} 间距 {gap} 成笔活性异常")
            rows[f"{pool}/{gap}"] = dict(symbols=len(details), median_strokes=median(counts),
                                         min_strokes=min(counts), deadlocks=dead,
                                         max_stall=max(r["max_stall"] for r in details.values()),
                                         details=details)
    return rows


def harvest(study):
    """按市场复用完全相同的输入。每个起跑日、费用和原始风控开关分别建账。"""
    activity = liveness(study)
    print("成笔活性检查通过，四池新老笔均无死锁", flush=True)
    official = {k: study.leg(k, BASE_A1) for k in WINDOWS}
    ranking = {k: [[x["sym"], x["d"], x["eng"], x["start"], x["end"], x["net"], x["equity"]]
                   for x in r["_journal"].lives if x["source"] == NATIVE]
               for k, r in official.items()}
    caches = {}

    def cached(key, fn):
        if key not in caches:
            caches[key] = fn()
        return caches[key]

    def market(m, us):
        keys = ref.US_POOLS if us else (CORE, OOS)
        legs, wins, crypto = {}, {}, {}
        for k in keys:
            r = study.leg(k, m)
            legs[k] = dict(describe(r), curve_hash=digest([r["_dates"], r["_eq"], r.get("_4h_eq")]))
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
        reference = study.baseline(base)
        row = collect(base, True)
        for key, values in reference.items():
            actual = (row["legs"] if key in WINDOWS else row["joints"])[key]
            require(all(actual[k] == v for k, v in values.items()), "独立建账复现失败")
        bases[base.code] = row
        print(base.code, "六单腿与四联合复现误差 0.0", flush=True)

    def sequence(item):
        m = item[1]
        return m.min_bi_delta, m.code == BUY, m.params if m.code == BUY else ()

    rows = {}
    for i, (key, model, role) in enumerate(sorted(matrix(), key=sequence), 1):
        rows[key] = dict(model=asdict(model), role=role, **collect(model, role == "center"))
        if i % 20 == 0:
            print("已完成回放", i, flush=True)
    return dict(baselines=bases, trials=rows, native=ranking,
                maturity={k: maturity(r) for k, r in official.items()},
                sampling=SAMPLING, calendar=CALENDAR, fingerprints=study.hashes, liveness=activity)


def validate_row(r, bounds, kind):
    joint = kind == "joints"
    fields = {"start", "end", "days", "cagr_pct", "maxdd_pct"}
    counters = {"trades", "trips", "signals", "fills", "interventions", "cap_clip_count"}
    rates = {"avg_risk_mult_theory", "avg_risk_mult_filled", "actual_risk_pct_mean"}
    if not joint:
        fields.update(counters | rates)
    if kind == "legs":
        fields.add("curve_hash")
        require(len(r["curve_hash"]) == 64 and int(r["curve_hash"], 16) >= 0, "净值指纹错误")
    require(set(r) == fields and (r["start"], r["end"]) == bounds, "回放字段或窗口错误")
    for k in fields - {"start", "end", "curve_hash"}:
        require(type(r[k]) in (int, float) and math.isfinite(r[k]), "指标异常")
    require(type(r["days"]) is int and r["days"] > 0 and 0 <= r["maxdd_pct"] <= 100, "日历或回撤错误")
    if not joint:
        require(all(type(r[k]) is int and r[k] >= 0 for k in counters), "计数异常")
        require(r["interventions"] <= r["fills"] <= r["signals"] and
                r["trades"] <= r["fills"] and r["cap_clip_count"] <= r["fills"]
                and all(0 <= r[k] <= 1 for k in rates), "风险统计错误")


def validate_inputs(data):
    require(set(data) == {"baselines", "trials", "native", "maturity", "sampling", "calendar",
                          "fingerprints", "liveness"}, "证据字段错误")
    require(data["fingerprints"] == fingerprints(us_files() + crypto_files()), "原始数据指纹已变")
    require(canonical(data["liveness"]) == canonical(liveness(Study())), "成笔活性重算不符")
    require(data["calendar"] == CALENDAR and data["sampling"] == SAMPLING, "抽样参数错误")
    require(set(data["baselines"]) == {b.code for b in BASELINES}, "双基线缺失")
    require(set(data["native"]) == set(data["maturity"]) == set(WINDOWS), "原生交易数据缺失")
    for k, trades in data["native"].items():
        require(len(trades) == data["baselines"]["BASE_A1"]["legs"][k]["trades"] > 0,
                "基线交易数错误")
        seen = set()
        for sym, side, eng, start, end, net, equity in trades:
            require((sym, start) not in seen and side in (1, -1) and start <= end and equity > 0
                    and eng in (("A",) if k in ref.US_POOLS else ("DC", "V6")), "原生窗口异常")
            seen.add((sym, start))
        groups = set()
        for group in data["maturity"][k]:
            key = group["n_zs"], group["height"]
            require(set(group) == {"n_zs", "height", "count", "mean_r", "win_rate"}
                    and key not in groups and group["count"] > 0 and 0 <= group["win_rate"] <= 1,
                    "中枢分档错误")
            groups.add(key)
    expected = list(matrix())
    require(len(expected) == len(data["trials"]) and set(data["trials"]) ==
            {k for k, _, _ in expected}, "实验缺项或重复")
    for key, m, role in [(b.code, b, "baseline") for b in BASELINES] + expected:
        row = data["baselines"][key] if role == "baseline" else data["trials"][key]
        fields = {"legs", "joints"}
        if role != "baseline":
            fields.update(("model", "role"))
            require(row["role"] == role and canonical(row["model"]) == canonical(asdict(m)),
                    "模型参数或角色不匹配")
        if role in ("center", "baseline"):
            fields.update(("returns", "winners", "friction"))
            require(set(row["returns"]) == set(g.SHORT) and set(row["winners"]) == set(WINDOWS),
                    "缺失压测或赢家输入")
            require(set(row["friction"]) == set(costs(m)), "摩擦组不完整")
            for k, r in row["friction"].items():
                pool = g.POOLS[k.split("_")[0]] if k in d.US_STRESS else CORE
                validate_row(r, WINDOWS[pool], "friction")
            for pairs in row["returns"].values():
                require(len(pairs) == len(CALENDAR) and all(len(x) == 2 and all(
                    type(v) in (int, float) and v > -1 for v in x) for x in pairs), "抽样收益无效")
        require(set(row) == fields, "回放缺项")
        for name, windows in (("legs", WINDOWS), ("joints", JOINT_WINDOWS)):
            require(set(row[name]) == set(windows), "缺失回放窗口")
            for k, bounds in windows.items():
                validate_row(row[name][k], bounds, name)


def winner_loss(trades, normalized):
    """从主基线的原生交易重新排序，按排名配对窗口损益。"""
    n = max(1, math.ceil(.05 * len(trades)))
    gains = sorted((x[-2] / x[-1] for x in trades), reverse=True)[:n]
    require(len(normalized) == len(gains) == n and math.fsum(gains) > 0, "赢家窗口缺失")
    base, other = math.fsum(gains), math.fsum(normalized)
    return dict(k=n, base=base, candidate=other, loss=1 - other / base)


def increments(base, trial):
    return {k: dict(cagr=v["cagr_pct"] - base[k]["cagr_pct"],
                    mdd=v["maxdd_pct"] - base[k]["maxdd_pct"],
                    trips=v.get("trips", 0) - base[k].get("trips", 0)) for k, v in trial.items()}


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


def derive(data):
    """仅使用原始回放证据，独立重建配对路径、差值、票数和裁决。"""
    validate_inputs(data)
    indices = d.block_indices(len(CALENDAR), **SAMPLING)
    paths = {}
    def simulate(returns):
        key = digest(returns)
        if key not in paths:
            paths[key] = d.simulate_paths(returns, indices)
        return paths[key]

    deltas, verdicts = {}, {}
    for key, m, role in matrix():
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
            status = ("证据不足" if not enough else "仅对照" if baseline != BASE_A1 or m.code == BUY
                      else "Go" if attack["go"] or defense["go"] else "No-Go")
            verdicts[key] = dict(attack=attack, defense=defense, enough=enough, status=status,
                                 winners=stats["winners"], stress=stats["stress"], unchanged=unchanged)
    return dict(indices_sha256=hashlib.sha256(indices.tobytes()).hexdigest(),
                deltas=deltas, verdicts=verdicts)


def verify(path=RESULT):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "重复字段")
        return obj
    try:
        doc = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
        require(set(doc) == {"stage", "inputs", "inputs_sha256", "results"} and doc["stage"] == 3,
                "认证文件结构错误")
        require(digest(doc["inputs"]) == doc["inputs_sha256"], "回放证据已损坏")
        require(canonical(derive(doc["inputs"])) == canonical(doc["results"]), "独立重算不符")
        return doc
    except (KeyError, TypeError, AttributeError, OverflowError, IndexError) as exc:
        raise ValueError("认证文件损坏") from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    if parser.parse_args().verify:
        doc = verify()
        print("独立复核通过")
    else:
        data = harvest(Study())
        print("回放完成，开始共享索引耦合压测", flush=True)
        doc = dict(stage=3, inputs=data, inputs_sha256=digest(data), results=derive(data))
        RESULT.write_text(canonical(doc) + "\n", encoding="utf-8")
        print("全量生成完成")
    results = doc["results"]
    print("模型配对", len(results["deltas"]), "中心", len(results["verdicts"]),
          "每池路径", SAMPLING["runs"], "输入指纹", len(doc["inputs"]["fingerprints"]))
    for exp in EXPERIMENTS:
        key = case_id(paired(exp, BASE_A1))
        print(key, results["verdicts"][key]["status"])


if __name__ == "__main__":
    main()
