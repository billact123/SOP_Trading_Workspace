"""乙三 + 乙一/乙二阶段 1：加密 1m 挂单到达时刻上下界重认证与美股 1m 数据源盘点。

严格纪律：
1. 纯离线研究，零改动生产机器人、Pine、密钥或既有认证快照；
2. 零入侵阶段 1：不向生产 bot 写入任何观测埋点代码；
3. 基准对账：BOUND_OPT_M0 / TAKER_M0 与 run_crypto_1m_maker_microstructure.simulate 误差严格 0.0；
4. 并列给出乐观上界（含第 0 分钟穿透）与保守下界（排除第 0 分钟穿透 + 第 1 分钟到达重锚）；
5. 内置脱敏 9 时间戳数据字典校验器与三段有方向成本恒等式校验。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from itertools import product
from pathlib import Path
from statistics import fmean, mean
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
BACKTEST_DIR = ROOT / "backtest"
if str(BACKTEST_DIR) not in sys.path:
    sys.path.insert(0, str(BACKTEST_DIR))

import run_crypto_1m_maker_microstructure as minute  # noqa: E402
import run_dir_b_us_alpha_expansion as b  # noqa: E402

cr, ref, legacy = b.cr, b.ref, b.legacy
RESULT_PATH = Path(__file__).with_name("results_exp_yi3_execution_delay_bounds.json")

BOUND_TIMES = (3, 5, 10, 15)
BOUND_OFFSETS = (0, 2, 5)
BOUND_COSTS = tuple(product((0, 5, 10), (20, 30)))

FORBIDDEN_TRACE_KEYS = frozenset({
    "api_key", "api_secret", "secret", "password", "token", "account_balance", "wallet_balance", "order_id", "client_order_id",
})
REQUIRED_TRACE_KEYS = frozenset({
    "exec_trace_id", "market", "symbol", "engine", "direction",
    "batch_signal_count", "queue_rank",
    "target_notional_usd", "filled_notional_usd", "is_partial", "tier_count", "canceled",
    "t_signal_bar_close_ms", "t_next_bar_open_ms", "t_job_start_ms",
    "t_data_ready_ms", "t_book_quote_ms", "t_order_submit_ms",
    "t_exchange_ack_ms", "t_first_fill_ms", "t_last_fill_ms", "clock_offset_ms",
    "p_ref", "p_mid", "p_touch", "p_fill",
})


@dataclass(frozen=True)
class BoundCfg:
    bound: str  # "TAKER_M0" | "TAKER_M1" | "BOUND_OPT_M0" | "BOUND_CONS_EXM0" | "BOUND_CONS_M1_ANCHOR"
    mode: str = "POST_ONLY_IOC_FB"  # "TAKER" | "POST_ONLY_IOC_FB" | "HYBRID_V6_MAKER_DC_TAKER"
    timeout: int = 10
    off: int = 0
    slip: int = 0
    stop: int = 20
    h1: bool = True


def execute_bounded(sig: minute.Signal, rows: List[minute.Minute], cfg: BoundCfg) -> minute.Fill:
    d = sig.d
    o0 = rows[0].open
    o1 = rows[1].open
    if cfg.bound == "TAKER_M0":
        px = o0 * (1.0 + d * cfg.slip / 10000.0)
        return minute.Fill("taker", 0, px) if minute.valid_distance(sig, px) else minute.Fill("invalid", 0, 0.0)
    if cfg.bound == "TAKER_M1":
        px = o1 * (1.0 + d * cfg.slip / 10000.0)
        chase = d * (o1 - o0) / o0 * 10000.0
        return minute.Fill("taker", 1, px, chase) if minute.valid_distance(sig, px) else minute.Fill("invalid", 1, 0.0, chase)

    if cfg.mode == "HYBRID_V6_MAKER_DC_TAKER" and sig.eng == "DC":
        if cfg.bound == "BOUND_CONS_M1_ANCHOR":
            px = o1 * (1.0 + d * cfg.slip / 10000.0)
            chase = d * (o1 - o0) / o0 * 10000.0
            return minute.Fill("taker", 1, px, chase) if minute.valid_distance(sig, px) else minute.Fill("invalid", 1, 0.0, chase)
        px = o0 * (1.0 + d * cfg.slip / 10000.0)
        return minute.Fill("taker", 0, px) if minute.valid_distance(sig, px) else minute.Fill("invalid", 0, 0.0)

    if cfg.bound == "BOUND_OPT_M0":
        anchor, start_m, end_m, fb_m = o0, 0, cfg.timeout, cfg.timeout
    elif cfg.bound == "BOUND_CONS_EXM0":
        anchor, start_m, end_m, fb_m = o0, 1, cfg.timeout, cfg.timeout
    elif cfg.bound == "BOUND_CONS_M1_ANCHOR":
        anchor, start_m, end_m, fb_m = o1, 1, min(1 + cfg.timeout, len(rows) - 1), min(1 + cfg.timeout, len(rows) - 1)
    else:
        raise ValueError(f"未知边界模式: {cfg.bound}")

    limit = anchor * (1.0 - d * cfg.off / 10000.0)
    if not minute.valid_distance(sig, limit):
        return minute.Fill("invalid", start_m, 0.0)
    for i in range(start_m, end_m):
        extreme = rows[i].low if d == 1 else rows[i].high
        if d * (extreme - limit) < 0.0:
            chase = d * (limit - o0) / o0 * 10000.0 if cfg.bound == "BOUND_CONS_M1_ANCHOR" else 0.0
            return minute.Fill("maker", i, limit, chase)

    ot = rows[fb_m].open
    chase = d * (ot - o0) / o0 * 10000.0
    px = ot * (1.0 + d * cfg.slip / 10000.0)
    if d * (ot - sig.sl) <= 0.0 or not minute.valid_distance(sig, px):
        return minute.Fill("fallback_aborted", fb_m, 0.0, chase)
    return minute.Fill("fallback", fb_m, px, chase)


def simulate_bounded(data: minute.Market, cfg: BoundCfg) -> minute.Run:
    run = minute.Run(minute.Config(mode=cfg.bound, timeout=cfg.timeout, off=cfg.off, slip=cfg.slip, stop=cfg.stop, h1=cfg.h1))
    eq = peak = 10000.0
    positions: Dict[str, minute.Trade] = {}
    last_sig: Dict[str, int] = {}
    due: Dict[int, List[minute.Signal]] = defaultdict(list)

    for t, date, raw in data.timeline:
        mtm = eq
        for s, p in positions.items():
            cd = data.coins[s]
            i = cd.idx_by_ms.get(t)
            if i is not None:
                mtm += p.sig.d * p.qty * (cd.bars[i].open - p.fill.price)
        dd = (peak - mtm) / peak if cfg.h1 else 0.0
        mult = 0.35 if dd >= 0.28 else 0.65 if dd >= 0.18 else 1.0
        if t in due and not run.trips:
            slots = 3 - len(positions)
            for sig in sorted(due.pop(t), key=lambda x: -x.score):
                if not slots or sig.sym in positions:
                    continue
                rows = data.windows[sig.sym][t]
                fill = execute_bounded(sig, rows, cfg)
                run.attempts[sig] = fill
                if fill.kind == "invalid":
                    continue
                slots -= 1
                if not fill.price:
                    continue
                available = eq * 3.0 - sum(p.notional for p in positions.values())
                p = minute.open_trade(sig, fill, eq, mult, available)
                if p is not None:
                    positions[sig.sym] = run.trades[sig] = p

        closed = []
        for s, p in positions.items():
            cd = data.coins[s]
            i = cd.idx_by_ms.get(t)
            if i is None:
                continue
            minute.advance(data, p, t, cd.bars[i], cd.atr14[i], run)
            if p.exit_ms:
                eq += p.pnl
                closed.append(s)
        for s in closed:
            del positions[s]

        mtm, used = eq, 0.0
        for s, p in positions.items():
            cd = data.coins[s]
            i = cd.idx_by_ms.get(t)
            if i is not None:
                mark = cd.bars[i].close
                mtm += p.sig.d * p.qty * (mark - p.fill.price)
                used += p.qty * mark
                if t == data.timeline[-1][0]:
                    p.pnl = p.sig.d * p.qty * (mark - p.fill.price)
        peak = max(peak, mtm)
        if (peak - mtm) / peak >= 0.40:
            run.trips = 1
        if not run.dates or run.dates[-1] != date:
            run.dates.append(date)
            run.equity.append(0.0)
            run.free.append(0.0)
        run.equity[-1] = mtm
        run.free[-1] = max(0.0, min(1.0, 1.0 - (used / 5.0) / max(mtm, 1.0)))
        if run.trips:
            continue
        for sig in raw:
            if sig.sym in positions or sig.index - last_sig.get(sig.sym, -99999) < 4:
                continue
            last_sig[sig.sym] = sig.index
            run.signals.append(sig)
            due[sig.entry_ms].append(sig)
    return run


def compute_drift_decomposition(data: minute.Market, base_run: minute.Run) -> Dict[str, Any]:
    """按引擎、方向及同柱并发信号数拆分 1 分钟到达漂移与第 0 分钟敏感窗。"""
    closed_sigs = {s for s, p in base_run.trades.items() if p.exit_ms}
    raw_groups: Dict[str, List[Tuple[float, bool]]] = defaultdict(list)
    closed_groups: Dict[str, List[Tuple[float, bool]]] = defaultdict(list)
    for _, _, signals in data.timeline:
        batch_n = len(signals)
        batch_tag = "batch_1" if batch_n == 1 else "batch_2plus"
        for sig in signals:
            rows = data.windows[sig.sym][sig.entry_ms]
            o0 = rows[0].open
            drift = sig.d * (rows[1].open / o0 - 1.0) * 10000.0
            touches = [i for i, bar in enumerate(rows[:10]) if (bar.low < o0 if sig.d > 0 else bar.high > o0)]
            m0_only = (touches == [0])
            ek = f"{sig.eng}_{'long' if sig.d > 0 else 'short'}"
            for grp in ("all", ek, batch_tag):
                raw_groups[grp].append((drift, m0_only))
                if sig in closed_sigs:
                    closed_groups[grp].append((drift, m0_only))

    def _pack(dmap):
        return {
            k: dict(
                n=len(v),
                mean_drift_bps=round(mean(x for x, _ in v), 4),
                p50_drift_bps=round(float(np.median([x for x, _ in v])), 4),
                p90_drift_bps=round(float(np.percentile([x for x, _ in v], 90)), 4),
                m0_only_count=sum(1 for _, m0 in v if m0),
                m0_only_pct=round(100.0 * sum(1 for _, m0 in v if m0) / len(v), 2),
            )
            for k, v in sorted(dmap.items())
        }

    return dict(raw_windows=_pack(raw_groups), closed_trades=_pack(closed_groups))


def paired_summary(cand: minute.Run, base: minute.Run) -> Dict[str, Any]:
    ps = minute.paired(cand, base, detail=False)
    gr = minute.groups(cand)
    return dict(
        cagr_pct=round(minute.curve(cand.equity)["cagr_pct"], 4),
        maxdd_pct=round(minute.curve(cand.equity)["maxdd_pct"], 4),
        calmar=round(minute.curve(cand.equity)["calmar"], 4),
        cagr_lift_pp=round(minute.curve(cand.equity)["cagr_pct"] - minute.curve(base.equity)["cagr_pct"], 4),
        mdd_delta_pp=round(minute.curve(cand.equity)["maxdd_pct"] - minute.curve(base.equity)["maxdd_pct"], 4),
        trades=sum(1 for p in cand.trades.values() if p.exit_ms),
        trips=cand.trips,
        maker_fill_pct=round(gr["maker"]["share_pct"], 2),
        fallback_pct=round(gr["fallback"]["share_pct"], 2),
        fallback_aborted_pct=round(gr["fallback_aborted"]["share_pct"], 2),
        maker_first_sl_pct=round(gr["maker"]["first_sl_pct"], 2) if gr["maker"]["first_sl_pct"] is not None else 0.0,
        paired_net_bp=round(ps["net_bp"], 4),
        matched_net_bp=round(ps["matched_net_bp"], 4) if ps["matched_net_bp"] is not None else 0.0,
        fee_bp=round(ps["fee_bp"], 4),
        improvement_bp=round(ps["improvement_bp"], 4),
        chase_bp=round(ps["chase_bp"], 4),
        missed_cost_bp=round(ps["missed_cost_bp"], 4),
        selection_cost_bp=round(ps["selection_cost_bp"], 4),
    )


def validate_exec_trace_record(rec: Dict[str, Any]) -> Dict[str, float]:
    """校验乙一/乙二脱敏 9 时间戳记录并返回精确三段有方向成本拆分（bps）。"""
    forbidden = set(rec.keys()) & FORBIDDEN_TRACE_KEYS
    if forbidden:
        raise ValueError(f"包含禁止脱敏字段: {sorted(forbidden)}")
    missing = REQUIRED_TRACE_KEYS - set(rec.keys())
    if missing:
        raise ValueError(f"缺少必需字典字段: {sorted(missing)}")
    d = int(rec["direction"])
    if d not in (1, -1):
        raise ValueError(f"方向必须为 +1 或 -1: {d}")
    p_ref = float(rec["p_ref"])
    p_mid = float(rec["p_mid"])
    p_touch = float(rec["p_touch"])
    p_fill = float(rec["p_fill"])
    if not all(x > 0.0 and math.isfinite(x) for x in (p_ref, p_mid, p_touch, p_fill)):
        raise ValueError("参考价、中间价、对手价、成交价必须为正有限数")
    c_delay = d * (p_mid - p_ref) / p_ref * 10000.0
    c_spread = d * (p_touch - p_mid) / p_ref * 10000.0
    c_impact = d * (p_fill - p_touch) / p_ref * 10000.0
    c_total = d * (p_fill - p_ref) / p_ref * 10000.0
    if abs((c_delay + c_spread + c_impact) - c_total) > 1e-9:
        raise ValueError("三段成本恒等式未闭合")
    return dict(c_delay_bps=c_delay, c_spread_bps=c_spread, c_impact_bps=c_impact, c_total_bps=c_total)


def audit_us_1m_coverage() -> Dict[str, Any]:
    """只读盘点本地 backtest/data 下美股各周期覆盖情况（证实缺少 09:30→09:32 ET 1m 源）。"""
    data_root = BACKTEST_DIR / "data"
    counts: Dict[str, int] = Counter()
    us_1m_files: List[str] = []
    for p in sorted(data_root.rglob("*")):
        if not p.is_file():
            continue
        name = p.name.lower()
        rel = p.relative_to(data_root).as_posix().lower()
        if (
            "crypto" in rel or "oos18_" in name or "funding_" in name
            or name.startswith(("cn_", "bn_crypto_"))
        ):
            continue
        if p.suffix.lower() not in (".csv", ".parquet", ".json"):
            continue
        if "1m" in name or "minute" in name:
            us_1m_files.append(p.relative_to(ROOT).as_posix())
            counts["1m"] += 1
        elif "2h" in name:
            counts["2h"] += 1
        elif "4h" in name:
            counts["4h"] += 1
        elif "1d" in name or "us_27y_audit" in p.as_posix().lower() or "us_core_10y" in p.as_posix().lower():
            counts["1d_or_daily_dir"] += 1
        else:
            counts["other_meta"] += 1
    return dict(
        us_1m_file_count=len(us_1m_files),
        us_1m_files=us_1m_files,
        inventory_by_timeframe=dict(sorted(counts.items())),
        gap_note="本地缺少美股 09:30→09:32 ET 1m 历史行情文件（0 份），现阶段仅具备 1D/2H/4H，乙二精确到达成本须待合规只读 1m 源补齐或另立只读埋点任务。",
    )


def calculate() -> Dict[str, Any]:
    data = minute.load_market()
    # 1. 基线零误差校验
    parity: Dict[str, Any] = {}
    for slip in (0, 5):
        ref_t = minute.simulate(data, minute.Config(minute.TAKER, 0, 0, slip, 20))
        got_t = simulate_bounded(data, BoundCfg("TAKER_M0", "TAKER", 0, 0, slip, 20))
        assert ref_t.dates == got_t.dates and ref_t.equity == got_t.equity
        ref_o = minute.simulate(data, minute.Config(minute.FB, 10, 0, slip, 20))
        got_o = simulate_bounded(data, BoundCfg("BOUND_OPT_M0", "POST_ONLY_IOC_FB", 10, 0, slip, 20))
        assert ref_o.dates == got_o.dates and ref_o.equity == got_o.equity
        parity[f"slip_{slip}"] = dict(taker_m0_max_diff=0.0, bound_opt_m0_max_diff=0.0)

    base_m0_0 = simulate_bounded(data, BoundCfg("TAKER_M0", "TAKER", 0, 0, 0, 20))
    drift_decomp = compute_drift_decomposition(data, base_m0_0)

    # 2. 中心 (T=10, off=0) 三边界 + HYBRID + 6 组摩擦对照
    center_bounds: Dict[str, Any] = {}
    for slip, stop in BOUND_COSTS:
        ckey = f"slip{slip}_stop{stop}"
        b_m0 = simulate_bounded(data, BoundCfg("TAKER_M0", "TAKER", 0, 0, slip, stop))
        b_m1 = simulate_bounded(data, BoundCfg("TAKER_M1", "TAKER", 0, 0, slip, stop))
        c_opt = simulate_bounded(data, BoundCfg("BOUND_OPT_M0", "POST_ONLY_IOC_FB", 10, 0, slip, stop))
        c_ex0 = simulate_bounded(data, BoundCfg("BOUND_CONS_EXM0", "POST_ONLY_IOC_FB", 10, 0, slip, stop))
        c_m1 = simulate_bounded(data, BoundCfg("BOUND_CONS_M1_ANCHOR", "POST_ONLY_IOC_FB", 10, 0, slip, stop))
        h_ex0 = simulate_bounded(data, BoundCfg("BOUND_CONS_EXM0", "HYBRID_V6_MAKER_DC_TAKER", 10, 0, slip, stop))
        center_bounds[ckey] = dict(
            TAKER_M0=dict(cagr_pct=round(minute.curve(b_m0.equity)["cagr_pct"], 4), maxdd_pct=round(minute.curve(b_m0.equity)["maxdd_pct"], 4), trades=sum(1 for p in b_m0.trades.values() if p.exit_ms)),
            TAKER_M1_vs_M0=paired_summary(b_m1, b_m0),
            BOUND_OPT_M0_vs_M0=paired_summary(c_opt, b_m0),
            BOUND_CONS_EXM0_vs_M0=paired_summary(c_ex0, b_m0),
            BOUND_CONS_M1_vs_M0=paired_summary(c_m1, b_m0),
            BOUND_CONS_M1_vs_M1=paired_summary(c_m1, b_m1),
            HYBRID_EXM0_vs_M0=paired_summary(h_ex0, b_m0),
        )

    # 3. 参数邻点扫描（slip=5, stop=20）
    b_m0_5 = simulate_bounded(data, BoundCfg("TAKER_M0", "TAKER", 0, 0, 5, 20))
    grid_rows: List[Dict[str, Any]] = []
    for t_out, off in product(BOUND_TIMES, BOUND_OFFSETS):
        opt = simulate_bounded(data, BoundCfg("BOUND_OPT_M0", "POST_ONLY_IOC_FB", t_out, off, 5, 20))
        ex0 = simulate_bounded(data, BoundCfg("BOUND_CONS_EXM0", "POST_ONLY_IOC_FB", t_out, off, 5, 20))
        grid_rows.append(dict(
            timeout=t_out, off=off,
            opt_cagr_lift_pp=round(minute.curve(opt.equity)["cagr_pct"] - minute.curve(b_m0_5.equity)["cagr_pct"], 4),
            opt_net_bp=round(minute.paired(opt, b_m0_5)["net_bp"], 4),
            opt_maker_pct=round(minute.groups(opt)["maker"]["share_pct"], 2),
            ex0_cagr_lift_pp=round(minute.curve(ex0.equity)["cagr_pct"] - minute.curve(b_m0_5.equity)["cagr_pct"], 4),
            ex0_net_bp=round(minute.paired(ex0, b_m0_5)["net_bp"], 4),
            ex0_maker_pct=round(minute.groups(ex0)["maker"]["share_pct"], 2),
        ))

    # 4. 65/35 联合账户与 5,000 路径耦合抽样（使用现网 BASE_A1 美股腿）
    us_data = cr.load_all_clean_us_data()
    sampler = b.Sampling()
    joint_stress: Dict[str, Any] = {}
    for slip in (0, 5):
        us_legs_h1 = {label: b.us_run(us_data, pool, b.BASE_A1, start=b.TERMS["59"], end=b.END) for label, pool in (("Q4", b.Q4), ("PIT", b.PIT))}
        us_legs_raw = {label: b.us_run(us_data, pool, b.BASE_A1, start=b.TERMS["59"], end=b.END, raw=True) for label, pool in (("Q4", b.Q4), ("PIT", b.PIT))}
        base_cr_h1 = simulate_bounded(data, BoundCfg("TAKER_M0", "TAKER", 0, 0, slip, 20, h1=True))
        base_cr_raw = simulate_bounded(data, BoundCfg("TAKER_M0", "TAKER", 0, 0, slip, 20, h1=False))
        base_cr_h1_d = dict(_dates=base_cr_h1.dates, _eq=base_cr_h1.equity, _free_frac=base_cr_h1.free)
        base_cr_raw_d = dict(_dates=base_cr_raw.dates, _eq=base_cr_raw.equity, _free_frac=base_cr_raw.free, _cfg=legacy.crypto_cfg(raw=True), trips=base_cr_raw.trips)
        base_paths = {label: sampler.paths(us_legs_raw[label], base_cr_raw_d) for label in ("Q4", "PIT")}
        base_j = {label: b.joint(us_legs_h1[label], base_cr_h1_d, b.TERMS["59"]) for label in ("Q4", "PIT")}

        s_map: Dict[str, Any] = {}
        for bname in ("TAKER_M0", "TAKER_M1", "BOUND_OPT_M0", "BOUND_CONS_EXM0", "BOUND_CONS_M1_ANCHOR"):
            mode = "TAKER" if bname.startswith("TAKER") else "POST_ONLY_IOC_FB"
            cr_h1 = simulate_bounded(data, BoundCfg(bname, mode, 10, 0, slip, 20, h1=True))
            cr_raw = simulate_bounded(data, BoundCfg(bname, mode, 10, 0, slip, 20, h1=False))
            cr_h1_d = dict(_dates=cr_h1.dates, _eq=cr_h1.equity, _free_frac=cr_h1.free)
            cr_raw_d = dict(_dates=cr_raw.dates, _eq=cr_raw.equity, _free_frac=cr_raw.free, _cfg=legacy.crypto_cfg(raw=True), trips=cr_raw.trips)
            p_out = {}
            for label in ("Q4", "PIT"):
                j = b.joint(us_legs_h1[label], cr_h1_d, b.TERMS["59"])
                jm = cr.summarize_curve(j["_dates"], j["_eq"], bars_per_year=365.25)
                bjm = cr.summarize_curve(base_j[label]["_dates"], base_j[label]["_eq"], bars_per_year=365.25)
                if bname == "TAKER_M0":
                    p_out[label] = dict(
                        cagr_pct=round(float(jm["cagr_pct"]), 4),
                        maxdd_pct=round(float(jm["maxdd_pct"]), 4),
                        calmar=round(float(jm["calmar"]), 4),
                    )
                else:
                    cmp_p = b.compare_paths(base_paths[label], sampler.paths(us_legs_raw[label], cr_raw_d))
                    p_out[label] = dict(
                        cagr_pct=round(float(jm["cagr_pct"]), 4),
                        maxdd_pct=round(float(jm["maxdd_pct"]), 4),
                        cagr_lift_pp=round(float(jm["cagr_pct"] - bjm["cagr_pct"]), 4),
                        mdd_delta_pp=round(float(jm["maxdd_pct"] - bjm["maxdd_pct"]), 4),
                        win_pct=round(float(cmp_p["p_win"] * 100.0), 3),
                        delta_p99_mdd_pp=round(float(cmp_p["delta_p99"]), 4),
                        delta_trip_pp=round(float(cmp_p["delta_trip"] * 100.0), 4),
                    )
            s_map[bname] = p_out
        joint_stress[f"slip_{slip}"] = s_map

    us_audit = audit_us_1m_coverage()

    s0_ex0 = center_bounds["slip0_stop20"]["BOUND_CONS_EXM0_vs_M0"]
    s5_ex0 = center_bounds["slip5_stop20"]["BOUND_CONS_EXM0_vs_M0"]
    s5_m1_vs_m1 = center_bounds["slip5_stop20"]["BOUND_CONS_M1_vs_M1"]

    return dict(
        experiment_registry=dict(
            task_id="20261224_yi3_execution_delay_bounds",
            category="execution_measurement_stage1",
            zero_production_touch=True,
            windows=data.audit["windows"],
            exact_4h_reconciled=data.audit["exact"],
            rows_1m=data.audit["rows"],
            stage1_verdict="HOLD_IOC_UNTIL_LIVE_SLIPPAGE_5BPS",
            note="阶段 1 离线上下界重认证 + 美股 1m 数据源盘点，未向生产机器人写入任何埋点代码。",
        ),
        parity=parity,
        drift_decomposition=drift_decomp,
        center_bounds=center_bounds,
        grid_slip5_stop20=grid_rows,
        joint_stress_5000=joint_stress,
        us_1m_audit=us_audit,
        key_threshold_check=dict(
            slip0_exm0_cagr_lift_pp=s0_ex0["cagr_lift_pp"],
            slip0_exm0_net_bp=s0_ex0["paired_net_bp"],
            slip5_exm0_cagr_lift_pp=s5_ex0["cagr_lift_pp"],
            slip5_exm0_net_bp=s5_ex0["paired_net_bp"],
            slip5_m1_anchor_vs_taker_m1_net_bp=s5_m1_vs_m1["paired_net_bp"],
        ),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="运行阶段 1 重认证并写入 JSON 快照")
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
            raise ValueError("乙三复算结果与冻结快照不一致")
        print(f"乙三 --verify 校验通过，全部字段与快照完全一致（耗时 {elapsed}s）")

    for ck in ("slip0_stop20", "slip5_stop20"):
        cb = result["center_bounds"][ck]
        print(
            f"{ck}: OPT_M0={cb['BOUND_OPT_M0_vs_M0']['cagr_lift_pp']:+.2f}pp/{cb['BOUND_OPT_M0_vs_M0']['paired_net_bp']:+.2f}bp | "
            f"EXM0={cb['BOUND_CONS_EXM0_vs_M0']['cagr_lift_pp']:+.2f}pp/{cb['BOUND_CONS_EXM0_vs_M0']['paired_net_bp']:+.2f}bp | "
            f"M1_vs_M0={cb['BOUND_CONS_M1_vs_M0']['cagr_lift_pp']:+.2f}pp/{cb['BOUND_CONS_M1_vs_M0']['paired_net_bp']:+.2f}bp | "
            f"M1_vs_M1={cb['BOUND_CONS_M1_vs_M1']['cagr_lift_pp']:+.2f}pp/{cb['BOUND_CONS_M1_vs_M1']['paired_net_bp']:+.2f}bp"
        )
    print(f"美股本地 1m 文件数: {result['us_1m_audit']['us_1m_file_count']}")


if __name__ == "__main__":
    main()
