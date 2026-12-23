"""SOP_US_v3B（美股币安 24H 实盘版）1:1 策略核心与历史回归引擎。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from bot.core.indicators import (
    align_by_date,
    calc_atr,
    calc_ema,
    calc_highest_prev,
    calc_rsi,
    calc_sma,
)
from bot.core.models import (
    Bar,
    BaseStrategy,
    ExitPlan,
    MacroState,
    PositionRecord,
    PostCloseEvaluation,
    SignalCandidate,
    SymbolConfig,
    TrailingUpdatePlan,
)


def _sanitize_positive_float(val: Any) -> float:
    """无效的 ATR 或封顶倍数统一记为 0，兼容存量仓和旧挂单。"""
    try:
        value = float(val)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return value if math.isfinite(value) and value > 0.0 else 0.0


def _effective_trail_atr(cur_atr: float, entry_atr: float, cap_mult: float) -> float:
    current = _sanitize_positive_float(cur_atr)
    if not current:
        return math.nan
    entry = _sanitize_positive_float(entry_atr)
    cap = _sanitize_positive_float(cap_mult)
    return min(current, cap * entry) if cap and entry else current


@dataclass
class BacktestTrade:
    """历史回测单笔成交记录（与 C# VerifyUsV3b24h.TradeRec 完全一致）。"""

    symbol: str
    cn_name: str
    cat: str
    eng: str
    sig_idx: int
    entry_idx: int
    exit_idx: int
    entry_ms: int
    exit_ms: int
    entry_date: str
    exit_date: str
    entry_year: int
    exit_year: int
    entry_price: float
    exit_price: float
    initial_sl: float
    risk_dist: float
    hold_days: float
    gross_r: float
    fee_r: float
    rs63_at_sig: float
    atr_pct_at_sig: float

    def net_r(self, annual_funding: float = 0.0) -> float:
        """计算净 R（默认 0.0 匹配现网 equity_spot 0% 隔夜资金费；旧永续合约对账需显式传 0.08）。"""
        fund_r = (annual_funding * (self.hold_days / 365.0) * self.entry_price) / self.risk_dist
        return self.gross_r - self.fee_r - fund_r


class StrategyUsV3B(BaseStrategy):
    """SOP_US_v3B 美股 24H 三引擎动态全天候策略。"""

    FEE_RT = 0.0010

    def __init__(self, cfg: Optional[Dict] = None) -> None:
        c = cfg or {}
        self.min_atr_pct: float = float(c.get("min_atr_pct", 2.5))
        self.dc_len: int = int(c.get("dc_len", 40))
        self.dc_sl_atr: float = float(c.get("dc_sl_atr", 2.0))
        self.dc_trail_atr: float = float(c.get("dc_trail_atr", 3.5))
        self.dc_trail_atr_cap_mult = _sanitize_positive_float(c.get("dc_trail_atr_cap_mult", 0.0))
        self.pull_rsi_cut: float = float(c.get("pull_rsi_cut", 40.0))
        self.pull_tp_r: float = float(c.get("pull_tp_r", 2.5))
        self.c_rsi2_thr: float = float(c.get("c_rsi2_thr", 5.0))
        self.c_sl_atr: float = float(c.get("c_sl_atr", 3.0))
        self.c_max_hold: int = int(c.get("c_max_hold", 10))
        self.vix_warn_thr: float = float(c.get("vix_warn_thr", 28.0))
        self.cooldown_bars: int = int(c.get("cooldown_bars", 3))
        self.anti_merge: bool = bool(c.get("anti_merge", True))
        # SOP_US_v4 认证升级参数（默认 0 / -999 保持与 V3B 完全向后兼容）
        self.min_sd_atr: float = float(c.get("min_sd_atr", 0.0))
        self.reg1_min_rs: float = float(c.get("reg1_min_rs", -999.0))
        self.a_vol_mult: float = float(c.get("a_vol_mult", 0.0))
        # 核卫架构 B 1.5% 升级开关（默认 enable_b=True / enable_c=True / core_symbol="" 保持原版回测 100% 兼容）
        self.enable_b: bool = bool(c.get("enable_b", True))
        self.enable_c: bool = bool(c.get("enable_c", True))
        self.core_symbol: str = str(c.get("core_symbol", "")).strip().upper()

    @property
    def name(self) -> str:
        return "SOP_US_v3B"

    def _compute_macro_series(
        self,
        target_bars: List[Bar],
        qqq_bars: List[Bar],
        spy_bars: List[Bar],
        vix_bars: List[Bar],
    ) -> Tuple[List[int], List[float], List[float], List[float], List[float], List[float]]:
        qqq_close = [b.close for b in qqq_bars]
        qqq_e50 = calc_ema(qqq_close, 50)
        qqq_e200 = calc_ema(qqq_close, 200)
        spy_close = [b.close for b in spy_bars]
        spy_r63_raw = [
            (spy_close[i] / spy_close[i - 63] - 1.0) if (i >= 63 and spy_close[i - 63] > 0) else math.nan
            for i in range(len(spy_close))
        ]
        vix_close_raw = [b.close for b in vix_bars]

        qc = align_by_date(target_bars, qqq_bars, qqq_close)
        qe50 = align_by_date(target_bars, qqq_bars, qqq_e50)
        qe200 = align_by_date(target_bars, qqq_bars, qqq_e200)
        vc = align_by_date(target_bars, vix_bars, vix_close_raw)
        spy_r63 = align_by_date(target_bars, spy_bars, spy_r63_raw)

        regimes: List[int] = []
        for i in range(len(target_bars)):
            q_ready = (not math.isnan(qc[i])) and (not math.isnan(qe50[i])) and (not math.isnan(qe200[i]))
            vix_high = (not math.isnan(vc[i])) and (vc[i] >= self.vix_warn_thr)
            q_bear = q_ready and (qc[i] < qe200[i] and qe50[i] < qe200[i])
            q_sbull = q_ready and (qc[i] > qe50[i] and qe50[i] > qe200[i] and not vix_high)
            reg = 2 if (not q_ready) else (-1 if q_bear else (2 if q_sbull else 1))
            regimes.append(reg)
        return regimes, spy_r63, qc, qe50, qe200, vc

    @staticmethod
    def regime_to_text(regime: int) -> str:
        if regime == 2:
            return "强牛顺风·全引擎解锁"
        if regime == 1:
            return "顶部早警·基金/C休眠"
        return "深熊确认·空仓避险"

    def _evaluate_a_trail(
        self, result: PostCloseEvaluation, bars: List[Bar], pos: PositionRecord,
        symbol: str, cn_name: str, min_bars: int,
    ) -> None:
        """仅按 QQQ 基准日及此前的日线移损，不改变新信号的行情序列。"""
        sig_date = result.signal_date
        if pos.entry_date and sig_date < pos.entry_date:
            result.diagnostics[symbol] = f"基准日 {sig_date} 早于入场日，跳过移损"
            return
        if pos.trail_date and sig_date < pos.trail_date:
            result.diagnostics[symbol] = f"基准日 {sig_date} 早于持仓保护状态日期 {pos.trail_date}，跳过移损"
            return
        bars = [bar for bar in bars if bar.date_str <= sig_date]
        if any(prev.date_str >= cur.date_str for prev, cur in zip(bars, bars[1:])):
            result.diagnostics[symbol] = "日线日期非严格递增，跳过移损"
            return
        if len(bars) < min_bars or bars[-1].date_str != sig_date:
            result.diagnostics[symbol] = f"基准日 {sig_date} 日线缺失或历史不足，跳过移损"
            return

        high = _sanitize_positive_float(bars[-1].high)
        peak = _sanitize_positive_float(pos.peak_fav)
        if not high or not peak:
            result.diagnostics[symbol] = "最高价或持仓峰值无效，跳过移损"
            return
        new_peak = max(peak, high)
        if pos.entry_date != sig_date:
            eff_atr = _effective_trail_atr(calc_atr(bars, 14)[-1], pos.entry_atr, self.dc_trail_atr_cap_mult)
            if math.isfinite(eff_atr):
                cand_sl = new_peak - self.dc_trail_atr * eff_atr
                if math.isfinite(cand_sl) and cand_sl > 0.0 and cand_sl > pos.cur_sl:
                    result.trailing_updates.append(
                        TrailingUpdatePlan(
                            symbol=symbol, cn_name=cn_name, old_sl=pos.cur_sl, new_sl=cand_sl,
                            new_peak_fav=new_peak, locked_profit=cand_sl > pos.entry_price,
                            sl_order_id=pos.sl_order_id,
                        )
                    )
                    return
        # 入场当日或止损未上移时仍保留有利极值。
        if new_peak > peak:
            result.peak_updates[symbol] = new_peak

    def evaluate_post_close(
        self,
        bars_by_symbol: Dict[str, List[Bar]],
        qqq_bars: List[Bar],
        spy_bars: List[Bar],
        vix_bars: List[Bar],
        universe: List[SymbolConfig],
        active_positions: Dict[str, PositionRecord],
        last_signal_dates: Optional[Dict[str, str]] = None,
    ) -> PostCloseEvaluation:
        """实盘/纸面每日美东 16:05 收盘评估。"""
        last_sig_map = last_signal_dates or {}
        if not qqq_bars or not spy_bars or not vix_bars:
            raise ValueError("缺少 QQQ/SPY/VIX 宏观基准日线，无法执行收盘评估")

        # 以 QQQ 最新交易日作为市场基准日期
        regimes_q, _, qc_q, qe50_q, qe200_q, vc_q = self._compute_macro_series(
            qqq_bars, qqq_bars, spy_bars, vix_bars
        )
        sig_date = qqq_bars[-1].date_str
        macro = MacroState(
            date_str=sig_date,
            qqq_close=qc_q[-1],
            qqq_ema50=qe50_q[-1],
            qqq_ema200=qe200_q[-1],
            vix_close=vc_q[-1],
            regime=regimes_q[-1],
            regime_text=self.regime_to_text(regimes_q[-1]),
        )

        result = PostCloseEvaluation(signal_date=sig_date, macro=macro)

        for cfg in universe:
            bars = bars_by_symbol.get(cfg.symbol)
            if not bars or len(bars) < 210:
                result.diagnostics[cfg.symbol] = "历史日线不足210根跳过"
                continue

            i = len(bars) - 1
            b = bars[i]
            if b.date_str < sig_date:
                result.diagnostics[cfg.symbol] = f"数据滞后跳过({b.date_str}<{sig_date})"
                continue
            pos = active_positions.get(cfg.symbol)
            if pos and pos.status == "OPEN" and pos.engine == "A":
                self._evaluate_a_trail(result, bars, pos, cfg.symbol, cfg.cn_name, 210)
                if self.anti_merge:
                    continue

            close_arr = [x.close for x in bars]
            high_arr = [x.high for x in bars]
            vol_arr = [x.volume for x in bars]
            sma5 = calc_sma(close_arr, 5)
            vol_sma20 = calc_sma(vol_arr, 20)
            ema20 = calc_ema(close_arr, 20)
            ema50 = calc_ema(close_arr, 50)
            ema100 = calc_ema(close_arr, 100)
            ema200 = calc_ema(close_arr, 200)
            atr14 = calc_atr(bars, 14)
            rsi2 = calc_rsi(close_arr, 2)
            rsi7 = calc_rsi(close_arr, 7)
            hh40 = calc_highest_prev(high_arr, self.dc_len)
            regimes, spy_r63, _, _, _, _ = self._compute_macro_series(bars, qqq_bars, spy_bars, vix_bars)

            if pos and pos.status == "OPEN":
                if pos.engine == "CORE":
                    continue
                if pos.engine == "C":
                    # 与 10 年回测 1:1 对齐：入场当日收盘不提前评估平仓，从入场次日起计交易日
                    if pos.entry_date != sig_date:
                        hold_days = pos.hold_days + 1
                        if (not math.isnan(sma5[i]) and b.close > sma5[i]) or hold_days >= self.c_max_hold:
                            rsn = "站上SMA5落袋" if (not math.isnan(sma5[i]) and b.close > sma5[i]) else f"满{self.c_max_hold}交易日时间止损"
                            result.exit_plans.append(
                                ExitPlan(symbol=cfg.symbol, cn_name=cfg.cn_name, engine="C", reason=rsn)
                            )
                # 防合仓模式：已有持仓直接不再生成同票新信号
                if self.anti_merge:
                    continue

            # 2) 新信号判定（核卫模式下跳过 core_symbol，防止与 QQQ 核心底仓合仓冲突）
            if self.core_symbol and cfg.symbol.upper() == self.core_symbol:
                continue
            ind_ok = (
                not math.isnan(ema200[i])
                and not math.isnan(atr14[i])
                and atr14[i] > 0.0
                and not math.isnan(hh40[i])
                and not math.isnan(rsi2[i])
                and not math.isnan(sma5[i])
            )
            if not ind_ok:
                continue

            atr_pct = (atr14[i] / b.close * 100.0) if b.close > 0 else 0.0
            if atr_pct < self.min_atr_pct:
                continue

            # 冷却期检查（至少间隔 cooldown_bars 个交易日）
            prev_sig_date = last_sig_map.get(cfg.symbol)
            if prev_sig_date:
                bars_since = sum(1 for x in bars if x.date_str > prev_sig_date)
                if bars_since < self.cooldown_bars:
                    continue

            reg = regimes[i]
            pass_a = reg >= 1
            pass_bc = reg == 2
            my_r63 = (close_arr[i] / close_arr[i - 63] - 1.0) if (i >= 63 and close_arr[i - 63] > 0) else math.nan
            sp_r63 = spy_r63[i]
            rs_ok = math.isnan(sp_r63) or (not math.isnan(my_r63) and my_r63 >= sp_r63)
            rs_val = (my_r63 - sp_r63) if (not math.isnan(my_r63) and not math.isnan(sp_r63)) else 0.0

            is_etf = cfg.category == "etf_pos"
            eng_a_on = not is_etf
            eng_b_on = self.enable_b and is_etf
            eng_c_on = self.enable_c

            reg1_ok = (reg != 1) or (self.reg1_min_rs < -100.0) or (rs_val >= self.reg1_min_rs)
            vol_brk_ok = (
                (self.a_vol_mult <= 0.0)
                or (not math.isnan(vol_sma20[i]) and vol_sma20[i] > 0.0 and b.volume >= self.a_vol_mult * vol_sma20[i])
            )
            raw_a = (
                eng_a_on
                and pass_a
                and rs_ok
                and reg1_ok
                and vol_brk_ok
                and (b.close > hh40[i])
                and (b.close > ema100[i])
                and (b.close > b.open)
            )
            trd_b = (b.close > ema200[i]) and (ema20[i] > ema50[i]) and (ema50[i] > ema200[i])
            tch_b = (i >= 1) and (
                (b.low <= ema20[i])
                or (bars[i - 1].low <= ema20[i - 1])
                or (not math.isnan(rsi7[i]) and not math.isnan(rsi7[i - 1]) and min(rsi7[i], rsi7[i - 1]) <= self.pull_rsi_cut)
            )
            raw_b = eng_b_on and pass_bc and trd_b and tch_b and (b.close > ema20[i]) and (b.close > b.open)
            raw_c = eng_c_on and pass_bc and (b.close > ema200[i]) and (rsi2[i] <= self.c_rsi2_thr)

            if raw_a or raw_b or raw_c:
                if cfg.symbol not in result.raw_signal_symbols:
                    result.raw_signal_symbols.append(cfg.symbol)

            if raw_a:
                result.new_candidates.append(
                    SignalCandidate(
                        signal_date=b.date_str,
                        symbol=cfg.symbol,
                        cn_name=cfg.cn_name,
                        category=cfg.category,
                        engine="A",
                        signal_close=b.close,
                        initial_sl=b.close - self.dc_sl_atr * atr14[i],
                        atr14=atr14[i],
                        atr_pct=atr_pct,
                        rs63=rs_val,
                        sma5=sma5[i],
                        reason="40日唐奇安突破+RS63跑赢SPY",
                    )
                )
            elif raw_b:
                result.new_candidates.append(
                    SignalCandidate(
                        signal_date=b.date_str,
                        symbol=cfg.symbol,
                        cn_name=cfg.cn_name,
                        category=cfg.category,
                        engine="B",
                        signal_close=b.close,
                        initial_sl=b.close - 2.0 * atr14[i],
                        atr14=atr14[i],
                        atr_pct=atr_pct,
                        rs63=rs_val,
                        sma5=sma5[i],
                        reason="正向基金顺势回踩2.5R",
                    )
                )
            elif raw_c:
                result.new_candidates.append(
                    SignalCandidate(
                        signal_date=b.date_str,
                        symbol=cfg.symbol,
                        cn_name=cfg.cn_name,
                        category=cfg.category,
                        engine="C",
                        signal_close=b.close,
                        initial_sl=b.close - self.c_sl_atr * atr14[i],
                        atr14=atr14[i],
                        atr_pct=atr_pct,
                        rs63=rs_val,
                        sma5=sma5[i],
                        reason=f"强牛RSI(2)<={self.c_rsi2_thr:g}极度超卖反抽",
                    )
                )

        # P0-ENG-1: 季度换血调出 universe_34.yaml 但仍处于 OPEN 状态的存量老持仓保护（仅执行移损/平仓管理，绝不开新仓）
        uni_syms = {c.symbol for c in universe}
        for sym, pos in active_positions.items():
            if sym in uni_syms or pos.status != "OPEN" or pos.engine == "CORE":
                continue
            bars = bars_by_symbol.get(sym)
            if not bars or len(bars) < 20:
                result.diagnostics[sym] = "池外存量持仓日线不足20根跳过移损"
                continue
            i = len(bars) - 1
            b = bars[i]
            if b.date_str < sig_date:
                result.diagnostics[sym] = f"池外存量持仓数据滞后跳过({b.date_str}<{sig_date})"
                continue
            cn_lbl = pos.cn_name or sym
            if pos.engine == "A":
                self._evaluate_a_trail(result, bars, pos, sym, cn_lbl, 20)
            elif pos.engine == "C":
                close_arr = [x.close for x in bars]
                sma5 = calc_sma(close_arr, 5)
                if pos.entry_date != sig_date:
                    hold_days = pos.hold_days + 1
                    if (not math.isnan(sma5[i]) and b.close > sma5[i]) or hold_days >= self.c_max_hold:
                        rsn = "站上SMA5落袋" if (not math.isnan(sma5[i]) and b.close > sma5[i]) else f"满{self.c_max_hold}交易日时间止损"
                        result.exit_plans.append(
                            ExitPlan(symbol=sym, cn_name=cn_lbl, engine="C", reason=rsn)
                        )

        return result

    def simulate_symbol_history(
        self,
        symbol: str,
        cn_name: str,
        cat: str,
        bars: List[Bar],
        qqq_bars: List[Bar],
        spy_bars: List[Bar],
        vix_bars: List[Bar],
        gap_slip_frac: float = 0.0,
        split_c_slot: bool = False,
    ) -> Tuple[List[BacktestTrade], int]:
        """单标的 1:1 历史回测（与 run_verify_us_v3b_24h.ps1 逐行对齐）。"""
        trades: List[BacktestTrade] = []
        lookahead_violations = 0
        if cat in ("etf_inv", "gold"):
            return trades, 0

        n = len(bars)
        close_arr = [b.close for b in bars]
        high_arr = [b.high for b in bars]
        vol_arr = [b.volume for b in bars]
        sma5 = calc_sma(close_arr, 5)
        vol_sma20 = calc_sma(vol_arr, 20)
        ema20 = calc_ema(close_arr, 20)
        ema50 = calc_ema(close_arr, 50)
        ema100 = calc_ema(close_arr, 100)
        ema200 = calc_ema(close_arr, 200)
        atr14 = calc_atr(bars, 14)
        rsi2 = calc_rsi(close_arr, 2)
        rsi7 = calc_rsi(close_arr, 7)
        hh40 = calc_highest_prev(high_arr, self.dc_len)
        regimes, spy_r63, _, _, _, _ = self._compute_macro_series(bars, qqq_bars, spy_bars, vix_bars)

        is_etf = cat == "etf_pos"
        eng_a_on = not is_etf
        eng_b_on = self.enable_b and is_etf
        eng_c_on = self.enable_c

        has_pos = False
        pos_eng = ""
        pos_sig_idx = -1
        pos_eb = -1
        pos_entry = 0.0
        pos_entry_atr = 0.0
        pos_sl = 0.0
        pos_init_sl = 0.0
        pos_tp = math.nan
        peak_fav = 0.0
        pos_rs = 0.0
        pos_atr_pct = 0.0
        pend_exit = False
        pend_entry = False
        pend_eng = ""
        pend_sig_idx = -1
        pend_sl = 0.0
        pend_atr = 0.0
        pend_rs = 0.0
        pend_atr_pct = 0.0
        last_sig = -999

        has_c = False
        c_sig_idx = -1
        c_eb = -1
        c_entry = 0.0
        c_sl = 0.0
        c_init_sl = 0.0
        c_rs = 0.0
        c_atr_pct = 0.0
        c_pend_exit = False
        c_pend_entry = False
        c_pend_sig_idx = -1
        c_pend_sl = 0.0
        c_pend_atr = 0.0
        c_pend_rs = 0.0
        c_pend_atr_pct = 0.0
        c_last_sig = -999

        for i in range(n):
            b = bars[i]
            o, h, l, c = b.open, b.high, b.low, b.close

            if pend_entry:
                sd = o - pend_sl
                if sd > 0.0 and sd <= 5.0 * pend_atr and (self.min_sd_atr <= 0.0 or sd >= self.min_sd_atr * pend_atr):
                    has_pos = True
                    pos_eng = pend_eng
                    pos_sig_idx = pend_sig_idx
                    pos_eb = i
                    pos_entry = o
                    pos_entry_atr = pend_atr if pend_eng == "A" else 0.0
                    pos_sl = pend_sl
                    pos_init_sl = pend_sl
                    pos_tp = (o + self.pull_tp_r * sd) if pend_eng == "B" else math.nan
                    peak_fav = o
                    pos_rs = pend_rs
                    pos_atr_pct = pend_atr_pct
                    pend_exit = False
                pend_entry = False

            if c_pend_entry:
                sd = o - c_pend_sl
                if sd > 0.0 and sd <= 5.0 * c_pend_atr and (self.min_sd_atr <= 0.0 or sd >= self.min_sd_atr * c_pend_atr):
                    has_c = True
                    c_sig_idx = c_pend_sig_idx
                    c_eb = i
                    c_entry = o
                    c_sl = c_pend_sl
                    c_init_sl = c_pend_sl
                    c_rs = c_pend_rs
                    c_atr_pct = c_pend_atr_pct
                    c_pend_exit = False
                c_pend_entry = False

            if has_pos and i > pos_eb:
                cl = False
                ex_px = math.nan
                if pend_exit:
                    cl = True
                    ex_px = o
                    has_pos = False
                    pend_exit = False
                elif pos_eng == "A":
                    if o <= pos_sl or l <= pos_sl:
                        ex_px = (pos_sl - gap_slip_frac * (pos_sl - o)) if o <= pos_sl else pos_sl
                        cl = True
                        has_pos = False
                    elif not math.isnan(atr14[i]):
                        if h > peak_fav:
                            peak_fav = h
                        eff_atr = _effective_trail_atr(atr14[i], pos_entry_atr, self.dc_trail_atr_cap_mult)
                        if math.isfinite(eff_atr):
                            cnd = peak_fav - self.dc_trail_atr * eff_atr
                            if cnd > pos_sl:
                                pos_sl = cnd
                elif pos_eng == "B":
                    if o <= pos_sl or l <= pos_sl:
                        ex_px = (pos_sl - gap_slip_frac * (pos_sl - o)) if o <= pos_sl else pos_sl
                        cl = True
                        has_pos = False
                    elif not math.isnan(pos_tp) and (o >= pos_tp or h >= pos_tp):
                        ex_px = (o if gap_slip_frac >= 0.999 else pos_tp) if o >= pos_tp else pos_tp
                        cl = True
                        has_pos = False
                elif pos_eng == "C":
                    if o <= pos_sl or l <= pos_sl:
                        ex_px = (pos_sl - gap_slip_frac * (pos_sl - o)) if o <= pos_sl else pos_sl
                        cl = True
                        has_pos = False
                    elif c > sma5[i] or (i - pos_eb) >= self.c_max_hold:
                        pend_exit = True

                if cl:
                    if pos_eb != pos_sig_idx + 1 or i <= pos_eb or abs(pos_entry - bars[pos_eb].open) > 1e-9:
                        lookahead_violations += 1
                    sd = pos_entry - pos_init_sl
                    hd = max(1.0, (b.open_time_ms - bars[pos_eb].open_time_ms) / 86400000.0)
                    trades.append(
                        BacktestTrade(
                            symbol=symbol,
                            cn_name=cn_name,
                            cat=cat,
                            eng=pos_eng,
                            sig_idx=pos_sig_idx,
                            entry_idx=pos_eb,
                            exit_idx=i,
                            entry_ms=bars[pos_eb].open_time_ms,
                            exit_ms=b.open_time_ms,
                            entry_date=bars[pos_eb].date_str,
                            exit_date=b.date_str,
                            entry_year=bars[pos_eb].year,
                            exit_year=b.year,
                            entry_price=pos_entry,
                            exit_price=ex_px,
                            initial_sl=pos_init_sl,
                            risk_dist=sd,
                            hold_days=hd,
                            gross_r=(ex_px - pos_entry) / sd,
                            fee_r=(self.FEE_RT * pos_entry) / sd,
                            rs63_at_sig=pos_rs,
                            atr_pct_at_sig=pos_atr_pct,
                        )
                    )

            if has_c and i > c_eb:
                cl = False
                ex_px = math.nan
                if c_pend_exit:
                    cl = True
                    ex_px = o
                    has_c = False
                    c_pend_exit = False
                elif o <= c_sl or l <= c_sl:
                    ex_px = (c_sl - gap_slip_frac * (c_sl - o)) if o <= c_sl else c_sl
                    cl = True
                    has_c = False
                elif c > sma5[i] or (i - c_eb) >= self.c_max_hold:
                    c_pend_exit = True

                if cl:
                    if c_eb != c_sig_idx + 1 or i <= c_eb or abs(c_entry - bars[c_eb].open) > 1e-9:
                        lookahead_violations += 1
                    sd = c_entry - c_init_sl
                    hd = max(1.0, (b.open_time_ms - bars[c_eb].open_time_ms) / 86400000.0)
                    trades.append(
                        BacktestTrade(
                            symbol=symbol,
                            cn_name=cn_name,
                            cat=cat,
                            eng="C",
                            sig_idx=c_sig_idx,
                            entry_idx=c_eb,
                            exit_idx=i,
                            entry_ms=bars[c_eb].open_time_ms,
                            exit_ms=b.open_time_ms,
                            entry_date=bars[c_eb].date_str,
                            exit_date=b.date_str,
                            entry_year=bars[c_eb].year,
                            exit_year=b.year,
                            entry_price=c_entry,
                            exit_price=ex_px,
                            initial_sl=c_init_sl,
                            risk_dist=sd,
                            hold_days=hd,
                            gross_r=(ex_px - c_entry) / sd,
                            fee_r=(self.FEE_RT * c_entry) / sd,
                            rs63_at_sig=c_rs,
                            atr_pct_at_sig=c_atr_pct,
                        )
                    )

            ind_ok = (
                not math.isnan(ema200[i])
                and not math.isnan(atr14[i])
                and atr14[i] > 0.0
                and not math.isnan(hh40[i])
                and not math.isnan(rsi2[i])
                and not math.isnan(sma5[i])
            )
            atr_pct = (atr14[i] / c * 100.0) if (not math.isnan(atr14[i]) and c > 0.0) else 0.0
            if ind_ok and atr_pct >= self.min_atr_pct:
                reg = regimes[i]
                pass_a = reg >= 1
                pass_bc = reg == 2
                my_r = (close_arr[i] / close_arr[i - 63] - 1.0) if (i >= 63 and close_arr[i - 63] > 0) else math.nan
                sp_r = spy_r63[i]
                rs_ok = math.isnan(sp_r) or (not math.isnan(my_r) and my_r >= sp_r)
                rs_val = (my_r - sp_r) if (not math.isnan(my_r) and not math.isnan(sp_r)) else 0.0

                reg1_ok = (reg != 1) or (self.reg1_min_rs < -100.0) or (rs_val >= self.reg1_min_rs)
                vol_brk_ok = (
                    (self.a_vol_mult <= 0.0)
                    or (not math.isnan(vol_sma20[i]) and vol_sma20[i] > 0.0 and b.volume >= self.a_vol_mult * vol_sma20[i])
                )
                raw_a = eng_a_on and pass_a and rs_ok and reg1_ok and vol_brk_ok and (c > hh40[i]) and (c > ema100[i]) and (c > o)
                trd_b = (c > ema200[i]) and (ema20[i] > ema50[i]) and (ema50[i] > ema200[i])
                tch_b = (i >= 1) and (
                    (l <= ema20[i])
                    or (bars[i - 1].low <= ema20[i - 1])
                    or (not math.isnan(rsi7[i]) and not math.isnan(rsi7[i - 1]) and min(rsi7[i], rsi7[i - 1]) <= self.pull_rsi_cut)
                )
                raw_b = eng_b_on and pass_bc and trd_b and tch_b and (c > ema20[i]) and (c > o)
                raw_c = eng_c_on and pass_bc and (c > ema200[i]) and (rsi2[i] <= self.c_rsi2_thr)

                if (not has_pos) and (i - last_sig >= self.cooldown_bars):
                    if raw_a:
                        last_sig = i
                        pend_entry = True
                        pend_eng = "A"
                        pend_sig_idx = i
                        pend_sl = c - self.dc_sl_atr * atr14[i]
                        pend_atr = atr14[i]
                        pend_rs = rs_val
                        pend_atr_pct = atr_pct
                    elif raw_b:
                        last_sig = i
                        pend_entry = True
                        pend_eng = "B"
                        pend_sig_idx = i
                        pend_sl = c - 2.0 * atr14[i]
                        pend_atr = atr14[i]
                        pend_rs = rs_val
                        pend_atr_pct = atr_pct
                    elif (not split_c_slot) and raw_c:
                        last_sig = i
                        pend_entry = True
                        pend_eng = "C"
                        pend_sig_idx = i
                        pend_sl = c - self.c_sl_atr * atr14[i]
                        pend_atr = atr14[i]
                        pend_rs = rs_val
                        pend_atr_pct = atr_pct

                if split_c_slot and (not has_c) and (i - c_last_sig >= self.cooldown_bars) and raw_c:
                    c_last_sig = i
                    c_pend_entry = True
                    c_pend_sig_idx = i
                    c_pend_sl = c - self.c_sl_atr * atr14[i]
                    c_pend_atr = atr14[i]
                    c_pend_rs = rs_val
                    c_pend_atr_pct = atr_pct

        return trades, lookahead_violations

    @staticmethod
    def simulate_portfolio(
        all_trades: List[BacktestTrade],
        funding: float = 0.0,
        max_total_slots: int = 8,
        cap_a: int = 4,
        cap_b: int = 2,
        cap_c: int = 2,
        sort_by_rs: bool = True,
        allow_same_sym_diff_slot: bool = True,
        min_year: int = 2017,
        max_year: int = 2026,
        bars_by_symbol: Optional[Dict[str, List[Bar]]] = None,
        risk_per_trade: float = 0.01,
    ) -> Dict[str, float]:
        """8 槽位组合模拟（传入 bars_by_symbol 时同步计算逐日盯市 Daily MTM 最大回撤）。"""
        trs = [t for t in all_trades if min_year <= t.entry_year <= max_year]
        by_entry: Dict[int, List[BacktestTrade]] = {}
        all_times = set()
        for t in trs:
            by_entry.setdefault(t.entry_ms, []).append(t)
            all_times.add(t.entry_ms)
            all_times.add(t.exit_ms)

        eq = 10000.0
        peak = 10000.0
        max_dd = 0.0
        gw = 0.0
        gl = 0.0
        taken = 0
        wins = 0
        active: List[BacktestTrade] = []

        for ts in sorted(all_times):
            for idx in range(len(active) - 1, -1, -1):
                tr = active[idx]
                if tr.exit_ms <= ts:
                    r = tr.net_r(funding)
                    pnl = eq * risk_per_trade * r
                    eq += pnl
                    if eq > peak:
                        peak = eq
                    dd = (peak - eq) / peak * 100.0
                    if dd > max_dd:
                        max_dd = dd
                    if pnl > 0.0:
                        wins += 1
                        gw += pnl
                    else:
                        gl += -pnl
                    active.pop(idx)

            cands = by_entry.get(ts)
            if cands:
                if sort_by_rs:
                    cands_sorted = sorted(cands, key=lambda x: x.rs63_at_sig, reverse=True)
                else:
                    cands_sorted = sorted(cands, key=lambda x: x.symbol)
                for tr in cands_sorted:
                    busy = False
                    c_a = c_b = c_c = 0
                    for a in active:
                        if a.symbol == tr.symbol:
                            if (not allow_same_sym_diff_slot) or (a.eng == tr.eng) or (a.eng != "C" and tr.eng != "C"):
                                busy = True
                        if a.eng == "A":
                            c_a += 1
                        elif a.eng == "B":
                            c_b += 1
                        else:
                            c_c += 1
                    if busy or len(active) >= max_total_slots:
                        continue
                    if cap_a > 0 and tr.eng == "A" and c_a >= cap_a:
                        continue
                    if cap_b > 0 and tr.eng == "B" and c_b >= cap_b:
                        continue
                    if cap_c > 0 and tr.eng == "C" and c_c >= cap_c:
                        continue
                    active.append(tr)
                    taken += 1

        ret_pct = (eq / 10000.0 - 1.0) * 100.0
        pf = (gw / gl) if gl > 0 else 99.0
        wr = (wins / taken * 100.0) if taken > 0 else 0.0
        out = {
            "taken": taken,
            "wins": wins,
            "wrPct": round(wr, 2),
            "retPct": round(ret_pct, 2),
            "maxDdPct": round(max_dd, 2),
            "pf": round(pf, 2),
        }
        if bars_by_symbol:
            # 计算逐日盯市（Daily MTM）真实最大回撤
            close_map: Dict[str, Dict[int, float]] = {
                s: {b.open_time_ms: b.close for b in bl} for s, bl in bars_by_symbol.items()
            }
            all_days = sorted({b.open_time_ms for bl in bars_by_symbol.values() for b in bl if min_year <= b.year <= max_year})
            mtm_eq = 10000.0
            mtm_peak = 10000.0
            mtm_max_dd = 0.0
            by_ent_d: Dict[int, List[BacktestTrade]] = {}
            for t in trs:
                by_ent_d.setdefault(t.entry_ms, []).append(t)
            open_mtm: List[Tuple[BacktestTrade, float]] = []
            for dms in all_days:
                for idx in range(len(open_mtm) - 1, -1, -1):
                    tr, r_usd = open_mtm[idx]
                    if tr.exit_ms <= dms:
                        mtm_eq += r_usd * tr.net_r(funding)
                        open_mtm.pop(idx)
                for tr in by_ent_d.get(dms, []):
                    if len(open_mtm) < max_total_slots:
                        open_mtm.append((tr, mtm_eq * risk_per_trade))
                upnl = 0.0
                for tr, r_usd in open_mtm:
                    c_px = close_map.get(tr.symbol, {}).get(dms)
                    if c_px and tr.risk_dist > 0:
                        upnl += r_usd * ((c_px - tr.entry_price) / tr.risk_dist)
                tot = mtm_eq + upnl
                if tot > mtm_peak:
                    mtm_peak = tot
                if mtm_peak > 0:
                    dd_m = (mtm_peak - tot) / mtm_peak * 100.0
                    if dd_m > mtm_max_dd:
                        mtm_max_dd = dd_m
            out["dailyMtmMaxDdPct"] = round(mtm_max_dd, 2)
        return out


class StrategyUsV4(StrategyUsV3B):
    """SOP_US_v4 稳健全能王（10年五重门禁认证：+648.7% / 回撤 12.49% / 夏普 1.35）。"""

    def __init__(self, cfg: Optional[Dict] = None) -> None:
        merged = {
            "min_atr_pct": 2.5,
            "min_sd_atr": 0.5,
            "reg1_min_rs": 0.15,
            "a_vol_mult": 1.2,
            "c_rsi2_thr": 3.0,
        }
        if cfg:
            merged.update(cfg)
        super().__init__(merged)

    @property
    def name(self) -> str:
        return "SOP_US_v4"
