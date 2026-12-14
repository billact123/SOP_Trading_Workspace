"""美股现货 Simple Earn 活期 USDC 全自动申购/赎回引擎（simple_earn_auto_sweep）专项单元测试。"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

from bot.core.models import (
    AccountSnapshot,
    Bar,
    SignalCandidate,
    ContractSpec,
    ExecutionResult,
    MacroState,
    PositionRecord,
    SymbolConfig,
)
from bot.exchange.base import BrokerAdapter
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter
from bot.runner import SopBotEngine
from bot.storage.state_db import StateDB
from bot.verify_simple_earn_micro import validate_micro_amount


class DummyNotifier:
    def __init__(self) -> None:
        self.messages: List[str] = []

    def send_message(self, text: str) -> None:
        self.messages.append(text)


class FakeEquityEarnBroker(BrokerAdapter):
    """可控的美股现货 + Simple Earn 活期模拟器，精确追踪 Funding、Simple Earn 与 QQQ 持仓流向。"""

    def __init__(
        self,
        funding_cash: float,
        earn_cash: float,
        qqq_qty: float = 0.0,
        qqq_px: float = 500.0,
        nvda_px: float = 100.0,
        fail_redeem: bool = False,
        fail_subscribe: bool = False,
    ) -> None:
        self.funding_cash = float(funding_cash)
        self.earn_cash = float(earn_cash)
        self.qqq_qty = float(qqq_qty)
        self.qqq_px = float(qqq_px)
        self.nvda_px = float(nvda_px)
        self.fail_redeem = fail_redeem
        self.fail_subscribe = fail_subscribe
        self.subscribe_calls: List[float] = []
        self.redeem_calls: List[float] = []
        self.core_sells: List[float] = []
        self.core_buys: List[float] = []
        self.opened_syms: List[str] = []

    @property
    def supports_native_stop_loss(self) -> bool:
        return False

    def get_contract_specs(self, symbols: Optional[List[str]] = None) -> Dict[str, ContractSpec]:
        all_specs = {
            "QQQUSDT": ContractSpec(
                symbol="QQQUSDT", status="TRADING", contract_type="EQUITY_SPOT",
                tick_size=0.01, step_size=0.0001, min_qty=0.0001, min_notional=5.0,
            ),
            "NVDAUSDT": ContractSpec(
                symbol="NVDAUSDT", status="TRADING", contract_type="EQUITY_SPOT",
                tick_size=0.01, step_size=0.0001, min_qty=0.0001, min_notional=5.0,
            ),
        }
        if symbols:
            return {s: all_specs[s] for s in symbols if s in all_specs}
        return all_specs

    def get_24h_quote_volumes(self) -> Dict[str, float]:
        return {"QQQUSDT": 1e9, "NVDAUSDT": 1e9}

    def get_book_ticker(self, symbol: str) -> Tuple[float, float]:
        px = self.qqq_px if symbol == "QQQUSDT" else self.nvda_px
        return (px, px)

    def get_last_price(self, symbol: str) -> float:
        return self.qqq_px if symbol == "QQQUSDT" else self.nvda_px

    def get_account_snapshot(self) -> AccountSnapshot:
        notional = self.qqq_qty * self.qqq_px
        return AccountSnapshot(
            total_margin_balance=self.funding_cash + self.earn_cash + notional,
            available_balance=self.funding_cash,
            unrealized_pnl=0.0,
            total_notional=notional,
            open_positions_count=1 if self.qqq_qty > 0 else 0,
        )

    def get_exchange_positions(self) -> Dict[str, Dict]:
        if self.qqq_qty > 0:
            return {
                "QQQUSDT": {
                    "qty": self.qqq_qty,
                    "entryPrice": self.qqq_px,
                    "unRealizedProfit": 0.0,
                    "notional": self.qqq_qty * self.qqq_px,
                }
            }
        return {}

    def get_open_orders(self, symbol: Optional[str] = None) -> List[Dict]:
        return []

    def ensure_account_settings(self, symbol: str, leverage: int = 5, margin_type: str = "CROSSED") -> None:
        return None

    def get_simple_earn_flexible_balance(self, asset: str = "USDC") -> float:
        return self.earn_cash

    def subscribe_simple_earn_flexible(
        self,
        amount: float,
        asset: str = "USDC",
        product_id: Optional[str] = None,
    ) -> Dict:
        if self.fail_subscribe:
            raise RuntimeError("mock subscribe error")
        amt = round(min(float(amount), self.funding_cash), 2)
        self.funding_cash -= amt
        self.earn_cash += amt
        self.subscribe_calls.append(amt)
        return {"success": True, "product_id": product_id or "USDC001", "asset": asset, "amount": amt}

    def redeem_simple_earn_flexible(
        self,
        amount: float,
        asset: str = "USDC",
        product_id: Optional[str] = None,
        redeem_all: bool = False,
        wait_sec: float = 0.0,
    ) -> Dict:
        if self.fail_redeem:
            raise RuntimeError("mock redeem error")
        if self.earn_cash < 0.01:
            return {"success": False, "skipped": True, "reason": "empty_earn_balance", "redeemed": 0.0}
        amt = self.earn_cash if (redeem_all or amount >= self.earn_cash - 0.01) else round(float(amount), 2)
        self.earn_cash -= amt
        self.funding_cash += amt
        self.redeem_calls.append(amt)
        return {
            "success": True,
            "product_id": product_id or "USDC001",
            "asset": asset,
            "redeemed": amt,
            "arrived_in_funding": True,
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
        if symbol == "QQQUSDT":
            self.funding_cash -= cost
            self.qqq_qty += qty
            self.core_buys.append(cost)
        else:
            self.funding_cash -= cost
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
        return ExecutionResult(True, "CLOSE", symbol, pos_qty, px, "", "", "ok")

    def cancel_all_orders(self, symbol: str) -> None:
        return None


def _make_engine(
    tmp_path: Path,
    broker: FakeEquityEarnBroker,
    mode: str = "live",
    earn_enabled: bool = True,
    core_enabled: bool = True,
) -> Tuple[SopBotEngine, StateDB, DummyNotifier]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = StateDB(str(tmp_path / "earn_test.db"))
    notifier = DummyNotifier()
    settings = {
        "execution": {"venue": "equity_spot", "mode": mode, "entry_slippage_pct": 0.0015, "entry_retry_slippage_pct": 0.0025},
        "capital": {
            "capital_cap_usdt": 0.0,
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
            "reserve_cash_usdt": 20.0,
            "min_subscribe_usdt": 50.0,
            "redeem_wait_sec": 0.0,
        },
        "liquidity": {"min_24h_vol_usdt": 1000.0, "max_spread_pct": 0.01},
    }
    uni = [
        SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us", "半导体与AI算力"),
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


def test_adapter_subscribe_redeem_and_product_id_cache(monkeypatch) -> None:
    """验证适配器严格传 sourceAccount=FUND / destAccount=FUND / autoSubscribe=false、向下取整与防残尘 redeemAll。"""
    uni = [SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "纳指100 ETF", "etf_pos", "正向指数ETF")]
    adp = BinanceEquitySpotAdapter(universe=uni, api_key="k", api_secret="s")
    calls: List[Tuple[str, str, Dict]] = []
    state = {"funding": 100.0, "earn": 0.0}

    def fake_signed(method: str, path: str, params=None, **kwargs):
        p = dict(params or {})
        calls.append((method, path, p))
        if path == "/sapi/v1/simple-earn/flexible/list":
            return {"rows": [{"asset": "USDC", "productId": "USDC001", "status": "PURCHASING", "canPurchase": True}]}
        if path == "/sapi/v1/simple-earn/flexible/position":
            return {"rows": [{"asset": "USDC", "totalAmount": str(state["earn"])}] if state["earn"] > 0 else []}
        if path == "/sapi/v1/simple-earn/flexible/subscribe":
            amt = float(p["amount"])
            state["funding"] -= amt
            state["earn"] += amt
            return {"purchaseId": 101, "success": True}
        if path == "/sapi/v1/simple-earn/flexible/redeem":
            if p.get("redeemAll") == "true":
                amt = state["earn"]
            else:
                amt = float(p["amount"])
            state["earn"] -= amt
            state["funding"] += amt
            return {"redeemId": 202, "success": True}
        return {}

    monkeypatch.setattr(adp, "_signed_request", fake_signed)
    monkeypatch.setattr(adp, "_get_funding_asset_free", lambda asset="USDC": state["funding"])

    # 1) 自动解析 productId 并缓存，金额 12.349 向下取整为 12.34
    sub = adp.subscribe_simple_earn_flexible(12.349, asset="USDC")
    assert sub["success"] is True
    assert sub["amount"] == 12.34
    sub_call = next(c for c in calls if c[1].endswith("/subscribe"))
    assert sub_call[2]["sourceAccount"] == "FUND"
    assert sub_call[2]["autoSubscribe"] == "false"
    assert sub_call[2]["productId"] == "USDC001"
    assert sub_call[2]["amount"] == "12.34"

    # 2) 按额赎回 5.001 向上取整为 5.01 并确认到账
    red1 = adp.redeem_simple_earn_flexible(5.001, asset="USDC", wait_sec=0.5)
    assert red1["success"] is True
    assert red1["redeem_all"] is False
    assert red1["arrived_in_funding"] is True
    red1_call = [c for c in calls if c[1].endswith("/redeem")][0]
    assert red1_call[2]["destAccount"] == "FUND"
    assert red1_call[2]["amount"] == "5.01"

    # 3) 赎回金额接近全部剩余余额时自动切 redeemAll=true 防残尘
    red2 = adp.redeem_simple_earn_flexible(7.325, asset="USDC", wait_sec=0.5)
    assert red2["success"] is True
    assert red2["redeem_all"] is True
    assert state["earn"] == pytest.approx(0.0, abs=1e-6)
    red2_call = [c for c in calls if c[1].endswith("/redeem")][1]
    assert red2_call[2].get("redeemAll") == "true"
    assert red2_call[2]["destAccount"] == "FUND"

    # 4) productId 已缓存，flexible/list 仅被调用 1 次
    assert sum(1 for c in calls if c[1].endswith("/flexible/list")) == 1


def test_market_open_redeems_earn_before_selling_qqq_and_sweeps_idle_after(tmp_path: Path, monkeypatch) -> None:
    """卫星开仓缺现金时严格优先 0 手续费赎回 Simple Earn（不卖 QQQ），开盘结束后剩余闲钱再扫回 Simple Earn。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    # 总净值 10,000U：Funding=20U，SimpleEarn=4,980U，QQQ=10股(5,000U)，处于谨慎半配(50%)
    broker = FakeEquityEarnBroker(funding_cash=20.0, earn_cash=4980.0, qqq_qty=10.0, qqq_px=500.0, nvda_px=100.0)
    eng, db, _ = _make_engine(tmp_path, broker, mode="live", earn_enabled=True, core_enabled=True)
    db.open_new_position(
        PositionRecord("QQQUSDT", "纳指100 ETF", "CORE", 10.0, 500.0, 0.0, 0.0, None, 500.0, "", "", "2026-12-10", 1)
    )
    db.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":500,"qqq_ema50":510,"qqq_ema200":480,"vix_close":24,"regime":1,"regime_text":"谨慎"}')
    db.save_pending_signals(
        [SignalCandidate(
            signal_date="2026-12-14", symbol="NVDAUSDT", cn_name="英伟达",
            category="tech_us", engine="A", signal_close=100.0, initial_sl=90.0,
            atr14=5.0, atr_pct=5.0, rs63=0.25, reason="突破",
        )],
        exec_date="2026-12-15",
        approval_status="AUTO",
    )

    res = eng.run_market_open(dry_run=False, exec_date_override="2026-12-15")
    assert len(res["opened"]) == 1
    assert res["opened"][0]["symbol"] == "NVDAUSDT"
    # 关键断言：优先赎回 Simple Earn，未触发为卫星开仓腾挪卖 QQQ；随后核卫降档减仓释放的闲钱也被自动扫回 Simple Earn！
    assert len(broker.redeem_calls) >= 1
    assert res["core_sells_for_sat"] == []
    assert res["earn_sweep"] is not None and res["earn_sweep"]["success"] is True
    assert len(broker.subscribe_calls) >= 1


def test_core_sweep_auto_redeems_from_earn_before_buying_qqq(tmp_path: Path, monkeypatch) -> None:
    """大盘从深熊转暖买入 QQQ 前，自动从 Simple Earn 赎回闲置 USDC 回 Funding 再买 QQQ。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    broker = FakeEquityEarnBroker(funding_cash=20.0, earn_cash=9980.0, qqq_qty=0.0, qqq_px=500.0)
    eng, db, _ = _make_engine(tmp_path, broker, mode="live", earn_enabled=True, core_enabled=True)
    db.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":520,"qqq_ema50":500,"qqq_ema200":480,"vix_close":16,"regime":2,"regime_text":"牛市"}')

    res = eng.run_market_open(dry_run=False, exec_date_override="2026-12-15")
    assert len(broker.redeem_calls) >= 1
    assert res["core_rebalance"] is not None
    assert res["core_rebalance"]["action"] == "BUY"
    assert broker.qqq_qty > 15.0


def test_idle_cash_sweeps_after_open_and_safety_guards(tmp_path: Path, monkeypatch) -> None:
    """深熊空仓时开盘后自动把 Funding 闲钱扫入 Simple Earn；paper/disabled/异常时绝不误操作或崩溃。"""
    monkeypatch.setattr("bot.runner.is_us_settlement_blackout_now", lambda: False)
    # 1) live + 深熊：Funding=5,000U -> 自动保留 20U 缓冲，把 4,980U 扫进 Simple Earn
    broker = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0, qqq_qty=0.0)
    eng, db, _ = _make_engine(tmp_path / "c1", broker, mode="live", earn_enabled=True, core_enabled=True)
    db.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":450,"qqq_ema50":490,"qqq_ema200":480,"vix_close":32,"regime":0,"regime_text":"深熊"}')

    res = eng.run_market_open(dry_run=False, exec_date_override="2026-12-15")
    assert res["earn_sweep"] is not None and res["earn_sweep"]["success"] is True
    assert broker.subscribe_calls == [4980.0]
    assert broker.funding_cash == pytest.approx(20.0, abs=0.01)
    assert broker.earn_cash == pytest.approx(4980.0, abs=0.01)

    # 2) paper 模式绝不触发真实申购/赎回
    broker_p = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0)
    eng_p, db_p, _ = _make_engine(tmp_path / "c2", broker_p, mode="paper", earn_enabled=True, core_enabled=True)
    db_p.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":450,"qqq_ema50":490,"qqq_ema200":480,"vix_close":32,"regime":0,"regime_text":"深熊"}')
    eng_p.run_market_open(dry_run=False, exec_date_override="2026-12-15")
    assert broker_p.subscribe_calls == []
    assert broker_p.redeem_calls == []

    # 3) 接口异常安全降级不崩溃
    broker_err = FakeEquityEarnBroker(funding_cash=5000.0, earn_cash=0.0, fail_subscribe=True)
    eng_e, db_e, not_e = _make_engine(tmp_path / "c3", broker_err, mode="live", earn_enabled=True, core_enabled=True)
    db_e.set_state("last_macro_json", '{"date":"2026-12-14","qqq_close":450,"qqq_ema50":490,"qqq_ema200":480,"vix_close":32,"regime":0,"regime_text":"深熊"}')
    res_e = eng_e.run_market_open(dry_run=False, exec_date_override="2026-12-15")
    assert res_e["earn_sweep"] is None
    assert any("闲钱自动申购异常" in m for m in not_e.messages)


def test_micro_verification_amount_guard() -> None:
    """微额实盘验证脚本硬守卫：拒绝超过 5 USDC 或小于 0.1 USDC 的测试金额。"""
    assert validate_micro_amount(2.0) == 2.0
    assert validate_micro_amount(5.0) == 5.0
    with pytest.raises(ValueError, match="安全红线拦截"):
        validate_micro_amount(5.01)
    with pytest.raises(ValueError, match="安全红线拦截"):
        validate_micro_amount(0.05)
