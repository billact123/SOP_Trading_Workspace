"""Telegram 双向审批/远程指令、min_sd_atr 安全护栏与只读 Web 看板安全单测。"""

from __future__ import annotations

import base64
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from bot.core.models import AccountSnapshot, ContractSpec, SignalCandidate
from bot.core.portfolio import compute_order_plan
from bot.notify.telegram_bot import TelegramNotifier
from bot.runner import SopBotEngine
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
    finally:
        srv.shutdown()
        srv.server_close()
