"""RT19 第一阶段：因果事件、本地真实候选及独立临时目录内的模拟冻结。"""
import csv
import hashlib
import json
import math
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

if __package__:
    from . import fetch_crypto_sfp_5m_windows as f, rt19_sfp_detector as d
else:
    import fetch_crypto_sfp_5m_windows as f
    import rt19_sfp_detector as d


def bar(high=10, low=6, *, op=8, close=8, volume=48, ts=0):
    return NS(open=op, high=high, low=low, close=close, volume=volume,
              open_ms=ts, close_ms=ts + d.H4 - 1)


def test_scan_all_levels_body_cross_and_nearest():
    # 新近的 11 已经穿实体，若提前停止会漏掉较老的 13 和 15。
    bars = [bar(), bar(15), bar(), bar(13), bar(), bar(11), bar(),
            bar(16, close=12), bar(17)]
    event, = d.detect_sfp(bars, 1)
    assert event.idx == 7 and event.bearish == d.Pivot(3, 4, 13)
    assert event.direction == -1 and event.target == 13
    mirror = [bar(30-b.low, 30-b.high, op=30-b.open, close=30-b.close) for b in bars]
    event, = d.detect_sfp(mirror, 1)
    assert event.bullish == d.Pivot(3, 4, 17)
    assert event.direction == 1 and event.target == 17


def test_unbounded_pool_and_strict_body():
    bars = [bar()]
    for level in range(210, 10, -1):
        bars.extend([bar(level), bar()])
    bars += [bar(211, op=209), bar(212)]
    event, = d.detect_sfp(bars, 1)
    assert event.target == 210 and event.bearish.pivot_idx == 1


def test_equal_extremes_touches_and_double_sweep():
    assert not list(d.detect_sfp([bar(), bar(12, 4), bar(12, 4), bar(), bar(13, 3)], 1))
    bars = [bar(), bar(14, 2), bar(), bar(12, 4), bar(), bar(12, 4), bar(15, 1), bar(16, 0)]
    event, = d.detect_sfp(bars, 1)
    assert event.idx == 6 and event.direction == 0 and event.target is None
    assert (event.bearish.level, event.bullish.level) == (12, 4)
    assert all(not state.active and not state.failed for state in d.rejection_zones(bars, 1))


def test_confirmation_and_opposite_snapshot():
    bars = [bar(), bar(), bar(12), bar(), bar(), bar(low=3), bar(), bar(13), bar(14, 2)]
    events = list(d.detect_sfp(bars, 2))
    first = events[0]
    assert first.bearish == d.Pivot(2, 4, 12) and first.idx == 7
    assert first.opposite_level == 3
    for n in range(1, len(bars)+1):
        assert list(d.detect_sfp(bars[:n], 2)) == [e for e in events if e.idx < n]


@pytest.mark.parametrize("side", [-1, 1])
@pytest.mark.parametrize("age", [1, 12, 13])
def test_failure_once_strict_close_and_lifetime(side, age):
    bars = [bar()]*17 + [bar(12), bar(), bar(13)] + [bar(14, close=13)]*(age-1)
    bars += [bar(15, close=14), bar(16, close=15)]
    if side > 0:
        bars = [bar(20-b.low, 20-b.high, op=12, close=20-b.close) for b in bars]
    states = list(d.rejection_zones(bars, 1, [100]*len(bars)))
    zone, = states[19].active
    assert zone.display_width == 25 and not states[19].failed
    assert zone.failure_direction == -side
    assert [s.idx for s in states if zone in s.failed] == ([19+age] if age <= 12 else [])
    assert zone not in states[-1].active


def window(ts=0):
    return [d.Bar5m(ts, ts+i*d.M5, 8, 10, 6, 8, 1., .25, ts+(i+1)*d.M5-1) for i in range(48)]


def event(side=-1, length=5, level=11, idx=19):
    p = d.Pivot(9, 9+length, level)
    return d.SfpEvent(idx, length, p if side < 0 else None, p if side > 0 else None, None)


def test_relative_volume_includes_current_strict_subbars_and_doji():
    rows = window()
    rows[0] = rows[0]._replace(high=13, low=3, close=9)
    rows[1] = rows[1]._replace(high=12, low=4, close=7)
    rows[2] = rows[2]._replace(high=12, low=4)
    rows[3] = rows[3]._replace(high=11, low=5)
    bars = [bar(volume=8)]*19 + [bar(13, 3), bar(volume=9999)]
    h = d.VolumeHistory()
    def measure(e):
        return h.evaluate("CORE6", "A", bars, e, rows, anomaly_quarantined=False)
    short, long = measure(event()), measure(event(1, level=5))
    assert short.rel_trap_vol == .075 and long.rel_trap_vol == .225
    assert short.signed_rel_trap_vol == long.signed_rel_trap_vol == .1
    assert not short.accepts("TAKER", .1) and short.accepts("SIGNED_VOL", .1)
    assert short.accepts("TAKER", 0) and not short.accepts("CAUSAL_PCT_RANK", 0)
    assert measure(event(length=6, level=12)).rel_trap_vol == .025


def test_queue_exclusions_strict_ties_eviction_and_grouping():
    h = d.VolumeHistory()
    bars = [bar(volume=100)]*125
    def measure(i, buy, market="CORE6", sym="A", e=None, anomaly=False):
        rows = window()
        rows[0] = rows[0]._replace(high=12, taker_buy_base_volume=buy)
        return h.evaluate(market, sym, bars, e or event(idx=i), rows, anomaly_quarantined=anomaly)
    assert measure(19, 0, anomaly=True) is None
    assert measure(20, 0, e=replace(event(idx=20), bullish=d.Pivot(8, 13, 4))) is None
    assert not h.history
    for i in range(21, 121):
        assert measure(i, 0 if i < 71 else .5).causal_pct_rank is None
    key = ("CORE6", "A", -1, 5)
    assert h.warmup_losses[key] == 100
    score = measure(121, .5)
    assert score.causal_pct_rank == .5 and score.accepts("CAUSAL_PCT_RANK", .2)
    assert measure(122, .5).causal_pct_rank == .49
    for i in (122, 121):
        with pytest.raises(ValueError, match="严格递增"):
            measure(i, .5)
    assert measure(123, 1, market="OOS6").causal_pct_rank is None
    assert measure(123, 1, sym="B").causal_pct_rank is None
    assert measure(123, 1, e=event(length=4, idx=123)).causal_pct_rank is None
    assert measure(123, 1, e=event(1, level=7, idx=123)).causal_pct_rank is None


@pytest.mark.parametrize("vol", [0, -1, math.nan, math.inf, 1e308])
def test_bad_denominator_never_enters_queue(vol):
    h = d.VolumeHistory()
    assert h.evaluate("OOS6", "X", [bar(volume=vol)]*20, event(), window(),
                      anomaly_quarantined=False) is None
    assert not h.history


@pytest.mark.parametrize("changes", [
    dict(open_time=0), dict(close_time=0), dict(bar_4h_ms=1), dict(low=-1),
    dict(open=math.inf), dict(high=math.nan), dict(close=-1), dict(volume=-1),
    dict(taker_buy_base_volume=math.nan), dict(taker_buy_base_volume=-1),
    dict(taker_buy_base_volume=1+2e-12), dict(low=9),
])
def test_invalid_subbar_even_without_volume_filter(changes):
    rows = window()
    rows[1] = rows[1]._replace(**changes)
    with pytest.raises(ValueError):
        d.VolumeHistory().evaluate("CORE6", "A", [bar()]*20, event(), rows, anomaly_quarantined=False)


def test_reconciliation_thresholds():
    rows = window()
    rows[0] = rows[0]._replace(high=10+9e-8, taker_buy_base_volume=1+1e-12)
    assert not f.reconcile(bar(), rows)
    rows[0] = rows[0]._replace(high=10.1, volume=1.96)
    diffs = f.reconcile(bar(), rows)
    assert diffs["high"]["rel_diff"] == .01 and diffs["volume"]["rel_diff"] == .02
    diffs = f.reconcile(bar(volume=0), rows)
    assert diffs["volume"]["rel_diff"] is None
    assert diffs["volume"]["abs_diff"] == 48.96


@pytest.mark.parametrize("market, count", [("CORE6", 1), ("OOS6", 6)])
def test_reconciliation_market_and_pool_caps(market, count):
    f._check_limits(market, count, 200, 30)
    f._check_limits(market, count, 201, 16)
    for n, total, combined in ((count, 199, count), (count+1, 200, count+1), (count, 200, 31)):
        with pytest.raises(ValueError, match="对账异常超限"):
            f._check_limits(market, n, total, combined)


@pytest.fixture
def mock_pool(tmp_path, monkeypatch):
    """200 个候选，默认首窗有一个持续小偏差。预热的拐点必须参与首窗。"""
    pool = replace(f.POOLS[1], symbols=("ETHUSDT",), source="{}.csv")
    monkeypatch.setattr(f, "POOLS", (pool,))
    monkeypatch.setattr(f, "DATA", tmp_path)
    monkeypatch.setattr(f, "OUT_DIR", tmp_path / "frozen")
    monkeypatch.setattr(f.time, "sleep", lambda _: None)
    path = tmp_path / "ETHUSDT.csv"
    with path.open("w", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(("open_time", "close_time", *f.FIELDS))
        for i in range(-14, 200*16):
            ts = pool.start + i*d.H4
            high = {0: 111, 8: 110}.get(i % 16, 105)
            w.writerow((ts, ts+d.H4-1, 100, high, 90, 100, 48))
        w.writerow((pool.end, pool.end+d.H4-1, 100, 120, 90, 100, 48))
    calls = []
    def get(self, url, *, params, timeout):
        ts, limit = params["startTime"], params["limit"]
        assert url == "https://api.binance.com/api/v3/klines"
        assert params["interval"] == "5m" and params["endTime"] == ts+limit*d.M5-1
        assert limit in (48, 17*48)
        calls.append((params["symbol"], ts, limit))
        raw = []
        for start in range(ts, params["endTime"], 16*d.H4):
            high = 110.5 if start == pool.start else 111
            raw.extend([r.open_time, "100", str(high), "90", "100", "1", r.close_time, "100", 2, "0.25"]
                       for r in window(start))
        return NS(raise_for_status=lambda: None, json=lambda: raw)
    monkeypatch.setattr(f.requests.Session, "get", get)
    return pool, calls, path


@pytest.fixture
def frozen(mock_pool, monkeypatch):
    pool, calls, path = mock_pool
    assert f.main([]) == 0
    assert len(calls) == 101 and calls[:2] == [
        ("ETHUSDT", pool.start, 816), ("ETHUSDT", pool.start, 48)]
    assert all(t+n*d.M5 <= pool.end for _, t, n in calls)
    monkeypatch.setattr(f.requests, "Session", lambda: pytest.fail("离线校验不允许发起 HTTP"))
    return f.OUT_DIR / "OOS6_ETHUSDT_5m.csv", f.OUT_DIR / "manifest.json", path


def test_mock_fetch_retry_quarantine_and_offline_verify(frozen):
    file, manifest, _ = frozen
    assert f.main(["--verify"]) == 0
    data = json.loads(manifest.read_bytes())
    assert data["windows"] == 200 and data["rows"] == 9600
    anomaly, = data["reconcile_anomalies"]
    assert anomaly["anomaly_quarantined"] and anomaly["fields"]["high"]["aggregate_5m"] == 110.5
    assert anomaly["bar_4h_ms"] == f.POOLS[0].start
    assert file.read_bytes().splitlines()[1].split(b",")[7] == b"0.25"


@pytest.mark.parametrize("autocrlf", ["true", "false"])
def test_git_checkout_offline_verify(frozen, tmp_path, monkeypatch, autocrlf):
    """实际执行 Git 检出过滤，既有行情允许 CRLF，三类冻结产物必须保持 LF。"""
    csv_file, manifest, source = frozen
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-c", f"core.autocrlf={autocrlf}", *args], cwd=repo)

    git("init", "-q")
    root = Path(__file__).resolve().parents[1]
    (repo / ".gitattributes").write_bytes((root / ".gitattributes").read_bytes())
    data = Path("backtest/data")
    out = data / "crypto_sfp_5m_windows"
    (repo / out).mkdir(parents=True)
    original = source.read_bytes().replace(b"\r\n", b"\n")
    (repo / data / source.name).write_bytes(original)
    artifacts = {out / csv_file.name: csv_file.read_bytes(), out / manifest.name: manifest.read_bytes(),
                 Path("backtest") / cert.RESULT.name: b"{}\n"}
    for path, raw in artifacts.items():
        (repo / path).write_bytes(raw)
        attrs = git("check-attr", "text", "eol", "--", path.as_posix()).splitlines()
        assert attrs[0].endswith(b": text: set") and attrs[1].endswith(b": eol: lf")
    git("add", ".")
    git("checkout-index", "--all", "--prefix=checkout/")
    checkout = repo / "checkout"
    for path, raw in artifacts.items():
        assert (checkout / path).read_bytes() == raw
    checked = checkout / data / source.name
    assert checked.read_bytes() == (original.replace(b"\n", b"\r\n") if autocrlf == "true" else original)
    monkeypatch.setattr(f, "DATA", checkout / data)
    monkeypatch.setattr(f, "OUT_DIR", checkout / out)
    assert f.main(["--verify"]) == 0
    # 修改候选区间之外的内容，仍须由原始文件指纹拦截。
    checked.write_bytes(checked.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="manifest.json"):
        f.verify(f.DATA, f.OUT_DIR)


@pytest.mark.parametrize("market, limit", [("CORE6", 1), ("OOS6", 6)])
def test_reconciliation_cap_freeze_resume_and_verify(mock_pool, monkeypatch, market, limit):
    pool, calls, _ = mock_pool
    monkeypatch.setattr(f, "POOLS", (replace(pool, market=market),))
    original = f.requests.Session.get

    def get(self, url, **kwargs):
        rows = original(self, url, **kwargs).json()
        for row in rows:
            if row[0] < pool.start + limit*16*d.H4:
                row[2] = "110.5"
        return NS(raise_for_status=lambda: None, json=lambda: rows)

    monkeypatch.setattr(f.requests.Session, "get", get)
    doc = f.freeze(f.DATA, f.OUT_DIR)
    assert len(doc["reconcile_anomalies"]) == limit
    calls.clear()
    assert f.main([]) == f.main(["--verify"]) == 0 and not calls

    # 再增加一个完整窗的持续差异，必须在清单比对前就按该市场上限阻断。
    path = f.OUT_DIR / next(iter(doc["files"]))
    lines = path.read_bytes().splitlines(keepends=True)
    i = 1 + limit*48
    lines[i] = lines[i].replace(b",111.0,", b",112.0,")
    path.write_bytes(b"".join(lines))
    with pytest.raises(ValueError, match=f"{market} 对账异常超限"):
        f.verify(f.DATA, f.OUT_DIR)


def test_large_difference_retried_alone_and_quarantined(mock_pool, monkeypatch):
    pool, calls, path = mock_pool
    # 第二个候选复现历史 BTCUSDT 的成交量差，首窗对账正常。
    ts = pool.start + 16*d.H4
    raw = path.read_bytes()
    prefix = f"{ts},{ts+d.H4-1},100,111,90,100,".encode()
    path.write_bytes(raw.replace(prefix+b"48", prefix+b"31542.185"))
    original = f.requests.Session.get

    def get(self, url, **kwargs):
        rows = original(self, url, **kwargs).json()
        for r in rows:
            r[2] = "111"
            if r[0] == ts:
                r[2], r[5] = "120", "38792.086"
        return NS(raise_for_status=lambda: None, json=lambda: rows)

    monkeypatch.setattr(f.requests.Session, "get", get)
    assert f.main([]) == 0 and f.main(["--verify"]) == 0
    assert [c for c in calls if c[2] == 48] == [("ETHUSDT", ts, 48)]
    anomaly, = json.loads((f.OUT_DIR / "manifest.json").read_bytes())["reconcile_anomalies"]
    assert anomaly["bar_4h_ms"] == ts and anomaly["anomaly_quarantined"] is True
    assert anomaly["fields"]["high"]["rel_diff"] > .01
    vol = anomaly["fields"]["volume"]
    assert (vol["ref_4h"], vol["aggregate_5m"]) == (31542.185, 38839.086)
    assert vol["rel_diff"] == pytest.approx(.231, abs=.0005)


def test_batch_span_and_non_candidate_gaps():
    refs = {i*d.H4: bar(ts=i*d.H4) for i in (0, 19, 20, 40)}
    src = f.Source(f.POOLS[0], "BTCUSDT", "", refs, dict.fromkeys(refs))
    first, second, third = f._batches(src)
    assert [r.open_ms for r in first] == [0, 19*d.H4]
    assert second == [refs[20*d.H4]] and third == [refs[40*d.H4]]

    def get(url, *, params, timeout):
        assert params == dict(symbol="BTCUSDT", interval="5m", startTime=0,
                              endTime=20*d.H4-1, limit=960)
        rows = [[t, 8, 10, 6, 8, 1, t+d.M5-1, 0, 0, .25] for t in range(0, 20*d.H4, d.M5)]
        return NS(raise_for_status=lambda: None, json=lambda: rows)

    result = f._request(NS(get=get), src, first[0], first[-1])
    assert result == {0: window(), 19*d.H4: window(19*d.H4)}


@pytest.mark.parametrize("bad", ["missing", "duplicate", "taker", "retry", "empty_retry", "cap"])
def test_batch_integrity_and_anomaly_count_fail_closed(mock_pool, monkeypatch, bad):
    _, calls, _ = mock_pool
    original = f.requests.Session.get

    def get(self, url, **kwargs):
        rows = original(self, url, **kwargs).json()
        if bad == "missing":
            rows = rows[:48]
        elif bad == "duplicate":
            rows[-1] = rows[-2]
        elif bad == "taker":
            rows[-1][9] = 2
        elif bad == "retry" and len(calls) == 2:
            rows.pop()
        elif bad == "empty_retry" and len(calls) == 2:
            rows.clear()
        elif bad == "cap":
            rows[-1][2] = 200
        return NS(raise_for_status=lambda: None, json=lambda: rows)

    monkeypatch.setattr(f.requests.Session, "get", get)
    if bad == "retry":
        # v2.3：单窗复抓返回 47 根合法历史现货子柱，按实保存并隔离。
        doc = f.freeze(f.DATA, f.OUT_DIR)
        row, = doc["partial_5m_quarantined"]
        assert row["returned_rows"] == 47 and not doc["reconcile_anomalies"]
        assert f.main(["--verify"]) == 0
        return
    with pytest.raises(ValueError, match="异常超限" if bad == "cap" else "48|时间错位|数值非法"):
        f.freeze(f.DATA, f.OUT_DIR)
    assert not list(f.OUT_DIR.iterdir())


def test_interrupted_download_resumes_verified_symbol_only(mock_pool, monkeypatch):
    pool, calls, path = mock_pool
    monkeypatch.setattr(f, "POOLS", (replace(pool, symbols=("ETHUSDT", "BTCUSDT")),))
    path.with_name("BTCUSDT.csv").write_bytes(path.read_bytes())
    original = f.requests.Session.get

    def interrupt(self, url, **kwargs):
        if kwargs["params"]["symbol"] == "BTCUSDT":
            raise f.requests.Timeout("模拟次币中断")
        return original(self, url, **kwargs)

    monkeypatch.setattr(f.requests.Session, "get", interrupt)
    assert f.main([]) == 1
    assert {p.name for p in f.OUT_DIR.iterdir()} == {"OOS6_ETHUSDT_5m.csv", f.PARTIAL}
    assert f.main(["--verify"]) == 1
    calls.clear()
    monkeypatch.setattr(f.requests.Session, "get", original)
    assert f.main([]) == 0 and f.main(["--verify"]) == 0
    assert len(calls) == 101 and {c[0] for c in calls} == {"BTCUSDT"}
    saved = (f.OUT_DIR / "manifest.json").read_bytes()
    assert len(json.loads(saved)["reconcile_anomalies"]) == 2
    monkeypatch.setattr(f.requests, "Session", lambda: pytest.fail("全量复用禁止联网"))
    assert f.main([]) == 0 and (f.OUT_DIR / "manifest.json").read_bytes() == saved


def test_repair_first_checkpoint_keeps_later_valid_csv(mock_pool, monkeypatch):
    pool, calls, path = mock_pool
    monkeypatch.setattr(f, "POOLS", (replace(pool, symbols=("ETHUSDT", "BTCUSDT")),))
    path.with_name("BTCUSDT.csv").write_bytes(path.read_bytes())
    assert f.main([]) == 0
    (f.OUT_DIR / "manifest.json").replace(f.OUT_DIR / f.PARTIAL)
    (f.OUT_DIR / "OOS6_ETHUSDT_5m.csv").write_bytes(b"")
    calls.clear()
    assert f.main([]) == 0 and f.main(["--verify"]) == 0
    assert len(calls) == 101 and {c[0] for c in calls} == {"ETHUSDT"}


@pytest.mark.parametrize("bad", ["hash", "rehash", "anomaly", "source"])
def test_resume_revalidates_each_csv(mock_pool, bad):
    _, calls, source = mock_pool
    assert f.main([]) == 0
    calls.clear()
    path = f.OUT_DIR / "OOS6_ETHUSDT_5m.csv"
    manifest = f.OUT_DIR / "manifest.json"
    data = json.loads(manifest.read_bytes())
    if bad == "hash":
        path.write_bytes(path.read_bytes().replace(b",0.25,", b",0.24,", 1))
    elif bad == "rehash":
        path.write_bytes(path.read_bytes().replace(b",0.25,", b",1.5,", 1))
        data["files"][path.name]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    elif bad == "anomaly":
        data["reconcile_anomalies"] = []
    else:
        source.write_bytes(source.read_bytes().replace(b",48", b",48.0", 1))
    manifest.write_bytes(f._json(data))
    assert f.main([]) == 0 and len(calls) == 101
    assert f.main(["--verify"]) == 0


@pytest.mark.parametrize("mode", ["missing", "delete", "duplicate", "negative", "sha", "extra",
                                  "anomaly", "source", "crlf", "bom", "trailing"])
def test_offline_tampering_even_after_rehash(frozen, mode):
    file, manifest, src = frozen
    data = json.loads(manifest.read_bytes())
    raw = file.read_bytes()
    lines = raw.splitlines(keepends=True)
    if mode == "missing":
        file.unlink()
        del data["files"][file.name]
    elif mode == "source":
        src.write_bytes(src.read_bytes().replace(b",48", b",48.0", 1))
    elif mode == "anomaly":
        data["reconcile_anomalies"] = []
    elif mode == "extra":
        (file.parent / "other.csv").write_bytes(raw)
    elif mode == "sha":
        file.write_bytes(raw.replace(b",0.25,", b",0.24,", 1))
    else:
        altered = {
            "delete": b"".join(lines[:-48]),
            "duplicate": raw.replace(lines[2], lines[1]),
            "negative": raw.replace(b",0.25,", b",-0.1,", 1),
            "crlf": raw.replace(b"\n", b"\r\n"),
            "bom": b"\xef\xbb\xbf" + raw,
            "trailing": raw + lines[-1],
        }[mode]
        file.write_bytes(altered)
        data["files"][file.name]["sha256"] = hashlib.sha256(altered).hexdigest()
    manifest.write_bytes(f._json(data))
    assert f.main(["--verify"]) == 1


def test_http_hard_failure_and_retry_recovery(mock_pool, monkeypatch):
    src, = f.extract_candidate_windows(f.DATA)
    ref = next(iter(src.refs.values()))
    session = f.requests.Session()
    original = session.get
    def response(*args, **kwargs):
        raw = original(*args, **kwargs).json()
        if len(mock_pool[1]) == 2:
            raw[0][2] = "111"
        return NS(raise_for_status=lambda: None, json=lambda: raw)
    monkeypatch.setattr(session, "get", response)
    assert not f.reconcile(ref, f.fetch_window(session, src, ref))
    assert len(mock_pool[1]) == 2
    monkeypatch.setattr(session, "get", lambda *a, **kw: NS(raise_for_status=lambda: None, json=lambda: []))
    with pytest.raises(ValueError, match="48"):
        f.fetch_window(session, src, ref)


@pytest.mark.parametrize("market, count", [("CORE6", 1), ("OOS6", 3)])
def test_preflight_before_any_network_or_writes(mock_pool, monkeypatch, market, count):
    pool, calls, path = mock_pool
    monkeypatch.setattr(f, "POOLS", (replace(pool, market=market),))
    raw = path.read_bytes()
    for i in range(count):
        ts = pool.start + i*16*d.H4
        raw = raw.replace(str(ts+d.H4-1).encode(), str(ts+d.H4//2-1).encode())
    path.write_bytes(raw)
    monkeypatch.setattr(f.requests, "Session", lambda: pytest.fail("短柱超限不允许联网"))
    assert f.main([]) == f.main(["--verify"]) == 1
    assert not calls and not f.OUT_DIR.exists()


@pytest.mark.parametrize("start_shift, span", [(1, d.H4//2), (0, 0), (0, d.H4+1)])
def test_invalid_time_is_never_a_short_bar(mock_pool, start_shift, span):
    pool, calls, path = mock_pool
    ts = pool.start + start_shift
    path.write_bytes(path.read_bytes().replace(
        f"{pool.start},{pool.start+d.H4-1},".encode(), f"{ts},{ts+span-1},".encode()))
    with pytest.raises(ValueError, match="4H 原始数据非法"):
        f.freeze(f.DATA, f.OUT_DIR)
    assert not calls and not f.OUT_DIR.exists()


def test_short_bar_count_caps_independent_of_percentage():
    def source(symbol, count):
        refs = {i*d.H4: bar(ts=i*d.H4) for i in range(400)}
        for i in range(count):
            refs[i*d.H4].close_ms -= 1
        return f.Source(f.POOLS[1], symbol, "", refs, {})

    group = [source(sym, n) for sym, n in zip(f.POOLS[1].symbols, (3, 3, 3, 1))]
    regular, short = f._preflight(group)
    assert len(short) == 10 and sum(len(s.refs) for s in regular) == 1590
    with pytest.raises(ValueError, match="全池 11"):
        f._preflight([*group, source("ADAUSDT", 1)])
    with pytest.raises(ValueError, match="单标的 4/400"):
        f._preflight([source("ETHUSDT", 4)])


def test_short_bar_freeze_offline_rebuild_and_tampering(mock_pool, monkeypatch):
    pool, calls, path = mock_pool
    # 2/200 短柱恰好达到短柱比例上限，另有 1/200 对账异常。
    raw = path.read_bytes()
    expected = []
    for idx, span in ((1, 1), (199, d.H4-1)):
        ts = pool.start + idx*16*d.H4
        raw = raw.replace(str(ts+d.H4-1).encode(), str(ts+span-1).encode())
        expected.append(dict(market="OOS6", symbol="ETHUSDT", bar_4h_ms=ts, open_time=ts,
                             close_time=ts+span-1, span_ms=span, reason="exchange_maintenance_short_4h_bar"))
    path.write_bytes(raw)
    assert f.main([]) == 0
    assert path.read_bytes() == raw
    assert calls == ([("ETHUSDT", pool.start, 48)] * 2
                     + [("ETHUSDT", pool.start+i*16*d.H4, 816) for i in range(2, 198, 2)]
                     + [("ETHUSDT", pool.start+198*16*d.H4, 48)])
    monkeypatch.setattr(f.requests, "Session", lambda: pytest.fail("离线验证禁止联网"))
    assert f.main(["--verify"]) == 0
    manifest = f.OUT_DIR / "manifest.json"
    data = json.loads(manifest.read_bytes())
    assert data["short_bar_quarantined"] == expected
    assert len(data["reconcile_anomalies"]) == 1
    assert data["windows"] == 198 and data["rows"] == 198*48
    name = "OOS6_ETHUSDT_5m.csv"
    file = f.OUT_DIR / name
    lines = file.read_bytes().splitlines(keepends=True)
    assert len(lines) == 1 + 198*48
    for altered in (expected[1:], expected*2, [dict(expected[0], span_ms=2), expected[1]]):
        manifest.write_bytes(f._json(dict(data, short_bar_quarantined=altered)))
        assert f.main(["--verify"]) == 1
    # 删除末尾完整窗，伪造短柱并同步重算文件摘要、行数和窗口数。
    ts = pool.start + 198*16*d.H4
    fake = dict(expected[0], bar_4h_ms=ts, open_time=ts, close_time=ts)
    data["short_bar_quarantined"] = [fake, expected[1]]
    file.write_bytes(b"".join(lines[:-48]))
    data["windows"] -= 1
    data["rows"] -= 48
    data["files"][name].update(sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
                               windows=197, rows=197*48, last_ms=ts-16*d.H4)
    manifest.write_bytes(f._json(data))
    assert f.main(["--verify"]) == 1


def test_perpetual_http_retry_and_persistent_failure(monkeypatch):
    src = NS(pool=f.POOLS[0], symbol="BTCUSDT")
    calls = []
    def unavailable(url, **kwargs):
        calls.append(url)
        raise f.requests.Timeout("模拟超时")
    monkeypatch.setattr(f.time, "sleep", lambda _: None)
    with pytest.raises(f.requests.Timeout):
        f.fetch_window(NS(get=unavailable), src, bar())
    assert calls == ["https://fapi.binance.com/fapi/v1/klines"] * 4


def test_real_4h_candidate_superset():
    sources = f.extract_candidate_windows(f.DATA)
    assert len(sources) == 12
    for market, expected in (("CORE6", (4675, 3883, 3261, 4675, 26)),
                             ("OOS6", (1992, 1691, 1461, 1992, 5))):
        group = [s for s in sources if s.pool.market == market]
        windows = [w for s in group for w in s.events.values()]
        assert all(s.pool.start <= ts < s.pool.end for s in group for ts in s.refs)
        assert (*(sum(k in w for w in windows) for k in d.PIVOT_LENGTHS), len(windows),
                sum(any(e.direction == 0 for e in w.values()) for w in windows)) == expected
    regular, short = f._preflight(sources)
    assert sum(len(s.refs) for s in sources) == 6667
    assert sum(len(s.refs) for s in regular) == 6661
    assert all(b.close_ms+1 == ts+d.H4 for s in regular for ts, b in s.refs.items())
    assert all(r["market"] == "OOS6" for r in short)
    assert [(r["symbol"], r["bar_4h_ms"]) for r in short] == [
        ("ETHUSDT", 1542153600000), ("BNBUSDT", 1530662400000),
        ("BNBUSDT", 1557878400000), ("ADAUSDT", 1557878400000),
        ("ADAUSDT", 1608552000000), ("XRPUSDT", 1557878400000)]


# P2A：维护恢复窗、SFP 账户、独立裁决和只读归因。
if __package__:
    from . import rt19_sfp_engine as rt
else:
    import rt19_sfp_engine as rt


def test_partial_refetch_freeze_resume_and_verify(mock_pool, monkeypatch):
    pool, calls, _ = mock_pool
    original = f.requests.Session.get

    def get(self, url, **kwargs):
        rows = original(self, url, **kwargs).json()
        if rows[0][0] == pool.start:
            rows = rows[12:]
        return NS(raise_for_status=lambda: None, json=lambda: rows)

    monkeypatch.setattr(f.requests.Session, "get", get)
    assert f.main([]) == 0
    assert [n for _, t, n in calls if t == pool.start] == [816, 48]
    monkeypatch.setattr(f.requests, "Session", lambda: pytest.fail("禁止联网"))
    assert f.main([]) == f.main(["--verify"]) == 0
    manifest = f.OUT_DIR / "manifest.json"
    doc = json.loads(manifest.read_bytes())
    name = "OOS6_ETHUSDT_5m.csv"
    assert doc["rows"] == doc["files"][name]["rows"] == 9588
    assert not doc["reconcile_anomalies"]
    row, = doc["partial_5m_quarantined"]
    assert row == dict(market="OOS6", symbol="ETHUSDT", bar_4h_ms=pool.start, returned_rows=36,
                       first_5m_ms=pool.start+12*d.M5, last_5m_ms=pool.start+47*d.M5,
                       reason="exchange_maintenance_partial_5m_bar")
    path = f.OUT_DIR / name
    lines = path.read_bytes().splitlines(keepends=True)
    assert int(lines[1].split(b",")[1]) == pool.start+12*d.M5
    for forged in ([], [row, row], [dict(row, returned_rows=48)], [dict(row, first_5m_ms=pool.start)]):
        manifest.write_bytes(f._json(dict(doc, partial_5m_quarantined=forged)))
        assert f.main(["--verify"]) == 1
    for modified in (lines[:1]+lines[37:], lines[:1]+lines[2:], lines[:2]+lines[1:]):
        raw = b"".join(modified)
        path.write_bytes(raw)
        doc["files"][name]["sha256"] = hashlib.sha256(raw).hexdigest()
        manifest.write_bytes(f._json(doc))
        assert f.main(["--verify"]) == 1


def test_partial_must_retry_and_only_oos(monkeypatch):
    ref = bar()
    rows = window()
    calls = []

    def request(*args):
        calls.append(args)
        return {0: rows}

    monkeypatch.setattr(f, "_request", request)
    for pool, bad in [(f.POOLS[0], rows[1:]), (f.POOLS[1], [])]:
        with pytest.raises(ValueError):
            f.fetch_window(None, NS(pool=pool, symbol="X"), ref, bad)
    assert not calls
    src = NS(pool=f.POOLS[1], symbol="X")
    assert f.fetch_window(None, src, ref, rows[1:]) == rows and len(calls) == 1
    for bad in (rows[1:3]*2, rows[1:3][::-1], [rows[0]._replace(open_time=1)],
                [rows[0]._replace(close_time=d.M5)], [rows[0]._replace(volume=-1)],
                [rows[0]._replace(taker_buy_base_volume=2)], [rows[0]._replace(low=math.nan)],
                [rows[0]._replace(bar_4h_ms=d.H4)], [window(d.H4)[0]]):
        with pytest.raises(ValueError):
            f.fetch_window(None, src, ref, bad)
    assert len(calls) == 1
    monkeypatch.setattr(f, "_request", lambda *args: {})
    with pytest.raises(ValueError):
        f.fetch_window(None, src, ref, rows[1:])


def test_combined_maintenance_caps():
    src = NS(pool=f.POOLS[1], symbol="X", events=range(200))
    x, y = [dict(market="OOS6", symbol=s) for s in ("X", "Y")]
    f._maintenance_limits(src, [x]*2, [x]*3+[y]*25)
    with pytest.raises(ValueError):
        f._maintenance_limits(src, [x]*2, [x]*4)
    with pytest.raises(ValueError):
        f._maintenance_limits(src, [x]*2, [x]*3+[y]*26)


def test_legacy_core_checkpoint_compatibility(mock_pool, monkeypatch):
    pool, _, _ = mock_pool
    monkeypatch.setattr(f, "POOLS", (replace(pool, market="CORE6"),))
    assert f.main([]) == 0
    path = f.OUT_DIR / "manifest.json"
    doc = json.loads(path.read_bytes())
    del doc["partial_5m_quarantined"]
    path.replace(f.OUT_DIR / f.PARTIAL)
    (f.OUT_DIR / f.PARTIAL).write_bytes(f._json(doc))
    monkeypatch.setattr(f.requests, "Session", lambda: pytest.fail("旧断点应复用"))
    assert f.main([]) == f.main(["--verify"]) == 0


def coin(sym="X", n=3):
    start = rt.d.ms("2024-06-10")
    bars = [bar(101., 99., op=100., close=100., ts=start+i*d.H4) for i in range(n)]
    for b in bars:
        b.utc_key, b.is_wknd = 20240610, False
    return NS(sym=sym, b4h=bars, atr14=[2.]*n, day_adx14=[24.]*n,
              idx4h={b.open_ms: i for i, b in enumerate(bars)})


def replay(monkeypatch, *coins, params=rt.CENTER, side=1, native=None, rates=None,
           signal_indices=(0,), opposite=None, oos=False):
    monkeypatch.setattr(rt.d, "crypto_signal", native or (lambda *args: None))
    events = {}
    for cd in coins:
        for i in signal_indices:
            ev = replace(event(side, idx=i), opposite_level=opposite)
            events[cd.sym, cd.b4h[i].open_ms] = (ev, d.VolumeEvidence(.1, .2, .6), None)
    prepared = rt.Prepared(rt.OOS if oos else rt.CORE, 5, events, {}, d.VolumeHistory())
    key = "oos" if oos else "main"
    bundle = {"coins_"+key: {40: {cd.sym: cd for cd in coins}},
              "btc_atrp_"+key: {20240610: .061}, "funding_main": rates or {}}
    return rt.crypto_run(bundle, params, prepared=prepared, trace=True, oos=oos,
                         start="2024-06-10", end="2024-06-15")


@pytest.mark.parametrize("i", [0, 1])
@pytest.mark.parametrize("bad", [25., math.nan, math.inf, "weekend"])
def test_sfp_adx_weekend_double_check(monkeypatch, i, bad):
    cd = coin()
    if bad == "weekend":
        cd.b4h[i].is_wknd = True
    else:
        cd.day_adx14[i] = bad
    log = replay(monkeypatch, cd)["_journal"]
    assert not log.orders and not log.last_comp
    assert len(log.signals) == i


def test_missing_strict_next_bar_and_gap_guard(monkeypatch):
    cd = coin()
    cd.b4h.pop(1)
    cd.idx4h = {b.open_ms: i for i, b in enumerate(cd.b4h)}
    log = replay(monkeypatch, cd)["_journal"]
    assert log.rejected[0][-1] == "missing_next" and not log.orders and not log.last_comp
    for entry, reason in [(98., "gap_through"), (99., "sd_too_tight"), (109., "sd_too_wide")]:
        cd = coin()
        cd.b4h[1].open = entry
        log = replay(monkeypatch, cd)["_journal"]
        assert not log.last_comp and log.rejected[0][-1] == reason


def test_native_first_comp_order_slots_and_cooldowns(monkeypatch):
    def native(cd, i, *args):
        if i == 0 and cd.sym in "ZY":
            return rt.d.Signal(cd.sym, cd.b4h[i].open_ms, 1, 2., 96., (0,), -9.,
                               "V6" if cd.sym == "Z" else "DC")
    log = replay(monkeypatch, *(coin(s) for s in "ZBAY"), native=native,
                 params=replace(rt.CENTER, cap_comp=2))["_journal"]
    assert [o["sym"] for o in log.orders] == ["Z", "Y", "A"]
    assert [o["eng"] for o in log.orders] == ["V6", "DC", "SFP"]
    assert log.last_comp == {"A": 1} and log.last_native == {"Z": 0, "Y": 0}
    assert log.rejected[0][-1] == "slots"
    assert all(n <= 3 and amount <= .714*eq and used <= 3*eq
               for t, eq, amount, used, n, cap in log.open_audit)
    for cap in (1, 2):
        log = replay(monkeypatch, coin("B"), coin("A"), params=replace(rt.CENTER, cap_comp=cap))["_journal"]
        assert list(log.last_comp) == list("AB"[:cap])
    cd = coin(n=7)
    cd.b4h[1].low = 98.
    log = replay(monkeypatch, cd, signal_indices=(0, 1, 4, 5))["_journal"]
    assert [x["entry_i"] for x in log.orders] == [1, 6]
    assert not log.last_native


@pytest.mark.parametrize("side", [-1, 1])
@pytest.mark.parametrize("tag", ["SL_GAP", "TP", "SL_HIT", "TIME_STOP"])
def test_sfp_exit_funding_and_risk(monkeypatch, side, tag):
    cd = coin(n=13)
    b = cd.b4h[-1]
    if tag in ("SL_GAP", "TP"):
        b.open = b.close = b.low = b.high = 100. + side*(4. if tag == "TP" else -4.)
    if tag == "SL_HIT":
        b.low, b.high = 90., 110.
    rates = {"X": ([b.open_ms, b.open_ms+1], [.0001, .0002])}
    r = replay(monkeypatch, cd, side=side, rates=rates)
    log = r["_journal"]
    x, = log.exits
    o, = log.orders
    assert (x["source"], x["eng"], x["tag"]) == ("RT19_SFP_COMP", "SFP", tag)
    assert o["sl"] == 100-side*1.5 and o["tp_price"] == 100+side*2.25
    assert o["risk"] == pytest.approx(10000*.0075*.7*(.85 if side < 0 else 1.))
    assert o["actual_risk_pct"] <= .0143*o["throttle"]
    assert log.lives[0]["hold_bars"] == 12
    gap = tag in ("SL_GAP", "TP")
    assert x["time"] == (b.open_ms if gap else b.close_ms)
    assert x["funding"] == pytest.approx(side*o["amount"]*(.0001 if gap else .0003))
    assert rt.gates.daily_flows(r)["net"] == pytest.approx(x["net"])
    assert r["_eq"][-1] == pytest.approx(10000+x["net"])


def test_opposite_snapshot_no_trail_and_synthetic_funding(monkeypatch):
    params = replace(rt.CENTER, tp_mode="OPPOSITE_PIVOT")
    for opposite, expected in [(100.75, 100.75), (100.74, 102.25), (None, 102.25)]:
        cd = coin()
        cd.b4h[2].high = 105.
        log = replay(monkeypatch, cd, params=params, opposite=opposite, oos=True)["_journal"]
        assert log.orders[0]["tp_price"] == expected
        assert log.exits[0]["funding"] == pytest.approx(0 if expected == 100.75 else log.orders[0]["amount"]*.0001)
    p = replay(monkeypatch, coin())["_active"]["X"]
    assert p.tranches[0].trail_mult == 0 and p.tranches[0].cur_sl == 98.5


def test_quarantine_counts_and_no_history(monkeypatch):
    cd = coin(n=24)
    events = [event(idx=i) for i in range(20, 24)]
    monkeypatch.setattr(d, "detect_sfp", lambda *a: iter(events))
    market = rt.OOS
    start = rt.d.ms("2019-01-01")
    for i, b in enumerate(cd.b4h):
        b.open_ms = start+i*d.H4
        b.close_ms = b.open_ms+d.H4-1
    manifest = {k: [dict(market=market, symbol="X", bar_4h_ms=cd.b4h[20+i].open_ms)]
                for i, k in enumerate(rt.SKIPS)}
    ts = cd.b4h[-1].open_ms
    prep = rt.prepare({"X": cd}, market, 5, {("X", ts): window(ts)}, manifest)
    assert prep.skips == dict.fromkeys(rt.SKIPS.values(), 1)
    assert len(prep.history.history[market, "X", -1, 5]) == 1
    assert all(v is None for _, v, reason in prep.events.values() if reason)
    cd.idx4h = {b.open_ms: i for i, b in enumerate(cd.b4h)}
    monkeypatch.setattr(rt.d, "crypto_signal", lambda *a: None)
    bundle = {"coins_oos": {40: {"X": cd}}, "btc_atrp_oos": {}}
    r = rt.crypto_run(bundle, replace(rt.CENTER, vol_mult=0.), oos=True, prepared=prep)
    assert not r["fills"] and all(r[k] == 1 for k in rt.SKIPS.values())
    assert [o.time for o in r["_journal"].signals] == [ts]
    with pytest.raises(ValueError, match="缺失"):
        rt.prepare({"X": cd}, market, 5, {}, manifest)


def test_sfp_matrix_and_six_gates():
    g = rt.gates
    assert len(set(rt.GRID)) == 18 and len(set(rt.ABLATIONS)) == 10
    assert not set(rt.GRID).intersection(rt.ABLATIONS)
    assert len(set(rt.matrix())) == 56
    assert all(sum(getattr(p, k) != getattr(rt.CENTER, k) for k in vars(p)) == 1 for p in rt.ABLATIONS)
    delta = dict(calmar=.03, sharpe=.01, maxdd_pct=.2, cagr_pct=-.2, trips=0)
    path = dict(sampling=g.SAMPLING, runs=5000, days=2159, invalid_zero_mdd_count=0,
                delta_p50_calmar=.1, delta_p99_mdd=0., delta_trip=0., p_calmar_win=.65, p_tie=0.)
    evidence = dict(joints=dict.fromkeys(g.JOINT, delta), legs={rt.OOS: delta},
                    unchanged=dict.fromkeys(rt.e.ref.US_POOLS, 0.), blind={rt.CORE: 1., "correlation": .34},
                    friction=dict.fromkeys(rt.d.CR_STRESS, delta), winners=dict.fromkeys(rt.e.WINDOWS, .05),
                    counts={rt.CORE: 20}, paths=dict.fromkeys(g.SHORT, path))

    def vote(pairs):
        return rt.judge_sfp(neighbors=pairs, **evidence)

    pairs = [(p, dict.fromkeys(g.SHORT, 1. if i < 12 else 0.)) for i, p in enumerate(rt.NEIGHBORS)]
    assert vote(pairs)["passed"] and vote(pairs)["votes"] == 12
    for other in (pairs[:-1], pairs+[pairs[0]], pairs[:-1]+[pairs[0]],
                  pairs[:-1]+[(rt.ABLATIONS[0], pairs[0][1])]):
        assert not vote(other)["gates"]["5"]
    with pytest.raises(ValueError):
        rt.judge_sfp(neighbors=pairs, baseline=rt.e.BASE, **evidence)
    for gate, field in (("1", "joints"), ("2", "unchanged"), ("3", "friction"),
                        ("4", "winners"), ("5", "counts"), ("6", "paths")):
        assert not rt.judge_sfp(neighbors=pairs, **dict(evidence, **{field: {}}))["gates"][gate]
    pairs[11][1][g.SHORT[0]] = 0.
    assert not vote(pairs)["passed"] and vote(pairs)["votes"] == 11


@pytest.mark.parametrize("pool,eng", [(rt.CORE, "DC"), (rt.OOS, "DC"),
                                     *[(p, "A") for p in rt.e.ref.US_POOLS]])
def test_read_only_attribution_signal_time_and_priority(pool, eng, monkeypatch):
    old = d.RejectionZone(event(-1, idx=0), 12, None)
    recent = d.RejectionZone(event(1, idx=1), 4, None)
    states = [d.ZoneState(0, (old,), ()), d.ZoneState(1, (recent,), (old,)),
              d.ZoneState(2, (), (recent,))]
    assert rt.classify(states, 1, -1, 1) == "SFP_OPPOSITE"
    assert rt.classify(states, 2, 1, 1) == "NONE"
    assert rt.classify(states, 2, 1, 3) == "FAILED_SAME"
    monkeypatch.setattr(rt, "price_states", lambda asset: ({0: 0, 1: 1, 2: 2}, states))
    order = dict(sym="X", d=1, eng=eng, source="NATIVE", used=20., signal_time=1, entry_time=2)
    opened = dict(order, signal_time=0, entry_time=1)
    life = dict(order, net=30., equity=10000.)
    log = NS(orders=[opened, order, dict(order, eng="V6"), dict(order, source=rt.SOURCE)], lives=[life])
    run = dict(code="BASE_A1", _journal=log)
    before = repr(log)
    out = rt.attribution(pool, run, {"X": None}, run)
    assert repr(log) == before and len(out["rows"]) == 2 and out["open_count"] == 1
    assert out["groups"]["1"]["FAILED_SAME"]["mean_r"] == 1.5
    assert out["groups"]["1"]["FAILED_SAME"]["top5"] == 1
    assert out["groups"]["1"]["SFP_OPPOSITE"]["mean_r"] is None


def test_permutation_frozen_and_degenerate():
    assert rt.permutation([], [1, 2]) is None and rt.permutation([1, 1], [1, 2]) is None
    a = rt.permutation([2, 4], [1, 3])
    assert a == rt.permutation([2, 4], [1, 3])
    assert a["runs"] == 5000 and a["seed"] == 20261227 and a["mean_r_diff"] == 1.


def test_sfp_disabled_matches_clean_crypto():
    bundle = rt.e.load_crypto()
    for oos, key, start, end in [(False, "main", "2021-01-01", "2027-01-01"),
                                 (True, "oos", "2018-01-01", "2021-01-01")]:
        ref = rt.e.cr.run_clean_crypto(bundle["coins_"+key], bundle["btc_atrp_"+key],
                                        {} if oos else bundle["funding_main"],
                                        rt.d.ms(start), rt.d.ms(end), rt.d.crypto_cfg(oos))
        for base in rt.e.BASELINES:
            rt.prev.check_exact(rt.crypto_run(bundle, baseline=base, oos=oos), ref)


if __package__:
    from . import run_rt19_sfp_complement_cert as cert
else:
    import run_rt19_sfp_complement_cert as cert


@pytest.fixture(scope="module")
def crypto_archive():
    return rt.e.load_crypto(), f.verify()


@pytest.mark.parametrize("cut", ["2023-06-30 23:59", "2024-12-31 23:59",
                                 "2024-06-15 12:00", "2019-12-31 23:59"])
def test_sfp_crypto_physical_cut(crypto_archive, cut):
    market = rt.OOS if cut.startswith("2019") else rt.CORE
    bundle, manifest = crypto_archive
    frozen = cert.prepare_market(bundle, market, manifest)
    account = rt.crypto_run(bundle, rt.CENTER, oos=market == rt.OOS, trace=True,
                            prepared=frozen[1][rt.CENTER.pivot_len])
    row = cert.crypto_cut(bundle, market, cut, manifest, frozen, account)
    assert row["max_error"] == 0.0 and row["windows"] > 0 and row["labels"]["FAILED_SAME"] > 0
    assert row["limit"] == rt.d.ms(cut) + (59999 if cut.endswith("23:59") else -1)
    assert account["_times"][row["bars"]-1] + d.H4 - 1 == row["limit"]
    assert set(row["events"]) == {"4", "5", "6"}


@pytest.fixture(scope="module")
def us_archive():
    return rt.e.load_us()


@pytest.mark.parametrize("cut", ["2012-12-31", "2022-06-30"])
def test_sfp_us_physical_cut(us_archive, cut):
    row = cert.us_cut(us_archive, cut)
    assert row["max_error"] == 0.0 and row["bars"] > 0
    assert set(row["labels"]) == set(rt.LABELS)


def test_cert_us_requires_independent_identical_accounts():
    def fresh():
        return {k: {"_dates": ["2021-01-04"], "_eq": [10000.], "_idle_frac": [1.]}
                for k in cert.US}

    base, candidate = fresh(), fresh()
    assert cert.unchanged_errors(base, candidate) == dict.fromkeys(cert.US, 0.)
    with pytest.raises(ValueError, match="复用"):
        cert.unchanged_errors(base, base)
    candidate[cert.US[0]]["_eq"][0] = math.nextafter(10000., math.inf)
    with pytest.raises(AssertionError, match="基线复现失败"):
        cert.unchanged_errors(base, candidate)


@pytest.mark.parametrize("field", ["manifest", "trials", "attribution", "truncations", "verdicts"])
def test_cert_verify_rejects_rehashed_tampering(tmp_path, monkeypatch, field):
    inputs = dict(manifest={"windows": 6661}, trials={"unchanged": 0.0},
                  attribution={"seed": 20261227}, truncations={"max_error": 0.0})
    original = dict(schema_version=cert.SCHEMA, inputs=inputs,
                    inputs_sha256=cert.digest(inputs), verdicts={"passed": False})
    calls = []

    def replay():
        calls.append(True)
        return original

    monkeypatch.setattr(cert, "document", replay)
    path = tmp_path / "evidence.json"
    path.write_bytes((cert.canonical(original) + "\n").encode("utf-8"))
    assert cert.verify(path) == original
    saved = json.loads(path.read_text(encoding="utf-8"))
    if field == "verdicts":
        saved[field]["passed"] = True
    else:
        saved["inputs"][field].clear()
        saved["inputs_sha256"] = cert.digest(saved["inputs"])
    path.write_bytes((cert.canonical(saved) + "\n").encode("utf-8"))
    with pytest.raises(ValueError, match="全量重放"):
        cert.verify(path)
    assert len(calls) == 2


@pytest.mark.parametrize("payload", [
    '{"schema_version":"old","inputs":{}}',
    '{"schema_version":"rt19_sfp_complement_v1","inputs":{},"inputs_sha256":"0"}',
    '{"inputs":{},"inputs":{}}', '{"inputs":NaN}', '{"inputs":1e999}',
])
def test_cert_verify_rejects_invalid_evidence(tmp_path, monkeypatch, payload):
    monkeypatch.setattr(cert, "document", lambda: pytest.fail("非法证据应在重放前拒绝"))
    path = tmp_path / "evidence.json"
    path.write_bytes((payload + "\n").encode("utf-8"))
    with pytest.raises(ValueError):
        cert.verify(path)


def test_cert_git_input_fingerprints(monkeypatch):
    paths = cert.p.prior.us_files() + cert.p.prior.crypto_files()
    originals = {path: path.read_bytes().replace(b"\r\n", b"\n") for path in paths}
    expected = {path.relative_to(cert.cr.ROOT_DIR).as_posix(): hashlib.sha256(raw).hexdigest()
                for path, raw in originals.items()}
    assert len(expected) == 125
    for eol in (b"\n", b"\r\n"):
        monkeypatch.setattr(Path, "read_bytes", lambda path: originals[path].replace(b"\n", eol))
        assert cert.input_fingerprints() == expected
    originals[paths[-1]] += b" "
    assert cert.input_fingerprints() != expected


@pytest.mark.parametrize("raw", [b"{}\r\n", b"\xef\xbb\xbf{}\n", b"{}"])
def test_cert_requires_utf8_lf(tmp_path, raw):
    path = tmp_path / cert.RESULT.name
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="UTF-8"):
        cert.verify(path)
