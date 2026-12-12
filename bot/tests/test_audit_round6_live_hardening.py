"""第六轮现网实盘工程防御补丁（P0-ENG-1、P1-ENG-1..4、P2-1/P2-3）专项回归单元测试。"""

from __future__ import annotations

import csv
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest
import yaml

from bot.core.capital_ledger import sync_capital_and_nav
from bot.core.models import AccountSnapshot, Bar, ContractSpec, ExecutionResult, PositionRecord, SymbolConfig
from bot.core.strategy_us_v3b import StrategyUsV4
from bot.crypto_runner import CryptoBotEngine
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.exchange.binance_futures import BinanceFuturesAdapter
from bot.runner import ROOT_DIR, SopBotEngine
from bot.storage.state_db import StateDB


class _CaptureNotifier:
    def __init__(self) -> None:
        self.messages: List[str] = []

    def send_message(self, text: str, reply_markup: Any = None) -> bool:
        self.messages.append(text)
        return True

    def clear_inline_buttons(self, message_id: int) -> None:
        return None

    def answer_callback_query(self, cb_id: str, text: str = "") -> None:
        return None


def _make_bars(closes: List[float], start_ms: int = 1700000000000) -> List[Bar]:
    bars: List[Bar] = []
    for idx, c in enumerate(closes):
        y = 2025 + (idx // 250)
        rem = idx % 250
        m = (rem // 22) + 1
        d = (rem % 22) + 1
        dstr = f"{y:04d}-{min(12, m):02d}-{min(28, d):02d}"
        ot = start_ms + idx * 86400000
        bars.append(Bar(ot, ot + 86399999, dstr, y, c * 0.99, c * 1.03, c * 0.98, c, 2_000_000.0))
    return bars


def test_p0_eng_1_out_of_universe_equity_valuation_prevents_phantom_breaker_and_detects_orphan(
    tmp_path: Path, monkeypatch
) -> None:
    """P0-ENG-1: 季度换血调出股或同子账号手工持有的 BOXX/ORCL 必须计入净值与对账，严禁估值抹零误触 35% 熔断，同时继续忽略 bStocks/BNB。"""
    uni = [SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us")]
    adapter = BinanceEquitySpotAdapter(uni, api_key="k", api_secret="s")
    monkeypatch.setattr("bot.exchange.binance_equity_spot.is_us_equity_23x5_open", lambda: True)

    def fake_market_get(path: str, params=None) -> Any:
        if path == "/sapi/v1/equity/market/exchangeInfo":
            return {
                "symbols": [
                    {"symbol": "NVDA", "tradability": "BUY_SELL", "stepSize": "0.001", "minNotional": "5.0"},
                    {"symbol": "QQQ", "tradability": "BUY_SELL", "stepSize": "0.001", "minNotional": "5.0"},
                    {"symbol": "BOXX", "tradability": "BUY_SELL", "stepSize": "0.001", "minNotional": "5.0"},
                    {"symbol": "ORCL", "tradability": "BUY_SELL", "stepSize": "0.001", "minNotional": "5.0"},
                ]
            }
        if path == "/sapi/v1/equity/market/quote":
            sym = (params or {}).get("symbol")
            quotes = {
                "QQQ": {"bidPrice": "500.00", "askPrice": "500.00"},
                "BOXX": {"bidPrice": "110.00", "askPrice": "110.00"},
                "ORCL": {"bidPrice": "180.00", "askPrice": "180.00"},
            }
            return quotes.get(sym, {})
        return {}

    def fake_signed(method: str, path: str, params=None) -> Any:
        if path == "/sapi/v1/asset/get-funding-asset":
            return [
                {"asset": "USDC", "free": "2000.0", "locked": "0.0"},
                {"asset": "EQ_QQQ", "stockTicker": "QQQ", "free": "10.0", "locked": "0.0"},    # $5,000 QQQ 核心仓
                {"asset": "EQ_BOXX", "free": "40.0", "locked": "0.0"},                         # $4,400 池外 EQ_BOXX
                {"asset": "NVDAB", "free": "50.0", "locked": "0.0"},                           # bStock 必须忽略
            ]
        if path == "/sapi/v3/asset/getUserAsset":
            return [
                {"asset": "ORCL", "free": "20.0", "locked": "0.0"},                            # $3,600 裸 ticker 池外 ORCL
                {"asset": "BNB", "free": "2.0", "locked": "0.0"},                              # 现货加密货币必须忽略
            ]
        if path == "/sapi/v1/equity/unsettled-balance":
            return []
        if path == "/sapi/v1/simple-earn/flexible/position":
            return {"rows": []}
        if path == "/sapi/v1/equity/order/open-orders":
            return []
        return []

    monkeypatch.setattr(adapter, "_market_get", fake_market_get)
    monkeypatch.setattr(adapter, "_signed_request", fake_signed)

    # 总资产 = 2000 现金 + 5000(QQQ) + 4400(BOXX) + 3600(ORCL) = 15,000U（若池外股被抹零将只剩 7,000U = -53.3% 假回撤触发熔断强平 QQQ！）
    snap = adapter.get_account_snapshot()
    assert snap.total_margin_balance == pytest.approx(15000.0)
    assert snap.total_notional == pytest.approx(13000.0)
    assert snap.open_positions_count == 3

    ex_pos = adapter.get_exchange_positions()
    assert set(ex_pos.keys()) == {"QQQUSDT", "BOXXUSDT", "ORCLUSDT"}

    db = StateDB(str(tmp_path / "p0_eng1.db"))
    db.save_nav_state_atomic(
        shares=15000.0, peak_nav=1.0, net_principal=15000.0,
        last_equity=15000.0, last_sync_ms=int(time.time() * 1000), peak_equity=15000.0,
    )
    db.set_state("nav_initialized", "1")
    db.open_new_position(
        PositionRecord(
            symbol="QQQUSDT", cn_name="纳指100ETF", engine="CORE", qty=10.0,
            entry_price=500.0, initial_sl=0.0, cur_sl=0.0, tp_price=None,
            peak_fav=500.0, sl_order_id="MACRO_SHIELD", tp_order_id="", entry_date="2026-12-01",
        )
    )
    db.open_new_position(
        PositionRecord(
            symbol="ORCLUSDT", cn_name="甲骨文(已调出池)", engine="A", qty=20.0,
            entry_price=160.0, initial_sl=145.0, cur_sl=155.0, tp_price=None,
            peak_fav=175.0, sl_order_id="CLIENT_GUARD", tp_order_id="", entry_date="2026-11-20",
        )
    )
    nt = _CaptureNotifier()
    eng = SopBotEngine(
        {
            "execution": {"mode": "live", "venue": "equity_spot"},
            "capital": {"max_dd_breaker_pct": 0.35},
            "core_sweep": {"enabled": True, "symbol": "QQQUSDT", "breaker_core_target_mult": 0.0},
            "strategy_us_v4": {},
        },
        {}, uni, "live", db, adapter, None, nt,  # type: ignore[arg-type]
    )
    wd = eng.run_watchdog()
    assert wd["tripped"] is False
    assert wd["dd_pct"] == pytest.approx(0.0)
    assert db.get_state("breaker_latched", "0") == "0"
    assert "QQQUSDT" in db.get_open_positions()
    assert "ORCLUSDT" in db.get_open_positions()
    assert wd["orphans"] == ["BOXXUSDT"]
    assert any("发现孤儿持仓] BOXXUSDT" in m for m in nt.messages)


def test_p0_eng_1_swapped_out_open_satellite_keeps_35_atr_trailing_stop_without_new_entries(tmp_path: Path) -> None:
    """P0-ENG-1: 季度换血移出 universe_34.yaml 的在途 OPEN 卫星仓继续享受收盘 3.5*ATR 移损，但平仓后绝不再生成新开仓候选。"""
    uni = [SymbolConfig("CRWDUSDT", "CRWD", "crwd.us", "CrowdStrike", "tech_us")]
    db = StateDB(str(tmp_path / "swap_trail.db"))
    db.open_new_position(
        PositionRecord(
            symbol="ORCLUSDT", cn_name="甲骨文", engine="A", qty=10.0,
            entry_price=120.0, initial_sl=110.0, cur_sl=112.0, tp_price=None,
            peak_fav=125.0, sl_order_id="CLIENT_GUARD", tp_order_id="", entry_date="2026-01-01",
        )
    )
    eng = SopBotEngine(
        {"execution": {"mode": "paper", "venue": "equity_spot"}, "capital": {}, "strategy_us_v4": {"enable_c": False}},
        {}, uni, "paper", db, BinanceEquitySpotAdapter(uni), None, _CaptureNotifier(),  # type: ignore[arg-type]
    )
    fetch_uni = eng._build_fetch_universe_with_open_positions()
    assert [u.symbol for u in fetch_uni] == ["CRWDUSDT", "ORCLUSDT"]
    assert fetch_uni[1].yahoo == "ORCL"

    closes_base = [100.0 + i * 0.3 for i in range(220)]
    qqq_bars = _make_bars([400.0 + i * 0.5 for i in range(220)])
    spy_bars = _make_bars([500.0 + i * 0.3 for i in range(220)])
    vix_bars = _make_bars([15.0 for _ in range(220)])
    crwd_bars = _make_bars(closes_base)
    orcl_bars = _make_bars([100.0 + i * 0.4 for i in range(219)] + [210.0])  # 大幅冲高突破前高

    strat = StrategyUsV4({"enable_b": False, "enable_c": False, "dc_trail_atr": 3.5})
    ev_with_pos = strat.evaluate_post_close(
        {"CRWDUSDT": crwd_bars, "ORCLUSDT": orcl_bars},
        qqq_bars, spy_bars, vix_bars, uni, db.get_open_positions(),
    )
    assert any(t.symbol == "ORCLUSDT" and t.new_sl > 112.0 for t in ev_with_pos.trailing_updates)
    assert not any(c.symbol == "ORCLUSDT" for c in ev_with_pos.new_candidates)

    # 若 ORCLUSDT 已平仓不在 active_positions 中，即便突破 40 日新高也绝不能产生池外新信号
    ev_no_pos = strat.evaluate_post_close(
        {"CRWDUSDT": crwd_bars, "ORCLUSDT": orcl_bars},
        qqq_bars, spy_bars, vix_bars, uni, {},
    )
    assert not any(c.symbol == "ORCLUSDT" for c in ev_no_pos.new_candidates)


def test_p1_eng_1_flow_sync_degraded_red_alert_status_banner_and_futures_85d_chunking(
    tmp_path: Path, monkeypatch
) -> None:
    """P1-ENG-1: 流水接口报错连续降级必须发 Telegram 红警、写入状态并在双线 /status 标红；永续流水 >85 天自动分片。"""
    class _FailFlowBroker:
        supports_native_stop_loss = False

        def __init__(self) -> None:
            self.fail = True
            self.last_flow_fetch_had_error = False

        def get_capital_flows(self, start_time_ms=None):
            if self.fail:
                self.last_flow_fetch_had_error = True
                return []
            self.last_flow_fetch_had_error = False
            return []

        def get_funding_income(self, start_time_ms=None):
            return []

        def get_account_snapshot(self):
            return AccountSnapshot(10000.0, 10000.0, 0.0, 0.0, 0)

    # 1) 未建账新库连续 2 次流水失败即触发红警，恢复后自动清零降级标志
    db_new = StateDB(str(tmp_path / "flow_deg_new.db"))
    nt = _CaptureNotifier()
    brk = _FailFlowBroker()
    sync_capital_and_nav(db_new, brk, nt, "live", "SOP_US_v4", 0.0, 0.35)
    assert db_new.get_state("flow_sync_degraded") == "1"
    assert nt.messages == []
    sync_capital_and_nav(db_new, brk, nt, "live", "SOP_US_v4", 0.0, 0.35)
    assert any("外部资金流水同步异常降级" in m and "尚未完成首次净值建账" in m for m in nt.messages)

    eng_us = SopBotEngine(
        {"execution": {"mode": "live", "venue": "equity_spot"}, "capital": {}, "strategy_us_v4": {}},
        {}, [], "live", db_new, brk, None, nt,  # type: ignore[arg-type]
    )
    nt.messages.clear()
    eng_us.handle_telegram_update({"message": {"text": "/status"}})
    assert any("流水同步告警" in m for m in nt.messages)

    # 加密侧 /status 同样透出流水降级红警，且 /help 包含 /rebalance
    db_cr = StateDB(str(tmp_path / "flow_deg_cr.db"))
    nt_cr = _CaptureNotifier()
    brk_cr = _FailFlowBroker()
    brk_cr.supports_native_stop_loss = True
    sync_capital_and_nav(db_cr, brk_cr, nt_cr, "live", "SOP_Crypto_v7", 0.0, 0.40)
    eng_cr = CryptoBotEngine(
        {"execution": {"mode": "live"}, "capital": {"risk_per_trade": 0.0143}},
        "BTCUSDT", {}, "live", db_cr, brk_cr, nt_cr,  # type: ignore[arg-type]
    )
    nt_cr.messages.clear()
    eng_cr.handle_telegram_update({"message": {"text": "/status"}})
    assert any("流水同步告警" in m for m in nt_cr.messages)
    nt_cr.messages.clear()
    eng_cr.handle_telegram_update({"message": {"text": "/help"}})
    assert any("/rebalance" in m for m in nt_cr.messages)

    # 流水恢复后状态自动归零
    brk.fail = False
    nt.messages.clear()
    sync_capital_and_nav(db_new, brk, nt, "live", "SOP_US_v4", 0.0, 0.35)
    assert db_new.get_state("flow_sync_degraded") == "0"
    assert db_new.get_state("flow_sync_degraded_streak") == "0"

    # 2) 美股 enable_sub_transfer_query=False 跳过主子划转查询不报错
    eq_adp = BinanceEquitySpotAdapter([], api_key="k", api_secret="s", enable_sub_transfer_query=False)
    called_paths: List[str] = []

    def fake_eq_signed(method: str, path: str, params=None) -> Any:
        called_paths.append(path)
        return []

    monkeypatch.setattr(eq_adp, "_signed_request", fake_eq_signed)
    eq_adp.get_capital_flows(start_time_ms=int(time.time() * 1000) - 3600_000)
    assert eq_adp.last_flow_fetch_had_error is False
    assert "/sapi/v1/sub-account/transfer/subUserHistory" not in called_paths

    # 3) 永续合约 >85 天 (200 天) 流水自动切分为 3 段并按 tranId 去重
    fut_adp = BinanceFuturesAdapter(api_key="k", api_secret="s")
    fut_calls: List[Dict[str, Any]] = []

    def fake_fut_signed(method: str, path: str, params=None) -> Any:
        fut_calls.append(dict(params or {}))
        return [{"asset": "USDT", "income": "500.0", "tranId": "T100", "time": 1700000000000}]

    monkeypatch.setattr(fut_adp, "_signed_request", fake_fut_signed)
    now_ms = int(time.time() * 1000)
    flows = fut_adp.get_capital_flows(start_time_ms=now_ms - 200 * 86400 * 1000)
    assert len(fut_calls) == 3
    assert len(flows) == 1
    assert flows[0]["external_id"] == "FT:T100"


def test_p1_eng_2_closed_market_readonly_valuation_fallback_weekend_status_rebalance_and_watchdog(
    tmp_path: Path, monkeypatch
) -> None:
    """P1-ENG-2: 周末/清算窗 /market/quote 无报价时，只读估值平滑回退最近收盘价且禁更 peak_nav/禁熔断；正盘断流仍照常告警。"""
    cache_dir = tmp_path / "ohlcv_cache"
    cache_dir.mkdir()
    with open(cache_dir / "NVDA_1d.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["open_time", "close_time", "open", "high", "low", "close", "volume"])
        w.writerow([1700000000000, 1700086399999, 195.0, 202.0, 194.0, 200.0, 1000000])

    uni = [SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us")]
    adapter = BinanceEquitySpotAdapter(uni, api_key="k", api_secret="s", ohlcv_cache_dir=str(cache_dir))

    def fake_closed_quote(path: str, params=None) -> Any:
        if path == "/sapi/v1/equity/market/quote":
            return {}  # 休市空盘口
        return {}

    def fake_signed(method: str, path: str, params=None) -> Any:
        if path == "/sapi/v1/asset/get-funding-asset":
            return [
                {"asset": "USDC", "free": "4000.0", "locked": "0.0"},
                {"asset": "EQ_NVDA", "stockTicker": "NVDA", "free": "30.0", "locked": "0.0"},
            ]
        if path == "/sapi/v3/asset/getUserAsset":
            return []
        if path == "/sapi/v1/equity/unsettled-balance":
            return []
        if path == "/sapi/v1/simple-earn/flexible/position":
            return {"rows": []}
        if path == "/sapi/v1/equity/order/open-orders":
            return []
        return []

    monkeypatch.setattr(adapter, "_market_get", fake_closed_quote)
    monkeypatch.setattr(adapter, "_signed_request", fake_signed)

    # 1) 交易时段内 (23/5 Open) 空盘口属于真故障，必须照常抛错告警；且 get_book_ticker 永远不返回缓存旧价
    monkeypatch.setattr("bot.exchange.binance_equity_spot.is_us_equity_23x5_open", lambda: True)
    with pytest.raises(RuntimeError):
        adapter.get_book_ticker("NVDAUSDT")
    with pytest.raises(RuntimeError):
        adapter.get_account_snapshot()

    # 2) 周末/休市时段 (23/5 Closed)：get_book_ticker 仍严禁返回旧价，但 get_account_snapshot 回退收盘价 200.0 (4000 + 30*200 = 10000)
    monkeypatch.setattr("bot.exchange.binance_equity_spot.is_us_equity_23x5_open", lambda: False)
    with pytest.raises(RuntimeError):
        adapter.get_book_ticker("NVDAUSDT")

    snap = adapter.get_account_snapshot()
    assert snap.valuation_fallback is True
    assert snap.total_margin_balance == pytest.approx(10000.0)

    # 周末巡检不刷屏误报降级，且周末 /status、/rebalance 正常响应
    db = StateDB(str(tmp_path / "weekend_us.db"))
    sib_db = StateDB(str(tmp_path / "weekend_cr.db"))
    sib_db.set_state("nav_last_equity", "5400.0")
    db.save_nav_state_atomic(
        shares=10000.0, peak_nav=1.0, net_principal=10000.0,
        last_equity=10000.0, last_sync_ms=int(time.time() * 1000), peak_equity=10000.0,
    )
    db.set_state("nav_initialized", "1")
    db.open_new_position(
        PositionRecord(
            symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=30.0,
            entry_price=150.0, initial_sl=140.0, cur_sl=175.0, tp_price=None,
            peak_fav=200.0, sl_order_id="CLIENT_GUARD", tp_order_id="", entry_date="2026-12-01",
        )
    )
    nt = _CaptureNotifier()
    eng = SopBotEngine(
        {"execution": {"mode": "live", "venue": "equity_spot"}, "capital": {"max_dd_breaker_pct": 0.35}, "strategy_us_v4": {}},
        {}, uni, "live", db, adapter, None, nt,  # type: ignore[arg-type]
    )
    wd = eng.run_watchdog()
    assert "snapshot_error" not in wd
    assert not any("净值快照降级" in m for m in nt.messages)

    nt.messages.clear()
    assert eng.handle_telegram_update({"message": {"text": "/status"}}) == "STATUS"
    assert any("休市收盘参考价" in m for m in nt.messages)

    nt.messages.clear()
    assert eng.handle_telegram_update({"message": {"text": "/rebalance 5400"}}) == "REBALANCE"
    assert len(nt.messages) == 1


def test_p1_eng_3_equity_spot_get_recent_exit_fill_multi_order_and_zero_delay_watchdog(
    tmp_path: Path, monkeypatch
) -> None:
    """P1-ENG-3: 美股现货实现 get_recent_exit_fill 后，前置对账发现手工止盈大牛股可 0 延迟按真实均价核销，绝不按旧 cur_sl 错记亏损。"""
    uni = [SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us")]
    adapter = BinanceEquitySpotAdapter(uni, api_key="k", api_secret="s")
    now_ms = int(time.time() * 1000)

    def fake_signed(method: str, path: str, params=None) -> Any:
        if path == "/sapi/v1/equity/order/history":
            return {
                "rows": [
                    # 开仓前的历史买单与旧卖单，必须忽略
                    {"orderId": "OLD_S", "symbol": "NVDA", "side": "SELL", "status": "FILLED", "filledQty": "5.0", "avgFilledPrice": "120.0", "updateTime": now_ms - 50000},
                    {"orderId": "B1", "symbol": "NVDA", "side": "BUY", "status": "FILLED", "filledQty": "10.0", "avgFilledPrice": "140.0", "updateTime": now_ms},
                    # 开仓后分两笔卖出的真实手工止盈单 (4股@180 + 6股@185 = 10股均价 183.0)
                    {"orderId": "S1", "symbol": "NVDA", "side": "SELL", "status": "FILLED", "filledQty": "4.0", "avgFilledPrice": "180.0", "fee": "0.36", "updateTime": now_ms + 1000},
                    {"orderId": "S2", "symbol": "NVDA", "side": "SELL", "status": "FILLED", "filledQty": "6.0", "avgFilledPrice": "185.0", "fee": "0.56", "updateTime": now_ms + 2000},
                ]
            }
        if path in ("/sapi/v1/asset/get-funding-asset", "/sapi/v3/asset/getUserAsset"):
            return [{"asset": "USDC", "free": "11830.0", "locked": "0.0"}] if "funding" in path else []
        if path in ("/sapi/v1/equity/unsettled-balance", "/sapi/v1/equity/order/open-orders"):
            return []
        if path == "/sapi/v1/simple-earn/flexible/position":
            return {"rows": []}
        return []

    monkeypatch.setattr(adapter, "_signed_request", fake_signed)
    fill = adapter.get_recent_exit_fill("NVDAUSDT", since_ms=now_ms - 60000, direction=1, expected_qty=10.0)
    assert fill is not None
    assert fill["filled_qty"] == pytest.approx(10.0)
    assert fill["avg_price"] == pytest.approx(183.0)
    assert fill["fee_usdt"] == pytest.approx(0.92)

    db = StateDB(str(tmp_path / "exit_fill_wd.db"))
    db.open_new_position(
        PositionRecord(
            symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=10.0,
            entry_price=140.0, initial_sl=130.0, cur_sl=132.0, tp_price=None,
            peak_fav=185.0, sl_order_id="CLIENT_GUARD", tp_order_id="", entry_date="2026-12-01",
            created_at="2026-12-01T14:35:00Z",
        )
    )
    nt = _CaptureNotifier()
    eng = SopBotEngine(
        {"execution": {"mode": "live", "venue": "equity_spot"}, "capital": {"max_dd_breaker_pct": 0.35}, "strategy_us_v4": {}},
        {}, uni, "live", db, adapter, None, nt,  # type: ignore[arg-type]
    )
    # 单次 fast_verify_fills=True 即可 0 延迟核销，无需苦等第 2 轮，且成交价为 183.0 而非旧止损 132.0！
    wd = eng.run_watchdog(fast_verify_fills=True)
    assert wd["closed"] == ["NVDAUSDT"]
    assert "NVDAUSDT" not in db.get_open_positions()
    with db._connect() as conn:
        row = conn.execute("SELECT exit_price, net_pnl_usdt, exit_reason FROM trade_history WHERE symbol='NVDAUSDT'").fetchone()
    assert row is not None
    assert float(row["exit_price"]) == pytest.approx(183.0)
    assert float(row["net_pnl_usdt"]) > 400.0
    assert "[估算]" not in str(row["exit_reason"])


def test_p1_eng_4_client_sl_unfilled_red_alert_throttling_and_p2_defaults(tmp_path: Path) -> None:
    """P1-ENG-4 + P2-1/P2-3: 美股 15s 止损卖单未成交立即发紧急 Telegram 红警（60s 节流），且 settings.example.yaml 默认代理为空串。"""
    class _UnfilledSlBroker:
        supports_native_stop_loss = False

        def get_contract_specs(self, symbols=None):
            return {"NVDAUSDT": ContractSpec("NVDAUSDT", "TRADING", "US_EQUITY_SPOT", 0.01, 0.001, 0.001, 5.0)}

        def get_book_ticker(self, symbol: str) -> Tuple[float, float]:
            return (118.0, 118.2)  # 深度跌破止损 130.0

        def get_last_price(self, symbol: str) -> float:
            return 118.1

        def close_position_protective(self, symbol: str, pos_qty: float, spec: ContractSpec, exit_slippage_pct: float = 0.0015) -> ExecutionResult:
            return ExecutionResult(
                success=False,
                symbol=symbol,
                action="EQUITY_CLOSE_EXTENDED",
                filled_qty=0.0,
                avg_price=0.0,
                message="[美股现货] 延长时段限价平仓 0.0000/10.0000 股",
            )

        def get_account_snapshot(self):
            return AccountSnapshot(6000.0, 6000.0, 0.0, 1181.0, 1)

        def get_exchange_positions(self):
            return {"NVDAUSDT": {"qty": 10.0, "entryPrice": 140.0, "markPrice": 118.1}}

        def get_open_orders(self, symbol=None):
            return []

        def get_capital_flows(self, start_time_ms=None):
            return []

    db = StateDB(str(tmp_path / "sl_unfilled.db"))
    db.open_new_position(
        PositionRecord(
            symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=10.0,
            entry_price=140.0, initial_sl=130.0, cur_sl=130.0, tp_price=None,
            peak_fav=142.0, sl_order_id="CLIENT_GUARD", tp_order_id="", entry_date="2026-12-01",
        )
    )
    nt = _CaptureNotifier()
    uni = [SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us")]
    eng = SopBotEngine(
        {"execution": {"mode": "live", "venue": "equity_spot"}, "capital": {"max_dd_breaker_pct": 0.35}, "strategy_us_v4": {}},
        {}, uni, "live", db, _UnfilledSlBroker(), None, nt,  # type: ignore[arg-type]
    )
    r1 = eng.run_client_sl_guard(force_session_open=True)
    assert r1["triggered"] == []
    assert "NVDAUSDT" in db.get_open_positions()
    assert len(nt.messages) == 1
    assert "紧急告警 · 美股止损卖单未成交" in nt.messages[0]

    # 60 秒内连续第 2 次重试失败不重复刷屏
    eng.run_client_sl_guard(force_session_open=True)
    assert len(nt.messages) == 1

    # P2-1: 校验 settings.example.yaml 默认 proxy_url 为空字符串 ""
    cfg_example = yaml.safe_load((ROOT_DIR / "bot" / "config" / "settings.example.yaml").read_text(encoding="utf-8"))
    assert cfg_example["network"]["proxy_url"] == ""
