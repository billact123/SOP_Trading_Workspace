"""C2 第二阶段 A。只读冻结数据，独立账户、双核收益及逐币净额账本。"""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
import math
import platform

import numpy as np

if __package__:
    from . import run_dir_c_crypto_pit_expansion as c
else:
    import run_dir_c_crypto_pit_expansion as c

g, d, cr = c.g, c.d, c.cr
H, DAY, T = c.H4, c.DAY, d.ms(c.START)
RESULT = c.HERE / "results_c2_crypto_xs3d_phase2.json"
REPORT = c.HERE.parent / "docs/c2_crypto_xs3d_phase2_stress_cert_20261222.md"
SCHEMA = "c2_xs3d_phase2.v1"
PLAN = c.Plan("BASE_A1", slots=3)
KS, WEIGHTS = (10, 15, 20), (.20, .25, .30)
CASES = {"NORMAL_V7": (.002, 0.), **c.FEES}
DATES = [c.date(T + i * DAY) for i in range(2162)]
CAL = dict(native=DATES + ["2026-12-03"], main=DATES, joint=DATES[3:], sample=DATES[4:])
START_EQ = 10000.


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def strict(data):
    def unique(items):
        obj = dict(items)
        require(len(items) == len(obj), "重复 JSON 键")
        return obj

    obj = json.loads(data, object_pairs_hook=unique)
    c.canonical(obj)  # 包括指数溢出在内，拒绝所有非有限值
    return obj


def archive():
    raw = c.RESULT.read_bytes().replace(b"\r\n", b"\n")
    require(sha256(raw).hexdigest() ==
            "9a45111a83fa2dd7a2f969549fe9792bb7affbeb474f5f2bb94a0459fc9aa1e6", "归档改变")
    doc = strict(raw)
    p = doc["payload"]
    require(doc == c.package(p) and len(p["data"]) == 201 and c.fingerprints() == p["data"],
            "归档或 201 份本地数据校验失败")
    return p


def calendar(key, dates):
    require(dates == CAL[key], f"{key} 日历偏差")


@dataclass(frozen=True, slots=True)
class Event:
    raw_event_ms: int
    bucket_ms: int
    visible_ms: int
    rate: float


def timeline(times, rates, cutoff):
    prev = -1
    for raw, rate in zip(times, rates, strict=True):
        if raw > cutoff:
            break
        bucket = c.settlement(raw)
        require(bucket > prev and math.isfinite(rate), "资金费重复、逆序或非有限")
        prev = bucket
        yield Event(raw, bucket, raw, rate)


@dataclass(slots=True)
class Bar:
    t: int
    opens: dict
    mark: dict
    close: dict
    low: dict
    high: dict
    events: dict
    live: set


def build_tape(market, source=None):
    """事件按可见时刻分柱。整点之前的微小抖动已在前柱按旧仓结算。"""
    stop = market.times[-1] + H - 1
    by_time = defaultdict(dict)
    digest = sha256()
    count = late = 0
    for s in market.coins:
        if source is not None:
            times, rates = source[s]
        elif market.oos:
            times = list(range(market.times[0] + 2 * H, stop + 1, 2 * H))
            rates = [.0001] * len(times)
        else:
            times, rates = cr.load_funding_csv(c.PIT / f"funding_{s}.csv")
        for e in timeline(times, rates, stop):
            if e.visible_ms < market.times[0]:
                continue
            t = e.visible_ms // H * H
            by_time[t].setdefault(s, []).append(e)
            digest.update(f"{s},{e.raw_event_ms},{e.bucket_ms},{e.visible_ms},{e.rate}\n".encode())
            count += 1
            late += e.bucket_ms == t < e.visible_ms
    tape, last = [], {}
    for t in market.times:
        opens = {s: cd.opens[t] for s, cd in market.coins.items() if t in cd.opens}
        mark = {**last, **opens}
        close = {**mark, **last}
        live = set()
        low, high = close.copy(), close.copy()
        for s, cd in market.coins.items():
            i = cd.idx4h.get(t)
            b = cd.b4h[i] if i is not None else cd.short_bars.get(t)
            if b is not None:
                live.add(s)
                close[s], low[s], high[s] = b.close, b.low, b.high
        tape.append(Bar(t, opens, mark, close, low, high, by_time.get(t, {}), live))
        last = close
    return tape, dict(events=count, delayed=late, sha256=digest.hexdigest())


def net(books):
    result = {}
    for book in books:
        for s, q in book.items():
            result[s] = result.get(s, 0.) + q
    return {s: q for s, q in result.items() if q}


def targets(rank, opens, k, n=3):
    prices = {s: p for s, p in opens.items() if math.isfinite(p) and p > 0}
    plan = c.Plan(c.C, k=k, side_n=n)
    return {s: w * plan.gross / 3 for s, w in c.targets(rank, prices, plan).items()}


def rebalance(books, t, weights, prices, equity, mult, locked):
    """三桶保存实际数量。到期但不可交易的旧仓由回放器在恢复时优先释放。"""
    due = ((t - T) // DAY) % 3
    book = books[due]
    if locked:
        for batch in books:
            for s in list(batch):
                if s in prices:
                    del batch[s]
        return net(books)
    for s in list(book):
        if s in prices:
            del book[s]
    keep = net(books)
    if not weights:
        return keep
    for s in sorted(weights):
        if s in prices:
            unit = equity / prices[s]
            old = keep.get(s, 0.)
            # 存量超限时只限制到期桶增量，不反向补仓或扩大减仓量。
            raw_inc = weights[s] * mult * unit
            if raw_inc > 0.:
                inc = min(raw_inc, max(0., .15 * unit - old))
            elif raw_inc < 0.:
                inc = max(raw_inc, min(0., -.15 * unit - old))
            else:
                inc = 0.
            if inc != 0.:
                book[s] = inc
    return net(books)


def cap_gross(books, positions, bar, equity):
    frozen = sum(abs(q) * bar.mark[s] for s, q in positions.items() if s not in bar.opens)
    live = sum(abs(q) * bar.opens[s] for s, q in positions.items() if s in bar.opens)
    if live and frozen + live > equity:
        factor = max(0., equity - frozen) / live
        for book in books:
            for s in list(book):
                if s in bar.opens:
                    book[s] *= factor
        return net(books)
    return positions


def gross(q, px):
    return sum(abs(v) * px[s] for s, v in q.items())


def split_pnl(q, start, end):
    long = short = 0.
    for s, v in q.items():
        change = v * (end[s] - start[s])
        if v > 0:
            long += change
        else:
            short += change
    return long, short


def margin(realized, floating, exposure, mm=.025, share=.85):
    balance = realized * (1 - share * .001) + floating
    require(all(math.isfinite(x) for x in (balance, exposure, mm, share)), "非有限保证金")
    if balance <= 0:
        return dict(margin_status="BANKRUPT", mmr=None, free_margin_ratio=None)
    ratio = exposure / balance
    require(math.isfinite(ratio), "非有限保证金比率")
    return dict(margin_status="OK", mmr=mm * ratio, free_margin_ratio=1 - ratio / 5)


class Risk:
    """按净仓平均成本拆分已实现权益与浮盈，逐柱保留最差保证金比例。"""
    def __init__(self):
        self.basis = {}
        self.peak_ratio = {.85: 0., 1.: 0.}
        self.minimum = 1.

    def trade(self, old, new, prices):
        for s, q in new.items():
            before = old.get(s, 0.)
            if before * q <= 0:
                self.basis[s] = prices[s]
            elif abs(q) > abs(before):
                self.basis[s] += (prices[s] - self.basis[s]) * (1 - before / q)

    def sample(self, eq, q, px, prev):
        self.minimum = min(self.minimum, eq / prev if prev > 0 else 0.)
        floating = sum(v * (px[s] - self.basis[s]) for s, v in q.items())
        exposure = gross(q, px)
        for share, peak in self.peak_ratio.items():
            balance = (eq - floating) * (1 - share * .001) + floating
            if balance <= 0:
                self.peak_ratio[share] = None
            elif peak is not None:
                self.peak_ratio[share] = max(peak, exposure / balance)

    def summary(self):
        return {f"BF{int(share*100)}_MM{mm*100}": margin(0., float(peak is not None), peak or 0., mm, share)
                for share, peak in self.peak_ratio.items() for mm in (.015, .025)}


def proxy_fill(delta, b, s, off):
    buy = delta > 0
    op, close = b.opens[s], b.close[s]
    limit = op * (1 + (-off if buy else off) / 10000)
    hit = b.low[s] < limit if buy else b.high[s] > limit
    if hit:
        return True, limit
    fallback = max(op * 1.001, close) if buy else min(op * .999, close)
    return False, fallback * (1.0005 if buy else .9995)


def due_payment(bar, old):
    return sum(v * bar.mark[s] * e.rate for s, v in old.items()
               for e in bar.events.get(s, ()) if e.visible_ms == bar.t)


def settlement(bar, old, new, fills=None):
    total = 0.
    for s, events in bar.events.items():
        before, after = old.get(s, 0.), new.get(s, 0.)
        if not (before or after):
            continue
        for e in events:
            if e.visible_ms == bar.t:
                continue
            if e.bucket_ms == bar.t:
                total += before * bar.mark[s] * e.rate
            else:
                unit = bar.close[s] * e.rate
                if fills and s in fills and fills[s] == "late":
                    total += before * unit
                elif fills and s in fills and fills[s] == "guard":
                    total += max(before * unit, after * unit)
                else:
                    total += after * unit
    return total


@dataclass
class Snapshot:
    eq: float
    qty: dict
    sizing: float


@dataclass
class Run:
    leg: dict
    snaps: list
    flows: list
    risk: Risk
    counts: dict


def leg(dates, values, raw, locked=False, free=None):
    require(len(dates) == len(values) and min(values) > 0 and np.isfinite(values).all(), "净值无效")
    return dict(_dates=dates, _eq=values, _cfg=d.crypto_cfg(raw=raw), trips=int(locked),
                _free_frac=free if free is not None else [1.] * len(values), **d.metrics(values))


def multiplier(eq, peak, limits):
    dd = (peak - eq) / peak
    return .35 if dd >= limits[1] else .65 if dd >= limits[0] else 1.


def strategy(tape, ranks, k, n=3):
    return {b.t: targets(ranks[b.t], b.opens, k, n) for b in tape if b.t % DAY == 0}

@dataclass
class Frame:
    sizing: float
    qty: dict
    exits: dict


def snapshots(market, replay):
    """从原生成交与平仓日志重建，不从净值反推仓位。原生口径在平仓时收取双边费和资金费。"""
    entries, exits = defaultdict(list), defaultdict(list)
    for item in replay["_journal"].orders:
        entries[item["time"]].append(item)
    for item in replay["_journal"].exits:
        exits[item["time"] // H * H].append(item)
    frames, cash, active, flows = [], START_EQ, {}, []
    last = {}
    for t, expected in zip(market.times, replay["_4h_eq"], strict=True):
        if t % DAY == 0:
            flow = [0.] * 5
            flows.append(flow)
        bars = {s: cd.b4h[cd.idx4h[t]] for s, cd in market.coins.items() if t in cd.idx4h}
        sizing = cash
        for s, (q, price) in active.items():
            sizing += q * (bars[s].open - price)
        for o in entries[t]:
            s = o["sym"]
            require(s not in active and len(o["tiers"]) == 1, "原生持仓非单档")
            active[s] = o["qty"] * o["d"], bars[s].open
            last[s] = bars[s].open
            flow[4] += o["amount"]
        out = {x["sym"]: x["ex"] for x in exits[t]}
        frames.append(Frame(sizing, {s: row[0] for s, row in active.items()}, out))
        for s, (q, _) in active.items():
            price = out.get(s, bars[s].close)
            flow[int(q < 0)] += q * (price - last[s])
            last[s] = price
        for x in exits[t]:
            q, price = active.pop(x["sym"])
            require(abs(q) == x["qty"], "原生平仓数量偏差")
            cash += q * (x["ex"] - price) - x["fees"] - x["funding"]
            flow[2] += x["fees"]
            flow[3] += x["funding"]
            flow[4] += abs(q) * x["ex"]
        value = cash
        for s, (q, price) in active.items():
            value += q * (bars[s].close - price)
        require(value == expected, f"原生逐柱权益偏差 {t} {value - expected}")
    return frames, flows


def combine(frame, xs, vx, xx):
    return net(({s: q * vx for s, q in frame.qty.items()},
                {s: q * xx for s, q in xs.qty.items()}))


def run(tape, signals, *, raw=False, fee=.00075, shared=None, proxy=None, shock=None, audit=True):
    """M1 或 M2_SHARED_LEDGER。每日缩放原始快照，日内保持缩放系数，净仓逐笔结算。"""
    books = [{}, {}, {}]
    q, last, expired = {}, {}, set()
    eq = peak = prev = START_EQ
    locked = False
    risk = Risk()
    dates, daily, snaps, flows, free = [], [], [], [], []
    hits = orders = 0
    deferred = {}
    extra = 0.
    limits = (.18, .28, .40) if shared else (.12, .18, .25)
    if shared:
        frames, xs, weight = shared
    for i, b in enumerate(tape):
        t = b.t
        midnight = t % DAY == 0
        if midnight:
            flow = [0.] * 5
            flows.append(flow)
        old = q
        if deferred:
            # 兜底增量自本柱开盘生效，不赚前收至本次开盘的跳空。
            last = dict(last)
            for s, fraction in deferred.items():
                last[s] += fraction * (b.mark[s] - last[s])
            deferred.clear()
        long, short = split_pnl(old, last, b.mark)
        payment = due_payment(b, old)
        eq += long + short - payment
        flow[0] += long
        flow[1] += short
        flow[3] += payment
        if audit:
            risk.sample(eq, old, b.mark, prev)
        sizing = eq
        if not raw and (peak - eq) / peak >= limits[2]:
            locked = True
        mult = 1. if raw else multiplier(eq, peak, limits)
        if shared:
            frame = frames[i]
            if midnight:
                vx = eq * (1 - weight) * mult / frame.sizing
                xx = eq * weight * mult / xs[i // 6].sizing
            q = combine(frame, xs[i // 6], vx, xx)
            for s in sorted(old.keys() | q.keys()):
                if s not in b.opens:
                    if s in old:
                        q[s] = old[s]
                    else:
                        q.pop(s, None)
                elif locked:
                    q.pop(s, None)
        elif midnight or locked or expired:
            for j, s in list(expired):
                if s in b.opens:
                    books[j].pop(s, None)
                    expired.remove((j, s))
            if midnight or locked:
                j = ((t - T) // DAY) % 3
                expired.update((j, s) for s in books[j] if s not in b.opens)
                q = rebalance(books, t, signals.get(t, {}), b.opens, eq, mult, locked)
                q = cap_gross(books, q, b, eq)
            else:
                q = net(books)
        cost = turn = 0.
        fills, adjustment = {}, 0.
        if old is not q:
            for s in sorted(old.keys() | q.keys()):
                delta = q.get(s, 0.) - old.get(s, 0.)
                if not delta:
                    continue
                amount = abs(delta) * b.opens[s]
                turn += amount
                if proxy is not None and not locked:
                    hit, px = proxy_fill(delta, b, s, proxy[0])
                    hits += int(hit)
                    orders += 1
                    if hit:
                        # 减仓部分按限价实现损益。保守口径新开部分从收盘起计。
                        closed = (math.copysign(min(abs(old[s]), abs(delta)), delta)
                                  if old.get(s, 0.) * delta < 0 else 0.)
                        adjustment += closed * (b.opens[s] - px)
                        if not proxy[1]:
                            fills[s] = "guard"
                        adjustment += (delta - closed) * (b.opens[s] - (px if proxy[1] else b.close[s]))
                    else:
                        fills[s] = "late"
                        # 旧仓盯至收盘，新仓不赚柱内浮盈。兜底仅收相对收盘的不利价差。
                        adjustment += delta * (b.opens[s] - b.close[s])
                        cost += max(0., delta * (px - b.close[s]))
                else:
                    cost += amount * fee
        eq -= cost
        flow[2] += cost
        flow[4] += turn
        if midnight:
            snaps.append(Snapshot(sizing, old, sizing) if proxy is not None else Snapshot(eq, q, sizing))
        payment = settlement(b, old, q, fills)
        if shock is not None and shock <= t < shock + 30 * DAY and t % (2 * H) == H:
            penalty = gross(q, b.close) * .001
            payment += penalty
            extra += penalty
        flow[3] += payment
        if audit:
            risk.trade(old, q, b.mark)
            risk.sample(eq, q, b.mark, prev)
            adverse = {s: b.low[s] if v > 0 else b.high[s] for s, v in q.items()}
            worst = eq + sum(v * (adverse[s] - b.mark[s]) for s, v in q.items()) - payment
            risk.sample(worst, q, adverse, prev)
        long, short = split_pnl(q, b.mark, b.close)
        flow[0] += long
        flow[1] += short
        eq += long + short - payment + adjustment
        if shared and frame.exits and not locked:
            # 保护单在实际退出价减去 v7 数量，已盯至收盘的部分冲回。
            after = q.copy()
            for s, px in frame.exits.items():
                v = frame.qty[s] * vx
                correction = v * (px - b.close[s])
                charge = abs(v) * px * fee
                eq += correction - charge
                flow[int(v < 0)] += correction
                flow[2] += charge
                flow[4] += abs(v) * px
                after[s] = xs[i // 6].qty.get(s, 0.) * xx
                if not after[s]:
                    del after[s]
            if audit:
                risk.trade(q, after, frame.exits)
            q = after
        last = b.close
        if proxy is not None:
            for s, mode in fills.items():
                if mode == "late" and q.get(s):
                    kept = min(abs(q[s]), abs(old.get(s, 0.))) if q[s]*old.get(s, 0.) > 0 else 0.
                    deferred[s] = 1 - kept/abs(q[s])
        peak = max(peak, eq)
        if not raw and (peak - eq) / peak >= limits[2]:
            locked = True
            # 收柱确认后立即清掉可交易仓，停牌仓等待恢复。
            tradable = [s for s in q if s in b.opens and s in b.live]
            amount = sum(abs(q[s]) * b.close[s] for s in tradable)
            eq -= amount * fee
            flow[2] += amount * fee
            flow[4] += amount
            q = {s: v for s, v in q.items() if s not in tradable}
            for book in books:
                for s in tradable:
                    book.pop(s, None)
        if audit:
            risk.sample(eq, q, b.close, prev)
        prev = eq
        if (t + H) % DAY == 0:
            dates.append(c.date(t))
            daily.append(eq)
            free.append(max(0., 1 - gross(q, last) / (5 * eq)))
    return Run(leg(dates, daily, raw, locked, free), snaps, flows, risk,
               dict(hits=hits, orders=orders, extra_funding=extra))


def returns(values):
    v = np.array([START_EQ, *values])
    return v[1:] / v[:-1] - 1


def curve(v, x, weight, raw=False, charge=0.):
    """M2_CURVE。只在历史路径施加一次组合风控，抽样输入原样返回。"""
    require(v["_dates"] == x["_dates"], "双核日期不一致")
    for core in (v, x):
        require(not core["trips"] and not core["_cfg"].dd_throttle and not core["_cfg"].breaker_dd,
                "双核输入重复风控")
    rv, rx = returns(v["_eq"]), returns(x["_eq"])
    blend = (1 - weight) * rv + weight * rx
    eq = peak = START_EQ
    locked = False
    values, scales = [], []
    for r, a, b in zip(blend.tolist(), rv.tolist(), rx.tolist()):
        mult = 1. if raw else 0. if locked else multiplier(eq, peak, (.18, .28))
        scales.append(mult)
        eq *= 1 + mult * (r - charge * 2 * weight * (1 - weight) * abs(a - b))
        peak = max(peak, eq)
        locked |= not raw and (peak - eq) / peak >= .4
        values.append(eq)
    free = [(1 - weight) * a + weight * b for a, b in zip(v["_free_frac"], x["_free_frac"])]
    return dict(leg(v["_dates"], values, raw, locked, free), _scales=scales)


def breakeven(delta):
    left = 0.
    exact = delta(12.)
    if delta(0.) <= 0:
        return dict(breakeven_bps=0., delta12=exact)
    for i in range(1, 41):
        right = float(i)
        if delta(right) <= 0:
            while right - left > .05:
                mid = (left + right) / 2
                if delta(mid) > 0:
                    left = mid
                else:
                    right = mid
            return dict(breakeven_bps=right, bracket=[left, right], delta12=exact)
        left = right
    return dict(breakeven_bps="GT_40", lower=40., delta12=exact)


def blended_flows(v, vf, x, mixed, w):
    def relative(values, flows):
        return np.array(flows) / np.array([START_EQ, *values[:-1]])[:, None]

    fractions = (1 - w) * relative(v["_eq"], vf) + w * relative(x.leg["_eq"], x.flows)
    capital = np.array([START_EQ, *mixed["_eq"][:-1]]) * mixed["_scales"]
    return fractions * capital[:, None]


def periods(account, flows, base):
    calendar("main", account["_dates"])
    calendar("main", base["_dates"])
    r, benchmark = (returns(obj["_eq"]) for obj in (account, base))
    data = np.asarray(flows)
    prev = np.array([START_EQ, *account["_eq"][:-1]])
    require(np.allclose(data[:, 0] + data[:, 1] - data[:, 2] - data[:, 3], r * prev,
                        rtol=1e-9, atol=1e-8), "多空归因未勾稽")
    labels = defaultdict(list)
    for i, day in enumerate(DATES):
        year = day[:4]
        labels[year].append(i)
        if year >= "2025":
            labels[year + "Q" + str((int(day[5:7]) + 2) // 3)].append(i)
    out = {}
    for label, indices in labels.items():
        i, j = indices[0], indices[-1] + 1
        sample = r[i:j]
        nav = np.r_[1., np.cumprod(1 + sample)]
        long, short, cost, funding, _ = data[i:j].sum(axis=0) / prev[i]
        vol = sample.std(ddof=1)
        a, b = r[j-63:j], benchmark[j-63:j]
        row = dict(valid_days=j-i, ret=float(nav[-1]-1),
                   sharpe=float(sample.mean() / vol * math.sqrt(365.25)) if vol else None,
                   mdd=float(max(1 - nav / np.maximum.accumulate(nav))),
                   excess=float(nav[-1] - np.prod(1 + benchmark[i:j])),
                   long=float(long), short=float(short), cost=float(cost), funding=float(-funding),
                   cost_ratio=float(cost / (long + short)) if long + short > 0 else None,
                   turnover=float(np.mean(data[i:j, 4] / prev[i:j])),
                   corr63=float(np.corrcoef(a, b)[0, 1]) if a.std() and b.std() else None)
        if "Q" in label:
            row["is_full_quarter"] = label != "2026Q4"
        out[label] = row
    return dict(periods=out, recent=float(np.prod(1 + r[DATES.index("2025-01-01"):]) - 1))


def heaviest(tape, snaps, sign):
    choices = ((sign * q * tape[6*i].mark[s] / snap.eq, -i, s)
               for i, snap in enumerate(snaps) for s, q in snap.qty.items() if q * sign > 0)
    weight, neg, sym = max(choices)
    return -neg, sym, weight


def shock_day(tape, snap, i, sym, change):
    start = tape[6*i].mark
    eq = low = snap.eq
    remaining = snap.qty.copy()
    for s in ([sym] if sym else list(snap.qty)):
        q = remaining.pop(s)
        jump = change if sym else -math.copysign(.25, q)
        eq += q * start[s] * jump - abs(q) * start[s] * (1 + jump) * (.002 if sym else 0.)
    low = min(low, eq)
    for bar in tape[6*i:6*i+6]:
        low = min(low, eq + sum(q * ((bar.low if q > 0 else bar.high)[s] - start[s])
                                for s, q in remaining.items()))
    end = eq + sum(q * (tape[6*i+5].close[s] - start[s]) for s, q in remaining.items())
    return dict(date=c.date(tape[6*i].t), symbol=sym, eq_before_shock=snap.eq, min_ratio=low / snap.eq,
                bankrupt=low <= 0, end_ratio=end / snap.eq)


def exposures(tape, snaps):
    return [gross(s.qty, tape[i*6].mark) / s.eq for i, s in enumerate(snaps)]


def stress(tape, signals, account, window, shared=None):
    result = {}
    for sign, cases in ((1, (("long70", -.7), ("long90", -.9))),
                        (-1, (("short100", 1.), ("short200", 2.)))):
        i, sym, weight = heaviest(tape, account.snaps, sign)
        for key, jump in cases:
            result[key] = dict(shock_day(tape, account.snaps[i], i, sym, jump), weight=weight)
    sizes = exposures(tape, account.snaps)
    i = sizes.index(max(sizes))
    result["both"] = shock_day(tape, account.snaps[i], i, None, None)
    t = tape[6*window].t
    stressed = run(tape[:6*(window+30)], signals, shared=shared, shock=t, audit=False)
    result["funding"] = dict(start=c.date(t), end=c.date(t + 29 * DAY), **stressed.counts,
                             extra_loss=account.leg["_eq"][window+29] - stressed.leg["_eq"][-1],
                             trips=stressed.leg["trips"], end_eq=stressed.leg["_eq"][-1])
    return result


def audit(tape, signals, account, window, shared=None):
    return dict(summary=c.describe(account.leg), intrabar_min=account.risk.minimum,
                A4=stress(tape, signals, account, window, shared), A5=account.risk.summary())


def number(x):
    require(type(x) in (float, int) and math.isfinite(x), "缺失或非法数值")
    return x


def history_errors(joint):
    details = []
    for pool in g.SHORT:
        r = joint[pool]
        if number(r["days"]) != 2159 or r["start"] != CAL["joint"][0] or r["end"] != c.END:
            details.append(f"{pool} 日历偏差")
        if number(r["cagr"]) <= 0:
            details.append(f"{pool} 年化差非正")
        if number(r["mdd"]) > .20:
            details.append(f"{pool} 回撤增幅 {r['mdd']:.4f} 个百分点超限")
    return details


def margin_ok(row):
    return (row["margin_status"] == "OK" and 0 <= number(row["mmr"]) < .25
            and .40 < number(row["free_margin_ratio"]) <= 1.)


def root_value(case):
    if case["breakeven_bps"] == "GT_40":
        require(number(case["lower"]) == 40, "下界错误")
        return math.inf
    return number(case["breakeven_bps"])


def gates(m1, row):
    def recent():
        a = m1["A1"]
        quarters = [a["periods"][f"{y}Q{q}"] for y in (2025, 2026) for q in range(1, 5)]
        return number(a["recent"]) > 0 and sum(number(x["ret"]) > 0 for x in quarters) >= 4

    def friction():
        case = row["A2"]["NORMAL_V7"]
        return root_value(case) >= 12 and number(case["delta12"]) >= 0

    def joint():
        if history_errors(row["joint"]):
            return False
        number(row["joint"]["PIT_59"]["calmar"])
        for pool in g.POOLS:
            r = row["sample"][pool]
            if not (number(r["runs"]) == 5000 and number(r["delta_p95"]) < 0
                    and number(r["delta_p99"]) < 0 and number(r["delta_trip"]) <= 0):
                return False
        return True

    def survive():
        for obj in (m1, row["M2_SHARED_LEDGER"]):
            for key in ("long90", "short100"):
                s = obj["A4"][key]
                if s["bankrupt"] is not False or number(s["min_ratio"]) <= .2:
                    return False
        return True

    reasons = ("近期累计非正或正季不足四季", "正常摩擦根或精确十二基点未达标",
               "联合历史或两池抽样未达标", "冲击穿仓或最低权益不足", "保证金状态或比例未达标")
    failed = {}
    for i, func in enumerate((recent, friction, joint, survive,
                              lambda: margin_ok(m1["A5"]["BF85_MM2.5"]))):
        try:
            if not func():
                failed[f"G{i+1}"] = reasons[i]
        except (ValueError, KeyError, TypeError, OverflowError):
            failed[f"G{i+1}"] = "数据缺失或非法"
    if failed.get("G3") == reasons[2]:
        details = history_errors(row["joint"])
        if details:
            failed["G3"] = "，".join(details)
    return failed


def choose(rows):
    def key(name):
        r = rows[name]
        return (r["sample"]["PIT"]["delta_p99"], -r["joint"]["PIT_59"]["calmar"],
                -root_value(r["A2"]["NORMAL_V7"]), name)
    return min((name for name, r in rows.items() if r.get("failed") == {}), key=key, default=None)


def sampler_for(record):
    sampler = g.Sampling(5000)
    sampler.calendar = CAL["sample"]
    original = g.block_indices(len(sampler.calendar), **c.SAMPLE)
    digest = sha256(original.tobytes()).hexdigest()
    require(record == dict(**c.SAMPLE, days=2158, indices_sha256=digest), "归档抽样指纹偏差")
    sampler.indices = original.astype(np.int64)
    require(np.array_equal(original, sampler.indices), "索引转换损失")
    info = dict(record, archive_dtype=str(original.dtype), dtype=str(sampler.indices.dtype),
                int64_sha256=sha256(sampler.indices.tobytes()).hexdigest())
    return sampler, info


def sample(sampler, us, crypto):
    calendar("main", crypto["_dates"])
    result = {}
    for p, u in us.items():
        j = g.joint(u, crypto, c.START)
        calendar("joint", j["_dates"])
        calendar("sample", [v[0] for v in j["_paired"]])
        require(j["_eq"][0] == START_EQ, "联合首日净值错误")
        result[p] = sampler.paths(dict(us=u, crypto=crypto, joint=j))
    return result


def joint_stats(us, refs, main, oos):
    legs = {"59": main, "89": d.splice(oos, main)}
    rows = {}
    for name, u in us.items():
        term = name[-2:]
        joint = g.joint(u, legs[term], g.TERMS[term])
        if term == "59":
            calendar("joint", joint["_dates"])
            require(joint["_eq"][0] == START_EQ, "联合首日净值错误")
        diff = d.difference(refs[name], joint)
        require(diff.valid, "联合日历不匹配")
        rows[name] = dict(c.describe(joint), cagr=diff.cagr, mdd=diff.mdd,
                          calmar=joint["cagr_pct"] / joint["maxdd_pct"])
    return rows


def friction_grid(tape, signals, v7, base, xs):
    cache = {7.5: xs.leg}

    def delta(cost, label, weight):
        if cost not in cache:
            cache[cost] = run(tape, signals, raw=True, fee=cost/10000, audit=False).leg
        candidate = curve(v7[label], cache[cost], weight)
        return candidate["cagr_pct"] - base[label]["cagr_pct"]

    return {w: {name: breakeven(lambda bp: delta(bp, name, w)) for name in CASES}
            for w in WEIGHTS}


def proxies(tape, signals):
    output = {}
    for off in (0, 5):
        for optimistic in (False, True):
            proxy = run(tape, signals, proxy=(off, optimistic), audit=False)
            key = f"{off}_" + ("optimistic" if optimistic else "guard")
            output[key] = dict(c.describe(proxy.leg), **proxy.counts,
                               fill_ratio=proxy.counts["hits"] / proxy.counts["orders"])
    return output


def study():
    p = archive()
    sampler, sample_meta = sampler_for(p["sample"])
    print("201 份数据和抽样索引校验通过，重跑原生基线", flush=True)
    bundle, data = c.ref.load_crypto_bundle(), cr.load_all_clean_us_data()
    native = c.certify_native(bundle, data)
    require(c.canonical(native) == c.canonical(p["native"]), "原生汇总偏差")
    full = c.native_market(bundle)
    for code in ("BASE", "BASE_A1"):
        engine = c.replay(full, c.Plan(code, slots=3))
        calendar("native", engine["_dates"])
        snapshots(full, engine)
    main, old = c.native_market(bundle, paired=True), c.native_market(bundle, True)
    base, v7 = ({key: c.replay(main, PLAN, sl=sl, extra=ex, raw=raw)
                 for key, (sl, ex) in CASES.items()} for raw in (False, True))
    normal, raw = base["NORMAL_V7"], v7["NORMAL_V7"]
    frames, vf = snapshots(main, raw)
    old_base, old_raw = c.replay(old, PLAN), c.replay(old, PLAN, raw=True)
    market, spot = c.load_market(), c.load_market(True)
    tape, meta = build_tape(market)
    earlier, _ = build_tape(spot)
    center = c.CENTERS[-1]
    prior = p["centers"][c.C]
    m0, m0_old = c.replay(market, center), c.replay(spot, center)
    pit = c.replay(market, c.Plan(c.C, k=15, slots=3, w_xs=0.))
    for r in (normal, raw, m0, pit):
        calendar("main", r["_dates"])
    for key, a, b in (("main", normal, m0), ("oos", old_base, m0_old)):
        require(c.comparison(a, b) == prior[key], "M0 汇总偏差")
    us = {name+"_"+term: c.us_pair(data, pool, g.BASE_A1, start, c.END)[1]
          for term, start in g.TERMS.items() for name, pool in g.POOLS.items()}
    raw_us = {k: c.us_pair(data, pool, g.BASE_A1, c.START, c.END, True)[1] for k, pool in g.POOLS.items()}
    refs = {}
    for name, u in us.items():
        term = name[-2:]
        start = g.TERMS[term]
        refs[name] = g.joint(u, normal if term == "59" else d.splice(old_base, normal), start)
        joint = g.joint(u, m0 if term == "59" else d.splice(m0_old, m0), start)
        require(c.comparison(refs[name], joint) == prior["joint"][name], "M0 联合偏差")
    bench = sample(sampler, raw_us, raw)
    rows, standalone, diagnostics = {}, {}, {}
    for k in KS:
        print(f"独立账户、摩擦与共享账本 K={k}", flush=True)
        signals = strategy(tape, market.ranks, k)
        m1 = run(tape, signals)
        xs = run(tape, signals, raw=True, audit=False)
        old_xs = run(earlier, strategy(earlier, spot.ranks, k), raw=True, audit=False)
        sizes = exposures(tape, m1.snaps)
        window = max(range(len(sizes)-29), key=lambda i: math.fsum(sizes[i:i+30]))
        info = audit(tape, signals, m1, window)
        info.update(A1=periods(m1.leg, m1.flows, normal), proxy=proxies(tape, signals),
                    raw=c.describe(xs.leg))
        standalone[str(k)] = info
        friction = friction_grid(tape, signals, v7, base, xs)
        for w in WEIGHTS:
            name = f"XS_K{k}_N3_W{int(w*100)}"
            mixed = curve(raw, xs.leg, w)
            shared = frames, xs.snaps, w
            ledger = run(tape, signals, shared=shared)
            row = dict(top_k=k, weight=w, M2_CURVE=c.describe(mixed),
                       M2_SHARED_LEDGER=audit(tape, signals, ledger, window, shared),
                       A1=periods(mixed, blended_flows(raw, vf, xs, mixed, w), normal),
                       A2=friction[w], rebalance5=c.describe(curve(raw, xs.leg, w, charge=.0005)),
                       joint=joint_stats(us, refs, mixed, curve(old_raw, old_xs.leg, w)), sample={})
            if not history_errors(row["joint"]) or name == "XS_K15_N3_W30":
                simulations = sample(sampler, raw_us, curve(raw, xs.leg, w, raw=True))
                row["sample"] = {pool: g.compare_paths(bench[pool], sims)
                                 for pool, sims in simulations.items()}
            row["failed"] = gates(info, row)
            rows[name] = row
            print(name, list(row["failed"]), flush=True)
        diagnostics[f"K{k}_W15"] = c.describe(curve(raw, xs.leg, .15))
        for n in (2, 4):
            alt = run(tape, strategy(tape, market.ranks, k, n), raw=True, audit=False)
            diagnostics[f"K{k}_N{n}_W30"] = c.describe(curve(raw, alt.leg, .30))
    winner = choose(rows)
    return dict(schema=SCHEMA, python=platform.python_version(), numpy=np.__version__,
                data=p["data"], sample=sample_meta, funding=meta, native=native,
                calendar={k: [v[0], v[-1], len(v)] for k, v in CAL.items()},
                snapshot_max_abs_diff=0., M0=prior["main"], PIT_v7=c.describe(pit),
                M1=standalone, candidates=rows, diagnostics=diagnostics,
                winner=winner, verdict="Go" if winner else "No-Go")


def report(payload):
    p, rows = payload, payload["candidates"]
    accounts = {f"M1 K{k}": v for k, v in p["M1"].items()}
    shared = {name: r["M2_SHARED_LEDGER"] for name, r in rows.items()}
    all_books = {**accounts, **shared}
    sample_info = p["sample"]
    lines = ["# C2 三日错峰策略离线压力测试终审报告", "",
             (f"**结论为 Go，唯一通过者为 {p['winner']}。** " if p["winner"] else
              "**结论为 No-Go，九档均未通过全部门禁。** ") +
             "本报告仅核验阶段 2A，未启动模拟盘或实盘。", "",
             "## 同一候选五项门禁", "",
             "G1 核验近期收益，G2 核验摩擦，G3 核验两池历史与抽样，G4 核验两套账户冲击，"
             "G5 核验独立保证金。G3 要求两池年化差均为正，回撤增幅均不超过 0.20 个百分点，"
             "抽样 P95 和 P99 回撤均改善且熔断概率不升。按未舍入值判定，表中仅作显示舍入。", ""]

    def num(x):
        return "N/A" if x is None else f"{x:.4f}"

    def pct(x):
        return "N/A" if x is None else f"{x:.3%}"

    def table(header, values):
        lines.extend(["| " + header.replace(" ", " | ") + " |",
                      "|" + "---|" * len(header.split())])
        lines.extend("| " + " | ".join(map(str, row)) + " |" for row in values)
        lines.append("")

    table("候选 G1 G2 G3 G4 G5", ([name, *(r["failed"].get(f"G{i}", "通过") for i in range(1, 6))]
                              for name, r in rows.items()))
    lines.extend(["## 数据、复现与口径", "",
                  f"201 份文件全部通过 SHA-256。Python {p['python']}，NumPy {p['numpy']}。"
                  "原生 BASE、BASE_A1 的逐柱回放与归档汇总误差均为 0.0，M0 主段、代理段和联合汇总误差均为 0.0。"
                  "PIT 预热 v7 单列，不与原生历史混比。", "",
                  f"抽样复用种子 20261213、30 日块、1825 日路径。归档 int32 指纹为 "
                  f"`{sample_info['indices_sha256']}`，逐项无损转换为 int64 后指纹为 "
                  f"`{sample_info['int64_sha256']}`。", "",
                  f"主段共 {p['funding']['events']} 笔资金费，其中柱首延迟 {p['funding']['delayed']} 笔。"
                  "原始时刻决定可见性，整点前后 60 秒归属旧仓，延迟款在开盘决策后入账。"
                  "开盘只看正有限报价与此前停牌状态，短柱计入盘中极值，零量按末次有效收盘估值。", "",
                  "M1 每日轮换三桶之一，从前一日已满 64 个完整日的币中按 30 日成交额选池。"
                  "多空各三币，按 14 日波动调整动量排序、侧内按 ATR 百分比倒数分配。"
                  "基础总名义 75%，单币上限 15%，总上限 100%。回撤达到 12% 或 18% 时到期桶降至"
                  " 65% 或 35%，达到 25% 永久锁存。", ""])
    table("日历 起日 末日 日或条", [[label, *p["calendar"][key]] for key, label in
                              zip(CAL, ("原生", "加密主段", "两池联合", "抽样收益"))])
    legs = {"原生配对段": p["M0"]["base"], "PIT 预热": p["PIT_v7"], "M0": p["M0"]["candidate"]}
    legs.update({k: r["summary"] for k, r in accounts.items()})
    legs.update({k: r["M2_CURVE"] for k, r in rows.items()})
    table("账户或合成候选 年化（%） 最大回撤（%） 锁存次数",
          ([k, num(r["cagr_pct"]), num(r["maxdd_pct"]), r["trips"]] for k, r in legs.items()))
    lines.extend(["## A1 分年与逐季表现", "",
                  "超额为相对同期原生配对 v7 的收益差，相关性取期末最近 63 日。"
                  "多空毛收益、交易成本与资金费净贡献按期初权益归一，毛收益非正时成本占比为 N/A。"
                  "夏普按 365.25 日年化。2026 年及第四季度截至 12 月 2 日。", ""])
    for name, r in {**accounts, **rows}.items():
        a = r["A1"]
        lines.extend([f"### {name}，近两年累计 {pct(a['recent'])}", ""])
        table("期间 有效日 完整季 收益 夏普 回撤 超额 多头 空头 成本 资金费 成本占比 日均单边换手 相关性",
              ([k, b["valid_days"], ("是" if b["is_full_quarter"] else "否") if "Q" in k else "—",
                pct(b["ret"]), num(b["sharpe"]), *(pct(b[field]) for field in
                ("mdd", "excess", "long", "short", "cost", "funding", "cost_ratio", "turnover")),
                num(b["corr63"])] for k, b in a["periods"].items()))
    lines.extend(["## A2 成本边界与 4H 棒内代理情景估计", "",
                  "XS 默认单边 7.5 基点。摩擦配对均相对同档 v7，首次由正转非正后取二分上界，"
                  "区间不超过 0.05 基点。仅正常档参与 G2，另以精确 12 基点复算。", ""])
    table("候选 配对 盈亏平衡（基点） 12基点年化差（百分点）",
          ([k, label, ">40" if a["breakeven_bps"] == "GT_40" else num(a["breakeven_bps"]),
            num(a["delta12"])] for k, r in rows.items() for label, a in r["A2"].items()))
    lines.extend(["严格穿透按笔统计，保守口径新仓自收盘起算并取较不利资金费，乐观口径按限价成交。"
                  "未穿透按收盘与开盘外移 10 基点的较差价再扣 5 基点，下一柱启用新仓。"
                  "仅估算价差，未另加手续费。不能替代 15 分钟模拟盘成交率。", ""])
    table("账户 偏移（基点） 口径 穿透笔数 总笔数 穿透率 年化（%） 回撤（%）",
          ([k, key[0], "保守" if key.endswith("guard") else "乐观", a["hits"], a["orders"],
            pct(a["fill_ratio"]), num(a["cagr_pct"]), num(a["maxdd_pct"])]
           for k, r in accounts.items() for key, a in r["proxy"].items()))
    lines.extend(["## A3 联合表现与耦合抽样", "",
                  "M2_CURVE 以未降档的双核收益每日合成，历史仅施加一次 18% / 28% 降档与 40% 锁存。"
                  "长段以 2018–2020 年十币现货代理和每八小时 1 基点合成资金费拼接，2021 年独立起跑。"
                  "仅双池历史达标者与中心档进行两池各 5,000 次抽样，空白表示未参抽。", ""])
    table("候选 联合池 年化差（百分点） 回撤差（百分点） 卡尔玛 抽样次数 P95回撤差（百分点） P99回撤差（百分点） 熔断概率差",
          ([k, pool, num(a["cagr"]), num(a["mdd"]), num(a["calmar"]),
            *([s["runs"], num(s["delta_p95"]), num(s["delta_p99"]), pct(s["delta_trip"])]
              if pool in g.SHORT and (s := r["sample"].get(pool[:-3])) else ["—"]*4)]
           for k, r in rows.items() for pool, a in r["joint"].items()))
    table("候选 每日双边重配各5基点年化（%） 共享年化（%） 共享回撤（%）",
          ([k, num(r["rebalance5"]["cagr_pct"]), num(shared[k]["summary"]["cagr_pct"]),
            num(shared[k]["summary"]["maxdd_pct"])] for k, r in rows.items()))
    table("非参评诊断 年化（%） 回撤（%）",
          ([k, num(a["cagr_pct"]), num(a["maxdd_pct"])] for k, a in p["diagnostics"].items()))
    lines.extend(["## A4 极端冲击", "",
                  "共享账本在每日零点按总权益缩放两核，同币净额计费与计险，不同币不抵销。"
                  "独立账户与共享账本分别取调仓后最重仓日，并列取最早日。单币冲击扣 20 基点强平费，"
                  "其他持仓沿当日实际行情估值。双杀取总名义最高日，多空同步逆向 25%。"
                  "分母冻结为冲击前权益。", ""])
    table("账户 最低柱内比例 多头标的 重仓日 多跌70% 多跌90% 空头标的 重仓日 空涨100% 空涨200% 双杀",
          ([k, pct(r["intrabar_min"]), a["long90"]["symbol"], a["long90"]["date"],
            pct(a["long70"]["min_ratio"]), pct(a["long90"]["min_ratio"]), a["short100"]["symbol"],
            a["short100"]["date"], *(pct(a[j]["min_ratio"]) for j in ("short100", "short200", "both"))]
           for k, r in all_books.items() for a in [r["A4"]]))
    lines.extend(["30 日窗口按 M1 全段滚动平均总名义最高值事后选定，仅用于压力诊断。"
                  "保持交易，每八小时额外扣 10 基点逆向资金费。金额按初始权益 10,000 计。", ""])
    table("账户 起日 末日 额外资金费 相对基准损失 锁存次数",
          ([k, a["start"], a["end"], num(a["extra_funding"]), num(a["extra_loss"]), a["trips"]]
           for k, r in all_books.items() for a in [r["A4"]["funding"]]))
    lines.extend(["## A5 保证金压力假设", "",
                  "假设全仓单向 5 倍，初始保证金为总净名义的 20%，BFUSD 折算率 99.9%。"
                  "按已实现权益折算后加浮盈亏，余额非正即记穿仓。仅方案一 85% 抵押、2.5% 维持保证金率参与 G5。"
                  "以下为模型假设，未核对交易所实时阶梯。", ""])
    table("方案 账户 抵押占比 维持率 状态 峰值MMR 最低可用比例",
          (["一" if k in accounts else "二", k, key.split("_")[0][2:]+"%", key.split("MM")[1]+"%",
            "正常" if a["margin_status"] == "OK" else "穿仓", pct(a["mmr"]), pct(a["free_margin_ratio"])]
           for k, r in all_books.items() for key, a in r["A5"].items()))
    lines.extend(["## 局限", "",
                  "34 币母池仍有残余幸存者偏差，缺少 TRXUSDT。九档网格存在参数择优偏差。"
                  "4H 柱不能恢复柱内成交顺序、排队或真实清算路径。盘中极值按同柱同时不利估计。"
                  "研究结果不构成上线授权。", ""])
    return "\n".join(lines)


def publish(payload, verify, result=RESULT, doc=REPORT):
    files = {result: (json.dumps(c.package(payload), ensure_ascii=False, indent=2, allow_nan=False)
                      + "\n").encode(), doc: report(payload).encode()}
    if verify:
        before = {path: sha256(path.read_bytes()).digest() for path in files}
        strict(result.read_bytes())
        for path, expected in files.items():
            require(path.read_bytes() == expected, f"{path.name} 逐字节不一致")
        require(before == {path: sha256(path.read_bytes()).digest() for path in files}, "原文件改变")
    else:
        for path, expected in files.items():
            path.write_bytes(expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    verify = parser.parse_args().verify
    payload = study()
    publish(payload, verify)
    print("只读复核通过" if verify else "生成完成", payload["verdict"], payload["winner"])
