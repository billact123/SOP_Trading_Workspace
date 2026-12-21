"""XS v2 第一阶段。仅在内存中进行离线特征、交易回放和模块 1–4 认证。"""
from __future__ import annotations

import io
import json
from collections import Counter
from dataclasses import dataclass, field, replace
from itertools import product
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

import run_crypto_xs_ls_phase1b as phase1b
import run_crypto_xs_ls_phase1c as phase1c
import run_crypto_xs_ls_research as prior

DATA = Path(__file__).resolve().parent / "data/crypto_xs_25_pit"
START, END, EARLY = "2021-01-01", "2026-12-07", "2020-03-01"
DAY_MS = 86_400_000
SEED = 20261221
HOURS = tuple(range(0, 24, 4))
COSTS = (7.5, 15., 25., "TIER_1X", "TIER_2X")
SCAN = (5., 7.5, 10., 12.5, 15., 20., 25., 30., 40.)
LEGACY = "MOM_VOLADJ_14D"


@dataclass(frozen=True)
class Config:
    factor: str = "MC"
    w_mom: tuple[int, int, int] = (7, 14, 28)
    w_carry: int = 7
    pool: int = 15
    k: int = 4
    buffer_ext: int = 2
    period: int = 3
    inverse: bool = False
    leverage: float = .75

    def __post_init__(self):
        if (min(self.k, self.period, self.pool, self.w_carry) < 1 or self.buffer_ext < 0
                or len(self.w_mom) != 3 or min(self.w_mom) < 2 or self.leverage <= 0):
            raise ValueError("无效配置")

    @property
    def key(self):
        windows = "-".join(map(str, self.w_mom))
        return (f"PIT{self.pool}_{self.factor}_M{windows}_C{self.w_carry}_K{self.k}"
                f"_B{self.k+self.buffer_ext}_{'INV' if self.inverse else 'EQ'}"
                f"_{self.period}D_{self.leverage}x")


MC = Config()
CANDIDATES = {"V2_MC_3D_K4": MC, "V2_MC_1D_K4": Config(period=1),
              "V2_RMC_3D_K4": Config(factor="RMC")}
CONTROLS = {
    "CTL_P1C_1D_K4": Config(LEGACY, period=1, buffer_ext=0, inverse=True),
    "CTL_P1C_3D_K3": Config(LEGACY, k=3, buffer_ext=0, inverse=True),
    "CTL_MHMOM_3D_K4": Config("MH_MOM"), "CTL_CARRY_3D_K4": Config("CARRY"),
    "CTL_MC_3D_K4_NOBUF": Config(buffer_ext=0), "CTL_MC_3D_K4_INV": Config(inverse=True),
    "CTL_MC_3D_K4_H1": MC,
}


def read_raw(end=None, physical=False):
    """整份清单用于间隔统计，计算面板时另行限制研究区间。"""
    meta = json.loads((DATA / "manifest.json").read_bytes())
    assert len(meta["symbols"]) == meta["succeeded_count"] == 34
    if physical and end is None:
        raise ValueError("物理截断需要明确的截止日期")
    hi = pd.Timestamp(end).value // 10**6 + DAY_MS if end else 2**62
    raw = {}
    for symbol, item in meta["symbols"].items():
        coin = item["coin"]
        assert symbol == item["symbol"] == coin + "USDT" and coin not in raw

        def source(name):
            if not physical:
                return (DATA / name).open("rb")
            buf = io.BytesIO()
            phase1b.truncate_csv(DATA / name, buf, hi)
            return buf

        with source(f"fapi_{symbol}_4h.csv") as bars, source(f"funding_{symbol}.csv") as events:
            x = prior.read_bars(bars, pd.Timestamp("2020-01-01").value // 10**6, hi)
            y = pd.read_csv(events)
            if end is None:
                assert len(y) == item["funding_count"]
            raw[coin] = x, y[y.fundingTime < hi]
    return raw


def manifest_stats(raw):
    intervals = Counter()
    for _, rates in raw.values():
        intervals.update(np.rint(np.diff(rates.fundingTime) / 3_600_000).astype(int).tolist())
    return dict(symbols=len(raw), files=len(raw)*2,
                intervals_hours={str(h): intervals[h] for h in sorted(intervals)},
                limitation="固定母池存在退市遗漏与幸存者偏差，资金费按真实结算事件聚合。")


def residuals(ret):
    """行 s 的斜率只使用 s-30 至 s-1。BTC 仅作解释变量。"""
    btc = ret["BTC"]
    var = btc.rolling(30).var(ddof=1)
    beta = ret.rolling(30).cov(btc, ddof=1).div(var.where(var > 0), axis=0).shift()
    e = ret - beta.mul(btc, axis=0)
    e["BTC"] = np.nan
    return beta, e


def zmean(mask, factors):
    valid = mask.copy()
    for factor in factors:
        valid &= np.isfinite(factor)
    # 行连续布局使单日路径、截断面板及完整面板的归约次序相同。
    def z(x):
        frame = pd.DataFrame(np.ascontiguousarray(np.where(valid, x, np.nan)))
        return prior.zscore(frame).to_numpy()
    return sum(z(x) for x in factors) / len(factors)


@dataclass
class Market:
    dates: list
    symbols: list
    prices: np.ndarray
    payments: np.ndarray
    first04: np.ndarray
    atrp: np.ndarray
    ranks: np.ndarray
    close: pd.DataFrame
    rate: pd.DataFrame
    ret: pd.DataFrame
    beta: pd.DataFrame
    resid: pd.DataFrame
    offset: int
    cache: dict = field(default_factory=dict)

    def mask(self, c):
        return self.ranks <= c.pool

    def raw(self, kind, length):
        key = kind, length
        if key not in self.cache:
            if kind == "carry":
                value = -self.rate.rolling(length).sum()
            else:
                residual = kind == "resid"
                window = (self.resid if residual else self.ret).rolling(length)
                numerator = window.sum() if residual else self.close / self.close.shift(length) - 1
                value = numerator / window.std(ddof=1).replace(0, np.nan)
            self.cache[key] = value.shift().iloc[self.offset:].to_numpy()
        return self.cache[key]

    def score(self, c, mask=None, t=None):
        if mask is None:
            mask = self.mask(c)

        def get(kind, length):
            x = self.raw(kind, length)
            return x if t is None else x[t]

        if c.factor == LEGACY:
            return np.where(mask, get("mom", 14), np.nan)
        if c.factor == "CARRY":
            return np.where(mask, get("carry", c.w_carry), np.nan)
        if c.factor not in ("MH_MOM", "RESID_MH_MOM", "MC", "RMC"):
            raise ValueError(c.factor)
        residual = c.factor in ("RESID_MH_MOM", "RMC")
        if residual:
            mask = mask & (np.asarray(self.symbols) != "BTC")
        mom = zmean(mask, [get("resid" if residual else "mom", w) for w in c.w_mom])
        if c.factor.endswith("MH_MOM"):
            return mom
        return zmean(mask, [mom, get("carry", c.w_carry)])


def load_market(raw, end=END, start=START, hour=0):
    if hour not in HOURS:
        raise ValueError(hour)
    days = pd.date_range("2020-01-01", pd.Timestamp(end) - pd.Timedelta(days=int(hour > 0)))
    begin = days[0].value // 10**6
    i = days.get_loc(start)
    frames, prices, payments, first = {}, [], [], []
    for coin, (bars, rates) in raw.items():
        shifted = bars.copy(deep=False)
        shifted.index = bars.index - pd.Timedelta(hours=hour)
        times = rates.fundingTime - hour * 3_600_000
        y = rates.assign(fundingTime=times)[times.between(begin, begin+len(days)*DAY_MS-1)]
        frame, px, cash, _ = phase1b.panel(shifted, y, days)
        frames[coin] = frame
        prices.append(px[i:])
        payments.append(cash[i:])
        elapsed = y.fundingTime.to_numpy(dtype=np.int64) - begin
        hit = (elapsed % DAY_MS - 14_400_000) // 1000 == 0
        day = elapsed[hit] // DAY_MS
        first.append(np.bincount(day, weights=y.fundingRate.to_numpy(dtype=float)[hit]*px[day, 1, 0],
                                 minlength=len(days))[i:])

    close, high, low, amount, rate = [
        pd.DataFrame({s: frame[key] for s, frame in frames.items()})
        for key in ("close", "high", "low", "amount", "rate")]
    prev = close.shift()
    tr = np.maximum(high-low, np.maximum((high-prev).abs(), (low-prev).abs()))
    atrp = tr.shift().rolling(14).mean() / prev
    ok = phase1b.pool_masks(close, amount, atrp)["ALL_DYNAMIC"]
    adv = amount.shift().rolling(30).mean().where(ok)
    ranks = adv[sorted(raw)].rank(axis=1, ascending=False, method="first")[list(raw)]
    ret = close.pct_change(fill_method=None)
    beta, resid = residuals(ret)
    return Market(days[i:].strftime("%Y-%m-%d").tolist(), list(raw), np.stack(prices, -1),
                  np.stack(payments, -1), np.stack(first, -1), atrp.iloc[i:].to_numpy(),
                  ranks.iloc[i:].to_numpy(), close, rate.where(close.notna()), ret, beta, resid, i)


def select_hysteresis(score, atrp, prev_sign, c, symbols):
    """行是独立槽位。先给多头保留名额，再从其补集中选空头。"""
    scores = np.atleast_2d(score)
    old = np.broadcast_to(prev_sign, scores.shape)
    valid = np.isfinite(scores) & np.isfinite(atrp) & (atrp > 0)
    count = valid.sum(axis=1, keepdims=True)
    alpha = np.argsort(symbols, kind="stable")
    order = alpha[np.argsort(np.where(valid, -scores, np.inf)[:, alpha], kind="stable")]
    rank = np.argsort(order) + 1
    reverse = count + 1 - rank
    k = np.asarray(c.k).reshape(-1, 1)
    limit = k + np.asarray(c.buffer_ext).reshape(-1, 1)

    def pick(available, position, incumbent):
        keep = incumbent & (position <= limit)
        priority = np.where(available, position - scores.shape[1]*keep, np.inf)
        return available & (np.argsort(np.argsort(priority)) < k) & (count >= 2*k)

    long = pick(valid & (reverse > k), rank, old > 0)
    short = pick(valid & ~long, reverse, old < 0)
    inv = np.asarray(c.inverse).reshape(-1, 1)
    unit = np.divide(1., atrp, out=np.ones_like(scores, dtype=float), where=valid & inv)

    def weights(chosen):
        raw = np.where(chosen, unit, 0.)
        total = raw.sum(axis=1, keepdims=True)
        return raw / np.where(total > 0, total, 1.)

    target = (weights(long) - weights(short)) * .5 * np.asarray(c.leverage).reshape(-1, 1)
    return target[0] if np.ndim(score) == 1 else target


def path_targets(m, c, t, removed, prev_sign=None, *, return_ranks=False):
    """退市后先重排成交额，再用新池在路径内重新标准化。"""
    removed = np.atleast_2d(removed)
    order = np.argsort(m.ranks[t], kind="stable")
    live = ~removed[:, order] & np.isfinite(m.ranks[t, order])
    ranks = np.full(removed.shape, np.nan)
    ranks[:, order] = np.where(live, live.cumsum(axis=1), np.nan)
    score = m.score(c, ranks <= c.pool, t)
    target = select_hysteresis(score, m.atrp[t], 0 if prev_sign is None else prev_sign,
                               c, m.symbols)
    return (target, ranks) if return_ranks else target


def tier(ranks):
    return np.select([ranks <= 5, ranks <= 10, ranks <= 15], [5., 10., 15.], 20.)


def dot(q, px):
    return np.einsum("...i,i->...", q, px)


def divide(x, base):
    return x / np.where(base > 0, base, 1.)


@dataclass
class Run:
    dates: list
    nav: np.ndarray
    turnover: np.ndarray
    paid: np.ndarray
    minimum: np.ndarray
    gross: np.ndarray
    trace: dict
    events: list

    def summary(self, j=0, stop=None):
        nav = self.nav[:stop, j]
        if not len(nav) or not np.isfinite(nav).all():
            raise ValueError("净值样本为空或含非有限值")
        stats = prior.metrics(nav)
        reasons = {}
        path = np.r_[1., nav]
        r = divide(np.diff(path), path[:-1])
        if len(r) < 2 or r.std(ddof=1) == 0:
            reasons["sharpe"] = "日收益样本不足或标准差为零"
        if stats["maxdd_pct"] == 0:
            reasons["calmar"] = "最大回撤为零"
        for key, value in stats.items():
            if not np.isfinite(value):
                reasons[key] = "指标非有限"
        for key in reasons:
            stats[key] = None
        return dict(**stats, invalid=reasons, turnover=self.turnover[:stop, j].sum(),
                    funding_paid=self.paid[:stop, j].sum(), exhausted=int(nav[-1] <= 0),
                    min_intraday_equity_pct=100*self.minimum[:stop, j].min(),
                    avg_gross=self.gross[:stop, j].mean(), max_gross=self.gross[:stop, j].max())


def simulate(m, configs, costs=None, *, mode="NET_FIXED", delay=False, schedule=None,
             shocks=None, trace=False, bars=False, stop=None):
    """账户并行。槽位符号与实际数量分离，逐柱按净成交计费。"""
    if mode not in ("NET_FIXED", "NET_DRIFT"):
        raise ValueError(mode)
    drift = mode == "NET_DRIFT"
    if sum((drift, delay, bool(schedule), shocks is not None, stop is not None)) > 1:
        raise ValueError("诊断模式限单项运行")
    a, d = len(configs), len(m.symbols)
    costs = [7.5]*a if costs is None else costs
    if len(costs) != a:
        raise ValueError("费用列数不匹配")
    flat = np.array([0. if isinstance(f, str) else f for f in costs])[:, None] / 10000
    scale = np.array([{"TIER_1X": 1, "TIER_2X": 2}[f] if isinstance(f, str) else 0
                      for f in costs])[:, None] / 10000
    varying = scale.any()
    start = m.dates.index(min(schedule)) if schedule else 0
    dates = m.dates[start:]
    n = len(dates)
    if shocks is not None and (shocks.shape != (n, a) or len(set(configs)) != 1):
        raise ValueError("冲击路径维度或配置不一致")
    pool = set(schedule.values() if schedule else configs)
    signals = {c: m.score(c) for c in pool} if shocks is None else {}
    periods = np.array([c.period for c in configs])
    rows = np.arange(a)
    p = max(c.period for c in pool)
    slots = np.zeros((a, p, d))
    signs = np.zeros_like(slots, dtype=np.int8)
    capital = (np.arange(p) < periods[:, None]) / periods[:, None]
    removed = np.zeros((a, d), bool)
    equity, qty, last = np.ones(a), np.zeros((a, d)), np.zeros(d)
    nav, turnover, paid, minimum, gross = [np.zeros((n, a)) for _ in range(5)]
    history, events = {}, []
    trace = trace or bars
    if trace:
        for key in ("target", "weights", "long", "short", "funding", "fee"):
            history[key] = np.zeros((n, a, d))
        history["prev_sign"] = np.zeros((n, a, p, d), dtype=np.int8)
    if bars:
        history["qty"] = np.zeros((n, 6, a, d))
        history["worst"] = np.zeros((n, 6, a))
        history["balance"] = np.zeros((n, 6, a))

    def record(move, payment):
        pnl = qty * move
        history["long"][i] += np.where(qty > 0, pnl, 0.)
        history["short"][i] += np.where(qty < 0, pnl, 0.)
        history["funding"][i] += qty * payment

    # 同日不同参数共享排序与选择逻辑。
    params = SimpleNamespace(**{k: np.array([getattr(c, k) for c in configs])
                               for k in ("k", "buffer_ext", "inverse", "leverage")})
    current, anchor = None, 0
    for i, date in enumerate(dates):
        t = start + i
        prev = equity.copy()
        minimum[i] = np.inf
        day_last = last
        for h, (opening, high, low, close, volume) in enumerate(m.prices[t]):
            if h == int(delay):
                boundary = m.first04[t] if delay else m.payments[t, 0]
                cash = dot(qty, boundary)
                paid[i] += cash
                equity += dot(qty, opening-last) - cash
                if trace:
                    record(opening-last, boundary)
                equity = np.maximum(equity, 0.)
                qty[equity == 0] = 0

                reset = schedule and date in schedule and schedule[date] != current
                if reset:
                    current, anchor = schedule[date], i
                    periods.fill(current.period)
                    slots.fill(0.)
                    signs.fill(0)
                due = (i-anchor) % periods
                previous = signs[rows, due]
                ranks = m.ranks[t]
                if shocks is not None:
                    desired, ranks = path_targets(m, configs[0], t, removed, previous,
                                                  return_ranks=True)
                else:
                    score = (np.broadcast_to(signals[current][t], qty.shape) if schedule else
                             np.stack([signals[c][t] for c in configs]))
                    desired = select_hysteresis(score, m.atrp[t], previous,
                                                current if schedule else params, m.symbols)
                empty = ~(desired != 0).any(axis=1)
                signs[rows, due] = np.sign(desired)
                signs[empty] = 0
                denom = np.where(opening > 0, opening, 1.)
                if drift:
                    capital += dot(slots, opening-day_last) - dot(slots, boundary)
                    slots[rows, due] = capital[rows, due, None] * desired / denom
                elif reset:
                    slots[:, :current.period] = desired[:, None]
                    signs[:, :current.period] = np.sign(desired[:, None])
                else:
                    slots[rows, due] = desired
                slots[empty] = 0
                if drift:
                    new = slots.sum(axis=1)
                    target = divide(new*opening, equity[:, None])
                else:
                    target = slots.sum(axis=1) / periods[:, None]
                    new = equity[:, None] * target / denom
                if ((opening <= 0) & ((qty != 0) | (target != 0))).any():
                    raise ValueError(f"{date} 换仓缺开盘价")
                fees = flat + scale*tier(ranks) if varying else flat
                delta = abs(new-qty)
                amount = dot(delta, opening)
                cost = amount * flat[:, 0]
                if varying:
                    cost = np.where(scale[:, 0] > 0, (delta*opening*fees).sum(axis=1), cost)
                turnover[i] += divide(amount, equity)
                equity = np.maximum(equity-cost, 0.)
                if drift:
                    capital[rows, due] -= cost * ~empty
                    capital -= (cost * empty / periods)[:, None] * (np.arange(p) < periods[:, None])
                qty = new
                qty[equity == 0] = 0
                gross[i] = abs(target).sum(axis=1)
                if trace:
                    history["fee"][i] += delta * opening * fees
                    history["target"][i] = target
                    history["weights"][i] = divide(qty*opening, equity[:, None])
                last = reference = opening

            if ((low <= 0) & (qty != 0)).any():
                raise ValueError(f"{date} 持仓缺四小时行情")
            payment = m.payments[t, h+1]
            if delay and h == 0:
                payment = payment + m.payments[t, 0]
            if delay and h == 1:
                payment = payment - m.first04[t]
            cash = dot(qty, payment)
            paid[i] += cash
            worst = equity + (dot(np.maximum(qty, 0), low-last)
                              + dot(np.minimum(qty, 0), high-last)) - cash
            if bars:
                history["qty"][i, h] = qty
                history["balance"][i, h] = equity
            if trace:
                record(close-last, payment)
            equity += dot(qty, close-last) - cash
            if drift:
                capital += dot(slots, close-last) - dot(slots, payment)

            if (shocks is not None and h == 0 and shocks[i].any()) or stop is not None:
                if stop is not None:
                    r, coin = np.where(((qty > 0) & (low <= reference*(1-stop))) |
                                       ((qty < 0) & (high >= reference*(1+stop))))
                    side = np.sign(qty[r, coin])
                    px = reference[coin]*(1-side*stop)
                else:
                    r = np.flatnonzero((shocks[i] != 0) & (prev > 0))
                    side = shocks[i, r]
                    value = qty[r]*opening*side[:, None]
                    coin = value.argmax(axis=1)
                    if (value.max(axis=1) <= 0).any():
                        raise ValueError("冲击日无对应持仓")
                    px = opening[coin]*np.where(side > 0, .20, 2.50)
                    rr, cc = r[side > 0], coin[side > 0]
                    removed[rr, cc] = True
                    slots[rr, :, cc] = 0.
                    signs[rr, :, cc] = 0
                    events.extend((i, int(row), int(col), int(s)) for row, col, s in zip(r, coin, side))
                q = qty[r, coin]
                fee = abs(q)*px*.002
                adjustment = q*(px-close[coin])
                np.add.at(worst, r, q*(px-np.where(q > 0, low[coin], high[coin]))-fee)
                np.add.at(equity, r, adjustment-fee)
                np.add.at(turnover[i], r, divide(abs(q)*px, prev[r]))
                if trace:
                    history["long"][i, r, coin] += np.where(q > 0, adjustment, 0.)
                    history["short"][i, r, coin] += np.where(q < 0, adjustment, 0.)
                    history["fee"][i, r, coin] += fee
                qty[r, coin] = 0
            halted = (volume == 0) & (close > 0)
            if halted.any():
                fee = abs(qty[:, halted])*close[halted]*(fees[:, halted] if varying else fees)
                turnover[i] += divide(dot(abs(qty[:, halted]), close[halted]), equity)
                equity -= fee.sum(axis=1)
                if trace:
                    history["fee"][i][:, halted] += fee
                if drift:
                    exposure = abs(slots[:, :, halted])
                    capital -= (divide(exposure, exposure.sum(axis=1, keepdims=True))
                                * fee[:, None]).sum(axis=2)
                slots[:, :, halted] = 0
                qty[:, halted] = 0
                worst = np.minimum(worst, equity)
            if bars:
                history["worst"][i, h] = worst
            minimum[i] = np.minimum(minimum[i], divide(worst, prev))
            if equity.min() <= 0:
                dead = equity <= 0
                slots[dead] = signs[dead] = capital[dead] = qty[dead] = 0
                equity[dead] = 0
            last = close
        nav[i] = equity
        if trace:
            history["prev_sign"][i] = signs
    return Run(dates, nav, turnover, paid, minimum, gross, history, events)


def exact(left, right):
    np.testing.assert_array_equal(left, right)
    return 0.


def alignment(m):
    fees = (7.5, 15., "TIER_1X", "TIER_2X")
    names = ("CTL_P1C_1D_K4", "CTL_P1C_3D_K3")
    result = {name: {} for name in names}
    # 固定费率与分层费率分别调用，避免分层列改变旧引擎的浮点归约顺序。
    for cost in fees:
        new = simulate(m, [CONTROLS[name] for name in names], [cost]*2)
        old = phase1c.simulate(m, [phase1c.DAILY, phase1c.SLOW], [cost]*2)
        for j, name in enumerate(names):
            result[name][str(cost)] = {
                key: exact(getattr(new, key)[:, j], getattr(old, key)[:, j])
                for key in ("nav", "turnover", "paid")}
    return result


def early_study(raw):
    m = load_market(raw, "2020-12-31", EARLY)
    result = {"limitation": "2020 年已在前期研究中观察，属于历史前推验证。"}
    for name, c in CANDIDATES.items():
        v = simulate(m, [c]*len(COSTS), COSTS)
        result[name] = {}
        for j, cost in enumerate(COSTS):
            active = v.gross[:, j] > 0
            first = np.flatnonzero(active)
            result[name][str(cost)] = dict(
                **v.summary(j), first_entry_date=m.dates[first[0]] if first.size else None,
                active_days=int(active.sum()), march_ret_pct=100*(v.nav[30, j]-1),
                march_min_equity_pct=100*v.minimum[:31, j].min(),
                march_active_days=int(active[:31].sum()), march_12_active=bool(active[11]))
    return result


def neighbors(c):
    changes = dict(w_mom=[(5, 10, 20), (10, 21, 42)], w_carry=[3, 14], pool=[12, 18],
                   k=[3, 5], buffer_ext=[0, 3], leverage=[.5, 1.],
                   period=[2, 4] if c.period == 3 else [2])
    for key, values in changes.items():
        for value in values:
            yield replace(c, **{key: value})


def plateau(m, c):
    fees = (7.5, 15., "TIER_1X")
    configs = list(neighbors(c))
    v = simulate(m, [x for x in configs for _ in fees], fees*len(configs))
    return {x.key: dict(eligible_for_promotion=False,
                        costs={str(f): v.summary(i*len(fees)+j) for j, f in enumerate(fees)})
            for i, x in enumerate(configs)}


GRID = [Config(factor, period=p, pool=n)
        for factor, p, n in product(("MC", "RMC"), (1, 3), (15, 20))]
GRIDS = {"wf_main": GRID, "wf_mc_only": GRID[:4], "wf_rmc_only": GRID[4:]}


def winner(stats):
    valid = {c: r for c, r in stats.items()
             if r["sharpe"] is not None and np.isfinite(r["sharpe"])}
    if not valid:
        raise ValueError("训练期没有有效夏普")
    top = max(r["sharpe"] for r in valid.values())
    return min((c for c, r in valid.items() if top-r["sharpe"] < 1e-12),
               key=lambda c: (valid[c]["turnover"], c.key))


def training_plan(train, grid):
    plan = {}
    for year in range(2023, 2027):
        date = f"{year}-01-01"
        if date in train.dates:
            end = train.dates.index(date)
            plan[date] = winner({c: train.summary(GRID.index(c), end) for c in grid})
    return plan


def walk_forward(m):
    fees = (7.5, 15., "TIER_1X")
    result = {}
    for cost in (15., 7.5):
        train = simulate(m, GRID, [cost]*len(GRID))
        for name, grid in GRIDS.items():
            plan = training_plan(train, grid)
            if plan:
                v = simulate(m, [MC]*len(fees), fees, schedule=plan)
                result[f"{name}_{cost}"] = dict(
                    plan={date: c.key for date, c in plan.items()},
                    tests={str(f): v.summary(j) for j, f in enumerate(fees)})
    return result


def prefix_checks(raw, m):
    def paths(market):
        group = list(CANDIDATES.values())
        train = simulate(market, GRID, [15.]*len(GRID))
        plan = training_plan(train, GRID)
        return dict(fixed=simulate(market, group, trace=True),
                    delay=simulate(market, group, delay=True, trace=True), train=train,
                    wf=simulate(market, [MC], [15.], schedule=plan, trace=True) if plan else None)

    def compare(left, right):
        n = len(right.dates)
        assert left.dates[:n] == right.dates
        for field in ("nav", "turnover", "paid", "minimum", "gross"):
            exact(getattr(left, field)[:n], getattr(right, field))
        for key in right.trace:
            exact(left.trace[key][:n], right.trace[key])

    noon = load_market(raw, hour=12)
    full = paths(m)
    full_noon = simulate(noon, list(CANDIDATES.values()), trace=True)
    result = {}
    for cut in ("2022-06-30", "2024-06-30"):
        partial = read_raw(cut, physical=True)
        sub, sub_noon = (load_market(partial, cut, hour=h) for h in (0, 12))
        for left, right in ((m, sub), (noon, sub_noon)):
            n = len(right.dates)
            for key in ("atrp", "ranks", "prices", "payments", "first04"):
                exact(getattr(left, key)[:n], getattr(right, key))
            for key in ("beta", "resid"):
                exact(getattr(left, key).iloc[:n+right.offset].values, getattr(right, key).values)
            for c in GRID:
                exact(left.score(c)[:n], right.score(c))
            for key, value in right.cache.items():
                exact(left.raw(*key)[:n], value)
        short = paths(sub)
        for name, v in short.items():
            if v is not None:
                compare(full[name], v)
        compare(full_noon, simulate(sub_noon, list(CANDIDATES.values()), trace=True))
        result[cut] = dict(files=len(partial)*2, days=len(sub.dates), noon_days=len(sub_noon.dates),
                           wf_days=len(short["wf"].dates) if short["wf"] else 0, max_error=0.)
    return result


def ic_labels(m, c, horizon):
    """先锁定全池排名，再匹配标签。缺失币不触发补位。"""
    score = pd.DataFrame(m.score(c), columns=m.symbols, index=m.dates).sort_index(axis=1)
    score = score.where(np.isfinite(score))
    rank = score.rank(axis=1, ascending=False, method="first")
    count = rank.count(axis=1)
    long, short = rank <= c.k, rank.gt(count-c.k, axis=0)
    ic_rank = score.rank(axis=1)
    valid = m.close.iloc[m.offset:].notna()
    complete = valid.rolling(horizon).sum().shift(1-horizon) == horizon
    end = m.close.iloc[m.offset:].shift(1-horizon).where(complete)
    start = pd.DataFrame(m.prices[:, 0, 0], columns=m.symbols, index=end.index)
    label = end / start.where(start > 0) - 1.
    label.index = m.dates
    label = label[score.columns].where(score.notna())
    pairs = label.count(axis=1)
    spread = label.where(long).mean(axis=1) - label.where(short).mean(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        ic = ic_rank.corrwith(label.rank(axis=1), axis=1)
    return pd.DataFrame(dict(ic=ic.where(pairs >= 2), spread=spread.where(count >= 2*c.k),
                             missing=(score.notna() & label.isna()).sum(axis=1),
                             long_count=label.where(long).count(axis=1),
                             short_count=label.where(short).count(axis=1)))


def attribution(m, c, v):
    frames = {h: ic_labels(m, c, h) for h in (1, 3)}
    annual, ic = {}, {}
    for year in sorted({d[:4] for d in m.dates}):
        ids = np.flatnonzero([d.startswith(year) for d in m.dates])
        start = v.nav[ids[0]-1, 0] if ids[0] else 1.
        amounts = {k: v.trace[k][ids, 0].sum() for k in ("long", "short", "funding", "fee")}
        change = v.nav[ids[-1], 0]-start
        error = abs(amounts["long"]+amounts["short"]-amounts["funding"]-amounts["fee"]-change)
        assert error < 1e-9
        annual[year] = dict(amounts=amounts, net_change=change, residual=error)
        ic[year] = {}
        for h, frame in frames.items():
            rows = frame.iloc[ids]
            ic[year][f"{h}D"] = dict(
                ic=rows.ic.mean() if rows.ic.count() else None,
                spread=rows.spread.mean() if rows.spread.count() else None,
                missing_labels=int(rows.missing.sum()), missing_ic_days=int(rows.ic.isna().sum()),
                missing_spread_days=int(rows.spread.isna().sum()))
    return annual, ic


def concentration(raw, m, c, v):
    tr = v.trace
    pnl = (tr["long"] + tr["short"] - tr["funding"] - tr["fee"])[:, 0].sum(axis=0)
    assert abs(pnl.sum() - (v.nav[-1, 0]-1)) < 1e-9
    order = sorted(range(len(pnl)), key=lambda j: (-pnl[j], m.symbols[j]))
    coins = {m.symbols[j]: pnl[j] for j in order}
    out = {}
    for k in (1, 2, 3):
        removed = list(coins)[:k]
        # 若 BTC 被移除，只保留回归用市场序列，不再给它成交额排名。
        subset = {s: pair for s, pair in raw.items() if s not in removed or s == "BTC"}
        reduced = load_market(subset, m.dates[-1], m.dates[0])
        if "BTC" in removed:
            j = reduced.symbols.index("BTC")
            ranks = reduced.ranks
            ranks -= ranks > ranks[:, [j]]
            ranks[:, j] = np.nan
        v_out = simulate(reduced, [c, c], [7.5, "TIER_1X"])
        out[str(k)] = dict(removed=removed, costs={"7.5": v_out.summary(),
                                                  "TIER_1X": v_out.summary(1)})
    return dict(coins=coins, leave_out=out)


def deterministic(m, v, column=0, stop=None):
    """从每根柱的真实期初账本出发。冲击腿当柱退出，其余腿逐柱走到日末。"""
    qty = v.trace["qty"][:, :, column]
    op, high, low, close, volume = (m.prices[:, :, j] for j in range(5))
    reference = np.concatenate((op[:, :1], close[:, :-1]), axis=1)
    prev = np.r_[1., v.nav[:-1, column]]
    result = {}
    for side, name, factor in ((1, "long", .05), (-1, "short", 3.)):
        nominal = side*qty*op
        day, hour = np.where(nominal.max(axis=2) > 0)
        if not len(day):
            result[name] = None
            continue
        coin = nominal.argmax(axis=2)[day, hour]
        key = day, hour, coin
        px = op[key]*factor
        if stop is not None:
            trigger = op[day, 0, coin]*(1-side*stop)
            px = np.maximum(px, trigger) if side > 0 else np.minimum(px, trigger)
        fee = abs(qty[key])*px*.002
        balance = v.trace["balance"][day, hour, column].copy()
        worst = balance.copy()
        for h in range(6):
            rows = np.flatnonzero(hour <= h)
            t = day[rows]
            q = qty[t, h].copy()
            hit = hour[rows] == h
            q[np.flatnonzero(~hit), coin[rows[~hit]]] = 0.
            adverse = np.where(q > 0, low[t, h], high[t, h])
            end = close[t, h].copy()
            charges = np.where(volume[t, h] == 0, abs(q)*end*.00075, 0.)
            if stop is not None:
                threshold = op[t, 0]*(1-np.sign(q)*stop)
                triggered = q*(adverse-threshold) <= 0
                adverse[triggered] = end[triggered] = threshold[triggered]
                charges[triggered] = abs(q[triggered])*threshold[triggered]*.002
            r = rows[hit]
            shock = np.flatnonzero(hit), coin[r]
            adverse[shock] = end[shock] = px[r]
            charges[shock] = fee[r]
            basis = reference[t, h] + m.payments[t, h+1]
            bottom = balance[rows] + (q*(adverse-basis)-charges).sum(axis=1)
            worst[rows] = np.minimum(worst[rows], bottom)
            balance[rows] += (q*(end-basis)-charges).sum(axis=1)
        loss = 1-np.maximum(balance, 0.)/prev[day]
        ratio = worst/prev[day]

        def record(i):
            return dict(date=m.dates[day[i]], hour=int(hour[i]*4), coin=m.symbols[coin[i]],
                        shock_price=px[i], fee=fee[i], end=balance[i], worst=worst[i])

        result[name] = dict(bars=len(day), max_day_loss=loss.max(), min_equity=ratio.min(),
                            breached=bool((worst <= 0).any()), worst_day=record(loss.argmax()),
                            worst_bar=record(ratio.argmin()))
    return result


def sample_events(held, runs, seed=SEED):
    days = np.flatnonzero(held)
    events = np.zeros((len(held), runs), dtype=np.int8)
    rng = np.random.default_rng(seed)
    for j in range(runs):
        events[rng.choice(days, 5, replace=False), j] = (1, 1, 1, -1, -1)
    return events


def monte_carlo(m, c, normal, runs=1000, batch=250):
    events = sample_events(normal.gross[:, 0] > 0, runs)
    paths = []
    for i in range(0, runs, batch):
        part = events[:, i:i+batch]
        v = simulate(m, [c]*part.shape[1], shocks=part)
        nav = np.vstack((np.ones(part.shape[1]), v.nav))
        paths.append((nav[-1]**(365.25/len(v.dates))-1,
                      1-(nav/np.maximum.accumulate(nav, axis=0)).min(axis=0),
                      v.minimum.min(axis=0) < .25))
    cagr, dd, below = np.hstack(paths)

    def percentiles(x):
        return dict(zip(("P50", "P95", "P99"), np.percentile(100*x, [50, 95, 99])))

    return dict(seed=SEED, runs=runs, cagr_pct=percentiles(cagr), maxdd_pct=percentiles(dd),
                below_25_pct_ratio=below.mean())


def break_even(values, level):
    if any(v is None or not np.isfinite(v) for v in values):
        return dict(value=None, reason="扫描指标无效")
    y = np.asarray(values)-level
    for i, (left, right) in enumerate(zip(y, y[1:])):
        if left >= 0 >= right and left > right:
            return dict(value=SCAN[i]+left*(SCAN[i+1]-SCAN[i])/(left-right), status="crossed")
    status = "above_max" if y.min() > 0 else "below_min" if y.max() < 0 else "no_downcross"
    return dict(value=None, status=status)


def execution(m, c):
    def curve(fees, **options):
        v = simulate(m, [c]*len(fees), fees, **options)
        return {str(f): v.summary(j) for j, f in enumerate(fees)}

    fixed = curve(SCAN + COSTS[-2:])
    limits = {f"{key}_{level}": break_even([fixed[str(f)][key] for f in SCAN], level)
              for key, level in (("sharpe", 1.), ("sharpe", .8), ("cagr_pct", 0.))}
    return dict(curve=fixed, limits=limits, delay=curve(COSTS, delay=True),
                drift=curve(COSTS, mode="NET_DRIFT"))


def utc_study(raw, configs):
    results = {name: {} for name in configs}
    for hour in HOURS:
        market = load_market(raw, hour=hour)
        v = simulate(market, list(configs.values()))
        for j, name in enumerate(configs):
            results[name][str(hour)] = v.summary(j)
    return results


def controls(m):
    """仅对诊断列的净日收益施加一次 H1，原始成交账本保持不变。"""
    v = simulate(m, list(CONTROLS.values()))
    result = {}
    for j, (name, c) in enumerate(CONTROLS.items()):
        if name.endswith("_H1"):
            path = np.r_[1., v.nav[:, j]]
            nav = peak = 1.
            for i, r in enumerate(divide(np.diff(path), path[:-1])):
                dd = 1-nav/peak
                nav *= 1+r*(.35 if dd >= .18 else .65 if dd >= .12 else 1.)
                peak = max(peak, nav)
                v.nav[i, j] = nav
        result[name] = dict(config_key=c.key, eligible_for_promotion=False, **v.summary(j))
    return result


def research(raw, m, c, utc):
    """单个主力的模块 2–4，供第二阶段全量编排调用。"""
    v = simulate(m, [c], bars=True)
    annual, ic = attribution(m, c, v)
    stops = {}
    for level in (.25, .35):
        guarded = simulate(m, [c], bars=True, stop=level)
        stops[str(level)] = dict(**guarded.summary(), shock=deterministic(m, guarded, stop=level))
    return dict(config_key=c.key, eligible_for_promotion=True, execution=execution(m, c),
                plateau=plateau(m, c), attribution=annual, ic=ic, utc=utc, stops=stops,
                concentration=concentration(raw, m, c, v), shock=deterministic(m, v),
                mc=monte_carlo(m, c, v))


if __name__ == "__main__":
    # 第一阶段只做内存自检，不生成第二阶段结果文件。
    raw = read_raw()
    market = load_market(raw)
    print("清单统计", manifest_stats(raw))
    print("实时对齐", alignment(market))
    print("物理截断", prefix_checks(raw, market))
    early = early_study(raw)
    for name in CANDIDATES:
        row = early[name]["7.5"]
        print(name, "首次建仓", row["first_entry_date"], "三月持仓天数", row["march_active_days"])
