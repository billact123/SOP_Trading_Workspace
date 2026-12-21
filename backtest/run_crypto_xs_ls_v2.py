"""XS v2 离线研究、双核账户压力测试与预注册门禁认证。"""
from __future__ import annotations

import io
import json
from concurrent.futures import ProcessPoolExecutor
from unittest.mock import patch
from collections import Counter
from dataclasses import dataclass, field, replace
from itertools import product
from operator import eq, ge, gt, le, lt
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

import run_crypto_xs_ls_phase1b as phase1b
import run_crypto_xs_ls_phase1c as phase1c
import run_crypto_xs_ls_research as prior
import run_dir3_cta_cert as dir3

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


SCHEMA = "crypto_xs_ls_v2.v1"
OUTPUT = Path(__file__).with_name("results_crypto_xs_ls_v2.json")
SAMPLE = dict(seed=20261213, block=30, horizon=1825, runs=5000)
GROUPS = ("Q4_BASE", "Q4_A1_US_150", "PIT30_BASE", "PIT30_A1_US_150")
CALENDAR = pd.date_range("2021-01-04", "2026-12-02").strftime("%Y-%m-%d").tolist()
BOUNDS = dict(warmup="2020-01-01", early=[EARLY, "2020-12-31"], main=[START, END],
              wf=["2023-01-01", END], joint_open=CALENDAR[0], joint=[CALENDAR[1], CALENDAR[-1]],
              joint_days=2158, initial_usd=10000)
INTERNAL = {"70/30": .30, "60/40": .40, "50/50": .50}
EXTERNAL = {"65/35": (.65, .35), "60/40": (.60, .40)}
THREE = {"60/30/10": (.6, .3, .1), "55/30/15": (.55, .3, .15)}
XS_COSTS = ("TIER_1X", "7.5")
LIMITATION = ("固定母池存在退市遗漏与幸存者偏差。2020 年为已观察的历史前推段。"
              "RMC 排除 BTC，2020-03-12 空仓，03-31 首次建仓，三月持仓一天。"
              "双核加密每日按固定名义配比合成，忽略内部再平衡成本。")


def foundations():
    """只在读取历史底座期间为旧 CSV 读取器提供二进制只读流。"""
    def csv_reader(path, mode, **options):
        if mode != "r":
            raise ValueError("底座仅允许只读")
        return io.TextIOWrapper(Path(path).open("rb"), **options)

    with patch.object(phase1c.clean, "open", csv_reader, create=True):
        return phase1c.foundations()


def unified_scalar(daily, weights=(.65, .35), *, xs_h1=False, initial=10000.):
    """逐日独立标量参考。只记录资金余额与永久锁存标志。"""
    value = [initial*w for w in weights]
    nav, peak = [1.]*len(weights), [1.]*len(weights)
    locked = [False]*len(weights)
    ledger, flags = [], []
    for returns in daily:
        for j, r in enumerate(returns):
            if locked[j] or weights[j] == 0:
                continue
            low, high, limit = ((.15, .22, .35), (.18, .28, .40), (.12, .18, .30))[j]
            mult = 1.
            if j < 2 or xs_h1:
                if nav[j] <= peak[j]*(1-high):
                    mult = .35
                elif nav[j] <= peak[j]*(1-low):
                    mult = .65
            factor = 1+float(r)*mult
            value[j] *= factor
            nav[j] *= factor
            peak[j] = max(nav[j], peak[j])
            locked[j] = nav[j] <= peak[j]*(1-limit)
        live = [j for j, w in enumerate(weights) if w and not locked[j]]
        if len(live) > 1:
            total = sum(value[j] for j in live)
            denom = sum(weights[j] for j in live)
            target = {j: weights[j]/denom for j in live}
            if any(abs(value[j]-total*target[j]) >= .08*total for j in live):
                diff = {j: value[j]-target[j]*total for j in live}
                excess = sum(max(x, 0.) for x in diff.values())
                need = sum(max(-x, 0.) for x in diff.values())
                move = min(excess, need, .15*total)
                if move >= 10:
                    for j, x in diff.items():
                        if x > 0:
                            value[j] -= move*(x/excess)
                        else:
                            value[j] += move*.9995*(-x/need)
        ledger.append(value.copy())
        flags.append(locked.copy())
    return ledger, flags


def rebalance(value, live, weights):
    """只在活跃子账户之间分配资金，收款方承担 5 bps。"""
    active = value*live
    total = active.sum(axis=0)
    target = divide(weights*live, (weights*live).sum(axis=0))
    skew = abs(active-total*target)
    hit = np.flatnonzero((live.sum(axis=0) >= 2) & (skew >= .08*total).any(axis=0))
    if not hit.size:
        return hit
    diff = active[:, hit] - target[:, hit]*total[hit]
    outflow, inflow = np.maximum(diff, 0.), np.maximum(-diff, 0.)
    surplus, deficit = outflow.sum(axis=0), inflow.sum(axis=0)
    move = np.minimum(np.minimum(surplus, deficit), .15*total[hit])
    move[move < 10.] = 0.
    value[:, hit] += (move*.9995)*divide(inflow, deficit) - move*divide(outflow, surplus)
    return hit[move > 0]


def unified_paths(daily, indices, weights=(.65, .35), *, xs_h1=False, trace=False,
                  initial=10000., replay=True):
    """列为独立路径。风险账只受收益影响，资金账另计划转和费用。"""
    daily = np.asarray(daily, float)
    k = len(weights)
    if (k not in (2, 3) or daily.ndim != 2 or daily.shape[1] != k or
            not np.isfinite(daily).all() or (daily <= -1).any() or
            min(weights) < 0 or abs(sum(weights)-1) > 1e-12):
        raise ValueError("账户权重或日收益无效")
    n, horizon = indices.shape
    w = np.asarray(weights)[:, None]
    nav = np.ones((k, n))
    peak, value = nav.copy(), initial*w*nav
    locked = np.zeros_like(nav, bool)
    low, high, limit = (1-np.array(x[:k])[:, None] for x in
                        ((.15, .18, .12), (.22, .28, .18), (.35, .40, .30)))
    if not xs_h1 and k == 3:
        low[2] = high[2] = 0.
    counts = np.zeros(n, int)
    top, mdd = np.full(n, float(initial)), np.zeros(n)
    ledger = np.empty((n, horizon, k)) if trace else None
    flags = np.empty_like(ledger, bool) if trace else None
    for t, ix in enumerate(np.ascontiguousarray(indices.T)):
        ret = daily[ix].T.copy()
        if replay:
            ret *= np.where(nav <= peak*high, .35, np.where(nav <= peak*low, .65, 1.))
        ret[locked] = 0.
        factor = 1+ret
        nav *= factor
        value *= factor
        np.maximum(peak, nav, out=peak)
        locked |= (nav <= peak*limit) & (w > 0)
        if np.count_nonzero(w) > 1:
            counts[rebalance(value, ~locked & (w > 0), w)] += 1
        total = value.sum(axis=0)
        np.maximum(top, total, out=top)
        np.maximum(mdd, (top-total)/top, out=mdd)
        if trace:
            ledger[:, t], flags[:, t] = value.T, locked.T
    return dict(mdd_pct=mdd*100, trips=locked.any(axis=0), ledger=ledger,
                flags=flags, rebals=counts)


def history_metrics(ledger):
    curve = ledger.sum(axis=1)/10000
    stats = prior.metrics(curve)
    if stats["maxdd_pct"] == 0 or pd.Series(np.r_[1., curve]).pct_change().std() == 0:
        raise ValueError("联合历史最大回撤或收益波动为零，指标无效")
    return stats


def joint_summary(daily, indices, weights, xs_h1=False):
    hist = unified_paths(daily, np.arange(len(daily))[None, :], weights,
                         trace=True, xs_h1=xs_h1)
    paths = unified_paths(daily, indices, weights, xs_h1=xs_h1)
    p50, p95, p99 = np.percentile(paths["mdd_pct"], [50, 95, 99])
    return dict(history=history_metrics(hist["ledger"][0]),
                history_latched=hist["flags"][0, -1].tolist(), rebalances=int(hist["rebals"][0]),
                p50=p50, p95=p95, p99=p99, p_trip=paths["trips"].mean())


def xs_series(m):
    result = {}
    for name, c in CANDIDATES.items():
        v = simulate(m, [c, c], ["TIER_1X", 7.5])
        curve = pd.DataFrame(v.nav, index=m.dates, columns=XS_COSTS).loc[CALENDAR]
        if len(curve) != 2159 or not (curve > 0).all().all():
            raise ValueError("XS 联合日历缺失或净值非正")
        result[name] = curve.pct_change(fill_method=None).iloc[1:].to_dict("list")
    return result


def joint_group(raw, xs, single=False):
    """每组使用相同的块抽样索引。单加密账户以零美股权重独立重放。"""
    idx = dir3.block_indices(len(CALENDAR)-1, **SAMPLE)
    external = {"单账户": (0., 1.)} if single else EXTERNAL
    unified, three = {}, {}
    for label, weights in external.items():
        unified[label] = {"baseline": joint_summary(raw, idx, weights)}
    for name, costs in xs.items():
        for label in external:
            unified[label][name] = {}
        three[name] = {}
        for cost, returns in costs.items():
            for label, weights in external.items():
                cases = unified[label][name][cost] = {}
                for ratio, share in INTERNAL.items():
                    mixed = raw.copy()
                    mixed[:, 1] = (1-share)*raw[:, 1] + share*np.asarray(returns)
                    cases[ratio] = joint_summary(mixed, idx, weights)
            if not single:
                daily = np.column_stack((raw, returns))
                three[name][cost] = {
                    weight: {mode: joint_summary(daily, idx, w, mode == "H1")
                             for mode in ("off", "H1")} for weight, w in THREE.items()}
    return unified, three


def joint_study(m, workers):
    checks, series = foundations()
    xs = xs_series(m)
    tasks = {g: workers.submit(joint_group, series[g, True], xs) for g in GROUPS}
    single = workers.submit(joint_group, series[GROUPS[0], True], xs, True)
    archive = json.loads(OUTPUT.with_name("results_crypto_xs_ls_phase1c.json").read_bytes())
    historical, unified, three = {}, {}, {}
    for g in GROUPS:
        # 仅归档核对使用已带风控的原版序列。
        old = unified_paths(series[g, False], np.arange(2158)[None, :], trace=True, replay=False)
        actual = history_metrics(old["ledger"][0])
        expected = archive["joint"]["groups"][g]["65/35"]["history"]
        error = max(abs(actual[k]-expected[k]) for k in actual)
        if error >= 1e-10:
            raise ValueError(f"{g} 归档核对失败 {error}")
        historical[g] = dict(history=expected, max_error=error)
    for g, task in tasks.items():
        unified[g], three[g] = task.result()
        print("联合账户完成", g, flush=True)
    return dict(archive=dict(checks=checks, historical=historical), unified_crypto=unified,
                single_crypto_account=single.result()[0]["单账户"], three_subaccount=three)


def finite(value):
    return (isinstance(value, (int, float, np.number)) and not isinstance(value, bool)
            and bool(np.isfinite(value)))


def gate_seven(joint, name):
    passed = []
    details = {}
    for ratio in ("70/30", "60/40"):
        failures = {}
        for g in GROUPS:
            cases = joint["unified_crypto"][g]["65/35"]
            base, mixed = cases["baseline"], cases[name]["TIER_1X"][ratio]
            bad = []
            for key in ("calmar", "sharpe", "p95", "p99", "p_trip"):
                a, b = ((r["history"] if key in ("calmar", "sharpe") else r)[key]
                        for r in (mixed, base))
                if not finite(a) or not finite(b):
                    bad.append(key+" 无效")
                elif not (a > b if key in ("calmar", "sharpe") else
                          a <= b if key == "p_trip" else a < b):
                    bad.append(key)
            if bad:
                failures[g] = bad
        if not failures:
            passed.append(ratio)
        details[ratio] = failures
    return passed, details


def evaluate(data, name):
    """以未舍入值逐门判定。无效观测不能计为通过。"""
    if name not in CANDIDATES:
        raise ValueError("仅冻结主力可参评")
    row = data[name]
    invalid = []

    def ok(r, **bounds):
        result = True
        for key, (op, limit) in bounds.items():
            value = r[key]
            if not finite(value):
                invalid.append(f"{key} 无效：{r.get('invalid', {}).get(key, '缺失或非有限')}")
                result = False
            elif not op(value, limit):
                result = False
        return bool(result)

    stress = row["execution"]["curve"]["TIER_2X"]
    safety = dict(min_intraday_equity_pct=(gt, 25.), exhausted=(eq, 0))
    g1 = ok(stress, sharpe=(ge, .9), maxdd_pct=(le, 22.), turnover=(ge, 0), **safety)
    good = [key for key, p in row["plateau"].items()
            if ok(p["costs"]["7.5"], cagr_pct=(ge, 12.), sharpe=(ge, 1.1),
                  maxdd_pct=(le, 22.), **safety)]
    total = len(list(neighbors(CANDIDATES[name])))
    g2 = len(good)*4 >= total*3 and len(row["plateau"]) == total
    wf = data["walk_forward"]["wf_main_15.0"]["tests"]
    g3 = all((ok(data["early"][name]["7.5"], ret_pct=(gt, 0), maxdd_pct=(le, 25.),
                 min_intraday_equity_pct=(gt, 25.), active_days=(ge, 180)),
              ok(wf["15.0"], sharpe=(ge, .9)), ok(wf["TIER_1X"], sharpe=(ge, 1.))))
    leave = row["concentration"]["leave_out"]["2"]["costs"]["7.5"]
    g4 = ok(leave, cagr_pct=(ge, 12.), sharpe=(ge, .95), maxdd_pct=(le, 25.))
    shocks = [row["shock"][side] for side in ("long", "short")]
    g5 = all(s and ok(s, max_day_loss=(lt, .25), min_equity=(gt, .25))
             and s["breached"] is False for s in shocks)
    hours = [h for h in HOURS if ok(row["utc"][str(h)], sharpe=(ge, 1.), maxdd_pct=(le, 25.))]
    g6 = len(hours) >= 5 and ok(row["execution"]["delay"]["7.5"], sharpe=(ge, .9))
    passing, gaps = gate_seven(data["joint"], name)
    flags = {str(j): flag for j, flag in enumerate((g1, g2, g3, g4, g5, g6, bool(passing)), 1)}
    return dict(flags=flags, count=sum(flags.values()), failed=[k for k in flags if not flags[k]],
                plateau_pass=len(good), plateau_total=total, utc_pass=hours, ratios=passing,
                joint_gaps=gaps, invalid=invalid)


def decide(data):
    gates = data["gates"]
    full, conditional = [], []
    for name in CANDIDATES:
        flags = gates[name]["flags"]
        if all(flags[str(i)] for i in range(1, 8)):
            full.append(name)
        elif sum(flags.values()) >= 5 and all(flags[i] for i in ("1", "5", "7")):
            conditional.append(name)

    def order(name):
        row = data[name]
        tier2 = row["execution"]["curve"]["TIER_2X"]
        return (-tier2["sharpe"], max(s["max_day_loss"] for s in row["shock"].values()),
                tier2["turnover"], row["config_key"])

    return dict(verdict="Go" if full else "Conditional-Go" if conditional else "No-Go",
                winner=min(full, key=order) if full else None, conditional=conditional,
                gaps={n: gates[n]["failed"] for n in CANDIDATES})


def require(condition, path):
    if not condition:
        raise ValueError(f"认证数据不符合契约：{path}")


def keys(obj, expected, path):
    require(isinstance(obj, dict) and set(obj) == set(expected), path)


def numbers(row, fields, path):
    for field in fields:
        require(finite(row.get(field)), f"{path}.{field}")


METRICS = ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe")
STATS = (*METRICS, "turnover", "funding_paid", "min_intraday_equity_pct",
         "avg_gross", "max_gross", "exhausted")


def check_stats(row, path):
    numbers(row, STATS, path)
    require(row["exhausted"] in (0, 1) and row["maxdd_pct"] > 0 and row["invalid"] == {}, path)


def check_joint(joint):
    keys(joint, ("archive", "unified_crypto", "single_crypto_account", "three_subaccount"), "联合")
    archive = joint["archive"]
    keys(archive, ("checks", "historical"), "归档")
    keys(archive["checks"], (*GROUPS, "CORE6"), "底座")
    keys(archive["historical"], GROUPS, "历史归档")
    for row in archive["checks"].values():
        require(0 <= row["max_error"] < 1e-6, "底座误差")
    for row in archive["historical"].values():
        numbers(row["history"], METRICS, "归档")
        require(0 <= row["max_error"] < 1e-10, "历史误差")

    def summary(row, width):
        keys(row, ("history", "history_latched", "rebalances", "p50", "p95", "p99", "p_trip"),
             "账户摘要")
        keys(row["history"], METRICS, "历史")
        numbers(row["history"], METRICS, "历史")
        numbers(row, ("p50", "p95", "p99", "p_trip", "rebalances"), "抽样")
        require(row["history"]["maxdd_pct"] > 0 and 0 <= row["p_trip"] <= 1 and
                0 <= row["p50"] <= row["p95"] <= row["p99"] <= 100 and
                len(row["history_latched"]) == width and
                all(type(v) is bool for v in row["history_latched"]), "联合账户范围")

    def cases(table, three=False):
        keys(table, CANDIDATES if three else (*CANDIDATES, "baseline"), "联合候选")
        if not three:
            summary(table["baseline"], 2)
        for name in CANDIDATES:
            keys(table[name], XS_COSTS, name)
            for costs in table[name].values():
                keys(costs, THREE if three else INTERNAL, "内部配比")
                for row in costs.values():
                    if three:
                        keys(row, ("off", "H1"), "三账户风控")
                        for case in row.values():
                            summary(case, 3)
                    else:
                        summary(row, 2)

    cases(joint["single_crypto_account"])
    for field in ("unified_crypto", "three_subaccount"):
        keys(joint[field], GROUPS, field)
    for g in GROUPS:
        keys(joint["unified_crypto"][g], EXTERNAL, g)
        for table in joint["unified_crypto"][g].values():
            cases(table)
        cases(joint["three_subaccount"][g], True)


def check_candidate(name, c, row):
    fields = ("eligible_for_promotion", "config_key", "execution", "plateau", "attribution",
              "ic", "concentration", "shock", "mc", "utc", "stops")
    keys(row, fields, name)
    require(row["eligible_for_promotion"] is True and row["config_key"] == c.key, name)
    exe = row["execution"]
    keys(exe, ("curve", "limits", "delay", "drift"), "执行")
    for mode in ("curve", "delay", "drift"):
        fees = SCAN+COSTS[-2:] if mode == "curve" else COSTS
        keys(exe[mode], map(str, fees), mode)
        for stats in exe[mode].values():
            check_stats(stats, mode)
    keys(exe["limits"], ("sharpe_1.0", "sharpe_0.8", "cagr_pct_0.0"), "扫描")
    keys(row["utc"], map(str, HOURS), "切点")
    for stats in row["utc"].values():
        check_stats(stats, "切点")
    keys(row["plateau"], (p.key for p in neighbors(c)), "高原")
    for point in row["plateau"].values():
        keys(point, ("eligible_for_promotion", "costs"), "邻点")
        require(point["eligible_for_promotion"] is False, "邻点禁晋级")
        keys(point["costs"], ("7.5", "15.0", "TIER_1X"), "邻点费用")
        for stats in point["costs"].values():
            check_stats(stats, "邻点")
    for key in ("attribution", "ic"):
        keys(row[key], map(str, range(2021, 2027)), key)
    for year, r in row["attribution"].items():
        amounts = r["amounts"]
        numbers(amounts, ("long", "short", "funding", "fee"), "归因")
        change = amounts["long"]+amounts["short"]-amounts["funding"]-amounts["fee"]
        require(abs(change-r["net_change"]) == r["residual"] < 1e-9, "归因残差")
        keys(row["ic"][year], ("1D", "3D"), "IC")
        for item in row["ic"][year].values():
            numbers(item, ("ic", "spread", "missing_labels", "missing_ic_days",
                           "missing_spread_days"), "IC")
    con = row["concentration"]
    require(len(con["coins"]) == 34 and all(map(finite, con["coins"].values())), "贡献")
    keys(con["leave_out"], ("1", "2", "3"), "剔币")
    for k, item in con["leave_out"].items():
        require(item["removed"] == sorted(con["coins"], key=lambda s: (-con["coins"][s], s))[:int(k)],
                "剔币顺序")
        keys(item["costs"], XS_COSTS, "剔币费用")
        for stats in item["costs"].values():
            check_stats(stats, "剔币")
    keys(row["stops"], ("0.25", "0.35"), "止损")
    for case in (row, *row["stops"].values()):
        if case is not row:
            check_stats(case, "止损")
        keys(case["shock"], ("long", "short"), "冲击")
        for s in case["shock"].values():
            numbers(s, ("max_day_loss", "min_equity", "bars"), "冲击")
            require(s["bars"] > 0 and type(s["breached"]) is bool, "穿仓")
            for key in ("worst_day", "worst_bar"):
                require(s[key]["hour"] in HOURS and s[key]["coin"] in con["coins"], key)
                numbers(s[key], ("shock_price", "fee", "end", "worst"), key)
    mc = row["mc"]
    keys(mc, ("seed", "runs", "cagr_pct", "maxdd_pct", "below_25_pct_ratio"), "蒙特卡洛")
    require(mc["seed"] == SEED and mc["runs"] == 1000 and
            0 <= mc["below_25_pct_ratio"] <= 1, "随机路径")
    for key in ("cagr_pct", "maxdd_pct"):
        keys(mc[key], ("P50", "P95", "P99"), key)
        numbers(mc[key], ("P50", "P95", "P99"), key)
        require(mc[key]["P50"] <= mc[key]["P95"] <= mc[key]["P99"], key)


def validate(data):
    """只从原始指标重算门禁和决选，拒绝缺项、额外候选和非有限数值。"""
    json.dumps(data, allow_nan=False)
    keys(data, ("schema_version", "seed", "sampling", "bounds", "manifest_stats", "limitation",
                "alignment", "prefix", "early", "walk_forward", "controls", *CANDIDATES,
                "joint", "gates", "decision"), "根节点")
    require(data["schema_version"] == SCHEMA and data["seed"] == SEED and
            data["sampling"] == SAMPLE and data["bounds"] == BOUNDS and
            data["limitation"] == LIMITATION, "研究范围")
    meta = data["manifest_stats"]
    require(meta["symbols"] == 34 and meta["files"] == 68 and
            meta["intervals_hours"] == {"1": 208, "2": 98, "4": 13854, "8": 209522}, "清单")
    keys(data["alignment"], ("CTL_P1C_1D_K4", "CTL_P1C_3D_K3"), "实时对齐")
    for table in data["alignment"].values():
        keys(table, ("7.5", "15.0", "TIER_1X", "TIER_2X"), "对齐费用")
        for result in table.values():
            require(result == dict(nav=0., turnover=0., paid=0.), "对齐误差")
    keys(data["prefix"], ("2022-06-30", "2024-06-30"), "物理截断")
    for cut, days, wf in (("2022-06-30", 546, 0), ("2024-06-30", 1277, 547)):
        require(data["prefix"][cut] == dict(files=68, days=days, noon_days=days-1,
                                            wf_days=wf, max_error=0.), cut)
    keys(data["controls"], CONTROLS, "对照")
    for name, c in CONTROLS.items():
        row = data["controls"][name]
        require(row["eligible_for_promotion"] is False and row["config_key"] == c.key, name)
        check_stats(row, name)
    keys(data["early"], (*CANDIDATES, "limitation"), "历史前推")
    for name, c in CANDIDATES.items():
        check_candidate(name, c, data[name])
        keys(data["early"][name], map(str, COSTS), "前推费用")
        for row in data["early"][name].values():
            check_stats(row, "前推")
            numbers(row, ("active_days", "march_ret_pct", "march_min_equity_pct",
                          "march_active_days"), "前推")
            if c.factor == "RMC":
                require(row["first_entry_date"] == "2020-03-31" and row["march_active_days"] == 1
                        and row["march_12_active"] is False, "RMC 预热")
    wf = data["walk_forward"]
    keys(wf, (f"{g}_{fee}" for g in GRIDS for fee in (7.5, 15.)), "连续账户")
    for key, table in wf.items():
        grid = GRIDS[key.rsplit("_", 1)[0]]
        keys(table["plan"], (f"{y}-01-01" for y in range(2023, 2027)), "年度计划")
        require(set(table["plan"].values()) <= {c.key for c in grid}, "训练网格")
        keys(table["tests"], ("7.5", "15.0", "TIER_1X"), "测试费用")
        for row in table["tests"].values():
            check_stats(row, "连续账户")
    check_joint(data["joint"])
    gates = {n: evaluate(data, n) for n in CANDIDATES}
    expected = decide(dict(data, gates=gates))
    for key, value in (("gates", gates), ("decision", expected)):
        require(json.dumps(data[key], sort_keys=True) == json.dumps(value, sort_keys=True), key)
    return True


def control_study(m):
    result = controls(m)
    for name in ("CTL_P1C_1D_K4", "CTL_P1C_3D_K3"):
        c = CONTROLS[name]
        v = simulate(m, [c]*len(COSTS), COSTS, trace=True)
        row = result[name]
        row["costs"] = {str(f): v.summary(j) for j, f in enumerate(COSTS)}
        row["attribution"], row["ic"] = attribution(m, c, v)
    return result


def main():
    raw = read_raw()
    market = load_market(raw)
    data = dict(schema_version=SCHEMA, seed=SEED, sampling=SAMPLE, bounds=BOUNDS,
                manifest_stats=manifest_stats(raw), limitation=LIMITATION)
    print("清单", data["manifest_stats"], flush=True)
    with ProcessPoolExecutor(max_workers=8) as workers:
        checks = workers.submit(prefix_checks, raw, market)
        wf = workers.submit(walk_forward, market)
        utc = utc_study(raw, CANDIDATES)
        tasks = {name: workers.submit(research, raw, market, c, utc[name])
                 for name, c in CANDIDATES.items()}
        data.update(alignment=alignment(market), early=early_study(raw),
                    controls=control_study(market), prefix=checks.result(), walk_forward=wf.result())
        print("实时对齐及前缀验证完成", data["prefix"], flush=True)
        data["joint"] = joint_study(market, workers)
        for name, task in tasks.items():
            data[name] = task.result()
            print(name, "随机路径", data[name]["mc"]["runs"], flush=True)
    data["gates"] = {name: evaluate(data, name) for name in CANDIDATES}
    data["decision"] = decide(data)
    validate(data)
    serialized = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    validate(json.loads(serialized))
    OUTPUT.write_text(serialized+"\n", encoding="utf8")
    print("校验通过", SCHEMA, {n: g["count"] for n, g in data["gates"].items()})
    print("决选", data["decision"])


if __name__ == "__main__":
    main()
