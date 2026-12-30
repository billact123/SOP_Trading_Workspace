"""S7 第五阶段。仅在独立回放中筛选信号，重用原撮合、风控和选池。"""
from bisect import bisect_left, bisect_right
from collections import Counter
from copy import copy
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
from types import FunctionType, SimpleNamespace

import numpy as np

from .s7_opportunity import CUTOFF, FIRST, Picker, engine, require, screen

OUT = Path(__file__).with_name("results_s7_breakout_quality")
NAMES = {"S7": "原规则", "CAP2": "每季两对", "CLOSE": "收盘靠上",
         "VOLUME": "放量", "CLEAR": "突破幅度", "VOTE": "三取二",
         "HISTORY": "季初排除常败股", "WALK": "季度滚动评分"}
GATES = ("CLOSE", "VOLUME", "CLEAR", "VOTE", "WALK")
EXTRA = {"LOW": "两对幅度0.20", "HIGH": "两对幅度0.30", "FIVE": "五对幅度0.25"}
ALL = {**NAMES, **EXTRA}
FEATURES = ("收盘位置", "相对量", "突破幅度ATR", "超额63", "波幅百分比", "偏离均线ATR",
            "前期振幅比", "市场收益20")


def features(m, sym, day, excess):
    """输入仅为信号日及更早的收盘信息。前期振幅不含突破当日。"""
    u, q = m.panel.stocks[sym], m.panel.qqq
    i, j = u.by_date[day], m.index[day]
    c, atr = u.close[i], u.atr14[i]
    span = u.hh40[i] - min(u.low[i-40:i])
    require(i >= 200 and j >= 20 and span > 0, "信号预热或振幅异常")
    x = ((c-u.low[i])/(u.high[i]-u.low[i]), u.vol[i]/u.volsma20[i],
         (c-u.hh40[i])/atr, excess, u.atrpct[i], (c-u.ema20[i])/atr,
         (max(u.high[i-20:i])-min(u.low[i-20:i]))/span, q.close[j]/q.close[j-20]-1)
    require(all(map(math.isfinite, x)), "信号特征缺失")
    return x


def fast(days, net_r):
    return 1 <= days <= 10 and net_r <= -.75


def blocked(count, failures):
    return count >= 3 and 2*failures >= count


@dataclass(frozen=True)
class Sample:
    opened: int
    sym: str
    x: tuple
    failure: bool
    r63: float | None

    @property
    def target(self):
        require(self.r63 is not None, "提前读取未满63日标签")
        return -1 if self.failure else int(self.r63 >= 2)


def standalone(m, sym, j, cfg):
    """从已经通过开盘校验的模拟交易生成训练标签。最迟只走到第63日。"""
    u = m.panel.stocks[sym]
    day = m.days[j]
    i = u.by_date[day]
    prev = u.by_date[m.days[j-1]]
    entry = u.bars[i]["open"] * (1+cfg.slip_side)
    atr = u.atr14[prev]
    stop = u.close[prev] - 2*atr
    p = engine.Position(sym, "A", day, i, entry, 1., entry, atr, stop, entry)
    trades = []
    for k in range(j+1, min(j+64, len(m.days))):
        d = m.days[k]
        t = u.by_date.get(d)
        if t is None:
            require(k < j+63, "第63日无法估值")
            continue
        event = engine.exit_order(p, t, u.bars[t])
        if event or k == j+63:
            px, reason = event or (u.close[t], "HORIZON")
            engine.settle(p, px, d, reason, cfg, trades)
            r = trades[-1]["net"]/(entry-stop)
            return fast(k-j, r), r if j+63 < len(m.days) else None
        engine.trail(p, t, u.high[t], u.atr14[t], engine.BASE_A1)
    return False, None


def samples(m, spy):
    seen = {}
    cfg = engine.legacy.us_cfg(True)
    for j, d in enumerate(m.days):
        if j+10 >= len(m.days):
            break
        for sym in sorted(m.valid[d].intersection(m.panel.stocks)):
            if j - seen.get(sym, -3) < 3:
                continue
            seen[sym] = j
            u, sig = m.panel.stocks[sym], m.days[j-1]
            i = u.by_date[sig]
            sp = spy.get(sig, math.nan)
            rs = u.close[i]/u.close[i-63]-1.-sp if math.isfinite(sp) else 0.
            yield Sample(j, sym, features(m, sym, sig, rs), *standalone(m, sym, j, cfg))


@dataclass(frozen=True)
class Fit:
    n: int
    intercept: float = 0.
    coef: tuple = ()
    threshold: float | None = None

    def score(self, x):
        if self.threshold is None:
            return None
        return self.intercept + math.fsum(a*b for a, b in zip(self.coef, x, strict=True))


def train(rows):
    n = len(rows)
    if n < 500:
        return Fit(n)
    x = np.asarray([r.x for r in rows])
    y = np.asarray([r.target for r in rows], dtype=float)
    mean, sd = x.mean(axis=0), x.std(axis=0)
    sd[sd < 1e-12] = 1.
    z = (x-mean)/sd
    w = np.linalg.solve(z.T@z/n + .1*np.eye(x.shape[1]), z.T@(y-y.mean())/n)
    slopes = w/sd
    return Fit(n, float(y.mean()-mean@slopes), tuple(map(float, slopes)),
               float(np.quantile(y.mean()+z@w, .25)))


def classify(x, model):
    a, b, c = x[0] >= 2/3, x[1] >= 1.5, x[2] >= .25
    score = model.score(x)
    return dict(CLOSE=a, VOLUME=b, CLEAR=c, VOTE=a+b+c >= 2,
                WALK=score is None or score >= model.threshold)


class Study:
    def __init__(self, m):
        self.m = m
        self.spy = engine.cr.build_clean_spy_r63(m.panel.spy)
        self.rows = list(samples(m, self.spy))
        self.indices = [r.opened for r in self.rows]
        self.models = {}
        self.records = {}

    def past(self, cutoff, window, delay):
        j = self.m.index[cutoff]
        return self.rows[bisect_left(self.indices, j-window+1):bisect_right(self.indices, j-delay)]

    def model(self, cutoff):
        if cutoff not in self.models:
            self.models[cutoff] = train(self.past(cutoff, 2520, 63))
        return self.models[cutoff]

    def history(self, cutoff):
        if cutoff not in self.records:
            rows = self.past(cutoff, 252, 10)
            all_hits = Counter(r.sym for r in rows)
            lost = Counter(r.sym for r in rows if r.failure)
            self.records[cutoff] = {s: (n, lost[s]) for s, n in all_hits.items()}
        return self.records[cutoff]

    def picker(self, method, audit):
        if method != "HISTORY":
            return Picker(self.m, "S7" if method in ("S7", "FIVE") else "CAP2")

        def snapshot(day, members, held):
            inside, outside = self.m.panel.snapshot(day, members, held)
            if not members:
                return inside, outside
            keep = []
            for r in outside:
                if r.verdict == screen.PENDING:
                    n, failures = self.history(day).get(r.symbol, (0, 0))
                    skip = blocked(n, failures)
                    audit.append((day, r.symbol, n, failures, skip))
                    if skip:
                        continue
                keep.append(r)
            return inside, keep

        # 只过滤完成横截面排名后的候选。新建副本避免影响其他对照。
        variant = copy(self.m)
        variant.panel = copy(self.m.panel)
        variant.panel.snapshot = snapshot
        return Picker(variant, "CAP2")

    def run(self, method, start=FIRST, end=CUTOFF, *, placebo=None, **costs):
        require(method in ALL, "方案无效")
        require(placebo is None or method == "CAP2", "随机对照只用于两对上限")
        audit, signals = [], {}
        picker = self.picker(method, audit)
        m = self.m

        def at_close(u, i, day, reg, sp, base, pos):
            order = engine.legacy.us_signal(u, i, day, reg, sp, base, pos)
            if not order:
                return None
            cutoff = picker.events[-1]["as_of"]
            x = features(m, u.symbol, day, order.score)
            model = self.model(cutoff)
            flags = classify(x, model)
            passed = flags.get(method, True)
            if method in EXTRA:
                passed = x[2] >= {"LOW": .20, "HIGH": .30, "FIVE": .25}[method]
            if placebo is not None:
                key = f"{placebo}/{day}/{u.symbol}".encode()
                passed = int.from_bytes(hashlib.sha256(key).digest()[:4], "big") % 5 != 0
            signals[day, u.symbol] = (cutoff, x, flags, passed)
            return order if passed else None

        # 将信号入口局限在这个函数实例中。原模块、代码、配置和其他账户均不变。
        original = engine.us_run
        local = SimpleNamespace(**{**vars(engine.legacy), "us_signal": at_close})
        play = FunctionType(original.__code__, {**original.__globals__, "legacy": local},
                            original.__name__, original.__defaults__, original.__closure__)
        play.__kwdefaults__ = original.__kwdefaults__
        r = play(m.panel.data, engine.PIT, engine.BASE_A1, start=start, end=end,
                 membership=picker, sector_map=m.panel.sectors, **costs)
        r.update(events=picker.events, audit=audit, observed=signals)
        require(sum(o[-1] for o in signals.values()) == r["diagnostics"]["signals"].get("A", 0),
                "信号与挂单不一致")
        return r
