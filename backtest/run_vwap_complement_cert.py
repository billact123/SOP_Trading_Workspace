"""VWAP 互补研究全量离线认证。生成和复核均从原始行情重建。"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path

# 多进程按中心拆分，每个进程的线性代数使用单线程，固定浮点归约顺序。
if __name__ == "__main__":
    os.environ["OPENBLAS_NUM_THREADS"] = os.environ["MKL_NUM_THREADS"] = "1"

if __package__:
    from . import vwap_complement_engine as e, run_chan_complement_phase3_cert as prior
else:
    import vwap_complement_engine as e
    import run_chan_complement_phase3_cert as prior

d, h, g, p = e.d, e.gates, e.legacy.g, e.prev
require = e.require
SCHEMA = "vwap_complement_v1"
RESULT = Path(__file__).with_name("results_vwap_complement_cert.json")
US, CR = e.ref.US_POOLS, (e.CORE, e.OOS)
BASELINES = (e.BASE_A1, e.BASE)
CENTERS = e.VWAP_CENTERS
DUALS = set(e.vwap_calendar_duals())


def points(baseline):
    for code, center in CENTERS.items():
        yield code, center, "center"
        for i, point in enumerate(e.vwap_neighbors(center)):
            yield f"{code}_N{i:02}", point, "dual" if point in DUALS else "neighbor"
        if baseline == e.BASE_A1:
            for i, point in enumerate(e.vwap_ablations(code)):
                yield f"{code}_A{i:02}", point, "ablation"


def source_sha256(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def input_fingerprints():
    paths = p.prior.us_files() + p.prior.crypto_files()
    return {path.relative_to(e.cr.ROOT_DIR).as_posix(): source_sha256(path) for path in paths}


def configuration(hashes):
    modules = (e, e.ind, e.legacy, h, prior, p, p.prior, p.chan, d, g, e.cr, e.ref)
    files = [Path(__file__), Path(__file__).with_name("pure_chan_signals.py"),
             *(Path(m.__file__) for m in modules)]
    sources = {f.name: source_sha256(f) for f in files}
    idx = d.block_indices(2159, **h.SAMPLING)
    return dict(sources=sources, inputs=hashes, windows=e.legacy.WINDOWS,
                joint_windows=e.legacy.JOINT_WINDOWS, official="BASE_A1", paired="BASE",
                centers=CENTERS, matrix={key: dict(params=params, role=role)
                                        for key, params, role in points(e.BASE_A1)},
                calendar_duals=sorted(k for k, _, role in points(e.BASE_A1) if role == "dual"),
                cutoffs=(*e.US_CUTS, e.OOS_CUT, *e.CORE_CUTS),
                sampling=dict(h.SAMPLING, days=2159),
                indices_sha256=hashlib.sha256(idx.astype("<i4").tobytes()).hexdigest(),
                us={k: d.us_cfg(k == e.PIT) for k in US},
                crypto={k: d.crypto_cfg(k == e.OOS) for k in CR},
                stress={k: (pool, cfg) for k, pool, cfg in prior.stress_configs()},
                raw=dict(qqq=d.us_cfg(raw=True), pit=d.us_cfg(True, True), crypto=d.crypto_cfg(raw=True)),
                accounting=dict(us_annual=252, crypto_annual=365.25, us_cap=.0175, crypto_cap=.0143,
                                notional_cap=.714, leverage=3., slots=3, cooldown_us=3, cooldown_cr=4,
                                sigma_atr=.25, signal_atr=.5, fill_atr=.25, stop_bounds=(.5, 5.),
                                atrp_min=.025, adx_max=25., winner_fraction=.05, a1_atr_cap=1.5),
                attribution=dict(seed=e.PERM_SEED, runs=e.PERM_RUNS, primary=e.PRIMARY,
                                 strata=e.STRATA, breadth=e.BPI_GROUPS, bpi_variable="raw_bpi_pct",
                                 min_closed=20, min_fwl=30, tolerance=1e-12, ddof=0,
                                 lv=(30, 60, -.5, 1.5), sm=(14, .10), nr=(7, 3),
                                 pf=(1.0108, 3, 2., 10, 20), day="signal_date",
                                 controls_us=("RS63", "ATRP", "trend_dist"),
                                 controls_cr=("side_rs63", "ATRP", "btc_atrp", "day_adx14")))


def data_boundaries(study):
    """从已装载的原始柱计数。零量包括预热期，短柱只统计研究期。"""
    bundle = study.bundle
    stocks = e.ref.make_us_pools(study.data)[e.PIT]
    oos = bundle["coins_oos"][40]
    start = d.ms(e.legacy.WINDOWS[e.OOS][0])
    short = punctual = 0
    for coin in oos.values():
        bars = coin.b4h
        for i, bar in enumerate(bars):
            if bar.open_ms >= start and bar.close_ms + 1 < bar.open_ms + d.H4:
                short += 1
                punctual += i+1 < len(bars) and bars[i+1].open_ms == bar.open_ms + d.H4
    times = bundle["funding_main"]["SOLUSDT"][0]
    return dict(pit_universe=len(stocks),
                us_zero_volume={s: sum(b["volume"] == 0 for b in u.bars)
                                for s, u in study.data.items() if s != "VIX"},
                oos_zero_volume={s: sum(b.volume == 0 for b in u.b4h) for s, u in oos.items()},
                oos_short=short, oos_punctual=punctual,
                sol_under_6h=sum(y-x < 21600000 for x, y in zip(times, times[1:])),
                core_last_ms=max(u.b4h[-1].close_ms for u in bundle["coins_main"][40].values()))


def historical_comparisons():
    """仅摘取已冻结认证的同口径摘要，不参与签发或行情输入集合。"""
    out = {}
    for name, key, field in (("chan_complement_phase3", "CHAN_CR_CHOP_ADX", "blind_spots"),
                             ("rt19_sfp_complement", "center", "diagnostics")):
        file = RESULT.with_name(f"results_{name}_cert.json")
        trial = h.strict_json(file.read_text(encoding="utf-8"))["inputs"]["trials"]["BASE_A1"][key]
        counts = trial["counts"].get("b", trial["counts"])
        out[file.name] = {}
        for pool in CR:
            x = trial[field][pool]
            cost = x["opportunity"]
            out[file.name][pool] = dict(fills=counts[pool], net=x["net"], correlation=x["correlation"],
                                        blocked=cost["comp_blocked_native_count"],
                                        resized=cost["comp_resized_native_count"],
                                        unmatched=cost["unmatched"], estimated_cost=cost["estimated_cost"])
    return out


class BatchCache(e.IndicatorCache):
    """同一工作进程只加载一次只读数据。每个原始序列首次使用时计算内容指纹。"""
    def __init__(self):
        super().__init__()
        self.loaded = {}

    def series(self, market, symbol, bars):
        key = market, symbol, id(bars)
        if key not in self.loaded:
            self.loaded[key] = (bars, super().series(market, symbol, bars))
        return self.loaded[key][1]


def leg(data, pool, base, params=None, cache=None, cfg=None):
    if pool in US:
        r = e.us_run_vwap(data, pool, params, baseline=base, cache=cache, cfg=cfg)
    else:
        r = e.crypto_run_vwap(data, params, baseline=base, cache=cache, cfg=cfg, oos=pool == e.OOS)
    require((r["_dates"][0], r["_dates"][-1]) == e.legacy.WINDOWS[pool], "单腿日历错位")
    return prior.compact(r)


def stock_window(data, key, base, params=None, cache=None, raw=False):
    label, term = key.split("_")
    pool = g.POOLS[label]
    return prior.compact(e.us_run_vwap(data, pool, params, baseline=base, cache=cache,
                                       start=g.TERMS[term], end=p.CR_END, cfg=d.us_cfg(pool == e.PIT, raw)))


def raw_inputs(data, us, params=None, cache=None):
    if us:
        return {k: stock_window(data, k, e.BASE_A1, params, cache, True) for k in h.SHORT}
    return {e.CORE: leg(data, e.CORE, e.BASE_A1, params, cache, d.crypto_cfg(raw=True))}


def raw_accounts(inputs):
    c = inputs[e.CORE]
    return {k: dict(us=inputs[k], crypto=c, joint=g.joint(inputs[k], c, g.TERMS["59"])) for k in h.SHORT}


def stress(data, us, params=None, cache=None):
    return {key: leg(data, pool, e.BASE_A1, params, cache, cfg)
            for key, pool, cfg in prior.stress_configs() if (pool in US) == us}


def compute_family(code):
    """仅返回变化侧的曲线及摘要。正式中心额外保留原始账本以供归因与裁决。"""
    us = CENTERS[code].market == "US"
    data = e.load_us() if us else e.load_crypto()
    cache = BatchCache()
    output = {}
    for base in BASELINES:
        for name, params, role in points(base):
            if params.code != code:
                continue
            full = base == e.BASE_A1 or role != "neighbor"
            pools = (US if us else CR) if full else (() if us else (e.CORE,))
            legs = {k: leg(data, k, base, params, cache) for k in pools}
            if us:
                curves = {k: p.curve(stock_window(data, k, base, params, cache))
                          for k in (h.JOINT if full else h.SHORT)}
            else:
                curves = {k: p.curve(r) for k, r in legs.items()}
            piece = dict(curves=curves, summaries={k: prior.summary(r) for k, r in legs.items()} if full else {})
            if role == "center" and base == e.BASE_A1:
                piece.update(legs=legs, stress=stress(data, us, params, cache),
                             raw=raw_inputs(data, us, params, cache))
            output[base.code, name] = piece
        print("完成单侧回放", code, base.code, flush=True)
    return output


def build_base(study, base):
    data, coins = study.data, study.bundle
    legs, repeats, unchanged = {}, {}, {}
    for k in (*US, *CR):
        raw = data if k in US else coins
        legs[k] = leg(raw, k, base)
        repeats[k] = e.rerun_unaffected(legs[k], raw, k, baseline=base)
        unchanged[k] = e.check_unaffected(legs[k], repeats[k])
    windows, repeated_windows = {}, {}
    for k in h.JOINT:
        a, b = stock_window(data, k, base), stock_window(data, k, base)
        unchanged[k] = e.check_unaffected(a, b)
        windows[k], repeated_windows[k] = p.curve(a), p.curve(b)
    joints = prior.joint(windows, legs)
    errors = prior.check_baseline(study, base, legs, joints)
    row = dict(max_errors=errors, independent_errors=unchanged,
               legs={k: prior.summary(r) for k, r in legs.items()},
               joints={k: prior.summary(r) for k, r in joints.items()})
    state = dict(legs=legs, repeats=repeats, joints=joints, windows=repeated_windows,
                 summaries={k: prior.summary(r) for k, r in repeats.items()})
    if base == e.BASE_A1:
        raw, second = (raw_inputs(data, True) | raw_inputs(coins, False) for _ in range(2))
        for k in raw:
            unchanged["raw_" + k] = e.check_unaffected(raw[k], second[k])
        state.update(raw=raw_accounts(raw), raw_repeat=second, stress=stress(data, True) | stress(coins, False))
        row.update(friction={k: prior.summary(r) for k, r in state["stress"].items()},
                   raw_pairs_sha256=prior.digest(prior.raw_pairs(state["raw"])))
    return row, state


def paired_joints(state, stock, crypto, full):
    u = stock["curves"] if stock else state["windows"]
    c = crypto["curves"] if crypto else state["repeats"]
    if full:
        return prior.joint(u, c)
    return {k: g.joint(u[k], c[e.CORE], g.TERMS["59"]) for k in h.SHORT}


def trial_row(state, base, params, role, stock, crypto):
    full = base == e.BASE_A1 or role != "neighbor"
    joints = paired_joints(state, stock, crypto, full)
    row = dict(baseline=base.code, params=params, role=role,
               joints={k: prior.summary(r) for k, r in joints.items()},
               delta=prior.deltas(state["joints"], joints))
    if full:
        row["legs"] = {**state["summaries"], **(stock or {}).get("summaries", {}),
                       **(crypto or {}).get("summaries", {})}
    if base == e.BASE_A1 and role in ("center", "combo"):
        parts = [x for x in (stock, crypto) if x]
        legs, raw, friction = state["repeats"].copy(), state["raw_repeat"].copy(), {}
        for piece in parts:
            legs.update(piece["legs"])
            raw.update(piece["raw"])
            friction.update(piece["stress"])
        accounts = raw_accounts(raw)
        evidence = e.gate_deltas(state["legs"], legs, params)
        row.update(leg_deltas=evidence.pop("legs"), **evidence,
                   friction={k: prior.summary(r) for k, r in friction.items()},
                   friction_delta=prior.deltas(state["stress"], friction),
                   raw_pairs_sha256=prior.digest(prior.raw_pairs(accounts)),
                   paths=e.coupled_paths(state["raw"], accounts))
        if stock:
            row["us_blind_by_regime"] = {
                pool: {str(tag): math.fsum(delta for _, _, _, src, label, delta in legs[pool]["_journal"].flows
                                           if src == e.US_COMP and label == tag) for tag in (-1, 1)}
                for pool in US}
    return row


def decide(params, row, votes):
    return e.judge_vwap(params, joints=row["delta"], legs=row["leg_deltas"],
                        unchanged=row["unchanged"], blind=row["blind"], friction=row["friction_delta"],
                        winners=row["winners"], counts=row["counts"], neighbors=votes, paths=row["paths"])


def short_delta(row):
    return {k: row["delta"][k]["calmar"] for k in h.SHORT}


def combination(state, verdicts, pieces, ids):
    combo = e.select_vwap_combo(verdicts)
    if not isinstance(combo, e.VwapCombo):
        return combo

    def pair(params):
        return (pieces["BASE_A1", ids[params.us]], pieces["BASE_A1", ids[params.cr]])

    row = trial_row(state, e.BASE_A1, combo, "combo", *pair(combo))
    votes = []
    for neighbor in e.combo_neighbors(combo):
        joints = paired_joints(state, *pair(neighbor), False)
        votes.append((neighbor, {k: h.difference(state["joints"][k], joints[k])["calmar"] for k in h.SHORT}))
    return dict(trial=row, neighbors=votes, verdict=decide(combo, row, votes))


def normalize(value):
    """严格 JSON 的可复算表示。无法估计的统计值由所在记录附原因。"""
    if isinstance(value, dict):
        out = {}
        for k, x in value.items():
            if isinstance(x, float) and not math.isfinite(x):
                out[k] = None
                out[k + "_reason"] = "non_finite"
            else:
                out[k] = normalize(x)
        return out
    if isinstance(value, (tuple, list)):
        return [normalize(x) for x in value]
    if isinstance(value, (int, float, str)) or value is None:
        return value
    return normalize(prior.encode(value))


def validate(doc):
    require(set(doc) == {"schema", "config", "baselines", "trials", "verdicts", "combo",
                         "truncations", "attribution"} and doc["schema"] == SCHEMA, "顶层结构不完整")
    cfg = doc["config"]
    require(len(cfg["inputs"]) == 125 and len(cfg["centers"]) == 8 and
            set(doc["verdicts"]) == set(CENTERS), "输入或中心数量错误")
    require(set(doc["baselines"]) == set(doc["trials"]) == {"BASE_A1", "BASE"}, "缺少双基线")
    for base in BASELINES:
        errors = doc["baselines"][base.code]["max_errors"]
        require(set(errors) == set(e.legacy.WINDOWS) | set(h.JOINT) and
                all(x == 0. for x in errors.values()), "双基线校验未通过")
        trials = doc["trials"][base.code]
        expected = list(points(base))
        require(set(trials) == {k for k, _, _ in expected}, "试验参数点缺失或重复")
        require(len({x for _, x, _ in expected}) == (284 if base == e.BASE_A1 else 240),
                "参数点重复")
        for key, point, role in expected:
            row = trials[key]
            require(row["params"] == asdict(point) and row["role"] == role and
                    row["baseline"] == base.code, "参数或试验角色错位")
            full = base == e.BASE_A1 or role != "neighbor"
            require(set(row["joints"]) == set(h.JOINT if full else h.SHORT), "联合窗缺项")
            if full:
                require(set(row["legs"]) == set(e.legacy.WINDOWS), "单腿缺项")
    require(len(cfg["matrix"]) == 284 and len(cfg["calendar_duals"]) == 4 and
            sum(x["role"] == "ablation" for x in cfg["matrix"].values()) == 44 and
            sum(x["role"] in ("dual", "neighbor") for x in cfg["matrix"].values()) == 232,
            "主网格或消融数量错误")
    cuts = doc["truncations"]
    require(set(cuts) == {*e.US_CUTS, e.OOS_CUT, *e.CORE_CUTS} and
            all(len(group) == 4 and all(r["max_error"] == 0. for r in group.values())
                for group in cuts.values()), "截断未通过")
    for family, n in (("native", 10), ("vwap", 24)):
        require(len(doc["attribution"][family]["reports"]) == n, "归因分组缺失")


def document():
    cfg = configuration(input_fingerprints())
    study = p.Study()
    require(len(study.hashes) == 125 and study.hashes.keys() == cfg["inputs"].keys(), "原始输入不完整")
    baselines, states, pieces = {}, {}, {}
    # 每个工作进程只计算指定中心的变化侧，主进程独立检验基线和截断。
    with ProcessPoolExecutor(max_workers=5) as workers:
        jobs = [workers.submit(compute_family, code) for code in
                sorted(CENTERS, key=lambda k: (CENTERS[k].market != "US", -len(e.vwap_neighbors(CENTERS[k]))))]
        for base in BASELINES:
            baselines[base.code], states[base.code] = build_base(study, base)
        cuts = e.verify_truncations()
        print("物理截断 24 组误差 0.0", flush=True)
        for job in jobs:
            pieces.update(job.result())
    trials = {}
    for base in BASELINES:
        rows = trials[base.code] = {}
        for name, params, role in points(base):
            piece = pieces[base.code, name]
            sides = (piece, None) if params.market == "US" else (None, piece)
            rows[name] = trial_row(states[base.code], base, params, role, *sides)
            if role == "center":
                print("联合回放", base.code, name, flush=True)
    official = trials["BASE_A1"]
    ids = {x: k for k, x, _ in points(e.BASE_A1)}
    verdicts = {}
    for code, params in CENTERS.items():
        votes = [(x, short_delta(official[ids[x]])) for x in e.vwap_neighbors(params)]
        verdicts[code] = decide(params, official[code], votes)
        print(code, verdicts[code]["gates"], flush=True)
    combo = combination(states["BASE_A1"], verdicts, pieces, ids)
    centers = {k: pieces["BASE_A1", k]["legs"] for k in CENTERS}
    attr = e.attribution(study, states["BASE_A1"]["legs"], centers)
    require(configuration(input_fingerprints()) == cfg,
            "回放期间源码或输入变化")
    cfg.update(data_boundaries=data_boundaries(study), historical_comparisons=historical_comparisons())
    doc = normalize(dict(schema=SCHEMA, config=cfg, baselines=baselines, trials=trials,
                         verdicts=verdicts, combo=combo, truncations=cuts, attribution=attr))
    validate(doc)
    return doc


def serialize(doc):
    return (prior.canonical(doc) + "\n").encode("utf-8")


def verify(path=RESULT):
    raw = path.read_bytes()
    saved = h.strict_json(raw.decode("utf-8"))
    validate(saved)
    require(raw == serialize(saved), "证据编码或规范化格式不一致")
    require(saved["config"]["inputs"] == input_fingerprints(), "原始输入指纹不一致")
    require(raw == serialize(document()), "独立全量重放与暂存证据不一致")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        verify()
        print("独立全量重放校验通过", SCHEMA)
    else:
        raw = serialize(document())
        h.strict_json(raw.decode("utf-8"))
        RESULT.write_bytes(raw)
        print("生成完成", RESULT.name, len(raw), "bytes")


if __name__ == "__main__":
    main()
