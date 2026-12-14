"""币安美股子账号 Simple Earn 活期 USDC 全自动往返微额实盘闭环验证脚本（硬性上限 <= 5.0 USDC）。

用法（东京 VPS 容器内执行）：
  sudo docker exec sop-us-v4-bot python -m bot.verify_simple_earn_micro --amount 2.0
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import yaml

from bot.core.models import SymbolConfig
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter

MAX_MICRO_AMOUNT_USDC = 5.0
MIN_MICRO_AMOUNT_USDC = 0.10


def validate_micro_amount(amount: float) -> float:
    amt = float(amount)
    if amt < MIN_MICRO_AMOUNT_USDC or amt > MAX_MICRO_AMOUNT_USDC:
        raise ValueError(
            f"安全红线拦截：微额验证金额必须在 [{MIN_MICRO_AMOUNT_USDC}, {MAX_MICRO_AMOUNT_USDC}] USDC 之间，收到 {amt}"
        )
    return round(amt, 2)


def run_micro_verification(
    amount: float = 2.0,
    asset: str = "USDC",
    product_id: str = "USDC001",
    wait_sec: float = 10.0,
) -> dict:
    amt = validate_micro_amount(amount)
    api_key = os.getenv("BINANCE_API_KEY", "").strip()
    api_secret = os.getenv("BINANCE_API_SECRET", "").strip()
    if not api_key or not api_secret:
        raise RuntimeError("未检测到 BINANCE_API_KEY / BINANCE_API_SECRET 环境变量")

    uni_path = Path(__file__).resolve().parent / "config" / "universe_34.yaml"
    raw = yaml.safe_load(uni_path.read_text(encoding="utf-8")) or {}
    uni = [
        SymbolConfig(
            symbol=x["symbol"],
            yahoo=x["yahoo"],
            stooq=x.get("stooq", ""),
            cn_name=x.get("cn_name", x["yahoo"]),
            category=x.get("category", "tech_us"),
        )
        for x in (raw.get("symbols") or [])
    ]
    ex = BinanceEquitySpotAdapter(universe=uni, api_key=api_key, api_secret=api_secret)

    # 1. API 权限红线校验
    perms = ex.check_api_restrictions()
    print(f"[1/5] API 权限校验通过: {perms}")

    # 2. 初始余额快照
    start_ms = int(time.time() * 1000)
    before_free = ex._get_funding_asset_free(asset)
    before_earn = ex.get_simple_earn_flexible_balance(asset)
    print(f"[2/5] 初始余额: Funding={before_free:.4f} {asset}, SimpleEarn={before_earn:.4f} {asset}")
    if before_free < amt:
        raise RuntimeError(f"Funding 钱包可用 {asset} ({before_free:.4f}) 小于测试金额 {amt:.2f}")

    # 3. 申购 Funding -> Simple Earn
    sub_res = ex.subscribe_simple_earn_flexible(amt, asset=asset, product_id=product_id)
    if not sub_res.get("success"):
        raise RuntimeError(f"Simple Earn 申购失败: {sub_res}")
    time.sleep(2.0)
    mid_earn = ex.get_simple_earn_flexible_balance(asset)
    mid_free = ex._get_funding_asset_free(asset)
    print(f"[3/5] 申购 {amt:.2f} {asset} 成功: Funding={mid_free:.4f}, SimpleEarn={mid_earn:.4f} (ΔEarn={mid_earn - before_earn:+.4f})")
    if (mid_earn - before_earn) < amt - 0.02:
        raise RuntimeError(f"申购后活期余额增量异常: 期望>={amt - 0.02:.2f}, 实际={mid_earn - before_earn:.4f}")

    # 4. 赎回 Simple Earn -> Funding
    use_all = before_earn < 0.01
    red_res = ex.redeem_simple_earn_flexible(
        amt,
        asset=asset,
        product_id=product_id,
        redeem_all=use_all,
        wait_sec=wait_sec,
    )
    if not red_res.get("success"):
        raise RuntimeError(f"Simple Earn 赎回失败: {red_res}")
    after_free = ex._get_funding_asset_free(asset)
    after_earn = ex.get_simple_earn_flexible_balance(asset)
    diff_free = abs(after_free - before_free)
    print(f"[4/5] 赎回成功(redeemAll={use_all}): Funding={after_free:.4f} (误差={diff_free:.4f}), SimpleEarn={after_earn:.4f}")
    if diff_free > 0.02:
        raise RuntimeError(f"赎回后 Funding 余额未回归初始值: before={before_free:.4f}, after={after_free:.4f}")

    # 5. 校验 get_capital_flows 零污染
    flows = ex.get_capital_flows(start_time_ms=start_ms - 60000)
    spurious = [f for f in flows if int(f.get("ts_ms", 0) or 0) >= start_ms - 5000]
    print(f"[5/5] 资金流水污染检查: 新增外部流水={len(spurious)} 条 (期望 0)")
    if spurious:
        raise RuntimeError(f"检测到 Simple Earn 往返产生了意外外部流水，请立即核查: {spurious}")

    print("✅ Simple Earn 活期 USDC 全自动申购/赎回微额闭环 5/5 全部通关（0 手续费、零 NAV 污染）！")
    return {
        "ok": True,
        "amount": amt,
        "before_free": before_free,
        "after_free": after_free,
        "spurious_flows": len(spurious),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="币安美股子账号 Simple Earn 活期微额往返实盘验证（上限 5 USDC）")
    parser.add_argument("--amount", type=float, default=2.0, help="测试金额 USDC（默认 2.0，硬上限 5.0）")
    parser.add_argument("--asset", type=str, default="USDC", help="测试稳定币（默认 USDC）")
    parser.add_argument("--product-id", type=str, default="USDC001", help="活期产品 ID（默认 USDC001）")
    parser.add_argument("--wait-sec", type=float, default=10.0, help="赎回到账轮询等待秒数")
    args = parser.parse_args()
    try:
        run_micro_verification(
            amount=args.amount,
            asset=args.asset,
            product_id=args.product_id,
            wait_sec=args.wait_sec,
        )
    except Exception as exc:
        print(f"❌ 验证失败: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
