"""美股模式切换与卖出 QQQ 后自动资金扫描及活期调拨建议卡片单元测试。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from bot.core.models import (
    AccountSnapshot,
    Bar,
    ContractSpec,
    ExecutionResult,
    MacroState,
    PositionRecord,
    PostCloseEvaluation,
    SymbolConfig,
)
from bot.core.strategy_us_v3b import StrategyUsV4
from bot.runner import SopBotEngine
from bot.storage.state_db import StateDB


def _sample_universe() -> List[SymbolConfig]:
    return [
        SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us"),
        SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "纳指100 ETF", "etf_pos"),
    ]


class _FakeNotifier:
    def __init__(self) -> None:
        self.messages: List[str] = []

    def send_message(self, text: str) -> bool:
        self.messages.append(text)
        return True


class _FakeBroker:
    supports_native_stop_loss = False

    def __init__(
        self,
        snapshot: AccountSnapshot,
        qqq_price: float = 500.0,
        post_sell_snapshot: Optional[AccountSnapshot] = None,
        qqq_qty: float = 0.0,
    ) -> None:
        self.snapshot = snapshot
        self.post_sell_snapshot = post_sell_snapshot
        self.qqq_price = qqq_price
        self.qqq_qty = qqq_qty
        self.closed_calls: List[Tuple[str, float]] = []

    def get_account_snapshot(self) -> AccountSnapshot:
        return self.snapshot

    def get_contract_specs(self, symbols: Optional[List[str]] = None) -> Dict[str, ContractSpec]:
        syms = symbols or ["QQQUSDT", "NVDAUSDT"]
        return {
            s: ContractSpec(s, "TRADING", "US_EQUITY_SPOT", 0.01, 1e-4, 1e-4, 5.0, 2, 4)
            for s in syms
        }

    def get_24h_quote_volumes(self) -> Dict[str, float]:
        return {"QQQUSDT": 1_000_000_000.0, "NVDAUSDT": 1_000_000_000.0}

    def get_book_ticker(self, symbol: str) -> Tuple[float, float]:
        return (self.qqq_price, self.qqq_price)

    def get_last_price(self, symbol: str) -> float:
        return self.qqq_price

    def get_exchange_positions(self) -> Dict[str, Dict[str, Any]]:
        if self.qqq_qty > 0:
            return {"QQQUSDT": {"qty": self.qqq_qty, "entry_price": self.qqq_price}}
        return {}

    def get_recent_exit_fill(self, symbol: str, since_ms: int, direction: int = 1, expected_qty: float = 0.0):
        return None

    def get_open_orders(self, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        return []

    def get_capital_flows(self, start_time_ms: int) -> List[Dict[str, Any]]:
        return []

    def close_position_protective(
        self, symbol: str, qty: float, spec: ContractSpec, exit_slippage_pct: float
    ) -> ExecutionResult:
        self.closed_calls.append((symbol, qty))
        self.qqq_qty = max(0.0, self.qqq_qty - qty)
        if self.post_sell_snapshot is not None:
            self.snapshot = self.post_sell_snapshot
        return ExecutionResult(
            success=True,
            action="CLOSED",
            symbol=symbol,
            filled_qty=qty,
            avg_price=self.qqq_price,
            order_id=f"SELL_{len(self.closed_calls)}",
            message="ok",
        )


class _DummyFetcher:
    def fetch_universe_daily(self, universe: List[SymbolConfig], macro_cfg: Dict) -> Tuple:
        b = Bar(1700000000000, 1700086399999, "2026-12-14", 2026, 500.0, 505.0, 495.0, 500.0, 1_000_000.0)
        return ([b], [b], [b], {s.symbol: [b] for s in universe}, {})


def _make_settings(
    capital_cap_usdt: float = 0.0,
    earn_auto_enabled: bool = False,
    reserve_cash_usdt: float = 20.0,
    min_action_usdt: float = 1000.0,
) -> Dict[str, Any]:
    return {
        "execution": {
            "venue": "equity_spot",
            "mode": "paper",
            "entry_slippage_pct": 0.0015,
            "entry_retry_slippage_pct": 0.0025,
            "exit_slippage_pct": 0.0015,
        },
        "capital": {
            "capital_cap_usdt": capital_cap_usdt,
            "paper_initial_equity": 10000.0,
            "risk_per_trade": 0.015,
            "max_single_notional_pct": 0.50,
            "max_total_leverage": 1.0,
            "max_dd_breaker_pct": 0.35,
            "min_risk_ratio": 0.50,
            "max_risk_ratio": 1.35,
        },
        "strategy_us_v4": {
            "enable_b": False,
            "enable_c": False,
            "cap_a": 4,
            "cap_b": 0,
            "cap_c": 0,
            "max_total_slots": 8,
            "anti_merge": True,
        },
        "core_sweep": {
            "enabled": True,
            "symbol": "QQQUSDT",
            "max_qqq_pct": 1.0,
            "rebalance_deadband_pct": 0.05,
            "regime2_mult": 1.0,
            "regime1_mult": 0.5,
            "regime_bear_mult": 0.0,
            "breaker_core_target_mult": 0.0,
        },
        "simple_earn_auto_sweep": {
            "enabled": earn_auto_enabled,
            "asset": "USDC",
            "product_id": "USDC001",
            "reserve_cash_usdt": reserve_cash_usdt,
            "manual_earn_min_action_usdt": min_action_usdt,
        },
        "liquidity": {"min_24h_vol_usdt": 1_000_000.0, "max_spread_pct": 0.01},
        "macro": {"qqq": "QQQ", "spy": "SPY", "vix": "^VIX"},
    }


def _make_engine(
    tmp_path: Path,
    broker: _FakeBroker,
    settings: Optional[Dict[str, Any]] = None,
) -> Tuple[SopBotEngine, _FakeNotifier, StateDB]:
    db = StateDB(str(tmp_path / "test_manual_earn.db"))
    nt = _FakeNotifier()
    cfg = settings or _make_settings()
    eng = SopBotEngine(
        settings=cfg,
        macro_cfg=cfg["macro"],
        universe=_sample_universe(),
        mode=str(cfg["execution"]["mode"]),
        db=db,
        broker=broker,
        fetcher=_DummyFetcher(),
        notifier=nt,
    )
    return eng, nt, db


def _set_macro(db: StateDB, regime: int, date_str: str = "2026-12-14") -> None:
    txt = (
        "强牛顺风·全引擎解锁"
        if regime == 2
        else ("顶部早警·基金/C休眠" if regime == 1 else "深熊确认·空仓避险")
    )
    db.set_state(
        "last_macro_json",
        json.dumps(
            {
                "date_str": date_str,
                "qqq_close": 500.0,
                "qqq_ema50": 510.0,
                "qqq_ema200": 520.0,
                "vix_close": 22.0,
                "regime": regime,
                "regime_text": txt,
            },
            ensure_ascii=False,
        ),
    )


def _snap(
    total_eq: float,
    funding_usdc: float,
    earn_bal: float = 0.0,
    notional: float = 0.0,
    unsettled: float = 0.0,
    earn_degraded: bool = False,
) -> AccountSnapshot:
    return AccountSnapshot(
        total_margin_balance=total_eq,
        available_balance=funding_usdc,
        unrealized_pnl=0.0,
        total_notional=notional,
        open_positions_count=1 if notional > 0 else 0,
        funding_asset_free={"USDC": funding_usdc},
        funding_asset_free_complete=True,
        earn_balance_total=earn_bal,
        unsettled_cash_total=unsettled,
        earn_degraded=earn_degraded,
    )


def test_bull_to_bear_post_close_preview_and_open_sell_qqq_advice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """场景 1: 强牛→深熊，收盘持 QQQ 先预告，次日开盘卖完 QQQ 后扫描最新余额推精确转出额与待结算。"""
    pre_snap = _snap(total_eq=10000.0, funding_usdc=0.0, notional=10000.0)
    post_snap = _snap(total_eq=10000.0, funding_usdc=6000.0, unsettled=4000.0, notional=0.0)
    broker = _FakeBroker(snapshot=pre_snap, qqq_price=500.0, post_sell_snapshot=post_snap, qqq_qty=20.0)
    eng, nt, db = _make_engine(tmp_path, broker)

    _set_macro(db, 2, "2026-12-13")
    db.open_new_position(
        PositionRecord(
            symbol="QQQUSDT",
            cn_name="纳指100 ETF",
            engine="CORE",
            qty=20.0,
            entry_price=500.0,
            initial_sl=0.0,
            cur_sl=0.0,
            tp_price=None,
            peak_fav=500.0,
            sl_order_id="",
            tp_order_id="",
            entry_date="2026-12-10",
            hold_days=2,
        )
    )

    def _fake_eval(*args, **kwargs):
        return PostCloseEvaluation(
            signal_date="2026-12-14",
            macro=MacroState("2026-12-14", 480.0, 495.0, 510.0, 23.0, -1, "深熊确认·空仓避险"),
        )

    monkeypatch.setattr(eng.strategy, "evaluate_post_close", _fake_eval)

    # 1) 收盘扫描：持有 QQQ 且转弱，不提前盲报金额，而是写入待办并附加预告
    eng.run_post_close(dry_run=False)
    assert any("活期资金预告" in m and "强牛满配 (100%) → 深熊空仓 (0%)" in m for m in nt.messages)
    assert db.get_state("pending_manual_earn_advice_json", "") != ""

    nt.messages.clear()

    # 2) 次日开盘：卖完 20 股 QQQ（10,000U）后自动扫描最新快照并推送精确转出建议卡片
    res_open = eng.run_market_open(dry_run=False, exec_date_override="2026-12-15")
    adv = res_open.get("manual_earn_advice")
    assert adv is not None
    assert adv["action"] == "TRANSFER_TO_EARN"
    assert adv["required_funding"] == 20.0
    assert adv["transfer_now"] == 5980.0
    assert adv["transfer_after_settle"] == 9980.0
    assert adv["sold_qqq_usd"] == 10000.0
    assert db.get_state("pending_manual_earn_advice_json", "") == ""

    card = nt.messages[-1]
    assert "美股活期资金调拨建议" in card
    assert "强牛满配 (100%) → <b>深熊空仓 (0%)</b>" in card
    assert "刚卖出 QQQ: <b>10,000.00 USDC</b>" in card
    assert "建议立即转入活期: 5,980.00 USDC" in card
    assert "累计可转 <b>9,980.00 USDC</b>" in card


def test_bull_to_half_sell_qqq_keeps_25pct_buffer(tmp_path: Path) -> None:
    """场景 2: 强牛→半配，开盘卖出 50% QQQ 后，Funding 精确保留 E×25% (2,500 USDC) 并建议转出 2,500 USDC。"""
    pre_snap = _snap(total_eq=10000.0, funding_usdc=0.0, notional=10000.0)
    post_snap = _snap(total_eq=10000.0, funding_usdc=5000.0, notional=5000.0)
    broker = _FakeBroker(snapshot=pre_snap, qqq_price=500.0, post_sell_snapshot=post_snap, qqq_qty=20.0)
    eng, nt, db = _make_engine(tmp_path, broker)

    _set_macro(db, 1, "2026-12-14")
    db.open_new_position(
        PositionRecord(
            symbol="QQQUSDT",
            cn_name="纳指100 ETF",
            engine="CORE",
            qty=20.0,
            entry_price=500.0,
            initial_sl=0.0,
            cur_sl=0.0,
            tp_price=None,
            peak_fav=500.0,
            sl_order_id="",
            tp_order_id="",
            entry_date="2026-12-10",
            hold_days=2,
        )
    )

    res_open = eng.run_market_open(dry_run=False, exec_date_override="2026-12-15")
    adv = res_open.get("manual_earn_advice")
    assert adv is not None
    assert adv["action"] == "TRANSFER_TO_EARN"
    assert adv["required_funding"] == 2500.0
    assert adv["transfer_now"] == 2500.0
    assert "建议立即转入活期: 2,500.00 USDC" in nt.messages[-1]
    assert "Funding 保留 <b>2,500.00 USDC</b>" in nt.messages[-1]


def test_below_1000_threshold_reports_exact_number_and_holds(tmp_path: Path) -> None:
    """场景 3: 低于 1,000 USDC 动手门槛时诚实展示精确数字并提示暂不折腾。"""
    snap = _snap(total_eq=2000.0, funding_usdc=1000.0, notional=1000.0)
    broker = _FakeBroker(snapshot=snap)
    eng, nt, db = _make_engine(tmp_path, broker)
    _set_macro(db, 1, "2026-12-14")

    adv = eng._notify_manual_earn_advice("测试半配小额")
    assert adv is not None
    assert adv["action"] == "HOLD_BELOW_THRESHOLD"
    assert adv["required_funding"] == 500.0
    assert adv["transfer_now"] == 500.0
    assert "暂无需搬钱" in nt.messages[-1]
    assert "500.00 USDC" in nt.messages[-1]
    assert "1,000 USDC" in nt.messages[-1]


def test_capital_cap_mode_includes_cap_outside_cash(tmp_path: Path) -> None:
    """场景 4: 灰度封顶期 (总净值 10,000 / 封顶 2,000)，半配留 500 缓冲，封顶外 8,000 + 封顶内闲置 500 = 可转 8,500。"""
    snap = _snap(total_eq=10000.0, funding_usdc=9000.0, notional=1000.0)
    broker = _FakeBroker(snapshot=snap)
    eng, nt, db = _make_engine(tmp_path, broker, settings=_make_settings(capital_cap_usdt=2000.0))
    _set_macro(db, 1, "2026-12-14")

    adv = eng._notify_manual_earn_advice("灰度封顶半配扫描")
    assert adv is not None
    assert adv["eff_eq"] == 2000.0
    assert adv["required_funding"] == 500.0
    assert adv["transfer_now"] == 8500.0
    assert adv["action"] == "TRANSFER_TO_EARN"
    assert "8,500.00 USDC" in nt.messages[-1]


def test_bear_to_half_and_bear_to_bull_post_close_redeem_advice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """场景 5: 深熊→半配 (赎回 7,480) 与 深熊→强牛 (全额赎回 9,980)，收盘即刻提前提醒。"""
    snap = _snap(total_eq=10000.0, funding_usdc=20.0, earn_bal=9980.0, notional=0.0)
    broker = _FakeBroker(snapshot=snap)
    eng, nt, db = _make_engine(tmp_path, broker)

    # 5A) 深熊(-1) → 半配(1)
    _set_macro(db, -1, "2026-12-14")
    monkeypatch.setattr(
        eng.strategy,
        "evaluate_post_close",
        lambda *a, **kw: PostCloseEvaluation(
            signal_date="2026-12-15",
            macro=MacroState("2026-12-15", 520.0, 515.0, 510.0, 29.0, 1, "顶部早警·基金/C休眠"),
        ),
    )
    res_half = eng.run_post_close(dry_run=False)
    adv_half = res_half.get("manual_earn_advice")
    assert adv_half is not None
    assert adv_half["action"] == "REDEEM_TO_FUNDING"
    assert adv_half["redeem_now"] == 7480.0
    assert "建议立即从活期赎回: 7,480.00 USDC" in nt.messages[-1]

    # 5B) 半配(1) → 强牛(2)
    nt.messages.clear()
    monkeypatch.setattr(
        eng.strategy,
        "evaluate_post_close",
        lambda *a, **kw: PostCloseEvaluation(
            signal_date="2026-12-16",
            macro=MacroState("2026-12-16", 540.0, 525.0, 510.0, 16.0, 2, "强牛顺风·全引擎解锁"),
        ),
    )
    res_bull = eng.run_post_close(dry_run=False)
    adv_bull = res_bull.get("manual_earn_advice")
    assert adv_bull is not None
    assert adv_bull["action"] == "REDEEM_TO_FUNDING"
    assert adv_bull["redeem_now"] == 9980.0
    assert "建议立即从活期赎回: 9,980.00 USDC" in nt.messages[-1]


def test_breaker_core_liquidation_pushes_manual_earn_advice(tmp_path: Path) -> None:
    """场景 6: 硬熔断清零 QQQ 后，即使 halted 路径也会推送精确活期建议卡片。"""
    pre_snap = _snap(total_eq=6000.0, funding_usdc=0.0, notional=6000.0)
    post_snap = _snap(total_eq=6000.0, funding_usdc=6000.0, notional=0.0)
    broker = _FakeBroker(snapshot=pre_snap, qqq_price=500.0, post_sell_snapshot=post_snap, qqq_qty=12.0)
    eng, nt, db = _make_engine(tmp_path, broker)

    _set_macro(db, 2, "2026-12-14")
    db.set_paused(True)
    db.set_state("breaker_latched", "1")
    db.set_state("breaker_core_done", "0")
    db.open_new_position(
        PositionRecord(
            symbol="QQQUSDT",
            cn_name="纳指100 ETF",
            engine="CORE",
            qty=12.0,
            entry_price=500.0,
            initial_sl=0.0,
            cur_sl=0.0,
            tp_price=None,
            peak_fav=500.0,
            sl_order_id="",
            tp_order_id="",
            entry_date="2026-12-10",
            hold_days=2,
        )
    )

    res_open = eng.run_market_open(dry_run=False, exec_date_override="2026-12-15")
    assert res_open.get("halted")
    assert any(
        "熔断避险清零 (0%)" in m and "建议立即转入活期: 5,980.00 USDC" in m
        for m in nt.messages
    )


def test_degraded_snapshot_warns_without_guessing(tmp_path: Path) -> None:
    """场景 7: 快照降级 (earn_degraded=True) 时诚实提示降级，不输出失真金额。"""
    snap = _snap(total_eq=10000.0, funding_usdc=10000.0, earn_degraded=True)
    broker = _FakeBroker(snapshot=snap)
    eng, nt, db = _make_engine(tmp_path, broker)
    _set_macro(db, -1, "2026-12-14")

    adv = eng._notify_manual_earn_advice("降级测试")
    assert adv is not None
    assert adv["action"] == "DEGRADED"
    assert "余额快照降级" in nt.messages[-1]


def test_auto_sweep_enabled_skips_manual_advice(tmp_path: Path) -> None:
    """场景 8: 开启自动扫钱时，自动手动建议静默跳过，避免与自动状态机冲突。"""
    snap = _snap(total_eq=10000.0, funding_usdc=10000.0)
    broker = _FakeBroker(snapshot=snap)
    eng, nt, db = _make_engine(tmp_path, broker, settings=_make_settings(earn_auto_enabled=True))
    _set_macro(db, -1, "2026-12-14")
    # 模拟 live + equity_spot 才启用自动扫钱
    eng.mode = "live"

    adv = eng._notify_manual_earn_advice("自动扫钱开启时不推送")
    assert adv is None
    assert nt.messages == []


def test_telegram_earn_command_returns_live_card(tmp_path: Path) -> None:
    """场景 9: Telegram /earn 指令随时只读返回精确数字卡片，并支持 /help 展示。"""
    snap = _snap(total_eq=10000.0, funding_usdc=10000.0, earn_bal=0.0, notional=0.0)
    broker = _FakeBroker(snapshot=snap)
    eng, nt, db = _make_engine(tmp_path, broker)
    _set_macro(db, -1, "2026-12-14")

    assert eng.handle_telegram_update({"message": {"text": "/earn"}}) == "EARN_ADVICE"
    assert "建议立即转入活期: 9,980.00 USDC" in nt.messages[-1]
    assert "Funding 保留 <b>20.00 USDC</b>" in nt.messages[-1]

    assert eng.handle_telegram_update({"message": {"text": "/help"}}) == "HELP"
    assert "/earn" in nt.messages[-1]
