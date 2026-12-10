"""跨赛道 65/35 偏离度带宽（±8%）再平衡监测与计算器（H5b 实证认证方案）。"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional


def evaluate_cross_account_rebalance(
    us_equity: float,
    crypto_equity: float,
    target_crypto_weight: float = 0.35,
    drift_band: float = 0.08,
) -> Dict[str, Any]:
    """评估美股/加密双子账号当前权重偏离度并给出精确万向划转建议。"""
    u = max(0.0, float(us_equity))
    c = max(0.0, float(crypto_equity))
    total = u + c
    target_us_w = 1.0 - float(target_crypto_weight)
    if total <= 1e-6:
        return {
            "total_equity": 0.0,
            "us_equity": u,
            "crypto_equity": c,
            "us_weight": 0.0,
            "crypto_weight": 0.0,
            "target_us_weight": target_us_w,
            "target_crypto_weight": float(target_crypto_weight),
            "drift": 0.0,
            "drift_band": float(drift_band),
            "needs_rebalance": False,
            "transfer_amount_usdt": 0.0,
            "transfer_direction": "NONE",
            "action_text": "双账户净值为 0，无需调拨",
        }

    us_w = u / total
    cr_w = c / total
    drift = cr_w - float(target_crypto_weight)
    needs = abs(drift) >= float(drift_band)
    target_c = total * float(target_crypto_weight)
    diff_c = c - target_c  # >0 表示加密超配，需转往美股；<0 表示美股超配，需转往加密
    transfer_amt = abs(diff_c)
    if not needs or transfer_amt < 10.0:
        needs = False
        direction = "NONE"
        action_text = f"权重处于 ±{drift_band*100:.0f}% 舒适带宽内，无需跨账号调拨"
    elif diff_c > 0:
        direction = "CRYPTO_TO_US"
        action_text = f"加密超配：请从【加密子账号】向【美股子账号】划转 {transfer_amt:.2f} USDT/USDC"
    else:
        direction = "US_TO_CRYPTO"
        action_text = f"美股超配：请从【美股子账号】向【加密子账号】划转 {transfer_amt:.2f} USDT/USDC"

    return {
        "total_equity": round(total, 2),
        "us_equity": round(u, 2),
        "crypto_equity": round(c, 2),
        "us_weight": round(us_w, 4),
        "crypto_weight": round(cr_w, 4),
        "target_us_weight": round(target_us_w, 4),
        "target_crypto_weight": round(float(target_crypto_weight), 4),
        "drift": round(drift, 4),
        "drift_band": float(drift_band),
        "needs_rebalance": needs,
        "transfer_amount_usdt": round(transfer_amt if needs else 0.0, 2),
        "transfer_direction": direction,
        "action_text": action_text,
    }


def format_rebalance_card(res: Dict[str, Any]) -> str:
    """将跨赛道再平衡评估结果格式化为中文 Telegram 战报卡片。"""
    status_icon = "⚖️ <b>[触发 ±8% 再平衡调拨]</b>" if res.get("needs_rebalance") else "✅ <b>[65/35 权重健康，无需调拨]</b>"
    return (
        f"{status_icon}\n"
        f"组合总净值: <b>{res['total_equity']:.2f} U</b>\n"
        f"  • 美股子账号: {res['us_equity']:.2f} U (<b>{res['us_weight']*100:.1f}%</b> / 目标 {res['target_us_weight']*100:.0f}%)\n"
        f"  • 加密子账号: {res['crypto_equity']:.2f} U (<b>{res['crypto_weight']*100:.1f}%</b> / 目标 {res['target_crypto_weight']*100:.0f}%)\n"
        f"加密权重偏离: <b>{res['drift']*100:+.1f}%</b>（带宽阈值 ±{res['drift_band']*100:.0f}%）\n"
        f"执行建议: {res['action_text']}"
    )


def try_read_latest_equity_from_db(db_path: str) -> Optional[float]:
    """只读读取兄弟赛道 SQLite 账本的最新总净值（若独立容器未挂载则返回 None）。"""
    p = Path(db_path)
    if not p.exists() or not p.is_file():
        return None
    conn = None
    try:
        conn = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT value FROM bot_state WHERE key = 'nav_last_equity'").fetchone()
        if row and row["value"] is not None:
            v = float(row["value"])
            if v > 0:
                return v
        snap = conn.execute("SELECT real_equity FROM equity_snapshots ORDER BY id DESC LIMIT 1").fetchone()
        if snap and snap["real_equity"] is not None:
            v2 = float(snap["real_equity"])
            if v2 > 0:
                return v2
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return None
