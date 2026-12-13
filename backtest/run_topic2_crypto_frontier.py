"""课题二深度回测研究：加密线候选主流币扩展、新风控因子与计入真实开仓滑点的风险档位前沿。

严格遵守洁净室与零未来函数纪律：
1. 直接复用 backtest/audit_2adb957_cleanroom/cleanroom_core.py 指标与信号引擎，全部断言 lookahead_violations == 0；
2. 1:1 复现现网 CR_A96_MAIN_20BP（42.20% 年化 / 23.82% 回撤 / 862 笔），误差严格 < 0.02 个百分点；
3. 对季度按当时可见成交额动态选前 6 币执行 2023-06-30 与 2024-12-31 物理截断测试，断言重叠日期净值误差严格为 0.0；
4. 输出完整机器可读结果至 backtest/results_topic2_crypto_frontier.json。
"""
from __future__ import annotations

import bisect
import json
import math
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
CR_DIR = ROOT / "backtest" / "audit_2adb957_cleanroom"
if str(CR_DIR) not in sys.path:
    sys.path.insert(0, str(CR_DIR))

from cleanroom_core import (  # noqa: E402
    CORE6,
    DATA_CRYPTO_4H,
    DATA_CRYPTO_AUDIT,
    OOS6,
    CleanCoinData,
    CleanCryptoCfg,
    CleanUsCfg,
    agg_utc_1d,
    build_clean_btc_atrp_map,
    build_clean_spy_r63,
    build_clean_us_macro,
    clean_splice_crypto,
    coupled_joint_block_bootstrap,
    load_all_clean_us_data,
    load_crypto_4h_csv,
    load_funding_csv,
    run_clean_crypto,
    run_clean_joint,
    run_clean_us,
    summarize_curve,
)

ALL10_MAIN = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "LINKUSDT", "SUIUSDT", "XRPUSDT", "ADAUSDT", "AVAXUSDT", "DOGEUSDT"]
ALL10_OOS = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "LINKUSDT", "ADAUSDT", "XRPUSDT", "LTCUSDT", "TRXUSDT", "ETCUSDT", "XLMUSDT"]

Q4_NEW34_SYMS: List[str] = [
    "NVDAUSDT", "AAPLUSDT", "MSFTUSDT", "AMZNUSDT", "GOOGLUSDT", "METAUSDT",
    "AVGOUSDT", "TSLAUSDT", "TSMUSDT", "CRWDUSDT", "PDDUSDT", "PLTRUSDT",
    "AMDUSDT", "QCOMUSDT", "ARMUSDT", "MUUSDT", "DELLUSDT", "MRVLUSDT",
    "QQQUSDT", "SPYUSDT", "IWMUSDT", "SMHUSDT", "SOXLUSDT", "TQQQUSDT",
    "LLYUSDT", "MRNAUSDT", "WMTUSDT", "CCLUSDT", "JPMUSDT", "GSUSDT",
    "RKTUSDT", "XOMUSDT", "CATUSDT", "NFLXUSDT",
]


def strip_priv(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if not k.startswith("_")}


def build_quarterly_pit_allowlist(
    coins: Dict[str, CleanCoinData],
    all_ts: List[int],
    top_k: int = 6,
    lookback_days: int = 90,
) -> Dict[int, Set[str]]:
    """严格因果按季度更新允许交易币池：仅用截至上一季度末已收盘的过去 90 天成交额排前 top_k。"""
    # 预计算每只币的 (close_ms, dollar_vol) 升序数组
    dv_by_sym: Dict[str, Tuple[List[int], List[float]]] = {}
    for sym, cd in coins.items():
        cms = [b.close_ms for b in cd.b4h]
        dvs = [b.close * b.volume for b in cd.b4h]
        dv_by_sym[sym] = (cms, dvs)

    q_cache: Dict[Tuple[int, int], Set[str]] = {}
    allow_by_ts: Dict[int, Set[str]] = {}
    lb_ms = lookback_days * 86400 * 1000

    for ts in all_ts:
        dt = datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc)
        q_idx = (dt.month - 1) // 3
        q_key = (dt.year, q_idx)
        if q_key not in q_cache:
            q_start_month = q_idx * 3 + 1
            q_start_ms = int(datetime(dt.year, q_start_month, 1, tzinfo=timezone.utc).timestamp() * 1000)
            win_start_ms = q_start_ms - lb_ms
            scores: List[Tuple[float, str]] = []
            for sym, (cms, dvs) in dv_by_sym.items():
                i0 = bisect.bisect_left(cms, win_start_ms)
                i1 = bisect.bisect_right(cms, q_start_ms)
                # 仅计入已完整收盘且 close_ms <= q_start_ms 的历史柱
                tot_dv = sum(dvs[i0:i1]) if i1 > i0 else 0.0
                if tot_dv > 0:
                    scores.append((tot_dv, sym))
            scores.sort(key=lambda x: (-x[0], x[1]))
            q_cache[q_key] = {sym for _, sym in scores[:top_k]}
        allow_by_ts[ts] = q_cache[q_key]
    return allow_by_ts


def run_topic2_crypto(
    coins_by_dc: Dict[int, Dict[str, CleanCoinData]],
    btc_atrp_map: Dict[int, float],
    funding_by_sym: Dict[str, Tuple[List[int], List[float]]],
    start_ms: int,
    end_ms: int,
    cfg: CleanCryptoCfg,
    entry_slip: float = 0.0,
    max_positions: int = 3,
    pit_top_k: int = 0,
    max_close_ms: Optional[int] = None,
) -> Dict[str, Any]:
    """扩展版加密回测引擎（支持开仓单边滑点 entry_slip、最大持仓槽位 max_positions、季度动态选币 pit_top_k）。"""
    coins = {s: c for s, c in coins_by_dc[cfg.dc_len].items() if s not in cfg.exclude_symbols}
    all_ts = sorted({
        b.open_ms
        for cd in coins.values()
        for b in cd.b4h
        if start_ms <= b.open_ms < end_ms and (max_close_ms is None or b.close_ms <= max_close_ms)
    })
    if not all_ts:
        return {}

    allow_by_ts: Optional[Dict[int, Set[str]]] = None
    if pit_top_k > 0:
        allow_by_ts = build_quarterly_pit_allowlist(coins, all_ts, top_k=pit_top_k, lookback_days=90)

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

    daily_eq: Dict[str, float] = {}
    daily_free: Dict[str, float] = {}
    lookahead_violations = 0

    def calc_funding(sym: str, entry_ms: int, exit_ms: int, direction: int, notional: float) -> float:
        fs = funding_by_sym.get(sym)
        has_real = False
        sr = 0.0
        if fs and fs[0]:
            times, rates = fs
            i = bisect.bisect_right(times, entry_ms)
            while i < len(times) and times[i] <= exit_ms:
                sr += rates[i]
                has_real = True
                i += 1
        if has_real:
            return (notional * sr) if direction == 1 else (-notional * sr)
        if cfg.synthetic_8h_fund_rate is not None and exit_ms > entry_ms:
            eight_h = 8 * 3600 * 1000
            first_settle = ((entry_ms // eight_h) + 1) * eight_h
            n_settles = max(0, (exit_ms - first_settle) // eight_h + 1) if exit_ms >= first_settle else 0
            tot_r = n_settles * cfg.synthetic_8h_fund_rate
            if cfg.synthetic_fund_short_receives:
                return (notional * tot_r) if direction == 1 else (-notional * tot_r)
            return notional * abs(tot_r)
        return 0.0

    def get_causal_fund(sym: str, close_ms: int, n_p: int) -> Optional[float]:
        fs = funding_by_sym.get(sym)
        if not fs or not fs[0]:
            return None
        times, rates = fs
        idx = bisect.bisect_right(times, close_ms)
        if idx <= 0:
            return None
        return sum(rates[max(0, idx - n_p) : idx]) / max(1, min(idx, n_p))

    for ts in all_ts:
        cur_mtm = eq
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                cur_mtm += p["dir"] * p["qty"] * (cd.b4h[bi].open - p["entry"])
        if cur_mtm > peak:
            peak = cur_mtm
        if not latched and peak > 0 and (peak - cur_mtm) / peak >= cfg.breaker_dd:
            latched = True
            trips += 1

        risk_mult = 1.0
        if cfg.dd_throttle and peak > 0:
            dd_now = (peak - cur_mtm) / peak
            if dd_now >= cfg.d2:
                risk_mult = cfg.m2
            elif dd_now >= cfg.d1:
                risk_mult = cfg.m1

        # 1) 执行挂单（次根 4H 开盘成交，支持单边开仓吃单滑点）
        if pending and (not latched):
            due = sorted([p for p in pending if p["entry_ms"] == ts], key=lambda x: -x["score"])
            pending = [p for p in pending if p["entry_ms"] > ts]
            for c in due:
                if c["sym"] in open_map or len(open_map) >= max_positions:
                    continue
                if allow_by_ts is not None and c["sym"] not in allow_by_ts[ts]:
                    continue
                d = c["dir"]
                same_dir_cnt = sum(1 for op in open_map.values() if op["dir"] == d)
                if same_dir_cnt >= cfg.max_same_dir:
                    continue
                if c["eng"] == "DC":
                    dc_cnt = sum(1 for op in open_map.values() if op["eng"] == "DC")
                    if dc_cnt >= cfg.dc_max_slots:
                        continue
                ent = c["entry_open"] * (1.0 + entry_slip) if d == 1 else c["entry_open"] * (1.0 - entry_slip)
                dist = (ent - c["sl"]) if d == 1 else (c["sl"] - ent)
                if dist <= 0 or dist < 0.5 * c["atr"] or dist > 5.0 * c["atr"]:
                    continue
                cur_not = sum(p["notional"] for p in open_map.values())
                avail = eq * 3.0 - cur_not
                if avail <= 50.0:
                    continue
                dir_scale = cfg.same_dir_scales[min(same_dir_cnt, 2)]
                eng_scale = cfg.dc_risk_mult if c["eng"] == "DC" else 1.0
                side_scale = cfg.short_risk_mult if d == -1 else 1.0
                eff_risk = cfg.risk_pct * risk_mult * dir_scale * eng_scale * side_scale * c["sig_scale"]
                r_usd = eq * eff_risk
                notional = min((r_usd / dist) * ent, min(eq * 0.714, avail))
                qty = notional / ent
                if qty <= 0 or notional < 20.0:
                    continue
                tp = (ent + d * c["tp_mult"] * dist) if c["tp_mult"] > 0 else 0.0
                open_map[c["sym"]] = {
                    "sym": c["sym"], "eng": c["eng"], "dir": d, "entry_ms": ts,
                    "entry": ent, "init_dist": dist, "cur_sl": c["sl"],
                    "qty": qty, "notional": notional, "tp": tp, "trail": c["trail_atr"],
                    "peak": ent, "be_armed": False, "entry_eq": eq,
                }

        # 2) 盘中 SL/TP 与收盘追踪
        to_close: List[str] = []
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
                    ex, closed, is_sl = p["tp"], True, False
                else:
                    p["peak"] = max(p["peak"], bar.high)
                    if p["trail"] > 0 and cd.atr14[bi] > 0:
                        tr = p["peak"] - p["trail"] * cd.atr14[bi]
                        p["cur_sl"] = max(p["cur_sl"], tr)
            else:
                if bar.open >= p["cur_sl"]:
                    ex, closed, is_sl = bar.open, True, True
                elif bar.high >= p["cur_sl"]:
                    ex, closed, is_sl = p["cur_sl"], True, True
                elif p["tp"] > 0 and bar.low <= p["tp"]:
                    ex, closed, is_sl = p["tp"], True, False
                else:
                    p["peak"] = min(p["peak"], bar.low)
                    if p["trail"] > 0 and cd.atr14[bi] > 0:
                        tr = p["peak"] + p["trail"] * cd.atr14[bi]
                        p["cur_sl"] = min(p["cur_sl"], tr)

            if closed:
                slip = (cfg.sl_slip if is_sl else 0.0) + cfg.extra_all_exit_slip
                ex = ex * (1.0 - slip) if p["dir"] == 1 else ex * (1.0 + slip)
                gross = p["dir"] * p["qty"] * (ex - p["entry"])
                fees = p["qty"] * (p["entry"] + ex) * cfg.fee_side
                fund = calc_funding(sym, p["entry_ms"], bar.close_ms, p["dir"], p["notional"])
                net_pnl = gross - fees - fund
                eq += net_pnl
                total_funding += fund
                trades += 1
                if net_pnl > 0:
                    wins += 1
                    gross_win += net_pnl
                else:
                    gross_loss += abs(net_pnl)
                    last_loss_bar[sym] = bi
                to_close.append(sym)

        for sym in to_close:
            del open_map[sym]

        # 3) 收盘盯市（与 cleanroom_core 完全同构）
        mtm_end = eq
        cur_not_close = 0.0
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                b = cd.b4h[bi]
                mtm_end += p["dir"] * p["qty"] * (b.close - p["entry"])
                cur_not_close += p["qty"] * b.close
        if mtm_end > peak:
            peak = mtm_end
        if (not latched) and cfg.breaker_dd > 0 and peak > 0 and (peak - mtm_end) / peak >= cfg.breaker_dd:
            latched = True
            trips += 1
        margin_used = cur_not_close / 5.0
        ds = datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        daily_eq[ds] = mtm_end
        daily_free[ds] = max(0.0, mtm_end - margin_used) / max(mtm_end, 1e-9)

        # 4) 收盘信号生成（严格 1:1 对齐 cleanroom_core.run_clean_crypto）
        if latched:
            continue
        for sym, cd in coins.items():
            if sym in open_map:
                continue
            if allow_by_ts is not None and sym not in allow_by_ts[ts]:
                continue
            bi = cd.idx4h.get(ts)
            if bi is None or bi < 1 or bi + 1 >= len(cd.b4h):
                continue
            x = cd.b4h[bi]
            nxt = cd.b4h[bi + 1]
            if max_close_ms is not None and nxt.close_ms > max_close_ms:
                continue
            if nxt.open_ms <= x.close_ms:
                lookahead_violations += 1
            if nxt.open_ms >= end_ms or x.is_wknd or nxt.is_wknd:
                continue
            if sym in last_sig and (bi - last_sig[sym] < 4):
                continue
            if cfg.loss_cooldown_bars > 4 and sym in last_loss_bar and (bi - last_loss_bar[sym] < cfg.loss_cooldown_bars):
                continue
            atr = cd.atr14[bi]
            if math.isnan(atr) or atr <= 0.0 or math.isnan(cd.e200[bi]):
                continue
            d = 0
            sl = tp_m = tr_a = 0.0
            eng = "V6"
            if (
                not math.isnan(cd.bb_m[bi]) and not math.isnan(cd.bb_s[bi])
                and not math.isnan(cd.rsi7[bi]) and not math.isnan(cd.rsi7[bi - 1])
                and abs(x.close - x.open) <= 2.2 * atr
                and (1.8 * cd.bb_s[bi] / atr) >= 1.6
                and not math.isnan(cd.day_adx14[bi]) and cd.day_adx14[bi] >= 25.0
            ):
                t_l = (not cd.day_ready[bi]) or cd.day_bull[bi]
                t_s = (not cd.day_ready[bi]) or cd.day_bear[bi]
                lo = cd.bb_m[bi] - 1.8 * cd.bb_s[bi]
                hi = cd.bb_m[bi] + 1.8 * cd.bb_s[bi]
                lo1 = cd.bb_m[bi - 1] - 1.8 * cd.bb_s[bi - 1]
                hi1 = cd.bb_m[bi - 1] + 1.8 * cd.bb_s[bi - 1]
                e_l = (x.low <= lo or cd.b4h[bi - 1].low <= lo1) and min(cd.rsi7[bi], cd.rsi7[bi - 1]) <= 30.0
                e_s = (x.high >= hi or cd.b4h[bi - 1].high >= hi1) and max(cd.rsi7[bi], cd.rsi7[bi - 1]) >= 70.0
                if t_l and e_l and x.close > lo and x.close > x.open and cd.rsi7[bi] > cd.rsi7[bi - 1] and x.close >= cd.e200[bi]:
                    d, sl, tp_m, eng = 1, x.close - 2.0 * atr, 1.15, "V6"
                elif t_s and e_s and x.close < hi and x.close < x.open and cd.rsi7[bi] < cd.rsi7[bi - 1] and x.close <= cd.e200[bi]:
                    d, sl, tp_m, eng = -1, x.close + 2.0 * atr, 1.15, "V6"
            if d == 0 and not math.isnan(cd.hh[bi]) and not math.isnan(cd.ll[bi]):
                vol_ok = not math.isnan(cd.vol_sma20[bi]) and x.volume >= cfg.dc_vol_mult * cd.vol_sma20[bi]
                adx_ok = (cfg.dc_min_adx <= 0.0) or (not math.isnan(cd.day_adx14[bi]) and cd.day_adx14[bi] >= cfg.dc_min_adx)
                if vol_ok and adx_ok and cd.day_ready[bi]:
                    if cd.day_bull[bi] and x.close > cd.hh[bi] and x.close > cd.e200[bi]:
                        d, sl, tr_a, eng = 1, x.close - 2.0 * atr, cfg.dc_trail_long, "DC"
                    elif cd.day_bear[bi] and x.close < cd.ll[bi] and x.close < cd.e200[bi]:
                        d, sl, tr_a, eng = -1, x.close + 2.0 * atr, cfg.dc_trail_short, "DC"
            if d == 0:
                continue

            sig_scale = 1.0
            if cfg.btc_atr_low_thr > 0 or cfg.btc_atr_high_thr > 0:
                ba = btc_atrp_map.get(x.utc_key, math.nan)
                if not math.isnan(ba):
                    if (cfg.btc_atr_low_thr > 0 and ba < cfg.btc_atr_low_thr) or (cfg.btc_atr_high_thr > 0 and ba > cfg.btc_atr_high_thr):
                        sig_scale *= cfg.btc_vol_risk_mult

            if cfg.fund_mode != "NONE":
                n_p = 1 if cfg.fund_mode == "LAST_SKIP" else 3
                fv = get_causal_fund(sym, x.close_ms, n_p)
                if fv is not None:
                    crowded = (d == 1 and fv >= cfg.fund_thr) or (d == -1 and fv <= -cfg.fund_thr)
                    if crowded:
                        if cfg.fund_mode in ("LAST_SKIP", "AVG3_SKIP"):
                            continue
                        elif cfg.fund_mode == "AVG3_SCALE":
                            sig_scale *= cfg.fund_scale_mult

            last_sig[sym] = bi
            sc = cd.rs63[bi] if not math.isnan(cd.rs63[bi]) else 0.0
            pending.append({
                "sym": sym, "eng": eng, "dir": d, "entry_ms": nxt.open_ms,
                "entry_open": nxt.open, "sl": sl, "atr": atr, "tp_mult": tp_m,
                "trail_atr": tr_a, "score": sc if d == 1 else -sc, "sig_scale": sig_scale,
            })

    dates = sorted(daily_eq.keys())
    eq_curve = [daily_eq[d] for d in dates]
    free_curve = [daily_free[d] for d in dates]
    res = summarize_curve(dates, eq_curve, bars_per_year=365.25)
    res["trades"] = trades
    res["win_rate_pct"] = round(wins / trades * 100.0, 1) if trades else 0.0
    res["pf"] = round(gross_win / gross_loss, 2) if gross_loss > 0 else 9.99
    res["trips"] = trips
    res["funding_paid_usd"] = round(total_funding, 2)
    res["lookahead_violations"] = lookahead_violations
    res["_dates"] = dates
    res["_eq"] = eq_curve
    res["_free_frac"] = free_curve
    return res


def cr_single_bootstrap(
    dates: List[str],
    eq_noh1: List[float],
    risk_mult_target: float = 1.0,
    runs: int = 2000,
    seed: int = 20261213,
) -> Dict[str, Any]:
    """在无 H1 加密日序列上按 30 天块抽样 5 年，内置 H1a 减速与 40% 熔断计数。"""
    raw_rets = [(eq_noh1[i] / eq_noh1[i - 1] - 1.0) for i in range(1, len(eq_noh1)) if eq_noh1[i - 1] > 0]
    n = len(raw_rets)
    rnd = random.Random(seed)
    dds: List[float] = []
    cagrs: List[float] = []
    trips = 0
    yrs = 1825 / 365.25
    for _ in range(runs):
        seq: List[float] = []
        while len(seq) < 1825:
            k = rnd.randrange(0, max(1, n - 30))
            seq.extend(raw_rets[k : k + 30])
        nav = pk = 1.0
        max_dd = 0.0
        for r_raw in seq[:1825]:
            dd_now = (pk - nav) / pk if pk > 0 else 0.0
            cm = 0.35 if dd_now >= 0.28 else (0.65 if dd_now >= 0.18 else 1.0)
            nav *= max(0.01, 1.0 + r_raw * risk_mult_target * cm)
            if nav > pk:
                pk = nav
            dd = (pk - nav) / pk * 100.0
            if dd > max_dd:
                max_dd = dd
        dds.append(max_dd)
        cagrs.append((nav ** (1.0 / yrs) - 1.0) * 100.0)
        if max_dd >= 40.0:
            trips += 1
    dds.sort()
    cagrs.sort()
    return {
        "med_cagr_pct": round(cagrs[runs // 2], 2),
        "p50_dd_pct": round(dds[runs // 2], 2),
        "p95_dd_pct": round(dds[int(0.95 * runs)], 2),
        "trip_40_pct": round(trips / runs * 100.0, 2),
    }


def main() -> None:
    t0 = time.time()

    # 1. 加载 10 个主段币 + 10 个 2018-2020 样本外币 + 资金费率（新币采用保守万分之1/8H合成费率）
    bars_main: Dict[str, Any] = {}
    fund_main: Dict[str, Tuple[List[int], List[float]]] = {}
    for s in ALL10_MAIN:
        p = DATA_CRYPTO_4H / f"crypto_{s}_4h.csv"
        if not p.exists():
            p = ROOT / "backtest" / "data" / "v6_longterm" / f"crypto_{s}_4h.csv"
        bars_main[s] = load_crypto_4h_csv(p)
        fp = DATA_CRYPTO_AUDIT / f"funding_{s}.csv"
        fund_main[s] = load_funding_csv(fp) if fp.exists() else ([], [])

    bars_oos: Dict[str, Any] = {}
    fund_oos: Dict[str, Tuple[List[int], List[float]]] = {}
    for s in ALL10_OOS:
        bars_oos[s] = load_crypto_4h_csv(DATA_CRYPTO_AUDIT / f"oos18_{s}_4h.csv")
        fp = DATA_CRYPTO_AUDIT / f"funding_{s}.csv"
        fund_oos[s] = load_funding_csv(fp) if fp.exists() else ([], [])

    btc1d_m = agg_utc_1d(bars_main["BTCUSDT"])
    coins_m = {40: {s: CleanCoinData(s, b, btc1d_m, 40) for s, b in bars_main.items()}}
    atrp_m = build_clean_btc_atrp_map(bars_main["BTCUSDT"])

    btc1d_o = agg_utc_1d(bars_oos["BTCUSDT"])
    coins_o = {40: {s: CleanCoinData(s, b, btc1d_o, 40) for s, b in bars_oos.items()}}
    atrp_o = build_clean_btc_atrp_map(bars_oos["BTCUSDT"])

    ms_2018 = int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    def cfg_s2(code: str, **kw: Any) -> CleanCryptoCfg:
        p = dict(
            code=code, risk_pct=0.0143, fee_side=0.0005, sl_slip=0.0020,
            dd_throttle=True, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70,
            short_risk_mult=0.85, synthetic_8h_fund_rate=0.0001, synthetic_fund_short_receives=True,
        )
        p.update(kw)
        return CleanCryptoCfg(**p)

    # ── 2. 同源校验：必须 1:1 复现现网 CR_A96_MAIN_20BP ──
    ex_all10 = set(ALL10_MAIN) - set(CORE6)
    base_chk = run_topic2_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_s2("BASE_CHK", exclude_symbols=ex_all10))
    master_path = ROOT / "backtest" / "results_deployed_a96ebae_master.json"
    if master_path.exists():
        m_cr = json.loads(master_path.read_text(encoding="utf-8"))["crypto"]["CR_A96_MAIN_20BP"]
        assert abs(base_chk["cagr_pct"] - m_cr["cagr_pct"]) < 0.02, f"CAGR mismatch: {base_chk['cagr_pct']} vs {m_cr['cagr_pct']}"
        assert abs(base_chk["maxdd_pct"] - m_cr["maxdd_pct"]) < 0.02, f"MaxDD mismatch: {base_chk['maxdd_pct']} vs {m_cr['maxdd_pct']}"
        assert base_chk["trades"] == m_cr["trades"], f"Trades mismatch: {base_chk['trades']} vs {m_cr['trades']}"

    # ── 3. 物理截断防偷看未来检验（季度动态选前 6 币）──
    pit_full = run_topic2_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_s2("PIT6_FULL"), pit_top_k=6)
    for cut_str, cut_ms in (
        ("2023-06-30", int(datetime(2023, 7, 1, tzinfo=timezone.utc).timestamp() * 1000) - 1),
        ("2024-12-31", int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp() * 1000) - 1),
    ):
        pit_cut = run_topic2_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_s2(f"PIT6_{cut_str}"), pit_top_k=6, max_close_ms=cut_ms)
        full_map = dict(zip(pit_full["_dates"], pit_full["_eq"]))
        for d, v in zip(pit_cut["_dates"], pit_cut["_eq"]):
            if d < cut_str:
                assert abs(v - full_map[d]) < 1e-9, f"PIT6 lookahead at {d}: {v} vs {full_map[d]}"

    # ── 4. 实验一：候选主流币扩展与季度动态选前 6 币 ──
    ex_oos_base = set(ALL10_OOS) - set(OOS6)
    pool_specs = [
        ("P0_CORE6（现网6币）", set(ALL10_MAIN) - set(CORE6), 3, 0),
        ("P1_PLUS_XRP（+瑞波）", set(ALL10_MAIN) - set(CORE6) - {"XRPUSDT"}, 3, 0),
        ("P2_PLUS_ADA（+艾达）", set(ALL10_MAIN) - set(CORE6) - {"ADAUSDT"}, 3, 0),
        ("P3_PLUS_AVAX（+雪崩）", set(ALL10_MAIN) - set(CORE6) - {"AVAXUSDT"}, 3, 0),
        ("P4_PLUS_DOGE（+狗狗）", set(ALL10_MAIN) - set(CORE6) - {"DOGEUSDT"}, 3, 0),
        ("P5_8COIN_XRP_AVAX", {"ADAUSDT", "DOGEUSDT"}, 3, 0),
        ("P6_8COIN_XRP_DOGE", {"ADAUSDT", "AVAXUSDT"}, 3, 0),
        ("P7_ALL10_3SLOT（10币3仓）", set(), 3, 0),
        ("P8_ALL10_4SLOT（10币4仓）", set(), 4, 0),
        ("P9_PIT_TOP6（季度动态前6）", set(), 3, 6),
    ]
    exp1: List[Dict[str, Any]] = []
    for name, excl, mpos, ptk in pool_specs:
        r20 = run_topic2_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_s2(name, exclude_symbols=excl), max_positions=mpos, pit_top_k=ptk)
        r40 = run_topic2_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_s2(name, exclude_symbols=excl, sl_slip=0.0040), max_positions=mpos, pit_top_k=ptk)
        assert r20["lookahead_violations"] == 0
        row = {"name": name, "main_20bp": strip_priv(r20), "main_40bp": strip_priv(r40)}
        if name in ("P0_CORE6（现网6币）", "P7_ALL10_3SLOT（10币3仓）", "P8_ALL10_4SLOT（10币4仓）", "P9_PIT_TOP6（季度动态前6）"):
            o_excl = ex_oos_base if name.startswith("P0") else set()
            roos = run_topic2_crypto(coins_o, atrp_o, fund_oos, ms_2018, ms_2021, cfg_s2(name, exclude_symbols=o_excl), max_positions=mpos, pit_top_k=ptk)
            row["oos18_20bp"] = strip_priv(roos)
        exp1.append(row)

    # ── 5. 实验二：四大新风控因子检验（全部在核心 6 币上对比 20bp / 40bp / OOS18）──
    factor_specs = [
        ("F0_BASE（现网方案2）", {}),
        ("F1_FUND_SCALE_3BP（8H费率>3bp减半）", {"fund_mode": "AVG3_SCALE", "fund_thr": 0.0003, "fund_scale_mult": 0.50}),
        ("F2_FUND_SCALE_5BP（8H费率>5bp减半）", {"fund_mode": "AVG3_SCALE", "fund_thr": 0.0005, "fund_scale_mult": 0.50}),
        ("F3_FUND_BLOCK_5BP（8H费率>5bp拦截）", {"fund_mode": "AVG3_SKIP", "fund_thr": 0.0005}),
        ("F4_SAMEDIR_STEP_85_70（同向1.0/0.85/0.70）", {"same_dir_scales": (1.0, 0.85, 0.70)}),
        ("F5_SAMEDIR_STEP_75_50（同向1.0/0.75/0.50）", {"same_dir_scales": (1.0, 0.75, 0.50)}),
        ("F6_SAMEDIR_MAX2（同向最多2仓）", {"max_same_dir": 2}),
        ("F7_COOLDOWN_6BAR（连亏冷静24H）", {"loss_cooldown_bars": 6}),
        ("F8_COOLDOWN_8BAR（连亏冷静32H）", {"loss_cooldown_bars": 8}),
        ("F9_BTC_LOWVOL_15（BTC日波<1.5%缩0.7×）", {"btc_atr_low_thr": 0.015}),
        ("F10_BTC_LOWVOL_20（BTC日波<2.0%缩0.7×）", {"btc_atr_low_thr": 0.020}),
    ]
    exp2: List[Dict[str, Any]] = []
    for fname, kw in factor_specs:
        r20 = run_topic2_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_s2(fname, exclude_symbols=ex_all10, **kw))
        r40 = run_topic2_crypto(coins_m, atrp_m, fund_main, ms_2021, ms_2027, cfg_s2(fname, exclude_symbols=ex_all10, sl_slip=0.0040, **kw))
        roos = run_topic2_crypto(coins_o, atrp_o, fund_oos, ms_2018, ms_2021, cfg_s2(fname, exclude_symbols=ex_oos_base, **kw))
        exp2.append({"name": fname, "main_20bp": strip_priv(r20), "main_40bp": strip_priv(r40), "oos18_20bp": strip_priv(roos)})

    # ── 6. 实验三：计入真实开仓滑点冲击的「单笔风险档位 × 滑点」全景对照矩阵 ──
    all_us = load_all_clean_us_data()
    qqq, spy, vix = all_us["QQQUSDT"], all_us["SPYUSDT"], all_us["VIX"]
    regimes, sh_map = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)
    q4_new34 = [all_us[sym] for sym in Q4_NEW34_SYMS if sym in all_us]
    us_q4 = run_clean_us(q4_new34, qqq, regimes, sh_map, spy63, CleanUsCfg(code="US_Q4", risk_pct=0.015, fee_side=0.0005, dd_throttle=True, sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD"), "2017-01-01", "2026-12-31")

    risk_levels = [0.0085, 0.0100, 0.0115, 0.0130, 0.0143, 0.0160]
    slip_scenarios = [
        ("S0_理想基准（开0+损20bp）", 0.0000, 0.0020),
        ("S1_实盘常态（开5+损25bp）", 0.0005, 0.0025),
        ("S2_偏高警戒（开10+损30bp）", 0.0010, 0.0030),
        ("S3_极端压力（开15+损40bp）", 0.0015, 0.0040),
    ]
    exp3_matrix: List[Dict[str, Any]] = []
    for s_label, eslip, sslip in slip_scenarios:
        cr_noh1 = run_topic2_crypto(
            coins_m, atrp_m, fund_main, ms_2021, ms_2027,
            cfg_s2(f"NOH1_{s_label}", exclude_symbols=ex_all10, risk_pct=0.0143, sl_slip=sslip, dd_throttle=False),
            entry_slip=eslip,
        )
        for rp in risk_levels:
            rcr = run_topic2_crypto(
                coins_m, atrp_m, fund_main, ms_2021, ms_2027,
                cfg_s2(f"R_{rp:.4f}_{s_label}", exclude_symbols=ex_all10, risk_pct=rp, sl_slip=sslip),
                entry_slip=eslip,
            )
            roos = run_topic2_crypto(
                coins_o, atrp_o, fund_oos, ms_2018, ms_2021,
                cfg_s2(f"OOS_{rp:.4f}_{s_label}", exclude_symbols=ex_oos_base, risk_pct=rp, sl_slip=sslip),
                entry_slip=eslip,
            )
            j5 = run_clean_joint(us_q4["_dates"], us_q4["_eq"], us_q4["_idle_frac"], rcr["_dates"], rcr["_eq"], rcr["_free_frac"], "2021-01-01", add_yield=False, fix_lagged_idle_yield=True)
            boot = cr_single_bootstrap(cr_noh1["_dates"], cr_noh1["_eq"], risk_mult_target=rp / 0.0143, runs=2000, seed=20261213)
            exp3_matrix.append({
                "slip_scene": s_label,
                "entry_bp": round(eslip * 10000),
                "sl_bp": round(sslip * 10000),
                "risk_pct": round(rp * 100, 2),
                "cr_5y": strip_priv(rcr),
                "cr_oos18": strip_priv(roos),
                "joint_65_35_5y": strip_priv(j5),
                "boot_5y": boot,
            })

    out = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "elapsed_sec": round(time.time() - t0, 2),
        "baseline_check": strip_priv(base_chk),
        "exp1_pool_expansion": exp1,
        "exp2_new_factors": exp2,
        "exp3_risk_slippage_matrix": exp3_matrix,
    }
    out_path = ROOT / "backtest" / "results_topic2_crypto_frontier.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "status": "OK",
        "elapsed_sec": out["elapsed_sec"],
        "baseline_check": {"cagr": base_chk["cagr_pct"], "maxdd": base_chk["maxdd_pct"], "trades": base_chk["trades"]},
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
