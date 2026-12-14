"""币安 U 本位永续合约（fapi.binance.com · 支持 TRADIFI_PERPETUAL 美股永续）生产级适配器。"""

from __future__ import annotations

import hashlib
import hmac
import logging
import threading
import time
import urllib.parse
import uuid
from typing import Any, Dict, List, Optional, Tuple

import requests

from bot.core.models import AccountSnapshot, ContractSpec, ExecutionResult
from bot.core.portfolio import floor_to_step
from bot.exchange.base import BrokerAdapter

logger = logging.getLogger(__name__)


class SecurityViolation(Exception):
    """安全红线违规（如 API Key 开启提现权限），必须立即中止启动。"""


class BinanceAPIError(RuntimeError):
    """币安接口返回业务错误（保留 HTTP 状态码便于区分 5xx 与确定性 4xx 业务拒绝）。"""

    def __init__(self, code: int, msg: str, http_status: Optional[int] = None) -> None:
        self.code = code
        self.msg = msg
        self.http_status = http_status
        super().__init__(f"BinanceAPIError({code}): {msg}")


class BinanceFuturesAdapter(BrokerAdapter):
    """币安期货 REST API 适配器（纯 requests 实现，零重型第三方封装）。"""

    BASE_URL = "https://fapi.binance.com"

    def __init__(
        self,
        api_key: str = "",
        api_secret: str = "",
        proxy_url: str = "",
        timeout_sec: int = 20,
        recv_window: int = 5000,
        base_url: Optional[str] = None,
        use_algo_conditional: bool = True,
    ) -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        self.timeout_sec = timeout_sec
        self.recv_window = recv_window
        self.base_url = (base_url or self.BASE_URL).rstrip("/")
        self.sapi_base_url = "https://api.binance.com"
        self.use_algo_conditional = bool(use_algo_conditional)
        self._time_offset_ms = 0
        self._spec_cache: Dict[str, ContractSpec] = {}
        self._req_tls = threading.local()
        self._yield_cache_ttl_sec: float = 1800.0
        self._yield_err_backoff_sec: float = 120.0
        self._last_yield_fetch_ts: float = 0.0
        self._last_yield_since_ms: Optional[int] = None
        self._cached_yield_rows: List[Dict] = []
        self._last_yield_err_ts: float = 0.0
        self._last_yield_err_msg: str = ""
        self._last_bfusd_balance: float = 0.0

        self.session = requests.Session()
        if api_key:
            self.session.headers.update({"X-MBX-APIKEY": api_key})
        if proxy_url:
            self.session.proxies = {"http": proxy_url, "https": proxy_url}

    # --- 底层请求与签名 ---
    def sync_server_time(self) -> int:
        data = self._public_get("/fapi/v1/time")
        server_ms = int(data["serverTime"])
        local_ms = int(time.time() * 1000)
        self._time_offset_ms = server_ms - local_ms
        return self._time_offset_ms

    def _public_get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        url = f"{self.base_url}{path}"
        last_err: Optional[Exception] = None
        for attempt in range(1, 4):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout_sec)
                if resp.status_code in (429, 418, 500, 502, 503, 504):
                    time.sleep(0.6 * attempt)
                    continue
                data = resp.json()
                if resp.status_code >= 400:
                    raise BinanceAPIError(int(data.get("code", resp.status_code)), str(data.get("msg", resp.text)))
                return data
            except BinanceAPIError:
                raise
            except Exception as exc:
                last_err = exc
                time.sleep(0.5 * attempt)
        raise RuntimeError(f"币安公开请求 {path} 失败: {last_err}")

    def _signed_request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        timeout_override: Optional[float] = None,
        max_attempts_override: Optional[int] = None,
    ) -> Any:
        if not self.api_key or not self.api_secret:
            raise RuntimeError("实盘签名请求需要配置 BINANCE_API_KEY 与 BINANCE_API_SECRET")
        payload = dict(params or {})
        payload["recvWindow"] = self.recv_window
        payload["timestamp"] = int(time.time() * 1000) + self._time_offset_ms

        query = urllib.parse.urlencode(payload, doseq=True)
        sig = hmac.new(self.api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
        url = f"{self.base_url}{path}?{query}&signature={sig}"

        method_u = method.upper()
        is_write = method_u in ("POST", "PUT", "DELETE")
        tls_to = getattr(self._req_tls, "fast_read_timeout", None)
        tls_att = getattr(self._req_tls, "fast_read_max_attempts", None)
        eff_timeout = timeout_override if timeout_override is not None else tls_to
        eff_attempts = max_attempts_override if max_attempts_override is not None else tls_att
        req_timeout = float(eff_timeout) if (not is_write and eff_timeout) else float(self.timeout_sec)
        max_attempts = 1 if is_write else int(eff_attempts or 3)
        last_err: Optional[Exception] = None
        for attempt in range(1, max_attempts + 1):
            try:
                resp = self.session.request(method_u, url, timeout=req_timeout)
                if resp.status_code in (429, 418):
                    retry_after = float(resp.headers.get("Retry-After", 1.5 * attempt) or (1.5 * attempt))
                    if not is_write and attempt < max_attempts:
                        time.sleep(min(retry_after, 10.0))
                        continue
                    raise BinanceAPIError(resp.status_code, f"触发限频({resp.status_code}): {resp.text[:200]}")
                data = resp.json()
                if resp.status_code >= 400:
                    code = int(data.get("code", resp.status_code))
                    msg = str(data.get("msg", resp.text))
                    if code == -1021 and attempt <= max_attempts:  # Timestamp ahead/behind (safe before order accepted)
                        self.sync_server_time()
                        payload["timestamp"] = int(time.time() * 1000) + self._time_offset_ms
                        query = urllib.parse.urlencode(payload, doseq=True)
                        sig = hmac.new(self.api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
                        url = f"{self.base_url}{path}?{query}&signature={sig}"
                        resp = self.session.request(method_u, url, timeout=self.timeout_sec)
                        data2 = resp.json()
                        if resp.status_code >= 400:
                            raise BinanceAPIError(int(data2.get("code", resp.status_code)), str(data2.get("msg", resp.text)))
                        return data2
                    raise BinanceAPIError(code, msg)
                return data
            except BinanceAPIError:
                raise
            except Exception as exc:
                last_err = exc
                if is_write:
                    raise RuntimeError(f"币安写请求 {method_u} {path} 传输异常(禁止盲目重发): {exc}") from exc
                time.sleep(0.5 * attempt)
        raise RuntimeError(f"币安签名请求 {method_u} {path} 失败: {last_err}")

    def _query_order_by_cid_status(
        self,
        symbol: str,
        client_order_id: str,
        max_retry: int = 3,
        retry_delay: float = 0.6,
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """三态查单：显式区分 FOUND / NOT_FOUND(-2013,-2011) / UNKNOWN(网络或5xx)，防止迟到成交变裸仓。"""
        if not client_order_id:
            return "NOT_FOUND", None
        attempts = max(1, int(max_retry))
        for i in range(attempts):
            try:
                data = self._signed_request(
                    "GET", "/fapi/v1/order", {"symbol": symbol, "origClientOrderId": client_order_id}
                )
                if isinstance(data, dict):
                    return "FOUND", data
                return "UNKNOWN", None
            except BinanceAPIError as e:
                if e.code in (-2013, -2011):  # Order does not exist
                    return "NOT_FOUND", None
                logger.warning("按 clientOrderId 查单异常 (%s %s try=%d/%d): %s", symbol, client_order_id, i + 1, attempts, e)
            except Exception as exc:
                logger.warning("按 clientOrderId 查单失败 (%s %s try=%d/%d): %s", symbol, client_order_id, i + 1, attempts, exc)
            if i + 1 < attempts and retry_delay > 0:
                time.sleep(retry_delay)
        return "UNKNOWN", None

    def _query_order_by_cid(self, symbol: str, client_order_id: str) -> Optional[Dict[str, Any]]:
        """按 origClientOrderId 查询订单真实成交状态，防止 ACK 或超时导致重复下单。"""
        state, data = self._query_order_by_cid_status(symbol, client_order_id, max_retry=1, retry_delay=0.0)
        return data if state == "FOUND" else None

    def _get_symbol_signed_pos_qty_and_entry(self, symbol: str) -> Optional[Tuple[float, float]]:
        """查询单个合约在 /fapi/v2/positionRisk 的实时净持仓与开仓均价（失败返回 None）。"""
        try:
            rows = self._signed_request("GET", "/fapi/v2/positionRisk", {"symbol": symbol})
        except Exception as exc:
            logger.warning("查询 %s positionRisk 对账失败: %s", symbol, exc)
            return None
        if not isinstance(rows, list):
            return None
        for r in rows:
            if isinstance(r, dict) and str(r.get("symbol", "")).upper() == symbol.upper():
                return float(r.get("positionAmt", 0.0) or 0.0), float(r.get("entryPrice", 0.0) or 0.0)
        return 0.0, 0.0

    def get_recent_exit_fill(
        self,
        symbol: str,
        since_ms: int,
        direction: int = 1,
        expected_qty: Optional[float] = None,
    ) -> Optional[Dict]:
        """从币安 /fapi/v1/userTrades 查询最近平仓真实加权成交均价与手续费（P3-2: 传入 expected_qty 时跨多笔平仓单按 VWAP 汇总）。"""
        if not self.api_key or not self.api_secret:
            return None
        try:
            rows = self._signed_request(
                "GET",
                "/fapi/v1/userTrades",
                {"symbol": symbol, "startTime": max(0, int(since_ms)), "limit": 200},
            )
        except Exception as exc:
            logger.warning("查询 %s userTrades 失败: %s", symbol, exc)
            return None
        if not isinstance(rows, list) or not rows:
            return None
        close_side = "SELL" if direction >= 0 else "BUY"
        matched = [
            r for r in rows
            if isinstance(r, dict)
            and str(r.get("side", "")).upper() == close_side
            and abs(float(r.get("qty", 0.0) or 0.0)) > 0
        ]
        if not matched:
            return None
        matched.sort(key=lambda r: int(r.get("time", 0) or 0))
        if expected_qty is not None and expected_qty > 0:
            has_rpnl = any("realizedPnl" in r for r in matched)
            if has_rpnl:
                rpnl_rows = [r for r in matched if abs(float(r.get("realizedPnl", 0.0) or 0.0)) > 1e-12]
                if rpnl_rows:
                    matched = rpnl_rows
            order_groups: List[List[Dict]] = []
            oid_index: Dict[str, int] = {}
            for r in matched:
                oid_k = str(r.get("orderId") if r.get("orderId") is not None else f"t:{r.get('time', 0)}")
                if oid_k not in oid_index:
                    oid_index[oid_k] = len(order_groups)
                    order_groups.append([])
                order_groups[oid_index[oid_k]].append(r)
            selected: List[Dict] = []
            acc_q = 0.0
            for grp in reversed(order_groups):
                gq = sum(abs(float(x.get("qty", 0.0) or 0.0)) for x in grp)
                if not selected:
                    selected.extend(grp)
                    acc_q += gq
                elif acc_q < expected_qty * 0.999 and (acc_q + gq) <= expected_qty * 1.05:
                    selected.extend(grp)
                    acc_q += gq
                else:
                    break
            matched = selected
        else:
            latest_oid = matched[-1].get("orderId")
            if latest_oid is not None and str(latest_oid) != "":
                matched = [r for r in matched if r.get("orderId") == latest_oid]
        tot_q = 0.0
        tot_not = 0.0
        tot_fee = 0.0
        usd_fee_assets = {"USDT", "USDC", "BUSD", "FDUSD"}
        for r in matched:
            q = abs(float(r.get("qty", 0.0) or 0.0))
            px = float(r.get("price", 0.0) or 0.0)
            fee_asset = str(r.get("commissionAsset", "USDT") or "USDT").upper()
            fee = abs(float(r.get("commission", 0.0) or 0.0)) if fee_asset in usd_fee_assets else 0.0
            if q > 0 and px > 0:
                tot_q += q
                tot_not += q * px
                tot_fee += fee
        if tot_q <= 0:
            return None
        return {"avg_price": tot_not / tot_q, "filled_qty": tot_q, "fee_usdt": tot_fee, "is_estimated": False}

    def check_api_restrictions(self) -> Dict:
        """启动前校验币安 API 权限：严禁开启提现权限，并检查 IP 白名单。"""
        if not self.api_key or not self.api_secret:
            return {"checked": False}
        payload = {"recvWindow": self.recv_window, "timestamp": int(time.time() * 1000) + self._time_offset_ms}
        query = urllib.parse.urlencode(payload, doseq=True)
        sig = hmac.new(self.api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
        url = f"https://api.binance.com/sapi/v1/account/apiRestrictions?{query}&signature={sig}"
        resp = self.session.get(url, timeout=self.timeout_sec)
        data = resp.json()
        if resp.status_code >= 400:
            raise BinanceAPIError(int(data.get("code", resp.status_code)), str(data.get("msg", resp.text)))
        if bool(data.get("enableWithdrawals", False)):
            raise SecurityViolation("安全红线：检测到币安 API Key 开启了提现权限 (enableWithdrawals=true)，拒绝启动！")
        return {
            "checked": True,
            "enableWithdrawals": bool(data.get("enableWithdrawals", False)),
            "ipRestrict": bool(data.get("ipRestrict", False)),
            "enableFutures": bool(data.get("enableFutures", False)),
        }

    @staticmethod
    def _cid(prefix: str, symbol: str) -> str:
        return f"SOP_{prefix}_{symbol}_{uuid.uuid4().hex[:8]}"[:36]

    @staticmethod
    def _fmt(val: float, step: float) -> str:
        floored = floor_to_step(val, step)
        s = f"{floored:.10f}".rstrip("0").rstrip(".")
        return s if s else "0"

    # --- 公开行情与合约规格 ---
    def get_contract_specs(self, symbols: Optional[List[str]] = None) -> Dict[str, ContractSpec]:
        info = self._public_get("/fapi/v1/exchangeInfo")
        wanted = set(symbols) if symbols else None
        out: Dict[str, ContractSpec] = {}
        for s in info.get("symbols", []):
            sym = s.get("symbol", "")
            if wanted is not None and sym not in wanted:
                continue
            tick_size = 0.01
            step_size = 0.001
            min_qty = 0.001
            min_notional = 5.0
            for flt in s.get("filters", []):
                ft = flt.get("filterType")
                if ft == "PRICE_FILTER":
                    tick_size = float(flt.get("tickSize", tick_size))
                elif ft == "LOT_SIZE":
                    step_size = float(flt.get("stepSize", step_size))
                    min_qty = float(flt.get("minQty", min_qty))
                elif ft == "MIN_NOTIONAL":
                    min_notional = float(flt.get("notional", min_notional))
            spec = ContractSpec(
                symbol=sym,
                status=str(s.get("status", "")),
                contract_type=str(s.get("contractType", "")),
                tick_size=tick_size,
                step_size=step_size,
                min_qty=min_qty,
                min_notional=min_notional,
                price_precision=int(s.get("pricePrecision", 2)),
                quantity_precision=int(s.get("quantityPrecision", 3)),
            )
            out[sym] = spec
            self._spec_cache[sym] = spec
        return out

    def get_24h_quote_volumes(self) -> Dict[str, float]:
        tickers = self._public_get("/fapi/v1/ticker/24hr")
        return {t["symbol"]: float(t.get("quoteVolume", 0.0)) for t in tickers if "symbol" in t}

    def get_all_book_tickers(self) -> Dict[str, Tuple[float, float]]:
        rows = self._public_get("/fapi/v1/ticker/bookTicker")
        return {
            r["symbol"]: (float(r.get("bidPrice", 0.0)), float(r.get("askPrice", 0.0)))
            for r in rows
            if "symbol" in r
        }

    def get_all_premium_index(self) -> Dict[str, Dict[str, float]]:
        rows = self._public_get("/fapi/v1/premiumIndex")
        return {
            r["symbol"]: {
                "markPrice": float(r.get("markPrice", 0.0)),
                "indexPrice": float(r.get("indexPrice", 0.0)),
                "lastFundingRate": float(r.get("lastFundingRate", 0.0)),
            }
            for r in rows
            if "symbol" in r
        }

    def get_book_ticker(self, symbol: str) -> Tuple[float, float]:
        data = self._public_get("/fapi/v1/ticker/bookTicker", {"symbol": symbol})
        return float(data["bidPrice"]), float(data["askPrice"])

    def get_last_price(self, symbol: str) -> float:
        data = self._public_get("/fapi/v1/ticker/price", {"symbol": symbol})
        return float(data["price"])

    def get_klines(self, symbol: str, interval: str = "4h", limit: int = 500) -> List[Dict[str, Any]]:
        """拉取币安永续 K 线（返回标准化字典列表，含 open_time_ms / close_time_ms / OHLCV）。"""
        raw = self._public_get(
            "/fapi/v1/klines",
            {"symbol": symbol, "interval": interval, "limit": min(1500, max(10, int(limit)))},
        )
        out: List[Dict[str, Any]] = []
        for row in raw:
            out.append(
                {
                    "open_time_ms": int(row[0]),
                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                    "volume": float(row[5]),
                    "close_time_ms": int(row[6]),
                }
            )
        return out

    # --- 账户与持仓 ---
    def get_multi_assets_margin(self) -> Optional[bool]:
        """P2-4: 查询 U 本位永续是否开启联合保证金模式（Multi-Assets Mode，持有 BFUSD/LDUSDT 必需）。"""
        if not self.api_key or not self.api_secret:
            return None
        try:
            data = self._signed_request("GET", "/fapi/v1/multiAssetsMargin")
            if isinstance(data, dict) and "multiAssetsMargin" in data:
                return bool(data["multiAssetsMargin"])
        except Exception as exc:
            logger.debug("查询 multiAssetsMargin 跳过: %s", exc)
        return None

    def get_account_snapshot(self) -> AccountSnapshot:
        acc = self._signed_request("GET", "/fapi/v2/account")
        bfusd_bal = 0.0
        for a in acc.get("assets", []) or []:
            if not isinstance(a, dict):
                continue
            asset_name = str(a.get("asset", "")).upper()
            wb = float(a.get("walletBalance", 0.0) or 0.0)
            if asset_name == "BFUSD":
                bfusd_bal = max(bfusd_bal, wb)
            if acc.get("multiAssetsMargin") is False and asset_name in ("BFUSD", "LDUSDT") and wb > 1.0:
                logger.warning(
                    "⚠️ 检测到永续子账号持有 %.2f %s 但未开启联合保证金模式 (multiAssetsMargin=false)，该部分资产未计入合约保证金！",
                    wb,
                    asset_name,
                )
        self._last_bfusd_balance = bfusd_bal
        positions = acc.get("positions", [])
        total_notional = 0.0
        open_cnt = 0
        for p in positions:
            amt = abs(float(p.get("positionAmt", 0.0)))
            if amt > 0:
                open_cnt += 1
                total_notional += abs(float(p.get("notional", 0.0)))
        return AccountSnapshot(
            total_margin_balance=float(acc.get("totalMarginBalance", 0.0)),
            available_balance=float(acc.get("availableBalance", 0.0)),
            unrealized_pnl=float(acc.get("totalUnrealizedProfit", 0.0)),
            total_notional=total_notional,
            open_positions_count=open_cnt,
        )

    @staticmethod
    def _iter_income_chunks(
        since_ms: Optional[int],
        now_ms: int,
        chunk_days: int = 85,
    ) -> List[Tuple[Optional[int], Optional[int]]]:
        """超过 85 天的 /fapi/v1/income 查询自动按 85 天切片，避免长假停机恢复后触发币安 90 天窗口报错。"""
        if not since_ms or since_ms <= 0:
            return [(None, None)]
        span_ms = chunk_days * 86400 * 1000
        if now_ms - int(since_ms) <= span_ms:
            return [(int(since_ms), None)]
        chunks: List[Tuple[Optional[int], Optional[int]]] = []
        cur = int(since_ms)
        while cur < now_ms:
            nxt = min(now_ms, cur + span_ms)
            chunks.append((cur, nxt))
            cur = nxt + 1
        return chunks

    def _signed_sapi_get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        """向币安主站 SAPI（api.binance.com）发送单次快超时只读签名请求（用于 BFUSD Earn 奖励历史）。"""
        if not self.api_key or not self.api_secret:
            raise RuntimeError("SAPI 只读请求需要配置 BINANCE_API_KEY 与 BINANCE_API_SECRET")
        payload = dict(params or {})
        payload["recvWindow"] = self.recv_window
        payload["timestamp"] = int(time.time() * 1000) + self._time_offset_ms
        query = urllib.parse.urlencode(payload, doseq=True)
        sig = hmac.new(self.api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
        url = f"{self.sapi_base_url}{path}?{query}&signature={sig}"
        resp = self.session.request("GET", url, timeout=min(float(self.timeout_sec), 5.0))
        data = resp.json() if (resp.text and resp.text.strip()) else {}
        if resp.status_code >= 400:
            code = int(data.get("code", resp.status_code)) if isinstance(data, dict) else resp.status_code
            msg = str(data.get("msg", resp.text)) if isinstance(data, dict) else resp.text
            raise BinanceAPIError(code, msg)
        return data

    def _fetch_income_paginated(
        self,
        income_type: str,
        start_time_ms: Optional[int],
        now_ms: int,
        chunk_days: int = 85,
        max_pages_per_chunk: int = 10,
    ) -> List[Dict[str, Any]]:
        """带满 1000 条时间游标推进的 /fapi/v1/income 分片抓取，防长停机或高频记录截断最新流水。"""
        all_rows: List[Dict[str, Any]] = []
        for c_start, c_end in self._iter_income_chunks(start_time_ms, now_ms, chunk_days=chunk_days):
            cur_start = c_start
            for _ in range(max_pages_per_chunk):
                params: Dict[str, Any] = {"incomeType": income_type, "limit": 1000}
                if cur_start is not None:
                    params["startTime"] = cur_start
                if c_end is not None:
                    params["endTime"] = c_end
                rows = self._signed_request("GET", "/fapi/v1/income", params)
                if not isinstance(rows, list) or not rows:
                    break
                valid_rows = [r for r in rows if isinstance(r, dict)]
                all_rows.extend(valid_rows)
                if len(rows) < 1000:
                    break
                max_ts = max((int(r.get("time", 0) or 0) for r in valid_rows), default=0)
                if max_ts <= 0 or (cur_start is not None and max_ts < cur_start):
                    break
                nxt_start = max_ts + 1
                if c_end is not None and nxt_start > c_end:
                    break
                cur_start = nxt_start
        return all_rows

    @staticmethod
    def _iter_explicit_sapi_chunks(since_ms: Optional[int], now_ms: int, chunk_days: int = 28) -> List[Tuple[int, int]]:
        span_ms = max(1, int(chunk_days)) * 86400 * 1000
        start = int(since_ms) if (since_ms and since_ms > 0) else (now_ms - span_ms)
        if start >= now_ms:
            return [(max(0, now_ms - 60_000), now_ms)]
        chunks: List[Tuple[int, int]] = []
        cur = start
        while cur <= now_ms:
            nxt = min(now_ms, cur + span_ms)
            chunks.append((cur, nxt))
            if nxt >= now_ms:
                break
            cur = nxt + 1
        return chunks

    def get_capital_flows(self, start_time_ms: Optional[int] = None) -> List[Dict]:
        """拉取币安 U 本位永续子账号官方划转流水（incomeType=TRANSFER，支持 >85 天分片与 1000 条翻页）。"""
        if not self.api_key or not self.api_secret:
            return []
        now_ms = int(time.time() * 1000) + self._time_offset_ms
        usd_assets = {"USDT", "USDC", "BFUSD", "LDUSDT", "BUSD", "FDUSD"}
        out: List[Dict] = []
        seen_ids: set[str] = set()
        for r in self._fetch_income_paginated("TRANSFER", start_time_ms, now_ms, chunk_days=85):
            asset = str(r.get("asset", "")).upper()
            if asset not in usd_assets:
                continue
            amt = float(r.get("income", 0.0) or 0.0)
            if abs(amt) <= 1e-8:
                continue
            tran_id = str(r.get("tranId") or f"{r.get('time', 0)}:{amt}")
            ext_id = f"FT:{tran_id}"
            if ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)
            out.append(
                {
                    "external_id": ext_id,
                    "ts_ms": int(r.get("time", 0) or 0),
                    "amount_usdt": amt,
                    "asset": asset,
                    "source": "BINANCE_FUTURES_TRANSFER",
                    "note": str(r.get("info") or "永续子账号划转"),
                }
            )
        return out

    def get_funding_income(self, start_time_ms: Optional[int] = None) -> List[Dict]:
        """拉取币安 U 本位永续官方 8H 资金费收支流水（incomeType=FUNDING_FEE，支持 >85 天分片与 1000 条翻页）。"""
        if not self.api_key or not self.api_secret:
            return []
        now_ms = int(time.time() * 1000) + self._time_offset_ms
        out: List[Dict] = []
        seen_ids: set[str] = set()
        for r in self._fetch_income_paginated("FUNDING_FEE", start_time_ms, now_ms, chunk_days=85):
            amt = float(r.get("income", 0.0) or 0.0)
            if abs(amt) <= 1e-10:
                continue
            tran_id = str(r.get("tranId") or f"{r.get('time', 0)}:{r.get('symbol', '')}:{amt}")
            ext_id = f"FF:{tran_id}"
            if ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)
            out.append(
                {
                    "external_id": ext_id,
                    "ts_ms": int(r.get("time", 0) or 0),
                    "symbol": str(r.get("symbol", "")).upper(),
                    "asset": str(r.get("asset", "USDT")).upper(),
                    "amount_usdt": amt,
                }
            )
        return out

    def get_passive_yield_records(
        self,
        start_time_ms: Optional[int] = None,
        force_refresh: bool = False,
    ) -> List[Dict]:
        """拉取 BFUSD 每日生息奖励（FAPI BFUSD_REWARD + SAPI /sapi/v1/bfusd/history/rewardsHistory 双源兜底 + 30 分钟 TTL 节流）。"""
        if not self.api_key or not self.api_secret:
            return []
        since = int(start_time_ms) if (start_time_ms and start_time_ms > 0) else None
        now_mono = time.monotonic()
        if (
            (not force_refresh)
            and self._last_yield_err_ts > 0.0
            and (now_mono - self._last_yield_err_ts) < self._yield_err_backoff_sec
        ):
            raise RuntimeError(f"BFUSD 生息接口负缓存退避中({int(self._yield_err_backoff_sec)}s): {self._last_yield_err_msg}")
        if (
            (not force_refresh)
            and self._last_yield_fetch_ts > 0.0
            and (now_mono - self._last_yield_fetch_ts) < self._yield_cache_ttl_sec
            and (
                (since is None and self._last_yield_since_ms is None)
                or (since is not None and self._last_yield_since_ms is not None and since >= self._last_yield_since_ms)
            )
        ):
            return list(self._cached_yield_rows)

        now_ms = int(time.time() * 1000) + self._time_offset_ms
        usd_assets = {"USDT", "USDC", "BFUSD", "LDUSDT", "BUSD", "FDUSD"}
        out: List[Dict] = []
        seen_ids: set[str] = set()
        seen_fingerprints: set[tuple[str, str, int]] = set()
        fapi_err: Optional[Exception] = None

        prev_timeout = getattr(self._req_tls, "fast_read_timeout", None)
        prev_attempts = getattr(self._req_tls, "fast_read_max_attempts", None)
        self._req_tls.fast_read_timeout = min(float(self.timeout_sec), 5.0)
        self._req_tls.fast_read_max_attempts = 1
        try:
            try:
                fapi_rows = self._fetch_income_paginated("BFUSD_REWARD", since, now_ms, chunk_days=85)
                for r in fapi_rows:
                    asset = str(r.get("asset", "USDT")).upper()
                    if asset not in usd_assets:
                        continue
                    amt = float(r.get("income", 0.0) or 0.0)
                    if abs(amt) <= 1e-10:
                        continue
                    ts_ms = int(r.get("time", 0) or now_ms)
                    tran_id = str(r.get("tranId") or f"{ts_ms}:{asset}:{amt:.8f}")
                    ext_id = f"BFUSD_RWD:{tran_id}"
                    if ext_id in seen_ids:
                        continue
                    seen_ids.add(ext_id)
                    day_key = time.strftime("%Y-%m-%d", time.gmtime(ts_ms / 1000.0))
                    seen_fingerprints.add((day_key, asset, int(round(amt * 10000))))
                    out.append(
                        {
                            "external_id": ext_id,
                            "ts_ms": ts_ms,
                            "amount_usdt": amt,
                            "asset": asset,
                            "source": "BFUSD_REWARD",
                            "note": str(r.get("info") or "BFUSD每日生息奖励"),
                        }
                    )
            except Exception as exc:
                fapi_err = exc

            # 仅当 FAPI 未采集到记录且运行于实盘主网时，尝试官方 Earn SAPI /sapi/v1/bfusd/history/rewardsHistory 兜底
            is_mainnet = "testnet" not in self.base_url.lower() and "demo-" not in self.base_url.lower()
            sapi_err: Optional[Exception] = None
            if (not out) and is_mainnet:
                try:
                    for c_start, c_end in self._iter_explicit_sapi_chunks(since, now_ms, chunk_days=28):
                        for page in range(1, 6):
                            data = self._signed_sapi_get(
                                "/sapi/v1/bfusd/history/rewardsHistory",
                                {"startTime": c_start, "endTime": c_end, "current": page, "size": 100},
                            )
                            rows = data.get("rows", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
                            if not isinstance(rows, list) or not rows:
                                break
                            for r in rows:
                                if not isinstance(r, dict):
                                    continue
                                asset = str(r.get("rewardAsset") or r.get("asset") or "USDT").upper()
                                if asset not in usd_assets:
                                    continue
                                amt = float(r.get("rewardsAmount") or r.get("amount") or r.get("rewards") or 0.0)
                                if abs(amt) <= 1e-10:
                                    continue
                                ts_ms = int(r.get("time", 0) or now_ms)
                                day_key = time.strftime("%Y-%m-%d", time.gmtime(ts_ms / 1000.0))
                                fp = (day_key, asset, int(round(amt * 10000)))
                                ext_id = f"BFUSD_SAPI:{asset}:{ts_ms}:{amt:.8f}"
                                if ext_id in seen_ids or fp in seen_fingerprints:
                                    continue
                                seen_ids.add(ext_id)
                                seen_fingerprints.add(fp)
                                out.append(
                                    {
                                        "external_id": ext_id,
                                        "ts_ms": ts_ms,
                                        "amount_usdt": amt,
                                        "asset": asset,
                                        "source": "BFUSD_REWARD",
                                        "note": "BFUSD每日生息奖励(SAPI)",
                                    }
                                )
                            if len(rows) < 100:
                                break
                except Exception as exc:
                    sapi_err = exc
                    if fapi_err is None:
                        logger.debug("SAPI bfusd/rewardsHistory 兜底读取失败（若未持有 BFUSD 可忽略）: %s", exc)

            if fapi_err is not None and not out:
                raise fapi_err
            if sapi_err is not None and not out and self._last_bfusd_balance > 10.0:
                raise sapi_err
        except Exception as exc:
            self._last_yield_err_ts = time.monotonic()
            self._last_yield_err_msg = str(exc)[:180]
            raise
        finally:
            self._req_tls.fast_read_timeout = prev_timeout
            self._req_tls.fast_read_max_attempts = prev_attempts

        self._last_yield_err_ts = 0.0
        self._last_yield_err_msg = ""
        self._last_yield_fetch_ts = time.monotonic()
        self._last_yield_since_ms = since
        self._cached_yield_rows = list(out)
        return out

    def get_exchange_positions(self) -> Dict[str, Dict]:
        rows = self._signed_request("GET", "/fapi/v2/positionRisk")
        out: Dict[str, Dict] = {}
        for r in rows:
            amt = float(r.get("positionAmt", 0.0))
            if abs(amt) > 0:
                out[r["symbol"]] = {
                    "qty": amt,
                    "entryPrice": float(r.get("entryPrice", 0.0)),
                    "unRealizedProfit": float(r.get("unRealizedProfit", 0.0)),
                    "notional": abs(float(r.get("notional", 0.0))),
                    "markPrice": float(r.get("markPrice", 0.0)),
                }
        return out

    @staticmethod
    def _format_algo_order_id(raw_id: Any) -> str:
        s = str(raw_id or "").strip()
        if not s:
            return ""
        return s if s.startswith("ALGO:") else f"ALGO:{s}"

    def get_open_orders(self, symbol: Optional[str] = None) -> List[Dict]:
        params = {"symbol": symbol} if symbol else {}
        std_rows = self._signed_request("GET", "/fapi/v1/openOrders", params)
        out: List[Dict] = list(std_rows) if isinstance(std_rows, list) else []
        if self.use_algo_conditional:
            algo_raw = self._signed_request("GET", "/fapi/v1/openAlgoOrders", params)
            if isinstance(algo_raw, dict):
                algo_list = algo_raw.get("orders") or algo_raw.get("data") or []
            elif isinstance(algo_raw, list):
                algo_list = algo_raw
            else:
                algo_list = []
            for r in algo_list:
                if not isinstance(r, dict):
                    continue
                norm = dict(r)
                aid = r.get("algoId") if r.get("algoId") is not None else r.get("orderId")
                norm["type"] = str(r.get("orderType") or r.get("type") or "")
                if aid is not None:
                    norm["orderId"] = self._format_algo_order_id(aid)
                norm["stopPrice"] = r.get("triggerPrice") or r.get("stopPrice")
                norm["isAlgo"] = True
                out.append(norm)
        return out

    def ensure_account_settings(self, symbol: str, leverage: int = 5, margin_type: str = "CROSSED") -> None:
        try:
            self._signed_request("POST", "/fapi/v1/positionSide/dual", {"dualSidePosition": "false"})
        except BinanceAPIError as e:
            if e.code != -4059:  # No need to change position side
                raise
        try:
            self._signed_request("POST", "/fapi/v1/marginType", {"symbol": symbol, "marginType": margin_type})
        except BinanceAPIError as e:
            if e.code != -4046:  # No need to change margin type
                raise
        self._signed_request("POST", "/fapi/v1/leverage", {"symbol": symbol, "leverage": leverage})

    # --- 原子保护性开仓 / 改止损 / 平仓（支持多空双向 direction=1/-1）---
    def _find_existing_algo_order_by_cid(self, symbol: str, client_algo_id: str) -> str:
        """重试挂止损前先查 openAlgoOrders，避免超时已挂成功却重复下单。"""
        try:
            algo_raw = self._signed_request("GET", "/fapi/v1/openAlgoOrders", {"symbol": symbol})
            if isinstance(algo_raw, dict):
                algo_list = algo_raw.get("orders") or algo_raw.get("data") or []
            elif isinstance(algo_raw, list):
                algo_list = algo_raw
            else:
                algo_list = []
            for r in algo_list:
                if isinstance(r, dict) and str(r.get("clientAlgoId", "")) == client_algo_id:
                    aid = r.get("algoId") if r.get("algoId") is not None else r.get("orderId")
                    oid = self._format_algo_order_id(aid)
                    if oid:
                        return oid
        except Exception as exc:
            logger.debug("重试查 openAlgoOrders 跳过 (%s %s): %s", symbol, client_algo_id, exc)
        return ""

    def _place_stop_loss_with_retry(
        self,
        symbol: str,
        qty: float,
        stop_price: float,
        spec: ContractSpec,
        working_type: str,
        price_protect: bool,
        max_retry: int = 3,
        direction: int = 1,
    ) -> str:
        close_side = "SELL" if direction >= 0 else "BUY"
        sl_cid = self._cid("SL", symbol)[:32]
        last_err: Optional[Exception] = None
        for attempt in range(1, max_retry + 1):
            try:
                if self.use_algo_conditional:
                    if attempt > 1:
                        existing_oid = self._find_existing_algo_order_by_cid(symbol, sl_cid)
                        if existing_oid:
                            return existing_oid
                    resp = self._signed_request(
                        "POST",
                        "/fapi/v1/algoOrder",
                        {
                            "algoType": "CONDITIONAL",
                            "symbol": symbol,
                            "side": close_side,
                            "type": "STOP_MARKET",
                            "quantity": self._fmt(qty, spec.step_size),
                            "triggerPrice": self._fmt(stop_price, spec.tick_size),
                            "reduceOnly": "true",
                            "workingType": working_type,
                            "priceProtect": "TRUE" if price_protect else "FALSE",
                            "clientAlgoId": sl_cid,
                        },
                    )
                    aid = resp.get("algoId") if isinstance(resp, dict) else None
                    if aid is None and isinstance(resp, dict):
                        aid = resp.get("orderId")
                    oid = self._format_algo_order_id(aid)
                    if not oid:
                        raise RuntimeError(f"币安 Algo 止损单返回缺少 algoId: {resp}")
                    return oid
                if attempt > 1:
                    q_st, q_resp = self._query_order_by_cid_status(symbol, sl_cid, max_retry=1, retry_delay=0.0)
                    if q_st == "FOUND" and q_resp and q_resp.get("orderId"):
                        return str(q_resp["orderId"])
                resp = self._signed_request(
                    "POST",
                    "/fapi/v1/order",
                    {
                        "symbol": symbol,
                        "side": close_side,
                        "type": "STOP_MARKET",
                        "quantity": self._fmt(qty, spec.step_size),
                        "stopPrice": self._fmt(stop_price, spec.tick_size),
                        "reduceOnly": "true",
                        "workingType": working_type,
                        "priceProtect": "TRUE" if price_protect else "FALSE",
                        "newOrderRespType": "RESULT",
                        "newClientOrderId": sl_cid,
                    },
                )
                return str(resp["orderId"])
            except Exception as exc:
                last_err = exc
                logger.error("挂止损单失败(%s 第%d次): %s", symbol, attempt, exc)
                time.sleep(0.3 * attempt)
        raise RuntimeError(f"挂止损单连续{max_retry}次失败: {last_err}")

    def place_take_profit_order(
        self,
        symbol: str,
        engine: str,
        qty: float,
        tp_price: float,
        spec: ContractSpec,
        sl_working_type: str = "CONTRACT_PRICE",
        sl_price_protect: bool = True,
        direction: int = 1,
    ) -> str:
        """单独挂出或补挂 V6/B 止盈单（支持多空双向；V6 条件单走 Algo Order API）。"""
        close_side = "SELL" if direction >= 0 else "BUY"
        if engine == "V6":
            if self.use_algo_conditional:
                tp_params = {
                    "algoType": "CONDITIONAL",
                    "symbol": symbol,
                    "side": close_side,
                    "type": "TAKE_PROFIT_MARKET",
                    "quantity": self._fmt(qty, spec.step_size),
                    "triggerPrice": self._fmt(tp_price, spec.tick_size),
                    "reduceOnly": "true",
                    "workingType": sl_working_type,
                    "priceProtect": "TRUE" if sl_price_protect else "FALSE",
                    "clientAlgoId": self._cid("TPV", symbol)[:32],
                }
                tp_resp = self._signed_request("POST", "/fapi/v1/algoOrder", tp_params)
                aid = tp_resp.get("algoId") if isinstance(tp_resp, dict) else None
                if aid is None and isinstance(tp_resp, dict):
                    aid = tp_resp.get("orderId")
                return self._format_algo_order_id(aid)
            tp_params = {
                "symbol": symbol,
                "side": close_side,
                "type": "TAKE_PROFIT_MARKET",
                "quantity": self._fmt(qty, spec.step_size),
                "stopPrice": self._fmt(tp_price, spec.tick_size),
                "reduceOnly": "true",
                "workingType": sl_working_type,
                "priceProtect": "TRUE" if sl_price_protect else "FALSE",
                "newOrderRespType": "RESULT",
                "newClientOrderId": self._cid("TPV", symbol),
            }
            tp_resp = self._signed_request("POST", "/fapi/v1/order", tp_params)
            return str(tp_resp.get("orderId", ""))
        tp_params = {
            "symbol": symbol,
            "side": close_side,
            "type": "LIMIT",
            "timeInForce": "GTC",
            "quantity": self._fmt(qty, spec.step_size),
            "price": self._fmt(tp_price, spec.tick_size),
            "reduceOnly": "true",
            "newOrderRespType": "RESULT",
            "newClientOrderId": self._cid("TPB", symbol),
        }
        tp_resp = self._signed_request("POST", "/fapi/v1/order", tp_params)
        return str(tp_resp.get("orderId", ""))

    def _cancel_stop_order(self, symbol: str, order_id: str) -> None:
        if not order_id:
            return
        is_algo_prefixed = order_id.startswith("ALGO:")
        if is_algo_prefixed or self.use_algo_conditional:
            raw_id = order_id[5:] if is_algo_prefixed else order_id
            try:
                # 官方文档：DELETE /fapi/v1/algoOrder 仅接受 algoId 或 clientAlgoId，不传 symbol
                self._signed_request("DELETE", "/fapi/v1/algoOrder", {"algoId": raw_id})
                return
            except BinanceAPIError as e:
                msg_l = e.msg.lower()
                if e.code in (-2011, -2013, -4121, -4131) or "not exist" in msg_l or "unknown" in msg_l:
                    if not is_algo_prefixed:
                        try:
                            self._signed_request("DELETE", "/fapi/v1/order", {"symbol": symbol, "orderId": order_id})
                        except BinanceAPIError as e2:
                            if e2.code != -2011:
                                logger.warning("回退撤销旧止损单 %s 异常: %s", order_id, e2)
                    return
                logger.warning("撤销旧 Algo 止损单 %s 异常: %s", order_id, e)
                return
            except Exception as exc:
                logger.warning("撤销旧 Algo 止损单 %s 网络异常(新止损已就位): %s", order_id, exc)
                return
        try:
            self._signed_request("DELETE", "/fapi/v1/order", {"symbol": symbol, "orderId": order_id})
        except BinanceAPIError as e:
            if e.code != -2011:  # Unknown order (already filled/canceled)
                logger.warning("撤销旧止损单 %s 异常: %s", order_id, e)
        except Exception as exc:
            logger.warning("撤销旧止损单 %s 网络异常(新止损已就位): %s", order_id, exc)

    def _emergency_market_flatten(self, symbol: str, qty: float, spec: ContractSpec, direction: int = 1) -> Tuple[bool, str]:
        close_side = "SELL" if direction >= 0 else "BUY"
        last_err: Optional[Exception] = None
        for attempt in range(2):
            try:
                self._signed_request(
                    "POST",
                    "/fapi/v1/order",
                    {
                        "symbol": symbol,
                        "side": close_side,
                        "type": "MARKET",
                        "quantity": self._fmt(qty, spec.step_size),
                        "reduceOnly": "true",
                        "newOrderRespType": "RESULT",
                        "newClientOrderId": self._cid("EMERG", symbol),
                    },
                )
                return True, "OK"
            except Exception as exc:
                last_err = exc
                logger.critical("紧急市价自救平仓失败 %s (attempt=%d/2): %s", symbol, attempt + 1, exc)
                if attempt == 0:
                    time.sleep(0.5)
        return False, str(last_err or "unknown error")

    def open_position_with_protection(
        self,
        symbol: str,
        engine: str,
        qty: float,
        initial_sl: float,
        spec: ContractSpec,
        entry_slippage_pct: float = 0.0015,
        retry_slippage_pct: float = 0.0025,
        pull_tp_r: float = 2.5,
        sl_working_type: str = "CONTRACT_PRICE",
        sl_price_protect: bool = True,
        direction: int = 1,
    ) -> ExecutionResult:
        is_long = direction >= 0
        open_side = "BUY" if is_long else "SELL"
        filled_qty = 0.0
        avg_price = 0.0
        order_id = ""

        for slip in (entry_slippage_pct, retry_slippage_pct):
            bid1, ask1 = self.get_book_ticker(symbol)
            lim_px = ask1 * (1.0 + slip) if is_long else bid1 * (1.0 - slip)
            rem_qty = floor_to_step(qty - filled_qty, spec.step_size)
            if rem_qty < spec.min_qty:
                break
            cid = self._cid("ENT", symbol)
            resp: Dict[str, Any] = {}
            reconciled_break = False
            try:
                resp = self._signed_request(
                    "POST",
                    "/fapi/v1/order",
                    {
                        "symbol": symbol,
                        "side": open_side,
                        "type": "LIMIT",
                        "timeInForce": "IOC",
                        "quantity": self._fmt(rem_qty, spec.step_size),
                        "price": self._fmt(lim_px, spec.tick_size),
                        "newOrderRespType": "RESULT",
                        "newClientOrderId": cid,
                    },
                )
            except Exception as exc:
                logger.warning("开仓下单异常(%s cid=%s)，先三态查单确认是否已成交: %s", symbol, cid, exc)
                q_state, q_resp = self._query_order_by_cid_status(symbol, cid, max_retry=3)
                if q_state == "FOUND" and q_resp:
                    resp = q_resp
                elif q_state == "NOT_FOUND":
                    break
                else:
                    post_pos = self._get_symbol_signed_pos_qty_and_entry(symbol)
                    if post_pos is not None:
                        delta = post_pos[0] if is_long else -post_pos[0]
                        delta_net = floor_to_step(max(0.0, delta - filled_qty), spec.step_size)
                        if delta_net >= spec.min_qty:
                            logger.warning(
                                "查单 UNKNOWN 后通过 positionRisk 差额对账确认迟到成交: %s delta=%.6f",
                                symbol, delta_net,
                            )
                            resp = {
                                "executedQty": str(delta_net),
                                "avgPrice": str(post_pos[1] or lim_px),
                                "orderId": f"RECON:{cid}",
                            }
                            reconciled_break = True
                        else:
                            logger.critical("开仓查单 UNKNOWN 且 positionRisk 无增量(%s cid=%s)，停止追单", symbol, cid)
                            break
                    else:
                        logger.critical("开仓查单与 positionRisk 均不可用(%s cid=%s)，停止追单", symbol, cid)
                        if filled_qty <= 0:
                            return ExecutionResult(
                                success=False,
                                symbol=symbol,
                                action="OPEN_UNKNOWN_BLIND",
                                message="CRITICAL: 开仓请求超时且查单与positionRisk均不可用，请立即人工核查交易所持仓",
                            )
                        break

            exec_q = float(resp.get("executedQty", 0.0) or 0.0)
            st_str = str(resp.get("status", "")).upper()
            if exec_q <= 0.0 and st_str in ("NEW", "PARTIALLY_FILLED", ""):
                q_state2, q_resp2 = self._query_order_by_cid_status(symbol, cid, max_retry=2)
                if q_state2 == "FOUND" and q_resp2:
                    resp = q_resp2
                    exec_q = float(resp.get("executedQty", 0.0) or 0.0)
            exec_px = float(resp.get("avgPrice", 0.0) or 0.0) or lim_px
            if exec_q > 0:
                avg_price = (avg_price * filled_qty + exec_px * exec_q) / (filled_qty + exec_q)
                filled_qty += exec_q
                order_id = str(resp.get("orderId", ""))
            if reconciled_break or filled_qty >= qty * 0.98:
                break

        if filled_qty <= 0:
            return ExecutionResult(
                success=False,
                symbol=symbol,
                action="OPEN",
                message=f"保护性限价{'买单' if is_long else '卖单'}未成交，放弃不追单",
            )

        # 0.5 秒内立即挂币安原生止损单；连续 3 次失败则立刻市价平仓自救！
        try:
            sl_oid = self._place_stop_loss_with_retry(
                symbol, filled_qty, initial_sl, spec, sl_working_type, sl_price_protect, max_retry=3, direction=direction
            )
        except Exception as exc:
            logger.critical("开仓后挂止损3次失败，立即市价平仓自救 %s: %s", symbol, exc)
            flat_ok, flat_msg = self._emergency_market_flatten(symbol, filled_qty, spec, direction=direction)
            if not flat_ok:
                return ExecutionResult(
                    success=False,
                    symbol=symbol,
                    action="OPEN_NAKED_EMERGENCY_FAILED",
                    filled_qty=filled_qty,
                    avg_price=avg_price,
                    order_id=order_id,
                    message=f"CRITICAL: 挂止损失败且紧急市价平仓也失败({flat_msg})，存在裸仓待看门狗接管",
                    emergency_flattened=False,
                )
            return ExecutionResult(
                success=False,
                symbol=symbol,
                action="OPEN_EMERGENCY_FLATTEN",
                filled_qty=filled_qty,
                avg_price=avg_price,
                order_id=order_id,
                message=f"挂止损失败已市价自救平仓: {exc}",
                emergency_flattened=True,
            )

        tp_oid = ""
        tp_warn = ""
        if engine in ("B", "V6"):
            sd = (avg_price - initial_sl) if is_long else (initial_sl - avg_price)
            if sd > 0:
                tp_px = (avg_price + pull_tp_r * sd) if is_long else (avg_price - pull_tp_r * sd)
                try:
                    tp_oid = self.place_take_profit_order(
                        symbol=symbol,
                        engine=engine,
                        qty=filled_qty,
                        tp_price=tp_px,
                        spec=spec,
                        sl_working_type=sl_working_type,
                        sl_price_protect=sl_price_protect,
                        direction=direction,
                    )
                except Exception as exc:
                    logger.error("开仓后挂止盈单失败(%s)，已保留止损并交由看门狗补挂: %s", symbol, exc)
                    tp_warn = f"（止盈挂单失败待看门狗补挂: {exc}）"

        return ExecutionResult(
            success=True,
            symbol=symbol,
            action="OPEN",
            filled_qty=filled_qty,
            avg_price=avg_price,
            order_id=order_id,
            sl_order_id=sl_oid,
            tp_order_id=tp_oid,
            requested_qty=qty,
            is_partial=(filled_qty < qty * 0.98),
            message=f"{'做多' if is_long else '做空'}开仓与原生保护挂单成功{tp_warn}",
        )

    def replace_stop_loss_atomic(
        self,
        symbol: str,
        pos_qty: float,
        old_sl_order_id: str,
        new_sl: float,
        spec: ContractSpec,
        sl_working_type: str = "CONTRACT_PRICE",
        sl_price_protect: bool = True,
        direction: int = 1,
    ) -> ExecutionResult:
        is_long = direction >= 0
        # 1) 防 -2021 报错前置检查：若最新价已击穿新止损，直接保护性平仓
        last_px = self.get_last_price(symbol)
        breached = (last_px <= new_sl * 1.001) if is_long else (last_px >= new_sl * 0.999)
        if breached:
            res = (
                self.close_position_protective(symbol, pos_qty, spec)
                if is_long
                else self.close_position_protective(symbol, pos_qty, spec, direction=direction)
            )
            res.action = "TRAIL_BREACHED_CLOSE"
            res.message = f"最新价({last_px:.4f})已击穿新止损({new_sl:.4f})，已直接保护性平仓"
            return res

        # 2) 严格先挂新止损单成功，再撤旧止损单
        new_sl_oid = self._place_stop_loss_with_retry(
            symbol, pos_qty, new_sl, spec, sl_working_type, sl_price_protect, max_retry=3, direction=direction
        )
        if old_sl_order_id:
            self._cancel_stop_order(symbol, old_sl_order_id)

        return ExecutionResult(
            success=True,
            symbol=symbol,
            action="TRAIL_UPDATE",
            sl_order_id=new_sl_oid,
            message=f"原子移损成功: 新SL={new_sl:.4f} (新单{new_sl_oid}, 已撤旧单{old_sl_order_id})",
        )

    def close_position_protective(
        self,
        symbol: str,
        pos_qty: float,
        spec: ContractSpec,
        exit_slippage_pct: float = 0.0015,
        direction: int = 1,
    ) -> ExecutionResult:
        """先发 reduceOnly 平仓单确认归零，再撤残余 Algo/普通挂单，彻底杜绝先撤单后平仓失败导致的裸奔窗口。"""
        is_long = direction >= 0
        close_side = "SELL" if is_long else "BUY"
        try:
            bid1, ask1 = self.get_book_ticker(symbol)
        except Exception as exc:
            return ExecutionResult(
                success=False,
                symbol=symbol,
                action="CLOSE",
                requested_qty=pos_qty,
                message=f"获取平仓盘口失败(原止损保留): {exc}",
            )
        ref_px = bid1 if is_long else ask1
        lim_px = bid1 * (1.0 - exit_slippage_pct) if is_long else ask1 * (1.0 + exit_slippage_pct)
        cid_cls = self._cid("CLS", symbol)
        resp: Dict[str, Any] = {}
        try:
            resp = self._signed_request(
                "POST",
                "/fapi/v1/order",
                {
                    "symbol": symbol,
                    "side": close_side,
                    "type": "LIMIT",
                    "timeInForce": "IOC",
                    "quantity": self._fmt(pos_qty, spec.step_size),
                    "price": self._fmt(lim_px, spec.tick_size),
                    "reduceOnly": "true",
                    "newOrderRespType": "RESULT",
                    "newClientOrderId": cid_cls,
                },
            )
        except Exception as exc:
            logger.warning("保护性限价平仓异常(%s cid=%s)，查单确认(原止损保留): %s", symbol, cid_cls, exc)
            q_st, q_resp = self._query_order_by_cid_status(symbol, cid_cls, max_retry=2)
            if q_st == "FOUND" and q_resp:
                resp = q_resp

        exec_q = float(resp.get("executedQty", 0.0) or 0.0)
        if resp and exec_q <= 0.0 and str(resp.get("status", "")).upper() in ("NEW", "PARTIALLY_FILLED", ""):
            q_st, q_resp = self._query_order_by_cid_status(symbol, cid_cls, max_retry=2)
            if q_st == "FOUND" and q_resp:
                resp = q_resp
                exec_q = float(resp.get("executedQty", 0.0) or 0.0)
        avg_px = float(resp.get("avgPrice", 0.0) or 0.0) or lim_px

        rem = floor_to_step(pos_qty - exec_q, spec.step_size)
        if rem >= spec.min_qty:
            time.sleep(0.5)
            cid_m = self._cid("CLSM", symbol)
            m_resp: Dict[str, Any] = {}
            try:
                m_resp = self._signed_request(
                    "POST",
                    "/fapi/v1/order",
                    {
                        "symbol": symbol,
                        "side": close_side,
                        "type": "MARKET",
                        "quantity": self._fmt(rem, spec.step_size),
                        "reduceOnly": "true",
                        "newOrderRespType": "RESULT",
                        "newClientOrderId": cid_m,
                    },
                )
            except Exception as exc:
                logger.warning("保护性市价兜底平仓异常(%s cid=%s)，查单确认(原止损保留): %s", symbol, cid_m, exc)
                q_stm, qm = self._query_order_by_cid_status(symbol, cid_m, max_retry=2)
                if q_stm == "FOUND" and qm:
                    m_resp = qm
            if m_resp:
                m_q = float(m_resp.get("executedQty", 0.0) or 0.0)
                if m_q <= 0.0 and str(m_resp.get("status", "")).upper() == "FILLED":
                    m_q = rem
                m_px = float(m_resp.get("avgPrice", 0.0) or 0.0) or ref_px
                if m_q > 0:
                    avg_px = (avg_px * exec_q + m_px * m_q) / max(1e-9, exec_q + m_q)
                    exec_q += m_q

        rem_final = floor_to_step(pos_qty - exec_q, spec.step_size)
        is_fully_closed = exec_q > 0 and rem_final < spec.min_qty
        if is_fully_closed:
            try:
                self.cancel_all_orders(symbol)
            except Exception as exc:
                logger.warning("平仓归零后清理残余挂单异常(%s): %s", symbol, exc)

        return ExecutionResult(
            success=exec_q > 0,
            symbol=symbol,
            action="CLOSE",
            filled_qty=exec_q,
            avg_price=avg_px,
            requested_qty=pos_qty,
            is_partial=(exec_q > 0 and rem_final >= spec.min_qty),
            message="保护性平仓完成" if is_fully_closed else ("部分平仓完成(保留原止损)" if exec_q > 0 else "平仓未成交(原止损保留)"),
        )

    def cancel_all_orders(self, symbol: str) -> None:
        self._signed_request("DELETE", "/fapi/v1/allOpenOrders", {"symbol": symbol})
        if self.use_algo_conditional:
            try:
                self._signed_request("DELETE", "/fapi/v1/algoOpenOrders", {"symbol": symbol})
            except BinanceAPIError as e:
                msg_l = e.msg.lower()
                if e.code not in (-2011, -2013, -4121) and "no open" not in msg_l and "not exist" not in msg_l:
                    raise
