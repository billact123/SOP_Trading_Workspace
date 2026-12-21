"""Phase 1C 第一阶段。只读本地数据，直接运行将模块 1–4 结果输出至标准输出。"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from itertools import product
from tempfile import TemporaryFile

import numpy as np
import pandas as pd

import run_crypto_xs_ls_phase1b as b

START, END = b.START, b.END
EARLY = "2020-03-01"
COSTS = (7.5, 15., 25., "TIER_1X", "TIER_2X")
SCAN = (5., 7.5, 10., 12.5, 15., 20., 25., 30., 40.)
HOURS = (0, 4, 8, 12, 16, 20)
SEED = 20261221
TASK = b.HERE.parent / "docs/dev_loop/20261221_crypto_xs_ls_phase1c_final"


@dataclass(frozen=True)
class Config:
    period: int = 1
    k: int = 4
    pool: int = 15
    inverse: bool = True
    leverage: float = .75
    lookback: int = 14
    factor: str = b.MAIN

    def legacy(self):
        return b.Config(f"PIT_TOP{self.pool}", self.k, self.period, leverage=self.leverage,
                        factor=self.factor, inverse=self.inverse)

    @property
    def key(self):
        return self.legacy().key + f"_L{self.lookback}"


DAILY, SLOW = Config(), Config(3, 3)
CANDIDATES = {"C_1D_K4": DAILY, "C_3D_K3": SLOW}
CONTROLS = {"CTL_3D_K4": Config(3, 4)}
for name, cfg in CANDIDATES.items():
    CONTROLS[name.replace("C_", "CTL_") + "_EQ"] = replace(cfg, inverse=False)
    CONTROLS[name.replace("C_", "CTL_") + "_CARRY"] = replace(cfg, factor="MOM14_CARRY")


def read_raw(end=END, physical=False):
    """每个截点从原始 68 份文件重新读取，任何聚合前即截断。"""
    meta = json.loads((b.DATA / "manifest.json").read_text(encoding="utf8"))
    assert len(meta["symbols"]) == meta["succeeded_count"] == 34
    lo, hi = b.stop_ms("2019-12-31"), b.stop_ms(end)
    raw = {}
    for symbol, item in meta["symbols"].items():
        if physical:
            with TemporaryFile(dir=TASK) as bars, TemporaryFile(dir=TASK) as rates:
                b.truncate_csv(b.DATA / f"fapi_{symbol}_4h.csv", bars, hi)
                b.truncate_csv(b.DATA / f"funding_{symbol}.csv", rates, hi)
                x, y = b.prior.read_bars(bars, lo, hi), pd.read_csv(rates)
        else:
            x, y = b.read_csv_pair(symbol, lo, hi, False)
        raw[item["coin"]] = x, y[(y.fundingTime >= lo) & (y.fundingTime < hi)]
    return raw


@dataclass
class Market:
    dates: list
    symbols: list
    prices: np.ndarray
    payments: np.ndarray
    first04: np.ndarray
    atrp: np.ndarray
    ranks: np.ndarray
    scores: dict
    mom: np.ndarray
    carry: np.ndarray

    def mask(self, c):
        return self.ranks <= c.pool

    def score(self, c):
        mask = self.mask(c)
        if c.factor == "MOM14_CARRY":
            valid = mask & np.isfinite(self.mom + self.carry)
            def z(x):
                return b.prior.zscore(pd.DataFrame(np.where(valid, x, np.nan)))
            return ((z(self.mom) + z(self.carry)) / 2).to_numpy()
        return np.where(mask, self.scores[c.lookback], np.nan)


def load_market(raw, end=END, start=START, hour=0):
    if hour not in HOURS:
        raise ValueError(hour)
    # 将切点平移至虚拟零点，尾部缺 6 柱的日子整体丢弃。
    days = pd.date_range("2020-01-01", pd.Timestamp(end) - pd.Timedelta(days=int(hour != 0)))
    offset = hour * 3_600_000
    lo = days[0].value // 10**6
    hi = lo + len(days) * b.DAY_MS
    panels, first = {}, []
    for coin, (bars, rates) in raw.items():
        shifted = bars.copy(deep=False)
        shifted.index = bars.index - pd.Timedelta(hours=hour)
        times = rates.fundingTime - offset
        rates = rates.assign(fundingTime=times)[(times >= lo) & (times < hi)]
        daily, prices, cash, _ = b.panel(shifted, rates, days)
        panels[coin] = daily, prices, cash
        elapsed = rates.fundingTime.to_numpy(dtype=np.int64) - lo
        at = (elapsed % b.DAY_MS - 14_400_000)
        select = (at >= 0) & (at < 1000)
        day = elapsed[select] // b.DAY_MS
        first.append(np.bincount(day, weights=rates.fundingRate.to_numpy(dtype=float)[select]
                                 * prices[day, 1, 0], minlength=len(days)))
    close, high, low, amount, rate = [
        pd.DataFrame({s: v[0][field] for s, v in panels.items()})
        for field in ("close", "high", "low", "amount", "rate")]
    prev = close.shift()
    tr = np.maximum(high - low, np.maximum((high - prev).abs(), (low - prev).abs()))
    atrp = tr.shift().rolling(14).mean() / prev
    ok = b.pool_masks(close, amount, atrp)["ALL_DYNAMIC"]
    ranks = amount.shift().rolling(30).mean().where(ok).rank(axis=1, ascending=False, method="first")
    ret = prev.pct_change(fill_method=None)
    scores = {}
    for length in (7, 10, 14, 21, 28):
        vol = ret.rolling(length).std(ddof=1)
        scores[length] = ((prev / prev.shift(length) - 1) / vol.replace(0, np.nan)).loc[start:].to_numpy()
    i = days.get_loc(start)
    prices, payments = [np.stack([v[j][i:] for v in panels.values()], axis=-1) for j in (1, 2)]
    return Market(days[i:].strftime("%Y-%m-%d").tolist(), list(panels), prices, payments,
                  np.stack(first, axis=1)[i:], atrp.iloc[i:].to_numpy(), ranks.iloc[i:].to_numpy(),
                  scores, (prev / prev.shift(14) - 1).iloc[i:].to_numpy(),
                  (-rate.shift().rolling(7).sum()).iloc[i:].to_numpy())


def targets(m, c):
    if c.period < 1:
        raise ValueError(c.period)
    scores = np.ascontiguousarray(m.score(c))
    return b.targets(scores, m.atrp, np.zeros_like(scores), c.k, 0, c.inverse) * c.leverage


def tier(rank):
    return np.select([rank <= 5, rank <= 10, rank <= 15], [5., 10., 15.], 20.)


def fixed_costs(costs):
    return np.array([0 if isinstance(x, str) else x for x in costs])[:, None] / 10000


def tier_costs(costs):
    return np.array([{"TIER_1X": 1, "TIER_2X": 2}[x] if isinstance(x, str) else 0
                     for x in costs])[:, None] / 10000


def dot(q, price):
    return np.einsum("...i,i->...", q, price)


def divide(a, denom):
    return a / np.where(denom > 0, denom, 1.)


@dataclass
class Run:
    dates: list
    nav: np.ndarray
    turnover: np.ndarray
    paid: np.ndarray
    cumulative_paid: np.ndarray
    minimum: np.ndarray
    gross: np.ndarray
    trace: dict
    events: list

    def summary(self, j=0, stop=None):
        nav = self.nav[:stop, j]
        gross = self.gross[:stop, j]
        return dict(**b.prior.metrics(nav), turnover=self.turnover[:stop, j].sum(),
                    funding_paid=self.paid[:stop, j].sum(), avg_gross=gross.mean(),
                    max_gross=gross.max(), exhausted=int(nav[-1] <= 0),
                    min_intraday_equity_pct=100 * self.minimum[:stop, j].min())


def path_targets(m, c, t, removed):
    """逐路径从 34 币重新排池，剔除名单仅含此前实际发生的退市。"""
    ranks = m.ranks[t]
    order = np.argsort(ranks, kind="stable")
    live = ~removed[:, order] & np.isfinite(ranks[order])
    include = np.empty_like(live)
    include[:, order] = live & (live.cumsum(axis=1) <= c.pool)
    score = np.where(include, m.scores[c.lookback][t], np.nan)
    return b.targets(score, m.atrp[t], np.zeros_like(score), c.k, 0, c.inverse) * c.leverage


def simulate(m, configs, costs=None, *, mode="NET_FIXED", delay=False, stop=None,
             schedule=None, shocks=None, trace=False, bars=False):
    """各列为并行账户。INDEP 按配置依次展开 P 列。年度计划用绝对日期切换。"""
    if mode not in ("INDEP", "NET_FIXED", "NET_DRIFT"):
        raise ValueError(mode)
    costs = costs if costs is not None else [7.5] * len(configs)
    if len(costs) != len(configs):
        raise ValueError("费用列数不匹配")
    indep, drift = mode == "INDEP", mode == "NET_DRIFT"
    if (schedule or shocks is not None) and (indep or drift or delay or stop):
        raise ValueError("连续账户和冲击路径限零点固定槽位")
    if stop and delay:
        raise ValueError('止损消融限零点换仓')
    if drift and (delay or stop):
        raise ValueError("漂移诊断限零点无护栏")
    periods = np.array([c.period for c in configs])
    owner = np.repeat(np.arange(len(configs)), periods) if indep else np.arange(len(configs))
    phase = np.arange(len(owner)) - np.repeat(periods.cumsum()-periods, periods) if indep else None
    periods = periods[owner]
    columns = [costs[i] for i in owner]
    flat, layered = fixed_costs(columns), tier_costs(columns)
    varying = bool(layered.any())
    start = m.dates.index(min(schedule)) if schedule else 0
    dates = m.dates[start:]
    n, a, d = len(dates), len(owner), len(m.symbols)
    rows = np.arange(a)
    if shocks is not None:
        assert shocks.shape == (n, a) and len(set(configs)) == 1 and not varying
    pool = set(schedule.values() if schedule else configs)
    signals = {c: targets(m, c) for c in pool}
    max_p = max(c.period for c in pool)
    slots = np.zeros((a, max_p, d))
    capital = (np.arange(max_p) < periods[:, None]) / periods[:, None]
    removed = np.zeros((a, d), bool)
    equity, qty, last = np.ones(a), np.zeros((a, d)), np.zeros(d)
    nav, turnover, paid, minimum, gross = [np.zeros((n, a)) for _ in range(5)]
    cumulative_paid = np.zeros(a)
    history, events = {}, []
    if indep:
        history["pooled_min"] = np.full((n, len(configs)), np.inf)
        starts = np.cumsum([0] + [c.period for c in configs[:-1]])
    if trace or bars:
        for key in ("target", "weights", "price", "funding", "fee", "long", "short"):
            history[key] = np.zeros((n, a, d))
    if bars:
        for key in ("qty", "remaining"):
            history[key] = np.zeros((n, 6, a, d))
        for key in ("worst", "opening"):
            history[key] = np.zeros((n, 6, a))
    current, anchor = None, 0
    for i, date in enumerate(dates):
        t = start + i
        prev = equity.copy()
        minimum[i] = np.inf
        reset = schedule and date in schedule and schedule[date] != current
        if reset:
            current, anchor = schedule[date], i
            periods.fill(current.period)
            slots.fill(0)
        if shocks is not None:
            desired = path_targets(m, configs[0], t, removed)
            slots *= ~removed[:, None, :]
        elif schedule:
            desired = np.broadcast_to(signals[current][t], qty.shape)
        else:
            desired = np.stack([signals[c][t] for c in configs])[owner]
        empty = ~(desired != 0).any(axis=1)
        due = (i - anchor) % periods
        trade = (due == phase) | empty if indep else np.ones(a, bool)
        if not (indep or drift):
            if reset:
                slots[:, :current.period] = desired[:, None]
            else:
                slots[rows, due] = desired
            slots[empty] = 0
            desired = slots.sum(axis=1) / periods[:, None]
        if trace or bars:
            history["target"][i] = desired
        fees = flat + layered * tier(m.ranks[t]) if varying else flat
        if drift:
            day_last = last
        for h, (opening, high, low, close, volume) in enumerate(m.prices[t]):
            if h == int(delay):
                boundary = m.payments[t, 0] if not delay else m.first04[t]
                if ((opening <= 0) & ((qty != 0) | (desired != 0))).any():
                    raise ValueError(f"{date} 换仓缺开盘价")
                cash = dot(qty, boundary)
                paid[i] += cash
                cumulative_paid += cash
                equity += dot(qty, opening - last) - cash
                if trace or bars:
                    pnl = qty * (opening - last)
                    history["price"][i] += pnl
                    history["long"][i] += np.where(qty > 0, pnl, 0.)
                    history["short"][i] += np.where(qty < 0, pnl, 0.)
                    history["funding"][i] += qty * boundary
                equity = np.maximum(equity, 0.)
                qty[equity == 0] = 0
                denom = np.where(opening > 0, opening, 1.)
                if drift:
                    capital += dot(slots, opening - day_last) - dot(slots, boundary)
                    slots[rows, due] = capital[rows, due, None] * desired / denom
                    slots[empty] = 0
                    new = slots.sum(axis=1)
                    if trace or bars:
                        history["target"][i] = divide(new * opening, equity[:, None])
                else:
                    new = equity[:, None] * desired / denom
                    new[~trade] = qty[~trade]
                delta = abs(new - qty)
                amount = dot(delta, opening)
                cost = (delta * opening * fees).sum(axis=1) if varying else amount * flat[:, 0]
                turnover[i] += divide(amount, equity)
                equity = np.maximum(equity - cost, 0.)
                if drift:
                    # 正常换仓仅到期槽位成交。全清时由各槽位等分净额费用。
                    capital[rows, due] -= cost * ~empty
                    capital -= (cost * empty / periods)[:, None] * (np.arange(max_p) < periods[:, None])
                qty = new
                qty[equity == 0] = 0
                last = opening
                if trace or bars:
                    history["fee"][i] += delta * opening * fees
                    history["weights"][i] = divide(qty * opening, equity[:, None])
                gross[i] = abs(desired).sum(axis=1) if not (indep or drift) else divide(
                    dot(abs(qty), opening), equity + cost)
                if stop:
                    reference = opening
            if (low <= 0).any() and (qty[:, low <= 0] != 0).any():
                raise ValueError(f"{date} 持仓缺四小时行情")
            payment = m.payments[t, h+1]
            if delay and h == 0:
                payment = payment + m.payments[t, 0]
            if delay and h == 1:
                payment = payment - m.first04[t]
            cash = dot(qty, payment)
            paid[i] += cash
            cumulative_paid += cash
            worst = equity + b.extreme_pnl(qty, last, low, high) - cash
            if bars:
                history["opening"][i, h] = equity + dot(qty, opening-last)
                history["qty"][i, h] = qty
                history["remaining"][i, h] = -(history["price"][i] - history["funding"][i]
                                              - history["fee"][i])
            if trace or bars:
                pnl = qty * (close - last)
                history["price"][i] += pnl
                history["long"][i] += np.where(qty > 0, pnl, 0.)
                history["short"][i] += np.where(qty < 0, pnl, 0.)
                history["funding"][i] += qty * payment
            equity += dot(qty, close - last) - cash
            if drift:
                capital += dot(slots, close - last) - dot(slots, payment)
            if shocks is not None and h == 0 and shocks[i].any():
                r = np.flatnonzero(shocks[i])
                side = shocks[i, r]
                value = qty[r] * opening * side[:, None]
                coin = value.argmax(axis=1)
                if (value.max(axis=1) <= 0).any():
                    raise ValueError("冲击当日无对应持仓")
                px = opening[coin] * np.where(side > 0, .20, 2.50)
                q = qty[r, coin]
                fee = abs(q) * px * .002
                worst[r] += q * (px - np.where(side > 0, low[coin], high[coin])) - fee
                equity[r] += q * (px - close[coin]) - fee
                turnover[i, r] += divide(abs(q) * px, prev[r])
                if trace or bars:
                    adjustment = q * (px - close[coin])
                    history["price"][i, r, coin] += adjustment
                    history["long"][i, r, coin] += np.where(q > 0, adjustment, 0.)
                    history["short"][i, r, coin] += np.where(q < 0, adjustment, 0.)
                    history["fee"][i, r, coin] += fee
                    for row, col, sign in zip(r, coin, side):
                        events.append((i, int(row), int(col), int(sign)))
                qty[r, coin] = 0
                removed[r[side > 0], coin[side > 0]] = True
            if stop:
                hit = ((qty > 0) & (low <= reference * (1-stop))) | (
                    (qty < 0) & (high >= reference * (1+stop)))
                if hit.any():
                    r, j = np.where(hit)
                    q = qty[r, j]
                    px = reference[j] * (1 - np.sign(q) * stop)
                    fee = abs(q) * px * .002
                    np.add.at(worst, r, q * (px - np.where(q > 0, low[j], high[j])) - fee)
                    np.add.at(equity, r, q * (px - close[j]) - fee)
                    np.add.at(turnover[i], r, divide(abs(q) * px, prev[r]))
                    if trace or bars:
                        adjustment = q * (px - close[j])
                        history["price"][i, r, j] += adjustment
                        history["long"][i, r, j] += np.where(q > 0, adjustment, 0.)
                        history["short"][i, r, j] += np.where(q < 0, adjustment, 0.)
                        history["fee"][i, r, j] += fee
                    qty[hit] = 0
            if bars:
                history["worst"][i, h] = worst
            if indep:
                pooled_ratio = divide(np.add.reduceat(worst, starts)/periods[starts],
                                      np.add.reduceat(prev, starts)/periods[starts])
                np.minimum(history["pooled_min"][i], pooled_ratio, out=history["pooled_min"][i])
            minimum[i] = np.minimum(minimum[i], divide(worst, prev))
            halted = (volume == 0) & (close > 0)
            if halted.any():
                settled = abs(qty[:, halted]) * close[halted]
                fee = settled * (fees[:, halted] if varying else fees)
                turnover[i] += divide(dot(abs(qty[:, halted]), close[halted]), equity)
                equity -= fee.sum(axis=1)
                if trace or bars:
                    history["fee"][i][:, halted] += fee
                if drift:
                    exposure = abs(slots[:, :, halted])
                    capital -= (divide(exposure, exposure.sum(axis=1, keepdims=True))
                                * fee[:, None]).sum(axis=2)
                slots[:, :, halted] = 0
                qty[:, halted] = 0
            if equity.min() <= 0:
                slots[equity <= 0] = 0
                capital[equity <= 0] = 0
                qty[equity <= 0] = 0
                equity = np.maximum(equity, 0.)
            last = close
        nav[i] = equity
        if bars:
            history["remaining"][i] += history["price"][i] - history["funding"][i] - history["fee"][i]
    return Run(dates, nav, turnover, paid, cumulative_paid, minimum, gross, history, events)


def exact(left, right):
    np.testing.assert_array_equal(left, right)
    return 0.


def alignment(m):
    cs = [DAILY, SLOW, CONTROLS["CTL_3D_K4"]]
    old = b.simulate(b.load_market(), [c.legacy() for c in cs], trace=True)
    errors = {}
    for j, cost in enumerate(b.FEES.values()):
        v = simulate(m, cs, [cost]*3, mode="INDEP", trace=True)
        daily = simulate(m, [DAILY], [cost], trace=True)
        errors[cost] = dict(
            nav=exact(v.nav, old.nav[:, :, j]),
            weights=exact(v.trace["weights"], old.weights[:, :, j]),
            target=exact(v.trace["target"], old.target[:, [0, 1, 1, 1, 2, 2, 2], j]),
            turnover=exact(v.turnover.cumsum(axis=0)[-1], old.turnover[:, j]),
            paid=exact(v.cumulative_paid, old.paid[:, j]),
            intraday=exact(v.trace["pooled_min"], old.intraday[:, :, :, j].min(axis=1)),
            daily_nav=exact(v.nav[:, 0], daily.nav[:, 0]),
            daily_weights=exact(v.trace["weights"][:, 0], daily.trace["weights"][:, 0]),
            daily_turnover=exact(v.turnover[:, 0].cumsum(), daily.turnover[:, 0].cumsum()))
    return errors


def early_study(raw):
    m = load_market(raw, "2020-12-31", EARLY)
    count = np.isfinite(m.ranks).sum(axis=1)
    assert count.min() >= 8 and count[[0, 11, 15]].tolist() == [8, 11, 12]
    result = {"min_eligible": int(count.min()), "march_12": int(count[11])}
    for name, c in CANDIDATES.items():
        v = simulate(m, [c]*len(COSTS), COSTS)
        result[name] = {str(cost): dict(**v.summary(j), march=v.summary(j, 31))
                        for j, cost in enumerate(COSTS)}
    return result


def neighbors(c):
    for field, values in dict(lookback=[7, 10, 14, 21, 28], pool=[12, 15, 18, 20],
                              k=[2, 3, 4, 5], leverage=[.50, .75, 1.], period=[1, 2, 3, 4, 5]).items():
        for i, value in enumerate(values):
            distance = abs(i-values.index(getattr(c, field)))
            if distance:
                yield replace(c, **{field: value}), distance == 1


def pooled(v, start, period, group=0):
    ids = slice(start, start+period)
    paths = v.nav[:, ids]
    return dict(**b.prior.metrics(paths.mean(axis=1)), turnover=v.turnover[:, ids].sum()/period,
                funding_paid=v.cumulative_paid[ids].mean(), exhausted=int((paths[-1] <= 0).sum()),
                avg_gross=v.gross[:, ids].mean(), max_gross=v.gross[:, ids].max(),
                min_intraday_equity_pct=v.trace["pooled_min"][:, group].min()*100,
                min_offset_intraday_pct=v.minimum[:, ids].min()*100)


def plateau(m, c):
    points, near = zip(*neighbors(c))
    fixed = simulate(m, points)
    diag = simulate(m, points, mode="INDEP") if c == SLOW else None
    result, offset = {}, 0
    for j, cfg in enumerate(points):
        row = dict(adjacent=near[j], eligible_for_promotion=False, NET_FIXED=fixed.summary(j))
        if diag:
            row["INDEP"] = pooled(diag, offset, cfg.period, j)
        result[cfg.key] = row
        offset += cfg.period
    return result


MAIN_GRID = tuple(Config(p, k, pool) for pool, k, p in product((15, 20), (3, 4), (1, 3)))
GRIDS = {"main": MAIN_GRID, "extended": MAIN_GRID + tuple(
    replace(c, pool=pool, inverse=False) for c, pool in product((DAILY, SLOW), (15, 20))),
    "daily": tuple(c for c in MAIN_GRID if c.period == 1),
    "slow": tuple(c for c in MAIN_GRID if c.period == 3)}


def winner(stats):
    top = max(row["sharpe"] for row in stats.values())
    return min((c for c in stats if top-stats[c]["sharpe"] < 1e-12),
               key=lambda c: (stats[c]["turnover"], c.key))


def train(m, grid, cost):
    v = simulate(m, grid, [cost]*len(grid))
    schedules = {}
    for year in range(2023, 2027):
        date = f"{year}-01-01"
        if date in m.dates:
            end = m.dates.index(date)
            schedules[date] = {c: v.summary(j, end) for j, c in enumerate(grid)}
    return schedules


def walk_forward(m):
    result = {}
    for cost in (7.5, 15.):
        stats = train(m, GRIDS["extended"], cost)
        for name, grid in GRIDS.items():
            plan = {date: winner({c: scores[c] for c in grid}) for date, scores in stats.items()}
            if not plan:
                continue
            fees = (7.5, 15., "TIER_1X")
            v = simulate(m, [DAILY]*3, fees, schedule=plan)
            result[f"{name}_{cost}"] = dict(
                plan={date: c.key for date, c in plan.items()},
                tests={str(f): dict(**v.summary(j), yearly=b.yearly(v.dates, v.nav[:, j]))
                       for j, f in enumerate(fees)})
    return result


def prefix_checks(raw, m):
    """每次从短盘独立训练。2022 截点没有 OOS，核对其已有的训练轨迹。"""
    cs = [DAILY, SLOW]
    grid = GRIDS["main"]
    def wf(market):
        stats = train(market, grid, 15.)
        plan = {d: winner(scores) for d, scores in stats.items()}
        return simulate(market, [DAILY], [15.], schedule=plan, trace=True) if plan else None

    def paths(market):
        return {"fixed": simulate(market, cs, trace=True),
                "drift": simulate(market, cs, mode="NET_DRIFT", trace=True),
                "delay": simulate(market, cs, delay=True, trace=True),
                "train": simulate(market, grid, [15.]*len(grid), trace=True),
                "wf": wf(market)}

    def compare(left, right):
        assert right.dates == left.dates[:len(right.dates)]
        for key in ("nav", "paid", "turnover"):
            exact(getattr(left, key)[:len(right.dates)], getattr(right, key))
        for key in ("weights", "target", "funding"):
            exact(left.trace[key][:len(right.dates)], right.trace[key])

    full, noon = paths(m), load_market(raw, hour=12)
    full_noon = simulate(noon, cs, trace=True)
    result = {}
    for cut in b.CUTS:
        partial = read_raw(cut, physical=True)
        sub, sub_noon = (load_market(partial, cut, hour=h) for h in (0, 12))
        for left, right in ((m, sub), (noon, sub_noon)):
            n = len(right.dates)
            for field in ("atrp", "ranks", "payments", "first04"):
                exact(getattr(left, field)[:n], getattr(right, field))
            for c in (*grid, *CONTROLS.values()):
                exact(left.mask(c)[:n], right.mask(c))
                exact(left.score(c)[:n], right.score(c))
            for length in left.scores:
                exact(left.scores[length][:n], right.scores[length])
        short = paths(sub)
        for name, path in short.items():
            if path is not None:
                compare(full[name], path)
        compare(full_noon, simulate(sub_noon, cs, trace=True))
        result[cut] = dict(files=2*len(partial), days=len(sub.dates), noon_days=len(sub_noon.dates),
                           wf_days=len(short["wf"].dates) if short["wf"] else 0, max_error=0.)
    return result


def returns(nav):
    path = np.r_[1., nav]
    return divide(np.diff(path), path[:-1])


def ic_labels(m, c, horizon):
    """从当日开盘到第 horizon 个完整日的收盘，尾部缺日保持空值。"""
    prices = m.prices
    complete = pd.DataFrame((prices[:, :, 4] > 0).all(axis=1))
    valid = complete.rolling(horizon).sum().shift(1-horizon) == horizon
    future = pd.DataFrame(prices[:, -1, 3]).shift(1-horizon).where(valid)
    label = future / pd.DataFrame(prices[:, 0, 0]).replace(0, np.nan) - 1.
    scores = pd.DataFrame(m.score(c)).where(label.notna() & (future > 0))
    label = label.where(scores.notna())
    rank = scores.rank(axis=1, ascending=False, method="first")
    count = rank.count(axis=1)
    spread = label.where(rank <= c.k).mean(axis=1) - label.where(
        rank.gt(count-c.k, axis=0)).mean(axis=1)
    ic = scores.rank(axis=1).corrwith(label.rank(axis=1), axis=1)
    return pd.DataFrame(dict(ic=ic, spread=spread.where(count >= 2*c.k),
                             dispersion=label.std(axis=1)))


def attribution(m, c, v):
    frames = {h: ic_labels(m, c, h) for h in (1, 3)}
    roll = pd.Series(returns(v.nav[:, 0])).rolling(252)
    sharpe = roll.mean()/roll.std()*np.sqrt(365.25)
    result = {}
    for year in sorted({d[:4] for d in m.dates}):
        ids = np.flatnonzero([d.startswith(year) for d in m.dates])
        base = v.nav[ids[0]-1, 0] if ids[0] else 1.
        amounts = {k: v.trace[k][ids, 0].sum() for k in ("long", "short", "funding", "fee")}
        delta = amounts["long"] + amounts["short"] - amounts["funding"] - amounts["fee"]
        error = abs(delta - (v.nav[ids[-1], 0]-base))
        assert error < 1e-9
        row = dict(amounts=amounts, pct={k: val/base*100 for k, val in amounts.items()},
                   residual=error, rolling_min_sharpe=sharpe.iloc[ids].min(),
                   dispersion=frames[1].iloc[ids].dispersion.mean())
        for h, frame in frames.items():
            sample = frame.iloc[ids]
            row[f"{h}D"] = dict(ic=sample.ic.mean(), ir=sample.ic.mean()/sample.ic.std(),
                                spread=sample.spread.mean(), count=int(sample.ic.count()))
        result[year] = row
    return result


def concentration(raw, m, c, v):
    tr = v.trace
    pnl = (tr["price"] - tr["funding"] - tr["fee"])[:, 0].sum(axis=0)
    assert abs(pnl.sum() - (v.nav[-1, 0]-1)) < 1e-9
    order = np.argsort(-pnl, kind="stable")
    weights = tr["weights"][:, 0]
    details = {m.symbols[j]: dict(pnl=pnl[j], long_days=int((weights[:, j] > 0).sum()),
                                  short_days=int((weights[:, j] < 0).sum())) for j in order}
    out = {}
    for k in (1, 2, 3):
        removed = [m.symbols[j] for j in order[:k]]
        subset = load_market({s: pair for s, pair in raw.items() if s not in removed})
        out[k] = dict(removed=removed, **simulate(subset, [c]).summary())
    daily = returns(v.nav[:, 0])
    best = np.argsort(-daily, kind="stable")[:int(np.ceil(.05*len(daily)))]
    trimmed = b.prior.metrics(np.cumprod(1+np.delete(daily, best)))
    return dict(coins=details, top3_share=pnl[order[:3]].sum()/pnl[pnl > 0].sum(),
                leave_out=out, trimmed=trimmed)


def deterministic(m, v, column=0, stop=None):
    """逐柱替换冲击腿。其余腿沿真实轨迹至日末，扣除冲击腿原有的后续全部现金流。"""
    tr = v.trace
    q = tr["qty"][:, :, column]
    op, high, low, close = [m.prices[:, :, j] for j in range(4)]
    reference = np.concatenate([op[:, :1], close[:, :-1]], axis=1)
    prev = np.r_[1., v.nav[:-1, column]][:, None]
    payment = m.payments[:, 1:]
    result = {}
    for side, name, factor in ((1, "long", .05), (-1, "short", 3.)):
        nominal = side*q*op
        held = nominal.max(axis=2) > 0
        if not held.any():
            result[name] = None
            continue
        day, h = np.where(held)
        coin = nominal.argmax(axis=2)[day, h]
        key = day, h, coin
        units = q[key]
        px = op[key]*factor
        if stop:
            trigger = op[day, 0, coin]*(1-side*stop)
            px = np.maximum(px, trigger) if side > 0 else np.minimum(px, trigger)
        fee = abs(units)*px*.002
        replacement = units*(px-reference[key]-payment[key]) - fee
        end = v.nav[day, column] - tr["remaining"][:, :, column][key] + replacement
        # 护栏轨迹中其余腿也可能已按触发价止损。
        adverse = (low if side > 0 else high)[key]
        old_fee = 0.
        if stop:
            hit = side*(adverse-trigger) <= 0
            adverse = np.where(hit, trigger, adverse)
            old_fee = np.where(hit, abs(units)*trigger*.002, 0.)
        worst = tr["worst"][day, h, column] + units*(px-adverse) + old_fee-fee
        loss = 1-np.maximum(end, 0.)/prev[day, 0]
        ratio = np.maximum(worst, 0.)/prev[day, 0]

        def record(i):
            return dict(date=m.dates[day[i]], hour=int(h[i]*4), coin=m.symbols[coin[i]],
                        opening_equity=tr["opening"][day[i], h[i], column],
                        shock_price=px[i], fee=fee[i], end=end[i], worst=worst[i])

        result[name] = dict(bars=len(day), max_day_loss=loss.max(), min_equity=ratio.min(),
                            breached=bool((worst <= 0).any()), worst_day=record(loss.argmax()),
                            worst_bar=record(ratio.argmin()))
    return result


def sample_events(held, runs, seed=SEED):
    rng = np.random.default_rng(seed)
    events = np.zeros((len(held), runs), dtype=np.int8)
    days = np.flatnonzero(held)
    for j in range(runs):
        selected = rng.choice(days, 5, replace=False)
        events[selected, j] = (1, 1, 1, -1, -1)
    return events


def monte_carlo(m, c, normal, runs=1000, batch=250):
    events = sample_events(normal.gross[:, 0] > 0, runs)
    stats = []
    for i in range(0, runs, batch):
        part = events[:, i:i+batch]
        v = simulate(m, [c]*part.shape[1], shocks=part)
        path = np.vstack((np.ones(part.shape[1]), v.nav))
        stats.append(np.array([path[-1]**(365.25/len(v.dates))-1,
                               1-(path/np.maximum.accumulate(path, axis=0)).min(axis=0),
                               v.minimum.min(axis=0) < .20]))
    cagr, dd, breached = np.hstack(stats)
    def quantile(values):
        return dict(zip(("P50", "P95", "P99"), np.percentile(values*100, [50, 95, 99])))
    return dict(seed=SEED, runs=runs, cagr_pct=quantile(cagr), maxdd_pct=quantile(dd),
                below_20_share=breached.mean())


def break_even(values, threshold, costs=SCAN):
    y = np.asarray(values)-threshold
    if len(y) != len(costs) or not np.isfinite(y).all():
        raise ValueError("扫描点无效")
    crossings, down = [], []
    for i, (left, right) in enumerate(zip(y, y[1:])):
        if left*right < 0 or (left != 0 and right == 0) or (left == 0 and right != 0):
            point = costs[i]+left/(left-right)*(costs[i+1]-costs[i])
            if not crossings or point != crossings[-1]:
                crossings.append(point)
            if left > right:
                down.append(point)
    status, label, value = "no_downcross", None, None
    if y.min() > 0:
        status, label = "above_max", ">40.0"
    elif y.max() < 0:
        status, label = "below_min", "<5.0"
    elif down or not y.any():
        value = down[0] if down else costs[0]
        status, label = "crossed", str(value)
    return dict(status=status, label=label, value=value, crossings=crossings,
                non_monotonic=bool((np.diff(y) > 0).any() and (np.diff(y) < 0).any()))


def execution(m, c):
    fees = SCAN + COSTS[-2:]
    v = simulate(m, [c]*len(fees), fees)
    curve = {str(f): v.summary(j) for j, f in enumerate(fees)}
    limits = {f"{key}_{level}": break_even([curve[str(f)][key] for f in SCAN], level)
              for key, level in (("sharpe", 1.), ("sharpe", .8), ("cagr_pct", 0.))}
    delay = simulate(m, [c]*len(COSTS), COSTS, delay=True)
    return dict(curve=curve, limits=limits,
                delay={str(f): delay.summary(j) for j, f in enumerate(COSTS)})


def research(raw, m, name, c):
    v = simulate(m, [c], bars=True)
    shock = deterministic(m, v)
    result = dict(config=c.key, mode="NET_FIXED", execution=execution(m, c),
                  plateau=plateau(m, c), attribution=attribution(m, c, v),
                  concentration=concentration(raw, m, c, v), shock=shock, mc=monte_carlo(m, c, v))
    result["utc"] = {h: simulate(load_market(raw, hour=h), [c]).summary() for h in HOURS}
    if c == SLOW:
        diag = simulate(m, [c], mode="INDEP", bars=True)
        result[name+"_INDEP"] = dict(**pooled(diag, 0, c.period),
                                     shocks=[deterministic(m, diag, j) for j in range(c.period)])
        del diag
        result[name+"_NET_DRIFT"] = simulate(m, [c], mode="NET_DRIFT").summary()
    result["stops"] = {}
    for level in (.25, .35):
        guarded = simulate(m, [c], bars=True, stop=level)
        protected = deterministic(m, guarded, stop=level)
        result["stops"][level] = dict(
            **guarded.summary(), shock=protected,
            cagr_drag_pp=v.summary()["cagr_pct"]-guarded.summary()["cagr_pct"],
            protection={s: shock[s]["max_day_loss"]-protected[s]["max_day_loss"] for s in shock})
        del guarded
    return result


def main():
    raw = read_raw()
    m = load_market(raw)
    result = dict(alignment=alignment(m), prefix=prefix_checks(raw, m), early=early_study(raw),
                  walk_forward=walk_forward(m), controls={},
                  limitation="固定 34 币母池存在退市遗漏与幸存者偏差")
    for name, c in CONTROLS.items():
        fixed = simulate(m, [c]*len(COSTS), COSTS)
        row = dict(eligible_for_promotion=False,
                   NET_FIXED={str(f): fixed.summary(j) for j, f in enumerate(COSTS)})
        if name == "CTL_3D_K4":
            diag = simulate(m, [c]*len(COSTS), COSTS, mode="INDEP")
            row["INDEP"] = {str(f): pooled(diag, j*c.period, c.period, j)
                            for j, f in enumerate(COSTS)}
        result["controls"][name] = row
    for name, c in CANDIDATES.items():
        result[name] = research(raw, m, name, c)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, default=float))


if __name__ == "__main__":
    main()
