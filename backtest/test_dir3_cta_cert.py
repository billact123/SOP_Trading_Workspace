"""方向 3，真实 CSV 回归及按冻结条款编排的 T01–T17 合成对抗测试。"""
from dataclasses import replace
from datetime import datetime, timedelta
import math
from types import SimpleNamespace

import numpy as np
import pytest

if __package__:
    from . import run_dir3_cta_cert as d
else:
    import run_dir3_cta_cert as d

cr, ref, models = d.cr, d.ref, d.CENTERS
A, B = models["3A1_3T"], models["3A2_3T"]
PIT = "PIT_TOP30_27Y"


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
@pytest.mark.parametrize("model", [d.BASE, d.A1_US_150], ids=lambda m: m.code)
def test_us_compat(us, pool, model):
    q = us["QQQUSDT"]
    args = (ref.make_us_pools(us)[pool], q, *cr.build_clean_us_macro(q, us["VIX"]),
            cr.build_clean_spy_r63(us["SPYUSDT"]), d.us_cfg(pool == PIT), ref.US_START[pool], ref.US_END)
    reference = ref.run_us_a1_h1(*args, a1_cap_mult=1.5) if model.a1 else cr.run_clean_us(*args)
    r = d.us_run(us, pool, model)
    exact(reference, r)
    assert d.winner_check(r, r)["loss"] == pytest.approx(0., abs=1e-13)


@pytest.mark.parametrize("oos", [True, False])
def test_crypto_compat(coins, oos):
    k = "oos" if oos else "main"
    baseline = cr.run_clean_crypto(coins["coins_" + k], coins["btc_atrp_" + k],
                                   {} if oos else coins["funding_main"],
                                   d.ms("2018-01-01" if oos else "2021-01-01"),
                                   d.ms("2021-01-01" if oos else "2027-01-01"), d.crypto_cfg(oos))
    for m in (d.BASE, d.A1_US_150, *(m for m in models.values() if not m.affects_crypto)):
        r = d.crypto_run(coins, m, oos=oos)
        exact(baseline, r)
        exact(baseline, r, "_4h_eq")
        assert r["_free_frac"] == baseline["_free_frac"]


def prefix(full, short, cut):
    dates = [ds for ds in full["_dates"] if ds <= cut]
    assert short["_dates"] == dates and 0 < len(dates) < len(full["_dates"])
    assert np.max(np.abs(np.asarray(short["_eq"]) - full["_eq"][:len(dates)])) == 0.0


@pytest.mark.parametrize("cut", ["2012-12-31", "2022-06-30"])
def test_us_physical_cuts(us, cut):
    truncated = cr.load_all_clean_us_data(max_date_inclusive=cut)
    assert max(truncated["QQQUSDT"].by_date) <= cut
    for m in (d.BASE, d.A1_US_150, *models.values(), replace(B, a1=True)):
        # 关闭锁存，确保截点前的晚期交易实际发生。
        cfg = d.us_cfg(True, breaker_dd=0.)
        full = d.us_run(us, PIT, m, cfg=cfg)
        short = d.us_run(truncated, PIT, m, cfg=cfg)
        prefix(full, short, cut)


@pytest.mark.parametrize("cut", ["2023-06-30", "2024-12-31"])
def test_crypto_physical_cuts(coins, cut):
    truncated = ref.load_crypto_bundle(max_date_inclusive=cut)
    assert all(cd.b4h[-1].date_str <= cut for cd in truncated["coins_main"][40].values())
    for m in (d.BASE, *(m for m in models.values() if m.affects_crypto)):
        cfg = d.crypto_cfg(breaker_dd=0.)
        full = d.crypto_run(coins, m, cfg=cfg)
        short = d.crypto_run(truncated, m, cfg=cfg)
        prefix(full, short, cut)
        n = len(short["_times"])
        assert short["_times"] == full["_times"][:n]
        assert np.max(np.abs(np.asarray(short["_4h_eq"]) - full["_4h_eq"][:n])) == 0.0


def test_independent_pit59(us, coins):
    pair = d.independent_59(us, coins)
    for name, pool in (("Q4_59", "Q4_NEW34"), ("PIT_59", PIT)):
        item = pair[name]
        for r in (item["us"], item["crypto"]):
            assert r["_dates"][0].startswith("2021-01")
            assert r["_cfg"].breaker_dd == 0 and not r["_cfg"].dd_throttle and r["trips"] == 0
        q = us["QQQUSDT"]
        fresh = cr.run_clean_us(ref.make_us_pools(us)[pool], q, *cr.build_clean_us_macro(q, us["VIX"]),
                                cr.build_clean_spy_r63(us["SPYUSDT"]), d.us_cfg(pool == PIT, True),
                                "2021-01-01", ref.US_END)
        exact(fresh, item["us"])
        assert item["joint"]["_eq"][0] == 10000. and item["us"]["trades"] > 0
    old = d.us_run(us, PIT)
    assert old["_eq"][old["_dates"].index(pair["PIT_59"]["us"]["_dates"][0])] != pair["PIT_59"]["us"]["_eq"][0]


def position(m=A, eng="A", side=1, tiers=(0,), amount=1000., risk=600., atr=5.):
    book, log = {}, d.Journal()
    o = d.Signal("Z", 0, side, atr, 100 - side * 10, tiers, 1., eng)
    p = d.fill(book, log, o, 100., amount, risk, 10000., 0, 1, m, amount * .0005)
    return p, log


@pytest.mark.parametrize("side", [1, -1])
def test_T01_risk_never_refunds(side):
    p, log = position(B, "DC", side, (0, 1), 4000.)
    d.settle(p, p.tranches[0], 100 + 20 * side, 4, "SL_HIT", d.crypto_cfg(), log)
    assert p.used == 400 and p.states == ["CLOSED", "FILLED", "UNFILLED"]
    assert d.available(p, [0, 1, 2]) == (2,)
    o = d.Signal("Z", 5, side, 5., 100 - side * 10, (2,), 1., "DC", addition=True)
    assert d.size(o, p, 100., 300., 10000., 20., B) == 1000.
    amount = d.size(o, p, 100., 3000., 10000., 20., B)
    d.fill({"Z": p}, log, o, 100., amount, 3000., 50000., 6, 6, B, amount * .0005)
    assert p.used == p.r_star == 600 and not d.available(p, range(3))


def test_T02_reject_retry_gap_cancels_add():
    p, log = position()
    o = d.Signal("Z", 2, 1, 5., 90., (1,), 1., addition=True)
    d.reserve(p, o)
    assert p.states[1] == "PENDING"
    d.release(p, o)
    assert not d.size(o, p, 91., 600., 5000., 50., A)
    assert p.states[1] == "UNFILLED" and p.used == 100.
    d.reserve(p, o)
    d.open_actions(p, 80., 3, d.us_cfg(), log)
    assert not p.tranches and not d.size(o, None, 100., 600., 5000., 50., A)
    assert log.lives[0]["excess_loss"] > 0 and "PENDING" not in log.lives[0]["states"]


@pytest.mark.parametrize("m", [A, B])
def test_T03_one_external_fill_and_caps(m):
    o = d.Signal("Z", 0, 1, 5., 90., (0, 1, 2), 1.)
    amount = d.size(o, None, 100., 600., 5000., 50., m)
    p, log = position(m, tiers=o.tiers, amount=amount)
    assert len(log.orders) == 1 and log.orders[0]["fee"] == 2.5
    assert p.notional == 5000. and len({x.qty for x in p.tranches}) == 1
    assert p.used <= p.r_star
    assert [x.trail_mult for x in p.tranches] == ([2.5, 3.5, 4.] if m == B else [3.5] * 3)


@pytest.mark.parametrize("side", [-1, 1])
def test_T04_merge_or_independent_and_a1(side):
    for m in (A, B):
        p, log = position(m, side=side)
        p.tranches[0].cur_sl = 100.
        o = d.Signal("Z", 4, side, 2., 100 - 3 * side, (1,), 1., addition=True)
        d.fill({"Z": p}, log, o, 100 + side, 1000., 600., 10000., 5, 5, m, .5)
        assert p.entry_i == 1 and p.tranches[0].cur_sl == 100.
        assert p.tranches[1].cur_sl == (100 if m == A else o.sl)
        d.trail_position(p, replace(m, a1=True), 140., 60., 20., 6)
        assert p.tranches[0].cur_sl == 100 + side * (40 - (3.5 if m == A else 2.5) * 7.5)
        assert p.tranches[1].cur_sl == 100 + side * (40 - 3.5 * (7.5 if m == A else 3.))


def test_T05_deadzone_floor_minimum_and_profit():
    p, _ = position(models["3B-1"])
    m = replace(models["3B-1"], theta=1., target=1.8)
    assert d.cut_target(p, m, 110., 10., 10000.) == 9.
    assert d.cut_target(p, replace(m, target=1.80001), 110., 10., 10000.) is None
    assert d.cut_target(p, m, 100., 30., 10000.) is None
    assert d.cut_target(p, m, 110., 100., 10000.) == 2.5
    x, = p.tranches
    assert (x.qty0, x.atr0, x.v0) == (10., 5., 50.)
    x.qty = 2.8
    assert d.cut_target(p, m, 110., 100., 10000.) is None
    p.eng = "DC"
    assert d.cut_target(p, m, 110., 100., 10000.) == 2.5


def test_T06_updated_stop_and_raw_atr():
    p, _ = position(models["3B-2"])
    m = replace(models["3B-2"], a1=True)
    assert d.cut_target(p, m, 140., 20., 10000.) is None
    assert d.cut_target(p, m, 140., 20., 5000.) == pytest.approx(3.5)
    d.trail_position(p, m, 150., 100., 20., 3)
    assert d.cut_target(p, m, 140., 20., 5000.) is None
    assert d.cut_target(p, replace(models["3B-1"], a1=True), 140., 20., 5000.) == 2.5


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("gap", [True, False])
def test_T07_gap_before_cut_before_intrabar(side, gap):
    p, log = position(models["3B-1"], "DC", side)
    p.cut = 4.
    cfg = d.crypto_cfg()
    rates = ([1, 2, 3], [.01, .01, .01])
    cash = d.open_actions(p, 100 - 12 * side if gap else 100, 2, cfg, log, rates)
    if gap:
        assert [e["tag"] for e in log.exits] == ["SL_GAP"]
        assert log.exits[0]["funding"] == side * 20
    else:
        x, = p.tranches
        assert (x.qty, x.notional, x.qty0, x.v0) == (4., 400., 10., 50.)
        cash += d.settle(p, x, x.cur_sl, 3, "SL_HIT", cfg, log, rates)
        assert [e["tag"] for e in log.exits] == ["CUT", "SL_HIT"]
        assert sum(e["funding"] for e in log.exits) == side * 24
    assert not p.tranches and cash == p.net


def test_T08_multicut_financing_identity():
    p, log = position(models["3B-2"], "DC", -1)
    rates = ([1, 2, 3], [.001, -.002, .004])
    for i, target in enumerate((7., 3., 0.), 1):
        d.settle(p, p.tranches[0], 100 - i, i, "CUT" if target else "SL_HIT",
                 d.crypto_cfg(extra_all_exit_slip=.001), log, rates, target)
    gross = sum(e["gross"] for e in log.exits)
    fees = (1000 + sum(e["ex"] * e["qty"] for e in log.exits)) * .0005
    assert sum(e["fees"] for e in log.exits) == pytest.approx(fees)
    assert p.net == pytest.approx(gross - fees + 1000 * .001 - 700 * .002 + 300 * .004)
    assert d.funding(None, 0, d.H4 * 4, -1, 1000., .0001) == -.2


def synthetic_coin(sym="Z", side=1):
    t0 = d.ms("2024-01-02")  # 第 40 根落在周一
    bars = []
    for i in range(45):
        t = t0 + i * d.H4
        close = 100. if i < 40 else 110. if side == 1 else 90.
        bars.append(cr.CrBar4H(t, t + d.H4 - 1, close, close + 1, close - 1, close,
                               100., 20240102 + i // 6, f"2024-01-{2+i//6:02d}", i // 6 in (4, 5)))
    cd = cr.CleanCoinData(sym, bars, cr.agg_utc_1d(bars))
    cd.day_ready = [True] * 45
    cd.day_bull = [side == 1] * 45
    cd.day_bear = [side == -1] * 45
    cd.e200 = [100.] * 45
    cd.vol_sma20 = [50.] * 45
    cd.atr14 = [2.] * 45
    cd.rs63 = [0.] * 45
    return cd


def synthetic_run(cds, m):
    return d.crypto_run({"coins_main": {40: {c.sym: c for c in cds}},
                         "btc_atrp_main": {}, "funding_main": {}}, m)


@pytest.mark.parametrize("side", [-1, 1])
def test_T09_no_future_open_missing_bar_and_ordering(side):
    c = synthetic_coin(side=side)
    x = c.b4h[41]
    c.b4h[41] = object()  # 信号计算访问下一根任何字段都会报错
    o = d.crypto_signal(c, 40, None, B, d.crypto_cfg(), {})
    assert o.tiers == (0, 1) and o.d == side
    c.b4h[41] = x
    del c.idx4h[x.open_ms]
    assert not synthetic_run([c], B)["_journal"].orders
    cds = [synthetic_coin(s, side) for s in "DCBA"]
    for cd in cds:
        cd.b4h[41].low, cd.b4h[41].high = 80., 120.
    r = synthetic_run(cds, B)
    assert [v["sym"] for v in r["_journal"].orders] == list("ABC")
    assert all(v["amount"] <= 7140. for v in r["_journal"].orders)
    assert len(r["_trade_log"]) == 3
    assert all(v["end"] == x.close_ms for v in r["_trade_log"])


def test_T10_v6_priority_and_isolation(monkeypatch):
    c = synthetic_coin()
    monkeypatch.setattr(d, "v6_direction", lambda cd, i, x, atr: int(i == 40))
    c.atr14[41] = 25.
    c.b4h[41].close = 113.
    c.b4h[42].high = 120.
    for m in (d.BASE, A, B, models["3B-1"], models["3B-2"]):
        r = synthetic_run([c], m)
        e, = r["_journal"].exits
        assert e["tag"] == "TP" and e["eng"] == "V6" and e["ex"] == 114.6
        assert r["_journal"].orders[0]["tiers"] == (0,)


def test_T11_hysteresis_and_boundary():
    m = models["3C-1"]
    step = lambda c, e, b: d.macro_step(m, c, e, 100., None, b)
    assert step(99., 99., None) == (-1, 0., True)
    assert step(98.5, 99., False) == (1, .5, False)
    assert step(98.49, 99., False)[2]
    assert step(100., 99., True)[2]
    assert not step(101.51, 99., True)[2]
    assert not step(98., 100., True)[2]
    m = replace(m, band=0.)
    assert step(99.99, 99., False)[2]
    assert step(100., 99., True)[2] and not step(100.01, 99., True)[2]


@pytest.mark.parametrize("c,e,v,expected", [
    (80, 90, 28, (-1, 0.)), (80, 90, None, (1, .25)), (80, 90, 27, (1, .25)),
    (95, 90, 27, (1, .5)), (110, 105, 28, (2, .75)), (110, 105, 27, (2, 1.))])
def test_T12_five_scores(c, e, v, expected):
    assert d.macro_step(models["3C-2"], c, e, 100, v, None)[:2] == expected


def test_T13_adjacent_returns_and_neutral():
    a = np.arange(1., 62.)
    b = a.copy()
    assert d.pair_corr(a, b) == pytest.approx(1.)
    assert d.pair_corr(a[:30], b[:30]) == .5
    assert d.pair_corr(a[:31], b[:31]) == pytest.approx(1.)
    b[1:32:2] = np.nan  # 16 个内部缺失，破坏 32 个相邻区间
    assert d.pair_corr(a, b) == .50
    b[31] = 32.
    assert d.pair_corr(a, b) == pytest.approx(1.)
    assert d.pair_corr(a, np.ones(61)) == .50
    assert d.pair_corr([999.] + list(a), [1.] + list(a)) == pytest.approx(1.)
    b = a ** 2
    assert d.pair_corr(a, b) == pytest.approx(np.corrcoef(np.diff(a)/a[:-1], np.diff(b)/b[:-1])[0, 1])


def test_T14_no_self_no_qqq_no_duplicate():
    dates = list(range(61))
    def asset(sign):
        return SimpleNamespace(by_date={i: i for i in dates},
                               close=np.cumprod(1 + sign * np.sin(dates) * .01))
    by = {"Z": asset(1), "X": asset(1), "Y": asset(-1)}
    m = models["3D-1"]
    assert d.corr_scale(m, "Z", ["Z", "QQQUSDT"], by, dates) == 1.
    held = ["Z", "X", "X", "X", "Y", "QQQUSDT"]
    assert d.corr_scale(m, "Z", held, by, dates) == 1.
    assert d.corr_scale(replace(m, agg="max_corr"), "Z", held, by, dates) == .60
    assert d.sector_scale(m, .60, .8) == .80
    assert d.sector_scale(models["3D-2"], .60, .60) * .35 == .175


def test_T15_winner_window_marked_loss_and_miss():
    a, b = d.Journal(), d.Journal()
    for i in range(21):
        a.lives.append(dict(sym=str(i), eng="DC", d=1, start=2, end=5, net=100-i, equity=1000.))
    b.changes = [(1, "0", 1, "DC", 200., 1000.), (2, "0", 1, "DC", 20., 1000.),
                 (3, "0", 1, "DC", -40., 1000.), (4, "0", -1, "DC", 50., 1000.),
                 (4, "0", 1, "V6", 50., 1000.), (5, "0", 1, "DC", 10., 1000.),
                 (6, "0", 1, "DC", 100., 1000.)]
    r = d.winner_check({"_journal": a}, {"_journal": b})
    assert r["k"] == 2 and r["candidate"] == -.01 and r["loss"] == pytest.approx(1 + 10 / 199)
    assert not d.winner_check({"_journal": d.Journal()}, {"_journal": b})["passed"]
    a.lives[0]["net"] = 0.
    a.lives = a.lives[:1]
    assert not d.winner_check({"_journal": a}, {"_journal": b})["passed"]


def gate_inputs(m):
    good = d.Delta(.30, 0.)
    stress = dict(p_win=.90, p_tie=.10, delta_p99=0., delta_trip=0., runs=5000)
    return dict(joint_q4=good, joint_pit=good, legacy=d.Delta(0., .50),
                oos=d.Delta(0., 0.), crypto_error=0., pit=good, pit59=good,
                friction={k: good for k in d.US_STRESS + d.CR_STRESS},
                winner_losses=[.05], neighbors={n: True for n in d.grid(m.code) if n != m},
                stress={"Q4_59": stress, "PIT_59": stress})


def test_T16_unrounded_gates_center_only():
    assert sum(len(d.grid(k)) for k in models) == 49
    for m in models.values():
        args = gate_inputs(m)
        assert d.redlines(m, **args)["go"]
        for key, value in (("joint_q4", d.Delta(.29999999, 0.)), ("pit", d.Delta(0., -1.)),
                           ("legacy", d.Delta(0., .500001)), ("winner_losses", [math.nan]),
                           ("winner_losses", [.05000001]), ("winner_losses", []),
                           ("friction", {}), ("stress", {})):
            assert not d.redlines(m, **{**args, key: value})["go"]
        if not m.affects_crypto:
            assert not d.redlines(m, **{**args, "crypto_error": 1e-15})["go"]
        neighbors = list(args["neighbors"])
        if neighbors:
            assert not d.redlines(neighbors[0], **args)["go"]
            need = math.ceil(len(neighbors) * 2 / 3)
            for n in [need, need-1]:
                args["neighbors"] = {v: i < n for i, v in enumerate(neighbors)}
                assert d.redlines(m, **args)["go"] == (n == need)
        else:
            assert d.redlines(m, **args)["gates"][5] is None
    args = gate_inputs(B)
    args["stress"]["PIT_59"]["delta_trip"] = 1e-15
    assert not d.redlines(B, **args)["go"]
    args = gate_inputs(B)
    args["friction"]["SL40"] = d.Delta(.2, 0., 1)
    assert not d.redlines(B, **args)["go"]
    args = gate_inputs(B)
    for key in ("joint_q4", "joint_pit", "pit", "pit59"):
        args[key] = d.Delta(-.30, -1.)
    result = d.redlines(B, **args, defensive=True)
    assert result["defensive"] and not result["go"]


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


def test_T17_scalar_vs_vector_all_paths():
    idx = d.block_indices(31)
    assert {0, 1} == set(idx[:, 0])
    assert np.all(np.diff(idx[:, :30]) == 1)
    assert np.array_equal(idx, d.block_indices(31))
    with pytest.raises(ValueError):
        d.block_indices(29)
    returns = np.random.default_rng(78).normal(.002, .06, (31, 2))
    paths = d.simulate_paths(returns, idx)
    samples = returns.tolist()
    for i, row in enumerate(idx):
        truth = scalar_path(samples, row)
        assert paths["cagr_pct"][i] == pytest.approx(((truth[0] / 10000.) ** (365.25 / 1825) - 1) * 100, abs=1e-12)
        assert tuple(paths[k][i] for k in ("final", "mdd_pct", "us_trip", "cr_trip", "rebals")) == truth
    extreme = np.array([[-.99, -.999], [10., 10.]])
    paths = d.simulate_paths(extreme, np.array([[0, 1]]))
    assert paths["us_trip"][0] and paths["cr_trip"][0] and paths["rebals"][0] == 0
    paired = {"_paired": [(i, .001, 0., -.001, 0.) for i in range(30)]}
    r = d.coupled(paired, paired)
    assert (r["runs"], r["p_win"], r["p_tie"], r["delta_p99"], r["delta_trip"]) == (5000, 0., 1., 0., 0.)


def us_fixture():
    bars = []
    for i in range(206):
        day = (datetime(2020, 1, 1) + timedelta(days=i)).date()
        price = 90. if i < 200 else (100. if i <= 202 else 110.)
        bars.append(dict(date=str(day), year=2020, month=day.month, open=price, close=price,
                         low=price-1, high=price+1, volume=100.))
    bars[170]["high"] = 105.
    bars[150]["high"] = 120.
    bars[201]["low"] = 90.  # 首日免止损
    bars[204]["low"] = 96.  # 补档当天旧仓仍需止损
    for i in (200, 203):
        bars[i].update(open=bars[i]["close"]-1, volume=300.)
    u = cr.build_clean_us_sym("NVDAUSDT", "NVDA", "stock", set(), bars)
    u.atr14 = [3.] * len(bars)
    u.atrpct = [3.] * len(bars)
    data = {u.symbol: u}
    for sym in ("QQQUSDT", "SPYUSDT", "VIX"):
        value = 20. if sym == "VIX" else 100.
        series = [dict(b, open=value, high=value, low=value, close=value) for b in bars]
        data[sym] = cr.build_clean_us_sym(sym, sym, "macro", set(), series)
    data["QQQUSDT"].ema50[199:] = [99.] * 7
    data["QQQUSDT"].ema200[199:] = [98.] * 7
    return data


@pytest.mark.parametrize("m", [A, B])
def test_T04_live_add_does_not_reset_entry_or_use_slot(m):
    data = us_fixture()
    u = data["NVDAUSDT"]
    r = d.us_run(data, m=m, cfg=d.us_cfg(max_slots_a=1, max_per_sector=1))
    a, b = r["_journal"].orders
    assert (a["tiers"], b["tiers"]) == ((0,), (1,))
    assert a["entry_i"] == b["entry_i"] == 201
    assert b["time"] == u.bars[204]["date"] and b["used"] <= a["r_star"]
    exits = r["_journal"].exits
    assert exits[0]["tag"] == "SL_HIT" and exits[0]["time"] == b["time"]
    assert [e["tier"] for e in exits] == ([0, 1] if m == A else [0])
    assert bool(r["_active"]) == (m == B)


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("gap", [True, False])
def test_T07_end_to_end_cut_and_stop(side, gap):
    cd = synthetic_coin(side=side)
    ent = cd.b4h[41].open
    cd.atr14[41] = 6.
    cd.b4h[41].close = ent + side * .5
    b = cd.b4h[42]
    b.open = ent - side * 5 if gap else ent
    b.high, b.low = ent + 8, ent - 8
    r = synthetic_run([cd], models["3B-1"])
    log = r["_journal"]
    assert [e["tag"] for e in log.exits] == (["SL_GAP"] if gap else ["CUT", "SL_HIT"])
    assert log.exits[0]["time"] == b.open_ms
    assert log.exits[-1]["time"] == (b.open_ms if gap else b.close_ms)
    assert r["_eq"][-1] == pytest.approx(10000. + sum(e["net"] for e in log.exits))


def test_T11_signal_day_and_next_open():
    data = us_fixture()
    q = data["QQQUSDT"]
    q.ema50[199:203] = [101., 90., 90., 90.]
    q.ema200[199:203] = [100.] * 4
    q.close[199:203] = [105., 97., 100., 103.]
    q.bars[200]["close"] = 97.
    r = d.us_run(data, m=models["3C-1"])
    assert r["_idle_frac"][200] < .01 and r["_idle_frac"][201] == 1.
    assert r["_idle_frac"][202] == 1. and .49 < r["_idle_frac"][203] < .51
    assert all(o["time"] > q.bars[201]["date"] for o in r["_journal"].orders)


def test_T14_pit_median_strictly_before_signal():
    pool = [SimpleNamespace(symbol=str(i), by_date={"D": 200}, cat="stock",
                            close=[1.] * 201, vol=[float(i)] * 201) for i in range(31)]
    pool[0].vol[200] = 1e12
    pool[0].vol[138:200] = [1e12] * 62
    assert "0" not in d.pit_top30(pool, "D")
    pool[0].vol[137] = 1e12
    assert "0" in d.pit_top30(pool, "D")


def test_T11_neutral_macro_preserves_execution_order(us, monkeypatch):
    monkeypatch.setattr(d, "macro", lambda q, v, m: cr.build_clean_us_macro(q, v))
    baseline = d.us_run(us)
    exact(baseline, d.us_run(us, m=models["3C-2"]))
    monkeypatch.setattr(d, "corr_scale", lambda *args: 1.)
    exact(baseline, d.us_run(us, m=models["3D-2"]))
