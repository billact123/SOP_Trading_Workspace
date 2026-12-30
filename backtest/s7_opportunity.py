"""S7 季度候选研究。历史信号只用于预筛，实际成交仍由原 BASE_A1 引擎决定。"""
from collections import Counter
from dataclasses import replace
import math
from pathlib import Path

from .s7_counterfactuals import FIRST, archive
from .s7_identity_check import reset
from .s7_selection import (CAP, CUTOFF, LIMIT, SIZE, Panel, engine, load_data, require,
                           screen, seed)

OUT = Path(__file__).with_name("results_s7_opportunity")
NAMES = {"S7": "原规则", "CAP2": "每季两对", "TOP20": "限前20名",
         "ACTIVE": "近期有突破", "SOLO": "近期有错开", "SOLO2": "错开且限两对",
         "NEAR": "近分优先错开"}


def market(corrected=True):
    meta, _ = archive()
    base = engine.cr.load_all_clean_us_data()
    require(engine.digest(engine.input_metadata(base)["source_sha256"]) == meta["source_digest"],
            "原始行情有变化")
    panel = Panel(load_data(base))
    return Market(reset(panel) if corrected else panel)


class Market:
    def __init__(self, panel):
        self.panel = panel
        self.days = list(panel.qqq.by_date)
        self.index = panel.qqq.by_date
        self.valid = self.build_opens()
        self.history = {}

    def build_opens(self):
        """按开盘日索引。信号在前收盘已确定，止损距离只取开盘价检验。"""
        p = self.panel
        reg, _ = engine.cr.build_clean_us_macro(p.qqq, p.data["VIX"])
        spy = engine.cr.build_clean_spy_r63(p.spy)
        slip = engine.legacy.us_cfg(True).slip_side
        valid = {d: set() for d in self.days}
        for sym, u in p.stocks.items():
            for i in range(200, len(u.bars)-1):
                day = u.bars[i]["date"]
                j = self.index.get(day)
                if j is None or j+1 >= len(self.days) or reg[day] < 1:
                    continue
                order = engine.legacy.us_signal(u, i, day, reg[day], spy.get(day, math.nan),
                                                engine.legacy.BASE, None)
                if not order:
                    continue
                next_day = self.days[j+1]
                k = u.by_date.get(next_day)
                if k is not None:
                    distance = u.bars[k]["open"] * (1+slip) - order.sl
                    if .5*order.atr <= distance <= 5*order.atr:
                        valid[next_day].add(sym)
        return valid

    def features(self, cutoff, members):
        """只读截至昨日的开盘集合。统计与换股前整池错开的天数。"""
        key = cutoff, frozenset(members)
        if key not in self.history:
            stop = self.index[cutoff]+1
            counts, solo = Counter(), Counter()
            for day in self.days[max(0, stop-126):stop]:
                hits = self.valid[day]
                counts.update(hits)
                if not hits.intersection(members):
                    solo.update(hits)
            self.history[key] = {s: (counts[s], solo[s]) for s in self.panel.stocks}
        return self.history[key]

    def account(self, membership, start=FIRST, end=CUTOFF, **costs):
        return engine.us_run(self.panel.data, engine.PIT, engine.BASE_A1, start=start, end=end,
                             membership=membership, sector_map=self.panel.sectors, **costs)

    def run(self, method, start=FIRST, end=CUTOFF, **costs):
        picker = Picker(self, method)
        run = self.account(picker, start, end, **costs)
        run["events"] = picker.events
        return run


def match(inside, candidates, limit=LIMIT):
    return screen._match_us_swaps(inside, candidates, limit, CAP, True, 20, 45)


def near(inside, candidates, features):
    """沿用原配对顺序和分差。逐席重新校验，换入者本季不再换出。"""
    rows, remaining = list(inside), list(candidates)
    result = []
    while len(result) < LIMIT:
        head = match(rows, remaining, 1)
        if not head:
            break
        chosen = head[0]
        if not features[chosen["in_symbol"]][1]:
            close = [r for r in remaining if features[r.symbol][1] and
                     (r.s7_rank <= 20) == (chosen["in_rank"] <= 20)
                     and r.final_score >= chosen["in_score"]-3.]
            other = match(rows, close, 1)
            if other and other[0]["out_symbol"] == chosen["out_symbol"]:
                chosen = other[0]
        result.append(chosen)
        added = next(r for r in remaining if r.symbol == chosen["in_symbol"])
        remaining.remove(added)
        rows = [r for r in rows if r.symbol != chosen["out_symbol"]]
        rows.append(replace(added, is_held=True))
    return result


def select(method, inside, pending, features):
    if method == "STRICT":
        return screen.build_us_swap_plan(inside, pending)
    if method == "NEAR":
        return near(inside, pending, features)
    if method == "TOP20":
        pending = [r for r in pending if r.s7_rank <= 20]
    if method in ("ACTIVE", "SOLO", "SOLO2"):
        column = 0 if method == "ACTIVE" else 1
        pending = [r for r in pending if features[r.symbol][column] > 0]
    return match(inside, pending, 2 if method in ("CAP2", "SOLO2") else LIMIT)


class Picker:
    def __init__(self, market, method, members=()):
        require(method in NAMES or method == "STRICT", "未知选池策略")
        self.market = market
        self.method = method
        self.members = set(members)
        self.events = []

    def __call__(self, day, held):
        m = self.market
        i = m.index[day]
        require(i > 0 and held <= self.members, "无法验证上日或持仓")
        cutoff = m.days[i-1]
        inside, outside = m.panel.snapshot(cutoff, self.members, held)
        pending = [r for r in outside if r.verdict == screen.PENDING]
        pairs = []
        if self.members:
            features = m.features(cutoff, self.members)
            pairs = select(self.method, inside, pending, features)
            after = (self.members - {p["out_symbol"] for p in pairs}) | {p["in_symbol"] for p in pairs}
        else:
            after = seed(outside)
        sectors = Counter(m.panel.sectors[s] for s in after)
        require(len(after) == SIZE and held <= after and max(sectors.values())*100 <= CAP*SIZE
                and len(pairs) <= LIMIT, f"季度约束异常 {day}")
        self.events.append(dict(effective=day, as_of=cutoff, before=sorted(self.members),
                                held=sorted(held), after=sorted(after), swaps=pairs,
                                pending=sorted(r.symbol for r in pending)))
        self.members = after
        return after
