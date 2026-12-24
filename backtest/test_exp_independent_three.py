"""三项研究增量测试。所有成交样例均为人工构造。"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import independent_execution_cost as cost
import run_exp_independent_three as exp

m = exp.micro
FLAT = m.Minute(100, 100, 100, 100)
CROSS = m.Minute(100, 101, 99, 100)
CFG = m.Config(m.FB, timeout=10, slip=5)


def signal(d=1):
    return m.Signal("BTCUSDT", 0, 14400000, 10, "DC", d, 100-d*4, 2, 1, 0)


@pytest.mark.parametrize("d", [-1, 1])
def test_minute_zero_only_is_fallback(d):
    rows = [CROSS]+[FLAT]*10
    assert m.execute(signal(d), rows, CFG).minute == 0
    f = exp.delayed_fill(signal(d), rows, CFG)
    assert (f.kind, f.minute) == ("fallback", 10)
    assert f.price == pytest.approx(100+d*.05)


@pytest.mark.parametrize("d", [-1, 1])
def test_last_eligible_minute_and_depth(d):
    small = m.Minute(100, 100.005, 99.995, 100)
    rows = [CROSS]+[FLAT]*8+[small, CROSS]
    assert exp.delayed_fill(signal(d), rows, CFG) == m.Fill("maker", 9, 100)
    assert exp.delayed_fill(signal(d), rows, CFG, 1).kind == "fallback"


@pytest.mark.parametrize("d", [-1, 1])
def test_delayed_stop_and_abort(d):
    rows = [FLAT]*10+[m.Minute(100-d*6, 108, 92, 100)]
    assert exp.delayed_fill(signal(d), rows, CFG).kind == "fallback_aborted"
    stop = m.Minute(100, 105, 95, 100)
    fill = exp.delayed_fill(signal(d), [FLAT, stop], CFG)
    assert fill.minute == 1
    assert m.minute_path([FLAT, stop], 1, d, signal(d).sl, 0, fill.price)[1:3] == (True, 1)


def test_ioc60_uses_next_open_only():
    rows = [CROSS, m.Minute(102, 103, 101, 102)]
    f = exp.delayed_fill(signal(), rows, m.Config(slip=5))
    assert f.minute == 1 and f.price == pytest.approx(102*1.0005)


def test_month_cluster_is_trade_weighted():
    rows = [("a", 0, 1), ("a", 1, 2), ("a", 1, 6), ("b", 0, -1), ("b", 1, 4)]
    r = exp.cluster(rows)
    assert r == exp.cluster(rows[::-1])
    assert r["point"] == 4 and r["months"] == 2 and r["valid"] == 5000
    assert r["lo"] == 3 and r["hi"] == 5


def test_snapshot_invariants():
    a = json.loads(exp.OUT.read_text(encoding="utf-8"))
    assert a["experiment_registry"]["total_trials"] == len(a["experiment_registry"]["trials"]) == 51
    e = a["execution"]
    assert e["audit"]["windows"] == 2221 and e["audit"]["exact"] == 2219
    assert all(t["max_abs_eq_diff"] == 0 for r in e["physical"].values() for t in r["checks"].values())
    assert e["scenarios"]["M1_5_20"]["sensitive"] == {"fallback": 93}
    assert e["intersection"]["5_20"]["all"]["n"] == 857
    assert e["scenarios"]["M1_5_20"]["paired"]["closed_net_bp"] < 5
    assert e["scenarios"]["M0_5_20"]["paired"]["closed_net_bp"] > 5
    for k, r in a["strategy"]["attribution"].items():
        assert r["base"] == a["us_cost"][k+"_0.0_0"]["joint"]
        for name, z in r.items():
            if name == "base":
                continue
            assert z["baseline_days"] == z["frozen_days"]
            for col in ("cagr_pct", "maxdd_pct", "sharpe"):
                assert z["actual_delta"][col] == pytest.approx(z["frozen_delta"][col]+z["trigger_delta"][col])


def sample(d=1, us=False):
    start = int(datetime(2025, 7, 1, 13 if us else 12, 30 if us else 0,
                         tzinfo=timezone.utc).timestamp()*1000)
    job = start+(120000 if us else 15000)
    return dict(exec_trace_id="a"*64, market="US" if us else "CRYPTO", symbol="TEST",
                engine="A" if us else "DC40", direction=d, queue_rank=1, batch_signal_count=2,
                target_qty=10, target_notional_usd=1000, filled_notional_usd=4*101+6*102,
                is_partial=False, tier_count=2, canceled=False,
                t_signal_bar_close_ms=start-1, t_next_bar_open_ms=start,
                t_job_start_ms=job+25, t_data_ready_ms=job+30, t_book_quote_ms=job+35,
                t_order_submit_ms=job+40, t_exchange_ack_ms=job+18,
                t_first_fill_ms=job+20, t_last_fill_ms=job+35, clock_offset_ms=25,
                p_ref=100, p_0932=100.8 if us else None, p_opportunity=None,
                bid1=100.7, ask1=101.3, mid=101,
                fills=[dict(price=101, qty=4, t_ms=job+20, fee_usd=.2),
                       dict(price=102, qty=6, t_ms=job+35, fee_usd=.3)])


@pytest.mark.parametrize("d", [1, -1])
def test_vwap_side_offset_and_fee(d):
    x = cost.decompose(sample(d))
    assert x["delay_bp"] == pytest.approx(100*d)
    assert x["spread_bp"] == pytest.approx(30)
    assert x["total_bp"] == pytest.approx(160*d)
    assert x["impact_bp"] == pytest.approx(60*d-30)
    assert x["fee_bp"] == pytest.approx(5)
    assert (x["job_ms"], x["ack_ms"], x["tail_ms"]) == (15000, 3, 15)


def test_us_reference_and_dst():
    r = sample(us=True)
    x = cost.decompose(r)
    assert x["open_to_0932_bp"] == pytest.approx(80)
    assert x["from_0932_to_mid_bp"] == pytest.approx(20)
    with pytest.raises(ValueError):
        cost.decompose(dict(r, t_next_bar_open_ms=r["t_next_bar_open_ms"]+3600000))


def test_partial_and_reject_do_not_dilute_cost():
    r = sample()
    partial = dict(r, fills=r["fills"][:1], filled_notional_usd=404, canceled=True, is_partial=True,
                   p_opportunity=102, t_last_fill_ms=r["t_first_fill_ms"])
    refused = dict(r, exec_trace_id="b"*64, fills=[], filled_notional_usd=0, t_order_submit_ms=None,
                   t_exchange_ack_ms=None, t_first_fill_ms=None, t_last_fill_ms=None, tier_count=0,
                   p_opportunity=99)
    x, y = map(cost.decompose, (partial, refused))
    assert x["opp_bp_target"] == pytest.approx(120)
    assert y["opp_bp_target"] == pytest.approx(-100)
    assert y["total_bp"] is None and y["fee_bp"] is None
    stats = cost.summarize([partial, refused])["CRYPTO_DC40_1"]
    assert stats["filled"] == 1 and stats["attempts"] == 2 and stats["partial"] == 1
    assert stats["total_bp"]["mean"] == pytest.approx(100)
    assert stats["opp_bp_target"]["n"] == 2 and not stats["reached_30"]


@pytest.mark.parametrize("patch", [
    dict(exec_trace_id="raw"), dict(order_id=42), dict(mid=100.8), dict(ask1=99.7),
    dict(t_first_fill_ms=0), dict(queue_rank=3), dict(clock_offset_ms=0),
    dict(filled_notional_usd=1), dict(target_qty=2), dict(direction=0),
    dict(is_partial=True), dict(p_ref=float("nan")), dict(t_book_quote_ms=1700000000),
])
def test_malformed_rejected(patch):
    with pytest.raises(ValueError):
        cost.decompose(dict(sample(), **patch))


def test_duplicate_rejected():
    with pytest.raises(ValueError):
        cost.summarize([sample(), sample()])
