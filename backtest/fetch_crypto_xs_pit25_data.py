"""拉取 Phase 1B 加密横截面宽截面（35 币候选池）币安 U 本位永续公开 4H K 线与 8H 资金费率。"""
from __future__ import annotations

import csv
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import requests

ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "data" / "crypto_xs_25_pit"
BASE_URL = "https://fapi.binance.com"

CANDIDATES = (
    "BTC", "ETH", "SOL", "BNB", "LINK", "SUI", "AVAX", "XRP", "ADA", "DOGE",
    "LTC", "BCH", "ETC", "DOT", "FIL", "UNI", "ATOM", "NEAR", "AAVE", "TRX",
    "XLM", "ALGO", "ICP", "SAND", "AXS", "CRV", "VET", "THETA", "APT", "ARB",
    "OP", "TON", "INJ", "SEI", "TIA",
)

START_MS = int(datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
_TLS = threading.local()


def _session() -> requests.Session:
    sess = getattr(_TLS, "sess", None)
    if sess is None:
        sess = requests.Session()
        _TLS.sess = sess
    return sess


def _get_json(path: str, params: Dict[str, Any], max_retry: int = 5) -> Any:
    url = f"{BASE_URL}{path}"
    for attempt in range(max_retry):
        try:
            resp = _session().get(url, params=params, timeout=25)
            if resp.status_code in (403, 418, 429) or resp.status_code >= 500:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:160]}")
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            if attempt + 1 >= max_retry:
                raise
            wait = 12.0 * (attempt + 1) if ("403" in str(exc) or "418" in str(exc)) else 1.0 * (2 ** attempt)
            time.sleep(wait)
    raise RuntimeError("unreachable")


def _fetch_klines_4h(symbol: str, end_ms: int, out_path: Path) -> Tuple[int, int, int]:
    if out_path.is_file() and sum(1 for _ in out_path.open("r", encoding="utf-8")) > 200:
        with out_path.open("r", encoding="utf-8") as f:
            reader = list(csv.DictReader(f))
        if reader:
            return len(reader), int(reader[0]["open_time"]), int(reader[-1]["close_time"])

    rows: List[Tuple[int, str, str, str, str, str, int]] = []
    seen = set()
    cur = START_MS
    while cur < end_ms:
        data = _get_json(
            "/fapi/v1/klines",
            {"symbol": symbol, "interval": "4h", "startTime": cur, "endTime": end_ms - 1, "limit": 1500},
        )
        if not isinstance(data, list) or not data:
            break
        last_open = cur
        for k in data:
            ot = int(k[0])
            ct = int(k[6])
            if ct >= end_ms:
                continue
            if ot not in seen:
                seen.add(ot)
                rows.append((ot, str(k[1]), str(k[2]), str(k[3]), str(k[4]), str(k[5]), ct))
            if ot > last_open:
                last_open = ot
        if len(data) < 1500 or last_open <= cur:
            break
        cur = last_open + 14_400_000
        time.sleep(0.25)

    if not rows:
        raise ValueError(f"{symbol} 无有效 4H K 线")
    rows.sort(key=lambda r: r[0])
    with out_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["open_time", "open", "high", "low", "close", "volume", "close_time"])
        w.writerows(rows)
    return len(rows), rows[0][0], rows[-1][6]


def _fetch_funding(symbol: str, start_ms: int, end_ms: int, out_path: Path) -> Tuple[int, int, int]:
    if out_path.is_file() and sum(1 for _ in out_path.open("r", encoding="utf-8")) > 100:
        with out_path.open("r", encoding="utf-8") as f:
            reader = list(csv.DictReader(f))
        if reader:
            return len(reader), int(reader[0]["fundingTime"]), int(reader[-1]["fundingTime"])

    rows: List[Tuple[int, str]] = []
    seen = set()
    cur = start_ms
    while cur < end_ms:
        data = _get_json(
            "/fapi/v1/fundingRate",
            {"symbol": symbol, "startTime": cur, "endTime": end_ms - 1, "limit": 1000},
        )
        if not isinstance(data, list) or not data:
            break
        last_ts = cur
        for item in data:
            ft = int(item["fundingTime"])
            if ft not in seen:
                seen.add(ft)
                rows.append((ft, str(item["fundingRate"])))
            if ft > last_ts:
                last_ts = ft
        if len(data) < 1000 or last_ts <= cur:
            break
        cur = last_ts + 1
        time.sleep(0.25)

    if not rows:
        raise ValueError(f"{symbol} 无有效资金费率")
    rows.sort(key=lambda r: r[0])
    with out_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["fundingTime", "fundingRate"])
        w.writerows(rows)
    return len(rows), rows[0][0], rows[-1][0]


def _process_coin(coin: str, now_ms: int) -> Tuple[str, Dict[str, Any]]:
    symbol = f"{coin}USDT"
    k_path = OUT_DIR / f"fapi_{symbol}_4h.csv"
    f_path = OUT_DIR / f"funding_{symbol}.csv"
    k_cnt, k_first, k_last = _fetch_klines_4h(symbol, now_ms, k_path)
    f_cnt, f_first, f_last = _fetch_funding(symbol, max(START_MS, k_first - 86_400_000), now_ms, f_path)
    return symbol, {
        "coin": coin,
        "symbol": symbol,
        "klines_4h_count": k_cnt,
        "first_open_utc": datetime.fromtimestamp(k_first / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "last_close_utc": datetime.fromtimestamp(k_last / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "funding_count": f_cnt,
        "first_funding_utc": datetime.fromtimestamp(f_first / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "last_funding_utc": datetime.fromtimestamp(f_last / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
    }


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    now_ms = int(time.time() * 1000)
    # 对齐到最近一根完整已收盘 4H 柱边界
    aligned_end_ms = (now_ms // 14_400_000) * 14_400_000

    succeeded: Dict[str, Dict[str, Any]] = {}
    failed: Dict[str, str] = {}

    with ThreadPoolExecutor(max_workers=1) as pool:
        futs = {pool.submit(_process_coin, c, aligned_end_ms): c for c in CANDIDATES}
        for fut in as_completed(futs):
            c = futs[fut]
            sym = f"{c}USDT"
            try:
                s, meta = fut.result()
                succeeded[s] = meta
                print(f"[OK] {s}: 4H={meta['klines_4h_count']} ({meta['first_open_utc']}..{meta['last_close_utc']}) | FR={meta['funding_count']}", flush=True)
            except Exception as exc:
                failed[sym] = str(exc)
                print(f"[FAIL] {sym}: {exc}", flush=True)

    ordered = {f"{c}USDT": succeeded[f"{c}USDT"] for c in CANDIDATES if f"{c}USDT" in succeeded}
    manifest = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "end_boundary_utc": datetime.fromtimestamp(aligned_end_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "candidate_count": len(CANDIDATES),
        "succeeded_count": len(ordered),
        "failed_count": len(failed),
        "symbols": ordered,
        "failed": failed,
    }
    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"DONE: succeeded={len(ordered)}/{len(CANDIDATES)} failed={len(failed)}", flush=True)
    if len(ordered) < 28:
        raise SystemExit(f"有效币种不足 28 个: {len(ordered)}")


if __name__ == "__main__":
    main()
