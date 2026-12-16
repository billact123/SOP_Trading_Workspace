"""横截面离线引擎的时间边界、账户与组合回归测试。"""
import numpy as np
import pandas as pd
import pytest

import run_crypto_xs_ls_research as xs


@pytest.fixture(scope="module")
def market():
    return xs.load_market()


def test_physical_cut_all_paths(market):
    checks = xs.check_truncation(market, xs.simulate(market, trace=True))
    assert list(checks) == list(xs.CUTS)
    for check in checks.values():
        assert check["max_abs_error"] == {"nav": 0., "weights": 0., "target": 0.}


def test_listing_and_incomplete_days(market):
    assert market.dates[-1] == "2026-12-02"
    assert market.coverage["SUI"]["first_complete"] == "2023-05-04"
    assert not market.eligible.SUI.loc[:"2023-06-02"].any()
    assert market.eligible.SUI.loc["2023-06-03"]
    assert market.factors["CARRY_7D"].DOGE.isna().all()
    assert market.coverage["SOL"]["extra"] == 75


def test_gap_volume_and_today_are_excluded():
    close = pd.DataFrame({"a": np.arange(1., 81.), "b": np.arange(81., 1., -1)})
    amount = close.copy()
    amount.loc[16:29, "b"] = 0
    close.loc[32, "a"] = np.nan
    rate = close / 1e5
    def calc():
        return xs.signals(close, close + .5, close - .5, amount, rate)
    eligible, atr, factors = calc()
    assert not eligible.iloc[:30].any().any()
    assert eligible.loc[30].tolist() == [True, False]
    assert eligible.loc[32, "a"] and not eligible.loc[33:62, "a"].any() and eligible.loc[63, "a"]
    assert factors["MOM_SKIP1_14D"].loc[70, "a"] == pytest.approx(69 / 57 - 1)
    close.loc[70:] *= 10
    rate.loc[70:] *= -100
    later, new_atr, altered = calc()
    assert eligible.loc[:70].equals(later.loc[:70]) and atr.loc[:70].equals(new_atr.loc[:70])
    for key in factors:
        assert factors[key].loc[:70].equals(altered[key].loc[:70])


@pytest.mark.parametrize("inverse", [False, True])
@pytest.mark.parametrize("k,lev", [(2, 1.), (3, 1.5)])
def test_neutral_and_insufficient(inverse, k, lev):
    score = np.array([[1., 2., 2., 4., 5., 6.], [1., 2., 3., np.nan, np.nan, np.nan]])
    atr = np.array([[1., 2., 3., 4., 5., 6.]] * 2)
    w, idle = xs.targets(score, atr, k, inverse, lev)
    assert w[w > 0].sum() == pytest.approx(lev / 2)
    assert w[w < 0].sum() == pytest.approx(-lev / 2)
    assert w[0] / w[1] == pytest.approx(2. if inverse else 1.)
    assert (w > 0).sum() == (w < 0).sum() == k
    assert not idle.any()


def test_inverse_weights_ohlc_scale_invariance():
    days = pd.date_range("2021-01-01", periods=45)
    hours = pd.date_range(days[0], periods=len(days) * 6, freq="4h")
    rates = pd.DataFrame({"fundingTime": [1609459200000], "fundingRate": [0.]})

    def weights(scale):
        daily = {}
        for i in range(4):
            price = 100. + np.arange(len(hours)) * (i + 1) / 10
            bars = pd.DataFrame(dict(open=price, high=price + 1, low=price - 1, close=price + .5,
                                     volume=1., open_time=0, close_time=14399999), index=hours)
            if i == 0:
                bars[["open", "high", "low", "close"]] *= scale
            daily[i] = xs.coin_panel(bars, rates, days)[0]
        fields = [pd.DataFrame({i: frame[key] for i, frame in daily.items()})
                  for key in ("close", "high", "low", "amount")]
        _, atrp, factors = xs.signals(*fields, fields[0] * 0)
        return xs.targets(factors["MOM_14D"].to_numpy(), atrp.to_numpy(), 2, True, 1.)

    base = weights(1.)
    assert (base[30:, 0] < 0).all()
    assert np.max(abs(base - weights(10_000.))) < 1e-12


def test_inverse_requires_positive_prev_and_atrp():
    close = pd.DataFrame(np.full((32, 4), 100.))
    close.iloc[-2, :2] = [0., -1.]
    high, low = close + 1, close - 1
    high[2] = low[2] = 100.
    _, atrp, _ = xs.signals(close, high, low, high * 0 + 1, high * 0)
    assert atrp.iloc[-1, :3].isna().all()
    assert atrp.iloc[-1, 3] == pytest.approx(.02)
    assert not xs.targets(np.ones((1, 4)), atrp.to_numpy()[-1:], 2, True, 1.).any()


def test_funding_sign_and_missing_penalty():
    qty = np.array([[2., -1.], [-2., 1.]])
    pay = np.array([100 * .001, 200 * -.002])
    missing = np.array([100., 200.])
    np.testing.assert_allclose(xs.funding_cost(qty, pay, missing, 0.), [.6, -.6])
    np.testing.assert_allclose(xs.funding_cost(qty, pay, missing, .0001), [.64, -.56])


def test_midnight_old_position_and_intraday_mark():
    days = pd.date_range("2021-01-01", periods=2)
    hours = pd.date_range(days[0], periods=12, freq="4h")
    bars = pd.DataFrame(dict(open=np.arange(10., 22.), high=25., low=5., close=15.,
                             volume=1., open_time=0, close_time=14399999), index=hours)
    rates = pd.DataFrame(dict(fundingTime=[1609459200002, 1609488000000, 1609516800000, 1609545600000],
                              fundingRate=[.01, .02, -.01, .03]))
    _, rate, _, _, cash, missing, _ = xs.coin_panel(bars, rates, days)
    np.testing.assert_allclose(cash[0], [.10, 0, 0, .24, 0, -.14, 0])
    assert cash[1, 0] == pytest.approx(.48)
    assert missing[1].sum() == 18 + 20 and np.isnan(rate.iloc[1])


def test_turnover_drift_and_reversal():
    price = np.array([10., 20.])
    target = np.array([[.5, -.5]])
    eq = np.array([100.])
    qty, net, amount, _ = xs.trade(np.zeros_like(target), eq, target, price, .00075)
    assert amount.item() == 100 and net.item() == pytest.approx(99.925)
    assert xs.trade(qty, eq, target, price, .00075)[2].item() == 0
    assert xs.trade(qty, eq, target, np.array([12., 20.]), .00075)[2].item() == pytest.approx(10.)
    _, net, amount, _ = xs.trade(qty, eq, -target, price, .0015)
    assert amount.item() == 200 and net.item() == pytest.approx(99.7)


@pytest.mark.parametrize("fee", [1., 1.1])
def test_rebalance_fee_exhaustion_is_immediate(monkeypatch, fee):
    monkeypatch.setattr(xs, "FEES", np.array([fee, .001, .002, .003]))
    scores = pd.DataFrame([[4., 3., 2., 1.]] * 2)
    opening = np.full((2, 4), 100.)
    marks = np.repeat(opening[:, None, :], 6, axis=1)
    marks[:, :, 0] = 200.  # 若未立即清仓，首根柱的盈利会让账户复活。
    cash = np.zeros((2, 7, 4))
    cash[0, 1, 0] = 1.
    market = xs.Market([], [], scores, scores, {"test": scores}, opening, marks, cash, cash * 0, {})
    batch = xs.simulate(market, trace=True)
    assert batch.turnover[0, 0, 0] == pytest.approx(1.)
    assert not batch.weights[:, 0, 0].any()
    assert not batch.nav[:, 0, 0, 0].any()
    assert batch.active[0, 0, 0] == batch.paid[0, 0, 0] == 0
    assert batch.nav[0, 0, 0, 1] > 1.


def test_fixed_units_funding_and_exhaustion():
    scores = pd.DataFrame([[4., 3., 2., 1.]] * 4)
    opening = np.full((4, 4), 100.)
    marks = np.repeat(opening[:, None, :], 6, axis=1)
    marks[0, :, 0] = 110
    opening[1, 0] = 110
    marks[2, 0, 3] = 600
    cash = np.zeros((4, 7, 4))
    cash[0, 0, 0] = 100  # 开仓前没有仓位
    cash[0, 3, 0] = 1
    cash[1, 0, 3] = 2
    m = xs.Market([], [], scores, scores, {"test": scores}, opening, marks, cash, cash * 0, {})
    batch = xs.simulate(m)
    # 三日首批：首日涨价，次日回吐，旧仓零点收息。
    np.testing.assert_allclose(batch.nav[:, 1, 0, 0], [1 - .00075 + .025 - .0025, 1 - .00075 + .0025, 0., 0.])
    assert batch.turnover[1, 0, 0] == pytest.approx(1.)


def test_oos_real_funding_only():
    old = xs.load_market(oos=True)
    assert old.dates[0] == "2018-01-01" and old.dates[-1] == "2020-12-31"
    assert old.factors["CARRY_7D"].count(axis=1).max() == 2
    assert old.factors["MOM14_CARRY"].count(axis=1).max() <= 2


def test_bootstrap_shared_blocks():
    raw = [(str(i), [.001, -.002, .003]) for i in range(100)]
    base = xs.coupled(raw, [.65, .35], runs=3)
    assert base == xs.coupled([(d, row[:2]) for d, row in raw], [.65, .35], runs=3)
    assert base["runs"] == 3 and base["p99_dd_pct"] >= base["p95_dd_pct"]
