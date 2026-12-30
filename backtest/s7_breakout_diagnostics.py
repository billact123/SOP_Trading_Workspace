"""分开衡量固定交易的识别效果和完整账户重排后的实际成交变化。"""
import math
from statistics import fmean

import numpy as np

from .run_s7_attribution import ticker
from .s7_breakout_quality import FEATURES, GATES, fast, require


def yn(v):
    return "是" if v else "否"


def details(study, code, r, solo):
    m = study.m
    closes = {(t["start"], t["sym"]): t for t in r["_trade_log"]}
    entries = {}
    for day, sym, _, entry, amount, sig in r["_entries"]:
        cutoff, x, flags, passed = r["observed"][sig, sym]
        require(passed and m.index[sig]+1 == m.index[day] and cutoff < sig, "开仓时点异常")
        u = m.panel.stocks[sym]
        i = u.by_date[sig]
        stop = u.close[i]-2*u.atr14[i]
        risk = (entry-stop)*(amount/entry)
        t = closes.pop((day, sym), None)
        if t:
            length = m.index[t["end"]]-m.index[day]
            net = t["net"]/risk
            fail = fast(length, net)
            label = "快速失败" if fail else ("大赢家" if net >= 2 else "其他")
        else:
            length = net = None
            label = "未平仓"
        model = study.model(cutoff)
        key = day, ticker(sym)
        require(key not in entries and risk > 0, "重复或无风险的开仓")
        entries[key] = dict(代码=code, 训练截止=cutoff, 信号日=sig, 开仓日=day,
                            标的=key[1], 原两对独立开仓=yn(key in solo), 成交价=entry, 初始止损=stop,
                            初始风险美元=risk, 退出日=t["end"] if t else "", 持有间隔=length,
                            净损益美元=t["net"] if t else None, 净R=net, 分类=label,
                            **dict(zip(FEATURES, x, strict=True)), 训练笔数=model.n,
                            滚动分=model.score(x), 滚动阈值=model.threshold,
                            **{k: yn(v) for k, v in flags.items()})
    require(not closes, "遗漏平仓")
    return entries


def metrics(part):
    rows = [x for x in part if x["净R"] is not None]
    n = len(rows)
    fails = sum(x["分类"] == "快速失败" for x in rows)
    winners = sum(x["净R"] >= 2 for x in rows)
    return dict(总笔数=len(part), 平仓=n, 未平仓=len(part)-n, 快速失败=fails, 大赢家=winners,
                五R以上=sum(x["净R"] >= 5 for x in rows), 亏损=sum(x["净R"] < 0 for x in rows),
                快速失败率=100*fails/n if n else None, 大赢家率=100*winners/n if n else None,
                平均R=fmean(x["净R"] for x in rows) if n else None,
                合计R=math.fsum(x["净R"] for x in rows))


def by_period(rows):
    yield "全期", rows
    for key, near in (("早段", False), ("近段", True)):
        yield key, [x for x in rows if (x["开仓日"] >= "2017") == near]


def fixed_groups(study, base):
    for scope, rows in by_period(list(base.values())):
        for gate in GATES:
            for flag in ("通过", "拒绝", "未评分"):
                def bucket(t):
                    if gate == "WALK" and t["滚动分"] is None:
                        return "未评分"
                    return "通过" if t[gate] == "是" else "拒绝"
                part = [t for t in rows if bucket(t) == flag]
                if part:
                    yield dict(样本="两对固定交易", 时期=scope, 规则=gate, 分组=flag, **metrics(part))
        for score in range(4):
            part = [t for t in rows if sum(t[k] == "是" for k in GATES[:3]) == score]
            yield dict(样本="两对固定交易", 时期=scope, 规则="满足项数", 分组=score, **metrics(part))

    # 全母池统一在第63天估值，不将其与实际平仓混合。
    pool = [dict(开仓日=study.m.days[r.opened], 净R=r.r63, 分类="快速失败" if r.failure else "",
                 keep=r.x[2] >= .25) for r in study.rows
            if r.r63 is not None and study.m.days[r.opened] >= "2000"]
    for scope, rows in by_period(pool):
        for passed in (True, False):
            yield dict(样本="全池63日", 时期=scope, 规则="CLEAR", 分组="通过" if passed else "拒绝",
                       **metrics([t for t in rows if t["keep"] == passed]))


def interval(base, gate):
    """按开仓年整块重采样，同一次重复中保留两组同年交易。"""
    totals = np.zeros((27, 2, 4))
    for t in base.values():
        if t["净R"] is None or (gate == "WALK" and t["滚动分"] is None):
            continue
        year = int(t["开仓日"][:4])-2000
        totals[year, int(t[gate] == "是")] += [1, t["分类"] == "快速失败", t["净R"] >= 2, t["净R"]]
    def delta(counts):
        avg = counts[:, :, 1:]/counts[:, :, :1]
        return (avg[:, 1]-avg[:, 0])*np.array([100., 100., 1.])
    rng = np.random.default_rng(20261230)
    sample = totals[rng.integers(0, 27, size=(10000, 27))].sum(axis=1)
    require(sample[:, :, 0].min() > 0, "重采样空组")
    obs = delta(totals.sum(axis=0, keepdims=True))[0]
    lo, hi = np.quantile(delta(sample), [.025, .975], axis=0)
    return [dict(规则=gate, 指标=label, 通过减拒绝=float(obs[i]), 下界=float(lo[i]), 上界=float(hi[i]))
            for i, label in enumerate(("快速失败率差百分点", "大赢家率差百分点", "平均R差"))]


def comparisons(full, entries, solo, syms):
    base = entries["CAP2"]
    require(solo <= base.keys(), "无法匹配上一阶段独立开仓")
    for k, trades in entries.items():
        common = base.keys() & trades.keys()
        lost = base.keys()-common
        added = trades.keys()-common
        # 只在新账户也实际检查了相同信号且未放行时，称为直接拒绝。
        direct = set()
        for key in lost:
            sig = base[key]["信号日"], syms[key[1]]
            check = full[k]["observed"].get(sig)
            if check is not None and not check[-1]:
                direct.add(key)
        for key in common:
            a, b = base[key], trades[key]
            require(a["退出日"] == b["退出日"] and (a["净R"] is None or
                    abs(a["净R"]-b["净R"]) < 1e-8), "共同交易退出或单位风险有差异")
        row = dict(代码=k, **metrics(list(trades.values())), 共同=len(common), 消失=len(lost),
                   直接拒绝=len(direct), 连锁消失=len(lost)-len(direct), 新增=len(added),
                   留下原独立开仓=len(solo & common),
                   观察信号=len(full[k]["observed"]),
                   拦截信号=sum(not x[-1] for x in full[k]["observed"].values()))
        for name, group, source in (("消失", lost, base), ("直拒", direct, base),
                                    ("连锁", lost-direct, base), ("新增", added, trades)):
            stats = metrics([source[key] for key in sorted(group)])
            for field in ("快速失败", "大赢家", "五R以上", "合计R", "未平仓"):
                row[name+field] = stats[field]
        yield row


def diagnostics(study, full, pairs):
    solo = {(day, p["候选"]) for p in pairs if p["代码"] == "CAP2" and p["完整当季"] == "是"
            for day in p["独立开仓日"].split()}
    syms = {ticker(sym): sym for sym in study.m.panel.stocks}
    require(len(solo) == 18 and len(syms) == len(study.m.panel.stocks), "独立交易或代码映射异常")
    entries = {k: details(study, k, r, solo) for k, r in full.items()}
    base = entries["CAP2"]
    signed = []
    for code, r in full.items():
        for (day, sym), (cutoff, x, flags, passed) in r["observed"].items():
            fit = study.model(cutoff)
            signed.append(dict(代码=code, 信号日=day, 标的=ticker(sym), 季度截止=cutoff,
                               放行=yn(passed), **dict(zip(FEATURES, x, strict=True)),
                               滚动分=fit.score(x), 滚动阈值=fit.threshold))
    models = []
    for event in full["CAP2"]["events"]:
        d = event["as_of"]
        fit = study.model(d)
        rows = study.past(d, 2520, 63)
        models.append(dict(截止日=d, 训练笔数=fit.n,
                           最晚满期日=study.m.days[rows[-1].opened+63] if rows else "",
                           阈值=fit.threshold, 截距=fit.intercept,
                           **dict(zip(FEATURES, fit.coef or [None]*len(FEATURES), strict=True))))
    candidates = [dict(截止日=d, 候选=ticker(sym), 满十日次数=n, 快速失败=f, 排除=yn(skip))
                  for d, sym, n, f, skip in full["HISTORY"]["audit"]]
    diff, reentries = [], []
    for k, trades in entries.items():
        for key in sorted(base.keys() ^ trades.keys()):
            t = (base if key in base else trades)[key]
            sig = t["信号日"], syms[key[1]]
            check = full[k]["observed"].get(sig)
            reason = "新增" if key in trades else ("直接拒绝" if check and not check[-1] else "连锁消失")
            diff.append(dict(对比代码=k, 去留=reason, **t))
            if reason == "直接拒绝" and t["退出日"]:
                later = [trades[d, s] for d, s in sorted(trades.keys()-base.keys())
                         if s == key[1] and key[0] < d <= t["退出日"]]
                reentries.append(dict(对比代码=k, 原开仓日=key[0], 标的=key[1], 原退出日=t["退出日"],
                                      原分类=t["分类"], 原净R=t["净R"], 期间再入次数=len(later),
                                      再入日期=" ".join(x["开仓日"] for x in later),
                                      再入大赢家=sum(x["分类"] == "大赢家" for x in later),
                                      再入快速失败=sum(x["分类"] == "快速失败" for x in later),
                                      再入未平仓=sum(x["净R"] is None for x in later),
                                      再入已平仓合计R=metrics(later)["合计R"]))
    return dict(entries=[t for rows in entries.values() for t in rows.values()],
                comparisons=list(comparisons(full, entries, solo, syms)),
                groups=list(fixed_groups(study, base)), reentries=reentries,
                intervals=[i for k in GATES for i in interval(base, k)],
                signals=signed, models=models, candidates=candidates, changes=diff)
