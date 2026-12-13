"""SOP_US_v4 观察池容量扩张（K = 20 / 28 / 36 / 45 / 60 / 95）27 年零未来函数严格认证脚本。

严格只读生产代码，基于现网 ef3b079 SOP_US_v4 B 1.5% 口径（A4/B0/C0 + QQQ核卫 + H1_US + 35%熔断）：
  - 轨 A：95 只非 ETF 全池按时点季度 PIT 选池（零事后偏见），测试 K = 20 / 28 / 36 / 45 / 60 / 95
          覆盖 2002-2016 真样本外、2017-2026 近十年（含QQQ & 纯卫星）、2002-2026 25年全周期、
          双倍摩擦（10bp费+20bp滑点）以及 K=45 下槽位 cap_a=4/5/6 敏感性
  - 轨 B：现网 MAIN34（28正股）无后见之明扩池压测（客观流动性扩至42、暴雷混池47、50次蒙特卡洛随机扩池至42/60）
  - 轨 C：TwelveData 8次/分 每日 16:05 ET 拉数耗时工程红线核算
  - 全程强制 LookaheadViolations == 0 断言
"""
from __future__ import annotations

import json
import math
import random
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

ROOT = Path(__file__).resolve().parent.parent
SCRATCH_DIR = ROOT / "backtest" / "audit_scratch_20261210"
sys.path.insert(0, str(SCRATCH_DIR))
sys.path.insert(0, str(ROOT))

import us_engine as ue  # noqa: E402


def _rolling_median(vals: List[float], window: int) -> List[float]:
    n = len(vals)
    out = [math.nan] * n
    for i in range(window - 1, n):
        seg = [x for x in vals[i - window + 1 : i + 1] if not math.isnan(x)]
        if seg:
            seg.sort()
            out[i] = seg[len(seg) // 2]
    return out


def _rolling_mean_dv(closes: List[float], vols: List[float], window: int = 63) -> List[float]:
    n = len(closes)
    out = [math.nan] * n
    s = 0.0
    for i in range(n):
        s += closes[i] * vols[i]
        if i >= window:
            s -= closes[i - window] * vols[i - window]
        if i >= window - 1:
            out[i] = s / window
    return out


@dataclass
class SimCfg:
    code: str
    label: str
    core_enabled: bool = True
    cap_a: int = 4
    fee_side: float = 0.0005
    slip_side: float = 0.0005
    pit_map: Optional[Dict[str, Set[str]]] = None


def run_sim(
    pool: List[ue.Sym],
    qqq: ue.Sym,
    regimes: Dict[str, int],
    spy63: Dict[str, float],
    cfg: SimCfg,
    start: str,
    end: str,
) -> Dict[str, Any]:
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in pool}
    cash = 10000.0
    core_qty = 0.0
    active: Dict[str, Dict[str, Any]] = {}
    last_sig: Dict[str, int] = {}
    pending: List[Dict[str, Any]] = []
    peak = 10000.0
    maxdd = 0.0
    eq_curve: List[float] = []
    rets: List[float] = []
    dds: List[float] = []
    cur_uw = 0
    max_uw = 0
    closed_trades: List[Dict[str, Any]] = []
    entry_dis: List[int] = []
    pnl_by_sym: Dict[str, float] = {}
    lookahead_violations = 0
    breaker_halted = False
    fee_side = cfg.fee_side
    slip_side = cfg.slip_side

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        prev_reg = regimes.get(dates[di - 1], 2) if di > 0 else 2
        prev_eq = eq_curve[-1] if eq_curve else 10000.0
        cur_dd = (peak - prev_eq) / peak if peak > 0 else 0.0

        # H1_US 渐进式回撤降档 (15%/22% -> 0.65/0.35 卫星, 0.75/0.50 QQQ)
        if cur_dd >= 0.22:
            r_mult, c_mult = 0.35, 0.50
        elif cur_dd >= 0.15:
            r_mult, c_mult = 0.65, 0.75
        else:
            r_mult, c_mult = 1.0, 1.0

        sh_frac = (1.0 if prev_reg == 2 else (0.5 if prev_reg == 1 else 0.0)) * c_mult
        if cfg.core_enabled and (sh_frac <= 0.0 or breaker_halted) and core_qty > 0.0:
            cash += core_qty * qb["open"] * (1.0 - slip_side) * (1.0 - fee_side)
            core_qty = 0.0

        # 开盘执行待开仓卫星候选
        if pending and (not breaker_halted):
            pending.sort(key=lambda x: -x["rs"])
            cur_eq_open = cash + core_qty * qb["open"]
            for sym_a, p in active.items():
                si_a = by[sym_a].by_date.get(ds)
                cur_eq_open += p["qty"] * (by[sym_a].bars[si_a]["open"] if si_a is not None else p["entry"])

            for cand in pending:
                if len(active) >= cfg.cap_a:
                    break
                sym = cand["symbol"]
                if sym in active:
                    continue
                us = by[sym]
                si = us.by_date.get(ds)
                if si is None:
                    continue
                if si != cand["sig_si"] + 1:
                    lookahead_violations += 1
                ent = us.bars[si]["open"] * (1.0 + slip_side)
                sd = ent - cand["sl"]
                if sd <= 0 or sd < 0.5 * cand["atr"] or sd > 5.0 * cand["atr"]:
                    continue
                risk_usd = cur_eq_open * 0.015 * r_mult
                qty = risk_usd / sd
                max_notional = cur_eq_open * 0.50
                if qty * ent > max_notional:
                    qty = max_notional / ent
                need = qty * ent * (1.0 + fee_side)
                if need > cash and cfg.core_enabled and core_qty > 0.0:
                    deficit = need - cash
                    q_px = qb["open"] * (1.0 - slip_side) * (1.0 - fee_side)
                    sell_q = min(core_qty, deficit / max(q_px, 1e-9))
                    if sell_q > 0:
                        cash += sell_q * q_px
                        core_qty -= sell_q
                        if core_qty < 1e-8:
                            core_qty = 0.0
                if need > cash:
                    qty = (cash / (1.0 + fee_side)) / ent
                    need = qty * ent * (1.0 + fee_side)
                if qty * ent < 50.0 or qty <= 0:
                    continue
                cash -= need
                active[sym] = {
                    "qty": qty,
                    "entry": ent,
                    "init_sd": sd,
                    "cur_sl": cand["sl"],
                    "peak": us.bars[si]["high"],
                    "entry_si": si,
                    "entry_di": di,
                }
                entry_dis.append(di)
        pending = []

        # QQQ 核卫 5% 死区再平衡
        if cfg.core_enabled and (not breaker_halted) and sh_frac > 0.0:
            sat_val = 0.0
            for sym_a, p in active.items():
                si_a = by[sym_a].by_date.get(ds)
                sat_val += p["qty"] * (by[sym_a].bars[si_a]["open"] if si_a is not None else p["entry"])
            tot_open = cash + core_qty * qb["open"] + sat_val
            idle = max(0.0, tot_open - sat_val)
            tgt_qqq = idle * sh_frac
            cur_qqq = core_qty * qb["open"]
            diff = tgt_qqq - cur_qqq
            if tot_open > 0 and abs(diff) / tot_open >= 0.05:
                if diff > 0:
                    buy_usd = min(diff, cash / (1.0 + fee_side))
                    if buy_usd >= 50.0:
                        core_qty += buy_usd / (qb["open"] * (1.0 + slip_side))
                        cash -= buy_usd * (1.0 + fee_side)
                else:
                    sell_q = min(core_qty, (-diff) / qb["open"])
                    if sell_q > 0:
                        cash += sell_q * qb["open"] * (1.0 - slip_side) * (1.0 - fee_side)
                        core_qty -= sell_q
                        if core_qty < 1e-8:
                            core_qty = 0.0

        # 盘中止损检查
        to_close: List[str] = []
        for sym_a, p in active.items():
            us = by[sym_a]
            si = us.by_date.get(ds)
            if si is None:
                continue
            b = us.bars[si]
            if b["low"] <= p["cur_sl"]:
                ex = min(b["open"], p["cur_sl"]) * (1.0 - slip_side)
                proceeds = p["qty"] * ex * (1.0 - fee_side)
                cash += proceeds
                pnl = proceeds - p["qty"] * p["entry"] * (1.0 + fee_side)
                pnl_by_sym[sym_a] = pnl_by_sym.get(sym_a, 0.0) + pnl
                closed_trades.append({"symbol": sym_a, "pnl": pnl, "exit_di": di})
                to_close.append(sym_a)
            elif si > p["entry_si"]:
                if b["high"] > p["peak"]:
                    p["peak"] = b["high"]
                if not math.isnan(us.atr14[si]):
                    nsl = p["peak"] - 3.5 * us.atr14[si]
                    if nsl > p["cur_sl"]:
                        p["cur_sl"] = nsl
        for sym_a in to_close:
            active.pop(sym_a, None)

        # 逐日盯市与 35% 熔断
        mtm = cash + core_qty * qb["close"]
        for sym_a, p in active.items():
            si_a = by[sym_a].by_date.get(ds)
            mtm += p["qty"] * (by[sym_a].bars[si_a]["close"] if si_a is not None else p["entry"])
        if mtm >= peak:
            peak = mtm
            cur_uw = 0
        else:
            cur_uw += 1
            if cur_uw > max_uw:
                max_uw = cur_uw
        dd = (peak - mtm) / peak if peak > 0 else 0.0
        if dd > maxdd:
            maxdd = dd
        dds.append(dd)
        if dd >= 0.35:
            breaker_halted = True
        if eq_curve:
            rets.append((mtm / eq_curve[-1]) - 1.0)
        eq_curve.append(mtm)

        # 收盘扫描引擎 A 信号
        reg = regimes.get(ds, 2)
        sp_r = spy63.get(ds, math.nan)
        allowed = cfg.pit_map.get(ds) if cfg.pit_map is not None else None
        for us in pool:
            if us.cat == "etf_pos" or (cfg.core_enabled and us.symbol == "QQQUSDT"):
                continue
            if allowed is not None and us.symbol not in allowed:
                continue
            if us.symbol in active:
                continue
            si = us.by_date.get(ds)
            if si is None or si < 200 or (di - last_sig.get(us.symbol, -999) < 3):
                continue
            if (
                math.isnan(us.ema100[si])
                or math.isnan(us.atr14[si])
                or us.atr14[si] <= 0
                or math.isnan(us.hh40[si])
                or math.isnan(us.volsma20[si])
                or us.volsma20[si] <= 0
                or math.isnan(us.atrpct[si])
                or us.atrpct[si] < 2.5
            ):
                continue
            b = us.bars[si]
            my_r = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
            if (not math.isnan(sp_r)) and (math.isnan(my_r) or my_r < sp_r):
                continue
            rs_val = (my_r - sp_r) if (not math.isnan(my_r) and not math.isnan(sp_r)) else 0.0
            if reg < 1 or (reg == 1 and rs_val < 0.15):
                continue
            if (
                b["volume"] >= 1.2 * us.volsma20[si]
                and b["close"] > us.hh40[si]
                and b["close"] > us.ema100[si]
                and b["close"] > b["open"]
            ):
                pending.append(
                    {
                        "symbol": us.symbol,
                        "sl": b["close"] - 2.0 * us.atr14[si],
                        "atr": us.atr14[si],
                        "rs": rs_val,
                        "sig_si": si,
                    }
                )
                last_sig[us.symbol] = di

    assert lookahead_violations == 0, f"检测到未来函数违规: {lookahead_violations}"

    n_days = len(eq_curve)
    yrs = max(0.25, n_days / 252.0)
    ret_pct = (eq_curve[-1] / 10000.0 - 1.0) * 100.0
    cagr_pct = ((eq_curve[-1] / 10000.0) ** (1.0 / yrs) - 1.0) * 100.0
    calmar = (cagr_pct / (maxdd * 100.0)) if maxdd > 1e-6 else 0.0
    ulcer = math.sqrt(sum(d * d for d in dds) / len(dds)) * 100.0 if dds else 0.0
    mu = sum(rets) / len(rets) if rets else 0.0
    sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / len(rets)) if rets else 0.0
    sharpe = (mu / sd * math.sqrt(252.0)) if sd > 1e-12 else 0.0

    n_tr = len(closed_trades)
    wins = [t for t in closed_trades if t["pnl"] > 0]
    losses = [t for t in closed_trades if t["pnl"] <= 0]
    gw = sum(t["pnl"] for t in wins)
    gl = sum(abs(t["pnl"]) for t in losses)
    pf = (gw / gl) if gl > 1e-9 else 0.0
    wr = (len(wins) / n_tr * 100.0) if n_tr > 0 else 0.0

    # 开仓间隔统计（交易日）
    gaps = [entry_dis[i] - entry_dis[i - 1] for i in range(1, len(entry_dis))]
    avg_gap = (sum(gaps) / len(gaps)) if gaps else 0.0
    max_gap = max(gaps) if gaps else n_days

    # 同票 90 交易日内连损
    last_loss_di: Dict[str, int] = {}
    same_sym_whip = 0
    for t in closed_trades:
        if t["pnl"] <= 0:
            prev_di = last_loss_di.get(t["symbol"])
            if prev_di is not None and (t["exit_di"] - prev_di) <= 90:
                same_sym_whip += 1
            last_loss_di[t["symbol"]] = t["exit_di"]
        else:
            last_loss_di.pop(t["symbol"], None)

    pos_pnls = sorted([v for v in pnl_by_sym.values() if v > 0], reverse=True)
    tot_pos = sum(pos_pnls)
    top2_share = (sum(pos_pnls[:2]) / tot_pos * 100.0) if tot_pos > 1e-9 else 0.0

    return {
        "code": cfg.code,
        "label": cfg.label,
        "ret_pct": round(ret_pct, 1),
        "cagr_pct": round(cagr_pct, 1),
        "maxdd_pct": round(maxdd * 100.0, 2),
        "calmar": round(calmar, 2),
        "sharpe": round(sharpe, 2),
        "ulcer": round(ulcer, 2),
        "maxuw_months": round(max_uw / 21.0, 1),
        "trades": n_tr,
        "trades_per_yr": round(n_tr / yrs, 1),
        "avg_gap_days": round(avg_gap, 1),
        "max_gap_days": int(max_gap),
        "wr_pct": round(wr, 1),
        "pf": round(pf, 2),
        "same_sym_whip90": same_sym_whip,
        "top2_share_pct": round(top2_share, 1),
        "lookahead_violations": lookahead_violations,
    }


def build_pit_capacity_maps(
    all_stocks: List[ue.Sym],
    dv63_map: Dict[str, List[float]],
    atr126_map: Dict[str, List[float]],
    qqq: ue.Sym,
    start: str,
    end: str,
    ks: List[int],
    require_atr25: bool = True,
) -> Dict[int, Dict[str, Set[str]]]:
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    out: Dict[int, Dict[str, Set[str]]] = {k: {} for k in ks}
    cur: Dict[int, Set[str]] = {k: set() for k in ks}
    last_q = ""

    for di, ds in enumerate(dates):
        q_key = f"{ds[:4]}-Q{(int(ds[5:7]) - 1) // 3 + 1}"
        if q_key != last_q:
            last_q = q_key
            ref_ds = dates[di - 1] if di > 0 else ds
            cands = []
            for us in all_stocks:
                si = us.by_date.get(ref_ds)
                if si is None or si < 200:
                    continue
                dv = dv63_map[us.symbol][si]
                a126 = atr126_map[us.symbol][si]
                if math.isnan(dv) or dv <= 0 or math.isnan(a126):
                    continue
                if require_atr25 and a126 < 2.5:
                    continue
                cands.append((dv, us.symbol))
            cands.sort(key=lambda x: -x[0])
            ranked = [s for _, s in cands]
            for k in ks:
                cur[k] = set(ranked[:k])
        for k in ks:
            out[k][ds] = cur[k]
    return out


def main() -> None:
    t0 = time.time()
    syms, tags, _meta = ue.load_all()
    qqq = syms["QQQUSDT"]
    spy = syms["SPYUSDT"]
    vix = syms["VIX"]
    regimes = ue.macro_regimes(qqq, vix, vix_thr=28.0)
    spy63 = ue.spy_r63_map(spy)

    all_non_etf = [
        s for sym, s in syms.items()
        if s.cat not in ("macro", "etf_pos", "etf_inv", "gold") and sym not in ("QQQUSDT", "SPYUSDT", "VIX")
    ]
    main28 = [s for s in all_non_etf if "main34" in tags[s.symbol]]
    non_main = [s for s in all_non_etf if "main34" not in tags[s.symbol]]
    crashed19 = [s for s in non_main if "crashed19" in tags[s.symbol]]

    dv63_map = {s.symbol: _rolling_mean_dv(s.close, s.vol, 63) for s in all_non_etf}
    atr126_map = {s.symbol: _rolling_median(s.atrpct, 126) for s in all_non_etf}
    print(f"加载完成: 全非ETF={len(all_non_etf)}, main28={len(main28)}, non_main={len(non_main)}, crashed={len(crashed19)} ({time.time()-t0:.1f}s)")

    ks = [20, 28, 36, 45, 60, 95]
    pit_atr25 = build_pit_capacity_maps(all_non_etf, dv63_map, atr126_map, qqq, "2002-01-01", "2026-12-31", ks, require_atr25=True)
    pit_liq = build_pit_capacity_maps(all_non_etf, dv63_map, atr126_map, qqq, "2002-01-01", "2026-12-31", [28, 36, 45, 60, 95], require_atr25=False)

    # 轨 A: PIT 容量曲线（ATR>=2.5% 过滤版 & 纯流动性对照）
    track_a: Dict[str, List[Dict[str, Any]]] = {
        "pit_atr25_oos_02_16": [],
        "pit_atr25_10y_17_26": [],
        "pit_atr25_10y_sat_only": [],
        "pit_atr25_25y_02_26": [],
        "pit_atr25_stress_10y": [],
        "pit_atr25_stress_25y": [],
        "pit_liq_oos_02_16": [],
        "pit_liq_10y_17_26": [],
        "pit_k45_slots_10y": [],
        "pit_k45_slots_oos": [],
    }
    for k in ks:
        pm = pit_atr25[k]
        track_a["pit_atr25_oos_02_16"].append(run_sim(all_non_etf, qqq, regimes, spy63, SimCfg(f"PIT_K{k}", f"PIT(ATR≥2.5%) K={k}", pit_map=pm), "2002-01-01", "2016-12-31"))
        track_a["pit_atr25_10y_17_26"].append(run_sim(all_non_etf, qqq, regimes, spy63, SimCfg(f"PIT_K{k}", f"PIT(ATR≥2.5%) K={k}", pit_map=pm), "2017-01-01", "2026-12-31"))
        track_a["pit_atr25_10y_sat_only"].append(run_sim(all_non_etf, qqq, regimes, spy63, SimCfg(f"PIT_K{k}_SAT", f"纯卫星 K={k}", core_enabled=False, pit_map=pm), "2017-01-01", "2026-12-31"))
        track_a["pit_atr25_25y_02_26"].append(run_sim(all_non_etf, qqq, regimes, spy63, SimCfg(f"PIT_K{k}", f"PIT(ATR≥2.5%) K={k}", pit_map=pm), "2002-01-01", "2026-12-31"))
        track_a["pit_atr25_stress_10y"].append(run_sim(all_non_etf, qqq, regimes, spy63, SimCfg(f"PIT_K{k}_2X", f"双倍摩擦 K={k}", fee_side=0.0010, slip_side=0.0020, pit_map=pm), "2017-01-01", "2026-12-31"))
        track_a["pit_atr25_stress_25y"].append(run_sim(all_non_etf, qqq, regimes, spy63, SimCfg(f"PIT_K{k}_2X", f"双倍摩擦 K={k}", fee_side=0.0010, slip_side=0.0020, pit_map=pm), "2002-01-01", "2026-12-31"))

    for k in [28, 36, 45, 60, 95]:
        pm = pit_liq[k]
        track_a["pit_liq_oos_02_16"].append(run_sim(all_non_etf, qqq, regimes, spy63, SimCfg(f"LIQ_K{k}", f"纯流动性 K={k}", pit_map=pm), "2002-01-01", "2016-12-31"))
        track_a["pit_liq_10y_17_26"].append(run_sim(all_non_etf, qqq, regimes, spy63, SimCfg(f"LIQ_K{k}", f"纯流动性 K={k}", pit_map=pm), "2017-01-01", "2026-12-31"))

    for cap in [4, 5, 6]:
        track_a["pit_k45_slots_10y"].append(run_sim(all_non_etf, qqq, regimes, spy63, SimCfg(f"K45_CAP{cap}", f"K=45 槽位={cap}", cap_a=cap, pit_map=pit_atr25[45]), "2017-01-01", "2026-12-31"))
        track_a["pit_k45_slots_oos"].append(run_sim(all_non_etf, qqq, regimes, spy63, SimCfg(f"K45_CAP{cap}", f"K=45 槽位={cap}", cap_a=cap, pit_map=pit_atr25[45]), "2002-01-01", "2016-12-31"))

    # 轨 B: 现网 MAIN28 无后见之明扩池 & 50 次蒙特卡洛随机稀释检验
    # 严格用 2016-12-30 当日历史流动性与 ATR>=2.5% 挑 14 只客观扩展股（零未来函数）
    ref_2016 = max(d for d in qqq.by_date.keys() if d <= "2016-12-31")
    ext_cands = []
    for s in non_main:
        si = s.by_date.get(ref_2016)
        if si is None or si < 200:
            continue
        dv = dv63_map[s.symbol][si]
        a126 = atr126_map[s.symbol][si]
        if not math.isnan(dv) and dv > 0 and not math.isnan(a126) and a126 >= 2.5:
            ext_cands.append((dv, s))
    ext_cands.sort(key=lambda x: -x[0])
    ext14 = [s for _, s in ext_cands[:14]]

    track_b: Dict[str, Any] = {
        "main28_10y": run_sim(main28, qqq, regimes, spy63, SimCfg("MAIN28", "现网28正股"), "2017-01-01", "2026-12-31"),
        "main28_10y_sat": run_sim(main28, qqq, regimes, spy63, SimCfg("MAIN28_SAT", "现网28纯卫星", core_enabled=False), "2017-01-01", "2026-12-31"),
        "main28_oos": run_sim(main28, qqq, regimes, spy63, SimCfg("MAIN28_OOS", "现网28样本外"), "2000-01-01", "2016-12-31"),
        "main42_obj_10y": run_sim(main28 + ext14, qqq, regimes, spy63, SimCfg("MAIN42_OBJ", "现网28+14客观高波流动性"), "2017-01-01", "2026-12-31"),
        "main42_obj_10y_sat": run_sim(main28 + ext14, qqq, regimes, spy63, SimCfg("MAIN42_OBJ_SAT", "现网42纯卫星", core_enabled=False), "2017-01-01", "2026-12-31"),
        "main42_obj_oos": run_sim(main28 + ext14, qqq, regimes, spy63, SimCfg("MAIN42_OBJ_OOS", "现网42样本外"), "2000-01-01", "2016-12-31"),
        "main47_crash_10y": run_sim(main28 + crashed19, qqq, regimes, spy63, SimCfg("MAIN47_CRASH", "现网28+19暴雷成长"), "2017-01-01", "2026-12-31"),
        "mc_random_expand": {},
    }

    rng = random.Random(42)
    for add_n in [14, 32]:
        cagrs, dds, calms, shs, trs, sats = [], [], [], [], [], []
        for _ in range(50):
            picked = rng.sample(non_main, min(add_n, len(non_main)))
            r_c = run_sim(main28 + picked, qqq, regimes, spy63, SimCfg(f"MC_{28+add_n}", "MC"), "2017-01-01", "2026-12-31")
            r_s = run_sim(main28 + picked, qqq, regimes, spy63, SimCfg(f"MC_{28+add_n}_S", "MC_S", core_enabled=False), "2017-01-01", "2026-12-31")
            cagrs.append(r_c["cagr_pct"])
            dds.append(r_c["maxdd_pct"])
            calms.append(r_c["calmar"])
            shs.append(r_c["sharpe"])
            trs.append(r_c["trades_per_yr"])
            sats.append(r_s["ret_pct"])
        cagrs.sort(); dds.sort(); calms.sort(); shs.sort(); trs.sort(); sats.sort()
        track_b["mc_random_expand"][f"add_{add_n}_to_{28+add_n}"] = {
            "cagr_p25_p50_p75": [cagrs[12], cagrs[25], cagrs[37]],
            "dd_p25_p50_p75": [dds[12], dds[25], dds[37]],
            "calmar_p25_p50_p75": [calms[12], calms[25], calms[37]],
            "sharpe_p50": shs[25],
            "trades_per_yr_p50": trs[25],
            "sat_ret_p25_p50_p75": [sats[12], sats[25], sats[37]],
        }

    # 轨 C: 工程红线核算（TwelveData 8次/分）
    track_c = {
        f"K_{k}": {"stocks": k, "est_td_fetch_min": round((k + 3) / 8.0, 1), "pass_8min_gate": ((k + 3) / 8.0) <= 8.0}
        for k in ks
    }

    out_path = ROOT / "backtest" / "results_us_v4_pool_expansion_cert.json"
    out_path.write_text(
        json.dumps({"track_a_pit": track_a, "track_b_dilution": track_b, "track_c_engineering": track_c}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"\n全部认证完成 ({time.time()-t0:.1f}s) -> {out_path}")
    print("\n=== 轨 A: 95 股严格 PIT 容量曲线 (ATR126≥2.5%, 季度无后见之明选池) ===")
    for r_oos, r_10, r_sat, r_25, r_st10 in zip(
        track_a["pit_atr25_oos_02_16"],
        track_a["pit_atr25_10y_17_26"],
        track_a["pit_atr25_10y_sat_only"],
        track_a["pit_atr25_25y_02_26"],
        track_a["pit_atr25_stress_10y"],
    ):
        print(
            f"{r_10['code']:<8} | OOS(02-16): CAGR={r_oos['cagr_pct']:4.1f}% DD={r_oos['maxdd_pct']:5.2f}% Cal={r_oos['calmar']:4.2f} Sh={r_oos['sharpe']:4.2f} 笔/年={r_oos['trades_per_yr']:4.1f} | "
            f"10Y(17-26): CAGR={r_10['cagr_pct']:4.1f}% DD={r_10['maxdd_pct']:5.2f}% Cal={r_10['calmar']:4.2f} Sh={r_10['sharpe']:4.2f} 笔/年={r_10['trades_per_yr']:4.1f} 均隔={r_10['avg_gap_days']:4.1f}d Top2={r_10['top2_share_pct']:4.1f}% | "
            f"纯卫星={r_sat['ret_pct']:+6.1f}% | 双倍摩擦10Y CAGR={r_st10['cagr_pct']:4.1f}% Cal={r_st10['calmar']:4.2f} | 25Y Cal={r_25['calmar']:4.2f}"
        )

    print("\n=== 轨 A 对照: 纯流动性 PIT (不滤 ATR) ===")
    for r_oos, r_10 in zip(track_a["pit_liq_oos_02_16"], track_a["pit_liq_10y_17_26"]):
        print(
            f"{r_10['code']:<8} | OOS(02-16): CAGR={r_oos['cagr_pct']:4.1f}% DD={r_oos['maxdd_pct']:5.2f}% Cal={r_oos['calmar']:4.2f} | "
            f"10Y(17-26): CAGR={r_10['cagr_pct']:4.1f}% DD={r_10['maxdd_pct']:5.2f}% Cal={r_10['calmar']:4.2f} 笔/年={r_10['trades_per_yr']:4.1f}"
        )

    print("\n=== 轨 A 槽位敏感性 (K=45, cap_a=4/5/6) ===")
    for r_oos, r_10 in zip(track_a["pit_k45_slots_oos"], track_a["pit_k45_slots_10y"]):
        print(
            f"{r_10['code']:<10} | OOS: CAGR={r_oos['cagr_pct']:4.1f}% DD={r_oos['maxdd_pct']:5.2f}% Cal={r_oos['calmar']:4.2f} | "
            f"10Y: CAGR={r_10['cagr_pct']:4.1f}% DD={r_10['maxdd_pct']:5.2f}% Cal={r_10['calmar']:4.2f} 笔/年={r_10['trades_per_yr']:4.1f}"
        )

    print("\n=== 轨 B: 现网 MAIN28 扩池稀释检验 & 50 次蒙特卡洛随机扩池 ===")
    for key in ["main28_10y", "main42_obj_10y", "main47_crash_10y", "main28_oos", "main42_obj_oos"]:
        r = track_b[key]
        print(f"{key:<18} CAGR={r['cagr_pct']:4.1f}% DD={r['maxdd_pct']:5.2f}% Cal={r['calmar']:4.2f} Sh={r['sharpe']:4.2f} 笔/年={r['trades_per_yr']:4.1f} 均隔={r['avg_gap_days']:4.1f}d WR={r['wr_pct']:4.1f}% 同票连损={r['same_sym_whip90']}")
    print("MC随机扩池(10Y):", json.dumps(track_b["mc_random_expand"], ensure_ascii=False))
    print("轨C拉数耗时:", json.dumps(track_c, ensure_ascii=False))


if __name__ == "__main__":
    main()
