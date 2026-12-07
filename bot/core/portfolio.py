"""组合排槽（A4/B2/C2）、RS63 优先级排序、6 步算仓与硬风控熔断器。"""

from __future__ import annotations

import math
from decimal import Decimal, ROUND_DOWN
from typing import Dict, List, Tuple

from bot.core.models import ContractSpec, OrderPlan, PositionRecord, SignalCandidate


def floor_to_step(value: float, step: float) -> float:
    """严格向下取整到币安 stepSize / tickSize，绝不向上凑整放大风险。"""
    if step <= 0:
        return value
    d_val = Decimal(str(value))
    d_step = Decimal(str(step))
    floored = (d_val / d_step).to_integral_value(rounding=ROUND_DOWN) * d_step
    return float(floored)


def rank_and_filter_candidates(
    candidates: List[SignalCandidate],
    active_positions: Dict[str, PositionRecord],
    max_total_slots: int = 8,
    cap_a: int = 4,
    cap_b: int = 2,
    cap_c: int = 2,
    anti_merge: bool = True,
) -> List[SignalCandidate]:
    """按 RS63 降序排序（同票优先级 A > B > C），并按槽位配额与防合仓规则筛选。"""
    eng_rank = {"A": 0, "B": 1, "C": 2}
    ordered = sorted(
        candidates,
        key=lambda c: (-c.rs63, eng_rank.get(c.engine, 9), c.symbol),
    )

    all_open = [p for p in active_positions.values() if p.status == "OPEN"]
    used_syms = {p.symbol for p in all_open}
    open_list = [p for p in all_open if p.engine != "CORE"]
    c_a = sum(1 for p in open_list if p.engine == "A")
    c_b = sum(1 for p in open_list if p.engine == "B")
    c_c = sum(1 for p in open_list if p.engine == "C")
    total = len(open_list)

    selected: List[SignalCandidate] = []
    for cand in ordered:
        if total >= max_total_slots:
            break
        if anti_merge and cand.symbol in used_syms:
            continue
        if cand.engine == "A" and c_a >= cap_a:
            continue
        if cand.engine == "B" and c_b >= cap_b:
            continue
        if cand.engine == "C" and c_c >= cap_c:
            continue

        selected.append(cand)
        used_syms.add(cand.symbol)
        total += 1
        if cand.engine == "A":
            c_a += 1
        elif cand.engine == "B":
            c_b += 1
        else:
            c_c += 1

    return selected


def compute_order_plan(
    real_equity: float,
    capital_cap_usdt: float,
    symbol: str,
    engine: str,
    entry_est: float,
    initial_sl: float,
    atr14: float,
    current_total_notional: float,
    spec: ContractSpec,
    risk_per_trade: float = 0.01,
    max_single_notional_pct: float = 0.35,
    max_total_leverage: float = 2.5,
    min_risk_ratio: float = 0.50,
    max_risk_ratio: float = 1.35,
    min_sd_atr: float = 0.0,
) -> OrderPlan:
    """严格执行 6 步算仓与四重风控截断（含 1,000U 小资金精度防畸变校验）。"""
    effective_equity = (
        min(real_equity, capital_cap_usdt) if (capital_cap_usdt and capital_cap_usdt > 0) else real_equity
    )
    if effective_equity <= 0:
        return OrderPlan(accepted=False, symbol=symbol, engine=engine, reject_reason="有效本金<=0")

    if entry_est <= 0 or atr14 <= 0:
        return OrderPlan(accepted=False, symbol=symbol, engine=engine, reject_reason="开盘估价或ATR14非法")

    stop_dist = entry_est - initial_sl
    if stop_dist <= 0:
        return OrderPlan(
            accepted=False,
            symbol=symbol,
            engine=engine,
            reject_reason=f"隔夜跳空跌穿止损(估价{entry_est:.4f} <= SL {initial_sl:.4f})",
        )
    if min_sd_atr > 0 and stop_dist < min_sd_atr * atr14:
        return OrderPlan(
            accepted=False,
            symbol=symbol,
            engine=engine,
            reject_reason=f"开盘跳空逼近止损(止损距{stop_dist:.4f} < {min_sd_atr:.1f}xATR {min_sd_atr * atr14:.4f})",
        )
    if stop_dist > 5.0 * atr14:
        return OrderPlan(
            accepted=False,
            symbol=symbol,
            engine=engine,
            reject_reason=f"隔夜暴涨透支超过5xATR(止损距{stop_dist:.4f} > {5.0 * atr14:.4f})",
        )

    risk_usd = effective_equity * risk_per_trade
    raw_qty = risk_usd / stop_dist
    raw_notional = raw_qty * entry_est

    cap_single = effective_equity * max_single_notional_pct
    cap_portfolio = max(0.0, effective_equity * max_total_leverage - current_total_notional)
    target_notional = min(raw_notional, cap_single, cap_portfolio)
    if target_notional <= 0:
        return OrderPlan(
            accepted=False,
            symbol=symbol,
            engine=engine,
            reject_reason="组合总名义杠杆已达上限(2.5x)，无剩余额度",
        )

    qty = floor_to_step(target_notional / entry_est, spec.step_size)
    if qty < spec.min_qty or qty <= 0:
        return OrderPlan(
            accepted=False,
            symbol=symbol,
            engine=engine,
            reject_reason=f"取整后数量{qty}低于最小下单量minQty={spec.min_qty}",
        )

    actual_notional = qty * entry_est
    if actual_notional < spec.min_notional:
        return OrderPlan(
            accepted=False,
            symbol=symbol,
            engine=engine,
            reject_reason=f"名义金额{actual_notional:.2f}U低于minNotional={spec.min_notional:.2f}U",
        )

    actual_risk_usd = qty * stop_dist
    actual_risk_pct = actual_risk_usd / effective_equity
    risk_ratio = actual_risk_usd / risk_usd if risk_usd > 0 else 0.0

    # 仅在未触发单仓上限/组合上限截断时校验下限畸变；超上限畸变始终校验
    was_capped = target_notional < raw_notional - 1e-6
    if risk_ratio > max_risk_ratio:
        return OrderPlan(
            accepted=False,
            symbol=symbol,
            engine=engine,
            reject_reason=f"实际风险占比{risk_ratio:.2f}R超过上限{max_risk_ratio:.2f}R",
        )
    if (not was_capped) and (risk_ratio < min_risk_ratio):
        return OrderPlan(
            accepted=False,
            symbol=symbol,
            engine=engine,
            reject_reason=f"小资金精度受限(实际风险仅{risk_ratio:.2f}R < {min_risk_ratio:.2f}R)",
        )

    return OrderPlan(
        accepted=True,
        symbol=symbol,
        engine=engine,
        qty=qty,
        entry_est=entry_est,
        initial_sl=floor_to_step(initial_sl, spec.tick_size),
        target_notional=round(actual_notional, 4),
        actual_risk_usd=round(actual_risk_usd, 4),
        actual_risk_pct=round(actual_risk_pct, 6),
    )


def check_drawdown_breaker(
    real_equity: float,
    peak_equity: float,
    max_dd_pct: float = 0.15,
) -> Tuple[bool, float]:
    """检查账户净值自历史高点回撤是否触发熔断（默认 >= 15%）。"""
    if peak_equity <= 0 or real_equity <= 0:
        return False, 0.0
    dd = max(0.0, (peak_equity - real_equity) / peak_equity)
    return dd >= max_dd_pct, dd
