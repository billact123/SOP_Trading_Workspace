"""股币探索归档。仅从本地历史数据复算描述统计，不导入生产机器人。"""
import argparse
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from itertools import accumulate
from pathlib import Path
from statistics import correlation, mean, median

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "backtest"))
import run_dir_b_us_alpha_expansion as b
import run_crypto_1m_maker_microstructure as minute

cr, ref, sim = b.cr, b.ref, b.legacy
START = "2021-01-01"
POOLS = (b.Q4, b.PIT, b.LEGACY)
BASE = "1de78522b6166d084758c1aa56c3299b5e81c98d"


def check(ok, why):
    if not ok:
        raise ValueError(why)


def verify_inputs():
    inputs = json.loads((HERE / "inputs.json").read_text(encoding="utf-8"))
    for name, expected in inputs.items():
        content = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
        check(hashlib.sha256(content).hexdigest() == expected, f"输入文件与归档不符 {name}")
    return len(inputs)


def stats(values):
    xs = list(values)
    return dict(n=len(xs), win_pct=round(100 * sum(x > 0 for x in xs) / len(xs), 3),
                mean_pct=round(mean(xs), 6), median_pct=round(median(xs), 6))


def summary(curve):
    return {key: curve[key] for key in ("start_date", "end_date", "years", "cagr_pct",
            "maxdd_pct", "sharpe", "calmar", "maxuw_months")}


def us_ledger(account, data):
    """按实际数量还原卫星逐日损益，再从净值、闲置比例反推核心仓。"""
    q = data["QQQUSDT"]
    dates = account["_dates"]
    trades = {(t["start"], t["sym"]): t for t in account["_trade_log"]}
    sat, value, buys = Counter(), Counter(), {}
    fee, slip = account["_cfg"].fee_side, account["_cfg"].slip_side
    for start, sym, _, price, amount, _ in account["_entries"]:
        trade = trades.get((start, sym))
        z = data[sym]
        qty, prior = amount / price, amount * (1 + fee)
        for d in dates[dates.index(start):]:
            if trade and d == trade["end"]:
                sat[d] += trade["exit"] * qty * (1 - fee) - prior
                break
            marked = qty * (z.close[z.by_date[d]] if d in z.by_date else price)
            sat[d] += marked - prior
            value[d] += marked
            prior = marked
    prev_qty, prev_close, prev_eq = 0., 0., 10000.
    for d, eq, idle in zip(dates, account["_eq"], account["_idle_frac"], strict=True):
        bar = q.bars[q.by_date[d]]
        qty = (eq * (1 - idle) - value[d]) / bar["close"]
        buys[d] = (qty - prev_qty) * bar["open"]
        side = 1 if buys[d] > 0 else -1
        core = qty * bar["close"] - prev_qty * prev_close - buys[d] * (1 + side*slip) * (1 + side*fee)
        check(abs(eq - prev_eq - sat[d] - core) < 1e-5, f"美股账本不平 {d}")
        prev_qty, prev_close, prev_eq = qty, bar["close"], eq
    return sat, buys


def momentum(z, i):
    overnight = sum(math.log(z.bars[k]["open"] / z.close[k-1]) for k in range(i-62, i+1))
    intraday = sum(math.log(z.close[k] / z.bars[k]["open"]) for k in range(i-62, i+1))
    return intraday - overnight


def us_study(account, data, union):
    q = data["QQQUSDT"]
    spy = cr.build_clean_spy_r63(data["SPYUSDT"])
    signals = {(a, s): d for a, s, _, _, _, d in account["_entries"]}
    rows = []
    for t in account["_trade_log"]:
        sym, a, end = t["sym"], t["start"], t["end"]
        z, d = data[sym], signals[a, sym]
        i, j, k = z.by_date[d], z.by_date[a], z.by_date[end]
        check(d < a <= end and i >= 63, "信号日或交易窗口异常")
        rs = z.close[i] / z.close[i-63] - 1 - spy[d]
        strength = momentum(z, i) >= momentum(q, q.by_date[d])
        scale = t["qty"] / t["equity"] * 100
        night = sum(z.bars[h]["open"] - z.close[h-1] for h in range(j+1, k+1)) * scale
        net = t["net"] / t["equity"] * 100
        alternative = (q.bars[q.by_date[end]]["open"] / q.bars[q.by_date[a]]["open"] - 1)
        rows.append(dict(sym=sym, entry=a, high=rs >= .30, day=strength, pnl=net,
                         gap=night, excess=net-alternative*t["entry"]*scale))
    rows.sort(key=lambda x: -x["pnl"])
    cut = math.ceil(len(rows)*.05)
    groups = {}
    for name, part in (("all", rows), ("without_top5", rows[cut:]),
                       ("before_2017", [r for r in rows if r["entry"] < "2017"]),
                       ("from_2017", [r for r in rows if r["entry"] >= "2017"])):
        if part:
            groups[name] = {label: stats(r["pnl"] for r in part if r["high"] and r["day"] == side)
                            for label, side in (("intraday", True), ("overnight", False))}
    _, buys = us_ledger(account, data)
    exits = Counter(t["end"] for t in account["_trade_log"])
    events = defaultdict(list)
    dates = account["_dates"]
    for prev, day in zip(dates, dates[1:]):
        i = q.by_date[day]
        if not exits[prev] or buys[day] <= 1 or i+1 >= len(q.bars):
            continue
        ret = 100 * (q.bars[i+1]["open"] / q.bars[i]["open"] - 1)
        events["single" if exits[prev] == 1 else "multiple"].append(ret)
        if exits[prev] >= 2:
            union[day] = ret
            if i+5 < len(q.bars):
                events["multiple_5d"].append(100 * (q.bars[i+5]["open"] / q.bars[i]["open"] - 1))
    return dict(curve=summary(cr.summarize_curve(dates, account["_eq"])),
                closed=stats(r["pnl"] for r in rows), high_rs=groups,
                overnight_pct=round(mean(r["gap"] for r in rows), 6),
                residual_pct=round(mean(r["pnl"]-r["gap"] for r in rows), 6),
                beat_qqq_proxy_pct=stats(r["excess"] for r in rows)["win_pct"],
                sweep={k: stats(v) for k, v in events.items()})


def crypto_account(bundle, early):
    key = "oos" if early else "main"
    lo, hi = ("2018-01-01", START) if early else (START, "2027-01-01")
    return cr.run_clean_crypto(bundle["coins_"+key], bundle["btc_atrp_"+key],
                               {} if early else bundle["funding_main"],
                               sim.ms(lo), sim.ms(hi), sim.crypto_cfg(early), record_details=True)


def volume_study(coins, account):
    history, rates, tags = defaultdict(list), defaultdict(list), {}
    for sym, cd in coins.items():
        for i, x in enumerate(cd.b4h[:-1]):
            if x.is_wknd:
                continue
            hr = x.open_ms // 3600000 % 24
            prior = history[sym, hr]
            nxt = cd.b4h[i+1]
            if (len(prior) >= 20 and cd.vol_sma20[i] > 0 and not nxt.is_wknd
                    and account["start_date"] <= x.date_str <= account["end_date"]):
                old = x.volume / cd.vol_sma20[i] >= 1.2
                seasonal = x.volume / mean(prior[-20:]) >= 1.2
                rates[str(hr)].append((old, seasonal))
                tags[sym, nxt.open_ms] = (old, seasonal, hr)
            prior.append(x.volume)
    ordered = sorted(account["_trade_log"], key=lambda t: -t["pnl_pct_eq"])
    top = ordered[:math.ceil(len(ordered)*.05)]
    groups, strata, missed = defaultdict(list), defaultdict(lambda: [[], []]), []
    for index, t in enumerate(ordered):
        if t["eng"] != "DC":
            continue
        old, passed, hr = tags[t["sym"], t["entry_ms"]]
        check(old, "突破交易未通过原始量能条件")
        groups["both" if passed else "original_only"].append(t["pnl_pct_eq"])
        strata[hr, t["dir"], t["sym"], t["date"][:4]][int(passed)].append(t["pnl_pct_eq"])
        if not passed and index < len(top):
            missed.append(t["pnl_pct_eq"])
    matches = [(mean(y)-mean(x), min(len(x), len(y))) for x, y in strata.values() if x and y]
    return dict(hourly_pct={h: [round(100*mean(col), 3) for col in zip(*v)] for h, v in rates.items()},
                groups={k: stats(v) for k, v in groups.items()}, top_n=len(top), missed_n=len(missed),
                missed_share_pct=round(100*sum(missed)/sum(t["pnl_pct_eq"] for t in top), 4),
                matched_strata=len(matches),
                matched_diff_pp=round(sum(d*w for d, w in matches)/sum(w for _, w in matches), 6))


def execution_study(trades):
    market = minute.load_market()
    closed = {(t["sym"], t["entry_ms"]): (t["eng"], t["dir"]) for t in trades}
    hits, groups, yearly = set(), defaultdict(list), defaultdict(list)
    for _, _, signals in market.timeline:
        for sig in signals:
            key = sig.sym, sig.entry_ms
            bars = market.windows[sig.sym][sig.entry_ms]
            price = bars[0].open
            drift = sig.d * (bars[1].open / price - 1) * 10000
            touches = [i for i, bar in enumerate(bars[:10])
                       if (bar.low < price if sig.d > 0 else bar.high > price)]
            kinds = ["raw"]
            if key in closed:
                check(closed[key] == (sig.eng, sig.d), "信号方向或引擎不匹配")
                hits.add(key)
                kinds.append("closed")
            for kind in kinds:
                if sig.eng == "DC" and sig.d == 1:
                    year = datetime.fromtimestamp(sig.entry_ms/1000, timezone.utc).year
                    yearly[f"{kind}_DC_long_{year}"].append((drift, touches == [0]))
                for label in ("all", sig.eng, sig.eng + ("_long" if sig.d > 0 else "_short")):
                    groups[kind+"_"+label].append((drift, touches == [0]))
    check(hits == set(closed) and len(groups["raw_all"]) == 2221, "分钟信号匹配不全")
    groups.update(yearly)
    return {k: dict(n=len(v), mean_bps=round(mean(x for x, _ in v), 5),
                    minute_zero_only=sum(one for _, one in v)) for k, v in groups.items()}


def attribution(joint, us, crypto, data, crypto_changes):
    eq, dates = joint["_eq"], joint["_dates"]
    dd = [v/p-1 for v, p in zip(eq, accumulate(eq, max))]
    low = dd.index(min(dd))
    high = eq.index(max(eq[:low]))
    recovery = next(i for i in range(low, len(eq)) if eq[i] >= eq[high])
    sat, _ = us_ledger(us, data)
    umap = dict(zip(us["_dates"], us["_eq"]))
    cmap = dict(zip(crypto["_dates"], crypto["_eq"]))
    u, c = 6500., 3500.
    prev_u, prev_c = umap[dates[0]], cmap[dates[0]]
    sums = [Counter(), Counter()]
    scale = 100 / eq[high]
    for i, (d, ru, _, rc, _) in enumerate(joint["_paired"], 1):
        part = sums[int(i > low)] if high < i <= recovery else Counter()
        sat_delta = sat[d]*u/prev_u*scale
        part["satellite"] += sat_delta
        part["QQQ"] += u*ru*scale - sat_delta
        for engine, change in crypto_changes[d].items():
            part[engine] += change*c/prev_c*scale
        prev_u, prev_c = umap.get(d, prev_u), cmap[d]
        u *= 1+ru
        c *= 1+rc
        gap = c - .35*(u+c)
        if abs(gap)/(u+c) >= .08:
            amount = math.copysign(min(abs(gap), .15*(u+c)), gap)
            if abs(amount) >= 10:
                u += amount - .0005*max(0, amount)
                c -= amount - .0005*min(0, amount)
                part["transfer_fee"] -= abs(amount)*scale*.0005
        check(abs(eq[i]-u-c) < 1e-6, f"联合账户未对齐 {d}")
    for part, start, end in zip(sums, (high, low), (low, recovery)):
        check(abs(sum(part.values()) - (eq[end]-eq[start])*scale) < 1e-6, "回撤归因未闭合")
        part["total"] = sum(part.values())
    return dict(peak=dates[high], trough=dates[low], recovered=dates[recovery],
                **{label: {k: round(v, 5) for k, v in part.items()}
                   for label, part in zip(("fall_pp", "repair_pp"), sums)})


def joint_study(us, crypto, data, changes, positions):
    joint = b.joint(us, crypto, START)
    days = set(us["_dates"])
    paired = joint["_paired"]
    common = [(d, ru, rc, 100*(joint["_eq"][i]/joint["_eq"][i-1]-1))
              for i, (d, ru, _, rc, _) in enumerate(paired, 1) if d in days]
    crowded = set()
    for day, *_ in common:
        t = sim.ms(day)
        if sum(a < t <= z and side == 1 for a, z, side in positions) >= 2:
            crowded.add(day)
    overlap = {}
    for frac in (.025, .05, .10):
        n = math.ceil(frac*len(common))
        left, right = [{row[0] for row in sorted(common, key=lambda row: row[k])[:n]}
                       for k in (1, 2)]
        overlap[str(frac)] = dict(n=n, same=len(left & right), crowded=len(left & right & crowded),
                                  independent=round(n*n/len(common), 3))
    tails = {}
    for label, flag in (("two_plus", True), ("less", False)):
        rets = sorted(x[3] for x in common if (x[0] in crowded) == flag)
        k = math.ceil(.05*len(rets))
        tails[label] = dict(n=len(rets), bottom_pct=round(mean(rets[:k]), 5),
                            top_pct=round(mean(rets[-k:]), 5))
    return dict(curve=summary(joint), common_days=len(common), overlap=overlap, tails=tails,
                corr_calendar=round(correlation([x[1] for x in paired], [x[3] for x in paired]), 6),
                attribution=attribution(joint, us, crypto, data, changes))


def calculate():
    result = dict(base=BASE, inputs=verify_inputs())
    earnings = json.loads((ROOT / "backtest/data/us_earnings_10y/earnings_28.json")
                          .read_text(encoding="utf-8-sig"))["items"]
    result["event_inventory"] = dict(symbols=len(earnings), events=sum(len(x["events"]) for x in earnings))
    data = cr.load_all_clean_us_data()
    config = (ROOT / "bot/config/universe_34.yaml").read_text(encoding="utf-8-sig")
    current = set(re.findall(r'symbol: "([A-Z0-9_]+)"', config))
    fixed = set(ref.Q4_NEW34_SYMS)
    check(len(fixed) == len(current) == 34, "观察池计数不符")
    result["pools"] = dict(removed=sorted(fixed-current), added=sorted(current-fixed),
                           missing=sorted(current-data.keys()))
    bundle = ref.load_crypto_bundle()
    crypto, early = crypto_account(bundle, False), crypto_account(bundle, True)
    detail = sim.crypto_run(bundle)
    check(detail["_eq"] == crypto["_eq"], "加密逐日基线不一致")
    changes = defaultdict(Counter)
    for timestamp, _, side, eng, delta, _ in detail["_journal"].changes:
        day = datetime.fromtimestamp(timestamp/1000, timezone.utc).date().isoformat()
        changes[day][eng + ("_long" if side == 1 else "_short")] += delta
    for i, day in enumerate(crypto["_dates"][1:], 1):
        check(abs(crypto["_eq"][i]-crypto["_eq"][i-1]-sum(changes[day].values())) < 1e-5,
              f"加密账本未闭合 {day}")
    trades = crypto["_trade_log"]
    positions = [(t["entry_ms"], t["exit_ms"], t["dir"]) for t in trades]
    positions.extend((p.start, math.inf, p.d) for p in detail["_active"].values())
    result["crypto"] = dict(curve=summary(crypto), closed=stats(t["pnl_pct_eq"] for t in trades),
        engines={eng+label: stats(t["pnl_pct_eq"] for t in trades if t["eng"] == eng and t["dir"] == side)
                 for eng in ("DC", "V6") for side, label in ((1, "_long"), (-1, "_short"))},
        main=volume_study(bundle["coins_main"][40], crypto),
        early_proxy=volume_study(bundle["coins_oos"][40], early),
        execution=execution_study(trades))
    union = {}
    result["us"], result["joint"] = {}, {}
    for pool in POOLS:
        us = b.us_run(data, pool, b.BASE_A1)
        result["us"][pool] = us_study(us, data, union)
        if pool != b.LEGACY:
            short = b.us_run(data, pool, b.BASE_A1, start=START)
            check(short["_eq"] == b.reference_us(data, pool, b.BASE_A1, start=START)["_eq"],
                  f"{pool} 逐日基线不一致")
            result["joint"][pool] = joint_study(short, crypto, data, changes, positions)
    result["dedup_sweep"] = stats(union.values())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true", help="复算并与冻结快照对照（默认）")
    mode.add_argument("--json", action="store_true", help="将复算结果输出到标准输出")
    args = parser.parse_args()
    result = calculate()
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False))
        return
    expected = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))
    for key in set(result) | set(expected):
        check(key in result and key in expected and result[key] == expected[key],
              f"复算差异 {key}，用 --json 导出到另一文件比对")
    print(f"输入校验通过 {result['inputs']} 份，复算与冻结快照一致")
    print("美股已平仓", *(result["us"][p]["closed"]["n"] for p in POOLS))
    print("加密已平仓", result["crypto"]["closed"]["n"], "分钟窗口",
          result["crypto"]["execution"]["raw_all"]["n"])
    for pool, block in result["joint"].items():
        c = block["curve"]
        print(pool, f"年化 {c['cagr_pct']}%  回撤 {c['maxdd_pct']}%  夏普 {c['sharpe']}")


if __name__ == "__main__":
    main()
