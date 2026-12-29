"""只读下载五只补充日线。只在显式执行此脚本时联网，不覆盖旧数据。"""
import csv
import hashlib
import io
import json
import math
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUPPLEMENT = ROOT / "backtest/data/us_s7_supplement"
TICKERS = ("ACN", "PANW", "REGN", "SHOP", "SPOT")
CUTOFF = "2026-12-07"
DAY = 86_400_000
HEADER = ("open_time", "close_time", "open", "high", "low", "close", "volume")


def ymd(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).date().isoformat()


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def download(ticker):
    errors = []
    for host in ("query1", "query2"):
        url = (f"https://{host}.finance.yahoo.com/v8/finance/chart/{ticker}"
               "?period1=915148800&period2=1796688000&interval=1d&includePrePost=false&events=div,splits")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as res:
                body = res.read()
            chart = json.loads(body)["chart"]["result"][0]
            if chart["meta"]["symbol"] != ticker or chart["meta"]["currency"] != "USD":
                raise ValueError(f"行情身份不符 {ticker}")
            quote = chart["indicators"]["quote"][0]
            rows = []
            no_trade = []
            for row in zip(chart["timestamp"], *(quote[k] for k in HEADER[2:]), strict=True):
                t, o, h, l, c, v = row
                start = t * 1000 // DAY * DAY
                if not rows and v == 0 and o == h == l == c:
                    no_trade.append(ymd(start))
                    continue
                if not all(math.isfinite(x) for x in (o,h,l,c,v)) or not (
                        0 < l <= min(o,c) <= max(o,c) <= h and v > 0):
                    raise ValueError(f"无效日线 {ticker} {ymd(start)} {row}")
                if rows and rows[-1][0] >= start:
                    raise ValueError(f"日期重复或逆序 {ticker}")
                rows.append((start, start + DAY - 1, o,h,l,c,v))
            if len(rows) < 210 or ymd(rows[-1][0]) != CUTOFF:
                raise ValueError(f"截止日不符 {ticker} {ymd(rows[-1][0])}")
            stream = io.StringIO()
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(HEADER)
            writer.writerows(rows)
            content = stream.getvalue().encode("utf-8")
            record = dict(ticker=ticker, csv=f"us27y_{ticker}_1d.csv", url=url, rows=len(rows),
                          start=ymd(rows[0][0]), end=ymd(rows[-1][0]), sha256=checksum(content),
                          leading_zero_volume=no_trade, response_sha256=checksum(body),
                          splits=sorted(ymd(e["date"]*1000) for e in
                          chart.get("events", {}).get("splits", {}).values()))
            return record, content
        except Exception as exc:
            errors.append(str(exc))
    raise RuntimeError(f"{ticker}: {errors}")


def main():
    manifest = SUPPLEMENT / "manifest.json"
    if manifest.exists():
        for r in json.loads(manifest.read_text(encoding="utf-8"))["items"]:
            if checksum((SUPPLEMENT / r["csv"]).read_bytes()) != r["sha256"]:
                raise ValueError(r["csv"])
        print("本地补充快照已存在，校验通过，未重复联网。")
        return
    payloads = []
    for ticker in TICKERS:
        record, content = download(ticker)
        print(ticker, record["rows"], record["start"], record["end"], record["splits"], flush=True)
        payloads.append((record, content))
        time.sleep(0.5)
    SUPPLEMENT.mkdir(exist_ok=True)
    for record, content in payloads:
        with (SUPPLEMENT / record["csv"]).open("xb") as handle:
            handle.write(content)
    with manifest.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(dict(as_of=CUTOFF, downloaded_utc=datetime.now(timezone.utc).isoformat(),
                       source="Yahoo Finance chart / indicators.quote / regular hours",
                       items=[item for item, _ in payloads]), handle, indent=2)
        handle.write("\n")


if __name__ == "__main__":
    main()
