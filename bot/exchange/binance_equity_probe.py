"""币安普通美股现货（/sapi/v1/equity/*）与 bStocks 代币化现货（/api/v3/*）纯只读摸底探针。

安全红线：本模块仅包含只读 GET 请求，严禁调用任何下单/撤单/划转接口。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from bot.core.models import SymbolConfig
from bot.data.calendar_us import now_bjt


class BinanceEquityProbe:
    """币安美股现货与 bStocks 只读探针。"""

    SPOT_BASE_URL = "https://api.binance.com"

    def __init__(
        self,
        api_key: str = "",
        api_secret: str = "",
        proxy_url: str = "",
        timeout_sec: int = 20,
        recv_window: int = 5000,
    ) -> None:
        self.api_key = api_key.strip()
        self.api_secret = api_secret.strip()
        self.timeout_sec = timeout_sec
        self.recv_window = recv_window
        self._time_offset_ms = 0

        self.session = requests.Session()
        if self.api_key:
            self.session.headers.update({"X-MBX-APIKEY": self.api_key})
        if proxy_url:
            self.session.proxies = {"http": proxy_url, "https": proxy_url}

    @staticmethod
    def _normalize_equity_candidates(yahoo_ticker: str) -> List[str]:
        t = yahoo_ticker.strip().upper()
        cands = [t]
        if "-" in t:
            cands.append(t.replace("-", "."))
            cands.append(t.replace("-", ""))
        if "." in t:
            cands.append(t.replace(".", "-"))
            cands.append(t.replace(".", ""))
        # 去重保序
        out: List[str] = []
        for c in cands:
            if c and c not in out:
                out.append(c)
        return out

    @staticmethod
    def _normalize_bstock_candidates(yahoo_ticker: str) -> List[str]:
        base = yahoo_ticker.strip().upper().replace("-", "").replace(".", "")
        return [f"{base}BUSDT", f"{base}BUSDC"]

    def _safe_request(
        self, method: str, path: str, params: Optional[Dict[str, Any]] = None, signed: bool = False
    ) -> Dict[str, Any]:
        payload = dict(params or {})
        if signed:
            payload["recvWindow"] = self.recv_window
            payload["timestamp"] = int(time.time() * 1000) + self._time_offset_ms
            query = urllib.parse.urlencode(payload, doseq=True)
            sig = hmac.new(self.api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
            url = f"{self.SPOT_BASE_URL}{path}?{query}&signature={sig}"
            req_params = None
        else:
            url = f"{self.SPOT_BASE_URL}{path}"
            req_params = payload or None

        try:
            resp = self.session.request(method, url, params=req_params, timeout=self.timeout_sec)
            if not resp.text or not resp.text.strip():
                data: Any = {}
            else:
                try:
                    data = resp.json()
                except Exception:
                    data = {"raw": resp.text[:300]}
            if resp.status_code >= 400:
                code = data.get("code", resp.status_code) if isinstance(data, dict) else resp.status_code
                msg = data.get("msg", resp.text[:200]) if isinstance(data, dict) else str(data)[:200]
                return {"ok": False, "http_status": resp.status_code, "error_code": code, "error_msg": str(msg)}
            return {"ok": True, "http_status": resp.status_code, "data": data}
        except Exception as exc:
            return {"ok": False, "http_status": 0, "error_code": "NETWORK_ERR", "error_msg": str(exc)}

    def _safe_get(self, path: str, params: Optional[Dict[str, Any]] = None, signed: bool = False) -> Dict[str, Any]:
        return self._safe_request("GET", path, params=params, signed=signed)

    def _sync_time(self) -> None:
        res = self._safe_get("/api/v3/time")
        if res.get("ok") and isinstance(res.get("data"), dict) and "serverTime" in res["data"]:
            self._time_offset_ms = int(res["data"]["serverTime"]) - int(time.time() * 1000)

    def probe_equity_exchange_info(self, universe: List[SymbolConfig]) -> Dict[str, Any]:
        """探测普通美股现货 /sapi/v1/equity/market/exchangeInfo 的 34 标的覆盖率与交易规则字段。"""
        res = self._safe_get("/sapi/v1/equity/market/exchangeInfo")
        if not res.get("ok"):
            return {
                "ok": False,
                "http_status": res.get("http_status"),
                "error_code": res.get("error_code"),
                "error_msg": res.get("error_msg"),
                "has_api_key": bool(self.api_key),
                "total": len(universe),
                "online": 0,
                "items": [],
            }

        raw = res["data"]
        sym_list: List[Dict[str, Any]] = []
        if isinstance(raw, list):
            sym_list = [x for x in raw if isinstance(x, dict)]
        elif isinstance(raw, dict):
            if isinstance(raw.get("symbols"), list):
                sym_list = [x for x in raw["symbols"] if isinstance(x, dict)]
            elif isinstance(raw.get("data"), list):
                sym_list = [x for x in raw["data"] if isinstance(x, dict)]

        by_sym: Dict[str, Dict[str, Any]] = {}
        for s in sym_list:
            k = str(s.get("symbol", "")).upper()
            if k:
                by_sym[k] = s

        items: List[Dict[str, Any]] = []
        online_cnt = 0
        overnight_cnt = 0
        frac_cnt = 0
        raw_keys: List[str] = []

        for u in universe:
            matched_obj = None
            matched_key = ""
            for cand in self._normalize_equity_candidates(u.yahoo):
                if cand in by_sym:
                    matched_obj = by_sym[cand]
                    matched_key = cand
                    break

            if not matched_obj:
                items.append(
                    {
                        "symbol": u.symbol,
                        "yahoo": u.yahoo,
                        "cn_name": u.cn_name,
                        "category": u.category,
                        "online": False,
                    }
                )
                continue

            if not raw_keys:
                raw_keys = sorted(list(matched_obj.keys()))
            tradability = str(matched_obj.get("tradability", ""))
            is_online = tradability.upper() in ("BUY_SELL", "TRADING", "")
            if is_online:
                online_cnt += 1
            if bool(matched_obj.get("overnightSupported", False)):
                overnight_cnt += 1
            if bool(matched_obj.get("fractionable", False)):
                frac_cnt += 1

            items.append(
                {
                    "symbol": u.symbol,
                    "yahoo": u.yahoo,
                    "matched_symbol": matched_key,
                    "cn_name": u.cn_name,
                    "category": u.category,
                    "online": is_online,
                    "tradability": tradability,
                    "overnightSupported": bool(matched_obj.get("overnightSupported", False)),
                    "extendedSession": bool(matched_obj.get("extendedSession", False)),
                    "fractionable": bool(matched_obj.get("fractionable", False)),
                    "fractionableEh": bool(matched_obj.get("fractionableEh", False)),
                    "stepSize": matched_obj.get("stepSize"),
                    "minQty": matched_obj.get("minQty"),
                    "minNotional": matched_obj.get("minNotional"),
                    "orderTypes": matched_obj.get("orderTypes"),
                }
            )

        return {
            "ok": True,
            "has_api_key": bool(self.api_key),
            "exchange_total_symbols": len(by_sym),
            "total": len(universe),
            "online": online_cnt,
            "overnight_supported": overnight_cnt,
            "fractionable_count": frac_cnt,
            "sample_raw_keys": raw_keys,
            "items": items,
        }

    def probe_equity_account_read(self) -> Dict[str, Any]:
        """若已配置 API Key + Secret，则只读测试 /sapi/v1/equity/order/open-orders 权限。"""
        if not self.api_key or not self.api_secret:
            return {
                "checked": False,
                "ok": False,
                "reason": "未配置 BINANCE_API_KEY/SECRET，跳过签名账户权限探测",
            }
        self._sync_time()
        res = self._safe_get("/sapi/v1/equity/order/open-orders", signed=True)
        if not res.get("ok"):
            return {
                "checked": True,
                "ok": False,
                "http_status": res.get("http_status"),
                "error_code": res.get("error_code"),
                "error_msg": res.get("error_msg"),
            }
        data = res.get("data")
        cnt = len(data) if isinstance(data, list) else (len(data.get("data", [])) if isinstance(data, dict) and isinstance(data.get("data"), list) else 0)
        return {
            "checked": True,
            "ok": True,
            "open_orders_count": cnt,
        }

    def probe_bstocks_spot(self, universe: List[SymbolConfig]) -> Dict[str, Any]:
        """公开免密钥探测币安现货 /api/v3/exchangeInfo 中的 bStocks（*BUSDT / *BUSDC）覆盖率与成交额。"""
        ex_res = self._safe_get("/api/v3/exchangeInfo")
        if not ex_res.get("ok"):
            return {
                "ok": False,
                "error_code": ex_res.get("error_code"),
                "error_msg": ex_res.get("error_msg"),
                "total": len(universe),
                "online": 0,
                "items": [],
            }

        sym_list = ex_res["data"].get("symbols", []) if isinstance(ex_res["data"], dict) else []
        by_sym: Dict[str, Dict[str, Any]] = {str(s.get("symbol", "")).upper(): s for s in sym_list if isinstance(s, dict)}

        vol_map: Dict[str, float] = {}
        t_res = self._safe_get("/api/v3/ticker/24hr")
        if t_res.get("ok") and isinstance(t_res.get("data"), list):
            for t in t_res["data"]:
                if isinstance(t, dict) and "symbol" in t:
                    try:
                        vol_map[str(t["symbol"]).upper()] = float(t.get("quoteVolume", 0.0))
                    except Exception:
                        pass

        items: List[Dict[str, Any]] = []
        online_cnt = 0
        for u in universe:
            matched_obj = None
            matched_key = ""
            for cand in self._normalize_bstock_candidates(u.yahoo):
                if cand in by_sym:
                    matched_obj = by_sym[cand]
                    matched_key = cand
                    break

            if not matched_obj:
                items.append({"symbol": u.symbol, "yahoo": u.yahoo, "cn_name": u.cn_name, "online": False})
                continue

            status = str(matched_obj.get("status", ""))
            is_online = status == "TRADING"
            if is_online:
                online_cnt += 1
            items.append(
                {
                    "symbol": u.symbol,
                    "yahoo": u.yahoo,
                    "matched_spot_symbol": matched_key,
                    "cn_name": u.cn_name,
                    "online": is_online,
                    "status": status,
                    "orderTypes": matched_obj.get("orderTypes", []),
                    "vol24h_m": round(vol_map.get(matched_key, 0.0) / 1e6, 2),
                }
            )

        return {
            "ok": True,
            "total": len(universe),
            "online": online_cnt,
            "items": items,
        }

    def probe_equity_quote(self, ticker: str = "NVDA") -> Dict[str, Any]:
        """只读探测普通美股现货实时报价接口 /sapi/v1/equity/market/quote。"""
        res = self._safe_get("/sapi/v1/equity/market/quote", {"symbol": ticker})
        if not res.get("ok"):
            return {
                "ok": False,
                "symbol": ticker,
                "http_status": res.get("http_status"),
                "error_code": res.get("error_code"),
                "error_msg": res.get("error_msg"),
            }
        data = res.get("data")
        if not isinstance(data, dict) or not data.get("bidPrice"):
            return {"ok": True, "symbol": ticker, "market_open_quote": False, "raw": data}
        return {
            "ok": True,
            "symbol": ticker,
            "market_open_quote": True,
            "bidPrice": data.get("bidPrice"),
            "askPrice": data.get("askPrice"),
        }

    def probe_equity_wallets(self) -> Dict[str, Any]:
        """若已配置密钥，只读验证资金账户/现货账户/未结算余额接口可达性。"""
        if not self.api_key or not self.api_secret:
            return {"checked": False, "reason": "未配置密钥，跳过钱包接口探测"}
        self._sync_time()
        f_res = self._safe_request("POST", "/sapi/v1/asset/get-funding-asset", signed=True)
        s_res = self._safe_request("POST", "/sapi/v3/asset/getUserAsset", signed=True)
        u_res = self._safe_request("GET", "/sapi/v1/equity/unsettled-balance", signed=True)

        def _sum_stables(res_obj: Dict[str, Any]) -> Dict[str, float]:
            totals = {"USDC": 0.0, "USDT": 0.0}
            if not res_obj.get("ok") or not isinstance(res_obj.get("data"), list):
                return totals
            for r in res_obj["data"]:
                if isinstance(r, dict):
                    a = str(r.get("asset", "")).upper()
                    if a in totals:
                        totals[a] += float(r.get("free", 0.0) or 0.0) + float(r.get("locked", 0.0) or 0.0)
            return {k: round(v, 4) for k, v in totals.items()}

        return {
            "checked": True,
            "funding_wallet_ok": bool(f_res.get("ok")),
            "funding_stables": _sum_stables(f_res),
            "spot_wallet_ok": bool(s_res.get("ok")),
            "spot_stables": _sum_stables(s_res),
            "unsettled_balance_ok": bool(u_res.get("ok")),
        }

    def run_full_probe(self, universe: List[SymbolConfig], out_path: Optional[Path] = None) -> Dict[str, Any]:
        eq_info = self.probe_equity_exchange_info(universe)
        eq_acc = self.probe_equity_account_read()
        eq_quote = self.probe_equity_quote("NVDA")
        eq_wallets = self.probe_equity_wallets()
        bstocks = self.probe_bstocks_spot(universe)

        out = {
            "inspected_at_bjt": now_bjt().strftime("%Y-%m-%d %H:%M:%S"),
            "equity_spot": eq_info,
            "equity_account_read": eq_acc,
            "equity_quote_sample": eq_quote,
            "equity_wallets": eq_wallets,
            "bstocks_spot": bstocks,
        }
        if out_path is not None:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=2)
        return out
