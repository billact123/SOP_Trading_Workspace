"""离线重放 S7 每季的子集和逐对撤销，交易代码直接调用上轮引擎。"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
import json
from pathlib import Path

from .run_s7_baseline import FIRST, RESULTS
from .s7_selection import (CAP, CUTOFF, SIZE, Panel, Selection, checksum, engine,
                           load_data, require)

OUT = Path(__file__).with_name("results_s7_attribution")
CASES = OUT / "cases.jsonl"
BASE_HASH = "c9504b42c971c21bdb6f906f24c6575c63e80304a510a9d42d7ad3c877af787f"


def archive():
    raw = (RESULTS / "summary.json").read_bytes()
    require(checksum(raw) == BASE_HASH, "第二阶段汇总已变更")
    summary = json.loads(raw)
    for filename, expected in summary["outputs"].items():
        require(checksum((RESULTS / filename).read_bytes()) == expected, f"基准已变更 {filename}")
    events = [e for e in map(json.loads, (RESULTS / "quarters.jsonl").read_text(
        encoding="utf8").splitlines()) if e.pop("scenario") == "conditional_2000"]
    require(engine.digest(events) == summary["cases"]["conditional_2000"]["sha256"]["events"],
            "季度记录与基准不符")
    return summary, events


def subset(event, mask, sectors):
    names = set(event["before"])
    for i, pair in enumerate(event["swaps"]):
        if mask & (1 << i):
            names.remove(pair["out_symbol"])
            names.add(pair["in_symbol"])
    require(len(names) == SIZE and set(event["held"]) <= names, "席位或持仓保护异常")
    if max(Counter(sectors[s] for s in names).values()) * 100 > SIZE * CAP:
        return None
    return names


def fills(run, data, start, end):
    """按窗口截至日结算；全部在窗口前已开仓的头寸在两路完全相同。"""
    closed = {(t["start"], t["sym"]): t for t in run["_trade_log"] if t["end"] <= end}
    rows = []
    fee = run["_cfg"].fee_side
    for day, sym, eng, price, amount, signal in run["_entries"]:
        if not start <= day <= end:
            continue
        trade = closed.get((day, sym))
        if trade:
            mark, reason, px, pnl = trade["end"], trade["reason"], trade["exit"], trade["net"]
        else:
            stock = data[sym]
            mark, reason, px = end, "MTM", stock.close[stock.by_date[end]]
            pnl = amount / price * (px - price) - amount * fee
        rows.append(dict(day=day, sym=sym, engine=eng, signal=signal, price=price,
                         amount=amount, mark=mark, reason=reason, px=px, pnl=pnl))
    return rows


class Replay:
    def __init__(self):
        self.meta, self.events = archive()
        base = engine.cr.load_all_clean_us_data()
        require(engine.digest(engine.input_metadata(base)["source_sha256"]) ==
                self.meta["source_digest"], "原库变化")
        self.panel = Panel(load_data(base))
        require(self.panel.sectors == self.meta["sectors"], "行业映射变化")
        self.reference = self.control("conditional")
        self.dates = self.reference["_dates"]
        self.idx = {day: i for i, day in enumerate(self.dates)}
        self.plan = {e["effective"]: e for e in self.events}

    def run(self, membership, end=CUTOFF):
        return engine.us_run(self.panel.data, engine.PIT, engine.BASE_A1, start=FIRST, end=end,
                             membership=membership, sector_map=self.panel.sectors)

    def control(self, mode):
        def assigned(day, held):
            return schedule[day]
        schedule = {e["effective"]: e["after"] if mode == "conditional" else self.events[0]["after"]
                    for e in self.events}
        run = self.run(assigned)
        expected = self.meta["cases"][mode + "_2000"]
        actual = engine.describe(run)
        for key, val in actual["sha256"].items():
            require(expected["sha256"][key] == val, f"{mode} 对照不符 {key}")
        require(actual["cagr_pct"] == expected["cagr_pct"], "年化口径变化")
        return run

    def last(self, n):
        return self.idx[self.events[n]["effective"]] - 1 if n < len(self.events) else len(self.dates) - 1

    def simulate(self, n, mask, names, resume=False):
        # 从第一日建账，保留现金、底仓、止损、回撤、冷却、挂单和席位竞争。
        event = self.events[n]
        start = event["effective"]
        hi = self.last(n + 4) if resume else len(self.dates) - 1
        selection = Selection(self.panel, "conditional")
        selection.members = names.copy()

        def policy(day, held):
            if day <= start:
                base = self.plan[day]
                require(sorted(held) == base["held"], f"决策前持仓漂移 {day}")
                return base["after"] if day < start else names
            return selection(day, held) if resume else names

        run = self.run(policy, self.dates[hi])
        lo = self.idx[start]
        require(self.dates[lo-1] == event["as_of"] and run["_dates"] == self.dates[:hi+1]
                and run["_eq"][:lo] == self.reference["_eq"][:lo], "决策前路径不一致")
        if mask == (1 << len(event["swaps"])) - 1:
            through = hi if resume else self.last(n + 1)
            require(run["_eq"][:through+1] == self.reference["_eq"][:through+1], "全选基准漂移")
        return run, selection.events

    def quarter(self, n):
        e = self.events[n]
        start = e["effective"]
        lo = self.idx[start]
        q, y = self.last(n+1), self.last(n+4)
        full = (1 << len(e["swaps"])) - 1
        ref = self.reference
        result = dict(effective=start, prior=ref["_eq"][lo-1], end=self.dates[q],
                      end4=self.dates[y], ref4=ref["_eq"][y], scenarios={}, skipped=[])
        for mask in range(full+1):
            names = subset(e, mask, self.panel.sectors)
            if names is None:
                result["skipped"].append(mask)
                continue
            run, _ = self.simulate(n, mask, names)
            eq = run["_eq"]
            item = dict(nav=eq[q], final=eq[-1], cagr=engine.legacy.metrics(eq, 252.)["cagr_pct"],
                        trips=run["trips"])
            missing = (full ^ mask).bit_count()
            if missing <= 1:
                item["fills"] = fills(run, self.panel.data, start, self.dates[q])
            if missing == 1:
                alt, subsequent = self.simulate(n, mask, names, resume=True)
                require(alt["_eq"][:q+1] == eq[:q+1], "复选前净值漂移")
                item["nav4"] = alt["_eq"][-1]
                item["reviews"] = [
                    dict(day=v["effective"], held=v["held"],
                         swaps=[[s["out_yahoo"], s["in_yahoo"]] for s in v["swaps"]])
                    for v in subsequent]
                item["fills4"] = fills(alt, self.panel.data, start, self.dates[y])
            result["scenarios"][str(mask)] = item
        result["reference_fills4"] = fills(ref, self.panel.data, start, self.dates[y])
        return result


def initialize():
    global worker
    worker = Replay()
    worker.control("strict")


def job(n):
    return worker.quarter(n)


def collect(workers):
    _, events = archive()
    active = [i for i, e in enumerate(events) if e["swaps"]]
    rows = []
    if workers == 1:
        initialize()
    with ProcessPoolExecutor(workers, initializer=initialize) if workers > 1 else nullcontext() as pool:
        results = pool.map(job, active) if pool else map(job, active)
        for i, row in enumerate(results, 1):
            rows.append(engine.canonical(row) + "\n")
            if i % 10 == 0 or i == len(active):
                print(f"完成 {i}/{len(active)} 个有换股季度，至 {row['effective']}", flush=True)
    return "".join(rows).encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    payload = collect(args.workers)
    if args.verify:
        require(CASES.read_bytes() == payload, "反事实复算不符")
    else:
        OUT.mkdir(exist_ok=True)
        CASES.write_bytes(payload)
    print("复算一致" if args.verify else "已写入", CASES.name, checksum(payload))
