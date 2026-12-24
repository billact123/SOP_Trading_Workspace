"""仅分解冻结账本的真实回测成交。没有新的交易决策或候选筛选。"""
import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from statistics import fmean, median

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "docs/explorations/20261223_us_crypto"))
import reproduce as ref
import run_exp_jia4_satellite_attribution as fork

b, check = ref.b, ref.check
OUT = HERE / "results.json"
TAGS = ("near_old_extreme", "relative_break", "first_break")


def entry_tags(hist, peers, d, atr):
    """hist 按时间升序包含信号柱及之前 80 根，元素为收盘及方向对应的极值。"""
    check(len(hist) == 81 and atr > 0 and d in (-1, 1), "信号柱历史不足")
    c, edge = zip(*hist)
    def breaks(i):
        return d*c[i] > max(d*x for x in edge[i-40:i])
    check(breaks(80), "原成交未突破 40 根通道")
    gap = max(d*x for x in edge[:40])-d*c[-1]
    relative = None
    if peers:
        check(all(len(p) == 41 for p in peers), "基准区间错误")
        ratios = [d*(math.log(x)-fmean(map(math.log, group)))
                  for x, group in zip(c[-41:], zip(*peers), strict=True)]
        relative = ratios[-1] > max(ratios[:-1])
    return dict(near_old_extreme=0 < gap <= 2*atr, relative_break=relative,
                first_break=not any(breaks(i) for i in range(40, 80)))


def row(symbol, year, d, net, ent, atr, hist, peers, held):
    risk = d*(ent-hist[-1][0])+2*atr
    check(.5*atr <= risk <= 5*atr and math.isfinite(net), "初始风险或损益异常")
    def peak(col):
        return max([0.] + [d*(x[col]-ent)/risk for x in held])
    close, wick = peak(0), peak(1)
    check(0 <= close <= wick+1e-9, "收盘超出极值")
    return dict(sym=symbol, year=year, d=d, net=net, close=close, wick=wick,
                **entry_tags(hist, peers, d, atr))


def us_rows(data, pool):
    run = b.us_run(data, pool, b.BASE_A1)
    ctx = fork.prepare_pool_ctx(data, pool)
    base = fork.us_replay(ctx, capture_snapshots=True, record_meta=True)
    check(base["_eq"] == run["_eq"] and base["_entries"] == run["_entries"], "分叉基线不符")
    index = {date: i for i, date in enumerate(base["_dates"])}
    qqq = data["QQQUSDT"]
    signals = {(a, s): sig for a, s, _, _, _, sig in run["_entries"]}
    rows = []
    for t in run["_trade_log"]:
        sym, start = t["sym"], t["start"]
        z = data[sym]
        sig = signals[start, sym]
        i, j, k = (z.by_date[a] for a in (sig, start, t["end"]))
        check(i+1 == j < k and t["eng"] == "A", "美股成交索引不符")
        hist = [(z.close[h], z.high[h]) for h in range(i-80, i+1)]
        held = [(z.close[h], z.high[h]) for h in range(j, k)]
        dates = [z.bars[h]["date"] for h in range(i-40, i+1)]
        peers = [[qqq.close[qqq.by_date[dt]] for dt in dates]] if all(dt in qqq.by_date for dt in dates) else []
        rows.append(row(sym, start[:4], 1, t["net"]/t["equity"]*100, t["entry"],
                        z.atr14[i], hist, peers, held))
        # 在相同交易日前快照分叉。仅截取原退出日之前的日历，保留全局交易日下标。
        a, end = index[start], index[t["end"]]
        inp = dict(ctx, dates=ctx["dates"][:end+1])
        state = base["_snapshots"][a]
        unchanged = fork.us_replay(inp, start_di=a, init_state=state)
        check(unchanged["_eq"] == base["_eq"][a:end+1], "不跳单时路径不符")
        skip = fork.us_replay(inp, start_di=a, init_state=state, skip_entry=(start, sym))
        check((start, sym) not in [e[:2] for e in skip["_entries"]], "跳单未生效")
        rows[-1].update(fork_pp=100*(base["_eq"][end]/skip["_eq"][-1]-1),
                        tier=base["_entry_meta"][start, sym]["rs_tier"])
    return rows


def crypto_rows(bundle, early):
    run = ref.crypto_account(bundle, early)
    coins = bundle["coins_oos" if early else "coins_main"][40]
    ends = {s: {x.close_ms: i for i, x in enumerate(z.b4h)} for s, z in coins.items()}
    check(all(len(ends[s]) == len(z.b4h) for s, z in coins.items()), "重复收盘时间")
    rows, v6 = [], []
    for t in run["_trade_log"]:
        if t["eng"] == "V6":
            v6.append(dict(net=t["pnl_pct_eq"]))
            continue
        sym, d = t["sym"], t["dir"]
        z = coins[sym]
        j = z.idx4h[t["entry_ms"]]
        k = ends[sym][t["exit_ms"]]
        i = j-1
        check(t["eng"] == "DC" and j <= k and z.b4h[k].close_ms == t["exit_ms"]
              and z.b4h[i].close_ms < t["entry_ms"]
              and z.b4h[i].open_ms+14400000 == t["entry_ms"], "加密成交索引不符")
        def point(x):
            return (x.close, x.high if d > 0 else x.low)
        hist = [point(x) for x in z.b4h[i-80:i+1]]
        held = [point(x) for x in z.b4h[j:k]]
        times = [x.open_ms for x in z.b4h[i-40:i+1]]
        peers = [[coin.b4h[coin.idx4h[ts]].close for ts in times] for s, coin in coins.items()
                 if s != sym and all(ts in coin.idx4h for ts in times)]
        rows.append(row(sym, z.b4h[j].date_str[:4], d, t["pnl_pct_eq"], z.b4h[j].open,
                        z.atr14[i], hist, peers, held))
    return rows, v6


def basic(rows):
    values = [r["net"] for r in rows]
    if not values:
        return dict(n=0)
    wins = [v for v in values if v > 0]
    losses = [-v for v in values if v < 0]
    ans = dict(n=len(values), wins=len(wins), losses=len(losses),
                win_pct=100*len(wins)/len(values), mean_net_pct=fmean(values),
                reward_loss=fmean(wins)/fmean(losses) if losses and wins else None,
                top=sum(r.get("top", False) for r in rows))
    if "close" in rows[0]:
        ans["close_1r_pct"] = 100*fmean(r["close"] >= 1 for r in rows)
    if "fork_pp" in rows[0]:
        xs = [r["fork_pp"] for r in rows]
        ans.update(fork_mean=fmean(xs), fork_median=median(xs),
                   fork_positive_pct=100*fmean(x > 0 for x in xs))
    return ans


def by_tag(rows, key):
    groups = defaultdict(lambda: [[], []])
    for r in rows:
        if r[key] is not None:
            groups[r["sym"], r["year"], r["d"]][int(r[key])].append(r["net"])
    matched = [(min(len(a), len(b)), fmean(b)-fmean(a),
                fmean(x > 0 for x in b)-fmean(x > 0 for x in a)) for a, b in groups.values() if a and b]
    weight = sum(v[0] for v in matched)
    def avg(i):
        return sum(v[0]*v[i] for v in matched)/weight if weight else None
    out = {str(flag): basic([r for r in rows if r[key] is flag]) for flag in (True, False, None)}
    check(sum(g["n"] for g in out.values()) == len(rows), "标签有遗漏")
    out.update(matched_weight=weight, matched_net_gap_pp=avg(1),
               matched_win_gap_pp=100*avg(2) if weight else None)
    return out


def report(rows):
    rows = sorted(rows, key=lambda r: -r["net"])
    for i, r in enumerate(rows):
        r["top"] = i < math.ceil(.05*len(rows))
    lost = [r for r in rows if r["net"] < 0]
    out = dict(base=basic(rows), tags={key: by_tag(rows, key) for key in TAGS})
    if "tier" in rows[0]:
        out["near_by_rs"] = {tier: by_tag([r for r in rows if r["tier"] == tier], "near_old_extreme")
                             for tier in sorted({r["tier"] for r in rows})}
    for field in ("close", "wick"):
        split = {}
        for label, lo, hi in (("none", -1, 0), ("below1", 0, 1), ("one_to_three", 1, 3),
                              ("three_plus", 3, math.inf)):
            xs = [r for r in lost if (r[field] == 0 if label == "none" else
                                     r[field] > 0 and lo <= r[field] < hi)]
            split[label] = dict(n=len(xs), loss_share_pct=100*sum(r["net"] for r in xs)/sum(r["net"] for r in lost))
        check(sum(g["n"] for g in split.values()) == len(lost), "亏损笔数不守恒")
        out[field] = split
        out[field+"_reached_1r"] = basic([r for r in rows if r[field] >= 1])
        out[field+"_reached_3r"] = basic([r for r in rows if r[field] >= 3])
    return out


def calculate():
    data = ref.cr.load_all_clean_us_data()
    out = {"inputs": ref.verify_inputs(), "experiment_registry": dict(
        total_trials=0, family="FISHTAIL_ATTRIBUTION", diagnostic_tags=list(TAGS),
        scope="原账本成交描述，无新策略候选，所有标签均未获上线认证")}
    for pool, count in zip(ref.POOLS, (242, 355, 568), strict=True):
        rows = us_rows(data, pool)
        check(len(rows) == count, "美股成交数量有变")
        out[pool] = report(rows)
    bundle = ref.ref.load_crypto_bundle()
    for early, key, count in ((False, "MAIN", 862), (True, "EARLY", 403)):
        dc, v6 = crypto_rows(bundle, early)
        check(len(dc)+len(v6) == count, "加密成交数量有变")
        out[key+"_V6"] = basic(v6)
        out[key+"_DC"] = report(dc)
        for d, side in [(1, "long"), (-1, "short")]:
            out[key+"_DC_"+side] = report([r.copy() for r in dc if r["d"] == d])
    return out


def main():
    parser = argparse.ArgumentParser()
    option = parser.add_mutually_exclusive_group(required=True)
    option.add_argument("--write", action="store_true")
    option.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = calculate()
    content = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)+"\n"
    if args.write:
        OUT.write_text(content, encoding="utf-8", newline="\n")
    else:
        check(OUT.read_text(encoding="utf-8") == content, "复核与快照不一致")
    print("写入完成" if args.write else "复核一致", result["inputs"], "份输入")
    for k, r in result.items():
        if isinstance(r, dict) and "base" in r:
            print(k, r["base"]["n"], "亏损", r["base"]["losses"], "收盘分段",
                  [x["n"] for x in r["close"].values()], "极值分段", [x["n"] for x in r["wick"].values()])


if __name__ == "__main__":
    main()
