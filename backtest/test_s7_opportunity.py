"""第四阶段的时点、交易对照和决策一致性测试。"""
from collections import Counter
import csv
from datetime import datetime, timezone
import json
import shutil

import pytest

from backtest import s7_opportunity as study
from backtest.run_s7_opportunity import count, describe, summarize, table, without
from backtest.s7_counterfactuals import checksum, subset
from backtest.s7_opportunity_diagnostics import within_quarter
from backtest.s7_opportunity_trials import Experiment, TRIALS, compare
from backtest.s7_selection import DAY, Panel, SUPPLEMENT, engine, load_data, replay


def read(name):
    return list(csv.DictReader((study.OUT/name).read_text(encoding="utf-8-sig").splitlines()))


@pytest.fixture(scope="module")
def m():
    return study.market()


@pytest.fixture(scope="module")
def full(m):
    return {k: m.run(k) for k in [*study.NAMES, "STRICT"]}


@pytest.fixture(scope="module")
def trials():
    return list(map(json.loads, TRIALS.read_bytes().splitlines()))


def test_previous_rules(m, full):
    for method, mode in [("S7", "conditional"), ("STRICT", "strict")]:
        prior = replay(m.panel, mode, study.FIRST)
        actual = full[method]
        for k in ("_eq", "_dates", "_trade_log", "_entries", "_members"):
            assert prior[k] == actual[k]
        assert [e["swaps"] for e in prior["events"]] == [e["swaps"] for e in actual["events"]]
    assert not any(e["swaps"] for e in full["STRICT"]["events"])


def test_all_quarters(m, full):
    for code, r in full.items():
        assert len(r["events"]) == 108
        assert r["events"][0] == full["S7"]["events"][0]
        for i, e in enumerate(r["events"][1:], 1):
            assert e["before"] == r["events"][i-1]["after"]
            assert set(e["held"]) <= set(e["after"]) and len(e["after"]) == 28
            assert max(Counter(m.panel.sectors[s] for s in e["after"]).values()) <= 9
            assert m.index[e["as_of"]]+1 == m.index[e["effective"]]
            assert len(e["swaps"]) <= (2 if code in ("CAP2", "SOLO2") else 5)
            scores = m.features(e["as_of"], set(e["before"]))
            for pair in e["swaps"]:
                hits, solo = scores[pair["in_symbol"]]
                assert pair["in_symbol"] in e["pending"] and not pair["out_is_held"]
                assert pair["in_binance_vol_24h_m"] is pair["in_binance_spread_pct"] is None
                if pair["out_verdict"].startswith("🟡"):
                    assert pair["out_rank"] > 45 and pair["in_score"] > pair["out_score"]+3
                assert code != "TOP20" or pair["in_rank"] <= 20
                assert code != "ACTIVE" or hits
                assert code not in ("SOLO", "SOLO2") or solo
            for j in range(1, len(e["swaps"])+1):
                assert subset(e, (1 << j)-1, m.panel.sectors)
        assert all(signal < d and sym in m.valid[d] for d, sym, *_, signal in r["_entries"])


def test_lookback_boundary():
    test = study.Market.__new__(study.Market)
    test.days = list(range(128))
    test.index = {d: d for d in test.days}
    test.panel = type("Pool", (), {"stocks": ["A", "B"]})()
    test.history = {}
    test.valid = {day: set() for day in test.days}
    test.valid.update({0: {"A"}, 1: {"A"}, 126: {"A", "B"}, 127: {"A"}})
    assert test.features(126, {"B"})["A"] == (2, 1)
    assert test.features(126, set())["A"] == (2, 2)


def test_near_matches_original_without_solo(m, full):
    for e in full["S7"]["events"][1:]:
        inside, outside = m.panel.snapshot(e["as_of"], set(e["before"]), set(e["held"]))
        pending = [r for r in outside if r.symbol in e["pending"]]
        assert study.near(inside, list(reversed(pending)), {r.symbol: (0, 0) for r in pending}) == e["swaps"]
        target = study.near(inside, pending, m.features(e["as_of"], set(e["before"])))
        assert target == study.near(inside, list(reversed(pending)), m.features(e["as_of"], set(e["before"])))
        if target and target[0] != e["swaps"][0]:
            a, b = target[0], e["swaps"][0]
            assert a["out_symbol"] == b["out_symbol"]
            assert (a["in_rank"] <= 20) == (b["in_rank"] <= 20)
            assert a["in_score"] >= b["in_score"]-3


def test_independence_and_displacement():
    class Scenario:
        valid = {"1": {"X"}, "2": {"X", "Y"}}
        panel = type("Pool", (), {"sectors": {"X": "甲", "Y": "甲"}})()
    left = dict(_entries=[], _dates=["0", "1", "2"], _eq=[100., 101., 102.])
    right = dict(left, _entries=[("1", "X"), ("2", "X")])
    def result():
        return compare(Scenario, dict(in_symbol="X", in_sector="甲"), {"Y"}, {"X"},
                       left, right, "0", "1", "2")
    assert result()["independent"] == ["1"] and result()["same"] == ["2"]
    left["_entries"] = [("2", "Y")]
    assert not result()["independent"] and result()["lost"] == [("2", "Y")]


def test_coverage_and_cashflows(m, full, trials):
    actual = list(map(json.loads, (study.OUT/"decisions.jsonl").read_bytes().splitlines()))
    for k, rows in summarize(actual).items():
        assert (study.OUT/(k+".csv")).read_bytes() == table(rows)
    for k, r in full.items():
        assert [dict(method=k, **e) for e in r["events"]] == [e for e in actual if e["method"] == k]
    for t in trials:
        assert t["cutoff"] < t["start"] <= t["stop"]
        assert 0 <= t["solo"] <= t["recent"] <= 126
        if not t["testable"]:
            assert "bp" not in t and "independent" not in t
            continue
        assert all(t["start"] <= d <= t["stop"] for d, _ in t["added"]+t["lost"])
        assert set(t["independent"]) == (set() if t["lost"] else set(t["clear"]))
        assert set(t["clear"]) <= set(t["bought"]) and not set(t["clear"]) & set(t["same"])
        if t["method"] != "PROBE":
            assert t["complete4"] == (t["start"] < "2026")
            assert t["stop"] <= t["stop4"] <= study.CUTOFF
    assert count([t for t in trials if t["method"] == "S7"])["无效"] == 187
    assert count([t for t in trials if t["method"] == "PROBE" and t["complete"]])["可比"] == 433


def test_candidate_and_equal_quarter_matching(m, trials):
    rows = [t for t in trials if t["method"] == "PROBE"]
    assert len(rows) == len({(r["start"], r["sym"]) for r in rows}) == 478
    paired = [x for active in (False, True) for rank in (False, True)
              for x in within_quarter(trials, active, rank)]
    assert table(paired) == (study.OUT/"paired.csv").read_bytes()
    # 保留单一配对的季度，独立换入和逐对撤销的对照必须是同一组账户。
    s7 = Experiment(m, "S7")
    by_day = {e["effective"] for e in s7.events if len(e["swaps"]) == 1}
    pairs = {r["start"]: r for r in trials if r["method"] == "S7" and r["start"] in by_day}
    checks = 0
    for t in rows:
        if t["start"] in by_day and t["selected"]:
            for k in ("out", "bp", "added", "lost", "independent"):
                assert pairs[t["start"]][k] == t[k]
            checks += 1
    assert checks == len(by_day) > 0


def test_files_and_stresses(m, full):
    hashes = json.loads((study.OUT/"hashes.json").read_bytes())
    assert all(checksum((study.OUT/n).read_bytes()) == h for n, h in hashes.items())
    rows = read("performance.csv")
    for name in study.NAMES:
        assert {r["情景"] for r in rows if r["代码"] == name} == {
            "全期", "未修正原库", "早段", "近段", "滑点10基点", "剔除头部股", "联合2018", "联合2021"}
        record = next(r for r in rows if r["情景"] == "全期" and r["代码"] == name)
        assert describe(full[name], name, "全期")["净值校验"] == record["净值校验"]
    assert len(read("cohorts.csv")) == 22*len(study.NAMES)
    other = without(m, "TSLAUSDT")
    assert "TSLAUSDT" not in other.panel.stocks and "TSLAUSDT" in m.panel.stocks


def test_physical_cut(m, full, tmp_path):
    cut = "2022-06-30"
    ceiling = int(datetime.fromisoformat(cut).replace(tzinfo=timezone.utc).timestamp()*1000)+DAY
    folder = engine.cr.DATA_US_27Y
    shutil.copyfile(folder/"meta_27y.json", tmp_path/"meta_27y.json")
    for file in [*folder.glob("*.csv"), *SUPPLEMENT.glob("*.csv")]:
        with file.open("rb") as src, (tmp_path/file.name).open("xb") as dst:
            dst.write(next(src))
            for line in src:
                if line.strip() and int(line.split(b",", 1)[0]) < ceiling:
                    dst.write(line)
    short = study.Market(study.reset(Panel(load_data(engine.cr.load_all_clean_us_data(
        tmp_path, max_date_inclusive=cut), tmp_path, cut))))
    assert max(short.days) == cut
    assert short.valid == {d: v for d, v in m.valid.items() if d <= cut}
    for name, ref in full.items():
        actual = short.run(name, end=cut)
        n = len(actual["_dates"])
        assert actual["_eq"] == ref["_eq"][:n]
        assert actual["events"] == [e for e in ref["events"] if e["effective"] <= cut]
        assert actual["_entries"] == [e for e in ref["_entries"] if e[0] <= cut]
