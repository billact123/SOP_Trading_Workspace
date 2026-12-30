"""逐笔检查复核失败与补买，独立模拟宽母池中的同类信号。"""
import argparse
from collections import Counter, defaultdict
import math
from statistics import fmean

from .run_s7_attribution import table, ticker
from .run_s7_recovery import archive, previous
from .s7_breakout_quality import fast
from .s7_confirmation_analysis import entries, index_by_symbol, link
from .s7_opportunity import market
from .s7_recovery import (CONTROLS, CUTOFF, FIRST, Hybrid, NAMES, engine, parent,
                          prev, require, run)


def record(m, code, key, v):
    day, sym = key
    w = v.watch
    u = m.panel.stocks[sym]
    i = u.by_date[w.end]
    t = u.by_date.get(v.end)
    return dict(代码=code, 原信号日=day, 标的=ticker(sym), 弱幅度ATR=w.width,
                原前高=w.level, 原止损=w.order.sl, 次日=w.end, 次日收盘=u.close[i],
                波幅百分比=u.atrpct[i], 超额百分比=100*v.rs, 超额门槛百分比=100*v.floor,
                复核失败原因=v.reason, 结束日=v.end, 距原信号日=m.index[v.end]-m.index[day],
                结束日低点=u.low[t] if t is not None else None,
                结束日收盘=u.close[t] if t is not None else None, 后续=v.result)


def unfilled(m, r, sym, sig, date):
    obs = r["monitor"]
    cfg = r["_cfg"]
    order = obs.issued[sig, sym].order
    require(not r["trips"], "未覆盖熔断路径")
    if sym not in r["_members"][max(d for d in r["_members"] if d <= date)]:
        return "开盘调出"
    exits = {(t["start"], t["sym"]): t["end"] for t in r["_trade_log"]}
    before = []
    for d, s, *_, sent in r["_entries"]:
        if d < date <= exits.get((d, s), r["_dates"][-1]):
            before.append(s)
        if d == date and (-obs.issued[sent, s].order.score, s) < (-order.score, sym):
            before.append(s)
    if len(before) >= cfg.max_slots_a:
        return "仓位已满"
    if sum(m.panel.sectors[s] == m.panel.sectors[sym] for s in before) >= cfg.max_per_sector:
        return "行业已满"
    u = m.panel.stocks[sym]
    if date not in u.by_date:
        return "无行情"
    dist = u.bars[u.by_date[date]]["open"]*(1+cfg.slip_side)-order.sl
    if not .5*order.atr <= dist <= 5*order.atr:
        return "价格距离"
    return "其他未成交"


def account_cases(m, full, trades):
    for k, r in full.items():
        if k in CONTROLS:
            continue
        obs = r["monitor"]
        fills = {(x["挂单日"], x["标的"]): x for x in trades[k]}
        for key, v in obs.retries.items():
            day, sym = key
            s = ticker(sym)
            units = record(m, k, key, v)
            j = m.index[day]
            end = m.days[min(j+6, len(m.days)-1)]
            filled = fills.get((v.end, s))
            venue = ""
            if v.result == "补买挂单":
                if filled:
                    venue = "成交"
                elif v.end == m.days[-1]:
                    venue = "无次日"
                else:
                    venue = unfilled(m, r, sym, v.end, m.days[m.index[v.end]+1])
            if v.result != "补买挂单" and filled:
                require(v.result == "新强突破", "未挂单却成交")
            priority = ""
            if v.result == "新强突破":
                priority = "成交" if filled else unfilled(m, r, sym, v.end, m.days[m.index[v.end]+1])
            def deals(code):
                return " ".join(x["开仓日"]+"/"+x["来源"] for x in trades[code] if
                                x["标的"] == s and day < x["开仓日"] <= end)
            yield dict(**units, 补买撮合=venue, 新强突破撮合=priority,
                       结束信号成交日=filled["开仓日"] if filled else "",
                       结束信号来源=filled["来源"] if filled else "",
                       结束信号退出日=filled["退出日"] if filled else "",
                       结束信号净R=filled["净R"] if filled else None,
                       结束信号分类=filled["分类"] if filled else "",
                       首关对照=parent(k), 首关六日成交=deals(parent(k)), 组合六日成交=deals(k),
                       次日六日成交=deals("DELAY"+k[-2:]), 回踩六日成交=deals("TEST"+k[-2:]))


def trace(m, monitor):
    """按日记录真实观察期间价格与复核门槛变化，只做事后解释。"""
    p = m.panel
    reg, _ = engine.cr.build_clean_us_macro(p.qqq, p.data["VIX"])
    spy = engine.cr.build_clean_spy_r63(p.spy)
    for (day, sym), v in monitor.retries.items():
        u, w = p.stocks[sym], v.watch
        start = m.index[day]
        for j in range(start, m.index[v.end]+1):
            d = m.days[j]
            i = u.by_date.get(d)
            if i is None:
                continue
            rs = u.close[i]/u.close[i-63]-1-spy[d]
            line = .15 if reg[d] == 1 else 0.
            gate = prev.recheck(u, i, reg[d], spy[d])
            hit = prev.confirmed("TEST", u.bars[i], w.level, w.high)
            yield dict(原信号日=day, 标的=ticker(sym), 交易日=d, 序号=j-start, 超额百分比=rs*100,
                       当日门槛百分比=100*line if reg[d] >= 1 else None, 复核日门槛百分比=v.floor*100,
                       仍过复核日强度线=int(rs >= v.floor), 波幅百分比=u.atrpct[i],
                       开盘=u.bars[i]["open"], 最低=u.low[i], 收盘=u.close[i],
                       原前高=w.level, 原止损=w.order.sl, 复核条件通过=int(gate is not None),
                       同日回踩收复=int(hit), 结束原因=v.result if d == v.end else "")


def shifts(m, wide):
    """冻结复核日的相对强度门槛做解释，原订单与策略不变。"""
    p = m.panel
    reg, _ = engine.cr.build_clean_us_macro(p.qqq, p.data["VIX"])
    spy = engine.cr.build_clean_spy_r63(p.spy)
    universe = {ticker(s): u for s, u in p.stocks.items()}
    for r in wide:
        if r["代码"] != "PAIR25":
            continue
        u, day = universe[r["标的"]], r["原信号日"]
        prior = 15. if reg[day] == 1 else 0.
        raised = (r["复核失败原因"] == "相对强度不足" and
                  prior <= r["超额百分比"] < r["超额门槛百分比"])
        first = strict = ""
        rs = line = None
        for d in m.days[m.index[day]+2:m.index[r["结束日"]]+1]:
            if d == r["结束日"] and r["后续"] in ("触及原止损", "观察中断"):
                break
            i = u.by_date[d]
            score = prev.recheck(u, i, reg[d], spy[d])
            if score is None or u.close[i] <= r["原前高"]:
                continue
            if not first:
                first, rs, line = d, 100*score, 15. if reg[d] == 1 else 0.
            if 100*score >= r["超额门槛百分比"] and not strict:
                strict = d
        yield dict(原信号日=day, 标的=r["标的"], 账户已观察=r["账户已观察"],
                   原日强度线百分比=prior, 次日强度线百分比=r["超额门槛百分比"],
                   次日超额百分比=r["超额百分比"], 仅因强度线提高=int(raised),
                   恢复且收在前高之上=first, 首次恢复超额百分比=rs, 首次恢复强度线百分比=line,
                   同时达次日强度线=strict, 结束方式=r["后续"], 单股净R=r["单股净R"])


def paper(m, order):
    """单股、单股数、不限资金，不在入场当天执行止损或移动止损。"""
    sym, cfg = order.sym, engine.legacy.us_cfg(True)
    u = m.panel.stocks[sym]
    j = m.index[order.time]+1
    date = m.days[j]
    i = u.by_date.get(date)
    if i is None:
        return "", "", None, "无行情"
    px = u.bars[i]["open"]*(1+cfg.slip_side)
    risk = px-order.sl
    if not .5*order.atr <= risk <= 5*order.atr:
        return "", "", None, "价格距离"
    pos = engine.Position(sym, "A", date, i, px, 1., px, order.atr, order.sl, px)
    for t in range(j+1, len(m.days)):
        d = m.days[t]
        h = u.by_date.get(d)
        if h is None:
            continue
        event = engine.exit_order(pos, h, u.bars[h])
        if event:
            trades = []
            engine.settle(pos, event[0], d, event[1], cfg, trades)
            net = trades[0]["net"]/risk
            cls = "快速失败" if fast(t-j, net) else ("大赢家" if net >= 2 else "其他")
            return date, d, net, cls
        engine.trail(pos, h, u.high[h], u.atr14[h], engine.BASE_A1)
    return date, "", None, "未平仓"


def shadow(m, actual):
    """初始信号不使用翌日开盘价。各次孤立观察，不以未来是否能成交筛样本。"""
    p = m.panel
    reg, _ = engine.cr.build_clean_us_macro(p.qqq, p.data["VIX"])
    spy = engine.cr.build_clean_spy_r63(p.spy)
    for sym, u in sorted(p.stocks.items()):
        for i in range(200, len(u.bars)):
            day = u.bars[i]["date"]
            j = m.index.get(day)
            if j is None or j+6 >= len(m.days) or not FIRST <= day <= CUTOFF or reg[day] < 1:
                continue
            args = (u, i, day, reg[day], spy.get(day, math.nan), engine.legacy.BASE, None)
            raw = engine.legacy.us_signal(*args)
            if not raw:
                continue
            width = (u.close[i]-u.hh40[i])/raw.atr
            if width >= .25:
                continue
            for code in NAMES:
                if code in CONTROLS or width >= prev.threshold(code):
                    continue
                obs = Hybrid(m, code)
                obs(*args)
                key = day, sym
                for age in range(1, 6):
                    date = m.days[j+age]
                    t = u.by_date.get(date)
                    if t is None or reg[date] < 1:
                        obs.close_book(date)
                        break
                    obs(u, t, date, reg[date], spy.get(date, math.nan), engine.legacy.BASE, None)
                    if key not in obs.retries or obs.retries[key].result:
                        break
                if key not in obs.retries:
                    continue
                v = obs.retries[key]
                require(v.result, "观察未处理完")
                d, end, net, cls = "", "", None, ""
                if v.result == "补买挂单":
                    d, end, net, cls = paper(m, obs.issued[v.end, sym].order)
                yield dict(**record(m, code, key, v), 账户已观察=int(key in actual[code]),
                           单股开仓日=d, 单股退出日=end, 单股净R=net, 单股分类=cls)


def aggregate(rows, keys):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in keys)].append(row)
    for key, sample in sorted(groups.items()):
        outcomes = Counter(t["后续"] for t in sample)
        fills = [t for t in sample if t["单股开仓日"]]
        realized = [t["单股净R"] for t in fills if t["单股净R"] is not None]
        yield {**dict(zip(keys, key, strict=True)), **dict(
            首关未过=len(sample), 新强突破=outcomes["新强突破"], 新弱突破=outcomes["新弱突破"],
            原止损取消=outcomes["触及原止损"], 中断=outcomes["观察中断"], 到期=outcomes["五日到期"],
            补买挂单=outcomes["补买挂单"], 可成交=len(fills), 涉及股票=len({x["标的"] for x in fills}),
            已平=len(realized), 快速失败=sum(t["单股分类"] == "快速失败" for t in fills),
            大赢家=sum(v >= 2 for v in realized), 五R以上=sum(v >= 5 for v in realized),
            已平合计R=math.fsum(realized), 已平平均R=fmean(realized) if realized else None,
            去最大一笔合计R=math.fsum(realized)-max(realized) if realized else None)}


def coverage(m, trades):
    orig = trades["CAP2"]
    for code, data in trades.items():
        index = index_by_symbol(data)
        matched = [link(m, t, index, code) for t in orig]
        for group in ("全部", "弱突破"):
            part = [x for x in matched if group == "全部" or x["原幅度ATR"] < prev.threshold(code)]
            winners = [x for x in part if x["原分类"] == "大赢家"]
            fails = [x for x in part if x["原分类"] == "快速失败"]
            tail = [x for x in winners if x["原净R"] >= 5]
            yield dict(代码=code, 样本=group, 原开仓=len(part), 原大赢家=len(winners),
                       保留大赢家=sum(t["区间内达两R"] for t in winners), 原五R=len(tail),
                       保留五R=sum(t["区间内达五R"] for t in tail), 原快速失败=len(fails),
                       十日窗口再快亏=sum(t["十日窗口再快亏"] for t in fails),
                       十日窗口未决=sum(t["十日窗口未决"] for t in fails))


def analyse(m, full):
    trades = {k: entries(r) for k, r in full.items()}
    actual = {k: r["monitor"].retries for k, r in full.items() if k not in CONTROLS}
    wide = list(shadow(m, actual))
    cases = list(account_cases(m, full, trades))
    prior = previous("watches.csv")
    for suffix in ("25", "20"):
        old = {(r["原信号日"], r["标的"]) for r in prior
               if r["代码"] == "DELAY"+suffix and r["状态"] == "观察到期"}
        new = {(d, ticker(s)) for d, s in actual["PAIR"+suffix]}
        require(new == old, "主组合与原次日失败样本不一致")
    return dict(cases=cases, trace=list(trace(m, full["PAIR25"]["monitor"])), shifts=list(shifts(m, wide)),
                coverage=list(coverage(m, trades)), shadow=wide,
                pool=list(aggregate(wide, ("代码",))),
                reasons=list(aggregate(wide, ("代码", "复核失败原因"))),
                overlap=list(aggregate(wide, ("代码", "账户已观察"))))


def compute():
    m = market()
    book = {k: run(m, k) for k in NAMES}
    return {name+".csv": table(rows) for name, rows in analyse(m, book).items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    archive(compute(), "audit_hashes.json", args.verify)
