"""甲一：美股盘中与隔夜动量拆分离线单元测试。"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
BACKTEST_DIR = ROOT / "backtest"
if str(BACKTEST_DIR) not in sys.path:
    sys.path.insert(0, str(BACKTEST_DIR))

import run_dir_b_us_alpha_expansion as b  # noqa: E402
import run_exp_jia1_intraday_overnight as j1  # noqa: E402


@pytest.fixture(scope="module")
def us_data():
    return j1.cr.load_all_clean_us_data()


@pytest.fixture(scope="module")
def prefix_map(us_data):
    return j1.build_io_prefix(us_data)


def _truncate_us_data(data, cutoff: str):
    out = {}
    for sym, u in data.items():
        bars = [bar for bar in u.bars if bar["date"] <= cutoff]
        if not bars:
            continue
        orig_n = len(u.bars)
        n = len(bars)
        attrs = {}
        for k, v in vars(u).items():
            if k == "bars":
                attrs[k] = bars
            elif k == "by_date":
                attrs[k] = {bar["date"]: idx for idx, bar in enumerate(bars)}
            elif isinstance(v, list) and len(v) == orig_n:
                attrs[k] = v[:n]
            else:
                attrs[k] = v
        out[sym] = SimpleNamespace(**attrs)
    return out


@pytest.mark.parametrize("pool", j1.FOUR_POOLS)
def test_base_a1_exact_zero_error(us_data, prefix_map, pool):
    actual = j1.us_run_jia1(us_data, prefix_map, pool, j1.Jia1Spec("BASE"))
    expected = b.reference_us(us_data, pool, b.BASE_A1)
    errs = b.check_us(expected, actual)
    assert all(v == 0.0 for v in errs.values())


def test_prefix_sum_matches_reproduce_formula_and_excludes_signal_day(us_data, prefix_map):
    u = us_data["NVDAUSDT"]
    for idx in (250, 1000, 3500, len(u.bars) - 1):
        # 含信号日 [idx-62..idx] 与 reproduce.py 逐日公式一致
        ref_inc = sum(
            math.log(u.bars[k]["close"] / u.bars[k]["open"])
            - math.log(u.bars[k]["open"] / u.close[k - 1])
            for k in range(idx - 62, idx + 1)
        )
        got_inc = j1.io_window_diff(prefix_map, "NVDAUSDT", idx, 63, True)
        assert got_inc is not None and abs(got_inc - ref_inc) < 1e-12

        # 不含信号日 [idx-63..idx-1] 严格不看 idx 当天
        ref_exc = sum(
            math.log(u.bars[k]["close"] / u.bars[k]["open"])
            - math.log(u.bars[k]["open"] / u.close[k - 1])
            for k in range(idx - 63, idx)
        )
        got_exc = j1.io_window_diff(prefix_map, "NVDAUSDT", idx, 63, False)
        assert got_exc is not None and abs(got_exc - ref_exc) < 1e-12


@pytest.mark.parametrize("cutoff", ("2012-12-31", "2022-06-30"))
@pytest.mark.parametrize("mode,inc", (("DROP", False), ("EQ", False), ("DROP", True), ("EQ", True)))
def test_physical_truncation_zero_lookahead(us_data, prefix_map, cutoff, mode, inc):
    trunc_data = _truncate_us_data(us_data, cutoff)
    trunc_pref = j1.build_io_prefix(trunc_data)
    spec = j1.Jia1Spec(mode=mode, window=63, delta=0.0, include_sig_day=inc)
    pool = b.PIT if cutoff == "2012-12-31" else b.Q4

    full_r = j1.us_run_jia1(us_data, prefix_map, pool, spec)
    trunc_r = j1.us_run_jia1(trunc_data, trunc_pref, pool, spec, end=cutoff)
    n = len(trunc_r["_dates"])
    assert full_r["_dates"][:n] == trunc_r["_dates"]
    assert full_r["_eq"][:n] == trunc_r["_eq"]


def test_eq_risk_bounds_and_min_fee_and_loo(us_data, prefix_map):
    eq_r = j1.us_run_jia1(us_data, prefix_map, b.Q4, j1.Jia1Spec("EQ", 63, 0.0, False))
    avg_hi = eq_r["diagnostics"]["avg_high_rs_risk_pct"]
    assert avg_hi is not None and 1.50 <= avg_hi <= 2.00

    base_r = j1.us_run_jia1(us_data, prefix_map, b.Q4, j1.Jia1Spec("BASE"))
    minf_r = j1.us_run_jia1(us_data, prefix_map, b.Q4, j1.Jia1Spec("BASE"), min_leg_fee_usd=0.17)
    assert minf_r["diagnostics"]["exec_cost_pct_eq"] >= base_r["diagnostics"]["exec_cost_pct_eq"]

    loo_r = j1.us_run_jia1(us_data, prefix_map, b.Q4, j1.Jia1Spec("DROP", 63, 0.0, False), exclude_symbols={"NVDAUSDT"})
    assert all(t["sym"] != "NVDAUSDT" for t in loo_r["_trade_log"])


def test_cli_verify_and_registry():
    proc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(BACKTEST_DIR / "run_exp_jia1_intraday_overnight.py"), "--verify"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "甲一 --verify 校验通过" in proc.stdout
    saved = json.loads(j1.RESULT_PATH.read_text(encoding="utf-8"))
    assert saved["experiment_registry"]["total_trials"] == 36
