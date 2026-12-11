"""专项排雷补测：修复待审脚本 Phase 2 / Phase 3 中 `"legacy" in tags` 与 `"crashed" in tags`
误写集合键名（真实标签为 `legacy2000` 与 `crashed19`）导致 16 只老牌股与 17 只暴雷股被静默丢弃的严重缺陷，
在【真实混合池 TRUE_HYB (main34 ∪ legacy2000)】与【真实暴雷混池 TRUE_CRASHMIX (main34 ∪ crashed19)】上重测全部核心指标与单笔极端尾损！
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from cleanroom_core import (
    DATA_US_27Y,
    CleanUsCfg,
    build_clean_spy_r63,
    build_clean_us_macro,
    load_all_clean_us_data,
    run_clean_us,
)
from run_audit_modules_3_5_6 import _tail_distribution

HERE = Path(__file__).resolve().parent


def run_true_tags_audit() -> Dict[str, Any]:
    us_syms = load_all_clean_us_data(DATA_US_27Y)
    qqq, spy, vix = us_syms["QQQUSDT"], us_syms["SPYUSDT"], us_syms["VIX"]
    reg_base, sh_base = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)

    buggy_hyb = [s for s in us_syms.values() if ("main34" in s.tags or "legacy" in s.tags)]
    buggy_crash = [s for s in us_syms.values() if ("main34" in s.tags or "crashed" in s.tags)]
    true_hyb = [s for s in us_syms.values() if ("main34" in s.tags or "legacy2000" in s.tags)]
    true_crash = [s for s in us_syms.values() if ("main34" in s.tags or "crashed19" in s.tags)]
    only_legacy2000 = sorted(s.symbol for s in us_syms.values() if "legacy2000" in s.tags and "main34" not in s.tags)
    only_crashed19 = sorted(s.symbol for s in us_syms.values() if "crashed19" in s.tags and "main34" not in s.tags)

    cfgs = [
        ("V0_BASE", CleanUsCfg(code="V0_BASE")),
        ("U1_SECSCALE_80", CleanUsCfg(code="U1_SECSCALE_80", sector_scales=(1.0, 0.80, 0.60))),
        ("U4_RS_TILT_STRONG", CleanUsCfg(code="U4_RS_TILT_STRONG", tilt_mode="RS_STRONG")),
        ("U4_RS_TILT_MILD", CleanUsCfg(code="U4_RS_TILT_MILD", tilt_mode="RS_MILD")),
        ("COMBO_U1_U4_STRONG", CleanUsCfg(code="COMBO_U1_U4_STRONG", sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG")),
        ("COMBO_U1_U4_MILD", CleanUsCfg(code="COMBO_U1_U4_MILD", sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD")),
        ("COMBO_U1_U4_GICS11", CleanUsCfg(code="COMBO_U1_U4_GICS11", sector_scales=(1.0, 0.80, 0.60), sector_map_mode="GICS11", tilt_mode="RS_STRONG")),
    ]

    true_results: Dict[str, Any] = {}
    true_crash_tail: Dict[str, Any] = {}
    true_hyb_tail: Dict[str, Any] = {}

    for c_name, c_obj in cfgs:
        r_hyb27 = run_clean_us(true_hyb, qqq, reg_base, sh_base, spy63, c_obj, "2000-01-01", "2026-12-31", record_details=True)
        r_oos16 = run_clean_us(true_hyb, qqq, reg_base, sh_base, spy63, c_obj, "2000-01-01", "2016-12-31")
        r_hyb10 = run_clean_us(true_hyb, qqq, reg_base, sh_base, spy63, c_obj, "2017-01-01", "2026-12-31")
        r_cr10 = run_clean_us(true_crash, qqq, reg_base, sh_base, spy63, c_obj, "2017-01-01", "2026-12-31", record_details=True)
        c_st = CleanUsCfg(**{**c_obj.__dict__, "fee_side": 0.0010, "slip_side": 0.0020})
        r_cr10_st = run_clean_us(true_crash, qqq, reg_base, sh_base, spy63, c_st, "2017-01-01", "2026-12-31")

        true_results[c_name] = {
            "true_hyb_27y": {k: r_hyb27[k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades", "maxuw_months")},
            "true_oos_00_16": {k: r_oos16[k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades", "maxuw_months")},
            "true_hyb_10y": {k: r_hyb10[k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades")},
            "true_crashmix_10y": {k: r_cr10[k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades", "maxuw_months")},
            "true_crashmix_stress10y": {k: r_cr10_st[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
        }
        if c_name in ("V0_BASE", "U4_RS_TILT_STRONG", "COMBO_U1_U4_STRONG", "COMBO_U1_U4_MILD"):
            true_crash_tail[c_name] = _tail_distribution(r_cr10["_trade_log"])
            true_hyb_tail[c_name] = _tail_distribution(r_hyb27["_trade_log"])

    return {
        "bug_discovery": {
            "buggy_hyb27_count": len(buggy_hyb),
            "true_hyb_count": len(true_hyb),
            "silently_dropped_legacy2000_symbols": only_legacy2000,
            "buggy_crash53_count": len(buggy_crash),
            "true_crashmix_count": len(true_crash),
            "silently_dropped_crashed19_symbols": only_crashed19,
        },
        "true_pools_performance": true_results,
        "true_crashmix_tail_risk": true_crash_tail,
        "true_hyb27_tail_risk": true_hyb_tail,
    }


if __name__ == "__main__":
    res = run_true_tags_audit()
    audit_path = HERE / "audit_results.json"
    if audit_path.exists():
        data = json.loads(audit_path.read_text(encoding="utf-8"))
        data["critical_tag_bug_true_pools_retest"] = res
        audit_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res["bug_discovery"], ensure_ascii=False, indent=2))
    print(json.dumps(res["true_pools_performance"], ensure_ascii=False, indent=2))
