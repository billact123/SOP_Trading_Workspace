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
    out = {
        "funding_free": 0.0,
        "funding_locked": 0.0,
        "funding_freeze": 0.0,
        "spot_free": 0.0,
        "spot_locked": 0.0,
        "spot_freeze": 0.0,
    }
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
            out["spot_locked"] += float(r.get("locked", 0.0) or 0.0)
            out["spot_freeze"] += float(r.get("freeze", 0.0) or 0.0)
    return out


def _snapshot_unsettled_usdc(ex: Any) -> float:
    """B19: 读取未结算稳定币金额，若适配器支持且结构异常则报错拒绝假通过。"""
    if not hasattr(ex, "_signed_request"):
        return 0.0
    raw = ex._signed_request("GET", "/sapi/v1/equity/unsettled-balance")
    if isinstance(raw, list):
        rows = raw
    elif isinstance(raw, dict) and isinstance(raw.get("data"), list):
        rows = raw["data"]
    else:
        raise RuntimeError(f"未结算余额接口返回畸形结构，拒绝继续验收: {raw}")
    tot = 0.0
    for r in rows:
        if not isinstance(r, dict):
            raise RuntimeError(f"未结算余额包含非字典行: {r!r}")
        if str(r.get("asset", "")).upper() == ALLOWED_MICRO_ASSET:
            tot += float(r.get("unsettledBalance", r.get("amount", r.get("balance", 0.0))) or 0.0)
    return tot


def _verify_history_record_strict(
    op_type: str,
    st: Dict[str, Any],
    expected_biz_id: str,
    expected_asset: str,
    expected_pid: str,
    expected_amt: float,
) -> None:
    """B19: 逐字段核验官方历史回执（业务号、资产、产品、金额与 Funding 钱包），拒绝伪终态假通过。"""
    rec = st.get("record")
    if not isinstance(rec, dict):
        raise RuntimeError(f"{op_type} 历史终态缺少 record 明细: {st}")
    id_key = "purchaseId" if op_type == "SUBSCRIBE" else "redeemId"
    wallet_key = "sourceAccount" if op_type == "SUBSCRIBE" else "destAccount"
    rec_id = str(rec.get(id_key, "") or "").strip()
    if rec_id and rec_id != expected_biz_id:
        raise RuntimeError(f"{op_type} 历史业务号不匹配: 期望 {expected_biz_id}, 实际 {rec_id}")
    rec_asset = str(rec.get("asset", "") or "").strip().upper()
    if rec_asset != expected_asset:
        raise RuntimeError(f"{op_type} 历史资产不匹配: 期望 {expected_asset}, 实际 {rec_asset!r} ({rec})")
    rec_pid = str(rec.get("productId") or rec.get("projectId") or "").strip()
    if rec_pid and rec_pid != expected_pid:
        raise RuntimeError(f"{op_type} 历史产品不匹配: 期望 {expected_pid}, 实际 {rec_pid!r} ({rec})")
    try:
        rec_amt = float(rec.get("amount", st.get("amount", 0.0)) or 0.0)
    except Exception as exc:
        raise RuntimeError(f"{op_type} 历史金额解析失败: {rec}") from exc
    if abs(rec_amt - expected_amt) > 0.005:
        raise RuntimeError(f"{op_type} 历史金额不匹配: 期望 {expected_amt:.2f}, 实际 {rec_amt:.6f} ({rec})")
    rec_wallet = str(rec.get(wallet_key, "") or "").strip().upper()
    if rec_wallet not in ("FUNDING", "FUND"):
        raise RuntimeError(f"{op_type} 历史钱包非 FUNDING: {wallet_key}={rec_wallet!r} ({rec})")
    if op_type == "SUBSCRIBE" and rec.get("amtFromSpot") is not None:
        try:
            if float(rec.get("amtFromSpot") or 0.0) > 1e-8:
                raise RuntimeError(f"申购意外动用 Spot 资金: amtFromSpot={rec.get('amtFromSpot')} ({rec})")
        except ValueError as exc:
            raise RuntimeError(f"amtFromSpot 字段异常: {rec}") from exc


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
    recheck_delay_sec: float = 0.0,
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

    # 1. API 权限红线校验（B17: 严格布尔类型核验）
    perms = ex.check_api_restrictions()
    if perms.get("checked") is not True:
        raise RuntimeError(f"API 权限未完成核验: {perms}")
    if perms.get("enableWithdrawals") is not False:
        raise RuntimeError(f"安全红线：提现权限未关闭: {perms}")
    if perms.get("enableSpotAndMarginTrading") is not True:
        raise RuntimeError(f"缺少现货及杠杆交易权限 (enableSpotAndMarginTrading=True): {perms}")
    print(f"[1/6] API 权限校验通过: {perms}")

    # 2. 产品绑定、可申可赎与个人剩余额度校验（B18）
    info = ex.get_simple_earn_product_info(asset=a, product_id=product_id, force_refresh=True)
    if not info:
        raise RuntimeError(f"未找到 {a} 活期产品 {product_id}")
    if (
        str(info.get("status", "")).upper() != "PURCHASING"
        or (info.get("canPurchase") is not True)
        or (info.get("isSoldOut") is not False)
        or (info.get("canRedeem") is not True)
    ):
        raise RuntimeError(f"产品 {product_id} 资格字段不满足可申且可赎要求: {info}")
    min_p = float(info.get("minPurchaseAmount", 0.01) or 0.01)
    if amt < min_p:
        raise RuntimeError(f"测试金额 {amt:.2f} 小于产品最低申购额 {min_p}")
    pid = str(info["productId"]).strip()
    if hasattr(ex, "get_simple_earn_personal_left_quota"):
        left_q = ex.get_simple_earn_personal_left_quota(pid)
        if left_q is not None and Decimal(str(left_q)) < Decimal(str(amt)):
            raise RuntimeError(f"个人剩余申购额度 {left_q} 小于测试金额 {amt:.2f}")
    print(f"[2/6] 产品资格校验通过: productId={pid}, asset={info.get('asset')}, status={info.get('status')}, APR={info.get('latestAnnualPercentageRate')}")

    # 3. 初始双侧完整基线（含 locked/freeze/unsettled）与外部流水 ID 快照（B19）
    start_ms = int(time.time() * 1000)
    before_w = _snapshot_wallet_usdc(ex)
    before_earn = ex.get_simple_earn_flexible_balance(a, product_id=pid)
    before_unsettled = _snapshot_unsettled_usdc(ex)
    before_flow_ids = _fetch_flow_ids_strict(ex, start_time_ms=start_ms - 3600 * 1000)
    print(
        f"[3/6] 初始基线: Funding(free={before_w['funding_free']:.6f}, locked={before_w['funding_locked']:.6f}, freeze={before_w['funding_freeze']:.6f}), "
        f"Spot(free={before_w['spot_free']:.6f}), SimpleEarn={before_earn:.6f}, Unsettled={before_unsettled:.6f}, 已有外部流水数={len(before_flow_ids)}"
    )
    if before_w["funding_free"] < amt:
        raise RuntimeError(f"Funding 可用 {a} ({before_w['funding_free']:.4f}) 小于测试金额 {amt:.2f}")

    # 4. 申购 Funding -> Simple Earn 并查官方终态 SUCCESS + 双侧变动（B19/B20）
    sub_res = ex.subscribe_simple_earn_flexible(Decimal(f"{amt:.2f}"), asset=a, product_id=pid)
    if not sub_res.get("success"):
        raise RuntimeError(
            f"Simple Earn 申购未成功（unknown_outcome={sub_res.get('unknown_outcome')}；若为 True 严禁盲目重试，请先查 subscriptionRecord 与 Funding/Earn 余额）: {sub_res}"
        )
    purchase_id = str(sub_res["purchase_id"])
    print(f"[4/6] 申购已受理: purchaseId={purchase_id}, amount={amt:.2f} {a}，正在核验官方终态 SUCCESS 与双侧变动...")

    try:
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
                f"申购 purchaseId={purchase_id} 未在 {w_sec:.0f}s 内确认终态 SUCCESS (当前={sub_st})"
            )
        _verify_history_record_strict("SUBSCRIBE", sub_st, purchase_id, a, pid, amt)
        mid_w = _snapshot_wallet_usdc(ex)
        mid_earn = ex.get_simple_earn_flexible_balance(a, product_id=pid)
        earn_delta = mid_earn - before_earn
        funding_delta = mid_w["funding_free"] - before_w["funding_free"]
        if abs(earn_delta - amt) > 0.005 or abs(funding_delta + amt) > 0.005:
            raise RuntimeError(
                f"申购后双侧变动异常: 期望 ΔEarn=+{amt:.2f} / ΔFunding=-{amt:.2f}, "
                f"实际 ΔEarn={earn_delta:+.6f} / ΔFunding={funding_delta:+.6f}"
            )
        if abs(mid_w["funding_locked"] - before_w["funding_locked"]) > 0.005 or abs(mid_w["funding_freeze"] - before_w["funding_freeze"]) > 0.005:
            raise RuntimeError(f"申购后 Funding locked/freeze 出现异常变化: before={before_w}, mid={mid_w}")
        print(f"      申购终态 SUCCESS 及双侧核验通过: ΔEarn={earn_delta:+.6f}, ΔFunding={funding_delta:+.6f} {a}")
    except Exception as exc:
        raise RuntimeError(
            f"[中断恢复指引] 申购已受理 purchaseId={purchase_id} (金额 {amt:.2f} {a}, 阶段=申购核验)，"
            f"请先查询 subscriptionRecord 与 Simple Earn/Funding 余额再决定处置（切勿盲目重复申购或赎回）: {exc}"
        ) from exc

    # 5. 严格按额赎回 Simple Earn -> Funding（B20: wait_sec=0 受理后立刻打印 redeemId，再在脚本内轮询并逐字段核验）
    red_res = ex.redeem_simple_earn_flexible(
        Decimal(f"{amt:.2f}"),
        asset=a,
        product_id=pid,
        redeem_all=False,
        allow_redeem_all=False,
        wait_sec=0.0,
    )
    if not red_res.get("success"):
        if red_res.get("unknown_outcome"):
            raise RuntimeError(
                f"[中断恢复指引] 定额赎回结果未知 (purchaseId={purchase_id}, 金额 {amt:.2f} {a})！"
                f"严禁手工补发赎回，请先查询 redemptionRecord 与 Funding/Earn 余额确认是否已执行: {red_res}"
            )
        raise RuntimeError(
            f"[中断恢复指引] 定额赎回明确被拒 (purchaseId={purchase_id}, 预计 {amt:.2f} {a} 仍在活期中)，"
            f"请先核查 redemptionRecord 与活期余额后再人工处置: {red_res}"
        )
    redeem_id = str(red_res["redeem_id"])
    if red_res.get("redeem_all") is not False:
        raise RuntimeError(f"安全红线异常：redeem_all 必须为 False，实际返回 {red_res}")
    print(f"[5/6] 定额赎回已受理: redeemId={redeem_id}, amount={amt:.2f} {a}，正在核验官方终态 PAID 与双侧回归...")

    try:
        red_ok = False
        red_deadline = time.monotonic() + w_sec
        red_st: Dict[str, Any] = {}
        while time.monotonic() < red_deadline:
            red_st = ex.get_simple_earn_op_status("REDEEM", redeem_id, asset=a, product_id=pid, start_time_ms=start_ms - 60000)
            if red_st.get("terminal"):
                red_ok = bool(red_st.get("ok"))
                break
            time.sleep(min(1.0, max(0.05, red_deadline - time.monotonic())))
        if not red_ok:
            raise RuntimeError(
                f"定额赎回 redeemId={redeem_id} 未在 {w_sec:.0f}s 内确认终态 PAID (当前={red_st})；切勿重复赎回！"
            )
        _verify_history_record_strict("REDEEM", red_st, redeem_id, a, pid, amt)

        after_w = _snapshot_wallet_usdc(ex)
        after_earn = ex.get_simple_earn_flexible_balance(a, product_id=pid)
        after_unsettled = _snapshot_unsettled_usdc(ex)
        diff_free = abs(after_w["funding_free"] - before_w["funding_free"])
        diff_locked = abs(after_w["funding_locked"] - before_w["funding_locked"])
        diff_freeze = abs(after_w["funding_freeze"] - before_w["funding_freeze"])
        diff_spot = abs(after_w["spot_free"] - before_w["spot_free"])
        diff_spot_l = abs(after_w["spot_locked"] - before_w["spot_locked"])
        diff_spot_f = abs(after_w["spot_freeze"] - before_w["spot_freeze"])
        diff_earn = abs(after_earn - before_earn)
        diff_unsettled = abs(after_unsettled - before_unsettled)
        print(
            f"      定额赎回终态 PAID 通过(redeemId={redeem_id}): "
            f"ΔFundingFree={diff_free:.6f}, ΔLocked={diff_locked:.6f}, ΔFreeze={diff_freeze:.6f}, "
            f"ΔSpot={diff_spot:.6f}, ΔEarn={diff_earn:.6f}, ΔUnsettled={diff_unsettled:.6f}"
        )
        if any(d > 0.005 for d in (diff_free, diff_locked, diff_freeze, diff_spot, diff_spot_l, diff_spot_f, diff_earn, diff_unsettled)):
            raise RuntimeError(
                f"全字段余额精确回归未达标(容差 0.005): ΔFree={diff_free:.6f}, ΔLocked={diff_locked:.6f}, "
                f"ΔFreeze={diff_freeze:.6f}, ΔSpot={diff_spot:.6f}, ΔEarn={diff_earn:.6f}, ΔUnsettled={diff_unsettled:.6f}"
            )
    except Exception as exc:
        raise RuntimeError(
            f"[中断恢复指引] 赎回已受理 redeemId={redeem_id} (purchaseId={purchase_id}, 金额 {amt:.2f} {a})，"
            f"严禁盲目补发赎回！请先查询 redemptionRecord 与 Funding/Earn 余额核实状态: {exc}"
        ) from exc

    # 6. 外部资金流水严格零污染核验（即时 + 可选延迟复查）
    after_flow_ids = _fetch_flow_ids_strict(ex, start_time_ms=start_ms - 3600 * 1000)
    new_flow_ids = sorted(after_flow_ids - before_flow_ids)
    if recheck_delay_sec > 0.0 and not new_flow_ids:
        time.sleep(min(float(recheck_delay_sec), 10.0))
        after_flow_ids2 = _fetch_flow_ids_strict(ex, start_time_ms=start_ms - 3600 * 1000)
        new_flow_ids = sorted(after_flow_ids2 - before_flow_ids)
    print(f"[6/6] 外部资金流水污染检查: 新增外部流水 ID={len(new_flow_ids)} 条 (期望 0)")
    if new_flow_ids:
        raise RuntimeError(f"检测到测试期间出现新增外部流水 ID（请人工核对是否为并发划转或 Simple Earn 衍生流水）: {new_flow_ids}")

    print("✅ Simple Earn 活期 USDC 严格按额微额闭环 6/6 全部通关（SUCCESS+PAID 逐字段核验、全钱包精确回归、零外部流水污染）！")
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
    parser.add_argument("--recheck-delay-sec", type=float, default=3.0, help="外部流水延迟复查秒数（默认 3.0s）")
    args = parser.parse_args()
    try:
        run_micro_verification(
            amount=args.amount,
            asset=args.asset,
            product_id=args.product_id,
            wait_sec=args.wait_sec,
            recheck_delay_sec=args.recheck_delay_sec,
        )
    except Exception as exc:
        print(f"❌ 验证失败: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
