"""第七阶段。检验组合优先级、截止时点、成交和机会的归属。"""
from collections import Counter
import csv
from datetime import datetime, timezone
import json
import shutil
from types import SimpleNamespace

import pytest

from backtest import s7_recovery as q
from backtest.run_s7_attribution import table, ticker
from backtest.run_s7_recovery import previous, remove_one
from backtest.s7_confirmation_analysis import entries
from backtest.s7_counterfactuals import checksum
from backtest.s7_opportunity import Market, market, reset
from backtest.s7_recovery_audit import analyse, paper
from backtest.s7_selection import DAY, Panel, SUPPLEMENT, engine, load_data


def read(file):
    return list(csv.DictReader((q.OUT/file).read_text(encoding="utf-8-sig").splitlines()))


@pytest.fixture(scope="module")
def m():
    return market()


@pytest.fixture(scope="module")
def full(m):
    return {k: q.run(m, k) for k in q.NAMES}


def example(code="PAIR25", omit=None):
    m = SimpleNamespace(days=list(range(210)), index={j: j for j in range(210)})
    obs = q.Hybrid(m, code, omit)
    u = SimpleNamespace(symbol="X", cat="stock", bars=[{} for _ in m.days],
                        vol=[50.]*210, volsma20=[100.]*210, close=[99.]*210, atr14=[4.]*210,
                        ema100=[90.]*210, ema200=[95.]*210, rsi2=[40.]*210,
                        high=[100.]*210, low=[98.]*210, hh40=[100.]*210, atrpct=[4.]*210, sma5=[95.]*210)
    def step(day, close=100.4, low=99., op=99., vol=50., h=102., atr=4., reg=2):
        u.bars[day] = dict(high=max(102., close), low=low, open=op, close=close)
        u.high[day], u.low[day], u.close[day] = u.bars[day]["high"], low, close
        u.vol[day], u.hh40[day], u.atr14[day] = vol, h, atr
        return obs(u, day, day, reg, 0., engine.legacy.BASE, None)
    assert step(200, vol=125., h=100.) is None
    return obs, step


def test_immediate_and_omission():
    obs, step = example()
    assert step(201).time == 201
    assert not obs.retries and obs.issued[201, "X"].source == "二次确认"
    obs, step = example(omit=(200, "X"))
    assert not step(201, reg=1) and not step(202)
    assert not obs.retries and not obs.issued
    obs, step = example("TIGHT25")
    assert not step(201, close=99.5)
    assert obs.live["X"].reason == "未守前高"
    assert step(202).time == 202


def test_last_close_and_current_risk():
    obs, step = example()
    assert not step(201, reg=1)
    assert obs.live["X"].reason == "相对强度不足"
    for j in range(202, 205):
        assert not step(j, close=100.)
    order = step(205, close=101., low=100., op=100., atr=3.)
    assert order.time == 205 and order.atr == 3. and order.sl == 95.
    assert order.score == pytest.approx(101./99.-1.)
    assert obs.issued[205, "X"].origin == 200
    assert not step(206)
    obs, step = example()
    assert not step(201, reg=1)
    for j in range(202, 206):
        assert not step(j, op=100.4)
    assert not step(206) and obs.retries[200, "X"].result == "五日到期"


def test_exclusive_new_signal_and_cancellations():
    for volume, close, outcome in [(125., 103., "新强突破"), (125., 102.4, "新弱突破")]:
        obs, step = example()
        assert not step(201, reg=1)
        signal = step(202, close=close, vol=volume)
        assert obs.retries[200, "X"].result == outcome and not obs.live
        if signal:
            assert obs.issued[202, "X"].source == "原强突破"
        else:
            assert step(203).time == 203 and obs.issued[203, "X"].origin == 202
    obs, step = example()
    assert not step(201, low=92.4, reg=1) and not obs.retries
    obs, step = example()
    assert not step(201, reg=1) and not step(202, low=92.4)
    assert obs.retries[200, "X"].result == "触及原止损"
    obs, step = example()
    assert not step(201, reg=1) and not step(203)
    assert obs.retries[200, "X"].end == 202 and obs.retries[200, "X"].result == "观察中断"


def test_which_retest():
    for k, touched, accept in (("PAIR25", True, False), ("SPAN25", True, True),
                               ("SPAN25", False, False), ("BACK25", False, True)):
        obs, step = example(k)
        assert not step(201, reg=1, low=99. if touched else 100.1, op=100.2)
        assert bool(step(202, low=100.1, op=100.2, close=101.)) == accept


def test_controls_and_quarters(m, full):
    old = previous("entries.csv")
    for k, r in full.items():
        if k in q.CONTROLS:
            assert table(entries(r)) == table([t for t in old if t["代码"] == k])
        assert len(r["events"]) == 108 and r["events"][0] == full["CAP2"]["events"][0]
        for e in r["events"]:
            assert len(e["after"]) == 28 and set(e["held"]) <= set(e["after"])
            assert m.index[e["effective"]] == m.index[e["as_of"]]+1
            assert len(e["swaps"]) <= (5 if k == "S7" else 2)
            assert max(Counter(m.panel.sectors[s] for s in e["after"]).values()) <= 9
        mon = r["monitor"]
        if k in q.CONTROLS:
            continue
        assert not mon.live and not mon.waiting
        for (origin, sym), v in mon.retries.items():
            assert v.watch.status == "观察到期" and m.index[v.watch.end] == m.index[origin]+1
            assert 2 <= m.index[v.end]-m.index[origin] <= 5
            if v.result == "补买挂单":
                t = mon.issued[v.end, sym]
                assert t.origin == origin and t.source == "复核后补买"
                u = m.panel.stocks[sym]
                i = u.by_date[v.end]
                assert min(u.low[u.by_date[origin]+1:i+1]) > v.watch.order.sl
                assert t.order.sl == u.close[i]-2*u.atr14[i]
        for d, sym, _, px, amt, sig in r["_entries"]:
            order = mon.issued[sig, sym]
            assert m.index[d] == m.index[sig]+1 and amt >= 50
            u = m.panel.stocks[sym]
            assert px == u.bars[u.by_date[d]]["open"]*(1+r["_cfg"].slip_side)
            if order.source == "复核后补买":
                t = next(x for x in entries(r) if x["开仓日"] == d and x["标的"] == ticker(sym))
                assert paper(m, order.order)[2] == pytest.approx(t["净R"], abs=1e-10)


def test_actual_increment(m, full):
    k = "PAIR25"
    hit = [key for key, v in full[k]["monitor"].retries.items() if v.result == "补买挂单"]
    assert hit == [("2020-09-22", "SNAPUSDT")]
    without = q.run(m, k, omit=hit[0])
    for field in ("_entries", "_trade_log", "_eq", "_members", "events"):
        assert without[field] == full["DELAY25"][field]
        assert full["PAIR20"][field] == full["DELAY20"][field]
    row = remove_one(m, k, full[k], hit[0])
    assert table([row]) == table([r for r in read("attribution.csv") if r["代码"] == k])
    assert len(row["新增开仓"].split())-len(row["失去开仓"].split()) == -1


def test_audit_counts(m, full):
    tables = analyse(m, full)
    for key, rows in tables.items():
        assert table(rows) == (q.OUT/(key+".csv")).read_bytes()
    assert len(tables["shifts"]) == 50
    assert sum(t["账户已观察"] for t in tables["shifts"]) == 14
    actual = [t for t in tables["cases"] if t["代码"] == "PAIR25"]
    assert Counter(t["后续"] for t in actual) == {"补买挂单": 1, "新强突破": 2, "五日到期": 6, "触及原止损": 5}
    assert all(t["新强突破撮合"] == "仓位已满" for t in actual if t["后续"] == "新强突破")
    for t in tables["pool"]:
        assert t["首关未过"] == sum(t[k] for k in ("新强突破", "新弱突破", "原止损取消", "中断", "到期", "补买挂单"))
    assert sum(t["后续"] == "补买挂单" for t in tables["cases"]) == len(read("attribution.csv"))


def test_physical_cut(m, full, tmp_path):
    # 截在唯一主补买的收盘日，次日开盘尚不可见。
    cut = "2020-09-28"
    ceiling = int(datetime.fromisoformat(cut).replace(tzinfo=timezone.utc).timestamp()*1000)+DAY
    folder = engine.cr.DATA_US_27Y
    shutil.copyfile(folder/"meta_27y.json", tmp_path/"meta_27y.json")
    for file in [*folder.glob("*.csv"), *SUPPLEMENT.glob("*.csv")]:
        with file.open("rb") as src, (tmp_path/file.name).open("xb") as dst:
            dst.write(next(src))
            for line in src:
                if line.strip() and int(line.split(b",", 1)[0]) < ceiling:
                    dst.write(line)
    short = Market(reset(Panel(load_data(engine.cr.load_all_clean_us_data(
        tmp_path, max_date_inclusive=cut), tmp_path, cut))))
    assert short.days[-1] == cut
    for code, ref in full.items():
        r = q.run(short, code, end=cut)
        assert r["_eq"] == ref["_eq"][:len(r["_dates"])]
        assert r["_entries"] == [t for t in ref["_entries"] if t[0] <= cut]
        assert r["monitor"].issued == {key: t for key, t in ref["monitor"].issued.items() if key[0] <= cut}
        assert r["events"] == [e for e in ref["events"] if e["effective"] <= cut]
        if code == "PAIR25":
            assert r["monitor"].issued[cut, "SNAPUSDT"].source == "复核后补买"


def test_archive():
    for f in ("hashes.json", "audit_hashes.json"):
        manifest = json.loads((q.OUT/f).read_bytes())
        assert all(checksum((q.OUT/k).read_bytes()) == v for k, v in manifest.items())
    assert len(read("performance.csv")) == len(q.NAMES)*7
    assert len(read("cohorts.csv")) == len(q.NAMES)*22
