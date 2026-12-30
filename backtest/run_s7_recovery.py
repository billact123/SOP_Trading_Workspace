"""S7 第七阶段主回放与逐一撤销。独立归档，--verify 完整重算。"""
import argparse
import csv
import json

from .run_s7_attribution import table, ticker
from .run_s7_opportunity import describe, without
from .s7_confirmation_analysis import entries, stats
from .s7_counterfactuals import checksum
from .s7_opportunity import market
from .s7_recovery import CONTROLS, NAMES, OUT, engine, parent, prev, require, run

PRIOR = "044df80b0feb0d2530d8c2059151cfe06c5f193b249cda4e98812c84be928cc1"


def previous(name):
    manifest = (prev.OUT/"hashes.json").read_bytes()
    raw = (prev.OUT/name).read_bytes()
    require(checksum(manifest) == PRIOR and checksum(raw) == json.loads(manifest)[name],
            f"第六阶段文件漂移 {name}")
    return list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))


def group(book, label, prior):
    out = {}
    for k, r in book.items():
        v = describe(r, k, label, "TSLAUSDT" if label == "剔除头部股" else "")
        v["方案"] = NAMES[k]
        if k in CONTROLS:
            old = prior[label, k, v["起点"]]
            for key in ("净值校验", "卫星开仓笔数", "平仓笔数", "换股对数", "熔断"):
                require(old[key] == ("" if v[key] is None else str(v[key])), f"未复现 {label} {k} {key}")
        leg = "_entries" in r
        rows = entries(r) if leg else []
        extra = [t for t in rows if t["来源"] == "复核后补买"]
        extra_stats = stats(extra)
        retries = getattr(r.get("monitor"), "retries", {})
        out[k] = dict(**v, **(stats(rows) if leg else dict.fromkeys(stats([]))),
                      复核未过=len(retries) if leg and k not in CONTROLS else None,
                      补买挂单=sum(t.result == "补买挂单" for t in retries.values()) if leg else None,
                      补买成交=len(extra) if leg else None, 补买标的=" ".join(t["标的"] for t in extra),
                      补买快亏=extra_stats["快速失败"] if leg else None,
                      补买大赢家=extra_stats["大赢家"] if leg else None,
                      补买已平合计R=extra_stats["合计R"] if leg else None)
    for k, v in out.items():
        suffix = "20" if k.endswith("20") else "25"
        base = parent(k) if k not in CONTROLS else "DELAY"+suffix
        v["首关对照"] = base
        for title, ref in (("S7", "S7"), ("两对", "CAP2"), ("首关", base),
                           ("次日", "DELAY"+suffix), ("回踩", "TEST"+suffix)):
            v["较"+title+"年化差百分点"] = v["年化百分比"]-out[ref]["年化百分比"]
            v["较"+title+"回撤差百分点"] = v["最大回撤百分比"]-out[ref]["最大回撤百分比"]
    return list(out.values())


def remove_one(m, code, ref, key):
    """仅取消一次次日失败后的续看。按原路径的退场和后续机会重建整个账户。"""
    day, sym = key
    alt = run(m, code, omit=key)
    issue = ref["monitor"].retries[key].end
    j = ref["_dates"].index(issue)
    require(alt["_eq"][:j+1] == ref["_eq"][:j+1], "撤销影响了挂单前净值")
    h = min(j+63, len(ref["_dates"])-1)
    def positions(r):
        return {(d, ticker(s)) for d, s, *_ in r["_entries"]}
    def names(events):
        return " ".join(d+"/"+s for d, s in sorted(events))
    a, b = positions(ref), positions(alt)
    base, other = engine.describe(ref), engine.describe(alt)
    return dict(代码=code, 原信号日=day, 标的=ticker(sym), 补买挂单日=issue,
                截至=ref["_dates"][h], 满63日=int(h == j+63),
                六十三日增量基点=(ref["_eq"][h]-alt["_eq"][h])/ref["_eq"][j]*10000,
                新增开仓=names(a-b), 失去开仓=names(b-a), 期末权益差美元=ref["_eq"][-1]-alt["_eq"][-1],
                撤销后年化=other["cagr_pct"], 撤销后回撤=other["maxdd_pct"],
                年化贡献百分点=base["cagr_pct"]-other["cagr_pct"],
                回撤变化百分点=base["maxdd_pct"]-other["maxdd_pct"], 撤销后校验=other["sha256"]["_eq"])


def compute():
    prior = {(r["情景"], r["代码"], r["起点"]): r for f in ("performance.csv", "cohorts.csv")
             for r in previous(f)}
    m = market()
    full = {k: run(m, k) for k in NAMES}
    rows = group(full, "全期", prior)
    trades = {k: entries(r) for k, r in full.items()}
    old = previous("entries.csv")
    for k in CONTROLS:
        require(table(trades[k]) == table([t for t in old if t["代码"] == k]), f"上轮成交变化 {k}")
    for k in ("S7", "CAP2"):
        ref = m.run(k)
        for field in ("_dates", "_eq", "_members", "_entries", "_trade_log", "events"):
            require(ref[field] == full[k][field], "冻结引擎不一致")
    print("八条全期对照净值、逐笔成交与原引擎双基准通过", flush=True)
    changes = [remove_one(m, k, r, key) for k, r in full.items() if k not in CONTROLS
               for key, v in r["monitor"].retries.items() if v.result == "补买挂单"]
    print("逐一撤销补买挂单", len(changes), flush=True)
    for label, kw in (("早段", {"end": "2016-12-31"}), ("近段", {"start": "2017-01-01"}),
                      ("滑点10基点", {"slip_side": .001}), ("剔除头部股", {})):
        test = without(m, "TSLAUSDT") if not kw else m
        book = {k: run(test, k, **kw) for k in NAMES}
        if not kw:
            require(not any("TSLAUSDT" in e["after"] for r in book.values() for e in r["events"]), "剔除异常")
        rows.extend(group(book, label, prior))
        print(label, "八条对照一致", flush=True)
    cohorts = []
    for year in range(2000, 2022):
        book = {k: run(m, k, f"{year}-01-01", f"{year+4}-12-31") for k in NAMES}
        require(all(len(r["events"]) == 20 for r in book.values()), "窗口不完整")
        cohorts.extend(group(book, "五年", prior))
    print("22个窗口八条对照一致", flush=True)
    coins, _ = engine.crypto_accounts(engine.ref.load_crypto_bundle())
    for term, start in engine.TERMS.items():
        book = {k: engine.joint(run(m, k, start, engine.END), coins[term][1], start) for k in NAMES}
        rows.extend(group(book, "联合"+start[:4], prior))
        print(start, "联合八条对照一致", flush=True)
    tables = dict(performance=rows, cohorts=cohorts, attribution=changes,
                  entries=[x for records in trades.values() for x in records],
                  daily=[dict(代码=k, 交易日=d, 净值美元=v) for k, r in full.items()
                         for d, v in zip(r["_dates"], r["_eq"], strict=True)])
    files = {n+".csv": table(v) for n, v in tables.items()}
    files["decisions.jsonl"] = "".join(engine.canonical(dict(method=k, **e))+"\n"
                                       for k, r in full.items() for e in r["events"]).encode()
    return files


def archive(files, name, verify):
    hashes = {n: checksum(raw) for n, raw in files.items()}
    files[name] = (json.dumps(hashes, sort_keys=True, indent=2)+"\n").encode()
    for path, content in files.items():
        if verify:
            require((OUT/path).read_bytes() == content, f"复算差异 {path}")
        else:
            (OUT/path).write_bytes(content)
    print(len(files), "个文件复算一致" if verify else "个文件已写入", checksum(files[name]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    archive(compute(), "hashes.json", args.verify)
