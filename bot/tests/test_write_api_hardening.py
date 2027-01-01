"""双线写接口离线契约回归。HTTP 用例仅替换传输层，账本使用临时 SQLite。"""

import json
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from bot import crypto_runner, runner
from bot.core.models import (
    AccountSnapshot, ContractSpec, ExecutionResult, MacroState, PositionRecord,
    PostCloseEvaluation, TrailingUpdatePlan,
)
from bot.core.strategy_crypto_v7 import CryptoEvalResult
from bot.exchange import binance_equity_spot as equity
from bot.exchange.binance_futures import BinanceAPIError, BinanceFuturesAdapter, matches_protection
from bot.storage.state_db import StateDB

BTC, STOCK, CORE = "BTCUSDT", "NVDAUSDT", "QQQUSDT"
DAY = "2026-12-15"
FUT = ContractSpec(BTC, "TRADING", "PERPETUAL", 0.01, 0.01, 0.01, 5)


def spec(symbol=STOCK, **kwargs):
    return ContractSpec(symbol, "TRADING", "US_EQUITY_SPOT", 0.01, 0.001, 0.001, 5, **kwargs)


def position(sym=STOCK, engine="A", qty=10):
    return PositionRecord(sym, sym, engine, qty, 110, 105, 105, None, 110, "SL", "", DAY)


def response(status, body):
    resp = requests.Response()
    resp.status_code = status
    resp._content = (body if isinstance(body, str) else json.dumps(body)).encode()
    return resp


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("回归测试禁止外部请求")

    monkeypatch.setattr(requests.Session, "request", fail)
    monkeypatch.setattr(equity.time, "sleep", lambda _: None)
    monkeypatch.setattr(equity, "is_nyse_rth_now", lambda: True)


@pytest.fixture
def db(tmp_path):
    return StateDB(tmp_path / "orders.db")


@pytest.fixture
def futures(db):
    ad = BinanceFuturesAdapter("test", "test")
    ad.intent_db = db
    ad.permissions_verified = True
    ad.get_book_ticker = Mock(return_value=(100, 100))
    ad._intent_poll_delays = (0, 0)
    ad._ack_poll_delays = (0, 0, 0)
    return ad


def leg(status, qty):
    return dict(status=status, executedQty=str(qty), avgPrice="100", orderId="one")


@pytest.mark.parametrize("code", [-2019, -2022, -4164])
def test_http_reject_needs_one_not_found(futures, db, code):
    send = futures.session.request = Mock(side_effect=[
        response(400, dict(code=code, msg="拒单")), response(400, dict(code=-2013)),
    ])
    cid, row = futures._execute_leg("ENT", BTC, "BUY", "1", "100")
    assert row == dict(status="REJECTED", executedQty="0", avgPrice="0", clientOrderId=cid,
                       symbol=BTC, side="BUY", rejectCode=code, rejectMsg="拒单")
    assert [c.args[0] for c in send.call_args_list] == ["POST", "GET"]
    assert parse_qs(urlsplit(send.call_args.args[1]).query)["origClientOrderId"] == [cid]
    assert not db.crypto_intents() and not db.is_paused()


@pytest.mark.parametrize("failure", [
    response(502, "<html>bad gateway</html>"), response(502, dict(code=-1021)),
    TimeoutError(), response(400, dict(code=-1007)), response(429, "busy"), response(418, "busy"),
])
def test_http_ambiguous_write_never_replayed(futures, db, failure):
    send = futures.session.request = Mock(side_effect=[failure] + [response(400, dict(code=-2013))] * 3)
    cid, row = futures._execute_leg("ENT", BTC, "BUY", "1", "100")
    assert row is None and cid in db.crypto_intents() and db.is_paused()
    assert [c.args[0] for c in send.call_args_list] == ["POST", "GET", "GET"]


@pytest.mark.parametrize("lookup", ["FOUND", "UNKNOWN"])
def test_reject_contradicted_by_lookup_follows_original_intent(futures, db, lookup):
    futures._signed_request = Mock(side_effect=BinanceAPIError(-2019, "拒单", 400))
    futures._query_order_by_cid_status = Mock(side_effect=[
        (lookup, {"status": "NEW"}), ("FOUND", leg("FILLED", 1)),
    ])
    _, row = futures._execute_leg("ENT", BTC, "BUY", "1")
    assert row["status"] == "FILLED" and not db.crypto_intents() and not db.is_paused()


def test_http_json_503_read_budget(futures):
    futures.session.request = Mock(return_value=response(503, dict(code=-1001)))
    with pytest.raises(BinanceAPIError) as err:
        futures._signed_request("GET", "/fapi/v2/positionRisk")
    assert futures.session.request.call_count == 3 and err.value.http_status == 503


@pytest.mark.parametrize("status", [418, 429, 502])
def test_http_resync_reuses_timeout_and_error_handling(futures, status):
    futures.sync_server_time = Mock()
    futures.session.request = Mock(side_effect=[response(400, dict(code=-1021)), response(status, "html")])
    with pytest.raises(BinanceAPIError) as err:
        futures._signed_request("GET", "/fapi/v2/positionRisk", timeout_override=0.3, max_attempts_override=1)
    assert err.value.http_status == status
    assert [c.kwargs["timeout"] for c in futures.session.request.call_args_list] == [0.3, 0.3]


@pytest.mark.parametrize("first", [0.0, 0.6, 0.99])
def test_rejection_or_small_remainder_protects_only_fills(futures, db, first):
    replies = [response(200, leg("EXPIRED", first))] if first else []
    replies += [response(400, dict(code=-4164, msg="最小金额")), response(400, dict(code=-2013))]
    futures.session.request = Mock(side_effect=replies)
    futures._place_stop_loss_with_retry = Mock(return_value="SL")
    futures.place_take_profit_order = Mock(return_value="TP")
    res = futures.open_position_with_protection(BTC, "V6", 1, 90, FUT)
    assert res.success == bool(first) and res.filled_qty == first and res.action == "OPEN"
    assert not db.crypto_intents() and not db.is_paused()
    if first:
        assert futures._place_stop_loss_with_retry.call_args.args[1] == first
        assert futures.place_take_profit_order.call_args.kwargs["qty"] == first
    if first == 0.99:
        assert futures.session.request.call_count == 1
    else:
        assert "-4164" in res.message and res.order_status == "REJECTED"


@pytest.mark.parametrize("remaining", [0, 0.2, 0.3])
def test_close_rechecks_before_market_leg(futures, db, remaining):
    futures._signed_request = Mock(side_effect=[leg("EXPIRED", 0.7), leg("FILLED", remaining)])
    futures._get_symbol_signed_pos_qty_and_entry = Mock(side_effect=[(remaining, 100), (0, 0)])
    futures.cancel_flat_orders = Mock()
    res = futures.close_position_protective(BTC, 1, FUT)
    assert res.success and res.filled_qty == pytest.approx(0.7 + remaining) and not db.is_paused()
    assert futures._signed_request.call_count == 1 + bool(remaining)
    if remaining:
        assert futures._signed_request.call_args.args[2]["quantity"] == str(remaining)
    futures.cancel_flat_orders.assert_called_once_with(BTC)


def test_reduce_only_reject_when_already_flat(futures, db):
    futures.session.request = Mock(side_effect=[
        response(400, dict(code=-2022)), response(400, dict(code=-2013)),
        response(200, [dict(symbol=BTC, positionAmt="0", entryPrice="0")]),
    ])
    futures.cancel_flat_orders = Mock()
    res = futures.close_position_protective(BTC, 1, FUT)
    assert res.success and res.filled_qty == 0 and not db.is_paused() and not db.crypto_intents()
    futures.cancel_flat_orders.assert_called_once_with(BTC)


def protection(kind="STOP_MARKET", qty="1", price="90", oid="ALGO:1"):
    return dict(symbol=BTC, side="SELL", type=kind, reduceOnly=True, status="NEW",
                algoStatus=None, origQty="", quantity=qty, executedQty=None, triggerPrice=price, orderId=oid)


@pytest.mark.parametrize("tp", [True, False])
def test_ack_index_delay_and_rounded_quantity(futures, tp):
    kind = "TAKE_PROFIT_MARKET" if tp else "STOP_MARKET"
    row = protection(kind, "0.29")
    assert matches_protection(row, BTC, "SELL", kind, 0.29, 90)
    futures._signed_request = Mock(return_value={"algoId": 1})
    futures.get_open_orders = Mock(side_effect=[[], [], [row]])
    oid = (futures.place_take_profit_order(BTC, "V6", 0.299, 90, FUT) if tp else
           futures._place_stop_loss_with_retry(BTC, 0.299, 90, FUT, "MARK_PRICE", True))
    assert oid == "ALGO:1" and futures.get_open_orders.call_count == 3
    assert futures._signed_request.call_args.args[2]["quantity"] == "0.29"


@pytest.mark.parametrize("found", [True, False])
def test_tp_retry_same_cid_and_dedup(futures, found):
    cids = []

    def send(method, path, params):
        order = dict(protection("TAKE_PROFIT_MARKET"), algoId="1", clientAlgoId=cids[0] if cids else "")
        if method == "GET":
            assert path.endswith("openAlgoOrders")
            return [order] if found else []
        cids.append(params["clientAlgoId"])
        if len(cids) == 1:
            raise TimeoutError
        return order

    futures._signed_request = send
    assert futures.place_take_profit_order(BTC, "V6", 1, 90, FUT) == "ALGO:1"
    assert len(set(cids)) == 1 and len(cids) == (1 if found else 2)


@pytest.mark.parametrize("net", [0, 0.7, -1])
def test_mark_price_and_2021_recheck_direction(futures, net):
    futures._public_get = Mock(return_value={"markPrice": "100"})
    futures.get_last_price = Mock(return_value=80)
    futures._signed_request = Mock(side_effect=BinanceAPIError(-2021, "触发", 400))
    futures._get_symbol_signed_pos_qty_and_entry = Mock(return_value=(net, 100))
    futures.close_position_protective = Mock(return_value=ExecutionResult(True, BTC, "CLOSE"))
    if net < 0:
        with pytest.raises(BinanceAPIError):
            futures.replace_stop_loss_atomic(BTC, 1, "", 90, FUT, "MARK_PRICE")
    else:
        res = futures.replace_stop_loss_atomic(BTC, 1, "", 90, FUT, "MARK_PRICE")
        assert res.action == ("TRAIL_BREACHED_CLOSE" if net else "TRAIL_ALREADY_FLAT")
    futures._public_get.assert_called_once_with("/fapi/v1/premiumIndex", {"symbol": BTC})
    futures.get_last_price.assert_not_called()
    assert futures._signed_request.call_count == 1
    assert futures.close_position_protective.call_count == int(net > 0)


def crypto(db, futures):
    return crypto_runner.CryptoBotEngine({}, BTC, {BTC: BTC}, "live", db, futures, Mock())


@pytest.mark.parametrize("status,qty", [("EXPIRED", 0.7), ("REJECTED", 0.0)])
def test_settle_flat_waits_for_watchdog_aggregate(futures, db, status, qty):
    eng = crypto(db, futures)
    pos = position(BTC, "DC", 1)
    db.open_new_position(pos)
    futures._signed_request = Mock(return_value=leg(status, qty))
    futures._get_symbol_signed_pos_qty_and_entry = Mock(return_value=(0, 0))
    futures.get_exchange_positions = Mock(return_value={})
    futures.get_open_orders = Mock(return_value=[])
    res = futures.close_position_protective(BTC, pos.qty, FUT)
    assert res.success and not res.is_partial and res.order_status == status and res.filled_qty == qty
    assert eng._settle_close(pos, res, FUT, 100, "并发减仓") == (False, 0.0, 0.0)
    assert not db.is_paused() and db.get_open_positions()[BTC].qty == 1
    assert not db.get_recent_trades()
    with db._connect() as conn:
        assert conn.execute("SELECT count(*) FROM execution_fills").fetchone()[0] == 0

    futures.get_recent_exit_fill = Mock(return_value={"avg_price": 101, "filled_qty": 1})
    eng._record_equity_snapshot = Mock(return_value=SimpleNamespace(tripped=False, dd_pct=0.0))
    eng._check_probation_relatch = Mock()
    eng._trusted_nav = Mock(return_value=True)
    assert eng.run_watchdog(fast_verify_fills=True)["closed"] == [BTC]
    trade, = db.get_recent_trades()
    assert trade["qty"] == 1 and trade["exit_price"] == 101 and not db.is_paused()


@pytest.mark.parametrize("route", ["protect", "4h"])
def test_trail_already_flat_preserves_stop_and_pause_state(futures, db, route):
    eng = crypto(db, futures)
    pos = position(BTC, "DC", 1)
    db.open_new_position(pos)
    futures.get_last_price = Mock(return_value=115)
    futures._signed_request = Mock(side_effect=BinanceAPIError(-2021, "触发", 400))
    futures._get_symbol_signed_pos_qty_and_entry = Mock(return_value=(0, 0))
    futures.close_position_protective = Mock()
    if route == "protect":
        assert not eng._protect(pos, [], FUT, [])
        assert (pos.sl_order_id, pos.cur_sl) == ("SL", 105)
    else:
        eng._preflight = Mock(return_value=(None, ""))
        eng.fetch_closed_4h_bars = Mock(return_value={})
        futures.get_contract_specs = Mock(return_value={BTC: FUT})
        eng.strategy.evaluate_4h_close = Mock(return_value=CryptoEvalResult(
            1700000000000, DAY, False, trailing_updates=[TrailingUpdatePlan(BTC, BTC, 105, 107, 115, True, "SL")],
        ))
        assert eng.run_4h_cycle()["trailing_updates"] == []
    futures._get_symbol_signed_pos_qty_and_entry.assert_called_once_with(BTC)
    futures.close_position_protective.assert_not_called()
    saved = db.get_open_positions()[BTC]
    assert (saved.sl_order_id, saved.cur_sl) == ("SL", 105)
    assert not db.is_paused() and not db.get_recent_trades()


def test_protect_keeps_existing_pause_and_halts_on_unconfirmed_stop(futures, db):
    eng = crypto(db, futures)
    pos = position(BTC, "DC", 1)
    db.open_new_position(pos)
    futures.replace_stop_loss_atomic = Mock(side_effect=[
        ExecutionResult(True, BTC, "TRAIL_ALREADY_FLAT"), TimeoutError("移损未确认"),
    ])
    db.set_paused(True)
    assert not eng._protect(pos, [], FUT, []) and db.is_paused()
    db.set_paused(False)
    with pytest.raises(TimeoutError):
        eng._protect(pos, [], FUT, [])
    assert db.is_paused()


def test_v6_2021_settles_and_never_resends(futures, db):
    eng = crypto(db, futures)
    pos = position(BTC, "V6", 1)
    pos.cur_sl, pos.tp_price = 90, 120
    db.open_new_position(pos)
    futures._signed_request = Mock(side_effect=BinanceAPIError(-2021, "立即触发", 400))
    futures.get_exchange_positions = Mock(return_value={})
    futures.close_position_protective = Mock(return_value=ExecutionResult(
        True, BTC, "CLOSE", 1, 121, order_status="FILLED",
    ))
    assert eng._protect(pos, [protection()], FUT, [])
    assert not db.get_open_positions() and not db.is_paused()
    assert futures._signed_request.call_count == futures.close_position_protective.call_count == 1
    db.begin_crypto_intent(dict(clientOrderId="busy", symbol=BTC, side="SELL", quantity=1, reduceOnly=True))
    with pytest.raises(BinanceAPIError):
        eng._protect(pos, [protection()], FUT, [])
    assert futures.close_position_protective.call_count == 1


def test_watchdog_isolates_cleanup_preserves_ticks_and_breaker(futures, db):
    eng = crypto(db, futures)
    db.open_new_position(position(BTC, "DC", 1))
    db.open_new_position(position("ETHUSDT", "DC", 1))
    eng._missing_pos_ticks[BTC], eng._missing_pos_first_ts[BTC] = 1, 1
    futures.get_exchange_positions = Mock(return_value={"ETHUSDT": {"qty": 1, "entryPrice": 110}})
    futures.get_open_orders = Mock(return_value=[])
    futures.get_contract_specs = Mock(return_value={"ETHUSDT": FUT})
    futures.cancel_all_orders = Mock(side_effect=TimeoutError)
    eng._protect = Mock(return_value=False)
    eng._record_equity_snapshot = Mock(return_value=SimpleNamespace(tripped=True, dd_pct=0.41))
    eng._trusted_nav = Mock(return_value=True)
    eng._check_probation_relatch = Mock()
    report = eng.run_watchdog()
    assert report["protection_errors"] == [BTC] and eng._missing_pos_ticks[BTC] == 2
    assert eng._missing_pos_first_ts[BTC] == 1 and eng._protect.call_count == 1
    assert db.get_state("breaker_latched") == "1"


def test_cleanup_only_after_exact_ack_and_decimal_remainder(futures, db):
    eng = crypto(db, futures)
    pos = position(BTC, "DC", 0.3)
    pos.cur_sl = 90
    db.open_new_position(pos)
    eng._apply_close_fill_to_position(pos, ExecutionResult(True, BTC, "CLOSE", 0.1, 92, is_partial=True),
                                      FUT, DAY, 90, "部分成交")
    assert pos.qty == 0.2
    old = protection(qty="0.3", oid="ALGO:2")
    others = [dict(old, side="BUY"), dict(old, type="TAKE_PROFIT_MARKET"), dict(old, symbol="ETHUSDT")]
    futures.replace_stop_loss_atomic = Mock(return_value=ExecutionResult(True, BTC, "TRAIL_UPDATE", sl_order_id="ALGO:1"))
    futures.get_open_orders = Mock(return_value=[old, *others, protection(qty="0.2")])
    futures._cancel_stop_order = Mock(side_effect=TimeoutError)
    eng._protect(pos, [old], FUT, [])
    futures._cancel_stop_order.assert_called_once_with(BTC, "ALGO:2")


def test_emergency_best_effort_and_unbound_cancel(futures):
    futures._execute_leg = Mock(return_value=("x", leg("FILLED", 1)))
    futures._get_symbol_signed_pos_qty_and_entry = Mock(return_value=(0, 0))
    futures.cancel_flat_orders = Mock(side_effect=TimeoutError)
    assert futures._emergency_market_flatten(BTC, 1, FUT)[0]
    futures.intent_db, futures.use_algo_conditional = None, False
    futures._signed_request = Mock()
    futures.cancel_all_orders(BTC)
    assert [c.args[1] for c in futures._signed_request.call_args_list] == [
        "/fapi/v1/allOpenOrders", "/fapi/v1/algoOpenOrders",
    ]


@pytest.fixture
def spot():
    ad = equity.BinanceEquitySpotAdapter([], "test", "test")
    ad._register_dynamic_equity("NVDA", STOCK)
    ad.get_book_ticker = Mock(return_value=(100, 100))
    ad.get_open_orders = Mock(return_value=[])
    ad.get_exchange_positions = Mock(return_value={})
    ad.get_contract_specs = Mock(side_effect=lambda syms: {s: spec(s) for s in syms})
    ad._get_funding_symbol_balance = Mock(return_value=None)
    ad._get_funding_symbol_qty = Mock(return_value=None)
    return ad


@pytest.fixture
def eng(db, spot, monkeypatch):
    monkeypatch.setattr(runner, "is_us_settlement_blackout_now", lambda: False)
    engine = runner.SopBotEngine({"execution": {"venue": "equity_spot"}, "capital": {}},
                                 {}, [], "paper", db, spot, Mock(), Mock())
    engine._record_equity_snapshot = Mock()
    return engine


def test_http_status_f_clears_buy_reservation(eng, spot):
    def reject(method, url, **kwargs):
        assert method == "POST" and urlsplit(url).path.endswith("/order/place")
        cid = parse_qs(urlsplit(url).query)["clientOrderId"][0]
        assert cid in eng._get_pending_buy_orders()
        return response(200, dict(status="F"))

    spot.session.request = Mock(side_effect=reject)
    with pytest.raises(BinanceAPIError) as err:
        eng._buy_core_position(1010, DAY, "建仓", spec(CORE))
    assert err.value.http_status == 400 and not eng._get_pending_buy_orders()
    assert spot.session.request.call_count == 1


@pytest.mark.parametrize("path", ["/sapi/v1/asset/get-funding-asset", "/sapi/v3/asset/getUserAsset"])
def test_http_read_only_wallet_retry(spot, path):
    spot.session.request = Mock(side_effect=[TimeoutError(), response(503, "busy"), response(200, [])])
    assert spot._signed_request("POST", path) == []
    assert spot.session.request.call_count == 3


def test_http_502_order_sent_once_then_recovered_by_client_id(eng, spot, db):
    db.open_new_position(position())
    spot.session.request = Mock(return_value=response(502, "<html>bad gateway</html>"))
    eng.run_client_sl_guard(force_session_open=True)
    rec = eng._get_pending_sell_orders()[STOCK]
    assert spot.session.request.call_count == 1 and not rec["order_id"]
    assert rec["client_order_id"] == parse_qs(urlsplit(spot.session.request.call_args.args[1]).query)["clientOrderId"][0]
    spot.session.request = Mock(return_value=response(200, {"rows": [
        dict(orderId="s1", clientOrderId=rec["client_order_id"], status="FILLED", symbol="NVDA", side="SELL",
             filledQty="10", avgFilledPrice="98"),
    ]}))
    assert not eng._reconcile_pending_sell_orders() and not db.get_open_positions()
    assert spot.session.request.call_count == 1
    assert urlsplit(spot.session.request.call_args.args[1]).path.endswith("/order/history")


@pytest.mark.parametrize("err", [TimeoutError(), BinanceAPIError(-1007, "超时", 400),
                                 BinanceAPIError(-1001, "断连", 400), BinanceAPIError(-1006, "未知", 400)])
def test_unknown_second_sell_preserves_first_fill(spot, err):
    spot._place_equity_order = Mock(side_effect=["one", err])
    spot._poll_order_detail = Mock(return_value=("CANCELED", 4, 99))
    res = spot.close_position_protective(STOCK, 10, spec())
    assert res.action == "EQUITY_CLOSE_PENDING_UNKNOWN" and res.unresolved_qty == 6
    assert res.filled_qty == 4 and res.last_order_filled_qty == 0 and not res.order_id
    cids = [c.kwargs["client_order_id"] for c in spot._place_equity_order.call_args_list]
    assert cids[0] != cids[1] == res.client_order_id


@pytest.mark.parametrize("failure", ["quote", "reject", "minimum"])
def test_guard_preflight_and_definite_rejections_do_not_block(eng, spot, db, failure):
    db.open_new_position(position(qty=0.01 if failure == "minimum" else 10))
    if failure == "quote":
        spot.get_book_ticker.side_effect = [(100, 100), TimeoutError()]
    spot.session.request = Mock(return_value=response(400, dict(code=486419, msg="拒绝")))
    eng.run_client_sl_guard(force_session_open=True)
    assert not eng._get_pending_sell_orders() and db.get_open_positions()
    assert spot.session.request.call_count == int(failure == "reject")
    assert "未成交" in str(eng.notifier.send_message.call_args_list)


def test_buy_history_pages_offset_and_flatten_late_fill(eng, spot, db, monkeypatch):
    now = 1_800_000_000_000
    monkeypatch.setattr(equity.time, "time", lambda: now / 1000)
    spot._time_offset_ms = 3000
    created = now - 3_600_000
    eng._upsert_pending_buy_order(dict(symbol=STOCK, engine="A", client_order_id="late",
                                       created_ms=created, initial_sl=90))
    pages = []

    def history(method, path, params):
        assert method == "GET" and path.endswith("order/history")
        assert params["endTime"] == now + 63_000 and params["startTime"] <= created
        pages.append(params["page"])
        row = (dict(orderId="wrong", clientOrderId="other") if len(pages) == 1 else
               dict(orderId="buy", clientOrderId="late", side="BUY", symbol="NVDA", status="FILLED",
                    filledQty="3", avgFilledPrice="98"))
        return dict(rows=[row], size=1, total=2)

    spot._signed_request = history

    def close(sym, qty, *args):
        assert sym in eng._active_exit_syms and qty == db.get_open_positions()[sym].qty == 3
        assert not eng._get_pending_buy_orders()
        return ExecutionResult(True, sym, "CLOSE", qty, 99, order_id="close")

    spot.close_position_protective = Mock(side_effect=close)
    result = eng.flatten_all_positions()
    assert pages == [1, 2] and not result["failed"] and not db.get_open_positions()
    assert not eng._reconcile_pending_buy_orders()["resolved"]
    assert spot.close_position_protective.call_count == 1


def test_history_by_oid_uses_longer_window_and_wallet_freeze(spot):
    spot._signed_request = Mock(return_value=[dict(orderId="old")])
    assert spot._lookup_order_in_history("old") == dict(orderId="old")
    params = spot._signed_request.call_args.args[2]
    assert params["endTime"] - params["startTime"] >= 31 * 60_000
    del spot._get_funding_symbol_balance
    del spot._get_funding_symbol_qty
    spot._signed_request.return_value = [dict(asset="EQ_NVDA", stockTicker="NVDA", free="1", locked="2", freeze="3")]
    assert spot._get_funding_symbol_qty(STOCK) == 6


@pytest.mark.parametrize("suffix,side", [("USDT", "SELL"), ("USDC", "BUY")])
def test_history_matches_delisted_hyphenated_symbol(eng, spot, suffix, side):
    sym = "BRK-B" + suffix
    assert sym not in eng.uni_map
    rec = dict(client_order_id="brk", created_ms=123456)
    row = dict(symbol="BRK.B", side=side, orderId="42", clientOrderId="brk")
    spot._lookup_order_by_client_id_in_history = Mock(return_value=row)
    assert eng._find_submitted_order(sym, rec, side) == row
    spot._lookup_order_by_client_id_in_history.assert_called_once_with("brk", since_ms=123456)
    spot._lookup_order_by_client_id_in_history.return_value = dict(row, symbol="BRK.A")
    assert eng._find_submitted_order(sym, rec, side) is None


@pytest.mark.parametrize("initial", [0, 4])
def test_flatten_orphan_reconciles_only_new_fills(eng, db, spot, initial):
    spot.get_exchange_positions.return_value = {STOCK: {"qty": 10}}
    spot.close_position_protective = Mock(return_value=ExecutionResult(
        bool(initial), STOCK, "EQUITY_CLOSE_PENDING_CANCEL" if initial else "EQUITY_CLOSE_PENDING_UNKNOWN",
        filled_qty=initial, avg_price=99 if initial else 0, order_id="s" if initial else "",
        client_order_id="orphan", order_status="NEW" if initial else "SUBMIT_UNKNOWN",
        last_order_filled_qty=initial, unresolved_qty=10 - initial, is_partial=True,
    ))
    assert eng.flatten_all_positions()["pending_orders"]
    rec = eng._get_pending_sell_orders()[STOCK]
    assert rec["engine"] == "?" and rec["recorded_filled_qty"] == initial
    db.set_paused(False)  # 单独验证未决卖单门禁
    assert not eng._can_submit_new_buy()
    spot._lookup_order_by_client_id_in_history = Mock(return_value=dict(
        orderId="s", symbol="NVDA", clientOrderId="orphan", side="SELL",
        status="FILLED", filledQty=10, avgFilledPrice=99,
    ))
    spot._poll_order_detail = Mock(return_value=("FILLED", 10, 99))
    assert eng._reconcile_pending_sell_orders() == {}
    assert eng._can_submit_new_buy() and not db.get_open_positions()
    assert eng._reconcile_pending_sell_orders() == {}
    spot.close_position_protective.assert_called_once()
    with db._connect() as conn:
        rows = conn.execute(
            "SELECT qty, expected_price, filled_price, fee_usdt FROM execution_fills WHERE symbol=? AND engine='?' "
            "AND side='CLOSE' AND direction=1 AND category='MANUAL_EXIT' ORDER BY id", (STOCK,)
        ).fetchall()
    assert [r["qty"] for r in rows] == ([4, 6] if initial else [10])
    assert rows[-1]["expected_price"] == 100 and rows[-1]["filled_price"] == 99
    assert rows[-1]["fee_usdt"] == eng._estimate_leg_fee((10 - initial) * 99)


def test_orphan_fill_retry_after_unlock_failure_does_not_duplicate(eng, db, spot, monkeypatch):
    eng._upsert_pending_sell_order(dict(symbol=STOCK, engine="?", order_id="s", recorded_filled_qty=2))
    spot._poll_order_detail = Mock(return_value=("FILLED", 5, 100))
    with monkeypatch.context() as patch:
        patch.setattr(eng, "_remove_pending_sell_order", Mock(side_effect=OSError("清锁写入失败")))
        assert STOCK in eng._reconcile_pending_sell_orders()
    assert db.get_recent_category_slippage_stats(["MANUAL_EXIT"])["count"] == 1
    assert not eng._reconcile_pending_sell_orders()
    stats = db.get_recent_category_slippage_stats(["MANUAL_EXIT"])
    assert stats["count"] == 1 and stats["notional_usdt"] == 300


@pytest.mark.parametrize("engine,px", [("?", 0), ("?", float("nan")), ("A", 99)])
def test_missing_position_keeps_unverified_sell_locked(eng, db, spot, engine, px):
    eng._upsert_pending_sell_order(dict(symbol=STOCK, engine=engine, order_id="s"))
    spot._poll_order_detail = Mock(return_value=("FILLED", 1, px))
    assert STOCK in eng._reconcile_pending_sell_orders()
    assert not eng._can_submit_new_buy()
    assert db.get_recent_category_slippage_stats(["MANUAL_EXIT"])["count"] == 0


def test_sell_by_open_cid_backfills_then_reconciles_dust(eng, spot, db):
    db.open_new_position(position(qty=1.01))
    eng._upsert_pending_sell_order(dict(symbol=STOCK, client_order_id="sell", order_id="", cur_sl=105))
    spot.get_open_orders.return_value = [dict(symbol=STOCK, clientOrderId="sell", side="SELL", orderId="oid")]
    spot._lookup_order_in_history = Mock(return_value=None)
    spot._poll_order_detail = Mock(return_value=("NEW", 0, 0))
    spot._cancel_order = Mock()
    assert eng._reconcile_pending_sell_orders()[STOCK]["order_id"] == "oid"
    spot._poll_order_detail.return_value = ("CANCELED", 1, 100)
    assert not eng._reconcile_pending_sell_orders() and not db.get_open_positions()
    assert db.get_recent_trades()[0]["qty"] == 1


def test_two_tier_extended_sell_records_last_order_only(eng, db, spot, monkeypatch):
    monkeypatch.setattr(equity, "is_nyse_rth_now", lambda: False)
    db.open_new_position(position())
    spot._place_equity_order = Mock(side_effect=["a", "b"])
    spot._cancel_order = Mock()
    spot._poll_order_detail = Mock(side_effect=[
        ("PARTIALLY_FILLED", 4, 99), ("CANCELED", 0, 0),
        ("PARTIALLY_FILLED", 2, 98), ("NEW", 0, 0), ("FILLED", 6, 98),
    ])
    eng.run_client_sl_guard(force_session_open=True)
    rec = eng._get_pending_sell_orders()[STOCK]
    assert rec["order_id"] == "b" and rec["recorded_filled_qty"] == 2
    assert db.get_open_positions()[STOCK].qty == 4
    assert not eng._reconcile_pending_sell_orders()
    assert not db.get_open_positions() and sum(t["qty"] for t in db.get_recent_trades()) == 10


def test_buy_does_not_lose_pre_cancel_fill(spot):
    spot._place_equity_order = Mock(return_value="a")
    spot._cancel_order = Mock()
    spot._poll_order_detail = Mock(side_effect=[("PARTIALLY_FILLED", 4, 98), ("NEW", 0, 0)])
    res = spot.open_position_with_protection(STOCK, "A", 10, 95, spec())
    assert res.filled_qty == 4 and res.avg_price == 98 and res.unresolved_qty == 6


@pytest.mark.parametrize("still_rth", [True, False])
def test_market_fallback_respects_session_and_terminal_state(spot, monkeypatch, still_rth):
    monkeypatch.setattr(equity, "is_nyse_rth_now", Mock(side_effect=[True, still_rth]))
    spot._place_equity_order = Mock(side_effect=["one", "two"])
    spot._cancel_order = Mock()
    spot._poll_order_detail = Mock(side_effect=[("CANCELED", 4, 0), ("NEW", 2, 99), ("NEW", 0, 0)])
    res = spot.close_position_protective(STOCK, 10, spec())
    sent = spot._place_equity_order.call_args.kwargs
    assert (sent["order_type"], sent["trading_session"]) == (("MARKET", "RTH") if still_rth else ("LIMIT", "24H"))
    assert spot._poll_order_detail.call_args_list[1].kwargs["timeout_sec"] == 10
    assert res.action == "EQUITY_CLOSE_PENDING_CANCEL" and res.unresolved_qty == 4
    assert res.last_order_filled_qty == 2
    assert res.avg_price == pytest.approx((4 * 99.85 + 2 * 99) / 6)


@pytest.mark.parametrize("supported,fractional,qty,expected", [
    (False, True, 2, 0), (True, False, 0.5, 0), (True, False, 2.5, 2), (True, True, 2.5, 2.5),
])
def test_extended_capabilities(spot, monkeypatch, supported, fractional, qty, expected):
    monkeypatch.setattr(equity, "is_nyse_rth_now", lambda: False)
    del spot.get_contract_specs
    spot._market_get = Mock(return_value=[dict(symbol="NVDA", overnightSupported=supported,
                                               fractionableEh=str(fractional).lower())])
    spot._place_equity_order = Mock(return_value="a")
    spot._poll_order_detail = Mock(return_value=("FILLED", expected, 100))
    meta = spot.get_contract_specs([STOCK])[STOCK]
    res = spot.close_position_protective(STOCK, qty, meta)
    assert res.filled_qty == expected and spot._place_equity_order.call_count == int(expected > 0)
    if expected:
        assert spot._place_equity_order.call_args.kwargs["qty"] == expected
        assert res.action == "EQUITY_CLOSE_EXTENDED" and res.order_status == "FILLED"
        spot.get_book_ticker.assert_called_once_with(STOCK)
    else:
        assert res.action == "EQUITY_CLOSE_REJECTED" and res.order_status == "REJECTED"


def test_cancel_wait_and_disclaimer_cooldown(spot):
    spot.get_open_orders.return_value = [dict(orderId="a")]
    spot._signed_request = Mock(side_effect=[{}, {"status": "NEW"}, {"status": "CANCELED"}])
    spot.cancel_all_orders(STOCK)
    assert spot._signed_request.call_count == 3
    exc = BinanceAPIError(486213, "需要激活", 400)
    spot._signed_request = Mock(side_effect=[exc, {}, {"orderId": "ok"}, exc])
    assert spot._place_equity_order(STOCK, "SELL", "LIMIT", 1, 99) == "ok"
    with pytest.raises(BinanceAPIError):
        spot._place_equity_order(STOCK, "SELL", "LIMIT", 1, 99)
    assert sum(c.args[1].endswith("disclaimer") for c in spot._signed_request.call_args_list) == 1


def test_post_close_unlocked_exclusive_and_propagates_sell(eng, spot, db):
    db.open_new_position(position())
    eng.run_watchdog = Mock(return_value={})
    eng.fetcher.fetch_universe_daily.return_value = ([], [], [], {}, {})
    eng.strategy.evaluate_post_close = Mock(return_value=PostCloseEvaluation(
        DAY, MacroState(DAY, 500, 490, 480, 15, 2, "强牛"),
        trailing_updates=[TrailingUpdatePlan(STOCK, STOCK, 105, 106, 115, True, "SL")],
    ))

    def quote(sym):
        assert not eng._op_lock._is_owned() and sym in eng._active_exit_syms
        return 100, 100

    spot.get_book_ticker.side_effect = quote
    spot._place_equity_order = Mock(return_value="one")
    spot._cancel_order = Mock()
    spot._poll_order_detail = Mock(return_value=("NEW", 2, 100))
    eng.run_post_close()
    rec = eng._get_pending_sell_orders()[STOCK]
    assert rec["client_order_id"] and rec["order_id"] == "one" and rec["recorded_filled_qty"] == 2
    assert db.get_open_positions()[STOCK].qty == 8 and not eng._active_exit_syms
    assert not eng._try_begin_symbol_exit(STOCK)
    db.set_state("last_post_close_date", "")
    eng.run_post_close()
    assert spot._place_equity_order.call_count == 1


@pytest.mark.parametrize("route", ["core", "flatten", "C", "late_core", "late_satellite"])
def test_exit_routes_share_pending_lock(eng, spot, db, route):
    sym = CORE if "core" in route else STOCK
    pos = position(sym, "CORE" if sym == CORE else "C")
    pos.pending_exit = route == "C"

    def submit(symbol, qty, *args):
        assert symbol in eng._active_exit_syms
        return ExecutionResult(False, symbol, "EQUITY_CLOSE_PENDING_UNKNOWN", order_status="SUBMIT_UNKNOWN",
                               unresolved_qty=qty, client_order_id="cid", last_order_filled_qty=0)

    spot.close_position_protective = Mock(side_effect=submit)
    if route.startswith("late"):
        eng._close_late_buy(pos, spec(sym), 0.0015, "", 0)
    else:
        db.open_new_position(pos)
        if route == "core":
            db.set_state("last_macro_json", '{"regime":-1}')
            meta = spec(CORE)
            meta.status = "SELL_ONLY"
            spot.get_account_snapshot = Mock()
            spot.get_contract_specs.return_value = {CORE: meta}
            spot.get_contract_specs.side_effect = None
            eng._rebalance_core_sweep(DAY, dry_run=False)
            eng._sell_core_position(10, DAY, "重试", meta)
        elif route == "flatten":
            assert eng.flatten_all_positions()["pending_orders"]
        else:
            eng.run_watchdog = Mock(return_value={"error": "禁止新增"})
            eng._run_market_open_locked(exec_date_override=DAY)
    assert eng._get_pending_sell_orders()[sym]["client_order_id"] == "cid"
    assert not eng._active_exit_syms and not eng._try_begin_symbol_exit(sym)
    assert db.get_open_positions()[sym].qty == 10 and spot.close_position_protective.call_count == 1


@pytest.mark.parametrize("arrives", [True, False])
def test_funding_cash_poll_bounded(eng, spot, arrives):
    def acc(free):
        return AccountSnapshot(1000, 1000, 0, 0, 1, funding_asset_free={"USDC": free}, unsettled_cash_total=100)

    eng._cash_poll_delay = 0
    spot.get_account_snapshot = Mock(side_effect=[acc(10), acc(20), acc(100)] if arrives else [acc(10)] * 5)
    result = eng._snapshot_after_core_sale("USDC", 10, 100)
    assert spot.get_account_snapshot.call_count == (3 if arrives else 5)
    assert result.funding_asset_free["USDC"] == (100 if arrives else 10)


def test_watchdog_probation_relatch_sells_and_prices_outside_global_lock(eng, db, spot):
    eng.core_cfg = {"enabled": True, "symbol": CORE}
    db.open_new_position(position(CORE, "CORE"))
    db.open_new_position(position())
    db.set_states_atomic({"resume_probation_active": "1", "resume_probation_anchor_nav": "1.0"})
    spot.get_exchange_positions.return_value = {CORE: {"qty": 10}, STOCK: {"qty": 10}}
    eng._sync_nav_status = Mock(return_value=SimpleNamespace(
        snapshot=AccountSnapshot(8000, 6000, 0, 2000, 2), tripped=False, dd_pct=0.2, nav=0.8,
        shares=10000, net_principal=10000, real_equity=8000,
    ))
    eng._notify_manual_earn_advice = Mock(return_value=None)
    observed = []

    def sell(sym, qty, *args):
        observed.append((sym, eng._op_lock._is_owned()))
        return ExecutionResult(True, sym, "EQUITY_CLOSE_LIMIT", qty, 100, order_status="FILLED")

    def quote(sym):
        observed.append((sym, eng._op_lock._is_owned()))
        return 120

    spot.close_position_protective = sell
    spot.get_last_price = quote
    assert eng.run_watchdog(skip_yield_sync=True)["probation_relatched"]
    assert observed == [(CORE, False), (STOCK, False)]
    assert db.is_paused() and db.get_state("breaker_core_done") == "1"
    assert CORE not in db.get_open_positions()
    assert db.get_open_positions()[STOCK].cur_sl == pytest.approx(120 * 0.97)


def test_market_open_breaker_tightens_outside_global_lock(eng, spot):
    eng.run_watchdog = Mock(return_value={})
    eng._sync_nav_status = Mock(return_value=SimpleNamespace(
        snapshot=AccountSnapshot(100, 100, 0, 0, 0), tripped=True, nav=0.5, dd_pct=0.5,
    ))
    eng._is_nav_trusted_for_risk = Mock(return_value=True)
    observed = []
    eng._tighten_satellites_on_breaker = lambda: observed.append(eng._op_lock._is_owned())
    eng._run_market_open_locked(exec_date_override=DAY)
    assert observed == [False]


def test_mark_fallback_and_pending_intent_block_breach(futures, db):
    db.begin_crypto_intent(dict(clientOrderId="busy", symbol=BTC, side="SELL", quantity=1, reduceOnly=True))
    futures._public_get = Mock(side_effect=TimeoutError)
    futures.get_last_price = Mock(return_value=80)
    futures.close_position_protective = Mock()
    with pytest.raises(RuntimeError, match="在途"):
        futures.replace_stop_loss_atomic(BTC, 1, "SL", 90, FUT, "MARK_PRICE")
    futures.get_last_price.assert_called_once_with(BTC)
    futures.close_position_protective.assert_not_called()


def test_second_leg_rejected_books_only_existing_sale(eng, spot, db):
    db.open_new_position(position())
    spot._place_equity_order = Mock(side_effect=["a", BinanceAPIError(-1013, "拒绝", 400)])
    spot._poll_order_detail = Mock(return_value=("CANCELED", 4, 99))
    eng.run_client_sl_guard(force_session_open=True)
    assert not eng._get_pending_sell_orders() and db.get_open_positions()[STOCK].qty == 6
    assert db.get_recent_trades()[0]["qty"] == 4


def test_extended_zero_limit_never_submits(spot, monkeypatch):
    monkeypatch.setattr(equity, "is_nyse_rth_now", lambda: False)
    spot.get_book_ticker.return_value = (0.001, 0.002)
    spot._place_equity_order = Mock()
    res = spot.close_position_protective(STOCK, 10000, spec())
    assert res.action == "EQUITY_CLOSE_REJECTED" and res.unresolved_qty == 0
    spot._place_equity_order.assert_not_called()


def test_legacy_core_send_timeout_keeps_lock_after_return(eng, db, spot):
    db.open_new_position(position(CORE, "CORE"))
    spot.close_position_protective = Mock(side_effect=TimeoutError("发送结果未知"))
    for _ in range(2):
        assert eng._sell_core_position(10, DAY, "卖出", spec(CORE)) is None
    assert spot.close_position_protective.call_count == 1
    assert CORE in eng._get_pending_sell_orders() and not eng._active_exit_syms
