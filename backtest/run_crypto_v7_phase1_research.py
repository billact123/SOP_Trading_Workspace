"""Phase 1：加密 SOP_Crypto_v7 深化研究（C1 同向拥挤风控 + C2 降频提质抗滑点 + C3 8H资金费率与多空不对称）。

严格只读研究脚本：
- 零改动任何 bot/ 或 pine/ 生产代码；
- 启动时自动断言 V0_BASE 与 results_deployed_ef3b079_master.json 100% 一致，且全部运行 LookaheadViolations == 0；
- 统一按「65% 稳健提效（卡尔玛/夏普/回撤/水下期/40bp抗滑点）+ 35% 收益扩张」与五重反过拟合门禁评判 Go / No-Go。
"""
from __future__ import annotations

import bisect
import json
import math
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backtest.run_deployed_ef3b079_master_backtest import (  # noqa: E402
    CORE6,
    D4_DIR,
    FUND_DIR,
    OOS6,
    boot_paths,
    load4h,
    load_funding,
    summarize_daily_curve,
)
from bot.core.strategy_crypto_v7 import Bar4H, CoinPrecomputed, _atr, aggregate_utc_daily  # noqa: E402


@dataclass
class CryptoExpCfg:
    code: str
    group: str
    label: str
    # 基础风控（默认对齐 ef3b079）
    risk_pct: float = 0.0143
    fee_side: float = 0.0005
    sl_slip: float = 0.0020
    dd_throttle: bool = True
    d1: float = 0.18
    d2: float = 0.28
    m1: float = 0.65
    m2: float = 0.35
    breaker_dd: float = 0.40
    # C1: 同向拥挤与组合风控
    max_same_dir: int = 3
    same_dir_scales: Tuple[float, float, float] = (1.0, 1.0, 1.0)  # 同向第1/2/3槽风险缩放
    loss_cooldown_bars: int = 4  # 止损后同币冷却4H根数（基准4）
    btc_atr_low_thr: float = 0.0  # >0 时启用低波减速（如 0.020）
    btc_atr_high_thr: float = 0.0  # >0 时启用高波减速（如 0.060）
    btc_vol_risk_mult: float = 0.70
    # C2: 降频提质与抗滑点
    dc_len: int = 40
    dc_min_adx: float = 0.0
    dc_vol_mult: float = 1.2
    dc_trail_long: float = 3.5
    dc_trail_short: float = 3.5
    dc_be_r: float = 0.0  # >0 时浮盈达此 R 后收盘移保本 (+0.10R)
    dc_max_slots: int = 3
    dc_risk_mult: float = 1.0
    # C3: 真实 8H 资金费率与多空不对称
    fund_mode: str = "NONE"  # NONE | LAST_SKIP | AVG3_SKIP | AVG3_SCALE
    fund_thr: float = 0.0005  # 0.05% per 8h
    fund_scale_mult: float = 0.50
    short_risk_mult: float = 1.0


def build_btc_daily_atrpct_map(btc_bars_4h: List[Bar4H]) -> Dict[int, float]:
    """构建严格因果的 BTC 日线 ATR14/Close 映射：key 为 4H 柱的 utc_key，值取严格早于当日的最后已收盘日线。"""
    btc_1d = aggregate_utc_daily(btc_bars_4h)
    atr14 = _atr(btc_1d, 14)
    day_keys = [b.utc_key for b in btc_1d]
    day_atrp = [
        (atr14[i] / btc_1d[i].close) if (not math.isnan(atr14[i]) and btc_1d[i].close > 0) else math.nan
        for i in range(len(btc_1d))
    ]
    out: Dict[int, float] = {}
    unique_4h_keys = sorted({b.utc_key for b in btc_bars_4h})
    j = -1
    for dk in unique_4h_keys:
        while j + 1 < len(day_keys) and day_keys[j + 1] < dk:
            j += 1
        out[dk] = day_atrp[j] if j >= 0 else math.nan
    return out


def get_causal_funding_stat(
    funding_by_sym: Dict[str, Tuple[List[int], List[float]]],
    sym: str,
    signal_close_ms: int,
    n_periods: int = 1,
) -> Optional[float]:
    """严格因果查询信号柱收盘前已结算的最近 n_periods 期 8H 资金费率均值。"""
    fs = funding_by_sym.get(sym)
    if not fs:
        return None
    times, rates = fs
    if not times:
        return None
    idx = bisect.bisect_right(times, signal_close_ms) - 1
    if idx < 0:
        return None
    # 防止资金费率表过旧（超过 24 小时视为无有效实时费率）
    if signal_close_ms - times[idx] > 24 * 3600 * 1000:
        return None
    start = max(0, idx - n_periods + 1)
    window = rates[start : idx + 1]
    return sum(window) / len(window) if window else None


def slice_daily_period(dates: List[str], eq: List[float], start_d: str, end_d: str) -> Dict[str, Any]:
    sub_d: List[str] = []
    sub_e: List[float] = []
    for d, v in zip(dates, eq):
        if start_d <= d <= end_d:
            sub_d.append(d)
            sub_e.append(v)
    if len(sub_e) < 10:
        return {}
    return summarize_daily_curve(sub_d, sub_e, bars_per_year=365.25)


def run_crypto_exp(
    coins_cache: Dict[int, Dict[str, CoinPrecomputed]],
    btc_atrp_by_day: Dict[int, float],
    funding_by_sym: Dict[str, Tuple[List[int], List[float]]],
    all_ts: List[int],
    end_ms: int,
    cfg: CryptoExpCfg,
) -> Dict[str, Any]:
    coins = coins_cache[cfg.dc_len]

    eq = 10000.0
    peak = eq
    latched = False
    trips = 0
    trades = 0
    wins = 0
    gross_win = 0.0
    gross_loss = 0.0
    total_funding = 0.0
    open_map: Dict[str, Dict[str, Any]] = {}
    pending: List[Dict[str, Any]] = []
    last_sig: Dict[str, int] = {}
    last_loss_bar: Dict[str, int] = {}
    t1_bars = 0
    t2_bars = 0
    sum_margin_util = 0.0
    eng_stats = {"V6": {"trades": 0, "wins": 0, "pnl": 0.0}, "DC": {"trades": 0, "wins": 0, "pnl": 0.0}}
    dir_stats = {"LONG": {"trades": 0, "wins": 0, "pnl": 0.0}, "SHORT": {"trades": 0, "wins": 0, "pnl": 0.0}}
    daily_eq: Dict[str, float] = {}
    daily_free_frac: Dict[str, float] = {}
    bars_4h_eq: List[float] = []
    lookahead_violations = 0

    cur_consec_losses = 0
    max_consec_losses = 0
    multi_sl_bars = 0  # 同一根 4H 内 >=2 笔同方向同时止损的次数
    filtered_by_rule = 0

    def funding_of(sym: str, entry_ms: int, exit_ms: int, direction: int, notional: float) -> float:
        fs = funding_by_sym.get(sym)
        if not fs:
            return 0.0
        times, rates = fs
        i = bisect.bisect_right(times, entry_ms)
        sr = 0.0
        while i < len(times) and times[i] <= exit_ms:
            sr += rates[i]
            i += 1
        return (notional * sr) if direction == 1 else (-notional * sr)

    for ts in all_ts:
        cur_mtm = eq
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                cur_mtm += p["dir"] * p["qty"] * (cd.b4h[bi].open - p["entry"])
        risk_mult = 1.0
        if cfg.dd_throttle and peak > 0 and (not latched):
            dd_now = (peak - cur_mtm) / peak
            if dd_now >= cfg.d2:
                risk_mult = cfg.m2
                t2_bars += 1
            elif dd_now >= cfg.d1:
                risk_mult = cfg.m1
                t1_bars += 1

        # 1) 执行到期挂单（次根开盘成交）
        if pending and (not latched):
            due = sorted([p for p in pending if p["entry_ms"] == ts], key=lambda x: -x["score"])
            pending = [p for p in pending if p["entry_ms"] > ts]
            for c in due:
                if c["sym"] in open_map or len(open_map) >= 3:
                    continue
                d = c["dir"]
                same_dir_cnt = sum(1 for op in open_map.values() if op["dir"] == d)
                if same_dir_cnt >= cfg.max_same_dir:
                    filtered_by_rule += 1
                    continue
                if c["eng"] == "DC":
                    dc_cnt = sum(1 for op in open_map.values() if op["eng"] == "DC")
                    if dc_cnt >= cfg.dc_max_slots:
                        filtered_by_rule += 1
                        continue
                ent = c["entry_open"]
                dist = (ent - c["sl"]) if d == 1 else (c["sl"] - ent)
                if dist <= 0 or dist < 0.5 * c["atr"] or dist > 5.0 * c["atr"]:
                    continue
                cur_not = sum(p["notional"] for p in open_map.values())
                avail = eq * 3.0 - cur_not
                if avail <= 50:
                    continue

                dir_scale = cfg.same_dir_scales[min(same_dir_cnt, 2)]
                eng_scale = cfg.dc_risk_mult if c["eng"] == "DC" else 1.0
                side_scale = cfg.short_risk_mult if d == -1 else 1.0
                sig_scale = c.get("sig_scale", 1.0)
                eff_risk_pct = cfg.risk_pct * risk_mult * dir_scale * eng_scale * side_scale * sig_scale

                r_usd = eq * eff_risk_pct
                raw_not = (r_usd / dist) * ent
                cap = min(eq * 0.714, avail)
                notional = min(raw_not, cap)
                qty = notional / ent
                if qty <= 0 or notional < 20:
                    continue
                tp = (ent + d * c["tp_mult"] * dist) if c["tp_mult"] > 0 else 0.0
                open_map[c["sym"]] = {
                    "sym": c["sym"],
                    "eng": c["eng"],
                    "dir": d,
                    "entry_ms": ts,
                    "entry": ent,
                    "init_dist": dist,
                    "cur_sl": c["sl"],
                    "qty": qty,
                    "notional": notional,
                    "tp": tp,
                    "trail": c["trail_atr"],
                    "peak": ent,
                    "be_armed": False,
                }

        # 2) 盘中 SL / TP 与收盘后追踪止损/保本更新
        to_close: List[str] = []
        sl_dirs_this_bar: Dict[int, int] = {1: 0, -1: 0}
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is None:
                continue
            bar = cd.b4h[bi]
            closed = is_sl = False
            ex = 0.0
            if p["dir"] == 1:
                if bar.open <= p["cur_sl"]:
                    ex, closed, is_sl = bar.open, True, True
                elif bar.low <= p["cur_sl"]:
                    ex, closed, is_sl = p["cur_sl"], True, True
                elif p["tp"] > 0 and bar.high >= p["tp"]:
                    ex, closed = (bar.open if bar.open >= p["tp"] else p["tp"]), True
                elif p["trail"] > 0 and not math.isnan(cd.h_atr14[bi]):
                    if bar.high > p["peak"]:
                        p["peak"] = bar.high
                    tr = p["peak"] - p["trail"] * cd.h_atr14[bi]
                    if cfg.dc_be_r > 0 and (p["peak"] - p["entry"]) >= cfg.dc_be_r * p["init_dist"]:
                        be_px = p["entry"] + 0.10 * p["init_dist"]
                        if be_px > tr:
                            tr = be_px
                        p["be_armed"] = True
                    if tr > p["cur_sl"]:
                        p["cur_sl"] = tr
            else:
                if bar.open >= p["cur_sl"]:
                    ex, closed, is_sl = bar.open, True, True
                elif bar.high >= p["cur_sl"]:
                    ex, closed, is_sl = p["cur_sl"], True, True
                elif p["tp"] > 0 and bar.low <= p["tp"]:
                    ex, closed = (bar.open if bar.open <= p["tp"] else p["tp"]), True
                elif p["trail"] > 0 and not math.isnan(cd.h_atr14[bi]):
                    if bar.low < p["peak"]:
                        p["peak"] = bar.low
                    tr = p["peak"] + p["trail"] * cd.h_atr14[bi]
                    if cfg.dc_be_r > 0 and (p["entry"] - p["peak"]) >= cfg.dc_be_r * p["init_dist"]:
                        be_px = p["entry"] - 0.10 * p["init_dist"]
                        if be_px < tr:
                            tr = be_px
                        p["be_armed"] = True
                    if tr < p["cur_sl"]:
                        p["cur_sl"] = tr
            if closed:
                if is_sl:
                    ex = ex * (1.0 - cfg.sl_slip) if p["dir"] == 1 else ex * (1.0 + cfg.sl_slip)
                    sl_dirs_this_bar[p["dir"]] += 1
                gross = p["dir"] * p["qty"] * (ex - p["entry"])
                fees = p["qty"] * (p["entry"] + ex) * cfg.fee_side
                fund = funding_of(sym, p["entry_ms"], bar.close_time_ms, p["dir"], p["notional"])
                net_pnl = gross - fees - fund
                eq += net_pnl
                total_funding += fund
                trades += 1
                if net_pnl > 0:
                    wins += 1
                    gross_win += net_pnl
                    cur_consec_losses = 0
                else:
                    gross_loss += abs(net_pnl)
                    cur_consec_losses += 1
                    if cur_consec_losses > max_consec_losses:
                        max_consec_losses = cur_consec_losses
                    last_loss_bar[sym] = bi
                es = eng_stats[p["eng"]]
                es["trades"] += 1
                es["pnl"] += net_pnl
                if net_pnl > 0:
                    es["wins"] += 1
                ds_key = "LONG" if p["dir"] == 1 else "SHORT"
                ds_obj = dir_stats[ds_key]
                ds_obj["trades"] += 1
                ds_obj["pnl"] += net_pnl
                if net_pnl > 0:
                    ds_obj["wins"] += 1
                to_close.append(sym)

        if sl_dirs_this_bar[1] >= 2 or sl_dirs_this_bar[-1] >= 2:
            multi_sl_bars += 1
        for s in to_close:
            del open_map[s]

        # 3) 收盘盯市与熔断判定
        mtm = eq
        cur_not_close = 0.0
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                mtm += p["dir"] * p["qty"] * (cd.b4h[bi].close - p["entry"])
                cur_not_close += p["qty"] * cd.b4h[bi].close
        if mtm > peak:
            peak = mtm
        dd = (peak - mtm) / peak if peak > 0 else 0.0
        if (not latched) and cfg.breaker_dd > 0 and dd >= cfg.breaker_dd:
            latched = True
            trips += 1

        margin_used = cur_not_close / 5.0
        free_frac = max(0.0, mtm - margin_used) / max(mtm, 1e-9)
        sum_margin_util += (margin_used / max(mtm, 1e-9)) * 100.0
        bars_4h_eq.append(mtm)

        dt_str = datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        daily_eq[dt_str] = mtm
        daily_free_frac[dt_str] = free_frac

        # 4) 收盘信号生成（严格次根开盘成交）
        if latched:
            continue
        for sym, cd in coins.items():
            if sym in open_map:
                continue
            bi = cd.idx4h.get(ts)
            if bi is None or bi < 1 or bi + 1 >= len(cd.b4h):
                continue
            x = cd.b4h[bi]
            nxt = cd.b4h[bi + 1]
            if nxt.open_time_ms >= end_ms or x.is_weekend_utc or nxt.is_weekend_utc:
                continue
            if nxt.open_time_ms <= x.open_time_ms:
                lookahead_violations += 1
            if sym in last_sig and (bi - last_sig[sym] < 4):
                continue
            if cfg.loss_cooldown_bars > 4 and sym in last_loss_bar and (bi - last_loss_bar[sym] < cfg.loss_cooldown_bars):
                filtered_by_rule += 1
                continue

            atr = cd.h_atr14[bi]
            if math.isnan(atr) or atr <= 0 or math.isnan(cd.h_e200[bi]):
                continue
            d = 0
            sl = tp_m = tr_a = 0.0
            eng = "V6"
            if (
                not math.isnan(cd.h_bb_m[bi])
                and not math.isnan(cd.h_bb_s[bi])
                and not math.isnan(cd.h_rsi7[bi])
                and not math.isnan(cd.h_rsi7[bi - 1])
                and abs(x.close - x.open) <= 2.2 * atr
                and (1.8 * cd.h_bb_s[bi] / atr) >= 1.6
                and not math.isnan(cd.h_day_adx14[bi])
                and cd.h_day_adx14[bi] >= 25.0
            ):
                t_l = (not cd.h_day_ready[bi]) or cd.h_day_bull[bi]
                t_s = (not cd.h_day_ready[bi]) or cd.h_day_bear[bi]
                lo, hi = cd.h_bb_m[bi] - 1.8 * cd.h_bb_s[bi], cd.h_bb_m[bi] + 1.8 * cd.h_bb_s[bi]
                lo1, hi1 = cd.h_bb_m[bi - 1] - 1.8 * cd.h_bb_s[bi - 1], cd.h_bb_m[bi - 1] + 1.8 * cd.h_bb_s[bi - 1]
                e_l = (x.low <= lo or cd.b4h[bi - 1].low <= lo1) and min(cd.h_rsi7[bi], cd.h_rsi7[bi - 1]) <= 30.0
                e_s = (x.high >= hi or cd.b4h[bi - 1].high >= hi1) and max(cd.h_rsi7[bi], cd.h_rsi7[bi - 1]) >= 70.0
                if t_l and e_l and x.close > lo and x.close > x.open and cd.h_rsi7[bi] > cd.h_rsi7[bi - 1] and x.close >= cd.h_e200[bi]:
                    d, sl, tp_m, eng = 1, x.close - 2.0 * atr, 1.15, "V6"
                elif t_s and e_s and x.close < hi and x.close < x.open and cd.h_rsi7[bi] < cd.h_rsi7[bi - 1] and x.close <= cd.h_e200[bi]:
                    d, sl, tp_m, eng = -1, x.close + 2.0 * atr, 1.15, "V6"

            if d == 0 and not math.isnan(cd.hh40[bi]) and not math.isnan(cd.ll40[bi]):
                vol_ok = not math.isnan(cd.h_vol_sma20[bi]) and x.volume >= cfg.dc_vol_mult * cd.h_vol_sma20[bi]
                adx_ok = (cfg.dc_min_adx <= 0.0) or (not math.isnan(cd.h_day_adx14[bi]) and cd.h_day_adx14[bi] >= cfg.dc_min_adx)
                if vol_ok and adx_ok and cd.h_day_ready[bi]:
                    if cd.h_day_bull[bi] and x.close > cd.hh40[bi] and x.close > cd.h_e200[bi]:
                        d, sl, tr_a, eng = 1, x.close - 2.0 * atr, cfg.dc_trail_long, "DC"
                    elif cd.h_day_bear[bi] and x.close < cd.ll40[bi] and x.close < cd.h_e200[bi]:
                        d, sl, tr_a, eng = -1, x.close + 2.0 * atr, cfg.dc_trail_short, "DC"

            if d == 0:
                continue

            # C1: BTC 波动体制缩放（严格因果上一已收盘日线）
            sig_scale = 1.0
            if cfg.btc_atr_low_thr > 0 or cfg.btc_atr_high_thr > 0:
                ba = btc_atrp_by_day.get(x.utc_key, math.nan)
                if not math.isnan(ba):
                    if (cfg.btc_atr_low_thr > 0 and ba < cfg.btc_atr_low_thr) or (
                        cfg.btc_atr_high_thr > 0 and ba > cfg.btc_atr_high_thr
                    ):
                        sig_scale *= cfg.btc_vol_risk_mult

            # C3: 严格因果 8H 资金费率拥挤度过滤/缩放
            if cfg.fund_mode != "NONE":
                n_p = 1 if cfg.fund_mode == "LAST_SKIP" else 3
                f_val = get_causal_funding_stat(funding_by_sym, sym, x.close_time_ms, n_periods=n_p)
                if f_val is not None:
                    crowded = (d == 1 and f_val >= cfg.fund_thr) or (d == -1 and f_val <= -cfg.fund_thr)
                    if crowded:
                        if cfg.fund_mode in ("LAST_SKIP", "AVG3_SKIP"):
                            filtered_by_rule += 1
                            continue
                        elif cfg.fund_mode == "AVG3_SCALE":
                            sig_scale *= cfg.fund_scale_mult

            last_sig[sym] = bi
            sc = cd.h_rs63[bi] if not math.isnan(cd.h_rs63[bi]) else 0.0
            pending.append({
                "sym": sym,
                "eng": eng,
                "dir": d,
                "entry_ms": nxt.open_time_ms,
                "entry_open": nxt.open,
                "sl": sl,
                "atr": atr,
                "tp_mult": tp_m,
                "trail_atr": tr_a,
                "score": sc if d == 1 else -sc,
                "sig_scale": sig_scale,
            })

    d_dates = sorted(daily_eq.keys())
    d_eq = [daily_eq[d] for d in d_dates]
    summary = summarize_daily_curve(d_dates, d_eq, bars_per_year=365.25)
    tot_pnl = eng_stats["V6"]["pnl"] + eng_stats["DC"]["pnl"]
    summary.update({
        "code": cfg.code,
        "group": cfg.group,
        "label": cfg.label,
        "trades": trades,
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "profit_factor": round(gross_win / max(gross_loss, 1e-9), 2),
        "trips": trips,
        "net_funding_usd": round(total_funding, 2),
        "max_consec_losses": max_consec_losses,
        "multi_sl_bars": multi_sl_bars,
        "filtered_by_rule": filtered_by_rule,
        "avg_margin_util_pct": round(sum_margin_util / max(1, len(all_ts)), 1),
        "eng_breakdown": {
            k: {
                "trades": v["trades"],
                "win_rate_pct": round(v["wins"] / max(1, v["trades"]) * 100.0, 1),
                "pnl_share_pct": round(v["pnl"] / max(abs(tot_pnl), 1e-9) * 100.0, 1),
            }
            for k, v in eng_stats.items()
        },
        "dir_breakdown": {
            k: {
                "trades": v["trades"],
                "win_rate_pct": round(v["wins"] / max(1, v["trades"]) * 100.0, 1),
                "pnl_share_pct": round(v["pnl"] / max(abs(tot_pnl), 1e-9) * 100.0, 1),
            }
            for k, v in dir_stats.items()
        },
        "h1_21_23": slice_daily_period(d_dates, d_eq, "2021-01-01", "2023-12-31"),
        "h2_24_26": slice_daily_period(d_dates, d_eq, "2024-01-01", "2026-12-31"),
        "lookahead_violations": lookahead_violations,
        "_4h_eq": bars_4h_eq,
    })
    return summary


def composite_delta_score(cand: Dict[str, Any], base: Dict[str, Any]) -> float:
    """按用户 65% 稳健提效 + 35% 收益扩张权重计算相对基准的综合改进分（正值表示综合更优）。"""
    d_calmar = (cand["calmar"] - base["calmar"]) / max(base["calmar"], 0.01)
    d_sharpe = (cand["sharpe"] - base["sharpe"]) / max(base["sharpe"], 0.01)
    d_dd = (base["maxdd_pct"] - cand["maxdd_pct"]) / max(base["maxdd_pct"], 0.01)  # 回撤越小越好
    d_uw = (base["maxuw_months"] - cand["maxuw_months"]) / max(base["maxuw_months"], 0.1)  # 水下越短越好
    d_cagr = (cand["cagr_pct"] - base["cagr_pct"]) / max(base["cagr_pct"], 0.01)
    stability = 0.35 * d_calmar + 0.25 * d_sharpe + 0.25 * d_dd + 0.15 * d_uw
    return round((0.65 * stability + 0.35 * d_cagr) * 100.0, 2)


def main() -> None:
    bars_main = {s: load4h(D4_DIR / f"crypto_{s}_4h.csv") for s in CORE6}
    bars_oos = {s: load4h(FUND_DIR / f"oos18_{s}_4h.csv") for s in OOS6}
    fund_main = {s: load_funding(s) for s in CORE6}
    fund_oos = {s: load_funding(s) for s in OOS6}

    ms_2018 = int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    all_ts_main = sorted({b.open_time_ms for bl in bars_main.values() for b in bl if ms_2021 <= b.open_time_ms < ms_2027})
    all_ts_oos = sorted({b.open_time_ms for bl in bars_oos.values() for b in bl if ms_2018 <= b.open_time_ms < ms_2021})

    btc_1d_main = aggregate_utc_daily(bars_main["BTCUSDT"])
    btc_1d_oos = aggregate_utc_daily(bars_oos["BTCUSDT"])
    btc_atrp_main = build_btc_daily_atrpct_map(bars_main["BTCUSDT"])
    btc_atrp_oos = build_btc_daily_atrpct_map(bars_oos["BTCUSDT"])

    # 预计算不同 dc_len 的指标缓存
    dc_lens = (40, 50, 60)
    coins_main = {dl: {s: CoinPrecomputed(s, b, btc_1d_main, dc_len=dl) for s, b in bars_main.items()} for dl in dc_lens}
    coins_oos = {dl: {s: CoinPrecomputed(s, b, btc_1d_oos, dc_len=dl) for s, b in bars_oos.items()} for dl in dc_lens}

    # ── 1. 定义全部单变量消融实验清单 ─────────────────────────────────────────
    experiments: List[CryptoExpCfg] = [
        CryptoExpCfg("V0_BASE", "基准", "现网基准 (1.43%+H1a · 核心6币 · 20bp)"),
        # C1: 同向拥挤与组合风控
        CryptoExpCfg("C1_DIRCAP_2", "C1同向风控", "同方向最多持仓2槽 (总上限仍3槽)", max_same_dir=2),
        CryptoExpCfg("C1_DIRSCALE_80_60", "C1同向风控", "同向第1/2/3槽风险阶梯 1.0/0.80/0.60", same_dir_scales=(1.0, 0.80, 0.60)),
        CryptoExpCfg("C1_DIRSCALE_75_50", "C1同向风控", "同向第1/2/3槽风险阶梯 1.0/0.75/0.50", same_dir_scales=(1.0, 0.75, 0.50)),
        CryptoExpCfg("C1_DIRSCALE_65_40", "C1同向风控", "同向第1/2/3槽风险阶梯 1.0/0.65/0.40", same_dir_scales=(1.0, 0.65, 0.40)),
        CryptoExpCfg("C1_LOSSCD_8", "C1同向风控", "单币止损后冷却延长至8根4H (32h)", loss_cooldown_bars=8),
        CryptoExpCfg("C1_LOSSCD_12", "C1同向风控", "单币止损后冷却延长至12根4H (48h)", loss_cooldown_bars=12),
        CryptoExpCfg("C1_LOSSCD_18", "C1同向风控", "单币止损后冷却延长至18根4H (72h)", loss_cooldown_bars=18),
        CryptoExpCfg("C1_BTCVOL_LOW", "C1同向风控", "BTC日线极低波(ATR%<2.0%)降档0.70×", btc_atr_low_thr=0.020),
        CryptoExpCfg("C1_BTCVOL_HIGH", "C1同向风控", "BTC日线极高波(ATR%>6.0%)降档0.70×", btc_atr_high_thr=0.060),
        CryptoExpCfg("C1_BTCVOL_BOTH", "C1同向风控", "BTC日线双端极波(<2%或>6%)降档0.70×", btc_atr_low_thr=0.020, btc_atr_high_thr=0.060),
        # C2: 降频提质与抗滑点
        CryptoExpCfg("C2_DC_ADX_18", "C2降频提质", "DC40增加因果日线 ADX14 >= 18", dc_min_adx=18.0),
        CryptoExpCfg("C2_DC_ADX_20", "C2降频提质", "DC40增加因果日线 ADX14 >= 20", dc_min_adx=20.0),
        CryptoExpCfg("C2_DC_ADX_25", "C2降频提质", "DC40增加因果日线 ADX14 >= 25 (同V6)", dc_min_adx=25.0),
        CryptoExpCfg("C2_DC_VOL_135", "C2降频提质", "DC40放量门槛提升至 1.35×", dc_vol_mult=1.35),
        CryptoExpCfg("C2_DC_VOL_150", "C2降频提质", "DC40放量门槛提升至 1.50×", dc_vol_mult=1.50),
        CryptoExpCfg("C2_DC_VOL_175", "C2降频提质", "DC40放量门槛提升至 1.75×", dc_vol_mult=1.75),
        CryptoExpCfg("C2_DC_LEN_50", "C2降频提质", "唐奇安突破窗口延长至 DC50", dc_len=50),
        CryptoExpCfg("C2_DC_LEN_60", "C2降频提质", "唐奇安突破窗口延长至 DC60", dc_len=60),
        CryptoExpCfg("C2_DC_BE_125", "C2降频提质", "DC40浮盈达 1.25R 后收盘移保本(+0.1R)", dc_be_r=1.25),
        CryptoExpCfg("C2_DC_BE_150", "C2降频提质", "DC40浮盈达 1.50R 后收盘移保本(+0.1R)", dc_be_r=1.50),
        CryptoExpCfg("C2_DC_BE_200", "C2降频提质", "DC40浮盈达 2.00R 后收盘移保本(+0.1R)", dc_be_r=2.00),
        CryptoExpCfg("C2_DC_TRAIL_30", "C2降频提质", "DC40追踪止损收紧至 3.0×ATR", dc_trail_long=3.0, dc_trail_short=3.0),
        CryptoExpCfg("C2_DC_TRAIL_40", "C2降频提质", "DC40追踪止损放宽至 4.0×ATR", dc_trail_long=4.0, dc_trail_short=4.0),
        CryptoExpCfg("C2_ENG_DC_CAP2", "C2降频提质", "DC40并发上限2槽 (V6可占第3槽)", dc_max_slots=2),
        CryptoExpCfg("C2_ENG_DC_RISK110", "C2降频提质", "双引擎风险解耦: V6=1.43% / DC=1.10%", dc_risk_mult=1.10 / 1.43),
        CryptoExpCfg("C2_ENG_DC_RISK120", "C2降频提质", "双引擎风险解耦: V6=1.43% / DC=1.20%", dc_risk_mult=1.20 / 1.43),
        # C3: 真实 8H 资金费率与多空不对称
        CryptoExpCfg("C3_FUND_LAST_003", "C3费率多空", "上期8H资金费率极端(±0.03%)跳过", fund_mode="LAST_SKIP", fund_thr=0.0003),
        CryptoExpCfg("C3_FUND_LAST_005", "C3费率多空", "上期8H资金费率极端(±0.05%)跳过", fund_mode="LAST_SKIP", fund_thr=0.0005),
        CryptoExpCfg("C3_FUND_AVG3_003", "C3费率多空", "近24H均值费率极端(±0.03%)跳过", fund_mode="AVG3_SKIP", fund_thr=0.0003),
        CryptoExpCfg("C3_FUND_AVG3_005", "C3费率多空", "近24H均值费率极端(±0.05%)跳过", fund_mode="AVG3_SKIP", fund_thr=0.0005),
        CryptoExpCfg("C3_FUND_SCALE_003", "C3费率多空", "近24H均值费率达±0.03%时降档0.5×", fund_mode="AVG3_SCALE", fund_thr=0.0003),
        CryptoExpCfg("C3_SHORT_TRAIL_30", "C3费率多空", "空头DC追踪收紧至 3.0×ATR (多头3.5)", dc_trail_short=3.0),
        CryptoExpCfg("C3_SHORT_TRAIL_275", "C3费率多空", "空头DC追踪收紧至 2.75×ATR (多头3.5)", dc_trail_short=2.75),
        CryptoExpCfg("C3_SHORT_RISK_085", "C3费率多空", "空头单笔风险0.85× (多头1.0×)", short_risk_mult=0.85),
        CryptoExpCfg("C3_SHORT_RISK_115", "C3费率多空", "空头单笔风险1.15× (多头1.0×)", short_risk_mult=1.15),
    ]

    # ── 2. 运行全部单变量实验（主段 20bp / 主段 40bp / 主段 2x费 / OOS18 20bp / OOS18 40bp）─
    results: Dict[str, Dict[str, Any]] = {}
    for cfg in experiments:
        r_main = run_crypto_exp(coins_main, btc_atrp_main, fund_main, all_ts_main, ms_2027, cfg)
        cfg_40 = CryptoExpCfg(**{**cfg.__dict__, "sl_slip": 0.0040})
        r_40 = run_crypto_exp(coins_main, btc_atrp_main, fund_main, all_ts_main, ms_2027, cfg_40)
        cfg_f2 = CryptoExpCfg(**{**cfg.__dict__, "fee_side": 0.0010})
        r_f2 = run_crypto_exp(coins_main, btc_atrp_main, fund_main, all_ts_main, ms_2027, cfg_f2)
        r_oos = run_crypto_exp(coins_oos, btc_atrp_oos, fund_oos, all_ts_oos, ms_2021, cfg)
        r_oos40 = run_crypto_exp(coins_oos, btc_atrp_oos, fund_oos, all_ts_oos, ms_2021, cfg_40)

        for tag, r in (("main", r_main), ("main40", r_40), ("fee2x", r_f2), ("oos", r_oos), ("oos40", r_oos40)):
            assert r["lookahead_violations"] == 0, f"Lookahead violation in {cfg.code}:{tag}"

        results[cfg.code] = {
            "cfg": cfg.__dict__,
            "main": r_main,
            "main40": r_40,
            "fee2x": r_f2,
            "oos": r_oos,
            "oos40": r_oos40,
        }

    # ── 3. 基准 100% 复现断言（对齐 ef3b079 主报告）──────────────────────────────
    master_path = ROOT / "backtest" / "results_deployed_ef3b079_master.json"
    master = json.loads(master_path.read_text(encoding="utf-8"))
    b_m = results["V0_BASE"]["main"]
    b_o = results["V0_BASE"]["oos"]
    ref_m = master["crypto"]["CR_DEPLOYED_MAIN"]
    ref_o = master["crypto"]["CR_DEPLOYED_OOS18"]
    assert abs(b_m["ret_pct"] - ref_m["ret_pct"]) < 0.05, f"Main ret drift: {b_m['ret_pct']} vs {ref_m['ret_pct']}"
    assert b_m["trades"] == ref_m["trades"], f"Main trades drift: {b_m['trades']} vs {ref_m['trades']}"
    assert abs(b_o["ret_pct"] - ref_o["ret_pct"]) < 0.05, f"OOS ret drift: {b_o['ret_pct']} vs {ref_o['ret_pct']}"
    assert b_o["trades"] == ref_o["trades"], f"OOS trades drift: {b_o['trades']} vs {ref_o['trades']}"

    # ── 4. 计算综合目标分并挑选 Top 候选做交叉组合 + 2,000 次块抽样 ──────────────
    base_m = results["V0_BASE"]["main"]
    base_40 = results["V0_BASE"]["main40"]
    base_f2 = results["V0_BASE"]["fee2x"]
    base_o = results["V0_BASE"]["oos"]

    for code, entry in results.items():
        entry["score_main"] = composite_delta_score(entry["main"], base_m)
        entry["score_40bp"] = composite_delta_score(entry["main40"], base_40)
        entry["score_fee2x"] = composite_delta_score(entry["fee2x"], base_f2)
        entry["score_oos"] = composite_delta_score(entry["oos"], base_o)
        entry["pass_oos_gate"] = (
            entry["oos"]["calmar"] >= base_o["calmar"] * 0.95
            and entry["oos"]["sharpe"] >= base_o["sharpe"] * 0.95
        )
        entry["pass_friction_gate"] = (
            entry["score_40bp"] > 0.0 and entry["score_fee2x"] > 0.0
        )

    # 挑选各方向最优正向单变量，测试干净的 2 因子交叉组合
    def best_in_group(grp: str) -> Optional[str]:
        cands = [
            (k, v)
            for k, v in results.items()
            if v["cfg"]["group"] == grp and v["score_main"] > 0 and v["pass_oos_gate"]
        ]
        if not cands:
            cands = [(k, v) for k, v in results.items() if v["cfg"]["group"] == grp and v["score_main"] > 0]
        cands.sort(key=lambda kv: -(0.6 * kv[1]["score_main"] + 0.4 * kv[1]["score_40bp"]))
        return cands[0][0] if cands else None

    b_c1 = best_in_group("C1同向风控")
    b_c2 = best_in_group("C2降频提质")
    b_c3 = best_in_group("C3费率多空")

    combo_cfgs: List[CryptoExpCfg] = []
    def merge_cfgs(code: str, label: str, codes: List[str]) -> CryptoExpCfg:
        base_d = CryptoExpCfg(code, "组合交叉", label).__dict__
        default_d = CryptoExpCfg("X", "X", "X").__dict__
        for src_code in codes:
            src_d = results[src_code]["cfg"]
            for k, v in src_d.items():
                if k in ("code", "group", "label"):
                    continue
                if v != default_d[k]:
                    base_d[k] = v
        return CryptoExpCfg(**base_d)

    if b_c1 and b_c2:
        combo_cfgs.append(merge_cfgs("COMBO_C1_C2", f"交叉组合: {b_c1} + {b_c2}", [b_c1, b_c2]))
    if b_c1 and b_c3:
        combo_cfgs.append(merge_cfgs("COMBO_C1_C3", f"交叉组合: {b_c1} + {b_c3}", [b_c1, b_c3]))
    if b_c2 and b_c3:
        combo_cfgs.append(merge_cfgs("COMBO_C2_C3", f"交叉组合: {b_c2} + {b_c3}", [b_c2, b_c3]))
    if b_c1 and b_c2 and b_c3:
        combo_cfgs.append(merge_cfgs("COMBO_ALL3", f"三优组合: {b_c1} + {b_c2} + {b_c3}", [b_c1, b_c2, b_c3]))

    for cfg in combo_cfgs:
        r_main = run_crypto_exp(coins_main, btc_atrp_main, fund_main, all_ts_main, ms_2027, cfg)
        cfg_40 = CryptoExpCfg(**{**cfg.__dict__, "sl_slip": 0.0040})
        r_40 = run_crypto_exp(coins_main, btc_atrp_main, fund_main, all_ts_main, ms_2027, cfg_40)
        cfg_f2 = CryptoExpCfg(**{**cfg.__dict__, "fee_side": 0.0010})
        r_f2 = run_crypto_exp(coins_main, btc_atrp_main, fund_main, all_ts_main, ms_2027, cfg_f2)
        r_oos = run_crypto_exp(coins_oos, btc_atrp_oos, fund_oos, all_ts_oos, ms_2021, cfg)
        r_oos40 = run_crypto_exp(coins_oos, btc_atrp_oos, fund_oos, all_ts_oos, ms_2021, cfg_40)
        entry = {
            "cfg": cfg.__dict__,
            "main": r_main,
            "main40": r_40,
            "fee2x": r_f2,
            "oos": r_oos,
            "oos40": r_oos40,
        }
        entry["score_main"] = composite_delta_score(r_main, base_m)
        entry["score_40bp"] = composite_delta_score(r_40, base_40)
        entry["score_fee2x"] = composite_delta_score(r_f2, base_f2)
        entry["score_oos"] = composite_delta_score(r_oos, base_o)
        entry["pass_oos_gate"] = r_oos["calmar"] >= base_o["calmar"] * 0.95 and r_oos["sharpe"] >= base_o["sharpe"] * 0.95
        entry["pass_friction_gate"] = entry["score_40bp"] > 0.0 and entry["score_fee2x"] > 0.0
        results[cfg.code] = entry

    # ── 5. 对基准 + 前 10 名候选跑 2,000 次动态块抽样（与 ef3b079 同口径 NO_H1 -> dyn H1a）─
    ranked_codes = sorted(
        [k for k in results if k != "V0_BASE"],
        key=lambda k: -(0.5 * results[k]["score_main"] + 0.3 * results[k]["score_40bp"] + 0.2 * results[k]["score_oos"]),
    )
    boot_targets = ["V0_BASE"] + list(dict.fromkeys([c for c in [b_c1, b_c2, b_c3] if c] + [c.code for c in combo_cfgs] + ranked_codes[:8]))
    boot_results: Dict[str, Any] = {}
    for code in boot_targets:
        cfg_noh1 = CryptoExpCfg(**{**results[code]["cfg"], "dd_throttle": False})
        r_noh1 = run_crypto_exp(coins_main, btc_atrp_main, fund_main, all_ts_main, ms_2027, cfg_noh1)
        bp = boot_paths(r_noh1["_4h_eq"], 180, 10950, 365.25 * 6.0, runs=2000, seed=20261210, dyn_throttle=(0.18, 0.28, 0.65, 0.35))
        bp["med_calmar"] = round(bp["med_cagr"] / max(bp["p50_dd"], 0.1), 2)
        boot_results[code] = bp

    # ── 5b. 门禁 4：4 大优胜单因子的参数高原网格检验 ──────────────────────────────
    plateau_grid: Dict[str, List[CryptoExpCfg]] = {
        "C1_BTCVOL_HIGH": [
            CryptoExpCfg(f"PL_BTC_{int(t*1000)}_{int(m*100)}", "高原C1", f"BTC高波>{t*100:.1f}% × {m:.2f}", btc_atr_high_thr=t, btc_vol_risk_mult=m)
            for t in (0.050, 0.055, 0.060, 0.065, 0.070)
            for m in (0.60, 0.70, 0.80)
        ],
        "C2_DC_BE": [
            CryptoExpCfg(f"PL_BE_{int(r*100)}", "高原C2", f"DC浮盈{r:.2f}R移保本(+0.1R)", dc_be_r=r)
            for r in (1.15, 1.25, 1.35, 1.50, 1.65, 1.80, 2.00)
        ],
        "C3_SHORT_RISK": [
            CryptoExpCfg(f"PL_SH_{int(s*100)}", "高原C3空头", f"空头单笔风险 {s:.2f}×", short_risk_mult=s)
            for s in (0.75, 0.80, 0.85, 0.90, 0.95)
        ],
        "C3_FUND_SCALE": [
            CryptoExpCfg(f"PL_FS_{int(t*100000)}", "高原C3费率", f"24H均费±{t*100:.3f}%降档0.5×", fund_mode="AVG3_SCALE", fund_thr=t)
            for t in (0.00020, 0.00025, 0.00030, 0.00035, 0.00040, 0.00050)
        ],
    }
    plateau_results: Dict[str, List[Dict[str, Any]]] = {}
    for pname, cfgs in plateau_grid.items():
        rows = []
        for pc in cfgs:
            rm = run_crypto_exp(coins_main, btc_atrp_main, fund_main, all_ts_main, ms_2027, pc)
            r40 = run_crypto_exp(coins_main, btc_atrp_main, fund_main, all_ts_main, ms_2027, CryptoExpCfg(**{**pc.__dict__, "sl_slip": 0.0040}))
            ro = run_crypto_exp(coins_oos, btc_atrp_oos, fund_oos, all_ts_oos, ms_2021, pc)
            assert rm["lookahead_violations"] == 0 and ro["lookahead_violations"] == 0
            rows.append({
                "code": pc.code,
                "label": pc.label,
                "main_cagr": rm["cagr_pct"],
                "main_dd": rm["maxdd_pct"],
                "main_calmar": rm["calmar"],
                "main_sharpe": rm["sharpe"],
                "main_uw_m": rm["maxuw_months"],
                "sl40_cagr": r40["cagr_pct"],
                "oos_cagr": ro["cagr_pct"],
                "oos_dd": ro["maxdd_pct"],
                "oos_calmar": ro["calmar"],
                "h1_cagr": rm["h1_21_23"].get("cagr_pct"),
                "h2_cagr": rm["h2_24_26"].get("cagr_pct"),
                "score_main": composite_delta_score(rm, base_m),
                "score_40bp": composite_delta_score(r40, base_40),
                "score_oos": composite_delta_score(ro, base_o),
            })
        plateau_results[pname] = rows

    # ── 6. 序列化输出 ──────────────────────────────────────────────────────────
    def clean(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: clean(v) for k, v in obj.items() if not k.startswith("_")}
        if isinstance(obj, list):
            return [clean(x) for x in obj]
        return obj

    out_payload = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "baseline_parity_verified": True,
        "best_by_group": {"C1": b_c1, "C2": b_c2, "C3": b_c3},
        "experiments": clean(results),
        "boot_2000": boot_results,
        "plateaus": plateau_results,
    }
    out_path = ROOT / "backtest" / "results_crypto_v7_phase1.json"
    out_path.write_text(json.dumps(out_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # 控制台打印精简榜单便于核验
    print("=== BASELINE PARITY VERIFIED (0 lookahead violations) ===")
    print(f"Best by group: C1={b_c1}, C2={b_c2}, C3={b_c3}")
    header = f"{'CODE':<20} {'RET%':>8} {'CAGR%':>7} {'DD%':>6} {'CALM':>5} {'SHRP':>5} {'TRD':>4} {'WR%':>5} {'PF':>5} {'UW_M':>5} {'SL40_CAGR':>9} {'OOS_CALM':>8} {'SC_M':>6}"
    print(header)
    for code in ["V0_BASE"] + ranked_codes:
        e = results[code]
        m = e["main"]
        m40 = e["main40"]
        o = e["oos"]
        print(
            f"{code:<20} {m['ret_pct']:>8.1f} {m['cagr_pct']:>7.2f} {m['maxdd_pct']:>6.2f} "
            f"{m['calmar']:>5.2f} {m['sharpe']:>5.2f} {m['trades']:>4d} {m['win_rate_pct']:>5.1f} "
            f"{m['profit_factor']:>5.2f} {m['maxuw_months']:>5.1f} {m40['cagr_pct']:>9.2f} "
            f"{o['calmar']:>8.2f} {e['score_main']:>+6.1f}"
        )
    print("\n=== 2000x DYNAMIC BLOCK BOOTSTRAP (5Y HORIZON) ===")
    for code, bp in boot_results.items():
        print(
            f"{code:<20} medCAGR={bp['med_cagr']:>6.2f}% P50={bp['p50_dd']:>5.2f}% "
            f"P90={bp['p90_dd']:>5.2f}% P95={bp['p95_dd']:>5.2f}% P99={bp['p99_dd']:>5.2f}% "
            f"P>=35={bp['p_ge_35']:>4.1f}% P>=40={bp['p_ge_40']:>4.1f}% medCalmar={bp['med_calmar']:>4.2f}"
        )
    print("\n=== GATE 4 PARAMETER PLATEAU AUDIT ===")
    for pname, rows in plateau_results.items():
        print(f"-- {pname} --")
        for r in rows:
            print(
                f"  {r['code']:<16} CAGR={r['main_cagr']:>6.2f}% DD={r['main_dd']:>5.2f}% "
                f"Calm={r['main_calmar']:>4.2f} Shrp={r['main_sharpe']:>4.2f} "
                f"SL40={r['sl40_cagr']:>6.2f}% OOS_Calm={r['oos_calmar']:>4.2f} "
                f"H1/H2={r['h1_cagr']:>5.1f}/{r['h2_cagr']:>5.1f} SC_M={r['score_main']:>+5.1f} SC_40={r['score_40bp']:>+5.1f}"
            )


if __name__ == "__main__":
    main()
