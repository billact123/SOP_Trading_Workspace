"""第五阶段全账户回放。运行后用 --verify 重新计算并与归档逐字节比对。"""
import argparse
import csv
import json

from .run_s7_attribution import table, ticker
from .run_s7_opportunity import describe, without
from .s7_breakout_quality import ALL, OUT, Study, engine, require
from .s7_counterfactuals import checksum
from .s7_opportunity import OUT as PREVIOUS, Market, market, reset


def previous(name):
    raw = (PREVIOUS/name).read_bytes()
    manifest = json.loads((PREVIOUS/"hashes.json").read_bytes())
    # 追加窗口单独归档，校验值来自上轮 02_HANDOFF.md。
    manifest["cohorts.csv"] = "f148a3d37f390d4689e0680aa372078d219780455517f40633f711ac9916783e"
    require(checksum(raw) == manifest[name],
            f"第四阶段归档变动 {name}")
    return list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))


def summary(code, r, label, prior):
    row = describe(r, code, label, "TSLAUSDT" if label == "剔除头部股" else "")
    if code in ALL:
        row["方案"] = ALL[code]
    if code in ("CAP2", "S7", "STRICT"):
        old = prior[label, code, row["起点"]]
        for key in ("净值校验", "换股对数", "卫星开仓笔数", "平仓笔数", "熔断"):
            require(old[key] == ("" if row[key] is None else str(row[key])), f"对照漂移 {label} {code} {key}")
    return row


def differences(group):
    for r in group:
        for code in ("S7", "CAP2"):
            base = next((x for x in group if x["代码"] == code), None)
            for k, metric in (("年化", "年化百分比"), ("回撤", "最大回撤百分比")):
                r["相对"+code+k+"差百分点"] = r[metric]-base[metric] if base else None
    return group


def compute():
    prior = {(r["情景"], r["代码"], r["起点"]): r
             for f in ("performance.csv", "cohorts.csv") for r in previous(f)}
    raw = market(False)
    rows, cohorts = [], []
    rows += differences([summary(k, raw.run(k), "未修正原库", prior) for k in ("S7", "CAP2", "STRICT")])
    m = Market(reset(raw.panel))
    del raw
    study = Study(m)
    full = {k: study.run(k) for k in ALL}
    for k in ("S7", "CAP2"):
        control = m.run(k)
        for attr in ("_eq", "_dates", "_entries", "_members", "_trade_log", "events"):
            require(control[attr] == full[k][attr], f"信号适配前后有差异 {k} {attr}")
        entries = [dict(代码=k, 信号日=sig, 开仓日=d, 标的=ticker(sym), 成交价=px, 买入额美元=amt)
                   for d, sym, _, px, amt, sig in full[k]["_entries"]]
        require(table(entries) == table([t for t in previous("entries.csv") if t["代码"] == k]),
                f"归档逐笔成交不一致 {k}")
    rows += differences([summary(k, r, "全期", prior) for k, r in full.items()]
                        + [summary("STRICT", m.run("STRICT"), "全期", prior)])
    print("全期基准与原引擎逐日逐笔一致，第四阶段净值校验和及开仓一致", flush=True)
    for label, kw in (("早段", {"end": "2016-12-31"}), ("近段", {"start": "2017-01-01"}),
                      ("滑点10基点", {"slip_side": .001}), ("剔除头部股", {})):
        active = study if kw else Study(without(m, "TSLAUSDT"))
        group = []
        for k in ALL:
            r = active.run(k, **kw)
            if not kw:
                require(not any("TSLAUSDT" in e["after"] for e in r["events"])
                        and not any(t.sym == "TSLAUSDT" for t in active.rows), "剔除失效")
            group.append(summary(k, r, label, prior))
        rows += differences(group)
        print(label, "双基准一致", flush=True)

    for year in range(2000, 2022):
        cohorts += differences([summary(k, study.run(k, f"{year}-01-01", f"{year+4}-12-31"),
                                        "五年", prior) for k in ALL])
    print("22个重启窗口双基准一致", flush=True)
    coins, _ = engine.crypto_accounts(engine.ref.load_crypto_bundle())
    for term, start in engine.TERMS.items():
        group = []
        for k in ALL:
            leg = study.run(k, start, engine.END)
            r = engine.joint(leg, coins[term][1], start)
            group.append(summary(k, r, "联合"+start[:4], prior))
        rows += differences(group)
        print(start, "联合账户双基准一致", flush=True)

    from .s7_breakout_diagnostics import diagnostics
    tables = diagnostics(study, full, previous("pairs.csv"))
    tables["placebo"] = []
    for seed in range(128):
        run = study.run("CAP2", placebo=seed)
        obs = run["observed"]
        stats = describe(run, "CAP2", "随机拒绝五分之一")
        tables["placebo"].append(dict(种子=seed, 信号数=len(obs), 拦截数=sum(not t[-1] for t in obs.values()),
                                     **stats))
    print("128个随机过滤账户完成", flush=True)
    tables.update(performance=rows, cohorts=cohorts)
    tables["daily"] = [dict(代码=k, 交易日=d, 净值美元=v) for k, r in full.items()
                       for d, v in zip(r["_dates"], r["_eq"], strict=True)]
    files = {name+".csv": table(data) for name, data in tables.items()}
    files["decisions.jsonl"] = "".join(engine.canonical(dict(method=k, **e))+"\n"
                                       for k, r in full.items() for e in r["events"]).encode()
    manifest = {name: checksum(data) for name, data in files.items()}
    files["hashes.json"] = (json.dumps(manifest, sort_keys=True, indent=2)+"\n").encode()
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = compute()
    for name, data in result.items():
        if args.verify:
            require((OUT/name).read_bytes() == data, f"复算差异 {name}")
        else:
            (OUT/name).write_bytes(data)
    print(len(result), "个文件复算一致" if args.verify else "个文件已写入", checksum(result["hashes.json"]))
