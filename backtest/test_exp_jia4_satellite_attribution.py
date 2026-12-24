"""甲四：美股卫星相对 QQQ 真实增量归因离线单元测试。"""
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
import run_exp_jia4_satellite_attribution as j4  # noqa: E402


@pytest.fixture(scope="module")
def us_data():
    return j4.cr.load_all_clean_us_data()


@pytest.fixture(scope="module")
def saved_result():
    assert j4.RESULT_PATH.exists(), "请先运行 --write 生成 results_exp_jia4_satellite_attribution.json"
    return json.loads(j4.RESULT_PATH.read_text(encoding="utf-8"))


def _truncate_us_data(data, cutoff: str):
    """物理删去所有 > cutoff 的未来 K 线，验证严格零前瞻。"""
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


@pytest.mark.parametrize("pool", j4.FOUR_POOLS)
def test_base_a1_exact_match_and_ledger_closure(us_data, pool):
    ctx = j4.prepare_pool_ctx(us_data, pool)
    actual = j4.us_replay(ctx)
    expected = b.reference_us(us_data, pool, b.BASE_A1)
    errs = b.check_us(expected, actual)
    assert all(v == 0.0 for v in errs.values())
    max_ledger_err = j4.check_us_ledger(actual, us_data)
    assert max_ledger_err < 1e-5


@pytest.mark.parametrize("pool", (b.Q4, b.PIT))
def test_snapshot_fork_equals_full_rerun_from_day0(us_data, pool):
    ctx = j4.prepare_pool_ctx(us_data, pool)
    base_r = j4.us_replay(ctx, capture_snapshots=True, record_meta=True)
    date_idx = {d: i for i, d in enumerate(base_r["_dates"])}
    meta = base_r["_entry_meta"]

    # 覆盖多种场景：卖 QQQ 腾资、纯闲置现金、震荡半配、牛市满配
    chosen = []
    seen_tags = set()
    for t in base_r["_trade_log"]:
        key = (t["start"], t["sym"])
        m = meta[key]
        tag = (m["funded_by_qqq_sell"], m["macro_tier"])
        if tag not in seen_tags:
            seen_tags.add(tag)
            chosen.append(key)
        if len(chosen) >= 4:
            break
    assert len(chosen) >= 3

    for entry_ds, sym in chosen:
        e_di = date_idx[entry_ds]
        snap = base_r["_snapshots"][e_di]
        fast_r = j4.us_replay(ctx, skip_entry=(entry_ds, sym), start_di=e_di, init_state=snap)
        full_r = j4.us_replay(ctx, skip_entry=(entry_ds, sym))
        assert fast_r["_eq"] == full_r["_eq"][e_di:]
        assert fast_r["_entries"] == [e for e in full_r["_entries"] if e[0] >= entry_ds]
        assert fast_r["trips"] == full_r["trips"]


def test_pure_qqq_macro_shield_behavior(us_data):
    ctx = j4.prepare_pool_ctx(us_data, b.Q4)
    pure_r = j4.us_replay(ctx, disable_satellites=True)
    assert pure_r["trades"] == 0
    assert pure_r["_entries"] == []
    assert j4.check_us_ledger(pure_r, us_data) < 1e-5
    # 验证 2022 深熊期间确实存在完全空仓（idle_frac >= 0.999）
    bear_idle = [
        idle for d, idle in zip(pure_r["_dates"], pure_r["_idle_frac"])
        if "2022-05-01" <= d <= "2022-12-31"
    ]
    assert any(v >= 0.999 for v in bear_idle)


def test_proxy_win_pct_matches_archived_expected_json(saved_result):
    archived = json.loads(
        (ROOT / "docs/explorations/20261223_us_crypto/expected.json").read_text(encoding="utf-8")
    )
    for pool in j4.FORK_POOLS:
        actual_pct = saved_result["level2_forking"][pool]["overall"]["proxy_win_pct"]
        expected_pct = archived["us"][pool]["beat_qqq_proxy_pct"]
        assert actual_pct == expected_pct


def test_physical_truncation_zero_lookahead(us_data):
    cutoff = "2022-06-30"
    trunc_data = _truncate_us_data(us_data, cutoff)

    ctx_full = j4.prepare_pool_ctx(us_data, b.Q4)
    ctx_trunc = j4.prepare_pool_ctx(trunc_data, b.Q4, end=cutoff)

    base_full = j4.us_replay(ctx_full, capture_snapshots=True)
    base_trunc = j4.us_replay(ctx_trunc, capture_snapshots=True)
    n = len(base_trunc["_dates"])
    assert base_full["_dates"][:n] == base_trunc["_dates"]
    assert base_full["_eq"][:n] == base_trunc["_eq"]

    pure_full = j4.us_replay(ctx_full, disable_satellites=True)
    pure_trunc = j4.us_replay(ctx_trunc, disable_satellites=True)
    assert pure_full["_eq"][:n] == pure_trunc["_eq"]

    # 抽一笔截断日前完结的交易，验证分叉路径在截断日前逐日误差 0.0
    pre_trade = next(t for t in base_trunc["_trade_log"] if t["end"] < cutoff)
    date_idx = {d: i for i, d in enumerate(base_trunc["_dates"])}
    e_di = date_idx[pre_trade["start"]]
    fork_full = j4.us_replay(
        ctx_full, skip_entry=(pre_trade["start"], pre_trade["sym"]),
        start_di=e_di, init_state=base_full["_snapshots"][e_di],
    )
    fork_trunc = j4.us_replay(
        ctx_trunc, skip_entry=(pre_trade["start"], pre_trade["sym"]),
        start_di=e_di, init_state=base_trunc["_snapshots"][e_di],
    )
    assert fork_full["_eq"][: n - e_di] == fork_trunc["_eq"]


def test_cli_verify_passes():
    proc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(BACKTEST_DIR / "run_exp_jia4_satellite_attribution.py"), "--verify"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "甲四 --verify 校验通过" in proc.stdout
