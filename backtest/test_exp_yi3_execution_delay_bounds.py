"""乙三 + 乙一/乙二阶段 1：加密 1m 挂单上下界重认证与数据字典离线单元测试。"""
from __future__ import annotations

import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BACKTEST_DIR = ROOT / "backtest"
if str(BACKTEST_DIR) not in sys.path:
    sys.path.insert(0, str(BACKTEST_DIR))

import run_crypto_1m_maker_microstructure as minute  # noqa: E402
import run_exp_yi3_execution_delay_bounds as y3  # noqa: E402


@pytest.fixture(scope="module")
def market():
    return minute.load_market()


@pytest.mark.parametrize("slip", (0, 5))
def test_exact_parity_with_minute_simulate(market, slip):
    ref_t = minute.simulate(market, minute.Config(minute.TAKER, 0, 0, slip, 20))
    got_t = y3.simulate_bounded(market, y3.BoundCfg("TAKER_M0", "TAKER", 0, 0, slip, 20))
    assert ref_t.dates == got_t.dates and ref_t.equity == got_t.equity

    ref_o = minute.simulate(market, minute.Config(minute.FB, 10, 0, slip, 20))
    got_o = y3.simulate_bounded(market, y3.BoundCfg("BOUND_OPT_M0", "POST_ONLY_IOC_FB", 10, 0, slip, 20))
    assert ref_o.dates == got_o.dates and ref_o.equity == got_o.equity


def test_bound_monotonicity_maker_fill_rate(market):
    opt = y3.simulate_bounded(market, y3.BoundCfg("BOUND_OPT_M0", "POST_ONLY_IOC_FB", 10, 0, 5, 20))
    ex0 = y3.simulate_bounded(market, y3.BoundCfg("BOUND_CONS_EXM0", "POST_ONLY_IOC_FB", 10, 0, 5, 20))
    opt_m = minute.groups(opt)["maker"]["share_pct"]
    ex0_m = minute.groups(ex0)["maker"]["share_pct"]
    assert opt_m >= ex0_m


@pytest.mark.parametrize("cutoff", ("2022-06-30", "2024-06-30"))
@pytest.mark.parametrize("bound", ("BOUND_CONS_EXM0", "BOUND_CONS_M1_ANCHOR"))
def test_physical_truncation_zero_lookahead(market, cutoff, bound):
    cfg = y3.BoundCfg(bound, "POST_ONLY_IOC_FB", 10, 0, 5, 20)
    full = y3.simulate_bounded(market, cfg)
    tmp = BACKTEST_DIR / f"yi3_cut_{uuid.uuid4().hex}"
    tmp.mkdir()
    try:
        end, _ = minute.truncate_copy(tmp, cutoff)
        short_mkt = minute.load_market(tmp)
        short = y3.simulate_bounded(short_mkt, cfg)
        minute.compare_prefix(full, short, end)
    finally:
        for csv in tmp.glob("*.csv"):
            csv.unlink()
        tmp.rmdir()


def test_exec_trace_schema_validator_and_identity():
    rec = dict(
        exec_trace_id="trace_abc123",
        market="CRYPTO",
        symbol="BTCUSDT",
        engine="DC40",
        direction=1,
        batch_signal_count=2,
        queue_rank=1,
        target_notional_usd=1000.0,
        filled_notional_usd=1000.0,
        is_partial=False,
        tier_count=1,
        canceled=False,
        t_signal_bar_close_ms=1000,
        t_next_bar_open_ms=1001,
        t_job_start_ms=15000,
        t_data_ready_ms=16000,
        t_book_quote_ms=16100,
        t_order_submit_ms=16110,
        t_exchange_ack_ms=16150,
        t_first_fill_ms=16152,
        t_last_fill_ms=16152,
        clock_offset_ms=-12,
        p_ref=100.0,
        p_mid=100.05,
        p_touch=100.06,
        p_fill=100.08,
    )
    parts = y3.validate_exec_trace_record(rec)
    assert abs((parts["c_delay_bps"] + parts["c_spread_bps"] + parts["c_impact_bps"]) - parts["c_total_bps"]) < 1e-9
    assert abs(parts["c_total_bps"] - 8.0) < 1e-9

    bad = dict(rec, api_secret="SHOULD_REJECT")
    with pytest.raises(ValueError, match="禁止脱敏字段"):
        y3.validate_exec_trace_record(bad)


def test_us_1m_audit_and_cli_verify():
    audit = y3.audit_us_1m_coverage()
    assert audit["us_1m_file_count"] == 0
    proc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(BACKTEST_DIR / "run_exp_yi3_execution_delay_bounds.py"), "--verify"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "乙三 --verify 校验通过" in proc.stdout
    saved = json.loads(y3.RESULT_PATH.read_text(encoding="utf-8"))
    assert saved["experiment_registry"]["windows"] == 2221
    assert saved["experiment_registry"]["zero_production_touch"] is True
