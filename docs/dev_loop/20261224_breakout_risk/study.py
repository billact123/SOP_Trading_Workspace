"""旧突破失守、首小时承接与 H1 新仓风险。纯本地复算。"""
import argparse
import json
import math
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timezone
from statistics import fmean, median
from types import FunctionType
from uuid import uuid4

from equity import HERE, archive, b, check, cr, failed, forks, legacy, us_replay

m = archive.minute
OUT = HERE / "results.json"
POOLS = {"Q4": b.Q4, "PIT": b.PIT, "LEGACY": b.LEGACY, "CRASHED": "CRASHED_50"}
MODES = ("BASE", "RETRY", "RAMP", "FUNDED")


def local_fn(fn, **updates):
    check(all(k in fn.__code__.co_names for k in updates), "回放接口已变化")
    copy = FunctionType(fn.__code__, dict(fn.__globals__, **updates), fn.__name__,
                        fn.__defaults__, fn.__closure__)
    copy.__kwdefaults__ = fn.__kwdefaults__
    return copy


def curve(r, annual=365.25):
    s = cr.summarize_curve(r["_dates"], r["_eq"], bars_per_year=annual)
    return {k: s[k] for k in ("cagr_pct", "maxdd_pct", "sharpe", "calmar", "maxuw_months")}


def diff(a, base):
    return {k: a[k]-base[k] for k in ("cagr_pct", "maxdd_pct", "sharpe")}


def joint(us, crypto, start):
    j = b.joint(us, crypto, start)
    return dict(**curve(j), rebals=j["rebal_count"])


def stats(xs):
    if not xs:
        return dict(n=0)
    return dict(n=len(xs), positive=sum(x > 0 for x in xs),
                win_pct=100*fmean(x > 0 for x in xs), mean=fmean(xs), median=median(xs))


def traits(net, started, target, tagged, peak):
    return dict(net=net, cold=net < 0 and not started, target=target, tag=tagged, peak=peak)


def profile(rows):
    top = sorted(rows, key=lambda x: -x["net"])[:math.ceil(len(rows)*.05)]
    def group(sub):
        return dict(**stats([r["net"] for r in sub]), cold=sum(r["cold"] for r in sub),
                    cold_loss_abs=sum(-r["net"] for r in sub if r["cold"]),
                    reached_3=sum(r["peak"] >= 3 for r in sub))
    target = [r for r in rows if r["target"]]
    return dict(all=group(rows), target=group(target), tagged=group([r for r in target if r["tag"]]),
                other=group([r for r in target if not r["tag"]]),
                top=len(top), tagged_top=sum(r["tag"] for r in top))


def us_traits(ctx, run):
    dates = {(s, a): sig for a, s, _, _, _, sig in run["_entries"]}
    rows = []
    for t in run["_trade_log"]:
        s, a = t["sym"], t["start"]
        z = ctx["by"][s]
        i, j, k = (z.by_date[d] for d in (dates[s, a], a, t["end"]))
        dist = t["entry"]-(z.close[i]-2*z.atr14[i])
        check(i < j < k and dist > 0, "美股索引异常")
        peak = max([0.]+[(v-t["entry"])/dist for v in z.close[j:k]])
        rows.append(traits(100*t["net"]/t["equity"], peak >= 1, True, failed(z.close, z.hh40, i), peak))
    return profile(rows)


def us_pair(ctx, base, run, full=True):
    ma, mb = base["_entry_meta"], run["_entry_meta"]
    ids = set(ma) & set(mb)
    wc = b.winner_check(base, run)
    row = dict(**curve(run, 252.), trips=run["trips"], daily_risk_pct=run["daily_risk_pct"],
               omitted=len(set(ma)-ids), added=len(set(mb)-ids),
               suppressed_signals=len(run["rejected"]), winner_loss_pct=100*wc["loss"],
               avg_risk_per_fill_pct=fmean(x["realized_risk_pct"] for x in mb.values()),
               reduced=sum(x["change"] > 1e-12 for x in mb.values()),
               raised=sum(x["change"] < -1e-12 for x in mb.values()),
               planned_saved_pp=100*sum(max(0., x["change"]) for x in mb.values()),
               planned_added_pp=100*sum(max(0., -x["change"]) for x in mb.values()))
    if full:
        row["profile"] = us_traits(ctx, run)
        row["top"] = [dict(sym=x["sym"], date=x["start"], baseline=100*x["base"],
                           candidate=100*x["by_engine"]["A"]) for x in wc["windows"]]
    return row


def attribution(ctx, run):
    """每次只恢复当笔风险。正数表示 H1 较好，负数表示恢复更好。"""
    dates = {v: i for i, v in enumerate(run["_dates"])}
    trades = sorted(run["_trade_log"], key=lambda t: -t["net"]/t["equity"])
    impacts = []
    for rank, t in enumerate(trades):
        key = t["start"], t["sym"]
        meta = run["_entry_meta"][key]
        if meta["hard"] == 1.:
            continue
        i, j = dates[t["start"]], dates[t["end"]]
        part = dict(ctx, dates=ctx["dates"][:j+1])
        args = dict(start_di=i, init_state=run["_snapshots"][i])
        same = us_replay(part, **args)
        check(same["_eq"] == run["_eq"][i:j+1], "快照恢复错误")
        changed = us_replay(part, restore=key, **args)
        check(changed["_entry_meta"][key]["mult"] == 1., "恢复未生效")
        closed = next(x for x in changed["_trade_log"] if (x["start"], x["sym"]) == key)
        check(closed["end"] == t["end"], "同笔退出日期变化")
        impacts.append(dict(date=t["start"], sym=t["sym"], hard=meta["hard"], dd=meta["dd"],
                            top=rank < math.ceil(.05*len(trades)),
                            direct_pp=100*(t["net"]/t["equity"]-closed["net"]/closed["equity"]),
                            account_pp=100*(same["_eq"][-1]/changed["_eq"][-1]-1)))
    def summary(xs):
        ans = dict(top=sum(x["top"] for x in xs))
        for key in ("direct_pp", "account_pp"):
            vals = [x[key] for x in xs]
            protected = [v for v in vals if v > 1e-9]
            missed = [-v for v in vals if v < -1e-9]
            ans[key] = dict(**stats(vals), protected=len(protected), missed=len(missed),
                            protected_avg=fmean(protected) if protected else None,
                            missed_avg=fmean(missed) if missed else None)
        return ans
    trades_by_key = {(t["start"], t["sym"]):t for t in trades}
    observed = []
    for x in impacts:
        key = x["date"], x["sym"]
        rec = run["recovery"].get(key)
        if not rec:
            continue
        t = trades_by_key[key]
        check(key[0] < rec["date"] <= t["end"], "恢复时间超出持有窗口")
        net = 100*(t["exit"]*(1-ctx["cfg"].fee_side)/rec["cost"]-1)
        observed.append(dict(**rec, sym=key[1], entry=key[0], end=t["end"], top=x["top"],
                             remaining_pct=net))
    recovery = dict(rows=observed, top=sum(x["top"] for x in observed),
                    remaining_pct=stats([x["remaining_pct"] for x in observed]),
                    ex_top_pct=stats([x["remaining_pct"] for x in observed if not x["top"]]))
    return dict(recovery=recovery, all=summary(impacts), first=summary([x for x in impacts if x["hard"] == .65]),
                deep=summary([x for x in impacts if x["hard"] == .35]),
                ex_top=summary([x for x in impacts if not x["top"]]), rows=impacts)


def crypto_pair(bundle, early):
    coins = bundle["coins_oos" if early else "coins_main"][40]
    closes = {s: [x.close for x in z.b4h] for s, z in coins.items()}
    ends = {s: {x.close_ms: i for i, x in enumerate(z.b4h)} for s, z in coins.items()}
    rejected = []
    def signal(cd, i, *args):
        o = legacy.crypto_signal(cd, i, *args)
        if o and o.eng == "DC" and o.d == 1 and failed(closes[cd.sym], cd.hh, i):
            rejected.append((cd.sym, o.time))
            return None
        return o
    base = legacy.crypto_run(bundle, oos=early)
    test = local_fn(legacy.crypto_run, crypto_signal=signal)(bundle, oos=early)
    oracle = archive.crypto_account(bundle, early)
    check(base["_eq"] == oracle["_eq"] and base["_free_frac"] == oracle["_free_frac"], "加密账本不符")
    def measure(run):
        rows = []
        for t in run["_trade_log"]:
            s = t["sym"]
            target = t["eng"] == "DC" and t["d"] == 1
            j = coins[s].idx4h[t["start"]]
            k = ends[s][t["end"]]
            i = j-1
            peak = 0.
            if t["eng"] == "DC":
                ent = coins[s].b4h[j].open
                dist = t["d"]*(ent-closes[s][i])+2*coins[s].atr14[i]
                check(dist > 0, "加密风险距离异常")
                peak = max([0.]+[t["d"]*(c-ent)/dist for c in closes[s][j:k]])
            tagged = target and failed(closes[s], coins[s].hh, i)
            check(not (run is test and tagged), "已过滤信号仍成交")
            row = traits(100*t["net"]/t["equity"], peak >= 1, target, tagged, peak)
            if t["eng"] == "V6":
                row["cold"] = False
            rows.append(row)
        return dict(**curve(run), trips=run["trips"], profile=profile(rows))
    changes = defaultdict(list)
    for t, s, d, eng, value, equity in test["_journal"].changes:
        changes[s, d, eng].append((t, value/equity))
    top = sorted(base["_trade_log"], key=lambda x: -x["net"]/x["equity"])[:math.ceil(base["trades"]*.05)]
    original = sum(x["net"]/x["equity"] for x in top)
    retained = sum(v for x in top for t, v in changes[x["sym"], x["d"], x["eng"]] if x["start"] <= t <= x["end"])
    return base, test, dict(base=measure(base), test=measure(test), rejected=len(rejected),
                            winner_loss_pct=100*(1-retained/original))


def weak(rows, d, boundary):
    check(len(rows) == 60, "只接收已完成首小时")
    return (sum(d*(bar.close-boundary) > 0 for bar in rows) <= 30
            and d*(rows[-1].close-boundary) <= 0)


def minute_rule(rows, d, boundary, sl, slip):
    """只有前 60 根收完才决策。第 60 分钟开盘跳过止损按止损单处理。"""
    if any((x.low <= sl if d > 0 else x.high >= sl) for x in rows[:60]):
        return None
    if not weak(rows[:60], d, boundary):
        return None
    price = rows[60].open
    if d*(price-sl) <= 0:
        return None
    return price*(1-d*slip/10000)


def run_minute(market, slip, active):
    early, capital = set(), {}
    def open_trade(sig, fill, equity, mult, available):
        capital[sig] = equity
        return m.open_trade(sig, fill, equity, mult, available)
    def advance(data, p, t, bar, atr, run):
        s = p.sig
        if active and t == s.entry_ms and s.eng == "DC":
            cd = data.coins[s.sym]
            bound = cd.hh_dc[s.index] if s.d > 0 else cd.ll_dc[s.index]
            rows = data.windows[s.sym][t]
            ex = minute_rule(rows, s.d, bound, p.sl, slip)
            if ex is not None:
                early.add(s)
                p.exit_ms = t+60*m.MINUTE
                p.exit_px = ex
                times, rates = data.funding[s.sym]
                fund = s.d*p.notional*sum(rates[bisect_right(times, p.entry_ms):bisect_right(times, p.exit_ms)])
                fee = p.qty*(p.fill.price*p.fill.fee+ex*.0005)
                run.fund += fund
                run.fee += fee
                p.pnl = s.d*p.qty*(ex-p.fill.price)-fee-fund
                return
        m.advance(data, p, t, bar, atr, run)
    cfg = m.Config(m.TAKER, slip=slip, stop=20)
    r = local_fn(m.simulate, advance=advance, open_trade=open_trade)(market, cfg)
    r.capital = capital
    check(abs(r.equity[-1]-10000-sum(p.pnl for p in r.trades.values())) < 1e-5, "分钟净值未闭合")
    return r, early


def as_leg(r):
    return dict(_dates=r.dates, _eq=r.equity, _free_frac=r.free)


def minute_experiment(market, slip, legs):
    base, _ = run_minute(market, slip, False)
    test, exits = run_minute(market, slip, True)
    plain = m.simulate(market, base.cfg)
    check(plain.equity == base.equity and plain.trades == base.trades, "分钟基线不一致")
    def measure(r):
        q = m.summary(r)
        leg = as_leg(r)
        return dict(**curve(leg), trades=q["trades"], win_pct=q["win_pct"], trips=q["trips"],
                    joint={k: joint(v, leg, b.TERMS["59"]) for k, v in legs.items()})
    groups = defaultdict(list)
    original, early_sl = set(), 0
    for s, p in base.trades.items():
        if not p.exit_ms or s.eng != "DC":
            continue
        cd = market.coins[s.sym]
        bound = cd.hh_dc[s.index] if s.d > 0 else cd.ll_dc[s.index]
        rows = market.windows[s.sym][s.entry_ms]
        if p.exit_ms < s.entry_ms+60*m.MINUTE:
            early_sl += 1
            continue
        ex = minute_rule(rows, s.d, bound, s.sl, slip)
        if ex is None:
            continue
        original.add(s)
        times, rates = market.funding[s.sym]
        a = bisect_right(times, s.entry_ms)
        z = bisect_right(times, s.entry_ms+60*m.MINUTE)
        ret = 10000*(s.d*(ex-p.fill.price)/p.fill.price-.0005*(1+ex/p.fill.price)-s.d*sum(rates[a:z]))
        gain = ret-p.net_bp
        if s in exits:
            check(abs(test.trades[s].net_bp-ret)<1e-6, "逐笔提前退出对账错误")
        peak = max([0.]+[s.d*(bar.close-p.fill.price)/(s.d*(p.fill.price-s.sl))
                         for bar in cd.bars[s.index+1:s.index+1+(p.exit_ms-s.entry_ms)//14400000] if bar.close_ms < p.exit_ms])
        for label in ("all", "long" if s.d == 1 else "short"):
            groups[label].append((s.entry_ms, gain, p.net_bp, ret, peak))
    def summarize(rows):
        values = [r[1] for r in rows]
        years = defaultdict(list)
        for t, edge, *_ in rows:
            years[datetime.fromtimestamp(t/1000, timezone.utc).year].append(edge)
        return dict(**stats(values), annual_mean_bp={k:fmean(v) for k,v in years.items()},
                    cold=sum(r[2] < 0 and r[4] < 1 for r in rows), winner=sum(r[2] > 0 for r in rows),
                    flipped_loss=sum(r[2] > 0 >= r[3] for r in rows), flipped_win=sum(r[2] <= 0 < r[3] for r in rows))
    top = sorted((s for s, p in base.trades.items() if p.exit_ms),
                 key=lambda s: -base.trades[s].pnl/base.capital[s])
    top = top[:math.ceil(.05*len(top))]
    original_top = sum(base.trades[s].pnl/base.capital[s] for s in top)
    new_top = sum(test.trades[s].pnl/test.capital[s] for s in top if s in test.trades)
    common = set(base.trades) & set(test.trades)
    return dict(base=measure(base), test=measure(test), count=len(exits), before_hour_stop=early_sl,
                base_only=len(base.trades)-len(common), test_only=len(test.trades)-len(common),
                matched_rule=len(exits & original), top_tagged=len(original & set(top)), top=len(top),
                matched_winner_loss_pct=100*(1-new_top/original_top),
                edges={k:summarize(v) for k,v in groups.items()}), (base,test)


def gates(rows):
    attack, defense = [], []
    for k, item in rows.items():
        short = k.endswith("_59")
        x, y = item["delta"]["cagr_pct"], item["delta"]["maxdd_pct"]
        if x < (.30 if short else 0.) or (short and y > .20):
            attack.append(k)
        if x < -.30 or y > (-1. if short else -.50):
            defense.append(k)
    return dict(attack_fail=attack, defense_fail=defense)


def check_prefix(full, short, last):
    n = sum(x <= last for x in full["_dates"])
    check(n and full["_dates"][:n] == short["_dates"] and
          full["_eq"][:n] == short["_eq"], "日历或净值截断偏移")
    if "_entries" in full:
        check([r for r in full["_entries"] if r[0] <= last] == short["_entries"], "美股入场变化")
        check([r for r in full["_trade_log"] if r["end"] <= last] == short["_trade_log"], "美股离场变化")
        check(full["_idle_frac"][:n] == short["_idle_frac"], "闲置比例偏移")
    else:
        count = len(short["_times"])
        check(full["_times"][:count] == short["_times"] and
              full["_4h_eq"][:count] == short["_4h_eq"] and
              full["_free_frac"][:n] == short["_free_frac"], "加密柱级截断偏移")
    return dict(days=n, max_abs_eq_error=0.)


def cut_checks(us_runs, crypto, minute_runs):
    results = {}
    for cutoff in ("2012-12-31", "2022-06-30"):
        data = cr.load_all_clean_us_data(max_date_inclusive=cutoff)
        ctx = forks.prepare_pool_ctx(data, b.PIT, end=cutoff)
        results[cutoff] = {}
        for mode in MODES:
            short = us_replay(ctx, mode=mode, capture_snapshots=mode=="BASE")
            results[cutoff][mode] = check_prefix(us_runs[mode], short, cutoff)
            visible = {k: v for k, v in us_runs[mode]["recovery"].items() if v["date"] <= cutoff}
            check(visible == short["recovery"], "恢复标记使用了未来信息")
    for cutoff in ("2023-06-30", "2024-12-31"):
        folder = HERE / ("cut_"+uuid4().hex)
        folder.mkdir()
        try:
            end, removed = m.truncate_copy(folder, cutoff)
            market = m.load_market(folder)
            bars = {k: z.bars for k, z in market.coins.items()}
            day = cr.agg_utc_1d(bars["BTCUSDT"])
            coins = {s: cr.CleanCoinData(s, series, day, dc_len=40) for s, series in bars.items() if series}
            partial = dict(coins_main={40:coins}, btc_atrp_main=market.btc, funding_main=market.funding)
            pair = crypto_pair(partial, False)
            results[cutoff] = dict(removed=removed,
                crypto=[check_prefix(crypto[i], pair[i], cutoff) for i in range(2)],
                minute=[m.compare_prefix(full, run_minute(market, 5, bool(i))[0], end)
                        for i, full in enumerate(minute_runs)])
        finally:
            for csv in folder.glob("*.csv"):
                csv.unlink()
            folder.rmdir()
    return results


def calculate():
    inputs = archive.verify_inputs()
    data = cr.load_all_clean_us_data()
    bundle = b.ref.load_crypto_bundle()
    main = crypto_pair(bundle, False)
    early = crypto_pair(bundle, True)
    cryptos = {"59": main[:2], "89": [legacy.splice(early[i], main[i]) for i in range(2)]}
    main_full = {}
    out = dict(inputs=inputs, us={}, joint=defaultdict(dict), minute={},
               crypto=dict(main=main[2], early=early[2]))
    for name, pool in POOLS.items():
        ctx = forks.prepare_pool_ctx(data, pool)
        runs = {mode:us_replay(ctx, mode=mode, capture_snapshots=mode=="BASE") for mode in MODES}
        a = runs["BASE"]
        b.check_us(b.reference_us(data, pool, b.BASE_A1), a)
        if name == "PIT":
            main_full = runs
        out["us"][name] = dict(attribution=attribution(ctx, a),
            accounts={mode:dict(**us_pair(ctx, a, run), ledger_error=forks.check_us_ledger(run, data))
                      for mode, run in runs.items()})
    legs = {}
    for term, start in b.TERMS.items():
        for name, pool in (("Q4", b.Q4), ("PIT", b.PIT)):
            ctx = forks.prepare_pool_ctx(data, pool, start=start, end=b.END)
            runs = {mode:us_replay(ctx, mode=mode) for mode in MODES}
            a = runs["BASE"]
            b.check_us(b.reference_us(data, pool, b.BASE_A1, start=start, end=b.END), a)
            if term == "59":
                legs[name] = a
            crypto_base, crypto_var = cryptos[term]
            baseline = joint(a, crypto_base, start)
            for mode, us in dict(**runs, DC_RETRY=a).items():
                c = crypto_var if mode == "DC_RETRY" else crypto_base
                result = joint(us, c, start)
                out["joint"][mode][name+"_"+term] = dict(
                    joint=result, delta=diff(result, baseline), us=us_pair(ctx, a, us, False))
    market = m.load_market()
    for slip in (0, 5, 10):
        res, pair = minute_experiment(market, slip, legs)
        out["minute"][str(slip)] = res
        if slip == 5:
            minute_runs = pair
    out["audit"] = dict(windows=market.audit["windows"], exact=market.audit["exact"])
    out["cutoffs"] = cut_checks(main_full, main, minute_runs)
    trials = {}
    for mode in ("RETRY","RAMP","FUNDED","DC_RETRY"):
        worst = max(out["crypto"][s]["winner_loss_pct"] for s in ("main","early")) if mode=="DC_RETRY" else max(
            pool["accounts"][mode]["winner_loss_pct"] for pool in out["us"].values())
        gate = gates(out["joint"][mode])
        reasons = []
        if gate["attack_fail"] and gate["defense_fail"]:
            reasons.append("双池双期限进攻与防守首关均失败")
        if worst > 5:
            reasons.append("至少一池或一段原生赢家损伤超过 5%")
        trials[mode] = dict(**gate, worst_winner_loss_pct=worst, reasons=reasons or ["仅初筛，尚未完成全项认证"])
    trials["HOUR"] = dict(slips=[0,5,10], reasons=["缺早期分钟样本，只有短段，不能晋级"])
    out["post_hoc_note"] = "仅原路径事后描述恢复日之后的收益，未模拟额外订单与资金。"
    out["experiment_registry"] = dict(family="BREAKOUT_AND_H1", total_trials=5, trials=trials,
                                      minute_cost_scenarios=3, selection="冻结的五个单项，不组合，不回调阈值")
    return out


def main():
    parser = argparse.ArgumentParser()
    opt = parser.add_mutually_exclusive_group(required=True)
    opt.add_argument("--write", action="store_true")
    opt.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    data = calculate()
    s = json.dumps(data, allow_nan=False, ensure_ascii=False, indent=2, sort_keys=True)+"\n"
    if args.write:
        OUT.write_text(s, encoding="utf-8", newline="\n")
    else:
        check(OUT.read_text(encoding="utf-8") == s, "与本轮快照不一致")
    print("写入完成" if args.write else "复算一致", data["inputs"], "份输入", data["audit"], "截断", list(data["cutoffs"]))
    for mode, v in data["experiment_registry"]["trials"].items():
        print(mode, v)


if __name__ == "__main__":
    main()
