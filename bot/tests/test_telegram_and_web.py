"""Telegram 双向审批/远程指令、min_sd_atr 安全护栏与只读 Web 看板安全单测。"""

from __future__ import annotations

import base64
import json
import logging
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from bot.core.models import AccountSnapshot, ContractSpec, ExecutionResult, PositionRecord, SignalCandidate
from bot.core.portfolio import compute_order_plan
from bot.notify.telegram_bot import TelegramNotifier
from bot.runner import SopBotEngine, setup_logging
from bot.storage.state_db import StateDB
from bot.web.dashboard import create_dashboard_server


class _DummyBroker:
    def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            total_margin_balance=1000.0,
            available_balance=900.0,
            total_notional=120.0,
            unrealized_pnl=0.0,
            open_positions_count=0,
        )


def test_min_sd_atr_blocks_extreme_gap_near_sl():
    """验证 min_sd_atr=0.5 彻底拦截次日开盘贴近止损的异常高杠杆单。"""
    spec = ContractSpec(
        symbol="AMZNUSDT",
        status="TRADING",
        contract_type="TRADIFI_PERPETUAL",
        step_size=0.1,
        min_qty=0.1,
        min_notional=5.0,
        tick_size=0.01,
    )
    plan = compute_order_plan(
        real_equity=10000.0,
        capital_cap_usdt=10000.0,
        symbol="AMZNUSDT",
        engine="A",
        entry_est=105.26,
        initial_sl=105.17,
        atr14=3.50,
        current_total_notional=0.0,
        spec=spec,
        min_sd_atr=0.5,
    )
    assert not plan.accepted
    assert "逼近止损" in plan.reject_reason


def test_telegram_approval_and_remote_commands(tmp_path: Path):
    """验证 Telegram 半自动按钮审批与 /pause /resume /status 远程控制闭环。"""
    db = StateDB(str(tmp_path / "test.db"))
    cand = SignalCandidate(
        signal_date="2026-12-04",
        symbol="NVDAUSDT",
        cn_name="英伟达",
        category="tech_us",
        engine="A",
        signal_close=140.0,
        initial_sl=132.0,
        atr14=4.0,
        atr_pct=2.85,
        rs63=0.22,
        sma5=138.0,
        reason="放量突破",
    )
    db.save_pending_signals([cand], "2026-12-07", approval_status="PENDING_APPROVAL")
    sig = db.get_pending_signals("2026-12-07")[0]
    sig_id = int(sig["id"])

    settings = {
        "execution": {"mode": "semi_auto"},
        "capital": {"capital_cap_usdt": 1000.0},
        "strategy_us_v4": {"min_atr_pct": 2.5},
    }
    notifier = TelegramNotifier(bot_token="", chat_id="")
    eng = SopBotEngine(settings, {}, [], "semi_auto", db, _DummyBroker(), None, notifier)

    res = eng.handle_telegram_update(
        {"callback_query": {"id": "cb1", "data": f"APPROVE:{sig_id}", "message": {"message_id": 10}}}
    )
    assert res == "APPROVED"
    assert db.get_pending_signal_by_id(sig_id)["approval_status"] == "APPROVED"

    assert eng.handle_telegram_update({"message": {"text": "/pause"}}) == "PAUSED"
    assert db.is_paused() is True
    assert eng.handle_telegram_update({"message": {"text": "/resume"}}) == "RESUMED"
    assert db.is_paused() is False
    assert eng.handle_telegram_update({"message": {"text": "/status"}}) == "STATUS"


def test_web_dashboard_requires_password_and_enforces_basic_auth(tmp_path: Path):
    """验证只读 Web 看板未设密码拒绝启动，且强制 Basic Auth 鉴权。"""
    db_path = tmp_path / "web.db"
    StateDB(str(db_path)).set_state("paused", "0")

    with pytest.raises(ValueError):
        create_dashboard_server("127.0.0.1", 0, str(db_path), str(tmp_path), "admin", "")

    srv = create_dashboard_server("127.0.0.1", 0, str(db_path), str(tmp_path), "admin", "StrongPass123!")
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # 1) /health 无需鉴权
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as r:
            assert r.status == 200
            assert b'"readonly":true' in r.read()

        # 2) 无密码访问首页必须返回 401
        with pytest.raises(urllib.error.HTTPError) as ei:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3)
        assert ei.value.code == 401

        # 3) 正确密码返回 200 且包含中文看板内容
        token = base64.b64encode(b"admin:StrongPass123!").decode("ascii")
        req = urllib.request.Request(f"http://127.0.0.1:{port}/", headers={"Authorization": f"Basic {token}"})
        with urllib.request.urlopen(req, timeout=3) as r:
            assert r.status == 200
            body = r.read().decode("utf-8")
            assert "SOP_US_v4" in body
            assert "只读隔离" in body
            assert "本月归因" in body
    finally:
        srv.shutdown()
        srv.server_close()


def test_setup_logging_silences_apscheduler_heartbeat(tmp_path: Path):
    """验证 setup_logging 自动将 APScheduler 5 秒轮询心跳日志静音至 WARNING。"""
    setup_logging(str(tmp_path / "logs"))
    assert logging.getLogger("apscheduler.executors.default").level == logging.WARNING
    assert logging.getLogger("apscheduler.scheduler").level == logging.WARNING


def test_monthly_attribution_and_telegram_monthly(tmp_path: Path):
    """验证成交滑点记录、月度归因聚合与 Telegram /monthly 指令闭环。"""
    db = StateDB(str(tmp_path / "monthly.db"))
    pos = PositionRecord(
        symbol="NVDAUSDT",
        cn_name="英伟达",
        engine="A",
        qty=2.0,
        entry_price=140.0,
        initial_sl=130.0,
        cur_sl=135.0,
        tp_price=None,
        peak_fav=152.0,
        sl_order_id="sl1",
        tp_order_id="",
        entry_date="2026-12-01",
    )
    db.record_trade_history(pos, "2026-12-05", 150.0, 0.29, 0.11, "追踪止损平仓")
    slip_open = db.record_execution_fill("2026-12-01", "NVDAUSDT", "A", "OPEN", 140.0, 140.14, 2.0, 0.14, "开仓")
    assert abs(slip_open - 10.0) < 1e-6

    m = db.get_monthly_attribution("2026-12")
    assert m["trade_count"] == 1
    assert m["win_count"] == 1
    assert abs(m["net_pnl_usdt"] - 19.6) < 1e-6
    assert m["fill_count"] == 1
    assert abs(m["avg_slippage_bps"] - 10.0) < 1e-6

    settings = {
        "execution": {"mode": "paper"},
        "capital": {"capital_cap_usdt": 1000.0},
        "strategy_us_v4": {"min_atr_pct": 2.5},
    }
    eng = SopBotEngine(settings, {}, [], "paper", db, _DummyBroker(), None, TelegramNotifier(bot_token="", chat_id=""))
    assert eng.handle_telegram_update({"message": {"text": "/monthly 2026-12"}}) == "MONTHLY"


class _DummyFlattenBroker(_DummyBroker):
    def __init__(self) -> None:
        self.closed_symbols: list[str] = []
        self.live_positions = {"NVDAUSDT": {"qty": 2.0, "entryPrice": 140.0, "unRealizedProfit": 10.0, "notional": 290.0}}

    def get_exchange_positions(self):
        return dict(self.live_positions)

    def get_contract_specs(self, symbols=None):
        return {
            "NVDAUSDT": ContractSpec(
                symbol="NVDAUSDT",
                status="TRADING",
                contract_type="TRADIFI_PERPETUAL",
                tick_size=0.01,
                step_size=0.01,
                min_qty=0.01,
                min_notional=5.0,
            )
        }

    def get_book_ticker(self, symbol: str):
        return (145.0, 145.05)

    def close_position_protective(self, symbol: str, pos_qty: float, spec: ContractSpec, exit_slippage_pct: float = 0.0015):
        self.closed_symbols.append(symbol)
        self.live_positions.pop(symbol, None)
        return ExecutionResult(success=True, symbol=symbol, action="CLOSE", filled_qty=pos_qty, avg_price=144.95, message="已平仓")


def test_telegram_flatten_two_step_confirmation_and_cancel(tmp_path: Path):
    """验证 /flatten 空仓拦截、取消不平仓、确认后全平并自动暂停、令牌一次性防重放。"""
    db = StateDB(str(tmp_path / "flatten.db"))
    settings = {
        "execution": {"mode": "semi_auto", "exit_slippage_pct": 0.0015},
        "capital": {"capital_cap_usdt": 1000.0},
        "strategy_us_v4": {"min_atr_pct": 2.5},
    }
    broker = _DummyFlattenBroker()
    broker.live_positions.clear()
    eng = SopBotEngine(settings, {}, [], "semi_auto", db, broker, None, TelegramNotifier(bot_token="", chat_id=""))

    # 1) 空仓直接返回 FLATTEN_EMPTY
    assert eng.handle_telegram_update({"message": {"text": "/flatten"}}) == "FLATTEN_EMPTY"

    # 2) 写入 1 笔持仓后触发二次确认并点击取消
    broker.live_positions["NVDAUSDT"] = {"qty": 2.0, "entryPrice": 140.0, "unRealizedProfit": 10.0, "notional": 290.0}
    db.upsert_position(
        PositionRecord(
            symbol="NVDAUSDT",
            cn_name="英伟达",
            engine="A",
            qty=2.0,
            entry_price=140.0,
            initial_sl=130.0,
            cur_sl=135.0,
            tp_price=None,
            peak_fav=146.0,
            sl_order_id="sl1",
            tp_order_id="",
            entry_date="2026-12-01",
        )
    )
    assert eng.handle_telegram_update({"message": {"text": "/flatten"}}) == "FLATTEN_PROMPTED"
    tok1 = json.loads(db.get_state("pending_flatten_json"))["token"]
    assert eng.handle_telegram_update({"callback_query": {"id": "c1", "data": f"FLATTEN_CANCEL:{tok1}", "message": {"message_id": 20}}}) == "FLATTEN_CANCELLED"
    assert db.is_paused() is False
    assert "NVDAUSDT" in db.get_open_positions()

    # 3) 重新 /flatten 并点击确认：自动暂停、清空持仓、写账本与滑点，重放失效
    assert eng.handle_telegram_update({"message": {"text": "/flatten"}}) == "FLATTEN_PROMPTED"
    tok2 = json.loads(db.get_state("pending_flatten_json"))["token"]
    assert eng.handle_telegram_update({"callback_query": {"id": "c2", "data": f"FLATTEN_CONFIRM:{tok2}", "message": {"message_id": 21}}}) == "FLATTENED"
    assert db.is_paused() is True
    assert broker.closed_symbols == ["NVDAUSDT"]
    assert len(db.get_open_positions()) == 0
    assert len(db.get_recent_trades(10)) == 1
    assert eng.handle_telegram_update({"callback_query": {"id": "c3", "data": f"FLATTEN_CONFIRM:{tok2}", "message": {"message_id": 21}}}) == "FLATTEN_EXPIRED"


def test_telegram_html_400_falls_back_to_plain_text_and_redacts_token(caplog):
    """验证 Telegram HTML 400 自动降级纯文本重发，且所有异常日志均脱敏 Bot Token。"""
    secret_token = "999999999:AAFakeSecretTokenForUnitTest12345"
    notifier = TelegramNotifier(bot_token=secret_token, chat_id="123456")
    sent_payloads: list[dict] = []

    class _Resp:
        def __init__(self, status_code: int, text: str = ""):
            self.status_code = status_code
            self.text = text

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code} for https://api.telegram.org/bot{secret_token}/sendMessage")

    def fake_post(url, json=None, timeout=None):
        sent_payloads.append(dict(json or {}))
        if len(sent_payloads) == 1:
            return _Resp(400, f"Bad Request: unsupported tag near bot{secret_token}")
        return _Resp(200, '{"ok":true}')

    notifier.session.post = fake_post
    with caplog.at_level(logging.WARNING):
        ok = notifier.send_message("⚠️ <b>数据告警</b>: 2026-12-04<2026-12-07")
    assert ok is True
    assert len(sent_payloads) == 2
    assert sent_payloads[0].get("parse_mode") == "HTML"
    assert "parse_mode" not in sent_payloads[1]
    assert "<b>" not in sent_payloads[1]["text"]
    assert "2026-12-04<2026-12-07" in sent_payloads[1]["text"]
    assert secret_token not in caplog.text

    # 验证彻底失败时日志同样不泄露 Token
    caplog.clear()
    notifier.session.post = lambda url, json=None, timeout=None: _Resp(500, "Server Error")
    with caplog.at_level(logging.ERROR):
        ok2 = notifier.send_message("test")
    assert ok2 is False
    assert secret_token not in caplog.text
    assert "***" in caplog.text


def test_monthly_attribution_splits_satellite_and_core(tmp_path: Path):
    """验证月度归因将卫星策略(A/C)与核卫底仓(CORE)拆分统计，CORE 腾挪不稀释卫星胜率与均 R。"""
    db = StateDB(str(tmp_path / "monthly_split.db"))
    sat_pos = PositionRecord(
        symbol="NVDAUSDT",
        cn_name="英伟达",
        engine="A",
        qty=2.0,
        entry_price=140.0,
        initial_sl=130.0,
        cur_sl=135.0,
        tp_price=None,
        peak_fav=152.0,
        sl_order_id="sl1",
        tp_order_id="",
        entry_date="2026-12-01",
    )
    core_pos = PositionRecord(
        symbol="QQQUSDT",
        cn_name="纳指100 ETF",
        engine="CORE",
        qty=10.0,
        entry_price=500.0,
        initial_sl=0.0,
        cur_sl=0.0,
        tp_price=None,
        peak_fav=505.0,
        sl_order_id="MACRO_SHIELD",
        tp_order_id="",
        entry_date="2026-12-02",
    )
    db.record_trade_history(sat_pos, "2026-12-05", 150.0, 0.29, 0.0, "追踪止损平仓")
    db.record_trade_history(core_pos, "2026-12-06", 495.0, 1.0, 0.0, "为卫星NVDAUSDT开仓腾挪现金", qty_override=2.0)
    db.record_trade_history(core_pos, "2026-12-07", 506.0, 1.0, 0.0, "宏观早警半仓减持QQQ", qty_override=2.0)

    m = db.get_monthly_attribution("2026-12")
    assert m["trade_count"] == 3
    assert m["sat_trade_count"] == 1
    assert m["sat_win_count"] == 1
    assert m["sat_win_rate_pct"] == 100.0
    assert m["sat_avg_net_r"] > 0.9
    assert m["core_trade_count"] == 2
    assert abs(m["core_net_pnl_usdt"] - ((-10.0 - 1.0) + (12.0 - 1.0))) < 1e-6
    assert abs(m["net_pnl_usdt"] - (m["sat_net_pnl_usdt"] + m["core_net_pnl_usdt"])) < 1e-6

    settings = {
        "execution": {"mode": "paper"},
        "capital": {"capital_cap_usdt": 10000.0},
        "strategy_us_v4": {"min_atr_pct": 2.5},
    }
    eng = SopBotEngine(settings, {}, [], "paper", db, _DummyBroker(), None, TelegramNotifier(bot_token="", chat_id=""))
    report = eng.format_monthly_report("2026-12")
    assert "卫星策略(A/C): 1 笔 | 胜率 100.0%" in report
    assert "核卫底仓(CORE): 2 次卖出调仓" in report


def test_market_open_sends_telegram_execution_summary(tmp_path: Path):
    """验证美东 09:32 开盘完成核卫扫入/卫星开仓后主动推送中文开盘执行战报。"""
    db = StateDB(str(tmp_path / "open_notify.db"))
    db.set_state("last_macro_json", json.dumps({"regime": 2, "regime_text": "强牛"}))

    class _OpenBroker(_DummyBroker):
        supports_native_stop_loss = False

        def get_exchange_positions(self):
            return {}

        def get_open_orders(self):
            return []

        def get_account_snapshot(self) -> AccountSnapshot:
            return AccountSnapshot(
                total_margin_balance=10000.0,
                available_balance=10000.0,
                total_notional=0.0,
                unrealized_pnl=0.0,
                open_positions_count=0,
            )

        def get_contract_specs(self, symbols=None):
            return {
                "QQQUSDT": ContractSpec(
                    symbol="QQQUSDT",
                    status="TRADING",
                    contract_type="EQUITY_SPOT",
                    tick_size=0.01,
                    step_size=0.0001,
                    min_qty=0.0001,
                    min_notional=5.0,
                )
            }

        def get_book_ticker(self, symbol: str):
            return (500.0, 500.05)

        def open_position_with_protection(self, symbol, engine, qty, initial_sl, spec, **kwargs):
            return ExecutionResult(
                success=True,
                symbol=symbol,
                action="OPEN",
                filled_qty=qty,
                avg_price=500.05,
                message="已买入",
            )

    sent_msgs: list[str] = []
    notifier = TelegramNotifier(bot_token="", chat_id="")
    notifier.send_message = lambda text, reply_markup=None: (sent_msgs.append(text) or True)

    settings = {
        "execution": {"venue": "equity_spot", "mode": "paper", "entry_slippage_pct": 0.0015},
        "capital": {"capital_cap_usdt": 10000.0, "max_dd_breaker_pct": 0.35},
        "strategy_us_v4": {"enable_b": False, "min_atr_pct": 2.5},
        "core_sweep": {
            "enabled": True,
            "symbol": "QQQUSDT",
            "max_qqq_pct": 1.0,
            "rebalance_deadband_pct": 0.05,
            "regime2_mult": 1.0,
            "regime1_mult": 0.5,
            "regime_bear_mult": 0.0,
        },
        "liquidity": {"min_24h_vol_usdt": 5000000.0, "max_spread_pct": 0.0025},
    }
    eng = SopBotEngine(settings, {}, [], "paper", db, _OpenBroker(), None, notifier)
    res = eng.run_market_open(dry_run=False, exec_date_override="2026-12-08")
    assert res["core_rebalance"]["action"] == "BUY"
    assert any("开盘执行战报" in m and "核卫扫入买入" in m and "QQQUSDT" in m for m in sent_msgs)
