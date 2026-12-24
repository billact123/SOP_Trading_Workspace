"""甲四：美股卫星相对 QQQ 的真实增量归因（离线反事实诊断与标尺建设）。

严格纪律：
1. 纯离线只读诊断研究，零改动生产机器人、Pine、密钥或既有认证快照；
2. 默认回放模式与 BASE_A1（run_dir_b_us_alpha_expansion.reference_us）逐日误差严格 0.0；
3. 逐日账本闭合误差严格 < 1e-5；
4. 逐笔完整状态深拷贝分叉（Per-Trade Full-State Forking）保留全部后续信号、冷却、4 槽竞争、卖 QQQ 腾挪与风控。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path
from statistics import mean, median
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
BACKTEST_DIR = ROOT / "backtest"
if str(BACKTEST_DIR) not in sys.path:
    sys.path.insert(0, str(BACKTEST_DIR))

import run_dir_b_us_alpha_expansion as b  # noqa: E402

cr, ref, legacy = b.cr, b.ref, b.legacy
RESULT_PATH = Path(__file__).with_name("results_exp_jia4_satellite_attribution.json")
FOUR_POOLS = (b.Q4, "CRASHED_50", b.PIT, b.LEGACY)
FORK_POOLS = (b.Q4, b.PIT, b.LEGACY)


def _round_opt(val: Optional[float], ndigits: int = 6) -> Optional[float]:
    if val is None or not math.isfinite(val):
        return None
    return round(float(val), ndigits)


def summarize_us_or_joint(dates: List[str], eq: List[float], annual_days: float) -> Dict[str, Any]:
    """统一指标摘要（美股按 252 日，联合按 365.25 日）。"""
    m = cr.summarize_curve(dates, eq, bars_per_year=annual_days)
    return dict(
        start_date=dates[0],
        end_date=dates[-1],
        days=len(eq),
        final_equity=round(float(eq[-1]), 4),
        cagr_pct=round(float(m["cagr_pct"]), 4),
        maxdd_pct=round(float(m["maxdd_pct"]), 4),
        sharpe=round(float(m["sharpe"]), 4),
        calmar=round(float(m["calmar"]), 4),
        maxuw_months=round(float(m["maxuw_months"]), 2),
    )


def check_us_ledger(account: Dict[str, Any], data: Dict[str, Any]) -> float:
    """复用 reproduce.py 恒等式校验美股逐日账本闭合，要求最大误差 < 1e-5。"""
    q = data["QQQUSDT"]
    dates = account["_dates"]
    trades = {(t["start"], t["sym"]): t for t in account["_trade_log"]}
    sat, value = Counter(), Counter()
    fee, slip = account["_cfg"].fee_side, account["_cfg"].slip_side
    date_idx = {d: idx for idx, d in enumerate(dates)}
    for start, sym, _, price, amount, _ in account["_entries"]:
        trade = trades.get((start, sym))
        z = data[sym]
        qty, prior = amount / price, amount * (1.0 + fee)
        for d in dates[date_idx[start]:]:
            if trade and d == trade["end"]:
                sat[d] += trade["exit"] * qty * (1.0 - fee) - prior
                break
            marked = qty * (z.close[z.by_date[d]] if d in z.by_date else price)
            sat[d] += marked - prior
            value[d] += marked
            prior = marked
    prev_qty, prev_close, prev_eq = 0.0, 0.0, 10000.0
    max_err = 0.0
    for d, eq, idle in zip(dates, account["_eq"], account["_idle_frac"], strict=True):
        bar = q.bars[q.by_date[d]]
        qty = (eq * (1.0 - idle) - value[d]) / bar["close"]
        buys = (qty - prev_qty) * bar["open"]
        side = 1 if buys > 0 else -1
        core = qty * bar["close"] - prev_qty * prev_close - buys * (1.0 + side * slip) * (1.0 + side * fee)
        err = abs(eq - prev_eq - sat[d] - core)
        if err >= 1e-5:
            raise ValueError(f"美股账本不平 {d}: err={err}")
        if err > max_err:
            max_err = err
        prev_qty, prev_close, prev_eq = qty, bar["close"], eq
    return max_err


def prepare_pool_ctx(
    data: Dict[str, Any],
    pool: str,
    *,
    start: Optional[str] = None,
    end: str = ref.US_END,
) -> Dict[str, Any]:
    """预计算单池上下文，避免 1,165 次分叉重复构建宏观与股票池映射。"""
    start_ds = start or ref.US_START[pool]
    cfg = legacy.us_cfg(pool == b.PIT)
    symbols = ref.make_us_pools(data)[pool]
    by = {u.symbol: u for u in symbols}
    qqq = data["QQQUSDT"]
    regimes, shares = cr.build_clean_us_macro(qqq, data["VIX"])
    spy = cr.build_clean_spy_r63(data["SPYUSDT"])
    dates = [ds for ds in qqq.by_date if start_ds <= ds <= end]
    if not dates:
        raise ValueError(f"{pool} 无美股样本")
    return dict(
        pool=pool,
        start=start_ds,
        end=end,
        cfg=cfg,
        symbols=symbols,
        by=by,
        qqq=qqq,
        regimes=regimes,
        shares=shares,
        spy=spy,
        dates=dates,
    )


def us_replay(
    ctx: Dict[str, Any],
    *,
    disable_satellites: bool = False,
    skip_entry: Optional[Tuple[str, str]] = None,
    start_di: int = 0,
    init_state: Optional[Dict[str, Any]] = None,
    capture_snapshots: bool = False,
    record_meta: bool = False,
) -> Dict[str, Any]:
    """1:1 复刻 run_dir_b_us_alpha_expansion.us_run(..., BASE_A1)，支持纯 QQQ 对照与逐笔状态分叉。"""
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
        risk_mult = core_cap = 1.0
        if cfg.dd_throttle and not latched:
            dd = (peak - equity) / peak
            if dd >= cfg.d2:
                risk_mult, core_cap = cfg.r2, cfg.c2
            elif dd >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1

        for order in sorted(pending, key=lambda o: (-o.score, o.sym)):
            sym = order.sym
            if skip_entry is not None and ds == skip_entry[0] and sym == skip_entry[1]:
                continue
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
            if record_meta:
                entry_meta[(ds, sym)] = dict(
                    entry_di=di,
                    funded_by_qqq_sell=funded_by_qqq,
                    qqq_sold_usd=round(qqq_sold_net, 4),
                    macro_share=float(share),
                    rs63=float(order.score),
                    rs_tier="高档(>=30%)" if order.score >= 0.30 else ("中档(10%-30%)" if order.score >= 0.10 else "低档(<10%)"),
                    macro_tier="牛市满配(100%)" if share >= 0.99 else "震荡半配(50%)",
                )
        pending = []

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
                del active[sym]

        _, sats = valuation(ds, 0.0, "close")
        eq = cash + core * qb["close"] + sats
        peak = max(peak, eq)
        latched |= cfg.breaker_dd > 0.0 and (peak - eq) / peak >= cfg.breaker_dd
        eqs.append(eq)
        idle.append(max(0.0, cash) / max(eq, 1e-9))

        if latched:
            continue
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            if i is not None:
                b.trail(p, i, u.high[i], u.atr14[i], model)
        if disable_satellites or regimes[ds] < 1:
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

    return dict(
        _cfg=cfg,
        _dates=dates[start_di:],
        _eq=eqs,
        _idle_frac=idle,
        _entries=entries,
        _entry_meta=entry_meta,
        _trade_log=trades,
        _snapshots=snapshots,
        trades=len(trades),
        trips=int(latched),
        open_positions_at_end=len(active),
    )


def _group_stats(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not rows:
        return dict(n=0)
    p_vals = [r["proxy_excess_pct"] for r in rows]
    e_vals = [r["delta_exit_pct"] for r in rows]
    d63_vals = [r["delta_63d_pct"] for r in rows if r["delta_63d_pct"] is not None]
    d126_vals = [r["delta_126d_pct"] for r in rows if r["delta_126d_pct"] is not None]
    end_vals = [r["delta_end_pct"] for r in rows]
    rev_p2f = sum(1 for r in rows if r["proxy_excess_pct"] > 0.0 and r["delta_exit_pct"] <= 0.0)
    rev_f2p = sum(1 for r in rows if r["proxy_excess_pct"] <= 0.0 and r["delta_exit_pct"] > 0.0)
    return dict(
        n=len(rows),
        proxy_win_pct=round(100.0 * sum(v > 0.0 for v in p_vals) / len(rows), 3),
        proxy_mean_pct=round(mean(p_vals), 6),
        cf_exit_win_pct=round(100.0 * sum(v > 0.0 for v in e_vals) / len(rows), 3),
        cf_exit_mean_pct=round(mean(e_vals), 6),
        cf_exit_median_pct=round(median(e_vals), 6),
        cf_63d_n=len(d63_vals),
        cf_63d_win_pct=round(100.0 * sum(v > 0.0 for v in d63_vals) / len(d63_vals), 3) if d63_vals else None,
        cf_63d_mean_pct=round(mean(d63_vals), 6) if d63_vals else None,
        cf_126d_n=len(d126_vals),
        cf_126d_win_pct=round(100.0 * sum(v > 0.0 for v in d126_vals) / len(d126_vals), 3) if d126_vals else None,
        cf_126d_mean_pct=round(mean(d126_vals), 6) if d126_vals else None,
        cf_end_mean_pct=round(mean(end_vals), 6),
        cf_end_median_pct=round(median(end_vals), 6),
        reversal_proxy_win_to_cf_loss=rev_p2f,
        reversal_proxy_loss_to_cf_win=rev_f2p,
        reversal_total_pct=round(100.0 * (rev_p2f + rev_f2p) / len(rows), 3),
    )


def _compare_curves(base_m: Dict[str, Any], pure_m: Dict[str, Any], base_r: Dict[str, Any], pure_r: Dict[str, Any]) -> Dict[str, Any]:
    return dict(
        base_a1={**base_m, "trades": base_r.get("trades", 0), "trips": base_r.get("trips", 0)},
        pure_qqq_macro={**pure_m, "trades": pure_r.get("trades", 0), "trips": pure_r.get("trips", 0)},
        satellite_delta=dict(
            cagr_pp=round(base_m["cagr_pct"] - pure_m["cagr_pct"], 4),
            maxdd_pp=round(base_m["maxdd_pct"] - pure_m["maxdd_pct"], 4),
            sharpe_diff=round(base_m["sharpe"] - pure_m["sharpe"], 4),
            calmar_diff=round(base_m["calmar"] - pure_m["calmar"], 4),
            maxuw_months_diff=round(base_m["maxuw_months"] - pure_m["maxuw_months"], 2),
        ),
    )


def run_level1_macro(data: Dict[str, Any]) -> Dict[str, Any]:
    """层级 1：四池全历史美股单腿 + 双期限独立建账单腿与 65/35 联合账户对比。"""
    legs: Dict[str, Any] = {}
    ledger_max_err: Dict[str, float] = {}
    for pool in FOUR_POOLS:
        ctx = prepare_pool_ctx(data, pool)
        base_r = us_replay(ctx)
        expected = b.reference_us(data, pool, b.BASE_A1)
        b.check_us(expected, base_r)
        ledger_max_err[pool] = check_us_ledger(base_r, data)

        pure_r = us_replay(ctx, disable_satellites=True)
        if pure_r["trades"] != 0 or pure_r["_entries"]:
            raise ValueError(f"{pool} Pure_QQQ_MacroShield 存在非零卫星开仓")
        check_us_ledger(pure_r, data)

        base_m = summarize_us_or_joint(base_r["_dates"], base_r["_eq"], 252.0)
        pure_m = summarize_us_or_joint(pure_r["_dates"], pure_r["_eq"], 252.0)
        legs[pool] = _compare_curves(base_m, pure_m, base_r, pure_r)

    bundle = ref.load_crypto_bundle()
    crypto_pair_map, _ = b.crypto_accounts(bundle)
    indep_us: Dict[str, Any] = {}
    joint_comp: Dict[str, Any] = {}

    for term, start in b.TERMS.items():
        _, crypto_leg = crypto_pair_map[term]
        for label, pool in (("Q4", b.Q4), ("PIT", b.PIT)):
            key = f"{label}_{term}"
            ctx = prepare_pool_ctx(data, pool, start=start, end=b.END)
            base_r = us_replay(ctx)
            expected = b.reference_us(data, pool, b.BASE_A1, start=start, end=b.END)
            b.check_us(expected, base_r)
            pure_r = us_replay(ctx, disable_satellites=True)
            if pure_r["trades"] != 0:
                raise ValueError(f"{key} Pure_QQQ_MacroShield 存在非零卫星开仓")

            base_us_m = summarize_us_or_joint(base_r["_dates"], base_r["_eq"], 252.0)
            pure_us_m = summarize_us_or_joint(pure_r["_dates"], pure_r["_eq"], 252.0)
            indep_us[key] = _compare_curves(base_us_m, pure_us_m, base_r, pure_r)

            j_base = b.joint(base_r, crypto_leg, start)
            j_pure = b.joint(pure_r, crypto_leg, start)
            j_base_m = summarize_us_or_joint(j_base["_dates"], j_base["_eq"], 365.25)
            j_pure_m = summarize_us_or_joint(j_pure["_dates"], j_pure["_eq"], 365.25)
            joint_comp[key] = _compare_curves(
                j_base_m, j_pure_m,
                {"trades": base_r["trades"], "trips": base_r["trips"]},
                {"trades": pure_r["trades"], "trips": pure_r["trips"]},
            )

    return dict(
        full_history_legs=legs,
        independent_us_legs=indep_us,
        joint_65_35=joint_comp,
        ledger_max_abs_error=ledger_max_err,
    )


def run_level2_forking_for_pool(data: Dict[str, Any], pool: str) -> Dict[str, Any]:
    """层级 2：单池全部已平仓卫星交易逐笔深拷贝分叉。"""
    ctx = prepare_pool_ctx(data, pool)
    base_r = us_replay(ctx, capture_snapshots=True, record_meta=True)
    expected = b.reference_us(data, pool, b.BASE_A1)
    b.check_us(expected, base_r)
    ledger_err = check_us_ledger(base_r, data)

    dates = base_r["_dates"]
    date_idx = {d: i for i, d in enumerate(dates)}
    eq_a = base_r["_eq"]
    q = data["QQQUSDT"]
    trades = base_r["_trade_log"]
    meta_map = base_r["_entry_meta"]
    snapshots = base_r["_snapshots"]

    # 原生前 5% 赢家集合（按 net / equity 降序，向上取整）
    ranked = sorted(trades, key=lambda t: t["net"] / t["equity"], reverse=True)
    top_k = max(1, math.ceil(0.05 * len(trades)))
    top_keys = {(t["start"], t["sym"]) for t in ranked[:top_k]}

    # 索引原生路径各时间段的入场集合，用于替补单检测
    base_entries_set = {(e[0], e[1]) for e in base_r["_entries"]}

    rows: List[Dict[str, Any]] = []
    for t in trades:
        sym, entry_ds, exit_ds = t["sym"], t["start"], t["end"]
        e_di = date_idx[entry_ds]
        x_di = date_idx[exit_ds]
        snap = snapshots[e_di]

        fork_r = us_replay(
            ctx,
            skip_entry=(entry_ds, sym),
            start_di=e_di,
            init_state=snap,
        )
        eq_b_tail = fork_r["_eq"]  # 对应 dates[e_di:]

        def rel_delta(target_di: int) -> float:
            ea = eq_a[target_di]
            eb = eq_b_tail[target_di - e_di]
            return (ea / eb - 1.0) * 100.0

        delta_exit = rel_delta(x_di)
        delta_63 = rel_delta(e_di + 63) if (e_di + 63) < len(dates) else None
        delta_126 = rel_delta(e_di + 126) if (e_di + 126) < len(dates) else None
        delta_end = rel_delta(len(dates) - 1)

        # 复算 FINDINGS.md 粗代理超额收益
        alt_ret = q.bars[q.by_date[exit_ds]]["open"] / q.bars[q.by_date[entry_ds]]["open"] - 1.0
        scale = t["qty"] / t["equity"] * 100.0
        net_pct = t["net"] / t["equity"] * 100.0
        proxy_excess = net_pct - alt_ret * t["entry"] * scale

        # 在 [entry_ds, exit_ds] 窗口内路径 B 新增的替补开仓
        sub_entries = [
            (e[0], e[1])
            for e in fork_r["_entries"]
            if entry_ds <= e[0] <= exit_ds and (e[0], e[1]) not in base_entries_set
        ]
        em = meta_map[(entry_ds, sym)]
        rows.append(
            dict(
                sym=sym,
                start=entry_ds,
                end=exit_ds,
                hold_days=x_di - e_di,
                reason=t["reason"],
                net_pct=round(net_pct, 6),
                proxy_excess_pct=round(proxy_excess, 6),
                delta_exit_pct=round(delta_exit, 6),
                delta_63d_pct=_round_opt(delta_63, 6),
                delta_126d_pct=_round_opt(delta_126, 6),
                delta_end_pct=round(delta_end, 6),
                funded_by_qqq_sell=em["funded_by_qqq_sell"],
                qqq_sold_usd=em["qqq_sold_usd"],
                macro_tier=em["macro_tier"],
                rs63=round(em["rs63"], 6),
                rs_tier=em["rs_tier"],
                has_substitute=len(sub_entries) > 0,
                substitute_count=len(sub_entries),
                first_substitute=f"{sub_entries[0][0]}:{sub_entries[0][1]}" if sub_entries else None,
                is_top5_winner=(entry_ds, sym) in top_keys,
            )
        )

    # 五维分层诊断
    by_funding = {
        "卖QQQ腾资": _group_stats([r for r in rows if r["funded_by_qqq_sell"]]),
        "纯闲置现金": _group_stats([r for r in rows if not r["funded_by_qqq_sell"]]),
    }
    by_macro = {
        k: _group_stats([r for r in rows if r["macro_tier"] == k])
        for k in ("牛市满配(100%)", "震荡半配(50%)")
    }
    by_rs = {
        k: _group_stats([r for r in rows if r["rs_tier"] == k])
        for k in ("高档(>=30%)", "中档(10%-30%)", "低档(<10%)")
    }
    by_sub = {
        "有替补单": _group_stats([r for r in rows if r["has_substitute"]]),
        "无替补单": _group_stats([r for r in rows if not r["has_substitute"]]),
    }
    by_winner = {
        f"原生前5%赢家(Top{top_k})": _group_stats([r for r in rows if r["is_top5_winner"]]),
        "其余95%交易": _group_stats([r for r in rows if not r["is_top5_winner"]]),
    }

    # 典型方向反转案例（按 |delta_exit_pct - proxy_excess_pct| 最大排序，各取前 5）
    p2f_cases = sorted(
        [r for r in rows if r["proxy_excess_pct"] > 0.0 and r["delta_exit_pct"] <= 0.0],
        key=lambda r: abs(r["delta_exit_pct"] - r["proxy_excess_pct"]),
        reverse=True,
    )[:5]
    f2p_cases = sorted(
        [r for r in rows if r["proxy_excess_pct"] <= 0.0 and r["delta_exit_pct"] > 0.0],
        key=lambda r: abs(r["delta_exit_pct"] - r["proxy_excess_pct"]),
        reverse=True,
    )[:5]

    return dict(
        pool=pool,
        closed_trades=len(rows),
        open_positions_at_end=base_r["open_positions_at_end"],
        ledger_max_abs_error=ledger_err,
        top5_count=top_k,
        overall=_group_stats(rows),
        dimensions=dict(
            funding_source=by_funding,
            macro_regime=by_macro,
            rs63_tier=by_rs,
            substitute_effect=by_sub,
            winner_concentration=by_winner,
        ),
        top_reversals=dict(
            proxy_win_to_cf_loss=p2f_cases,
            proxy_loss_to_cf_win=f2p_cases,
        ),
    )


def calculate() -> Dict[str, Any]:
    t0 = time.perf_counter()
    data = cr.load_all_clean_us_data()
    level1 = run_level1_macro(data)
    level2 = {pool: run_level2_forking_for_pool(data, pool) for pool in FORK_POOLS}
    elapsed = round(time.perf_counter() - t0, 2)
    return dict(
        experiment_registry=dict(
            task_id="20261224_jia4_satellite_attribution",
            category="attribution_only",
            strategy_trials=0,
            failed_strategy_trials=0,
            note="纯离线诊断与真实机会成本标尺建设，无任何交易规则优化或参数搜索；重叠分叉结果不可直接求和。",
        ),
        level1_macro=level1,
        level2_forking=level2,
        runtime_sec_note=f"计算完成（验证模式不比对该耗时字段）",
    )


def _strip_runtime(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if k != "runtime_sec_note"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="复算并写入 results_exp_jia4_satellite_attribution.json")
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
        if _strip_runtime(result) != _strip_runtime(expected):
            raise ValueError("甲四复算结果与冻结快照不一致")
        print(f"甲四 --verify 校验通过，全部字段与快照完全一致（耗时 {elapsed}s）")

    for pool in FORK_POOLS:
        ov = result["level2_forking"][pool]["overall"]
        print(
            f"{pool}: n={ov['n']} 粗代理胜率={ov['proxy_win_pct']}% | "
            f"真实分叉T_exit胜率={ov['cf_exit_win_pct']}% 均值={ov['cf_exit_mean_pct']:+.4f}% 中位={ov['cf_exit_median_pct']:+.4f}% | "
            f"方向反转率={ov['reversal_total_pct']}%"
        )


if __name__ == "__main__":
    main()
