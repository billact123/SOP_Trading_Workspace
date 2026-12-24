"""甲三：美股集中退出后的 QQQ 回补机制（防守轨轻量化证伪与七项红线离线认证）。

严格纪律：
1. 纯离线研究，零改动生产机器人、Pine、密钥或既有认证快照；
2. 基线模式下与 run_dir_b_us_alpha_expansion.reference_us(..., BASE_A1) 逐日误差严格 0.0；
3. 严守可延后资金边界：deferrable = min(昨日卫星净卖出回款, 今日原规则QQQ净增持额)；
   保留已有存量 QQQ、宏观上限、卫星最高优先级与 5% 调仓死区；转深熊(share<=0)或熔断立即取消未到期延后单；
4. 完整登记全部 8 组预注册试验（1 中心 + 5 邻点 + 2 诊断亚型），防守轨与进攻轨独立裁决；
5. 输出退出性质分层（全盈利/全亏损/混合）、去重事件与匹配非事件日对照、最差 3 日剔除敏感度与五大危机/反弹窗口。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from statistics import mean, median
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
BACKTEST_DIR = ROOT / "backtest"
if str(BACKTEST_DIR) not in sys.path:
    sys.path.insert(0, str(BACKTEST_DIR))

import run_dir_b_us_alpha_expansion as b  # noqa: E402

cr, ref, legacy = b.cr, b.ref, b.legacy
RESULT_PATH = Path(__file__).with_name("results_exp_jia3_us_cluster_exit_qqq.json")

FOUR_POOLS = (b.Q4, "CRASHED_50", b.PIT, b.LEGACY)
DEFER_DAYS_GRID = (1, 2, 3)
DEFER_FRAC_GRID = (0.50, 1.00)
COST_SCENARIOS = (
    ("base_5_5", 0.0005, 0.0005, 0.0),
    ("high_5_15", 0.0005, 0.0015, 0.0),
    ("high_10_10", 0.0010, 0.0010, 0.0),
    ("minfee_017", 0.0005, 0.0005, 0.17),
)
CRISIS_WINDOWS = (
    ("dotcom_2000_2002", "2000-03-01", "2002-12-31"),
    ("gfc_2008_2009", "2008-01-01", "2009-06-30"),
    ("covid_v_2020", "2020-02-01", "2020-08-31"),
    ("bear_2022", "2022-01-01", "2022-12-31"),
    ("dd_repair_2024_2025", "2024-12-16", "2025-08-31"),
)


@dataclass(frozen=True)
class Jia3Spec:
    mode: str  # "BASE" | "DEFER"
    min_exits: int = 2
    defer_days: int = 0
    defer_frac: float = 0.0
    loss_only: bool = False

    @property
    def label(self) -> str:
        if self.mode == "BASE":
            return "BASE_A1"
        tag = "LOSS" if self.loss_only else (f"K{self.min_exits}" if self.min_exits != 2 else "A3")
        return f"{tag}_D{self.defer_days}_F{int(round(self.defer_frac * 100)):03d}"


def us_run_jia3(
    data: Dict[str, Any],
    pool: str,
    spec: Jia3Spec,
    *,
    start: Optional[str] = None,
    end: str = ref.US_END,
    raw: bool = False,
    fee_side: float = 0.0005,
    slip_side: float = 0.0005,
    min_leg_fee_usd: float = 0.0,
) -> Dict[str, Any]:
    """1:1 复刻 BASE_A1 并按 Jia3Spec 执行集中退出后的 QQQ 回补延后。"""
    start_ds = start or ref.US_START[pool]
    cfg = legacy.us_cfg(
        pool == b.PIT,
        raw=raw,
        fee_side=fee_side,
        slip_side=slip_side,
        min_leg_fee_usd=min_leg_fee_usd,
    )
    symbols = ref.make_us_pools(data)[pool]
    by = {u.symbol: u for u in symbols}
    qqq = data["QQQUSDT"]
    regimes, shares = cr.build_clean_us_macro(qqq, data["VIX"])
    spy = cr.build_clean_spy_r63(data["SPYUSDT"])
    dates = [ds for ds in qqq.by_date if start_ds <= ds <= end]
    if not dates:
        raise ValueError(f"{pool} 无美股样本")

    cash = peak = 10000.0
    core = 0.0
    fee, slip, min_fee = cfg.fee_side, cfg.slip_side, cfg.min_leg_fee_usd
    sectors = cr.CUSTOM_8_SECTOR_MAP
    active: Dict[str, b.Position] = {}
    last_signal: Dict[str, int] = {}
    pending: List[Any] = []
    entries: List[Tuple[str, str, str, float, float, Any]] = []
    trades: List[Dict[str, Any]] = []
    eqs: List[float] = []
    idle: List[float] = []
    changes = defaultdict(list)
    allowed = None
    year = None
    latched = False

    # 昨日卫星退出状态（严格仅用 di-1）与待到期延后单
    prev_exit_count = 0
    prev_loss_exits = 0
    prev_profit_exits = 0
    prev_exit_proceeds = 0.0
    deferred_holds: List[Tuple[int, float]] = []
    defer_events: List[Dict[str, Any]] = []
    cancelled_by_bear = 0
    turnover_notional = 0.0
    total_exec_cost_usd = 0.0
    risk_sum = 0.0

    def leg_fee(notional: float) -> float:
        if min_fee <= 0.0:
            return notional * fee
        if notional <= 0.0:
            return 0.0
        f = notional * fee
        return min_fee if f < min_fee else f

    def max_affordable(avail_cash: float) -> float:
        if min_fee <= 0.0:
            return avail_cash / (1.0 + fee)
        a_pct = avail_cash / (1.0 + fee)
        if a_pct * fee >= min_fee:
            return a_pct
        return max(0.0, avail_cash - min_fee)

    def valuation(date: str, total: float, field: str) -> Tuple[float, float]:
        satellite = 0.0
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(date)
            price = u.bars[i][field] if i is not None else p.entry
            value = p.qty * price
            total += value
            satellite += value
        return total, satellite

    def sell_core(qty: float, price: float) -> None:
        nonlocal core, cash, turnover_notional, total_exec_cost_usd
        gross_no_slip = qty * price
        sold = qty * price * (1.0 - slip)
        f_usd = leg_fee(sold)
        cash += sold - f_usd
        turnover_notional += sold
        total_exec_cost_usd += (gross_no_slip - sold) + f_usd
        core -= qty
        if core < 1e-8:
            core = 0.0

    def settle_pos(p: b.Position, price: float, date: str, reason: str) -> Tuple[float, float]:
        nonlocal turnover_notional, total_exec_cost_usd
        exit_price = price * (1.0 - slip)
        gross = p.qty * exit_price
        exit_f = leg_fee(gross)
        proceeds = gross - exit_f
        cost = p.qty * p.entry
        entry_f = leg_fee(cost)
        pnl = proceeds - (cost + entry_f)
        turnover_notional += gross
        total_exec_cost_usd += (p.qty * price - gross) + exit_f
        trades.append(dict(
            sym=p.sym, eng=p.eng, d=1, start=p.start, end=date,
            entry=p.entry, exit=exit_price, qty=p.qty, reason=reason,
            net=pnl, equity=p.equity,
        ))
        return proceeds, pnl

    for di, ds in enumerate(dates):
        qb = qqq.bars[qqq.by_date[ds]]
        op = qb["open"]
        share = shares[dates[di - 1]] if di else 1.0
        if pool == b.PIT and year != qb["year"]:
            year = qb["year"]
            allowed = legacy.pit_top30(symbols, ds)
        if share <= 0.0 or latched:
            if deferred_holds:
                cancelled_by_bear += len(deferred_holds)
                deferred_holds.clear()
            if core > 0.0:
                sell_core(core, op)
        equity, sat = valuation(ds, cash + core * op, "open")
        risk_mult = core_cap = 1.0
        if cfg.dd_throttle and not latched:
            dd = (peak - equity) / peak
            if dd >= cfg.d2:
                risk_mult, core_cap = cfg.r2, cfg.c2
            elif dd >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1

        for order in sorted(pending, key=lambda o: (-o.score, o.sym)):
            sym = order.sym
            if latched or sym in active:
                continue
            if allowed is not None and sym not in allowed:
                continue
            if len(active) >= cfg.max_slots_a:
                continue
            sector = sectors.get(sym, "其他")
            count = sum(sectors.get(s, "其他") == sector for s in active)
            u = by[sym]
            i = u.by_date.get(ds)
            if i is None or count >= cfg.max_per_sector:
                continue
            entry = u.bars[i]["open"] * (1.0 + slip)
            distance = entry - order.sl
            if not 0.5 * order.atr <= distance <= 5.0 * order.atr:
                continue
            scale = cfg.sector_scales[min(count, 2)]
            tilt = 1.75 / 1.5 if order.score >= 0.30 else (1.20 / 1.5 if order.score < 0.10 else 1.0)
            risk = equity * cfg.risk_pct * risk_mult * scale * tilt * order.scale
            target = min(risk / distance * entry, equity * 0.5, equity - sat)
            if target < 50.0:
                continue
            need = target + leg_fee(target)
            if cash < need and core > 0.0:
                price = op * (1.0 - slip)
                if min_fee <= 0.0:
                    qty = min(core, (need - cash) / (price * (1.0 - fee)))
                else:
                    qty = min(core, max((need - cash + min_fee) / price, (need - cash) / (price * (1.0 - fee))))
                sold = qty * price
                f_sell = leg_fee(sold)
                cash += sold - f_sell
                turnover_notional += sold
                total_exec_cost_usd += (qty * op - sold) + f_sell
                core -= qty
                if core < 1e-8:
                    core = 0.0
            amount = min(target, max_affordable(cash))
            if amount < 50.0:
                continue
            f_buy = leg_fee(amount)
            cash -= amount + f_buy
            turnover_notional += amount
            total_exec_cost_usd += (amount - amount / (1.0 + slip)) + f_buy
            sat += amount
            active[sym] = b.Position(
                sym, order.eng, ds, i, entry, amount / entry,
                equity, order.atr, order.sl, entry,
            )
            entries.append((ds, sym, order.eng, entry, amount, order.time))
        pending = []

        if not latched and share > 0.0:
            current = core * op
            eq2, sats = valuation(ds, cash + current, "open")
            raw_target = max(0.0, eq2 - sats) * min(share, core_cap)
            raw_diff = raw_target - current
            normal_trig = (current <= 1e-6 and raw_target >= 0.05 * eq2) or abs(raw_diff) >= 0.05 * eq2

            if spec.mode == "BASE":
                if normal_trig:
                    if raw_diff > 0.0:
                        buy = min(raw_diff, max_affordable(cash))
                        if buy >= 50.0:
                            f_c = leg_fee(buy)
                            core += buy / (op * (1.0 + slip))
                            cash -= buy + f_c
                            turnover_notional += buy
                            total_exec_cost_usd += (buy - buy / (1.0 + slip)) + f_c
                    elif core > 0.0:
                        sell_core(min(core, min(-raw_diff, current) / op), op)
            else:
                matured_usd = 0.0
                still_held: List[Tuple[int, float]] = []
                for rel_di, h_usd in deferred_holds:
                    if rel_di <= di:
                        matured_usd += h_usd
                    else:
                        still_held.append((rel_di, h_usd))
                deferred_holds = still_held

                if raw_diff > 0.0:
                    if normal_trig or matured_usd > 0.0:
                        base_want = raw_diff if normal_trig else min(matured_usd, raw_diff)
                        raw_buy = min(base_want, max_affordable(cash))
                        cond = (prev_loss_exits >= spec.min_exits) if spec.loss_only else (prev_exit_count >= spec.min_exits)
                        new_hold = 0.0
                        if cond and prev_exit_proceeds > 0.0 and raw_buy > 0.0:
                            deferrable = min(prev_exit_proceeds, raw_buy)
                            new_hold = deferrable * spec.defer_frac
                            if new_hold >= 1.0:
                                deferred_holds.append((di + spec.defer_days, new_hold))
                                nature = "ALL_LOSS" if prev_profit_exits == 0 else ("ALL_PROFIT" if prev_loss_exits == 0 else "MIXED")
                                defer_events.append(dict(
                                    date=ds, prev_date=dates[di - 1],
                                    exit_count=prev_exit_count, loss_exits=prev_loss_exits,
                                    profit_exits=prev_profit_exits, nature=nature,
                                    prev_proceeds=round(prev_exit_proceeds, 2),
                                    raw_buy=round(raw_buy, 2),
                                    held_usd=round(new_hold, 2),
                                ))
                            else:
                                new_hold = 0.0
                        active_held = sum(h for _, h in deferred_holds)
                        avail_diff = max(0.0, raw_diff - active_held)
                        cap_buy = avail_diff if normal_trig else min(matured_usd, avail_diff)
                        eff_buy = min(cap_buy, max_affordable(cash))
                        if eff_buy >= 50.0:
                            f_c = leg_fee(eff_buy)
                            core += eff_buy / (op * (1.0 + slip))
                            cash -= eff_buy + f_c
                            turnover_notional += eff_buy
                            total_exec_cost_usd += (eff_buy - eff_buy / (1.0 + slip)) + f_c
                elif normal_trig and core > 0.0:
                    sell_core(min(core, min(-raw_diff, current) / op), op)

        # 记录当日卫星退出（供次日 di+1 开盘判断）
        day_exits = 0
        day_losses = 0
        day_profits = 0
        day_proceeds = 0.0
        for sym, p in list(active.items()):
            u = by[sym]
            i = u.by_date.get(ds)
            if i is None or i <= p.entry_i:
                continue
            event = b.exit_order(p, i, u.bars[i])
            if event:
                price, reason = event
                proceeds, pnl = settle_pos(p, price, ds, reason)
                cash += proceeds
                day_exits += 1
                day_proceeds += proceeds
                if pnl > 0.0:
                    day_profits += 1
                else:
                    day_losses += 1
                p.mark(ds, trades[-1]["net"], changes)
                del active[sym]
        prev_exit_count = day_exits
        prev_loss_exits = day_losses
        prev_profit_exits = day_profits
        prev_exit_proceeds = day_proceeds

        _, sats = valuation(ds, 0.0, "close")
        eq = cash + core * qb["close"] + sats
        peak = max(peak, eq)
        latched |= cfg.breaker_dd > 0.0 and (peak - eq) / peak >= cfg.breaker_dd
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            px = u.close[i] if i is not None else p.entry
            p.mark(ds, p.qty * (px - p.entry) - leg_fee(p.qty * p.entry), changes)
            risk_sum += p.qty * max(0.0, px - p.cur_sl) / eq
        eqs.append(eq)
        idle.append(max(0.0, cash) / max(eq, 1e-9))

        if latched:
            continue
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            if i is not None:
                b.trail(p, i, u.high[i], u.atr14[i], b.BASE_A1)
        if regimes[ds] < 1:
            continue
        for u in symbols:
            sym = u.symbol
            if sym in active or di - last_signal.get(sym, -3) < 3:
                continue
            if allowed is not None and sym not in allowed:
                continue
            i = u.by_date.get(ds)
            if i is None:
                continue
            order = legacy.us_signal(u, i, ds, regimes[ds], spy.get(ds, math.nan), legacy.BASE, None)
            if order:
                pending.append(order)
                last_signal[sym] = di

    wins = [t["net"] for t in trades if t["net"] > 0.0]
    losses = [-t["net"] for t in trades if t["net"] <= 0.0]
    avg_win = mean(wins) if wins else 0.0
    avg_loss = mean(losses) if losses else 0.0
    avg_eq = mean(eqs) if eqs else 10000.0
    years = max(len(dates) / 252.0, 0.25)
    diag = dict(
        win_rate_pct=round(100.0 * len(wins) / len(trades), 3) if trades else 0.0,
        payoff_ratio=round(avg_win / avg_loss, 4) if avg_loss > 0.0 else None,
        avg_risk_pct=round(100.0 * risk_sum / len(dates), 4),
        annual_turnover=round(turnover_notional / avg_eq / years, 4),
        exec_cost_pct_eq=round(100.0 * total_exec_cost_usd / avg_eq / years, 4),
        defer_events=len(defer_events),
        cancelled_by_bear=cancelled_by_bear,
    )
    return dict(
        _cfg=cfg,
        _changes=changes,
        _dates=dates,
        _eq=eqs,
        _idle_frac=idle,
        _entries=entries,
        _trade_log=trades,
        _defer_events=defer_events,
        trades=len(trades),
        trips=int(latched),
        diagnostics=diag,
    )


def summarize_curve_full(dates: List[str], eq: List[float], annual_days: float, extras: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    m = cr.summarize_curve(dates, eq, bars_per_year=annual_days)
    out = dict(
        start_date=dates[0],
        end_date=dates[-1],
        days=len(eq),
        cagr_pct=round(float(m["cagr_pct"]), 4),
        maxdd_pct=round(float(m["maxdd_pct"]), 4),
        sharpe=round(float(m["sharpe"]), 4),
        calmar=round(float(m["calmar"]), 4),
        maxuw_months=round(float(m["maxuw_months"]), 2),
    )
    if extras:
        out.update(extras)
    return out


def delta_metrics(cand: Dict[str, Any], base: Dict[str, Any]) -> Dict[str, Any]:
    return dict(
        cagr_pp=round(cand["cagr_pct"] - base["cagr_pct"], 4),
        maxdd_pp=round(cand["maxdd_pct"] - base["maxdd_pct"], 4),
        sharpe_diff=round(cand["sharpe"] - base["sharpe"], 4),
        calmar_diff=round(cand["calmar"] - base["calmar"], 4),
        maxuw_months_diff=round(cand["maxuw_months"] - base["maxuw_months"], 2),
    )


def _ret_stats(vals: List[float]) -> Dict[str, Any]:
    if not vals:
        return dict(n=0, win_pct=0.0, mean_pct=0.0, median_pct=0.0, mean_ex_worst3_pct=0.0)
    s_vals = sorted(vals)
    ex3 = s_vals[3:] if len(s_vals) > 3 else []
    return dict(
        n=len(vals),
        win_pct=round(100.0 * sum(1 for v in vals if v > 0.0) / len(vals), 2),
        mean_pct=round(mean(vals), 4),
        median_pct=round(median(vals), 4),
        mean_ex_worst3_pct=round(mean(ex3), 4) if ex3 else 0.0,
    )


def build_event_and_matched_study(data: Dict[str, Any], base_legs: Dict[str, Any]) -> Dict[str, Any]:
    """对集中退出事件按性质分层，并构造严格因果的匹配非事件日对照。"""
    qqq = data["QQQUSDT"]
    regimes, _ = cr.build_clean_us_macro(qqq, data["VIX"])
    dates = list(qqq.by_date.keys())
    opens = [qqq.bars[qqq.by_date[d]]["open"] for d in dates]
    closes = [qqq.bars[qqq.by_date[d]]["close"] for d in dates]
    date_to_i = {d: i for i, d in enumerate(dates)}

    # 严格 <= prev (i-1) 计算 QQQ 20 日实现波动率与 5 日跌幅特征
    feat_vol20: Dict[str, float] = {}
    feat_ret5: Dict[str, float] = {}
    for i in range(25, len(dates)):
        rets = [closes[k] / closes[k - 1] - 1.0 for k in range(i - 20, i)]
        feat_vol20[dates[i]] = float(np.std(rets, ddof=1))
        feat_ret5[dates[i]] = closes[i - 1] / closes[i - 6] - 1.0

    # 按池收集 K>=2 退出次日事件（使用 BASE_A1 真实交易日志）
    dedup_events: Dict[str, str] = {}
    all_exit_dates: set[str] = set()
    by_pool: Dict[str, Any] = {}
    for pool in (b.Q4, b.PIT, b.LEGACY):
        leg = base_legs[pool]
        exits_by_day: Dict[str, List[float]] = defaultdict(list)
        for t in leg["_trade_log"]:
            exits_by_day[t["end"]].append(t["net"])
            all_exit_dates.add(t["end"])
        cats: Dict[str, List[Tuple[float, float]]] = defaultdict(list)
        for d_prev, pnls in sorted(exits_by_day.items()):
            idx_prev = date_to_i.get(d_prev)
            if idx_prev is None or idx_prev + 2 >= len(dates):
                continue
            if len(pnls) < 2:
                continue
            d_evt = dates[idx_prev + 1]
            idx_evt = idx_prev + 1
            r1 = 100.0 * (opens[idx_evt + 1] / opens[idx_evt] - 1.0)
            r5 = 100.0 * (opens[idx_evt + 5] / opens[idx_evt] - 1.0) if idx_evt + 5 < len(dates) else None
            if all(x > 0.0 for x in pnls):
                nature = "ALL_PROFIT"
            elif all(x <= 0.0 for x in pnls):
                nature = "ALL_LOSS"
            else:
                nature = "MIXED"
            cats[nature].append((r1, r5 if r5 is not None else math.nan))
            cats["ALL_CLUSTER"].append((r1, r5 if r5 is not None else math.nan))
            dedup_events[d_evt] = nature if d_evt not in dedup_events else (
                dedup_events[d_evt] if dedup_events[d_evt] == nature else "MIXED"
            )
        by_pool[pool] = {
            k: dict(
                ret_1d=_ret_stats([x[0] for x in v]),
                ret_5d=_ret_stats([x[1] for x in v if math.isfinite(x[1])]),
            )
            for k, v in cats.items()
        }

    # 去重集合 + 匹配非事件日对照（5 近邻，同宏观状态）
    evt_days = sorted(d for d in dedup_events if d in feat_vol20 and date_to_i[d] + 5 < len(dates))
    non_evt_days = [
        d for i, d in enumerate(dates[:-5])
        if i >= 26 and d in feat_vol20 and dates[i - 1] not in all_exit_dates and d not in dedup_events
    ]
    v_all = np.array([feat_vol20[d] for d in non_evt_days], dtype=float)
    r_all = np.array([feat_ret5[d] for d in non_evt_days], dtype=float)
    v_mu, v_sd = float(v_all.mean()), max(float(v_all.std()), 1e-9)
    r_mu, r_sd = float(r_all.mean()), max(float(r_all.std()), 1e-9)
    non_evt_by_reg: Dict[int, List[Tuple[str, float, float]]] = defaultdict(list)
    for d in non_evt_days:
        prev_d = dates[date_to_i[d] - 1]
        reg = regimes[prev_d]
        non_evt_by_reg[reg].append((d, (feat_vol20[d] - v_mu) / v_sd, (feat_ret5[d] - r_mu) / r_sd))

    evt_r1_by_nat: Dict[str, List[float]] = defaultdict(list)
    evt_r5_by_nat: Dict[str, List[float]] = defaultdict(list)
    match_r1: List[float] = []
    match_r5: List[float] = []
    for d in evt_days:
        idx = date_to_i[d]
        prev_d = dates[idx - 1]
        reg = regimes[prev_d]
        r1 = 100.0 * (opens[idx + 1] / opens[idx] - 1.0)
        r5 = 100.0 * (opens[idx + 5] / opens[idx] - 1.0)
        nat = dedup_events[d]
        evt_r1_by_nat[nat].append(r1)
        evt_r5_by_nat[nat].append(r5)
        evt_r1_by_nat["ALL_CLUSTER"].append(r1)
        evt_r5_by_nat["ALL_CLUSTER"].append(r5)

        zv = (feat_vol20[d] - v_mu) / v_sd
        zr = (feat_ret5[d] - r_mu) / r_sd
        cands = non_evt_by_reg[reg]
        nearest = sorted(cands, key=lambda x: (x[1] - zv) ** 2 + (x[2] - zr) ** 2)[:5]
        for nd, _, _ in nearest:
            ni = date_to_i[nd]
            match_r1.append(100.0 * (opens[ni + 1] / opens[ni] - 1.0))
            match_r5.append(100.0 * (opens[ni + 5] / opens[ni] - 1.0))

    return dict(
        by_pool=by_pool,
        dedup_union={
            k: dict(ret_1d=_ret_stats(evt_r1_by_nat[k]), ret_5d=_ret_stats(evt_r5_by_nat[k]))
            for k in ("ALL_CLUSTER", "ALL_PROFIT", "ALL_LOSS", "MIXED")
        },
        matched_non_event=dict(
            k_neighbors=5,
            event_days=len(evt_days),
            ret_1d=_ret_stats(match_r1),
            ret_5d=_ret_stats(match_r5),
        ),
    )


def eval_joint_4(
    data: Dict[str, Any],
    crypto_pair_map: Dict[str, Any],
    spec: Jia3Spec,
    *,
    fee_side: float = 0.0005,
    slip_side: float = 0.0005,
    min_leg_fee_usd: float = 0.0,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for term, start in b.TERMS.items():
        _, crypto_leg = crypto_pair_map[term]
        for label, pool in (("Q4", b.Q4), ("PIT", b.PIT)):
            key = f"{label}_{term}"
            us_r = us_run_jia3(
                data, pool, spec, start=start, end=b.END,
                fee_side=fee_side, slip_side=slip_side, min_leg_fee_usd=min_leg_fee_usd,
            )
            j_r = b.joint(us_r, crypto_leg, start)
            out[key] = dict(
                joint=summarize_curve_full(j_r["_dates"], j_r["_eq"], 365.25),
                us=summarize_curve_full(
                    us_r["_dates"], us_r["_eq"], 252.0,
                    {"trades": us_r["trades"], "trips": us_r["trips"], **us_r["diagnostics"]},
                ),
            )
    return out


def _window_slice_delta(base_r: Dict[str, Any], cand_r: Dict[str, Any], lo: str, hi: str) -> Optional[Dict[str, Any]]:
    bd = [(d, e) for d, e in zip(base_r["_dates"], base_r["_eq"]) if lo <= d <= hi]
    cd = [(d, e) for d, e in zip(cand_r["_dates"], cand_r["_eq"]) if lo <= d <= hi]
    if len(bd) < 5 or len(bd) != len(cd):
        return None
    bm = cr.summarize_curve([d for d, _ in bd], [e for _, e in bd], bars_per_year=252.0)
    cm = cr.summarize_curve([d for d, _ in cd], [e for _, e in cd], bars_per_year=252.0)
    return dict(
        base_ret_pct=round(100.0 * (bd[-1][1] / bd[0][1] - 1.0), 3),
        cand_ret_pct=round(100.0 * (cd[-1][1] / cd[0][1] - 1.0), 3),
        ret_diff_pp=round(100.0 * (cd[-1][1] / cd[0][1] - bd[-1][1] / bd[0][1]), 3),
        base_mdd_pct=round(float(bm["maxdd_pct"]), 3),
        cand_mdd_pct=round(float(cm["maxdd_pct"]), 3),
        mdd_diff_pp=round(float(cm["maxdd_pct"] - bm["maxdd_pct"]), 3),
    )


def _eval_spec_full(
    data: Dict[str, Any],
    crypto_pair_map: Dict[str, Any],
    raw_crypto: Dict[str, Any],
    sampler: b.Sampling,
    base_joint_by_cost: Dict[str, Any],
    base_legs: Dict[str, Any],
    base_raw_paths: Dict[str, Any],
    spec: Jia3Spec,
    grid_rows: Optional[List[Dict[str, Any]]] = None,
    def_votes: Optional[int] = None,
    off_votes: Optional[int] = None,
) -> Dict[str, Any]:
    cost_results: Dict[str, Any] = {}
    for cname, fee_s, slip_s, min_f in COST_SCENARIOS:
        res = eval_joint_4(data, crypto_pair_map, spec, fee_side=fee_s, slip_side=slip_s, min_leg_fee_usd=min_f)
        b_res = base_joint_by_cost[cname]
        cost_results[cname] = {
            k: dict(
                joint=res[k]["joint"],
                delta_joint=delta_metrics(res[k]["joint"], b_res[k]["joint"]),
                us=res[k]["us"],
                delta_us=delta_metrics(res[k]["us"], b_res[k]["us"]),
            )
            for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89")
        }

    legs_out: Dict[str, Any] = {}
    winner_losses: Dict[str, float] = {}
    crisis_out: Dict[str, Any] = {}
    for pool in FOUR_POOLS:
        cand_r = us_run_jia3(data, pool, spec)
        base_r = base_legs[pool]
        cm = summarize_curve_full(cand_r["_dates"], cand_r["_eq"], 252.0, {"trades": cand_r["trades"], "trips": cand_r["trips"], **cand_r["diagnostics"]})
        bm = summarize_curve_full(base_r["_dates"], base_r["_eq"], 252.0, {"trades": base_r["trades"], "trips": base_r["trips"], **base_r["diagnostics"]})
        wc = b.winner_check(base_r, cand_r)
        loss_pct = round(100.0 * wc["loss"], 4) if wc["loss"] is not None else 0.0
        winner_losses[pool] = loss_pct
        legs_out[pool] = dict(cand=cm, delta=delta_metrics(cm, bm), winner_top5_loss_pct=loss_pct, winner_k=wc["k"])
        if pool in (b.PIT, b.Q4):
            crisis_out[pool] = {
                wname: _window_slice_delta(base_r, cand_r, lo, hi)
                for wname, lo, hi in CRISIS_WINDOWS
            }

    stress_out: Dict[str, Any] = {}
    for label, pool in (("Q4", b.Q4), ("PIT", b.PIT)):
        raw_us = us_run_jia3(data, pool, spec, start=b.TERMS["59"], end=b.END, raw=True)
        cand_paths = sampler.paths(raw_us, raw_crypto)
        cmp_p = b.compare_paths(base_raw_paths[label], cand_paths)
        stress_out[label] = dict(
            win_pct=round(float(cmp_p["p_win"] * 100.0), 3),
            delta_median_cagr_pp=round(float(cmp_p["delta_median"]), 4),
            delta_p50_mdd_pp=round(float(cmp_p["delta_p50"]), 4),
            delta_p95_mdd_pp=round(float(cmp_p["delta_p95"]), 4),
            delta_p99_mdd_pp=round(float(cmp_p["delta_p99"]), 4),
            delta_trip_pp=round(float(cmp_p["delta_trip"] * 100.0), 4),
        )

    b55 = cost_results["base_5_5"]

    def _g1_def(cd):
        return (
            cd["Q4_59"]["delta_joint"]["maxdd_pp"] <= -1.00
            and cd["PIT_59"]["delta_joint"]["maxdd_pp"] <= -1.00
            and cd["Q4_89"]["delta_joint"]["maxdd_pp"] <= -0.50
            and cd["PIT_89"]["delta_joint"]["maxdd_pp"] <= -0.50
            and all(cd[k]["delta_joint"]["cagr_pp"] >= -0.30 for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89"))
        )

    def _g1_off(cd):
        return (
            cd["Q4_59"]["delta_joint"]["cagr_pp"] >= 0.30
            and cd["PIT_59"]["delta_joint"]["cagr_pp"] >= 0.30
            and cd["Q4_59"]["delta_joint"]["maxdd_pp"] <= 0.20
            and cd["PIT_59"]["delta_joint"]["maxdd_pp"] <= 0.20
            and cd["Q4_89"]["delta_joint"]["cagr_pp"] >= 0.0
            and cd["PIT_89"]["delta_joint"]["cagr_pp"] >= 0.0
        )

    no_new_trips = all(
        cost_results[cn][k]["us"]["trips"] == 0
        for cn in cost_results for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89")
    )
    def_gates = {
        "G1": _g1_def(b55),
        "G2": legs_out[b.LEGACY]["delta"]["maxdd_pp"] <= -0.50 and legs_out[b.LEGACY]["delta"]["cagr_pp"] >= -0.30,
        "G3": no_new_trips and all(_g1_def(cost_results[cn]) for cn in cost_results),
        "G4": legs_out[b.PIT]["delta"]["maxdd_pp"] <= -0.50 and legs_out[b.PIT]["delta"]["cagr_pp"] >= -0.30 and b55["PIT_59"]["delta_joint"]["maxdd_pp"] <= -1.00,
        "G5": max(winner_losses.values()) <= 5.0,
        "G6": (def_votes >= 4) if def_votes is not None else False,
        "G7": all(
            stress_out[p]["delta_p50_mdd_pp"] <= -0.50
            and stress_out[p]["delta_p95_mdd_pp"] <= -0.50
            and stress_out[p]["delta_p99_mdd_pp"] <= -0.50
            and stress_out[p]["delta_trip_pp"] <= 0.0
            and stress_out[p]["delta_median_cagr_pp"] >= -0.30
            for p in ("Q4", "PIT")
        ),
    }
    off_gates = {
        "G1": _g1_off(b55),
        "G2": legs_out[b.LEGACY]["delta"]["cagr_pp"] >= 0.0 and legs_out[b.LEGACY]["delta"]["maxdd_pp"] <= 0.50,
        "G3": no_new_trips and all(_g1_off(cost_results[cn]) for cn in cost_results),
        "G4": legs_out[b.PIT]["delta"]["cagr_pp"] > 0.0 and b55["PIT_59"]["delta_joint"]["cagr_pp"] >= 0.30,
        "G5": max(winner_losses.values()) <= 5.0,
        "G6": (off_votes >= 4) if off_votes is not None else False,
        "G7": all(
            stress_out[p]["win_pct"] >= 85.0
            and stress_out[p]["delta_p99_mdd_pp"] <= 0.0
            and stress_out[p]["delta_trip_pp"] <= 0.0
            for p in ("Q4", "PIT")
        ),
    }
    verdict = "Go" if (def_votes is not None and (all(def_gates.values()) or all(off_gates.values()))) else ("No-Go" if def_votes is not None else "CONTROL")
    return dict(
        label=spec.label,
        verdict=verdict,
        defensive_gates=def_gates,
        offensive_gates=off_gates,
        defensive_failed=[k for k, v in def_gates.items() if not v],
        offensive_failed=[k for k, v in off_gates.items() if not v],
        worst_winner_loss_pct=max(winner_losses.values()),
        winner_loss_by_pool=winner_losses,
        cost_scenarios=cost_results,
        single_legs=legs_out,
        crisis_windows=crisis_out,
        stress_5000=stress_out,
        plateau_votes=dict(defensive=def_votes, offensive=off_votes, required=4, total_neighbors=5) if def_votes is not None else None,
        grid=grid_rows,
    )


def calculate() -> Dict[str, Any]:
    data = cr.load_all_clean_us_data()
    bundle = ref.load_crypto_bundle()
    crypto_pair_map, _ = b.crypto_accounts(bundle)
    raw_crypto = legacy.crypto_run(bundle, cfg=legacy.crypto_cfg(raw=True))

    # 基线零误差校验
    base_spec = Jia3Spec("BASE")
    base_legs: Dict[str, Any] = {}
    for pool in FOUR_POOLS:
        actual = us_run_jia3(data, pool, base_spec)
        expected = b.reference_us(data, pool, b.BASE_A1)
        b.check_us(expected, actual)
        base_legs[pool] = actual

    base_joint_by_cost = {
        cname: eval_joint_4(data, crypto_pair_map, base_spec, fee_side=fs, slip_side=ss, min_leg_fee_usd=mf)
        for cname, fs, ss, mf in COST_SCENARIOS
    }
    sampler = b.Sampling()
    base_raw_paths = {
        label: sampler.paths(us_run_jia3(data, pool, base_spec, start=b.TERMS["59"], end=b.END, raw=True), raw_crypto)
        for label, pool in (("Q4", b.Q4), ("PIT", b.PIT))
    }

    event_study = build_event_and_matched_study(data, base_legs)

    # 网格（1 中心 + 5 邻点）
    registry_trials: List[Dict[str, Any]] = []
    grid_rows: List[Dict[str, Any]] = []
    def_votes = 0
    off_votes = 0
    bj55 = base_joint_by_cost["base_5_5"]
    for dd, df in product(DEFER_DAYS_GRID, DEFER_FRAC_GRID):
        sp = Jia3Spec("DEFER", min_exits=2, defer_days=dd, defer_frac=df)
        is_center = (dd == 1 and df == 1.00)
        res = eval_joint_4(data, crypto_pair_map, sp)
        g4 = {k: delta_metrics(res[k]["joint"], bj55[k]["joint"]) for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89")}
        def_ok = (
            g4["Q4_59"]["maxdd_pp"] < 0.0 and g4["PIT_59"]["maxdd_pp"] < 0.0
            and g4["Q4_59"]["cagr_pp"] >= -0.50 and g4["PIT_59"]["cagr_pp"] >= -0.50
        )
        off_ok = g4["Q4_59"]["cagr_pp"] > 0.0 and g4["PIT_59"]["cagr_pp"] > 0.0
        if not is_center:
            def_votes += int(def_ok)
            off_votes += int(off_ok)
        grid_rows.append(dict(label=sp.label, defer_days=dd, defer_frac=df, is_center=is_center, delta_joint=g4, def_vote=def_ok, off_vote=off_ok))
        registry_trials.append(dict(
            label=sp.label, family="A3_GRID", is_center=is_center,
            q4_59_cagr_pp=g4["Q4_59"]["cagr_pp"], q4_59_mdd_pp=g4["Q4_59"]["maxdd_pp"],
            pit_59_cagr_pp=g4["PIT_59"]["cagr_pp"], pit_59_mdd_pp=g4["PIT_59"]["maxdd_pp"],
        ))

    center_spec = Jia3Spec("DEFER", min_exits=2, defer_days=1, defer_frac=1.00)
    center_res = _eval_spec_full(
        data, crypto_pair_map, raw_crypto, sampler,
        base_joint_by_cost, base_legs, base_raw_paths,
        center_spec, grid_rows=grid_rows, def_votes=def_votes, off_votes=off_votes,
    )

    diagnostics_subtypes: Dict[str, Any] = {}
    for sp in (
        Jia3Spec("DEFER", min_exits=3, defer_days=1, defer_frac=1.00),
        Jia3Spec("DEFER", min_exits=2, defer_days=1, defer_frac=1.00, loss_only=True),
    ):
        d_res = _eval_spec_full(
            data, crypto_pair_map, raw_crypto, sampler,
            base_joint_by_cost, base_legs, base_raw_paths, sp,
        )
        diagnostics_subtypes[sp.label] = d_res
        b55 = d_res["cost_scenarios"]["base_5_5"]
        registry_trials.append(dict(
            label=sp.label, family="A3_DIAGNOSTIC", is_center=False,
            q4_59_cagr_pp=b55["Q4_59"]["delta_joint"]["cagr_pp"], q4_59_mdd_pp=b55["Q4_59"]["delta_joint"]["maxdd_pp"],
            pit_59_cagr_pp=b55["PIT_59"]["delta_joint"]["cagr_pp"], pit_59_mdd_pp=b55["PIT_59"]["delta_joint"]["maxdd_pp"],
        ))

    return dict(
        experiment_registry=dict(
            task_id="20261224_jia3_us_cluster_exit_qqq",
            category="strategy_certification_defensive",
            total_trials=len(registry_trials),
            passed_centers=[center_res["label"]] if center_res["verdict"] == "Go" else [],
            failed_centers=[] if center_res["verdict"] == "Go" else [center_res["label"]],
            trials=registry_trials,
            note="防守轨轻量化证伪：1 中心 A3_D1_F100 + 5 邻点（D in {1,2,3} x F in {0.5,1.0}）+ 2 诊断亚型（K=3、仅亏损退出），共 8 组试验。",
        ),
        baseline_summary={
            "joint_base_5_5": {k: bj55[k]["joint"] for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89")},
            "us_base_5_5": {k: bj55[k]["us"] for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89")},
        },
        event_study=event_study,
        center=center_res,
        diagnostic_subtypes=diagnostics_subtypes,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="运行全量认证并写入 JSON 快照")
    mode.add_argument("--verify", action="store_true", help="复算并与已保存 JSON 逐字段比对")
    args = parser.parse_args()

    t0 = time.perf_counter()
    result = calculate()
    elapsed = round(time.perf_counter() - t0, 2)

    if args.write:
        RESULT_PATH.write_text(
            json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        print(f"已写入 {RESULT_PATH.name}（耗时 {elapsed}s）")
    else:
        expected = json.loads(RESULT_PATH.read_text(encoding="utf-8"))
        if result != expected:
            raise ValueError("甲三复算结果与冻结快照不一致")
        print(f"甲三 --verify 校验通过，全部字段与快照完全一致（耗时 {elapsed}s）")

    c = result["center"]
    b55 = c["cost_scenarios"]["base_5_5"]
    print(
        f"{c['label']}: 裁决={c['verdict']} | "
        f"Q4_59={b55['Q4_59']['delta_joint']['cagr_pp']:+.2f}/{b55['Q4_59']['delta_joint']['maxdd_pp']:+.2f} | "
        f"PIT_59={b55['PIT_59']['delta_joint']['cagr_pp']:+.2f}/{b55['PIT_59']['delta_joint']['maxdd_pp']:+.2f} | "
        f"赢家损伤={c['worst_winner_loss_pct']:.2f}% | "
        f"高原票(防/攻)={c['plateau_votes']['defensive']}/{c['plateau_votes']['offensive']}/5"
    )
    for k, d in result["diagnostic_subtypes"].items():
        db = d["cost_scenarios"]["base_5_5"]
        print(
            f"  诊断 {k}: Q4_59={db['Q4_59']['delta_joint']['cagr_pp']:+.2f}/{db['Q4_59']['delta_joint']['maxdd_pp']:+.2f} | "
            f"PIT_59={db['PIT_59']['delta_joint']['cagr_pp']:+.2f}/{db['PIT_59']['delta_joint']['maxdd_pp']:+.2f}"
        )


if __name__ == "__main__":
    main()
