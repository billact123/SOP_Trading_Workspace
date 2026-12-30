"""单一证券身份敏感性。仅在内存中从 DELL C 类股常规交易首日起重建行情。"""
import argparse
from copy import copy
import json
from statistics import fmean

from .s7_counterfactuals import FIRST, OUT, Replay, checksum, engine, require, subset
from .run_s7_attribution import measure, table
from .s7_selection import Panel, replay

DELL = "DELLUSDT"
REGULAR = "2018-12-28"
SOURCE = ("https://investors.delltechnologies.com/sec-filings/all-sec-filings/content/"
          "0001193125-18-360943/d673794d8k.htm")


def reset(panel):
    u = panel.stocks[DELL]
    bars = [r for r in u.bars if r["date"] >= REGULAR]
    require(bars[0]["date"] == REGULAR and len(bars) >= 210, "缺少常规首日或预热数据")
    revised = engine.cr.build_clean_us_sym(u.symbol, u.yahoo, u.cat, u.tags, bars)
    return Panel({**panel.data, DELL: revised})


def timing(run, at):
    eq = run["_eq"]
    return (eq[run["_dates"].index(at[1])] / eq[run["_dates"].index(at[0])] - 1) * 100


def marginal(book, panel, run):
    """重新产生的名单会改变以后各季的账户，不能从旧表中仅删除两行。"""
    alt = copy(book)
    alt.panel, alt.reference, alt.events = panel, run, run["events"]
    alt.plan = {e["effective"]: e for e in alt.events}
    require(alt.dates == run["_dates"], "交易日序列变化")
    rows = []
    for n, e in enumerate(alt.events):
        full = (1 << len(e["swaps"])) - 1
        before = run["_eq"][alt.idx[e["as_of"]]] if n else None
        end, end4 = alt.last(n+1), alt.last(n+4)
        for i, p in enumerate(e["swaps"]):
            mask = full ^ (1 << i)
            names = subset(e, mask, panel.sectors)
            require(names is not None, "撤销后超行业上限")
            without, _ = alt.simulate(n, mask, names, resume=True)
            rows.append(dict(生效日=e["effective"], 换出=p["out_yahoo"], 换入=p["in_yahoo"],
                             当季截至=alt.dates[end], 期初权益美元=before,
                             当季增量基点=(run["_eq"][end]-without["_eq"][end])*10000/before,
                             四季截至=alt.dates[end4], 满四季="是" if n+4 < len(alt.events) else "否",
                             四季增量基点=(run["_eq"][end4]-without["_eq"][end4])*10000/before))
    return rows


def compare():
    original = Replay()
    revised = reset(original.panel)
    available = revised.stocks[DELL].bars[209]["date"]
    result = dict(source=SOURCE, raw_start=original.panel.stocks[DELL].bars[0]["date"],
                  start=REGULAR, day210=available, scenarios={})
    for mode, start in (("strict", FIRST), ("conditional", FIRST), ("strict", "2017-01-01"),
                        ("conditional", "2017-01-01")):
        case = mode + "_" + start[:4]
        baseline = original.meta["cases"][case]
        alt = replay(revised, mode, start)
        events = alt["events"]
        require(not any(DELL in e["after"] for e in events if e["as_of"] < available),
                "证券历史不足仍被纳入")
        require(not any(s == DELL and date < available for date, s, *_ in alt["_entries"]),
                "证券历史不足仍然成交")
        stats = engine.describe(alt)
        fields = ("cagr_pct", "maxdd_pct", "final_equity", "trades", "swaps")
        result["scenarios"][case] = dict(
            original={k: baseline[k] for k in fields},
            corrected={**{k: stats[k] for k in fields[:-1]}, "swaps": sum(len(e["swaps"]) for e in events)},
            digest=stats["sha256"])
        if case == "strict_2000":
            require(stats["sha256"]["_eq"] == baseline["sha256"]["_eq"], "严格基准发生变化")
        if case == "conditional_2000":
            diffs = []
            for a, b in zip(original.events, events, strict=True):
                require(a["effective"] == b["effective"], "季度不一致")
                if a["after"] != b["after"]:
                    diffs.append(dict(day=b["effective"], removed=sorted(set(a["after"])-set(b["after"])),
                                      added=sorted(set(b["after"])-set(a["after"]))))
            result["membership_differences"] = diffs
            result["first_nav_difference"] = next(day for day, x, y in zip(
                alt["_dates"], alt["_eq"], original.reference["_eq"], strict=True) if x != y)
            at = ("2018-06-29", "2018-09-28")
            result["q3_2018"] = dict(original_pct=timing(original.reference, at),
                                     corrected_pct=timing(alt, at),
                                     new_pairs=[[s["out_yahoo"], s["in_yahoo"]] for e in events
                                                if e["as_of"] == at[0] for s in e["swaps"]])
            rows = marginal(original, revised, alt)
            for key in ("当季增量基点", "四季增量基点"):
                vals = sorted(r[key] for r in rows if key == "当季增量基点" or r["满四季"] == "是")
                result[key] = dict(**measure(vals), 去掉最高三对均值=fmean(vals[:-3]))
            csv = table(rows)
            result["pairs_sha256"] = checksum(csv)
        print(case, result["scenarios"][case]["corrected"], flush=True)
    return {"dell_pairs.csv": csv,
            "dell_check.json": (json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)+"\n").encode()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    for name, payload in compare().items():
        path = OUT / name
        if args.verify:
            require(path.read_bytes() == payload, "身份敏感性复算不一致")
        else:
            path.write_bytes(payload)
        print("复算一致" if args.verify else "已写入", path.name, checksum(payload))
