"""方案 2（加密 C1_BTCVOL_HIGH + C3_SHORT_RISK_085 & 美股 U1_SECSCALE_80 + U4_RS_TILT_MILD）专项回归单测。"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pytest
import yaml

from bot.core.models import (
    AccountSnapshot,
    ContractSpec,
    ExecutionResult,
    SignalCandidate,
    SymbolConfig,
)
from bot.core.portfolio import resolve_symbol_sector, resolve_us_entry_risk
from bot.core.strategy_crypto_v7 import (
    Bar4H,
    CryptoEvalResult,
    StrategyCryptoV7,
    make_bar_4h,
    resolve_crypto_entry_risk,
)
from bot.crypto_runner import CryptoBotEngine, load_crypto_configs
from bot.runner import BOT_DIR, SopBotEngine, load_configs
from bot.storage.state_db import StateDB
from bot.tools.universe_screener import SECTOR_MAP


class _CaptureNotifier:
    def __init__(self) -> None:
        self.messages: List[str] = []
        self.approvals: List[str] = []

    def send_message(self, text: str, reply_markup: Any = None) -> bool:
        self.messages.append(text)
        return True

    def send_semi_auto_approval(self, sig_id: int, sym: str, cn: str, eng: str, detail: str, expiry_hint: str = "") -> bool:
        self.approvals.append(detail)
        return True

    def clear_inline_buttons(self, message_id: int) -> None:
        return None

    def answer_callback_query(self, cb_id: str, text: str = "") -> None:
        return None


def test_c1_causal_closed_utc_daily_atr_boundary_zero_lookahead() -> None:
    """C1 严格因果检验：当日 20:00 UTC 柱绝不混入当日未收盘日线波动；次日 00:00 UTC 柱才读取前一日已收盘 ATR%。"""
    base_dt = datetime(2026, 10, 1, 0, 0, tzinfo=timezone.utc)
    base_ms = int(base_dt.timestamp() * 1000)
    four_h_ms = 4 * 3600 * 1000

    bars_btc: List[Bar4H] = []
    # 前 39 个完整 UTC 日（0..38）：温和窄幅波动（日波幅 ~2.0% < 6.0%）
    for day_idx in range(39):
        for slot in range(6):
            ot = base_ms + (day_idx * 6 + slot) * four_h_ms
            bars_btc.append(make_bar_4h(ot, ot + four_h_ms - 1, 10000.0, 10100.0, 9900.0, 10000.0, 1000.0))

    # 第 40 个 UTC 日（day_idx=39）全部 6 根 4H 柱（含最后一根 20:00 UTC）出现极端巨震（波幅 60%）
    for slot in range(6):
        ot = base_ms + (39 * 6 + slot) * four_h_ms
        bars_btc.append(make_bar_4h(ot, ot + four_h_ms - 1, 10000.0, 14000.0, 8000.0, 10000.0, 5000.0))

    strat = StrategyCryptoV7({})
    # 在 day_idx=39 的 20:00 UTC 柱评估：此时该 UTC 日尚未跨日切换，严格因果 utc_key < bar.utc_key 只能看 day_idx=38！
    ev_20h = strat.evaluate_4h_close(
        {"BTCUSDT": bars_btc},
        {"BTCUSDT": "比特币"},
        active_positions={},
        last_signal_open_ms={},
    )
    assert not math.isnan(ev_20h.btc_daily_atr_pct)
    assert ev_20h.btc_daily_atr_pct < 0.030  # 严格等于约 2.0%，零未来函数泄漏！
    _, meta_20h = resolve_crypto_entry_risk(0.0143, 1.0, 1, ev_20h.btc_daily_atr_pct)
    assert meta_20h["c1_triggered"] is False
    assert meta_20h["vol_mult"] == pytest.approx(1.0)

    # 推进 1 根至次日（day_idx=40）00:00 UTC 柱：day_idx=39 已 100% 完整收盘，ATR14/Close 跃升突破 6.0% 阈值！
    ot_next = base_ms + (40 * 6) * four_h_ms
    bars_btc_next = bars_btc + [make_bar_4h(ot_next, ot_next + four_h_ms - 1, 10000.0, 10100.0, 9900.0, 10000.0, 1000.0)]
    ev_00h = strat.evaluate_4h_close(
        {"BTCUSDT": bars_btc_next},
        {"BTCUSDT": "比特币"},
        active_positions={},
        last_signal_open_ms={},
    )
    assert ev_00h.btc_daily_atr_pct > 0.060
    eff_r, meta_00h = resolve_crypto_entry_risk(0.0143, 1.0, 1, ev_00h.btc_daily_atr_pct)
    assert meta_00h["c1_triggered"] is True
    assert meta_00h["vol_mult"] == pytest.approx(0.70)
    assert eff_r == pytest.approx(0.0143 * 0.70)


def test_c1_c3_crypto_entry_risk_matrix_and_4h_cycle_execution(tmp_path: Path, monkeypatch) -> None:
    """验证加密 C1+C3 四象限乘数、H1a 叠乘、一键关闭开关及 CryptoBotEngine 4H 开仓实单定仓。"""
    base = 0.0143
    # 1) 正常波动 + 多头 -> 1.00x
    r_nl, m_nl = resolve_crypto_entry_risk(base, 1.0, 1, 0.042)
    assert r_nl == pytest.approx(base)
    assert m_nl["tag"] == "标准1.00x"

    # 2) 正常波动 + 空头 -> 0.85x
    r_ns, m_ns = resolve_crypto_entry_risk(base, 1.0, -1, 0.042)
    assert r_ns == pytest.approx(base * 0.85)
    assert m_ns["c1_triggered"] is False and m_ns["c3_triggered"] is True

    # 3) BTC 高波(>6%) + 多头 -> 0.70x
    r_hl, m_hl = resolve_crypto_entry_risk(base, 1.0, 1, 0.075)
    assert r_hl == pytest.approx(base * 0.70)
    assert m_hl["c1_triggered"] is True and m_hl["c3_triggered"] is False

    # 4) BTC 高波(>6%) + 空头 + H1a 一级降档(0.65x) -> 0.70 * 0.85 * 0.65
    r_hs, m_hs = resolve_crypto_entry_risk(base, 0.65, -1, 0.075)
    assert r_hs == pytest.approx(base * 0.65 * 0.70 * 0.85)
    assert m_hs["combined_scheme2_mult"] == pytest.approx(0.595)

    # 5) enabled=False 一键退回原版固定风险
    r_off, _ = resolve_crypto_entry_risk(base, 0.65, -1, 0.075, {"enabled": False})
    assert r_off == pytest.approx(base * 0.65)

    # 6) CryptoBotEngine.run_4h_cycle 端到端开仓数量与 /status 检验
    class _MockCryptoBroker:
        def __init__(self) -> None:
            self.opened_qtys: Dict[str, float] = {}

        def get_exchange_positions(self) -> Dict[str, Dict]:
            return {}

        def get_open_orders(self) -> List[Dict]:
            return []

        def get_account_snapshot(self) -> AccountSnapshot:
            return AccountSnapshot(10000.0, 10000.0, 0.0, 0.0, 0)

        def get_contract_specs(self, syms: List[str]) -> Dict[str, ContractSpec]:
            return {
                s: ContractSpec(s, "TRADING", "PERPETUAL", 0.01, 0.001, 0.001, 20.0, 2, 3)
                for s in syms
            }

        def get_24h_quote_volumes(self) -> Dict[str, float]:
            return {"BTCUSDT": 5e8, "ETHUSDT": 3e8}

        def get_book_ticker(self, sym: str):
            return (100.0, 100.0)

        def ensure_account_settings(self, sym: str, lev: int, mtype: str) -> None:
            return None

        def open_position_with_protection(self, **kwargs) -> ExecutionResult:
            sym = kwargs["symbol"]
            qty = float(kwargs["qty"])
            self.opened_qtys[sym] = qty
            return ExecutionResult(True, sym, "OPEN", filled_qty=qty, avg_price=100.0, order_id=f"oid_{sym}", sl_order_id=f"sl_{sym}")

    db = StateDB(tmp_path / "cr_s2.db")
    brk = _MockCryptoBroker()
    ntf = _CaptureNotifier()
    settings, bench, cn_names = load_crypto_configs(str(BOT_DIR / "config" / "crypto_settings.example.yaml"))
    eng = CryptoBotEngine(settings, bench, cn_names, "paper", db, brk, ntf)

    monkeypatch.setattr(eng, "fetch_closed_4h_bars", lambda limit=1500: {"BTCUSDT": [], "ETHUSDT": []})
    fake_ev = CryptoEvalResult(
        bar_open_ms=1765400000000,
        bar_time_utc="2026-12-10 20:00 UTC",
        is_weekend_blocked=False,
        new_candidates=[
            SignalCandidate("2026-12-10 20:00 UTC", "BTCUSDT", "比特币", "crypto_core", "DC", 100.0, 90.0, 5.0, 5.0, 0.25, direction=1),
            SignalCandidate("2026-12-10 20:00 UTC", "ETHUSDT", "以太坊", "crypto_core", "V6", 100.0, 110.0, 5.0, 5.0, 0.15, direction=-1),
        ],
        raw_signal_symbols=["BTCUSDT", "ETHUSDT"],
        btc_daily_atr_pct=0.072,
        btc_daily_date="2026-12-09",
    )
    monkeypatch.setattr(eng.strategy, "evaluate_4h_close", lambda *a, **kw: fake_ev)

    res = eng.run_4h_cycle(dry_run=False)
    assert len(res["opened"]) == 2
    # 净值 10,000U，止损距 sd=10.0：
    # BTC 多头（BTC 高波 0.70x）：r_usd = 10000 * 0.0143 * 0.70 = 100.1U -> qty = 10.01
    # ETH 空头（BTC 高波 0.70x * 空头 0.85x）：r_usd = 10000 * 0.0143 * 0.70 * 0.85 = 85.085U -> floor_to_step(8.5085, 0.001) = 8.508
    assert brk.opened_qtys["BTCUSDT"] == pytest.approx(10.01)
    assert brk.opened_qtys["ETHUSDT"] == pytest.approx(8.508)
    assert float(db.get_state("crypto_last_btc_1d_atrp")) == pytest.approx(0.072)

    eng.handle_telegram_update({"message": {"text": "/status"}})
    assert any("动态定仓(C1/C3)" in m and "7.20%" in m for m in ntf.messages)


def test_u1_u4_mild_us_risk_formula_and_hard_cap() -> None:
    """验证美股 U4_RS_TILT_MILD 三档倾斜、U1_SECSCALE_80 三槽阶梯、H1/试运行叠乘与硬上限护栏。"""
    base = 0.015
    # 1) 首槽（same_sector=0）下 RS63 三档：1.75% / 1.50% / 1.20%
    r_hi, m_hi = resolve_us_entry_risk(base, 1.0, 0.30, 0)
    r_mid, m_mid = resolve_us_entry_risk(base, 1.0, 0.10, 0)
    r_lo, m_lo = resolve_us_entry_risk(base, 1.0, 0.099, 0)
    assert r_hi == pytest.approx(0.0175) and m_hi["tilt_tier"] == "RS>=30%"
    assert r_mid == pytest.approx(0.0150) and m_mid["tilt_tier"] == "RS10-30%"
    assert r_lo == pytest.approx(0.0120) and m_lo["tilt_tier"] == "RS<10%"

    # 2) 同行业第 2 槽 (0.80x) 与第 3/4 槽 (0.60x)
    r_s2, _ = resolve_us_entry_risk(base, 1.0, 0.35, 1)
    r_s3, _ = resolve_us_entry_risk(base, 1.0, 0.35, 2)
    r_s4, _ = resolve_us_entry_risk(base, 1.0, 0.35, 3)
    assert r_s2 == pytest.approx(0.0175 * 0.80)
    assert r_s3 == pytest.approx(0.0175 * 0.60)
    assert r_s4 == pytest.approx(0.0175 * 0.60)

    # 3) H1_US 一级降档 (0.65x) 与熔断重启 50% 试运行期 (0.50x) 硬上限校验
    r_prob, m_prob = resolve_us_entry_risk(base, 0.50, 0.45, 0)
    assert r_prob == pytest.approx(0.0175 * 0.50)
    assert m_prob["hard_cap_risk"] == pytest.approx(0.0175 * 0.50)

    # 即使误配激进 hi_risk=0.030，max_single_risk_pct=0.0175 硬护栏依然严格封顶于 0.0175 * throttle_mult
    r_capped, _ = resolve_us_entry_risk(
        base,
        0.65,
        0.50,
        0,
        {"max_single_risk_pct": 0.0175, "rs_risk_tilt": {"hi_risk": 0.030}},
    )
    assert r_capped == pytest.approx(0.0175 * 0.65)

    # 4) enabled=False 一键退回原版 1.50% * throttle_mult
    r_flat, m_flat = resolve_us_entry_risk(base, 0.65, 0.50, 2, {"enabled": False})
    assert r_flat == pytest.approx(0.015 * 0.65)
    assert m_flat["enabled"] is False


def test_u1_market_open_post_fill_dynamic_sector_counting_no_prededuction(tmp_path: Path) -> None:
    """P1-4 核心防呆：高顺位同行业候选在 09:32 ET 因宽点差被拒单时，绝不预扣行业首槽，次席同业补位仍享 1.00x！"""

    class _MockUsBroker:
        supports_native_stop_loss = False

        def __init__(self) -> None:
            self.opened_qtys: Dict[str, float] = {}

        def get_exchange_positions(self) -> Dict[str, Dict]:
            return {}

        def get_open_orders(self) -> List[Dict]:
            return []

        def get_account_snapshot(self) -> AccountSnapshot:
            return AccountSnapshot(10000.0, 10000.0, 0.0, 0.0, 0)

        def get_contract_specs(self, syms: List[str]) -> Dict[str, ContractSpec]:
            return {
                s: ContractSpec(s, "TRADING", "EQUITY_SPOT", 0.01, 0.001, 0.001, 5.0, 2, 3)
                for s in syms
            }

        def get_24h_quote_volumes(self) -> Dict[str, float]:
            return {s: 5e7 for s in ("NVDAUSDT", "AVGOUSDT", "AMDUSDT", "LLYUSDT", "QQQUSDT")}

        def get_book_ticker(self, sym: str):
            # 模拟排名第 1 的 NVDA 开盘点差过宽 (1.0% > 0.25%) 被拒单！其余标的精确报价 100.0
            if sym == "NVDAUSDT":
                return (99.0, 100.0)
            return (100.0, 100.0)

        def get_last_price(self, sym: str) -> float:
            return 100.0

        def ensure_account_settings(self, sym: str, lev: int, mtype: str) -> None:
            return None

        def open_position_with_protection(self, **kwargs) -> ExecutionResult:
            sym = kwargs["symbol"]
            qty = float(kwargs["qty"])
            self.opened_qtys[sym] = qty
            return ExecutionResult(True, sym, "OPEN", filled_qty=qty, avg_price=100.0, order_id=f"oid_{sym}")

    settings, macro_cfg, universe = load_configs(str(BOT_DIR / "config" / "settings.example.yaml"))
    settings["core_sweep"]["enabled"] = False
    settings["capital"]["max_total_leverage"] = 1.0
    settings["capital"]["max_single_notional_pct"] = 0.50

    db = StateDB(tmp_path / "us_s2.db")
    brk = _MockUsBroker()
    ntf = _CaptureNotifier()
    eng = SopBotEngine(settings, macro_cfg, universe, "paper", db, brk, fetcher=None, notifier=ntf)

    # 同一天 4 只候选（均设入场价 100，初始止损 80，单股止损距 sd=20）：
    # 1) NVDA (半导体, RS=+45%) -> 开盘宽点差被拒！
    # 2) AVGO (半导体, RS=+35%) -> 补位成为半导体实证成交第 1 槽：1.75% * 1.00x = 175U 风险 -> qty = 175 / 20 = 8.75 股
    # 3) AMD  (半导体, RS=+20%) -> 半导体第 2 槽：1.50% * 0.80x = 120U 风险 -> qty = 120 / 20 = 6.00 股
    # 4) LLY  (医药,   RS=+5%)  -> 医药独立第 1 槽：1.20% * 1.00x = 120U 风险 -> qty = 120 / 20 = 6.00 股
    cands = [
        SignalCandidate("2026-12-10", "NVDAUSDT", "英伟达", "tech_us", "A", 100.0, 80.0, 10.0, 10.0, 0.45),
        SignalCandidate("2026-12-10", "AVGOUSDT", "博通", "tech_us", "A", 100.0, 80.0, 10.0, 10.0, 0.35),
        SignalCandidate("2026-12-10", "AMDUSDT", "AMD", "tech_us", "A", 100.0, 80.0, 10.0, 10.0, 0.20),
        SignalCandidate("2026-12-10", "LLYUSDT", "礼来", "nontech_us", "A", 100.0, 80.0, 10.0, 10.0, 0.05),
    ]
    db.save_pending_signals(cands, "2026-12-11", approval_status="AUTO")

    out = eng.run_market_open(dry_run=False, exec_date_override="2026-12-11")
    assert "NVDAUSDT" not in brk.opened_qtys
    assert any(s["symbol"] == "NVDAUSDT" for s in out["skipped"])
    assert brk.opened_qtys["AVGOUSDT"] == pytest.approx(8.75)
    assert brk.opened_qtys["AMDUSDT"] == pytest.approx(6.00)
    assert brk.opened_qtys["LLYUSDT"] == pytest.approx(6.00)

    eng.handle_telegram_update({"message": {"text": "/status"}})
    assert any("动态定仓(U1/U4)" in m and "1.20%/1.50%/1.75%" in m for m in ntf.messages)


def test_universe_34_sector_integrity_and_unmapped_symbol_isolation(tmp_path: Path, monkeypatch) -> None:
    """验证 universe_34.yaml 34 标的全量行业与 universe_screener.SECTOR_MAP 1:1 对齐，且未知代码隔离不混入公共桶。"""
    _, _, universe = load_configs(str(BOT_DIR / "config" / "settings.example.yaml"))
    assert len(universe) == 34
    for u in universe:
        assert u.sector
        assert not u.sector.startswith("UNMAPPED:")
        assert u.sector != "其他"
        assert u.sector == SECTOR_MAP[u.yahoo]

    # 两个未知代码必须各自独立隔离，绝不合并为同一个“其他”桶误触发 0.80x 降权
    s1 = resolve_symbol_sector("ZZZ1USDT", "ZZZ1", "")
    s2 = resolve_symbol_sector("ZZZ2USDT", "ZZZ2", "")
    assert s1 == "UNMAPPED:ZZZ1"
    assert s2 == "UNMAPPED:ZZZ2"
    assert s1 != s2

    # 若向 universe_34.yaml 写入未登记行业的新正股，启动加载必须直接抛 ValueError 阻断防呆
    bad_uni = {
        "macro": {"qqq": {"yahoo": "QQQ"}, "spy": {"yahoo": "SPY"}, "vix": {"yahoo": "^VIX"}},
        "symbols": [
            {"symbol": "ZZZZUSDT", "yahoo": "ZZZZ", "stooq": "zzzz.us", "cn_name": "未知测试股", "category": "tech_us"}
        ],
    }
    bad_dir = tmp_path / "bad_bot"
    (bad_dir / "config").mkdir(parents=True)
    (bad_dir / "config" / "universe_34.yaml").write_text(yaml.safe_dump(bad_uni, allow_unicode=True), encoding="utf-8")
    (bad_dir / "config" / "settings.example.yaml").write_text(
        (BOT_DIR / "config" / "settings.example.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.setattr("bot.runner.BOT_DIR", bad_dir)
    with pytest.raises(ValueError, match="缺少有效行业分类"):
        load_configs()
