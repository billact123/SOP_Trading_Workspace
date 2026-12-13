"""Phase 3 实盘观测与账本强化单测：多空有方向五维滑点监控、美股跳空归类、闲置生息分账与兼容回归。"""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from bot.core.capital_ledger import (
    apply_manual_passive_yield,
    format_monthly_capital_section,
    sync_capital_and_nav,
)
from bot.core.models import AccountSnapshot, ContractSpec, ExecutionResult, PositionRecord, SymbolConfig
from bot.crypto_runner import CryptoBotEngine
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.exchange.binance_futures import BinanceFuturesAdapter
from bot.notify.telegram_bot import TelegramNotifier
from bot.runner import SopBotEngine
from bot.storage.state_db import StateDB, calc_adverse_slippage_bps, infer_fill_category
from bot.web.dashboard import _read_db_overview, render_dashboard_html


class _CaptureNotifier(TelegramNotifier):
    def __init__(self) -> None:
        super().__init__(bot_token="", chat_id="")
        self.messages: List[str] = []

    def send_message(self, text: str, reply_markup: Any = None) -> bool:  # type: ignore[override]
        self.messages.append(text)
        return True


class _YieldFlowBroker:
    """可控余额、出入金流水与生息流水的实盘模拟器，用于检验隔离与回撤熔断不受干扰。"""

    def __init__(self, balance: float = 2000.0) -> None:
        self.balance = balance
        self.flows: List[Dict[str, Any]] = []
        self.fundings: List[Dict[str, Any]] = []
        self.yields: List[Dict[str, Any]] = []
        self.yield_error: Optional[Exception] = None

    @property
    def supports_native_stop_loss(self) -> bool:
        return True

    def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            total_margin_balance=self.balance,
            available_balance=self.balance,
            unrealized_pnl=0.0,
            total_notional=0.0,
            open_positions_count=0,
        )

    def get_capital_flows(self, start_time_ms: Optional[int] = None) -> List[Dict[str, Any]]:
        return list(self.flows)

    def get_funding_income(self, start_time_ms: Optional[int] = None) -> List[Dict[str, Any]]:
        return list(self.fundings)

    def get_passive_yield_records(self, start_time_ms: Optional[int] = None) -> List[Dict[str, Any]]:
        if self.yield_error is not None:
            raise self.yield_error
        return list(self.yields)

    def get_exchange_positions(self) -> Dict[str, Dict[str, Any]]:
        return {}

    def get_open_orders(self, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        return []


class _UsSlGuardBroker:
    """用于精确验证美股 15s 客户端止损守护对常规止损 SL 与隔夜跳空 GAP_SL 的分流归类。"""

    def __init__(self, quotes: Dict[str, tuple[float, float]], fill_prices: Dict[str, float]) -> None:
        self.quotes = quotes
        self.fill_prices = fill_prices

    @property
    def supports_native_stop_loss(self) -> bool:
        return False

    def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            total_margin_balance=10000.0,
            available_balance=8000.0,
            unrealized_pnl=0.0,
            total_notional=2000.0,
            open_positions_count=len(self.quotes),
        )

    def get_contract_specs(self, symbols: Optional[List[str]] = None) -> Dict[str, ContractSpec]:
        out: Dict[str, ContractSpec] = {}
        for s in symbols or list(self.quotes.keys()):
            out[s] = ContractSpec(
                symbol=s,
                status="TRADING",
                contract_type="EQUITY_SPOT",
                tick_size=0.01,
                step_size=0.001,
                min_qty=0.001,
                min_notional=5.0,
            )
        return out

    def get_book_ticker(self, symbol: str) -> tuple[float, float]:
        return self.quotes[symbol]

    def get_exchange_positions(self) -> Dict[str, Dict[str, Any]]:
        return {s: {"qty": 10.0} for s in self.quotes}

    def close_position_protective(
        self, symbol: str, qty: float, spec: ContractSpec, slippage_pct: float = 0.002, direction: int = 1
    ) -> ExecutionResult:
        px = self.fill_prices[symbol]
        return ExecutionResult(
            success=True,
            action="CLOSE",
            symbol=symbol,
            order_id=f"OID_{symbol}",
            filled_qty=qty,
            avg_price=px,
            message="FILLED",
        )


def test_calc_adverse_slippage_bps_long_and_short_all_sides() -> None:
    """验证多空全方向滑点符号：不利滑点恒为正，有利改善恒为负，彻底根治空头反号。"""
    # 多头 OPEN（买入）：成交高于预期为不利(+)
    assert calc_adverse_slippage_bps("OPEN", 100.0, 100.20, direction=1) == pytest.approx(20.0)
    assert calc_adverse_slippage_bps("OPEN", 100.0, 99.90, direction=1) == pytest.approx(-10.0)
    # 多头 SL/TP/CLOSE（卖出）：成交低于预期为不利(+)
    assert calc_adverse_slippage_bps("SL_CLOSE", 100.0, 99.65, direction=1) == pytest.approx(35.0)
    assert calc_adverse_slippage_bps("TP_CLOSE", 100.0, 100.10, direction=1) == pytest.approx(-10.0)

    # 空头 OPEN（卖出开空）：成交低于预期为不利(+)
    assert calc_adverse_slippage_bps("OPEN", 100.0, 99.80, direction=-1) == pytest.approx(20.0)
    assert calc_adverse_slippage_bps("OPEN", 100.0, 100.10, direction=-1) == pytest.approx(-10.0)
    # 空头 SL/TP/CLOSE（买入平空）：成交高于预期为不利(+)
    assert calc_adverse_slippage_bps("SL_CLOSE", 100.0, 100.35, direction=-1) == pytest.approx(35.0)
    assert calc_adverse_slippage_bps("TP_CLOSE", 100.0, 99.90, direction=-1) == pytest.approx(-10.0)
    assert calc_adverse_slippage_bps("CLOSE", 0.0, 100.0, direction=-1) == 0.0

    # 五维分类推断
    assert infer_fill_category("CORE", "OPEN", "") == "CORE"
    assert infer_fill_category("A", "OPEN", "开仓") == "ENTRY"
    assert infer_fill_category("A", "GAP_SL", "客户端止损触发(跳空穿止损)") == "GAP_SL"
    assert infer_fill_category("A", "CLOSE", "跳空低开止损") == "GAP_SL"
    assert infer_fill_category("DC40", "SL_CLOSE", "24H原生止损触发") == "SL"
    assert infer_fill_category("V6", "TP_CLOSE", "24H原生止盈触发") == "TP"
    assert infer_fill_category("A", "CLOSE", "用户手工平仓") == "MANUAL_EXIT"
    assert infer_fill_category("A", "CLOSE", "anything", explicit_category="gap_sl") == "GAP_SL"


def test_crypto_short_sl_slippage_sign_fix_and_alert_trigger(tmp_path: Path) -> None:
    """验证多空混合 30 笔 +35bp 止损不会被空头反号抵消为 0，并正确触发 >30bp 红线与去重。"""
    db = StateDB(str(tmp_path / "cr_sl.db"))
    notifier = _CaptureNotifier()
    broker = _YieldFlowBroker(10000.0)
    eng = CryptoBotEngine(
        settings={
            "execution": {"mode": "paper"},
            "monitoring": {
                "sl_slippage_alert_window": 30,
                "sl_slippage_alert_bps": 30.0,
                "entry_slippage_alert_window": 30,
                "entry_slippage_alert_bps": 15.0,
            },
        },
        benchmark_symbol="BTCUSDT",
        cn_names={},
        mode="paper",
        db=db,
        broker=broker,
        notifier=notifier,
    )

    for i in range(30):
        d = 1 if i < 15 else -1
        sym = f"SYM{i}USDT"
        pos = PositionRecord(
            symbol=sym,
            cn_name=sym,
            engine="DC40",
            qty=1.0,
            entry_price=100.0,
            initial_sl=95.0 if d == 1 else 105.0,
            cur_sl=100.0,
            tp_price=None,
            peak_fav=100.0,
            sl_order_id="",
            tp_order_id="",
            entry_date="2026-12-10",
            direction=d,
        )
        db.open_new_position(pos)
        # 多头止损预期 100 实际 99.65 (+35bp)；空头止损预期 100 实际 100.35 (+35bp)
        exit_px = 99.65 if d == 1 else 100.35
        applied, _ = db.apply_close_position_atomic(
            pos=pos,
            exit_date="2026-12-13",
            exit_price=exit_px,
            filled_qty=1.0,
            fee_usdt=0.05,
            funding_usdt=0.0,
            exit_reason="24H原生止损触发",
            is_fully_closed=True,
            record_fill=True,
            fill_side="SL_CLOSE",
            expected_price=100.0,
            fill_fee_usdt=0.05,
            idempotency_key=f"SL_{i}",
            fill_category="SL",
        )
        assert applied is True

    # 掺入 [估算] 异常滑点与限价止盈记录，确认均不会污染 SL 止损统计
    db.record_execution_fill(
        "2026-12-13", "BTCUSDT", "DC40", "SL_CLOSE", 100.0, 95.0, 1.0, 0.05,
        "24H原生止损触发 [估算]", direction=1, category="SL",
    )
    db.record_execution_fill(
        "2026-12-13", "ETHUSDT", "V6", "TP_CLOSE", 100.0, 99.95, 1.0, 0.05,
        "24H原生止盈触发", direction=-1, category="TP",
    )

    stats = db.get_recent_sl_slippage_stats(30)
    assert stats["count"] == 30
    assert stats["avg_bps"] == pytest.approx(35.0, abs=0.05)
    assert stats["p50_bps"] == pytest.approx(35.0, abs=0.05)
    assert stats["p90_bps"] == pytest.approx(35.0, abs=0.05)
    assert stats["max_bps"] == pytest.approx(35.0, abs=0.05)

    eng._check_and_alert_sl_slippage()
    assert len(notifier.messages) == 1
    assert "止损滑点红线告警" in notifier.messages[0]
    assert "P90 +35.0" in notifier.messages[0]

    # 同日二次检查自动去重
    eng._check_and_alert_sl_slippage()
    assert len(notifier.messages) == 1


def test_crypto_entry_slippage_alert_and_daily_dedup(tmp_path: Path) -> None:
    """验证加密多空开仓滑点（近 30 笔 > 15 bps）独立触发告警并按日去重。"""
    db = StateDB(str(tmp_path / "cr_ent.db"))
    notifier = _CaptureNotifier()
    eng = CryptoBotEngine(
        settings={
            "execution": {"mode": "paper"},
            "monitoring": {"entry_slippage_alert_window": 30, "entry_slippage_alert_bps": 15.0},
        },
        benchmark_symbol="BTCUSDT",
        cn_names={},
        mode="paper",
        db=db,
        broker=_YieldFlowBroker(10000.0),
        notifier=notifier,
    )

    for i in range(30):
        d = 1 if i % 2 == 0 else -1
        # 多头开仓 100->100.20 (+20bp)；空头开仓 100->99.80 (+20bp)
        filled_px = 100.20 if d == 1 else 99.80
        slip = db.record_execution_fill(
            "2026-12-13", "BTCUSDT", "DC40", "OPEN", 100.0, filled_px, 0.1, 0.01,
            f"加密开仓({i})", direction=d, category="ENTRY",
        )
        assert slip == pytest.approx(20.0, abs=0.05)

    st = eng._check_and_alert_entry_slippage()
    assert st is not None and st["count"] == 30 and st["avg_bps"] == pytest.approx(20.0, abs=0.05)
    assert len(notifier.messages) == 1
    assert "开仓滑点告警" in notifier.messages[0]

    # 同日去重
    eng._check_and_alert_entry_slippage()
    assert len(notifier.messages) == 1


def test_us_gap_sl_classification_excludes_from_non_gap_alert_and_breakdown(tmp_path: Path) -> None:
    """验证美股 15s 守护准确区分隔夜跳空 GAP_SL 与常规 SL，且 GAP_SL 不误触非跳空 25bp 执行告警。"""
    db = StateDB(str(tmp_path / "us_sl.db"))
    notifier = _CaptureNotifier()

    # 两笔持仓：NVDA 常规盘中穿损（bid1=99.8 vs cur_sl=100 -> -0.2%），PLTR 隔夜暴跌跳空（bid1=95.0 vs cur_sl=100 -> -5.0%）
    db.open_new_position(
        PositionRecord(
            symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=10.0,
            entry_price=110.0, initial_sl=100.0, cur_sl=100.0,
            tp_price=None, peak_fav=112.0, sl_order_id="", tp_order_id="", entry_date="2026-12-01",
        )
    )
    db.open_new_position(
        PositionRecord(
            symbol="PLTRUSDT", cn_name="Palantir", engine="A", qty=10.0,
            entry_price=110.0, initial_sl=100.0, cur_sl=100.0,
            tp_price=None, peak_fav=112.0, sl_order_id="", tp_order_id="", entry_date="2026-12-01",
        )
    )

    broker = _UsSlGuardBroker(
        quotes={"NVDAUSDT": (99.80, 99.85), "PLTRUSDT": (95.00, 95.10)},
        fill_prices={"NVDAUSDT": 99.70, "PLTRUSDT": 94.90},
    )
    eng = SopBotEngine(
        settings={
            "execution": {"mode": "live", "venue": "equity_spot", "sl_breach_confirm_ticks": 1},
            "capital": {"capital_cap_usdt": 0.0},
            "monitoring": {"exec_slippage_alert_window": 15, "exec_slippage_alert_bps": 25.0},
        },
        macro_cfg={},
        universe=[
            SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us"),
            SymbolConfig("PLTRUSDT", "PLTR", "pltr.us", "Palantir", "tech_us"),
        ],
        mode="live",
        db=db,
        broker=broker,
        fetcher=None,
        notifier=notifier,
    )

    # 强制放行常规时段检查：深跌跳空 PLTR 首跳触发 GAP_SL，浅穿 NVDA 连续两跳触发常规 SL
    res1 = eng.run_client_sl_guard(force_session_open=True)
    res2 = eng.run_client_sl_guard(force_session_open=True)
    assert len(res1["triggered"]) == 1 and res1["triggered"][0]["symbol"] == "PLTRUSDT"
    assert len(res2["triggered"]) == 1 and res2["triggered"][0]["symbol"] == "NVDAUSDT"

    bd = db.get_slippage_breakdown()
    # NVDA: P1-4 统一锚定 pos.cur_sl=100.00, 成交 99.70 -> +30.0 bps，归类为 SL
    assert bd["categories"]["SL"]["count"] == 1
    assert bd["categories"]["SL"]["avg_bps"] == pytest.approx(30.0, abs=0.1)
    # PLTR: 首跳深跌且无先前正常报价，预期 cur_sl=100.00, 成交 94.90 -> +510.0 bps，归类为 GAP_SL
    assert bd["categories"]["GAP_SL"]["count"] == 1
    assert bd["categories"]["GAP_SL"]["avg_bps"] == pytest.approx(510.0, abs=0.1)

    # 补足 14 笔常规 ENTRY/CORE（共 15 笔非跳空）且滑点均在 +30bp -> 应触发非跳空执行滑点告警，且均值不含 +510bp GAP_SL
    notifier.messages.clear()
    for i in range(10):
        db.record_execution_fill(
            "2026-12-13", "AAPLUSDT", "A", "OPEN", 100.0, 100.30, 1.0, 0.05, "开仓", direction=1, category="ENTRY"
        )
    for i in range(4):
        db.record_execution_fill(
            "2026-12-13", "QQQUSDT", "CORE", "OPEN", 500.0, 501.50, 1.0, 0.25, "核卫补仓", direction=1, category="CORE"
        )
    st = eng._check_and_alert_us_slippage()
    assert st is not None and st["count"] == 15
    assert 25.0 < st["avg_bps"] < 35.0  # 严禁混入 510bp 的 GAP_SL
    assert len(notifier.messages) == 1
    assert "非跳空执行滑点告警" in notifier.messages[0]

    bd2 = db.get_slippage_breakdown()
    assert bd2["categories"]["ENTRY"]["count"] == 10
    assert bd2["categories"]["CORE"]["count"] == 4
    assert bd2["categories"]["SL"]["count"] == 1
    assert bd2["categories"]["GAP_SL"]["count"] == 1


def test_simple_earn_rewards_28d_chunking_explicit_endtime_and_ttl_cache(monkeypatch) -> None:
    """P0-1: 验证 Simple Earn 100 天严格按 ≤28 天双端分片（必传 startTime+endTime），projectId 防重，30 分钟 TTL 缓存 0 重复请求。"""
    eq_adapter = BinanceEquitySpotAdapter([], api_key="k", api_secret="s")
    eq_calls: List[Dict[str, Any]] = []

    def fake_eq_signed(method: str, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        assert path == "/sapi/v1/simple-earn/flexible/history/rewardsRecord"
        p = dict(params or {})
        assert "startTime" in p and "endTime" in p
        assert (int(p["endTime"]) - int(p["startTime"])) <= 28 * 86400 * 1000
        eq_calls.append(p)
        return {
            "rows": [
                {"asset": "USDC", "projectId": "USDC001", "rewards": "1.2345", "time": 1765000000000, "type": "REALTIME"},
                {"asset": "USDC", "projectId": "USDC002", "rewards": "1.2345", "time": 1765000000000, "type": "REALTIME"},
                {"asset": "BNB", "projectId": "BNB001", "rewards": "0.5000", "time": 1765000001000, "type": "REALTIME"},
                {"asset": "USDT", "projectId": "USDT001", "rewards": "0.0000", "time": 1765000002000, "type": "BONUS"},
            ]
        }

    monkeypatch.setattr(eq_adapter, "_signed_request", fake_eq_signed)
    now_ms = int(time.time() * 1000)
    since_100d = now_ms - 100 * 86400 * 1000
    rows_eq = eq_adapter.get_passive_yield_records(start_time_ms=since_100d)
    assert len(eq_calls) == 4  # 100 天切为 4 片（每片 ≤ 28 天 <= 币安 30 天官方硬上限）
    assert len(rows_eq) == 2   # 不同 projectId 同毫秒同额不碰撞，过滤 BNB 与 0 金额
    assert {r["asset"] for r in rows_eq} == {"USDC"}
    assert all(r["source"] == "SIMPLE_EARN" for r in rows_eq)

    # 30 分钟 TTL 内二次调用（包括更近起点）必须命中缓存，0 次新增 HTTP 请求
    rows_cached = eq_adapter.get_passive_yield_records(start_time_ms=now_ms - 2 * 86400 * 1000)
    assert len(eq_calls) == 4
    assert len(rows_cached) == 2


def test_futures_bfusd_sapi_fallback_and_income_1000_row_pagination(monkeypatch) -> None:
    """P1-5: 验证 /fapi/v1/income 满 1000 条游标翻页、BFUSD SAPI rewardsHistory 28 天兜底与 30 分钟 TTL 缓存。"""
    # 1) 验证满 1000 条时间游标翻页不截断最新记录
    fut_pg = BinanceFuturesAdapter(api_key="k", api_secret="s")
    pg_calls: List[Dict[str, Any]] = []
    now_ms = int(time.time() * 1000)
    base_ts = now_ms - 5 * 86400 * 1000

    def fake_paginated(method: str, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        p = dict(params or {})
        pg_calls.append(p)
        if len(pg_calls) == 1:
            return [
                {"tranId": f"T{i}", "asset": "USDT", "income": "0.01", "time": base_ts + i, "info": "p1"}
                for i in range(1000)
            ]
        return [{"tranId": "T_LATEST", "asset": "USDT", "income": "9.99", "time": base_ts + 5000, "info": "p2"}]

    monkeypatch.setattr(fut_pg, "_signed_request", fake_paginated)
    rows_pg = fut_pg.get_passive_yield_records(start_time_ms=now_ms - 10 * 86400 * 1000)
    assert len(pg_calls) == 2
    assert pg_calls[1]["startTime"] == base_ts + 999 + 1
    assert len(rows_pg) == 1001
    assert rows_pg[-1]["external_id"] == "BFUSD_RWD:T_LATEST"

    # 2) 验证 FAPI 返回空列表时自动走 SAPI /sapi/v1/bfusd/history/rewardsHistory（≤28天双端分片）且命中 TTL 缓存
    fut_sapi = BinanceFuturesAdapter(api_key="k", api_secret="s")
    sapi_calls: List[Dict[str, Any]] = []
    monkeypatch.setattr(fut_sapi, "_signed_request", lambda method, path, params=None: [])

    def fake_sapi_get(path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        assert path == "/sapi/v1/bfusd/history/rewardsHistory"
        p = dict(params or {})
        assert "startTime" in p and "endTime" in p
        assert (int(p["endTime"]) - int(p["startTime"])) <= 28 * 86400 * 1000
        sapi_calls.append(p)
        return {"rows": [{"rewardAsset": "USDT", "rewardsAmount": "3.45", "time": 1765100000000}]}

    monkeypatch.setattr(fut_sapi, "_signed_sapi_get", fake_sapi_get)
    rows_sapi = fut_sapi.get_passive_yield_records(start_time_ms=now_ms - 50 * 86400 * 1000)
    assert len(sapi_calls) == 2  # 50 天切为 2 片（≤28d）
    assert len(rows_sapi) == 1
    assert rows_sapi[0]["amount_usdt"] == pytest.approx(3.45)
    assert rows_sapi[0]["source"] == "BFUSD_REWARD"

    # TTL 命中不重打 SAPI
    fut_sapi.get_passive_yield_records(start_time_ms=now_ms - 5 * 86400 * 1000)
    assert len(sapi_calls) == 2


def test_passive_yield_nav_isolation_pre_init_baseline_residual_and_degraded_safety(tmp_path: Path) -> None:
    """验证生息建账前归档、空仓残差抵消、以及生息接口异常绝不污染 flow_sync_degraded 或解除熔断守护。"""
    db = StateDB(str(tmp_path / "nav_yield.db"))
    broker = _YieldFlowBroker(balance=2000.0)
    notifier = _CaptureNotifier()
    now_ms = int(time.time() * 1000)

    # 建账前已存在的历史生息 -> 必须归档为 BASELINE_PRE_INIT，绝不计入新纪元收益
    broker.yields.append({
        "external_id": "SE_PRE_01",
        "ts_ms": now_ms - 60_000,
        "amount_usdt": 15.0,
        "asset": "USDC",
        "source": "SIMPLE_EARN",
        "note": "历史利息",
    })
    st1 = sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_US_v4",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.35,
    )
    assert st1.new_yield_count == 0
    assert db.get_total_passive_yield() == pytest.approx(0.0)
    assert abs(st1.nav - 1.0) < 1e-6

    # 建账后产生 +80U 生息，空仓资产 2000 -> 2080（> max(50, 2%)），残差必须扣除生息且不误报未知流水
    notifier.messages.clear()
    broker.balance = 2080.0
    broker.yields.append({
        "external_id": "SE_POST_01",
        "ts_ms": int(time.time() * 1000) + 5_000,
        "amount_usdt": 80.0,
        "asset": "USDC",
        "source": "SIMPLE_EARN",
        "note": "活期派息",
    })
    st2 = sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_US_v4",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.35,
    )
    assert st2.new_yield_count == 1
    assert st2.residual_alerted is False
    assert db.get_total_passive_yield() == pytest.approx(80.0)
    assert st2.nav == pytest.approx(2080.0 / 2000.0, abs=1e-6)  # 总净值含息正确抬升

    # 生息接口 503 异常：仅置 yield_sync_degraded=True，绝不污染 flow_sync_degraded，且真实回撤 -40% 仍立刻锁存熔断！
    broker.yield_error = RuntimeError("503 Simple Earn maintenance")
    broker.balance = 1200.0  # 较峰值 2080 回撤 -42.3% > 35%
    st3 = sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_US_v4",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.35,
    )
    assert st3.yield_sync_degraded is True
    assert db.get_state("yield_sync_degraded") == "1"
    assert st3.flow_sync_degraded is False
    assert st3.tripped is True  # 若误将 flow_sync_degraded 置 True，此处会被压成 False 导致熔断失效
    assert st3.dd_pct > 0.35

    # 接口恢复后，yield_sync_degraded 自动清零
    broker.yield_error = None
    st4 = sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_US_v4",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.35,
    )
    assert st4.yield_sync_degraded is False
    assert db.get_state("yield_sync_degraded") == "0"


def test_monthly_three_way_alpha_yield_split_and_dashboard_compat(tmp_path: Path) -> None:
    """验证月报纯交易 Alpha / 闲置生息 / 外部本金三拆精确恒等，以及 Web 看板对新旧两代库 100% 兼容。"""
    db_path = tmp_path / "monthly_split.db"
    db = StateDB(str(db_path))
    ym = datetime.now(timezone.utc).strftime("%Y-%m")
    day1 = f"{ym}-01"
    day2 = f"{ym}-13"

    # 月初 10000U (NAV 1.0)，月中入金 +2000U，月末总资产 12500U -> 策略含息净盈亏 = +500U
    db.record_equity_snapshot(
        real_equity=10000.0, effective_equity=10000.0, peak_equity=10000.0,
        dd_pct=0.0, total_notional=0.0, active_count=0,
        nav=1.0, peak_nav=1.0, shares=10000.0, net_principal=10000.0,
    )
    db.record_capital_flow(
        ts_str=f"{day2}T00:00:00Z", flow_date=day2, direction="DEPOSIT", amount_usdt=2000.0,
        asset="USDC", source="TRANSFER", external_id="FL_1",
        nav_before=1.0, shares_delta=2000.0, equity_after=12000.0, note="入金",
    )
    db.record_equity_snapshot(
        real_equity=12500.0, effective_equity=12500.0, peak_equity=12500.0,
        dd_pct=0.0, total_notional=5000.0, active_count=1,
        nav=1.0417, peak_nav=1.0417, shares=12000.0, net_principal=12000.0,
    )
    # 记入自动生息 +60U + 手动补登 +25U = +85U，纯交易 Alpha 应为 500 - 85 = +415U
    db.record_passive_yield(
        ts_str=f"{day2}T01:00:00Z", yield_date=day2, asset="USDC",
        amount_usdt=60.0, source="SIMPLE_EARN", external_id="Y_AUTO_1", note="活期派息",
    )
    res_m = apply_manual_passive_yield(db, 25.0, asset="USDC", source="MANUAL", note="补登")
    assert res_m["total_yield_usdt"] == pytest.approx(85.0)

    db.record_execution_fill(day2, "NVDAUSDT", "A", "OPEN", 100.0, 100.12, 10.0, 0.5, "开仓", direction=1, category="ENTRY")
    db.record_execution_fill(day2, "NVDAUSDT", "A", "SL_CLOSE", 95.0, 94.81, 10.0, 0.5, "止损", direction=1, category="SL")
    db.record_execution_fill(day2, "NVDAUSDT", "A", "SL_CLOSE", 95.0, 90.00, 10.0, 0.5, "止损 [估算]", direction=1, category="SL")

    m = db.get_monthly_attribution(ym)
    assert m["strategy_pnl_usdt"] == pytest.approx(500.0)
    assert m["passive_yield_usdt"] == pytest.approx(85.0)
    assert m["passive_yield_count"] == 2
    assert m["pure_trading_pnl_usdt"] == pytest.approx(415.0)
    assert m["cum_passive_yield_usdt"] == pytest.approx(85.0)
    assert m["cum_pure_trading_pnl_usdt"] == pytest.approx(415.0)
    assert m["fill_count"] == 2  # [估算] 已被排除
    assert m["slippage_breakdown"]["categories"]["ENTRY"]["avg_bps"] == pytest.approx(12.0, abs=0.05)
    assert m["slippage_breakdown"]["categories"]["SL"]["avg_bps"] == pytest.approx(20.0, abs=0.05)

    sec = "\n".join(format_monthly_capital_section(m))
    assert "纯策略交易 Alpha: <b>+415.00U</b>" in sec
    assert "闲置生息收益: <b>+85.00U</b> (2 笔)" in sec

    # 新库只读看板
    ov = _read_db_overview(db_path)
    assert ov["monthly"]["pure_trading_pnl_usdt"] == pytest.approx(415.0)
    assert ov["monthly"]["passive_yield_usdt"] == pytest.approx(85.0)
    assert ov["monthly"]["entry_avg_slippage_bps"] == pytest.approx(12.0, abs=0.05)
    assert ov["monthly"]["sl_avg_slippage_bps"] == pytest.approx(20.0, abs=0.05)
    html_out = render_dashboard_html(ov, [])
    assert "纯交易 +415.00U | 生息 +85.00U" in html_out
    assert "开 +12.0 / 损 +20.0bps" in html_out

    # 旧库向后兼容（模拟未建 passive_yield 表且 execution_fills 无 category 列的老版本 SQLite）
    legacy_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(legacy_path))
    conn.executescript(
        """
        CREATE TABLE bot_state (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE positions (symbol TEXT PRIMARY KEY, cn_name TEXT, engine TEXT, qty REAL, entry_price REAL, entry_date TEXT, cur_sl REAL, tp_price REAL, status TEXT);
        CREATE TABLE pending_signals (id INTEGER PRIMARY KEY, signal_date TEXT, symbol TEXT, engine TEXT, approval_status TEXT);
        CREATE TABLE equity_snapshots (id INTEGER PRIMARY KEY, ts TEXT, real_equity REAL, peak_equity REAL, dd_pct REAL, leverage REAL, open_positions INTEGER, macro_regime TEXT, nav REAL, peak_nav REAL, net_principal REAL);
        CREATE TABLE trade_history (id INTEGER PRIMARY KEY, exit_date TEXT, engine TEXT, net_pnl_usdt REAL, fee_usdt REAL, funding_usdt REAL);
        CREATE TABLE execution_fills (id INTEGER PRIMARY KEY, trade_date TEXT, engine TEXT, side TEXT, slippage_bps REAL, note TEXT);
        INSERT INTO equity_snapshots(ts, real_equity, peak_equity, dd_pct, leverage, open_positions, macro_regime, nav, peak_nav, net_principal)
        VALUES ('2026-12-01T00:00:00Z', 10000, 10000, 0, 0, 0, 'BULL', 1.0, 1.0, 10000),
               ('2026-12-13T00:00:00Z', 10200, 10200, 0, 0, 0, 'BULL', 1.02, 1.02, 10000);
        INSERT INTO execution_fills(trade_date, engine, side, slippage_bps, note) VALUES ('2026-12-13', 'A', 'OPEN', 8.0, '开仓');
        """
    )
    conn.commit()
    conn.close()
    ov_legacy = _read_db_overview(legacy_path)
    assert ov_legacy["monthly"]["passive_yield_usdt"] == 0.0
    assert ov_legacy["monthly"]["entry_avg_slippage_bps"] == pytest.approx(8.0)
    assert "纯交易" in render_dashboard_html(ov_legacy, [])


def test_telegram_slippage_and_yield_commands_us_and_crypto(tmp_path: Path) -> None:
    """验证美股与加密双引擎 /slippage、/yield（查询、补登、幂等去重）、/status、/monthly 完整指令闭环。"""
    # 1) 美股引擎
    us_db = StateDB(str(tmp_path / "tg_us.db"))
    us_not = _CaptureNotifier()
    us_eng = SopBotEngine(
        settings={"execution": {"mode": "paper"}, "capital": {"capital_cap_usdt": 0.0}},
        macro_cfg={},
        universe=[],
        mode="paper",
        db=us_db,
        broker=_YieldFlowBroker(10000.0),
        fetcher=None,
        notifier=us_not,
    )
    us_db.record_execution_fill("2026-12-13", "NVDAUSDT", "A", "OPEN", 100.0, 100.10, 5.0, 0.2, "开仓", direction=1, category="ENTRY")
    assert us_eng.handle_telegram_update({"message": {"text": "/slippage"}}) == "SLIPPAGE"
    assert "执行滑点体检" in us_not.messages[-1] and "开仓成交" in us_not.messages[-1]

    assert us_eng.handle_telegram_update({"message": {"text": "/yield"}}) == "YIELD_LIST"
    assert "暂无记录" in us_not.messages[-1]
    assert us_eng.handle_telegram_update({"message": {"message_id": 77, "text": "/yield 12.50 SimpleEarn补登"}}) == "YIELD_ADDED"
    assert "闲置生息已登记" in us_not.messages[-1]
    # 相同 Telegram message_id 重放防重
    assert us_eng.handle_telegram_update({"message": {"message_id": 77, "text": "/yield 12.50 SimpleEarn补登"}}) == "YIELD_ERROR"
    assert us_eng.handle_telegram_update({"message": {"text": "/yield"}}) == "YIELD_LIST"
    assert "+12.5000 USDC" in us_not.messages[-1]

    us_db.set_state("yield_sync_degraded", "1")
    assert us_eng.handle_telegram_update({"message": {"text": "/status"}}) == "STATUS"
    assert "生息 +12.50U" in us_not.messages[-1]
    assert "Simple Earn 派息接口读取异常" in us_not.messages[-1]
    assert us_eng.handle_telegram_update({"message": {"text": "/monthly 2026-12"}}) == "MONTHLY"
    assert "开仓 +10.0bp" in us_not.messages[-1]

    # 2) 加密引擎
    cr_db = StateDB(str(tmp_path / "tg_cr.db"))
    cr_not = _CaptureNotifier()
    cr_eng = CryptoBotEngine(
        settings={"execution": {"mode": "paper"}, "capital": {"capital_cap_usdt": 0.0}},
        benchmark_symbol="BTCUSDT",
        cn_names={},
        mode="paper",
        db=cr_db,
        broker=_YieldFlowBroker(5000.0),
        notifier=cr_not,
    )
    cr_db.record_execution_fill("2026-12-13", "ETHUSDT", "DC40", "SL_CLOSE", 3000.0, 3009.0, 0.5, 0.7, "止损", direction=-1, category="SL")
    assert cr_eng.handle_telegram_update({"message": {"text": "/slippage recent"}}) == "SLIPPAGE"
    assert "常规止损" in cr_not.messages[-1] and "+30.0" in cr_not.messages[-1]

    assert cr_eng.handle_telegram_update({"message": {"message_id": 88, "text": "/yield 18.50 LDUSDT月结"}}) == "YIELD_ADDED"
    assert cr_db.get_recent_passive_yields(1)[0]["source"] == "LDUSDT_MANUAL"
    assert cr_eng.handle_telegram_update({"message": {"message_id": 88, "text": "/yield 18.50 LDUSDT月结"}}) == "YIELD_ERROR"
    assert cr_eng.handle_telegram_update({"message": {"text": "/yield"}}) == "YIELD_LIST"
    assert "+18.5000 USDT" in cr_not.messages[-1]

    cr_db.set_state("yield_sync_degraded", "1")
    assert cr_eng.handle_telegram_update({"message": {"text": "/status"}}) == "STATUS"
    assert "生息 +18.50U" in cr_not.messages[-1]
    assert "BFUSD 奖励接口读取异常" in cr_not.messages[-1]
    assert cr_eng.handle_telegram_update({"message": {"text": "/monthly 2026-12"}}) == "MONTHLY"
    assert "止损均滑点 +30.0 bps" in cr_not.messages[-1]
    assert "闲置生息收益: <b>+18.50U</b>" in cr_not.messages[-1]


def test_slippage_alert_not_truncated_when_other_fills_exceed_6x_window(tmp_path: Path) -> None:
    """P1-2: 先写 30 笔 +45bp SL，再写 200 笔 ENTRY/CORE，断言 SQL 原生按分类分页仍精准召回 30 笔并触发告警。"""
    db = StateDB(str(tmp_path / "no_trunc.db"))
    notifier = _CaptureNotifier()
    eng = CryptoBotEngine(
        settings={
            "execution": {"mode": "paper"},
            "monitoring": {"sl_slippage_alert_window": 30, "sl_slippage_alert_bps": 30.0},
        },
        benchmark_symbol="BTCUSDT",
        cn_names={},
        mode="paper",
        db=db,
        broker=_YieldFlowBroker(10000.0),
        notifier=notifier,
    )
    for i in range(30):
        db.record_execution_fill(
            "2026-12-10", "BTCUSDT", "DC40", "SL_CLOSE", 100.0, 100.45, 0.1, 0.05,
            "24H原生止损触发", direction=-1, category="SL",
        )
    # 写入远超 6×30=180 笔的其他品类成交（200 笔）
    for i in range(200):
        cat = "ENTRY" if i % 2 == 0 else "TP"
        side = "OPEN" if cat == "ENTRY" else "TP_CLOSE"
        db.record_execution_fill(
            "2026-12-13", "ETHUSDT", "V6", side, 100.0, 100.0, 0.1, 0.02,
            "高频成交", direction=1, category=cat,
        )

    st = db.get_recent_sl_slippage_stats(30)
    assert st["count"] == 30
    assert st["avg_bps"] == pytest.approx(45.0, abs=0.05)
    eng._check_and_alert_sl_slippage()
    assert len(notifier.messages) == 1
    assert "止损滑点红线告警" in notifier.messages[0]


def test_legacy_short_negative_slippage_migration_backfill(tmp_path: Path) -> None:
    """P1-3: 构造升级前含空头反号滑点 (-35bp) 的老库，初始化 StateDB 后自动回填 direction=-1、category='SL' 并翻正为 +35bp。"""
    legacy_db = tmp_path / "legacy_short.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.executescript(
        """
        CREATE TABLE bot_state (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE positions (
            symbol TEXT PRIMARY KEY, cn_name TEXT NOT NULL, engine TEXT NOT NULL, qty REAL NOT NULL,
            entry_price REAL NOT NULL, initial_sl REAL NOT NULL, cur_sl REAL NOT NULL, tp_price REAL,
            peak_fav REAL NOT NULL, sl_order_id TEXT NOT NULL, tp_order_id TEXT NOT NULL,
            entry_date TEXT NOT NULL, hold_days INTEGER NOT NULL DEFAULT 0, pending_exit INTEGER NOT NULL DEFAULT 0,
            pending_exit_reason TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'OPEN',
            direction INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE pending_signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT, signal_date TEXT NOT NULL, exec_date TEXT NOT NULL,
            symbol TEXT NOT NULL, cn_name TEXT NOT NULL, category TEXT NOT NULL, engine TEXT NOT NULL,
            signal_close REAL NOT NULL, initial_sl REAL NOT NULL, atr14 REAL NOT NULL, atr_pct REAL NOT NULL,
            rs63 REAL NOT NULL, sma5 REAL NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT '',
            approval_status TEXT NOT NULL DEFAULT 'AUTO', approved_at TEXT, status TEXT NOT NULL DEFAULT 'PENDING',
            direction INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, note TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE trade_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, engine TEXT NOT NULL,
            entry_date TEXT NOT NULL, exit_date TEXT NOT NULL, entry_price REAL NOT NULL, exit_price REAL NOT NULL,
            qty REAL NOT NULL, gross_pnl_usdt REAL NOT NULL, fee_usdt REAL NOT NULL, funding_usdt REAL NOT NULL,
            net_pnl_usdt REAL NOT NULL, net_r REAL NOT NULL, exit_reason TEXT NOT NULL,
            direction INTEGER NOT NULL DEFAULT 1, idempotency_key TEXT DEFAULT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE execution_fills (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, trade_date TEXT NOT NULL,
            symbol TEXT NOT NULL, engine TEXT NOT NULL, side TEXT NOT NULL, expected_price REAL NOT NULL,
            filled_price REAL NOT NULL, slippage_bps REAL NOT NULL, qty REAL NOT NULL,
            notional_usdt REAL NOT NULL, fee_usdt REAL NOT NULL, note TEXT NOT NULL DEFAULT '',
            idempotency_key TEXT DEFAULT NULL
        );
        INSERT INTO trade_history(symbol, engine, entry_date, exit_date, entry_price, exit_price, qty, gross_pnl_usdt, fee_usdt, funding_usdt, net_pnl_usdt, net_r, exit_reason, direction, idempotency_key, created_at)
        VALUES ('BTCUSDT', 'DC40', '2026-12-01', '2026-12-05', 100.0, 100.35, 1.0, -0.35, 0.1, 0.0, -0.45, -1.0, '24H原生止损触发', -1, 'OLD_SL_1', '2026-12-05T00:00:00Z');
        -- 升级前按多头公式错算为 ((100.0 - 100.35)/100.0)*10000 = -35.0 bps
        INSERT INTO execution_fills(ts, trade_date, symbol, engine, side, expected_price, filled_price, slippage_bps, qty, notional_usdt, fee_usdt, note, idempotency_key)
        VALUES ('2026-12-05T00:00:00Z', '2026-12-05', 'BTCUSDT', 'DC40', 'SL_CLOSE', 100.0, 100.35, -35.0, 1.0, 100.35, 0.05, '24H原生止损触发', 'OLD_SL_1');
        """
    )
    conn.commit()
    conn.close()

    db = StateDB(str(legacy_db))
    assert db.get_state("exec_fills_v2_migrated") == "1"
    with db._connect() as c2:
        r = c2.execute("SELECT direction, category, slippage_bps FROM execution_fills WHERE idempotency_key = 'OLD_SL_1'").fetchone()
    assert int(r["direction"]) == -1
    assert str(r["category"]) == "SL"
    assert float(r["slippage_bps"]) == pytest.approx(35.0, abs=0.05)


def test_slippage_alert_exception_does_not_abort_sl_guard_or_market_open(tmp_path: Path, monkeypatch) -> None:
    """P1-1: 即使监控配置损坏或数据库统计抛异常，15s 止损守护仍平掉全部破位持仓，且告警异常绝不穿透主循环。"""
    db = StateDB(str(tmp_path / "iso_alert.db"))
    notifier = _CaptureNotifier()
    for sym in ("NVDAUSDT", "AVGOUSDT"):
        db.open_new_position(
            PositionRecord(
                symbol=sym, cn_name=sym, engine="A", qty=5.0,
                entry_price=110.0, initial_sl=100.0, cur_sl=100.0,
                tp_price=None, peak_fav=112.0, sl_order_id="", tp_order_id="", entry_date="2026-12-01",
            )
        )
    broker = _UsSlGuardBroker(
        quotes={"NVDAUSDT": (99.40, 99.45), "AVGOUSDT": (99.30, 99.35)},
        fill_prices={"NVDAUSDT": 99.35, "AVGOUSDT": 99.25},
    )
    eng = SopBotEngine(
        settings={
            "execution": {"mode": "live", "venue": "equity_spot"},
            "capital": {"capital_cap_usdt": 0.0},
            # 故意把 monitoring 值设为 None 测试容错
            "monitoring": {"exec_slippage_alert_window": None, "exec_slippage_alert_bps": None},
        },
        macro_cfg={},
        universe=[
            SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us"),
            SymbolConfig("AVGOUSDT", "AVGO", "avgo.us", "博通", "tech_us"),
        ],
        mode="live",
        db=db,
        broker=broker,
        fetcher=None,
        notifier=notifier,
    )
    # 进一步注入底层查询异常，验证不会中断第 2 只股票止损
    monkeypatch.setattr(db, "get_recent_category_slippage_stats", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("db busy")))
    res = eng.run_client_sl_guard(force_session_open=True)
    assert len(res["triggered"]) == 2
    assert db.get_open_positions() == {}


def test_us_sl_guard_uses_cur_sl_baseline_and_intraday_drop_not_misclassified_as_gap(tmp_path: Path) -> None:
    """P1-4: 盘中先见正常报价 (100.5 > 100.0)，随后同盘连续急跌穿至 99.10 (< 99.2)，必须归为常规 SL 且按 cur_sl=100.0 计 +95bp，严禁误归 GAP_SL。"""
    db = StateDB(str(tmp_path / "intraday_sl.db"))
    notifier = _CaptureNotifier()
    db.open_new_position(
        PositionRecord(
            symbol="TSLAUSDT", cn_name="特斯拉", engine="A", qty=5.0,
            entry_price=110.0, initial_sl=100.0, cur_sl=100.0,
            tp_price=None, peak_fav=112.0, sl_order_id="", tp_order_id="", entry_date="2026-12-01",
        )
    )
    broker = _UsSlGuardBroker(
        quotes={"TSLAUSDT": (100.50, 100.55)},
        fill_prices={"TSLAUSDT": 99.05},
    )
    eng = SopBotEngine(
        settings={
            "execution": {"mode": "live", "venue": "equity_spot"},
            "capital": {"capital_cap_usdt": 0.0},
            "monitoring": {"exec_slippage_alert_window": 1, "exec_slippage_alert_bps": 25.0},
        },
        macro_cfg={},
        universe=[SymbolConfig("TSLAUSDT", "TSLA", "tsla.us", "特斯拉", "tech_us")],
        mode="live",
        db=db,
        broker=broker,
        fetcher=None,
        notifier=notifier,
    )
    # Tick 0: 盘中正常报价 100.50 > cur_sl(100.0)
    r0 = eng.run_client_sl_guard(force_session_open=True)
    assert r0["triggered"] == []
    # Tick 1: 15 秒后盘中快跌至 99.10 (< 99.2)，虽然 >0.8% 但并非跨休市隔夜跳空！
    broker.quotes["TSLAUSDT"] = (99.10, 99.15)
    r1 = eng.run_client_sl_guard(force_session_open=True)
    assert len(r1["triggered"]) == 1

    bd = db.get_slippage_breakdown()
    assert bd["categories"]["GAP_SL"]["count"] == 0
    assert bd["categories"]["SL"]["count"] == 1
    assert bd["categories"]["SL"]["avg_bps"] == pytest.approx(95.0, abs=0.1)  # (100.0 - 99.05)/100.0 * 10000
    assert any("非跳空执行滑点告警" in m for m in notifier.messages)


def test_monthly_attribution_empty_snapshots_does_not_deduct_yield_negative(tmp_path: Path) -> None:
    """P1-6: 无净值快照月份存在 +50U 生息与 0 交易时，纯交易 Alpha 必为 0.0U、含息总盈亏必为 +50.0U（StateDB 与看板双验证）。"""
    db_path = tmp_path / "empty_snap.db"
    db = StateDB(str(db_path))
    ym = datetime.now(timezone.utc).strftime("%Y-%m")
    db.record_passive_yield(
        ts_str=f"{ym}-02T00:00:00Z", yield_date=f"{ym}-02", asset="USDC",
        amount_usdt=50.0, source="SIMPLE_EARN", external_id="Y_EMPTY_1", note="活期派息",
    )
    m = db.get_monthly_attribution(ym)
    assert m["pure_trading_pnl_usdt"] == pytest.approx(0.0)
    assert m["passive_yield_usdt"] == pytest.approx(50.0)
    assert m["strategy_pnl_usdt"] == pytest.approx(50.0)
    assert m["cum_pure_trading_pnl_usdt"] == pytest.approx(0.0)

    ov = _read_db_overview(db_path)
    assert ov["monthly"]["pure_trading_pnl_usdt"] == pytest.approx(0.0)
    assert ov["monthly"]["passive_yield_usdt"] == pytest.approx(50.0)
    assert ov["monthly"]["strategy_pnl_usdt"] == pytest.approx(50.0)


def test_dormant_reinit_archives_prior_epoch_passive_yield(tmp_path: Path) -> None:
    """P1-6: 第一纪元生息 +100U 后全额提现休眠、再入金 2000U 开启新纪元，旧纪元生息必须归档，新纪元累计生息与纯交易均为 0.0U。"""
    db = StateDB(str(tmp_path / "dormant_yield.db"))
    broker = _YieldFlowBroker(balance=2000.0)
    notifier = _CaptureNotifier()

    sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_US_v4",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.35,
    )
    # 第一纪元收息 +100U
    broker.balance = 2100.0
    broker.yields.append({
        "external_id": "SE_EP1",
        "ts_ms": int(time.time() * 1000) + 1000,
        "amount_usdt": 100.0,
        "asset": "USDC",
        "source": "SIMPLE_EARN",
        "note": "第一纪元利息",
    })
    sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_US_v4",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.35,
    )
    assert db.get_total_passive_yield() == pytest.approx(100.0)

    # 全额提现进入休眠
    broker.balance = 0.0
    broker.flows.append({
        "external_id": "WD_ALL",
        "ts_ms": int(time.time() * 1000) + 2000,
        "amount_usdt": -2100.0,
        "asset": "USDC",
        "source": "TRANSFER",
        "note": "全额提现",
    })
    sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_US_v4",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.35,
    )
    assert db.get_state("nav_dormant") == "1"

    # 重新入金 2000U 开启第二纪元 -> 旧纪元生息必须归档为 ARCHIVED_PREV_EPOCH
    broker.balance = 2000.0
    broker.flows.append({
        "external_id": "DEP_EP2",
        "ts_ms": int(time.time() * 1000) + 5000,
        "amount_usdt": 2000.0,
        "asset": "USDC",
        "source": "TRANSFER",
        "note": "新纪元入金",
    })
    st_new = sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_US_v4",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.35,
    )
    assert abs(st_new.nav - 1.0) < 1e-6
    assert abs(st_new.cum_strategy_pnl) < 1e-6
    assert db.get_total_passive_yield() == pytest.approx(0.0)


def test_manual_ldusdt_yield_guards_undo_no_false_residual_and_reset_whitelist(tmp_path: Path) -> None:
    """P1-6 / P2-1 / P2-2 / P2-3: 校验 /yield inf 与超大误输拦截、归属日期、/yield_undo、空仓不误触残差告警、/slippage 参数校验与白名单重置。"""
    db = StateDB(str(tmp_path / "manual_guards.db"))
    broker = _YieldFlowBroker(balance=5000.0)
    notifier = _CaptureNotifier()
    cr_eng = CryptoBotEngine(
        settings={"execution": {"mode": "live"}, "capital": {"capital_cap_usdt": 0.0}},
        benchmark_symbol="BTCUSDT",
        cn_names={},
        mode="live",
        db=db,
        broker=broker,
        notifier=notifier,
    )
    # 建账 5000U
    sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_Crypto_v7",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.40,
    )
    # 1) /yield inf、nan、把日期 202612 错当金额 -> 全部拦截
    for bad_cmd in ("/yield inf", "/yield nan", "/yield 202612 LDUSDT"):
        assert cr_eng.handle_telegram_update({"message": {"text": bad_cmd}}) == "YIELD_ERROR"
    assert db.get_total_passive_yield() == pytest.approx(0.0)

    # 2) /slippage 非法参数拦截且安全转义
    assert cr_eng.handle_telegram_update({"message": {"text": "/slippage <bad>"}}) == "SLIPPAGE_ERROR"
    assert "&lt;bad&gt;" in notifier.messages[-1]

    # 3) 空仓月末手动 /yield 120 2026-11-30 LDUSDT月结，再跑 sync_capital_and_nav 严禁误报 -120U 未知资金变动！
    notifier.messages.clear()
    assert cr_eng.handle_telegram_update({"message": {"message_id": 501, "text": "/yield 120 2026-11-30 LDUSDT月结"}}) == "YIELD_ADDED"
    rec = db.get_recent_passive_yields(1)[0]
    assert rec["yield_date"] == "2026-11-30"
    assert rec["source"] == "LDUSDT_MANUAL"

    st_after = sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_Crypto_v7",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.40,
    )
    assert st_after.residual_alerted is False
    assert not any("/withdraw" in m for m in notifier.messages)

    # 4) /yield_undo 撤销最近一笔手动补登
    assert cr_eng.handle_telegram_update({"message": {"text": "/yield_undo"}}) == "YIELD_UNDONE"
    assert db.get_total_passive_yield() == pytest.approx(0.0)

    # 5) P2-2: --reset-ledger 白名单彻底清掉 resume_probation_active 等残留状态键，仅保留元信息
    db.check_or_bind_runtime_identity("paper", "futures")
    db.set_state("resume_probation_active", "1")
    db.set_state("resume_probation_anchor_nav", "0.75")
    db.set_state("flow_sync_degraded_streak", "5")
    db.set_state("last_tg_offset", "999")
    db.check_or_bind_runtime_identity("live", "futures", allow_reset=True)
    assert db.get_state("resume_probation_active", "") == ""
    assert db.get_state("resume_probation_anchor_nav", "") == ""
    assert db.get_state("flow_sync_degraded_streak", "") == ""
    assert db.get_state("last_tg_offset", "") == "999"
    assert db.get_state("runtime_mode", "") == "live"


def test_r2_audit_thread_local_timeout_negative_backoff_gap_latch_and_index_plan(
    tmp_path: Path, monkeypatch
) -> None:
    """R2-P2-1 / R2-P3-1 / R2-P3-2: 验证线程局部超时隔离、120s 负缓存退避、None 不复用窄窗缓存、夜盘 3-tick 跳空锁存及 SQLite 索引命中。"""
    import threading

    # 1) R2-P2-1 & R2-P3-2: 线程局部超时不串扰其他线程 + 120s 负缓存退避 + None 不误用窄窗缓存
    eq = BinanceEquitySpotAdapter([], api_key="k", api_secret="s", timeout_sec=15)
    calls = {"n": 0}
    other_thread_seen: List[Any] = []
    barrier_in = threading.Event()
    barrier_go = threading.Event()

    def fake_signed_concurrent(method: str, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        calls["n"] += 1
        barrier_in.set()
        barrier_go.wait(timeout=2.0)
        return {"rows": []}

    monkeypatch.setattr(eq, "_signed_request", fake_signed_concurrent)

    def worker_yield() -> None:
        eq.get_passive_yield_records(start_time_ms=int(time.time() * 1000) - 2 * 86400 * 1000)

    t = threading.Thread(target=worker_yield)
    t.start()
    assert barrier_in.wait(timeout=2.0)
    # 另一线程（模拟 run_client_sl_guard）读取 _req_tls 绝不能被污染成 5.0s / 1次
    other_thread_seen.append(getattr(eq._req_tls, "fast_read_timeout", None))
    other_thread_seen.append(getattr(eq._req_tls, "fast_read_max_attempts", None))
    barrier_go.set()
    t.join(timeout=3.0)
    assert other_thread_seen == [None, None]
    assert calls["n"] == 1

    # R2-P3-2: 紧跟窄窗后传入 start_time_ms=None 不得误用 48h 缓存，必须重拉
    barrier_go.set()
    eq.get_passive_yield_records(start_time_ms=None)
    assert calls["n"] == 2

    # R2-P2-1: 失败后进入 120s 负缓存退避，不重打 HTTP
    err_calls = {"n": 0}

    def boom_signed(method: str, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        err_calls["n"] += 1
        raise RuntimeError("503 SAPI down")

    monkeypatch.setattr(eq, "_signed_request", boom_signed)
    with pytest.raises(RuntimeError, match="503 SAPI down"):
        eq.get_passive_yield_records(start_time_ms=int(time.time() * 1000) - 86400 * 1000, force_refresh=True)
    assert err_calls["n"] == 1
    with pytest.raises(RuntimeError, match="负缓存退避中"):
        eq.get_passive_yield_records(start_time_ms=int(time.time() * 1000) - 86400 * 1000)
    assert err_calls["n"] == 1

    # 2) R2-P3-1: 夜盘跳空 -0.9% (bid1=99.10 < 99.2, ask1=99.15 > 99.0) 需 3-tick 确认，首跳锁存后第 3 跳成交仍精准归类 GAP_SL
    db = StateDB(str(tmp_path / "r2_gap.db"))
    db.open_new_position(
        PositionRecord(
            symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=5.0,
            entry_price=110.0, initial_sl=100.0, cur_sl=100.0,
            tp_price=None, peak_fav=112.0, sl_order_id="", tp_order_id="", entry_date="2026-12-01",
        )
    )
    broker = _UsSlGuardBroker(quotes={"NVDAUSDT": (99.10, 99.15)}, fill_prices={"NVDAUSDT": 99.05})
    eng = SopBotEngine(
        settings={"execution": {"mode": "live", "venue": "equity_spot", "sl_guard_offhours_confirm_ticks": 3}},
        macro_cfg={},
        universe=[SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us")],
        mode="live",
        db=db,
        broker=broker,
        fetcher=None,
        notifier=_CaptureNotifier(),
    )
    monkeypatch.setattr("bot.runner.is_us_equity_23x5_open", lambda: True)
    monkeypatch.setattr("bot.runner.is_nyse_rth_now", lambda: False)
    assert eng.run_client_sl_guard()["triggered"] == []
    assert eng.run_client_sl_guard()["triggered"] == []
    r3 = eng.run_client_sl_guard()
    assert len(r3["triggered"]) == 1
    bd = db.get_slippage_breakdown()
    assert bd["categories"]["GAP_SL"]["count"] == 1
    assert bd["categories"]["SL"]["count"] == 0

    # 3) R2-P3-2: 验证 SQLite 查询计划直接命中 idx_execution_fills_cat_id 复合索引（非全表扫描）
    with db._connect() as conn:
        plan_rows = conn.execute(
            "EXPLAIN QUERY PLAN SELECT slippage_bps FROM execution_fills WHERE category IN ('SL') AND note NOT LIKE '%[估算]%' ORDER BY id DESC LIMIT 30"
        ).fetchall()
    plan_txt = " | ".join(str(r["detail"]) for r in plan_rows)
    assert "idx_execution_fills_cat_id" in plan_txt
