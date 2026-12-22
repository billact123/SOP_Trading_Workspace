"""防御资产日线。保存原始输入，便于截断后独立重建拼接序列。"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent / "data"
OUT = ROOT / "defensive_metals_27y"
SOURCES = {"GOLD_27Y": ("GC=F", "GLD"), "SILVER_27Y": ("SI=F", "SLV"),
           "XLE_27Y": (None, "XLE"), "DBC": (None, "DBC")}
FIELDS = ("open", "high", "low", "close")


def day(ts):
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()


def fetch(symbol):
    errors = []
    for attempt in range(3):
        for host in ("query1", "query2"):
            url = (f"https://{host}.finance.yahoo.com/v8/finance/chart/{quote(symbol)}"
                   "?period1=946684800&period2=1798761600&interval=1d&events=div,splits")
            try:
                with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
                    result = json.load(r)["chart"]["result"][0]
                q = result["indicators"]["quote"][0]
                adj = result["indicators"]["adjclose"][0]["adjclose"]
                rows = {}
                for i, ts in enumerate(result["timestamp"]):
                    ds = day(ts)
                    prices = tuple(q[k][i] for k in FIELDS)
                    if ds >= day(time.time()) or ds < "2000-01-01":
                        continue
                    if not all(v and math.isfinite(v) and v > 0 for v in (*prices, adj[i])):
                        continue
                    factor = 1. if symbol.endswith("=F") else adj[i] / prices[-1]
                    rows[ds] = tuple(x * factor for x in prices)
                if len(rows) < 200:
                    raise ValueError(f"{symbol} 有效数据仅 {len(rows)} 行")
                return url, rows
            except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
                errors.append(str(exc))
        time.sleep(attempt + 1)
    raise RuntimeError(f"{symbol} 抓取失败 {errors}")


def stitch(primary, etf):
    """切换日仍结算期货，ETF 当天收盘只作为下一日的分母。"""
    switch = min(etf) if etf else None
    if primary and switch and (switch not in primary or min(primary) >= switch):
        raise ValueError("期货未覆盖 ETF 首日，无法无缝切换")
    out = {}
    nav = 100.
    for rows, native in ((primary, False), (etf, True)):
        prev = None
        for ds, prices in sorted(rows.items()):
            if not native and switch and ds > switch:
                break
            if prev is None and native and primary:
                prev = prices[-1]
                continue
            denom = prev or prices[-1]
            out[ds] = tuple(nav * (v / denom) for v in prices)
            nav = out[ds][-1]
            prev = prices[-1]
    return out


def load_defensive_asset_csv(path, max_date_inclusive=None):
    rows = {}
    with Path(path).open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            ds = row["date"]
            if max_date_inclusive and ds > max_date_inclusive:
                break
            rows[ds] = tuple(float(row[k]) for k in FIELDS)
    return rows


def save(name, rows, calendar, **info):
    path = OUT / (name + ".csv")
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(("date", *FIELDS))
        w.writerows((ds, *px) for ds, px in sorted(rows.items()))
    start, end = min(rows), max(rows)
    gaps = sorted(ds for ds in calendar - rows.keys() if start <= ds <= end)
    print(name, start, end, len(rows), "gaps", len(gaps), flush=True)
    return dict(start=start, end=end, rows=len(rows), gaps=gaps,
                missing_before_start=sum(1 for d in calendar if "2000-01-01" <= d < start),
                missing_after_end=sum(1 for d in calendar if d > end),
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(), **info)


def main():
    with (ROOT / "us_27y_audit/us27y_QQQ_1d.csv").open(encoding="utf-8-sig") as f:
        calendar = {day(int(r["open_time"]) / 1000) for r in csv.DictReader(f)}
    raw = {s: fetch(s) for pair in SOURCES.values() for s in pair if s}
    built = {name: stitch(raw[fut][1] if fut else {}, raw[etf][1])
             for name, (fut, etf) in SOURCES.items()}
    OUT.mkdir(exist_ok=True)
    meta = {"calendar": "us27y_QQQ_1d.csv", "requested_start": "2000-01-01",
            "source": "Yahoo Finance", "raw": {}, "assets": {}}
    for s, (url, rows) in raw.items():
        meta["raw"][s] = save("raw_" + s, rows, calendar, url=url)
    for name, (fut, etf) in SOURCES.items():
        dates = sorted(raw[etf][1])
        meta["assets"][name] = save(name, built[name], calendar, futures=fut, etf=etf,
                                    switch=dates[0] if fut else None,
                                    first_etf_return=dates[1])
    (OUT / "metadata.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
