"""D1_CLOSE_INIT_CAT35 可选开关专项深度认证（零未来函数）。

验证内容：
  1. 灾难硬底线参数高原（cat_sl_atr ∈ {2.5, 3.0, 3.25, 3.5, 4.0, 99.0}）在 10年MAIN34 / 27年HYB27 / 独立蓝筹INDEP34 的表现
  2. 暴雷混池 53 (CRASHMIX53, 10年) 与高摩擦压力测试 (0bp / 5bp / 2倍费率+20bp滑点)
  3. 2017–2026 逐年收益对照 + 所有亏损单的尾部 R 分布统计（平均亏损R、P90亏损R、最差单笔R、>1.5R笔数、触发原因分布）
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
SCRATCH_DIR = ROOT / "backtest" / "audit_scratch_20261210"
sys.path.insert(0, str(SCRATCH_DIR))
sys.path.insert(0, str(ROOT / "backtest"))

import us_engine as ue  # noqa: E402
from run_us_v4_whipsaw_ablation import AblCfg, run_ablation  # noqa: E402


def calc_tail_stats(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    losses = [t for t in trades if t["pnl"] <= 0]
    if not losses:
        return {}
    rs = sorted(t["r"] for t in losses)  # 最负在 index 0
    n = len(rs)
    p90_idx = max(0, int(math.floor(n * 0.10)) - 1)  # 亏损最重 10% 分位
    gt15 = sum(1 for r in rs if r < -1.5)
    gt20 = sum(1 for r in rs if r < -2.0)
    by_reason: Dict[str, int] = {}
    for t in trades:
        by_reason[t["reason"]] = by_reason.get(t["reason"], 0) + 1
    return {
        "loss_count": n,
        "avg_loss_r": round(sum(rs) / n, 2),
        "p90_loss_r": round(rs[p90_idx], 2),
        "worst_loss_r": round(rs[0], 2),
        "loss_gt_15r": gt15,
        "loss_gt_20r": gt20,
        "by_reason": by_reason,
    }


def main() -> None:
    syms, tags, _ = ue.load_all()
    qqq = syms["QQQUSDT"]
    spy = syms["SPYUSDT"]
    vix = syms["VIX"]
    regimes = ue.macro_regimes(qqq, vix)
    spy63 = ue.spy_r63_map(spy)

    main34 = [s for s in syms.values() if "main34" in tags[s.symbol]]
    hyb27 = [s for s in syms.values() if ("main34" in tags[s.symbol] or "legacy2000" in tags[s.symbol])]
    crash53 = [s for s in syms.values() if ("main34" in tags[s.symbol] or "crashed19" in tags[s.symbol])]
    indep34 = [s for s in syms.values() if "indep34" in tags[s.symbol]]

    out: Dict[str, Any] = {"plateau": [], "crash_and_stress": [], "yearly_and_tail": {}}

    # 1. 参数高原扫描
    plateau_specs = [
        ("V0_BASE", "现网基准 (盘中 2.0×ATR)", "intrabar", 2.0),
        ("CAT_25", "初始收盘 + 2.5×ATR 灾难底线", "close_init_only_cat", 2.5),
        ("CAT_30", "初始收盘 + 3.0×ATR 灾难底线", "close_init_only_cat", 3.0),
        ("CAT_325", "初始收盘 + 3.25×ATR 灾难底线", "close_init_only_cat", 3.25),
        ("CAT_35", "初始收盘 + 3.5×ATR 灾难底线 (推荐中心)", "close_init_only_cat", 3.5),
        ("CAT_40", "初始收盘 + 4.0×ATR 灾难底线", "close_init_only_cat", 4.0),
        ("CAT_NONE", "初始收盘 (无盘中灾难底线)", "close_init_only_cat", 99.0),
    ]
    for code, name, sm, cat in plateau_specs:
        cfg = AblCfg(code, name, "高原", sl_mode=sm, cat_sl_atr=cat)
        r10 = run_ablation(main34, qqq, regimes, spy63, cfg, "2017-01-01", "2026-12-31", collect_trades=True)
        r27 = run_ablation(hyb27, qqq, regimes, spy63, cfg, "2000-01-01", "2026-12-31")
        rind = run_ablation(indep34, qqq, regimes, spy63, cfg, "2017-01-01", "2026-12-31")
        tail = calc_tail_stats(r10.pop("sample_trades", []))
        out["plateau"].append({
            "code": code,
            "name": name,
            "m10": r10,
            "m27": r27,
            "ind10": rind,
            "tail10": tail,
        })

    # 2. 暴雷混池 53 与高摩擦压力矩阵
    stress_specs = [
        ("BASE_CRASH53", "现网基准 · 暴雷混池53 (10年)", "intrabar", 2.0, crash53, 0.0005, 0.0005),
        ("D1_CRASH53", "初始收盘+3.5ATR · 暴雷混池53 (10年)", "close_init_only_cat", 3.5, crash53, 0.0005, 0.0005),
        ("BASE_0BP", "现网基准 · 零滑点 (0bp)", "intrabar", 2.0, main34, 0.0005, 0.0),
        ("D1_0BP", "初始收盘+3.5ATR · 零滑点 (0bp)", "close_init_only_cat", 3.5, main34, 0.0005, 0.0),
        ("BASE_2F20BP", "现网基准 · 2倍费率+20bp滑点", "intrabar", 2.0, main34, 0.0010, 0.0020),
        ("D1_2F20BP", "初始收盘+3.5ATR · 2倍费率+20bp滑点", "close_init_only_cat", 3.5, main34, 0.0010, 0.0020),
    ]
    for code, name, sm, cat, pool, fee, slip in stress_specs:
        cfg = AblCfg(code, name, "压测", sl_mode=sm, cat_sl_atr=cat, fee_side=fee, slip_side=slip)
        r = run_ablation(pool, qqq, regimes, spy63, cfg, "2017-01-01", "2026-12-31", collect_trades=True)
        tail = calc_tail_stats(r.pop("sample_trades", []))
        out["crash_and_stress"].append({"code": code, "name": name, "res": r, "tail": tail})

    # 3. 逐年收益对照（提取高原中的 V0_BASE 与 CAT_35）
    base_item = next(x for x in out["plateau"] if x["code"] == "V0_BASE")
    d1_item = next(x for x in out["plateau"] if x["code"] == "CAT_35")
    out["yearly_and_tail"] = {
        "base_yr": base_item["m10"]["yr_rets"],
        "d1_yr": d1_item["m10"]["yr_rets"],
        "base_tail": base_item["tail10"],
        "d1_tail": d1_item["tail10"],
    }

    out_p = ROOT / "backtest" / "results_d1_close_init_deep_cert.json"
    out_p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Saved:", out_p)

    print("\n=== 1. 参数高原 (10Y / 27Y / INDEP34 / Tail) ===")
    for it in out["plateau"]:
        m10, m27, ind, tl = it["m10"], it["m27"], it["ind10"], it["tail10"]
        print(
            f"{it['code']:10s} | 10Y:{m10['ret_pct']:+7.1f}% DD:{m10['maxdd_pct']:5.2f}% Sh:{m10['sharpe']:4.2f} WR:{m10['win_rate_pct']:4.1f}% MCL:{m10['max_consec_loss']:2d} ReL:{m10['sym_reloss_events']:2d} | "
            f"27Y:{m27['ret_pct']:+7.1f}% DD:{m27['maxdd_pct']:5.2f}% | IND:{ind['ret_pct']:+6.1f}% | "
            f"AvgL:{tl['avg_loss_r']:+.2f}R P90L:{tl['p90_loss_r']:+.2f}R Worst:{tl['worst_loss_r']:+.2f}R >1.5R:{tl['loss_gt_15r']:2d} reasons:{tl['by_reason']}"
        )

    print("\n=== 2. 暴雷混池53与高摩擦压测 ===")
    for it in out["crash_and_stress"]:
        r, tl = it["res"], it["tail"]
        print(
            f"{it['code']:13s} | Ret:{r['ret_pct']:+7.1f}% DD:{r['maxdd_pct']:5.2f}% Sh:{r['sharpe']:4.2f} WR:{r['win_rate_pct']:4.1f}% MCL:{r['max_consec_loss']:2d} | "
            f"AvgL:{tl['avg_loss_r']:+.2f}R Worst:{tl['worst_loss_r']:+.2f}R >1.5R:{tl['loss_gt_15r']:2d}"
        )

    print("\n=== 3. 2017-2026 逐年对照 (V0_BASE vs CAT_35) ===")
    for yr in sorted(out["yearly_and_tail"]["base_yr"].keys()):
        b = out["yearly_and_tail"]["base_yr"][yr]
        d = out["yearly_and_tail"]["d1_yr"][yr]
        print(f"  {yr}: BASE={b:+6.1f}%  D1_INIT_35={d:+6.1f}%  diff={d - b:+5.1f}%")


if __name__ == "__main__":
    main()
