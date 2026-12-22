"""Track 1B 验收。正式结果文件不参与测试。"""
from dataclasses import asdict, replace
import json
import math
import subprocess
import sys

import numpy as np
import pytest

if __package__:
    from . import run_track1b_h1_bear_gold as t
else:
    import run_track1b_h1_bear_gold as t

g, d, cr, ref, PIT = t.g, t.d, t.cr, t.ref, t.PIT


@pytest.fixture(scope="module")
def us():
    return cr.load_all_clean_us_data()


@pytest.fixture(scope="module")
def coins():
    return ref.load_crypto_bundle()


def exact(a, b, key="_eq"):
    assert a["_dates"] == b["_dates"] and len(a[key]) == len(b[key]) > 0
    assert np.max(np.abs(np.array(a[key]) - b[key])) == 0.0
    assert (a["trips"], a["trades"]) == (b["trips"], b["trades"])


@pytest.mark.parametrize("pool", ref.US_POOLS)
@pytest.mark.parametrize("model", [t.BASE, t.BASE_A1], ids=lambda m: m.code)
def test_us_compat(us, pool, model):
    q = us["QQQUSDT"]
    args = (ref.make_us_pools(us)[pool], q, *cr.build_clean_us_macro(q, us["VIX"]),
            cr.build_clean_spy_r63(us["SPYUSDT"]), d.us_cfg(pool == PIT), ref.US_START[pool], ref.US_END)
    reference = ref.run_us_a1_h1(*args, a1_cap_mult=1.5) if model.a1_enabled else cr.run_clean_us(*args)
    r = t.us_run(us, pool, model)
    exact(reference, r)
    assert r["_idle_frac"] == reference["_idle_frac"]
    assert d.winner_check(r, r)["loss"] == pytest.approx(0., abs=1e-13)


@pytest.mark.parametrize("oos", [True, False])
def test_crypto_compat(coins, oos):
    k = "oos" if oos else "main"
    baseline = cr.run_clean_crypto(coins["coins_" + k], coins["btc_atrp_" + k],
                                   {} if oos else coins["funding_main"],
                                   d.ms("2018-01-01" if oos else "2021-01-01"),
                                   d.ms("2021-01-01" if oos else "2027-01-01"), d.crypto_cfg(oos))
    for m in (g.BASE, g.BASE_A1):
        r = g.crypto_run(coins, m, oos=oos)
        exact(baseline, r)
        exact(baseline, r, "_4h_eq")
        assert r["_free_frac"] == baseline["_free_frac"]


def prefix(full, short, cut):
    dates = [ds for ds in full["_dates"] if ds <= cut]
    assert short["_dates"] == dates and 0 < len(dates) < len(full["_dates"])
    assert np.max(np.abs(np.asarray(short["_eq"]) - full["_eq"][:len(dates)])) == 0.0


@pytest.mark.parametrize("long", [False, True])
@pytest.mark.parametrize("pool", ["Q4_NEW34", PIT])
@pytest.mark.parametrize("m", [t.BASE, t.BASE_A1], ids=lambda x: x.code)
def test_joint_independent(us, coins, pool, long, m):
    start = "2018-01-01" if long else "2021-01-01"
    q = us["QQQUSDT"]
    c = g.crypto_run(coins)
    if long:
        c = d.splice(g.crypto_run(coins, oos=True), c)
    actual = t.us_run(us, pool, m, start=start, end=c["_dates"][-1])
    args = (ref.make_us_pools(us)[pool], q, *cr.build_clean_us_macro(q, us["VIX"]),
            cr.build_clean_spy_r63(us["SPYUSDT"]), g.us_cfg(pool == PIT), start, c["_dates"][-1])
    u = ref.run_us_a1_h1(*args, a1_cap_mult=1.5) if m.a1_enabled else cr.run_clean_us(*args)
    exact(u, actual)
    assert u["_idle_frac"] == actual["_idle_frac"]
    assert u["_dates"][0].startswith(start[:7])
    assert "2026-12-03" == u["_dates"][-1]
    for apr in (0., .02):
        b = cr.run_clean_joint(u["_dates"], u["_eq"], u["_idle_frac"], c["_dates"], c["_eq"],
                               c["_free_frac"], start, add_yield=bool(apr), fix_lagged_idle_yield=True,
                               us_earn_apr=apr, cr_earn_apr=0.)
        x = g.joint(actual, c, start, apr)
        assert b["_dates"] == x["_dates"] and b["_eq"] == x["_eq"]
        assert b["rebal_count"] == x["rebal_count"]
        assert x["start"] == b["_dates"][0] and x["_eq"][0] == 10000.


CUTS = ("2003-06-30", "2005-06-30", "2012-12-31", "2022-06-30")


@pytest.fixture(scope="module")
def gold():
    assert len(t.hashes()) == 2
    return g.load_defensive_asset_csv(g.OUT / "GOLD_27Y.csv")


def test_order_control(us):
    r = t.us_run(us, PIT, t.BASE_A1_ORDER)
    assert r["order_opens"] == len(r["_dates"]) > 0
    assert r["gold_trades"] == 0 and r["_book"].fills
    assert not any(r["r_us_gold"])
    assert r["min_open_cash"] >= 0


@pytest.fixture(scope="module")
def full_runs(us, gold):
    return {k: t.us_run(us, PIT, m, rows=gold)
            for k, m in t.CENTERS.items()}


@pytest.fixture(scope="module")
def raw_runs(us, gold):
    return {k: t.us_run(us, PIT, m, rows=gold, cfg=d.us_cfg(True, raw=True))
            for k, m in t.CENTERS.items()}


@pytest.mark.parametrize("cut", CUTS)
def test_physical_truncation(cut, full_runs, raw_runs):
    short = cr.load_all_clean_us_data(max_date_inclusive=cut)
    rows = g.load_defensive_asset_csv(g.OUT / "GOLD_27Y.csv", max_date_inclusive=cut)
    assert max(short["QQQUSDT"].by_date) <= cut and max(rows) <= cut
    for k, m in t.CENTERS.items():
        for raw, runs in ((False, full_runs), (True, raw_runs)):
            r = t.us_run(short, PIT, m, rows=rows, cfg=d.us_cfg(True, raw=raw))
            check_prefix(r, runs[k], cut)
            if raw:
                assert r["gold_trades"] > 0


def check_prefix(r, full, cut):
    prefix(full, r, cut)
    n = len(r["_dates"])
    assert r["_book"].history == full["_book"].history[:n]
    assert r["_idle_frac"] == full["_idle_frac"][:n]
    assert r["_book"].fills == [x for x in full["_book"].fills if x[0] <= cut]
    assert r["_journal"].orders == [x for x in full["_journal"].orders if x["time"] <= cut]


def test_poison_close(us, full_runs, gold):
    full = full_runs[t.VOL]
    ds = next(x[0] for x in full["_book"].fills if x[1] == "gold_buy")
    fake = {**gold, ds: (*gold[ds][:3], .01)}
    r = t.us_run(us, PIT, t.CENTERS[t.VOL], rows=fake, end=ds)
    assert r["_book"].fills == [x for x in full["_book"].fills if x[0] <= ds]
    assert r["_book"].history == full["_book"].history[:len(r["_dates"])]
    assert r["_eq"][-1] != full["_eq"][len(r["_dates"]) - 1]


def book(gold, cash, core=0., code=t.TWO, prev=100., cost=.001, fee=.0005, slip=.0005):
    rows = {"a": (90.,) * 4, "b": (prev,) * 4, "c": (100.,) * 4, "e": (110.,) * 4}
    b = t.Book(replace(t.CENTERS[code], length=2), d.us_cfg(fee_side=fee, slip_side=slip), rows, cost)
    b.cash, b.qty, b.core = cash, gold / 100, core / 100
    b.begin("c", 100., 0.)
    return b


def test_bull_switch_and_funding():
    b = book(5000., 5000.)
    b.rebalance(2, 1., 1., 0.)
    assert [x[1] for x in b.fills] == ["regime_bull", "qqq_buy"]
    assert b.cash == pytest.approx(0.) and b.core * 100 > 9984
    b = book(100., 0., 9900., fee=.001, slip=.0015, cost=.0025)
    amount = b.fund(11000.)
    assert [x[1] for x in b.fills] == ["sat_funding", "qqq_sell", "sat_buy"]
    assert b.qty == b.core == 0 and 0 <= b.cash < 1e-9
    assert amount * 1.001 == pytest.approx(100 * .9975 + 9900 * .9985 * .999)


@pytest.mark.parametrize("edge", [15, 22, 35])
@pytest.mark.parametrize("offset", [-.001, 0., .001])
def test_thresholds(edge, offset):
    b = book(100., 9900 - edge * 100 - offset, 0.)
    assert (b.first_trip_date is not None) == (edge == 35 and offset >= 0)
    level = edge + offset / 100
    assert t.h1(b.dd) == (1. if level < 15 else .50 if level < 22 else 0.)
    b.rebalance(-1, 0., 1., 0.)
    if level >= 22:
        assert b.qty == 0
        assert b.fills[0][1] == ("breaker" if level >= 35 else "h1_tier2")


@pytest.mark.parametrize("code", [t.TWO, t.VOL])
@pytest.mark.parametrize("extra", [-.01, 0., .01])
def test_trim_band(code, extra):
    # 目标 25%，当前 30% 左右，一档与波控分别触发。
    free = 8000. if code == t.TWO else 10000.
    current = .30 * free + extra
    b = book(current, free - current, code=code)
    if code == t.VOL:
        b.gold.signal = lambda ds, m: (True, .50)
    b.rebalance(-1, 0., 1., 0.)
    assert bool(b.sells["rebalance_trim"]) == (extra > 0)
    assert b.qty * 100 == pytest.approx(.25 * free if extra > 0 else current)


@pytest.mark.parametrize("extra", [-.01, 0., .01])
def test_buy_band(extra):
    b = book(4500 - extra, 5500 + extra)
    b.rebalance(-1, 0., 1., 0.)
    assert bool(b.gold_trades) == (extra > 0)


@pytest.mark.parametrize("regime,code,prev,reason", [
    (2, t.TWO, 100., "regime_bull"), (1, t.BEAR, 100., "bear_exit"),
    (-1, t.TWO, 90., "ema_exit"), (-1, t.TWO, 80., "ema_exit")])
def test_forced_small_position(regime, code, prev, reason):
    b = book(100., 9900., code=code, prev=prev)
    b.rebalance(regime, .5, 1., 0.)
    assert b.qty == 0 and b.sells[reason] == 1


def test_gaps():
    b = book(100., 9900.)
    assert b.begin("d", 100., 0.) == 10000.
    assert b.gold.price("d", True) == 100.
    b.rebalance(2, 1., 1., 0.)
    assert b.pending == "regime_bull" and b.gold_trades == 0 and b.qty == 1.
    b.begin("e", 100., 0.)
    assert not b.pending and b.qty == 0 and b.fills[-1] == ("e", "regime_bull", -110.)
    b = book(0., 10000.)
    b.begin("d", 100., 0.)
    b.rebalance(-1, 0., 1., 0.)
    assert not b.fills


def test_volatility_and_warmup():
    m = replace(t.CENTERS[t.VOL], length=20)
    close = [100 + (i % 2) * 15 + i for i in range(21)]
    a = t.Gold({i: (x,) * 4 for i, x in enumerate(close)}, m)
    assert a.signal(19, m) == (False, 1.)
    assert a.signal(20, m) == (True, 1.)
    vol = np.std(np.diff(close) / close[:-1], ddof=0) * math.sqrt(252)
    assert a.signal(21, m)[1] == pytest.approx(.15 / vol)


@pytest.mark.parametrize("code", t.CENTERS)
def test_raw_split(us, gold, code):
    r = t.us_run(us, PIT, t.CENTERS[code], rows=gold, start="2021-01-01", cfg=d.us_cfg(True, raw=True))
    assert not r["trips"] and not r["h1_tier1_days"] and not r["h1_tier2_exits"]
    assert any(r["r_us_gold"])
    assert max(abs(a + b - c) for a, b, c in zip(r["r_us_gold"], r["r_us_non_gold"], r["r_us_total"])) < 1e-12
    ds, _, amount = next(x for x in r["_book"].fills if x[1] == "gold_buy")
    i = r["_dates"].index(ds)
    expected = amount * (gold[ds][-1] / gold[ds][0] - 1.001) / r["_eq"][i-1]
    assert r["r_us_gold"][i] == pytest.approx(expected, abs=1e-14)


def test_path_throttles():
    trace = []
    rows = [(-.16, 0., 0.), (-.10, -.04, 0.), (-.50, 1., 0.), (.8, .8, 0.), (.8, .8, 0.)]
    r = t.simulate_paths(rows, np.arange(len(rows))[None, :], trace)
    np.testing.assert_allclose(np.array(trace)[:, :, 0], [
        [1., 1., -.16], [.65, .50, -.085], [.35, 0., -.175], [0., 0., 0.], [0., 0., 0.]])
    assert r["us_trip"][0] and not r["cr_trip"][0]
    idx = d.block_indices(100, runs=12, horizon=100)
    pairs = np.random.default_rng(1).normal(0., .05, (100, 2))
    control = d.simulate_paths(pairs, idx)
    actual = t.simulate_paths(np.insert(pairs, 1, 0., axis=1), idx)
    for k in control:
        np.testing.assert_array_equal(control[k], actual[k])


def synthetic():
    metric = dict(start="2000-01-03", end="2026-12-07", bars=20, cagr_pct=2., maxdd_pct=3., ret_pct=4.,
                  rebal_count=0, trips=0, trades=20, order_opens=20, min_open_cash=0., first_trip_date=None,
                  sell_counts=dict.fromkeys(t.REASONS, 0), h1_tier1_days=0, h1_tier1_entries=0, gold_trades=0,
                  gold_mv_at_trip=0., h1_tier2_exits=0)
    path = dict(p_trip=0., median_cagr=0., p50_mdd=1., p95_mdd=2., p99_mdd=3.,
                final=[10000.] * t.RUNS, runs=t.RUNS)
    win = dict(k=1, windows=[[["X", 1, "A"], "2000", "2001", 1., 1.]], base=1.,
               candidate=1., loss=0., passed=True)

    def case(m):
        legs = dict.fromkeys((*g.POOLS.values(), t.LEGACY), metric)
        return dict(model=asdict(m), legs=legs, max_abs_diff=0., gold_trades=0,
                    order_opens=60 if m.use_t1b_order else 0,
                    joint={f"{rate}_{k}": metric for rate in t.RATES for k in (*g.SHORT, *g.LONG)},
                    paths=dict.fromkeys(g.SHORT, path), native=dict.fromkeys(g.POOLS, dict(metric, start="2005-01-03")),
                    winners=dict.fromkeys(g.POOLS, win),
                    friction={f"{p}_{f}": metric for p in g.POOLS for f in ("5+15", "10+10", "GOLD_10+15")},
                    crisis={k: dict.fromkeys(legs, dict(metric, start=a, end=b))
                            for k, (a, b) in ref.US_CRISIS_WINDOWS.items()})

    return t.finalize(dict(meta=t.metadata(t.SAMPLE_DAYS), baselines={k: case(m) for k, m in t.BASELINES.items()},
                           centers={k: case(m) for k, m in t.CENTERS.items()},
                           plateau=[dict(model=asdict(n), joint={"pure_" + k: metric for k in g.SHORT})
                                    for m in t.CENTERS.values() for n in t.grid(m) if n != m]))


@pytest.fixture(scope="module")
def example():
    return json.dumps(synthetic())


@pytest.mark.parametrize("fault", ["ok", "base", "wins", "trips", "missing", "duplicate", "go",
                                   "empty", "nan", "order", "votes", "delta", "field", "sha"])
def test_verify(tmp_path, example, fault):
    data = json.loads(example)
    v, center = data["verdicts"][t.TWO], data["centers"][t.TWO]
    if fault == "base":
        del data["baselines"]["BASE"]
    elif fault == "wins":
        v["vs"]["BASE_A1"]["stress"]["Q4_59"]["p_win"] = .99
    elif fault == "trips":
        center["native"]["PIT"]["trips"] = 1
    elif fault == "missing":
        data["plateau"].pop()
    elif fault == "duplicate":
        data["plateau"][1] = data["plateau"][0]
    elif fault == "go":
        v["final_go"] = True
    elif fault == "empty":
        center["paths"]["PIT_59"]["final"] = []
    elif fault == "nan":
        center["legs"][PIT]["cagr_pct"] = math.nan
    elif fault == "order":
        data["baselines"]["BASE_A1_ORDER"]["gold_trades"] = 1
    elif fault == "votes":
        v["defense"]["votes"] = 15
    elif fault == "delta":
        v["vs"]["BASE_A1_ORDER"]["joint"]["idle2_PIT_89"]["mdd"] = -.5
    elif fault == "field":
        del center["friction"]["Q4_5+15"]
    elif fault == "sha":
        data["meta"]["sha256"]["raw_GLD.csv"] = "bad"
    if fault != "nan":
        data["checksum"] = t.fingerprint(data)  # 即使重签摘要也必须被独立重算拒绝。
    path = tmp_path / "sample.json"
    path.write_text(json.dumps(data), encoding="utf8")
    before = path.read_bytes()
    p = subprocess.run([sys.executable, t.__file__, "--verify", "--input", str(path)], capture_output=True)
    assert (p.returncode == 0) == (fault == "ok"), p.stderr
    assert path.read_bytes() == before


@pytest.mark.parametrize("defensive", [False, True])
@pytest.mark.parametrize("code", t.CENTERS)
def test_promotion_is_conjunctive(example, defensive, code):
    data = json.loads(example)
    m = t.CENTERS[code]
    v = data["verdicts"][code]
    vs = v["vs"]
    row = data["centers"][code]
    for base in ("BASE_A1", "BASE_A1_ORDER"):
        for group in ("joint", "legs", "native", "friction"):
            for x in vs[base][group].values():
                x.update(cagr=.30, mdd=-1.)
        for x in vs[base]["stress"].values():
            x.update(p_win=.85, delta_p50=-.5, delta_p95=-.5, delta_p99=-.5, delta_median=-.30)
    needed, total = (8, 11) if code == t.VOL else (10, 15)
    neighbors = [{k: dict(cagr=.1 if i < needed else 0., mdd=-.1 if i < needed else 0.)
                  for k in g.SHORT} for i in range(total)]
    assert t.track(m, row, vs, neighbors, defensive)["go"]
    key = "mdd" if defensive else "cagr"
    neighbors[0]["PIT_59"][key] = 0.
    assert not t.track(m, row, vs, neighbors, defensive)["gates"][5]
    neighbors[0]["PIT_59"][key] = -.1 if defensive else .1
    vs["BASE_A1_ORDER"]["joint"]["idle2_PIT_89"][key] = 0.
    result = t.track(m, row, vs, neighbors, defensive)
    assert all(result["gates"]) and not result["go"]
    vs["BASE_A1"]["native"]["Q4"]["trips"] = 1
    assert not t.track(m, row, vs, neighbors, defensive)["gates"][3]
