"""币安 U 本位永续合约（fapi.binance.com · 支持 TRADIFI_PERPETUAL 美股永续）生产级适配器。"""

from __future__ import annotations

import hashlib
import hmac
import logging
import math
from decimal import Decimal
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


def _number(value: Any) -> float:
    if type(value) not in (str, float, int):
        raise ValueError("缺失或非法数值类型")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("非有限数值")
    return result


def _symbol(row: Dict) -> str:
    if not isinstance(row, dict) or not isinstance(row.get("symbol"), str) or not row["symbol"].strip():
        raise ValueError("合约标的缺失")
    if row["symbol"] != row["symbol"].strip().upper() or row.get("positionSide", "BOTH") != "BOTH":
        raise ValueError("标的格式错误或非单向仓位")
    return row["symbol"]


def matches_protection(order: Dict, symbol: str, side: str, kind: str, qty: float, price: float) -> bool:
    """仅认领方向、剩余量、有效状态、价格及只减仓属性完全匹配的保护。"""
    if (order.get("symbol") != symbol or order.get("side") != side
            or (order.get("orderType") or order.get("type")) != kind
            or (order.get("algoStatus") or order.get("status")) not in ("NEW", "PARTIALLY_FILLED")
            or not (order.get("reduceOnly") is True or order.get("reduceOnly") == "true")
            or not (order.get("orderId") or order.get("algoId"))):
        return False
    try:
        raw_px = order.get("price") if kind == "LIMIT" else order.get("triggerPrice") or order.get("stopPrice")
        amount = _number(order.get("quantity") if order.get("origQty") in (None, "") else order["origQty"])
        done = _number(0 if order.get("executedQty") in (None, "") else order["executedQty"])
        return (price > 0 and qty > 0 and done >= 0 and _number(raw_px) == price
                and Decimal(str(amount)) - Decimal(str(done)) == Decimal(str(qty)))
    except (ValueError, OverflowError):
        return False


class SecurityViolation(Exception):
    """安全红线违规（如 API Key 开启提现权限），必须立即中止启动。"""


class BinanceAPIError(RuntimeError):
    """币安接口返回业务错误（保留 HTTP 状态码便于区分 5xx 与确定性 4xx 业务拒绝）。"""

    def __init__(self, code: int, msg: str, http_status: Optional[int] = None) -> None:
        self.code = code
        self.msg = msg
        self.http_status = http_status
        super().__init__(f"BinanceAPIError({code}): {msg}")


def _is_definite_4xx_reject(exc: Exception) -> bool:
    return (isinstance(exc, BinanceAPIError) and 400 <= int(exc.http_status or 0) < 500
            and exc.http_status not in (418, 429) and exc.code not in (-1001, -1006, -1007, 418, 429))


class BinanceFuturesAdapter(BrokerAdapter):
    """币安期货 REST API 适配器（纯 requests 实现，零重型第三方封装）。"""

    BASE_URL = "https://fapi.binance.com"
    _ack_poll_delays = (0.0, 0.25, 0.5)
    _intent_poll_delays: Tuple[float, ...] = (0.25, 0.4, 0.6, 1.0)
    _cancel_poll_delays: Tuple[float, ...] = (0.3, 0.6, 1.2, 2.0)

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
        self.last_flow_fetch_had_error = False
        self.intent_db = None
        self.permissions_verified = False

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
            raise RuntimeError("实盘签名请求缺少合约专用凭据")
        payload = dict(params or {})
        if method == "POST" and path == "/fapi/v1/order" and (
            payload.get("timeInForce") == "IOC" or payload.get("type") == "MARKET"
        ):
            if self.intent_db is None or payload.get("newClientOrderId") not in self.intent_db.crypto_intents():
                raise SecurityViolation("拒绝发送未持久化的合约订单")
        payload["recvWindow"] = self.recv_window
        method_u = method.upper()
        is_write = method_u in ("POST", "PUT", "DELETE")
        tls_to = getattr(self._req_tls, "fast_read_timeout", None)
        tls_att = getattr(self._req_tls, "fast_read_max_attempts", None)
        eff_timeout = timeout_override if timeout_override is not None else tls_to
        eff_attempts = max_attempts_override if max_attempts_override is not None else tls_att
        req_timeout = float(eff_timeout) if (not is_write and eff_timeout) else float(self.timeout_sec)
        max_attempts = 1 if is_write else int(eff_attempts or 3)
        last_err: Optional[Exception] = None
        synced = False
        attempt = 0
        while attempt < max_attempts:
            attempt += 1
            payload["timestamp"] = int(time.time() * 1000) + self._time_offset_ms
            query = urllib.parse.urlencode(payload, doseq=True)
            sig = hmac.new(self.api_secret.encode(), query.encode(), hashlib.sha256).hexdigest()
            url = f"{self.base_url}{path}?{query}&signature={sig}"
            try:
                resp = self.session.request(method_u, url, timeout=req_timeout)
                status = resp.status_code
                if status in (429, 418):
                    if not is_write and attempt < max_attempts:
                        retry_after = float(resp.headers.get("Retry-After") or 1.5 * attempt)
                        time.sleep(min(retry_after, 10.0))
                        continue
                    raise BinanceAPIError(status, f"触发限频({status}): {resp.text[:200]}", http_status=status)
                if status >= 500 and not is_write and attempt < max_attempts:
                    time.sleep(0.5 * attempt)
                    continue
                if status < 400:
                    return resp.json()
                try:
                    data = resp.json()
                except ValueError:
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                try:
                    code = int(data.get("code") or status)
                except (ValueError, TypeError, OverflowError):
                    code = status
                if code == -1021 and status < 500 and not synced:
                    # 仅明确时间戳拒绝允许重新签名一次，复用相同的响应处理。
                    synced = True
                    self.sync_server_time()
                    attempt -= 1
                    continue
                raise BinanceAPIError(code, str(data.get("msg") or resp.text[:200]), http_status=status)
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
                if e.code in (-2013, -2011) and (e.http_status is None or _is_definite_4xx_reject(e)):  # Order does not exist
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
        try:
            if not isinstance(rows, list) or len(rows) != 1 or _symbol(rows[0]) != symbol:
                return None
            qty = _number(rows[0].get("positionAmt"))
            entry = _number(rows[0].get("entryPrice"))
            if qty and entry <= 0:
                return None
            return qty, entry
        except (TypeError, ValueError, OverflowError):
            return None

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
        if not isinstance(data, dict):
            raise ValueError("无法核验 API 权限")
        if data.get("enableWithdrawals") is True:
            raise SecurityViolation("安全红线：检测到币安 API Key 开启提现权限，拒绝启动！")
        if data.get("enableWithdrawals") is not False or data.get("enableFutures") is not True:
            raise ValueError("无法确认禁用提现且已开通合约权限")
        return {"checked": True, "enableWithdrawals": False, "enableFutures": True,
                "ipRestrict": data.get("ipRestrict") is True}

    @staticmethod
    def _cid(prefix: str, symbol: str) -> str:
        return f"SOP_{prefix}_{uuid.uuid4().hex[:22]}"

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
            if isinstance(data, dict) and type(data.get("multiAssetsMargin")) is bool:
                return data["multiAssetsMargin"]
        except Exception as exc:
            logger.debug("查询 multiAssetsMargin 跳过: %s", exc)
        return None

    def get_account_snapshot(self) -> AccountSnapshot:
        acc = self._signed_request("GET", "/fapi/v2/account")
        if not isinstance(acc, dict) or not isinstance(acc.get("assets"), list) or not isinstance(acc.get("positions"), list):
            raise ValueError("合约账户资产或持仓结构异常")
        equity = _number(acc.get("totalMarginBalance"))
        available = _number(acc.get("availableBalance"))
        pnl = _number(acc.get("totalUnrealizedProfit"))
        if "multiAssetsMargin" in acc and type(acc["multiAssetsMargin"]) is not bool:
            raise ValueError("multiAssetsMargin 必须为 JSON 布尔值")
        balances = {}
        for row in acc["assets"]:
            if not isinstance(row, dict) or not isinstance(row.get("asset"), str) or not row["asset"].strip():
                raise ValueError("资产字段缺失")
            name = row["asset"].upper()
            if name in balances or name.strip() != name:
                raise ValueError("重复或非法资产")
            balances[name] = _number(row.get("walletBalance"))
        self._last_bfusd_balance = balances.get("BFUSD", 0.0)
        collateral = any(balances.get(asset, 0) > 0 for asset in ("BFUSD", "LDUSDT"))
        multi = acc.get("multiAssetsMargin")
        if collateral and multi is None:
            multi = self.get_multi_assets_margin()
        unsafe = collateral and (multi is not True or available <= 0)
        if unsafe:
            logger.warning("生息抵押不可用，multiAssetsMargin=%s，可用余额=%s", str(multi).lower(), available)
        notionals = []
        seen = set()
        for row in acc["positions"]:
            sym = _symbol(row)
            if sym in seen:
                raise ValueError("重复账户仓位")
            seen.add(sym)
            qty = _number(row.get("positionAmt"))
            notional = abs(_number(row.get("notional")))
            if qty:
                if not notional:
                    raise ValueError("非零持仓名义金额缺失")
                notionals.append(notional)
        return AccountSnapshot(equity, available, pnl, _number(sum(notionals)), len(notionals),
                               earn_degraded=unsafe and equity > 0)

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
        while cur <= now_ms:
            nxt = min(now_ms, cur + span_ms)
            chunks.append((cur, nxt))
            cur = nxt + 1
        return chunks

    def _signed_sapi_get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        """向币安主站 SAPI（api.binance.com）发送单次快超时只读签名请求（用于 BFUSD Earn 奖励历史）。"""
        if not self.api_key or not self.api_secret:
            raise RuntimeError("SAPI 只读请求缺少合约专用凭据")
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
                if not isinstance(rows, list) or len(rows) > 1000:
                    raise ValueError("流水页结构异常")
                times = []
                for row in rows:
                    if not isinstance(row, dict):
                        raise ValueError("流水元素类型错误")
                    asset = row.get("asset")
                    if not isinstance(asset, str) or not asset.strip() or asset.strip() != asset:
                        raise ValueError("流水资产缺失或非法")
                    ts = row.get("time")
                    if (type(ts) is not int or ts <= 0 or ts > now_ms or (c_end and ts > c_end)
                            or (cur_start != c_start and ts < cur_start)):
                        raise ValueError("流水时间戳非法")
                    if row.get("incomeType", income_type) != income_type:
                        raise ValueError("流水类型错误")
                    _number(row.get("income"))
                    times.append(ts)
                all_rows.extend(rows)
                if len(rows) < 1000:
                    break
                if times != sorted(times) or times[0] == times[-1] or (cur_start and times[-1] <= cur_start):
                    raise ValueError("流水满页游标无法可靠推进")
                # 划转页重读末毫秒，防止跨页同毫秒成交漏记。由 tranId 去重。
                cur_start = times[-1] if income_type == "TRANSFER" else times[-1] + 1
                if c_end is not None and cur_start > c_end:
                    raise ValueError("流水越过分片边界")
            else:
                raise ValueError("满页达到翻页上限，流水可能截断")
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
        self.last_flow_fetch_had_error = False
        try:
            if not self.api_key or not self.api_secret:
                raise ValueError("缺少合约凭据")
            return self._validated_transfers(start_time_ms)
        except Exception as exc:
            self.last_flow_fetch_had_error = True
            logger.error("划转流水不完整，整批降级: %s", exc)
            return []

    def _validated_transfers(self, start_time_ms: Optional[int]) -> List[Dict]:
        now_ms = int(time.time() * 1000) + self._time_offset_ms
        usd_assets = {"USDT", "USDC", "BFUSD", "LDUSDT", "BUSD", "FDUSD"}
        out: List[Dict] = []
        seen_ids = {}
        for r in self._fetch_income_paginated("TRANSFER", start_time_ms, now_ms, chunk_days=85):
            asset = str(r.get("asset", "")).upper()
            if asset not in usd_assets:
                raise ValueError("不支持的划转资产")
            amt = _number(r["income"])
            if not amt:
                raise ValueError("零额划转")
            tran_id = r.get("tranId")
            if type(tran_id) not in (str, int) or not str(tran_id).strip():
                raise ValueError("划转缺少唯一流水号")
            ext_id = f"FT:{tran_id}"
            identity = (r["time"], asset, amt)
            if ext_id in seen_ids:
                if identity != seen_ids[ext_id]:
                    raise ValueError("划转编号冲突")
                continue
            seen_ids[ext_id] = identity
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
        if not isinstance(rows, list) or not rows:
            raise ValueError("positionRisk 缺少单向持仓明细")
        out = {}
        seen = set()
        for r in rows:
            sym = _symbol(r)
            if sym in seen:
                raise ValueError("重复合约持仓")
            seen.add(sym)
            amt = _number(r.get("positionAmt"))
            entry = _number(r.get("entryPrice"))
            pnl = _number(r.get("unRealizedProfit"))
            notional = abs(_number(r.get("notional")))
            mark = _number(r.get("markPrice"))
            if amt:
                if min(entry, mark, notional) <= 0:
                    raise ValueError("持仓价格或名义金额异常")
                out[sym] = {"qty": amt, "entryPrice": entry, "unRealizedProfit": pnl,
                            "notional": notional, "markPrice": mark}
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
        if not isinstance(std_rows, list):
            raise ValueError("普通挂单结构异常")
        out = list(std_rows)
        for row in out:
            _symbol(row)
            if not row.get("orderId"):
                raise ValueError("普通挂单缺少编号")
        # 即使已切回普通止损，也必须枚举此前遗留的 Algo 单。
        algo_list = self._signed_request("GET", "/fapi/v1/openAlgoOrders", params)
        if isinstance(algo_list, dict):
            algo_list = algo_list.get("orders", algo_list.get("data"))
        if not isinstance(algo_list, list):
            raise ValueError("Algo 挂单结构异常")
        for r in algo_list:
            _symbol(r)
            norm = dict(r)
            aid = r.get("algoId", r.get("orderId"))
            if not aid:
                raise ValueError("Algo 挂单缺少编号")
            norm["type"] = r.get("orderType") or r.get("type")
            norm["orderId"] = self._format_algo_order_id(aid)
            norm["status"] = r.get("algoStatus") or r.get("status")
            norm["stopPrice"] = r.get("triggerPrice") or r.get("stopPrice")
            norm["isAlgo"] = True
            out.append(norm)
        return out

    def get_dual_side_position(self) -> bool:
        """查询 U 本位永续持仓模式（True 为双向持仓，False 为单向持仓）。"""
        data = self._signed_request("GET", "/fapi/v1/positionSide/dual")
        if not isinstance(data, dict) or type(data.get("dualSidePosition")) is not bool:
            raise ValueError("持仓模式响应异常")
        return data["dualSidePosition"]

    def ensure_account_settings(self, symbol: str, leverage: int = 5, margin_type: str = "CROSSED") -> None:
        if self.get_dual_side_position():
            try:
                self._signed_request("POST", "/fapi/v1/positionSide/dual", {"dualSidePosition": "false"})
            except BinanceAPIError as e:
                if e.code != -4059:  # No need to change position side
                    raise
        target_margin = str(margin_type or "CROSSED").strip().upper()
        current_margin = current_leverage = None
        try:
            rows = self._signed_request("GET", "/fapi/v2/positionRisk", {"symbol": symbol})
            if isinstance(rows, list) and len(rows) == 1 and rows[0].get("symbol", symbol) == symbol:
                margin = str(rows[0].get("marginType") or "").strip().upper()
                current_margin = "CROSSED" if margin == "CROSS" else margin
                current_leverage = int(str(rows[0].get("leverage")))
        except Exception as exc:
            logger.warning("%s 账户预检不完整，按原流程设置未确认项: %s", symbol, exc)
        if current_margin != target_margin and not (
            target_margin == "CROSSED" and self.get_multi_assets_margin() is True
        ):
            try:
                self._signed_request("POST", "/fapi/v1/marginType", {"symbol": symbol, "marginType": target_margin})
            except BinanceAPIError as e:
                if e.code != -4046 and not (e.code == -4168 and target_margin == "CROSSED"):
                    raise
        if current_leverage != int(leverage):
            self._signed_request("POST", "/fapi/v1/leverage", {"symbol": symbol, "leverage": leverage})

    # --- 原子保护性开仓 / 改止损 / 平仓（支持多空双向 direction=1/-1）---
    def _find_existing_algo_order_by_cid(self, symbol: str, client_algo_id: str,
                                         side: str, qty: float, price: float, kind: str = "STOP_MARKET") -> str:
        raw = self._signed_request("GET", "/fapi/v1/openAlgoOrders", {"symbol": symbol})
        rows = raw.get("orders", raw.get("data")) if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            raise ValueError("Algo 止损查单异常")
        for row in rows:
            if row.get("clientAlgoId") == client_algo_id:
                if not matches_protection(row, symbol, side, kind, qty, price):
                    raise ValueError("同编号 Algo 单保护条件不符")
                return self._format_algo_order_id(row.get("algoId") or row.get("orderId"))
        return ""

    def _verify_protection_ack(self, response: Dict, oid: str, symbol: str, side: str,
                               kind: str, qty: float, price: float) -> str:
        if not oid or oid == "None":
            raise RuntimeError(f"{kind} 缺少订单编号")
        status = response.get("algoStatus") or response.get("status")
        if status is not None and status not in ("NEW", "PARTIALLY_FILLED"):
            raise RuntimeError(f"{kind} 已失效 {status}")
        if self.intent_db is not None and not matches_protection(response, symbol, side, kind, qty, price):
            for wait in self._ack_poll_delays:
                if wait:
                    time.sleep(wait)
                try:
                    orders = self.get_open_orders(symbol)
                except Exception as exc:
                    logger.warning("%s %s 保护单复查异常: %s", symbol, kind, exc)
                    continue
                if any(str(o.get("orderId")) == oid and matches_protection(o, symbol, side, kind, qty, price)
                       for o in orders):
                    return oid
            raise RuntimeError(f"{kind} 挂单属性未确认")
        return oid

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
        qty_norm = floor_to_step(qty, spec.step_size)
        close_side = "SELL" if direction >= 0 else "BUY"
        sl_cid = self._cid("SL", symbol)[:32]
        last_err: Optional[Exception] = None
        for attempt in range(1, max_retry + 1):
            try:
                if self.use_algo_conditional:
                    if attempt > 1:
                        existing_oid = self._find_existing_algo_order_by_cid(
                            symbol, sl_cid, close_side, qty_norm, floor_to_step(stop_price, spec.tick_size)
                        )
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
                            "quantity": self._fmt(qty_norm, spec.step_size),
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
                    return self._verify_protection_ack(
                        resp, oid, symbol, close_side, "STOP_MARKET", qty_norm, floor_to_step(stop_price, spec.tick_size)
                    )
                if attempt > 1:
                    q_st, q_resp = self._query_order_by_cid_status(symbol, sl_cid, max_retry=1, retry_delay=0.0)
                    if q_st == "FOUND" and q_resp:
                        if not matches_protection(q_resp, symbol, close_side, "STOP_MARKET", qty_norm,
                                                  floor_to_step(stop_price, spec.tick_size)):
                            raise ValueError("同编号止损单保护条件不符")
                        return str(q_resp["orderId"])
                resp = self._signed_request(
                    "POST",
                    "/fapi/v1/order",
                    {
                        "symbol": symbol,
                        "side": close_side,
                        "type": "STOP_MARKET",
                        "quantity": self._fmt(qty_norm, spec.step_size),
                        "stopPrice": self._fmt(stop_price, spec.tick_size),
                        "reduceOnly": "true",
                        "workingType": working_type,
                        "priceProtect": "TRUE" if price_protect else "FALSE",
                        "newOrderRespType": "RESULT",
                        "newClientOrderId": sl_cid,
                    },
                )
                return self._verify_protection_ack(
                    resp, str(resp["orderId"]), symbol, close_side, "STOP_MARKET", qty_norm,
                    floor_to_step(stop_price, spec.tick_size)
                )
            except Exception as exc:
                if isinstance(exc, BinanceAPIError) and exc.code == -2021:
                    raise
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
        max_retry: int = 2,
    ) -> str:
        """单独挂出或补挂 V6/B 止盈单（支持多空双向；V6 条件单走 Algo Order API）。"""
        qty_norm = floor_to_step(qty, spec.step_size)
        close_side = "SELL" if direction >= 0 else "BUY"
        if engine == "V6":
            if self.use_algo_conditional:
                tp_params = {
                    "algoType": "CONDITIONAL",
                    "symbol": symbol,
                    "side": close_side,
                    "type": "TAKE_PROFIT_MARKET",
                    "quantity": self._fmt(qty_norm, spec.step_size),
                    "triggerPrice": self._fmt(tp_price, spec.tick_size),
                    "reduceOnly": "true",
                    "workingType": sl_working_type,
                    "priceProtect": "TRUE" if sl_price_protect else "FALSE",
                    "clientAlgoId": self._cid("TPV", symbol)[:32],
                }
                trigger = floor_to_step(tp_price, spec.tick_size)
                attempts = max(1, max_retry)
                for attempt in range(attempts):
                    if attempt:
                        time.sleep(0.3 * attempt)
                        existing = self._find_existing_algo_order_by_cid(
                            symbol, tp_params["clientAlgoId"], close_side, qty_norm, trigger, "TAKE_PROFIT_MARKET"
                        )
                        if existing:
                            return existing
                    try:
                        tp_resp = self._signed_request("POST", "/fapi/v1/algoOrder", tp_params)
                        aid = tp_resp.get("algoId") or tp_resp.get("orderId")
                        return self._verify_protection_ack(
                            tp_resp, self._format_algo_order_id(aid), symbol, close_side, "TAKE_PROFIT_MARKET",
                            qty_norm, trigger
                        )
                    except Exception as exc:
                        if attempt + 1 == attempts or (isinstance(exc, BinanceAPIError) and exc.code == -2021):
                            raise
            tp_params = {
                "symbol": symbol,
                "side": close_side,
                "type": "TAKE_PROFIT_MARKET",
                "quantity": self._fmt(qty_norm, spec.step_size),
                "stopPrice": self._fmt(tp_price, spec.tick_size),
                "reduceOnly": "true",
                "workingType": sl_working_type,
                "priceProtect": "TRUE" if sl_price_protect else "FALSE",
                "newOrderRespType": "RESULT",
                "newClientOrderId": self._cid("TPV", symbol),
            }
            tp_resp = self._signed_request("POST", "/fapi/v1/order", tp_params)
            return self._verify_protection_ack(
                tp_resp, str(tp_resp.get("orderId", "")), symbol, close_side, "TAKE_PROFIT_MARKET",
                qty_norm, floor_to_step(tp_price, spec.tick_size)
            )
        tp_params = {
            "symbol": symbol,
            "side": close_side,
            "type": "LIMIT",
            "timeInForce": "GTC",
            "quantity": self._fmt(qty_norm, spec.step_size),
            "price": self._fmt(tp_price, spec.tick_size),
            "reduceOnly": "true",
            "newOrderRespType": "RESULT",
            "newClientOrderId": self._cid("TPB", symbol),
        }
        tp_resp = self._signed_request("POST", "/fapi/v1/order", tp_params)
        return self._verify_protection_ack(
            tp_resp, str(tp_resp.get("orderId", "")), symbol, close_side, "LIMIT",
            qty_norm, floor_to_step(tp_price, spec.tick_size)
        )

    def _cancel_stop_order(self, symbol: str, order_id: str) -> None:
        if not order_id:
            return
        is_algo_prefixed = order_id.startswith("ALGO:")
        if is_algo_prefixed:
            raw_id = order_id[5:]
            try:
                # 官方文档：DELETE /fapi/v1/algoOrder 仅接受 algoId 或 clientAlgoId，不传 symbol
                self._signed_request("DELETE", "/fapi/v1/algoOrder", {"algoId": raw_id})
                return
            except BinanceAPIError as e:
                msg_l = e.msg.lower()
                if e.code in (-2011, -2013, -4121, -4131) or "not exist" in msg_l or "unknown" in msg_l:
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

    @staticmethod
    def _terminal(row: Any, intent: Dict) -> bool:
        if not isinstance(row, dict) or row.get("status") not in (
            "FILLED", "CANCELED", "EXPIRED", "EXPIRED_IN_MATCH", "REJECTED"
        ):
            return False
        if any(row.get(k, intent[k]) != intent[k] for k in ("clientOrderId", "symbol", "side")):
            return False
        try:
            qty = _number(row.get("executedQty"))
            if qty < 0 or qty > intent["quantity"] or (row["status"] == "FILLED" and not qty):
                return False
            return not qty or _number(row.get("avgPrice")) > 0
        except (ValueError, OverflowError):
            return False

    def query_intent(self, intent: Dict, poll_delays: Tuple[float, ...] = ()) -> Optional[Dict]:
        delays = (0.0,) if not poll_delays else poll_delays
        for wait in delays:
            if wait > 0:
                time.sleep(wait)
            try:
                state, row = self._query_order_by_cid_status(intent["symbol"], intent["clientOrderId"])
                if state == "FOUND" and self._terminal(row, intent):
                    return row
            except Exception as exc:
                logger.warning("委托终态查询失败: %s", exc)
        return None

    def _execute_leg(self, prefix: str, symbol: str, side: str, quantity: str,
                     price: Optional[str] = None, initial_sl: Optional[float] = None) -> Tuple[str, Optional[Dict]]:
        """一次写入，超时/在途只查不重发。NOT_FOUND 也无法排除迟到受理。"""
        cid = self._cid(prefix, symbol)
        reduce = prefix != "ENT"
        intent = {"clientOrderId": cid, "symbol": symbol, "side": side, "quantity": _number(quantity),
                  "reduceOnly": reduce, "initial_sl": initial_sl, "kind": prefix}
        params = {"symbol": symbol, "side": side, "quantity": quantity, "type": "MARKET",
                  "newOrderRespType": "RESULT", "newClientOrderId": cid}
        if price is not None:
            params.update(type="LIMIT", timeInForce="IOC", price=price)
        if reduce:
            params["reduceOnly"] = "true"
        if self.intent_db is not None:
            if not reduce and self.permissions_verified is not True:
                raise SecurityViolation("合约权限未核实，禁止开仓")
            self.intent_db.begin_crypto_intent(intent)
        try:
            row = self._signed_request("POST", "/fapi/v1/order", params)
        except Exception as exc:
            row = None
            if _is_definite_4xx_reject(exc):
                try:
                    state, found = self._query_order_by_cid_status(symbol, cid, max_retry=1)
                except Exception:
                    state, found = "UNKNOWN", None
                if state == "NOT_FOUND":
                    row = {"status": "REJECTED", "executedQty": "0", "avgPrice": "0",
                           "clientOrderId": cid, "symbol": symbol, "side": side,
                           "rejectCode": exc.code, "rejectMsg": exc.msg}
                elif state == "FOUND":
                    row = found
            if row is None:
                logger.warning("委托回报未知 %s %s: %s", symbol, cid, exc)
        if not self._terminal(row, intent):
            row = self.query_intent(intent, poll_delays=self._intent_poll_delays)
        if self.intent_db is not None:
            if row is None:
                self.intent_db.set_paused(True)
            else:
                self.intent_db.finish_crypto_intent(cid)
        return cid, row

    def _emergency_market_flatten(self, symbol: str, qty: float, spec: ContractSpec, direction: int = 1) -> Tuple[bool, str]:
        try:
            cid, row = self._execute_leg("EMERG", symbol, "SELL" if direction >= 0 else "BUY",
                                         self._fmt(qty, spec.step_size))
            remaining = self._get_symbol_signed_pos_qty_and_entry(symbol)
            if (row and row["status"] == "FILLED" and _number(row["executedQty"]) == qty
                    and remaining is not None and remaining[0] == 0):
                try:
                    self.cancel_flat_orders(symbol)
                except Exception as exc:
                    # 撤单失败时记录最新净仓，复查不可覆盖已确认的自救成交。
                    try:
                        latest = self._get_symbol_signed_pos_qty_and_entry(symbol)
                    except Exception:
                        latest = None
                    logger.warning("%s 自救已归零，残单待核对，复查净仓=%s: %s", symbol, latest, exc)
                return True, "OK"
            reason = f"{cid} 成交或归零未确认，带方向余仓={remaining}"
        except Exception as exc:
            reason = str(exc)
        if self.intent_db is not None:
            self.intent_db.set_paused(True)
        logger.critical("紧急市价自救失败 %s: %s", symbol, reason)
        return False, reason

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

        reject = ""
        cid = ""
        for leg, slip in enumerate((entry_slippage_pct, retry_slippage_pct)):
            rem_qty = float(Decimal(str(qty)) - Decimal(str(filled_qty)))
            if rem_qty < spec.min_qty:
                break
            try:
                bid1, ask1 = self.get_book_ticker(symbol)
                lim_px = ask1 * (1.0 + slip) if is_long else bid1 * (1.0 - slip)
                if leg and floor_to_step(rem_qty, spec.step_size) * floor_to_step(lim_px, spec.tick_size) < spec.min_notional:
                    break
                cid, resp = self._execute_leg("ENT", symbol, open_side, self._fmt(rem_qty, spec.step_size),
                                              self._fmt(lim_px, spec.tick_size), initial_sl)
            except Exception:
                if not filled_qty:
                    raise
                logger.exception("二档执行中止，优先保护首档实仓")
                if self.intent_db is not None:
                    self.intent_db.set_paused(True)
                break
            if resp is None:
                net = self._get_symbol_signed_pos_qty_and_entry(symbol)
                sl_oid = ""
                if net and net[0]:
                    actual_dir = 1 if net[0] > 0 else -1
                    filled_qty, avg_price = abs(net[0]), net[1]
                    stop = initial_sl if actual_dir == direction else avg_price * (1 - actual_dir * 0.03)
                    try:
                        sl_oid = self._place_stop_loss_with_retry(
                            symbol, filled_qty, stop, spec, sl_working_type, sl_price_protect, direction=actual_dir
                        )
                    except Exception:
                        logger.exception("待查委托的实仓补损失败")
                return ExecutionResult(False, symbol, "OPEN_UNKNOWN_BLIND", filled_qty=filled_qty,
                                       avg_price=avg_price, sl_order_id=sl_oid, client_order_id=cid,
                                       order_status="UNKNOWN", requested_qty=qty,
                                       message=f"委托 {cid} 待查，已禁止追单，净仓={net} 止损={sl_oid or '待核验'}")
            if resp["status"] == "REJECTED":
                reject = f"委托拒绝 {resp.get('rejectCode', '')} {resp.get('rejectMsg', '')}"
                break
            exec_q = _number(resp["executedQty"])
            if exec_q:
                total = float(Decimal(str(filled_qty)) + Decimal(str(exec_q)))
                avg_price = (avg_price * filled_qty + _number(resp["avgPrice"]) * exec_q) / total
                filled_qty = total
                order_id = str(resp.get("orderId") or cid)

        if filled_qty <= 0:
            return ExecutionResult(
                success=False,
                symbol=symbol,
                action="OPEN",
                order_status="REJECTED" if reject else "",
                client_order_id=cid,
                message=reject or f"保护性限价{'买单' if is_long else '卖单'}未成交，放弃不追单",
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
            order_status=resp["status"],
            client_order_id=cid,
            sl_order_id=sl_oid,
            tp_order_id=tp_oid,
            requested_qty=qty,
            is_partial=filled_qty < qty,
            message=f"{'做多' if is_long else '做空'}开仓与原生保护挂单成功{tp_warn} {reject}".rstrip(),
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
        last_px = None
        if sl_working_type == "MARK_PRICE":
            try:
                mark = _number(self._public_get("/fapi/v1/premiumIndex", {"symbol": symbol})["markPrice"])
                if mark > 0:
                    last_px = mark
            except Exception as exc:
                logger.warning("%s 标记价查询失败，回退最新价: %s", symbol, exc)
        if last_px is None:
            last_px = self.get_last_price(symbol)

        def close_breached(qty: float, reason: str) -> ExecutionResult:
            if self.intent_db and any(i["symbol"] == symbol for i in self.intent_db.crypto_intents().values()):
                raise RuntimeError("在途委托待查，禁止重复击穿平仓")
            res = (self.close_position_protective(symbol, qty, spec) if is_long else
                   self.close_position_protective(symbol, qty, spec, direction=direction))
            res.action = "TRAIL_BREACHED_CLOSE"
            res.message = f"{reason}，{res.message}"
            return res

        breached = (last_px <= new_sl * 1.001) if is_long else (last_px >= new_sl * 0.999)
        if breached:
            return close_breached(pos_qty, f"价格({last_px:.4f})已击穿新止损({new_sl:.4f})")
        try:
            new_sl_oid = self._place_stop_loss_with_retry(
                symbol, pos_qty, new_sl, spec, sl_working_type, sl_price_protect, max_retry=3, direction=direction
            )
        except BinanceAPIError as exc:
            if exc.code != -2021:
                raise
            net = self._get_symbol_signed_pos_qty_and_entry(symbol)
            if net is None or net[0] * direction < 0:
                raise
            if net[0] == 0:
                return ExecutionResult(True, symbol, "TRAIL_ALREADY_FLAT", message="实仓已归零，待核销")
            return close_breached(abs(net[0]), "挂止损时已击穿(-2021)")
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
        lim_px = bid1 * (1.0 - exit_slippage_pct) if is_long else ask1 * (1.0 + exit_slippage_pct)
        filled, cost = 0.0, 0.0
        terminal = False
        cid = ""
        net = None
        for prefix in ("CLS", "CLSM"):
            rem = float(Decimal(str(pos_qty)) - Decimal(str(filled)))
            if rem < spec.min_qty:
                break
            if prefix == "CLSM":
                net = self._get_symbol_signed_pos_qty_and_entry(symbol)
                if net is None or net[0] * direction <= 0:
                    break
                rem = floor_to_step(min(rem, abs(net[0])), spec.step_size)
                if rem < spec.min_qty:
                    break
                net = None
            cid, row = self._execute_leg(prefix, symbol, close_side, self._fmt(rem, spec.step_size),
                                         self._fmt(lim_px, spec.tick_size) if prefix == "CLS" else None)
            terminal = row is not None
            if not terminal:
                break
            if row["status"] == "REJECTED":
                break
            part = _number(row["executedQty"])
            if part:
                cost += part * _number(row["avgPrice"])
                filled = float(Decimal(str(filled)) + Decimal(str(part)))
        if net is None:
            net = self._get_symbol_signed_pos_qty_and_entry(symbol)
        complete = terminal and net is not None and net[0] == 0
        if complete:
            try:
                self.cancel_flat_orders(symbol)
            except Exception as exc:
                logger.error("平仓后挂单清理待查 %s: %s", symbol, exc)
                complete = False
        if not complete and self.intent_db is not None:
            self.intent_db.set_paused(True)
        return ExecutionResult(
            complete, symbol, "CLOSE", filled_qty=filled, avg_price=cost / filled if filled else 0.0,
            order_id=cid, client_order_id=cid, requested_qty=pos_qty, is_partial=not complete,
            order_status="UNKNOWN" if not terminal else row["status"],
            unresolved_qty=abs(net[0]) if net else pos_qty,
            message="保护性平仓完成" if complete else f"平仓待核验，成交={filled}/{pos_qty} 带方向余仓={net}",
        )

    def cancel_all_orders(self, symbol: str) -> None:
        """保留通用 BrokerAdapter 批量撤单接口，绑定加密账本后强制逐单核实。"""
        if self.intent_db is not None:
            self.cancel_flat_orders(symbol)
            return
        self._signed_request("DELETE", "/fapi/v1/allOpenOrders", {"symbol": symbol})
        self._signed_request("DELETE", "/fapi/v1/algoOpenOrders", {"symbol": symbol})

    def cancel_flat_orders(self, symbol: str) -> None:
        net = self._get_symbol_signed_pos_qty_and_entry(symbol)
        if net is None or net[0] != 0:
            raise RuntimeError("净仓未确认归零，保留保护单")
        for order in self.get_open_orders(symbol):
            if order["symbol"] != symbol:
                raise RuntimeError("挂单查询返回其他标的，拒绝跨标的撤单")
            self.cancel_verified(order)
        if self.get_open_orders(symbol):
            raise RuntimeError("仍有未撤挂单")

    def cancel_verified(self, order: Dict) -> None:
        algo = order.get("isAlgo") or str(order["orderId"]).startswith("ALGO:")
        path = "/fapi/v1/algoOrder" if algo else "/fapi/v1/order"
        params = ({"algoId": str(order["orderId"]).removeprefix("ALGO:")} if algo else
                  {"symbol": order["symbol"], "orderId": order["orderId"]})
        field = "algoStatus" if algo else "status"
        id_key = "algoId" if algo else "orderId"
        terminal = {"CANCELED", "CANCELLED", "EXPIRED", "FINISHED", "FILLED", "REJECTED", "EXPIRED_IN_MATCH"}

        def _is_terminal(row: Any) -> bool:
            return (
                isinstance(row, dict)
                and str(row.get(field) or "").upper() in terminal
                and str(row.get(id_key, "")) == str(params[id_key])
                and row.get("symbol", order["symbol"]) == order["symbol"]
            )

        delete_confirmed_or_absent = False
        try:
            result = self._signed_request("DELETE", path, params)
            if (isinstance(result, dict) and str(result.get("code", "")) == "200"
                    and (id_key not in result or str(result.get(id_key, "")) == str(params[id_key]))):
                delete_confirmed_or_absent = True
        except BinanceAPIError as exc:
            result = None
            if exc.code in (-2011, -2013):
                delete_confirmed_or_absent = True
        except Exception:
            result = None

        if _is_terminal(result):
            return

        target_oid = self._format_algo_order_id(params["algoId"]) if algo else str(params["orderId"])
        delays = self._cancel_poll_delays or (0.0,)
        last_exc: Optional[Exception] = None
        for wait in delays:
            if wait > 0:
                time.sleep(wait)
            try:
                result = self._signed_request("GET", path, params)
                last_exc = None
            except BinanceAPIError as exc:
                result = None
                last_exc = exc
                # 币安规定无成交且创建时间 > 3 天的已撤/过期单会被归档清除，GET 会返 -2013；
                # 仅在 DELETE 已明确确认成功/不存在且实时挂单列表中已无该单时放行。
                if exc.code == -2013 and delete_confirmed_or_absent:
                    try:
                        open_orders = self.get_open_orders(order["symbol"])
                        if not any(str(o.get("orderId", "")) in (target_oid, str(order["orderId"])) for o in open_orders):
                            return
                    except Exception as open_exc:
                        last_exc = open_exc
                continue
            except Exception as exc:
                result = None
                last_exc = exc
                continue
            if _is_terminal(result):
                return

        if last_exc is not None and not isinstance(result, dict):
            raise RuntimeError(f"撤单终态未知 {order['orderId']}: {last_exc}") from last_exc
        raise RuntimeError(f"撤单终态未知 {order['orderId']}")
