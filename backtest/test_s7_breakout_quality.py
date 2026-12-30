"""核对原引擎、训练边界、盲截断、逐笔分类和重启窗口。"""
from collections import Counter
import csv
from datetime import datetime, timezone
import json
import shutil

import pytest

from backtest import s7_breakout_quality as q
from backtest.run_s7_breakout_quality import previous
from backtest.s7_breakout_diagnostics import diagnostics
from backtest.s7_counterfactuals import checksum
from backtest.s7_opportunity import Market, market, reset
from backtest.s7_selection import DAY, Panel, SUPPLEMENT, engine, load_data
from backtest.run_s7_attribution import table


@pytest.fixture(scope="module")
def study():
    return q.Study(market())


@pytest.fixture(scope="module")
def full(study):
    return {k: study.run(k) for k in q.ALL}


def test_gate_boundaries():
    assert q.fast(1, -.75) and q.fast(10, -1) and not q.fast(11, -2)
    assert not q.fast(0, -1) and not q.fast(10, -.74999)
    assert not q.blocked(2, 2) and q.blocked(4, 2) and not q.blocked(3, 1)
    fit = q.Fit(501, 0., (0., 0., 1.), .25)
    assert all(q.classify((2/3, 1.5, .25), fit).values())
    assert not any(q.classify((.66, 1.49, .24), fit).values())
    assert q.classify((.2, 1.5, .25), fit)["VOTE"]
    assert q.classify((.1, 1., .1), q.Fit(0))["WALK"]
    with pytest.raises(ValueError):
        _ = q.Sample(1, "X", (), True, None).target


def test_both_controls_no_side_effects(study, full):
    for code in ("S7", "CAP2"):
        ref = study.m.run(code)
        for attr in ("_eq", "_entries", "_dates", "_members", "_trade_log", "events", "diagnostics"):
            assert full[code][attr] == ref[attr]
        assert all(not any(t[-1] is False for t in full[k]["observed"].values())
                   for k in ("CAP2", "S7", "HISTORY"))


def test_quarterly_constraints(study, full):
    m = study.m
    blocked = {(d, sym) for d, sym, _, _, denied in full["HISTORY"]["audit"] if denied}
    assert blocked
    for code, run in full.items():
        assert len(run["events"]) == 108
        assert run["events"][0] == full["S7"]["events"][0]
        for i, event in enumerate(run["events"]):
            assert m.index[event["as_of"]]+1 == m.index[event["effective"]]
            assert len(event["after"]) == 28 and set(event["held"]) <= set(event["after"])
            assert max(Counter(m.panel.sectors[s] for s in event["after"]).values()) <= 9
            assert len(event["swaps"]) <= (5 if code in ("S7", "FIVE") else 2)
            if i:
                assert run["events"][i-1]["after"] == event["before"]
            for p in event["swaps"]:
                assert p["in_symbol"] in event["pending"] and not p["out_is_held"]
                if code == "HISTORY":
                    assert (event["as_of"], p["in_symbol"]) not in blocked
        for d, sym, *_, sig in run["_entries"]:
            cut, x, flags, passed = run["observed"][sig, sym]
            assert passed and flags.get(code, True) and cut < sig < d and sym in m.valid[d]
            if code in ("LOW", "HIGH", "FIVE", "CLEAR"):
                assert x[2] >= {"LOW": .2, "HIGH": .3}.get(code, .25)


def test_past_windows(study, full):
    last = {}
    for t in study.rows:
        assert t.opened-last.get(t.sym, -3) >= 3
        last[t.sym] = t.opened
    for e in full["WALK"]["events"]:
        cut = e["as_of"]
        j = study.m.index[cut]
        for length, delay in ((252, 10), (2520, 63)):
            observed = [t for t in study.rows if delay <= j-t.opened < length]
            assert observed == study.past(cut, length, delay)
            if delay == 63:
                assert all(t.r63 is not None for t in observed)
                fit = study.model(cut)
                assert fit.n == len(observed) and (fit.threshold is None) == (fit.n < 500)
            else:
                for sym, (n, f) in study.history(cut).items():
                    hits = [t for t in observed if t.sym == sym]
                    assert n == len(hits) and f == sum(t.failure for t in hits)


def test_standalone_exit_and_fees(study, full):
    m = study.m
    matches = 0
    for r in full.values():
        for t in r["_trade_log"]:
            j, sym = m.index[t["start"]], t["sym"]
            length = m.index[t["end"]]-j
            u = m.panel.stocks[sym]
            i = u.by_date[m.days[j-1]]
            risk = (t["entry"]-u.close[i]+2*u.atr14[i])*t["qty"]
            value = t["net"]/risk
            fail, mark = q.standalone(m, sym, j, r["_cfg"])
            assert fail == q.fast(length, value)
            if length <= 63 and j+63 < len(m.days):
                assert mark == pytest.approx(value, abs=1e-10)
                matches += 1
    assert matches > 3000


def test_physical_cut(study, full, tmp_path):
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
    short = q.Study(Market(reset(Panel(load_data(engine.cr.load_all_clean_us_data(
        tmp_path, max_date_inclusive=cut), tmp_path, cut)))))
    assert short.m.days[-1] == cut
    assert short.model(cut) == study.model(cut)
    assert short.history(cut) == study.history(cut)
    for code, ref in full.items():
        r = short.run(code, end=cut)
        assert r["_eq"] == ref["_eq"][:len(r["_dates"])]
        assert r["_entries"] == [t for t in ref["_entries"] if t[0] <= cut]
        assert r["observed"] == {k: v for k, v in ref["observed"].items() if k[0] <= cut}
        assert r["events"] == [e for e in ref["events"] if e["effective"] <= cut]


def test_tables_and_decomposition(study, full):
    output = diagnostics(study, full, previous("pairs.csv"))
    for name, rows in output.items():
        assert table(rows) == (q.OUT/(name+".csv")).read_bytes()
    base = next(t for t in output["comparisons"] if t["代码"] == "CAP2")
    assert base["总笔数"] == 526 and base["平仓"] == 524 and base["留下原独立开仓"] == 18
    for row in output["comparisons"]:
        assert row["总笔数"] == row["共同"]+row["新增"]
        assert 526 == row["共同"]+row["消失"]
        assert row["消失"] == row["直接拒绝"]+row["连锁消失"]
        for key in ("快速失败", "大赢家", "五R以上", "合计R"):
            assert row[key] == pytest.approx(base[key]-row["消失"+key]+row["新增"+key])
    for code in q.GATES:
        groups = [t for t in output["groups"] if t["样本"] == "两对固定交易"
                  and t["时期"] == "全期" and t["规则"] == code]
        assert sum(t["平仓"] for t in groups) == 524
    pool = [t for t in output["groups"] if t["样本"] == "全池63日" and t["时期"] == "全期"]
    assert sum(t["总笔数"] for t in pool) == sum(t.r63 is not None and study.m.days[t.opened] >= "2000"
                                               for t in study.rows)
    assert len(output["models"]) == 108
    assert all(t["最晚满期日"] <= t["截止日"] for t in output["models"])
    winners = [r for r in output["reentries"] if r["对比代码"] == "CLEAR" and r["原分类"] == "大赢家"]
    assert len(winners) == 16 and sum(r["期间再入次数"] > 0 for r in winners) == 13
    for r in output["reentries"]:
        assert all(r["原开仓日"] < d <= r["原退出日"] for d in r["再入日期"].split())


def test_random_controls(study):
    rows = list(csv.DictReader((q.OUT/"placebo.csv").read_text(encoding="utf-8-sig").splitlines()))
    assert len(rows) == len(set(r["净值校验"] for r in rows)) == 128
    for seed in (0, 127):
        r = study.run("CAP2", placebo=seed)
        assert engine.describe(r)["sha256"]["_eq"] == rows[seed]["净值校验"]
        assert sum(not obs[-1] for obs in r["observed"].values()) == int(rows[seed]["拦截数"])


def test_archive():
    manifest = json.loads((q.OUT/"hashes.json").read_bytes())
    assert all(checksum((q.OUT/name).read_bytes()) == value for name, value in manifest.items())
    for file, n in (("cohorts.csv", 22), ("performance.csv", 7)):
        rows = list(csv.DictReader((q.OUT/file).read_text(encoding="utf-8-sig").splitlines()))
        for code in q.ALL:
            assert sum(t["代码"] == code and t["情景"] != "未修正原库" for t in rows) == n
