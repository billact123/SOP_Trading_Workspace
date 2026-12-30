"""从已归档的账户复核交易数量效应、年度区间和五年窗口。"""
import argparse
import csv
import json
import math

import numpy as np

from .run_s7_attribution import table
from .s7_confirmation import NAMES, OUT, require, threshold
from .s7_counterfactuals import checksum


def read(name):
    raw = (OUT/name).read_bytes()
    require(checksum(raw) == json.loads((OUT/"hashes.json").read_bytes())[name], "源表变化")
    return list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))


def blocks():
    # 连续账户从前一年末复利衔接。分组内按实际交易日计长，第一天用初始净值作分母。
    data = {k: np.zeros((27, 4)) for k in NAMES}
    last = {}
    for t in read("daily.csv"):
        k, v = t["代码"], float(t["净值美元"])
        y = int(t["交易日"][:4])-2000
        data[k][y, 0] += math.log(v/last.get(k, v))
        data[k][y, 1] += 1
        last[k] = v
    for t in read("entries.csv"):
        if t["退出日"]:
            y = int(t["开仓日"][:4])-2000
            data[t["代码"]][y, 2] += 1
            data[t["代码"]][y, 3] += t["分类"] == "快速失败"
    return data


def summarize(x):
    require(x[:, 2].min() > 0, "重抽后没有平仓")
    return np.column_stack((100*np.expm1(x[:, 0]*252/x[:, 1]), 100*x[:, 3]/x[:, 2]))


def compute():
    data = blocks()
    full = {r["代码"]: r for r in read("performance.csv") if r["情景"] == "全期"}
    cohorts = {(r["代码"], r["起点"]): r for r in read("cohorts.csv")}
    starts = sorted({s for _, s in cohorts})
    draws = np.random.default_rng(20261230).integers(0, 27, (10000, 27))
    sims = {}
    for k, values in data.items():
        est = summarize(values.sum(axis=0, keepdims=True))[0]
        require(np.allclose(est, [float(full[k][h]) for h in ("年化百分比", "快速失败率")],
                            atol=1e-7, rtol=0), "逐年还原偏差")
        sims[k] = summarize(values[draws].sum(axis=1))
    output = []
    for code in NAMES:
        for base in ("S7", "CAP2", "LOW" if threshold(code) == .20 else "CLEAR"):
            if code == base:
                continue
            here, ref = full[code], full[base]
            n, m = int(here["平仓"]), int(ref["平仓"])
            delta = int(ref["快速失败"])-int(here["快速失败"])
            volume = (m-n)*int(ref["快速失败"])/m
            share = n*(int(ref["快速失败"])/m-int(here["快速失败"])/n)
            require(abs(volume+share-delta) < 1e-9, "交易数拆分不平")
            lo, hi = np.quantile(sims[code]-sims[base], [.025, .975], axis=0)
            windows = [(cohorts[code, d], cohorts[base, d]) for d in starts]
            tests = np.asarray([(float(a["年化百分比"]) > float(b["年化百分比"]),
                                 float(a["快速失败率"]) < float(b["快速失败率"]),
                                 int(a["五R以上"]) >= int(b["五R以上"])) for a, b in windows])
            output.append(dict(代码=code, 对照=base, 快速失败减少=delta, 其中笔数变化=volume, 其中失败率变化=share,
                               年化差百分点=float(here["年化百分比"])-float(ref["年化百分比"]),
                               年化差下界=float(lo[0]), 年化差上界=float(hi[0]),
                               失败率差百分点=float(here["快速失败率"])-float(ref["快速失败率"]),
                               失败率差下界=float(lo[1]), 失败率差上界=float(hi[1]),
                               五年窗口=len(tests), 年化领先=int(tests[:, 0].sum()),
                               快速失败率降低=int(tests[:, 1].sum()), 五R不减=int(tests[:, 2].sum()),
                               三项同时满足=int(tests.all(axis=1).sum())))
    return table(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    data = compute()
    target = OUT/"checks.csv"
    if args.verify:
        require(target.read_bytes() == data, "复算不符")
    else:
        target.write_bytes(data)
    print("复算一致" if args.verify else "已写入", target.name, checksum(data))
