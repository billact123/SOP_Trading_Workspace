"""离线美股研究，基于 backtest/run_exp_jia4_satellite_attribution.py 的 us_replay。"""
from __future__ import annotations

import math
import sys
from dataclasses import replace
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "docs/explorations/20261223_us_crypto"))
import reproduce as archive
import run_exp_jia4_satellite_attribution as forks

b, cr, legacy, check = archive.b, archive.cr, archive.sim, archive.check


def failed(close, hh, i):
    """只看最近一次突破，通道取当时的历史极值，当前信号不得参与。"""
    for j in range(i-1, max(40, i-40)-1, -1):
        if close[j] > hh[j]:
            return any(x <= hh[j] for x in close[j+1:i])
    return False


def ramp(dd):
    if dd <= .13:
        return 1.
    if dd < .17:
        return 1.-.35*(dd-.13)/.04
    if dd <= .20:
        return .65
    if dd < .22:
        return .65-.30*(dd-.20)/.02
    return .35


def choose(mode, dd, hard, budget, weight):
    if mode == "FUNDED":
        return min(ramp(dd), hard+budget/weight)
    return ramp(dd) if mode == "RAMP" else hard


def eligible(initial, now, share, opening, entry, stop, slip, fee):
    """有效旧止损按止损价成交的情景，不保证隔夜跳空的实际结果。"""
    return (now > initial and share > 0 and opening > stop and
            stop*(1-slip)*(1-fee) >= entry*(1+fee))


def extra_qty(qty, original, now, entry, stop, opening, equity, room, slip, fee):
    """固定止损按标价卖出的合并净损益不得为负。实际跳空仍可能亏损。"""
    sale = stop*(1-slip)*(1-fee)
    cost = opening*(1+slip)
    margin = qty*(sale-entry*(1+fee))
    per_share = cost*(1+fee)-sale
    if per_share <= 0 or margin <= 0 or now <= original:
        return 0.
    return max(0., min(qty*(now/original-1.), margin/per_share,
                       (equity*.5-qty*opening)/cost, room/cost))


def us_replay(
    ctx: Dict[str, Any],
    *,
    mode: str = "BASE",
    restore: Optional[Tuple[str, str]] = None,
    start_di: int = 0,
    init_state: Optional[Dict[str, Any]] = None,
    capture_snapshots: bool = False,
    record_meta: bool = True,
) -> Dict[str, Any]:
    """从甲四独立回放器派生。只改卫星新仓预算或拒绝信号，核心与卖出完全沿用。"""
    check(mode in ("BASE", "RETRY", "RAMP", "FUNDED", "RESTORE"), "未知实验")
    check(mode != "RESTORE" or record_meta, "恢复需要原交易元数据")
    extras, core_orders = [], []
    check(not init_state or mode == "BASE", "仅基线逐笔分叉")
    rejected, budget, recovery = [], 0., {}
    changes, risk_sum = defaultdict(list), 0.
    pool = ctx["pool"]
    cfg = ctx["cfg"]
    symbols = ctx["symbols"]
    by = ctx["by"]
    qqq = ctx["qqq"]
    regimes = ctx["regimes"]
    shares = ctx["shares"]
    spy = ctx["spy"]
    dates = ctx["dates"]
    fee, slip = cfg.fee_side, cfg.slip_side
    sectors = cr.CUSTOM_8_SECTOR_MAP
    model = b.BASE_A1

    if init_state is None:
        cash = peak = 10000.0
        core = 0.0
        active: Dict[str, b.Position] = {}
        last_signal: Dict[str, int] = {}
        pending: List[Any] = []
        allowed = None
        year = None
        latched = False
    else:
        cash = float(init_state["cash"])
        core = float(init_state["core"])
        peak = float(init_state["peak"])
        latched = bool(init_state["latched"])
        active = {s: replace(p) for s, p in init_state["active"].items()}
        last_signal = dict(init_state["last_signal"])
        pending = list(init_state["pending"])
        allowed = set(init_state["allowed"]) if init_state["allowed"] is not None else None
        year = init_state["year"]

    entries: List[Tuple[str, str, str, float, float, Any]] = []
    entry_meta: Dict[Tuple[str, str], Dict[str, Any]] = {}
    trades: List[Dict[str, Any]] = []
    eqs: List[float] = []
    idle: List[float] = []
    snapshots: Dict[int, Dict[str, Any]] = {}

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
        nonlocal core, cash
        sold = qty * price * (1.0 - slip)
        cash += sold - sold * fee
        core -= qty
        core_orders.append((ds, -qty))
        if core < 1e-8:
            core = 0.0

    for di in range(start_di, len(dates)):
        ds = dates[di]
        if capture_snapshots and pending:
            snapshots[di] = dict(
                cash=cash,
                core=core,
                peak=peak,
                latched=latched,
                active={s: replace(p) for s, p in active.items()},
                last_signal=dict(last_signal),
                pending=list(pending),
                allowed=set(allowed) if allowed is not None else None,
                year=year,
            )

        qb = qqq.bars[qqq.by_date[ds]]
        op = qb["open"]
        share = shares[dates[di - 1]] if di else 1.0
        if pool == b.PIT and year != qb["year"]:
            year = qb["year"]
            allowed = legacy.pit_top30(symbols, ds)
        if (share <= 0.0 or latched) and core > 0.0:
            sell_core(core, op)
        equity, sat = valuation(ds, cash + core * op, "open")
        dd = (peak-equity)/peak
        if dd < .13 or dd >= .22:
            budget = 0.
        risk_mult = core_cap = 1.0
        if cfg.dd_throttle and not latched:
            if dd >= cfg.d2:
                risk_mult, core_cap = cfg.r2, cfg.c2
            elif dd >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1

        if (capture_snapshots or mode == "RESTORE") and record_meta and not latched:
            for sym, p in active.items():
                key = p.start, sym
                i = by[sym].by_date.get(ds)
                if key in recovery or i is None:
                    continue
                opening = by[sym].bars[i]["open"]
                initial = entry_meta[key]["hard"]
                if eligible(initial, risk_mult, share, opening, p.entry, p.cur_sl, slip, fee):
                    recovery[key] = dict(date=ds, cost=opening*(1+slip)*(1+fee), stop=p.cur_sl,
                                         prior=initial, now=risk_mult)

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
            base_weight = cfg.risk_pct * scale * tilt * order.scale
            mult = choose(mode, dd, risk_mult, budget, base_weight)
            if restore == (ds, sym):
                mult = 1.
            risk = equity * cfg.risk_pct * mult * scale * tilt * order.scale
            target = min(risk / distance * entry, equity * 0.5, equity - sat)
            if target < 50.0:
                continue
            need = target + target * fee
            qqq_sold_net = 0.0
            funded_by_qqq = False
            if cash < need and core > 0.0:
                funded_by_qqq = True
                price = op * (1.0 - slip)
                qty_sell = min(core, (need - cash) / (price * (1.0 - fee)))
                sold = qty_sell * price
                qqq_sold_net = sold - sold * fee
                cash += qqq_sold_net
                core -= qty_sell
                core_orders.append((ds, -qty_sell))
                if core < 1e-8:
                    core = 0.0
            amount = min(target, cash / (1.0 + fee))
            if amount < 50.0:
                continue
            cash -= amount + amount * fee
            sat += amount
            active[sym] = b.Position(
                sym, order.eng, ds, i, entry, amount / entry,
                equity, order.atr, order.sl, entry,
            )
            entries.append((ds, sym, order.eng, entry, amount, order.time))
            change = (risk_mult-mult)*base_weight
            if mode == "FUNDED":
                check(budget+change >= -1e-12, "透支未来计划风险")
                budget = max(0., budget+change)
            if record_meta:
                entry_meta[(ds, sym)] = dict(
                    entry_di=di, dd=dd, hard=risk_mult, mult=mult, budget=budget, change=change,
                    realized_risk_pct=100*amount*distance/(equity*entry),
                    funded_by_qqq_sell=funded_by_qqq,
                    qqq_sold_usd=round(qqq_sold_net, 4),
                    macro_share=float(share),
                    rs63=float(order.score),
                    rs_tier="高档(>=30%)" if order.score >= 0.30 else ("中档(10%-30%)" if order.score >= 0.10 else "低档(<10%)"),
                    macro_tier="牛市满配(100%)" if share >= 0.99 else "震荡半配(50%)",
                )
        pending = []

        if mode == "RESTORE" and not latched and share > 0.:
            for sym, p in active.items():
                rec = recovery.get((p.start, sym))
                if rec is None or rec["date"] != ds:
                    continue
                z = by[sym]
                opening = z.bars[z.by_date[ds]]["open"]
                price = opening*(1+slip)
                eq_now, sat_now = valuation(ds, cash+core*op, "open")
                spendable = (cash+core*op*(1-slip)*(1-fee))/(1+fee)
                qty = extra_qty(p.qty, rec["prior"], risk_mult, p.entry, p.cur_sl, opening,
                                eq_now, min(eq_now-sat_now, spendable), slip, fee)
                if qty*price < 50.:
                    continue
                due = qty*price*(1+fee)
                if due > cash:
                    sell_core(min(core, (due-cash)/(op*(1-slip)*(1-fee))), op)
                cash -= due
                check(cash >= -1e-6, "恢复超出现金")
                blended = (p.entry*p.qty+price*qty)/(p.qty+qty)
                floor = (p.qty+qty)*(p.cur_sl*(1-slip)*(1-fee)-blended*(1+fee))
                check(floor >= -1e-6, "正常止损不能覆盖成本")
                extras.append(dict(sym=sym, start=p.start, date=ds, buy=price, qty=qty,
                                   old_qty=p.qty, old_entry=p.entry, floor=floor, stop=p.cur_sl,
                                   before=rec["prior"], after=risk_mult, equity=eq_now))
                p.qty += qty
                p.entry = blended

        if not latched and share > 0.0:
            current = core * op
            eq2, sats = valuation(ds, cash + current, "open")
            target = max(0.0, eq2 - sats) * min(share, core_cap)
            diff = target - current
            if (current <= 1e-6 and target >= 0.05 * eq2) or abs(diff) >= 0.05 * eq2:
                if diff > 0.0:
                    buy = min(diff, cash / (1.0 + fee))
                    if buy >= 50.0:
                        core += buy / (op * (1.0 + slip))
                        core_orders.append((ds, buy / (op * (1.0 + slip))))
                        cash -= buy + buy * fee
                elif core > 0.0:
                    sell_core(min(core, min(-diff, current) / op), op)

        for sym, p in list(active.items()):
            u = by[sym]
            i = u.by_date.get(ds)
            if i is None or i <= p.entry_i:
                continue
            event = b.exit_order(p, i, u.bars[i])
            if event:
                price, reason = event
                cash += b.settle(p, price, ds, reason, cfg, trades)
                p.mark(ds, trades[-1]["net"], changes)
                del active[sym]

        _, sats = valuation(ds, 0.0, "close")
        eq = cash + core * qb["close"] + sats
        peak = max(peak, eq)
        latched |= cfg.breaker_dd > 0.0 and (peak - eq) / peak >= cfg.breaker_dd
        eqs.append(eq)
        idle.append(max(0.0, cash) / max(eq, 1e-9))
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            px = u.close[i] if i is not None else p.entry
            p.mark(ds, p.qty*(px-p.entry)-p.qty*p.entry*fee, changes)
            risk_sum += p.qty*max(0., px-p.cur_sl)/eq

        if latched:
            continue
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            if i is not None:
                b.trail(p, i, u.high[i], u.atr14[i], model)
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
                if mode == "RETRY" and failed(u.close, u.hh40, i):
                    rejected.append((sym, ds))
                    continue
                pending.append(order)
                last_signal[sym] = di

    return dict(
        _cfg=cfg, rejected=rejected,
        _dates=dates[start_di:],
        _eq=eqs,
        _idle_frac=idle,
        _entries=entries,
        extras=extras, core_orders=core_orders,
        _changes=changes, daily_risk_pct=100*risk_sum/len(eqs), recovery=recovery,
        _entry_meta=entry_meta,
        _trade_log=trades,
        _snapshots=snapshots,
        trades=len(trades),
        trips=int(latched),
        open_positions_at_end=len(active),
    )
