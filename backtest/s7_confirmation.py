"""S7 二次确认的离线观察记录。只在原账户会检查该股票的收盘时刻推进。"""
from dataclasses import dataclass, replace
import math
from pathlib import Path
from types import FunctionType, SimpleNamespace

from .s7_opportunity import CUTOFF, FIRST, Picker, engine, require

OUT = Path(__file__).with_name("results_s7_confirmation")
LABEL = {"DELAY": "只延后一天", "HOLD": "次日守住前高",
         "HIGH": "三日内再创新高", "TEST": "五日内回踩收复"}
WINDOW = {"DELAY": 1, "HOLD": 1, "HIGH": 3, "TEST": 5, "TIME": 1, "GUARD": 1}
CONTROLS = ("S7", "CAP2", "CLEAR", "LOW")
NAMES = {"S7": "原S7", "CAP2": "只限两对", "CLEAR": "跳过弱信号0.25", "LOW": "跳过弱信号0.20",
         **{k+v: label+"0."+v for v in ("25", "20") for k, label in LABEL.items()},
         "TIME25": "追加仅等一天", "GUARD25": "追加等一天加原止损"}


def threshold(code):
    return .20 if code == "LOW" or code.endswith("20") else .25


def confirmed(rule, bar, level, high):
    if rule in ("DELAY", "TIME", "GUARD"):
        return True
    if rule == "HOLD":
        return bar["close"] > level
    if rule == "HIGH":
        return bar["close"] > high
    if rule == "TEST":
        return bar["low"] <= level < bar["close"] and bar["close"] > bar["open"]
    raise ValueError(rule)


def recheck(u, i, reg, sp):
    """保留 A 的环境、波动、相对强度和趋势条件。返还当日相对强度供原引擎排序。"""
    if (reg < 1 or i < 200 or not u.atrpct[i] >= 2.5 or not u.atr14[i] > 0
            or not u.close[i] > u.ema100[i] or not u.close[i-63] > 0
            or not all(map(math.isfinite, (u.ema200[i], u.rsi2[i], u.sma5[i], u.hh40[i])))):
        return None
    score = u.close[i]/u.close[i-63]-1-sp if math.isfinite(sp) else 0.
    return score if score >= (.15 if reg == 1 else 0.) else None


@dataclass
class Watch:
    order: object
    level: float
    high: float
    width: float
    last: int
    status: str = "期末未满"
    end: str = ""


@dataclass(frozen=True)
class Issued:
    order: object
    source: str
    origin: str
    width: float


class Monitor:
    def __init__(self, m, code):
        require(code in NAMES, "确认方案无效")
        self.m = m
        self.code = code
        self.rule = code[:-2] if code not in CONTROLS else ""
        self.minimum = threshold(code)
        self.waiting = {}
        self.watches = {}
        self.issued = {}
        self.weak = set()

    def finish(self, sym, status, day):
        w = self.waiting.pop(sym)
        w.status = status
        w.end = day

    def submit(self, order, source, origin, width):
        key = order.time, order.sym
        require(key not in self.issued, "同日重复挂单")
        self.issued[key] = Issued(order, source, origin, width)
        return order

    def __call__(self, u, i, day, reg, sp, model, pos):
        order = engine.legacy.us_signal(u, i, day, reg, sp, model, pos)
        sym = u.symbol
        if not order and sym not in self.waiting:
            return None
        j = self.m.index[day]
        if sym in self.waiting and self.waiting[sym].last+1 != j:
            # 宏观禁入、缺席或调出后引擎不会再调用本股。跨过任何一天均不可恢复旧观察。
            self.finish(sym, "观察中断", self.m.days[self.waiting[sym].last+1])
        if order:
            width = (u.close[i]-u.hh40[i])/order.atr
            if width < self.minimum:
                self.weak.add((day, sym))
            if self.code in ("S7", "CAP2") or width >= self.minimum:
                if sym in self.waiting:
                    self.finish(sym, "强信号优先", day)
                return self.submit(order, "原弱突破" if width < self.minimum else "原强突破", day, width)
        if not self.rule:
            return None
        if sym in self.waiting:
            w = self.waiting[sym]
            w.last = j
            age = j-self.m.index[w.order.time]
            require(1 <= age <= WINDOW[self.rule], "观察超期")
            if self.rule != "TIME" and u.low[i] <= w.order.sl:
                self.finish(sym, "触及原止损", day)
                # 原观察终止。若当天存在全新的 A 信号，允许独立建档。
            else:
                score = recheck(u, i, reg, sp)
                if self.rule in ("TIME", "GUARD"):
                    score = u.close[i]/u.close[i-63]-1-sp if math.isfinite(sp) else 0.
                if score is not None and confirmed(self.rule, u.bars[i], w.level, w.high):
                    self.finish(sym, "确认挂单", day)
                    atr = u.atr14[i]
                    new = replace(w.order, time=day, atr=atr, sl=u.close[i]-2*atr, score=score)
                    return self.submit(new, "二次确认", w.order.time, w.width)
                if age == WINDOW[self.rule]:
                    self.finish(sym, "观察到期", day)
                return None
        if order:
            watch = Watch(order, u.hh40[i], u.high[i], width, j)
            self.waiting[sym] = self.watches[day, sym] = watch
        return None

    def close_book(self, last):
        for sym, w in list(self.waiting.items()):
            if w.last < self.m.index[last]:
                self.finish(sym, "观察中断", self.m.days[w.last+1])
            else:
                self.finish(sym, "期末未满", last)


def run(m, code, start=FIRST, end=CUTOFF, **costs):
    monitor = Monitor(m, code)
    picker = Picker(m, "S7" if code == "S7" else "CAP2")
    # 与上轮一致，仅在本次回放的独立命名空间替换信号入口，原引擎与其他账户不变。
    original = engine.us_run
    adapter = SimpleNamespace(**{**vars(engine.legacy), "us_signal": monitor})
    play = FunctionType(original.__code__, {**original.__globals__, "legacy": adapter},
                        original.__name__, original.__defaults__, original.__closure__)
    play.__kwdefaults__ = original.__kwdefaults__
    r = play(m.panel.data, engine.PIT, engine.BASE_A1, start=start, end=end,
             membership=picker, sector_map=m.panel.sectors, **costs)
    monitor.close_book(r["_dates"][-1])
    r.update(events=picker.events, monitor=monitor)
    require(len(monitor.issued) == r["diagnostics"]["signals"].get("A", 0), "挂单不一致")
    return r
