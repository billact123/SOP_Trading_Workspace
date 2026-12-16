"""SOP_Crypto_XS_LS 第一期。只读本地行情与洁净室基线，按 UTC 结算。"""
from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

import run_topic1_cross_asset_frontier as frontier

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
AUDIT = DATA / "crypto_v8_audit"
MAIN = "BTC ETH SOL BNB LINK SUI AVAX XRP ADA DOGE".split()
OOS = "BTC ETH BNB XRP ADA LINK LTC ETC TRX XLM".split()
CUTS = ("2022-06-30", "2024-06-30")
PERIODS = (1, 3, 7)
SCENARIOS = ("base", "double", "extreme", "adverse")
FEES = np.array([7.5, 15., 25., 7.5]) / 10000
MISSING = np.array([0., 0., 0., 1.]) / 10000
SEED = 20261213
RUNS = 5000


@dataclass
class Market:
    dates: list[str]
    symbols: list[str]
    eligible: pd.DataFrame
    atrp: pd.DataFrame
    factors: dict[str, pd.DataFrame]
    opens: np.ndarray
    marks: np.ndarray
    payments: np.ndarray
    missing: np.ndarray
    coverage: dict


def read_bars(path, start, stop):
    bars = pd.read_csv(path)
    # 截断发生在任何聚合、估值或特征计算之前，右开区间。
    bars = bars[(bars.open_time >= start) & (bars.close_time < stop)].copy()
    if bars.open_time.duplicated().any() or (bars.open_time % 14_400_000).any():
        raise ValueError(f"柱时间重复或错位 {path}")
    bars.index = pd.to_datetime(bars.open_time, unit="ms")
    return bars.sort_index()


def coin_panel(bars, rates, days):
    """六根足时柱才可形成信号日线。缺柱时仅估值沿用最近价，不回填特征。"""
    hours = pd.date_range(days[0], periods=len(days) * 6, freq="4h")
    b = bars.reindex(hours)
    complete = ((b.close_time - b.open_time == 14_399_999)
                & (b[["open", "high", "low", "close"]] > 0).all(axis=1)
                & (b.volume >= 0)).to_numpy().reshape(-1, 6).all(axis=1)
    daily = b.resample("D").agg({"close": "last", "high": "max", "low": "min"})
    daily["amount"] = (b.volume * b.close).resample("D").sum()
    daily.loc[~complete] = np.nan

    # 费率记录有数毫秒偏移。额外结算也计入，以当时最近可见的 4H 开盘价估算名义。
    times = pd.DatetimeIndex(pd.to_datetime(rates.fundingTime, unit="ms")).floor("h")
    observed = pd.Series(rates.fundingRate.to_numpy(), index=times)
    if observed.index.has_duplicates or not np.isfinite(observed).all():
        raise ValueError("资金费率重复或无效")
    regular = hours[::2]
    known = observed.reindex(regular).notna().to_numpy().reshape(-1, 3)
    day_rate = observed.resample("D").sum().reindex(days).where(known.all(axis=1))
    # 每列对应 00、04、08、12、16、20 点开始的四小时。00 点先结算旧仓。
    ref = b.open.fillna(b.close.ffill().shift()).fillna(0)
    pay = (observed * ref.reindex(times.floor("4h")).to_numpy()).groupby(times.floor("4h")).sum()
    midnight = observed.reindex(days).fillna(0).to_numpy() * ref.iloc[::6].to_numpy()
    payments = pay.reindex(hours, fill_value=0.).to_numpy().reshape(-1, 6).copy()
    payments[:, 0] -= midnight
    payments = np.column_stack((midnight, payments))
    missing = np.zeros_like(payments)
    missing[:, [0, 3, 5]] = (~known) * ref.iloc[::2].to_numpy().reshape(-1, 3)
    valid = known[complete]
    info = dict(full_days=int(complete.sum()), observed=int(valid.sum()), expected=int(valid.size),
                extra=int((~times.isin(regular)).sum()),
                first_complete=str(days[complete][0].date()) if complete.any() else None)
    marks = b.close.ffill().fillna(0).to_numpy().reshape(-1, 6)
    return daily, day_rate, b.open.iloc[::6].to_numpy(), marks, payments, missing, info


def zscore(x):
    return x.sub(x.mean(axis=1), axis=0).div(x.std(axis=1, ddof=0).replace(0, np.nan), axis=0)


def signals(close, high, low, amount, rate):
    """所有返回值均为 t 日开盘前可得。复合因子在同一有效截面上标准化。"""
    prev = close.shift()
    eligible = (prev.rolling(30).count() == 30) & (amount.shift().rolling(14).mean() > 0)
    tr = np.maximum(high - low, np.maximum((high - prev).abs(), (low - prev).abs()))
    atr = tr.shift().rolling(14).mean()
    atrp = atr / prev.where(prev > 0)
    atrp = atrp.where(np.isfinite(atrp) & (atrp > 0))
    mom = {f"MOM_{n}D": prev / prev.shift(n) - 1 for n in (7, 14, 21)}
    m14 = mom["MOM_14D"]
    vol = prev.pct_change(fill_method=None).rolling(14).std()
    mom["MOM_VOLADJ_14D"] = m14 / vol.replace(0, np.nan)
    mom["MOM_SKIP1_14D"] = prev.shift() / prev.shift(13) - 1
    carry = -rate.shift().rolling(7).sum()
    mom["CARRY_7D"] = carry
    er = prev.diff(14).abs() / prev.diff().abs().rolling(14).sum().replace(0, np.nan)
    mom["MOM14_ER14"] = m14 * er
    common = eligible & carry.notna() & m14.notna()
    mom["MOM14_CARRY"] = (zscore(m14.where(common)) + zscore(carry.where(common))) / 2
    return eligible, atrp, {name: x.where(eligible) for name, x in mom.items()}


def load_market(oos=False, cut=None):
    symbols = OOS if oos else MAIN
    start = pd.Timestamp("2018-01-01" if oos else "2021-01-01")
    stop = pd.Timestamp("2021-01-01" if oos else "2027-01-01")
    if cut:
        stop = min(stop, pd.Timestamp(cut) + pd.Timedelta(days=1))
    lo, hi = start.value // 10**6, stop.value // 10**6
    panels = {}
    for sym in symbols:
        path = AUDIT / f"oos18_{sym}USDT_4h.csv" if oos else DATA / "v6_longterm" / f"crypto_{sym}USDT_4h.csv"
        if not oos and not path.exists():
            path = DATA / path.name
        bars = read_bars(path, lo, hi)
        if sym == "BTC":
            end = pd.to_datetime(bars.close_time.max() + 1, unit="ms").floor("D")
            days = pd.date_range(start, end, inclusive="left")
            hi = end.value // 10**6
        file = AUDIT / f"funding_{sym}USDT.csv"
        rates = pd.read_csv(file) if file.exists() else pd.DataFrame(
            {"fundingTime": pd.Series(dtype="int64"), "fundingRate": pd.Series(dtype=float)})
        rates = rates[(rates.fundingTime >= lo) & (rates.fundingTime < hi)]
        panels[sym] = coin_panel(bars, rates, days)
    fields = [pd.DataFrame({s: p[0][key] for s, p in panels.items()})
              for key in ("close", "high", "low", "amount")]
    eligible, atrp, factors = signals(*fields, pd.DataFrame({s: p[1] for s, p in panels.items()}))
    coverage = {s: p[-1] for s, p in panels.items()}
    for s in symbols:
        first = eligible[s].loc[lambda x: x].index
        coverage[s]["first_eligible"] = str(first[0].date()) if len(first) else None
    arrays = [np.stack([p[i] for p in panels.values()], axis=-1) for i in range(2, 6)]
    return Market(days.strftime("%Y-%m-%d").tolist(), symbols, eligible, atrp, factors, *arrays, coverage)


def targets(score, atrp, k, inverse, leverage):
    """同分按输入币序稳定排序。少于 2K 时两侧同时清空。"""
    valid = np.isfinite(score)
    if inverse:
        valid &= np.isfinite(atrp) & (atrp > 0)
    rank = np.argsort(np.argsort(np.where(valid, score, np.inf), axis=1, kind="stable"), axis=1)
    n = valid.sum(axis=1, keepdims=True)
    scale = np.divide(1., atrp, out=np.zeros_like(score), where=valid) if inverse else 1.
    def side(mask):
        raw = (mask & valid & (n >= 2 * k)) * scale
        total = raw.sum(axis=1, keepdims=True)
        return raw / np.where(total > 0, total, 1)
    return (side(rank >= n - k) - side(rank < k)) * (leverage / 2)


@dataclass
class Batch:
    configs: list
    target: np.ndarray
    nav: np.ndarray
    weights: np.ndarray
    turnover: np.ndarray
    paid: np.ndarray
    active: np.ndarray
    missed: np.ndarray


def funding_cost(qty, payment, missing, penalty):
    return (np.einsum("...i,i->...", qty, payment)
            + np.einsum("...i,i->...", abs(qty), missing) * penalty)


def trade(qty, equity, target, price, fees):
    """以调仓前权益定名义，按实际差额成交。盘口缺失时整篮暂缓。"""
    blocked = (((qty != 0) | (target != 0)) & ~np.isfinite(price)).any(axis=-1)
    new = equity[..., None] * target / np.where(np.isfinite(price), price, 1.)
    new = np.where(blocked[..., None], qty, new)
    amount = (abs(new - qty) * np.nan_to_num(price)).sum(axis=-1)
    return new, equity - amount * fees, amount, blocked


def simulate(market, trace=False):
    """并行账户维度为错期批次、结构、费用情景。非调仓日持币数量固定。"""
    configs = list(product(market.factors, (2, 3), (False, True), (1., 1.5)))
    target = np.stack([targets(market.factors[f].to_numpy(), market.atrp.to_numpy(), k, inv, lev)
                       for f, k, inv, lev in configs], axis=1)
    n, count, coins = target.shape
    slots = sum(PERIODS)
    equity = np.ones((slots, count, len(FEES)))
    nav = np.empty((n, *equity.shape))
    qty = np.zeros((*equity.shape, coins))
    weights = np.empty((n, slots, count, coins)) if trace else None
    turnover, paid = np.zeros_like(equity), np.zeros_like(equity)
    active, missed = np.zeros_like(equity, dtype=int), np.zeros_like(equity, dtype=int)
    last = np.zeros(coins)
    starts = np.cumsum((0, *PERIODS[:-1]))
    for t, opening in enumerate(market.opens):
        price = np.where(np.isfinite(opening), opening, last)
        equity += np.einsum("...i,i->...", qty, price - last)
        cash = funding_cost(qty, market.payments[t, 0], market.missing[t, 0], MISSING)
        paid += cash
        equity -= cash
        # 仅在全仓权益耗尽时终止，不假设未知的交易所维持保证金阶梯。
        equity = np.maximum(equity, 0)
        qty[equity == 0] = 0
        idx = starts + t % np.array(PERIODS)
        new, net, amount, blocked = trade(qty[idx], equity[idx], target[t, :, None, :], opening, FEES)
        turnover[idx] += amount / np.where(equity[idx] > 0, equity[idx], 1.)
        missed[idx] += blocked
        # 在写回错期账户前截断，避免高级索引副本残留仓位。
        new[net <= 0] = 0
        qty[idx], equity[idx] = new, np.maximum(net, 0)
        active += (qty != 0).any(axis=-1)
        if trace:
            weights[t] = qty[:, :, 0] * price / np.where(equity[:, :, :1] > 0, equity[:, :, :1], 1.)
        last = price
        for h, mark in enumerate(market.marks[t], start=1):
            cash = funding_cost(qty, market.payments[t, h], market.missing[t, h], MISSING)
            paid += cash
            equity += np.einsum("...i,i->...", qty, mark - last) - cash
            if equity.min() <= 0:
                qty[equity <= 0] = 0
                np.maximum(equity, 0, out=equity)
            last = mark
        nav[t] = equity
    return Batch(configs, target, nav, weights, turnover, paid, active, missed)


def check_truncation(market, batch):
    checks = {}
    for date in CUTS:
        sub = load_market(cut=date)
        reduced = simulate(sub, trace=True)
        n = len(sub.dates)
        assert sub.dates == market.dates[:n] and sub.dates[-1] == date
        errors = {}
        for key in ("nav", "weights", "target"):
            delta = np.max(abs(getattr(batch, key)[:n] - getattr(reduced, key)))
            assert delta == 0., (date, key, delta)
            errors[key] = float(delta)
        checks[date] = dict(days=n, max_abs_error=errors)
    return checks


def metrics(nav):
    """净值从 1 起算，归零后不重启，回撤用正数。"""
    path = np.r_[1., nav]
    rets = np.divide(np.diff(path), path[:-1], out=np.zeros_like(nav), where=path[:-1] > 0)
    sd = rets.std(ddof=1)
    dd = 1. - np.min(path / np.maximum.accumulate(path))
    cagr = nav[-1] ** (365.25 / len(nav)) - 1.
    return dict(ret_pct=(nav[-1] - 1) * 100, cagr_pct=cagr * 100, maxdd_pct=dd * 100,
                calmar=cagr / dd if dd > 0 else 0., sharpe=rets.mean() * np.sqrt(365.25) / sd if sd > 0 else 0.)


def run_matrix(market, batch):
    """只做规格指定的固定交叉对照。独立错期账户等初始本金，期间不互相补仓。"""
    records, curves = {}, {}
    for j, (factor, k, inverse, leverage) in enumerate(batch.configs):
        start = 0
        usable = (batch.target[:, j] != 0).any(axis=1)
        for period in PERIODS:
            slots = slice(start, start + period)
            start += period
            key = f"{factor}_K{k}_{'INV' if inverse else 'EQ'}_{period}D_{leverage:g}x"
            record = dict(factor=factor, k=k, inverse=inverse, leverage=leverage, period=period,
                          sufficient_days=int(usable.sum()), insufficient_days=int((~usable).sum()))
            records[key] = record
            if not usable.any():
                record["status"] = "insufficient"
                continue
            record["status"] = "ok"
            for s, scenario in enumerate(SCENARIOS):
                paths = batch.nav[:, slots, j, s]
                pooled = paths.mean(axis=1)
                offsets = [metrics(path) for path in paths.T]
                avg = {name: np.mean([x[name] for x in offsets]) for name in offsets[0]}
                record[scenario] = dict(
                    **metrics(pooled), offset_mean=avg, offsets=offsets,
                    exhausted=int((paths[-1] == 0).sum()),
                    active_days=batch.active[slots, j, s].tolist(),
                    missed_orders=batch.missed[slots, j, s].tolist(),
                    turnover=float(batch.turnover[slots, j, s].mean()),
                    funding_paid=float(batch.paid[slots, j, s].mean()))
                if s == 0:
                    curves[key] = pooled
    return records, curves


def standalone_pass(record):
    base, stress = record["base"], record["double"]
    return bool(base["cagr_pct"] >= 10 and base["sharpe"] >= 1 and base["maxdd_pct"] <= 25
                and stress["ret_pct"] > 0 and stress["sharpe"] >= .7
                and not base["exhausted"] and not stress["exhausted"])


def baselines():
    """逐项复用课题一的洁净室数据、引擎、股票池与参数，返回有/无 H1 两版。"""
    f = frontier
    us = f.load_all_clean_us_data()
    qqq = us["QQQUSDT"]
    regimes, sh = f.build_clean_us_macro(qqq, us["VIX"], vix_thr=28.)
    spy = f.build_clean_spy_r63(us["SPYUSDT"])
    pools = {
        "Q4": [us[s] for s in f.Q4_NEW34_SYMS],
        "PIT30": [v for s, v in us.items() if s not in ("QQQUSDT", "SPYUSDT", "VIX")
                  and v.cat not in ("macro", "etf_pos", "etf_inv", "gold")],
    }
    bars = {s: f.load_crypto_4h_csv(f.DATA_CRYPTO_4H / f"crypto_{s}_4h.csv") for s in f.CORE6}
    funding = {s: f.load_funding_csv(AUDIT / f"funding_{s}.csv") for s in f.CORE6}
    btc = f.agg_utc_1d(bars["BTCUSDT"])
    coins = {40: {s: f.CleanCoinData(s, b, btc, 40) for s, b in bars.items()}}
    atr = f.build_clean_btc_atrp_map(bars["BTCUSDT"])
    results = {}
    for h1 in (True, False):
        cr_cfg = f.CleanCryptoCfg(code="CR_MAIN", risk_pct=.0143, fee_side=.0005, sl_slip=.002,
                                  dd_throttle=h1, btc_atr_high_thr=.060, btc_vol_risk_mult=.70,
                                  short_risk_mult=.85, dc_be_r=0.)
        cr = f.run_clean_crypto(coins, atr, funding, 1609459200000, 1798761600000, cr_cfg)
        assert cr.get("lookahead_violations", 0) == 0
        for name, pool in pools.items():
            pit = {"pit_mode": "PIT_TOP30_DV_ANNUAL"} if name == "PIT30" else {}
            cfg = f.CleanUsCfg(code=name, risk_pct=.015, fee_side=.0005, dd_throttle=h1,
                               sector_scales=(1., .8, .6), tilt_mode="RS_MILD", **pit)
            stock = f.run_clean_us(pool, qqq, regimes, sh, spy, cfg, "2017-01-01", "2026-12-31")
            assert stock.get("lookahead_violations", 0) == 0
            results[name, h1] = stock, cr
    return results


def combine(assets, weights, end=None):
    legs = [dict(name=name, weight=w, dates=x["_dates"], eq=x["_eq"])
            for name, x, w in zip(("us", "cr", "xs"), assets, weights)]
    return frontier.run_multi_asset_portfolio(legs, "2021-01-01", end_date=end, drift_band=.08)


def correlations(assets, begin, end):
    returns = {name: pd.Series(obj["_eq"], index=obj["_dates"]).pct_change(fill_method=None)
               for name, obj in assets.items()}
    df = pd.DataFrame(returns).sort_index().loc[begin:end]
    return df.corr().to_dict()


def coupled(raw, weights, runs=RUNS):
    names = ["us", "cr", "xs"][:len(weights)]
    paired = [(date, returns[:len(weights)]) for date, returns in raw]
    return frontier.coupled_multi_bootstrap(
        paired, names, weights, drift_band=.08, block_days=30, horizon_days=1825, runs=runs, seed=SEED)


def joint(market, nav, executor):
    bases = baselines()
    master = json.loads((HERE / "results_deployed_a96ebae_master.json").read_text(encoding="utf-8"))
    xs = {"_dates": market.dates, "_eq": nav.tolist()}
    btc = {"_dates": market.dates, "_eq": market.marks[:, -1, 0].tolist()}
    allocations = {"65/35": [.65, .35], "60/30/10": [.6, .3, .1],
                   "55/30/15": [.55, .3, .15], "55/25/20": [.55, .25, .2]}
    out = {}
    for name in ("Q4", "PIT30"):
        us, cr = bases[name, True]
        sync = frontier.strip_priv(combine([us, cr], allocations["65/35"]))
        ref = master["joint_5y"][f"J5_A96_{name}_NOYIELD"]
        for key in ("cagr_pct", "maxdd_pct"):
            assert abs(sync[key] - ref[key]) < .05, (name, key, sync[key], ref[key])
        end = min(x["_dates"][-1] for x in (us, cr, xs))
        corr = correlations(dict(us=us, v7=cr, xs=xs, BTC=btc), sync["start_date"], end)
        cases = {}
        # 同一批 30 日块同时抽取三腿。按路径重新计算 H1，不重复使用历史减速。
        raw = combine([*bases[name, False], xs], allocations["60/30/10"], end)["_paired"]
        for label, weights in allocations.items():
            hist = combine([us, cr, xs], weights, end)
            boot = executor.submit(coupled, raw, weights)
            cases[label] = dict(history=frontier.strip_priv(hist), bootstrap=boot)
        out[name] = dict(sync=sync, corr=corr, cases=cases)
    for group in out.values():
        for case in group["cases"].values():
            case["bootstrap"] = case["bootstrap"].result()
    return out


def decide(main, oos, groups):
    improving = {}
    for name, group in groups.items():
        baseline = group["cases"]["65/35"]
        improving[name] = [
            label for label in ("60/30/10", "55/30/15")
            if group["cases"][label]["history"]["calmar"] > baseline["history"]["calmar"]
            and group["cases"][label]["bootstrap"]["p95_dd_pct"] < baseline["bootstrap"]["p95_dd_pct"]
        ]
    corr = groups["Q4"]["corr"]["xs"]
    gates = dict(standalone=standalone_pass(main),
                 oos=oos["status"] == "ok" and oos["base"]["ret_pct"] > 0 and not oos["base"]["exhausted"],
                 correlation=corr["v7"] < .30 and abs(corr["BTC"]) < .25,
                 joint=bool(set(improving["Q4"]) & set(improving["PIT30"])))
    return dict(gates={k: bool(v) for k, v in gates.items()}, improving=improving,
                verdict="Go" if all(gates.values()) else "No-Go")


def segment(market, batch):
    records, curves = run_matrix(market, batch)
    return dict(start=market.dates[0], end=market.dates[-1], days=len(market.dates),
                coverage=market.coverage, matrix=records), curves


def main():
    market = load_market()
    batch = simulate(market, trace=True)
    checks = check_truncation(market, batch)
    primary, curves = segment(market, batch)
    del batch
    rows = primary["matrix"]
    passed = [key for key in curves if standalone_pass(rows[key])]
    # 只按主段选一条曲线做增量诊断，未过线时不给诊断结果放行权。
    key = max(passed or curves.keys(), key=lambda k: rows[k]["base"]["sharpe"])
    print(f"main={len(rows)} standalone_pass={len(passed)} diagnostic={key}", flush=True)
    old = load_market(oos=True)
    oos, old_curves = segment(old, simulate(old))
    for data, paths in ((primary, curves), (oos, old_curves)):
        data["diagnostic_nav"] = paths[key].tolist() if key in paths else None
    try:
        executor = ProcessPoolExecutor(max_workers=8)
    except PermissionError:
        # 受限 Windows 环境可能不允许创建进程间管道，仍用同一抽样器顺序计算。
        executor = ThreadPoolExecutor(max_workers=1)
    with executor:
        groups = joint(market, curves[key], executor)
    decision = decide(rows[key], oos["matrix"][key], groups)
    result = dict(
        diagnostic=key, standalone_pass=passed, truncation=checks, main=primary, oos=oos,
        parameters=dict(fee_bps=dict(zip(SCENARIOS, FEES * 10000)), missing_bps=dict(zip(SCENARIOS, MISSING * 10000)),
                        runs=RUNS, seed=SEED, block_days=30, horizon_days=1825, drift_band=.08),
        joint=groups, decision=decision)
    path = HERE / "results_crypto_xs_ls_phase1.json"
    path.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(dict(truncation=checks, runs=RUNS, decision=decision)))


if __name__ == "__main__":
    main()
