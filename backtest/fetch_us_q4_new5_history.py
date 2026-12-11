"""补拉 2026-Q4 新换入 4 只美股（CRWD / PDD / CCL / RKT）IPO 至今完整日线至 backtest/data/us_27y_audit/。

严格遵循既有 27 年库格式（open_time,close_time,open,high,low,close,volume，UTC 00:00 对齐，Yahoo Finance 拆股复权主源 + Nasdaq API 备用），
零改动 bot/ 或 pine/ 任何生产目录。
"""
from __future__ import annotations

import csv
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "backtest" / "data" / "us_27y_audit"
TARGET_SYMS = ["CRWD", "PDD", "CCL", "RKT"]
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"


def _http_json(url: str, headers: Dict[str, str], timeout: int = 25) -> dict:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_yahoo(sym: str) -> List[Tuple[int, int, float, float, float, float, float]]:
    p1 = 915148800  # 1999-01-01
    p2 = int(time.time())
    today_key = int(datetime.now(timezone.utc).strftime("%Y%m%d"))
    headers = {"User-Agent": UA, "Accept": "application/json"}
    last_err: Exception | None = None
    for host in ("https://query1.finance.yahoo.com/v8/finance/chart", "https://query2.finance.yahoo.com/v8/finance/chart"):
        url = f"{host}/{urllib.parse.quote(sym)}?period1={p1}&period2={p2}&interval=1d&includePrePost=false&events=div,splits"
        for attempt in range(1, 4):
            try:
                data = _http_json(url, headers)
                res = data["chart"]["result"][0]
                ts_arr = res.get("timestamp") or []
                q = res["indicators"]["quote"][0]
                opens, highs, lows, closes, vols = q["open"], q["high"], q["low"], q["close"], q["volume"]
                by_dk: Dict[int, Tuple[int, int, float, float, float, float, float]] = {}
                for i, t in enumerate(ts_arr):
                    o, h, l, c, v = opens[i], highs[i], lows[i], closes[i], vols[i]
                    if t is None or o is None or h is None or l is None or c is None:
                        continue
                    o, h, l, c = float(o), float(h), float(l), float(c)
                    v = float(v) if v is not None else 0.0
                    if o <= 0 or c <= 0 or h < l:
                        continue
                    dt = datetime.fromtimestamp(int(t), tz=timezone.utc)
                    dk = dt.year * 10000 + dt.month * 100 + dt.day
                    if dk >= today_key:
                        continue
                    day_open_ms = int(datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc).timestamp() * 1000)
                    by_dk[dk] = (day_open_ms, day_open_ms + 86399999, o, h, l, c, v)
                if len(by_dk) < 200:
                    raise RuntimeError(f"Too few Yahoo bars for {sym}: {len(by_dk)}")
                return [by_dk[k] for k in sorted(by_dk.keys())]
            except Exception as exc:
                last_err = exc
                time.sleep(0.8 * attempt)
    raise RuntimeError(f"Yahoo fetch failed for {sym}: {last_err}")


def fetch_nasdaq(sym: str) -> List[Tuple[int, int, float, float, float, float, float]]:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    today_key = int(datetime.now(timezone.utc).strftime("%Y%m%d"))
    url = f"https://api.nasdaq.com/api/quote/{urllib.parse.quote(sym)}/historical?assetclass=stocks&fromdate=2010-01-01&todate={today}&limit=9999"
    headers = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/"}
    data = _http_json(url, headers, timeout=30)
    rows = ((data.get("data") or {}).get("tradesTable") or {}).get("rows") or []
    by_dk: Dict[int, Tuple[int, int, float, float, float, float, float]] = {}
    for r in rows:
        try:
            dt = datetime.strptime(r["date"], "%m/%d/%Y").replace(tzinfo=timezone.utc)
            dk = dt.year * 10000 + dt.month * 100 + dt.day
            if dk >= today_key:
                continue
            def _num(x: str) -> float:
                return float(str(x).replace("$", "").replace(",", "").strip())
            o, h, l, c = _num(r["open"]), _num(r["high"]), _num(r["low"]), _num(r["close"])
            v = _num(r["volume"]) if r.get("volume") and r["volume"] != "N/A" else 0.0
            if o <= 0 or c <= 0:
                continue
            day_open_ms = int(dt.timestamp() * 1000)
            by_dk[dk] = (day_open_ms, day_open_ms + 86399999, o, h, l, c, v)
        except Exception:
            continue
    if len(by_dk) < 200:
        raise RuntimeError(f"Too few Nasdaq bars for {sym}: {len(by_dk)}")
    return [by_dk[k] for k in sorted(by_dk.keys())]


def write_csv(path: Path, rows: List[Tuple[int, int, float, float, float, float, float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["open_time", "close_time", "open", "high", "low", "close", "volume"])
        for r in rows:
            w.writerow(r)


def main() -> None:
    report = []
    for sym in TARGET_SYMS:
        out_path = OUT_DIR / f"us27y_{sym}_1d.csv"
        source = "yahoo"
        try:
            rows = fetch_yahoo(sym)
        except Exception as e1:
            print(f"[WARN] Yahoo failed for {sym}: {e1}; trying Nasdaq fallback...", file=sys.stderr)
            source = "nasdaq"
            rows = fetch_nasdaq(sym)
        write_csv(out_path, rows)
        d0 = datetime.fromtimestamp(rows[0][0] / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        d1 = datetime.fromtimestamp(rows[-1][0] / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        # 完整性与单调性校验
        for i in range(1, len(rows)):
            assert rows[i][0] > rows[i - 1][0], f"Non-monotonic date in {sym}"
        report.append({"symbol": sym, "source": source, "bars": len(rows), "start": d0, "end": d1, "path": str(out_path)})
        time.sleep(0.5)

    # 校验 MRNA 既有文件起止范围
    mrna_path = OUT_DIR / "us27y_MRNA_1d.csv"
    with open(mrna_path, encoding="utf-8-sig") as f:
        mrna_rows = list(csv.DictReader(f))
    d0 = datetime.fromtimestamp(int(mrna_rows[0]["open_time"]) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
    d1 = datetime.fromtimestamp(int(mrna_rows[-1]["open_time"]) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
    report.append({"symbol": "MRNA", "source": "existing_27y", "bars": len(mrna_rows), "start": d0, "end": d1, "path": str(mrna_path)})

    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
