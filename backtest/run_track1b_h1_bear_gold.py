"""Track 1B 洁净室。仅使用本地已归档行情，生成或只读复核认证结果。"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import asdict, dataclass, replace
from datetime import date
from itertools import product
from pathlib import Path
from statistics import pstdev

import numpy as np

if __package__:
    from . import run_growth_frontier_cert as g
else:
    import run_growth_frontier_cert as g

cr, ref, d = g.cr, g.ref, g.d
RESULT = Path(__file__).with_name("results_track1b_h1_bear_gold.json")
TWO, BEAR, VOL = ("T1B_GOLD_H1_" + x for x in ("TWO_STATE", "BEAR_ONLY", "VOLCAP"))
REASONS = ("breaker", "regime_bull", "h1_tier2", "ema_exit", "bear_exit", "sat_funding", "rebalance_trim")
RATES = {"pure": 0., "idle2": .02}
LEGACY, PIT = "LEGACY_27Y", g.POOLS["PIT"]
RUNS, DAYS, BLOCK, SEED = 5000, 1825, 30, 20261213
# 联合日历首个共同收盘为起点，次日起按自然日计收益。
SAMPLE_DAYS = (date(2026, 12, 3) - date(2021, 1, 4)).days


@dataclass(frozen=True)
class Model:
    code: str
    a1_enabled: bool
    use_t1b_order: bool
    gold_enabled: bool
    length: int = 100
    def_mult: float = .50
    vol_tgt: float = .15


BASE = Model("BASE", False, False, False)
BASE_A1 = Model("BASE_A1", True, False, False)
BASE_A1_ORDER = Model("BASE_A1_ORDER", True, True, False)
BASELINES = {m.code: m for m in (BASE, BASE_A1, BASE_A1_ORDER)}
CENTERS = {k: Model(k, True, True, True) for k in (TWO, BEAR, VOL)}


def grid(m):
    levels = (.12, .15, .18) if m.code == VOL else (.30, .40, .50, .60)
    for length, level in product((50, 100, 150, 200), levels):
        yield (replace(m, length=length, vol_tgt=level) if m.code == VOL
               else replace(m, length=length, def_mult=level))


def hashes():
    meta = json.loads((g.OUT / "metadata.json").read_text(encoding="utf8"))
    out = {}
    for file, info in (("GOLD_27Y.csv", meta["assets"]["GOLD_27Y"]), ("raw_GLD.csv", meta["raw"]["GLD"])):
        digest = hashlib.sha256((g.OUT / file).read_bytes()).hexdigest()
        if digest != info["sha256"]:
            raise ValueError(f"行情摘要不一致 {file}")
        out[file] = digest
    return out


class Gold(g.Asset):
    def signal(self, ds, m):
        i = self.before(ds)
        trend = i >= m.length - 1 and self.close[i] > self.ema[i]
        scale = 1.
        if m.code == VOL and i >= 20:
            vol = pstdev(self.returns[i-20:i]) * math.sqrt(252)
            scale = min(1., m.vol_tgt / max(vol, 1e-6))
        return trend, scale


def h1(dd):
    return 1. if dd < .15 else (.50 if dd < .22 else 0.)


def drawdown(peak, equity):
    # 等价于 1 - equity/peak，避免 78/100 在 22% 边界的消减误差。
    return (peak - equity) / peak


class Book:
    """开盘账本。黄金净现金流单独记账，含腾资、被动清仓和全部费滑。"""
    def __init__(self, m, cfg, rows, cost):
        self.m, self.cfg, self.cost = m, cfg, cost
        self.gold = Gold(rows, m) if m.gold_enabled else None
        self.cash = self.peak = 10000.
        self.core = self.qty = self.gold_mv_at_trip = 0.
        self.first_trip_date = self.pending = None
        self.sells = dict.fromkeys(REASONS, 0)
        self.opens = self.tier1 = self.tier1_entries = self.gold_trades = 0
        self.dd = 0.
        self.history, self.fills = [], []

    def trip(self, dd, mv):
        if not self.first_trip_date and self.cfg.breaker_dd and dd >= self.cfg.breaker_dd:
            self.first_trip_date, self.gold_mv_at_trip = self.ds, mv

    def sell_gold(self, value, reason):
        if not self.qty or value <= 0:
            return
        if not self.tradable:
            if reason in REASONS[:5]:
                self.pending = self.pending or reason
            return
        mv = self.qty * self.price
        sold = min(value, mv)
        self.qty = 0. if sold == mv else self.qty - sold / self.price
        proceeds = sold * (1 - self.cost)
        self.cash += proceeds
        self.flow += proceeds
        self.sells[reason] += 1
        self.gold_trades += 1
        self.fills.append((self.ds, reason, -sold))

    def sell_core(self, value):
        if self.core and value > 0:
            mv = self.core * self.op
            sold = min(value, mv)
            self.core = 0. if sold == mv else self.core - sold / self.op
            self.cash += sold * (1 - self.cfg.slip_side) * (1 - self.cfg.fee_side)
            self.fills.append((self.ds, "qqq_sell", -sold))

    def begin(self, ds, op, sats):
        self.opens += 1
        self.ds, self.op, self.flow = ds, op, 0.
        self.price = self.gold.price(ds) if self.gold else 0.
        self.tradable = bool(self.gold and ds in self.gold.rows)
        mv = self.qty * self.price
        equity = self.cash + self.core * op + mv + sats
        dd = drawdown(self.peak, equity)
        prior = self.dd
        self.dd = dd if self.cfg.dd_throttle else 0.
        if self.gold and h1(prior) == 1. and h1(self.dd) == .50:
            self.tier1_entries += 1
        self.trip(dd, mv)
        if self.first_trip_date:
            self.sell_gold(math.inf, "breaker")
            if self.tradable:
                self.pending = None
            self.sell_core(math.inf)
        elif self.pending and self.tradable:
            self.sell_gold(math.inf, self.pending)
            self.pending = None
        return equity

    def fund(self, target):
        fee, slip = self.cfg.fee_side, self.cfg.slip_side
        need = target * (1 + fee)
        if need > self.cash:
            self.sell_gold((need - self.cash) / (1 - self.cost), "sat_funding")
        if need > self.cash:
            self.sell_core((need - self.cash) / ((1 - fee) * (1 - slip)))
        amount = min(target, self.cash / (1 + fee))
        if amount < 50:
            return 0.
        self.cash = max(0., self.cash - amount * (1 + fee))
        self.fills.append((self.ds, "sat_buy", amount))
        return amount

    def target(self, regime, frac, free):
        if not self.gold:
            return 0., None
        trend, scale = self.gold.signal(self.ds, self.m)
        mult = h1(self.dd)
        if mult == .50:
            self.tier1 += 1
        for forced, reason in ((self.first_trip_date, "breaker"), (regime == 2, "regime_bull"),
                               (mult == 0, "h1_tier2"), (not trend, "ema_exit"),
                               (self.m.code == BEAR and regime != -1, "bear_exit")):
            if forced:
                return 0., reason
        weight = 1. if self.m.code == BEAR else 1. - frac
        return free * weight * self.m.def_mult * scale * mult, None

    def rebalance(self, regime, frac, cap, sats):
        current = self.qty * self.price
        free = max(0., self.cash + self.core * self.op + current)
        band = .05 * free
        raw, forced = self.target(regime, frac, free)
        if forced:
            self.sell_gold(math.inf, forced)
        elif free and current - raw > band:
            self.sell_gold(current - raw, "rebalance_trim")

        share = min(frac, cap)
        diff = free * share - self.core * self.op
        if self.first_trip_date or share <= 0:
            self.sell_core(math.inf)
        elif free and abs(diff) > band:
            if diff < 0:
                self.sell_core(-diff)
            else:
                fee = self.cfg.fee_side
                buy = min(diff, self.cash / (1 + fee))
                if buy >= 50:
                    self.core += buy / (self.op * (1 + self.cfg.slip_side))
                    self.cash = max(0., self.cash - buy * (1 + fee))
                    self.fills.append((self.ds, "qqq_buy", buy))

        capped = min(raw, max(0., free - self.core * self.op))
        if self.tradable and raw > current and capped - current > band and self.cash > 0:
            buy = min(capped - current, self.cash / (1 + self.cost))
            self.qty += buy / self.price
            debit = buy * (1 + self.cost)
            self.cash = max(0., self.cash - debit)
            self.flow -= debit
            self.gold_trades += 1
            self.fills.append((self.ds, "gold_buy", buy))
        mv = self.core * self.op + sats + self.qty * self.price
        if not (self.cash >= 0 and 0 <= mv <= self.cash + mv):
            raise ValueError("开盘资金越界")
        self.history.append((self.ds, self.cash, self.core, self.qty, self.dd, self.pending))

    def diagnostics(self):
        return dict(order_opens=self.opens, gold_trades=self.gold_trades, sell_counts=self.sells,
                    first_trip_date=self.first_trip_date, gold_mv_at_trip=self.gold_mv_at_trip,
                    h1_tier1_days=self.tier1, h1_tier1_entries=self.tier1_entries,
                    h1_tier2_exits=self.sells["h1_tier2"],
                    min_open_cash=min(x[1] for x in self.history))


def us_run(data, pool="Q4_NEW34", m=BASE, *, start=None, end=ref.US_END, cfg=None, rows=None, cost=None):
    cfg = cfg or d.us_cfg(pool == PIT)
    control = g.BASE_A1 if m.a1_enabled else g.BASE
    if not m.use_t1b_order:
        if m.gold_enabled:
            raise ValueError("黄金需要新撮合分支")
        r = g.us_run(data, pool, control, start=start, end=end, cfg=cfg)
        total = [v / u - 1 for u, v in zip([10000.] + r["_eq"], r["_eq"])]
        r.update(gold_trades=0, order_opens=0, r_us_total=total, r_us_non_gold=total,
                 r_us_gold=[0.] * len(total))
        return r

    if m.gold_enabled and rows is None:
        raise ValueError("未提供黄金行情")
    book = Book(m, cfg, rows, cfg.fee_side + cfg.slip_side if cost is None else cost)
    previous, prev_gold = 10000., 0.
    gold_returns, other_returns, totals = [], [], []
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
    allowed = year = None
    sectors = cr.CUSTOM_8_SECTOR_MAP
    fee, slip = cfg.fee_side, cfg.slip_side

    def satellites(key):
        total = 0.
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            price = u.bars[i][key] if i is not None else p.entry
            total += p.qty * price
            if key == "close":
                p.mark(price, ds, log)
        return total

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        op = qb["open"]
        frac = shares[calendar[qi-1]] if qi else 1.
        if cfg.pit_mode == "PIT_TOP30_DV_ANNUAL" and year != qb["year"]:
            year = qb["year"]
            allowed = d.pit_top30(symbols, ds)
        regime = regimes[calendar[qi-1]] if qi else 2
        equity = book.begin(ds, op, satellites("open"))
        for sym, p in list(active.items()):
            u = by[sym]
            i = u.by_date.get(ds)
            price = u.bars[i]["open"] if i is not None else None
            book.cash += d.open_actions(p, price, ds, cfg, log)
            if not p.tranches:
                del active[sym]
        sat = satellites("open")
        latched = bool(book.first_trip_date)
        risk_mult = core_cap = 1.
        if book.dd >= cfg.d2:
            risk_mult, core_cap = cfg.r2, cfg.c2
        elif book.dd >= cfg.d1:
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
            amount = book.fund(target)
            if amount:
                d.fill(active, log, o, ent, amount, risk, equity, ds, i, d.BASE, amount * fee)
                sat += amount / ent * px
        pending = []
        book.rebalance(regime, frac, core_cap, sat)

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
                    book.cash += d.settle(p, x, min(b["open"], x.cur_sl), ds,
                                          "SL_GAP" if gap else "SL_HIT", cfg, log)
            if not p.tranches:
                del active[sym]
        mv = book.qty * book.gold.price(ds, True) if book.gold else 0.
        eq = book.cash + book.core * qb["close"] + satellites("close") + mv
        book.peak = max(book.peak, eq)
        book.trip(drawdown(book.peak, eq), mv)
        latched = bool(book.first_trip_date)
        totals.append(eq / previous - 1.)
        gold_returns.append((mv - prev_gold + book.flow) / previous)
        other_returns.append(((eq - mv) - (previous - prev_gold) - book.flow) / previous)
        if not abs(other_returns[-1] + gold_returns[-1] - totals[-1]) < 1e-12:
            raise ValueError(f"分腿收益不守恒 {ds}")
        previous, prev_gold = eq, mv
        log.slot_bars += len(active)
        log.qqq_weight_sum += book.core * qb["close"] / eq if eq > 0 else 0.
        if di and shares[ds] != shares[dates[di - 1]]:
            log.macro_switches += 1
        eqs.append(eq)
        idle.append(book.cash / max(eq, 1e-9))
        if latched:
            continue
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            if i is not None:
                g.trail(p, control, u.high[i], u.low[i], u.close[i], u.atr14[i], u.ema20[i], i)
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
    return d.result(m, cfg, dates, eqs, latched, log, active, _idle_frac=idle, _book=book,
                    r_us_non_gold=other_returns, r_us_gold=gold_returns, r_us_total=totals,
                    **book.diagnostics())


def simulate_paths(returns, indices, trace=None):
    """输入为按日对齐的非黄金、黄金、加密三列收益，按时间递推、路径维度向量化。"""
    r = np.asarray(returns, dtype=float)
    idx = np.asarray(indices)
    if (r.ndim != 2 or r.shape[1] != 3 or not np.isfinite(r).all()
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
    ru, rg, rc = np.ascontiguousarray(r.T)
    for ix in np.ascontiguousarray(idx.T):
        mult = np.where(dd >= second, .35, np.where(dd >= first, .65, 1.))
        mult[trips] = 0.
        gold_mult = np.where(dd[0] >= .22, 0., np.where(dd[0] >= .15, .50, 1.))
        gold_mult[trips[0]] = 0.
        effective = np.array([ru[ix] * mult[0] + rg[ix] * gold_mult, rc[ix] * mult[1]])
        if trace is not None:
            trace.append((mult[0].copy(), gold_mult.copy(), effective[0].copy()))
        factor = np.maximum(.01, 1. + effective)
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


def require(condition, message):
    if not condition:
        raise ValueError(message)


def indices(n):
    return d.block_indices(n, RUNS, DAYS, BLOCK, SEED)


def metadata(n):
    return dict(sha256=hashes(), seed=SEED, runs=RUNS, horizon=DAYS, block=BLOCK, sample_days=n,
                index_sha256=hashlib.sha256(indices(n).astype("<i4").tobytes()).hexdigest())


def describe(r):
    brief = d.brief(r)
    if "_book" in r:
        brief.update(r["_book"].diagnostics())
    return brief


def sample_rows(us, crypto):
    for leg in (us, crypto):
        cfg = leg["_cfg"]
        require(not (cfg.dd_throttle or cfg.breaker_dd or leg["trips"])
                and leg["_dates"][0].startswith("2021-01"), "抽样必须无锁存独立起跑")
    by_date = dict(zip(us["_dates"], zip(us["r_us_non_gold"], us["r_us_gold"], strict=True), strict=True))
    pairs = g.joint(us, crypto, g.TERMS["59"])["_paired"]
    rows = []
    for ds, total, _, rc, _ in pairs:
        other, gold = by_date.get(ds, (0., 0.))  # 美股休市日
        require(abs(other + gold - total) < 1e-12, "联合日历分腿错误")
        rows.append((other, gold, rc))
    return [p[0] for p in pairs], rows


class Study:
    def __init__(self):
        hashes()
        self.rows = g.load_defensive_asset_csv(g.OUT / "GOLD_27Y.csv")
        self.native = g.load_defensive_asset_csv(g.OUT / "raw_GLD.csv")
        self.data = cr.load_all_clean_us_data()
        bundle = ref.load_crypto_bundle()
        main = g.crypto_run(bundle)
        oos = g.crypto_run(bundle, oos=True)
        self.crypto = {"59": main, "89": d.splice(oos, main)}
        self.raw = g.crypto_run(bundle, cfg=d.crypto_cfg(raw=True))
        # 所有模型共享同一加密腿，独立用洁净室逐 4H 校对。
        errors = []
        for k, r, early in (("main", main, False), ("oos", oos, True)):
            clean = cr.run_clean_crypto(bundle["coins_" + k], bundle["btc_atrp_" + k],
                                        {} if early else bundle["funding_main"],
                                        d.ms("2018-01-01" if early else "2021-01-01"),
                                        d.ms("2021-01-01" if early else "2027-01-01"), d.crypto_cfg(early))
            for field in ("_eq", "_4h_eq", "_free_frac"):
                require(len(clean[field]) == len(r[field]) > 0, "加密时间轴不齐")
                errors.append(float(np.max(np.abs(np.subtract(clean[field], r[field])))))
            require(clean["_dates"] == r["_dates"] and clean["trades"] == r["trades"]
                    and clean["trips"] == r["trips"], "加密交易不一致")
        self.crypto_error = max(errors)
        require(self.crypto_error == 0., "加密腿漂移")
        self.calendar = None
        self.winners = None

    def us(self, m, pool, *, native=False, raw=False, start=None, end=ref.US_END, cost=None, **fees):
        return us_run(self.data, pool, m, start=start, end=end, cfg=d.us_cfg(pool == PIT, raw, **fees),
                      rows=self.native if native else self.rows, cost=cost)

    def combined(self, m, short=False):
        out = {}
        for term in (("59",) if short else g.TERMS):
            c, start = self.crypto[term], g.TERMS[term]
            for label, pool in g.POOLS.items():
                u = self.us(m, pool, start=start, end=c["_dates"][-1])
                for key, apr in RATES.items():
                    if not short or not apr:
                        out[f"{key}_{label}_{term}"] = describe(g.joint(u, c, start, apr))
        return out

    def paths(self, m, pool):
        u = self.us(m, pool, raw=True, start=g.TERMS["59"], end=self.raw["_dates"][-1])
        dates, rows = sample_rows(u, self.raw)
        if self.calendar is None:
            self.calendar = dates
            self.idx = indices(len(dates))
        require(dates == self.calendar, "耦合日历不一致")
        p = simulate_paths(rows, self.idx)
        # 保留成对终值供只读复核重新计胜，拒绝仅复用 JSON 内的胜率。
        return dict(**g.quantiles(p), final=p["final"].tolist(), runs=len(p["final"]))

    def case(self, m):
        print(m.code, flush=True)
        legs = {pool: self.us(m, pool) for pool in (*g.POOLS.values(), LEGACY)}
        if m == BASE_A1:
            self.winners = legs
        friction, native, paths = {}, {}, {}
        for label, pool in g.POOLS.items():
            for fee, slip in ((5, 15), (10, 10)):
                friction[f"{label}_{fee}+{slip}"] = describe(self.us(
                    m, pool, fee_side=fee / 10000, slip_side=slip / 10000))
            friction[label + "_GOLD_10+15"] = describe(self.us(m, pool, cost=.0025))
            native[label] = describe(self.us(m, pool, native=True, start="2005-01-03", end="2026-12-07"))
            paths[label + "_59"] = self.paths(m, pool)
        out = dict(model=asdict(m), legs={k: describe(v) for k, v in legs.items()},
                   joint=self.combined(m), native=native, friction=friction, paths=paths,
                   crisis=g.crisis(legs), max_abs_diff=self.crypto_error,
                   gold_trades=sum(v["gold_trades"] for v in legs.values()),
                   order_opens=sum(v["order_opens"] for v in legs.values()))
        if m.gold_enabled:
            out["winners"] = {k: d.winner_check(self.winners[p], legs[p]) for k, p in g.POOLS.items()}
        return out


def delta(base, row):
    require((base["start"], base["end"]) == (row["start"], row["end"]), "区间错位")
    result = dict(cagr=row["cagr_pct"] - base["cagr_pct"], mdd=row["maxdd_pct"] - base["maxdd_pct"])
    if "trips" in base:
        result["trips"] = row["trips"] - base["trips"]
    return result


def changes(base, rows):
    return {k: delta(v, rows[k]) for k, v in base.items()}


def stress(base, row):
    x, y = np.asarray(base["final"]), np.asarray(row["final"])
    require(x.shape == y.shape == (RUNS,) and min(x) > 0 and min(y) > 0, "无效抽样")
    return dict(p_win=float(np.mean(y > x)), p_tie=float(np.mean(y == x)),
                delta_p50=row["p50_mdd"] - base["p50_mdd"], delta_p95=row["p95_mdd"] - base["p95_mdd"],
                delta_p99=row["p99_mdd"] - base["p99_mdd"], delta_trip=row["p_trip"] - base["p_trip"],
                delta_median=row["median_cagr"] - base["median_cagr"])


def relative(base, row):
    result = {k: changes(base[k], row[k]) for k in ("joint", "legs", "friction", "native")}
    result["crisis"] = {k: changes(v, row["crisis"][k]) for k, v in base["crisis"].items()}
    result["stress"] = {k: stress(base["paths"][k], row["paths"][k]) for k in g.SHORT}
    return result


def joint_pass(x, defensive, short=True, idle=False):
    if defensive:
        return x["mdd"] <= (-1. if short else -.50) and x["cagr"] >= -.30
    if short:
        return x["cagr"] > 0. if idle else x["cagr"] >= .30 and x["mdd"] <= .20
    return x["cagr"] >= 0.


def stress_pass(x, defensive):
    if x["delta_trip"] > 0:
        return False
    if defensive:
        return max(x["delta_p50"], x["delta_p95"], x["delta_p99"]) <= -.50 and x["delta_median"] >= -.30
    return x["p_win"] >= .85 and x["delta_p99"] <= 0.


def vote(pair, defensive):
    return all((v["mdd"] < 0. and v["cagr"] >= -.50) if defensive else v["cagr"] > 0.
               for v in pair.values())


def track(m, row, vs, neighbors, defensive):
    a = vs["BASE_A1"]
    j, legs = a["joint"], a["legs"]

    def leg_ok(x, legacy=False):
        if x["trips"] > 0:
            return False
        if defensive:
            return x["mdd"] <= -.50 and x["cagr"] >= -.30
        return (x["cagr"] >= 0. and x["mdd"] <= .50) if legacy else x["cagr"] > 0.

    def short_ok(key):
        return all(joint_pass(j[f"{rate}_{key}"], defensive, idle=bool(apr)) for rate, apr in RATES.items())

    votes = sum(vote(pair, defensive) for pair in neighbors)
    needed = 8 if m.code == VOL else 10
    gates = [
        row["max_abs_diff"] == 0. and all(short_ok(k) for k in g.SHORT)
        and all(joint_pass(j["pure_" + k], defensive, False) for k in g.LONG),
        leg_ok(legs[LEGACY], True),
        all(leg_ok(x) for x in a["friction"].values()),
        leg_ok(legs[PIT]) and short_ok("PIT_59") and all(x["trips"] <= 0 for x in a["native"].values()),
        all(w["loss"] <= .05 for w in row["winners"].values()),
        vote({k: j["pure_" + k] for k in g.SHORT}, defensive) and votes >= needed,
        all(stress_pass(x, defensive) for x in a["stress"].values()),
    ]
    order = {k: (x["mdd"] < 0. and x["cagr"] >= -.30 if defensive else x["cagr"] > 0.)
             for k, x in vs["BASE_A1_ORDER"]["joint"].items()}
    return dict(gates=gates, votes=votes, needed=needed, order=order, go=all(gates) and all(order.values()))


def keys(obj, expected):
    require(set(obj) == set(expected), f"字段不匹配 {set(obj) ^ set(expected)}")


def check_metrics(row, kind):
    require(row["start"] < row["end"] and row["maxdd_pct"] >= 0
            and all(math.isfinite(row[k]) for k in ("cagr_pct", "maxdd_pct", "ret_pct")), "无效指标")
    if kind != "crisis":
        require(row["bars"] > 1, "样本为空")
    if kind == "joint":
        require(row["rebal_count"] >= 0, "再平衡次数错误")
    elif kind != "crisis":
        require(type(row["trips"]) is int and row["trips"] in (0, 1) and row["trades"] >= 0, "交易统计错误")
    if kind == "native":
        require((row["start"], row["end"]) == ("2005-01-03", "2026-12-07"), "原生段错位")


def validate_case(m, row):
    require(row["model"] == asdict(m) and row["max_abs_diff"] == 0., "模型或加密腿不一致")
    keys(row["joint"], [f"{rate}_{k}" for rate in RATES for k in (*g.SHORT, *g.LONG)])
    keys(row["legs"], (*g.POOLS.values(), LEGACY))
    keys(row["native"], g.POOLS)
    keys(row["friction"], [f"{label}_{f}" for label in g.POOLS for f in ("5+15", "10+10", "GOLD_10+15")])
    for group in ("legs", "joint", "friction", "native"):
        for v in row[group].values():
            check_metrics(v, group)
            if group == "joint" or not m.use_t1b_order:
                continue
            keys(v["sell_counts"], REASONS)
            require(v["order_opens"] == v["bars"] and v["min_open_cash"] >= 0
                    and v["gold_trades"] >= sum(v["sell_counts"].values()) >= 0
                    and (m.gold_enabled or v["gold_trades"] == 0)
                    and v["trips"] == int(v["first_trip_date"] is not None)
                    and v["gold_mv_at_trip"] >= 0 and v["h1_tier1_days"] >= v["h1_tier1_entries"] >= 0
                    and v["h1_tier2_exits"] == v["sell_counts"]["h1_tier2"], "撮合诊断不符")
    for k in ("order_opens", "gold_trades"):
        actual = sum(r[k] for r in row["legs"].values()) if m.use_t1b_order else 0
        require(row[k] == actual, "撮合汇总不符")
    keys(row["crisis"], ref.US_CRISIS_WINDOWS)
    for name, window in row["crisis"].items():
        lo, hi = ref.US_CRISIS_WINDOWS[name]
        keys(window, [k for k, v in row["legs"].items() if v["start"][:4] <= lo[:4] and v["end"] >= hi])
        for v in window.values():
            check_metrics(v, "crisis")
            require(lo <= v["start"] < v["end"] <= hi, "危机切片错位")
    keys(row["paths"], g.SHORT)
    for p in row["paths"].values():
        require(p["runs"] == len(p["final"]) == RUNS and 0 <= p["p_trip"] <= 1
                and 0 <= p["p50_mdd"] <= p["p95_mdd"] <= p["p99_mdd"] <= 100
                and math.isfinite(p["median_cagr"]), "抽样摘要错误")
    if m.gold_enabled:
        keys(row["winners"], g.POOLS)


def check_winners(row, a1):
    for k, w in row["winners"].items():
        n = a1["legs"][g.POOLS[k]]["trades"]
        require(n > 0 and w["k"] == len(w["windows"]) == max(1, math.ceil(.05 * n)), "赢家数量错误")
        base, actual = (math.fsum(x[i] for x in w["windows"]) for i in (3, 4))
        require(base > 0 and base == w["base"] and actual == w["candidate"]
                and w["loss"] == 1. - actual / base and w["passed"] == (w["loss"] <= .05), "赢家损伤不符")


def derive(data):
    """只读原始指标和路径终值，重建所有增量、投票和裁决。"""
    bases, centers = data["baselines"], data["centers"]
    keys(bases, BASELINES)
    keys(centers, CENTERS)
    for models, cases in ((BASELINES, bases), (CENTERS, centers)):
        for k, m in models.items():
            validate_case(m, cases[k])
    a1 = bases["BASE_A1"]
    expected = {n for m in CENTERS.values() for n in grid(m) if n != m}
    votes = {code: [] for code in CENTERS}
    deltas = []
    for point in data["plateau"]:
        n = Model(**point["model"])
        require(n in expected and point["model"] == asdict(n), "邻点重复或参数错误")
        expected.remove(n)
        keys(point["joint"], ["pure_" + k for k in g.SHORT])
        for r in point["joint"].values():
            check_metrics(r, "joint")
        vs = {k: changes({j: base["joint"][j] for j in point["joint"]}, point["joint"])
              for k, base in bases.items()}
        votes[n.code].append(vs["BASE_A1"])
        deltas.append(vs)
    require(not expected, "遗漏邻点")
    verdicts = {}
    for k, m in CENTERS.items():
        row = centers[k]
        check_winners(row, a1)
        vs = {name: relative(b, row) for name, b in bases.items()}
        offense, defense = (track(m, row, vs, votes[k], flag) for flag in (False, True))
        verdicts[k] = dict(vs=vs, offense=offense, defense=defense, offense_go=offense["go"],
                           defense_go=defense["go"], final_go=offense["go"] or defense["go"])
    return deltas, verdicts


def canonical(data):
    return json.dumps(data, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


def fingerprint(data):
    payload = {k: v for k, v in data.items() if k != "checksum"}
    return hashlib.sha256(canonical(payload).encode()).hexdigest()


def finalize(data):
    deltas, data["verdicts"] = derive(data)
    for point, vs in zip(data["plateau"], deltas, strict=True):
        point["vs"] = vs
    data["checksum"] = fingerprint(data)
    return data


def verify(data):
    require(data["meta"] == metadata(SAMPLE_DAYS), "行情或抽样索引不符")
    deltas, verdicts = derive(data)
    require(canonical(verdicts) == canonical(data["verdicts"]), "增量、压力或双轨裁决不符")
    require(canonical(deltas) == canonical([p["vs"] for p in data["plateau"]]), "高原增量不符")
    require(data["checksum"] == fingerprint(data), "原始结果校验失败")


def run_matrix():
    s = Study()
    bases = {k: s.case(m) for k, m in BASELINES.items()}
    centers = {k: s.case(m) for k, m in CENTERS.items()}
    plateau = [dict(model=asdict(n), joint=s.combined(n, True)) for m in CENTERS.values()
               for n in grid(m) if n != m]
    return finalize(dict(meta=metadata(len(s.calendar)), baselines=bases, centers=centers, plateau=plateau))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--input", type=Path, default=RESULT)
    args = parser.parse_args()
    if args.verify:
        verify(json.loads(args.input.read_text(encoding="utf8")))
        print("复核通过：三基线、三中心、41 个邻点、行情及抽样指纹、全部增量与双轨裁决一致。")
    else:
        data = run_matrix()
        verify(data)
        RESULT.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf8")
        for k, v in data["verdicts"].items():
            print(k, "final_go =", v["final_go"])


if __name__ == "__main__":
    main()
