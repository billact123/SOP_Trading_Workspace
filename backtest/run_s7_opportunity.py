"""S7 第四阶段账户与压力对照。先运行 backtest.s7_opportunity_trials。"""
import argparse
from collections import Counter, defaultdict
from copy import copy
import csv
import json
from statistics import fmean

from .run_s7_attribution import EPS, table, ticker
from .s7_counterfactuals import OUT as PREVIOUS, checksum
from .s7_opportunity import (NAMES, OUT, Market, archive, engine, market, require, reset)
from .s7_opportunity_trials import TRIALS


def without(m, sym):
    """仅缩减排名母池。原始指标不变，行业、排序和初始名单重新计算。"""
    variant = copy(m)
    variant.panel = copy(m.panel)
    variant.panel.stocks = {s: u for s, u in m.panel.stocks.items() if s != sym}
    variant.panel.ranks = {}
    variant.history = {}
    return variant


def best_stock(m, run):
    pnl = Counter()
    closed = set()
    for t in run["_trade_log"]:
        pnl[t["sym"]] += t["net"]/t["equity"]
        closed.add((t["start"], t["sym"]))
    end = run["_dates"][-1]
    for sym in run["_members"][max(run["_members"])]:
        if not any(s == sym and (d, s) not in closed for d, s, *_ in run["_entries"]):
            continue
        # 未平仓在每日 mark 中已扣进入成本，分母也为入场权益。
        pnl[sym] = sum(value for day, value in run["_changes"][sym, 1, "A"] if day <= end)
    for s, fraction in pnl.items():
        require(s in m.panel.stocks and abs(fraction-sum(v for _, v in run["_changes"][s, 1, "A"])) < 1e-8,
                "股票贡献与持仓盯市不符")
    return min(pnl, key=lambda s: (-pnl[s], s))


def describe(run, method, scenario, removed="", comparison=False):
    stats = engine.describe(run)
    is_us = "_entries" in run
    metrics = engine.cr.summarize_curve(run["_dates"], run["_eq"], 252 if is_us else 365.25)
    events = run.get("events", [])
    count = sum(len(e["swaps"]) for e in events)
    return dict(情景=scenario, 方案=NAMES.get(method, "严格核验"), 代码=method,
                剔除标的=ticker(removed), 同股对照="是" if comparison else "否",
                起点=stats["start"], 终点=stats["end"], 年化百分比=stats["cagr_pct"],
                最大回撤百分比=stats["maxdd_pct"], 夏普=metrics["sharpe"], 终值美元=stats["final_equity"],
                换股对数=count if events else None,
                平均季度席位换手百分比=100*count/(max(1, len(events)-1)*28) if events else None,
                卫星开仓笔数=len(run["_entries"]) if is_us else None, 平仓笔数=run.get("trades"),
                熔断=run.get("trips"), 净值校验=stats["sha256"]["_eq"])


def accounts():
    meta, _ = archive()
    raw = market(False)
    rows = []
    for method in [*NAMES, "STRICT"]:
        r = raw.run(method)
        if method in ("S7", "STRICT"):
            key = "conditional_2000" if method == "S7" else "strict_2000"
            for k, v in engine.describe(r)["sha256"].items():
                require(meta["cases"][key]["sha256"][k] == v, f"原库复现失败 {key} {k}")
        rows.append(describe(r, method, "未修正原库"))
    print("原版条件与严格路径核对通过", flush=True)
    m = Market(reset(raw.panel))
    del raw
    base, comparison = {}, {}
    paths, trades, events = [], [], []
    prior = json.loads((PREVIOUS / "dell_check.json").read_text(encoding="utf8"))
    for method in [*NAMES, "STRICT"]:
        run = m.run(method)
        base[method] = run
        if method in ("S7", "STRICT"):
            case = "conditional_2000" if method == "S7" else "strict_2000"
            require(engine.describe(run)["sha256"] == prior["scenarios"][case]["digest"],
                    f"修正基准不一致 {method}")
        rows.append(describe(run, method, "全期"))
        paths.extend(dict(代码=method, 交易日=d, 净值美元=v)
                     for d, v in zip(run["_dates"], run["_eq"], strict=True))
        trades.extend(dict(代码=method, 信号日=sig, 开仓日=d, 标的=ticker(s), 成交价=px, 买入额美元=amt)
                      for d, s, _, px, amt, sig in run["_entries"])
        events.extend(dict(method=method, **e) for e in run["events"])
    print("修正后对照及逐日净值通过", flush=True)
    for method in NAMES:
        for label, kw in (("早段", {"end": "2016-12-31"}), ("近段", {"start": "2017-01-01"}),
                          ("滑点10基点", {"slip_side": .001})):
            r = m.run(method, **kw)
            rows.append(describe(r, method, label))
        winner = best_stock(m, base[method])
        reduced = without(m, winner)
        if winner not in comparison:
            benchmark = reduced.run("S7")
            comparison[winner] = describe(benchmark, "S7", "剔除头部股", winner, True)
            rows.append(comparison[winner])
        if method != "S7":
            alt = reduced.run(method)
            require(all(winner not in e["after"] for e in alt["events"]), "剔除股票仍在池")
            rows.append(describe(alt, method, "剔除头部股", winner))
    print("分段、成本及剔除主要贡献股回放完成", flush=True)
    coins, _ = engine.crypto_accounts(engine.ref.load_crypto_bundle())
    for term, start in engine.TERMS.items():
        for method in NAMES:
            leg = m.run(method, start=start, end=engine.END)
            joint = engine.joint(leg, coins[term][1], start)
            if method == "S7" and term == "59":
                ref = meta["cases"]["joint_conditional_2021"]
                require(engine.describe(joint)["sha256"] == ref["sha256"], "联合基准漂移")
            rows.append(describe(joint, method, "联合"+start[:4]))
    return rows, dict(daily=paths, entries=trades), events


def count(rows):
    valid = [r for r in rows if r["testable"]]
    full = [r for r in valid if r.get("complete4")]
    good = [r for r in valid if r["independent"]]
    return dict(总数=len(rows), 可比=len(valid), 无效=sum(abs(r["bp"]) <= EPS for r in valid),
                无效占比=100*sum(abs(r["bp"]) <= EPS for r in valid)/len(valid) if valid else None,
                换入未成交=sum(not r["bought"] for r in valid),
                换入笔数=sum(len(r["bought"]) for r in valid), 其中同业重叠=sum(len(r["same"]) for r in valid),
                新增笔次=sum(len(r["added"]) for r in valid), 挤出笔次=sum(len(r["lost"]) for r in valid),
                错开笔数=sum(len(r["clear"]) for r in valid),
                独立笔数=sum(len(r["independent"]) for r in valid), 独立对数=len(good),
                每百对独立笔数=100*sum(len(r["independent"]) for r in valid)/len(valid) if valid else None,
                独立对占比=100*len(good)/len(valid) if valid else None,
                独立对增益=sum(r["bp"] > EPS for r in good), 独立对拖累=sum(r["bp"] < -EPS for r in good),
                独立对平均基点=fmean(r["bp"] for r in good) if good else None,
                当季正=sum(r["bp"] > EPS for r in valid), 当季负=sum(r["bp"] < -EPS for r in valid),
                满四季=len(full), 满四季仍无效=sum(abs(r["bp"]) <= EPS and abs(r["bp4"]) <= EPS for r in full),
                当季零四季转正=sum(abs(r["bp"]) <= EPS and r["bp4"] > EPS for r in full),
                满四季正=sum(r["bp4"] > EPS for r in full), 满四季负=sum(r["bp4"] < -EPS for r in full))


def tag(r):
    return "有错开" if r["solo"] else ("全部重叠" if r["recent"] else "近期无突破")


def line(r):
    def listing(key):
        return " ".join(d+"/"+ticker(s) for d, s in r.get(key, []))
    return dict(方案=NAMES.get(r["method"], "逐只尝试"), 代码=r["method"], 截止日=r["cutoff"],
                生效日=r["start"], 当季截至=r["stop"], 完整当季="是" if r["complete"] else "否",
                候选=ticker(r["sym"]), 当期排名=r["rank"], 换出=ticker(r.get("out", "")),
                近期突破天数=r["recent"], 近期错开天数=r["solo"], 预筛类别=tag(r),
                原规则已选=("是" if r.get("selected") else "否") if "selected" in r else "",
                可比="是" if r["testable"] else "否", 当季增量基点=r.get("bp"),
                换入成交日=" ".join(r.get("bought", [])), 同业重叠日=" ".join(r.get("same", [])),
                错开成交日=" ".join(r.get("clear", [])), 独立开仓日=" ".join(r.get("independent", [])),
                新增交易=listing("added"), 挤出交易=listing("lost"),
                四季截至=r.get("stop4"), 满四季=("是" if r["complete4"] else "否") if "complete4" in r else "",
                四季增量基点=r.get("bp4"))


def summarize(events):
    trials = defaultdict(list)
    for r in map(json.loads, TRIALS.read_bytes().splitlines()):
        trials[r["method"]].append(r)
    checks = {(p["生效日"], p["换出"], p["换入"]): p for p in csv.DictReader(
        (PREVIOUS/"dell_pairs.csv").read_text(encoding="utf-8-sig").splitlines())}
    require(len(checks) == len(trials["S7"]), "主对照换股数不同")
    for r in trials["S7"]:
        p = checks[r["start"], ticker(r["out"]), ticker(r["sym"])]
        require(abs(r["bp"]-float(p["当季增量基点"])) < EPS and
                abs(r["bp4"]-float(p["四季增量基点"])) < EPS, "上轮逐对撤销不一致")
    variants, records = [], []
    for name in NAMES:
        expected = [(e["effective"], p["out_symbol"], p["in_symbol"]) for e in events
                    if e["method"] == name for p in e["swaps"]]
        require(expected == [(r["start"], r["out"], r["sym"]) for r in trials[name]], "决策与对照不一致")
        for scope, part in (("含截尾", trials[name]), ("完整季", [r for r in trials[name] if r["complete"]])):
            variants.append(dict(方案=NAMES[name], 代码=name, 样本=scope, **count(part)))
        records.extend(map(line, trials[name]))
    probes = trials["PROBE"]
    expected = [(e["effective"], s) for e in events if e["method"] == "S7" and e["before"] for s in e["pending"]]
    require(expected == [(r["start"], r["sym"]) for r in probes], "候选集合不一致")
    groups = []
    for period, sample in (("全部完整季", lambda r: True), ("2000至2016", lambda r: r["start"] < "2017"),
                           ("2017起", lambda r: r["start"] >= "2017"),
                           ("前20名", lambda r: r["rank"] <= 20), ("递补", lambda r: r["rank"] > 20)):
        for label in ("近期无突破", "全部重叠", "有错开"):
            rows = [r for r in probes if r["complete"] and sample(r) and tag(r) == label]
            groups.append(dict(样本=period, 预筛类别=label,
                               **{k: v for k, v in count(rows).items() if "四季" not in k}))
    return dict(efficiency=variants, pairs=records, candidates=list(map(line, probes)), groups=groups)


def compute():
    rows, tables, decisions = accounts()
    tables.update(summarize(decisions))
    files = {name+".csv": table(data) for name, data in dict(performance=rows, **tables).items()}
    files["decisions.jsonl"] = "".join(engine.canonical(e)+"\n" for e in decisions).encode()
    hashes = {name: checksum(data) for name, data in files.items()}
    hashes[TRIALS.name] = checksum(TRIALS.read_bytes())
    files["hashes.json"] = (json.dumps(hashes, sort_keys=True, indent=2)+"\n").encode()
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    for name, data in compute().items():
        if args.verify:
            require((OUT/name).read_bytes() == data, f"复算差异 {name}")
        else:
            (OUT/name).write_bytes(data)
        print("复算一致" if args.verify else "已写入", name, checksum(data))
