"""甲一：美股盘中与隔夜动量拆分（完整七项红线离线洁净室认证）。

严格纪律：
1. 纯离线研究，零改动生产机器人、Pine、密钥或既有认证快照；
2. 基线模式下与 run_dir_b_us_alpha_expansion.reference_us(..., BASE_A1) 逐日误差严格 0.0；
3. 主口径严格不含信号日 [i-L, i-1]，并单列含信号日 [i-L+1, i] 机械偏差对照；
4. 双中心并行：A1_M1_DROP（不突破 1.75% 硬上限）与 A1_M1_EQ（严格因果等平均风险对照，封顶 2.00%）；
5. 完整登记全部 36 组试验（主口径 18 + 含信号日对照 18），进攻轨与防守轨独立裁决。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from statistics import mean
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
BACKTEST_DIR = ROOT / "backtest"
if str(BACKTEST_DIR) not in sys.path:
    sys.path.insert(0, str(BACKTEST_DIR))

import run_dir_b_us_alpha_expansion as b  # noqa: E402

cr, ref, legacy = b.cr, b.ref, b.legacy
RESULT_PATH = Path(__file__).with_name("results_exp_jia1_intraday_overnight.json")

WINDOWS = (42, 63, 84)
DELTAS = (-0.03, 0.00, 0.03)
FOUR_POOLS = (b.Q4, "CRASHED_50", b.PIT, b.LEGACY)
LOO_SYMS = ("TSLAUSDT", "NVDAUSDT", "PLTRUSDT")
COST_SCENARIOS = (
    ("base_5_5", 0.0005, 0.0005, 0.0),
    ("high_5_15", 0.0005, 0.0015, 0.0),
    ("high_10_10", 0.0010, 0.0010, 0.0),
    ("minfee_017", 0.0005, 0.0005, 0.17),
)


@dataclass(frozen=True)
class Jia1Spec:
    mode: str  # "BASE" | "DROP" | "EQ"
    window: int = 63
    delta: float = 0.0
    include_sig_day: bool = False
    r_ov: float = 0.0150
    r_base: float = 0.0175
    r_cap: float = 0.0200
    prior_n: float = 5.0

    @property
    def label(self) -> str:
        if self.mode == "BASE":
            return "BASE_A1"
        tag = "INC" if self.include_sig_day else "EXC"
        return f"A1_M1_{self.mode}_{tag}_L{self.window}_D{self.delta:+.2f}"


def build_io_prefix(data: Dict[str, Any]) -> Dict[str, Tuple[List[float], List[int]]]:
    """为每只美股标的预计算逐日 ln(C/O) - ln(O/prev_C) 前缀和及无效计数前缀。"""
    out: Dict[str, Tuple[List[float], List[int]]] = {}
    for sym, u in data.items():
        n = len(u.bars)
        pref = [0.0] * (n + 1)
        bad = [0] * (n + 1)
        acc = 0.0
        bc = 0
        for k in range(n):
            if k == 0:
                bc += 1
            else:
                op = u.bars[k]["open"]
                cl = u.bars[k]["close"]
                pc = u.close[k - 1]
                if op > 0.0 and cl > 0.0 and pc > 0.0 and math.isfinite(op) and math.isfinite(cl) and math.isfinite(pc):
                    acc += math.log(cl / op) - math.log(op / pc)
                else:
                    bc += 1
            pref[k + 1] = acc
            bad[k + 1] = bc
        out[sym] = (pref, bad)
    return out


def io_window_diff(
    prefix_map: Dict[str, Tuple[List[float], List[int]]],
    sym: str,
    idx: int,
    window: int,
    include_sig_day: bool,
) -> Optional[float]:
    """O(1) 计算指定窗口的 sum(ln(C/O) - ln(O/prev_C))。"""
    hi = idx if include_sig_day else idx - 1
    lo = hi - window + 1
    if lo < 1 or hi < lo:
        return None
    pref, bad = prefix_map[sym]
    if bad[hi + 1] - bad[lo] > 0:
        return None
    return pref[hi + 1] - pref[lo]


def classify_high_rs_intraday(
    prefix_map: Dict[str, Tuple[List[float], List[int]]],
    sym: str,
    z_idx: int,
    q_idx: int,
    spec: Jia1Spec,
) -> Optional[bool]:
    """返回 True=盘中占优, False=隔夜占优, None=数据不足回退原档。"""
    dz = io_window_diff(prefix_map, sym, z_idx, spec.window, spec.include_sig_day)
    dq = io_window_diff(prefix_map, "QQQUSDT", q_idx, spec.window, spec.include_sig_day)
    if dz is None or dq is None:
        return None
    return (dz - dq) >= spec.delta


def us_run_jia1(
    data: Dict[str, Any],
    prefix_map: Dict[str, Tuple[List[float], List[int]]],
    pool: str,
    spec: Jia1Spec,
    *,
    start: Optional[str] = None,
    end: str = ref.US_END,
    raw: bool = False,
    fee_side: float = 0.0005,
    slip_side: float = 0.0005,
    min_leg_fee_usd: float = 0.0,
    exclude_symbols: Optional[Set[str]] = None,
    extra_satellite_entry_bps: float = 0.0,
) -> Dict[str, Any]:
    """1:1 复刻 BASE_A1 并按 Jia1Spec 对高档 RS63>=30% 分配盘中/隔夜风险系数。"""
    start_ds = start or ref.US_START[pool]
    cfg = legacy.us_cfg(
        pool == b.PIT,
        raw=raw,
        fee_side=fee_side,
        slip_side=slip_side,
        min_leg_fee_usd=min_leg_fee_usd,
    )
    excl = exclude_symbols or set()
    symbols = [u for u in ref.make_us_pools(data)[pool] if u.symbol not in excl]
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

    # 因果高档计数（严格仅用 < ds 历史成交）
    hi_in_cnt = 0
    hi_ov_cnt = 0
    high_rs_risk_pcts: List[float] = []
    all_risk_sum = 0.0
    turnover_notional = 0.0
    total_exec_cost_usd = 0.0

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

    def settle_pos(p: b.Position, price: float, date: str, reason: str) -> float:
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
        return proceeds

    for di, ds in enumerate(dates):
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

        # 当日因果盘中回补风险（严格基于 < ds 历史）
        if spec.mode == "EQ":
            p_in = (spec.prior_n + hi_in_cnt) / (2.0 * spec.prior_n + hi_in_cnt + hi_ov_cnt)
            r_in_today = min(
                spec.r_cap,
                max(spec.r_base, spec.r_base + ((1.0 - p_in) / p_in) * (spec.r_base - spec.r_ov)),
            )
        else:
            r_in_today = spec.r_base

        day_hi_in = 0
        day_hi_ov = 0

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
            # 仅卫星买入的额外延迟压力，保留卖出、核心与估值基准。
            entry_factor = 1.0 + slip + extra_satellite_entry_bps / 10000.0
            entry = u.bars[i]["open"] * entry_factor
            distance = entry - order.sl
            if not 0.5 * order.atr <= distance <= 5.0 * order.atr:
                continue
            scale = cfg.sector_scales[min(count, 2)]

            is_high = order.score >= 0.30
            is_intraday_dom: Optional[bool] = None
            if is_high and spec.mode != "BASE":
                sig_ds = order.time
                z_si = u.by_date.get(sig_ds)
                q_si = qqq.by_date.get(sig_ds)
                if z_si is not None and q_si is not None:
                    is_intraday_dom = classify_high_rs_intraday(prefix_map, sym, z_si, q_si, spec)
                if is_intraday_dom is True:
                    eff_r_high = r_in_today
                elif is_intraday_dom is False:
                    eff_r_high = spec.r_ov
                else:
                    eff_r_high = spec.r_base
                tilt = eff_r_high / 0.015
            else:
                tilt = 1.75 / 1.5 if is_high else (1.20 / 1.5 if order.score < 0.10 else 1.0)
                eff_r_high = 0.0175 if is_high else 0.0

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
            total_exec_cost_usd += (amount - amount / entry_factor) + f_buy
            sat += amount
            active[sym] = b.Position(
                sym, order.eng, ds, i, entry, amount / entry,
                equity, order.atr, order.sl, entry,
            )
            entries.append((ds, sym, order.eng, entry, amount, order.time))
            if is_high:
                high_rs_risk_pcts.append(eff_r_high * 100.0)
                if is_intraday_dom is True:
                    day_hi_in += 1
                elif is_intraday_dom is False:
                    day_hi_ov += 1

        hi_in_cnt += day_hi_in
        hi_ov_cnt += day_hi_ov
        pending = []

        if not latched and share > 0.0:
            current = core * op
            eq2, sats = valuation(ds, cash + current, "open")
            target = max(0.0, eq2 - sats) * min(share, core_cap)
            diff = target - current
            if (current <= 1e-6 and target >= 0.05 * eq2) or abs(diff) >= 0.05 * eq2:
                if diff > 0.0:
                    buy = min(diff, max_affordable(cash))
                    if buy >= 50.0:
                        f_c = leg_fee(buy)
                        core += buy / (op * (1.0 + slip))
                        cash -= buy + f_c
                        turnover_notional += buy
                        total_exec_cost_usd += (buy - buy / (1.0 + slip)) + f_c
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
                cash += settle_pos(p, price, ds, reason)
                p.mark(ds, trades[-1]["net"], changes)
                del active[sym]

        _, sats = valuation(ds, 0.0, "close")
        eq = cash + core * qb["close"] + sats
        peak = max(peak, eq)
        latched |= cfg.breaker_dd > 0.0 and (peak - eq) / peak >= cfg.breaker_dd
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            px = u.close[i] if i is not None else p.entry
            p.mark(ds, p.qty * (px - p.entry) - leg_fee(p.qty * p.entry), changes)
            all_risk_sum += p.qty * max(0.0, px - p.cur_sl) / eq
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
        avg_risk_pct=round(100.0 * all_risk_sum / len(dates), 4),
        avg_high_rs_risk_pct=round(mean(high_rs_risk_pcts), 4) if high_rs_risk_pcts else None,
        high_rs_fills=len(high_rs_risk_pcts),
        high_rs_intraday_fills=hi_in_cnt,
        high_rs_overnight_fills=hi_ov_cnt,
        annual_turnover=round(turnover_notional / avg_eq / years, 4),
        exec_cost_pct_eq=round(100.0 * total_exec_cost_usd / avg_eq / years, 4),
    )
    return dict(
        _cfg=cfg,
        _changes=changes,
        _dates=dates,
        _eq=eqs,
        _idle_frac=idle,
        _entries=entries,
        _trade_log=trades,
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


def eval_joint_4windows(
    data: Dict[str, Any],
    prefix_map: Dict[str, Tuple[List[float], List[int]]],
    crypto_pair_map: Dict[str, Any],
    spec: Jia1Spec,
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
            us_r = us_run_jia1(
                data, prefix_map, pool, spec,
                start=start, end=b.END,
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


def _evaluate_center_family(
    data: Dict[str, Any],
    prefix_map: Dict[str, Tuple[List[float], List[int]]],
    crypto_pair_map: Dict[str, Any],
    raw_crypto: Dict[str, Any],
    sampler: b.Sampling,
    base_joint_by_cost: Dict[str, Any],
    base_legs: Dict[str, Any],
    base_raw_paths: Dict[str, Any],
    base_loo: Dict[str, Any],
    mode: str,
    include_sig_day: bool,
    registry_trials: List[Dict[str, Any]],
) -> Dict[str, Any]:
    center = Jia1Spec(mode=mode, window=63, delta=0.0, include_sig_day=include_sig_day)
    # 1. 中心四窗口（基准成本 + 三组摩擦情景）
    cost_results: Dict[str, Any] = {}
    for cname, fee_s, slip_s, min_f in COST_SCENARIOS:
        res = eval_joint_4windows(
            data, prefix_map, crypto_pair_map, center,
            fee_side=fee_s, slip_side=slip_s, min_leg_fee_usd=min_f,
        )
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

    # 2. 单腿长期 + 2017 前后分期 + 原生前 5% 赢家保护
    legs_out: Dict[str, Any] = {}
    winner_losses: Dict[str, float] = {}
    for pool in FOUR_POOLS:
        cand_r = us_run_jia1(data, prefix_map, pool, center)
        base_r = base_legs[pool]
        cm = summarize_curve_full(
            cand_r["_dates"], cand_r["_eq"], 252.0,
            {"trades": cand_r["trades"], "trips": cand_r["trips"], **cand_r["diagnostics"]},
        )
        bm = summarize_curve_full(
            base_r["_dates"], base_r["_eq"], 252.0,
            {"trades": base_r["trades"], "trips": base_r["trips"], **base_r["diagnostics"]},
        )
        wc = b.winner_check(base_r, cand_r)
        loss_pct = round(100.0 * wc["loss"], 4) if wc["loss"] is not None else 0.0
        winner_losses[pool] = loss_pct
        legs_out[pool] = dict(
            cand=cm,
            delta=delta_metrics(cm, bm),
            winner_top5_loss_pct=loss_pct,
            winner_k=wc["k"],
        )

    # PIT 2000-2016 与 2017-2026 独立分段
    pit_splits: Dict[str, Any] = {}
    for sname, s_lo, s_hi in (("PIT_2000_2016", "2000-01-01", "2016-12-31"), ("PIT_2017_2026", "2017-01-01", ref.US_END)):
        br = us_run_jia1(data, prefix_map, b.PIT, Jia1Spec("BASE"), start=s_lo, end=s_hi)
        cr_r = us_run_jia1(data, prefix_map, b.PIT, center, start=s_lo, end=s_hi)
        bm = summarize_curve_full(br["_dates"], br["_eq"], 252.0, {"trades": br["trades"], "trips": br["trips"]})
        cm = summarize_curve_full(cr_r["_dates"], cr_r["_eq"], 252.0, {"trades": cr_r["trades"], "trips": cr_r["trips"], **cr_r["diagnostics"]})
        pit_splits[sname] = dict(base=bm, cand=cm, delta=delta_metrics(cm, bm))

    # 3. 留一法（TSLA / NVDA / PLTR）
    loo_out: Dict[str, Any] = {}
    for sym in LOO_SYMS:
        loo_out[sym] = {}
        for pool in (b.Q4, b.PIT):
            cr_r = us_run_jia1(data, prefix_map, pool, center, exclude_symbols={sym})
            cm = summarize_curve_full(cr_r["_dates"], cr_r["_eq"], 252.0, {"trades": cr_r["trades"], "trips": cr_r["trips"]})
            bm = base_loo[sym][pool]
            loo_out[sym][pool] = dict(base=bm, cand=cm, delta=delta_metrics(cm, bm))

    # 4. 3x3 邻点网格（1 中心 + 8 邻点）
    grid_rows: List[Dict[str, Any]] = []
    off_votes = 0
    def_votes = 0
    for w, d_thr in product(WINDOWS, DELTAS):
        sp = Jia1Spec(mode=mode, window=w, delta=d_thr, include_sig_day=include_sig_day)
        is_center = (w == 63 and d_thr == 0.0)
        if is_center:
            g4 = {k: cost_results["base_5_5"][k]["delta_joint"] for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89")}
        else:
            res = eval_joint_4windows(data, prefix_map, crypto_pair_map, sp)
            b_res = base_joint_by_cost["base_5_5"]
            g4 = {k: delta_metrics(res[k]["joint"], b_res[k]["joint"]) for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89")}
        off_ok = g4["Q4_59"]["cagr_pp"] > 0.0 and g4["PIT_59"]["cagr_pp"] > 0.0
        def_ok = (
            g4["Q4_59"]["maxdd_pp"] < 0.0 and g4["PIT_59"]["maxdd_pp"] < 0.0
            and g4["Q4_59"]["cagr_pp"] >= -0.50 and g4["PIT_59"]["cagr_pp"] >= -0.50
        )
        if not is_center:
            off_votes += int(off_ok)
            def_votes += int(def_ok)
        row = dict(
            label=sp.label, window=w, delta=d_thr, is_center=is_center,
            delta_joint=g4, off_vote=off_ok, def_vote=def_ok,
        )
        grid_rows.append(row)
        registry_trials.append(dict(
            label=sp.label,
            family=f"{mode}_{'INC' if include_sig_day else 'EXC'}",
            is_center=is_center,
            q4_59_cagr_pp=g4["Q4_59"]["cagr_pp"],
            q4_59_mdd_pp=g4["Q4_59"]["maxdd_pp"],
            pit_59_cagr_pp=g4["PIT_59"]["cagr_pp"],
            pit_59_mdd_pp=g4["PIT_59"]["maxdd_pp"],
        ))

    # 5. 红线 7：两池 5,000 路径耦合块抽样压力测试
    stress_out: Dict[str, Any] = {}
    for label, pool in (("Q4", b.Q4), ("PIT", b.PIT)):
        raw_us = us_run_jia1(data, prefix_map, pool, center, start=b.TERMS["59"], end=b.END, raw=True)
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

    # 6. 七项红线自动裁决（进攻轨 vs 防守轨）
    b55 = cost_results["base_5_5"]

    def _gate1_off(cdict):
        return (
            cdict["Q4_59"]["delta_joint"]["cagr_pp"] >= 0.30
            and cdict["PIT_59"]["delta_joint"]["cagr_pp"] >= 0.30
            and cdict["Q4_59"]["delta_joint"]["maxdd_pp"] <= 0.20
            and cdict["PIT_59"]["delta_joint"]["maxdd_pp"] <= 0.20
            and cdict["Q4_89"]["delta_joint"]["cagr_pp"] >= 0.0
            and cdict["PIT_89"]["delta_joint"]["cagr_pp"] >= 0.0
        )

    def _gate1_def(cdict):
        return (
            cdict["Q4_59"]["delta_joint"]["maxdd_pp"] <= -1.00
            and cdict["PIT_59"]["delta_joint"]["maxdd_pp"] <= -1.00
            and cdict["Q4_89"]["delta_joint"]["maxdd_pp"] <= -0.50
            and cdict["PIT_89"]["delta_joint"]["maxdd_pp"] <= -0.50
            and cdict["Q4_59"]["delta_joint"]["cagr_pp"] >= -0.30
            and cdict["PIT_59"]["delta_joint"]["cagr_pp"] >= -0.30
            and cdict["Q4_89"]["delta_joint"]["cagr_pp"] >= -0.30
            and cdict["PIT_89"]["delta_joint"]["cagr_pp"] >= -0.30
        )

    g1_off = _gate1_off(b55)
    g1_def = _gate1_def(b55)
    g2_off = legs_out[b.LEGACY]["delta"]["cagr_pp"] >= 0.0 and legs_out[b.PIT]["delta"]["cagr_pp"] >= 0.0
    g2_def = legs_out[b.LEGACY]["delta"]["maxdd_pp"] <= 0.0 and legs_out[b.PIT]["delta"]["maxdd_pp"] <= 0.0
    no_new_trips = all(
        cost_results[cn][k]["us"]["trips"] == 0
        for cn in cost_results for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89")
    )
    g3_off = no_new_trips and all(_gate1_off(cost_results[cn]) for cn in cost_results)
    g3_def = no_new_trips and all(_gate1_def(cost_results[cn]) for cn in cost_results)
    g4_off = legs_out[b.PIT]["delta"]["cagr_pp"] >= 0.0 and b55["PIT_59"]["delta_joint"]["cagr_pp"] >= 0.30
    g4_def = legs_out[b.PIT]["delta"]["maxdd_pp"] <= 0.0 and b55["PIT_59"]["delta_joint"]["maxdd_pp"] <= -1.00
    worst_winner_loss = max(winner_losses.values())
    g5 = worst_winner_loss <= 5.0
    g6_off = off_votes >= 6
    g6_def = def_votes >= 6
    g7_off = all(
        stress_out[p]["win_pct"] >= 85.0
        and stress_out[p]["delta_p99_mdd_pp"] <= 0.0
        and stress_out[p]["delta_trip_pp"] <= 0.0
        for p in ("Q4", "PIT")
    )
    g7_def = all(
        stress_out[p]["delta_p50_mdd_pp"] <= -0.50
        and stress_out[p]["delta_p95_mdd_pp"] <= -0.50
        and stress_out[p]["delta_p99_mdd_pp"] <= -0.50
        and stress_out[p]["delta_trip_pp"] <= 0.0
        and stress_out[p]["delta_median_cagr_pp"] >= -0.30
        for p in ("Q4", "PIT")
    )

    off_gates = {"G1": g1_off, "G2": g2_off, "G3": g3_off, "G4": g4_off, "G5": g5, "G6": g6_off, "G7": g7_off}
    def_gates = {"G1": g1_def, "G2": g2_def, "G3": g3_def, "G4": g4_def, "G5": g5, "G6": g6_def, "G7": g7_def}
    verdict = "Go" if (all(off_gates.values()) or all(def_gates.values())) else "No-Go"

    return dict(
        center_label=center.label,
        mode=mode,
        include_sig_day=include_sig_day,
        verdict=verdict,
        offensive_gates=off_gates,
        defensive_gates=def_gates,
        offensive_failed=[k for k, v in off_gates.items() if not v],
        defensive_failed=[k for k, v in def_gates.items() if not v],
        plateau_votes=dict(offensive=off_votes, defensive=def_votes, required=6, total_neighbors=8),
        worst_winner_loss_pct=worst_winner_loss,
        winner_loss_by_pool=winner_losses,
        cost_scenarios=cost_results,
        single_legs=legs_out,
        pit_era_splits=pit_splits,
        leave_one_out=loo_out,
        grid=grid_rows,
        stress_5000=stress_out,
    )


def calculate() -> Dict[str, Any]:
    data = cr.load_all_clean_us_data()
    prefix_map = build_io_prefix(data)
    bundle = ref.load_crypto_bundle()
    crypto_pair_map, _ = b.crypto_accounts(bundle)
    raw_crypto = legacy.crypto_run(bundle, cfg=legacy.crypto_cfg(raw=True))

    # 基线零误差校验
    base_spec = Jia1Spec("BASE")
    base_legs: Dict[str, Any] = {}
    for pool in FOUR_POOLS:
        actual = us_run_jia1(data, prefix_map, pool, base_spec)
        expected = b.reference_us(data, pool, b.BASE_A1)
        b.check_us(expected, actual)
        base_legs[pool] = actual

    base_joint_by_cost: Dict[str, Any] = {}
    for cname, fee_s, slip_s, min_f in COST_SCENARIOS:
        base_joint_by_cost[cname] = eval_joint_4windows(
            data, prefix_map, crypto_pair_map, base_spec,
            fee_side=fee_s, slip_side=slip_s, min_leg_fee_usd=min_f,
        )

    # 基线 LOO
    base_loo: Dict[str, Any] = {}
    for sym in LOO_SYMS:
        base_loo[sym] = {}
        for pool in (b.Q4, b.PIT):
            br = us_run_jia1(data, prefix_map, pool, base_spec, exclude_symbols={sym})
            base_loo[sym][pool] = summarize_curve_full(
                br["_dates"], br["_eq"], 252.0, {"trades": br["trades"], "trips": br["trips"]},
            )

    # 抽样器与基线 5,000 路径
    sampler = b.Sampling()
    base_raw_paths: Dict[str, Any] = {}
    for label, pool in (("Q4", b.Q4), ("PIT", b.PIT)):
        raw_us = us_run_jia1(data, prefix_map, pool, base_spec, start=b.TERMS["59"], end=b.END, raw=True)
        base_raw_paths[label] = sampler.paths(raw_us, raw_crypto)

    registry_trials: List[Dict[str, Any]] = []
    families: Dict[str, Any] = {}
    for mode, inc in (("DROP", False), ("EQ", False), ("DROP", True), ("EQ", True)):
        fkey = f"{mode}_{'INC' if inc else 'EXC'}"
        families[fkey] = _evaluate_center_family(
            data, prefix_map, crypto_pair_map, raw_crypto, sampler,
            base_joint_by_cost, base_legs, base_raw_paths, base_loo,
            mode, inc, registry_trials,
        )

    return dict(
        experiment_registry=dict(
            task_id="20261224_jia1_intraday_overnight",
            category="strategy_certification",
            total_trials=len(registry_trials),
            passed_centers=[k for k, v in families.items() if v["verdict"] == "Go"],
            failed_centers=[k for k, v in families.items() if v["verdict"] != "Go"],
            trials=registry_trials,
            note="主口径为不含信号日 [i-L, i-1]（EXC），含信号日 [i-L+1, i]（INC）为机械偏差对照；全部 36 组试验如实登记。",
        ),
        baseline_summary={
            "joint_base_5_5": {k: base_joint_by_cost["base_5_5"][k]["joint"] for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89")},
            "us_base_5_5": {k: base_joint_by_cost["base_5_5"][k]["us"] for k in ("Q4_59", "PIT_59", "Q4_89", "PIT_89")},
        },
        families=families,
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
            raise ValueError("甲一复算结果与冻结快照不一致")
        print(f"甲一 --verify 校验通过，全部字段与快照完全一致（耗时 {elapsed}s）")

    for fkey, fam in result["families"].items():
        b55 = fam["cost_scenarios"]["base_5_5"]
        print(
            f"{fkey}: 裁决={fam['verdict']} | "
            f"Q4_59={b55['Q4_59']['delta_joint']['cagr_pp']:+.2f}/{b55['Q4_59']['delta_joint']['maxdd_pp']:+.2f} | "
            f"PIT_59={b55['PIT_59']['delta_joint']['cagr_pp']:+.2f}/{b55['PIT_59']['delta_joint']['maxdd_pp']:+.2f} | "
            f"赢家损伤={fam['worst_winner_loss_pct']:.2f}% | "
            f"高原票(攻/防)={fam['plateau_votes']['offensive']}/{fam['plateau_votes']['defensive']}/8"
        )


if __name__ == "__main__":
    main()
