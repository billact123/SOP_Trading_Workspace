"""币安普通美股现货（/sapi/v1/equity/* · 非代币化 tokenize=false · 0%资金费率）生产级适配器。"""

from __future__ import annotations

import csv
import hashlib
import hmac
import inspect
import logging
import math
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_UP
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

import requests

from bot.core.models import AccountSnapshot, ContractSpec, ExecutionResult, SymbolConfig
from bot.data.calendar_us import is_nyse_rth_now, is_us_equity_23x5_open
from bot.exchange.base import BrokerAdapter
from bot.exchange.binance_futures import BinanceAPIError, SecurityViolation

logger = logging.getLogger(__name__)


_ORDER_GRID = Decimal("0.00000001")


def _common_step(step: Decimal, grid: Decimal) -> Decimal:
    """两个有理步长的最小公倍数，兼容 1.5e-8 等非十进制整倍步长。"""
    if not step.is_finite() or step <= 0:
        raise ValueError(f"无效美股委托步长 {step}")
    n, d = step.as_integer_ratio()
    g, h = grid.as_integer_ratio()
    return grid * (n * h // math.gcd(n * h, g * d))


def _effective_order_step(spec: ContractSpec) -> Decimal:
    return _common_step(Decimal(str(spec.step_size)), _ORDER_GRID)


def _floor_decimal(value: Decimal, step: Decimal) -> Decimal:
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


def _normalize_buy_fill(symbol: str, fq: float, leg_rem: float) -> float:
    """即时与重启对账共用，仅处理本档九位转八位的半步进位。"""
    return float(_normalize_buy_fill_decimal(symbol, Decimal(str(fq)), Decimal(str(leg_rem))))


def _normalize_buy_fill_decimal(symbol: str, fq: Decimal, leg_d: Decimal) -> Decimal:
    if not fq.is_finite() or not leg_d.is_finite() or leg_d <= 0:
        return fq
    over_d = fq - leg_d
    if 0 < over_d <= Decimal("5e-9"):
        logger.warning("%s 买单回报进位，原始成交 %s 股截断为本档委托 %s 股", symbol, fq, leg_d)
        return leg_d
    if over_d > Decimal("5e-9"):
        logger.warning("%s 买单异常超额成交 %s 股，本档委托 %s 股，保留原始回报待核查", symbol, fq, leg_d)
    return fq


def _invalid_terminal_qty(status: str, qty: float, observed: float) -> bool:
    return (status in ("FILLED", "CANCELED", "REJECTED", "EXPIRED")
            and (not math.isfinite(qty) or qty < observed - 1e-8 or (status == "FILLED" and qty <= 1e-8)))


def _parse_binance_ts_ms(val: Any, fallback_ms: int) -> int:
    """解析币安 SAPI 毫秒时间戳或 UTC 日期字符串（例如 '2026-12-09 10:15:30'）。"""
    if val is None or val == "":
        return fallback_ms
    if isinstance(val, (int, float)):
        iv = int(val)
        return iv * 1000 if 0 < iv < 10**11 else iv
    s = str(val).strip()
    if not s:
        return fallback_ms
    if s.isdigit():
        iv = int(s)
        return iv * 1000 if 0 < iv < 10**11 else iv
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S.%f"):
        try:
            dt = datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
            return int(dt.timestamp() * 1000)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except Exception:
        return fallback_ms


def _parse_binance_ts_ms_strict(val: Any) -> Optional[int]:
    """B15: 严格解析币安 SAPI 毫秒时间戳或 UTC 日期字符串（缺失/布尔/非有限/<=0/非法返回 None，绝不静默回退 now_ms）。"""
    if val is None or val == "" or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        fv = float(val)
        if not math.isfinite(fv) or fv <= 0.0:
            return None
        iv = int(fv)
        return iv * 1000 if 0 < iv < 10**11 else iv
    s = str(val).strip()
    if not s:
        return None
    if s.isdigit():
        iv = int(s)
        if iv <= 0:
            return None
        return iv * 1000 if 0 < iv < 10**11 else iv
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S.%f"):
        try:
            dt = datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
            ms = int(dt.timestamp() * 1000)
            return ms if ms > 0 else None
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ms = int(dt.timestamp() * 1000)
        return ms if ms > 0 else None
    except Exception:
        return None


def _parse_strict_int(val: Any) -> Optional[int]:
    """B15: 严格解析整数枚举（拒绝 None、空串、bool、小数与非法字符串）。"""
    if val is None or val == "" or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        if (not math.isfinite(val)) or (not val.is_integer()):
            return None
        return int(val)
    s = str(val).strip()
    if not s:
        return None
    if s.startswith(("+", "-")):
        if len(s) <= 1 or not s[1:].isdigit():
            return None
        return int(s)
    if not s.isdigit():
        return None
    return int(s)


class BinanceEquitySpotAdapter(BrokerAdapter):
    """币安普通美股现货 REST API 适配器（强制 tokenize=false，零杠杆，配合客户端 15 秒止损守护）。"""

    SPOT_BASE_URL = "https://api.binance.com"
    USD_CASH_ASSETS = ("USDC", "USDT", "USD", "FDUSD", "BUSD")
    NON_EQUITY_CRYPTO_ASSETS = frozenset(
        {
            "BNB", "BTC", "ETH", "SOL", "LINK", "SUI", "XRP", "ADA", "DOGE",
            "AVAX", "DOT", "TRX", "LTC", "BCH", "ETC", "NEAR", "APT", "ARB",
            "OP", "BFUSD", "LDUSDT", "WBTC", "WETH",
        }
    )

    def __init__(
        self,
        universe: List[SymbolConfig],
        api_key: str = "",
        api_secret: str = "",
        proxy_url: str = "",
        timeout_sec: int = 20,
        recv_window: int = 5000,
        tokenize: bool = False,
        ohlcv_cache_dir: Optional[str] = None,
        enable_sub_transfer_query: bool = True,
    ) -> None:
        self.universe = universe
        self.api_key = api_key.strip()
        self.api_secret = api_secret.strip()
        self.timeout_sec = timeout_sec
        self.recv_window = recv_window
        self.tokenize = bool(tokenize)
        self.ohlcv_cache_dir = Path(ohlcv_cache_dir) if ohlcv_cache_dir else None
        self.enable_sub_transfer_query = bool(enable_sub_transfer_query)
        self._disclaimer_lock = threading.Lock()
        self._disclaimer_next_ts = 0.0
        self._time_offset_ms = 0
        self._spec_cache: Dict[str, ContractSpec] = {}
        self._known_exchange_equities: Optional[Set[str]] = None
        self._last_quote_cache: Dict[str, float] = {}
        self._tracked_ref_prices: Dict[str, float] = {}
        self.last_flow_fetch_had_error: bool = False
        self.last_snapshot_used_closed_ref: bool = False
        self._last_simple_earn_cash: float = 0.0
        self._last_wallet_cash: Optional[float] = None
        self._earn_drop_confirm_streak: int = 0
        self._last_earn_drop_only_unconserved: bool = False
        self.last_earn_query_degraded: bool = False
        self._earn_product_id_cache: Dict[str, str] = {}
        self._earn_product_info_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        self._req_tls = threading.local()
        self._yield_cache_ttl_sec: float = 1800.0
        self._yield_err_backoff_sec: float = 120.0
        self._last_yield_fetch_ts: float = 0.0
        self._last_yield_since_ms: Optional[int] = None
        self._last_yield_covered_end_ms: int = 0
        self._cached_yield_rows: List[Dict] = []
        self._last_yield_err_ts: float = 0.0
        self._last_yield_err_msg: str = ""

        # 建立内部符号 (NVDAUSDT / BRKBUSDT) <-> 美股现货代码 (NVDA / BRK.B) 双向映射（内置宏观核心 ETF）
        self._to_equity: Dict[str, str] = {"QQQUSDT": "QQQ", "SPYUSDT": "SPY"}
        self._from_equity: Dict[str, str] = {"QQQ": "QQQUSDT", "SPY": "SPYUSDT"}
        for u in universe:
            eq_sym = u.yahoo.strip().upper().replace("-", ".")
            self._to_equity[u.symbol.upper()] = eq_sym
            self._from_equity[eq_sym] = u.symbol.upper()

        self.session = requests.Session()
        if self.api_key:
            self.session.headers.update({"X-MBX-APIKEY": self.api_key})
        if proxy_url:
            self.session.proxies = {"http": proxy_url, "https": proxy_url}

    @property
    def supports_native_stop_loss(self) -> bool:
        return False

    def _register_dynamic_equity(self, eq_ticker: str, internal_sym: Optional[str] = None) -> str:
        """动态注册池外美股标的（如季度换血调出存量股或手工持有的 BOXX/SGOV），防净值抹零误触熔断。"""
        raw = eq_ticker.strip().upper()
        if raw.startswith("EQ_"):
            raw = raw[3:]
        eq_dot = raw.replace("-", ".")
        if internal_sym:
            internal = internal_sym.strip().upper()
        elif eq_dot in self._from_equity:
            internal = self._from_equity[eq_dot]
        elif eq_dot == "BRK.B":
            internal = "BRKBUSDT"
        else:
            internal = eq_dot if eq_dot.endswith("USDT") else f"{eq_dot.replace('.', '')}USDT"
        if eq_dot.endswith("USDT"):
            base = eq_dot[:-4]
            eq_dot = "BRK.B" if base == "BRKB" else base
        self._to_equity[internal] = eq_dot
        self._from_equity[eq_dot] = internal
        return internal

    def register_tracked_positions(self, open_positions: Dict[str, Any]) -> None:
        """同步本地数据库在途 OPEN 持仓映射与入场参考价（保护季度换血调出池的老持仓）。"""
        for sym, pos in (open_positions or {}).items():
            s_up = str(sym or "").strip().upper()
            if not s_up:
                continue
            eq_t = self._equity_ticker(s_up)
            internal = self._register_dynamic_equity(eq_t, internal_sym=s_up)
            entry_px = float(getattr(pos, "entry_price", 0.0) or 0.0)
            if entry_px > 0:
                self._tracked_ref_prices[internal] = entry_px

    def _equity_ticker(self, symbol: str) -> str:
        s = symbol.strip().upper()
        if s in self._to_equity:
            return self._to_equity[s]
        if s.endswith("USDT"):
            base = s[:-4]
            return "BRK.B" if base == "BRKB" else base
        return s.replace("-", ".")

    def _internal_symbol(self, eq_ticker: str) -> Optional[str]:
        t = eq_ticker.strip().upper()
        if t.startswith("EQ_"):
            t = t[3:]
        t_dot = t.replace("-", ".")
        if t_dot in self._from_equity:
            return self._from_equity[t_dot]
        if t in self._from_equity:
            return self._from_equity[t]
        return None

    def _load_known_exchange_equities(self) -> Tuple[Optional[Set[str]], Optional[Exception]]:
        """懒加载一次币安美股现货全量在架股票代码表，用于精准区分裸 ticker 池外美股与 bStocks/现货代币。"""
        if self._known_exchange_equities is not None:
            return self._known_exchange_equities, None
        try:
            raw = self._market_get("/sapi/v1/equity/market/exchangeInfo")
            sym_list: List[Dict[str, Any]] = []
            if isinstance(raw, list):
                sym_list = [x for x in raw if isinstance(x, dict)]
            elif isinstance(raw, dict):
                if isinstance(raw.get("symbols"), list):
                    sym_list = [x for x in raw["symbols"] if isinstance(x, dict)]
                elif isinstance(raw.get("data"), list):
                    sym_list = [x for x in raw["data"] if isinstance(x, dict)]
            eq_set = {str(x.get("symbol", "")).strip().upper() for x in sym_list if x.get("symbol")}
            if eq_set:
                self._known_exchange_equities = eq_set
            return self._known_exchange_equities, None
        except Exception as exc:
            return None, exc

    def _resolve_wallet_equity_symbol(
        self,
        asset: str,
        stock_ticker: str,
        strict_unverified: bool = False,
    ) -> Optional[str]:
        """解析钱包非现金资产对应的内部美股代码（全面覆盖池内股、EQ_ 前缀/stockTicker 池外股及在架裸 ticker 美股）。"""
        a_up = (asset or "").strip().upper()
        st_up = (stock_ticker or "").strip().upper()
        if not a_up or a_up in self.USD_CASH_ASSETS or a_up in self.NON_EQUITY_CRYPTO_ASSETS:
            return None

        known = (self._internal_symbol(st_up) if st_up else None) or self._internal_symbol(a_up)
        if known:
            return known

        # 1) 币安普通美股现货显式标识（stockTicker 字段或 EQ_ 资产前缀），直接动态注册池外美股
        if st_up or a_up.startswith("EQ_"):
            raw_eq = st_up if st_up else a_up[3:]
            if raw_eq:
                return self._register_dynamic_equity(raw_eq)

        # 2) 显式排除代币化 bStocks（例如 NVDAB / AAPLB，其去掉末尾 B 后为已知美股）
        if len(a_up) > 1 and a_up.endswith("B") and self._internal_symbol(a_up[:-1]) is not None:
            return None

        # 3) 对无前缀裸 ticker，核对币安美股现货在架列表 exchangeInfo（识别手工持有的 BOXX/SGOV/ORCL 等）
        eq_set, err = self._load_known_exchange_equities()
        a_dot = a_up.replace("-", ".")
        if eq_set is not None:
            if a_dot in eq_set or a_up in eq_set:
                return self._register_dynamic_equity(a_dot if a_dot in eq_set else a_up)
            if len(a_up) > 1 and a_up.endswith("B") and ((a_up[:-1] in eq_set) or (a_dot[:-1] in eq_set)):
                return None
            return None

        if err is not None and strict_unverified:
            raise RuntimeError(
                f"美股现货无法核验钱包资产 {a_up} 是否为池外持仓(exchangeInfo异常: {err})，中止快照以防误触熔断"
            )
        return None

    def get_closed_market_ref_price(self, symbol: str) -> Optional[float]:
        """P1-ENG-2: 仅在非 23/5 休市/清算窗口使用的只读估值参考价（严禁用于真实下单与实时止损触发）。"""
        sym = symbol.strip().upper()
        cached = self._last_quote_cache.get(sym, 0.0)
        if cached and cached > 0:
            return float(cached)
        if self.ohlcv_cache_dir and self.ohlcv_cache_dir.exists():
            eq_t = self._equity_ticker(sym)
            for cand in (eq_t.replace(".", "-"), eq_t):
                csv_path = self.ohlcv_cache_dir / f"{cand}_1d.csv"
                if not csv_path.exists():
                    continue
                try:
                    last_close = 0.0
                    with open(csv_path, "r", encoding="utf-8") as f:
                        reader = csv.reader(f)
                        next(reader, None)
                        for row in reader:
                            if len(row) >= 6:
                                c_val = float(row[5] or 0.0)
                                if c_val > 0:
                                    last_close = c_val
                    if last_close > 0:
                        return last_close
                except Exception as exc:
                    logger.debug("读取休市参考收盘价缓存 %s 跳过: %s", csv_path, exc)
        tracked = self._tracked_ref_prices.get(sym, 0.0)
        if tracked and tracked > 0:
            return float(tracked)
        return None

    @staticmethod
    def _fmt_qty(val: Union[float, Decimal]) -> str:
        qty = Decimal(str(val)).quantize(_ORDER_GRID, rounding=ROUND_DOWN)
        txt = format(qty, "f").rstrip("0").rstrip(".")
        return txt if txt else "0"

    @staticmethod
    def _fmt_price(val: float) -> str:
        return f"{round(val, 2):.2f}"

    def sync_server_time(self) -> int:
        data = self._market_get("/api/v3/time")
        server_ms = int(data["serverTime"])
        self._time_offset_ms = server_ms - int(time.time() * 1000)
        return self._time_offset_ms

    def _market_get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        url = f"{self.SPOT_BASE_URL}{path}"
        last_err: Optional[Exception] = None
        for attempt in range(1, 4):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout_sec)
                if resp.status_code in (429, 418, 500, 502, 503, 504):
                    time.sleep(0.6 * attempt)
                    continue
                if not resp.text or not resp.text.strip():
                    return {}
                data = resp.json()
                if resp.status_code >= 400:
                    code = int(data.get("code", resp.status_code)) if isinstance(data, dict) else resp.status_code
                    msg = str(data.get("msg", resp.text)) if isinstance(data, dict) else resp.text
                    raise BinanceAPIError(code, msg, http_status=resp.status_code)
                return data
            except BinanceAPIError:
                raise
            except Exception as exc:
                last_err = exc
                time.sleep(0.5 * attempt)
        raise RuntimeError(f"币安美股现货公开请求 {path} 失败: {last_err}")

    def _signed_request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        timeout_override: Optional[float] = None,
        max_attempts_override: Optional[int] = None,
    ) -> Any:
        if not self.api_key or not self.api_secret:
            raise RuntimeError("美股现货实盘签名请求需要配置 BINANCE_API_KEY 与 BINANCE_API_SECRET")
        payload = dict(params or {})
        payload["recvWindow"] = self.recv_window
        payload["timestamp"] = int(time.time() * 1000) + self._time_offset_ms

        query = urllib.parse.urlencode(payload, doseq=True)
        sig = hmac.new(self.api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
        url = f"{self.SPOT_BASE_URL}{path}?{query}&signature={sig}"

        last_err: Optional[Exception] = None
        tls_to = getattr(self._req_tls, "fast_read_timeout", None)
        tls_att = getattr(self._req_tls, "fast_read_max_attempts", None)
        eff_timeout = timeout_override if timeout_override is not None else tls_to
        eff_attempts = max_attempts_override if max_attempts_override is not None else tls_att
        req_timeout = float(eff_timeout) if eff_timeout else float(self.timeout_sec)
        read_only = method.upper() == "GET" or (method.upper() == "POST" and path in (
            "/sapi/v1/asset/get-funding-asset", "/sapi/v3/asset/getUserAsset",
        ))
        max_net_attempts = int(eff_attempts or 3) if read_only else 1
        max_loop = max(1, max_net_attempts) + 1  # 预留 1 次 -1021 校时重试
        for attempt in range(1, max_loop + 1):
            try:
                resp = self.session.request(method, url, timeout=req_timeout)
                if resp.status_code >= 500:
                    if read_only and attempt < max_net_attempts:
                        time.sleep(0.5 * attempt)
                        continue
                    # B04: 5xx 属于不确定结果，绝不能按 -1021 重试（防止 POST 502 + body -1021 双发）
                    try:
                        data_5xx: Any = resp.json() if (resp.text and resp.text.strip()) else {}
                    except Exception:
                        data_5xx = {}
                    code_5xx = int(data_5xx.get("code", resp.status_code)) if isinstance(data_5xx, dict) else resp.status_code
                    msg_5xx = str(data_5xx.get("msg", resp.text[:200])) if isinstance(data_5xx, dict) else resp.text[:200]
                    raise BinanceAPIError(code_5xx, msg_5xx, http_status=resp.status_code)
                if not resp.text or not resp.text.strip():
                    data: Any = {}
                else:
                    try:
                        data = resp.json()
                    except ValueError:
                        if resp.status_code < 400:
                            raise
                        data = {}
                if resp.status_code >= 400:
                    code = int(data.get("code", resp.status_code)) if isinstance(data, dict) else resp.status_code
                    msg = str(data.get("msg", resp.text)) if isinstance(data, dict) else resp.text
                    if code == -1021 and attempt < max_loop:
                        self.sync_server_time()
                        payload["timestamp"] = int(time.time() * 1000) + self._time_offset_ms
                        query = urllib.parse.urlencode(payload, doseq=True)
                        sig = hmac.new(self.api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
                        url = f"{self.SPOT_BASE_URL}{path}?{query}&signature={sig}"
                        continue
                    raise BinanceAPIError(code, msg, http_status=resp.status_code)
                return data
            except BinanceAPIError:
                raise
            except Exception as exc:
                last_err = exc
                if attempt >= max_net_attempts:
                    break
                time.sleep(0.5 * attempt)
        raise RuntimeError(f"币安美股现货签名请求 {method} {path} 失败: {last_err}")

    def get_contract_specs(self, symbols: Optional[List[str]] = None) -> Dict[str, ContractSpec]:
        raw = self._market_get("/sapi/v1/equity/market/exchangeInfo")
        sym_list: List[Dict[str, Any]] = []
        if isinstance(raw, list):
            sym_list = [x for x in raw if isinstance(x, dict)]
        elif isinstance(raw, dict):
            if isinstance(raw.get("symbols"), list):
                sym_list = [x for x in raw["symbols"] if isinstance(x, dict)]
            elif isinstance(raw.get("data"), list):
                sym_list = [x for x in raw["data"] if isinstance(x, dict)]

        def capability(value: Any) -> Optional[bool]:
            return {"true": True, "false": False, "1": True, "0": False}.get(str(value).lower())

        by_eq = {str(x.get("symbol", "")).upper(): x for x in sym_list if x.get("symbol")}
        if by_eq:
            self._known_exchange_equities = set(by_eq.keys())
        target_syms = [s.upper() for s in symbols] if symbols else [u.symbol.upper() for u in self.universe]

        out: Dict[str, ContractSpec] = {}
        for sym in target_syms:
            eq_t = self._equity_ticker(sym)
            info = by_eq.get(eq_t)
            if not info:
                continue
            raw_step = info.get("stepSize")
            step = _common_step(Decimal(str(raw_step)) if raw_step not in (None, "") else _ORDER_GRID, _ORDER_GRID)
            min_qty = max(Decimal(str(info.get("minQty") or step)), step)
            min_notional = float(info.get("minNotional") or 5.0)
            tradability = str(info.get("tradability", "")).upper()
            spec = ContractSpec(
                symbol=sym,
                status="TRADING" if tradability in ("BUY_SELL", "TRADING", "") else tradability,
                contract_type="US_EQUITY_SPOT",
                tick_size=0.01,
                step_size=float(step),
                min_qty=float(min_qty),
                min_notional=min_notional,
                price_precision=2,
                quantity_precision=8,
                fractionable_eh=capability(info.get("fractionableEh")),
                overnight_supported=capability(info.get("overnightSupported")),
            )
            out[sym] = spec
            self._spec_cache[sym] = spec
        return out

    def get_24h_quote_volumes(self) -> Dict[str, float]:
        # 美股现货直连美国持牌券商主盘流动性，此处返回高基准值，由 max_spread_pct 负责盘口点差把关
        return {u.symbol.upper(): 1_000_000_000.0 for u in self.universe}

    def get_book_ticker(self, symbol: str) -> Tuple[float, float]:
        eq_t = self._equity_ticker(symbol)
        data = self._market_get("/sapi/v1/equity/market/quote", {"symbol": eq_t})
        if not isinstance(data, dict) or not data.get("bidPrice") or not data.get("askPrice"):
            raise RuntimeError(f"{symbol}({eq_t}) 美股现货当前休市或无实时报价")
        bid1 = float(data["bidPrice"])
        ask1 = float(data["askPrice"])
        if bid1 <= 0 or ask1 <= 0:
            raise RuntimeError(f"{symbol}({eq_t}) 美股现货报价异常: bid={bid1}, ask={ask1}")
        self._last_quote_cache[symbol.strip().upper()] = (bid1 + ask1) / 2.0
        return bid1, ask1

    def get_last_price(self, symbol: str) -> float:
        bid1, ask1 = self.get_book_ticker(symbol)
        return (bid1 + ask1) / 2.0

    @staticmethod
    def _is_unknown_outcome_api_error(exc: BinanceAPIError) -> bool:
        """B04: 同时依据 HTTP 状态码与币安业务码识别不确定结果（5xx / -1001 / -1006 / -1007）。"""
        http_st = getattr(exc, "http_status", None)
        if http_st is not None and int(http_st) >= 500:
            return True
        if 500 <= int(exc.code) < 600 or int(exc.code) in (-1001, -1006, -1007):
            return True
        return False

    @staticmethod
    def _parse_finite_float(
        val: Any,
        field: str,
        allow_negative: bool = False,
        required: bool = False,
    ) -> float:
        if val is None or val == "":
            if required:
                raise RuntimeError(f"必填数值字段 {field} 缺失或为空: {val!r}")
            return 0.0
        try:
            f = float(val)
        except Exception as exc:
            raise RuntimeError(f"字段 {field} 无法解析为数值: {val!r}") from exc
        if (not math.isfinite(f)) or ((not allow_negative) and f < 0.0):
            raise RuntimeError(f"字段 {field} 非法或非有限数: {val!r}")
        return f

    def _fetch_wallet_rows(self) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        ok_count = 0
        failed_wallets: List[str] = []
        last_err: Optional[Exception] = None
        for wallet_tag, path in (
            ("funding", "/sapi/v1/asset/get-funding-asset"),
            ("spot", "/sapi/v3/asset/getUserAsset"),
        ):
            try:
                data = self._signed_request("POST", path)
                if not isinstance(data, list):
                    raise RuntimeError(f"钱包 {wallet_tag} 返回非列表结构: {data}")
                for x in data:
                    if not isinstance(x, dict):
                        raise RuntimeError(f"钱包 {wallet_tag} 包含非字典行: {x!r}")
                    # B07: 严格校验数值字段有限非负（free 为必填，缺失不可静默按 0 处理）
                    self._parse_finite_float(x.get("free"), f"{wallet_tag}.free", required=True)
                    self._parse_finite_float(x.get("locked", 0.0), f"{wallet_tag}.locked")
                    self._parse_finite_float(x.get("freeze", 0.0), f"{wallet_tag}.freeze")
                    item = dict(x)
                    item["_wallet"] = wallet_tag
                    rows.append(item)
                ok_count += 1
            except Exception as exc:
                last_err = exc
                failed_wallets.append(wallet_tag)
                logger.warning("读取钱包余额 %s 异常: %s", path, exc)
        if ok_count == 0:
            raise RuntimeError(f"美股现货读取钱包余额全部失败，严禁按空仓处理: {last_err}")
        if failed_wallets:
            raise RuntimeError(
                f"美股现货读取钱包余额部分失败({','.join(failed_wallets)})，中止本轮防误判: {last_err}"
            )
        return rows

    def check_api_restrictions(self) -> Dict:
        """启动前严格校验币安 API 权限（B17）：拒绝非严格布尔值，严禁开启提现权限。"""
        if not self.api_key or not self.api_secret:
            return {"checked": False}
        data = self._signed_request("GET", "/sapi/v1/account/apiRestrictions")
        if not isinstance(data, dict) or "enableWithdrawals" not in data:
            raise RuntimeError(f"币安 apiRestrictions 返回结构异常，无法确认权限边界: {data}")
        raw_withdraw = data.get("enableWithdrawals")
        if raw_withdraw is True:
            raise SecurityViolation("安全红线：检测到币安美股现货 API Key 开启了提现权限 (enableWithdrawals=true)，拒绝启动！")
        if raw_withdraw is not False:
            raise RuntimeError(f"币安 apiRestrictions.enableWithdrawals 非严格布尔 False: {raw_withdraw!r}")
        raw_ip = data.get("ipRestrict")
        raw_spot = data.get("enableSpotAndMarginTrading")
        return {
            "checked": True,
            "enableWithdrawals": False,
            "ipRestrict": raw_ip is True,
            "enableSpotAndMarginTrading": raw_spot is True,
        }

    def get_exchange_positions(self) -> Dict[str, Dict]:
        def wallet_decimal(value: Any) -> Decimal:
            return Decimal(0) if value in (None, "") else Decimal(str(value))

        rows = self._fetch_wallet_rows()
        qty_by_sym: Dict[str, Decimal] = {}
        locked_by_sym: Dict[str, Decimal] = {}
        for r in rows:
            asset = str(r.get("asset", "")).upper()
            stock_ticker = str(r.get("stockTicker", "")).upper()
            if not asset or asset in self.USD_CASH_ASSETS or asset in self.NON_EQUITY_CRYPTO_ASSETS:
                continue
            free_d = wallet_decimal(r.get("free"))
            locked_d = wallet_decimal(r.get("locked"))
            freeze_d = wallet_decimal(r.get("freeze"))
            if not (free_d.is_finite() and locked_d.is_finite() and freeze_d.is_finite()):
                continue
            locked_freeze_d = locked_d + freeze_d
            qty_d = free_d + locked_freeze_d
            if qty_d <= 0:
                continue
            internal = self._resolve_wallet_equity_symbol(asset, stock_ticker, strict_unverified=False)
            if not internal:
                continue
            qty_by_sym[internal] = qty_by_sym.get(internal, Decimal(0)) + qty_d
            locked_by_sym[internal] = locked_by_sym.get(internal, Decimal(0)) + locked_freeze_d

        self.last_position_quote_degraded = False
        out: Dict[str, Dict] = {}
        for sym, qty_d in qty_by_sym.items():
            if qty_d <= Decimal("1e-7"):
                continue
            qty = float(qty_d)
            try:
                px = self.get_last_price(sym)
            except Exception as exc:
                px = 0.0
                self.last_position_quote_degraded = True
                logger.warning("获取美股现货持仓最新价失败(%s)，市值估值已降级为0: %s", sym, exc)
            if px > 0 and qty * px < 0.50 and locked_by_sym.get(sym, Decimal(0)) <= Decimal("1e-7"):
                # 真实锁仓仍需参与看门狗对账，即使市值低于残尘门槛。
                continue
            out[sym] = {
                "qty": qty,
                "entryPrice": px,
                "unRealizedProfit": 0.0,
                "notional": qty * px,
                "markPrice": px,
            }
        return out

    def _query_simple_earn_flexible_cash_once(self) -> float:
        """单次完整分页拉取 Simple Earn 活期稳定币总额（含重复页与尾页截断保护，修复 B07/B25）。"""
        earn_total = 0.0
        fetched = 0
        expected_total: Optional[int] = None
        seen_page_sigs: Set[Tuple[Tuple[str, str, str], ...]] = set()
        hit_max_full_page = False
        for page in range(1, 21):
            data = self._signed_request(
                "GET",
                "/sapi/v1/simple-earn/flexible/position",
                {"current": page, "size": 100},
            )
            if isinstance(data, dict):
                if "rows" not in data or not isinstance(data.get("rows"), list):
                    raise RuntimeError(f"Simple Earn 持仓响应结构异常: {data}")
                rows = data["rows"]
                if data.get("total") is not None:
                    expected_total = int(data["total"])
            elif isinstance(data, list):
                rows = data
            else:
                raise RuntimeError(f"Simple Earn 持仓响应非列表/字典: {type(data).__name__}")
            if not rows:
                break
            page_sig: List[Tuple[str, str, str]] = []
            for r in rows:
                if not isinstance(r, dict):
                    raise RuntimeError(f"Simple Earn 持仓包含非字典行: {r!r}")
                asset = str(r.get("asset", "")).upper()
                pid = str(r.get("productId", "")).strip()
                amt_v = self._parse_finite_float(r.get("totalAmount"), "simple_earn.totalAmount", required=True)
                page_sig.append((asset, pid, f"{amt_v:.8f}"))
                if asset in self.USD_CASH_ASSETS:
                    earn_total += amt_v
            sig_t = tuple(page_sig)
            if sig_t in seen_page_sigs:
                raise RuntimeError(f"Simple Earn 活期持仓分页出现重复页(page={page})，拒绝信任截断结果")
            seen_page_sigs.add(sig_t)
            fetched += len(rows)
            if expected_total is not None and fetched >= expected_total:
                break
            if len(rows) < 100:
                break
            if page == 20 and len(rows) >= 100:
                hit_max_full_page = True
        if expected_total is not None and fetched < expected_total:
            raise RuntimeError(f"Simple Earn 活期持仓分页不完整: fetched={fetched} < total={expected_total}")
        if hit_max_full_page and expected_total is None:
            raise RuntimeError("Simple Earn 活期持仓达到 20 页上限且缺少 total 证明完整，标记降级")
        return earn_total

    def sync_trusted_cash_baseline(
        self,
        wallet_cash: Optional[float] = None,
        earn_cash: Optional[float] = None,
    ) -> None:
        """B03/B07: 由账本或结案流程原子对齐适配器可信现金基线，防止在途读污染缓存或结案后永久冻结。"""
        if wallet_cash is not None and (not isinstance(wallet_cash, bool)) and math.isfinite(float(wallet_cash)):
            self._last_wallet_cash = max(0.0, float(wallet_cash))
        if earn_cash is not None and (not isinstance(earn_cash, bool)) and math.isfinite(float(earn_cash)):
            self._last_simple_earn_cash = max(0.0, float(earn_cash))
        self._earn_drop_confirm_streak = 0
        self._last_earn_drop_only_unconserved = False

    def _fetch_simple_earn_flexible_cash_with_status(
        self,
        cur_wallet_cash: Optional[float] = None,
    ) -> Tuple[float, bool]:
        """B07/B25: 线程安全返回 (earn_cash, earn_degraded)；大额突降/累计小跌/意外空列表复核守恒，绝不滑移基线。"""
        self._last_earn_drop_only_unconserved = False
        if not self.api_key or not self.api_secret:
            self.last_earn_query_degraded = False
            return 0.0, False
        try:
            earn_total = self._query_simple_earn_flexible_cash_once()
            prev_earn = self._last_simple_earn_cash
            # B07: 活期余额无钱包对冲时严禁向下滑移 _last_simple_earn_cash；累计降幅 > max(50U, 5%) 立即标 earn_degraded
            if prev_earn > 1.0 and earn_total < prev_earn:
                drop = prev_earn - earn_total
                conserved_in_wallet = (
                    cur_wallet_cash is not None
                    and self._last_wallet_cash is not None
                    and (cur_wallet_cash - self._last_wallet_cash) >= drop * 0.80 - 1.0
                )
                if drop > max(50.0, 0.05 * prev_earn):
                    recheck = self._query_simple_earn_flexible_cash_once()
                    if abs(recheck - earn_total) > max(1.0, 0.01 * prev_earn):
                        logger.warning(
                            "Simple Earn 活期突降二次复核不一致(%.2f vs %.2f, 前值=%.2f)，标记降级保护",
                            earn_total, recheck, prev_earn,
                        )
                        self.last_earn_query_degraded = True
                        self._last_earn_drop_only_unconserved = False
                        return recheck, True
                    if not conserved_in_wallet:
                        self._earn_drop_confirm_streak += 1
                        logger.warning(
                            "Simple Earn 活期余额无钱包对冲下降(%.2f -> %.2f, 累计降幅 %.2f, 连续第 %d 次)，持续标记 earn_degraded 冻结峰值/熔断",
                            prev_earn, earn_total, drop, self._earn_drop_confirm_streak,
                        )
                        self.last_earn_query_degraded = True
                        self._last_earn_drop_only_unconserved = True
                        return earn_total, True
                elif (not conserved_in_wallet) and drop > 1.0:
                    # 累计小跌防绕过：虽未达单次 5% 阈值，但未见钱包对冲，绝不向下移动基准锚点 prev_earn
                    self._earn_drop_confirm_streak = 0
                    self.last_earn_query_degraded = False
                    return earn_total, False
            self._earn_drop_confirm_streak = 0
            self._last_simple_earn_cash = earn_total
            self.last_earn_query_degraded = False
            return earn_total, False
        except Exception as exc:
            self.last_earn_query_degraded = True
            self._last_earn_drop_only_unconserved = False
            if self._last_simple_earn_cash > 1.0:
                raise RuntimeError(
                    f"美股现货读取 Simple Earn 活期余额异常(前值={self._last_simple_earn_cash:.2f}U)，中止快照防误触熔断: {exc}"
                )
            logger.warning("读取 Simple Earn 活期持仓异常（已标记 earn_degraded 冻结峰值/熔断）: %s", exc)
            return 0.0, True

    def _fetch_simple_earn_flexible_cash(self) -> float:
        """向后兼容封装：委托线程安全版本并返回活期稳定币总额。"""
        val, _ = self._fetch_simple_earn_flexible_cash_with_status()
        return val

    def _fetch_funding_only_rows(
        self,
        timeout_override: Optional[float] = None,
        max_attempts_override: Optional[int] = 1,
    ) -> List[Dict[str, Any]]:
        """单钱包快查：仅读取 Funding 资金钱包，避免顺带阻塞在 Spot 接口上。"""
        data = self._signed_request(
            "POST",
            "/sapi/v1/asset/get-funding-asset",
            timeout_override=timeout_override,
            max_attempts_override=max_attempts_override,
        )
        if not isinstance(data, list):
            raise RuntimeError(f"Funding 钱包响应结构异常: {data}")
        return [dict(x, _wallet="funding") for x in data if isinstance(x, dict)]

    def get_funding_asset_free(self, asset: str = "USDC", timeout_override: Optional[float] = None) -> float:
        """读取 Funding 资金钱包中指定稳定币的 free 可用余额（单钱包快查，不等待 Spot）。"""
        target = str(asset or "USDC").strip().upper()
        total = 0.0
        for r in self._fetch_funding_only_rows(timeout_override=timeout_override, max_attempts_override=1):
            if str(r.get("asset", "")).upper() == target:
                total += float(r.get("free", 0.0) or 0.0)
        return total

    def _get_funding_asset_free(self, asset: str = "USDC") -> float:
        """向后兼容别名，委托单钱包快查。"""
        return self.get_funding_asset_free(asset)

    @staticmethod
    def _quantize_money(amount: Union[Decimal, float, str], rounding: str) -> Decimal:
        if isinstance(amount, Decimal):
            if not amount.is_finite():
                raise ValueError(f"金额必须为有限数值，收到 {amount!r}")
            return amount.quantize(Decimal("0.01"), rounding=rounding)
        if isinstance(amount, str):
            try:
                d = Decimal(amount.strip())
            except InvalidOperation as exc:
                raise ValueError(f"无法解析金额: {amount!r}") from exc
            if not d.is_finite():
                raise ValueError(f"金额必须为有限数值，收到 {amount!r}")
            return d.quantize(Decimal("0.01"), rounding=rounding)
        val = float(amount)
        if not math.isfinite(val):
            raise ValueError(f"金额必须为有限数值，收到 {amount!r}")
        try:
            d = Decimal(str(val))
        except InvalidOperation as exc:
            raise ValueError(f"无法解析金额: {amount!r}") from exc
        return d.quantize(Decimal("0.01"), rounding=rounding)

    def get_simple_earn_personal_left_quota(self, product_id: str) -> Decimal:
        """B18: 查询 Simple Earn 活期产品当前个人剩余可申购额度。"""
        pid = str(product_id or "").strip()
        if not pid:
            raise ValueError("查询个人剩余申购额度缺少 product_id")
        data = self._signed_request(
            "GET",
            "/sapi/v1/simple-earn/flexible/personalLeftQuota",
            {"productId": pid},
        )
        if not isinstance(data, dict) or "leftPersonalQuota" not in data:
            raise RuntimeError(f"personalLeftQuota 返回结构异常: {data}")
        try:
            q = Decimal(str(data["leftPersonalQuota"]).strip())
        except InvalidOperation as exc:
            raise RuntimeError(f"personalLeftQuota 数值无效: {data}") from exc
        if (not q.is_finite()) or q < Decimal("0"):
            raise RuntimeError(f"personalLeftQuota 非法或为负: {data}")
        return q

    def get_simple_earn_product_info(
        self,
        asset: str = "USDC",
        product_id: Optional[str] = None,
        force_refresh: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """查询 Simple Earn 活期产品列表并强制核验 asset 与 productId 绑定关系（短 TTL 60s 缓存）。"""
        a = str(asset or "USDC").strip().upper()
        now_m = time.monotonic()
        cached = self._earn_product_info_cache.get(a)
        rows: Optional[List[Dict[str, Any]]] = None
        if (not force_refresh) and cached and (now_m - cached[0]) < 60.0:
            rows = cached[1]
        if rows is None:
            data = self._signed_request(
                "GET",
                "/sapi/v1/simple-earn/flexible/list",
                {"asset": a, "size": 50},
            )
            raw_rows = data.get("rows", []) if isinstance(data, dict) else (data if isinstance(data, list) else None)
            if not isinstance(raw_rows, list):
                raise RuntimeError(f"Simple Earn 产品列表响应异常: {data}")
            rows = [dict(r) for r in raw_rows if isinstance(r, dict)]
            self._earn_product_info_cache[a] = (now_m, rows)

        exp_pid = str(product_id or "").strip()
        if exp_pid:
            for r in rows:
                if str(r.get("productId", "")).strip() == exp_pid:
                    row_asset = str(r.get("asset", "")).strip().upper()
                    if row_asset != a:
                        raise ValueError(
                            f"Simple Earn 产品与资产错配: 期望 asset={a}, 但 productId={exp_pid} 归属 {row_asset}"
                        )
                    self._earn_product_id_cache[a] = exp_pid
                    return r
            raise ValueError(f"Simple Earn 产品列表中未找到匹配资产 {a} 的 productId={exp_pid}")

        for r in rows:
            if str(r.get("asset", "")).strip().upper() != a:
                continue
            if (
                str(r.get("status", "")).upper() == "PURCHASING"
                and (r.get("canPurchase") is True)
                and (r.get("canRedeem") is True)
                and (r.get("isSoldOut") is False)
            ):
                pid = str(r.get("productId", "")).strip()
                if pid:
                    self._earn_product_id_cache[a] = pid
                    return r
        # 退化查找任意同资产产品（如停购但仍可赎回）
        for r in rows:
            if str(r.get("asset", "")).strip().upper() == a and str(r.get("productId", "")).strip():
                return r
        return None

    def _resolve_simple_earn_product_id(
        self,
        asset: str = "USDC",
        explicit_id: Optional[str] = None,
    ) -> Optional[str]:
        """解析并强校验 Simple Earn 活期产品 ID（绝不跳过资产绑定检查）。"""
        info = self.get_simple_earn_product_info(asset=asset, product_id=explicit_id)
        if not info:
            return None
        return str(info.get("productId", "")).strip() or None

    def get_simple_earn_flexible_balance(
        self,
        asset: str = "USDC",
        product_id: Optional[str] = None,
        redeemable_only: bool = False,
        timeout_override: Optional[float] = None,
    ) -> float:
        """完整分页查询同子账号 Simple Earn 活期余额（支持按 productId 过滤与扣除抵押占用）。"""
        if not self.api_key or not self.api_secret:
            return 0.0
        a = str(asset or "USDC").strip().upper()
        exp_pid = str(product_id or "").strip()
        total = 0.0
        fetched = 0
        expected_total: Optional[int] = None
        seen_page_sigs: Set[Tuple[Tuple[str, str, str], ...]] = set()
        hit_max_full_page = False
        for page in range(1, 21):
            params: Dict[str, Any] = {"asset": a, "current": page, "size": 100}
            if exp_pid:
                params["productId"] = exp_pid
            data = self._signed_request(
                "GET",
                "/sapi/v1/simple-earn/flexible/position",
                params,
                timeout_override=timeout_override,
            )
            if isinstance(data, dict):
                if "rows" not in data or not isinstance(data.get("rows"), list):
                    raise RuntimeError(f"Simple Earn 活期持仓响应异常: {data}")
                rows = data["rows"]
                if data.get("total") is not None:
                    expected_total = int(data["total"])
            elif isinstance(data, list):
                rows = data
            else:
                raise RuntimeError(f"Simple Earn 活期持仓响应非列表/字典: {type(data).__name__}")
            if not rows:
                break
            page_sig: List[Tuple[str, str, str]] = []
            for r in rows:
                if not isinstance(r, dict):
                    raise RuntimeError(f"Simple Earn 活期持仓包含非字典行: {r!r}")
                row_asset = str(r.get("asset", "")).upper()
                row_pid = str(r.get("productId", "")).strip()
                tot_amt = self._parse_finite_float(r.get("totalAmount"), "flexible.totalAmount", required=True)
                page_sig.append((row_asset, row_pid, f"{tot_amt:.8f}"))
                if row_asset != a:
                    continue
                if exp_pid and row_pid != exp_pid:
                    continue
                if redeemable_only and (r.get("canRedeem") is not True):
                    continue
                if redeemable_only:
                    coll_amt = self._parse_finite_float(r.get("collateralAmount", 0.0), "flexible.collateralAmount")
                    tot_amt = max(0.0, tot_amt - coll_amt)
                total += tot_amt
            sig_t = tuple(page_sig)
            if sig_t in seen_page_sigs:
                raise RuntimeError(f"Simple Earn 活期持仓分页出现重复页(page={page})")
            seen_page_sigs.add(sig_t)
            fetched += len(rows)
            if expected_total is not None and fetched >= expected_total:
                break
            if len(rows) < 100:
                break
            if page == 20 and len(rows) >= 100:
                hit_max_full_page = True
        if expected_total is not None and fetched < expected_total:
            raise RuntimeError(f"Simple Earn 活期持仓分页不完整: fetched={fetched} < total={expected_total}")
        if hit_max_full_page and expected_total is None:
            raise RuntimeError("Simple Earn 活期持仓达到 20 页上限且无 total 证明完整")
        return total

    def get_simple_earn_op_status(
        self,
        op_type: str,
        biz_id: str,
        asset: str = "USDC",
        product_id: Optional[str] = None,
        start_time_ms: Optional[int] = None,
        timeout_override: Optional[float] = 5.0,
        expected_amount: Optional[Union[Decimal, float]] = None,
        expected_wallet: Optional[str] = None,
        exclude_biz_ids: Optional[Set[str]] = None,
    ) -> Dict[str, Any]:
        """查询 Simple Earn 申购/赎回官方历史终态（B05/B25: 官方 ID 筛选 + 完整分页 + 无号严匹配防误配 + 歧义保护）。"""
        if not self.api_key or not self.api_secret:
            return {"status": "UNKNOWN", "terminal": False}
        op = str(op_type or "").strip().upper()
        bid = str(biz_id or "").strip()
        a = str(asset or "USDC").strip().upper()
        exp_pid = str(product_id or "").strip()
        excl = {str(x).strip() for x in (exclude_biz_ids or set()) if str(x).strip()}
        exp_amt_d: Optional[Decimal] = None
        if expected_amount is not None:
            exp_amt_d = self._quantize_money(expected_amount, ROUND_DOWN)
        exp_w = str(expected_wallet or "").strip().upper()
        allowed_wallets = ("FUND", "FUNDING") if exp_w in ("FUND", "FUNDING") else (exp_w,)

        now_ms = int(time.time() * 1000) + self._time_offset_ms
        since = int(start_time_ms) if (start_time_ms and start_time_ms > 0) else (now_ms - 24 * 3600 * 1000)
        path = (
            "/sapi/v1/simple-earn/flexible/history/subscriptionRecord"
            if op == "SUBSCRIBE"
            else "/sapi/v1/simple-earn/flexible/history/redemptionRecord"
        )
        id_key = "purchaseId" if op == "SUBSCRIBE" else "redeemId"
        wallet_key = "sourceAccount" if op == "SUBSCRIBE" else "destAccount"

        matches: List[Dict[str, Any]] = []
        seen_page_sigs: Set[Tuple[Tuple[str, str, str], ...]] = set()
        fetched = 0
        first_total: Optional[int] = None
        expected_total: Optional[int] = None
        hit_max_full_page = False
        incomplete = False

        def _row_matches_strict(rec: Dict[str, Any]) -> Tuple[bool, str]:
            """B05: 无论是否有官方 ID，统一严校验 asset/productId/amount/wallet/time，杜绝空字段绕过。"""
            r_asset = str(rec.get("asset", "") or "").strip().upper()
            if r_asset != a:
                return False, f"asset_mismatch({r_asset}!={a})"
            r_pid = str(rec.get("productId") or rec.get("projectId") or "").strip()
            if exp_pid and r_pid != exp_pid:
                return False, f"product_mismatch({r_pid}!={exp_pid})"
            if not str(rec.get(id_key, "") or "").strip():
                return False, "missing_biz_id"
            raw_a = rec.get("amount")
            if raw_a is None or str(raw_a).strip() == "":
                return False, "missing_amount"
            try:
                r_amt_d = Decimal(str(raw_a).strip())
            except Exception:
                return False, f"invalid_amount({raw_a!r})"
            if (not r_amt_d.is_finite()) or r_amt_d <= Decimal("0"):
                return False, f"non_positive_amount({raw_a!r})"
            raw_t = rec.get("time")
            if raw_t is None or str(raw_t).strip() == "":
                return False, "missing_time"
            try:
                r_ts = _parse_binance_ts_ms(raw_t, -1)
            except (ValueError, OverflowError):
                return False, "invalid_time"
            if r_ts < 0:
                return False, "invalid_time"
            if exp_w:
                r_w = str(rec.get(wallet_key, "") or "").strip().upper()
                if not r_w:
                    return False, "missing_wallet"
                if r_w not in allowed_wallets:
                    return False, f"wallet_mismatch({r_w!r})"
            if exp_amt_d is not None and abs(r_amt_d - exp_amt_d) > Decimal("0.005"):
                return False, f"amount_mismatch({r_amt_d}!={exp_amt_d})"
            if r_ts < since:
                return False, f"time_before_since({r_ts}<{since})"
            return True, ""

        for page in range(1, 21):
            params: Dict[str, Any] = {
                "asset": a,
                "startTime": since,
                "endTime": now_ms + 60000,
                "current": page,
                "size": 100,
            }
            if exp_pid:
                params["productId"] = exp_pid
            if bid:
                params[id_key] = bid
            data = self._signed_request(
                "GET",
                path,
                params,
                timeout_override=timeout_override,
                max_attempts_override=1,
            )
            if isinstance(data, dict):
                if "rows" not in data or not isinstance(data.get("rows"), list):
                    return {"status": "UNKNOWN", "terminal": False, "ok": False, "raw": data}
                rows = data["rows"]
            elif isinstance(data, list):
                rows = data
            else:
                return {"status": "UNKNOWN", "terminal": False, "ok": False, "raw": data}
            # 首次声明的总数不可被后页覆盖，缺失、非法或漂移均无法证明唯一性。
            if first_total is not None or (isinstance(data, dict) and "total" in data):
                try:
                    page_total = int(str(data.get("total") if isinstance(data, dict) else None))
                except ValueError:
                    incomplete = True
                    break
                if page_total < 0 or (first_total is not None and page_total != first_total):
                    incomplete = True
                    break
                if first_total is None:
                    first_total = expected_total = page_total
            if not rows:
                break

            page_sig: List[Tuple[str, str, str]] = []
            for r in rows:
                if not isinstance(r, dict):
                    incomplete = True
                    continue
                rid = str(r.get(id_key, "") or "").strip()
                r_amt_raw = r.get("amount", "")
                r_st = str(r.get("status", "")).strip().upper()
                page_sig.append((rid, str(r_amt_raw), r_st))

                if bid:
                    if rid != bid:
                        continue
                    ok_fields, bad_reason = _row_matches_strict(r)
                    if not ok_fields:
                        return {
                            "status": "FIELD_MISMATCH",
                            "terminal": False,
                            "ok": False,
                            "biz_id": bid,
                            "reason": bad_reason,
                            "record": r,
                        }
                else:
                    if rid and rid in excl:
                        continue
                    ok_fields, bad_reason = _row_matches_strict(r)
                    if not ok_fields:
                        # 资产和产品先行过滤。候选缺字段时不能把另一条失败记录当作唯一终态。
                        if bad_reason.startswith(("missing_", "invalid_", "non_positive_amount")):
                            incomplete = True
                        continue
                matches.append(r)
                if bid:
                    break

            if bid and matches:
                break
            sig_t = tuple(page_sig)
            if sig_t in seen_page_sigs:
                return {"status": "UNKNOWN", "terminal": False, "ok": False, "reason": "duplicate_page"}
            seen_page_sigs.add(sig_t)
            fetched += len(rows)
            if expected_total is not None and fetched >= expected_total:
                break
            if len(rows) < 100:
                break
            if page == 20 and len(rows) >= 100:
                hit_max_full_page = True

        if expected_total is not None and fetched != expected_total:
            incomplete = True
        if hit_max_full_page and expected_total is None:
            incomplete = True

        if not matches:
            if incomplete:
                return {"status": "UNKNOWN", "terminal": False, "ok": False, "incomplete": True}
            return {"status": "NOT_FOUND", "terminal": False, "ok": False}

        # B25: 无 ID 兜底匹配若历史分页不完整/含畸形行，严禁当作唯一匹配放行
        if (not bid) and incomplete:
            return {"status": "UNKNOWN", "terminal": False, "ok": False, "incomplete": True}

        if (not bid) and len(matches) > 1:
            return {"status": "AMBIGUOUS", "terminal": False, "ok": False, "match_count": len(matches)}

        r = matches[0]
        st = str(r.get("status", "")).strip().upper()
        amt = float(r.get("amount", 0.0) or 0.0)
        found_id = str(r.get(id_key, "") or "").strip()
        if not found_id:
            return {"status": "UNKNOWN", "terminal": False, "ok": False, "reason": "missing_biz_id", "record": r}
        if op == "SUBSCRIBE":
            if st == "SUCCESS":
                return {"status": st, "terminal": True, "ok": True, "amount": amt, "biz_id": found_id, "record": r}
            if st in ("FAILED", "FAIL"):
                return {"status": st, "terminal": True, "ok": False, "amount": amt, "biz_id": found_id, "record": r}
            return {"status": st or "PURCHASING", "terminal": False, "ok": False, "amount": amt, "biz_id": found_id, "record": r}
        if st == "PAID":
            return {"status": st, "terminal": True, "ok": True, "amount": amt, "biz_id": found_id, "record": r}
        if st in ("FAILED", "FAIL"):
            return {"status": st, "terminal": True, "ok": False, "amount": amt, "biz_id": found_id, "record": r}
        return {"status": st or "CREATED", "terminal": False, "ok": False, "amount": amt, "biz_id": found_id, "record": r}

    @staticmethod
    def parse_min_purchase_amount(info: Dict[str, Any]) -> Optional[Decimal]:
        """自动与直接申购共用产品下限，缺失或非法时拒绝申购。"""
        try:
            minimum = Decimal(str(info.get("minPurchaseAmount")))
        except InvalidOperation:
            return None
        return minimum if minimum.is_finite() and minimum > 0 else None

    def subscribe_simple_earn_flexible(
        self,
        amount: Union[Decimal, float, str],
        asset: str = "USDC",
        product_id: Optional[str] = None,
        skip_precheck: bool = False,
        pre_submit_check: Optional[Callable[[], bool]] = None,
    ) -> Dict:
        """从 Funding 资金钱包自动申购 Simple Earn 活期赚币（B04/B06/B11/B18/B24: 新鲜预检、个人额度、sent 语义、5xx/-1006/-1007 未知态）。"""
        if not self.api_key or not self.api_secret:
            return {"success": False, "sent": False, "skipped": True, "reason": "no_credentials"}
        a = str(asset or "USDC").strip().upper()
        amt_d = self._quantize_money(amount, ROUND_DOWN)
        if amt_d < Decimal("0.01"):
            return {"success": False, "sent": False, "skipped": True, "reason": "amount_below_min", "amount": float(amt_d)}
        if skip_precheck:
            pid = str(product_id or "").strip()
            if not pid:
                raise ValueError("skip_precheck=True 时必须提供已校验的 product_id")
        else:
            try:
                info = self.get_simple_earn_product_info(a, product_id=product_id, force_refresh=True)
            except ValueError:
                raise
            except Exception as exc:
                return {"success": False, "sent": False, "unknown_outcome": False, "skipped": True, "reason": f"precheck_error:{exc}"}
            if not info:
                return {"success": False, "sent": False, "skipped": True, "reason": "product_not_found", "asset": a}
            if (
                str(info.get("status", "")).upper() != "PURCHASING"
                or (info.get("canPurchase") is not True)
                or (info.get("isSoldOut") is not False)
                or (info.get("canRedeem") is not True)
            ):
                return {"success": False, "sent": False, "skipped": True, "reason": "product_not_purchasable_or_redeemable", "product": info}
            min_p = self.parse_min_purchase_amount(info)
            if min_p is None:
                return {"success": False, "sent": False, "skipped": True, "reason": "invalid_min_purchase_amount"}
            if amt_d < min_p:
                return {"success": False, "sent": False, "skipped": True, "reason": f"amount_below_product_min({min_p})", "amount": float(amt_d)}
            pid = str(info.get("productId", "")).strip()
            try:
                left_quota = self.get_simple_earn_personal_left_quota(pid)
            except ValueError:
                raise
            except Exception as exc:
                return {"success": False, "sent": False, "unknown_outcome": False, "skipped": True, "reason": f"quota_precheck_error:{exc}"}
            if amt_d > left_quota:
                return {
                    "success": False,
                    "sent": False,
                    "skipped": True,
                    "reason": f"exceeds_personal_left_quota({left_quota})",
                    "amount": float(amt_d),
                    "product_id": pid,
                }
        if pre_submit_check is not None and not pre_submit_check():
            return {"success": False, "sent": False, "unknown_outcome": False, "skipped": True, "reason": "aborted_by_pre_submit_check", "product_id": pid, "asset": a, "amount": float(amt_d)}
        try:
            res = self._signed_request(
                "POST",
                "/sapi/v1/simple-earn/flexible/subscribe",
                {
                    "productId": pid,
                    "amount": f"{amt_d:.2f}",
                    # 子账号未核实 FUND 申购权限前，切勿开启自动申购。
                    "sourceAccount": "FUND",
                    "autoSubscribe": "false",
                },
            )
        except BinanceAPIError as exc:
            if self._is_unknown_outcome_api_error(exc):
                return {"success": False, "sent": True, "unknown_outcome": True, "product_id": pid, "asset": a, "amount": float(amt_d), "reason": f"5xx_or_unknown:{exc}"}
            return {"success": False, "sent": True, "unknown_outcome": False, "product_id": pid, "asset": a, "amount": float(amt_d), "reason": f"rejected:{exc}"}
        except Exception as exc:
            return {"success": False, "sent": True, "unknown_outcome": True, "product_id": pid, "asset": a, "amount": float(amt_d), "reason": f"network_unknown:{exc}"}

        if (not isinstance(res, dict)) or (res.get("success") is not True):
            return {"success": False, "sent": True, "unknown_outcome": True, "product_id": pid, "asset": a, "amount": float(amt_d), "reason": "malformed_or_non_true_response", "raw": res}
        purchase_id = str(res.get("purchaseId", "") or "").strip()
        if not purchase_id:
            return {"success": False, "sent": True, "unknown_outcome": True, "product_id": pid, "asset": a, "amount": float(amt_d), "reason": "missing_purchase_id", "raw": res}
        return {
            "success": True,
            "sent": True,
            "product_id": pid,
            "asset": a,
            "amount": float(amt_d),
            "amount_str": f"{amt_d:.2f}",
            "purchase_id": purchase_id,
            "raw": res,
        }

    def redeem_simple_earn_flexible(
        self,
        amount: Union[Decimal, float, str],
        asset: str = "USDC",
        product_id: Optional[str] = None,
        redeem_all: bool = False,
        allow_redeem_all: bool = False,
        wait_sec: float = 6.0,
        skip_precheck: bool = False,
        baseline_earn_total: Optional[float] = None,
        baseline_funding_free: Optional[float] = None,
        pre_submit_check: Optional[Callable[[], bool]] = None,
    ) -> Dict:
        """从 Simple Earn 活期赚币严格按额赎回至 Funding（B03/B04/B06/B11/B18/B24: 新鲜预检、sent 语义、5xx/-1006/-1007 未知态、PAID+双侧余额收敛）。"""
        if not self.api_key or not self.api_secret:
            return {"success": False, "sent": False, "skipped": True, "reason": "no_credentials", "redeemed": 0.0}
        if not math.isfinite(float(wait_sec)):
            raise ValueError(f"wait_sec 必须为有限数值，收到 {wait_sec!r}")
        eff_wait = min(max(0.0, float(wait_sec)), 30.0)
        if redeem_all and (not allow_redeem_all):
            raise ValueError("严格按额模式禁止全额赎回 (allow_redeem_all=False)")

        a = str(asset or "USDC").strip().upper()
        before_earn_total: Optional[float] = baseline_earn_total
        if skip_precheck:
            pid = str(product_id or "").strip()
            if not pid:
                raise ValueError("skip_precheck=True 时必须提供已校验的 product_id")
            if redeem_all and allow_redeem_all:
                use_all = True
                expected_d = self._quantize_money(amount, ROUND_UP)
            else:
                req_d = self._quantize_money(amount, ROUND_UP)
                if req_d < Decimal("0.01"):
                    return {"success": False, "sent": False, "skipped": True, "reason": "amount_below_min", "redeemed": 0.0}
                use_all = False
                expected_d = req_d
        else:
            try:
                info = self.get_simple_earn_product_info(a, product_id=product_id, force_refresh=True)
            except ValueError:
                raise
            except Exception as exc:
                return {"success": False, "sent": False, "unknown_outcome": False, "skipped": True, "reason": f"precheck_error:{exc}", "redeemed": 0.0}
            if not info:
                return {"success": False, "sent": False, "skipped": True, "reason": "product_not_found", "redeemed": 0.0}
            if info.get("canRedeem") is not True:
                return {"success": False, "sent": False, "skipped": True, "reason": "product_not_redeemable", "redeemed": 0.0}
            pid = str(info.get("productId", "")).strip()
            try:
                earn_bal = self.get_simple_earn_flexible_balance(a, product_id=pid, redeemable_only=True)
                if eff_wait > 0 and before_earn_total is None:
                    before_earn_total = self.get_simple_earn_flexible_balance(a, product_id=pid, redeemable_only=False)
            except ValueError:
                raise
            except Exception as exc:
                return {"success": False, "sent": False, "unknown_outcome": False, "skipped": True, "reason": f"balance_precheck_error:{exc}", "redeemed": 0.0}
            earn_bal_d = self._quantize_money(earn_bal, ROUND_DOWN)
            if earn_bal_d < Decimal("0.01"):
                return {"success": False, "sent": False, "skipped": True, "reason": "empty_earn_balance", "redeemed": 0.0}

            if redeem_all and allow_redeem_all:
                use_all = True
                expected_d = earn_bal_d
            else:
                req_d = self._quantize_money(amount, ROUND_UP)
                if req_d < Decimal("0.01"):
                    return {"success": False, "sent": False, "skipped": True, "reason": "amount_below_min", "redeemed": 0.0}
                use_all = bool(allow_redeem_all) and (req_d >= earn_bal_d - Decimal("0.01"))
                expected_d = earn_bal_d if use_all else min(req_d, earn_bal_d)
                if (not use_all) and expected_d < Decimal("0.01"):
                    return {"success": False, "sent": False, "skipped": True, "reason": "amount_below_min", "redeemed": 0.0}

        start_ms = int(time.time() * 1000) + self._time_offset_ms
        if baseline_funding_free is not None:
            before_free = float(baseline_funding_free)
        elif eff_wait > 0:
            try:
                before_free = self.get_funding_asset_free(a, timeout_override=min(5.0, eff_wait or 5.0))
            except Exception as exc:
                return {"success": False, "sent": False, "unknown_outcome": False, "skipped": True, "product_id": pid, "asset": a, "redeemed": 0.0, "requested": float(expected_d), "reason": f"pre_submit_funding_read_error:{exc}"}
        else:
            before_free = 0.0
        if pre_submit_check is not None and not pre_submit_check():
            return {"success": False, "sent": False, "unknown_outcome": False, "skipped": True, "product_id": pid, "asset": a, "redeemed": 0.0, "requested": float(expected_d), "reason": "aborted_by_pre_submit_check"}
        # 子账号未核实 FUND 赎回权限前，切勿开启自动赎回。
        params: Dict[str, Any] = {"productId": pid, "destAccount": "FUND"}
        if use_all:
            params["redeemAll"] = "true"
        else:
            params["amount"] = f"{expected_d:.2f}"
        try:
            res = self._signed_request("POST", "/sapi/v1/simple-earn/flexible/redeem", params)
        except BinanceAPIError as exc:
            if self._is_unknown_outcome_api_error(exc):
                return {"success": False, "sent": True, "unknown_outcome": True, "product_id": pid, "asset": a, "redeemed": 0.0, "requested": float(expected_d), "reason": f"5xx_or_unknown:{exc}"}
            return {"success": False, "sent": True, "unknown_outcome": False, "product_id": pid, "asset": a, "redeemed": 0.0, "requested": float(expected_d), "reason": f"rejected:{exc}"}
        except Exception as exc:
            return {"success": False, "sent": True, "unknown_outcome": True, "product_id": pid, "asset": a, "redeemed": 0.0, "requested": float(expected_d), "reason": f"network_unknown:{exc}"}

        if (not isinstance(res, dict)) or (res.get("success") is not True):
            return {"success": False, "sent": True, "unknown_outcome": True, "product_id": pid, "asset": a, "redeemed": 0.0, "requested": float(expected_d), "reason": "malformed_or_non_true_response", "raw": res}
        redeem_id = str(res.get("redeemId", "") or "").strip()
        if not redeem_id:
            return {"success": False, "sent": True, "unknown_outcome": True, "product_id": pid, "asset": a, "redeemed": 0.0, "requested": float(expected_d), "reason": "missing_redeem_id", "raw": res}

        settled = False
        history_terminal = False
        terminal_status = "ACCEPTED"
        actual_paid_amt = float(expected_d)
        cur_free = before_free
        if eff_wait > 0:
            deadline = time.monotonic() + eff_wait
            while True:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                step_to = max(0.5, min(5.0, rem))
                try:
                    if not history_terminal:
                        st_info = self.get_simple_earn_op_status(
                            "REDEEM", redeem_id, asset=a, product_id=pid, start_time_ms=start_ms - 60000, timeout_override=step_to
                        )
                        terminal_status = str(st_info.get("status", "UNKNOWN"))
                        if st_info.get("terminal"):
                            if not st_info.get("ok"):
                                break
                            rec = st_info.get("record") or {}
                            r_w = str(rec.get("destAccount", "") or "").strip().upper()
                            if r_w and r_w not in ("FUNDING", "FUND"):
                                terminal_status = f"WALLET_MISMATCH({r_w})"
                                break
                            actual_paid_amt = float(st_info.get("amount", expected_d) or expected_d)
                            history_terminal = True
                    if history_terminal:
                        rem2 = deadline - time.monotonic()
                        if rem2 > 0:
                            cur_free = self.get_funding_asset_free(a, timeout_override=max(0.5, min(5.0, rem2)))
                            cur_earn = self.get_simple_earn_flexible_balance(
                                a,
                                product_id=pid,
                                redeemable_only=False,
                                timeout_override=max(0.5, min(5.0, rem2)),
                            )
                            base_e = float(before_earn_total) if before_earn_total is not None else float(expected_d)
                            delta_f = cur_free - before_free
                            delta_e = cur_earn - base_e
                            tol_f = max(0.02, actual_paid_amt * 0.001)
                            tol_e = max(0.05, actual_paid_amt * 0.002)
                            funding_ok = abs(delta_f - actual_paid_amt) <= tol_f
                            earn_ok = abs(delta_e + actual_paid_amt) <= tol_e
                            if funding_ok and earn_ok:
                                settled = True
                                break
                except Exception as exc:
                    logger.debug("轮询 Simple Earn 赎回终态/到账收敛异常: %s", exc)
                rem_sleep = deadline - time.monotonic()
                if rem_sleep <= 0:
                    break
                time.sleep(min(1.0, max(0.05, rem_sleep)))

        return {
            "success": True,
            "sent": True,
            "accepted": True,
            "settled": settled,
            "history_terminal": history_terminal,
            "terminal_status": terminal_status,
            "product_id": pid,
            "asset": a,
            "redeemed": round(actual_paid_amt if settled else float(expected_d), 4),
            "requested": float(expected_d),
            "amount_str": f"{expected_d:.2f}",
            "redeem_all": use_all,
            "arrived_in_funding": settled,
            "funding_free_after": round(cur_free, 4) if eff_wait > 0 else None,
            "redeem_id": redeem_id,
            "raw": res,
        }

    def get_account_snapshot(self) -> AccountSnapshot:
        rows = self._fetch_wallet_rows()
        free_cash = 0.0
        funding_asset_free: Dict[str, float] = {}
        spot_idle_cash = 0.0
        total_cash = 0.0
        qty_by_sym: Dict[str, float] = {}

        for r in rows:
            asset = str(r.get("asset", "")).upper()
            stock_ticker = str(r.get("stockTicker", "")).upper()
            wallet_tag = str(r.get("_wallet", "funding"))
            free_v = float(r.get("free", 0.0) or 0.0)
            locked_v = float(r.get("locked", 0.0) or 0.0)
            freeze_v = float(r.get("freeze", 0.0) or 0.0)
            tot_v = free_v + locked_v + freeze_v
            if asset in self.USD_CASH_ASSETS:
                # 币安普通美股现货实测仅从资金钱包(Funding)扣款，available_balance 严格仅计资金钱包可用现金
                if wallet_tag == "funding":
                    free_cash += free_v
                    funding_asset_free[asset] = funding_asset_free.get(asset, 0.0) + free_v
                else:
                    spot_idle_cash += free_v
                total_cash += tot_v
            else:
                if tot_v > 1e-8:
                    internal = self._resolve_wallet_equity_symbol(asset, stock_ticker, strict_unverified=True)
                    if internal:
                        qty_by_sym[internal] = qty_by_sym.get(internal, 0.0) + tot_v

        if spot_idle_cash > 5.0:
            logger.warning(
                "检测到现货钱包存在 %.2f 稳定币闲置（美股现货仅扣资金钱包 Funding，请划转至资金钱包）",
                spot_idle_cash,
            )

        # B07: 线程安全读取 Simple Earn 活期稳定币（直接返回元组，杜绝跨线程共享标志踩踏），并传入钱包现金核验守恒
        wallet_cash_now = total_cash
        earn_cash, earn_degraded = self._fetch_simple_earn_flexible_cash_with_status(cur_wallet_cash=wallet_cash_now)
        if not earn_degraded:
            self._last_wallet_cash = wallet_cash_now
        if earn_cash > 0.0:
            total_cash += earn_cash
            if earn_cash > 5.0:
                logger.info(
                    "已计入 Simple Earn 活期稳定币 %.2fU 至账户总净值（下单仍仅扣 Funding 资金钱包）",
                    earn_cash,
                )

        # B07: 严格校验 /sapi/v1/equity/unsettled-balance 结构与有限数值（{} 或畸形响应必须置 unsettled_degraded=True）
        unsettled_degraded = False
        unsettled_cash_total = 0.0
        try:
            unsettled = self._signed_request("GET", "/sapi/v1/equity/unsettled-balance")
            if isinstance(unsettled, list):
                u_rows = unsettled
            elif isinstance(unsettled, dict) and isinstance(unsettled.get("data"), list):
                u_rows = unsettled["data"]
            else:
                raise RuntimeError(f"unsettled-balance 返回畸形结构: {unsettled}")
            for ur in u_rows:
                if not isinstance(ur, dict):
                    raise RuntimeError(f"unsettled-balance 包含非字典行: {ur!r}")
                u_asset = str(ur.get("asset", "")).upper()
                if u_asset in self.USD_CASH_ASSETS:
                    if "unsettledBalance" in ur:
                        raw_u = ur.get("unsettledBalance")
                    elif "amount" in ur:
                        raw_u = ur.get("amount")
                    else:
                        raw_u = ur.get("balance")
                    amt = self._parse_finite_float(raw_u, "unsettled.amount", required=True)
                    unsettled_cash_total += amt
                    total_cash += amt
        except Exception as exc:
            unsettled_degraded = True
            logger.warning("读取未结算现金 /sapi/v1/equity/unsettled-balance 异常（已标记降级冻结峰值/熔断）: %s", exc)

        total_notional = 0.0
        used_closed_ref = False
        for sym, qty in qty_by_sym.items():
            px = 0.0
            quote_err: Optional[Exception] = None
            try:
                px = self.get_last_price(sym)
            except Exception as exc:
                quote_err = exc
                px = 0.0
            if px <= 0:
                if not is_us_equity_23x5_open():
                    ref_px = self.get_closed_market_ref_price(sym)
                    if ref_px and ref_px > 0:
                        px = ref_px
                        used_closed_ref = True
                        logger.info("美股休市/清算期持仓 %s 采用最近收盘/报价参考价 %.2f 进行只读估值", sym, px)
                if px <= 0:
                    if quote_err is not None:
                        raise quote_err
                    raise RuntimeError(f"美股现货持仓 {sym} 无法获取有效报价，中止本次净值快照以防误触熔断")
            total_notional += qty * px

        self.last_snapshot_used_closed_ref = used_closed_ref
        funding_asset_free.setdefault("USDC", 0.0)
        return AccountSnapshot(
            total_margin_balance=total_cash + total_notional,
            available_balance=free_cash,
            unrealized_pnl=0.0,
            total_notional=total_notional,
            open_positions_count=len(qty_by_sym),
            valuation_fallback=used_closed_ref,
            funding_asset_free=funding_asset_free,
            earn_balance_total=earn_cash,
            earn_degraded=earn_degraded,
            unsettled_degraded=unsettled_degraded,
            funding_asset_free_complete=True,
            unsettled_cash_total=unsettled_cash_total,
            earn_drop_suspicious=bool(earn_degraded and self._last_earn_drop_only_unconserved),
        )

    @staticmethod
    def _iter_time_chunks(
        since_ms: Optional[int],
        now_ms: int,
        chunk_days: int = 85,
    ) -> List[Tuple[Optional[int], Optional[int]]]:
        """P2-1: 超过 85 天的 SAPI 流水查询自动按 85 天切片，根治币安 90 天窗口报错死锁。"""
        if since_ms is None:
            return [(None, None)]
        span_ms = chunk_days * 86400 * 1000
        if now_ms - since_ms <= span_ms:
            return [(since_ms, None)]
        chunks: List[Tuple[Optional[int], Optional[int]]] = []
        cur = int(since_ms)
        while cur < now_ms:
            nxt = min(now_ms, cur + span_ms)
            chunks.append((cur, nxt))
            cur = nxt + 1
        return chunks

    def get_capital_flows(self, start_time_ms: Optional[int] = None) -> List[Dict]:
        """拉取美股现货子账号官方划转与充提流水（自动忽略资金↔现货同账户互转，支持 >85 天切片防死锁）。"""
        self.last_flow_fetch_had_error = False
        if not self.api_key or not self.api_secret:
            return []
        usd_assets = set(self.USD_CASH_ASSETS)
        out: List[Dict] = []
        seen_ids: set[str] = set()
        since = int(start_time_ms) if (start_time_ms and start_time_ms > 0) else None
        now_ms = int(time.time() * 1000)

        def _append_unique(item: Dict[str, Any]) -> None:
            eid = str(item.get("external_id", ""))
            if eid and eid not in seen_ids:
                seen_ids.add(eid)
                out.append(item)

        # 1) 主子账号划转历史（type=1 转入, type=2 转出；若配置为独立母账号可通过 enable_sub_transfer_query=false 跳过）
        if self.enable_sub_transfer_query:
            try:
                for c_start, c_end in self._iter_time_chunks(since, now_ms, chunk_days=85):
                    params: Dict[str, Any] = {"limit": 500}
                    if c_start is not None:
                        params["startTime"] = c_start
                    if c_end is not None:
                        params["endTime"] = c_end
                    rows = self._signed_request("GET", "/sapi/v1/sub-account/transfer/subUserHistory", params)
                    if not isinstance(rows, list):
                        self.last_flow_fetch_had_error = True
                        logger.warning("子账号划转历史返回非列表结构: %s", rows)
                        continue
                    for r in rows:
                        if not isinstance(r, dict):
                            self.last_flow_fetch_had_error = True
                            logger.warning("子账号划转历史包含非字典行: %r", r)
                            continue
                        asset = str(r.get("asset", "") or "").strip().upper()
                        if not asset:
                            self.last_flow_fetch_had_error = True
                            logger.warning("子账号划转历史缺失 asset 字段: %r", r)
                            continue
                        if asset not in usd_assets:
                            continue
                        try:
                            raw_qty = r.get("qty")
                            if isinstance(raw_qty, bool):
                                raise RuntimeError(f"非法布尔 qty: {raw_qty!r}")
                            qty = self._parse_finite_float(raw_qty, "sub_transfer.qty", required=True)
                        except Exception as exc:
                            self.last_flow_fetch_had_error = True
                            logger.warning("子账号划转历史缺失或非法 qty(%r): %s", r, exc)
                            continue
                        if qty <= 0.0:
                            self.last_flow_fetch_had_error = True
                            logger.warning("子账号划转历史非正 qty(%r)", r)
                            continue
                        t_type = _parse_strict_int(r.get("type"))
                        if t_type not in (1, 2):
                            self.last_flow_fetch_had_error = True
                            logger.warning("子账号划转历史缺失或非法 type(%r)", r)
                            continue
                        ts_ms = _parse_binance_ts_ms_strict(r.get("time"))
                        if ts_ms is None:
                            self.last_flow_fetch_had_error = True
                            logger.warning("子账号划转历史缺失或非法 time(%r)", r)
                            continue
                        tid = str(r.get("tranId", "") or "").strip()
                        if not tid:
                            self.last_flow_fetch_had_error = True
                            logger.warning("子账号划转历史缺失 tranId(%r)", r)
                            continue
                        signed_amt = qty if t_type == 1 else -qty
                        _append_unique(
                            {
                                "external_id": f"SUB:{tid}",
                                "ts_ms": ts_ms,
                                "amount_usdt": signed_amt,
                                "asset": asset,
                                "source": "BINANCE_SUB_TRANSFER",
                                "note": "主子账号划转",
                            }
                        )
            except Exception as exc:
                self.last_flow_fetch_had_error = True
                logger.warning("读取子账号划转历史失败: %s", exc)

        # 2) 链上充值记录（纳入 status=1 成功、status=6 已入账但待解锁）
        try:
            for c_start, c_end in self._iter_time_chunks(since, now_ms, chunk_days=85):
                params_d: Dict[str, Any] = {"limit": 500}
                if c_start is not None:
                    params_d["startTime"] = c_start
                if c_end is not None:
                    params_d["endTime"] = c_end
                d_rows = self._signed_request("GET", "/sapi/v1/capital/deposit/hisrec", params_d)
                if not isinstance(d_rows, list):
                    self.last_flow_fetch_had_error = True
                    logger.warning("充值历史返回非列表结构: %s", d_rows)
                    continue
                for r in d_rows:
                    if not isinstance(r, dict):
                        self.last_flow_fetch_had_error = True
                        logger.warning("充值历史包含非字典行: %r", r)
                        continue
                    asset = str(r.get("coin", "") or "").strip().upper()
                    if not asset:
                        self.last_flow_fetch_had_error = True
                        logger.warning("充值历史缺失 coin 字段: %r", r)
                        continue
                    if asset not in usd_assets:
                        continue
                    d_status = _parse_strict_int(r.get("status"))
                    if d_status is None:
                        self.last_flow_fetch_had_error = True
                        logger.warning("充值历史缺失或非法 status(%r)", r)
                        continue
                    if d_status not in (1, 6):
                        continue
                    try:
                        raw_amt = r.get("amount")
                        if isinstance(raw_amt, bool):
                            raise RuntimeError(f"非法布尔 amount: {raw_amt!r}")
                        amt = self._parse_finite_float(raw_amt, "deposit.amount", required=True)
                    except Exception as exc:
                        self.last_flow_fetch_had_error = True
                        logger.warning("充值历史缺失或非法 amount(%r): %s", r, exc)
                        continue
                    if amt <= 0.0:
                        self.last_flow_fetch_had_error = True
                        logger.warning("充值历史非正 amount(%r)", r)
                        continue
                    ts_ms = _parse_binance_ts_ms_strict(r.get("insertTime"))
                    if ts_ms is None:
                        self.last_flow_fetch_had_error = True
                        logger.warning("充值历史缺失或非法 insertTime(%r)", r)
                        continue
                    did = str(r.get("id") or r.get("txId") or "").strip()
                    if not did:
                        self.last_flow_fetch_had_error = True
                        logger.warning("充值历史缺失业务号 id/txId(%r)", r)
                        continue
                    _append_unique(
                        {
                            "external_id": f"DEP:{did}",
                            "ts_ms": ts_ms,
                            "amount_usdt": amt,
                            "asset": asset,
                            "source": "BINANCE_DEPOSIT",
                            "note": "充值已入账(待区块解锁)" if d_status == 6 else "充值入金",
                        }
                    )
        except Exception as exc:
            self.last_flow_fetch_had_error = True
            logger.warning("读取充值历史失败: %s", exc)

        # 3) 链上提现记录（纳入在途 0/2/4 与完成 6；退回/取消/失败 1/3/5 仅对已入账的 WD:{id} 生成回冲，统一回看至少 30 天）
        try:
            w_since = min(since, now_ms - 30 * 86400 * 1000) if since else max(0, now_ms - 30 * 86400 * 1000)
            for c_start, c_end in self._iter_time_chunks(max(0, int(w_since)), now_ms, chunk_days=85):
                params_w: Dict[str, Any] = {"limit": 500, "startTime": int(c_start or 0)}
                if c_end is not None:
                    params_w["endTime"] = c_end
                w_rows = self._signed_request("GET", "/sapi/v1/capital/withdraw/history", params_w)
                if not isinstance(w_rows, list):
                    self.last_flow_fetch_had_error = True
                    logger.warning("提现历史返回非列表结构: %s", w_rows)
                    continue
                for r in w_rows:
                    if not isinstance(r, dict):
                        self.last_flow_fetch_had_error = True
                        logger.warning("提现历史包含非字典行: %r", r)
                        continue
                    asset = str(r.get("coin", "") or "").strip().upper()
                    if not asset:
                        self.last_flow_fetch_had_error = True
                        logger.warning("提现历史缺失 coin 字段: %r", r)
                        continue
                    if asset not in usd_assets:
                        continue
                    w_status = _parse_strict_int(r.get("status"))
                    if w_status not in (0, 1, 2, 3, 4, 5, 6):
                        self.last_flow_fetch_had_error = True
                        logger.warning("提现历史缺失或非法 status(%r)", r)
                        continue
                    try:
                        raw_amt = r.get("amount")
                        if isinstance(raw_amt, bool):
                            raise RuntimeError(f"非法布尔 amount: {raw_amt!r}")
                        amt = self._parse_finite_float(raw_amt, "withdraw.amount", required=True)
                    except Exception as exc:
                        self.last_flow_fetch_had_error = True
                        logger.warning("提现历史缺失或非法 amount(%r): %s", r, exc)
                        continue
                    if amt <= 0.0:
                        self.last_flow_fetch_had_error = True
                        logger.warning("提现历史非正 amount(%r)", r)
                        continue
                    apply_ms = _parse_binance_ts_ms_strict(r.get("applyTime") or r.get("completeTime"))
                    comp_ms = _parse_binance_ts_ms_strict(r.get("completeTime") or r.get("updateTime") or r.get("applyTime"))
                    wid = str(r.get("id") or r.get("txId") or "").strip()
                    if not wid:
                        self.last_flow_fetch_had_error = True
                        logger.warning("提现历史缺失业务号 id/txId(%r)", r)
                        continue
                    if w_status in (0, 2, 4, 6):
                        if apply_ms is None:
                            self.last_flow_fetch_had_error = True
                            logger.warning("提现历史缺失或非法 applyTime/completeTime(%r)", r)
                            continue
                        _append_unique(
                            {
                                "external_id": f"WD:{wid}",
                                "ts_ms": apply_ms,
                                "amount_usdt": -amt,
                                "asset": asset,
                                "source": "BINANCE_WITHDRAW",
                                "note": "提现出金" if w_status == 6 else f"提现在途(status={w_status})",
                            }
                        )
                    elif w_status in (1, 3, 5):
                        if comp_ms is None:
                            self.last_flow_fetch_had_error = True
                            logger.warning("提现回冲历史缺失或非法时间(%r)", r)
                            continue
                        _append_unique(
                            {
                                "external_id": f"WD_REV:{wid}",
                                "reverses_external_id": f"WD:{wid}",
                                "ts_ms": comp_ms,
                                "amount_usdt": amt,
                                "asset": asset,
                                    "source": "BINANCE_WITHDRAW_REVERSAL",
                                    "note": f"提现退回回冲(status={w_status})",
                                }
                            )
        except Exception as exc:
            self.last_flow_fetch_had_error = True
            logger.warning("读取提现历史失败: %s", exc)

        return out

    @staticmethod
    def _iter_explicit_time_chunks(
        since_ms: Optional[int],
        now_ms: int,
        chunk_days: int = 28,
    ) -> List[Tuple[int, int]]:
        """生成必带 startTime 与 endTime 的严格时间切片（≤ chunk_days，满足币安 Simple Earn 30 天硬限制）。"""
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

    def get_passive_yield_records(
        self,
        start_time_ms: Optional[int] = None,
        force_refresh: bool = False,
    ) -> List[Dict]:
        """拉取美股子账号币安 Simple Earn 活期稳定币派息流水（严格 ≤28 天双端分片、5s 单次快超时与 30 分钟 TTL 节流）。"""
        if not self.api_key or not self.api_secret:
            return []
        since = int(start_time_ms) if (start_time_ms and start_time_ms > 0) else None
        now_mono = time.monotonic()
        if (
            (not force_refresh)
            and self._last_yield_err_ts > 0.0
            and (now_mono - self._last_yield_err_ts) < self._yield_err_backoff_sec
        ):
            raise RuntimeError(f"Simple Earn 生息接口负缓存退避中({int(self._yield_err_backoff_sec)}s): {self._last_yield_err_msg}")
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

        usd_assets = set(self.USD_CASH_ASSETS)
        now_ms = int(time.time() * 1000) + self._time_offset_ms
        out: List[Dict] = []
        seen_ids: set[str] = set()
        prev_timeout = getattr(self._req_tls, "fast_read_timeout", None)
        prev_attempts = getattr(self._req_tls, "fast_read_max_attempts", None)
        self._req_tls.fast_read_timeout = min(float(self.timeout_sec), 5.0)
        self._req_tls.fast_read_max_attempts = 1
        try:
            for c_start, c_end in self._iter_explicit_time_chunks(since, now_ms, chunk_days=28):
                fetched_c = 0
                expected_c: Optional[int] = None
                seen_page_sigs: Set[Tuple[Tuple[str, str, str, str], ...]] = set()
                hit_max_full_page = False
                for page in range(1, 21):
                    params: Dict[str, Any] = {
                        "type": "ALL",
                        "startTime": c_start,
                        "endTime": c_end,
                        "current": page,
                        "size": 100,
                    }
                    data = self._signed_request("GET", "/sapi/v1/simple-earn/flexible/history/rewardsRecord", params)
                    if isinstance(data, dict):
                        if "rows" not in data or not isinstance(data.get("rows"), list):
                            raise RuntimeError(f"Simple Earn 派息响应结构异常(缺 rows 列表): {data}")
                        rows = data["rows"]
                        if data.get("total") is not None:
                            expected_c = int(data["total"])
                    elif isinstance(data, list):
                        rows = data
                    else:
                        raise RuntimeError(f"Simple Earn 派息响应非列表/字典: {type(data).__name__}")
                    if not rows:
                        break
                    page_sig: List[Tuple[str, str, str, str]] = []
                    for r in rows:
                        if not isinstance(r, dict):
                            raise RuntimeError(f"Simple Earn 派息包含非字典行: {r!r}")
                        asset = str(r.get("asset", "")).upper()
                        amt = self._parse_finite_float(r.get("rewards", 0.0), "rewardsRecord.rewards", allow_negative=True)
                        ts_ms = int(r.get("time", 0) or now_ms)
                        r_type = str(r.get("type", "REALTIME")).upper()
                        proj = str(r.get("projectId", "") or "").strip()
                        page_sig.append((asset, proj, str(ts_ms), f"{amt:.8f}"))
                        if asset not in usd_assets:
                            continue
                        if abs(amt) <= 1e-10:
                            continue
                        ext_id = f"SE_RWD:{asset}:{proj}:{ts_ms}:{r_type}:{amt:.8f}"
                        if ext_id in seen_ids:
                            continue
                        seen_ids.add(ext_id)
                        out.append(
                            {
                                "external_id": ext_id,
                                "ts_ms": ts_ms,
                                "amount_usdt": amt,
                                "asset": asset,
                                "source": "SIMPLE_EARN",
                                "note": f"Simple Earn活期派息({r_type})",
                            }
                        )
                    sig_t = tuple(page_sig)
                    if sig_t in seen_page_sigs:
                        raise RuntimeError(f"Simple Earn 派息分页出现重复页(page={page})")
                    seen_page_sigs.add(sig_t)
                    fetched_c += len(rows)
                    if expected_c is not None and fetched_c >= expected_c:
                        break
                    if len(rows) < 100:
                        break
                    if page == 20 and len(rows) >= 100:
                        hit_max_full_page = True
                if expected_c is not None and fetched_c < expected_c:
                    raise RuntimeError(f"Simple Earn 派息分页不完整: fetched={fetched_c} < total={expected_c}")
                if hit_max_full_page and expected_c is None:
                    raise RuntimeError("Simple Earn 派息达到 20 页上限且无 total 证明完整，拒绝推进游标")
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
        self._last_yield_covered_end_ms = now_ms
        self._cached_yield_rows = list(out)
        return out

    def get_last_yield_covered_end_ms(self) -> int:
        """B21: 返回最近一次真实远端拉取生息流水覆盖到的毫秒时间戳（命中 TTL 缓存不推进）。"""
        return int(self._last_yield_covered_end_ms or 0)

    def get_open_orders(self, symbol: Optional[str] = None) -> List[Dict]:
        data = self._signed_request("GET", "/sapi/v1/equity/order/open-orders")
        raw_list = data if isinstance(data, list) else (data.get("data", []) if isinstance(data, dict) else [])
        out: List[Dict] = []
        for o in raw_list:
            if not isinstance(o, dict):
                continue
            eq_sym = str(o.get("symbol", "")).upper()
            internal = self._internal_symbol(eq_sym) or eq_sym
            if symbol and internal != symbol.upper():
                continue
            out.append(
                {
                    "symbol": internal,
                    "orderId": str(o.get("orderId", "")),
                    "clientOrderId": str(o.get("clientOrderId") or ""),
                    "type": str(o.get("orderType", o.get("type", ""))).upper(),
                    "side": str(o.get("side", "")).upper(),
                    "price": float(o.get("limitPrice", o.get("price", 0.0)) or 0.0),
                    "qty": float(o.get("qty", o.get("quantity", 0.0)) or 0.0),
                    "status": str(o.get("status", "")).upper(),
                    **{k: o[k] for k in ("filledQty", "executedQty", "avgFilledPrice", "avgPrice", "limitPrice")
                       if o.get(k) not in (None, "")},
                }
            )
        return out

    def ensure_account_settings(self, symbol: str, leverage: int = 5, margin_type: str = "CROSSED") -> None:
        return None

    def _place_equity_order(
        self,
        symbol: str,
        side: str,
        order_type: str,
        qty: Union[float, Decimal],
        price: Optional[float] = None,
        time_in_force: str = "DAY",
        trading_session: str = "RTH",
        client_order_id: Optional[str] = None,
        order_step: Optional[Decimal] = None,
    ) -> str:
        cached = self._spec_cache.get(symbol)
        step = order_step or (_effective_order_step(cached) if cached else _ORDER_GRID)
        quantity = self._fmt_qty(qty)
        serialized = Decimal(quantity)
        if not serialized.is_finite() or serialized <= 0 or serialized > Decimal(str(qty)) or serialized % step:
            raise BinanceAPIError(-1013, f"无效委托数量 {quantity}，有效步长 {step}", http_status=400)
        params: Dict[str, Any] = {
            "symbol": self._equity_ticker(symbol),
            "side": side.upper(),
            "orderType": order_type.upper(),
            "quantity": quantity,
            "timeInForce": time_in_force,
            "tradingSession": trading_session,
            "tokenize": "true" if self.tokenize else "false",
            "clientOrderId": str(client_order_id).strip() if client_order_id else uuid.uuid4().hex,
        }
        if order_type.upper() == "LIMIT" and price is not None:
            params["price"] = self._fmt_price(price)

        try:
            resp = self._signed_request("POST", "/sapi/v1/equity/order/place", params)
        except BinanceAPIError as e:
            if (e.code in (486213, 486410) and 400 <= int(e.http_status or 0) < 500
                    and not self._is_unknown_outcome_api_error(e)):
                with self._disclaimer_lock:
                    now = time.monotonic()
                    if now < self._disclaimer_next_ts:
                        raise
                    self._disclaimer_next_ts = now + 60.0
                logger.warning("检测到美股现货协议/账户未激活(%s)，自动调用 disclaimer 后重试一次", e.code)
                try:
                    self._signed_request("POST", "/sapi/v1/equity/account/disclaimer")
                except Exception as exc:
                    exc._from_disclaimer = True
                    raise
                time.sleep(0.5)
                resp = self._signed_request("POST", "/sapi/v1/equity/order/place", params)
            else:
                raise
        if isinstance(resp, dict) and str(resp.get("status", "S")).upper() == "F":
            raise BinanceAPIError(-1, f"美股现货下单被拒: {resp}", http_status=400)
        oid = str(resp.get("orderId") or "") if isinstance(resp, dict) else ""
        if not oid:
            raise RuntimeError(f"美股现货下单未返回 orderId: {resp}")
        return oid

    def _lookup_order_in_history(self, order_id: str, since_ms: Optional[int] = None) -> Optional[Dict[str, Any]]:
        return self._find_history_order("orderId", order_id, since_ms)

    def _lookup_order_by_client_id_in_history(
        self, client_order_id: str, since_ms: Optional[int] = None
    ) -> Optional[Dict[str, Any]]:
        return self._find_history_order("clientOrderId", client_order_id, since_ms)

    def _find_history_order(self, field: str, value: str, since_ms: Optional[int]) -> Optional[Dict[str, Any]]:
        if not value:
            return None
        now_ms = int(time.time() * 1000) + self._time_offset_ms
        start = now_ms - 30 * 60_000
        if since_ms is not None:
            start = min(start, int(since_ms) + self._time_offset_ms - 5_000)
        seen = set()
        for page in range(1, 101):
            try:
                hist = self._signed_request("GET", "/sapi/v1/equity/order/history", {
                    "startTime": max(0, start), "endTime": now_ms + 60_000, "page": page, "size": 100,
                })
                meta = hist if isinstance(hist, dict) else {}
                rows = hist if isinstance(hist, list) else meta.get("rows") or meta.get("data")
                if not isinstance(rows, list) or not rows:
                    break
                before = len(seen)
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    if str(row.get(field) or "") == str(value):
                        return row
                    seen.add(str(row.get("orderId") or row.get("clientOrderId")))
                total = meta.get("total")
                if len(seen) == before or (total is not None and len(seen) >= int(total)):
                    break
                if total is None and len(rows) < int(meta.get("size") or 100):
                    break
            except Exception as exc:
                logger.warning("回退查询美股订单历史异常: %s", exc)
                break
        return None

    def _poll_order_detail(self, order_id: str, timeout_sec: float = 10.0) -> Tuple[str, float, float]:
        deadline = time.time() + timeout_sec
        status, filled_qty, avg_px = "NEW", 0.0, 0.0
        cache = self.__dict__.setdefault("_last_polled_fill_decimal", {})
        key = str(order_id)
        saw_partial_without_qty = False
        while time.time() <= deadline:
            detail: Optional[Dict[str, Any]] = None
            try:
                raw = self._signed_request("GET", "/sapi/v1/equity/order/detail", {"orderId": order_id})
                if isinstance(raw, dict):
                    detail = raw
            except Exception as e:
                if isinstance(e, BinanceAPIError) and e.code == 486218:
                    # 币安美股现货下单异步落库，首查可能短暂返回 486218 Order not found；回退查 history 并重试
                    detail = self._lookup_order_in_history(order_id)
                elif filled_qty > 0 or saw_partial_without_qty:
                    logger.warning("订单 %s 轮询异常，保留已确认成交 %s 股（无量部分成交=%s）: %s",
                                   order_id, filled_qty, saw_partial_without_qty, e)
                    return ("PARTIALLY_FILLED" if saw_partial_without_qty else "UNKNOWN"), filled_qty, avg_px
                else:
                    raise
            if isinstance(detail, dict):
                status = str(detail.get("status", "")).upper()
                raw_qty = detail.get("filledQty")
                if raw_qty in (None, ""):
                    raw_qty = detail.get("executedQty")
                seen_qty_d = Decimal(str(raw_qty or 0))
                seen_qty = float(seen_qty_d)
                if status == "PARTIALLY_FILLED" and seen_qty <= 1e-8:
                    saw_partial_without_qty = True
                seen_px = float(detail.get("avgFilledPrice") or detail.get("avgPrice") or detail.get("limitPrice") or 0.0)
                if _invalid_terminal_qty(status, seen_qty, filled_qty) or (
                    saw_partial_without_qty
                    and status in ("FILLED", "CANCELED", "REJECTED", "EXPIRED")
                    and seen_qty <= 1e-8
                ):
                    logger.warning("订单 %s 忽略终态 %s，成交量 %s 不可信，已观测 %s 股（无量部分成交=%s）",
                                   order_id, status, seen_qty, filled_qty, saw_partial_without_qty)
                    status = "PARTIALLY_FILLED" if (filled_qty > 1e-8 or saw_partial_without_qty) else "UNKNOWN"
                    time.sleep(0.4)
                    continue
                if seen_qty >= filled_qty and seen_px > 0:
                    avg_px = seen_px
                filled_qty = max(filled_qty, seen_qty)
                # 撤单复查也沿用同一订单的最大原始成交量，外部接口仍返回浮点数。
                if seen_qty_d.is_finite():
                    cache[key] = max(cache.get(key, Decimal(0)), seen_qty_d)
                    while len(cache) > 64:
                        cache.pop(next(iter(cache)), None)
                if status in ("FILLED", "CANCELED", "REJECTED", "EXPIRED"):
                    break
            time.sleep(0.4)
        if saw_partial_without_qty and status not in ("FILLED", "CANCELED", "REJECTED", "EXPIRED"):
            status = "PARTIALLY_FILLED"
        return status, filled_qty, avg_px

    def get_recent_exit_fill(
        self,
        symbol: str,
        since_ms: int,
        direction: int = 1,
        expected_qty: Optional[float] = None,
    ) -> Optional[Dict]:
        """P1-ENG-3: 查询美股现货最近平仓真实成交均价、股数与手续费（对账发现无仓时避免误按旧止损价记亏损）。"""
        if not self.api_key or not self.api_secret:
            return None
        now_ms = int(time.time() * 1000)
        start_q = max(0, max(int(since_ms or 0) - 5000, now_ms - 7 * 86400 * 1000))
        eq_target = self._equity_ticker(symbol).upper()
        sym_target = symbol.strip().upper()
        close_side = "SELL" if direction >= 0 else "BUY"
        try:
            hist = self._signed_request(
                "GET",
                "/sapi/v1/equity/order/history",
                {"startTime": start_q, "endTime": now_ms + 60_000},
            )
        except Exception as exc:
            logger.warning("查询美股现货 %s 历史成交订单失败: %s", symbol, exc)
            return None

        if isinstance(hist, list):
            rows = hist
        elif isinstance(hist, dict):
            rows = hist.get("rows") or hist.get("data") or []
        else:
            rows = []
        if not isinstance(rows, list) or not rows:
            return None

        matched: List[Tuple[int, float, float, float]] = []
        for idx, r in enumerate(rows):
            if not isinstance(r, dict):
                continue
            raw_sym = str(r.get("symbol") or r.get("stockTicker") or "").strip().upper()
            if not raw_sym:
                continue
            internal = self._internal_symbol(raw_sym)
            if raw_sym.replace("-", ".") != eq_target and internal != sym_target:
                continue
            side = str(r.get("side", "SELL")).strip().upper()
            if side != close_side:
                continue
            fq = float(r.get("filledQty", r.get("executedQty", 0.0)) or 0.0)
            apx = float(r.get("avgFilledPrice", r.get("avgPrice", r.get("price", r.get("limitPrice", 0.0)))) or 0.0)
            if fq <= 0 or apx <= 0:
                continue
            raw_ts = r.get("updateTime") or r.get("createTime") or r.get("transactTime") or r.get("time")
            if raw_ts is not None and raw_ts != "":
                ts_ms = _parse_binance_ts_ms(raw_ts, now_ms)
                if since_ms and ts_ms < int(since_ms) - 5000:
                    continue
            else:
                ts_ms = now_ms + idx
            fee = abs(float(r.get("fee", r.get("commission", r.get("cumFee", 0.0))) or 0.0))
            matched.append((ts_ms, fq, apx, fee))

        if not matched:
            return None
        matched.sort(key=lambda x: x[0])

        selected: List[Tuple[int, float, float, float]] = []
        if expected_qty is not None and expected_qty > 0:
            acc_q = 0.0
            for item in reversed(matched):
                q_i = item[1]
                if not selected:
                    selected.append(item)
                    acc_q += q_i
                elif acc_q < expected_qty * 0.999 and (acc_q + q_i) <= expected_qty * 1.05:
                    selected.append(item)
                    acc_q += q_i
                else:
                    break
        else:
            selected = [matched[-1]]

        tot_q = sum(x[1] for x in selected)
        tot_not = sum(x[1] * x[2] for x in selected)
        tot_fee = sum(x[3] for x in selected)
        if tot_q <= 0:
            return None
        return {
            "avg_price": tot_not / tot_q,
            "filled_qty": tot_q,
            "fee_usdt": tot_fee,
            "is_estimated": False,
        }

    def _get_funding_symbol_balance(
        self, symbol: str, *, fast: bool = False,
    ) -> Optional[Tuple[Decimal, Decimal, bool]]:
        """仅匹配行的明确零余额可阻止卖出。缺行或查询失败不能阻断紧急退出。"""
        try:
            args = ("POST", "/sapi/v1/asset/get-funding-asset")
            kwargs = {}
            if fast:
                kwargs = {"timeout_override": 3.0, "max_attempts_override": 1}
                try:
                    inspect.signature(self._signed_request).bind(*args, **kwargs)
                except TypeError:  # 旧签名替身，在调用前判定，禁止因请求内部 TypeError 重发。
                    kwargs = {}
            rows = self._signed_request(*args, **kwargs)
            if not isinstance(rows, list):
                raise ValueError("资金钱包响应非列表")
            free = locked = Decimal("0")
            found = False
            for row in rows:
                if not isinstance(row, dict):
                    continue
                asset = str(row.get("asset") or "").strip().upper()
                ticker = str(row.get("stockTicker") or "").strip().upper()
                # 快查只识别目标股，避免为钱包中其他裸代码额外拉取 exchangeInfo。
                if fast and not ticker and not asset.startswith("EQ_"):
                    if (self._internal_symbol(asset) != symbol.upper()
                            and asset.replace("-", ".") != self._equity_ticker(symbol)):
                        continue
                elif self._resolve_wallet_equity_symbol(asset, ticker, strict_unverified=False) != symbol.upper():
                    continue
                found = True
                for field in ("free", "locked", "freeze"):
                    value = Decimal(str(row[field] if field == "free" else row.get(field, 0)))
                    if not value.is_finite() or value < 0:
                        raise ValueError(f"资金钱包 {field} 非有限值或负数")
                    if field == "free":
                        free += value
                    else:
                        locked += value
            if locked > 0:
                logger.warning("%s 资金钱包仍有锁定股数 %.9f，不能视为已全部解锁", symbol, locked)
            return free, locked, found
        except Exception as exc:
            logger.warning("%s 资金钱包余额不可用，跳过余额核对 (%s)", symbol, type(exc).__name__)
            return None

    def _get_funding_symbol_qty(self, symbol: str) -> Optional[float]:
        bal = self._get_funding_symbol_balance(symbol, fast=False)
        return float(bal[0] + bal[1]) if bal is not None else None

    def _cancel_order(self, order_id: str) -> bool:
        try:
            self._signed_request("POST", "/sapi/v1/equity/order/cancel", {"orderId": order_id})
            return True
        except Exception as exc:
            logger.warning("撤单 %s 异常（可能已成交）: %s", order_id, exc)
            return False

    @staticmethod
    def _is_tradable_rem(rem: float, price: float, spec: ContractSpec) -> bool:
        """判断剩余股数是否仍达到最小可下单量与最小名义金额（过滤 8~9 位碎股残尘防 486419）。"""
        if Decimal(str(rem)) < Decimal(str(spec.min_qty)):
            return False
        if price > 0 and Decimal(str(rem)) * Decimal(str(price)) < Decimal(str(spec.min_notional)):
            return False
        return True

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
        max_notional_budget: Optional[float] = None,
        max_cash_budget: Optional[float] = None,
        pre_submit_check: Optional[Callable[[], bool]] = None,
        on_order_submitted: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_order_settled: Optional[Callable[[str], None]] = None,
    ) -> ExecutionResult:
        rth = is_nyse_rth_now()
        session = "RTH" if rth else "24H"
        step_d = _effective_order_step(spec)
        target_d = _floor_decimal(Decimal(str(qty)), step_d)
        target_qty = float(target_d)
        filled_total_d = Decimal("0")
        filled_total = 0.0
        weighted_notional = Decimal("0")
        last_oid = ""
        last_cid = ""
        unresolved_qty = 0.0
        unresolved_notional = 0.0
        unresolved_status = ""
        unresolved_cid = ""
        prev_settled_cid: Optional[str] = None
        pre_bal = self._get_funding_symbol_balance(symbol, fast=True)

        def wallet_increase() -> Decimal:
            if pre_bal is None or not pre_bal[2]:
                logger.warning("%s 买前钱包缺行或不可用，跳过钱包差额补记", symbol)
                return Decimal(0)
            cur_bal = self._get_funding_symbol_balance(symbol, fast=True)
            if cur_bal is None or not cur_bal[2]:
                return Decimal(0)
            return cur_bal[0] + cur_bal[1] - pre_bal[0] - pre_bal[1]

        for idx, slip in enumerate((entry_slippage_pct, retry_slippage_pct)):
            try:
                # 明确撤销且零成交的首档不能通过换档前再次查钱包补成成交。
                if idx > 0 and filled_total_d > 0 and filled_total_d < target_d:
                    wallet_delta = wallet_increase()
                    extra = _floor_decimal(min(target_d, leg_rem, wallet_delta) - filled_total_d, step_d)
                    if extra >= Decimal(str(spec.min_qty)):
                        _, ask_ref = self.get_book_ticker(symbol)
                        filled_total_d += extra
                        filled_total = float(filled_total_d)
                        weighted_notional += extra * Decimal(str(ask_ref))
                        logger.warning("第二档买入前检测到资金钱包已新增 %s %.9f 股，跳过重复下单", symbol, extra)
                rem = _floor_decimal(target_d - filled_total_d, step_d)
                if rem < Decimal(str(spec.min_qty)):
                    break
                _, ask1 = self.get_book_ticker(symbol)
                if filled_total > 0 and not self._is_tradable_rem(rem, ask1, spec):
                    break
                limit_px = round(ask1 * (1.0 + slip), 2)
                if limit_px <= 0:
                    break
                # B09: 每档委托前严格按剩余名义额与剩余可用现金（扣已成交与手续费）以本档限价重新向下取整股数，杜绝二档重报价越界
                lpx_d = Decimal(str(limit_px))
                spent_d = weighted_notional
                if max_notional_budget is not None and math.isfinite(float(max_notional_budget)):
                    rem_not_d = max(Decimal("0"), Decimal(str(max_notional_budget)) - spent_d)
                    max_q_not = _floor_decimal(rem_not_d / lpx_d, step_d)
                    rem = min(rem, max_q_not)
                if max_cash_budget is not None and math.isfinite(float(max_cash_budget)):
                    fee_min, fee_rate = Decimal("0.17"), Decimal("0.0005")
                    spent_fee = max(fee_min, spent_d * fee_rate) if spent_d > 0 else Decimal("0")
                    rem_cash = max(Decimal("0"), Decimal(str(max_cash_budget)) - spent_d - spent_fee)
                    avail_d = max(Decimal("0"), rem_cash - max(fee_min, rem_cash * fee_rate))
                    max_q_cash = _floor_decimal(avail_d / lpx_d, step_d)
                    rem = min(rem, max_q_cash)
                if rem < Decimal(str(spec.min_qty)) or rem * lpx_d < Decimal(str(spec.min_notional)):
                    break
                if pre_submit_check is not None and not pre_submit_check():
                    logger.warning("下单前最终门禁检查未通过，中止买入 %s (tier=%d)", symbol, idx + 1)
                    break
                leg_rem = rem
                cid = uuid.uuid4().hex
                place_kw: Dict[str, Any] = {
                    "symbol": symbol,
                    "side": "BUY",
                    "order_type": "LIMIT",
                    "qty": rem,
                    "price": limit_px,
                    "time_in_force": "DAY",
                    "trading_session": session,
                }
                try:
                    p_params = inspect.signature(self._place_equity_order).parameters
                    if "order_step" in p_params:
                        place_kw["order_step"] = step_d
                    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in p_params.values()) or "client_order_id" in p_params:
                        place_kw["client_order_id"] = cid
                except Exception:
                    pass
                intent = {
                    "symbol": symbol, "engine": engine, "order_id": "", "client_order_id": cid,
                    "qty": float(leg_rem), "leg_qty": float(leg_rem), "limit_price": float(limit_px),
                    "reserved_notional": round(float(rem) * float(limit_px), 6),
                    "status": "SUBMITTING", "recorded_filled_qty": 0.0,
                }
                if filled_total > 0:
                    intent.update(prior_filled_qty=float(filled_total), prior_fill_price=float(weighted_notional / filled_total_d))
                if prev_settled_cid:
                    intent["replace_key"] = prev_settled_cid
                if on_order_submitted is not None:
                    # 登记失败必须在发单前退出，不能被发送异常处理误认成在途单。
                    on_order_submitted(dict(intent))
                    # 后续补写交易所订单号时只更新本档，不能再次替换。
                    intent.pop("replace_key", None)
                    prev_settled_cid = None
            except Exception as exc:
                if idx == 0 or filled_total <= 0:
                    raise
                logger.warning("%s 第二档买入准备失败，中止补单并保留已成交 %s 股: %s", symbol, filled_total, exc)
                break
            try:
                oid = self._place_equity_order(**place_kw)
            except Exception as exc:
                if getattr(exc, "_from_disclaimer", False) or (
                    isinstance(exc, BinanceAPIError)
                    and 400 <= int(getattr(exc, "http_status", 0) or 0) < 500
                    and not self._is_unknown_outcome_api_error(exc)
                ):
                    if on_order_submitted is not None:
                        try:
                            on_order_submitted({
                                **intent, "order_id": "", "qty": 0.0, "reserved_notional": 0.0,
                                "status": "REJECTED", "rejected_unsubmitted": True,
                            })
                        except Exception as save_exc:
                            logger.warning("%s 买单 %s 明确拒单证据写入失败: %s", symbol, cid, save_exc)
                    if on_order_settled is not None:
                        on_order_settled(cid)
                    if filled_total > 0:
                        break
                    raise
                return ExecutionResult(
                    success=False, symbol=symbol, action="EQUITY_OPEN_PENDING_UNKNOWN",
                    order_id="", requested_qty=target_qty, order_status="SUBMIT_UNKNOWN",
                    unresolved_qty=float(rem), unresolved_notional=intent["reserved_notional"],
                    client_order_id=cid, filled_qty=filled_total, last_order_filled_qty=0.0,
                    avg_price=float(weighted_notional / filled_total_d) if filled_total else 0.0,
                    sl_order_id="CLIENT_GUARD" if filled_total else "",
                    message=f"[美股现货] 买单发送结果未知({symbol}, {cid})，保留预留等待核查: {exc}",
                )
            last_oid = oid
            last_cid = cid
            if on_order_submitted is not None:
                try:
                    on_order_submitted({**intent, "order_id": str(oid), "status": "NEW"})
                except Exception as exc:
                    logger.warning("买单已发送，更新订单号失败(%s, %s): %s", symbol, oid, exc)
            st, fq, apx = self._poll_order_detail(oid, timeout_sec=10.0)
            st_final = str(st or "").upper()
            missing_partial = st_final == "PARTIALLY_FILLED" and fq <= 1e-8
            if st_final != "FILLED":
                try:
                    self._cancel_order(oid)
                except Exception as exc:
                    logger.warning("买单 %s 撤单异常，继续复查: %s", oid, exc)
                try:
                    st_after, fq_after, apx_after = self._poll_order_detail(oid, timeout_sec=2.0)
                except Exception as exc:
                    logger.warning("买单 %s 撤单复查异常，保留已确认成交 %s 股（无量部分成交=%s）: %s",
                                   oid, fq, missing_partial, exc)
                    st_final = "PARTIALLY_FILLED" if missing_partial else "UNKNOWN"
                else:
                    st_final = str(st_after or "").upper()
                    if _invalid_terminal_qty(st_final, fq_after, fq) or (
                        missing_partial
                        and st_final in ("FILLED", "CANCELED", "REJECTED", "EXPIRED")
                        and fq_after <= 1e-8
                    ):
                        logger.warning("买单 %s 撤单复查忽略终态 %s，成交量 %s 不可信，已观测 %s 股（无量部分成交=%s）",
                                       oid, st_final, fq_after, fq, missing_partial)
                        st_final = "PARTIALLY_FILLED" if (fq > 1e-8 or missing_partial) else "UNKNOWN"
                    else:
                        if missing_partial and st_final not in ("FILLED", "CANCELED", "REJECTED", "EXPIRED") and fq_after <= 1e-8:
                            st_final = "PARTIALLY_FILLED"
                        if fq_after >= fq:
                            if apx_after > 0:
                                apx = apx_after
                            fq = fq_after
            cached = self.__dict__.setdefault("_last_polled_fill_decimal", {}).pop(str(oid), None)
            fq_d = Decimal(str(fq))
            if cached is not None and float(cached) == fq:
                fq_d = cached
            elif fq_d.is_finite() and fq_d > leg_rem and float(leg_rem) == fq:
                # 无原始回报的旧接口可能把精确委托量向上舍入到同一个浮点数。
                fq_d = leg_rem
            if fq <= 0 and st_final not in ("CANCELED", "REJECTED", "EXPIRED"):
                delta_q = wallet_increase() - filled_total_d
                if delta_q >= Decimal(str(spec.min_qty)):
                    fq_d = _floor_decimal(min(leg_rem, delta_q), step_d)
                    apx = limit_px
                    logger.warning("订单详情未返回成交但资金钱包已到账 %s %.9f 股，按钱包差额登记防重买", symbol, fq_d)
            fq_d = _normalize_buy_fill_decimal(symbol, fq_d, leg_rem)
            fq = float(fq_d)
            if fq > 0:
                filled_total_d += fq_d
                filled_total = float(filled_total_d)
                weighted_notional += fq_d * Decimal(str(apx if apx > 0 else limit_px))
            # B09: 严禁在一档订单未确认终态（如撤单超时仍为 NEW/PARTIALLY_FILLED/UNKNOWN）时继续补发二档，且必须保留未决敞口
            if st_final not in ("FILLED", "CANCELED", "REJECTED", "EXPIRED"):
                # 数量已报满也必须等订单终态，不能用余量决定是否解除防重。
                unresolved_qty = max(0.0, float(leg_rem - fq_d))
                unresolved_notional = round(unresolved_qty * float(limit_px), 6)
                unresolved_status = st_final or "UNKNOWN"
                unresolved_cid = cid
                logger.warning(
                    "美股现货买入 %s 订单 %s 撤单后仍非确定终态(status=%s, 未决=%.4f股/%.2fU)，中止二档并保留组合预算预留",
                    symbol,
                    oid,
                    st_final,
                    unresolved_qty,
                    unresolved_notional,
                )
                break
            if idx == 0 and filled_total < target_qty * 0.99 and on_order_submitted is not None:
                # 首档成交随下一档意图原子交接。若预算或门禁阻止重试，循环后再清理。
                prev_settled_cid = cid
            elif on_order_settled is not None:
                on_order_settled(cid)
            if filled_total >= target_qty * 0.99:
                break

        if prev_settled_cid and on_order_settled is not None:
            on_order_settled(prev_settled_cid)

        if filled_total < spec.min_qty:
            if unresolved_status:
                return ExecutionResult(
                    success=False,
                    symbol=symbol,
                    action="EQUITY_OPEN_PENDING_UNKNOWN",
                    order_id=last_oid,
                    requested_qty=target_qty,
                    order_status=unresolved_status,
                    unresolved_qty=unresolved_qty,
                    unresolved_notional=unresolved_notional,
                    client_order_id=unresolved_cid or last_cid,
                    last_order_filled_qty=float(fq),
                    message=f"[美股现货] 保护性限价买单未成交且撤单未确认终态({unresolved_status}, {symbol})",
                )
            return ExecutionResult(
                success=False,
                symbol=symbol,
                action="EQUITY_OPEN_UNFILLED",
                order_id=last_oid,
                requested_qty=target_qty,
                order_status="CANCELED",
                client_order_id=last_cid,
                message=f"[美股现货] 保护性限价买单未成交 ({symbol})",
            )

        avg_entry = float(weighted_notional / filled_total_d)
        tp_oid = ""
        if engine == "B":
            tp_px = round(avg_entry + pull_tp_r * (avg_entry - initial_sl), 2)
            try:
                tp_oid = self._place_equity_order(
                    symbol=symbol,
                    side="SELL",
                    order_type="LIMIT",
                    qty=_floor_decimal(filled_total_d, step_d),
                    order_step=step_d,
                    price=tp_px,
                    time_in_force="GTC",
                    trading_session="24H",
                )
            except Exception as exc:
                logger.warning("引擎 B 现货原生 GTC 止盈挂单失败 %s: %s", symbol, exc)

        return ExecutionResult(
            success=True,
            symbol=symbol,
            action="EQUITY_OPEN",
            filled_qty=filled_total,
            avg_price=avg_entry,
            order_id=last_oid,
            sl_order_id="CLIENT_GUARD",
            tp_order_id=tp_oid,
            is_partial=bool(unresolved_status),
            requested_qty=target_qty,
            order_status=unresolved_status or "FILLED",
            unresolved_qty=unresolved_qty,
            unresolved_notional=unresolved_notional,
            client_order_id=unresolved_cid or last_cid,
            last_order_filled_qty=float(fq) if unresolved_status else None,
            message=f"[美股现货] 成交 {filled_total:.4f} 股 @ {avg_entry:.2f}（tokenize=false，客户端止损守护 {initial_sl:.2f}）",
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
    ) -> ExecutionResult:
        try:
            bid1, _ = self.get_book_ticker(symbol)
        except Exception:
            bid1 = 0.0
        if bid1 > 0 and bid1 <= new_sl:
            close_res = self.close_position_protective(symbol, pos_qty, spec)
            res = ExecutionResult(
                success=close_res.success,
                symbol=symbol,
                action="TRAIL_BREACHED_CLOSE",
                filled_qty=close_res.filled_qty,
                avg_price=close_res.avg_price,
                is_partial=close_res.is_partial,
                requested_qty=close_res.requested_qty,
                order_id=close_res.order_id,
                client_order_id=close_res.client_order_id,
                order_status=close_res.order_status,
                unresolved_qty=close_res.unresolved_qty,
                last_order_filled_qty=close_res.last_order_filled_qty,
                message=f"[美股现货] 实时买一价 {bid1:.2f} 已破新止损 {new_sl:.2f}，立即平仓 ({close_res.message})",
            )
            res._protect_remainder = getattr(close_res, "_protect_remainder", False)
            return res
        return ExecutionResult(
            success=True,
            symbol=symbol,
            action="CLIENT_SL_UPDATED",
            sl_order_id="CLIENT_GUARD",
            message=f"[美股现货] 客户端止损守护线已更新至 {new_sl:.2f}",
        )

    def close_position_protective(
        self,
        symbol: str,
        pos_qty: float,
        spec: ContractSpec,
        exit_slippage_pct: float = 0.0015,
    ) -> ExecutionResult:
        eff_step_d = _effective_order_step(spec)
        orig_target_d = _floor_decimal(Decimal(str(pos_qty)), eff_step_d)
        orig_target_qty = float(orig_target_d)
        target_qty = orig_target_d
        ext_locked_d = Decimal(0)
        cancel_unconfirmed = False
        filled = cost = 0.0
        oid = cid = status = ""
        last_fill = 0.0
        bid = submitted_qty = 0.0
        balance_note = ""

        def result(action: str, message: str, unresolved: float = 0.0) -> ExecutionResult:
            pending = action in ("EQUITY_CLOSE_PENDING_CANCEL", "EQUITY_CLOSE_PENDING_UNKNOWN")
            orig_rem = max(0.0, float(orig_target_d - Decimal(str(filled))))
            protect_remainder = bool(ext_locked_d > Decimal("1e-7") or (cancel_unconfirmed and orig_rem > 1e-7))
            res = ExecutionResult(
                success=filled > 0, symbol=symbol, action=action, filled_qty=filled,
                avg_price=cost / filled if filled else 0.0, requested_qty=orig_target_qty,
                order_id=oid, client_order_id=cid, order_status=status,
                is_partial=(pending or protect_remainder
                            or (filled > 0 and self._is_tradable_rem(orig_rem, bid, spec))),
                unresolved_qty=max(0.0, float(unresolved)), last_order_filled_qty=last_fill,
                message=(f"[美股现货] {message}，已成交 {filled:.9f}/{orig_target_qty:.9f} 股"
                         f"，当前目标 {target_qty:.9f} 股，本档委托 {submitted_qty:.9f} 股{balance_note}"),
            )
            res._protect_remainder = protect_remainder
            return res

        def rejected(reason: str) -> ExecutionResult:
            nonlocal status
            status = "REJECTED"
            logger.warning("%s 卖出中止: %s", symbol, reason)
            return result("EQUITY_CLOSE_REJECTED", reason)

        if target_qty < Decimal(str(spec.min_qty)):
            return result("EQUITY_CLOSE_SKIP", "平仓数量低于最小下单量")
        try:
            cancel_unconfirmed = self.cancel_all_orders(symbol) is False
        except Exception as exc:
            return rejected(f"发单前核查失败: {exc}")
        bal = self._get_funding_symbol_balance(symbol, fast=True)
        baseline_found = bal is not None and bal[2]
        baseline_qty = bal[0] + bal[1] if baseline_found else Decimal(0)
        baseline_filled = Decimal("0")
        if bal is not None and bal[2]:
            free_d, locked_d, _ = bal
            ext_locked_d = max(ext_locked_d, locked_d)
            balance_note = f"，资金钱包可用 {free_d:.9f} 股，锁定 {locked_d:.9f} 股"
            if free_d <= 0:
                locked_note = f"，仍有锁定股数 {locked_d:.9f}" if locked_d > 0 else ""
                return rejected("资金钱包可用股数为 0" + locked_note)
            if free_d < target_qty:
                clamped_d = _floor_decimal(free_d, eff_step_d)
                logger.warning("%s 卖前缩量，原目标 %.9f，可用 %.9f，截断 %.9f，锁定 %.9f",
                               symbol, orig_target_qty, free_d, clamped_d, locked_d)
                target_qty = clamped_d
                if target_qty < Decimal(str(spec.min_qty)):
                    return rejected("资金钱包可用股数截断后低于最小下单量")

        terminal = ("FILLED", "CANCELED", "REJECTED", "EXPIRED")
        action = "EQUITY_CLOSE_LIMIT"
        for leg in range(2):
            remaining_d = max(Decimal("0"), target_qty - Decimal(str(filled)))
            rem = _floor_decimal(remaining_d, eff_step_d)
            if rem < Decimal(str(spec.min_qty)) or (leg and not self._is_tradable_rem(rem, bid, spec)):
                break
            try:
                rth = is_nyse_rth_now()
                market = bool(leg and rth)
                if not rth:
                    if spec.overnight_supported is False:
                        return rejected("标的不支持夜盘，待正盘卖出")
                    if spec.fractionable_eh is False:
                        rem = _floor_decimal(Decimal(math.floor(rem)), _common_step(eff_step_d, Decimal(1)))
                        if rem < 1:
                            if filled > 0:
                                break
                            return rejected("夜盘不支持碎股，待正盘卖出")
                bid, _ = self.get_book_ticker(symbol)
                slip = exit_slippage_pct if rth else (0.015 if leg else max(exit_slippage_pct, 0.005))
                limit_px = round(bid * (1.0 - slip), 2)
                if not math.isfinite(bid) or bid <= 0 or (not market and limit_px <= 0):
                    return rejected("盘口或限价无效")
                if not self._is_tradable_rem(rem, bid, spec):
                    return rejected("低于最小数量或名义金额")
            except Exception as exc:
                return rejected(f"发单前行情异常: {exc}")

            leg_balance_retried = False
            while True:
                cid, oid, last_fill = uuid.uuid4().hex, "", 0.0
                submitted_qty = rem
                try:
                    oid = self._place_equity_order(
                        symbol=symbol, side="SELL", order_type="MARKET" if market else "LIMIT",
                        qty=rem, order_step=eff_step_d, price=None if market else limit_px, time_in_force="DAY",
                        trading_session="RTH" if rth else "24H", client_order_id=cid,
                    )
                    break
                except Exception as exc:
                    if getattr(exc, "_from_disclaimer", False):
                        return rejected(f"协议签署失败，未再次下单: {exc}")
                    definite = (isinstance(exc, BinanceAPIError) and 400 <= int(exc.http_status or 0) < 500
                                and not self._is_unknown_outcome_api_error(exc))
                    if not definite:
                        status = "SUBMIT_UNKNOWN"
                        return result("EQUITY_CLOSE_PENDING_UNKNOWN", f"卖单发送结果未知({cid}): {exc}", rem)
                    if leg_balance_retried or int(exc.code) != 486405:
                        return rejected(str(exc))
                    retry_bal = self._get_funding_symbol_balance(symbol, fast=True)
                    if retry_bal is not None:
                        ext_locked_d = max(ext_locked_d, retry_bal[1])
                    if retry_bal is None or not retry_bal[2] or retry_bal[0] <= 0:
                        return rejected(str(exc))
                    retry_d = _floor_decimal(min(rem, retry_bal[0]), eff_step_d)
                    if not rth and spec.fractionable_eh is False:
                        retry_d = _floor_decimal(Decimal(math.floor(retry_d)), _common_step(eff_step_d, Decimal(1)))
                    if not self._is_tradable_rem(retry_d, bid, spec) or retry_d >= rem:
                        return rejected(f"{exc}，重查后无合法缩量委托")
                    # 仅补发后新发生的扣减可记入本档，保留前档成交和成本。
                    baseline_found = True
                    baseline_qty = retry_bal[0] + retry_bal[1]
                    baseline_filled = Decimal(str(filled))
                    balance_note = f"，重查可用 {retry_bal[0]:.9f} 股，锁定 {retry_bal[1]:.9f} 股"
                    logger.warning("%s 第%d档 486405，委托 %.9f 缩至 %.9f 股%s",
                                   symbol, leg + 1, rem, retry_d, balance_note)
                    rem = retry_d
                    target_qty = baseline_filled + rem
                    leg_balance_retried = True

            action = ("EQUITY_CLOSE_MARKET_FALLBACK" if market else
                      "EQUITY_CLOSE_LIMIT" if rth else "EQUITY_CLOSE_EXTENDED")
            status, px = "UNKNOWN", 0.0
            try:
                st, last_fill, px = self._poll_order_detail(oid, timeout_sec=10.0)
                status = str(st or "UNKNOWN").upper()
                if not market and status not in terminal:
                    self._cancel_order(oid)
                    st, fq, apx = self._poll_order_detail(oid, timeout_sec=2.0)
                    status = str(st or "UNKNOWN").upper()
                    if fq >= last_fill and apx > 0:
                        px = apx
                    last_fill = max(last_fill, fq)
            except Exception as exc:
                status = "UNKNOWN"
                logger.warning("%s 卖单 %s 终态待查: %s", symbol, oid, exc)

            # 卖前缺行也要复核外部锁仓，只有基线可信时才能补记本档成交。
            if (rem - Decimal(str(last_fill))) > _ORDER_GRID:
                cur_bal = self._get_funding_symbol_balance(symbol, fast=True)
                if cur_bal is not None and cur_bal[2]:
                    order_locked = max(Decimal(0), rem - Decimal(str(last_fill))) if status not in terminal else Decimal(0)
                    ext_locked_d = max(ext_locked_d, cur_bal[1] - order_locked)
                    if baseline_found:
                        current = cur_bal[0] + cur_bal[1]
                        zero_terminal = status in ("CANCELED", "REJECTED", "EXPIRED") and last_fill == 0
                        sold_d = Decimal(0) if zero_terminal else min(
                            rem, max(Decimal("0"), baseline_qty - current - (Decimal(str(filled)) - baseline_filled)),
                        )
                        if sold_d - Decimal(str(last_fill)) >= max(Decimal(str(spec.min_qty)), _ORDER_GRID):
                            last_fill = float(sold_d)
            filled = float(Decimal(str(filled)) + Decimal(str(last_fill)))
            cost += last_fill * (px if px > 0 else (bid if market else limit_px))
            if status not in terminal:
                return result("EQUITY_CLOSE_PENDING_CANCEL", f"卖单 {oid} 终态未确认({status})",
                              float(Decimal(str(rem)) - Decimal(str(last_fill))))
        return result(action, "保护性平仓")

    def cancel_all_orders(self, symbol: str) -> bool:
        try:
            orders = self.get_open_orders(symbol)
        except Exception as exc:
            logger.warning("查询待撤挂单失败 %s: %s", symbol, exc)
            return False
        pending = {str(o["orderId"]) for o in orders if o.get("orderId")}
        for oid in pending:
            self._cancel_order(oid)
        deadline = time.monotonic() + 2.0
        while pending and time.monotonic() < deadline:
            for oid in list(pending):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    row = self._signed_request(
                        "GET", "/sapi/v1/equity/order/detail", {"orderId": oid},
                        timeout_override=remaining, max_attempts_override=1,
                    )
                    if str(row.get("status")).upper() in ("FILLED", "CANCELED", "EXPIRED", "REJECTED"):
                        pending.remove(oid)
                except Exception as exc:
                    logger.warning("%s 撤单确认失败: %s", oid, exc)
            if pending:
                time.sleep(max(0.0, min(0.2, deadline - time.monotonic())))
        if pending:
            logger.warning("%s 撤单未确认: %s", symbol, pending)
        return not pending and all(o.get("orderId") for o in orders)
