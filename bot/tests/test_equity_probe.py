"""币安普通美股现货与 bStocks 只读探针单元测试（纯离线 Mock）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from bot.core.models import SymbolConfig
from bot.exchange.binance_equity_probe import BinanceEquityProbe


def _sample_universe() -> List[SymbolConfig]:
    return [
        SymbolConfig(symbol="NVDAUSDT", yahoo="NVDA", stooq="nvda.us", cn_name="英伟达", category="tech_us"),
        SymbolConfig(symbol="BRKBUSDT", yahoo="BRK-B", stooq="brk-b.us", cn_name="伯克希尔B", category="tech_us"),
        SymbolConfig(symbol="TQQQUSDT", yahoo="TQQQ", stooq="tqqq.us", cn_name="三倍做多纳指", category="etf_pos"),
    ]


def test_equity_exchange_info_parsing_and_brkb_mapping(monkeypatch, tmp_path: Path) -> None:
    probe = BinanceEquityProbe(api_key="dummy_key")

    def fake_safe_get(path: str, params=None, signed: bool = False) -> Dict[str, Any]:
        if path == "/sapi/v1/equity/market/exchangeInfo":
            return {
                "ok": True,
                "http_status": 200,
                "data": {
                    "symbols": [
                        {
                            "symbol": "NVDA",
                            "tradability": "BUY_SELL",
                            "overnightSupported": True,
                            "extendedSession": True,
                            "fractionable": True,
                            "fractionableEh": False,
                            "stepSize": "0.000000001",
                            "minQty": "0.000000001",
                            "minNotional": "1.00",
                        },
                        {
                            "symbol": "BRK.B",
                            "tradability": "BUY_SELL",
                            "overnightSupported": False,
                            "extendedSession": True,
                            "fractionable": True,
                            "fractionableEh": False,
                            "stepSize": "0.000000001",
                            "minQty": "0.000000001",
                            "minNotional": "1.00",
                        },
                    ]
                },
            }
        return {"ok": True, "http_status": 200, "data": {"symbols": []}}

    monkeypatch.setattr(probe, "_safe_get", fake_safe_get)
    res = probe.probe_equity_exchange_info(_sample_universe())
    assert res["ok"] is True
    assert res["total"] == 3
    assert res["online"] == 2
    assert res["overnight_supported"] == 1
    assert res["fractionable_count"] == 2
    by_sym = {x["symbol"]: x for x in res["items"]}
    assert by_sym["BRKBUSDT"]["online"] is True
    assert by_sym["BRKBUSDT"]["matched_symbol"] == "BRK.B"
    assert by_sym["TQQQUSDT"]["online"] is False


def test_equity_probe_handles_missing_api_key_gracefully(monkeypatch, tmp_path: Path) -> None:
    probe = BinanceEquityProbe()

    def fake_safe_get(path: str, params=None, signed: bool = False) -> Dict[str, Any]:
        if path == "/sapi/v1/equity/market/exchangeInfo":
            return {"ok": False, "http_status": 401, "error_code": -2014, "error_msg": "API-key format invalid."}
        if path == "/api/v3/exchangeInfo":
            return {
                "ok": True,
                "http_status": 200,
                "data": {"symbols": [{"symbol": "NVDABUSDT", "status": "TRADING", "orderTypes": ["LIMIT", "MARKET", "STOP_LOSS_LIMIT"]}]},
            }
        if path == "/api/v3/ticker/24hr":
            return {"ok": True, "http_status": 200, "data": [{"symbol": "NVDABUSDT", "quoteVolume": "12500000.0"}]}
        return {"ok": False, "http_status": 404, "error_code": 404, "error_msg": "not found"}

    monkeypatch.setattr(probe, "_safe_get", fake_safe_get)
    out_file = tmp_path / "equity_out.json"
    out = probe.run_full_probe(_sample_universe(), out_path=out_file)
    assert out_file.exists()
    assert out["equity_spot"]["ok"] is False
    assert out["equity_spot"]["error_code"] == -2014
    assert out["equity_account_read"]["checked"] is False
    assert out["bstocks_spot"]["ok"] is True
    assert out["bstocks_spot"]["online"] == 1


def test_bstocks_spot_coverage_matching(monkeypatch) -> None:
    probe = BinanceEquityProbe()

    def fake_safe_get(path: str, params=None, signed: bool = False) -> Dict[str, Any]:
        if path == "/api/v3/exchangeInfo":
            return {
                "ok": True,
                "http_status": 200,
                "data": {
                    "symbols": [
                        {"symbol": "NVDABUSDT", "status": "TRADING", "orderTypes": ["LIMIT", "MARKET", "STOP_LOSS_LIMIT"]},
                        {"symbol": "TQQQBUSDC", "status": "BREAK", "orderTypes": ["LIMIT", "MARKET"]},
                    ]
                },
            }
        if path == "/api/v3/ticker/24hr":
            return {
                "ok": True,
                "http_status": 200,
                "data": [{"symbol": "NVDABUSDT", "quoteVolume": "8500000"}],
            }
        return {"ok": True, "http_status": 200, "data": {}}

    monkeypatch.setattr(probe, "_safe_get", fake_safe_get)
    res = probe.probe_bstocks_spot(_sample_universe())
    assert res["ok"] is True
    assert res["online"] == 1
    by_sym = {x["symbol"]: x for x in res["items"]}
    assert by_sym["NVDAUSDT"]["online"] is True
    assert by_sym["NVDAUSDT"]["vol24h_m"] == 8.5
    assert by_sym["TQQQUSDT"]["online"] is False
    assert by_sym["TQQQUSDT"]["status"] == "BREAK"
    assert by_sym["BRKBUSDT"]["online"] is False
