"""币安美股子账号 Simple Earn 活期 USDC 严格按额微额实盘闭环验证脚本（硬上限 <= 5.00 USDC，硬禁全赎）。

安全红线（对齐独立审计 07 / 08 / 18 / 19 / 25 / 26）：
1. 严格锁定 asset == "USDC"，提交前通过 flexible/list 强制校验 productId 归属 USDC、未售罄、可申可赎及额度；
2. 金额与等待时间均先校验 math.isfinite()，再用 Decimal 精确十进制量化，硬拦截 NaN/Inf 及超出 [0.10, 5.00]；
3. 赎回严格传入 allow_redeem_all=False, redeem_all=False（绝不触发任何显式或隐式 redeemAll）；
4. 申购与赎回均查官方历史终态（SUCCESS / PAID）并立刻打印 purchaseId / redeemId 便于中断核验恢复；
5. 外部资金流水检查严格校验 not last_flow_fetch_had_error 并采用操作前后 ID 集合差集比对，Funding 回归误差 <= 0.005 USDC。

用法（东京 VPS 容器内执行）：
  sudo docker exec sop-us-v4-bot python -m bot.verify_simple_earn_micro --amount 2.0
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import time
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from pathlib import Path
from typing import Any, Dict, Set

import yaml

from bot.core.models import SymbolConfig
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter

MAX_MICRO_AMOUNT_USDC = Decimal("5.00")
MIN_MICRO_AMOUNT_USDC = Decimal("0.10")
ALLOWED_MICRO_ASSET = "USDC"


def validate_micro_amount(amount: float) -> float:
    """严格校验微额测试金额：拒 NaN/Inf，Decimal 精确量化至 2 位小数并限 [0.10, 5.00] USDC。"""
    try:
        val = float(amount)
    except Exception as exc:
        raise ValueError(f"安全红线拦截：无效金额 {amount!r}") from exc
    if not math.isfinite(val):
        raise ValueError(f"安全红线拦截：金额必须为有限数值，收到 {amount!r}")
    try:
        d = Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    except InvalidOperation as exc:
        raise ValueError(f"安全红线拦截：无法解析十进制金额 {amount!r}") from exc
    if d < MIN_MICRO_AMOUNT_USDC or d > MAX_MICRO_AMOUNT_USDC:
        raise ValueError(
            f"安全红线拦截：微额验证金额必须在 [{MIN_MICRO_AMOUNT_USDC}, {MAX_MICRO_AMOUNT_USDC}] USDC 之间，收到 {d}"
        )
    return float(d)


def validate_micro_asset(asset: str) -> str:
    a = str(asset or "").strip().upper()
    if a != ALLOWED_MICRO_ASSET:
        raise ValueError(f"安全红线拦截：微额验证脚本仅允许 {ALLOWED_MICRO_ASSET}，拒绝 {a!r}")
    return a


def validate_wait_sec(wait_sec: float) -> float:
    val = float(wait_sec)
    if (not math.isfinite(val)) or val < 1.0 or val > 30.0:
        raise ValueError(f"安全红线拦截：wait_sec 必须在 [1.0, 30.0] 秒有限区间内，收到 {wait_sec!r}")
    return val


def _snapshot_wallet_usdc(ex: BinanceEquitySpotAdapter) -> Dict[str, float]:
    rows = ex._fetch_wallet_rows()
    out = {"funding_free": 0.0, "funding_locked": 0.0, "funding_freeze": 0.0, "spot_free": 0.0}
    for r in rows:
        if str(r.get("asset", "")).upper() != ALLOWED_MICRO_ASSET:
            continue
        w = str(r.get("_wallet", "funding"))
        if w == "funding":
            out["funding_free"] += float(r.get("free", 0.0) or 0.0)
            out["funding_locked"] += float(r.get("locked", 0.0) or 0.0)
            out["funding_freeze"] += float(r.get("freeze", 0.0) or 0.0)
        else:
            out["spot_free"] += float(r.get("free", 0.0) or 0.0)
    return out


def _fetch_flow_ids_strict(ex: BinanceEquitySpotAdapter, start_time_ms: int) -> Set[str]:
    ex.last_flow_fetch_had_error = False
    flows = ex.get_capital_flows(start_time_ms=start_time_ms)
    if bool(getattr(ex, "last_flow_fetch_had_error", False)):
        raise RuntimeError("外部资金流水查询存在部分/全部失败 (last_flow_fetch_had_error=True)，拒绝假通过！")
    return {str(f.get("external_id", "")) for f in flows if f.get("external_id")}


def run_micro_verification(
    amount: float = 2.0,
    asset: str = "USDC",
    product_id: str = "USDC001",
    wait_sec: float = 15.0,
    adapter: Any = None,
) -> Dict[str, Any]:
    amt = validate_micro_amount(amount)
    a = validate_micro_asset(asset)
    w_sec = validate_wait_sec(wait_sec)

    if adapter is None:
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
        ex: Any = BinanceEquitySpotAdapter(universe=uni, api_key=api_key, api_secret=api_secret)
    else:
        ex = adapter

    # 1. API 权限红线校验
    perms = ex.check_api_restrictions()
    if not perms.get("checked"):
        raise RuntimeError(f"API 权限未完成核验: {perms}")
    if perms.get("enableWithdrawals") is not False:
        raise RuntimeError(f"安全红线：提现权限未关闭: {perms}")
    if perms.get("enableSpotAndMarginTrading") is not True:
        raise RuntimeError(f"缺少现货及杠杆交易权限 (enableSpotAndMarginTrading=True): {perms}")
    print(f"[1/6] API 权限校验通过: {perms}")

    # 2. 产品绑定与额度校验
    info = ex.get_simple_earn_product_info(asset=a, product_id=product_id, force_refresh=True)
    if not info:
        raise RuntimeError(f"未找到 {a} 活期产品 {product_id}")
    if str(info.get("status", "")).upper() != "PURCHASING" or (not bool(info.get("canPurchase"))) or bool(info.get("isSoldOut")):
        raise RuntimeError(f"产品 {product_id} 当前不可申购或已售罄: {info}")
    if info.get("canRedeem") is False:
        raise RuntimeError(f"产品 {product_id} 当前不可赎回: {info}")
    min_p = float(info.get("minPurchaseAmount", 0.01) or 0.01)
    if amt < min_p:
        raise RuntimeError(f"测试金额 {amt:.2f} 小于产品最低申购额 {min_p}")
    pid = str(info["productId"]).strip()
    print(f"[2/6] 产品资格校验通过: productId={pid}, asset={info.get('asset')}, status={info.get('status')}, APR={info.get('latestAnnualPercentageRate')}")

    # 3. 初始双侧基线与外部流水 ID 快照
    start_ms = int(time.time() * 1000)
    before_w = _snapshot_wallet_usdc(ex)
    before_earn = ex.get_simple_earn_flexible_balance(a, product_id=pid)
    before_flow_ids = _fetch_flow_ids_strict(ex, start_time_ms=start_ms - 3600 * 1000)
    print(
        f"[3/6] 初始基线: FundingFree={before_w['funding_free']:.6f}, SpotFree={before_w['spot_free']:.6f}, "
        f"SimpleEarn={before_earn:.6f}, 已有外部流水数={len(before_flow_ids)}"
    )
    if before_w["funding_free"] < amt:
        raise RuntimeError(f"Funding 可用 {a} ({before_w['funding_free']:.4f}) 小于测试金额 {amt:.2f}")

    # 4. 申购 Funding -> Simple Earn 并查官方终态 SUCCESS
    sub_res = ex.subscribe_simple_earn_flexible(amt, asset=a, product_id=pid)
    if not sub_res.get("success"):
        raise RuntimeError(f"Simple Earn 申购未成功（如 unknown_outcome=True 请先查历史记录切勿盲目重试）: {sub_res}")
    purchase_id = str(sub_res["purchase_id"])
    print(f"[4/6] 申购已受理: purchaseId={purchase_id}, amount={amt:.2f} {a}，正在核验官方终态 SUCCESS...")

    sub_ok = False
    sub_deadline = time.monotonic() + w_sec
    sub_st: Dict[str, Any] = {}
    while time.monotonic() < sub_deadline:
        sub_st = ex.get_simple_earn_op_status("SUBSCRIBE", purchase_id, asset=a, product_id=pid, start_time_ms=start_ms - 60000)
        if sub_st.get("terminal"):
            sub_ok = bool(sub_st.get("ok"))
            break
        time.sleep(min(1.0, max(0.05, sub_deadline - time.monotonic())))
    if not sub_ok:
        raise RuntimeError(
            f"申购 purchaseId={purchase_id} 未在 {w_sec:.0f}s 内确认终态 SUCCESS (当前={sub_st})；"
            f"请核对 Simple Earn 持仓（预计残留 {amt:.2f} {a}）并先查 subscriptionRecord 再人工处置。"
        )
    mid_earn = ex.get_simple_earn_flexible_balance(a, product_id=pid)
    earn_delta = mid_earn - before_earn
    if abs(earn_delta - amt) > 0.01:
        raise RuntimeError(
            f"申购后活期增量异常(疑似并发变动): 期望 +{amt:.2f}, 实际 {earn_delta:+.6f} (before={before_earn:.6f}, mid={mid_earn:.6f}, purchaseId={purchase_id})；"
            f"已中止赎回防止误操作，请人工核对。"
        )
    print(f"      申购终态 SUCCESS 核验通过: ΔEarn={earn_delta:+.6f} {a}")

    # 5. 严格按额赎回 Simple Earn -> Funding（硬禁 redeemAll）并查官方终态 PAID
    red_res = ex.redeem_simple_earn_flexible(
        amt,
        asset=a,
        product_id=pid,
        redeem_all=False,
        allow_redeem_all=False,
        wait_sec=w_sec,
    )
    if not red_res.get("success"):
        raise RuntimeError(
            f"定额赎回受理失败(purchaseId={purchase_id} 仍可能有 {amt:.2f} {a} 在活期中，请核对后人工定额赎回): {red_res}"
        )
    redeem_id = str(red_res["redeem_id"])
    if red_res.get("redeem_all") is not False:
        raise RuntimeError(f"安全红线异常：redeem_all 必须为 False，实际返回 {red_res}")
    if not red_res.get("settled"):
        raise RuntimeError(
            f"定额赎回 redeemId={redeem_id} 未在 {w_sec:.0f}s 内确认终态 PAID (status={red_res.get('terminal_status')})；"
            f"切勿重复赎回，请稍后查询 redemptionRecord。"
        )

    after_w = _snapshot_wallet_usdc(ex)
    after_earn = ex.get_simple_earn_flexible_balance(a, product_id=pid)
    diff_free = abs(after_w["funding_free"] - before_w["funding_free"])
    diff_spot = abs(after_w["spot_free"] - before_w["spot_free"])
    diff_earn = abs(after_earn - before_earn)
    print(
        f"[5/6] 定额赎回终态 PAID 通过(redeemId={redeem_id}): "
        f"FundingFree={after_w['funding_free']:.6f} (误差={diff_free:.6f}), Spot误差={diff_spot:.6f}, Earn误差={diff_earn:.6f}"
    )
    if diff_free > 0.005 or diff_spot > 0.005 or diff_earn > 0.005:
        raise RuntimeError(
            f"余额精确回归未达标(容差 0.005): ΔFunding={diff_free:.6f}, ΔSpot={diff_spot:.6f}, ΔEarn={diff_earn:.6f}"
        )

    # 6. 外部资金流水严格零污染核验（前后 ID 差集 + 无错误标志）
    after_flow_ids = _fetch_flow_ids_strict(ex, start_time_ms=start_ms - 3600 * 1000)
    new_flow_ids = sorted(after_flow_ids - before_flow_ids)
    print(f"[6/6] 外部资金流水污染检查: 新增外部流水 ID={len(new_flow_ids)} 条 (期望 0)")
    if new_flow_ids:
        raise RuntimeError(f"检测到测试期间出现新增外部流水 ID（请人工核对是否为并发划转或 Simple Earn 衍生流水）: {new_flow_ids}")

    print("✅ Simple Earn 活期 USDC 严格按额微额闭环 6/6 全部通关（SUCCESS+PAID 终态、精确回归、零外部流水污染）！")
    return {
        "ok": True,
        "asset": a,
        "product_id": pid,
        "amount": amt,
        "purchase_id": purchase_id,
        "redeem_id": redeem_id,
        "before_funding_free": before_w["funding_free"],
        "after_funding_free": after_w["funding_free"],
        "diff_free": diff_free,
        "new_flow_ids": new_flow_ids,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="币安美股子账号 Simple Earn 活期严格按额微额往返实盘验证（仅 USDC，上限 5.00）")
    parser.add_argument("--amount", type=float, default=2.0, help="测试金额 USDC（默认 2.0，硬上限 5.0）")
    parser.add_argument("--asset", type=str, default="USDC", help="仅允许 USDC")
    parser.add_argument("--product-id", type=str, default="USDC001", help="活期产品 ID（默认 USDC001，强制核验归属 USDC）")
    parser.add_argument("--wait-sec", type=float, default=15.0, help="终态轮询等待秒数（[1.0, 30.0]）")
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
