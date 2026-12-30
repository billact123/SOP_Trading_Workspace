"""汇总逐对撤销的账户差异，另把严格到条件路径的差额逐季分摊。"""
import argparse
import csv
from io import StringIO
from itertools import permutations
import json
from math import fsum, isclose
from statistics import fmean, median

from .s7_counterfactuals import CASES, OUT, archive, checksum, require, subset

LAUNCH = "2026-06-01"  # 英文公告。中文页面日期为 5 月 28 日，两个日期之间无复核。
EPS = 1e-8


def ticker(sym):
    return sym.removesuffix("USDT").rstrip("_").replace("-", ".")


def evidence(events):
    # 本次历史取证的范围与来源见 03_FINDINGS.md。异日线索不参与筛选。
    rows = []
    for event in events[1:]:
        pairs = {p["in_symbol"]: p for p in event["swaps"]}
        require(set(pairs) <= set(event["pending"]), "换入不在待审名单")
        pre = event["as_of"] < LAUNCH
        for sym in event["pending"]:
            pair = pairs.get(sym)
            if pair:
                require(pair["in_binance_vol_24h_m"] is None and pair["in_binance_spread_pct"] is None,
                        "基准已含场内值，须重新取证")
            notes = []
            if not pre:
                if ticker(sym) == "MSFT":
                    notes.append("英文首发介绍点名，不能证明当日状态")
                if ticker(sym) in {"PANW", "SHOP"}:
                    notes.append("12月14日换入已核验，晚于决策")
                if ticker(sym) in {"MSFT", "META", "ARM", "DELL"}:
                    notes.append("12月14日在池，晚于决策")
            rows.append(dict(截止日=event["as_of"], 生效日=event["effective"], 代码=ticker(sym),
                             内部代码=sym, 拟换出=pair["out_yahoo"] if pair else "",
                             证据分类="公开推出前" if pre else "推出后缺同日记录",
                             当时可买卖=None, 场内24小时美元成交额=None, 买卖点差百分比=None,
                             三项同时核实="否", 异日线索=" / ".join(notes)))
    return rows


def allocations(cases, n):
    """在每一步都合规的排列上均匀平均边际，保留最小与最大值。"""
    deltas = [[] for _ in range(n)]
    for order in permutations(range(n)):
        before = 0
        edges = []
        for i in order:
            after = before | (1 << i)
            if after not in cases:
                break
            edges.append((i, before, after))
            before = after
        else:
            for i, a, b in edges:
                deltas[i].append({k: cases[b][k] - cases[a][k] for k in ("nav", "final", "cagr")})
    require(all(deltas), "没有可行排列")
    result = []
    for samples in deltas:
        item = dict(orders=len(samples))
        for key in ("nav", "final", "cagr"):
            values = [r[key] for r in samples]
            item.update({key: fmean(values), key+"_low": min(values), key+"_high": max(values)})
        result.append(item)
    for key in ("nav", "final", "cagr"):
        require(isclose(fsum(i[key] for i in result), cases[(1 << n)-1][key] - cases[0][key],
                        rel_tol=0, abs_tol=1e-7), f"季度分摊不闭合 {key}")
    return result


def contrast(ref, alt, pair, key, window, delta, prior):
    """同一股票同日成交匹配，按原方向保留带符号的交易净损益。"""
    def indexed(rows):
        result = {(t["day"], t["sym"], t["engine"], t["signal"]): t for t in rows}
        require(len(result) == len(rows), "重复成交")
        return result

    left, right = indexed(ref), indexed(alt)
    items = []
    for k in sorted(left.keys() | right.keys()):
        t, u = left.get(k), right.get(k)
        if t == u:
            continue
        row = t or u
        kind = ("共同交易变化" if t and u else
                "换入股新增" if t and t["sym"] == pair["in_symbol"] else
                "换出股错过" if u and u["sym"] == pair["out_symbol"] else
                "其他新增" if t else "其他挤出")
        net = (t["pnl"] if t else 0.) - (u["pnl"] if u else 0.)
        items.append(dict(编号=key, 窗口=window, 类型=kind, 代码=ticker(row["sym"]),
                          信号日=row["signal"], 开仓日=row["day"], 开仓价=row["price"],
                          换股开仓额=t["amount"] if t else None, 撤销开仓额=u["amount"] if u else None,
                          换股结算日=t["mark"] if t else "", 撤销结算日=u["mark"] if u else "",
                          换股结算价=t["px"] if t else None, 撤销结算价=u["px"] if u else None,
                          换股状态=t["reason"] if t else "", 撤销状态=u["reason"] if u else "",
                          换股净损益=t["pnl"] if t else None, 撤销净损益=u["pnl"] if u else None,
                          净差美元=net, 净差基点=net*10000/prior))
    def total(*kinds):
        return fsum(r["净差基点"] for r in items if r["类型"] in kinds)
    def count(kind):
        return sum(r["类型"] == kind for r in items)
    satellite = fsum(r["净差基点"] for r in items)
    residual = delta*10000/prior - satellite
    return dict(换入股新增笔数=count("换入股新增"), 换出股错过笔数=count("换出股错过"),
                其他新增笔数=count("其他新增"), 其他挤出笔数=count("其他挤出"),
                共同变化笔数=count("共同交易变化"),
                换入股贡献基点=total("换入股新增"), 放弃原股贡献基点=total("换出股错过"),
                其他交易贡献基点=total("其他新增", "其他挤出", "共同交易变化"),
                底仓及现金残差基点=residual), items


def measure(values):
    if not values:
        return dict(对数=0)
    return dict(对数=len(values), 正=sum(v > EPS for v in values), 负=sum(v < -EPS for v in values),
                零=sum(abs(v) <= EPS for v in values), 均值=fmean(values), 中位数=median(values),
                最低=min(values), 最高=max(values))


def groups(rows):
    filters = {
        "全部": lambda p: True, "红牌": lambda p: p["原股标记"] == "红牌",
        "黄牌": lambda p: p["原股标记"] == "黄牌", "前20": lambda p: p["换入排名"] <= 20,
        "递补": lambda p: p["换入排名"] > 20, "2000至2016": lambda p: p["生效日"] < "2017",
        "2017起": lambda p: p["生效日"] >= "2017", "公开推出后": lambda p: p["生效日"] >= LAUNCH}
    result = {}
    for name, matches in filters.items():
        subset_rows = [p for p in rows if matches(p)]
        result[name] = dict(
            当季基点=measure([p["当季增量基点"] for p in subset_rows]),
            满四季基点=measure([p["四季增量基点"] for p in subset_rows if p["满四季"] == "是"]),
            有换入成交=sum(bool(p["换入股新增笔数"]) for p in subset_rows),
            有原股成交=sum(bool(p["换出股错过笔数"]) for p in subset_rows),
            分摊年化百分点=fsum(p["全期年化分摊百分点"] for p in subset_rows))
    return result


def analyse(records, meta, events):
    by_date = {r["effective"]: r for r in records}
    require(list(by_date) == [e["effective"] for e in events if e["swaps"]]
            and len(records) == len(by_date), "有换股季度缺失或重复")
    pairs, details, quarters = [], [], []
    start, finish = [meta["cases"][m + "_2000"] for m in ("strict", "conditional")]
    last = start["final_equity"]
    for j, e in enumerate(events[1:], 1):
        day, n = e["effective"], len(e["swaps"])
        if not n:
            quarters.append(dict(生效日=day, 对数=0, 当季整体增量基点=0,
                                 全期年化分摊百分点=0, 终值分摊美元=0, 可行顺序数=1))
            continue
        r = by_date[day]
        cases = {int(k): v for k, v in r["scenarios"].items()}
        full = (1 << n) - 1
        require(set(cases) == {m for m in range(full+1) if subset(e, m, meta["sectors"]) is not None},
                "子集枚举异常")
        yes, no = cases[full], cases[0]
        require(last == no["final"], f"冻结终值不连续 {day}")
        last = yes["final"]
        alloc = allocations(cases, n)
        prior = r["prior"]
        bp = 10000 / prior
        complete = j + 4 < len(events)
        quarters.append(dict(生效日=day, 对数=n, 当季整体增量基点=(yes["nav"]-no["nav"])*bp,
                             全期年化分摊百分点=yes["cagr"]-no["cagr"],
                             终值分摊美元=last-no["final"], 可行顺序数=alloc[0]["orders"]))
        for i, (p, a) in enumerate(zip(e["swaps"], alloc, strict=True)):
            key = f"{day}-{i+1}"
            other = cases[full ^ (1 << i)]
            diff = yes["nav"] - other["nav"]
            diff4 = r["ref4"] - other["nav4"]
            q, trades = contrast(yes["fills"], other["fills"], p, key, "当季", diff, prior)
            year, more = contrast(r["reference_fills4"], other["fills4"], p, key,
                                  "四季" if complete else "不足四季", diff4, prior)
            details.extend(trades + more)
            alert = ""
            if day < "2018-12-28" and p["in_yahoo"] == "DELL":
                alert = "早于C类股常规交易首日，见独立对照"
            if e["as_of"] < "2019-10-28" and p["out_yahoo"] == "DELL":
                alert = "承接上期旧证券历史，见独立对照"
            pairs.append(dict(
                编号=key, 截止日=e["as_of"], 生效日=day, 换出=p["out_yahoo"], 换入=p["in_yahoo"],
                原股标记={"🔴 建议淘汰": "红牌", "🟡 黄牌观察": "黄牌"}[p["out_verdict"]],
                换出排名=p["out_rank"], 换入排名=p["in_rank"],
                换出行业=p["out_sector"], 换入行业=p["in_sector"],
                场内证据="公开推出前" if day < LAUNCH else "推出后缺同日记录", 证券历史提示=alert,
                期初权益美元=prior, 当季截至=r["end"], 当季完整="是" if j+1 < len(events) else "否",
                当季换股权益=yes["nav"], 当季撤销权益=other["nav"], 当季增量美元=diff,
                当季增量基点=diff*bp, **q, 四季截至=r["end4"], 满四季="是" if complete else "否",
                后续复选次数=len(other["reviews"]), 四季换股权益=r["ref4"], 四季撤销权益=other["nav4"],
                四季增量美元=diff4, 四季增量基点=diff4*bp, **{"四季"+k: v for k, v in year.items()},
                可行顺序数=a["orders"], 当季分摊基点=a["nav"]*bp, 终值分摊美元=a["final"],
                全期年化分摊百分点=a["cagr"], 年化最小分摊=a["cagr_low"], 年化最大分摊=a["cagr_high"]))
    require(last == finish["final_equity"] and len(pairs) == finish["swaps"], "路径端点异常")
    for key, metric in (("终值分摊美元", "final_equity"), ("全期年化分摊百分点", "cagr_pct")):
        require(abs(fsum(p[key] for p in pairs) - (finish[metric]-start[metric])) < 1e-7,
                "全期分摊不闭合")
    return pairs, details, quarters


def table(rows):
    stream = StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows({k: round(v, 9) if isinstance(v, float) else v for k, v in r.items()} for r in rows)
    return stream.getvalue().encode("utf-8-sig")


def compute():
    meta, events = archive()
    raw = CASES.read_bytes()
    records = list(map(json.loads, raw.splitlines()))
    venue = evidence(events)
    pairs, details, quarters = analyse(records, meta, events)
    four = [p for p in pairs if p["满四季"] == "是"]
    post = [r for r in records if r["effective"] >= LAUNCH]
    post_check = []
    for r in post:
        cases = r["scenarios"]
        values = [(item["nav"]-cases["0"]["nav"])*10000/r["prior"] for item in cases.values()]
        post_check.append(dict(生效日=r["effective"], 上季权益=r["prior"], 当季末=r["end"],
                               全不换=cases["0"]["nav"], 全换=cases[str(len(cases)-1)]["nav"],
                               原配对子集基点=measure(values)))
    outputs = {k+".csv": table(rows) for k, rows in (
        ("pairs", pairs), ("trades", details), ("quarters", quarters), ("evidence", venue))}
    report = dict(基准=meta["as_of"], 反事实校验=checksum(raw),
                  输出校验={k: checksum(v) for k, v in outputs.items()},
                  复核季数=len(quarters), 换股季数=len(records), 子集数=sum(len(r["scenarios"]) for r in records),
                  不合规子集=sum(len(r["skipped"]) for r in records),
                  待核验=len(venue), 推出后待核验=sum(r["截止日"] >= LAUNCH for r in venue),
                  三项同时核实=sum(r["三项同时核实"] == "是" for r in venue),
                  当季去掉最高三对均值基点=fmean(sorted(p["当季增量基点"] for p in pairs)[:-3]),
                  满四季去掉最高三对均值基点=fmean(sorted(p["四季增量基点"] for p in four)[:-3]),
                  当季无差异四季有差异=sum(abs(p["当季增量基点"]) <= EPS < abs(p["四季增量基点"]) for p in four),
                  依排列正负翻转=sum(p["年化最小分摊"] < -EPS and p["年化最大分摊"] > EPS for p in pairs),
                  触发熔断的冻结子集=sum(c["trips"] for r in records for c in r["scenarios"].values()),
                  推出后各季=post_check, 六月底后不再换股终值=post[0]["scenarios"]["0"]["final"],
                  终值差美元=fsum(p["终值分摊美元"] for p in pairs),
                  各季全换相对不换基点=measure([q["当季整体增量基点"] for q in quarters if q["对数"]]),
                  分组=groups(pairs))
    outputs["summary.json"] = (json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2)+"\n").encode()
    return outputs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    for filename, data in compute().items():
        if args.verify:
            require((OUT/filename).read_bytes() == data, f"复算差异 {filename}")
        else:
            (OUT/filename).write_bytes(data)
        print("复算一致" if args.verify else "已写入", filename, checksum(data))
