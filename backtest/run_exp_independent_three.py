"""三项独立复核。只使用本地历史，结果由 --write 写入，--verify 精确复算。"""
import argparse
import csv
import hashlib
import json
import math
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from itertools import product
from pathlib import Path
from statistics import fmean, median
from types import FunctionType

import numpy as np

import run_exp_jia1_intraday_overnight as us
import run_exp_jia2_crypto_tod_volume as vol
import run_crypto_1m_maker_microstructure as micro

b, cr, lg = us.b, us.cr, us.legacy
HERE = Path(__file__).resolve().parent
OUT = HERE / "results_exp_independent_three.json"
START = b.TERMS["59"]
POOLS = {"Q4": b.Q4, "PIT": b.PIT}
SEED = 20261224
N = 5000
MODES = ("IOC0", "M0", "M1", "DEPTH1", "IOC60")
COSTS = tuple(product((0, 5, 10), (20, 30)))


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def month(ts):
    return datetime.fromtimestamp(ts / 1000, timezone.utc).strftime("%Y-%m")


def stats(x):
    if not x:
        return {"n": 0}
    return dict(n=len(x), mean=fmean(x), median=median(x), win_pct=100*fmean(v > 0 for v in x),
                p05=float(np.quantile(x, .05)), p95=float(np.quantile(x, .95)))


def cluster(rows, difference=True):
    """每行 (入场月, 组别 0/1, 数值)。抽取整月，保留月内全部交易。"""
    by_month = defaultdict(lambda: np.zeros(4))
    for date, label, val in rows:
        a = by_month[date]
        a[2*int(label)] += val
        a[2*int(label)+1] += 1
    arr = np.array([by_month[d] for d in sorted(by_month)])
    need = (1, 3) if difference else (1,)
    if not len(arr) or np.any(arr.sum(axis=0)[list(need)] == 0):
        return None
    rng = np.random.default_rng(SEED)
    draws = rng.integers(len(arr), size=(N, len(arr)))
    sampled = arr[draws].sum(axis=1)
    valid = sampled[(sampled[:, list(need)] > 0).all(axis=1)]
    def metric(z):
        x = z[..., 0] / z[..., 1]
        return z[..., 2] / z[..., 3] - x if difference else x
    lo, hi = np.quantile(metric(valid), [.025, .975])
    return dict(months=len(arr), valid=len(valid), point=float(metric(arr.sum(axis=0))),
                lo=float(lo), hi=float(hi))


def contrast(rows, top):
    # 行内为入场月、主组标签、单笔净损益占入场权益百分比、分层键、交易键。
    result = {}
    for label, arr in (("all", rows), ("ex_top", [r for r in rows if r[4] not in top])):
        groups = defaultdict(lambda: [[], []])
        for _, flag, net, key, _ in arr:
            groups[key][int(flag)].append(net)
        matched = [(fmean(hi)-fmean(lo), min(len(hi), len(lo))) for lo, hi in groups.values() if lo and hi]
        pairs = sum(n for _, n in matched)
        result[label] = dict(
            high=stats([r[2] for r in arr if r[1]]), low=stats([r[2] for r in arr if not r[1]]),
            gap_pp=cluster([r[:3] for r in arr]), overlap_groups=len(matched), matched_weight=pairs,
            matched_pp=sum(x*n for x, n in matched)/pairs if pairs else None)
    return result


def direct_io(z, i):
    require(i >= 64, "盘中隔夜窗口不足")
    return math.fsum(math.log(z.close[k] / z.bars[k]["open"]) -
                     math.log(z.bars[k]["open"] / z.close[k-1]) for k in range(i-63, i))


def us_split(data, pref, pool):
    account = b.us_run(data, pool, b.BASE_A1)
    spy = cr.build_clean_spy_r63(data["SPYUSDT"])
    q = data["QQQUSDT"]
    signals = {(a, s): d for a, s, _, _, _, d in account["_entries"]}
    trades = sorted(account["_trade_log"], key=lambda t: -t["net"]/t["equity"])
    top = {(t["sym"], t["start"]) for t in trades[:math.ceil(len(trades)*.05)]}
    rows, switches = [], 0
    for t in trades:
        s, date = t["sym"], t["start"]
        d = signals[date, s]
        z = data[s]
        i, j = z.by_date[d], q.by_date[d]
        if z.close[i] / z.close[i-63] - 1 - spy[d] < .30:
            continue
        flag = direct_io(z, i) >= direct_io(q, j)
        require(d < date and flag == us.classify_high_rs_intraday(pref, s, i, j, us.Jia1Spec("DROP")),
                "盘中隔夜分类不符")
        switches += flag != (direct_io(z, i+1) >= direct_io(q, j+1))
        rows.append((date[:7], flag, 100*t["net"]/t["equity"], (s, date[:4]), (s, date)))
    return dict(closed=len(trades), top=len(top), high_rs=len(rows), reclassified=switches,
                **contrast(rows, top))


def crypto_split(bundle, feats, account):
    rows, tags = [], {}
    rates = defaultdict(list)
    for s, cd in bundle["coins_main"][40].items():
        history = defaultdict(list)
        for i, bar in enumerate(cd.b4h[:-1]):
            if bar.is_wknd:
                continue
            hour = bar.open_ms // 3600000 % 24
            prior = history[hour]
            nxt = cd.b4h[i+1]
            if (len(prior) >= 20 and cd.vol_sma20[i] > 0 and not nxt.is_wknd
                    and START <= bar.date_str <= account["_dates"][-1]):
                orig = bar.volume / cd.vol_sma20[i] >= 1.2
                flag = bar.volume / fmean(prior[-20:]) >= 1.2
                require(flag == (feats[s].tod_wkday_ratio[20][i] >= 1.2), "时段标签不符")
                tags[s, nxt.open_ms] = (hour, orig, flag)
                rates[f"{hour:02}"].append((orig, flag))
            prior.append(bar.volume)
    trades = sorted(account["_trade_log"], key=lambda t: -t["pnl_pct_eq"])
    top = {(t["sym"], t["entry_ms"]) for t in trades[:math.ceil(len(trades)*.05)]}
    for t in trades:
        if t["eng"] == "DC":
            s, ts = t["sym"], t["entry_ms"]
            h, passed, flag = tags[s, ts]
            require(passed, "原量能门槛未通过")
            rows.append((month(ts), flag, t["pnl_pct_eq"], (month(ts)[:4], s, t["dir"], h), (s, ts)))
    return dict(closed=len(trades), dc=len(rows), top=len(top),
                hourly={h: dict(n=len(v), original=100*fmean(x for x, _ in v),
                                seasonal=100*fmean(x for _, x in v)) for h, v in rates.items()},
                **contrast(rows, top))


def metrics(leg, annual=365.25):
    m = cr.summarize_curve(leg["_dates"], leg["_eq"], bars_per_year=annual)
    return {k: m[k] for k in ("cagr_pct", "maxdd_pct", "sharpe", "calmar")}


def change(a, b0):
    return {k: v-b0[k] for k, v in a.items()}


def replay(j, schedule=None):
    """固定基线触发日时，划转方向和金额仍由当日两腿净值计算。"""
    u, c = 6500., 3500.
    eq, dates = [u+c], []
    for d, ru, _, rc, _ in j["_paired"]:
        u *= max(.01, 1+ru)
        c *= max(.01, 1+rc)
        total = u+c
        trigger = abs(c/total-.35) >= .08 if schedule is None else d in schedule
        diff = c - total*.35
        move = min(abs(diff), total*.15)
        if trigger and move >= 10:
            fee = move*.0005
            if diff > 0:
                c -= move
                u += move-fee
            else:
                u -= move
                c += move-fee
            dates.append(d)
        eq.append(u+c)
    if schedule is None:
        require(eq == j["_eq"] and len(dates) == j["rebal_count"], "联合划转未逐日对齐")
    return metrics(dict(_dates=j["_dates"], _eq=eq)), dates


def attribution(base, candidate):
    m0, d0 = replay(base)
    m1, d1 = replay(candidate)
    fixed, df = replay(candidate, set(d0))
    return dict(actual=m1, actual_delta=change(m1, m0), frozen_delta=change(fixed, m0),
                trigger_delta=change(m1, fixed), baseline_days=d0, actual_days=d1, frozen_days=df,
                changed_dates=len(set(d0)^set(d1)))


def strategy(data, pref, bundle, crypto, legs):
    feats = vol.build_vol_features(bundle["coins_main"][40])
    result = dict(us={k: us_split(data, pref, p) for k, p in {**POOLS, "LEGACY": b.LEGACY}.items()},
                  crypto=crypto_split(bundle, feats, crypto), attribution={})
    cr_candidates = {mode: vol.crypto_run_jia2(bundle, feats, vol.Jia2Spec(mode))
                     for mode in ("TIER", "EQ", "ISO3_WKDAY")}
    for k, pool in POOLS.items():
        u = legs[k]
        base = b.joint(u, crypto, START)
        records = result["attribution"][k] = dict(base=metrics(base))
        for mode in ("DROP", "EQ"):
            variant = us.us_run_jia1(data, pref, pool, us.Jia1Spec(mode), start=START, end=b.END)
            records["us_"+mode] = dict(**attribution(base, b.joint(variant, crypto, START)),
                                       diagnostics=variant["diagnostics"])
        for mode, variant in cr_candidates.items():
            records["crypto_"+mode] = dict(**attribution(base, b.joint(u, variant, START)),
                                           diagnostics=variant["diagnostics"])
    return result


def us_coverage():
    """检查全部本地行情 CSV 的文件类别与实际时间间隔。"""
    groups = Counter()
    minute_files = []
    for path in sorted((HERE/"data").rglob("*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = [col.lower() for col in next(reader)]
            if "open_time" in header or "timestamp_ms" in header:
                index = header.index("open_time" if "open_time" in header else "timestamp_ms")
                times = [int(row[index]) for row in reader if row]
                step = min((y-x for x, y in zip(times, times[1:]) if y > x), default=0)
                groups[str(step)] += 1
                if 0 < step <= 60000:
                    minute_files.append(path.relative_to(HERE).as_posix())
            elif "fundingtime" in header:
                groups["funding"] += 1
            else:
                require(header[0] == "date", f"待核查时间格式 {path.name}")
                stamps = [datetime.fromisoformat(row[0]) for row in reader if row]
                require(all(d.hour == d.minute == d.second == 0 for d in stamps), "日线含分时数据")
                groups["date"] += 1
    require(len(minute_files) == 6 and all("crypto_1m_entry_windows/" in p for p in minute_files),
            "分钟覆盖变动，请复核")
    return dict(csv_count=sum(groups.values()), min_step_ms=dict(groups), minute_files=minute_files)


def us_cost(data, pref, crypto, legs):
    out = {}
    for k, pool in POOLS.items():
        base = b.joint(legs[k], crypto, START)
        for minimum in (0., .17):
            for bp in (0, 5, 10, 15):
                r = us.us_run_jia1(data, pref, pool, us.Jia1Spec("BASE"), start=START, end=b.END,
                                   min_leg_fee_usd=minimum, extra_satellite_entry_bps=bp)
                if minimum == bp == 0:
                    b.check_us(b.reference_us(data, pool, b.BASE_A1, start=START, end=b.END), r)
                    require(legs[k]["_eq"] == r["_eq"], "美股买入零压力路径不符")
                base_ids = {(a, s) for a, s, *_ in legs[k]["_entries"]}
                ids = {(a, s) for a, s, *_ in r["_entries"]}
                joint = b.joint(r, crypto, START)
                out[f"{k}_{minimum}_{bp}"] = dict(
                    us=metrics(r, 252.), joint=metrics(joint), attribution=attribution(base, joint),
                    exec_cost_pct_eq=r["diagnostics"]["exec_cost_pct_eq"],
                    win_pct=r["diagnostics"]["win_rate_pct"], closed=r["trades"], trips=r["trips"],
                    only_base=len(base_ids-ids), only_stress=len(ids-base_ids))
    return out


def delayed_fill(sig, rows, cfg, depth_bp=0):
    """只改穿透窗口，不平移限价或回退截止点。深度压力为额外价格穿透要求。"""
    d, opening = sig.d, rows[0].open
    if cfg.mode == micro.TAKER:
        px = rows[1].open * (1+d*cfg.slip/10000)
        if d*(rows[1].open-sig.sl) <= 0 or not micro.valid_distance(sig, px):
            return micro.Fill("fallback_aborted", 1, 0)
        return micro.Fill("taker", 1, px)
    require(cfg.mode == micro.FB and cfg.timeout == 10 and cfg.off == 0 and not cfg.touch, "挂单参数异常")
    if not micro.valid_distance(sig, opening):
        return micro.Fill("invalid", 0, 0)
    threshold = opening * (1-d*depth_bp/10000)
    for i in range(1, cfg.timeout):
        x = rows[i].low if d > 0 else rows[i].high
        if d*(x-threshold) < 0:
            return micro.Fill("maker", i, opening)
    # 使用原回退检查，输入仅屏蔽已失效的穿透区间，避免复制原撮合后半段。
    neutral = micro.Minute(opening, opening, opening, opening)
    tail = (neutral,)*cfg.timeout + (rows[cfg.timeout],)
    return micro.execute(sig, tail, cfg)


def simulate(market, mode, slip, stop):
    require(mode in MODES, "未知撮合模式")
    taker = mode in ("IOC0", "IOC60")
    cfg = micro.Config(micro.TAKER if taker else micro.FB, 0 if taker else 10,
                       slip=slip, stop=stop)
    def delayed(sig, rows, cfg):
        return delayed_fill(sig, rows, cfg, int(mode == "DEPTH1"))
    if mode in ("IOC0", "M0"):
        return micro.simulate(market, cfg)
    # 冻结的原引擎属于 142 项校验输入。仅在独立函数命名空间替换撮合，不改模块全局状态。
    fn = micro.simulate
    require("execute" in fn.__code__.co_names, "原撮合接口已变化")
    replay_fn = FunctionType(fn.__code__, dict(fn.__globals__, execute=delayed), fn.__name__)
    return replay_fn(market, cfg)


def drift_study(market, baseline):
    raw = [s for _, _, group in market.timeline for s in group]
    closed = {(t["sym"], t["entry_ms"]): (t["eng"], t["dir"]) for t in baseline["_trade_log"]}
    hits, sensitive = set(), set()
    by = defaultdict(list)
    counts = Counter(s.entry_ms for s in raw)
    for sig in raw:
        rows = market.windows[sig.sym][sig.entry_ms]
        d, p = sig.d, rows[0].open
        x = d*(rows[1].open/p-1)*10000
        key = sig.sym, sig.entry_ms
        labels = ["raw"]
        if key in closed:
            require((sig.eng, sig.d) == closed[key], "成交方向或引擎不符")
            hits.add(key)
            labels.append("closed")
            crosses = [j for j, m in enumerate(rows[:10]) if
                       (m.low < p if d > 0 else m.high > p)]
            if crosses == [0]:
                sensitive.add(sig)
        for tag in labels:
            stamp = month(sig.entry_ms)
            label = sig.eng + ("_long" if d > 0 else "_short")
            for name in ("all", label, label+"_"+stamp[:4], label+("_batch" if counts[sig.entry_ms] > 1 else "_solo")):
                by[tag+"_"+name].append((stamp, 0, x))
    require(len(raw) == 2221 and hits == set(closed) and len(sensitive) == 93, "入场窗口不符")
    out = {}
    for key, v in by.items():
        s = stats([x for _, _, x in v])
        s["adverse_pct"] = s.pop("win_pct")
        out[key] = dict(**s, ci=cluster(v, False))
    return out, sensitive


def compare(r, base, market):
    paired = micro.paired(r, base)
    edges, entry, by = [], [], defaultdict(list)
    only_zero, first_stop, mkt_through = 0, 0, 0
    for sig in sorted(r.attempts):
        f = r.attempts[sig]
        rows = market.windows[sig.sym][sig.entry_ms]
        if f.minute >= 1:
            first_stop += (rows[0].low <= sig.sl if sig.d > 0 else rows[0].high >= sig.sl)
            mkt_through += (sig.d*(rows[1].open-rows[0].open) < 0)
        a, b0 = r.trades.get(sig), base.trades.get(sig)
        if not (a and b0 and a.exit_ms and b0.exit_ms):
            continue
        edge = a.net_bp - b0.net_bp
        stamp = month(sig.entry_ms)
        edges.append((stamp, 0, edge))
        ref = rows[0].open
        entry.append((sig.d*(b0.fill.price-a.fill.price) +
                      b0.fill.fee*b0.fill.price - a.fill.fee*a.fill.price)*10000/ref)
        by[sig.eng+("_long" if sig.d > 0 else "_short")].append(edge)
        by[a.fill.kind].append(edge)
        if f.kind == "fallback":
            only_zero += int(rows[0].low < ref if sig.d > 0 else rows[0].high > ref)
    require(len(edges) == paired["closed_pairs"] and
            abs(fmean(e[2] for e in edges)-paired["closed_net_bp"]) < 1e-9, "净回报配对不平")
    return dict(paired=paired, closed_ci=cluster(edges, False), entry_saving_bp=fmean(entry),
                by_group={k: stats(v) for k, v in by.items()},
                common_fb_after_zero_cross=only_zero, minute0_stop_if_delayed=first_stop,
                minute1_through_reference=mkt_through)


def intersection(runs, sensitive):
    """锁定三个账户共同已平仓的信号，按原 93 个窗口拆出两种撮合的变化。"""
    base, early, late = [runs[k].trades for k in ("IOC0", "M0", "M1")]
    triples = sorted(s for s in base.keys() & early.keys() & late.keys()
                     if all(t[s].exit_ms for t in (base, early, late)))
    out = {}
    for k, select in (("all", triples), ("sensitive", [s for s in triples if s in sensitive]),
                      ("other", [s for s in triples if s not in sensitive])):
        x = [early[s].net_bp-base[s].net_bp for s in select]
        y = [late[s].net_bp-base[s].net_bp for s in select]
        delta = [v-u for u, v in zip(x, y, strict=True)]
        out[k] = dict(n=len(select), m0=fmean(x), m1=fmean(y), diff=fmean(delta),
                      weighted_diff=sum(delta)/len(triples),
                      ci=cluster([(month(s.entry_ms), 0, v) for s, v in zip(select, delta)], False))
    require(abs(out["all"]["diff"]-out["sensitive"]["weighted_diff"]-
                out["other"]["weighted_diff"]) < 1e-9, "首分钟归因未闭合")
    return out


def physical_checks(runs):
    out = {}
    for cutoff in ("2023-06-30", "2024-12-31"):
        folder = HERE / ("independent_cut_"+uuid.uuid4().hex)
        folder.mkdir()
        try:
            end, removed = micro.truncate_copy(folder, cutoff)
            sub = micro.load_market(folder)
            checks = {k: micro.compare_prefix(v, simulate(sub, k, 5, 20), end) for k, v in runs.items()}
            out[cutoff] = dict(removed=removed, windows=sub.audit["windows"], checks=checks)
        finally:
            for path in folder.glob("*.csv"):
                path.unlink()
            folder.rmdir()
    return out


def execution(crypto, legs):
    market = micro.load_market()
    drift, sensitive = drift_study(market, crypto)
    results, frozen, locked = {}, {}, {}
    for slip, stop in COSTS:
        runs = {mode: simulate(market, mode, slip, stop) for mode in MODES}
        base = runs["IOC0"]
        locked[f"{slip}_{stop}"] = intersection(runs, sensitive)
        if (slip, stop) == (5, 20):
            frozen = runs
        for mode, r in runs.items():
            leg = dict(_dates=r.dates, _eq=r.equity, _free_frac=r.free)
            extra = compare(r, base, market) if mode != "IOC0" else {}
            joint = {k: metrics(b.joint(u, leg, START)) for k, u in legs.items()}
            results[f"{mode}_{slip}_{stop}"] = dict(
                **extra, summary=micro.summary(r), groups=micro.groups(r), crypto=metrics(leg),
                joint=joint, first_bar_stop=sum(p.first_sl for p in r.trades.values()),
                sensitive=dict(Counter(r.attempts[s].kind if s in r.attempts else "absent"
                                       for s in sorted(sensitive))))
    return dict(audit=market.audit, drift=drift, minute0_sensitive=len(sensitive),
                scenarios=results, intersection=locked, physical=physical_checks(frozen))


def registry(results):
    rows = []
    for family, modes, reason in (
        ("A1", ["DROP_EXC", "EQ_EXC"], "原认证跨池与邻点未通过，固定再平衡日仅用于归因"),
        ("A2", ["TIER", "EQ", "ISO3_WKDAY"], "原认证跨池未通过，固定再平衡日仅用于归因"),
        ("US_COST", list(results["us_cost"]), "缺美股分钟数据，仅作压力测试"),
    ):
        for mode in modes:
            rows.append(dict(family=family, id=mode, reason=reason))
    for key, r in results["execution"]["scenarios"].items():
        if key.startswith("IOC"):
            why = "直接成交参照或整分钟延迟压力，不能替代实测"
        elif r["paired"]["closed_net_bp"] < 5:
            why = "共同已平仓净改善低于 5 基点"
        elif r["closed_ci"]["lo"] < 5:
            why = "均值达到 5 基点，按月重采样下端低于门槛，且缺秒级成交观测"
        else:
            why = "仅在假设成本下达标，缺秒级成交观测，不能单独晋级"
        rows.append(dict(family="CRYPTO_COST", id=key, reason=why))
    return dict(total_trials=len(rows), new_signal_candidates=0, reused_prior_trials={"A1": 36, "A2": 33},
                bootstrap_runs=N, seed=SEED, trials=rows, decision="均不进入生产")


def calculate():
    data = cr.load_all_clean_us_data()
    pref = us.build_io_prefix(data)
    bundle = us.ref.load_crypto_bundle()
    crypto = cr.run_clean_crypto(bundle["coins_main"], bundle["btc_atrp_main"], bundle["funding_main"],
                                 lg.ms(START), lg.ms("2027-01-01"), lg.crypto_cfg(False), record_details=True)
    legs = {k: b.us_run(data, p, b.BASE_A1, start=START, end=b.END) for k, p in POOLS.items()}
    out = dict(coverage=us_coverage(), strategy=strategy(data, pref, bundle, crypto, legs),
               us_cost=us_cost(data, pref, crypto, legs), execution=execution(crypto, legs))
    out["experiment_registry"] = registry(out)
    return out


def normalized(x):
    if isinstance(x, dict):
        return {k: normalized(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [normalized(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return round(float(x), 8)
    if isinstance(x, np.integer):
        return int(x)
    return x


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true")
    group.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = normalized(calculate())
    encoded = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if args.write:
        OUT.write_text(encoded, encoding="utf-8", newline="\n")
    else:
        require(OUT.read_text(encoding="utf-8") == encoded, "与独立复核快照不符")
    print("独立复核", "写入完成" if args.write else "逐字段通过",
          "登记", result["experiment_registry"]["total_trials"], "行",
          "SHA256", hashlib.sha256(encoded.encode()).hexdigest())
    for slip in (0, 5, 10):
        for mode in ("M0", "M1", "DEPTH1"):
            r = result["execution"]["scenarios"][f"{mode}_{slip}_20"]
            print(mode, slip, "共同已平仓净改善", round(r["paired"]["closed_net_bp"], 3),
                  "基点，95% 区间", round(r["closed_ci"]["lo"], 3), round(r["closed_ci"]["hi"], 3))


if __name__ == "__main__":
    main()
