"""486405 冻结矩阵。仅使用离线 HTTP 回放、临时 SQLite 和合成行情。"""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from threading import Event
from unittest.mock import Mock, call
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from bot import runner
from bot.core.models import ContractSpec, OrderPlan, SignalCandidate
from bot.exchange import binance_equity_spot as equity
from bot.exchange.binance_futures import BinanceAPIError
from bot.tests import test_a1_us_150_trail_cap as trail
from bot.tests.test_manual_earn_advice import _make_engine, _sample_universe, _set_macro, _snap

CORE = "QQQUSDT"
DAY = "2026-12-30"
KEY = "pending_manual_earn_advice_json"
SWITCH = '{"prev_regime":2}'
SPEC = ContractSpec(CORE, "TRADING", "US_EQUITY_SPOT", 0.01, 1e-9, 1e-9, 5, 2, 9)
OLD = 8.61721913
FREE = Decimal("8.617219126")
SOLD = 8.61721912


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbid(*args, **kwargs):
        pytest.fail("专项测试禁止连接外部服务")

    monkeypatch.setattr(requests.Session, "request", forbid)
    monkeypatch.setattr(equity, "is_nyse_rth_now", lambda: True)
    monkeypatch.setattr(equity.time, "sleep", lambda _: None)


@pytest.fixture
def broker():
    ad = equity.BinanceEquitySpotAdapter(_sample_universe(), "offline-key", "offline-secret")
    ad.get_open_orders = Mock(return_value=[])
    ad.get_book_ticker = Mock(return_value=(100, 100))
    ad.get_last_price = Mock(return_value=100)
    ad.get_account_snapshot = Mock(return_value=_snap(1000, 0, notional=1000))
    ad.get_contract_specs = Mock(side_effect=lambda syms: {s: replace(SPEC, symbol=s) for s in syms})
    ad.get_capital_flows = Mock(return_value=[])
    ad.get_24h_quote_volumes = Mock(return_value={})
    ad.sync_server_time = Mock(return_value=0)
    ad._cancel_order = Mock(return_value=True)
    ad._poll_order_detail = Mock()
    return ad


@pytest.fixture
def engine(tmp_path, broker):
    eng, _, db = _make_engine(tmp_path, broker)
    _set_macro(db, -1)
    db.set_state(KEY, SWITCH)
    return eng


def holding(eng, qty=10):
    eng.db.open_new_position(trail.position(symbol=CORE, engine="CORE", qty=qty, entry_price=676.14,
                                           entry_date="2026-12-28", cur_sl=0, initial_sl=0))


def ledger(db, qty):
    with db._connect() as conn:
        for table in ("trade_history", "execution_fills"):
            assert [row[0] for row in conn.execute(f"SELECT qty FROM {table}")] == [qty]


def balance(free, locked=0):
    return Decimal(str(free)), Decimal(str(locked)), True


def reject(code=486405, status=400):
    return BinanceAPIError(code, "余额不足", http_status=status)


def http_replay(ad, replies):
    """只替换传输层，保留签名请求、HTTP 状态解析、协议重发与客户编号。"""
    steps = iter(replies)
    orders = []

    def request(method, url, timeout):
        parts = urlsplit(url)
        params = {k: v[0] for k, v in parse_qs(parts.query).items()}
        if parts.path.endswith("/order/place"):
            orders.append(params)
        status, body = next(steps)
        resp = requests.Response()
        resp.status_code = status
        resp._content = json.dumps(body).encode()
        return resp

    ad.session.request = Mock(side_effect=request)
    return orders


def wallet(qty):
    return 200, [dict(asset="EQ_QQQ", free=str(qty))]


DENIED = (400, dict(code=486405, msg="Insufficient balance"))
OK = (200, dict(orderId="ok"))


def test_incident_qqq_20261230(engine, broker, caplog):
    holding(engine, OLD)
    broker.get_book_ticker.return_value = (676.14, 676.15)
    broker.get_last_price.return_value = 676.14
    broker.get_account_snapshot.return_value = _snap(11646.18, 5819.73, notional=5826.45)
    free = FREE
    orders = []

    def signed(method, path, params=None, **kw):
        nonlocal free
        if path.endswith("/get-funding-asset"):
            return [dict(asset="EQ_QQQ", free=str(free), locked="0", freeze="0", withdrawing="0")]
        if path.endswith("/getUserAsset"):
            return []
        if path.endswith("/order/place"):
            orders.append(params["quantity"])
            free -= Decimal(params["quantity"])
            return {"orderId": "QQQ-SELL"}
        pytest.fail(path)

    broker._signed_request = signed
    broker._poll_order_detail.return_value = ("FILLED", SOLD, 676.14)
    result = engine.run_market_open(exec_date_override=DAY)
    sold = result["core_rebalance"]
    assert sold["qty"] == SOLD and sold["fully_closed"] and not sold["pending"]
    assert not engine.db.get_open_positions() and not engine._get_pending_sell_orders()
    assert free == Decimal("0.000000006") and broker.get_exchange_positions() == {}
    assert engine.run_watchdog(skip_yield_sync=True)["orphans"] == []
    assert engine._rebalance_core_sweep(DAY, False)["action"] == "HOLD_ZERO_BEAR"
    assert orders == ["8.61721912"]
    assert all(s in caplog.text for s in ("8.617219130", "8.617219126", "8.617219120"))
    assert any("已清零" in m for m in engine.notifier.messages)
    assert not any("孤儿" in m for m in engine.notifier.messages)
    ledger(engine.db, SOLD)


@pytest.mark.parametrize("first", [0, 4])
def test_r1_01_reanchor_before_zero_fill(broker, first):
    reads = [balance(10)] + ([balance(6)] if first else []) + [balance(3), balance(3)]
    broker._get_funding_symbol_balance = Mock(side_effect=reads)
    broker._place_equity_order = Mock(side_effect=(["one"] if first else []) + [reject(), "retry"])
    broker._poll_order_detail.side_effect = ([("CANCELED", 4, 100)] if first else []) + [("NEW", 0, 0)] * 2
    result = broker.close_position_protective(CORE, 10, SPEC)
    assert result.filled_qty == first and result.last_order_filled_qty == 0
    assert result.unresolved_qty == 3 and result.requested_qty == 10 and result.is_partial
    assert result.order_id == "retry" and result.action == "EQUITY_CLOSE_PENDING_CANCEL"
    assert broker._get_funding_symbol_balance.call_args_list == [call(CORE, fast=True)] * len(reads)


def test_r1_02_http_second_leg_shrink(broker):
    orders = http_replay(broker, [wallet(10), OK, wallet(6), DENIED, wallet(3), (200, {"orderId": "retry"})])
    broker._poll_order_detail.side_effect = [("CANCELED", 4, 100), ("FILLED", 3, 99)]
    res = broker.close_position_protective(CORE, 10, SPEC)
    assert [o["quantity"] for o in orders] == ["10", "6", "3"]
    assert len({o["clientOrderId"] for o in orders}) == 3
    assert (res.filled_qty, res.last_order_filled_qty, res.requested_qty) == (7, 3, 10)
    assert res.avg_price == 697 / 7 and res.is_partial and not res.unresolved_qty
    assert res.order_id == "retry" and res.client_order_id == orders[-1]["clientOrderId"]
    assert broker.session.request.call_count == 6


@pytest.mark.parametrize("err", [TimeoutError(), reject(status=502)])
def test_r1_03_retry_unknown_tracks_new_cid(engine, broker, err):
    holding(engine)
    broker._get_funding_symbol_balance = Mock(side_effect=[balance(10), balance(6), balance(3)])
    broker._place_equity_order = Mock(side_effect=["a", reject(), err])
    broker._poll_order_detail.return_value = ("CANCELED", 4, 100)
    sold = engine._rebalance_core_sweep(DAY, False)
    assert sold["pending"] and sold["qty"] == 4 and sold["remaining_qty"] == 6
    rec = engine._get_pending_sell_orders()[CORE]
    cids = [c.kwargs["client_order_id"] for c in broker._place_equity_order.call_args_list]
    assert len(set(cids)) == 3 and rec["client_order_id"] == cids[-1]
    assert rec["status"] == "SUBMIT_UNKNOWN" and rec["order_id"] == ""
    assert rec["recorded_filled_qty"] == 0 and rec["requested_qty"] == 10
    assert not engine._try_begin_symbol_exit(CORE)
    ledger(engine.db, 4)


@pytest.mark.parametrize("status", [502, None])
def test_r1_04_unknown_never_replays(engine, broker, status):
    holding(engine)
    if status is None:
        broker._get_funding_symbol_balance = Mock(return_value=balance(10))
        broker._place_equity_order = Mock(side_effect=reject(status=None))
    else:
        orders = http_replay(broker, [wallet(10), (502, DENIED[1])])
    res = engine._submit_sell(engine.db.get_open_positions()[CORE], 10, SPEC, 0.0015, "CLOSE", "CORE")
    assert res.action == "EQUITY_CLOSE_PENDING_UNKNOWN" and res.unresolved_qty == 10
    assert engine._get_pending_sell_orders()[CORE]["client_order_id"] == res.client_order_id
    if status is None:
        broker._place_equity_order.assert_called_once()
        broker._get_funding_symbol_balance.assert_called_once_with(CORE, fast=True)
    else:
        assert len(orders) == 1 and broker.session.request.call_count == 2


def test_r1_05_each_leg_has_one_retry(engine, broker):
    holding(engine)
    orders = http_replay(broker, [wallet(10), DENIED, wallet(9), OK, wallet(5), DENIED, wallet(3), DENIED])
    broker._poll_order_detail.return_value = ("CANCELED", 4, 100)
    res = engine._submit_sell(engine.db.get_open_positions()[CORE], 10, SPEC, 0.0015, "CLOSE", "CORE")
    assert [o["quantity"] for o in orders] == ["10", "9", "5", "3"]
    assert len({o["clientOrderId"] for o in orders}) == 4 and broker.session.request.call_count == 8
    assert res.action == "EQUITY_CLOSE_REJECTED" and res.order_status == "REJECTED"
    assert res.filled_qty == 4 and res.last_order_filled_qty == res.unresolved_qty == 0
    assert not engine._get_pending_sell_orders()


@pytest.mark.parametrize("accepted", [True, False])
def test_r1_06_disclaimer_isolated(broker, accepted):
    replies = [wallet(10), (400, dict(code=486213))]
    replies += [(200, {}), DENIED, wallet(7), OK] if accepted else [DENIED]
    orders = http_replay(broker, replies)
    broker._poll_order_detail.return_value = ("FILLED", 7, 100)
    res = broker.close_position_protective(CORE, 10, SPEC)
    assert broker.session.request.call_count == len(replies)
    assert "/account/disclaimer?" in broker.session.request.call_args_list[2].args[1]
    if accepted:
        assert orders[0]["clientOrderId"] == orders[1]["clientOrderId"] != orders[2]["clientOrderId"]
        assert orders[2]["quantity"] == "7" and res.filled_qty == 7
    else:
        assert len(orders) == 1 and res.action == "EQUITY_CLOSE_REJECTED"


def test_r1_07_integer_before_notional(broker, monkeypatch):
    monkeypatch.setattr(equity, "is_nyse_rth_now", lambda: False)
    broker.get_book_ticker.return_value = (3, 3)
    orders = http_replay(broker, [wallet(10), DENIED, wallet("1.9")])
    res = broker.close_position_protective(CORE, 10, replace(SPEC, fractionable_eh=False))
    assert [o["quantity"] for o in orders] == ["10"]
    assert res.action == "EQUITY_CLOSE_REJECTED" and res.unresolved_qty == 0


@pytest.mark.parametrize("case", ["locked", "rejected", "pending"], ids=["R1-08", "R1-09", "R1-10"])
def test_partial_liquidation_keeps_switch(engine, broker, case):
    holding(engine)
    broker.get_exchange_positions = Mock(return_value={CORE: {"qty": 10}})
    broker._get_funding_symbol_balance = Mock(return_value=balance(4, 6) if case == "locked" else balance(10))
    broker._place_equity_order = Mock(side_effect=["one", reject(-1013) if case == "rejected" else "two"])
    broker._poll_order_detail.side_effect = [
        ("FILLED" if case == "locked" else "CANCELED", 4, 100), ("NEW", 0, 0),
    ]
    result = engine.run_market_open(exec_date_override=DAY)
    sold = result["core_rebalance"]
    assert sold["qty"] == 4 and sold["remaining_qty"] == 6
    assert not sold["fully_closed"] and not sold["target_met"]
    assert engine.db.get_open_positions()[CORE].qty == 6
    assert engine.db.get_state(KEY) == SWITCH and "manual_earn_advice" not in result
    messages = "\n".join(engine.notifier.messages)
    assert "已清零" not in messages and "活期资金调拨建议" not in messages
    assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == (
        [4] if case == "locked" else [10, 6]
    )
    if case == "pending":
        assert sold["pending"] and "卖单未决" in messages and "清仓未完成" not in messages
        assert engine._get_pending_sell_orders()[CORE]["order_id"] == "two"
        assert not engine._sell_core_position(6, DAY, "重试", SPEC)
        assert broker._place_equity_order.call_count == 2
    else:
        assert not sold["pending"] and "核卫深熊清仓未完成" in messages
        assert "已卖 4.000000000 股，剩余 6.000000000 股" in messages
    ledger(engine.db, 4)


@pytest.mark.parametrize("raw,step", [(None, "1e-8"), ("1e-9", "1e-8"), ("1e-8", "1e-8"),
                                      ("1.5e-8", "3e-8"), ("1e-6", "1e-6"), ("1", "1"), ("3e-9", "3e-8")])
def test_r1_11_specs_and_common_grid(broker, raw, step):
    broker._market_get = Mock(return_value=[dict(symbol="QQQ", stepSize=raw, minQty="1e-10")])
    spec = equity.BinanceEquitySpotAdapter.get_contract_specs(broker, [CORE])[CORE]
    assert spec.min_qty == spec.step_size == float(step) and spec.quantity_precision == 8
    assert equity._effective_order_step(replace(SPEC, step_size=float(raw or step))) == Decimal(step)
    assert broker._fmt_qty(FREE) == "8.61721912"
    assert broker._fmt_qty(10.000000009) == "10"


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf")])
def test_r1_11_invalid_steps(bad):
    with pytest.raises(ValueError):
        equity._effective_order_step(replace(SPEC, step_size=bad))


@pytest.mark.parametrize("qty", [0, 1e-9, 1.00000001])
def test_r1_11_invalid_wire_qty_never_sent(broker, qty):
    with pytest.raises(BinanceAPIError):
        broker._place_equity_order(CORE, "SELL", "MARKET", qty, order_step=Decimal("3e-8"))


@pytest.mark.parametrize("raw_step", [1e-9, 1.5e-8])
@pytest.mark.parametrize("budget", ["cash", "notional"])
def test_r1_11_buy_wire_budget_wallet_and_tp(broker, raw_step, budget):
    spec = replace(SPEC, step_size=raw_step)
    step = equity._effective_order_step(spec)
    orders = http_replay(broker, [OK, OK, OK])
    # 撤单复查确认 0.3，换档前又到账 0.3，二档重报价受剩余预算限制。
    broker._get_funding_symbol_balance = Mock(side_effect=[balance(0), balance(0.600000009)])
    broker.get_book_ticker.side_effect = [(100, 100), (100, 100), (101, 101)]
    broker._poll_order_detail.side_effect = [("NEW", 0, 0), ("CANCELED", 0.3, 100), ("FILLED", 0.900000009, 101)]
    kwargs = {"max_cash_budget": 151.2499999} if budget == "cash" else {"max_notional_budget": 150.9099999}
    res = broker.open_position_with_protection(CORE, "B", 2.000000009, 90, spec, 0, 0, **kwargs)
    assert [o["side"] for o in orders] == ["BUY", "BUY", "SELL"]
    q1, q2, tp = [Decimal(o["quantity"]) for o in orders]
    for q in (q1, q2, tp):
        assert q.as_tuple().exponent >= -8 and q > 0 and q % step == 0 and q % Decimal(str(raw_step)) == 0
    assert q1 * 100 <= Decimal("151.2499999" if budget == "cash" else "150.9099999")
    assert 60 + q2 * 101 <= Decimal("150.9099999") < 60 + (q2 + step) * 101
    assert tp == Decimal("1.5") and res.filled_qty == 1.500000009
    assert float(orders[-1]["price"]) == round(res.avg_price + 2.5 * (res.avg_price - 90), 2)


@pytest.mark.parametrize("reported,expected", [(1.000000004, 1), (1.000000005, 1), (1.000000006, 1.000000006)])
def test_r1_12_recheck_and_restart_preserve_nonterminal(engine, broker, tmp_path, caplog, reported, expected):
    keys, submitted, settled = engine._buy_callbacks(DAY, 90, "测试")
    broker._get_funding_symbol_balance = Mock(return_value=balance(0))
    broker._place_equity_order = Mock(side_effect=["one", "two"])
    broker._poll_order_detail.side_effect = [
        ("PARTIALLY_FILLED", 4, 100), ("CANCELED", 4, 100), ("NEW", 0, 0), ("PARTIALLY_FILLED", reported, 100),
    ]
    res = broker.open_position_with_protection(
        CORE, "A", 10, 90, SPEC, 0, 0, max_notional_budget=500,
        on_order_submitted=submitted, on_order_settled=settled,
    )
    assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == [5, 1]
    assert res.filled_qty == float(Decimal("4") + Decimal(str(expected))) and res.avg_price == pytest.approx(100)
    assert res.order_status == "PARTIALLY_FILLED" and res.is_partial and res.unresolved_qty == 0
    assert res.last_order_filled_qty == expected and str(reported) in caplog.text
    assert ("异常超额" if expected > 1 else "截断为") in caplog.text
    intent = engine._get_pending_buy_orders()[keys[0]]
    assert intent["qty"] == intent["leg_qty"] == 1 and intent["prior_filled_qty"] == 4
    key, fq, reserved = engine._finish_buy_submission(res, keys, CORE, "A", 100, DAY, 90, "测试")
    assert key and fq == expected and reserved == 0 and not engine._can_submit_new_buy()
    assert engine._get_pending_buy_orders()[key]["leg_qty"] == 1
    # 模拟收尾后首次入账前崩溃。恢复时仍非终态，末档与前档只入账一次。
    restarted, _, db = _make_engine(tmp_path, broker)
    broker._lookup_order_in_history = Mock(return_value=None)
    broker._poll_order_detail.side_effect = [("NEW", reported, 100), ("FILLED", reported, 100)]
    assert restarted._reconcile_pending_buy_orders()["still_pending"]
    assert restarted._get_pending_buy_orders()[key]["recorded_filled_qty"] == expected
    assert not restarted._can_submit_new_buy()
    assert restarted._reconcile_pending_buy_orders()["resolved"] == [key]
    assert not restarted._reconcile_pending_buy_orders()["resolved"]
    assert restarted._can_submit_new_buy()
    total = float(Decimal(4) + Decimal(str(expected)))
    assert db.get_open_positions()[CORE].qty == total
    assert trail.opening_fills(db) == [total]


@pytest.mark.parametrize("data", [
    {}, TimeoutError(), TypeError("内部解析错误"), [{"asset": "EQ_QQQ"}],
    *[[dict(asset="EQ_QQQ", free=v)] for v in ("", None, "NaN", "-1", "Infinity")],
    [dict(asset="EQ_QQQ", free="10", locked="-1")],
    [dict(asset="EQ_QQQ", free="10"), dict(asset="EQ_QQQ", free="1", freeze="NaN")],
    [], [dict(asset="EQ_NVDA", free="0")],
])
def test_r1_13_degrade_without_blocking_stop(broker, data):
    broker._signed_request = Mock(side_effect=data) if isinstance(data, Exception) else Mock(return_value=data)
    expected = (Decimal(0), Decimal(0), False) if isinstance(data, list) and (
        not data or data[0]["asset"] != "EQ_QQQ") else None
    assert broker._get_funding_symbol_balance(CORE, fast=True) == expected
    broker._signed_request.reset_mock()
    broker._place_equity_order = Mock(return_value="stop")
    broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    assert broker.close_position_protective(CORE, 10, SPEC).filled_qty == 10
    broker._signed_request.assert_called_once_with("POST", "/sapi/v1/asset/get-funding-asset",
                                                    timeout_override=3.0, max_attempts_override=1)
    broker._place_equity_order.assert_called_once()


@pytest.mark.parametrize("free,locked,reason", [(0, 0, "可用股数为 0"), (0, 10, "仍有锁定股数"), ("9e-9", 0, "截断后低于")])
def test_r1_13_hard_zero(broker, free, locked, reason):
    broker._signed_request = Mock(return_value=[dict(asset="EQ_QQQ", free=free, locked=locked)])
    broker._place_equity_order = Mock()
    res = broker.close_position_protective(CORE, 10, SPEC)
    assert res.action == "EQUITY_CLOSE_REJECTED" and reason in res.message
    assert res.order_status == "REJECTED" and res.unresolved_qty == 0
    broker._place_equity_order.assert_not_called()


def test_r1_14_market_open_and_watchdog(engine, broker):
    holding(engine)
    broker.get_exchange_positions = Mock(return_value={CORE: {"qty": 10}})
    broker._get_funding_symbol_balance = Mock(return_value=balance(10))
    entered, release = Event(), Event()

    def block(**kwargs):
        entered.set()
        assert release.wait(10)
        raise reject(-1013)

    broker._place_equity_order = Mock(side_effect=block)
    engine._sell_core_position = Mock(wraps=engine._sell_core_position)
    with ThreadPoolExecutor(max_workers=2) as pool:
        opening = pool.submit(engine.run_market_open, exec_date_override=DAY)
        try:
            assert entered.wait(10)
            engine.db.set_state("breaker_latched", "1")
            engine.db.set_state("breaker_core_done", "0")
            wd = pool.submit(engine.run_watchdog, skip_yield_sync=True)
            assert "error" not in wd.result(timeout=5)
            assert engine._sell_core_position.call_count == 2
            concurrent = {}
            assert engine._sell_core_position(10, DAY, "并发核对", SPEC, failure_info=concurrent) is None
        finally:
            release.set()
        assert opening.result(timeout=10)["core_rebalance"]["action"] == "LIQUIDATE_BEAR_FAILED"
    failure = engine._sell_core_position.call_args_list[0].kwargs["failure_info"]
    assert failure["code"] == "EQUITY_CLOSE_REJECTED" and "-1013" in failure["reason"]
    assert concurrent["code"] == "concurrent_exit" and not concurrent["pending"]
    assert broker._place_equity_order.call_count == 1 and not engine._active_exit_syms
    assert engine.db.get_state(KEY) == SWITCH
    assert any("核卫深熊清仓失败" in m and "-1013" in m for m in engine.notifier.messages)


@pytest.mark.parametrize("raw,code", [('{"QQQUSDT":{}}', "pending_sell"), ("{", "corrupt_pending_sell"),
                                       ("", "already_closed")])
def test_r1_14_diagnostics(engine, raw, code):
    engine.db.set_state("pending_sell_orders_json", raw)
    info = {}
    assert engine._sell_core_position(10, DAY, "核查", SPEC, failure_info=info) is None
    assert info["code"] == code and info["pending"] == (code == "pending_sell")
    assert info["requested_qty"] == 10 and info["reason"]


@pytest.mark.parametrize("step", ["get_contract_specs", "get_book_ticker"])
def test_bear_failure_step_and_redaction(engine, broker, step):
    holding(engine, OLD)
    getattr(broker, step).side_effect = RuntimeError(
        "<异常> signature=unsafe api_key=leaked offline-secret " + "甲" * 500 + "末尾"
    )
    assert engine._rebalance_core_sweep(DAY, False)["action"] == "LIQUIDATE_BEAR_FAILED"
    msg, = engine.notifier.messages
    assert "核卫深熊清仓失败" in msg and "8.617219130" in msg and step in msg
    assert "&lt;异常&gt;" in msg and all(v not in msg for v in ("unsafe", "leaked", "offline-secret", "末尾"))


@pytest.mark.parametrize("dry", [True, False])
def test_bear_unavailable(engine, broker, dry):
    holding(engine)
    broker.get_contract_specs.side_effect = None
    broker.get_contract_specs.return_value = {}
    assert engine._rebalance_core_sweep(DAY, dry)["action"] == "SKIP_UNAVAILABLE"
    assert any("核卫深熊清仓失败" in m for m in engine.notifier.messages) == (not dry)


@pytest.mark.parametrize("free", [0, 3, 5])
def test_half_allocation_requires_sell_target(engine, broker, free):
    holding(engine)
    _set_macro(engine.db, 1)
    broker._get_funding_symbol_balance = Mock(return_value=balance(free, 10 - free))
    broker._place_equity_order = Mock(return_value="half")
    broker._poll_order_detail.return_value = ("FILLED", free, 100)
    broker.get_exchange_positions = Mock(return_value={CORE: {"qty": 10}})
    res = engine.run_market_open(exec_date_override=DAY)
    assert bool(res.get("manual_earn_advice")) == (free == 5)
    assert (engine.db.get_state(KEY) == SWITCH) == (free < 5)
    assert any("核卫降档减仓失败" in m for m in engine.notifier.messages) == (free < 5)
    assert engine.db.get_open_positions()[CORE].qty == 10 - free


@pytest.mark.parametrize("action", [
    None, "SKIP_UNTRUSTED_SNAPSHOT", "SKIP_ZERO_EQUITY", "SKIP_MACRO_UNINITIALIZED",
    "LIQUIDATE_BEAR_FAILED", "SELL_SKIPPED", "SKIP_UNAVAILABLE", "halted_untrusted", "recon_errors",
    "halted", "pending", "pending_record", "HOLD_ZERO_BEAR",
])
def test_r1_15_unfinished_keeps_advice(engine, action):
    result = {"core_rebalance": {"action": action} if action else None}
    if action in ("halted_untrusted", "recon_errors"):
        result.update(core_rebalance={"action": "SELL", "fully_closed": True}, **{action: "核对失败"})
    if action in ("halted", "HOLD_ZERO_BEAR"):
        holding(engine)
        result.update(halted="锁存", core_rebalance={"action": "HOLD_ZERO_BEAR"})
    if action in ("pending", "pending_record"):
        result["core_rebalance"] = {"action": "SELL", "fully_closed": True, "pending": action == "pending"}
        if action == "pending_record":
            engine.db.set_state("pending_sell_orders_json", '{"QQQUSDT":{}}')
    engine._run_market_open_locked = Mock(return_value=result)
    engine._notify_manual_earn_advice = Mock()
    engine.run_market_open(exec_date_override=DAY)
    engine._notify_manual_earn_advice.assert_not_called()
    assert engine.db.get_state(KEY) == SWITCH


@pytest.mark.parametrize("regime,replace_switch", [(-1, False), (1, False), (-1, True)])
def test_r1_16_breaker_single_card_cas(engine, broker, regime, replace_switch):
    holding(engine)
    _set_macro(engine.db, regime)
    engine.db.set_paused(True)
    engine.db.set_states_atomic({"breaker_latched": "1", "breaker_core_done": "0"})
    broker.get_exchange_positions = Mock(return_value={CORE: {"qty": 10}})
    broker._get_funding_symbol_balance = Mock(return_value=balance(10))
    broker._place_equity_order = Mock(return_value="breaker")
    broker._poll_order_detail.return_value = ("FILLED", 10, 100)
    send = engine.notifier.send_message

    def notify(text):
        if "活期资金调拨建议" in text:
            assert engine.db.get_state(KEY) == SWITCH
            if replace_switch:
                engine.db.set_state(KEY, "新待办")
        return send(text)

    engine.notifier.send_message = notify
    engine._notify_manual_earn_advice = Mock(wraps=engine._notify_manual_earn_advice)
    res = engine.run_market_open(exec_date_override=DAY)
    assert res["halted"] and res["_manual_earn_advice_sent"]
    assert engine.db.get_state("breaker_core_done") == "1"
    broker._place_equity_order.assert_called_once()
    engine._notify_manual_earn_advice.assert_called_once()
    assert sum("活期资金调拨建议" in m for m in engine.notifier.messages) == 1
    assert engine.db.get_state(KEY) == ("新待办" if replace_switch else "")
    ledger(engine.db, 10)


@pytest.mark.parametrize("partial,pending", [(True, False), (False, True)])
def test_r1_16_breaker_incomplete_keeps_switch(engine, broker, partial, pending):
    holding(engine)
    qty = 4 if partial else 10
    broker._get_funding_symbol_balance = Mock(return_value=balance(qty, 10 - qty))
    broker._place_equity_order = Mock(return_value="breaker")
    broker._poll_order_detail.return_value = ("NEW" if pending else "FILLED", qty, 100)
    engine._notify_manual_earn_advice = Mock()
    result = engine._ensure_breaker_core_liquidated(DAY)
    assert result["pending"] == pending and not result.get("_manual_earn_advice_sent")
    assert engine.db.get_state("breaker_core_done") == "0"
    assert any("熔断清仓失败" in m for m in engine.notifier.messages) == partial
    engine._notify_manual_earn_advice.assert_not_called()
    assert engine.db.get_state(KEY) == SWITCH


@pytest.mark.parametrize("failure", ["degraded", "snapshot", "notifier", "false"])
def test_r1_17_keep_switch_after_failure_then_recover(engine, broker, failure):
    engine._run_market_open_locked = Mock(return_value={"core_rebalance": {"action": "SELL", "fully_closed": True}})
    if failure == "snapshot":
        broker.get_account_snapshot.side_effect = TimeoutError()
    elif failure == "degraded":
        broker.get_account_snapshot.return_value = _snap(1000, 1000, earn_degraded=True)
    else:
        engine.notifier.send_message = Mock(side_effect=TimeoutError() if failure == "notifier" else None,
                                            return_value=False)
    res = engine.run_market_open(exec_date_override=DAY)
    if failure == "degraded":
        assert res["manual_earn_advice"]["action"] == "DEGRADED"
    assert engine.db.get_state(KEY) == SWITCH
    engine._run_market_open_locked.return_value = {"core_rebalance": {"action": "HOLD_ZERO_BEAR"}}
    broker.get_account_snapshot = Mock(return_value=_snap(1000, 1000))
    engine.notifier.send_message = Mock(return_value=True)
    engine.run_market_open(exec_date_override=DAY)
    assert engine.db.get_state(KEY) == ""
    engine.notifier.send_message.assert_called_once()


def test_r1_17_open_cas_preserves_newer_switch(engine):
    def send(**kw):
        assert engine.db.get_state(KEY) == SWITCH
        engine.db.set_state(KEY, "新待办")
        return {"action": "HOLD_BELOW_THRESHOLD"}

    engine._run_market_open_locked = Mock(return_value={"core_rebalance": {"action": "HOLD_ZERO_BEAR"}})
    engine._notify_manual_earn_advice = send
    engine.run_market_open(exec_date_override=DAY)
    assert engine.db.get_state(KEY) == "新待办"


@pytest.mark.parametrize("path", ["trail", "guard", "flatten"])
@pytest.mark.parametrize("status", ["FILLED", "NEW"])
def test_r1_18_satellite_exits(tmp_path, broker, path, status):
    eng = trail.make_engine(tmp_path / "sat.db")
    eng.broker = broker
    eng.db.open_new_position(trail.position(qty=OLD, cur_sl=98))
    broker.get_book_ticker.return_value = (98, 98.01)
    broker.get_exchange_positions = Mock(return_value={trail.SYM: {"qty": float(FREE)}})
    broker._get_funding_symbol_balance = Mock(return_value=balance(FREE))
    orders = http_replay(broker, [OK])
    broker._poll_order_detail.return_value = (status, SOLD, 98)
    if path == "trail":
        trail.post_close(eng, [trail.bar(i) for i in range(220)])
    elif path == "guard":
        assert not eng.run_client_sl_guard(force_session_open=True)["triggered"] and not orders
        assert eng.run_client_sl_guard(force_session_open=True)["triggered"][0]["filled_qty"] == SOLD
    else:
        res = eng.flatten_all_positions()
        assert bool(res["pending_orders"]) == (status == "NEW")
    assert [o["quantity"] for o in orders] == ["8.61721912"]
    assert broker._get_funding_symbol_balance.call_args_list == [call(trail.SYM, fast=True)]
    ledger(eng.db, SOLD)
    if status == "NEW":
        rec = eng._get_pending_sell_orders()[trail.SYM]
        assert rec["order_id"] == "ok" and rec["recorded_filled_qty"] == SOLD
        assert rec["client_order_id"] == orders[0]["clientOrderId"]
        assert not eng._try_begin_symbol_exit(trail.SYM)
        if path == "trail":
            broker._poll_order_detail.return_value = ("FILLED", SOLD, 98)
            broker.get_exchange_positions.return_value = {}
            assert not eng._reconcile_pending_sell_orders()
            assert not eng.db.get_open_positions()
            for _ in range(2):
                wd = eng.run_watchdog(skip_yield_sync=True)
                assert not wd.get("error") and not wd["orphans"] and not wd["closed"]
                assert not eng.db.get_open_positions() and not eng._get_pending_sell_orders()
                ledger(eng.db, SOLD)
            assert len(orders) == 1
    else:
        assert not eng._get_pending_sell_orders() and not eng.db.get_open_positions()


@pytest.mark.parametrize("second", [wallet(8), wallet(10), wallet(0), (200, []), (503, {})])
def test_r1_05_http_consecutive_rejections_and_unusable_balance(engine, broker, second):
    holding(engine)
    orders = http_replay(broker, [wallet(10), DENIED, second, DENIED])
    res = engine._submit_sell(engine.db.get_open_positions()[CORE], 10, SPEC, 0.0015, "CLOSE", "CORE")
    assert res.action == "EQUITY_CLOSE_REJECTED" and res.order_status == "REJECTED"
    assert res.filled_qty == res.unresolved_qty == 0 and not engine._get_pending_sell_orders()
    assert [o["quantity"] for o in orders] == (["10", "8"] if second == wallet(8) else ["10"])
    assert broker.session.request.call_count == len(orders) + 2
    assert all(broker.session.request.call_args_list[i].kwargs["timeout"] == 3 for i in (0, 2))


def test_r1_13_fast_query_skips_unrelated_assets_and_sums_matching_rows(broker):
    broker._signed_request = Mock(return_value=[
        dict(asset="UNKNOWN", free="1"), dict(asset="QQQ", free="1.123456789", freeze="0.1"),
        dict(asset="EQ_QQQ", free="0.000000001", locked="0.2"),
    ])
    assert broker._get_funding_symbol_balance(CORE, fast=True) == balance("1.123456790", "0.3")
    broker._signed_request.assert_called_once()


def test_r1_12_legacy_intent_historical_roundup(engine, broker):
    key = engine._upsert_pending_buy_order({
        "symbol": CORE, "client_order_id": "old", "order_id": "leg", "qty": float(FREE), "engine": "CORE",
        "exec_date": DAY, "limit_price": 676.14, "status": "NEW",
    })
    broker._poll_order_detail.return_value = ("FILLED", OLD, 676.14)
    assert engine._reconcile_pending_buy_orders()["resolved"] == [key]
    assert not engine._reconcile_pending_buy_orders()["resolved"]
    assert engine.db.get_open_positions()[CORE].qty == float(FREE)
    assert trail.opening_fills(engine.db) == [float(FREE)]


MISSING = (Decimal(0), Decimal(0), False)


@pytest.mark.parametrize("retry,status,post", [
    (False, "CANCELED", MISSING), (True, "CANCELED", MISSING),
    (False, "REJECTED", balance(0)), (False, "EXPIRED", balance(0)),
    (False, "NEW", MISSING), (True, "NEW", MISSING),
])
def test_p0_01_zero_sell_no_phantom_ledger(engine, broker, retry, status, post):
    holding(engine, OLD)
    broker.get_exchange_positions = Mock(return_value={CORE: {"qty": float(FREE)}})
    reads = ([MISSING] if retry else []) + [balance(FREE), post, post]
    broker._get_funding_symbol_balance = Mock(side_effect=reads)
    broker._place_equity_order = Mock(side_effect=([reject()] if retry else []) + ["one", "two"])
    broker._poll_order_detail.return_value = (status, 0, 0)
    res = engine.run_market_open(exec_date_override=DAY)
    assert res["core_rebalance"]["action"] == "LIQUIDATE_BEAR_FAILED"
    assert broker._place_equity_order.call_count == int(retry) + (1 if status == "NEW" else 2)
    assert bool(engine._get_pending_sell_orders()) == (status == "NEW")
    assert engine.db.get_open_positions()[CORE].qty == OLD and engine.db.get_state(KEY) == SWITCH
    assert not any("已清零" in m or "活期资金调拨建议" in m for m in engine.notifier.messages)
    with engine.db._connect() as conn:
        for table in ("trade_history", "execution_fills"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


@pytest.mark.parametrize("status,pre,post,expected", [
    ("NEW", MISSING, balance(10), 0), ("NEW", balance(0), MISSING, 0),
    ("CANCELED", MISSING, balance(10), 0), ("EXPIRED", balance(0), balance(5), 0),
    ("REJECTED", balance(0), balance(5), 0), ("NEW", balance(0), balance("0.300000009"), 0.3),
])
def test_p0_01_buy_wallet_evidence(engine, broker, status, pre, post, expected):
    holding(engine)
    broker._get_funding_symbol_balance = Mock(side_effect=[pre, post, post])
    broker._place_equity_order = Mock(side_effect=["one", "two"])
    broker._poll_order_detail.return_value = (status, 0, 0)
    engine._buy_core_position(501, DAY, "钱包缺行", SPEC)
    assert engine.db.get_open_positions()[CORE].qty == 10 + expected
    assert trail.opening_fills(engine.db) == ([expected] if expected else [])
    assert broker._place_equity_order.call_count == (1 if status == "NEW" else 2)
    assert bool(engine._get_pending_buy_orders()) == (status == "NEW")


def core_two_legs(engine, broker):
    engine.settings["execution"].update(entry_slippage_pct=0, entry_retry_slippage_pct=0)
    broker._get_funding_symbol_balance = Mock(return_value=balance(0))
    broker._place_equity_order = Mock(side_effect=["one", "two"])
    broker._poll_order_detail.side_effect = [
        ("PARTIALLY_FILLED", 4, 99), ("CANCELED", 4, 99),
        ("NEW", 1.000000004, 100), ("NEW", 1.000000004, 100),
    ]


@pytest.mark.parametrize("trigger", [
    "BEFORE INSERT ON positions",
    "AFTER INSERT ON positions",
    """AFTER UPDATE ON bot_state WHEN NEW.key='pending_buy_orders_json'
       AND NEW.value LIKE '%"recorded_filled_qty": 1.0%'""",
    "BEFORE INSERT ON execution_fills",
    "AFTER INSERT ON execution_fills",
    None,
])
def test_p0_02_core_atomic_crash_two_restarts(engine, broker, tmp_path, trigger):
    core_two_legs(engine, broker)
    if trigger:
        trail.inject_failure(engine.db, trigger)
        with pytest.raises(sqlite3.IntegrityError, match="injected"):
            engine._buy_core_position(500, DAY, "中断测试", SPEC)
        trail.remove_failure(engine.db)
        assert not engine.db.get_open_positions() and not trail.opening_fills(engine.db)
    else:
        assert engine._buy_core_position(500, DAY, "正常入账", SPEC)["qty"] == 5
    assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == [5, 1]
    (key, rec), = engine._get_pending_buy_orders().items()
    assert rec["leg_qty"] == 1 and rec["order_id"] == "two"
    assert rec["recorded_filled_qty"] == (0 if trigger else 1)
    assert rec.get("prior_filled_qty", 0) == (4 if trigger else 0)
    if trigger:
        assert rec["prior_fill_price"] == 99
    broker._poll_order_detail.side_effect = None
    broker._poll_order_detail.return_value = ("FILLED", 1.000000004, 100)
    for index in range(2):
        restarted, _, db = _make_engine(tmp_path, broker)
        assert restarted._reconcile_pending_buy_orders()["resolved"] == ([key] if index == 0 else [])
        assert not restarted._get_pending_buy_orders()
        pos = db.get_open_positions()[CORE]
        assert (pos.qty, pos.entry_price, pos.engine) == (5, 99.2, "CORE")
        with db._connect() as conn:
            assert [tuple(r) for r in conn.execute("SELECT qty, category FROM execution_fills")] == [(5, "CORE")]


def test_p0_02_second_poll_exception_books_prior(engine, broker, tmp_path):
    core_two_legs(engine, broker)
    broker._poll_order_detail.side_effect = [("CANCELED", 4, 99)] * 2 + [TimeoutError("查单失败")]
    with pytest.raises(TimeoutError):
        engine._buy_core_position(500, DAY, "二档异常", SPEC)
    assert trail.opening_fills(engine.db) == [4]
    assert engine.db.get_open_positions()[CORE].qty == 4
    rec, = engine._get_pending_buy_orders().values()
    assert rec["order_id"] == "two" and "prior_filled_qty" not in rec
    broker._poll_order_detail.side_effect = [("FILLED", 1.000000004, 100)]
    for _ in range(2):
        restarted, _, db = _make_engine(tmp_path, broker)
        assert not restarted._reconcile_pending_buy_orders()["still_pending"]
        assert db.get_open_positions()[CORE].qty == 5 and trail.opening_fills(db) == [4, 1]


@pytest.mark.parametrize("final,delta", [(1.000000005, 0), (1.000000006, 6e-9), (1.000000010, 1e-8)])
def test_p1_01_terminal_increment_and_failed_apply(engine, broker, tmp_path, final, delta):
    engine.settings["execution"]["entry_slippage_pct"] = 0
    broker._get_funding_symbol_balance = Mock(return_value=balance(0))
    broker._place_equity_order = Mock(return_value="one")
    broker._poll_order_detail.return_value = ("NEW", 1, 100)
    assert engine._buy_core_position(100, DAY, "小额增量", SPEC)["qty"] == 1
    broker._poll_order_detail.return_value = ("FILLED", final, 100)
    restarted, _, db = _make_engine(tmp_path, broker)
    key, = restarted._get_pending_buy_orders()
    if delta:
        apply = db.apply_pending_buy_fill_atomic
        db.apply_pending_buy_fill_atomic = Mock(return_value=False)
        assert restarted._reconcile_pending_buy_orders()["still_pending"]
        assert restarted._get_pending_buy_orders()[key]["recorded_filled_qty"] == 1
        assert not restarted._can_submit_new_buy()
        db.apply_pending_buy_fill_atomic = apply
    assert restarted._reconcile_pending_buy_orders()["resolved"] == [key]
    assert not restarted._reconcile_pending_buy_orders()["resolved"]
    assert db.get_open_positions()[CORE].qty == (final if delta else 1)
    assert trail.opening_fills(db) == ([1, delta] if delta else [1])


@pytest.mark.parametrize("reported,expected", [(OLD, float(FREE)), (4.61721913, 4.61721913)])
def test_p1_02_legacy_remaining_reconstruction(engine, broker, reported, expected, caplog):
    holding(engine, 4)
    key = engine._upsert_pending_buy_order(dict(
        symbol=CORE, order_id="legacy", qty=4.617219126, recorded_filled_qty=4,
        engine="CORE", exec_date=DAY, status="PARTIALLY_FILLED", limit_price=676.14,
    ))
    broker._poll_order_detail.return_value = ("FILLED", reported, 676.14)
    assert engine._reconcile_pending_buy_orders()["resolved"] == [key]
    assert "重建原委托" in caplog.text
    assert engine.db.get_open_positions()[CORE].qty == expected
    assert trail.opening_fills(engine.db) == [float(Decimal(str(expected)) - 4)]


@pytest.mark.parametrize("side", ["BUY", "SELL"])
@pytest.mark.parametrize("error", [reject(status=502), TimeoutError("协议超时"), RuntimeError("协议失败")])
def test_p1_03_disclaimer_never_pending(engine, broker, side, error):
    broker._get_funding_symbol_balance = Mock(return_value=balance(10))
    broker._signed_request = Mock(side_effect=[reject(486410), error])
    if side == "SELL":
        holding(engine)
        res = engine._submit_sell(engine.db.get_open_positions()[CORE], 10, SPEC, 0.0015, "CLOSE", "CORE")
        assert res.action == "EQUITY_CLOSE_REJECTED" and res.unresolved_qty == 0
        assert not engine._get_pending_sell_orders()
    else:
        with pytest.raises(type(error)) as caught:
            engine._buy_core_position(500, DAY, "协议异常", SPEC)
        assert caught.value is error and not engine._get_pending_buy_orders()
    assert error._from_disclaimer
    assert [c.args[1] for c in broker._signed_request.call_args_list] == [
        "/sapi/v1/equity/order/place", "/sapi/v1/equity/account/disclaimer",
    ]
    broker._get_funding_symbol_balance.assert_called_once_with(CORE, fast=True)


@pytest.mark.parametrize("stage", ["before", "retry", "after", "cancel"])
def test_p1_04_locked_below_minimum_keeps_open(engine, broker, stage):
    holding(engine)
    broker.get_exchange_positions = Mock(return_value={CORE: {"qty": 10}})
    locked = balance("9.98", "0.02")
    reads = {"before": [locked], "retry": [balance(10), locked],
             "after": [balance(10), balance(0, "0.02")], "cancel": [balance("9.98")]}
    if stage == "cancel":
        broker.get_open_orders.side_effect = TimeoutError("查询待撤委托失败")
    broker._get_funding_symbol_balance = Mock(side_effect=reads[stage])
    broker._place_equity_order = Mock(side_effect=([reject()] if stage == "retry" else []) + ["sell"])
    broker._poll_order_detail.return_value = ("CANCELED" if stage == "after" else "FILLED", 9.98, 100)
    res = engine.run_market_open(exec_date_override=DAY)
    sold = res["core_rebalance"]
    assert not sold["fully_closed"] and sold["remaining_qty"] == 0.02
    assert engine.db.get_open_positions()[CORE].qty == 0.02 and engine.db.get_state(KEY) == SWITCH
    assert any("清仓未完成" in m for m in engine.notifier.messages)
    assert not any("已清零" in m or "活期资金调拨建议" in m for m in engine.notifier.messages)
    ledger(engine.db, 9.98)


def test_p1_06_breaker_rejection_throttled(engine, broker):
    holding(engine)
    broker._get_funding_symbol_balance = Mock(return_value=balance(10))
    broker._place_equity_order = Mock(side_effect=BinanceAPIError(486405, "<拒绝> signature=unsafe", 400))
    for _ in range(2):
        assert engine._ensure_breaker_core_liquidated(DAY) is None
        assert engine.db.get_state("breaker_core_done") == "0"
        assert not engine._get_pending_sell_orders()
    alert, = [m for m in engine.notifier.messages if "熔断清仓失败" in m]
    assert "486405" in alert and "&lt;拒绝&gt;" in alert and "unsafe" not in alert
    assert engine.db.get_state(KEY) == SWITCH


def test_p1_06_pending_blocks_even_empty_core(engine):
    engine.db.set_state("pending_sell_orders_json", '{"QQQUSDT":{"status":"NEW"}}')
    assert engine._ensure_breaker_core_liquidated(DAY)["action"] == "BREAKER_CORE_EMPTY"
    assert engine.db.get_state("breaker_core_done") == "0"
    assert engine.db.get_state(KEY) == SWITCH and not engine.notifier.messages


def test_p1_07_legacy_trail_dust_atomic_cleanup(tmp_path, broker):
    eng = trail.make_engine(tmp_path / "dust.db")
    eng.broker = broker
    eng.db.open_new_position(trail.position(qty=OLD, cur_sl=98))
    broker.get_book_ticker.return_value = (98, 98.01)
    broker._get_funding_symbol_balance = Mock(return_value=balance(FREE))
    broker._place_equity_order = Mock(return_value="trail")
    broker._poll_order_detail.return_value = ("NEW", SOLD, 98)
    trail.post_close(eng, [trail.bar(i) for i in range(220)])
    with eng.db._connect() as conn:
        conn.execute("UPDATE positions SET status='OPEN', qty=? WHERE symbol=?", (OLD - SOLD, trail.SYM))
    assert eng.db.get_open_positions()[trail.SYM].qty > 1e-8
    broker._poll_order_detail.return_value = ("FILLED", SOLD, 98)
    broker._get_funding_symbol_balance.return_value = balance(FREE - Decimal(str(SOLD)))
    trail.inject_failure(eng.db, "AFTER UPDATE ON positions WHEN NEW.status='CLOSED'")
    assert trail.SYM in eng._reconcile_pending_sell_orders()
    assert trail.SYM in eng.db.get_open_positions()
    trail.remove_failure(eng.db)
    assert not eng._reconcile_pending_sell_orders()
    assert not eng.db.get_open_positions()
    ledger(eng.db, SOLD)


@pytest.mark.parametrize("cap", ["wallet", "retry", "notional", "cash"])
def test_p2_02_large_wire_never_rounds_up(broker, cap):
    ceiling = Decimal("67108864.00000019")
    assert Decimal(str(float(ceiling))) > ceiling
    replies = [DENIED, OK] if cap == "retry" else [OK]
    orders = http_replay(broker, replies)
    broker._poll_order_detail.return_value = ("FILLED", float(ceiling), 100)
    if cap in ("wallet", "retry"):
        reads = ([balance(70000000)] if cap == "retry" else []) + [balance(ceiling)]
        broker._get_funding_symbol_balance = Mock(side_effect=reads)
        broker.close_position_protective(CORE, 70000000, SPEC)
    else:
        broker._get_funding_symbol_balance = Mock(return_value=balance(0))
        budget = ({"max_notional_budget": ceiling * 100} if cap == "notional"
                  else {"max_cash_budget": ceiling * 100 / Decimal("0.9995")})
        broker.open_position_with_protection(CORE, "CORE", 67108865, 0, SPEC, 0, 0, **budget)
    assert len(orders) == len(replies)
    assert Decimal(orders[-1]["quantity"]) == ceiling


def test_p2_03_bear_exits_despite_snapshot_failure(engine, broker):
    holding(engine, OLD)
    broker.get_exchange_positions = Mock(return_value={CORE: {"qty": float(FREE)}})
    broker.get_account_snapshot.side_effect = TimeoutError("账户快照故障")
    broker._get_funding_symbol_balance = Mock(return_value=balance(FREE))
    orders = http_replay(broker, [OK])
    broker._poll_order_detail.return_value = ("FILLED", SOLD, 676.14)
    res = engine.run_market_open(exec_date_override=DAY)
    assert broker.get_account_snapshot.called and res["halted_untrusted"]
    assert res["core_rebalance"]["fully_closed"] and not engine.db.get_open_positions()
    assert [(o["symbol"], o["quantity"]) for o in orders] == [("QQQ", "8.61721912")]
    assert engine.db.get_state(KEY) == SWITCH
    ledger(engine.db, SOLD)


@pytest.mark.parametrize("qty", [5, 10, 15])
@pytest.mark.parametrize("pre", [MISSING, None])
def test_s3_missing_pre_balance_no_inventory_credit(engine, broker, tmp_path, caplog, qty, pre):
    holding(engine)
    engine.settings["execution"]["entry_slippage_pct"] = 0
    broker._get_funding_symbol_balance = Mock(side_effect=[pre, balance(10)])
    broker._place_equity_order = Mock(return_value="buy")
    broker._poll_order_detail.return_value = ("NEW", 0, 0)
    assert engine._buy_core_position(qty * 100, DAY, "存量保护", SPEC) is None
    broker._get_funding_symbol_balance.assert_called_once_with(CORE, fast=True)
    assert "跳过钱包差额补记" in caplog.text
    assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == [qty]
    key, = engine._get_pending_buy_orders()
    assert engine.db.get_open_positions()[CORE].qty == 10
    assert not engine._can_submit_new_buy() and not trail.opening_fills(engine.db)
    broker._poll_order_detail.return_value = ("CANCELED", 0, 0)
    for i in range(2):
        restarted, _, db = _make_engine(tmp_path, broker)
        assert restarted._reconcile_pending_buy_orders()["resolved"] == ([key] if not i else [])
        assert db.get_open_positions()[CORE].qty == 10 and not trail.opening_fills(db)
        assert not restarted._get_pending_buy_orders() and restarted._can_submit_new_buy()


def test_s3_market_open_missing_inventory_between_legs(engine, broker, tmp_path, monkeypatch):
    # 走完整开盘编排，所有行情、资金与委托均为离线回放。
    monkeypatch.setattr(runner, "is_us_settlement_blackout_now", lambda: False)
    engine.mode = "live"
    _set_macro(engine.db, 2)
    holding(engine)
    broker.get_account_snapshot.return_value = _snap(2600, 1600, notional=1000)
    broker.get_exchange_positions = Mock(return_value={CORE: {"qty": 10}})
    broker._get_funding_symbol_balance = Mock(side_effect=[MISSING, balance(14)])
    broker._place_equity_order = Mock(side_effect=["first", "second"])
    broker._poll_order_detail.side_effect = [("CANCELED", 4, 100)] * 2 + [("CANCELED", 0, 0)] * 2
    result = engine.run_market_open(exec_date_override=DAY)
    assert result["core_rebalance"]["qty"] == 4, result
    assert broker._place_equity_order.call_count == 2
    assert broker._place_equity_order.call_args_list[0].kwargs["qty"] > 14
    broker._get_funding_symbol_balance.assert_called_once_with(CORE, fast=True)
    for _ in range(2):
        restarted, _, db = _make_engine(tmp_path, broker)
        assert not restarted._reconcile_pending_buy_orders()["still_pending"]
        assert db.get_open_positions()[CORE].qty == 14 and trail.opening_fills(db) == [4]


def prepare_five_share_buy(engine, broker, monkeypatch, eng):
    engine.settings["execution"].update(entry_slippage_pct=0, entry_retry_slippage_pct=0)
    broker.get_exchange_positions = Mock(return_value={})
    broker.get_account_snapshot.return_value = _snap(2000, 2000)
    broker._get_funding_symbol_balance = Mock(return_value=balance(0))
    if eng == "CORE":
        return lambda: engine._buy_core_position(500, DAY, "核卫买入", SPEC)
    engine.strategy_cfg.update(enable_b=True, cap_b=1)
    broker.get_24h_quote_volumes.return_value = {trail.SYM: 1e9}
    signal = SignalCandidate("2026-12-29", trail.SYM, trail.CFG.cn_name, trail.CFG.category,
                             eng, 100, 92, 4, 4, 0.3)
    engine.db.save_pending_signals([signal], DAY, approval_status="AUTO")
    monkeypatch.setattr(runner, "compute_order_plan", lambda **kw: OrderPlan(
        True, trail.SYM, eng, qty=5, initial_sl=92, target_notional=500,
    ))
    return lambda: engine.run_market_open(exec_date_override=DAY)


@pytest.mark.parametrize("eng", ["CORE", "B"])
@pytest.mark.parametrize("legs,credited", [(1, 0), (2, 4), (1, 5), (2, 5)])
def test_s3_flatten_during_buy(engine, broker, tmp_path, monkeypatch, eng, legs, credited):
    buy = prepare_five_share_buy(engine, broker, monkeypatch, eng)
    sym = CORE if eng == "CORE" else trail.SYM
    waiting, resume = Event(), Event()
    wallet_qty = 0
    buys, sells = [], {}
    broker.get_exchange_positions.side_effect = lambda: {sym: {"qty": wallet_qty}} if wallet_qty else {}
    broker._get_funding_symbol_balance.side_effect = lambda *a, **kw: balance(wallet_qty)
    broker._lookup_order_in_history = Mock(return_value=None)

    def submit(**kw):
        nonlocal wallet_qty
        assert not engine._op_lock._is_owned()
        if kw["side"] == "BUY":
            buys.append(kw["qty"])
            return f"buy-{len(buys)}"
        if kw["time_in_force"] == "GTC":
            return "tp"  # 未成交，保护性卖出前撤销
        oid = f"sell-{len(sells)}"
        sells[oid] = float(kw["qty"])
        wallet_qty -= sells[oid]
        return oid

    def poll(oid, timeout_sec):
        nonlocal wallet_qty
        if oid in sells:
            return "FILLED", sells[oid], 100
        if legs == 2 and oid == "buy-1":
            wallet_qty = 4
            return "CANCELED", 4, 100
        last = 5 if legs == 1 else 1
        if timeout_sec == 0.5:  # 全平线程撤查，尚未取得买入线程持有的标的锁
            return ("FILLED", last, 100) if credited == 5 else ("NEW", 0, 0)
        wallet_qty = credited
        waiting.set()
        assert resume.wait(10)
        wallet_qty += 5 - credited
        return "FILLED", last, 100

    broker._place_equity_order = Mock(side_effect=submit)
    broker._poll_order_detail.side_effect = poll
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(buy)
        try:
            assert waiting.wait(5), future.result(timeout=1)
            engine.flatten_all_positions()
            rec, = engine._get_pending_buy_orders().values()
            assert rec.get("late_closed_qty", 0) == credited
            assert wallet_qty == 0
        finally:
            resume.set()
        future.result(timeout=10)
    assert buys == ([5] if legs == 1 else [5, 1])
    expected = [4, 1] if credited == 4 else [5]
    assert list(sells.values()) == expected and wallet_qty == 0
    for _ in range(2):
        restarted, _, db = _make_engine(tmp_path, broker)
        assert not restarted._reconcile_pending_buy_orders()["still_pending"]
        assert not restarted._get_pending_buy_orders() and not restarted._get_pending_sell_orders()
        assert not db.get_open_positions() and trail.opening_fills(db) == [5]
        with db._connect() as conn:
            rows = conn.execute("SELECT * FROM execution_fills WHERE side='CLOSE' ORDER BY rowid").fetchall()
            assert [r["qty"] for r in rows] == expected
            assert all(r["category"] == "MANUAL_EXIT" for r in rows)
            if credited < 5:
                assert rows[-1]["idempotency_key"].startswith(f"US_LATE_CLOSE:{sym}:{DAY}:")
                assert rows[-1]["note"] == "全平期间晚到买入保护性反手平仓"


@pytest.mark.parametrize("eng", ["CORE", "B"])
@pytest.mark.parametrize("error", [reject(), TimeoutError("超时"), reject(status=502), reject(status=None)])
def test_s3_second_submit_crash_recovery(engine, broker, tmp_path, monkeypatch, eng, error):
    buy = prepare_five_share_buy(engine, broker, monkeypatch, eng)
    sym = CORE if eng == "CORE" else trail.SYM
    rejected = getattr(error, "http_status", None) == 400
    broker._place_equity_order = Mock(side_effect=["first", error, "tp"])
    broker._poll_order_detail.return_value = ("CANCELED", 4, 100)
    broker._lookup_order_by_client_id_in_history = Mock(return_value=None)
    trail.inject_failure(engine.db, "BEFORE INSERT ON execution_fills")
    if eng == "CORE":
        with pytest.raises(sqlite3.IntegrityError, match="injected"):
            buy()
    else:
        assert "injected" in buy()["skipped"][0]["reason"]
    trail.remove_failure(engine.db)
    assert not engine.db.get_open_positions() and not trail.opening_fills(engine.db)
    assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list if c.kwargs["side"] == "BUY"] == [5, 1]
    rec, = engine._get_pending_buy_orders().values()
    assert not rec["order_id"] and rec["prior_filled_qty"] == 4 and rec["leg_qty"] == 1
    assert bool(rec.get("rejected_unsubmitted")) == rejected
    assert rec["status"] == ("REJECTED" if rejected else "SUBMIT_UNKNOWN")
    assert rec["qty"] == (0 if rejected else 1)
    for _ in range(2):
        restarted, _, db = _make_engine(tmp_path, broker)
        restarted._reconcile_pending_buy_orders()
        assert db.get_open_positions()[sym].qty == 4
        with db._connect() as conn:
            rows = conn.execute("SELECT side, qty, category FROM execution_fills").fetchall()
            assert [tuple(r) for r in rows] == [("OPEN", 4, "CORE" if eng == "CORE" else "ENTRY")]
        assert restarted._reserved_buy_notional() == (0 if rejected else 100)
        assert restarted._can_submit_new_buy() == rejected
        if rejected:
            assert not restarted._get_pending_buy_orders()
            broker._lookup_order_by_client_id_in_history.assert_not_called()
        else:
            pending, = restarted._get_pending_buy_orders().values()
            assert pending["status"] == "UNKNOWN" and not pending.get("rejected_unsubmitted")
            assert broker._lookup_order_by_client_id_in_history.called


def latch_breaker(eng, target_mult=0):
    eng.core_cfg["breaker_core_target_mult"] = target_mult
    eng.db.set_states_atomic({"paused": "1", "breaker_latched": "1", "breaker_core_done": "0"})


@pytest.mark.parametrize("path", ["normal", "trail", "flatten", "flatten_a", "breaker"])
@pytest.mark.parametrize("first", [0, 4, 9.98, None], ids=["NEW-0", "NEW-4", "NEW-full", "immediate"])
def test_s3_locked_remainder_survives_terminal_and_watchdog(engine, broker, tmp_path, path, first):
    sym = trail.SYM if path in ("trail", "flatten_a") else CORE
    if path == "trail":
        engine = trail.make_engine(tmp_path / "locked.db")
        engine.broker = broker
    engine.db.open_new_position(trail.position(symbol=sym, engine="A" if sym == trail.SYM else "CORE",
                                              entry_price=100, qty=10))
    broker.get_exchange_positions = Mock(return_value={sym: {"qty": 10}})
    broker._get_funding_symbol_balance = Mock(return_value=balance("9.98", "0.02"))
    broker._place_equity_order = Mock(return_value="sell")
    broker._poll_order_detail.return_value = ("NEW", first, 100) if first is not None else ("FILLED", 9.98, 100)
    if path == "normal":
        engine._sell_core_position(10, DAY, "常规清仓", SPEC)
    elif path == "breaker":
        latch_breaker(engine)
        engine._ensure_breaker_core_liquidated(DAY)
    elif path in ("flatten", "flatten_a"):
        engine.flatten_all_positions()
    else:
        trail.post_close(engine, [trail.bar(i, o=120, h=124, low=116, c=120) for i in range(220)])
    assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == [Decimal("9.98")]
    broker.get_exchange_positions.return_value = {sym: {"qty": 0.02}}
    broker._get_funding_symbol_balance.return_value = balance(0, "0.02")
    if first is not None:
        rec = engine._get_pending_sell_orders()[sym]
        assert rec["recorded_filled_qty"] == first and rec["protect_remainder"] is True
        broker._poll_order_detail.return_value = ("FILLED", 9.98, 100)
        reads = broker._get_funding_symbol_balance.call_count
        assert not engine._reconcile_pending_sell_orders()
        assert broker._get_funding_symbol_balance.call_count == reads
    for _ in range(2):
        wd = engine.run_watchdog(skip_yield_sync=True)
        assert not wd.get("error") and not wd["orphans"] and not wd["closed"]
        assert engine.db.get_open_positions()[sym].qty == 0.02
        assert not engine._get_pending_sell_orders()
        if path == "breaker":
            assert engine.db.get_state("breaker_core_done") == "0"
    assert broker._place_equity_order.call_count == 1
    with engine.db._connect() as conn:
        for table in ("trade_history", "execution_fills"):
            assert conn.execute(f"SELECT SUM(qty) FROM {table}").fetchone()[0] == pytest.approx(9.98)


@pytest.mark.parametrize("first", [0, 9.98])
@pytest.mark.parametrize("locked", [True, False])
def test_s3_terminal_verifies_unprotected_dust_once_outside_lock(engine, broker, first, locked):
    holding(engine)
    broker._get_funding_symbol_balance = Mock(return_value=balance("9.98"))
    broker._place_equity_order = Mock(return_value="pending")
    broker._poll_order_detail.return_value = ("NEW", first, 100)
    engine._sell_core_position(10, DAY, "常规清仓", SPEC)
    assert not engine._get_pending_sell_orders()[CORE]["protect_remainder"]

    def check(sym, fast):
        assert not engine._op_lock._is_owned()
        return balance(0, "0.02" if locked else 0)

    broker._get_funding_symbol_balance = Mock(side_effect=check)
    broker._poll_order_detail.return_value = ("FILLED", 9.98, 100)
    assert not engine._reconcile_pending_sell_orders()
    broker._get_funding_symbol_balance.assert_called_once_with(CORE, fast=True)
    assert bool(engine.db.get_open_positions()) == locked
    if locked:
        assert engine.db.get_open_positions()[CORE].qty == 0.02


def test_s3_qqq_own_lock_does_not_protect_rounding_dust(engine, broker):
    holding(engine, OLD)
    broker._get_funding_symbol_balance = Mock(side_effect=[balance(FREE), balance("0.000000006", SOLD)])
    broker._place_equity_order = Mock(return_value="pending")
    broker._poll_order_detail.return_value = ("NEW", 0, 0)
    engine._sell_core_position(OLD, DAY, "核卫清零", SPEC)
    assert not engine._get_pending_sell_orders()[CORE]["protect_remainder"]
    broker._poll_order_detail.return_value = ("FILLED", SOLD, 676.14)
    broker.get_exchange_positions = Mock(return_value={})
    for _ in range(2):
        assert not engine.run_watchdog(skip_yield_sync=True)["orphans"]
        assert not engine.db.get_open_positions() and not engine._get_pending_sell_orders()
    assert broker._get_funding_symbol_balance.call_args_list == [call(CORE, fast=True)] * 2
    assert broker._place_equity_order.call_count == 1
    ledger(engine.db, SOLD)


@pytest.mark.parametrize("first", [0, 5])
def test_s3_breaker_half_pending_restart(engine, broker, tmp_path, first):
    holding(engine)
    latch_breaker(engine, 0.5)
    broker._get_funding_symbol_balance = Mock(return_value=balance(10))
    broker._place_equity_order = Mock(return_value="half")
    broker._poll_order_detail.return_value = ("NEW", first, 100)
    engine._ensure_breaker_core_liquidated(DAY)
    assert engine.db.get_state("breaker_core_target_qty") == "5.000000000"
    assert engine.db.get_state("breaker_core_done") == "0" and CORE in engine._get_pending_sell_orders()
    restarted, _, db = _make_engine(tmp_path, broker, engine.settings)
    broker._poll_order_detail.return_value = ("FILLED", 5, 100)
    broker.get_exchange_positions = Mock(return_value={CORE: {"qty": 5}})
    for _ in range(2):
        assert not restarted.run_watchdog(skip_yield_sync=True)["orphans"]
        assert db.get_open_positions()[CORE].qty == 5 and not restarted._get_pending_sell_orders()
        assert db.get_state("breaker_core_done") == "1" and db.get_state("breaker_core_target_qty") == ""
    assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == [5]
    ledger(db, 5)


def test_s3_breaker_half_partial_then_sell_only_gap(engine, broker):
    holding(engine)
    latch_breaker(engine, 0.5)
    broker._get_funding_symbol_balance = Mock(side_effect=[balance(10), balance(8), balance(8)])
    # 首档撤单成交两股，二档报价暂时不可用，下一轮只补足剩余三股。
    broker.get_book_ticker.side_effect = [(100, 100), (100, 100), TimeoutError("二档报价不可用")]
    broker._place_equity_order = Mock(side_effect=["partial", "rest"])
    broker._poll_order_detail.return_value = ("CANCELED", 2, 100)
    assert engine._ensure_breaker_core_liquidated(DAY)["remaining_qty"] == 8
    assert engine.db.get_state("breaker_core_target_qty") == "5.000000000"
    assert engine.db.get_state("breaker_core_done") == "0"
    broker.get_book_ticker.side_effect = None
    broker.get_exchange_positions = Mock(return_value={CORE: {"qty": 8}})
    broker._poll_order_detail.return_value = ("FILLED", 3, 100)
    engine.run_watchdog(skip_yield_sync=True)
    assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == [5, 3]
    assert engine.db.get_open_positions()[CORE].qty == 5
    assert engine.db.get_state("breaker_core_done") == "1" and engine.db.get_state("breaker_core_target_qty") == ""


def test_s3_breaker_resume_reanchors(engine, broker):
    holding(engine)
    latch_breaker(engine, 0.5)
    engine.db.set_state("breaker_core_target_qty", "NaN")
    assert engine._ensure_breaker_core_liquidated(DAY, dry_run=True)["sell_qty"] == 5
    assert engine.db.get_state("breaker_core_target_qty") == "NaN"
    broker._get_funding_symbol_balance = Mock(side_effect=[balance(10), balance(20)])
    broker._place_equity_order = Mock(side_effect=[reject(400001), "next"])
    engine._ensure_breaker_core_liquidated(DAY)
    assert engine.db.get_state("breaker_core_target_qty") == "5.000000000"
    engine.notifier.answer_callback_query = Mock()
    engine.db.set_state("pending_resume_json", json.dumps({"token": "ok", "expires_at": 4102444800}))
    assert engine.handle_telegram_update({"callback_query": {"data": "RESUME_CONFIRM:ok"}}) == "RESUMED"
    assert engine.db.get_state("breaker_core_target_qty") == ""
    engine.db.mark_position_closed(CORE)
    holding(engine, 20)
    broker._poll_order_detail.return_value = ("NEW", 10, 100)
    nav = engine._sync_nav_status(notify_flows=False)
    engine.db.set_state("resume_probation_anchor_nav", str(nav.nav * 2))
    assert engine._check_probation_relatch(nav, DAY)
    assert engine.db.get_state("breaker_core_target_qty") == "10.000000000"
    assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == [5, 10]


@pytest.mark.parametrize("mock_poll,buy_qty", [
    (False, "67108864.00000019"), (True, "67108864.00000019"), (False, "67108865"),
])
def test_s3_large_native_tp_decimal_wire(broker, mock_poll, buy_qty):
    raw = "67108864.00000019"
    broker._get_funding_symbol_balance = Mock(return_value=balance(0))
    if mock_poll:
        broker._poll_order_detail.return_value = ("FILLED", float(raw), 100)
        replies = [OK, OK]
    else:
        del broker._poll_order_detail
        replies = [OK, (200, {"status": "FILLED", "filledQty": raw, "avgFilledPrice": "100"}), OK]
    orders = http_replay(broker, replies)
    res = broker.open_position_with_protection(CORE, "B", Decimal(buy_qty), 90, SPEC, 0, 0)
    assert res.success and res.avg_price == 100
    assert [(o["side"], o["quantity"]) for o in orders] == [("BUY", buy_qty), ("SELL", raw)]
    assert float(orders[-1]["price"]) == round(res.avg_price + 2.5 * (res.avg_price - 90), 2)
    assert not broker._last_polled_fill_decimal


def test_s3_atomic_reverse_fill_rolls_back_and_replays_once(engine):
    pos = trail.position(qty=5, engine="B", entry_price=100, entry_date=DAY)
    key = engine._upsert_pending_buy_order({
        "client_order_id": "late", "engine": "B", "symbol": pos.symbol, "exec_date": DAY, "qty": 5,
    })

    def book():
        engine.db.apply_initial_buy_fill_atomic(
            pos, key, None, "buy", 100, 0.25, "晚到买入", 0,
            reverse_sell={"qty": 5, "price": 99, "expected_price": 100, "fee": 0.2475, "note": "反手平仓"},
        )

    trail.inject_failure(engine.db, "BEFORE INSERT ON execution_fills WHEN NEW.side='CLOSE'")
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        book()
    assert key in engine._get_pending_buy_orders() and not trail.opening_fills(engine.db)
    trail.remove_failure(engine.db)
    book()
    book()
    assert not engine._get_pending_buy_orders() and not engine.db.get_open_positions()
    with engine.db._connect() as conn:
        assert [tuple(r) for r in conn.execute(
            "SELECT side, qty, category, idempotency_key FROM execution_fills ORDER BY id"
        )] == [("OPEN", 5, "ENTRY", f"US_INITIAL:{pos.symbol}:{DAY}:late"),
               ("CLOSE", 5, "MANUAL_EXIT", f"US_LATE_CLOSE:{pos.symbol}:{DAY}:late")]


def test_s3_poll_cache_bounded_max_without_init():
    ad = equity.BinanceEquitySpotAdapter.__new__(equity.BinanceEquitySpotAdapter)
    ad._signed_request = Mock(return_value={"status": "FILLED", "filledQty": "1", "avgPrice": "100"})
    for index in range(64):
        assert ad._poll_order_detail(str(index)) == ("FILLED", 1.0, 100.0)
    ad._signed_request.side_effect = [
        {"status": "NEW", "filledQty": "67108864.00000019", "avgPrice": "100"},
        {"status": "FILLED", "filledQty": "67108864.000000189", "avgPrice": "100"},
    ]
    st, fq, px = ad._poll_order_detail("final")
    assert (st, fq, px) == ("FILLED", float("67108864.00000019"), 100.0)
    assert isinstance(fq, float)
    cache = ad._last_polled_fill_decimal
    assert len(cache) == 64 and "0" not in cache and cache["final"] == Decimal("67108864.00000019")


@pytest.mark.parametrize("path", ["normal", "flatten", "trail", "breaker"])
def test_s4_999_pct_fill_triggers_lock_protection(engine, broker, tmp_path, path):
    sym = trail.SYM if path == "trail" else CORE
    if path == "trail":
        engine = trail.make_engine(tmp_path / "trail.db")
        engine.broker = broker
        engine.db.open_new_position(trail.position(entry_price=100, qty=10))
    else:
        holding(engine)
    broker._fetch_wallet_rows = Mock(side_effect=lambda: [
        dict(asset="EQ_" + sym.removesuffix("USDT"), free="0", locked="0.01")
        if broker._poll_order_detail.called else dict(asset="EQ_QQQ", free="10")
    ])
    broker._get_funding_symbol_balance = Mock(side_effect=[balance(10), balance(0, "0.01")])
    broker._place_equity_order = Mock(return_value="sell")
    broker._poll_order_detail.return_value = ("CANCELED", 9.99, 100)
    if path == "normal":
        engine._sell_core_position(10, DAY, "常规清仓", SPEC)
    elif path == "flatten":
        engine.flatten_all_positions()
    elif path == "trail":
        trail.post_close(engine, [trail.bar(i, o=120, h=124, low=116, c=120) for i in range(220)])
    else:
        latch_breaker(engine)
        engine._ensure_breaker_core_liquidated(DAY)
    assert broker._get_funding_symbol_balance.call_args_list == [call(sym, fast=True)] * 2
    assert engine.db.get_open_positions()[sym].qty == 0.01
    for _ in range(2):
        wd = engine.run_watchdog(skip_yield_sync=True)
        assert not wd.get("error") and not wd["orphans"] and not wd["closed"]
        assert engine.db.get_open_positions()[sym].qty == 0.01
        if path == "breaker":
            assert engine.db.get_state("breaker_core_done") == "0"
    assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == [10]
    assert not engine._get_pending_sell_orders()
    ledger(engine.db, 9.99)


@pytest.mark.parametrize("field", ["locked", "freeze"])
def test_s4_sub_50c_locked_remainder_retained_in_positions(engine, broker, field):
    holding(engine, 0.004)
    latch_breaker(engine)
    broker._fetch_wallet_rows = Mock(return_value=[
        {"asset": "EQ_QQQ", "free": "0", field: "0.004"},
        {"asset": "EQ_NVDA", "free": "0.000000006"},
        {"asset": "EQ_AAPL", "free": "0.004"},
    ])
    broker._place_equity_order = Mock()
    positions = broker.get_exchange_positions()
    assert set(positions) == {CORE}
    assert positions[CORE]["qty"] == 0.004 and positions[CORE]["notional"] == 0.40
    for _ in range(2):
        wd = engine.run_watchdog(skip_yield_sync=True)
        assert not wd.get("error") and not wd["closed"] and not wd["orphans"]
        assert engine.db.get_open_positions()[CORE].qty == 0.004
        assert engine.db.get_state("breaker_core_done") == "0"
    broker._place_equity_order.assert_not_called()
    # 分行的锁定与冻结量都未越界，合计超过 1e-7 时必须保留。
    broker._fetch_wallet_rows.return_value = [
        dict(asset="EQ_QQQ", free="0.00399988", locked="0.00000006"),
        dict(asset="EQ_QQQ", free="0", freeze="0.00000006"),
    ]
    assert broker.get_exchange_positions()[CORE]["qty"] == pytest.approx(0.004)


@pytest.mark.parametrize("qty,filled,px,remaining", [(10, 9.98, 250, 0.02), (0.7, 0.65, 100, 0.05)])
def test_s4_engine_a_decimal_close_guard(tmp_path, broker, qty, filled, px, remaining):
    engine = trail.make_engine(tmp_path / "guard.db")
    engine.broker = broker
    engine.db.open_new_position(trail.position(qty=qty, entry_price=px + 10, cur_sl=px + 2))
    broker.get_book_ticker.return_value = (px, px)
    broker._get_funding_symbol_balance = Mock(side_effect=[balance(filled, remaining), balance(remaining)])
    broker._place_equity_order = Mock(side_effect=["partial", "rest"])
    broker._poll_order_detail.side_effect = [("FILLED", filled, px), ("FILLED", remaining, px)]
    first, = engine.run_client_sl_guard(force_session_open=True)["triggered"]
    assert first["filled_qty"] == filled and not first["fully_closed"]
    assert engine.db.get_open_positions()[trail.SYM].qty == remaining
    last, = engine.run_client_sl_guard(force_session_open=True)["triggered"]
    assert last["filled_qty"] == remaining and last["fully_closed"]
    assert not engine.db.get_open_positions() and not engine._get_pending_sell_orders()
    assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == [
        Decimal(str(filled)), Decimal(str(remaining)),
    ]
    assert broker._get_funding_symbol_balance.call_count == 2


@pytest.mark.parametrize("eng", ["CORE", "B"])
@pytest.mark.parametrize("crash", [False, True])
def test_s4_late_buy_waits_for_inflight_flatten_and_recovers_reverse_fill(
    engine, broker, tmp_path, monkeypatch, eng, crash,
):
    buy = prepare_five_share_buy(engine, broker, monkeypatch, eng)
    sym = CORE if eng == "CORE" else trail.SYM
    second_leg, flattened, waiting, released = Event(), Event(), Event(), Event()
    wallet_qty = 0
    buys, sells = [], {}
    broker.get_exchange_positions.side_effect = lambda: {sym: {"qty": wallet_qty}} if wallet_qty else {}
    broker._get_funding_symbol_balance.side_effect = lambda *a, **kw: balance(wallet_qty)
    broker._lookup_order_in_history = Mock(return_value=None)

    def submit(**kw):
        nonlocal wallet_qty
        assert not engine._op_lock._is_owned()
        if kw["side"] == "BUY":
            buys.append(kw["qty"])
            return f"buy-{len(buys)}"
        if kw["time_in_force"] == "GTC":
            return "tp"
        oid = f"sell-{len(sells)}"
        sells[oid] = float(kw["qty"])
        wallet_qty -= sells[oid]
        return oid

    def poll(oid, timeout_sec):
        nonlocal wallet_qty
        if oid in sells:
            return "FILLED", sells[oid], 100
        if oid == "buy-1":
            wallet_qty = 4
            return "CANCELED", 4, 100
        assert oid == "buy-2"
        if not second_leg.is_set():
            second_leg.set()
            assert flattened.wait(5)
            wallet_qty += 1
        elif not flattened.is_set():  # 全平撤查时二档仍在途
            return "NEW", 0, 0
        return "FILLED", 1, 100

    end_exit = engine._end_symbol_exit

    def finish_exit(symbol):
        if not flattened.is_set():
            # 全平已入账 4 股，仍持有退出权时放行二档。
            assert wallet_qty == 0 and symbol in engine._active_exit_syms
            flattened.set()
            try:
                assert waiting.wait(5)
            finally:
                end_exit(symbol)
                released.set()
        else:
            end_exit(symbol)

    def wait_for_exit(seconds):
        if seconds == 0.02:
            assert not engine._op_lock._is_owned()
            waiting.set()
            assert released.wait(5)

    monkeypatch.setattr(runner.time, "sleep", wait_for_exit)
    engine._end_symbol_exit = finish_exit
    broker._place_equity_order = Mock(side_effect=submit)
    broker._poll_order_detail.side_effect = poll
    if crash:
        trail.inject_failure(engine.db, "BEFORE INSERT ON execution_fills WHEN NEW.idempotency_key GLOB 'US_LATE_CLOSE:*'")
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(buy)
        assert second_leg.wait(5), future.result(timeout=1)
        key, = engine._get_pending_buy_orders()
        flatten = engine.flatten_all_positions()
        assert [row["qty"] for row in flatten["closed"]] == [4]
        # 全平快照必须如实报告仍在途的二档买单，待买入线程自行收尾。
        assert flatten["failed"] == flatten["pending_orders"]
        assert [row["order_id"] for row in flatten["pending_orders"]] == ["buy-2"]
        if crash and eng == "CORE":
            with pytest.raises(sqlite3.IntegrityError, match="injected"):
                future.result(timeout=10)
        else:
            result = future.result(timeout=10)
            if crash:
                assert "injected" in result["skipped"][0]["reason"]
    assert waiting.is_set() and released.is_set() and not engine._active_exit_syms
    assert buys == [5, 1] and list(sells.values()) == [4, 1] and wallet_qty == 0
    idem = f"US_LATE_CLOSE:{sym}:{DAY}:{key}"
    if crash:
        pending = engine._get_pending_buy_orders()
        assert pending[key]["late_closed_qty"] == 5
        assert pending[key]["pending_reverse_sell"] == {
            "idempotency_key": idem, "trade_date": DAY, "engine": eng, "qty": 1,
            "price": 100, "expected_price": 100, "fee": engine._estimate_leg_fee(100),
            "note": "全平期间晚到买入保护性反手平仓",
        }
        assert not trail.opening_fills(engine.db) and not engine.db.get_open_positions()
        # 同一个触发器也必须让恢复事务整体回滚，未决快照可再次重放。
        with pytest.raises(sqlite3.IntegrityError, match="injected"):
            engine._reconcile_pending_buy_orders()
        assert engine._get_pending_buy_orders() == pending and not trail.opening_fills(engine.db)
        with engine.db._connect() as conn:
            assert [tuple(r) for r in conn.execute("SELECT side, qty FROM execution_fills")] == [("CLOSE", 4)]
        trail.remove_failure(engine.db)
    else:
        assert not engine._get_pending_buy_orders() and trail.opening_fills(engine.db) == [5]
    for attempt in range(2):
        restarted, _, db = _make_engine(tmp_path, broker)
        result = restarted._reconcile_pending_buy_orders()
        assert result["resolved"] == ([key] if crash and attempt == 0 else [])
        assert not result["still_pending"] and not restarted._get_pending_buy_orders()
        assert not restarted._get_pending_sell_orders() and not db.get_open_positions()
        assert trail.opening_fills(db) == [5]
        with db._connect() as conn:
            rows = conn.execute("SELECT * FROM execution_fills WHERE side='CLOSE' ORDER BY id").fetchall()
            assert [r["qty"] for r in rows] == [4, 1]
            assert all(r["category"] == "MANUAL_EXIT" for r in rows)
            assert (rows[-1]["idempotency_key"], rows[-1]["trade_date"], rows[-1]["engine"]) == (idem, DAY, eng)
    assert list(sells.values()) == [4, 1] and wallet_qty == 0


@pytest.mark.parametrize("raw", ["", '{"QQQUSDT":{}}', "{"])
def test_s4_late_buy_wait_bound_and_pending_sell_veto(engine, broker, monkeypatch, raw):
    engine._active_exit_syms.add(CORE)
    engine.db.set_state("pending_sell_orders_json", raw)
    pos = trail.position(symbol=CORE, engine="CORE", qty=1, entry_date=DAY)
    clock = Mock(wraps=runner.time)
    elapsed = 0.0

    def advance(seconds):
        nonlocal elapsed
        assert not engine._op_lock._is_owned() and 0 < seconds <= 0.02
        elapsed += seconds

    clock.monotonic.side_effect = lambda: elapsed
    clock.sleep.side_effect = advance
    monkeypatch.setattr(runner, "time", clock)
    broker._place_equity_order = Mock()
    assert engine._close_late_buy(pos, SPEC, 0, "", None, "buy") == (0, 1)
    assert elapsed == (0 if raw else 1.0)
    assert clock.sleep.call_count == (0 if raw else 50)
    assert CORE in engine._active_exit_syms and engine.db.get_open_positions()[CORE].qty == 1
    broker._place_equity_order.assert_not_called()


def test_s4_concurrent_breaker_half_sells_once_and_sends_one_card(engine, broker):
    holding(engine)
    latch_breaker(engine, 0.5)
    _set_macro(engine.db, 2)
    broker.get_exchange_positions = Mock(return_value={CORE: {"qty": 10}})
    broker._get_funding_symbol_balance = Mock(return_value=balance(10))
    broker._poll_order_detail.return_value = ("FILLED", 5, 100)
    selling, second_entered = Event(), Event()
    ensure = engine._ensure_breaker_core_liquidated
    outcomes = []

    def concurrent_ensure(*args, **kwargs):
        assert not engine._op_lock._is_owned()
        if selling.is_set():
            second_entered.set()
        result = ensure(*args, **kwargs)
        outcomes.append(result["action"])
        return result

    def submit(**kw):
        assert engine._breaker_core_lock.locked() and not engine._op_lock._is_owned()
        selling.set()
        assert second_entered.wait(5)
        return "half"

    engine._ensure_breaker_core_liquidated = concurrent_ensure
    engine._notify_manual_earn_advice = Mock(wraps=engine._notify_manual_earn_advice)
    broker._place_equity_order = Mock(side_effect=submit)
    with ThreadPoolExecutor(max_workers=2) as pool:
        opening = pool.submit(engine.run_market_open, exec_date_override=DAY)
        assert selling.wait(5), opening.result(timeout=1)
        wd = pool.submit(engine.run_watchdog, skip_yield_sync=True)
        assert opening.result(timeout=10)["halted"]
        assert not wd.result(timeout=10).get("error")
    assert sorted(outcomes) == ["BREAKER_CORE_ALREADY_DONE", "SELL"]
    assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == [5]
    engine._notify_manual_earn_advice.assert_called_once()
    assert sum("活期资金调拨建议" in m for m in engine.notifier.messages) == 1
    assert engine.db.get_open_positions()[CORE].qty == 5
    assert engine.db.get_state("breaker_core_done") == "1" and engine.db.get_state("breaker_core_target_qty") == ""
    assert not engine._get_pending_sell_orders() and not engine._breaker_core_lock.locked()
    ledger(engine.db, 5)


@pytest.mark.parametrize("crash", [False, True])
def test_s4_reverse_fill_excludes_separately_reconciled_sell_leg(engine, broker, tmp_path, crash):
    pos = trail.position(symbol=CORE, engine="CORE", qty=5, entry_price=100, entry_date=DAY)
    key = engine._upsert_pending_buy_order({
        "client_order_id": "late", "order_id": "buy", "symbol": CORE, "engine": "CORE",
        "exec_date": DAY, "qty": 5, "leg_qty": 5, "limit_price": 100,
    })
    # 反手首档成交 3，末档已成交 1、仍挂 1，最终撤单。
    broker._get_funding_symbol_balance = Mock(side_effect=[balance(5), balance(2), balance(1)])
    broker._place_equity_order = Mock(side_effect=["first", "last"])
    broker._poll_order_detail.side_effect = [("CANCELED", 3, 100), ("NEW", 1, 100)]
    if crash:
        trail.inject_failure(engine.db, "BEFORE INSERT ON execution_fills WHEN NEW.idempotency_key GLOB 'US_LATE_CLOSE:*'")
        with pytest.raises(sqlite3.IntegrityError, match="injected"):
            engine._close_late_buy(pos, SPEC, 0, key, None)
        trail.remove_failure(engine.db)
        rec = engine._get_pending_buy_orders()[key]
        assert rec["late_closed_qty"] == rec["pending_reverse_sell"]["qty"] == 3
        assert engine._get_pending_sell_orders()[CORE]["recorded_filled_qty"] == 0
    else:
        assert engine._close_late_buy(pos, SPEC, 0, key, None) == (4, 1)
        assert engine._get_pending_sell_orders()[CORE]["recorded_filled_qty"] == 1
    broker._poll_order_detail.side_effect = lambda oid, **kw: (
        ("FILLED", 5, 100) if oid == "buy" else ("CANCELED", 1, 100)
    )
    restarted, _, db = _make_engine(tmp_path, broker)
    assert not restarted._reconcile_pending_sell_orders()
    assert not restarted._reconcile_pending_buy_orders()["still_pending"]
    assert db.get_open_positions()[CORE].qty == 1 and trail.opening_fills(db) == [5]
    with db._connect() as conn:
        rows = conn.execute("SELECT qty FROM execution_fills WHERE side='CLOSE' ORDER BY id").fetchall()
        assert [row[0] for row in rows] == ([1, 3] if crash else [4])


@pytest.mark.parametrize("pre", [MISSING, None], ids=["missing", "error"])
@pytest.mark.parametrize("path", ["bear", "breaker", "trail", "flatten"])
@pytest.mark.parametrize("filled", [9.99, 9.99999999, 10], ids=["locked", "one-grid", "full"])
def test_s5_missing_or_error_pre_balance_still_protects_post_sell_lock(engine, broker, tmp_path, pre, path, filled):
    sym = trail.SYM if path == "trail" else CORE
    if path == "trail":
        notifier = engine.notifier
        engine = trail.make_engine(tmp_path / "trail.db")
        engine.broker, engine.notifier = broker, notifier
        engine.db.set_state(KEY, SWITCH)
        engine.db.open_new_position(trail.position(entry_price=100, qty=10))
    else:
        holding(engine)
    if path == "breaker":
        latch_breaker(engine)

    locked = filled == 9.99
    asset = "EQ_" + sym.removesuffix("USDT")
    after = dict(asset=asset, free=0, locked="0.01" if locked else "0")
    broker._fetch_wallet_rows = Mock(side_effect=lambda: [
        after if broker._poll_order_detail.called else dict(asset=asset, free=10)
    ])
    broker._get_funding_symbol_balance = Mock(side_effect=[pre, balance(0, after["locked"])])
    broker._place_equity_order = Mock(return_value="sell")
    broker._poll_order_detail.return_value = ("FILLED" if filled == 10 else "CANCELED", filled, 100)
    if path == "trail":
        trail.post_close(engine, [trail.bar(i, o=120, h=124, low=116, c=120) for i in range(220)])
    elif path == "flatten":
        engine.flatten_all_positions()
    else:
        engine.run_market_open(exec_date_override=DAY)

    def check_position():
        positions = engine.db.get_open_positions()
        if locked:
            assert positions[sym].status == "OPEN" and positions[sym].qty == 0.01
            assert engine.db.get_state(KEY) == SWITCH
            assert not any("活期资金调拨建议" in m for m in engine.notifier.messages)
            if path == "breaker":
                assert engine.db.get_state("breaker_core_done") == "0"
        else:
            assert sym not in positions
        assert not engine._get_pending_sell_orders()

    check_position()
    for _ in range(2):
        wd = engine.run_watchdog(skip_yield_sync=True)
        assert not wd.get("error") and not wd["closed"] and not wd["orphans"]
        check_position()
    assert broker._get_funding_symbol_balance.call_args_list == [call(sym, fast=True)] * (2 if locked else 1)
    assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == [10]
    ledger(engine.db, filled)


@pytest.mark.parametrize("locked,keep", [("0.000000097", False), ("0.000000098", False), ("0.000000099", True)])
def test_s5_cross_row_decimal_lock_aggregation(engine, broker, locked, keep):
    # 等号组的 98e-9 + 2e-9 用浮点累加会略高于 1e-7。
    broker._fetch_wallet_rows = Mock(return_value=[
        dict(asset="EQ_QQQ", free=0.003999899, locked=locked, freeze=None),
        dict(asset="EQ_QQQ", free=0, locked="", freeze="0.000000002"),
        dict(asset="EQ_NVDA", free="0.000000006"),
    ])
    broker._place_equity_order = Mock()
    positions = broker.get_exchange_positions()
    if not keep:
        assert positions == {}
        return
    assert set(positions) == {CORE}
    assert positions[CORE]["qty"] == 0.004 and positions[CORE]["notional"] == 0.40
    holding(engine, 0.004)
    latch_breaker(engine)
    for _ in range(2):
        wd = engine.run_watchdog(skip_yield_sync=True)
        assert not wd.get("error") and not wd["closed"] and not wd["orphans"]
        assert engine.db.get_open_positions()[CORE].qty == 0.004
        assert engine.db.get_state("breaker_core_done") == "0"
    broker._place_equity_order.assert_not_called()


@pytest.mark.parametrize("case", ["immediate", "pending", "zero"])
def test_s5_breaker_half_low_notional_gap_consistent_immediate_and_pending(engine, broker, tmp_path, case):
    clear = case == "zero"
    remaining = 0.02 if clear else 5.01
    engine.db.open_new_position(trail.position(symbol=CORE, engine="CORE", entry_price=100, qty=0.02 if clear else 10))
    latch_breaker(engine, 0.0 if clear else 0.5)
    broker._place_equity_order = Mock(return_value="half")
    broker._fetch_wallet_rows = Mock(return_value=[dict(asset="EQ_QQQ", free=0, locked=str(remaining))])
    broker._get_funding_symbol_balance = Mock(return_value=balance(0 if clear else "4.99", remaining))
    broker._poll_order_detail.return_value = ("NEW", 0, 0) if case == "pending" else ("FILLED", 4.99, 100)
    if clear:
        failure = {}
        assert engine._apply_breaker_core_action(DAY, False, failure_info=failure) is None
        assert failure["code"] == "below_minimum"
    else:
        engine._ensure_breaker_core_liquidated(DAY)
        if case == "pending":
            assert engine.db.get_state("breaker_core_target_qty") == "5.000000000"
            assert engine.db.get_state("breaker_core_done") == "0" and CORE in engine._get_pending_sell_orders()
            engine, _, _ = _make_engine(tmp_path, broker, engine.settings)
            broker._poll_order_detail.return_value = ("FILLED", 4.99, 100)
        else:
            assert engine.db.get_state("breaker_core_done") == "1"
            assert engine.db.get_state("breaker_core_target_qty") == ""

    broker._get_funding_symbol_balance.return_value = balance(0, remaining)
    for _ in range(2):
        wd = engine.run_watchdog(skip_yield_sync=True)
        assert not wd.get("error") and not wd["closed"] and not wd["orphans"]
        assert engine.db.get_open_positions()[CORE].qty == remaining
        assert not engine._get_pending_sell_orders()
        assert engine.db.get_state("breaker_core_done") == ("0" if clear else "1")
        if not clear:
            assert engine.db.get_state("breaker_core_target_qty") == ""
            assert not any("熔断清仓失败" in m for m in engine.notifier.messages)
    if clear:
        broker._place_equity_order.assert_not_called()
    else:
        assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == [Decimal("4.99")]
        ledger(engine.db, 4.99)


@pytest.mark.parametrize("case,qty,px,first,remaining", [
    ("immediate", 0.04, 250, 0.01, 0.03),
    ("restart", 0.04, 250, 0.01, 0.03),
    ("immediate", 0.10, 100, 0.029, 0.071),
    ("restart", 0.10, 100, 0.029, 0.071),
    ("immediate", 0.04, 251, 0.01, 0.03),
    ("restart", 0.04, 251, 0.01, 0.03),
    ("initial", 0.08, 100, 0, 0.08),
    ("zero", 0.02, 100, 0, 0.02),
    ("macro", 0.03, 250, 0, 0.03),
])
def test_s6_breaker_half_never_sweeps_retained_core(engine, broker, tmp_path, case, qty, px, first, remaining):
    engine.settings["execution"]["exit_slippage_pct"] = 0.0
    engine.db.open_new_position(trail.position(symbol=CORE, engine="CORE", entry_price=px, qty=qty))
    broker.get_book_ticker.return_value = (px, px)
    broker.get_last_price.return_value = px
    broker._place_equity_order = Mock(return_value="s6")
    broker._get_funding_symbol_balance = Mock(return_value=balance(qty))
    if case == "macro":
        # 账户净值 10 美元，降档至 5 美元。应卖的 0.01 股不足起卖金额，余仓恰好 5 美元。
        _set_macro(engine.db, 1)
        broker.get_account_snapshot.return_value = _snap(10, 2.5, notional=7.5)
        assert engine._rebalance_core_sweep(DAY, dry_run=True)["sell_qty"] == 0.01
        assert engine._rebalance_core_sweep(DAY, dry_run=False)["action"] == "SELL_SKIPPED"
        assert engine.db.get_open_positions()[CORE].qty == remaining
        broker._place_equity_order.assert_not_called()
        return

    clear = case == "zero"
    latch_breaker(engine, 0.0 if clear else 0.5)
    if clear:
        broker._get_funding_symbol_balance.return_value = balance(0, qty)
        broker._fetch_wallet_rows = Mock(return_value=[dict(asset="EQ_QQQ", free=0, locked=str(qty))])
        failure = {}
        assert engine._apply_breaker_core_action(DAY, False, failure_info=failure) is None
        assert failure["code"] == "below_minimum"
    else:
        broker.get_exchange_positions = Mock(return_value={CORE: {"qty": remaining}})
        terminal = ("CANCELED", first, px)
        broker._poll_order_detail.return_value = ("NEW", 0, 0) if case == "restart" else terminal
        result = engine._ensure_breaker_core_liquidated(DAY)
        if case == "restart":
            assert engine.db.get_state("breaker_core_target_qty") == f"{qty / 2:.9f}"
            assert engine.db.get_state("breaker_core_done") == "0" and CORE in engine._get_pending_sell_orders()
            assert engine.db.get_open_positions()[CORE].qty == qty
            engine, _, _ = _make_engine(tmp_path, broker, engine.settings)
            broker._poll_order_detail.return_value = terminal
        else:
            assert result["action"] == ("SELL" if first else "BREAKER_CORE_TARGET_MET")
            assert engine.db.get_state("breaker_core_done") == "1"
            assert engine.db.get_state("breaker_core_target_qty") == ""
        broker._get_funding_symbol_balance.return_value = balance(remaining)

    for _ in range(2):
        wd = engine.run_watchdog(skip_yield_sync=True)
        assert not wd.get("error") and not wd["closed"] and not wd["orphans"]
        assert engine.db.get_open_positions()[CORE].qty == remaining
        assert not engine._get_pending_sell_orders()
        assert engine.db.get_state("breaker_core_done") == ("0" if clear else "1")
        if not clear:
            assert engine.db.get_state("breaker_core_target_qty") == ""
            assert not any("熔断清仓失败" in m for m in engine.notifier.messages)
    if first:
        assert [c.kwargs["qty"] for c in broker._place_equity_order.call_args_list] == [Decimal(str(qty)) / 2]
        ledger(engine.db, first)
    else:
        broker._place_equity_order.assert_not_called()
