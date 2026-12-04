"""算仓、四重风控截断、小资金防畸变、8 槽排位与 NYSE 交易日历单元测试。"""

from __future__ import annotations

from datetime import date

from bot.core.models import ContractSpec, PositionRecord, SignalCandidate
from bot.core.portfolio import check_drawdown_breaker, compute_order_plan, rank_and_filter_candidates
from bot.data.calendar_us import is_nyse_early_close, is_nyse_trading_day, next_trading_day


def _spec(symbol: str = "NVDAUSDT", step: float = 0.01, min_qty: float = 0.01, min_notional: float = 5.0) -> ContractSpec:
    return ContractSpec(
        symbol=symbol,
        status="TRADING",
        contract_type="TRADIFI_PERPETUAL",
        tick_size=0.01,
        step_size=step,
        min_qty=min_qty,
        min_notional=min_notional,
    )


def test_sizing_1k_and_10k_standard():
    """验证 1,000U 灰度期与 10,000U 正式期严格按 1R=1% 计算并向下取整。"""
    sp = _spec("NVDAUSDT", step=0.01)
    # 价格 150, ATR=5.4 (3.6%), 引擎A SL=139.2 (stop_dist=10.8)
    p1k = compute_order_plan(1000.0, 1000.0, "NVDAUSDT", "A", 150.0, 139.2, 5.4, 0.0, sp)
    assert p1k.accepted
    assert p1k.qty == 0.92  # floor(10 / 10.8 = 0.9259) -> 0.92
    assert p1k.actual_risk_usd <= 10.0

    p10k = compute_order_plan(10000.0, 10000.0, "NVDAUSDT", "A", 150.0, 139.2, 5.4, 0.0, sp)
    assert p10k.accepted
    assert p10k.qty == 9.25  # floor(100 / 10.8 = 9.2592) -> 9.25
    assert p10k.actual_risk_usd <= 100.0


def test_sizing_small_account_distortion_guard():
    """验证 1,000U 小资金遇到粗步长高价股（实际风险 < 0.5R）时自动拦截不硬买。"""
    sp = _spec("LLYUSDT", step=0.1, min_qty=0.1)
    # 价格 1400, SL=1330 (stop_dist=70), 理论 10/70 = 0.142 -> floor(0.1) -> 风险=7U (0.7R OK)
    ok = compute_order_plan(1000.0, 1000.0, "LLYUSDT", "A", 1400.0, 1330.0, 35.0, 0.0, sp)
    assert ok.accepted

    # 若步长为 1.0 股，1000U 下 floor(0.142)=0 < min_qty -> 拦截
    sp_coarse = _spec("LLYUSDT", step=1.0, min_qty=1.0)
    bad = compute_order_plan(1000.0, 1000.0, "LLYUSDT", "A", 1400.0, 1330.0, 35.0, 0.0, sp_coarse)
    assert not bad.accepted


def test_sizing_caps_and_gap_guards():
    """验证 35% 单仓上限、2.5x 总杠杆上限与隔夜跳空弃单保护。"""
    sp = _spec("MSFTUSDT", step=0.01)
    # 极窄止损触发 35% 单仓截断 (10000 * 35% = 3500U)
    capped = compute_order_plan(10000.0, 10000.0, "MSFTUSDT", "A", 400.0, 396.0, 10.0, 0.0, sp)
    assert capped.accepted
    assert capped.target_notional <= 3500.0

    # 组合已满 2.5x (25,000U) 拒绝开新仓
    full_lev = compute_order_plan(10000.0, 10000.0, "MSFTUSDT", "A", 400.0, 380.0, 10.0, 25000.0, sp)
    assert not full_lev.accepted

    # 隔夜跳空跌穿止损 -> 弃单
    gap_dn = compute_order_plan(10000.0, 10000.0, "MSFTUSDT", "A", 375.0, 380.0, 10.0, 0.0, sp)
    assert not gap_dn.accepted

    # 隔夜暴涨超过 5xATR -> 弃单
    gap_up = compute_order_plan(10000.0, 10000.0, "MSFTUSDT", "A", 435.0, 380.0, 10.0, 0.0, sp)
    assert not gap_up.accepted


def test_slots_rs63_ranking_and_anti_merge():
    """验证 A4/B2/C2 槽位配额、RS63 降序抢槽与组合级防合仓。"""
    active = {
        "NVDAUSDT": PositionRecord("NVDAUSDT", "英伟达", "A", 1.0, 150.0, 140.0, 140.0, None, 150.0, "sl1", "", "2026-12-01")
    }
    cands = [
        SignalCandidate("2026-12-04", "NVDAUSDT", "英伟达", "tech_us", "C", 148.0, 130.0, 5.0, 3.4, 0.50),  # 同票防合仓跳过
        SignalCandidate("2026-12-04", "AMDUSDT", "AMD", "tech_us", "A", 160.0, 150.0, 5.0, 3.1, 0.10),
        SignalCandidate("2026-12-04", "AVGOUSDT", "博通", "tech_us", "A", 340.0, 320.0, 10.0, 2.9, 0.35),
        SignalCandidate("2026-12-04", "MUUSDT", "美光", "tech_us", "A", 120.0, 110.0, 5.0, 4.1, 0.28),
        SignalCandidate("2026-12-04", "TSLAUSDT", "特斯拉", "tech_us", "A", 420.0, 390.0, 15.0, 3.5, 0.20),
        SignalCandidate("2026-12-04", "SOXLUSDT", "三倍芯片", "etf_pos", "B", 35.0, 30.0, 2.5, 7.1, 0.40),
    ]
    sel = rank_and_filter_candidates(cands, active, max_total_slots=8, cap_a=4, cap_b=2, cap_c=2, anti_merge=True)
    syms = [c.symbol for c in sel]
    # NVDA 已有 A 仓 -> 防合仓跳过 C；A 已有 1 槽，最多再录 3 槽 (AVGO, MU, TSLA)，AMD 排第 4 被截断；SOXL 录 B 槽
    assert "NVDAUSDT" not in syms
    assert "AMDUSDT" not in syms
    assert syms == ["SOXLUSDT", "AVGOUSDT", "MUUSDT", "TSLAUSDT"]


def test_drawdown_breaker_and_nyse_calendar():
    """验证 15% 回撤熔断与 2026 年 NYSE 节假日/早收盘日历。"""
    tripped, dd = check_drawdown_breaker(849.0, 1000.0, 0.15)
    assert tripped and dd > 0.15
    ok, dd2 = check_drawdown_breaker(900.0, 1000.0, 0.15)
    assert (not ok) and abs(dd2 - 0.10) < 1e-9

    assert not is_nyse_trading_day(date(2026, 4, 3))    # 2026 Good Friday
    assert not is_nyse_trading_day(date(2026, 11, 26))  # 2026 Thanksgiving
    assert is_nyse_early_close(date(2026, 11, 27))      # 2026 Black Friday 13:00 ET
    assert not is_nyse_trading_day(date(2026, 12, 25))  # 2026 Christmas
    assert next_trading_day(date(2026, 12, 4)) == date(2026, 12, 7)
