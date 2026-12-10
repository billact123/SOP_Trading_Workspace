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

def pool(names):
    return [syms[s] for s in names if s in syms]

main34 = sorted([s for s, t in tags.items() if "main34" in t and s != "VIX"])
hybrid = sorted([s for s, t in tags.items() if ("main34" in t or "legacy2000" in t) and s != "VIX"])
crashmix = sorted([s for s, t in tags.items() if ("main34" in t or "crashed19" in t) and s != "VIX"])
indep = sorted([s for s, t in tags.items() if "indep34" in t and s != "VIX"])

print("counts", len(main34), len(hybrid), len(crashmix), len(indep), flush=True)

out = {}
scen = [
    ("MAIN34_cert_17_26", main34, "2017-01-01", "2026-12-31", Cfg(entry_mode="cert")),
    ("MAIN34_live_17_26", main34, "2017-01-01", "2026-12-31", Cfg(entry_mode="live")),
    ("HYB27_cert_00_26", hybrid, "2000-01-01", "2026-12-31", Cfg(entry_mode="cert")),
    ("HYB27_live_00_26", hybrid, "2000-01-01", "2026-12-31", Cfg(entry_mode="live")),
    ("HYB27_cert_00_16", hybrid, "2000-01-01", "2016-12-31", Cfg(entry_mode="cert")),
    ("HYB27_live_00_16", hybrid, "2000-01-01", "2016-12-31", Cfg(entry_mode="live")),
    ("CRASHMIX_cert_17_26", crashmix, "2017-01-01", "2026-12-31", Cfg(entry_mode="cert")),
    ("CRASHMIX_live_17_26", crashmix, "2017-01-01", "2026-12-31", Cfg(entry_mode="live")),
    ("INDEP34_cert_17_26", indep, "2017-01-01", "2026-12-31", Cfg(entry_mode="cert")),
    ("INDEP34_cert_00_26", indep, "2000-01-01", "2026-12-31", Cfg(entry_mode="cert")),
]

for name, names, a, b, cfg in scen:
    r = run(pool(names), qqq, regimes, spy63, cfg, a, b)
    m = metrics(r)
    out[name] = m
    print(name, json.dumps({k: round(v, 2) if isinstance(v, float) else v for k, v in m.items()}), flush=True)

json.dump(out, open(os.path.join(os.path.dirname(__file__), "baseline_cert_vs_live.json"), "w"), indent=1)
print("saved")
