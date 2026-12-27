"""互补研究的纯统计与机械裁决。只读取调用方传入的证据，不运行认证矩阵。"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone

import numpy as np

if __package__:
    from . import chan_complement_engine as e
else:
    import chan_complement_engine as e

d, g, require = e.d, e.g, e.require
SHORT, JOINT = g.SHORT, g.SHORT + g.LONG
SAMPLING = dict(runs=5000, seed=20261213, block=30, horizon=1825)


def finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def strict_json(text):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "重复键")
        return obj

    def number(raw):
        x = float(raw)
        require(math.isfinite(x), "非有限数")
        return x

    obj = json.loads(text, object_pairs_hook=unique, parse_constant=number, parse_float=number)
    require(isinstance(obj, dict) and obj, "证据必须为非空对象")
    return obj


def metrics(eq, *, us=False):
    annual = 252. if us else 365.25
    v = np.asarray(eq, dtype=float)
    require(v.ndim == 1 and len(v) >= 2 and np.isfinite(v).all() and min(v) > 0,
            "净值样本不足或非法")
    out = d.metrics(v, annual)
    ret = v[1:] / v[:-1] - 1.
    std = float(np.std(ret, ddof=0))
    dd = out["maxdd_pct"]
    sharpe = float(np.mean(ret)) * math.sqrt(annual) / std if std and np.ptp(ret) else None
    calmar = out["cagr_pct"] / dd if dd > 0 else None
    return dict(**out, sharpe=sharpe, calmar=calmar, valid=finite(sharpe) and finite(calmar))


def difference(base, trial):
    require(base["_dates"] == trial["_dates"] and all(
        len(r["_dates"]) == len(r["_eq"]) for r in (base, trial)), "日历错位")
    a, b = (metrics(r["_eq"], us="_idle_frac" in r) for r in (base, trial))
    out = {k: b[k] - a[k] if finite(a[k]) and finite(b[k]) else None
           for k in ("cagr_pct", "maxdd_pct", "sharpe", "calmar")}
    out["trips"] = trial.get("trips", 0) - base.get("trips", 0)
    return out


def crisis_deltas(base, trial):
    require(base["_dates"] == trial["_dates"], "危机日历不一致")
    rows = {}
    for name, (lo, hi) in e.ref.US_CRISIS_WINDOWS.items():
        def drawdown(r):
            v = [x for t, x in zip(r["_dates"], r["_eq"], strict=True) if lo <= t <= hi]
            require(len(v) > 1, f"缺少危机窗口 {name}")
            return metrics(v, us=True)["maxdd_pct"]
        rows[name] = drawdown(trial) - drawdown(base)
    return rows


def daily_flows(r):
    """按入场标签归集每日损益，日收益除以前一日账户权益，无持仓日保留零。"""
    dates = r["_dates"]
    require(len(dates) == len(r["_eq"]) > 0, "盯市日历为空或错位")
    rows = {day: {} for day in dates}
    for t, sym, start, source, label, delta in r["_journal"].flows:
        day = t if isinstance(t, str) else datetime.fromtimestamp(t / 1000, timezone.utc).date().isoformat()
        key = source, label
        rows[day][key] = rows[day].get(key, 0.) + delta
    den = np.array([10000., *r["_eq"][:-1]])
    require(np.isfinite(den).all() and min(den) > 0, "盯市收益分母非法")
    native = np.array([row.get((e.NATIVE, None), 0.) for row in rows.values()]) / den
    pnl = [math.fsum(v for (s, _), v in row.items() if s != e.NATIVE) for row in rows.values()]
    comp = np.asarray(pnl) / den
    corr = float(np.corrcoef(comp, native)[0, 1]) if np.ptp(comp) and np.ptp(native) else None
    return dict(rows=rows, net=math.fsum(pnl), native_returns=native.tolist(),
                comp_returns=comp.tolist(), correlation=corr)


def _path_stats(paths, n):
    cagr, dd = (np.asarray(paths[k], dtype=float) for k in ("cagr_pct", "mdd_pct"))
    us, cr = (np.asarray(paths[k]) for k in ("us_trip", "cr_trip"))
    require(all(v.shape == (n,) for v in (cagr, dd, us, cr)) and us.dtype == cr.dtype == bool,
            "路径维度或熔断标记非法")
    valid = np.isfinite(cagr) & np.isfinite(dd) & (dd > 0)
    calmar = np.zeros(n)
    with np.errstate(over="ignore"):
        np.divide(cagr, dd, out=calmar, where=valid)
    valid &= np.isfinite(calmar)
    # 无效路径不得贡献胜、平票，也不以缩小后的样本签发分位数。
    stats = dict(p50_calmar=float(np.median(calmar)) if valid.all() else None,
                 p99_mdd=float(np.sort(dd)[int(.99 * n)]) if np.isfinite(dd).all() else None,
                 p_trip=float(np.mean(us | cr)), invalid_zero_mdd_count=int((~valid).sum()))
    return stats, calmar, valid


def compare_paths_calmar(base, trial):
    n = len(base["cagr_pct"])
    require(n > 0, "空路径")
    a, x, va = _path_stats(base, n)
    b, y, vb = _path_stats(trial, n)
    ok = va & vb

    def delta(key):
        return b[key] - a[key] if finite(a[key]) and finite(b[key]) else None

    return dict(base=a, trial=b, runs=n, invalid_zero_mdd_count=int((~ok).sum()),
                p_calmar_win=float(np.mean(ok & (y > x))), p_tie=float(np.mean(ok & (y == x))),
                delta_p50_calmar=delta("p50_calmar"), delta_p99_mdd=delta("p99_mdd"),
                delta_trip=delta("p_trip"))


def coupled_calmar(base, trial):
    """输入为同池两次独立短窗回放。索引只生成一次，双腿和两组共用。"""
    idx = d.block_indices(2159, **SAMPLING)

    def paths(account):
        for leg in ("us", "crypto"):
            r = account[leg]
            cfg = r["_cfg"]
            require(not (cfg.dd_throttle or cfg.breaker_dd or r["trips"])
                    and r["_dates"][0].startswith("2021-01"), "抽样须关闭降档和熔断并独立起跑")
        joint = account["joint"]
        pairs = joint["_paired"]
        require(not joint["apr"] and [p[0] for p in pairs] == e.prev.CALENDAR, "抽样日历或生息错误")
        return d.simulate_paths([(v[1], v[3]) for v in pairs], idx)

    return dict(compare_paths_calmar(paths(base), paths(trial)), sampling=SAMPLING.copy(), days=2159)


def valid_delta(row):
    return all(finite(row.get(k)) for k in ("cagr_pct", "maxdd_pct", "calmar", "sharpe"))


def joint_gate(joints):
    if not all(valid_delta(joints.get(k, {})) for k in JOINT):
        return False
    vals = [joints[k]["calmar"] for k in JOINT]
    return (sum(x > 0 for x in vals) >= 3 and min(vals) >= -.03
            and all(x["calmar"] > .02 and x["sharpe"] > 0 and x["cagr_pct"] >= -.20
                    and x["maxdd_pct"] <= .20 for x in (joints[k] for k in SHORT)))


def long_gate(m, legs, unchanged, blind, crises):
    if m.c:
        require(all(set(crises.get(k, {})) == set(e.ref.US_CRISIS_WINDOWS)
                    for k in (e.LEGACY, e.PIT)), "危机窗口不完整")
    for affected, pools, key in ((m.a or m.c, e.ref.US_POOLS, e.LEGACY), (m.b, (e.CORE, e.OOS), e.OOS)):
        if not affected:
            if not all(finite(unchanged.get(k)) and unchanged[k] == 0. for k in pools):
                return False
        else:
            x = legs.get(key, {})
            if not valid_delta(x) or not (x["calmar"] >= 0 or
                                          (x["cagr_pct"] >= -.30 and x["maxdd_pct"] <= .50)):
                return False
    if m.a and not all(finite(blind.get(k)) and blind[k] > 0 for k in (e.Q4, e.PIT)):
        return False
    if m.b:
        corr = blind.get("correlation")
        if not (finite(blind.get(e.CORE)) and blind[e.CORE] > 0 and finite(corr) and -1 <= corr < .35):
            return False
    if m.c:
        for pool in (e.LEGACY, e.PIT):
            row = crises.get(pool, {})
            if not all(map(finite, row.values())) or math.fsum(row.values()) / 4 > 0:
                return False
    return True


def sample_gate(m, counts):
    minimum = {}
    if m.a:
        minimum["a"] = {e.Q4: 20, e.PIT: 20}
    if m.b:
        minimum["b"] = {e.CORE: 20}
    if m.c:
        minimum["c"] = {e.Q4: 10, e.PIT: 20, e.LEGACY: 20}
    return all(type(counts.get(route, {}).get(k)) is int and counts[route][k] >= n
               for route, rows in minimum.items() for k, n in rows.items())


def path_gate(row):
    fields = ("delta_p50_calmar", "delta_p99_mdd", "delta_trip", "p_calmar_win", "p_tie")
    return (row.get("sampling") == SAMPLING and row.get("days") == 2159 and row.get("runs") == 5000
            and row.get("invalid_zero_mdd_count") == 0 and all(finite(row.get(k)) for k in fields)
            and row["delta_p50_calmar"] > 0 and row["delta_p99_mdd"] <= 0 and row["delta_trip"] <= 0
            and .65 <= row["p_calmar_win"] <= 1 and 0 <= row["p_tie"]
            and row["p_calmar_win"] + row["p_tie"] <= 1.)


def judge(m, *, joints, legs, unchanged, blind, crises, friction, winners, counts,
          neighbors, paths, baseline=e.BASE_A1):
    """全部差值相对主基准。邻点以完整 Model 为键，防止跨路线复用或遗漏。"""
    require(m.routes and m.a1 and baseline == e.BASE_A1, "仅主基准可签发")
    stress = (d.US_STRESS if m.a or m.c else ()) + (d.CR_STRESS if m.b else ())
    expected = set(e.neighbors(m))
    complete = set(neighbors) == expected and all(
        finite(row.get(k)) for row in neighbors.values() for k in SHORT)
    votes = sum(all(row[k] > 0 for k in SHORT) for row in neighbors.values()) if complete else 0
    needed = math.ceil(2 * len(expected) / 3)
    gates = {
        "1": joint_gate(joints),
        "2": long_gate(m, legs, unchanged, blind, crises),
        "3": all(valid_delta(friction.get(k, {})) and friction[k]["calmar"] > 0
                 and finite(friction[k].get("trips")) and friction[k]["trips"] <= 0 for k in stress),
        "4": all(finite(winners.get(k)) and winners[k] <= .05 for k in e.WINDOWS),
        "5": sample_gate(m, counts) and complete and votes >= needed,
        "6": all(path_gate(paths.get(k, {})) for k in SHORT),
    }
    return dict(gates=gates, passed=all(gates.values()), votes=votes, needed=needed,
                neighbor_count=len(expected), calmar={k: joints.get(k, {}).get("calmar") for k in JOINT})


def select_combo(results):
    """只接收各正式中心的裁决，按短窗、四窗、PIT 短窗、字典序依次决胜。"""
    selected = {}
    for code, row in results.items():
        require(code in e.CENTERS, "非正式中心")
        if not row["passed"] or not all(row["gates"].get(str(i)) is True for i in range(1, 7)):
            continue
        x = row["calmar"]
        require(all(finite(x.get(k)) for k in JOINT), "组合排名证据缺失")
        rank = (-.5 * (x["Q4_59"] + x["PIT_59"]), -math.fsum(x[k] for k in JOINT) / 4,
                -x["PIT_59"], code)
        route, = e.CENTERS[code].routes
        if route not in selected or rank < selected[route]:
            selected[route] = rank
    if len(selected) < 2:
        return dict(skipped_reason="fewer_than_2_routes_passed")
    return dict(model=e.Model(**{r: getattr(e.CENTERS[rank[-1]], r) for r, rank in selected.items()}),
                selected={r: rank[-1] for r, rank in selected.items()})
