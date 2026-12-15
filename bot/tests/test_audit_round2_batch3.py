"""2026-12-09 二轮审计批次 3（U-8/U-9/C-6~C-9/L-5~L-8 + P3）专项回归单测。"""

from __future__ import annotations

import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pytest

from bot.core.models import AccountSnapshot, Bar, ContractSpec, ExecutionResult, PositionRecord, SignalCandidate, SymbolConfig
from bot.core.strategy_crypto_v7 import CryptoEvalResult
from bot.core.strategy_us_v3b import StrategyUsV4
from bot.crypto_runner import CryptoBotEngine, build_crypto_engine
from bot.exchange.binance_futures import BinanceAPIError, BinanceFuturesAdapter, SecurityViolation
from bot.notify.telegram_bot import TelegramNotifier
from bot.runner import SopBotEngine
from bot.storage.state_db import StateDB
from bot.web.dashboard import _check_db_health, _read_tail_logs, create_dashboard_server


class _DummyNotifier:
    def __init__(self) -> None:
        self.messages: List[str] = []

    def send_message(self, text: str, reply_markup=None) -> bool:
        self.messages.append(text)
        return True


def _fut_spec(sym: str = "BTCUSDT") -> ContractSpec:
    return ContractSpec(sym, "TRADING", "PERPETUAL", 0.01, 0.001, 0.001, 5.0)


def test_u8_u9_engine_c_10th_trading_day_and_engine_a_no_same_day_trail(tmp_path: Path):
    """U-8/U-9: 引擎 A 入场当日收盘不移损；引擎 C 入场当日不累加 hold_days，严格第 10 交易日才触发时间止损。"""
    strat = StrategyUsV4({"enable_b": False, "c_max_hold": 10})
    bars = [
        Bar(i * 86400000, i * 86400000 + 1, f"2026-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}", 2026, 100.0, 110.0, 95.0, 96.0, 1e6)
        for i in range(220)
    ]
    sig_date = bars[-1].date_str
    uni = [SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us")]

    # 1) U-9: 引擎 A 入场当日 (entry_date == sig_date) 不上移追踪止损；次日才上移
    pos_a_same = PositionRecord("NVDAUSDT", "英伟达", "A", 1.0, 100.0, 50.0, 50.0, None, 100.0, "CLIENT_GUARD", "", entry_date=sig_date)
    ev_a1 = strat.evaluate_post_close({"NVDAUSDT": bars}, bars, bars, bars, uni, {"NVDAUSDT": pos_a_same})
    assert ev_a1.trailing_updates == []

    pos_a_next = PositionRecord("NVDAUSDT", "英伟达", "A", 1.0, 100.0, 50.0, 50.0, None, 100.0, "CLIENT_GUARD", "", entry_date="2026-01-01")
    ev_a2 = strat.evaluate_post_close({"NVDAUSDT": bars}, bars, bars, bars, uni, {"NVDAUSDT": pos_a_next})
    assert len(ev_a2.trailing_updates) == 1

    # 2) U-8: 引擎 C hold_days=8 (第9个交易日) 不触发时间止损；hold_days=9 (第10个交易日) 触发
    pos_c_day9 = PositionRecord("NVDAUSDT", "英伟达", "C", 1.0, 100.0, 80.0, 80.0, None, 100.0, "CLIENT_GUARD", "", entry_date="2026-01-01", hold_days=8)
    ev_c9 = strat.evaluate_post_close({"NVDAUSDT": bars}, bars, bars, bars, uni, {"NVDAUSDT": pos_c_day9})
    assert ev_c9.exit_plans == []

    pos_c_day10 = PositionRecord("NVDAUSDT", "英伟达", "C", 1.0, 100.0, 80.0, 80.0, None, 100.0, "CLIENT_GUARD", "", entry_date="2026-01-01", hold_days=9)
    ev_c10 = strat.evaluate_post_close({"NVDAUSDT": bars}, bars, bars, bars, uni, {"NVDAUSDT": pos_c_day10})
    assert len(ev_c10.exit_plans) == 1 and "10" in ev_c10.exit_plans[0].reason

    # 3) 验证 runner.py post_close 入场当日不累加 hold_days
    db = StateDB(str(tmp_path / "u8_runner.db"))
    db.open_new_position(PositionRecord("NVDAUSDT", "英伟达", "C", 1.0, 100.0, 80.0, 80.0, None, 100.0, "CLIENT_GUARD", "", entry_date=sig_date, hold_days=0))
    db.open_new_position(PositionRecord("AAPLUSDT", "苹果", "C", 1.0, 200.0, 180.0, 180.0, None, 200.0, "CLIENT_GUARD", "", entry_date="2026-01-01", hold_days=0))

    class DummyFetcher:
        def fetch_universe_daily(self, universe, macro_cfg):
            return bars, bars, bars, {"NVDAUSDT": bars, "AAPLUSDT": bars}, {}

    class DummyBroker:
        supports_native_stop_loss = False
        def get_exchange_positions(self): return {"NVDAUSDT": {"qty": 1.0}, "AAPLUSDT": {"qty": 1.0}}
        def get_open_orders(self): return []
        def get_account_snapshot(self): return AccountSnapshot(10000.0, 9700.0, 0.0, 300.0, 2)
        def get_capital_flows(self, start_time_ms=None): return []
        def get_funding_income(self, start_time_ms=None): return []

    eng = SopBotEngine({"execution": {}, "capital": {"max_dd_breaker_pct": 0.35}, "strategy_us_v4": {}}, {}, uni, "live", db, DummyBroker(), DummyFetcher(), _DummyNotifier())  # type: ignore[arg-type]
    eng.run_post_close(dry_run=False)
    open_now = db.get_open_positions()
    assert open_now["NVDAUSDT"].hold_days == 0  # 入场当日不累加
    assert open_now["AAPLUSDT"].hold_days == 1  # 次日起累加


def test_c6_crypto_rejected_and_truncated_signals_enter_4bar_cooldown(tmp_path: Path):
    """C-6: 加密槽位截断、流动性拒绝与算仓拒绝的原始信号均须写入 4 根冷却 last_sig_map。"""
    db = StateDB(str(tmp_path / "c6.db"))
    notifier = _DummyNotifier()
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    class C6Broker:
        def get_exchange_positions(self): return {}
        def get_open_orders(self): return []
        def get_contract_specs(self, syms): return {s: _fut_spec(s) for s in syms}
        def get_24h_quote_volumes(self): return {"BTCUSDT": 1e6}  # 故意低于 20M 门槛触发流动性拒绝
        def get_book_ticker(self, sym): return (50000.0, 50010.0)
        def get_account_snapshot(self): return AccountSnapshot(10000.0, 10000.0, 0.0, 0.0, 0)
        def get_capital_flows(self, start_time_ms=None): return []
        def get_funding_income(self, start_time_ms=None): return []
        def get_klines(self, sym, interval="4h", limit=1500):
            return [{"open_time_ms": t0 + i * 14400000, "close_time_ms": t0 + (i + 1) * 14400000 - 1, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000.0} for i in range(10)]

    eng = CryptoBotEngine(
        {"execution": {}, "capital": {"max_dd_breaker_pct": 0.40}, "liquidity": {"min_24h_vol_usdt": 20_000_000.0}, "strategy_crypto_v7": {"max_slots": 1}},
        "BTCUSDT", {"BTCUSDT": "比特币", "ETHUSDT": "以太坊"}, "live", db, C6Broker(), notifier,  # type: ignore[arg-type]
    )
    bar_ms = 9999999999999
    c_btc = SignalCandidate("2026-12-09 12:00 UTC", "BTCUSDT", "比特币", "crypto_core", "DC", 50000.0, 48000.0, 1000.0, 2.0, 0.2, direction=1)
    eng.strategy.evaluate_4h_close = lambda *a, **kw: CryptoEvalResult(  # type: ignore[method-assign]
        bar_open_ms=bar_ms,
        bar_time_utc="2026-12-09 12:00 UTC",
        is_weekend_blocked=False,
        trailing_updates=[],
        new_candidates=[c_btc],  # ETHUSDT 被 max_slots=1 截断，但仍在 raw_signal_symbols 中
        raw_signal_symbols=["BTCUSDT", "ETHUSDT"],
    )
    eng.run_4h_cycle(dry_run=False)
    sig_map = eng._load_last_sig_map()
    assert sig_map.get("BTCUSDT") == bar_ms  # 流动性拒绝也进冷却
    assert sig_map.get("ETHUSDT") == bar_ms  # 槽位截断也进冷却


def test_c7_c8_c9_stop_retry_reuses_cid_security_violation_and_60s_confirm(tmp_path: Path, monkeypatch):
    """C-7/C-8/C-9: 止损重试复用 clientAlgoId 且撤旧网络错不崩溃；SecurityViolation 隔离普通 SAPI 错误；加密看门狗 >=60s 才确认平仓。"""
    monkeypatch.setattr("bot.exchange.binance_futures.time.sleep", lambda _: None)

    # 1) C-7: 止损重试复用同一 clientAlgoId 并从 openAlgoOrders 恢复；撤旧网络错不导致 replace_stop_loss_atomic 失败
    ad = BinanceFuturesAdapter(api_key="k", api_secret="s", use_algo_conditional=True)
    ad.get_last_price = lambda s: 55000.0  # type: ignore[method-assign]
    cids: List[str] = []
    post_count = {"n": 0}

    def fake_c7(method, path, params=None):
        p = dict(params or {})
        if method == "POST" and path == "/fapi/v1/algoOrder":
            post_count["n"] += 1
            cids.append(str(p.get("clientAlgoId")))
            if post_count["n"] == 1:
                raise RuntimeError("timeout after accepted")
            raise AssertionError("第2次重试应从 openAlgoOrders 恢复，不应重复 POST")
        if method == "GET" and path == "/fapi/v1/openAlgoOrders":
            return [{
                "algoId": 77701,
                "clientAlgoId": cids[0],
                "symbol": "BTCUSDT",
                "side": "SELL",
                "orderType": "STOP_MARKET",
                "algoStatus": "NEW",
                "reduceOnly": True,
                "quantity": "0.1",
                "triggerPrice": "52000",
            }]
        if method == "DELETE" and path == "/fapi/v1/algoOrder":
            raise RuntimeError("network blip on cancel old")
        return {}

    ad._signed_request = fake_c7  # type: ignore[method-assign]
    res_rep = ad.replace_stop_loss_atomic("BTCUSDT", 0.1, "ALGO:OLD_1", 52000.0, _fut_spec("BTCUSDT"), direction=1)
    assert res_rep.success is True
    assert res_rep.sl_order_id == "ALGO:77701"
    assert len(cids) == 1

    # 2) C-8: SecurityViolation 仅由提现权限触发；普通 SAPI -2015 错误不阻塞 build_crypto_engine 启动
    monkeypatch.setenv("BINANCE_CRYPTO_API_KEY", "k")
    monkeypatch.setenv("BINANCE_CRYPTO_API_SECRET", "s")
    db_path = tmp_path / "c8.db"
    cfg = {
        "execution": {
            "mode": "live",
            "venue": "futures",
            "bot_id": "sop_crypto_c8",
            "account_group": "crypto_test",
            "telegram_poll_enabled": False,
        },
        "capital": {"capital_cap_usdt": 0.0, "risk_per_trade": 0.0143, "max_dd_breaker_pct": 0.40},
        "storage": {"db_path": str(db_path)},
        "strategy_crypto_v7": {"max_slots": 3},
    }

    monkeypatch.setattr(BinanceFuturesAdapter, "sync_server_time", lambda self: 0)
    monkeypatch.setattr(
        BinanceFuturesAdapter,
        "check_api_restrictions",
        lambda self: (_ for _ in ()).throw(BinanceAPIError(-2015, "Invalid API-key, IP, or permissions")),
    )
    eng_ok = build_crypto_engine(cfg, "BTCUSDT", {"BTCUSDT": "比特币"}, mode_override="live")
    assert eng_ok.mode == "live"
    assert eng_ok.db.is_paused() is True

    monkeypatch.setattr(
        BinanceFuturesAdapter,
        "check_api_restrictions",
        lambda self: (_ for _ in ()).throw(SecurityViolation("enableWithdrawals=true")),
    )
    with pytest.raises(SecurityViolation):
        build_crypto_engine(cfg, "BTCUSDT", {"BTCUSDT": "比特币"}, mode_override="live")

    # 3) C-9: 连续 2 次缺失间隔 < 60s 不提前平仓，>= 60s 才确认平仓，且 userTrades startTime 对齐 entry_date
    db_c9 = StateDB(str(tmp_path / "c9.db"))
    db_c9.open_new_position(PositionRecord("BTCUSDT", "比特币", "DC", 0.1, 50000.0, 48000.0, 48000.0, None, 50000.0, "SL1", "", "2026-12-07"))
    seen_since: List[int] = []

    class C9Broker:
        def get_exchange_positions(self): return {}
        def get_open_orders(self): return []
        def cancel_all_orders(self, sym): return None
        def get_account_snapshot(self): return AccountSnapshot(10000.0, 10000.0, 0.0, 0.0, 0)
        def get_capital_flows(self, start_time_ms=None): return []
        def get_funding_income(self, start_time_ms=None): return []
        def get_recent_exit_fill(self, sym, since_ms, direction=1):
            seen_since.append(since_ms)
            return {"avg_price": 48000.0, "filled_qty": 0.1, "fee_usdt": 1.0}

    t_now = [1_765_270_000.0]
    monkeypatch.setattr("bot.crypto_runner.time.time", lambda: t_now[0])
    eng_c9 = CryptoBotEngine(
        {"execution": {"watchdog_missing_confirm_sec": 60.0}, "capital": {"max_dd_breaker_pct": 0.40, "dd_warn_pct": 0.35}, "strategy_crypto_v7": {"max_slots": 3}},
        "BTCUSDT", {"BTCUSDT": "比特币"}, "live", db_c9, C9Broker(), _DummyNotifier(),  # type: ignore[arg-type]
    )
    assert eng_c9.run_watchdog()["closed"] == []  # 第 1 次
    t_now[0] += 15.0
    assert eng_c9.run_watchdog()["closed"] == []  # 仅过 15s (<60s)，不提前平仓
    t_now[0] += 50.0
    r_c9 = eng_c9.run_watchdog()
    assert r_c9["closed"] == ["BTCUSDT"]  # 累计 65s >= 60s，确认平仓
    expected_entry_ms = int(datetime(2026, 12, 7, tzinfo=timezone.utc).timestamp() * 1000)
    assert seen_since and seen_since[0] >= expected_entry_ms


def test_l5_wal_keepalive_dashboard_health_503_and_crypto_logs(tmp_path: Path):
    """L-5 + P3: StateDB WAL 保活、看板 /health 实查库（缺失返回 503）及读取 sop_crypto_*.log。"""
    db_path = tmp_path / "l5.db"
    db = StateDB(str(db_path))
    db.set_state("paused", "0")
    db.start_wal_keepalive()
    assert db._keepalive_conn is not None
    ok, msg = _check_db_health(db_path)
    assert ok is True and msg == "ok"
    db.close_wal_keepalive()
    assert db._keepalive_conn is None

    # 加密日志读取 sop_crypto_*.log
    log_dir = tmp_path / "logs_crypto"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "sop_crypto_20261209.log").write_text("line1\ncrypto_ready\n", encoding="utf-8")
    assert _read_tail_logs(log_dir) == ["line1", "crypto_ready"]

    # /health 在数据库存在时返回 200，在数据库缺失时返回 503
    missing_db = tmp_path / "missing.db"
    srv = create_dashboard_server("127.0.0.1", 0, str(missing_db), str(log_dir), "admin", "StrongPass123!")
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as ei:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3)
        assert ei.value.code == 503
    finally:
        srv.shutdown()
        srv.server_close()


def test_l6_l7_l8_telegram_group_guard_backlog_skip_idempotency_and_nonblocking_queue(tmp_path: Path):
    """L-6/L-7/L-8: 空白名单拒群聊仅放私聊；首启跳过积压、逐条先存 offset 与 /deposit 幂等；满队列永不阻塞调用线程。"""
    # 1) L-6: 空白名单拦截群聊（负数 chat_id）与非本人私聊，放行本人私聊
    tg = TelegramNotifier(bot_token="fake:tok", chat_id="-100123456", allowed_user_ids=[])

    class GroupResp:
        def raise_for_status(self): pass
        def json(self):
            return {"result": [{"update_id": 101, "message": {"chat": {"id": -100123456}, "from": {"id": 999}, "text": "/flatten"}}]}

    tg.session.get = lambda *a, **kw: GroupResp()  # type: ignore[method-assign]
    assert tg.poll_updates() == []
    assert tg.last_seen_update_id == 101

    tg_dm = TelegramNotifier(bot_token="fake:tok", chat_id="999", allowed_user_ids=[])

    class DmResp:
        def raise_for_status(self): pass
        def json(self):
            return {"result": [{"update_id": 102, "message": {"chat": {"id": 999}, "from": {"id": 999}, "text": "/status"}}]}

    tg_dm.session.get = lambda *a, **kw: DmResp()  # type: ignore[method-assign]
    assert len(tg_dm.poll_updates()) == 1

    # 2) L-7: 全新库首启跳过积压、后续逐条先存 offset（即使处理抛错也不重放）、相同 message_id /deposit 幂等去重
    db = StateDB(str(tmp_path / "l7.db"))

    class FakeBroker:
        supports_native_stop_loss = False
        def __init__(self) -> None:
            self.eq = 10000.0
        def adjust_wallet_balance(self, delta: float): self.eq += delta
        def get_account_snapshot(self): return AccountSnapshot(self.eq, self.eq, 0.0, 0.0, 0)

    class ScriptedTg:
        def __init__(self) -> None:
            self.batches: List[List[Dict[str, Any]]] = []
            self.last_seen_update_id = None
            self.sent: List[str] = []
        def poll_updates(self, offset=None):
            return self.batches.pop(0) if self.batches else []
        def send_message(self, text: str, reply_markup=None):
            self.sent.append(text)
            return True

    stg = ScriptedTg()
    stg.batches = [
        [{"update_id": 10, "message": {"message_id": 1, "text": "/deposit 5000 历史积压"}}],
        [
            {"update_id": 11, "message": {"message_id": 2, "text": "/deposit 1000 正常入金"}},
            {"update_id": 12, "message": {"message_id": 2, "text": "/deposit 1000 重复投递"}},
        ],
    ]
    eng = SopBotEngine({"execution": {}, "capital": {}, "strategy_us_v4": {}}, {}, [], "paper", db, FakeBroker(), None, stg)  # type: ignore[arg-type]
    assert eng.process_telegram_updates() == 0  # 首启跳过历史积压
    assert db.get_state("last_tg_offset") == "10"
    assert db.get_nav_state()["net_principal"] == pytest.approx(0.0)

    assert eng.process_telegram_updates() == 2  # 处理 11 (成功) 与 12 (同 message_id 被幂等拒绝但 offset 仍推进)
    assert db.get_state("last_tg_offset") == "12"
    assert db.get_nav_state()["net_principal"] == pytest.approx(11000.0)
    assert any("已登记" in m for m in stg.sent) and any("跳过重复执行" in m for m in stg.sent)

    # 3) L-8: 异步队列满时绝不调用 _send_sync，优先丢弃最旧非关键消息并保留新关键告警
    q_tg = TelegramNotifier(bot_token="fake:tok", chat_id="999", async_queue=False)
    q_tg._async_queue = True
    q_tg._worker_started = True  # 不启动后台消费线程，强制队列保持满载
    sync_called = {"n": 0}
    q_tg._send_sync = lambda *a, **kw: (sync_called.__setitem__("n", sync_called["n"] + 1) or True)  # type: ignore[method-assign]
    for i in range(200):
        q_tg.send_message(f"普通日志 #{i}")
    assert q_tg._send_q.full()
    assert q_tg.send_message("🚨 CRITICAL 熔断告警") is True
    assert sync_called["n"] == 0  # 永不同步阻塞
    items = []
    while not q_tg._send_q.empty():
        items.append(q_tg._send_q.get_nowait()[0])
    assert len(items) == 200
    assert items[0] == "普通日志 #1"
    assert items[-1] == "🚨 CRITICAL 熔断告警"
