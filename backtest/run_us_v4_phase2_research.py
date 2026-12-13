"""Phase 2：美股 SOP_US_v4 核心机制深挖（U1 行业上限 + U2 宏观护盾平滑防抖 + U3 D1组合级终审 + U4 仓位倾斜与槽位高原）。

严格只读研究脚本：
- 零改动任何 bot/ 或 pine/ 生产源码；
- 启动时自动断言 V0_BASE 与 results_deployed_ef3b079_master.json 精确对齐，且全部运行 LookaheadViolations == 0；
- 全量覆盖 MAIN34(10Y) / STRESS(2x费+20bp) / HYB27(27Y) / OOS(2000-2016) / INDEP34(10Y) / CRASHMIX53(10Y) + 2,000次动态块抽样 + 65/35 联合组合影响检验。
"""
from __future__ import annotations

import json
import math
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
from backtest.run_deployed_ef3b079_master_backtest import (  # noqa: E402
    CORE6,
    D4_DIR,
    align_and_simulate_joint,
    boot_paths,
    load4h,
    load_funding,
    run_crypto,
    summarize_daily_curve,
)

# ── 全量 102 只美股/ETF 静态 GICS 8 大行业映射（与 bot/tools/universe_screener.py 100% 一致，零前瞻）─
SECTOR_MAP: Dict[str, str] = {
    # 半导体与AI算力
    "NVDAUSDT": "半导体与AI算力", "AVGOUSDT": "半导体与AI算力", "TSMUSDT": "半导体与AI算力",
    "AMDUSDT": "半导体与AI算力", "QCOMUSDT": "半导体与AI算力", "INTCUSDT": "半导体与AI算力",
    "ARMUSDT": "半导体与AI算力", "MUUSDT": "半导体与AI算力", "MRVLUSDT": "半导体与AI算力",
    "DELLUSDT": "半导体与AI算力", "AMATUSDT": "半导体与AI算力", "KLACUSDT": "半导体与AI算力",
    "LRCXUSDT": "半导体与AI算力", "TXNUSDT": "半导体与AI算力", "CSCOUSDT": "半导体与AI算力",
    "HPQUSDT": "半导体与AI算力", "NOKUSDT": "半导体与AI算力", "XRXUSDT": "半导体与AI算力",
    # 大型科技与云计算
    "AAPLUSDT": "大型科技与云计算", "MSFTUSDT": "大型科技与云计算", "AMZNUSDT": "大型科技与云计算",
    "GOOGLUSDT": "大型科技与云计算", "METAUSDT": "大型科技与云计算", "ORCLUSDT": "大型科技与云计算",
    "IBM_USDT": "大型科技与云计算",
    # 软件与网络安全
    "PLTRUSDT": "软件与网络安全", "ADBEUSDT": "软件与网络安全", "DOCUUSDT": "软件与网络安全",
    "ZM_USDT": "软件与网络安全", "U_USDT": "软件与网络安全", "SNAPUSDT": "通信与媒体",
    # 消费与零售
    "TSLAUSDT": "消费与零售", "BABAUSDT": "消费与零售", "WMTUSDT": "消费与零售",
    "COSTUSDT": "消费与零售", "NKEUSDT": "消费与零售", "HD_USDT": "消费与零售",
    "LOWUSDT": "消费与零售", "MCDUSDT": "消费与零售", "SBUXUSDT": "消费与零售",
    "KO_USDT": "消费与零售", "PEPUSDT": "消费与零售", "PG_USDT": "消费与零售",
    "F_USDT": "消费与零售", "BYNDUSDT": "消费与零售", "CHWYUSDT": "消费与零售",
    "ETSYUSDT": "消费与零售", "LCIDUSDT": "消费与零售", "NIOUSDT": "消费与零售",
    "PTONUSDT": "消费与零售", "RIVNUSDT": "消费与零售",
    # 通信与媒体
    "NFLXUSDT": "通信与媒体", "DISUSDT": "通信与媒体", "T_USDT": "通信与媒体",
    "VZ_USDT": "通信与媒体",
    # 医药与医疗
    "LLYUSDT": "医药与医疗", "MRNAUSDT": "医药与医疗", "UNHUSDT": "医药与医疗",
    "JNJUSDT": "医药与医疗", "ABBVUSDT": "医药与医疗", "MRKUSDT": "医药与医疗",
    "PFEUSDT": "医药与医疗", "GILDUSDT": "医药与医疗", "DHRUSDT": "医药与医疗",
    "MDTUSDT": "医药与医疗", "TMOUSDT": "医药与医疗", "TDOCUSDT": "医药与医疗",
    # 金融与投行
    "JPMUSDT": "金融与投行", "GSUSDT": "金融与投行", "BRKBUSDT": "金融与投行",
    "V_USDT": "金融与投行", "MA_USDT": "金融与投行", "COINUSDT": "金融与投行",
    "HOODUSDT": "金融与投行", "BACUSDT": "金融与投行", "WFCUSDT": "金融与投行",
    "C_USDT": "金融与投行", "AXPUSDT": "金融与投行", "BLKUSDT": "金融与投行",
    "AIGUSDT": "金融与投行", "PYPLUSDT": "金融与投行", "XYZUSDT": "金融与投行",
    # 工业与能源电力
    "XOMUSDT": "工业与能源电力", "CATUSDT": "工业与能源电力", "CVXUSDT": "工业与能源电力",
    "COPUSDT": "工业与能源电力", "SLBUSDT": "工业与能源电力", "BA_USDT": "工业与能源电力",
    "RTXUSDT": "工业与能源电力", "GE_USDT": "工业与能源电力", "HONUSDT": "工业与能源电力",
    "DE_USDT": "工业与能源电力", "MMMUSDT": "工业与能源电力", "UNPUSDT": "工业与能源电力",
    "UPSUSDT": "工业与能源电力",
    # 正向指数ETF
    "QQQUSDT": "正向指数ETF", "SPYUSDT": "正向指数ETF", "IWMUSDT": "正向指数ETF",
    "SMHUSDT": "正向指数ETF", "SOXLUSDT": "正向指数ETF", "TQQQUSDT": "正向指数ETF",
}


@dataclass
class UsExpCfg:
    code: str
    group: str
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
    # U1: 行业槽位与集中度风控
    max_per_sector: int = 99
    sector_scales: Tuple[float, float, float] = (1.0, 1.0, 1.0)
    # U2: 宏观护盾平滑与防抖
    macro_mode: str = "BASE"  # BASE | HYST_2D | HYST_3D | HYST_UP2_DN1 | HYST_UP1_DN2 | SMOOTH_75 | SMOOTH_70_35 | SMOOTH_80_40 | FAST_RECOVER | BREADTH_BOOST | BREADTH_GUARD
    vix_thr: float = 28.0
    # U3: D1 初始收盘止损 + 盘中灾难硬底线
    d1_close_init: bool = False
    d1_cat_atr: float = 3.5
    d1_extra_gap_slip: float = 0.0  # 收盘破位次日开盘额外跳空滑点压测
    # U4: 槽位数高原与仓位倾斜
    max_slots_a: int = 4
    tilt_mode: str = "NONE"  # NONE | RS_MILD | RS_STRONG | RS_CUSTOM | ER63_MILD
    rs_hi_thr: float = 0.30
    rs_lo_thr: float = 0.10
    rs_hi_risk: float = 0.0175
    rs_mid_risk: float = 0.0150
    rs_lo_risk: float = 0.0120
    be_r: float = 0.0  # 跨市场验证: 浮盈达此R收盘移保本(+0.1R)


def compute_er63_map(pool: List[Any]) -> Dict[str, List[float]]:
    """严格因果 63 日考夫曼效率比 ER63 = |C[i] - C[i-63]| / sum(|C[k]-C[k-1]|)。"""
    out: Dict[str, List[float]] = {}
    for us in pool:
        c = us.close
        n = len(c)
        er = [math.nan] * n
        diffs = [abs(c[i] - c[i - 1]) if i > 0 else 0.0 for i in range(n)]
        psum = [0.0] * n
        acc = 0.0
        for i in range(n):
            acc += diffs[i]
            psum[i] = acc
            if i >= 63:
                path = psum[i] - psum[i - 63]
                if path > 1e-12:
                    er[i] = abs(c[i] - c[i - 63]) / path
        out[us.symbol] = er
    return out


def compute_pool_breadth(pool: List[Any], qqq: Any) -> Tuple[Dict[str, float], Dict[str, float]]:
    """严格因果计算每日收盘池内正股站上 EMA200 与 EMA50 比例（零外部数据）。"""
    stocks = [s for s in pool if s.cat != "etf_pos" and s.symbol != "QQQUSDT"]
    b200: Dict[str, float] = {}
    b50: Dict[str, float] = {}
    for b in qqq.bars:
        ds = b["date"]
        n200 = ok200 = n50 = ok50 = 0
        for s in stocks:
            si = s.by_date.get(ds)
            if si is None:
                continue
            if not math.isnan(s.ema200[si]):
                n200 += 1
                if s.close[si] > s.ema200[si]:
                    ok200 += 1
            if not math.isnan(s.ema50[si]):
                n50 += 1
                if s.close[si] > s.ema50[si]:
                    ok50 += 1
        b200[ds] = (ok200 / n200) if n200 >= 5 else math.nan
        b50[ds] = (ok50 / n50) if n50 >= 5 else math.nan
    return b200, b50


def build_macro_schedule(
    qqq: Any,
    vix: Any,
    macro_mode: str,
    vix_thr: float,
    breadth200: Dict[str, float],
    breadth50: Dict[str, float],
) -> Tuple[Dict[str, int], Dict[str, float]]:
    """构建严格因果的每日收盘 (regime, qqq_target_frac) 映射（次日开盘生效）。"""
    e50 = qqq.ema50
    e200 = qqq.ema200
    vmap = vix.by_date

    raw_reg: List[int] = []
    raw_sh: List[float] = []
    dates: List[str] = []

    for i, b in enumerate(qqq.bars):
        ds = b["date"]
        dates.append(ds)
        if math.isnan(e50[i]) or math.isnan(e200[i]):
            raw_reg.append(2)
            raw_sh.append(1.0)
            continue
        vi = vmap.get(ds)
        vix_high = (vi is not None) and (vix.close[vi] >= vix_thr)
        qc = b["close"]

        if qc < e200[i] and e50[i] < e200[i]:
            if macro_mode == "FAST_RECOVER" and qc > e50[i]:
                r, sh = 1, 0.50
            else:
                r, sh = -1, 0.0
        elif qc > e50[i] and e50[i] > e200[i] and not vix_high:
            r, sh = 2, 1.0
        else:
            r, sh = 1, 0.50
            if macro_mode == "SMOOTH_75":
                if qc > e200[i]:
                    sh = 0.75
            elif macro_mode == "SMOOTH_70_35":
                sh = 0.70 if qc > e200[i] else 0.35
            elif macro_mode == "SMOOTH_80_40":
                sh = 0.80 if qc > e200[i] else 0.40

        if macro_mode == "BREADTH_BOOST" and r == 1:
            b2 = breadth200.get(ds, math.nan)
            if not math.isnan(b2) and b2 >= 0.60:
                sh = 0.75
        elif macro_mode == "BREADTH_GUARD" and r == 2:
            b5 = breadth50.get(ds, math.nan)
            if not math.isnan(b5) and b5 < 0.40:
                sh = 0.75

        raw_reg.append(r)
        raw_sh.append(sh)

    # 迟滞防抖状态机（完全因果：仅依赖 <= i 日的已收盘原始状态）
    if macro_mode in ("HYST_2D", "HYST_3D", "HYST_UP2_DN1", "HYST_UP1_DN2"):
        up_need = 3 if macro_mode == "HYST_3D" else (2 if macro_mode in ("HYST_2D", "HYST_UP2_DN1") else 1)
        dn_need = 3 if macro_mode == "HYST_3D" else (2 if macro_mode in ("HYST_2D", "HYST_UP1_DN2") else 1)
        cur_r = raw_reg[0]
        cur_sh = raw_sh[0]
        pend_r = cur_r
        pend_cnt = 0
        out_reg: Dict[str, int] = {}
        out_sh: Dict[str, float] = {}
        for i, ds in enumerate(dates):
            rr = raw_reg[i]
            if rr == cur_r:
                pend_r = cur_r
                pend_cnt = 0
            else:
                if rr == pend_r:
                    pend_cnt += 1
                else:
                    pend_r = rr
                    pend_cnt = 1
                need = up_need if rr > cur_r else dn_need
                if pend_cnt >= need:
                    cur_r = rr
                    cur_sh = 1.0 if cur_r == 2 else (0.5 if cur_r == 1 else 0.0)
                    pend_cnt = 0
            out_reg[ds] = cur_r
            out_sh[ds] = cur_sh
        return out_reg, out_sh

    return {d: r for d, r in zip(dates, raw_reg)}, {d: s for d, s in zip(dates, raw_sh)}


def run_us_exp(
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
    """零未来函数美股核卫实验引擎（严格对齐 ef3b079 主引擎）。"""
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
    eq_series: List[float] = []
    idle_cash_series: List[float] = []
    lookahead_violations = 0
    cur_consec_losses = 0
    max_consec_losses = 0
    core_rebal_cnt = 0
    blocked_by_sector = 0
    sum_entry_risk_pct = 0.0
    entry_cnt = 0

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        prev_ds = dates[di - 1] if di > 0 else None
        sh_frac = sh_map.get(prev_ds, 1.0) if prev_ds is not None else 1.0

        # 1) 执行前日收盘触发的待平仓（含 D1 初始收盘止损次日开盘离场）
        for sym in [s for s, p in active.items() if p["pending_exit"]]:
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None:
                continue
            if si <= active[sym]["entry_i"]:
                lookahead_violations += 1
            extra_slip = cfg.d1_extra_gap_slip if active[sym].get("exit_reason") == "D1_CLOSE_SL" else 0.0
            ex = us.bars[si]["open"] * (1.0 - cfg.slip_side - extra_slip)
            q_ = active[sym]["qty"]
            pnl = q_ * ex * (1.0 - cfg.fee_side) - q_ * active[sym]["entry"] * (1.0 + cfg.fee_side)
            pnl_by_sym[sym] = pnl_by_sym.get(sym, 0.0) + pnl
            if pnl > 0:
                wins += 1
                gross_win += pnl
                cur_consec_losses = 0
            else:
                gross_loss += abs(pnl)
                cur_consec_losses += 1
                max_consec_losses = max(max_consec_losses, cur_consec_losses)
            cash += q_ * ex * (1.0 - cfg.fee_side)
            del active[sym]
            trades += 1

        # 2) 深熊护盾清零 QQQ 或熔断联动清零 QQQ
        if (sh_frac <= 0.0 or latched) and core_qty > 0.0:
            cash += core_qty * qb["open"] * (1.0 - cfg.slip_side) * (1.0 - cfg.fee_side)
            core_qty = 0.0
            core_rebal_cnt += 1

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

        # 4) 卫星开仓（严格次日开盘成交）
        if pending and (not latched):
            pending.sort(key=lambda x: -x["rs"])
            cntA = sum(1 for p in active.values() if p["eng"] == "A")
            for c in pending:
                if c["symbol"] in active or cntA >= cfg.max_slots_a:
                    continue
                sec = SECTOR_MAP[c["symbol"]]
                sec_cnt = sum(1 for p in active.values() if SECTOR_MAP[p["symbol"]] == sec)
                if sec_cnt >= cfg.max_per_sector:
                    blocked_by_sector += 1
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

                sec_scale = cfg.sector_scales[min(sec_cnt, 2)]
                tilt_scale = 1.0
                if cfg.tilt_mode == "RS_MILD":
                    tilt_scale = (1.75 / 1.50) if c["rs"] >= 0.30 else ((1.20 / 1.50) if c["rs"] < 0.10 else 1.0)
                elif cfg.tilt_mode == "RS_STRONG":
                    tilt_scale = (2.00 / 1.50) if c["rs"] >= 0.30 else ((1.00 / 1.50) if c["rs"] < 0.10 else 1.0)
                elif cfg.tilt_mode == "RS_CUSTOM":
                    r_t = cfg.rs_hi_risk if c["rs"] >= cfg.rs_hi_thr else (cfg.rs_lo_risk if c["rs"] < cfg.rs_lo_thr else cfg.rs_mid_risk)
                    tilt_scale = r_t / cfg.risk_pct
                elif cfg.tilt_mode == "ER63_MILD":
                    er_v = c.get("er63", math.nan)
                    if not math.isnan(er_v):
                        tilt_scale = (1.75 / 1.50) if er_v >= 0.35 else ((1.20 / 1.50) if er_v < 0.20 else 1.0)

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
                cat_sl = ent - cfg.d1_cat_atr * c["atr"]
                active[c["symbol"]] = {
                    "symbol": c["symbol"], "eng": c["eng"], "qty": qty, "entry": ent,
                    "init_dist": sd, "cur_sl": c["sl"], "cat_sl": cat_sl,
                    "peak": ent, "entry_i": si, "hold": 0, "pending_exit": False,
                    "exit_reason": "",
                }
                sat_not += final
                cntA += 1
                sum_entry_risk_pct += cfg.risk_pct * sec_scale * tilt_scale * 100.0
                entry_cnt += 1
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
                        core_rebal_cnt += 1
                elif core_qty > 0.0:
                    sell = min(-diff, cur_q)
                    sq = min(core_qty, sell / qb["open"])
                    if sq > 0.0:
                        cash += sq * qb["open"] * (1.0 - cfg.slip_side) * (1.0 - cfg.fee_side)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0
                        core_rebal_cnt += 1

        # 6) 盘中止损（普通模式全程盘中硬止损；D1_CLOSE_INIT 模式未锁盈时仅触发 3.5ATR 硬底线，锁盈后恢复盘中追踪）
        closed: List[str] = []
        for sym, p in active.items():
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None or si <= p["entry_i"]:
                continue
            b = us.bars[si]
            profit_locked = p["cur_sl"] >= p["entry"]
            if (not cfg.d1_close_init) or profit_locked:
                trig_sl = p["cur_sl"]
            else:
                trig_sl = p["cat_sl"]
            if b["low"] <= trig_sl:
                ex = (min(b["open"], trig_sl) if b["open"] <= trig_sl else trig_sl) * (1.0 - cfg.slip_side)
                pnl = p["qty"] * ex * (1.0 - cfg.fee_side) - p["qty"] * p["entry"] * (1.0 + cfg.fee_side)
                pnl_by_sym[sym] = pnl_by_sym.get(sym, 0.0) + pnl
                if pnl > 0:
                    wins += 1
                    gross_win += pnl
                    cur_consec_losses = 0
                else:
                    gross_loss += abs(pnl)
                    cur_consec_losses += 1
                    max_consec_losses = max(max_consec_losses, cur_consec_losses)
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

        # 8) 收盘后追踪移损 / D1 收盘止损确认 / 信号扫描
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
                    # D1 初始收盘确认：未锁盈且收盘 <= cur_sl -> 次日开盘离场
                    if cfg.d1_close_init and (p["cur_sl"] < p["entry"]) and b["close"] <= p["cur_sl"]:
                        p["pending_exit"] = True
                        p["exit_reason"] = "D1_CLOSE_SL"
                        continue
                    if not math.isnan(us.atr14[si]):
                        if b["high"] > p["peak"]:
                            p["peak"] = b["high"]
                        nsl = p["peak"] - 3.5 * us.atr14[si]
                        if cfg.be_r > 0 and (p["peak"] - p["entry"]) >= cfg.be_r * p["init_dist"]:
                            be_px = p["entry"] + 0.10 * p["init_dist"]
                            if be_px > nsl:
                                nsl = be_px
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

            sigA = (
                (not is_etf) and (reg >= 1) and reg1_ok and vol_ok
                and b["close"] > us.ema100[si] and b["close"] > b["open"]
                and rs_ok and b["close"] > us.hh40[si]
            )
            if sigA:
                er_v = er63_map[us.symbol][si]
                pending.append({
                    "symbol": us.symbol, "eng": "A", "sl": b["close"] - 2.0 * us.atr14[si],
                    "atr": us.atr14[si], "rs": rs_val, "er63": er_v, "sig_si": si, "sig_ds": ds,
                })
                last_sig[us.symbol] = di

    n_days = max(1, len(dates))
    summary = summarize_daily_curve(dates, eq_series, bars_per_year=252.0)
    summary.update({
        "code": cfg.code,
        "group": cfg.group,
        "label": cfg.label,
        "trades": trades,
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "profit_factor": round(gross_win / max(gross_loss, 1e-9), 2),
        "trips": trips,
        "max_consec_losses": max_consec_losses,
        "core_rebal_cnt": core_rebal_cnt,
        "blocked_by_sector": blocked_by_sector,
        "avg_entry_risk_pct": round(sum_entry_risk_pct / max(1, entry_cnt), 3),
        "avg_qqq_pct": round(sum_qqq_pct / n_days, 1),
        "avg_sat_pct": round(sum_sat_pct / n_days, 1),
        "avg_idle_cash_pct": round(sum_idle_pct / n_days, 1),
        "lookahead_violations": lookahead_violations,
        "_dates": dates,
        "_eq": eq_series,
        "_idle_frac": idle_cash_series,
    })
    return summary


def composite_delta_score(cand: Dict[str, Any], base: Dict[str, Any]) -> float:
    """按用户 65% 稳健提效 + 35% 收益扩张权重计算相对基准的综合改进分。"""
    d_calmar = (cand["calmar"] - base["calmar"]) / max(base["calmar"], 0.01)
    d_sharpe = (cand["sharpe"] - base["sharpe"]) / max(base["sharpe"], 0.01)
    d_dd = (base["maxdd_pct"] - cand["maxdd_pct"]) / max(base["maxdd_pct"], 0.01)
    d_uw = (base["maxuw_months"] - cand["maxuw_months"]) / max(base["maxuw_months"], 0.1)
    d_cagr = (cand["cagr_pct"] - base["cagr_pct"]) / max(base["cagr_pct"], 0.01)
    stability = 0.35 * d_calmar + 0.25 * d_sharpe + 0.25 * d_dd + 0.15 * d_uw
    return round((0.65 * stability + 0.35 * d_cagr) * 100.0, 2)


def main() -> None:
    syms, tags, _ = ue.load_all()
    unmapped = [s for s in syms if s != "VIX" and s not in SECTOR_MAP]
    assert not unmapped, f"Unmapped symbols: {unmapped}"

    qqq = syms["QQQUSDT"]
    spy = syms["SPYUSDT"]
    vix = syms["VIX"]
    spy63 = ue.spy_r63_map(spy)

    main34 = [s for s in syms.values() if "main34" in tags[s.symbol]]
    hyb27 = [s for s in syms.values() if ("main34" in tags[s.symbol] or "legacy2000" in tags[s.symbol])]
    crash53 = [s for s in syms.values() if ("main34" in tags[s.symbol] or "crashed19" in tags[s.symbol])]
    indep34 = [s for s in syms.values() if "indep34" in tags[s.symbol]]

    all_pool_syms = list({s.symbol: s for s in (main34 + hyb27 + crash53 + indep34)}.values())
    er63_map = compute_er63_map(all_pool_syms)

    # 预计算不同池的因果市场宽度
    breadth_cache: Dict[str, Tuple[Dict[str, float], Dict[str, float]]] = {
        "MAIN34": compute_pool_breadth(main34, qqq),
        "HYB27": compute_pool_breadth(hyb27, qqq),
        "CRASH53": compute_pool_breadth(crash53, qqq),
        "INDEP34": compute_pool_breadth(indep34, qqq),
    }
    macro_cache: Dict[Tuple[str, str, float], Tuple[Dict[str, int], Dict[str, float]]] = {}

    def get_macro(pool_key: str, mode: str, vix_thr: float) -> Tuple[Dict[str, int], Dict[str, float]]:
        k = (pool_key if mode.startswith("BREADTH") else "ANY", mode, vix_thr)
        if k not in macro_cache:
            b2, b5 = breadth_cache[pool_key]
            macro_cache[k] = build_macro_schedule(qqq, vix, mode, vix_thr, b2, b5)
        return macro_cache[k]

    # ── 1. 定义全部单变量实验清单（U1 + U2 + U3 + U4）───────────────────────────
    experiments: List[UsExpCfg] = [
        UsExpCfg("V0_BASE", "基准", "现网 ef3b079 (B 1.5% · A4/B0/C0 · H1_US)"),
        # U1: 行业槽位上限与集中度风控
        UsExpCfg("U1_SECCAP_1", "U1行业风控", "单行业最多占 1 槽", max_per_sector=1),
        UsExpCfg("U1_SECCAP_2", "U1行业风控", "单行业最多占 2 槽 (防半导体扎堆)", max_per_sector=2),
        UsExpCfg("U1_SECCAP_3", "U1行业风控", "单行业最多占 3 槽", max_per_sector=3),
        UsExpCfg("U1_SECSCALE_75", "U1行业风控", "同行业第2/3+槽风险折减 0.75×/0.50×", sector_scales=(1.0, 0.75, 0.50)),
        UsExpCfg("U1_SECSCALE_80", "U1行业风控", "同行业第2/3+槽风险折减 0.80×/0.60×", sector_scales=(1.0, 0.80, 0.60)),
        # U2: 宏观三态护盾平滑与迟滞防抖
        UsExpCfg("U2_HYST_2D", "U2宏观护盾", "宏观状态切换双向 2 日确认防抖", macro_mode="HYST_2D"),
        UsExpCfg("U2_HYST_3D", "U2宏观护盾", "宏观状态切换双向 3 日确认防抖", macro_mode="HYST_3D"),
        UsExpCfg("U2_HYST_UP2_DN1", "U2宏观护盾", "宏观快逃慢进 (降级1日/升级2日确认)", macro_mode="HYST_UP2_DN1"),
        UsExpCfg("U2_HYST_UP1_DN2", "U2宏观护盾", "宏观防误切 (降级2日确认/升级1日)", macro_mode="HYST_UP1_DN2"),
        UsExpCfg("U2_SMOOTH_75", "U2宏观护盾", "四态平滑: 站上EMA200早警给75% QQQ", macro_mode="SMOOTH_75"),
        UsExpCfg("U2_SMOOTH_70_35", "U2宏观护盾", "四态平滑阶梯: 100%/70%/35%/0%", macro_mode="SMOOTH_70_35"),
        UsExpCfg("U2_SMOOTH_80_40", "U2宏观护盾", "四态平滑阶梯: 100%/80%/40%/0%", macro_mode="SMOOTH_80_40"),
        UsExpCfg("U2_FAST_RECOVER", "U2宏观护盾", "熊市早修复: QQQ站回EMA50即恢复50%", macro_mode="FAST_RECOVER"),
        UsExpCfg("U2_VIX_25", "U2宏观护盾", "VIX早警阈值高原: 25", vix_thr=25.0),
        UsExpCfg("U2_VIX_30", "U2宏观护盾", "VIX早警阈值高原: 30", vix_thr=30.0),
        UsExpCfg("U2_VIX_32", "U2宏观护盾", "VIX早警阈值高原: 32", vix_thr=32.0),
        UsExpCfg("U2_VIX_35", "U2宏观护盾", "VIX早警阈值高原: 35", vix_thr=35.0),
        UsExpCfg("U2_BREADTH_BOOST", "U2宏观护盾", "池内宽度助力: 早警且>=60%在EMA200上给75%", macro_mode="BREADTH_BOOST"),
        UsExpCfg("U2_BREADTH_GUARD", "U2宏观护盾", "池内宽度预警: 强牛但<40%在EMA50上降75%", macro_mode="BREADTH_GUARD"),
        # U3: D1 初始收盘止损 + 盘中灾难底线组合级终审
        UsExpCfg("U3_D1_CAT30", "U3收盘止损", "初始收盘止损(锁盈后盘中) + 3.0×ATR底线", d1_close_init=True, d1_cat_atr=3.0),
        UsExpCfg("U3_D1_CAT35", "U3收盘止损", "初始收盘止损(锁盈后盘中) + 3.5×ATR底线", d1_close_init=True, d1_cat_atr=3.5),
        UsExpCfg("U3_D1_CAT40", "U3收盘止损", "初始收盘止损(锁盈后盘中) + 4.0×ATR底线", d1_close_init=True, d1_cat_atr=4.0),
        UsExpCfg("U3_D1_CAT35_GAP15", "U3收盘止损", "D1_CAT35 + 次日开盘额外15bp跳空压测", d1_close_init=True, d1_cat_atr=3.5, d1_extra_gap_slip=0.0015),
        UsExpCfg("U3_D1_CAT35_GAP30", "U3收盘止损", "D1_CAT35 + 次日开盘额外30bp跳空压测", d1_close_init=True, d1_cat_atr=3.5, d1_extra_gap_slip=0.0030),
        # U4: 卫星槽位数高原与仓位倾斜 + 跨市场保本检验
        UsExpCfg("U4_SLOTS_3", "U4槽位仓位", "卫星最大槽位高原: 3 槽", max_slots_a=3),
        UsExpCfg("U4_SLOTS_5", "U4槽位仓位", "卫星最大槽位高原: 5 槽", max_slots_a=5),
        UsExpCfg("U4_SLOTS_6", "U4槽位仓位", "卫星最大槽位高原: 6 槽", max_slots_a=6),
        UsExpCfg("U4_RS_TILT_MILD", "U4槽位仓位", "RS63温和倾斜 (1.75%/1.50%/1.20%)", tilt_mode="RS_MILD"),
        UsExpCfg("U4_RS_TILT_STRONG", "U4槽位仓位", "RS63强倾斜 (2.00%/1.50%/1.00%)", tilt_mode="RS_STRONG"),
        UsExpCfg("U4_ER63_TILT", "U4槽位仓位", "趋势平滑度ER63温和倾斜 (1.75%/1.50%/1.20%)", tilt_mode="ER63_MILD"),
        UsExpCfg("U4_BE_150", "U4槽位仓位", "跨市场检验: 美股A浮盈1.50R移保本(+0.1R)", be_r=1.50),
        UsExpCfg("U4_BE_200", "U4槽位仓位", "跨市场检验: 美股A浮盈2.00R移保本(+0.1R)", be_r=2.00),
    ]

    def run_all_6_views(cfg: UsExpCfg) -> Dict[str, Any]:
        reg_m, sh_m = get_macro("MAIN34", cfg.macro_mode, cfg.vix_thr)
        reg_h, sh_h = get_macro("HYB27", cfg.macro_mode, cfg.vix_thr)
        reg_c, sh_c = get_macro("CRASH53", cfg.macro_mode, cfg.vix_thr)
        reg_i, sh_i = get_macro("INDEP34", cfg.macro_mode, cfg.vix_thr)

        cfg_st = UsExpCfg(**{**cfg.__dict__, "fee_side": 0.0010, "slip_side": 0.0020})
        views = {
            "m10": run_us_exp(main34, qqq, reg_m, sh_m, spy63, er63_map, cfg, "2017-01-01", "2026-12-31"),
            "st10": run_us_exp(main34, qqq, reg_m, sh_m, spy63, er63_map, cfg_st, "2017-01-01", "2026-12-31"),
            "h27": run_us_exp(hyb27, qqq, reg_h, sh_h, spy63, er63_map, cfg, "2000-01-01", "2026-12-31"),
            "oos": run_us_exp(hyb27, qqq, reg_h, sh_h, spy63, er63_map, cfg, "2000-01-01", "2016-12-31"),
            "ind10": run_us_exp(indep34, qqq, reg_i, sh_i, spy63, er63_map, cfg, "2017-01-01", "2026-12-31"),
            "cr53": run_us_exp(crash53, qqq, reg_c, sh_c, spy63, er63_map, cfg, "2017-01-01", "2026-12-31"),
        }
        for k, v in views.items():
            assert v["lookahead_violations"] == 0, f"Lookahead in {cfg.code}:{k}"
        return views

    results: Dict[str, Dict[str, Any]] = {}
    for cfg in experiments:
        v = run_all_6_views(cfg)
        results[cfg.code] = {"cfg": cfg.__dict__, **v}

    # ── 2. 精确基准复现断言（对齐 ef3b079 主报告）──────────────────────────────
    master = json.loads((ROOT / "backtest" / "results_deployed_ef3b079_master.json").read_text(encoding="utf-8"))
    ref10 = master["us"]["US_DEPLOYED_10Y"]
    ref27 = master["us"]["US_DEPLOYED_27Y"]
    b10 = results["V0_BASE"]["m10"]
    b27 = results["V0_BASE"]["h27"]
    assert abs(b10["ret_pct"] - ref10["ret_pct"]) < 0.05, f"US10Y drift: {b10['ret_pct']} vs {ref10['ret_pct']}"
    assert b10["trades"] == ref10["trades"], f"US10Y trades drift: {b10['trades']} vs {ref10['trades']}"
    assert abs(b27["ret_pct"] - ref27["ret_pct"]) < 0.05, f"US27Y drift: {b27['ret_pct']} vs {ref27['ret_pct']}"
    assert b27["trades"] == ref27["trades"], f"US27Y trades drift: {b27['trades']} vs {ref27['trades']}"

    # ── 3. 计算综合目标分与严格跨周期门禁 ─────────────────────────────────────
    base = results["V0_BASE"]
    for code, entry in results.items():
        entry["sc_m10"] = composite_delta_score(entry["m10"], base["m10"])
        entry["sc_st10"] = composite_delta_score(entry["st10"], base["st10"])
        entry["sc_h27"] = composite_delta_score(entry["h27"], base["h27"])
        entry["sc_oos"] = composite_delta_score(entry["oos"], base["oos"])
        entry["sc_ind10"] = composite_delta_score(entry["ind10"], base["ind10"])
        entry["sc_cr53"] = composite_delta_score(entry["cr53"], base["cr53"])
        entry["pass_oos_indep"] = (
            entry["oos"]["calmar"] >= base["oos"]["calmar"] * 0.95
            and entry["oos"]["sharpe"] >= base["oos"]["sharpe"] * 0.95
            and entry["ind10"]["calmar"] >= base["ind10"]["calmar"] * 0.95
            and entry["cr53"]["calmar"] >= base["cr53"]["calmar"] * 0.95
        )
        entry["pass_stress"] = entry["sc_st10"] >= -0.5

    # ── 4. 筛选各方向优胜项并构造干净交叉组合 ─────────────────────────────────
    def best_in(grp: str) -> Optional[str]:
        cands = [
            (k, v) for k, v in results.items()
            if v["cfg"]["group"] == grp
            and "GAP" not in k
            and v["pass_oos_indep"]
            and (0.4 * v["sc_m10"] + 0.3 * v["sc_h27"] + 0.3 * v["sc_oos"] > 0.0)
        ]
        cands.sort(key=lambda kv: -(0.35 * kv[1]["sc_m10"] + 0.25 * kv[1]["sc_h27"] + 0.20 * kv[1]["sc_oos"] + 0.20 * kv[1]["sc_ind10"]))
        return cands[0][0] if cands else None

    b_u1 = best_in("U1行业风控")
    b_u2 = best_in("U2宏观护盾")
    b_u3 = best_in("U3收盘止损")
    b_u4 = best_in("U4槽位仓位")

    def merge_us_cfgs(code: str, label: str, src_codes: List[str]) -> UsExpCfg:
        base_d = UsExpCfg(code, "组合交叉", label).__dict__
        default_d = UsExpCfg("X", "X", "X").__dict__
        for sc in src_codes:
            sd = results[sc]["cfg"]
            for k, v in sd.items():
                if k in ("code", "group", "label"):
                    continue
                if v != default_d[k]:
                    base_d[k] = v
        return UsExpCfg(**base_d)

    winners = [c for c in (b_u1, b_u2, b_u3, b_u4) if c]
    combo_cfgs: List[UsExpCfg] = []
    if b_u1 and b_u2:
        combo_cfgs.append(merge_us_cfgs("COMBO_U1_U2", f"交叉组合: {b_u1} + {b_u2}", [b_u1, b_u2]))
    if b_u2 and b_u4:
        combo_cfgs.append(merge_us_cfgs("COMBO_U2_U4", f"交叉组合: {b_u2} + {b_u4}", [b_u2, b_u4]))
    if b_u1 and b_u4:
        combo_cfgs.append(merge_us_cfgs("COMBO_U1_U4", f"交叉组合: {b_u1} + {b_u4}", [b_u1, b_u4]))
    if len(winners) >= 2:
        combo_cfgs.append(merge_us_cfgs("COMBO_ALL_WIN", "全优组合: " + " + ".join(winners), winners))
    # 若不含 U3，再单测不含 U3 的纯盘中止损优胜组合（方便比较是否引入 D1 收盘止损）
    non_u3 = [c for c in (b_u1, b_u2, b_u4) if c]
    if b_u3 and len(non_u3) >= 2:
        combo_cfgs.append(merge_us_cfgs("COMBO_NO_U3", "纯盘中止损优胜组合: " + " + ".join(non_u3), non_u3))

    for cfg in combo_cfgs:
        v = run_all_6_views(cfg)
        entry = {"cfg": cfg.__dict__, **v}
        entry["sc_m10"] = composite_delta_score(entry["m10"], base["m10"])
        entry["sc_st10"] = composite_delta_score(entry["st10"], base["st10"])
        entry["sc_h27"] = composite_delta_score(entry["h27"], base["h27"])
        entry["sc_oos"] = composite_delta_score(entry["oos"], base["oos"])
        entry["sc_ind10"] = composite_delta_score(entry["ind10"], base["ind10"])
        entry["sc_cr53"] = composite_delta_score(entry["cr53"], base["cr53"])
        entry["pass_oos_indep"] = (
            entry["oos"]["calmar"] >= base["oos"]["calmar"] * 0.95
            and entry["oos"]["sharpe"] >= base["oos"]["sharpe"] * 0.95
            and entry["ind10"]["calmar"] >= base["ind10"]["calmar"] * 0.95
            and entry["cr53"]["calmar"] >= base["cr53"]["calmar"] * 0.95
        )
        entry["pass_stress"] = entry["sc_st10"] >= -0.5
        results[cfg.code] = entry

    # ── 5. 65/35 + H5b 联合组合影响检验（验证 U3 及各方向优胜项对双线联合的真实净增）─
    bars_main = {s: load4h(D4_DIR / f"crypto_{s}_4h.csv") for s in CORE6}
    fund_main = {s: load_funding(s) for s in CORE6}
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    cr_base = run_crypto(bars_main, fund_main, ms_2021, ms_2027, "现网加密基准", risk_pct=0.0143, sl_slip=0.0020, dd_throttle=True)

    joint_targets = list(dict.fromkeys(
        ["V0_BASE", "U1_SECCAP_2", "U2_SMOOTH_75", "U2_HYST_2D", "U2_FAST_RECOVER", "U3_D1_CAT35", "U3_D1_CAT35_GAP15"]
        + winners
        + [c.code for c in combo_cfgs]
    ))
    joint_5y_check: Dict[str, Any] = {}
    for code in joint_targets:
        um = results[code]["m10"]
        j = align_and_simulate_joint(
            um["_dates"], um["_eq"], um["_idle_frac"],
            cr_base["_dates"], cr_base["_eq"], cr_base["_free_frac"],
            "2021-01-01", rebalance_mode="H5B", add_yield=False,
        )
        joint_5y_check[code] = {k: v for k, v in j.items() if not k.startswith("_")}

    # ── 6. 2,000 次动态块抽样（10Y & 27Y，与 ef3b079 同口径 NO_H1 -> dyn H1_US）──
    boot_targets = list(dict.fromkeys(["V0_BASE"] + winners + ["U3_D1_CAT35"] + [c.code for c in combo_cfgs]))
    boot_results: Dict[str, Any] = {}
    for code in boot_targets:
        cfg_noh1 = UsExpCfg(**{**results[code]["cfg"], "dd_throttle": False})
        reg_m, sh_m = get_macro("MAIN34", cfg_noh1.macro_mode, cfg_noh1.vix_thr)
        reg_h, sh_h = get_macro("HYB27", cfg_noh1.macro_mode, cfg_noh1.vix_thr)
        r10 = run_us_exp(main34, qqq, reg_m, sh_m, spy63, er63_map, cfg_noh1, "2017-01-01", "2026-12-31")
        r27 = run_us_exp(hyb27, qqq, reg_h, sh_h, spy63, er63_map, cfg_noh1, "2000-01-01", "2026-12-31")
        b10_p = boot_paths(r10["_eq"], 30, 1260, 252.0, runs=2000, seed=20261210, dyn_throttle=(0.15, 0.22, 0.65, 0.35))
        b27_p = boot_paths(r27["_eq"], 30, 1260, 252.0, runs=2000, seed=20261210, dyn_throttle=(0.15, 0.22, 0.65, 0.35))
        b10_p["med_calmar"] = round(b10_p["med_cagr"] / max(b10_p["p50_dd"], 0.1), 2)
        b27_p["med_calmar"] = round(b27_p["med_cagr"] / max(b27_p["p50_dd"], 0.1), 2)
        boot_results[code] = {"boot_10y": b10_p, "boot_27y": b27_p}

    # ── 6b. 门禁 4：参数高原网格 + 等均值风险对照组（严格剔除“伪装加杠杆”）──────
    plateau_grid: Dict[str, List[UsExpCfg]] = {
        "U1_SECSCALE": [
            UsExpCfg(f"PL_SEC_{int(s2*100)}_{int(s3*100)}", "高原U1", f"同行业第2/3槽 {s2:.2f}/{s3:.2f}", sector_scales=(1.0, s2, s3))
            for s2, s3 in ((0.90, 0.75), (0.85, 0.65), (0.80, 0.60), (0.75, 0.50), (0.70, 0.40))
        ],
        "U2_VIX": [
            UsExpCfg(f"PL_VIX_{int(v)}", "高原U2", f"VIX早警阈值 {int(v)}", vix_thr=float(v))
            for v in (20, 22, 24, 25, 26, 28, 30)
        ],
        "U4_RS_TILT_AND_CTRL": [
            UsExpCfg("CTRL_FLAT_150", "对照", "纯等权基准 1.50%", risk_pct=0.0150),
            UsExpCfg("CTRL_FLAT_165", "对照", "纯等权加仓对照 1.65%", risk_pct=0.0165),
            UsExpCfg("CTRL_FLAT_175", "对照", "纯等权加仓对照 1.75%", risk_pct=0.0175),
            UsExpCfg("CTRL_FLAT_185", "对照", "纯等权加仓对照 1.85%", risk_pct=0.0185),
            UsExpCfg("PL_RS_NEUT_MILD", "高原U4", "风险中性RS倾斜(1.65/1.35/1.05%)", tilt_mode="RS_CUSTOM", rs_hi_thr=0.30, rs_lo_thr=0.10, rs_hi_risk=0.0165, rs_mid_risk=0.0135, rs_lo_risk=0.0105),
            UsExpCfg("PL_RS_NEUT_STR", "高原U4", "风险中性RS倾斜(1.75/1.30/0.95%)", tilt_mode="RS_CUSTOM", rs_hi_thr=0.30, rs_lo_thr=0.10, rs_hi_risk=0.0175, rs_mid_risk=0.0130, rs_lo_risk=0.0095),
            UsExpCfg("PL_RS_MILD_25_10", "高原U4", "RS温和(25%/10%: 1.75/1.50/1.20%)", tilt_mode="RS_CUSTOM", rs_hi_thr=0.25, rs_lo_thr=0.10, rs_hi_risk=0.0175, rs_mid_risk=0.0150, rs_lo_risk=0.0120),
            UsExpCfg("PL_RS_MILD_30_10", "高原U4", "RS温和(30%/10%: 1.75/1.50/1.20%)", tilt_mode="RS_CUSTOM", rs_hi_thr=0.30, rs_lo_thr=0.10, rs_hi_risk=0.0175, rs_mid_risk=0.0150, rs_lo_risk=0.0120),
            UsExpCfg("PL_RS_MILD_35_15", "高原U4", "RS温和(35%/15%: 1.75/1.50/1.20%)", tilt_mode="RS_CUSTOM", rs_hi_thr=0.35, rs_lo_thr=0.15, rs_hi_risk=0.0175, rs_mid_risk=0.0150, rs_lo_risk=0.0120),
            UsExpCfg("PL_RS_STR_30_10", "高原U4", "RS强倾斜(30%/10%: 2.00/1.50/1.00%)", tilt_mode="RS_CUSTOM", rs_hi_thr=0.30, rs_lo_thr=0.10, rs_hi_risk=0.0200, rs_mid_risk=0.0150, rs_lo_risk=0.0100),
            UsExpCfg("COMBO_ALL_MILD", "稳健全优", "U1(0.80/0.60)+U2(VIX25)+U4(RS温和1.75/1.50/1.20)", sector_scales=(1.0, 0.80, 0.60), vix_thr=25.0, tilt_mode="RS_MILD"),
            UsExpCfg("COMBO_ALL_NEUT", "中性全优", "U1(0.80/0.60)+U2(VIX25)+U4(RS风险中性1.75/1.30/0.95)", sector_scales=(1.0, 0.80, 0.60), vix_thr=25.0, tilt_mode="RS_CUSTOM", rs_hi_thr=0.30, rs_lo_thr=0.10, rs_hi_risk=0.0175, rs_mid_risk=0.0130, rs_lo_risk=0.0095),
        ],
    }
    plateau_results: Dict[str, List[Dict[str, Any]]] = {}
    for pname, cfgs in plateau_grid.items():
        rows = []
        for pc in cfgs:
            v = run_all_6_views(pc)
            rows.append({
                "code": pc.code, "label": pc.label,
                "avg_r": v["m10"]["avg_entry_risk_pct"],
                "m10_cg": v["m10"]["cagr_pct"], "m10_dd": v["m10"]["maxdd_pct"], "m10_cl": v["m10"]["calmar"], "m10_sh": v["m10"]["sharpe"], "m10_uw": v["m10"]["maxuw_months"],
                "st10_cg": v["st10"]["cagr_pct"],
                "h27_cg": v["h27"]["cagr_pct"], "h27_dd": v["h27"]["maxdd_pct"], "h27_cl": v["h27"]["calmar"],
                "oos_cg": v["oos"]["cagr_pct"], "oos_cl": v["oos"]["calmar"],
                "ind_cl": v["ind10"]["calmar"], "cr53_cl": v["cr53"]["calmar"],
                "sc_m10": composite_delta_score(v["m10"], base["m10"]),
                "sc_h27": composite_delta_score(v["h27"], base["h27"]),
            })
        plateau_results[pname] = rows

    # 为 COMBO_ALL_MILD 与 COMBO_ALL_NEUT 补跑联合检验与 2,000 次块抽样
    for extra_cfg in plateau_grid["U4_RS_TILT_AND_CTRL"][-2:]:
        v = run_all_6_views(extra_cfg)
        j = align_and_simulate_joint(
            v["m10"]["_dates"], v["m10"]["_eq"], v["m10"]["_idle_frac"],
            cr_base["_dates"], cr_base["_eq"], cr_base["_free_frac"],
            "2021-01-01", rebalance_mode="H5B", add_yield=False,
        )
        joint_5y_check[extra_cfg.code] = {k: val for k, val in j.items() if not k.startswith("_")}
        cfg_noh1 = UsExpCfg(**{**extra_cfg.__dict__, "dd_throttle": False})
        reg_m, sh_m = get_macro("MAIN34", cfg_noh1.macro_mode, cfg_noh1.vix_thr)
        reg_h, sh_h = get_macro("HYB27", cfg_noh1.macro_mode, cfg_noh1.vix_thr)
        r10 = run_us_exp(main34, qqq, reg_m, sh_m, spy63, er63_map, cfg_noh1, "2017-01-01", "2026-12-31")
        r27 = run_us_exp(hyb27, qqq, reg_h, sh_h, spy63, er63_map, cfg_noh1, "2000-01-01", "2026-12-31")
        b10_p = boot_paths(r10["_eq"], 30, 1260, 252.0, runs=2000, seed=20261210, dyn_throttle=(0.15, 0.22, 0.65, 0.35))
        b27_p = boot_paths(r27["_eq"], 30, 1260, 252.0, runs=2000, seed=20261210, dyn_throttle=(0.15, 0.22, 0.65, 0.35))
        b10_p["med_calmar"] = round(b10_p["med_cagr"] / max(b10_p["p50_dd"], 0.1), 2)
        b27_p["med_calmar"] = round(b27_p["med_cagr"] / max(b27_p["p50_dd"], 0.1), 2)
        boot_results[extra_cfg.code] = {"boot_10y": b10_p, "boot_27y": b27_p}

    # ── 7. 序列化保存与控制台榜单打印 ──────────────────────────────────────────
    def clean(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: clean(v) for k, v in obj.items() if not k.startswith("_")}
        if isinstance(obj, list):
            return [clean(x) for x in obj]
        return obj

    out = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "baseline_parity_verified": True,
        "best_by_group": {"U1": b_u1, "U2": b_u2, "U3": b_u3, "U4": b_u4},
        "experiments": clean(results),
        "joint_5y_with_base_crypto": joint_5y_check,
        "boot_2000": boot_results,
        "plateaus": plateau_results,
    }
    out_path = ROOT / "backtest" / "results_us_v4_phase2.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print("=== US V4 BASELINE PARITY VERIFIED (0 lookahead violations) ===")
    print(f"Best by group: U1={b_u1}, U2={b_u2}, U3={b_u3}, U4={b_u4}")
    ranked = sorted(
        [k for k in results if k != "V0_BASE"],
        key=lambda k: -(0.35 * results[k]["sc_m10"] + 0.25 * results[k]["sc_h27"] + 0.20 * results[k]["sc_oos"] + 0.20 * results[k]["sc_ind10"]),
    )
    print(f"{'CODE':<20} {'10Y_CG':>6} {'10Y_DD':>6} {'10Y_CL':>6} {'10Y_SH':>6} {'10Y_UW':>6} {'ST10_CG':>7} {'27Y_CG':>6} {'27Y_DD':>6} {'OOS_CL':>6} {'IND_CL':>6} {'GATE':>4}")
    for code in ["V0_BASE"] + ranked:
        e = results[code]
        m, s, h, o, i = e["m10"], e["st10"], e["h27"], e["oos"], e["ind10"]
        g = "PASS" if (e["pass_oos_indep"] and e["pass_stress"]) else "FAIL"
        print(
            f"{code:<20} {m['cagr_pct']:>6.2f} {m['maxdd_pct']:>6.2f} {m['calmar']:>6.2f} {m['sharpe']:>6.2f} {m['maxuw_months']:>6.1f} "
            f"{s['cagr_pct']:>7.2f} {h['cagr_pct']:>6.2f} {h['maxdd_pct']:>6.2f} {o['calmar']:>6.2f} {i['calmar']:>6.2f} {g:>4}"
        )

    print("\n=== 65/35 + H5b JOINT IMPACT (WITH BASE CRYPTO, 2021-2026) ===")
    for code, j in joint_5y_check.items():
        print(f"  {code:<20} RET={j['ret_pct']:>6.1f}% CAGR={j['cagr_pct']:>5.2f}% DD={j['maxdd_pct']:>5.2f}% Calm={j['calmar']:>4.2f} Shrp={j['sharpe']:>4.2f} UW={j['maxuw_months']:>4.1f}m")

    print("\n=== 2000x DYNAMIC BLOCK BOOTSTRAP (5Y HORIZON) ===")
    for code, bp in boot_results.items():
        b10_p, b27_p = bp["boot_10y"], bp["boot_27y"]
        print(
            f"  {code:<20} [10Y] medCG={b10_p['med_cagr']:>5.2f}% P50={b10_p['p50_dd']:>5.2f}% P95={b10_p['p95_dd']:>5.2f}% P99={b10_p['p99_dd']:>5.2f}% mCalm={b10_p['med_calmar']:>4.2f} | "
            f"[27Y] medCG={b27_p['med_cagr']:>5.2f}% P50={b27_p['p50_dd']:>5.2f}% P95={b27_p['p95_dd']:>5.2f}% mCalm={b27_p['med_calmar']:>4.2f}"
        )
    print("\n=== GATE 4 PARAMETER PLATEAU & RISK-NEUTRAL CONTROL AUDIT ===")
    for pname, rows in plateau_results.items():
        print(f"-- {pname} --")
        for r in rows:
            print(
                f"  {r['code']:<18} avgR={r['avg_r']:.2f}% 10Y={r['m10_cg']:>5.2f}%/{r['m10_dd']:>5.2f}% Cl={r['m10_cl']:>4.2f} Sh={r['m10_sh']:>4.2f} "
                f"ST10={r['st10_cg']:>5.2f}% 27Y={r['h27_cg']:>5.2f}%/{r['h27_dd']:>5.2f}% OOS={r['oos_cl']:>4.2f} IND={r['ind_cl']:>4.2f}"
            )


if __name__ == "__main__":
    main()
