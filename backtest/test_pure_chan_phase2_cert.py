"""阶段二专项对抗验收。真实行情用于基线和物理截断，构造输入用于边界。"""
import json
import math
from dataclasses import replace
from types import SimpleNamespace

import pytest

if __package__:
    from . import run_pure_chan_phase2_cert as f
else:
    import run_pure_chan_phase2_cert as f

c, d, cr, ref = f.chan, f.d, f.cr, f.ref
C = f.CENTERS


@pytest.fixture(scope="module")
def study():
    return f.Study()


def exact(a, b):
    assert a["_dates"] == b["_dates"] and len(a["_eq"]) == len(b["_eq"]) > 0
    assert max(abs(x-y) for x, y in zip(a["_eq"], b["_eq"])) == 0.
    assert (a["trades"], a["trips"]) == (b["trades"], b["trips"])


@pytest.mark.parametrize("m", f.BASELINES, ids=lambda m: m.code)
@pytest.mark.parametrize("pool", ref.US_POOLS)
def test_us_reference(study, m, pool):
    r = study.leg(pool, m)
    a = study.reference_us(pool, m)
    exact(a, r)
    assert r["_idle_frac"] == a["_idle_frac"]
    assert (r["_dates"][0], r["_dates"][-1]) == f.WINDOWS[pool]
    assert f.winner_check(r, r)["loss"] == pytest.approx(0, abs=1e-13)
    assert not r["interventions"]


@pytest.fixture(scope="module")
def crypto_reference():
    b = ref.load_crypto_bundle()
    out = {}
    for key in ("main", "oos"):
        oos = key == "oos"
        out[key] = cr.run_clean_crypto(
            b["coins_" + key], b["btc_atrp_" + key], {} if oos else b["funding_main"],
            d.ms("2018-01-01" if oos else "2021-01-01"),
            d.ms("2021-01-01" if oos else "2027-01-01"), d.crypto_cfg(oos))
    return out


@pytest.mark.parametrize("m", f.BASELINES, ids=lambda m: m.code)
@pytest.mark.parametrize("key", ["main", "oos"])
def test_crypto_reference(study, crypto_reference, m, key):
    name = f.CORE if key == "main" else f.OOS
    r = study.leg(name, m)
    a = crypto_reference[key]
    exact(a, r)
    assert r["_4h_eq"] == a["_4h_eq"] and r["_free_frac"] == a["_free_frac"]
    assert (r["_dates"][0], r["_dates"][-1]) == f.WINDOWS[name]


@pytest.mark.parametrize("m", f.BASELINES, ids=lambda m: m.code)
@pytest.mark.parametrize("key", f.JOINT_WINDOWS)
def test_joint_independent_reference(study, crypto_reference, m, key):
    label, term = key.split("_")
    start = f.g.TERMS[term]
    u = study.reference_us(f.g.POOLS[label], m, start, f.CR_END)
    main = crypto_reference["main"]
    coin = d.splice(crypto_reference["oos"], main) if term == "89" else main
    a = cr.run_clean_joint(u["_dates"], u["_eq"], u["_idle_frac"],
                           coin["_dates"], coin["_eq"], coin["_free_frac"], start)
    r = study.joint(m, key)
    assert a["_dates"] == r["_dates"] and a["_eq"] == r["_eq"]
    assert a["rebal_count"] == r["rebal_count"]
    assert r["_eq"][0] == 10000 and (r["start"], r["end"]) == f.JOINT_WINDOWS[key]


def prefix(full, part, last, crypto=False):
    axis, nav = ("_times", "_4h_eq") if crypto else ("_dates", "_eq")
    # 加密时间轴、信号与入场使用开盘标签，结构、退出与资金费使用收盘时刻。
    last_open = last - d.H4 + 1 if crypto else last
    times = [t for t in full[axis] if t <= last_open]
    n = len(times)
    assert 0 < n < len(full[axis]) and part[axis] == times
    assert part[nav] == full[nav][:n]
    if crypto:
        daily = {}
        for t, value in zip(times, full[nav]):
            daily[f.datetime.fromtimestamp(t / 1000, f.timezone.utc).date().isoformat()] = value
        assert part["_dates"] == list(daily) and part["_eq"] == list(daily.values())
    else:
        assert part["_idle_frac"] == full["_idle_frac"][:n]
    a, b = full["_journal"], part["_journal"]
    assert b.states == a.states[:n] and len(b.states) == n
    assert b.signals == [o for o in a.signals if o.time <= last_open]
    assert b.orders == [o for o in a.orders if o["time"] <= last_open]
    assert b.core_orders == [o for o in a.core_orders if o[0] <= last_open]
    assert b.changes == [x for x in a.changes if x[0] <= last]
    assert b.extra_changes == [x for x in a.extra_changes if x[0] <= last]
    assert b.exits == [o for o in a.exits if o["time"] <= last]
    assert b.rejected == [x for x in a.rejected if x[0] <= last_open]
    assert b.lives == [o for o in a.lives if o["end"] <= last]
    assert b.filtered == [o for o in a.filtered if o.time <= last_open]
    assert b.orders and b.signals and b.exits
    for sym, frames in full["_frames"].items():
        expected = tuple(x for x in frames if x.snap.bar.timestamp <= last)
        assert part["_frames"].get(sym, ()) == expected


@pytest.mark.parametrize("cut", ["2012-12-31", "2022-06-30"])
def test_us_physical_cut_including_macro_pit(study, cut):
    data = f.load_us(cut)
    assert all(max(u.by_date) <= cut for u in data.values())
    for sym in ("QQQUSDT", "SPYUSDT", "VIX"):
        assert data[sym].bars == [b for b in study.data[sym].bars if b["date"] <= cut]
    for model in f.EXPERIMENTS:
        if not model.us or model.side == "both":
            continue
        m = f.paired(model, f.BASE_A1)
        full, part = (f.us_run(x, f.PIT, m, trace=True) for x in (study.data, data))
        prefix(full, part, cut)
        if m.code in f.MACRO:
            assert part["_macro"] == {k: x for k, x in full["_macro"].items() if k <= cut}
            assert part["_regimes"] == {k: x for k, x in full["_regimes"].items() if k <= cut}
            assert any(state.zs_id and deps for state, _, _, deps in part["_macro"].values())
            assert part["_journal"].core_orders
            assert any(native > effective for _, native, effective, _ in part["_macro"].values())


@pytest.mark.parametrize("cut", ["2023-06-30 23:59", "2024-12-31 23:59", "2024-06-15 12:00"])
def test_crypto_physical_cut_including_btc_and_funding(study, cut):
    limit = d.ms(cut) + (59999 if cut.endswith("23:59") else 0)
    b = f.load_crypto(cut)
    for sym, coin in b["coins_main"][40].items():
        full = study.bundle["coins_main"][40][sym]
        n = len(coin.b4h)
        assert coin.b4h == [x for x in full.b4h if x.close_ms <= limit]
        assert coin.b4h[-1].close_ms <= limit < full.b4h[n].close_ms
        if "12:00" in cut:
            assert coin.b4h[-1].close_ms == limit - 1
            assert coin.b1d[-1].date_str == "2024-06-14"
        for key in ("day_ready", "day_bull", "day_bear", "day_adx14", "rs63"):
            assert getattr(coin, key) == getattr(full, key)[:n]
        assert list(zip(*b["funding_main"][sym])) == [
            x for x in zip(*study.bundle["funding_main"][sym]) if x[0] <= limit]
    for k, v in b["btc_atrp_main"].items():
        assert v == study.bundle["btc_atrp_main"][k] or math.isnan(v) and math.isnan(study.bundle["btc_atrp_main"][k])
    for m in f.EXPERIMENTS:
        if m.side == "cr_only":
            full, part = (f.crypto_run(x, m, trace=True) for x in (study.bundle, b))
            prefix(full, part, limit, True)


def test_registry():
    registry = list(f.matrix())
    assert len({key for key, _, _ in registry}) == len(registry)
    assert len(f.EXPERIMENTS) == 16
    assert sum(role != "control" for _, _, role in registry) == 282
    for m in f.EXPERIMENTS:
        grid = set(f.grid(m))
        assert m in grid and len(grid) == (6 if m.code == f.SELL else 9)
        if m.code in (f.TILT, f.POS, f.FRACTAL):
            assert {x.scale for x in f.controls(m)} == {.75, .85, .95, 1.}
        if m.code in f.STOPS:
            assert [x.control for x in f.controls(m)] == [f.FIXED]


def order(side=1, eng="DC"):
    return f.Order(**vars(native_signal(side, eng)))


def native_signal(side=1, eng="DC"):
    return d.Signal("X", 1, side, 2., 100 - side * 4, (0,), .1, eng)



def frame(side=1, price=100., edge=99.):
    b = c.BarInput(20, 20, price, price+1, price-1, price)
    z = c.Zhongshu(1, edge-4 if side == 1 else edge, edge if side == 1 else edge+4,
                   80, 120, 5, 10, 3, None)
    pure = SimpleNamespace(zhongshu=z, bar=b, three_buy=None)
    return f.Frame(pure, None, None)


@pytest.mark.parametrize("eng,cap", [("A", .0175), ("DC", .0143), ("V6", .0143)])
@pytest.mark.parametrize("throttle", [1., .65, .35])
def test_risk_order_and_caps(eng, cap, throttle):
    o = replace(order(eng=eng), mult=.75)
    eq = 12345.67
    limit = cap * throttle
    for dynamic in (limit * 1.2, limit * 2):
        risk, clipped = f.budget(o, eq, dynamic, throttle, eq * dynamic)
        assert clipped == (dynamic == limit * 2)
        assert risk / eq <= limit
        assert risk == pytest.approx(eq * min(limit, dynamic * .75), rel=1e-15)
        amount = f.size(o, 101.2, risk, 1e9, 20., equity=eq, throttle=throttle)
        assert 0 < (amount / 101.2 * (101.2 - o.sl)) / eq <= limit
    with pytest.raises(ValueError):
        f.budget(replace(o, mult=1.01), eq, limit, throttle, eq * limit)



@pytest.mark.parametrize("side", [1, -1])
def test_stop_precedes_tp_on_crypto_entry(side):
    x = SimpleNamespace(cur_sl=100 - side * 5, tp=100 + side * 5)
    b = c.BarInput(1, 1, 100, 110, 90, 102)
    assert f.exit_price(side, x, b) == ("SL_HIT", x.cur_sl)
    assert f.exit_price(side, x, replace(b, open=100 - side * 6))[0] == "SL_GAP"



@pytest.mark.parametrize("side", [1, -1])
def test_support_and_overhead(side):
    o = native_signal(side)
    m = replace(C[f.ZG], side="cr_only")
    for distance in (-1., 0., .5, 1., 3.):
        fr = frame(side, edge=100-side*distance)
        sl = f.signal(o, fr, m)
        assert (sl.original_sl is not None) == (0 < distance < 3)
        assert f.overhead(o, fr.snap, 0.) == (distance <= 0)
        assert f.overhead(o, fr.snap, .5) == (distance <= 1)
        assert f.overhead(o, fr.snap, -.5) == (distance <= -1)
        assert f.signal(o, fr, replace(m, code=f.ZD)).sl == o.sl
        if distance == .5:
            assert f.signal(o, fr, replace(m, params=(.25,))).sl == 100-side
    o = replace(o, sl=100-side*10)
    fr = frame(side, edge=100-side)
    assert f.support(o, fr.snap, f.ZD, .5) == 100-side*6
    assert f.support(o, frame(side, edge=100).snap, f.ZD, .5) == o.sl
    assert f.signal(replace(o, eng="V6"), fr, m).sl == o.sl


@pytest.mark.parametrize("side", [1, -1])
def test_v6_zone_and_raw_confirmation(side):
    v = native_signal(side, "V6")
    for dist, expected in [(1, 1.), (0, .85), (-4, .85), (-5, .5)]:
        fr = frame(side, edge=100-side*dist)
        assert f.weight(v, fr, C[f.POS]) == expected
        assert f.weight(native_signal(side), fr, C[f.POS]) == 1.
    fr.snap.zhongshu = None
    assert f.weight(v, fr, C[f.POS]) == 1.
    for idx in (None, 18, 19, 20, 21):
        test = replace(fr, bottom=idx, top=20) if side == 1 else replace(fr, top=idx, bottom=20)
        assert f.weight(v, test, C[f.FRACTAL]) == (1. if idx in (19, 20) else .5)
    for ctrl in f.controls(C[f.FRACTAL]):
        assert f.weight(v, fr, ctrl) == ctrl.scale
        assert f.weight(native_signal(side), fr, ctrl) == 1.


def test_zero_v6_does_not_retry_dc_or_consume_cooldown(study, monkeypatch):
    sym = "BTCUSDT"
    seen = []
    def choose(cd, i, *args):
        if cd.sym != sym:
            return None
        seen.append(i)
        return replace(native_signal(1, "V6"), sym=sym, time=cd.b4h[i].open_ms)
    monkeypatch.setattr(d, "crypto_signal", choose)
    monkeypatch.setattr(f, "weight", lambda o, *args: 0. if o.eng == "V6" else 1.)
    row = f.crypto_run(study.bundle, C[f.FRACTAL], start="2024-06-10", end="2024-06-11")
    assert len(seen) == len(set(seen)) == len(row["_journal"].filtered) == 6
    assert not row["_journal"].orders


def test_macro_reset_before_new_trigger_and_strict_cap():
    pure = frame(price=90).snap
    old = f.MacroState(0, True, True)
    state, regime = f.macro_step(old, pure, 2., 2, C[f.BREAK])
    assert state == f.MacroState(1, True, False) and regime == 1
    pure.three_buy = SimpleNamespace(direction=-1)
    for cap, expect in [(.5, 1), (0., -1)]:
        m = replace(C[f.SELL], params=(cap,))
        state, regime = f.macro_step(old, pure, 2., 2, m)
        assert state.qqq_3sell_active and regime == expect
        assert f.macro_step(old, pure, 2., -1, m)[1] == -1
    assert f.macro_step(state, frame(price=99).snap, 2., 2, C[f.SELL])[1] == -1
    assert f.macro_step(state, frame(price=100).snap, 2., 2, C[f.SELL]) == (f.MacroState(1), 2)
    assert f.macro_step(old, frame(price=94).snap, 2., 2, C[f.BREAK]) == (f.MacroState(1), 2)


@pytest.mark.parametrize("runs,days,eligible", [(4, 20, False), (5, 19, False), (5, 20, True)])
def test_macro_gate(runs, days, eligible):
    flags = [True, False] * (runs-1) + [True] * (days-runs+1)
    counts = f.episodes(flags)
    assert counts == dict(episodes=runs, days=days)
    for m in f.MACRO:
        assert f.sample_gate(C[m], {f.Q4: counts, f.PIT: counts}) == eligible
        assert not f.sample_gate(C[m], {f.Q4: counts})


@pytest.mark.parametrize("code", [f.ZG, f.FILTER, f.TILT, f.POS, f.FRACTAL])
def test_sample_gate(code):
    m = replace(C[code], side="both") if code not in f.V6 else C[code]
    counts = {f.Q4: 20, f.PIT: 20, f.CORE: 20}
    assert f.sample_gate(m, counts)
    for k in counts:
        if m.us or k == f.CORE:
            assert not f.sample_gate(m, {**counts, k: 19})


def test_filter_requires_actual_baseline_fill():
    log = f.Journal(False)
    official = f.Journal(False)
    for i in range(22):
        o = replace(order(), confirmed_at=i, mult=0.)
        log.queue(o, [], {}, i)
        if i < 20:
            official.orders.append(dict(sym="X", eng="DC", d=1, signal_time=i, entry_time=i+1))
    assert not log.orders
    assert f.measure(C[f.FILTER], {"_journal": log}, {"_journal": official}) == 20


def test_attribution_net_pairing_and_reasons():
    o = order()
    reasons = [f.reject(o, o.sl+x) for x in (0., .9, 10.1, 1.)]
    assert reasons == ["gap_through", "sd_too_tight", "sd_too_wide", "below_min_notional"]
    k = ("X", 1, "DC", 1, 2)
    a = dict(closed={k: dict(net=5., end=8), "lost": dict(net=-2.)},
             fills={k: dict(sl=96., qty=3.)}, end=100.)
    fixed = dict(closed={k: dict(net=1., end=7)}, fills={k: dict(qty=1.)})
    b = dict(closed={k: dict(net=4., end=7)}, fills={k: dict(sl=97.)}, end=106.,
             rejected=dict(zip(["lost", "a", "b", "c"], reasons)))
    x = f.attribution(a, fixed, b)
    assert all(x[r] == 1 for r in reasons)
    assert x["gap_reject_pnl_delta"] == 2 and x["early_stop_pnl_delta"] == -2
    assert x["sizing_pnl_delta"] == 1 and x["path_residual_delta"] == 5


@pytest.mark.parametrize("defensive", [False, True])
def test_seven_gates_require_stress_and_neighbor_votes(defensive):
    m = f.paired(C[f.TILT], f.BASE_A1)
    good = dict(cagr=-.30, mdd=-1., trips=0) if defensive else dict(cagr=.30, mdd=.20, trips=0)
    pair = dict.fromkeys(f.g.SHORT, good)
    weak = {**pair, "Q4_59": {**good, "cagr": math.nextafter(good["cagr"], -math.inf)}}
    points = [p for p in f.grid(m) if p != m]
    votes = {p: pair if i < 6 else weak for i, p in enumerate(points)}
    stress = dict(runs=5000, p_win=.85, delta_trip=0., delta_p50=-.5, delta_p95=-.5,
                  delta_p99=-.5 if defensive else 0., delta_median=-.30)
    stats = dict(counts={f.Q4: 20, f.PIT: 20}, legs={f.LEGACY: good, f.PIT: good},
                 joints=dict.fromkeys(f.JOINT_WINDOWS, good), unchanged={"crypto": 0.},
                 friction=dict.fromkeys(d.US_STRESS, good), winners=dict.fromkeys(f.WINDOWS, {"loss": .05}),
                 stress=dict.fromkeys(f.g.SHORT, stress))
    def judge():
        return f.judge(m, f.BASE_A1, stats, votes, defensive)
    assert judge()["go"] and judge()["gates"] == [True] * 7
    assert judge()["votes"] == judge()["needed"] == 6
    votes[points[5]] = weak
    assert not judge()["go"] and not judge()["gates"][5]
    votes[points[5]] = pair
    for key, value in (("runs", 4999), ("delta_trip", 1e-15),
                       ("delta_p99", math.nextafter(stress["delta_p99"], 1.)),
                       ("delta_median", -.3000001) if defensive else ("p_win", .8499999)):
        stats["stress"]["PIT_59"] = {**stress, key: value}
        assert judge()["gates"][-2:] == [False, False] and not judge()["go"]



def test_standalone_exclusions_and_priority(study):
    pure = frame().snap
    pure.one_buy = SimpleNamespace(direction=1)
    pure.two_buy = SimpleNamespace(direction=1)
    pure.three_buy = SimpleNamespace(direction=-1)
    fr = f.Frame(pure, None, None)
    for sym, cat in [("QQQUSDT", "etf_pos"), ("SQQQUSDT", "etf_inv"), ("X", "stock")]:
        asset = SimpleNamespace(symbol=sym, cat=cat, atr14=[2.])
        for code in f.SOLO:
            o = f.independent(asset, 0, fr, f.Model(code), True)
            assert bool(o) == (sym == "X" and code in (f.ONE, f.TWO))
    base = study.leg(f.Q4, f.BASE_A1)
    for code in f.SOLO:
        row = study.leg(f.Q4, f.Model(code, a1=True))
        assert not row["_journal"].core_orders
        assert all(x["sym"] != "QQQUSDT" and x["source"] == code for x in row["_journal"].orders)
        assert -1 <= f.standalone_stats(row, base)["correlation"] <= 1


@pytest.mark.parametrize("gap,expected", [(3, [(71, 88), (29, 35)]), (4, [(68, 94), (38, 46)])])
def test_exact_legacy_diagnostic(study, gap, expected):
    for k, pair in zip((f.CORE, f.OOS), expected):
        a = study.leg(k, f.BASE_A1)
        m = replace(C[f.FILTER], side="cr_only", min_bi_delta=gap)
        old = study.leg(k, f.Model(f.LEGACY_STOP, min_bi_delta=gap))
        x = f.diagnostics(m, study.leg(k, m), a, old)
        assert (x["legacy_reversed"], x["legacy_rejected"]) == pair
        assert x["support_overlap"] == 0


def test_liveness(study):
    rows = f.liveness(study)
    for gap in (3, 4, 5):
        for pool, n in [(f.Q4, 34), (f.PIT, 99), (f.CORE, 6), (f.OOS, 6), ("QQQ", 1)]:
            row = rows[f"{pool}/{gap}"]
            assert row["symbols"] == n and row["deadlocks"] == 0 and row["min_strokes"] > 0


def test_case_uses_official_winner_windows_and_fixed_attribution(study):
    m = replace(C[f.ZG], side="cr_only")
    doc = study.case(m, f.BASE)
    key = f.case_id(m)
    row = doc["inputs"]["trials"][key]
    a = study.leg(f.Q4, f.BASE_A1)
    b = study.leg(f.Q4, f.BASE)
    assert row["winners"][f.Q4] == [x[-1] for x in f.winner_check(a, b)["windows"]]
    assert row["winners"][f.Q4] != [x[-1] for x in f.winner_check(b, b)["windows"]]
    assert set(doc["inputs"]["fixed_qty"][key]) == {f.CORE, f.OOS}
    decision = doc["results"]["verdicts"][key]
    assert decision["stress"]["Q4_59"]["runs"] == 5000
    assert len(decision["attack"]["gates"]) == 7 and not decision["attack"]["go"]
    assert len(row["returns"]["PIT_59"]) == 2159
    f.canonical(doc)


def test_verify_rejects_corruption(monkeypatch):
    # 内存中注入可复算的微型证据，不依赖阶段三文件。
    class Input:
        def read_text(self, encoding):
            return payload
    monkeypatch.setattr(f, "Study", object)
    monkeypatch.setattr(f.prior, "fingerprints", lambda paths: {"raw": "fresh"})
    monkeypatch.setattr(f, "matrix", lambda: [("x", None, "center")])
    monkeypatch.setattr(f, "harvest", lambda _: dict(trials={"x": 1}, fingerprints={"raw": "fresh"}))
    monkeypatch.setattr(f, "derive", lambda data: {"go": False})
    doc = f.document(None)
    payload = f.canonical(doc)
    assert f.verify(Input()) == doc
    for payload in ('{', '{"x":1,"x":2}', '{}', json.dumps({**doc, "results": {"go": True}}),
                    json.dumps({**doc, "results": {"go": math.inf}}),
                    json.dumps({**doc, "schema_version": "old"})):
        with pytest.raises(ValueError):
            f.verify(Input())
    for field, value in [("trials", {}), ("trials", {"x": 2}), ("fingerprints", {})]:
        data = {**doc["inputs"], field: value}
        payload = f.canonical({**doc, "inputs": data, "inputs_sha256": f.digest(data)})
        with pytest.raises(ValueError):
            f.verify(Input())
