"""单一事后反证。使用局部函数命名空间，冻结所有原始回测模块。"""
import argparse
import json
import math
from statistics import fmean
from types import FunctionType, SimpleNamespace

from diagnose import b, check, ref, HERE

OUT = HERE / "shadow.json"


def near(z, i):
    gap = max(z.high[i-80:i-40])-z.close[i]
    return 0 < gap <= 2*z.atr14[i]


def variant(data, pool, enabled, **opts):
    rejected = []
    def filtered(z, i, date, *args):
        order = b.legacy.us_signal(z, i, date, *args)
        if enabled and order and order.score < .1 and near(z, i):
            rejected.append((order.sym, date))
            return None
        return order
    original = b.us_run
    lib = SimpleNamespace(**dict(vars(b.legacy), us_signal=filtered))
    replay = FunctionType(original.__code__, dict(original.__globals__, legacy=lib),
                          original.__name__, original.__defaults__, original.__closure__)
    replay.__kwdefaults__ = original.__kwdefaults__
    r = replay(data, pool, b.BASE_A1, **opts)
    if not enabled:
        b.check_us(b.reference_us(data, pool, b.BASE_A1, **opts), r)
    check(not (set(rejected) & {(s, d) for _, s, _, _, _, d in r["_entries"]}), "有被拦信号成交")
    r["rejected"] = sorted(rejected)
    return r


def metrics(r, us):
    x = ref.cr.summarize_curve(r["_dates"], r["_eq"], bars_per_year=252. if us else 365.25)
    out = {k: x[k] for k in ("cagr_pct", "maxdd_pct", "sharpe", "calmar", "maxuw_months")}
    if us:
        out.update(win_pct=100*fmean(t["net"] > 0 for t in r["_trade_log"]),
                   closed=r["trades"], trips=r["trips"], avg_risk_pct=100*r["diagnostics"]["avg_risk"])
    else:
        out["rebalances"] = r["rebal_count"]
    return out


def compare(base, test, us):
    x, y = metrics(base, us), metrics(test, us)
    out = dict(base=x, test=y, delta={k: round(y[k]-v, 6) for k, v in x.items()})
    if us:
        a, b1 = ({(d, s) for d, s, *_ in r["_entries"]} for r in (base, test))
        out.update(only_base=len(a-b1), only_candidate=len(b1-a), rejected=len(test["rejected"]),
                   winner_loss_pct=100*b.winner_check(base, test)["loss"])
    return out


def calculate():
    check(ref.verify_inputs() == 142, "输入不符")
    data = ref.cr.load_all_clean_us_data()
    cr, _ = b.crypto_accounts(ref.ref.load_crypto_bundle())
    out = dict(full={}, joint={}, legs={})
    union = set()
    spy = ref.cr.build_clean_spy_r63(data["SPYUSDT"])
    for pool in (*ref.POOLS, "CRASHED_50"):
        a, v = [variant(data, pool, flag) for flag in (False, True)]
        out["full"][pool] = compare(a, v, True)
        entry_map = {(s, start): date for start, s, _, _, _, date in a["_entries"]}
        direct, arrived = set(), {(s, start) for start, s, *_ in v["_entries"]}
        for t in a["_trade_log"]:
            z = data[t["sym"]]
            key = t["sym"], t["start"]
            date = entry_map[key]
            i = z.by_date[date]
            rs = z.close[i]/z.close[i-63]-1-spy[date] if math.isfinite(spy.get(date, math.nan)) else 0.
            if near(z, i) and rs < .10:
                direct.add(key)
                if pool in ref.POOLS:
                    union.add((t["sym"], date))
        check(not direct.intersection(arrived), "原始命中仍出现在成交簿")
        wc = b.winner_check(a, v)
        detail = []
        def trade_map(r):
            return {(t["sym"], t["start"]): t for t in r["_trade_log"]}
        ta, tv = trade_map(a), trade_map(v)
        def throttle(run, t):
            cfg = run["_cfg"]
            before = run["_dates"].index(t["start"])
            peak = max([10000.] + run["_eq"][:before])
            draw = (peak-t["equity"])/peak
            factor = cfg.r2 if draw >= cfg.d2 else cfg.r1 if draw >= cfg.d1 else 1.
            return dict(open_dd_pct=100*draw, h1=factor)
        for w in wc["windows"]:
            key = w["sym"], w["start"]
            reason = "同日仍入场" if key in arrived else "符合屏蔽条件" if key in direct else "后续路径变化"
            damage = (w["base"]-w["by_engine"]["A"])/wc["base"]*100
            def weight(t):
                return 100*t["entry"]*t["qty"]/t["equity"]
            detail.append(dict(sym=w["sym"], entry=w["start"], reason=reason, damage_pp=damage,
                               base_weight=weight(ta[key]), test_weight=weight(tv[key]) if key in tv else None,
                               base_state=throttle(a, ta[key]), test_state=throttle(v, tv[key]) if key in tv else None,
                               same_exit=key in tv and ta[key]["end"] == tv[key]["end"]))
        check(abs(sum(x["damage_pp"] for x in detail)-100*wc["loss"]) < 1e-8, "赢家归因未闭合")
        out["full"][pool].update(direct_closed=len(direct), top_windows=detail)
    out["unique_low_near_original_closed_three_pools"] = len(union)
    for term, start in b.TERMS.items():
        for label, pool in (("Q4", b.Q4), ("PIT", b.PIT)):
            key = label+"_"+term
            a, v = [variant(data, pool, flag, start=start, end=b.END) for flag in (False, True)]
            out["legs"][key] = compare(a, v, True)
            ja, jv = [b.joint(r, cr[term][1], start) for r in (a, v)]
            check([p[3:] for p in ja["_paired"]] == [p[3:] for p in jv["_paired"]], "加密腿变化")
            out["joint"][key] = compare(ja, jv, False)
    attack, defense = [], []
    for key, result in out["joint"].items():
        short = key.endswith("_59")
        d = result["delta"]
        if d["cagr_pct"] < (.30 if short else 0.) or (short and d["maxdd_pct"] > .20):
            attack.append(key)
        if d["cagr_pct"] < -.30 or d["maxdd_pct"] > (-1. if short else -.50):
            defense.append(key)
    out["experiment_registry"] = dict(total_trials=1, family="LOW_RS_NEAR_OLD_HIGH",
        post_hoc=True, attack_fail=attack, defense_fail=defense,
        reason="进攻与防守首关均未通过，停止" if attack and defense else "仅初筛，未完成认证")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true")
    group.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = calculate()
    text = json.dumps(result, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)+"\n"
    if args.write:
        OUT.write_text(text, encoding="utf-8", newline="\n")
    else:
        check(OUT.read_text(encoding="utf-8") == text, "对照结果不一致")
    print("写入完成" if args.write else "复核一致", result["experiment_registry"])
    for kind in ("full", "joint"):
        for label, res in result[kind].items():
            print(label, res["delta"])
