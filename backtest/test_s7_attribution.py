"""S7 归因的归档核对、时点与独立资金校验。"""
from collections import Counter, defaultdict
import csv
from itertools import permutations
import json
import math

import pytest

from backtest import run_s7_attribution as study
from backtest.s7_counterfactuals import CASES, OUT, Replay, archive, engine, fills, subset
from backtest.s7_selection import replay


@pytest.fixture(scope="module")
def book():
    return Replay()


@pytest.fixture(scope="module")
def data():
    meta, events = archive()
    records = list(map(json.loads, CASES.read_bytes().splitlines()))
    return records, *study.analyse(records, meta, events)


def test_archive_and_rebuild(data):
    for name, content in study.compute().items():
        assert (OUT/name).read_bytes() == content
    records, pairs, trades, quarters = data
    assert (len(records), len(pairs), len(quarters)) == (90, 259, 107)
    assert len({p["编号"] for p in pairs}) == len(pairs)
    assert sum(len(r["scenarios"]) for r in records) == 1200
    assert [(r["effective"], r["skipped"]) for r in records if r["skipped"]] == [
        ("2024-10-01", [2, 6])]
    assert Counter(p["原股标记"] for p in pairs) == {"红牌": 165, "黄牌": 94}
    assert 0 < len(trades) and all(p["编号"] for p in trades)


def test_pending_and_missing():
    _, events = archive()
    rows = study.evidence(events)
    assert len(rows) == len({(r["截止日"], r["代码"]) for r in rows}) == 480
    assert sum(bool(r["拟换出"]) for r in rows) == 259
    assert not any("2026-05-28" <= r["截止日"] < "2026-06-01" for r in rows)
    late = [r for r in rows if r["证据分类"].startswith("推出后")]
    assert len(late) == 20 and {r["代码"] for r in late if r["拟换出"]} == {
        "PANW", "GE", "ETSY", "XYZ", "MSFT", "META", "SHOP", "U", "TMO"}
    assert all(r["当时可买卖"] is r["场内24小时美元成交额"] is r["买卖点差百分比"] is None
               and r["三项同时核实"] == "否" for r in rows)
    events[-1]["swaps"][0]["in_binance_vol_24h_m"] = 0
    with pytest.raises(ValueError, match="重新取证"):
        study.evidence(events)


def test_all_constraints(data):
    meta, events = archive()
    for e, row in zip((e for e in events if e["swaps"]), data[0], strict=True):
        n = len(e["swaps"])
        for mask in range(1 << n):
            names = subset(e, mask, meta["sectors"])
            if mask in row["skipped"]:
                assert names is None
                continue
            assert set(e["held"]) <= names and len(names) == 28
            assert max(Counter(meta["sectors"][s] for s in names).values()) <= 9
            assert (set(e["before"]) - names) == {
                p["out_symbol"] for i, p in enumerate(e["swaps"]) if mask & 1 << i}
        assert names == set(e["after"])


def test_non_additive_interaction():
    cases = {i: dict(nav=v, final=v*3, cagr=v/2) for i, v in enumerate([0., 4., 1., 9.])}
    result = study.allocations(cases, 2)
    assert [r["nav"] for r in result] == [6., 3.]
    assert [r["cagr"] for r in result] == [3., 1.5]
    cases.pop(2)
    assert [r["nav"] for r in study.allocations(cases, 2)] == [4., 5.]


def test_endpoints_and_orders(data):
    _, pairs, _, quarters = data
    meta, events = archive()
    for q, e in zip(quarters, events[1:], strict=True):
        rows = [p for p in pairs if p["生效日"] == q["生效日"]]
        assert len(rows) == q["对数"]
        assert math.fsum(r["当季分摊基点"] for r in rows) == pytest.approx(q["当季整体增量基点"], abs=1e-8)
        if rows:
            actual = sum(all(subset(e, sum(1 << i for i in order[:j]), meta["sectors"])
                             for j in range(1, len(rows)+1)) for order in permutations(range(len(rows))))
            assert all(r["可行顺序数"] == actual for r in rows)
    for k, field in (("终值分摊美元", "final_equity"), ("全期年化分摊百分点", "cagr_pct")):
        diff = meta["cases"]["conditional_2000"][field] - meta["cases"]["strict_2000"][field]
        assert math.fsum(p[k] for p in pairs) == pytest.approx(diff, abs=1e-8)


def test_horizons_and_transactions(data):
    _, pairs, trades, _ = data
    assert sum(p["满四季"] == "是" for p in pairs) == 240
    assert sum(p["当季完整"] == "否" for p in pairs) == 5
    by_key = defaultdict(list)
    for t in trades:
        assert t["信号日"] < t["开仓日"]
        by_key[t["编号"], t["窗口"]].append(t)
        for path in ("换股", "撤销"):
            size = t[path+"开仓额"]
            if size is None:
                continue
            gross = size/t["开仓价"] * t[path+"结算价"]
            net = gross - size - size*.0005
            if t[path+"状态"] != "MTM":
                net -= gross*.0005
            assert t[path+"净损益"] == pytest.approx(net, abs=1e-7)
    for p in pairs:
        assert p["截止日"] < p["生效日"] <= p["当季截至"] <= p["四季截至"] <= "2026-12-07"
        assert p["后续复选次数"] == (3 if p["满四季"] == "是" else (12-int(p["生效日"][5:7]))//3)
        for w, prefix in (("当季", ""), ("四季", "四季")):
            window = "不足四季" if w == "四季" and p["满四季"] == "否" else w
            lines = by_key[p["编号"], window]
            for t in lines:
                assert p["生效日"] <= t["开仓日"] <= p[w+"截至"]
                assert all(t[k+"结算日"] <= p[w+"截至"] for k in ("换股", "撤销"))
            diff = (p[w+"换股权益"] - p[w+"撤销权益"]) / p["期初权益美元"] * 10000
            direct = sum(t["净差基点"] for t in lines)
            assert direct + p[prefix+"底仓及现金残差基点"] == pytest.approx(diff, abs=1e-8)


def test_dynamic_resumption(book, data):
    by_day = {r["effective"]: r for r in data[0]}
    for j, e in enumerate(book.events):
        if not e["swaps"]:
            continue
        row = by_day[e["effective"]]
        assert row["end"] == book.dates[book.last(j+1)]
        assert row["end4"] == book.dates[book.last(j+4)]
        for v in row["scenarios"].values():
            if "reviews" in v:
                assert [a["day"] for a in v["reviews"]] == [
                    t["effective"] for t in book.events[j+1:j+4]]
                assert all(len(a["swaps"]) <= 5 for a in v["reviews"])
    # 完整保留本季，之后重新运行真实选池回调，应与原条件路径无差别。
    for index in (1, 77, 106):
        e = book.events[index]
        run, subsequent = book.simulate(index, (1 << len(e["swaps"]))-1, set(e["after"]), True)
        assert subsequent == book.events[index+1:index+4]
        assert run["_eq"] == book.reference["_eq"][:book.last(index+4)+1]


def test_censored_marks(book):
    # 以季度末截断重跑，与从完整路径取当时盯市完全一致。覆盖窗口后才平仓的交易。
    stop = "2020-06-30"
    run = book.run(lambda day, held: book.plan[day]["after"], stop)
    short = fills(run, book.panel.data, "2020-04-01", stop)
    long = fills(book.reference, book.panel.data, "2020-04-01", stop)
    assert short == long and any(t["reason"] == "MTM" for t in short)


def test_identity_and_launch(book):
    d = json.loads((OUT/"dell_check.json").read_text(encoding="utf8"))
    assert d["day210"] == "2019-10-28" and d["first_nav_difference"] == "2018-07-05"
    assert [r["day"] for r in d["membership_differences"]] == ["2018-07-02", "2018-10-01"]
    assert d["scenarios"]["strict_2000"]["digest"]["_eq"] == book.meta["cases"]["strict_2000"]["sha256"]["_eq"]
    assert d["scenarios"]["conditional_2017"]["digest"]["_eq"] == book.meta["cases"]["conditional_2017"]["sha256"]["_eq"]
    ref = replay(book.panel, "conditional", "2000-01-01")
    assert ref["events"] == book.events
    assert ref["_eq"] == book.reference["_eq"]
    assert book.control("strict")["trips"] == 0


def test_revised_universe(data):
    d = json.loads((OUT/"dell_check.json").read_text(encoding="utf8"))
    raw = (OUT/"dell_pairs.csv").read_bytes()
    assert study.checksum(raw) == d["pairs_sha256"]
    rows = list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))
    assert len(rows) == d["scenarios"]["conditional_2000"]["corrected"]["swaps"] == 258
    old = {(p["生效日"], p["换出"], p["换入"]): p for p in data[1]}
    new = {(p["生效日"], p["换出"], p["换入"]): p for p in rows}
    assert len(new) == len(rows)
    assert ("2018-07-02", "V", "DELL") not in new
    assert ("2019-01-02", "DELL", "REGN") not in new
    assert not any("DELL" in key and key[0] <= d["day210"] for key in new)
    for key in old:
        if key[0] < "2017":
            assert float(new[key]["当季增量基点"]) == pytest.approx(old[key]["当季增量基点"], abs=1e-8)
    for field in ("当季增量基点", "四季增量基点"):
        values = [float(p[field]) for p in rows if field == "当季增量基点" or p["满四季"] == "是"]
        assert math.fsum(values)/len(values) == pytest.approx(d[field]["均值"], abs=1e-8)
