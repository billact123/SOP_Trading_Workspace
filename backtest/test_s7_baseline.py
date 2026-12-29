"""S7 历史回放验收。全部读取本地原始行情，不依赖已生成的实验结果。"""
import json
import shutil
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from backtest import run_s7_baseline as study
from backtest.fetch_s7_supplement import CUTOFF, DAY, SUPPLEMENT, TICKERS
from backtest.s7_selection import Panel, engine, load_data, replay, screen


@pytest.fixture(scope="module")
def base():
    return engine.cr.load_all_clean_us_data()


@pytest.fixture(scope="module")
def panel(base):
    return Panel(load_data(base))


@pytest.fixture(scope="module")
def full(panel):
    return {mode: replay(panel, mode, study.FIRST) for mode in study.MODES}


def test_sources(base, panel):
    inputs = engine.input_metadata(base)
    ref = json.loads(engine.RESULT.read_text(encoding="utf-8"))
    assert inputs["source_sha256"] == ref["metadata"]["source_sha256"]
    assert len(base) == 106 and len(panel.stocks) == 104
    assert set(panel.current) - set(engine.ref.Q4_NEW34_SYMS) == {t + "USDT" for t in TICKERS}
    assert set(engine.ref.Q4_NEW34_SYMS) - set(panel.current) - set(panel.etfs) == {
        t + "USDT" for t in ("GS", "JPM", "NFLX", "QCOM", "XOM")}
    totals = dict(ACN=6384, PANW=3616, REGN=7025, SHOP=2904, SPOT=2183)
    for ticker in TICKERS:
        u = panel.stocks[ticker + "USDT"]
        assert len(u.bars) == totals[ticker] and u.bars[-1]["date"] == CUTOFF
        assert all(0 < r["low"] <= min(r["open"], r["close"]) <= max(r["open"], r["close"])
                   <= r["high"] and r["volume"] > 0 for r in u.bars)


def test_corrupt_supplement_rejected(base, tmp_path):
    (tmp_path / "us27y_ACN_1d.csv").write_bytes(b"header\n")
    with pytest.raises(ValueError, match="校验失败"):
        load_data(base, tmp_path)


def test_parity(panel):
    assert study.check_screen(panel)["ranked"] == 104


def test_live_entry_parity_with_local_inputs(panel, monkeypatch, tmp_path):
    # 模拟线上入口，只注入同日行情和同一母池，隔离网络、持仓及排名缓存。
    def local_loader(universe, awareness, **kwargs):
        bars, spy, outside = screen._load_offline_us_bars(awareness, universe)
        return bars, spy, outside, {}

    monkeypatch.setattr(screen, "_load_live_us_bars", local_loader)
    monkeypatch.setattr(screen, "_last_us_session", lambda: CUTOFF)
    monkeypatch.setattr(screen, "evaluate_crypto_universe", lambda *a, **kw: ([], []))
    monkeypatch.setattr(screen, "BOT_DIR", tmp_path)
    report = screen.run_screening(source="live", scope="binance_all", us_cfg_path=study.CONFIG,
                                  awareness_path=SUPPLEMENT / "neutral.yaml", enable_fundamentals=False)
    inside, outside = panel.snapshot(CUTOFF, panel.current, set())
    assert {r.symbol: (r.s7_rank, r.s7_quant_score, r.verdict, r.sector) for r in inside + outside} == {
        r["symbol"]: (r["s7_rank"], r["s7_quant_score"], r["verdict"], r["sector"])
        for r in report["in_pool"] + report["out_pool"] if r["s7_rank"]}
    assert "在架状态未确认" in report["coverage"]["swap_blockers"]
    assert not report["swaps"] and not (tmp_path / "data").exists()


def test_admission(panel):
    sym = "SPOTUSDT"
    u = panel.stocks[sym]
    for i in (208, 209):
        day = u.bars[i]["date"]
        _, out = panel.snapshot(day, set(), set())
        assert (sym in {r.symbol for r in out}) == (i == 209)
    with pytest.raises(ValueError, match="行情不完整"):
        panel.snapshot(u.bars[208]["date"], {sym}, set())


def test_controls(base, panel):
    assert study.prior_experiment(base)["cagr_pct"] == 17.31
    original = engine.us_run(base, engine.Q4, engine.BASE_A1)
    selected = set(engine.ref.Q4_NEW34_SYMS) - set(panel.etfs)
    replica = engine.us_run(panel.data, engine.PIT, engine.BASE_A1, start=study.RECENT,
                            membership=lambda day, held: selected, sector_map=panel.sectors)
    for key in ("_dates", "_eq", "_entries", "_trade_log", "_idle_frac"):
        assert original[key] == replica[key]


def test_quarters(panel, full):
    controlled = full["strict"]["events"]
    events = full["conditional"]["events"]
    assert events[0] == controlled[0] and not events[0]["before"]
    assert len(events) == len(controlled) == 108
    assert all(e["after"] == controlled[0]["after"] and not e["swaps"] for e in controlled)
    assert [e["effective"] for e in events] == [
        day for day in engine.rebalance_dates(panel.qqq, "Q") if study.FIRST <= day <= CUTOFF]
    seen_held = seen_red = seen_yellow = False
    for i, e in enumerate(events):
        assert panel.qqq.by_date[e["effective"]] == 1 + panel.qqq.by_date[e["as_of"]]
        assert 45 <= e["ranked"] <= 104
        assert max(e["sectors"].values()) <= 9
        assert len(set(e["after"])) == 28 and len(e["swaps"]) <= 5
        assert set(e["held"]) <= set(e["after"])
        if not i:
            continue
        assert e["before"] == events[i - 1]["after"]
        assert set(e["after"]) - set(e["before"]) == {s["in_symbol"] for s in e["swaps"]}
        assert set(e["before"]) - set(e["after"]) == {s["out_symbol"] for s in e["swaps"]}
        seen_held |= bool(set(e["held"]) & e["flagged"].keys())
        for s in e["swaps"]:
            assert s["in_symbol"] in e["pending"] and s["out_is_held"] is False
            assert s["in_binance_vol_24h_m"] is None and s["in_binance_spread_pct"] is None
            if s["out_verdict"].startswith("🟡"):
                seen_yellow = True
                assert s["out_rank"] > 45 and s["in_score"] > s["out_score"] + 3
            else:
                seen_red = True
                assert s["out_verdict"].startswith("🔴")
    assert seen_held and seen_red and seen_yellow
    assert all(signal < day for day, *_, signal in full["conditional"]["_entries"])


def test_pairing_same_when_verified(panel, full):
    # 仅本测试提供模拟核验值，验证公开入口与条件路径使用同一配对逻辑。
    tested = 0
    for event in full["conditional"]["events"][1:]:
        inside, outside = panel.snapshot(event["as_of"], set(event["before"]), set(event["held"]))
        assert not screen.build_us_swap_plan(inside, outside)
        passing = [replace(r, verdict=screen.APPROVED, binance_online=True, binance_vol_24h_m=5.,
                           binance_spread_pct=.25) for r in outside if r.verdict == screen.PENDING]
        actual = screen.build_us_swap_plan(inside, passing)
        assert [(x["out_symbol"], x["in_symbol"]) for x in actual] == [
            (x["out_symbol"], x["in_symbol"]) for x in event["swaps"]]
        tested += len(actual)
    assert tested > 0


@pytest.mark.parametrize("cut", ["2012-12-31", "2022-06-30"])
def test_physical_prefix(tmp_path, cut, panel, full):
    # 磁盘上另建仅含截点及以前记录的输入。重建全部行情、技术指标、选池与交易记账。
    ceiling = int(datetime.fromisoformat(cut).replace(tzinfo=timezone.utc).timestamp() * 1000) + DAY
    data = engine.cr.DATA_US_27Y
    shutil.copyfile(data / "meta_27y.json", tmp_path / "meta_27y.json")
    for source in [*data.glob("*.csv"), *SUPPLEMENT.glob("*.csv")]:
        with source.open("rb") as src, (tmp_path / source.name).open("xb") as dst:
            dst.write(next(src))
            for line in src:
                if line.strip() and int(line.split(b",", 1)[0]) < ceiling:
                    dst.write(line)
    short = Panel(load_data(engine.cr.load_all_clean_us_data(tmp_path, max_date_inclusive=cut),
                            tmp_path, cut))
    assert all(u.bars[-1]["date"] <= cut for u in short.data.values())
    for mode, original in full.items():
        actual = replay(short, mode, study.FIRST, cut)
        n = sum(day <= cut for day in original["_dates"])
        assert actual["_dates"][-1] == cut
        for k in ("_dates", "_eq", "_idle_frac"):
            assert actual[k] == original[k][:n]
        assert actual["events"] == [e for e in original["events"] if e["effective"] <= cut]
        assert actual["_entries"] == [e for e in original["_entries"] if e[0] <= cut]
        assert actual["_trade_log"] == [t for t in original["_trade_log"] if t["end"] <= cut]
        assert all(v == panel.ranks[k] for k, v in short.ranks.items())
