"""QQQ 控仓离线认证的因果、实盘同源和压力回归。"""
import math
import statistics
from types import SimpleNamespace

import pytest

import run_us_qqq_vol_cap_cert as cert


@pytest.fixture(scope="module")
def market():
    return cert.Market(cert.cr.load_all_clean_us_data())


@pytest.fixture(scope="module")
def refs(market):
    return {k: {p: market.run(p, market.shield(cert.CASES[k])) for p in cert.POOLS}
            for k in ("base", "main")}


def test_sample_window_and_future_mutation():
    prices = [100., 110., 95., 103., 108., 105.]
    values = cert.realized_vol(prices, 3)
    assert values[:3] == [None] * 3
    expected = statistics.stdev([95/110-1, 103/95-1, 108/103-1]) * math.sqrt(252)
    assert values[4] == pytest.approx(expected)
    assert values[:-1] == cert.realized_vol(prices[:-1] + [1.], 3)[:-1]


@pytest.mark.parametrize("raw,vol,floor,expected", [
    (0., 2., .6, 0.), (.5, .8, .6, .5), (.5, .8, .35, .35),
    (1., .4, .5, .625), (1., None, .5, 1.), (1., .25, .5, 1.),
])
def test_bear_floor_and_threshold(raw, vol, floor, expected):
    assert cert.capped(raw, vol, .25, floor) == expected


def test_grid_and_pools(market):
    assert len(set(cert.GRID)) == 45
    assert sum(.22 <= t <= .28 for _, t, _ in cert.GRID) == 27
    assert [len(market.pools[p]) for p in cert.POOLS] == [34, 50, 50, 99]
    for params in cert.GRID:
        sh = market.shield(params)
        assert all(0 <= sh[d] <= raw for d, raw in market.raw.items())


def test_physical_cuts(market, refs):
    checks = cert.truncation(market, refs)
    assert list(checks) == ["2012-12-31", "2022-06-30"]
    for c, n in zip(checks.values(), (4, 8)):
        assert c["csv_files"] == 106 and c["shields"] == 45
        assert len(c["paths"]) == n
        assert c["shield_max_abs_error"] == c["equity_max_abs_error"] == 0.


def test_measured_engine_and_lag(market, refs):
    for case, runs in refs.items():
        sh = market.shield(cert.CASES[case])
        for p, r in runs.items():
            measured = market.run(p, sh, stress=(5, .05))
            assert measured["_eq"] == r["_eq"]
            assert measured["_idle_frac"] == r["_idle_frac"]
            assert [t[0] for t in measured["_trace"]] == [1.] + [sh[d] for d in r["_dates"][:-1]]
            orders = measured["_orders"]
            assert measured["qqq_orders"] == len(orders) > 0
            assert measured["qqq_fees"] == pytest.approx(sum(t[2] for t in orders) * .0005)


def test_deadband_and_deep_bear_exit():
    ds = ["2020-01-02", "2020-01-03", "2020-01-06"]
    q = SimpleNamespace(bars=[dict(date=d, open=100., close=100.) for d in ds],
                        by_date={d: i for i, d in enumerate(ds)})
    args = ([], q, {}, {ds[0]: .94, ds[1]: 0.}, {}, cert.cr.CleanUsCfg(), ds[0], ds[-1])
    narrow = cert.measured_us(*args, 5, .05)
    wide = cert.measured_us(*args, 5, .08)
    assert [o[1] for o in narrow["_orders"]] == ["buy", "sell", "exit"]
    assert [o[1] for o in wide["_orders"]] == ["buy", "exit"]
    assert wide["_trace"][-1][-1] == 0
    assert cert.measured_us(*args, 20, .08)["_eq"][-1] < wide["_eq"][-1]


def test_yield_uses_prior_idle_rate_and_calendar_days():
    ds = ["2020-01-02", "2020-01-03", "2020-01-06"]
    r = dict(_dates=ds, _eq=[100.] * 3, _idle_frac=[0., .5, 1.])
    curve = cert.yield_curve(r, {ds[1]: .05, ds[2]: 1.})
    assert curve[:2] == [100., 100.]
    assert curve[2] == pytest.approx(100 * (1 + .5 * .04 * 3 / 365.25))


def test_coupled_matches_topic_one():
    pairs = [(str(i), [.08 * math.sin(i/3), .12 * math.cos(i/4)]) for i in range(180)]
    kw = dict(runs=120, seed=20261213, block_days=30, horizon_days=365)
    expected = cert.frontier.coupled_multi_bootstrap(pairs, ["us", "cr"], [.65, .35], **kw)
    actual = cert.coupled(pairs, **kw)
    for key in ("med_cagr_pct", "p50_dd_pct", "p95_dd_pct", "p99_dd_pct",
                "us_trip_35_pct", "cr_trip_40_pct", "any_trip_pct", "avg_rebals_5y"):
        assert round(actual[key], 1 if key == "avg_rebals_5y" else 2) == expected[key]
    assert actual == cert.coupled(pairs, **kw)
    assert actual["avg_rebals_5y"] > 0


@pytest.mark.parametrize("loss,crypto_trip", [(.30, 0.), (.45, 100.)])
def test_paired_crash_counts_union_once_and_recomputes_h1(loss, crypto_trip):
    pairs = [("a", [-.30, -.30]), ("b", [-loss, -loss])]
    out = cert.coupled(pairs, runs=10, seed=0, block_days=2, horizon_days=2)
    assert out["any_trip_count"] == 10
    assert out["us_trip_35_pct"] == 100.
    assert out["cr_trip_40_pct"] == crypto_trip
    assert out["p95_dd_pct"] == pytest.approx(100 * (1 - .7 * (1 - loss * .35)))
    assert out["avg_rebals_5y"] == 0



def test_gate_rejects_even_small_tail_deterioration():
    point = dict(win=20, target_vol=.25, floor_cap=.50, significant=True)
    leg = dict(history=dict(calmar=1.8), bootstrap=dict(med_calmar=1.8, p95_dd_pct=22.,
                                                       p99_dd_pct=25., any_trip_pct=2.))
    row = dict(pool=cert.Q4, period="5.9Y", base=leg,
               main=dict(leg, bootstrap=dict(leg["bootstrap"], p99_dd_pct=25.0001)))
    out = dict(plateau=dict(rows=[point], core=dict(passed=27, total=27)),
               cuts={"cut": dict(shield_max_abs_error=0., equity_max_abs_error=0.)},
               friction=dict(rows=[dict(deadband=.05, bps=20, cases=dict(main=dict(delta_pp=.1)))]),
               joint=dict(rows=[row]))
    assert cert.decision(out)["verdict"] == "No-Go"
    row["main"]["bootstrap"]["p99_dd_pct"] = 25.
    assert cert.decision(out)["verdict"] == "Go"
