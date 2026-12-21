"""Phase 1C 第一阶段。真实行情做回归，小型手算面板验证事件先后顺序。"""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

import run_crypto_xs_ls_phase1c as x


@pytest.fixture(scope="module")
def raw():
    return x.read_raw()


@pytest.fixture(scope="module")
def market(raw):
    return x.load_market(raw)


ONE = x.Config(k=1, pool=3, leverage=1.)


def toy(n=6):
    dates = pd.date_range("2023-01-01", periods=n).strftime("%Y-%m-%d").tolist()
    series = np.ones((n, 4))
    scores = np.tile([3., 2., 1., 0.], (n, 1))
    prices = np.full((n, 6, 5, 4), 100.)
    return x.Market(dates, list("ABCD"), prices, np.zeros((n, 7, 4)), series*0,
                    series, np.tile([1., 2., 3., 4.], (n, 1)), {14: scores}, series, series)


def test_alignment(market):
    errors = x.alignment(market)
    assert len(errors) == 3
    assert all(set(row.values()) == {0.} for row in errors.values())


def test_physical_prefix(raw, market):
    checks = x.prefix_checks(raw, market)
    assert [r["wf_days"] for r in checks.values()] == [0, 547]
    assert all(r["files"] == 68 and r["max_error"] == 0. for r in checks.values())


def test_early(raw):
    r = x.early_study(raw)
    assert (r["min_eligible"], r["march_12"]) == (8, 11)
    for name in x.CANDIDATES:
        assert len(r[name]) == 5
        for row in r[name].values():
            assert row["min_intraday_equity_pct"] <= row["march"]["min_intraday_equity_pct"]


@pytest.mark.parametrize("hour", x.HOURS)
def test_shifted_days(raw, hour):
    m = x.load_market(raw, hour=hour)
    assert m.dates[-1] == ("2026-12-06" if hour else x.END)
    start = pd.Timestamp(x.START) + pd.Timedelta(hours=hour)
    bars, rates = raw["BTC"]
    subset = bars[(bars.index >= start) & (bars.index < start + pd.Timedelta(days=1))]
    assert len(subset) == 6
    x.exact(m.prices[0, :, 0, 0], subset.open.to_numpy())
    ms = start.value//10**6
    boundary = rates[rates.fundingTime.between(ms, ms+999)]
    assert m.payments[0, 0, 0] == boundary.fundingRate.sum()*subset.open.iloc[0]
    prev = bars[(bars.index >= start - pd.Timedelta(days=15)) & (bars.index < start)]
    daily = prev.close.to_numpy()[5::6]
    expected = (daily[-1]/daily[0]-1)/np.std(daily[1:]/daily[:-1]-1, ddof=1)
    assert m.score(x.DAILY)[0, 0] == pytest.approx(expected)


def test_exact_millisecond_boundary(raw, market):
    assert np.count_nonzero(market.first04) == 2308
    # 同一柱内第 999 毫秒归旧仓，第 1000 毫秒归新仓。
    bars, rates = raw["BTC"]
    ms = pd.Timestamp(x.START).value//10**6 + 14_400_000
    new = pd.DataFrame(dict(fundingTime=[ms+999, ms+1000], fundingRate=[.01, .02]))
    changed = pd.concat([rates, new]).sort_values("fundingTime")
    m = x.load_market({"BTC": (bars, changed)})
    price = m.prices[0, 1, 0, 0]
    assert m.first04[0, 0]-market.first04[0, 0] == pytest.approx(.01*price)
    assert m.payments[0, 2, 0]-market.payments[0, 2, 0] == pytest.approx(.03*price)


def test_delay_old_qty_and_frozen_signal():
    m = toy(2)
    m.scores[14][1] *= -1
    m.prices[1, 0, 3, 0] = 110.
    m.prices[1, 1:, :4, 0] = 110.
    m.payments[1, 0, 0] = 1.
    m.payments[1, 2, 0] = 5.
    m.first04[1, 0] = 2.
    v = x.simulate(m, [ONE], [0.], delay=True, bars=True)
    q = -.5*(1+.005*(10-1-2))/110.
    assert v.trace["qty"][1, 0, 0, 0] == .005
    assert v.trace["qty"][1, 1, 0, 0] == pytest.approx(q)
    assert v.paid[1, 0] == pytest.approx(.005*3+q*3)
    assert v.nav[1, 0] == pytest.approx(1.05-v.paid[1, 0])


def test_fixed_slots_empty_reset_and_drift():
    m = toy()
    m.ranks[3] = np.nan
    c = replace(ONE, period=3)
    for mode in ("NET_FIXED", "NET_DRIFT", "INDEP"):
        v = x.simulate(m, [c], [0.], mode=mode, trace=True)
        np.testing.assert_allclose(v.trace["weights"][:, :, 0].mean(axis=1),
                                   np.array([1, 2, 3, 0, 1, 2])/6)
    m = toy(2)
    m.prices[0, :, 3, 0] = 120.
    m.prices[1, :, :4, 0] = 120.
    v = x.simulate(m, [c], [0.], mode="NET_DRIFT", bars=True)
    assert v.trace["qty"][1, 0, 0, 0] == pytest.approx((.5/100+.5/120)/3)
    assert v.nav[1, 0] == pytest.approx(1+.1/3)


def test_halt_and_tiers():
    x.exact(x.tier(np.array([1, 5, 6, 10, 11, 15, 16, np.nan])), [5, 5, 10, 10, 15, 15, 20, 20])
    m = toy(2)
    m.prices[0, 2, 4, 0] = 0.
    m.ranks[1, 2] = np.nan
    v = x.simulate(m, [ONE, ONE], ["TIER_1X", "TIER_2X"], bars=True)
    assert v.trace["qty"][0, 2, 0, 0] == .005
    assert v.trace["qty"][0, 3, 0, 0] == 0
    np.testing.assert_allclose(v.trace["fee"][0, :, 0], [.0005, .001])
    np.testing.assert_allclose(v.trace["fee"][1, :, 2], [.001, .002])


def test_plateau_and_grid():
    assert [len(v) for v in x.GRIDS.values()] == [8, 12, 4, 4]
    assert len(x.CONTROLS) == 5
    for c, size in [(x.DAILY, 9), (x.SLOW, 10)]:
        ns = dict(x.neighbors(c))
        assert sum(ns.values()) == size and c not in ns and len(ns) == 16
        for other in ns:
            assert sum(vars(c)[k] != val for k, val in vars(other).items()) == 1


def test_wf_change_and_no_change():
    m = toy(4)
    m.dates = ["2023-01-01", "2024-01-01", "2025-01-01", "2025-01-02"]
    m.payments[1, 0, 0] = 2.
    m.scores[14][1:] *= -1
    slow = replace(ONE, period=3, leverage=.6)
    plan = dict(zip(m.dates, [ONE, slow, slow]))
    m.scores[14][2:] *= -1
    v = x.simulate(m, [ONE], [10.], schedule=plan, bars=True)
    equity = 1-.001-.005*2
    amount = 1+.6*equity
    assert v.paid[1, 0] == .01
    assert v.turnover[1, 0] == pytest.approx(amount/equity)
    assert v.nav[1, 0] == pytest.approx(equity-.001*amount)
    np.testing.assert_allclose(v.trace["target"][:, 0, 0], [.5, -.3, -.1, .1])


def test_train_ties():
    a, b = x.DAILY, x.SLOW
    stats = {a: dict(sharpe=1., turnover=2.), b: dict(sharpe=1.-5e-13, turnover=1.)}
    assert x.winner(stats) == b
    stats[b]["turnover"] = 2.
    assert x.winner(stats) == min(stats, key=lambda c: c.key)
    stats[b]["sharpe"] = 1.1
    assert x.winner(stats) == b


@pytest.mark.parametrize("c", [x.DAILY, x.SLOW])
def test_alpha_and_ic(raw, market, c):
    v = x.simulate(market, [c], trace=True)
    years = x.attribution(market, c, v)
    assert len(years) == 6 and max(row["residual"] for row in years.values()) < 1e-9
    for h in (1, 3):
        labels = x.ic_labels(market, c, h)
        assert np.isfinite(labels.ic.iloc[-h])
        assert labels.ic.iloc[len(labels)-h+1:].isna().all()
    summary = x.concentration(raw, market, c, v)
    assert len(summary["coins"]) == 34 and len(summary["leave_out"][3]["removed"]) == 3


def test_single_shock_replaces_future_cashflows():
    m = toy(1)
    m.payments[0, 1, 0] = 1.
    m.payments[0, 3, 0] = 2.
    m.prices[0, 5, 3, 2] = 104.
    m.prices[0, 5, 1, 2] = 104.
    v = x.simulate(m, [ONE], [0.], bars=True)
    result = x.deterministic(m, v)
    assert result["long"]["bars"] == result["short"]["bars"] == 6
    # 后三柱冲击已支付两次资金费，剩余空头仍需承担收盘损失。
    assert result["long"]["max_day_loss"] == pytest.approx(.005*(95+3+4+5*.002))
    assert result["short"]["breached"] and result["short"]["min_equity"] == 0
    assert result["short"]["max_day_loss"] == 1.
    assert result["short"]["worst_day"]["fee"] == pytest.approx(.005*300*.002)


@pytest.mark.parametrize("side", [1, -1])
def test_mc_cash_and_reentry(side):
    m = toy()
    events = np.zeros((6, 1), dtype=int)
    events[0] = side
    v = x.simulate(m, [ONE], [0.], shocks=events, bars=True)
    j = 0 if side == 1 else 2
    assert v.events == [(0, 0, j, side)]
    assert not v.trace["qty"][0, 1:, 0, j].any()
    if side > 0:
        assert v.nav[0, 0] == pytest.approx(1-.005*(80+20*.002))
        assert not v.trace["target"][1:, 0, 0].any()
        x.exact(v.trace["target"][1, 0], [0., .5, 0., -.5])
        assert v.trace["qty"][1, 0, 0, 1] == pytest.approx(.005*v.nav[0, 0])
    else:
        assert v.nav[0, 0] == pytest.approx(1-.005*(150+250*.002))
        assert v.trace["qty"][1, 0, 0, j] == pytest.approx(-.005*v.nav[0, 0])


def test_mc_seed_and_batches():
    held = np.arange(20) > 3
    events = x.sample_events(held, 1000)
    x.exact(events, x.sample_events(held, 1000))
    assert not events[:4].any()
    assert ((events == 1).sum(axis=0) == 3).all()
    assert ((events == -1).sum(axis=0) == 2).all()
    m = toy(20)
    c = replace(ONE, period=3, leverage=.75)
    # 退市三次后仍需保留足够可选币。
    m = replace(m, symbols=list("ABCDEFGH"), prices=np.tile(m.prices, (1, 1, 1, 2)),
                payments=np.tile(m.payments, (1, 1, 2)), first04=np.tile(m.first04, 2),
                atrp=np.tile(m.atrp, 2), ranks=np.tile(np.arange(1., 9.), (20, 1)),
                scores={14: np.tile(np.arange(8.), (20, 1))})
    normal = x.simulate(m, [c])
    assert x.monte_carlo(m, c, normal, 10, 1) == x.monte_carlo(m, c, normal, 10, 10)


@pytest.mark.parametrize("level", [.25, .35])
def test_stops(level):
    m = toy(2)
    m.prices[0, 1, 2, 0] = 50.
    m.prices[0, 1, 1, 2] = 180.
    v = x.simulate(m, [ONE], [0.], stop=level, bars=True)
    assert v.nav[0, 0] == pytest.approx(1-level-.002)
    assert not v.trace["qty"][0, 2:, 0].any()
    assert v.trace["qty"][1, 0, 0, 0] > 0


def test_cost_edges():
    above, below = (x.break_even([k]*9, 1.) for k in (2., .5))
    assert above["status"] == "above_max" and above["label"] == ">40.0"
    assert below["status"] == "below_min" and below["label"] == "<5.0"
    assert above["value"] is below["value"] is None
    result = x.break_even([2., 0., 2., 0., 0., 0., 0., 0., 0.], 1.)
    assert result["non_monotonic"] and result["value"] == 6.25
    assert result["crossings"] == [6.25, 8.75, 11.25]
    assert x.break_even([2., 1.]+[0.]*7, 1.)["value"] == 7.5


def test_no_cross_slot_cost_and_mc_no_event():
    m = toy(3)
    m.scores[14][1] *= -1
    c = replace(ONE, period=2)
    base = x.simulate(m, [c], [10.], trace=True)
    assert base.trace["weights"][1, 0].sum() == 0.
    assert base.gross[1, 0] == 0.
    assert base.nav[1, 0] == pytest.approx(1-.001)
    replay = x.simulate(m, [c], [10.], shocks=np.zeros((3, 1)), trace=True)
    x.exact(replay.nav, base.nav)
    x.exact(replay.trace["target"], base.trace["target"])


def test_forward_incomplete_day():
    m = toy()
    m.prices[:, -1, 3] = [103., 102., 101., 100.]
    m.prices[2, 3, 4] = 0.
    labels = x.ic_labels(m, ONE, 3)
    assert labels.ic.isna().tolist() == [True, True, True, False, True, True]
    assert labels.ic.iloc[3] == pytest.approx(1.)
