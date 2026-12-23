"""方向 C 的因果性、账户约束、机械门槛和独立复核测试。"""
from copy import deepcopy
from dataclasses import asdict, replace
import math
from types import SimpleNamespace

import numpy as np
import pytest

if __package__:
    from . import run_dir_c_crypto_pit_expansion as c
else:
    import run_dir_c_crypto_pit_expansion as c

d, cr, H, DAY = c.d, c.cr, c.H4, c.DAY
A, B, C = c.CENTERS
T = d.ms("2021-01-01")


def bar(t, px=100., vol=10.):
    ds = c.date(t)
    return cr.CrBar4H(t, t+H-1, px, px+1, px-1, px, vol,
                      int(ds.replace("-", "")), ds, False)


@pytest.fixture(scope="module")
def market():
    return c.load_market()


def test_native():
    result = c.certify_native(c.ref.load_crypto_bundle(), cr.load_all_clean_us_data())
    assert set(result) == {"BASE", "BASE_A1"}
    for rows in result.values():
        assert set(rows) == {"OOS6", "CORE6", *c.g.SHORT, *c.g.LONG}
        assert all(r["max_abs_diff"] == 0. for r in rows.values())
        assert rows["CORE6"]["end"] == "2026-12-03"
        assert rows["OOS6"]["end"] == "2020-12-31"


def test_complete_days():
    bars = [bar(T+i*H, 100.+i) for i in range(66*6)]
    btc = c.complete(bars)[0]
    for bad in (dict(volume=0.), dict(open=math.nan), dict(close=math.inf), dict(low=0.),
                dict(high=1.), dict(close_ms=T+H-2), dict(open_ms=T+1)):
        assert not c.complete([replace(bars[0], **bad)] + bars[1:6])[0]
    assert not c.complete(bars[1:6])[0]
    coins = {s: c.coin(s, bars, btc) for s in ("Z", "A")}
    assert not c.ranking(coins, T+64*DAY-1)
    rank = c.ranking(coins, T+64*DAY)
    assert list(rank) == ["A", "Z"]
    assert rank["A"][0] == sum(b.volume*b.close for b in bars[34*6:64*6])/30
    assert c.ranking(coins, T+64*DAY+5*H) == rank
    gap = {"Z": c.coin("Z", bars[1:], btc)}
    assert not c.ranking(gap, T+64*DAY)
    assert c.ranking(gap, T+65*DAY)


def test_funding():
    hour = H // 4
    times = [T, T+hour, T+2*hour, T+H+60000, T+2*H-60000, T+4*H]
    f = c.funding_events(times, [1., 2., 3., 4., 5., 6.], T+4*H)
    assert f == {T-H: [1.], T: [2., 3., 4.], T+H: [5.], T+3*H: [6.]}
    with pytest.raises(ValueError):
        c.funding_events([T, T+1], [1., 2.], T)
    x = c.Cross(C, 0.)
    x.batches[0]["A"] = 1
    x.close_bar({"A": bar(T)}, {}, {"A": f}, T, {"A": 100.})
    assert x.funding == 900.
    x.liquidate({"A": 100})
    x.close_bar({}, {}, {"A": f}, T+H, {})
    assert x.funding == 900.


def test_ton(market):
    s = "TONUSDT"
    t = d.ms("2026-06-23T12:00")
    cd = market.coins[s]
    assert market.info[s]["zero_total"] == 1056
    assert market.info[s]["zero_used"] == 975
    assert t-H in cd.idx4h and t not in cd.idx4h
    assert t in cd.opens and t+H not in cd.opens
    assert t//DAY*DAY not in cd.keys
    assert s in market.ranks[t//DAY*DAY]
    x = c.Cross(C, .00075)
    x.batches[0][s] = 2.
    assert x.close_bar({}, {s: 3.}, {s: {}}, t, {}) == x.eq == 3000.
    x.rebalance(0, {}, {}, 1.)
    assert x.batches[0][s] == 2.
    x.rebalance(0, {}, {s: 100.}, 1.)
    assert not x.batches[0] and x.cost > 0.


@pytest.fixture(scope="module")
def spot():
    return c.load_market(oos=True)


@pytest.mark.parametrize("plan", [A, B, C])
def test_oos18_pending(spot, plan):
    r = c.replay(spot, plan, trace=True)
    cases = [("2019-11-13", "BNBUSDT", 20.97970)]
    if plan != C:
        cases.append(("2018-11-14", "XLMUSDT", .26121))
    for date, sym, price in cases:
        t = d.ms(date)
        cd = spot.coins[sym]
        assert cd.opens[t] == price and t not in cd.idx4h and t not in cd.keys
        step = spot.times.index(t)
        assert any(o.sym == sym and o.time == t-H for o in r["_trace"][step-1][1])
        fill, = [o for o in r["_journal"].orders if o["time"] == t and o["sym"] == sym]
        assert fill["amount"] > 0 and fill["amount"]/fill["qty"] == pytest.approx(price)
        assert not any(o.sym == sym for o in r["_trace"][step][1])


def test_oos18_due_batches(spot):
    history = c.replay(spot, C, trace=True)["_trace"]
    for date in ("2018-11-14", "2019-03-12", "2019-05-15", "2019-08-15",
                 "2019-11-13", "2019-11-25", "2020-04-25", "2020-06-28"):
        t = d.ms(date)
        step = spot.times.index(t)
        prices = {s: cd.opens[t] for s, cd in spot.coins.items() if t in cd.opens}
        assert prices and all(t not in cd.idx4h for cd in spot.coins.values())
        before, after = history[step-1][-1], history[step][-1]
        due = step // 6 % C.rebal_days
        assert [i for i in range(C.rebal_days) if before[i] != after[i]] == [due]
        amounts = {s: q * prices[s] for s, q in after[due]}
        gross = sum(map(abs, amounts.values()))
        assert len(amounts) == 6 and gross > 0
        assert {s: v/gross for s, v in amounts.items()} == pytest.approx(
            c.targets(spot.ranks[t], prices, C))


@pytest.mark.parametrize("plan", [A, B, C])
def test_oos18_btc_short_bar_stop(spot, plan):
    t = d.ms("2020-12-21T12:00")
    cd = spot.coins["BTCUSDT"]
    assert cd.opens[t] == 22646.70 and t not in cd.idx4h
    assert t//DAY*DAY not in cd.keys
    r = c.replay(spot, plan)
    exits = [x for x in r["_journal"].exits if x["sym"] == "BTCUSDT"
             and x["start"] == d.ms("2020-12-15T04:00")]
    assert exits
    for x in exits:
        assert x["d"] == 1 and x["tag"] == "SL_HIT"
        assert x["time"] == 1608558440521  # 实际收柱 13:47:20.521 UTC
        assert x["ex"] == pytest.approx(22264.017021 * (1-.002), abs=1e-6)


def test_oos18_open_invariance(monkeypatch, spot):
    # 从真实残柱构造足时对照，再逐项破坏收盘字段，重建索引并回放相同历史。
    t = d.ms("2019-11-13")
    step = spot.times.index(t)
    raw = {s: cr.load_crypto_4h_csv(c.SPOT / f"oos18_{s}_4h.csv") for s in spot.coins}
    prefixes = {s: [b for b in rows if b.open_ms < t] for s, rows in raw.items()}
    original = {s: next(b for b in rows if b.open_ms == t) for s, rows in raw.items()}
    assert all(b.close_ms == t+H//2-1 for b in original.values())

    def snapshot(m):
        prices = {s: cd.opens[t] for s, cd in m.coins.items()}
        r = c.replay(replace(m, times=m.times[:step+1]), C, trace=True)
        fill, = [o for o in r["_journal"].orders if o["time"] == t and o["sym"] == "BNBUSDT"]
        batch = r["_trace"][-1][-1][step // 6 % C.rebal_days]
        assert batch and fill["amount"]/fill["qty"] == pytest.approx(20.97970)
        return fill, prices, c.targets(m.ranks[t], prices, C), batch

    expected = snapshot(spot)
    for change in ({}, {"high": 0.}, {"low": 0.}, {"close": math.nan}, {"volume": 0.},
                   {"close_ms": t+DAY}):
        def load(path):
            s = path.name[6:-7]
            full = replace(original[s], close_ms=t+H-1)
            return prefixes[s] + [replace(full, **change)]

        monkeypatch.setattr(cr, "load_crypto_4h_csv", load)
        m = c.load_market(oos=True, end="2019-11-13")
        assert all((t in cd.idx4h) == (not change) for cd in m.coins.values())
        assert snapshot(m) == expected


@pytest.mark.parametrize("cut", ["2023-06-30", "2024-12-31"])
def test_physical_prefix(market, tmp_path, cut):
    limit = d.ms(cut) + DAY
    (tmp_path/"manifest.json").write_bytes((c.PIT/"manifest.json").read_bytes())
    for path in c.PIT.glob("*.csv"):
        rates = path.name.startswith("funding_")
        with path.open("rb") as source, (tmp_path/path.name).open("wb") as dest:
            dest.write(next(source))
            for row in source:
                t = int(row.split(b",", 1)[0])
                if (c.settlement(t) > limit if rates else t >= limit):
                    break
                dest.write(row)
    short = c.load_market(end=cut, root=tmp_path, truncated=True)
    assert short.times[-1] == limit-H
    assert all(t < limit for events in short.events.values() for t in events)
    for p in c.CENTERS:
        a, b = c.replay(market, p, trace=True), c.replay(short, p, trace=True)
        n = len(short.times)
        assert a["_times"][:n] == b["_times"]
        for key in ("_4h_eq", "_trace"):
            assert a[key][:n] == b[key]
        for key in ("orders", "exits"):
            expected = [x for x in getattr(a["_journal"], key) if x["time"] < limit]
            assert expected == getattr(b["_journal"], key)


def order(s, direction=1, t=T-H, dist=4.):
    return d.Signal(s, t, direction, dist/2, 100.-direction*dist, (0,), 1., "DC")


@pytest.mark.parametrize("slots,same", [(4, 3), (6, 5), (8, 6)])
def test_real_slots(slots, same):
    p = replace(A, slots=slots)
    assert p.limits == (slots, same, slots)
    book, log = {}, d.Journal()

    def enter(s, direction):
        c.admit(book, log, order(s, direction), 100., T, 1, 10000., d.crypto_cfg(), p, 1.)

    for i in range(same):
        enter(str(i), 1)
    enter("同向超限", 1)
    assert len(book) == same
    for i in range(same, slots):
        enter(str(i), -1)
    enter("总数超限", -1)
    assert len(book) == len(log.orders) == slots
    assert all(pos.eng == "DC" for pos in book.values())


def test_leverage():
    book, log = {}, d.Journal()
    for i in range(8):
        c.admit(book, log, order(str(i), (-1)**i, dist=1.), 100., T, 1,
                10000., d.crypto_cfg(), B, 1.)
    assert max(x.notional for x in book.values()) == 7140.
    assert sum(x.notional for x in book.values()) == 30000.
    assert len(book) == 5


def synthetic(times, symbols):
    coins = {}
    for s in symbols:
        bars = [bar(t) for t in times]
        coins[s] = SimpleNamespace(sym=s, b4h=bars, idx4h={t: i for i, t in enumerate(times)},
                                   opens={t: 100. for t in times}, short_bars={}, atr14=[2.]*len(times))
    ranks = {t: {s: (10., i, 1.) for i, s in enumerate(symbols)} for t in times if t % DAY == 0}
    return c.Market(coins, {}, {s: {} for s in symbols}, times, ranks, {})


def signal(cd, i, p, *args):
    if not p:
        return order(cd.sym, t=cd.b4h[i].open_ms)


@pytest.mark.parametrize("price", [90., 102.])
def test_incomplete_position_marks(monkeypatch, price):
    times = [T, T+H, T+2*H]
    m = synthetic(times, ["X"])
    monkeypatch.setattr(d, "crypto_signal", signal)
    rows = [bar(T), bar(T+H), replace(bar(T+2*H, price), low=1., close=5.)]
    for change in ({"volume": 0.}, {"close_ms": T+3*H-2}):
        cd = c.coin("X", rows[:2]+[replace(rows[-1], **change)], [])
        m.coins["X"] = cd
        r = c.replay(m, A)
        if price == 90.:
            exit_row, = r["_journal"].exits
            assert exit_row["tag"] == "SL_GAP" and exit_row["ex"] == price*(1-.002)
        elif "close_ms" in change:
            exit_row, = r["_journal"].exits
            assert exit_row["tag"] == "SL_HIT" and exit_row["ex"] == 96.*(1-.002)
            assert exit_row["time"] == change["close_ms"]
        else:
            assert not r["_journal"].exits and r["_4h_eq"][-1] == 10000.
        x = c.Cross(C, 0.)
        x.batches[0]["X"] = 2.
        x.eq += 2.*(price-100.)
        x.close_bar({}, {"X": 100.}, m.events, T+2*H, {"X": price})
        assert x.eq == 3000.


@pytest.mark.parametrize("direction", [1, -1])
def test_short_bar_take_profit(monkeypatch, direction):
    times = [T, T+H, T+2*H]
    m = synthetic(times, ["X"])
    monkeypatch.setattr(d, "crypto_signal", lambda cd, i, p, *a:
                        replace(order("X", direction, T), eng="V6") if i == 0 else None)
    short = replace(bar(times[-1]), close_ms=T+2*H+1000,
                    high=106. if direction > 0 else 101., low=99. if direction > 0 else 94.)
    m.coins["X"] = c.coin("X", [bar(T), bar(T+H), short], [])
    exit_row, = c.replay(m, A)["_journal"].exits
    assert exit_row["tag"] == "TP" and exit_row["time"] == short.close_ms
    assert exit_row["ex"] == pytest.approx(100. + direction*4.6)


def test_short_bar_no_close_actions(monkeypatch):
    times = list(range(T, T+DAY, H))
    m = synthetic(times, ["X"])
    rows = [bar(t) for t in times]
    rows[-1] = replace(rows[-1], high=110., close=105., close_ms=T+DAY-2)
    cd = m.coins["X"] = c.coin("X", rows, [])
    assert not cd.keys and times[-1] not in cd.idx4h
    trails, signals = [], []

    def record_signal(coin, i, p, *args):
        signals.append(i)
        return signal(coin, i, p)

    monkeypatch.setattr(d, "crypto_signal", record_signal)
    monkeypatch.setattr(c.g, "trail", lambda *args: trails.append(args[-1]))
    r = c.replay(m, A, trace=True)
    assert not r["_journal"].exits and r["_4h_eq"][-1] == 10000.
    assert trails == [1, 2, 3, 4] and signals == [0, 4]
    assert not r["_trace"][-1][1]


def test_invalid_short_bar():
    short = replace(bar(T), close_ms=T+H-2)
    for change in (dict(volume=0.), dict(volume=-1.), dict(volume=math.inf),
                   dict(low=0.), dict(high=math.inf), dict(close=math.nan),
                   dict(low=100.5), dict(close=102.), dict(close_ms=T-1)):
        cd = c.coin("X", [replace(short, **change), bar(T+H)], [])
        assert T not in cd.short_bars


def test_month_rollover(monkeypatch):
    t = d.ms("2021-02-01")
    market = synthetic(list(range(t-DAY, t+DAY, H)), ["X", "Y", "Z"])
    market.ranks[t] = {"Z": (1., 1., 1.)}
    monkeypatch.setattr(d, "crypto_signal", lambda cd, i, p, *a:
                        signal(cd, i, p) if cd.sym == "X" or i == 5 else None)
    del market.coins["X"].idx4h[t+H]
    del market.coins["X"].opens[t+H]
    market.coins["X"].b4h[8] = bar(t+2*H, 90.)
    market.coins["X"].opens[t+2*H] = 90.
    r = c.replay(market, replace(A, k=2), trace=True)
    assert [x["sym"] for x in r["_journal"].orders] == ["X"]
    assert r["_trace"][5][1][0].sym == "Y"
    assert r["_4h_eq"][6] == r["_4h_eq"][7] == 10000.
    assert r["_journal"].exits[0]["time"] == t+3*H-1
    assert r["_journal"].exits[0]["tag"] == "SL_GAP"


def test_cross_extremes_and_transfer():
    assert c.transfer(8000, 2000, .3, 7500, 0) == 500
    assert c.transfer(6000, 4000, .3, 0, 0) == -1000
    assert c.transfer(6800, 3200, .3, 0, 0) == 0
    assert c.transfer(6500, 3500, .3, 0, 0) == -500
    x = c.Cross(C, 0.)
    x.batches[0]["X"], x.batches[1]["X"] = 5., -5.
    worst = x.close_bar({"X": bar(T)}, {}, {"X": {}}, T, {"X": 100.})
    assert worst == 2990. and x.eq == 3000.
    assert c.throttle(8200, 10000, d.crypto_cfg()) == .65
    assert c.throttle(7200, 10000, d.crypto_cfg()) == .35
    assert c.throttle(6000, 10000, d.crypto_cfg(raw=True)) == 1.
    assert not c.targets({"X": (1., 1., 1.)}, {"X": 100.}, C)


def test_coupled_feedback_and_latch(monkeypatch):
    times = list(range(T, T+4*DAY, H))
    m = synthetic(times, c.ref.CORE6)
    btc, eth = c.ref.CORE6[:2]
    monkeypatch.setattr(d, "crypto_signal", lambda cd, i, p, *a:
                        signal(cd, i, p) if (cd.sym, i) in [(btc, 0), (eth, 1)] else None)
    m.events[btc] = {T+H: [.8], T+7*H: [1.]}
    r = c.replay(m, C, trace=True, fee=0.)
    history = r["_trace"]
    assert history[0][2] == 10000.
    assert history[1][4] == .65
    assert r["_journal"].orders[1]["risk"] == pytest.approx(history[1][6]*.0143*.65)
    assert sum(abs(q)*100 for _, q in history[6][-1][1]) == pytest.approx(history[5][7]*.75*.65/3)
    assert history[6][-1][0] == history[0][-1][0]
    assert r["trips"] == 1 and not r["_active"]
    assert all(h[5] and not any(h[-1]) and not h[1] for h in history[7:])
    assert len(set(r["_4h_eq"][7:])) == 1
    assert all(x["tag"] == "BREAKER" and x["fees"] > 0 for x in r["_journal"].exits)
    assert r["min_total"] < 1 and r["min_xs"] < 1
    raw = c.replay(m, C, raw=True, trace=True, fee=0.)
    assert raw["trips"] == 0 and all(h[4] == 1 for h in raw["_trace"])


def fixture_row(p, defense=False):
    def pair(cagr, mdd):
        base = dict(start="2021-01-01", end=c.END, days=2162, trips=0, min_xs=1., min_total=1.)
        return dict(base=base, candidate=base.copy(), cagr=cagr, mdd=mdd, trips=0)

    main = pair(-.30, -.50) if defense else pair(.30, .20)
    joints = {k: pair(-.30, -1.) if defense else pair(.30, .20) for k in c.g.SHORT}
    joints.update({k: pair(-.30, -.50) if defense else pair(0., .4) for k in c.g.LONG})
    points = []
    for candidate in c.grid(p):
        values = {k: deepcopy(joints[k]) for k in c.g.SHORT}
        points.append(dict(params=asdict(candidate), joint=values))
    paths = dict(runs=5000, p_win=.85, delta_p50=-.50, delta_p95=-.50, delta_p99=-.50,
                 delta_trip=0., delta_median=-.30)
    return dict(params=asdict(p), us_error=0., joint=joints, main=main,
                oos=deepcopy(main) if defense else pair(0., .50), grid=points,
                friction={k: deepcopy(main) for k in c.cost_cases(p)},
                winner=dict(k=1, loss=.05), stress={k: paths.copy() for k in c.g.POOLS})


@pytest.mark.parametrize("p", c.CENTERS)
@pytest.mark.parametrize("defense", [True, False])
def test_thresholds(p, defense):
    row = fixture_row(p, defense)
    assert c.redlines(p, row, defense)["passed"]
    neighbors = [v for v in row["grid"] if v["params"] != asdict(p)]
    for pt in neighbors[:3]:
        pt["joint"]["Q4_59"].update(mdd=0., cagr=0.)
    result = c.redlines(p, row, defense)
    assert result["passed"] and result["votes"] == 8
    neighbors[3]["joint"]["PIT_59"].update(mdd=0., cagr=0.)
    result = c.redlines(p, row, defense)
    assert not result["passed"] and result["votes"] == 7
    row = fixture_row(p, defense)
    row["winner"]["loss"] = math.nextafter(.05, 1.)
    assert not c.redlines(p, row, defense)["gates"][4]
    row["stress"]["PIT"]["delta_trip"] = math.nextafter(0., 1.)
    assert not c.redlines(p, row, defense)["gates"][6]
    row["main"]["trips"] = row["main"]["candidate"]["trips"] = 1
    assert not c.redlines(p, row, defense)["gates"][3]


@pytest.mark.parametrize("defense", [False, True])
@pytest.mark.parametrize("field", ["min_xs", "min_total"])
def test_c2_oos_equity_gate(defense, field):
    row = fixture_row(C, defense)
    candidate = row["oos"]["candidate"]
    candidate.update(min_xs=.5, min_total=.5)
    candidate[field] = .20000000000000004
    assert c.redlines(C, row, defense)["passed"]

    del candidate[field]
    result = c.redlines(C, row, defense)
    assert not result["gates"][1] and not result["passed"]
    for value in (.20, .19999999999999998, None, math.nan, math.inf, -math.inf,
                  True, False, "0.5"):
        candidate[field] = value
        result = c.redlines(C, row, defense)
        assert not result["gates"][1] and not result["passed"], value


@pytest.mark.parametrize("defense", [False, True])
def test_c2_equity_type_checks(defense):
    row = fixture_row(C, defense)
    for gate, pair in [(3, row["main"]), (2, row["friction"]["SL40/XS15"])]:
        for field in ("min_xs", "min_total"):
            pair["candidate"][field] = True
            assert not c.redlines(C, row, defense)["gates"][gate]
            pair["candidate"][field] = 1
    assert c.redlines(C, row, defense)["passed"]


@pytest.mark.parametrize("plan", [A, B])
@pytest.mark.parametrize("defense", [False, True])
def test_c1_oos_ignores_equity_gate(plan, defense):
    row = fixture_row(plan, defense)
    expected = c.redlines(plan, row, defense)
    assert expected["passed"]
    candidate = row["oos"]["candidate"]
    candidate.update(min_xs=.1, min_total=.2)
    assert c.redlines(plan, row, defense) == expected
    del candidate["min_xs"], candidate["min_total"]
    assert c.redlines(plan, row, defense) == expected


def test_c2_oos_intrabar_recovery(monkeypatch, spot):
    original = c.replay(spot, C)
    load = cr.load_crypto_4h_csv

    def stress(path):
        rows = load(path)
        if path.name == "oos18_XLMUSDT_4h.csv":
            t = d.ms("2020-12-31T20:00")
            i = next(i for i, b in enumerate(rows) if b.open_ms == t)
            rows[i] = replace(rows[i], high=8*rows[i].open)
        return rows

    monkeypatch.setattr(cr, "load_crypto_4h_csv", stress)
    stressed = c.replay(c.load_market(oos=True), C)
    assert stressed["min_xs"] < .20 < original["min_xs"]
    assert stressed["min_total"] > .20
    assert stressed["_4h_eq"] == original["_4h_eq"]
    assert stressed["trips"] == original["trips"] == 0

    for defense in (False, True):
        row = fixture_row(C, defense)
        for side in ("base", "candidate"):
            row["oos"][side].update(start=c.OOS, end="2020-12-31", days=len(original["_dates"]))
        assert c.redlines(C, row, defense)["passed"]
        row["oos"]["candidate"].update(min_xs=stressed["min_xs"], min_total=stressed["min_total"])
        result = c.redlines(C, row, defense)
        assert result["gates"] == [True, False, True, True, True, True, True]
        assert not result["passed"]


def test_invalid_and_mixed_tracks():
    row = fixture_row(C)
    assert len(row["friction"]) == 4
    row["friction"]["SL40/XS15"]["candidate"]["min_xs"] = .20
    assert not c.redlines(C, row)["gates"][2]
    row = fixture_row(A)
    row["joint"]["PIT_89"]["cagr"] = math.nextafter(0., -1.)
    assert not c.redlines(A, row)["passed"]
    row = fixture_row(A)
    row["oos"] = fixture_row(A, True)["oos"]
    assert not any(c.redlines(A, row, track)["passed"] for track in [True, False])
    for bad in (math.nan, math.inf):
        row = fixture_row(A)
        row["joint"]["PIT_89"]["mdd"] = bad
        assert not c.redlines(A, row)["passed"]
    for mutate in (lambda x: x["friction"].pop("SL40"),
                   lambda x: x["grid"].__setitem__(0, x["grid"][1]),
                   lambda x: x["main"]["candidate"].update(days=0),
                   lambda x: x["main"]["base"].update(end="2026-12-03"),
                   lambda x: x.update(us_error=1e-16),
                   lambda x: x["stress"].clear()):
        row = fixture_row(B)
        mutate(row)
        assert not c.redlines(B, row)["passed"]


def scalar(returns, indices):
    nav, peak, val, dd = [1., 1.], [1., 1.], [6500., 3500.], [0., 0.]
    tripped = [False, False]
    high, mdd, count = 10000., 0., 0
    for i in indices:
        for k, (a, b, limit) in enumerate(((.15, .22, .35), (.18, .28, .40))):
            mult = 0. if tripped[k] else .35 if dd[k] >= b else .65 if dd[k] >= a else 1.
            factor = max(.01, 1 + mult * returns[i][k])
            nav[k] *= factor
            val[k] *= factor
            peak[k] = max(peak[k], nav[k])
            dd[k] = (peak[k] - nav[k]) / peak[k]
            tripped[k] |= dd[k] >= limit
        total = sum(val)
        diff = val[1] - total*.35
        shift = min(abs(diff), total*.15)
        if abs(val[1]/total-.35) >= .08 and shift >= 10:
            count += 1
            source = int(diff > 0)
            val[source] -= shift
            val[1-source] += shift-shift*.0005
        total = sum(val)
        high = max(high, total)
        mdd = max(mdd, (high-total)/high)
    return [total, mdd*100, *tripped, count]


def test_scalar_and_sampling():
    returns = np.random.default_rng(22).normal(0., .08, size=(90, 2))
    indices = d.block_indices(90, runs=7, horizon=120)
    assert np.array_equal(indices, d.block_indices(90, runs=7, horizon=120, seed=20261213))
    assert (np.diff(indices.reshape(-1, 30), axis=1) == 1).all()
    paths = d.simulate_paths(returns, indices)
    for i, idx in enumerate(indices):
        expected = scalar(returns, idx)
        assert [paths[k][i] for k in ("final", "mdd_pct", "us_trip", "cr_trip", "rebals")] == expected
    sampler = c.g.Sampling(2)
    pairs = [(c.date(T+i*DAY), u, 0., v, 0.) for i, (u, v) in enumerate(returns)]
    sample = {k: dict(_dates=["2021-01-01"], _cfg=cfg, trips=0)
              for k, cfg in (("us", d.us_cfg(raw=True)), ("crypto", d.crypto_cfg(raw=True)))}
    sample["joint"] = dict(_paired=pairs, apr=0.)
    sampler.paths(sample)
    shared = sampler.indices
    sampler.paths(sample)
    assert sampler.indices is shared
    sample["crypto"]["trips"] = 1
    with pytest.raises(ValueError):
        sampler.paths(sample)
    sample["crypto"]["trips"] = 0
    pairs.pop()
    with pytest.raises(ValueError):
        sampler.paths(sample)


def test_verify_independent(tmp_path):
    path = tmp_path/"fixture.json"
    real = dict(row=fixture_row(A), indices_sha256="123", go=True)
    path.write_text(c.canonical(c.package(real)), encoding="utf8")
    c.verify(path, real)
    for mutate in (lambda x: x["row"]["params"].update(k=99),
                   lambda x: x["row"]["main"].update(cagr=2.),
                   lambda x: x["row"]["grid"].pop(),
                   lambda x: x.update(indices_sha256="456"),
                   lambda x: x.update(go=False)):
        forged = deepcopy(real)
        mutate(forged)
        path.write_text(c.canonical(c.package(forged)), encoding="utf8")
        before = path.read_bytes()
        with pytest.raises(ValueError):
            c.verify(path, real)
        assert path.read_bytes() == before
