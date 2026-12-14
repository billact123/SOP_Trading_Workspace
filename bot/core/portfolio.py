"""组合排槽（A4/B2/C2）、RS63 优先级排序、6 步算仓与硬风控熔断器。"""

from __future__ import annotations

import math
from decimal import Decimal, ROUND_DOWN
from typing import Any, Dict, List, Optional, Tuple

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
    pre_truncate: bool = True,
) -> List[SignalCandidate]:
    """按 RS63 降序排序（同票优先级 A > B > C），并按槽位配额与防合仓规则筛选。

    pre_truncate=False（P1-4）时仅过滤已满配额与已持仓标的，保留全部顺延替补候选，
    交由开盘实盘校验时动态按槽位上限填满，杜绝高顺位被跳空/点差拒单后次优候选被提前丢弃。
    """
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
    seen_cands: set[str] = set()
    for cand in ordered:
        if total >= max_total_slots:
            break
        if anti_merge and cand.symbol in used_syms:
            continue
        if cand.symbol in seen_cands:
            continue
        if cand.engine == "A" and c_a >= cap_a:
            continue
        if cand.engine == "B" and c_b >= cap_b:
            continue
        if cand.engine == "C" and c_c >= cap_c:
            continue

        selected.append(cand)
        seen_cands.add(cand.symbol)
        if pre_truncate:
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


def compute_dd_throttle_multipliers(
    dd_pct: float,
    throttle_cfg: Optional[Dict],
    default_d1: float,
    default_d2: float,
    default_c1: float = 1.0,
    default_c2: float = 1.0,
    probation_active: bool = False,
) -> Tuple[float, float, str]:
    """H1 + P1-7: 渐进式动态回撤降档与熔断后重启试运行风控乘数。

    返回 (risk_mult, core_max_mult, tier_label):
      - 正常: dd < d1 -> (1.0, 1.0)
      - 一级降档: d1 <= dd < d2 -> (m1=0.65, c1)
      - 二级降档: dd >= d2 -> (m2=0.35, c2)
      - 熔断后 /resume 试运行期: risk_mult 额外封顶 <= probation_risk_mult (0.50)
    """
    cfg = throttle_cfg if isinstance(throttle_cfg, dict) else {}
    enabled = cfg.get("enabled", True) is not False
    prob_m = float(cfg.get("probation_risk_mult", 0.50))

    if not enabled:
        risk_mult, core_cap, label = 1.0, 1.0, "降档已关闭(1.00x)"
    else:
        d1 = float(cfg.get("tier1_dd", default_d1))
        d2 = float(cfg.get("tier2_dd", default_d2))
        m1 = float(cfg.get("tier1_risk_mult", 0.65))
        m2 = float(cfg.get("tier2_risk_mult", 0.35))
        c1 = float(cfg.get("tier1_core_cap", default_c1))
        c2 = float(cfg.get("tier2_core_cap", default_c2))
        if dd_pct >= d2:
            risk_mult, core_cap, label = m2, c2, f"二级降档({m2:.2f}x)"
        elif dd_pct >= d1:
            risk_mult, core_cap, label = m1, c1, f"一级降档({m1:.2f}x)"
        else:
            risk_mult, core_cap, label = 1.0, 1.0, "正常满档(1.00x)"

    if probation_active:
        risk_mult = min(risk_mult, prob_m)
        label = f"{label}+重启试运行(<={prob_m:.2f}x)"
    return risk_mult, core_cap, label


DEFAULT_US_SECTOR_MAP: Dict[str, str] = {
    "NVDA": "半导体与AI算力",
    "AVGO": "半导体与AI算力",
    "TSM": "半导体与AI算力",
    "AMD": "半导体与AI算力",
    "QCOM": "半导体与AI算力",
    "INTC": "半导体与AI算力",
    "ARM": "半导体与AI算力",
    "MU": "半导体与AI算力",
    "MRVL": "半导体与AI算力",
    "DELL": "半导体与AI算力",
    "ANET": "半导体与AI算力",
    "VRT": "半导体与AI算力",
    "ASML": "半导体与AI算力",
    "AMAT": "半导体与AI算力",
    "KLAC": "半导体与AI算力",
    "LRCX": "半导体与AI算力",
    "AAPL": "大型科技与云计算",
    "MSFT": "大型科技与云计算",
    "AMZN": "大型科技与云计算",
    "GOOGL": "大型科技与云计算",
    "META": "大型科技与云计算",
    "ORCL": "大型科技与云计算",
    "IBM": "大型科技与云计算",
    "ACN": "大型科技与云计算",
    "PLTR": "软件与网络安全",
    "CRWD": "软件与网络安全",
    "PANW": "软件与网络安全",
    "NET": "软件与网络安全",
    "NOW": "软件与网络安全",
    "SNOW": "软件与网络安全",
    "DDOG": "软件与网络安全",
    "ADBE": "软件与网络安全",
    "CRM": "软件与网络安全",
    "APP": "软件与网络安全",
    "TSLA": "消费与零售",
    "BABA": "消费与零售",
    "WMT": "消费与零售",
    "COST": "消费与零售",
    "PDD": "消费与零售",
    "CCL": "消费与零售",
    "UBER": "消费与零售",
    "SHOP": "消费与零售",
    "NKE": "消费与零售",
    "HD": "消费与零售",
    "MCD": "消费与零售",
    "SBUX": "消费与零售",
    "NFLX": "通信与媒体",
    "SPOT": "通信与媒体",
    "DIS": "通信与媒体",
    "LLY": "医药与医疗",
    "MRNA": "医药与医疗",
    "UNH": "医药与医疗",
    "NVO": "医药与医疗",
    "JNJ": "医药与医疗",
    "ABBV": "医药与医疗",
    "MRK": "医药与医疗",
    "REGN": "医药与医疗",
    "JPM": "金融与投行",
    "GS": "金融与投行",
    "BRK-B": "金融与投行",
    "RKT": "金融与投行",
    "V": "金融与投行",
    "MA": "金融与投行",
    "COIN": "金融与投行",
    "HOOD": "金融与投行",
    "MSTR": "金融与投行",
    "XOM": "工业与能源电力",
    "CAT": "工业与能源电力",
    "CEG": "工业与能源电力",
    "VST": "工业与能源电力",
    "GEV": "工业与能源电力",
    "LMT": "工业与能源电力",
    "RTX": "工业与能源电力",
    "BA": "工业与能源电力",
    "QQQ": "正向指数ETF",
    "SPY": "正向指数ETF",
    "IWM": "正向指数ETF",
    "SMH": "正向指数ETF",
    "SOXL": "正向指数ETF",
    "TQQQ": "正向指数ETF",
}


def resolve_symbol_sector(symbol: str, yahoo: str = "", explicit_sector: str = "") -> str:
    """解析美股标的所属行业；未登记标的返回独立隔离键 UNMAPPED:<TICKER>，杜绝混入公共“其他”桶误降权。"""
    exp = str(explicit_sector or "").strip()
    if exp and exp not in ("其他", "UNKNOWN", "UNMAPPED"):
        return exp
    yh = str(yahoo or "").strip().upper()
    if yh and yh in DEFAULT_US_SECTOR_MAP:
        return DEFAULT_US_SECTOR_MAP[yh]
    sym_u = str(symbol or "").strip().upper()
    base = sym_u[:-4] if (sym_u.endswith("USDT") or sym_u.endswith("USDC")) else sym_u
    if base in DEFAULT_US_SECTOR_MAP:
        return DEFAULT_US_SECTOR_MAP[base]
    alt = base.replace(".", "-")
    if alt in DEFAULT_US_SECTOR_MAP:
        return DEFAULT_US_SECTOR_MAP[alt]
    return f"UNMAPPED:{base or sym_u}"


def resolve_us_entry_risk(
    base_risk: float,
    throttle_mult: float,
    rs63: float,
    same_sector_open_count: int,
    sizing_cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[float, Dict[str, Any]]:
    """方案 2（美股线 U1_SECSCALE_80 + U4_RS_TILT_MILD）：仅缩放新开卫星单笔风险，不改信号/止损/宏观护盾。

    - U4_RS_TILT_MILD: 按入场 RS63 超额温和倾斜基础风险（基准 1.50% 下：>=+30% -> 1.75%，+10%~+30% -> 1.50%，<+10% -> 1.20%；若用户自定义 base_risk != 0.015，按 base_risk/0.015 等比缩放）；
    - U1_SECSCALE_80: 同行业已持仓槽位阶梯降权（第 1 槽 1.00x、第 2 槽 0.80x、第 3+ 槽 0.60x）；
    - 与 H1_US 回撤降档及熔断重启 50% 试运行期 throttle_mult 叠乘，并强制施加 <= max_single_risk * throttle_mult 硬上限护栏。
    """
    cfg = sizing_cfg if isinstance(sizing_cfg, dict) else {}
    enabled = cfg.get("enabled", True) is not False

    sec_cfg = cfg.get("sector_scaling") if isinstance(cfg.get("sector_scaling"), dict) else {}
    tilt_cfg = cfg.get("rs_risk_tilt") if isinstance(cfg.get("rs_risk_tilt"), dict) else {}
    sec_enabled = enabled and (sec_cfg.get("enabled", True) is not False)
    tilt_enabled = enabled and (tilt_cfg.get("enabled", True) is not False)

    raw_scales = sec_cfg.get("scales") or [1.00, 0.80, 0.60]
    scales = [float(x) for x in raw_scales] if len(raw_scales) >= 1 else [1.0]
    cnt = max(0, int(same_sector_open_count))
    sec_mult = scales[min(cnt, len(scales) - 1)] if sec_enabled else 1.0

    hi_thr = float(tilt_cfg.get("rs_hi_thr", 0.30))
    lo_thr = float(tilt_cfg.get("rs_lo_thr", 0.10))
    ref_base = 0.015
    scale_ratio = (float(base_risk) / ref_base) if float(base_risk) > 0 else 0.0
    hi_risk = float(tilt_cfg.get("hi_risk", 0.0175)) * scale_ratio
    mid_risk = float(tilt_cfg.get("mid_risk", 0.0150)) * scale_ratio
    lo_risk = float(tilt_cfg.get("lo_risk", 0.0120)) * scale_ratio

    rs_val = 0.0 if (rs63 is None or math.isnan(float(rs63))) else float(rs63)
    if not tilt_enabled:
        tilted_base = max(0.0, float(base_risk))
        tilt_tier = "FLAT"
    elif rs_val >= hi_thr - 1e-12:
        tilted_base = hi_risk
        tilt_tier = "RS>=30%"
    elif rs_val < lo_thr - 1e-12:
        tilted_base = lo_risk
        tilt_tier = "RS<10%"
    else:
        tilted_base = mid_risk
        tilt_tier = "RS10-30%"

    raw_cap_base = (
        float(cfg.get("max_single_risk_pct", 0.0175)) * scale_ratio
        if tilt_enabled
        else max(0.0, float(base_risk))
    )
    hard_cap = max(0.0, min(raw_cap_base * float(throttle_mult), raw_cap_base))
    raw_eff = max(0.0, tilted_base * sec_mult * float(throttle_mult))
    eff_risk = (
        min(raw_eff, hard_cap)
        if (sec_enabled or tilt_enabled)
        else max(0.0, float(base_risk) * float(throttle_mult))
    )

    tags: List[str] = []
    if tilt_enabled:
        tags.append(f"{tilt_tier}({tilted_base*100:.2f}%)")
    if sec_enabled and cnt > 0:
        tags.append(f"同业#{cnt+1}槽({sec_mult:.2f}x)")
    if float(throttle_mult) < 0.999:
        tags.append(f"H1({float(throttle_mult):.2f}x)")

    return eff_risk, {
        "enabled": bool(sec_enabled or tilt_enabled),
        "base_risk": float(base_risk),
        "tilted_base_risk": round(tilted_base, 8),
        "tilt_tier": tilt_tier,
        "rs63": round(rs_val, 6),
        "same_sector_open_count": cnt,
        "sector_slot_index": cnt + 1,
        "sector_mult": sec_mult,
        "throttle_mult": float(throttle_mult),
        "hard_cap_risk": round(hard_cap, 8),
        "effective_risk": round(eff_risk, 8),
        "tag": "·".join(tags) if tags else f"标准({eff_risk*100:.2f}%)",
    }
