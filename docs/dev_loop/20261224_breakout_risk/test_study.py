"""合成边界与冻结账户约束，无实盘依赖。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study
from equity import choose, eligible, extra_qty, failed, ramp


def test_last_break_only():
    c, h = [90.]*110, [100.]*110
    c[42], c[43] = 101., 99.
    assert failed(c, h, 80)
    c[74:80] = [102.]*6
    assert not failed(c, h, 80)
    c[79] = 100.
    assert failed(c, h, 80)
    c[80:] = [1000.]*30
    assert failed(c, h, 80)


def test_lookback_and_equality():
    c, h = [90.]*90, [100.]*90
    c[40] = 101.
    assert failed(c, h, 80)
    assert not failed(c, h, 81)
    c[40] = 100.
    assert not failed(c, h, 80)


@pytest.mark.parametrize("dd,expected", [
    (-.05,1.), (.13,1.), (.15,.825), (.17,.65), (.20,.65), (.21,.50), (.22,.35), (.40,.35)
])
def test_ramp(dd, expected):
    assert ramp(dd) == pytest.approx(expected)


def test_funded_no_future_credit():
    assert choose("FUNDED", .15, .65, 0., .015) == .65
    assert choose("FUNDED", .15, .65, .0015, .015) == pytest.approx(.75)
    assert choose("FUNDED", .15, .65, .1, .015) == pytest.approx(.825)
    assert choose("FUNDED", .22, .35, .1, .015) == .35
    xs = [ramp(i/10000) for i in range(3600)]
    assert xs == sorted(xs, reverse=True)


def test_old_stop_must_cover_both_fees_and_sell_slip():
    assert eligible(.65, 1., 1., 120., 100., 101., .0005, .0005)
    assert not eligible(.65, .65, 1., 120., 100., 101., .0005, .0005)
    assert not eligible(.65, 1., 1., 120., 100., 100.1, .0005, .0005)
    assert not eligible(.65, 1., 1., 99., 100., 101., .0005, .0005)
    assert not eligible(.65, 1., 0., 120., 100., 101., .0005, .0005)


@pytest.mark.parametrize("stop,room", [(101.,4000.),(119.,4000.),(119.,80.),(99.,4000.)])
def test_restore_limits(stop, room):
    q = extra_qty(10., .65, 1., 100., stop, 120., 3000., room, .0005, .0005)
    assert 0 <= q <= 10*(1/.65-1)
    assert q*120*1.0005 <= min(room,300)+1e-9
    if stop < 100:
        assert q == 0
    else:
        assert (10+q)*stop*.9995**2 >= (1000+q*120*1.0005)*1.0005-1e-9


def price(x):
    return study.m.Minute(x, x, x, x)


@pytest.mark.parametrize("d", [-1,1])
def test_decision_after_sixty_closes(d):
    rows = [price(100+d)]*30+[price(100-d)]*30+[price(100+2*d)]
    sl = 100-5*d
    assert study.minute_rule(rows, d, 100, sl, 5) == pytest.approx((100+2*d)*(1-d*.0005))
    assert study.minute_rule(rows+[price(0)], d, 100, sl, 5) == study.minute_rule(rows, d, 100, sl, 5)
    rows[30] = price(100+d)
    assert study.minute_rule(rows, d, 100, sl, 5) is None
    with pytest.raises(ValueError):
        study.weak(rows[:59], d, 100)


@pytest.mark.parametrize("d", [-1,1])
def test_last_recovery_and_stop_priority(d):
    rows = [price(100-d)]*61
    sl = 100-5*d
    rows[59] = price(100+d)
    assert study.minute_rule(rows, d, 100, sl, 0) is None
    rows[59] = price(100)
    assert study.minute_rule(rows, d, 100, sl, 0) == 100-d
    rows[60] = price(sl)
    assert study.minute_rule(rows, d, 100, sl, 0) is None
    rows[60], rows[3] = price(100), price(sl)
    assert study.minute_rule(rows, d, 100, sl, 0) is None


def test_frozen_results():
    data = json.loads(study.OUT.read_text(encoding="utf8"))
    assert data["inputs"] == 142 and data["audit"] == {"windows":2221, "exact":2219}
    assert data["experiment_registry"]["total_trials"] == 5
    for k, n, cold in [("Q4",242,121), ("PIT",355,163), ("LEGACY",568,281)]:
        pool = data["us"][k]
        accounts = pool["accounts"]
        base = accounts["BASE"]
        assert abs(base["winner_loss_pct"]) < 1e-8
        assert base["profile"]["all"]["n"] == n
        assert base["profile"]["all"]["cold"] == cold
        assert accounts["RETRY"]["profile"]["tagged"]["n"] == 0
        assert accounts["FUNDED"]["planned_added_pp"] <= accounts["FUNDED"]["planned_saved_pp"]+1e-8
        assert all(r["ledger_error"] < 1e-5 for r in accounts.values())
        attr = pool["attribution"]
        assert len(attr["rows"]) == attr["all"]["account_pp"]["n"]
        assert all(x["hard"] in (.35, .65) for x in attr["rows"])
        rec = attr["recovery"]
        assert rec["top"] <= attr["all"]["top"]
        assert all(x["entry"] < x["date"] <= x["end"] and x["prior"] < x["now"] for x in rec["rows"])
    assert data["crypto"]["main"]["base"]["profile"]["target"]["cold"] == 155
    assert data["crypto"]["main"]["test"]["profile"]["tagged"]["n"] == 0
    for slip, r in data["minute"].items():
        assert r["matched_rule"] <= r["count"]
        assert r["edges"]["long"]["n"]+r["edges"]["short"]["n"] == r["edges"]["all"]["n"]
    for k, c in data["cutoffs"].items():
        if "minute" in c:
            assert all(v["max_abs_eq_diff"] == 0 for v in c["minute"])
            assert all(v["max_abs_eq_error"] == 0 for v in c["crypto"])
        else:
            assert all(v["max_abs_eq_error"] == 0 for v in c.values())


def test_restore_reports():
    d = json.loads((study.HERE/"restore.json").read_text(encoding="utf8"))
    assert d["experiment_registry"]["post_hoc"]
    for bp in ("5","15"):
        assert len(d[bp]["joint"]) == 4
        assert all(row["max_abs_eq_diff"] == 0 for row in d[bp]["cuts"].values())
        for z in list(d[bp]["full"].values())+[v["us"] for v in d[bp]["joint"].values()]:
            assert z["test"]["ledger_error"]<1e-5 and z["base"]["ledger_error"]<1e-5
            assert z["test"]["fills"] == len(z["trades"]) <= z["test"]["eligible"]
            for x in z["trades"]:
                assert x["start"] < x["date"] and x["floor"] >= -1e-6
                assert x["qty"]>0 and x["qty"] <= x["old_qty"]*(x["after"]/x["before"]-1)+1e-8
        for result in d[bp]["joint"].values():
            a = result["attribution"]
            assert a["baseline_days"] == a["frozen_days"]
            for k in ("cagr_pct","maxdd_pct","sharpe"):
                assert result["delta"][k] == pytest.approx(a["frozen_delta"][k]+a["trigger_delta"][k])
