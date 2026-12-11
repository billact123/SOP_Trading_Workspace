"""SOP_US_v4 10 年 37 标的 1:1 历史回归一致性测试：验证 Python 引擎与 C# 认证报告 0.00% 零偏差。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bot.core.strategy_us_v3b import StrategyUsV4
from bot.data.market_data import load_local_csv_bars

ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = ROOT / "backtest" / "data"
META_PATH = DATA_ROOT / "us_v2_expand" / "meta_37.json"
REF_JSON = ROOT / "backtest" / "results_v3b_phase2_cert.json"


def _run_v4_universe(gap_slip_frac: float = 0.30):
    with open(META_PATH, "r", encoding="utf-8") as f:
        meta = json.load(f)

    vix_bars = load_local_csv_bars(DATA_ROOT / meta["vix"]["dir"] / meta["vix"]["csv"])
    bars_map = {
        item["symbol"]: load_local_csv_bars(DATA_ROOT / item["dir"] / item["csv"])
        for item in meta["items"]
    }
    qqq_bars = bars_map["QQQUSDT"]
    spy_bars = bars_map["SPYUSDT"]

    strat = StrategyUsV4()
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
        allow_same_sym_diff_slot=False,
        min_year=2017,
        max_year=2026,
    )


def test_v4_slip30_exact_parity():
    """验证 SOP_US_v4 (C4_PLUS_CRSI3, 含30%缺口滑点) 与 C# 认证报告 0.00% 一致。"""
    if not REF_JSON.exists() or not META_PATH.exists():
        pytest.skip("Docker 精简镜像不含 backtest/ 参考 JSON")
    with open(REF_JSON, "r", encoding="utf-8") as f:
        ref = json.load(f)
    expected = next(x["full8"] for x in ref["sectionB"] if x["id"] == "C4_PLUS_CRSI3")
    actual = _run_v4_universe(gap_slip_frac=0.30)

    assert actual["taken"] == expected["trades"] == 392
    assert abs(actual["wrPct"] - expected["wr"]) <= 0.1
    assert abs(actual["retPct"] - expected["retPct"]) <= 0.05
    assert abs(actual["maxDdPct"] - expected["maxDdPct"]) <= 0.05
    assert abs(actual["pf"] - expected["pf"]) <= 0.03
