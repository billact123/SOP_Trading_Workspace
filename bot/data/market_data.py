"""美股常规正盘日线双源行情拉取器（Yahoo Finance RTH 主源 + Stooq 备源交叉校验）。"""

from __future__ import annotations

import csv
import io
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

from bot.core.models import Bar, SymbolConfig
from bot.data.calendar_us import is_nyse_early_close, is_nyse_trading_day, now_et

logger = logging.getLogger(__name__)


class DataIntegrityError(RuntimeError):
    """双源收盘价冲突或关键基准缺失异常。"""


class MarketDataFetcher:
    """拉取美股常规正盘（RTH 09:30-16:00 ET）日线 OHLCV，并执行双源校验。"""

    YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
    STOOQ_URL = "https://stooq.com/q/d/l/?s={stooq}&i=d"
    TWELVEDATA_URL = "https://api.twelvedata.com/time_series"
    FRED_VIX_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=VIXCLS"

    def __init__(
        self,
        proxy_url: str = "",
        timeout_sec: int = 20,
        history_range: str = "2y",
        include_pre_post: bool = False,
        dual_source_max_diff_pct: float = 0.003,
        request_delay_sec: float = 0.18,
        cache_dir: str = "bot/data/ohlcv_cache",
        provider: str = "auto",
        twelvedata_api_key: str = "",
        twelvedata_rpm: int = 8,
    ) -> None:
        self.timeout_sec = timeout_sec
        self.history_range = history_range
        self.include_pre_post = include_pre_post
        self.dual_source_max_diff_pct = dual_source_max_diff_pct
        self.request_delay_sec = request_delay_sec
        self.provider = (provider or "auto").strip().lower()
        self.twelvedata_api_key = (twelvedata_api_key or os.getenv("TWELVEDATA_API_KEY", "")).strip()
        self.twelvedata_rpm = max(1, int(twelvedata_rpm))
        self._td_req_times: List[float] = []
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._stooq_consec_fail = 0

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
                )
            }
        )
        if proxy_url:
            self.session.proxies = {"http": proxy_url, "https": proxy_url}

    def fetch_yahoo_daily(self, ticker: str) -> List[Bar]:
        """从 Yahoo Finance Chart API v8 拉取严格常规正盘 RTH 日线。"""
        url = self.YAHOO_URL.format(ticker=ticker)
        params = {
            "range": self.history_range,
            "interval": "1d",
            "includePrePost": "true" if self.include_pre_post else "false",
        }
        last_err: Optional[Exception] = None
        for attempt in range(1, 4):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout_sec)
                if resp.status_code == 429:
                    last_err = RuntimeError(f"HTTP 429 Too Many Requests ({ticker})")
                    time.sleep(1.2 * attempt)
                    continue
                resp.raise_for_status()
                data = resp.json()
                chart = data.get("chart", {})
                results = chart.get("result") or []
                if not results:
                    raise ValueError(f"Yahoo 返回空数据: {ticker}")
                res0 = results[0]
                ts_list = res0.get("timestamp") or []
                quote = (res0.get("indicators", {}).get("quote") or [{}])[0]
                opens = quote.get("open") or []
                highs = quote.get("high") or []
                lows = quote.get("low") or []
                closes = quote.get("close") or []
                vols = quote.get("volume") or []

                bars: List[Bar] = []
                seen_dates = set()
                for idx, ts in enumerate(ts_list):
                    if ts is None:
                        continue
                    o = opens[idx] if idx < len(opens) else None
                    h = highs[idx] if idx < len(highs) else None
                    l = lows[idx] if idx < len(lows) else None
                    c = closes[idx] if idx < len(closes) else None
                    v = vols[idx] if idx < len(vols) else 0.0
                    if None in (o, h, l, c) or c <= 0:
                        continue
                    dt = datetime.fromtimestamp(int(ts), tz=timezone.utc)
                    dstr = dt.strftime("%Y-%m-%d")
                    if dstr in seen_dates:
                        # 若同日重复（如盘中快照），保留最新一根
                        bars[-1] = Bar(
                            open_time_ms=int(ts) * 1000,
                            close_time_ms=int(ts) * 1000 + 86399999,
                            date_str=dstr,
                            year=dt.year,
                            open=float(o),
                            high=float(h),
                            low=float(l),
                            close=float(c),
                            volume=float(v or 0.0),
                        )
                        continue
                    seen_dates.add(dstr)
                    bars.append(
                        Bar(
                            open_time_ms=int(ts) * 1000,
                            close_time_ms=int(ts) * 1000 + 86399999,
                            date_str=dstr,
                            year=dt.year,
                            open=float(o),
                            high=float(h),
                            low=float(l),
                            close=float(c),
                            volume=float(v or 0.0),
                        )
                    )
                if not bars:
                    raise ValueError(f"Yahoo 解析出 0 根有效日线: {ticker}")
                # 严格校验最后一根 K 线为已收盘交易日，避免盘中补跑读入半成品柱
                cur_et = now_et()
                today_et_str = cur_et.strftime("%Y-%m-%d")
                if bars and bars[-1].date_str == today_et_str:
                    close_h = 13 if is_nyse_early_close(cur_et.date()) else 16
                    if (not is_nyse_trading_day(cur_et.date())) or (cur_et.hour < close_h):
                        bars = bars[:-1]
                if not bars:
                    raise ValueError(f"Yahoo 剔除未收盘柱后无有效日线: {ticker}")
                self._save_cache(ticker, bars)
                return bars
            except Exception as exc:
                last_err = exc
                time.sleep(0.5 * attempt)
        raise RuntimeError(f"Yahoo 拉取 {ticker} 失败: {last_err}")

    def fetch_stooq_latest_close(self, stooq_ticker: str) -> Optional[Tuple[str, float]]:
        """从 Stooq 拉取备源最新日线收盘价用于双源交叉校验（带 5s 短超时与连续失败自动熔断）。"""
        if not stooq_ticker or self._stooq_consec_fail >= 2:
            return None
        url = self.STOOQ_URL.format(stooq=stooq_ticker)
        try:
            resp = self.session.get(url, timeout=min(5, self.timeout_sec))
            if resp.status_code != 200 or not resp.text or "No data" in resp.text:
                return None
            reader = csv.DictReader(io.StringIO(resp.text))
            last_row = None
            for row in reader:
                if row.get("Date") and row.get("Close"):
                    last_row = row
            if not last_row:
                return None
            self._stooq_consec_fail = 0
            return last_row["Date"].strip(), float(last_row["Close"])
        except Exception as exc:
            self._stooq_consec_fail += 1
            logger.warning("Stooq 备源拉取 %s 异常（降级仅用主源）: %s", stooq_ticker, exc)
            return None

    @staticmethod
    def _normalize_twelvedata_symbol(ticker: str) -> str:
        t = (ticker or "").strip()
        if t == "^VIX":
            return "VIX"
        return t.lstrip("^").replace("-", ".")

    def _wait_twelvedata_slot(self) -> None:
        if self.twelvedata_rpm <= 0:
            return
        now = time.monotonic()
        self._td_req_times = [ts for ts in self._td_req_times if (now - ts) < 61.0]
        if len(self._td_req_times) >= self.twelvedata_rpm:
            wait_sec = 61.5 - (now - self._td_req_times[0])
            if wait_sec > 0:
                logger.info("TwelveData 免费额度限流保护，等待 %.1fs...", wait_sec)
                time.sleep(wait_sec)
            now = time.monotonic()
            self._td_req_times = [ts for ts in self._td_req_times if (now - ts) < 61.0]
        self._td_req_times.append(time.monotonic())

    def fetch_twelvedata_daily(self, ticker: str, outputsize: int = 360) -> List[Bar]:
        """从 Twelve Data 官方 REST API 拉取美股/ETF 日线 OHLCV（自动处理每分钟额度窗口与时间正序）。"""
        if not self.twelvedata_api_key:
            raise RuntimeError("未配置 TWELVEDATA_API_KEY")
        sym = self._normalize_twelvedata_symbol(ticker)
        params = {
            "symbol": sym,
            "interval": "1day",
            "outputsize": outputsize,
            "apikey": self.twelvedata_api_key,
            "format": "JSON",
        }
        last_err: Optional[Exception] = None
        for attempt in range(1, 4):
            try:
                self._wait_twelvedata_slot()
                resp = self.session.get(self.TWELVEDATA_URL, params=params, timeout=self.timeout_sec)
                if resp.status_code == 429:
                    last_err = RuntimeError(f"TwelveData HTTP 429 ({sym})")
                    time.sleep(62.0)
                    continue
                if resp.status_code in (400, 401, 403, 404):
                    raise RuntimeError(f"TwelveData HTTP {resp.status_code} ({sym})")
                resp.raise_for_status()
                data = resp.json()
                if data.get("status") == "error":
                    msg = str(data.get("message", ""))
                    code = int(data.get("code") or 0)
                    if code == 429 or "credits for the current minute" in msg.lower():
                        logger.warning("TwelveData 触发分钟额度限制(%s)，等待 62s 重试...", sym)
                        time.sleep(62.0)
                        continue
                    raise RuntimeError(f"TwelveData 返回错误({sym}): {msg}")

                values = data.get("values") or []
                if not values:
                    raise ValueError(f"TwelveData 返回空数据: {sym}")

                bars: List[Bar] = []
                seen_dates = set()
                for row in reversed(values):
                    dstr = str(row.get("datetime", "")).strip()[:10]
                    if not dstr or dstr in seen_dates:
                        continue
                    try:
                        o = float(row["open"])
                        h = float(row["high"])
                        l = float(row["low"])
                        c = float(row["close"])
                        v = float(row.get("volume") or 0.0)
                    except (KeyError, TypeError, ValueError):
                        continue
                    if c <= 0:
                        continue
                    dt = datetime.strptime(dstr, "%Y-%m-%d").replace(tzinfo=timezone.utc)
                    ts_ms = int(dt.timestamp() * 1000)
                    seen_dates.add(dstr)
                    bars.append(
                        Bar(
                            open_time_ms=ts_ms,
                            close_time_ms=ts_ms + 86399999,
                            date_str=dstr,
                            year=dt.year,
                            open=o,
                            high=h,
                            low=l,
                            close=c,
                            volume=v,
                        )
                    )
                if not bars:
                    raise ValueError(f"TwelveData 解析出 0 根有效日线: {sym}")
                cur_et = now_et()
                today_et_str = cur_et.strftime("%Y-%m-%d")
                if bars and bars[-1].date_str == today_et_str:
                    close_h = 13 if is_nyse_early_close(cur_et.date()) else 16
                    if (not is_nyse_trading_day(cur_et.date())) or (cur_et.hour < close_h):
                        bars = bars[:-1]
                if not bars:
                    raise ValueError(f"TwelveData 剔除未收盘柱后无有效日线: {sym}")
                self._save_cache(ticker, bars)
                return bars
            except RuntimeError:
                raise
            except Exception as exc:
                err_txt = str(exc).replace(self.twelvedata_api_key, "***")
                last_err = RuntimeError(err_txt)
                time.sleep(1.0 * attempt)
        raise RuntimeError(f"TwelveData 拉取 {sym} 失败: {last_err}")

    def fetch_fred_vix_daily(self, max_rows: int = 400) -> List[Bar]:
        """从美国美联储 FRED 官方公开源拉取近 2 年 CBOE VIX 日线收盘序列 (VIXCLS)。"""
        cosd = (datetime.now(timezone.utc) - timedelta(days=760)).strftime("%Y-%m-%d")
        url = f"{self.FRED_VIX_URL}&cosd={cosd}"
        last_err: Optional[Exception] = None
        resp = None
        for attempt in range(1, 4):
            try:
                resp = self.session.get(
                    url,
                    headers={"User-Agent": "SOP-US-v4-Bot/1.0"},
                    timeout=max(30, self.timeout_sec),
                )
                resp.raise_for_status()
                break
            except Exception as exc:
                last_err = exc
                time.sleep(1.5 * attempt)
        if resp is None:
            raise RuntimeError(f"FRED VIXCLS 拉取失败: {last_err}")
        reader = csv.DictReader(io.StringIO(resp.text))
        bars: List[Bar] = []
        seen_dates = set()
        for row in reader:
            dstr = (row.get("observation_date") or row.get("DATE") or "").strip()[:10]
            raw_val = (row.get("VIXCLS") or "").strip()
            if not dstr or not raw_val or raw_val == "." or dstr in seen_dates:
                continue
            try:
                val = float(raw_val)
            except ValueError:
                continue
            if val <= 0:
                continue
            dt = datetime.strptime(dstr, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            ts_ms = int(dt.timestamp() * 1000)
            seen_dates.add(dstr)
            bars.append(
                Bar(
                    open_time_ms=ts_ms,
                    close_time_ms=ts_ms + 86399999,
                    date_str=dstr,
                    year=dt.year,
                    open=val,
                    high=val,
                    low=val,
                    close=val,
                    volume=0.0,
                )
            )
        if not bars:
            raise RuntimeError("FRED VIXCLS 返回 0 根有效日线")
        bars = bars[-max_rows:]
        self._save_cache("^VIX", bars)
        return bars

    def fetch_and_validate(
        self,
        yahoo_ticker: str,
        stooq_ticker: str = "",
        strict_vix_range: bool = False,
        expected_date: str = "",
    ) -> Tuple[List[Bar], str]:
        """拉取主源并执行合理性/双源校验，返回 (bars, 校验说明)。"""
        use_td = bool(self.twelvedata_api_key) and self.provider in ("auto", "twelvedata")

        if strict_vix_range:
            errs: List[str] = []
            saw_integrity_error = False
            stale_best: Optional[Tuple[List[Bar], str]] = None
            sources: List[Tuple[str, object]] = []
            if self.provider != "yahoo":
                sources.append(("FRED", lambda: self.fetch_fred_vix_daily()))
            if use_td:
                sources.append(("TwelveData", lambda: self.fetch_twelvedata_daily(yahoo_ticker)))
            sources.append(("Yahoo", lambda: self.fetch_yahoo_daily(yahoo_ticker)))

            for cand_src, loader in sources:
                try:
                    cand_bars = loader()
                except Exception as exc:
                    err_msg = str(exc)
                    if self.twelvedata_api_key:
                        err_msg = err_msg.replace(self.twelvedata_api_key, "***")
                    errs.append(f"{cand_src}:{err_msg}")
                    logger.warning("VIX 备源 %s 拉取失败: %s", cand_src, err_msg)
                    continue
                if not cand_bars:
                    errs.append(f"{cand_src}:empty")
                    continue
                latest = cand_bars[-1]
                if not (5.0 <= latest.close <= 120.0):
                    saw_integrity_error = True
                    err_msg = f"VIX 数值异常: {latest.close} (日期 {latest.date_str})"
                    errs.append(f"{cand_src}:{err_msg}")
                    logger.warning("VIX 数据源 %s %s，尝试回退备源...", cand_src, err_msg)
                    continue
                if (not expected_date) or (latest.date_str >= expected_date):
                    return cand_bars, f"VIX合理性通过({cand_src}:{latest.close:.2f})"
                logger.warning(
                    "%s VIX 日期滞后(%s 早于 %s)，尝试回退实时数据源...",
                    cand_src,
                    latest.date_str,
                    expected_date,
                )
                if stale_best is None or latest.date_str > stale_best[0][-1].date_str:
                    stale_best = (cand_bars, cand_src)

            if stale_best is not None:
                s_bars, s_src = stale_best
                s_latest = s_bars[-1]
                if expected_date:
                    try:
                        exp_d = datetime.strptime(expected_date, "%Y-%m-%d").date()
                        got_d = datetime.strptime(s_latest.date_str, "%Y-%m-%d").date()
                        if (exp_d - got_d).days > 5:
                            raise DataIntegrityError(
                                f"VIX 最新可用数据 {s_src}({s_latest.date_str}) 滞后超过 5 天（期望 {expected_date}）"
                            )
                    except DataIntegrityError:
                        raise
                    except Exception:
                        pass
                err_suffix = f" | 备源失败: {'; '.join(errs)}" if errs else ""
                logger.warning(
                    "⚠️ VIX 全部数据源均滞后于 %s，降级使用最新可用 %s(%s=%.2f)%s",
                    expected_date,
                    s_src,
                    s_latest.date_str,
                    s_latest.close,
                    err_suffix,
                )
                return (
                    s_bars,
                    f"⚠️VIX滞后({s_src}:{s_latest.close:.2f} @ {s_latest.date_str} 早于 {expected_date})",
                )
            if saw_integrity_error:
                raise DataIntegrityError(f"VIX 全部数据源数值异常或拉取失败: {'; '.join(errs)}")
            raise RuntimeError(f"VIX 全部数据源拉取失败: {'; '.join(errs)}")

        if use_td:
            bars = self.fetch_twelvedata_daily(yahoo_ticker)
            # P2-2: TwelveData 单日异动 >25%（疑似未复权拆股或脏数据）强制触发双源交叉核验
            if len(bars) >= 2 and bars[-2].close > 0:
                latest_td = bars[-1]
                day_chg = abs(latest_td.close - bars[-2].close) / bars[-2].close
                if day_chg > 0.25:
                    sec_close: Optional[float] = None
                    sec_date = ""
                    sec_src = ""
                    if stooq_ticker:
                        st_td = self.fetch_stooq_latest_close(stooq_ticker)
                        if st_td is not None:
                            sec_date, sec_close = st_td
                            sec_src = "Stooq"
                    if sec_close is None:
                        try:
                            yb = self.fetch_yahoo_daily(yahoo_ticker)
                            if yb:
                                sec_date, sec_close = yb[-1].date_str, yb[-1].close
                                sec_src = "Yahoo"
                        except Exception:
                            pass
                    if sec_close is not None and sec_date == latest_td.date_str and latest_td.close > 0:
                        diff_pct = abs(latest_td.close - sec_close) / latest_td.close
                        if diff_pct > max(self.dual_source_max_diff_pct, 0.015):
                            raise DataIntegrityError(
                                f"{yahoo_ticker} TwelveData 疑似未复权拆股/脏数据({latest_td.date_str}): "
                                f"TD={latest_td.close:.4f} vs {sec_src}={sec_close:.4f} (偏差 {diff_pct*100:.2f}%)"
                            )
                        return bars, f"TwelveData+双源异动复核通过({sec_src}偏差{diff_pct*100:.2f}%)"
            return bars, "TwelveData官方API通过"

        bars = self.fetch_yahoo_daily(yahoo_ticker)
        latest = bars[-1]

        if stooq_ticker:
            st = self.fetch_stooq_latest_close(stooq_ticker)
            if st is None:
                return bars, "备源暂不可达(已用主源)"
            st_date, st_close = st
            if st_date == latest.date_str and latest.close > 0:
                diff_pct = abs(latest.close - st_close) / latest.close
                if diff_pct > self.dual_source_max_diff_pct:
                    raise DataIntegrityError(
                        f"{yahoo_ticker} 双源收盘价冲突({latest.date_str}): "
                        f"Yahoo={latest.close:.4f} vs Stooq={st_close:.4f} (偏差 {diff_pct*100:.2f}%)"
                    )
                return bars, f"双源一致(偏差{diff_pct*100:.3f}%)"
            return bars, f"备源日期滞后({st_date} vs {latest.date_str})"
        return bars, "单源通过"

    def fetch_universe_daily(
        self,
        universe: List[SymbolConfig],
        macro_cfg: Dict,
    ) -> Tuple[List[Bar], List[Bar], List[Bar], Dict[str, List[Bar]], Dict[str, str]]:
        """批量拉取宏观基准 (QQQ/SPY/VIX) 与全部 34 只标的日线。"""
        notes: Dict[str, str] = {}
        qqq_bars, notes["QQQ"] = self.fetch_and_validate(
            macro_cfg["qqq"]["yahoo"], macro_cfg["qqq"].get("stooq", "")
        )
        time.sleep(self.request_delay_sec)
        spy_bars, notes["SPY"] = self.fetch_and_validate(
            macro_cfg["spy"]["yahoo"], macro_cfg["spy"].get("stooq", "")
        )
        time.sleep(self.request_delay_sec)
        qqq_latest_date = qqq_bars[-1].date_str if qqq_bars else ""
        vix_bars, notes["VIX"] = self.fetch_and_validate(
            macro_cfg["vix"]["yahoo"],
            "",
            strict_vix_range=True,
            expected_date=qqq_latest_date,
        )
        logger.info(
            "[行情进度] 宏观基准就绪: QQQ(%s), SPY(%s), VIX(%s)",
            notes["QQQ"],
            notes["SPY"],
            notes["VIX"],
        )
        time.sleep(self.request_delay_sec)

        bars_by_symbol: Dict[str, List[Bar]] = {}
        for idx, cfg in enumerate(universe, 1):
            if cfg.yahoo == "QQQ":
                bars_by_symbol[cfg.symbol] = qqq_bars
                notes[cfg.symbol] = notes["QQQ"]
                logger.info("[行情进度] %d/%d %s -> 复用QQQ基准", idx, len(universe), cfg.symbol)
                continue
            if cfg.yahoo == "SPY":
                bars_by_symbol[cfg.symbol] = spy_bars
                notes[cfg.symbol] = notes["SPY"]
                logger.info("[行情进度] %d/%d %s -> 复用SPY基准", idx, len(universe), cfg.symbol)
                continue
            bars, note = self.fetch_and_validate(cfg.yahoo, cfg.stooq)
            bars_by_symbol[cfg.symbol] = bars
            notes[cfg.symbol] = note
            logger.info("[行情进度] %d/%d %s -> %s", idx, len(universe), cfg.symbol, note)
            time.sleep(self.request_delay_sec)

        return qqq_bars, spy_bars, vix_bars, bars_by_symbol, notes

    def _save_cache(self, ticker: str, bars: List[Bar]) -> None:
        safe = ticker.replace("^", "IDX_").replace("/", "_")
        path = self.cache_dir / f"{safe}_1d.csv"
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["open_time", "close_time", "open", "high", "low", "close", "volume"])
            for b in bars:
                w.writerow([b.open_time_ms, b.close_time_ms, b.open, b.high, b.low, b.close, b.volume])


def load_local_csv_bars(path: str | os.PathLike) -> List[Bar]:
    """加载本地历史 OHLCV CSV（兼容 backtest/data/us_core_10y 格式）。"""
    bars: List[Bar] = []
    with open(path, "r", encoding="utf-8") as f:
        lines = f.read().splitlines()
    for ln in lines[1:]:
        ln = ln.strip()
        if not ln:
            continue
        p = ln.split(",")
        if len(p) < 7:
            continue
        ot = int(p[0])
        ct = int(p[1])
        dt = datetime.fromtimestamp(ot / 1000.0, tz=timezone.utc)
        bars.append(
            Bar(
                open_time_ms=ot,
                close_time_ms=ct,
                date_str=dt.strftime("%Y-%m-%d"),
                year=dt.year,
                open=float(p[2]),
                high=float(p[3]),
                low=float(p[4]),
                close=float(p[5]),
                volume=float(p[6]),
            )
        )
    return bars
