import json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
from us_engine import Cfg, load_all, macro_regimes, metrics, run, spy_r63_map

syms, tags, meta = load_all()
qqq, spy, vix = syms["QQQUSDT"], syms["SPYUSDT"], syms["VIX"]
regimes = macro_regimes(qqq, vix)
spy63 = spy_r63_map(spy)
main34 = sorted([s for s, t in tags.items() if "main34" in t and s != "VIX"])
hybrid = sorted([s for s, t in tags.items() if ("main34" in t or "legacy2000" in t) and s != "VIX"])
p = lambda n: [syms[s] for s in n if s in syms]

out = {}
for name, names, a, b in [("MAIN34", main34, "2017-01-01", "2026-12-31"), ("HYB27", hybrid, "2000-01-01", "2026-12-31")]:
    r = run(p(names), qqq, regimes, spy63, Cfg(entry_mode="live"), a, b)
    m = metrics(r)
    out[name] = m
    print("==", name, "CAGR %.1f DD %.1f" % (m["cagr_pct"], m["maxdd_pct"]))
    print("  top5 pnl share:", m["top5"], " top2:", round(m["top2_pnl_share_pct"], 1))
    print("  by engine:", m["pnl_by_eng"], " win_rate %.1f" % m["win_rate_pct"])
    print("  yearly:", {k: round(v, 1) for k, v in m["yearly"].items()})

# 剔除最强两只标的重跑
for name, names, a, b in [("MAIN34_ex_top2", main34, "2017-01-01", "2026-12-31"), ("HYB27_ex_top2", hybrid, "2000-01-01", "2026-12-31")]:
    top2 = [s for s, _ in out[name.split("_ex")[0]]["top5"][:2]]
    keep = [s for s in names if s not in top2]
    r = run(p(keep), qqq, regimes, spy63, Cfg(entry_mode="live"), a, b)
    m = metrics(r)
    out[name] = m
    print("==", name, "exclude", top2, "CAGR %.1f DD %.1f Calmar %.2f" % (m["cagr_pct"], m["maxdd_pct"], m["calmar"]))

json.dump(out, open(os.path.join(os.path.dirname(__file__), "concentration.json"), "w"), indent=1, ensure_ascii=False)
