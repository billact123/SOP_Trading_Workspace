"""SOP_US_v4 阶梯慢牛连扫损（Whipsaw）四大方向全周期消融与案例复盘引擎。

严格只读生产代码，基于现网 ef3b079 SOP_US_v4 B 1.5% 口径：
  - A4/B0/C0 + QQQ 核卫（宏观三态 + 5% 死区）+ H1_US (15%/22%) + 35% 熔断清零 QQQ
  - 零未来函数校验（LookaheadViolations == 0）
  - 测试四大优化方向 + 组合叠加 + 含QQQ/纯卫星双口径 + 10年/27年/独立蓝筹池 + NVDA/PANW 双案例
"""
from __future__ import annotations

import json
import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
SCRATCH_DIR = ROOT / "backtest" / "audit_scratch_20261210"
sys.path.insert(0, str(SCRATCH_DIR))
sys.path.insert(0, str(ROOT))

import us_engine as ue  # noqa: E402


@dataclass
class AblCfg:
    code: str
    name: str
    group: str
    # 现网基线参数
    risk_pct: float = 0.015
    fee_side: float = 0.0005
    slip_side: float = 0.0005
    core_enabled: bool = True
    dd_throttle: bool = True
    d1: float = 0.15
    d2: float = 0.22
    r1: float = 0.65
    r2: float = 0.35
    c1: float = 0.75
    c2: float = 0.50
    breaker_dd: float = 0.35
    # 方向 1: 收盘确认止损 + 灾难硬底线
    sl_mode: str = "intrabar"          # intrabar | close_cat | close_init_only_cat | close_2day_cat
    cat_sl_atr: float = 3.5            # 灾难盘中硬止损倍数（相对信号收盘价）
    # 方向 2: 突破回踩限价单 / 分批建仓
    entry_style: str = "open"          # open | limit_mid | limit_05atr | limit_hh40 | split_50_50
    limit_ttl: int = 5
    # 方向 3: 单票止损长冷却 + 追踪放宽 + 突破周期
    win_cooldown: int = 3
    loss_cooldown: int = 3
    dc_len: int = 40
    dc_trail_atr: float = 3.5
    # 方向 4: 正股 EMA20 顺势回踩引擎
    pull_mode: str = "off"             # off | only_tp25 | only_trail35 | hybrid_a2_p2 | hybrid_a3_p2


def calc_hh_prev(highs: List[float], n: int) -> List[float]:
    out = [math.nan] * len(highs)
    for i in range(n, len(highs)):
        out[i] = max(highs[i - n : i])
    return out


def summarize_curve(dates: List[str], eq: List[float], rets: List[float]) -> Dict[str, Any]:
    if not eq or len(eq) < 2:
        return {}
    n = len(eq)
    yrs = max(0.25, n / 252.0)
    ret_pct = (eq[-1] / eq[0] - 1.0) * 100.0
    cagr_pct = ((eq[-1] / eq[0]) ** (1.0 / yrs) - 1.0) * 100.0
    peak = eq[0]
    maxdd = 0.0
    for v in eq:
        if v > peak:
            peak = v
        dd = (peak - v) / peak if peak > 0 else 0.0
        if dd > maxdd:
            maxdd = dd
    calmar = (cagr_pct / (maxdd * 100.0)) if maxdd > 1e-6 else 0.0
    sharpe = 0.0
    if len(rets) > 20:
        mu = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / len(rets))
        if sd > 1e-12:
            sharpe = (mu / sd) * math.sqrt(252.0)

    # 逐年收益
    by_year: Dict[int, List[float]] = {}
    for d, v in zip(dates, eq):
        yr = int(d[:4])
        by_year.setdefault(yr, []).append(v)
    pos_yrs = 0
    tot_yrs = 0
    yr_rets: Dict[int, float] = {}
    prev_end = eq[0]
    for yr in sorted(by_year.keys()):
        vals = by_year[yr]
        r = (vals[-1] / prev_end - 1.0) * 100.0 if prev_end > 0 else 0.0
        yr_rets[yr] = round(r, 1)
        if r > 0:
            pos_yrs += 1
        tot_yrs += 1
        prev_end = vals[-1]

    return {
        "ret_pct": round(ret_pct, 1),
        "cagr_pct": round(cagr_pct, 1),
        "maxdd_pct": round(maxdd * 100.0, 2),
        "calmar": round(calmar, 2),
        "sharpe": round(sharpe, 2),
        "pos_years": f"{pos_yrs}/{tot_yrs}",
        "yr_rets": yr_rets,
    }


def run_ablation(
    pool: List[ue.Sym],
    qqq: ue.Sym,
    regimes: Dict[str, int],
    spy63: Dict[str, float],
    cfg: AblCfg,
    start: str,
    end: str,
    single_stock_mode: bool = False,
    collect_trades: bool = False,
) -> Dict[str, Any]:
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in pool}
    hh_cache: Dict[str, List[float]] = {
        s.symbol: (s.hh40 if cfg.dc_len == 40 else calc_hh_prev(s.high, cfg.dc_len))
        for s in pool
    }

    cash = 10000.0
    core_qty = 0.0
    active: Dict[str, Dict[str, Any]] = {}
    last_sig: Dict[str, int] = {}
    loss_cd_until: Dict[str, int] = {}
    pending_open: List[Dict[str, Any]] = []
    pending_limits: List[Dict[str, Any]] = []

    peak = 10000.0
    latched = False
    trips = 0
    lookahead_violations = 0

    eq_series: List[float] = []
    rets: List[float] = []
    prev_eq = 10000.0

    # 交易与扫损统计
    closed_trades: List[Dict[str, Any]] = []
    consec_loss = 0
    max_consec_loss = 0
    sym_loss_hist: Dict[str, List[int]] = {}
    sym_reloss_events = 0

    def _record_close(sym: str, p: Dict[str, Any], ex: float, exit_di: int, exit_ds: str, reason: str) -> float:
        nonlocal consec_loss, max_consec_loss, sym_reloss_events
        q_ = p["qty"]
        pnl = q_ * ex * (1.0 - cfg.fee_side) - q_ * p["entry"] * (1.0 + cfg.fee_side)
        r_mult = ((ex - p["entry"]) / p["init_sd"]) if p["init_sd"] > 0 else 0.0
        is_win = pnl > 0
        if is_win:
            consec_loss = 0
            last_sig[sym] = exit_di
            loss_cd_until[sym] = max(loss_cd_until.get(sym, -999), exit_di + cfg.win_cooldown)
        else:
            consec_loss += 1
            if consec_loss > max_consec_loss:
                max_consec_loss = consec_loss
            last_sig[sym] = exit_di
            loss_cd_until[sym] = max(loss_cd_until.get(sym, -999), exit_di + cfg.loss_cooldown)
            hist = sym_loss_hist.setdefault(sym, [])
            if hist and (exit_di - hist[-1] <= 90):
                sym_reloss_events += 1
            hist.append(exit_di)

        # 检查止损后 20 日内是否重新站上原入场价 +5%（仅对亏损单统计扫损踏空）
        whipsaw = False
        if not is_win:
            us = by[sym]
            ex_si = us.by_date.get(exit_ds)
            if ex_si is not None:
                for k in range(ex_si + 1, min(len(us.bars), ex_si + 21)):
                    if us.bars[k]["close"] >= p["entry"] * 1.05:
                        whipsaw = True
                        break

        closed_trades.append({
            "symbol": sym,
            "eng": p["eng"],
            "entry_date": p["entry_date"],
            "exit_date": exit_ds,
            "entry_px": round(p["entry"], 2),
            "exit_px": round(ex, 2),
            "pnl": round(pnl, 2),
            "r": round(r_mult, 2),
            "reason": reason,
            "whipsaw": whipsaw,
        })
        return pnl

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        prev_reg = regimes.get(dates[di - 1], 2) if di > 0 else 2

        # 1) 执行昨日收盘确认触发的次日开盘平仓（如收盘破止损）
        for sym in [s for s, p in active.items() if p["pending_exit"]]:
            p = active[sym]
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None:
                continue
            if si <= p["entry_i"]:
                lookahead_violations += 1
            ex = us.bars[si]["open"] * (1.0 - cfg.slip_side)
            _record_close(sym, p, ex, di, ds, p["pending_reason"])
            cash += p["qty"] * ex * (1.0 - cfg.fee_side)
            del active[sym]

        # 2) 深熊护盾 / 熔断清零 QQQ
        sh_frac = 1.0 if prev_reg == 2 else (0.5 if prev_reg == 1 else 0.0)
        if cfg.core_enabled and (sh_frac <= 0.0 or latched) and core_qty > 0.0:
            cash += core_qty * qb["open"] * (1.0 - cfg.slip_side) * (1.0 - cfg.fee_side)
            core_qty = 0.0

        # 3) 开盘净值与 H1_US 乘数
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
            elif dd_now >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1

        # 4A) 常规次日开盘建仓（含 split_50_50 首半仓）
        def _count_slots() -> Tuple[int, int, int]:
            ca = sum(1 for p in active.values() if p["eng"] == "A")
            cp = sum(1 for p in active.values() if p["eng"] == "P")
            return len(active), ca, cp

        def _can_take(sym: str, eng: str) -> bool:
            if sym in active:
                return False
            tot, ca, cp = _count_slots()
            if cfg.pull_mode == "off":
                return tot < 4 and ca < 4
            if cfg.pull_mode in ("only_tp25", "only_trail35"):
                return tot < 4 and cp < 4
            if cfg.pull_mode == "hybrid_a2_p2":
                return tot < 4 and ((eng == "A" and ca < 2) or (eng == "P" and cp < 2))
            if cfg.pull_mode == "hybrid_a3_p2":
                return tot < 4 and ((eng == "A" and ca < 3) or (eng == "P" and cp < 2))
            return False

        if (not latched) and pending_open:
            pending_open.sort(key=lambda x: -x["rs"])
            for c in pending_open:
                if not _can_take(c["symbol"], c["eng"]):
                    continue
                us = by[c["symbol"]]
                si = us.by_date.get(ds)
                if si is None:
                    continue
                if si <= c["sig_si"]:
                    lookahead_violations += 1
                ent = us.bars[si]["open"] * (1.0 + cfg.slip_side)
                sd = ent - c["sl"]
                if sd <= 0 or sd < 0.5 * c["atr"] or sd > 5.0 * c["atr"]:
                    continue
                risk_usd = open_eq * cfg.risk_pct * risk_mult
                if cfg.entry_style == "split_50_50":
                    risk_usd *= 0.5
                target = min((risk_usd / sd) * ent, min(open_eq * 0.50, max(0.0, open_eq * 1.0 - sat_not)))
                if target < 50.0:
                    continue
                need = target * (1.0 + cfg.fee_side)
                if cash < need and cfg.core_enabled and core_qty > 0.0:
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
                cat_sl = c["sig_close"] - cfg.cat_sl_atr * c["atr"]
                active[c["symbol"]] = {
                    "symbol": c["symbol"], "eng": c["eng"], "qty": qty, "entry": ent,
                    "init_sd": sd, "cur_sl": c["sl"], "cat_sl": cat_sl,
                    "peak": ent, "tp": c["tp"], "entry_i": si, "entry_date": ds,
                    "pending_exit": False, "pending_reason": "", "breach_streak": 0,
                }
                sat_not += final
                if cfg.entry_style == "split_50_50" and c.get("limit_px", 0.0) > 0:
                    pending_limits.append({
                        "symbol": c["symbol"], "eng": c["eng"], "limit_px": c["limit_px"],
                        "sl": c["sl"], "atr": c["atr"], "rs": c["rs"], "tp": c["tp"],
                        "sig_close": c["sig_close"], "sig_si": c["sig_si"],
                        "expire_di": di + cfg.limit_ttl, "is_addon": True,
                        "addon_risk_usd": open_eq * cfg.risk_pct * risk_mult * 0.5,
                        "addon_sd": sd,
                    })
        pending_open = []

        # 4B) 盘中限价回踩挂单撮合（方向 2）
        if (not latched) and pending_limits:
            still_limits: List[Dict[str, Any]] = []
            pending_limits.sort(key=lambda x: -x["rs"])
            for c in pending_limits:
                if di > c["expire_di"]:
                    continue
                sym = c["symbol"]
                is_addon = c.get("is_addon", False)
                if is_addon and sym not in active:
                    continue
                if (not is_addon) and (not _can_take(sym, c["eng"])):
                    continue
                us = by[sym]
                si = us.by_date.get(ds)
                if si is None:
                    still_limits.append(c)
                    continue
                if si <= c["sig_si"]:
                    lookahead_violations += 1
                b = us.bars[si]
                # 若未开仓前就已经跌破原始止损，撤单不进
                if (not is_addon) and b["low"] <= c["sl"] and b["open"] <= c["sl"]:
                    continue
                lpx = c["limit_px"]
                filled = b["low"] <= lpx
                if not filled:
                    still_limits.append(c)
                    continue
                fill_px = min(b["open"], lpx) * (1.0 + cfg.slip_side)
                if fill_px <= c["sl"]:
                    continue
                if is_addon:
                    p = active[sym]
                    sd_ref = c["addon_sd"]
                    target = min((c["addon_risk_usd"] / sd_ref) * fill_px, max(0.0, open_eq * 1.0 - sat_not))
                    if target < 50.0:
                        continue
                    need = target * (1.0 + cfg.fee_side)
                    if cash < need and cfg.core_enabled and core_qty > 0.0:
                        deficit = need - cash
                        q_sell_px = qb["open"] * (1.0 - cfg.slip_side)
                        sq = min(core_qty, deficit / (q_sell_px * (1.0 - cfg.fee_side)))
                        if sq > 0.0:
                            cash += sq * q_sell_px * (1.0 - cfg.fee_side)
                            core_qty -= sq
                    final = min(target, cash / (1.0 + cfg.fee_side))
                    if final < 50.0:
                        continue
                    add_qty = final / fill_px
                    cash -= final * (1.0 + cfg.fee_side)
                    tot_q = p["qty"] + add_qty
                    p["entry"] = (p["qty"] * p["entry"] + add_qty * fill_px) / tot_q
                    p["qty"] = tot_q
                    sat_not += final
                else:
                    # 用 2.0*ATR 固定止损距定仓位，防止限价贴近止损变相加杠杆
                    sd_size = max(fill_px - c["sl"], 2.0 * c["atr"])
                    sd_real = fill_px - c["sl"]
                    if sd_real < 0.5 * c["atr"]:
                        continue
                    risk_usd = open_eq * cfg.risk_pct * risk_mult
                    target = min((risk_usd / sd_size) * fill_px, min(open_eq * 0.50, max(0.0, open_eq * 1.0 - sat_not)))
                    if target < 50.0:
                        continue
                    need = target * (1.0 + cfg.fee_side)
                    if cash < need and cfg.core_enabled and core_qty > 0.0:
                        deficit = need - cash
                        q_sell_px = qb["open"] * (1.0 - cfg.slip_side)
                        sq = min(core_qty, deficit / (q_sell_px * (1.0 - cfg.fee_side)))
                        if sq > 0.0:
                            cash += sq * q_sell_px * (1.0 - cfg.fee_side)
                            core_qty -= sq
                    final = min(target, cash / (1.0 + cfg.fee_side))
                    if final < 50.0:
                        continue
                    qty = final / fill_px
                    cash -= final * (1.0 + cfg.fee_side)
                    cat_sl = c["sig_close"] - cfg.cat_sl_atr * c["atr"]
                    active[sym] = {
                        "symbol": sym, "eng": c["eng"], "qty": qty, "entry": fill_px,
                        "init_sd": sd_real, "cur_sl": c["sl"], "cat_sl": cat_sl,
                        "peak": max(fill_px, b["high"]), "tp": c["tp"], "entry_i": si,
                        "entry_date": ds, "pending_exit": False, "pending_reason": "", "breach_streak": 0,
                    }
                    sat_not += final
            pending_limits = still_limits

        # 5) QQQ 核卫闲钱扫入
        eff_sh = min(sh_frac, core_cap) if (sh_frac > 0.0 and core_cap < 1.0) else sh_frac
        if cfg.core_enabled and (not latched) and eff_sh > 0.0:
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

        # 6) 盘中止损 / 止盈（按 sl_mode 区分盘中硬止损 vs 灾难硬底线）
        closed_now: List[str] = []
        for sym, p in active.items():
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None or si <= p["entry_i"]:
                continue
            b = us.bars[si]

            # 固定止盈优先检查（若盘中未先触发硬止损）
            in_profit_lock = p["cur_sl"] > p["entry"]
            use_intrabar_cur = (
                cfg.sl_mode == "intrabar"
                or (cfg.sl_mode == "close_init_only_cat" and in_profit_lock)
            )
            eff_hard_sl = p["cur_sl"] if use_intrabar_cur else min(p["cur_sl"], p["cat_sl"])

            hit_sl = b["low"] <= eff_hard_sl
            hit_tp = p["tp"] > 0 and b["high"] >= p["tp"]
            if hit_sl:
                ex = (min(b["open"], eff_hard_sl) if b["open"] <= eff_hard_sl else eff_hard_sl) * (1.0 - cfg.slip_side)
                rsn = "盘中止损" if use_intrabar_cur else "灾难硬止损"
                _record_close(sym, p, ex, di, ds, rsn)
                cash += p["qty"] * ex * (1.0 - cfg.fee_side)
                closed_now.append(sym)
            elif hit_tp:
                ex = (max(b["open"], p["tp"]) if b["open"] >= p["tp"] else p["tp"]) * (1.0 - cfg.slip_side)
                _record_close(sym, p, ex, di, ds, "固定止盈")
                cash += p["qty"] * ex * (1.0 - cfg.fee_side)
                closed_now.append(sym)
        for s in closed_now:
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
        if di > 0 and prev_eq > 0:
            rets.append((close_eq - prev_eq) / prev_eq)
        prev_eq = close_eq

        # 8) 收盘后：持仓追踪更新 / 收盘止损判定 / 新信号扫描
        if latched:
            continue
        reg = regimes.get(ds, 2)
        sp_r = spy63.get(ds, math.nan)
        for us in pool:
            si = us.by_date.get(ds)
            if si is None:
                continue
            b = us.bars[si]
            p = active.get(us.symbol)
            if p is not None:
                if si > p["entry_i"]:
                    # 收盘确认止损判定（严格次日开盘成交）
                    in_profit_lock = p["cur_sl"] > p["entry"]
                    use_close_confirm = (
                        cfg.sl_mode in ("close_cat", "close_2day_cat")
                        or (cfg.sl_mode == "close_init_only_cat" and not in_profit_lock)
                    )
                    if use_close_confirm:
                        if b["close"] <= p["cur_sl"]:
                            p["breach_streak"] += 1
                            need_streak = 2 if cfg.sl_mode == "close_2day_cat" else 1
                            if p["breach_streak"] >= need_streak:
                                p["pending_exit"] = True
                                p["pending_reason"] = "收盘确认止损"
                        else:
                            p["breach_streak"] = 0

                    # 吊灯追踪上移
                    if (not p["pending_exit"]) and p["tp"] <= 0 and (not math.isnan(us.atr14[si])):
                        if b["high"] > p["peak"]:
                            p["peak"] = b["high"]
                        nsl = p["peak"] - cfg.dc_trail_atr * us.atr14[si]
                        if nsl > p["cur_sl"]:
                            p["cur_sl"] = nsl
                continue

            if cfg.core_enabled and us.symbol == "QQQUSDT":
                continue
            if si < 200 or math.isnan(us.ema200[si]) or math.isnan(us.atr14[si]) or us.atr14[si] <= 0:
                continue
            hh_arr = hh_cache[us.symbol]
            if math.isnan(hh_arr[si]) or math.isnan(us.atrpct[si]) or us.atrpct[si] < 2.5:
                continue
            if di < loss_cd_until.get(us.symbol, -999):
                continue

            myr = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
            rs_ok = math.isnan(sp_r) or (not math.isnan(myr) and myr >= sp_r)
            rs_val = (myr - sp_r) if (not math.isnan(myr) and not math.isnan(sp_r)) else 0.0
            is_etf = (not single_stock_mode) and (us.cat == "etf_pos")
            if is_etf:
                continue
            reg1_ok = (reg != 1) or (rs_val >= 0.15)
            vol_ok = (not math.isnan(us.volsma20[si])) and us.volsma20[si] > 0 and b["volume"] >= 1.2 * us.volsma20[si]

            # 突破引擎 A
            want_a = cfg.pull_mode in ("off", "hybrid_a2_p2", "hybrid_a3_p2")
            sig_a = (
                want_a and reg >= 1 and reg1_ok and vol_ok and rs_ok
                and b["close"] > hh_arr[si] and b["close"] > us.ema100[si] and b["close"] > b["open"]
            )
            # 正股顺势回踩引擎 P
            want_p = cfg.pull_mode in ("only_tp25", "only_trail35", "hybrid_a2_p2", "hybrid_a3_p2")
            sig_p = False
            if want_p and reg >= 1 and reg1_ok and rs_ok:
                if (
                    b["close"] > us.ema100[si]
                    and us.ema20[si] > us.ema50[si]
                    and us.ema50[si] > us.ema100[si]
                    and b["low"] <= us.ema20[si]
                    and b["close"] > us.ema20[si]
                    and b["close"] > b["open"]
                    and (not math.isnan(us.rsi7[si]))
                    and us.rsi7[si] < 48.0
                ):
                    sig_p = True

            if sig_a:
                sl_a = b["close"] - 2.0 * us.atr14[si]
                if cfg.entry_style in ("open", "split_50_50"):
                    lpx = (b["close"] - 0.5 * us.atr14[si]) if cfg.entry_style == "split_50_50" else 0.0
                    pending_open.append({
                        "symbol": us.symbol, "eng": "A", "sl": sl_a, "atr": us.atr14[si],
                        "rs": rs_val, "tp": 0.0, "sig_close": b["close"], "sig_si": si,
                        "limit_px": lpx,
                    })
                else:
                    if cfg.entry_style == "limit_mid":
                        lpx = (b["open"] + b["close"]) / 2.0
                    elif cfg.entry_style == "limit_05atr":
                        lpx = b["close"] - 0.5 * us.atr14[si]
                    else:
                        lpx = hh_arr[si]
                    if not any(x["symbol"] == us.symbol for x in pending_limits):
                        pending_limits.append({
                            "symbol": us.symbol, "eng": "A", "limit_px": lpx, "sl": sl_a,
                            "atr": us.atr14[si], "rs": rs_val, "tp": 0.0,
                            "sig_close": b["close"], "sig_si": si, "expire_di": di + cfg.limit_ttl,
                        })
                last_sig[us.symbol] = di
            elif sig_p:
                sl_p = b["low"] - 1.5 * us.atr14[si]
                tp_p = (b["close"] + 2.5 * (b["close"] - sl_p)) if cfg.pull_mode == "only_tp25" else 0.0
                pending_open.append({
                    "symbol": us.symbol, "eng": "P", "sl": sl_p, "atr": us.atr14[si],
                    "rs": rs_val, "tp": tp_p, "sig_close": b["close"], "sig_si": si, "limit_px": 0.0,
                })
                last_sig[us.symbol] = di

    assert lookahead_violations == 0, f"检测到未来函数违规: {lookahead_violations}"

    n_tr = len(closed_trades)
    wins = [t for t in closed_trades if t["pnl"] > 0]
    losses = [t for t in closed_trades if t["pnl"] <= 0]
    gw = sum(t["pnl"] for t in wins)
    gl = sum(abs(t["pnl"]) for t in losses)
    pf = (gw / gl) if gl > 1e-9 else 0.0
    wr = (len(wins) / n_tr * 100.0) if n_tr > 0 else 0.0
    avg_r = (sum(t["r"] for t in closed_trades) / n_tr) if n_tr > 0 else 0.0
    whip_cnt = sum(1 for t in losses if t["whipsaw"])
    whip_rate = (whip_cnt / len(losses) * 100.0) if losses else 0.0

    summ = summarize_curve(dates, eq_series, rets)
    summ.update({
        "code": cfg.code,
        "name": cfg.name,
        "group": cfg.group,
        "trades": n_tr,
        "win_rate_pct": round(wr, 1),
        "pf": round(pf, 2),
        "avg_r": round(avg_r, 2),
        "max_consec_loss": max_consec_loss,
        "sym_reloss_events": sym_reloss_events,
        "loss_count": len(losses),
        "whipsaw_count": whip_cnt,
        "whipsaw_rate_pct": round(whip_rate, 1),
        "trips": trips,
        "lookahead_violations": lookahead_violations,
        "sample_trades": closed_trades if (single_stock_mode or collect_trades) else [],
    })
    return summ


def load_panw_sym() -> ue.Sym:
    p = ROOT / "backtest" / "data" / "panw_5y_case.json"
    bars = json.loads(p.read_text(encoding="utf-8"))
    return ue.build("PANWUSDT", "stock", bars)


def build_configs() -> List[AblCfg]:
    return [
        AblCfg("V0_BASE", "现网基准 (SOP_US_v4 B 1.5%)", "基准"),
        # 方向 1
        AblCfg("D1_CLOSE_CAT30", "D1: 收盘止损 + 3.0×ATR灾难底线", "方向1·收盘止损", sl_mode="close_cat", cat_sl_atr=3.0),
        AblCfg("D1_CLOSE_CAT35", "D1: 收盘止损 + 3.5×ATR灾难底线", "方向1·收盘止损", sl_mode="close_cat", cat_sl_atr=3.5),
        AblCfg("D1_CLOSE_INIT_CAT35", "D1: 仅初始收盘止损(锁盈后盘中) + 3.5×ATR底线", "方向1·收盘止损", sl_mode="close_init_only_cat", cat_sl_atr=3.5),
        AblCfg("D1_CLOSE_2DAY_CAT30", "D1: 连破2日收盘止损 + 3.0×ATR底线", "方向1·收盘止损", sl_mode="close_2day_cat", cat_sl_atr=3.0),
        # 方向 2
        AblCfg("D2_LIMIT_MID_5D", "D2: 5日内挂突破K线中点限价", "方向2·回踩限价", entry_style="limit_mid", limit_ttl=5),
        AblCfg("D2_LIMIT_05ATR_5D", "D2: 5日内挂收盘-0.5×ATR限价", "方向2·回踩限价", entry_style="limit_05atr", limit_ttl=5),
        AblCfg("D2_LIMIT_HH40_5D", "D2: 5日内挂40日高点颈线回踩", "方向2·回踩限价", entry_style="limit_hh40", limit_ttl=5),
        AblCfg("D2_SPLIT_50_50", "D2: 50%开盘进 + 50%挂-0.5×ATR回踩", "方向2·回踩限价", entry_style="split_50_50", limit_ttl=5),
        # 方向 3
        AblCfg("D3_LOSS_CD15", "D3: 单票止损冷却15日(赢3日)", "方向3·冷却与长尾", loss_cooldown=15),
        AblCfg("D3_LOSS_CD25", "D3: 单票止损冷却25日(赢3日)", "方向3·冷却与长尾", loss_cooldown=25),
        AblCfg("D3_TRAIL40", "D3: 吊灯追踪放宽至 4.0×ATR", "方向3·冷却与长尾", dc_trail_atr=4.0),
        AblCfg("D3_TRAIL45", "D3: 吊灯追踪放宽至 4.5×ATR", "方向3·冷却与长尾", dc_trail_atr=4.5),
        AblCfg("D3_DC60", "D3: 突破窗口延长至 60 日", "方向3·冷却与长尾", dc_len=60),
        # 方向 4
        AblCfg("D4_PULL_TP25", "D4: 正股EMA20回踩替代A (2.5R固定止盈)", "方向4·正股回踩", pull_mode="only_tp25"),
        AblCfg("D4_PULL_TRAIL35", "D4: 正股EMA20回踩替代A (3.5×ATR追踪)", "方向4·正股回踩", pull_mode="only_trail35"),
        AblCfg("D4_HYBRID_A2_P2", "D4: 突破A(2槽) + 正股回踩P(2槽)", "方向4·正股回踩", pull_mode="hybrid_a2_p2"),
        AblCfg("D4_HYBRID_A3_P2", "D4: 突破A(3槽) + 正股回踩P(2槽·上限4)", "方向4·正股回踩", pull_mode="hybrid_a3_p2"),
        # 阶段 2 强强组合试探
        AblCfg("C1_CLOSE_T40", "组合1: 初始收盘止损 + 4.0×ATR追踪", "阶段2·组合", sl_mode="close_init_only_cat", cat_sl_atr=3.5, dc_trail_atr=4.0),
        AblCfg("C2_CLOSE_CD15_T40", "组合2: 初始收盘止损 + 损后冷却15日 + 4.0×ATR", "阶段2·组合", sl_mode="close_init_only_cat", cat_sl_atr=3.5, loss_cooldown=15, dc_trail_atr=4.0),
        AblCfg("C3_HYB_CLOSE_T40", "组合3: A3/P2混编 + 初始收盘止损 + 4.0×ATR", "阶段2·组合", sl_mode="close_init_only_cat", cat_sl_atr=3.5, dc_trail_atr=4.0, pull_mode="hybrid_a3_p2"),
    ]


def main() -> None:
    syms, tags, _ = ue.load_all()
    qqq = syms["QQQUSDT"]
    spy = syms["SPYUSDT"]
    vix = syms["VIX"]
    regimes = ue.macro_regimes(qqq, vix)
    spy63 = ue.spy_r63_map(spy)

    main34 = [s for s in syms.values() if "main34" in tags[s.symbol]]
    hyb27 = [s for s in syms.values() if ("main34" in tags[s.symbol] or "legacy2000" in tags[s.symbol])]
    indep34 = [s for s in syms.values() if "indep34" in tags[s.symbol]]
    nvda = syms["NVDAUSDT"]
    panw = load_panw_sym()

    cfgs = build_configs()
    results: Dict[str, Any] = {
        "W10_MAIN34": {},
        "W10_SAT_ONLY": {},
        "W10_IS": {},
        "W10_OOS": {},
        "W27_HYB27": {},
        "W27_OOS_00_16": {},
        "W10_INDEP34": {},
        "CASE_NVDA": {},
        "CASE_PANW": {},
    }

    for c in cfgs:
        print(f"Running {c.code} ...", flush=True)
        results["W10_MAIN34"][c.code] = run_ablation(main34, qqq, regimes, spy63, c, "2017-01-01", "2026-12-31")
        c_sat = AblCfg(**{**c.__dict__, "core_enabled": False})
        results["W10_SAT_ONLY"][c.code] = run_ablation(main34, qqq, regimes, spy63, c_sat, "2017-01-01", "2026-12-31")
        results["W10_IS"][c.code] = run_ablation(main34, qqq, regimes, spy63, c, "2017-01-01", "2021-12-31")
        results["W10_OOS"][c.code] = run_ablation(main34, qqq, regimes, spy63, c, "2022-01-01", "2026-12-31")
        results["W27_HYB27"][c.code] = run_ablation(hyb27, qqq, regimes, spy63, c, "2000-01-01", "2026-12-31")
        results["W27_OOS_00_16"][c.code] = run_ablation(hyb27, qqq, regimes, spy63, c, "2000-01-01", "2016-12-31")
        results["W10_INDEP34"][c.code] = run_ablation(indep34, qqq, regimes, spy63, c, "2017-01-01", "2026-12-31")

        # 双案例（纯卫星单票，直观还原截图中每一笔）
        c_case = AblCfg(**{**c.__dict__, "core_enabled": False, "dd_throttle": False, "breaker_dd": 0.0})
        results["CASE_NVDA"][c.code] = run_ablation([nvda], qqq, regimes, spy63, c_case, "2025-04-01", "2026-12-07", single_stock_mode=True)
        results["CASE_PANW"][c.code] = run_ablation([panw], qqq, regimes, spy63, c_case, "2023-05-01", "2025-03-01", single_stock_mode=True)

    out_path = ROOT / "backtest" / "results_us_v4_whipsaw_ablation.json"
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"DONE! Saved to {out_path}")


if __name__ == "__main__":
    main()
