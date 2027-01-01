"""实盘前批次一。仅使用临时 SQLite 与离线行情、委托替身。"""

import sys
from datetime import datetime
from unittest.mock import Mock

import pytest

from bot import runner
from bot.core.capital_ledger import sync_capital_and_nav
from bot.core.models import AccountSnapshot, ContractSpec, ExecutionResult, OrderPlan, PositionRecord
from bot.exchange.binance_equity_spot import BinanceAPIError, BinanceEquitySpotAdapter
from bot.storage.state_db import StateDB, validate_runtime_mode, validate_us_venue


DAY = "2026-12-15"
SYM = "NVDAUSDT"
CORE = "QQQUSDT"


def spec(sym):
    return ContractSpec(sym, "TRADING", "US_EQUITY_SPOT", 0.01, 1, 1, 5)


def position(qty=10, sym=SYM, engine="A"):
    return PositionRecord(sym, sym, engine, qty, 110, 105, 105, None, 110, "CLIENT_GUARD", "", DAY)


class OfflineBroker:
    supports_native_stop_loss = False
    open_position_with_protection = BinanceEquitySpotAdapter.open_position_with_protection
    _is_tradable_rem = staticmethod(BinanceEquitySpotAdapter._is_tradable_rem)
    _is_unknown_outcome_api_error = staticmethod(BinanceEquitySpotAdapter._is_unknown_outcome_api_error)

    def __init__(self):
        self.get_book_ticker = Mock(return_value=(99.99, 100))
        self._get_funding_symbol_balance = Mock(return_value=None)
        self._get_funding_symbol_qty = Mock(return_value=None)
        self._place_equity_order = Mock(side_effect=["one", "two"])
        self._poll_order_detail = Mock(return_value=("NEW", 0, 0))
        self._cancel_order = Mock(return_value=True)
        self.get_open_orders = Mock(return_value=[])
        self.get_exchange_positions = Mock(return_value={})
        self.get_account_snapshot = Mock(return_value=AccountSnapshot(10000, 10000, 0, 0, 0))
        self.close_position_protective = Mock()
        self.ensure_account_settings = Mock()
        self.get_capital_flows = Mock(return_value=[])

    def get_contract_specs(self, symbols):
        return {s: spec(s) for s in symbols}

    def get_24h_quote_volumes(self):
        return {SYM: 1e9, "TSLAUSDT": 1e9}


@pytest.fixture
def eng(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "is_us_settlement_blackout_now", lambda: False)
    db = StateDB(str(tmp_path / "us.db"))
    settings = {"capital": {}, "execution": {"venue": "equity_spot"}, "liquidity": {}}
    return runner.SopBotEngine(settings, {}, [], "paper", db, OfflineBroker(), None, Mock())


def buy_core(eng):
    return eng._buy_core_position(1010, DAY, "测试", spec(CORE))


def prepare_open(eng, monkeypatch):
    rows = [
        dict(id=i, symbol=s, engine="A", initial_sl=90, cn_name=s, atr14=4, rs63=10-i)
        for i, s in enumerate([SYM, "TSLAUSDT"], 1)
    ]
    monkeypatch.setattr(eng.db, "get_pending_signals", Mock(return_value=rows))
    monkeypatch.setattr(runner, "compute_order_plan", lambda **kw: OrderPlan(
        True, kw["symbol"], "A", qty=10, initial_sl=90, target_notional=1000,
    ))


@pytest.mark.parametrize("error", [TimeoutError(), BinanceAPIError(-1007, "未知", 400),
                                   BinanceAPIError(-1, "服务端异常", 503)])
def test_intent_precedes_send_and_unknown_blocks_next_candidate(eng, monkeypatch, error):
    prepare_open(eng, monkeypatch)
    observed = []

    def send(**kw):
        observed.append((kw, eng._get_pending_buy_orders()))
        raise error

    eng.broker._place_equity_order.side_effect = send
    result = eng._run_market_open_locked(exec_date_override=DAY)
    assert result["opened"] == [] and len(observed) == 1
    kw, orders = observed[0]
    cid = kw["client_order_id"]
    assert orders[cid]["status"] == "SUBMITTING" and orders[cid]["order_id"] == ""
    assert orders[cid]["recorded_filled_qty"] == 0
    assert orders[cid]["reserved_notional"] == pytest.approx(kw["price"] * float(kw["qty"]))
    assert eng._get_pending_buy_orders()[cid]["status"] == "SUBMIT_UNKNOWN"
    assert not eng._can_submit_new_buy()
    assert buy_core(eng) is None
    assert eng.broker._place_equity_order.call_count == 1


def test_submission_failure_and_explicit_rejection(eng):
    with pytest.raises(OSError):
        eng.broker.open_position_with_protection(
            SYM, "A", 10, 90, spec(SYM), on_order_submitted=Mock(side_effect=OSError("写库失败")),
        )
    eng.broker._place_equity_order.assert_not_called()
    eng.broker._place_equity_order.side_effect = BinanceAPIError(-1013, "明确拒绝", 400)
    with pytest.raises(BinanceAPIError):
        buy_core(eng)
    assert eng._can_submit_new_buy() and not eng._get_pending_buy_orders()


@pytest.mark.parametrize("other", [False, True])
def test_first_tier_releases_only_its_own_reservation(eng, other):
    def poll(oid, timeout_sec):
        if oid == "one":
            rec = next(iter(eng._get_pending_buy_orders().values()))
            assert (rec["order_id"], rec["status"]) == ("one", "NEW")
            if other:
                eng._upsert_pending_buy_order({"symbol": SYM, "order_id": "other"})
            return "CANCELED", 0, 0
        return "FILLED", 10, 100

    eng.broker._poll_order_detail.side_effect = poll
    result = buy_core(eng)
    assert eng.broker._place_equity_order.call_count == (1 if other else 2)
    if other:
        assert result is None and list(eng._get_pending_buy_orders()) == ["other"]
    else:
        assert result["qty"] == 10 and not eng._get_pending_buy_orders()


def test_only_matching_unknown_buy_is_cancelled_when_paused(eng):
    eng._upsert_pending_buy_order({"symbol": SYM, "client_order_id": "abc", "status": "SUBMITTING"})
    assert eng._reconcile_pending_buy_orders()["still_pending"]
    order = dict(symbol=SYM, side="BUY", clientOrderId="abc", orderId="match")
    eng.broker.get_open_orders.return_value = [
        dict(order, symbol=CORE), dict(order, side="SELL"), dict(order, clientOrderId="other"), order,
    ]
    assert eng._reconcile_pending_buy_orders(cancel_if_paused=True)["still_pending"]
    eng.broker._cancel_order.assert_called_once_with("match")
    assert eng._get_pending_buy_orders()["abc"]["order_id"] == "match"
    eng.broker._poll_order_detail.return_value = ("CANCELED", 0, 0)
    assert eng._reconcile_pending_buy_orders()["resolved"] == ["abc"]


@pytest.mark.parametrize("raw", ["Paper", "paper ", " LIVE", "", None, "demo", 1, []])
def test_invalid_mode_before_db(raw):
    with pytest.raises(ValueError, match="mode"):
        runner.build_engine({"execution": {"mode": raw, "venue": "equity_spot"}}, {}, [])


@pytest.mark.parametrize("raw", ["Spot", "equity_spot ", "FUTURES", "", "other", None])
def test_invalid_venue_before_db(raw):
    with pytest.raises(ValueError, match="venue"):
        runner.build_engine({"execution": {"mode": "paper", "venue": raw}}, {}, [])


def test_valid_values_and_empty_override():
    for mode in ("paper", "semi_auto", "live"):
        assert validate_runtime_mode(mode) == mode
    for venue in ("equity_spot", "futures"):
        assert validate_us_venue(venue) == venue
    with pytest.raises(ValueError, match="mode"):
        runner.build_engine({"execution": {"mode": "live"}}, {}, [], mode_override="")


@pytest.mark.parametrize("core", [False, True])
def test_partial_buy_reconciles_only_unrecorded_delta(eng, monkeypatch, core):
    eng.broker._poll_order_detail.return_value = ("PARTIALLY_FILLED", 4, 100)
    sym = CORE if core else SYM
    if core:
        buy_core(eng)
    else:
        prepare_open(eng, monkeypatch)
        eng._run_market_open_locked(exec_date_override=DAY)
    assert eng.db.get_open_positions()[sym].qty == 4
    rec, = eng._get_pending_buy_orders().values()
    assert rec["recorded_filled_qty"] == 4 and rec["qty"] == 6
    eng.broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    eng._reconcile_pending_buy_orders()
    eng._reconcile_pending_buy_orders()
    assert eng.db.get_open_positions()[sym].qty == 10
    with eng.db._connect() as conn:
        assert [r[0] for r in conn.execute("SELECT qty FROM execution_fills ORDER BY id")] == [4, 6]
    assert eng._can_submit_new_buy()


def test_independent_equal_quantity_is_not_skipped(eng):
    eng.db.open_new_position(position(4, CORE, "CORE"))
    eng._upsert_pending_buy_order({"order_id": "new", "symbol": CORE, "engine": "CORE"})
    eng.broker._poll_order_detail.return_value = ("FILLED", 4, 100)
    eng._reconcile_pending_buy_orders()
    pos = eng.db.get_open_positions()[CORE]
    assert (pos.qty, pos.entry_price) == (8, 105)


def test_second_tier_cumulative_fill_excludes_first_tier(eng):
    eng.broker._poll_order_detail.side_effect = [
        ("PARTIALLY_FILLED", 3, 100), ("CANCELED", 3, 100),
        ("PARTIALLY_FILLED", 1, 100), ("NEW", 1, 100), ("FILLED", 7, 100),
    ]
    buy_core(eng)
    assert eng.db.get_open_positions()[CORE].qty == 4
    rec, = eng._get_pending_buy_orders().values()
    assert rec["recorded_filled_qty"] == 1
    eng._reconcile_pending_buy_orders()
    assert eng.db.get_open_positions()[CORE].qty == 10


def test_flatten_position_error_prompts_and_pauses_before_order_lookup(eng):
    eng.broker.get_exchange_positions.side_effect = TimeoutError("查仓超时")
    observed = []
    eng.broker.get_open_orders.side_effect = lambda: observed.append(eng.db.is_paused()) or []
    assert eng.handle_telegram_update({"message": {"text": "/flatten"}}) == "FLATTEN_PROMPTED"
    assert observed == [True] and eng.db.is_paused()
    assert "查仓超时" in str(eng.notifier.send_flatten_confirmation.call_args)
    result = eng.flatten_all_positions()
    assert "查仓超时" in result["failed"][0]["reason"]


def test_flatten_busy_and_unresolved_buy_disclosed(eng):
    eng.db.open_new_position(position())
    eng._upsert_pending_buy_order({"symbol": CORE, "order_id": "buy"})
    assert eng._try_begin_symbol_exit(SYM)
    try:
        result = eng.flatten_all_positions()
    finally:
        eng._end_symbol_exit(SYM)
    for field in ("failed", "pending_orders"):
        assert {o["symbol"] for o in result[field]} == {SYM, CORE}
    eng.broker.close_position_protective.assert_not_called()


@pytest.mark.parametrize("status,qty,blocked", [
    ("CANCELED", 0, False), ("NEW", 0, True), ("CANCELED", 1, True), ("FILLED", 2, True),
])
def test_flatten_rechecks_exchange_orders(eng, status, qty, blocked):
    eng.broker.get_open_orders.return_value = [dict(symbol=SYM, orderId="external", side="BUY")]
    eng.broker._poll_order_detail.return_value = (status, qty, 100)
    result = eng.flatten_all_positions()
    eng.broker._poll_order_detail.assert_called_once_with("external", timeout_sec=0.5)
    assert bool(result["failed"]) == bool(result["pending_orders"]) == blocked


@pytest.mark.parametrize("partial", [0, 4])
def test_unknown_sell_survives_restart_and_settles_once(eng, partial):
    eng.db.open_new_position(position())
    broker = eng.broker
    broker.close_position_protective.return_value = ExecutionResult(
        bool(partial), SYM, "EQUITY_CLOSE_PENDING_CANCEL", partial, 100, order_id="sell",
        requested_qty=10, is_partial=True, order_status="NEW", unresolved_qty=10-partial,
    )
    eng.run_client_sl_guard(force_session_open=True)
    assert eng.db.get_open_positions()[SYM].qty == 10-partial
    assert eng._get_pending_sell_orders()[SYM]["recorded_filled_qty"] == partial
    assert "🚨" in str(eng.notifier.send_message.call_args_list)
    assert not eng._can_submit_new_buy()
    eng = runner.SopBotEngine(eng.settings, {}, [], "paper", StateDB(str(eng.db.db_path)), broker, None, Mock())
    eng.run_client_sl_guard(force_session_open=True)
    broker._cancel_order.assert_called_once_with("sell")
    eng.run_watchdog(skip_yield_sync=True)
    result = eng.flatten_all_positions()
    assert result["pending_orders"] and result["failed"]
    assert eng.db.get_open_positions()[SYM].qty == 10-partial
    assert sum("卖单未决]" in c.args[0] for c in eng.notifier.send_message.call_args_list) == 1
    broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    eng.run_client_sl_guard(force_session_open=True)
    assert not eng._get_pending_sell_orders() and not eng.db.get_open_positions()
    broker.close_position_protective.assert_called_once()
    assert sum(t["qty"] for t in eng.db.get_recent_trades()) == 10


def test_unknown_sell_exception_never_blindly_retries(eng):
    eng.db.open_new_position(position())
    eng.broker.close_position_protective.side_effect = TimeoutError("卖单发送超时")
    eng.run_client_sl_guard(force_session_open=True)
    eng.run_client_sl_guard(force_session_open=True)
    eng.broker.close_position_protective.assert_called_once()
    assert eng._get_pending_sell_orders()[SYM]["order_id"] == ""
    assert eng.notifier.send_message.call_count == 1


@pytest.mark.parametrize("equity,degraded,expected_dd", [
    (0, "", 1), (-5, "", 1), (0, "snapshot", 0), (0, "flow", 0), (500, "", 0.5),
])
def test_nonpositive_equity_and_breaker_block_new_risk(eng, equity, degraded, expected_dd):
    eng.db.ensure_nav_initialized(1000)
    eng.db.open_new_position(position())
    eng.broker.get_account_snapshot.return_value = AccountSnapshot(
        equity, 0, 0, 1000, 1, valuation_fallback=degraded == "snapshot",
    )
    if degraded == "flow":
        eng.broker.get_capital_flows.side_effect = TimeoutError()
    nav = sync_capital_and_nav(eng.db, eng.broker, None, "live", "测试", 0, 0.35, sync_passive_yield=False)
    assert nav.nav == 1-expected_dd and nav.dd_pct == expected_dd
    assert nav.tripped is (not degraded)
    assert not nav.allow_new_risk


@pytest.mark.parametrize("failure", ["error", "orphans", "exception", "buy", "sell"])
def test_open_reconciliation_blocks_all_buys_but_preserves_exits(eng, monkeypatch, failure):
    prepare_open(eng, monkeypatch)
    eng.core_cfg = {"enabled": True}
    eng.db.set_state("last_macro_json", '{"regime": 2}')
    pos = position(5, "EXIT", "C")
    pos.pending_exit = True
    eng.db.open_new_position(pos)
    eng.broker.close_position_protective.return_value = ExecutionResult(True, "EXIT", "CLOSE", 5, 100)
    eng.run_watchdog = Mock(return_value={})
    if failure == "exception":
        eng.run_watchdog.side_effect = TimeoutError("对账超时")
    elif failure == "buy":
        eng._upsert_pending_buy_order({"symbol": SYM, "order_id": "one"})
    elif failure == "sell":
        eng._upsert_pending_sell_order({"symbol": SYM, "order_id": "one"})
    else:
        eng.run_watchdog.return_value = {failure: [SYM]}
    res = eng._run_market_open_locked(exec_date_override=DAY)
    assert res["halted_untrusted"] and not res["opened"] and res["closed_c"]
    eng.broker._place_equity_order.assert_not_called()
    assert "OPEN_RECON_BLOCKED" in str(eng.db.get_recent_audit_logs())


@pytest.mark.parametrize("already_done", [False, True])
def test_daemon_catchup_queued_after_guards(monkeypatch, eng, already_done):
    sched = Mock()
    monkeypatch.setattr(runner, "BlockingScheduler", lambda **kw: sched)
    monkeypatch.setattr(runner, "load_configs", lambda _: ({"storage": {}, "execution": {}}, {}, []))
    monkeypatch.setattr(runner, "setup_logging", Mock())
    monkeypatch.setattr(runner, "build_engine", Mock(return_value=eng))
    monkeypatch.setattr(runner, "touch_daemon_heartbeat", Mock())
    monkeypatch.setattr(runner.atexit, "register", Mock())
    monkeypatch.setattr(eng.db, "start_wal_keepalive", Mock())
    monkeypatch.setattr(runner, "now_et", lambda: datetime(2026, 12, 15, 17))
    monkeypatch.setattr(runner, "is_nyse_trading_day", lambda _: True)
    monkeypatch.setattr(sys, "argv", ["runner", "--daemon"])
    eng.run_post_close = Mock()
    if already_done:
        eng.db.set_state("last_post_close_date", DAY)
    before = datetime.now(runner.ET_TZ)
    runner.main()
    eng.run_post_close.assert_not_called()
    sched.start.assert_called_once()
    assert sched.method_calls[-1][0] == "start"
    jobs = {c.kwargs["id"]: c.args for c in sched.add_job.call_args_list}
    assert {"daemon_heartbeat", "client_sl_guard"} <= jobs.keys()
    key = "startup_post_close_catchup"
    if already_done:
        assert key not in jobs
    else:
        assert list(jobs)[-1] == key
        fn, trigger = jobs[key]
        assert isinstance(trigger, runner.DateTrigger)
        assert 2.9 <= (trigger.run_date - before).total_seconds() <= 5
        fn()
        eng.run_post_close.assert_called_once()


def test_unknown_buy_deduplicates_by_client_id_and_warns_on_failed_lookup(eng, caplog):
    eng._upsert_pending_buy_order({"symbol": SYM, "client_order_id": "cid", "reserved_notional": 100})
    eng.broker.get_open_orders.return_value = [
        dict(symbol=SYM, side="BUY", orderId="one", clientOrderId="cid", price=100, qty=1),
        dict(symbol=CORE, side="BUY", orderId="two", price=200, qty=1),
    ]
    assert eng._reserved_buy_notional() == 300
    eng.broker.get_open_orders.side_effect = TimeoutError()
    assert eng._reserved_buy_notional() == 100
    assert "查询交易所活动买单失败" in caplog.text


@pytest.mark.parametrize("cfg", [{"mode": "live"}, {"venue": "equity_spot"}])
def test_missing_identity_fails_before_db(cfg):
    with pytest.raises(ValueError):
        runner.build_engine({"execution": cfg}, {}, [])


def test_second_tier_timeout_preserves_first_fill_and_reservation(eng):
    eng.broker._place_equity_order.side_effect = ["one", TimeoutError()]
    eng.broker._poll_order_detail.return_value = ("CANCELED", 3, 100)
    buy_core(eng)
    assert eng.db.get_open_positions()[CORE].qty == 3
    rec, = eng._get_pending_buy_orders().values()
    assert (rec["status"], rec["qty"], rec["recorded_filled_qty"]) == ("SUBMIT_UNKNOWN", 7, 0)
    assert not eng._can_submit_new_buy()


def test_terminal_sell_delta_rollback_and_retry(eng):
    eng.db.open_new_position(position())
    eng.broker.close_position_protective.return_value = ExecutionResult(
        True, SYM, "EQUITY_CLOSE_PENDING_CANCEL", 2, 100, order_id="sell", unresolved_qty=8,
    )
    eng.run_client_sl_guard(force_session_open=True)
    eng.broker._poll_order_detail.side_effect = [
        ("NEW", 2, 100), ("CANCELED", 5, 100), ("CANCELED", 5, 100),
    ]
    with eng.db._connect() as conn:
        conn.execute("""
            CREATE TRIGGER reject_clear BEFORE UPDATE ON bot_state
            WHEN NEW.key='pending_sell_orders_json' AND NEW.value=''
            BEGIN SELECT RAISE(ABORT, '模拟清除失败'); END
        """)
    assert eng._reconcile_pending_sell_orders()
    assert eng.db.get_open_positions()[SYM].qty == 8
    with eng.db._connect() as conn:
        conn.execute("DROP TRIGGER reject_clear")
    assert eng._reconcile_pending_sell_orders() == {}
    assert eng.db.get_open_positions()[SYM].qty == 5
    assert sum(t["qty"] for t in eng.db.get_recent_trades()) == 5
    eng.broker.close_position_protective.assert_called_once()


def test_stale_dormant_flag_cannot_mask_open_position_loss(eng):
    eng.db.ensure_nav_initialized(1000)
    eng.db.set_state("nav_dormant", "1")
    eng.db.open_new_position(position())
    eng.broker.get_account_snapshot.return_value = AccountSnapshot(0, 0, 0, 0, 0)
    nav = eng._sync_nav_status(sync_passive_yield=False)
    assert nav.tripped and nav.dd_pct == 1 and not nav.allow_new_risk
