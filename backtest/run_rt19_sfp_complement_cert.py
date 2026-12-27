"""RT19 离线认证。所有证据均从原始行情、资金费和冻结窗口重建。"""
from __future__ import annotations

import argparse
import hashlib
from collections import Counter
from pathlib import Path

import numpy as np

if __package__:
    from . import rt19_sfp_engine as rt, run_chan_complement_phase3_cert as common
else:
    import rt19_sfp_engine as rt
    import run_chan_complement_phase3_cert as common

e, h, p, d, g, cr = rt.e, rt.gates, rt.prev, rt.d, rt.e.g, rt.e.cr
require, digest, canonical = rt.require, common.digest, common.canonical
US, CR = common.US, common.CR
SCHEMA = "rt19_sfp_complement_v1"
RESULT = Path(__file__).with_name("results_rt19_sfp_complement_cert.json")
CR_CUTS = {e.CORE: common.CR_CUTS, e.OOS: ("2019-12-31 23:59",)}
US_CUTS = common.US_CUTS


def coins(bundle, market):
    return bundle["coins_oos" if market == e.OOS else "coins_main"][40]


def read_windows(manifest, market, limit=None):
    return {(meta["symbol"], t): rows
            for name, meta in manifest["files"].items() if meta["market"] == market
            for t, rows in rt.data.iter_windows(rt.data.OUT_DIR / name)
            if limit is None or t + d.H4 - 1 <= limit}


def prepare_market(bundle, market, manifest, limit=None):
    windows = read_windows(manifest, market, limit)
    prepared = {n: rt.prepare(coins(bundle, market), market, n, windows, manifest)
                for n in rt.sfp.PIVOT_LENGTHS}
    candidates = set().union(*(x.events for x in prepared.values()))
    short = {(x["symbol"], x["bar_4h_ms"]) for x in manifest["short_bar_quarantined"]
             if x["market"] == market and (limit is None or x["close_time"] <= limit)}
    require(candidates == windows.keys() | short, "候选并集与冻结窗口不符")
    return windows, prepared


def volume_stats(prepared):
    values = [v for _, v, _ in prepared.events.values() if v is not None]
    rel = [v.rel_trap_vol for v in values]
    require(rel and np.isfinite(rel).all(), "无有效量能样本")
    levels = [0, 5, 25, 50, 75, 95, 100]
    coverage = {}
    for threshold in (0., .1, .2):
        count = sum(x >= threshold for x in rel)
        coverage[f"{threshold:.2f}"] = dict(count=count, fraction=count / len(rel))
    return dict(events=len(prepared.events), valid=len(rel), **prepared.skips,
                events_sha256=digest(sorted(prepared.events.items())),
                rel_trap_vol={str(q): float(v) for q, v in zip(levels, np.percentile(rel, levels))},
                coverage=coverage, warmup_losses=sum(prepared.history.warmup_losses.values()),
                rank_eligible=sum(v.accepts("CAUSAL_PCT_RANK", .1) for v in values),
                signed_eligible=sum(v.accepts("SIGNED_VOL", .1) for v in values))


def cut_bundle(market, limit):
    # 2019 截点早于 CORE6 档案，仅加载被测市场，保留其全部预热柱。
    if market == e.OOS:
        key, symbols, root, prefix = "oos", cr.OOS6, cr.DATA_CRYPTO_AUDIT, "oos18"
    else:
        key, symbols, root, prefix = "main", cr.CORE6, cr.DATA_CRYPTO_4H, "crypto"
    raw = {s: [b for b in cr.load_crypto_4h_csv(root / f"{prefix}_{s}_4h.csv")
               if b.close_ms <= limit] for s in symbols}
    daily = {s: p.prior.completed_days(bars, limit) for s, bars in raw.items()}
    btc = daily["BTCUSDT"]
    rs = p.prior.relative63(btc)
    assets = {s: p.prior.CoinData(s, bars, daily[s], rs) for s, bars in raw.items()}
    atr = cr.cr_atr_4h(btc, 14)
    days = sorted({b.utc_key for b in raw["BTCUSDT"]})
    atrp = {day: atr[i-1] / btc[i-1].close if i else np.nan for i, day in enumerate(days)}
    bundle = {"coins_" + key: {40: assets}, "btc_atrp_" + key: atrp}
    if market == e.CORE:
        bundle["funding_main"] = {
            s: cr.load_funding_csv(cr.DATA_CRYPTO_AUDIT / f"funding_{s}.csv", limit) for s in symbols}
    return bundle


def check_labels(full, part):
    index, states = rt.price_states(full)
    partial_index, partial_states = rt.price_states(part)
    n = len(partial_states)
    require(list(partial_index.items()) == list(index.items())[:n] and partial_states == states[:n],
            "拒绝区、失效事件或信号时刻错位")
    counts = Counter()
    for i in range(n):
        for k in rt.LOOKBACKS:
            for side in (-1, 1):
                label = rt.classify(partial_states, i, side, k)
                require(label == rt.classify(states, i, side, k), "归因标签前缀不一致")
                counts[label] += 1
    return counts


def us_cut(full, cut):
    part = e.load_us(cut)
    counts = Counter()
    symbols = {u.symbol for pool in e.ref.make_us_pools(full).values() for u in pool}
    for sym in sorted(symbols):
        bars = [b for b in full[sym].bars if b["date"] <= cut]
        if not bars:
            require(sym not in part, "截断前出现未来标的")
            continue
        require(part[sym].bars == bars, "美股日线截断不一致")
        np.testing.assert_array_equal(part[sym].atr14, full[sym].atr14[:len(bars)])
        counts.update(check_labels(full[sym], part[sym]))
    require(counts["FAILED_SAME"] > 0, "无失效标签")
    return dict(max_error=0., labels=dict(counts), bars=sum(counts.values()) // 6)


def crypto_cut(full, market, cut, manifest, frozen, account):
    limit = d.ms(cut) + (59999 if cut.endswith("23:59") else -1)
    part = cut_bundle(market, limit)
    counts = Counter()
    for sym, cd in coins(part, market).items():
        ref = coins(full, market)[sym]
        require(cd.b4h == [b for b in ref.b4h if b.close_ms <= limit]
                and cd.b1d == ref.b1d[:len(cd.b1d)], "加密行情截断不一致")
        for name, values in vars(cd).items():
            if isinstance(values, list) and name not in ("b4h", "b1d"):
                np.testing.assert_array_equal(values, getattr(ref, name)[:len(cd.b4h)])
        if market == e.CORE:
            require(list(zip(*part["funding_main"][sym])) ==
                    [x for x in zip(*full["funding_main"][sym]) if x[0] <= limit], "资金费截断不一致")
        counts.update(check_labels(ref, cd))
    key = "btc_atrp_oos" if market == e.OOS else "btc_atrp_main"
    np.testing.assert_array_equal(list(part[key].values()), [full[key][t] for t in part[key]])
    windows, prepared = prepare_market(part, market, manifest, limit)
    require(windows == {k: v for k, v in frozen[0].items() if k[1]+d.H4-1 <= limit}, "5m 截断错位")
    for length, actual in prepared.items():
        ref = frozen[1][length]
        expected = {k: v for k, v in ref.events.items() if k[1]+d.H4-1 <= limit}
        require(expected == actual.events, "拐点、量能、因果分位或隔离结果不一致")
        # 从全量事件前缀独立还原每条最多 100 项的历史队列。
        history = {}
        for (sym, _), (event, vol, _) in expected.items():
            if vol is not None:
                history.setdefault((market, sym, event.direction, length), []).append(vol.rel_trap_vol)
        require({k: v[-100:] for k, v in history.items()} ==
                {k: list(v) for k, v in actual.history.history.items()}, "量能队列前缀不一致")
    trial = rt.crypto_run(part, rt.CENTER, oos=market == e.OOS, trace=True,
                          prepared=prepared[rt.CENTER.pivot_len])
    return dict(common.prefix(account, trial, limit, True), market=market, limit=limit,
                windows=len(windows), labels=dict(counts),
                events={str(n): len(v.events) for n, v in prepared.items()})


def us_accounts(data, base):
    legs = {k: common.compact(e.us_run(data, k, base)) for k in US}
    inputs = {}
    for key in h.JOINT:
        label, term = key.split("_")
        inputs[key] = p.curve(e.us_run(data, g.POOLS[label], base, start=g.TERMS[term], end=p.CR_END))
    return legs, inputs


def unchanged_errors(reference, independent):
    errors = {}
    for k in US:
        a, b = reference[k], independent[k]
        require(a is not b and a["_eq"] is not b["_eq"], "美股账户复用了基线")
        p.check_exact(b, a)
        errors[k] = d.max_error(a, b)
        require(errors[k] == 0., "未受影响美股单腿发生变化")
    return errors


def account(study, base, frozen, us, point=None):
    legs, inputs = us
    legs = legs.copy()
    for market in CR:
        legs[market] = rt.crypto_run(
            study.bundle, point, baseline=base, oos=market == e.OOS, trace=point == rt.CENTER,
            prepared=frozen[market][1][point.pivot_len] if point else None)
    for k, leg in legs.items():
        require((leg["_dates"][0], leg["_dates"][-1]) == e.WINDOWS[k], "单腿窗口错位")
    return dict(legs=legs, joints=common.joint(inputs, legs))


def stress_and_raw(study, base, frozen, point=None):
    def replay(cfg):
        return rt.crypto_run(study.bundle, point, baseline=base, cfg=cfg,
                             prepared=frozen[e.CORE][1][point.pivot_len] if point else None)

    stress = {k: replay(cfg) for k, pool, cfg in common.stress_configs() if pool == e.CORE}
    crypto = replay(e.crypto_cfg(raw=True))
    raw = {}
    for k in h.SHORT:
        pool = g.POOLS[k.split("_")[0]]
        us = common.compact(e.us_run(study.data, pool, base, start=g.TERMS["59"], end=p.CR_END,
                                     cfg=e.us_cfg(pool == e.PIT, raw=True)))
        raw[k] = dict(us=us, crypto=crypto, joint=g.joint(us, crypto, g.TERMS["59"]))
    return stress, raw


def trial_row(study, run, reference, point, role, errors):
    row = common.evidence(run, reference)
    row.update(params=point, role=role, unchanged=errors, counts={}, blind={}, diagnostics={})
    for k in CR:
        r = run["legs"][k]
        diag = common.blind_spot(reference["legs"][k], r, coins(study.bundle, k))
        row["counts"][k] = r["comp_fills"]
        row["blind"][k] = diag["net"]
        if k == e.CORE:
            row["blind"]["correlation"] = diag["correlation"]
        if role == "center":
            risk = common.trace_risk(r)
            risk["max_comp"] = risk.pop("max_chop")
            diag["risk"] = risk
        else:
            diag = {key: diag[key] for key in ("net", "correlation", "opportunity", "year_2021")
                    if key in diag}
        diag.update({field: r[field] for field in rt.SKIPS.values()})
        row["diagnostics"][k] = diag
    return row


def decision(rows):
    center = rows["center"]
    neighbors = {point: {k: rows[f"neighbor_{i}"]["delta"]["joints"][k]["calmar"] for k in h.SHORT}
                 for i, point in enumerate(rt.NEIGHBORS, 1)}
    return rt.judge_sfp(**center["delta"], unchanged=center["unchanged"], blind=center["blind"],
                        counts=center["counts"], friction=center["friction_delta"],
                        winners={k: v["loss"] for k, v in center["winners"].items()},
                        neighbors=neighbors, paths=center["paths"])


def configuration():
    config = common.configuration()
    for key in ("centers", "grid", "controls", "crises"):
        del config[key]
    config["stress"] = {k: v for k, v in config["stress"].items() if v[0] == e.CORE}
    for path in map(Path, (__file__, rt.__file__, rt.sfp.__file__, rt.data.__file__)):
        config["sources"][path.name] = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    config.update(cutoffs=dict(crypto=CR_CUTS, us=US_CUTS), matrix=list(rt.matrix()),
                  attribution=dict(seed=20261227, runs=5000, lookbacks=rt.LOOKBACKS))
    return config


def input_fingerprints():
    paths = p.prior.us_files() + p.prior.crypto_files()
    return {path.relative_to(cr.ROOT_DIR).as_posix(): rt.data.source_sha256(path) for path in paths}


def document():
    config = configuration()
    manifest = rt.data.verify()
    require(len(manifest["files"]) == 12 and manifest["windows"] == 6661 and manifest["rows"] == 319704
            and manifest["windows"] + len(manifest["short_bar_quarantined"]) == 6667, "冻结规模不符")
    fingerprints = input_fingerprints()
    study = p.Study()
    require(len(fingerprints) == 125 and fingerprints.keys() == study.hashes.keys(), "原始指纹集合不符")
    frozen = {k: prepare_market(study.bundle, k, manifest) for k in CR}
    inputs = dict(config=config, config_sha256=digest(config), fingerprints=fingerprints, manifest=manifest,
                  volume={k: {str(n): volume_stats(v) for n, v in frozen[k][1].items()} for k in CR},
                  baselines={}, trials={}, attribution={}, truncations={})
    print("冻结候选 6667 窗，量能分布核对完成", flush=True)
    # 试验侧从原始美股日线重新建指标和账户，同基准的 28 个纯加密参数点共享该侧结果。
    independent_data = e.load_us()
    for base in e.BASELINES:
        reference = account(study, base, frozen, us_accounts(study.data, base))
        if base == e.BASE_A1:
            official = reference["legs"]
        errors = common.check_baseline(study, base, reference["legs"], reference["joints"])
        us = us_accounts(independent_data, base)
        unchanged = unchanged_errors(reference["legs"], us[0])
        print(base.code, "四条美股单腿独立重跑最大误差", max(unchanged.values()), flush=True)
        stress, raw = stress_and_raw(study, base, frozen)
        inputs["baselines"][base.code] = dict(
            common.evidence(reference), max_errors=errors, returns=common.raw_pairs(raw),
            friction={k: common.summary(v) for k, v in stress.items()})
        rows = inputs["trials"][base.code] = {}
        for model, point, role in rt.matrix():
            if model != base:
                continue
            run = account(study, base, frozen, us, point)
            row = trial_row(study, run, reference, point, role, unchanged)
            if role == "center":
                trial_stress, trial_raw = stress_and_raw(study, base, frozen, point)
                row.update(friction={k: common.summary(v) for k, v in trial_stress.items()},
                           friction_delta=common.deltas(stress, trial_stress),
                           winners={k: p.winner_check(official[k], v) for k, v in run["legs"].items()},
                           returns=common.raw_pairs(trial_raw),
                           paths={k: h.coupled_calmar(raw[k], trial_raw[k]) for k in h.SHORT})
                if base == e.BASE_A1:
                    for market, cuts in CR_CUTS.items():
                        for cut in cuts:
                            inputs["truncations"][cut] = crypto_cut(
                                study.bundle, market, cut, manifest, frozen[market], run["legs"][market])
                            print("物理截断", cut, "误差 0.0", flush=True)
                key = role
            else:
                points = rt.NEIGHBORS if role == "neighbor" else rt.ABLATIONS
                key = f"{role}_{points.index(point)+1}"
            rows[key] = row
        require(len(rows) == 28, "参数矩阵不完整")
        print(base.code, "主网格 18 点，消融 10 点", flush=True)
        inputs["attribution"][base.code] = {
            k: rt.attribution(k, r, study.data if k in US else coins(study.bundle, k), official[k])
            for k, r in reference["legs"].items()}
        print(base.code, "六池只读归因完成", flush=True)
    for cut in US_CUTS:
        inputs["truncations"][cut] = us_cut(study.data, cut)
        print("物理截断", cut, "误差 0.0", flush=True)
    verdict = decision(inputs["trials"][e.BASE_A1.code])
    require(input_fingerprints() == fingerprints and digest(configuration()) == inputs["config_sha256"]
            and rt.data.verify() == manifest, "回放期间输入或配置发生变化")
    return dict(schema_version=SCHEMA, inputs=inputs, inputs_sha256=digest(inputs),
                verdicts={rt.ROUTE: verdict})


def verify(path=RESULT):
    raw = Path(path).read_bytes()
    require(b"\r" not in raw and raw.endswith(b"\n") and not raw.startswith(b"\xef\xbb\xbf"),
            "认证文件必须使用 UTF-8 无 BOM 和 LF")
    saved = h.strict_json(raw.decode("utf-8"))
    require(saved.get("schema_version") == SCHEMA and "inputs" in saved, "认证版本或证据错误")
    require(saved.get("inputs_sha256") == digest(saved["inputs"]), "输入摘要不符")
    rebuilt = document()
    require(canonical(saved) == canonical(rebuilt), "全量重放与认证文件不一致")
    return rebuilt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        doc = verify()
        print("全量原始数据重放核验通过")
    else:
        doc = document()
        temp = RESULT.with_suffix(".json.tmp")
        temp.write_bytes((canonical(doc) + "\n").encode("utf-8"))
        temp.replace(RESULT)
        print("生成", RESULT.name)
    verdict = doc["verdicts"][rt.ROUTE]
    print(SCHEMA, "双基线实例", sum(map(len, doc["inputs"]["trials"].values())),
          "邻点通过", verdict["votes"], "/ 17", "门禁", verdict["gates"], "通过", verdict["passed"])


if __name__ == "__main__":
    main()

