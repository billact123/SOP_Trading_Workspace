"""事后诊断。固定方案，独立重启五年账户并在同一复核日比较候选。"""
import argparse
from collections import defaultdict
import json
from statistics import fmean

from .run_s7_opportunity import (EPS, NAMES, OUT, TRIALS, checksum, describe, market,
                                  require, table)


def cohorts(m):
    rows = []
    for year in range(2000, 2022):
        for name in NAMES:
            r = m.run(name, start=f"{year}-01-01", end=f"{year+4}-12-31")
            entry = describe(r, name, "五年")
            if name == "S7":
                ref = entry
                seed = r["events"][0]["after"]
            require(len(r["events"]) == 20 and r["events"][0]["after"] == seed, "五年起始池不同")
            rows.append(dict(**entry, 年化差百分点=entry["年化百分比"]-ref["年化百分比"],
                             回撤差百分点=entry["最大回撤百分比"]-ref["最大回撤百分比"],
                             换股对数差=entry["换股对数"]-ref["换股对数"]))
    return rows


def within_quarter(trials, active_only, by_rank):
    """先在相同时间和排名组内做差，再将当季可比的组等权合并。"""
    groups = defaultdict(lambda: ([], []))
    for r in trials:
        if r["method"] != "PROBE" or not r["complete"] or not r["testable"]:
            continue
        if active_only and not r["recent"]:
            continue
        flag = int(r["solo" if active_only else "recent"] > 0)
        groups[r["start"], by_rank and r["rank"] <= 20][flag].append(r)
    measures = {"有成交": lambda r: bool(r["bought"]), "有独立开仓": lambda r: bool(r["independent"]),
                "独立且增益": lambda r: bool(r["independent"]) and r["bp"] > EPS}
    by_day = defaultdict(list)
    for (date, _), (a, b) in groups.items():
        if a and b:
            def rates(f):
                return 100*(fmean(map(f, b))-fmean(map(f, a)))
            by_day[date].append({k: rates(f) for k, f in measures.items()})
    for date, cells in sorted(by_day.items()):
        yield dict(比较="有错开减全部重叠" if active_only else "有突破减无突破",
                   匹配="同季同排名组" if by_rank else "同季", 生效日=date, 可比组数=len(cells),
                   **{k+"差百分点": fmean(c[k] for c in cells) for k in measures})


def compute():
    trials = list(map(json.loads, TRIALS.read_bytes().splitlines()))
    paired = [row for active in (False, True) for rank in (False, True)
              for row in within_quarter(trials, active, rank)]
    return {"paired.csv": table(paired), "cohorts.csv": table(cohorts(market()))}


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
