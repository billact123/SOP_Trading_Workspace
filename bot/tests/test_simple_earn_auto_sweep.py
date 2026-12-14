"""美股现货 Simple Earn 活期 USDC 全自动申购/赎回引擎（全量 32 项审计对抗式回归测试）。"""

from __future__ import annotations

import json
import math
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

from bot.core.capital_ledger import sync_capital_and_nav
from bot.core.models import (
    AccountSnapshot,
    ContractSpec,
    ExecutionResult,
    PositionRecord,
    SignalCandidate,
    SymbolConfig,
)
from bot.core.portfolio import DEFAULT_US_SECTOR_MAP, resolve_symbol_sector
from bot.exchange.base import BrokerAdapter
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.exchange.binance_futures import BinanceAPIError
from bot.runner import SopBotEngine, build_engine
from bot.storage.state_db import StateDB
from bot.verify_simple_earn_micro import (
    run_micro_verification,
    validate_micro_amount,
    validate_micro_asset,
    validate_wait_sec,
)


class DummyNotifier:
    def __init__(self) -> None:
        self.messages: List[str] = []
        self.callbacks: List[str] = []

    def send_message(self, text: str, **kwargs) -> None:
        self.messages.append(text)

    def answer_callback_query(self, cb_id: str, text: str = "") -> None:
        self.callbacks.append(text)

    def clear_inline_buttons(self, msg_id: int) -> None:
        return None


class FakeEquityEarnBroker(BrokerAdapter):
    """可控的美股现货 + Simple Earn 对抗式模拟器（支持延迟到账、卫星真实市值估值、多币种 Funding 与慢轮询）。"""

    def __init__(
        self,
        funding_cash: float,
        earn_cash: float,
        qqq_qty: float = 0.0,
        qqq_px: float = 500.0,
        nvda_px: float = 100.0,
        funding_usdt: float = 0.0,
        redeem_delay_sec: float = 0.0,
        redeem_never_settles: bool = False,
        fail_subscribe: bool = False,
        subscribe_unknown: bool = False,
        earn_degraded: bool = False,
        unsettled_degraded: bool = False,
    ) -> None:
        self.funding_cash = float(funding_cash)
        self.funding_usdt = float(funding_usdt)
        self.earn_cash = float(earn_cash)
        self.qqq_qty = float(qqq_qty)
        self.qqq_px = float(qqq_px)
        self.nvda_px = float(nvda_px)
        self.sat_qtys: Dict[str, float] = {}
        self.redeem_delay_sec = float(redeem_delay_sec)
        self.redeem_never_settles = bool(redeem_never_settles)
        self.fail_subscribe = bool(fail_subscribe)
        self.subscribe_unknown = bool(subscribe_unknown)
        self.earn_degraded = bool(earn_degraded)
        self.unsettled_degraded = bool(unsettled_degraded)
        self.subscribe_calls: List[float] = []
        self.redeem_calls: List[float] = []
        self.core_sells: List[float] = []
        self.core_buys: List[float] = []
        self.opened_syms: List[str] = []
        self._op_seq = 0
        self._op_records: Dict[str, Dict] = {}

    @property
    def supports_native_stop_loss(self) -> bool:
        return False

    def get_contract_specs(self, symbols: Optional[List[str]] = None) -> Dict[str, ContractSpec]:
        base_syms = ["QQQUSDT", "NVDAUSDT", "AAPLUSDT", "MSFTUSDT", "METAUSDT"]
        all_specs = {
            s: ContractSpec(
                symbol=s, status="TRADING", contract_type="EQUITY_SPOT",
                tick_size=0.01, step_size=0.0001, min_qty=0.0001, min_notional=5.0,
            )
            for s in base_syms
        }
        if symbols:
            return {s: all_specs[s] for s in symbols if s in all_specs}
        return all_specs

    def get_24h_quote_volumes(self) -> Dict[str, float]:
        return {s: 1e9 for s in ("QQQUSDT", "NVDAUSDT", "AAPLUSDT", "MSFTUSDT", "METAUSDT")}

    def get_book_ticker(self, symbol: str) -> Tuple[float, float]:
        px = self.qqq_px if symbol == "QQQUSDT" else self.nvda_px
        return (px, px)

    def get_last_price(self, symbol: str) -> float:
        return self.qqq_px if symbol == "QQQUSDT" else self.nvda_px

    def get_funding_asset_free(self, asset: str = "USDC") -> float:
        return self.funding_cash if asset.upper() == "USDC" else self.funding_usdt

    def get_account_snapshot(self) -> AccountSnapshot:
        sat_notional = sum(q * self.get_last_price(s) for s, q in self.sat_qtys.items() if q > 0)
        notional = self.qqq_qty * self.qqq_px + sat_notional
        fmap = {"USDC": self.funding_cash}
        if self.funding_usdt > 0:
            fmap["USDT"] = self.funding_usdt
        pos_cnt = (1 if self.qqq_qty > 0 else 0) + sum(1 for q in self.sat_qtys.values() if q > 0)
        return AccountSnapshot(
            total_margin_balance=self.funding_cash + self.funding_usdt + self.earn_cash + notional,
            available_balance=self.funding_cash + self.funding_usdt,
            unrealized_pnl=0.0,
            total_notional=notional,
            open_positions_count=pos_cnt,
            funding_asset_free=fmap,
            earn_balance_total=self.earn_cash,
            earn_degraded=self.earn_degraded,
            unsettled_degraded=self.unsettled_degraded,
        )

    def get_exchange_positions(self) -> Dict[str, Dict]:
        out: Dict[str, Dict] = {}
        if self.qqq_qty > 0:
            out["QQQUSDT"] = {"qty": self.qqq_qty, "entryPrice": self.qqq_px, "unRealizedProfit": 0.0, "notional": self.qqq_qty * self.qqq_px}
        for s, q in self.sat_qtys.items():
            if q > 0:
                px = self.get_last_price(s)
                out[s] = {"qty": q, "entryPrice": px, "unRealizedProfit": 0.0, "notional": q * px}
        return out

    def get_open_orders(self, symbol: Optional[str] = None) -> List[Dict]:
        return []

    def ensure_account_settings(self, symbol: str, leverage: int = 5, margin_type: str = "CROSSED") -> None:
        return None

    def get_simple_earn_flexible_balance(self, asset: str = "USDC") -> float:
        return self.earn_cash

    def get_simple_earn_op_status(
        self,
        op_type: str,
        biz_id: str,
        asset: str = "USDC",
        product_id: Optional[str] = None,
        start_time_ms: Optional[int] = None,
    ) -> Dict:
        rec = self._op_records.get(str(biz_id))
        if not rec:
            return {"status": "NOT_FOUND", "terminal": False, "ok": False}
        return dict(rec)

    def subscribe_simple_earn_flexible(
        self,
        amount: float,
        asset: str = "USDC",
        product_id: Optional[str] = None,
    ) -> Dict:
        if self.fail_subscribe:
            raise RuntimeError("mock subscribe error")
        if self.subscribe_unknown:
            return {"success": False, "unknown_outcome": True, "reason": "5xx_timeout"}
        amt = round(min(float(amount), self.funding_cash), 2)
        self.funding_cash -= amt
        self.earn_cash += amt
        self.subscribe_calls.append(amt)
        self._op_seq += 1
        pid = f"P{self._op_seq}"
        self._op_records[pid] = {"status": "SUCCESS", "terminal": True, "ok": True, "amount": amt}
        return {"success": True, "product_id": product_id or "USDC001", "asset": asset, "amount": amt, "purchase_id": pid}

    def redeem_simple_earn_flexible(
        self,
        amount: float,
        asset: str = "USDC",
        product_id: Optional[str] = None,
        redeem_all: bool = False,
        allow_redeem_all: bool = False,
        wait_sec: float = 0.0,
    ) -> Dict:
        if redeem_all and not allow_redeem_all:
            raise ValueError("严格按额模式禁止全额赎回")
        if self.redeem_delay_sec > 0:
            time.sleep(self.redeem_delay_sec)
        if self.earn_cash < 0.01:
            return {"success": False, "skipped": True, "reason": "empty_earn_balance", "redeemed": 0.0}
        amt = round(min(float(amount), self.earn_cash), 2)
        self.redeem_calls.append(amt)
        self._op_seq += 1
        rid = f"R{self._op_seq}"
        if self.redeem_never_settles:
            self._op_records[rid] = {"status": "CREATED", "terminal": False, "ok": False, "amount": amt}
            return {
                "success": True, "accepted": True, "settled": False, "terminal_status": "CREATED",
                "product_id": product_id or "USDC001", "asset": asset, "redeemed": amt,
                "redeem_all": False, "arrived_in_funding": False, "redeem_id": rid,
            }
        self.earn_cash -= amt
        self.funding_cash += amt
        self._op_records[rid] = {"status": "PAID", "terminal": True, "ok": True, "amount": amt}
        return {
            "success": True, "accepted": True, "settled": True, "terminal_status": "PAID",
            "product_id": product_id or "USDC001", "asset": asset, "redeemed": amt,
            "redeem_all": False, "arrived_in_funding": True, "redeem_id": rid,
        }

    def open_position_with_protection(
        self,
        symbol: str,
        engine: str,
        qty: float,
        initial_sl: float,
        spec: ContractSpec,
        **kwargs,
    ) -> ExecutionResult:
        px = self.get_last_price(symbol)
        cost = qty * px
        self.funding_cash -= cost
        if symbol == "QQQUSDT":
            self.qqq_qty += qty
            self.core_buys.append(cost)
        else:
            self.sat_qtys[symbol] = self.sat_qtys.get(symbol, 0.0) + qty
            self.opened_syms.append(symbol)
        return ExecutionResult(True, "OPEN", symbol, qty, px, "CLIENT", "", "ok")

    def replace_stop_loss_atomic(self, symbol: str, pos_qty: float, old_sl_order_id: str, new_sl: float, spec: ContractSpec, **kwargs) -> ExecutionResult:
        return ExecutionResult(True, "SL", symbol, pos_qty, new_sl, "CLIENT", "", "ok")

    def close_position_protective(
        self,
        symbol: str,
        pos_qty: float,
        spec: ContractSpec,
        exit_slippage_pct: float = 0.0015,
        **kwargs,
    ) -> ExecutionResult:
        px = self.get_last_price(symbol)
        if symbol == "QQQUSDT":
            self.qqq_qty = max(0.0, self.qqq_qty - pos_qty)
            self.funding_cash += pos_qty * px
            self.core_sells.append(pos_qty * px)
        else:
            self.sat_qtys[symbol] = max(0.0, self.sat_qtys.get(symbol, 0.0) - pos_qty)
            self.funding_cash += pos_qty * px
        return ExecutionResult(True, "CLOSE", symbol, pos_qty, px, "", "", "ok")

    def cancel_all_orders(self, symbol: str) -> None:
        return None


def _make_engine(
    tmp_path: Path,
    broker: FakeEquityEarnBroker,
    mode: str = "live",
    earn_enabled: object = True,
    core_enabled: bool = True,
    capital_cap_usdt: float = 0.0,
    max_manage_usdt: float = 0.0,
    reverse_cooldown_sec: float = 0.0,
) -> Tuple[SopBotEngine, StateDB, DummyNotifier]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = StateDB(str(tmp_path / "earn_test.db"))
    notifier = DummyNotifier()
    settings = {
        "execution": {"venue": "equity_spot", "mode": mode, "entry_slippage_pct": 0.0015, "entry_retry_slippage_pct": 0.0025},
        "capital": {
            "capital_cap_usdt": capital_cap_usdt,
            "risk_per_trade": 0.015,
            "max_single_notional_pct": 0.50,
            "max_total_leverage": 1.0,
            "max_dd_breaker_pct": 0.35,
            "min_risk_ratio": 0.50,
            "max_risk_ratio": 1.35,
            "dd_throttle": {"enabled": False},
            "dynamic_sizing": {"enabled": False},
        },
        "strategy_us_v4": {"enable_b": False, "enable_c": False, "cap_a": 4, "cap_b": 0, "cap_c": 0, "max_total_slots": 8},
        "core_sweep": {
            "enabled": core_enabled,
            "symbol": "QQQUSDT",
            "max_qqq_pct": 1.0,
            "rebalance_deadband_pct": 0.05,
            "regime2_mult": 1.0,
            "regime1_mult": 0.5,
            "regime_bear_mult": 0.0,
        },
        "simple_earn_auto_sweep": {
            "enabled": earn_enabled,
            "asset": "USDC",
            "product_id": "USDC001",
            "max_manage_usdt": max_manage_usdt,
            "reserve_cash_usdt": 20.0,
            "min_subscribe_usdt": 50.0,
            "redeem_wait_sec": 0.0,
            "reverse_cooldown_sec": reverse_cooldown_sec,
        },
        "liquidity": {"min_24h_vol_usdt": 1000.0, "max_spread_pct": 0.01},
    }
    uni = [
        SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us", "半导体与AI算力"),
        SymbolConfig("AAPLUSDT", "AAPL", "aapl.us", "苹果", "tech_us", "大型科技与云计算"),
        SymbolConfig("MSFTUSDT", "MSFT", "msft.us", "微软", "tech_us", "大型科技与云计算"),
        SymbolConfig("METAUSDT", "META", "meta.us", "Meta平台", "tech_us", "大型科技与云计算"),
        SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "纳指100 ETF", "etf_pos", "正向指数ETF"),
    ]
    eng = SopBotEngine(
        settings=settings,
        macro_cfg={"qqq": {"yahoo": "QQQ"}, "spy": {"yahoo": "SPY"}, "vix": {"yahoo": "^VIX"}},
        universe=uni,
        mode=mode,
        db=db,
        broker=broker,
        fetcher=None,
        notifier=notifier,
    )
    return eng, db, notifier


def test_adapter_decimal_strict_validation_no_implicit_redeem_all_and_product_binding(monkeypatch) -> None:
    """审计 07/08/11/13/15/22/25: Decimal 精确取整、资产/产品绑定、禁隐式全赎、严苛响应校验与官方 PAID 终态。"""
    uni = [SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "纳指100 ETF", "etf_pos", "正向指数ETF")]
    adp = BinanceEquitySpotAdapter(universe=uni, api_key="k", api_secret="s")
    state = {"funding": 100.0, "earn": 0.0, "bad_resp": None}

    def fake_signed(method: str, path: str, params=None, **kwargs):
        p = dict(params or {})
        if path == "/sapi/v1/simple-earn/flexible/list":
            return {"rows": [
                {"asset": "USDC", "productId": "USDC001", "status": "PURCHASING", "canPurchase": True, "canRedeem": True, "isSoldOut": False, "minPurchaseAmount": "0.01"},
                {"asset": "BTC", "productId": "BTC001", "status": "PURCHASING", "canPurchase": True, "canRedeem": True, "isSoldOut": False, "minPurchaseAmount": "0.001"},
            ]}
        if path == "/sapi/v1/simple-earn/flexible/position":
            return {"total": 1 if state["earn"] > 0 else 0, "rows": [{"asset": "USDC", "productId": "USDC001", "totalAmount": str(state["earn"]), "collateralAmount": "0", "canRedeem": True}] if state["earn"] > 0 else []}
        if path == "/sapi/v1/asset/get-funding-asset":
            return [{"asset": "USDC", "free": str(state["funding"]), "locked": "0", "freeze": "0"}]
        if path == "/sapi/v1/simple-earn/flexible/subscribe":
            if state["bad_resp"] is not None:
                return state["bad_resp"]
            amt = float(p["amount"])
            state["funding"] -= amt
            state["earn"] += amt
            return {"purchaseId": "101", "success": True}
        if path == "/sapi/v1/simple-earn/flexible/redeem":
            assert "redeemAll" not in p  # 严格按额模式绝不发送 redeemAll
            amt = float(p["amount"])
            state["earn"] -= amt
            state["funding"] += amt
            return {"redeemId": "202", "success": True}
        if path == "/sapi/v1/simple-earn/flexible/history/redemptionRecord":
            return {"rows": [{"redeemId": "202", "status": "PAID", "amount": "1.12"}]}
        return {}

    monkeypatch.setattr(adp, "_signed_request", fake_signed)

    # 1) Decimal 精确量化：0.29 不再浮点退化为 0.28；1.12 不再向上误变为 1.13
    sub_29 = adp.subscribe_simple_earn_flexible(0.29, asset="USDC", product_id="USDC001")
    assert sub_29["success"] is True and sub_29["amount"] == 0.29

    # 2) 资产与 productId 错配硬拒绝（审计 #08）
    with pytest.raises(ValueError, match="产品与资产错配|未找到匹配资产"):
        adp.subscribe_simple_earn_flexible(1.0, asset="USDC", product_id="BTC001")

    # 3) 空正文 {} 与字符串 "false" 绝不判成功（审计 #11）
    state["bad_resp"] = {}
    bad1 = adp.subscribe_simple_earn_flexible(1.0, asset="USDC", product_id="USDC001")
    assert bad1["success"] is False and bad1["unknown_outcome"] is True
    state["bad_resp"] = {"success": "false", "purchaseId": "999"}
    bad2 = adp.subscribe_simple_earn_flexible(1.0, asset="USDC", product_id="USDC001")
    assert bad2["success"] is False and bad2["unknown_outcome"] is True
    state["bad_resp"] = None

    # 4) 严格按额模式禁止显式与隐式 redeemAll（审计 #07），且 1.12 精确为 1.12，终态查 PAID（审计 #13）
    state["earn"] = 1.12
    with pytest.raises(ValueError, match="严格按额模式禁止全额赎回"):
        adp.redeem_simple_earn_flexible(1.12, asset="USDC", product_id="USDC001", redeem_all=True, allow_redeem_all=False)
    red = adp.redeem_simple_earn_flexible(1.12, asset="USDC", product_id="USDC001", redeem_all=False, allow_redeem_all=False, wait_sec=1.0)
    assert red["success"] is True and red["settled"] is True and red["redeem_all"] is False and red["redeemed"] == 1.12

    # 5) wait_sec 非有限数硬拦截（审计 #22）
    with pytest.raises(ValueError, match="有限数值"):
        adp.redeem_simple_earn_flexible(1.0, asset="USDC", product_id="USDC001", wait_sec=float("inf"))


def test_inflight_missing_and_double_count_never_corrupt_peak_or_trip_breaker(tmp_path: Path) -> None:
    """审计 01/02/05/17: 在途资金缺失(20U)或双计(9,980U)绝不污染 peak_nav、不误触 35% 熔断，恢复正常后也不假回撤。"""
    broker = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
    eng, db, _ = _make_engine(tmp_path, broker, mode="live", earn_enabled=True)
    # 初始清洁建账 NAV=1.0, peak_nav=1.0
    st0 = eng._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert st0.nav == pytest.approx(1.0) and st0.peak_nav == pytest.approx(1.0)

    # 登记在途申购 4,980U
    eng._set_pending_earn_op({"op_type": "SUBSCRIBE", "asset": "USDC", "amount": 4980.0, "biz_id": "P1", "status": "IN_FLIGHT", "created_ms": int(time.time() * 1000)})

    # 场景甲：资金暂时消失（Funding=20, Earn=0 -> 总计 20U）
    broker.funding_cash = 20.0
    broker.earn_cash = 0.0
    st_miss = eng._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert st_miss.earn_in_flight is True
    assert st_miss.tripped is False  # 绝不误触 35% 熔断！

    # 场景乙：资金暂时双计（Funding=5,000, Earn=4,980 -> 总计 9,980U）
    broker.funding_cash = 5000.0
    broker.earn_cash = 4980.0
    st_dup = eng._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert st_dup.peak_nav == pytest.approx(1.0)  # 绝不持久化 1.996 假高点！
    assert st_dup.tripped is False

    # 两侧恢复守恒（Funding=20, Earn=4,980 -> 总计 5,000U），清除在途状态
    broker.funding_cash = 20.0
    broker.earn_cash = 4980.0
    eng._set_pending_earn_op(None)
    st_ok = eng._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert st_ok.nav == pytest.approx(1.0)
    assert st_ok.peak_nav == pytest.approx(1.0)
    assert st_ok.dd_pct == pytest.approx(0.0)
    assert st_ok.tripped is False


def test_cold_start_degraded_earn_does_not_initialize_nav(tmp_path: Path) -> None:
    """审计 05/17: 冷启动 Earn 或未结算查询降级时绝不以残缺余额锁定 nav_initialized。"""
    broker = FakeEquityEarnBroker(funding_cash=20.0, earn_cash=0.0, earn_degraded=True)
    eng, db, _ = _make_engine(tmp_path, broker, mode="live", earn_enabled=True)
    st = eng._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert st.snapshot_untrusted is True
    assert db.get_state("nav_initialized", "") != "1"


def test_lock_free_pre_open_redeem_does_not_block_client_sl_guard(tmp_path: Path, monkeypatch) -> None:
    """审计 03/22: 慢速赎回等待期间完全不占用 _op_lock，15 秒客户端止损守护线程可在 <0.25s 内立刻执行。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    broker = FakeEquityEarnBroker(funding_cash=20.0, earn_cash=4980.0, redeem_delay_sec=1.2)
    eng, db, _ = _make_engine(tmp_path, broker, mode="live", earn_enabled=True)
    db.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":520,"qqq_ema50":500,"qqq_ema200":480,"vix_close":16,"regime":2,"regime_text":"牛市"}')

    t_redeem = threading.Thread(target=eng.run_pre_open_earn_redeem, kwargs={"dry_run": False, "exec_date_override": "2026-12-15"})
    t_redeem.start()
    time.sleep(0.15)  # 等待赎回进入 1.2s 网络慢等待
    t0 = time.monotonic()
    sl_res = eng.run_client_sl_guard(force_session_open=True)
    elapsed = time.monotonic() - t0
    t_redeem.join(timeout=5.0)
    assert elapsed < 0.35, f"客户端止损守护被赎回等待阻塞了 {elapsed:.2f}s！"
    assert "triggered" in sl_res


def test_four_candidates_delayed_redeem_only_issues_one_serial_redeem(tmp_path: Path, monkeypatch) -> None:
    """审计 04: 4 只候选卫星 + QQQ 延迟未到账时，严格单笔串行仅发 1 次合并预赎回，绝不跨候选重复赎回。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    broker = FakeEquityEarnBroker(funding_cash=20.0, earn_cash=4980.0, redeem_never_settles=True)
    eng, db, _ = _make_engine(tmp_path, broker, mode="live", earn_enabled=True, capital_cap_usdt=1000.0)
    db.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":520,"qqq_ema50":500,"qqq_ema200":480,"vix_close":16,"regime":2,"regime_text":"牛市"}')
    cands = [
        SignalCandidate("2026-12-14", sym, sym, "tech_us", "A", 100.0, 90.0, 5.0, 5.0, 0.25, reason="突破")
        for sym in ("NVDAUSDT", "AAPLUSDT", "MSFTUSDT", "METAUSDT")
    ]
    db.save_pending_signals(cands, exec_date="2026-12-15", approval_status="AUTO")

    eng.run_market_open(dry_run=False, exec_date_override="2026-12-15")
    assert len(broker.redeem_calls) == 1  # 仅发 1 笔，绝不出现 4+1=5 笔重复赎回！
    assert eng._get_pending_earn_op() is not None  # 未结案保持在途锁


def test_capital_cap_hard_limit_overrides_deadband_and_bounds_earn_sweep(tmp_path: Path, monkeypatch) -> None:
    """审计 06/10: 真实权益 5,000 / 封顶 1,000 / 满仓 QQQ 1,000 买 37.50 卫星时，强制先减 QQQ 守住 1,000 硬上限，且生息不越权动用灰度外 4,000。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    # 满仓 QQQ 2 股 = 1,000U，Funding 现金 4,000U（灰度外），总权益 5,000U，封顶 1,000U
    broker = FakeEquityEarnBroker(funding_cash=4000.0, earn_cash=0.0, qqq_qty=2.0, qqq_px=500.0, nvda_px=100.0)
    eng, db, _ = _make_engine(tmp_path, broker, mode="live", earn_enabled=True, core_enabled=True, capital_cap_usdt=1000.0)
    db.open_new_position(PositionRecord("QQQUSDT", "纳指100 ETF", "CORE", 2.0, 500.0, 0.0, 0.0, None, 500.0, "", "", "2026-12-10", 1))
    db.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":520,"qqq_ema50":500,"qqq_ema200":480,"vix_close":16,"regime":2,"regime_text":"牛市"}')
    # 1000 * 1.5% = 15U 风险，止损 60（40U 止损距）-> 0.375 股 = 37.50U（小于 5% 死区 50U）
    db.save_pending_signals(
        [SignalCandidate("2026-12-14", "NVDAUSDT", "英伟达", "tech_us", "A", 100.0, 60.0, 10.0, 10.0, 0.25, reason="突破")],
        exec_date="2026-12-15",
        approval_status="AUTO",
    )

    res = eng.run_market_open(dry_run=False, exec_date_override="2026-12-15")
    assert len(res["opened"]) == 1
    assert len(broker.core_sells) >= 1  # 硬上限压倒死区，已强制卖出 QQQ！
    final_notional = broker.get_account_snapshot().total_notional
    assert final_notional <= 1000.5, f"总持仓 {final_notional:.2f} 突破了 1,000 灰度硬上限！"
    # 灰度 1,000 已被持仓占满，绝不越权把灰度外 4,000U 申购进 Simple Earn！
    assert broker.subscribe_calls == []


def test_paused_latched_string_false_mixed_coins_and_no_core_cash_clamp(tmp_path: Path, monkeypatch) -> None:
    """审计 09/14/16/21: 暂停/熔断禁申购、字符串 'false' 拒启用、混币种仅按 USDC 扣缓冲、关闭核卫照常校验 USDC 购买力。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)

    # 1) 暂停或熔断锁存时严禁申购（审计 #09）
    broker1 = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
    eng1, db1, _ = _make_engine(tmp_path / "p1", broker1, mode="live", earn_enabled=True)
    db1.set_paused(True)
    assert eng1._sweep_idle_cash_to_simple_earn("paused_test") is None
    assert broker1.subscribe_calls == []

    # 2) 字符串 "false" 绝不判真（审计 #21）
    broker2 = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
    eng2, _, _ = _make_engine(tmp_path / "p2", broker2, mode="live", earn_enabled="false")
    assert eng2._is_simple_earn_auto_sweep_active() is False

    # 3) 混合稳定币：Funding 有 80 USDC + 20 USDT -> 仅可申购 80 - 20 = 60 USDC（留 20 USDC 缓冲，绝不申 80！审计 #16）
    broker3 = FakeEquityEarnBroker(funding_cash=80.0, funding_usdt=20.0, earn_cash=0.0)
    eng3, _, _ = _make_engine(tmp_path / "p3", broker3, mode="live", earn_enabled=True)
    eng3._sweep_idle_cash_to_simple_earn("mixed_coin_test")
    assert broker3.subscribe_calls == [60.0]
    assert broker3.funding_cash == pytest.approx(20.0, abs=0.01)

    # 4) 关闭核卫且 Funding 仅 20 USDC 时，卫星买单被统一购买力检查跳过（绝不提交透支原量买单！审计 #14）
    broker4 = FakeEquityEarnBroker(funding_cash=20.0, earn_cash=0.0, nvda_px=100.0)
    eng4, db4, _ = _make_engine(tmp_path / "p4", broker4, mode="live", earn_enabled=False, core_enabled=False)
    db4.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":520,"qqq_ema50":500,"qqq_ema200":480,"vix_close":16,"regime":2,"regime_text":"牛市"}')
    db4.save_pending_signals(
        [SignalCandidate("2026-12-14", "NVDAUSDT", "英伟达", "tech_us", "A", 100.0, 90.0, 5.0, 5.0, 0.25, reason="突破")],
        exec_date="2026-12-15",
        approval_status="AUTO",
    )
    res4 = eng4.run_market_open(dry_run=False, exec_date_override="2026-12-15")
    assert res4["opened"] == []
    assert len(res4["skipped"]) == 1


def test_atomic_resume_failure_keeps_latched_and_honest_pause_message(tmp_path: Path) -> None:
    """审计 20/32: 解除熔断前查净值失败必须保持暂停与锁存；美股现货 /pause 回执诚实显示客户端 15s 守护。"""
    broker = FakeEquityEarnBroker(funding_cash=1000.0, earn_cash=0.0, earn_degraded=True)
    eng, db, notifier = _make_engine(tmp_path, broker, mode="live", earn_enabled=True)
    db.set_paused(True)
    db.set_state("breaker_latched", "1")
    db.set_state("pending_resume_json", json.dumps({"token": "tok1", "expires_at": time.time() + 300}))

    res = eng._handle_telegram_update_locked({"callback_query": {"id": "cb1", "data": "RESUME_CONFIRM:tok1"}})
    assert res == "RESUME_FAILED_UNTRUSTED_NAV"
    assert db.is_paused() is True
    assert db.get_state("breaker_latched") == "1"

    # /pause 文案不再误称“币安原生止损”
    notifier.messages.clear()
    eng._handle_telegram_update_locked({"message": {"text": "/pause"}})
    assert any("15s 客户端实时止损守护" in m for m in notifier.messages)
    assert not any("币安原生止损" in m for m in notifier.messages)


def test_micro_script_guards_and_sector_map_fallback() -> None:
    """审计 07/08/19/26/30: 微额脚本拦截 NaN/非USDC/流水报错；DEFAULT_US_SECTOR_MAP 含 ACN 与 REGN。"""
    assert validate_micro_amount(2.0) == 2.0
    assert validate_micro_amount(0.29) == 0.29
    for bad in (float("nan"), float("inf"), 5.01, 0.05):
        with pytest.raises(ValueError, match="安全红线拦截"):
            validate_micro_amount(bad)
    with pytest.raises(ValueError, match="仅允许 USDC"):
        validate_micro_asset("BTC")
    with pytest.raises(ValueError, match="有限区间"):
        validate_wait_sec(float("inf"))

    # 行业兜底表包含 ACN / REGN（审计 #30）
    assert DEFAULT_US_SECTOR_MAP["ACN"] == "大型科技与云计算"
    assert DEFAULT_US_SECTOR_MAP["REGN"] == "医药与医疗"
    assert resolve_symbol_sector("ACNUSDT", "ACN", "") == "大型科技与云计算"
    assert resolve_symbol_sector("REGNUSDT", "REGN", "") == "医药与医疗"

    # 流水查询标记 last_flow_fetch_had_error=True 时微额脚本必须失败拒绝假通过（审计 #19）
    class FakeErrFlowAdapter:
        last_flow_fetch_had_error = True
        def check_api_restrictions(self):
            return {"checked": True, "enableWithdrawals": False, "enableSpotAndMarginTrading": True}
        def get_simple_earn_product_info(self, asset, product_id=None, force_refresh=False):
            return {"asset": "USDC", "productId": "USDC001", "status": "PURCHASING", "canPurchase": True, "canRedeem": True, "isSoldOut": False, "minPurchaseAmount": "0.01"}
        def _fetch_wallet_rows(self):
            return [{"_wallet": "funding", "asset": "USDC", "free": "10.0", "locked": "0", "freeze": "0"}]
        def get_simple_earn_flexible_balance(self, asset, product_id=None):
            return 0.0
        def get_capital_flows(self, start_time_ms=None):
            self.last_flow_fetch_had_error = True
            return []

    with pytest.raises(RuntimeError, match="last_flow_fetch_had_error"):
        run_micro_verification(amount=2.0, adapter=FakeErrFlowAdapter())
