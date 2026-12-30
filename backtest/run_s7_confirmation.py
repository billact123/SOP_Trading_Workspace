"""第六阶段。重跑四条旧基准、二次确认、压力、独立五年和联合账户。"""
import argparse
import csv
import json

from .run_s7_attribution import table
from .run_s7_opportunity import describe, without
from .s7_breakout_quality import OUT as PREV
from .s7_confirmation import CONTROLS, NAMES, OUT, engine, require, run, threshold
from .s7_confirmation_analysis import analyse, entries, stats
from .s7_counterfactuals import checksum
from .s7_opportunity import market

PRIOR = "4cd56547c3ea4df49482cba18a75fcdf7d832614ee14503756bac9e66de4de7f"


def read_previous(name):
    manifest = (PREV/"hashes.json").read_bytes()
    raw = (PREV/name).read_bytes()
    require(checksum(manifest) == PRIOR and checksum(raw) == json.loads(manifest)[name],
            f"上轮归档变化 {name}")
    return list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))


def check_trades(full, prior):
    for code in CONTROLS:
        before = [x for x in prior if x["代码"] == code]
        now = entries(full[code])
        require(len(before) == len(now), "开仓总数不同")
        for t, old in zip(now, before, strict=True):
            for k in ("标的", "开仓日", "退出日", "分类", "成交价", "净R", "初始风险美元", "净损益美元"):
                value = t[k]
                if isinstance(value, float):
                    require(abs(value-float(old[k])) < 1e-8, f"交易金额变化 {code} {k}")
                else:
                    require(("" if value is None else value) == old[k], f"交易日期变化 {code} {k}")
            require(t["挂单日"] == old["信号日"], "信号日期变化")


def describe_group(book, label, prior):
    out = {}
    for code, r in book.items():
        info = describe(r, code, label, "TSLAUSDT" if label == "剔除头部股" else "")
        info["方案"] = NAMES[code]
        if code in CONTROLS:
            old = prior[label, code, info["起点"]]
            for k in ("净值校验", "换股对数", "卫星开仓笔数", "平仓笔数", "熔断"):
                require(old[k] == ("" if info[k] is None else str(info[k])), f"{label} {code} {k} 对照漂移")
        signed = stats(entries(r)) if "_entries" in r else dict.fromkeys(stats([]))
        out[code] = dict(**info, **signed)
    for code, info in out.items():
        skip = "LOW" if threshold(code) == .20 else "CLEAR"
        for name, base in (("S7", "S7"), ("两对", "CAP2"), ("跳过", skip)):
            info["较"+name+"年化差百分点"] = info["年化百分比"]-out[base]["年化百分比"]
            info["较"+name+"回撤差百分点"] = info["最大回撤百分比"]-out[base]["最大回撤百分比"]
    return list(out.values())


def compute():
    prior = {(x["情景"], x["代码"], x["起点"]): x for f in ("performance.csv", "cohorts.csv")
             for x in read_previous(f)}
    trades = read_previous("entries.csv")
    m = market()
    full = {k: run(m, k) for k in NAMES}
    check_trades(full, trades)
    for k in ("CAP2", "S7"):
        reference = m.run(k)
        for field in ("_eq", "_dates", "_entries", "_trade_log", "_members", "events"):
            require(full[k][field] == reference[field], f"原引擎变化 {k} {field}")
    rows = describe_group(full, "全期", prior)
    tables = analyse(m, full, trades)
    print("全期四对照净值与逐笔成交一致，原引擎双基准一致", flush=True)
    for label, kw in (("早段", {"end": "2016-12-31"}), ("近段", {"start": "2017-01-01"}),
                      ("滑点10基点", {"slip_side": .001}), ("剔除头部股", {})):
        test = without(m, "TSLAUSDT") if label == "剔除头部股" else m
        book = {k: run(test, k, **kw) for k in NAMES}
        if test is not m:
            require(not any("TSLAUSDT" in e["after"] for r in book.values() for e in r["events"]),
                    "剔除未生效")
        rows.extend(describe_group(book, label, prior))
        print(label, "四对照一致", flush=True)
    cohorts = []
    for year in range(2000, 2022):
        book = {k: run(m, k, f"{year}-01-01", f"{year+4}-12-31") for k in NAMES}
        require(all(len(r["events"]) == 20 for r in book.values()), "非完整窗口")
        cohorts.extend(describe_group(book, "五年", prior))
    print("22个五年窗口四对照一致", flush=True)
    coins, _ = engine.crypto_accounts(engine.ref.load_crypto_bundle())
    for term, start in engine.TERMS.items():
        joint = {k: engine.joint(run(m, k, start, engine.END), coins[term][1], start) for k in NAMES}
        rows.extend(describe_group(joint, "联合"+start[:4], prior))
        print(start, "联合账户四对照一致", flush=True)
    tables.update(performance=rows, cohorts=cohorts)
    tables["daily"] = [dict(代码=k, 交易日=d, 净值美元=v) for k, r in full.items()
                       for d, v in zip(r["_dates"], r["_eq"], strict=True)]
    files = {k+".csv": table(v) for k, v in tables.items()}
    files["decisions.jsonl"] = "".join(engine.canonical(dict(method=k, **e))+"\n"
                                       for k, r in full.items() for e in r["events"]).encode()
    hashes = {name: checksum(data) for name, data in files.items()}
    files["hashes.json"] = (json.dumps(hashes, sort_keys=True, indent=2)+"\n").encode()
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    results = compute()
    for name, content in results.items():
        if args.verify:
            require((OUT/name).read_bytes() == content, f"复算差异 {name}")
        else:
            (OUT/name).write_bytes(content)
    print(len(results), "个文件复算一致" if args.verify else "个文件已写入", checksum(results["hashes.json"]))
