"""第二阶段 A 的本地因果性、逐柱重建、门禁及只读复核测试。"""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import math
from pathlib import Path
from tempfile import gettempdir
from uuid import uuid4

import numpy as np
import pytest

if __package__:
    from . import run_c2_crypto_xs3d_phase2 as a
else:
    import run_c2_crypto_xs3d_phase2 as a

c, T, H, DAY = a.c, a.T, a.H, a.DAY


@pytest.fixture
def scratch():
    # 独占本轮临时文件，继承系统临时目录权限，不枚举其他 pytest 会话。
    root = Path(gettempdir()) / f"xs3d-{uuid4().hex}"
    root.mkdir()
    try:
        yield root
    finally:
        for file in root.iterdir():
            file.unlink()
        root.rmdir()


def bar(t, price=100., vol=1.):
    day = c.date(t)
    return a.cr.CrBar4H(t, t+H-1, price, price+1, price-1, price, vol,
                        int(day.replace("-", "")), day, False)


def fixture(days=4):
    names = ("A", "B")
    tape = []
    for i in range(days*6):
        price = {s: 100. for s in names}
        tape.append(a.Bar(T+i*H, price, price, price.copy(), price.copy(), price.copy(), {}, set(names)))
    return tape


def simulate(tape, signals, raw=False):
    one = a.run(tape, signals, raw=raw)
    xs = a.run(tape, signals, raw=True)
    frames = [a.Frame(10000., {"B": 10.}, {}) for _ in tape]
    two = a.run(tape, signals, shared=(frames, xs.snaps, .30), raw=raw)
    return one, two


def test_frozen_archive_and_indices():
    p = a.archive()
    sampler, meta = a.sampler_for(p["sample"])
    assert len(p["data"]) == 201 and sampler.indices.dtype == np.int64
    assert meta["indices_sha256"] == p["sample"]["indices_sha256"]
    with pytest.raises(ValueError):
        a.sampler_for(dict(p["sample"], indices_sha256=""))
    assert [len(v) for v in a.CAL.values()] == [2163, 2162, 2159, 2158]
    with pytest.raises(ValueError):
        a.calendar("native", a.DATES)


def test_reference_replay():
    archive = a.archive()
    bundle = c.ref.load_crypto_bundle()
    market = c.native_market(bundle)
    r = c.replay(market, a.PLAN)
    oracle = a.cr.run_clean_crypto({40: market.coins}, market.btc, market.events, T,
                                   a.d.ms("2027-01-01"), a.d.crypto_cfg())
    assert c.exact(oracle, r, "_4h_eq", "_free_frac") == 0.
    assert len(a.snapshots(market, r)[0]) == len(market.times)
    assert a.c.describe(r).items() <= archive["native"]["BASE_A1"]["CORE6"].items()
    r["_4h_eq"][5] += .01
    with pytest.raises(ValueError):
        a.snapshots(market, r)
    m0 = c.replay(c.load_market(), c.CENTERS[-1])
    assert c.describe(m0) == archive["centers"][c.C]["main"]["candidate"]


def test_complete_history_and_zero_volume():
    bars = [bar(T+i*H, 100 + .1*i) for i in range(66*6)]
    bars[2] = replace(bars[2], close_ms=bars[2].close_ms-1, low=1.)
    bars[7] = replace(bars[7], volume=0., high=999.)
    coin = c.coin("A", bars, c.complete(bars)[0])
    assert len(coin.keys) == 64
    assert not c.ranking({"A": coin}, T+65*DAY)
    assert c.ranking({"A": coin}, T+66*DAY)
    assert T+2*H not in coin.idx4h and T+7*H not in coin.idx4h
    market = c.Market({"A": coin}, {}, {}, [b.open_ms for b in bars], {}, {})
    tape, _ = a.build_tape(market, {"A": ([], [])})
    assert tape[2].low["A"] == 1. and "A" in tape[2].opens
    assert "A" in tape[7].opens and tape[7].high["A"] == tape[6].close["A"]
    assert "A" not in tape[8].opens and "A" in tape[9].opens
    assert c.stop(type("Pos", (), {"d": 1}), type("Leg", (), {"cur_sl": 80., "tp": 0.}),
                  100., coin.short_bars[T+2*H], False) == (80., "SL_HIT")


@pytest.mark.parametrize("delay", [1, 15, 60000])
def test_delayed_settlement_and_open_invariance(delay):
    tape = fixture()
    t = T + DAY
    signals = {T: {"A": .08}, t: {"A": -.04}}
    left = simulate(tape, signals)
    event, = a.timeline([t+delay], [.03], t+H)
    assert (event.raw_event_ms, event.visible_ms, event.bucket_ms) == (t+delay, t+delay, t)
    tape[6].events["A"] = [event]
    right = simulate(tape, signals)
    for x, y in zip(left, right):
        assert x.snaps[1] == y.snaps[1]
        assert x.leg["_eq"][1] - y.leg["_eq"][1] == pytest.approx(y.snaps[0].qty["A"]*100*.03)
    assert a.due_payment(tape[6], {"A": 10}) == 0
    tape[6].events["A"] = [a.Event(t, t, t, .03)]
    assert a.due_payment(tape[6], {"A": 10}) == 30.


@pytest.mark.parametrize("cut", ["2025-01-01", "2025-07-01"])
def test_physical_raw_cutoffs(scratch, cut):
    # 实际 CSV 物理裁剪，保留当前开盘报价，独立重建历史与资金费。
    cutoff = a.d.ms(cut)
    start = cutoff - 5*DAY
    symbols = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "LINKUSDT", "XRPUSDT", "ADAUSDT")
    for s in symbols:
        for filename in (f"funding_{s}.csv", f"fapi_{s}_4h.csv"):
            with (c.PIT / filename).open(encoding="utf-8-sig") as src, (scratch / filename).open(
                    "w", encoding="utf8") as dst:
                dst.write(next(src))
                for line in src:
                    if int(line.split(",")[0]) <= cutoff:
                        dst.write(line)

    def load(root):
        coins, source = {}, {}
        for s in symbols:
            bars = a.cr.load_crypto_4h_csv(root / f"fapi_{s}_4h.csv")
            if root == scratch:
                b = bars[-1]
                assert b.open_ms == cutoff
                bars[-1] = replace(b, high=b.open*2, low=b.open/2, close=b.open*.7,
                                   close_ms=cutoff+10, volume=0.)
            coins[s] = c.coin(s, bars, c.complete(bars)[0])
            source[s] = a.cr.load_funding_csv(root / f"funding_{s}.csv")
        times = list(range(start, cutoff+DAY, H))
        ranks = {t: c.ranking(coins, t) for t in times[::6]}
        tape, _ = a.build_tape(c.Market(coins, {}, {}, times, ranks, {}), source)
        signals = a.strategy(tape, ranks, 10)
        one = a.run(tape, signals)
        raw = a.run(tape, signals, raw=True)
        frames = [a.Frame(10000., {"BTCUSDT": .01}, {}) for _ in tape]
        two = a.run(tape, signals, shared=(frames, raw.snaps, .3))
        return signals, one, two

    (s, x, y), (s2, x2, y2) = load(c.PIT), load(scratch)
    assert s == s2 and s[cutoff]
    for full, short in ((x, x2), (y, y2)):
        assert full.leg["_eq"][:-1] == short.leg["_eq"][:-1]
        assert full.snaps == short.snaps and full.snaps[-1].qty


def test_cohort_and_caps():
    names = list("ABCDEFG")
    features = {s: (10., 2., 1.) for s in names}
    prices = dict.fromkeys(names, 100.)
    weights = a.targets(features, prices, 6)
    assert set(weights) == set("ABCDEF") and weights["A"] == pytest.approx(.125/3)
    assert weights["F"] == pytest.approx(-.125/3)
    assert not a.targets(features, dict(prices, A=math.inf), 6)
    books = [{"G": 1.}, {"A": 8.}, {"A": 6.}]
    q = a.rebalance(books, T, {"A": .06, "B": -.1}, prices, 10000., .65, False)
    assert q == pytest.approx({"A": 15., "B": -6.5})
    assert books[0]["A"] == 1. and "G" not in books[0]
    a.rebalance(books, T+DAY, {}, prices, 10000., 1., False)
    assert books[1] == {} and books[2] == {"A": 6.}
    a.rebalance(books, T+DAY*2, {}, {"A": 100.}, 10000., 1., True)
    assert a.net(books) == {"B": -6.5}
    assert a.multiplier(8800., 10000., (.12, .18)) == .65
    assert a.multiplier(8200., 10000., (.12, .18)) == .35


@pytest.mark.parametrize("side", [1, -1], ids=["long", "short"])
@pytest.mark.parametrize("weight,expected_inc", [
    (None, 0.), (0., 0.), (.04, 0.), (-.01, -1.), (-.40, -33.),
], ids=["absent", "zero", "increase", "reduce", "reverse_cap"])
def test_over_cap_keep_only_clips_due_increment(side, weight, expected_inc):
    # 未到期两桶合计 18 单位，上限 15。B 保持入选以覆盖非空调仓。
    books = [{"A": side * 2.}, {"A": side * 10.}, {"A": side * 8.}]
    keep = deepcopy(books[1:])
    weights = {"B": .05}
    if weight is not None:
        weights["A"] = side * weight
    q = a.rebalance(books, T, weights, {"A": 100., "B": 100.}, 10000., 1., False)
    assert books[1:] == keep
    expected = {"B": 5.}
    if expected_inc:
        expected["A"] = side * expected_inc
    assert books[0] == expected
    assert q == {"A": side * (18. + expected_inc), "B": 5.}


@pytest.mark.parametrize("frozen,live", [(60., 40.), (100., 0.), (110., 0.)])
def test_frozen(frozen, live):
    b = replace(fixture()[0], opens={"B": 100.})
    books = [{"A": frozen}, {"B": 60.}, {"B": -10.}]
    q = a.cap_gross(books, a.net(books), b, 10000.)
    assert q["A"] == frozen and q.get("B", 0.) == pytest.approx(live)


def test_net_fee_and_latch():
    tape = fixture()
    signals = {T: {"A": .12}, T+DAY: {"A": -.10}}
    run = a.run(tape, signals, fee=.001)
    assert run.flows[1][2] == pytest.approx(run.snaps[1].sizing*.1*.001)
    tape[1].close["A"] = 400.
    tape[1].high["A"] = 400.
    result = a.run(tape, {T: {"A": -.1}, T+DAY: {"B": .12}})
    assert result.leg["trips"] == 1 and all(not snap.qty for snap in result.snaps[1:])


def test_book_and_curve_reconcile():
    tape = fixture()
    signals = {T: {"A": .1}, T+DAY: {"A": .03}}
    frames, values = [], []
    for i, b in enumerate(tape):
        b.mark["B"] = 100. + i
        b.close["B"] = 101. + i
        b.mark["A"] = 100. + i*.5
        b.close["A"] = 100. + (i+1)*.5
        frames.append(a.Frame(10000.+i*5, {"B": 5.}, {}))
        if i%6 == 5:
            values.append(10000.+(i+1)*5)
    xs = a.run(tape, signals, fee=0., raw=True)
    v = a.leg(xs.leg["_dates"], values, True)
    curve = a.curve(v, xs.leg, .3, raw=True)
    ledger = a.run(tape, signals, fee=0., raw=True, shared=(frames, xs.snaps, .3))
    assert np.max(np.abs(np.subtract(curve["_eq"], ledger.leg["_eq"]))) < 1e-10
    assert a.combine(a.Frame(1., {"A": -3.}, {}), a.Snapshot(1., {"A": 3., "B": 2.}, 1.), 1., 1.) == {"B": 2.}
    with pytest.raises(ValueError):
        a.curve(a.leg(v["_dates"], values, False), xs.leg, .3)


def test_proxy_strict_cross_fallback_and_reversal():
    tape = fixture()
    b = tape[0]
    assert a.proxy_fill(2., b, "A", 0) == (False, pytest.approx(100.1*1.0005))
    assert a.proxy_fill(-2., b, "A", 0) == (False, pytest.approx(99.9*.9995))
    b.low["A"] = 99.
    assert a.proxy_fill(2., b, "A", 5) == (True, pytest.approx(99.95))
    b.events["A"] = [a.Event(T+1, T, T+1, .01), a.Event(T+3600000, T+3600000, T+3600000, -.01)]
    before, after = {"A": 2.}, {"A": -3.}
    assert a.settlement(b, before, after, {"A": "guard"}) == 5.
    assert a.settlement(b, before, after, {"A": "late"}) == 0.
    run = a.run(tape, {T: {"A": .1}, T+DAY: {"A": -.125}}, proxy=(5, False))
    assert run.counts["orders"] == 3 and run.counts["hits"] == 1


@pytest.mark.parametrize("zero", [0., -1.])
def test_bankrupt(zero):
    r = a.margin(zero, 0., 1.)
    assert r == dict(mmr=None, free_margin_ratio=None, margin_status="BANKRUPT")
    assert not a.margin_ok(r)
    assert a.strict(c.canonical(r)) == r
    assert a.margin(100., -10., 30.)["mmr"] == pytest.approx(.75/(99.915-10))
    with pytest.raises(ValueError):
        a.margin(math.inf, 1., 1.)


def test_heaviest_and_pre_shock_denominator():
    tape = fixture()
    snaps = [a.Snapshot(10000., {"A": 10., "B": -10.}, 10000.)]*4
    assert a.heaviest(tape, snaps, 1) == (0, "A", .1)
    s = a.shock_day(tape, snaps[0], 0, "B", 1.)
    assert s["min_ratio"] == (10000.-1000.-4.)/10000.
    assert a.shock_day(tape, snaps[0], 0, None, None)["min_ratio"] == .95


def passing():
    stress = {k: dict(bankrupt=False, min_ratio=.21) for k in ("short100", "long90")}
    m1 = dict(A1=dict(recent=.01, periods={f"{y}Q{q}": dict(ret=.01 if q<3 else -.001)
                                          for y in (2025, 2026) for q in range(1, 5)}),
              A4=stress, A5={"BF85_MM2.5": a.margin(100., 0., 100.)})
    row = dict(M2_SHARED_LEDGER=dict(A4=deepcopy(stress)),
               A2={"NORMAL_V7": a.breakeven(lambda b: 12.-b)},
               joint={k: dict(cagr=.1, mdd=.20, start="2021-01-04", end=c.END,
                              days=2159, calmar=1.) for k in a.g.SHORT},
               sample={k: dict(runs=5000, delta_p95=-1., delta_p99=-1., delta_trip=0.)
                       for k in a.g.POOLS})
    return m1, row


def test_root_and_exact_point():
    m, r = passing()
    assert not a.gates(m, r)
    case = a.breakeven(lambda v: 11.999-v)
    assert case["breakeven_bps"] == 12 and case["delta12"] < 0
    r["A2"]["NORMAL_V7"] = case
    assert "G2" in a.gates(m, r)
    assert a.breakeven(lambda b: -b)["breakeven_bps"] == 0.
    assert a.breakeven(lambda b: 1.)["breakeven_bps"] == "GT_40"
    assert a.breakeven(lambda b: (b-3.)*(b-6.))["breakeven_bps"] == 3.


@pytest.mark.parametrize("bad", [True, False, None, math.nan, math.inf, -math.inf, "0"])
def test_bad_fields_fail_closed(bad):
    m, r = passing()
    m["A1"]["periods"]["2026Q4"]["ret"] = bad
    r["A2"]["NORMAL_V7"]["delta12"] = bad
    r["sample"]["PIT"]["delta_trip"] = bad
    m["A4"]["long90"]["min_ratio"] = bad
    m["A5"]["BF85_MM2.5"]["mmr"] = bad
    assert set(a.gates(m, r)) == {"G1", "G2", "G3", "G4", "G5"}


def test_gate_boundaries_and_missing_sample():
    m, r = passing()
    m["A1"]["recent"] = 0.
    r["sample"].pop("PIT")
    r["M2_SHARED_LEDGER"]["A4"]["short100"]["min_ratio"] = .2
    m["A5"]["BF85_MM2.5"]["free_margin_ratio"] = .4
    assert set(a.gates(m, r)) == {"G1", "G3", "G4", "G5"}
    m, r = passing()
    r["joint"]["PIT_59"]["days"] -= 1
    m["A5"]["BF85_MM2.5"]["mmr"] = .25
    assert set(a.gates(m, r)) == {"G3", "G5"}


def test_no_splicing_and_tie_break():
    rows = {k: passing()[1] for k in ("B", "A")}
    for i, r in enumerate(rows.values()):
        r["failed"] = {f"G{i+1}": "未通过"}
    assert a.choose(rows) is None
    for r in rows.values():
        r["failed"] = {}
    assert a.choose(rows) == "A"
    rows["B"]["A2"]["NORMAL_V7"] = a.breakeven(lambda b: 1.)
    assert a.choose(rows) == "B"
    rows["A"]["joint"]["PIT_59"]["calmar"] = 2.
    assert a.choose(rows) == "A"
    rows["B"]["sample"]["PIT"]["delta_p99"] = -2.
    assert a.choose(rows) == "B"


@pytest.mark.parametrize("text", ['{"x":1,"x":2}', '{"a":{"b":1,"b":2}}', 'NaN', 'Infinity', '1e999'])
def test_strict_json(text):
    with pytest.raises(ValueError):
        a.strict(text)


def test_verification_read_only(scratch, monkeypatch):
    path, doc = scratch/"result.json", scratch/"report.md"
    monkeypatch.setattr(a, "report", lambda _: "无胜出者")
    payload = {"winner": None, "verdict": "No-Go"}
    a.publish(payload, False, path, doc)
    a.publish(payload, True, path, doc)
    for f in (path, doc):
        original = f.read_bytes()
        f.write_bytes(original+b" ")
        digest = sha256(f.read_bytes()).digest()
        with pytest.raises(ValueError):
            a.publish(payload, True, path, doc)
        assert digest == sha256(f.read_bytes()).digest()
        f.write_bytes(original)


def test_fallback_new_position_starts_at_four():
    tape = fixture(2)
    tape[1].mark["A"] = 150.
    tape[1].close["A"] = 151.
    for b in tape[2:]:
        b.mark["A"] = b.close["A"] = 151.
    r = a.run(tape, {T: {"A": .10}}, proxy=(0, False), audit=False)
    # 10 单位仅获得下一柱 150 至 151 的收益。
    assert r.leg["_eq"][0] == pytest.approx(10000 + 10 - 10*(100.1*1.0005-100))


def test_gap_sample_precedes_due_close():
    tape = fixture()
    for b in tape[18:]:
        b.mark["A"] = b.close["A"] = b.low["A"] = b.high["A"] = 50.
    r = a.run(tape, {T: {"A": .1}}, fee=0.)
    assert r.snaps[-1].qty == {}
    assert r.risk.minimum == .95


def test_missing_fields_and_uncontrolled_sampler():
    m, r = passing()
    del r["joint"]["Q4_59"]["mdd"]
    assert set(a.gates(m, r)) == {"G3"}
    sampler = a.g.Sampling(1)
    with pytest.raises(ValueError):
        controlled = a.leg(a.DATES, [10000.] * len(a.DATES), False)
        sampler.paths(dict(us=controlled, crypto=controlled, joint={}))
