"""复核失败后的限期观察。仅实例化离线回放，不写入原选池和交易模块。"""
from dataclasses import dataclass, replace
import math
from pathlib import Path
from types import FunctionType

from . import s7_confirmation as prev
from .s7_opportunity import CUTOFF, FIRST, engine, require

OUT = Path(__file__).with_name("results_s7_recovery")
CONTROLS = ("S7", "CAP2", "DELAY25", "TEST25", "HOLD25", "DELAY20", "TEST20", "HOLD20")
PAIRS = {"PAIR": "复核后同日回踩收复", "SPAN": "复核后允许跨日收复",
         "BACK": "复核后收阳站上", "TIGHT": "守前高后同日回踩收复"}
NAMES = {**{k: prev.NAMES[k].replace("只延后一天", "次日复核") for k in CONTROLS},
         **{rule+v: name+"0."+v for v in ("25", "20") for rule, name in PAIRS.items()}}


def parent(code):
    return ("HOLD" if code.startswith("TIGHT") else "DELAY")+code[-2:]


def reason(u, i, reg, sp, level, rule):
    """与上一阶段的原函数交叉核对，不使用随后交易判断失败原因。"""
    flags = []
    if u.atrpct[i] < 2.5:
        flags.append("波幅不足")
    if u.close[i] <= u.ema100[i]:
        flags.append("未过均线")
    rs = u.close[i]/u.close[i-63]-1-sp if math.isfinite(sp) else 0.
    line = .15 if reg == 1 else 0.
    if rs < line:
        flags.append("相对强度不足")
    require(bool(flags) == (prev.recheck(u, i, reg, sp) is None), "复核原因与原规则不符")
    if rule == "HOLD" and u.close[i] <= level:
        flags.append("未守前高")
    require(bool(flags), "不存在复核失败")
    return "、".join(flags), rs, line


def recovered(rule, bar, level, touched):
    if bar["close"] <= max(bar["open"], level):
        return False
    if rule == "BACK":
        return True
    if rule == "SPAN":
        return touched or bar["low"] <= level
    require(rule in ("PAIR", "TIGHT"), "无此收复方案")
    return bar["low"] <= level


@dataclass
class Retry:
    watch: prev.Watch
    reason: str
    rs: float
    floor: float
    touched: bool
    last: int
    end: str = ""
    result: str = ""


class Hybrid(prev.Monitor):
    def __init__(self, m, code, omit=None):
        require(code in NAMES and code not in CONTROLS, "无效组合")
        super().__init__(m, parent(code))
        self.code = code
        self.secondary = code[:-2]
        self.omit = omit
        self.retries = {}
        self.live = {}

    def end_retry(self, sym, result, day):
        v = self.live.pop(sym)
        v.end = day
        v.result = result

    def __call__(self, u, i, day, reg, sp, model, pos):
        sym = u.symbol
        first = self.waiting.get(sym)
        require(first is None or sym not in self.live, "观察冲突")
        # 原复核独立推进。原 A 和复核挂单均有优先权，失败才补充观察。
        fresh = super().__call__(u, i, day, reg, sp, model, pos)
        if first is None and sym not in self.live:
            return fresh
        j = self.m.index[day]
        if first is not None and first.status == "观察到期":
            key = first.order.time, sym
            require(not fresh and j == self.m.index[key[0]]+1, "复核时点漂移")
            if key != self.omit:
                why, rs, line = reason(u, i, reg, sp, first.level, self.rule)
                self.live[sym] = self.retries[key] = Retry(first, why, rs, line, u.low[i] <= first.level, j)
            return None
        v = self.live.get(sym)
        if v is None:
            return fresh
        w = v.watch
        if j != v.last+1:
            self.end_retry(sym, "观察中断", self.m.days[v.last+1])
        elif fresh or sym in self.waiting:
            self.end_retry(sym, "新强突破" if fresh else "新弱突破", day)
        elif u.low[i] <= w.order.sl:
            self.end_retry(sym, "触及原止损", day)
        else:
            age = j-self.m.index[w.order.time]
            require(2 <= age <= 5, "续看超期")
            v.last = j
            v.touched |= u.low[i] <= w.level
            score = prev.recheck(u, i, reg, sp)
            if score is not None and recovered(self.secondary, u.bars[i], w.level, v.touched):
                self.end_retry(sym, "补买挂单", day)
                atr = u.atr14[i]
                order = replace(w.order, time=day, atr=atr, sl=u.close[i]-2*atr, score=score)
                return self.submit(order, "复核后补买", w.order.time, w.width)
            if age == 5:
                self.end_retry(sym, "五日到期", day)
        return fresh

    def close_book(self, last):
        super().close_book(last)
        for sym, v in list(self.live.items()):
            if v.last < self.m.index[last]:
                self.end_retry(sym, "观察中断", self.m.days[v.last+1])
            else:
                self.end_retry(sym, "期末未满", last)


def run(m, code, start=FIRST, end=CUTOFF, *, omit=None, **costs):
    """复用第六阶段本地引擎适配器，仅在这个函数实例内传入新的观察对象。"""
    if code in CONTROLS:
        return prev.run(m, code, start, end, **costs)
    def factory(market, key):
        return Hybrid(market, key, omit)
    base = prev.run
    play = FunctionType(base.__code__, {**base.__globals__, "Monitor": factory},
                        base.__name__, base.__defaults__, base.__closure__)
    play.__kwdefaults__ = base.__kwdefaults__
    return play(m, code, start, end, **costs)
