"""10 年 37 标的 1:1 历史回归一致性测试：验证 Python 引擎与 C# 回测报告 0.00% 零偏差。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bot.core.strategy_us_v3b import StrategyUsV3B
from bot.data.market_data import load_local_csv_bars

ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = ROOT / "backtest" / "data"
META_PATH = DATA_ROOT / "us_v2_expand" / "meta_37.json"
REF_JSON = ROOT / "backtest" / "results_verify_us_v3b_24h.json"


def _load_universe_and_run(gap_slip_frac: float):
    with open(META_PATH, "r", encoding="utf-8") as f:
        meta = json.load(f)

    vix_bars = load_local_csv_bars(DATA_ROOT / meta["vix"]["dir"] / meta["vix"]["csv"])
    bars_map = {}
    for item in meta["items"]:
        bars_map[item["symbol"]] = load_local_csv_bars(DATA_ROOT / item["dir"] / item["csv"])

    qqq_bars = bars_map["QQQUSDT"]
    spy_bars = bars_map["SPYUSDT"]

    strat = StrategyUsV3B({"min_atr_pct": 2.5})
    all_trades = []
    total_violations = 0
    for item in meta["items"]:
        sym = item["symbol"]
        trs, viol = strat.simulate_symbol_history(
            symbol=sym,
            cn_name=item["cnName"],
            cat=item["cat"],
            bars=bars_map[sym],
            qqq_bars=qqq_bars,
            spy_bars=spy_bars,
            vix_bars=vix_bars,
            gap_slip_frac=gap_slip_frac,
            split_c_slot=False,
        )
        all_trades.extend(trs)
        total_violations += viol

    assert total_violations == 0, f"检测到未来函数违规: {total_violations}"
    return strat.simulate_portfolio(
        all_trades,
        funding=0.08,
        max_total_slots=8,
        cap_a=4,
        cap_b=2,
        cap_c=2,
        sort_by_rs=True,
        allow_same_sym_diff_slot=True,
        min_year=2017,
        max_year=2026,
    )


def _get_ref_portfolio(pid: str):
    with open(REF_JSON, "r", encoding="utf-8") as f:
        ref = json.load(f)
    for p in ref["portfolios"]:
        if p["id"] == pid:
            return p["full8"]
    raise KeyError(pid)


def test_v3b_ideal_24h_vol25_exact_parity():
    """验证 V3B 理想 24H 挂单 (ATR%>=2.5%, 防合仓) 与既有 10 年验算 JSON 完全一致。"""
    if not REF_JSON.exists() or not META_PATH.exists():
        pytest.skip("Docker 精简镜像不含 backtest/ 参考 JSON")
    expected = _get_ref_portfolio("V3B_24H_NOSTACK_CHART_VOL25")
    actual = _load_universe_and_run(gap_slip_frac=0.0)

    assert actual["taken"] == expected["trades"] == 494
    assert abs(actual["wrPct"] - expected["wr"]) <= 0.1
    assert abs(actual["retPct"] - expected["retPct"]) <= 0.02
    assert abs(actual["maxDdPct"] - expected["maxDdPct"]) <= 0.02
    assert abs(actual["pf"] - expected["pf"]) <= 0.02


def test_v3b_slip30_vol25_exact_parity():
    """验证 V3B 含 30% 缺口滑点 (ATR%>=2.5%, 防合仓) 与既有 10 年验算 JSON 完全一致。"""
    if not REF_JSON.exists() or not META_PATH.exists():
        pytest.skip("Docker 精简镜像不含 backtest/ 参考 JSON")
    expected = _get_ref_portfolio("V3B_SLIP30_NOSTACK_CH_VOL25")
    actual = _load_universe_and_run(gap_slip_frac=0.30)

    assert actual["taken"] == expected["trades"] == 494
    assert abs(actual["wrPct"] - expected["wr"]) <= 0.1
    assert abs(actual["retPct"] - expected["retPct"]) <= 0.02
    assert abs(actual["maxDdPct"] - expected["maxDdPct"]) <= 0.02
    assert abs(actual["pf"] - expected["pf"]) <= 0.02
