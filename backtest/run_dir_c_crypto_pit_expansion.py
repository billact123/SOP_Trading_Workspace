"""方向 C 阶段一，只读本地原始数据的独立认证。"""
from __future__ import annotations

import argparse
from bisect import bisect_left
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
from itertools import groupby, product
import json
import math
from pathlib import Path

import numpy as np

if __package__:
    from . import run_growth_frontier_cert as g
else:
    import run_growth_frontier_cert as g

d, cr, ref = g.d, g.cr, g.ref
HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
PIT = DATA / "crypto_xs_25_pit"
SPOT = DATA / "crypto_v8_audit"
RESULT = HERE / "results_dir_c_crypto_pit_expansion.json"
REPORT = HERE.parent / "docs/dir_c_crypto_pit_expansion_cert_20261222.md"
H4, DAY = d.H4, 6 * d.H4
END, START, OOS = "2026-12-02", "2021-01-01", "2018-01-01"
A, B, C = "C1A_V7_PIT12_CORE", "C1B_V7_PIT12_RISKNORM", "C2_CRYPTO_V7_XS3D"
FEES = {"SL40": (.004, 0.), "SL20+EX10": (.002, .001)}
SAMPLE = dict(runs=5000, horizon=1825, block=30, seed=20261213)


@dataclass(frozen=True)
class Plan:
    code: str
    k: int = 12
    slots: int = 6
    risk_scale: float = 1.
    w_xs: float = 0.
    side_n: int = 3
    rebal_days: int = 3
    gross: float = .75

    @property
    def limits(self):
        return self.slots, max(3, math.ceil(.75 * self.slots)), self.slots


CENTERS = (Plan(A), Plan(B, 12, 8, .75), Plan(C, 15, 3, w_xs=.30))


def grid(p):
    ks = (8, 10, 12, 15)
    if p.code == A:
        return [replace(p, k=k, slots=n) for k, n in product(ks, (4, 6, 8))]
    if p.code == B:
        return [replace(p, k=k, risk_scale=r) for k, r in product(ks, (.65, .75, .85))]
    return [replace(p, w_xs=w, side_n=n) for w, n in product((.15, .25, .30, .40), (2, 3, 4))]


def date(t):
    return datetime.fromtimestamp(t / 1000, timezone.utc).date().isoformat()


def traded(b):
    return (all(map(math.isfinite, (b.open, b.high, b.low, b.close, b.volume)))
            and b.volume > 0 and b.high >= max(b.open, b.close)
            and 0 < b.low <= min(b.open, b.close))


def valid(b):
    return b.open_ms % H4 == 0 and b.close_ms == b.open_ms + H4 - 1 and traded(b)


def complete(bars):
    days, amounts = [], []
    for t, group in groupby(bars, lambda b: b.open_ms // DAY):
        rows = list(group)
        if len(rows) == 6 and all(valid(b) and b.open_ms == t * DAY + i * H4
                                  for i, b in enumerate(rows)):
            days.append(cr.agg_utc_1d(rows)[0])
            amounts.append(math.fsum(b.close * b.volume for b in rows))
    return days, amounts


def settlement(t):
    # 抖动归到最近整点，再按右闭区间分配给旧仓。
    hour = 3600000
    nearest = (t + hour // 2) // hour * hour
    return nearest if abs(t - nearest) <= 60000 else t


def funding_events(times, rates, stop):
    result = {}
    prev = -1
    for raw, rate in zip(times, rates, strict=True):
        t = settlement(raw)
        if t > stop:
            break
        if t <= prev or not math.isfinite(rate):
            raise ValueError("资金费重复、逆序或非有限")
        prev = t
        result.setdefault((t - 1) // H4 * H4, []).append(rate)
    return result


def coin(sym, bars, btc):
    # 只复用原始 4H 指标。所有日线派生字段完全替换，缺日不填充。
    days, amount = complete(bars)
    cd = cr.CleanCoinData(sym, [b for b in bars if valid(b)], btc)
    # 当柱开盘只看报价和此前已确认的停牌状态。零量从下一柱起冻结，
    # 恢复柱收盘确认有效后才重新接受开盘委托。
    cd.opens = {}
    cd.short_bars = {}  # 仅供盘中保护单撮合，不进入完整柱索引。
    suspended = False
    for b in bars:
        if not suspended and b.open_ms % H4 == 0 and math.isfinite(b.open) and b.open > 0:
            cd.opens[b.open_ms] = b.open
        if b.open_ms % H4 == 0 and b.open_ms <= b.close_ms < b.open_ms + H4 - 1 and traded(b):
            cd.short_bars[b.open_ms] = b
        if b.open_ms in cd.idx4h:
            suspended = False
        elif b.volume == 0 and b.close_ms < b.open_ms + H4:
            suspended = True
    cd.b1d = days
    cd.keys = [b.open_ms for b in days]
    close = [b.close for b in days]
    fast, slow = cr.cr_ema(close, 10), cr.cr_ema(close, 34)
    adx = cr.cr_adx_4h(days, 14)
    bench = {b.utc_key: b.close / btc[i-63].close - 1 for i, b in enumerate(btc) if i >= 63}
    rs = [v / close[i-63] - 1 - bench.get(days[i].utc_key, math.nan) if i >= 63
          else math.nan for i, v in enumerate(close)]
    for i, b in enumerate(cd.b4h):
        j = bisect_left(cd.keys, b.open_ms // DAY * DAY) - 1
        cd.day_ready[i] = j >= 33
        cd.day_adx14[i] = adx[j] if j >= 0 else math.nan
        cd.rs63[i] = rs[j] if j >= 0 else math.nan
        cd.day_bull[i] = j >= 33 and close[j] > slow[j] and fast[j] > slow[j]
        cd.day_bear[i] = j >= 33 and close[j] < slow[j] and fast[j] < slow[j]
    cd.features = {}
    tr = [max(b.high, close[i-1]) - min(b.low, close[i-1]) for i, b in enumerate(days)]
    ret = np.diff(close) / np.asarray(close[:-1])
    for i in range(63, len(days)):
        vol = float(np.std(ret[i-14:i], ddof=1))
        atrp = math.fsum(tr[i-13:i+1]) / 14 / close[i]
        score = (close[i] / close[i-14] - 1) / vol if vol else math.nan
        cd.features[i] = (math.fsum(amount[i-29:i+1]) / 30, score, atrp)
    return cd


def ranking(coins, t):
    midnight = t // DAY * DAY
    rows = {}
    for s, cd in coins.items():
        j = bisect_left(cd.keys, midnight) - 1
        if j in cd.features:
            rows[s] = cd.features[j]
    return dict(sorted(rows.items(), key=lambda r: (-r[1][0], r[0])))


@dataclass
class Market:
    coins: dict
    btc: dict
    events: dict
    times: list
    ranks: dict
    info: dict
    oos: bool = False


def load_market(oos=False, end=None, root=PIT, truncated=False):
    stop = d.ms(end or ("2020-12-31" if oos else END)) + DAY
    first = d.ms(OOS if oos else START)
    if oos:
        symbols = {p.name[6:-7]: {} for p in SPOT.glob("oos18_*_4h.csv")}
        if len(symbols) != 10:
            raise ValueError("现货代理池不完整")
    else:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf8"))
        symbols = manifest["symbols"]
        if len(symbols) != 34 or manifest["succeeded_count"] != 34:
            raise ValueError("永续清单不完整")
    raw, events, info = {}, {}, {}
    for s, meta in sorted(symbols.items()):
        bars = cr.load_crypto_4h_csv(SPOT / f"oos18_{s}_4h.csv" if oos else root / f"fapi_{s}_4h.csv")
        if any(a.open_ms >= b.open_ms for a, b in zip(bars, bars[1:])):
            raise ValueError(f"{s} 重复或逆序行情")
        if not oos:
            ts, rates = cr.load_funding_csv(root / f"funding_{s}.csv")
            if not truncated and (meta["symbol"] != s or len(bars) != meta["klines_4h_count"]
                                  or len(ts) != meta["funding_count"] or not ts):
                raise ValueError(f"{s} 清单计数错误")
            events[s] = funding_events(ts, rates, stop)
        else:
            events[s] = {t: [.0001] for t in range(first + H4, stop, 2 * H4)}
        raw[s] = [b for b in bars if b.open_ms < stop]
        info[s] = dict(zero_total=sum(b.volume == 0 for b in bars),
                       zero_used=sum(b.volume == 0 for b in raw[s]),
                       events=sum(map(len, events[s].values())))
    btc = complete(raw["BTCUSDT"])[0]
    coins = {s: coin(s, bars, btc) for s, bars in raw.items() if bars}
    for s, cd in coins.items():
        info[s]["days"] = len(cd.keys)
        if not oos and any(not any(t + j * H4 in events[s] for j in range(6))
                           for t in cd.keys if t >= first):
            raise ValueError(f"{s} 完整日缺资金费")
    times = list(range(first, stop, H4))
    atr = cr.cr_atr_4h(btc, 14)
    keys = [b.open_ms for b in btc]
    guard, ranks = {}, {}
    for t in times[::6]:
        j = bisect_left(keys, t) - 1
        guard[int(date(t).replace("-", ""))] = atr[j] / btc[j].close if j >= 0 else math.nan
        ranks[t] = ranking(coins, t)
    return Market(coins, guard, events, times, ranks, info, oos)


def native_market(bundle, oos=False, paired=False):
    key = "oos" if oos else "main"
    coins = bundle["coins_" + key][40]
    lo = d.ms(OOS if oos else START)
    hi = d.ms(START) if oos else d.ms(END) + DAY + (0 if paired else H4)
    times = sorted({b.open_ms for cd in coins.values() for b in cd.b4h if lo <= b.open_ms < hi})
    return Market(coins, bundle["btc_atrp_" + key], {} if oos else bundle["funding_main"],
                  times, {}, {}, oos)


def admit(book, log, o, price, t, i, cash, cfg, plan, mult):
    total, same, dc = plan.limits
    p = book.get(o.sym)
    peers = [v for s, v in book.items() if s != o.sym]
    count = sum(v.d == o.d for v in peers)
    if (t != o.time + H4 or len(peers) >= total or count >= same
            or (o.eng == "DC" and sum(v.eng == "DC" for v in peers) >= dc)):
        return
    avail = cash * 3 - sum(v.notional for v in book.values())
    if avail <= 50:
        return
    room = min(cash * .714 - (p.notional if p else 0.), avail)
    eff = (cfg.risk_pct * mult * cfg.same_dir_scales[min(count, 2)]
           * (cfg.dc_risk_mult if o.eng == "DC" else 1.)
           * (cfg.short_risk_mult if o.d < 0 else 1.) * o.scale)
    risk = cash * eff * plan.risk_scale
    amount = d.size(o, p, price, risk, room, 20., d.BASE)
    if amount:
        d.fill(book, log, o, price, amount, risk, cash, t, i, d.BASE, amount * cfg.fee_side)


def stop(p, x, opening, b, native):
    if opening is not None:
        if p.d * (opening - x.cur_sl) <= 0:
            return opening, "SL_GAP"
        # 候选在开盘已越过止盈价时，不等待当柱高低价决定退出。
        if not native and x.tp > 0 and p.d * (opening - x.tp) >= 0:
            return opening, "TP"
    if b is None:
        return None
    if b.low <= x.cur_sl if p.d > 0 else b.high >= x.cur_sl:
        return x.cur_sl, "SL_HIT"
    if x.tp > 0 and (b.high >= x.tp if p.d > 0 else b.low <= x.tp):
        return (max(b.open, x.tp) if p.d > 0 else min(b.open, x.tp)), "TP"
    return None


def throttle(eq, peak, cfg):
    dd = (peak - eq) / peak
    if not cfg.dd_throttle:
        return 1.
    return cfg.m2 if dd >= cfg.d2 else cfg.m1 if dd >= cfg.d1 else 1.


def transfer(v, xs, w, v_margin, xs_margin):
    total = v + xs
    if total <= 0 or abs(xs - total * w) < .05 * total:
        return 0.
    return max(-max(0., xs - xs_margin), min(total * w - xs, max(0., v - v_margin)))


def targets(rank, prices, plan):
    pool = [s for s in list(rank)[:plan.k] if s in prices and math.isfinite(rank[s][1])
            and rank[s][2] > 0]
    pool.sort(key=lambda s: (-rank[s][1], s))
    n = plan.side_n
    weights = {}
    if len(pool) >= 2 * n:
        for side, group in [(1, pool[:n]), (-1, pool[-n:])]:
            inv = {s: 1 / rank[s][2] for s in group}
            total = sum(inv.values())
            weights.update({s: side * .5 * v / total for s, v in inv.items()})
    return weights


class Cross:
    """按批次独立记数量，共享 XS 权益。跨批反向持仓不轧差。"""
    def __init__(self, plan, fee):
        self.plan, self.fee = plan, fee
        self.eq = 10000. * plan.w_xs
        self.batches = [{} for _ in range(plan.rebal_days)]
        self.cost = self.funding = 0.
        self.trades = 0

    def holdings(self):
        for batch in self.batches:
            yield from batch.items()

    def margin(self, mark):
        return sum(abs(q) * mark[s] for s, q in self.holdings()) / 5

    def trade(self, batch, desired, prices):
        for s in sorted(batch.keys() | desired.keys()):
            if s not in prices:
                continue
            q = desired.get(s, 0.)
            delta = q - batch.get(s, 0.)
            cost = abs(delta) * prices[s] * self.fee
            self.cost += cost
            self.eq -= cost
            self.trades += int(delta != 0.)
            if q:
                batch[s] = q
            else:
                batch.pop(s, None)

    def rebalance(self, day, rank, prices, mult):
        w = targets(rank, prices, self.plan)
        idx = day % len(self.batches)
        if not w:
            for batch in self.batches:
                self.trade(batch, {}, prices)
            return
        budget = max(0., self.eq) * self.plan.gross * mult / len(self.batches)
        self.trade(self.batches[idx], {s: budget * a / prices[s] for s, a in w.items()}, prices)

    def close_bar(self, bars, marks, events, t, opens):
        worst = self.eq
        for s, q in self.holdings():
            b = bars.get(s)
            # 旧仓已计开盘跳空。按调仓后数量从开盘盯回末次有效价，避免重复计价。
            start = opens[s] if s in opens else marks[s]
            close = b.close if b else marks[s]
            adverse = (b.low if q > 0 else b.high) if b else close
            payment = sum(q * close * r for r in events[s].get(t, ()))
            self.funding += payment
            self.eq += q * (close - start) - payment
            worst += q * (adverse - start) - payment
        return worst

    def liquidate(self, marks):
        for batch in self.batches:
            self.trade(batch, {}, marks)


def replay(market, plan, *, raw=False, sl=.002, extra=0., fee=.00075, trace=False):
    native = plan.code in ("BASE", "BASE_A1")
    coupled = plan.code == C
    cfg = d.crypto_cfg(market.oos and native, raw, sl_slip=sl, extra_all_exit_slip=extra,
                       max_same_dir=plan.limits[1], dc_max_slots=plan.limits[2])
    coins = market.coins
    fixed = tuple(ref.OOS6 if market.oos else ref.CORE6)
    xs = Cross(plan, fee)
    cash, peak = 10000. - xs.eq, 10000.
    active, marks, last, pending = {}, {}, {}, []
    log = d.Journal()
    latched = False
    mult, prev, prev_x = 1., peak, xs.eq
    min_x = min_total = 1.
    daily, free, curve, history, exposure, legs = {}, {}, [], [], [], {}
    funding = flows = 0.
    transfers = 0
    pool = ()
    for step, t in enumerate(market.times):
        midnight = t % DAY == 0
        if native or midnight or step == 0:
            ds = date(t)
            if native:
                pool = tuple(coins)
            elif coupled:
                pool = fixed
            elif ds.endswith("-01") or step == 0:
                pool = tuple(list(market.ranks[t])[:plan.k])
        if native:
            bars = {s: cd.b4h[i] for s, cd in coins.items() if (i := cd.idx4h.get(t)) is not None}
            opens = {s: b.open for s, b in bars.items()}
        else:
            opens = {s: cd.opens[t] for s, cd in coins.items() if t in cd.opens}
            for s, price in opens.items():
                marks.setdefault(s, price)
        mtm = cash
        for s, p in active.items():
            if s in opens or not native:
                opening = opens[s] if s in opens else marks[s]
                mtm += p.d * p.qty * (opening - p.entry)
        shift = 0.
        if coupled and not latched:
            for s, q in xs.holdings():
                if s in opens:
                    xs.eq += q * (opens[s] - marks[s])
            if midnight:
                if ds.endswith("-01"):
                    valuation = {**marks, **opens}
                    shift = transfer(mtm, xs.eq, plan.w_xs,
                                     sum(p.qty * valuation[s] for s, p in active.items()) / 5,
                                     xs.margin(valuation))
                    cash -= shift
                    xs.eq += shift
                    flows += shift
                    transfers += int(shift != 0.)
                xs.rebalance(step // 6, market.ranks[t], opens, mult)
        elif not coupled:
            mult = throttle(mtm, peak, cfg)

        for o in sorted(pending, key=lambda x: -x.score):
            if not latched and o.sym in pool and o.sym in opens:
                # 挂单来自上一根已确认柱，入场序号不依赖本柱能否收全。
                idx = coins[o.sym].idx4h
                i = idx[t] if native else idx[o.time] + 1
                admit(active, log, o, opens[o.sym], t, i, cash, cfg, plan, mult)
        pending = []
        if not native:
            bars = {s: cd.b4h[i] for s, cd in coins.items() if (i := cd.idx4h.get(t)) is not None}
        worst_v = cash
        for s, p in list(active.items()):
            b = bars.get(s)
            if not native:
                payment = sum(p.d * p.notional * r for r in market.events[s].get(t, ()))
                cash -= payment
                p.net -= payment
                funding += payment
                extreme = (b.low if p.d > 0 else b.high) if b else marks[s]
                worst_v += p.d * p.qty * (extreme - p.entry) - payment
            match_bar = b if native or b is not None else coins[s].short_bars.get(t)
            for x in list(p.tranches):
                hit = stop(p, x, opens.get(s), match_bar, native)
                if hit:
                    exit_ms = match_bar.close_ms if match_bar is not None else t + H4 - 1
                    cash += d.settle(p, x, hit[0], exit_ms, hit[1], cfg, log,
                                     market.events.get(s) if native else None)
            if not p.tranches:
                del active[s]
        if coupled:
            worst_x = xs.close_bar(bars, marks, market.events, t, opens)
            min_x = min(min_x, worst_x / prev_x if prev_x > 0 else 0.)
            min_total = min(min_total, (worst_x + worst_v) / prev if prev > 0 else 0.)
        for s, b in bars.items():
            marks[s] = b.close
        v, gross, long, risk = cash, 0., 0., 0.
        for s, p in active.items():
            price = marks[s] if s in bars or not native else p.entry
            v += p.d * p.qty * (price - p.entry)
            gross += p.qty * price
            long += (p.d > 0) * p.qty * price
            risk += sum(x.qty * max(0., p.d * (price - x.cur_sl)) for x in p.tranches)
            p.mark(price, t + H4 - 1, log)
        eq = v + xs.eq
        peak = max(peak, eq)
        if not latched and cfg.breaker_dd and (peak - eq) / peak >= cfg.breaker_dd:
            latched = True
            if coupled:
                for s, p in active.items():
                    for x in list(p.tranches):
                        cash += d.settle(p, x, marks[s], t + H4 - 1, "BREAKER", cfg, log)
                active.clear()
                xs.liquidate(marks)
                v, gross, long, risk = cash, 0., 0., 0.
                eq = v + xs.eq
                min_total = min(min_total, eq / prev)
                min_x = min(min_x, xs.eq / prev_x if prev_x > 0 else 0.)
        if coupled:
            mult = throttle(eq, peak, cfg)
            legs[ds] = (v, xs.eq, flows, marks["BTCUSDT"])
        prev, prev_x = eq, xs.eq
        daily[ds] = eq
        free[ds] = max(0., eq - gross / 5. - xs.margin(marks)) / max(eq, 1e-9)
        curve.append(eq)
        log.slot_bars += len(active)
        exposure.append((risk / v, len(active), gross / v,
                         max(long, gross - long) / gross if gross else 0.))
        for s, p in active.items():
            if s in bars:
                b, cd = bars[s], coins[s]
                i = cd.idx4h[t]
                g.trail(p, g.BASE, b.high, b.low, b.close, cd.atr14[i], math.nan, i)
        if not latched:
            for s in pool:
                if s not in bars:
                    continue
                cd = coins[s]
                i = cd.idx4h[t]
                if i - last.get(s, -4) < 4:
                    continue
                o = d.crypto_signal(cd, i, active.get(s), d.BASE, cfg, market.btc)
                if o:
                    last[s] = i
                    pending.append(o)
        if trace:
            history.append((pool, tuple(pending), eq, peak, mult, latched, cash, xs.eq, shift,
                            tuple(tuple(sorted(b.items())) for b in xs.batches)))
    diag = {name: dict(mean=float(np.mean(x)), p95=float(np.percentile(x, 95)), maximum=max(x))
            for name, x in zip(("risk", "slots", "gross", "direction"), zip(*exposure))}
    r = d.result(plan, cfg, list(daily), list(daily.values()), latched, log, active,
                 _free_frac=list(free.values()), _4h_eq=curve, _times=market.times, _trace=history,
                 _legs=legs, diagnostics=diag, min_xs=min_x, min_total=min_total,
                 loss_xs=1-min_x, loss_total=1-min_total, transfers=transfers,
                 xs_trades=xs.trades, xs_cost=xs.cost, xs_funding=xs.funding)
    r["net_funding_usd"] += funding + xs.funding
    return r


def exact(a, b, *fields):
    if not a["_dates"] or a["_dates"] != b["_dates"]:
        raise ValueError("基线日期不匹配")
    for k in ("_eq", *fields):
        if not a[k] or a[k] != b[k] or not np.isfinite(a[k]).all():
            raise ValueError(f"基线偏差 {k}")
    for k in ("trades", "trips", "rebal_count"):
        if a.get(k) != b.get(k):
            raise ValueError(f"基线计数偏差 {k}")
    return 0.


def us_pair(data, pool, model, start, end, raw=False):
    cfg = d.us_cfg(pool == g.POOLS["PIT"], raw)
    q = data["QQQUSDT"]
    args = (ref.make_us_pools(data)[pool], q, *cr.build_clean_us_macro(q, data["VIX"]),
            cr.build_clean_spy_r63(data["SPYUSDT"]), cfg, start, end)
    oracle = ref.run_us_a1_h1(*args, a1_cap_mult=1.5) if model.a1 else cr.run_clean_us(*args)
    leg = g.us_run(data, pool, model, start=start, end=end, cfg=cfg)
    exact(oracle, leg, "_idle_frac")
    return oracle, leg


def describe(r):
    return dict(start=r["_dates"][0], end=r["_dates"][-1], days=len(r["_dates"]),
                **{k: v for k, v in r.items() if not k.startswith("_") and k in (
                    "trips", "trades", "cagr_pct", "maxdd_pct", "ret_pct", "net_funding_usd",
                    "min_xs", "min_total", "loss_xs", "loss_total", "diagnostics",
                    "xs_cost", "xs_funding", "xs_trades", "transfers", "rebal_count")})


def certify_native(bundle, data):
    output = {}
    for model in (g.BASE, g.BASE_A1):
        record = {}
        original, actual = [], []
        for oos in (True, False):
            m = native_market(bundle, oos)
            a = cr.run_clean_crypto({40: m.coins}, m.btc, m.events, d.ms(OOS if oos else START),
                                    d.ms(START if oos else "2027-01-01"), d.crypto_cfg(oos))
            b = replay(m, Plan(model.code, slots=3))
            error = exact(a, b, "_4h_eq", "_free_frac")
            record["OOS6" if oos else "CORE6"] = dict(max_abs_diff=error, bars=len(m.times),
                                                       **describe(b))
            original.append(a)
            actual.append(b)
        for term, start in g.TERMS.items():
            ca, cb = [d.splice(*pair) if term == "89" else pair[-1] for pair in (original, actual)]
            for name, pool in g.POOLS.items():
                u, v = us_pair(data, pool, model, start, "2026-12-03")
                a = cr.run_clean_joint(u["_dates"], u["_eq"], u["_idle_frac"], ca["_dates"],
                                       ca["_eq"], ca["_free_frac"], start, fix_lagged_idle_yield=True)
                b = g.joint(v, cb, start)
                record[name + "_" + term] = dict(max_abs_diff=exact(a, b), us_error=0., **describe(b))
        output[model.code] = record
    return output


def comparison(base, candidate):
    delta = d.difference(base, candidate)
    if not delta.valid or len(base["_dates"]) < 2:
        raise ValueError("配对日期或净值无效")
    return dict(**asdict(delta), base=describe(base), candidate=describe(candidate))


def cost_cases(plan):
    return {label + (f"/XS{fee}" if plan.code == C else ""): (label, fee / 10000)
            for label in FEES for fee in ((15, 25) if plan.code == C else (7.5,))}


def finite(value):
    if isinstance(value, dict):
        return bool(value) and all(map(finite, value.values()))
    if isinstance(value, (list, tuple)):
        return bool(value) and all(map(finite, value))
    if isinstance(value, str):
        return bool(value)
    return isinstance(value, (float, int)) and math.isfinite(value)


def redlines(plan, row, defensive=False):
    """每轨独立判定。缺项、重复、非有限、样本或日历错误整轨拒绝。"""
    fail = dict(gates=[False] * 7, votes=0, passed=False)
    try:
        if plan not in CENTERS or not finite(row) or row["params"] != asdict(plan) or row["us_error"] != 0.:
            return fail
        j, o, m = row["joint"], row["oos"], row["main"]
        costs, stress, points = row["friction"], row["stress"], row["grid"]
        if (set(j) != set(g.SHORT + g.LONG) or set(costs) != set(cost_cases(plan))
                or set(stress) != set(g.POOLS) or len(points) != 12
                or [v["params"] for v in points] != list(map(asdict, grid(plan)))):
            return fail
        for point in points:
            if set(point["joint"]) != set(g.SHORT):
                return fail
            if point["params"] == row["params"] and point["joint"] != {k: j[k] for k in g.SHORT}:
                return fail
        pairs = [m, o, *j.values(), *costs.values(),
                 *(v for pt in points for v in pt["joint"].values())]
        for x in pairs:
            a, b = x["base"], x["candidate"]
            if (a["days"] < 2 or any(a[k] != b[k] for k in ("days", "start", "end"))
                    or x["trips"] != b.get("trips", 0) - a.get("trips", 0)):
                return fail
        if any(not {"cagr", "mdd", "trips"} <= x.keys() for x in pairs):
            return fail
        if any("trips" not in x[k] for x in (m, o, *costs.values()) for k in ("base", "candidate")):
            return fail
        required = {"p_win", "delta_p50", "delta_p95", "delta_p99", "delta_trip", "delta_median"}
        if any(s["runs"] != SAMPLE["runs"] or not required <= s.keys() for s in stress.values()):
            return fail

        def joint_ok(x, short):
            if defensive:
                return x["mdd"] <= (-1. if short else -.5) and x["cagr"] >= -.30
            return x["cagr"] >= (.30 if short else 0.) and (not short or x["mdd"] <= .20)

        def improved(x):
            return x["mdd"] <= -.50 and x["cagr"] >= -.30 if defensive else x["cagr"] > 0.

        def safe(x):
            if plan.code != C:
                return True
            candidate = x["candidate"]
            return all(not isinstance(v, bool) and isinstance(v, (int, float))
                       and math.isfinite(v) and v > .2
                       for v in (candidate.get("min_xs"), candidate.get("min_total")))

        def neighbor(x):
            return x["mdd"] < 0 and x["cagr"] >= -.50 if defensive else x["cagr"] > 0

        def paths(x):
            if defensive:
                return (max(x["delta_p50"], x["delta_p95"], x["delta_p99"]) <= -.50
                        and x["delta_trip"] <= 0 and x["delta_median"] >= -.30)
            return x["p_win"] >= .85 and x["delta_p99"] <= 0 and x["delta_trip"] <= 0

        votes = sum(all(neighbor(v) for v in pt["joint"].values())
                    for pt in points if pt["params"] != row["params"])
        win = row["winner"]
        gates = [all(joint_ok(x, k in g.SHORT) for k, x in j.items()),
                 o["trips"] <= 0 and safe(o) and (
                     improved(o) if defensive else o["cagr"] >= 0 and o["mdd"] <= .5),
                 all(improved(x) and x["trips"] <= 0 and safe(x) for x in costs.values()),
                 improved(m) and m["trips"] <= 0 and joint_ok(j["PIT_59"], True) and safe(m),
                 win["k"] > 0 and win["loss"] <= .05,
                 all(neighbor(j[k]) for k in g.SHORT) and votes >= 8,
                 all(map(paths, stress.values()))]
        return dict(gates=gates, votes=votes, passed=all(gates))
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        return fail


def month_retention(base, candidate):
    def returns(r):
        months = {}
        for ds, eq in zip(r["_dates"], r["_eq"]):
            months[ds[:7]] = eq
        last = 10000.
        for k, v in months.items():
            months[k], last = v / last - 1, v
        return months

    a, b = returns(base), returns(candidate)
    keys = sorted(a, key=a.get, reverse=True)[:math.ceil(.05 * len(a))]
    return dict(months=keys, ratio=sum(b[k] for k in keys) / sum(a[k] for k in keys))


def correlations(main, us):
    # 剔除内部划转，按 UTC 自然日对齐。美股休市收益为零。
    u = dict(zip(us["_dates"], us["_eq"]))
    last = None
    rows = []
    for ds, (v, x, flows, btc) in main["_legs"].items():
        stock = u.get(ds, last[-1] if last else 10000.)
        if last:
            shift = flows - last[2]
            rows.append([(x-shift) / last[1]-1, (v+shift) / last[0]-1,
                         btc / last[3]-1, stock / last[4]-1])
        last = v, x, flows, btc, stock
    return np.corrcoef(rows, rowvar=False).tolist()


def fingerprints():
    files = [PIT / "manifest.json", *PIT.glob("*.csv"), *SPOT.glob("oos18_*_4h.csv"),
             *(SPOT / f"funding_{s}.csv" for s in ref.CORE6),
             *(ref.DATA_CRYPTO_4H / f"crypto_{s}_4h.csv" for s in ref.CORE6),
             cr.DATA_US_27Y / "meta_27y.json", *cr.DATA_US_27Y.glob("*.csv")]
    return {p.relative_to(HERE).as_posix(): sha256(p.read_bytes()).hexdigest() for p in sorted(files)}


def study():
    print("核验原生双基线", flush=True)
    bundle = ref.load_crypto_bundle()
    data = cr.load_all_clean_us_data()
    native = certify_native(bundle, data)
    print("读取本地永续与样本外数据", flush=True)
    market, spot = load_market(), load_market(True)
    v6, o6 = native_market(bundle, paired=True), native_market(bundle, True)
    plan = Plan("BASE_A1", slots=3)
    base, oos = replay(v6, plan), replay(o6, plan)
    friction = {k: replay(v6, plan, sl=sl, extra=ex) for k, (sl, ex) in FEES.items()}
    us = {name+"_"+term: us_pair(data, pool, g.BASE_A1, start, END)[1]
          for term, start in g.TERMS.items() for name, pool in g.POOLS.items()}
    raw_us = {k: us_pair(data, pool, g.BASE_A1, START, END, True)[1] for k, pool in g.POOLS.items()}
    sampler = g.Sampling(SAMPLE["runs"])

    def sample(r):
        return {k: sampler.paths(dict(us=u, crypto=r, joint=g.joint(u, r, START)))
                for k, u in raw_us.items()}

    def joint(r, old=None):
        legs = {"59": r}
        if old is not None:
            legs["89"] = d.splice(old, r)
        return {k: g.joint(u, legs[k[-2:]], g.TERMS[k[-2:]]) for k, u in us.items() if k[-2:] in legs}

    reference, boot = joint(base, oos), sample(replay(v6, plan, raw=True))
    rows = {}
    for center in CENTERS:
        print("认证", center.code, flush=True)
        main, old = replay(market, center), replay(spot, center)
        joints = {k: comparison(reference[k], r) for k, r in joint(main, old).items()}
        costs = {}
        for key, (label, fee) in cost_cases(center).items():
            sl, ex = FEES[label]
            costs[key] = comparison(friction[label], replay(market, center, sl=sl, extra=ex, fee=fee))
        points = []
        for p in grid(center):
            r = main if p == center else replay(market, p)
            points.append(dict(params=asdict(p), main=describe(r),
                               joint={k: comparison(reference[k], v) for k, v in joint(r).items()}))
        sims = sample(replay(market, center, raw=True))
        winner = d.winner_check(base, main)
        row = dict(params=asdict(center), limits=center.limits, us_error=0., joint=joints,
                   main=comparison(base, main), oos=comparison(oos, old), grid=points,
                   friction=costs, winner=winner,
                   stress={k: g.compare_paths(boot[k], sims[k]) for k in boot})
        if center.code == C:
            row.update(months=month_retention(base, main),
                       correlations={k: correlations(main, us[k+"_59"]) for k in g.POOLS},
                       sensitivity={str(n): describe(main if n == 3 else replay(
                           market, replace(center, rebal_days=n))) for n in (1, 3, 5)})
        attack, defense = redlines(center, row), redlines(center, row, True)
        row.update(attack=attack, defense=defense, go=attack["passed"] or defense["passed"])
        rows[center.code] = row
    warm = {s: dict(pit=sum(t < d.ms(START) for t in market.coins[s].keys),
                    native=sum(b.open_ms < d.ms(START) for b in v6.coins[s].b1d)) for s in ref.CORE6}
    settings = dict(core6=ref.CORE6, oos6=ref.OOS6, friction=FEES, xs_cost=[.00075, .0015, .0025],
                    slots=[3, 4, 6, 8], caps=[.714, 3.], risk=.0143, pit_days=64, dv_days=30,
                    h1=[[.18, .65], [.28, .35]], breaker=.40, drift=.05, synthetic_8h=.0001,
                    xs_factor="MOM_VOLADJ_14D", xs_weight="inverse_atrp14", funding_jitter_ms=60000)
    return dict(schema="dir_c_pit_phase1_v1", settings=settings,
                data=fingerprints(), native=native, warmup=warm,
                calendar=[OOS, START, END], sample=dict(**SAMPLE, days=len(sampler.calendar),
                indices_sha256=sha256(sampler.indices.tobytes()).hexdigest()),
                markets={k: dict(info=m.info, eligible=[len(v) for v in m.ranks.values()])
                         for k, m in (("main", market), ("oos", spot))}, centers=rows)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def package(payload):
    return dict(payload=payload, sha256=sha256(canonical(payload).encode()).hexdigest())


def verify(path, recomputed):
    def unique(items):
        obj = dict(items)
        if len(obj) != len(items):
            raise ValueError("重复字段")
        return obj

    saved = json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique)
    if canonical(saved) != canonical(package(recomputed)):
        raise ValueError("原始数据重算与留存结果不一致")


def report(r):
    def fmt(x):
        return f"{x:+.4f}"

    def flags(v):
        return "、".join(str(i) for i, ok in enumerate(v["gates"], 1) if not ok) or "无"

    results = r["centers"]
    passed = [k for k, v in results.items() if v["go"]]
    lines = ["# 方向 C 加密盘结构性扩容认证", "",
             "2026 年 12 月 22 日 · 阶段一 · 离线洁净室研究", "",
             "## 结论", "", ("获通过的中心为 " + "、".join(passed) if passed else
             "**三个中心均未通过认证。** 没有单一轨道同时满足全部七条红线。"),
             "所有差值均为候选减 BASE_A1。年化收益和最大回撤差值以百分点计，回撤用正数表示。"
             "表中数字仅作展示，判定使用未舍入值。", "",
             "| 中心 | 进攻未过红线 | 防守未过红线 | 进攻邻点 | 防守邻点 | 结论 |",
             "|---|---|---|---:|---:|---|"]
    for k, v in results.items():
        a, b = v["attack"], v["defense"]
        lines.append(f"| {k} | {flags(a)} | {flags(b)} | {a['votes']}/11 | {b['votes']}/11 | "
                     f"{'通过' if v['go'] else '未通过'} |")
    lines += ["", "## 样本、复现与限制", "",
              "原生 BASE 与 BASE_A1 均保留 2026-12-03 首根四小时柱。逐日和逐柱权益、"
              "交易及熔断次数、闲置比例、两池两期限联合净值和再平衡次数均已逐项比对，最大绝对误差为 0.0。"
              "配对使用同一条经独立校验的 BASE_A1 美股曲线，误差为 0.0。", "",
              "配对均截至 2026-12-02 UTC 日末。长样本先用 2018 至 2020 年现货代理，再从 2021-01-01 "
              "接入独立起跑的永续段。短样本从该切点起跑。美股和加密权重为 65% 与 35%，不计生息。"
              "34 币永续母池仍有幸存者偏差。样本外仅有 10 币现货，采用每八小时一个基点合成资金费，"
              "不能充分检验 34 币池的流动性排序。", "",
              "| 样本 | 天数 | 最少至最多合格币数 | 不足十二币的天数 |",
              "|---|---:|---:|---:|"]
    for k, name in [("main", "永续"), ("oos", "样本外")]:
        n = r["markets"][k]["eligible"]
        lines.append(f"| {name} | {len(n)} | {min(n)} 至 {max(n)} | {sum(i < 12 for i in n)} |")
    ton = r["markets"]["main"]["info"]["TONUSDT"]
    lines += ["", f"TONUSDT 自 2026-06-23 12:00 UTC 起全文件有 {ton['zero_total']:,} 根零量占位柱，"
              f"配对窗口内有 {ton['zero_used']} 根。候选开盘按正有限开盘价和此前已确认的状态撮合挂单、"
              "处理跳空和调仓。残柱或零量柱不撤销已发生的开盘成交，收柱时按末次有效收盘价估值，"
              "不计入完整日、不推进移动止损或生成信号。正量且价格合法的短柱按实际高低价检查既有止损、"
              "止盈，盘中触发按实际收柱时间记账。零量柱忽略盘中价格，确认零量后暂停开盘交易，恢复有效收柱后解除。"
              "完整日按六根足时、合法且正量的柱累计，缺日跳过。", "",
              "### 六币主段起跑前的预热差异", "",
              "| 标的 | 扩池数据完整日 | 原生数据日数 |", "|---|---:|---:|"]
    for k, z in r["warmup"].items():
        lines.append(f"| {k} | {z['pit']} | {z['native']} |")
    lines += ["", "原生六币保留原引擎结算与指标口径。候选预热差异会影响起跑信号，收益差不能全部归于扩池。"
              "候选按右闭四小时区间逐笔结算，整点前后六十秒内归整。v7 按入场名义、横截面按本柱收盘名义计费。"
              "样本外可用的上市前段历史仅用于指标预热。", "",
              "## 中心配对结果", "",
              "| 中心 | 窗口 | 基线年化 % | 候选年化 % | 年化差 | 基线回撤 % | 候选回撤 % | 回撤差 | 熔断差 |",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for k, v in results.items():
        for label, x in {"主段": v["main"], "样本外": v["oos"], **v["joint"]}.items():
            a, b = x["base"], x["candidate"]
            lines.append(f"| {k.split('_')[0]} | {label} | {a['cagr_pct']:.3f} | {b['cagr_pct']:.3f} | "
                         f"{fmt(x['cagr'])} | {a['maxdd_pct']:.3f} | {b['maxdd_pct']:.3f} | "
                         f"{fmt(x['mdd'])} | {x['trips'] if 'trips' in a else '不适用'} |")
    lines += ["", "### 高摩擦与盘中压力", "",
              "SL40 将止损滑点设为 40 基点，SL20+EX10 将止损滑点设为 20 基点并对所有退出另收 10 基点。"
              "每个情景均配对相同 v7 摩擦的六币基线。C2 另外交叉施加横截面单边 15 或 25 基点。"
              "盘中按多头最低价、空头最高价分别估值，反向批次不抵销，以前柱末权益为分母。", "",
              "| 中心 | 情景 | 年化差 | 回撤差 | 熔断差 | 横截面最低权益 | 合并最低权益 |",
              "|---|---|---:|---:|---:|---:|---:|"]
    for k, v in results.items():
        for label, x in v["friction"].items():
            b = x["candidate"]
            worst = f"{b['min_xs']:.3%} | {b['min_total']:.3%}" if k == C else "不适用 | 不适用"
            lines.append(f"| {k.split('_')[0]} | {label} | {fmt(x['cagr'])} | {fmt(x['mdd'])} | "
                         f"{x['trips']} | {worst} |")
    lines += ["", "### 赢家与风险敞口", "",
              "以基线已平仓生命周期归一化盈利最高的前 5% 为窗口，逐币、方向、引擎匹配候选真实 v7 损益。"
              "以下主段诊断按四小时统计，括号内为第 95 百分位。方向集中度取较大方向名义占比，空仓记零。", "",
              "| 中心 | 赢家损失率 | 在险敞口 | 并发槽位 | 总名义倍数 | 方向集中度 |", "|---|---:|---:|---:|---:|"]
    for k, v in results.items():
        z = v["main"]["candidate"]["diagnostics"]
        values = [f"{z[s]['mean']:.4f}（{z[s]['p95']:.4f}）" for s in ("risk", "slots", "gross", "direction")]
        lines.append(f"| {k.split('_')[0]} | {v['winner']['loss']:.3%} | " + " | ".join(values) + " |")
    c = results[C]
    main = c["main"]["candidate"]
    lines += ["", "C1A 每月初取前十二币、六槽，C1B 用八槽和 0.75 倍风险。调出后不加仓，原止损止盈继续。"
              "C2 的 v7 使用固定六币，横截面每日按前十五币中十四日波动调整动量选多空各三币，"
              "逆百分比波幅加权，三批错峰。合并回撤触发下一柱降档或当柱永久熔断。", "",
              f"C2 主段内部调拨 {main['transfers']} 次，横截面与合并最低权益为 {main['min_xs']:.3%}、"
              f"{main['min_total']:.3%}，最大单柱浮亏为 {main['loss_xs']:.3%}、{main['loss_total']:.3%}。"
              f"按基线最高收益的前 5% 月份（{'、'.join(c['months']['months'])}）计算，"
              f"合并月收益之和除以基线同期之和为 {c['months']['ratio']:.3%}。", "",
              "| 调仓周期（天） | 年化收益 | 最大回撤 | 熔断次数 |", "|---:|---:|---:|---:|"]
    for n, x in c["sensitivity"].items():
        lines.append(f"| {n} | {x['cagr_pct']:.3f}% | {x['maxdd_pct']:.3f}% | {x['trips']} |")
    for pool, matrix in c["correlations"].items():
        lines += ["", f"**{pool} 日收益相关系数**（扣除内部划转，美股休市记零）", "",
                  "| 子腿 | 横截面 | v7 | BTC | 美股 |", "|---|---:|---:|---:|---:|"]
        for name, row in zip(("横截面", "v7", "BTC", "美股"), matrix):
            lines.append("| " + name + " | " + " | ".join(f"{x:.4f}" for x in row) + " |")
    lines += ["", "## 耦合压测", "",
              "两腿独立从 2021 年起跑，历史回放关闭降档与熔断，在路径中重新施加。两池共享种子 20261213，"
              "每条路径按三十天块抽取 1,825 天，共 5,000 条。熔断概率差以百分点计。", "",
              "| 中心 | 池 | 胜率 | 回撤中位差 | 回撤第 95 百分位差 | 回撤第 99 百分位差 | 熔断概率差 | 年化中位差 |",
              "|---|---|---:|---:|---:|---:|---:|---:|"]
    for k, v in results.items():
        for label, x in v["stress"].items():
            lines.append(f"| {k.split('_')[0]} | {label} | {x['p_win']:.2%} | {fmt(x['delta_p50'])} | "
                         f"{fmt(x['delta_p95'])} | {fmt(x['delta_p99'])} | {fmt(x['delta_trip']*100)} | "
                         f"{fmt(x['delta_median'])} |")
    lines += ["", "完整参数、各中心十二点原始指标、赢家窗口、文件与抽样指纹见 "
              "[认证结果](../backtest/results_dir_c_crypto_pit_expansion.json)。复核从原始数据重新计算，逐字段核对。"]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    payload = study()
    if args.verify:
        verify(RESULT, payload)
        print("完整重算一致，未覆盖留存结果")
    else:
        body = json.dumps(package(payload), ensure_ascii=False, allow_nan=False, indent=2)
        document = report(payload)
        RESULT.write_text(body + "\n", encoding="utf8", newline="\n")
        REPORT.write_text(document, encoding="utf8", newline="\n")
        print("已生成结果和中文报告")
    for code, row in payload["centers"].items():
        print(code, "通过" if row["go"] else "未通过")
