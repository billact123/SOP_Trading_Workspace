"""方向 B 第一阶段。正式 JSON 尚未生成时也必须能独立运行。"""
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
    return {(m, p): b.us_run(data, p, m) for m in MODELS for p in POOLS}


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
    for model in MODELS:
        for pool in POOLS:
            if b.ref.US_START[pool] > cut:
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
