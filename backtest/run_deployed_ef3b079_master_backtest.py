"""现网已落地系统（ef3b079）全周期、全维度、零未来函数综合回溯引擎。

覆盖对象（严格只读生产代码）：
  1. 美股线：SOP_US_v4 B 1.5% 核卫（关闭引擎 B/C，仅引擎 A4 + 闲钱扫入 QQQ + 宏观三态 + H1_US 15%/22% 动态降档 + 35% 熔断清零 QQQ）
     - 区间：近 10 年（2017–2026）、27 年全历史（2000–2026）、真样本外（2000–2016）
     - 池对比：现网主池 34（MAIN34）、混合 27 年池（HYB27）、暴雷混池 53（CRASHMIX）、零重叠蓝筹池 34（INDEP34）及 QQQ 买入持有基准
  2. 加密线：SOP_Crypto_v7 4H 多空双引擎（核心 6 币 + 1.43% 风险 + H1a 18%/28% + 40% 熔断 + 真实 8H 资金费率 + 20bp 止损滑点）
     - 区间：5.3 年主段（2021–2026）与 2018–2020 真样本外（OOS18 6 主流币）
     - 对照：1.15% H1b 稳健档、40bp 极端滑点、2 倍费率与 BTC 买入持有基准
  3. 跨赛道 65/35 联合组合（H5b ±8% 偏离度带宽 + 单次 ≤15% 总净值上限 + 0.05% 划转摩擦）：
     - 5.3 年严格实盘重叠期（2021–2026）与 8.3 年拼接全周期（2018–2026）
     - 含闲置生息（美股 Simple Earn 4.0% + 加密 BFUSD/LDUSDT 4.5%）及双线极限压力测试
"""
from __future__ import annotations

import bisect
import csv
import json
import math
import os
import random
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
SCRATCH_DIR = ROOT / "backtest" / "audit_scratch_20261210"
sys.path.insert(0, str(SCRATCH_DIR))
sys.path.insert(0, str(ROOT))

import us_engine as ue  # noqa: E402
from bot.core.strategy_crypto_v7 import Bar4H, CoinPrecomputed, aggregate_utc_daily  # noqa: E402

D4_DIR = ROOT / "backtest" / "data" / "v6_longterm"
FUND_DIR = ROOT / "backtest" / "data" / "crypto_v8_audit"
CORE6 = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "LINKUSDT", "SUIUSDT"]
OOS6 = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "LINKUSDT", "ADAUSDT", "XRPUSDT"]


def compute_top_drawdowns(dates: List[str], eq: List[float], top_n: int = 3) -> List[Dict[str, Any]]:
    """提取净值曲线中互不重叠的前 N 大回撤区间（峰顶日、谷底日、修复日、回撤%、水下交易日）。"""
    if not eq or len(eq) != len(dates):
        return []
    episodes: List[Dict[str, Any]] = []
    peak_val = eq[0]
    peak_idx = 0
    in_dd = False
    trough_val = eq[0]
    trough_idx = 0

    for i, val in enumerate(eq):
        if val >= peak_val:
            if in_dd and peak_val > 0:
                dd_pct = (peak_val - trough_val) / peak_val * 100.0
                if dd_pct > 1.0:
                    episodes.append({
                        "peak_date": dates[peak_idx],
                        "trough_date": dates[trough_idx],
                        "recovery_date": dates[i],
                        "dd_pct": round(dd_pct, 2),
                        "duration_bars": i - peak_idx,
                        "to_trough_bars": trough_idx - peak_idx,
                    })
            peak_val = val
            peak_idx = i
            trough_val = val
            trough_idx = i
            in_dd = False
        else:
            in_dd = True
            if val < trough_val:
                trough_val = val
                trough_idx = i

    if in_dd and peak_val > 0:
        dd_pct = (peak_val - trough_val) / peak_val * 100.0
        if dd_pct > 1.0:
            episodes.append({
                "peak_date": dates[peak_idx],
                "trough_date": dates[trough_idx],
                "recovery_date": "未修复(截至期末)",
                "dd_pct": round(dd_pct, 2),
                "duration_bars": len(eq) - 1 - peak_idx,
                "to_trough_bars": trough_idx - peak_idx,
            })

    episodes.sort(key=lambda x: -x["dd_pct"])
    return episodes[:top_n]


def summarize_daily_curve(dates: List[str], eq: List[float], bars_per_year: float = 252.0) -> Dict[str, Any]:
    """根据逐日净值序列计算全维度绩效与逐年收益/回撤字典。"""
    if not eq or len(eq) < 2:
        return {}
    n = len(eq)
    yrs = max(0.25, n / bars_per_year)
    fin = eq[-1]
    ret_pct = (fin / eq[0] - 1.0) * 100.0
    cagr_pct = ((fin / eq[0]) ** (1.0 / yrs) - 1.0) * 100.0

    rets = [(eq[i] - eq[i - 1]) / eq[i - 1] for i in range(1, n) if eq[i - 1] > 0]
    peak = eq[0]
    peak_i = 0
    maxdd = 0.0
    maxuw = 0
    dds: List[float] = []
    for i, v in enumerate(eq):
        if v >= peak:
            peak = v
            peak_i = i
        dd = (peak - v) / peak if peak > 0 else 0.0
        dds.append(dd)
        if dd > maxdd:
            maxdd = dd
        if i - peak_i > maxuw:
            maxuw = i - peak_i

    ulcer = math.sqrt(sum(d * d for d in dds) / len(dds)) * 100.0 if dds else 0.0
    mean = sum(rets) / len(rets) if rets else 0.0
    sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / max(1, len(rets) - 1)) if rets else 0.0
    sharpe = (mean / sd * math.sqrt(bars_per_year)) if sd > 1e-12 else 0.0
    dn = [r for r in rets if r < 0]
    dsd = math.sqrt(sum(r * r for r in dn) / len(dn)) if dn else 0.0
    sortino = (mean / dsd * math.sqrt(bars_per_year)) if dsd > 1e-12 else 0.0

    srt = sorted(rets)
    k95 = max(1, int(len(srt) * 0.05))
    k99 = max(1, int(len(srt) * 0.01))
    cvar95 = (sum(srt[:k95]) / k95 * 100.0) if srt else 0.0
    cvar99 = (sum(srt[:k99]) / k99 * 100.0) if srt else 0.0

    yearly: Dict[str, Dict[str, float]] = {}
    yr_open_eq: Dict[str, float] = {}
    yr_eqs: Dict[str, List[float]] = {}
    for i, d in enumerate(dates):
        y = d[:4]
        if y not in yr_open_eq:
            yr_open_eq[y] = eq[i - 1] if i > 0 else eq[0]
            yr_eqs[y] = [yr_open_eq[y]]
        yr_eqs[y].append(eq[i])
    for y, seq in yr_eqs.items():
        y_ret = (seq[-1] / seq[0] - 1.0) * 100.0 if seq[0] > 0 else 0.0
        pk_y = seq[0]
        mdd_y = 0.0
        for v in seq:
            pk_y = max(pk_y, v)
            if pk_y > 0:
                mdd_y = max(mdd_y, (pk_y - v) / pk_y * 100.0)
        yearly[y] = {"ret_pct": round(y_ret, 2), "maxdd_pct": round(mdd_y, 2)}

    maxdd_pct = maxdd * 100.0
    calmar = (cagr_pct / maxdd_pct) if maxdd_pct > 1e-9 else 0.0
    months_per_bar = 12.0 / bars_per_year
    return {
        "start_date": dates[0],
        "end_date": dates[-1],
        "years": round(yrs, 2),
        "ret_pct": round(ret_pct, 2),
        "cagr_pct": round(cagr_pct, 2),
        "maxdd_pct": round(maxdd_pct, 2),
        "calmar": round(calmar, 2),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "ulcer": round(ulcer, 2),
        "maxuw_months": round(maxuw * months_per_bar, 1),
        "cvar95_daily_pct": round(cvar95, 2),
        "cvar99_daily_pct": round(cvar99, 2),
        "yearly": yearly,
        "top3_drawdowns": compute_top_drawdowns(dates, eq, 3),
    }


@dataclass
class UsCfg:
    label: str
    risk_pct: float = 0.015
    fee_side: float = 0.0005
    slip_side: float = 0.0
    enable_c: bool = False
    dd_throttle: bool = True
    d1: float = 0.15
    d2: float = 0.22
    r1: float = 0.65
    r2: float = 0.35
    c1: float = 0.75
    c2: float = 0.50
    breaker_dd: float = 0.35


def run_us(pool, qqq, regimes, spy63, cfg: UsCfg, start: str, end: str) -> Dict[str, Any]:
    """严格对齐 ef3b079 美股实盘口径（EMA100 + 阳线 + 关B + 可选关C + H1_US + 35% 熔断清零 QQQ）。"""
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in pool}
    cash = 10000.0
    core_qty = 0.0
    active: Dict[str, Dict[str, Any]] = {}
    last_sig: Dict[str, int] = {}
    pending: List[Dict[str, Any]] = []
    peak = 10000.0
    latched = False
    trips = 0
    trades = 0
    wins = 0
    gross_win = 0.0
    gross_loss = 0.0
    t1_days = 0
    t2_days = 0
    sum_qqq_pct = 0.0
    sum_idle_pct = 0.0
    sum_sat_pct = 0.0
    pnl_by_sym: Dict[str, float] = {}
    pnl_by_eng: Dict[str, float] = {}
    eq_series: List[float] = []
    idle_cash_series: List[float] = []
    lookahead_violations = 0

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        prev_reg = regimes.get(dates[di - 1], 2) if di > 0 else 2

        # 1) 引擎 C 待平仓
        for sym in [s for s, p in active.items() if p["pending_exit"]]:
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None:
                continue
            if si <= active[sym]["entry_i"]:
                lookahead_violations += 1
            ex = us.bars[si]["open"] * (1.0 - cfg.slip_side)
            q_ = active[sym]["qty"]
            pnl = q_ * ex * (1.0 - cfg.fee_side) - q_ * active[sym]["entry"] * (1.0 + cfg.fee_side)
            pnl_by_sym[sym] = pnl_by_sym.get(sym, 0.0) + pnl
            pnl_by_eng[active[sym]["eng"]] = pnl_by_eng.get(active[sym]["eng"], 0.0) + pnl
            if pnl > 0:
                wins += 1
                gross_win += pnl
            else:
                gross_loss += abs(pnl)
            cash += q_ * ex * (1.0 - cfg.fee_side)
            del active[sym]
            trades += 1

        # 2) 深熊护盾清零 QQQ 或熔断联动清零 QQQ
        sh_frac = 1.0 if prev_reg == 2 else (0.5 if prev_reg == 1 else 0.0)
        if (sh_frac <= 0.0 or latched) and core_qty > 0.0:
            cash += core_qty * qb["open"] * (1.0 - cfg.slip_side) * (1.0 - cfg.fee_side)
            core_qty = 0.0

        # 3) 开盘净值与 H1_US 降档乘数
        open_eq = cash + core_qty * qb["open"]
        sat_not = 0.0
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            px = us.bars[si]["open"] if si is not None else p["entry"]
            open_eq += p["qty"] * px
            sat_not += p["qty"] * px

        risk_mult = 1.0
        core_cap = 1.0
        if cfg.dd_throttle and peak > 0 and (not latched):
            dd_now = (peak - open_eq) / peak
            if dd_now >= cfg.d2:
                risk_mult, core_cap = cfg.r2, cfg.c2
                t2_days += 1
            elif dd_now >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1
                t1_days += 1

        # 4) 卫星开仓（仅当未熔断）
        if pending and (not latched):
            pending.sort(key=lambda x: -x["rs"])
            cntA = sum(1 for p in active.values() if p["eng"] == "A")
            cntC = sum(1 for p in active.values() if p["eng"] == "C")
            capC = 2 if cfg.enable_c else 0
            max_slots = 4 + capC
            for c in pending:
                if c["symbol"] in active or len(active) >= max_slots:
                    continue
                if c["eng"] == "A" and cntA >= 4:
                    continue
                if c["eng"] == "C" and cntC >= capC:
                    continue
                us = by[c["symbol"]]
                si = us.by_date.get(ds)
                if si is None:
                    continue
                if si != c["sig_si"] + 1 and ds <= c["sig_ds"]:
                    lookahead_violations += 1
                ent = us.bars[si]["open"] * (1.0 + cfg.slip_side)
                sd = ent - c["sl"]
                if sd <= 0 or sd < 0.5 * c["atr"] or sd > 5.0 * c["atr"]:
                    continue
                risk_usd = open_eq * cfg.risk_pct * risk_mult
                target = min((risk_usd / sd) * ent, min(open_eq * 0.50, max(0.0, open_eq * 1.0 - sat_not)))
                if target < 50.0:
                    continue
                need = target * (1.0 + cfg.fee_side)
                if cash < need and core_qty > 0.0:
                    deficit = need - cash
                    q_sell_px = qb["open"] * (1.0 - cfg.slip_side)
                    sq = min(core_qty, deficit / (q_sell_px * (1.0 - cfg.fee_side)))
                    if sq > 0.0:
                        cash += sq * q_sell_px * (1.0 - cfg.fee_side)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0
                afford = cash / (1.0 + cfg.fee_side)
                final = min(target, afford)
                if final < 50.0:
                    continue
                qty = final / ent
                cash -= final * (1.0 + cfg.fee_side)
                active[c["symbol"]] = {
                    "symbol": c["symbol"], "eng": c["eng"], "qty": qty, "entry": ent,
                    "cur_sl": c["sl"], "peak": ent, "entry_i": si, "hold": 0, "pending_exit": False,
                }
                sat_not += final
                if c["eng"] == "A":
                    cntA += 1
                else:
                    cntC += 1
        pending = []

        # 5) QQQ 核卫闲钱扫入（受 H1_US core_cap 与 5% 死区约束）
        eff_sh = min(sh_frac, core_cap) if (sh_frac > 0.0 and core_cap < 1.0) else sh_frac
        if (not latched) and eff_sh > 0.0:
            open_eq2 = cash + core_qty * qb["open"]
            sat_val = 0.0
            for p in active.values():
                us = by[p["symbol"]]
                si = us.by_date.get(ds)
                px = us.bars[si]["open"] if si is not None else p["entry"]
                open_eq2 += p["qty"] * px
                sat_val += p["qty"] * px
            cur_q = core_qty * qb["open"]
            free = max(0.0, open_eq2 - sat_val)
            tgt = free * eff_sh
            diff = tgt - cur_q
            if (cur_q <= 1e-6 and tgt >= 0.05 * open_eq2) or abs(diff) >= 0.05 * open_eq2:
                if diff > 0.0:
                    buy = min(diff, cash / (1.0 + cfg.fee_side))
                    if buy >= 50.0:
                        core_qty += buy / (qb["open"] * (1.0 + cfg.slip_side))
                        cash -= buy * (1.0 + cfg.fee_side)
                elif core_qty > 0.0:
                    sell = min(-diff, cur_q)
                    sq = min(core_qty, sell / qb["open"])
                    if sq > 0.0:
                        cash += sq * qb["open"] * (1.0 - cfg.slip_side) * (1.0 - cfg.fee_side)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0

        # 6) 盘中止损
        closed: List[str] = []
        for sym, p in active.items():
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None or si <= p["entry_i"]:
                continue
            b = us.bars[si]
            if b["low"] <= p["cur_sl"]:
                ex = (min(b["open"], p["cur_sl"]) if b["open"] <= p["cur_sl"] else p["cur_sl"]) * (1.0 - cfg.slip_side)
                pnl = p["qty"] * ex * (1.0 - cfg.fee_side) - p["qty"] * p["entry"] * (1.0 + cfg.fee_side)
                pnl_by_sym[sym] = pnl_by_sym.get(sym, 0.0) + pnl
                pnl_by_eng[p["eng"]] = pnl_by_eng.get(p["eng"], 0.0) + pnl
                if pnl > 0:
                    wins += 1
                    gross_win += pnl
                else:
                    gross_loss += abs(pnl)
                cash += p["qty"] * ex * (1.0 - cfg.fee_side)
                closed.append(sym)
                trades += 1
        for s in closed:
            del active[s]

        # 7) 收盘逐日盯市
        qqq_val = core_qty * qb["close"]
        sat_close = 0.0
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            px = us.bars[si]["close"] if si is not None else p["entry"]
            sat_close += p["qty"] * px
        close_eq = cash + qqq_val + sat_close
        if close_eq > peak:
            peak = close_eq
        dd = (peak - close_eq) / peak if peak > 0 else 0.0
        if (not latched) and cfg.breaker_dd > 0 and dd >= cfg.breaker_dd:
            latched = True
            trips += 1

        eq_series.append(close_eq)
        idle_cash_series.append(max(0.0, cash) / max(close_eq, 1e-9))
        if close_eq > 0:
            sum_qqq_pct += qqq_val / close_eq * 100.0
            sum_sat_pct += sat_close / close_eq * 100.0
            sum_idle_pct += max(0.0, cash) / close_eq * 100.0

        # 8) 收盘后信号扫描（严格次日开盘成交）
        if latched:
            continue
        reg = regimes.get(ds, 2)
        sp_r = spy63.get(ds, math.nan)
        for us in pool:
            si = us.by_date.get(ds)
            if si is None:
                continue
            b = us.bars[si]
            if us.symbol in active:
                p = active[us.symbol]
                if si > p["entry_i"]:
                    p["hold"] += 1
                    if p["eng"] == "A" and not math.isnan(us.atr14[si]):
                        if b["high"] > p["peak"]:
                            p["peak"] = b["high"]
                        nsl = p["peak"] - 3.5 * us.atr14[si]
                        if nsl > p["cur_sl"]:
                            p["cur_sl"] = nsl
                    elif p["eng"] == "C":
                        if (not math.isnan(us.sma5[si]) and b["close"] > us.sma5[si]) or p["hold"] >= 10:
                            p["pending_exit"] = True
                continue
            if us.symbol == "QQQUSDT":
                continue
            if (si < 200 or math.isnan(us.ema100[si]) or math.isnan(us.ema200[si])
                    or math.isnan(us.atr14[si]) or us.atr14[si] <= 0
                    or math.isnan(us.hh40[si]) or math.isnan(us.rsi2[si]) or math.isnan(us.sma5[si])):
                continue
            if math.isnan(us.atrpct[si]) or us.atrpct[si] < 2.5:
                continue
            if us.symbol in last_sig and (di - last_sig[us.symbol] < 3):
                continue
            my_r = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
            rs_ok = math.isnan(sp_r) or (not math.isnan(my_r) and my_r >= sp_r)
            rs_val = (my_r - sp_r) if (not math.isnan(my_r) and not math.isnan(sp_r)) else 0.0
            is_etf = us.cat == "etf_pos"
            reg1_ok = (reg != 1) or (rs_val >= 0.15)
            vol_ok = (not math.isnan(us.volsma20[si]) and us.volsma20[si] > 0 and b["volume"] >= 1.2 * us.volsma20[si])

            sigA = (not is_etf) and (reg >= 1) and reg1_ok and vol_ok and b["close"] > us.ema100[si] and b["close"] > b["open"] and rs_ok and b["close"] > us.hh40[si]
            sigC = cfg.enable_c and (reg == 2) and b["close"] > us.ema200[si] and us.rsi2[si] <= 3.0
            if sigA:
                pending.append({"symbol": us.symbol, "eng": "A", "sl": b["close"] - 2.0 * us.atr14[si], "atr": us.atr14[si], "rs": rs_val, "sig_si": si, "sig_ds": ds})
                last_sig[us.symbol] = di
            elif sigC:
                pending.append({"symbol": us.symbol, "eng": "C", "sl": b["close"] - 3.0 * us.atr14[si], "atr": us.atr14[si], "rs": rs_val, "sig_si": si, "sig_ds": ds})
                last_sig[us.symbol] = di

    n_days = max(1, len(dates))
    summary = summarize_daily_curve(dates, eq_series, bars_per_year=252.0)
    tot_pnl = sum(pnl_by_sym.values())
    top_syms = sorted(pnl_by_sym.items(), key=lambda x: -x[1])
    top2_share = (sum(v for _, v in top_syms[:2]) / tot_pnl * 100.0) if abs(tot_pnl) > 1e-9 else 0.0
    summary.update({
        "label": cfg.label,
        "trades": trades,
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "profit_factor": round(gross_win / max(gross_loss, 1e-9), 2),
        "trips": trips,
        "h1_t1_days": t1_days,
        "h1_t2_days": t2_days,
        "avg_qqq_pct": round(sum_qqq_pct / n_days, 1),
        "avg_sat_pct": round(sum_sat_pct / n_days, 1),
        "avg_idle_cash_pct": round(sum_idle_pct / n_days, 1),
        "top2_pnl_share_pct": round(top2_share, 1),
        "top5_syms": [[s, round(v / max(abs(tot_pnl), 1e-9) * 100.0, 1)] for s, v in top_syms[:5]],
        "pnl_by_eng": {k: round(v / max(abs(tot_pnl), 1e-9) * 100.0, 1) for k, v in pnl_by_eng.items()},
        "lookahead_violations": lookahead_violations,
        "_dates": dates,
        "_eq": eq_series,
        "_idle_frac": idle_cash_series,
    })
    return summary


def run_qqq_bh(qqq, start: str, end: str) -> Dict[str, Any]:
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    p0 = qqq.bars[qqq.by_date[dates[0]]]["open"]
    eq = [10000.0 * qqq.bars[qqq.by_date[d]]["close"] / p0 for d in dates]
    out = summarize_daily_curve(dates, eq, bars_per_year=252.0)
    out["label"] = "QQQ 买入持有基准"
    return out


def load4h(path: Path) -> List[Bar4H]:
    out: List[Bar4H] = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        for row in r:
            ot = int(row["open_time"])
            ct = int(row["close_time"])
            dt = datetime.fromtimestamp(ot / 1000.0, tz=timezone.utc)
            out.append(Bar4H(
                ot, ct, float(row["open"]), float(row["high"]), float(row["low"]),
                float(row["close"]), float(row["volume"]),
                dt.year * 10000 + dt.month * 100 + dt.day, dt.strftime("%Y-%m-%d"), dt.weekday() >= 5,
            ))
    return out


def load_funding(sym: str) -> Tuple[List[int], List[float]]:
    p = FUND_DIR / f"funding_{sym}.csv"
    times, rates = [], []
    if not p.exists():
        return times, rates
    with open(p, encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        for row in r:
            times.append(int(row["fundingTime"]))
            rates.append(float(row["fundingRate"]))
    return times, rates


def run_crypto(
    bars_by_sym: Dict[str, List[Bar4H]],
    funding_by_sym: Dict[str, Tuple[List[int], List[float]]],
    start_ms: int,
    end_ms: int,
    label: str,
    risk_pct: float = 0.0143,
    fee_side: float = 0.0005,
    sl_slip: float = 0.0020,
    dd_throttle: bool = True,
    d1: float = 0.18,
    d2: float = 0.28,
    m1: float = 0.65,
    m2: float = 0.35,
    breaker_dd: float = 0.40,
) -> Dict[str, Any]:
    """独立加密 4H 双引擎回测（真实 8H 资金费率 + H1a/H1b + 40% 熔断 + 每日 UTC 收盘净值输出）。"""
    btc_1d = aggregate_utc_daily(bars_by_sym["BTCUSDT"])
    coins = {s: CoinPrecomputed(s, b, btc_1d) for s, b in bars_by_sym.items()}
    all_ts = sorted({b.open_time_ms for bl in bars_by_sym.values() for b in bl if start_ms <= b.open_time_ms < end_ms})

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
    t1_bars = 0
    t2_bars = 0
    sum_margin_util = 0.0
    eng_stats = {"V6": {"trades": 0, "wins": 0, "pnl": 0.0}, "DC": {"trades": 0, "wins": 0, "pnl": 0.0}}
    dir_stats = {"LONG": {"trades": 0, "wins": 0, "pnl": 0.0}, "SHORT": {"trades": 0, "wins": 0, "pnl": 0.0}}
    daily_eq: Dict[str, float] = {}
    daily_free_frac: Dict[str, float] = {}
    bars_4h_eq: List[float] = []
    lookahead_violations = 0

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
        if dd_throttle and peak > 0 and (not latched):
            dd_now = (peak - cur_mtm) / peak
            if dd_now >= d2:
                risk_mult = m2
                t2_bars += 1
            elif dd_now >= d1:
                risk_mult = m1
                t1_bars += 1

        if pending and (not latched):
            due = sorted([p for p in pending if p["entry_ms"] == ts], key=lambda x: -x["score"])
            pending = [p for p in pending if p["entry_ms"] > ts]
            for c in due:
                if c["sym"] in open_map or len(open_map) >= 3:
                    continue
                d = c["dir"]
                ent = c["entry_open"]
                dist = (ent - c["sl"]) if d == 1 else (c["sl"] - ent)
                if dist <= 0 or dist < 0.5 * c["atr"] or dist > 5.0 * c["atr"]:
                    continue
                cur_not = sum(p["notional"] for p in open_map.values())
                avail = eq * 3.0 - cur_not
                if avail <= 50:
                    continue
                r_usd = eq * risk_pct * risk_mult
                raw_not = (r_usd / dist) * ent
                cap = min(eq * 0.714, avail)
                notional = min(raw_not, cap)
                qty = notional / ent
                if qty <= 0 or notional < 20:
                    continue
                tp = (ent + d * c["tp_mult"] * dist) if c["tp_mult"] > 0 else 0.0
                open_map[c["sym"]] = {
                    "sym": c["sym"], "eng": c["eng"], "dir": d, "entry_ms": ts,
                    "entry": ent, "cur_sl": c["sl"], "qty": qty, "notional": notional,
                    "tp": tp, "trail": c["trail_atr"], "peak": ent,
                }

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
                    ex, closed = (bar.open if bar.open >= p["tp"] else p["tp"]), True
                elif p["trail"] > 0 and not math.isnan(cd.h_atr14[bi]):
                    if bar.high > p["peak"]:
                        p["peak"] = bar.high
                    tr = p["peak"] - p["trail"] * cd.h_atr14[bi]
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
                    if tr < p["cur_sl"]:
                        p["cur_sl"] = tr
            if closed:
                if is_sl:
                    ex = ex * (1.0 - sl_slip) if p["dir"] == 1 else ex * (1.0 + sl_slip)
                gross = p["dir"] * p["qty"] * (ex - p["entry"])
                fees = p["qty"] * (p["entry"] + ex) * fee_side
                fund = funding_of(sym, p["entry_ms"], bar.close_time_ms, p["dir"], p["notional"])
                net_pnl = gross - fees - fund
                eq += net_pnl
                total_funding += fund
                trades += 1
                if net_pnl > 0:
                    wins += 1
                    gross_win += net_pnl
                else:
                    gross_loss += abs(net_pnl)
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
        for s in to_close:
            del open_map[s]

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
        if (not latched) and breaker_dd > 0 and dd >= breaker_dd:
            latched = True
            trips += 1

        margin_used = cur_not_close / 5.0  # 5x account leverage -> 20% initial margin occupied
        free_frac = max(0.0, mtm - margin_used) / max(mtm, 1e-9)
        sum_margin_util += (margin_used / max(mtm, 1e-9)) * 100.0
        bars_4h_eq.append(mtm)

        dt_str = datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        daily_eq[dt_str] = mtm
        daily_free_frac[dt_str] = free_frac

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
            atr = cd.h_atr14[bi]
            if math.isnan(atr) or atr <= 0 or math.isnan(cd.h_e200[bi]):
                continue
            d = 0
            sl = tp_m = tr_a = 0.0
            eng = "V6"
            if (not math.isnan(cd.h_bb_m[bi]) and not math.isnan(cd.h_bb_s[bi])
                    and not math.isnan(cd.h_rsi7[bi]) and not math.isnan(cd.h_rsi7[bi - 1])
                    and abs(x.close - x.open) <= 2.2 * atr
                    and (1.8 * cd.h_bb_s[bi] / atr) >= 1.6
                    and not math.isnan(cd.h_day_adx14[bi]) and cd.h_day_adx14[bi] >= 25.0):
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
                vol_ok = not math.isnan(cd.h_vol_sma20[bi]) and x.volume >= 1.2 * cd.h_vol_sma20[bi]
                if vol_ok and cd.h_day_ready[bi] and cd.h_day_bull[bi] and x.close > cd.hh40[bi] and x.close > cd.h_e200[bi]:
                    d, sl, tr_a, eng = 1, x.close - 2.0 * atr, 3.5, "DC"
                elif vol_ok and cd.h_day_ready[bi] and cd.h_day_bear[bi] and x.close < cd.ll40[bi] and x.close < cd.h_e200[bi]:
                    d, sl, tr_a, eng = -1, x.close + 2.0 * atr, 3.5, "DC"
            if d != 0:
                last_sig[sym] = bi
                sc = cd.h_rs63[bi] if not math.isnan(cd.h_rs63[bi]) else 0.0
                pending.append({
                    "sym": sym, "eng": eng, "dir": d, "entry_ms": nxt.open_time_ms,
                    "entry_open": nxt.open, "sl": sl, "atr": atr, "tp_mult": tp_m,
                    "trail_atr": tr_a, "score": sc if d == 1 else -sc,
                })

    d_dates = sorted(daily_eq.keys())
    d_eq = [daily_eq[d] for d in d_dates]
    summary = summarize_daily_curve(d_dates, d_eq, bars_per_year=365.25)
    tot_pnl = eng_stats["V6"]["pnl"] + eng_stats["DC"]["pnl"]
    summary.update({
        "label": label,
        "trades": trades,
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "profit_factor": round(gross_win / max(gross_loss, 1e-9), 2),
        "trips": trips,
        "net_funding_usd": round(total_funding, 2),
        "t1_bars": t1_bars,
        "t2_bars": t2_bars,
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
        "lookahead_violations": lookahead_violations,
        "_dates": d_dates,
        "_eq": d_eq,
        "_free_frac": [daily_free_frac[d] for d in d_dates],
        "_4h_eq": bars_4h_eq,
    })
    return summary


def run_btc_bh(btc_bars: List[Bar4H], start_ms: int, end_ms: int) -> Dict[str, Any]:
    daily: Dict[str, float] = {}
    p0: Optional[float] = None
    for b in btc_bars:
        if start_ms <= b.open_time_ms < end_ms:
            if p0 is None:
                p0 = b.open
            daily[b.date_str] = 10000.0 * b.close / p0
    d_dates = sorted(daily.keys())
    out = summarize_daily_curve(d_dates, [daily[d] for d in d_dates], bars_per_year=365.25)
    out["label"] = "BTC 买入持有基准"
    return out


def boot_paths(
    eq_series: List[float],
    block: int,
    horizon: int,
    bars_per_year: float,
    runs: int = 2000,
    seed: int = 20261210,
    dyn_throttle: Optional[Tuple[float, float, float, float]] = None,
) -> Dict[str, Any]:
    """2,000 次移动块抽样（支持动态 H1 降档模拟，输出尾部回撤分布与触及熔断概率）。"""
    rets = [(eq_series[i] - eq_series[i - 1]) / eq_series[i - 1] for i in range(1, len(eq_series)) if eq_series[i - 1] > 0]
    rnd = random.Random(seed)
    n = len(rets)
    dds: List[float] = []
    cagrs: List[float] = []
    yrs = horizon / bars_per_year
    for _ in range(runs):
        seq: List[float] = []
        while len(seq) < horizon:
            k = rnd.randrange(0, n - block)
            seq.extend(rets[k : k + block])
        eq = 1.0
        pk = 1.0
        mx = 0.0
        for r in seq[:horizon]:
            mult = 1.0
            if dyn_throttle is not None and pk > 0:
                d1, d2, m1, m2 = dyn_throttle
                dd_now = (pk - eq) / pk
                if dd_now >= d2:
                    mult = m2
                elif dd_now >= d1:
                    mult = m1
            eq *= max(0.01, 1.0 + r * mult)
            if eq > pk:
                pk = eq
            dd = (pk - eq) / pk
            if dd > mx:
                mx = dd
        dds.append(mx * 100.0)
        cagrs.append((eq ** (1.0 / yrs) - 1.0) * 100.0)
    dds.sort()
    cagrs.sort()
    return {
        "med_cagr": round(cagrs[runs // 2], 2),
        "p50_dd": round(dds[runs // 2], 2),
        "p90_dd": round(dds[int(0.90 * runs)], 2),
        "p95_dd": round(dds[int(0.95 * runs)], 2),
        "p99_dd": round(dds[int(0.99 * runs)], 2),
        "p_ge_35": round(sum(1 for x in dds if x >= 35.0) / runs * 100.0, 1),
        "p_ge_40": round(sum(1 for x in dds if x >= 40.0) / runs * 100.0, 1),
    }


def align_and_simulate_joint(
    us_dates: List[str],
    us_eq: List[float],
    us_idle: List[float],
    cr_dates: List[str],
    cr_eq: List[float],
    cr_free: List[float],
    start_date: str,
    rebalance_mode: str = "H5B",  # NONE | H5B
    add_yield: bool = False,
    target_cr_w: float = 0.35,
    drift_band: float = 0.08,
    max_transfer_pct: float = 0.15,
    transfer_fee: float = 0.0005,
    us_earn_apr: float = 0.04,
    cr_earn_apr: float = 0.045,
) -> Dict[str, Any]:
    """严格按美股交易日与加密 UTC 日线逐日对齐模拟 65/35 联合组合与 H5b 再平衡。"""
    us_map = {d: (us_eq[i], us_idle[i]) for i, d in enumerate(us_dates) if d >= start_date}
    cr_map = {d: (cr_eq[i], cr_free[i]) for i, d in enumerate(cr_dates) if d >= start_date}
    all_days = sorted(set(us_map.keys()) | set(cr_map.keys()))
    # 等到双边均有首日数据后开账
    first_both = next((d for d in all_days if d in us_map and d in cr_map), None)
    if not first_both:
        return {}
    all_days = [d for d in all_days if d >= first_both]

    us_val = 10000.0 * (1.0 - target_cr_w)
    cr_val = 10000.0 * target_cr_w
    prev_u, prev_u_idle = us_map[first_both]
    prev_c, prev_c_free = cr_map[first_both]

    out_dates: List[str] = [first_both]
    out_eq: List[float] = [10000.0]
    us_daily_rets: List[float] = []
    cr_daily_rets: List[float] = []
    corr_dates: List[str] = []
    rebal_count = 0

    for d in all_days[1:]:
        ru = 0.0
        rc = 0.0
        if d in us_map:
            cur_u, cur_u_idle = us_map[d]
            ru = (cur_u / prev_u - 1.0) if prev_u > 0 else 0.0
            prev_u, prev_u_idle = cur_u, cur_u_idle
        if d in cr_map:
            cur_c, cur_c_free = cr_map[d]
            rc = (cur_c / prev_c - 1.0) if prev_c > 0 else 0.0
            prev_c, prev_c_free = cur_c, cur_c_free

        if add_yield:
            ru += (us_earn_apr / 365.25) * prev_u_idle
            rc += (cr_earn_apr / 365.25) * (0.85 * prev_c_free)

        us_val *= max(0.01, 1.0 + ru)
        cr_val *= max(0.01, 1.0 + rc)
        if d in us_map and d in cr_map:
            us_daily_rets.append(ru)
            cr_daily_rets.append(rc)
            corr_dates.append(d)

        tot = us_val + cr_val
        if rebalance_mode == "H5B" and tot > 1e-6:
            cr_w = cr_val / tot
            if abs(cr_w - target_cr_w) >= drift_band:
                diff_c = cr_val - tot * target_cr_w
                amt = min(abs(diff_c), tot * max_transfer_pct)
                if amt >= 10.0:
                    fee = amt * transfer_fee
                    if diff_c > 0:
                        cr_val -= amt
                        us_val += (amt - fee)
                    else:
                        us_val -= amt
                        cr_val += (amt - fee)
                    rebal_count += 1
                    tot = us_val + cr_val

        out_dates.append(d)
        out_eq.append(tot)

    res = summarize_daily_curve(out_dates, out_eq, bars_per_year=365.25)
    res["rebal_count"] = rebal_count
    res["_dates"] = out_dates
    res["_eq"] = out_eq

    def _corr(xs: List[float], ys: List[float]) -> Optional[float]:
        if len(xs) < 10:
            return None
        mx = sum(xs) / len(xs)
        my = sum(ys) / len(ys)
        vx = sum((x - mx) ** 2 for x in xs)
        vy = sum((y - my) ** 2 for y in ys)
        if vx <= 1e-12 or vy <= 1e-12:
            return 0.0
        cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        return round(cov / math.sqrt(vx * vy), 3)

    res["corr_full"] = _corr(us_daily_rets, cr_daily_rets)
    for tag, prefix in [("2020_q1", "2020-0"), ("2022_bear", "2022-"), ("2025", "2025-")]:
        pairs = [(u, c) for d, u, c in zip(corr_dates, us_daily_rets, cr_daily_rets) if (d[:7] in ("2020-01", "2020-02", "2020-03") if tag == "2020_q1" else d.startswith(prefix))]
        res[f"corr_{tag}"] = _corr([p[0] for p in pairs], [p[1] for p in pairs])
    return res


def splice_crypto_curves(oos: Dict[str, Any], main: Dict[str, Any]) -> Tuple[List[str], List[float], List[float]]:
    """将 2018-2020 OOS 加密日线净值与 2021-2026 主段加密日线净值无缝复利拼接。"""
    o_d, o_eq, o_fr = oos["_dates"], oos["_eq"], oos["_free_frac"]
    m_d, m_eq, m_fr = main["_dates"], main["_eq"], main["_free_frac"]
    # 以 2020-12-31 或 oos 末日为连接倍率
    scale = o_eq[-1] / m_eq[0] if m_eq and m_eq[0] > 0 else 1.0
    dates = list(o_d)
    eqs = list(o_eq)
    frs = list(o_fr)
    last_o = o_d[-1]
    for d, v, fr in zip(m_d, m_eq, m_fr):
        if d > last_o:
            dates.append(d)
            eqs.append(v * scale)
            frs.append(fr)
    return dates, eqs, frs


def main() -> None:
    syms, tags, _ = ue.load_all()
    qqq = syms["QQQUSDT"]
    spy = syms["SPYUSDT"]
    vix = syms["VIX"]
    regimes = ue.macro_regimes(qqq, vix)
    spy63 = ue.spy_r63_map(spy)

    main34 = [s for s in syms.values() if "main34" in tags[s.symbol]]
    hyb27 = [s for s in syms.values() if ("main34" in tags[s.symbol] or "legacy2000" in tags[s.symbol])]
    crash53 = [s for s in syms.values() if ("main34" in tags[s.symbol] or "crashed19" in tags[s.symbol])]
    indep34 = [s for s in syms.values() if "indep34" in tags[s.symbol]]

    # ── 1. 美股全维度回溯 ───────────────────────────────────────────────────────
    us_runs = {
        "US_DEPLOYED_10Y": run_us(main34, qqq, regimes, spy63, UsCfg("现网配置(关B/C+H1_US) · 主池10年", enable_c=False, dd_throttle=True), "2017-01-01", "2026-12-31"),
        "US_NO_C_NO_H1_10Y": run_us(main34, qqq, regimes, spy63, UsCfg("关B/C无H1对照 · 主池10年", enable_c=False, dd_throttle=False), "2017-01-01", "2026-12-31"),
        "US_OLD_WITH_C_H1_10Y": run_us(main34, qqq, regimes, spy63, UsCfg("旧版含引擎C+H1_US · 主池10年", enable_c=True, dd_throttle=True), "2017-01-01", "2026-12-31"),
        "US_DEPLOYED_STRESS_10Y": run_us(main34, qqq, regimes, spy63, UsCfg("现网配置(2倍费+20bp滑) · 主池10年", fee_side=0.0010, slip_side=0.0020, enable_c=False, dd_throttle=True), "2017-01-01", "2026-12-31"),
        "US_DEPLOYED_27Y": run_us(hyb27, qqq, regimes, spy63, UsCfg("现网配置(关B/C+H1_US) · 混合27年", enable_c=False, dd_throttle=True), "2000-01-01", "2026-12-31"),
        "US_NO_C_NO_H1_27Y": run_us(hyb27, qqq, regimes, spy63, UsCfg("关B/C无H1对照 · 混合27年", enable_c=False, dd_throttle=False), "2000-01-01", "2026-12-31"),
        "US_DEPLOYED_OOS_00_16": run_us(hyb27, qqq, regimes, spy63, UsCfg("现网配置 · 2000-2016真样本外", enable_c=False, dd_throttle=True), "2000-01-01", "2016-12-31"),
        "US_DEPLOYED_STRESS_27Y": run_us(hyb27, qqq, regimes, spy63, UsCfg("现网配置(2倍费+20bp滑) · 混合27年", fee_side=0.0010, slip_side=0.0020, enable_c=False, dd_throttle=True), "2000-01-01", "2026-12-31"),
        "US_CRASHMIX_10Y": run_us(crash53, qqq, regimes, spy63, UsCfg("现网配置 · 暴雷混池53(10年)", enable_c=False, dd_throttle=True), "2017-01-01", "2026-12-31"),
        "US_INDEP34_10Y": run_us(indep34, qqq, regimes, spy63, UsCfg("现网配置 · 零重叠蓝筹34(10年)", enable_c=False, dd_throttle=True), "2017-01-01", "2026-12-31"),
        "US_INDEP34_27Y": run_us(indep34, qqq, regimes, spy63, UsCfg("现网配置 · 零重叠蓝筹34(27年)", enable_c=False, dd_throttle=True), "2000-01-01", "2026-12-31"),
        "QQQ_BH_10Y": run_qqq_bh(qqq, "2017-01-01", "2026-12-31"),
        "QQQ_BH_27Y": run_qqq_bh(qqq, "2000-01-01", "2026-12-31"),
        "QQQ_BH_00_16": run_qqq_bh(qqq, "2000-01-01", "2016-12-31"),
    }

    us_boot = {
        "10Y_NO_H1": boot_paths(us_runs["US_NO_C_NO_H1_10Y"]["_eq"], 30, 1260, 252.0),
        "10Y_H1_PROD": boot_paths(us_runs["US_NO_C_NO_H1_10Y"]["_eq"], 30, 1260, 252.0, dyn_throttle=(0.15, 0.22, 0.65, 0.35)),
        "27Y_NO_H1": boot_paths(us_runs["US_NO_C_NO_H1_27Y"]["_eq"], 30, 1260, 252.0),
        "27Y_H1_PROD": boot_paths(us_runs["US_NO_C_NO_H1_27Y"]["_eq"], 30, 1260, 252.0, dyn_throttle=(0.15, 0.22, 0.65, 0.35)),
    }

    # ── 2. 加密全维度回溯 ───────────────────────────────────────────────────────
    bars_main = {s: load4h(D4_DIR / f"crypto_{s}_4h.csv") for s in CORE6}
    bars_oos = {s: load4h(FUND_DIR / f"oos18_{s}_4h.csv") for s in OOS6}
    fund_main = {s: load_funding(s) for s in CORE6}
    fund_oos = {s: load_funding(s) for s in OOS6}

    ms_2018 = int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    cr_runs = {
        "CR_DEPLOYED_MAIN": run_crypto(bars_main, fund_main, ms_2021, ms_2027, "现网加密 1.43% H1a(18/28, 20bp)", risk_pct=0.0143, sl_slip=0.0020, dd_throttle=True),
        "CR_NO_H1_MAIN": run_crypto(bars_main, fund_main, ms_2021, ms_2027, "加密 1.43% 无H1对照(20bp)", risk_pct=0.0143, sl_slip=0.0020, dd_throttle=False),
        "CR_STEADY_H1B_MAIN": run_crypto(bars_main, fund_main, ms_2021, ms_2027, "加密稳健档 1.15% H1b(18/28, 20bp)", risk_pct=0.0115, sl_slip=0.0020, dd_throttle=True),
        "CR_DEPLOYED_SLIP40_MAIN": run_crypto(bars_main, fund_main, ms_2021, ms_2027, "现网加密 1.43% H1a(40bp极端滑点)", risk_pct=0.0143, sl_slip=0.0040, dd_throttle=True),
        "CR_DEPLOYED_FEE2X_MAIN": run_crypto(bars_main, fund_main, ms_2021, ms_2027, "现网加密 1.43% H1a(2倍费率+20bp)", risk_pct=0.0143, fee_side=0.0010, sl_slip=0.0020, dd_throttle=True),
        "BTC_BH_MAIN": run_btc_bh(bars_main["BTCUSDT"], ms_2021, ms_2027),
        "CR_DEPLOYED_OOS18": run_crypto(bars_oos, fund_oos, ms_2018, ms_2021, "现网加密 1.43% H1a · 2018-2020真样本外", risk_pct=0.0143, sl_slip=0.0020, dd_throttle=True),
        "CR_NO_H1_OOS18": run_crypto(bars_oos, fund_oos, ms_2018, ms_2021, "加密 1.43% 无H1 · 2018-2020真样本外", risk_pct=0.0143, sl_slip=0.0020, dd_throttle=False),
        "CR_STEADY_H1B_OOS18": run_crypto(bars_oos, fund_oos, ms_2018, ms_2021, "加密 1.15% H1b · 2018-2020真样本外", risk_pct=0.0115, sl_slip=0.0020, dd_throttle=True),
        "CR_DEPLOYED_SLIP40_OOS18": run_crypto(bars_oos, fund_oos, ms_2018, ms_2021, "现网加密 1.43% H1a(40bp) · 2018-2020样本外", risk_pct=0.0143, sl_slip=0.0040, dd_throttle=True),
        "BTC_BH_OOS18": run_btc_bh(bars_oos["BTCUSDT"], ms_2018, ms_2021),
    }

    cr_boot = {
        "MAIN_143_NO_H1": boot_paths(cr_runs["CR_NO_H1_MAIN"]["_4h_eq"], 180, 10950, 365.25 * 6.0),
        "MAIN_143_H1A": boot_paths(cr_runs["CR_NO_H1_MAIN"]["_4h_eq"], 180, 10950, 365.25 * 6.0, dyn_throttle=(0.18, 0.28, 0.65, 0.35)),
        "MAIN_115_H1B": boot_paths(cr_runs["CR_STEADY_H1B_MAIN"]["_4h_eq"], 180, 10950, 365.25 * 6.0, dyn_throttle=(0.18, 0.28, 0.65, 0.35)),
    }

    # ── 3. 跨赛道 65/35 联合组合 ─────────────────────────────────────────────────
    us_m = cr_us = us_runs["US_DEPLOYED_10Y"]
    us_stress = us_runs["US_DEPLOYED_STRESS_10Y"]
    cr_m = cr_runs["CR_DEPLOYED_MAIN"]
    cr_s = cr_runs["CR_STEADY_H1B_MAIN"]
    cr_str = cr_runs["CR_DEPLOYED_SLIP40_MAIN"]

    joint_5y = {
        "P_US_ONLY": align_and_simulate_joint(us_m["_dates"], us_m["_eq"], us_m["_idle_frac"], cr_m["_dates"], cr_m["_eq"], cr_m["_free_frac"], "2021-01-01", rebalance_mode="NONE", target_cr_w=0.0, drift_band=9.0),
        "P_CR_ONLY": align_and_simulate_joint(us_m["_dates"], us_m["_eq"], us_m["_idle_frac"], cr_m["_dates"], cr_m["_eq"], cr_m["_free_frac"], "2021-01-01", rebalance_mode="NONE", target_cr_w=1.0, drift_band=9.0),
        "P_65_35_BH": align_and_simulate_joint(us_m["_dates"], us_m["_eq"], us_m["_idle_frac"], cr_m["_dates"], cr_m["_eq"], cr_m["_free_frac"], "2021-01-01", rebalance_mode="NONE"),
        "P_65_35_H5B_DEPLOYED": align_and_simulate_joint(us_m["_dates"], us_m["_eq"], us_m["_idle_frac"], cr_m["_dates"], cr_m["_eq"], cr_m["_free_frac"], "2021-01-01", rebalance_mode="H5B", add_yield=False),
        "P_65_35_H5B_YIELD": align_and_simulate_joint(us_m["_dates"], us_m["_eq"], us_m["_idle_frac"], cr_m["_dates"], cr_m["_eq"], cr_m["_free_frac"], "2021-01-01", rebalance_mode="H5B", add_yield=True),
        "P_65_35_H5B_STRESS": align_and_simulate_joint(us_stress["_dates"], us_stress["_eq"], us_stress["_idle_frac"], cr_str["_dates"], cr_str["_eq"], cr_str["_free_frac"], "2021-01-01", rebalance_mode="H5B", add_yield=False),
        "P_65_35_H5B_STEADY_115": align_and_simulate_joint(us_m["_dates"], us_m["_eq"], us_m["_idle_frac"], cr_s["_dates"], cr_s["_eq"], cr_s["_free_frac"], "2021-01-01", rebalance_mode="H5B", add_yield=False),
    }

    # 8.3 年拼接全周期（2018-01-01 .. 2026）
    sp_d_m, sp_eq_m, sp_fr_m = splice_crypto_curves(cr_runs["CR_DEPLOYED_OOS18"], cr_runs["CR_DEPLOYED_MAIN"])
    sp_d_s, sp_eq_s, sp_fr_s = splice_crypto_curves(cr_runs["CR_STEADY_H1B_OOS18"], cr_runs["CR_STEADY_H1B_MAIN"])
    sp_d_str, sp_eq_str, sp_fr_str = splice_crypto_curves(cr_runs["CR_DEPLOYED_SLIP40_OOS18"], cr_runs["CR_DEPLOYED_SLIP40_MAIN"])

    joint_8y = {
        "P_65_35_BH": align_and_simulate_joint(us_m["_dates"], us_m["_eq"], us_m["_idle_frac"], sp_d_m, sp_eq_m, sp_fr_m, "2018-01-01", rebalance_mode="NONE"),
        "P_65_35_H5B_DEPLOYED": align_and_simulate_joint(us_m["_dates"], us_m["_eq"], us_m["_idle_frac"], sp_d_m, sp_eq_m, sp_fr_m, "2018-01-01", rebalance_mode="H5B", add_yield=False),
        "P_65_35_H5B_YIELD": align_and_simulate_joint(us_m["_dates"], us_m["_eq"], us_m["_idle_frac"], sp_d_m, sp_eq_m, sp_fr_m, "2018-01-01", rebalance_mode="H5B", add_yield=True),
        "P_65_35_H5B_STRESS": align_and_simulate_joint(us_stress["_dates"], us_stress["_eq"], us_stress["_idle_frac"], sp_d_str, sp_eq_str, sp_fr_str, "2018-01-01", rebalance_mode="H5B", add_yield=False),
        "P_65_35_H5B_STEADY_115": align_and_simulate_joint(us_m["_dates"], us_m["_eq"], us_m["_idle_frac"], sp_d_s, sp_eq_s, sp_fr_s, "2018-01-01", rebalance_mode="H5B", add_yield=False),
    }

    joint_boot = {
        "JOINT_5Y_H5B": boot_paths(joint_5y["P_65_35_H5B_DEPLOYED"]["_eq"], 30, 1825, 365.25),
        "JOINT_8Y_H5B": boot_paths(joint_8y["P_65_35_H5B_DEPLOYED"]["_eq"], 30, 1825, 365.25),
    }

    # ── 4. 多资金规模实战推演（2W / 5W / 10W / 50W USDT）────────────────────────
    j5_d = joint_5y["P_65_35_H5B_DEPLOYED"]
    j5_y = joint_5y["P_65_35_H5B_YIELD"]
    j8_y = joint_8y["P_65_35_H5B_YIELD"]
    scale_table = []
    for cap_w in [20000, 50000, 100000, 500000]:
        us_cap = cap_w * 0.65
        cr_cap = cap_w * 0.35
        scale_table.append({
            "total_usdt": cap_w,
            "us_usdt": round(us_cap),
            "cr_usdt": round(cr_cap),
            "us_1r_usd": round(us_cap * 0.015, 1),
            "cr_1r_usd": round(cr_cap * 0.0143, 1),
            "est_5y_final_noyield": round(cap_w * (1.0 + j5_d["ret_pct"] / 100.0)),
            "est_5y_final_yield": round(cap_w * (1.0 + j5_y["ret_pct"] / 100.0)),
            "est_8y_final_yield": round(cap_w * (1.0 + j8_y["ret_pct"] / 100.0)),
            "est_worst_dd_usd_5y": round(cap_w * j5_d["maxdd_pct"] / 100.0),
        })

    def _strip_private(d: Dict[str, Any]) -> Dict[str, Any]:
        return {k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")} for k, v in d.items()}

    out = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "version_tag": "ef3b079",
        "us": _strip_private(us_runs),
        "us_boot": us_boot,
        "crypto": _strip_private(cr_runs),
        "crypto_boot": cr_boot,
        "joint_5y": _strip_private(joint_5y),
        "joint_8y": _strip_private(joint_8y),
        "joint_boot": joint_boot,
        "scale_table": scale_table,
    }

    out_path = ROOT / "backtest" / "results_deployed_ef3b079_master.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    # 严格零未来函数校验断言
    for k, v in us_runs.items():
        assert v.get("lookahead_violations", 0) == 0, f"US lookahead in {k}"
    for k, v in cr_runs.items():
        assert v.get("lookahead_violations", 0) == 0, f"Crypto lookahead in {k}"

    print(json.dumps({
        "status": "OK",
        "output": str(out_path),
        "us_10y": {k: us_runs["US_DEPLOYED_10Y"][k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades", "avg_qqq_pct", "avg_idle_cash_pct")},
        "us_27y": {k: us_runs["US_DEPLOYED_27Y"][k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades")},
        "cr_main": {k: cr_runs["CR_DEPLOYED_MAIN"][k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades", "net_funding_usd")},
        "cr_oos18": {k: cr_runs["CR_DEPLOYED_OOS18"][k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades", "net_funding_usd")},
        "joint_5y": {k: joint_5y["P_65_35_H5B_DEPLOYED"][k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe", "rebal_count", "corr_full")},
        "joint_5y_yield": {k: joint_5y["P_65_35_H5B_YIELD"][k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe")},
        "joint_8y": {k: joint_8y["P_65_35_H5B_DEPLOYED"][k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe", "rebal_count", "corr_full")},
        "joint_8y_yield": {k: joint_8y["P_65_35_H5B_YIELD"][k] for k in ("ret_pct", "cagr_pct", "maxdd_pct", "calmar", "sharpe")},
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
