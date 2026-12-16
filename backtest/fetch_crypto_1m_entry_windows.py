"""事件驱动拉取加密 CORE6 历史 4H 信号入场窗口（240 根 1m K 线）并做 4H↔1m 无损对账。

用途：为方向 1B（`20261217_crypto_1m_maker_microstructure`）提供严格离线、可复现的真实 1m
微结构数据源，仅调用币安公开 USD-M 永续行情接口（无需 API Key），不触碰任何实盘配置。
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "backtest") not in sys.path:
    sys.path.insert(0, str(ROOT / "backtest"))
if str(ROOT / "backtest" / "audit_2adb957_cleanroom") not in sys.path:
    sys.path.insert(0, str(ROOT / "backtest" / "audit_2adb957_cleanroom"))

from cleanroom_core import CORE6, DATA_CRYPTO_4H, CrBar4H, agg_utc_1d, load_crypto_4h_csv  # noqa: E402
from run_crypto_anti_slippage_research import FlexCoinData  # noqa: E402

FAPI_KLINES_URL = "https://fapi.binance.com/fapi/v1/klines"
OUT_DIR = ROOT / "backtest" / "data" / "crypto_1m_entry_windows"
START_MS = 1609459200000  # 2021-01-01T00:00:00Z
END_MS = 1800000000000
BARS_PER_4H = 240
ONE_MIN_MS = 60_000


def extract_candidate_windows() -> Dict[str, Dict[int, CrBar4H]]:
    """提取 CORE6 全部满足 V6 或 DC 原始信号条件的次根 4H 入场执行柱（超集）。"""
    bars_map = {sym: load_crypto_4h_csv(DATA_CRYPTO_4H / f"crypto_{sym}_4h.csv") for sym in CORE6}
    btc_1d = agg_utc_1d(bars_map["BTCUSDT"])
    windows: Dict[str, Dict[int, CrBar4H]] = {sym: {} for sym in CORE6}

    for sym in CORE6:
        cd = FlexCoinData(sym, bars_map[sym], agg_utc_1d(bars_map[sym]), btc_1d)
        for bi in range(1, len(cd.bars) - 1):
            bar = cd.bars[bi]
            nxt = cd.bars[bi + 1]
            if nxt.open_ms < START_MS or nxt.open_ms >= END_MS:
                continue
            if bar.is_wknd or nxt.is_wknd:
                continue
            atr = cd.atr14[bi]
            if math.isnan(atr) or atr <= 0 or math.isnan(cd.e200[bi]):
                continue

            d = 0
            if (
                not math.isnan(cd.bb_m[bi])
                and not math.isnan(cd.bb_s[bi])
                and not math.isnan(cd.rsi7[bi])
                and not math.isnan(cd.rsi7[bi - 1])
                and abs(bar.close - bar.open) <= 2.2 * atr
                and (1.8 * cd.bb_s[bi] / atr) >= 1.6
                and not math.isnan(cd.day_adx14[bi])
                and cd.day_adx14[bi] >= 25.0
            ):
                t_l = (not cd.day_ready[bi]) or cd.day_bull[bi]
                t_s = (not cd.day_ready[bi]) or cd.day_bear[bi]
                lo = cd.bb_m[bi] - 1.8 * cd.bb_s[bi]
                hi = cd.bb_m[bi] + 1.8 * cd.bb_s[bi]
                lo1 = cd.bb_m[bi - 1] - 1.8 * cd.bb_s[bi - 1]
                hi1 = cd.bb_m[bi - 1] + 1.8 * cd.bb_s[bi - 1]
                e_l = (bar.low <= lo or cd.bars[bi - 1].low <= lo1) and min(cd.rsi7[bi], cd.rsi7[bi - 1]) <= 30.0
                e_s = (bar.high >= hi or cd.bars[bi - 1].high >= hi1) and max(cd.rsi7[bi], cd.rsi7[bi - 1]) >= 70.0
                if t_l and e_l and bar.close > lo and bar.close > bar.open and cd.rsi7[bi] > cd.rsi7[bi - 1] and bar.close >= cd.e200[bi]:
                    d = 1
                elif t_s and e_s and bar.close < hi and bar.close < bar.open and cd.rsi7[bi] < cd.rsi7[bi - 1] and bar.close <= cd.e200[bi]:
                    d = -1

            if d == 0 and not math.isnan(cd.hh_dc[bi]) and not math.isnan(cd.ll_dc[bi]):
                vol_ok = (not math.isnan(cd.vol_sma20[bi])) and cd.vol_sma20[bi] > 0 and bar.volume >= 1.2 * cd.vol_sma20[bi]
                if vol_ok and cd.day_ready[bi] and cd.day_bull[bi] and bar.close > cd.hh_dc[bi] and bar.close > cd.e200[bi]:
                    d = 1
                elif vol_ok and cd.day_ready[bi] and cd.day_bear[bi] and bar.close < cd.ll_dc[bi] and bar.close < cd.e200[bi]:
                    d = -1

            if d != 0:
                windows[sym][nxt.open_ms] = nxt
    return windows


def _window_ohlc_ok(rows: List[Tuple[int, float, float, float, float, float, int]], bar4h: CrBar4H) -> bool:
    if len(rows) != BARS_PER_4H:
        return False
    if rows[0][0] != bar4h.open_ms or rows[-1][0] != bar4h.open_ms + (BARS_PER_4H - 1) * ONE_MIN_MS:
        return False
    o0 = rows[0][1]
    hi = max(r[2] for r in rows)
    lo = min(r[3] for r in rows)
    c1 = rows[-1][4]
    tol = max(1e-8, abs(bar4h.close) * 1e-8)
    return (
        abs(o0 - bar4h.open) <= tol
        and abs(hi - bar4h.high) <= tol
        and abs(lo - bar4h.low) <= tol
        and abs(c1 - bar4h.close) <= tol
    )


def load_existing_windows(csv_path: Path, expected: Dict[int, CrBar4H]) -> Dict[int, List[Tuple[int, float, float, float, float, float, int]]]:
    if not csv_path.exists():
        return {}
    grouped: Dict[int, List[Tuple[int, float, float, float, float, float, int]]] = {}
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            eb = int(row["entry_bar_ms"])
            grouped.setdefault(eb, []).append((
                int(row["open_time"]),
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
                float(row["volume"]),
                int(row["close_time"]),
            ))
    valid: Dict[int, List[Tuple[int, float, float, float, float, float, int]]] = {}
    for eb, rows in grouped.items():
        if eb in expected:
            rows.sort(key=lambda x: x[0])
            if _window_ohlc_ok(rows, expected[eb]):
                valid[eb] = rows
    return valid


def fetch_klines_batch(session: requests.Session, sym: str, start_ms: int, limit: int) -> List[List[Any]]:
    params = {"symbol": sym, "interval": "1m", "startTime": start_ms, "limit": limit}
    for attempt in range(6):
        try:
            resp = session.get(FAPI_KLINES_URL, params=params, timeout=15)
            if resp.status_code in (403, 418, 429) or resp.status_code >= 500:
                wait_s = 15.0 * (attempt + 1)
                print(f"[WARN] {sym} start={start_ms} HTTP {resp.status_code}, backoff {wait_s:.0f}s", flush=True)
                time.sleep(wait_s)
                continue
            resp.raise_for_status()
            used_w = resp.headers.get("X-MBX-USED-WEIGHT-1M")
            if used_w and used_w.isdigit() and int(used_w) > 1600:
                print(f"[PACE] USED_WEIGHT_1M={used_w}, sleeping 15s", flush=True)
                time.sleep(15.0)
            return resp.json()
        except Exception as exc:
            wait_s = 10.0 * (attempt + 1)
            print(f"[WARN] {sym} start={start_ms} err={exc}, retry in {wait_s:.0f}s", flush=True)
            time.sleep(wait_s)
    raise RuntimeError(f"Failed to fetch {sym} start={start_ms} limit={limit} after retries")


def build_batches(missing_ts: List[int]) -> List[Tuple[int, int, List[int]]]:
    """合并相邻 4H 窗口（总跨度 <= 480 分钟，权重保持 2），显著减少总请求数。"""
    batches: List[Tuple[int, int, List[int]]] = []
    i = 0
    n = len(missing_ts)
    while i < n:
        b_start = missing_ts[i]
        group = [b_start]
        if i + 1 < n and missing_ts[i + 1] == b_start + BARS_PER_4H * ONE_MIN_MS:
            group.append(missing_ts[i + 1])
            i += 2
            limit = BARS_PER_4H * 2
        else:
            i += 1
            limit = BARS_PER_4H
        batches.append((b_start, limit, group))
    return batches


def write_coin_csv(csv_path: Path, data: Dict[int, List[Tuple[int, float, float, float, float, float, int]]]) -> str:
    tmp_path = csv_path.with_suffix(".csv.tmp")
    with tmp_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["entry_bar_ms", "open_time", "open", "high", "low", "close", "volume", "close_time"])
        for eb in sorted(data.keys()):
            for r in data[eb]:
                w.writerow([eb, r[0], f"{r[1]:.10g}", f"{r[2]:.10g}", f"{r[3]:.10g}", f"{r[4]:.10g}", f"{r[5]:.10g}", r[6]])
    tmp_path.replace(csv_path)
    return hashlib.sha256(csv_path.read_bytes()).hexdigest()


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    expected_map = extract_candidate_windows()
    session = requests.Session()
    session.headers.update({"User-Agent": "SOP-Research-1m-Fetcher/1.0"})

    manifest: Dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": FAPI_KLINES_URL,
        "bars_per_window": BARS_PER_4H,
        "coins": {},
    }
    total_missing_after = 0
    total_mismatch_after = 0

    for sym in CORE6:
        expected = expected_map[sym]
        csv_path = OUT_DIR / f"{sym}_1m_windows.csv"
        cached = load_existing_windows(csv_path, expected)
        missing = sorted(t for t in expected.keys() if t not in cached)
        batches = build_batches(missing)
        print(f"[{sym}] expected={len(expected)} cached={len(cached)} missing={len(missing)} batches={len(batches)}", flush=True)

        for idx, (b_start, limit, group) in enumerate(batches, 1):
            raw = fetch_klines_batch(session, sym, b_start, limit)
            by_open: Dict[int, Tuple[int, float, float, float, float, float, int]] = {}
            for k in raw:
                ot = int(k[0])
                by_open[ot] = (ot, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]), int(k[6]))
            for eb in group:
                rows = [by_open[eb + m * ONE_MIN_MS] for m in range(BARS_PER_4H) if (eb + m * ONE_MIN_MS) in by_open]
                cached[eb] = rows
            if idx % 50 == 0 or idx == len(batches):
                print(f"  [{sym}] progress {idx}/{len(batches)}", flush=True)
            time.sleep(0.14)

        sha = write_coin_csv(csv_path, cached)
        ok_cnt = 0
        bad_cnt = 0
        discrepancies: List[Dict[str, Any]] = []
        for eb, bar4h in expected.items():
            rows = cached.get(eb, [])
            if _window_ohlc_ok(rows, bar4h):
                ok_cnt += 1
            else:
                bad_cnt += 1
                discrepancies.append({
                    "entry_bar_ms": eb,
                    "date": bar4h.date_str,
                    "len": len(rows),
                    "bar_4h": [bar4h.open, bar4h.high, bar4h.low, bar4h.close],
                    "agg_1m": [rows[0][1], max(r[2] for r in rows), min(r[3] for r in rows), rows[-1][4]] if rows else [],
                })
        miss_cnt = len(expected) - len(cached)
        total_missing_after += miss_cnt
        total_mismatch_after += bad_cnt
        manifest["coins"][sym] = {
            "expected_windows": len(expected),
            "reconciled_ok": ok_cnt,
            "ohlc_mismatch": bad_cnt,
            "discrepancies": discrepancies,
            "missing": miss_cnt,
            "csv_sha256": sha,
            "csv_file": f"{sym}_1m_windows.csv",
        }
        print(f"[{sym}] DONE ok={ok_cnt}/{len(expected)} mismatch={bad_cnt} missing={miss_cnt}", flush=True)

    manifest["total_windows"] = sum(v["expected_windows"] for v in manifest["coins"].values())
    manifest["total_reconciled_ok"] = sum(v["reconciled_ok"] for v in manifest["coins"].values())
    manifest["total_mismatch"] = total_mismatch_after
    manifest["total_missing"] = total_missing_after
    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"ALL_DONE total={manifest['total_windows']} ok={manifest['total_reconciled_ok']} mismatch={total_mismatch_after} missing={total_missing_after}", flush=True)
    if total_missing_after > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
