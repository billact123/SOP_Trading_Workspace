"""基金份额净值（Unitized NAV）与外部出入金 / 资金费自动对齐账本。

核心目标:
1. 自动识别币安官方出入金流水（永续 TRANSFER / 现货子账号划转与充提），按当前单位净值 NAV 折算增减份额；
   转入/转出瞬间 NAV 纹丝不动，彻底杜绝“提现误触发 35%/40% 回撤熔断”与“入金伪造收益率”。
2. 同步币安真实 8H 资金费（FUNDING_FEE），按 external_id 幂等去重入库。
3. 提供空仓残差异常检测告警与 /deposit /withdraw 手动校准工具，保证账本可追溯、零误判。
"""

from __future__ import annotations

import html
import json
import logging
import math
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from bot.core.portfolio import check_drawdown_breaker

logger = logging.getLogger(__name__)
_LEDGER_LOCK = threading.RLock()
DORMANT_EQUITY_THRESHOLD = 10.0


@dataclass
class NavStatus:
    """单次净值对齐与风控状态快照。"""

    real_equity: float
    effective_equity: float
    nav: float
    peak_nav: float
    eq_peak_adjusted: float
    shares: float
    net_principal: float
    cum_strategy_pnl: float
    dd_pct: float
    tripped: bool
    new_flows: List[Dict[str, Any]] = field(default_factory=list)
    new_funding_count: int = 0
    residual_alerted: bool = False
    flow_sync_degraded: bool = False
    new_yield_count: int = 0
    yield_sync_degraded: bool = False
    snapshot: Optional[Any] = None
    earn_in_flight: bool = False
    snapshot_untrusted: bool = False
    allow_new_risk: bool = True


def compute_passive_yield_since_ms(db: Any, now_ms: int) -> int:
    """统一计算闲置生息流水拉取起点（独立于主账 last_sync_ms，保留首次故障起点不漏补，修复 B21）。"""
    lookback_ms = 48 * 3600 * 1000
    pending_start = int(db.get_state("yield_sync_pending_since_ms", "0") or 0)
    if pending_start > 0:
        return max(0, pending_start)
    last_yield_ms = int(db.get_state("last_yield_sync_ms", "0") or 0)
    if last_yield_ms > 0:
        return max(0, last_yield_ms - lookback_ms)
    nav_init_ms = int(db.get_state("nav_init_ms", "0") or 0)
    if nav_init_ms > 0:
        return max(0, nav_init_ms - lookback_ms)
    return max(0, int(now_ms) - lookback_ms)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _ms_to_iso(ts_ms: int) -> tuple[str, str]:
    dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ"), dt.strftime("%Y-%m-%d")


def _require_finite(
    val: Any,
    name: str,
    positive: bool = False,
    non_negative: bool = False,
) -> float:
    """B14/B15: 严格校验数值有限性与符号边界，拦截 NaN/Inf/bool。"""
    if isinstance(val, bool) or val is None:
        raise ValueError(f"{name} 非法数值: {val!r}")
    f = float(val)
    if not math.isfinite(f):
        raise ValueError(f"{name} 必须为有限数值，收到 {val!r}")
    if positive and f <= 0.0:
        raise ValueError(f"{name} 必须大于 0，收到 {val!r}")
    if non_negative and f < 0.0:
        raise ValueError(f"{name} 不能为负数，收到 {val!r}")
    return f


def _read_earn_epoch_and_flight(db: Any) -> Tuple[str, bool]:
    ep = str(db.get_state("simple_earn_op_epoch", "0") or "0")
    infl = bool(str(db.get_state("simple_earn_pending_op_json", "") or "").strip())
    return ep, infl


def _read_json_state(db: Any, key: str) -> Optional[Dict[str, Any]]:
    raw = str(db.get_state(key, "") or "").strip()
    if not raw:
        return None
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _snapshot_cash_parts(acc: Any) -> Tuple[float, float, float, float]:
    cur_eq = float(getattr(acc, "total_margin_balance", 0.0) or 0.0)
    cur_notional = float(getattr(acc, "total_notional", 0.0) or 0.0)
    cur_earn = float(getattr(acc, "earn_balance_total", 0.0) or 0.0)
    cur_wallet = max(0.0, cur_eq - cur_notional - cur_earn)
    return cur_eq, cur_notional, cur_earn, cur_wallet


def _sync_broker_cash_baseline(
    broker: Any,
    wallet_cash: Optional[float],
    earn_cash: Optional[float],
) -> None:
    fn = getattr(broker, "sync_trusted_cash_baseline", None)
    if callable(fn):
        try:
            fn(wallet_cash=wallet_cash, earn_cash=earn_cash)
        except Exception:
            pass


def _check_cash_baseline_integrity(
    db: Any,
    acc: Any,
    unseen_flows: List[Dict[str, Any]],
    now_ms: int,
    extra_expected_flow: float = 0.0,
) -> Tuple[bool, bool, str]:
    """B03/B07: 基于持久化可信资金组成与最近结案基线校验单腿旧读、重启首读空页及分段慢跌。

    返回: (baseline_contradicted, earn_drop_explained_by_ledger, reason)
    """
    cur_eq, cur_notional, cur_earn, cur_wallet = _snapshot_cash_parts(acc)
    if not all(math.isfinite(v) for v in (cur_eq, cur_notional, cur_earn, cur_wallet)):
        return True, False, "non_finite_snapshot_components"

    base = _read_json_state(db, "trusted_cash_baseline_json")
    settled = _read_json_state(db, "simple_earn_last_settled_json")
    if base is None and settled is None:
        return False, False, ""

    inflow_explained = max(0.0, float(extra_expected_flow))
    outflow_explained = max(0.0, -float(extra_expected_flow))
    for f in unseen_flows:
        try:
            af = float(f.get("amount_usdt", 0.0) or 0.0)
            if math.isfinite(af):
                if af > 0.0:
                    inflow_explained += af
                elif af < 0.0:
                    outflow_explained += -af
        except Exception:
            continue

    base_notional = float(base.get("notional", 0.0) or 0.0) if base else 0.0
    notional_gain = max(0.0, cur_notional - base_notional)
    notional_drop = max(0.0, base_notional - cur_notional)

    # 1) B03a: 结案后单侧旧读矛盾检测（防 SUBSCRIBE 结案后钱包暂返旧值双算假峰值，或 REDEEM 结案后旧腿错位）
    if settled is not None:
        s_ms = int(settled.get("settled_ms", 0) or 0)
        if s_ms <= 0 or (now_ms - s_ms) <= 3600_000:
            s_type = str(settled.get("op_type", "") or "").upper()
            s_amt = float(settled.get("amount", 0.0) or 0.0)
            s_f = float(settled.get("settled_funding", 0.0) or 0.0)
            s_e = float(settled.get("settled_earn", 0.0) or 0.0)
            if s_amt > 1.0:
                jump_thr = min(s_amt * 0.5, max(50.0, 0.15 * max(s_f + s_e, 1.0)))
                leg_tol = max(5.0, s_amt * 0.05)
                if s_type == "SUBSCRIBE":
                    unexp_w_jump = (cur_wallet - s_f) - inflow_explained - notional_drop
                    if unexp_w_jump >= jump_thr and cur_earn >= (s_e - leg_tol):
                        return True, False, f"stale_wallet_after_subscribe(w={cur_wallet:.2f},settled_f={s_f:.2f},e={cur_earn:.2f})"
                elif s_type == "REDEEM":
                    unexp_e_jump = (cur_earn - s_e) - inflow_explained - notional_drop
                    if unexp_e_jump >= jump_thr and cur_wallet >= (s_f - leg_tol):
                        return True, False, f"stale_earn_after_redeem(e={cur_earn:.2f},settled_e={s_e:.2f},w={cur_wallet:.2f})"
                    unexp_w_drop = (s_f - cur_wallet) - outflow_explained - notional_gain
                    if unexp_w_drop >= jump_thr and cur_earn <= (s_e + leg_tol):
                        return True, False, f"stale_wallet_undercount_after_redeem(w={cur_wallet:.2f},settled_f={s_f:.2f},e={cur_earn:.2f})"

    # 2) B07: 持久化活期基线守恒检测（覆盖重启首读空页与分段小跌，同时放行有官方提现/钱包/买股解释的真实下降）
    ref_earn = float(base.get("earn", 0.0) or 0.0) if base else (float(settled.get("settled_earn", 0.0) or 0.0) if settled else 0.0)
    ref_wallet = float(base.get("wallet", 0.0) or 0.0) if base else (float(settled.get("settled_funding", 0.0) or 0.0) if settled else 0.0)
    earn_drop_explained = False
    if ref_earn > 1.0 and cur_earn < ref_earn:
        earn_drop = ref_earn - cur_earn
        wallet_gain = max(0.0, cur_wallet - ref_wallet)
        unexp_earn_drop = earn_drop - (wallet_gain + notional_gain + outflow_explained)
        if unexp_earn_drop > max(50.0, 0.05 * ref_earn):
            return True, False, f"unexplained_earn_drop(ref={ref_earn:.2f},cur={cur_earn:.2f},unexp={unexp_earn_drop:.2f})"
        if unexp_earn_drop <= max(2.0, 0.005 * ref_earn):
            earn_drop_explained = True

    return False, earn_drop_explained, ""


def _build_trusted_cash_baseline_json(
    acc: Any,
    prev_base: Optional[Dict[str, Any]],
    earn_drop_explained: bool,
    now_ms: int,
) -> str:
    cur_eq, cur_notional, cur_earn, cur_wallet = _snapshot_cash_parts(acc)
    prev_earn = float(prev_base.get("earn", 0.0) or 0.0) if prev_base else 0.0
    # 严禁未解释的小幅活期下滑拉低持久化锚点
    if prev_earn > 1.0 and cur_earn < prev_earn and (not earn_drop_explained) and (prev_earn - cur_earn) > 1.0:
        saved_earn = prev_earn
    else:
        saved_earn = cur_earn
    payload = {
        "earn": round(max(0.0, saved_earn), 6),
        "wallet": round(max(0.0, cur_wallet), 6),
        "unsettled": round(max(0.0, float(getattr(acc, "unsettled_cash_total", 0.0) or 0.0)), 6),
        "notional": round(max(0.0, cur_notional), 6),
        "total_equity": round(max(0.0, cur_eq), 6),
        "open_positions_count": int(getattr(acc, "open_positions_count", 0) or 0),
        "updated_ms": int(now_ms),
    }
    return json.dumps(payload, ensure_ascii=False)


def sync_capital_and_nav(
    db: Any,
    broker: Any,
    notifier: Any,
    mode: str,
    strategy_label: str,
    capital_cap_usdt: float,
    max_dd_breaker_pct: float,
    notify_flows: bool = True,
    sync_passive_yield: bool = True,
    prefetched_yield: Optional[Tuple[Any, ...]] = None,
) -> NavStatus:
    """对齐账户最新净值、同步外部出入金与资金费流水，并返回基于 NAV 的真实回撤。"""
    residual_msg: Optional[str] = None
    flow_msg: Optional[str] = None
    degraded_msg: Optional[str] = None

    with _LEDGER_LOCK:
        was_initialized = db.get_state("nav_initialized", "") == "1"
        st_pre = db.get_nav_state() if was_initialized else {}
        prev_last_sync_ms = int(st_pre.get("last_sync_ms", 0) or 0)

        raw_flows: List[Dict[str, Any]] = []
        raw_fund: List[Dict[str, Any]] = []
        raw_yield: List[Dict[str, Any]] = []
        flow_sync_degraded = False
        yield_sync_degraded = False
        yield_sync_ran_ok = False
        yield_covered_start_ms = 0
        yield_covered_end_ms = 0
        if mode != "paper":
            # 先拉外部流水再取净值快照，消除“余额先变、流水未到”导致的假亏损/假收益瞬时错位
            lookback_ms = 48 * 3600 * 1000
            pre_now_ms = _now_ms()
            query_since_ms = max(0, prev_last_sync_ms - lookback_ms) if prev_last_sync_ms > 0 else max(0, pre_now_ms - lookback_ms)
            yield_since_ms = compute_passive_yield_since_ms(db, pre_now_ms)
            yield_covered_start_ms = yield_since_ms
            yield_covered_end_ms = pre_now_ms
            if hasattr(broker, "get_capital_flows"):
                if hasattr(broker, "last_flow_fetch_had_error"):
                    broker.last_flow_fetch_had_error = False
                try:
                    raw_flows = broker.get_capital_flows(start_time_ms=query_since_ms) or []
                    if bool(getattr(broker, "last_flow_fetch_had_error", False)):
                        flow_sync_degraded = True
                    # B15: 账本入口二次校验流水元素与数值有限性，防止任何适配器透传 NaN/畸形行
                    if not isinstance(raw_flows, list):
                        flow_sync_degraded = True
                        raw_flows = []
                    else:
                        for _rf in raw_flows:
                            if not isinstance(_rf, dict):
                                flow_sync_degraded = True
                                break
                            _eid = str(_rf.get("external_id", "") or "").strip()
                            _amt_raw = _rf.get("amount_usdt")
                            if (not _eid) or isinstance(_amt_raw, bool) or _amt_raw is None:
                                flow_sync_degraded = True
                                break
                            try:
                                if not math.isfinite(float(_amt_raw)):
                                    flow_sync_degraded = True
                                    break
                            except Exception:
                                flow_sync_degraded = True
                                break
                except Exception as exc:
                    logger.warning("拉取外部出入金流水失败（降级保护，本轮禁更 peak_nav 与禁触发熔断）: %s", exc)
                    raw_flows = []
                    flow_sync_degraded = True
            if hasattr(broker, "get_funding_income"):
                try:
                    raw_fund = broker.get_funding_income(start_time_ms=query_since_ms) or []
                except Exception as exc:
                    logger.warning("拉取资金费流水失败: %s", exc)
                    raw_fund = []
            # 生息流水完全隔离：异常仅置 yield_sync_degraded 标黄提示，绝不污染 flow_sync_degraded 误锁熔断
            if prefetched_yield is not None:
                pf_rows = prefetched_yield[0]
                pf_err = prefetched_yield[1]
                if len(prefetched_yield) >= 4:
                    yield_covered_start_ms = int(prefetched_yield[2] or yield_since_ms)
                    yield_covered_end_ms = int(prefetched_yield[3] or 0)
                if pf_err is not None:
                    logger.warning("拉取闲置生息流水失败（仅影响生息分账，不影响主净值与熔断守护）: %s", pf_err)
                    raw_yield = []
                    yield_sync_degraded = True
                    db.set_state("yield_sync_degraded", "1")
                    if not db.get_state("yield_sync_pending_since_ms", ""):
                        db.set_state("yield_sync_pending_since_ms", str(yield_covered_start_ms))
                else:
                    raw_yield = list(pf_rows or [])
                    yield_sync_ran_ok = True
                    if db.get_state("yield_sync_degraded", "0") != "0":
                        db.set_state("yield_sync_degraded", "0")
            elif sync_passive_yield and hasattr(broker, "get_passive_yield_records"):
                try:
                    raw_yield = broker.get_passive_yield_records(start_time_ms=yield_since_ms) or []
                    cov_end = (
                        int(broker.get_last_yield_covered_end_ms() or 0)
                        if hasattr(broker, "get_last_yield_covered_end_ms")
                        else 0
                    )
                    yield_covered_end_ms = cov_end if cov_end > 0 else _now_ms()
                    yield_sync_ran_ok = True
                    if db.get_state("yield_sync_degraded", "0") != "0":
                        db.set_state("yield_sync_degraded", "0")
                except Exception as exc:
                    logger.warning("拉取闲置生息流水失败（仅影响生息分账，不影响主净值与熔断守护）: %s", exc)
                    raw_yield = []
                    yield_sync_degraded = True
                    db.set_state("yield_sync_degraded", "1")
                    if not db.get_state("yield_sync_pending_since_ms", ""):
                        db.set_state("yield_sync_pending_since_ms", str(yield_since_ms))

        # B03: 快照读取期间用持久单调 epoch 校验 Simple Earn 是否并发发生状态切换，防跨钱包撕裂读
        acc = None
        earn_in_flight = False
        earn_epoch_snapshot = "0"
        earn_torn_read = False
        for _attempt in range(3):
            ep_before, infl_before = _read_earn_epoch_and_flight(db)
            acc = broker.get_account_snapshot()
            ep_after, infl_after = _read_earn_epoch_and_flight(db)
            earn_epoch_snapshot = ep_after
            earn_in_flight = bool(infl_before or infl_after)
            if ep_after != ep_before:
                if (not infl_after) and _attempt < 2:
                    logger.info(
                        "检测到 Simple Earn 在快照读取期间发生状态切换(epoch %s->%s)，丢弃撕裂快照并重读",
                        ep_before,
                        ep_after,
                    )
                    continue
                earn_torn_read = True
                break
            earn_torn_read = False
            break
        now_ms = _now_ms()
        cur_eq = float(acc.total_margin_balance)
        valuation_fallback = bool(getattr(acc, "valuation_fallback", False))
        earn_degraded = bool(getattr(acc, "earn_degraded", False))
        earn_drop_suspicious = bool(getattr(acc, "earn_drop_suspicious", False))
        unsettled_degraded = bool(getattr(acc, "unsettled_degraded", False))

        # B03/B07: 校验持久化资金组成与结案基线（覆写重启空页、分段慢跌与结案后旧腿双算，同时放行有官方提现解释的真实下降）
        prev_cash_base = _read_json_state(db, "trusted_cash_baseline_json")
        unseen_candidate_flows: List[Dict[str, Any]] = []
        if mode != "paper" and (not flow_sync_degraded):
            for _rf in raw_flows:
                _eid = str(_rf.get("external_id", "") or "")
                if _eid and not db.has_capital_flow(_eid):
                    unseen_candidate_flows.append(_rf)
        baseline_contradicted, earn_drop_explained, baseline_reason = _check_cash_baseline_integrity(
            db, acc, unseen_candidate_flows, now_ms
        )
        if earn_degraded and earn_drop_suspicious and (not flow_sync_degraded) and earn_drop_explained and (not baseline_contradicted):
            logger.info("Simple Earn 活期下降已由官方提现/钱包/持仓守恒解释，解除本次 earn_degraded 标记")
            earn_degraded = False
        if baseline_contradicted:
            logger.warning("B03/B07: 账户快照与持久化可信资金基线矛盾(%s)，标记 snapshot_untrusted 冻结峰值/熔断", baseline_reason)

        snapshot_untrusted = bool(
            valuation_fallback
            or earn_degraded
            or unsettled_degraded
            or earn_in_flight
            or earn_torn_read
            or baseline_contradicted
            or (not math.isfinite(cur_eq))
        )
        # B03b: 在途或不可信快照严禁污染适配器内存基线缓存，立即回正为持久化可信基线
        if snapshot_untrusted and prev_cash_base is not None:
            _sync_broker_cash_baseline(
                broker,
                wallet_cash=float(prev_cash_base.get("wallet", 0.0) or 0.0),
                earn_cash=float(prev_cash_base.get("earn", 0.0) or 0.0),
            )
        # B01: 实时持久化快照可信标记，供并发下单最终门禁立刻感知
        db.set_state("nav_snapshot_degraded", "1" if snapshot_untrusted else "0")
        # B15: 实盘流水降级时同样禁止份额化残缺流水、覆盖基线状态或放行新风险
        ledger_untrusted = bool(snapshot_untrusted or (mode != "paper" and flow_sync_degraded))

        if mode != "paper":
            if flow_sync_degraded:
                streak = int(db.get_state("flow_sync_degraded_streak", "0") or 0) + 1
                db.set_state("flow_sync_degraded", "1")
                db.set_state("flow_sync_degraded_streak", str(streak))
                alert_thr = 2 if (not was_initialized) else 3
                if streak >= alert_thr and notifier is not None:
                    now_sec = now_ms / 1000.0
                    last_alert_sec = float(db.get_state("last_flow_degraded_alert_ts", "0") or 0.0)
                    if now_sec - last_alert_sec >= 3600.0:
                        db.set_state("last_flow_degraded_alert_ts", str(int(now_sec)))
                        init_note = (
                            "当前尚未完成首次净值建账（H1回撤降档与自动熔断暂未激活）！"
                            if (not was_initialized)
                            else "保护期内已临时冻结高点更新与自动熔断以防误判！"
                        )
                        degraded_msg = (
                            f"🚨 <b>[{strategy_label} 外部资金流水同步异常降级]</b>\n"
                            f"已连续 <b>{streak}</b> 次拉取官方出入金/划转流水失败。\n"
                            f"{init_note}\n"
                            f"请核查币安 API Key 读取权限（或母/子账号划转接口配置）及网络连接。"
                        )
            elif db.get_state("flow_sync_degraded", "0") == "1" or db.get_state("flow_sync_degraded_streak", "0") != "0":
                db.set_state("flow_sync_degraded", "0")
                db.set_state("flow_sync_degraded_streak", "0")

        if (not was_initialized) and (flow_sync_degraded or snapshot_untrusted) and mode != "paper":
            eff_eq_tmp = min(cur_eq, capital_cap_usdt) if (capital_cap_usdt and capital_cap_usdt > 0) else cur_eq
            sh_tmp = cur_eq if cur_eq > 0 else 0.0
            logger.warning(
                "首次净值建账期间存在降级或在途状态(flow=%s, earn_deg=%s, unsettled_deg=%s, in_flight=%s)，暂不锁定 nav_initialized",
                flow_sync_degraded, earn_degraded, unsettled_degraded, earn_in_flight,
            )
            if degraded_msg and notifier is not None:
                notifier.send_message(degraded_msg)
            return NavStatus(
                real_equity=cur_eq,
                effective_equity=eff_eq_tmp,
                nav=1.0,
                peak_nav=1.0,
                eq_peak_adjusted=cur_eq,
                shares=sh_tmp,
                net_principal=sh_tmp,
                cum_strategy_pnl=0.0,
                dd_pct=0.0,
                tripped=False,
                new_flows=[],
                new_funding_count=0,
                residual_alerted=False,
                flow_sync_degraded=flow_sync_degraded,
                yield_sync_degraded=yield_sync_degraded,
                snapshot=acc,
                earn_in_flight=earn_in_flight,
                snapshot_untrusted=snapshot_untrusted,
                allow_new_risk=False,
            )

        st = db.ensure_nav_initialized(cur_eq, now_ms=now_ms)
        just_initialized = (not was_initialized) and (db.get_state("nav_initialized", "") == "1")
        nav_init_ms = int(st.get("nav_init_ms", 0) or 0)
        shares = float(st["shares"])
        peak_nav = float(st["peak_nav"])
        net_principal = float(st["net_principal"])
        prev_eq = float(st["last_equity"])
        last_sync_ms = int(st["last_sync_ms"])
        was_dormant = db.get_state("nav_dormant", "0") == "1"
        stored_last_unit = float(db.get_state("nav_last_unit", "0") or 0.0)
        if shares > 1e-4 and prev_eq > DORMANT_EQUITY_THRESHOLD:
            last_nav = prev_eq / shares
        elif stored_last_unit > 0:
            last_nav = stored_last_unit
        elif shares > 1e-4 and prev_eq > 0:
            last_nav = prev_eq / shares
        else:
            last_nav = 1.0
        open_local_cnt = len(db.get_open_positions()) if hasattr(db, "get_open_positions") else 0
        open_cnt = max(int(getattr(acc, "open_positions_count", 0) or 0), open_local_cnt)
        is_dormant = was_dormant

        new_flows: List[Dict[str, Any]] = []
        new_funding_count = 0
        new_yield_count = 0
        residual_alerted = False
        can_reactivate_epoch = False

        baseline_flows_to_commit: List[Dict[str, Any]] = []
        unitized_flows_to_commit: List[Dict[str, Any]] = []
        manual_bindings: List[tuple[int, str]] = []
        used_manual_ids: set[int] = set()
        fresh_flows: List[Dict[str, Any]] = []

        if mode != "paper":
            # 1) 过滤、基线归档与手工一对一绑定（B15: 若当前快照不可信或在途或流水降级，延后外部流水份额化，防止残缺流水/错位 NAV 折算份额）
            for f in ([] if ledger_untrusted else raw_flows):
                ext_id = str(f.get("external_id", ""))
                amt_f = float(f.get("amount_usdt", 0.0) or 0.0)
                if not ext_id or abs(amt_f) <= 1e-8 or db.has_capital_flow(ext_id):
                    continue
                rev_id = str(f.get("reverses_external_id", "") or "")
                if rev_id and not db.has_capital_flow(rev_id):
                    continue

                ts_f = int(f.get("ts_ms") or now_ms)
                # P0-1 纪元边界：建账当轮或建账时刻及之前的历史流水仅作基线归档防重，绝不重复份额化
                if just_initialized or (nav_init_ms > 0 and ts_f <= nav_init_ms):
                    ts_iso, flow_date = _ms_to_iso(ts_f)
                    direction = "DEPOSIT" if amt_f > 0 else "WITHDRAW"
                    baseline_flows_to_commit.append(
                        {
                            "ts_str": ts_iso,
                            "flow_date": flow_date,
                            "direction": direction,
                            "amount_usdt": amt_f,
                            "asset": str(f.get("asset", "USDT")),
                            "source": str(f.get("source", "BINANCE_TRANSFER")),
                            "external_id": ext_id,
                            "nav_before": last_nav,
                            "shares_delta": 0.0,
                            "equity_after": cur_eq,
                            "note": "BASELINE_PRE_INIT",
                        }
                    )
                    continue

                dir_f = "DEPOSIT" if amt_f > 0 else "WITHDRAW"
                if hasattr(db, "find_unbound_similar_manual_flow"):
                    manual_id = db.find_unbound_similar_manual_flow(
                        dir_f, amt_f, ts_f, window_sec=48 * 3600, exclude_ids=used_manual_ids
                    )
                    if manual_id is not None:
                        used_manual_ids.add(manual_id)
                        manual_bindings.append((manual_id, ext_id))
                        logger.info("官方流水一对一绑定已有手动登记(id=%s): %s %+.2fU", manual_id, ext_id, amt_f)
                        continue
                elif hasattr(db, "has_similar_manual_flow") and db.has_similar_manual_flow(dir_f, amt_f, ts_f):
                    logger.info("跳过与手动登记重复的官方流水: %s %+.2fU", ext_id, amt_f)
                    continue
                fresh_flows.append(f)

            # B14: 当快照与流水均恢复可信时，统一在同一可信基线核销此前挂起的手工出入金登记（同时做库内与同批内存 1-to-1 去重）
            clear_pending_manual_flows = False
            if not ledger_untrusted:
                raw_pmf = str(db.get_state("pending_manual_flows_json", "") or "").strip()
                if raw_pmf:
                    try:
                        pmf_list = json.loads(raw_pmf)
                        if isinstance(pmf_list, list):
                            matched_batch_indices: set[int] = set()
                            for pmf in pmf_list:
                                if not isinstance(pmf, dict):
                                    continue
                                p_eid = str(pmf.get("external_id", "") or "")
                                p_amt = float(pmf.get("amount_usdt", 0.0) or 0.0)
                                p_ts = int(pmf.get("ts_ms") or now_ms)
                                if not p_eid or abs(p_amt) <= 1e-8 or db.has_capital_flow(p_eid):
                                    continue
                                p_dir = "DEPOSIT" if p_amt > 0 else "WITHDRAW"
                                if hasattr(db, "find_similar_official_flow") and db.find_similar_official_flow(p_dir, p_amt, p_ts, window_sec=48 * 3600) is not None:
                                    continue
                                matched_in_batch = False
                                for idx_f, bf in enumerate(fresh_flows):
                                    if idx_f in matched_batch_indices:
                                        continue
                                    if str(bf.get("source", "") or "") == "MANUAL":
                                        continue
                                    bf_amt = float(bf.get("amount_usdt", 0.0) or 0.0)
                                    bf_dir = "DEPOSIT" if bf_amt > 0 else "WITHDRAW"
                                    bf_ts = int(bf.get("ts_ms") or now_ms)
                                    if (
                                        bf_dir == p_dir
                                        and abs(bf_amt - p_amt) <= max(1.0, abs(p_amt) * 0.01)
                                        and abs(bf_ts - p_ts) <= 48 * 3600 * 1000
                                    ):
                                        matched_batch_indices.add(idx_f)
                                        matched_in_batch = True
                                        logger.info(
                                            "挂起手工流水(%s %+.2fU)与同批官方流水(%s %+.2fU)命中去重，跳过重复份额化",
                                            p_eid,
                                            p_amt,
                                            bf.get("external_id", ""),
                                            bf_amt,
                                        )
                                        break
                                if matched_in_batch:
                                    continue
                                fresh_flows.append(
                                    {
                                        "external_id": p_eid,
                                        "ts_ms": p_ts,
                                        "amount_usdt": p_amt,
                                        "asset": str(pmf.get("asset", "USDT")),
                                        "source": "MANUAL",
                                        "note": str(pmf.get("note", "挂起手工登记核销")),
                                    }
                                )
                    except Exception as exc:
                        logger.warning("解析挂起手工资金流水失败: %s", exc)
                    clear_pending_manual_flows = True

            # P0-1 & B14: 休眠/清零账户重新入金 -> 仅在快照与流水均可信时开启新资金纪元，重置 NAV=1.0 & peak_nav=1.0
            can_reactivate_epoch = (
                (not just_initialized)
                and (not snapshot_untrusted)
                and (not flow_sync_degraded)
                and cur_eq > DORMANT_EQUITY_THRESHOLD
                and (
                    was_dormant
                    or (
                        open_cnt == 0
                        and prev_eq <= DORMANT_EQUITY_THRESHOLD
                        and shares * last_nav <= DORMANT_EQUITY_THRESHOLD
                        and nav_init_ms > 0
                    )
                )
                and (was_dormant or any(float(f["amount_usdt"]) > 0 for f in fresh_flows))
            )
            if can_reactivate_epoch:
                fresh_flows.sort(key=lambda x: int(x.get("ts_ms", now_ms)))
                shares = cur_eq
                peak_nav = 1.0
                net_principal = cur_eq
                last_nav = 1.0
                is_dormant = False
                nav_init_ms = now_ms
                for f in fresh_flows:
                    amt = float(f["amount_usdt"])
                    ts_ms = int(f.get("ts_ms") or now_ms)
                    ts_iso, flow_date = _ms_to_iso(ts_ms)
                    direction = "DEPOSIT" if amt > 0 else "WITHDRAW"
                    unitized_flows_to_commit.append(
                        {
                            "ts_str": ts_iso,
                            "flow_date": flow_date,
                            "direction": direction,
                            "amount_usdt": amt,
                            "asset": str(f.get("asset", "USDT")),
                            "source": str(f.get("source", "BINANCE_TRANSFER")),
                            "external_id": str(f["external_id"]),
                            "nav_before": 1.0,
                            "shares_delta": amt,
                            "equity_after": cur_eq,
                            "note": "重入金新纪元建账",
                        }
                    )
            elif fresh_flows and shares > 0:
                fresh_flows.sort(key=lambda x: int(x.get("ts_ms", now_ms)))
                batch_total = sum(float(f["amount_usdt"]) for f in fresh_flows)
                has_withdrawal = any(float(f["amount_usdt"]) < 0 for f in fresh_flows)
                eq_before_batch = cur_eq - batch_total
                nav_before = (eq_before_batch / shares) if eq_before_batch > 1e-6 else last_nav
                if nav_before <= 0:
                    nav_before = 1.0

                running_eq = eq_before_batch
                raw_shares_after = shares + (batch_total / nav_before)
                enters_dormant = (
                    has_withdrawal
                    and open_cnt == 0
                    and (cur_eq <= DORMANT_EQUITY_THRESHOLD or raw_shares_after <= 1e-4)
                )
                for f in fresh_flows:
                    amt = float(f["amount_usdt"])
                    ts_ms = int(f.get("ts_ms") or now_ms)
                    ts_iso, flow_date = _ms_to_iso(ts_ms)
                    direction = "DEPOSIT" if amt > 0 else "WITHDRAW"
                    shares_delta = amt / nav_before
                    if not enters_dormant:
                        shares = max(1e-8, shares + shares_delta)
                    net_principal += amt
                    running_eq += amt
                    unitized_flows_to_commit.append(
                        {
                            "ts_str": ts_iso,
                            "flow_date": flow_date,
                            "direction": direction,
                            "amount_usdt": amt,
                            "asset": str(f.get("asset", "USDT")),
                            "source": str(f.get("source", "BINANCE_TRANSFER")),
                            "external_id": str(f["external_id"]),
                            "nav_before": nav_before,
                            "shares_delta": shares_delta,
                            "equity_after": max(0.0, running_eq),
                            "note": str(f.get("note", "自动识别官方划转")),
                        }
                    )
                if enters_dormant:
                    is_dormant = True
                    shares = (cur_eq / nav_before) if (cur_eq > 0 and nav_before > 0) else 0.0
                    net_principal = max(0.0, cur_eq)
                    last_nav = nav_before
                else:
                    is_dormant = False

            # 2) 同步币安真实资金费（FUNDING_FEE）
            for fd in raw_fund:
                ext_id = str(fd.get("external_id", ""))
                if not ext_id:
                    continue
                ts_ms = int(fd.get("ts_ms") or now_ms)
                ts_iso, inc_date = _ms_to_iso(ts_ms)
                if db.record_funding_income(
                    ts_str=ts_iso,
                    income_date=inc_date,
                    symbol=str(fd.get("symbol", "")),
                    asset=str(fd.get("asset", "USDT")),
                    amount_usdt=float(fd.get("amount_usdt", 0.0)),
                    external_id=ext_id,
                ):
                    new_funding_count += 1

            # 2.5) 同步闲置生息流水（Simple Earn / BFUSD），建账/新纪元前历史归档为 BASELINE_PRE_INIT 防跨纪元污染
            if hasattr(db, "record_passive_yield") and raw_yield:
                try:
                    for yd in raw_yield:
                        if not isinstance(yd, dict):
                            continue
                        ext_id = str(yd.get("external_id", ""))
                        amt_y = float(yd.get("amount_usdt", 0.0) or 0.0)
                        if not ext_id or (not math.isfinite(amt_y)) or abs(amt_y) <= 1e-10:
                            continue
                        ts_y = int(yd.get("ts_ms") or now_ms)
                        ts_iso, y_date = _ms_to_iso(ts_y)
                        is_pre_init = just_initialized or can_reactivate_epoch or (nav_init_ms > 0 and ts_y <= nav_init_ms)
                        y_note = "BASELINE_PRE_INIT" if is_pre_init else str(yd.get("note", "自动同步生息"))
                        if hasattr(db, "record_official_passive_yield_atomic"):
                            inserted_y, _ = db.record_official_passive_yield_atomic(
                                ts_str=ts_iso,
                                yield_date=y_date,
                                asset=str(yd.get("asset", "USDT")),
                                amount_usdt=amt_y,
                                source=str(yd.get("source", "SIMPLE_EARN")),
                                external_id=ext_id,
                                note=y_note,
                            )
                            if inserted_y and (not is_pre_init):
                                new_yield_count += 1
                        elif db.record_passive_yield(
                            ts_str=ts_iso,
                            yield_date=y_date,
                            asset=str(yd.get("asset", "USDT")),
                            amount_usdt=amt_y,
                            source=str(yd.get("source", "SIMPLE_EARN")),
                            external_id=ext_id,
                            note=y_note,
                        ):
                            if not is_pre_init:
                                if hasattr(db, "reconcile_manual_passive_yield"):
                                    db.reconcile_manual_passive_yield(str(yd.get("asset", "USDT")), y_date, amt_y, official_external_id=ext_id)
                                new_yield_count += 1
                except Exception as exc:
                    logger.warning("写入闲置生息流水异常（已隔离，不影响主净值与熔断守护）: %s", exc)
                    yield_sync_degraded = True
                    db.set_state("yield_sync_degraded", "1")
                    if not db.get_state("yield_sync_pending_since_ms", ""):
                        db.set_state("yield_sync_pending_since_ms", str(yield_covered_start_ms or pre_now_ms))
            if yield_sync_ran_ok and (not yield_sync_degraded):
                if yield_covered_end_ms > 0:
                    prev_y_ms = int(db.get_state("last_yield_sync_ms", "0") or 0)
                    if yield_covered_end_ms > prev_y_ms:
                        db.set_state("last_yield_sync_ms", str(yield_covered_end_ms))
                if db.get_state("yield_sync_pending_since_ms", ""):
                    db.set_state("yield_sync_pending_since_ms", "")

            # 3) 空仓残差异常检测兜底（仅当无官方流水捕获、流水分片清洁且非休眠/非在途降级时提醒）
            if (not is_dormant) and (not flow_sync_degraded) and (not snapshot_untrusted) and (not fresh_flows) and (not manual_bindings) and (not just_initialized) and prev_eq > 0 and cur_eq > 0:
                open_local = db.get_open_positions()
                if acc.open_positions_count == 0 and len(open_local) == 0:
                    last_iso = _ms_to_iso(max(0, last_sync_ms))[0] if last_sync_ms > 0 else ""
                    recent_realized = 0.0
                    recent_funding = 0.0
                    recent_yield = 0.0
                    residual_query_ok = True
                    try:
                        with db._connect() as conn:
                            if last_iso:
                                row_t = conn.execute(
                                    "SELECT COALESCE(SUM(net_pnl_usdt), 0.0) AS s FROM trade_history WHERE created_at >= ?",
                                    (last_iso,),
                                ).fetchone()
                                row_f = conn.execute(
                                    "SELECT COALESCE(SUM(amount_usdt), 0.0) AS s FROM funding_income WHERE created_at >= ?",
                                    (last_iso,),
                                ).fetchone()
                                try:
                                    # 严禁扣减手动 /yield 补登（LDUSDT/MANUAL 仅作月度分账，避免月底手动补登反向误触未知出金告警）
                                    row_y = conn.execute(
                                        """
                                        SELECT COALESCE(SUM(amount_usdt), 0.0) AS s FROM passive_yield
                                        WHERE ts > ?
                                          AND source NOT IN ('MANUAL', 'LDUSDT_MANUAL')
                                          AND COALESCE(matched_external_id, '') = ''
                                          AND COALESCE(note, '') NOT IN ('BASELINE_PRE_INIT', 'ARCHIVED_PREV_EPOCH', 'RECONCILED_BY_OFFICIAL')
                                        """,
                                        (last_iso,),
                                    ).fetchone()
                                except Exception:
                                    row_y = None
                                recent_realized = float(row_t["s"] if row_t else 0.0)
                                recent_funding = float(row_f["s"] if row_f else 0.0)
                                recent_yield = float(row_y["s"] if row_y else 0.0)
                    except Exception as exc:
                        residual_query_ok = False
                        logger.warning("空仓残差计算查询历史成交/资金费失败，跳过本轮残差告警: %s", exc)
                    if residual_query_ok:
                        residual = (cur_eq - prev_eq) - recent_realized - recent_funding - recent_yield
                        thr = max(50.0, 0.02 * prev_eq)
                        if abs(residual) > thr:
                            today_str = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
                            if db.get_state("last_residual_alert_date", "") != today_str:
                                db.set_state("last_residual_alert_date", today_str)
                                residual_alerted = True
                                if notifier is not None:
                                    act_hint = f"/deposit {abs(residual):.2f}" if residual > 0 else f"/withdraw {abs(residual):.2f}"
                                    residual_msg = (
                                        f"⚠️ <b>[{strategy_label} 未知资金变动提醒]</b>\n"
                                        f"当前空仓状态下，净值出现 <b>{residual:+.2f}U</b> 未被官方划转流水捕获的变动\n"
                                        f"（前次 {prev_eq:.2f}U → 当前 {cur_eq:.2f}U）。\n"
                                        f"若为手动充提/划转，请发送 <code>{act_hint}</code> 校准份额净值与月报。"
                                    )

        # P0-1: 休眠/尘埃空仓保护：严禁由 $0.05 尘埃除以极小份额造成 NAV 爆炸或误触发熔断
        if open_cnt > 0 and shares > 0 and cur_eq <= 0:
            # 遗留休眠标记不能掩盖当前持仓的权益归零。
            is_dormant = False
        if is_dormant or (was_dormant and cur_eq <= DORMANT_EQUITY_THRESHOLD and open_cnt == 0):
            is_dormant = True
            cur_nav = last_nav
            tripped, dd = False, 0.0
        elif shares > 0 and cur_eq > 0:
            cur_nav = cur_eq / shares
            if cur_nav > peak_nav and (not flow_sync_degraded) and (not snapshot_untrusted):
                peak_nav = cur_nav
            tripped, dd = check_drawdown_breaker(cur_nav, peak_nav, max_dd_breaker_pct)
            if flow_sync_degraded or snapshot_untrusted:
                tripped = False
        elif shares > 0 and cur_eq <= 0 and open_cnt == 0:
            # 空仓全额提现或余额清零时保留上一净值并转入休眠（在途/降级期间不误切休眠）
            if snapshot_untrusted:
                cur_nav = last_nav
                tripped, dd = False, 0.0
            else:
                is_dormant = True
                cur_nav = last_nav
                tripped, dd = False, 0.0
        elif shares > 0 and cur_eq <= 0:
            # 有仓时权益归零不能走正净值回撤公式，降级期间保留最后可信净值。
            if flow_sync_degraded or snapshot_untrusted or peak_nav <= 0:
                cur_nav = last_nav
                tripped, dd = False, 0.0
            else:
                cur_nav = 0.0
                tripped, dd = 1.0 >= max_dd_breaker_pct, 1.0
        else:
            cur_nav = 1.0
            tripped, dd = False, 0.0
        eq_peak_adjusted = peak_nav * shares if shares > 0 else cur_eq
        eff_eq = min(cur_eq, capital_cap_usdt) if (capital_cap_usdt and capital_cap_usdt > 0) else cur_eq
        allow_new_risk = (
            cur_eq > 0 and not tripped and not snapshot_untrusted
            and (mode == "paper" or not flow_sync_degraded)
        )

        sync_ms_to_save: Optional[int] = None if (flow_sync_degraded or snapshot_untrusted) else now_ms
        all_flows_to_commit = baseline_flows_to_commit + unitized_flows_to_commit
        nav_extra: Dict[str, str] = {"nav_dormant": "1" if is_dormant else "0", "nav_last_unit": f"{cur_nav:.8f}"}
        if mode != "paper" and locals().get("clear_pending_manual_flows", False):
            nav_extra["pending_manual_flows_json"] = ""

        # B03: 落盘前二次校验 Simple Earn epoch，若计算期间发生并发状态切换则撤销落盘并标为不可信
        ep_commit, infl_commit = _read_earn_epoch_and_flight(db)
        if ep_commit != earn_epoch_snapshot or infl_commit:
            earn_in_flight = bool(earn_in_flight or infl_commit)
            snapshot_untrusted = True
            ledger_untrusted = True
            tripped = False
            allow_new_risk = False
            if shares > 0 and cur_eq <= 0 and open_cnt > 0:
                cur_nav, dd = last_nav, 0.0
            db.set_state("nav_snapshot_degraded", "1")
            logger.warning(
                "净值落盘前检测到 Simple Earn 状态并发切换(epoch %s->%s, in_flight=%s)，跳过本轮落盘",
                earn_epoch_snapshot,
                ep_commit,
                infl_commit,
            )

        # B14/B15: 落盘前底线校验全部净值与份额数值有限性
        if not all(
            math.isfinite(v) for v in (cur_eq, shares, peak_nav, net_principal, cur_nav, eq_peak_adjusted)
        ) or shares < 0.0 or peak_nav <= 0.0:
            snapshot_untrusted = True
            ledger_untrusted = True
            tripped = False
            allow_new_risk = False
            db.set_state("nav_snapshot_degraded", "1")
            logger.error("净值计算出现非有限或非法值，已拒绝落盘并冻结风控")

        if not ledger_untrusted:
            nav_extra["trusted_cash_baseline_json"] = _build_trusted_cash_baseline_json(
                acc, prev_cash_base, earn_drop_explained, now_ms
            )
            if fresh_flows:
                nav_extra["simple_earn_last_settled_json"] = ""

        # B15: 快照或实盘流水不可信（在途/降级/休市回退）时，绝不覆盖最后可信基线（last_equity / nav_last_unit / peak_nav / shares）
        if (not ledger_untrusted) or (not was_initialized):
            if hasattr(db, "save_nav_state_atomic"):
                committed = db.save_nav_state_atomic(
                    shares=shares,
                    peak_nav=peak_nav,
                    net_principal=net_principal,
                    last_equity=cur_eq,
                    last_sync_ms=sync_ms_to_save,
                    peak_equity=eq_peak_adjusted,
                    flows_to_insert=all_flows_to_commit,
                    nav_init_ms=now_ms if can_reactivate_epoch else None,
                    manual_bindings=manual_bindings,
                    extra_state=nav_extra,
                    archive_prior_yield=bool(can_reactivate_epoch),
                )
                for cf in committed:
                    if cf.get("note") == "BASELINE_PRE_INIT":
                        continue
                    new_flows.append(
                        {
                            "direction": cf["direction"],
                            "amount_usdt": cf["amount_usdt"],
                            "asset": cf["asset"],
                            "nav_before": cf["nav_before"],
                            "equity_after": cf["equity_after"],
                            "flow_date": cf["flow_date"],
                        }
                    )
            else:
                db.save_nav_state(
                    shares=shares,
                    peak_nav=peak_nav,
                    net_principal=net_principal,
                    last_equity=cur_eq,
                    last_sync_ms=sync_ms_to_save,
                )
                db.set_state("peak_equity", f"{eq_peak_adjusted:.6f}")
            if (not ledger_untrusted) and earn_drop_explained:
                _, _, _ce, _cw = _snapshot_cash_parts(acc)
                _sync_broker_cash_baseline(broker, wallet_cash=_cw, earn_cash=_ce)

        if new_flows and notify_flows and notifier is not None:
            cap_desc = "全额自动复利" if (not capital_cap_usdt or capital_cap_usdt <= 0) else f"封顶 {capital_cap_usdt:.0f}U"
            lines = [f"💵 <b>[{strategy_label} 自动识别外部资金变动]</b>"]
            for nf in new_flows:
                d_txt = "转入" if nf["amount_usdt"] > 0 else "转出"
                lines.append(f"  • {d_txt} <b>{nf['amount_usdt']:+.2f} {nf['asset']}</b>（日期 {nf['flow_date']}）")
            lines.append(
                f"当前总净值: <b>{cur_eq:.2f}U</b> | 单位净值 NAV: <b>{cur_nav:.4f}</b>（未受出入金扭曲）\n"
                f"定仓口径: {cap_desc}，下笔新信号将自动按最新净值重新分配开仓。"
            )
            flow_msg = "\n".join(lines)

    if degraded_msg and notifier is not None:
        notifier.send_message(degraded_msg)
    if residual_msg and notifier is not None:
        notifier.send_message(residual_msg)
    if flow_msg and notifier is not None:
        notifier.send_message(flow_msg)

    return NavStatus(
        real_equity=cur_eq,
        effective_equity=eff_eq,
        nav=cur_nav,
        peak_nav=peak_nav,
        eq_peak_adjusted=eq_peak_adjusted,
        shares=shares,
        net_principal=net_principal,
        cum_strategy_pnl=cur_eq - net_principal,
        dd_pct=dd,
        tripped=tripped,
        new_flows=new_flows,
        new_funding_count=new_funding_count,
        residual_alerted=residual_alerted,
        flow_sync_degraded=flow_sync_degraded,
        new_yield_count=new_yield_count,
        yield_sync_degraded=yield_sync_degraded,
        snapshot=acc,
        earn_in_flight=earn_in_flight,
        snapshot_untrusted=snapshot_untrusted,
        allow_new_risk=allow_new_risk,
    )


def apply_manual_capital_flow(
    db: Any,
    broker: Any,
    mode: str,
    signed_amount: float,
    note: str = "Telegram手动登记",
    external_id_override: Optional[str] = None,
) -> Dict[str, Any]:
    """通过 /deposit 或 /withdraw 手动登记外部出入金（支持 paper 模拟盘与 live 纠偏）。"""
    amt = _require_finite(signed_amount, "signed_amount")
    if abs(amt) <= 1e-8 or abs(amt) > 1e12:
        raise ValueError("金额必须为有限正数且在合理范围内")

    with _LEDGER_LOCK:
        if external_id_override and hasattr(db, "has_capital_flow") and db.has_capital_flow(external_id_override):
            raise ValueError(f"该条手动流水已登记 ({external_id_override})，跳过重复执行")
        now_ms = _now_ms()
        direction = "DEPOSIT" if amt > 0 else "WITHDRAW"
        if mode != "paper" and hasattr(db, "find_similar_official_flow"):
            dup = db.find_similar_official_flow(direction, amt, now_ms, window_sec=48 * 3600)
            if dup is not None:
                raise ValueError(
                    f"48小时内已存在相似官方流水 ({dup['external_id']} {float(dup['amount_usdt']):+.2f}U @ {dup['flow_date']})，请勿重复手工登记"
                )

        def _queue_manual_flow(reason_tag: str) -> Dict[str, Any]:
            ext_id_q = external_id_override or f"MANUAL:{now_ms}:{amt:+.4f}"
            raw_q = str(db.get_state("pending_manual_flows_json", "") or "").strip()
            q_list: List[Dict[str, Any]] = []
            if raw_q:
                try:
                    parsed_q = json.loads(raw_q)
                    if isinstance(parsed_q, list):
                        q_list = parsed_q
                except Exception:
                    q_list = []
            if not any(str(x.get("external_id", "")) == ext_id_q for x in q_list if isinstance(x, dict)):
                q_list.append(
                    {
                        "external_id": ext_id_q,
                        "ts_ms": now_ms,
                        "direction": direction,
                        "amount_usdt": amt,
                        "asset": "USDT",
                        "note": note,
                    }
                )
                db.set_state("pending_manual_flows_json", json.dumps(q_list, ensure_ascii=False))
            return {
                "queued": True,
                "direction": direction,
                "amount_usdt": round(amt, 2),
                "external_id": ext_id_q,
                "reason": reason_tag,
            }

        was_init = db.get_state("nav_initialized", "") == "1"
        was_dormant = db.get_state("nav_dormant", "0") == "1"
        earn_epoch_snapshot = "0"
        earn_in_flight_m = False
        earn_torn_read_m = False
        acc_before = None
        if mode != "paper":
            # B14a: 与主账复用相同的读前/读后 simple_earn_op_epoch 撕裂读重试校验
            for _attempt in range(3):
                ep_before, infl_before = _read_earn_epoch_and_flight(db)
                acc_before = broker.get_account_snapshot()
                ep_after, infl_after = _read_earn_epoch_and_flight(db)
                earn_epoch_snapshot = ep_after
                earn_in_flight_m = bool(infl_before or infl_after)
                if ep_after != ep_before:
                    if (not infl_after) and _attempt < 2:
                        logger.info(
                            "B14: 手工出入金读取快照期间检测到 Simple Earn epoch 切换(%s->%s)，丢弃撕裂快照并重读",
                            ep_before,
                            ep_after,
                        )
                        continue
                    earn_torn_read_m = True
                    break
                earn_torn_read_m = False
                break
        else:
            acc_before = broker.get_account_snapshot()

        eq_cur = _require_finite(acc_before.total_margin_balance, "equity_current", non_negative=True)
        open_cnt = int(getattr(acc_before, "open_positions_count", 0) or 0)
        is_dormant = False
        prev_cash_base_m = _read_json_state(db, "trusted_cash_baseline_json")
        earn_drop_explained_m = False

        # B14: 实盘在途/降级/休市/撕裂读/基线矛盾期间禁止立即按错位净值折算份额，先挂起队列待恢复可信后统一核销
        if mode != "paper":
            flow_deg_m = db.get_state("flow_sync_degraded", "0") == "1"
            base_bad_m, earn_drop_explained_m, _ = _check_cash_baseline_integrity(
                db, acc_before, [], now_ms, extra_expected_flow=amt
            )
            earn_deg_m = bool(getattr(acc_before, "earn_degraded", False))
            if earn_deg_m and bool(getattr(acc_before, "earn_drop_suspicious", False)) and earn_drop_explained_m and (not base_bad_m):
                earn_deg_m = False
            snap_untrusted_m = bool(
                getattr(acc_before, "valuation_fallback", False)
                or earn_deg_m
                or getattr(acc_before, "unsettled_degraded", False)
                or earn_in_flight_m
                or earn_torn_read_m
                or flow_deg_m
                or base_bad_m
            )
            if snap_untrusted_m:
                if prev_cash_base_m is not None:
                    _sync_broker_cash_baseline(
                        broker,
                        wallet_cash=float(prev_cash_base_m.get("wallet", 0.0) or 0.0),
                        earn_cash=float(prev_cash_base_m.get("earn", 0.0) or 0.0),
                    )
                return _queue_manual_flow("snapshot_untrusted_or_in_flight")

        if mode == "paper":
            st = db.ensure_nav_initialized(eq_cur, now_ms=now_ms)
            shares = float(st["shares"])
            peak_nav = float(st["peak_nav"])
            net_principal = float(st["net_principal"])
            if eq_cur + amt < -1e-6:
                raise ValueError(f"提现金额 {abs(amt):.2f}U 超过当前模拟净值 {eq_cur:.2f}U")
            eq_before = eq_cur
            nav_before = (eq_before / shares) if (shares > 1e-4 and eq_before > DORMANT_EQUITY_THRESHOLD) else float(db.get_state("nav_last_unit", "1.0") or 1.0)
            if hasattr(broker, "adjust_wallet_balance"):
                broker.adjust_wallet_balance(amt)
            eq_after = float(broker.get_account_snapshot().total_margin_balance)
            if was_dormant and amt > 0 and eq_after > DORMANT_EQUITY_THRESHOLD:
                nav_before = 1.0
                shares_delta = eq_after
                new_shares = eq_after
                peak_nav = 1.0
                new_principal = eq_after
                is_dormant = False
            elif amt < 0 and open_cnt == 0 and eq_after <= DORMANT_EQUITY_THRESHOLD:
                shares_delta = amt / nav_before if nav_before > 0 else amt
                new_shares = (eq_after / nav_before) if (eq_after > 0 and nav_before > 0) else 0.0
                new_principal = max(0.0, eq_after)
                is_dormant = True
            else:
                shares_delta = amt / nav_before if nav_before > 0 else amt
                new_shares = max(1e-8, shares + shares_delta)
                new_principal = net_principal + amt
        else:
            if not was_init:
                if amt <= 0:
                    raise ValueError("账户尚未完成首次净值建账，请先运行一次巡检同步后再登记提现")
                if eq_cur - amt <= 1e-8:
                    st = db.ensure_nav_initialized(eq_cur, now_ms=now_ms)
                    nav_before = 1.0
                    eq_after = eq_cur
                    shares_delta = 0.0
                    new_shares = float(st["shares"])
                    peak_nav = float(st["peak_nav"])
                    new_principal = float(st["net_principal"])
                else:
                    eq_before = eq_cur - amt
                    st = db.ensure_nav_initialized(eq_before, now_ms=now_ms)
                    shares = float(st["shares"])
                    peak_nav = float(st["peak_nav"])
                    net_principal = float(st["net_principal"])
                    nav_before = (eq_before / shares) if shares > 0 else 1.0
                    eq_after = eq_cur
                    shares_delta = amt / nav_before if nav_before > 0 else amt
                    new_shares = max(1e-8, shares + shares_delta)
                    new_principal = net_principal + amt
            elif was_dormant and amt > 0 and eq_cur > DORMANT_EQUITY_THRESHOLD:
                nav_before = 1.0
                eq_after = eq_cur
                shares_delta = eq_cur
                new_shares = eq_cur
                peak_nav = 1.0
                new_principal = eq_cur
                is_dormant = False
            else:
                st = db.ensure_nav_initialized(eq_cur, now_ms=now_ms)
                shares = float(st["shares"])
                peak_nav = float(st["peak_nav"])
                net_principal = float(st["net_principal"])
                eq_before = eq_cur - amt
                if eq_before <= 0:
                    raise ValueError("扣除该笔金额后变动前净值 <= 0，请核实输入金额")
                nav_before = (eq_before / shares) if shares > 1e-4 else float(db.get_state("nav_last_unit", "1.0") or 1.0)
                eq_after = eq_cur
                shares_delta = amt / nav_before if nav_before > 0 else amt
                if amt < 0 and open_cnt == 0 and eq_after <= DORMANT_EQUITY_THRESHOLD:
                    new_shares = (eq_after / nav_before) if (eq_after > 0 and nav_before > 0) else 0.0
                    new_principal = max(0.0, eq_after)
                    is_dormant = True
                else:
                    new_shares = max(1e-8, shares + shares_delta)
                    new_principal = net_principal + amt

        cur_nav = nav_before if is_dormant else (eq_after / new_shares if new_shares > 0 else 1.0)
        if (not is_dormant) and cur_nav > peak_nav:
            peak_nav = cur_nav

        # B14: 落盘前再次校验全部折算数值有限性以及 Simple Earn epoch/in-flight 状态
        _require_finite(nav_before, "nav_before", positive=True)
        _require_finite(shares_delta, "shares_delta")
        _require_finite(new_shares, "new_shares", non_negative=True)
        _require_finite(new_principal, "new_principal")
        _require_finite(eq_after, "equity_after", non_negative=True)
        _require_finite(cur_nav, "cur_nav", non_negative=True)
        _require_finite(peak_nav, "peak_nav", positive=True)
        if mode != "paper":
            ep_commit_m, infl_commit_m = _read_earn_epoch_and_flight(db)
            if ep_commit_m != earn_epoch_snapshot or infl_commit_m:
                return _queue_manual_flow("earn_epoch_changed_before_commit")

        ts_iso, flow_date = _ms_to_iso(now_ms)
        ext_id = external_id_override or f"MANUAL:{now_ms}:{amt:+.4f}"
        flow_row = {
            "ts_str": ts_iso,
            "flow_date": flow_date,
            "direction": direction,
            "amount_usdt": amt,
            "asset": "USDT",
            "source": "MANUAL",
            "external_id": ext_id,
            "nav_before": nav_before,
            "shares_delta": shares_delta,
            "equity_after": eq_after,
            "note": note,
        }
        manual_extra = {
            "nav_dormant": "1" if is_dormant else "0",
            "nav_last_unit": f"{cur_nav:.8f}",
            "trusted_cash_baseline_json": _build_trusted_cash_baseline_json(
                acc_before, prev_cash_base_m, earn_drop_explained_m, now_ms
            ),
            "simple_earn_last_settled_json": "",
        }
        if hasattr(db, "save_nav_state_atomic"):
            db.save_nav_state_atomic(
                shares=new_shares,
                peak_nav=peak_nav,
                net_principal=new_principal,
                last_equity=eq_after,
                last_sync_ms=now_ms,
                peak_equity=peak_nav * new_shares,
                flows_to_insert=[flow_row],
                extra_state=manual_extra,
            )
        else:
            db.record_capital_flow(**flow_row)
            db.save_nav_state(
                shares=new_shares,
                peak_nav=peak_nav,
                net_principal=new_principal,
                last_equity=eq_after,
                last_sync_ms=now_ms,
            )
            db.set_state("peak_equity", f"{peak_nav * new_shares:.6f}")
        if mode != "paper":
            _, _, _ce_m, _cw_m = _snapshot_cash_parts(acc_before)
            _sync_broker_cash_baseline(broker, wallet_cash=_cw_m, earn_cash=_ce_m)

    return {
        "direction": direction,
        "amount_usdt": round(amt, 2),
        "nav": round(cur_nav, 4),
        "equity_after": round(eq_after, 2),
        "net_principal": round(new_principal, 2),
        "shares": round(new_shares, 4),
    }


def apply_manual_passive_yield(
    db: Any,
    amount_usdt: float,
    asset: str = "USDT",
    source: str = "MANUAL",
    note: str = "Telegram手动生息补登",
    external_id_override: Optional[str] = None,
    yield_date_override: Optional[str] = None,
    ref_equity_usdt: Optional[float] = None,
) -> Dict[str, Any]:
    """通过 /yield 手动登记闲置生息收益（严格校验有限数、合理金额上限与归属日期，仅用于 Alpha/生息分账）。"""
    amt = float(amount_usdt)
    if (not math.isfinite(amt)) or abs(amt) <= 1e-8:
        raise ValueError("生息金额必须为有限非零数字")
    ref_eq = float(ref_equity_usdt or 0.0)
    if ref_eq <= 0.0 and hasattr(db, "get_nav_state"):
        ref_eq = float((db.get_nav_state() or {}).get("last_equity", 0.0) or 0.0)
    max_allowed = max(1000.0, 0.20 * ref_eq)
    if abs(amt) > max_allowed:
        raise ValueError(f"单笔生息金额 {amt:+.2f}U 超出合理防误触上限 ({max_allowed:.0f}U)，请检查是否误将日期当作金额")

    now_ms = _now_ms()
    ts_iso, yield_date = _ms_to_iso(now_ms)
    if yield_date_override:
        yd_clean = str(yield_date_override).strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", yd_clean):
            raise ValueError(f"归属日期格式无效 ({yd_clean})，需为 YYYY-MM-DD")
        try:
            datetime.strptime(yd_clean, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError(f"归属日期无效 ({yd_clean})") from exc
        yield_date = yd_clean
        ts_iso = f"{yd_clean}T23:59:59Z"

    ext_id = external_id_override or f"YIELD_MANUAL:{now_ms}:{amt:+.6f}"
    inserted = db.record_passive_yield(
        ts_str=ts_iso,
        yield_date=yield_date,
        asset=asset,
        amount_usdt=amt,
        source=source,
        external_id=ext_id,
        note=note,
    )
    if not inserted:
        raise ValueError(f"该条生息记录已登记 ({ext_id})，跳过重复写入")
    return {
        "yield_date": yield_date,
        "amount_usdt": round(amt, 4),
        "asset": str(asset or "USDT").upper(),
        "source": str(source or "MANUAL").upper(),
        "note": note,
        "total_yield_usdt": round(db.get_total_passive_yield(), 2),
    }


def undo_manual_passive_yield(db: Any) -> Dict[str, Any]:
    """撤销最近一笔手动 /yield 补登记录（不影响自动同步的 Simple Earn / BFUSD 流水）。"""
    removed = db.delete_last_manual_passive_yield() if hasattr(db, "delete_last_manual_passive_yield") else None
    if removed is None:
        raise ValueError("当前没有可撤销的手动生息补登记录")
    return {
        "removed": removed,
        "total_yield_usdt": round(db.get_total_passive_yield(), 2),
    }


def format_slippage_report_card(
    strategy_label: str,
    breakdown: Dict[str, Any],
    scope_label: str,
    alert_lines: Optional[List[str]] = None,
) -> str:
    """格式化五维滑点体检中文卡片（供 /slippage 指令复用）。"""
    ov = breakdown.get("overall") or {}
    cats = breakdown.get("categories") or {}
    cat_labels = [
        ("ENTRY", "开仓成交"),
        ("SL", "常规止损"),
        ("GAP_SL", "隔夜跳空止损"),
        ("TP", "限价止盈"),
        ("CORE", "核卫底仓调仓"),
        ("MANUAL_EXIT", "其他平仓"),
    ]
    lines = [
        f"🎯 <b>[{html.escape(str(strategy_label))} 执行滑点体检] {html.escape(str(scope_label))}</b>",
        f"总真实成交: <b>{int(ov.get('count', 0))} 笔</b> | 总均滑点 <b>{float(ov.get('avg_bps', 0.0)):+.2f} bps</b> "
        f"(P50 {float(ov.get('p50_bps', 0.0)):+.1f} / P90 {float(ov.get('p90_bps', 0.0)):+.1f} / 最差 {float(ov.get('max_bps', 0.0)):+.1f} bps)",
    ]
    has_any = False
    for code, cn in cat_labels:
        st = cats.get(code) or {}
        cnt = int(st.get("count", 0))
        if cnt <= 0:
            continue
        has_any = True
        lines.append(
            f"  • {cn}: {cnt} 笔 | 均 <b>{float(st.get('avg_bps', 0.0)):+.1f}</b> | "
            f"P50 {float(st.get('p50_bps', 0.0)):+.1f} | P90 {float(st.get('p90_bps', 0.0)):+.1f} | 最差 {float(st.get('max_bps', 0.0)):+.1f} bps"
        )
    if not has_any:
        lines.append("  • 暂无非估算真实成交滑点记录。")
    if alert_lines:
        lines.extend(alert_lines)
    lines.append("<i>注：正数表示不利滑点，负数表示有利改善；已按多空方向校正并剔除 [估算] 记录。</i>")
    return "\n".join(lines)


def format_monthly_capital_section(m: Dict[str, Any]) -> List[str]:
    """生成月报中统一的「资产规模变动拆解 + 基金净值法真实策略归因（含纯交易 Alpha 与生息三拆）」中文区块。"""
    passive_y = float(m.get("passive_yield_usdt", 0.0) or 0.0)
    pure_alpha = float(m.get("pure_trading_pnl_usdt", m.get("strategy_pnl_usdt", 0.0)) or 0.0)
    cum_yield = float(m.get("cum_passive_yield_usdt", 0.0) or 0.0)
    cum_pure = float(m.get("cum_pure_trading_pnl_usdt", m.get("cum_strategy_pnl_usdt", 0.0)) or 0.0)

    if m.get("start_equity", 0.0) <= 0:
        flow_line = (
            f"外部出入金: 转入 +{m.get('deposit_usdt', 0.0):.2f}U / 转出 -{m.get('withdraw_usdt', 0.0):.2f}U "
            f"(净转入 {m.get('net_flow_usdt', 0.0):+.2f}U)"
        )
        out_empty = ["资产变动: 本月暂无足够净值快照", flow_line]
        if abs(passive_y) > 1e-6 or int(m.get("passive_yield_count", 0) or 0) > 0:
            out_empty.append(f"  • 💰 闲置生息收益: <b>{passive_y:+.2f}U</b> ({int(m.get('passive_yield_count', 0))} 笔)")
        return out_empty

    chg_u = float(m.get("total_equity_change_usdt", 0.0))
    chg_pct = float(m.get("total_equity_change_pct", 0.0))
    net_flow = float(m.get("net_flow_usdt", 0.0))
    flow_pct = float(m.get("flow_pct_of_start", 0.0))
    strat_pnl = float(m.get("strategy_pnl_usdt", 0.0))
    strat_pct = float(m.get("strategy_pnl_pct_of_start", 0.0))

    flow_share = m.get("flow_share_of_change_pct")
    pnl_share = m.get("pnl_share_of_change_pct")
    flow_share_txt = f"，占变动贡献 {flow_share:.1f}%" if flow_share is not None else ""
    pnl_share_txt = f"，占变动贡献 {pnl_share:.1f}%" if pnl_share is not None else ""

    return [
        f"资产变动: {m['start_equity']:.2f}U → {m['end_equity']:.2f}U (总规模 <b>{chg_u:+.2f}U / {chg_pct:+.2f}%</b>)",
        f"  • 💵 外部净转入本金: <b>{net_flow:+.2f}U</b> (占月初 {flow_pct:+.2f}%{flow_share_txt} | 转入 +{m['deposit_usdt']:.2f}U / 转出 -{m['withdraw_usdt']:.2f}U)",
        f"  • 📈 策略交易净盈亏(含息总计): <b>{strat_pnl:+.2f}U</b> (占月初 {strat_pct:+.2f}%{pnl_share_txt})",
        f"    ├─ 🎯 纯策略交易 Alpha: <b>{pure_alpha:+.2f}U</b>",
        f"    └─ 💰 闲置生息收益: <b>{passive_y:+.2f}U</b> ({int(m.get('passive_yield_count', 0))} 笔)",
        f"真实策略表现(剔除出入金): NAV {m['start_nav']:.4f} → {m['end_nav']:.4f} (<b>真实收益 {m['twr_ret_pct']:+.2f}%</b> | 真实最大回撤 {m['max_dd_pct']:.2f}%)",
        f"累计账本: 净投入本金 {m['net_principal_usdt']:.2f}U | 累计策略总盈亏 <b>{m['cum_strategy_pnl_usdt']:+.2f}U</b> (纯交易 {cum_pure:+.2f}U + 生息 {cum_yield:+.2f}U)",
    ]
