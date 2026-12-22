"""方向 B 美股洁净室。仅从本地原始行情重放，禁止写入既有认证结果。"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import dataclass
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
    cap: float | None


BASE = Model("BASE", None)
BASE_A1 = Model("BASE_A1", 1.5)
BASELINES = {m.code: m for m in (BASE, BASE_A1)}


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


def trail(p, i, high, atr, model):
    """入场日不移动止损。收盘更新的吊灯从下一根柱开始生效。"""
    if i <= p.entry_i or not math.isfinite(atr):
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


def us_run(data, pool, model, *, start=None, end=ref.US_END):
    """独立建账。冻结 A 信号与年度 PIT 算法，现金、仓位与止损仅属本次回放。"""
    start = start or ref.US_START[pool]
    cfg = legacy.us_cfg(pool == PIT)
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
    sectors = cr.CUSTOM_8_SECTOR_MAP
    active, last_signal, members = {}, {}, {}
    pending, entries, trades = [], [], []
    eqs, idle = [], []
    allowed = year = None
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
        if pool == PIT and year != qb["year"]:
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
            if latched or sym in active or len(active) >= cfg.max_slots_a:
                continue
            if allowed is not None and sym not in allowed:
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
            risk = equity * cfg.risk_pct * risk_mult * scale * tilt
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
            bar = u.bars[i]
            if bar["low"] <= p.cur_sl:
                gap = bar["open"] <= p.cur_sl
                cash += settle(p, min(bar["open"], p.cur_sl), ds,
                               "SL_GAP" if gap else "SL_HIT", cfg, trades)
                del active[sym]

        _, sats = valuation(ds, 0., "close")
        eq = cash + core * qb["close"] + sats
        peak = max(peak, eq)
        latched |= cfg.breaker_dd > 0 and (peak - eq) / peak >= cfg.breaker_dd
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
            if order:
                pending.append(order)
                last_signal[sym] = di
    return dict(_dates=dates, _eq=eqs, _idle_frac=idle, _members=members, _entries=entries,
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


def describe(r, errors):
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
                **counts, max_abs_diff=max(errors.values()), diff_by_field=errors, sha256=hashes)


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
    return dict(phase="P1", scope="双基线复现，未执行候选认证", us=counts,
                pools={k: len(pools[k]) for k in (Q4, PIT, LEGACY)}, starts=TERMS,
                joint_end=END, source_sha256=hashes,
                boundary="2000–2016 为独立历史检验段，固定 99 股母池存在残余幸存者偏差。"
                         "ROKU、WBD 原始抓取失败，未纳入。")


def recompute():
    data = cr.load_all_clean_us_data()
    metadata = input_metadata(data)
    crypto, audit = crypto_accounts(ref.load_crypto_bundle())
    baselines = {name: baseline(data, crypto, model) for name, model in BASELINES.items()}
    # 保持交付结构稳定。空节不表示通过任何候选判据。
    return dict(metadata=metadata, baselines=baselines, diagnostics={"crypto": audit},
                cases={}, delta_legs={}, delta_joint={}, friction={}, winners={},
                neighbors={}, stress={}, gates={}, sampling={})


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
        print("P1 只读复核通过，原始数据重算与 JSON 完全一致。")
    else:
        result = recompute()
        text = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)
        RESULT.write_text(text + "\n", encoding="utf-8")
        print(f"P1 双基线已写入 {RESULT.name}")
    print("三池双基线、八组独立联合账户及加密腿最大绝对误差均为 0.0。")


if __name__ == "__main__":
    main()
