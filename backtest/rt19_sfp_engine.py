"""RT19 加密低 ADX 互补回放、六门禁与原生交易只读归因。"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from itertools import product
from types import SimpleNamespace

import numpy as np

if __package__:
    from . import chan_complement_engine as e, chan_complement_gates as gates
    from . import fetch_crypto_sfp_5m_windows as data, rt19_sfp_detector as sfp
else:
    import chan_complement_engine as e
    import chan_complement_gates as gates
    import fetch_crypto_sfp_5m_windows as data
    import rt19_sfp_detector as sfp

prev, d, require = e.prev, e.d, e.require
CORE, OOS, NATIVE = e.CORE, e.OOS, e.NATIVE
SOURCE = "RT19_SFP_COMP"
ROUTE = "RT19_CR_SFP_ADX"


@dataclass(frozen=True)
class SfpParams:
    pivot_len: int = 5
    r_sfp: float = .0075
    vol_mult: float = .10
    tp_r: float = 1.50
    max_hold_4h: int = 12
    sl_buf: float = .25
    cap_comp: int = 1
    tp_mode: str = "FIXED_R"
    vol_mode: str = "TAKER"


CENTER = SfpParams()
GRID = tuple(SfpParams(r_sfp=r, vol_mult=v, tp_r=t)
             for r, v, t in product((.005, .0075), (0., .1, .2), (1.25, 1.5, 2.)))
NEIGHBORS = tuple(p for p in GRID if p != CENTER)
ABLATIONS = tuple(replace(CENTER, **{field: value}) for field, values in (
    ("max_hold_4h", (8, 16)), ("sl_buf", (.15, .40)), ("cap_comp", (2,)),
    ("tp_mode", ("OPPOSITE_PIVOT",)), ("pivot_len", (4, 6)),
    ("vol_mode", ("SIGNED_VOL", "CAUSAL_PCT_RANK"))) for value in values)


def matrix():
    for base in e.BASELINES:
        yield base, CENTER, "center"
        for point in NEIGHBORS:
            yield base, point, "neighbor"
        for point in ABLATIONS:
            yield base, point, "ablation"


def judge_sfp(params=CENTER, *, joints, legs, unchanged, blind, friction, winners,
              counts, neighbors, paths, baseline=e.BASE_A1):
    """邻点按完整参数对象配对，缺失、重复、消融混入均不能签发。"""
    require(params == CENTER and baseline == e.BASE_A1, "仅正式中心和主基准可签发")
    pairs = list(neighbors.items() if hasattr(neighbors, "items") else neighbors)
    complete = (len(pairs) == 17 and {k for k, _ in pairs} == set(NEIGHBORS)
                and all(gates.finite(row.get(k)) for _, row in pairs for k in gates.SHORT))
    votes = sum(all(row[k] > 0 for k in gates.SHORT) for _, row in pairs) if complete else 0
    # 只向通用门禁声明受影响的腿，不使用旧路线的参数或邻域。
    scope = SimpleNamespace(a=None, b=params, c=None)
    tests = {
        "1": gates.joint_gate(joints),
        "2": gates.long_gate(scope, legs, unchanged, blind, {}),
        "3": all(gates.valid_delta(friction.get(k, {})) and friction[k]["calmar"] > 0
                 and gates.finite(friction[k].get("trips")) and friction[k]["trips"] <= 0
                 for k in d.CR_STRESS),
        "4": all(gates.finite(winners.get(k)) and winners[k] <= .05 for k in e.WINDOWS),
        "5": gates.sample_gate(scope, {"b": counts}) and complete and votes >= 12,
        "6": all(gates.path_gate(paths.get(k, {})) for k in gates.SHORT),
    }
    return dict(gates=tests, passed=all(tests.values()), votes=votes, needed=12,
                neighbor_count=len(pairs), complete=complete)


SKIPS = {"reconcile_anomalies": "anomaly_skipped_count",
         "short_bar_quarantined": "short_bar_skipped_count",
         "partial_5m_quarantined": "partial_5m_skipped_count"}


@dataclass
class Prepared:
    market: str
    pivot_len: int
    events: dict
    skips: dict
    history: sfp.VolumeHistory


def load_windows(market, *, cutoff=None):
    """正式数据入口只接受完整认证目录。截断回放只把已收盘窗口传入检测器。"""
    manifest = data.verify()
    windows = {}
    for name, meta in manifest["files"].items():
        if meta["market"] == market:
            for ts, rows in data.iter_windows(data.OUT_DIR / name):
                if cutoff is None or ts + sfp.H4 - 1 <= cutoff:
                    windows[meta["symbol"], ts] = rows
    return windows, manifest


def prepare(coins, market, pivot_len, windows, manifest):
    """按时间计算原始事件证据，独立于 ADX、冷却、持仓和网格门槛。"""
    pool = next(p for p in data.POOLS if p.market == market)
    isolated = {(r["symbol"], r["bar_4h_ms"]): counter
                for field, counter in SKIPS.items() for r in manifest[field] if r["market"] == market}
    counts = dict.fromkeys(SKIPS.values(), 0)
    history, events = sfp.VolumeHistory(), {}
    for sym, cd in coins.items():
        for event in sfp.detect_sfp(cd.b4h, pivot_len):
            b = cd.b4h[event.idx]
            if not pool.start <= b.open_ms < pool.end:
                continue
            key = sym, b.open_ms
            reason = isolated.get(key)
            volume = None
            if reason:
                counts[reason] += 1
            else:
                require(key in windows, f"缺失 5m 候选 {key}")
                volume = history.evaluate(market, sym, cd.b4h, event, windows[key],
                                          anomaly_quarantined=False)
            events[key] = (event, volume, reason)
    return Prepared(market, pivot_len, events, counts, history)


@dataclass(frozen=True)
class Order(e.Order):
    opposite_level: float | None = None
    level: float | None = None
    volume: sfp.VolumeEvidence | None = None


def low_adx(cd, i):
    value = cd.day_adx14[i]
    return math.isfinite(value) and value < 25. and not cd.b4h[i].is_wknd


def comp_signal(cd, i, evidence, params, btc, cfg):
    if not evidence or not low_adx(cd, i):
        return None
    event, volume, reason = evidence
    if reason or not event.direction or not volume or not volume.accepts(params.vol_mode, params.vol_mult):
        return None
    b, atr, side = cd.b4h[i], cd.atr14[i], event.direction
    if not math.isfinite(atr) or atr <= 0:
        return None
    sl = (b.low if side > 0 else b.high) - side * params.sl_buf * atr
    scale = cfg.btc_vol_risk_mult if btc.get(b.utc_key, math.nan) > cfg.btc_atr_high_thr else 1.
    return Order(cd.sym, b.open_ms, side, atr, sl, (0,), 0., "SFP", scale, source=SOURCE,
                 confirmed_at=b.close_ms, blind="ADX_LT_25", branch="SFP",
                 opposite_level=event.opposite_level, level=event.target, volume=volume)


def queue_crypto(log, active, coins, prepared, params, cfg, btc, t):
    candidates = []
    for sym, cd in coins.items():
        i = cd.idx4h.get(t)
        p = active.get(sym)
        if i is None or (p and p.source == NATIVE):
            continue
        if i - log.last_native.get(sym, -4) >= 4:
            native = d.crypto_signal(cd, i, None, d.BASE, cfg, btc)
            if native:
                o = Order(**vars(native), confirmed_at=cd.b4h[i].close_ms)
                if p:
                    log.conflict(t, o, "symbol")
                else:
                    log.queue(o, log.pending, log.last_native, i)
                continue
        if params and not p and i - log.last_comp.get(sym, -4) >= 4:
            candidates.append((sym, i))
    for sym, i in sorted(candidates):
        e.enqueue(log, comp_signal(coins[sym], i, prepared.events.get((sym, t)), params, btc, cfg))


def target_price(o, entry, params):
    sd = o.d * (entry - o.sl)
    if (params.tp_mode == "OPPOSITE_PIVOT" and o.opposite_level is not None
            and o.d * (o.opposite_level - entry) >= .5 * sd):
        return o.opposite_level
    return entry + o.d * params.tp_r * sd


def match_crypto(log, active, coins, t, cash, risk_mult, params, cfg):
    def priority(o):
        return (1, o.sym) if o.source == SOURCE else (0, -o.score)

    for o in sorted(log.pending, key=priority):
        cd = coins[o.sym]
        i = cd.idx4h.get(t)
        comp = o.source == SOURCE
        if i is None or t != o.time + d.H4 or o.sym in active:
            log.rejected.append((t, o, "symbol" if o.sym in active else "missing_next"))
            continue
        if comp and (i < 1 or cd.b4h[i-1].open_ms != o.time or not low_adx(cd, i-1)
                     or not low_adx(cd, i)):
            log.rejected.append((t, o, "adx_or_weekend"))
            continue
        peers = list(active.values())
        extras = [p for p in peers if p.source == SOURCE]
        if comp and len(extras) >= params.cap_comp:
            log.rejected.append((t, o, "cap_comp"))
            continue
        count = sum(p.d == o.d for p in peers)
        if not comp and o.eng == "DC" and sum(p.eng == "DC" for p in peers) >= cfg.dc_max_slots:
            continue
        avail = cash * 3. - sum(p.notional for p in peers)
        ent = cd.b4h[i].open
        if comp:
            eff = params.r_sfp * o.scale * (cfg.short_risk_mult if o.d < 0 else 1.) * risk_mult
        else:
            eff = (cfg.risk_pct * risk_mult * cfg.same_dir_scales[min(count, 2)]
                   * (cfg.dc_risk_mult if o.eng == "DC" else 1.)
                   * (cfg.short_risk_mult if o.d < 0 else 1.) * o.scale)
        risk, clipped = prev.budget(o, cash, eff, risk_mult, cash * eff, reproduce=params is None)

        def sized(room):
            if room <= 50:
                return 0.
            return prev.size(o, ent, risk, min(cash * .714, room), 20.,
                             equity=cash if params or clipped else None, throttle=risk_mult)

        full = len(peers) >= 3 or (not comp and count >= cfg.max_same_dir)
        amount = 0. if full else sized(avail)
        if not comp and extras and count - sum(p.d == o.d for p in extras) < cfg.max_same_dir:
            planned = sized(avail + sum(p.notional for p in extras))
            if planned > amount:
                log.conflict(t, o, "slots" if full else "leverage", planned, amount)
        if not amount:
            reason = "slots" if full else "leverage" if avail <= 50 else prev.reject(o, ent)
            log.rejected.append((t, o, reason))
            continue
        p = e.enter(active, log, o, ent, amount, risk, cash, t, i, amount * cfg.fee_side,
                    clipped, risk_mult, False)
        if comp:
            x, = p.tranches
            x.tp, x.trail_mult = target_price(o, ent, params), 0.
            p.hold_bars = 0
            p.origin.update(init_sl=o.sl, fill_sd=o.d * (ent - o.sl), tp_price=x.tp,
                            max_hold_bars=params.max_hold_4h, opposite_level=o.opposite_level,
                            level=o.level, volume=o.volume)
            log.orders[-1].update(p.origin)
            log.interventions.add((o.sym, t))
            log.last_comp[o.sym] = i
        used = sum(p.notional for p in active.values())
        require(amount <= .714 * cash and used <= 3. * cash and len(active) <= 3, "加密容量越界")
        if log.states is not None:
            log.open_audit.append((t, cash, amount, used, len(active), len(extras) + int(comp)))
    log.pending.clear()


def sfp_exit(p, b):
    p.hold_bars += 1
    hit = prev.exit_price(p.d, p.tranches[0], b)
    if hit:
        return hit
    if p.hold_bars == p.origin["max_hold_bars"]:
        return "TIME_STOP", b.close


def crypto_run(bundle, params=None, *, oos=False, cfg=None, start=None, end=None,
               trace=False, prepared=None, baseline=e.BASE_A1):
    """params 为空时逐柱复现原生基准。互补持仓单独盯市、计费、到期。"""
    require(baseline in e.BASELINES, "未知基准")
    cfg = cfg or d.crypto_cfg(oos)
    key, market = ("oos", OOS) if oos else ("main", CORE)
    coins = {s: c for s, c in bundle["coins_" + key][40].items() if s not in cfg.exclude_symbols}
    btc = bundle["btc_atrp_" + key]
    rates = {} if oos else bundle["funding_main"]
    start = d.ms(start or ("2018-01-01" if oos else "2021-01-01"))
    end = d.ms(end or ("2021-01-01" if oos else "2026-12-04"))
    if params:
        if prepared is None:
            prepared = prepare(coins, market, params.pivot_len, *load_windows(market))
        require((prepared.market, prepared.pivot_len) == (market, params.pivot_len), "事件池不匹配")
    times = sorted({b.open_ms for cd in coins.values() for b in cd.b4h if start <= b.open_ms < end})
    cash = peak = 10000.
    active, daily, free, curve = {}, {}, {}, []
    log = e.Journal(trace, cfg, rates)
    latched = False
    for t in times:
        mtm = cash
        for sym, p in active.items():
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is not None:
                mtm += p.d * p.qty * (cd.b4h[i].open - p.entry)
            elif p.source == SOURCE:
                mtm += p.d * p.qty * (p.last_close - p.entry)
            if p.source == SOURCE:
                mtm -= p.entry_fee + d.funding(rates.get(sym), p.start, t, p.d, p.notional,
                                               cfg.synthetic_8h_fund_rate)
        risk_mult = 1.
        if cfg.dd_throttle and not latched:
            dd = (peak - mtm) / peak
            risk_mult = cfg.m2 if dd >= cfg.d2 else (cfg.m1 if dd >= cfg.d1 else 1.)
        if not latched:
            match_crypto(log, active, coins, t, cash, risk_mult, params, cfg)

        for sym, p in list(active.items()):
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is None:
                continue
            b = cd.b4h[i]
            x, = p.tranches
            hit = sfp_exit(p, b) if p.source == SOURCE else prev.exit_price(p.d, x, b)
            if hit:
                tag, price = hit
                gap = tag == "SL_GAP" or (tag == "TP" and p.d * (b.open - x.tp) >= 0)
                exit_ms = b.open_ms if p.source == SOURCE and gap else b.close_ms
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
                price = p.last_close if p.source == SOURCE else p.entry
                stamp = t + d.H4 - 1
            if i is not None or p.source == SOURCE:
                eq += p.d * p.qty * (price - p.entry)
                notional += p.qty * price
            cost = log.mark_position(p, price, stamp)
            if p.source == SOURCE:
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
            if i is not None and p.source == NATIVE and p.eng == "DC":
                frame = SimpleNamespace(snap=SimpleNamespace(bar=cd.b4h[i]))
                prev.trail(p, baseline, frame, cd.atr14[i], i, log)
        if not latched:
            queue_crypto(log, active, coins, prepared, params, cfg, btc, t)
        log.snapshot(t, active, cash, peak, latched)
    model = SimpleNamespace(code=ROUTE if params else baseline.code, b=params)
    return e.finish(model, cfg, list(daily), list(daily.values()), latched, log, active, {},
                    _free_frac=list(free.values()), _4h_eq=curve, _times=times,
                    leverage_basis=e.LEVERAGE_BASIS, comp_fills=len(log.interventions),
                    **(prepared.skips if params else dict.fromkeys(SKIPS.values(), 0)))


LOOKBACKS = (1, 3, 6)
LABELS = ("FAILED_SAME", "SFP_SAME", "SFP_OPPOSITE", "NONE")


def classify(states, i, side, k):
    """失效看击穿方向，未失效的 SFP 看原插针方向。宽度只用于展示。"""
    require(k in LOOKBACKS and side in (-1, 1), "归因参数非法")
    start = max(0, i-k+1)
    if any(z.failure_direction == side for state in states[start:i+1] for z in state.failed):
        return LABELS[0]
    for zone in reversed(states[i].active):
        if zone.event.idx >= start:
            return LABELS[1] if zone.event.direction == side else LABELS[2]
    return LABELS[3]


def permutation(group, no_event):
    """双侧置换检验，保留两组样本数，统计量使用未舍入的平均 R 差。"""
    if not len(group) or not len(no_event) or not np.ptp(group) or not np.ptp(no_event):
        return None
    n = len(group)
    values = np.asarray([*group, *no_event], dtype=float)
    require(np.isfinite(values).all(), "归因 R 非有限")
    diff = float(np.mean(group) - np.mean(no_event))
    rng = np.random.default_rng(20261227)
    hits = 0
    for _ in range(5000):
        shuffled = rng.permutation(values)
        hits += int(abs(shuffled[:n].mean() - shuffled[n:].mean()) >= abs(diff))
    return dict(mean_r_diff=diff, runs=5000, seed=20261227, p_value=(1+hits)/5001)


def price_states(asset):
    """加密取真实收盘毫秒，美股取日线日期。两者都不使用 5m 量能过滤。"""
    if hasattr(asset, "b4h"):
        bars = asset.b4h
        times = [b.close_ms for b in bars]
    else:
        bars = [SimpleNamespace(**row) for row in asset.bars]
        times = [b.date for b in bars]
    return dict(zip(times, range(len(bars)), strict=True)), list(sfp.rejection_zones(bars, 5, asset.atr14))


def attribution(pool, run, assets, official):
    """传入同池 BASE_A1 账户，按其全部原生已平仓单的归一损益固定前 5%。"""
    require(pool in e.WINDOWS and official["code"] == e.BASE_A1.code, "归因须指定主基准")
    eng = "DC" if pool in (CORE, OOS) else "A"
    base = [x for x in official["_journal"].lives if x["source"] == NATIVE]
    ranked = sorted(base, key=lambda x: x["net"]/x["equity"], reverse=True)

    def key(x):
        return x["sym"], x["eng"], x["d"], x["signal_time"], x["entry_time"]

    winners = {key(x) for x in ranked[:math.ceil(.05*len(base))]}
    log = run["_journal"]
    closed = {key(x): x for x in log.lives}
    by_symbol = {}
    for order in log.orders:
        if order["source"] == NATIVE and order["eng"] == eng:
            by_symbol.setdefault(order["sym"], []).append(order)
    rows = []
    for sym, orders in by_symbol.items():
        index, states = price_states(assets[sym])
        for order in orders:
            t = order["signal_time"]
            i = index[t]
            life = closed.get(key(order))
            value = None
            if life is not None:
                require(order["used"] > 0, "初始止损风险非法")
                value = life["net"] / order["used"]
            rows.append(dict(sym=sym, signal_time=t, entry_time=order["entry_time"], d=order["d"],
                             r=value, top5=key(order) in winners,
                             labels={str(k): classify(states, i, order["d"], k) for k in LOOKBACKS}))
    summary = {}
    for k in map(str, LOOKBACKS):
        groups = {}
        reference = [x["r"] for x in rows if x["labels"][k] == "NONE" and x["r"] is not None]
        for label in LABELS:
            selected = [x for x in rows if x["labels"][k] == label]
            values = [x["r"] for x in selected if x["r"] is not None]
            groups[label] = dict(closed=len(values), open=len(selected)-len(values),
                                 top5=sum(x["top5"] for x in selected),
                                 mean_r=math.fsum(values)/len(values) if values else None,
                                 permutation=None if label == "NONE" else permutation(values, reference))
        summary[k] = groups
    return dict(pool=pool, eng=eng, rows=rows, groups=summary, winner_population=len(base),
                winner_count=len(winners), open_count=sum(x["r"] is None for x in rows))
