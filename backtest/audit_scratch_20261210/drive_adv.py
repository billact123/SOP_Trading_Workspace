import json
import math
import os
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
tradable = sorted([s for s, t in tags.items() if s != "VIX"])

def pool(names):
    return [syms[s] for s in names if s in syms]

# ---- PIT universe: annual reconstitution, causal (data seen only up to that date)
def build_pit(mode, topn=34):
    years = sorted({b["year"] for b in qqq.bars})
    pit = {}
    for y in years:
        ds_start = f"{y}-01-02"
        scored = []
        for sym in tradable:
            s = syms[sym]
            idx = None
            for i, b in enumerate(s.bars):
                if b["date"] <= ds_start:
                    idx = i
                else:
                    break
            if idx is None or idx < 260:
                continue
            if mode == "liq":
                dv = sum(s.close[j] * s.vol[j] for j in range(idx - 62, idx + 1)) / 63.0
                scored.append((dv, sym))
            else:
                mom = s.close[idx] / s.close[idx - 126] - 1.0
                dv = sum(s.close[j] * s.vol[j] for j in range(idx - 62, idx + 1)) / 63.0
                if dv < 5e6:
                    continue
                scored.append((mom, sym))
        scored.sort(reverse=True)
        allowed = {s for _, s in scored[:topn]}
        pit[y] = allowed
    # expand to date -> set
    full = {}
    for b in qqq.bars:
        full[b["date"]] = pit.get(b["year"], set())
    return full

pit_liq = build_pit("liq")
pit_mom = build_pit("mom")

VARIANTS = [
    ("A_live", Cfg(entry_mode="live")),
    ("B_pit_liq", Cfg(entry_mode="live", pit_universe=pit_liq)),
    ("B_pit_mom", Cfg(entry_mode="live", pit_universe=pit_mom)),
    ("C_reg2_only", Cfg(entry_mode="live", )),
    ("D_trail3_0", Cfg(entry_mode="live", dc_trail_atr=3.0)),
    ("E_trail4_0", Cfg(entry_mode="live", dc_trail_atr=4.0)),
    ("F_risk1_0", Cfg(entry_mode="live", risk_pct=0.010)),
    ("G_risk2_0", Cfg(entry_mode="live", risk_pct=0.020)),
    ("H_risk1_2", Cfg(entry_mode="live", risk_pct=0.012)),
    ("I_risk1_8", Cfg(entry_mode="live", risk_pct=0.018)),
]

WINDOWS = [
    ("MAIN34_17_26", main34, "2017-01-01", "2026-12-31"),
    ("HYB27_00_26", hybrid, "2000-01-01", "2026-12-31"),
    ("HYB27_OOS_00_16", hybrid, "2000-01-01", "2016-12-31"),
]

out = {}
for wname, names, a, b in WINDOWS:
    for vname, cfg in VARIANTS:
        if vname == "C_reg2_only":
            # emulate regime==2-only by editing regimes for this run
            reg2 = {k: (2 if v == 2 else 1) for k, v in regimes.items()}
            r = run(pool(names), qqq, reg2, spy63, cfg, a, b)
        else:
            r = run(pool(names), qqq, regimes, spy63, cfg, a, b)
        m = metrics(r)
        tag = f"{wname}|{vname}"
        out[tag] = m
        print(tag, "CAGR %.1f DD %.1f Calmar %.2f Sort %.2f Ulcer %.1f UWm %.1f trades %d" % (
            m["cagr_pct"], m["maxdd_pct"], m["calmar"], m["sortino"], m["ulcer"], m["maxuw_months"], m["trades"]), flush=True)

json.dump(out, open(os.path.join(os.path.dirname(__file__), "adv.json"), "w"), indent=1)
print("saved")
