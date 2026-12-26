"""实盘前批次二。所有交易、通知和账户请求只使用本地替身。"""

import json
from unittest.mock import Mock

import pytest

from bot import crypto_runner as cr
from bot.core.models import AccountSnapshot, ContractSpec, ExecutionResult, PositionRecord, SignalCandidate
from bot.core.strategy_crypto_v7 import CryptoEvalResult
from bot.exchange.binance_futures import BinanceAPIError, BinanceFuturesAdapter, matches_protection
from bot.storage.state_db import StateDB


SYM = "BTCUSDT"
SPEC = ContractSpec(SYM, "TRADING", "PERPETUAL", 0.01, 0.01, 0.01, 5)
ACCOUNT = dict(totalMarginBalance="1000", availableBalance="500", totalUnrealizedProfit="1",
               assets=[dict(asset="USDT", walletBalance="999")], positions=[])
RISK = dict(symbol=SYM, positionAmt="1", entryPrice="100", markPrice="101", unRealizedProfit="1", notional="101")
SL = dict(symbol=SYM, side="SELL", type="STOP_MARKET", stopPrice="90", status="NEW",
          origQty="1", reduceOnly=True, orderId="SL")


@pytest.fixture
def db(tmp_path):
    return StateDB(tmp_path / "crypto.db")


@pytest.fixture
def adapter(db, monkeypatch):
    ad = BinanceFuturesAdapter("crypto", "secret")
    ad.intent_db = db
    ad.permissions_verified = True
    ad.get_book_ticker = lambda sym: (100, 100)
    ad._signed_request = Mock(side_effect=AssertionError("禁止访问网络"))
    ad._place_stop_loss_with_retry = Mock(return_value="SL")
    monkeypatch.setattr("bot.exchange.binance_futures.time.sleep", lambda _: None)
    return ad


def config(mode="live"):
    return {"execution": dict(mode=mode, venue="futures", bot_id="crypto", account_group="isolated"),
            "capital": {}, "strategy_crypto_v7": {"max_slots": 3}}


def engine(db, broker, mode="live"):
    return cr.CryptoBotEngine(config(mode), SYM, {SYM: "比特币"}, mode, db, broker, Mock())


def position():
    return PositionRecord(SYM, "比特币", "DC", 1, 100, 90, 90, None, 100, "SL", "", "2026-12-01")


def result(status="FILLED", qty=1):
    return dict(status=status, executedQty=str(qty), avgPrice="100", orderId="1")


def command(eng, text):
    return eng.handle_telegram_update({"message": {"text": text}})


@pytest.mark.parametrize("mode", ["Paper", "paper ", "", None, False, 1, "LIVE"])
def test_invalid_mode_before_db(monkeypatch, mode):
    monkeypatch.setattr(cr, "StateDB", Mock(side_effect=AssertionError))
    with pytest.raises(ValueError):
        cr.build_crypto_engine(config(mode), SYM, {})
    if mode is not None:
        with pytest.raises(ValueError):
            cr.build_crypto_engine(config(), SYM, {}, mode_override=mode)


@pytest.mark.parametrize("key", ["venue", "bot_id", "account_group"])
@pytest.mark.parametrize("value", [" ", None, False])
def test_identity_before_db(monkeypatch, key, value):
    cfg = config()
    cfg["execution"][key] = value
    monkeypatch.setattr(cr, "StateDB", Mock(side_effect=AssertionError))
    with pytest.raises(ValueError):
        cr.build_crypto_engine(cfg, SYM, {})


def test_no_example_or_generic_credentials(tmp_path, monkeypatch):
    with pytest.raises(FileNotFoundError):
        cr.load_crypto_configs(str(tmp_path / "missing.yaml"))
    for key in ("API_KEY", "API_SECRET"):
        monkeypatch.setenv("BINANCE_" + key, "us")
        monkeypatch.delenv("BINANCE_CRYPTO_" + key, raising=False)
    with pytest.raises(ValueError, match="专用"):
        cr.build_crypto_engine(config(), SYM, {})


def test_permission_unknown_blocks_only_open(tmp_path, monkeypatch):
    monkeypatch.setenv("BINANCE_CRYPTO_API_KEY", "k")
    monkeypatch.setenv("BINANCE_CRYPTO_API_SECRET", "s")
    monkeypatch.setattr(cr, "TelegramNotifier", Mock())
    monkeypatch.setattr(BinanceFuturesAdapter, "sync_server_time", Mock())
    monkeypatch.setattr(BinanceFuturesAdapter, "check_api_restrictions", Mock(side_effect=TimeoutError))
    cfg = config()
    cfg["storage"] = {"db_path": str(tmp_path / "permission.db")}
    eng = cr.build_crypto_engine(cfg, SYM, {})
    assert eng.db.is_paused() and not eng.broker.permissions_verified
    assert eng.broker.intent_db is eng.db


@pytest.mark.parametrize("payload", [{}, [], None, {**ACCOUNT, "assets": {}}, {**ACCOUNT, "positions": [2]},
                                     {**ACCOUNT, "totalMarginBalance": True}, {**ACCOUNT, "availableBalance": "nan"},
                                     {**ACCOUNT, "totalUnrealizedProfit": "inf"}, {**ACCOUNT, "multiAssetsMargin": "false"}])
def test_account_invalid(adapter, payload):
    adapter._signed_request = lambda *a: payload
    with pytest.raises(ValueError):
        adapter.get_account_snapshot()


@pytest.mark.parametrize("payload", [{}, [], None, [None], [{}], [{**RISK, "entryPrice": "nan"}],
                                     [{**RISK, "positionAmt": True}], [{**RISK, "markPrice": None}], [RISK, RISK]])
def test_position_invalid(adapter, payload):
    adapter._signed_request = lambda *a: payload
    with pytest.raises(ValueError):
        adapter.get_exchange_positions()


@pytest.mark.parametrize("flag,available,blocked", [("false", 10, True), ("true", 10, True), (True, 0, True),
                                                     (False, 10, True), (True, 10, False)])
def test_collateral_requires_boolean_and_margin(adapter, flag, available, blocked):
    account = dict(ACCOUNT, availableBalance=available, assets=[dict(asset="BFUSD", walletBalance=10)])
    adapter._signed_request = lambda m, p: account if p.endswith("account") else {"multiAssetsMargin": flag}
    assert adapter.get_account_snapshot().earn_degraded is blocked


FLOW = dict(time=12345, tranId="x", income="1", asset="USDT")


@pytest.mark.parametrize("rows", [{}, None, [1], [{}], [dict(FLOW, time=0)], [dict(FLOW, time=True)],
                                  [dict(FLOW, asset="")], [dict(FLOW, income="nan")], [dict(FLOW, income=False)],
                                  [dict(FLOW, income="bad")], [FLOW] * 1000])
def test_transfer_invalid_then_empty(adapter, rows):
    adapter._signed_request = Mock(side_effect=[rows, []])
    assert adapter.get_capital_flows() == [] and adapter.last_flow_fetch_had_error
    assert adapter.get_capital_flows() == [] and not adapter.last_flow_fetch_had_error


def test_transfer_page_overlap_and_limit(adapter):
    rows = [dict(FLOW, time=i + 1, tranId=i + 1) for i in range(1000)]
    adapter._signed_request = Mock(side_effect=[rows, [rows[-1], dict(FLOW, time=1000)]])
    assert len(adapter.get_capital_flows()) == 1001
    assert adapter._signed_request.call_args.args[-1]["startTime"] == 1000
    adapter._signed_request = lambda m, p, params: [
        dict(FLOW, time=params["startTime"] + i, tranId=i) for i in range(1000)
    ]
    assert adapter.get_capital_flows(1) == [] and adapter.last_flow_fetch_had_error


@pytest.mark.parametrize("opening", [True, False])
@pytest.mark.parametrize("state", ["NEW", "PARTIALLY_FILLED", "UNKNOWN", "NOT_FOUND"])
def test_inflight_never_retries_and_survives_restart(db, adapter, opening, state):
    posts = []

    def send(method, path, p):
        posts.append(p)
        assert db.crypto_intents()[p["newClientOrderId"]]["reduceOnly"] is not opening
        if state in ("UNKNOWN", "NOT_FOUND"):
            raise TimeoutError
        return result(state, 0.2)

    adapter._signed_request = send
    adapter._query_order_by_cid_status = Mock(return_value=(state, None))
    adapter._get_symbol_signed_pos_qty_and_entry = Mock(return_value=(0.2, 100))
    if opening:
        res = adapter.open_position_with_protection(SYM, "DC", 1, 90, SPEC)
        assert adapter._place_stop_loss_with_retry.call_args.args[1] == 0.2
    else:
        res = adapter.close_position_protective(SYM, 1, SPEC)
    assert not res.success and len(posts) == 1 and db.is_paused()
    restarted = StateDB(db.db_path)
    assert list(restarted.crypto_intents()) == [posts[0]["newClientOrderId"]]
    eng = engine(restarted, adapter)
    eng._reconcile_intents()
    assert restarted.crypto_intents() and len(posts) == 1
    adapter._query_order_by_cid_status.return_value = ("FOUND", result("EXPIRED", 0.2))
    eng._reconcile_intents()
    assert not restarted.crypto_intents() and len(posts) == 1


@pytest.mark.parametrize("opening", [True, False])
def test_terminal_partial_only_retries_delta(db, adapter, opening):
    posts = []

    def send(method, path, p):
        posts.append(p)
        assert p["newClientOrderId"] in db.crypto_intents()
        return result("EXPIRED", 0.7) if len(posts) == 1 else result("FILLED", 0.3)

    adapter._signed_request = send
    if opening:
        adapter._get_symbol_signed_pos_qty_and_entry = Mock(return_value=(0, 0))
    else:
        adapter._get_symbol_signed_pos_qty_and_entry = Mock(side_effect=[(0.3, 100), (0, 0), (0, 0)])
    adapter.get_open_orders = Mock(return_value=[])
    res = (adapter.open_position_with_protection(SYM, "DC", 1, 90, SPEC) if opening
           else adapter.close_position_protective(SYM, 1, SPEC))
    assert res.success and res.filled_qty == 1 and not db.crypto_intents()
    assert [p["quantity"] for p in posts] == ["1", "0.3"]
    assert posts[0]["newClientOrderId"] != posts[1]["newClientOrderId"]


@pytest.mark.parametrize("status,qty,net,ok", [("EXPIRED", 0, (0, 0), False), ("FILLED", 1, None, False),
                                              ("FILLED", 1, (-1, 100), False), ("FILLED", 0.5, (0, 0), False),
                                              ("FILLED", 1, (0, 0), True)])
def test_emergency_proof(adapter, status, qty, net, ok):
    adapter._signed_request = Mock(return_value=result(status, qty))
    adapter._get_symbol_signed_pos_qty_and_entry = Mock(return_value=net)
    assert adapter._emergency_market_flatten(SYM, 1, SPEC)[0] is ok


@pytest.mark.parametrize("net", [None, (0.01, 100), (-1, 100)])
def test_no_cancel_without_signed_zero(adapter, net):
    adapter._signed_request = Mock(return_value=result())
    adapter._get_symbol_signed_pos_qty_and_entry = Mock(return_value=net)
    adapter.cancel_flat_orders = Mock()
    assert not adapter.close_position_protective(SYM, 1, SPEC).success
    adapter.cancel_flat_orders.assert_not_called()


@pytest.mark.parametrize("bad", [dict(side="BUY"), dict(origQty=0.9), dict(stopPrice=89), dict(reduceOnly="false"),
                                  dict(status="CANCELED"), dict(type="LIMIT"), dict(executedQty=0.1)])
def test_protection_requires_every_field(bad):
    assert matches_protection(SL, SYM, "SELL", "STOP_MARKET", 1, 90)
    assert not matches_protection(dict(SL, **bad), SYM, "SELL", "STOP_MARKET", 1, 90)


class Broker:
    permissions_verified = True

    def __init__(self):
        self.positions = {}
        self.orders = []
        self.acc = AccountSnapshot(10000, 9000, 0, 0, 0)
        self.get_account_snapshot = Mock(side_effect=lambda: self.acc)
        self.get_capital_flows = Mock(return_value=[])
        self.get_funding_income = Mock(return_value=[])
        self.ensure_account_settings = Mock()
        self.open_position_with_protection = Mock(return_value=ExecutionResult(False, SYM, "OPEN_UNKNOWN_BLIND"))
        self.replace_stop_loss_atomic = Mock(return_value=ExecutionResult(True, SYM, "TRAIL_UPDATE", sl_order_id="new"))
        self.place_take_profit_order = Mock(return_value="tp")
        self.close_position_protective = Mock()

    def get_book_ticker(self, sym):
        return 100, 100

    def get_contract_specs(self, syms):
        return {s: SPEC for s in syms}

    def get_exchange_positions(self):
        return dict(self.positions)

    def get_open_orders(self):
        return list(self.orders)

    def get_24h_quote_volumes(self):
        return {s: 1e9 for s in (SYM, "ETHUSDT")}


@pytest.fixture
def broker():
    return Broker()


def test_direction_mismatch_and_orphan_repair_once(db, broker):
    db.open_new_position(position())
    broker.positions = {SYM: dict(qty=-1, entryPrice=100), "ETHUSDT": dict(qty=2, entryPrice=100)}
    broker.orders = [SL]
    report = engine(db, broker).run_watchdog()
    assert SYM in report["mismatches"] and db.is_paused()
    assert db.get_open_positions()[SYM].direction == -1
    assert broker.replace_stop_loss_atomic.call_count == 2
    assert broker.replace_stop_loss_atomic.call_args_list[0].kwargs["direction"] == -1


def test_v6_limit_cannot_replace_tp(db, broker):
    pos = position()
    pos.engine, pos.tp_price = "V6", 115
    db.open_new_position(pos)
    broker.orders = [SL, dict(SL, type="LIMIT", price="115")]
    broker.positions = {SYM: dict(qty=1, entryPrice=100)}
    engine(db, broker).run_watchdog()
    broker.replace_stop_loss_atomic.assert_not_called()
    broker.place_take_profit_order.assert_called_once()
    assert db.is_paused()


def test_rescue_breach_settles(db, broker):
    broker.positions = {SYM: dict(qty=1, entryPrice=100)}

    def close(*a, **kw):
        broker.positions.clear()
        return ExecutionResult(True, SYM, "TRAIL_BREACHED_CLOSE", filled_qty=1, avg_price=96, order_status="FILLED")

    broker.replace_stop_loss_atomic.side_effect = close
    report = engine(db, broker).run_watchdog()
    assert report["closed"] == [SYM] and not db.get_open_positions()
    assert len(db.get_recent_trades()) == 1


def cycle(eng):
    eng.fetch_closed_4h_bars = Mock(return_value={})
    candidates = [SignalCandidate("2026-12-01", s, s, "crypto", "DC", 100, 90, 5, 5, 0.2)
                  for s in (SYM, "ETHUSDT")]
    eng.strategy.evaluate_4h_close = Mock(return_value=CryptoEvalResult(
        1700000000000, "2026-12-01", False, new_candidates=candidates
    ))
    return eng.run_4h_cycle()


@pytest.mark.parametrize("failure", ["flow", "permission", "watchdog", "margin", "pause", "unknown", "naked"])
@pytest.mark.parametrize("mode", ["live", "semi_auto"])
def test_entry_guards(db, broker, failure, mode):
    eng = engine(db, broker, mode)
    if failure == "flow":
        broker.get_capital_flows.side_effect = TimeoutError
    elif failure == "permission":
        broker.permissions_verified = False
    elif failure == "watchdog":
        broker.get_open_orders = Mock(side_effect=TimeoutError)
    elif failure == "margin":
        broker.acc.available_balance = 1
    elif failure == "pause":
        broker.ensure_account_settings.side_effect = lambda *a: db.set_paused(True)
    elif failure == "naked":
        broker.open_position_with_protection.return_value = ExecutionResult(
            False, SYM, "OPEN_NAKED_EMERGENCY_FAILED", filled_qty=1, avg_price=100
        )
    if mode == "live":
        assert not cycle(eng)["opened"]
    else:
        eng._execute_approved_crypto_signal(dict(id=1, symbol=SYM, engine="DC", initial_sl=90, atr14=5))
    assert broker.open_position_with_protection.call_count == int(failure in ("unknown", "naked"))
    if failure in ("unknown", "naked"):
        assert db.is_paused()
    assert broker.get_account_snapshot.call_count == int(failure != "watchdog")


def test_first_degradation_not_epoch(db, broker):
    eng = engine(db, broker)
    broker.get_capital_flows.side_effect = TimeoutError
    eng.run_watchdog()
    assert db.get_state("nav_initialized") != "1" and not db.get_recent_equity_snapshots()
    broker.get_capital_flows.side_effect = None
    broker.acc.total_margin_balance = 5000
    eng.run_watchdog()
    assert db.get_state("nav_initialized") == "1"
    assert float(db.get_state("nav_peak")) == 1
    assert len(db.get_recent_equity_snapshots()) == 1
    assert broker.get_account_snapshot.call_count == 2


@pytest.mark.parametrize("failure", ["timeout", "degraded", "commit", "ok"])
def test_resume_validation_and_atomicity(db, broker, failure, monkeypatch):
    eng = engine(db, broker)
    db.set_states_atomic({"paused": "1", "breaker_latched": "1"})
    command(eng, "/resume")
    token = json.loads(db.get_state("pending_resume_json"))["token"]
    if failure == "timeout":
        broker.get_account_snapshot.side_effect = TimeoutError
    if failure == "degraded":
        broker.get_capital_flows.side_effect = TimeoutError
    save = db.save_nav_state_atomic

    def record(**kwargs):
        if "paused" in (kwargs.get("extra_state") or {}):
            assert db.is_paused() and db.get_state("breaker_latched") == "1"
            if failure == "commit":
                raise RuntimeError("写入失败")
        return save(**kwargs)

    monkeypatch.setattr(db, "save_nav_state_atomic", record)
    reply = eng.handle_telegram_update({"callback_query": {"id": "x", "data": "RESUME_CONFIRM:" + token}})
    assert (reply == "RESUMED") == (failure == "ok")
    assert db.is_paused() == (failure != "ok")
    assert db.get_state("breaker_latched") == ("0" if failure == "ok" else "1")
    assert db.get_state("resume_probation_active", "0") == ("1" if failure == "ok" else "0")


def test_status_readonly_and_degraded_probation(db, broker):
    eng = engine(db, broker)
    db.set_states_atomic({"resume_probation_active": "1", "resume_probation_anchor_nav": "0.6"})
    assert command(eng, "/status") == "STATUS"
    assert db.get_state("resume_probation_active") == "1"
    broker.get_capital_flows.side_effect = TimeoutError
    nav = eng._sync_nav_status()
    eng._resolve_risk_throttle(nav)
    nav.nav = 0.4
    assert not eng._check_probation_relatch(nav)
    assert not db.is_paused() and db.get_state("resume_probation_active") == "1"


@pytest.mark.parametrize("method", ["get_exchange_positions", "get_open_orders"])
def test_flatten_unknown_pauses_before_read(db, broker, method):
    def fail():
        assert db.is_paused()
        raise TimeoutError

    setattr(broker, method, fail)
    eng = engine(db, broker)
    assert command(eng, "/flatten") == "FLATTEN_UNKNOWN"
    assert eng.flatten_all_positions()["failed"] and db.is_paused()


@pytest.mark.parametrize("kind", ["standard", "algo", "intent"])
def test_prompt_counts_orders_and_pending(db, broker, kind):
    if kind == "intent":
        db.begin_crypto_intent(dict(clientOrderId="x", symbol=SYM, reduceOnly=True))
        broker.query_intent = Mock(return_value=None)
    else:
        broker.orders = [dict(SL, isAlgo=kind == "algo")]
    eng = engine(db, broker)
    assert command(eng, "/flatten") == "FLATTEN_PROMPTED"
    assert db.is_paused()
    if kind == "intent":
        assert eng.flatten_all_positions()["failed"]
        broker.close_position_protective.assert_not_called()


@pytest.mark.parametrize("left", [0, 0.5, -1])
def test_exchange_only_flatten_rechecks_actual(db, broker, left):
    broker.positions = {SYM: dict(qty=1, entryPrice=100)}

    def close(*a, **kw):
        broker.positions = {SYM: dict(qty=left, entryPrice=100)} if left else {}
        return ExecutionResult(True, SYM, "CLOSE", filled_qty=0.5 if left == 0.5 else 1,
                               avg_price=99, is_partial=left == 0.5, order_status="FILLED")

    broker.close_position_protective.side_effect = close
    report = engine(db, broker).flatten_all_positions()
    assert bool(report["closed"]) == (left == 0)
    assert bool(report["failed"]) == (left != 0)
    if left:
        pos = db.get_open_positions()[SYM]
        assert pos.qty * pos.direction == left
        broker.replace_stop_loss_atomic.assert_called_once()


def test_algo_cancel_must_prove_terminal(adapter):
    n_polls = len(adapter._cancel_poll_delays)
    adapter._signed_request = Mock(side_effect=[{"code": 200}] + [{"algoId": "12", "symbol": SYM, "algoStatus": "NEW"}] * n_polls)
    with pytest.raises(RuntimeError, match="撤单终态未知"):
        adapter.cancel_verified(dict(SL, orderId="ALGO:12", isAlgo=True))
    assert adapter._signed_request.call_count == 1 + n_polls


def test_approval_with_verified_inspection_and_fresh_snapshot(db, broker):
    eng = engine(db, broker, "semi_auto")
    broker.open_position_with_protection.return_value = ExecutionResult(
        True, SYM, "OPEN", filled_qty=1, avg_price=100, sl_order_id="SL", order_status="FILLED"
    )
    sig = SignalCandidate("2026-12-01", SYM, SYM, "crypto", "DC", 100, 90, 5, 5, 0.2)
    db.save_pending_signals([sig], "2026-12-01", approval_status="PENDING_APPROVAL")
    row = db.get_pending_signals("2026-12-01")[0]
    reply = eng.handle_telegram_update({"callback_query": {"id": "x", "data": f"APPROVE:{row['id']}"}})
    assert reply == "APPROVED" and db.get_open_positions()[SYM].qty == 1
    broker.get_account_snapshot.assert_called_once()


def test_verified_close_orders_only_after_zero(adapter):
    calls = []
    orders = [SL, dict(SL, orderId="ALGO:2", isAlgo=True)]

    def send(method, path, params=None):
        calls.append((method, path))
        if method == "POST":
            return result()
        if path.endswith("positionRisk"):
            return [dict(RISK, positionAmt="0", entryPrice="0")]
        if method == "DELETE" and path.endswith("algoOrder"):
            orders.clear()
            return {"code": 200}
        if method == "GET":
            return {"algoId": "2", "algoStatus": "CANCELED"}
        return {"orderId": "SL", "status": "CANCELED"}

    adapter._signed_request = send
    adapter.get_open_orders = lambda sym: list(orders)
    assert adapter.close_position_protective(SYM, 1, SPEC).success
    assert calls.index(("GET", "/fapi/v2/positionRisk")) < calls.index(("DELETE", "/fapi/v1/order"))
    assert calls[-1] == ("GET", "/fapi/v1/algoOrder")


def test_emergency_only_after_verified_fill(db, adapter):
    adapter._signed_request = Mock(side_effect=[
        result(), result(), [dict(RISK, positionAmt="0", entryPrice="0")]
    ])
    adapter._place_stop_loss_with_retry.side_effect = RuntimeError("拒单")
    res = adapter.open_position_with_protection(SYM, "DC", 1, 90, SPEC)
    assert res.emergency_flattened and not db.crypto_intents()
    market = adapter._signed_request.call_args_list[1].args[2]
    assert market["type"] == "MARKET" and market["side"] == "SELL" and market["reduceOnly"] == "true"


def test_stop_timeout_requires_same_cid_and_valid_protection(adapter):
    del adapter._place_stop_loss_with_retry
    posts = []

    def send(method, path, params):
        if method == "POST":
            posts.append(params)
            raise TimeoutError
        return [dict(SL, algoId="2", clientAlgoId=posts[0]["clientAlgoId"])]

    adapter._signed_request = send
    assert adapter._place_stop_loss_with_retry(SYM, 1, 90, SPEC, "CONTRACT_PRICE", True) == "ALGO:2"
    assert len(posts) == 1


def test_halt_between_entry_legs_keeps_first_fill_protected(db, adapter):
    def send(*args):
        db.set_paused(True)
        return result("EXPIRED", 0.3)

    adapter._signed_request = Mock(side_effect=send)
    res = adapter.open_position_with_protection(SYM, "DC", 1, 90, SPEC)
    assert res.filled_qty == 0.3 and res.sl_order_id == "SL"
    adapter._signed_request.assert_called_once()


def test_unknown_ack_no_duplicate_stop_in_same_cycle(db, broker):
    def late_fill(**kwargs):
        broker.positions = {SYM: dict(qty=1, entryPrice=100)}
        return ExecutionResult(False, SYM, "OPEN_UNKNOWN_BLIND", filled_qty=1, avg_price=100,
                               order_status="UNKNOWN", sl_order_id="already_sent")

    broker.open_position_with_protection.side_effect = late_fill
    cycle(engine(db, broker))
    assert db.is_paused() and db.get_open_positions()[SYM].qty == 1
    broker.replace_stop_loss_atomic.assert_not_called()


def test_untrusted_net_after_final_read_never_reports_success(db, broker):
    broker.positions = {SYM: dict(qty=1, entryPrice=100)}

    def close(*args, **kwargs):
        broker.get_exchange_positions = Mock(side_effect=[{}, TimeoutError()])
        return ExecutionResult(True, SYM, "CLOSE", filled_qty=1, avg_price=100, order_status="FILLED")

    broker.close_position_protective.side_effect = close
    report = engine(db, broker).flatten_all_positions()
    assert not report["closed"] and report["failed"] and db.is_paused()


def test_watchdog_after_restart_adopts_late_fill(db, broker):
    db.begin_crypto_intent(dict(symbol=SYM, clientOrderId="late", side="BUY", quantity=1, initial_sl=91,
                                reduceOnly=False, kind="ENT"))
    broker.query_intent = Mock(return_value=result())
    broker.positions = {SYM: dict(qty=1, entryPrice=100)}
    restarted = StateDB(db.db_path)
    engine(restarted, broker).run_watchdog()
    assert not restarted.crypto_intents() and restarted.is_paused()
    assert restarted.get_open_positions()[SYM].cur_sl == 91
    broker.open_position_with_protection.assert_not_called()
    broker.replace_stop_loss_atomic.assert_called_once()


def test_unknown_terminal_with_partial_ack_never_clears_intent(db, adapter):
    adapter._signed_request = Mock(return_value={"executedQty": "1", "avgPrice": "100"})
    adapter._get_symbol_signed_pos_qty_and_entry = Mock(return_value=(0, 0))
    assert not adapter._emergency_market_flatten(SYM, 1, SPEC)[0]
    assert db.crypto_intents() and db.is_paused()


def test_transient_new_ioc_order_polls_to_filled_without_false_halt(db, adapter):
    assert len(BinanceFuturesAdapter._intent_poll_delays) >= 3
    posts = []

    def send(method, path, p):
        posts.append(p)
        return {"status": "NEW", "executedQty": "0", "avgPrice": "0",
                "clientOrderId": p["newClientOrderId"], "symbol": p["symbol"], "side": p["side"]}

    adapter._signed_request = send
    adapter._query_order_by_cid_status = Mock(side_effect=[
        ("FOUND", {"status": "NEW", "executedQty": "0", "avgPrice": "0", "symbol": SYM}),
        ("FOUND", {"status": "FILLED", "executedQty": "1", "avgPrice": "100", "orderId": "43383770976", "symbol": SYM}),
    ])
    res = adapter.open_position_with_protection(SYM, "DC", 1, 90, SPEC)
    assert res.success is True
    assert res.filled_qty == 1.0
    assert res.avg_price == 100.0
    assert res.sl_order_id == "SL"
    assert not db.is_paused()
    assert not db.crypto_intents()
    assert len(posts) == 1
    assert adapter._query_order_by_cid_status.call_count == 2


def test_algo_cancel_polls_past_transient_new_lag(adapter, monkeypatch):
    sleeps = []
    monkeypatch.setattr("bot.exchange.binance_futures.time.sleep", sleeps.append)
    assert len(BinanceFuturesAdapter._cancel_poll_delays) >= 3
    adapter._signed_request = Mock(side_effect=[
        {"algoId": 12, "clientAlgoId": "tp1", "code": "200", "msg": "success"},
        {"algoId": 12, "symbol": SYM, "algoStatus": "NEW"},
        {"algoId": 12, "symbol": SYM, "algoStatus": "CANCELED"},
    ])
    adapter.cancel_verified(dict(SL, orderId="ALGO:12", isAlgo=True))
    assert adapter._signed_request.call_count == 3
    assert len(sleeps) == 2


def test_algo_cancel_accepts_cancelled_double_l_spelling(adapter):
    adapter._signed_request = Mock(side_effect=[
        {"algoId": 12, "code": "200", "msg": "success"},
        {"algoId": 12, "symbol": SYM, "algoStatus": "CANCELLED"},
    ])
    adapter.cancel_verified(dict(SL, orderId="ALGO:12", isAlgo=True))
    assert adapter._signed_request.call_count == 2


def test_algo_cancel_purged_2013_passes_only_when_delete_confirmed_and_absent(adapter):
    # 超过3天的已撤条件单 GET 返 -2013，DELETE 已返 200 且实时挂单表无此单 -> 放行
    adapter._signed_request = Mock(side_effect=[
        {"algoId": 12, "code": "200", "msg": "success"},
        BinanceAPIError(-2013, "Order does not exist", http_status=400),
    ])
    adapter.get_open_orders = Mock(return_value=[])
    adapter.cancel_verified(dict(SL, orderId="ALGO:12", isAlgo=True))
    adapter.get_open_orders.assert_called_once_with(SYM)

    # 若实时挂单表里仍有此单（即使入参不带 ALGO: 前缀）-> 绝不误放行
    n_polls = len(adapter._cancel_poll_delays)
    adapter._signed_request = Mock(side_effect=[
        {"algoId": 12, "code": "200", "msg": "success"},
    ] + [BinanceAPIError(-2013, "Order does not exist", http_status=400)] * n_polls)
    adapter.get_open_orders = Mock(return_value=[dict(SL, orderId="ALGO:12", isAlgo=True)])
    with pytest.raises(RuntimeError, match="撤单终态未知"):
        adapter.cancel_verified(dict(SL, orderId="12", isAlgo=True))

    # 若 DELETE 超时未知（未确认），即便 GET 返 -2013 且 open_orders 为空也绝不放行
    adapter._signed_request = Mock(side_effect=[
        TimeoutError("delete timeout"),
    ] + [BinanceAPIError(-2013, "Order does not exist", http_status=400)] * n_polls)
    adapter.get_open_orders = Mock(return_value=[])
    with pytest.raises(RuntimeError, match="撤单终态未知"):
        adapter.cancel_verified(dict(SL, orderId="ALGO:12", isAlgo=True))
    adapter.get_open_orders.assert_not_called()


def test_watchdog_staggered_stopouts_do_not_false_pause_and_real_failures_still_pause(db, broker, monkeypatch):
    """复现 2026-12-25 实盘场景：3 个 V6 仓位错峰正常止损防抖不误触发 /pause，真实持续失败 3 次仍准确 /pause。"""
    now = [1_700_000_000.0]
    monkeypatch.setattr(cr.time, "time", lambda: now[0])

    for sym, qty, px in (("BTCUSDT", 0.024, 48312.0), ("ETHUSDT", 0.689, 1531.9), ("BNBUSDT", 3.16, 457.6)):
        db.open_new_position(PositionRecord(
            sym, sym, "V6", qty, px, px * 1.04, px * 1.04, px * 0.95, px,
            f"ALGO:{sym}_SL", f"ALGO:{sym}_TP", "2026-12-24", direction=-1,
        ))

    eng = cr.CryptoBotEngine(
        config("live"), "BTCUSDT", {"BTCUSDT": "比特币", "ETHUSDT": "以太坊", "BNBUSDT": "币安币"},
        "live", db, broker, Mock(),
    )
    broker.get_open_orders = Mock(return_value=[])
    broker.cancel_all_orders = Mock()
    broker.get_contract_specs = Mock(return_value={
        s: ContractSpec(s, "TRADING", "PERPETUAL", 0.001, 0.01, 0.01, 5)
        for s in ("BTCUSDT", "ETHUSDT", "BNBUSDT")
    })
    eng._protect = Mock(return_value=False)
    eng._query_recent_exit_fill = Mock(return_value={"avg_price": 50450.0, "fee_usdt": 1.0})

    # Tick 1 (17:59): BTCUSDT 刚止损 -> 进入首轮防抖，不应算对账异常
    broker.positions = {
        "ETHUSDT": dict(qty=-0.689, entryPrice=1531.9),
        "BNBUSDT": dict(qty=-3.16, entryPrice=457.6),
    }
    r1 = eng.run_watchdog()
    assert r1["mismatches"] == [] and eng._recon_mismatch_streak == 0 and not db.is_paused()

    # Tick 2 (18:14): BTCUSDT 核销归零；同时 ETHUSDT 刚止损进入首轮防抖
    now[0] += 900.0
    broker.positions = {"BNBUSDT": dict(qty=-3.16, entryPrice=457.6)}
    r2 = eng.run_watchdog()
    assert "BTCUSDT" in r2["closed"] and r2["mismatches"] == [] and eng._recon_mismatch_streak == 0 and not db.is_paused()

    # Tick 3 (18:29): ETHUSDT 核销归零；同时 BNBUSDT 刚止损进入首轮防抖
    now[0] += 900.0
    broker.positions = {}
    r3 = eng.run_watchdog()
    assert "ETHUSDT" in r3["closed"] and r3["mismatches"] == [] and eng._recon_mismatch_streak == 0 and not db.is_paused()

    # Tick 4 (18:44): BNBUSDT 核销归零，全过程 0 误暂停
    now[0] += 900.0
    r4 = eng.run_watchdog()
    assert "BNBUSDT" in r4["closed"] and not db.get_open_positions() and not db.is_paused()

    # 反向验证：真实持续清理失败（cancel_all_orders 一直抛错）满 3 次仍准确自动 /pause
    db.open_new_position(PositionRecord(
        "SOLUSDT", "SOL", "V6", 1.0, 100.0, 105.0, 105.0, 95.0, 100.0,
        "ALGO:SOL_SL", "ALGO:SOL_TP", "2026-12-25", direction=-1,
    ))
    broker.cancel_all_orders = Mock(side_effect=RuntimeError("撤单持续失败"))
    now[0] += 900.0
    eng.run_watchdog()  # Tick 1: 正常首轮防抖
    assert not db.is_paused() and eng._recon_mismatch_streak == 0
    for expected_streak in (1, 2, 3):
        now[0] += 900.0
        eng.run_watchdog()
        assert eng._recon_mismatch_streak == expected_streak
        assert db.is_paused() is (expected_streak >= 3)


def test_watchdog_prunes_stale_missing_pos_ticks_when_closed_externally(db, broker):
    eng = engine(db, broker, "live")
    eng._missing_pos_ticks[SYM] = 2
    eng._missing_pos_first_ts[SYM] = 1.0
    broker.positions = {}
    broker.get_open_orders = Mock(return_value=[])
    r = eng.run_watchdog()
    assert SYM not in eng._missing_pos_ticks
    assert r["mismatches"] == [] and not db.is_paused()

