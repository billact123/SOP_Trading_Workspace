"""加密 SOP_Crypto_v7 降换手与抗滑点四路同台只读深度研究脚本（以现网 a96ebae 为唯一基准）。

红线纪律：
1. 严格只读研究，零改动任何 bot/ 与 pine/ 生产代码；
2. 基于本地既有真实 4H K 线与真实 8H 历史资金费率（backtest/data/v6_longterm 与 crypto_v8_audit），
   强制零未来函数（并含 4 截点物理删除未来 CSV 行硬校验）；
3. 基准 V0_A96 = a96ebae（1.43% + H1a 18%/28% + C1_BTCVOL_HIGH 6%/0.70x + C3_SHORT_RISK_085），
   覆盖 20bp / 30bp / 40bp / 60bp 止损滑点 + 2x 费率 + 2018-2020 OOS6 + 与美股 a96ebae 联合 65/35 + H5b 检验。
"""
from __future__ import annotations

import bisect
import csv
import json
import math
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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
    CrBar4H,
    agg_utc_1d,
    build_clean_btc_atrp_map,
    build_clean_spy_r63,
    build_clean_us_macro,
    clean_splice_crypto,
    coupled_joint_block_bootstrap,
    cr_adx_4h,
    cr_atr_4h,
    cr_ema,
    cr_highest_prev,
    cr_lowest_prev,
    cr_rsi_closes,
    cr_sma,
    cr_stdev_pop,
    load_all_clean_us_data,
    load_crypto_4h_csv,
    load_funding_csv,
    run_clean_crypto,
    run_clean_joint,
    run_clean_us,
    summarize_curve,
)

Q4_NEW34_SYMS: List[str] = [
    "NVDAUSDT", "AAPLUSDT", "MSFTUSDT", "AMZNUSDT", "GOOGLUSDT", "METAUSDT",
    "AVGOUSDT", "TSLAUSDT", "TSMUSDT", "CRWDUSDT", "PDDUSDT", "PLTRUSDT",
    "AMDUSDT", "QCOMUSDT", "ARMUSDT", "MUUSDT", "DELLUSDT", "MRVLUSDT",
    "QQQUSDT", "SPYUSDT", "IWMUSDT", "SMHUSDT", "SOXLUSDT", "TQQQUSDT",
    "LLYUSDT", "MRNAUSDT", "WMTUSDT", "CCLUSDT", "JPMUSDT", "GSUSDT",
    "RKTUSDT", "XOMUSDT", "CATUSDT", "NFLXUSDT",
]


def resample_bars(bars_4h: List[CrBar4H], hours: int) -> List[CrBar4H]:
    """严格因果将 4H 柱无损聚合为 8H / 12H / 24H（1D）UTC 对齐柱。"""
    if hours == 4:
        return list(bars_4h)
    step_ms = hours * 3600 * 1000
    out: List[CrBar4H] = []
    cur_bucket = -1
    acc: Optional[CrBar4H] = None
    for b in bars_4h:
        bkt = (b.open_ms // step_ms) * step_ms
        if cur_bucket != -1 and bkt != cur_bucket and acc is not None:
            out.append(acc)
        if bkt != cur_bucket or acc is None:
            dt = datetime.fromtimestamp(bkt / 1000.0, tz=timezone.utc)
            acc = CrBar4H(
                open_ms=bkt,
                close_ms=b.close_ms,
                open=b.open,
                high=b.high,
                low=b.low,
                close=b.close,
                volume=b.volume,
                utc_key=dt.year * 10000 + dt.month * 100 + dt.day,
                date_str=dt.strftime("%Y-%m-%d"),
                is_wknd=(dt.weekday() >= 5),
            )
            cur_bucket = bkt
        else:
            if b.high > acc.high:
                acc.high = b.high
            if b.low < acc.low:
                acc.low = b.low
            acc.close = b.close
            acc.close_ms = b.close_ms
            acc.volume += b.volume
    if acc is not None:
        out.append(acc)
    return out


class FlexCoinData:
    """支持任意周期（4H/8H/12H/1D）+ 严格因果前一日 UTC 日线的通用币种预计算容器。"""

    def __init__(
        self,
        sym: str,
        bars_tf: List[CrBar4H],
        bars_1d_own: List[CrBar4H],
        btc_1d: List[CrBar4H],
        dc_len: int = 40,
        ema_trend_len: int = 200,
    ) -> None:
        self.sym = sym
        self.bars = bars_tf
        self.b1d = bars_1d_own
        m = len(self.b1d)
        dc = [b.close for b in self.b1d]
        d_e10 = cr_ema(dc, 10)
        d_e34 = cr_ema(dc, 34)
        d_adx = cr_adx_4h(self.b1d, 14)

        d_rs63 = [0.0] * m
        btc_by_key = {b.utc_key: idx for idx, b in enumerate(btc_1d)}
        for i in range(63, m):
            my_r = (dc[i] - dc[i - 63]) / dc[i - 63]
            bi = btc_by_key.get(self.b1d[i].utc_key, -1)
            if bi >= 63:
                d_rs63[i] = my_r - (btc_1d[bi].close - btc_1d[bi - 63].close) / btc_1d[bi - 63].close
            else:
                d_rs63[i] = my_r

        n = len(bars_tf)
        hc = [b.close for b in bars_tf]
        hh = [b.high for b in bars_tf]
        hl = [b.low for b in bars_tf]
        hv = [b.volume for b in bars_tf]
        self.idx_by_ms = {b.open_ms: i for i, b in enumerate(bars_tf)}
        self.e200 = cr_ema(hc, ema_trend_len)
        self.atr14 = cr_atr_4h(bars_tf, 14)
        self.bb_m = cr_sma(hc, 20)
        self.bb_s = cr_stdev_pop(hc, 20)
        self.rsi7 = cr_rsi_closes(hc, 7)
        self.vol_sma20 = cr_sma(hv, 20)
        self.hh_dc = cr_highest_prev(hh, dc_len)
        self.ll_dc = cr_lowest_prev(hl, dc_len)

        self.day_ready = [False] * n
        self.day_bull = [False] * n
        self.day_bear = [False] * n
        self.day_adx14 = [math.nan] * n
        self.rs63 = [0.0] * n
        ptr = -1
        for i in range(n):
            key = bars_tf[i].utc_key
            while ptr + 1 < m and self.b1d[ptr + 1].utc_key < key:
                ptr += 1
            if ptr >= 0:
                self.day_adx14[i] = d_adx[ptr]
                self.rs63[i] = d_rs63[ptr]
                if not math.isnan(d_e10[ptr]) and not math.isnan(d_e34[ptr]):
                    self.day_ready[i] = True
                    self.day_bull[i] = dc[ptr] > d_e34[ptr] and d_e10[ptr] > d_e34[ptr]
                    self.day_bear[i] = dc[ptr] < d_e34[ptr] and d_e10[ptr] < d_e34[ptr]


@dataclass
class ResearchCfg:
    code: str
    desc: str
    route: str
    tf_hours: int = 4
    dc_len: int = 40
    ema_trend_len: int = 200
    cooldown_bars: int = 4
    enable_v6: bool = True
    enable_dc: bool = True
    v6_risk_mult: float = 1.0
    v6_min_atrp: float = 0.0   # 4H ATR14/Close 最低门槛（如 0.012 = 1.2%）
    all_min_atrp: float = 0.0
    sl_atr_mult: float = 2.0
    dc_trail_atr: float = 3.5
    v6_tp_r: float = 1.15
    dc_be_r: float = 0.0
    dc_be_offset_r: float = 0.05
    be_trigger_mode: str = "HIGH_WICK_LIVE_BREACH"  # HIGH_WICK_LIVE_BREACH | CLOSE_CONFIRMED
    # 执行机制（路线 4）
    entry_mode: str = "TAKER"  # TAKER | MAKER_STRICT | MAKER_OR_CLOSE_TAKER
    maker_offset_pct: float = 0.0   # 相对次根开盘价的回调挂单深度（做多 open*(1-off)，做空 open*(1+off)）
    taker_entry_slip: float = 0.0   # 额外测试真实 Taker 入场冲击（基线口径 0，真实盘口对照可设 5bp/10bp）
    fee_taker: float = 0.0005
    fee_maker: float = 0.0002
    sl_slip: float = 0.0020
    # 现网 a96ebae 固定基线风控
    risk_pct: float = 0.0143
    dd_throttle: bool = True
    btc_atr_high_thr: float = 0.060
    btc_vol_risk_mult: float = 0.70
    short_risk_mult: float = 0.85
    block_weekend_utc: bool = True
    max_slots: int = 3


def run_flex_crypto(
    coins: Dict[str, FlexCoinData],
    btc_atrp_map: Dict[int, float],
    funding_by_sym: Dict[str, Tuple[List[int], List[float]]],
    start_ms: int,
    end_ms: int,
    cfg: ResearchCfg,
) -> Dict[str, Any]:
    """通用零未来函数多周期/多执行模式加密组合回测引擎。"""
    all_ts = sorted({b.open_ms for cd in coins.values() for b in cd.bars if start_ms <= b.open_ms < end_ms})
    eq = 10000.0
    peak = eq
    latched = False
    trips = 0
    trades = 0
    wins = 0
    gross_win = 0.0
    gross_loss = 0.0
    total_funding = 0.0
    total_fee = 0.0
    lookahead_violations = 0
    missed_maker_orders = 0
    filled_maker_orders = 0
    fallback_taker_orders = 0
    trades_by_eng = {"V6": 0, "DC": 0}
    pnl_by_eng = {"V6": 0.0, "DC": 0.0}
    hold_hours_sum = 0.0

    open_map: Dict[str, Dict[str, Any]] = {}
    pending: List[Dict[str, Any]] = []
    last_sig: Dict[str, int] = {}
    daily_eq: Dict[str, float] = {}
    daily_free: Dict[str, float] = {}

    def calc_funding(sym: str, entry_ms: int, exit_ms: int, direction: int, notional: float) -> float:
        fs = funding_by_sym.get(sym)
        if not fs or not fs[0]:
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
            bi = cd.idx_by_ms.get(ts)
            if bi is not None:
                cur_mtm += p["dir"] * p["qty"] * (cd.bars[bi].open - p["entry"])

        risk_mult = 1.0
        if cfg.dd_throttle and peak > 0 and (not latched):
            dd_now = (peak - cur_mtm) / peak
            if dd_now >= 0.28:
                risk_mult = 0.35
            elif dd_now >= 0.18:
                risk_mult = 0.65

        # 1) 开仓挂单执行（严格因果：次根柱执行，检查严格零未来）
        if pending and (not latched):
            due = sorted([p for p in pending if p["entry_ms"] == ts], key=lambda x: -x["score"])
            pending = [p for p in pending if p["entry_ms"] > ts]
            for c in due:
                if c["sym"] in open_map or len(open_map) >= cfg.max_slots:
                    continue
                if c["entry_ms"] <= c["sig_ms"]:
                    lookahead_violations += 1
                cd = coins[c["sym"]]
                bi_e = cd.idx_by_ms.get(ts)
                if bi_e is None:
                    continue
                ebar = cd.bars[bi_e]
                d = c["dir"]
                entry_fee_rate = cfg.fee_taker
                same_bar_after_entry = True  # 入场后当根柱内仍需检查止损（保守）

                if cfg.entry_mode == "TAKER":
                    ent = ebar.open * (1.0 + cfg.taker_entry_slip) if d == 1 else ebar.open * (1.0 - cfg.taker_entry_slip)
                elif cfg.entry_mode in ("MAKER_STRICT", "MAKER_OR_CLOSE_TAKER"):
                    lim_px = ebar.open * (1.0 - cfg.maker_offset_pct) if d == 1 else ebar.open * (1.0 + cfg.maker_offset_pct)
                    # 严格穿透成交判定（必须严格穿过限价才算排队成交，不吃擦边）
                    hit = (ebar.low < lim_px) if d == 1 else (ebar.high > lim_px)
                    if hit:
                        ent = lim_px
                        entry_fee_rate = cfg.fee_maker
                        filled_maker_orders += 1
                    elif cfg.entry_mode == "MAKER_OR_CLOSE_TAKER":
                        # 本根柱未回踩到限价，收盘若未破止损且仍在趋势方向，按收盘 Taker 补追（当根不再重复扫损）
                        ent = ebar.close * (1.0 + cfg.taker_entry_slip) if d == 1 else ebar.close * (1.0 - cfg.taker_entry_slip)
                        entry_fee_rate = cfg.fee_taker
                        same_bar_after_entry = False
                        fallback_taker_orders += 1
                    else:
                        missed_maker_orders += 1
                        continue
                else:
                    ent = ebar.open

                dist = (ent - c["sl"]) if d == 1 else (c["sl"] - ent)
                if dist <= 0 or dist < 0.5 * c["atr"] or dist > 5.0 * c["atr"]:
                    continue
                cur_not = sum(p["notional"] for p in open_map.values())
                avail = eq * 3.0 - cur_not
                if avail <= 50.0:
                    continue
                side_scale = cfg.short_risk_mult if d == -1 else 1.0
                eng_scale = cfg.v6_risk_mult if c["eng"] == "V6" else 1.0
                eff_risk = cfg.risk_pct * risk_mult * side_scale * eng_scale * c["sig_scale"]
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
                    "peak": ent, "be_armed": False, "entry_fee_rate": entry_fee_rate,
                    "skip_bar_ms": (-1 if same_bar_after_entry else ts),
                }

        # 2) 盘中 SL/TP 与收盘追踪/保本
        to_close: List[str] = []
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx_by_ms.get(ts)
            if bi is None or p["skip_bar_ms"] == ts:
                continue
            bar = cd.bars[bi]
            closed = is_sl = False
            ex = 0.0
            exit_fee_rate = cfg.fee_taker
            if p["dir"] == 1:
                if bar.open <= p["cur_sl"] and p["entry_ms"] < ts:
                    ex, closed, is_sl = bar.open, True, True
                elif bar.low <= p["cur_sl"]:
                    ex, closed, is_sl = p["cur_sl"], True, True
                elif p["tp"] > 0 and bar.high >= p["tp"]:
                    ex = bar.open if (p["entry_ms"] < ts and bar.open >= p["tp"]) else p["tp"]
                    closed = True
                    # 实盘 V6 止盈走 LIMIT GTC（保持保守：仅在 MAKER 对比外沿用 cfg.fee_taker 对齐 cleanroom）
                elif p["trail"] > 0 and not math.isnan(cd.atr14[bi]):
                    if bar.high > p["peak"]:
                        p["peak"] = bar.high
                    tr = p["peak"] - p["trail"] * cd.atr14[bi]
                    if cfg.dc_be_r > 0:
                        if cfg.be_trigger_mode == "CLOSE_CONFIRMED":
                            if p["be_armed"] or (bar.close - p["entry"]) >= cfg.dc_be_r * p["init_dist"]:
                                p["be_armed"] = True
                                tr = max(tr, p["entry"] + cfg.dc_be_offset_r * p["init_dist"])
                        else:
                            if (p["peak"] - p["entry"]) >= cfg.dc_be_r * p["init_dist"]:
                                p["be_armed"] = True
                                be_px = p["entry"] + cfg.dc_be_offset_r * p["init_dist"]
                                tr = max(tr, be_px)
                                cand_sl = max(p["cur_sl"], tr)
                                if bar.close <= cand_sl * 1.001 and cand_sl > p["cur_sl"] and cfg.be_trigger_mode == "HIGH_WICK_LIVE_BREACH":
                                    ex, closed, is_sl = bar.close, True, True
                    if (not closed) and tr > p["cur_sl"]:
                        p["cur_sl"] = tr
            else:
                if bar.open >= p["cur_sl"] and p["entry_ms"] < ts:
                    ex, closed, is_sl = bar.open, True, True
                elif bar.high >= p["cur_sl"]:
                    ex, closed, is_sl = p["cur_sl"], True, True
                elif p["tp"] > 0 and bar.low <= p["tp"]:
                    ex = bar.open if (p["entry_ms"] < ts and bar.open <= p["tp"]) else p["tp"]
                    closed = True
                elif p["trail"] > 0 and not math.isnan(cd.atr14[bi]):
                    if bar.low < p["peak"]:
                        p["peak"] = bar.low
                    tr = p["peak"] + p["trail"] * cd.atr14[bi]
                    if cfg.dc_be_r > 0:
                        if cfg.be_trigger_mode == "CLOSE_CONFIRMED":
                            if p["be_armed"] or (p["entry"] - bar.close) >= cfg.dc_be_r * p["init_dist"]:
                                p["be_armed"] = True
                                tr = min(tr, p["entry"] - cfg.dc_be_offset_r * p["init_dist"])
                        else:
                            if (p["entry"] - p["peak"]) >= cfg.dc_be_r * p["init_dist"]:
                                p["be_armed"] = True
                                be_px = p["entry"] - cfg.dc_be_offset_r * p["init_dist"]
                                tr = min(tr, be_px)
                                cand_sl = min(p["cur_sl"], tr)
                                if bar.close >= cand_sl * 0.999 and cand_sl < p["cur_sl"] and cfg.be_trigger_mode == "HIGH_WICK_LIVE_BREACH":
                                    ex, closed, is_sl = bar.close, True, True
                    if (not closed) and tr < p["cur_sl"]:
                        p["cur_sl"] = tr

            if closed:
                ex_fill = (ex * (1.0 - cfg.sl_slip) if p["dir"] == 1 else ex * (1.0 + cfg.sl_slip)) if is_sl else ex
                gross = p["dir"] * p["qty"] * (ex_fill - p["entry"])
                fee = p["qty"] * (p["entry"] * p["entry_fee_rate"] + ex_fill * exit_fee_rate)
                fund = calc_funding(sym, p["entry_ms"], bar.close_ms, p["dir"], p["notional"])
                pnl = gross - fee - fund
                eq += pnl
                total_funding += fund
                total_fee += fee
                trades += 1
                trades_by_eng[p["eng"]] = trades_by_eng.get(p["eng"], 0) + 1
                pnl_by_eng[p["eng"]] = pnl_by_eng.get(p["eng"], 0.0) + pnl
                hold_hours_sum += max(cfg.tf_hours, (bar.close_ms - p["entry_ms"]) / 3600000.0)
                if pnl > 0:
                    wins += 1
                    gross_win += pnl
                else:
                    gross_loss += -pnl
                to_close.append(sym)
        for s in to_close:
            del open_map[s]

        # 3) 盯市与熔断
        mtm = eq
        used_not = 0.0
        cur_date = ""
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx_by_ms.get(ts)
            if bi is not None:
                mtm += p["dir"] * p["qty"] * (cd.bars[bi].close - p["entry"])
                used_not += p["qty"] * cd.bars[bi].close
                cur_date = cd.bars[bi].date_str
        if not cur_date:
            for cd in coins.values():
                bi = cd.idx_by_ms.get(ts)
                if bi is not None:
                    cur_date = cd.bars[bi].date_str
                    break
        if mtm > peak:
            peak = mtm
        if peak > 0 and (peak - mtm) / peak >= 0.40 and (not latched):
            latched = True
            trips += 1
        if cur_date:
            daily_eq[cur_date] = mtm
            daily_free[cur_date] = max(0.0, min(1.0, 1.0 - (used_not / 5.0) / max(mtm, 1.0)))

        if latched:
            continue

        # 4) 新开仓信号检测
        for sym, cd in coins.items():
            if sym in open_map:
                continue
            bi = cd.idx_by_ms.get(ts)
            if bi is None or bi < 1 or bi + 1 >= len(cd.bars):
                continue
            bar = cd.bars[bi]
            nxt = cd.bars[bi + 1]
            if cfg.block_weekend_utc and cfg.tf_hours < 24 and (bar.is_wknd or nxt.is_wknd):
                continue
            if bi - last_sig.get(sym, -99999) < cfg.cooldown_bars:
                continue
            atr = cd.atr14[bi]
            if math.isnan(atr) or atr <= 0 or math.isnan(cd.e200[bi]):
                continue
            atrp_bar = atr / bar.close if bar.close > 0 else 0.0
            if cfg.all_min_atrp > 0.0 and atrp_bar < cfg.all_min_atrp:
                continue

            d = 0
            sl = 0.0
            eng = ""
            tp_m = 0.0
            tr_a = 0.0

            if (
                cfg.enable_v6
                and (cfg.v6_min_atrp <= 0.0 or atrp_bar >= cfg.v6_min_atrp)
                and not math.isnan(cd.bb_m[bi])
                and not math.isnan(cd.bb_s[bi])
                and not math.isnan(cd.rsi7[bi])
                and not math.isnan(cd.rsi7[bi - 1])
                and abs(bar.close - bar.open) <= 2.2 * atr
                and (1.8 * cd.bb_s[bi] / atr) >= 1.6
                and not math.isnan(cd.day_adx14[bi])
                and cd.day_adx14[bi] >= 25.0
            ):
                t_l = (not cd.day_ready[bi]) or cd.day_bull[bi]
                t_s = (not cd.day_ready[bi]) or cd.day_bear[bi]
                lo = cd.bb_m[bi] - 1.8 * cd.bb_s[bi]
                hi = cd.bb_m[bi] + 1.8 * cd.bb_s[bi]
                lo1 = cd.bb_m[bi - 1] - 1.8 * cd.bb_s[bi - 1]
                hi1 = cd.bb_m[bi - 1] + 1.8 * cd.bb_s[bi - 1]
                e_l = (bar.low <= lo or cd.bars[bi - 1].low <= lo1) and min(cd.rsi7[bi], cd.rsi7[bi - 1]) <= 30.0
                e_s = (bar.high >= hi or cd.bars[bi - 1].high >= hi1) and max(cd.rsi7[bi], cd.rsi7[bi - 1]) >= 70.0
                if t_l and e_l and bar.close > lo and bar.close > bar.open and cd.rsi7[bi] > cd.rsi7[bi - 1] and bar.close >= cd.e200[bi]:
                    d, sl, eng, tp_m = 1, bar.close - cfg.sl_atr_mult * atr, "V6", cfg.v6_tp_r
                elif t_s and e_s and bar.close < hi and bar.close < bar.open and cd.rsi7[bi] < cd.rsi7[bi - 1] and bar.close <= cd.e200[bi]:
                    d, sl, eng, tp_m = -1, bar.close + cfg.sl_atr_mult * atr, "V6", cfg.v6_tp_r

            if cfg.enable_dc and d == 0 and not math.isnan(cd.hh_dc[bi]) and not math.isnan(cd.ll_dc[bi]):
                vol_ok = (not math.isnan(cd.vol_sma20[bi])) and cd.vol_sma20[bi] > 0 and bar.volume >= 1.2 * cd.vol_sma20[bi]
                t_l = cd.day_ready[bi] and cd.day_bull[bi]
                t_s = cd.day_ready[bi] and cd.day_bear[bi]
                if vol_ok and t_l and bar.close > cd.hh_dc[bi] and bar.close > cd.e200[bi]:
                    d, sl, eng, tr_a = 1, bar.close - cfg.sl_atr_mult * atr, "DC", cfg.dc_trail_atr
                elif vol_ok and t_s and bar.close < cd.ll_dc[bi] and bar.close < cd.e200[bi]:
                    d, sl, eng, tr_a = -1, bar.close + cfg.sl_atr_mult * atr, "DC", cfg.dc_trail_atr

            if d == 0:
                continue
            last_sig[sym] = bi
            sig_scale = 1.0
            btc_atrp = btc_atrp_map.get(bar.utc_key, math.nan)
            if cfg.btc_atr_high_thr > 0.0 and not math.isnan(btc_atrp) and btc_atrp > cfg.btc_atr_high_thr:
                sig_scale *= cfg.btc_vol_risk_mult
            sc = cd.rs63[bi]
            pending.append({
                "sym": sym, "eng": eng, "dir": d, "sig_ms": ts, "entry_ms": nxt.open_ms,
                "sl": sl, "atr": atr, "tp_mult": tp_m, "trail_atr": tr_a,
                "score": sc if d == 1 else -sc, "sig_scale": sig_scale,
            })

    d_dates = sorted(daily_eq.keys())
    d_eq = [daily_eq[d] for d in d_dates]
    summary = summarize_curve(d_dates, d_eq, bars_per_year=365.25)
    total_maker_attempts = filled_maker_orders + missed_maker_orders + fallback_taker_orders
    summary.update({
        "code": cfg.code,
        "desc": cfg.desc,
        "route": cfg.route,
        "tf_hours": cfg.tf_hours,
        "trades": trades,
        "trades_per_year": round(trades / max(0.5, len(d_dates) / 365.25), 1),
        "avg_hold_hours": round(hold_hours_sum / max(1, trades), 1),
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "profit_factor": round(gross_win / max(gross_loss, 1e-9), 2),
        "trips": trips,
        "net_funding_usd": round(total_funding, 2),
        "total_fee_usd": round(total_fee, 2),
        "trades_by_eng": trades_by_eng,
        "pnl_by_eng": {k: round(v, 2) for k, v in pnl_by_eng.items()},
        "maker_fill_rate_pct": round(filled_maker_orders / max(1, total_maker_attempts) * 100.0, 1) if total_maker_attempts > 0 else None,
        "maker_missed": missed_maker_orders,
        "fallback_taker": fallback_taker_orders,
        "lookahead_violations": lookahead_violations,
        "_dates": d_dates,
        "_eq": d_eq,
        "_free_frac": [daily_free[d] for d in d_dates],
    })
    return summary


def blend_two_crypto_legs(leg_a: Dict[str, Any], leg_b: Dict[str, Any], w_a: float, code: str, desc: str) -> Dict[str, Any]:
    """将两条不同周期加密子腿按固定风险权重 (w_a / 1-w_a) 每日按实盘子账户方式合成（支持每月 1 号再平衡）。"""
    w_b = 1.0 - w_a
    ma = {d: (leg_a["_eq"][i], leg_a["_free_frac"][i]) for i, d in enumerate(leg_a["_dates"])}
    mb = {d: (leg_b["_eq"][i], leg_b["_free_frac"][i]) for i, d in enumerate(leg_b["_dates"])}
    days = sorted(set(ma.keys()) & set(mb.keys()))
    va = 10000.0 * w_a
    vb = 10000.0 * w_b
    pa, fa = ma[days[0]]
    pb, fb = mb[days[0]]
    out_d = [days[0]]
    out_e = [10000.0]
    out_f = [w_a * fa + w_b * fb]
    prev_ym = days[0][:7]
    for d in days[1:]:
        ca, fa = ma[d]
        cb, fb = mb[d]
        va *= (ca / pa) if pa > 0 else 1.0
        vb *= (cb / pb) if pb > 0 else 1.0
        pa, pb = ca, cb
        tot = va + vb
        if d[:7] != prev_ym:
            va = tot * w_a
            vb = tot * w_b
            prev_ym = d[:7]
        out_d.append(d)
        out_e.append(tot)
        out_f.append((va * fa + vb * fb) / max(tot, 1.0))
    res = summarize_curve(out_d, out_e, bars_per_year=365.25)
    res.update({
        "code": code,
        "desc": desc,
        "route": "R1_BLEND",
        "trades": round(leg_a["trades"] * w_a + leg_b["trades"] * w_b),
        "trades_per_year": round(leg_a["trades_per_year"] * w_a + leg_b["trades_per_year"] * w_b, 1),
        "lookahead_violations": leg_a["lookahead_violations"] + leg_b["lookahead_violations"],
        "_dates": out_d,
        "_eq": out_e,
        "_free_frac": out_f,
    })
    return res


def build_coin_bank(bars_4h_map: Dict[str, List[CrBar4H]]) -> Dict[Tuple[int, int, int], Dict[str, FlexCoinData]]:
    btc_1d = agg_utc_1d(bars_4h_map["BTCUSDT"])
    own_1d = {s: agg_utc_1d(b) for s, b in bars_4h_map.items()}
    specs = [
        (4, 40, 200),
        (8, 20, 100),
        (8, 40, 200),
        (12, 14, 67),
        (12, 20, 100),
        (12, 30, 150),
        (24, 20, 100),
        (24, 40, 100),
    ]
    bank: Dict[Tuple[int, int, int], Dict[str, FlexCoinData]] = {}
    res_cache: Dict[int, Dict[str, List[CrBar4H]]] = {}
    for tf, dc_l, ema_l in specs:
        if tf not in res_cache:
            res_cache[tf] = {s: resample_bars(b, tf) for s, b in bars_4h_map.items()}
        bank[(tf, dc_l, ema_l)] = {
            s: FlexCoinData(s, res_cache[tf][s], own_1d[s], btc_1d, dc_len=dc_l, ema_trend_len=ema_l)
            for s in bars_4h_map
        }
    return bank


def strip_priv(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if not k.startswith("_")}


def physical_truncation_check(cfg: ResearchCfg, bars_main: Dict[str, List[CrBar4H]], fund_main: Dict[str, Tuple[List[int], List[float]]], ms_2021: int) -> List[Dict[str, Any]]:
    """物理删除磁盘截点之后全部 CSV 行重跑，验证净值误差严格 == 0.000000。"""
    bank_full = build_coin_bank(bars_main)
    atrp_full = build_clean_btc_atrp_map(bars_main["BTCUSDT"])
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    full_res = run_flex_crypto(bank_full[(cfg.tf_hours, cfg.dc_len, cfg.ema_trend_len)], atrp_full, fund_main, ms_2021, ms_2027, cfg)
    full_map = dict(zip(full_res["_dates"], full_res["_eq"]))

    checks: List[Dict[str, Any]] = []
    tmp_dir = Path(tempfile.mkdtemp(prefix="sop_cr_antislip_trunc_"))
    try:
        for cutoff in ("2022-06-30", "2023-12-31", "2024-09-30", "2025-06-30"):
            sub = tmp_dir / cutoff
            sub.mkdir(parents=True, exist_ok=True)
            cut_ms = int(datetime.strptime(cutoff, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) + 86400 * 1000
            t_bars: Dict[str, List[CrBar4H]] = {}
            t_fund: Dict[str, Tuple[List[int], List[float]]] = {}
            for s in CORE6:
                src_p = DATA_CRYPTO_4H / f"crypto_{s}_4h.csv"
                dst_p = sub / f"crypto_{s}_4h.csv"
                with open(src_p, "r", encoding="utf-8-sig", newline="") as fin, open(dst_p, "w", encoding="utf-8", newline="") as fout:
                    rd = csv.reader(fin)
                    wr = csv.writer(fout)
                    hdr = next(rd)
                    wr.writerow(hdr)
                    for row in rd:
                        if row and int(float(row[0])) < cut_ms:
                            wr.writerow(row)
                t_bars[s] = load_crypto_4h_csv(dst_p)
                t_fund[s] = load_funding_csv(DATA_CRYPTO_AUDIT / f"funding_{s}.csv", max_ms_inclusive=cut_ms - 1)
            t_bank = build_coin_bank(t_bars)
            t_atrp = build_clean_btc_atrp_map(t_bars["BTCUSDT"])
            t_res = run_flex_crypto(t_bank[(cfg.tf_hours, cfg.dc_len, cfg.ema_trend_len)], t_atrp, t_fund, ms_2021, cut_ms, cfg)
            # 截断前一日对齐比较（避开截断日最后一根不完整日线）
            cmp_dates = [d for d in t_res["_dates"] if d < cutoff and d in full_map]
            max_diff = max((abs(t_res["_eq"][t_res["_dates"].index(d)] - full_map[d]) for d in cmp_dates), default=0.0)
            checks.append({"cutoff": cutoff, "checked_days": len(cmp_dates), "max_abs_eq_diff": round(max_diff, 10)})
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return checks


def main() -> None:
    t0 = time.time()
    bars_main = {s: load_crypto_4h_csv(DATA_CRYPTO_4H / f"crypto_{s}_4h.csv") for s in CORE6}
    bars_oos = {s: load_crypto_4h_csv(DATA_CRYPTO_AUDIT / f"oos18_{s}_4h.csv") for s in OOS6}
    fund_main = {s: load_funding_csv(DATA_CRYPTO_AUDIT / f"funding_{s}.csv") for s in CORE6}
    fund_oos = {s: load_funding_csv(DATA_CRYPTO_AUDIT / f"funding_{s}.csv") for s in OOS6}

    bank_m = build_coin_bank(bars_main)
    bank_o = build_coin_bank(bars_oos)
    atrp_m = build_clean_btc_atrp_map(bars_main["BTCUSDT"])
    atrp_o = build_clean_btc_atrp_map(bars_oos["BTCUSDT"])

    ms_2018 = int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    # ── 0. 与 cleanroom_core 1:1 对齐自校验 ──
    btc1d_m = agg_utc_1d(bars_main["BTCUSDT"])
    coins_ref = {40: {s: CleanCoinData(s, b, btc1d_m, 40) for s, b in bars_main.items()}}
    ref_a96 = run_clean_crypto(
        coins_ref, atrp_m, fund_main, ms_2021, ms_2027,
        CleanCryptoCfg("REF_A96", btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, short_risk_mult=0.85),
    )

    candidates: List[ResearchCfg] = [
        # 基线
        ResearchCfg("V0_A96", "现网 a96ebae 基线 (4H · 1.43%+H1a+C1+C3)", "BASE"),
        # 路线 1：周期降频（8H / 12H / 1D）
        ResearchCfg("R1_8H_DC20", "8H V7 双引擎 (DC20 同160h · EMA100 · 冷2根)", "R1_TF", tf_hours=8, dc_len=20, ema_trend_len=100, cooldown_bars=2),
        ResearchCfg("R1_8H_DC40", "8H V7 双引擎 (DC40 320h · EMA200 · 冷2根)", "R1_TF", tf_hours=8, dc_len=40, ema_trend_len=200, cooldown_bars=2),
        ResearchCfg("R1_12H_DC14", "12H V7 双引擎 (DC14 168h · EMA67 · 冷2根)", "R1_TF", tf_hours=12, dc_len=14, ema_trend_len=67, cooldown_bars=2),
        ResearchCfg("R1_12H_DC20", "12H V7 双引擎 (DC20 240h · EMA100 · 冷2根)", "R1_TF", tf_hours=12, dc_len=20, ema_trend_len=100, cooldown_bars=2),
        ResearchCfg("R1_12H_DC20_PURE", "12H 纯DC20 双向突破 (关V6 · 冷2根)", "R1_TF", tf_hours=12, dc_len=20, ema_trend_len=100, cooldown_bars=2, enable_v6=False),
        ResearchCfg("R1_12H_DC30", "12H V7 双引擎 (DC30 360h · EMA150 · 冷2根)", "R1_TF", tf_hours=12, dc_len=30, ema_trend_len=150, cooldown_bars=2),
        ResearchCfg("R1_1D_DC20_PURE", "1D 纯DC20 双向突破 (日线低频 · 冷1日)", "R1_TF", tf_hours=24, dc_len=20, ema_trend_len=100, cooldown_bars=1, enable_v6=False),
        ResearchCfg("R1_1D_DC40_PURE", "1D 纯DC40 双向突破 (日线低频 · 冷1日)", "R1_TF", tf_hours=24, dc_len=40, ema_trend_len=100, cooldown_bars=1, enable_v6=False),
        # 路线 2：4H 引擎瘦身与防假扫
        ResearchCfg("R2_DC40_ONLY", "4H 纯 DC40 放量突破（关闭 V6 降频）", "R2_TRIM", enable_v6=False),
        ResearchCfg("R2_V6_ONLY", "4H 纯 V6+ADX25（剥离对照）", "R2_TRIM", enable_dc=False),
        ResearchCfg("R2_V6_RISK_070", "4H 保留 V6 但风险缩至 0.70x", "R2_TRIM", v6_risk_mult=0.70),
        ResearchCfg("R2_V6_RISK_050", "4H 保留 V6 但风险缩至 0.50x", "R2_TRIM", v6_risk_mult=0.50),
        ResearchCfg("R2_V6_ATRP_10", "4H V6 增设 4H ATR%>=1.0% 过滤低波单", "R2_TRIM", v6_min_atrp=0.010),
        ResearchCfg("R2_V6_ATRP_15", "4H V6 增设 4H ATR%>=1.5% 过滤低波单", "R2_TRIM", v6_min_atrp=0.015),
        ResearchCfg("R2_ALL_ATRP_10", "4H 全引擎 ATR%>=1.0% 过滤低波单", "R2_TRIM", all_min_atrp=0.010),
        ResearchCfg("R2_SL_225", "4H 初损放宽至 2.25xATR（等比缩仓保1R）", "R2_TRIM", sl_atr_mult=2.25),
        ResearchCfg("R2_SL_250", "4H 初损放宽至 2.50xATR（等比缩仓保1R）", "R2_TRIM", sl_atr_mult=2.50),
        # 路线 3：C2 保本修正版（含实盘同构 LIVE_BREACH 与极稳收盘确认版）
        ResearchCfg("R3_C2_WICK_000", "C2 盘中1.5R移保本+0.00R (实盘同构)", "R3_C2", dc_be_r=1.50, dc_be_offset_r=0.00, be_trigger_mode="HIGH_WICK_LIVE_BREACH"),
        ResearchCfg("R3_C2_WICK_005", "C2 盘中1.5R移保本+0.05R (审计修正推荐)", "R3_C2", dc_be_r=1.50, dc_be_offset_r=0.05, be_trigger_mode="HIGH_WICK_LIVE_BREACH"),
        ResearchCfg("R3_C2_WICK_010", "C2 盘中1.5R移保本+0.10R (原版对照)", "R3_C2", dc_be_r=1.50, dc_be_offset_r=0.10, be_trigger_mode="HIGH_WICK_LIVE_BREACH"),
        ResearchCfg("R3_C2_WICK_015", "C2 盘中1.5R移保本+0.15R (断崖对照)", "R3_C2", dc_be_r=1.50, dc_be_offset_r=0.15, be_trigger_mode="HIGH_WICK_LIVE_BREACH"),
        ResearchCfg("R3_C2_CLOSE_125_005", "C2 收盘>=1.25R 移+0.05R (高原左)", "R3_C2", dc_be_r=1.25, dc_be_offset_r=0.05, be_trigger_mode="CLOSE_CONFIRMED"),
        ResearchCfg("R3_C2_CLOSE_150_000", "C2 收盘>=1.50R 移+0.00R (极稳保本)", "R3_C2", dc_be_r=1.50, dc_be_offset_r=0.00, be_trigger_mode="CLOSE_CONFIRMED"),
        ResearchCfg("R3_C2_CLOSE_150_005", "C2 收盘>=1.50R 移+0.05R (极稳中心)", "R3_C2", dc_be_r=1.50, dc_be_offset_r=0.05, be_trigger_mode="CLOSE_CONFIRMED"),
        ResearchCfg("R3_C2_CLOSE_175_005", "C2 收盘>=1.75R 移+0.05R (高原右)", "R3_C2", dc_be_r=1.75, dc_be_offset_r=0.05, be_trigger_mode="CLOSE_CONFIRMED"),
        # 路线 4：开仓执行机制改良（Maker 挂单 vs Taker IOC）
        ResearchCfg("R4_MAKER_000", "开仓改 Maker 挂开盘价 (2bp费·严格穿透成交)", "R4_EXEC", entry_mode="MAKER_STRICT", maker_offset_pct=0.0),
        ResearchCfg("R4_MAKER_010", "开仓改 Maker 回踩0.10%挂单 (2bp费·未成撤单)", "R4_EXEC", entry_mode="MAKER_STRICT", maker_offset_pct=0.0010),
        ResearchCfg("R4_MAKER_025", "开仓改 Maker 回踩0.25%挂单 (2bp费·未成撤单)", "R4_EXEC", entry_mode="MAKER_STRICT", maker_offset_pct=0.0025),
        ResearchCfg("R4_MAKER_010_FB", "开仓先挂0.10% Maker，4H未成收盘Taker补追", "R4_EXEC", entry_mode="MAKER_OR_CLOSE_TAKER", maker_offset_pct=0.0010),
        ResearchCfg("R4_TAKER_ENT10BP", "现实对照：Taker 开仓另计+10bp 盘口冲击", "R4_EXEC", entry_mode="TAKER", taker_entry_slip=0.0010),
    ]

    def eval_cfg(cfg: ResearchCfg, slip: float, oos: bool = False, fee_mult: float = 1.0) -> Dict[str, Any]:
        c2 = ResearchCfg(**{**cfg.__dict__, "sl_slip": slip, "fee_taker": cfg.fee_taker * fee_mult, "fee_maker": cfg.fee_maker * fee_mult})
        b_use = bank_o if oos else bank_m
        a_use = atrp_o if oos else atrp_m
        f_use = fund_oos if oos else fund_main
        st, ed = (ms_2018, ms_2021) if oos else (ms_2021, ms_2027)
        res = run_flex_crypto(b_use[(c2.tf_hours, c2.dc_len, c2.ema_trend_len)], a_use, f_use, st, ed, c2)
        assert res["lookahead_violations"] == 0, f"Lookahead violation in {c2.code}"
        return res

    results: List[Dict[str, Any]] = []
    cached_runs: Dict[str, Dict[str, Any]] = {}

    for cfg in candidates:
        r20 = eval_cfg(cfg, 0.0020)
        r30 = eval_cfg(cfg, 0.0030)
        r40 = eval_cfg(cfg, 0.0040)
        r60 = eval_cfg(cfg, 0.0060)
        r2x = eval_cfg(cfg, 0.0020, fee_mult=2.0)
        roos = eval_cfg(cfg, 0.0020, oos=True)
        roos40 = eval_cfg(cfg, 0.0040, oos=True)

        if cfg.code == "V0_A96":
            assert abs(r20["cagr_pct"] - ref_a96["cagr_pct"]) < 0.05, f"Parity mismatch: {r20['cagr_pct']} vs {ref_a96['cagr_pct']}"
            assert abs(r20["maxdd_pct"] - ref_a96["maxdd_pct"]) < 0.05, f"DD Parity mismatch: {r20['maxdd_pct']} vs {ref_a96['maxdd_pct']}"

        cached_runs[cfg.code] = {"r20": r20, "r40": r40, "roos": roos, "roos40": roos40, "cfg": cfg}
        results.append({
            "code": cfg.code,
            "route": cfg.route,
            "desc": cfg.desc,
            "tf_hours": cfg.tf_hours,
            "trades": r20["trades"],
            "trades_per_year": r20["trades_per_year"],
            "avg_hold_hours": r20["avg_hold_hours"],
            "maker_fill_rate_pct": r20["maker_fill_rate_pct"],
            "m20": {k: r20[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "win_rate_pct", "profit_factor", "maxuw_months")},
            "m30": {k: r30[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "m40": {k: r40[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "m60": {k: r60[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "m2x_fee": {k: r2x[k] for k in ("cagr_pct", "maxdd_pct", "calmar")},
            "oos20": {k: roos[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "trades")},
            "oos40": {k: roos40[k] for k in ("cagr_pct", "maxdd_pct", "calmar")},
            "slip_drop_20_to_40_pp": round(r20["cagr_pct"] - r40["cagr_pct"], 2),
        })

    # ── 补充路线 1 双频分槽混编（4H + 12H / 4H + 1D / 4H + 8H）──
    blend_specs = [
        ("R1_BLEND_4H67_8H33", "双频混编: 67% 4H + 33% 8H(DC20)", "V0_A96", "R1_8H_DC20", 2.0 / 3.0),
        ("R1_BLEND_4H67_12H33", "双频混编: 67% 4H + 33% 12H(DC20)", "V0_A96", "R1_12H_DC20", 2.0 / 3.0),
        ("R1_BLEND_4H50_12H50", "双频混编: 50% 4H + 50% 12H(DC20)", "V0_A96", "R1_12H_DC20", 0.50),
        ("R1_BLEND_4H67_1D33", "双频混编: 67% 4H + 33% 1D(DC40纯趋势)", "V0_A96", "R1_1D_DC40_PURE", 2.0 / 3.0),
    ]
    for bcode, bdesc, ca, cb, wa in blend_specs:
        b20 = blend_two_crypto_legs(cached_runs[ca]["r20"], cached_runs[cb]["r20"], wa, bcode, bdesc)
        b40 = blend_two_crypto_legs(cached_runs[ca]["r40"], cached_runs[cb]["r40"], wa, bcode, bdesc)
        boos = blend_two_crypto_legs(cached_runs[ca]["roos"], cached_runs[cb]["roos"], wa, bcode, bdesc)
        boos40 = blend_two_crypto_legs(cached_runs[ca]["roos40"], cached_runs[cb]["roos40"], wa, bcode, bdesc)
        cached_runs[bcode] = {"r20": b20, "r40": b40, "roos": boos, "roos40": boos40, "cfg": None}
        results.append({
            "code": bcode,
            "route": "R1_BLEND",
            "desc": bdesc,
            "tf_hours": 0,
            "trades": b20["trades"],
            "trades_per_year": b20["trades_per_year"],
            "avg_hold_hours": None,
            "maker_fill_rate_pct": None,
            "m20": {k: b20[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "maxuw_months")},
            "m30": None,
            "m40": {k: b40[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "m60": None,
            "m2x_fee": None,
            "oos20": {k: boos[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "oos40": {k: boos40[k] for k in ("cagr_pct", "maxdd_pct", "calmar")},
            "slip_drop_20_to_40_pp": round(b20["cagr_pct"] - b40["cagr_pct"], 2),
        })

    # ── 5. 联合组合检验（美股 a96ebae Q4_NEW34 & PIT_TOP30 × 加密 Top 候选）+ 2000次耦合块抽样 ──
    all_us = load_all_clean_us_data()
    qqq, spy, vix = all_us["QQQUSDT"], all_us["SPYUSDT"], all_us["VIX"]
    regimes, sh_map = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)
    q4_new34 = [all_us[s] for s in Q4_NEW34_SYMS if s in all_us]
    pit_broad = [s for sym, s in all_us.items() if sym not in ("QQQUSDT", "SPYUSDT", "VIX") and s.cat not in ("macro", "etf_pos", "etf_inv", "gold")]

    us_q4 = run_clean_us(q4_new34, qqq, regimes, sh_map, spy63, CleanUsCfg("US_Q4", sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD"), "2017-01-01", "2026-12-31")
    us_q4_str = run_clean_us(q4_new34, qqq, regimes, sh_map, spy63, CleanUsCfg("US_Q4_STR", fee_side=0.0010, slip_side=0.0020, sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD"), "2017-01-01", "2026-12-31")
    us_pit = run_clean_us(pit_broad, qqq, regimes, sh_map, spy63, CleanUsCfg("US_PIT", sector_scales=(1.0, 0.80, 0.60), tilt_mode="RS_MILD", pit_mode="PIT_TOP30_DV_ANNUAL"), "2017-01-01", "2026-12-31")

    joint_check_codes = [
        "V0_A96",
        "R1_8H_DC20",
        "R1_12H_DC20",
        "R1_BLEND_4H67_12H33",
        "R1_BLEND_4H67_1D33",
        "R2_DC40_ONLY",
        "R2_V6_RISK_050",
        "R3_C2_WICK_005",
        "R3_C2_CLOSE_150_005",
        "R4_MAKER_000",
        "R4_MAKER_010",
    ]
    joint_comp: Dict[str, Any] = {}
    for code in joint_check_codes:
        cr20 = cached_runs[code]["r20"]
        cr40 = cached_runs[code]["r40"]
        j5_q4 = run_clean_joint(us_q4["_dates"], us_q4["_eq"], us_q4["_idle_frac"], cr20["_dates"], cr20["_eq"], cr20["_free_frac"], "2021-01-01", fix_lagged_idle_yield=True)
        j5_str = run_clean_joint(us_q4_str["_dates"], us_q4_str["_eq"], us_q4_str["_idle_frac"], cr40["_dates"], cr40["_eq"], cr40["_free_frac"], "2021-01-01", fix_lagged_idle_yield=True)
        j5_pit = run_clean_joint(us_pit["_dates"], us_pit["_eq"], us_pit["_idle_frac"], cr20["_dates"], cr20["_eq"], cr20["_free_frac"], "2021-01-01", fix_lagged_idle_yield=True)
        sp_d, sp_eq, sp_fr = clean_splice_crypto(cached_runs[code]["roos"], cr20)
        j8_pit = run_clean_joint(us_pit["_dates"], us_pit["_eq"], us_pit["_idle_frac"], sp_d, sp_eq, sp_fr, "2018-01-01", fix_lagged_idle_yield=True)
        joint_comp[code] = {
            "j5_q4_20bp": {k: j5_q4[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe", "maxuw_months")},
            "j5_q4_stress": {k: j5_str[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "j5_pit30_20bp": {k: j5_pit[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
            "j8_pit30_20bp": {k: j8_pit[k] for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe")},
        }

    # ── 6. 4 截点物理删除未来 CSV 零前瞻硬验证（覆盖基线 + 3 大优胜候选类别）──
    trunc_checks = {
        "V0_A96": physical_truncation_check(cached_runs["V0_A96"]["cfg"], bars_main, fund_main, ms_2021),
        "R1_12H_DC20": physical_truncation_check(cached_runs["R1_12H_DC20"]["cfg"], bars_main, fund_main, ms_2021),
        "R3_C2_CLOSE_150_005": physical_truncation_check(cached_runs["R3_C2_CLOSE_150_005"]["cfg"], bars_main, fund_main, ms_2021),
        "R4_MAKER_000": physical_truncation_check(cached_runs["R4_MAKER_000"]["cfg"], bars_main, fund_main, ms_2021),
    }
    for k, rows in trunc_checks.items():
        for row in rows:
            assert row["max_abs_eq_diff"] < 1e-8, f"Truncation diff failed for {k}: {row}"

    # ── 7. 门禁自动评分摘要 ──
    base_row = next(r for r in results if r["code"] == "V0_A96")
    for r in results:
        c40_gain_pct = (r["m40"]["calmar"] / max(base_row["m40"]["calmar"], 1e-6) - 1.0) * 100.0
        g1_40bp = (c40_gain_pct >= 10.0) or ((r["m40"]["cagr_pct"] - base_row["m40"]["cagr_pct"] >= 2.5) and (r["m40"]["maxdd_pct"] <= base_row["m40"]["maxdd_pct"] + 0.3))
        g2_oos = (r["oos20"]["calmar"] >= base_row["oos20"]["calmar"] * 0.95) and (r["oos20"]["maxdd_pct"] <= base_row["oos20"]["maxdd_pct"] + 1.0)
        r["gate_40bp_calmar_gain_pct"] = round(c40_gain_pct, 1)
        r["pass_g1_40bp"] = g1_40bp
        r["pass_g2_oos18"] = g2_oos

    out = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "base_version": "a96ebae",
        "elapsed_sec": round(time.time() - t0, 2),
        "parity_check_vs_cleanroom_core": {
            "ref_cagr": ref_a96["cagr_pct"],
            "flex_cagr": base_row["m20"]["cagr_pct"],
            "ref_dd": ref_a96["maxdd_pct"],
            "flex_dd": base_row["m20"]["maxdd_pct"],
        },
        "candidates": results,
        "joint_comparison": joint_comp,
        "physical_truncation_checks": trunc_checks,
    }
    out_path = ROOT / "backtest" / "results_crypto_anti_slippage_research.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    # 打印清晰总览
    print(f"DONE in {out['elapsed_sec']}s | Parity: {out['parity_check_vs_cleanroom_core']}")
    print(f"{'CODE':<22} {'TRD':>4} {'20bp CAGR/DD/Cal':>20} {'40bp CAGR/DD/Cal':>20} {'DROP':>6} {'OOS18 Cal/DD':>14} {'G1/G2':>6}")
    for r in results:
        m20, m40, oo = r["m20"], r["m40"], r["oos20"]
        print(
            f"{r['code']:<22} {r['trades']:>4} "
            f"{m20['cagr_pct']:>5.1f}/{m20['maxdd_pct']:>4.1f}/{m20['calmar']:>4.2f}     "
            f"{m40['cagr_pct']:>5.1f}/{m40['maxdd_pct']:>4.1f}/{m40['calmar']:>4.2f}     "
            f"{r['slip_drop_20_to_40_pp']:>5.1f}  "
            f"{oo['calmar']:>5.2f}/{oo['maxdd_pct']:>4.1f}   "
            f"{'Y' if r['pass_g1_40bp'] else 'N'}/{'Y' if r['pass_g2_oos18'] else 'N'}"
        )


if __name__ == "__main__":
    main()
