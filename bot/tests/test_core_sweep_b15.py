"""SOP_US_v4 核卫架构（B 1.5% 档）全量离线单元测试。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from bot.core.models import (
    AccountSnapshot,
    Bar,
    ContractSpec,
    ExecutionResult,
    PositionRecord,
    SignalCandidate,
    SymbolConfig,
)
from bot.core.portfolio import rank_and_filter_candidates
from bot.core.strategy_us_v3b import StrategyUsV4
from bot.exchange.paper_broker import PaperBrokerAdapter
from bot.runner import SopBotEngine
from bot.storage.state_db import StateDB
from bot.web.dashboard import render_dashboard_html


def _sample_universe() -> List[SymbolConfig]:
    return [
        SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us"),
        SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "纳指100 ETF", "etf_pos"),
        SymbolConfig("TQQQUSDT", "TQQQ", "tqqq.us", "三倍做多纳指", "etf_pos"),
    ]


class _DummyPublicEquityClient:
    """配合 PaperBrokerAdapter 使用的离线零杠杆美股现货公开行情桩。"""

    supports_native_stop_loss = False

    def __init__(self, quotes: Dict[str, Tuple[float, float]]) -> None:
        self.quotes = quotes

    def get_contract_specs(self, symbols: Optional[List[str]] = None) -> Dict[str, ContractSpec]:
        syms = symbols or list(self.quotes.keys())
        return {
            s: ContractSpec(s, "TRADING", "US_EQUITY_SPOT", 0.01, 1e-6, 1e-6, 5.0, 2, 6)
            for s in syms
            if s in self.quotes
        }

    def get_24h_quote_volumes(self) -> Dict[str, float]:
        return {s: 1_000_000_000.0 for s in self.quotes}

    def get_book_ticker(self, symbol: str) -> Tuple[float, float]:
        return self.quotes[symbol]

    def get_last_price(self, symbol: str) -> float:
        b, a = self.quotes[symbol]
        return (b + a) / 2.0


class _DummyNotifier:
    def __init__(self) -> None:
        self.messages: List[str] = []

    def send_message(self, text: str) -> None:
        self.messages.append(text)


def _b15_settings() -> Dict:
    return {
        "execution": {
            "venue": "equity_spot",
            "mode": "paper",
            "entry_slippage_pct": 0.0015,
            "entry_retry_slippage_pct": 0.0025,
            "exit_slippage_pct": 0.0015,
        },
        "capital": {
            "capital_cap_usdt": 10000.0,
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
            "min_atr_pct": 2.5,
            "min_sd_atr": 0.5,
            "reg1_min_rs": 0.15,
            "a_vol_mult": 1.2,
            "cap_a": 4,
            "cap_b": 0,
            "cap_c": 2,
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
        },
        "liquidity": {"min_24h_vol_usdt": 5000000.0, "max_spread_pct": 0.0025},
    }


def _make_uptrend_bars(n: int = 230, start_px: float = 100.0, step: float = 0.4, last_dip_touch: bool = False) -> List[Bar]:
    bars: List[Bar] = []
    px = start_px
    for i in range(n):
        o = px
        h = px * 1.03
        l = px * 0.97
        c = px * 1.01
        if last_dip_touch and i == n - 1:
            l = px * 0.85  # 触碰 EMA20
            o = px * 0.99
            c = px * 1.01
        bars.append(
            Bar(
                open_time_ms=1700000000000 + i * 86400000,
                close_time_ms=1700000000000 + (i + 1) * 86400000 - 1,
                date_str=f"2026-{(i // 28) % 12 + 1:02d}-{i % 28 + 1:02d}",
                year=2026,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=2_000_000.0,
            )
        )
        px += step
    return bars


def test_strategy_v4_enable_b_false_and_excludes_core_symbol() -> None:
    """验证关闭引擎 B 后正向基金不再出 B 信号，且 core_symbol (QQQUSDT) 不出卫星单。"""
    qqq_bars = _make_uptrend_bars(230, 400.0, 0.5)
    spy_bars = _make_uptrend_bars(230, 500.0, 0.5)
    vix_bars = _make_uptrend_bars(230, 15.0, 0.0)
    tqqq_bars = _make_uptrend_bars(230, 50.0, 0.3, last_dip_touch=True)

    uni = [
        SymbolConfig("QQQUSDT", "QQQ", "qqq.us", "纳指100 ETF", "etf_pos"),
        SymbolConfig("TQQQUSDT", "TQQQ", "tqqq.us", "三倍做多纳指", "etf_pos"),
    ]
    bars_map = {"QQQUSDT": qqq_bars, "TQQQUSDT": tqqq_bars}

    strat_on = StrategyUsV4({"enable_b": True})
    ev_on = strat_on.evaluate_post_close(bars_map, qqq_bars, spy_bars, vix_bars, uni, {})
    assert any(c.symbol == "TQQQUSDT" and c.engine == "B" for c in ev_on.new_candidates)

    strat_off = StrategyUsV4({"enable_b": False, "core_symbol": "QQQUSDT"})
    ev_off = strat_off.evaluate_post_close(bars_map, qqq_bars, spy_bars, vix_bars, uni, {})
    assert not any(c.engine == "B" for c in ev_off.new_candidates)
    assert not any(c.symbol == "QQQUSDT" for c in ev_off.new_candidates)


def test_core_sweep_initial_deploy_deadband_and_regime_transitions(tmp_path: Path) -> None:
    """验证强牛满配扫入 QQQ → 5% 死区防抖 → 顶部早警减半 → 深熊全清闭环。"""
    db = StateDB(str(tmp_path / "sweep.db"))
    pub = _DummyPublicEquityClient({"QQQUSDT": (500.0, 500.1), "NVDAUSDT": (140.0, 140.1)})
    broker = PaperBrokerAdapter(db, pub, initial_equity=10000.0)
    notifier = _DummyNotifier()
    eng = SopBotEngine(_b15_settings(), {}, _sample_universe(), "paper", db, broker, None, notifier)

    # 1) 强牛 (Regime=2)：无卫星信号，闲置 10,000U 自动满配扫入 QQQUSDT
    db.set_state("last_macro_json", json.dumps({"regime": 2, "regime_text": "强牛顺风"}))
    r1 = eng.run_market_open(dry_run=False, exec_date_override="2026-12-01")
    assert r1["core_rebalance"]["action"] == "BUY"
    pos1 = db.get_open_positions()["QQQUSDT"]
    assert pos1.engine == "CORE"
    assert pos1.cur_sl == 0.0
    assert 9800.0 <= pos1.qty * 500.05 <= 10005.0

    # 2) 次日仍在强牛：微幅波动触发 5% 死区，不产生无意义换手
    pub.quotes["QQQUSDT"] = (505.0, 505.1)
    r2 = eng.run_market_open(dry_run=False, exec_date_override="2026-12-02")
    assert r2["core_rebalance"]["action"] == "HOLD_DEADBAND"

    # 3) 切换顶部早警 (Regime=1)：QQQ 自动减半至约 50%
    db.set_state("last_macro_json", json.dumps({"regime": 1, "regime_text": "顶部早警"}))
    r3 = eng.run_market_open(dry_run=False, exec_date_override="2026-12-03")
    assert r3["core_rebalance"]["action"] == "SELL"
    pos3 = db.get_open_positions()["QQQUSDT"]
    assert 4800.0 <= pos3.qty * 505.05 <= 5300.0

    # 4) 切换深熊 (Regime=-1)：QQQ 底仓立即 100% 清零
    db.set_state("last_macro_json", json.dumps({"regime": -1, "regime_text": "深熊确认"}))
    r4 = eng.run_market_open(dry_run=False, exec_date_override="2026-12-04")
    assert r4["core_rebalance"]["action"] == "SELL"
    assert "QQQUSDT" not in db.get_open_positions()
    assert any("核卫深熊避险" in m for m in notifier.messages)


def test_core_sweep_satellite_priority_sells_qqq_to_fund_entry(tmp_path: Path) -> None:
    """验证满仓 QQQ 状态下新出引擎 A 卫星单时，优先卖 QQQ 腾挪现金且严格零杠杆。"""
    db = StateDB(str(tmp_path / "sat_prio.db"))
    pub = _DummyPublicEquityClient({"QQQUSDT": (500.0, 500.1), "NVDAUSDT": (140.0, 140.1)})
    broker = PaperBrokerAdapter(db, pub, initial_equity=10000.0)
    notifier = _DummyNotifier()
    eng = SopBotEngine(_b15_settings(), {}, _sample_universe(), "paper", db, broker, None, notifier)

    # 先满仓 QQQ
    db.set_state("last_macro_json", json.dumps({"regime": 2, "regime_text": "强牛顺风"}))
    eng.run_market_open(dry_run=False, exec_date_override="2026-12-01")
    qqq_before = db.get_open_positions()["QQQUSDT"].qty

    # 次日新出 NVDA 引擎 A 信号（风险 1.5% = 150U，止损距 7U → 目标名义 ~3000U）
    cand = SignalCandidate(
        signal_date="2026-12-01",
        symbol="NVDAUSDT",
        cn_name="英伟达",
        category="tech_us",
        engine="A",
        signal_close=140.0,
        initial_sl=133.0,
        atr14=3.5,
        atr_pct=2.5,
        rs63=0.25,
    )
    db.save_pending_signals([cand], "2026-12-02", approval_status="AUTO")

    r2 = eng.run_market_open(dry_run=False, exec_date_override="2026-12-02")
    assert len(r2["opened"]) == 1
    assert r2["opened"][0]["symbol"] == "NVDAUSDT"

    open_pos = db.get_open_positions()
    assert "NVDAUSDT" in open_pos and "QQQUSDT" in open_pos
    assert open_pos["QQQUSDT"].qty < qqq_before
    snap = broker.get_account_snapshot()
    # 严格零杠杆约束：总名义仓位 <= 账户净值
    assert snap.total_notional <= snap.total_margin_balance * 1.005


def test_core_isolated_from_sl_guard_slot_caps_and_flattened_cleanly(tmp_path: Path) -> None:
    """验证 CORE 不触发客户端止损、不占卫星槽位、/flatten 可一键清空卫星+CORE。"""
    db = StateDB(str(tmp_path / "iso.db"))
    pub = _DummyPublicEquityClient({"QQQUSDT": (450.0, 450.1), "NVDAUSDT": (140.0, 140.1)})
    broker = PaperBrokerAdapter(db, pub, initial_equity=10000.0)
    notifier = _DummyNotifier()
    eng = SopBotEngine(_b15_settings(), {}, _sample_universe(), "paper", db, broker, None, notifier)

    db.upsert_position(
        PositionRecord(
            symbol="QQQUSDT", cn_name="纳指100 ETF", engine="CORE", qty=10.0, entry_price=500.0,
            initial_sl=0.0, cur_sl=0.0, tp_price=None, peak_fav=500.0,
            sl_order_id="MACRO_SHIELD", tp_order_id="", entry_date="2026-12-01",
        )
    )
    # 1) 15 秒客户端止损守护必须忽略 CORE（即便 QQQ 大跌）
    guard = eng.run_client_sl_guard(force_session_open=True)
    assert guard["triggered"] == []
    assert "QQQUSDT" in db.get_open_positions()

    # 2) rank_and_filter_candidates 不应将 CORE 计入卫星槽位
    cands = [
        SignalCandidate("2026-12-01", "NVDAUSDT", "英伟达", "tech_us", "A", 140.0, 132.0, 4.0, 2.8, 0.2),
        SignalCandidate("2026-12-01", "QQQUSDT", "纳指100 ETF", "etf_pos", "C", 450.0, 430.0, 10.0, 2.6, 0.1),
    ]
    picked = rank_and_filter_candidates(cands, db.get_open_positions(), max_total_slots=1, cap_a=1, cap_b=0, cap_c=1)
    assert [c.symbol for c in picked] == ["NVDAUSDT"]

    # 3) /flatten 一键全平应同时清空 CORE 并暂停系统
    res = eng.flatten_all_positions("单测全平")
    assert len(res["closed"]) == 1 and res["closed"][0]["symbol"] == "QQQUSDT"
    assert db.get_open_positions() == {}
    assert db.is_paused() is True


def test_b15_dynamic_breaker_telegram_and_web_rendering(tmp_path: Path) -> None:
    """验证 35% 动态熔断线不误杀 22% 回撤，且 /status、/positions 与 Web 看板正确渲染 CORE。"""
    db = StateDB(str(tmp_path / "b15_ui.db"))
    db.set_state("peak_equity", "10000.0")
    db.set_state("paper_wallet_balance", "7800.0")  # 回撤 22% (< 35% 不应触发熔断)
    db.set_state("last_macro_json", json.dumps({"regime": 2, "regime_text": "强牛顺风"}))
    pub = _DummyPublicEquityClient({"QQQUSDT": (500.0, 500.1)})
    broker = PaperBrokerAdapter(db, pub, initial_equity=7800.0)
    notifier = _DummyNotifier()
    eng = SopBotEngine(_b15_settings(), {}, _sample_universe(), "paper", db, broker, None, notifier)

    # 22% 回撤在 35% 熔断线下正常运行并扫入 QQQ
    r = eng.run_market_open(dry_run=False, exec_date_override="2026-12-05")
    assert "halted" not in r
    assert r["core_rebalance"]["action"] == "BUY"

    # /status 与 /positions 均包含核卫底仓与 35% 熔断展示
    assert eng.handle_telegram_update({"message": {"text": "/status"}}) == "STATUS"
    assert any("熔断 35%" in m and "核卫底仓(QQQUSDT)" in m for m in notifier.messages)
    assert eng.handle_telegram_update({"message": {"text": "/positions"}}) == "POSITIONS"
    assert any("[CORE] QQQUSDT" in m and "宏观三态" in m for m in notifier.messages)

    # Web 看板 HTML 正确渲染 CORE 持仓与宏观三态盾
    html_out = render_dashboard_html(
        {
            "state": {"paused": "0", "last_post_close_date": "2026-12-05"},
            "macro": {"regime_text": "强牛顺风", "qqq_close": 500.0, "vix_close": 14.2},
            "positions": [
                {
                    "symbol": "QQQUSDT", "cn_name": "纳指100 ETF", "engine": "CORE",
                    "qty": 15.0, "entry_price": 500.1, "cur_sl": 0.0, "tp_price": None, "hold_days": 1,
                }
            ],
            "pending": [],
            "trades": [],
            "equity": [{"real_equity": 7800.0, "dd_pct": 22.0, "leverage": 0.99}],
            "monthly": {"year_month": "2026-12", "net_pnl_usdt": 0.0, "trade_count": 0, "cost_usdt": 0.0, "avg_slippage_bps": 0.0},
        },
        [],
    )
    assert "SOP_US_v4" in html_out
    assert "宏观三态盾" in html_out
    assert "卫星 0 / 8 槽" in html_out
