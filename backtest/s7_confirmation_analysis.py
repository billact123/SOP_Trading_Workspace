"""将原两对账户中同股同日的成交和新账户复核。按原持有期和固定十日两个口径统计。"""
from collections import Counter, defaultdict
from statistics import fmean

from .run_s7_attribution import ticker
from .s7_breakout_diagnostics import metrics, yn
from .s7_breakout_quality import fast
from .s7_confirmation import threshold, require


def entries(r):
    obs = r["monitor"]
    m = obs.m
    closed = {(x["start"], x["sym"]): x for x in r["_trade_log"]}
    rows = []
    for d, sym, _, px, amt, sig in r["_entries"]:
        issue = obs.issued[sig, sym]
        order = issue.order
        risk = amt/px*(px-order.sl)
        require(m.index[d] == m.index[sig]+1 and risk > 0 and order.time == sig, "成交时点异常")
        u = m.panel.stocks[sym]
        i = u.by_date[sig]
        require(order.sl == u.close[i]-2*u.atr14[i] and order.atr == u.atr14[i], "使用了过期止损")
        trade = closed.pop((d, sym), None)
        label = "未平仓"
        days = net = None
        if trade:
            days = m.index[trade["end"]]-m.index[d]
            net = trade["net"]/risk
            label = "快速失败" if fast(days, net) else ("大赢家" if net >= 2 else "其他")
            require(trade["reason"] in ("SL_HIT", "SL_GAP") and days > 0, "退出异常")
        rows.append(dict(代码=obs.code, 标的=ticker(sym), 来源=issue.source, 原信号日=issue.origin,
                         原幅度ATR=issue.width, 挂单日=sig, 开仓日=d, 距原信号日=m.index[d]-m.index[issue.origin],
                         成交价=px, 初始止损=order.sl, 初始风险美元=risk, 买入额美元=amt,
                         退出日=trade["end"] if trade else "", 持有间隔=days,
                         退出方式=trade["reason"] if trade else "", 净损益美元=trade["net"] if trade else None,
                         净R=net, 分类=label))
    require(not closed, "平仓流水未匹配")
    return rows


def stats(rows):
    summary = metrics(rows)
    quick = sum(x["净R"] is not None and x["持有间隔"] <= 10 and x["净R"] < 0 for x in rows)
    return dict(**summary, 十日亏损止损=quick,
                十日亏损止损率=100*quick/summary["平仓"] if summary["平仓"] else None)


def watchlist(r):
    obs = r["monitor"]
    filled = {(sig, s): d for d, s, *_, sig in r["_entries"]}
    for (day, sym), w in obs.watches.items():
        triggered = w.status == "确认挂单"
        d = filled.get((w.end, sym)) if triggered else None
        yield dict(代码=obs.code, 标的=ticker(sym), 原信号日=day, 原幅度ATR=w.width,
                   原前高=w.level, 原信号最高价=w.high, 原止损=w.order.sl, 结束日=w.end, 状态=w.status,
                   观察天数=obs.m.index[w.end]-obs.m.index[day], 确认成交日=d or "",
                   确认结果=("已成交" if d else ("无次日" if w.end == r["_dates"][-1] else "未成交"))
                   if triggered else "")


def flow(code, book, records):
    r = book[code]
    obs = r["monitor"]
    kinds = Counter(w.status for w in obs.watches.values())
    action = [x for x in records if x["来源"] == "二次确认"]
    best = max((x for x in action if x["净R"] is not None), key=lambda x: x["净R"], default=None)
    return dict(代码=code, 观察到弱信号=len(obs.weak), 建档=len(obs.watches), 原止损取消=kinds["触及原止损"],
                强信号优先=kinds["强信号优先"], 到期=kinds["观察到期"], 中断=kinds["观察中断"],
                期末未满=kinds["期末未满"], 确认挂单=kinds["确认挂单"], **stats(action),
                信号至成交平均天数=fmean(x["距原信号日"] for x in action) if action else None,
                最大赢家=best["标的"] if best else "", 最大赢家开仓日=best["开仓日"] if best else "",
                最大净R=best["净R"] if best else None,
                去掉最大赢家合计R=stats([x for x in action if x is not best])["合计R"])


def index_by_symbol(entries):
    by = defaultdict(list)
    for x in entries:
        by[x["标的"]].append(x)
    return by


def link(m, src, by, code):
    start = src["开仓日"]
    cutoff = src["退出日"] or m.days[-1]
    rows = by[src["标的"]]
    hits = [t for t in rows if start <= t["开仓日"] <= cutoff]
    # 从原本应开仓之日（含）起固定十个开盘日，另看这些开仓各自的十日结果。
    window = [t for t in rows if 0 <= m.index[t["开仓日"]]-m.index[start] < 10]
    direct = [t for t in hits if t["来源"] == "二次确认" and t["原信号日"] == src["原信号日"]]
    earlier = any(t["开仓日"] < start <= (t["退出日"] or cutoff) for t in rows)
    require(len(direct) <= 1, "单次观察重复成交")
    def reaches(group, target):
        return any(t["净R"] is not None and t["净R"] >= target for t in group)
    return dict(代码=code, 标的=src["标的"], 原信号日=src["原信号日"], 原开仓日=start, 原退出日=src["退出日"],
                原幅度ATR=src["原幅度ATR"], 原分类=src["分类"], 原净R=src["净R"],
                此前已持有=int(earlier), 原日成交=int(any(t["开仓日"] == start for t in hits)),
                区间内开仓=len(hits), 区间内成交日=" ".join(x["开仓日"] for x in hits),
                区间内来源=" ".join(x["来源"] for x in hits),
                区间内净R=" ".join(f'{t["净R"]:.4f}' if t["净R"] is not None else "未平" for t in hits),
                区间内达两R=int(reaches(hits, 2)), 区间内达五R=int(reaches(hits, 5)),
                源自原信号确认=int(bool(direct)), 同源确认达两R=int(reaches(direct, 2)),
                同源确认达五R=int(reaches(direct, 5)),
                十日窗口开仓=int(bool(window)), 十日窗口再快亏=int(any(x["分类"] == "快速失败" for x in window)),
                十日窗口未决=int(any(x["净R"] is None and
                               m.index[m.days[-1]]-m.index[x["开仓日"]] < 10 for x in window)))


def matching(m, all_entries, solo):
    base = all_entries["CAP2"]
    indexed = {k: index_by_symbol(records) for k, records in all_entries.items()}
    details, summary = [], []
    for code, by in indexed.items():
        for th in (.25, .20):
            if code not in ("S7", "CAP2") and threshold(code) != th:
                continue
            skip = "CLEAR" if th == .25 else "LOW"
            joined = []
            for t in base:
                row = link(m, t, by, code)
                orig = link(m, t, indexed[skip], skip)
                joined.append(dict(阈值=th, **row, 直接跳过达两R=orig["区间内达两R"],
                                   直接跳过达五R=orig["区间内达五R"], 直接跳过再快亏=orig["十日窗口再快亏"],
                                   原独立机会=yn((t["开仓日"], t["标的"]) in solo)))
            details.extend(joined)
            for group, rows in (("全部", joined), ("弱突破", [x for x in joined if x["原幅度ATR"] < th])):
                closed = [x for x in rows if x["原净R"] is not None]
                winners = [x for x in closed if x["原净R"] >= 2]
                tail = [x for x in winners if x["原净R"] >= 5]
                fails = [x for x in closed if x["原分类"] == "快速失败"]
                summary.append(dict(代码=code, 阈值=th, 样本=group, 原开仓=len(rows), 其中已平仓=len(closed),
                    原日成交=sum(x["原日成交"] for x in rows),
                    保留原独立=sum(x["原日成交"] for x in rows if x["原独立机会"] == "是"),
                    原大赢家=len(winners), 保留大赢家=sum(x["区间内达两R"] for x in winners),
                    来自原信号确认=sum(x["同源确认达两R"] for x in winners),
                    较跳过追回=sum(x["区间内达两R"] and not x["直接跳过达两R"] for x in winners),
                    较跳过新丢=sum(x["直接跳过达两R"] and not x["区间内达两R"] for x in winners),
                    原五R=len(tail), 保留五R=sum(x["区间内达五R"] for x in tail),
                    原快速失败=len(fails), 十日内有开仓=sum(x["十日窗口开仓"] for x in fails),
                    十日内再快亏=sum(x["十日窗口再快亏"] for x in fails),
                    十日内未决=sum(x["十日窗口未决"] for x in fails)))
    return details, summary


def analyse(m, full, prior):
    all_entries = {k: entries(r) for k, r in full.items()}
    solo = {(r["开仓日"], r["标的"]) for r in prior
            if r["代码"] == "CAP2" and r["原两对独立开仓"] == "是"}
    require(len(solo) == 18, "前轮独立交易标记不一致")
    links, matched = matching(m, all_entries, solo)
    return dict(entries=[x for records in all_entries.values() for x in records],
                watches=[w for r in full.values() for w in watchlist(r)],
                flow=[flow(k, full, v) for k, v in all_entries.items()],
                links=links, matched=matched)
