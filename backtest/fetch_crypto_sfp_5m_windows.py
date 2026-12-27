"""RT19 候选窗冻结。默认只访问币安公开行情，--verify 只读本地文件。"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import sys
import time
from contextlib import ExitStack
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory

import requests

if __package__:
    from .audit_2adb957_cleanroom import cleanroom_core as cr
    from . import rt19_sfp_detector as sfp
else:
    from audit_2adb957_cleanroom import cleanroom_core as cr
    import rt19_sfp_detector as sfp

DATA = Path(__file__).resolve().parent / "data"
OUT_DIR = DATA / "crypto_sfp_5m_windows"
FIELDS = ("open", "high", "low", "close", "volume")
MAX_BATCH = 960
PARTIAL = "manifest.partial.json"
SCHEMA = "rt19_sfp_5m_windows_v1"


@dataclass(frozen=True)
class Pool:
    market: str
    symbols: tuple[str, ...]
    source: str
    url: str
    start: int
    end: int  # UTC 右开


POOLS = (
    Pool("CORE6", tuple(cr.CORE6), "v6_longterm/crypto_{}_4h.csv",
         "https://fapi.binance.com/fapi/v1/klines", 1609459200000, 1796342400000),
    Pool("OOS6", tuple(cr.OOS6), "crypto_v8_audit/oos18_{}_4h.csv",
         "https://api.binance.com/api/v3/klines", 1514764800000, 1609459200000),
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source_sha256(path: Path) -> str:
    """仅既有原始输入允许 Git 检出换行差异。冻结产物仍按完整字节校验。"""
    return _sha(path.read_bytes().replace(b"\r\n", b"\n"))


def _json(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2)
            + "\n").encode("utf-8")


@dataclass
class Source:
    pool: Pool
    symbol: str
    source_sha256: str
    refs: dict[int, cr.CrBar4H]
    events: dict[int, dict[int, sfp.SfpEvent]]

    @property
    def filename(self):
        return f"{self.pool.market}_{self.symbol}_5m.csv"

    def metadata(self):
        # 同窗不同周期的目标价或双向性改变时，候选指纹也随之改变。
        candidates = [
            [ts, [[k, e.bearish.level if e.bearish else None, e.bullish.level if e.bullish else None]
                  for k, e in by_length.items()]]
            for ts, by_length in self.events.items()
        ]
        return dict(market=self.pool.market, symbol=self.symbol, endpoint=self.pool.url,
                    start_ms=self.pool.start, end_ms_exclusive=self.pool.end,
                    source_4h=self.pool.source.format(self.symbol), source_sha256=self.source_sha256,
                    candidate_sha256=_sha(_json(candidates)), windows=len(self.refs),
                    first_ms=min(self.refs), last_ms=max(self.refs), rows=48 * len(self.refs))


def extract_candidate_windows(data_dir: Path) -> list[Source]:
    """只读原始 CSV，先物理截断再计算。2017 预热柱不进入下载集合。"""
    sources = []
    for pool in POOLS:
        for sym in pool.symbols:
            path = data_dir / pool.source.format(sym)
            bars = [b for b in cr.load_crypto_4h_csv(path) if b.open_ms < pool.end]
            prev = -1
            for b in bars:
                if (b.open_ms <= prev or b.open_ms % sfp.H4 or b.close_ms >= pool.end
                        or b.close_ms < b.open_ms or b.close_ms >= b.open_ms + sfp.H4
                        or not all(math.isfinite(getattr(b, k)) and getattr(b, k) >= 0 for k in FIELDS)
                        or not b.low <= min(b.open, b.close) <= max(b.open, b.close) <= b.high):
                    raise ValueError(f"{path.name} 4H 原始数据非法 {b.open_ms}")
                prev = b.open_ms
            events = sfp.candidate_windows(bars, pool.start, pool.end)
            if not events:
                raise ValueError(f"{path.name} 无候选")
            refs = {b.open_ms: b for b in bars if b.open_ms in events}
            sources.append(Source(pool, sym, source_sha256(path), refs, events))
    return sources


def _preflight(sources: list[Source]) -> tuple[list[Source], list[dict]]:
    """仅按原始 4H 时间分流。保留全量事件指纹，拉取和逐窗对账只使用完整柱。"""
    regular, short = [], []
    for src in sources:
        market = src.pool.market
        refs = {}
        for ts, bar in src.refs.items():
            span = bar.close_ms - bar.open_ms + 1
            if ts != bar.open_ms or ts % sfp.H4 or not 0 < span <= sfp.H4:
                raise ValueError(f"{market}/{src.symbol} 4H 时间非法 {ts}..{bar.close_ms}")
            if span == sfp.H4:
                refs[ts] = bar
                continue
            if market != "OOS6":
                raise ValueError(f"{market}/{src.symbol} 不允许候选短柱 {ts}")
            short.append(dict(market=market, symbol=src.symbol, bar_4h_ms=ts,
                              open_time=ts, close_time=bar.close_ms, span_ms=span,
                              reason="exchange_maintenance_short_4h_bar"))
        total = len(src.refs)
        count = total - len(refs)
        if count * 100 > total or count > 3 or len(short) > 10:
            raise ValueError(f"{market}/{src.symbol} 短柱超限，单标的 {count}/{total}，全池 {len(short)}")
        regular.append(replace(src, refs=refs))
    return regular, short


def reconcile(ref, rows):
    sfp.validate_window(ref.open_ms, rows)
    if ref.close_ms != rows[-1].close_time:
        raise ValueError(f"{ref.open_ms} 与原始 4H 收盘时间不符")
    actual = (rows[0].open, max(r.high for r in rows), min(r.low for r in rows),
              rows[-1].close, math.fsum(r.volume for r in rows))
    diffs = {}
    for field, value in zip(FIELDS, actual, strict=True):
        base = getattr(ref, field)
        magnitude = abs(Decimal(str(base)))
        delta = abs(Decimal(str(value)) - Decimal(str(base)))
        if delta <= max(Decimal("1e-8"), magnitude * Decimal("1e-8")):
            continue
        # 零基准或相对偏差无法表示为有限浮点时，仍记录原值与绝对差。
        ratio = float(delta / magnitude) if magnitude else None
        diffs[field] = dict(ref_4h=base, aggregate_5m=value, abs_diff=float(delta),
                            rel_diff=ratio if ratio is not None and math.isfinite(ratio) else None)
    return diffs


def _ms(x):
    if type(x) is int or (isinstance(x, str) and x.isascii() and x.isdecimal()):
        return int(x)
    raise ValueError("时间戳必须为整数毫秒")


def _number(x):
    if isinstance(x, bool) or not isinstance(x, (str, int, float)):
        raise ValueError("行情数值格式非法")
    return float(x)


def _batches(src):
    """按实际起止跨度合并，同一批不跨越已隔离的候选短柱。"""
    batch = []
    for ts in sorted(src.events):
        ref = src.refs.get(ts)
        if batch and (ref is None or ref.close_ms - batch[0].open_ms + 1 > MAX_BATCH * sfp.M5):
            yield batch
            batch = []
        if ref is not None:
            batch.append(ref)
    if batch:
        yield batch


def _request(session, src, ref, last=None):
    end = (last or ref).close_ms
    limit = (end - ref.open_ms + 1) // sfp.M5
    params = dict(symbol=src.symbol, interval="5m", startTime=ref.open_ms,
                  endTime=end, limit=limit)
    for attempt in range(4):
        try:
            response = session.get(src.pool.url, params=params, timeout=20)
            response.raise_for_status()
            raw = response.json()
            break
        except requests.RequestException as exc:
            if attempt == 3:
                raise
            delay = 2 ** attempt
            if exc.response is not None and exc.response.status_code in (418, 429):
                delay = max(60, int(exc.response.headers.get("Retry-After", "60")))
            time.sleep(delay)
    if not isinstance(raw, list) or len(raw) > limit:
        raise ValueError(f"{ref.open_ms} 行情响应格式非法")
    windows = {}
    for r in raw:
        if not isinstance(r, list) or len(r) < 10:
            raise ValueError(f"{ref.open_ms} 行情响应格式非法")
        start = _ms(r[0])
        if not ref.open_ms <= start <= end:
            raise ValueError(f"{start} 超出请求时间范围")
        ts = start - start % sfp.H4
        if ts in src.refs:
            windows.setdefault(ts, []).append(
                sfp.Bar5m(ts, start, *map(_number, r[1:6]), _number(r[9]), _ms(r[6])))
    return windows


def _partial(src, ref, rows):
    """停机恢复窗允许缺格，已有子柱仍须按原网格严格递增。"""
    if len(rows) == 48:
        return False
    if src.pool.market != "OOS6" or not 0 < len(rows) < 48:
        raise ValueError(f"{src.symbol} {ref.open_ms} 应有 48 根，实有 {len(rows)} 根")
    prev = ref.open_ms - 1
    for r in rows:
        if (r.bar_4h_ms != ref.open_ms or not prev < r.open_time <= ref.close_ms
                or r.open_time % sfp.M5 or r.close_time != r.open_time + sfp.M5 - 1
                or r.close_time > ref.close_ms):
            raise ValueError(f"{ref.open_ms} 半截窗时间错位")
        if (not all(math.isfinite(v) and v >= 0 for v in r[2:8])
                or r.taker_buy_base_volume > r.volume + 1e-12
                or not r.low <= min(r.open, r.close) <= max(r.open, r.close) <= r.high):
            raise ValueError(f"{ref.open_ms} 半截窗数值非法")
        prev = r.open_time
    return True


def fetch_window(session, src, ref, rows=None):
    if rows is None:
        rows = _request(session, src, ref).get(ref.open_ms, [])
    if _partial(src, ref, rows):
        rows = _request(session, src, ref).get(ref.open_ms, [])
        if _partial(src, ref, rows):
            return rows
    if reconcile(ref, rows):
        rows = _request(session, src, ref).get(ref.open_ms, [])
        if not _partial(src, ref, rows):
            reconcile(ref, rows)
    return rows


def _check_limits(market: str, count: int, total: int, global_count: int):
    # v2.4：用整数千分比比较，恰好达到单币或全池上限仍可通过。
    per_mille = {"CORE6": 5, "OOS6": 30}[market]
    if count * 1000 > total * per_mille or global_count > 30:
        raise ValueError(f"{market} 对账异常超限，单标的 {count}/{total}，全池 {global_count}")


def iter_windows(path: Path, raw=None):
    if raw is None:
        raw = path.read_bytes()
    if b"\r" in raw or not raw.endswith(b"\n") or raw.startswith(b"\xef\xbb\xbf"):
        raise ValueError(f"{path.name} 必须使用 UTF-8 无 BOM 和 LF")
    reader = csv.reader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True)
    if next(reader, None) != list(sfp.Bar5m._fields):
        raise ValueError(f"{path.name} 表头不符")
    for ts, group in groupby(reader, lambda row: _ms(row[0]) if row else None):
        rows = []
        for row in group:
            if len(row) != 9:
                raise ValueError(f"{path.name} 列数不符")
            rows.append(sfp.Bar5m(_ms(row[0]), _ms(row[1]), *map(_number, row[2:8]), _ms(row[8])))
        yield ts, rows


def _maintenance_limits(src, short, partial):
    count = sum(r["market"] == src.pool.market and r["symbol"] == src.symbol
                for records in (short, partial) for r in records)
    if (count and src.pool.market != "OOS6") or count * 40 > len(src.events) or len(short)+len(partial) > 30:
        raise ValueError(f"{src.symbol} 短柱与半截窗合计超限")


def _read_file(path: Path, src: Source, anomalies: list, partial: list):
    before = len(anomalies)
    raw = path.read_bytes()
    total = 0
    for (ts, ref), (actual, rows) in zip(src.refs.items(), iter_windows(path, raw), strict=True):
        if ts != actual:
            raise ValueError(f"{path.name} 窗口缺失或错位 {ts}")
        total += len(rows)
        if _partial(src, ref, rows):
            partial.append(dict(market=src.pool.market, symbol=src.symbol, bar_4h_ms=ts,
                                returned_rows=len(rows), first_5m_ms=rows[0].open_time,
                                last_5m_ms=rows[-1].open_time, reason="exchange_maintenance_partial_5m_bar"))
            continue
        diffs = reconcile(ref, rows)
        if diffs:
            anomalies.append(dict(market=src.pool.market, symbol=src.symbol, bar_4h_ms=ts,
                                  fields=diffs, anomaly_quarantined=True))
    count = len(anomalies) - before
    # 分母沿用该标的候选总数，短柱不计入对账异常数。
    _check_limits(src.pool.market, count, len(src.events), len(anomalies))
    return dict(src.metadata(), rows=total, sha256=_sha(raw), anomaly_count=count)


def _manifest(files, anomalies, short, partial):
    total = sum(meta["windows"] for meta in files.values())
    return dict(schema=SCHEMA, pivot_lengths=list(sfp.PIVOT_LENGTHS),
                windows=total, rows=sum(m["rows"] for m in files.values()), files=files,
                reconcile_anomalies=anomalies, short_bar_quarantined=short, partial_5m_quarantined=partial)


def verify(data_dir: Path = DATA, output: Path = OUT_DIR):
    """重建期望文件清单、逐窗内容约束和异常明细。完全不依赖清单提供的路径或计数。"""
    sources, short = _preflight(extract_candidate_windows(data_dir))
    expected = {s.filename for s in sources} | {"manifest.json"}
    if {p.name for p in output.iterdir()} != expected:
        raise ValueError("冻结目录缺少文件或存在额外文件")
    anomalies, partial, files = [], [], {}
    for s in sources:
        files[s.filename] = _read_file(output / s.filename, s, anomalies, partial)
        _maintenance_limits(s, short, partial)
    manifest = _manifest(files, anomalies, short, partial)
    if (output / "manifest.json").read_bytes() != _json(manifest):
        raise ValueError("manifest.json 与离线重建的指纹或对账明细不一致")
    return manifest


def _resume_file(output, src, short):
    """断点只提供比对依据，重算单币指纹、每窗完整性、对账与隔离明细。"""
    path = output / src.filename
    if not path.is_file():
        return None

    def matching(records):
        return [r for r in records if (r["market"], r["symbol"]) == (src.pool.market, src.symbol)]

    for name in (PARTIAL, "manifest.json"):
        checkpoint = output / name
        if not checkpoint.is_file():
            continue
        try:
            saved = json.loads(checkpoint.read_bytes())
            if (saved["schema"] != SCHEMA or saved["pivot_lengths"] != list(sfp.PIVOT_LENGTHS)
                    or src.filename not in saved["files"]):
                continue
            anomalies, partial = [], []
            meta = _read_file(path, src, anomalies, partial)
            # 旧 CORE6 断点不含半截窗字段，仍须完整通过 48 根校验。
            registered = saved.get("partial_5m_quarantined", []) if src.pool.market == "CORE6" else saved["partial_5m_quarantined"]
            if (meta == saved["files"][src.filename]
                    and matching(saved["reconcile_anomalies"]) == anomalies
                    and matching(registered) == partial
                    and matching(saved["short_bar_quarantined"]) == matching(short)):
                return meta, anomalies, partial
        except (ValueError, KeyError, TypeError, OverflowError, csv.Error):
            pass
        break
    return None


def freeze(data_dir: Path = DATA, output: Path = OUT_DIR):
    sources, short = _preflight(extract_candidate_windows(data_dir))
    expected = {s.filename for s in sources} | {"manifest.json", PARTIAL}
    if output.exists() and any(p.name not in expected or not p.is_file() for p in output.iterdir()):
        raise ValueError("冻结目录存在额外文件或目录")
    output.mkdir(parents=True, exist_ok=True)
    files, anomalies, partial = {}, [], []
    # 先校验全部断点，避免补拉前面的损坏文件时覆盖后续标的的断点依据。
    reusable = {s.filename: _resume_file(output, s, short) for s in sources}
    with TemporaryDirectory(dir=output.parent) as tmp, ExitStack() as stack:
        staging = Path(tmp)
        session = None
        for src in sources:
            cached = reusable[src.filename]
            if cached is not None:
                print(f"校验后复用 {src.filename}，共 {len(src.refs)} 窗", flush=True)
                files[src.filename], diffs, recovered = cached
                anomalies.extend(diffs)
                partial.extend(recovered)
                _maintenance_limits(src, short, partial)
                _check_limits(src.pool.market, len(diffs), len(src.events), len(anomalies))
                continue
            if session is None:
                session = stack.enter_context(requests.Session())
            print(f"拉取 {src.filename}，共 {len(src.refs)} 窗", flush=True)
            path = staging / src.filename
            with path.open("w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f, lineterminator="\n")
                writer.writerow(sfp.Bar5m._fields)
                for batch in _batches(src):
                    windows = _request(session, src, batch[0], batch[-1])
                    for ref in batch:
                        writer.writerows(fetch_window(session, src, ref, windows.get(ref.open_ms, [])))
                    time.sleep(0.10)
            files[src.filename] = _read_file(path, src, anomalies, partial)
            _maintenance_limits(src, short, partial)
            path.replace(output / src.filename)
            # 中断后仅复用已完成校验的整币文件，部分清单不能通过正式 --verify。
            (staging / PARTIAL).write_bytes(_json(_manifest(files, anomalies, short, partial)))
            (staging / PARTIAL).replace(output / PARTIAL)
        manifest = _manifest(files, anomalies, short, partial)
        (staging / PARTIAL).write_bytes(_json(manifest))
        (staging / PARTIAL).replace(output / PARTIAL)
        (output / PARTIAL).replace(output / "manifest.json")
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="纯离线全量校验")
    args = parser.parse_args(argv)
    try:
        result = (verify if args.verify else freeze)(DATA, OUT_DIR)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, csv.Error, requests.RequestException) as exc:
        print(f"阻断认证：{exc}", file=sys.stderr)
        return 1
    print(f"完成 {result['windows']} 窗，{result['rows']} 根，"
          f"对账异常 {len(result['reconcile_anomalies'])} 窗，短柱隔离 {len(result['short_bar_quarantined'])} 窗，"
          f"半截窗隔离 {len(result['partial_5m_quarantined'])} 窗")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
