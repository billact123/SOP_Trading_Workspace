"""第五轮独立洁净室审计整改（P2-2/4.4、4.3、4.5、4.6、P2-5 与分支3移除引擎C）专项回归测试。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

import pytest

from bot.core.capital_ledger import NavStatus, sync_capital_and_nav
from bot.core.models import AccountSnapshot, Bar, ContractSpec, ExecutionResult, PositionRecord, SymbolConfig
from bot.core.rebalance_monitor import (
    evaluate_cross_account_rebalance,
    format_rebalance_card,
    read_latest_equity_from_db_with_status,
)
from bot.core.strategy_us_v3b import StrategyUsV4
from bot.crypto_runner import CryptoBotEngine
from bot.data.calendar_us import ET_TZ, is_us_settlement_blackout_now
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.runner import SopBotEngine
from bot.storage.state_db import StateDB


class _CaptureNotifier:
    def __init__(self) -> None:
        self.messages: List[str] = []

    def send_message(self, text: str, reply_markup=None) -> bool:
        self.messages.append(text)
        return True

    def clear_inline_buttons(self, message_id: int) -> None:
        return None

    def answer_callback_query(self, cb_id: str, text: str = "") -> None:
        return None


def _spec(sym: str) -> ContractSpec:
    return ContractSpec(sym, "TRADING", "EQUITY", 0.01, 0.001, 0.001, 1.0)


def test_rebalance_15pct_cap_sibling_error_alert_and_audit(tmp_path: Path, caplog):
    """P2-2 + 4.4: 单次调拨 <=15% 上限、兄弟库缺失告警不静默、触发时落盘审计留痕。"""
    # 1) 极端偏离 95000 / 5000 (加密应 35000, 原始偏离 30000 > 15% * 100000 = 15000)
    res = evaluate_cross_account_rebalance(95000.0, 5000.0)
    assert res["needs_rebalance"] is True
    assert res["capped"] is True
    assert res["raw_transfer_amount_usdt"] == pytest.approx(30000.0)
    assert res["transfer_amount_usdt"] == pytest.approx(15000.0)
    card = format_rebalance_card(res)
    assert "单次调拨上限保护已生效" in card

    # 2) 兄弟库缺失时记录日志并返回明确错误
    with caplog.at_level(logging.WARNING):
        val, err = read_latest_equity_from_db_with_status(str(tmp_path / "missing_sibling.db"))
    assert val is None
    assert err is not None and "不存在" in err
    assert any("跨赛道再平衡读取失败" in r.message for r in caplog.records)

    # 3) run_daily_rebalance_check 兄弟库缺失发 Telegram 告警，存在且超 ±8% 发卡片并落盘
    class _RebalBroker:
        supports_native_stop_loss = False
        def get_account_snapshot(self):
            return AccountSnapshot(13000.0, 13000.0, 0.0, 0.0, 0)

    db_us = StateDB(str(tmp_path / "us_rb.db"))
    nt_us = _CaptureNotifier()
    eng_us = SopBotEngine(
        {"execution": {"mode": "paper"}, "capital": {}, "strategy_us_v4": {}},
        {}, [], "paper", db_us, _RebalBroker(), None, nt_us,  # type: ignore[arg-type]
    )
    r_err = eng_us.run_daily_rebalance_check(sibling_db_path=str(tmp_path / "no_sib.db"), force=True)
    assert "error" in r_err
    assert db_us.get_state("rebalance_sibling_error")
    assert any("跨赛道再平衡巡检异常" in m for m in nt_us.messages)

    sib_db = StateDB(str(tmp_path / "sib_cr.db"))
    sib_db.set_state("nav_last_equity", "2000.0")  # 总 15000, 加密 13.3% vs 目标 35%, 偏离 -21.7%
    nt_us.messages.clear()
    r_ok = eng_us.run_daily_rebalance_check(sibling_db_path=str(tmp_path / "sib_cr.db"), force=True)
    assert r_ok["needs_rebalance"] is True
    assert db_us.get_state("rebalance_sibling_error") == ""
    assert "needs_rebalance" in db_us.get_state("last_rebalance_alert_json")
    assert any("再平衡调拨" in m for m in nt_us.messages)


def test_breaker_resume_reanchor_and_probation_relatch(tmp_path: Path):
    """4.3: 熔断时间戳、/resume 冷却提示、NAV/0.90 重锚以及试运行期再跌 -15% 立即重新锁存。"""
    for is_crypto in (False, True):
        db = StateDB(str(tmp_path / f"rb_{'cr' if is_crypto else 'us'}.db"))
        db.save_nav_state_atomic(
            shares=10000.0, peak_nav=1.0, net_principal=10000.0,
            last_equity=6000.0, last_sync_ms=1, peak_equity=10000.0,
        )
        db.set_state("nav_initialized", "1")
        db.set_paused(True)
        db.set_state("breaker_latched", "1")
        db.set_state("breaker_latched_at_utc", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))

        state = {"eq": 6000.0}

        class _Broker:
            supports_native_stop_loss = is_crypto
            def get_account_snapshot(self):
                return AccountSnapshot(state["eq"], state["eq"], 0.0, 0.0, 0)
            def get_capital_flows(self, start_time_ms=None):
                return []
            def get_funding_income(self, start_time_ms=None):
                return []
            def get_exchange_positions(self):
                return {}
            def get_open_orders(self):
                return []

        nt = _CaptureNotifier()
        if is_crypto:
            eng = CryptoBotEngine(
                {"execution": {"mode": "paper"}, "capital": {"max_dd_breaker_pct": 0.40}},
                "BTCUSDT", {}, "paper", db, _Broker(), nt,  # type: ignore[arg-type]
            )
        else:
            eng = SopBotEngine(
                {"execution": {"mode": "paper"}, "capital": {"max_dd_breaker_pct": 0.35}, "strategy_us_v4": {}},
                {}, [], "paper", db, _Broker(), None, nt,  # type: ignore[arg-type]
            )

        assert eng.handle_telegram_update({"message": {"text": "/resume"}}) == "RESUME_PROMPTED"
        assert any("冷却提示" in m for m in nt.messages)

        import json
        tok = json.loads(db.get_state("pending_resume_json"))["token"]
        assert eng.handle_telegram_update({
            "callback_query": {"id": "cb1", "data": f"RESUME_CONFIRM:{tok}", "message": {"message_id": 1}}
        }) == "RESUMED"
        assert db.get_state("breaker_latched") == "0"
        assert db.get_state("resume_probation_active") == "1"
        assert float(db.get_state("nav_peak")) == pytest.approx(0.60 / 0.90, rel=1e-4)

        # 试运行期再跌 -15% (0.60 * 0.85 = 0.51 -> eq=5000, NAV=0.50) -> 立即重新锁存
        state["eq"] = 5000.0
        eng.run_watchdog()
        assert db.is_paused() is True
        assert db.get_state("breaker_latched") == "1"
        assert db.get_state("resume_probation_active") == "0"
        assert float(db.get_state("nav_peak")) == pytest.approx(0.50, rel=1e-4)
        assert any("试运行期二次熔断已锁存" in m for m in nt.messages)


def test_live_reconciliation_mismatch_auto_pause_both_runners(tmp_path: Path):
    """4.6: live 模式下连续 3 次持仓对账不一致自动触发 /pause 并告警，paper 模式不误触发。"""
    for is_crypto in (False, True):
        db = StateDB(str(tmp_path / f"recon_{'cr' if is_crypto else 'us'}.db"))
        db.open_new_position(
            PositionRecord(
                symbol="BTCUSDT" if is_crypto else "NVDAUSDT",
                cn_name="测试", engine="DC" if is_crypto else "A",
                qty=10.0, entry_price=100.0, initial_sl=90.0, cur_sl=90.0,
                tp_price=None, peak_fav=100.0, sl_order_id="SL1", tp_order_id="",
                entry_date="2026-12-10",
            )
        )

        class _MismatchBroker:
            supports_native_stop_loss = is_crypto
            def get_exchange_positions(self):
                sym = "BTCUSDT" if is_crypto else "NVDAUSDT"
                return {sym: {"qty": 5.0, "entryPrice": 100.0, "markPrice": 100.0}}  # 50% 数量不一致
            def get_open_orders(self):
                return [{"symbol": "BTCUSDT" if is_crypto else "NVDAUSDT", "type": "STOP_MARKET"}]
            def get_account_snapshot(self):
                return AccountSnapshot(10000.0, 10000.0, 0.0, 500.0, 1)
            def get_capital_flows(self, start_time_ms=None):
                return []
            def get_funding_income(self, start_time_ms=None):
                return []

        nt = _CaptureNotifier()
        if is_crypto:
            eng = CryptoBotEngine(
                {"execution": {"mode": "live"}, "capital": {"max_dd_breaker_pct": 0.40}},
                "BTCUSDT", {}, "live", db, _MismatchBroker(), nt,  # type: ignore[arg-type]
            )
        else:
            eng = SopBotEngine(
                {"execution": {"mode": "live"}, "capital": {"max_dd_breaker_pct": 0.35}, "strategy_us_v4": {}},
                {}, [], "live", db, _MismatchBroker(), None, nt,  # type: ignore[arg-type]
            )

        eng.run_watchdog()
        assert db.is_paused() is False
        eng.run_watchdog()
        assert db.is_paused() is False
        eng.run_watchdog()
        assert db.is_paused() is True
        assert any("连续3次持仓对账不一致，已自动 /pause" in m for m in nt.messages)


def test_us_settlement_blackout_and_p2_5_non_silent_degraded(tmp_path: Path, monkeypatch, caplog):
    """4.5 美东 19:00-20:00 清算空窗禁单 + P2-5 关键路径异常记录/告警不静默。"""
    dt_blk = datetime(2026, 12, 10, 19, 30, tzinfo=ET_TZ)
    dt_ok = datetime(2026, 12, 10, 10, 0, tzinfo=ET_TZ)
    assert is_us_settlement_blackout_now(dt_blk) is True
    assert is_us_settlement_blackout_now(dt_ok) is False

    # P2-5: BinanceEquitySpotAdapter 行情失败设置降级标志并记警告
    adapter = BinanceEquitySpotAdapter(universe=[SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "stock")])
    monkeypatch.setattr(adapter, "_fetch_wallet_rows", lambda: [{"asset": "NVDA", "free": "2.0", "locked": "0.0"}])
    monkeypatch.setattr(adapter, "get_last_price", lambda s: (_ for _ in ()).throw(RuntimeError("quote down")))
    with caplog.at_level(logging.WARNING):
        pos_map = adapter.get_exchange_positions()
    assert adapter.last_position_quote_degraded is True
    assert "NVDAUSDT" in pos_map
    assert any("市值估值已降级为0" in r.message for r in caplog.records)

    # P2-5: run_watchdog 净值快照异常记录 nav_snapshot_degraded=1 并发告警
    db = StateDB(str(tmp_path / "wd_deg.db"))
    nt = _CaptureNotifier()

    class _SnapErrBroker:
        supports_native_stop_loss = False
        def get_exchange_positions(self):
            return {}
        def get_open_orders(self):
            return []
        def get_account_snapshot(self):
            raise RuntimeError("wallet timeout")
        def get_capital_flows(self, start_time_ms=None):
            return []

    eng = SopBotEngine(
        {"execution": {"mode": "live"}, "capital": {}, "strategy_us_v4": {}},
        {}, [], "live", db, _SnapErrBroker(), None, nt,  # type: ignore[arg-type]
    )
    res = eng.run_watchdog()
    assert "snapshot_error" in res
    assert db.get_state("nav_snapshot_degraded") == "1"
    assert any("净值快照降级" in m for m in nt.messages)


def test_branch3_disable_engine_c():
    """分支 3: StrategyUsV4(enable_c=False) 精确屏蔽引擎 C，不影响引擎 A 与默认兼容。"""
    def _bars(closes: List[float]) -> List[Bar]:
        out = []
        base_ms = 1700000000000
        for idx, c in enumerate(closes):
            d = f"2025-{(idx // 28) + 1:02d}-{(idx % 28) + 1:02d}"
            out.append(Bar(base_ms + idx * 86400000, base_ms + idx * 86400000, d, 2025, c * 0.99, c * 1.02, c * 0.98, c, 1_000_000.0))
        return out

    # 构造 220 根强牛日线，末尾 2 根急跌使 RSI(2) <= 3 触发引擎 C
    closes = [100.0 + i * 0.5 for i in range(218)] + [200.0, 190.0]
    bars = _bars(closes)
    qqq = _bars([400.0 + i * 0.4 for i in range(220)])
    spy = _bars([500.0 + i * 0.3 for i in range(220)])
    vix = _bars([15.0 for _ in range(220)])
    uni = [SymbolConfig("TSLAUSDT", "TSLA", "tsla.us", "特斯拉", "stock")]

    ev_on = StrategyUsV4({"enable_c": True, "min_atr_pct": 0.1}).evaluate_post_close(
        {"TSLAUSDT": bars}, qqq, spy, vix, uni, {}
    )
    ev_off = StrategyUsV4({"enable_c": False, "min_atr_pct": 0.1}).evaluate_post_close(
        {"TSLAUSDT": bars}, qqq, spy, vix, uni, {}
    )
    assert any(c.engine == "C" for c in ev_on.new_candidates)
    assert not any(c.engine == "C" for c in ev_off.new_candidates)
