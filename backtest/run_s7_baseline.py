"""在仓库根目录执行 python -m backtest.run_s7_baseline。仅写本次研究目录。"""
import argparse
import csv
import io
import json
from pathlib import Path

from . import run_dir_b_us_alpha_expansion as b
from . import run_stock_selection_27y_tournament as old
from .fetch_s7_supplement import CUTOFF, SUPPLEMENT, checksum
from .s7_selection import CONFIG, SIZE, Panel, load_data, replay, require, screen

RESULTS = Path(__file__).with_name("results_s7_baseline")
FIRST, RECENT = "2000-01-01", "2017-01-01"
MODES = ("strict", "conditional")


def prior_experiment(data):
    """用旧引擎、旧母池和旧参数原样复现 17.31% 的来源。"""
    qqq, spy = data["QQQUSDT"], data["SPYUSDT"]
    result = old.run_us_with_selection(
        b.ref.make_us_pools(data)[b.PIT], qqq, spy, *b.cr.build_clean_us_macro(qqq, data["VIX"]),
        b.cr.build_clean_spy_r63(spy), "S7_TRI_SMOOTH", FIRST, CUTOFF, "QUARTERLY", 30, 1., 45, 20)
    path = Path(__file__).with_name("results_stock_selection_27y_tournament.json")
    rows = json.loads(path.read_text(encoding="utf-8"))["t2_freq_and_buffer"]
    prior = next(r for r in rows if r["formula"] == "S7_TRI_SMOOTH" and "缓冲区" in r["name"])
    require(old.strip_priv(result) == prior["full_27y"], "旧 S7 季度缓冲实验复算不一致")
    return result


def check_screen(panel):
    """同一收盘日、同一配置、同一母池，逐字段核对独立加载的离线报告。"""
    report = screen.run_screening(source="offline", scope="us_broad",
                                  awareness_path=SUPPLEMENT / "neutral.yaml")
    coverage = report["coverage"]
    require(coverage["valid"] == 34 and coverage["ranked"] == 104 and not coverage["missing"]
            and coverage["session"] == CUTOFF and not report["swaps"], "离线扫描覆盖或门槛异常")
    inside, outside = panel.snapshot(CUTOFF, panel.current, set())
    expected = {r["symbol"]: r for r in report["in_pool"] + report["out_pool"] if r["s7_rank"]}
    fields = ("s7_quant_score", "s7_rank", "final_score", "sector", "buffer_status", "verdict",
              "med_dollar_vol_126d_m", "atr_pct_med126", "rs126_excess", "smoothness_pct")
    require(set(expected) == set(panel.stocks), "离线母池不同")
    for row in inside + outside:
        for k in fields:
            require(getattr(row, k) == expected[row.symbol][k], f"筛选分歧 {row.symbol} {k}")
    return dict(session=CUTOFF, configured=34, ranked=len(expected), checked_fields=fields,
                differences=0, swaps=len(report["swaps"]))


def stats(run):
    result = b.describe(run)
    curve = b.cr.summarize_curve(run["_dates"], run["_eq"], 252. if "_idle_frac" in run else 365.25)
    for key in ("sharpe", "maxuw_months", "yearly"):
        result[key] = curve[key]
    if "_entries" in run:
        result.update(entries=len(run["_entries"]), dropped=run["diagnostics"]["dropped"])
    if "events" in run:
        events = run["events"]
        swaps = sum(len(e["swaps"]) for e in events)
        result.update(quarters=len(events), swaps=swaps,
                      swaps_per_year=swaps * 252 / len(run["_eq"]),
                      turnover_pct=100 * swaps / SIZE / max(1, len(events) - 1),
                      held_checks=sum(len(e["held"]) for e in events),
                      max_sector=max(max(e["sectors"].values()) for e in events),
                      max_swaps=max(len(e["swaps"]) for e in events),
                      min_ranked=min(e["ranked"] for e in events))
        result["sha256"]["events"] = b.digest(events)
    return result


def csv_bytes(header, rows):
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def artifacts(runs, rankings, info):
    files = {}
    files["daily.csv"] = csv_bytes(("scenario", "date", "equity"), (
        (label, day, value) for label, r in runs.items()
        for day, value in zip(r["_dates"], r["_eq"], strict=True)))
    files["rankings.csv"] = csv_bytes(
        ("sample", "as_of", "symbol", "rank", "score", "dv126_m", "atr126_pct", "rs126_pct", "smoothness"),
        ((name, day, *row) for name, table in rankings.items()
         for day, rows in sorted(table.items()) for row in rows))
    files["quarters.jsonl"] = "".join(
        b.canonical(dict(scenario=label, **event)) + "\n"
        for label, r in runs.items() for event in r.get("events", [])).encode("utf-8")
    files["entries.csv"] = csv_bytes(("scenario", "date", "symbol", "engine", "price", "amount", "signal"),
                                     ((label, *row) for label, r in runs.items() for row in r.get("_entries", [])))
    info["cases"] = {label: stats(r) for label, r in runs.items()}
    info["outputs"] = {name: checksum(content) for name, content in files.items()}
    files["summary.json"] = (json.dumps(info, ensure_ascii=False, allow_nan=False,
                                        sort_keys=True, indent=2) + "\n").encode("utf-8")
    return files


def recompute():
    base = b.cr.load_all_clean_us_data()
    inventory = b.input_metadata(base)
    reference = json.loads(b.RESULT.read_text(encoding="utf-8"))
    require(inventory["source_sha256"] == reference["metadata"]["source_sha256"], "原始库发生变化")
    panel = Panel(load_data(base))
    old_q4 = set(b.ref.Q4_NEW34_SYMS) - set(panel.etfs)
    info = dict(as_of=CUTOFF, current=sorted(panel.current), etfs=panel.etfs, old_q4=sorted(old_q4),
                source_count=len(inventory["source_sha256"]), source_digest=b.digest(inventory["source_sha256"]),
                inputs={p.name: checksum(p.read_bytes()) for p in
                        (CONFIG, SUPPLEMENT / "manifest.json", SUPPLEMENT / "neutral.yaml")},
                sectors=panel.sectors, screen=check_screen(panel))
    runs = {"original_s7": prior_experiment(base)}
    controls = reference["baselines"]["BASE_A1"]
    for name, pool in (("pit_2000", b.PIT), ("q4_2017", b.Q4)):
        actual = b.us_run(base, pool, b.BASE_A1)
        errors = b.check_us(b.reference_us(base, pool, b.BASE_A1), actual)
        require(max(errors.values()) == 0 and b.describe(actual)["sha256"] == controls["legs"][pool]["sha256"],
                f"原基准漂移 {pool}")
        runs[name] = actual
    info["reproduced"] = list(runs)
    print("原输入、旧基准、离线同日校验通过", flush=True)

    # 固定名单仅作事后对照，沿用历史引擎自身的上市后预热。动态名单另按 210 根准入。
    def fixed(start, end):
        return b.us_run(panel.data, b.PIT, b.BASE_A1, start=start, end=end,
                        membership=lambda day, held: panel.current, sector_map=panel.sectors)

    for start, end, suffix in ((FIRST, CUTOFF, "2000"), (FIRST, "2016-12-31", "early"),
                               (RECENT, CUTOFF, "2017")):
        for mode in MODES:
            runs[f"{mode}_{suffix}"] = replay(panel, mode, start, end)
        if suffix != "2000":
            runs[f"pit_{suffix}"] = b.us_run(base, b.PIT, b.BASE_A1, start=start, end=end)
        print("分段复算完成", start, end, flush=True)
    runs["current_2017"] = fixed(RECENT, CUTOFF)
    for mode in MODES:
        runs[f"{mode}_slip10"] = replay(panel, mode, FIRST, slip_side=.001)

    # 保持新版引擎和新规则，只移除新增五股，单独测量补数影响。
    smaller = Panel(base)
    smaller.cache = {k: v for k, v in panel.cache.items() if k[1] in smaller.stocks}
    runs["conditional_99"] = replay(smaller, "conditional", FIRST)
    rankings = {"main": panel.ranks, "original_99": smaller.ranks}
    del smaller
    # 仅为检验均线起算日的影响，另做全部历史预热对照。
    unbounded = Panel(panel.data, full_history=True)
    runs["conditional_full_history"] = replay(unbounded, "conditional", FIRST)
    rankings["full_history"] = unbounded.ranks
    del unbounded
    coins, info["crypto"] = b.crypto_accounts(b.ref.load_crypto_bundle())
    for term, start in b.TERMS.items():
        year = start[:4]
        for mode in (*MODES, "current", "q4", "pit"):
            if mode in MODES:
                account = replay(panel, mode, start, b.END)
            elif mode == "current":
                account = fixed(start, b.END)
            else:
                pool = b.Q4 if mode == "q4" else b.PIT
                account = b.us_run(base, pool, b.BASE_A1, start=start, end=b.END)
            runs[f"{mode}_{year}"] = account
            joint = b.joint(account, coins[term][1], start)
            if mode in ("q4", "pit"):
                expected = controls["joint"][f"{mode.upper()}_{term}"]
                require(b.describe(joint)["sha256"] == expected["sha256"], "联合对照基线漂移")
            runs[f"joint_{mode}_{year}"] = joint
    return artifacts(runs, rankings, info)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true", help="重新计算并逐字节对比，不写结果")
    args = parser.parse_args()
    files = recompute()
    if not args.verify:
        RESULTS.mkdir(exist_ok=True)
    for name, payload in files.items():
        path = RESULTS / name
        if args.verify:
            require(path.read_bytes() == payload, f"复算差异 {name}")
        else:
            path.write_bytes(payload)
        print("复算一致" if args.verify else "已写入", name, checksum(payload))


if __name__ == "__main__":
    main()
