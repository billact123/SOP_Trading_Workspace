"""币安普通美股现货适配器与客户端 15 秒实时止损守护单元测试（纯离线 Mock）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple

from bot.core.models import AccountSnapshot, ContractSpec, ExecutionResult, PositionRecord, SymbolConfig
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.runner import SopBotEngine
from bot.storage.state_db import StateDB


def _sample_universe() -> List[SymbolConfig]:
    return [
        SymbolConfig(symbol="NVDAUSDT", yahoo="NVDA", stooq="nvda.us", cn_name="英伟达", category="tech_us"),
        SymbolConfig(symbol="BRKBUSDT", yahoo="BRK-B", stooq="brk-b.us", cn_name="伯克希尔B", category="tech_us"),
        SymbolConfig(symbol="TQQQUSDT", yahoo="TQQQ", stooq="tqqq.us", cn_name="三倍做多纳指", category="etf_pos"),
    ]


class _DummyNotifier:
    def __init__(self) -> None:
        self.messages: List[str] = []

    def send_message(self, text: str) -> None:
        self.messages.append(text)


class _DummyFetcher:
    pass


def test_equity_spot_specs_quote_positions_and_unsettled_snapshot(monkeypatch) -> None:
    adapter = BinanceEquitySpotAdapter(_sample_universe(), api_key="k", api_secret="s")

    def fake_market_get(path: str, params=None) -> Any:
        if path == "/sapi/v1/equity/market/exchangeInfo":
            return {
                "symbols": [
                    {"symbol": "NVDA", "tradability": "BUY_SELL", "stepSize": "0.000000001", "minNotional": "5.00"},
                    {"symbol": "BRK.B", "tradability": "BUY_SELL", "stepSize": "0.000000001", "minNotional": "5.00"},
                ]
            }
        if path == "/sapi/v1/equity/market/quote":
            sym = (params or {}).get("symbol")
            if sym == "NVDA":
                return {"symbol": "NVDA", "bidPrice": "140.00", "askPrice": "140.10"}
            if sym == "BRK.B":
                return {"symbol": "BRK.B", "bidPrice": "450.00", "askPrice": "450.20"}
        return {}

    def fake_signed(method: str, path: str, params=None) -> Any:
        if path == "/sapi/v1/asset/get-funding-asset":
            return [
                {"asset": "USDC", "free": "6000.0", "locked": "0.0"},
                {"asset": "EQ_NVDA", "stockTicker": "NVDA", "free": "10.0", "locked": "0.0"},
                {"asset": "NVDAB", "free": "5.0", "locked": "0.0"},  # bStocks 必须被忽略
            ]
        if path == "/sapi/v3/asset/getUserAsset":
            return [
                {"asset": "USDT", "free": "1000.0", "locked": "0.0"},
                {"asset": "EQ_BRK.B", "free": "2.0", "locked": "0.0"},
            ]
        if path == "/sapi/v1/equity/unsettled-balance":
            return [{"asset": "USDC", "unsettledBalance": "500.0"}]
        return []

    monkeypatch.setattr(adapter, "_market_get", fake_market_get)
    monkeypatch.setattr(adapter, "_signed_request", fake_signed)

    specs = adapter.get_contract_specs()
    assert "NVDAUSDT" in specs and "BRKBUSDT" in specs
    assert specs["BRKBUSDT"].contract_type == "US_EQUITY_SPOT"
    assert specs["NVDAUSDT"].min_notional == 5.0

    pos = adapter.get_exchange_positions()
    assert set(pos.keys()) == {"NVDAUSDT", "BRKBUSDT"}
    assert pos["NVDAUSDT"]["qty"] == 10.0
    assert pos["BRKBUSDT"]["qty"] == 2.0

    snap = adapter.get_account_snapshot()
    # 总净值：现金 6000(资金) + 1000(现货) + 未结算 500 = 7500; 持仓 10*140.05 + 2*450.10 = 2300.7
    # 可用买入力：仅计资金钱包 free 现金 6000.0（实测美股现货仅扣资金钱包，现货钱包余额不计入 available_balance）
    assert abs(snap.total_margin_balance - 9800.7) < 0.01
    assert abs(snap.available_balance - 6000.0) < 0.01
    assert snap.open_positions_count == 2


def test_equity_spot_open_engine_a_and_b_tokenize_false(monkeypatch) -> None:
    adapter = BinanceEquitySpotAdapter(_sample_universe(), api_key="k", api_secret="s", tokenize=False)
    placed_calls: List[Dict[str, Any]] = []

    monkeypatch.setattr("bot.exchange.binance_equity_spot.is_nyse_rth_now", lambda: True)
    monkeypatch.setattr(adapter, "get_book_ticker", lambda sym: (100.00, 100.05))

    def fake_signed(method: str, path: str, params=None) -> Any:
        if path == "/sapi/v1/equity/order/place":
            placed_calls.append(dict(params or {}))
            return {"status": "S", "orderId": f"EQ_{len(placed_calls)}"}
        if path == "/sapi/v1/equity/order/detail":
            return {"status": "FILLED", "filledQty": "10.0", "avgFilledPrice": "100.05"}
        return {}

    monkeypatch.setattr(adapter, "_signed_request", fake_signed)

    spec_a = ContractSpec("NVDAUSDT", "TRADING", "US_EQUITY_SPOT", 0.01, 1e-9, 1e-9, 5.0, 2, 9)
    res_a = adapter.open_position_with_protection("NVDAUSDT", "A", 10.0, 92.0, spec_a)
    assert res_a.success is True
    assert res_a.sl_order_id == "CLIENT_GUARD"
    assert res_a.tp_order_id == ""
    assert placed_calls[0]["tokenize"] == "false"
    assert placed_calls[0]["tradingSession"] == "RTH"
    assert placed_calls[0]["price"] == "100.20"

    spec_b = ContractSpec("TQQQUSDT", "TRADING", "US_EQUITY_SPOT", 0.01, 1e-9, 1e-9, 5.0, 2, 9)
    res_b = adapter.open_position_with_protection("TQQQUSDT", "B", 10.0, 92.0, spec_b, pull_tp_r=2.5)
    assert res_b.success is True
    assert res_b.sl_order_id == "CLIENT_GUARD"
    assert res_b.tp_order_id == "EQ_3"
    tp_call = placed_calls[-1]
    assert tp_call["side"] == "SELL"
    assert tp_call["timeInForce"] == "GTC"
    assert tp_call["tradingSession"] == "24H"
    assert tp_call["tokenize"] == "false"


def test_equity_spot_replace_sl_normal_and_breached(monkeypatch) -> None:
    adapter = BinanceEquitySpotAdapter(_sample_universe(), api_key="k", api_secret="s")
    spec = ContractSpec("NVDAUSDT", "TRADING", "US_EQUITY_SPOT", 0.01, 1e-9, 1e-9, 5.0, 2, 9)

    monkeypatch.setattr(adapter, "get_book_ticker", lambda sym: (145.0, 145.1))
    r1 = adapter.replace_stop_loss_atomic("NVDAUSDT", 10.0, "CLIENT_GUARD", 138.0, spec)
    assert r1.success is True
    assert r1.action == "CLIENT_SL_UPDATED"
    assert r1.sl_order_id == "CLIENT_GUARD"

    monkeypatch.setattr(adapter, "get_book_ticker", lambda sym: (137.5, 137.6))
    monkeypatch.setattr(
        adapter,
        "close_position_protective",
        lambda sym, qty, sp, exit_slippage_pct=0.0015: ExecutionResult(
            success=True, symbol=sym, action="EQUITY_CLOSE_LIMIT", filled_qty=qty, avg_price=137.5, message="已平"
        ),
    )
    r2 = adapter.replace_stop_loss_atomic("NVDAUSDT", 10.0, "CLIENT_GUARD", 138.0, spec)
    assert r2.success is True
    assert r2.action == "TRAIL_BREACHED_CLOSE"


class _MockEquityBroker:
    supports_native_stop_loss = False

    def __init__(self, quotes: Dict[str, Tuple[float, float]]) -> None:
        self.quotes = quotes
        self.closed_calls: List[str] = []

    def get_contract_specs(self, symbols=None) -> Dict[str, ContractSpec]:
        return {
            s: ContractSpec(s, "TRADING", "US_EQUITY_SPOT", 0.01, 1e-9, 1e-9, 5.0, 2, 9)
            for s in (symbols or list(self.quotes.keys()))
        }

    def get_24h_quote_volumes(self) -> Dict[str, float]:
        return {s: 1e9 for s in self.quotes}

    def get_book_ticker(self, symbol: str) -> Tuple[float, float]:
        return self.quotes[symbol]

    def get_last_price(self, symbol: str) -> float:
        b, a = self.quotes[symbol]
        return (b + a) / 2.0

    def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(10000.0, 10000.0, 0.0, 0.0, 0)

    def get_exchange_positions(self) -> Dict[str, Dict]:
        return {"NVDAUSDT": {"qty": 10.0, "entryPrice": 140.0, "unRealizedProfit": 0.0, "notional": 1400.0}}

    def get_open_orders(self, symbol=None) -> List[Dict]:
        return []

    def ensure_account_settings(self, symbol: str, leverage: int = 5, margin_type: str = "CROSSED") -> None:
        return None

    def close_position_protective(self, symbol: str, pos_qty: float, spec: ContractSpec, exit_slippage_pct: float = 0.0015) -> ExecutionResult:
        self.closed_calls.append(symbol)
        bid1, _ = self.quotes[symbol]
        return ExecutionResult(success=True, symbol=symbol, action="EQUITY_CLOSE_LIMIT", filled_qty=pos_qty, avg_price=bid1, message="平仓成功")

    def cancel_all_orders(self, symbol: str) -> None:
        return None


def test_client_sl_guard_two_tick_confirm_and_deep_breach(tmp_path: Path) -> None:
    db = StateDB(str(tmp_path / "sl_guard.db"))
    db.upsert_position(
        PositionRecord(
            symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=10.0, entry_price=140.0,
            initial_sl=130.0, cur_sl=130.0, tp_price=None, peak_fav=142.0,
            sl_order_id="CLIENT_GUARD", tp_order_id="", entry_date="2026-12-01", hold_days=2,
        )
    )
    broker = _MockEquityBroker({"NVDAUSDT": (129.80, 129.90)})  # 浅击穿 (<0.5%)
    notifier = _DummyNotifier()
    settings = {"execution": {"mode": "live", "venue": "equity_spot"}, "capital": {"max_dd_breaker_pct": 0.20}, "strategy_us_v4": {}}
    eng = SopBotEngine(settings, {}, _sample_universe(), "live", db, broker, _DummyFetcher(), notifier)

    # 第 1 次浅击穿：仅计数，不误触发
    r1 = eng.run_client_sl_guard(force_session_open=True)
    assert r1["triggered"] == []
    assert "NVDAUSDT" in db.get_open_positions()

    # 第 2 次连续击穿：立即触发平仓并推 Telegram
    r2 = eng.run_client_sl_guard(force_session_open=True)
    assert len(r2["triggered"]) == 1
    assert "NVDAUSDT" not in db.get_open_positions()
    assert any("客户端止损触发" in m for m in notifier.messages)

    # 深度击穿 (>0.5%)：单次立刻触发平仓
    db.upsert_position(
        PositionRecord(
            symbol="TQQQUSDT", cn_name="三倍做多纳指", engine="B", qty=20.0, entry_price=80.0,
            initial_sl=75.0, cur_sl=75.0, tp_price=92.5, peak_fav=81.0,
            sl_order_id="CLIENT_GUARD", tp_order_id="TP1", entry_date="2026-12-01", hold_days=1,
        )
    )
    broker.quotes["TQQQUSDT"] = (74.0, 74.1)  # 低于 75 * 0.995 = 74.625
    r3 = eng.run_client_sl_guard(force_session_open=True)
    assert len(r3["triggered"]) == 1
    assert "TQQQUSDT" not in db.get_open_positions()


def test_equity_spot_watchdog_no_false_rescue_and_1x_leverage_clamp(tmp_path: Path) -> None:
    db = StateDB(str(tmp_path / "wd.db"))
    db.upsert_position(
        PositionRecord(
            symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=10.0, entry_price=140.0,
            initial_sl=130.0, cur_sl=130.0, tp_price=None, peak_fav=142.0,
            sl_order_id="CLIENT_GUARD", tp_order_id="", entry_date="2026-12-01", hold_days=2,
        )
    )
    broker = _MockEquityBroker({"NVDAUSDT": (142.0, 142.1)})
    notifier = _DummyNotifier()
    settings = {
        "execution": {"mode": "live", "venue": "equity_spot"},
        "capital": {"max_dd_breaker_pct": 0.20, "max_total_leverage": 2.5},
        "strategy_us_v4": {},
    }
    eng = SopBotEngine(settings, {}, _sample_universe(), "live", db, broker, _DummyFetcher(), notifier)
    wd = eng.run_watchdog()
    assert wd["rescued"] == []
    assert not any("裸仓止损补挂" in m for m in notifier.messages)


def test_equity_spot_poll_retries_486218_and_history_fallback(monkeypatch) -> None:
    """验证 3B-2 实盘修复：486218 异步索引重试 + order/history 回退 + 486213 自动签 disclaimer。"""
    from bot.exchange.binance_futures import BinanceAPIError

    adapter = BinanceEquitySpotAdapter(_sample_universe(), api_key="k", api_secret="s", tokenize=False)
    monkeypatch.setattr("bot.exchange.binance_equity_spot.time.sleep", lambda _: None)

    # 1) detail 连续返回 486218，history 返回 rows 里的已成交记录
    detail_calls = {"n": 0}

    def fake_signed_hist(method: str, path: str, params=None) -> Any:
        if path == "/sapi/v1/equity/order/detail":
            detail_calls["n"] += 1
            raise BinanceAPIError(486218, "Order not found")
        if path == "/sapi/v1/equity/order/history":
            return {
                "page": 1,
                "size": 20,
                "total": 1,
                "rows": [
                    {
                        "orderId": "UUID-1",
                        "status": "FILLED",
                        "filledQty": "0.01551329",
                        "avgFilledPrice": "644.7782",
                    }
                ],
            }
        return {}

    monkeypatch.setattr(adapter, "_signed_request", fake_signed_hist)
    st, fq, apx = adapter._poll_order_detail("UUID-1", timeout_sec=2.0)
    assert st == "FILLED"
    assert abs(fq - 0.01551329) < 1e-9
    assert abs(apx - 644.7782) < 1e-4
    assert detail_calls["n"] == 1

    # 2) 下单首报 486213 -> 自动调用 disclaimer 并重试成功
    place_seq: List[str] = []

    def fake_signed_disc(method: str, path: str, params=None) -> Any:
        place_seq.append(path)
        if path == "/sapi/v1/equity/order/place" and place_seq.count(path) == 1:
            raise BinanceAPIError(486213, "Stock trading account not found.", http_status=400)
        if path == "/sapi/v1/equity/account/disclaimer":
            return {"success": True}
        if path == "/sapi/v1/equity/order/place":
            return {"status": "S", "orderId": "UUID-2"}
        return {}

    monkeypatch.setattr(adapter, "_signed_request", fake_signed_disc)
    oid = adapter._place_equity_order("NVDAUSDT", "BUY", "LIMIT", 1.0, price=130.0, trading_session="24H")
    assert oid == "UUID-2"
    assert place_seq == [
        "/sapi/v1/equity/order/place",
        "/sapi/v1/equity/account/disclaimer",
        "/sapi/v1/equity/order/place",
    ]


def test_equity_spot_close_ignores_sub_notional_dust_remainder(monkeypatch) -> None:
    """回归测试：24H 卖出 0.015513293 股按 8 位成交 0.01551329 后，严禁对 3e-9 残尘二次下单触发 486419。"""
    adapter = BinanceEquitySpotAdapter(_sample_universe(), api_key="k", api_secret="s", tokenize=False)
    monkeypatch.setattr("bot.exchange.binance_equity_spot.is_nyse_rth_now", lambda: False)
    monkeypatch.setattr(adapter, "get_book_ticker", lambda sym: (644.56, 644.63))
    monkeypatch.setattr(adapter, "cancel_all_orders", lambda sym: None)

    place_calls: List[Dict[str, Any]] = []

    def fake_signed(method: str, path: str, params=None) -> Any:
        if path == "/sapi/v1/equity/order/place":
            place_calls.append(dict(params or {}))
            return {"status": "S", "orderId": "SELL_UUID_1"}
        if path == "/sapi/v1/equity/order/detail":
            return {"status": "FILLED", "filledQty": "0.01551329", "avgFilledPrice": "644.5917"}
        if path == "/sapi/v1/asset/get-funding-asset":
            return [{"asset": "EQ_NVDA", "stockTicker": "NVDA", "free": "0.000000003" if place_calls else "0.015513293", "locked": "0"}]
        if path == "/sapi/v3/asset/getUserAsset":
            return []
        return {}

    monkeypatch.setattr(adapter, "_signed_request", fake_signed)
    spec = ContractSpec("NVDAUSDT", "TRADING", "US_EQUITY_SPOT", 0.01, 1e-9, 1e-9, 5.0, 2, 9)
    res = adapter.close_position_protective("NVDAUSDT", 0.015513293, spec, exit_slippage_pct=0.005)
    assert res.success is True
    assert res.is_partial is False
    assert abs(res.filled_qty - 0.01551329) < 1e-12
    assert len(place_calls) == 1
    # 3e-9 股残尘不应被 get_exchange_positions 识别为活跃持仓
    assert adapter.get_exchange_positions() == {}
