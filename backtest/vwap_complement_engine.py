"""双锚点 VWAP 互补回放。只读复用原生信号、清算和账本，按开盘撮合、收盘排队。"""
from __future__ import annotations

import hashlib
import math
import struct
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from itertools import product
from types import SimpleNamespace

import numpy as np

if __package__:
    from . import chan_complement_engine as legacy, vwap_complement_indicators as ind
    from . import chan_complement_gates as gates
else:
    import chan_complement_gates as gates
    import chan_complement_engine as legacy
    import vwap_complement_indicators as ind

prev, d, cr, ref = legacy.prev, legacy.d, legacy.cr, legacy.ref
require, Journal = legacy.require, legacy.Journal
load_us, load_crypto = legacy.load_us, legacy.load_crypto
Q4, PIT, CORE, OOS = legacy.Q4, legacy.PIT, legacy.CORE, legacy.OOS
BASE_A1, BASE = legacy.BASE_A1, legacy.BASE
NATIVE = legacy.NATIVE
US_COMP, CR_COMP = "VWAP_US_COMP", "VWAP_CR_COMP"


@dataclass(frozen=True)
class VwapParams:
    market: str
    anchor: str
    mode: str
    period: str | None
    swing_len: int | None
    min_warmup_bars: int
    max_hold_bars: int
    cap_comp: int
    r_comp: float
    k: float = 2.
    poc_len: int = 40
    poc_bins: int = 24
    sl_atr: float = 1.5
    scope: str = "BEAR_AND_WARN"

    def __post_init__(self):
        require(self.market in ("US", "CR") and self.mode in ("BAND", "POC"), "未知市场或触发模式")
        periods = ("QUARTER", "MONTH") if self.market == "US" else ("MONTH", "WEEK")
        if self.anchor == "CALENDAR":
            require(self.period in periods and self.swing_len is None, "日历锚参数错误")
        else:
            require(self.anchor == "SWING" and self.period is None and (self.swing_len or 0) > 0,
                    "波段锚参数错误")
        require(self.scope in ("BEAR_ONLY", "BEAR_AND_WARN"), "未知美股场景")
        require(self.cap_comp in (1, 2) and self.max_hold_bars > 0 and self.min_warmup_bars > 0,
                "槽位、持有期或预热参数错误")
        require(self.r_comp in (.005, .0075) and self.sl_atr in (1.5, 2.), "风险或止损参数错误")

    @property
    def code(self):
        label = "CAL" if self.anchor == "CALENDAR" else "SWING"
        return f"VWAP_{self.market}_{label}_{self.mode}"


@dataclass(frozen=True)
class VwapCombo:
    us: VwapParams | None = None
    cr: VwapParams | None = None

    def __post_init__(self):
        require(self.us is None or self.us.market == "US", "美股参数错配")
        require(self.cr is None or self.cr.market == "CR", "加密参数错配")


def _centers():
    for mode in ("BAND", "POC"):
        yield VwapParams("US", "CALENDAR", mode, "QUARTER", None, 5, 15, 2, .005)
        yield VwapParams("US", "SWING", mode, None, 20, 5, 15, 2, .005)
        yield VwapParams("CR", "CALENDAR", mode, "MONTH", None, 10, 24, 1, .0075)
        yield VwapParams("CR", "SWING", mode, None, 30, 10, 24, 1, .0075)


VWAP_CENTERS = {p.code: p for p in _centers()}


@dataclass(frozen=True)
class Order(prev.Order):
    blind: int | str | None = None
    branch: str = ""
    tp_price: float | None = None


@dataclass(frozen=True)
class Frame:
    anchors: tuple
    poc: tuple | None


def data_fingerprint(market, bars):
    """按时间顺序纳入原始 OHLCV，不能仅凭标的、长度或最后日期命中缓存。"""
    digest = hashlib.sha256()
    pack = struct.Struct("<qq5d").pack
    if market == "US":
        for b in bars:
            digest.update(b["date"].encode("ascii"))
            digest.update(pack(b["year"], b["month"], b["open"], b["high"], b["low"],
                               b["close"], b["volume"]))
    else:
        for b in bars:
            digest.update(pack(b.open_ms, b.close_ms, b.open, b.high, b.low, b.close, b.volume))
    return digest.digest()


class IndicatorCache:
    """仅在调用方指定的批次内共享。锚点与 POC 各自按有效参数在 Indicators 内缓存。"""

    def __init__(self):
        self._series = {}

    def series(self, market, symbol, bars):
        key = market, data_fingerprint(market, bars), symbol
        if key not in self._series:
            self._series[key] = ind.Indicators(market, symbol, bars)
        return self._series[key]


def prepare(asset, params, cache=None):
    us = params.market == "US"
    factory = cache.series if cache is not None else ind.Indicators
    series = factory(params.market, asset.symbol if us else asset.sym,
                     asset.bars if us else asset.b4h)
    anchors = series.anchors(params.period or "SWING", params.swing_len)
    return Frame(anchors, series.poc(params.poc_len, params.poc_bins) if params.mode == "POC" else None)


def comp_signal(asset, i, frame, params, *, prior=None, scale=1.):
    """确认时冻结止损、止盈和真实收盘时刻。排期单独使用开盘标签。"""
    us = params.market == "US"
    if i < 1:
        return None
    if us:
        if (i < 200 or asset.symbol == "QQQUSDT" or asset.cat in ("etf_inv", "etf_pos")
                or not legacy.in_scope(params, prior)):
            return None
        close, before = asset.close[i], asset.close[i-1]
        sym, stamp = asset.symbol, asset.bars[i]["date"]
        confirmed = stamp
    else:
        if not legacy.low_adx(asset, i):
            return None
        b = asset.b4h[i]
        close, before = b.close, asset.b4h[i-1].close
        sym, stamp, confirmed = asset.sym, b.open_ms, b.close_ms
    a, atr = frame.anchors[i], asset.atr14[i]
    if (not a.ready(close, atr, params.min_warmup_bars) or not math.isfinite(a.vwap)
            or (us and atr / close < .025)):
        return None
    if params.mode == "BAND":
        side = ind.band_cross(frame.anchors[i-1], a, before, close, asset.atr14[i-1], atr,
                              min_warmup=params.min_warmup_bars, k=params.k)
    else:
        prev_poc, poc = frame.poc[i-1], frame.poc[i]
        if not (math.isfinite(prev_poc) and math.isfinite(poc)):
            return None
        if before <= prev_poc and poc < close < a.vwap:
            side = 1
        elif before >= prev_poc and a.vwap < close < poc:
            side = -1
        else:
            return None
    if not side or (us and side < 0) or side * (a.vwap - close) < .5 * atr:
        return None
    return Order(sym, stamp, side, atr, close - side * params.sl_atr * atr, (0,), 0.,
                 "A" if us else "VWAP", scale, source=US_COMP if us else CR_COMP,
                 confirmed_at=confirmed, blind=prior if us else "ADX_LT_25",
                 branch=params.code, tp_price=a.vwap)


def entry_rejection(o, ent):
    if o.d * (o.tp_price - ent) < .25 * o.atr:
        return "gap_past_vwap_tp"
    if not (ent > 0 and .5 * o.atr <= o.d * (ent - o.sl) <= 5. * o.atr):
        return prev.reject(o, ent)


def enter(active, log, o, ent, amount, risk, equity, t, i, fee, clipped, throttle, params=None):
    p = legacy.enter(active, log, o, ent, amount, risk, equity, t, i, fee, clipped, throttle, False)
    if params:
        x, = p.tranches
        x.tp, x.trail_mult = o.tp_price, 0.
        p.hold_bars = 0
        p.origin.update(init_sl=o.sl, fill_sd=o.d * (ent - o.sl), tp_price=x.tp,
                        max_hold_bars=params.max_hold_bars)
        log.interventions.add((o.sym, t))
        log.orders[-1].update(p.origin)
    return p


def queue_us(log, active, symbols, allowed, frames, params, di, ds, regime, prior, sp):
    eligible = []
    for u in symbols:
        sym = u.symbol
        i = u.by_date.get(ds)
        if i is None or (allowed is not None and sym not in allowed):
            continue
        p = active.get(sym)
        if p and p.source == NATIVE:
            continue
        if regime >= 1 and di - log.last_native.get(sym, -3) >= 3:
            native = d.us_signal(u, i, ds, regime, sp, d.BASE, None)
            if native:
                o = Order(**vars(native), confirmed_at=ds)
                if p:
                    log.conflict(ds, o, "symbol")
                else:
                    log.queue(o, log.pending, log.last_native, di)
                continue
        if params and not p and di - log.last_comp.get(sym, -3) >= 3:
            eligible.append((u, i))
    for u, i in sorted(eligible, key=lambda pair: pair[0].symbol):
        legacy.enqueue(log, comp_signal(u, i, frames[u.symbol], params, prior=prior))


def _model(params, baseline, market):
    require(baseline in (BASE_A1, BASE), "未知基线")
    require(params is None or params.market == market, "参数市场错配")
    # 仅适配冻结的账户汇总函数，不改变旧中心注册表。
    return SimpleNamespace(a=params if market == "US" else None, c=None,
                           b=params if market == "CR" else None, a1=baseline.a1,
                           code=params.code if params else baseline.code)


def us_run_vwap(data, pool=Q4, params=None, *, baseline=BASE_A1, start=None,
                end=prev.US_END, cfg=None, trace=False, cache=None):
    """保留原生账户的运算顺序。互补买单只能消费核心调仓后剩余现金。"""
    m = _model(params, baseline, "US")
    native_model = d.A1_US_150 if baseline.a1 else d.BASE
    cfg = cfg or d.us_cfg(pool == PIT)
    start = start or ref.US_START[pool]
    symbols = [u for u in ref.make_us_pools(data)[pool] if u.symbol not in cfg.exclude_symbols]
    by = {u.symbol: u for u in symbols}
    qqq = data["QQQUSDT"]
    regimes, shares = cr.build_clean_us_macro(qqq, data["VIX"])
    spy = cr.build_clean_spy_r63(data["SPYUSDT"])
    calendar = list(qqq.by_date)
    dates = [ds for ds in calendar if start <= ds <= end]
    active, eqs, idle, log = {}, [], [], Journal(trace, cfg)
    log.cash_rounding = []
    cash = peak = 10000.
    core, latched = 0., False
    allowed = year = None
    frames = {s: prepare(u, params, cache) for s, u in by.items()} if params else {}
    rounding = 0.
    sectors = cr.CUSTOM_8_SECTOR_MAP
    fee, slip = cfg.fee_side, cfg.slip_side

    def valuation(total, key):
        native = comp = 0.
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            fallback = p.entry if p.source == NATIVE else p.last_close
            price = u.bars[i][key] if i is not None else fallback
            total += p.qty * price
            if p.source == NATIVE:
                native += p.qty * price
            else:
                comp += p.qty * price
            if key == "close":
                log.mark_position(p, price, ds)
        return total, native, comp

    def sell_core(q, *, financing=False):
        nonlocal core, cash, rounding
        # 两种卖出路径分别保持洁净室的乘法顺序。
        sold = q * (op * (1. - slip)) if financing else q * op * (1. - slip)
        log.core_orders.append((ds, -q, sold, sold * fee))
        cash = (cash + rounding) + (sold - sold * fee)
        rounding = 0.
        core -= q
        if core < 1e-8:
            core = 0.

    def available_cash():
        return cash / (1. + fee) if reproduce else legacy.affordable(cash, fee)

    def debit_native(amount):
        # 洁净室按 cash/(1+fee) 满额买入，再分项扣费。仅将机器舍入尾差
        # 单列并原样带入估值与下一次结算，既不增加购买力也不抹去净值差。
        nonlocal cash, rounding
        balance = (cash + rounding) - (amount + amount * fee)
        require(balance >= -2 * math.ulp(cash), "原生买入超过现金")
        cash, rounding = max(0., balance), min(0., balance)

    for di, ds in enumerate(dates):
        reproduce = not log.last_comp
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        op = qb["open"]
        prior = regimes[calendar[qi-1]] if qi else 2
        frac = shares[calendar[qi-1]] if qi and di else 1.
        if cfg.pit_mode == "PIT_TOP30_DV_ANNUAL" and year != qb["year"]:
            year = qb["year"]
            allowed = d.pit_top30(symbols, ds)
        # 深熊与熔断用清仓后的权益降档，正常半配仍在原生撮合后处理。
        if (frac <= 0 or latched) and core > 0:
            sell_core(core)
        equity, sat, comp_mv = valuation(cash + rounding + core * op, "open")
        risk_mult = core_cap = 1.
        if cfg.dd_throttle and not latched:
            dd = (peak - equity) / peak
            if dd >= cfg.d2:
                risk_mult, core_cap = cfg.r2, cfg.c2
            elif dd >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1

        # 原生先成交，可卖出核心仓。互补仓不计入原生行业、槽位。
        native_syms = [s for s, p in active.items() if p.source == NATIVE]
        for o in sorted((v for v in log.pending if v.source == NATIVE), key=prev.priority):
            sym = o.sym
            if (latched or sym in active or len(native_syms) >= min(4, cfg.max_slots_a)
                    or (allowed is not None and sym not in allowed)):
                continue
            sec = sectors.get(sym, "其他")
            cnt = sum(sectors.get(s, "其他") == sec for s in native_syms)
            u = by[sym]
            i = u.by_date.get(ds)
            if i is None or cnt >= cfg.max_per_sector:
                continue
            ent = u.bars[i]["open"] * (1. + slip)
            scale = cfg.sector_scales[min(cnt, 2)]
            tilt = 1.75 / 1.50 if o.score >= .30 else (1.20 / 1.50 if o.score < .10 else 1.)
            native = equity * cfg.risk_pct * risk_mult * scale * tilt
            risk, clipped = prev.budget(o, equity, cfg.risk_pct * risk_mult * scale * tilt,
                                        risk_mult, native, reproduce=reproduce)
            room = min(equity * .50, equity - sat)
            target = prev.size(o, ent, risk, room, 50., equity=None if reproduce and not clipped else equity,
                               throttle=risk_mult)
            if target < 50:
                log.rejected.append((ds, o, prev.reject(o, ent)))
                continue
            capacity = (cash + rounding + core * (op * (1 - slip)) * (1 - fee)) / (1 + fee)
            need = target + target * fee
            if cash + rounding < need and core > 0:
                sell_core(min(core, (need - (cash + rounding)) / (op * (1 - slip) * (1 - fee))),
                          financing=True)
            amount = min(target, available_cash())
            if comp_mv and target > capacity:
                planned = min(target, capacity + comp_mv / (1 + fee))
                if planned >= 50 and planned > amount:
                    log.conflict(ds, o, "cash", planned, amount if amount >= 50 else 0.)
            if amount < 50:
                log.rejected.append((ds, o, "below_min_notional"))
                continue
            debit_native(amount)
            enter(active, log, o, ent, amount, risk, equity, ds, i, amount * fee,
                  clipped, risk_mult)
            sat += amount
            native_syms.append(sym)

        # 核心调仓先于互补买入；卖侧只看未扣减互补仓的原始目标。
        eq2, sats, comp_mv = valuation(cash + rounding + core * op, "open")
        share = 0. if latched else min(frac, core_cap)
        diff = legacy.core_delta(eq2, sats, comp_mv, core * op, share)
        if diff > 0:
            buy = min(diff, available_cash())
            if buy >= 50:
                qty = buy / (op * (1. + slip))
                log.core_orders.append((ds, qty, buy, buy * fee))
                core += qty
                debit_native(buy)
        elif diff < 0:
            sell_core(core if share <= 0 else min(core, -diff / op))

        for o in log.pending:
            if o.source != US_COMP:
                continue
            u = by[o.sym]
            i = u.by_date.get(ds)
            reason = None
            if latched or not legacy.in_scope(params, prior) or not legacy.in_scope(params, o.blind):
                reason = "regime_or_breaker"
            elif allowed is not None and o.sym not in allowed:
                reason = "pit_removed"
            elif i is None:
                reason = "missing_next_bar"
            elif o.sym in active or len(active) - len(native_syms) >= params.cap_comp:
                reason = "slots"
            if reason:
                log.rejected.append((ds, o, reason))
                continue
            eq, native_mv, comp_mv = valuation(cash + core * op, "open")
            ent = u.bars[i]["open"] * (1. + slip)
            reason = entry_rejection(o, ent)
            if reason:
                log.rejected.append((ds, o, reason))
                continue
            risk = eq * params.r_comp * risk_mult
            room = min(legacy.affordable(cash, fee), max(0., eq - native_mv - core * op - comp_mv))
            amount = prev.size(o, ent, risk, room, 50., equity=eq, throttle=risk_mult)
            if not amount:
                log.rejected.append((ds, o, prev.reject(o, ent)))
                continue
            cash -= amount + amount * fee
            enter(active, log, o, ent, amount, risk, eq, ds, i, amount * fee,
                  False, risk_mult, params)
            log.last_comp[o.sym] = di
        log.pending.clear()
        if params:
            require(cash >= 0. and core >= 0., "现货现金透支")
            if trace:
                _, native_mv, comp_mv = valuation(0., "open")
                log.open_audit.append((ds, cash, native_mv, comp_mv, core * op))

        # 当日低价、到期收盘价只能在全部开盘撮合后使用。
        for sym, p in list(active.items()):
            u = by[sym]
            i = u.by_date.get(ds)
            if i is None:
                continue
            b = u.bars[i]
            x, = p.tranches
            if p.source == US_COMP:
                hit = legacy.comp_exit(p, SimpleNamespace(**b))
            else:
                if i <= p.entry_i or b["low"] > x.cur_sl:
                    continue
                hit = ("SL_GAP" if b["open"] <= x.cur_sl else "SL_HIT", min(b["open"], x.cur_sl))
            if hit:
                tag, price = hit
                cash = (cash + rounding) + d.settle(p, x, price, ds, tag, cfg, log)
                rounding = 0.
                log.exits[-1].update(p.origin, exit_reason=tag)
                del active[sym]

        _, sats, comp_mv = valuation(0., "close")
        eq = cash + rounding + core * qb["close"] + sats + comp_mv
        peak = max(peak, eq)
        latched |= cfg.breaker_dd > 0 and (peak - eq) / peak >= cfg.breaker_dd
        log.slot_bars += len(active)
        log.qqq_weight_sum += core * qb["close"] / eq if eq > 0 else 0.
        if di and shares[ds] != shares[dates[di - 1]]:
            log.macro_switches += 1
        eqs.append(eq)
        idle.append(max(0., cash) / max(eq, 1e-9))
        if not latched:
            for sym, p in active.items():
                u = by[sym]
                i = u.by_date.get(ds)
                if i is not None and p.source == NATIVE:
                    d.trail_position(p, native_model, u.high[i], u.low[i], u.atr14[i], i)
            queue_us(log, active, symbols, allowed, frames, params, di, ds,
                     regimes[ds], prior, spy.get(ds, math.nan))
        log.snapshot(ds, active, cash, peak, latched, core, allowed)
        if trace:
            log.cash_rounding.append(rounding)
    require(len(dates) == len(eqs) > 0, "回放日历为空或错位")
    for order in log.orders:
        if order["source"] == US_COMP:
            require(max(order["actual_risk_pct"], order["risk"] / order["equity"])
                    <= .0175 * order["throttle"], "互补单笔风险越界")
    resized = sum(actual > 0 for *_, actual in log.conflicts)
    return prev.prior.result(m, cfg, dates, eqs, latched, log, active, frames,
                             comp_blocked_native_count=len(log.conflicts) - resized,
                             comp_resized_native_count=resized, _idle_frac=idle, _regimes=regimes)


def queue_crypto(log, active, coins, frames, m, cfg, btc, t):
    candidates = []
    for sym, cd in coins.items():
        i = cd.idx4h.get(t)
        p = active.get(sym)
        if i is None or (p and p.source == NATIVE):
            continue
        if i - log.last_native.get(sym, -4) >= 4:
            native = d.crypto_signal(cd, i, None, d.BASE, cfg, btc)
            if native:
                o = Order(**vars(native), confirmed_at=cd.b4h[i].close_ms)
                if p:
                    log.conflict(t, o, "symbol")
                else:
                    log.queue(o, log.pending, log.last_native, i)
                continue
        if m.b and not p and i - log.last_comp.get(sym, -4) >= 4 and legacy.low_adx(cd, i):
            candidates.append((sym, i))
    for sym, i in sorted(candidates):
        cd = coins[sym]
        vol = btc.get(cd.b4h[i].utc_key, math.nan)
        scale = cfg.btc_vol_risk_mult if vol > cfg.btc_atr_high_thr else 1.
        legacy.enqueue(log, comp_signal(cd, i, frames[sym], m.b, scale=scale))


def match_crypto(log, active, coins, t, cash, risk_mult, m, cfg):
    def priority(o):
        return prev.priority(o) if o.source == NATIVE else (True, 0., o.sym)

    for o in sorted(log.pending, key=priority):
        cd = coins[o.sym]
        i = cd.idx4h.get(t)
        comp = o.source == CR_COMP
        if i is None or t != o.time + d.H4 or o.sym in active:
            if comp:
                log.rejected.append((t, o, "symbol" if o.sym in active else "missing_next_bar"))
            continue
        if comp and (i == 0 or cd.b4h[i-1].open_ms != o.time
                     or not legacy.low_adx(cd, i-1) or not legacy.low_adx(cd, i)):
            log.rejected.append((t, o, "adx_or_weekend"))
            continue
        peers = list(active.values())
        comps = [p for p in peers if p.source == CR_COMP]
        if comp and len(comps) >= m.b.cap_comp:
            log.rejected.append((t, o, "cap_comp"))
            continue
        count = sum(p.d == o.d for p in peers)
        if not comp and o.eng == "DC" and sum(p.eng == "DC" for p in peers) >= cfg.dc_max_slots:
            continue
        # 与洁净室相同，现金权益扣已平仓费用，存量按开仓名义额。
        avail = cash * 3. - sum(p.notional for p in peers)
        ent = cd.b4h[i].open
        if comp:
            reason = entry_rejection(o, ent)
            if reason:
                log.rejected.append((t, o, reason))
                continue
            eff = m.b.r_comp * o.scale * (cfg.short_risk_mult if o.d < 0 else 1.) * risk_mult
        else:
            eff = (cfg.risk_pct * risk_mult * cfg.same_dir_scales[min(count, 2)]
                   * (cfg.dc_risk_mult if o.eng == "DC" else 1.)
                   * (cfg.short_risk_mult if o.d < 0 else 1.) * o.scale)
        # 首次互补成交前，原生单保持基准浮点路径。互补单始终执行风险封顶。
        reproduce = not log.last_comp and not comp
        risk, clipped = prev.budget(o, cash, eff, risk_mult, cash * eff, reproduce=reproduce)

        def sized(room):
            if room <= 50:
                return 0.
            return prev.size(o, ent, risk, min(cash * .714, room), 20.,
                             equity=None if reproduce and not clipped else cash, throttle=risk_mult)

        full = len(peers) >= 3 or (not comp and count >= cfg.max_same_dir)
        amount = 0. if full else sized(avail)
        if not comp and comps and count - sum(p.d == o.d for p in comps) < cfg.max_same_dir:
            planned = sized(avail + sum(p.notional for p in comps))
            if planned > amount:
                log.conflict(t, o, "slots" if full else "leverage", planned, amount)
        if not amount:
            reason = "slots" if full else "leverage" if avail <= 50 else prev.reject(o, ent)
            log.rejected.append((t, o, reason))
            continue
        enter(active, log, o, ent, amount, risk, cash, t, i, amount * cfg.fee_side,
              clipped, risk_mult, m.b if comp else None)
        cap = .0143 * risk_mult
        if reproduce and not clipped:
            # 基准单按原始预算和止损距离核对，避免从数量反算比例引入舍入差。
            require(risk <= cash * cap and amount <= risk / (o.d * (ent - o.sl)) * ent,
                    "加密原生风险越界")
        else:
            require(max(log.orders[-1]["actual_risk_pct"], risk / cash) <= cap, "加密单笔风险越界")
        if comp:
            log.last_comp[o.sym] = i
        used = sum(p.notional for p in active.values())
        require(amount <= .714 * cash and used <= 3. * cash, "加密名义额越界")
        if log.states is not None:
            log.open_audit.append((t, cash, amount, used, len(active), len(comps) + int(comp)))
    log.pending.clear()


def crypto_run_vwap(bundle, params=None, *, baseline=BASE_A1, oos=False, cfg=None,
                    start=None, end=None, trace=False, cache=None):
    m = _model(params, baseline, "CR")
    cfg = cfg or d.crypto_cfg(oos)
    key = "oos" if oos else "main"
    coins = {s: cd for s, cd in bundle["coins_" + key][40].items() if s not in cfg.exclude_symbols}
    btc = bundle["btc_atrp_" + key]
    rates = {} if oos else bundle["funding_main"]
    start = d.ms(start or ("2018-01-01" if oos else "2021-01-01"))
    end = d.ms(end or ("2021-01-01" if oos else "2027-01-01"))
    frames = {sym: prepare(cd, params, cache) for sym, cd in coins.items()} if params else {}
    times = sorted({b.open_ms for cd in coins.values() for b in cd.b4h if start <= b.open_ms < end})
    cash = peak = 10000.
    active, daily, free, curve = {}, {}, {}, []
    log = Journal(trace, cfg, rates)
    latched = False
    for t in times:
        mtm = cash
        for sym, p in active.items():
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is not None:
                mtm += p.d * p.qty * (cd.b4h[i].open - p.entry)
            elif p.source == CR_COMP:
                mtm += p.d * p.qty * (p.last_close - p.entry)
            if p.source == CR_COMP:
                mtm -= p.entry_fee + d.funding(rates.get(sym), p.start, t, p.d, p.notional,
                                               cfg.synthetic_8h_fund_rate)
        risk_mult = 1.
        if cfg.dd_throttle and not latched:
            dd = (peak - mtm) / peak
            risk_mult = cfg.m2 if dd >= cfg.d2 else (cfg.m1 if dd >= cfg.d1 else 1.)
        if not latched:
            match_crypto(log, active, coins, t, cash, risk_mult, m, cfg)

        for sym, p in list(active.items()):
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is None:
                continue
            b = cd.b4h[i]
            x, = p.tranches
            hit = legacy.comp_exit(p, b) if p.source == CR_COMP else prev.exit_price(p.d, x, b)
            if hit:
                tag, price = hit
                # 跳空成交有确切开盘时刻，不能多扣开盘后才落账的资金费。
                # 其余盘中触价沿用洁净室的收盘时间标签。
                at_open = tag == "SL_GAP" or (tag == "TP" and p.d * (b.open - x.tp) >= 0)
                exit_ms = b.open_ms if p.source == CR_COMP and at_open else b.close_ms
                cash += d.settle(p, x, price, exit_ms, tag, cfg, log, rates.get(sym))
                log.exits[-1].update(p.origin, exit_reason=tag)
                del active[sym]

        eq, notional = cash, 0.
        # 缺行情只沿用旧价，估值时刻不超过该时段实际收盘。
        bar_end = max(cd.b4h[cd.idx4h[t]].close_ms for cd in coins.values() if t in cd.idx4h)
        for sym, p in active.items():
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is not None:
                b = cd.b4h[i]
                price, stamp = b.close, b.close_ms
            else:
                price = p.last_close if p.source == CR_COMP else p.entry
                stamp = bar_end
            if i is not None or p.source == CR_COMP:
                eq += p.d * p.qty * (price - p.entry)
                notional += p.qty * price
            cost = log.mark_position(p, price, stamp)
            if p.source == CR_COMP:
                eq -= cost
        peak = max(peak, eq)
        latched |= cfg.breaker_dd > 0 and (peak - eq) / peak >= cfg.breaker_dd
        ds = datetime.fromtimestamp(t / 1000, timezone.utc).date().isoformat()
        daily[ds] = eq
        free[ds] = max(0., eq - notional / 5.) / max(eq, 1e-9)
        log.slot_bars += len(active)
        curve.append(eq)
        for sym, p in active.items():
            cd = coins[sym]
            i = cd.idx4h.get(t)
            if i is not None and p.source == NATIVE:
                b = cd.b4h[i]
                d.trail_position(p, d.BASE, b.high, b.low, cd.atr14[i], i)
        if not latched:
            queue_crypto(log, active, coins, frames, m, cfg, btc, t)
        log.snapshot(t, active, cash, peak, latched)
    # 风险已在逐单成交时按是否处于基准路径检查。
    require(daily, "回放日历为空")
    resized = sum(actual > 0 for *_, actual in log.conflicts)
    return prev.prior.result(m, cfg, list(daily), list(daily.values()), latched, log, active, frames,
                             comp_blocked_native_count=len(log.conflicts) - resized,
                             comp_resized_native_count=resized,
                             _free_frac=list(free.values()), _4h_eq=curve, _times=times,
                             leverage_basis=legacy.LEVERAGE_BASIS)


def check_unaffected(base_leg, trial_leg):
    """净值必须逐日相等，账户、净值序列与账本必须分别构造。"""
    require(trial_leg is not base_leg, "账户复用")
    for key in ("_eq", "_journal", "_trade_log", "_active"):
        require(trial_leg[key] is not base_leg[key], f"未受影响侧复用 {key}")
    require(base_leg["_dates"] == trial_leg["_dates"] and
            len(base_leg["_dates"]) == len(base_leg["_eq"]) > 0, "未受影响侧日期错位")
    errors = [abs(a - b) for a, b in zip(base_leg["_eq"], trial_leg["_eq"], strict=True)]
    require(all(map(math.isfinite, errors)), "未受影响侧净值非有限")
    max_error = max(errors)
    require(max_error == 0., f"未受影响侧净值偏差 {max_error}")
    return max_error


def rerun_unaffected(base_leg, raw, pool, *, baseline=BASE_A1, **options):
    """raw 为美股原始数据集或加密行情和资金费数据包。每次重建完整账户。"""
    if pool in ref.US_POOLS:
        trial = us_run_vwap(raw, pool, baseline=baseline, **options)
    else:
        require(pool in (CORE, OOS), "未知单腿")
        trial = crypto_run_vwap(raw, baseline=baseline, oos=pool == OOS, **options)
    check_unaffected(base_leg, trial)
    return trial


# 阶段 2B。主邻域只改变锚定参数、触发参数、初始止损和单笔风险。
def vwap_grid(code):
    p = VWAP_CENTERS[code]
    us = p.market == "US"
    if p.anchor == "CALENDAR":
        axis, values = "period", ("MONTH", "QUARTER") if us else ("WEEK", "MONTH")
    else:
        axis, values = "swing_len", (15, 20, 30) if us else (20, 30, 42)
    trigger, levels = ("k", (1.5, 2., 2.5)) if p.mode == "BAND" else ("poc_len", (30, 40, 60))
    for a, b, sl, risk in product(values, levels, (1.5, 2.), (.005, .0075)):
        yield replace(p, **{axis: a, trigger: b}, sl_atr=sl, r_comp=risk)


def vwap_neighbors(params):
    require(params == VWAP_CENTERS.get(params.code), "邻域必须以正式中心为锚")
    return tuple(p for p in vwap_grid(params.code) if p != params)


def vwap_ablations(code):
    p = VWAP_CENTERS[code]
    us = p.market == "US"
    yield replace(p, min_warmup_bars=10 if us else 5)
    for n in ((10, 20) if us else (12, 36)):
        yield replace(p, max_hold_bars=n)
    yield replace(p, cap_comp=1 if us else 2)
    if us:
        yield replace(p, scope="BEAR_ONLY")
    if p.mode == "POC":
        for bins in (16, 32):
            yield replace(p, poc_bins=bins)


def vwap_calendar_duals():
    return tuple(replace(p, period="MONTH" if p.market == "US" else "WEEK")
                 for p in VWAP_CENTERS.values() if p.anchor == "CALENDAR")


def combo_neighbors(combo):
    require(combo.us and combo.cr, "组合缺少一侧中心")
    return (tuple(replace(combo, us=p) for p in vwap_neighbors(combo.us))
            + tuple(replace(combo, cr=p) for p in vwap_neighbors(combo.cr)))


def judge_vwap(params, *, joints, legs, unchanged, blind, friction, winners, counts,
               neighbors, paths, baseline=BASE_A1):
    """接收未舍入差值。邻点可用映射或键值对序列，后者保留重复键供检查。"""
    require(baseline == BASE_A1, "仅 BASE_A1 可签发")
    if isinstance(params, VwapCombo):
        expected = combo_neighbors(params)
        us, crypto = params.us, params.cr
        code = "US_CR_COMBO"
    else:
        expected = vwap_neighbors(params)
        us = params if params.market == "US" else None
        crypto = params if params.market == "CR" else None
        code = params.code
    m = SimpleNamespace(a=us, b=crypto, c=None)
    pairs = list(neighbors.items() if isinstance(neighbors, Mapping) else neighbors)
    require(len(pairs) == len(expected) and {p for p, _ in pairs} == set(expected),
            "邻点缺失、重复或混入非主网格参数")
    require(all(gates.finite(row.get(k)) for _, row in pairs for k in gates.SHORT),
            "邻点双短窗证据缺失或非法")
    votes = sum(all(row[k] > 0 for k in gates.SHORT) for _, row in pairs)
    needed = math.ceil(2 * len(expected) / 3)
    stress = (d.US_STRESS if us else ()) + (d.CR_STRESS if crypto else ())
    checks = {
        "1": gates.joint_gate(joints),
        "2": gates.long_gate(m, legs, unchanged, blind, {}),
        "3": all(gates.valid_delta(friction.get(k, {})) and friction[k]["calmar"] > 0
                 and gates.finite(friction[k].get("trips")) and friction[k]["trips"] <= 0
                 for k in stress),
        "4": all(gates.finite(winners.get(k)) and winners[k] <= .05 for k in legacy.WINDOWS),
        "5": gates.sample_gate(m, counts) and votes >= needed,
        "6": all(gates.path_gate(paths.get(k, {})) for k in gates.SHORT),
    }
    return dict(code=code, gates=checks, passed=all(checks.values()), votes=votes, needed=needed,
                neighbor_count=len(expected), calmar={k: joints.get(k, {}).get("calmar") for k in gates.JOINT})


def select_vwap_combo(verdicts):
    if isinstance(verdicts, str):
        verdicts = gates.strict_json(verdicts)
    selected = {}
    for code, row in verdicts.items():
        require(code in VWAP_CENTERS and row.get("code", code) == code, "非正式中心或裁决错配")
        if row["passed"] is not True or not all(row["gates"].get(str(i)) is True for i in range(1, 7)):
            continue
        x = row["calmar"]
        require(all(gates.finite(x.get(k)) for k in gates.JOINT), "组合排名缺失")
        rank = (-.5 * (x["Q4_59"] + x["PIT_59"]), -math.fsum(x[k] for k in gates.JOINT) / 4,
                -x["PIT_59"], code)
        market = VWAP_CENTERS[code].market
        if market not in selected or rank < selected[market]:
            selected[market] = rank
    if len(selected) < 2:
        return {"skipped_reason": "fewer_than_2_markets_passed"}
    return VwapCombo(*(VWAP_CENTERS[selected[k][-1]] for k in ("US", "CR")))


def _crypto_diagnostics(base, trial, flow):
    """同信号配对原生仓，未成交比例乘该仓基准损益。未匹配单独计数。"""
    pnl = {}
    for _, sym, start, source, _, value in base["_journal"].flows:
        if source == NATIVE:
            pnl[sym, start] = pnl.get((sym, start), 0.) + value
    fills = {prev.life_key(o)[:-1]: o for o in base["_journal"].orders if o["source"] == NATIVE}
    costs = []
    log = trial["_journal"]
    for _, o, _, planned, actual in log.conflicts:
        match = fills.get(prev.signal_key(o, None)[:-1])
        if match:
            costs.append(pnl[o.sym, match["entry_time"]] * (1. - actual / planned if planned else 1.))
    result = dict(blocked=trial["comp_blocked_native_count"], resized=trial["comp_resized_native_count"],
                  unmatched=len(log.conflicts) - len(costs), estimated_cost=math.fsum(costs),
                  net=flow["net"], correlation=flow["correlation"])
    if trial["_dates"][0].startswith("2021"):
        n = sum(day.startswith("2021") for day in trial["_dates"])
        result["year_2021"] = dict(
            base=gates.metrics([10000., *base["_eq"][:n]]),
            trial=gates.metrics([10000., *trial["_eq"][:n]]),
            net=math.fsum(row.get((CR_COMP, "ADX_LT_25"), 0.) for day, row in flow["rows"].items()
                          if day.startswith("2021")),
            fills=sum(o["source"] == CR_COMP and o["entry_time"] < d.ms("2022-01-01")
                      for o in log.orders))
    return result


def gate_deltas(base, trial, params):
    """配对单腿的原始指标差、未受影响侧校验、成交流水与盲区。"""
    us = params.us if isinstance(params, VwapCombo) else params.market == "US"
    crypto = params.cr if isinstance(params, VwapCombo) else params.market == "CR"
    legs, unchanged, blind, winners = {}, {}, {}, {}
    counts = {"a": {}, "b": {}}
    for pool in legacy.WINDOWS:
        a, b = base[pool], trial[pool]
        require(a["code"] == BASE_A1.code, "单腿不是主基准")
        is_us = pool in ref.US_POOLS
        if not (us if is_us else crypto):
            unchanged[pool] = check_unaffected(a, b)
        else:
            flow = gates.daily_flows(b)
            blind[pool] = flow["net"]
            if not is_us:
                blind.setdefault("diagnostics", {})[pool] = _crypto_diagnostics(a, b, flow)
            if pool == CORE:
                blind["correlation"] = flow["correlation"]
            counts["a" if is_us else "b"][pool] = sum(
                o["source"] == (US_COMP if is_us else CR_COMP) for o in b["_journal"].orders)
        legs[pool] = gates.difference(a, b)
        winners[pool] = prev.winner_check(a, b)["loss"]
    return dict(legs=legs, unchanged=unchanged, blind=blind, counts=counts, winners=winners)


def vwap_account(data, bundle, key, params=None, *, baseline=BASE_A1, raw=False, cache=None):
    """四个联合窗各自独立起跑。raw 仅用于关闭降档和熔断后的耦合抽样。"""
    require(key in legacy.JOINT_WINDOWS, "未知联合窗")
    label, term = key.split("_")
    pool, start = legacy.g.POOLS[label], legacy.g.TERMS[term]
    if isinstance(params, VwapCombo):
        us, crypto = params.us, params.cr
    else:
        us = params if params and params.market == "US" else None
        crypto = params if params and params.market == "CR" else None
    u = us_run_vwap(data, pool, us, start=start, end=prev.CR_END, baseline=baseline,
                    cfg=d.us_cfg(pool == PIT, raw), cache=cache)
    c = crypto_run_vwap(bundle, crypto, cfg=d.crypto_cfg(raw=raw), baseline=baseline, cache=cache)
    if term == "89":
        oos = crypto_run_vwap(bundle, crypto, oos=True, cfg=d.crypto_cfg(True, raw),
                              baseline=baseline, cache=cache)
        c = d.splice(oos, c)
    joint = legacy.g.joint(u, c, start)
    require((joint["start"], joint["end"]) == legacy.JOINT_WINDOWS[key], "联合日历错位")
    return dict(us=u, crypto=c, joint=joint)


def coupled_paths(base, trial):
    """两池分别传入关闭降档和熔断的短窗原始账户。"""
    return {k: gates.coupled_calmar(base[k], trial[k]) for k in gates.SHORT}


US_CUTS = ("2012-12-31", "2022-06-30")
OOS_CUT = "2019-12-31 23:59"
CORE_CUTS = ("2023-06-30 23:59", "2024-06-15 12:00", "2024-12-31 23:59")


def _crypto_cut_input(cut):
    """只读目标池的原始文件，先剔除未收盘柱与越界费率，再构造日线和指标。"""
    require(cut in (*CORE_CUTS, OOS_CUT), "未知加密截点")
    limit = d.ms(cut) + (59999 if cut.endswith("23:59") else -1)
    if cut == OOS_CUT:
        key, symbols, root, prefix = "oos", cr.OOS6, cr.DATA_CRYPTO_AUDIT, "oos18"
    else:
        key, symbols, root, prefix = "main", cr.CORE6, cr.DATA_CRYPTO_4H, "crypto"
    raw = {}
    for sym in symbols:
        bars = cr.load_crypto_4h_csv(root / f"{prefix}_{sym}_4h.csv")
        raw[sym] = [b for b in bars if b.close_ms <= limit]
        require(raw[sym], f"{sym} 截点无行情")
    daily = {s: prev.prior.completed_days(bars, limit) for s, bars in raw.items()}
    btc = daily["BTCUSDT"]
    rs = prev.prior.relative63(btc)
    coins = {s: prev.prior.CoinData(s, bars, daily[s], rs) for s, bars in raw.items()}
    atr = cr.cr_atr_4h(btc, 14)
    keys = sorted({b.utc_key for b in raw["BTCUSDT"]})
    atrp = {key: atr[i-1] / btc[i-1].close if i else math.nan for i, key in enumerate(keys)}
    rates = {}
    if key == "main":
        for sym in symbols:
            rates[sym] = cr.load_funding_csv(cr.DATA_CRYPTO_AUDIT / f"funding_{sym}.csv", limit)
    return limit, {"coins_" + key: {40: coins}, "btc_atrp_" + key: atrp, "funding_main": rates}


def _numeric_prefix(full, part, label):
    # NaN 仅与同一位置的 NaN 匹配，有限值不使用公差。
    require(np.array_equal(np.asarray(full[:len(part)]), np.asarray(part), equal_nan=True),
            f"{label} 截断不一致")


def _check_features(full, part, market, caches):
    """每一侧独立递推，只在比较时截取全量输出。"""
    for sym, asset in part.items():
        original = full[sym]
        a, b = ((u.bars if market == "US" else u.b4h) for u in (original, asset))
        require(a is not b and a[:len(b)] == b, f"{sym} 原始行情错位")
        x, y = (cache.series(market, sym, bars) for cache, bars in zip(caches, (a, b)))
        require(x is not y, "复用全量指标")
        for feature in ("liquidity", "money"):
            left, right = getattr(x, feature), getattr(y, feature)
            for field in right._fields:
                values = getattr(right, field)
                if isinstance(values, tuple):
                    require(len(values) == len(b), "特征长度错位")
                    _numeric_prefix(getattr(left, field), values, f"{sym} {field}")
        require(x.narrow.nr7[:len(b)] == y.narrow.nr7 and
                x.narrow.nr7_in_3[:len(b)] == y.narrow.nr7_in_3, f"{sym} NR7 截断不一致")
        _numeric_prefix(original.atr14, asset.atr14, f"{sym} ATR")
        if market == "CR":
            _numeric_prefix(original.day_adx14, asset.day_adx14, f"{sym} ADX")
            _numeric_prefix(original.rs63, asset.rs63, f"{sym} RS63")


def _check_breadth(full, part):
    a, b = ind.Breadth(full), ind.Breadth(part)
    result = {}
    for pool in (PIT, Q4):
        x, y = a.history(pool), b.history(pool)
        require(x is not y and x[:len(y)] == y and len(y) == len(part["QQQUSDT"].bars),
                f"{pool} 广度不一致")
        for day in y:
            require(a.at_entry(day.date, pool) == b.at_entry(day.date, pool), "广度双滞后错位")
        result[pool] = len(y)
    return result


def _check_replay(full, part, limit, crypto):
    axis, nav = ("_times", "_4h_eq") if crypto else ("_dates", "_eq")
    times = [t for t in full[axis] if t <= limit]
    n = len(times)
    require(0 < n < len(full[axis]) and times == part[axis] and full[nav][:n] == part[nav],
            "截断日历或净值不一致")
    if crypto:
        # 午间截断的最后一天按最后实际收盘估值，不与当日午夜净值比较。
        daily = {datetime.fromtimestamp(t/1000, timezone.utc).date().isoformat(): eq
                 for t, eq in zip(times, full[nav][:n], strict=True)}
        require(list(daily) == part["_dates"] and list(daily.values()) == part["_eq"],
                "加密日净值不一致")
    else:
        require(full["_idle_frac"][:n] == part["_idle_frac"], "闲置现金不一致")
    a, b = full["_journal"], part["_journal"]
    if not crypto:
        require(a.cash_rounding[:n] == b.cash_rounding, "原生结算尾差错位")
    require(len(b.states) == n and a.states[:n] == b.states, "持仓、队列、冷却或止盈快照不一致")
    pending, native, comp, remaining = a.states[n-1][-4:]
    require((tuple(b.pending), b.last_native, b.last_comp) == (pending, native, comp),
            "期末队列或冷却不一致")
    actual = tuple((s, p.origin["max_hold_bars"] - p.hold_bars, p.tranches[0].tp)
                   for s, p in part["_active"].items() if p.source != NATIVE)
    require(actual == remaining, "剩余持有期或冻结目标不一致")
    for name in ("flows", "changes", "extra_changes", "conflicts", "open_audit", "core_orders", "rejected"):
        require([x for x in getattr(a, name) if x[0] <= limit] == getattr(b, name),
                f"{name} 流水不一致")
    for name, field in (("orders", "time"), ("exits", "time"), ("lives", "end")):
        require([x for x in getattr(a, name) if x[field] <= limit] == getattr(b, name),
                f"{name} 流水不一致")
    require([o for o in a.signals if o.confirmed_at <= limit] == b.signals, "信号不一致")
    require({x for x in a.interventions if x[1] <= limit} == b.interventions, "成交标记不一致")
    for sym, frame in part["_frames"].items():
        orig = full["_frames"][sym]
        require(frame.anchors is not orig.anchors and frame.anchors == orig.anchors[:len(frame.anchors)],
                f"{sym} 锚点不一致")
        if orig.poc is not None:
            require(frame.poc is not orig.poc and len(frame.poc) == len(frame.anchors), "POC 未独立重建")
            _numeric_prefix(orig.poc, frame.poc, f"{sym} POC")
    return dict(bars=n, max_error=0., pending=len(b.pending), open_count=len(part["_active"]),
                flows=len(b.flows), symbols=len(part["_frames"]), last=times[-1])


def check_us_cut(cut, *, full_data=None):
    require(cut in US_CUTS, "未知美股截点")
    full = load_us() if full_data is None else full_data
    part = load_us(cut)
    require(max(part["QQQUSDT"].by_date) == cut and
            all(max(u.by_date) <= cut for u in part.values()), "美股行情越界")
    caches = IndicatorCache(), IndicatorCache()
    _check_features(full, part, "US", caches)
    breadth = _check_breadth(full, part)
    rows = {}
    for code, p in VWAP_CENTERS.items():
        if p.market == "US":
            a, b = (us_run_vwap(data, PIT, p, trace=True, cache=cache)
                    for data, cache in zip((full, part), caches))
            rows[code] = dict(_check_replay(a, b, cut, False), breadth=breadth)
            del a, b
    return rows


def check_crypto_cut(cut, *, full_bundle=None):
    full = load_crypto() if full_bundle is None else full_bundle
    limit, part = _crypto_cut_input(cut)
    oos = cut == OOS_CUT
    key = "coins_oos" if oos else "coins_main"
    left, right = full[key][40], part[key][40]
    require(set(left) == set(right), "加密标的缺失")
    funding_last = {}
    for sym, cd in right.items():
        require(cd.b4h == [b for b in left[sym].b4h if b.close_ms <= limit], "加密收盘柱错位")
        if not oos:
            rates = part["funding_main"][sym]
            expected = [(t, r) for t, r in zip(*full["funding_main"][sym], strict=True) if t <= limit]
            require(expected and list(zip(*rates, strict=True)) == expected, "资金费截断错位")
            funding_last[sym] = rates[0][-1]
    caches = IndicatorCache(), IndicatorCache()
    _check_features(left, right, "CR", caches)
    rows = {}
    for code, p in VWAP_CENTERS.items():
        if p.market == "CR":
            a, b = (crypto_run_vwap(data, p, oos=oos, trace=True, cache=cache)
                    for data, cache in zip((full, part), caches))
            rows[code] = dict(_check_replay(a, b, limit, True), limit=limit,
                              funding_last=funding_last, skipped_reason="us_only_breadth")
            del a, b
    return rows


def verify_truncations():
    data, bundle = load_us(), load_crypto()
    rows = {cut: check_us_cut(cut, full_data=data) for cut in US_CUTS}
    for cut in (OOS_CUT, *CORE_CUTS):
        rows[cut] = check_crypto_cut(cut, full_bundle=bundle)
    require(len(rows) == 6 and all(len(group) == 4 for group in rows.values()), "截断组数错误")
    return rows


# 阶段 2C。只消费已完成回放的账本，不向订单或仓位写入特征。
PERM_RUNS, PERM_SEED = 5000, 20261228
PRIMARY = ("LV", "SM_DIFF", "NR7", "BPI_PIT_SIGNAL")
BPI_GROUPS = ("BPI_MID", "BPI_PANIC_TURN", "BPI_TOP_DIV", "BPI_LOW_30", "BPI_HIGH_70")
STRATA = {
    "LV": ("LV_NONE", "LV_SAME", "LV_OPPOSITE"),
    "SM_DIFF": ("SM_NEUTRAL", "SM_ALIGNED", "SM_ADVERSE"),
    "NR7": ("NON_NR7", "NR7"),
    "NR7_IN_3": ("NON_NR7_IN_3", "NR7_IN_3"),
}


def _permutations(values):
    rng = np.random.default_rng(PERM_SEED)
    for start in range(0, PERM_RUNS, 128):
        n = min(128, PERM_RUNS - start)
        yield rng.permuted(np.broadcast_to(values, (n, len(values))), axis=1)


def permutation_difference(group, reference):
    a, b = np.asarray(group, float), np.asarray(reference, float)
    if not len(a) or not len(b):
        return dict(status="empty_group", delta_mean_r=None, p_perm=None)
    delta = float(a.mean() - b.mean())
    if not np.ptp(a) or not np.ptp(b):
        return dict(status="zero_variance", delta_mean_r=delta, p_perm=None)
    hits = 0
    for sample in _permutations(np.r_[a, b]):
        diff = sample[:, :len(a)].mean(axis=1) - sample[:, len(a):].mean(axis=1)
        hits += int(np.count_nonzero(abs(diff) >= abs(delta)))
    return dict(status="ok", delta_mean_r=delta, p_perm=(1 + hits) / (PERM_RUNS + 1))


def fwl(y, controls, feature):
    """截距与控制变量用 QR 正交化。HC3 的杠杆值取自含特征的完整设计。"""
    y, x, f = (np.asarray(z, dtype=float) for z in (y, controls, feature))
    n = len(y)
    out = dict(n=n, status="insufficient_sample", r_partial=None, beta_raw=None,
               beta_std=None, t_hc3=None, p_perm_partial=None)
    if n < 30:
        return out
    require(y.shape == f.shape == (n,) and x.ndim == 2 and len(x) == n, "偏回归维度不一致")
    out["status"] = "degenerate"
    z = np.column_stack((x, f))
    if not (np.isfinite(z).all() and np.isfinite(y).all()) or np.any(np.ptp(z, axis=0) == 0):
        return out
    scale = z.std(axis=0)
    z = np.column_stack((np.ones(n), (z - z.mean(axis=0)) / scale))
    if np.linalg.matrix_rank(z) != z.shape[1]:
        return out
    q, _ = np.linalg.qr(z, mode="reduced")
    h = np.sum(q*q, axis=1)
    if h.max() >= 1 - 1e-12:
        return out
    qx = q[:, :-1]
    fitted = qx @ (qx.T @ y)
    ey = y - fitted
    ef = f - qx @ (qx.T @ f)
    if min(ey.std(), ef.std()) <= 1e-12:
        return out
    ss = ef @ ef
    beta = (ef @ ey) / ss
    residual = ey - beta * ef
    se = np.linalg.norm(ef * residual / (1 - h)) / ss
    if residual.std() <= 1e-12 or not se > 0:
        return out
    unit = ef / np.sqrt(ss)
    r = (ey @ unit) / np.linalg.norm(ey)
    hits = 0
    for perm in _permutations(ey):
        ys = fitted + perm
        errors = ys - (ys @ qx) @ qx.T
        norms = np.linalg.norm(errors, axis=1)
        if np.any(norms <= 1e-12):
            return out
        hits += int(np.count_nonzero(abs((errors @ unit) / norms) >= abs(r)))
    out.update(status="ok", r_partial=float(r), beta_raw=float(beta),
               beta_std=float(beta * scale[-1] / y.std()), t_hc3=float(beta/se),
               p_perm_partial=(1 + hits)/(PERM_RUNS + 1))
    return out


def bh_fdr(p_values):
    p = np.asarray(p_values, dtype=float)
    require(np.isfinite(p).all() and np.all((p >= 0) & (p <= 1)), "非法置换概率")
    order = np.argsort(p)
    q = np.empty(len(p))
    scaled = p[order] * len(p) / np.arange(1, len(p) + 1)
    q[order] = np.minimum(1., np.minimum.accumulate(scaled[::-1])[::-1])
    return q.tolist()


def daily_fwl(days, y, controls, feature):
    groups = {}
    for day, r, x, f in zip(days, y, controls, feature, strict=True):
        groups.setdefault(day, []).append((r, *x, f))
    if not groups:
        return fwl([], [], [])
    values = np.array([np.mean(rows, axis=0) for rows in groups.values()])
    return fwl(values[:, 0], values[:, 1:-1], values[:, -1])


def _feature_report(rows, name, labels, native):
    """有效分层分母只排除特征缺失，偏回归再排除控制变量缺失。"""
    valid = [r for r in rows if r["features"][name][0] in labels
             and math.isfinite(r["features"][name][1])]
    groups, samples = {}, {}
    for label in labels:
        items = [r for r in valid if r["features"][name][0] == label]
        samples[label] = values = [r["r"] for r in items]
        groups[label] = dict(n=len(values), mean_r=math.fsum(values)/len(values) if values else None,
                             win_rate=sum(v > 0 for v in values) / len(values) if values else None,
                             status="ok" if values else "empty_group",
                             top5_native_overlap=sum(r["winner"] for r in items) if native else None)
    pairs = [(k, labels[0]) for k in labels[1:]]
    if name == "SM_DIFF":
        pairs.append(("SM_ALIGNED", "SM_ADVERSE"))
    contrasts = {a + "_vs_" + b: permutation_difference(samples[a], samples[b]) for a, b in pairs}
    usable = [r for r in valid if all(map(math.isfinite, r["controls"]))]
    args = ([r["r"] for r in usable], [r["controls"] for r in usable],
            [r["features"][name][1] for r in usable])
    fit = fwl(*args)
    daily = (daily_fwl([r["date"] for r in usable], *args) if fit["status"] == "ok"
             else dict(status="not_testable", reason=fit["status"]))
    return dict(reference=labels[0], closed_valid=len(valid), na_count=len(rows)-len(valid),
                control_na_count=len(valid)-len(usable), groups=groups, contrasts=contrasts,
                status="ok" if len(valid) >= 20 else "below_min_closed_20",
                fwl=fit, daily=daily)


class Attribution:
    def __init__(self, study):
        self.study = study
        self.breadth = ind.Breadth(study.data)
        self.spy = cr.build_clean_spy_r63(study.data["SPYUSDT"])
        self.series = {}
        self.diagnostics = {}

    def sample(self, pool, life, winner):
        us = pool in ref.US_POOLS
        sym, side, t = life["sym"], life["d"], life["signal_time"]
        key = "US" if us else ("main" if pool == CORE else "oos")
        if us:
            u = self.study.data[sym]
            bars, i, day = u.bars, u.by_date[t], t
            c, atr = u.close[i], u.atr14[i]
            rs = c / u.close[i-63] - 1. - self.spy.get(t, math.nan) if i >= 63 else math.nan
            ctrl = (rs, atr/c, (c - u.ema50[i])/atr)
        else:
            cd = self.study.bundle["coins_" + key][40][sym]
            bars = cd.b4h
            i = cd.idx4h[life["entry_time"]] - 1
            b = bars[i]
            require(i >= 0 and b.close_ms == t and b.open_ms + d.H4 == life["entry_time"],
                    "加密归因信号时刻错位")
            day = datetime.fromtimestamp(t/1000, timezone.utc).date().isoformat()
            ctrl = (side * cd.rs63[i], cd.atr14[i]/b.close,
                    self.study.bundle["btc_atrp_" + key].get(b.utc_key, math.nan), cd.day_adx14[i])
        sid = key + "/" + sym
        if sid not in self.series:
            s = ind.Indicators("US" if us else "CR", sym, bars)
            self.series[sid] = s
            self.diagnostics[sid] = dict(vol_floored_count=s.liquidity.vol_floored_count,
                                         zero_range_count=s.narrow.zero_range_count,
                                         tie_count=s.narrow.tie_count)
        s = self.series[sid]
        lv = s.liquidity.feature(i, side)
        sm = s.money.feature(i, side)
        features = {"LV": lv, "SM_DIFF": sm[:2]}
        for name, flag in (("NR7", s.narrow.nr7[i]), ("NR7_IN_3", s.narrow.nr7_in_3[i])):
            features[name] = ((name if flag else "NON_"+name, float(flag)) if flag is not None
                              else ("WARMUP_NA", math.nan))
        if us:
            for universe, label in ((PIT, "PIT"), (Q4, "Q4")):
                pair = self.breadth.at_entry(life["entry_time"], universe)
                require(pair[0] and pair[0].date == t, "广度信号日错位")
                for suffix, snap in zip(("SIGNAL", "PRIOR"), pair):
                    features[f"BPI_{label}_{suffix}"] = ((snap.group, snap.raw_bpi) if snap else
                                                          ("WARMUP_NA", math.nan))
        return dict(date=day, controls=ctrl, r=life["net"]/life["used"], winner=winner,
                    features=features, z_vol=s.liquidity.z_vol[i], sm_log_ratio=sm[2])

    def report(self, pool, leg, group):
        us = pool in ref.US_POOLS
        native = group in ("A", "V6", "DC", "ALL_NATIVE")
        source = NATIVE if native else (US_COMP if us else CR_COMP)
        require(leg["code"] == (BASE_A1.code if native else group), "归因账户错配")
        log = leg["_journal"]
        def selected(o):
            return o["source"] == source and (not native or group == "ALL_NATIVE" or o["eng"] == group)

        all_native = [x for x in log.lives if x["source"] == NATIVE]
        top = sorted(all_native, key=lambda x: x["net"]/x["equity"], reverse=True)
        winners = {prev.life_key(x) for x in top[:math.ceil(.05 * len(top))]}
        closed = [x for x in log.lives if selected(x)]
        filled = sum(selected(x) for x in log.orders)
        opened = sum(selected(dict(source=p.source, eng=p.eng)) for p in leg["_active"].values())
        require(filled == opened + len(closed), "归因成交与平仓数量不符")
        rows = [self.sample(pool, x, prev.life_key(x) in winners) for x in closed if x["used"] > 0]
        strata = dict(STRATA)
        if us:
            for label in ("PIT", "Q4"):
                for suffix in ("SIGNAL", "PRIOR"):
                    strata[f"BPI_{label}_{suffix}"] = BPI_GROUPS
        reports = {name: _feature_report(rows, name, labels, native) for name, labels in strata.items()}
        if not us:
            reports["BPI"] = dict(skipped_reason="us_only_breadth")
        auxiliary = {}
        for key in ("z_vol", "sm_log_ratio"):
            values = [r[key] for r in rows if math.isfinite(r[key])]
            paired = [r for r in rows if math.isfinite(r[key]) and all(map(math.isfinite, r["controls"]))]
            args = ([r["r"] for r in paired], [r["controls"] for r in paired], [r[key] for r in paired])
            fit = fwl(*args)
            auxiliary[key] = dict(n=len(values), mean=math.fsum(values)/len(values) if values else None,
                                  status="ok" if values else "warmup_na", fwl=fit,
                                  daily=daily_fwl([r["date"] for r in paired], *args))
        return dict(fills=filled, open_count=opened, closed_valid=len(rows),
                    invalid_used_count=len(closed)-len(rows), features=reports, auxiliary=auxiliary,
                    status="ok" if len(rows) >= 20 else "below_min_closed_20",
                    top5_native_overlap=sum(r["winner"] for r in rows) if native else None,
                    overlap_status="native" if native else "not_native")


def attribution(study, baseline, centers):
    reader = Attribution(study)
    native, comp = {}, {}
    for pool, leg in baseline.items():
        for group in (("A",) if pool in ref.US_POOLS else ("DC", "V6", "ALL_NATIVE")):
            native[pool + "/" + group] = reader.report(pool, leg, group)
    for code, p in VWAP_CENTERS.items():
        for pool in (ref.US_POOLS if p.market == "US" else (CORE, OOS)):
            comp[pool + "/" + code] = reader.report(pool, centers[code][pool], code)
    families = {}
    for key, reports in (("native", native), ("vwap", comp)):
        primary = [feature["fwl"] for result in reports.values()
                   for name, feature in result["features"].items() if name in PRIMARY]
        fits = [fit for fit in primary if fit["status"] == "ok"]
        for fit in primary:
            fit.update(q_bh=None, M=len(fits))
        for fit, q in zip(fits, bh_fdr([x["p_perm_partial"] for x in fits])):
            fit.update(q_bh=q, M=len(fits))
        families[key] = dict(M=len(fits), reports=reports)
    return dict(**families, diagnostics=reader.diagnostics)
