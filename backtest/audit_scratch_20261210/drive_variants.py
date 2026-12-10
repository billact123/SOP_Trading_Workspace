import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(__file__))
from us_engine import Cfg, load_all, macro_regimes, metrics, run, spy_r63_map

syms, tags, meta = load_all()
qqq = syms["QQQUSDT"]
spy = syms["SPYUSDT"]
vix = syms["VIX"]
regimes = macro_regimes(qqq, vix)
spy63 = spy_r63_map(spy)

main34 = sorted([s for s, t in tags.items() if "main34" in t and s != "VIX"])
hybrid = sorted([s for s, t in tags.items() if ("main34" in t or "legacy2000" in t) and s != "VIX"])
indep = sorted([s for s, t in tags.items() if "indep34" in t and s != "VIX"])


def pool(names):
    return [syms[s] for s in names if s in syms]


def boot_dd(rets, block=30, runs=2000, horizon=1260, seed=7):
    rnd = random.Random(seed)
    n = len(rets)
    if n < block * 2:
        return {}
    dds = []
    for _ in range(runs):
        seq = []
        while len(seq) < horizon:
            k = rnd.randrange(0, n - block)
            seq.extend(rets[k : k + block])
        eq = 1.0
        pk = 1.0
        mx = 0.0
        for r in seq[:horizon]:
            eq *= (1 + r)
            if eq > pk:
                pk = eq
            dd = (pk - eq) / pk
            if dd > mx:
                mx = dd
        dds.append(mx)
    dds.sort()
    def q(p):
        return dds[min(len(dds) - 1, int(p * len(dds)))] * 100
    return {"p50": q(0.50), "p90": q(0.90), "p95": q(0.95), "p99": q(0.99),
            "prob_ge_25": sum(1 for d in dds if d >= 0.25) / len(dds) * 100,
            "prob_ge_35": sum(1 for d in dds if d >= 0.35) / len(dds) * 100,
            "prob_ge_40": sum(1 for d in dds if d >= 0.40) / len(dds) * 100}


out = {}

VARIANTS = [
    ("V0_live", Cfg(entry_mode="live")),
    ("V0_live_2x_fee_slip", Cfg(entry_mode="live", fee_side=0.0010, slip_side=0.0020)),
    ("V1_heat_6pct", Cfg(entry_mode="live", heat_cap=0.06)),
    ("V1_heat_7_5pct", Cfg(entry_mode="live", heat_cap=0.075)),
    ("V1_heat_9pct", Cfg(entry_mode="live", heat_cap=0.09)),
    ("V2_throttle_12_20", Cfg(entry_mode="live", dd_throttle=True)),
    ("V2_throttle_10_18_soft", Cfg(entry_mode="live", dd_throttle=True, throttle_d1=0.10, throttle_d2=0.18, throttle_m1=0.70, throttle_m2=0.40)),
    ("V3_breaker35_core0", Cfg(entry_mode="live", breaker_dd=0.35, breaker_core_mult=0.0)),
    ("V3_breaker35_keep", Cfg(entry_mode="live", breaker_dd=0.35, breaker_core_mult=1.0)),
    ("V4_heat6_throttle", Cfg(entry_mode="live", heat_cap=0.06, dd_throttle=True)),
    ("V5_throttle_2x_fee", Cfg(entry_mode="live", dd_throttle=True, fee_side=0.0010, slip_side=0.0020)),
]

WINDOWS = [
    ("MAIN34_17_26", main34, "2017-01-01", "2026-12-31"),
    ("HYB27_00_26", hybrid, "2000-01-01", "2026-12-31"),
    ("HYB27_OOS_00_16", hybrid, "2000-01-01", "2016-12-31"),
]

for wname, names, a, b in WINDOWS:
    for vname, cfg in VARIANTS:
        r = run(pool(names), qqq, regimes, spy63, cfg, a, b)
        m = metrics(r)
        tag = f"{wname}|{vname}"
        out[tag] = m
        print(tag, "CAGR %.1f DD %.1f Calmar %.2f Sort %.2f Ulcer %.1f UWm %.1f trips %d" % (
            m["cagr_pct"], m["maxdd_pct"], m["calmar"], m["sortino"], m["ulcer"], m["maxuw_months"], m["trips"]), flush=True)
        if vname in ("V0_live", "V2_throttle_12_20", "V1_heat_6pct"):
            bt = boot_dd(r["rets"])
            out[tag + "|boot"] = bt
            print("   boot", {k: round(v, 1) for k, v in bt.items()}, flush=True)

json.dump(out, open(os.path.join(os.path.dirname(__file__), "variants.json"), "w"), indent=1)
print("saved")
