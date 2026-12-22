"""阶段一对抗测试。真实防御行情完整性单独验收，合成行情仅用于机制验证。"""
from dataclasses import replace
import hashlib
from io import BytesIO
import json
import math
import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

if __package__:
    from . import run_growth_frontier_cert as g, fetch_defensive_metals_27y as fetch
else:
    import run_growth_frontier_cert as g
    import fetch_defensive_metals_27y as fetch

cr, ref, d = g.cr, g.ref, g.d
PIT = "PIT_TOP30_27Y"
C = g.CENTERS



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
@pytest.mark.parametrize("model", [g.BASE, g.BASE_A1], ids=lambda m: m.code)
def test_us_compat(us, pool, model):
    q = us["QQQUSDT"]
    args = (ref.make_us_pools(us)[pool], q, *cr.build_clean_us_macro(q, us["VIX"]),
            cr.build_clean_spy_r63(us["SPYUSDT"]), d.us_cfg(pool == PIT), ref.US_START[pool], ref.US_END)
    reference = ref.run_us_a1_h1(*args, a1_cap_mult=1.5) if model.a1 else cr.run_clean_us(*args)
    r = g.us_run(us, pool, model)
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
    for m in (g.BASE, g.BASE_A1, replace(C[g.M3], tp=1.15), C[g.F1]):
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
@pytest.mark.parametrize("m", [g.BASE, g.BASE_A1], ids=lambda x: x.code)
def test_joint_independent(us, coins, pool, long, m):
    a = g.account(us, coins, pool, m, long=long)
    start = "2018-01-01" if long else "2021-01-01"
    q = us["QQQUSDT"]
    c = a["crypto"]
    args = (ref.make_us_pools(us)[pool], q, *cr.build_clean_us_macro(q, us["VIX"]),
            cr.build_clean_spy_r63(us["SPYUSDT"]), g.us_cfg(pool == PIT), start, c["_dates"][-1])
    u = ref.run_us_a1_h1(*args, a1_cap_mult=1.5) if m.a1 else cr.run_clean_us(*args)
    exact(u, a["us"])
    assert u["_idle_frac"] == a["us"]["_idle_frac"]
    assert u["_dates"][0].startswith(start[:7])
    assert a["joint"]["end"] == "2026-12-03" == u["_dates"][-1]
    for apr in (0., .02, .04):
        b = cr.run_clean_joint(u["_dates"], u["_eq"], u["_idle_frac"], c["_dates"], c["_eq"],
                               c["_free_frac"], start, add_yield=bool(apr), fix_lagged_idle_yield=True,
                               us_earn_apr=apr, cr_earn_apr=0.)
        x = g.joint(a["us"], c, start, apr) if apr else a["joint"]
        assert b["_dates"] == x["_dates"] and b["_eq"] == x["_eq"]
        assert b["rebal_count"] == x["rebal_count"]
        assert x["start"] == b["_dates"][0] and x["_eq"][0] == 10000.


CUTS = ("2003-06-30", "2005-06-30", "2012-12-31", "2022-06-30")


def synthetic_assets(data):
    # 取物理截断后的交易日生成独立测试路径。上市价刻意与期货相差几个数量级。
    dates = [s for s in data["QQQUSDT"].by_date if s >= "2000-01-01"]

    def series(scale, start):
        return {ds: (scale * (100 + i * .02 + math.sin(i / 19)),) * 4
                for i, ds in enumerate(dates) if ds >= start}

    return {g.GOLD: fetch.stitch(series(3, "2000"), series(70, "2004-11-18")),
            g.SILVER: fetch.stitch(series(1, "2000"), series(.01, "2006-04-28"))}


@pytest.mark.parametrize("cut", CUTS)
def test_us_physical_cuts(us, cut):
    short = cr.load_all_clean_us_data(max_date_inclusive=cut)
    assert max(short["QQQUSDT"].by_date) <= cut
    a, b = synthetic_assets(us), synthetic_assets(short)
    for sym in a:
        assert b[sym] == {k: v for k, v in a[sym].items() if k <= cut}
    cfg = g.us_cfg(True, breaker_dd=0.)
    for code in (*g.T1, *g.FISH):
        m = g.paired(C[code], g.BASE_A1)
        full = g.us_run(us, PIT, m, cfg=cfg, assets=a)
        part = g.us_run(short, PIT, m, cfg=cfg, assets=b)
        prefix(full, part, cut)
        if m.sweep:
            assert part["_sweep"].fills == [x for x in full["_sweep"].fills if x[0] <= cut]
            assert part["_sweep"].fills


@pytest.mark.parametrize("cut", ["2023-06-30", "2024-12-31"])
def test_crypto_physical_cuts(coins, cut):
    short = ref.load_crypto_bundle(max_date_inclusive=cut)
    assert all(cd.b4h[-1].date_str <= cut for cd in short["coins_main"][40].values())
    for code in (*g.FISH, *g.T3):
        m = replace(C[code], side="cr_only")
        cfg = g.crypto_cfg(breaker_dd=0.)
        full = g.crypto_run(coins, m, cfg=cfg)
        part = g.crypto_run(short, m, cfg=cfg)
        prefix(full, part, cut)
        n = len(part["_times"])
        assert part["_times"] == full["_times"][:n]
        assert part["_4h_eq"] == full["_4h_eq"][:n]


def test_downloaded_sources(us):
    meta_path = fetch.OUT / "metadata.json"
    if not meta_path.exists():
        pytest.skip("缺少真实防御行情，抓取验收未完成")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    for section, prefix_ in (("assets", ""), ("raw", "raw_")):
        for name, row in meta[section].items():
            file = fetch.OUT / (prefix_ + name + ".csv")
            assert hashlib.sha256(file.read_bytes()).hexdigest() == row["sha256"]
            rows = fetch.load_defensive_asset_csv(file)
            assert (min(rows), max(rows), len(rows)) == (row["start"], row["end"], row["rows"])
    cfg = g.us_cfg(True, breaker_dd=0.)
    m = C[g.T1[1]]
    full = g.us_run(us, PIT, m, cfg=cfg)
    for cut in CUTS:
        assets = {}
        for name, (future, etf) in fetch.SOURCES.items():
            def raw(s):
                return fetch.load_defensive_asset_csv(fetch.OUT / f"raw_{s}.csv", cut) if s else {}
            assets[name] = fetch.stitch(raw(future), raw(etf))
            assert assets[name] == fetch.load_defensive_asset_csv(fetch.OUT / f"{name}.csv", cut)
        short = cr.load_all_clean_us_data(max_date_inclusive=cut)
        prefix(full, g.us_run(short, PIT, m, assets=assets, cfg=cfg), cut)


def test_forward_switch_and_missing_bars():
    future = {"a": (8, 12, 7, 10), "b": (11, 13, 9, 12), "c": (1000,) * 4}
    etf = {"b": (500,) * 4, "c": (550, 610, 500, 600)}
    rows = fetch.stitch(future, etf)
    assert rows["a"] == (80., 120., 70., 100.)
    assert rows["b"] == pytest.approx((110, 130, 90, 120))
    assert rows["c"] == pytest.approx((132, 146.4, 120, 144))
    assert fetch.stitch({"a": future["a"]}, {})["a"] == rows["a"]
    with pytest.raises(ValueError):
        fetch.stitch({"a": future["a"]}, etf)
    s = g.Sweep(C[g.T1[0]], {g.GOLD: rows})
    s.qty[g.GOLD] = 1.
    assert s.value("bb") == s.value("b", True) == 120.
    assert s.raise_cash("bb", 0., 50., "卫星") == 0.
    assert s.trade("bb", g.GOLD, 10., 100., "调仓") == 100. and not s.fills


def rising(rate=1., n=120):
    return {f"{i:03}": (100. + i * rate,) * 4 for i in range(n)}


@pytest.mark.parametrize("cost", [.001, .0025])
def test_cash_deadband_priority_and_liquidation(cost):
    s = g.Sweep(C[g.T1[0]], {g.GOLD: rising()}, cost)
    t = "110"
    cash = s.rebalance(t, 100., 1000., 300., 150., 1, .5, False)
    assert 0 <= cash < 1e-12
    assert s.value(t) == pytest.approx(100 / (1 + cost))
    assert s.value(t) + s.fills[-1][3] + cash == pytest.approx(100.)
    # 目标 112.5，差额不足账户 5%，不动。卫星腾资穿透死区。
    assert s.rebalance(t, 25., 1000., 300., 150., 1, .5, False) == 25.
    assert len(s.fills) == 1
    cash = s.raise_cash(t, cash, 70., "卫星")
    assert cash == pytest.approx(70.)
    assert 0 < s.value(t) < 50
    # 强牛 H1 下仍留有一半空间，目标必须清零。
    cash = s.rebalance(t, cash, 1000., 1000., 500., 2, 1., False)
    assert s.value(t) == 0 and cash + sum(x[3] for x in s.fills) == pytest.approx(100.)
    s.rebalance(t, 1000., 1000., 300., 220., 1, .5, False)
    assert s.value(t) == pytest.approx(80.)
    s.rebalance(t, 0., 1000., 1000., 0., -1, 0., True)
    assert s.value(t) == 0.


def test_metal_caps_sell_first_and_bear_only():
    rows = {g.GOLD: rising(), g.SILVER: rising(2.)}
    s = g.Sweep(C[g.T1[2]], rows)
    t = "110"
    assert g.weights(s.assets, t, 1, s.m) == pytest.approx({g.GOLD: .5, g.SILVER: .5})
    s.qty[g.GOLD] = 1000. / 210
    s.rebalance(t, 0., 1000., 1000., 0., -1, 0., False)
    assert [x[2] for x in s.fills] == pytest.approx([-625., 375.])
    s = g.Sweep(C[g.T1[3]], {**rows, g.GOLD: rising(-.1)})
    assert not g.weights(s.assets, t, 1, s.m)
    assert g.weights(s.assets, t, -1, s.m) == {g.SILVER: .35}
    assert g.weights(s.assets, t, 1, C[g.T1[2]]) == {g.SILVER: .5}


def test_sweep_conservation_on_real_calendar(us):
    r = g.us_run(us, PIT, C[g.T1[1]], assets=synthetic_assets(us), cfg=g.us_cfg(True, breaker_dd=0.))
    sweep = r["_sweep"]
    assert any(row[-1] == "卫星" for row in sweep.fills)
    for ds, cash, core, sat, defense, regime, latched in sweep.history:
        assert min(cash, core, sat, defense) >= 0
        if regime == 2 or latched:
            assert defense == 0.
    assert all(0 <= x <= 1 for x in r["_idle_frac"])


def position(eng, side, m, sig_close=80.):
    o = d.Signal("X", 0, side, 5., 100 - side * 10, (0,), 1., eng)
    return g.enter({}, d.Journal(), o, 100., 1000., 100., 10000., 1, 1, .5, sig_close, m)


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("code", g.FISH)
def test_trail_mirror_and_v6_isolation(side, code):
    m = replace(C[code], side="both")
    p = position("DC", side, m)
    x = p.tranches[0]
    close = 100 + side * 40
    peak = 100 + side * 55
    args = (max(100, peak), min(100, peak), close, 15., 100., 1)
    g.trail(p, m, *args)
    dist = 3.5 * 1.5 * 5 / 80 * close if code == g.F1 else 2.5 * 15
    assert x.cur_sl == pytest.approx(peak - side * dist)
    assert x.entry_atrp == 5 / 80 and x.risk_dist == 10
    v = position("V6", side, m)
    g.trail(v, m, *args)
    assert v.tranches[0].cur_sl == 100 - side * 10
    assert v.tranches[0].tp == 100 + side * 11.5


def test_us_entry_bar_and_pairing():
    for code in g.FISH:
        m = g.paired(C[code], g.BASE_A1)
        assert m.a1 == (code != g.F1)
        assert g.paired(replace(m, side="cr_only"), g.BASE_A1).a1
        p = position("A", 1, m)
        g.trail(p, m, 180., 60., 160., 20., 100., 1)
        x = p.tranches[0]
        assert x.cur_sl == 90. and x.peak == 100.
        g.trail(p, m, 180., 60., 160., 20., 100., 2)
        assert x.cur_sl == 180 - (3.5 * 15 if code == g.F1 else 2.5 * 7.5)


def test_sui_partial_day_and_valid_masks(coins):
    features = g.daily_features(coins["coins_main"][40])
    start = d.ms("2023-05-04") // 86400000
    sym = "SUIUSDT"
    assert sym not in features[start]
    assert features[start+33][sym].trend is None
    assert features[start+34][sym].trend in (-1, 1)
    assert features[start+63][sym].rs is None
    assert math.isfinite(features[start+64][sym].rs)
    assert g.risk_weight(C[g.M2], sym, 1, features[start+63]) == 1.


def test_tilt_bounds_ties_and_breadth():
    snap = {s: g.Daily(1, 0.) for s in "ABCDEF"}
    assert [g.risk_weight(C[g.M2], s, -1, snap) for s in snap] == [1.2, 1.2, 1., 1., .8, .8]
    snap["A"] = g.Daily(-1, .9)
    assert g.risk_weight(C[g.M2], "A", -1, snap) == .8
    assert g.risk_weight(C[g.M2], "A", -1, {"A": snap["A"], "B": snap["B"]}) == 1.
    assert g.risk_weight(C[g.M4], "A", 1, snap) == 1.1
    assert g.risk_weight(C[g.M4], "A", -1, snap) == .7
    assert g.risk_weight(C[g.M4], "A", -1, {"A": g.Daily()}) == 1.
    snap["BTCUSDT"] = g.Daily(-1)
    assert g.risk_weight(C[g.M1], "BTCUSDT", 1, snap) == 1.
    assert g.risk_weight(C[g.M1], "A", -1, snap) == 1.1
    assert g.risk_weight(C[g.M1], "A", 1, snap) == .7
    for scale in g.FIXED_SCALES:
        assert g.risk_weight(replace(C[g.M1], fixed=scale), "A", 1, snap) == scale


def test_risk_attribution_and_tp_control(coins):
    r = g.crypto_run(coins, replace(C[g.M1], hi=1., lo=0.))
    assert r["zero_weight"] > 0 and r["avg_risk_mult_filled"] == 1.
    assert r["avg_risk_mult_theory"] == 1 - r["zero_weight"] / r["signals"]
    for o in r["_journal"].orders:
        assert o["amount"] <= .714 * o["equity"]
        assert o["total_notional"] <= 3. * o["equity"]
    base = g.crypto_run(coins)
    control = g.crypto_run(coins, replace(C[g.M3], tp=1.15))
    assert base["_trade_log"] == control["_trade_log"]
    assert base["_journal"].orders == control["_journal"].orders
    assert base["_journal"].exits == control["_journal"].exits


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("immediate", [True, False])
def test_old_stop_before_new_and_gap(monkeypatch, side, immediate):
    t = d.ms("2024-01-01")
    times = [t + i*d.H4 for i in range(3)]
    bars = [SimpleNamespace(open_ms=v, close_ms=v + d.H4 - 1, open=100., high=100.,
                            low=100., close=100.) for v in times]
    if side == 1:
        bars[1].high, bars[1].low = 155., 89. if immediate else 99.
    else:
        bars[1].low, bars[1].high = 45., 111. if immediate else 101.
    cd = SimpleNamespace(b4h=bars, idx4h=dict(zip(times, range(3))), atr14=[5.] * 3)
    bundle = {"coins_main": {40: {"X": cd}}, "btc_atrp_main": {}, "funding_main": {}}
    order = d.Signal("X", t, side, 5., 100 - side * 10, (0,), 1., "DC")
    monkeypatch.setattr(d, "crypto_signal", lambda *args: order if args[1] == 0 else None)
    r = g.crypto_run(bundle, replace(C[g.F2], side="cr_only"))
    ex, = r["_journal"].exits
    assert ex["tag"] == ("SL_HIT" if immediate else "SL_GAP")
    assert ex["time"] == bars[1 if immediate else 2].close_ms
    del cd.idx4h[times[1]]
    assert not g.crypto_run(bundle)["_journal"].orders


def inputs(m):
    good = g.Delta(.3, -1.)
    stress = dict(runs=5000, p_win=.85, delta_p99=-.5, delta_trip=0.,
                  delta_p50=-.5, delta_p95=-.5, delta_median=-.3)
    return dict(joints=dict.fromkeys(g.SHORT + g.LONG, good),
                yield2=dict.fromkeys(g.SHORT + g.LONG, good),
                legs=dict.fromkeys(("LEGACY_27Y", "OOS6", PIT, "CORE6"), good),
                unchanged={"us": 0., "crypto": 0.},
                friction=dict.fromkeys(d.US_STRESS + d.CR_STRESS + g.METAL_STRESS, good),
                winners=[.05], neighbors={n: dict.fromkeys(g.SHORT, good) for n in g.grid(m) if n != m},
                stress={k: stress.copy() for k in g.SHORT})


def test_grids_and_raw_thresholds():
    assert len(g.CENTERS) == 11 and len(set(g.EXPERIMENTS)) == 17
    for exp in g.EXPERIMENTS:
        m = g.paired(exp, g.BASE_A1)
        assert len(set(g.grid(m))) == {g.F1: 4, g.F3: 8, g.M1: 5, g.M2: 3,
                                       g.M3: 5, g.M4: 4}.get(m.code, 12)
        assert m in g.grid(m)
        args = inputs(m)
        for defense in (False, True):
            assert g.redlines(m, **args, defensive=defense)["go"]
        for key, bad in (("winners", []), ("winners", [math.inf]), ("winners", [.05000001]),
                         ("friction", {}), ("neighbors", {}), ("stress", {}), ("legs", {})):
            assert not g.redlines(m, **{**args, key: bad})["go"]
        args["joints"]["Q4_59"] = g.Delta(.2999999999, -1.)
        assert not g.redlines(m, **args)["go"]
        assert g.redlines(m, **args, defensive=True)["go"]
        args["stress"]["PIT_59"]["delta_p95"] = -.49999999999
        assert not g.redlines(m, **args, defensive=True)["go"]
        args = inputs(m)
        args["joints"]["PIT_89"] = g.Delta(math.nan, 0.)
        assert not g.redlines(m, **args)["go"]
        args = inputs(m)
        if m.sweep:
            assert not g.redlines(m, **{**args, "yield2": {}})["go"]
        if m.side != "both":
            assert not g.redlines(m, **{**args, "unchanged": {"us": 1e-15, "crypto": 1e-15}})["go"]
        keys = list(args["neighbors"])
        need = math.ceil(2 * len(keys) / 3)
        for i, n in enumerate(keys):
            args["neighbors"][n]["PIT_59"] = g.Delta(0., 0.)
            assert g.redlines(m, **args)["go"] == (len(keys) - i - 1 >= need)
        args["neighbors"][keys[0]]["PIT_59"] = g.Delta(math.nan, 0.)
        assert not g.redlines(m, **args)["go"]


def scalar_path(returns, row):
    u, c = 6500., 3500.
    nav = [1., 1.]
    pk = [1., 1.]
    trip = [False, False]
    peak, dd, count = 10000., 0., 0
    for i in row:
        factors = []
        for j, (lo, hi, limit) in enumerate(((.15, .22, .35), (.18, .28, .40))):
            draw = (pk[j] - nav[j]) / pk[j]
            scale = .35 if draw >= hi else .65 if draw >= lo else 1.
            f = 1. if trip[j] else max(.01, 1 + float(returns[i][j]) * scale)
            factors.append(f)
            nav[j] *= f
            pk[j] = max(nav[j], pk[j])
            if (pk[j] - nav[j]) / pk[j] >= limit:
                trip[j] = True
        u *= factors[0]
        c *= factors[1]
        total = u + c
        if abs(c / total - .35) >= .08:
            diff = c - total * .35
            amount = min(abs(diff), total * .15)
            if amount >= 10.:
                count += 1
                net = amount - amount * .0005
                if diff > 0:
                    c -= amount
                    u += net
                else:
                    u -= amount
                    c += net
        total = u + c
        peak = max(peak, total)
        dd = max(dd, (peak - total) / peak)
    return total, dd * 100, *trip, count


def test_scalar_vs_vector_all_paths():
    idx = g.block_indices(31, runs=32)
    assert {0, 1} == set(idx[:, 0])
    assert np.all(np.diff(idx[:, :30]) == 1)
    assert np.array_equal(idx, g.block_indices(31, runs=32))
    with pytest.raises(ValueError):
        d.block_indices(29)
    returns = np.random.default_rng(78).normal(.002, .06, (31, 2))
    paths = g.simulate_paths(returns, idx)
    samples = returns.tolist()
    for i, row in enumerate(idx):
        truth = scalar_path(samples, row)
        assert paths["cagr_pct"][i] == pytest.approx(((truth[0] / 10000.) ** (365.25 / 1825) - 1) * 100, abs=1e-12)
        assert tuple(paths[k][i] for k in ("final", "mdd_pct", "us_trip", "cr_trip", "rebals")) == truth
    extreme = np.array([[-.99, -.999], [10., 10.]])
    paths = g.simulate_paths(extreme, np.array([[0, 1]]))
    assert paths["us_trip"][0] and paths["cr_trip"][0] and paths["rebals"][0] == 0


def test_fetch_adjusted_ohlc_and_metadata(monkeypatch, tmp_path):
    def response(req, timeout):
        etf = any(s in req.full_url for s in ("GLD", "SLV"))
        times = [946857600 + i * 86400 for i in range(250)]
        if etf:
            times = times[30:]
        n = len(times)
        q = dict(open=[9.] * n, high=[11.] * n, low=[8.] * n, close=[10.] * n)
        adj = [5.] * 40 + [10.] * (n - 40)
        row = dict(timestamp=times, indicators=dict(quote=[q], adjclose=[dict(adjclose=adj)]))
        return BytesIO(json.dumps(dict(chart=dict(result=[row]))).encode())

    monkeypatch.setattr(fetch, "urlopen", response)
    monkeypatch.setattr(fetch, "OUT", tmp_path)
    fetch.main()
    meta = json.loads((tmp_path / "metadata.json").read_text(encoding="utf-8"))
    assert len(meta["raw"]) == 6 and set(meta["assets"]) == set(fetch.SOURCES)
    for name, item in meta["assets"].items():
        path = tmp_path / (name + ".csv")
        assert item["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        rows = list(fetch.load_defensive_asset_csv(path).values())
        assert rows[0] == pytest.approx((90., 110., 80., 100.))
        assert rows[40 if not item["futures"] else 70] == pytest.approx((180., 220., 160., 200.))
        assert len(rows) == item["rows"] == 250


def test_shared_sampling_rejects_prior_state(us, coins):
    sample = g.account(us, coins, PIT, raw=True)
    sampler = g.Sampling(runs=16)
    paths = sampler.paths(sample)
    other = g.account(us, coins, "Q4_NEW34", raw=True)
    sampler.paths(other)
    comparison = g.compare_paths(paths, sampler.paths(sample))
    assert comparison["p_tie"] == 1. and comparison["runs"] == 16
    assert not g.stress_pass(comparison, False)
    assert all(comparison[k] == 0. for k in ("delta_p50", "delta_p95", "delta_p99",
                                            "delta_trip", "delta_median"))
    sample["us"]["trips"] = 1
    with pytest.raises(ValueError):
        sampler.paths(sample)
    other["joint"]["_paired"].pop()
    with pytest.raises(ValueError):
        sampler.paths(other)


def test_winner_window_missing_order_and_reentry():
    b = d.Journal()
    b.lives = [dict(sym="X", d=1, eng="A", equity=100., start=i, end=i+1, net=float(i))
               for i in range(20)]
    c = d.Journal()
    assert g.winner_check({"_journal": b}, {"_journal": c})["loss"] == 1.
    c.changes = [(19, "X", 1, "A", 10., 100.), (20, "X", 1, "A", 9., 100.),
                 (20, "X", -1, "A", -5., 100.), (21, "X", 1, "A", -5., 100.)]
    r = g.winner_check({"_journal": b}, {"_journal": c})
    assert r["k"] == 1 and r["loss"] == 0.


@pytest.mark.parametrize("gap,trip", [(.65, False), (.40, True)])
def test_open_drawdown_includes_defense_and_idle_excludes_it(monkeypatch, gap, trip):
    dates = [f"2021-01-0{i}" for i in range(4, 8)]
    q = SimpleNamespace(by_date={s: i for i, s in enumerate(dates)},
                        bars=[dict(open=100., close=100., year=2021) for _ in dates])
    data = {"QQQUSDT": q, "VIX": None, "SPYUSDT": None}
    monkeypatch.setattr(ref, "make_us_pools", lambda _: {"Q4_NEW34": []})
    monkeypatch.setattr(cr, "build_clean_spy_r63", lambda _: {})
    reg = dict(zip(dates, (-1, 2, 2, 2)))
    share = dict(zip(dates, (0., 1., 1., 1.)))
    monkeypatch.setattr(cr, "build_clean_us_macro", lambda *_: (reg, share))
    rows = rising()
    rows.update({s: ((220. if i < 2 else 220. * gap),) * 4 for i, s in enumerate(dates)})
    r = g.us_run(data, m=C[g.T1[0]], cfg=g.us_cfg(fee_side=0., slip_side=0.),
                 assets={g.GOLD: rows}, def_cost=0.)
    history = r["_sweep"].history
    assert r["_idle_frac"][1] == pytest.approx(.25)
    assert history[1][4] == pytest.approx(7500.)
    assert r["trips"] == int(trip) and history[2][-1] == trip
    assert history[2][4] == history[3][4] == 0.
    assert r["_eq"][2] == pytest.approx(2500. + 7500. * gap)
    # 未熔断时触发 H1 二档，下一日 QQQ 目标为半仓。锁存后不再开仓。
    target = 0. if trip else r["_eq"][2] * .5
    assert history[3][2] == pytest.approx(target)


def test_git_checkout_csv_fingerprints():
    meta = json.loads((fetch.OUT / "metadata.json").read_text(encoding="utf-8"))
    root = fetch.OUT.parents[2]
    files = {prefix + name + ".csv": entry["sha256"]
             for section, prefix in (("raw", "raw_"), ("assets", ""))
             for name, entry in meta[section].items()}
    assert len(files) == 10
    for name, expected in files.items():
        path = (fetch.OUT / name).relative_to(root).as_posix()
        blob = subprocess.check_output(
            ["git", "-c", "core.autocrlf=true", "cat-file", "--filters", "HEAD:" + path],
            cwd=root)
        assert b"\r" not in blob and blob.endswith(b"\n"), path
        assert hashlib.sha256(blob).hexdigest() == expected, path


@pytest.mark.parametrize("code,cap", [(g.T1[1], .35), (g.T1[2], .5), (g.T1[3], .35)])
def test_silver_cap_overrides_deadband_after_gold_sale(code, cap):
    s = g.Sweep(C[code], {g.GOLD: rising(), g.SILVER: rising(2.)})
    t = "110"
    # 总目标从 2,000 降为 1,000。黄金先卖，白银超额小于账户 5%。
    s.qty[g.GOLD] = 1400 / 210
    s.qty[g.SILVER] = (1000 * cap + 100) / 320
    cash = s.rebalance(t, 100., 4000., 2000., 1000., -1, 0., False)
    assert [x[1] for x in s.fills] == [g.GOLD, g.SILVER]
    assert -200 < s.fills[-1][2] < 0
    silver = s.qty[g.SILVER] * 320
    assert silver / 1000 <= cap and silver / s.value(t) <= cap
    assert silver == pytest.approx(1000 * cap)
    assert cash + s.value(t) + sum(x[3] for x in s.fills) == pytest.approx(1600 + 1000 * cap)


@pytest.mark.parametrize("gold,silver,expected", [(600, 330, 600 * .35 / .65),
                                                   (750, 380, 350), (660, 340, 340)])
def test_silver_dual_denominators_and_normal_deadband(gold, silver, expected):
    s = g.Sweep(C[g.T1[1]], {g.GOLD: rising(), g.SILVER: rising(2.)})
    s.qty.update({g.GOLD: gold / 210, g.SILVER: silver / 320})
    s.rebalance("110", 100., 4000., 2000., 1000., -1, 0., False)
    actual = s.qty[g.SILVER] * 320
    assert actual == pytest.approx(expected)
    assert actual / 1000 <= .35 and actual / s.value("110") <= .35
    if expected == silver:
        assert not s.fills


def test_silver_unavailable_then_only_silver_signal():
    rows = rising(2.)
    del rows["110"]
    s = g.Sweep(C[g.T1[1]], {g.GOLD: rising(-.1), g.SILVER: rows})
    s.qty[g.SILVER] = 1.
    s.rebalance("110", 1000., 2000., 1500., 0., -1, 0., False)
    assert s.qty[g.SILVER] == 1. and not s.fills
    s.rebalance("111", 1000., 2000., 1500., 0., -1, 0., False)
    assert s.qty[g.SILVER] == 0.
    s.rebalance("112", 1000., 2000., 1500., 0., -1, 0., False)
    assert s.value("112") == 0. and len(s.fills) == 1


@pytest.mark.parametrize("fault", ["legs", "delta_legs", "baseline", "winner_base", "winner_candidate",
                                   "delta_trip", "delta_median", "nan", "inf"])
def test_verify_rejects_corruption(fault):
    data = json.loads(g.RESULT.read_text(encoding="utf-8"))
    row = next(iter(data["cases"].values()))["BASE"]
    if fault == "baseline":
        del data["baselines"]["BASE"]["legs"]["OOS6"]
    elif fault in ("legs", "delta_legs"):
        del row[fault]["OOS6"]
    elif fault.startswith("winner_"):
        row["winners"]["CORE6"]["windows"][0][3 if fault == "winner_base" else 4] += .01
    elif fault.startswith("delta_"):
        row["stress"]["Q4_59"][fault] = 12345.
    else:
        row["legs"]["CORE6"]["ret_pct"] = float(fault)
    with pytest.raises(ValueError):
        g.verify_matrix(data)


@pytest.mark.parametrize("cost", [.001, .0025])
def test_silver_cash_limited_sell_then_buy(cost):
    s = g.Sweep(C[g.T1[1]], {g.GOLD: rising(), g.SILVER: rising(2.)}, cost)
    s.qty[g.SILVER] = 300 / 320
    cash = s.rebalance("110", 0., 2000., 2000., 1000., -1, 0., False)
    assert [x[1] for x in s.fills] == [g.SILVER, g.GOLD]
    assert cash >= 0 and cash + s.value("110") + sum(x[3] for x in s.fills) == pytest.approx(300)
    ratio = s.qty[g.SILVER] * 320 / s.value("110")
    assert 0 < ratio <= .35 and ratio == pytest.approx(.35)


def test_silver_actual_open_limits(us, monkeypatch):
    assets = {s: fetch.load_defensive_asset_csv(fetch.OUT / f"{s}.csv") for s in (g.GOLD, g.SILVER)}
    original = g.Sweep.rebalance
    checked = set()

    def audit(book, date, cash, equity, free, qqq, regime, share, latched):
        remaining = original(book, date, cash, equity, free, qqq, regime, share, latched)
        if date in assets[g.SILVER]:
            mv = book.qty[g.SILVER] * assets[g.SILVER][date][0]
            budget = 0. if latched or regime == 2 else free * max(0., 1 - share) * book.m.def_mult
            limit = min(budget, max(0., free - qqq))
            cap = .50 if book.m.code == g.T1[2] else .35
            if mv:
                assert mv / limit <= cap and mv / book.value(date) <= cap
                checked.add((pool, book.m.code))
            if date == "2023-02-03" and book.m.code == g.T1[1] and pool == "Q4_NEW34":
                checked.add(date)
        return remaining

    monkeypatch.setattr(g.Sweep, "rebalance", audit)
    for pool in ("Q4_NEW34", PIT):
        for code in g.T1[1:]:
            g.us_run(us, pool, g.paired(C[code], g.BASE_A1), start="2021-01-01",
                     end="2026-12-03", assets=assets)
    assert len(checked) == 7 and "2023-02-03" in checked
