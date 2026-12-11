"""洁净室独立审计总控入口：串行运行模块 1–7 全部独立验证与对抗测试，断言零污染导入，生成机器可读证据 audit_results.json。"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from run_audit_modules_1_2_4_7 import run_part1  # noqa: E402
from run_audit_modules_3_5_6 import run_part2    # noqa: E402
from run_true_tags_retest import run_true_tags_audit  # noqa: E402

FORBIDDEN_MODULES = (
    "run_crypto_v7_phase1_research",
    "run_us_v4_phase2_research",
    "run_joint_phase3_diagnostics",
    "run_deployed_ef3b079_master_backtest",
    "us_engine",
    "bot.core",
    "bot.runner",
    "bot.crypto_runner",
)


def main() -> None:
    t0 = time.time()
    print("[1/3] Running Part 1 (Modules 1, 2, 4, 7)...")
    p1 = run_part1()
    print(f"      Part 1 completed in {time.time() - t0:.1f}s")

    t1 = time.time()
    print("[2/4] Running Part 2 (Modules 3, 5, 6)...")
    p2 = run_part2()
    print(f"      Part 2 completed in {time.time() - t1:.1f}s")

    t2 = time.time()
    print("[3/4] Running True-Tags Retest (legacy2000 & crashed19 bug fix)...")
    p3_tags = run_true_tags_audit()
    print(f"      True-Tags Retest completed in {time.time() - t2:.1f}s")

    # 洁净室零导入硬断言
    loaded = list(sys.modules.keys())
    violations = [m for m in loaded if any(fb in m for fb in FORBIDDEN_MODULES)]
    assert not violations, f"CLEAN-ROOM VIOLATION! Forbidden modules imported: {violations}"

    payload = {
        "audit_target_commit": "2adb95736786703e9deaf565a7b2b5c38746ca85",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cleanroom_isolation_verified": True,
        "elapsed_seconds": round(time.time() - t0, 2),
        **p1,
        **p2,
        "critical_tag_bug_true_pools_retest": p3_tags,
    }
    out_path = HERE / "audit_results.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[3/3] Saved full machine-readable evidence -> {out_path} ({out_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
