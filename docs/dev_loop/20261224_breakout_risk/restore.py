"""事后固定的单项恢复对照。与最初五项分开登记。"""
import argparse
import json
from collections import defaultdict
from dataclasses import replace
from statistics import fmean

from study import HERE, POOLS, archive, b, check, cr, curve, diff, forks, gates, stats, us_replay
from run_exp_independent_three import attribution

OUT = HERE/"restore.json"


def ledger(ctx, run):
    """独立重建全部现金流。保留同日 QQQ 先卖后买以及恢复当日即退出。"""
    cfg = ctx["cfg"]
    slip, fee = cfg.slip_side, cfg.fee_side
    flows, events = defaultdict(float), defaultdict(list)
    for d, q in run["core_orders"]:
        z = ctx["qqq"]
        price = z.bars[z.by_date[d]]["open"]*(1+slip if q>0 else 1-slip)
        events[d].append(("QQQUSDT", q, price))
    for d, sym, _, px, notional, _ in run["_entries"]:
        events[d].append((sym, notional/px, px))
    for x in run["extras"]:
        events[x["date"]].append((x["sym"], x["qty"], x["buy"]))
    for t in run["_trade_log"]:
        events[t["end"]].append((t["sym"], -t["qty"], t["exit"]))
    cash, error = 10000., 0.
    qty, cost = defaultdict(float), defaultdict(float)
    for d, eq, idle in zip(run["_dates"],run["_eq"],run["_idle_frac"],strict=True):
        for sym, q, px in events[d]:
            flows[d] -= q*px+abs(q)*px*fee
            if q > 0:
                cost[sym] = (qty[sym]*cost[sym]+q*px)/(qty[sym]+q)
            qty[sym] += q
            check(qty[sym] >= -1e-7, "持仓为负")
            if abs(qty[sym]) < 1e-8:
                del qty[sym]
        cash += flows[d]
        check(cash >= -1e-6, "现金为负")
        value = cash
        for sym, amount in qty.items():
            z = ctx["qqq"] if sym == "QQQUSDT" else ctx["by"][sym]
            value += amount*(z.close[z.by_date[d]] if d in z.by_date else cost[sym])
        error = max(error,abs(eq-value),abs(cash-eq*idle))
    check(error<1e-5, f"现金与持仓重建误差 {error}")
    return error


def measure(ctx, run):
    trades = {(t["start"], t["sym"]): t for t in run["_trade_log"]}
    values, exposure = [], []
    for extra in run["extras"]:
        x = trades.get((extra["start"],extra["sym"]))
        if x:
            fee = run["_cfg"].fee_side
            values.append(100*(x["exit"]*(1-fee)-extra["buy"]*(1+fee))*extra["qty"]/extra["equity"])
            exposure.append((x["reason"], x["net"]))
    return dict(**curve(run,252.), closed=len(trades), trips=run["trips"],
                win_pct=100*fmean(t["net"]>0 for t in trades.values()),
                daily_risk_pct=run["daily_risk_pct"], eligible=len(run["recovery"]), fills=len(run["extras"]),
                extra_leg_pp=stats(values), gap_count=sum(tag=="SL_GAP" for tag,_ in exposure),
                combined_loss=sum(net<0 for _,net in exposure), ledger_error=ledger(ctx,run))


def run_pair(data, pool, slip, **args):
    ctx = forks.prepare_pool_ctx(data, pool, **args)
    ctx["cfg"] = replace(ctx["cfg"],slip_side=slip)
    a, v = (us_replay(ctx, mode=mode) for mode in ("BASE","RESTORE"))
    oracle = b.us_run(data, pool, b.BASE_A1, slip_side=slip, **args)
    b.exact_curve(oracle,a,idle="_idle_frac")
    check(oracle["_entries"] == a["_entries"], "原单未对齐")
    check(len({(x["sym"],x["start"]) for x in v["extras"]}) == len(v["extras"]), "重复恢复")
    wc = b.winner_check(a,v)
    x,y = measure(ctx,a),measure(ctx,v)
    return a, v, dict(base=x,test=y,delta=diff(y,x),winner_loss_pct=100*wc["loss"],
                      trades=v["extras"],top=[dict(sym=w["sym"],date=w["start"],
                      base=100*w["base"],test=100*w["by_engine"]["A"]) for w in wc["windows"]])


def calculate():
    check(archive.verify_inputs()==142, "归档不一致")
    data = cr.load_all_clean_us_data()
    crypto, _ = b.crypto_accounts(b.ref.load_crypto_bundle())
    results = {}
    for bp in (5,15):
        slip = bp/10000
        record = results[str(bp)] = dict(full={},joint={},cuts={})
        for name,pool in POOLS.items():
            a,v,z = run_pair(data,pool,slip)
            record["full"][name] = z
            if name == "PIT":
                for last in ("2012-12-31","2022-06-30"):
                    data_cut = cr.load_all_clean_us_data(max_date_inclusive=last)
                    short_ctx = forks.prepare_pool_ctx(data_cut,pool,end=last)
                    short_ctx["cfg"] = replace(short_ctx["cfg"],slip_side=slip)
                    cut = us_replay(short_ctx,mode="RESTORE")
                    n=len(cut["_eq"])
                    for k in ("_eq","_dates","_idle_frac"):
                        check(v[k][:n] == cut[k], "截断净值偏移")
                    check([x for x in v["extras"] if x["date"]<=last]==cut["extras"], "截断恢复成交偏移")
                    check([x for x in v["_entries"] if x[0]<=last]==cut["_entries"], "截断入场偏移")
                    record["cuts"][last]=dict(n=n, max_abs_eq_diff=0., restores=len(cut["extras"]))
        for term,start in b.TERMS.items():
            leg=crypto[term][1]
            for name in ("Q4","PIT"):
                a,v,z=run_pair(data, POOLS[name],slip,start=start,end=b.END)
                ja,jv = b.joint(a,leg,start),b.joint(v,leg,start)
                x = dict(**curve(ja),rebals=ja["rebal_count"])
                y = dict(**curve(jv),rebals=jv["rebal_count"])
                audit = attribution(ja,jv)
                check(audit["baseline_days"]==audit["frozen_days"],"固定划转日有遗漏")
                record["joint"][name+"_"+term]=dict(base=x,test=y,delta=diff(y,x),us=z,attribution=audit)
        record["gates"]=gates(record["joint"])
    reasons=[]
    for key, rec in results.items():
        if rec["gates"]["attack_fail"] and rec["gates"]["defense_fail"]:
            reasons.append(key+" 基点情景双轨首关未过")
        if max(s["winner_loss_pct"] for s in rec["full"].values())>5:
            reasons.append(key+" 基点情景超出头部损伤限制")
    results["experiment_registry"]=dict(total_trials=1,family="H1_DELAYED_RESTORE",post_hoc=True,
        reasons=reasons or ["事后初筛，未完成认证"],cost_scenarios=2)
    return results


if __name__=="__main__":
    p=argparse.ArgumentParser()
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument("--write",action="store_true")
    g.add_argument("--verify",action="store_true")
    opts=p.parse_args()
    data=calculate()
    s=json.dumps(data,sort_keys=True,indent=2,ensure_ascii=False,allow_nan=False)+"\n"
    if opts.write:
        OUT.write_text(s,encoding="utf-8",newline="\n")
    else:
        check(OUT.read_text(encoding="utf-8")==s,"恢复快照不一致")
    print("写入完成" if opts.write else "复算一致",data["experiment_registry"])
    for bp in ("5","15"):
        print(bp, data[bp]["gates"])
        for name,x in data[bp]["joint"].items():
            print(name,x["delta"],x["us"]["test"]["fills"])
