"""方向 B 第二阶段。正式 JSON 尚未生成时也必须能独立运行。"""
import hashlib
import json
import math

import pytest

if __package__:
    from . import run_dir_b_us_alpha_expansion as b
else:
    import run_dir_b_us_alpha_expansion as b


MODELS = tuple(b.BASELINES.values())
POOLS = (b.Q4, b.PIT, b.LEGACY)
CUTS = ("2003-06-30", "2005-06-30", "2012-12-31", "2022-06-30")


@pytest.fixture(scope="module")
def data():
    return b.cr.load_all_clean_us_data()


@pytest.fixture(scope="module")
def full(data):
    return {(m, p): b.us_run(data, p, m) for m in (*MODELS, *b.CENTERS.values())
            for p in POOLS if m.code != b.B3 or p != b.LEGACY}


@pytest.fixture(scope="module")
def crypto():
    return b.crypto_accounts(b.ref.load_crypto_bundle())


def test_source_inventory(data):
    meta = b.input_metadata(data)
    assert meta["pools"] == {b.Q4: 34, b.PIT: 99, b.LEGACY: 50}
    assert len(meta["source_sha256"]) == 109 + 18
    assert not {"ROKUUSDT", "WBDUSDT"}.intersection(data)


@pytest.mark.parametrize("model", MODELS, ids=lambda m: m.code)
@pytest.mark.parametrize("pool", POOLS)
def test_baseline(data, full, model, pool):
    r = full[model, pool]
    control = b.reference_us(data, pool, model)
    assert set(b.check_us(control, r).values()) == {0.}
    assert r["trades"] > 0
    assert all(sig < day for day, _, _, _, _, sig in r["_entries"])
    assert all(t["start"] < t["end"] for t in r["_trade_log"])
    assert r["_eq"] != full[b.BASE if model == b.BASE_A1 else b.BASE_A1, pool]["_eq"]


@pytest.mark.parametrize("cut", CUTS)
def test_physical_prefix(full, cut):
    # 由 CSV 加载器截断原始柱并重新构建所有指标，禁止复用全量预计算结果。
    short = b.cr.load_all_clean_us_data(max_date_inclusive=cut)
    assert all(u.bars[-1]["date"] <= cut for u in short.values())
    for model in (*MODELS, *b.CENTERS.values()):
        for pool in POOLS:
            if (model, pool) not in full or b.ref.US_START[pool] > cut:
                continue
            original = full[model, pool]
            r = b.us_run(short, pool, model)
            n = sum(ds <= cut for ds in original["_dates"])
            assert 0 < n < len(original["_dates"])
            for k in ("_dates", "_eq", "_idle_frac"):
                assert r[k] == original[k][:n]
            assert r["_entries"] == [e for e in original["_entries"] if e[0] <= cut]
            assert r["_trade_log"] == [t for t in original["_trade_log"] if t["end"] <= cut]
            assert r["_members"] == {d: s for d, s in original["_members"].items() if d <= cut}
            if pool == b.PIT:
                assert r["diagnostics"]["rotations"] == [x for x in original["diagnostics"]["rotations"]
                                                          if x["date"] <= cut]
                assert r["_members"] and all(len(x) <= 30 for x in r["_members"].values())


def test_crypto_clocks_and_splice(crypto):
    accounts, audit = crypto
    for key in ("OOS6", "CORE6"):
        assert audit[key]["bars_4h"] > 0
        assert audit[key]["diff_by_field"] == dict(_dates=0., _times=0., _eq=0.,
                                                   _4h_eq=0., _free_frac=0.)
    short, long = accounts["59"][1], accounts["89"][1]
    n = audit["OOS6"]["days"]
    assert long["_dates"][0] == "2018-01-01"
    assert long["_dates"][n-1] == "2020-12-31"
    assert long["_dates"][n:] == short["_dates"]
    assert short["_dates"][0] == "2021-01-01"
    # 冻结算法先除后乘，拼接两日之间可能存在一个浮点尾差。
    factor = long["_eq"][n-1] / short["_eq"][0]
    assert long["_eq"][n:] == [v * factor for v in short["_eq"]]
    assert long["_free_frac"][n:] == short["_free_frac"]


@pytest.mark.parametrize("model", MODELS, ids=lambda m: m.code)
@pytest.mark.parametrize("pool", (b.Q4, b.PIT))
@pytest.mark.parametrize("term", ("59", "89"))
def test_independent_accounts(data, crypto, model, pool, term):
    start = b.TERMS[term]
    control, coins = crypto[0][term]
    us = b.us_run(data, pool, model, start=start, end=b.END)
    expected = b.reference_us(data, pool, model, start=start, end=b.END)
    b.check_us(expected, us)
    joint = b.joint(us, coins, start)
    other = b.cr.run_clean_joint(expected["_dates"], expected["_eq"], expected["_idle_frac"],
                                 control["_dates"], control["_eq"], control["_free_frac"], start)
    assert joint["_dates"] == other["_dates"]
    assert joint["_eq"] == other["_eq"]
    assert joint["rebal_count"] == other["rebal_count"]
    assert joint["_dates"][0] == us["_dates"][0] == ("2021-01-04" if term == "59" else "2018-01-02")
    assert joint["_dates"][-1] == "2026-12-03"
    assert joint["_eq"][0] == 10000.


@pytest.mark.parametrize("key,value", [
    ("_dates", []), ("_times", [2]), ("_eq", [math.inf]), ("_4h_eq", [math.nan]),
    ("_free_frac", [1e-16]), ("_eq", [1., 1.]), ("_4h_eq", [math.nextafter(1., 2.)]),
])
def test_reject_curve_drift(key, value):
    r = dict(_dates=["2021-01-01"], _times=[1], _eq=[1.], _4h_eq=[1.], _free_frac=[0.])
    with pytest.raises(ValueError):
        b.exact_curve(r, {**r, key: value}, idle="_free_frac", intraday=True)


def test_stop_timing_and_costs():
    p = b.Position("TEST", "A", "d1", 1, 100., 10., 10000., 2., 96., 100.)
    b.trail(p, 1, 200., 4., b.BASE_A1)
    assert (p.cur_sl, p.peak) == (96., 100.)
    b.trail(p, 2, 120., 4., b.BASE_A1)
    assert p.cur_sl == 120. - 3.5 * 3.
    b.trail(p, 3, 113., 5., b.BASE)
    assert p.cur_sl == 109.5
    cfg, log = b.legacy.us_cfg(), []
    proceeds = b.settle(p, 108., "d4", "SL_GAP", cfg, log)
    gross = 10. * (108. * (1 - cfg.slip_side))
    assert proceeds == gross - gross * cfg.fee_side
    assert log[0]["net"] == proceeds - 1000.5


@pytest.mark.parametrize("fault", ["clean", "missing", "number", "type", "extra", "duplicate", "nan"])
def test_verify_temporary_json(tmp_path, monkeypatch, fault):
    saved = tmp_path / "fixture.json"
    calls = []

    def calculate():
        calls.append(1)
        return {"baselines": {"BASE": {"max_abs_diff": 0.}}, "metadata": {"phase": "P1"}}

    fixture = calculate()
    calls.clear()
    if fault == "missing":
        del fixture["metadata"]
    elif fault == "extra":
        fixture["gates"] = {"go": True}
    elif fault in ("number", "type", "nan"):
        fixture["baselines"]["BASE"]["max_abs_diff"] = {
            "number": 1e-16, "type": False, "nan": math.nan}[fault]
    text = json.dumps(fixture)
    if fault == "duplicate":
        text = '{"metadata": {}, ' + text[1:]
    saved.write_text(text, encoding="utf-8")
    before = hashlib.sha256(saved.read_bytes()).hexdigest()
    monkeypatch.setattr(b, "recompute", calculate)
    monkeypatch.setattr(b, "RESULT", saved)
    monkeypatch.setattr("sys.argv", ["research", "--verify"])
    if fault == "clean":
        b.main()
    else:
        with pytest.raises(ValueError):
            b.main()
    assert calls == ([] if fault == "duplicate" else [1])
    assert hashlib.sha256(saved.read_bytes()).hexdigest() == before


def test_crypto_physical_prefix(crypto):
    cut = "2022-06-30"
    bundle = b.ref.load_crypto_bundle(max_date_inclusive=cut)
    # 截点前 SUI 尚无行情，不用全样本六币齐备的清单约束，也不向未来补柱。
    assert "SUIUSDT" not in bundle["coins_main"][40]
    partial = b.legacy.crypto_run(bundle)
    full = crypto[0]["59"][1]
    assert partial["_dates"][-1] == cut
    assert partial["_times"][-1] < b.legacy.ms("2022-07-01")
    for key in ("_dates", "_eq", "_free_frac", "_times", "_4h_eq"):
        n = len(partial[key])
        assert 0 < n < len(full[key])
        assert partial[key] == full[key][:n]


def test_registry_and_parameters():
    assert set(b.CENTERS) == {b.B1A, b.B1B, b.B2, b.B3}
    for code, m in b.CENTERS.items():
        points = b.grid(m)
        assert len(points) == len(set(points)) == 9
        assert points[4] == m
        assert all(x.cap == 1.5 and x.code == code for x in points)
    assert len({p for m in b.CENTERS.values() for p in b.grid(m) if p != m}) == 32


def stock(sym, dates, px=100.):
    bars = [dict(date=d, year=int(d[:4]), month=int(d[5:7]), open=px, close=px,
                 low=px - 1, high=px + 1, volume=100.) for d in dates]
    return b.cr.build_clean_us_sym(sym, sym, "stock", set(), bars)


def signal_stock():
    u = stock("X", [f"2021-01-{i:03}" for i in range(64)])
    u.close[-1] = 120.
    u.atr14[-1], u.ema50[-1], u.ema20[-1] = 3., 106., 110.
    u.bars[-1].update(open=108., close=120., low=108., high=132., volume=250.)
    return u


@pytest.mark.parametrize("code", [b.B1A, b.B1B, b.B2])
def test_secondary_requirements(code):
    m, u = b.CENTERS[code], signal_stock()

    def order(regime=2, spy=0.):
        return b.secondary(u, 63, "t", regime, spy, m, u.ema20)

    o = order()
    assert (o.eng, o.scale, o.sl, o.atr) == (m.engine, .75, 114., 3.)
    assert not order(0) and not order(spy=.21) and not order(spy=math.nan)
    u.atr14[-1] = 2.999
    assert not order()
    u.atr14[-1] = 3.
    if code == b.B2:
        assert order(1, .04) and not order(1, .06)
        for k, val in [("volume", 249.), ("open", 104.), ("high", 132.1)]:
            old = u.bars[-1][k]
            u.bars[-1][k] = val
            assert not order()
            u.bars[-1][k] = old
    else:
        assert not order(1)
        u.bars[-1]["open"] = 120.
        assert not order()
        u.bars[-1]["open"] = 108.
        u.ema20[-1] = 121.
        assert not order()
        u.ema20[-1] = 110.
        u.bars[-1]["low"] = 111.
        assert order()
        u.close[-2] = 110.
        assert not order()


@pytest.mark.parametrize("op,lo,hi,expected", [
    (95, 94, 120, (95, "SL_GAP")), (96, 94, 120, (96, "SL_GAP")),
    (112, 94, 115, (112, "TP_GAP")), (110, 94, 110, (110, "TP_GAP")),
    (100, 96, 110, (96, "SL_HIT")), (100, 95, 105, (96, "SL_HIT")),
    (100, 97, 110, (110, "TP_HIT")), (100, 97, 109, None),
])
def test_swing_exit_order(op, lo, hi, expected):
    p = b.Position("X", "B1B", "t", 1, 100., 10., 10000., 2., 96., 100., 110.)
    bar = dict(open=op, low=lo, high=hi)
    assert b.exit_order(p, 1, bar) is None
    b.trail(p, 2, 200., 1., b.CENTERS[b.B1B])
    assert p.cur_sl == 96.
    assert b.exit_order(p, 2, bar) == expected
    if expected:
        cfg, trades = b.legacy.us_cfg(), []
        proceeds = b.settle(p, expected[0], "t2", expected[1], cfg, trades)
        gross = 10 * (expected[0] * (1 - cfg.slip_side))
        assert proceeds == gross - gross * cfg.fee_side
        assert trades[0]["net"] == proceeds - 1000.5


DAYS = ["2021-01-04", "2021-01-05", "2021-01-06", "2021-04-01", "2021-04-02", "2021-04-05"]


def market(monkeypatch, symbols, primary, secondary=()):
    data = {s: stock(s, DAYS) for s in ("QQQUSDT", "VIX", "SPYUSDT", *symbols)}
    monkeypatch.setattr(b.ref, "make_us_pools", lambda _: {b.Q4: [data[s] for s in symbols],
                                                          b.PIT: [data[s] for s in symbols]})

    def issue(u, i, ds, eng, triggers, scale):
        if (u.symbol, i) in triggers:
            return b.legacy.Signal(u.symbol, ds, 1, 5., 90., (), .20, eng=eng, scale=scale)

    monkeypatch.setattr(b.legacy, "us_signal", lambda u, i, ds, *a: issue(u, i, ds, "A", primary, 1.))
    monkeypatch.setattr(b, "secondary", lambda u, i, ds, reg, spy, m, ema:
                        issue(u, i, ds, m.engine, secondary, m.risk_scale))
    return data


@pytest.mark.parametrize("code", [b.B1A, b.B1B, b.B2])
def test_matching_risk_and_trail(monkeypatch, code):
    data = market(monkeypatch, "X", [], [("X", 0)])
    u = data["X"]
    u.bars[1].update(low=50., high=150.)
    u.high[2], u.atr14[2] = 130., 10.
    u.bars[2].update(open=100., low=99., high=130.)
    r = b.us_run(data, b.Q4, b.CENTERS[code])
    day, sym, eng, entry, amount, signal = r["_entries"][0]
    assert (day, signal, eng) == (DAYS[1], DAYS[0], b.CENTERS[code].engine)
    assert entry == 100 * 1.0005
    # QQQ 补现金后按可负担金额取小，可能差一个浮点单位。
    target = r["_eq"][0] * .015 * .75 / (entry - 90) * entry
    assert math.nextafter(target, 0.) <= amount <= target
    t, = r["_trade_log"]
    if code == b.B1B:
        assert t["end"] == DAYS[2] and t["reason"] == "TP_HIT"
        assert t["exit"] == (entry + 2.5 * (entry - 90)) * .9995
    else:
        assert t["end"] == DAYS[3] and t["reason"] == "SL_GAP"
        assert t["exit"] == 100 * .9995


def test_conflict_slots_and_cross_cooldown(monkeypatch):
    data = market(monkeypatch, "ABCDE", [("A", 0), ("E", 0)], [(s, 0) for s in "ABCD"])
    r = b.us_run(data, b.Q4, b.CENTERS[b.B1A])
    assert [e[1:3] for e in r["_entries"]] == [("A", "A"), ("B", "B1A"), ("C", "B1A"), ("D", "B1A")]
    assert r["diagnostics"]["overlap"] == r["diagnostics"]["displaced_a"] == 1
    assert sum(e[4] for e in r["_entries"]) <= 10000
    data = market(monkeypatch, "X", [("X", 2), ("X", 3)], [("X", 0)])
    data["X"].bars[2]["low"] = 80
    r = b.us_run(data, b.Q4, b.CENTERS[b.B2])
    assert [(e[2], e[5]) for e in r["_entries"]] == [("B2", DAYS[0]), ("A", DAYS[3])]


@pytest.mark.parametrize("price", [91., 116.])
def test_risk_filter(monkeypatch, price):
    data = market(monkeypatch, "X", (), [("X", 0)])
    data["X"].bars[1]["open"] = price
    assert not b.us_run(data, b.Q4, b.CENTERS[b.B1B])["_entries"]


def test_ranking_buffer_and_dates():
    assert b.doubled_ranks(dict(a=1, b=2, c=2, d=3)) == dict(a=0, b=3, c=3, d=6)
    scores = {f"S{i:02}": 1. for i in reversed(range(36))}
    before = b.select_members(scores, set())
    assert before == {f"S{i:02}" for i in range(30)}
    after = b.select_members(scores, {"S34", "S35"})
    assert after == (before - {"S29"}) | {"S34"}
    assert b.select_members({"X": 0.}, {"Y"}) == {"X"}
    q = stock("Q", DAYS + ["2021-07-02", "2021-08-02", "2021-10-01"])
    assert b.rebalance_dates(q, "SA") == [DAYS[0], "2021-07-02"]
    assert b.rebalance_dates(q, "Q") == [DAYS[0], DAYS[3], "2021-07-02", "2021-10-01"]
    assert len(b.rebalance_dates(q, "M")) == 5


@pytest.mark.parametrize("day,prior,first,second,eligible,key,second_was_member", [
    ("2005-10-03", "2005-07-01", "BA_USDT", "GILDUSDT", 69, 268, True),
    ("2024-10-01", "2024-07-01", "LLYUSDT", "RTXUSDT", 99, 456, False),
])
def test_b3_real_buffer_boundary(data, full, day, prior, first, second, eligible, key, second_was_member):
    symbols = b.ref.make_us_pools(data)[b.PIT]
    spy = b.cr.build_clean_spy_r63(data["SPYUSDT"])
    scores = b.pit_scores(symbols, day, spy, .5)
    assert len(scores) == eligible
    assert scores[first] == scores[second] == key
    assert sorted(scores, key=lambda s: (-scores[s], s))[34:36] == [first, second]
    members = full[b.CENTERS[b.B3], b.PIT]["_members"]
    assert first in members[prior] and (second in members[prior]) == second_was_member
    assert first in members[day] and second not in members[day]


@pytest.mark.parametrize("weight,dv_order,rs_order,key", [
    (.25, "ABCDEF", "BCDAEF", 6),   # A (0, 3)，B (1, 0)
    (.50, "ABCDEF", "CDBAEF", 12),  # A (0, 3)，B (1, 2)
    (.75, "ACDBEF", "CDBAEF", 18),  # A (0, 3)，B (3, 2)
])
def test_b3_equal_scores_from_distinct_ranks(weight, dv_order, rs_order, key):
    dates = [f"2020-{i:03}" for i in range(64)]
    # 首柱只影响动量，后 63 柱的价格固定，成交额由成交量决定。
    symbols = [stock(s, dates) for s in "FEDCBA"]
    for u in symbols:
        u.close[0] = 100. - rs_order.index(u.symbol)
        u.vol[1:] = [1. + dv_order.index(u.symbol)] * 63
    scores = b.pit_scores(symbols, "2021-01-04", {dates[-1]: 0.}, weight)
    assert all(type(v) is int for v in scores.values())
    assert scores["A"] == scores["B"] == key
    # 另放入 29 个高分候选，最后一个名额必须按代码升序分给 A。
    leaders = {f"S{i}": key + 1 for i in range(29)}
    assert b.select_members({**leaders, "B": scores["B"], "A": scores["A"]}, set()) == set(leaders) | {"A"}


def test_b3_boundary_pending_order(data, monkeypatch):
    def replay():
        return b.us_run(data, b.PIT, b.CENTERS[b.B3], start="2005-07-01", end="2005-10-03")

    actual = replay()
    assert "GILDUSDT" in actual["_members"]["2005-07-01"]
    assert "GILDUSDT" not in actual["_members"]["2005-10-03"]
    assert actual["diagnostics"]["dropped"] == 1
    assert not any(e[:2] == ("2005-10-03", "GILDUSDT") for e in actual["_entries"])
    # 对照只冻结上期成分，确认同一笔真实挂单在保留资格时能够成交。
    monkeypatch.setattr(b, "rebalance_dates", lambda qqq, freq: ["2005-07-01"])
    frozen = replay()
    assert frozen["diagnostics"]["dropped"] == 0
    assert [(e[1], e[5]) for e in frozen["_entries"] if e[0] == "2005-10-03"] == [
        ("GILDUSDT", "2005-09-30")]


def test_strict_history_and_missing_bar():
    dates = [f"2020-{i:03}" for i in range(65)]
    u, v = stock("X", dates), stock("Y", dates[:-1])
    u.close[-1] = 1e9
    u.vol[0], u.vol[1] = 1e12, 1.
    v.close[-1] = 110.
    spy = {dates[-2]: .01}
    assert b.pit_scores([u, v], dates[-1], spy, .5) == {"X": 0, "Y": 8}
    assert not b.pit_scores([u], dates[-1], {}, .5)
    assert not b.pit_scores([u], dates[-2], {dates[-3]: 0.}, .5)
    u.vol[2] = math.nan
    assert b.pit_scores([u, v], dates[-1], spy, .25) == {"X": 6, "Y": 2}


def test_rebalance_pending_and_removed_position(monkeypatch):
    data = market(monkeypatch, "XYZ", [("X", 0), ("Y", 2), ("Z", 2), ("Z", 3)])
    monkeypatch.setattr(b, "pit_scores", lambda _, date, *args:
                        {"X": 1., "Y": 0.} if date == DAYS[0] else {"Z": 1.})
    u = data["X"]
    u.high[3], u.atr14[3], u.close[3] = 130., 10., 115.
    u.bars[3].update(high=130., close=115.)
    r = b.us_run(data, b.PIT, b.CENTERS[b.B3])
    assert [(e[1], e[0]) for e in r["_entries"]] == [("X", DAYS[1]), ("Z", DAYS[4])]
    assert r["diagnostics"]["dropped"] == 1
    assert r["_eq"][3] > r["_eq"][2]
    assert r["_trade_log"][0]["end"] == DAYS[4]
    assert r["_trade_log"][0]["reason"] == "SL_GAP"


def test_winner_engine_and_window():
    life = dict(sym="X", d=1, eng="A", start="b", end="d", net=10., equity=100.)
    base = {"_trade_log": [life] + [dict(life, net=0.) for _ in range(19)]}
    changes = {("X", 1, "A"): [("a", 5.), ("b", .04), ("d", .05), ("e", 7.)],
               ("X", 1, "B2"): [("c", .1)], ("X", -1, "A"): [("c", 9.)]}
    row = b.winner_check(base, {"_changes": changes})
    assert row["k"] == 1 and row["cross"] == .1 and row["native"] == .09
    assert not b.winner_pass(row)
    assert not b.winner_pass(b.winner_check({"_trade_log": []}, {"_changes": {}}))
    base["_trade_log"].append(dict(life, net=3.))
    assert b.winner_check(base, {"_changes": changes})["k"] == 2


def gate_inputs(code=b.B1A, defensive=False):
    model = b.CENTERS[code]
    labels = b.applicable(model)

    def delta(cagr=.01, mdd=0.):
        return dict(cagr=cagr, mdd=mdd, trips=0)

    short = delta(-.30, -1.) if defensive else delta(.30, .20)
    protect = delta(-.30, -.50) if defensive else delta()
    past = delta(-.30, -.50) if defensive else delta(0., .50)
    window = dict(sym="X", start="d1", end="d2", base=1., direction=1,
                  by_engine=dict(A=.95, B1A=0., B1B=0., B2=0.))
    winner = dict(n=20, k=1, base=1., native=.95, cross=0., loss=.05, windows=[window])
    stress = dict(runs=5000, p_win=.85, delta_trip=0., delta_median=-.30,
                  delta_p50=-.50, delta_p95=-.50, delta_p99=-.50 if defensive else 0.)
    points = [p for p in b.grid(model) if p != model]
    neighbors = []
    for i, point in enumerate(points):
        vote = delta(-.50, -1e-15) if defensive else delta(1e-15)
        neighbors.append(dict(model=b.asdict(point), joints={k+"_59": vote.copy() if i < 6 else delta(0.)
                                                             for k in labels}))
    return dict(model=model, defensive=defensive, crypto_error=0., neighbors=neighbors,
                q4_errors={b.Q4: 0., "Q4_59": 0., "Q4_89": 0.},
                joints={k+"_"+t: (short if t == "59" else past).copy() for k in labels for t in b.TERMS},
                legs={b.HISTORY if code == b.B3 else b.LEGACY: past.copy(), b.PIT: protect.copy()},
                winners={b.POOLS[k]: winner.copy() for k in labels},
                stress={k+"_59": stress.copy() for k in labels},
                friction={f"{k}_{f}+{s}": protect.copy() for k in labels for f, s in b.COSTS})


@pytest.mark.parametrize("code", list(b.CENTERS))
@pytest.mark.parametrize("defensive", [False, True])
def test_exact_thresholds_and_six_of_eight(code, defensive):
    args = gate_inputs(code, defensive)
    assert b.redlines(**args) == dict(gates=[True]*7, votes=6, go=True)
    assert not b.redlines(**args, baseline=b.BASE)["go"]
    args["neighbors"][0]["joints"]["PIT_59"].update(cagr=0., mdd=0.)
    assert b.redlines(**args)["votes"] == 5
    assert not b.redlines(**args)["go"]


@pytest.mark.parametrize("section,key,field,value,index", [
    ("joints", "Q4_59", "cagr", math.nextafter(.30, 0.), 1),
    ("joints", "PIT_59", "mdd", math.nextafter(.20, 1.), 1),
    ("joints", "PIT_89", "cagr", -1e-15, 1),
    ("legs", b.LEGACY, "trips", 1, 2),
    ("legs", b.LEGACY, "mdd", math.nextafter(.5, 1.), 2),
    ("friction", "Q4_5+15", "trips", 1, 3),
    ("friction", "PIT_10+10", "cagr", 0., 3),
    ("legs", b.PIT, "trips", 1, 4),
    ("legs", b.PIT, "cagr", 0., 4),
    ("winners", b.Q4, "loss", math.nextafter(.05, 1.), 5),
    ("winners", b.PIT, "windows", [], 5),
    ("stress", "PIT_59", "runs", 4999, 7),
    ("stress", "Q4_59", "delta_p99", 1e-16, 7),
    ("stress", "Q4_59", "delta_trip", 1e-16, 7),
    ("stress", "PIT_59", "p_win", math.nextafter(.85, 0.), 7),
])
def test_attack_rejections(section, key, field, value, index):
    args = gate_inputs()
    args[section][key][field] = value
    assert not b.redlines(**args)["gates"][index-1]


@pytest.mark.parametrize("section,key,field,value", [
    ("joints", "PIT_59", "mdd", math.nextafter(-1., 0.)),
    ("joints", "PIT_89", "mdd", math.nextafter(-.5, 0.)),
    ("legs", b.HISTORY, "trips", 1),
    ("legs", b.PIT, "cagr", math.nextafter(-.3, -1.)),
    ("friction", "PIT_5+15", "mdd", math.nextafter(-.5, 0.)),
    ("stress", "PIT_59", "delta_p50", math.nextafter(-.5, 0.)),
    ("stress", "PIT_59", "delta_p95", math.nextafter(-.5, 0.)),
    ("stress", "PIT_59", "delta_median", math.nextafter(-.30, -1.)),
])
def test_defense_rejections(section, key, field, value):
    args = gate_inputs(b.B3, True)
    args[section][key][field] = value
    assert not b.redlines(**args)["go"]


@pytest.mark.parametrize("fault", ["center", "duplicate", "missing", "nan", "inf", "empty",
                                   "crypto", "q4", "cross", "foreign"])
def test_invalid_inputs(fault):
    args = gate_inputs(b.B3)
    points = args["neighbors"]
    if fault == "center":
        points[0]["model"] = b.asdict(args["model"])
    elif fault == "duplicate":
        points[-1] = points[0]
    elif fault == "missing":
        del args["legs"][b.HISTORY]["trips"]
    elif fault == "nan":
        points[-1]["joints"]["PIT_59"]["cagr"] = math.nan
    elif fault == "inf":
        args["stress"]["PIT_59"]["delta_p50"] = math.inf
    elif fault == "empty":
        args["friction"].clear()
    elif fault == "crypto":
        args["crypto_error"] = 1e-20
    elif fault == "q4":
        args["q4_errors"]["Q4_89"] = 1e-20
    elif fault == "cross":
        points[0]["joints"]["PIT_59"].update(cagr=-.1, mdd=-.5)
    else:
        points[-1]["model"] = b.asdict(b.CENTERS[b.B2])
    assert not b.redlines(**args)["go"]


def test_shared_indices_and_raw_start(data, crypto, monkeypatch):
    coins = b.legacy.crypto_run(b.ref.load_crypto_bundle(), cfg=b.legacy.crypto_cfg(raw=True))
    sampler = b.Sampling()
    calls = []
    monkeypatch.setattr(b.legacy, "simulate_paths", lambda pairs, ix: calls.append(ix))
    for model, pool in [(b.BASE_A1, b.Q4), (b.CENTERS[b.B3], b.PIT)]:
        us = b.us_run(data, pool, model, start=b.TERMS["59"], end=b.END, raw=True)
        sampler.paths(us, coins)
    assert calls[0] is calls[1] and not calls[0].flags.writeable
    assert calls[0].shape == (5000, 1825)
    assert b.np.array_equal(calls[0], b.legacy.block_indices(sampler.meta["days"], seed=20261213))
    assert b.np.all(b.np.diff(calls[0][:, :1800].reshape(5000, 60, 30), axis=2) == 1)
    with pytest.raises(ValueError):
        sampler.paths(us, crypto[0]["59"][1])
    with pytest.raises(ValueError):
        sampler.paths({**us, "_dates": ["2018-01-02"]}, coins)
    sampler.meta["calendar_sha256"] = ""
    with pytest.raises(ValueError):
        sampler.paths(us, coins)


def test_q4_unchanged(data, crypto, full):
    assert full[b.BASE_A1, b.Q4]["_eq"] == full[b.CENTERS[b.B3], b.Q4]["_eq"]
    a, x = [b.combined(data, crypto[0], m, b.TERMS, ("Q4",)) for m in (b.BASE_A1, b.CENTERS[b.B3])]
    for k in ("Q4_59", "Q4_89"):
        assert max(b.exact_curve(a[k], x[k]).values()) == 0.
