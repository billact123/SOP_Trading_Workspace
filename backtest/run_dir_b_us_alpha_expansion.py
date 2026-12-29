"""方向 B 美股洁净室。仅从本地原始行情重放，禁止写入既有认证结果。"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from itertools import groupby, product
from statistics import fmean

import numpy as np
from pathlib import Path

if __package__:
    from . import run_dir3_cta_cert as legacy
else:
    import run_dir3_cta_cert as legacy

cr, ref = legacy.cr, legacy.ref
RESULT = Path(__file__).with_name("results_dir_b_us_alpha_expansion.json")
Q4, PIT, LEGACY = "Q4_NEW34", "PIT_TOP30_27Y", "LEGACY_27Y"
TERMS = {"59": "2021-01-01", "89": "2018-01-01"}
END = "2026-12-03"


@dataclass(frozen=True)
class Model:
    code: str
    cap: float | None = 1.5
    engine: str = ""
    ema_fast: int = 20
    risk_scale: float = .75
    tp_r: float = 2.5
    gap_thr: float = .05
    vol_mult: float = 2.5
    freq: str = "Q"
    w_mom: float = .50


BASE = Model("BASE", None)
BASE_A1 = Model("BASE_A1", 1.5)
BASELINES = {m.code: m for m in (BASE, BASE_A1)}


B1A, B1B, B2, B3 = "B1A_US_PB_TRAIL", "B1B_US_PB_SWING", "B2_US_EP_GAP", "B3_US_PIT_QMOM"
CENTERS = {code: Model(code, engine=code.split("_")[0] if code != B3 else "")
           for code in (B1A, B1B, B2, B3)}
SCALES = (.50, .75, 1.)
AXES = {
    B1A: {"ema_fast": (15, 20, 30), "risk_scale": SCALES},
    B1B: {"tp_r": (2., 2.5, 3.), "risk_scale": SCALES},
    B2: {"gap_thr": (.04, .05, .06), "vol_mult": (2., 2.5, 3.)},
    B3: {"freq": ("M", "Q", "SA"), "w_mom": (.25, .50, .75)},
}


def grid(model):
    axes = AXES[model.code]
    return [replace(CENTERS[model.code], **dict(zip(axes, point))) for point in product(*axes.values())]


def secondary(u, i, ds, regime, spy, model, ema):
    if i < 63 or u.cat == "etf_pos" or u.symbol == "QQQUSDT":
        return None
    bar, close, prev, atr = u.bars[i], u.close[i], u.close[i-1], u.atr14[i]
    if not (u.close[i-63] > 0 and close > 0 and atr / close >= .025 and close > u.ema50[i]):
        return None
    rs = close / u.close[i-63] - 1 - spy
    if not math.isfinite(rs) or rs <= 0 or not math.isfinite(atr):
        return None
    if model.engine in ("B1A", "B1B"):
        fast = ema[i]
        hit = (regime == 2 and fast > u.ema50[i] and (bar["low"] <= fast or prev < fast)
               and close > fast and close > bar["open"])
    else:
        hit = (regime >= 1 and (regime != 1 or rs >= .15) and prev > 0
               and bar["open"] / prev - 1 >= model.gap_thr
               and bar["volume"] >= model.vol_mult * u.volsma20[i]
               and (close - bar["low"]) / max(bar["high"] - bar["low"], 1e-9) >= .50)
    if hit:
        return legacy.Signal(u.symbol, ds, 1, atr, close - 2 * atr, (), rs,
                             eng=model.engine, scale=model.risk_scale)


def doubled_ranks(values):
    """并列组的首尾下标之和等于从零起算的平均排名的两倍。"""
    ranks = {}
    start = 0
    for _, group in groupby(sorted(values, key=values.get), key=values.get):
        tied = list(group)
        rank2 = 2 * start + len(tied) - 1
        ranks.update(dict.fromkeys(tied, rank2))
        start += len(tied)
    return ranks


def pit_scores(symbols, date, spy, weight):
    """以换池日前最后已收盘柱为锚点。无当日柱仍可参与排名。"""
    dv, rs = {}, {}
    for u in symbols:
        i = bisect_left(u.bars, date, key=lambda bar: bar["date"]) - 1
        if i < 63 or not (u.close[i] > 0 and u.close[i-63] > 0):
            continue
        excess = u.close[i] / u.close[i-63] - 1 - spy.get(u.bars[i]["date"], math.nan)
        if not math.isfinite(excess):
            continue
        amounts = []
        for j in range(i, -1, -1):
            value = u.close[j] * u.vol[j]
            if math.isfinite(value) and u.close[j] > 0 and u.vol[j] >= 0:
                amounts.append(value)
                if len(amounts) == 63:
                    break
        if len(amounts) == 63:
            dv[u.symbol], rs[u.symbol] = fmean(amounts), excess
    # 预注册权重均为 1/4 的整数倍。省去公共分母，避免同分时浮点尾差干扰代码排序。
    dv_rank2, rs_rank2 = doubled_ranks(dv), doubled_ranks(rs)
    w4 = int(weight * 4)
    return {s: (4 - w4) * dv_rank2[s] + w4 * rs_rank2[s] for s in dv}


def select_members(score_key, previous):
    order = sorted(score_key, key=lambda s: (-score_key[s], s))
    chosen = set(order[:35]).intersection(previous)
    for sym in order:
        if len(chosen) == 30:
            break
        chosen.add(sym)
    return chosen


def rebalance_dates(qqq, freq):
    step = {"M": 1, "Q": 3, "SA": 6}[freq]
    return [next(group) for month, group in groupby(qqq.by_date, key=lambda ds: ds[:7])
            if (int(month[5:]) - 1) % step == 0]


@dataclass
class Position:
    sym: str
    eng: str
    start: str
    entry_i: int
    entry: float
    qty: float
    equity: float
    entry_atr: float
    cur_sl: float
    peak: float
    tp: float | None = None
    marked: float = 0.

    def mark(self, date, net, changes):
        changes[self.sym, 1, self.eng].append((date, (net - self.marked) / self.equity))
        self.marked = net


def exit_order(p, i, bar):
    if i <= p.entry_i:
        return None
    if bar["open"] <= p.cur_sl:
        return bar["open"], "SL_GAP"
    if p.tp is not None and bar["open"] >= p.tp:
        return bar["open"], "TP_GAP"
    if bar["low"] <= p.cur_sl:
        return p.cur_sl, "SL_HIT"
    if p.tp is not None and bar["high"] >= p.tp:
        return p.tp, "TP_HIT"


def trail(p, i, high, atr, model):
    """入场日不移动止损。收盘更新的吊灯从下一根柱开始生效。"""
    if p.tp is not None or i <= p.entry_i or not math.isfinite(atr):
        return
    p.peak = max(p.peak, high)
    if model.cap is not None:
        atr = min(atr, model.cap * p.entry_atr)
    p.cur_sl = max(p.cur_sl, p.peak - 3.5 * atr)


def settle(p, price, date, reason, cfg, trades):
    """美股现货结算。现金只回收卖出净额，归因另计买入成本。"""
    exit_price = price * (1 - cfg.slip_side)
    gross = p.qty * exit_price
    proceeds = gross - gross * cfg.fee_side
    cost = p.qty * p.entry
    pnl = proceeds - (cost + cost * cfg.fee_side)
    trades.append(dict(sym=p.sym, eng=p.eng, d=1, start=p.start, end=date,
                       entry=p.entry, exit=exit_price, qty=p.qty, reason=reason,
                       net=pnl, equity=p.equity))
    return proceeds


def us_run(data, pool, model, *, start=None, end=ref.US_END, raw=False,
           membership=None, sector_map=None, **costs):
    """独立建账。复用冻结 A 信号，现金、仓位与止损仅属本次回放。"""
    start = start or ref.US_START[pool]
    cfg = legacy.us_cfg(pool == PIT, raw=raw, **costs)
    symbols = ref.make_us_pools(data)[pool]
    by = {u.symbol: u for u in symbols}
    qqq = data["QQQUSDT"]
    regimes, shares = cr.build_clean_us_macro(qqq, data["VIX"])
    spy = cr.build_clean_spy_r63(data["SPYUSDT"])
    dates = [ds for ds in qqq.by_date if start <= ds <= end]
    if not dates:
        raise ValueError(f"{pool} 无美股样本")
    cash = peak = 10000.
    core = 0.
    fee, slip = cfg.fee_side, cfg.slip_side
    sectors = cr.CUSTOM_8_SECTOR_MAP if sector_map is None else sector_map
    active, last_signal, members = {}, {}, {}
    pending, entries, trades = [], [], []
    eqs, idle = [], []
    dynamic = pool == PIT and model.code == B3
    schedule = set(rebalance_dates(qqq, model.freq)) if dynamic or membership is not None else set()
    allowed, year = (set() if dynamic else None), None
    fast = {}
    if model.engine in ("B1A", "B1B"):
        fast = {u.symbol: u.ema20 if model.ema_fast == 20 else cr.cr_ema(u.close, model.ema_fast)
                for u in symbols}
    changes = defaultdict(list)
    signals, fills, blocked = Counter(), Counter(), Counter()
    overlaps = displaced = dropped = slots = 0
    risk_sum = 0.
    rotations = []
    latched = False

    def valuation(date, total, field):
        satellite = 0.
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(date)
            price = u.bars[i][field] if i is not None else p.entry
            value = p.qty * price
            total += value
            satellite += value
        return total, satellite

    def sell_core(qty, price):
        nonlocal core, cash
        sold = qty * price * (1 - slip)
        cash += sold - sold * fee
        core -= qty
        if core < 1e-8:
            core = 0.

    for di, ds in enumerate(dates):
        qb = qqq.bars[qqq.by_date[ds]]
        op = qb["open"]
        share = shares[dates[di-1]] if di else 1.
        if membership is not None:
            # 只传生效日和上日收盘持仓。回放在旧挂单撮合前重检成分，不强平持仓。
            if di == 0 or ds in schedule:
                allowed = set(membership(ds, frozenset(active)))
                if not allowed <= by.keys() or not active.keys() <= allowed:
                    raise ValueError(f"选池含未知标的或移除了持仓 {ds}")
                members[ds] = sorted(allowed)
        elif ds in schedule:
            scores = pit_scores(symbols, ds, spy, model.w_mom)
            previous = allowed
            allowed = select_members(scores, previous)
            members[ds] = sorted(allowed)
            industries = Counter(sectors.get(s, "其他") for s in allowed)
            rotations.append(dict(date=ds, eligible=len(scores), size=len(allowed),
                                  max_sector=max(industries.values(), default=0) / max(1, len(allowed)),
                                  prior=len(previous), retained=len(previous & allowed),
                                  added=len(allowed - previous)))
        elif pool == PIT and not dynamic and year != qb["year"]:
            year = qb["year"]
            allowed = legacy.pit_top30(symbols, ds)
            members[ds] = sorted(allowed)
        if (share <= 0 or latched) and core > 0:
            sell_core(core, op)
        equity, sat = valuation(ds, cash + core * op, "open")
        risk_mult = core_cap = 1.
        if cfg.dd_throttle and not latched:
            dd = (peak - equity) / peak
            if dd >= cfg.d2:
                risk_mult, core_cap = cfg.r2, cfg.c2
            elif dd >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1

        # 开盘仅撮合上个交易日的挂单，先按当期成分重检，再执行行业与总仓位约束。
        for order in sorted(pending, key=lambda o: (-o.score, o.sym)):
            sym = order.sym
            if latched or sym in active:
                continue
            if allowed is not None and sym not in allowed:
                dropped += 1
                continue
            if len(active) >= cfg.max_slots_a:
                blocked[order.eng] += 1
                displaced += int(order.eng == "A" and any(x.eng != "A" for x in active.values()))
                continue
            sector = sectors.get(sym, "其他")
            count = sum(sectors.get(s, "其他") == sector for s in active)
            u = by[sym]
            i = u.by_date.get(ds)
            if i is None or count >= cfg.max_per_sector:
                continue
            entry = u.bars[i]["open"] * (1 + slip)
            distance = entry - order.sl
            if not .5 * order.atr <= distance <= 5 * order.atr:
                continue
            scale = cfg.sector_scales[min(count, 2)]
            tilt = 1.75 / 1.5 if order.score >= .30 else (1.20 / 1.5 if order.score < .10 else 1.)
            risk = equity * cfg.risk_pct * risk_mult * scale * tilt * order.scale
            target = min(risk / distance * entry, equity * .5, equity - sat)
            if target < 50:
                continue
            need = target + target * fee
            if cash < need and core > 0:
                # 洁净室补现金分支先算卖出单价，保持浮点运算顺序。
                price = op * (1 - slip)
                qty = min(core, (need - cash) / (price * (1 - fee)))
                sold = qty * price
                cash += sold - sold * fee
                core -= qty
                if core < 1e-8:
                    core = 0.
            amount = min(target, cash / (1 + fee))
            if amount < 50:
                continue
            cash -= amount + amount * fee
            sat += amount
            active[sym] = Position(sym, order.eng, ds, i, entry, amount / entry,
                                   equity, order.atr, order.sl, entry)
            if order.eng == "B1B":
                active[sym].tp = entry + model.tp_r * distance
            fills[order.eng] += 1
            entries.append((ds, sym, order.eng, entry, amount, order.time))
        pending = []

        # QQQ 扫入资金，保留原版 5% 调仓死区。
        if not latched and share > 0:
            current = core * op
            eq2, sats = valuation(ds, cash + current, "open")
            target = max(0., eq2 - sats) * min(share, core_cap)
            diff = target - current
            if (current <= 1e-6 and target >= .05 * eq2) or abs(diff) >= .05 * eq2:
                if diff > 0:
                    buy = min(diff, cash / (1 + fee))
                    if buy >= 50:
                        core += buy / (op * (1 + slip))
                        cash -= buy + buy * fee
                elif core > 0:
                    sell_core(min(core, min(-diff, current) / op), op)

        for sym, p in list(active.items()):
            u = by[sym]
            i = u.by_date.get(ds)
            if i is None or i <= p.entry_i:
                continue
            event = exit_order(p, i, u.bars[i])
            if event:
                price, reason = event
                cash += settle(p, price, ds, reason, cfg, trades)
                p.mark(ds, trades[-1]["net"], changes)
                del active[sym]

        _, sats = valuation(ds, 0., "close")
        eq = cash + core * qb["close"] + sats
        peak = max(peak, eq)
        latched |= cfg.breaker_dd > 0 and (peak - eq) / peak >= cfg.breaker_dd
        slots += len(active)
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            px = u.close[i] if i is not None else p.entry
            p.mark(ds, p.qty * (px - p.entry) - p.qty * p.entry * fee, changes)
            risk_sum += p.qty * max(0., px - p.cur_sl) / eq
        eqs.append(eq)
        idle.append(max(0., cash) / max(eq, 1e-9))
        if latched:
            continue
        for sym, p in active.items():
            u = by[sym]
            i = u.by_date.get(ds)
            if i is not None:
                trail(p, i, u.high[i], u.atr14[i], model)
        if regimes[ds] < 1:
            continue
        for u in symbols:
            sym = u.symbol
            if sym in active or di - last_signal.get(sym, -3) < 3:
                continue
            if allowed is not None and sym not in allowed:
                continue
            i = u.by_date.get(ds)
            if i is None:
                continue
            order = legacy.us_signal(u, i, ds, regimes[ds], spy.get(ds, math.nan), legacy.BASE, None)
            if model.engine:
                second = secondary(u, i, ds, regimes[ds], spy.get(ds, math.nan), model, fast.get(sym))
                overlaps += int(bool(order and second))
                order = order or second
            if order:
                signals[order.eng] += 1
                pending.append(order)
                last_signal[sym] = di
    periods = [x for x in rotations if x["prior"]]
    rotation_stats = {}
    if periods:
        rotation_stats = dict(turnover=fmean(x["added"] / max(1, x["size"]) for x in periods),
                              retention=fmean(x["retained"] / x["prior"] for x in periods),
                              eligible=fmean(x["eligible"] for x in periods),
                              max_sector=fmean(x["max_sector"] for x in periods))
    diag = dict(rotation_stats=rotation_stats, signals=dict(signals), fills=dict(fills), blocked=dict(blocked),
                fill_rate=len(entries) / max(1, signals.total()), displaced_a=displaced,
                overlap=overlaps, dropped=dropped, avg_slots=slots / len(dates),
                avg_risk=risk_sum / len(dates), rotations=rotations)
    return dict(_cfg=cfg, _changes=changes, diagnostics=diag, _dates=dates, _eq=eqs, _idle_frac=idle, _members=members, _entries=entries,
                _trade_log=trades, trades=len(trades), trips=int(latched))


def reference_us(data, pool, model, *, start=None, end=ref.US_END):
    q = data["QQQUSDT"]
    args = (ref.make_us_pools(data)[pool], q, *cr.build_clean_us_macro(q, data["VIX"]),
            cr.build_clean_spy_r63(data["SPYUSDT"]), legacy.us_cfg(pool == PIT),
            start or ref.US_START[pool], end)
    if model == BASE:
        return cr.run_clean_us(*args, record_details=True)
    if model == BASE_A1:
        return ref.run_us_a1_h1(*args, a1_cap_mult=1.5, record_details=True)
    raise ValueError("未知基线")


def exact_curve(expected, actual, *, idle=None, intraday=False):
    """逐项要求有限且完全一致，同时拒绝空曲线、轴错位和长度漂移。"""
    axes = {"_dates": ["_eq"]}
    if idle:
        axes["_dates"].append(idle)
    if intraday:
        axes["_times"] = ["_4h_eq"]
    errors = {}
    for axis, fields in axes.items():
        times = expected[axis]
        if (not times or times != actual[axis]
                or any(a >= b for a, b in zip(times, times[1:]))):
            raise ValueError(f"{axis} 时间轴异常")
        errors[axis] = 0.
        for field in fields:
            a, b = expected[field], actual[field]
            if len(a) != len(times) or len(b) != len(times):
                raise ValueError(f"{field} 长度异常")
            for t, x, y in zip(times, a, b):
                if not math.isfinite(x) or x != y:
                    raise ValueError(f"{field} 在 {t} 不一致或非有限值，参考 {x}，实际 {y}")
            errors[field] = 0.
    for key in ("trips", "trades", "rebal_count"):
        if key in expected and expected[key] != actual[key]:
            raise ValueError(f"{key} 不一致")
    return errors


def check_us(expected, actual):
    errors = exact_curve(expected, actual, idle="_idle_frac")
    if [(e[0], e[1]) for e in actual["_entries"]] != [e[:2] for e in expected["_entry_trace"]]:
        raise ValueError("开仓记录不一致")
    for x, y in zip(expected["_trade_log"], actual["_trade_log"], strict=True):
        # 参考成交日志仅输出美分，净值比较仍使用未舍入值。
        if (x["sym"], x["entry_ds"], x["exit_ds"], x["is_gap_sl"], x["pnl_usd"]) != (
                y["sym"], y["start"], y["end"], y["reason"] == "SL_GAP", round(y["net"], 2)):
            raise ValueError(f"平仓记录不一致 {y}")
    return errors


def crypto_pair(bundle, oos):
    """复用冻结加密腿，以洁净室原版及原始 4H 柱时间戳作对照。"""
    key = "oos" if oos else "main"
    coins = bundle["coins_" + key]
    rates = {} if oos else bundle["funding_main"]
    symbols = cr.OOS6 if oos else cr.CORE6
    if set(coins[40]) != set(symbols) or (not oos and any(not rates[s][0] for s in symbols)):
        raise ValueError(f"{key} 行情或费率不完整")
    lo, hi = (legacy.ms(s) for s in (("2018-01-01", "2021-01-01") if oos
                                      else ("2021-01-01", "2027-01-01")))
    expected = cr.run_clean_crypto(coins, bundle["btc_atrp_" + key], rates,
                                   lo, hi, legacy.crypto_cfg(oos))
    # 原版只返回 4H 净值，按其合并时钟规则从六币原始行情重建时间轴。
    expected["_times"] = sorted({bar.open_ms for cd in coins[40].values()
                                 for bar in cd.b4h if lo <= bar.open_ms < hi})
    actual = legacy.crypto_run(bundle, oos=oos)
    errors = exact_curve(expected, actual, idle="_free_frac", intraday=True)
    return expected, actual, errors


def crypto_accounts(bundle):
    oos, early, early_diff = crypto_pair(bundle, True)
    main, late, late_diff = crypto_pair(bundle, False)
    dates, eq, free = cr.clean_splice_crypto(oos, main)
    reference = dict(_dates=dates, _eq=eq, _free_frac=free)
    if early["_dates"][-1] >= late["_dates"][0]:
        raise ValueError("加密拼接区间重叠")
    ratio = early["_eq"][-1] / late["_eq"][0]
    joined = dict(_dates=early["_dates"] + late["_dates"],
                  _eq=early["_eq"] + [v * ratio for v in late["_eq"]],
                  _free_frac=early["_free_frac"] + late["_free_frac"])
    joined_diff = exact_curve(reference, joined, idle="_free_frac")
    return ({"59": (main, late), "89": (reference, joined)},
            {"OOS6": describe(early, early_diff), "CORE6": describe(late, late_diff),
             "OOS6+CORE6": describe(joined, joined_diff)})


def joint(us, crypto, start):
    if min(us["_dates"][-1], crypto["_dates"][-1]) != END:
        raise ValueError("联合账户共同终点异常")

    def inputs(leg, idle):
        n = sum(d <= END for d in leg["_dates"])
        return [leg[k][:n] for k in ("_dates", "_eq", idle)]

    result = cr.run_clean_joint(*inputs(us, "_idle_frac"), *inputs(crypto, "_free_frac"),
                                start, fix_lagged_idle_yield=True, target_cr_w=.35)
    if result["_dates"][-1] != END or result["_eq"][0] != 10000.:
        raise ValueError("联合账户建账或截止异常")
    return result


def canonical(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def describe(r, errors=None):
    dates, eq = r["_dates"], r["_eq"]
    fields = ("_dates", "_eq", "_idle_frac", "_free_frac", "_times", "_4h_eq",
              "_entries", "_members")
    hashes = {k: digest(r[k]) for k in fields if k in r}
    if "_entries" in r:
        hashes["_trade_log"] = digest(r["_trade_log"])
    counts = {k: r[k] for k in ("trips", "trades", "rebal_count") if k in r}
    if "_times" in r:
        counts["bars_4h"] = len(r["_times"])
    return dict(start=dates[0], end=dates[-1], days=len(eq), final_equity=eq[-1],
                **legacy.metrics(eq, 252. if "_idle_frac" in r else 365.25),
                **counts, sha256=hashes,
                **(dict(max_abs_diff=max(errors.values()), diff_by_field=errors) if errors else {}))


def baseline(data, crypto, model):
    legs, accounts, combined = {}, {}, {}
    for pool in (Q4, PIT, LEGACY):
        actual = us_run(data, pool, model)
        expected = reference_us(data, pool, model)
        legs[pool] = describe(actual, check_us(expected, actual))
    for term, start in TERMS.items():
        reference, coins = crypto[term]
        for label, pool in (("Q4", Q4), ("PIT", PIT)):
            key = f"{label}_{term}"
            actual = us_run(data, pool, model, start=start, end=END)
            expected = reference_us(data, pool, model, start=start, end=END)
            accounts[key] = describe(actual, check_us(expected, actual))
            result = joint(actual, coins, start)
            control = cr.run_clean_joint(expected["_dates"], expected["_eq"], expected["_idle_frac"],
                                         reference["_dates"], reference["_eq"], reference["_free_frac"],
                                         start, fix_lagged_idle_yield=True)
            combined[key] = describe(result, exact_curve(control, result))
    return dict(legs=legs, independent_us=accounts, joint=combined)


def input_metadata(data):
    files = sorted(p for p in cr.DATA_US_27Y.iterdir() if p.is_file())
    meta = json.loads((cr.DATA_US_27Y / "meta_27y.json").read_text(encoding="utf-8-sig"))
    pools = ref.make_us_pools(data)
    counts = dict(files=len(files), csv=sum(p.suffix == ".csv" for p in files),
                  registered=len(meta["items"]), loaded=len(data), pit=len(pools[PIT]))
    if counts != dict(files=109, csv=108, registered=102, loaded=106, pit=99):
        raise ValueError(f"美股数据清单不符 {counts}")
    files += [cr.DATA_CRYPTO_4H / f"crypto_{s}_4h.csv" for s in cr.CORE6]
    files += [cr.DATA_CRYPTO_AUDIT / f"funding_{s}.csv" for s in cr.CORE6]
    files += [cr.DATA_CRYPTO_AUDIT / f"oos18_{s}_4h.csv" for s in cr.OOS6]
    hashes = {p.relative_to(cr.ROOT_DIR).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in files}
    return dict(phase="P2", scope="四中心、32 邻点与双轨七条红线", us=counts,
                pools={k: len(pools[k]) for k in (Q4, PIT, LEGACY)}, starts=TERMS,
                joint_end=END, source_sha256=hashes,
                boundary="2000–2016 为独立历史检验段，固定 99 股母池存在残余幸存者偏差。"
                         "ROKU、WBD 原始抓取失败，未纳入。")


POOLS = {"Q4": Q4, "PIT": PIT}
HISTORY = "PIT_2000_2016"
COSTS = ((5, 15), (10, 10))
SAMPLE = dict(runs=5000, horizon=1825, block=30, seed=20261213)


def applicable(model):
    return ("PIT",) if model.code == B3 else tuple(POOLS)


def winner_check(base, candidate):
    """固定 A 原生生命周期窗口。其他引擎的盯市变化只供诊断。"""
    lives = [t for t in base["_trade_log"] if t["eng"] == "A"]
    k = max(1, math.ceil(.05 * len(lives)))
    changes = candidate["_changes"]
    windows = []
    for trade in sorted(lives, key=lambda t: t["net"] / t["equity"], reverse=True)[:k]:
        sym, direction = trade["sym"], trade["d"]
        lo, hi = trade["start"], trade["end"]
        by_engine = {eng: math.fsum(v for date, v in changes.get((sym, direction, eng), ())
                                    if lo <= date <= hi) for eng in ("A", "B1A", "B1B", "B2")}
        windows.append(dict(sym=sym, direction=direction, start=lo, end=hi,
                            base=trade["net"] / trade["equity"], by_engine=by_engine))
    total = math.fsum(w["base"] for w in windows)
    native = math.fsum(w["by_engine"]["A"] for w in windows)
    cross = math.fsum(v for w in windows for e, v in w["by_engine"].items() if e != "A")
    return dict(n=len(lives), k=k, windows=windows, base=total, native=native, cross=cross,
                loss=1 - native / total if total > 0 else None)


class Sampling:
    """对所有中心与两池只生成一份不可变索引。"""
    def __init__(self):
        self.indices = None
        self.meta = dict(SAMPLE)

    def paths(self, us, coins):
        for leg, first in ((us, "2021-01-04"), (coins, "2021-01-01")):
            cfg = leg["_cfg"]
            if cfg.dd_throttle or cfg.breaker_dd or leg["trips"] or leg["_dates"][0] != first:
                raise ValueError("抽样需独立建账并关闭原始降档和熔断")
        pairs = joint(us, coins, TERMS["59"])["_paired"]
        dates = [p[0] for p in pairs]
        if self.indices is None:
            self.indices = legacy.block_indices(len(dates), **SAMPLE)
            self.indices.flags.writeable = False
            self.meta.update(start=dates[0], end=dates[-1], days=len(dates), raw=True,
                             calendar_sha256=digest(dates),
                             indices_sha256=hashlib.sha256(self.indices.tobytes()).hexdigest())
        if digest(dates) != self.meta["calendar_sha256"]:
            raise ValueError("抽样日历不一致")
        return legacy.simulate_paths([(p[1], p[3]) for p in pairs], self.indices)


def compare_paths(base, candidate):
    if any(len(x) != SAMPLE["runs"] or not np.isfinite(x).all()
           for paths in (base, candidate) for x in paths.values()):
        raise ValueError("路径数量或取值异常")
    row = legacy.compare_paths(base, candidate)
    for pct in (50, 95):
        i = int(pct * row["runs"] / 100)
        for label, paths in (("base", base), ("candidate", candidate)):
            row[label][f"p{pct}_mdd"] = float(np.sort(paths["mdd_pct"])[i])
        row[f"delta_p{pct}"] = row["candidate"][f"p{pct}_mdd"] - row["base"][f"p{pct}_mdd"]
    row["delta_median"] = row["candidate"]["median_cagr"] - row["base"]["median_cagr"]
    return row


def finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def valid(row, fields):
    return isinstance(row, dict) and all(finite(row.get(k)) for k in fields)


def stress_pass(row, defensive):
    keys = ("runs", "p_win", "delta_p50", "delta_p95", "delta_p99", "delta_trip", "delta_median")
    if not valid(row, keys) or row["runs"] != 5000 or not 0 <= row["p_win"] <= 1:
        return False
    if row["delta_trip"] > 0:
        return False
    if defensive:
        return max(row[k] for k in ("delta_p50", "delta_p95", "delta_p99")) <= -.50 and (
            row["delta_median"] >= -.30)
    return row["p_win"] >= .85 and row["delta_p99"] <= 0


def winner_pass(row):
    if not valid(row, ("n", "k", "base", "native", "cross", "loss")):
        return False
    return (row["n"] > 0 and row["base"] > 0 and row["loss"] <= .05
            and row["k"] == math.ceil(.05 * row["n"])
            and isinstance(row.get("windows"), list) and len(row["windows"]) == row["k"]
            and all(valid(w, ("base", "direction")) and w["direction"] == 1 and w.get("sym")
                    and w.get("start") and w.get("end")
                    and valid(w.get("by_engine"), ("A", "B1A", "B1B", "B2"))
                    for w in row["windows"]))


def redlines(model, *, joints, legs, friction, winners, neighbors, stress, crypto_error,
             q4_errors, defensive=False, baseline=BASE_A1):
    """所有差值使用未舍入百分点，概率和赢家损伤使用小数。"""
    if not all(isinstance(section, dict) for section in (joints, legs, friction, winners, stress)):
        return dict(gates=[False] * 7, votes=0, go=False)
    labels = applicable(model)
    dynamic = model.code == B3
    history = HISTORY if dynamic else LEGACY

    def delta(x):
        return valid(x, ("cagr", "mdd", "trips"))

    def short(x):
        return delta(x) and (x["mdd"] <= -1 and x["cagr"] >= -.30 if defensive
                             else x["cagr"] >= .30 and x["mdd"] <= .20)

    def protect(x):
        return delta(x) and x["mdd"] <= -.50 and x["cagr"] >= -.30

    def longer(x):
        return protect(x) if defensive else delta(x) and x["cagr"] >= 0

    def positive(x):
        return delta(x) and x["trips"] <= 0 and (protect(x) if defensive else x["cagr"] > 0)

    def vote(x):
        return x["mdd"] < 0 and x["cagr"] >= -.50 if defensive else x["cagr"] > 0

    invariant = finite(crypto_error) and crypto_error == 0
    if dynamic:
        keys = (Q4, "Q4_59", "Q4_89")
        invariant &= valid(q4_errors, keys) and all(q4_errors[k] == 0 for k in keys)
    center = CENTERS.get(model.code) == model
    g1 = invariant and all(short(joints.get(k + "_59")) and longer(joints.get(k + "_89"))
                           for k in labels)
    past = legs.get(history)
    g2 = longer(past) and past["trips"] <= 0 and (defensive or past["mdd"] <= .5)
    g3 = all(positive(friction.get(f"{p}_{f}+{s}")) for p in labels for f, s in COSTS)
    g4 = positive(legs.get(PIT)) and short(joints.get("PIT_59"))
    g5 = all(winner_pass(winners.get(POOLS[k])) for k in labels)
    expected = [asdict(m) for m in grid(model) if m != model]
    complete = (center and isinstance(neighbors, list) and len(neighbors) == len(expected) == 8
                and all(isinstance(r, dict) and isinstance(r.get("model"), dict)
                        and valid(r["model"], [k for k in AXES[model.code] if k != "freq"])
                        and isinstance(r.get("joints"), dict)
                        and all(delta(r["joints"].get(k + "_59")) for k in labels)
                        for r in neighbors)
                and all(sum(r["model"] == point for r in neighbors) == 1 for point in expected))
    votes = sum(all(vote(r["joints"][k + "_59"]) for k in labels)
                for r in neighbors) if complete else 0
    g6 = complete and all(short(joints.get(k + "_59")) for k in labels) and votes >= 6
    g7 = all(stress_pass(stress.get(k + "_59"), defensive) for k in labels)
    gates = [g1, g2, g3, g4, g5, g6, g7]
    return dict(gates=gates, votes=votes, go=baseline == BASE_A1 and all(gates))


def delta(base, candidate):
    return asdict(legacy.difference(base, candidate))


def combined(data, coins, model, terms, labels):
    out = {}
    for term in terms:
        start = TERMS[term]
        for label in labels:
            us = us_run(data, POOLS[label], model, start=start, end=END)
            out[label + "_" + term] = joint(us, coins[term][1], start)
    return out


def costs(data, model):
    return {f"{label}_{fee}+{slip}": us_run(data, POOLS[label], model,
            fee_side=fee / 10000, slip_side=slip / 10000)
            for label in applicable(model) for fee, slip in COSTS}


def simulate(data, coins, model, sampler):
    return {label + "_59": sampler.paths(
            us_run(data, POOLS[label], model, start=TERMS["59"], end=END, raw=True), coins)
            for label in applicable(model)}


def leg_runs(data, model):
    rows = {p: us_run(data, p, model) for p in (Q4, PIT)}
    if model.code != B3:
        rows[LEGACY] = us_run(data, LEGACY, model)
    if model.code == B3 or model == BASE_A1:
        rows[HISTORY] = us_run(data, PIT, model, end="2016-12-31")
    return rows


def differences(base, cases):
    return {key: delta(base[key], run) for key, run in cases.items()}


def recompute():
    data = cr.load_all_clean_us_data()
    metadata = input_metadata(data)
    bundle = ref.load_crypto_bundle()
    crypto, audit = crypto_accounts(bundle)
    baselines = {name: baseline(data, crypto, model) for name, model in BASELINES.items()}
    sampler = Sampling()
    raw = legacy.crypto_run(bundle, cfg=legacy.crypto_cfg(raw=True))
    raw_ref = cr.run_clean_crypto(bundle["coins_main"], bundle["btc_atrp_main"],
                                  bundle["funding_main"], legacy.ms(TERMS["59"]),
                                  legacy.ms("2027-01-01"), legacy.crypto_cfg(raw=True))
    raw_ref["_times"] = crypto["59"][0]["_times"]
    audit["CORE6_raw"] = describe(raw, exact_curve(raw_ref, raw, idle="_free_frac", intraday=True))
    base_legs = leg_runs(data, BASE_A1)
    base_joint = combined(data, crypto, BASE_A1, TERMS, POOLS)
    base_cost = costs(data, BASE_A1)
    base_paths = simulate(data, raw, BASE_A1, sampler)
    baselines["BASE_A1"]["legs"][HISTORY] = describe(base_legs[HISTORY], check_us(
        reference_us(data, PIT, BASE_A1, end="2016-12-31"), base_legs[HISTORY]))
    baselines["BASE_A1"]["friction"] = {k: describe(v) for k, v in base_cost.items()}
    metadata.update(control="BASE_A1", seed=SAMPLE["seed"], centers=list(CENTERS))
    output = dict(metadata=metadata, baselines=baselines, diagnostics={"crypto": audit},
                  cases={}, delta_legs={}, delta_joint={}, friction={}, winners={},
                  neighbors={}, stress={}, gates={}, sampling=sampler.meta)
    crypto_error = max(row["max_abs_diff"] for row in audit.values())
    for code, model in CENTERS.items():
        legs = leg_runs(data, model)
        joints = combined(data, crypto, model, TERMS, POOLS)
        q4_errors = {}
        if code == B3:
            q4_errors[Q4] = max(exact_curve(
                base_legs[Q4], legs[Q4], idle="_idle_frac").values())
            for key in ("Q4_59", "Q4_89"):
                q4_errors[key] = max(exact_curve(base_joint[key], joints[key]).values())
        expensive = costs(data, model)
        output["cases"][code] = dict(model=asdict(model),
            legs={k: describe(v) for k, v in legs.items()},
            joint={k: describe(v) for k, v in joints.items()},
            friction={k: describe(v) for k, v in expensive.items()})
        output["diagnostics"][code] = {k: r["diagnostics"] for k, r in legs.items()}
        output["diagnostics"][code]["q4_errors"] = q4_errors
        output["diagnostics"][code]["crypto_error"] = crypto_error
        output["delta_legs"][code] = differences(base_legs, legs)
        output["delta_joint"][code] = differences(base_joint, joints)
        output["friction"][code] = differences(base_cost, expensive)
        output["winners"][code] = {POOLS[k]: winner_check(base_legs[POOLS[k]], legs[POOLS[k]])
                                   for k in applicable(model)}
        neighbors = []
        for point in grid(model):
            if point == model:
                continue
            short = combined(data, crypto, point, ("59",), applicable(model))
            neighbors.append(dict(model=asdict(point), joints=differences(base_joint, short)))
        output["neighbors"][code] = neighbors
        paths = simulate(data, raw, model, sampler)
        output["stress"][code] = {k: compare_paths(base_paths[k], v) for k, v in paths.items()}
        output["gates"][code] = {
            track: redlines(model, joints=output["delta_joint"][code], legs=output["delta_legs"][code],
                            friction=output["friction"][code], winners=output["winners"][code],
                            neighbors=neighbors, stress=output["stress"][code], crypto_error=crypto_error,
                            q4_errors=q4_errors, defensive=track == "defensive")
            for track in ("attack", "defensive")}
    return output


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 存在重复键")
    return obj


def verify(path):
    saved = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    fresh = recompute()
    if canonical(saved) != canonical(fresh):
        raise ValueError("JSON 与本地原始行情独立重算结果不一致")
    return fresh


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="只读重算并与已保存的结果核对")
    args = parser.parse_args()
    if args.verify:
        verify(RESULT)
        print("P2 只读复核通过，原始数据重算与 JSON 完全一致。")
    else:
        result = recompute()
        text = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)
        RESULT.write_text(text + "\n", encoding="utf-8")
        for code, tracks in result["gates"].items():
            for track, row in tracks.items():
                name = "进攻" if track == "attack" else "防守"
                print(code, name, int(sum(row["gates"])), "/ 7", "通过" if row["go"] else "未通过")
        print(f"P2 四中心与 32 邻点结果已写入 {RESULT.name}")
    print("三池双基线、八组独立联合账户及加密腿最大绝对误差均为 0.0。")


if __name__ == "__main__":
    main()
