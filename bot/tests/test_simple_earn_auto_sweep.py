"""美股现货 Simple Earn 活期 USDC 全自动申购/赎回引擎（全量 32 项审计对抗式回归测试）。"""

from __future__ import annotations

import json
import math
import threading
import time
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from unittest.mock import Mock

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

    def send_flatten_confirmation(self, token: str, summary_lines: List[str]) -> None:
        self.messages.append(f"FLATTEN_CONFIRM:{token}\n" + "\n".join(summary_lines))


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
        "_earn_api_perm_ok": True,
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
        if path == "/sapi/v1/simple-earn/flexible/personalLeftQuota":
            return {"leftPersonalQuota": "60000000"}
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
            return {"rows": [{"redeemId": "202", "asset": "USDC", "projectId": "USDC001", "status": "PAID", "amount": "1.12", "destAccount": "FUNDING", "time": int(time.time() * 1000)}]}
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


# ==============================================================================
# 二审 27 项缺陷（B01–B25）专项对抗式回归测试（对齐二审报告 3.3 & 4.3 放行标准）
# ==============================================================================


def test_b01_b02_untrusted_snapshot_blocks_new_buys_and_freezes_probation(tmp_path: Path, monkeypatch) -> None:
    """B01 & B02: 不可信快照（在途或未结算降级）严禁新增买入（QQQ与卫星均为0），且冻结试运行锁存与 /status 自动毕业。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)

    # 1) B01: 50% 真实回撤 + 在途未决标记（或关自动申赎+unsettled_degraded=True）-> 开盘必须 0 买入，可信恢复后必须锁存
    for case_name, earn_en, set_inflight, set_unsettled in (
        ("inflight", True, True, False),
        ("unsettled_only", False, False, True),
    ):
        br = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
        eng, db, _ = _make_engine(tmp_path / case_name, br, mode="live", earn_enabled=earn_en, capital_cap_usdt=1000.0)
        db.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":520,"qqq_ema50":500,"qqq_ema200":480,"vix_close":16,"regime":2,"regime_text":"牛市"}')
        st0 = eng._sync_nav_status(notify_flows=False, sync_passive_yield=False)
        assert st0.nav == pytest.approx(1.0) and st0.allow_new_risk is True

        # 跌去 50% 至 2,500
        br.funding_cash = 2500.0
        br.unsettled_degraded = set_unsettled
        if set_inflight:
            eng._set_pending_earn_op({"op_id": "op1", "op_type": "REDEEM", "asset": "USDC", "amount": 500.0, "amount_str": "500.00", "biz_id": "R99", "status": "ACCEPTED", "created_ms": int(time.time() * 1000)})
        db.save_pending_signals(
            [SignalCandidate("2026-12-14", "NVDAUSDT", "英伟达", "tech_us", "A", 100.0, 90.0, 5.0, 5.0, 0.25, reason="突破")],
            exec_date="2026-12-15",
            approval_status="AUTO",
        )
        res = eng.run_market_open(dry_run=False, exec_date_override="2026-12-15")
        assert res["opened"] == []
        assert br.core_buys == []
        assert br.opened_syms == []
        assert "halted_untrusted" in res

        # 恢复可信后，同一 50% 回撤必须精准触发普通熔断
        br.unsettled_degraded = False
        eng._set_pending_earn_op(None)
        st_rec = eng._sync_nav_status(notify_flows=False, sync_passive_yield=False)
        assert st_rec.tripped is True

    # 2) B02: 试运行期内在途缺账(NAV=0.204)看门狗绝不二次锁存也不卖 QQQ；在途双算(NAV=1.996)调用 /status 绝不误毕业
    br2 = FakeEquityEarnBroker(funding_cash=4000.0, earn_cash=0.0, qqq_qty=2.0, qqq_px=500.0)
    eng2, db2, _ = _make_engine(tmp_path / "b02", br2, mode="live", earn_enabled=True)
    db2.open_new_position(PositionRecord("QQQUSDT", "纳指100 ETF", "CORE", 2.0, 500.0, 0.0, 0.0, None, 500.0, "", "", "2026-12-10", 1))
    eng2._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    db2.set_state("resume_probation_active", "1")
    db2.set_state("resume_probation_anchor_nav", "1.00000000")
    eng2._set_pending_earn_op({"op_id": "op2", "op_type": "SUBSCRIBE", "asset": "USDC", "amount": 3980.0, "amount_str": "3980.00", "biz_id": "P99", "status": "ACCEPTED", "created_ms": int(time.time() * 1000)})

    # 缺账至 20 cash + 1000 QQQ -> NAV=0.204
    br2.funding_cash = 20.0
    br2.earn_cash = 0.0
    wd = eng2.run_watchdog(skip_yield_sync=True)
    assert wd["tripped"] is False
    assert wd["probation_relatched"] is False
    assert db2.get_state("breaker_latched", "0") != "1"
    assert db2.is_paused() is False
    assert br2.core_sells == []
    assert float(db2.get_state("nav_last_equity")) == pytest.approx(5000.0)  # B15: 不覆盖最后可信基线

    # 双算至 4000 cash + 3980 earn + 1000 QQQ -> NAV=1.796，调只读 /status 绝不能把试运行毕业成 0
    br2.funding_cash = 4000.0
    br2.earn_cash = 3980.0
    eng2._handle_telegram_update_locked({"message": {"text": "/status"}})
    assert db2.get_state("resume_probation_active") == "1"


def test_b03_b04_b05_b06_convergence_504_opid_cas_and_precheck_before_inflight(tmp_path: Path, monkeypatch) -> None:
    """B03/B04/B05/B06: 终态早于余额收敛不得清锁防重赎；504/-1007/-1006 归未知态；无号不误配旧单与旧对账不覆新单；预检失败不写 IN_FLIGHT。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)

    # 1) B03: PAID 早于 Funding 到账 -> 维持 HIST_DONE_WAIT_BALANCE，二次预赎回绝不重复发起，双侧收敛后才结案
    class DelayedBalanceBroker(FakeEquityEarnBroker):
        def redeem_simple_earn_flexible(self, amount, asset="USDC", product_id=None, redeem_all=False, allow_redeem_all=False, wait_sec=0.0):
            amt = round(min(float(amount), self.earn_cash), 2)
            self.redeem_calls.append(amt)
            self._op_seq += 1
            rid = f"R_DELAY_{self._op_seq}"
            # 模拟官方历史立刻返回 PAID，但 Funding 余额尚未增加（仍为 20）！
            self._op_records[rid] = {"status": "PAID", "terminal": True, "ok": True, "amount": amt, "biz_id": rid, "record": {"redeemId": rid, "asset": "USDC", "projectId": "USDC001", "amount": f"{amt:.2f}", "destAccount": "FUNDING"}}
            return {"success": True, "sent": True, "accepted": True, "settled": False, "history_terminal": True, "terminal_status": "PAID", "product_id": "USDC001", "asset": "USDC", "redeemed": amt, "requested": amt, "redeem_all": False, "arrived_in_funding": False, "redeem_id": rid}

    br_d = DelayedBalanceBroker(funding_cash=20.0, earn_cash=4980.0)
    eng_d, db_d, _ = _make_engine(tmp_path / "b03", br_d, mode="live", earn_enabled=True, capital_cap_usdt=1000.0)
    db_d.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":520,"qqq_ema50":500,"qqq_ema200":480,"vix_close":16,"regime":2,"regime_text":"牛市"}')
    eng_d._sync_nav_status(notify_flows=False, sync_passive_yield=False)

    eng_d.run_pre_open_earn_redeem(exec_date_override="2026-12-15")
    assert len(br_d.redeem_calls) == 1
    pend = eng_d._get_pending_earn_op()
    assert pend is not None and pend["status"] == "HIST_DONE_WAIT_BALANCE"

    # 再次调用预赎回（如 09:32 开盘 Phase 1）：因为余额未收敛，绝不能发第二笔！
    res2 = eng_d.run_pre_open_earn_redeem(exec_date_override="2026-12-15")
    assert res2 == {"action": "PENDING_OP_ACTIVE"}
    assert len(br_d.redeem_calls) == 1

    # 余额终于双侧收敛后，对账结案清锁
    amt_sent = br_d.redeem_calls[0]
    br_d.earn_cash -= amt_sent
    br_d.funding_cash += amt_sent
    assert eng_d._reconcile_pending_earn_op() is True
    assert eng_d._get_pending_earn_op() is None

    # 2) B04: HTTP 504 + 业务码 -1007 / -1006 必须识别为 unknown_outcome=True
    adp = BinanceEquitySpotAdapter(universe=[SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "QQQ", "etf_pos")], api_key="k", api_secret="s")
    assert adp._is_unknown_outcome_api_error(BinanceAPIError(-1007, "Timeout", http_status=504)) is True
    assert adp._is_unknown_outcome_api_error(BinanceAPIError(-1006, "Unexpected", http_status=500)) is True
    assert adp._is_unknown_outcome_api_error(BinanceAPIError(-1007, "Timeout", http_status=400)) is True
    assert adp._is_unknown_outcome_api_error(BinanceAPIError(-6005, "Insufficient balance", http_status=400)) is False

    # 3) B05: 无号对账不得误配 30 秒前金额 2 的旧 PAID 单；CAS 防止旧 op_id 清除新 op_id
    now_ms = int(time.time() * 1000)
    adp_h = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
    adp_h._signed_request = lambda method, path, params=None, **kw: {  # type: ignore[method-assign]
        "rows": [
            {"redeemId": "OLD_2", "asset": "USDC", "projectId": "USDC001", "amount": "2.00", "status": "PAID", "destAccount": "FUNDING", "time": now_ms - 30_000},
        ]
    }
    st_no_match = adp_h.get_simple_earn_op_status(
        "REDEEM", "", asset="USDC", product_id="USDC001", start_time_ms=now_ms - 5000,
        expected_amount=900.0, expected_wallet="FUNDING",
    )
    assert st_no_match["status"] == "NOT_FOUND" and st_no_match["terminal"] is False

    eng_d._set_pending_earn_op({"op_id": "NEW_OP", "op_type": "REDEEM", "status": "ACCEPTED"})
    assert eng_d._cas_update_pending_earn_op("OLD_OP", None) is False
    assert eng_d._get_pending_earn_op()["op_id"] == "NEW_OP"
    eng_d._set_pending_earn_op(None)

    # 4) B06: 只读预检抛异常（0 次 POST）绝不残留 IN_FLIGHT 永久锁死熔断
    br_pre = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
    br_pre.get_simple_earn_flexible_balance = lambda asset="USDC", **kw: (_ for _ in ()).throw(RuntimeError("precheck timeout"))  # type: ignore[method-assign]
    eng_pre, _, _ = _make_engine(tmp_path / "b06", br_pre, mode="live", earn_enabled=True)
    assert eng_pre._sweep_idle_cash_to_simple_earn("precheck_fail_test") is None
    assert eng_pre._get_pending_earn_op() is None
    assert br_pre.subscribe_calls == []


def test_b07_malformed_responses_empty_earn_drop_and_thread_safe_degraded() -> None:
    """B07: 意外空活期列表在钱包无对冲时标 earn_degraded；Funding/unsettled 返回 {} 拒绝放行；并发线程不踩踏降级位。"""
    uni = [SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "QQQ", "etf_pos")]
    adp = BinanceEquitySpotAdapter(universe=uni, api_key="k", api_secret="s")
    mode_st = {"earn_empty": False, "unsettled_bad": False, "funding_bad": False}

    def fake_signed(method, path, params=None, **kw):
        if path == "/sapi/v1/asset/get-funding-asset":
            if mode_st["funding_bad"]:
                return {}
            return [{"asset": "USDC", "free": "20.0", "locked": "0", "freeze": "0"}]
        if path == "/sapi/v3/asset/getUserAsset":
            return []
        if path == "/sapi/v1/simple-earn/flexible/position":
            if mode_st["earn_empty"]:
                return {"total": 0, "rows": []}
            return {"total": 1, "rows": [{"asset": "USDC", "productId": "USDC001", "totalAmount": "4980.0"}]}
        if path == "/sapi/v1/equity/unsettled-balance":
            return {} if mode_st["unsettled_bad"] else []
        return []

    adp._signed_request = fake_signed  # type: ignore[method-assign]
    snap0 = adp.get_account_snapshot()
    assert snap0.total_margin_balance == pytest.approx(5000.0)
    assert snap0.earn_degraded is False and snap0.unsettled_degraded is False

    # 1) 意外空列表（Funding 仍为 20，4980 无故蒸发）-> 标 earn_degraded=True，不归零缓存
    mode_st["earn_empty"] = True
    snap_drop = adp.get_account_snapshot()
    assert snap_drop.earn_degraded is True
    assert adp._last_simple_earn_cash == pytest.approx(4980.0)

    # 2) unsettled 返回 {} -> 必须标 unsettled_degraded=True
    mode_st["earn_empty"] = False
    mode_st["unsettled_bad"] = True
    snap_u = adp.get_account_snapshot()
    assert snap_u.unsettled_degraded is True

    # 3) Funding 返回 {} -> 必须抛 RuntimeError 中止快照
    mode_st["unsettled_bad"] = False
    mode_st["funding_bad"] = True
    with pytest.raises(RuntimeError, match="钱包余额"):
        adp.get_account_snapshot()


def test_b08_b09_sl_guard_executes_during_slow_market_open_and_tier2_respects_hard_cap(tmp_path: Path, monkeypatch) -> None:
    """B08 & B09: 开盘挂起慢下单期间，15s 客户端止损守护对存量卫星 <0.35s 立即平仓零双卖；两档限价重报价严格 <= 1,000 硬上限。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)

    # 1) B08: 开盘买 AAPL 挂起 1.0s 时，已持有的 NVDA 跌穿止损，15s 守护必须立即完成平仓
    entered_open = threading.Event()
    release_open = threading.Event()

    class SlowOpenBroker(FakeEquityEarnBroker):
        def open_position_with_protection(self, symbol, engine, qty, initial_sl, spec, **kwargs):
            if symbol == "AAPLUSDT":
                entered_open.set()
                release_open.wait(timeout=3.0)
            return super().open_position_with_protection(symbol, engine, qty, initial_sl, spec, **kwargs)

    br = SlowOpenBroker(funding_cash=5000.0, earn_cash=0.0, nvda_px=80.0)
    br.sat_qtys["NVDAUSDT"] = 5.0
    eng, db, _ = _make_engine(tmp_path / "b08", br, mode="live", earn_enabled=False, core_enabled=False)
    db.open_new_position(PositionRecord("NVDAUSDT", "英伟达", "A", 5.0, 100.0, 90.0, 90.0, None, 100.0, "CLIENT", "", "2026-12-10", 1))
    db.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":520,"qqq_ema50":500,"qqq_ema200":480,"vix_close":16,"regime":2,"regime_text":"牛市"}')
    db.save_pending_signals(
        [SignalCandidate("2026-12-14", "AAPLUSDT", "苹果", "tech_us", "A", 80.0, 72.0, 4.0, 5.0, 0.25, reason="突破")],
        exec_date="2026-12-15",
        approval_status="AUTO",
    )

    t_open = threading.Thread(target=eng.run_market_open, kwargs={"dry_run": False, "exec_date_override": "2026-12-15"})
    t_open.start()
    assert entered_open.wait(timeout=2.0)

    t0 = time.monotonic()
    sl_res = eng.run_client_sl_guard(force_session_open=True)
    elapsed = time.monotonic() - t0
    release_open.set()
    t_open.join(timeout=4.0)

    assert elapsed < 0.40, f"15s 止损守护被开盘慢下单阻塞了 {elapsed:.2f}s！"
    assert len(sl_res["triggered"]) == 1 and sl_res["triggered"][0]["symbol"] == "NVDAUSDT"
    assert "NVDAUSDT" not in db.get_open_positions()

    # 2) B09: 真实适配器两档限价（500.75 未成交 -> 501.25 成交），受 max_notional_budget=1000.0 约束，两档委托金额均 <= 1000.0
    adp = BinanceEquitySpotAdapter(universe=[SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "QQQ", "etf_pos")], api_key="k", api_secret="s")
    placed_orders: List[Tuple[float, float]] = []
    adp._get_funding_symbol_balance = lambda sym, *, fast=False: (Decimal(0), Decimal(0), True)  # type: ignore[method-assign]
    adp.get_book_ticker = lambda sym: (499.95, 500.0)  # type: ignore[method-assign]
    adp._cancel_order = lambda oid: None  # type: ignore[method-assign]

    def fake_place(symbol, side, order_type, qty, price=None, **kw):
        placed_orders.append((qty, Decimal(str(price))))
        return f"ORD_{len(placed_orders)}"

    def fake_poll(oid, timeout_sec=10.0):
        if oid == "ORD_1":
            return "CANCELED", 0.0, 0.0
        q2, p2 = placed_orders[-1]
        return "FILLED", float(q2), float(p2)

    adp._place_equity_order = fake_place  # type: ignore[method-assign]
    adp._poll_order_detail = fake_poll  # type: ignore[method-assign]
    spec = ContractSpec("QQQUSDT", "TRADING", "US_EQUITY_SPOT", 0.01, 0.0001, 0.0001, 5.0, 2, 4)
    res_o = adp.open_position_with_protection(
        "QQQUSDT", "CORE", 1.998, 0.0, spec,
        entry_slippage_pct=0.0015, retry_slippage_pct=0.0025,
        max_notional_budget=1000.0, max_cash_budget=5000.0,
    )
    assert res_o.success is True
    assert len(placed_orders) == 2
    for q_i, p_i in placed_orders:
        assert q_i * p_i <= 1000.0 + 1e-9, f"档位委托 {q_i}*{p_i}={q_i*p_i:.4f} 越过 1000 硬上限！"
    assert res_o.filled_qty * res_o.avg_price <= 1000.0 + 1e-9


def test_b10_to_b18_auth_pause_macro_dup_postclose_deposit_queue_and_quote_decouple(tmp_path: Path, monkeypatch) -> None:
    """B10–B18: 读失败不释放额度、锁外暂停拦赎回、缺宏观不预赎QQQ、重复收盘不误申购、在途 /deposit 暂挂、计价币与生息解耦、权限严格布尔与默认 False。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)

    # B10: 快照降级或补查抛错 -> 返回 None 中止申购（绝不按 0 放出全部 1000 额度）
    br10 = FakeEquityEarnBroker(funding_cash=4100.0, earn_cash=900.0, earn_degraded=True)
    eng10, _, _ = _make_engine(tmp_path / "b10", br10, mode="live", earn_enabled=True, capital_cap_usdt=1000.0)
    assert eng10._sweep_idle_cash_to_simple_earn("b10_test") is None
    assert br10.subscribe_calls == []

    # B11: 锁外读取期间执行 /pause -> 短临界区复核拦截，0 笔赎回
    br11 = FakeEquityEarnBroker(funding_cash=20.0, earn_cash=4980.0)
    eng11, db11, _ = _make_engine(tmp_path / "b11", br11, mode="live", earn_enabled=True, capital_cap_usdt=1000.0)
    db11.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":520,"qqq_ema50":500,"qqq_ema200":480,"vix_close":16,"regime":2,"regime_text":"牛市"}')
    eng11._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    orig_bal = br11.get_simple_earn_flexible_balance

    def pause_during_read(asset="USDC", **kw):
        eng11._handle_telegram_update_locked({"message": {"text": "/pause"}})
        return orig_bal(asset)

    br11.get_simple_earn_flexible_balance = pause_during_read  # type: ignore[method-assign]
    assert eng11.run_pre_open_earn_redeem(exec_date_override="2026-12-15") is None
    assert br11.redeem_calls == []

    # B12: 删除宏观记录 -> 不默认牛市，预赎回不给 QQQ 赎钱
    br12 = FakeEquityEarnBroker(funding_cash=20.0, earn_cash=4980.0)
    eng12, db12, _ = _make_engine(tmp_path / "b12", br12, mode="live", earn_enabled=True, capital_cap_usdt=1000.0)
    eng12._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert eng12.run_pre_open_earn_redeem(exec_date_override="2026-12-15") is None
    assert br12.redeem_calls == []

    # B13: 同日重复 run_post_close 返回 skipped_duplicate=True 时，即便存在待开仓信号也绝不触发闲置申购
    br13 = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
    eng13, db13, _ = _make_engine(tmp_path / "b13", br13, mode="live", earn_enabled=True)
    db13.set_state("last_post_close_date", "2026-12-14")
    db13.save_pending_signals(
        [SignalCandidate("2026-12-14", "NVDAUSDT", "英伟达", "tech_us", "A", 100.0, 90.0, 5.0, 5.0, 0.25, reason="突破")],
        exec_date="2026-12-15",
        approval_status="AUTO",
    )
    eng13._run_post_close_locked = lambda **kw: {"signal_date": "2026-12-14", "skipped_duplicate": True}  # type: ignore[method-assign]
    eng13.fetcher = type("F", (), {"fetch_universe_daily": lambda self, u, m: ([], [], [], {}, {})})()
    eng13.run_post_close(dry_run=False)
    assert br13.subscribe_calls == []

    # B14: 在途期间 /deposit 100 先挂起队列（不按错位 NAV 增发 25,000 份），恢复可信后统一核销
    br14 = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
    eng14, db14, _ = _make_engine(tmp_path / "b14", br14, mode="live", earn_enabled=True)
    eng14._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    eng14._set_pending_earn_op({"op_id": "op14", "op_type": "SUBSCRIBE", "amount": 4980.0, "status": "ACCEPTED"})
    br14.funding_cash = 120.0  # 4980 在途不可见 + 真实入金 100
    r_dep = eng14._handle_telegram_update_locked({"message": {"text": "/deposit 100", "message_id": 77}})
    assert r_dep == "DEPOSIT_QUEUED"
    assert db14.get_nav_state()["shares"] == pytest.approx(5000.0)  # 绝未错发 25,000 份！

    # 恢复可信（5,100U）后自动核销挂起入金，NAV 维持 1.0 且不熔断
    br14.funding_cash = 120.0
    br14.earn_cash = 4980.0
    eng14._set_pending_earn_op(None)
    st14 = eng14._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert st14.nav == pytest.approx(1.0, abs=1e-4)
    assert st14.tripped is False
    assert st14.shares == pytest.approx(5100.0, abs=1e-2)

    # B16: 关闭生息但将 earn asset 设为 USDT，Funding 有 20 USDC + 4980 USDT -> 买 QQQ 最多只花 20 USDC（绝不误用 4980 USDT）
    br16 = FakeEquityEarnBroker(funding_cash=20.0, funding_usdt=4980.0, earn_cash=0.0)
    eng16, db16, _ = _make_engine(tmp_path / "b16", br16, mode="live", earn_enabled=False, capital_cap_usdt=1000.0)
    eng16.earn_sweep_cfg["asset"] = "USDT"
    db16.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":520,"qqq_ema50":500,"qqq_ema200":480,"vix_close":16,"regime":2,"regime_text":"牛市"}')
    eng16._rebalance_core_sweep("2026-12-15", dry_run=False, allow_buy=True)
    assert sum(br16.core_buys) <= 20.0 + 1e-6  # 严格按 USDC 20 封顶，绝不发出 999 买单！
    br16b = FakeEquityEarnBroker(funding_cash=2.0, funding_usdt=4980.0, earn_cash=0.0)
    eng16b, db16b, _ = _make_engine(tmp_path / "b16b", br16b, mode="live", earn_enabled=False, capital_cap_usdt=1000.0)
    eng16b.earn_sweep_cfg["asset"] = "USDT"
    db16b.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":520,"qqq_ema50":500,"qqq_ema200":480,"vix_close":16,"regime":2,"regime_text":"牛市"}')
    res16b = eng16b._rebalance_core_sweep("2026-12-15", dry_run=False, allow_buy=True)
    assert res16b["action"] in ("BUY_SKIPPED", "SKIP_LOW_CASH")
    assert br16b.core_buys == []

    # B17: 权限严格布尔（拒绝 null 与字符串 "false"），直接构造 SopBotEngine 默认 _earn_api_perm_ok=False
    adp17 = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
    adp17._signed_request = lambda m, p, params=None: {"enableWithdrawals": None, "enableSpotAndMarginTrading": "false"}  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="非严格布尔"):
        adp17.check_api_restrictions()
    adp17._signed_request = lambda m, p, params=None: {"enableWithdrawals": False, "enableSpotAndMarginTrading": "false"}  # type: ignore[method-assign]
    perm17 = adp17.check_api_restrictions()
    assert perm17["enableSpotAndMarginTrading"] is False

    eng_default = SopBotEngine({"execution": {"venue": "equity_spot"}, "capital": {}, "simple_earn_auto_sweep": {"enabled": True}}, {}, [], "live", db16, br16, None, DummyNotifier())  # type: ignore[arg-type]
    assert eng_default._earn_api_perm_ok is False
    assert eng_default._is_simple_earn_auto_sweep_active() is False


def test_b19_to_b25_micro_strict_yield_cursor_atomic_reconcile_cooldown_decimal_and_pagination(tmp_path: Path) -> None:
    """B19–B25: 微额脚本拒假回执与 locked 变化；看门狗派息用独立游标；原子绑定不误销 0.01；重启保留冷却；Decimal 零偏 1 分；分页截断报错。"""
    # B19: 外部流水返回 {} 必须置 last_flow_fetch_had_error=True
    adp_f = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
    adp_f._signed_request = lambda m, p, params=None, **kw: {}  # type: ignore[method-assign]
    adp_f.get_capital_flows(start_time_ms=1000)
    assert adp_f.last_flow_fetch_had_error is True

    # B19: 微额脚本检测历史钱包 SPOT / 金额 0.25 必须失败拒绝 6/6 假通过
    class BadRecordMicroAdapter:
        last_flow_fetch_had_error = False
        def check_api_restrictions(self): return {"checked": True, "enableWithdrawals": False, "enableSpotAndMarginTrading": True}
        def get_simple_earn_product_info(self, asset, product_id=None, force_refresh=False):
            return {"asset": "USDC", "productId": "USDC001", "status": "PURCHASING", "canPurchase": True, "canRedeem": True, "isSoldOut": False, "minPurchaseAmount": "0.01"}
        def get_simple_earn_personal_left_quota(self, pid): return 1000.0
        def _fetch_wallet_rows(self): return [{"_wallet": "funding", "asset": "USDC", "free": "10.0", "locked": "0", "freeze": "0"}]
        def get_simple_earn_flexible_balance(self, asset, product_id=None): return 0.0
        def get_capital_flows(self, start_time_ms=None): return []
        def subscribe_simple_earn_flexible(self, amt, asset="USDC", product_id=None): return {"success": True, "purchase_id": "P1"}
        def get_simple_earn_op_status(self, op_type, biz_id, **kw):
            return {"status": "SUCCESS", "terminal": True, "ok": True, "amount": 0.25, "record": {"purchaseId": "P1", "asset": "USDC", "productId": "USDC001", "amount": "0.25", "sourceAccount": "SPOT"}}

    with pytest.raises(RuntimeError, match="历史金额不匹配|历史钱包非 FUNDING"):
        run_micro_verification(amount=2.0, adapter=BadRecordMicroAdapter())

    # B21: 看门狗预取必须用独立 last_yield_sync_ms（4 天前）而非主账 last_sync_ms（刚刚）
    br21 = FakeEquityEarnBroker(funding_cash=1000.0, earn_cash=0.0)
    seen_since: List[int] = []
    br21.get_passive_yield_records = lambda start_time_ms=None: (seen_since.append(int(start_time_ms or 0)), [])[1]  # type: ignore[method-assign]
    eng21, db21, _ = _make_engine(tmp_path / "b21", br21, mode="live", earn_enabled=False)
    now_ms = int(time.time() * 1000)
    db21.set_state("nav_initialized", "1")
    db21.set_state("nav_last_sync_ms", str(now_ms - 60_000))
    db21.set_state("last_yield_sync_ms", str(now_ms - 4 * 86400 * 1000))
    eng21._prefetch_passive_yield_outside_lock()
    assert len(seen_since) == 1
    assert (now_ms - seen_since[0]) >= 5 * 86400 * 1000  # 4d + 48h lookback = 6d

    # B22: 前日手工 0.01 与当日手工 0.02 -> 官方当日 0.02 到达，精准绑定当日 0.02（保留原金额）绝不误销前日 0.01
    db22 = StateDB(str(tmp_path / "b22.db"))
    db22.record_passive_yield("2026-12-13T10:00:00Z", "2026-12-13", "USDC", 0.01, "MANUAL", "M_13", "前日手工")
    db22.record_passive_yield("2026-12-14T10:00:00Z", "2026-12-14", "USDC", 0.02, "MANUAL", "M_14", "当日手工")
    ins, bound = db22.record_official_passive_yield_atomic("2026-12-14T12:00:00Z", "2026-12-14", "USDC", 0.02, "SIMPLE_EARN", "OFF_14", "官方派息")
    assert ins is True and bound is not None and bound["external_id"] == "M_14"
    # 总额应为 0.01（前日未受影响）+ 0.02（官方，当日手工已绑定不双计）= 0.03
    assert db22.get_total_passive_yield() == pytest.approx(0.03, abs=1e-6)

    # B23: 反向冷却持久化跨引擎重启生效
    br23 = FakeEquityEarnBroker(funding_cash=1000.0, earn_cash=0.0)
    eng23_a, db23, _ = _make_engine(tmp_path / "b23", br23, mode="live", earn_enabled=True, reverse_cooldown_sec=1800.0)
    eng23_a._set_earn_reverse_cooldown(1800.0)
    # 重建全新引擎实例（模拟容器重启，内存单调时钟归零）
    eng23_b = SopBotEngine(eng23_a.settings, eng23_a.macro_cfg, eng23_a.universe, "live", db23, br23, None, DummyNotifier())  # type: ignore[arg-type]
    assert eng23_b._sweep_idle_cash_to_simple_earn("after_restart") is None
    assert br23.subscribe_calls == []

    # B24: 70.02 - 20.00 精确 Decimal 为 50.02（不再因浮点退化为 50.01）
    br24 = FakeEquityEarnBroker(funding_cash=70.02, earn_cash=0.0)
    eng24, _, _ = _make_engine(tmp_path / "b24", br24, mode="live", earn_enabled=True)
    eng24._sweep_idle_cash_to_simple_earn("decimal_exact")
    assert br24.subscribe_calls == [50.02]

    # B25: 派息接口返回 {} 必须抛异常不静默当作空页
    adp25 = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
    adp25._signed_request = lambda m, p, params=None, **kw: {}  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="派息响应结构异常"):
        adp25.get_passive_yield_records(start_time_ms=1000, force_refresh=True)


# =====================================================================
# Round-3 独立复查全量 21 项（7 P0 / 11 P1 / 3 P2）对抗式回归单测
# =====================================================================


def test_r3_p0_b01_mid_open_untrusted_blocks_qqq_and_halted_untrusted_does_not_sell_half_regime(tmp_path: Path) -> None:
    """R3 P0-B01: 开盘中途二次快照降级严禁买 QQQ；半仓宏观下 halted_untrusted 严禁按缺腿净值误卖 QQQ。"""
    br = FakeEquityEarnBroker(funding_cash=1000.0, earn_cash=0.0)
    snaps = [
        AccountSnapshot(1000.0, 1000.0, 0.0, 0.0, 0, funding_asset_free={"USDC": 1000.0}, funding_asset_free_complete=True),
        AccountSnapshot(1000.0, 1000.0, 0.0, 0.0, 0, funding_asset_free={"USDC": 1000.0}, funding_asset_free_complete=True),
        AccountSnapshot(1000.0, 1000.0, 0.0, 0.0, 0, funding_asset_free={"USDC": 1000.0}, funding_asset_free_complete=True, unsettled_degraded=True),
    ]
    br.get_account_snapshot = lambda: snaps.pop(0) if len(snaps) > 1 else snaps[0]  # type: ignore[method-assign]
    eng, db, _ = _make_engine(tmp_path / "b01_buy", br, mode="live", earn_enabled=False)
    db.set_state("last_macro_json", json.dumps({"regime": 2}))
    res = eng._run_market_open_locked(dry_run=False, exec_date_override="2026-12-14")
    assert br.core_buys == []
    assert (res.get("core_rebalance") or {}).get("action") == "SKIP_UNTRUSTED_SNAPSHOT"

    # 半仓宏观(regime=1, 50%) 持有 5 股 QQQ ($2500)，快照因 Earn 降级丢失 $2480 仅剩 $2520，halted_untrusted 严禁误卖 QQQ
    br2 = FakeEquityEarnBroker(funding_cash=20.0, earn_cash=0.0)
    br2.get_account_snapshot = lambda: AccountSnapshot(  # type: ignore[method-assign]
        2520.0, 20.0, 0.0, 2500.0, 1,
        funding_asset_free={"USDC": 20.0}, funding_asset_free_complete=True, earn_degraded=True,
    )
    sells: List[tuple] = []
    orig_close = br2.close_position_protective
    br2.close_position_protective = lambda sym, qty, spec, slip=0.0015: (sells.append((sym, qty)), orig_close(sym, qty, spec, slip))[1]  # type: ignore[method-assign]
    eng2, db2, _ = _make_engine(tmp_path / "b01_sell", br2, mode="live", earn_enabled=False)
    db2.set_state("last_macro_json", json.dumps({"regime": 1}))
    db2.open_new_position(PositionRecord("QQQUSDT", "QQQ", "CORE", 5.0, 500.0, 0.0, 0.0, None, 500.0, "MACRO_SHIELD", "", "2026-12-10", 1))
    res2 = eng2._run_market_open_locked(dry_run=False, exec_date_override="2026-12-14")
    assert res2.get("halted_untrusted")
    assert sells == []


def test_r3_p0_b03_epoch_prevents_torn_read_and_bidirectional_convergence(tmp_path: Path) -> None:
    """R3 P0-B03: 快照跨钱包读取期间并发完成申购时，epoch 检测到撕裂读并重读，绝不制造假峰值或误熔断；双向收敛拒 100 变 200。"""
    br = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
    eng, db, _ = _make_engine(tmp_path / "b03", br, mode="live", earn_enabled=True)
    db.ensure_nav_initialized(5000.0, now_ms=1000)

    state = {"funding": 5000.0, "earn": 0.0, "calls": 0}
    def torn_snapshot():
        state["calls"] += 1
        f = state["funding"]
        if state["calls"] == 1:
            eng._set_pending_earn_op({"op_id": "op_torn", "op_type": "SUBSCRIBE"})
            state["funding"] = 20.0
            state["earn"] = 4980.0
            eng._set_pending_earn_op(None)
        e = state["earn"]
        return AccountSnapshot(f + e, f, 0.0, 0.0, 0, funding_asset_free={"USDC": f}, funding_asset_free_complete=True, earn_balance_total=e)

    br.get_account_snapshot = torn_snapshot  # type: ignore[method-assign]
    r1 = eng._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    r2 = eng._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert r1.peak_nav == pytest.approx(1.0, abs=1e-6)
    assert r2.peak_nav == pytest.approx(1.0, abs=1e-6)
    assert r2.dd_pct == pytest.approx(0.0, abs=1e-6)
    assert r2.tripped is False

    # 双向有界收敛：请求 100 但实际挪动 200 必须判未收敛
    br.funding_cash = 1200.0
    br.earn_cash = 800.0
    ok_conv, _ = eng._verify_earn_op_balance_converged({
        "op_type": "REDEEM", "asset": "USDC", "product_id": "USDC001",
        "amount_str": "100.00", "baseline_funding_str": "1000.000000", "baseline_earn_str": "1000.000000",
    })
    assert ok_conv is False


def test_r3_p0_b07_unexplained_earn_drop_never_auto_trusts_and_required_fields_strict(monkeypatch) -> None:
    """R3 P0-B07: 4980->0 连续 4 次永不自动转信；4980->2980 (40% 降幅) 立即标 earn_degraded；缺 free/totalAmount/unsettled 必报错。"""
    uni = [SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "QQQ", "etf_pos", "正向指数ETF")]
    adp = BinanceEquitySpotAdapter(universe=uni, api_key="k", api_secret="s")
    seq = [4980.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    monkeypatch.setattr(adp, "_query_simple_earn_flexible_cash_once", lambda: seq.pop(0) if seq else 0.0)
    adp._last_wallet_cash = 20.0
    v0, d0 = adp._fetch_simple_earn_flexible_cash_with_status(cur_wallet_cash=20.0)
    assert v0 == pytest.approx(4980.0) and d0 is False
    for _ in range(4):
        _, deg = adp._fetch_simple_earn_flexible_cash_with_status(cur_wallet_cash=20.0)
        assert deg is True

    adp2 = BinanceEquitySpotAdapter(universe=uni, api_key="k", api_secret="s")
    seq2 = [4980.0, 2980.0, 2980.0]
    monkeypatch.setattr(adp2, "_query_simple_earn_flexible_cash_once", lambda: seq2.pop(0) if seq2 else 2980.0)
    adp2._last_wallet_cash = 20.0
    adp2._fetch_simple_earn_flexible_cash_with_status(cur_wallet_cash=20.0)
    _, deg40 = adp2._fetch_simple_earn_flexible_cash_with_status(cur_wallet_cash=20.0)
    assert deg40 is True

    # 缺失必填数值字段严禁静默当 0.0
    with pytest.raises(RuntimeError, match="必填数值字段"):
        BinanceEquitySpotAdapter._parse_finite_float(None, "funding.free", required=True)
    with pytest.raises(RuntimeError, match="必填数值字段"):
        BinanceEquitySpotAdapter._parse_finite_float("", "simple_earn.totalAmount", required=True)


def test_r3_p0_b08_concurrent_sl_guard_and_flatten_no_double_sell_no_deadlock_and_status_nonblocking(tmp_path: Path) -> None:
    """R3 P0-B08: 15s 止损守护与 /flatten 并发平仓仅卖 1 次且零死锁；/status 不持有 _op_lock 阻塞止损。"""
    br = FakeEquityEarnBroker(funding_cash=500.0, earn_cash=0.0)
    started, go = threading.Event(), threading.Event()
    sells: List[tuple] = []
    spec_nvda = ContractSpec("NVDAUSDT", "TRADING", "US_EQUITY_SPOT", 0.01, 0.0001, 0.0001, 5.0, 2, 4)
    br.get_contract_specs = lambda syms: {"NVDAUSDT": spec_nvda}  # type: ignore[method-assign]
    br.get_book_ticker = lambda sym: (90.0, 90.1)  # type: ignore[method-assign]
    br.get_exchange_positions = lambda: {"NVDAUSDT": {"qty": 5.0}}  # type: ignore[method-assign]
    def guarded_close(sym, qty, spec, slip=0.0015):
        who = threading.current_thread().name
        sells.append((who, sym, qty))
        if who == "guard":
            started.set()
            go.wait(3.0)
        return ExecutionResult(True, sym, "EQUITY_CLOSE_LIMIT", qty, 90.0, "oid_nvda")
    br.close_position_protective = guarded_close  # type: ignore[method-assign]

    eng, db, _ = _make_engine(tmp_path / "b08", br, mode="paper", earn_enabled=False)
    db.open_new_position(PositionRecord("NVDAUSDT", "NVDA", "A", 5.0, 100.0, 95.0, 95.0, None, 100.0, "CLIENT_GUARD", "", "2026-12-10", 1))
    t = threading.Thread(target=eng.run_client_sl_guard, kwargs={"force_session_open": True}, name="guard")
    t.start()
    assert started.wait(3.0)
    # 主线程在 guard 仍停留在 close_position_protective 期间调用 flatten_all_positions，必须立刻返回且不双卖
    eng.flatten_all_positions("concurrent_test")
    go.set()
    t.join(5.0)
    assert sells == [("guard", "NVDAUSDT", 5.0)]

    # /status 不持有 _op_lock
    st_in = threading.Event()
    st_go = threading.Event()
    def slow_snap():
        st_in.set()
        st_go.wait(3.0)
        return AccountSnapshot(500.0, 500.0, 0.0, 0.0, 0)
    br.get_account_snapshot = slow_snap  # type: ignore[method-assign]
    t_st = threading.Thread(target=eng.handle_telegram_update, args=({"message": {"text": "/status"}},))
    t_st.start()
    assert st_in.wait(3.0)
    acquired = eng._op_lock.acquire(blocking=False)
    try:
        assert acquired is True
    finally:
        if acquired:
            eng._op_lock.release()
    st_go.set()
    t_st.join(5.0)


def test_r3_p0_b09_tier1_non_terminal_never_places_tier2_and_no_typeerror_retry(tmp_path: Path, monkeypatch) -> None:
    """R3 P0-B09: 一档撤单失败且仍为 NEW 时严禁补发二档；runner 用 inspect.signature 一次调用绝不捕获 TypeError 重发。"""
    uni = [SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "QQQ", "etf_pos", "正向指数ETF")]
    spec = ContractSpec("QQQUSDT", "TRADING", "US_EQUITY_SPOT", 0.01, 0.0001, 0.0001, 5.0, 2, 4)
    adp = BinanceEquitySpotAdapter(universe=uni, api_key="k", api_secret="s")
    placed: List[tuple] = []
    monkeypatch.setattr(adp, "_get_funding_symbol_balance", lambda s, *, fast=False: (Decimal(0), Decimal(0), True))
    monkeypatch.setattr(adp, "get_book_ticker", lambda s: (500.0, 500.0))
    monkeypatch.setattr(adp, "_place_equity_order", lambda **kw: (placed.append((kw["qty"], Decimal(str(kw["price"])))), "ord1")[1])
    monkeypatch.setattr(adp, "_poll_order_detail", lambda oid, timeout_sec=10.0: ("NEW", 0.0, 0.0))
    monkeypatch.setattr(adp, "_cancel_order", lambda oid: False)

    res = adp.open_position_with_protection("QQQUSDT", "CORE", 2.0, 0.0, spec, max_notional_budget=1000.0, max_cash_budget=1000.0)
    assert res.success is False
    assert len(placed) == 1
    assert sum(q * p for q, p in placed) <= 1000.0

    # runner 不捕获内部 TypeError 二次重发
    br = FakeEquityEarnBroker(funding_cash=1000.0, earn_cash=0.0)
    call_cnt = {"n": 0}
    def buggy_open(**kw):
        call_cnt["n"] += 1
        raise TypeError("internal_bug_after_order")
    br.open_position_with_protection = buggy_open  # type: ignore[method-assign]
    eng, _, _ = _make_engine(tmp_path / "b09_te", br, mode="paper", earn_enabled=False)
    with pytest.raises(TypeError, match="internal_bug_after_order"):
        eng._call_open_position_with_budget(
            symbol="QQQUSDT", engine="CORE", qty=1.0, initial_sl=0.0, spec=spec,
            entry_slippage_pct=0.0015, retry_slippage_pct=0.0025, pull_tp_r=2.5,
            sl_working_type="CONTRACT_PRICE", sl_price_protect=True,
            max_notional_budget=500.0, max_cash_budget=500.0,
        )
    assert call_cnt["n"] == 1


def test_r3_p0_b11_flatten_during_book_ticker_aborts_buy(tmp_path: Path) -> None:
    """R3 P0-B11: get_book_ticker 期间插入 flatten_all_positions 后，严禁继续发出 QQQ 买单。"""
    br = FakeEquityEarnBroker(funding_cash=1000.0, earn_cash=0.0)
    eng, db, _ = _make_engine(tmp_path / "b11", br, mode="live", earn_enabled=False)
    db.set_state("last_macro_json", json.dumps({"regime": 2}))
    def interrupting_ticker(sym: str):
        eng.flatten_all_positions("mid_ticker_interrupt")
        return (500.0, 500.0)
    br.get_book_ticker = interrupting_ticker  # type: ignore[method-assign]
    eng._run_market_open_locked(dry_run=False, exec_date_override="2026-12-14")
    assert db.is_paused() is True
    assert br.core_buys == []


def test_r3_p0_b14_queued_manual_and_same_batch_official_deduped(tmp_path: Path) -> None:
    """R3 P0-B14: 挂起手工出入金与同批到达的官方流水 1-to-1 去重，绝不双计份额或误触回撤熔断。"""
    db = StateDB(str(tmp_path / "b14.db"))
    db.ensure_nav_initialized(5000.0, now_ms=1000)
    now_ms = int(time.time() * 1000)
    db.set_state(
        "pending_manual_flows_json",
        json.dumps([{"external_id": "MANUAL:TG:7", "ts_ms": now_ms, "amount_usdt": 2000.0, "asset": "USDC", "note": "manual"}]),
    )
    class BatchBroker:
        def get_capital_flows(self, start_time_ms=None):
            return [{"external_id": "SUB:123", "ts_ms": now_ms, "amount_usdt": 2000.0, "asset": "USDC", "source": "BINANCE_SUB_TRANSFER", "note": "sub"}]
        def get_account_snapshot(self):
            return AccountSnapshot(7000.0, 7000.0, 0.0, 0.0, 0)
    r = sync_capital_and_nav(db, BatchBroker(), DummyNotifier(), mode="live", strategy_label="US", capital_cap_usdt=0.0, max_dd_breaker_pct=0.35, sync_passive_yield=False)
    eids = [x["external_id"] for x in db.get_recent_capital_flows(10)]
    assert r.shares == pytest.approx(7000.0, abs=1e-4)
    assert r.dd_pct == pytest.approx(0.0, abs=1e-4)
    assert eids == ["SUB:123"]
    assert db.get_state("pending_manual_flows_json", "") == ""


def test_r3_p1_p2_b04_b05_b06_b10_b12_b15_b16_b19_b20_b21_b22_b23_b25(tmp_path: Path, monkeypatch) -> None:
    """R3 全部 11 项 P1 + 3 项 P2 综合回归验证。"""
    uni = [SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "QQQ", "etf_pos", "正向指数ETF")]

    # B04: HTTP 502 + body {"code": -1021} 绝不按 -1021 重试
    adp4 = BinanceEquitySpotAdapter(universe=uni, api_key="k", api_secret="s")
    req_cnt = {"n": 0}
    class Fake502:
        status_code = 502
        text = '{"code": -1021, "msg": "bad gateway"}'
        def json(self): return {"code": -1021, "msg": "bad gateway"}
    monkeypatch.setattr(adp4.session, "request", lambda m, u, timeout=20: (req_cnt.__setitem__("n", req_cnt["n"] + 1), Fake502())[1])
    with pytest.raises(BinanceAPIError) as ei4:
        adp4._signed_request("POST", "/sapi/v1/simple-earn/flexible/subscribe", {"productId": "USDC001"})
    assert ei4.value.http_status == 502 and req_cnt["n"] == 1

    # B05 & B25: 有号/无号历史缺字段拒放行、incomplete 无号返回 UNKNOWN、空 expected_op_id CAS 拒绝
    adp5 = BinanceEquitySpotAdapter(universe=uni, api_key="k", api_secret="s")
    now_ms = int(time.time() * 1000)
    adp5._signed_request = lambda m, p, params=None, **kw: {  # type: ignore[method-assign]
        "total": 1, "rows": [{"purchaseId": "P1", "asset": "USDC", "productId": "USDC001", "status": "SUCCESS", "amount": "10.00", "sourceAccount": "SPOT", "time": now_ms}]
    }
    st5 = adp5.get_simple_earn_op_status("SUBSCRIBE", "P1", asset="USDC", product_id="USDC001", start_time_ms=now_ms - 5000, expected_wallet="FUNDING")
    assert st5["status"] == "FIELD_MISMATCH" and st5["terminal"] is False
    # 无号但 total=2 仅返回 1 行（incomplete=True）必须返回 UNKNOWN
    adp5._signed_request = lambda m, p, params=None, **kw: {  # type: ignore[method-assign]
        "total": 2, "rows": [{"purchaseId": "P2", "asset": "USDC", "productId": "USDC001", "status": "SUCCESS", "amount": "10.00", "sourceAccount": "FUNDING", "time": now_ms}]
    }
    st25 = adp5.get_simple_earn_op_status("SUBSCRIBE", "", asset="USDC", product_id="USDC001", start_time_ms=now_ms - 5000, expected_amount=10.0, expected_wallet="FUNDING")
    assert st25["status"] == "UNKNOWN" and st25.get("incomplete") is True

    br_cas = FakeEquityEarnBroker(funding_cash=1000.0, earn_cash=0.0)
    eng_cas, _, _ = _make_engine(tmp_path / "b05_cas", br_cas, mode="live", earn_enabled=True)
    eng_cas._set_pending_earn_op({"op_id": "real_op_1", "op_type": "SUBSCRIBE"})
    assert eng_cas._cas_update_pending_earn_op("", None) is False
    assert eng_cas._get_pending_earn_op() is not None

    # B06: 适配器预检异常返回 sent=False, unknown_outcome=False
    adp6 = BinanceEquitySpotAdapter(universe=uni, api_key="k", api_secret="s")
    monkeypatch.setattr(adp6, "get_simple_earn_product_info", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("net_err")))
    res6 = adp6.subscribe_simple_earn_flexible(10.0, asset="USDC", product_id="USDC001")
    assert res6["sent"] is False and res6.get("unknown_outcome") is False

    # B10: 快照活期显著高于直查时中止申购
    br10 = FakeEquityEarnBroker(funding_cash=1000.0, earn_cash=0.0)
    eng10, _, _ = _make_engine(tmp_path / "b10", br10, mode="live", earn_enabled=True, max_manage_usdt=500.0)
    acc10 = AccountSnapshot(1500.0, 1000.0, 0.0, 0.0, 0, funding_asset_free={"USDC": 1000.0}, funding_asset_free_complete=True, earn_balance_total=450.0)
    assert eng10._authorized_earn_subscribe_room(acc10, "USDC", cur_earn_fresh=Decimal("0.00")) is None

    # B12: 损坏 last_macro_json 返回 (-99, 0.0)，绝不默认牛市
    eng10.db.set_state("last_macro_json", "{broken_json")
    assert eng10._get_core_shield_frac() == (-99, 0.0)

    # B15: 实盘 flow_sync_degraded=True 时禁止份额化残缺流水、禁止覆盖 last_equity、禁止自动申购
    db15 = StateDB(str(tmp_path / "b15.db"))
    db15.ensure_nav_initialized(5000.0, now_ms=1000)
    class DegradedFlowBroker:
        last_flow_fetch_had_error = False
        def get_capital_flows(self, start_time_ms=None):
            self.last_flow_fetch_had_error = True
            return [{"external_id": "PARTIAL:1", "ts_ms": now_ms, "amount_usdt": 1000.0, "asset": "USDC", "source": "BINANCE_SUB_TRANSFER"}]
        def get_account_snapshot(self):
            return AccountSnapshot(6000.0, 6000.0, 0.0, 0.0, 0)
    r15 = sync_capital_and_nav(db15, DegradedFlowBroker(), DummyNotifier(), mode="live", strategy_label="US", capital_cap_usdt=0.0, max_dd_breaker_pct=0.35, sync_passive_yield=False)
    assert r15.flow_sync_degraded is True
    assert db15.has_capital_flow("PARTIAL:1") is False
    assert db15.get_nav_state()["last_equity"] == pytest.approx(5000.0)

    # B16: equity_spot 配置非 USDC 计价币抛 ValueError
    eng16, _, _ = _make_engine(tmp_path / "b16_strict", br_cas, mode="live", earn_enabled=False)
    eng16.settings["execution"]["equity_quote_asset"] = "USDT"
    with pytest.raises(ValueError, match="仅支持 USDC"):
        eng16._equity_quote_asset()

    # B19: get_capital_flows 遇到非字典行 [None] 必须置 last_flow_fetch_had_error=True
    adp19 = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
    adp19._signed_request = lambda m, p, params=None, **kw: [None]  # type: ignore[method-assign]
    adp19.get_capital_flows(start_time_ms=1000)
    assert adp19.last_flow_fetch_had_error is True

    # B20: 赎回预检抛异常也必须带 [中断恢复指引] 与 purchaseId
    class RedeemPreflightCrashAdapter:
        last_flow_fetch_had_error = False
        def check_api_restrictions(self): return {"checked": True, "enableWithdrawals": False, "enableSpotAndMarginTrading": True}
        def get_simple_earn_product_info(self, asset, product_id=None, force_refresh=False):
            return {"asset": "USDC", "productId": "USDC001", "status": "PURCHASING", "canPurchase": True, "canRedeem": True, "isSoldOut": False, "minPurchaseAmount": "0.01"}
        def get_simple_earn_personal_left_quota(self, pid): return 1000.0
        def _fetch_wallet_rows(self): return [{"_wallet": "funding", "asset": "USDC", "free": str(10.0 - self.subbed), "locked": "0", "freeze": "0"}]
        def get_simple_earn_flexible_balance(self, asset, product_id=None): return self.subbed
        def get_capital_flows(self, start_time_ms=None): return []
        subbed = 0.0
        def subscribe_simple_earn_flexible(self, amt, asset="USDC", product_id=None):
            self.subbed = float(amt)
            return {"success": True, "purchase_id": "P_CRASH"}
        def get_simple_earn_op_status(self, op_type, biz_id, **kw):
            return {"status": "SUCCESS", "terminal": True, "ok": True, "amount": 2.0, "record": {"purchaseId": "P_CRASH", "asset": "USDC", "productId": "USDC001", "amount": "2.00", "sourceAccount": "FUNDING", "time": now_ms}}
        def redeem_simple_earn_flexible(self, *a, **kw):
            raise RuntimeError("redeem_preflight_boom")
    with pytest.raises(RuntimeError, match=r"\[中断恢复指引\].*P_CRASH"):
        run_micro_verification(amount=2.0, adapter=RedeemPreflightCrashAdapter())

    # B21: TTL 缓存命中不推进 get_last_yield_covered_end_ms
    adp21 = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
    adp21._signed_request = lambda m, p, params=None, **kw: {"total": 0, "rows": []}  # type: ignore[method-assign]
    adp21.get_passive_yield_records(start_time_ms=now_ms - 3600_000, force_refresh=True)
    cov1 = adp21.get_last_yield_covered_end_ms()
    assert cov1 > 0
    time.sleep(0.02)
    adp21.get_passive_yield_records(start_time_ms=now_ms - 1800_000, force_refresh=False)
    assert adp21.get_last_yield_covered_end_ms() == cov1

    # B22: dashboard 与 StateDB 的 passive_yield 口径一致（剔除已绑定/已归档行）
    from datetime import datetime, timezone
    from bot.web.dashboard import _read_db_overview
    ym_now = datetime.now(timezone.utc).strftime("%Y-%m")
    db22 = StateDB(str(tmp_path / "b22_dash.db"))
    db22.record_passive_yield(f"{ym_now}-14T10:00:00Z", f"{ym_now}-14", "USDC", 1.25, "MANUAL", "M1", "手工")
    db22.record_official_passive_yield_atomic(f"{ym_now}-14T12:00:00Z", f"{ym_now}-14", "USDC", 1.25, "SIMPLE_EARN", "O1", "官方")
    db22.record_passive_yield(f"{ym_now}-01T00:00:00Z", f"{ym_now}-01", "USDC", 9.99, "SIMPLE_EARN", "PRE1", "BASELINE_PRE_INIT")
    ov22 = _read_db_overview(tmp_path / "b22_dash.db")
    assert ov22["monthly"]["passive_yield_usdt"] == pytest.approx(db22.get_total_passive_yield(), abs=1e-6)
    assert ov22["monthly"]["passive_yield_usdt"] == pytest.approx(1.25, abs=1e-6)

    # B23: _finalize_pending_earn_op 单事务原子清锁 + 记已消费 ID + 持久化冷却 + epoch 递增
    ep_before = int(eng_cas.db.get_state("simple_earn_op_epoch", "0") or 0)
    assert eng_cas._finalize_pending_earn_op("real_op_1", biz_id="BIZ_ATOMIC", rev_cd_sec=600.0) is True
    assert eng_cas._get_pending_earn_op() is None
    assert "BIZ_ATOMIC" in eng_cas._get_consumed_earn_biz_ids()
    assert int(eng_cas.db.get_state("simple_earn_reverse_cooldown_until_ms", "0") or 0) > 0
    assert int(eng_cas.db.get_state("simple_earn_op_epoch", "0") or 0) > ep_before


# ==============================================================================
# 四审八项 P0 独立对抗式回归测试（B01 / B03 / B07 / B08 / B09 / B11 / B14 / B15）
# ==============================================================================


def test_r4_p0_b01_late_flow_degrade_before_final_submit_blocks_buy(tmp_path: Path, monkeypatch) -> None:
    """R4 P0-B01: 适配器最后读价期间并发同步写入 flow_sync_degraded=1 时，最终门禁必须拦截买单（0 笔提交）。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    br = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
    adp = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
    placed: List[tuple] = []
    adp._get_funding_symbol_balance = lambda sym, *, fast=False: (Decimal(0), Decimal(0), True)  # type: ignore[method-assign]
    adp._cancel_order = lambda oid: False  # type: ignore[method-assign]
    adp._place_equity_order = lambda **kw: (placed.append((kw["symbol"], kw["qty"], Decimal(str(kw["price"])))), "O1")[1]  # type: ignore[method-assign]
    adp._poll_order_detail = lambda oid, timeout_sec=10.0: ("FILLED", 1.0, 500.0)  # type: ignore[method-assign]
    br.open_position_with_protection = adp.open_position_with_protection  # type: ignore[method-assign]

    eng, db, _ = _make_engine(tmp_path / "r4_b01", br, mode="live", earn_enabled=False, capital_cap_usdt=1000.0)
    db.ensure_nav_initialized(5000.0, now_ms=1000)
    db.set_state("last_macro_json", json.dumps({"regime": 2}))

    def degrading_quote(sym: str):
        def broken_flows(*a, **kw):
            br.last_flow_fetch_had_error = True
            return []
        br.get_capital_flows = broken_flows  # type: ignore[method-assign]
        st = eng._sync_nav_status(notify_flows=False, sync_passive_yield=False)
        assert st.flow_sync_degraded is True
        assert db.get_state("flow_sync_degraded") == "1"
        return (500.0, 500.0)

    adp.get_book_ticker = degrading_quote  # type: ignore[method-assign]
    eng.run_market_open(exec_date_override="2026-12-14")
    assert placed == []
    assert db.get_open_positions() == {}


def test_r4_p0_b03_stale_after_finalize_and_wallet_first_no_permanent_freeze(tmp_path: Path, monkeypatch) -> None:
    """R4 P0-B03: 申购结案后单侧旧钱包读绝不拉高 peak_nav 误熔断；赎回在途先见钱包到账后结案，恢复后 4 次真实快照均应可信。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    now_ms = int(time.time() * 1000)
    info = {
        "productId": "USDC001", "asset": "USDC", "canRedeem": True,
        "canPurchase": True, "isSoldOut": False, "status": "PURCHASING", "minPurchaseAmount": "0.01",
    }

    # 1) B03a: 申购 4980 结案 (20 / 4980) 后，下轮 Funding 暂返旧 5000 (合成 9980)，绝不写 1.996 假峰值
    adp1 = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
    adp1.get_simple_earn_product_info = lambda *a, **kw: info  # type: ignore[method-assign]
    adp1.get_simple_earn_personal_left_quota = lambda pid: Decimal("10000")  # type: ignore[method-assign]
    wallet = [5000.0, 0.0]
    stale = {"on": False}

    def wire1(m, path, p=None, **kw):
        if path.endswith("get-funding-asset"):
            return [{"asset": "USDC", "free": str(5000.0 if stale["on"] else wallet[0])}]
        if path.endswith("/position"):
            return {"rows": [{**info, "totalAmount": str(wallet[1])}], "total": 1}
        if path.endswith("/subscribe"):
            paid = float(p["amount"])
            wallet[0] -= paid
            wallet[1] += paid
            return {"success": True, "purchaseId": 21}
        if path.endswith("subscriptionRecord"):
            return {"rows": [{"amount": "4980", "status": "SUCCESS", "asset": "USDC", "productId": "USDC001", "sourceAccount": "FUNDING", "purchaseId": 21, "time": now_ms}], "total": 1}
        return []

    adp1._signed_request = wire1  # type: ignore[method-assign]
    eng1, db1, _ = _make_engine(tmp_path / "r4_b03a", adp1, mode="live", earn_enabled=True, capital_cap_usdt=0.0)
    db1.ensure_nav_initialized(5000.0, now_ms=1000)
    sub_res = eng1._sweep_idle_cash_to_simple_earn("test")
    assert sub_res is not None and eng1._get_pending_earn_op() is None
    stale["on"] = True
    st_stale = eng1._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert st_stale.snapshot_untrusted is True
    assert db1.get_nav_state()["peak_nav"] == pytest.approx(1.0, abs=1e-6)
    stale["on"] = False
    wd1 = eng1.run_watchdog(skip_yield_sync=True)
    assert wd1["tripped"] is False
    assert wd1["dd_pct"] == pytest.approx(0.0, abs=1e-4)
    assert db1.get_state("breaker_latched", "0") != "1"

    # 2) B03b (2.4 到账仍冻结): 赎回 4000 在途时先读到 Funding=4020/Earn=4980，结案后 4 次 (4020/980) 必须全为可信
    adp2 = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
    state2 = {"f": 20.0, "e": 4980.0}

    def wire2(m, path, p=None, **kw):
        if path.endswith("get-funding-asset"):
            return [{"asset": "USDC", "free": str(state2["f"])}]
        if path.endswith("/position"):
            return {"rows": [{**info, "totalAmount": str(state2["e"])}], "total": 1}
        return []

    adp2._signed_request = wire2  # type: ignore[method-assign]
    eng2, db2, _ = _make_engine(tmp_path / "r4_b03b", adp2, mode="live", earn_enabled=True, capital_cap_usdt=1000.0)
    db2.ensure_nav_initialized(5000.0, now_ms=1000)
    st0 = eng2._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert st0.snapshot_untrusted is False
    eng2._set_pending_earn_op({
        "op_id": "op_b03b", "op_type": "REDEEM", "asset": "USDC", "product_id": "USDC001",
        "amount": 4000.0, "amount_str": "4000.00", "status": "HIST_DONE_WAIT_BALANCE",
        "biz_id": "R1", "created_ms": now_ms, "baseline_funding": 20.0, "baseline_earn": 4980.0,
    })
    state2["f"] = 4020.0
    st_mid = eng2._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert st_mid.snapshot_untrusted is True
    state2["e"] = 980.0
    assert eng2._reconcile_pending_earn_op() is True
    assert eng2._get_pending_earn_op() is None
    for _ in range(4):
        st_ok = eng2._sync_nav_status(notify_flows=False, sync_passive_yield=False)
        assert st_ok.real_equity == pytest.approx(5000.0, abs=1e-4)
        assert st_ok.snapshot_untrusted is False
        assert st_ok.tripped is False


def test_r4_p0_b07_restart_empty_page_gradual_drop_and_real_loss_control(tmp_path: Path, monkeypatch) -> None:
    """R4 P0-B07: 重启首读 Earn 空页、分段小跌 (4980->4300->3700->3200) 均禁误熔断；真实持仓暴跌 40% 仍正常熔断；真实官方提现正常折算份额。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    now_ms = int(time.time() * 1000)

    def mk_adp(fund_seq, earn_seq, sub_flows=None):
        adp = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
        fs, es = list(fund_seq), list(earn_seq)

        def wire(m, path, p=None, **kw):
            if path.endswith("get-funding-asset"):
                return [{"asset": "USDC", "free": str(fs.pop(0) if len(fs) > 1 else fs[0])}]
            if path.endswith("/position"):
                v = es.pop(0) if len(es) > 1 else es[0]
                return {"rows": [{"asset": "USDC", "productId": "USDC001", "totalAmount": str(v)}]} if v else {"rows": []}
            if path.endswith("subUserHistory") and sub_flows is not None:
                return list(sub_flows)
            return []

        adp._signed_request = wire  # type: ignore[method-assign]
        return adp

    # 1) 重启首读空页：重建适配器后 Earn=0，持久化基线拦截 99.6% 虚跌
    eng, db, _ = _make_engine(tmp_path / "r4_b07_restart", mk_adp([20], [4980]), mode="live", earn_enabled=True)
    db.ensure_nav_initialized(5000.0, now_ms=1000)
    s0 = eng._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert s0.snapshot_untrusted is False
    eng.broker = mk_adp([20], [0])
    s1 = eng._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert s1.snapshot_untrusted is True and s1.tripped is False
    wd = eng.run_watchdog(skip_yield_sync=True)
    assert wd["tripped"] is False and db.get_state("breaker_latched", "0") != "1"

    # 2) 分段小跌：4980 -> 4300 -> 3700 -> 3200，绝不绕过保护触发熔断
    eng2, db2, _ = _make_engine(tmp_path / "r4_b07_gradual", mk_adp([20], [4980, 4300, 4300, 3700, 3700, 3200, 3200]), mode="live", earn_enabled=True)
    db2.ensure_nav_initialized(5000.0, now_ms=1000)
    res_seq = [eng2._sync_nav_status(notify_flows=False, sync_passive_yield=False) for _ in range(4)]
    assert res_seq[0].snapshot_untrusted is False
    assert all(r.snapshot_untrusted is True and r.tripped is False for r in res_seq[1:])

    # 3) 对照组 A：真实股票持仓亏损 40%（Earn 未减少）仍必须触发 35% 熔断
    br_loss = FakeEquityEarnBroker(funding_cash=20.0, earn_cash=0.0, qqq_qty=10.0, qqq_px=498.0)
    eng3, db3, _ = _make_engine(tmp_path / "r4_b07_real_loss", br_loss, mode="live", earn_enabled=False)
    db3.ensure_nav_initialized(5000.0, now_ms=1000)
    assert eng3._sync_nav_status(notify_flows=False, sync_passive_yield=False).tripped is False
    br_loss.qqq_px = 300.0  # 权益 5000 -> 3020, dd=39.6%
    st_loss = eng3._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert st_loss.snapshot_untrusted is False
    assert st_loss.tripped is True

    # 4) 对照组 B：真实外部提现 4000（Earn 4980 -> 980 且有官方 SUB:-4000 流水）应正常折算份额且不熔断
    adp_wd = mk_adp([20], [4980])
    eng4, db4, _ = _make_engine(tmp_path / "r4_b07_real_wd", adp_wd, mode="live", earn_enabled=True)
    db4.ensure_nav_initialized(5000.0, now_ms=1000)
    assert eng4._sync_nav_status(notify_flows=False, sync_passive_yield=False).snapshot_untrusted is False
    eng4.broker = mk_adp([20], [980], sub_flows=[{"tranId": "WD4000", "asset": "USDC", "qty": "4000", "type": 2, "time": now_ms}])
    st_wd = eng4._sync_nav_status(notify_flows=False, sync_passive_yield=False)
    assert st_wd.snapshot_untrusted is False
    assert st_wd.tripped is False
    assert st_wd.nav == pytest.approx(1.0, abs=1e-4)
    assert st_wd.shares == pytest.approx(1000.0, abs=1e-4)


def test_r4_p0_b08_stale_flatten_sell_pending_cancel_and_post_close_lock(tmp_path: Path, monkeypatch) -> None:
    """R4 P0-B08: 全平取锁后重查实时仓防旧数双卖；卖单撤单仍 NEW 时 RTH/延长时段均禁发二单；盘后慢快照不持 _op_lock。"""
    # 1) sell RTH & extended: 撤单失败且仍 NEW 时只发 1 笔卖单
    spec = ContractSpec("NVDAUSDT", "TRADING", "EQUITY_SPOT", 0.01, 0.0001, 0.0001, 5.0, 2, 4)
    for rth in (True, False):
        adp = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
        orders: List[tuple] = []
        adp._get_funding_symbol_balance = lambda s, *, fast=False: (Decimal("5.0"), Decimal("0.0"), True)
        adp._get_funding_symbol_qty = lambda s: 5.0  # type: ignore[method-assign]
        adp.cancel_all_orders = lambda s: None  # type: ignore[method-assign]
        adp._cancel_order = lambda oid: False  # type: ignore[method-assign]
        adp.get_book_ticker = lambda s: (100.0, 100.0)  # type: ignore[method-assign]
        adp._place_equity_order = lambda **kw: (orders.append((kw["order_type"], kw["qty"], kw.get("price"))), "S1")[1]  # type: ignore[method-assign]
        adp._poll_order_detail = lambda oid, timeout_sec=10.0: ("NEW", 0.0, 0.0)  # type: ignore[method-assign]
        monkeypatch.setattr("bot.exchange.binance_equity_spot.is_nyse_rth_now", lambda _r=rth: _r)
        res = adp.close_position_protective("NVDAUSDT", 5.0, spec)
        assert len(orders) == 1
        assert res.action == "EQUITY_CLOSE_PENDING_CANCEL"
        assert res.success is False

    # 2) stale flatten: flatten 在 get_contract_specs 停住期间 SL 守护已卖完，flatten 恢复后不得再次卖出
    br = FakeEquityEarnBroker(funding_cash=4600.0, earn_cash=0.0, nvda_px=80.0)
    br.sat_qtys["NVDAUSDT"] = 5.0
    eng, db, _ = _make_engine(tmp_path / "r4_b08_stale", br, mode="live", earn_enabled=False)
    db.open_new_position(PositionRecord("NVDAUSDT", "NVDA", "A", 5.0, 100.0, 90.0, 90.0, None, 100.0, "CLIENT", "", "2026-12-14", 1))
    ready, go = threading.Event(), threading.Event()
    orig_specs = br.get_contract_specs
    def slow_specs(*a, **kw):
        if threading.current_thread().name == "flatten":
            ready.set()
            assert go.wait(4.0)
        return orig_specs(*a, **kw)
    br.get_contract_specs = slow_specs  # type: ignore[method-assign]
    sells: List[tuple] = []
    orig_close = br.close_position_protective
    def tracked_close(sym, q, *a, **kw):
        sells.append((threading.current_thread().name, sym, q))
        return orig_close(sym, q, *a, **kw)
    br.close_position_protective = tracked_close  # type: ignore[method-assign]
    out_f: List[Dict] = []
    t = threading.Thread(target=lambda: out_f.append(eng.flatten_all_positions()), name="flatten")
    t.start()
    assert ready.wait(3.0)
    eng.run_client_sl_guard(force_session_open=True)
    go.set()
    t.join(5.0)
    assert len(sells) == 1
    assert out_f[0]["failed"] == []

    # 3) post close lock: 盘后末尾慢快照期间 _op_lock 必须可立即获取（不阻塞 15s 止损守护）
    from types import SimpleNamespace
    from unittest.mock import Mock
    br_pc = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
    eng_pc, db_pc, _ = _make_engine(tmp_path / "r4_b08_pc", br_pc, mode="live", earn_enabled=False)
    eng_pc.strategy.evaluate_post_close = Mock(return_value=SimpleNamespace(
        signal_date="2026-12-14", trailing_updates=[], exit_plans=[], new_candidates=[],
        macro=SimpleNamespace(regime=0, regime_text="test", qqq_close=400, vix_close=32),
    ))
    eng_pc.fetcher = Mock()
    eng_pc.fetcher.fetch_universe_daily.return_value = ([], [], [], {}, {})
    pc_ready, pc_go = threading.Event(), threading.Event()
    orig_snap = br_pc.get_account_snapshot
    def slow_pc_snap():
        if db_pc.get_state("last_post_close_date") == "2026-12-14":
            pc_ready.set()
            assert pc_go.wait(4.0)
        return orig_snap()
    br_pc.get_account_snapshot = slow_pc_snap  # type: ignore[method-assign]
    t_pc = threading.Thread(target=eng_pc.run_post_close)
    t_pc.start()
    assert pc_ready.wait(3.0)
    got = eng_pc._op_lock.acquire(timeout=0.15)
    if got:
        eng_pc._op_lock.release()
    pc_go.set()
    t_pc.join(5.0)
    assert got is True


def test_r4_p0_b09_unresolved_buy_blocks_next_symbol_and_qqq_budget_exceed(tmp_path: Path, monkeypatch) -> None:
    """R4 P0-B09: 卫星 NVDA 买单撤单超时仍为 NEW 时，必须持久化未决买单并阻断 QQQ/后续买单，总限价名义额严禁超过 1000 封顶。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    br = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
    adp = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
    placed: List[tuple] = []
    adp._get_funding_symbol_balance = lambda s, *, fast=False: (Decimal(0), Decimal(0), True)  # type: ignore[method-assign]
    adp._cancel_order = lambda oid: False  # type: ignore[method-assign]
    adp.get_book_ticker = br.get_book_ticker  # type: ignore[method-assign]
    adp._place_equity_order = lambda **kw: (placed.append((kw["symbol"], kw["qty"], Decimal(str(kw["price"])))), str(len(placed)))[1]  # type: ignore[method-assign]
    adp._poll_order_detail = lambda oid, timeout_sec=10.0: ("NEW", 0.0, 0.0)  # type: ignore[method-assign]
    br.open_position_with_protection = adp.open_position_with_protection  # type: ignore[method-assign]

    eng, db, _ = _make_engine(tmp_path / "r4_b09", br, mode="live", earn_enabled=False, capital_cap_usdt=1000.0)
    db.ensure_nav_initialized(5000.0, now_ms=1000)
    db.set_state("last_macro_json", json.dumps({"regime": 2}))
    db.save_pending_signals(
        [SignalCandidate("2026-12-13", "NVDAUSDT", "NVDA", "tech_us", "A", 100.0, 90.0, 5.0, 5.0, 0.2)],
        "2026-12-14",
    )
    eng.run_market_open(exec_date_override="2026-12-14")
    tot_notional = sum(q * p for _, q, p in placed)
    assert len(placed) == 1 and placed[0][0] == "NVDAUSDT"
    assert tot_notional <= 1000.0 + 1e-6
    assert eng._has_unresolved_buy_orders() is True


def test_r4_p0_b11_flatten_while_working_command_open_orders_and_pause_before_redeem(tmp_path: Path, monkeypatch) -> None:
    """R4 P0-B11: 买单查单途中全平必报未决且晚到成交自动二次全平；/flatten 查挂单不返空；读 Funding 途中 /pause 或超时绝不发赎回 POST。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)

    # 1) flatten while working: QQQ 买单等待查单期间调用 flatten_all_positions
    br = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
    adp = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
    placed: List[tuple] = []
    flatten_ret: List[Dict] = []
    adp._get_funding_symbol_balance = lambda s, *, fast=False: (Decimal(0), Decimal(0), True)  # type: ignore[method-assign]
    adp._cancel_order = lambda oid: False  # type: ignore[method-assign]
    adp.get_book_ticker = br.get_book_ticker  # type: ignore[method-assign]
    adp._place_equity_order = lambda **kw: (placed.append((kw["symbol"], kw["qty"], Decimal(str(kw["price"])))), "O_WORK")[1]  # type: ignore[method-assign]
    br.open_position_with_protection = adp.open_position_with_protection  # type: ignore[method-assign]
    eng, db, _ = _make_engine(tmp_path / "r4_b11_work", br, mode="live", earn_enabled=False, capital_cap_usdt=1000.0)
    db.ensure_nav_initialized(5000.0, now_ms=1000)
    db.set_state("last_macro_json", json.dumps({"regime": 2}))

    def poll_with_flatten(oid, timeout_sec=10.0):
        flatten_ret.append(eng.flatten_all_positions("mid_order_flatten"))
        # M01：撤单尚无终态，之后才真实记入模拟钱包，避免仅凭初始空仓假通过。
        br.qqq_qty = float(placed[-1][1])
        return ("FILLED", br.qqq_qty, 500.0)

    adp._poll_order_detail = poll_with_flatten  # type: ignore[method-assign]
    eng.run_market_open(exec_date_override="2026-12-14")
    assert flatten_ret and len(flatten_ret[0]["pending_orders"]) >= 1 and len(flatten_ret[0]["failed"]) >= 1
    assert flatten_ret[0]["paused"] is True and flatten_ret[0]["closed"] == []
    assert flatten_ret[0]["pending_orders"][0]["order_id"] == "O_WORK"
    assert flatten_ret[0]["pending_orders"][0] in flatten_ret[0]["failed"]
    assert len(placed) == 1 and placed[0][1] > 0
    assert br.core_sells == [pytest.approx(float(placed[0][1]) * br.qqq_px)]
    assert br.qqq_qty == 0 and not eng._get_pending_buy_orders()
    assert db.is_paused() is True
    assert db.get_open_positions() == {}

    # 2) /flatten 指令在空仓但存在活动买单时必须提示确认，不得返回 FLATTEN_EMPTY
    br2 = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
    br2.get_open_orders = lambda symbol=None: [{"symbol": "QQQUSDT", "side": "BUY", "status": "NEW", "orderId": "W1"}]  # type: ignore[method-assign]
    eng2, _, _ = _make_engine(tmp_path / "r4_b11_cmd", br2, mode="live", earn_enabled=False)
    assert eng2.handle_telegram_update({"message": {"text": "/flatten"}}) == "FLATTEN_PROMPTED"

    # 3) 赎回读 Funding 时超时或被 /pause，POST /redeem 必须为 0 且不残留 SENT_UNKNOWN
    info = {
        "productId": "USDC001", "asset": "USDC", "canRedeem": True,
        "canPurchase": True, "isSoldOut": False, "status": "PURCHASING", "minPurchaseAmount": "0.01",
    }
    for case in ("fail", "pause"):
        adp3 = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
        adp3.get_simple_earn_product_info = lambda *a, **kw: info  # type: ignore[method-assign]
        adp3.get_simple_earn_flexible_balance = lambda *a, **kw: 4980.0  # type: ignore[method-assign]
        writes: List[str] = []

        def wire3(m, path, p=None, **kw):
            if path.endswith("get-funding-asset"):
                return [{"asset": "USDC", "free": "20"}]
            if path.endswith("/position"):
                return {"rows": [{**info, "totalAmount": "4980"}], "total": 1}
            if path.endswith("/redeem"):
                writes.append(str(p.get("amount")))
                return {"success": True, "redeemId": 123}
            return []

        adp3._signed_request = wire3  # type: ignore[method-assign]
        eng3, db3, _ = _make_engine(tmp_path / f"r4_b11_{case}", adp3, mode="live", earn_enabled=True, capital_cap_usdt=1000.0)
        eng3.earn_sweep_cfg["redeem_wait_sec"] = 10.0
        db3.ensure_nav_initialized(5000.0, now_ms=1000)
        db3.set_state("last_macro_json", json.dumps({"regime": 2}))

        def funding_gate(*a, _c=case, _e=eng3, **kw):
            if _c == "fail":
                raise TimeoutError("last funding")
            _e.handle_telegram_update({"message": {"text": "/pause"}})
            return 20.0

        adp3.get_funding_asset_free = funding_gate  # type: ignore[method-assign]
        eng3.run_pre_open_earn_redeem(exec_date_override="2026-12-14")
        assert writes == []
        assert eng3._get_pending_earn_op() is None
        if case == "pause":
            assert db3.is_paused() is True


def test_r4_p0_b14_manual_deposit_torn_read_and_nan_rejected(tmp_path: Path, monkeypatch) -> None:
    """R4 P0-B14: 手工 /deposit 跨越完整申购时 epoch 拦截撕裂读重读（峰值保持 1、无误熔断）；/deposit NaN 被拒绝且不污染账本。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    now_ms = int(time.time() * 1000)
    info = {
        "productId": "USDC001", "asset": "USDC", "canRedeem": True,
        "canPurchase": True, "isSoldOut": False, "status": "PURCHASING", "minPurchaseAmount": "0.01",
    }

    # 1) B14a: /deposit 100 读完钱包 5100 停住，另一线程完成 5080 申购后恢复，必须重读得到份额 5100、峰值 1.0、回撤 0
    adp = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")
    adp.get_simple_earn_product_info = lambda *a, **kw: info  # type: ignore[method-assign]
    adp.get_simple_earn_personal_left_quota = lambda pid: Decimal("10000")  # type: ignore[method-assign]
    wallet = [5100.0, 0.0]
    ready, go = threading.Event(), threading.Event()

    def wire(m, path, p=None, **kw):
        if path.endswith("get-funding-asset"):
            return [{"asset": "USDC", "free": str(wallet[0])}]
        if path.endswith("/position"):
            if threading.current_thread().name == "manual_dep" and not ready.is_set():
                ready.set()
                assert go.wait(4.0)
            return {"rows": [{**info, "totalAmount": str(wallet[1])}], "total": 1}
        if path.endswith("/subscribe"):
            paid = float(p["amount"])
            wallet[0] -= paid
            wallet[1] += paid
            return {"success": True, "purchaseId": 21}
        if path.endswith("subscriptionRecord"):
            return {"rows": [{"amount": "5080", "status": "SUCCESS", "asset": "USDC", "productId": "USDC001", "sourceAccount": "FUNDING", "purchaseId": 21, "time": now_ms}], "total": 1}
        return []

    adp._signed_request = wire  # type: ignore[method-assign]
    eng, db, _ = _make_engine(tmp_path / "r4_b14a", adp, mode="live", earn_enabled=True, capital_cap_usdt=0.0)
    db.ensure_nav_initialized(5000.0, now_ms=1000)
    dep_res: List[str] = []
    t = threading.Thread(
        target=lambda: dep_res.append(eng.handle_telegram_update({"message": {"text": "/deposit 100", "message_id": 99}})),
        name="manual_dep",
    )
    t.start()
    assert ready.wait(3.0)
    eng._sweep_idle_cash_to_simple_earn("test")
    go.set()
    t.join(5.0)
    assert dep_res == ["DEPOSIT"]
    assert db.get_nav_state()["peak_nav"] == pytest.approx(1.0, abs=1e-6)
    assert db.get_nav_state()["shares"] == pytest.approx(5100.0, abs=1e-4)
    wd = eng.run_watchdog(skip_yield_sync=True)
    assert wd["tripped"] is False and db.get_state("breaker_latched", "0") != "1"

    # 2) B14b: /deposit NaN 必须被入口与账本/事务底线拒绝
    br_nan = FakeEquityEarnBroker(funding_cash=5100.0, earn_cash=0.0)
    eng_n, db_n, _ = _make_engine(tmp_path / "r4_b14b", br_nan, mode="live", earn_enabled=False)
    db_n.ensure_nav_initialized(5000.0, now_ms=1000)
    assert eng_n.handle_telegram_update({"message": {"text": "/deposit NaN", "message_id": 81}}) == "FLOW_ERROR"
    assert db_n.get_nav_state()["net_principal"] == pytest.approx(5000.0)
    assert db_n.get_nav_state()["shares"] == pytest.approx(5000.0)
    with pytest.raises(ValueError):
        db_n.save_nav_state_atomic(shares=float("nan"), peak_nav=1.0, net_principal=5000.0, last_equity=5000.0)


def test_r4_p0_b15_malformed_capital_flow_dict_nan_and_missing_status_degrade(tmp_path: Path, monkeypatch) -> None:
    """R4 P0-B15: 主子划转缺 qty、qty=NaN、充提缺 status 均必须置 flow_sync_degraded=True 保持旧基线不误熔断。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    now_ms = int(time.time() * 1000)

    for case in ("missing_qty", "nan_qty", "dep_missing_status", "wd_missing_status"):
        adp = BinanceEquitySpotAdapter(universe=[], api_key="k", api_secret="s")

        def wire(m, path, p=None, _c=case, **kw):
            if path.endswith("get-funding-asset"):
                return [{"asset": "USDC", "free": "3000"}]
            if path.endswith("/position"):
                return {"rows": []}
            if path.endswith("subUserHistory"):
                if _c == "missing_qty":
                    return [{"asset": "USDC", "type": 2, "time": now_ms, "tranId": 71}]
                if _c == "nan_qty":
                    return [{"asset": "USDC", "qty": "NaN", "type": 2, "time": now_ms, "tranId": 72}]
                return []
            if path.endswith("hisrec") and _c == "dep_missing_status":
                return [{"id": "D1", "coin": "USDC", "amount": "500", "insertTime": now_ms}]
            if path.endswith("withdraw/history") and _c == "wd_missing_status":
                return [{"id": "W1", "coin": "USDC", "amount": "2000", "applyTime": now_ms}]
            return []

        adp._signed_request = wire  # type: ignore[method-assign]
        eng, db, _ = _make_engine(tmp_path / f"r4_b15_{case}", adp, mode="live", earn_enabled=False)
        db.ensure_nav_initialized(5000.0, now_ms=1000)
        st = eng._sync_nav_status(notify_flows=False, sync_passive_yield=False)
        assert st.flow_sync_degraded is True, f"{case} 未标记 flow_sync_degraded"
        assert st.tripped is False
        assert math.isfinite(db.get_nav_state()["net_principal"])
        assert db.get_nav_state()["last_equity"] == pytest.approx(5000.0)
        wd = eng.run_watchdog(skip_yield_sync=True)
        assert wd["tripped"] is False
        assert db.get_state("breaker_latched", "0") != "1"


@pytest.mark.parametrize("initially_paused", [False, True])
def test_r5_b11_flatten_prompt_and_cancel(tmp_path, initially_paused):
    broker = FakeEquityEarnBroker(100, 0)
    broker.get_open_orders = Mock(return_value=[{"symbol": "QQQUSDT", "orderId": "W1", "side": "BUY"}])
    eng, db, _ = _make_engine(tmp_path, broker)
    db.set_paused(initially_paused)

    def prompt():
        assert eng.handle_telegram_update({"message": {"text": "/flatten"}}) == "FLATTEN_PROMPTED"
        assert db.is_paused()
        return json.loads(db.get_state("pending_flatten_json"))

    def cancel(token):
        return eng.handle_telegram_update({"callback_query": {"data": f"FLATTEN_CANCEL:{token}"}})

    first, second = prompt(), prompt()
    assert second["prev_paused"] is initially_paused
    assert cancel(first["token"]) == "FLATTEN_EXPIRED" and db.is_paused()
    assert cancel(second["token"]) == "FLATTEN_CANCELLED"
    assert db.is_paused() is initially_paused
    third = prompt()
    eng.handle_telegram_update({"message": {"text": "/pause"}})
    assert cancel(third["token"]) == "FLATTEN_CANCELLED" and db.is_paused()
    db.set_paused(False)
    broker.get_open_orders = Mock(side_effect=TimeoutError("查单超时"))
    expired = prompt()
    db.set_state("pending_flatten_json", json.dumps(dict(expired, expires_at=0)))
    assert cancel(expired["token"]) == "FLATTEN_EXPIRED" and db.is_paused()


def _r5_redeem_row(**changes):
    row = dict(asset="USDC", projectId="USDC001", redeemId="R1", amount="100.00",
               destAccount="FUND", time=int(time.time() * 1000), status="FAILED")
    return dict(row, **changes)


def test_r5_b05_known_id_rejects_wrong_amount_and_wallet(tmp_path):
    adp = BinanceEquitySpotAdapter([], api_key="k", api_secret="s")
    eng, _, _ = _make_engine(tmp_path, adp)
    eng._set_pending_earn_op(dict(op_id="op", op_type="REDEEM", biz_id="R1", asset="USDC",
                                  product_id="USDC001", created_ms=int(time.time() * 1000),
                                  amount_str="100.00", status="ACCEPTED"))
    for row in (_r5_redeem_row(status="PAID", amount="1"), _r5_redeem_row(destAccount="SPOT"),
                _r5_redeem_row(amount="1"), _r5_redeem_row(time=None)):
        adp._signed_request = Mock(return_value={"rows": [row], "total": 1})
        assert eng._reconcile_pending_earn_op() is False
        assert eng._get_pending_earn_op()["status"] == "ACCEPTED"
        adp._signed_request.assert_called_once()
    adp._signed_request = Mock(return_value={"rows": [_r5_redeem_row()], "total": 1})
    assert not adp.get_simple_earn_op_status("REDEEM", "R1", expected_wallet="SPOT")["terminal"]
    assert eng._reconcile_pending_earn_op() and eng._get_pending_earn_op() is None


@pytest.mark.parametrize("ok", [True, False])
def test_r5_b05_no_id_never_finalizes(tmp_path, ok):
    broker = FakeEquityEarnBroker(20, 80)
    eng, _, _ = _make_engine(tmp_path, broker)
    pending = dict(op_id="op", op_type="SUBSCRIBE", amount_str="80.00", status="SENT_UNKNOWN",
                   created_ms=int(time.time() * 1000), baseline_funding=100, baseline_earn=0)
    eng._set_pending_earn_op(pending)
    broker.get_simple_earn_op_status = Mock(return_value=dict(terminal=True, ok=ok, biz_id=""))
    assert not eng._reconcile_pending_earn_op()
    assert eng._get_pending_earn_op() == pending


def test_r5_b10_concurrent_redeem_epoch_and_locked_daily_cap(tmp_path, monkeypatch):
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    broker = FakeEquityEarnBroker(20, 4980)
    eng, db, _ = _make_engine(tmp_path, broker, max_manage_usdt=100)
    db.set_state("last_macro_json", '{"regime":2}')
    day = "2026-12-14"
    read_cap = eng._get_daily_redeemed_amount
    ready, go = threading.Event(), threading.Event()
    worker_reads = []

    def read_while_racing(date):
        value = read_cap(date)
        if threading.current_thread() is worker:
            worker_reads.append(value)
            ready.set()
            assert go.wait(5)
        return value

    eng._get_daily_redeemed_amount = read_while_racing
    worker = threading.Thread(target=eng.run_pre_open_earn_redeem, kwargs={"exec_date_override": day})
    worker.start()
    try:
        assert ready.wait(5)
        eng.run_pre_open_earn_redeem(exec_date_override=day)
    finally:
        go.set()
        worker.join(5)
    assert not worker.is_alive()
    assert broker.redeem_calls == [100.0] and read_cap(day) == Decimal("100.00")
    # 旧预检因 epoch 变化直接退出，不应再次读取日额度。
    assert worker_reads == [Decimal("0")]
    assert not eng._get_pending_earn_op()


def test_r5_b10_locked_cap_truncates_both_intent_and_post(tmp_path, monkeypatch):
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    broker = FakeEquityEarnBroker(20, 4980, redeem_never_settles=True)
    eng, db, _ = _make_engine(tmp_path, broker, max_manage_usdt=100)
    db.set_state("last_macro_json", '{"regime":2}')
    eng._get_daily_redeemed_amount = Mock(side_effect=[Decimal("0"), Decimal("85.75")])
    eng.run_pre_open_earn_redeem(exec_date_override="2026-12-14")
    assert broker.redeem_calls == [14.25]
    pending = eng._get_pending_earn_op()
    assert pending["amount"] == 14.25 and pending["amount_str"] == "14.25"


def test_r5_b12_invalid_macro_and_satellite_liquidity(tmp_path, monkeypatch):
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    broker = FakeEquityEarnBroker(20, 4980)
    eng, db, _ = _make_engine(tmp_path, broker)
    day = "2026-12-14"
    for value in (True, False, 2.9, 2.0, "2", -2, 3):
        db.set_state("last_macro_json", json.dumps({"regime": value}))
        assert eng._get_core_shield_frac() == (-99, 0.0)
    eng.core_cfg["enabled"] = False
    signal = SignalCandidate(day, "NVDAUSDT", "英伟达", "tech_us", "A", 100, 90, 5, 5, 0.25, reason="突破")
    db.save_pending_signals([signal], exec_date=day, approval_status="AUTO")
    broker.get_24h_quote_volumes = Mock(return_value={"NVDAUSDT": 0})
    eng.run_pre_open_earn_redeem(exec_date_override=day)
    broker.get_24h_quote_volumes.assert_called_once()
    assert broker.redeem_calls == []
    broker.get_24h_quote_volumes.return_value = {"NVDAUSDT": 1000}
    eng.run_pre_open_earn_redeem(exec_date_override=day)
    assert len(broker.redeem_calls) == 1


def _r5_product():
    return dict(productId="USDC001", asset="USDC", canPurchase=True, canRedeem=True,
                isSoldOut=False, status="PURCHASING", minPurchaseAmount="0.01")


def test_r5_b18_minimum_and_b05_immediate_history(tmp_path):
    adp = BinanceEquitySpotAdapter([], api_key="k", api_secret="s")
    adp.get_account_snapshot = FakeEquityEarnBroker(100, 0).get_account_snapshot
    adp.get_simple_earn_flexible_balance = Mock(return_value=0)
    adp.get_simple_earn_personal_left_quota = Mock(return_value=Decimal("1000"))
    adp._signed_request = Mock(return_value={"success": True, "purchaseId": "P1"})
    eng, _, _ = _make_engine(tmp_path, adp)
    for minimum in (None, "", "abc", "NaN", "Infinity", "-1", "0", "100"):
        info = _r5_product()
        if minimum is None:
            del info["minPurchaseAmount"]
        else:
            info["minPurchaseAmount"] = minimum
        adp.get_simple_earn_product_info = Mock(return_value=info)
        direct = adp.subscribe_simple_earn_flexible("80")
        assert direct["skipped"] and not direct["sent"]
        assert eng._sweep_idle_cash_to_simple_earn("最低额") is None
        assert adp.get_simple_earn_product_info.call_count == 2
        assert not eng._get_pending_earn_op()
        adp._signed_request.assert_not_called()
    adp.get_simple_earn_product_info.return_value = dict(_r5_product(), minPurchaseAmount="80")
    adp.get_simple_earn_op_status = Mock(return_value={"terminal": False})
    eng._sweep_idle_cash_to_simple_earn("恰好达标")
    adp._signed_request.assert_called_once()
    assert adp._signed_request.call_args.args[2]["amount"] == "80.00"
    call = adp.get_simple_earn_op_status.call_args
    assert call.args == ("SUBSCRIBE", "P1")
    assert call.kwargs["expected_wallet"] == "FUNDING" and call.kwargs["expected_amount"] == Decimal("80")


def test_r5_b25_incomplete_candidate_and_total_drift():
    adp = BinanceEquitySpotAdapter([], api_key="k", api_secret="s")

    def status(*pages):
        adp._signed_request = Mock(side_effect=pages)
        result = adp.get_simple_earn_op_status("REDEEM", "", product_id="USDC001",
                                               expected_amount=100, expected_wallet="FUNDING")
        adp._signed_request.assert_called()
        assert result["status"] == "UNKNOWN" and result["incomplete"] and not result["terminal"]

    valid = _r5_redeem_row()
    for changes in ({"redeemId": ""}, {"time": None}, {"time": "bad"}, {"time": -1},
                    {"amount": None}, {"amount": "bad"}, {"amount": "0"}, {"amount": "NaN"}):
        other = dict(_r5_redeem_row(redeemId="R2", status="PAID"), **changes)
        status({"rows": [valid, other], "total": 2})
    first = [valid] + [_r5_redeem_row(redeemId=str(i), amount="1") for i in range(99)]
    for total in (101, "bad", None):
        status({"rows": first, "total": 205}, {"rows": [_r5_redeem_row(redeemId="R2", amount="1")], "total": total})
        assert adp._signed_request.call_count == 2


def test_r5_b20_interrupt_during_subscription(capsys):
    adp = Mock(spec=BinanceEquitySpotAdapter)
    adp.check_api_restrictions.return_value = dict(checked=True, enableWithdrawals=False, enableSpotAndMarginTrading=True)
    adp.get_simple_earn_product_info.return_value = _r5_product()
    adp.get_simple_earn_personal_left_quota.return_value = 1000
    adp._fetch_wallet_rows.return_value = [{"_wallet": "funding", "asset": "USDC", "free": "10"}]
    adp._signed_request.return_value = []
    adp.get_simple_earn_flexible_balance.return_value = 0.0
    adp.get_capital_flows.return_value = []
    adp.last_flow_fetch_had_error = False
    adp.subscribe_simple_earn_flexible.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        run_micro_verification(amount=2.0, adapter=adp)
    guide = capsys.readouterr().out.split("[中断恢复指引]", 1)[1]
    for text in ("发起活期申购", "USDC001", "2.00 USDC", "purchaseId=未返回", "redeemId=未生成",
                 "subscriptionRecord / redemptionRecord", "Funding/Earn", "请勿仅凭缺少业务号", "严禁盲目重试或补发"):
        assert text in guide
    adp.subscribe_simple_earn_flexible.assert_called_once()
    adp.redeem_simple_earn_flexible.assert_not_called()
