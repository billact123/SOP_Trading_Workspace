"""纯缠论互补研究认证。生成与核验都从原始文件独立回放，不使用已保存的候选证据。"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter, defaultdict
from dataclasses import asdict, is_dataclass, replace
from pathlib import Path
from unittest.mock import patch

if __package__:
    from . import chan_complement_engine as e, chan_complement_gates as h
else:
    import chan_complement_engine as e
    import chan_complement_gates as h

p, d, g, cr, require = e.prev, e.d, e.g, e.cr, e.require
SCHEMA = "chan_complement_phase3_v1"
RESULT = Path(__file__).with_name("results_chan_complement_phase3_cert.json")
US, CR = e.ref.US_POOLS, (e.CORE, e.OOS)
US_CUTS = ("2012-12-31", "2022-06-30")
CR_CUTS = ("2023-06-30 23:59", "2024-12-31 23:59", "2024-06-15 12:00")


def encode(x):
    if is_dataclass(x):
        return asdict(x)
    if isinstance(x, (set, frozenset)):
        return sorted(x)
    raise TypeError(type(x).__name__)


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":"), default=encode)


def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def matrix():
    points = {}
    for code, center in e.CENTERS.items():
        points[code] = center
        for i, point in enumerate(e.neighbors(center), 1):
            points[f"{code}/n{i:02d}"] = point
    require(len(points) == len(set(points.values())) == 42, "网格点数错误或重复")
    return points


def controls():
    for m in e.controls(e.CENTERS[e.C2]):
        yield f"FIXED_SCALE_{m.c.fixed_scale:.2f}", m
    fixed, = e.controls(e.CENTERS[e.C3])
    yield "FIXED_QTY", fixed
    yield "ZG_ONLY", replace(p.CENTERS[p.ZG], a1=True)


def stress_configs():
    for label, pool in g.POOLS.items():
        for fee, slip in ((5, 15), (10, 10)):
            yield f"{label}_{fee}+{slip}", pool, e.us_cfg(
                pool == e.PIT, fee_side=fee / 10000, slip_side=slip / 10000)
    yield "SL40", e.CORE, e.crypto_cfg(sl_slip=.004)
    yield "SL20+EX10", e.CORE, e.crypto_cfg(extra_all_exit_slip=.001)


def configuration():
    modules = [Path(__file__), *(Path(m.__file__) for m in
                (e, h, p, p.prior, p.chan, d, g, cr, e.ref)), Path(e.__file__).with_name("pure_chan_signals.py")]
    sources = {f.name: hashlib.sha256(f.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for f in modules}
    idx = d.block_indices(2159, **h.SAMPLING)
    return dict(base_ref="fcdd5d5", official_ref="d86ed30", official="BASE_A1",
                sources=sources, windows=e.WINDOWS, joint_windows=e.JOINT_WINDOWS,
                crises=e.ref.US_CRISIS_WINDOWS, sampling=h.SAMPLING, calendar=p.CALENDAR,
                indices_sha256=hashlib.sha256(idx.astype("<i4").tobytes()).hexdigest(),
                us={k: e.us_cfg(k == e.PIT) for k in US},
                crypto={k: e.crypto_cfg(k == e.OOS) for k in CR},
                raw=dict(qqq=e.us_cfg(raw=True), pit=e.us_cfg(True, True), crypto=e.crypto_cfg(raw=True)),
                stress={k: (pool, cfg) for k, pool, cfg in stress_configs()},
                leverage_basis=e.LEVERAGE_BASIS, centers=e.CENTERS, grid=matrix(),
                controls=dict(controls()), baselines=e.BASELINES, cutoffs=US_CUTS + CR_CUTS,
                accounting=dict(annual_us=252., annual_joint_crypto=365.25, ddof=0,
                                risk_cap_us=.0175, risk_cap_crypto=.0143, max_notional=.714,
                                max_leverage=3., max_slots=3, max_hold_us=20, max_hold_crypto=48,
                                winner_reference="BASE_A1", winner_fraction=.05))


def summary(r):
    dates, eq = r["_dates"], r["_eq"]
    require(len(dates) == len(eq) and all(x < y for x, y in zip(dates, dates[1:])), "日历异常")
    row = dict(start=dates[0], end=dates[-1], days=len(dates), final=eq[-1],
               **h.metrics(eq, us="_idle_frac" in r),
               curve_sha256=digest([dates, eq, r.get("_4h_eq"), r.get("_idle_frac"), r.get("_free_frac")]))
    if "_journal" in r:
        log = r["_journal"]
        row.update(trips=r["trips"], trades=r["trades"], fills=r["fills"],
                   sources=dict(Counter(x["source"] for x in log.orders)),
                   rejected=dict(Counter(reason for _, _, reason in log.rejected)),
                   filtered=len(log.filtered), funding=r["net_funding_usd"],
                   orders_sha256=digest(log.orders), exits_sha256=digest(log.exits),
                   max_actual_risk_pct=max((x["actual_risk_pct"] for x in log.orders), default=0.),
                   max_risk_cap_usage=max((x["actual_risk_pct"] /
                                           ((.0175 if x["eng"] == "A" else .0143) * x["throttle"])
                                           for x in log.orders), default=0.))
    else:
        row["rebal_count"] = r["rebal_count"]
    return row


def deltas(a, b):
    return {k: h.difference(a[k], b[k]) for k in b}


def joint(us, coins):
    legs = {"59": coins[e.CORE], "89": d.splice(coins[e.OOS], coins[e.CORE])}
    out = {}
    for key, bounds in e.JOINT_WINDOWS.items():
        term = key[-2:]
        r = g.joint(us[key], legs[term], g.TERMS[term])
        require((r["start"], r["end"]) == bounds, "联合窗口错位")
        out[key] = r
    return out


def prefix(full, part, cutoff, crypto):
    axis, nav = ("_times", "_4h_eq") if crypto else ("_dates", "_eq")
    last = cutoff - d.H4 + 1 if crypto else cutoff
    times = [t for t in full[axis] if t <= last]
    n = len(times)
    require(0 < n < len(full[axis]) and part[axis] == times and part[nav] == full[nav][:n],
            "截断净值或日历不一致")
    if crypto:
        daily = {e.datetime.fromtimestamp(t/1000, e.timezone.utc).date().isoformat(): eq
                 for t, eq in zip(times, part[nav], strict=True)}
        require(list(daily) == part["_dates"] and list(daily.values()) == part["_eq"], "截断日线错位")
    else:
        require(part["_idle_frac"] == full["_idle_frac"][:n], "闲置现金错位")
    a, b = full["_journal"], part["_journal"]
    require(len(b.states) == n and b.states == a.states[:n], "截断队列、冷却或持仓不一致")
    require(b.flows == [x for x in a.flows if x[0] <= cutoff]
            and b.exits == [x for x in a.exits if x["time"] <= cutoff]
            and b.orders == [x for x in a.orders if x["time"] <= last]
            and b.open_audit == [x for x in a.open_audit if x[0] <= last]
            and b.core_orders == [x for x in a.core_orders if x[0] <= last]
            and b.conflicts == [x for x in a.conflicts if x[0] <= last], "截断流水不一致")
    return dict(bars=n, max_error=0., curve_sha256=digest(part[nav]), flows_sha256=digest(b.flows),
                states_sha256=digest(b.states), pending=len(b.pending), open_count=len(part["_active"]),
                checks=["equity", "pending", "last_native", "last_comp", "remaining", "tp", "flows"])


def truncations(study):
    out = {}
    for cut in US_CUTS:
        data = e.load_us(cut)
        require(all(max(u.by_date) <= cut for u in data.values()), "美股输入未截断")
        out[cut] = {}
        for code in (e.A, e.C1, e.C2, e.C3):
            full, part = (e.us_run(x, e.PIT, e.CENTERS[code], trace=True) for x in (study.data, data))
            out[cut][code] = prefix(full, part, cut, False)
        del full, part, data
        print("物理截断", cut, "误差 0.0", flush=True)
    full = e.crypto_run(study.bundle, e.CENTERS[e.B], trace=True)
    for cut in CR_CUTS:
        limit = d.ms(cut) + (59999 if cut.endswith("23:59") else 0)
        bundle = e.load_crypto(cut)
        for sym, cd in bundle["coins_main"][40].items():
            require(cd.b4h == [b for b in study.bundle["coins_main"][40][sym].b4h if b.close_ms <= limit]
                    and list(zip(*bundle["funding_main"][sym])) == [
                        x for x in zip(*study.bundle["funding_main"][sym]) if x[0] <= limit], "加密输入未截断")
        part = e.crypto_run(bundle, e.CENTERS[e.B], trace=True)
        out[cut] = {e.B: prefix(full, part, limit, True)}
        del part, bundle
        print("物理截断", cut, "误差 0.0", flush=True)
    return out


def check_baseline(study, m, legs, joints):
    """核对独立洁净室，而非把被测引擎自身作为参考。"""
    refs = e.ref.load_crypto_bundle()
    expected, errors = {}, {}
    for k, r in legs.items():
        if k in US:
            ref = study.reference_us(k, m)
        else:
            oos = k == e.OOS
            side = "oos" if oos else "main"
            ref = cr.run_clean_crypto(refs["coins_" + side], refs["btc_atrp_" + side],
                                      {} if oos else refs["funding_main"], d.ms(e.WINDOWS[k][0]),
                                      d.ms("2021-01-01" if oos else "2027-01-01"), e.crypto_cfg(oos))
            expected[k] = ref
        p.check_exact(r, ref)
        errors[k] = max(abs(x-y) for x, y in zip(r["_eq"], ref["_eq"], strict=True))
    for k, r in joints.items():
        label, term = k.split("_")
        start = g.TERMS[term]
        u = study.reference_us(g.POOLS[label], m, start, p.CR_END)
        c = expected[e.CORE] if term == "59" else d.splice(expected[e.OOS], expected[e.CORE])
        ref = cr.run_clean_joint(u["_dates"], u["_eq"], u["_idle_frac"],
                                 c["_dates"], c["_eq"], c["_free_frac"], start)
        p.check_exact(r, ref)
        errors[k] = max(abs(x-y) for x, y in zip(r["_eq"], ref["_eq"], strict=True))
    require(len(errors) == 10 and max(errors.values()) == 0., "基准复现失败")
    print(m.code, "六单腿与四联合窗逐日最大误差 0.0", flush=True)
    return errors


def life_pnl(r):
    out = defaultdict(float)
    for _, sym, start, source, _, value in r["_journal"].flows:
        if source == e.NATIVE:
            out[sym, start] += value
    return out


def opportunity(base, trial):
    """用同一原生信号的配对成交估算被占用部分损益，未配对另列，不虚构交易。"""
    pnl = life_pnl(base)
    fills = {p.life_key(x)[:-1]: x for x in base["_journal"].orders if x["source"] == e.NATIVE}
    rows = []
    for time, order, reason, planned, actual in trial["_journal"].conflicts:
        key = p.signal_key(order, None)[:-1]
        ref = fills.get(key)
        fraction = 1. - actual / planned if planned else 1.
        cost = pnl[order.sym, ref["entry_time"]] * fraction if ref else None
        rows.append(dict(time=time, signal=key, reason=reason, planned=planned, actual=actual,
                         lost_fraction=fraction, estimated_cost=cost))
    return dict(comp_blocked_native_count=trial["comp_blocked_native_count"],
                comp_resized_native_count=trial["comp_resized_native_count"],
                unmatched=sum(x["estimated_cost"] is None for x in rows),
                estimated_cost=math.fsum(x["estimated_cost"] for x in rows if x["estimated_cost"] is not None),
                method="同信号基准原生净损益乘未成交比例，含期末盯市，正数表示损失，未匹配不估算",
                rows=rows)


def blind_spot(base, r, coins=None):
    """标签固定在触发端，持仓跨日不重新归类。另列各区间原生贡献以辨识 DC40。"""
    flow = h.daily_flows(r)
    dates, log = r["_dates"], r["_journal"]
    crypto = coins is not None
    labels = ("ADX_LT_25", "ADX_GE_25", "ADX_NA") if crypto else ("-1", "1", "2")
    native, comp = ({k: [0.] * len(dates) for k in labels} for _ in range(2))
    where = {day: i for i, day in enumerate(dates)}
    tags = {}
    trades = []
    for x in log.orders:
        sym = x["sym"]
        if x["source"] != e.NATIVE:
            label = str(x["blind"])
            trades.append(x)
        elif crypto:
            cd = coins[sym]
            adx = cd.day_adx14[x["entry_i"] - 1]
            label = ("ADX_NA" if not math.isfinite(adx) else "ADX_LT_25" if adx < 25 else "ADX_GE_25")
        else:
            label = str(r["_regimes"][x["signal_time"]])
        tags[sym, x["entry_time"]] = label
    for stamp, sym, start, source, _, value in log.flows:
        day = stamp if not crypto else e.datetime.fromtimestamp(stamp / 1000, e.timezone.utc).date().isoformat()
        series = native if source == e.NATIVE else comp
        series[tags[sym, start]][where[day]] += value
    out = dict(dates=dates, native_daily=native, comp_daily=comp, native_returns=flow["native_returns"],
               comp_returns=flow["comp_returns"], correlation=flow["correlation"], net=flow["net"],
               by_label={k: dict(native=math.fsum(native[k]), comp=math.fsum(comp[k])) for k in labels},
               trades=trades, exits=[x for x in log.exits if x["source"] != e.NATIVE],
               opportunity=opportunity(base, r))
    require(not any(comp[labels[-1]]) and (not crypto or not any(comp["ADX_GE_25"])), "互补仓越区")
    if crypto and dates[0].startswith("2021"):
        n = sum(t.startswith("2021") for t in dates)
        def year(account):
            return h.metrics([10000., *account["_eq"][:n]])
        out["year_2021"] = dict(days=n, base=year(base), trial=year(r),
                                net=math.fsum(comp["ADX_LT_25"][:n]),
                                fills=sum(x["entry_time"] < d.ms("2022-01-01") for x in trades),
                                by_label={k: dict(native=math.fsum(native[k][:n]), comp=math.fsum(comp[k][:n]))
                                          for k in labels})
    return out


def crisis(base, trial):
    delta = h.crisis_deltas(base, trial)
    def windows(r):
        return {k: h.metrics([v for t, v in zip(r["_dates"], r["_eq"]) if lo <= t <= hi],
                             us=True)["maxdd_pct"] for k, (lo, hi) in e.ref.US_CRISIS_WINDOWS.items()}
    return dict(base=windows(base), trial=windows(trial), delta=delta, delta_avg=math.fsum(delta.values()) / 4)


def interventions(base, trial):
    fills = p.ledger(trial)["fills"]
    skipped = {p.signal_key(o, None)[:-1] for o in trial["_journal"].filtered}
    for k, a in p.ledger(base)["fills"].items():
        if a["source"] != e.NATIVE:
            continue
        b = fills.get(k)
        if k[:-1] in skipped:
            yield k, "filter"
        elif b and b["source"] == e.NATIVE:
            if b["branch"] == "overhead" and a["qty"] != b["qty"]:
                yield k, "tilt"
            elif b["branch"] == "support" and a["sl"] != b["sl"]:
                yield k, "support"


def leave_one_out(study, m, official, trial, bench_joint, coin):
    """逐笔撤回该次原生干预，重新跑 Q4 单腿与独立短窗。其余信号和后续路径自由演化。"""
    native = e.native_signal
    rows, annual = [], defaultdict(float)
    for key, action in interventions(official, trial):
        sym, _, _, day, _ = key

        def omit(signal, snap, c=None):
            if signal and signal.sym == sym and signal.time == day:
                c = None
            return native(signal, snap, c)

        # 仅在本进程同步回放期间替换分派函数，退出作用域即恢复，不改动信号或引擎文件。
        with patch.object(e, "native_signal", omit):
            leg = e.us_run(study.data, e.Q4, m)
            u = e.us_run(study.data, e.Q4, m, start=g.TERMS["59"], end=p.CR_END)
        j = g.joint(u, coin, g.TERMS["59"])
        contribution = trial["_eq"][-1] - leg["_eq"][-1]
        annual[day[:4]] += contribution
        rows.append(dict(life=key, action=action, contribution=contribution,
                         q4_delta=h.difference(official, leg), q4_59_delta=h.difference(bench_joint, j)))
    require(len(rows) == e.c_samples(official, trial)["count"], "逐笔剔除样本不一致")
    gross = math.fsum(abs(x["contribution"]) for x in rows)
    total = math.fsum(x["contribution"] for x in rows)
    largest = max(rows, key=lambda x: abs(x["contribution"]), default=None)
    positive = [x["contribution"] for x in rows if x["contribution"] > 0]
    return dict(count=len(rows), rows=rows, annual=annual, total_marginal=total,
                largest_life=largest["life"] if largest else None,
                largest_abs_share=abs(largest["contribution"]) / gross if gross else None,
                largest_positive_share=max(positive) / math.fsum(positive) if positive else None,
                annual_abs_share={y: math.fsum(abs(x["contribution"]) for x in rows
                                              if x["life"][3][:4] == y) / gross for y in annual} if gross else {},
                note="Q4 小样本。贡献为完整与撤回单次干预后终值之差，路径效应不可相加。年度按信号年归属。")


def trace_risk(r):
    log = r["_journal"]
    if "_idle_frac" in r:
        return dict(min_cash=min(x[1] for x in log.open_audit),
                    max_leverage=max((u+c+q)/(u+c+q+cash) for _, cash, u, c, q in log.open_audit))
    return dict(max_notional=max(x[2]/x[1] for x in log.open_audit),
                max_leverage=max(x[3]/x[1] for x in log.open_audit),
                max_slots=max(x[4] for x in log.open_audit),
                max_chop=max(x[5] for x in log.open_audit), basis=e.LEVERAGE_BASIS)


def flags(m):
    return bool(m.a or m.c), bool(m.b)


def axes(m):
    us, crypto = flags(m)
    return (US if us else ()) + (CR if crypto else ())


def compact(r):
    for k in ("_frames", "_bear_frames"):
        r.pop(k, None)
    if "_journal" in r:
        r["_journal"].states = None
    return r


class Replay:
    def __init__(self):
        self.study = p.Study()
        require(len(self.study.hashes) == 125, "原始指纹数量不符")
        self.bases = {}
        self.centers = {}
        self.projected = {}

    def run(self, m, base=None, detail=False):
        """只有完全相同的未受影响侧可复用，独立起跑的美股联合窗始终单独回放。"""
        zg = isinstance(m, p.Model)
        us, crypto = (True, False) if zg else flags(m)
        us_run = p.us_run if zg else e.us_run
        if base is None:
            us = crypto = True
        legs, inputs = {}, {}
        if us:
            for k in US:
                legs[k] = compact(us_run(self.study.data, k, m, trace=detail and not zg and bool(m.a)))
            for key in h.JOINT:
                label, term = key.split("_")
                r = us_run(self.study.data, g.POOLS[label], m, start=g.TERMS[term], end=p.CR_END)
                inputs[key] = p.curve(r)
        else:
            inputs = base["inputs"]
            legs.update({k: base["legs"][k] for k in US})
        if crypto:
            for k in CR:
                legs[k] = compact(e.crypto_run(self.study.bundle, m, oos=k == e.OOS, trace=detail and bool(m.b)))
        else:
            legs.update({k: base["legs"][k] for k in CR})
        for k, r in legs.items():
            require((r["_dates"][0], r["_dates"][-1]) == e.WINDOWS[k], "单腿窗口不完整")
        return dict(legs=legs, inputs=inputs, joints=joint(inputs, legs))

    def friction(self, m):
        results = {}
        for key, pool, cfg in stress_configs():
            if m.routes and pool not in axes(m):
                continue
            if pool in US:
                r = e.us_run(self.study.data, pool, m, cfg=cfg)
            else:
                r = e.crypto_run(self.study.bundle, m, cfg=cfg)
            results[key] = compact(r)
        return results

    def raw(self, m):
        result = {}
        for key in h.SHORT:
            pool = g.POOLS[key.split("_")[0]]
            stock = replace(m, b=None)
            coin = e.Model(b=m.b)
            if (stock, pool) not in self.projected:
                self.projected[stock, pool] = compact(e.us_run(
                    self.study.data, pool, m, start=g.TERMS["59"], end=p.CR_END,
                    cfg=e.us_cfg(pool == e.PIT, raw=True)))
            if coin not in self.projected:
                self.projected[coin] = compact(e.crypto_run(self.study.bundle, m, cfg=e.crypto_cfg(raw=True)))
            u, c = self.projected[stock, pool], self.projected[coin]
            result[key] = dict(us=u, crypto=c, joint=g.joint(u, c, g.TERMS["59"]))
        return result

    def base(self, m):
        run = self.run(m)
        self.bases[m.a1] = run
        run["friction"] = self.friction(m)
        run["raw"] = self.raw(m)
        errors = check_baseline(self.study, m, run["legs"], run["joints"])
        row = evidence(run)
        row.update(max_errors=errors, friction={k: summary(v) for k, v in run["friction"].items()},
                   returns=raw_pairs(run["raw"]))
        return row

    def center(self, m, run, base, row):
        official = self.bases[True]
        legs = run["legs"]
        stress = self.friction(m)
        raw = self.raw(m)
        row.update(friction={k: summary(v) for k, v in stress.items()},
                   friction_delta=deltas(base["friction"], stress),
                   winners={k: p.winner_check(official["legs"][k], v) for k, v in legs.items()},
                   returns=raw_pairs(raw),
                   paths={k: h.coupled_calmar(base["raw"][k], raw[k]) for k in h.SHORT},
                   unchanged={}, blind={}, blind_spots={}, crisis={}, risk={}, counts={})
        for k in e.WINDOWS:
            if k not in axes(m):
                row["unchanged"][k] = d.max_error(base["legs"][k], legs[k])
            if (k in US and m.a) or (k in CR and m.b):
                coins = None if k in US else self.study.bundle["coins_main" if k == e.CORE else "coins_oos"][40]
                diag = blind_spot(base["legs"][k], legs[k], coins)
                row["blind_spots"][k] = diag
                row["blind"][k] = diag["net"]
                row["risk"][k] = trace_risk(legs[k])
                row["counts"].setdefault("a" if k in US else "b", {})[k] = len(diag["trades"])
                if k == e.CORE:
                    row["blind"]["correlation"] = diag["correlation"]
        if m.c:
            row["crisis"] = {k: crisis(base["legs"][k], legs[k]) for k in (e.PIT, e.LEGACY)}
            samples = {k: e.c_samples(official["legs"][k], legs[k]) for k in US}
            row["c_samples"] = samples
            row["counts"]["c"] = {k: x["count"] for k, x in samples.items()}
            row["q4_leave_one_out"] = leave_one_out(
                self.study, m, official["legs"][e.Q4], legs[e.Q4], official["joints"]["Q4_59"], legs[e.CORE])
        self.centers[m] = run

    def trial(self, m, role):
        base = self.bases[m.a1]
        run = self.run(m, base, detail=role == "center")
        row = dict(model=asdict(m), role=role, baseline="BASE_A1" if m.a1 else "BASE",
                   **evidence(run, base))
        if role == "center":
            self.center(m, run, base, row)
        return row, run

    def comparisons(self, baseline, trials):
        out = {}
        a1 = baseline.a1
        c3 = self.centers[replace(e.CENTERS[e.C3], a1=a1)]
        row = trials[e.C3]
        row["increments"] = {code: increments(self.centers[replace(e.CENTERS[code], a1=a1)], c3)
                             for code in (e.C1, e.C2)}
        for key, model in controls():
            m = replace(model, a1=a1)
            item, run = self.trial(m, "control")
            out[key] = item
            if key == "FIXED_QTY":
                row["attribution"] = {k: e.attribution(self.bases[a1]["legs"][k], run["legs"][k],
                                                       c3["legs"][k]) for k in US}
            elif key == "ZG_ONLY":
                row["increments"][key] = increments(run, c3)
            else:
                c2 = self.centers[replace(e.CENTERS[e.C2], a1=a1)]
                item["c2_increment"] = increments(run, c2)
        return out

    def combo(self, decisions):
        selection = h.select_combo(decisions)
        if "model" not in selection:
            return selection
        center = selection["model"]
        def rank(code):
            x = decisions[code]["calmar"]
            return (-.5 * (x["Q4_59"] + x["PIT_59"]), -math.fsum(x[k] for k in h.JOINT) / 4,
                    -x["PIT_59"], code)
        best = min(selection["selected"].values(), key=rank)
        out = dict(selected=selection["selected"], best_single=best, trials={})
        for base in e.BASELINES:
            m = replace(center, a1=base.a1)
            row, run = self.trial(m, "center")
            single = self.centers[replace(e.CENTERS[best], a1=base.a1)]
            row["increment_vs_best"] = increments(single, run)
            if m.c and m.c.code == e.C3:
                fixed, = e.controls(m)
                control, fx = self.trial(fixed, "control")
                row["fixed_qty"] = control
                row["attribution"] = {k: e.attribution(self.bases[base.a1]["legs"][k], fx["legs"][k],
                                                       run["legs"][k]) for k in US}
            points = {f"n{i:02d}": x for i, x in enumerate(e.neighbors(m), 1)}
            rows = {key: self.trial(x, "neighbor")[0] for key, x in points.items()}
            out["trials"][base.code] = dict(center=row, neighbors=rows)
            if base.a1:
                out["decision"] = decision(m, row, points, rows)
        return out


def raw_pairs(raw):
    return {k: [[v[1], v[3]] for v in r["joint"]["_paired"]] for k, r in raw.items()}


def increments(ref, run):
    return {name: deltas(ref[name], run[name]) for name in ("legs", "joints")}


def evidence(run, base=None):
    rows = {name: {k: summary(v) for k, v in run[name].items()} for name in ("legs", "joints")}
    if base is not None:
        rows["delta"] = increments(base, run)
    return rows


def decision(m, row, points, rows):
    ids = {x: k for k, x in points.items()}
    votes = {point: {k: rows[ids[point]]["delta"]["joints"][k]["calmar"] for k in h.SHORT}
             for point in e.neighbors(m)}
    result = h.judge(m, **row["delta"], unchanged=row["unchanged"], blind=row["blind"],
                     crises={k: v["delta"] for k, v in row["crisis"].items()},
                     friction=row["friction_delta"], winners={k: v["loss"] for k, v in row["winners"].items()},
                     counts=row["counts"], neighbors=votes, paths=row["paths"])
    result["neighbors"] = {ids[point]: pair for point, pair in votes.items()}
    return result


def document():
    config = configuration()
    replay = Replay()
    inputs = dict(config=config, config_sha256=digest(config), fingerprints=replay.study.hashes,
                  baselines={m.code: replay.base(m) for m in e.BASELINES}, trials={}, controls={})
    points = config["grid"]
    for base in e.BASELINES:
        rows = inputs["trials"][base.code] = {}
        for key, model in points.items():
            if key in e.CENTERS:
                print("正式中心", base.code, key, flush=True)
                rows[key] = replay.trial(replace(model, a1=base.a1), "center")[0]
        inputs["controls"][base.code] = replay.comparisons(base, rows)
    inputs["truncations"] = truncations(replay.study)
    for gap in (4, 3):
        for base in e.BASELINES:
            rows = inputs["trials"][base.code]
            for key, model in points.items():
                if key not in rows and (model.a or model.b or model.c).min_bi_delta == gap:
                    rows[key] = replay.trial(replace(model, a1=base.a1), "neighbor")[0]
            print(base.code, "累计网格实例", len(rows), flush=True)
    require(all(set(rows) == set(points) for rows in inputs["trials"].values()), "双基线网格不完整")
    rows = inputs["trials"]["BASE_A1"]
    decisions = {code: decision(m, rows[code], points, rows) for code, m in e.CENTERS.items()}
    combo = replay.combo(decisions)
    current = p.prior.fingerprints(p.prior.us_files() + p.prior.crypto_files())
    require(current == inputs["fingerprints"] and digest(configuration()) == inputs["config_sha256"],
            "回放期间输入文件或配置发生变化")
    return dict(schema_version=SCHEMA, inputs=inputs, inputs_sha256=digest(inputs),
                verdicts=decisions, ABC_COMBO=combo)


def verify(path=RESULT):
    saved = h.strict_json(Path(path).read_text(encoding="utf-8"))
    require(saved.get("schema_version") == SCHEMA and "inputs" in saved, "缺少证据或版本错误")
    require(saved.get("inputs_sha256") == digest(saved["inputs"]), "输入摘要不符")
    # 独立重算不信任保存的参数、日历、成交、单腿、邻域、组合选择和裁决。
    rebuilt = document()
    require(canonical(saved) == canonical(rebuilt), "全量回放与认证文件不一致")
    return rebuilt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        doc = verify()
        print("全量原始行情与资金费重放核验通过")
    else:
        doc = document()
        payload = canonical(doc)
        temp = RESULT.with_suffix(".json.tmp")
        temp.write_text(payload + "\n", encoding="utf-8")
        temp.replace(RESULT)
        print("生成", RESULT.name)
    print(SCHEMA, "原始指纹", len(doc["inputs"]["fingerprints"]), "双基线网格实例",
          sum(map(len, doc["inputs"]["trials"].values())))
    for code, row in doc["verdicts"].items():
        print(code, "通过" if row["passed"] else "未通过", "门禁", row["gates"],
              "邻点", row["votes"], "/", row["neighbor_count"])
    combo = doc["ABC_COMBO"]
    print(e.COMBO, combo.get("skipped_reason", combo.get("decision")))
    print("输入摘要", doc["inputs_sha256"])


if __name__ == "__main__":
    main()
