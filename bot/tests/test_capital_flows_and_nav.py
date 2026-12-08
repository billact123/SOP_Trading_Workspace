"""基金份额净值（NAV）、外部出入金自动识别、真实 8H 资金费与双维度月报单测。"""

from __future__ import annotations

import base64
import time
import urllib.request
import threading
from datetime import datetime, timezone
from pathlib import Path

from bot.core.capital_ledger import apply_manual_capital_flow, sync_capital_and_nav
from bot.core.models import AccountSnapshot, ContractSpec, ExecutionResult, PositionRecord, SignalCandidate
from bot.core.portfolio import compute_order_plan
from bot.core.strategy_crypto_v7 import compute_crypto_order_plan
from bot.crypto_runner import CryptoBotEngine
from bot.exchange.paper_broker import PaperBrokerAdapter
from bot.notify.telegram_bot import TelegramNotifier
from bot.runner import SopBotEngine
from bot.storage.state_db import StateDB
from bot.web.dashboard import create_dashboard_server


class _CaptureNotifier(TelegramNotifier):
    def __init__(self) -> None:
        super().__init__(bot_token="", chat_id="")
        self.messages: list[str] = []

    def send_message(self, text: str, reply_markup=None) -> bool:  # type: ignore[override]
        self.messages.append(text)
        return True


class _LiveFlowBroker:
    """模拟币安实盘适配器：支持动态净值、外部划转流水、真实 8H 资金费与开仓检查。"""

    def __init__(self, balance: float = 10000.0, supports_native: bool = True) -> None:
        self.balance = balance
        self._supports_native = supports_native
        self.flows: list[dict] = []
        self.fundings: list[dict] = []
        self.open_count = 0

    @property
    def supports_native_stop_loss(self) -> bool:
        return self._supports_native

    def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            total_margin_balance=self.balance,
            available_balance=self.balance,
            unrealized_pnl=0.0,
            total_notional=0.0,
            open_positions_count=self.open_count,
        )

    def get_capital_flows(self, start_time_ms=None):
        return list(self.flows)

    def get_funding_income(self, start_time_ms=None):
        return list(self.fundings)

    def get_contract_specs(self, symbols=None):
        return {
            "BTCUSDT": ContractSpec(
                symbol="BTCUSDT",
                status="TRADING",
                contract_type="PERPETUAL",
                tick_size=0.1,
                step_size=0.001,
                min_qty=0.001,
                min_notional=5.0,
            )
        }

    def get_book_ticker(self, symbol: str):
        return (10000.0, 10000.0)

    def get_last_price(self, symbol: str):
        return 10000.0

    def get_exchange_positions(self):
        return {}

    def get_open_orders(self, symbol=None):
        return []


def test_auto_deposit_preserves_nav_and_scales_next_order(tmp_path: Path):
    """验证自动识别官方入金：幂等去重、NAV 零畸变、下一笔新开仓自动按新总净值放大分配。"""
    db = StateDB(str(tmp_path / "nav_dep.db"))
    broker = _LiveFlowBroker(balance=10000.0)
    notifier = _CaptureNotifier()

    st1 = sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_Crypto_v7",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.40,
    )
    assert abs(st1.nav - 1.0) < 1e-6
    assert abs(st1.net_principal - 10000.0) < 1e-6

    # 模拟策略先盈利 +1000U -> 总资产 11000U，NAV 升至 1.1000
    broker.balance = 11000.0
    st2 = sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_Crypto_v7",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.40,
    )
    assert abs(st2.nav - 1.10) < 1e-6

    # 此时外部转入 +2200U -> 总资产变为 13200U，但 NAV 必须仍保持 1.1000（绝不伪造收益）
    now_ms = int(time.time() * 1000)
    broker.balance = 13200.0
    broker.flows.append({
        "external_id": "FT:tran_001",
        "ts_ms": now_ms,
        "amount_usdt": 2200.0,
        "asset": "USDT",
        "source": "BINANCE_FUTURES_TRANSFER",
        "note": "追加本金",
    })
    st3 = sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_Crypto_v7",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.40,
    )
    assert abs(st3.nav - 1.10) < 1e-6
    assert abs(st3.net_principal - 12200.0) < 1e-6
    assert abs(st3.shares - 12000.0) < 1e-4
    assert len(st3.new_flows) == 1
    assert any("自动识别外部资金变动" in m for m in notifier.messages)

    # 再次同步同一批流水必须幂等去重，不能重复记账
    st3_dup = sync_capital_and_nav(
        db, broker, notifier, mode="live", strategy_label="SOP_Crypto_v7",
        capital_cap_usdt=0.0, max_dd_breaker_pct=0.40,
    )
    assert len(st3_dup.new_flows) == 0
    assert abs(st3_dup.net_principal - 12200.0) < 1e-6

    # 验证下一笔新开仓自动按 13200U 计算 1R（1.43%）
    spec = broker.get_contract_specs()["BTCUSDT"]
    plan_before = compute_crypto_order_plan(
        real_equity=11000.0, capital_cap_usdt=0.0, symbol="BTCUSDT", engine="V6",
        direction=1, entry_est=10000.0, initial_sl=9600.0, atr14=200.0,
        current_total_notional=0.0, spec=spec, risk_per_trade=0.0143,
        max_single_notional_pct=0.714, max_total_leverage=3.0,
    )
    plan_after = compute_crypto_order_plan(
        real_equity=st3.real_equity, capital_cap_usdt=0.0, symbol="BTCUSDT", engine="V6",
        direction=1, entry_est=10000.0, initial_sl=9600.0, atr14=200.0,
        current_total_notional=0.0, spec=spec, risk_per_trade=0.0143,
        max_single_notional_pct=0.714, max_total_leverage=3.0,
    )
    assert plan_after.accepted and plan_before.accepted
    assert abs(plan_after.actual_risk_usd / plan_before.actual_risk_usd - 13200.0 / 11000.0) < 0.03


def test_large_withdraw_never_triggers_drawdown_breaker(tmp_path: Path):
    """验证大额出金（例如半年再平衡提现 50%）绝对不会误触发 35%/40% 熔断，真亏损仍触发熔断。"""
    db = StateDB(str(tmp_path / "nav_wd.db"))
    broker = _LiveFlowBroker(balance=10000.0)
    notifier = _CaptureNotifier()

    sync_capital_and_nav(db, broker, notifier, "live", "SOP_US_v4", 0.0, 0.35)

    # 提现 5000U（50% 资金出金，远超 35% 熔断线）
    broker.balance = 5000.0
    broker.flows.append({
        "external_id": "SUB:wd_5000",
        "ts_ms": int(time.time() * 1000),
        "amount_usdt": -5000.0,
        "asset": "USDC",
        "source": "BINANCE_SUB_TRANSFER",
        "note": "再平衡提现",
    })
    st_wd = sync_capital_and_nav(db, broker, notifier, "live", "SOP_US_v4", 0.0, 0.35)
    assert st_wd.tripped is False
    assert abs(st_wd.nav - 1.0) < 1e-6
    assert st_wd.dd_pct < 1e-6

    # 随后策略真实亏损 36%（5000 -> 3200）必须精准触发 35% 熔断
    broker.balance = 3200.0
    st_loss = sync_capital_and_nav(db, broker, notifier, "live", "SOP_US_v4", 0.0, 0.35)
    assert st_loss.tripped is True
    assert abs(st_loss.dd_pct - 0.36) < 1e-4


def test_monthly_attribution_separates_principal_and_pnl(tmp_path: Path):
    """验证月报同时兼容同向（转入+盈利）与异向（转入+亏损）双维度拆解，且同步真实资金费。"""
    db = StateDB(str(tmp_path / "monthly_nav.db"))
    broker = _LiveFlowBroker(balance=10000.0)
    notifier = _CaptureNotifier()
    ym = datetime.now(timezone.utc).strftime("%Y-%m")
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # 月初快照：10000U, NAV=1.0
    st0 = sync_capital_and_nav(db, broker, notifier, "live", "SOP_Crypto_v7", 0.0, 0.40)
    db.record_equity_snapshot(10000.0, 10000.0, 10000.0, 0.0, 0.0, 0, nav=st0.nav, peak_nav=st0.peak_nav, shares=st0.shares, net_principal=st0.net_principal)

    # 月中转入 +1000U，并发生策略亏损 -200U（期末 10800U），外加一笔真实资金费 +12.5U
    now_ms = int(time.time() * 1000)
    broker.balance = 10800.0
    broker.flows.append({
        "external_id": "FT:dep_1000",
        "ts_ms": now_ms,
        "amount_usdt": 1000.0,
        "asset": "USDT",
        "source": "BINANCE_FUTURES_TRANSFER",
        "note": "补仓",
    })
    broker.fundings.append({
        "external_id": "FF:f_001",
        "ts_ms": now_ms,
        "symbol": "BTCUSDT",
        "asset": "USDT",
        "amount_usdt": 12.5,
    })
    st1 = sync_capital_and_nav(db, broker, notifier, "live", "SOP_Crypto_v7", 0.0, 0.40)
    db.record_equity_snapshot(
        10800.0, 10800.0, st1.eq_peak_adjusted, st1.dd_pct * 100.0, 0.0, 0,
        nav=st1.nav, peak_nav=st1.peak_nav, shares=st1.shares, net_principal=st1.net_principal,
    )

    m = db.get_monthly_attribution(ym)
    assert abs(m["deposit_usdt"] - 1000.0) < 1e-6
    assert abs(m["net_flow_usdt"] - 1000.0) < 1e-6
    assert abs(m["strategy_pnl_usdt"] - (-200.0)) < 1e-6
    assert abs(m["flow_pct_of_start"] - 10.0) < 1e-4
    assert abs(m["strategy_pnl_pct_of_start"] - (-2.0)) < 1e-4
    # 一正一负不输出误导性的同向变动占比
    assert m["flow_share_of_change_pct"] is None
    assert m["twr_ret_pct"] < 0
    assert abs(m["real_funding_income_usdt"] - 12.5) < 1e-6
    assert abs(m["net_principal_usdt"] - 11000.0) < 1e-6
    assert abs(m["cum_strategy_pnl_usdt"] - (-200.0)) < 1e-6

    eng = CryptoBotEngine(
        {"execution": {"mode": "live"}, "capital": {"capital_cap_usdt": 0.0, "risk_per_trade": 0.0143, "max_dd_breaker_pct": 0.40}},
        "BTCUSDT", {"BTCUSDT": "比特币"}, "live", db, broker, notifier,
    )
    rpt = eng.format_monthly_report(ym)
    assert "外部净转入本金" in rpt
    assert "+1000.00U" in rpt
    assert "策略交易净盈亏" in rpt
    assert "-200.00U" in rpt
    assert "+12.50U (官方 1 笔)" in rpt


def test_paper_deposit_withdraw_flows_and_dashboard(tmp_path: Path):
    """验证 paper 模式 /deposit /withdraw /flows 指令闭环，以及 Web 看板展示 NAV 与流水表。"""
    db_path = tmp_path / "paper_flows.db"
    db = StateDB(str(db_path))
    pub = _LiveFlowBroker(balance=10000.0, supports_native=False)
    paper = PaperBrokerAdapter(db, pub, initial_equity=10000.0)
    notifier = _CaptureNotifier()

    settings = {
        "execution": {"mode": "paper"},
        "capital": {"capital_cap_usdt": 0.0, "max_dd_breaker_pct": 0.35},
        "strategy_us_v4": {"min_atr_pct": 2.5},
    }
    eng = SopBotEngine(settings, {}, [], "paper", db, paper, None, notifier)

    assert eng.handle_telegram_update({"message": {"text": "/deposit 1000 补仓"}}) == "DEPOSIT"
    assert abs(paper.get_account_snapshot().total_margin_balance - 11000.0) < 1e-6
    eng._record_equity_snapshot()

    assert eng.handle_telegram_update({"message": {"text": "/withdraw 500 提现"}}) == "WITHDRAW"
    assert abs(paper.get_account_snapshot().total_margin_balance - 10500.0) < 1e-6
    eng._record_equity_snapshot()

    assert eng.handle_telegram_update({"message": {"text": "/flows"}}) == "FLOWS"
    assert any("1000.00" in m and "补仓" in m for m in notifier.messages)

    srv = create_dashboard_server("127.0.0.1", 0, str(db_path), str(tmp_path), "admin", "StrongPass123!")
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        token = base64.b64encode(b"admin:StrongPass123!").decode("ascii")
        req = urllib.request.Request(f"http://127.0.0.1:{port}/", headers={"Authorization": f"Basic {token}"})
        with urllib.request.urlopen(req, timeout=3) as r:
            body = r.read().decode("utf-8")
            assert "策略单位净值曲线" in body
            assert "外部资金转入 / 转出流水" in body
            assert "补仓" in body
    finally:
        srv.shutdown()
        srv.server_close()


def test_unexplained_residual_alerts_once_per_day(tmp_path: Path):
    """验证空仓状态下若出现未被流水捕获的异常净值跳变，触发每日一次 Telegram 校准提醒。"""
    db = StateDB(str(tmp_path / "residual.db"))
    broker = _LiveFlowBroker(balance=10000.0)
    notifier = _CaptureNotifier()

    sync_capital_and_nav(db, broker, notifier, "live", "SOP_US_v4", 0.0, 0.35)
    broker.balance = 11500.0  # 无流水但多出 1500U
    st1 = sync_capital_and_nav(db, broker, notifier, "live", "SOP_US_v4", 0.0, 0.35)
    assert st1.residual_alerted is True
    assert any("/deposit 1500.00" in m for m in notifier.messages)

    # 同一天内不再重复轰炸
    st2 = sync_capital_and_nav(db, broker, notifier, "live", "SOP_US_v4", 0.0, 0.35)
    assert st2.residual_alerted is False


def test_watchdogs_sync_nav_and_flows(tmp_path: Path):
    """验证美股与加密 run_watchdog() 均使用 NAV 同步出入金且无异常。"""
    db_us = StateDB(str(tmp_path / "wd_us.db"))
    broker_us = _LiveFlowBroker(balance=10000.0, supports_native=False)
    eng_us = SopBotEngine(
        {"execution": {"mode": "live"}, "capital": {"capital_cap_usdt": 0.0, "max_dd_breaker_pct": 0.35}},
        {}, [], "live", db_us, broker_us, None, _CaptureNotifier(),
    )
    res_us = eng_us.run_watchdog()
    assert res_us["tripped"] is False
    assert db_us.get_recent_equity_snapshots(1)[0]["nav"] == 1.0

    db_cr = StateDB(str(tmp_path / "wd_cr.db"))
    broker_cr = _LiveFlowBroker(balance=7000.0, supports_native=True)
    eng_cr = CryptoBotEngine(
        {"execution": {"mode": "live"}, "capital": {"capital_cap_usdt": 0.0, "max_dd_breaker_pct": 0.40, "dd_warn_pct": 0.35}},
        "BTCUSDT", {"BTCUSDT": "比特币"}, "live", db_cr, broker_cr, _CaptureNotifier(),
    )
    res_cr = eng_cr.run_watchdog()
    assert res_cr["tripped"] is False
    assert db_cr.get_recent_equity_snapshots(1)[0]["nav"] == 1.0


def test_legacy_db_backfill_fixes_zero_pct_and_principal_drift(tmp_path: Path):
    """复现东京 VPS 存量库升级场景：10000->10038->10042.76，自愈回填后应显示 +0.43% 与本金 10000U。"""
    db_path = tmp_path / "legacy_vps.db"
    db = StateDB(str(db_path))
    ym = datetime.now(timezone.utc).strftime("%Y-%m")
    # 模拟升级前遗留快照（shares=0, nav=1.0）以及首次初始化误锚定 10038U
    with db._connect() as conn:
        conn.execute(
            "INSERT INTO equity_snapshots(ts, real_equity, effective_equity, peak_equity, dd_pct, total_notional, leverage, active_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (f"{ym}-07T10:00:00Z", 10000.0, 10000.0, 10000.0, 0.0, 0.0, 0.0, 0),
        )
        conn.execute(
            "INSERT INTO equity_snapshots(ts, real_equity, effective_equity, peak_equity, dd_pct, total_notional, leverage, active_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (f"{ym}-08T10:00:00Z", 10038.0, 10038.0, 10038.0, 0.0, 5000.0, 0.5, 1),
        )
        conn.execute(
            "INSERT INTO equity_snapshots(ts, real_equity, effective_equity, peak_equity, dd_pct, total_notional, leverage, active_count, nav, peak_nav, shares, net_principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"{ym}-08T15:00:00Z", 10042.76, 10042.76, 10042.76, 0.0, 5000.0, 0.5, 1, 1.0, 1.0, 10038.0, 10038.0),
        )
    db.set_state("nav_backfilled_v2", "0")
    db.save_nav_state(shares=10038.0, peak_nav=1.0, net_principal=10038.0, last_equity=10042.76)

    # 重新打开 StateDB 触发自愈回填
    db2 = StateDB(str(db_path))
    st = db2.get_nav_state()
    assert abs(st["net_principal"] - 10000.0) < 1e-6
    assert abs(st["shares"] - 10000.0) < 1e-6
    m = db2.get_monthly_attribution(ym)
    assert abs(m["start_nav"] - 1.0) < 1e-4
    assert abs(m["end_nav"] - 1.0043) < 1e-4
    assert abs(m["twr_ret_pct"] - 0.43) < 0.02
    assert abs(m["net_principal_usdt"] - 10000.0) < 1e-6


def test_dashboard_shows_net_pct_instead_of_net_r(tmp_path: Path):
    """验证 Web 看板最近历史成交彻底移除净R，按百分比展示 CORE 与卫星盈亏。"""
    db_path = tmp_path / "pct_dash.db"
    db = StateDB(str(db_path))
    pos = PositionRecord(
        symbol="QQQUSDT",
        cn_name="纳指100 ETF",
        engine="CORE",
        qty=7.7293,
        entry_price=643.46,
        initial_sl=0.0,
        cur_sl=0.0,
        tp_price=None,
        peak_fav=646.68,
        sl_order_id="MACRO_SHIELD",
        tp_order_id="",
        entry_date="2026-12-07",
    )
    db.record_trade_history(pos, "2026-12-08", 646.68, 4.99, 0.0, "核卫宏观降档减仓(宏观=1/系数=50%)")

    srv = create_dashboard_server("127.0.0.1", 0, str(db_path), str(tmp_path), "admin", "StrongPass123!")
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        token = base64.b64encode(b"admin:StrongPass123!").decode("ascii")
        req = urllib.request.Request(f"http://127.0.0.1:{port}/", headers={"Authorization": f"Basic {token}"})
        with urllib.request.urlopen(req, timeout=3) as r:
            body = r.read().decode("utf-8")
            assert "<th>净盈亏 (%)</th>" in body
            assert "<th>净R</th>" not in body
            assert "+0.40%" in body
            assert "+0.00R" not in body
    finally:
        srv.shutdown()
        srv.server_close()
