"""一期 B 离线回归。只用本地行情，临时切盘不改原件。"""
import numpy as np
import pandas as pd
import pytest

import run_crypto_xs_ls_phase1b as xs


@pytest.fixture(scope="module")
def market():
    return xs.load_market()


def test_physical_cut_all_accounts(market):
    full = xs.simulate(market, trace=True)
    checks = xs.check_truncation(market, full)
    assert tuple(checks) == xs.CUTS
    for check, n in zip(checks.values(), (546, 1277)):
        assert check["days"] == n and check["csv_files"] == 68
        assert check["max_abs_error"] == {"nav": 0., "weights": 0., "target": 0.}


def test_real_universe_and_funding(market):
    assert len(market.symbols) == 34 and "TRX" not in market.symbols
    assert (market.dates[0], market.dates[-1]) == (xs.START, xs.END)
    assert market.coverage["SUI"]["first_eligible"] == "2023-06-03"
    assert market.coverage["SOL"]["intervals_hours"]["2"] > 0
    assert market.coverage["AXS"]["intervals_hours"]["1"] > 0
    assert market.coverage["TON"]["zero_volume_bars"] > 0
    ton = market.symbols.index("TON")
    assert not market.masks["ALL_DYNAMIC"][market.dates.index("2026-06-24"):, ton].any()
    for pool, limit in xs.POOLS.items():
        mask = market.masks[pool]
        assert mask.any(axis=0).all()
        if limit:
            assert (mask.sum(axis=1) == limit).all()
            assert not (mask & ~market.masks["ALL_DYNAMIC"]).any()


def test_rolling_rank_and_missing_day():
    amount = pd.DataFrame(np.tile(np.arange(1., 23.), (65, 1)))
    close = amount.copy()
    atrp = close * .001
    close.loc[32, 21] = np.nan
    atrp.loc[31, 20] = 0
    old = xs.pool_masks(close, amount, atrp)
    assert not old["ALL_DYNAMIC"].iloc[:30].any().any()
    assert old["PIT_TOP15"].loc[30].tolist() == [False] * 7 + [True] * 15
    assert not old["PIT_TOP20"].loc[31, 20]
    assert old["ALL_DYNAMIC"].loc[32, 21] and old["ALL_DYNAMIC"].loc[63, 21]
    assert not old["ALL_DYNAMIC"].loc[33:62, 21].any()
    amount.loc[30, 0] = 1e6
    new = xs.pool_masks(close, amount, atrp)
    for pool in old:
        assert old[pool].loc[:30].equals(new[pool].loc[:30])
    assert new["PIT_TOP15"].loc[31:60, 0].all() and not new["PIT_TOP15"].loc[61, 0]


def test_six_complete_bars_and_turnover():
    days = pd.date_range("2025-01-01", periods=3)
    hours = pd.date_range(days[0], periods=18, freq="4h")
    ms = np.array([t.value // 10**6 for t in hours])
    bars = pd.DataFrame(dict(open_time=ms, close_time=ms+14_399_999, open=10.,
                             high=18., low=9., close=10. + np.arange(18) % 6, volume=2.), index=hours)
    bars.iloc[7, 1] -= 1
    rates = pd.DataFrame(dict(fundingTime=ms[::3], fundingRate=.001))
    daily, *_ = xs.panel(bars.drop(hours[-1]), rates, days)
    assert daily.amount.iloc[0] == 150.
    assert daily.close.iloc[1:].isna().all()


def test_irregular_funding_timestamp_buckets():
    hours = pd.date_range("2025-01-01", periods=12, freq="4h")
    start = hours[0].value // 10**6
    offsets = np.array([0, 1, 2, 3, 4, 8, 16, 24])
    rates = pd.DataFrame(dict(fundingTime=start + offsets * 3_600_000 + 47,
                              fundingRate=np.array([1, -1, 2, 3, 4, 5, 6, 7]) * .001))
    sums, cash, counts, _ = xs.funding_panel(rates, hours, np.arange(10., 22.))
    np.testing.assert_allclose(cash[0], [.01, .04, .044, .060, 0., .084, 0.])
    assert cash[1, 0] == pytest.approx(.112)
    np.testing.assert_allclose(sums, [.020, .007])
    assert counts.tolist() == [7, 1]
    with pytest.raises(ValueError):
        xs.funding_panel(pd.concat([rates, rates]), hours, np.ones(12))


def choose(score, old, buffer=2, atrp=None, k=2, inverse=False):
    score = np.array([score], dtype=float)
    atrp = np.ones_like(score) if atrp is None else np.array([atrp])
    return xs.targets(score, atrp, np.array([old]), k, buffer, inverse)[0]


def test_inverse_atrp_units_and_neutrality():
    close = np.array([10., 1000., 2., 50., 75., 80.])
    atr = np.array([1., 50., .4, 10., 3., 1.6])
    units = np.array([.1, 100., 1., 2., 5., .01])
    w = choose(range(6), np.zeros(6), atrp=atr/close, inverse=True)
    scaled = choose(range(6), np.zeros(6), atrp=(atr*units)/(close*units), inverse=True)
    np.testing.assert_allclose(w, scaled)
    np.testing.assert_allclose(w, [-1/6, -1/3, 0, 0, 1/6, 1/3])
    assert abs(w).sum() == pytest.approx(1.) and w.sum() == pytest.approx(0.)


def test_buffer_keep_fill_and_exit():
    scores = np.arange(8., 0., -1)
    old = [0, 0, 1, -1, 1, -1, 0, 0]
    np.testing.assert_equal(choose(scores, old), [.25, 0, .25, 0, 0, -.25, 0, -.25])
    np.testing.assert_equal(choose(scores, old, 0), [.25, .25, 0, 0, 0, 0, -.25, -.25])
    scores[2] = np.nan
    assert choose(scores, old)[2] == 0
    np.testing.assert_equal(choose([1, 2, 3, 4], [1, 1, -1, -1]), [-.25, -.25, .25, .25])
    assert not choose([1, 2, 3, np.nan], old[:4]).any()


def test_guard_previous_close_and_volatility():
    history = np.tile([-.02, .02], 10).reshape(-1, 1)
    assert xs.guard_scale(True, np.inf, .88, 1., history) == .65
    assert xs.guard_scale(True, np.inf, .82, 1., history) == .35
    assert xs.guard_scale(False, .20, 1., 1., history[:19]) == 1.
    scale = xs.guard_scale(False, .15, 1., 1., history)
    assert scale == pytest.approx(.15 / (history.std(ddof=1) * np.sqrt(365.25)))
    assert xs.guard_scale(False, .20, 1., 1., history * .01) == 1.


def tiny_market(n):
    prices = np.full((n, 6, 5, 2), 100.)
    score = np.tile([1., -1.], (n, 1))
    return xs.Market([f"2025-01-{i+1:02d}" for i in range(n)], ["A", "B"], {},
                     {("PIT_TOP20", xs.MAIN): score}, np.ones_like(score),
                     prices, np.zeros((n, 7, 2)), {})


def test_intrabar_extremes_and_warning():
    m = tiny_market(2)
    m.prices[0, 2, 2] = [10., 1.]
    m.prices[0, 2, 1] = [500., 180.]
    b = xs.simulate(m, [xs.Config(k=1)])
    row = next(iter(xs.summarize(m, b)[0].values()))["base"]
    assert row["min_intraday_equity_pct"] == pytest.approx(14.925)
    assert row["max_4h_loss_pct"] == pytest.approx(85 / .99925)
    assert row["breached_20"] and row["pooled_breach_bars"] == 1
    assert row["min_intraday_utc"] == "2025-01-01 08:00"
    assert b.nav[0, 0, 0] == pytest.approx(.99925)


def test_zero_volume_settlement_only_after_observation():
    m = tiny_market(2)
    m.prices[0, 3:, 4, 0] = 0.
    m.prices[0, 3:, :4, 0] = 110.
    m.prices[1, :, :4, 0] = 120.
    m.scores["PIT_TOP20", xs.MAIN][1] = np.nan
    b = xs.simulate(m, [xs.Config(k=1)], trace=True)
    assert b.weights[0, 0, 0, 0] > 0.
    assert b.nav[0, 0, 0] == pytest.approx(1.05 - .00075 * 1.55)
    assert b.nav[1, 0, 0] == pytest.approx(1.05 - .00075 * 2.05)


def test_midnight_old_position_and_intra_new_position():
    m = tiny_market(2)
    m.payments[:, 0, 0] = 2.
    m.payments[1, 1, 0] = 1.
    m.scores["PIT_TOP20", xs.MAIN][1] *= -1
    b = xs.simulate(m, [xs.Config(k=1)])
    assert b.paid[0, 0] == pytest.approx(.01 - (.99925 - .01) * .005)


def test_offsets_hold_then_flatten_all():
    m = tiny_market(4)
    m.scores["PIT_TOP20", xs.MAIN][1] *= -1
    m.scores["PIT_TOP20", xs.MAIN][3] = np.nan
    b = xs.simulate(m, [xs.Config(period=3, k=1)], trace=True)
    assert b.weights[1, 0, 0, 0] > 0 and b.weights[1, 1, 0, 0] < 0
    assert not b.weights[1, 2].any()
    assert not b.weights[3].any() and not b.target[3].any()


@pytest.mark.parametrize("w", [[.65, .35], [.55, .3, .15]])
def test_coupling_matches_original(w):
    raw = np.random.default_rng(12).normal(.0002, .02, size=(400, 3))
    runs = 25
    paired = [(str(i), row.tolist()) for i, row in enumerate(raw)]
    ref = xs.prior.coupled(paired, w, runs)
    got = xs.coupled(raw, w, xs.block_starts(len(raw), runs))
    for key in ("p50_dd_pct", "p95_dd_pct", "p99_dd_pct", "med_cagr_pct"):
        assert round(got[key], 2) == ref[key]


def test_joint_requires_same_allocation_and_strict_corr():
    base = dict(cagr_pct=12, sharpe=1.1, maxdd_pct=22, breached_20=False, exhausted=0)
    row = dict(base=base, double=dict(base, sharpe=.8, maxdd_pct=25))

    def group(win):
        cases = {name: dict(history=dict(calmar_raw=2 if name in (win, "55/25/20") else 1),
                            bootstrap=dict(p95_dd_pct=21 if name == "65/35" else 20))
                 for name in xs.ALLOC}
        return dict(cases=cases, corr=dict(xs=dict(v7=.2, BTC=-.1)))

    groups = dict(Q4=group("60/30/10"), PIT30=group("55/30/15"))
    assert xs.decide(row, groups)["verdict"] == "No-Go"
    groups["Q4"] = group("55/30/15")
    assert xs.decide(row, groups)["verdict"] == "Go"
    groups["Q4"]["corr"]["xs"]["BTC"] = -.25
    assert xs.decide(row, groups)["verdict"] == "No-Go"
