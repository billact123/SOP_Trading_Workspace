"""双锚点 VWAP 互补回放。只读复用原生信号、清算和账本，按开盘撮合、收盘排队。"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from types import SimpleNamespace

if __package__:
    from . import chan_complement_engine as legacy, vwap_complement_indicators as ind
else:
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


def prepare(asset, params):
    us = params.market == "US"
    series = ind.Indicators(params.market, asset.symbol if us else asset.sym,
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
                end=prev.US_END, cfg=None, trace=False):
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
    cash = peak = 10000.
    core, latched = 0., False
    allowed = year = None
    frames = {s: prepare(u, params) for s, u in by.items()} if params else {}
    reproduce = params is None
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
        nonlocal core, cash
        # 两种卖出路径分别保持洁净室的乘法顺序。
        sold = q * (op * (1. - slip)) if financing else q * op * (1. - slip)
        log.core_orders.append((ds, -q, sold, sold * fee))
        cash += sold - sold * fee
        core -= q
        if core < 1e-8:
            core = 0.

    def available_cash():
        return cash / (1. + fee) if reproduce else legacy.affordable(cash, fee)

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        op = qb["open"]
        prior = regimes[calendar[qi-1]] if qi else 2
        frac = shares[calendar[qi-1]] if qi and (di or params) else 1.
        if cfg.pit_mode == "PIT_TOP30_DV_ANNUAL" and year != qb["year"]:
            year = qb["year"]
            allowed = d.pit_top30(symbols, ds)
        # 仅基线保留洁净室的提前清仓顺序。试验侧的核心清仓也在原生撮合后执行。
        if reproduce and (frac <= 0 or latched) and core > 0:
            sell_core(core)
        equity, sat, comp_mv = valuation(cash + core * op, "open")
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
            capacity = (cash + core * (op * (1 - slip)) * (1 - fee)) / (1 + fee)
            need = target + target * fee
            if cash < need and core > 0:
                sell_core(min(core, (need - cash) / (op * (1 - slip) * (1 - fee))), financing=True)
            amount = min(target, available_cash())
            if comp_mv and target > capacity:
                planned = min(target, capacity + comp_mv / (1 + fee))
                if planned >= 50 and planned > amount:
                    log.conflict(ds, o, "cash", planned, amount if amount >= 50 else 0.)
            if amount < 50:
                log.rejected.append((ds, o, "below_min_notional"))
                continue
            cash -= amount + amount * fee
            enter(active, log, o, ent, amount, risk, equity, ds, i, amount * fee,
                  clipped, risk_mult)
            sat += amount
            native_syms.append(sym)

        # 核心调仓先于互补买入；卖侧只看未扣减互补仓的原始目标。
        eq2, sats, comp_mv = valuation(cash + core * op, "open")
        share = 0. if latched else min(frac, core_cap)
        diff = legacy.core_delta(eq2, sats, comp_mv, core * op, share)
        if diff > 0:
            buy = min(diff, available_cash())
            if buy >= 50:
                qty = buy / (op * (1. + slip))
                log.core_orders.append((ds, qty, buy, buy * fee))
                core += qty
                cash -= buy + buy * fee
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
            room = min(available_cash(), max(0., eq - native_mv - core * op - comp_mv))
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
                cash += d.settle(p, x, price, ds, tag, cfg, log)
                log.exits[-1].update(p.origin, exit_reason=tag)
                del active[sym]

        _, sats, comp_mv = valuation(0., "close")
        eq = cash + core * qb["close"] + sats + comp_mv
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
    return legacy.finish(m, cfg, dates, eqs, latched, log, active, frames,
                         _idle_frac=idle, _regimes=regimes)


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
        risk, clipped = prev.budget(o, cash, eff, risk_mult, cash * eff, reproduce=not m.b)

        def sized(room):
            if room <= 50:
                return 0.
            return prev.size(o, ent, risk, min(cash * .714, room), 20.,
                             equity=cash if m.b or clipped else None, throttle=risk_mult)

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
        if comp:
            log.last_comp[o.sym] = i
        used = sum(p.notional for p in active.values())
        require(amount <= .714 * cash and used <= 3. * cash, "加密名义额越界")
        if log.states is not None:
            log.open_audit.append((t, cash, amount, used, len(active), len(comps) + int(comp)))
    log.pending.clear()


def crypto_run_vwap(bundle, params=None, *, baseline=BASE_A1, oos=False, cfg=None,
                    start=None, end=None, trace=False):
    m = _model(params, baseline, "CR")
    cfg = cfg or d.crypto_cfg(oos)
    key = "oos" if oos else "main"
    coins = {s: cd for s, cd in bundle["coins_" + key][40].items() if s not in cfg.exclude_symbols}
    btc = bundle["btc_atrp_" + key]
    rates = {} if oos else bundle["funding_main"]
    start = d.ms(start or ("2018-01-01" if oos else "2021-01-01"))
    end = d.ms(end or ("2021-01-01" if oos else "2027-01-01"))
    frames = {sym: prepare(cd, params) for sym, cd in coins.items()} if params else {}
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
    return legacy.finish(m, cfg, list(daily), list(daily.values()), latched, log, active, frames,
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
