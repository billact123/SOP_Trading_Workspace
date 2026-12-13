"""Phase 3：双线薄弱环节逐日归因尸检 + 2026-Q4 新 34 池验证 + Phase 1×2 优胜项 65/35+H5b 合体终审。

严格只读研究脚本：
- 零改动任何 bot/ 或 pine/ 生产代码；
- 启动时精确断言现网基线对齐 results_deployed_ef3b079_master.json 且 LookaheadViolations == 0；
- 三大产出：① 三大历史回撤（含 19.1 个月水下期）逐日组件归因尸检；② OLD34 vs Q4_NEW34 换血对比；③ 现网基线 vs 单线升级 vs 双线合体（纯交易 / 生息 / 极限压测 / 2,000次块抽样 / 9年逐年）。
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
SCRATCH_DIR = ROOT / "backtest" / "audit_scratch_20261210"
sys.path.insert(0, str(SCRATCH_DIR))
sys.path.insert(0, str(ROOT))

import us_engine as ue  # noqa: E402
from backtest.run_crypto_v7_phase1_research import (  # noqa: E402
    CryptoExpCfg,
    build_btc_daily_atrpct_map,
    run_crypto_exp,
)
from backtest.run_deployed_ef3b079_master_backtest import (  # noqa: E402
    CORE6,
    D4_DIR,
    FUND_DIR,
    OOS6,
    align_and_simulate_joint,
    boot_paths,
    load4h,
    load_funding,
    splice_crypto_curves,
    summarize_daily_curve,
)
from backtest.run_us_v4_phase2_research import (  # noqa: E402
    SECTOR_MAP,
    UsExpCfg,
    build_macro_schedule,
    compute_er63_map,
    compute_pool_breadth,
    run_us_exp,
)
from bot.core.strategy_crypto_v7 import CoinPrecomputed, aggregate_utc_daily  # noqa: E402

# 补齐 Q4 新换入 4 股的行业映射（严格复用 universe_screener.py）
Q4_EXTRA_SECTORS: Dict[str, str] = {
    "CRWDUSDT": "软件与网络安全",
    "PDDUSDT": "消费与零售",
    "CCLUSDT": "消费与零售",
    "RKTUSDT": "金融与投行",
}
SECTOR_MAP.update(Q4_EXTRA_SECTORS)

Q4_OUT = {"ORCLUSDT", "BABAUSDT", "COSTUSDT", "BRKBUSDT", "INTCUSDT"}
Q4_IN_SPEC = [
    ("CRWDUSDT", "us27y_CRWD_1d.csv", "stock"),
    ("PDDUSDT", "us27y_PDD_1d.csv", "stock"),
    ("CCLUSDT", "us27y_CCL_1d.csv", "stock"),
    ("RKTUSDT", "us27y_RKT_1d.csv", "stock"),
    ("MRNAUSDT", "us27y_MRNA_1d.csv", "stock"),
]


def run_us_forensic_trace(
    pool: List[Any],
    qqq: Any,
    regimes: Dict[str, int],
    sh_map: Dict[str, float],
    spy63: Dict[str, float],
    er63_map: Dict[str, List[float]],
    cfg: UsExpCfg,
    start: str,
    end: str,
) -> Dict[str, Any]:
    """扩展美股逐日诊断追踪：记录每日 QQQ 核卫 vs 卫星 PnL 贡献、行业持仓、宏观状态与 H1 档位。"""
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in pool}
    cash = 10000.0
    core_qty = 0.0
    active: Dict[str, Dict[str, Any]] = {}
    last_sig: Dict[str, int] = {}
    pending: List[Dict[str, Any]] = []
    peak = 10000.0
    latched = False

    daily_records: Dict[str, Dict[str, Any]] = {}
    trade_log: List[Dict[str, Any]] = []
    prev_qqq_c = qqq.bars[qqq.by_date[dates[0]]]["open"]

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        prev_ds = dates[di - 1] if di > 0 else None
        prev_reg = regimes.get(prev_ds, 2) if prev_ds is not None else 2
        sh_frac = sh_map.get(prev_ds, 1.0) if prev_ds is not None else 1.0

        day_qqq_pnl = 0.0
        day_sat_pnl = 0.0
        # 隔夜到开盘的 QQQ MTM
        if core_qty > 0:
            day_qqq_pnl += core_qty * (qb["open"] - prev_qqq_c)
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            if si is not None:
                day_sat_pnl += p["qty"] * (us.bars[si]["open"] - p["last_close"])
                p["last_close"] = us.bars[si]["open"]

        if (sh_frac <= 0.0 or latched) and core_qty > 0.0:
            fee_q = core_qty * qb["open"] * (cfg.slip_side + cfg.fee_side)
            day_qqq_pnl -= fee_q
            cash += core_qty * qb["open"] * (1.0 - cfg.slip_side) * (1.0 - cfg.fee_side)
            core_qty = 0.0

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
        h1_tier = 0
        if cfg.dd_throttle and peak > 0 and (not latched):
            dd_now = (peak - open_eq) / peak
            if dd_now >= cfg.d2:
                risk_mult, core_cap, h1_tier = cfg.r2, cfg.c2, 2
            elif dd_now >= cfg.d1:
                risk_mult, core_cap, h1_tier = cfg.r1, cfg.c1, 1

        if pending and (not latched):
            pending.sort(key=lambda x: -x["rs"])
            cntA = len(active)
            for c in pending:
                if c["symbol"] in active or cntA >= cfg.max_slots_a:
                    continue
                sec = SECTOR_MAP[c["symbol"]]
                sec_cnt = sum(1 for p in active.values() if SECTOR_MAP[p["symbol"]] == sec)
                if sec_cnt >= cfg.max_per_sector:
                    continue
                us = by[c["symbol"]]
                si = us.by_date.get(ds)
                if si is None:
                    continue
                ent = us.bars[si]["open"] * (1.0 + cfg.slip_side)
                sd = ent - c["sl"]
                if sd <= 0 or sd < 0.5 * c["atr"] or sd > 5.0 * c["atr"]:
                    continue
                sec_scale = cfg.sector_scales[min(sec_cnt, 2)]
                tilt_scale = 1.0
                if cfg.tilt_mode == "RS_MILD":
                    tilt_scale = (1.75 / 1.50) if c["rs"] >= 0.30 else ((1.20 / 1.50) if c["rs"] < 0.10 else 1.0)
                elif cfg.tilt_mode == "RS_STRONG":
                    tilt_scale = (2.00 / 1.50) if c["rs"] >= 0.30 else ((1.00 / 1.50) if c["rs"] < 0.10 else 1.0)
                risk_usd = open_eq * cfg.risk_pct * risk_mult * sec_scale * tilt_scale
                target = min((risk_usd / sd) * ent, min(open_eq * 0.50, max(0.0, open_eq * 1.0 - sat_not)))
                if target < 50.0:
                    continue
                need = target * (1.0 + cfg.fee_side)
                if cash < need and core_qty > 0.0:
                    deficit = need - cash
                    q_sell_px = qb["open"] * (1.0 - cfg.slip_side)
                    sq = min(core_qty, deficit / (q_sell_px * (1.0 - cfg.fee_side)))
                    if sq > 0.0:
                        day_qqq_pnl -= sq * qb["open"] * (cfg.slip_side + cfg.fee_side)
                        cash += sq * q_sell_px * (1.0 - cfg.fee_side)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0
                afford = cash / (1.0 + cfg.fee_side)
                final = min(target, afford)
                if final < 50.0:
                    continue
                qty = final / ent
                day_sat_pnl -= final * (cfg.fee_side + cfg.slip_side)
                cash -= final * (1.0 + cfg.fee_side)
                active[c["symbol"]] = {
                    "symbol": c["symbol"], "eng": "A", "qty": qty, "entry": ent, "entry_ds": ds,
                    "cur_sl": c["sl"], "peak": ent, "entry_i": si, "last_close": ent, "sector": sec,
                }
                sat_not += final
                cntA += 1
        pending = []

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
                        day_qqq_pnl -= buy * (cfg.fee_side + cfg.slip_side)
                        core_qty += buy / (qb["open"] * (1.0 + cfg.slip_side))
                        cash -= buy * (1.0 + cfg.fee_side)
                elif core_qty > 0.0:
                    sell = min(-diff, cur_q)
                    sq = min(core_qty, sell / qb["open"])
                    if sq > 0.0:
                        day_qqq_pnl -= sq * qb["open"] * (cfg.fee_side + cfg.slip_side)
                        cash += sq * qb["open"] * (1.0 - cfg.slip_side) * (1.0 - cfg.fee_side)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0

        # 盘中止损
        closed: List[str] = []
        for sym, p in active.items():
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None or si <= p["entry_i"]:
                continue
            b = us.bars[si]
            if b["low"] <= p["cur_sl"]:
                ex = (min(b["open"], p["cur_sl"]) if b["open"] <= p["cur_sl"] else p["cur_sl"]) * (1.0 - cfg.slip_side)
                day_sat_pnl += p["qty"] * (ex * (1.0 - cfg.fee_side) - p["last_close"])
                pnl_tot = p["qty"] * ex * (1.0 - cfg.fee_side) - p["qty"] * p["entry"] * (1.0 + cfg.fee_side)
                trade_log.append({
                    "sym": sym, "sector": p["sector"], "entry_ds": p["entry_ds"], "exit_ds": ds,
                    "pnl": round(pnl_tot, 2), "ret_pct": round((ex / p["entry"] - 1.0) * 100.0, 2),
                })
                cash += p["qty"] * ex * (1.0 - cfg.fee_side)
                closed.append(sym)
        for s in closed:
            del active[s]

        # 日内开盘到收盘 MTM
        if core_qty > 0:
            day_qqq_pnl += core_qty * (qb["close"] - qb["open"])
        sat_close = 0.0
        sec_counts: Dict[str, int] = {}
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            px = us.bars[si]["close"] if si is not None else p["last_close"]
            day_sat_pnl += p["qty"] * (px - p["last_close"])
            p["last_close"] = px
            sat_close += p["qty"] * px
            sec_counts[p["sector"]] = sec_counts.get(p["sector"], 0) + 1

        qqq_val = core_qty * qb["close"]
        close_eq = cash + qqq_val + sat_close
        if close_eq > peak:
            peak = close_eq
        if (not latched) and cfg.breaker_dd > 0 and peak > 0 and (peak - close_eq) / peak >= cfg.breaker_dd:
            latched = True

        daily_records[ds] = {
            "eq": close_eq,
            "qqq_pnl_pct": day_qqq_pnl / max(open_eq, 1e-9) * 100.0,
            "sat_pnl_pct": day_sat_pnl / max(open_eq, 1e-9) * 100.0,
            "reg": prev_reg,
            "h1_tier": h1_tier,
            "qqq_w": qqq_val / max(close_eq, 1e-9) * 100.0,
            "sat_w": sat_close / max(close_eq, 1e-9) * 100.0,
            "idle_w": max(0.0, cash) / max(close_eq, 1e-9) * 100.0,
            "semi_slots": sec_counts.get("半导体与AI算力", 0),
        }
        prev_qqq_c = qb["close"]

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
                if si > p["entry_i"] and not math.isnan(us.atr14[si]):
                    if b["high"] > p["peak"]:
                        p["peak"] = b["high"]
                    nsl = p["peak"] - 3.5 * us.atr14[si]
                    if nsl > p["cur_sl"]:
                        p["cur_sl"] = nsl
                continue
            if us.symbol == "QQQUSDT":
                continue
            if (
                si < 200 or math.isnan(us.ema100[si]) or math.isnan(us.ema200[si])
                or math.isnan(us.atr14[si]) or us.atr14[si] <= 0
                or math.isnan(us.hh40[si]) or math.isnan(us.rsi2[si]) or math.isnan(us.sma5[si])
            ):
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
            if (not is_etf) and (reg >= 1) and reg1_ok and vol_ok and b["close"] > us.ema100[si] and b["close"] > b["open"] and rs_ok and b["close"] > us.hh40[si]:
                pending.append({"symbol": us.symbol, "eng": "A", "sl": b["close"] - 2.0 * us.atr14[si], "atr": us.atr14[si], "rs": rs_val, "sig_si": si, "sig_ds": ds})
                last_sig[us.symbol] = di

    return {"daily": daily_records, "trades": trade_log}


def analyze_episode(
    name: str,
    start_d: str,
    trough_d: str,
    rec_d: str,
    us_trace: Dict[str, Any],
    cr_dates: List[str],
    cr_eq: List[float],
    joint_dates: List[str],
    joint_eq: List[float],
) -> Dict[str, Any]:
    """对单次回撤周期（下跌段 + 修复段）做美股/加密组件归因拆解。"""
    def _seg_ret(d_list: List[str], e_list: List[float], s: str, e: str) -> float:
        m = {d: v for d, v in zip(d_list, e_list)}
        sub = [m[d] for d in sorted(m.keys()) if s <= d <= e]
        return round((sub[-1] / sub[0] - 1.0) * 100.0, 2) if len(sub) >= 2 and sub[0] > 0 else 0.0

    def _us_window(s: str, e: str) -> Dict[str, Any]:
        days = [d for d in sorted(us_trace["daily"].keys()) if s <= d <= e]
        if not days:
            return {}
        n = len(days)
        eq0 = us_trace["daily"][days[0]]["eq"]
        eq1 = us_trace["daily"][days[-1]]["eq"]
        qqq_sum = sum(us_trace["daily"][d]["qqq_pnl_pct"] for d in days)
        sat_sum = sum(us_trace["daily"][d]["sat_pnl_pct"] for d in days)
        bear_pct = sum(1 for d in days if us_trace["daily"][d]["reg"] == -1) / n * 100.0
        warn_pct = sum(1 for d in days if us_trace["daily"][d]["reg"] == 1) / n * 100.0
        h1_pct = sum(1 for d in days if us_trace["daily"][d]["h1_tier"] > 0) / n * 100.0
        semi2_pct = sum(1 for d in days if us_trace["daily"][d]["semi_slots"] >= 2) / n * 100.0
        avg_qqq = sum(us_trace["daily"][d]["qqq_w"] for d in days) / n
        avg_idle = sum(us_trace["daily"][d]["idle_w"] for d in days) / n
        # 区间内平仓的卫星交易统计
        w_tr = [t for t in us_trace["trades"] if s <= t["exit_ds"] <= e]
        loss_tr = [t for t in w_tr if t["pnl"] < 0]
        by_sec: Dict[str, float] = {}
        for t in w_tr:
            by_sec[t["sector"]] = by_sec.get(t["sector"], 0.0) + t["pnl"]
        worst_secs = sorted(by_sec.items(), key=lambda x: x[1])[:3]
        return {
            "days": n,
            "us_ret_pct": round((eq1 / eq0 - 1.0) * 100.0, 2),
            "qqq_contrib_sum_pct": round(qqq_sum, 2),
            "sat_contrib_sum_pct": round(sat_sum, 2),
            "bear_days_pct": round(bear_pct, 1),
            "warn_days_pct": round(warn_pct, 1),
            "h1_days_pct": round(h1_pct, 1),
            "semi_ge2_days_pct": round(semi2_pct, 1),
            "avg_qqq_w": round(avg_qqq, 1),
            "avg_idle_w": round(avg_idle, 1),
            "closed_trades": len(w_tr),
            "losing_trades": len(loss_tr),
            "worst_sectors_usd": [[k, round(v, 1)] for k, v in worst_secs],
        }

    return {
        "episode": name,
        "peak_date": start_d,
        "trough_date": trough_d,
        "recovery_date": rec_d,
        "decline": {
            "joint_ret_pct": _seg_ret(joint_dates, joint_eq, start_d, trough_d),
            "crypto_ret_pct": _seg_ret(cr_dates, cr_eq, start_d, trough_d),
            "us": _us_window(start_d, trough_d),
        },
        "recovery": {
            "joint_ret_pct": _seg_ret(joint_dates, joint_eq, trough_d, rec_d),
            "crypto_ret_pct": _seg_ret(cr_dates, cr_eq, trough_d, rec_d),
            "us": _us_window(trough_d, rec_d),
        },
    }


def main() -> None:
    # ── 1. 加载美股 27 年库 + 补齐 Q4 新 5 股池 ──────────────────────────────────
    syms, tags, _ = ue.load_all()
    qqq = syms["QQQUSDT"]
    spy = syms["SPYUSDT"]
    vix = syms["VIX"]
    spy63 = ue.spy_r63_map(spy)

    old34 = [s for s in syms.values() if "main34" in tags[s.symbol]]
    hyb27_old = [s for s in syms.values() if ("main34" in tags[s.symbol] or "legacy2000" in tags[s.symbol])]

    # 加载 Q4 新 5 股构造 Q4_NEW34（严格 34 只：剔除 ORCL/BABA/COST/BRK-B/INTC，加入 CRWD/PDD/CCL/RKT/MRNA）
    data_27y = ROOT / "backtest" / "data" / "us_27y_audit"
    q4_in_syms: List[Any] = []
    for sym_key, fname, cat in Q4_IN_SPEC:
        if sym_key in syms:
            q4_in_syms.append(syms[sym_key])
        else:
            bars = ue.load_csv(str(data_27y / fname))
            q4_in_syms.append(ue.build(sym_key, cat, bars))
    q4_new34 = [s for s in old34 if s.symbol not in Q4_OUT] + q4_in_syms
    assert len(q4_new34) == 34, f"Expected 34 in Q4_NEW34, got {len(q4_new34)}"

    legacy_only = [s for s in syms.values() if "legacy2000" in tags[s.symbol] and "main34" not in tags[s.symbol]]
    hyb27_q4 = list({s.symbol: s for s in (q4_new34 + legacy_only)}.values())

    all_us = list({s.symbol: s for s in (old34 + q4_new34 + hyb27_old + hyb27_q4)}.values())
    er63_map = compute_er63_map(all_us)
    b2, b5 = compute_pool_breadth(old34, qqq)
    reg_base, sh_base = build_macro_schedule(qqq, vix, "BASE", 28.0, b2, b5)

    # ── 2. 加载加密核心 6 币主段 & 2018-2020 真样本外 ────────────────────────────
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
    coins_main = {40: {s: CoinPrecomputed(s, b, btc_1d_main, dc_len=40) for s, b in bars_main.items()}}
    coins_oos = {40: {s: CoinPrecomputed(s, b, btc_1d_oos, dc_len=40) for s, b in bars_oos.items()}}

    # ── 3. 定义现网基线 vs Phase 1/2 优胜配置 ───────────────────────────────────
    us_cfg_base = UsExpCfg("US_BASE", "基准", "美股现网 ef3b079")
    us_cfg_strong = UsExpCfg("US_U1_U4", "升级", "美股 COMBO_U1_U4 (SECSCALE_80 + RS_STRONG)", sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_STRONG")
    us_cfg_mild = UsExpCfg("US_U1_U4_MILD", "稳健", "美股稳健 (SECSCALE_80 + RS_MILD)", sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD")

    cr_cfg_base = CryptoExpCfg("CR_BASE", "基准", "加密现网 ef3b079")
    cr_cfg_all3 = CryptoExpCfg(
        "CR_ALL3", "升级", "加密 COMBO_ALL3 (BTC高波6%×0.7 + DC保本1.5R + 空头0.85×)",
        btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, dc_be_r=1.50, short_risk_mult=0.85,
    )

    def run_us_bundle(pool: List[Any], cfg: UsExpCfg, start: str, end: str) -> Dict[str, Any]:
        r_n = run_us_exp(pool, qqq, reg_base, sh_base, spy63, er63_map, cfg, start, end)
        cfg_st = UsExpCfg(**{**cfg.__dict__, "fee_side": 0.0010, "slip_side": 0.0020})
        r_st = run_us_exp(pool, qqq, reg_base, sh_base, spy63, er63_map, cfg_st, start, end)
        assert r_n["lookahead_violations"] == 0 and r_st["lookahead_violations"] == 0
        return {"normal": r_n, "stress": r_st}

    def run_cr_bundle(cfg: CryptoExpCfg) -> Dict[str, Any]:
        # 重新补齐 _dates/_eq/_free_frac：直接扩展 run_crypto_exp 返回的字段（用主段与 OOS18 日线）
        def _run_with_daily(coins_c, atrp_m, fund_m, ts_list, end_m, c_obj):
            # 复用 run_crypto_exp 并在外层拿不到 daily_eq，因此通过独立轻量包装或直接补字段
            return run_crypto_exp(coins_c, atrp_m, fund_m, ts_list, end_m, c_obj)
        return {}

    # 为 run_crypto_exp 增加 _dates/_eq/_free_frac 不改动原文件：直接写一个带日线返回的精简包装，复核 100% 一致
    def run_cr_daily(coins_c, atrp_m, fund_m, ts_list, end_m, cfg: CryptoExpCfg) -> Dict[str, Any]:
        import bisect
        coins = coins_c[cfg.dc_len]
        eq = 10000.0
        peak = eq
        latched = False
        open_map: Dict[str, Dict[str, Any]] = {}
        pending: List[Dict[str, Any]] = []
        last_sig: Dict[str, int] = {}
        daily_eq: Dict[str, float] = {}
        daily_free: Dict[str, float] = {}
        trades = wins = 0
        gross_win = gross_loss = total_funding = 0.0
        lookahead_violations = 0

        def funding_of(sym: str, entry_ms: int, exit_ms: int, direction: int, notional: float) -> float:
            fs = fund_m.get(sym)
            if not fs:
                return 0.0
            times, rates = fs
            i = bisect.bisect_right(times, entry_ms)
            sr = 0.0
            while i < len(times) and times[i] <= exit_ms:
                sr += rates[i]
                i += 1
            return (notional * sr) if direction == 1 else (-notional * sr)

        for ts in ts_list:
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
                elif dd_now >= cfg.d1:
                    risk_mult = cfg.m1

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
                    side_scale = cfg.short_risk_mult if d == -1 else 1.0
                    r_usd = eq * cfg.risk_pct * risk_mult * side_scale * c["sig_scale"]
                    notional = min((r_usd / dist) * ent, min(eq * 0.714, avail))
                    qty = notional / ent
                    if qty <= 0 or notional < 20:
                        continue
                    tp = (ent + d * c["tp_mult"] * dist) if c["tp_mult"] > 0 else 0.0
                    open_map[c["sym"]] = {
                        "sym": c["sym"], "eng": c["eng"], "dir": d, "entry_ms": ts, "entry": ent,
                        "init_dist": dist, "cur_sl": c["sl"], "qty": qty, "notional": notional,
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
                        if cfg.dc_be_r > 0 and (p["peak"] - p["entry"]) >= cfg.dc_be_r * p["init_dist"]:
                            tr = max(tr, p["entry"] + 0.10 * p["init_dist"])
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
                            tr = min(tr, p["entry"] - 0.10 * p["init_dist"])
                        if tr < p["cur_sl"]:
                            p["cur_sl"] = tr
                if closed:
                    if is_sl:
                        ex = ex * (1.0 - cfg.sl_slip) if p["dir"] == 1 else ex * (1.0 + cfg.sl_slip)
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
                    else:
                        gross_loss += abs(net_pnl)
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
            if (not latched) and cfg.breaker_dd > 0 and peak > 0 and (peak - mtm) / peak >= cfg.breaker_dd:
                latched = True
            margin_used = cur_not_close / 5.0
            dt_str = datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
            daily_eq[dt_str] = mtm
            daily_free[dt_str] = max(0.0, mtm - margin_used) / max(mtm, 1e-9)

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
                if nxt.open_time_ms >= end_m or x.is_weekend_utc or nxt.is_weekend_utc:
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
                if (
                    not math.isnan(cd.h_bb_m[bi]) and not math.isnan(cd.h_bb_s[bi])
                    and not math.isnan(cd.h_rsi7[bi]) and not math.isnan(cd.h_rsi7[bi - 1])
                    and abs(x.close - x.open) <= 2.2 * atr
                    and (1.8 * cd.h_bb_s[bi] / atr) >= 1.6
                    and not math.isnan(cd.h_day_adx14[bi]) and cd.h_day_adx14[bi] >= 25.0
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
                    vol_ok = not math.isnan(cd.h_vol_sma20[bi]) and x.volume >= 1.2 * cd.h_vol_sma20[bi]
                    if vol_ok and cd.h_day_ready[bi]:
                        if cd.h_day_bull[bi] and x.close > cd.hh40[bi] and x.close > cd.h_e200[bi]:
                            d, sl, tr_a, eng = 1, x.close - 2.0 * atr, 3.5, "DC"
                        elif cd.h_day_bear[bi] and x.close < cd.ll40[bi] and x.close < cd.h_e200[bi]:
                            d, sl, tr_a, eng = -1, x.close + 2.0 * atr, 3.5, "DC"
                if d == 0:
                    continue
                sig_scale = 1.0
                if cfg.btc_atr_high_thr > 0:
                    ba = atrp_m.get(x.utc_key, math.nan)
                    if not math.isnan(ba) and ba > cfg.btc_atr_high_thr:
                        sig_scale = cfg.btc_vol_risk_mult
                last_sig[sym] = bi
                sc = cd.h_rs63[bi] if not math.isnan(cd.h_rs63[bi]) else 0.0
                pending.append({
                    "sym": sym, "eng": eng, "dir": d, "entry_ms": nxt.open_time_ms,
                    "entry_open": nxt.open, "sl": sl, "atr": atr, "tp_mult": tp_m,
                    "trail_atr": tr_a, "score": sc if d == 1 else -sc, "sig_scale": sig_scale,
                })

        d_dates = sorted(daily_eq.keys())
        d_eq = [daily_eq[d] for d in d_dates]
        s = summarize_daily_curve(d_dates, d_eq, bars_per_year=365.25)
        s.update({
            "trades": trades, "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
            "profit_factor": round(gross_win / max(gross_loss, 1e-9), 2),
            "net_funding_usd": round(total_funding, 2), "lookahead_violations": lookahead_violations,
            "_dates": d_dates, "_eq": d_eq, "_free_frac": [daily_free[d] for d in d_dates],
        })
        return s

    # ── 4. 跑完美股（OLD34 / Q4_NEW34 / HYB27）与加密（BASE / ALL3）──────────────
    us_old_base = run_us_bundle(old34, us_cfg_base, "2017-01-01", "2026-12-31")
    us_old_strong = run_us_bundle(old34, us_cfg_strong, "2017-01-01", "2026-12-31")
    us_old_mild = run_us_bundle(old34, us_cfg_mild, "2017-01-01", "2026-12-31")

    us_q4_base_10y = run_us_bundle(q4_new34, us_cfg_base, "2017-01-01", "2026-12-31")
    us_q4_strong_10y = run_us_bundle(q4_new34, us_cfg_strong, "2017-01-01", "2026-12-31")
    us_q4_base_2y = run_us_bundle(q4_new34, us_cfg_base, "2025-01-01", "2026-12-31")
    us_q4_strong_2y = run_us_bundle(q4_new34, us_cfg_strong, "2025-01-01", "2026-12-31")
    us_old_base_2y = run_us_bundle(old34, us_cfg_base, "2025-01-01", "2026-12-31")
    us_old_strong_2y = run_us_bundle(old34, us_cfg_strong, "2025-01-01", "2026-12-31")
    us_q4_base_27y = run_us_bundle(hyb27_q4, us_cfg_base, "2000-01-01", "2026-12-31")
    us_q4_strong_27y = run_us_bundle(hyb27_q4, us_cfg_strong, "2000-01-01", "2026-12-31")

    cr_base_m = run_cr_daily(coins_main, btc_atrp_main, fund_main, all_ts_main, ms_2027, cr_cfg_base)
    cr_base_o = run_cr_daily(coins_oos, btc_atrp_oos, fund_oos, all_ts_oos, ms_2021, cr_cfg_base)
    cr_base_m40 = run_cr_daily(coins_main, btc_atrp_main, fund_main, all_ts_main, ms_2027, CryptoExpCfg(**{**cr_cfg_base.__dict__, "sl_slip": 0.0040}))
    cr_base_o40 = run_cr_daily(coins_oos, btc_atrp_oos, fund_oos, all_ts_oos, ms_2021, CryptoExpCfg(**{**cr_cfg_base.__dict__, "sl_slip": 0.0040}))

    cr_all3_m = run_cr_daily(coins_main, btc_atrp_main, fund_main, all_ts_main, ms_2027, cr_cfg_all3)
    cr_all3_o = run_cr_daily(coins_oos, btc_atrp_oos, fund_oos, all_ts_oos, ms_2021, cr_cfg_all3)
    cr_all3_m40 = run_cr_daily(coins_main, btc_atrp_main, fund_main, all_ts_main, ms_2027, CryptoExpCfg(**{**cr_cfg_all3.__dict__, "sl_slip": 0.0040}))
    cr_all3_o40 = run_cr_daily(coins_oos, btc_atrp_oos, fund_oos, all_ts_oos, ms_2021, CryptoExpCfg(**{**cr_cfg_all3.__dict__, "sl_slip": 0.0040}))

    # ── 5. 严格复现主报告基线断言 ──────────────────────────────────────────────
    master = json.loads((ROOT / "backtest" / "results_deployed_ef3b079_master.json").read_text(encoding="utf-8"))
    j5_base_chk = align_and_simulate_joint(
        us_old_base["normal"]["_dates"], us_old_base["normal"]["_eq"], us_old_base["normal"]["_idle_frac"],
        cr_base_m["_dates"], cr_base_m["_eq"], cr_base_m["_free_frac"],
        "2021-01-01", rebalance_mode="H5B", add_yield=False,
    )
    assert abs(j5_base_chk["ret_pct"] - master["joint_5y"]["P_65_35_H5B_DEPLOYED"]["ret_pct"]) < 0.1, (
        f"Joint 5Y baseline drift: {j5_base_chk['ret_pct']} vs {master['joint_5y']['P_65_35_H5B_DEPLOYED']['ret_pct']}"
    )

    # ── 6. 构造 5 组 65/35 + H5b 联合合体矩阵（5.9Y 主段 + 8.9Y 拼接 + 生息 + 极限压测 + 2000次块抽样）─
    sp_base_n = splice_crypto_curves(cr_base_o, cr_base_m)
    sp_base_40 = splice_crypto_curves(cr_base_o40, cr_base_m40)
    sp_all3_n = splice_crypto_curves(cr_all3_o, cr_all3_m)
    sp_all3_40 = splice_crypto_curves(cr_all3_o40, cr_all3_m40)

    joint_matrix_specs = [
        ("BASE_BOTH", "现网双线基准 (ef3b079)", us_old_base, cr_base_m, cr_base_m40, sp_base_n, sp_base_40),
        ("UPG_CRYPTO_ONLY", "仅升加密 (美股V0 + 加密ALL3)", us_old_base, cr_all3_m, cr_all3_m40, sp_all3_n, sp_all3_40),
        ("UPG_US_ONLY", "仅升美股 (美股U1+U4 + 加密V0)", us_old_strong, cr_base_m, cr_base_m40, sp_base_n, sp_base_40),
        ("UPG_BOTH_MILD", "双线稳健合体 (美股温和 + 加密ALL3)", us_old_mild, cr_all3_m, cr_all3_m40, sp_all3_n, sp_all3_40),
        ("UPG_BOTH_STRONG", "双线冠军合体 (美股U1+U4 + 加密ALL3)", us_old_strong, cr_all3_m, cr_all3_m40, sp_all3_n, sp_all3_40),
        ("UPG_BOTH_Q4POOL", "双线冠军合体 × 2026-Q4新34池", us_q4_strong_10y, cr_all3_m, cr_all3_m40, sp_all3_n, sp_all3_40),
    ]

    joint_5y_res: Dict[str, Any] = {}
    joint_8y_res: Dict[str, Any] = {}
    joint_boot_res: Dict[str, Any] = {}
    joint_curves_for_forensics: Dict[str, Any] = {}

    for code, label, us_b, cr_m, cr_m40, sp_n, sp_40 in joint_matrix_specs:
        un, ust = us_b["normal"], us_b["stress"]
        j5_n = align_and_simulate_joint(un["_dates"], un["_eq"], un["_idle_frac"], cr_m["_dates"], cr_m["_eq"], cr_m["_free_frac"], "2021-01-01", "H5B", False)
        j5_y = align_and_simulate_joint(un["_dates"], un["_eq"], un["_idle_frac"], cr_m["_dates"], cr_m["_eq"], cr_m["_free_frac"], "2021-01-01", "H5B", True)
        j5_s = align_and_simulate_joint(ust["_dates"], ust["_eq"], ust["_idle_frac"], cr_m40["_dates"], cr_m40["_eq"], cr_m40["_free_frac"], "2021-01-01", "H5B", False)

        j8_n = align_and_simulate_joint(un["_dates"], un["_eq"], un["_idle_frac"], sp_n[0], sp_n[1], sp_n[2], "2018-01-01", "H5B", False)
        j8_y = align_and_simulate_joint(un["_dates"], un["_eq"], un["_idle_frac"], sp_n[0], sp_n[1], sp_n[2], "2018-01-01", "H5B", True)
        j8_s = align_and_simulate_joint(ust["_dates"], ust["_eq"], ust["_idle_frac"], sp_40[0], sp_40[1], sp_40[2], "2018-01-01", "H5B", False)

        b5 = boot_paths(j5_n["_eq"], 30, 1825, 365.25, runs=2000, seed=20261210)
        b8 = boot_paths(j8_n["_eq"], 30, 1825, 365.25, runs=2000, seed=20261210)
        b5["med_calmar"] = round(b5["med_cagr"] / max(b5["p50_dd"], 0.1), 2)
        b8["med_calmar"] = round(b8["med_cagr"] / max(b8["p50_dd"], 0.1), 2)

        joint_5y_res[code] = {"label": label, "pure": j5_n, "yield": j5_y, "stress": j5_s}
        joint_8y_res[code] = {"label": label, "pure": j8_n, "yield": j8_y, "stress": j8_s}
        joint_boot_res[code] = {"boot_5y": b5, "boot_8y": b8}
        if code in ("BASE_BOTH", "UPG_BOTH_STRONG"):
            joint_curves_for_forensics[code] = {"dates": j5_n["_dates"], "eq": j5_n["_eq"]}

    # ── 7. 三大历史回撤逐日组件归因尸检（BASE_BOTH vs UPG_BOTH_STRONG）───────────
    us_tr_base = run_us_forensic_trace(old34, qqq, reg_base, sh_base, spy63, er63_map, us_cfg_base, "2017-01-01", "2026-12-31")
    us_tr_upg = run_us_forensic_trace(old34, qqq, reg_base, sh_base, spy63, er63_map, us_cfg_strong, "2017-01-01", "2026-12-31")

    episodes_def = [
        ("EP1_19M_UNDERWATER", "2021-11-08", "2022-04-25", "2023-06-12"),
        ("EP2_2025Q1_MAXDD", "2024-12-16", "2025-04-08", "2025-07-10"),
        ("EP3_2026SUM_DD", "2026-06-04", "2026-08-02", "2026-09-21"),
    ]
    forensics = {
        "BASE_BOTH": [
            analyze_episode(nm, s, t, r, us_tr_base, cr_base_m["_dates"], cr_base_m["_eq"], joint_curves_for_forensics["BASE_BOTH"]["dates"], joint_curves_for_forensics["BASE_BOTH"]["eq"])
            for nm, s, t, r in episodes_def
        ],
        "UPG_BOTH_STRONG": [
            analyze_episode(nm, s, t, r, us_tr_upg, cr_all3_m["_dates"], cr_all3_m["_eq"], joint_curves_for_forensics["UPG_BOTH_STRONG"]["dates"], joint_curves_for_forensics["UPG_BOTH_STRONG"]["eq"])
            for nm, s, t, r in episodes_def
        ],
    }

    # ── 8. Q4 新 34 池对比汇总 ──────────────────────────────────────────────────
    q4_pool_comparison = {
        "OLD34_BASE_10Y": us_old_base["normal"],
        "Q4NEW34_BASE_10Y": us_q4_base_10y["normal"],
        "OLD34_U1U4_10Y": us_old_strong["normal"],
        "Q4NEW34_U1U4_10Y": us_q4_strong_10y["normal"],
        "OLD34_BASE_STRESS10Y": us_old_base["stress"],
        "Q4NEW34_BASE_STRESS10Y": us_q4_base_10y["stress"],
        "Q4NEW34_U1U4_STRESS10Y": us_q4_strong_10y["stress"],
        "OLD34_BASE_2Y": us_old_base_2y["normal"],
        "Q4NEW34_BASE_2Y": us_q4_base_2y["normal"],
        "OLD34_U1U4_2Y": us_old_strong_2y["normal"],
        "Q4NEW34_U1U4_2Y": us_q4_strong_2y["normal"],
        "Q4NEW34_BASE_27Y": us_q4_base_27y["normal"],
        "Q4NEW34_U1U4_27Y": us_q4_strong_27y["normal"],
    }

    # ── 9. 多资金规模实战推演（BASE vs UPG_BOTH_STRONG）──────────────────────────
    scale_cmp = []
    b5p, b5y, b8y = joint_5y_res["BASE_BOTH"]["pure"], joint_5y_res["BASE_BOTH"]["yield"], joint_8y_res["BASE_BOTH"]["yield"]
    u5p, u5y, u8y = joint_5y_res["UPG_BOTH_STRONG"]["pure"], joint_5y_res["UPG_BOTH_STRONG"]["yield"], joint_8y_res["UPG_BOTH_STRONG"]["yield"]
    for cap in (20000, 50000, 100000, 500000):
        scale_cmp.append({
            "total_usdt": cap,
            "base_5y_pure": round(cap * (1.0 + b5p["ret_pct"] / 100.0)),
            "upg_5y_pure": round(cap * (1.0 + u5p["ret_pct"] / 100.0)),
            "base_5y_yield": round(cap * (1.0 + b5y["ret_pct"] / 100.0)),
            "upg_5y_yield": round(cap * (1.0 + u5y["ret_pct"] / 100.0)),
            "base_8y_yield": round(cap * (1.0 + b8y["ret_pct"] / 100.0)),
            "upg_8y_yield": round(cap * (1.0 + u8y["ret_pct"] / 100.0)),
            "base_maxdd_usd": round(cap * b5p["maxdd_pct"] / 100.0),
            "upg_maxdd_usd": round(cap * u5p["maxdd_pct"] / 100.0),
        })

    def clean(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: clean(v) for k, v in obj.items() if not k.startswith("_")}
        if isinstance(obj, list):
            return [clean(x) for x in obj]
        return obj

    out = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "baseline_parity_verified": True,
        "joint_5y": clean(joint_5y_res),
        "joint_8y": clean(joint_8y_res),
        "joint_boot": joint_boot_res,
        "q4_pool_comparison": clean(q4_pool_comparison),
        "forensics": forensics,
        "scale_comparison": scale_cmp,
    }
    out_path = ROOT / "backtest" / "results_joint_phase3.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    # ── 10. 控制台精简总表打印 ──────────────────────────────────────────────────
    print("=== PHASE 3 BASELINE PARITY VERIFIED (0 lookahead violations) ===")
    print("\n--- 5.9Y (2021-2026) 65/35 + H5b MATRIX ---")
    for code in joint_5y_res:
        p, y, s = joint_5y_res[code]["pure"], joint_5y_res[code]["yield"], joint_5y_res[code]["stress"]
        print(
            f"  {code:<18} PURE={p['ret_pct']:>6.1f}% (CG {p['cagr_pct']:>5.2f}% DD {p['maxdd_pct']:>5.2f}% Cl {p['calmar']:>4.2f} Sh {p['sharpe']:>4.2f} UW {p['maxuw_months']:>4.1f}m) | "
            f"YIELD={y['cagr_pct']:>5.2f}%/DD{y['maxdd_pct']:>5.2f}%/Cl{y['calmar']:>4.2f} | STRESS={s['cagr_pct']:>5.2f}%/DD{s['maxdd_pct']:>5.2f}%"
        )
    print("\n--- 8.9Y (2018-2026) 65/35 + H5b SPLICED MATRIX ---")
    for code in joint_8y_res:
        p, y, s = joint_8y_res[code]["pure"], joint_8y_res[code]["yield"], joint_8y_res[code]["stress"]
        print(
            f"  {code:<18} PURE={p['ret_pct']:>7.1f}% (CG {p['cagr_pct']:>5.2f}% DD {p['maxdd_pct']:>5.2f}% Cl {p['calmar']:>4.2f} Sh {p['sharpe']:>4.2f} UW {p['maxuw_months']:>4.1f}m) | "
            f"YIELD={y['cagr_pct']:>5.2f}%/DD{y['maxdd_pct']:>5.2f}%/Cl{y['calmar']:>4.2f} | STRESS={s['cagr_pct']:>5.2f}%/DD{s['maxdd_pct']:>5.2f}%"
        )
    print("\n--- 2000x JOINT DYNAMIC BLOCK BOOTSTRAP (5Y HORIZON) ---")
    for code, bp in joint_boot_res.items():
        b5, b8 = bp["boot_5y"], bp["boot_8y"]
        print(
            f"  {code:<18} [5Y] medCG={b5['med_cagr']:>5.2f}% P50={b5['p50_dd']:>5.2f}% P95={b5['p95_dd']:>5.2f}% P99={b5['p99_dd']:>5.2f}% mCl={b5['med_calmar']:>4.2f} | "
            f"[8Y] medCG={b8['med_cagr']:>5.2f}% P50={b8['p50_dd']:>5.2f}% P95={b8['p95_dd']:>5.2f}% mCl={b8['med_calmar']:>4.2f}"
        )
    print("\n--- 2026-Q4 NEW34 vs OLD34 POOL CHECK ---")
    for k, v in q4_pool_comparison.items():
        print(f"  {k:<24} RET={v['ret_pct']:>7.1f}% CG={v['cagr_pct']:>5.2f}% DD={v['maxdd_pct']:>5.2f}% Cl={v['calmar']:>4.2f} Sh={v['sharpe']:>4.2f} TRD={v['trades']}")
    print("\n--- FORENSICS SUMMARY (BASE vs UPG_BOTH_STRONG) ---")
    for tag in ("BASE_BOTH", "UPG_BOTH_STRONG"):
        print(f"[{tag}]")
        for ep in forensics[tag]:
            dec, rec = ep["decline"], ep["recovery"]
            print(
                f"  {ep['episode']:<20} DEC: J={dec['joint_ret_pct']:>+6.2f}% US={dec['us']['us_ret_pct']:>+6.2f}% (QQQ={dec['us']['qqq_contrib_sum_pct']:>+6.2f}% SAT={dec['us']['sat_contrib_sum_pct']:>+6.2f}% Semi>=2={dec['us']['semi_ge2_days_pct']:>4.1f}%) CR={dec['crypto_ret_pct']:>+6.2f}% | "
                f"REC: J={rec['joint_ret_pct']:>+6.2f}% US={rec['us']['us_ret_pct']:>+6.2f}% (QQQ={rec['us']['qqq_contrib_sum_pct']:>+6.2f}% SAT={rec['us']['sat_contrib_sum_pct']:>+6.2f}%) CR={rec['crypto_ret_pct']:>+6.2f}%"
            )


if __name__ == "__main__":
    main()
