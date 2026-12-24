"""甲三：美股集中退出后的 QQQ 回补机制离线单元测试。"""
from __future__ import annotations

import json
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
import run_exp_jia3_us_cluster_exit_qqq as j3  # noqa: E402


@pytest.fixture(scope="module")
def us_data():
    return j3.cr.load_all_clean_us_data()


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


@pytest.mark.parametrize("pool", j3.FOUR_POOLS)
def test_base_a1_exact_zero_error(us_data, pool):
    actual = j3.us_run_jia3(us_data, pool, j3.Jia3Spec("BASE"))
    expected = b.reference_us(us_data, pool, b.BASE_A1)
    errs = b.check_us(expected, actual)
    assert all(v == 0.0 for v in errs.values())


@pytest.mark.parametrize("cutoff", ("2012-12-31", "2022-06-30"))
@pytest.mark.parametrize(
    "spec",
    (
        j3.Jia3Spec("DEFER", min_exits=2, defer_days=1, defer_frac=1.00),
        j3.Jia3Spec("DEFER", min_exits=2, defer_days=2, defer_frac=0.50),
        j3.Jia3Spec("DEFER", min_exits=2, defer_days=1, defer_frac=1.00, loss_only=True),
    ),
)
def test_physical_truncation_zero_lookahead(us_data, cutoff, spec):
    trunc_data = _truncate_us_data(us_data, cutoff)
    pool = b.PIT if cutoff == "2012-12-31" else b.Q4
    full_r = j3.us_run_jia3(us_data, pool, spec)
    trunc_r = j3.us_run_jia3(trunc_data, pool, spec, end=cutoff)
    n = len(trunc_r["_dates"])
    assert n > 0
    assert full_r["_dates"][:n] == trunc_r["_dates"]
    assert full_r["_eq"][:n] == trunc_r["_eq"]


def test_defer_bounds_and_deep_bear_cancellation(us_data):
    sp = j3.Jia3Spec("DEFER", min_exits=2, defer_days=1, defer_frac=1.00)
    r = j3.us_run_jia3(us_data, b.PIT, sp)
    for ev in r["_defer_events"]:
        assert ev["held_usd"] <= min(ev["prev_proceeds"], ev["raw_buy"]) + 0.02
    assert r["diagnostics"]["defer_events"] == len(r["_defer_events"])
    assert r["diagnostics"]["cancelled_by_bear"] >= 0


def test_event_study_and_cli_verify():
    proc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(BACKTEST_DIR / "run_exp_jia3_us_cluster_exit_qqq.py"), "--verify"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "甲三 --verify 校验通过" in proc.stdout
    saved = json.loads(j3.RESULT_PATH.read_text(encoding="utf-8"))
    assert saved["experiment_registry"]["total_trials"] == 8
    es = saved["event_study"]
    assert es["matched_non_event"]["event_days"] == es["dedup_union"]["ALL_CLUSTER"]["ret_1d"]["n"]
