"""P1 离线回归。全部测试从原始清单或手算面板起跑，不依赖第二阶段 JSON。"""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

import run_crypto_xs_ls_v2 as x


@pytest.fixture(scope="module")
def raw():
    return x.read_raw()


@pytest.fixture(scope="module")
def market(raw):
    return x.load_market(raw)


ONE = x.Config(x.LEGACY, k=1, pool=4, period=1, buffer_ext=0, leverage=1.)


def toy(n=6):
    dates = pd.date_range("2023-01-01", periods=n).strftime("%Y-%m-%d").tolist()
    px = np.full((n, 6, 5, 4), 100.)
    series = np.ones((n, 4))
    blank = pd.DataFrame(series*100, columns=list("ABCD"))
    scores = np.tile([3., 2., 1., 0.], (n, 1))
    return x.Market(dates, list("ABCD"), px, np.zeros((n, 7, 4)), series*0, series,
                    np.tile([1., 2., 3., 4.], (n, 1)), blank, blank, blank, blank, blank,
                    0, {("mom", 14): scores})


def test_manifest(raw):
    stats = x.manifest_stats(raw)
    assert stats["symbols"] == 34 and stats["files"] == 68 and "TRX" not in raw
    assert stats["intervals_hours"] == {"1": 208, "2": 98, "4": 13854, "8": 209522}


def test_parameters():
    assert x.MC.key == "PIT15_MC_M7-14-28_C7_K4_B6_EQ_3D_0.75x"
    assert len(x.CONTROLS) == 7
    assert [len(g) for g in x.GRIDS.values()] == [8, 4, 4]
    for c, n in zip(x.CANDIDATES.values(), [14, 13, 14], strict=True):
        neighbors = list(x.neighbors(c))
        assert len({p.key for p in neighbors} | {c.key}) == n+1
        assert all(sum(a != b for a, b in zip(vars(c).values(), vars(p).values())) == 1
                   for p in neighbors)
        assert all(p.buffer_ext == 2 for p in neighbors if p.k != 4)


def test_beta_and_windows(market):
    m = market
    i = m.offset+800
    r = m.ret.iloc[i-30:i]
    beta = np.cov(r.ETH, r.BTC, ddof=1)[0, 1]/r.BTC.var(ddof=1)
    assert m.beta.ETH.iloc[i] == pytest.approx(beta)
    assert m.resid.ETH.iloc[i] == pytest.approx(m.ret.ETH.iloc[i]-beta*m.ret.BTC.iloc[i])
    assert m.resid.BTC.isna().all()
    j = m.symbols.index("ETH")
    for w in (5, 7, 10, 14, 20, 21, 28, 42):
        e = m.resid.ETH.iloc[i-w:i]
        ret = m.ret.ETH.iloc[i-w:i]
        mom = m.close.ETH.iloc[i-1]/m.close.ETH.iloc[i-w-1]-1
        assert m.raw("mom", w)[800, j] == pytest.approx(mom/ret.std(ddof=1))
        assert m.raw("resid", w)[800, j] == pytest.approx(e.sum()/e.std(ddof=1))
    for w in (3, 7, 14):
        assert m.raw("carry", w)[800, j] == pytest.approx(-m.rate.ETH.iloc[i-w:i].sum())
    for w in ((5, 10, 20), (7, 14, 28), (10, 21, 42)):
        score = m.score(x.Config("RMC", w_mom=w))
        assert np.isnan(score[:, m.symbols.index("BTC")]).all()
        assert np.isfinite(score).sum(axis=1).max() == 14


def test_incomplete_windows():
    a = pd.DataFrame({"BTC": np.arange(40.), "A": np.arange(40.)*2})
    a.loc[4, "A"] = np.nan
    beta, _ = x.residuals(a)
    assert np.isnan(beta.A.iloc[34]) and beta.A.iloc[35] == pytest.approx(2.)
    a["BTC"] = 1.
    assert x.residuals(a)[0].isna().all().all()
    scores = x.zmean(np.array([[True]*4]), [np.array([[1., 2., 10., 20.]]),
                                             np.array([[1., 4., np.nan, np.inf]])])
    x.exact(scores, [[-1., 1., np.nan, np.nan]])
    assert np.isnan(x.zmean(np.ones((1, 3), bool), [np.ones((1, 3))])).all()


def test_perturb_today(raw):
    date = "2021-02-10"
    altered = raw.copy()
    for coin in ("ETH", "BTC"):
        bars, events = (df.copy() for df in raw[coin])
        time = pd.Timestamp(date+" 20:00")
        bars.loc[time, "close"] *= 1.5
        bars.loc[time, "high"] = bars.loc[time, "close"]*1.1
        mask = pd.to_datetime(events.fundingTime, unit="ms").dt.normalize() == pd.Timestamp(date)
        events.loc[mask, "fundingRate"] += .3
        altered[coin] = bars, events
    m, other = (x.load_market(r, "2021-02-15") for r in (raw, altered))
    n = m.dates.index(date)+1
    assert m.ret.loc[date, "BTC"] != other.ret.loc[date, "BTC"]
    assert m.rate.loc[date, "ETH"] != other.rate.loc[date, "ETH"]
    x.exact(m.beta.loc[:date], other.beta.loc[:date])
    x.exact(m.ranks[:n], other.ranks[:n])
    cs = list(x.CANDIDATES.values())
    for c in cs:
        x.exact(m.score(c)[:n], other.score(c)[:n])
        assert not np.allclose(m.score(c)[n], other.score(c)[n], equal_nan=True)
    for key in m.cache:
        x.exact(m.raw(*key)[:n], other.raw(*key)[:n])
    left, right = (x.simulate(v, cs, trace=True) for v in (m, other))
    x.exact(left.trace["target"][:n], right.trace["target"][:n])


def test_hysteresis_overlap_and_ties():
    c = replace(ONE, k=2, pool=6, buffer_ext=3)
    def pick(old, scores=(6, 5, 4, 3, 2, 1)):
        return x.select_hysteresis(scores, np.ones(6), old, c, list("ABCDEF"))
    x.exact(pick([0, -1, -1, 1, 1, 0]), [.25, -.25, -.25, .25, 0, 0])
    x.exact(pick([0, 0, 0, 0, 1, -1]), [.25, .25, 0, 0, -.25, -.25])
    x.exact(pick([0]*6, [3, 2, 1, np.nan, np.nan, np.nan]), np.zeros(6))
    x.exact(x.select_hysteresis([1]*4, np.ones(4), [0]*4, ONE, list("DCAB")),
            [-.5, 0, .5, 0])


def test_slots_recovery_and_net():
    m = toy()
    c = replace(ONE, period=3)
    m.ranks[3] = np.nan
    v = x.simulate(m, [c], [0], trace=True)
    np.testing.assert_allclose(v.gross[:, 0], [1/3, 2/3, 1, 0, 1/3, 2/3])
    assert not v.trace["prev_sign"][3].any()
    m = toy()
    m.raw("mom", 14)[1] = [0, 1, 2, 3]
    v = x.simulate(m, [replace(c, period=2)], [0], trace=True)
    assert v.gross[1, 0] == 0 and v.turnover[1, 0] == .5
    assert (v.trace["prev_sign"][1, 0, :, 0] == [1, -1]).all()


def test_wf_rotation_and_boundary():
    m = toy()
    c = replace(ONE, period=3)
    m.raw("mom", 14)[1:] = [0, 1, 2, 3]
    m.payments[2, 0, 0] = 1.
    plan = {m.dates[0]: c, m.dates[1]: c, m.dates[2]: replace(c, period=2)}
    v = x.simulate(m, [c], [0], schedule=plan, trace=True)
    signs = v.trace["prev_sign"][:, 0, :, 0]
    x.exact(signs[:3], [[1, 1, 1], [1, -1, 1], [-1, -1, 0]])
    assert v.paid[2, 0] == pytest.approx(1/600)
    assert v.turnover[2, 0] == pytest.approx(1+(1/3)/(1-1/600))
    assert v.turnover[3, 0] == 0


def test_tie_break():
    c, d = x.GRID[:2]
    stats = {c: dict(sharpe=1., turnover=3), d: dict(sharpe=1.-5e-13, turnover=2)}
    assert x.winner(stats) == d
    stats[c]["turnover"] = 2
    assert x.winner(stats) == min([c, d], key=lambda p: p.key)


def test_zero_volume_and_tiers():
    m = toy()
    m.prices[0, 2, 4, 0] = 0
    m.ranks[1:, 0] = np.nan
    v = x.simulate(m, [replace(ONE, period=2)], ["TIER_1X"], bars=True)
    assert v.trace["qty"][0, 2, 0, 0] > 0
    assert not v.trace["qty"][0, 3:, 0, 0].any()
    assert v.trace["fee"][0, 0, 0] == pytest.approx(.00025)
    x.exact(v.trace["prev_sign"][:3, 0, 0, 0], [1, 1, 0])
    x.exact(x.tier(np.array([1, 5, 6, 10, 11, 15, 16, np.nan])), [5, 5, 10, 10, 15, 15, 20, 20])


def test_first_second(raw):
    date = pd.Timestamp("2021-01-01").value//10**6
    bars, rates = raw["BTC"]
    y = rates[rates.fundingTime < date].copy()
    extra = pd.DataFrame(dict(fundingTime=[date+j for j in (999, 1000, 14400999, 14401000)],
                              fundingRate=[.01, .02, .03, .04]))
    m = x.load_market({"BTC": (bars, pd.concat([y, extra]))}, "2021-01-01")
    p, q = m.prices[0, :2, 0, 0]
    np.testing.assert_allclose(m.payments[0, :3, 0], [.01*p, .02*p, .07*q])
    assert m.first04[0, 0] == pytest.approx(.03*q)


def test_delay_and_drift():
    m = toy()
    m.raw("mom", 14)[1:] = [0, 1, 2, 3]
    m.payments[1, :3, 0] = [1, 2, 7]
    m.first04[1, 0] = 3
    v = x.simulate(m, [ONE], [0], delay=True, bars=True)
    assert v.paid[1, 0] == pytest.approx(.005*6-.005*.97*4)
    assert v.trace["qty"][1, 0, 0, 0] > 0 > v.trace["qty"][1, 1, 0, 0]
    m = toy()
    m.prices[0, -1, 1, 0] = m.prices[0, -1, 3, 0] = 150
    m.prices[1:, :, :4, 0] = 150
    drift = x.simulate(m, [replace(ONE, period=2)], [0], mode="NET_DRIFT", bars=True)
    assert drift.trace["qty"][1, 0, 0, 0] == pytest.approx(.25/100+.25/150)


def test_live_alignment(market):
    result = x.alignment(market)
    assert len(result) == 2
    for row in result.values():
        assert set(row) == {"7.5", "15.0", "TIER_1X", "TIER_2X"}
        assert all(errors == dict(nav=0., turnover=0., paid=0.) for errors in row.values())


def test_physical_prefix(raw, market):
    result = x.prefix_checks(raw, market)
    assert [v["wf_days"] for v in result.values()] == [0, 547]
    assert [v["days"] for v in result.values()] == [546, 1277]
    assert all(v["files"] == 68 and v["max_error"] == 0 for v in result.values())


def test_early(raw):
    result = x.early_study(raw)
    for name in x.CANDIDATES:
        assert len(result[name]) == 5
        for row in result[name].values():
            assert row["active_days"] >= 180
            if "RMC" in name:
                # 按冻结公式，3 月 31 日已恰有八币，3 月 12 日仍为空仓。
                assert row["first_entry_date"] == "2020-03-31"
                assert row["march_active_days"] == 1 and not row["march_12_active"]
            else:
                assert row["first_entry_date"] == x.EARLY and row["march_12_active"]


@pytest.mark.parametrize("hour", x.HOURS)
def test_utc_complete(raw, hour):
    m = x.load_market(raw, hour=hour)
    assert m.dates[-1] == ("2026-12-06" if hour else x.END)
    first = pd.Timestamp(x.START)+pd.Timedelta(hours=hour)
    quotes = raw["BTC"][0].loc[first:first+pd.Timedelta(hours=20)]
    x.exact(m.prices[0, :, 0, m.symbols.index("BTC")], quotes.open.values)


def test_ton_and_attribution(market):
    m = market
    date = "2026-06-21"
    i = m.dates.index(date)
    j = m.symbols.index("TON")
    assert (m.prices[i+2, :, 4, j] == 0).any()
    ranks = pd.Series(m.score(x.MC)[i]).rank(ascending=False)
    assert ranks[j] <= 4
    frame = x.ic_labels(m, x.MC, 3)
    row = frame.loc[date]
    assert (row.missing, row.long_count, row.short_count) == (1, 3, 4)
    label = pd.Series(m.prices[i+2, -1, 3]/m.prices[i, 0, 0])-1
    label[j] = np.nan
    label = label.where(ranks.notna())
    assert row.ic == pytest.approx(ranks.corr(label.rank(ascending=False)))
    assert row.spread == pytest.approx(label[ranks <= 4].mean()-label[ranks >= 12].mean())
    assert frame.tail(2)[["ic", "spread"]].isna().all().all()
    v = x.simulate(m, [x.MC], trace=True)
    amounts, ic = x.attribution(m, x.MC, v)
    assert len(amounts) == 6 and max(r["residual"] for r in amounts.values()) < 1e-9
    assert ic["2026"]["3D"]["missing_ic_days"] >= 2


@pytest.mark.parametrize("factor", ["MC", "RMC"])
def test_path_recompute(raw, factor):
    c = x.Config(factor)
    m = x.load_market(raw, "2021-01-30")
    t = 10
    removed = np.zeros((2, len(m.symbols)), bool)
    removed[1, m.symbols.index("ETH")] = True
    actual = x.path_targets(m, c, t, removed)
    subset = x.load_market({s: pair for s, pair in raw.items() if s != "ETH"}, "2021-01-30")
    score = subset.score(c)[t]
    expected = x.select_hysteresis(score, subset.atrp[t], 0, c, subset.symbols)
    x.exact(actual[1, ~removed[1]], expected)
    assert not actual[1, removed[1]].any()
    assert not np.allclose(m.score(c)[t, ~removed[1]], score, equal_nan=True)
    normal = x.simulate(m, [c], trace=True)
    none = x.simulate(m, [c], shocks=np.zeros((30, 1), int), trace=True)
    for key in ("nav", "paid", "turnover", "minimum", "gross"):
        x.exact(getattr(normal, key), getattr(none, key))
    for key in normal.trace:
        x.exact(normal.trace[key], none.trace[key])
    assert normal.gross[0, 0] == .25
    assert abs(normal.trace["target"][0]).max() == .09375/3


def test_mc_lifecycle():
    m = toy(10)
    c = replace(ONE, period=3)
    shocks = np.zeros((10, 2), int)
    shocks[3] = [1, -1]
    v = x.simulate(m, [c]*2, [0, 0], shocks=shocks, trace=True)
    assert v.events == [(3, 0, 0, 1), (3, 1, 3, -1)]
    assert not v.trace["prev_sign"][3:, 0, :, 0].any()
    assert not v.trace["target"][4:, 0, 0].any()
    assert v.trace["target"][4, 1, 3] == -.5
    np.testing.assert_allclose(v.nav[3], [1-.5*(.8+.2*.002), 1-.5*(1.5+2.5*.002)])


def test_mc_batches_and_seed(raw):
    m = x.load_market(raw, "2021-01-20")
    c = x.Config("RMC")
    normal = x.simulate(m, [c])
    events = x.sample_events(normal.gross[:, 0] > 0, 1000)
    assert ((events == 1).sum(axis=0) == 3).all() and ((events == -1).sum(axis=0) == 2).all()
    x.exact(events, x.sample_events(normal.gross[:, 0] > 0, 1000))
    left = x.monte_carlo(m, c, normal, batch=250)
    right = x.monte_carlo(m, c, normal, batch=400)
    assert left == right and left["runs"] == 1000
    assert 0 <= left["below_25_pct_ratio"] <= 1


def test_six_bar_shock():
    m = toy(1)
    v = x.simulate(m, [ONE], [0], bars=True)
    result = x.deterministic(m, v)
    for side, move, scale in (("long", .95, .05), ("short", 2., 3.)):
        assert result[side]["bars"] == 6
        assert result[side]["min_equity"] == pytest.approx(1-.5*(move+scale*.002))
    assert result["short"]["breached"] and not result["long"]["breached"]
    m.payments[0, 6, 0] = -5.
    m.prices[0, 5, 1, 3] = 130.
    result = x.deterministic(m, x.simulate(m, [ONE], [0], bars=True))
    # 早退多头不再领取尾柱资金费，剩余空头仍承受尾柱上冲。
    assert result["long"]["max_day_loss"] == pytest.approx(.47505)
    assert result["long"]["min_equity"] == pytest.approx(1-.47505-.15)


def test_stop_and_cost_edges():
    m = toy()
    m.prices[0, 0, 2, 0] = 50.
    for stop in (.25, .35):
        v = x.simulate(m, [ONE], [0], bars=True, stop=stop)
        assert v.nav[0, 0] == pytest.approx(1-.5*(stop+(1-stop)*.002))
        assert not v.trace["qty"][0, 1:, 0, 0].any()
    assert x.break_even([1.]*9, 0.)["status"] == "above_max"
    assert x.break_even([-1.]*9, 0.)["status"] == "below_min"
    assert x.break_even([1.]+[-1.]*8, 0.)["value"] == 6.25
    flat = x.simulate(toy(), [ONE], [0]).summary()
    assert flat["sharpe"] is None and "sharpe" in flat["invalid"]


def test_plateau_execution_controls(raw):
    m = x.load_market(raw, "2021-01-31")
    for c in x.CANDIDATES.values():
        plateau = x.plateau(m, c)
        assert all(not p["eligible_for_promotion"] for p in plateau.values())
        assert all(set(p["costs"]) == {"7.5", "15.0", "TIER_1X"} for p in plateau.values())
    result = x.execution(m, x.MC)
    assert len(result["curve"]) == 11 and len(result["delay"]) == len(result["drift"]) == 5
    assert all(not row["eligible_for_promotion"] for row in x.controls(m).values())


def test_concentration_and_mixed_costs(raw):
    m = x.load_market(raw, "2021-01-31")
    v = x.simulate(m, [x.MC], trace=True)
    mixed = x.simulate(m, [x.MC, x.MC], [7.5, "TIER_2X"])
    x.exact(v.nav[:, 0], mixed.nav[:, 0])
    out = x.concentration(raw, m, x.MC, v)
    for k, row in out["leave_out"].items():
        assert row["removed"] == list(out["coins"])[:int(k)]
        assert set(row["costs"]) == {"7.5", "TIER_1X"}


def test_walk_forward_real(market):
    result = x.walk_forward(market)
    assert len(result) == 6
    for name, row in result.items():
        group = name.rsplit("_", 1)[0]
        assert list(row["plan"]) == [f"{year}-01-01" for year in range(2023, 2027)]
        assert set(row["plan"].values()) <= {c.key for c in x.GRIDS[group]}
        assert set(row["tests"]) == {"7.5", "15.0", "TIER_1X"}
