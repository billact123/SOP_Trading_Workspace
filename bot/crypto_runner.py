"""SOP_Crypto_v7（V7_VOL12_NOWKND）币安 U 本位永续 4H 多空全自动交易机器人主调度器。

默认按「方案 B 进取档（总资金 65% 美股 B 1.5% + 35% 加密子账号 @ 1.43% 风险 / 40% 熔断 / 全额自动复利）」运行，
支持任意实盘资金规模（capital_cap_usdt=0 自动随子账号净值复利），与现网美股容器物理隔离。

常用命令:
  python -m bot.crypto_runner --job inspect_crypto
  python -m bot.crypto_runner --mode paper --job scan_4h --dry-run
  python -m bot.crypto_runner --mode paper --job watchdog
  python -m bot.crypto_runner --mode paper --daemon
"""

from __future__ import annotations

import argparse
import atexit
import html
import json
import logging
import math
import os
import re
import secrets
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from dotenv import load_dotenv

from bot.core.capital_ledger import (
    apply_manual_capital_flow,
    apply_manual_passive_yield,
    format_monthly_capital_section,
    format_slippage_report_card,
    sync_capital_and_nav,
    undo_manual_passive_yield,
)
from bot.core.models import AccountSnapshot, ContractSpec, PositionRecord
from bot.core.portfolio import compute_dd_throttle_multipliers, floor_to_step
from bot.core.rebalance_monitor import (
    evaluate_cross_account_rebalance,
    format_rebalance_card,
    read_latest_equity_from_db_with_status,
)
from bot.core.strategy_crypto_v7 import (
    Bar4H,
    StrategyCryptoV7,
    compute_crypto_order_plan,
    make_bar_4h,
    resolve_crypto_entry_risk,
)
from bot.exchange.base import BrokerAdapter
from bot.exchange.binance_futures import BinanceAPIError, BinanceFuturesAdapter, SecurityViolation, matches_protection
from bot.exchange.paper_broker import PaperBrokerAdapter
from bot.notify.telegram_bot import TelegramNotifier
from bot.storage.state_db import StateDB, validate_runtime_mode

ROOT_DIR = Path(__file__).resolve().parent.parent
BOT_DIR = ROOT_DIR / "bot"

logger = logging.getLogger("sop_crypto_bot")


def touch_daemon_heartbeat(path: Optional[str] = None) -> str:
    """刷新加密常驻调度器心跳时间戳文件（供 Docker HEALTHCHECK 校验调度器存活）。"""
    hb_path = path or os.getenv("SOP_HEARTBEAT_FILE") or os.path.join(tempfile.gettempdir(), "sop_daemon_heartbeat")
    try:
        Path(hb_path).write_text(str(int(time.time())), encoding="utf-8")
    except Exception:
        pass
    return hb_path


def setup_crypto_logging(log_dir: str = "bot/logs_crypto") -> None:
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    log_file = Path(log_dir) / f"sop_crypto_{datetime.now(timezone.utc).strftime('%Y%m%d')}.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
    )
    logging.getLogger("apscheduler.executors.default").setLevel(logging.WARNING)
    logging.getLogger("apscheduler.scheduler").setLevel(logging.WARNING)


def _validate_crypto_settings(settings: Dict, override: Optional[str] = None) -> str:
    if not isinstance(settings, dict) or not isinstance(settings.get("execution"), dict):
        raise ValueError("缺少 execution 配置")
    exe = settings["execution"]
    mode = validate_runtime_mode(exe.get("mode"))
    if exe.get("venue") != "futures":
        raise ValueError("加密 venue 必须为 futures")
    for key in ("bot_id", "account_group"):
        value = exe.get(key, settings.get(key))
        if not isinstance(value, str) or not value.strip() or (key in settings and settings[key] != value):
            raise ValueError(f"{key} 缺失、为空或配置冲突")
    return mode if override is None else validate_runtime_mode(override)


def load_crypto_configs(settings_path: Optional[str] = None) -> tuple[Dict, str, Dict[str, str]]:
    sp = Path(settings_path) if settings_path is not None else BOT_DIR / "config" / "crypto_settings.yaml"
    if not sp.is_file():
        raise FileNotFoundError(f"加密配置文件不存在或不是文件: {sp}")
    with open(sp, "r", encoding="utf-8") as f:
        settings = yaml.safe_load(f)
    # 离线策略回放可显式解析纸面模板。任何启动都须通过 build_crypto_engine 的完整身份校验。
    template = BOT_DIR / "config" / "crypto_settings.example.yaml"
    if settings_path is not None and sp.resolve() == template.resolve():
        if settings.get("execution", {}).get("mode") != "paper":
            raise ValueError("模板仅限纸面回放")
    else:
        _validate_crypto_settings(settings)
        load_dotenv(BOT_DIR / ".env.crypto")

    up = BOT_DIR / "config" / "crypto_universe_6.yaml"
    with open(up, "r", encoding="utf-8") as f:
        uni_raw = yaml.safe_load(f)

    bench = str(uni_raw.get("benchmark_symbol", "BTCUSDT")).strip().upper()
    cn_names = {str(x["symbol"]).strip().upper(): str(x["cn_name"]) for x in uni_raw["symbols"]}
    return settings, bench, cn_names


class CryptoBotEngine:
    """SOP_Crypto_v7 多空 4H 核心调度器（与美股 SopBotEngine 物理隔离，支持单测依赖注入）。"""

    def __init__(
        self,
        settings: Dict,
        benchmark_symbol: str,
        cn_names: Dict[str, str],
        mode: str,
        db: StateDB,
        broker: BrokerAdapter,
        notifier: TelegramNotifier,
    ) -> None:
        self.settings = settings
        self.benchmark_symbol = benchmark_symbol
        self.cn_names = cn_names
        self.symbols = list(cn_names.keys())
        self.mode = validate_runtime_mode(mode)
        self.db = db
        self.broker = broker
        if isinstance(broker, BinanceFuturesAdapter):
            broker.intent_db = db
        self._watch_nav = None
        self.notifier = notifier
        self.strategy_cfg = dict(settings.get("strategy_crypto_v7") or {})
        self.strategy = StrategyCryptoV7(self.strategy_cfg)
        self._op_lock = threading.RLock()
        self._missing_pos_ticks: Dict[str, int] = {}
        self._missing_pos_first_ts: Dict[str, float] = {}
        self._recon_mismatch_streak: int = int(self.db.get_state("recon_mismatch_streak", "0") or 0)
        try:
            self.db.set_state("max_slots", str(self.strategy.max_slots))
        except Exception as exc:
            logger.warning("初始化加密 max_slots 状态失败: %s", exc)

    def _check_probation_relatch(self, nav_st, dry_run: bool = False) -> bool:
        """4.3: 重启试运行期内若 NAV 较重启锚点再跌 >= 15%，立即重新锁存熔断并重置 peak_nav=当前NAV。"""
        if not self._trusted_nav(nav_st) or self.db.get_state("resume_probation_active", "0") != "1":
            return False
        if self.db.get_state("breaker_latched", "0") == "1":
            return False
        anchor = float(self.db.get_state("resume_probation_anchor_nav", "0") or 0.0)
        if anchor <= 0 or nav_st.nav <= 0 or nav_st.nav > anchor * 0.85:
            return False
        if dry_run:
            return True
        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.db.save_nav_state_atomic(
            shares=nav_st.shares,
            peak_nav=nav_st.nav,
            net_principal=nav_st.net_principal,
            last_equity=nav_st.real_equity,
            peak_equity=nav_st.real_equity,
            extra_state={"resume_probation_active": "0", "paused": "1", "breaker_latched": "1",
                         "breaker_latched_at_utc": now_utc},
        )
        self.notifier.send_message(
            f"🛑 <b>[SOP_Crypto_v7 试运行期二次熔断已锁存]</b>\n"
            f"试运行期净值从重启锚点 {anchor:.4f} 跌至 <b>{nav_st.nav:.4f}</b>（触及 -15% 红线），已立即重新锁存暂停新开仓。"
        )
        return True

    def run_daily_rebalance_check(self, sibling_db_path: Optional[str] = None, force: bool = False) -> Dict:
        """4.4/P2-2: 每日 UTC 00:05 跨赛道 65/35 偏离度检查，兄弟库读取失败时明确告警。"""
        today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if (not force) and self.db.get_state("last_rebalance_check_utc_date", "") == today_utc:
            return {"skipped_duplicate": True, "date": today_utc}
        acc = self.broker.get_account_snapshot()
        cr_eq = float(acc.total_margin_balance)
        sib_path = sibling_db_path or str(BOT_DIR / "data" / "sop_bot.db")
        us_eq, err = read_latest_equity_from_db_with_status(sib_path)
        self.db.set_state("last_rebalance_check_utc_date", today_utc)
        if us_eq is None:
            self.db.set_state("rebalance_sibling_error", err or "unknown")
            if force or self.db.get_state("last_rebalance_err_alert_date", "") != today_utc:
                self.db.set_state("last_rebalance_err_alert_date", today_utc)
                self.notifier.send_message(
                    f"⚠️ <b>[SOP_Crypto_v7 跨赛道再平衡巡检异常]</b>\n"
                    f"无法读取美股子账号账本净值：{html.escape(str(err))}\n"
                    f"请检查容器只读挂载，或手动发送 <code>/rebalance 美股净值U</code> 核对。"
                )
            return {"error": err, "crypto_equity": cr_eq}
        self.db.set_state("rebalance_sibling_error", "")
        res_rb = evaluate_cross_account_rebalance(us_eq, cr_eq)
        if res_rb.get("needs_rebalance"):
            self.db.set_state(
                "last_rebalance_alert_json",
                json.dumps({"ts_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **res_rb}, ensure_ascii=False),
            )
            self.notifier.send_message(format_rebalance_card(res_rb))
        return res_rb

    def _sync_nav_status(self, notify_flows: bool = True):
        cap = float(self.settings.get("capital", {}).get("capital_cap_usdt", 0.0))
        return sync_capital_and_nav(
            db=self.db,
            broker=self.broker,
            notifier=self.notifier,
            mode=self.mode,
            strategy_label="SOP_Crypto_v7",
            capital_cap_usdt=cap,
            max_dd_breaker_pct=self._max_dd_breaker_pct(),
            notify_flows=notify_flows,
        )

    def _max_dd_breaker_pct(self) -> float:
        return float(self.settings.get("capital", {}).get("max_dd_breaker_pct", 0.40))

    def _dd_warn_pct(self) -> float:
        return float(self.settings.get("capital", {}).get("dd_warn_pct", 0.35))

    def _load_last_sig_map(self) -> Dict[str, int]:
        raw = self.db.get_state("crypto_last_sig_ms_json", "")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return {str(k): int(v) for k, v in data.items()}
        except Exception:
            return {}

    def _save_last_sig_map(self, mp: Dict[str, int]) -> None:
        self.db.set_state("crypto_last_sig_ms_json", json.dumps(mp, ensure_ascii=False))

    def _check_and_alert_sl_slippage(self) -> Optional[Dict]:
        """审计红线：检查最近 N 笔真实止损（多空方向已校正）均滑点是否超过阈值（默认 30 笔 > 30 bps），全异常隔离。"""
        try:
            mon = self.settings.get("monitoring") or {}
            win = max(1, int(mon.get("sl_slippage_alert_window") or 30))
            thr_bps = float(mon.get("sl_slippage_alert_bps") or 30.0)
            stats = self.db.get_recent_sl_slippage_stats(limit=win)
            if stats["count"] >= win and stats["avg_bps"] > thr_bps:
                today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                if self.db.get_state("last_sl_slip_alert_date", "") != today_str:
                    self.db.set_state("last_sl_slip_alert_date", today_str)
                    self.notifier.send_message(
                        f"⚠️ <b>[SOP_Crypto_v7 止损滑点红线告警]</b>\n"
                        f"近 {stats['count']} 笔止损均滑点 <b>{stats['avg_bps']:+.1f} bps</b> ({stats['avg_bps']/100.0:.2f}%) "
                        f"已超过 {thr_bps:.0f} bps 红线（P50 {stats['p50_bps']:+.1f} / P90 {stats['p90_bps']:+.1f} / 最差 {stats['max_bps']:+.1f} bps）！\n"
                        f"请核查币安盘口流动性或评估是否暂降风险档位。"
                    )
            return stats
        except Exception as exc:
            logger.warning("加密止损滑点告警检查异常（已隔离，不影响主交易流程）: %s", exc)
            return None

    def _check_and_alert_entry_slippage(self) -> Optional[Dict]:
        """开仓滑点红线：检查最近 N 笔开仓（默认 30 笔）均滑点是否超过阈值（默认 15 bps），全异常隔离。"""
        try:
            mon = self.settings.get("monitoring") or {}
            win = max(1, int(mon.get("entry_slippage_alert_window") or 30))
            thr_bps = float(mon.get("entry_slippage_alert_bps") or 15.0)
            stats = self.db.get_recent_category_slippage_stats(["ENTRY"], limit=win)
            if stats["count"] >= win and stats["avg_bps"] > thr_bps:
                today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                if self.db.get_state("last_entry_slip_alert_date", "") != today_str:
                    self.db.set_state("last_entry_slip_alert_date", today_str)
                    self.notifier.send_message(
                        f"⚠️ <b>[SOP_Crypto_v7 开仓滑点告警]</b>\n"
                        f"近 {stats['count']} 笔开仓均滑点 <b>{stats['avg_bps']:+.1f} bps</b> "
                        f"(P50 {stats['p50_bps']:+.1f} / P90 {stats['p90_bps']:+.1f} / 最差 {stats['max_bps']:+.1f} bps) "
                        f"已超过 {thr_bps:.0f} bps 红线！请评估盘口冲击与下单模式。"
                    )
            return stats
        except Exception as exc:
            logger.warning("加密开仓滑点告警检查异常（已隔离，不影响主交易流程）: %s", exc)
            return None

    def _record_equity_snapshot(self, acc: Optional[AccountSnapshot] = None, nav_st: Optional[Any] = None):
        try:
            if nav_st is None:
                nav_st = self._sync_nav_status(notify_flows=True)
            if not self._trusted_nav(nav_st):
                return nav_st
            acc = nav_st.snapshot
            dd = nav_st.dd_pct
            self.db.record_equity_snapshot(
                acc.total_margin_balance,
                nav_st.effective_equity,
                nav_st.eq_peak_adjusted,
                dd * 100.0,
                acc.total_notional,
                len(self.db.get_open_positions()),
                nav=nav_st.nav,
                peak_nav=nav_st.peak_nav,
                shares=nav_st.shares,
                net_principal=nav_st.net_principal,
            )
            warn_pct = self._dd_warn_pct()
            if dd >= warn_pct:
                today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                if self.db.get_state("last_dd_warn_date", "") != today_str:
                    self.db.set_state("last_dd_warn_date", today_str)
                    self.notifier.send_message(
                        f"⚠️ <b>[SOP_Crypto_v7 回撤预警]</b>\n"
                        f"加密子账号策略回撤已达 <b>{dd*100:.2f}%</b>（NAV {nav_st.nav:.4f} / 高点 {nav_st.peak_nav:.4f} | 预警 {warn_pct*100:.0f}% / 熔断 {self._max_dd_breaker_pct()*100:.0f}%）\n"
                        f"当前总净值 {acc.total_margin_balance:.2f}U，请评估是否通过主账号再平衡。"
                    )
            return nav_st
        except Exception as exc:
            logger.warning("记录加密净值快照失败: %s", exc)
            return None

    def _trusted_nav(self, nav, *, require_snapshot=True) -> bool:
        if (nav is None or nav.flow_sync_degraded or nav.snapshot_untrusted or nav.earn_in_flight
                or self.db.get_state("flow_sync_degraded", "0") != "0"
                or self.db.get_state("nav_snapshot_degraded", "0") != "0"
                or not math.isfinite(nav.nav) or not math.isfinite(nav.real_equity)):
            return False
        if nav.snapshot is None:
            return self.mode == "paper" and not require_snapshot
        return nav.snapshot.total_margin_balance == nav.real_equity

    def _risk_block(self, nav, required: float = 0.0) -> str:
        if self.db.is_paused() or self.db.get_state("breaker_latched", "0") != "0":
            return "人工暂停或熔断锁存"
        if not self._trusted_nav(nav) or nav.allow_new_risk is not True or nav.tripped or nav.nav <= 0:
            return "账户净值或流水未通过准入"
        if self.db.crypto_intents():
            return "存在待查委托"
        if self.db.get_state("crypto_protection_blocked", "0") != "0":
            return "存在未核实的保护单"
        if self.mode != "paper" and getattr(self.broker, "permissions_verified", False) is not True:
            return "加密 API 权限未经核实"
        balance = nav.snapshot.available_balance
        if (type(balance) not in (float, int) or not math.isfinite(balance) or balance <= 0
                or not math.isfinite(required) or required < 0 or balance < required):
            return "可用保证金不足或未知"
        return ""

    def _preflight(self):
        self._watch_nav = None
        try:
            result = self.run_watchdog(fast_verify_fills=True)
            if "error" in result or "snapshot_error" in result or result.get("mismatches"):
                return None, "前置巡检未通过"
            return self._watch_nav, self._risk_block(self._watch_nav)
        except Exception as exc:
            logger.exception("前置巡检异常")
            return None, f"前置巡检异常 {exc}"

    def _resolve_risk_throttle(self, nav_st, *, read_only: bool = False) -> tuple[float, float, str]:
        """H1a/H1b + P1-7: 按实时 NAV 回撤与重启试运行状态计算加密单笔风险乘数。"""
        prob_active = self.db.get_state("resume_probation_active", "0") == "1"
        if (prob_active and not read_only and self._trusted_nav(nav_st, require_snapshot=False)
                and nav_st.allow_new_risk is True):
            anchor = float(self.db.get_state("resume_probation_anchor_nav", "0") or 0.0)
            if anchor > 0 and nav_st.nav >= anchor * 1.10:
                self.db.set_state("resume_probation_active", "0")
                prob_active = False
                self.notifier.send_message(
                    f"🎉 <b>[SOP_Crypto_v7 重启试运行期满]</b>\n"
                    f"净值 NAV 已从 {anchor:.4f} 修复至 <b>{nav_st.nav:.4f}</b>（+10%），已自动恢复标准风险档位。"
                )
        t_cfg = (self.settings.get("capital") or {}).get("dd_throttle")
        return compute_dd_throttle_multipliers(
            dd_pct=float(nav_st.dd_pct),
            throttle_cfg=t_cfg,
            default_d1=0.18,
            default_d2=0.28,
            default_c1=1.0,
            default_c2=1.0,
            probation_active=prob_active,
        )

    def _resolve_candidate_entry_risk(
        self,
        throttle_mult: float,
        direction: int,
        btc_daily_atr_pct: Optional[float] = None,
    ) -> tuple[float, Dict[str, Any]]:
        """方案 2（C1_BTCVOL_HIGH + C3_SHORT_RISK_085）：按因果已收盘 UTC 日线 BTC ATR% 与多空方向缩放单笔风险。"""
        cap_cfg = self.settings.get("capital") or {}
        base_risk = float(cap_cfg.get("risk_per_trade", 0.0143))
        sizing_cfg = cap_cfg.get("dynamic_sizing")
        atrp = btc_daily_atr_pct
        if atrp is None:
            raw_atrp = self.db.get_state("crypto_last_btc_1d_atrp", "")
            try:
                atrp = float(raw_atrp) if raw_atrp else math.nan
            except Exception:
                atrp = math.nan
        return resolve_crypto_entry_risk(
            base_risk=base_risk,
            throttle_mult=throttle_mult,
            direction=direction,
            btc_daily_atr_pct=atrp if atrp is not None else math.nan,
            sizing_cfg=sizing_cfg,
        )

    def _query_recent_exit_fill(self, sym: str, since_ms: int, direction: int, expected_qty: float):
        """P3-2: 兼容真适配器 expected_qty 多单聚合与单测 3 参 Mock Broker。"""
        try:
            return self.broker.get_recent_exit_fill(sym, since_ms, direction=direction, expected_qty=expected_qty)
        except TypeError:
            return self.broker.get_recent_exit_fill(sym, since_ms, direction=direction)

    def fetch_closed_4h_bars(self, limit: int = 1500) -> Dict[str, List[Bar4H]]:
        """从币安永续拉取核心 6 币严格已收盘 UTC 4H K 线（P3-3 纳入服务器时钟偏移防未闭合柱）。"""
        offset_ms = int(getattr(self.broker, "_time_offset_ms", 0) or 0)
        now_ms = int(time.time() * 1000) + offset_ms
        out: Dict[str, List[Bar4H]] = {}
        for sym in self.symbols:
            raw = self.broker.get_klines(sym, interval="4h", limit=limit)
            bars: List[Bar4H] = []
            for r in raw:
                if int(r["close_time_ms"]) <= now_ms - 1000:
                    bars.append(
                        make_bar_4h(
                            int(r["open_time_ms"]),
                            int(r["close_time_ms"]),
                            float(r["open"]),
                            float(r["high"]),
                            float(r["low"]),
                            float(r["close"]),
                            float(r["volume"]),
                        )
                    )
            out[sym] = bars
        return out

    def _apply_close_fill_to_position(
        self,
        pos: PositionRecord,
        res: Any,
        spec: ContractSpec,
        trade_date: str,
        ref_px: float,
        reason: str,
        side_tag: str = "CLOSE",
        fill_category: str = "",
    ) -> tuple[bool, float, float]:
        """平仓结算单一入口：按实际 filled_qty 扣减持仓，部分成交保持 OPEN 绝不删仓变裸仓（C-4）。"""
        pre_qty = pos.qty
        filled = float(getattr(res, "filled_qty", 0.0) or 0.0)
        if not math.isfinite(filled) or not 0.0 < filled <= pre_qty:
            return False, 0.0, 0.0
        exit_px = float(getattr(res, "avg_price", 0.0) or 0.0) or ref_px
        fee_est = (pos.entry_price + exit_px) * filled * 0.0005
        rem_qty = float(Decimal(str(pre_qty)) - Decimal(str(filled)))
        is_fully_closed = not res.is_partial and rem_qty == 0
        oid = str(getattr(res, "order_id", "") or "")
        idem = f"CR_CLOSE:{pos.symbol}:{oid}:{pre_qty:.8f}:{filled:.8f}" if oid else None
        applied, net_r = self.db.apply_close_position_atomic(
            pos=pos,
            exit_date=trade_date,
            exit_price=exit_px,
            filled_qty=filled,
            fee_usdt=fee_est,
            funding_usdt=0.0,
            exit_reason=reason,
            is_fully_closed=is_fully_closed,
            remaining_qty=rem_qty,
            record_fill=True,
            fill_side=side_tag,
            expected_price=ref_px if ref_px > 0 else exit_px,
            fill_fee_usdt=exit_px * filled * 0.0005,
            idempotency_key=idem,
            fill_category=fill_category,
        )
        if not applied:
            return False, 0.0, 0.0
        if not is_fully_closed:
            pos.qty = rem_qty
            self.notifier.send_message(
                f"⚠️ <b>[SOP_Crypto_v7 部分成交提醒] {pos.symbol}({pos.cn_name}) · {reason}</b>\n"
                f"已平仓 {filled:.4f} @ {exit_px:.4f}，剩余 <b>{rem_qty:.4f}</b> 仍保持 OPEN，需核验保护。"
            )
        return is_fully_closed, filled, net_r

    def run_paper_sl_tp_guard(self) -> Dict:
        """paper 模拟盘 30 秒实时盘口止损/止盈触发器（精确模拟交易所 24H 原生 STOP_MARKET / TAKE_PROFIT_MARKET）。"""
        with self._op_lock:
            if self.mode != "paper":
                return {"checked": 0, "triggered": []}
            open_pos = self.db.get_open_positions()
            if not open_pos:
                return {"checked": 0, "triggered": []}

            specs = self.broker.get_contract_specs(list(open_pos.keys()))
            triggered: List[Dict] = []
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

            for sym, pos in list(open_pos.items()):
                spec = specs.get(sym)
                if not spec:
                    continue
                try:
                    bid1, ask1 = self.broker.get_book_ticker(sym)
                except Exception:
                    continue
                d = 1 if getattr(pos, "direction", 1) >= 0 else -1
                check_px = bid1 if d == 1 else ask1
                if check_px <= 0:
                    continue

                hit_sl = (check_px <= pos.cur_sl) if d == 1 else (check_px >= pos.cur_sl)
                hit_tp = False
                if pos.tp_price and pos.tp_price > 0:
                    hit_tp = (check_px >= pos.tp_price) if d == 1 else (check_px <= pos.tp_price)

                if hit_sl or hit_tp:
                    reason = "模拟盘原生止损触发" if hit_sl else "模拟盘V6止盈触发"
                    side_tag = "SL_CLOSE" if hit_sl else "TP_CLOSE"
                    cat_tag = "SL" if hit_sl else "TP"
                    exp_px = pos.cur_sl if hit_sl else float(pos.tp_price or check_px)
                    res = self.broker.close_position_protective(sym, pos.qty, spec, direction=d)
                    if res.success and float(res.filled_qty or 0.0) > 0:
                        fully_closed, filled_q, net_r = self._apply_close_fill_to_position(
                            pos, res, spec, today_str, exp_px, reason, side_tag=side_tag, fill_category=cat_tag
                        )
                        triggered.append({
                            "symbol": sym, "reason": reason, "exit_price": res.avg_price,
                            "filled_qty": filled_q, "fully_closed": fully_closed, "net_r": round(net_r, 2),
                        })
                        dir_lbl = "做多" if d == 1 else "做空"
                        icon = "🛡️" if hit_sl else "🎯"
                        net_pct = (d * (res.avg_price - pos.entry_price) / pos.entry_price * 100.0) if pos.entry_price > 0 else 0.0
                        self.notifier.send_message(
                            f"{icon} <b>[SOP_Crypto_v7 {reason}] {sym}({pos.cn_name}) · {pos.engine} {dir_lbl}</b>\n"
                            f"入场 {pos.entry_price:.4f} → 成交 {res.avg_price:.4f} ({net_pct:+.2f}%)"
                        )
                        if hit_sl:
                            self._check_and_alert_sl_slippage()

            return {"checked": len(open_pos), "triggered": triggered}

    def _halt(self, message: str) -> None:
        self.db.set_paused(True)
        logger.error("%s", message)
        self.notifier.send_message(f"🚨 [SOP_Crypto_v7 暂停新增风险] {html.escape(message)}")

    def _reconcile_intents(self) -> Dict:
        pending = self.db.crypto_intents()
        if pending:
            self._halt("存在待查委托，按原单号核对，禁止重发")
        for cid, intent in pending.items():
            row = self.broker.query_intent(intent)
            if row is not None:
                self.db.log_audit("CRYPTO_RECON", intent["symbol"], intent, row)
                self.db.finish_crypto_intent(cid)
        return {item["symbol"]: item for item in pending.values()}

    def _track_actual(self, sym, info, pos=None, initial_sl=None) -> PositionRecord:
        """按带方向实仓登记。反向仓不能沿用原方向的止损价或单号。"""
        signed = float(info["qty"])
        if not math.isfinite(signed) or not signed:
            raise ValueError("实仓数量非法")
        direction = 1 if signed > 0 else -1
        if pos is None or pos.direction != direction:
            entry = float(info.get("entryPrice") or info.get("markPrice") or self.broker.get_last_price(sym))
            if not math.isfinite(entry) or entry <= 0:
                raise ValueError("接管实仓缺少价格")
            stop = initial_sl or entry * (1 - direction * 0.03)
            pos = PositionRecord(sym, self.cn_names.get(sym, sym), "ORPHAN", abs(signed), entry,
                                 stop, stop, None, entry, "", "", datetime.now(timezone.utc).date().isoformat(),
                                 direction=direction)
            self.db.open_new_position(pos)
        elif pos.qty != abs(signed):
            pos.qty = abs(signed)
            pos.entry_price = float(info.get("entryPrice") or pos.entry_price)
            self.db.update_open_position(pos)
        return pos

    def _protect(self, pos, orders, spec, rescued, *, residual=False, stop_submitted=False) -> bool:
        """同一实仓只遍历一次。补单后重读视图，击穿则转统一结算。"""
        if isinstance(self.broker, PaperBrokerAdapter):
            return False
        sym, side = pos.symbol, "SELL" if pos.direction == 1 else "BUY"
        cfg = self.settings.get("execution", {})
        wt, pp = cfg.get("sl_working_type", "CONTRACT_PRICE"), bool(cfg.get("sl_price_protect", True))
        targets = [("STOP_MARKET", pos.cur_sl, "sl_order_id")]
        if pos.engine in ("V6", "B") and pos.tp_price:
            targets.append(("TAKE_PROFIT_MARKET" if pos.engine == "V6" else "LIMIT", pos.tp_price, "tp_order_id"))
        for kind, target, attr in targets:
            price = floor_to_step(target, spec.tick_size)
            match = next((o for o in orders if matches_protection(o, sym, side, kind, pos.qty, price)), None)
            if match:
                oid = str(match.get("orderId") or f"ALGO:{match['algoId']}")
            else:
                if kind == "STOP_MARKET" and stop_submitted:
                    self._halt(f"{sym} 止损已提交但挂单视图尚未确认，禁止同轮重发")
                    continue
                if kind == "STOP_MARKET":
                    if residual and isinstance(self.broker, BinanceFuturesAdapter):
                        # 余仓只补挂保护，禁止因击穿递归发起第二轮平仓。
                        self._halt(f"{sym} 缺少有效 {kind}，正在核验并补挂")
                        oid = self.broker._place_stop_loss_with_retry(
                            sym, pos.qty, target, spec, wt, pp, direction=pos.direction
                        )
                    else:
                        try:
                            res = self.broker.replace_stop_loss_atomic(
                                sym, pos.qty, "", target, spec, wt, pp, direction=pos.direction
                            )
                        except Exception:
                            self._halt(f"{sym} 缺少有效 {kind}，补挂结果未确认")
                            raise
                        if res.action == "TRAIL_ALREADY_FLAT":
                            return False
                        self._halt(f"{sym} 缺少有效 {kind}，正在核验补挂结果")
                        if res.action == "TRAIL_BREACHED_CLOSE":
                            if residual:
                                raise RuntimeError("余仓保护击穿，等待复核")
                            return self._settle_close(pos, res, spec, target, "补损击穿平仓")[0]
                        oid = res.sl_order_id if res.success else ""
                else:
                    if kind == "LIMIT":
                        self._halt(f"{sym} 缺少有效 {kind}，正在核验并补挂")
                    try:
                        oid = self.broker.place_take_profit_order(
                            sym, pos.engine, pos.qty, target, spec, wt, pp, direction=pos.direction
                        )
                    except BinanceAPIError as exc:
                        if (exc.code != -2021 or kind != "TAKE_PROFIT_MARKET" or residual
                                or any(i["symbol"] == sym for i in self.db.crypto_intents().values())):
                            raise
                        res = self.broker.close_position_protective(sym, pos.qty, spec, direction=pos.direction)
                        return self._settle_close(pos, res, spec, target, "V6止盈击穿平仓", take_profit=True)[0]
                    if kind == "TAKE_PROFIT_MARKET":
                        self._halt(f"{sym} 缺少有效止盈，已执行补挂，待核验")
                if not oid:
                    raise RuntimeError(f"{kind} 补挂未确认")
                orders[:] = self.broker.get_open_orders()
                rescued.append(sym if kind == "STOP_MARKET" else f"{sym}:TP")
                if not any(str(o.get("orderId") or f"ALGO:{o.get('algoId')}") == oid
                           and matches_protection(o, sym, side, kind, pos.qty, price) for o in orders):
                    self._halt(f"{sym} {kind} 已发出但挂单视图尚未确认")
                    continue
            if kind in ("STOP_MARKET", "TAKE_PROFIT_MARKET"):
                for old in orders:
                    old_id = str(old.get("orderId") or (f"ALGO:{old['algoId']}" if old.get("algoId") else ""))
                    if (old_id and old_id != oid and old.get("symbol") == sym and old.get("side") == side
                            and (old.get("orderType") or old.get("type")) == kind
                            and (old.get("isAlgo") or old_id.startswith("ALGO:"))
                            and str(old.get("reduceOnly")).lower() == "true"):
                        try:
                            self.broker._cancel_stop_order(sym, old_id)
                        except Exception as exc:
                            logger.warning("%s 清理旧保护单 %s 失败: %s", sym, old_id, exc)
            if getattr(pos, attr) != oid:
                setattr(pos, attr, oid)
                self.db.update_open_position(pos)
        return False

    def _recover_remaining(self, sym, spec, message, initial_sl=None, direction=None, submitted=None):
        self._halt(f"{sym} {message}")
        try:
            info = self.broker.get_exchange_positions().get(sym)
            if info:
                stop = initial_sl if direction and direction * info["qty"] > 0 else None
                pos = self._track_actual(sym, info, self.db.get_open_positions().get(sym), stop)
                stop_submitted = bool(submitted and submitted.sl_order_id and submitted.filled_qty == pos.qty
                                      and direction == pos.direction)
                self._protect(pos, self.broker.get_open_orders(), spec, [], residual=True, stop_submitted=stop_submitted)
        except Exception as exc:
            self._halt(f"{sym} 余仓保护待人工核验 {exc}")

    def _settle_close(self, pos, res, spec, ref_px, reason, *, manual=False, take_profit=False):
        sym, filled = pos.symbol, float(res.filled_qty)
        today = datetime.now(timezone.utc).date().isoformat()
        outcome = (False, 0.0, 0.0)
        try:
            paper = isinstance(self.broker, PaperBrokerAdapter)
            info = None if paper else self.broker.get_exchange_positions().get(sym)
            actual = float(info["qty"]) if info else 0.0
            known = ((paper or res.order_status in ("FILLED", "EXPIRED", "CANCELED", "EXPIRED_IN_MATCH", "REJECTED"))
                     and not any(i["symbol"] == sym for i in self.db.crypto_intents().values()))
            if known and not paper and res.success and not res.is_partial and actual == 0 and 0 <= filled < pos.qty:
                # 其他减仓单已先行成交，交由看门狗聚合真实成交核销，不虚增本单成交量。
                logger.info("%s 实仓已归零，本单成交 %s，待看门狗合并核销", sym, filled)
                return outcome
            full = known and res.success and not res.is_partial and actual == 0 and filled == pos.qty
            partial = known and 0 < filled < pos.qty and math.isclose(
                actual * pos.direction, pos.qty - filled, rel_tol=1e-10
            )
            if (full or partial) and math.isfinite(res.avg_price) and res.avg_price > 0:
                outcome = self._apply_close_fill_to_position(
                    pos, res, spec, today, ref_px, reason,
                    side_tag="CLOSE" if manual else ("TP_CLOSE" if take_profit else "SL_CLOSE"),
                    fill_category="MANUAL_EXIT" if manual else ("TP" if take_profit else "SL"),
                )
        except Exception as exc:
            self._recover_remaining(sym, spec, f"平仓结算未知 {exc}")
            return outcome
        if not outcome[0]:
            self._recover_remaining(sym, spec, res.message or "平仓未证实归零")
        return outcome

    def run_watchdog(self, fast_verify_fills: bool = False) -> Dict:
        """每 15 分钟全天候巡检：双向持仓对账、孤儿仓补损、V6止盈补挂、连续2次确认平仓（4H扫描前置遇实证成交0延迟核销）。"""
        with self._op_lock:
            self._watch_nav = None
            local_pos = self.db.get_open_positions()
            try:
                prior = self._reconcile_intents()
                pending = {v["symbol"] for v in self.db.crypto_intents().values()}
                ex_pos = self.broker.get_exchange_positions()
                ex_orders = self.broker.get_open_orders()
            except Exception as exc:
                logger.error("加密看门狗拉取交易所持仓/挂单失败，中止本次对账（严禁误判平仓）: %s", exc)
                self.notifier.send_message(
                    f"⚠️ <b>[SOP_Crypto_v7 对账中止]</b> 拉取交易所持仓/挂单异常，已跳过本轮对账以防误判：{html.escape(str(exc)[:200])}"
                )
                return {"closed": [], "rescued": [], "orphans": [], "error": str(exc)}

            orders_by_sym: Dict[str, List[Dict]] = {}
            for o in ex_orders:
                orders_by_sym.setdefault(o["symbol"], []).append(o)

            protection_errors = []
            closed_syms: List[str] = []
            rescued_syms: List[str] = []
            orphan_syms: List[str] = []
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

            # 1) 本地有仓但交易所已无仓（定期巡检保持 2-tick+60s 防抖；4H 扫描前置 fast_verify_fills=True 若查到实证平仓成交则 0 延迟立即核销）
            min_confirm_sec = float(self.settings.get("execution", {}).get("watchdog_missing_confirm_sec", 60.0))
            now_wall = time.time()
            for stale_sym in list(self._missing_pos_ticks):
                if stale_sym not in local_pos:
                    self._missing_pos_ticks.pop(stale_sym, None)
                    self._missing_pos_first_ts.pop(stale_sym, None)
            debouncing_missing_syms: set = set()
            for sym, pos in local_pos.items():
                if sym in ex_pos or sym in pending:
                    self._missing_pos_ticks.pop(sym, None)
                    self._missing_pos_first_ts.pop(sym, None)
                    continue
                d_val = 1 if getattr(pos, "direction", 1) >= 0 else -1
                since_ms = int((time.time() - 7200) * 1000)
                if getattr(pos, "created_at", ""):
                    try:
                        dt_cr = datetime.strptime(str(pos.created_at)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
                        since_ms = max(int(dt_cr.timestamp() * 1000) - 2000, int((time.time() - 7 * 86400) * 1000))
                    except Exception:
                        pass
                elif pos.entry_date:
                    try:
                        dt_ent = datetime.strptime(str(pos.entry_date)[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
                        since_ms = max(int(dt_ent.timestamp() * 1000), int((time.time() - 7 * 86400) * 1000))
                    except Exception:
                        pass
                ticks = self._missing_pos_ticks.get(sym, 0) + 1
                self._missing_pos_ticks[sym] = ticks
                first_ts = self._missing_pos_first_ts.setdefault(sym, now_wall)
                elapsed_s = now_wall - first_ts
                try:
                    real_fill = None
                    if ticks < 2 or elapsed_s < min_confirm_sec:
                        if fast_verify_fills:
                            real_fill = self._query_recent_exit_fill(sym, since_ms, d_val, pos.qty)
                        if not (real_fill and float(real_fill.get("avg_price", 0.0)) > 0):
                            debouncing_missing_syms.add(sym)
                            logger.warning(
                                "加密看门狗发现 %s 交易所无仓 (ticks=%d, elapsed=%.1fs < %.0fs)，等待下轮确认",
                                sym, ticks, elapsed_s, min_confirm_sec,
                            )
                            continue
                    self.broker.cancel_all_orders(sym)
                    if real_fill is None:
                        real_fill = self._query_recent_exit_fill(sym, since_ms, d_val, pos.qty)
                    is_estimated = False
                    if real_fill and float(real_fill.get("avg_price", 0.0)) > 0:
                        exit_px = float(real_fill["avg_price"])
                        fee_est = float(real_fill.get("fee_usdt", 0.0)) or ((pos.entry_price + exit_px) * pos.qty * 0.0005)
                    else:
                        is_estimated = True
                        try:
                            exit_px = self.broker.get_last_price(sym)
                        except Exception:
                            exit_px = pos.cur_sl
                        fee_est = (pos.entry_price + exit_px) * pos.qty * 0.0005

                    is_tp = bool(
                        pos.tp_price
                        and pos.tp_price > 0
                        and abs(exit_px - pos.tp_price) < abs(exit_px - pos.cur_sl)
                    )
                    exp_px = float(pos.tp_price) if is_tp else pos.cur_sl
                    est_tag = " [估算]" if is_estimated else ""
                    reason = ("24H原生止盈触发" if is_tp else "24H原生止损触发") + est_tag
                    side_tag = "TP_CLOSE" if is_tp else "SL_CLOSE"
                    cat_tag = "TP" if is_tp else "SL"
                    applied, _ = self.db.apply_close_position_atomic(
                        pos=pos,
                        exit_date=today_str,
                        exit_price=exit_px,
                        filled_qty=pos.qty,
                        fee_usdt=fee_est,
                        funding_usdt=0.0,
                        exit_reason=reason,
                        is_fully_closed=True,
                        record_fill=True,
                        fill_side=side_tag,
                        expected_price=exp_px,
                        fill_fee_usdt=fee_est * 0.5,
                        idempotency_key=f"CR_WD:{sym}:{pos.entry_date}:{getattr(pos, 'created_at', '') or today_str}",
                        fill_category=cat_tag,
                    )
                    if not applied:
                        raise RuntimeError("平仓核销未写入")
                except Exception as exc:
                    protection_errors.append(sym)
                    logger.warning("%s 归零撤单或核销失败: %s", sym, exc)
                    self.notifier.send_message(f"⚠️ {sym} 归零清理待重试 {html.escape(str(exc))}")
                    continue
                self._missing_pos_ticks.pop(sym, None)
                self._missing_pos_first_ts.pop(sym, None)
                closed_syms.append(sym)
                dir_lbl = "做多" if d_val >= 0 else "做空"
                net_pct = (d_val * (exit_px - pos.entry_price) / pos.entry_price * 100.0) if pos.entry_price > 0 else 0.0
                self.notifier.send_message(
                    f"🔔 <b>[SOP_Crypto_v7 {reason}] {sym}({pos.cn_name}) · {pos.engine} {dir_lbl}</b>\n"
                    f"入场 {pos.entry_price:.4f} → 落点 {exit_px:.4f} ({net_pct:+.2f}%)\n已清理残余对手挂单并释放槽位。"
                )
                if (not is_tp) and (not is_estimated):
                    self._check_and_alert_sl_slippage()

            # 按带方向实仓接管后统一核验，孤儿仓与既有仓共用一次补单流程。
            qty_div_syms = []
            for sym, info in ex_pos.items():
                pos = local_pos.get(sym)
                try:
                    if not pos:
                        orphan_syms.append(sym)
                        self._halt(f"{sym} 发现交易所孤儿仓，按实仓接管")
                    elif pos.direction * pos.qty != info["qty"]:
                        qty_div_syms.append(sym)
                        msg = f"{sym} 持仓方向或数量不一致，本地 {pos.direction * pos.qty} 实仓 {info['qty']}"
                        if pos.direction * info["qty"] < 0:
                            self._halt(msg)
                        else:
                            self.db.set_state("crypto_protection_blocked", "1")
                            self.notifier.send_message(f"🚨 已冻结新开仓 {msg}")
                    item = prior.get(sym, {})
                    side = "BUY" if info["qty"] > 0 else "SELL"
                    initial_sl = item.get("initial_sl") if item.get("side") == side else None
                    pos = self._track_actual(sym, info, pos, initial_sl)
                    spec = self.broker.get_contract_specs([sym])[sym]
                    if self._protect(pos, orders_by_sym.get(sym, []), spec, rescued_syms, residual=sym in pending):
                        closed_syms.append(sym)
                except Exception as exc:
                    protection_errors.append(sym)
                    self.db.set_state("crypto_protection_blocked", "1")
                    self.notifier.send_message(f"🚨 {sym} 保护核验失败，已冻结新开仓 {html.escape(str(exc))}")

            if not protection_errors and not qty_div_syms:
                self.db.set_state("crypto_protection_blocked", "0")

            if hasattr(self.db, "expire_stale_pending_signals"):
                timeout_min = int((self.settings.get("execution") or {}).get("semi_auto_timeout_minutes", 30))
                self.db.expire_stale_pending_signals(timeout_min)

            # 4.6 live 模式持仓对账一致性防呆：连续 3 次发现不一致自动 /pause 新开仓并保留止损守护
            # 刚触发原生止损/止盈且处于正常防抖等待窗口的过渡标的，不计入连续对账异常。
            unresolved_missing_syms = set(self._missing_pos_ticks) - debouncing_missing_syms
            mismatch_syms = sorted(
                set(orphan_syms) | unresolved_missing_syms | set(qty_div_syms) | set(protection_errors) | pending
            )
            if self.mode == "live":
                if mismatch_syms:
                    self._recon_mismatch_streak += 1
                    self.db.set_state("recon_mismatch_streak", str(self._recon_mismatch_streak))
                    logger.warning(
                        "加密 live 对账不一致 (连续 %d/3 次): %s",
                        self._recon_mismatch_streak, ",".join(mismatch_syms),
                    )
                    if self._recon_mismatch_streak >= 3 and not self.db.is_paused():
                        self.db.set_paused(True)
                        self.notifier.send_message(
                            f"🚨 <b>[SOP_Crypto_v7 连续3次持仓对账不一致，已自动 /pause]</b>\n"
                            f"异常标的: <code>{', '.join(mismatch_syms)}</code>\n"
                            f"已自动暂停新开仓（已有持仓原生止损照常保护），请人工核对后发送 /resume 恢复。"
                        )
                elif self._recon_mismatch_streak > 0:
                    self._recon_mismatch_streak = 0
                    self.db.set_state("recon_mismatch_streak", "0")

            nav_st = self._record_equity_snapshot()
            if nav_st is None:
                self.db.set_state("nav_snapshot_degraded", "1")
                self.notifier.send_message("🚨 加密净值快照失败，本轮停止增险")
                return {"closed": closed_syms, "rescued": rescued_syms, "orphans": orphan_syms,
                        "snapshot_error": "账户快照不可用"}
            self._watch_nav = nav_st
            self._check_probation_relatch(nav_st, dry_run=False)
            if self._trusted_nav(nav_st) and nav_st.tripped and self.db.get_state("breaker_latched", "0") != "1":
                self.db.set_states_atomic({
                    "paused": "1", "breaker_latched": "1",
                    "breaker_latched_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                })
                rem_pos = self.db.get_open_positions()
                rem_hint = f"\n⚠️ 当前仍存 {len(rem_pos)} 个永续持仓（发送 /flatten 可一键市价全平）" if rem_pos else ""
                self.notifier.send_message(
                    f"🛑 <b>[SOP_Crypto_v7 回撤熔断已锁存]</b>\n"
                    f"策略回撤 {nav_st.dd_pct*100:.2f}% 已触及 {self._max_dd_breaker_pct()*100:.0f}% 熔断线，已永久锁存暂停新开仓。{rem_hint}\n"
                    f"需人工 /resume 二次确认解除（重启后自动进入 50% 风险试运行期）。"
                )
            return {
                "closed": closed_syms,
                "rescued": rescued_syms,
                "orphans": orphan_syms,
                "dd_pct": round(nav_st.dd_pct * 100.0, 2),
                "tripped": nav_st.tripped,
                "mismatches": mismatch_syms,
                "protection_errors": protection_errors,
            }

    def _submit_entry(self, nav, plan, spec, direction, reserved=0.0):
        cfg = self.settings.get("execution", {})
        capital = self.settings.get("capital", {})
        leverage = int(capital.get("account_leverage", 5))
        slip = float(cfg.get("entry_slippage_pct", 0.0015))
        retry = float(cfg.get("entry_retry_slippage_pct", 0.0025))
        required = reserved + plan.target_notional * (1 + max(slip, retry)) / leverage
        sym = plan.symbol
        block = self._risk_block(nav, required)
        if block or sym in self.db.get_open_positions():
            raise RuntimeError(block or "该标的已持仓")
        self.broker.ensure_account_settings(sym, leverage, str(capital.get("margin_type", "CROSSED")))
        block = self._risk_block(nav, required)
        if block:
            raise RuntimeError(block)
        try:
            res = self.broker.open_position_with_protection(
                symbol=sym, engine=plan.engine, qty=plan.qty, initial_sl=plan.initial_sl, spec=spec,
                entry_slippage_pct=slip, retry_slippage_pct=retry,
                pull_tp_r=float(self.strategy_cfg.get("v6_tp_r", 1.15)),
                sl_working_type=str(cfg.get("sl_working_type", "CONTRACT_PRICE")),
                sl_price_protect=bool(cfg.get("sl_price_protect", True)), direction=direction,
            )
        except Exception as exc:
            self._recover_remaining(sym, spec, f"开仓结果未知 {exc}", plan.initial_sl, direction)
            raise
        if (res.order_status in ("NEW", "PARTIALLY_FILLED", "UNKNOWN")
                or "UNKNOWN" in res.action or "NAKED" in res.action or res.emergency_flattened
                or (not res.success and res.filled_qty > 0)
                or (res.success and (not res.sl_order_id or not 0 < res.filled_qty <= plan.qty
                                     or not math.isfinite(res.avg_price) or res.avg_price <= 0))):
            self._recover_remaining(sym, spec, res.message or res.action, plan.initial_sl, direction, submitted=res)
            res.success = False
        elif res.success and plan.engine == "V6" and not res.tp_order_id and self.mode != "paper":
            self._halt(f"{sym} V6 止盈未确认，等待巡检补挂")
        return res

    def run_4h_cycle(self, dry_run: bool = False) -> Dict:
        """每根 UTC 4H 收盘主流程：对账 → 拉 6 币已收盘 4H → DC 原子移损 → 检查熔断 → 双向开仓执行。"""
        with self._op_lock:
            return self._run_4h_cycle_locked(dry_run=dry_run)

    def _run_4h_cycle_locked(self, dry_run: bool = False) -> Dict:
        if dry_run:
            nav_st = self._sync_nav_status(notify_flows=False)
            halted_reason = self._risk_block(nav_st)
        else:
            nav_st, halted_reason = self._preflight()

        bars_by_sym = self.fetch_closed_4h_bars(limit=1500)
        active_pos = self.db.get_open_positions()
        last_sig_map = self._load_last_sig_map()
        ev = self.strategy.evaluate_4h_close(
            bars_by_sym, self.cn_names, active_pos, last_sig_map, benchmark_symbol=self.benchmark_symbol
        )

        # 同 4H 柱防重校验
        bar_key = str(ev.bar_open_ms)
        if (not dry_run) and self.db.get_state("crypto_last_4h_bar_ms", "") == bar_key:
            logger.info("4H 柱 %s (%s) 已处理过，跳过重复运行", bar_key, ev.bar_time_utc)
            return {"bar_time_utc": ev.bar_time_utc, "skipped_duplicate": True}

        if not dry_run:
            if not math.isnan(ev.btc_daily_atr_pct):
                self.db.set_state("crypto_last_btc_1d_atrp", f"{ev.btc_daily_atr_pct:.8f}")
            if ev.btc_daily_date:
                self.db.set_state("crypto_last_btc_1d_date", ev.btc_daily_date)

        exe_cfg = self.settings.get("execution", {})
        cap_cfg = self.settings.get("capital", {})
        liq_cfg = self.settings.get("liquidity", {})
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        # 1) 执行 DC 引擎双向追踪止损原子移损
        moved_trails: List[Dict] = []
        if ev.trailing_updates and not dry_run:
            specs_t = self.broker.get_contract_specs([t.symbol for t in ev.trailing_updates])
            for t in ev.trailing_updates:
                pos = active_pos.get(t.symbol)
                spec = specs_t.get(t.symbol)
                if not pos or not spec:
                    continue
                d = 1 if getattr(pos, "direction", 1) >= 0 else -1
                try:
                    res = self.broker.replace_stop_loss_atomic(
                        t.symbol,
                        pos.qty,
                        pos.sl_order_id,
                        t.new_sl,
                        spec,
                        str(exe_cfg.get("sl_working_type", "CONTRACT_PRICE")),
                        bool(exe_cfg.get("sl_price_protect", True)),
                        direction=d,
                    )
                except Exception as exc:
                    if (d == 1 and t.new_peak_fav > pos.peak_fav) or (d == -1 and t.new_peak_fav < pos.peak_fav):
                        pos.peak_fav = t.new_peak_fav
                        self.db.update_open_position(pos)
                    self.db.set_paused(True)
                    logger.error("4H 追踪移损单标异常(%s)，继续处理其余标的: %s", t.symbol, exc)
                    self.notifier.send_message(
                        f"⚠️ <b>[SOP_Crypto_v7 移损异常] {t.symbol}</b>\n目标 SL={t.new_sl:.4f} 失败: {html.escape(str(exc)[:200])}"
                    )
                    continue
                if res.action == "TRAIL_ALREADY_FLAT":
                    continue
                if res.action == "TRAIL_BREACHED_CLOSE":
                    closed, filled, _ = self._settle_close(pos, res, spec, t.new_sl, "4H追踪止损击穿平仓")
                    if filled:
                        self._check_and_alert_sl_slippage()
                    if not closed:
                        halted_reason = "击穿平仓待核验"
                elif res.success and res.sl_order_id:
                    pos.cur_sl = t.new_sl
                    pos.peak_fav = t.new_peak_fav
                    pos.sl_order_id = res.sl_order_id
                    self.db.update_open_position(pos)
                else:
                    self._halt(f"{t.symbol} 移损未确认")
                moved_trails.append({"symbol": t.symbol, "old_sl": t.old_sl, "new_sl": t.new_sl, "msg": res.message})

        # P1-2: 无条件持久化 DC40 有利极值 peak_fav（即使尚未推动 cur_sl）
        if not dry_run:
            active_pos = self.db.get_open_positions()
            for pk_sym, new_pk in getattr(ev, "peak_updates", {}).items():
                pos = active_pos.get(pk_sym)
                if not pos:
                    continue
                d_pk = 1 if getattr(pos, "direction", 1) >= 0 else -1
                if (d_pk == 1 and new_pk > pos.peak_fav) or (d_pk == -1 and new_pk < pos.peak_fav):
                    pos.peak_fav = new_pk
                    self.db.update_open_position(pos)

        # 2) 检查暂停与基于基金净值（NAV）的动态回撤熔断（40%，免疫提现误熔断）
        halted_reason = halted_reason or self._risk_block(nav_st)
        acc = nav_st.snapshot if nav_st else None
        nav_label = f"{acc.total_margin_balance:.2f}U | 回撤: {nav_st.dd_pct*100:.2f}%" if acc else "待核验"

        opened: List[Dict] = []
        skipped: List[Dict] = []
        if ev.new_candidates and halted_reason:
            for c in ev.new_candidates:
                skipped.append({"symbol": c.symbol, "reason": halted_reason})
            if not dry_run:
                self.notifier.send_message(f"🛑 <b>[SOP_Crypto_v7 暂停新开仓]</b> {halted_reason}，已有持仓照常受原生止损保护。")
        elif ev.new_candidates:
            specs = self.broker.get_contract_specs([c.symbol for c in ev.new_candidates])
            vols_24h = self.broker.get_24h_quote_volumes()
            cur_notional = acc.total_notional
            v6_tp_r = float(self.strategy_cfg.get("v6_tp_r", 1.15))
            risk_mult, _, throttle_lbl = self._resolve_risk_throttle(nav_st, read_only=dry_run)
            rem_slots = max(0, self.strategy.max_slots - len(self.db.get_open_positions()))
            semi_pushed = 0

            for cand in ev.new_candidates:
                if self._risk_block(nav_st):
                    skipped.append({"symbol": cand.symbol, "reason": "同批已停止增险"})
                    break
                if (self.mode == "semi_auto" and semi_pushed >= rem_slots) or (
                    self.mode != "semi_auto" and len(opened) >= rem_slots
                ):
                    break
                try:
                    cand_eff_risk, risk_meta = self._resolve_candidate_entry_risk(
                        risk_mult, cand.direction, ev.btc_daily_atr_pct
                    )
                    if hasattr(self.db, "expire_stale_pending_signals"):
                        timeout_min = int((self.settings.get("execution") or {}).get("semi_auto_timeout_minutes", 30))
                        self.db.expire_stale_pending_signals(timeout_min)
                    if self.mode == "semi_auto":
                        if not dry_run:
                            self.db.save_pending_signals([cand], today_str, approval_status="PENDING_APPROVAL")
                            rows = self.db.get_pending_signals(today_str)
                            for p in rows:
                                if (
                                    p["symbol"] == cand.symbol
                                    and str(p.get("signal_date", "")) == str(cand.signal_date)
                                    and p.get("approval_status") == "PENDING_APPROVAL"
                                ):
                                    d_lbl = "做多" if cand.direction == 1 else "做空"
                                    detail = (
                                        f"方向: {d_lbl} | 信号收盘 {cand.signal_close:.4f} | 初始止损 {cand.initial_sl:.4f}\n"
                                        f"ATR%={cand.atr_pct:.2f}% | RS超额={cand.rs63*100:+.1f}% | 风险={cand_eff_risk*100:.2f}%({risk_meta['tag']}) | {cand.reason}"
                                    )
                                    self.notifier.send_semi_auto_approval(
                                        int(p["id"]), cand.symbol, cand.cn_name, cand.engine, detail
                                    )
                        semi_pushed += 1
                        skipped.append({"symbol": cand.symbol, "reason": "已推送半自动审批按钮"})
                        continue

                    spec = specs.get(cand.symbol)
                    if not spec or spec.status != "TRADING":
                        skipped.append({"symbol": cand.symbol, "reason": "币安永续未上线或暂停"})
                        continue
                    v24 = vols_24h.get(cand.symbol, 0.0)
                    if v24 < float(liq_cfg.get("min_24h_vol_usdt", 20000000.0)):
                        skipped.append({"symbol": cand.symbol, "reason": f"24H成交额不足({v24/1e6:.1f}M)"})
                        continue
                    bid1, ask1 = self.broker.get_book_ticker(cand.symbol)
                    spread = (ask1 - bid1) / ask1 if ask1 > 0 else 1.0
                    if spread > float(liq_cfg.get("max_spread_pct", 0.0020)):
                        skipped.append({"symbol": cand.symbol, "reason": f"盘口价差过大({spread*100:.3f}%)"})
                        continue

                    entry_est = ask1 if cand.direction == 1 else bid1
                    plan = compute_crypto_order_plan(
                        real_equity=acc.total_margin_balance,
                        capital_cap_usdt=float(cap_cfg.get("capital_cap_usdt", 0.0)),
                        symbol=cand.symbol,
                        engine=cand.engine,
                        direction=cand.direction,
                        entry_est=entry_est,
                        initial_sl=cand.initial_sl,
                        atr14=cand.atr14,
                        current_total_notional=cur_notional,
                        spec=spec,
                        risk_per_trade=cand_eff_risk,
                        max_single_notional_pct=float(cap_cfg.get("max_single_notional_pct", 0.714)),
                        max_total_leverage=float(cap_cfg.get("max_total_leverage", 3.0)),
                        min_risk_ratio=float(cap_cfg.get("min_risk_ratio", 0.50)),
                        max_risk_ratio=float(cap_cfg.get("max_risk_ratio", 1.35)),
                        min_sd_atr=float(self.strategy_cfg.get("min_sd_atr", 0.5)),
                        max_sd_atr=float(self.strategy_cfg.get("max_sd_atr", 5.0)),
                    )
                    if not plan.accepted:
                        skipped.append({"symbol": cand.symbol, "reason": plan.reject_reason})
                        continue

                    if dry_run:
                        opened.append({**plan.__dict__, "target_risk_pct": round(cand_eff_risk * 100.0, 4), "risk_tag": risk_meta["tag"]})
                        cur_notional += plan.target_notional
                        continue

                    reserved = (cur_notional - acc.total_notional) / int(cap_cfg.get("account_leverage", 5))
                    res = self._submit_entry(nav_st, plan, spec, cand.direction, reserved)
                    self.db.log_audit("CRYPTO_OPEN", cand.symbol, {**plan.__dict__, "risk_meta": risk_meta}, res.__dict__)
                    if res.success:
                        sd_real = abs(res.avg_price - plan.initial_sl)
                        tp_px = (
                            (res.avg_price + cand.direction * v6_tp_r * sd_real)
                            if cand.engine == "V6"
                            else None
                        )
                        self.db.open_new_position(
                            PositionRecord(
                                symbol=cand.symbol,
                                cn_name=cand.cn_name,
                                engine=cand.engine,
                                qty=res.filled_qty,
                                entry_price=res.avg_price,
                                initial_sl=plan.initial_sl,
                                cur_sl=plan.initial_sl,
                                tp_price=tp_px,
                                peak_fav=res.avg_price,
                                sl_order_id=res.sl_order_id,
                                tp_order_id=res.tp_order_id,
                                entry_date=today_str,
                                hold_days=0,
                                direction=cand.direction,
                            )
                        )
                        self.db.record_execution_fill(
                            today_str, cand.symbol, cand.engine, "OPEN", entry_est, res.avg_price,
                            res.filled_qty, res.avg_price * res.filled_qty * 0.0005, f"4H开仓({self.mode})",
                            direction=cand.direction, category="ENTRY",
                        )
                        cur_notional += res.filled_qty * res.avg_price
                        opened.append({
                            "symbol": cand.symbol, "engine": cand.engine, "direction": cand.direction,
                            "qty": res.filled_qty, "avg_price": res.avg_price, "sl": plan.initial_sl, "tp": tp_px,
                            "target_risk_pct": round(cand_eff_risk * 100.0, 4), "risk_tag": risk_meta["tag"],
                        })
                        self._check_and_alert_entry_slippage()
                    else:
                        skipped.append({"symbol": cand.symbol, "reason": res.message})
                        if self.db.is_paused() or self.db.crypto_intents():
                            break
                except Exception as exc:
                    logger.error("4H 候选开仓异常(%s)，中止同批增险: %s", cand.symbol, exc)
                    skipped.append({"symbol": cand.symbol, "reason": f"执行异常: {exc}"})
                    break

        if not dry_run:
            # C-6: 槽位截断与被拒信号均同步写入 4 根冷却，与回测 1:1 对齐
            raw_sig_syms = getattr(ev, "raw_signal_symbols", None) or [c.symbol for c in ev.new_candidates]
            for c_sym in raw_sig_syms:
                last_sig_map[c_sym] = ev.bar_open_ms
            self._save_last_sig_map(last_sig_map)
            self.db.set_state("crypto_last_4h_bar_ms", bar_key)
            self.db.set_state("last_post_close_date", ev.bar_time_utc)

            # 推送规则：有开仓 / 移损 / 跳过 或 每日 00:00 UTC 报平安时推送
            hb_hour = int((self.settings.get("monitoring") or {}).get("daily_heartbeat_utc_hour", 0))
            bar_hour = datetime.fromtimestamp(ev.bar_open_ms / 1000.0, tz=timezone.utc).hour
            is_daily_hb = ((bar_hour + 4) % 24) == hb_hour
            if opened or moved_trails or skipped or is_daily_hb:
                pos_now = self.db.get_open_positions()
                lines = [
                    f"🪙 <b>[SOP_Crypto_v7 4H扫描] {ev.bar_time_utc} ({self.mode})</b>",
                    f"持仓: {len(pos_now)}/{self.strategy.max_slots} 槽 | 净值: {nav_label} | 周末拦截: {'是' if ev.is_weekend_blocked else '否'}",
                ]
                for mt in moved_trails:
                    lines.append(f"  • 📐 [移损] {mt['symbol']} {mt['old_sl']:.4f} → {mt['new_sl']:.4f}")
                for op in opened:
                    d_lbl = "做多" if op["direction"] == 1 else "做空"
                    tp_s = f" 盈={op['tp']:.4f}" if op.get("tp") else " (3.5ATR追踪)"
                    r_s = f" [风险{op['target_risk_pct']:.2f}%·{op['risk_tag']}]" if op.get("risk_tag") else ""
                    lines.append(f"  • ✅ [{op['engine']} {d_lbl}] {op['symbol']} 量={op['qty']} 价={op['avg_price']:.4f} 损={op['sl']:.4f}{tp_s}{r_s}")
                for sk in skipped:
                    lines.append(f"  • ⏭️ [跳过] {sk['symbol']}: {html.escape(str(sk['reason']))}")
                self.notifier.send_message("\n".join(lines))

        return {
            "bar_time_utc": ev.bar_time_utc,
            "weekend_blocked": ev.is_weekend_blocked,
            "trailing_updates": moved_trails,
            "opened": opened,
            "skipped": skipped,
        }

    @staticmethod
    def _reducing_order(order):
        return any(order.get(k) is True or order.get(k) == "true" for k in ("reduceOnly", "closePosition"))

    def _flatten_view(self):
        positions = self.broker.get_exchange_positions()
        orders = self.broker.get_open_orders()
        if not isinstance(positions, dict) or not isinstance(orders, list):
            raise ValueError("交易所仓位或挂单未知")
        intents = {v["symbol"] for v in self.db.crypto_intents().values()}
        symbols = set(positions) | set(self.db.get_open_positions()) | intents | {o["symbol"] for o in orders}
        return positions, orders, intents, symbols

    def flatten_all_positions(self, reason: str = "Telegram加密人工紧急全平") -> Dict:
        self.db.set_paused(True)
        with self._op_lock:
            closed, failed = [], []
            try:
                initial_positions, orders, _, symbols = self._flatten_view()
            except Exception as exc:
                self._halt(f"全平范围未知 {exc}")
                return {"closed": [], "failed": [{"symbol": "*", "reason": str(exc)}], "paused": True}
            slip = float(self.settings.get("execution", {}).get("exit_slippage_pct", 0.0015))
            for sym in sorted(symbols):
                spec = None
                try:
                    # 先撤可能增仓的委托，保留只减仓保护直至净仓为零。
                    if not isinstance(self.broker, PaperBrokerAdapter):
                        for order in orders:
                            if order["symbol"] != sym or self._reducing_order(order):
                                continue
                            if order.get("reduceOnly") is not False and order.get("reduceOnly") != "false":
                                raise RuntimeError("挂单只减仓属性未知，保留待查")
                            self.broker.cancel_verified(order)
                    self._reconcile_intents()
                    positions, current, pending, _ = self._flatten_view()
                    pos = self.db.get_open_positions().get(sym)
                    info = positions.get(sym)
                    if info:
                        spec = self.broker.get_contract_specs([sym])[sym]
                    busy = not isinstance(self.broker, PaperBrokerAdapter) and any(
                        o["symbol"] == sym and not self._reducing_order(o) for o in current
                    )
                    if sym in pending or busy:
                        raise RuntimeError("仍有在途或未确认委托")
                    if not info:
                        if any(o["symbol"] == sym for o in current):
                            self.broker.cancel_all_orders(sym)
                        if pos:
                            raise RuntimeError("本地持仓待核销，未重复下单")
                        continue
                    pos = self._track_actual(sym, info, pos)
                    qty = pos.qty
                    try:
                        bid, ask = self.broker.get_book_ticker(sym)
                        ref = bid if pos.direction == 1 else ask
                    except Exception:
                        ref = 0.0
                    res = self.broker.close_position_protective(sym, qty, spec, slip, direction=pos.direction)
                    self.db.log_audit("CRYPTO_FLATTEN", sym, {"qty": qty, "reason": reason}, res.__dict__)
                    full, filled, net_r = self._settle_close(pos, res, spec, ref or res.avg_price, reason, manual=True)
                    if not full:
                        failed.append({"symbol": sym, "reason": res.message or "部分成交或归零待查"})
                        continue
                    if any(o["symbol"] == sym for o in self.broker.get_open_orders()):
                        self.broker.cancel_all_orders(sym)
                    closed.append({"symbol": sym, "qty": filled, "exit_price": res.avg_price,
                                   "net_r": round(net_r, 2),
                                   "net_pct": round(pos.direction * (res.avg_price / pos.entry_price - 1) * 100, 2)})
                except Exception as exc:
                    failed.append({"symbol": sym, "reason": str(exc)})
                    if spec is None and sym in initial_positions:
                        try:
                            spec = self.broker.get_contract_specs([sym])[sym]
                        except Exception as lookup_error:
                            self._halt(f"{sym} 无法获取合约规格 {lookup_error}")
                    if spec is not None:
                        self._recover_remaining(sym, spec, str(exc))
            try:
                positions, _, _, remaining = self._flatten_view()
                closed = [item for item in closed if item["symbol"] not in remaining]
                for sym in sorted(remaining - {item["symbol"] for item in failed}):
                    failed.append({"symbol": sym, "reason": "复核仍有仓位、挂单或待查意图"})
                    if sym in positions:
                        self._recover_remaining(sym, self.broker.get_contract_specs([sym])[sym], "复核发现余仓")
            except Exception as exc:
                failed.extend({"symbol": item["symbol"], "reason": "最终归零未知"} for item in closed)
                closed.clear()
                failed.append({"symbol": "*", "reason": str(exc)})
            self._record_equity_snapshot()
            lines = [f"🚨 [SOP_Crypto_v7 全平复核] 已平 {len(closed)} / 待处理 {len(failed)} | 已暂停"]
            for item in closed:
                lines.append(f"✅ {item['symbol']} 量={item['qty']} 价={item['exit_price']:.4f}")
            for item in failed:
                lines.append(f"❌ {item['symbol']} {html.escape(str(item['reason']))}")
            self.notifier.send_message("\n".join(lines))
            return {"closed": closed, "failed": failed, "paused": True}

    def format_monthly_report(self, year_month: Optional[str] = None) -> str:
        ym = year_month or datetime.now(timezone.utc).strftime("%Y-%m")
        m = self.db.get_monthly_attribution(ym)
        sl_st = self.db.get_recent_sl_slippage_stats(30)
        ent_st = self.db.get_recent_category_slippage_stats(["ENTRY"], limit=30)
        cap_lines = format_monthly_capital_section(m)
        real_fund = float(m.get("real_funding_income_usdt", 0.0))
        fund_cnt = int(m.get("funding_record_count", 0))
        fund_txt = f"{real_fund:+.2f}U (官方 {fund_cnt} 笔)" if fund_cnt > 0 else f"-{m['funding_usdt']:.2f}U"
        lines = [
            f"📅 <b>[SOP_Crypto_v7 月度实盘归因] {m['year_month']}</b>",
            *cap_lines,
            f"平仓统计: {m['sat_trade_count']} 笔 | 胜率 {m['sat_win_rate_pct']:.1f}% | 净盈亏 <b>{m['sat_net_pnl_usdt']:+.2f}U</b>",
            f"盈亏与费用: 毛利 {m['gross_pnl_usdt']:+.2f}U | 手续费 -{m['fee_usdt']:.2f}U | 永续资金费 {fund_txt} | 平仓净额 <b>{m['net_pnl_usdt']:+.2f} USDT</b>",
            f"止损滑点监控: 近 {sl_st['count']} 笔止损均滑点 {sl_st['avg_bps']:+.1f} bps (P50 {sl_st['p50_bps']:+.1f} / P90 {sl_st['p90_bps']:+.1f} / 最差 {sl_st['max_bps']:+.1f} bps)",
            f"开仓滑点监控: 近 {ent_st['count']} 笔开仓均滑点 {ent_st['avg_bps']:+.1f} bps (P50 {ent_st['p50_bps']:+.1f} / P90 {ent_st['p90_bps']:+.1f} / 最差 {ent_st['max_bps']:+.1f} bps)",
        ]
        return "\n".join(lines)

    def _execute_approved_crypto_signal(self, sig_row: Dict) -> str:
        """半自动模式点击 APPROVE 后立即按最新盘口校验并执行加密开仓。"""
        with self._op_lock:
            sym = str(sig_row["symbol"]).upper()
            eng = str(sig_row["engine"])
            sig_id = int(sig_row["id"])
            direction = int(sig_row.get("direction", 1) or 1)
            initial_sl = float(sig_row["initial_sl"])
            atr14 = float(sig_row["atr14"])
            cn_name = str(sig_row.get("cn_name") or self.cn_names.get(sym, sym))

            # 超时校验（默认 30 分钟）
            timeout_min = int(self.settings.get("execution", {}).get("semi_auto_timeout_minutes", 30))
            created_raw = str(sig_row.get("created_at", ""))
            if created_raw:
                try:
                    dt_c = datetime.strptime(created_raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                    if (datetime.now(tz=timezone.utc) - dt_c).total_seconds() > timeout_min * 60:
                        self.db.update_pending_signal_status(sig_id, "SKIPPED", f"审批超时({timeout_min}m)")
                        return f"⚠️ 信号 #{sig_id} {sym} 已超过 {timeout_min} 分钟审批时效，自动跳过"
                except Exception:
                    pass

            nav_st, blocked = self._preflight()
            if blocked:
                self.db.update_pending_signal_status(sig_id, "SKIPPED", blocked)
                return f"🛑 {sym} 拒绝执行 {blocked}"

            open_pos = self.db.get_open_positions()
            if sym in open_pos or len(open_pos) >= self.strategy.max_slots:
                self.db.update_pending_signal_status(sig_id, "SKIPPED", "已有持仓或槽位已满")
                return f"⏭️ {sym} 已有持仓或槽位已满，跳过"

            specs = self.broker.get_contract_specs([sym])
            spec = specs.get(sym)
            if not spec or spec.status != "TRADING":
                self.db.update_pending_signal_status(sig_id, "SKIPPED", "合约未上线或暂停")
                return f"❌ {sym} 合约不可交易"

            bid1, ask1 = self.broker.get_book_ticker(sym)
            liq_cfg = self.settings.get("liquidity", {})
            spread = (ask1 - bid1) / ask1 if ask1 > 0 else 1.0
            if spread > float(liq_cfg.get("max_spread_pct", 0.0020)):
                self.db.update_pending_signal_status(sig_id, "SKIPPED", f"盘口价差过大({spread*100:.3f}%)")
                return f"⏭️ {sym} 盘口价差过大({spread*100:.3f}%)，已跳过"

            acc = nav_st.snapshot
            risk_mult, _, _ = self._resolve_risk_throttle(nav_st)
            cand_eff_risk, risk_meta = self._resolve_candidate_entry_risk(risk_mult, direction)
            cap_cfg = self.settings.get("capital", {})
            entry_est = ask1 if direction == 1 else bid1
            plan = compute_crypto_order_plan(
                real_equity=acc.total_margin_balance,
                capital_cap_usdt=float(cap_cfg.get("capital_cap_usdt", 0.0)),
                symbol=sym, engine=eng, direction=direction, entry_est=entry_est,
                initial_sl=initial_sl, atr14=atr14, current_total_notional=acc.total_notional,
                spec=spec,
                risk_per_trade=cand_eff_risk,
                max_single_notional_pct=float(cap_cfg.get("max_single_notional_pct", 0.714)),
                max_total_leverage=float(cap_cfg.get("max_total_leverage", 3.0)),
                min_risk_ratio=float(cap_cfg.get("min_risk_ratio", 0.50)),
                max_risk_ratio=float(cap_cfg.get("max_risk_ratio", 1.35)),
                min_sd_atr=float(self.strategy_cfg.get("min_sd_atr", 0.5)),
                max_sd_atr=float(self.strategy_cfg.get("max_sd_atr", 5.0)),
            )
            if not plan.accepted:
                self.db.update_pending_signal_status(sig_id, "SKIPPED", plan.reject_reason)
                return f"⏭️ {sym} 算仓拒绝: {plan.reject_reason}"

            v6_tp_r = float(self.strategy_cfg.get("v6_tp_r", 1.15))
            try:
                res = self._submit_entry(nav_st, plan, spec, direction)
            except Exception as exc:
                self.db.update_pending_signal_status(sig_id, "FAILED", str(exc))
                return f"❌ {sym} 执行中止 {exc}"
            self.db.log_audit("CRYPTO_SEMI_AUTO_OPEN", sym, {**plan.__dict__, "risk_meta": risk_meta}, res.__dict__)
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if res.success:
                sd_real = abs(res.avg_price - plan.initial_sl)
                tp_px = (res.avg_price + direction * v6_tp_r * sd_real) if eng == "V6" else None
                self.db.open_new_position(
                    PositionRecord(
                        symbol=sym, cn_name=cn_name, engine=eng, qty=res.filled_qty,
                        entry_price=res.avg_price, initial_sl=plan.initial_sl, cur_sl=plan.initial_sl,
                        tp_price=tp_px, peak_fav=res.avg_price, sl_order_id=res.sl_order_id,
                        tp_order_id=res.tp_order_id, entry_date=today_str, hold_days=0, direction=direction,
                    )
                )
                self.db.record_execution_fill(
                    today_str, sym, eng, "OPEN", entry_est, res.avg_price, res.filled_qty,
                    res.avg_price * res.filled_qty * 0.0005, f"半自动审批开仓({self.mode})",
                    direction=direction, category="ENTRY",
                )
                self._check_and_alert_entry_slippage()
                self.db.update_pending_signal_status(sig_id, "EXECUTED", f"成交@{res.avg_price:.4f}")
                return (
                    f"✅ 已执行 [{eng} {'做多' if direction == 1 else '做空'}] {sym} 量={res.filled_qty} "
                    f"均价={res.avg_price:.4f} 损={plan.initial_sl:.4f} [风险{cand_eff_risk*100:.2f}%·{risk_meta['tag']}]"
                )
            self.db.update_pending_signal_status(sig_id, "FAILED", res.message)
            return f"❌ {sym} 下单失败: {res.message}"

    def run_monthly_report(self, year_month: Optional[str] = None, force: bool = False) -> Dict:
        """P3-1: 每月 1 日幂等推送上月加密归因战报（通过 last_monthly_report_ym 防重启重复推送）。"""
        if year_month is None:
            dt = datetime.now(timezone.utc)
            py, pm = (dt.year - 1, 12) if dt.month == 1 else (dt.year, dt.month - 1)
            ym = f"{py:04d}-{pm:02d}"
        else:
            ym = year_month
        if (not force) and self.db.get_state("last_monthly_report_ym", "") == ym:
            return {"year_month": ym, "skipped_duplicate": True}
        msg = self.format_monthly_report(ym)
        self.notifier.send_message(msg)
        self.db.set_state("last_monthly_report_ym", ym)
        return self.db.get_monthly_attribution(ym)

    def _verified_resume_nav(self):
        pending = json.loads(self.db.get_state("pending_flatten_json", "") or "{}")
        if pending.get("expires_at", 0) >= time.time():
            raise RuntimeError("全平确认尚未结束")
        nav = self._sync_nav_status(notify_flows=False)
        if (not self._trusted_nav(nav) or nav.nav <= 0 or nav.real_equity <= 0 or nav.shares <= 0
                or (nav.allow_new_risk is not True and not nav.tripped)
                or self.db.crypto_intents()
                or (self.mode != "paper" and getattr(self.broker, "permissions_verified", False) is not True)):
            raise RuntimeError("净值降级、存在待查委托或权限未确认")
        return nav

    def handle_telegram_update(self, upd: Dict) -> str:
        # 调度器可能正持锁扫描，先阻断其下一档增险，再等锁生成确认提示。
        text = str((upd.get("message") or {}).get("text", "")).split()
        if text and text[0].lower() == "/flatten":
            self.db.set_paused(True)
        with self._op_lock:
            return self._handle_telegram_update_locked(upd)

    def _handle_telegram_update_locked(self, upd: Dict) -> str:
        cb = upd.get("callback_query")
        if cb:
            data = str(cb.get("data", ""))
            cb_id = str(cb.get("id", ""))
            msg_id = int(cb.get("message", {}).get("message_id", 0) or 0)
            if ":" in data:
                action, raw_id = data.split(":", 1)
                if action in ("APPROVE", "REJECT") and raw_id.isdigit():
                    sig_id = int(raw_id)
                    sig = self.db.get_pending_signal_by_id(sig_id)
                    if msg_id:
                        self.notifier.clear_inline_buttons(msg_id)
                    if not sig or sig.get("approval_status") != "PENDING_APPROVAL":
                        self.notifier.answer_callback_query(cb_id, "信号已处理或不存在")
                        return "SIGNAL_ALREADY_HANDLED"
                    if action == "REJECT":
                        self.db.set_signal_approval(sig_id, "REJECTED")
                        self.db.update_pending_signal_status(sig_id, "SKIPPED", "人工拒绝")
                        self.notifier.answer_callback_query(cb_id, f"已跳过 {sig['symbol']}")
                        self.notifier.send_message(f"❌ <b>[SOP_Crypto_v7 半自动审批]</b> 已跳过 {sig['symbol']}({sig['cn_name']})")
                        return "REJECTED"
                    self.db.set_signal_approval(sig_id, "APPROVED")
                    self.notifier.answer_callback_query(cb_id, f"正在执行 {sig['symbol']}...")
                    reply = self._execute_approved_crypto_signal(sig)
                    self.notifier.send_message(f"<b>[SOP_Crypto_v7 半自动执行结果]</b>\n{html.escape(reply)}")
                    return "APPROVED"
                if action in ("RESUME_CONFIRM", "RESUME_CANCEL"):
                    raw_pr = self.db.get_state("pending_resume_json", "")
                    self.db.set_state("pending_resume_json", "")
                    if msg_id:
                        self.notifier.clear_inline_buttons(msg_id)
                    if action == "RESUME_CANCEL":
                        self.notifier.answer_callback_query(cb_id, "已取消恢复")
                        return "RESUME_CANCELLED"
                    try:
                        pr = json.loads(raw_pr) if raw_pr else {}
                    except Exception:
                        pr = {}
                    if not raw_id or pr.get("token") != raw_id or float(pr.get("expires_at", 0.0)) < time.time():
                        self.notifier.answer_callback_query(cb_id, "恢复确认已过期")
                        return "RESUME_EXPIRED"
                    try:
                        nav_st = self._verified_resume_nav()
                        reanchored_peak_nav = nav_st.nav / 0.90
                        self.db.save_nav_state_atomic(
                            shares=nav_st.shares, peak_nav=reanchored_peak_nav, net_principal=nav_st.net_principal,
                            last_equity=nav_st.real_equity, peak_equity=nav_st.real_equity / 0.90,
                            extra_state={
                                "paused": "0", "breaker_latched": "0", "breaker_latched_at_utc": "",
                                "resume_probation_active": "1",
                                "resume_probation_anchor_nav": f"{nav_st.nav:.8f}",
                                "resume_probation_started_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            },
                        )
                    except Exception as exc:
                        self.notifier.answer_callback_query(cb_id, "净值核验失败，维持暂停")
                        self.notifier.send_message(f"🚨 恢复中止，保持暂停与锁存 {html.escape(str(exc))}")
                        return "RESUME_FAILED_UNTRUSTED_NAV"
                    self.notifier.answer_callback_query(cb_id, "已解除熔断并进入试运行期")
                    self.notifier.send_message(
                        f"▶️ <b>[SOP_Crypto_v7] 已人工确认解除熔断并恢复新开仓</b>（峰值 NAV 已按 NAV/0.90 锚定至 {reanchored_peak_nav:.4f}，保留 10% 风控缓冲）。\n"
                        f"🛡️ 已自动启用 <b>50% 风险试运行期</b>，待净值自当前修复 +10% 后自动恢复满档；试运行期若再跌 -15% 将立即重新锁存。"
                    )
                    return "RESUMED"
                if action in ("FLATTEN_CONFIRM", "FLATTEN_CANCEL"):
                    raw_pf = self.db.get_state("pending_flatten_json", "")
                    self.db.set_state("pending_flatten_json", "")
                    if msg_id:
                        self.notifier.clear_inline_buttons(msg_id)
                    if action == "FLATTEN_CANCEL":
                        self.notifier.answer_callback_query(cb_id, "已取消全平")
                        self.notifier.send_message("❎ [SOP_Crypto_v7] 已取消紧急全平。")
                        return "FLATTEN_CANCELLED"
                    try:
                        pf = json.loads(raw_pf) if raw_pf else {}
                    except Exception:
                        pf = {}
                    if not raw_id or pf.get("token") != raw_id or float(pf.get("expires_at", 0.0)) < time.time():
                        self.notifier.answer_callback_query(cb_id, "确认已过期")
                        return "FLATTEN_EXPIRED"
                    self.notifier.answer_callback_query(cb_id, "正在全平...")
                    result = self.flatten_all_positions()
                    return "FLATTEN_PENDING" if result["failed"] else "FLATTENED"
            return "UNKNOWN_CB"

        msg = upd.get("message") or {}
        text = str(msg.get("text", "")).strip()
        if not text.startswith("/"):
            return "IGNORED"
        cmd = text.split()[0].lower()

        if cmd == "/pause":
            self.db.set_paused(True)
            self.notifier.send_message("🛑 <b>[SOP_Crypto_v7] 已暂停新开仓</b>（已有持仓仍受币安原生止损保护）。")
            return "PAUSED"
        if cmd == "/resume":
            if self.db.get_state("breaker_latched", "0") == "1":
                tok = secrets.token_hex(4)
                self.db.set_state("pending_resume_json", json.dumps({"token": tok, "expires_at": time.time() + 300.0}))
                cooldown_warn = ""
                latched_at = self.db.get_state("breaker_latched_at_utc", "")
                if latched_at:
                    try:
                        dt_lat = datetime.strptime(latched_at[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
                        elapsed_days = (datetime.now(timezone.utc) - dt_lat).total_seconds() / 86400.0
                        if elapsed_days < 20.0:
                            cooldown_warn = f"\n⏳ 熔断冷却提示：距触发仅过去 <b>{elapsed_days:.1f} 天</b>（规程建议至少冷却 20 天且无单日 -2.5% 跳变后再重启）。"
                    except Exception as exc:
                        logger.debug("解析 breaker_latched_at_utc 失败: %s", exc)
                markup = {
                    "inline_keyboard": [[
                        {"text": "▶️ 确认解除熔断并重锚高点", "callback_data": f"RESUME_CONFIRM:{tok}"},
                        {"text": "❎ 取消", "callback_data": f"RESUME_CANCEL:{tok}"},
                    ]]
                }
                self.notifier.send_message(
                    "⚠️ <b>[SOP_Crypto_v7 熔断锁存二次确认]</b>\n"
                    "当前处于回撤熔断锁存状态，点击确认后将恢复新开仓，峰值 NAV 将按 <code>当前NAV / 0.90</code> 重锚并开启 50% 风险试运行期"
                    "（试运行期再跌 -15% 将立即重新锁存，5 分钟内有效）。" + cooldown_warn,
                    reply_markup=markup,
                )
                return "RESUME_PROMPTED"
            try:
                if self._verified_resume_nav().tripped:
                    raise RuntimeError("回撤达到熔断线")
            except Exception as exc:
                self.notifier.send_message(f"🚨 恢复中止 {html.escape(str(exc))}")
                return "RESUME_FAILED_UNTRUSTED_NAV"
            self.db.set_paused(False)
            self.notifier.send_message("▶️ <b>[SOP_Crypto_v7] 已恢复新开仓</b>。")
            return "RESUMED"
        if cmd == "/status":
            nav_st = self._sync_nav_status(notify_flows=False)
            acc = nav_st.snapshot
            risk_mult, _, throttle_lbl = self._resolve_risk_throttle(nav_st, read_only=True)
            cap = float(self.settings.get("capital", {}).get("capital_cap_usdt", 0.0))
            cap_lbl = "全额自动复利" if cap <= 0 else f"封顶 {cap:.0f}U"
            base_risk = float(self.settings["capital"].get("risk_per_trade", 0.0143))
            long_eff, long_meta = self._resolve_candidate_entry_risk(risk_mult, 1)
            short_eff, _ = self._resolve_candidate_entry_risk(risk_mult, -1)
            atrp_val = long_meta.get("btc_daily_atr_pct")
            atrp_date = self.db.get_state("crypto_last_btc_1d_date", "")
            atrp_txt = f"{atrp_val*100:.2f}% ({atrp_date})" if atrp_val is not None else "待4H扫描初始化"
            c1_lbl = f"高波降权{long_meta['vol_mult']:.2f}x" if long_meta.get("c1_triggered") else "正常1.00x"
            flow_deg = nav_st.flow_sync_degraded or (self.db.get_state("flow_sync_degraded", "0") == "1")
            flow_warn = (
                "\n🚨 <b>流水同步告警: 外部划转接口降级（高点与自动熔断已临时冻结保护，请核查 API 权限）</b>"
                if flow_deg
                else ""
            )
            yield_deg = nav_st.yield_sync_degraded or (self.db.get_state("yield_sync_degraded", "0") == "1")
            yield_warn = (
                "\n⚠️ <b>生息流水提示: BFUSD 奖励接口读取异常（不影响主净值与熔断，LDUSDT/BFUSD 可用 /yield 补登）</b>"
                if yield_deg
                else ""
            )
            cum_y = self.db.get_total_passive_yield() if hasattr(self.db, "get_total_passive_yield") else 0.0
            cum_alpha = nav_st.cum_strategy_pnl - cum_y
            self.notifier.send_message(
                f"🪙 <b>[SOP_Crypto_v7 系统状态]</b>\n"
                f"模式: <b>{self.mode}</b> | 状态: <b>{'🛑 已暂停' if self.db.is_paused() else '🟢 运行中'}</b>\n"
                f"子账号总资产: <b>{acc.total_margin_balance:.2f} USDT</b> | 定仓基数: {cap_lbl}\n"
                f"单位净值 NAV: <b>{nav_st.nav:.4f}</b> (高点 {nav_st.peak_nav:.4f} | 真实回撤 {nav_st.dd_pct*100:.2f}% / 熔断 {self._max_dd_breaker_pct()*100:.0f}%)\n"
                f"风控档位(H1): <b>{throttle_lbl}</b> (基准 {base_risk*100:.2f}% → 多 <b>{long_eff*100:.2f}%</b> / 空 <b>{short_eff*100:.2f}%</b>)\n"
                f"动态定仓(C1/C3): BTC日ATR%={atrp_txt} [{c1_lbl} | 空头{short_eff/max(long_eff, 1e-9):.2f}x]\n"
                f"累计净投入本金: {nav_st.net_principal:.2f}U | 累计策略盈亏: <b>{nav_st.cum_strategy_pnl:+.2f}U</b> (纯交易 {cum_alpha:+.2f}U + 生息 {cum_y:+.2f}U)\n"
                f"持仓: {len(self.db.get_open_positions())}/{self.strategy.max_slots} 槽 | 最近 4H 扫描: {self.db.get_state('last_post_close_date', '未运行')}{flow_warn}{yield_warn}"
            )
            return "STATUS"
        if cmd == "/rebalance":
            parts = text.split()
            acc = self.broker.get_account_snapshot()
            cr_eq = float(acc.total_margin_balance)
            us_eq: Optional[float] = None
            read_err: Optional[str] = None
            if len(parts) > 1:
                try:
                    us_eq = float(parts[1])
                except Exception:
                    us_eq = None
            if us_eq is None:
                us_eq, read_err = read_latest_equity_from_db_with_status(str(BOT_DIR / "data" / "sop_bot.db"))
            if us_eq is None:
                err_hint = f"\n⚠️ 自动读取兄弟账本失败：{html.escape(read_err)}" if read_err else ""
                self.notifier.send_message(f"用法: <code>/rebalance 美股子账号净值U</code>（例如 <code>/rebalance 13000</code>）{err_hint}")
                return "REBALANCE_HELP"
            res_rb = evaluate_cross_account_rebalance(us_eq, cr_eq)
            self.notifier.send_message(format_rebalance_card(res_rb))
            return "REBALANCE"
        if cmd == "/positions":
            pos_map = self.db.get_open_positions()
            if not pos_map:
                self.notifier.send_message("📭 [SOP_Crypto_v7] 当前无持仓。")
            else:
                lines = [f"📦 <b>[SOP_Crypto_v7 当前持仓 ({len(pos_map)}/{self.strategy.max_slots} 槽)]</b>"]
                for p in pos_map.values():
                    d_lbl = "做多" if getattr(p, "direction", 1) >= 0 else "做空"
                    tp_s = f" 盈={p.tp_price:.4f}" if p.tp_price else " (追踪)"
                    lines.append(f"• [{p.engine} {d_lbl}] {p.symbol}({p.cn_name}) 均价={p.entry_price:.4f} 损={p.cur_sl:.4f}{tp_s}")
                self.notifier.send_message("\n".join(lines))
            return "POSITIONS"
        if cmd == "/monthly":
            parts = text.split()
            ym = parts[1].strip() if len(parts) > 1 else None
            self.notifier.send_message(self.format_monthly_report(ym))
            return "MONTHLY"
        if cmd == "/slippage":
            parts = text.split()
            arg = parts[1].strip().lower() if len(parts) > 1 else "recent"
            mon = self.settings.get("monitoring") or {}
            sl_win = max(1, int(mon.get("sl_slippage_alert_window") or 30))
            sl_thr = float(mon.get("sl_slippage_alert_bps") or 30.0)
            ent_win = max(1, int(mon.get("entry_slippage_alert_window") or 30))
            ent_thr = float(mon.get("entry_slippage_alert_bps") or 15.0)
            if arg in ("recent", "all"):
                bd = self.db.get_slippage_breakdown(limit=60 if arg == "recent" else None)
                scope_lbl = "最近 60 笔" if arg == "recent" else "全部历史"
            elif re.fullmatch(r"\d{4}-\d{2}", arg):
                bd = self.db.get_slippage_breakdown(year_month=arg)
                scope_lbl = f"月份 {arg}"
            else:
                self.notifier.send_message(
                    f"❌ [SOP_Crypto_v7] 参数格式无效 (<code>{html.escape(arg[:32])}</code>)。用法: <code>/slippage [recent|all|YYYY-MM]</code>"
                )
                return "SLIPPAGE_ERROR"
            sl_st = self.db.get_recent_sl_slippage_stats(limit=sl_win)
            ent_st = self.db.get_recent_category_slippage_stats(["ENTRY"], limit=ent_win)
            a_lines = [
                f"🔔 止损警戒线（近 {sl_st['count']}/{sl_win} 笔）: 均 <b>{sl_st['avg_bps']:+.1f} bps</b> / 阈值 {sl_thr:.0f} bps",
                f"🔔 开仓警戒线（近 {ent_st['count']}/{ent_win} 笔）: 均 <b>{ent_st['avg_bps']:+.1f} bps</b> / 阈值 {ent_thr:.0f} bps",
            ]
            self.notifier.send_message(format_slippage_report_card("SOP_Crypto_v7", bd, scope_lbl, a_lines))
            return "SLIPPAGE"
        if cmd == "/yield_undo":
            try:
                res_u = undo_manual_passive_yield(self.db)
                rm = res_u["removed"]
                self.notifier.send_message(
                    f"↩️ <b>[SOP_Crypto_v7 已撤销最近手动生息]</b>\n"
                    f"已移除: {rm['yield_date']} <b>{float(rm['amount_usdt']):+.4f} {rm['asset']}</b> ({html.escape(str(rm['note']))})\n"
                    f"剩余累计生息: <b>{res_u['total_yield_usdt']:+.2f}U</b>"
                )
                return "YIELD_UNDONE"
            except Exception as exc:
                self.notifier.send_message(f"❌ [SOP_Crypto_v7] 撤销失败: {html.escape(str(exc))}")
                return "YIELD_ERROR"
        if cmd == "/yield":
            parts = text.split(maxsplit=2)
            if len(parts) < 2:
                rows = self.db.get_recent_passive_yields(8)
                tot_y = self.db.get_total_passive_yield()
                if not rows:
                    self.notifier.send_message(
                        f"💰 <b>[SOP_Crypto_v7 闲置生息账本]</b> 累计 <b>{tot_y:+.2f}U</b>\n"
                        "暂无记录。手动补登（如 LDUSDT 升值）用法: <code>/yield 18.50 [YYYY-MM-DD] [LDUSDT月结]</code>"
                    )
                else:
                    lines = [f"💰 <b>[SOP_Crypto_v7 闲置生息账本]</b> 累计 <b>{tot_y:+.2f}U</b>（最近 {len(rows)} 笔）"]
                    for yr in rows:
                        lines.append(
                            f"  • {yr['yield_date']} <b>{float(yr['amount_usdt']):+.4f} {yr['asset']}</b> [{yr['source']}] {html.escape(str(yr['note']))}"
                        )
                    self.notifier.send_message("\n".join(lines))
                return "YIELD_LIST"
            try:
                amt_y = float(parts[1])
                rest = parts[2].strip() if len(parts) > 2 else ""
                y_date_override: Optional[str] = None
                note_y = "LDUSDT/BFUSD手动补登"
                if rest:
                    toks = rest.split(maxsplit=1)
                    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", toks[0]):
                        y_date_override = toks[0]
                        note_y = toks[1].strip() if len(toks) > 1 else "LDUSDT/BFUSD手动补登"
                    else:
                        note_y = rest
                src_y = "LDUSDT_MANUAL" if "LDUSDT" in note_y.upper() else "MANUAL"
                tg_msg_id = msg.get("message_id")
                ext_override = f"YIELD_MANUAL:TG:{tg_msg_id}" if tg_msg_id else None
                res_y = apply_manual_passive_yield(
                    self.db,
                    amt_y,
                    asset="USDT",
                    source=src_y,
                    note=note_y,
                    external_id_override=ext_override,
                    yield_date_override=y_date_override,
                )
                self.notifier.send_message(
                    f"💰 <b>[SOP_Crypto_v7 闲置生息已登记]</b>\n"
                    f"日期: {res_y['yield_date']} | 金额: <b>{res_y['amount_usdt']:+.4f} {res_y['asset']}</b> ({html.escape(note_y)})\n"
                    f"累计生息总额: <b>{res_y['total_yield_usdt']:+.2f}U</b>（误输可发 /yield_undo 撤销）"
                )
                return "YIELD_ADDED"
            except Exception as exc:
                self.notifier.send_message(f"❌ [SOP_Crypto_v7] 生息登记失败: {html.escape(str(exc))}")
                return "YIELD_ERROR"
        if cmd in ("/deposit", "/withdraw"):
            parts = text.split(maxsplit=2)
            if len(parts) < 2:
                self.notifier.send_message(f"用法: <code>{cmd} 1000 [备注]</code>")
                return "FLOW_HELP"
            try:
                raw_amt = float(parts[1])
                if raw_amt <= 0:
                    raise ValueError("金额必须大于 0")
                signed_amt = raw_amt if cmd == "/deposit" else -raw_amt
                note = parts[2].strip() if len(parts) > 2 else "Telegram手动登记"
                tg_msg_id = msg.get("message_id")
                ext_override = f"MANUAL:TG:{tg_msg_id}" if tg_msg_id else None
                res = apply_manual_capital_flow(
                    self.db, self.broker, self.mode, signed_amt, note=note, external_id_override=ext_override
                )
                d_txt = "转入" if signed_amt > 0 else "转出"
                self.notifier.send_message(
                    f"💵 <b>[SOP_Crypto_v7 资金流水已登记]</b>\n"
                    f"类型: {d_txt} <b>{res['amount_usdt']:+.2f}U</b> ({html.escape(note)})\n"
                    f"当前总净值: <b>{res['equity_after']:.2f}U</b> | 单位净值 NAV: <b>{res['nav']:.4f}</b>\n"
                    f"累计净投入本金: {res['net_principal']:.2f}U（下笔新信号将自动按最新净值缩放开仓）"
                )
                return "DEPOSIT" if signed_amt > 0 else "WITHDRAW"
            except Exception as exc:
                self.notifier.send_message(f"❌ [SOP_Crypto_v7] 登记失败: {html.escape(str(exc))}")
                return "FLOW_ERROR"
        if cmd == "/flows":
            flows = self.db.get_recent_capital_flows(10)
            if not flows:
                self.notifier.send_message("📭 [SOP_Crypto_v7] 暂无外部资金转入/转出记录。")
            else:
                lines = [f"💵 <b>[SOP_Crypto_v7 最近资金流水 ({len(flows)} 笔)]</b>"]
                for fl in flows:
                    lines.append(
                        f"• {fl['flow_date']} <b>{float(fl['amount_usdt']):+.2f} {fl['asset']}</b> "
                        f"[{fl['source']}] NAV={float(fl['nav_before']):.4f} {html.escape(str(fl['note']))}"
                    )
                self.notifier.send_message("\n".join(lines))
            return "FLOWS"
        if cmd == "/flatten":
            self.db.set_states_atomic({"paused": "1", "pending_flatten_json": "", "pending_resume_json": ""})
            pos_map = self.db.get_open_positions()
            try:
                ex_map, _, _, symbols = self._flatten_view()
                all_syms = sorted(symbols)
            except Exception as exc:
                self._halt(f"全平查仓或查单失败，范围未知 {exc}")
                return "FLATTEN_UNKNOWN"
            if not all_syms:
                self.notifier.send_message("📭 [SOP_Crypto_v7] 当前无持仓，无需平仓。")
                return "FLATTEN_EMPTY"
            tok = secrets.token_hex(4)
            self.db.set_state("pending_flatten_json", json.dumps({"token": tok, "expires_at": time.time() + 300.0}))
            lines = [f"已暂停增险，待清理仓位或委托涉及 <b>{len(all_syms)}</b> 个标的"]
            for s in all_syms:
                if s in pos_map:
                    p = pos_map[s]
                    d_lbl = "做多" if getattr(p, "direction", 1) >= 0 else "做空"
                    lines.append(f"  • [{p.engine} {d_lbl}] {p.symbol}({p.cn_name}) 量={p.qty} 均价={p.entry_price:.4f}")
                elif s not in ex_map:
                    lines.append(f"  • {s} 存在挂单或待查委托")
                else:
                    ex_q = float(ex_map[s].get("qty", 0.0) or 0.0)
                    d_lbl = "做多" if ex_q >= 0 else "做空"
                    lines.append(f"  • [交易所未入库 {d_lbl}] {s} 量={abs(ex_q)} 均价={float(ex_map[s].get('entryPrice', 0.0) or 0.0):.4f}")
            self.notifier.send_flatten_confirmation(tok, lines)
            return "FLATTEN_PROMPTED"
        if cmd == "/help":
            self.notifier.send_message(
                "🪙 <b>SOP_Crypto_v7 远程指令</b>\n"
                "/status — 查看净值、回撤、复利基数与状态\n"
                "/positions — 查看当前多空持仓与止损/止盈\n"
                "/monthly [YYYY-MM] — 月度本金/纯交易Alpha/生息三拆归因\n"
                "/slippage [YYYY-MM|recent|all] — 查看五维多空成交滑点体检\n"
                "/yield [金额U] [YYYY-MM-DD] [备注] — 查看或补登 BFUSD/LDUSDT 生息\n"
                "/yield_undo — 撤销最近一笔手动生息补登\n"
                "/rebalance [美股净值U] — 检查 65/35 跨赛道再平衡偏离度\n"
                "/deposit &lt;金额&gt; / /withdraw &lt;金额&gt; — 手动登记出入金\n"
                "/flows — 查看最近外部资金划转流水\n"
                "/pause / /resume — 暂停或恢复新开仓\n"
                "/flatten — 二次确认一键全平全部加密持仓"
            )
            return "HELP"
        return "UNKNOWN_CMD"

    def process_telegram_updates(self) -> int:
        if not bool(self.settings.get("execution", {}).get("telegram_poll_enabled", True)):
            return 0
        raw_off = self.db.get_state("last_tg_offset", "")
        bootstrapped = self.db.get_state("tg_offset_initialized", "") == "1"
        offset = int(raw_off) + 1 if raw_off.isdigit() else None
        updates = self.notifier.poll_updates(offset=offset)
        max_uid = getattr(self.notifier, "last_seen_update_id", None)
        if not bootstrapped and not raw_off:
            if not bool(getattr(self.notifier, "last_poll_succeeded", True)):
                logger.warning("加密全新库首次拉取 Telegram 指令失败，暂不标记 tg_offset_initialized")
                return 0
            total_drained = len(updates)
            page_updates = updates
            for _ in range(10):
                for upd in page_updates:
                    uid = upd.get("update_id")
                    if isinstance(uid, int):
                        max_uid = uid if (max_uid is None or uid > max_uid) else max_uid
                if len(page_updates) < 100 or max_uid is None:
                    break
                page_updates = self.notifier.poll_updates(offset=max_uid + 1)
                if not bool(getattr(self.notifier, "last_poll_succeeded", True)):
                    return 0
                total_drained += len(page_updates)
            if max_uid is not None:
                self.db.set_state("last_tg_offset", str(max_uid))
            self.db.set_state("tg_offset_initialized", "1")
            if total_drained:
                logger.warning("加密全新库首次启动跳过 %d 条历史 Telegram 积压指令", total_drained)
            return 0

        if not bootstrapped:
            self.db.set_state("tg_offset_initialized", "1")
        handled = 0
        for upd in updates:
            uid = upd.get("update_id")
            if isinstance(uid, int):
                max_uid = uid if (max_uid is None or uid > max_uid) else max_uid
                self.db.set_state("last_tg_offset", str(uid))
            try:
                self.handle_telegram_update(upd)
                handled += 1
            except Exception as exc:
                logger.warning("处理加密 Telegram 指令异常: %s", exc)
        if max_uid is not None and (not raw_off or (raw_off.isdigit() and max_uid > int(raw_off))):
            self.db.set_state("last_tg_offset", str(max_uid))
        return handled


def build_crypto_engine(
    settings: Dict,
    bench: str,
    cn_names: Dict[str, str],
    mode_override: Optional[str] = None,
    reset_ledger: bool = False,
) -> CryptoBotEngine:
    mode = _validate_crypto_settings(settings, mode_override)
    exe_cfg = settings["execution"]
    api_key = os.getenv("BINANCE_CRYPTO_API_KEY", "").strip()
    api_secret = os.getenv("BINANCE_CRYPTO_API_SECRET", "").strip()
    if mode != "paper" and not (api_key and api_secret):
        raise ValueError("实盘和半自动模式须提供加密专用 API 凭据")
    net = settings.get("network", {})
    proxy = str(net.get("proxy_url", ""))
    timeout = int(net.get("timeout_sec", 20))
    db = StateDB(str(settings.get("storage", {}).get("db_path", "bot/data_crypto/sop_crypto.db")))
    if reset_ledger and db.crypto_intents():
        raise RuntimeError("合约委托尚待核对，禁止清空账本")
    db.check_or_bind_runtime_identity(mode=mode, venue="futures", allow_reset=reset_ledger)
    live_client = BinanceFuturesAdapter(
        api_key=api_key,
        api_secret=api_secret,
        proxy_url=proxy,
        timeout_sec=timeout,
        recv_window=int(exe_cfg.get("recv_window", 10000)),
        use_algo_conditional=bool(exe_cfg.get("use_algo_conditional", True)),
    )
    if mode == "paper":
        broker: BrokerAdapter = PaperBrokerAdapter(db, live_client, float(settings["capital"].get("paper_initial_equity", 7000.0)))
    else:
        broker = live_client
        try:
            live_client.sync_server_time()
        except Exception as exc:
            logger.warning("加密启动对时 sync_server_time 跳过: %s", exc)
        try:
            perm = broker.check_api_restrictions()
            if perm.get("enableWithdrawals") is True:
                raise SecurityViolation("加密凭据具有提现权限")
            if not (perm.get("checked") is True and perm.get("enableFutures") is True
                    and perm.get("enableWithdrawals") is False):
                raise ValueError("合约权限未确认")
            broker.permissions_verified = True
            if perm.get("ipRestrict") is not True:
                logger.warning("安全提醒：加密子账号 API Key 未开启 IP 白名单限制！")
        except SecurityViolation:
            raise
        except Exception as exc:
            broker.permissions_verified = False
            db.set_paused(True)
            logger.error("加密 API 权限核验失败，暂停新开仓并保留存仓保护: %s", exc)
    tg_token = os.getenv("TELEGRAM_CRYPTO_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN", "")
    tg_chat = os.getenv("TELEGRAM_CRYPTO_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID", "")
    notifier = TelegramNotifier(bot_token=tg_token, chat_id=tg_chat, proxy_url=proxy, timeout_sec=timeout, async_queue=True)
    atexit.register(notifier.flush)
    return CryptoBotEngine(settings, bench, cn_names, mode, db, broker, notifier)


def main() -> None:
    parser = argparse.ArgumentParser(description="SOP_Crypto_v7 币安 U 本位永续 4H 多空全自动交易机器人")
    parser.add_argument("--settings", type=str, default=None)
    parser.add_argument("--mode", type=str, choices=["paper", "semi_auto", "live"], default=None)
    parser.add_argument("--job", type=str, choices=["scan_4h", "watchdog", "monthly_report", "inspect_crypto", "check_rebalance"], default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--daemon", action="store_true")
    parser.add_argument("--reset-ledger", action="store_true", help="切换 mode/venue 时显式备份并重置运行期账本")
    args = parser.parse_args()

    settings, bench, cn_names = load_crypto_configs(args.settings)
    setup_crypto_logging(str(settings.get("storage", {}).get("log_dir", "bot/logs_crypto")))
    engine = build_crypto_engine(settings, bench, cn_names, args.mode, reset_ledger=args.reset_ledger)

    if args.job == "inspect_crypto":
        specs = engine.broker.get_contract_specs(engine.symbols)
        vols = engine.broker.get_24h_quote_volumes()
        out = {
            s: {
                "status": specs[s].status if s in specs else "MISSING",
                "vol24h_m": round(vols.get(s, 0.0) / 1e6, 1),
                "min_notional": specs[s].min_notional if s in specs else 0.0,
            }
            for s in engine.symbols
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return
    if args.job == "scan_4h":
        res = engine.run_4h_cycle(dry_run=args.dry_run)
        engine.notifier.flush()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    if args.job == "watchdog":
        res = engine.run_watchdog()
        engine.notifier.flush()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    if args.job == "monthly_report":
        msg = engine.format_monthly_report()
        engine.notifier.send_message(msg)
        engine.notifier.flush()
        print(msg)
        return
    if args.job == "check_rebalance":
        res = engine.run_daily_rebalance_check(force=True)
        engine.notifier.flush()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    if args.daemon:
        engine.db.start_wal_keepalive()
        atexit.register(engine.db.close_wal_keepalive)
        sched = BlockingScheduler(timezone=timezone.utc)

        def _guarded_4h() -> None:
            try:
                engine.run_4h_cycle(dry_run=args.dry_run)
            except Exception as exc:
                logger.exception("SOP_Crypto_v7 4H 定时任务执行异常")
                engine.notifier.send_message(
                    f"🚨 <b>[SOP_Crypto_v7 定时任务异常] 4H扫描失败</b>\n"
                    f"{html.escape(str(exc)[:300])}\n请检查 VPS 日志：sudo docker logs --tail 80 sop-crypto-v7-bot"
                )

        def _guarded_monthly() -> None:
            engine.run_monthly_report(force=False)

        def _guarded_rebalance() -> None:
            try:
                engine.run_daily_rebalance_check(force=False)
            except Exception as exc:
                logger.warning("每日跨赛道再平衡巡检异常: %s", exc)

        touch_daemon_heartbeat()
        sched.add_job(touch_daemon_heartbeat, IntervalTrigger(seconds=30, timezone=timezone.utc), id="daemon_heartbeat", max_instances=1, misfire_grace_time=60, coalesce=True)
        sched.add_job(_guarded_4h, CronTrigger(hour="0,4,8,12,16,20", minute=0, second=15, timezone=timezone.utc), id="scan_4h", max_instances=1, misfire_grace_time=600, coalesce=True)
        sched.add_job(_guarded_rebalance, CronTrigger(hour=0, minute=5, timezone=timezone.utc), id="daily_rebalance_check", max_instances=1, misfire_grace_time=600, coalesce=True)
        sched.add_job(engine.run_watchdog, IntervalTrigger(minutes=15, timezone=timezone.utc), id="watchdog", max_instances=1, misfire_grace_time=600, coalesce=True)
        if bool(settings.get("execution", {}).get("telegram_poll_enabled", True)):
            sched.add_job(engine.process_telegram_updates, IntervalTrigger(seconds=5, timezone=timezone.utc), id="tg_poll", max_instances=1, misfire_grace_time=60, coalesce=True)
        if engine.mode == "paper":
            sec = int(settings.get("execution", {}).get("paper_sl_tp_interval_sec", 30))
            sched.add_job(engine.run_paper_sl_tp_guard, IntervalTrigger(seconds=sec, timezone=timezone.utc), id="paper_sl_tp", max_instances=1, misfire_grace_time=60, coalesce=True)
        sched.add_job(_guarded_monthly, CronTrigger(day=1, hour=0, minute=5, timezone=timezone.utc), id="monthly_report", max_instances=1, misfire_grace_time=3600, coalesce=True)
        # 启动漏跑自检：若最新已收盘 4H 柱尚未处理，立即补扫一次
        try:
            now_s = int(time.time())
            latest_closed_open_ms = ((now_s // 14400) - 1) * 14400 * 1000
            last_done = engine.db.get_state("crypto_last_4h_bar_ms", "")
            if last_done.isdigit() and int(last_done) < latest_closed_open_ms:
                logger.warning("检测到重启错过最新已收盘 4H 柱，立即自动补扫一次")
                _guarded_4h()
        except Exception as exc:
            logger.warning("启动 4H 漏跑自检异常: %s", exc)
        logger.info("SOP_Crypto_v7 机器人守护进程已启动 (mode=%s, risk=%.2f%%, breaker=%.0f%%, UTC 4H / 15m watchdog)", engine.mode, float(settings["capital"].get("risk_per_trade", 0.0143)) * 100.0, engine._max_dd_breaker_pct() * 100.0)
        sched.start()
        return

    parser.print_help()


if __name__ == "__main__":
    main()
