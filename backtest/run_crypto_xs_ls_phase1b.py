"""一期 B，离线时点选池、独立错期账户与双股票池联合压力测试。"""
from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass
from itertools import product
from pathlib import Path
from tempfile import TemporaryFile

import numpy as np
import pandas as pd

import run_crypto_xs_ls_research as prior

HERE = Path(__file__).resolve().parent
DATA = HERE / "data/crypto_xs_25_pit"
START, END = "2021-01-01", "2026-12-07"
CUTS = ("2022-06-30", "2024-06-30")
POOLS = {"PIT_TOP15": 15, "PIT_TOP20": 20, "ALL_DYNAMIC": None}
MAIN = "MOM_VOLADJ_14D"
FEES = {"base": 7.5, "double": 15., "extreme": 25.}
ALLOC = {"65/35": [.65, .35], "60/30/10": [.6, .3, .1],
         "55/30/15": [.55, .30, .15], "55/25/20": [.55, .25, .20]}
RUNS, SEED, BLOCK, HORIZON = 5000, 20261213, 30, 1825
DAY_MS = 86_400_000


@dataclass(frozen=True)
class Config:
    pool: str = "PIT_TOP20"
    k: int = 3
    period: int = 1
    buffer: int = 0
    leverage: float = 1.
    guard: str = "NO_GUARD"
    factor: str = MAIN
    inverse: bool = True

    @property
    def key(self):
        return (f"{self.pool}_{self.factor}_K{self.k}_{'INV' if self.inverse else 'EQ'}"
                f"_{self.period}D_B{self.buffer}_{self.leverage:g}x_{self.guard}")


def matrix():
    # 主结构全覆盖。其余只在固定锚点做单项消融，避免按结果二次扩参。
    periods = (1, 3, 5)
    rows = [Config(*args, leverage=lev) for args in product(POOLS, (3, 4, 5), periods, (0, 2))
            for lev in (1., .75)]
    for p, b in product(periods, (0, 2)):
        for guard in ("XS_H1", "VOL_TARGET_15", "VOL_TARGET_20"):
            rows.append(Config(period=p, buffer=b, guard=guard))
    for pool in POOLS:
        rows.append(Config(pool, inverse=False))
        rows.extend(Config(pool, factor=f) for f in ("MOM14_ER14", "MOM14_CARRY"))
    return rows


def stop_ms(date):
    return pd.Timestamp(date).value // 1_000_000 + DAY_MS


def truncate_csv(src, dest, stop):
    """逐行复制原始字节，价格按收盘时刻、费率按结算时刻物理切盘。"""
    with src.open("rb") as inp:
        header = next(inp)
        dest.write(header)
        column = -1 if header.startswith(b"open_time,") else 0
        for line in inp:
            if int(line.split(b",")[column]) < stop:
                dest.write(line)
    dest.seek(0)


def funding_panel(rates, hours, opens):
    """每币每单位持仓现金流。零点归旧仓，柱内结算只用该柱已知开盘价。"""
    t = rates.fundingTime.to_numpy(dtype=np.int64)
    r = rates.fundingRate.to_numpy(dtype=float)
    if not np.isfinite(r).all() or (np.diff(t) <= 0).any():
        raise ValueError("资金费率无效、重复或未按时序排列")
    elapsed = t - hours[0].value // 1_000_000
    bar = elapsed // 14_400_000
    day = bar // 6
    # 数据源整点有毫秒抖动（本批最多 47 毫秒），只在首秒判作零点结算。
    slot = np.where(elapsed % DAY_MS < 1000, 0, bar % 6 + 1)
    n = len(hours) // 6
    payments = np.zeros((n, 7))
    np.add.at(payments, (day, slot), r * opens[bar])
    sums = np.bincount(day, weights=r, minlength=n).astype(float)
    counts = np.bincount(day, minlength=n)
    sums[counts == 0] = np.nan
    delta, freq = np.unique(np.rint(np.diff(t) / 3_600_000).astype(int), return_counts=True)
    return sums, payments, counts, dict(zip(map(str, delta), freq.tolist()))


def panel(bars, rates, days):
    hours = pd.date_range(days[0], periods=len(days) * 6, freq="4h")
    b = bars.reindex(hours).astype(float)
    quotes = b[["open", "high", "low", "close", "volume"]]
    valid = ((b.close_time - b.open_time == 14_399_999) & np.isfinite(quotes).all(axis=1)
             & (b.volume > 0) & (b.low > 0) & (b.low <= b.open) & (b.low <= b.close)
             & (b.high >= b.open) & (b.high >= b.close))
    full = valid.to_numpy().reshape(-1, 6).all(axis=1)
    daily = b.resample("D").agg({"close": "last", "high": "max", "low": "min"})
    daily["amount"] = (b.volume * b.close).resample("D").sum()
    daily.loc[~full] = np.nan
    prices = b[["open", "high", "low", "close", "volume"]].fillna(0.).to_numpy()
    sums, cash, counts, intervals = funding_panel(rates, hours, prices[:, 0])
    daily["rate"] = sums
    if (counts[full] == 0).any():
        raise ValueError("完整行情日缺资金费率")
    info = dict(full_days=int(full.sum()), funding_events=len(rates), intervals_hours=intervals,
                first_complete=str(days[full][0].date()) if full.any() else None)
    info["zero_volume_bars"] = int((b.volume == 0).sum())
    return daily, prices.reshape(-1, 6, 5), cash, info


def pool_masks(close, amount, atrp):
    adv = amount.shift().rolling(30).mean()
    ok = ((close.shift().rolling(30).count() == 30) & (close.shift() > 0)
          & (atrp > 0) & np.isfinite(atrp) & (adv > 0) & np.isfinite(adv))
    ranks = adv.where(ok).rank(axis=1, ascending=False, method="first")
    return {key: ok if limit is None else ranks <= limit for key, limit in POOLS.items()}


@dataclass
class Market:
    dates: list[str]
    symbols: list[str]
    masks: dict
    scores: dict
    atrp: np.ndarray
    prices: np.ndarray
    payments: np.ndarray
    coverage: dict


def read_csv_pair(symbol, lo, hi, physical_cut):
    bar_file = DATA / f"fapi_{symbol}_4h.csv"
    rate_file = DATA / f"funding_{symbol}.csv"
    if physical_cut:
        with TemporaryFile(dir=HERE) as bars, TemporaryFile(dir=HERE) as rates:
            truncate_csv(bar_file, bars, hi)
            truncate_csv(rate_file, rates, hi)
            return prior.read_bars(bars, lo, hi), pd.read_csv(rates)
    return prior.read_bars(bar_file, lo, hi), pd.read_csv(rate_file)


def load_market(end=END, physical_cut=False):
    manifest = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["symbols"]) == manifest["succeeded_count"] == 34
    days = pd.date_range("2020-01-01", end)
    lo, hi = days[0].value // 1_000_000, stop_ms(end)
    panels = {}
    for symbol, meta in manifest["symbols"].items():
        bars, rates = read_csv_pair(symbol, lo, hi, physical_cut)
        rates = rates[(rates.fundingTime >= lo) & (rates.fundingTime < hi)]
        panels[meta["coin"]] = panel(bars, rates, days)
    close, high, low, amount, rate = [
        pd.DataFrame({s: v[0][field] for s, v in panels.items()})
        for field in ("close", "high", "low", "amount", "rate")]
    prev = close.shift()
    tr = np.maximum(high - low, np.maximum((high - prev).abs(), (low - prev).abs()))
    atrp = tr.shift().rolling(14).mean() / prev
    masks = pool_masks(close, amount, atrp)
    mom = prev / prev.shift(14) - 1
    vol = prev.pct_change(fill_method=None).rolling(14).std()
    er = prev.diff(14).abs() / prev.diff().abs().rolling(14).sum().replace(0, np.nan)
    carry = -rate.shift().rolling(7).sum()
    scores = {}
    for pool, mask in masks.items():
        common = mask & carry.notna() & mom.notna()
        combo = (prior.zscore(mom.where(common)) + prior.zscore(carry.where(common))) / 2
        for name, factor in ((MAIN, mom / vol.replace(0, np.nan)),
                             ("MOM14_ER14", mom * er), ("MOM14_CARRY", combo)):
            scores[pool, name] = factor.where(mask).loc[START:].to_numpy()
    coverage = {}
    for sym, values in panels.items():
        active = masks["ALL_DYNAMIC"][sym].loc[START:]
        first = active[active].index
        coverage[sym] = dict(**values[-1], first_eligible=str(first[0].date()) if len(first) else None,
                             pool_days={p: int(m[sym].loc[START:].sum()) for p, m in masks.items()})
    begin = days.get_loc(START)
    arrays = [np.stack([v[i][begin:] for v in panels.values()], axis=-1) for i in (1, 2)]
    return Market(days[begin:].strftime("%Y-%m-%d").tolist(), list(panels),
                  {p: x.loc[START:].to_numpy() for p, x in masks.items()}, scores,
                  atrp.loc[START:].to_numpy(), *arrays, coverage)


def targets(score, atrp, previous, k, buffer, inverse):
    """数组按结构×币排列。按原排名选保留者，空缺再由最佳候选补齐。"""
    valid = np.isfinite(score) & np.isfinite(atrp) & (atrp > 0)
    n = valid.sum(axis=1, keepdims=True)
    rank = np.argsort(np.argsort(np.where(valid, -score, np.inf), kind="stable"), kind="stable")
    inv = np.divide(1., atrp, out=np.zeros_like(score), where=valid & inverse)

    def side(order, held):
        keep = valid & held & (order < k + buffer) & (order < n - k)
        priority = np.where(valid, order - keep * score.shape[1], np.inf)
        chosen = np.argsort(np.argsort(priority, kind="stable"), kind="stable") < k
        raw = np.where(valid & chosen & (n >= 2 * k), np.where(inverse, inv, 1.), 0.)
        total = raw.sum(axis=1, keepdims=True)
        return raw / np.where(total > 0, total, 1.)

    return (side(rank, previous > 0) - side(n - 1 - rank, previous < 0)) * .5


def guard_scale(h1, target_vol, nav, peak, history):
    """输入仅含截至昨日的合并净值及日收益，各费用情景独立反馈。"""
    scale = np.where(h1 & (nav <= .82 * peak), .35, np.where(h1 & (nav <= .88 * peak), .65, 1.))
    if len(history) >= 20:
        vol = history[-20:].std(axis=0, ddof=1) * np.sqrt(365.25)
        scale = np.where(vol > target_vol, target_vol / np.maximum(vol, 1e-15), scale)
    return scale


def extreme_pnl(qty, reference, low, high):
    return (np.einsum("...i,i->...", np.maximum(qty, 0), low - reference)
            + np.einsum("...i,i->...", np.minimum(qty, 0), high - reference))


@dataclass
class Batch:
    configs: list
    nav: np.ndarray
    weights: np.ndarray | None
    target: np.ndarray | None
    turnover: np.ndarray
    paid: np.ndarray
    intraday: np.ndarray
    bar_loss: np.ndarray
    offset_min: np.ndarray
    insufficient: np.ndarray
    reduced: np.ndarray


def simulate(market, configs=None, trace=False):
    """每个周期有等初始本金的独立账户，只有轮到的账户调仓。池不足时全部平仓。"""
    configs = configs or matrix()
    n, count, coins = len(market.dates), len(configs), len(market.symbols)
    periods = np.array([c.period for c in configs])
    starts = np.cumsum(periods) - periods
    owner = np.repeat(np.arange(count), periods)
    fees = np.array(list(FEES.values())) / 10000
    k, buffer, inverse, leverage = [np.array([getattr(c, name) for c in configs])[:, None]
                                    for name in ("k", "buffer", "inverse", "leverage")]
    h1 = np.array([c.guard == "XS_H1" for c in configs])[:, None]
    target_vol = np.array([{"VOL_TARGET_15": .15, "VOL_TARGET_20": .20}.get(c.guard, np.inf)
                           for c in configs])[:, None]
    score_keys = list(market.scores)
    lookup = [score_keys.index((c.pool, c.factor)) for c in configs]
    equity = np.ones((len(owner), len(fees)))
    qty = np.zeros((*equity.shape, coins))
    nav = np.empty((n, *equity.shape))
    weights = np.empty((n, *qty.shape)) if trace else None
    target = np.empty((n, count, len(fees), coins)) if trace else None
    turnover, paid = np.zeros_like(equity), np.zeros_like(equity)
    offset_min = np.ones_like(equity)
    previous = np.ones((count, len(fees)))
    peak = previous.copy()
    returns = np.empty((n, *previous.shape))
    intraday = np.empty((n, 6, *previous.shape))
    bar_loss = np.empty_like(intraday)
    insufficient = np.zeros(count, dtype=int)
    reduced = np.zeros_like(previous, dtype=int)
    last = np.zeros(coins)

    def pool(values):
        return np.add.reduceat(values, starts, axis=0) / periods[:, None]

    for t in range(n):
        old = equity.copy()
        opening = market.prices[t, 0, 0]
        scale = guard_scale(h1, target_vol, previous, peak, returns[:t])
        reduced += scale < 1
        due = starts + t % periods
        scores = np.stack([market.scores[key][t] for key in score_keys])[lookup]
        # 各档费用只影响仓位大小。若某档耗尽，仍按存活账户的方向判断缓冲带。
        held = qty[due].sum(axis=1)
        raw = targets(scores, market.atrp[t], held, k, buffer, inverse)
        empty = ~(raw != 0).any(axis=1)
        insufficient += empty
        desired = raw[:, None, :] * (scale * leverage)[..., None]
        if trace:
            target[t] = desired
        if (opening <= 0).any() and ((qty[..., opening <= 0] != 0).any()
                                     or (desired[..., opening <= 0] != 0).any()):
            raise ValueError(f"{market.dates[t]} 持仓或目标缺开盘价")
        midnight = np.einsum("...i,i->...", qty, market.payments[t, 0])
        paid += midnight
        equity += np.einsum("...i,i->...", qty, opening - last) - midnight
        equity = np.maximum(equity, 0)
        qty[equity == 0] = 0
        new = equity[due, :, None] * desired / np.where(opening > 0, opening, 1.)
        # 全部错期账户同时退出不足池，无须等到下一次计划调仓。
        trade = due
        if empty.any():
            extra = np.flatnonzero(empty[owner] & ~np.isin(np.arange(len(owner)), due))
            trade = np.r_[due, extra]
            new = np.concatenate((new, np.zeros_like(qty[extra])))
        amount = np.einsum("...i,i->...", abs(new - qty[trade]), opening)
        turnover[trade] += amount / np.where(equity[trade] > 0, equity[trade], 1.)
        equity[trade] -= amount * fees
        qty[trade] = new
        equity = np.maximum(equity, 0)
        qty[equity == 0] = 0
        if trace:
            weights[t] = qty * opening / np.where(equity > 0, equity, 1.)[..., None]
        last = opening
        before = previous
        for h, (_, high, low, close, volume) in enumerate(market.prices[t]):
            if (low <= 0).any() and (qty[..., low <= 0] != 0).any():
                raise ValueError("持仓缺四小时行情")
            cash = np.einsum("...i,i->...", qty, market.payments[t, h + 1])
            paid += cash
            # 各批独立，不将不同账户的反向持仓轧差。压力估值不改写收盘路径。
            worst = equity + extreme_pnl(qty, last, low, high) - cash
            pooled = pool(worst)
            intraday[t, h] = pooled / np.where(previous > 0, previous, 1.)
            bar_loss[t, h] = 1 - pooled / np.where(before > 0, before, 1.)
            np.minimum(offset_min, worst / np.where(old > 0, old, 1.), out=offset_min)
            equity += np.einsum("...i,i->...", qty, close - last) - cash
            # 首次观察到已收盘零量占位柱才结清该腿，按末价计费，禁止提前退出。
            halted = (volume == 0) & (close > 0)
            if halted.any():
                settled = np.einsum("...i,i->...", abs(qty[..., halted]), close[halted])
                turnover += settled / np.where(equity > 0, equity, 1.)
                equity -= settled * fees
                qty[..., halted] = 0
            if equity.min() <= 0:
                qty[equity <= 0] = 0
                equity = np.maximum(equity, 0)
            last, before = close, pool(equity)
        nav[t] = equity
        returns[t] = (before - previous) / np.where(previous > 0, previous, 1.)
        peak = np.maximum(peak, before)
        previous = before
    return Batch(configs, nav, weights, target, turnover, paid, intraday, bar_loss,
                 offset_min, insufficient, reduced)


def check_truncation(market, full):
    checks = {}
    for cut in CUTS:
        sub = load_market(cut, physical_cut=True)
        n = len(sub.dates)
        assert sub.dates == market.dates[:n] and sub.dates[-1] == cut
        reduced = simulate(sub, full.configs, trace=True)
        errors = {}
        for key in ("nav", "weights", "target"):
            a, b = getattr(full, key), getattr(reduced, key)
            a = a[:n]
            delta = max(float(np.abs(a[i:i+32] - b[i:i+32]).max()) for i in range(0, n, 32))
            assert delta == 0., (cut, key, delta)
            errors[key] = delta
        checks[cut] = dict(days=n, csv_files=2 * len(sub.symbols), max_abs_error=errors)
        del reduced, a, b
    return checks


def yearly(dates, nav):
    out = {}
    for year in sorted({d[:4] for d in dates}):
        idx = [i for i, d in enumerate(dates) if d.startswith(year)]
        start = nav[idx[0]-1] if idx[0] else 1.
        out[year] = prior.metrics(nav[idx] / start) if start > 0 else None
    return out


def standalone(row):
    base, double = row["base"], row["double"]
    return dict(base=bool(base["cagr_pct"] >= 12 and base["sharpe"] >= 1.1 and base["maxdd_pct"] <= 22),
                double=bool(double["sharpe"] >= .8 and double["maxdd_pct"] <= 25),
                intraday=all(not r["breached_20"] and not r["exhausted"] for r in (base, double)))


def summarize(market, batch):
    def stamp(idx):
        return f"{market.dates[idx // 6]} {idx % 6 * 4:02d}:00"

    records, curves = {}, {}
    start = 0
    for j, config in enumerate(batch.configs):
        sl = slice(start, start + config.period)
        start += config.period
        row = dict(**asdict(config), insufficient_days=int(batch.insufficient[j]))
        for s, name in enumerate(FEES):
            paths = batch.nav[:, sl, s]
            nav = paths.mean(axis=1)
            ratios = batch.intraday[:, :, j, s]
            losses = batch.bar_loss[:, :, j, s]
            offset = batch.offset_min[sl, s]
            row[name] = dict(
                **prior.metrics(nav), yearly=yearly(market.dates, nav),
                turnover=batch.turnover[sl, s].mean(), funding_paid=batch.paid[sl, s].mean(),
                reduced_days=int(batch.reduced[j, s]), offsets=[prior.metrics(path) for path in paths.T],
                exhausted=int((paths[-1] <= 0).sum()), min_intraday_equity_pct=100 * ratios.min(),
                min_intraday_utc=stamp(ratios.argmin()), max_4h_loss_pct=100 * losses.max(),
                max_4h_loss_utc=stamp(losses.argmax()), offset_min_pct=(100 * offset).tolist(),
                breached_20=bool(min(offset.min(), ratios.min()) <= .2),
                pooled_breach_bars=int((ratios <= .2).sum()))
            if name == "base":
                curves[config.key] = nav
        row["gates"] = standalone(row)
        records[config.key] = row
    return records, curves


def select(records):
    """日频按基准夏普，低频按双倍夏普，平手取换手低者。无合格组只作诊断。"""
    selected = {}
    for label, scenario in (("daily", "base"), ("slow", "double")):
        candidates = [k for k, r in records.items() if r["factor"] == MAIN and r["inverse"]
                      and (r["period"] == 1) == (label == "daily")]
        passed = [k for k in candidates if all(records[k]["gates"].values())]
        key = max(passed or candidates, key=lambda k: (records[k][scenario]["sharpe"],
                                                       -records[k]["base"]["turnover"]))
        selected[label] = dict(key=key, passed=passed, diagnostic_only=not passed)
    return selected


def block_starts(n, runs):
    # 沿用原抽样器的右开上界与随机数顺序，所有配置共用同一批同步收益块。
    rng = random.Random(SEED)
    blocks = (HORIZON + BLOCK - 1) // BLOCK
    return np.array([[rng.randrange(0, n - BLOCK) for _ in range(blocks)] for _ in range(runs)]).T


def coupled(raw, weights, starts):
    """按路径向量化复现课题一耦合抽样器，避免受限终端的多进程管道依赖。"""
    runs = starts.shape[1]
    w = np.array(weights)[:, None]
    values = np.tile(w, (1, runs))
    nav = np.ones((2, runs))
    peak = nav.copy()
    joint_peak = np.ones(runs)
    worst = np.zeros(runs)
    low = np.array([.15, .18])[:, None]
    high = np.array([.22, .28])[:, None]
    for t in range(HORIZON):
        ret = raw[starts[t // BLOCK] + t % BLOCK, :len(weights)].T
        dd = (peak - nav) / peak
        ret[:2] *= np.where(dd >= high, .35, np.where(dd >= low, .65, 1.))
        growth = np.maximum(1. + ret, .01)
        nav *= growth[:2]
        np.maximum(peak, nav, out=peak)
        values *= growth
        total = values.sum(axis=0)
        if len(weights) == 2:
            reb = (abs(values[1] / total - w[1]) >= .08) & (total > 1e-9)
            delta = values[1, reb] - total[reb] * w[1]
            move = np.minimum(abs(delta), total[reb] * .15)
            net = move - move * .0005
            values[0, reb] += np.where(delta > 0, net, -move)
            values[1, reb] += np.where(delta > 0, -move, net)
        else:
            reb = (abs(values / total - w) >= .08).any(axis=0) & (total > 1e-9)
            delta = values[:, reb] - w * total[reb]
            pos = np.maximum(delta, 0.)
            neg = np.maximum(-delta, 0.)
            surplus, deficit = pos.sum(axis=0), neg.sum(axis=0)
            move = np.minimum(np.minimum(surplus, deficit), total[reb] * .15)
            values[:, reb] += move * (neg / deficit) * .9995 - move * (pos / surplus)
        total = values.sum(axis=0)
        np.maximum(joint_peak, total, out=joint_peak)
        np.maximum(worst, (joint_peak - total) / joint_peak, out=worst)
    dds = np.sort(worst * 100)
    cagrs = np.sort((total ** (365.25 / HORIZON) - 1.) * 100)
    return dict(runs=runs, p95_dd_pct=float(dds[int(.95 * runs)]), p99_dd_pct=float(dds[int(.99 * runs)]),
                p50_dd_pct=float(dds[runs // 2]), med_cagr_pct=float(cagrs[runs // 2]))


def joint(market, selected, curves):
    master = json.loads((HERE / "results_deployed_a96ebae_master.json").read_text(encoding="utf-8"))
    bases = prior.baselines()
    btc = dict(_dates=market.dates, _eq=market.prices[:, -1, 3, market.symbols.index("BTC")].tolist())
    out = {label: {} for label in selected}
    for pool in ("Q4", "PIT30"):
        us, cr = bases[pool, True]
        end = min(us["_dates"][-1], cr["_dates"][-1], market.dates[-1])
        ref = master["joint_5y"][f"J5_A96_{pool}_NOYIELD"]
        sync = prior.frontier.strip_priv(prior.combine([us, cr], ALLOC["65/35"]))
        for key in ("cagr_pct", "maxdd_pct", "sharpe", "calmar"):
            assert abs(sync[key] - ref[key]) < .05, (pool, key, sync[key], ref[key])
        baseline = None
        for label, choice in selected.items():
            xs = dict(_dates=market.dates, _eq=curves[choice["key"]].tolist())
            corr = prior.correlations(dict(us=us, v7=cr, xs=xs, BTC=btc), sync["start_date"], end)
            paired = prior.combine([*bases[pool, False], xs], ALLOC["60/30/10"], end)["_paired"]
            raw = np.array([r for _, r in paired])
            starts = block_starts(len(raw), RUNS)
            cases = {}
            for name, weights in ALLOC.items():
                if name == "65/35" and baseline is not None:
                    cases[name] = baseline
                    continue
                hist = prior.combine([us, cr, xs], weights, end)
                assert [d for d, _ in hist["_paired"]] == [d for d, _ in paired]
                history = prior.frontier.strip_priv(hist)
                # 原引擎显示两位小数，门禁比较保留未舍入的卡尔玛。
                eq = np.array(hist["_eq"])
                years = len(eq) / 365.25
                cagr = (eq[-1] / eq[0]) ** (1 / years) - 1
                history["calmar_raw"] = cagr / (1 - (eq / np.maximum.accumulate(eq)).min())
                assert round(history["calmar_raw"], 2) == history["calmar"]
                cases[name] = dict(history=history, bootstrap=coupled(raw, weights, starts))
                if name == "65/35":
                    baseline = cases[name]
            out[label][pool] = dict(sync=sync, corr=corr, cases=cases)
            print(f"{pool} {label} runs={RUNS} end={end}", flush=True)
    return out


def decide(row, groups):
    improving = {}
    for pool, group in groups.items():
        cases = group["cases"]
        base = cases["65/35"]
        improving[pool] = [name for name in ("60/30/10", "55/30/15")
                           if cases[name]["history"]["calmar_raw"] > base["history"]["calmar_raw"]
                           and cases[name]["bootstrap"]["p95_dd_pct"] < base["bootstrap"]["p95_dd_pct"]]
    common = sorted(set(improving["Q4"]) & set(improving["PIT30"]))
    corrs = [g["corr"]["xs"] for g in groups.values()]
    gates = dict(**standalone(row), correlation=all(c["v7"] < .30 and abs(c["BTC"]) < .25 for c in corrs),
                 joint=bool(common))
    return dict(gates=gates, improving=improving, common=common,
                verdict="Go" if all(gates.values()) else "No-Go")


def main():
    market = load_market()
    batch = simulate(market, trace=True)
    checks = check_truncation(market, batch)
    print(json.dumps(checks), flush=True)
    records, curves = summarize(market, batch)
    del batch
    selected = select(records)
    print(f"matrix={len(records)} selected={json.dumps(selected)}", flush=True)
    groups = joint(market, selected, curves)
    old = json.loads((HERE / "results_crypto_xs_ls_phase1.json").read_text(encoding="utf-8"))
    old_end = old["main"]["end"]
    overlap = market.dates[:market.dates.index(old_end)+1]
    old_nav = np.asarray(old["main"]["diagnostic_nav"])
    assert old["main"]["start"] == START and len(old_nav) == len(overlap)
    decisions = {}
    for label, choice in selected.items():
        key = choice["key"]
        choice["nav"] = curves[key].tolist()
        choice["overlap_yearly"] = yearly(overlap, curves[key][:len(overlap)])
        decisions[label] = decide(records[key], groups[label])
    passed = [k for k, v in decisions.items() if v["verdict"] == "Go"]
    verdict = "Go" if len(passed) == 2 else "Conditional-Go" if passed else "No-Go"
    result = dict(start=START, end=END, days=len(market.dates), coverage=market.coverage,
                  pool_sizes={p: m.sum(axis=1).tolist() for p, m in market.masks.items()},
                  parameters=dict(fees_bps=FEES, block_days=BLOCK, horizon_days=HORIZON,
                                  runs=RUNS, seed=SEED, drift_band=.08),
                  truncation=checks, matrix=records, selected=selected,
                  phase1a=dict(key=old["diagnostic"], end=old_end, yearly=yearly(overlap, old_nav)),
                  joint=groups, decision=decisions, verdict=verdict)
    (HERE / "results_crypto_xs_ls_phase1b.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(dict(decision=decisions, verdict=verdict)))


if __name__ == "__main__":
    main()
