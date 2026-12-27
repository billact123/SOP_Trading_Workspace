"""阶段二专项对抗验收。真实行情用于基线和物理截断，构造输入用于边界。"""
import json
import math
from dataclasses import replace
from types import SimpleNamespace

import pytest

if __package__:
    from . import run_fib_chan_phase1_cert as f
else:
    import run_fib_chan_phase1_cert as f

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
    old = replace(f.CENTERS[f.TILT], min_bi_delta=4)
    for model in (*f.EXPERIMENTS, old):
        if not model.us or model.side == "both":
            continue
        m = f.paired(model, f.BASE_A1)
        full, part = (f.us_run(x, f.PIT, m, trace=True) for x in (study.data, data))
        prefix(full, part, cut)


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
    old = replace(f.CENTERS[f.V6], min_bi_delta=4)
    for m in (*f.EXPERIMENTS, old):
        if m.side == "cr_only":
            full, part = (f.crypto_run(x, m, trace=True) for x in (study.bundle, b))
            prefix(full, part, limit, True)


def test_v21_all_symbol_liveness(study):
    rows = f.liveness(study)
    assert len(rows) == 8
    for pool, total in ((f.Q4, 34), (f.PIT, 99), (f.CORE, 6), (f.OOS, 6)):
        for gap in (3, 4):
            row = rows[f"{pool}/{gap}"]
            details = row["details"]
            assert len(details) == row["symbols"] == total
            assert row["deadlocks"] == 0
            assert 0 < row["min_strokes"] <= row["median_strokes"]
            assert row["max_stall"] == max(r["max_stall"] for r in details.values())
            for r in details.values():
                assert r["missed_transitions"] == 0 and not r["deadlocked"]
                assert r["last_finalize"] is not None and r["strokes"] >= row["min_strokes"]
                assert r["trailing_stall"] <= r["max_stall"] < r["bars"]
    assert rows["CORE6/3"]["details"]["BTCUSDT"]["strokes"] == 1300
    assert rows["CORE6/4"]["details"]["BTCUSDT"]["strokes"] == 1001


def test_liveness_detects_blocked_extension_and_reversal():
    engine = c.ChanFibEngine()
    frames = []
    for i, x in enumerate([1, 0, 2, 3, 6, -1, 7, 5, 4, 2, 3, 4, 5]):
        snap = engine.update(c.BarInput(i, i, x, x, x, x))
        frames.append(f.Frame(snap, None, None))
    healthy = f.stroke_activity(frames, 3)
    assert not healthy["deadlocked"] and healthy["max_stall"] == 10
    assert healthy["trailing_stall"] == 2
    # 模拟旧实现拒绝第 7 柱的同向延伸，或拒绝第 10 柱的合法反转。
    for i in (7, 10):
        stuck = replace(frames[i].snap, active_bi=frames[i-1].snap.active_bi, finalized_stroke=None)
        bad = f.stroke_activity(frames[:i] + [f.Frame(stuck, None, None)], 3)
        assert bad["deadlocked"] and bad["missed_transitions"] == 1


def test_frozen_grid_and_controls():
    assert len(set(f.EXPERIMENTS)) == 12
    assert len([m for m in f.EXPERIMENTS if m.code != f.BUY]) == 10
    for m in f.EXPERIMENTS:
        for base in f.BASELINES:
            x = f.paired(m, base)
            grid = f.grid(x)
            assert x in grid and len(set(grid)) == {f.SL: 3, f.V6: 5}.get(m.code, 9)
            controls = list(f.controls(x))
            assert not set(grid).intersection(controls)
            assert all(y.a1 == base.a1 and y.side == m.side for y in (*grid, *controls))
            if m.code != f.BUY:
                assert any(y.min_bi_delta == 4 for y in controls)
            if m.code in (f.V6, f.TILT):
                assert {y.params[0] for y in controls if y.code == f.SCALE} == set(f.SCALES)


def test_input_files_and_missing_file(study, monkeypatch):
    assert len(study.hashes) == 125 and all(len(h) == 64 for h in study.hashes.values())
    monkeypatch.setattr(cr, "DATA_CRYPTO_4H", cr.DATA_CRYPTO_4H / "missing")
    with pytest.raises(FileNotFoundError):
        f.load_crypto()


def test_raw_calendar(study):
    for k in f.g.SHORT:
        rows = study.joint(f.BASE_A1, k, raw=True)["_paired"]
        assert (len(rows), rows[0][0], rows[-1][0]) == (2159, "2021-01-05", "2026-12-03")


def test_center_end_to_end_without_stress(study):
    trial = study.case(C[f.SL], f.BASE_A1)
    inputs = trial["inputs"]
    assert inputs["unchanged"]["crypto"] == 0.
    assert set(inputs["friction"]) == set(d.US_STRESS)
    assert len(inputs["neighbors"]) == 2
    # v2.1 改变了实际干预覆盖率，不沿用死锁版本的样本结论。
    enough = min(inputs["counts"][k] for k in (f.Q4, f.PIT)) >= 20
    assert trial["attack"]["status"] == ("待压测" if enough else "证据不足")
    assert not trial["defense"]["go"]
    assert all(r["interventions"] == 0 for k, r in trial["legs"].items() if k in (f.CORE, f.OOS))


def order(side=1, eng="DC"):
    return f.Order(**vars(native_signal(side, eng)))


def native_signal(side=1, eng="DC"):
    return d.Signal("X", 1, side, 2., 100 - side * 4, (0,), .1, eng)


def frame(side=1, price=100., edge=99., pull=94.):
    b = c.BarInput(20, 20, price, price+1, price-1, price)
    z = c.Zhongshu(1, edge-4 if side == 1 else edge, edge if side == 1 else edge+4,
                   80, 120, 5, 10, 3, None)
    fractal = c.Fractal("BOTTOM" if side == 1 else "TOP", pull, 19, 10, 20)
    snap = SimpleNamespace(zhongshu=z, bar=b, divergence=None,
                           three_buy=c.ThreeBuy(1, 3, side, fractal, .5))
    return f.Frame(snap, None, None)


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


@pytest.mark.parametrize("market", [f.Q4, f.PIT, f.CORE])
def test_real_fills_never_exceed_cap(study, market):
    for exp in f.EXPERIMENTS:
        if not (exp.crypto if market == f.CORE else exp.us):
            continue
        r = study.leg(market, f.paired(exp, f.BASE_A1))
        orders = r["_journal"].orders
        assert orders
        for o in orders:
            limit = (.0143 if market == f.CORE else .0175) * o["throttle"]
            assert o["risk"] / o["equity"] <= limit
            assert o["qty"] * o["dist"] / o["equity"] == o["actual_risk_pct"] <= limit
            assert o["signal_time"] < o["entry_time"]
        assert r["interventions"] <= len(orders)


@pytest.mark.parametrize("side", [1, -1])
def test_gap_rejection_stop_buffer_and_fixed_qty(side):
    base = native_signal(side)
    m = replace(C[f.SL], side="cr_only")
    def candidate(edge, model=m):
        return f.signal(base, frame(side, edge=edge), model, sym="X", t=1, atr=2.)
    assert candidate(100 - side * 3.5).sl == base.sl
    assert candidate(100 - side * 3).original_sl is None
    edge = 100 - side
    normal, fixed = candidate(edge), candidate(edge, replace(m, code=f.FIXED))
    assert normal.sl == fixed.sl == 100 - side * 2
    assert f.size(normal, 100, 100, 1e6, 20) == 5000
    assert f.size(fixed, 100, 100, 1e6, 20) == f.size(order(side), 100, 100, 1e6, 20) == 2500
    for x in (normal, fixed):
        for dist in (-1, 0, .99, 10.01):
            assert f.size(x, x.sl + side * dist, 100, 1e6, 20) == 0
        for dist in (1, 10):
            assert f.size(x, x.sl + side * dist, 100, 1e6, 20) > 0


@pytest.mark.parametrize("side", [1, -1])
def test_three_buy_native_priority_and_no_pyramiding(side):
    kw = dict(sym="X", t=20, atr=2., score=123.)
    m = replace(C[f.BUY], side="cr_only")
    fr = frame(side, pull=100 - side * 6)
    native = f.signal(native_signal(side), fr, m, **kw)
    extra = f.signal(None, fr, m, **kw)
    assert native.source == f.NATIVE and extra.source == f.CHAN
    assert extra.sl == 100 - side * 7 and extra.structure_id == (1, 3)
    assert f.size(extra, extra.sl, 100, 10000, 20) == 0
    assert sorted([extra, native], key=f.priority) == [native, extra]
    with pytest.raises(ValueError):
        f.enter({"X": object()}, None, extra, 100, 100, 10, 1e4, 21, 2, .5, False, 1, False)


def test_winner_protection_excludes_displaced_native():
    def closed(source):
        log = f.Journal(False)
        o = replace(order(), source=source)
        p = f.enter({}, log, o, 100, 1000, 40, 1e4, 2, 2, .5, False, 1, False)
        log.mark_position(p, 110, 3)
        d.settle(p, p.tranches[0], 120, 4, "TP", f.crypto_cfg(), log)
        return {"_journal": log}
    a, b = closed(f.NATIVE), closed(f.CHAN)
    assert a["_journal"].lives[0]["net"] == b["_journal"].lives[0]["net"] > 0
    assert f.winner_check(a, a)["loss"] == pytest.approx(0)
    assert f.winner_check(a, b)["loss"] == 1.
    assert not b["_journal"].changes and len(b["_journal"].extra_changes) == 2


@pytest.mark.parametrize("side", [1, -1])
def test_legacy_v6_dc_isolation_and_tilt_boundaries(side):
    o = order(side, "V6")
    fr = frame(side, edge=99 if side == 1 else 101)
    assert f.tilt(C[f.V6], o, fr) == 1.
    stroke = SimpleNamespace(high=110, low=90, end=SimpleNamespace(price=100 + 10 * side))
    fr = replace(fr, up=stroke, down=stroke)
    for ratio, weight in ((.5, 1.), (.3, .85), (.9, .55)):
        price = stroke.end.price - side * ratio * 20
        fr.snap.bar = replace(fr.snap.bar, low=price, high=price)
        assert f.tilt(C[f.V6], o, fr) == weight
        assert f.tilt(C[f.V6], order(side), fr) == 1.
    assert f.tilt(C[f.TILT], o, fr) == 1.
    for extent, weight in ((-1, 1.), (1, 1.), (2, .825), (3, .65)):
        fr.snap.bar = replace(fr.snap.bar, close=100 + side * (4 * extent - 1))
        assert f.tilt(C[f.TILT], order(side), fr) == weight


@pytest.mark.parametrize("side", [1, -1])
def test_stop_precedes_tp_on_crypto_entry(side):
    x = SimpleNamespace(cur_sl=100 - side * 5, tp=100 + side * 5)
    b = c.BarInput(1, 1, 100, 110, 90, 102)
    assert f.exit_price(side, x, b) == ("SL_HIT", x.cur_sl)
    assert f.exit_price(side, x, replace(b, open=100 - side * 6))[0] == "SL_GAP"


def test_guard_single_lifecycle_us_entry_exclusion_and_a1():
    m = replace(C[f.GUARD], a1=True)
    log = f.Journal(False)
    p = f.enter({}, log, order(1, "A"), 100, 1000, 40, 1e4, 1, 1, .5, False, 1, False)
    x = p.tranches[0]
    fr = frame(price=130)
    fr.snap.divergence = c.Divergence(1, 1, 5., 2., 20)
    f.trail(p, m, fr, 6., 1, log)
    assert x.cur_sl == 96 and not p.c_guard_used
    f.trail(p, m, fr, 6., 2, log)
    assert x.cur_sl == 131 - 2.5 * 3 and p.c_guard_used
    f.trail(p, m, fr, 6., 3, log)
    assert log.interventions == {("X", 1)}


@pytest.mark.parametrize("side", f.SIDES)
def test_sample_gate_19_20(side):
    m = replace(C[f.SL], side=side)
    counts = {f.Q4: 20, f.PIT: 20, f.CORE: 20}
    assert f.sample_gate(m, counts)
    for k in counts:
        assert f.sample_gate(m, {**counts, k: 19}) == (not (m.crypto if k == f.CORE else m.us))


@pytest.mark.parametrize("defensive", [False, True])
def test_unrounded_redlines_plateau_and_no_signature(defensive):
    m = f.paired(C[f.SL], f.BASE_A1)
    short = d.Delta(-.30, -1) if defensive else d.Delta(.30, .20)
    long = d.Delta(-.30, -.50) if defensive else d.Delta(0, .50)
    pairs = {k: short for k in f.g.SHORT}
    args = dict(baseline=f.BASE_A1, joints={**pairs, **dict.fromkeys(f.g.LONG, long)},
                legs={f.LEGACY: long, f.PIT: short}, unchanged={"crypto": 0.},
                friction=dict.fromkeys(d.US_STRESS, short), winners=dict.fromkeys(f.WINDOWS, .05),
                counts={f.Q4: 20, f.PIT: 20}, defensive=defensive,
                neighbors={x: pairs for x in f.grid(m) if x != m})
    def run(**kw):
        return f.redlines(m, **{**args, **kw})
    result = run()
    assert result["eligible"] and not result["go"] and result["votes"] == 2
    assert not run(neighbors={})["eligible"]
    assert not run(unchanged={"crypto": 1e-20})["eligible"]
    assert not run(counts={f.Q4: 20, f.PIT: 19})["eligible"]
    assert not run(winners=dict.fromkeys(f.WINDOWS, math.nextafter(.05, 1)))["eligible"]
    worse = replace(short, cagr=math.nextafter(short.cagr, -math.inf))
    assert not run(joints={**args["joints"], "Q4_59": worse})["eligible"]
    assert not run(friction=dict.fromkeys(d.US_STRESS, replace(short, trips=1)))["eligible"]
    assert not run(baseline=f.BASE)["eligible"]


def test_corrupt_json_rejected(study):
    # 自建独立阶段样本，单测不依赖此前执行过生成命令。
    def row(bounds, joint=False):
        base = dict(start=bounds[0], end=bounds[1], days=200, cagr_pct=3., maxdd_pct=2.)
        if not joint:
            base.update(trades=20, trips=0, signals=25, fills=20, interventions=0,
                        avg_risk_mult_theory=1., avg_risk_mult_filled=1., cap_clip_count=0,
                        actual_risk_pct_mean=.01)
        return base
    legs = {k: row(v) for k, v in f.WINDOWS.items()}
    joints = {k: row(v, True) for k, v in f.JOINT_WINDOWS.items()}
    cases = {}
    for b in f.BASELINES:
        for m in f.EXPERIMENTS:
            keys = ((f.Q4, f.PIT) if m.us else ()) + ((f.CORE,) if m.crypto else ())
            cases[f.case_id(f.paired(m, b))] = dict(rows={k: legs[k] for k in keys}, enough=False)
    data = dict(stage=2, fingerprints=study.hashes, baselines={b.code: {**legs, **joints}
                for b in f.BASELINES}, coverage=cases)
    def encoded(payload):
        checksum = f.hashlib.sha256(f.canonical(payload).encode()).hexdigest()
        return json.dumps(dict(payload=payload, checksum=checksum))
    def parse(text):
        return f.verify_cache(SimpleNamespace(read_text=lambda encoding: text))
    good = encoded(data)
    assert parse(good) == data
    for bad in (good[:-1], good.replace('"stage": 2', '"stage": 2, "stage": 2'),
                good.replace('"days": 200', '"days": NaN'), good.replace('"days": 200', '"days": 201'),
                encoded({**data, "coverage": {}}), encoded({**data, "fingerprints": {}})):
        with pytest.raises(ValueError):
            parse(bad)
    next(iter(cases.values()))["enough"] = True
    with pytest.raises(ValueError):
        parse(encoded(data))


def test_phase3_registry_disjoint_and_complete():
    rows = list(f.matrix())
    assert len({k for k, _, _ in rows}) == len(rows) == 242
    assert sum(role == "center" for _, _, role in rows) == 24
    assert sum(role == "control" for _, _, role in rows) == 70
    assert all((m.min_bi_delta == 3 and m.code not in (f.SCALE, f.FIXED)) or role == "control"
               for _, m, role in rows)
    assert f.CALENDAR[-1] == "2026-12-03" and len(f.CALENDAR) == 2159
    assert f.SAMPLING == dict(seed=20261213, block=30, horizon=1825, runs=5000)


@pytest.mark.parametrize("defensive", [False, True])
def test_phase3_seven_gates_require_stress_and_neighbor_votes(defensive):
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


def test_phase3_recomputes_top_k_from_native_ranking():
    trades = [["X", 1, "A", i, i+1, i, 100] for i in range(21)]
    row = f.winner_loss(trades, [.2, 0.])
    assert row["k"] == 2 and row["loss"] == 1 - .2 / (.2 + .19)
    with pytest.raises(ValueError):
        f.winner_loss(trades, [.2])


def test_phase3_rejects_duplicate_keys_nonfinite_and_tampered_decisions(monkeypatch):
    def parse(text):
        return f.verify(SimpleNamespace(read_text=lambda encoding: text))
    for text in ('{"stage":3,"stage":3}', '{"stage":3,"inputs":{},"inputs_sha256":"x","results":{}}'):
        with pytest.raises(ValueError):
            parse(text)
    # 单独验证外层必须精确匹配重算结果，内部计算由其余测试及真实 --verify 覆盖。
    outputs = dict(votes=6, loss=.05, delta=.3, gates=[False] * 7)
    monkeypatch.setattr(f, "derive", lambda data: outputs)
    doc = dict(stage=3, inputs={}, inputs_sha256=f.digest({}), results=outputs)
    assert parse(json.dumps(doc)) == doc
    for key, value in (("votes", 7), ("loss", .049), ("delta", math.nan),
                       ("delta", math.nextafter(.3, 1)), ("gates", [True] * 7)):
        with pytest.raises(ValueError):
            parse(json.dumps({**doc, "results": {**outputs, key: value}}))
