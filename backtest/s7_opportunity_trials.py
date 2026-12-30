"""按原始账户历史逐对撤销，另在 S7 的同一季初对所有待核验候选做单独换入实验。"""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from functools import lru_cache
import json

from .s7_counterfactuals import OUT as PREVIOUS, checksum, subset
from .s7_opportunity import NAMES, OUT, Picker, engine, market, match, require, screen

TRIALS = OUT / "trials.jsonl"


def compare(m, pair, pre, post, base, chosen, cutoff, start, stop):
    """成交键不含金额。相同标的、相同开仓日但金额改变属于同一次机会。"""
    def keys(run):
        return {(d, s) for d, s, *_ in run["_entries"] if start <= d <= stop}
    old, new = keys(base), keys(chosen)
    symbol = pair["in_symbol"]
    lost, added = old - new, new - old
    bought = sorted(d for d, s in added if s == symbol)
    require(symbol not in pre and symbol in post and all(symbol in m.valid[d] for d in bought),
            "换入股开仓与信号不一致")
    clear = [d for d in bought if not m.valid[d].intersection(pre)]
    same = [d for d in bought if any(m.panel.sectors[t] == pair["in_sector"]
                                    for t in m.valid[d].intersection(pre))]
    prior = chosen["_eq"][chosen["_dates"].index(cutoff)]
    end_i = chosen["_dates"].index(stop)
    diff = (chosen["_eq"][end_i] - base["_eq"][end_i])*10000/prior
    return dict(bought=bought, same=same, clear=clear, independent=[] if lost else clear,
                added=sorted(added), lost=sorted(lost), bp=diff)


class Experiment:
    def __init__(self, m, method):
        self.m, self.method = m, method
        self.run = m.run(method)
        self.events = self.run["events"]
        self.plan = {e["effective"]: e for e in self.events}
        self.dates = self.run["_dates"]
        self.index = {d: i for i, d in enumerate(self.dates)}
        if method == "S7":
            prior = json.loads((PREVIOUS / "dell_check.json").read_text(encoding="utf8"))
            require(engine.describe(self.run)["sha256"] == prior["scenarios"]["conditional_2000"]["digest"],
                    "主对照不符")

    def end(self, index):
        if index >= len(self.events):
            return self.dates[-1]
        return self.dates[self.index[self.events[index]["effective"]]-1]

    def replay(self, e, names, end):
        picker = Picker(self.m, self.method, names)
        def membership(day, held):
            if day > e["effective"]:
                return picker(day, held)
            event = self.plan[day]
            require(event["held"] == sorted(held), "干预前持仓变化")
            return names if day == e["effective"] else event["after"]
        run = self.m.account(membership, end=end)
        lo = self.index[e["effective"]]
        require(run["_eq"][:lo] == self.run["_eq"][:lo] and run["_dates"][-1] == end,
                "重放起点或终点错误")
        return run

    def header(self, i, e, sym):
        recent, solo = self.m.features(e["as_of"], set(e["before"]))[sym]
        return dict(start=e["effective"], cutoff=e["as_of"], stop=self.end(i+1),
                    complete=i+1 < len(self.events), sym=sym, recent=recent, solo=solo)

    def withdrawal(self):
        """当季只少执行一对，下一季按各自名单、持仓和本方案重新配对。"""
        for i, e in enumerate(self.events):
            full = (1 << len(e["swaps"])) - 1
            for j, p in enumerate(e["swaps"]):
                row = self.header(i, e, p["in_symbol"])
                names = subset(e, full ^ (1 << j), self.m.panel.sectors)
                row.update(rank=p["in_rank"], out=p["out_symbol"], testable=names is not None)
                if names is not None:
                    last = self.end(i+4)
                    alt = self.replay(e, names, last)
                    row.update(compare(self.m, p, names, set(e["after"]), alt, self.run,
                                       e["as_of"], e["effective"], row["stop"]))
                    diff = self.run["_eq"][self.index[last]] - alt["_eq"][-1]
                    row.update(stop4=last, complete4=i+4 < len(self.events),
                               bp4=10000*diff/self.run["_eq"][self.index[e["as_of"]]])
                yield row

    def candidates(self):
        """每季相同资金、名单、持仓与挂单。每名候选只与其能换出的第一人配成一对。"""
        for i, e in enumerate(self.events[1:], 1):
            if not e["pending"]:
                continue
            before = set(e["before"])
            inside, outside = self.m.panel.snapshot(e["as_of"], before, set(e["held"]))
            pending = {r.symbol: r for r in outside if r.verdict == screen.PENDING}
            require(set(pending) == set(e["pending"]), "候选遗漏")
            stop = self.end(i+1)
            control = self.replay(e, before, stop)
            for sym in e["pending"]:
                r = pending[sym]
                row = self.header(i, e, sym)
                matched = match(inside, [r], 1)
                row.update(testable=bool(matched), rank=r.s7_rank,
                           selected=any(p["in_symbol"] == sym for p in e["swaps"]))
                if matched:
                    p = matched[0]
                    after = (before - {p["out_symbol"]}) | {sym}
                    chosen = self.replay(e, after, stop)
                    row.update(out=p["out_symbol"])
                    row.update(compare(self.m, p, before, after, control, chosen, e["as_of"],
                                       e["effective"], stop))
                yield row


@lru_cache(maxsize=1)
def shared():
    return market()


def job(method):
    single = method == "PROBE"
    exp = Experiment(shared(), "S7" if single else method)
    results = exp.candidates() if single else exp.withdrawal()
    return [dict(method=method, **row) for row in results]


def generate(workers):
    # 不同进程调度顺序不会影响文件的顺序。
    order = ["PROBE", *NAMES]
    batches = {}
    with ProcessPoolExecutor(workers) as pool:
        jobs = {pool.submit(job, k): k for k in order}
        for future in as_completed(jobs):
            name = jobs[future]
            batches[name] = future.result()
            print(name, len(batches[name]), "条已完成", flush=True)
    return "".join(engine.canonical(r)+"\n" for k in order for r in batches[k]).encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=3)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    data = generate(args.workers)
    if args.verify:
        require(TRIALS.read_bytes() == data, "逐对复算差异")
    else:
        OUT.mkdir(exist_ok=True)
        TRIALS.write_bytes(data)
    print("复算一致" if args.verify else "已写入", TRIALS.name, checksum(data))
