"""2026-12-09 二轮审计批次 1（P0-1 / L-1 / L-2 / L-3 / L-4 / L-9）专项回归单测。"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pytest

from bot.core.capital_ledger import apply_manual_capital_flow, sync_capital_and_nav
from bot.core.models import AccountSnapshot, PositionRecord, SymbolConfig
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.storage.state_db import StateDB
from bot.web.dashboard import _read_db_overview


class _DummyNotifier:
    def __init__(self) -> None:
        self.messages: List[str] = []

    def send_message(self, text: str, reply_markup=None) -> bool:
        self.messages.append(text)
        return True


def test_p0_1_day1_cold_start_deposit_within_48h_does_not_double_count_or_trip_breaker(tmp_path: Path):
    """P0-1: 全新库入金 10,000U 后 10 分钟首次 live 启动，及后续延迟入账的建账前流水，绝不重复份额化或误熔断。"""
    db = StateDB(str(tmp_path / "p0_day1.db"))
    notifier = _DummyNotifier()
    now_ms = int(time.time() * 1000)

    class Day1Broker:
        def __init__(self) -> None:
            self.eq = 10000.0
            self.flows = [
                {
                    "external_id": "SUB:init_10000",
                    "ts_ms": now_ms - 10 * 60 * 1000,  # 建账前 10 分钟入金
                    "amount_usdt": 10000.0,
                    "asset": "USDC",
                    "source": "BINANCE_SUB_TRANSFER",
                }
            ]

        def get_account_snapshot(self) -> AccountSnapshot:
            return AccountSnapshot(self.eq, self.eq, 0.0, 0.0, 0)

        def get_capital_flows(self, start_time_ms=None):
            return list(self.flows)

        def get_funding_income(self, start_time_ms=None):
            return []

    brk = Day1Broker()
    st1 = sync_capital_and_nav(db, brk, notifier, mode="live", strategy_label="SOP_US_v4", capital_cap_usdt=0.0, max_dd_breaker_pct=0.35)
    assert st1.shares == pytest.approx(10000.0)
    assert st1.nav == pytest.approx(1.0)
    assert st1.dd_pct == pytest.approx(0.0)
    assert st1.tripped is False
    assert st1.net_principal == pytest.approx(10000.0)
    assert st1.new_flows == []  # 建账基线静默归档，不发误导通知
    assert notifier.messages == []

    # 验证基线流水以 shares_delta=0, note='BASELINE_PRE_INIT' 归档且不污染月报 net_flow
    saved_flows = db.get_recent_capital_flows(10)
    assert len(saved_flows) == 1
    assert saved_flows[0]["note"] == "BASELINE_PRE_INIT"
    assert float(saved_flows[0]["shares_delta"]) == pytest.approx(0.0)

    # 模拟第 2 次同步时才延迟拉到另一笔建账前历史流水（ts < nav_init_ms），仍只归档不重复份额化
    nav_init_ms = int(db.get_nav_state()["nav_init_ms"])
    brk.flows.append(
        {
            "external_id": "SUB:delayed_pre_init",
            "ts_ms": nav_init_ms - 3600 * 1000,
            "amount_usdt": 500.0,
            "asset": "USDC",
            "source": "BINANCE_SUB_TRANSFER",
        }
    )
    st2 = sync_capital_and_nav(db, brk, notifier, mode="live", strategy_label="SOP_US_v4", capital_cap_usdt=0.0, max_dd_breaker_pct=0.35)
    assert st2.shares == pytest.approx(10000.0)
    assert st2.nav == pytest.approx(1.0)
    assert st2.tripped is False
    assert st2.new_flows == []

    # 建账之后的真实增量入金（ts > nav_init_ms）必须正常按当前 NAV 份额化
    brk.eq = 12000.0
    brk.flows.append(
        {
            "external_id": "SUB:post_init_2000",
            "ts_ms": nav_init_ms + 5000,
            "amount_usdt": 2000.0,
            "asset": "USDC",
            "source": "BINANCE_SUB_TRANSFER",
        }
    )
    st3 = sync_capital_and_nav(db, brk, notifier, mode="live", strategy_label="SOP_US_v4", capital_cap_usdt=0.0, max_dd_breaker_pct=0.35)
    assert st3.shares == pytest.approx(12000.0)
    assert st3.nav == pytest.approx(1.0)
    assert st3.net_principal == pytest.approx(12000.0)
    assert len(st3.new_flows) == 1
    assert st3.new_flows[0]["amount_usdt"] == pytest.approx(2000.0)

    ym = datetime.now(tz=timezone.utc).strftime("%Y-%m")
    m = db.get_monthly_attribution(ym)
    assert m["deposit_usdt"] == pytest.approx(2000.0)


def test_l1_concurrent_sync_capital_and_nav_preserves_all_shares(tmp_path: Path):
    """L-1: 多线程并发调用 sync_capital_and_nav 与 apply_manual_capital_flow 时，份额与本金零丢失。"""
    db = StateDB(str(tmp_path / "l1_conc.db"))

    class ConcBroker:
        def __init__(self) -> None:
            self._lk = threading.Lock()
            self.eq = 10000.0
            self.flows: List[Dict[str, Any]] = []

        def get_account_snapshot(self) -> AccountSnapshot:
            with self._lk:
                return AccountSnapshot(self.eq, self.eq, 0.0, 0.0, 0)

        def get_capital_flows(self, start_time_ms=None):
            with self._lk:
                return list(self.flows)

        def get_funding_income(self, start_time_ms=None):
            return []

    brk = ConcBroker()
    sync_capital_and_nav(db, brk, None, mode="live", strategy_label="TEST", capital_cap_usdt=0.0, max_dd_breaker_pct=0.35)

    # 1) 8 线程并发同步 4 笔官方入金，断言份额与本金零丢失
    base_ts = int(db.get_nav_state()["nav_init_ms"]) + 1000
    official_amts = [100.0, 200.0, 300.0, 400.0]
    with brk._lk:
        for i, a in enumerate(official_amts):
            brk.eq += a
            brk.flows.append(
                {
                    "external_id": f"FT:conc_{i}",
                    "ts_ms": base_ts + i * 100,
                    "amount_usdt": a,
                    "asset": "USDT",
                    "source": "BINANCE_TRANSFER",
                }
            )

    errors: List[Exception] = []
    barrier = threading.Barrier(8)

    def worker_sync() -> None:
        try:
            barrier.wait(timeout=5.0)
            for _ in range(3):
                sync_capital_and_nav(db, brk, None, mode="live", strategy_label="TEST", capital_cap_usdt=0.0, max_dd_breaker_pct=0.35, notify_flows=False)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker_sync) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    st_end = db.get_nav_state()
    expected_live = 10000.0 + sum(official_amts)
    assert st_end["net_principal"] == pytest.approx(expected_live, abs=1e-4)
    assert st_end["shares"] == pytest.approx(expected_live, abs=1e-4)

    # 2) 多线程并发执行 apply_manual_capital_flow (paper 模式 adjust_wallet_balance 受 _LEDGER_LOCK 保护)
    db_m = StateDB(str(tmp_path / "l1_conc_manual.db"))

    class ManualConcBroker(ConcBroker):
        def adjust_wallet_balance(self, delta: float) -> None:
            with self._lk:
                self.eq += delta

    mbrk = ManualConcBroker()
    sync_capital_and_nav(db_m, mbrk, None, mode="paper", strategy_label="TEST", capital_cap_usdt=0.0, max_dd_breaker_pct=0.35)
    manual_amts = [111.0, 222.0, 333.0, 444.0]
    barrier_m = threading.Barrier(len(manual_amts))

    def worker_manual(amt: float) -> None:
        try:
            barrier_m.wait(timeout=5.0)
            apply_manual_capital_flow(db_m, mbrk, mode="paper", signed_amount=amt, note="并发手动")
        except Exception as exc:
            errors.append(exc)

    mthreads = [threading.Thread(target=worker_manual, args=(a,)) for a in manual_amts]
    for t in mthreads:
        t.start()
    for t in mthreads:
        t.join()

    assert errors == []
    st_m = db_m.get_nav_state()
    expected_manual = 10000.0 + sum(manual_amts)
    assert st_m["net_principal"] == pytest.approx(expected_manual, abs=1e-4)
    assert st_m["shares"] == pytest.approx(expected_manual, abs=1e-4)


def test_l2_flows_fetched_before_snapshot_and_equity_spot_status_codes(tmp_path: Path, caplog):
    """L-2: 先拉流水后取快照；充值 status 1/6、提现在途 0/2/4/6 与退回 1/3/5 回冲及 WARNING 日志均正确。"""
    db = StateDB(str(tmp_path / "l2.db"))
    call_order: List[str] = []

    class OrderBroker:
        def get_capital_flows(self, start_time_ms=None):
            call_order.append("flows")
            return []

        def get_funding_income(self, start_time_ms=None):
            call_order.append("funding")
            return []

        def get_account_snapshot(self):
            call_order.append("snapshot")
            return AccountSnapshot(10000.0, 10000.0, 0.0, 0.0, 0)

    sync_capital_and_nav(db, OrderBroker(), None, mode="live", strategy_label="TEST", capital_cap_usdt=0.0, max_dd_breaker_pct=0.35)
    assert call_order.index("flows") < call_order.index("snapshot")
    assert call_order.index("funding") < call_order.index("snapshot")

    # 测试 BinanceEquitySpotAdapter 状态码与字符串时间解析 + WARNING 告警
    uni = [SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "纳指100", "etf_pos")]
    adapter = BinanceEquitySpotAdapter(universe=uni, api_key="k", api_secret="s")
    phase = {"step": 1}

    def fake_signed(method, path, params=None):
        if path == "/sapi/v1/sub-account/transfer/subUserHistory":
            raise RuntimeError("sub transfer api timeout")
        if path == "/sapi/v1/capital/deposit/hisrec":
            assert "status" not in (params or {})
            return [
                {"id": "d_pending", "coin": "USDC", "amount": "100", "status": 0, "insertTime": 1765270000000},
                {"id": "d_ok", "coin": "USDC", "amount": "200", "status": 1, "insertTime": 1765270001000},
                {"id": "d_locked", "coin": "USDT", "amount": "300", "status": 6, "insertTime": 1765270002000},
            ]
        if path == "/sapi/v1/capital/withdraw/history":
            assert "status" not in (params or {})
            if phase["step"] == 1:
                return [
                    {"id": "w_proc", "coin": "USDC", "amount": "500", "status": 4, "applyTime": "2026-12-09 10:00:00"},
                    {"id": "w_never_booked_rej", "coin": "USDC", "amount": "99", "status": 3, "applyTime": "2026-12-09 10:05:00"},
                ]
            return [
                {"id": "w_proc", "coin": "USDC", "amount": "500", "status": 6, "applyTime": "2026-12-09 10:00:00", "completeTime": "2026-12-09 10:12:00"},
                {"id": "w_proc_cancel", "coin": "USDC", "amount": "250", "status": 5, "applyTime": "2026-12-09 10:01:00", "completeTime": "2026-12-09 10:15:00"},
            ]
        return []

    adapter._signed_request = fake_signed
    with caplog.at_level(logging.WARNING):
        flows_1 = adapter.get_capital_flows()
    assert any("读取子账号划转历史失败" in rec.message for rec in caplog.records)

    ids_1 = {f["external_id"]: f for f in flows_1}
    assert "DEP:d_pending" not in ids_1
    assert ids_1["DEP:d_ok"]["amount_usdt"] == pytest.approx(200.0)
    assert ids_1["DEP:d_locked"]["amount_usdt"] == pytest.approx(300.0)
    assert ids_1["WD:w_proc"]["amount_usdt"] == pytest.approx(-500.0)
    expected_apply_ms = int(datetime(2026, 12, 9, 10, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    assert ids_1["WD:w_proc"]["ts_ms"] == expected_apply_ms
    # 退回记录携带 reverses_external_id
    assert ids_1["WD_REV:w_never_booked_rej"]["reverses_external_id"] == "WD:w_never_booked_rej"

    # 验证 WD_REV 对“未曾入账的原提现”不回冲，对“已入账的在途提现”精确回冲
    db_rev = StateDB(str(tmp_path / "l2_rev.db"))
    init_ms = int(time.time() * 1000) - 60000
    db_rev.save_nav_state_atomic(
        shares=10000.0, peak_nav=1.0, net_principal=10000.0, last_equity=10000.0,
        last_sync_ms=init_ms, peak_equity=10000.0, nav_init_ms=init_ms, mark_initialized=True,
    )

    class WithdrawFlowBroker:
        def __init__(self) -> None:
            self.eq = 9500.0
            self.rows = [
                {
                    "external_id": "WD:w1",
                    "ts_ms": init_ms + 5000,
                    "amount_usdt": -500.0,
                    "asset": "USDC",
                    "source": "BINANCE_WITHDRAW",
                },
                {
                    "external_id": "WD_REV:w_never",
                    "reverses_external_id": "WD:w_never",
                    "ts_ms": init_ms + 6000,
                    "amount_usdt": 99.0,
                    "asset": "USDC",
                    "source": "BINANCE_WITHDRAW_REVERSAL",
                },
            ]

        def get_capital_flows(self, start_time_ms=None):
            return list(self.rows)

        def get_funding_income(self, start_time_ms=None):
            return []

        def get_account_snapshot(self):
            return AccountSnapshot(self.eq, self.eq, 0.0, 0.0, 0)

    wbrk = WithdrawFlowBroker()
    st_w1 = sync_capital_and_nav(db_rev, wbrk, None, mode="live", strategy_label="TEST", capital_cap_usdt=0.0, max_dd_breaker_pct=0.35, notify_flows=False)
    assert st_w1.net_principal == pytest.approx(9500.0)
    assert st_w1.nav == pytest.approx(1.0)
    assert not db_rev.has_capital_flow("WD_REV:w_never")

    # 随后 w1 状态变为 5 (Failure) 资金退回，生成 WD_REV:w1 回冲 +500U
    wbrk.eq = 10000.0
    wbrk.rows = [
        {
            "external_id": "WD_REV:w1",
            "reverses_external_id": "WD:w1",
            "ts_ms": init_ms + 15000,
            "amount_usdt": 500.0,
            "asset": "USDC",
            "source": "BINANCE_WITHDRAW_REVERSAL",
        }
    ]
    st_w2 = sync_capital_and_nav(db_rev, wbrk, None, mode="live", strategy_label="TEST", capital_cap_usdt=0.0, max_dd_breaker_pct=0.35, notify_flows=False)
    assert st_w2.net_principal == pytest.approx(10000.0)
    assert st_w2.nav == pytest.approx(1.0)


def test_l3_bidirectional_48h_dedup_and_one_to_one_binding(tmp_path: Path):
    """L-3: 官方已入账后拒绝 48h 内重复手工登记；手工先登记则在 48h 内一对一绑定首笔官方流水，第 2 笔同类官方流水正常入账。"""
    db = StateDB(str(tmp_path / "l3.db"))
    now_ms = int(time.time() * 1000)
    init_ms = now_ms - 40 * 3600 * 1000
    db.save_nav_state_atomic(
        shares=10000.0, peak_nav=1.0, net_principal=10000.0, last_equity=10000.0,
        last_sync_ms=init_ms, peak_equity=10000.0, nav_init_ms=init_ms, mark_initialized=True,
    )

    class L3Broker:
        def __init__(self) -> None:
            self.eq = 11000.0
            self.flows: List[Dict[str, Any]] = [
                {
                    "external_id": "FT:off_1",
                    "ts_ms": now_ms - 30 * 3600 * 1000,  # 30 小时前（>24h 且 <=48h）
                    "amount_usdt": 1000.0,
                    "asset": "USDT",
                    "source": "BINANCE_TRANSFER",
                }
            ]

        def get_capital_flows(self, start_time_ms=None):
            return list(self.flows)

        def get_funding_income(self, start_time_ms=None):
            return []

        def get_account_snapshot(self):
            return AccountSnapshot(self.eq, self.eq, 0.0, 0.0, 0)

    brk = L3Broker()
    # 1) 官方流水先入账 -> live 下 48h 内手工 /deposit 同金额必须被拒绝
    sync_capital_and_nav(db, brk, None, mode="live", strategy_label="TEST", capital_cap_usdt=0.0, max_dd_breaker_pct=0.35, notify_flows=False)
    with pytest.raises(ValueError, match="48小时内已存在相似官方流水"):
        apply_manual_capital_flow(db, brk, mode="live", signed_amount=1000.0, note="误重复")

    # 2) 新建库验证“先手工后官方（间隔 36h > 24h）一对一绑定，且第 2 笔同等金额官方流水不被误吞”
    db2 = StateDB(str(tmp_path / "l3_b.db"))
    db2.save_nav_state_atomic(
        shares=10000.0, peak_nav=1.0, net_principal=10000.0, last_equity=10000.0,
        last_sync_ms=init_ms, peak_equity=10000.0, nav_init_ms=init_ms, mark_initialized=True,
    )
    brk2 = L3Broker()
    brk2.flows = []
    brk2.eq = 11000.0
    apply_manual_capital_flow(db2, brk2, mode="live", signed_amount=1000.0, note="先手工")
    assert db2.get_nav_state()["net_principal"] == pytest.approx(11000.0)

    # 36 小时前官方流水迟到同步（与 MANUAL 相差 ~36h，在 48h 窗口内）+ 另一笔同等金额 1000U 第二笔官方入金
    manual_ts_ms = int(time.time() * 1000)
    brk2.eq = 12000.0
    brk2.flows = [
        {
            "external_id": "FT:1",
            "ts_ms": manual_ts_ms - 36 * 3600 * 1000,
            "amount_usdt": 1000.0,
            "asset": "USDT",
            "source": "BINANCE_TRANSFER",
        },
        {
            "external_id": "FT:2",
            "ts_ms": manual_ts_ms + 1000,
            "amount_usdt": 1000.0,
            "asset": "USDT",
            "source": "BINANCE_TRANSFER",
        },
    ]
    st_b = sync_capital_and_nav(db2, brk2, None, mode="live", strategy_label="TEST", capital_cap_usdt=0.0, max_dd_breaker_pct=0.35, notify_flows=False)
    # FT:1 与 MANUAL 1:1 绑定跳过，FT:2 正常入账 -> 累计本金 12000U，仅 1 条新流水 FT:2
    assert st_b.net_principal == pytest.approx(12000.0)
    assert len(st_b.new_flows) == 1
    assert db2.has_capital_flow("FT:1") is True
    assert db2.has_capital_flow("FT:2") is True


def test_l4_ledger_group_semi_auto_to_live_and_safe_reset(tmp_path: Path, monkeypatch):
    """L-4: semi_auto↔live 同账本组无缝切换不丢仓；有 OPEN 仓或备份失败时拒绝 reset；成功 reset 使用原生 backup()。"""
    db_path = tmp_path / "l4.db"
    db = StateDB(str(db_path))

    # 1) semi_auto -> live -> semi_auto 共享 real 账本组，持仓与 NAV 完好保留
    res1 = db.check_or_bind_runtime_identity("semi_auto", "equity_spot")
    assert res1["ledger_group"] == "real"
    pos = PositionRecord("QQQUSDT", "纳指100", "CORE", 5.0, 500.0, 0.0, 0.0, None, 500.0, "MACRO", "", "2026-12-08")
    db.upsert_position(pos)
    res2 = db.check_or_bind_runtime_identity("live", "equity_spot", allow_reset=False)
    assert res2["ledger_group"] == "real"
    assert "QQQUSDT" in db.get_open_positions()
    assert db.check_or_bind_runtime_identity("semi_auto", "equity_spot", allow_reset=False)["mode"] == "semi_auto"

    # 2) real -> paper 未传 allow_reset 拦截
    with pytest.raises(RuntimeError, match="模式隔离拦截"):
        db.check_or_bind_runtime_identity("paper", "equity_spot", allow_reset=False)

    # 3) 有 OPEN 持仓时，即使传 allow_reset=True 也必须拒绝重置
    with pytest.raises(RuntimeError, match="未平仓持仓"):
        db.check_or_bind_runtime_identity("paper", "equity_spot", allow_reset=True)
    assert "QQQUSDT" in db.get_open_positions()

    # 4) 平仓后，若 backup_to 失败则中止重置（不清空历史表）
    db.mark_position_closed("QQQUSDT")
    db.record_trade_history(pos, "2026-12-09", 510.0, 1.0, 0.0, "TEST")

    def boom_backup(target: Path) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(db, "backup_to", boom_backup)
    with pytest.raises(OSError, match="disk full"):
        db.check_or_bind_runtime_identity("paper", "equity_spot", allow_reset=True)
    assert len(db.get_recent_trades(10)) == 1

    # 5) 恢复原生 backup_to 后允许 reset：生成可读取的 SQLite 备份文件并清空运行期账本
    monkeypatch.undo()
    res3 = db.check_or_bind_runtime_identity("paper", "equity_spot", allow_reset=True)
    assert res3["ledger_group"] == "paper"
    assert db.get_recent_trades(10) == []
    baks = list(tmp_path.glob("l4.bak_*.db"))
    assert len(baks) == 1
    conn_bak = sqlite3.connect(str(baks[0]))
    try:
        cnt = conn_bak.execute("SELECT COUNT(1) FROM trade_history").fetchone()[0]
        assert cnt == 1
    finally:
        conn_bak.close()


def test_l9_monthly_attribution_and_dashboard_use_prev_month_anchor(tmp_path: Path):
    """L-9: 月报与看板跨月归因均以上月最后一张快照为起点，而非当月第一张快照。"""
    db_path = tmp_path / "l9.db"
    db = StateDB(str(db_path))
    now_dt = datetime.now(tz=timezone.utc)
    cur_ym = now_dt.strftime("%Y-%m")
    if now_dt.month == 1:
        prev_ym = f"{now_dt.year - 1}-12"
    else:
        prev_ym = f"{now_dt.year}-{now_dt.month - 1:02d}"

    # 写入上月末最后一张快照（10000U, NAV=1.0）以及更早的一张（9500U）
    with db._connect() as conn:
        conn.execute(
            "INSERT INTO equity_snapshots(ts, real_equity, effective_equity, peak_equity, dd_pct, total_notional, leverage, active_count, nav, peak_nav, shares, net_principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"{prev_ym}-15T12:00:00Z", 9500.0, 9500.0, 9500.0, 0.0, 0.0, 0.0, 0, 0.95, 1.0, 10000.0, 10000.0),
        )
        conn.execute(
            "INSERT INTO equity_snapshots(ts, real_equity, effective_equity, peak_equity, dd_pct, total_notional, leverage, active_count, nav, peak_nav, shares, net_principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"{prev_ym}-28T23:55:00Z", 10000.0, 10000.0, 10000.0, 0.0, 0.0, 0.0, 0, 1.0, 1.0, 10000.0, 10000.0),
        )
        # 当月第一张快照时净值已涨至 10500U (NAV=1.05)，月末涨至 11000U (NAV=1.10)
        conn.execute(
            "INSERT INTO equity_snapshots(ts, real_equity, effective_equity, peak_equity, dd_pct, total_notional, leverage, active_count, nav, peak_nav, shares, net_principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"{cur_ym}-01T00:05:00Z", 10500.0, 10500.0, 10500.0, 0.0, 0.0, 0.0, 0, 1.05, 1.05, 10000.0, 10000.0),
        )
        conn.execute(
            "INSERT INTO equity_snapshots(ts, real_equity, effective_equity, peak_equity, dd_pct, total_notional, leverage, active_count, nav, peak_nav, shares, net_principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"{cur_ym}-15T12:00:00Z", 11000.0, 11000.0, 11000.0, 0.0, 0.0, 0.0, 0, 1.10, 1.10, 10000.0, 10000.0),
        )

    m = db.get_monthly_attribution(cur_ym)
    assert m["start_equity"] == pytest.approx(10000.0)
    assert m["end_equity"] == pytest.approx(11000.0)
    assert m["start_nav"] == pytest.approx(1.0)
    assert m["end_nav"] == pytest.approx(1.10)
    assert m["twr_ret_pct"] == pytest.approx(10.0, abs=0.01)
    assert m["strategy_pnl_usdt"] == pytest.approx(1000.0)

    ov = _read_db_overview(db_path)
    assert ov["monthly"]["twr_ret_pct"] == pytest.approx(10.0, abs=0.01)
    assert ov["monthly"]["strategy_pnl_usdt"] == pytest.approx(1000.0)
