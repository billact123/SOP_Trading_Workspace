"""BRG（突破回踩确认延续）Phase 1 全量只读洁净室认证引擎。

严格纪律：
1. 零修改 bot/、pine/、cleanroom_core.py 等任何生产文件；
2. 零斜向趋势线，唯一使用冻结水平结构位 HH40 / LL40；
3. 基线模式下断言与 cleanroom_core.run_clean_us / run_clean_crypto 逐日净值误差 == 0.0；
4. A1_US_150 模式下断言与 run_a1_h1_cert.run_us_a1_h1 逐日净值误差 == 0.0；
5. 美股双截点（2012-12-31 / 2022-06-30）与加密双截点（2023-06-30 / 2024-12-31）物理切片断言误差 == 0.0；
6. 严格覆盖用户拍板全部范围：
   - 美股 4 场景：US_S1 / US_S2A / US_S2B / US_MISS
   - 加密 4H 双向 4 场景（严格隔离 V6，仅作用于 DC）：CR_S1 / CR_S2A / CR_S2B / CR_MISS
   - 组合对照、A1_US_150 单独对照与 A1_US_150 + BRG 交互效应
   - 9 组参数高原网格（2A 为 3 档 K）、高摩擦压测、四大历史危机复盘、5,000 次配对耦合块抽样
   - 7 条预注册一票否决红线逐条判定
"""
from __future__ import annotations

import bisect
import json
import math
import random
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
CR_DIR = ROOT / "backtest" / "audit_2adb957_cleanroom"
BT_DIR = ROOT / "backtest"
for p in (str(CR_DIR), str(BT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from cleanroom_core import (  # noqa: E402
    CORE6,
    CUSTOM_8_SECTOR_MAP,
    DATA_CRYPTO_4H,
    DATA_CRYPTO_AUDIT,
    OOS6,
    OFFICIAL_GICS11_SECTOR_MAP,
    CleanCoinData,
    CleanCryptoCfg,
    CleanUsCfg,
    CleanUsSym,
    agg_utc_1d,
    build_clean_btc_atrp_map,
    build_clean_spy_r63,
    build_clean_us_macro,
    clean_splice_crypto,
    load_all_clean_us_data,
    load_crypto_4h_csv,
    load_funding_csv,
    run_clean_crypto,
    run_clean_joint,
    run_clean_us,
    summarize_curve,
)
from run_a1_h1_cert import (  # noqa: E402
    Q4_NEW34_SYMS,
    US_CRISIS_WINDOWS,
    US_END,
    US_POOLS,
    US_START,
    load_crypto_bundle,
    make_us_pools,
    run_us_a1_h1,
    slice_window_ret_dd,
    strip_priv,
)

PLATEAU_K = (5, 10, 15)
PLATEAU_ALPHA = (0.25, 0.50, 0.75)
CENTER_K = 10
CENTER_ALPHA = 0.50
MIN_SAMPLE_TRADES = 20


@dataclass(frozen=True)
class BrgCfg:
    enable_s1: bool = False
    s1_add_risk_mult: float = 0.50
    enable_s2a: bool = False
    enable_s2b: bool = False
    enable_miss: bool = False
    k_bars: int = CENTER_K
    alpha_atr: float = CENTER_ALPHA
    a1_cap_mult: Optional[float] = None

    @property
    def is_brg_off(self) -> bool:
        return not (self.enable_s1 or self.enable_s2a or self.enable_s2b or self.enable_miss)


def _new_funnel_bucket() -> Dict[str, int]:
    return {
        "armed": 0,
        "reclaimed": 0,
        "retest_hold": 0,
        "confirm_go": 0,
        "entry": 0,
        "invalid": 0,
    }


def _bump(funnel: Dict[str, Dict[str, int]], key: str, field: str) -> None:
    if key not in funnel:
        funnel[key] = _new_funnel_bucket()
    funnel[key][field] += 1


# ── 1. 美股日线 BRG 洁净室引擎（1:1 复刻 run_clean_us / run_us_a1_h1） ──────────


def run_us_brg(
    pool: List[CleanUsSym],
    qqq: CleanUsSym,
    regimes: Dict[str, int],
    sh_map: Dict[str, float],
    spy63: Dict[str, float],
    cfg: CleanUsCfg,
    start: str,
    end: str,
    brg: Optional[BrgCfg] = None,
    record_details: bool = False,
) -> Dict[str, Any]:
    """扩展自 cleanroom_core.run_clean_us；brg=None 或全关且 a1_cap_mult=None 时逐日误差 == 0.0。"""
    bcfg = brg if brg is not None else BrgCfg()
    sec_dict = OFFICIAL_GICS11_SECTOR_MAP if cfg.sector_map_mode == "GICS11" else CUSTOM_8_SECTOR_MAP
    eff_pool = [s for s in pool if s.symbol not in cfg.exclude_symbols]
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in eff_pool}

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
    eq_series: List[float] = []
    idle_series: List[float] = []
    qqq_wt_series: List[float] = []
    pnl_by_sym: Dict[str, float] = {}
    trade_log: List[Dict[str, Any]] = []
    addon_log: List[Dict[str, Any]] = []
    entry_trace: List[Tuple[str, str, float, float, int]] = []
    sum_entry_risk_pct = 0.0
    entry_cnt = 0
    capped_by_50pct_cnt = 0
    capped_by_100lev_cnt = 0

    # BRG 状态机容器（每个标的按场景最多挂接一个观察）
    # S1: dict[sym, watcher]
    s1_watchers: Dict[str, Dict[str, Any]] = {}
    # S2A / S2B: dict[sym, watcher]
    s2a_watchers: Dict[str, Dict[str, Any]] = {}
    s2b_watchers: Dict[str, Dict[str, Any]] = {}
    # MISS: dict[sym, watcher]
    miss_watchers: Dict[str, Dict[str, Any]] = {}
    funnel: Dict[str, Dict[str, int]] = {
        k: _new_funnel_bucket()
        for k in ("S1", "S2A", "S2B", "MISS_FULL_SLOT", "MISS_GAP_5ATR")
    }

    last_rebal_key = -1
    pit_allowed: Optional[Set[str]] = None
    broad_stocks = [s for s in eff_pool if s.cat != "etf_pos" and s.symbol != "QQQUSDT"]

    def leg_fee(notional: float) -> float:
        if notional <= 0.0:
            return 0.0
        f = notional * cfg.fee_side
        return max(cfg.min_leg_fee_usd, f) if cfg.min_leg_fee_usd > 0 else f

    def free_qqq_cash(need: float, qb_open: float) -> None:
        nonlocal cash, core_qty
        if cash < need and core_qty > 0.0:
            deficit = need - cash
            q_sell_px = qb_open * (1.0 - cfg.slip_side)
            sq = min(core_qty, deficit / (q_sell_px * (1.0 - cfg.fee_side)))
            if sq > 0.0:
                s_not = sq * q_sell_px
                cash += s_not - leg_fee(s_not)
                core_qty -= sq
                if core_qty < 1e-8:
                    core_qty = 0.0

    def compute_tilt(rs_val: float, er63_val: float) -> float:
        tilt_scale = 1.0
        if cfg.tilt_mode == "RS_MILD":
            tilt_scale = (1.75 / 1.50) if rs_val >= 0.30 else ((1.20 / 1.50) if rs_val < 0.10 else 1.0)
        elif cfg.tilt_mode == "RS_STRONG":
            tilt_scale = (2.00 / 1.50) if rs_val >= 0.30 else ((1.00 / 1.50) if rs_val < 0.10 else 1.0)
        elif cfg.tilt_mode == "RS_CUSTOM":
            r_t = cfg.rs_hi_risk if rs_val >= cfg.rs_hi_thr else (cfg.rs_lo_risk if rs_val < cfg.rs_lo_thr else cfg.rs_mid_risk)
            tilt_scale = r_t / cfg.risk_pct
        elif cfg.tilt_mode == "ER63_MILD":
            if not math.isnan(er63_val):
                tilt_scale = (1.75 / 1.50) if er63_val >= 0.35 else ((1.20 / 1.50) if er63_val < 0.20 else 1.0)
        return tilt_scale

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        prev_ds = dates[di - 1] if di > 0 else None
        sh_frac = sh_map.get(prev_ds, 1.0) if prev_ds is not None else 1.0

        # PIT 选池更新（严格只使用 < si 的历史数据）
        if cfg.pit_mode in ("PIT_TOP30_DV_ANNUAL", "PIT_TOP30_DV_SEMI", "PIT_TOP30_DV_VOL"):
            semi = cfg.pit_mode == "PIT_TOP30_DV_SEMI"
            rk = (qb["year"] * 10 + (1 if qb["month"] <= 6 else 2)) if semi else qb["year"]
            if rk != last_rebal_key:
                last_rebal_key = rk
                scored: List[Tuple[float, str]] = []
                for us in broad_stocks:
                    si = us.by_date.get(ds)
                    if si is None or si < 200:
                        continue
                    look_dv = min(126, si)
                    dvs = sorted(us.close[si - 1 - k] * us.vol[si - 1 - k] for k in range(look_dv))
                    med_dv = dvs[look_dv // 2]
                    if cfg.pit_mode == "PIT_TOP30_DV_VOL":
                        look_v = min(60, si)
                        aps = [us.atrpct[si - 1 - k] for k in range(look_v) if not math.isnan(us.atrpct[si - 1 - k])]
                        if not aps or (sum(aps) / len(aps)) < 2.0:
                            continue
                    scored.append((med_dv, us.symbol))
                scored.sort(reverse=True)
                pit_allowed = {sym for _, sym in scored[:30]}

        # 1) 深熊或熔断清零 QQQ
        if (sh_frac <= 0.0 or latched) and core_qty > 0.0:
            sell_not = core_qty * qb["open"] * (1.0 - cfg.slip_side)
            cash += sell_not - leg_fee(sell_not)
            core_qty = 0.0

        # 2) 开盘净值与 H1_US 降档
        open_eq = cash + core_qty * qb["open"]
        sat_not = 0.0
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            px = us.bars[si]["open"] if si is not None else p["entry"]
            open_eq += p["qty"] * px
            sat_not += p["qty"] * px

        risk_mult, core_cap = 1.0, 1.0
        if cfg.dd_throttle and peak > 0 and (not latched):
            dd_now = (peak - open_eq) / peak
            if dd_now >= cfg.d2:
                risk_mult, core_cap = cfg.r2, cfg.c2
            elif dd_now >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1

        # 3) 卫星次日开盘成交（原生信号绝对优先）
        if pending and (not latched):
            if bcfg.is_brg_off:
                pending.sort(key=lambda x: (-x["rs"], x["symbol"]))
            else:
                pending.sort(key=lambda x: (0 if x.get("source", "NATIVE") == "NATIVE" else (1 if x.get("source") == "S1" else 2), -x["rs"], x["symbol"]))
            cntA = len(active)
            for c in pending:
                src = c.get("source", "NATIVE")
                sym = c["symbol"]
                if pit_allowed is not None and sym not in pit_allowed:
                    if src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue
                us = by[sym]
                si = us.by_date.get(ds)
                if si is None:
                    if src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue

                ent = us.bars[si]["open"] * (1.0 + cfg.slip_side)
                sd = ent - c["sl"]

                # S1 加仓腿（合并入现有父仓）
                if src == "S1":
                    if sym not in active:
                        _bump(funnel, "S1", "invalid")
                        continue
                    parent = active[sym]
                    if parent.get("has_s1_addon") or ent < c["b_level"]:
                        _bump(funnel, "S1", "invalid")
                        continue
                    if sd <= 0 or sd < 0.5 * c["atr"] or sd > 5.0 * c["atr"]:
                        _bump(funnel, "S1", "invalid")
                        continue
                    sec = sec_dict.get(sym, "其他")
                    # 父仓已计入 active，故同业计数扣除自身
                    sec_cnt = max(0, sum(1 for p in active.values() if sec_dict.get(p["symbol"], "其他") == sec) - 1)
                    sec_scale = cfg.sector_scales[min(sec_cnt, 2)]
                    tilt_scale = compute_tilt(c["rs"], c.get("er63", math.nan))
                    risk_usd = open_eq * cfg.risk_pct * risk_mult * sec_scale * tilt_scale * bcfg.s1_add_risk_mult
                    raw_not = (risk_usd / sd) * ent
                    cur_parent_val = parent["qty"] * us.bars[si]["open"]
                    cap_single = max(0.0, open_eq * 0.50 - cur_parent_val)
                    cap_lev = max(0.0, open_eq * 1.0 - sat_not)
                    target = min(raw_not, min(cap_single, cap_lev))
                    if target < 50.0:
                        _bump(funnel, "S1", "invalid")
                        continue
                    need = target + leg_fee(target)
                    free_qqq_cash(need, qb["open"])
                    afford = (cash - cfg.min_leg_fee_usd) if (cfg.min_leg_fee_usd > 0 and cash * cfg.fee_side < cfg.min_leg_fee_usd) else (cash / (1.0 + cfg.fee_side))
                    final = min(target, max(0.0, afford))
                    if final < 50.0:
                        _bump(funnel, "S1", "invalid")
                        continue
                    add_qty = final / ent
                    add_fee = leg_fee(final)
                    cash -= (final + add_fee)
                    old_qty = parent["qty"]
                    new_qty = old_qty + add_qty
                    parent["entry"] = (old_qty * parent["entry"] + add_qty * ent) / new_qty
                    parent["qty"] = new_qty
                    parent["cur_sl"] = max(parent["cur_sl"], c["sl"])  # 绝不放宽原止损
                    parent["peak"] = max(parent["peak"], ent)
                    parent["has_s1_addon"] = True
                    parent["addon_qty"] = add_qty
                    parent["addon_entry_px"] = ent
                    parent["addon_notional"] = final
                    parent["addon_fee"] = add_fee
                    parent["addon_entry_ds"] = ds
                    parent["addon_entry_eq"] = open_eq
                    parent["addon_init_dist"] = sd
                    parent["addon_budget_risk_pct"] = cfg.risk_pct * sec_scale * tilt_scale * risk_mult * bcfg.s1_add_risk_mult * 100.0
                    sat_not += final
                    _bump(funnel, "S1", "entry")
                    continue

                # 新开仓（NATIVE / S2A / S2B / MISS）
                if sym in active:
                    if src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue
                if cntA >= cfg.max_slots_a:
                    if src == "NATIVE" and bcfg.enable_miss:
                        miss_watchers[sym] = {
                            "state": "WAIT_RETEST",
                            "source": "MISS_FULL_SLOT",
                            "b_level": c["b_level"],
                            "b_atr": c["atr"],
                            "start_di": c["sig_di"],
                            "end_di": c["sig_di"] + bcfg.k_bars,
                            "hr": math.nan,
                            "rs": c["rs"],
                            "er63": c.get("er63", math.nan),
                        }
                        _bump(funnel, "MISS_FULL_SLOT", "armed")
                    elif src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue

                sec = sec_dict.get(sym, "其他")
                sec_cnt = sum(1 for p in active.values() if sec_dict.get(p["symbol"], "其他") == sec)
                if sec_cnt >= cfg.max_per_sector:
                    if src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue

                if src != "NATIVE" and ent < c["b_level"]:
                    _bump(funnel, src, "invalid")
                    continue

                if sd <= 0 or sd < 0.5 * c["atr"] or sd > 5.0 * c["atr"]:
                    if src == "NATIVE" and bcfg.enable_miss:
                        miss_watchers[sym] = {
                            "state": "WAIT_RETEST",
                            "source": "MISS_GAP_5ATR",
                            "b_level": c["b_level"],
                            "b_atr": c["atr"],
                            "start_di": c["sig_di"],
                            "end_di": c["sig_di"] + bcfg.k_bars,
                            "hr": math.nan,
                            "rs": c["rs"],
                            "er63": c.get("er63", math.nan),
                        }
                        _bump(funnel, "MISS_GAP_5ATR", "armed")
                    elif src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue

                sec_scale = cfg.sector_scales[min(sec_cnt, 2)]
                tilt_scale = compute_tilt(c["rs"], c.get("er63", math.nan))
                risk_usd = open_eq * cfg.risk_pct * risk_mult * sec_scale * tilt_scale
                raw_not = (risk_usd / sd) * ent
                cap_single = open_eq * 0.50
                cap_lev = max(0.0, open_eq * 1.0 - sat_not)
                if raw_not > cap_single:
                    capped_by_50pct_cnt += 1
                if min(raw_not, cap_single) > cap_lev:
                    capped_by_100lev_cnt += 1
                target = min(raw_not, min(cap_single, cap_lev))
                if target < 50.0:
                    if src == "NATIVE" and bcfg.enable_miss:
                        miss_watchers[sym] = {
                            "state": "WAIT_RETEST",
                            "source": "MISS_FULL_SLOT",
                            "b_level": c["b_level"],
                            "b_atr": c["atr"],
                            "start_di": c["sig_di"],
                            "end_di": c["sig_di"] + bcfg.k_bars,
                            "hr": math.nan,
                            "rs": c["rs"],
                            "er63": c.get("er63", math.nan),
                        }
                        _bump(funnel, "MISS_FULL_SLOT", "armed")
                    elif src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue
                need = target + leg_fee(target)
                free_qqq_cash(need, qb["open"])
                afford = (cash - cfg.min_leg_fee_usd) if (cfg.min_leg_fee_usd > 0 and cash * cfg.fee_side < cfg.min_leg_fee_usd) else (cash / (1.0 + cfg.fee_side))
                final = min(target, max(0.0, afford))
                if final < 50.0:
                    if src == "NATIVE" and bcfg.enable_miss:
                        miss_watchers[sym] = {
                            "state": "WAIT_RETEST",
                            "source": "MISS_FULL_SLOT",
                            "b_level": c["b_level"],
                            "b_atr": c["atr"],
                            "start_di": c["sig_di"],
                            "end_di": c["sig_di"] + bcfg.k_bars,
                            "hr": math.nan,
                            "rs": c["rs"],
                            "er63": c.get("er63", math.nan),
                        }
                        _bump(funnel, "MISS_FULL_SLOT", "armed")
                    elif src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue

                qty = final / ent
                ent_fee = leg_fee(final)
                cash -= (final + ent_fee)
                eff_r_no_h1 = cfg.risk_pct * sec_scale * tilt_scale
                active[sym] = {
                    "symbol": sym, "qty": qty, "entry": ent, "init_dist": sd,
                    "entry_atr": c["atr"], "cur_sl": c["sl"], "peak": ent,
                    "entry_i": si, "entry_ds": ds, "entry_eq": open_eq,
                    "rs_at_sig": c["rs"], "sec": sec, "sec_cnt_at_entry": sec_cnt,
                    "budget_risk_pct": eff_r_no_h1 * risk_mult * 100.0,
                    "source": src,
                    "b_level": c.get("b_level", math.nan),
                    "b_atr": c.get("atr", math.nan),
                    "sig_di": c.get("sig_di", di - 1),
                    "orig_qty": qty, "orig_entry": ent, "orig_fee": ent_fee,
                    "has_s1_addon": False,
                }
                # 若原生 A 或 MISS 已建仓，清理旧的同标的 MISS/S2 观察
                if src == "NATIVE":
                    miss_watchers.pop(sym, None)
                    s2a_watchers.pop(sym, None)
                    s2b_watchers.pop(sym, None)
                    if bcfg.enable_s1:
                        s1_watchers[sym] = {
                            "state": "WAIT_RETEST",
                            "b_level": c["b_level"],
                            "b_atr": c["atr"],
                            "start_di": c["sig_di"],
                            "end_di": c["sig_di"] + bcfg.k_bars,
                            "hr": math.nan,
                            "rs": c["rs"],
                            "er63": c.get("er63", math.nan),
                            "entry_ds": ds,
                        }
                        _bump(funnel, "S1", "armed")
                else:
                    _bump(funnel, src, "entry")
                    miss_watchers.pop(sym, None)

                sat_not += final
                cntA += 1
                sum_entry_risk_pct += eff_r_no_h1 * 100.0
                entry_cnt += 1
                if record_details:
                    entry_trace.append((ds, sym, round(c["rs"], 6), round(eff_r_no_h1 * risk_mult, 6), sec_cnt))
        pending = []

        # 4) QQQ 核卫扫入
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
                    afford_q = (cash - cfg.min_leg_fee_usd) if (cfg.min_leg_fee_usd > 0 and cash * cfg.fee_side < cfg.min_leg_fee_usd) else (cash / (1.0 + cfg.fee_side))
                    buy = min(diff, max(0.0, afford_q))
                    if buy >= 50.0:
                        core_qty += buy / (qb["open"] * (1.0 + cfg.slip_side))
                        cash -= (buy + leg_fee(buy))
                elif core_qty > 0.0:
                    sell = min(-diff, cur_q)
                    sq = min(core_qty, sell / qb["open"])
                    if sq > 0.0:
                        s_not = sq * qb["open"] * (1.0 - cfg.slip_side)
                        cash += s_not - leg_fee(s_not)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0

        # 5) 盘中硬止损
        closed: List[str] = []
        for sym, p in active.items():
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None or si <= p["entry_i"]:
                continue
            b = us.bars[si]
            if b["low"] <= p["cur_sl"]:
                is_gap = b["open"] <= p["cur_sl"]
                ex = (min(b["open"], p["cur_sl"]) if is_gap else p["cur_sl"]) * (1.0 - cfg.slip_side)
                ex_not = p["qty"] * ex
                ex_fee_tot = leg_fee(ex_not)
                ent_not = p["qty"] * p["entry"]
                ent_fee_tot = p["orig_fee"] + (p.get("addon_fee", 0.0) if p.get("has_s1_addon") else 0.0)
                pnl = (ex_not - ex_fee_tot) - (ent_not + ent_fee_tot)
                # 当未加仓时保持与原 run_clean_us 逐位一致的浮点表达式
                if not p.get("has_s1_addon"):
                    pnl = (ex_not - leg_fee(ex_not)) - (ent_not + leg_fee(ent_not))
                    cash += ex_not - leg_fee(ex_not)
                else:
                    cash += ex_not - ex_fee_tot
                    # 精确拆分加仓腿盈亏
                    aq = p["addon_qty"]
                    a_share = aq / p["qty"]
                    a_ex_not = aq * ex
                    a_pnl = (a_ex_not - ex_fee_tot * a_share) - (p["addon_notional"] + p["addon_fee"])
                    addon_log.append({
                        "sym": sym, "source": "S1",
                        "entry_ds": p["addon_entry_ds"], "exit_ds": ds,
                        "pnl_usd": round(a_pnl, 4),
                        "pnl_pct_eq": a_pnl / max(p["addon_entry_eq"], 1e-9) * 100.0,
                        "r_mult": (ex - p["addon_entry_px"]) / max(p["addon_init_dist"], 1e-9),
                        "is_loss_sl": a_pnl < 0.0,
                    })

                pnl_by_sym[sym] = pnl_by_sym.get(sym, 0.0) + pnl
                if pnl > 0:
                    wins += 1
                    gross_win += pnl
                else:
                    gross_loss += abs(pnl)
                trades += 1
                if record_details:
                    trade_log.append({
                        "sym": sym, "source": p["source"], "sec": p["sec"],
                        "sec_cnt": p["sec_cnt_at_entry"],
                        "entry_ds": p["entry_ds"], "exit_ds": ds,
                        "rs_at_sig": round(p["rs_at_sig"], 4),
                        "budget_risk_pct": round(p["budget_risk_pct"], 3),
                        "pnl_usd": round(pnl, 2),
                        "pnl_pct_eq": pnl / max(p["entry_eq"], 1e-9) * 100.0,
                        "ret_pct": round((ex / p["entry"] - 1.0) * 100.0, 2),
                        "r_mult": round((ex - p["entry"]) / max(p["init_dist"], 1e-9), 3),
                        "is_gap_sl": is_gap,
                        "is_loss_sl": pnl < 0.0,
                        "has_s1_addon": bool(p.get("has_s1_addon", False)),
                    })

                # 退出时清理 S1 观察；若为原生突破且亏损止损，则挂接 S2A / S2B
                s1_watchers.pop(sym, None)
                if p["source"] == "NATIVE" and pnl < 0.0:
                    if bcfg.enable_s2a:
                        s2a_watchers[sym] = {
                            "state": "WAIT_RECLAIM",
                            "b_level": p["b_level"],
                            "b_atr": p["b_atr"],
                            "sl_di": di,
                            "end_di": di + bcfg.k_bars,
                            "local_high": b["high"],
                            "rs": p["rs_at_sig"],
                        }
                        _bump(funnel, "S2A", "armed")
                    if bcfg.enable_s2b:
                        s2b_watchers[sym] = {
                            "state": "WAIT_RECLAIM",
                            "b_level": p["b_level"],
                            "b_atr": p["b_atr"],
                            "sl_di": di,
                            "end_di": di + bcfg.k_bars,
                            "hr": math.nan,
                            "rs": p["rs_at_sig"],
                        }
                        _bump(funnel, "S2B", "armed")

                closed.append(sym)
        for s in closed:
            del active[s]

        # 6) 收盘盯市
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
        if (not latched) and cfg.breaker_dd > 0 and peak > 0 and (peak - close_eq) / peak >= cfg.breaker_dd:
            latched = True
            trips += 1

        eq_series.append(close_eq)
        idle_series.append(max(0.0, cash) / max(close_eq, 1e-9))
        qqq_wt_series.append(max(0.0, qqq_val) / max(close_eq, 1e-9))

        # 7) 收盘后移损、原生信号扫描与 BRG 状态机推进
        if latched:
            continue
        reg = regimes.get(ds, 2)
        sp_r = spy63.get(ds, math.nan)
        native_sig_syms: Set[str] = set()

        for us in eff_pool:
            si = us.by_date.get(ds)
            if si is None:
                continue
            b = us.bars[si]
            sym = us.symbol
            if sym in active:
                p = active[sym]
                if si > p["entry_i"] and not math.isnan(us.atr14[si]):
                    if b["high"] > p["peak"]:
                        p["peak"] = b["high"]
                    eff_atr = us.atr14[si]
                    if bcfg.a1_cap_mult is not None:
                        cap_atr = bcfg.a1_cap_mult * p["entry_atr"]
                        if eff_atr > cap_atr:
                            eff_atr = cap_atr
                    nsl = p["peak"] - 3.5 * eff_atr
                    if nsl > p["cur_sl"]:
                        p["cur_sl"] = nsl
                continue
            if sym == "QQQUSDT":
                continue
            if pit_allowed is not None and sym not in pit_allowed:
                continue
            if (
                si < 200 or math.isnan(us.ema100[si]) or math.isnan(us.ema200[si])
                or math.isnan(us.atr14[si]) or us.atr14[si] <= 0
                or math.isnan(us.hh40[si]) or math.isnan(us.rsi2[si]) or math.isnan(us.sma5[si])
            ):
                continue
            if math.isnan(us.atrpct[si]) or us.atrpct[si] < 2.5:
                continue
            if sym in last_sig and (di - last_sig[sym] < 3):
                continue
            my_r = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
            rs_ok = math.isnan(sp_r) or (not math.isnan(my_r) and my_r >= sp_r)
            rs_val = (my_r - sp_r) if (not math.isnan(my_r) and not math.isnan(sp_r)) else 0.0
            is_etf = us.cat == "etf_pos"
            reg1_ok = (reg != 1) or (rs_val >= 0.15)
            vol_ok = (not math.isnan(us.volsma20[si]) and us.volsma20[si] > 0 and b["volume"] >= 1.2 * us.volsma20[si])
            if (not is_etf) and (reg >= 1) and reg1_ok and vol_ok and b["close"] > us.ema100[si] and b["close"] > b["open"] and rs_ok and b["close"] > us.hh40[si]:
                pending.append({
                    "symbol": sym, "sl": b["close"] - 2.0 * us.atr14[si],
                    "atr": us.atr14[si], "rs": rs_val, "er63": us.er63[si],
                    "sig_si": si, "sig_ds": ds, "sig_di": di,
                    "b_level": us.hh40[si], "source": "NATIVE",
                })
                last_sig[sym] = di
                native_sig_syms.add(sym)

        if bcfg.is_brg_off:
            continue

        # 7A) 推进 S1（顺势回踩颈线加仓，自持仓次根 di > start_di + 1 起）
        if bcfg.enable_s1 and s1_watchers:
            for sym in list(s1_watchers.keys()):
                w = s1_watchers[sym]
                if sym not in active or active[sym].get("has_s1_addon"):
                    s1_watchers.pop(sym, None)
                    continue
                if di <= w["start_di"] + 1:
                    continue
                if di > w["end_di"]:
                    _bump(funnel, "S1", "invalid")
                    s1_watchers.pop(sym, None)
                    continue
                us = by[sym]
                si = us.by_date.get(ds)
                if si is None or math.isnan(us.atr14[si]) or us.atr14[si] <= 0:
                    continue
                b = us.bars[si]
                bl = w["b_level"]
                ba = w["b_atr"]
                lo_band = bl - bcfg.alpha_atr * ba
                hi_band = bl + bcfg.alpha_atr * ba
                if b["low"] < lo_band or b["close"] < bl:
                    _bump(funnel, "S1", "invalid")
                    s1_watchers.pop(sym, None)
                    continue
                if w["state"] == "WAIT_RETEST":
                    if di < w["end_di"] and lo_band <= b["low"] <= hi_band and b["close"] >= bl:
                        w["state"] = "RETEST_HOLD"
                        w["hr"] = b["high"]
                        _bump(funnel, "S1", "retest_hold")
                elif w["state"] == "RETEST_HOLD":
                    vol_ok = (not math.isnan(us.volsma20[si]) and us.volsma20[si] > 0 and b["volume"] >= 1.2 * us.volsma20[si])
                    if b["close"] > w["hr"] and b["close"] > b["open"] and vol_ok and (reg >= 1):
                        my_r = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
                        rs_val = (my_r - sp_r) if (not math.isnan(my_r) and not math.isnan(sp_r)) else w["rs"]
                        pending.append({
                            "symbol": sym, "sl": b["close"] - 2.0 * us.atr14[si],
                            "atr": us.atr14[si], "rs": rs_val, "er63": us.er63[si],
                            "sig_si": si, "sig_ds": ds, "sig_di": di,
                            "b_level": bl, "source": "S1",
                        })
                        _bump(funnel, "S1", "confirm_go")
                        s1_watchers.pop(sym, None)

        # 7B) 推进 MISS（踏空/跳空补票）
        if bcfg.enable_miss and miss_watchers:
            for sym in list(miss_watchers.keys()):
                w = miss_watchers[sym]
                src = w["source"]
                if sym in active or sym in native_sig_syms:
                    _bump(funnel, src, "invalid")
                    miss_watchers.pop(sym, None)
                    continue
                if di <= w["start_di"]:
                    continue
                if di > w["end_di"]:
                    _bump(funnel, src, "invalid")
                    miss_watchers.pop(sym, None)
                    continue
                us = by[sym]
                si = us.by_date.get(ds)
                if si is None or math.isnan(us.atr14[si]) or us.atr14[si] <= 0:
                    continue
                b = us.bars[si]
                bl = w["b_level"]
                ba = w["b_atr"]
                lo_band = bl - bcfg.alpha_atr * ba
                hi_band = bl + bcfg.alpha_atr * ba
                if b["low"] < lo_band or b["close"] < bl:
                    _bump(funnel, src, "invalid")
                    miss_watchers.pop(sym, None)
                    continue
                if w["state"] == "WAIT_RETEST":
                    if di < w["end_di"] and lo_band <= b["low"] <= hi_band and b["close"] >= bl:
                        w["state"] = "RETEST_HOLD"
                        w["hr"] = b["high"]
                        _bump(funnel, src, "retest_hold")
                elif w["state"] == "RETEST_HOLD":
                    vol_ok = (not math.isnan(us.volsma20[si]) and us.volsma20[si] > 0 and b["volume"] >= 1.2 * us.volsma20[si])
                    my_r = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
                    rs_val = (my_r - sp_r) if (not math.isnan(my_r) and not math.isnan(sp_r)) else w["rs"]
                    rs_ok = math.isnan(sp_r) or (not math.isnan(my_r) and my_r >= sp_r)
                    reg1_ok = (reg != 1) or (rs_val >= 0.15)
                    cool_ok = (sym not in last_sig) or (di - last_sig[sym] >= 3)
                    if b["close"] > w["hr"] and b["close"] > b["open"] and vol_ok and (reg >= 1) and reg1_ok and rs_ok and cool_ok and b["close"] > us.ema100[si]:
                        pending.append({
                            "symbol": sym, "sl": b["close"] - 2.0 * us.atr14[si],
                            "atr": us.atr14[si], "rs": rs_val, "er63": us.er63[si],
                            "sig_si": si, "sig_ds": ds, "sig_di": di,
                            "b_level": bl, "source": src,
                        })
                        _bump(funnel, src, "confirm_go")
                        miss_watchers.pop(sym, None)

        # 7C) 推进 S2A（扫损后直接放量回收确认，WAIT_RECLAIM 绝不因 low < B-αA 销毁）
        if bcfg.enable_s2a and s2a_watchers:
            for sym in list(s2a_watchers.keys()):
                w = s2a_watchers[sym]
                if sym in active or sym in native_sig_syms:
                    _bump(funnel, "S2A", "invalid")
                    s2a_watchers.pop(sym, None)
                    continue
                if di <= w["sl_di"]:
                    continue
                if di > w["end_di"]:
                    _bump(funnel, "S2A", "invalid")
                    s2a_watchers.pop(sym, None)
                    continue
                us = by[sym]
                si = us.by_date.get(ds)
                if si is None or math.isnan(us.atr14[si]) or us.atr14[si] <= 0:
                    continue
                b = us.bars[si]
                bl = w["b_level"]
                prev_local_h = w["local_high"]
                vol_ok = (not math.isnan(us.volsma20[si]) and us.volsma20[si] > 0 and b["volume"] >= 1.2 * us.volsma20[si])
                my_r = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
                rs_val = (my_r - sp_r) if (not math.isnan(my_r) and not math.isnan(sp_r)) else w["rs"]
                rs_ok = math.isnan(sp_r) or (not math.isnan(my_r) and my_r >= sp_r)
                reg1_ok = (reg != 1) or (rs_val >= 0.15)
                cool_ok = (sym not in last_sig) or (di - last_sig[sym] >= 3)
                if (
                    b["close"] > bl and b["close"] > b["open"] and vol_ok
                    and b["close"] > prev_local_h
                    and (reg >= 1) and reg1_ok and rs_ok and cool_ok
                    and (not math.isnan(us.ema100[si]) and b["close"] > us.ema100[si])
                    and (pit_allowed is None or sym in pit_allowed)
                ):
                    pending.append({
                        "symbol": sym, "sl": b["close"] - 2.0 * us.atr14[si],
                        "atr": us.atr14[si], "rs": rs_val, "er63": us.er63[si],
                        "sig_si": si, "sig_ds": ds, "sig_di": di,
                        "b_level": bl, "source": "S2A",
                    })
                    _bump(funnel, "S2A", "confirm_go")
                    s2a_watchers.pop(sym, None)
                else:
                    w["local_high"] = max(prev_local_h, b["high"])

        # 7D) 推进 S2B（扫损后：先回收 B → 再回踩守住 B 附近 → 二次放量突破确认）
        if bcfg.enable_s2b and s2b_watchers:
            for sym in list(s2b_watchers.keys()):
                w = s2b_watchers[sym]
                if sym in active or sym in native_sig_syms:
                    _bump(funnel, "S2B", "invalid")
                    s2b_watchers.pop(sym, None)
                    continue
                if di <= w["sl_di"]:
                    continue
                if di > w["end_di"]:
                    _bump(funnel, "S2B", "invalid")
                    s2b_watchers.pop(sym, None)
                    continue
                us = by[sym]
                si = us.by_date.get(ds)
                if si is None or math.isnan(us.atr14[si]) or us.atr14[si] <= 0:
                    continue
                b = us.bars[si]
                bl = w["b_level"]
                ba = w["b_atr"]
                lo_band = bl - bcfg.alpha_atr * ba
                hi_band = bl + bcfg.alpha_atr * ba

                if w["state"] == "WAIT_RECLAIM":
                    if b["close"] >= bl:
                        _bump(funnel, "S2B", "reclaimed")
                        if di < w["end_di"] and lo_band <= b["low"] <= hi_band:
                            w["state"] = "RETEST_HOLD"
                            w["hr"] = b["high"]
                            _bump(funnel, "S2B", "retest_hold")
                        else:
                            w["state"] = "RECLAIMED"
                elif w["state"] == "RECLAIMED":
                    if b["close"] < lo_band:
                        _bump(funnel, "S2B", "invalid")
                        s2b_watchers.pop(sym, None)
                    elif di < w["end_di"] and lo_band <= b["low"] <= hi_band and b["close"] >= bl:
                        w["state"] = "RETEST_HOLD"
                        w["hr"] = b["high"]
                        _bump(funnel, "S2B", "retest_hold")
                elif w["state"] == "RETEST_HOLD":
                    if b["low"] < lo_band or b["close"] < bl:
                        _bump(funnel, "S2B", "invalid")
                        s2b_watchers.pop(sym, None)
                    else:
                        vol_ok = (not math.isnan(us.volsma20[si]) and us.volsma20[si] > 0 and b["volume"] >= 1.2 * us.volsma20[si])
                        my_r = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
                        rs_val = (my_r - sp_r) if (not math.isnan(my_r) and not math.isnan(sp_r)) else w["rs"]
                        rs_ok = math.isnan(sp_r) or (not math.isnan(my_r) and my_r >= sp_r)
                        reg1_ok = (reg != 1) or (rs_val >= 0.15)
                        cool_ok = (sym not in last_sig) or (di - last_sig[sym] >= 3)
                        if (
                            b["close"] > w["hr"] and b["close"] > b["open"] and vol_ok
                            and (reg >= 1) and reg1_ok and rs_ok and cool_ok
                            and (not math.isnan(us.ema100[si]) and b["close"] > us.ema100[si])
                            and (pit_allowed is None or sym in pit_allowed)
                        ):
                            pending.append({
                                "symbol": sym, "sl": b["close"] - 2.0 * us.atr14[si],
                                "atr": us.atr14[si], "rs": rs_val, "er63": us.er63[si],
                                "sig_si": si, "sig_ds": ds, "sig_di": di,
                                "b_level": bl, "source": "S2B",
                            })
                            _bump(funnel, "S2B", "confirm_go")
                            s2b_watchers.pop(sym, None)

    summary = summarize_curve(dates, eq_series, bars_per_year=252.0)
    summary.update({
        "code": cfg.code,
        "trades": trades,
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "profit_factor": round(gross_win / max(gross_loss, 1e-9), 2),
        "trips": trips,
        "avg_entry_risk_pct": round(sum_entry_risk_pct / max(1, entry_cnt), 3),
        "avg_qqq_wt_pct": round(sum(qqq_wt_series) / max(1, len(qqq_wt_series)) * 100.0, 2),
        "avg_idle_cash_pct": round(sum(idle_series) / max(1, len(idle_series)) * 100.0, 2),
        "capped_by_50pct_cnt": capped_by_50pct_cnt,
        "capped_by_100lev_cnt": capped_by_100lev_cnt,
        "funnel": funnel,
        "pnl_by_sym": {k: round(v, 2) for k, v in pnl_by_sym.items()},
        "_dates": dates,
        "_eq": eq_series,
        "_idle_frac": idle_series,
        "_trade_log": trade_log,
        "_addon_log": addon_log,
        "_entry_trace": entry_trace,
    })
    return summary


# ── 2. 加密 4H 双向 BRG 洁净室引擎（严格隔离 V6，仅作用于 DC） ─────────────────


def run_crypto_brg(
    coins_by_dc: Dict[int, Dict[str, CleanCoinData]],
    btc_atrp_map: Dict[int, float],
    funding_by_sym: Dict[str, Tuple[List[int], List[float]]],
    start_ms: int,
    end_ms: int,
    cfg: CleanCryptoCfg,
    brg: Optional[BrgCfg] = None,
    record_details: bool = False,
) -> Dict[str, Any]:
    """扩展自 cleanroom_core.run_clean_crypto；brg=None 或全关时逐日误差 == 0.0。"""
    bcfg = brg if brg is not None else BrgCfg()
    coins = {s: c for s, c in coins_by_dc[cfg.dc_len].items() if s not in cfg.exclude_symbols}
    all_ts = sorted({b.open_ms for cd in coins.values() for b in cd.b4h if start_ms <= b.open_ms < end_ms})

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
    bars_4h_eq: List[float] = []
    pnl_by_sym: Dict[str, float] = {s: 0.0 for s in coins}
    trades_by_sym: Dict[str, int] = {s: 0 for s in coins}
    trade_log: List[Dict[str, Any]] = []
    addon_log: List[Dict[str, Any]] = []
    signal_trace: List[Tuple[int, str, int, float]] = []

    s1_watchers: Dict[str, Dict[str, Any]] = {}
    s2a_watchers: Dict[str, Dict[str, Any]] = {}
    s2b_watchers: Dict[str, Dict[str, Any]] = {}
    miss_watchers: Dict[str, Dict[str, Any]] = {}
    funnel: Dict[str, Dict[str, int]] = {
        k: _new_funnel_bucket()
        for k in ("S1", "S2A", "S2B", "MISS_FULL_SLOT", "MISS_GAP_5ATR", "MISS_WKND")
    }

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
        idx = bisect.bisect_right(times, close_ms) - 1
        if idx < 0 or (close_ms - times[idx] > 24 * 3600 * 1000):
            return None
        st = max(0, idx - n_p + 1)
        w = rates[st : idx + 1]
        return sum(w) / len(w) if w else None

    def get_btc_sig_scale(utc_key: int) -> float:
        sig_scale = 1.0
        if cfg.btc_atr_low_thr > 0 or cfg.btc_atr_high_thr > 0:
            ba = btc_atrp_map.get(utc_key, math.nan)
            if not math.isnan(ba):
                if (cfg.btc_atr_low_thr > 0 and ba < cfg.btc_atr_low_thr) or (cfg.btc_atr_high_thr > 0 and ba > cfg.btc_atr_high_thr):
                    sig_scale *= cfg.btc_vol_risk_mult
        return sig_scale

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
            elif dd_now >= cfg.d1:
                risk_mult = cfg.m1

        # 1) 执行挂单（次根 4H 开盘成交，原生优先级最高）
        if pending and (not latched):
            if bcfg.is_brg_off:
                due = sorted([p for p in pending if p["entry_ms"] == ts], key=lambda x: -x["score"])
            else:
                due = sorted(
                    [p for p in pending if p["entry_ms"] == ts],
                    key=lambda x: (0 if x.get("source", "NATIVE") == "NATIVE" else (1 if x.get("source") == "S1" else 2), -x["score"]),
                )
            pending = [p for p in pending if p["entry_ms"] > ts]
            for c in due:
                src = c.get("source", "NATIVE")
                sym = c["sym"]
                d = c["dir"]
                ent = c["entry_open"]
                dist = (ent - c["sl"]) if d == 1 else (c["sl"] - ent)

                # S1 加仓腿
                if src == "S1":
                    if sym not in open_map:
                        _bump(funnel, "S1", "invalid")
                        continue
                    parent = open_map[sym]
                    if parent.get("has_s1_addon") or parent["eng"] != "DC" or parent["dir"] != d:
                        _bump(funnel, "S1", "invalid")
                        continue
                    if (d == 1 and ent < c["b_level"]) or (d == -1 and ent > c["b_level"]):
                        _bump(funnel, "S1", "invalid")
                        continue
                    if dist <= 0 or dist < 0.5 * c["atr"] or dist > 5.0 * c["atr"]:
                        _bump(funnel, "S1", "invalid")
                        continue
                    cur_not = sum(p["notional"] for p in open_map.values())
                    avail = eq * 3.0 - cur_not
                    cap_single = max(0.0, eq * 0.714 - parent["notional"])
                    if avail <= 50.0 or cap_single < 20.0:
                        _bump(funnel, "S1", "invalid")
                        continue
                    same_dir_cnt = max(0, sum(1 for op in open_map.values() if op["dir"] == d) - 1)
                    dir_scale = cfg.same_dir_scales[min(same_dir_cnt, 2)]
                    eng_scale = cfg.dc_risk_mult
                    side_scale = cfg.short_risk_mult if d == -1 else 1.0
                    eff_risk = cfg.risk_pct * risk_mult * dir_scale * eng_scale * side_scale * c["sig_scale"] * bcfg.s1_add_risk_mult
                    r_usd = eq * eff_risk
                    notional = min((r_usd / dist) * ent, min(cap_single, avail))
                    add_qty = notional / ent
                    if add_qty <= 0 or notional < 20.0:
                        _bump(funnel, "S1", "invalid")
                        continue
                    old_qty = parent["qty"]
                    new_qty = old_qty + add_qty
                    parent["entry"] = (old_qty * parent["entry"] + add_qty * ent) / new_qty
                    parent["qty"] = new_qty
                    parent["notional"] += notional
                    parent["cur_sl"] = max(parent["cur_sl"], c["sl"]) if d == 1 else min(parent["cur_sl"], c["sl"])
                    parent["peak"] = max(parent["peak"], ent) if d == 1 else min(parent["peak"], ent)
                    parent["has_s1_addon"] = True
                    parent["addon_qty"] = add_qty
                    parent["addon_entry_px"] = ent
                    parent["addon_notional"] = notional
                    parent["addon_entry_ms"] = ts
                    parent["addon_entry_eq"] = eq
                    parent["addon_init_dist"] = dist
                    _bump(funnel, "S1", "entry")
                    continue

                # 新开仓
                if sym in open_map:
                    if src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue
                if len(open_map) >= 3:
                    if src == "NATIVE" and c["eng"] == "DC" and bcfg.enable_miss:
                        miss_watchers[sym] = {
                            "state": "WAIT_RETEST", "source": "MISS_FULL_SLOT", "dir": d,
                            "b_level": c["b_level"], "b_atr": c["atr"],
                            "start_bi": c["sig_bi"], "end_bi": c["sig_bi"] + bcfg.k_bars,
                            "hr": math.nan, "score": c["score"],
                        }
                        _bump(funnel, "MISS_FULL_SLOT", "armed")
                    elif src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue
                same_dir_cnt = sum(1 for op in open_map.values() if op["dir"] == d)
                if same_dir_cnt >= cfg.max_same_dir:
                    if src == "NATIVE" and c["eng"] == "DC" and bcfg.enable_miss:
                        miss_watchers[sym] = {
                            "state": "WAIT_RETEST", "source": "MISS_FULL_SLOT", "dir": d,
                            "b_level": c["b_level"], "b_atr": c["atr"],
                            "start_bi": c["sig_bi"], "end_bi": c["sig_bi"] + bcfg.k_bars,
                            "hr": math.nan, "score": c["score"],
                        }
                        _bump(funnel, "MISS_FULL_SLOT", "armed")
                    elif src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue
                if c["eng"] == "DC":
                    dc_cnt = sum(1 for op in open_map.values() if op["eng"] == "DC")
                    if dc_cnt >= cfg.dc_max_slots:
                        if src == "NATIVE" and bcfg.enable_miss:
                            miss_watchers[sym] = {
                                "state": "WAIT_RETEST", "source": "MISS_FULL_SLOT", "dir": d,
                                "b_level": c["b_level"], "b_atr": c["atr"],
                                "start_bi": c["sig_bi"], "end_bi": c["sig_bi"] + bcfg.k_bars,
                                "hr": math.nan, "score": c["score"],
                            }
                            _bump(funnel, "MISS_FULL_SLOT", "armed")
                        elif src != "NATIVE":
                            _bump(funnel, src, "invalid")
                        continue
                if src != "NATIVE" and ((d == 1 and ent < c["b_level"]) or (d == -1 and ent > c["b_level"])):
                    _bump(funnel, src, "invalid")
                    continue
                if dist <= 0 or dist < 0.5 * c["atr"] or dist > 5.0 * c["atr"]:
                    if src == "NATIVE" and c["eng"] == "DC" and bcfg.enable_miss:
                        miss_watchers[sym] = {
                            "state": "WAIT_RETEST", "source": "MISS_GAP_5ATR", "dir": d,
                            "b_level": c["b_level"], "b_atr": c["atr"],
                            "start_bi": c["sig_bi"], "end_bi": c["sig_bi"] + bcfg.k_bars,
                            "hr": math.nan, "score": c["score"],
                        }
                        _bump(funnel, "MISS_GAP_5ATR", "armed")
                    elif src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue
                cur_not = sum(p["notional"] for p in open_map.values())
                avail = eq * 3.0 - cur_not
                if avail <= 50.0:
                    if src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue
                dir_scale = cfg.same_dir_scales[min(same_dir_cnt, 2)]
                eng_scale = cfg.dc_risk_mult if c["eng"] == "DC" else 1.0
                side_scale = cfg.short_risk_mult if d == -1 else 1.0
                eff_risk = cfg.risk_pct * risk_mult * dir_scale * eng_scale * side_scale * c["sig_scale"]
                r_usd = eq * eff_risk
                notional = min((r_usd / dist) * ent, min(eq * 0.714, avail))
                qty = notional / ent
                if qty <= 0 or notional < 20.0:
                    if src != "NATIVE":
                        _bump(funnel, src, "invalid")
                    continue
                tp = (ent + d * c["tp_mult"] * dist) if c["tp_mult"] > 0 else 0.0
                open_map[sym] = {
                    "sym": sym, "eng": c["eng"], "dir": d, "entry_ms": ts,
                    "entry": ent, "init_dist": dist, "cur_sl": c["sl"],
                    "qty": qty, "notional": notional, "tp": tp, "trail": c["trail_atr"],
                    "peak": ent, "be_armed": False, "entry_eq": eq,
                    "source": src, "b_level": c.get("b_level", math.nan),
                    "b_atr": c.get("atr", math.nan), "sig_bi": c.get("sig_bi", -1),
                    "has_s1_addon": False,
                }
                if src == "NATIVE" and c["eng"] == "DC":
                    miss_watchers.pop(sym, None)
                    s2a_watchers.pop(sym, None)
                    s2b_watchers.pop(sym, None)
                    if bcfg.enable_s1:
                        s1_watchers[sym] = {
                            "state": "WAIT_RETEST", "dir": d,
                            "b_level": c["b_level"], "b_atr": c["atr"],
                            "start_bi": c["sig_bi"], "end_bi": c["sig_bi"] + bcfg.k_bars,
                            "hr": math.nan,
                        }
                        _bump(funnel, "S1", "armed")
                elif src != "NATIVE":
                    _bump(funnel, src, "entry")
                    miss_watchers.pop(sym, None)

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
            exit_tag = ""
            if p["dir"] == 1:
                if bar.open <= p["cur_sl"]:
                    ex, closed, is_sl, exit_tag = bar.open, True, True, "SL_GAP"
                elif bar.low <= p["cur_sl"]:
                    ex, closed, is_sl, exit_tag = p["cur_sl"], True, True, "SL_HIT"
                elif p["tp"] > 0 and bar.high >= p["tp"]:
                    ex, closed, exit_tag = (bar.open if bar.open >= p["tp"] else p["tp"]), True, "TP"
                elif p["trail"] > 0 and not math.isnan(cd.atr14[bi]):
                    if bar.high > p["peak"]:
                        p["peak"] = bar.high
                    tr = p["peak"] - p["trail"] * cd.atr14[bi]
                    if tr > p["cur_sl"]:
                        p["cur_sl"] = tr
            else:
                if bar.open >= p["cur_sl"]:
                    ex, closed, is_sl, exit_tag = bar.open, True, True, "SL_GAP"
                elif bar.high >= p["cur_sl"]:
                    ex, closed, is_sl, exit_tag = p["cur_sl"], True, True, "SL_HIT"
                elif p["tp"] > 0 and bar.low <= p["tp"]:
                    ex, closed, exit_tag = (bar.open if bar.open <= p["tp"] else p["tp"]), True, "TP"
                elif p["trail"] > 0 and not math.isnan(cd.atr14[bi]):
                    if bar.low < p["peak"]:
                        p["peak"] = bar.low
                    tr = p["peak"] + p["trail"] * cd.atr14[bi]
                    if tr < p["cur_sl"]:
                        p["cur_sl"] = tr

            if closed:
                slip = (cfg.sl_slip if is_sl else 0.0) + cfg.extra_all_exit_slip
                if slip != 0.0:
                    ex = ex * (1.0 - slip) if p["dir"] == 1 else ex * (1.0 + slip)
                gross = p["dir"] * p["qty"] * (ex - p["entry"])
                fees = p["qty"] * (p["entry"] + ex) * cfg.fee_side
                if not p.get("has_s1_addon"):
                    fund = calc_funding(sym, p["entry_ms"], bar.close_ms, p["dir"], p["notional"])
                else:
                    orig_not = p["notional"] - p["addon_notional"]
                    fund_orig = calc_funding(sym, p["entry_ms"], bar.close_ms, p["dir"], orig_not)
                    fund_add = calc_funding(sym, p["addon_entry_ms"], bar.close_ms, p["dir"], p["addon_notional"])
                    fund = fund_orig + fund_add
                    a_gross = p["dir"] * p["addon_qty"] * (ex - p["addon_entry_px"])
                    a_fees = p["addon_qty"] * (p["addon_entry_px"] + ex) * cfg.fee_side
                    a_net = a_gross - a_fees - fund_add
                    addon_log.append({
                        "sym": sym, "source": "S1", "dir": p["dir"],
                        "entry_ms": p["addon_entry_ms"], "exit_ms": bar.close_ms,
                        "date": bar.date_str, "net_pnl": a_net,
                        "pnl_pct_eq": a_net / max(p["addon_entry_eq"], 1e-9) * 100.0,
                        "r_mult": (p["dir"] * (ex - p["addon_entry_px"])) / max(p["addon_init_dist"], 1e-9),
                        "is_loss_sl": is_sl and a_net < 0.0,
                    })
                net_pnl = gross - fees - fund
                eq += net_pnl
                total_funding += fund
                trades += 1
                pnl_by_sym[sym] = pnl_by_sym.get(sym, 0.0) + net_pnl
                trades_by_sym[sym] = trades_by_sym.get(sym, 0) + 1
                if net_pnl > 0:
                    wins += 1
                    gross_win += net_pnl
                else:
                    gross_loss += abs(net_pnl)
                    last_loss_bar[sym] = bi
                if record_details:
                    trade_log.append({
                        "sym": sym, "eng": p["eng"], "source": p["source"], "dir": p["dir"],
                        "entry_ms": p["entry_ms"], "exit_ms": bar.close_ms,
                        "date": bar.date_str, "net_pnl": net_pnl,
                        "pnl_pct_eq": net_pnl / max(p["entry_eq"], 1e-9) * 100.0,
                        "r_mult": (p["dir"] * (ex - p["entry"])) / max(p["init_dist"], 1e-9),
                        "exit_tag": exit_tag,
                        "is_loss_sl": is_sl and net_pnl < 0.0,
                        "has_s1_addon": bool(p.get("has_s1_addon", False)),
                    })

                s1_watchers.pop(sym, None)
                # 严格隔离 V6：仅原生 DC 亏损止损挂接 S2A / S2B
                if p["eng"] == "DC" and p["source"] == "NATIVE" and is_sl and net_pnl < 0.0:
                    if bcfg.enable_s2a:
                        s2a_watchers[sym] = {
                            "state": "WAIT_RECLAIM", "dir": p["dir"],
                            "b_level": p["b_level"], "b_atr": p["b_atr"],
                            "sl_bi": bi, "end_bi": bi + bcfg.k_bars,
                            "local_ext": bar.high if p["dir"] == 1 else bar.low,
                        }
                        _bump(funnel, "S2A", "armed")
                    if bcfg.enable_s2b:
                        s2b_watchers[sym] = {
                            "state": "WAIT_RECLAIM", "dir": p["dir"],
                            "b_level": p["b_level"], "b_atr": p["b_atr"],
                            "sl_bi": bi, "end_bi": bi + bcfg.k_bars,
                            "hr": math.nan,
                        }
                        _bump(funnel, "S2B", "armed")

                to_close.append(sym)
        for s in to_close:
            del open_map[s]

        # 3) 收盘盯市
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
            trips += 1

        margin_used = cur_not_close / 5.0
        dt_str = datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        daily_eq[dt_str] = mtm
        daily_free[dt_str] = max(0.0, mtm - margin_used) / max(mtm, 1e-9)
        bars_4h_eq.append(mtm)

        # 4) 收盘信号扫描
        if latched:
            continue
        native_sig_syms: Set[str] = set()
        for sym, cd in coins.items():
            if sym in open_map:
                continue
            bi = cd.idx4h.get(ts)
            if bi is None or bi < 1 or bi + 1 >= len(cd.b4h):
                continue
            x = cd.b4h[bi]
            nxt = cd.b4h[bi + 1]
            if nxt.open_ms >= end_ms:
                continue
            if x.is_wknd or nxt.is_wknd:
                # 周末错失 DC 捕捉（原生依然严禁周末下单）
                if bcfg.enable_miss and not (sym in last_sig and (bi - last_sig[sym] < 4)):
                    atr_w = cd.atr14[bi]
                    if (
                        not math.isnan(atr_w) and atr_w > 0.0 and not math.isnan(cd.e200[bi])
                        and not math.isnan(cd.hh[bi]) and not math.isnan(cd.ll[bi])
                        and not math.isnan(cd.vol_sma20[bi]) and x.volume >= cfg.dc_vol_mult * cd.vol_sma20[bi]
                        and cd.day_ready[bi]
                        and ((cfg.dc_min_adx <= 0.0) or (not math.isnan(cd.day_adx14[bi]) and cd.day_adx14[bi] >= cfg.dc_min_adx))
                    ):
                        dw = 0
                        bw = math.nan
                        if cd.day_bull[bi] and x.close > cd.hh[bi] and x.close > cd.e200[bi]:
                            dw, bw = 1, cd.hh[bi]
                        elif cd.day_bear[bi] and x.close < cd.ll[bi] and x.close < cd.e200[bi]:
                            dw, bw = -1, cd.ll[bi]
                        if dw != 0:
                            sc_w = cd.rs63[bi] if not math.isnan(cd.rs63[bi]) else 0.0
                            miss_watchers[sym] = {
                                "state": "WAIT_RETEST", "source": "MISS_WKND", "dir": dw,
                                "b_level": bw, "b_atr": atr_w,
                                "start_bi": bi, "end_bi": bi + bcfg.k_bars,
                                "hr": math.nan, "score": sc_w if dw == 1 else -sc_w,
                            }
                            _bump(funnel, "MISS_WKND", "armed")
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
            b_lvl = math.nan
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
                        d, sl, tr_a, eng, b_lvl = 1, x.close - 2.0 * atr, cfg.dc_trail_long, "DC", cd.hh[bi]
                    elif cd.day_bear[bi] and x.close < cd.ll[bi] and x.close < cd.e200[bi]:
                        d, sl, tr_a, eng, b_lvl = -1, x.close + 2.0 * atr, cfg.dc_trail_short, "DC", cd.ll[bi]
            if d == 0:
                continue

            sig_scale = get_btc_sig_scale(x.utc_key)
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
            native_sig_syms.add(sym)
            sc = cd.rs63[bi] if not math.isnan(cd.rs63[bi]) else 0.0
            if record_details:
                signal_trace.append((ts, sym, d, round(sig_scale, 6)))
            pending.append({
                "sym": sym, "eng": eng, "dir": d, "entry_ms": nxt.open_ms,
                "entry_open": nxt.open, "sl": sl, "atr": atr, "tp_mult": tp_m,
                "trail_atr": tr_a, "score": sc if d == 1 else -sc, "sig_scale": sig_scale,
                "source": "NATIVE", "b_level": b_lvl, "sig_bi": bi,
            })

        if bcfg.is_brg_off:
            continue

        # 5) 加密 BRG 状态机推进（严格仅 DC 双向，隔离 V6）
        # 5A) S1 加仓观察
        if bcfg.enable_s1 and s1_watchers:
            for sym in list(s1_watchers.keys()):
                w = s1_watchers[sym]
                if sym not in open_map or open_map[sym].get("has_s1_addon") or open_map[sym]["eng"] != "DC":
                    s1_watchers.pop(sym, None)
                    continue
                cd = coins[sym]
                bi = cd.idx4h.get(ts)
                if bi is None or bi + 1 >= len(cd.b4h):
                    continue
                if bi <= w["start_bi"] + 1:
                    continue
                if bi > w["end_bi"]:
                    _bump(funnel, "S1", "invalid")
                    s1_watchers.pop(sym, None)
                    continue
                x = cd.b4h[bi]
                nxt = cd.b4h[bi + 1]
                if nxt.open_ms >= end_ms:
                    continue
                d = w["dir"]
                bl, ba = w["b_level"], w["b_atr"]
                lo_band, hi_band = bl - bcfg.alpha_atr * ba, bl + bcfg.alpha_atr * ba
                atr = cd.atr14[bi]
                if math.isnan(atr) or atr <= 0:
                    continue
                broke = (x.low < lo_band or x.close < bl) if d == 1 else (x.high > hi_band or x.close > bl)
                if broke:
                    _bump(funnel, "S1", "invalid")
                    s1_watchers.pop(sym, None)
                    continue
                if w["state"] == "WAIT_RETEST":
                    touched = (lo_band <= x.low <= hi_band and x.close >= bl) if d == 1 else (lo_band <= x.high <= hi_band and x.close <= bl)
                    if bi < w["end_bi"] and touched:
                        w["state"] = "RETEST_HOLD"
                        w["hr"] = x.high if d == 1 else x.low
                        _bump(funnel, "S1", "retest_hold")
                elif w["state"] == "RETEST_HOLD":
                    vol_ok = not math.isnan(cd.vol_sma20[bi]) and x.volume >= cfg.dc_vol_mult * cd.vol_sma20[bi]
                    trend_ok = cd.day_ready[bi] and ((cd.day_bull[bi] and x.close > cd.e200[bi]) if d == 1 else (cd.day_bear[bi] and x.close < cd.e200[bi]))
                    trig = (x.close > w["hr"] and x.close > x.open) if d == 1 else (x.close < w["hr"] and x.close < x.open)
                    if trig and vol_ok and trend_ok and (not x.is_wknd) and (not nxt.is_wknd):
                        sc = cd.rs63[bi] if not math.isnan(cd.rs63[bi]) else 0.0
                        sl = (x.close - 2.0 * atr) if d == 1 else (x.close + 2.0 * atr)
                        pending.append({
                            "sym": sym, "eng": "DC", "dir": d, "entry_ms": nxt.open_ms,
                            "entry_open": nxt.open, "sl": sl, "atr": atr, "tp_mult": 0.0,
                            "trail_atr": cfg.dc_trail_long if d == 1 else cfg.dc_trail_short,
                            "score": sc if d == 1 else -sc, "sig_scale": get_btc_sig_scale(x.utc_key),
                            "source": "S1", "b_level": bl, "sig_bi": bi,
                        })
                        _bump(funnel, "S1", "confirm_go")
                        s1_watchers.pop(sym, None)

        # 5B) MISS（满槽 / 跳空 / 周末）
        if bcfg.enable_miss and miss_watchers:
            for sym in list(miss_watchers.keys()):
                w = miss_watchers[sym]
                src = w["source"]
                if sym in open_map or sym in native_sig_syms:
                    _bump(funnel, src, "invalid")
                    miss_watchers.pop(sym, None)
                    continue
                cd = coins[sym]
                bi = cd.idx4h.get(ts)
                if bi is None or bi + 1 >= len(cd.b4h):
                    continue
                if bi <= w["start_bi"]:
                    continue
                if bi > w["end_bi"]:
                    _bump(funnel, src, "invalid")
                    miss_watchers.pop(sym, None)
                    continue
                x = cd.b4h[bi]
                nxt = cd.b4h[bi + 1]
                if nxt.open_ms >= end_ms:
                    continue
                d = w["dir"]
                bl, ba = w["b_level"], w["b_atr"]
                lo_band, hi_band = bl - bcfg.alpha_atr * ba, bl + bcfg.alpha_atr * ba
                atr = cd.atr14[bi]
                if math.isnan(atr) or atr <= 0:
                    continue
                broke = (x.low < lo_band or x.close < bl) if d == 1 else (x.high > hi_band or x.close > bl)
                if broke:
                    _bump(funnel, src, "invalid")
                    miss_watchers.pop(sym, None)
                    continue
                if w["state"] == "WAIT_RETEST":
                    touched = (lo_band <= x.low <= hi_band and x.close >= bl) if d == 1 else (lo_band <= x.high <= hi_band and x.close <= bl)
                    if bi < w["end_bi"] and touched:
                        w["state"] = "RETEST_HOLD"
                        w["hr"] = x.high if d == 1 else x.low
                        _bump(funnel, src, "retest_hold")
                elif w["state"] == "RETEST_HOLD":
                    vol_ok = not math.isnan(cd.vol_sma20[bi]) and x.volume >= cfg.dc_vol_mult * cd.vol_sma20[bi]
                    trend_ok = cd.day_ready[bi] and ((cd.day_bull[bi] and x.close > cd.e200[bi]) if d == 1 else (cd.day_bear[bi] and x.close < cd.e200[bi]))
                    cool_ok = (sym not in last_sig) or (bi - last_sig[sym] >= 4)
                    trig = (x.close > w["hr"] and x.close > x.open) if d == 1 else (x.close < w["hr"] and x.close < x.open)
                    if trig and vol_ok and trend_ok and cool_ok and (not x.is_wknd) and (not nxt.is_wknd):
                        sc = cd.rs63[bi] if not math.isnan(cd.rs63[bi]) else 0.0
                        sl = (x.close - 2.0 * atr) if d == 1 else (x.close + 2.0 * atr)
                        pending.append({
                            "sym": sym, "eng": "DC", "dir": d, "entry_ms": nxt.open_ms,
                            "entry_open": nxt.open, "sl": sl, "atr": atr, "tp_mult": 0.0,
                            "trail_atr": cfg.dc_trail_long if d == 1 else cfg.dc_trail_short,
                            "score": sc if d == 1 else -sc, "sig_scale": get_btc_sig_scale(x.utc_key),
                            "source": src, "b_level": bl, "sig_bi": bi,
                        })
                        _bump(funnel, src, "confirm_go")
                        miss_watchers.pop(sym, None)

        # 5C) S2A（DC 亏损扫损后直接放量回收）
        if bcfg.enable_s2a and s2a_watchers:
            for sym in list(s2a_watchers.keys()):
                w = s2a_watchers[sym]
                if sym in open_map or sym in native_sig_syms:
                    _bump(funnel, "S2A", "invalid")
                    s2a_watchers.pop(sym, None)
                    continue
                cd = coins[sym]
                bi = cd.idx4h.get(ts)
                if bi is None or bi + 1 >= len(cd.b4h):
                    continue
                if bi <= w["sl_bi"]:
                    continue
                if bi > w["end_bi"]:
                    _bump(funnel, "S2A", "invalid")
                    s2a_watchers.pop(sym, None)
                    continue
                x = cd.b4h[bi]
                nxt = cd.b4h[bi + 1]
                if nxt.open_ms >= end_ms:
                    continue
                d = w["dir"]
                bl = w["b_level"]
                atr = cd.atr14[bi]
                if math.isnan(atr) or atr <= 0:
                    continue
                vol_ok = not math.isnan(cd.vol_sma20[bi]) and x.volume >= cfg.dc_vol_mult * cd.vol_sma20[bi]
                trend_ok = cd.day_ready[bi] and ((cd.day_bull[bi] and x.close > cd.e200[bi]) if d == 1 else (cd.day_bear[bi] and x.close < cd.e200[bi]))
                cool_ok = (sym not in last_sig) or (bi - last_sig[sym] >= 4)
                prev_ext = w["local_ext"]
                trig = (x.close > bl and x.close > x.open and x.close > prev_ext) if d == 1 else (x.close < bl and x.close < x.open and x.close < prev_ext)
                if trig and vol_ok and trend_ok and cool_ok and (not x.is_wknd) and (not nxt.is_wknd):
                    sc = cd.rs63[bi] if not math.isnan(cd.rs63[bi]) else 0.0
                    sl = (x.close - 2.0 * atr) if d == 1 else (x.close + 2.0 * atr)
                    pending.append({
                        "sym": sym, "eng": "DC", "dir": d, "entry_ms": nxt.open_ms,
                        "entry_open": nxt.open, "sl": sl, "atr": atr, "tp_mult": 0.0,
                        "trail_atr": cfg.dc_trail_long if d == 1 else cfg.dc_trail_short,
                        "score": sc if d == 1 else -sc, "sig_scale": get_btc_sig_scale(x.utc_key),
                        "source": "S2A", "b_level": bl, "sig_bi": bi,
                    })
                    _bump(funnel, "S2A", "confirm_go")
                    s2a_watchers.pop(sym, None)
                else:
                    w["local_ext"] = max(prev_ext, x.high) if d == 1 else min(prev_ext, x.low)

        # 5D) S2B（DC 亏损扫损后：先回收 B → 再回踩守住 → 二次突破）
        if bcfg.enable_s2b and s2b_watchers:
            for sym in list(s2b_watchers.keys()):
                w = s2b_watchers[sym]
                if sym in open_map or sym in native_sig_syms:
                    _bump(funnel, "S2B", "invalid")
                    s2b_watchers.pop(sym, None)
                    continue
                cd = coins[sym]
                bi = cd.idx4h.get(ts)
                if bi is None or bi + 1 >= len(cd.b4h):
                    continue
                if bi <= w["sl_bi"]:
                    continue
                if bi > w["end_bi"]:
                    _bump(funnel, "S2B", "invalid")
                    s2b_watchers.pop(sym, None)
                    continue
                x = cd.b4h[bi]
                nxt = cd.b4h[bi + 1]
                if nxt.open_ms >= end_ms:
                    continue
                d = w["dir"]
                bl, ba = w["b_level"], w["b_atr"]
                lo_band, hi_band = bl - bcfg.alpha_atr * ba, bl + bcfg.alpha_atr * ba
                atr = cd.atr14[bi]
                if math.isnan(atr) or atr <= 0:
                    continue

                if w["state"] == "WAIT_RECLAIM":
                    recl = (x.close >= bl) if d == 1 else (x.close <= bl)
                    if recl:
                        _bump(funnel, "S2B", "reclaimed")
                        in_band = (lo_band <= x.low <= hi_band) if d == 1 else (lo_band <= x.high <= hi_band)
                        if bi < w["end_bi"] and in_band:
                            w["state"] = "RETEST_HOLD"
                            w["hr"] = x.high if d == 1 else x.low
                            _bump(funnel, "S2B", "retest_hold")
                        else:
                            w["state"] = "RECLAIMED"
                elif w["state"] == "RECLAIMED":
                    lost = (x.close < lo_band) if d == 1 else (x.close > hi_band)
                    if lost:
                        _bump(funnel, "S2B", "invalid")
                        s2b_watchers.pop(sym, None)
                    else:
                        touched = (lo_band <= x.low <= hi_band and x.close >= bl) if d == 1 else (lo_band <= x.high <= hi_band and x.close <= bl)
                        if bi < w["end_bi"] and touched:
                            w["state"] = "RETEST_HOLD"
                            w["hr"] = x.high if d == 1 else x.low
                            _bump(funnel, "S2B", "retest_hold")
                elif w["state"] == "RETEST_HOLD":
                    broke = (x.low < lo_band or x.close < bl) if d == 1 else (x.high > hi_band or x.close > bl)
                    if broke:
                        _bump(funnel, "S2B", "invalid")
                        s2b_watchers.pop(sym, None)
                    else:
                        vol_ok = not math.isnan(cd.vol_sma20[bi]) and x.volume >= cfg.dc_vol_mult * cd.vol_sma20[bi]
                        trend_ok = cd.day_ready[bi] and ((cd.day_bull[bi] and x.close > cd.e200[bi]) if d == 1 else (cd.day_bear[bi] and x.close < cd.e200[bi]))
                        cool_ok = (sym not in last_sig) or (bi - last_sig[sym] >= 4)
                        trig = (x.close > w["hr"] and x.close > x.open) if d == 1 else (x.close < w["hr"] and x.close < x.open)
                        if trig and vol_ok and trend_ok and cool_ok and (not x.is_wknd) and (not nxt.is_wknd):
                            sc = cd.rs63[bi] if not math.isnan(cd.rs63[bi]) else 0.0
                            sl = (x.close - 2.0 * atr) if d == 1 else (x.close + 2.0 * atr)
                            pending.append({
                                "sym": sym, "eng": "DC", "dir": d, "entry_ms": nxt.open_ms,
                                "entry_open": nxt.open, "sl": sl, "atr": atr, "tp_mult": 0.0,
                                "trail_atr": cfg.dc_trail_long if d == 1 else cfg.dc_trail_short,
                                "score": sc if d == 1 else -sc, "sig_scale": get_btc_sig_scale(x.utc_key),
                                "source": "S2B", "b_level": bl, "sig_bi": bi,
                            })
                            _bump(funnel, "S2B", "confirm_go")
                            s2b_watchers.pop(sym, None)

    d_dates = sorted(daily_eq.keys())
    d_eq = [daily_eq[d] for d in d_dates]
    summary = summarize_curve(d_dates, d_eq, bars_per_year=365.25)
    summary.update({
        "code": cfg.code,
        "trades": trades,
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "profit_factor": round(gross_win / max(gross_loss, 1e-9), 2),
        "trips": trips,
        "net_funding_usd": round(total_funding, 2),
        "funnel": funnel,
        "pnl_by_sym": {k: round(v, 2) for k, v in pnl_by_sym.items()},
        "trades_by_sym": trades_by_sym,
        "_dates": d_dates,
        "_eq": d_eq,
        "_free_frac": [daily_free[d] for d in d_dates],
        "_4h_eq": bars_4h_eq,
        "_trade_log": trade_log,
        "_addon_log": addon_log,
        "_signal_trace": signal_trace,
    })
    return summary


# ── 3. 诊断统计与配对 5,000 次耦合块抽样 ──────────────────────────────────────


def summarize_source_stats(
    trade_log: List[Dict[str, Any]],
    addon_log: List[Dict[str, Any]],
    pnl_key: str = "pnl_pct_eq",
) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for t in trade_log:
        groups.setdefault(t.get("source", "NATIVE"), []).append(t)
    for a in addon_log:
        groups.setdefault("S1_ADDON", []).append(a)
    for src, rows in groups.items():
        n = len(rows)
        vals = [float(r[pnl_key]) for r in rows]
        wins = sum(1 for v in vals if v > 0)
        gw = sum(v for v in vals if v > 0)
        gl = sum(abs(v) for v in vals if v < 0)
        loss_sl = sum(1 for r in rows if r.get("is_loss_sl", False))
        # 剔除自身盈利前 5% 后的净贡献
        ranked = sorted(vals, reverse=True)
        k_top = max(1, math.ceil(n * 0.05)) if n > 0 else 0
        ex_top5_sum = sum(ranked[k_top:]) if n > 0 else 0.0
        out[src] = {
            "trades": n,
            "win_rate_pct": round(wins / max(1, n) * 100.0, 1),
            "pf": round(gw / max(gl, 1e-9), 2),
            "sum_pnl_pct_eq": round(sum(vals), 2),
            "avg_pnl_pct_eq": round(sum(vals) / max(1, n), 3),
            "avg_r": round(sum(float(r.get("r_mult", 0.0)) for r in rows) / max(1, n), 3),
            "repeat_loss_sl_pct": round(loss_sl / max(1, n) * 100.0, 1),
            "ex_top5_sum_pct_eq": round(ex_top5_sum, 2),
        }
    return out


def displaced_trades_stats(
    base_log: List[Dict[str, Any]],
    cand_log: List[Dict[str, Any]],
    key_field: str = "entry_ds",
    pnl_field: str = "pnl_pct_eq",
) -> Dict[str, Any]:
    cand_keys = {(t["sym"], t[key_field]) for t in cand_log if t.get("source", "NATIVE") == "NATIVE"}
    base_ranked = sorted(base_log, key=lambda t: float(t[pnl_field]), reverse=True)
    top_n = max(1, math.ceil(len(base_ranked) * 0.05)) if base_ranked else 0
    top_keys = {(t["sym"], t[key_field]) for t in base_ranked[:top_n]}
    displaced = [t for t in base_log if (t["sym"], t[key_field]) not in cand_keys]
    disp_top5 = sum(1 for t in displaced if (t["sym"], t[key_field]) in top_keys)
    return {
        "count": len(displaced),
        "sum_pnl_pct_eq": round(sum(float(t[pnl_field]) for t in displaced), 2),
        "displaced_top5_cnt": disp_top5,
    }


def top5_native_protection(
    base_log: List[Dict[str, Any]],
    cand_log: List[Dict[str, Any]],
    key_field: str = "entry_ds",
    pnl_field: str = "pnl_pct_eq",
) -> Dict[str, Any]:
    if not base_log:
        return {"top_n": 0, "matched": 0, "base_sum_pct": 0.0, "cand_sum_pct": 0.0, "chg_pct": 0.0, "pass_5pct": True}
    ranked = sorted(base_log, key=lambda t: float(t[pnl_field]), reverse=True)
    top_n = max(1, math.ceil(len(ranked) * 0.05))
    top_base = ranked[:top_n]
    cand_map = {(t["sym"], t[key_field]): t for t in cand_log if t.get("source", "NATIVE") == "NATIVE"}
    base_sum = sum(float(t[pnl_field]) for t in top_base)
    cand_sum = 0.0
    matched = 0
    for bt in top_base:
        ct = cand_map.get((bt["sym"], bt[key_field]))
        if ct is not None:
            cand_sum += float(ct[pnl_field])
            matched += 1
    chg_pct = ((cand_sum - base_sum) / abs(base_sum) * 100.0) if abs(base_sum) > 1e-9 else 0.0
    return {
        "top_n": top_n,
        "matched": matched,
        "base_sum_pct": round(base_sum, 2),
        "cand_sum_pct": round(cand_sum, 2),
        "chg_pct": round(chg_pct, 2),
        "pass_5pct": chg_pct >= -5.0,
    }


def brg_ex_top5_positive(
    cand_trade_log: List[Dict[str, Any]],
    cand_addon_log: List[Dict[str, Any]],
) -> Dict[str, Any]:
    vals = [float(t["pnl_pct_eq"]) for t in cand_trade_log if t.get("source", "NATIVE") != "NATIVE"]
    vals.extend(float(a["pnl_pct_eq"]) for a in cand_addon_log)
    if not vals:
        return {"brg_trades": 0, "sum_pct_eq": 0.0, "ex_top5_sum_pct_eq": 0.0, "pass_ex_top5": True}
    ranked = sorted(vals, reverse=True)
    k = max(1, math.ceil(len(ranked) * 0.05))
    ex_sum = sum(ranked[k:])
    return {
        "brg_trades": len(vals),
        "sum_pct_eq": round(sum(vals), 2),
        "ex_top5_sum_pct_eq": round(ex_sum, 2),
        "pass_ex_top5": ex_sum > 0.0,
    }


def paired_coupled_bootstrap_5000(
    base_paired: List[Tuple[str, float, float, float, float]],
    cand_paired: List[Tuple[str, float, float, float, float]],
    runs: int = 5000,
    seed: int = 20261213,
) -> Dict[str, Any]:
    """完全同种子同日历块序列配对抽样（NumPy 沿 5,000 条路径向量化，数学与逐日标量版完全等价）。"""
    import numpy as np

    n = min(len(base_paired), len(cand_paired))
    rnd = random.Random(seed)
    block_days = 30
    horizon_days = 1825
    yrs = horizon_days / 365.25
    max_k = max(1, n - block_days)

    # 与标量版完全相同的种子与块索引序列
    n_blocks = (horizon_days + block_days - 1) // block_days
    starts = np.empty((runs, n_blocks), dtype=np.int64)
    for r in range(runs):
        for b in range(n_blocks):
            starts[r, b] = rnd.randrange(0, max_k)
    offsets = np.arange(block_days, dtype=np.int64)[None, None, :]
    day_idx = (starts[:, :, None] + offsets).reshape(runs, -1)[:, :horizon_days]

    def sim_all(paired: List[Tuple[str, float, float, float, float]]) -> Tuple[Any, Any, Any, Any]:
        ru_src = np.array([x[1] for x in paired[:n]], dtype=np.float64)
        rc_src = np.array([x[3] for x in paired[:n]], dtype=np.float64)
        ru_mat = ru_src[day_idx]
        rc_mat = rc_src[day_idx]

        us_val = np.full(runs, 0.65, dtype=np.float64)
        cr_val = np.full(runs, 0.35, dtype=np.float64)
        us_nav = np.ones(runs, dtype=np.float64)
        us_pk = np.ones(runs, dtype=np.float64)
        cr_nav = np.ones(runs, dtype=np.float64)
        cr_pk = np.ones(runs, dtype=np.float64)
        tot_pk = np.ones(runs, dtype=np.float64)
        max_dd = np.zeros(runs, dtype=np.float64)
        max_u = np.zeros(runs, dtype=np.float64)
        max_c = np.zeros(runs, dtype=np.float64)

        for t in range(horizon_days):
            dd_u = np.where(us_pk > 0.0, (us_pk - us_nav) / us_pk, 0.0)
            um = np.where(dd_u >= 0.22, 0.35, np.where(dd_u >= 0.15, 0.65, 1.0))
            dd_c = np.where(cr_pk > 0.0, (cr_pk - cr_nav) / cr_pk, 0.0)
            cm = np.where(dd_c >= 0.28, 0.35, np.where(dd_c >= 0.18, 0.65, 1.0))

            fu = np.maximum(0.01, 1.0 + ru_mat[:, t] * um)
            fc = np.maximum(0.01, 1.0 + rc_mat[:, t] * cm)
            us_val *= fu
            cr_val *= fc
            us_nav *= fu
            cr_nav *= fc
            np.maximum(us_pk, us_nav, out=us_pk)
            np.maximum(cr_pk, cr_nav, out=cr_pk)

            cur_u = (us_pk - us_nav) / us_pk * 100.0
            cur_c = (cr_pk - cr_nav) / cr_pk * 100.0
            np.maximum(max_u, cur_u, out=max_u)
            np.maximum(max_c, cur_c, out=max_c)

            tot = us_val + cr_val
            cr_w = np.where(tot > 1e-9, cr_val / np.maximum(tot, 1e-12), 0.35)
            need_rb = (tot > 1e-9) & (np.abs(cr_w - 0.35) >= 0.08)
            if np.any(need_rb):
                diff_c = cr_val - tot * 0.35
                amt = np.minimum(np.abs(diff_c), tot * 0.15)
                fee = amt * 0.0005
                pos = need_rb & (diff_c > 0.0)
                neg = need_rb & (diff_c <= 0.0)
                cr_val = np.where(pos, cr_val - amt, np.where(neg, cr_val + amt - fee, cr_val))
                us_val = np.where(pos, us_val + amt - fee, np.where(neg, us_val - amt, us_val))
                tot = us_val + cr_val

            np.maximum(tot_pk, tot, out=tot_pk)
            dd = np.where(tot_pk > 0.0, (tot_pk - tot) / tot_pk, 0.0)
            np.maximum(max_dd, dd, out=max_dd)

        return tot, max_dd * 100.0, (max_u >= 35.0), (max_c >= 40.0)

    bt, bdd, but, bct = sim_all(base_paired)
    ct, cdd, cut, cct = sim_all(cand_paired)

    b_cagrs = np.sort((np.power(bt, 1.0 / yrs) - 1.0) * 100.0)
    c_cagrs = np.sort((np.power(ct, 1.0 / yrs) - 1.0) * 100.0)
    b_dds = np.sort(bdd)
    c_dds = np.sort(cdd)
    i95 = int(0.95 * runs)
    i99 = int(0.99 * runs)
    b_ut = int(np.sum(but))
    b_ct = int(np.sum(bct))
    b_any = int(np.sum(but | bct))
    c_ut = int(np.sum(cut))
    c_ct = int(np.sum(cct))
    c_any = int(np.sum(cut | cct))
    win_cnt = int(np.sum(ct > bt))
    return {
        "base_med_cagr": round(float(b_cagrs[runs // 2]), 2),
        "cand_med_cagr": round(float(c_cagrs[runs // 2]), 2),
        "base_p95_dd": round(float(b_dds[i95]), 2),
        "cand_p95_dd": round(float(c_dds[i95]), 2),
        "base_p99_dd": round(float(b_dds[i99]), 2),
        "cand_p99_dd": round(float(c_dds[i99]), 2),
        "d_p99_dd": round(float(c_dds[i99] - b_dds[i99]), 2),
        "base_us_trip_pct": round(b_ut / runs * 100.0, 2),
        "cand_us_trip_pct": round(c_ut / runs * 100.0, 2),
        "base_cr_trip_pct": round(b_ct / runs * 100.0, 2),
        "cand_cr_trip_pct": round(c_ct / runs * 100.0, 2),
        "base_any_trip_pct": round(b_any / runs * 100.0, 2),
        "cand_any_trip_pct": round(c_any / runs * 100.0, 2),
        "d_any_trip_pct": round((c_any - b_any) / runs * 100.0, 2),
        "paired_win_prob_pct": round(win_cnt / runs * 100.0, 2),
    }


def main() -> None:
    t0 = time.time()
    print("[1/7] 加载美股 27Y 与加密多周期洁净室数据...", flush=True)
    all_us = load_all_clean_us_data()
    qqq = all_us["QQQUSDT"]
    spy = all_us["SPYUSDT"]
    vix = all_us["VIX"]
    reg, sh_map = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)
    pools = make_us_pools(all_us)
    cr_bundle = load_crypto_bundle()

    ms_2018 = int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    def make_us_cfg(code: str, *, fee: float = 0.0005, slip: float = 0.0005, dd_throttle: bool = True, pit: bool = False) -> CleanUsCfg:
        return CleanUsCfg(
            code=code, tilt_mode="RS_MILD", sector_scales=(1.0, 0.80, 0.60),
            pit_mode="PIT_TOP30_DV_ANNUAL" if pit else "NONE",
            dd_throttle=dd_throttle, fee_side=fee, slip_side=slip,
        )

    def make_cr_cfg(code: str, *, sl_slip: float = 0.0020, fee: float = 0.0005, extra_exit_slip: float = 0.0, dd_throttle: bool = True, oos: bool = False) -> CleanCryptoCfg:
        return CleanCryptoCfg(
            code=code, risk_pct=0.0143, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70,
            short_risk_mult=0.85, sl_slip=sl_slip, fee_side=fee, extra_all_exit_slip=extra_exit_slip,
            dd_throttle=dd_throttle, dc_be_r=0.0, synthetic_8h_fund_rate=0.0001 if oos else None,
        )

    # ── 1) 基线与 A1_US_150 1:1 零误差校验 ──
    print("[2/7] 执行基线与 A1_US_150 1:1 零误差断言...", flush=True)
    for p in US_POOLS:
        uc = make_us_cfg(f"CHK_{p}", pit=(p == "PIT_TOP30_27Y"))
        ref = run_clean_us(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END)
        got = run_us_brg(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END, BrgCfg())
        err = max(abs(a - b) for a, b in zip(ref["_eq"], got["_eq"]))
        assert err == 0.0 and ref["trades"] == got["trades"] and ref["trips"] == got["trips"], (p, err)

        ref_a1 = run_us_a1_h1(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END, a1_cap_mult=1.50)
        got_a1 = run_us_brg(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END, BrgCfg(a1_cap_mult=1.50))
        err_a1 = max(abs(a - b) for a, b in zip(ref_a1["_eq"], got_a1["_eq"]))
        assert err_a1 == 0.0 and ref_a1["trades"] == got_a1["trades"], (f"A1_{p}", err_a1)

    for is_oos, key_c, s_ms in ((False, "coins_main", ms_2021), (True, "coins_oos", ms_2018)):
        cc = make_cr_cfg("CHK_CR", oos=is_oos)
        ba = cr_bundle["btc_atrp_oos"] if is_oos else cr_bundle["btc_atrp_main"]
        fd = {} if is_oos else cr_bundle["funding_main"]
        ref_c = run_clean_crypto(cr_bundle[key_c], ba, fd, s_ms, ms_2021 if is_oos else ms_2027, cc)
        got_c = run_crypto_brg(cr_bundle[key_c], ba, fd, s_ms, ms_2021 if is_oos else ms_2027, cc, BrgCfg())
        err_c = max(abs(a - b) for a, b in zip(ref_c["_eq"], got_c["_eq"]))
        assert err_c == 0.0 and ref_c["trades"] == got_c["trades"] and ref_c["trips"] == got_c["trips"], (key_c, err_c)
    print("   ✅ 美股四池 + A1_US_150 + 加密主段/OOS 基线误差严格 == 0.0")

    # ── 2) 双截点物理截断零前瞻校验 ──
    print("[3/7] 执行美股/加密双截点物理截断零未来函数校验...", flush=True)
    trunc_checks: Dict[str, Any] = {}
    for cut in ("2012-12-31", "2022-06-30"):
        all_cut = load_all_clean_us_data(max_date_inclusive=cut)
        r_cut, sh_cut = build_clean_us_macro(all_cut["QQQUSDT"], all_cut["VIX"], vix_thr=28.0)
        spy_cut = build_clean_spy_r63(all_cut["SPYUSDT"])
        p_cut = make_us_pools(all_cut)["PIT_TOP30_27Y"]
        for tag, bc in (
            ("2A", BrgCfg(enable_s1=True, enable_s2a=True, enable_miss=True, a1_cap_mult=1.50)),
            ("2B", BrgCfg(enable_s1=True, enable_s2b=True, enable_miss=True, a1_cap_mult=1.50)),
        ):
            full_u = run_us_brg(pools["PIT_TOP30_27Y"], qqq, reg, sh_map, spy63, make_us_cfg("F", pit=True), "2000-01-01", US_END, bc)
            cut_u = run_us_brg(p_cut, all_cut["QQQUSDT"], r_cut, sh_cut, spy_cut, make_us_cfg("C", pit=True), "2000-01-01", cut, bc)
            fm = dict(zip(full_u["_dates"], full_u["_eq"]))
            max_e = max(abs(fm[d] - v) for d, v in zip(cut_u["_dates"], cut_u["_eq"]))
            assert max_e == 0.0, (cut, tag, max_e)
            trunc_checks[f"US_PIT_{tag}@{cut}"] = {"max_eq_err": max_e, "days": len(cut_u["_dates"])}

    for cut in ("2023-06-30", "2024-12-31"):
        cb_cut = load_crypto_bundle(max_date_inclusive=cut)
        cut_end_ms = int(datetime.strptime(cut, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) + 86400000
        for tag, bc in (
            ("2A", BrgCfg(enable_s1=True, enable_s2a=True, enable_miss=True)),
            ("2B", BrgCfg(enable_s1=True, enable_s2b=True, enable_miss=True)),
        ):
            full_c = run_crypto_brg(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg("F"), bc)
            cut_c = run_crypto_brg(cb_cut["coins_main"], cb_cut["btc_atrp_main"], cb_cut["funding_main"], ms_2021, cut_end_ms, make_cr_cfg("C"), bc)
            fm = dict(zip(full_c["_dates"], full_c["_eq"]))
            max_e = max(abs(fm[d] - v) for d, v in zip(cut_c["_dates"], cut_c["_eq"]))
            assert max_e == 0.0, (cut, tag, max_e)
            trunc_checks[f"CR_{tag}@{cut}"] = {"max_eq_err": max_e, "days": len(cut_c["_dates"])}
    print("   ✅ 美股与加密双截点（2A & 2B）物理截断误差全部严格 == 0.0")

    # ── 3) 缓存基础美股/加密运行器 ──
    def run_us_all_pools(label: str, bc: BrgCfg, *, fee: float = 0.0005, slip: float = 0.0005, dd_throttle: bool = True, details: bool = False) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for p in US_POOLS:
            out[p] = run_us_brg(
                pools[p], qqq, reg, sh_map, spy63,
                make_us_cfg(label, fee=fee, slip=slip, dd_throttle=dd_throttle, pit=(p == "PIT_TOP30_27Y")),
                US_START[p], US_END, bc, record_details=details,
            )
        return out

    def run_cr_pair(label: str, bc: BrgCfg, *, sl_slip: float = 0.0020, extra_exit_slip: float = 0.0, dd_throttle: bool = True, details: bool = False) -> Dict[str, Any]:
        c_main = run_crypto_brg(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg(label, sl_slip=sl_slip, extra_exit_slip=extra_exit_slip, dd_throttle=dd_throttle, oos=False), bc, record_details=details)
        c_oos = run_crypto_brg(cr_bundle["coins_oos"], cr_bundle["btc_atrp_oos"], {}, ms_2018, ms_2021, make_cr_cfg(label, sl_slip=sl_slip, extra_exit_slip=extra_exit_slip, dd_throttle=dd_throttle, oos=True), bc, record_details=details)
        sp_d, sp_e, sp_f = clean_splice_crypto(c_oos, c_main)
        sp_sum = summarize_curve(sp_d, sp_e, bars_per_year=365.25)
        sp_sum.update({"_dates": sp_d, "_eq": sp_e, "_free_frac": sp_f})
        return {"main": c_main, "oos": c_oos, "splice_89": sp_sum}

    def calc_joint_set(us_res: Dict[str, Dict[str, Any]], cr_res: Dict[str, Any]) -> Dict[str, Any]:
        j_q4_59 = run_clean_joint(us_res["Q4_NEW34"]["_dates"], us_res["Q4_NEW34"]["_eq"], us_res["Q4_NEW34"]["_idle_frac"], cr_res["main"]["_dates"], cr_res["main"]["_eq"], cr_res["main"]["_free_frac"], start_date="2021-01-01", rebalance_mode="H5B", target_cr_w=0.35, drift_band=0.08, max_transfer_pct=0.15)
        j_pit_59 = run_clean_joint(us_res["PIT_TOP30_27Y"]["_dates"], us_res["PIT_TOP30_27Y"]["_eq"], us_res["PIT_TOP30_27Y"]["_idle_frac"], cr_res["main"]["_dates"], cr_res["main"]["_eq"], cr_res["main"]["_free_frac"], start_date="2021-01-01", rebalance_mode="H5B", target_cr_w=0.35, drift_band=0.08, max_transfer_pct=0.15)
        j_q4_89 = run_clean_joint(us_res["Q4_NEW34"]["_dates"], us_res["Q4_NEW34"]["_eq"], us_res["Q4_NEW34"]["_idle_frac"], cr_res["splice_89"]["_dates"], cr_res["splice_89"]["_eq"], cr_res["splice_89"]["_free_frac"], start_date="2018-01-01", rebalance_mode="H5B", target_cr_w=0.35, drift_band=0.08, max_transfer_pct=0.15)
        j_pit_89 = run_clean_joint(us_res["PIT_TOP30_27Y"]["_dates"], us_res["PIT_TOP30_27Y"]["_eq"], us_res["PIT_TOP30_27Y"]["_idle_frac"], cr_res["splice_89"]["_dates"], cr_res["splice_89"]["_eq"], cr_res["splice_89"]["_free_frac"], start_date="2018-01-01", rebalance_mode="H5B", target_cr_w=0.35, drift_band=0.08, max_transfer_pct=0.15)
        return {"Q4_59": j_q4_59, "PIT_59": j_pit_59, "Q4_89": j_q4_89, "PIT_89": j_pit_89}

    # ── 4) 中心点全量实验矩阵 ──
    print("[4/7] 运行中心点 (K=10, α=0.50) 全量单变量、组合与 A1 交互实验...", flush=True)
    us_variants_cfg: Dict[str, BrgCfg] = {
        "BASE": BrgCfg(),
        "A1_ONLY": BrgCfg(a1_cap_mult=1.50),
        "US_S1": BrgCfg(enable_s1=True),
        "US_S2A": BrgCfg(enable_s2a=True),
        "US_S2B": BrgCfg(enable_s2b=True),
        "US_MISS": BrgCfg(enable_miss=True),
        "US_S1_S2A": BrgCfg(enable_s1=True, enable_s2a=True),
        "US_S1_S2B": BrgCfg(enable_s1=True, enable_s2b=True),
        "US_ALL_2A": BrgCfg(enable_s1=True, enable_s2a=True, enable_miss=True),
        "US_ALL_2B": BrgCfg(enable_s1=True, enable_s2b=True, enable_miss=True),
        "A1_US_S1": BrgCfg(enable_s1=True, a1_cap_mult=1.50),
        "A1_US_S2A": BrgCfg(enable_s2a=True, a1_cap_mult=1.50),
        "A1_US_S2B": BrgCfg(enable_s2b=True, a1_cap_mult=1.50),
        "A1_US_MISS": BrgCfg(enable_miss=True, a1_cap_mult=1.50),
        "A1_US_ALL_2A": BrgCfg(enable_s1=True, enable_s2a=True, enable_miss=True, a1_cap_mult=1.50),
        "A1_US_ALL_2B": BrgCfg(enable_s1=True, enable_s2b=True, enable_miss=True, a1_cap_mult=1.50),
    }
    cr_variants_cfg: Dict[str, BrgCfg] = {
        "BASE": BrgCfg(),
        "CR_S1": BrgCfg(enable_s1=True),
        "CR_S2A": BrgCfg(enable_s2a=True),
        "CR_S2B": BrgCfg(enable_s2b=True),
        "CR_MISS": BrgCfg(enable_miss=True),
        "CR_ALL_2A": BrgCfg(enable_s1=True, enable_s2a=True, enable_miss=True),
        "CR_ALL_2B": BrgCfg(enable_s1=True, enable_s2b=True, enable_miss=True),
    }

    us_runs = {k: run_us_all_pools(k, v, details=True) for k, v in us_variants_cfg.items()}
    cr_runs = {k: run_cr_pair(k, v, details=True) for k, v in cr_variants_cfg.items()}
    us_noh1 = {k: run_us_all_pools(f"{k}_NOH1", v, dd_throttle=False) for k, v in us_variants_cfg.items()}
    cr_noh1 = {k: run_cr_pair(f"{k}_NOH1", v, dd_throttle=False) for k, v in cr_variants_cfg.items()}

    combo_map: List[Tuple[str, str, str]] = [
        ("BASE", "BASE", "BASE"),
        ("A1_ONLY", "A1_ONLY", "BASE"),
        ("US_S1", "US_S1", "BASE"),
        ("US_S2A", "US_S2A", "BASE"),
        ("US_S2B", "US_S2B", "BASE"),
        ("US_MISS", "US_MISS", "BASE"),
        ("US_S1_S2A", "US_S1_S2A", "BASE"),
        ("US_S1_S2B", "US_S1_S2B", "BASE"),
        ("US_ALL_2A", "US_ALL_2A", "BASE"),
        ("US_ALL_2B", "US_ALL_2B", "BASE"),
        ("CR_S1", "BASE", "CR_S1"),
        ("CR_S2A", "BASE", "CR_S2A"),
        ("CR_S2B", "BASE", "CR_S2B"),
        ("CR_MISS", "BASE", "CR_MISS"),
        ("CR_ALL_2A", "BASE", "CR_ALL_2A"),
        ("CR_ALL_2B", "BASE", "CR_ALL_2B"),
        ("BOTH_S1", "US_S1", "CR_S1"),
        ("BOTH_S2A", "US_S2A", "CR_S2A"),
        ("BOTH_S2B", "US_S2B", "CR_S2B"),
        ("BOTH_MISS", "US_MISS", "CR_MISS"),
        ("BOTH_ALL_2A", "US_ALL_2A", "CR_ALL_2A"),
        ("BOTH_ALL_2B", "US_ALL_2B", "CR_ALL_2B"),
        ("A1_US_S1", "A1_US_S1", "BASE"),
        ("A1_US_S2A", "A1_US_S2A", "BASE"),
        ("A1_US_S2B", "A1_US_S2B", "BASE"),
        ("A1_US_MISS", "A1_US_MISS", "BASE"),
        ("A1_US_ALL_2A", "A1_US_ALL_2A", "BASE"),
        ("A1_US_ALL_2B", "A1_US_ALL_2B", "BASE"),
    ]

    joints: Dict[str, Dict[str, Any]] = {}
    joints_noh1: Dict[str, Dict[str, Any]] = {}
    for name, uk, ck in combo_map:
        joints[name] = calc_joint_set(us_runs[uk], cr_runs[ck])
        joints_noh1[name] = calc_joint_set(us_noh1[uk], cr_noh1[ck])

    # ── 5) 9 组参数高原网格 ──
    print("[5/7] 运行 9 组参数高原网格 (K∈{5,10,15} × α∈{0.25,0.50,0.75})...", flush=True)
    plateau: Dict[str, Dict[str, Any]] = {}
    base_j_q4 = joints["BASE"]["Q4_59"]
    base_j_pit = joints["BASE"]["PIT_59"]

    for mod, cfg_fn, is_us, has_alpha in (
        ("US_S1", lambda k, a: BrgCfg(enable_s1=True, k_bars=k, alpha_atr=a), True, True),
        ("US_S2A", lambda k, a: BrgCfg(enable_s2a=True, k_bars=k, alpha_atr=a), True, False),
        ("US_S2B", lambda k, a: BrgCfg(enable_s2b=True, k_bars=k, alpha_atr=a), True, True),
        ("US_MISS", lambda k, a: BrgCfg(enable_miss=True, k_bars=k, alpha_atr=a), True, True),
        ("CR_S1", lambda k, a: BrgCfg(enable_s1=True, k_bars=k, alpha_atr=a), False, True),
        ("CR_S2A", lambda k, a: BrgCfg(enable_s2a=True, k_bars=k, alpha_atr=a), False, False),
        ("CR_S2B", lambda k, a: BrgCfg(enable_s2b=True, k_bars=k, alpha_atr=a), False, True),
        ("CR_MISS", lambda k, a: BrgCfg(enable_miss=True, k_bars=k, alpha_atr=a), False, True),
    ):
        alphas = PLATEAU_ALPHA if has_alpha else (CENTER_ALPHA,)
        rows: List[Dict[str, Any]] = []
        pos_nodraw_q4 = 0
        pos_nodraw_pit = 0
        center_ok = False
        for k in PLATEAU_K:
            for a in alphas:
                bc = cfg_fn(k, a)
                if is_us:
                    ur = run_us_all_pools(f"PL_{mod}_{k}_{a}", bc)
                    cr = cr_runs["BASE"]
                else:
                    ur = us_runs["BASE"]
                    cr = run_cr_pair(f"PL_{mod}_{k}_{a}", bc)
                js = calc_joint_set(ur, cr)
                dq = js["Q4_59"]["cagr_pct"] - base_j_q4["cagr_pct"]
                ddq = js["Q4_59"]["maxdd_pct"] - base_j_q4["maxdd_pct"]
                dp = js["PIT_59"]["cagr_pct"] - base_j_pit["cagr_pct"]
                ddp = js["PIT_59"]["maxdd_pct"] - base_j_pit["maxdd_pct"]
                ok_q4 = (dq > 0.0) and (ddq <= 0.0)
                ok_pit = (dp > 0.0) and (ddp <= 0.0)
                if ok_q4:
                    pos_nodraw_q4 += 1
                if ok_pit:
                    pos_nodraw_pit += 1
                if k == CENTER_K and a == CENTER_ALPHA:
                    center_ok = ok_q4 and ok_pit
                rows.append({
                    "k": k, "alpha": a if has_alpha else None,
                    "d_q4_cagr": round(dq, 2), "d_q4_dd": round(ddq, 2),
                    "d_pit_cagr": round(dp, 2), "d_pit_dd": round(ddp, 2),
                    "ok_both": ok_q4 and ok_pit,
                })
        total_pts = len(rows)
        pass_thr = 6 if has_alpha else 2
        both_ok_cnt = sum(1 for r in rows if r["ok_both"])
        plateau[mod] = {
            "total_pts": total_pts,
            "has_alpha": has_alpha,
            "pass_thr": pass_thr,
            "pos_nodraw_q4": pos_nodraw_q4,
            "pos_nodraw_pit": pos_nodraw_pit,
            "pos_nodraw_both": both_ok_cnt,
            "center_ok": center_ok,
            "pass_redline6": center_ok and (both_ok_cnt >= pass_thr),
            "grid": rows,
        }

    # ── 6) 高摩擦压测与四大历史危机窗口 ──
    print("[6/7] 运行高摩擦压测、四大历史危机复盘与 5,000 次配对耦合块抽样...", flush=True)
    high_fric: Dict[str, Any] = {}
    # 美股 5+15bp 与 10+10bp
    for fk, fee_s, slip_s in (("5_15bp", 0.0005, 0.0015), ("10_10bp", 0.0010, 0.0010)):
        bu_q4 = run_us_brg(pools["Q4_NEW34"], qqq, reg, sh_map, spy63, make_us_cfg(f"BF_{fk}", fee=fee_s, slip=slip_s), US_START["Q4_NEW34"], US_END, BrgCfg())
        bu_pit = run_us_brg(pools["PIT_TOP30_27Y"], qqq, reg, sh_map, spy63, make_us_cfg(f"BF_{fk}", fee=fee_s, slip=slip_s, pit=True), US_START["PIT_TOP30_27Y"], US_END, BrgCfg())
        for mod in ("US_S1", "US_S2A", "US_S2B", "US_MISS", "US_ALL_2A", "US_ALL_2B", "A1_ONLY"):
            bc = us_variants_cfg[mod]
            cu_q4 = run_us_brg(pools["Q4_NEW34"], qqq, reg, sh_map, spy63, make_us_cfg(f"{mod}_{fk}", fee=fee_s, slip=slip_s), US_START["Q4_NEW34"], US_END, bc)
            cu_pit = run_us_brg(pools["PIT_TOP30_27Y"], qqq, reg, sh_map, spy63, make_us_cfg(f"{mod}_{fk}", fee=fee_s, slip=slip_s, pit=True), US_START["PIT_TOP30_27Y"], US_END, bc)
            high_fric.setdefault(mod, {})[fk] = {
                "d_q4_cagr": round(cu_q4["cagr_pct"] - bu_q4["cagr_pct"], 2),
                "d_q4_dd": round(cu_q4["maxdd_pct"] - bu_q4["maxdd_pct"], 2),
                "d_q4_trips": cu_q4["trips"] - bu_q4["trips"],
                "d_pit_cagr": round(cu_pit["cagr_pct"] - bu_pit["cagr_pct"], 2),
                "d_pit_dd": round(cu_pit["maxdd_pct"] - bu_pit["maxdd_pct"], 2),
                "d_pit_trips": cu_pit["trips"] - bu_pit["trips"],
            }

    # 加密 SL40 与 SL20+10bp 全部出场
    for fk, sl_s, ex_s in (("SL40", 0.0040, 0.0), ("SL20_EX10", 0.0020, 0.0010)):
        bc_m = run_crypto_brg(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg(f"BF_{fk}", sl_slip=sl_s, extra_exit_slip=ex_s), BrgCfg())
        for mod in ("CR_S1", "CR_S2A", "CR_S2B", "CR_MISS", "CR_ALL_2A", "CR_ALL_2B"):
            cc_m = run_crypto_brg(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, make_cr_cfg(f"{mod}_{fk}", sl_slip=sl_s, extra_exit_slip=ex_s), cr_variants_cfg[mod])
            high_fric.setdefault(mod, {})[fk] = {
                "d_main_cagr": round(cc_m["cagr_pct"] - bc_m["cagr_pct"], 2),
                "d_main_dd": round(cc_m["maxdd_pct"] - bc_m["maxdd_pct"], 2),
                "d_main_trips": cc_m["trips"] - bc_m["trips"],
            }

    # 四大危机窗口（PIT_TOP30_27Y）
    crises: Dict[str, Dict[str, Any]] = {}
    for mod in ("BASE", "A1_ONLY", "US_S1", "US_S2A", "US_S2B", "US_MISS", "US_ALL_2A", "US_ALL_2B"):
        ur_pit = us_runs[mod]["PIT_TOP30_27Y"]
        crises[mod] = {
            wname: slice_window_ret_dd(ur_pit["_dates"], ur_pit["_eq"], ws, we)
            for wname, (ws, we) in US_CRISIS_WINDOWS.items()
        }

    # 5,000 次配对耦合块抽样（使用 Q4_59 与 PIT_59）
    boot_targets = [
        "A1_ONLY",
        "US_S1", "US_S2A", "US_S2B", "US_MISS", "US_ALL_2A", "US_ALL_2B",
        "CR_S1", "CR_S2A", "CR_S2B", "CR_MISS", "CR_ALL_2A", "CR_ALL_2B",
        "BOTH_ALL_2A", "BOTH_ALL_2B",
        "A1_US_S1", "A1_US_S2A", "A1_US_S2B", "A1_US_MISS", "A1_US_ALL_2A", "A1_US_ALL_2B",
    ]
    bootstrap: Dict[str, Dict[str, Any]] = {}
    base_p_q4 = joints_noh1["BASE"]["Q4_59"]["_paired"]
    base_p_pit = joints_noh1["BASE"]["PIT_59"]["_paired"]
    for name in boot_targets:
        bootstrap[name] = {
            "Q4_59": paired_coupled_bootstrap_5000(base_p_q4, joints_noh1[name]["Q4_59"]["_paired"], runs=5000, seed=20261213),
            "PIT_59": paired_coupled_bootstrap_5000(base_p_pit, joints_noh1[name]["PIT_59"]["_paired"], runs=5000, seed=20261213),
        }

    # ── 7) 归因诊断与 7 条预注册红线终审裁决 ──
    print("[7/7] 汇总漏斗、归因诊断、7 条红线并落盘 JSON...", flush=True)
    diagnostics_us: Dict[str, Any] = {}
    for mod in ("US_S1", "US_S2A", "US_S2B", "US_MISS", "US_S1_S2A", "US_S1_S2B", "US_ALL_2A", "US_ALL_2B", "A1_US_S1", "A1_US_S2A", "A1_US_S2B", "A1_US_MISS", "A1_US_ALL_2A", "A1_US_ALL_2B"):
        diagnostics_us[mod] = {}
        for p in ("Q4_NEW34", "PIT_TOP30_27Y"):
            b_u = us_runs["BASE"][p]
            c_u = us_runs[mod][p]
            diagnostics_us[mod][p] = {
                "funnel": c_u["funnel"],
                "source_stats": summarize_source_stats(c_u["_trade_log"], c_u["_addon_log"]),
                "displaced": displaced_trades_stats(b_u["_trade_log"], c_u["_trade_log"], key_field="entry_ds"),
                "native_top5": top5_native_protection(b_u["_trade_log"], c_u["_trade_log"], key_field="entry_ds"),
                "brg_ex_top5": brg_ex_top5_positive(c_u["_trade_log"], c_u["_addon_log"]),
                "d_qqq_wt_pct": round(c_u["avg_qqq_wt_pct"] - b_u["avg_qqq_wt_pct"], 2),
                "d_idle_cash_pct": round(c_u["avg_idle_cash_pct"] - b_u["avg_idle_cash_pct"], 2),
            }

    diagnostics_cr: Dict[str, Any] = {}
    for mod in ("CR_S1", "CR_S2A", "CR_S2B", "CR_MISS", "CR_ALL_2A", "CR_ALL_2B"):
        b_c = cr_runs["BASE"]["main"]
        c_c = cr_runs[mod]["main"]
        diagnostics_cr[mod] = {
            "funnel": c_c["funnel"],
            "source_stats": summarize_source_stats(c_c["_trade_log"], c_c["_addon_log"]),
            "displaced": displaced_trades_stats(b_c["_trade_log"], c_c["_trade_log"], key_field="entry_ms"),
            "native_top5": top5_native_protection(b_c["_trade_log"], c_c["_trade_log"], key_field="entry_ms"),
            "brg_ex_top5": brg_ex_top5_positive(c_c["_trade_log"], c_c["_addon_log"]),
        }

    redlines: Dict[str, Any] = {}
    for mod in ("US_S1", "US_S2A", "US_S2B", "US_MISS", "CR_S1", "CR_S2A", "CR_S2B", "CR_MISS"):
        is_us = mod.startswith("US_")
        bj_q4 = joints["BASE"]["Q4_59"]
        bj_pit = joints["BASE"]["PIT_59"]
        cj_q4 = joints[mod]["Q4_59"]
        cj_pit = joints[mod]["PIT_59"]
        d_q4_c = cj_q4["cagr_pct"] - bj_q4["cagr_pct"]
        d_q4_d = cj_q4["maxdd_pct"] - bj_q4["maxdd_pct"]
        d_pit_c = cj_pit["cagr_pct"] - bj_pit["cagr_pct"]
        d_pit_d = cj_pit["maxdd_pct"] - bj_pit["maxdd_pct"]
        r1 = (d_q4_c >= 0.30 and d_q4_d <= 0.0) and (d_pit_c >= 0.30 and d_pit_d <= 0.0)

        if is_us:
            bl = us_runs["BASE"]["LEGACY_27Y"]
            cl = us_runs[mod]["LEGACY_27Y"]
            r2 = (cl["cagr_pct"] >= bl["cagr_pct"]) and (cl["maxdd_pct"] - bl["maxdd_pct"] <= 0.50)
            hf = high_fric[mod]
            r3 = (
                hf["5_15bp"]["d_q4_cagr"] > 0 and hf["5_15bp"]["d_q4_trips"] <= 0
                and hf["5_15bp"]["d_pit_cagr"] > 0 and hf["5_15bp"]["d_pit_trips"] <= 0
                and hf["10_10bp"]["d_q4_cagr"] > 0 and hf["10_10bp"]["d_q4_trips"] <= 0
                and hf["10_10bp"]["d_pit_cagr"] > 0 and hf["10_10bp"]["d_pit_trips"] <= 0
            )
            bp = us_runs["BASE"]["PIT_TOP30_27Y"]
            cp = us_runs[mod]["PIT_TOP30_27Y"]
            r4 = (cp["cagr_pct"] > bp["cagr_pct"]) and (d_pit_c > 0.0)
            dq_diag = diagnostics_us[mod]["Q4_NEW34"]
            dp_diag = diagnostics_us[mod]["PIT_TOP30_27Y"]
            r5 = dq_diag["native_top5"]["pass_5pct"] and dp_diag["native_top5"]["pass_5pct"] and dq_diag["brg_ex_top5"]["pass_ex_top5"] and dp_diag["brg_ex_top5"]["pass_ex_top5"]
            sample_n = dq_diag["brg_ex_top5"]["brg_trades"]
        else:
            bo = cr_runs["BASE"]["oos"]
            co = cr_runs[mod]["oos"]
            r2 = (co["cagr_pct"] >= bo["cagr_pct"]) and (co["maxdd_pct"] - bo["maxdd_pct"] <= 0.50)
            hf = high_fric[mod]
            r3 = (
                hf["SL40"]["d_main_cagr"] > 0 and hf["SL40"]["d_main_trips"] <= 0
                and hf["SL20_EX10"]["d_main_cagr"] > 0 and hf["SL20_EX10"]["d_main_trips"] <= 0
            )
            r4 = (d_pit_c > 0.0) and (co["cagr_pct"] >= bo["cagr_pct"])
            dc_diag = diagnostics_cr[mod]
            r5 = dc_diag["native_top5"]["pass_5pct"] and dc_diag["brg_ex_top5"]["pass_ex_top5"]
            sample_n = dc_diag["brg_ex_top5"]["brg_trades"]

        r6 = plateau[mod]["pass_redline6"]
        bs_q4 = bootstrap[mod]["Q4_59"]
        bs_pit = bootstrap[mod]["PIT_59"]
        r7 = (
            bs_q4["paired_win_prob_pct"] >= 90.0 and bs_q4["d_p99_dd"] <= 0.0 and bs_q4["d_any_trip_pct"] <= 0.0
            and bs_pit["paired_win_prob_pct"] >= 90.0 and bs_pit["d_p99_dd"] <= 0.0 and bs_pit["d_any_trip_pct"] <= 0.0
        )

        all_pass = r1 and r2 and r3 and r4 and r5 and r6 and r7
        if sample_n < MIN_SAMPLE_TRADES:
            verdict = "证据不足"
        else:
            verdict = "Go" if all_pass else "No-Go"

        redlines[mod] = {
            "sample_n": sample_n,
            "r1_joint_65_35": r1,
            "r2_legacy_or_oos": r2,
            "r3_high_friction": r3,
            "r4_pit_debiased": r4,
            "r5_top5_protection": r5,
            "r6_plateau": r6,
            "r7_bootstrap_5000": r7,
            "passed_cnt": sum(1 for x in (r1, r2, r3, r4, r5, r6, r7) if x),
            "verdict": verdict,
        }

    # 精简序列化结果
    payload = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "elapsed_sec": round(time.time() - t0, 2),
            "center_k": CENTER_K,
            "center_alpha": CENTER_ALPHA,
            "plateau_k": list(PLATEAU_K),
            "plateau_alpha": list(PLATEAU_ALPHA),
            "min_sample_trades": MIN_SAMPLE_TRADES,
        },
        "truncation_checks": trunc_checks,
        "us_runs": {k: {p: strip_priv(v) for p, v in pv.items()} for k, pv in us_runs.items()},
        "cr_runs": {
            k: {"main": strip_priv(v["main"]), "oos": strip_priv(v["oos"]), "splice_89": strip_priv(v["splice_89"])}
            for k, v in cr_runs.items()
        },
        "joints": {k: {jk: strip_priv(jv) for jk, jv in kv.items()} for k, kv in joints.items()},
        "plateau": plateau,
        "high_friction": high_fric,
        "crises": crises,
        "bootstrap_5000": bootstrap,
        "diagnostics_us": diagnostics_us,
        "diagnostics_cr": diagnostics_cr,
        "redlines": redlines,
    }

    out_path = BT_DIR / "results_brg_phase1_cert.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n✅ 完成！耗时 {time.time() - t0:.1f}s，结果已写入 {out_path}")
    print("\n=== 8 大独立 BRG 模块 7 条红线终审速览 ===")
    for mod, rl in redlines.items():
        jq = joints[mod]["Q4_59"]
        jp = joints[mod]["PIT_59"]
        bq = joints["BASE"]["Q4_59"]
        bp = joints["BASE"]["PIT_59"]
        print(
            f"  {mod:8s} | 样本={rl['sample_n']:3d} | 通过={rl['passed_cnt']}/7 | "
            f"Q4联合={jq['cagr_pct']:5.2f}%({jq['cagr_pct']-bq['cagr_pct']:+5.2f})/{jq['maxdd_pct']:5.2f}%({jq['maxdd_pct']-bq['maxdd_pct']:+5.2f}) | "
            f"PIT联合={jp['cagr_pct']:5.2f}%({jp['cagr_pct']-bp['cagr_pct']:+5.2f})/{jp['maxdd_pct']:5.2f}%({jp['maxdd_pct']-bp['maxdd_pct']:+5.2f}) | "
            f"裁决={rl['verdict']}"
        )


if __name__ == "__main__":
    main()
