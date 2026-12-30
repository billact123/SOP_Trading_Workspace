"""第六阶段。验证因果时序、临界价格、跨季挂单、逐笔成交和对照归因。"""
from collections import Counter
import csv
from datetime import datetime, timezone
import json
import shutil
from types import SimpleNamespace

import pytest

from backtest import s7_confirmation as c
from backtest.run_s7_attribution import table
from backtest.run_s7_confirmation import check_trades, read_previous
from backtest.s7_confirmation_analysis import analyse, entries, link, stats
from backtest.s7_counterfactuals import checksum
from backtest.s7_opportunity import Market, market, reset
from backtest.s7_selection import DAY, Panel, SUPPLEMENT, engine, load_data


def read(name):
    return list(csv.DictReader((c.OUT/name).read_text(encoding="utf-8-sig").splitlines()))


@pytest.fixture(scope="module")
def m():
    return market()


@pytest.fixture(scope="module")
def full(m):
    return {k: c.run(m, k) for k in c.NAMES}


def test_strict_price_edges():
    b = dict(low=100, close=100, open=99)
    assert not c.confirmed("HOLD", b, 100, 101)
    assert not c.confirmed("TEST", b, 100, 101)
    b["close"] = 101
    assert c.confirmed("TEST", b, 100, 101)
    assert not c.confirmed("HIGH", b, 100, 101)
    b["close"] = 101.01
    assert c.confirmed("HIGH", b, 100, 101)
    b["open"] = b["close"]
    assert not c.confirmed("TEST", b, 100, 101)


def fake(code):
    # 前 200 根只供 A 的长周期指标预热，起点为成交量达标、幅度 0.1 ATR 的突破。
    m = SimpleNamespace(days=list(range(210)), index={j: j for j in range(210)})
    obs = c.Monitor(m, code)
    u = SimpleNamespace(symbol="ABC", cat="stock", bars=[{} for _ in m.days],
                        vol=[50.]*210, volsma20=[100.]*210, close=[80.]*210, atr14=[4.]*210,
                        ema100=[90.]*210, ema200=[95.]*210, rsi2=[40.]*210,
                        high=[90.]*210, low=[80.]*210, hh40=[100.]*210, atrpct=[4.]*210, sma5=[95.]*210)
    def step(j, close=100.4, low=99., volume=50., h=100., atr=4., high=102.):
        u.bars[j] = dict(high=high, low=low, open=max(99., low), close=close)
        u.high[j], u.low[j], u.close[j] = high, low, close
        u.vol[j], u.hh40[j], u.atr14[j] = volume, h, atr
        return obs(u, j, j, 2, .05, engine.legacy.BASE, None)
    assert step(200, volume=125.) is None
    return obs, step


def test_expiry_recheck_and_strong_priority():
    obs, step = fake("HIGH25")
    assert step(201, close=102.4, volume=140, h=102., high=103.) is not None
    # 这也是弱 A，但已经超过第一天的最高价，归属于第一天的观察。
    assert obs.issued[201, "ABC"].origin == 200
    obs, step = fake("HIGH25")
    assert step(201, low=100.1, close=101., volume=125, h=100.6) is None
    assert step(202) is None and step(203, close=102.) is None
    assert obs.watches[200, "ABC"].status == "观察到期" and not obs.waiting
    assert step(204, close=103., high=104.) is None
    obs, step = fake("HIGH25")
    assert step(201) is None and step(202) is None
    order = step(203, close=103., atr=5., high=104.)
    assert order.time == 203 and order.sl == 93. and order.atr == 5.
    assert order.score == pytest.approx(103/80-1-.05)
    obs, step = fake("TEST25")
    assert step(201, close=103., volume=130., h=102., high=104.) is not None
    assert obs.issued[201, "ABC"].source == "原强突破"
    assert obs.watches[200, "ABC"].status == "强信号优先"


def test_invalidation_interruption_and_delay():
    obs, step = fake("TEST25")
    assert step(201, low=92.4) is None
    assert obs.watches[200, "ABC"].status == "触及原止损"
    obs, step = fake("TEST25")
    assert step(202) is None and obs.watches[200, "ABC"].end == 201
    assert obs.watches[200, "ABC"].status == "观察中断"
    obs, step = fake("TEST25")
    for j in range(201, 205):
        assert step(j, low=100.1) is None
    assert step(205, low=100.) is not None
    for k, expected in (("DELAY25", True), ("HOLD25", False)):
        obs, step = fake(k)
        assert (step(201, close=99.5) is not None) == expected
    for k, expected in (("TIME25", True), ("GUARD25", False), ("DELAY25", False)):
        obs, step = fake(k)
        assert (step(201, low=92.) is not None) == expected


def test_prior_exact(m, full):
    check_trades(full, read_previous("entries.csv"))
    for k in ("S7", "CAP2"):
        ref = m.run(k)
        for field in ("_eq", "_entries", "_trade_log", "_members", "events", "diagnostics"):
            assert full[k][field] == ref[field]
    assert not any(full[k]["monitor"].watches for k in c.CONTROLS)


def test_quarters_and_causality(m, full):
    across = 0
    for code, r in full.items():
        assert len(r["events"]) == 108 and r["events"][0] == full["S7"]["events"][0]
        for e in r["events"]:
            assert m.index[e["effective"]] == m.index[e["as_of"]]+1
            assert len(e["after"]) == 28 and set(e["held"]) <= set(e["after"])
            assert max(Counter(m.panel.sectors[s] for s in e["after"]).values()) <= 9
            assert len(e["swaps"]) <= (5 if code == "S7" else 2)
        obs = r["monitor"]
        assert not obs.waiting
        assert len(obs.issued) == r["diagnostics"]["signals"]["A"]
        assert sum(x.status == "确认挂单" for x in obs.watches.values()) == sum(
            x.source == "二次确认" for x in obs.issued.values())
        for (sig, sym), order in obs.issued.items():
            if order.source != "二次确认":
                assert order.origin == sig
                continue
            u = m.panel.stocks[sym]
            w = obs.watches[order.origin, sym]
            i = u.by_date[sig]
            assert 1 <= m.index[sig]-m.index[order.origin] <= c.WINDOW[obs.rule]
            assert w.status == "确认挂单" and w.end == sig and w.width < obs.minimum
            if obs.rule != "TIME":
                assert min(u.low[u.by_date[order.origin]+1:i+1]) > w.order.sl
            assert c.confirmed(obs.rule, u.bars[i], w.level, w.high)
            assert order.order.sl == u.close[i]-2*u.atr14[i]
        for d, sym, _, px, amt, sig in r["_entries"]:
            o = obs.issued[sig, sym].order
            assert m.index[d]-m.index[sig] == 1
            u = m.panel.stocks[sym]
            assert px == u.bars[u.by_date[d]]["open"]*(1+r["_cfg"].slip_side)
            assert .5*o.atr <= px-o.sl <= 5*o.atr and amt >= 50
            if d in r["_members"]:
                assert sym in r["_members"][d]
                across += 1
    assert across > 0


def test_link_avoids_short_window_bias():
    m = SimpleNamespace(days=list(range(1, 31)), index={j: j-1 for j in range(1, 31)})
    src = dict(标的="X", 原信号日=2, 开仓日=3, 退出日=4, 原幅度ATR=.1, 分类="快速失败", 净R=-1.)
    later = dict(src, 来源="二次确认", 开仓日=6, 退出日=8)
    row = link(m, src, {"X": [later]}, "TEST25")
    assert not row["区间内开仓"] and row["十日窗口再快亏"]
    later["开仓日"] = 13
    later["退出日"] = 14
    assert not link(m, src, {"X": [later]}, "TEST25")["十日窗口再快亏"]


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
    short = Market(reset(Panel(load_data(engine.cr.load_all_clean_us_data(
        tmp_path, max_date_inclusive=cut), tmp_path, cut))))
    assert short.days[-1] == cut
    for code, ref in full.items():
        r = c.run(short, code, end=cut)
        assert r["_eq"] == ref["_eq"][:len(r["_dates"])]
        assert r["_entries"] == [t for t in ref["_entries"] if t[0] <= cut]
        assert r["monitor"].issued == {k: v for k, v in ref["monitor"].issued.items() if k[0] <= cut}
        assert r["events"] == [e for e in ref["events"] if e["effective"] <= cut]


def test_matching_and_archive(m, full):
    tables = analyse(m, full, read_previous("entries.csv"))
    for name, rows in tables.items():
        assert table(rows) == (c.OUT/(name+".csv")).read_bytes()
    for t in tables["matched"]:
        if t["样本"] == "弱突破":
            assert (t["原开仓"], t["原快速失败"], t["原大赢家"]) == (
                (109, 33, 16) if t["阈值"] == .25 else (84, 25, 12))
            assert t["保留大赢家"] == (7 if t["阈值"] == .25 else 5)+t["较跳过追回"]-t["较跳过新丢"]
        assert not t["十日内未决"]
    for t in tables["flow"]:
        assert t["建档"] == sum(t[k] for k in ("原止损取消", "强信号优先", "到期", "中断", "期末未满", "确认挂单"))
        assert t["总笔数"] <= t["确认挂单"]
    hashes = json.loads((c.OUT/"hashes.json").read_bytes())
    assert all(checksum((c.OUT/name).read_bytes()) == digest for name, digest in hashes.items())
    assert len(read("cohorts.csv")) == 22*len(c.NAMES)
    assert len(read("performance.csv")) == 7*len(c.NAMES)
    for t in read("performance.csv"):
        if t["情景"] == "全期":
            data = stats(entries(full[t["代码"]]))
            assert all(int(t[k]) == data[k] for k in ("快速失败", "大赢家", "五R以上", "十日亏损止损"))


def test_differences_and_blocks():
    from backtest.s7_confirmation_checks import compute
    assert compute() == (c.OUT/"checks.csv").read_bytes()
    for r in read("checks.csv"):
        assert int(r["快速失败减少"]) == pytest.approx(float(r["其中笔数变化"])+float(r["其中失败率变化"]),
                                                   abs=2e-9)
        assert int(r["五年窗口"]) == 22
        assert int(r["三项同时满足"]) <= min(int(r[k]) for k in ("年化领先", "快速失败率降低", "五R不减"))
