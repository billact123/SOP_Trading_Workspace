"""SOP_US_v3B 机器人主调度与命令行入口。

常用命令:
  python -m bot.runner --job inspect_binance
  python -m bot.runner --mode paper --job post_close --dry-run
  python -m bot.runner --mode paper --job market_open --dry-run
  python -m bot.runner --mode paper --job watchdog
  python -m bot.runner --mode paper --daemon
"""

from __future__ import annotations

import argparse
import atexit
import html
import inspect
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
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_UP
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple, Union

import yaml
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from dotenv import load_dotenv

from bot.core.capital_ledger import (
    apply_manual_capital_flow,
    apply_manual_passive_yield,
    compute_passive_yield_since_ms,
    format_monthly_capital_section,
    format_slippage_report_card,
    sync_capital_and_nav,
    undo_manual_passive_yield,
)
from bot.core.models import AccountSnapshot, ContractSpec, ExecutionResult, PositionRecord, SignalCandidate, SymbolConfig
from bot.core.portfolio import (
    check_drawdown_breaker,
    compute_dd_throttle_multipliers,
    compute_order_plan,
    floor_to_step,
    rank_and_filter_candidates,
    resolve_symbol_sector,
    resolve_us_entry_risk,
)
from bot.core.rebalance_monitor import (
    evaluate_cross_account_rebalance,
    format_rebalance_card,
    read_latest_equity_from_db_with_status,
)
from bot.core.strategy_us_v3b import StrategyUsV3B, StrategyUsV4, _sanitize_positive_float
from bot.data.calendar_us import (
    ET_TZ,
    is_nyse_rth_now,
    is_nyse_trading_day,
    is_us_equity_23x5_open,
    is_us_settlement_blackout_now,
    next_trading_day,
    now_bjt,
    now_et,
    set_clock_offset_ms,
)
from bot.data.market_data import MarketDataFetcher
from bot.exchange.base import BrokerAdapter
from bot.exchange.binance_equity_probe import BinanceEquityProbe
from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter, _normalize_buy_fill
from bot.exchange.binance_futures import BinanceAPIError, BinanceFuturesAdapter, SecurityViolation
from bot.exchange.paper_broker import PaperBrokerAdapter
from bot.notify.telegram_bot import TelegramNotifier
from bot.storage.state_db import StateDB, validate_runtime_mode, validate_us_venue

ROOT_DIR = Path(__file__).resolve().parent.parent
BOT_DIR = ROOT_DIR / "bot"

logger = logging.getLogger("sop_bot")


def touch_daemon_heartbeat(path: Optional[str] = None) -> str:
    """刷新常驻调度器心跳时间戳文件（供 Docker HEALTHCHECK 校验调度器存活）。"""
    hb_path = path or os.getenv("SOP_HEARTBEAT_FILE") or os.path.join(tempfile.gettempdir(), "sop_daemon_heartbeat")
    try:
        Path(hb_path).write_text(str(int(time.time())), encoding="utf-8")
    except Exception:
        pass
    return hb_path


def setup_logging(log_dir: str = "bot/logs") -> None:
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    log_file = Path(log_dir) / f"sop_bot_{datetime.now().strftime('%Y%m%d')}.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
    )
    # 静音 5 秒钟 Telegram 轮询产生的 APScheduler 高频心跳 INFO 日志
    logging.getLogger("apscheduler.executors.default").setLevel(logging.WARNING)
    logging.getLogger("apscheduler.scheduler").setLevel(logging.WARNING)


def load_configs(settings_path: Optional[str] = None) -> tuple[Dict, Dict, List[SymbolConfig]]:
    load_dotenv(BOT_DIR / ".env")
    sp = Path(settings_path) if settings_path else (BOT_DIR / "config" / "settings.yaml")
    loaded_from_example = False
    if not sp.exists():
        sp = BOT_DIR / "config" / "settings.example.yaml"
        loaded_from_example = True
    with open(sp, "r", encoding="utf-8") as f:
        settings = yaml.safe_load(f) or {}
    if loaded_from_example:
        settings["_loaded_from_example"] = True

    up = BOT_DIR / "config" / "universe_34.yaml"
    with open(up, "r", encoding="utf-8") as f:
        uni_raw = yaml.safe_load(f)

    universe: List[SymbolConfig] = []
    for x in uni_raw["symbols"]:
        sec = resolve_symbol_sector(x["symbol"], x["yahoo"], x.get("sector", ""))
        if x["category"] != "etf_pos" and (sec.startswith("UNMAPPED:") or sec == "其他"):
            raise ValueError(f"观察池正股 {x['symbol']}({x['yahoo']}) 缺少有效行业分类 sector，请在 universe_34.yaml 显式登记！")
        universe.append(
            SymbolConfig(
                symbol=x["symbol"],
                yahoo=x["yahoo"],
                stooq=x.get("stooq", ""),
                cn_name=x["cn_name"],
                category=x["category"],
                sector=sec,
            )
        )
    return settings, uni_raw["macro"], universe


class SopBotEngine:
    """核心任务编排器（支持依赖注入便于单测与故障注入）。"""

    def __init__(
        self,
        settings: Dict,
        macro_cfg: Dict,
        universe: List[SymbolConfig],
        mode: str,
        db: StateDB,
        broker: BrokerAdapter,
        fetcher: MarketDataFetcher,
        notifier: TelegramNotifier,
    ) -> None:
        self.settings = settings
        self.macro_cfg = macro_cfg
        self.universe = universe
        self.uni_map = {u.symbol: u for u in universe}
        self.mode = mode
        self.db = db
        self.broker = broker
        self.fetcher = fetcher
        self.notifier = notifier
        scfg = dict(settings.get("strategy_us_v4") or settings.get("strategy_us_v3b") or {})
        self.core_cfg = settings.get("core_sweep") or {}
        self.earn_sweep_cfg = settings.get("simple_earn_auto_sweep") or {}
        # B17: 构造器权限默认 False，仅由已核验启动路径或测试显式布尔 True 注入
        self._earn_api_perm_ok: bool = settings.get("_earn_api_perm_ok") is True
        self._last_earn_redeem_monotonic: float = 0.0
        self._last_sl_guard_heartbeat_utc: str = ""
        self._position_version: int = 0
        self._flatten_epoch: int = 0
        if (
            bool(self.core_cfg.get("enabled", False))
            and (not getattr(broker, "supports_native_stop_loss", True))
            and not scfg.get("core_symbol")
        ):
            scfg["core_symbol"] = str(self.core_cfg.get("symbol", "QQQUSDT")).strip().upper()
        self.strategy_cfg = scfg
        self.strategy = StrategyUsV4(scfg) if "strategy_us_v4" in settings else StrategyUsV3B(scfg)
        self._sl_breach_ticks: Dict[str, int] = {}
        self._last_healthy_quote_ts: Dict[str, float] = {}
        self._sl_breach_started_as_gap: Dict[str, bool] = {}
        self._missing_pos_ticks: Dict[str, int] = {}
        self._recon_mismatch_streak: int = int(self.db.get_state("recon_mismatch_streak", "0") or 0)
        self._specs_cache: Dict[str, ContractSpec] = {}
        self._specs_cache_ts: float = 0.0
        self._sl_quote_fail_streak: int = 0
        self._sl_quote_alerted: bool = False
        self._sl_unfilled_alert_ts: Dict[str, float] = {}
        self._pending_sell_alert_ts: Dict[str, float] = {}
        self._breaker_failure_alert_ts = -60.0
        self._op_lock = threading.RLock()
        self._breaker_core_lock = threading.Lock()
        self._market_open_lock = threading.Lock()
        self._symbol_locks_guard = threading.Lock()
        self._symbol_locks: Dict[str, threading.RLock] = {}
        self._active_exit_syms: set = set()
        self._post_close_lock = threading.RLock()
        self._screen_lock = threading.Lock()
        self._screen_running: bool = False
        try:
            default_cap_c = 0 if (scfg.get("enable_c") is False) else 2
            sat_cap = int(scfg.get("cap_a", 4)) + int(scfg.get("cap_b", 0)) + int(scfg.get("cap_c", default_cap_c))
            self.db.set_state("max_slots", str(min(int(scfg.get("max_total_slots", 8)), max(1, sat_cap))))
        except Exception as exc:
            logger.warning("初始化 max_slots 状态失败: %s", exc)

    def _get_symbol_sector(self, symbol: str) -> str:
        """解析标的所属行业（优先观察池显式 sector，调出池存量仓自动查表，未知标的隔离防误合并）。"""
        u = self.uni_map.get(symbol)
        return resolve_symbol_sector(
            symbol=symbol,
            yahoo=u.yahoo if u else "",
            explicit_sector=u.sector if u else "",
        )

    def _estimate_leg_fee(self, notional: float) -> float:
        """P2-6: 估算单边交易手续费（币安普通美股现货 equity_spot 计入最低 $0.17 底费）。"""
        if notional <= 0.0:
            return 0.0
        base = notional * 0.0005
        if not getattr(self.broker, "supports_native_stop_loss", True):
            return max(0.17, base)
        return base

    def _symbol_lock(self, symbol: str) -> threading.RLock:
        """B08: 按标的粒度加锁，避免开盘/看门狗与 15s 止损守护对同一标的并发双卖，同时不阻塞他标止损。"""
        sym_u = str(symbol or "").strip().upper()
        with self._symbol_locks_guard:
            lk = self._symbol_locks.get(sym_u)
            if lk is None:
                lk = threading.RLock()
                self._symbol_locks[sym_u] = lk
            return lk

    def _try_begin_symbol_exit(self, symbol: str) -> bool:
        """B08: 非阻塞按标的平仓登记，防止 15s 止损守护与 /flatten 并发双卖且绝不互相死锁。"""
        sym_u = str(symbol or "").strip().upper()
        with self._op_lock:
            pending = self._get_pending_sell_orders()
            if sym_u in self._active_exit_syms or sym_u in pending or "_corrupt" in pending:
                return False
            self._active_exit_syms.add(sym_u)
            return True

    def _end_symbol_exit(self, symbol: str) -> None:
        sym_u = str(symbol or "").strip().upper()
        with self._op_lock:
            self._active_exit_syms.discard(sym_u)

    def _get_pending_buy_orders(self) -> Dict[str, Dict[str, Any]]:
        """B09/B11: 读取持久化未决买单表（跨标的、跨任务、跨重启保留组合预算与停机可见性）。"""
        raw = str(self.db.get_state("pending_buy_orders_json", "") or "").strip()
        if not raw:
            return {}
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return {str(k): dict(v) for k, v in obj.items() if isinstance(v, dict)}
        except Exception:
            return {"_corrupt": {"symbol": "UNKNOWN", "status": "UNKNOWN", "reserved_notional": 0.0}}
        return {}

    def _save_pending_buy_orders(self, orders: Dict[str, Dict[str, Any]]) -> None:
        self.db.set_state(
            "pending_buy_orders_json",
            "" if not orders else json.dumps(orders, ensure_ascii=False),
        )

    def _upsert_pending_buy_order(self, rec: Dict[str, Any]) -> str:
        key = str(rec.get("client_order_id") or rec.get("order_id") or uuid.uuid4().hex).strip()
        with self._op_lock:
            self.db.patch_pending_buy(key, rec, create=True)
        return key

    def _remove_pending_buy_order(self, key: str) -> None:
        k = str(key or "").strip()
        if not k:
            return
        with self._op_lock:
            self.db.patch_pending_buy(k, None)

    def _has_unresolved_buy_orders(self) -> bool:
        return bool(self._get_pending_buy_orders())

    def _reserved_buy_notional(self) -> float:
        """B09: 统计所有未决买单（本地持久化 + 交易所挂单去重）占用的限价名义额。"""
        with self._op_lock:
            pending = self._get_pending_buy_orders()
        total = 0.0
        seen_oids: set = set()
        seen_cids = {str(rec["client_order_id"]) for rec in pending.values() if rec.get("client_order_id")}
        for rec in pending.values():
            oid = str(rec.get("order_id", "") or "").strip()
            if oid:
                seen_oids.add(oid)
            try:
                rn = float(rec.get("reserved_notional", 0.0) or 0.0)
                if math.isfinite(rn) and rn > 0.0:
                    total += rn
            except Exception:
                continue
        try:
            ex_orders = self.broker.get_open_orders() or []
            for o in ex_orders:
                if not isinstance(o, dict):
                    continue
                if str(o.get("side", "")).upper() != "BUY":
                    continue
                oid = str(o.get("orderId", "") or "").strip()
                if (oid and oid in seen_oids) or str(o.get("clientOrderId") or "") in seen_cids:
                    continue
                px = float(o.get("price", 0.0) or 0.0)
                q = float(o.get("qty", 0.0) or 0.0)
                if math.isfinite(px) and math.isfinite(q) and px > 0.0 and q > 0.0:
                    total += px * q
        except Exception as exc:
            logger.warning("查询交易所活动买单失败，仅统计本地未决预留: %s", exc)
        return total

    def _buy_callbacks(self, exec_date: str, initial_sl: float, cn_name: str, entry_atr: float = 0.0):
        submitted_keys = []

        def submitted(rec):
            order = {
                **rec, "exec_date": exec_date, "initial_sl": initial_sl, "cn_name": cn_name,
                "entry_atr": _sanitize_positive_float(entry_atr),
            }
            old_key = order.pop("replace_key", None)
            if old_key:
                with self._op_lock:
                    index = submitted_keys.index(old_key)
                    self.db.replace_pending_buy_order(old_key, order)
                    submitted_keys[index] = order["client_order_id"]
            else:
                key = self._upsert_pending_buy_order(order)
                if key not in submitted_keys:
                    submitted_keys.append(key)

        def settled(cid):
            with self._op_lock:
                # 已发单或带前档成交的意图留给首次入账事务，只有无成交的明确拒单能立即释放。
                rec = self._get_pending_buy_orders().get(cid, {})
                if rec.get("late_closed_qty") or rec.get("order_id") or rec.get("prior_filled_qty"):
                    return
                self._remove_pending_buy_order(cid)
            if cid in submitted_keys:
                submitted_keys.remove(cid)

        return submitted_keys, submitted, settled

    def _finish_buy_submission(
        self, res, keys, symbol, engine, limit_px, exec_date, initial_sl, cn_name, entry_atr: float = 0.0,
    ):
        """保留最后一档未决量。返回该档实际成交量，待本地建仓成功后再标记已入账。"""
        rem = float(getattr(res, "unresolved_qty", 0.0) or 0.0)
        key = str(getattr(res, "client_order_id", "") or getattr(res, "order_id", "") or (keys[-1] if keys else ""))
        status = str(getattr(res, "order_status", "") or "").upper()
        pending = rem > 0 or status not in ("", "FILLED", "CANCELED", "REJECTED", "EXPIRED")
        # 分档替换后以当前持久化的键为准（二档明确拒绝时回报可能仍指向首档）。
        if keys and not pending and _sanitize_positive_float(res.filled_qty) > 1e-8:
            return keys[-1], None, 0.0  # None 表示终态，首次入账事务负责删除。
        for sk in keys:
            if not pending or sk != key:
                self._remove_pending_buy_order(sk)
        if not pending:
            return "", 0.0, 0.0
        current = self._get_pending_buy_orders().get(key, {})
        limit_px = float(current.get("limit_price") or limit_px)
        reserved = float(getattr(res, "unresolved_notional", 0.0) or round(rem * limit_px, 6))
        filled = float(res.filled_qty or 0.0)
        # 返回值是各档总成交，查单却只返回当前订单累计成交。
        last = getattr(res, "last_order_filled_qty", None)
        if last is not None:
            filled = float(last)
        elif current.get("qty"):
            filled = min(filled, max(0.0, float(current["qty"]) - rem))
        # 末档查单不含前档成交。首次入账成功时在同一事务中清除这部分差额。
        prior_qty = float(res.filled_qty or 0.0) - filled
        prior = {"prior_filled_qty": prior_qty, "prior_fill_price": res.avg_price} if (
            prior_qty > 1e-8 and not current.get("prior_filled_qty")
        ) else {}
        key = self._upsert_pending_buy_order({
            **prior, "symbol": symbol, "engine": engine, "order_id": str(getattr(res, "order_id", "") or ""),
            "client_order_id": key, "qty": rem, "limit_price": limit_px, "reserved_notional": reserved,
            "status": str(getattr(res, "order_status", "") or "UNKNOWN"),
            "exec_date": exec_date, "initial_sl": initial_sl, "cn_name": cn_name,
            "entry_atr": _sanitize_positive_float(current.get("entry_atr")) or _sanitize_positive_float(entry_atr),
        })
        return key, filled, reserved

    def _find_submitted_order(self, sym: str, rec: Dict, side: str) -> Optional[Dict]:
        """发送回报丢失时，先核活动单，再按客户编号查历史（可能已成交或撤销）。"""
        cid = str(rec.get("client_order_id") or "")
        if not cid:
            return None
        try:
            orders = self.broker.get_open_orders(sym) if side == "SELL" else self.broker.get_open_orders()
            for row in orders:
                if (row.get("clientOrderId") == cid and row.get("orderId")
                        and str(row.get("symbol") or "").upper() == sym
                        and str(row.get("side") or "").upper() == side):
                    return row
        except Exception as exc:
            logger.warning("按客户端编号核查%s单 %s(%s) 异常: %s", "买" if side == "BUY" else "卖", sym, cid, exc)
        lookup = getattr(self.broker, "_lookup_order_by_client_id_in_history", None)
        if lookup:
            try:
                row = lookup(cid, since_ms=rec.get("created_ms"))
                if not isinstance(row, dict) or not row.get("orderId"):
                    return None
                ticker = str(row.get("symbol") or sym).upper().replace("-", ".")
                normalized = sym.replace("-", ".")
                if (str(row.get("clientOrderId") or cid) == cid and str(row.get("side") or side).upper() == side
                        and ticker in (normalized, normalized.removesuffix("USDT"), normalized.removesuffix("USDC"),
                                       str(getattr(self.uni_map.get(sym), "yahoo", "")).upper().replace("-", "."))):
                    return row
            except Exception as exc:
                logger.warning("%s 按客户编号查历史失败: %s", sym, exc)
        return None

    def _pending_order_detail(self, oid, rec, row=None, *, cancel=False):
        terminal = ("FILLED", "CANCELED", "EXPIRED", "REJECTED")
        recorded = float(rec.get("recorded_filled_qty") or 0.0)

        def valid_detail(status, qty, px):
            status = str(status or "").strip().upper()
            try:
                qty = float(qty)
            except (TypeError, ValueError, OverflowError):
                return None
            if not status or not math.isfinite(qty) or qty < 0:
                return None
            return status, qty, _sanitize_positive_float(px)

        def parse_detail(item):
            if not isinstance(item, dict):
                return None
            qty = item.get("filledQty")
            if qty in (None, ""):
                qty = item.get("executedQty")
            px = (_sanitize_positive_float(item.get("avgFilledPrice"))
                  or _sanitize_positive_float(item.get("avgPrice")) or item.get("limitPrice"))
            return valid_detail(item.get("status"), qty, px)

        def partial_without_qty(raw, parsed):
            return (isinstance(raw, dict) and str(raw.get("status") or "").strip().upper() == "PARTIALLY_FILLED"
                    and (not parsed or parsed[1] <= 1e-8))

        # 找回订单号后下轮不再查活动单，沿用挂单状态保留无量部分成交的证据。
        raw_row = row
        row = parse_detail(raw_row)
        missing_qty = partial_without_qty(raw_row, row) or (
            rec.get("status") == "PARTIALLY_FILLED" and recorded <= 1e-8
        )

        def confirmed(detail, observed):
            return (detail and detail[0] in terminal and detail[1] >= max(recorded, observed) - 1e-8
                    and (not missing_qty or detail[1] > 1e-8)
                    and (detail[0] != "FILLED" or detail[1] > 0))

        if confirmed(row, 0.0):
            return row
        if cancel and hasattr(self.broker, "_cancel_order"):
            try:
                self.broker._cancel_order(oid)
            except Exception as exc:
                logger.warning("撤销未决单 %s 异常: %s", oid, exc)
        try:
            polled = self.broker._poll_order_detail(oid, timeout_sec=0.5)
            if polled:
                polled = valid_detail(*polled)
                if polled and polled[0] == "PARTIALLY_FILLED" and polled[1] <= 1e-8:
                    missing_qty = True
        except Exception as exc:
            logger.warning("未决单 %s 详情查询失败，回退历史订单: %s", oid, exc)
            polled = None
        hist = None
        lookup = getattr(self.broker, "_lookup_order_in_history", None)
        if lookup and not confirmed(polled, row[1] if row else 0.0):
            try:
                raw_hist = lookup(oid, since_ms=rec.get("created_ms"))
                hist = parse_detail(raw_hist)
                missing_qty = missing_qty or partial_without_qty(raw_hist, hist)
            except Exception as exc:
                logger.warning("未决单 %s 历史查询失败，保留已有观测: %s", oid, exc)

        # 同一订单各来源均为累计量。已入账量只作核销下限，不能当作本轮回报。
        observations = [d for d in (polled, hist, row) if d]
        max_obs_qty = max((q for _, q, _ in observations), default=0.0)
        best_px = next((px for _, q, px in observations if q == max_obs_qty and px > 0), 0.0)
        regressed = False
        for detail in observations:
            status, qty, _ = detail
            if status not in terminal:
                continue
            if confirmed(detail, max_obs_qty):
                return status, qty, best_px
            if qty < max(max_obs_qty, recorded) - 1e-8:
                regressed = True
                logger.warning("未决单 %s 终态 %s 成交量回退，忽略该终态：回报 %s，最大观测 %s，已入账 %s",
                               oid, status, qty, max_obs_qty, recorded)
        if missing_qty:
            status = "PARTIALLY_FILLED"
        elif regressed:
            status = "PARTIALLY_FILLED" if max_obs_qty > 1e-8 else "UNKNOWN"
        elif any(st == "PARTIALLY_FILLED" for st, _, _ in observations):
            status = "PARTIALLY_FILLED"
        else:
            status = next((st for st, _, _ in observations if st not in terminal), "UNKNOWN")
        return status, max_obs_qty, best_px

    def _book_prior_buy(self, key: str, rec: Dict, trade_date: str) -> Dict:
        """调用方持有标的锁和操作锁。末档仍未决时先保护已确认的前档成交。"""
        sym = rec.get("symbol")
        qty = _sanitize_positive_float(rec.get("prior_filled_qty"))
        px = _sanitize_positive_float(rec.get("prior_fill_price"))
        if qty > 1e-8 and px and sym not in self._active_exit_syms:
            try:
                if rec.get("engine") == "CORE" and rec.get("exec_date"):
                    pos = PositionRecord(sym, rec.get("cn_name") or sym, "CORE", qty, px, 0.0, 0.0,
                                         None, px, "MACRO_SHIELD", "", rec["exec_date"])
                    self.db.apply_initial_buy_fill_atomic(
                        pos, key, float(rec.get("recorded_filled_qty") or 0), key, px,
                        self._estimate_leg_fee(px * qty), "CORE 前档确认成交", qty,
                    )
                    self._position_version += 1
                    return self._get_pending_buy_orders().get(key, rec)
                applied = self.db.apply_pending_buy_prior_fill_atomic(
                    key, rec, trade_date, self._estimate_leg_fee(px * qty),
                    getattr(self.uni_map.get(sym), "cn_name", sym),
                )
            except Exception as exc:
                logger.error("%s 前档成交入账失败，保留挂单待对账: %s", sym, exc)
                return rec
            if applied:
                self._position_version += 1
                return self._get_pending_buy_orders()[key]
        return rec

    def _reconcile_pending_buy_orders(self, cancel_if_paused: bool = False) -> Dict[str, Any]:
        """B09/B11: 锁外核对持久化未决买单，清理确定终态并恢复晚到/异常成交至持仓表。"""
        with self._op_lock:
            pending = self._get_pending_buy_orders()
        if not pending:
            return {"resolved": [], "still_pending": []}
        resolved: List[str] = []
        still_pending: List[Dict[str, Any]] = []
        today_str = now_et().strftime("%Y-%m-%d")
        for key, rec in list(pending.items()):
            if key == "_corrupt":
                still_pending.append(rec)
                continue
            oid = str(rec.get("order_id", "") or "").strip()
            sym = str(rec.get("symbol", "") or "").strip().upper()
            row = None
            rejected = (not oid and str(rec.get("status") or "").upper() == "REJECTED"
                        and bool(rec.get("rejected_unsubmitted")))
            if not oid and not rejected:
                row = self._find_submitted_order(sym, rec, "BUY")
                if row:
                    oid = str(row["orderId"])
                    with self._op_lock:
                        if not self.db.patch_pending_buy(key, {"order_id": oid}, expected=rec):
                            continue
                        rec["order_id"] = oid
                elif not rec.get("prior_filled_qty"):
                    still_pending.append(rec)
                    continue
            st_u, fq, apx = ("REJECTED" if rejected else "UNKNOWN"), 0.0, 0.0
            if oid:
                try:
                    st, fq, apx = self._pending_order_detail(oid, rec, row, cancel=cancel_if_paused)
                    st_u = str(st or "").upper()
                except Exception as exc:
                    logger.warning("对账未决买单 %s(%s) 查询异常，保持预留保护: %s", sym, oid, exc)

            # 不与正在记账的开盘线程争抢同一笔成交，也不持全局锁等网络。
            lock = self._symbol_lock(sym)
            if not lock.acquire(blocking=False):
                still_pending.append(rec)
                continue
            try:
                with self._op_lock:
                    current = self._get_pending_buy_orders().get(key)
                    if current != rec:
                        if current:
                            still_pending.append(current)
                        continue
                    recorded = float(rec.get("recorded_filled_qty") or 0.0)
                    # 旧记录收尾后的 qty 仅是预留量，不能当成本档委托量。
                    leg_qty = _sanitize_positive_float(rec.get("leg_qty"))
                    if "leg_qty" not in rec:
                        qty = _sanitize_positive_float(rec.get("qty"))
                        if recorded > 0 and qty > 0:
                            leg_qty = float(Decimal(str(recorded)) + Decimal(str(qty)))
                            logger.warning("%s 旧买单按已登记量与预留量重建原委托 %s", sym, leg_qty)
                        elif recorded == 0 and rec.get("status") in ("SUBMITTING", "NEW"):
                            leg_qty = qty
                        else:
                            logger.warning("%s 旧买单原委托量不明，保留回报", sym)
                        if leg_qty:
                            if not self.db.patch_pending_buy(key, {"leg_qty": leg_qty}, expected=rec):
                                still_pending.append(rec)
                                continue
                            rec["leg_qty"] = leg_qty
                    if leg_qty:
                        fq = _normalize_buy_fill(sym, fq, leg_qty)
                    recorded_d = Decimal(str(recorded))
                    cumulative_d = Decimal(str(fq))
                    partial = (st_u not in ("FILLED", "CANCELED", "REJECTED", "EXPIRED")
                               and cumulative_d.is_finite() and cumulative_d - recorded_d > Decimal("1e-12"))
                    if (not partial and st_u not in ("FILLED", "CANCELED", "REJECTED", "EXPIRED")
                            or not math.isfinite(float(fq)) or float(fq) < recorded - 1e-8
                            or (st_u == "FILLED" and not fq)):
                        rec = self._book_prior_buy(key, rec, today_str)
                        status = st_u or "UNKNOWN"
                        if self.db.patch_pending_buy(key, {"status": status}, expected=rec):
                            still_pending.append({**rec, "status": status})
                        continue
                    prior_qty = float(rec.get("prior_filled_qty") or 0.0)
                    delta_d = Decimal(str(prior_qty)) + cumulative_d - recorded_d
                    if delta_d > Decimal("1e-12"):
                        delta_fq = float(delta_d)
                        fill_px = float(apx or 0.0) if apx and apx > 0 else float(rec.get("limit_price") or 0.0)
                        if prior_qty > 0 and float(fq) == 0:
                            fill_px = rec["prior_fill_price"]
                        elif prior_qty:
                            fill_px += (rec["prior_fill_price"] - fill_px) * prior_qty / delta_fq
                        if not math.isfinite(fill_px) or fill_px <= 0:
                            still_pending.append(rec)
                            continue
                        if sym in self._active_exit_syms:
                            still_pending.append(rec)
                            continue
                        applied = self.db.apply_pending_buy_fill_atomic(
                            key, rec, float(fq), fill_px, today_str, self._estimate_leg_fee(fill_px * delta_fq),
                            getattr(self.uni_map.get(sym), "cn_name", sym), partial=partial,
                        )
                        if not applied:
                            logger.warning("%s 买单 %s 增量 %s 未入账，保留未决待复查", sym, key, delta_d)
                            still_pending.append(rec)
                            continue
                        self._position_version += 1
                        if partial:
                            still_pending.append(self._get_pending_buy_orders()[key])
                            continue
                    elif not self.db.patch_pending_buy(key, None, expected=rec):
                        continue
                    resolved.append(key)
            finally:
                lock.release()
        return {"resolved": resolved, "still_pending": still_pending}

    def _can_submit_earn_op(self, expected_op_id: str, dry_run: bool = False) -> bool:
        """B11: Simple Earn POST 真正发送前的最终短锁门禁（防预检读钱包期间被 /pause、熔断或流水降级抢占）。"""
        with self._op_lock:
            if not self._is_simple_earn_auto_sweep_active(dry_run=dry_run):
                return False
            if self.mode != "paper" and self.db.get_state("flow_sync_degraded", "0") == "1":
                return False
            cur = self._get_pending_earn_op()
            if cur is None or str(cur.get("op_id", "") or "") != str(expected_op_id or ""):
                return False
            return True

    def _can_submit_new_buy(self, settled_key: Optional[str] = None) -> bool:
        """B01/B09/B11: 下单前最终短锁门禁（防中途被 /pause、/flatten、熔断、流水/快照降级、生息在途或未决买单抢占）。"""
        with self._op_lock:
            if self.db.is_paused():
                return False
            if self.db.get_state("breaker_latched", "0") == "1":
                return False
            if self._get_pending_earn_op() is not None:
                return False
            if self.mode != "paper" and self.db.get_state("flow_sync_degraded", "0") == "1":
                return False
            if self.db.get_state("nav_snapshot_degraded", "0") == "1":
                return False
            # 仅本次换档允许保留已终态的首档，其余未决委托仍须拦截。
            pending = self._get_pending_buy_orders()
            if settled_key:
                pending.pop(settled_key, None)
            if pending or self._get_pending_sell_orders():
                return False
            return True

    def _call_open_position_with_budget(
        self,
        *,
        symbol: str,
        engine: str,
        qty: float,
        initial_sl: float,
        spec: ContractSpec,
        entry_slippage_pct: float,
        retry_slippage_pct: float,
        pull_tp_r: float,
        sl_working_type: str,
        sl_price_protect: bool,
        max_notional_budget: Optional[float] = None,
        max_cash_budget: Optional[float] = None,
        pre_submit_check=None,
        on_order_submitted=None,
        on_order_settled=None,
    ):
        """B09/B11: 预先按签名过滤可选参数仅调用一次，严禁捕获 TypeError 后二次重发买单。"""
        fn = self.broker.open_position_with_protection
        kwargs = {
            "symbol": symbol,
            "engine": engine,
            "qty": qty,
            "initial_sl": initial_sl,
            "spec": spec,
            "entry_slippage_pct": entry_slippage_pct,
            "retry_slippage_pct": retry_slippage_pct,
            "pull_tp_r": pull_tp_r,
            "sl_working_type": sl_working_type,
            "sl_price_protect": sl_price_protect,
        }
        try:
            sig = inspect.signature(fn)
            params = sig.parameters
            has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            if has_varkw or "max_notional_budget" in params:
                kwargs["max_notional_budget"] = max_notional_budget
            if has_varkw or "max_cash_budget" in params:
                kwargs["max_cash_budget"] = max_cash_budget
            if has_varkw or "pre_submit_check" in params:
                kwargs["pre_submit_check"] = pre_submit_check
            if has_varkw or "on_order_submitted" in params:
                kwargs["on_order_submitted"] = on_order_submitted
            if has_varkw or "on_order_settled" in params:
                kwargs["on_order_settled"] = on_order_settled
        except (ValueError, TypeError):
            if isinstance(self.broker, BinanceEquitySpotAdapter):
                raise  # 无法核实签名时，禁止绕开美股意图登记直接发送。
        return fn(**kwargs)

    def _bump_position_version(self) -> None:
        with self._op_lock:
            self._position_version += 1

    def _equity_quote_asset(self) -> str:
        """B16: 股票现货独立计价资产（equity_spot 载体强约束为 USDC，拒绝错配为 USDT 等非美股计价币）。"""
        val = str((self.settings.get("execution") or {}).get("equity_quote_asset", "USDC") or "USDC").strip().upper()
        if not getattr(self.broker, "supports_native_stop_loss", True):
            if val != "USDC":
                raise ValueError(f"equity_spot 载体仅支持 USDC 计价，禁止配置 equity_quote_asset={val!r}")
            return "USDC"
        return val

    def _is_nav_trusted_for_risk(self, nav_st) -> bool:
        """B01: 统一新增风险准入闸门——仅当净值快照、外部流水均可信且无在途生息操作时放行新增买入。"""
        if nav_st is None:
            return False
        if not bool(getattr(nav_st, "allow_new_risk", True)):
            return False
        if bool(getattr(nav_st, "snapshot_untrusted", False)):
            return False
        if self.mode != "paper" and bool(getattr(nav_st, "flow_sync_degraded", False)):
            return False
        if self._get_pending_earn_op() is not None:
            return False
        return True

    @staticmethod
    def _dec_money(val: Union[Decimal, float, str], rounding: str = ROUND_DOWN) -> Decimal:
        """B24: 统一十进制金额量化，避免上游 float round 再交适配器取整导致 1 分偏移。"""
        if isinstance(val, Decimal):
            if not val.is_finite():
                raise ValueError(f"非有限金额: {val!r}")
            return val.quantize(Decimal("0.01"), rounding=rounding)
        if isinstance(val, str):
            d = Decimal(val.strip())
            if not d.is_finite():
                raise ValueError(f"非有限金额: {val!r}")
            return d.quantize(Decimal("0.01"), rounding=rounding)
        f = float(val)
        if not math.isfinite(f):
            raise ValueError(f"非有限金额: {val!r}")
        return Decimal(str(f)).quantize(Decimal("0.01"), rounding=rounding)

    def _resolve_risk_throttle(self, nav_st, allow_state_mutation: bool = True) -> Tuple[float, float, str]:
        """H1_US + P1-7 + B02: 按实时 NAV 回撤与重启试运行状态计算乘数；不可信快照或只读查询严禁修改试运行状态。"""
        prob_active = self.db.get_state("resume_probation_active", "0") == "1"
        untrusted = bool(
            getattr(nav_st, "snapshot_untrusted", False)
            or getattr(nav_st, "flow_sync_degraded", False)
            or getattr(nav_st, "earn_in_flight", False)
        )
        if prob_active and allow_state_mutation and (not untrusted):
            anchor = float(self.db.get_state("resume_probation_anchor_nav", "0") or 0.0)
            if anchor > 0 and nav_st.nav >= anchor * 1.10:
                self.db.set_state("resume_probation_active", "0")
                prob_active = False
                self.notifier.send_message(
                    f"🎉 <b>[{self.strategy.name} 重启试运行期满]</b>\n"
                    f"净值 NAV 已从 {anchor:.4f} 修复至 <b>{nav_st.nav:.4f}</b>（+10%），已自动恢复标准风险档位。"
                )
        t_cfg = (self.settings.get("capital") or {}).get("dd_throttle")
        return compute_dd_throttle_multipliers(
            dd_pct=float(nav_st.dd_pct),
            throttle_cfg=t_cfg,
            default_d1=0.15,
            default_d2=0.22,
            default_c1=0.75,
            default_c2=0.50,
            probation_active=prob_active,
        )

    def _tighten_satellites_on_breaker(self) -> List[str]:
        """P1-7: 熔断锁存时收紧存量美股卫星止损至 max(cur_sl, last_px*0.97)，防止卫星裸奔继续扩亏。"""
        tightened: List[str] = []
        for sym, pos in self.db.get_open_positions().items():
            if pos.engine == "CORE" or pos.cur_sl <= 0:
                continue
            try:
                px = self.broker.get_last_price(sym)
            except Exception:
                px = pos.entry_price
            if px <= 0:
                continue
            new_sl = max(pos.cur_sl, px * 0.97)
            if new_sl > pos.cur_sl + 1e-6:
                with self._op_lock:
                    fresh = self.db.get_open_positions().get(sym)
                    if fresh and fresh.engine == pos.engine and new_sl > fresh.cur_sl + 1e-6:
                        fresh.cur_sl = new_sl
                        self.db.update_open_position(fresh)
                        tightened.append(f"{sym}→{new_sl:.2f}")
        return tightened

    def _sync_clock_offset(self) -> None:
        """P3-3: 将交易所服务器时钟偏移同步到美东日历判定。"""
        try:
            off = int(getattr(self.broker, "_time_offset_ms", 0) or 0)
            set_clock_offset_ms(off)
        except Exception:
            pass

    def _check_probation_relatch(
        self, nav_st, today_str: str, dry_run: bool = False, *, advice_state: Optional[Dict] = None,
    ) -> bool:
        """4.3 + B02: 重启试运行期内若可信 NAV 较重启锚点再跌 >= 15%，立即重新锁存熔断；不可信快照严禁触发。"""
        with self._op_lock:
            if bool(
                getattr(nav_st, "snapshot_untrusted", False)
                or getattr(nav_st, "flow_sync_degraded", False)
                or getattr(nav_st, "earn_in_flight", False)
            ):
                return False
            if self.db.get_state("resume_probation_active", "0") != "1":
                return False
            if self.db.get_state("breaker_latched", "0") == "1":
                return False
            anchor = float(self.db.get_state("resume_probation_anchor_nav", "0") or 0.0)
            if anchor <= 0 or nav_st.nav <= 0 or nav_st.nav > anchor * 0.85:
                return False
            if dry_run:
                return True
            now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            self.db.set_paused(True)
            self.db.set_state("breaker_latched", "1")
            self.db.set_state("breaker_latched_at_utc", now_utc)
            self.db.set_states_atomic({"breaker_core_done": "0", "breaker_core_target_qty": ""})
            self.db.save_nav_state_atomic(
                shares=nav_st.shares,
                peak_nav=nav_st.nav,
                net_principal=nav_st.net_principal,
                last_equity=nav_st.real_equity,
                peak_equity=nav_st.real_equity,
                extra_state={"resume_probation_active": "0"},
            )
        core_act = self._ensure_breaker_core_liquidated(today_str, dry_run=False)
        if advice_state is not None:
            self._capture_breaker_advice(advice_state, core_act)
        tightened = self._tighten_satellites_on_breaker()
        tight_txt = f"\n卫星止损收紧: {', '.join(tightened)}" if tightened else ""
        self.notifier.send_message(
            f"🛑 <b>[{self.strategy.name} 试运行期二次熔断已锁存]</b>\n"
            f"试运行期净值从重启锚点 {anchor:.4f} 跌至 <b>{nav_st.nav:.4f}</b>（触及 -15% 红线），已立即重新锁存暂停新开仓。\n"
            f"QQQ 核心仓联动: {html.escape(str(core_act))}{tight_txt}"
        )
        return True

    def _sync_tracked_positions_to_broker(
        self,
        open_pos: Optional[Dict[str, PositionRecord]] = None,
    ) -> Dict[str, PositionRecord]:
        """P0-ENG-1: 将本地在途 OPEN 持仓（含季度换血调出池的存量股）注册到适配器，保障盯市估值与对账不丢仓。"""
        pos_map = open_pos if open_pos is not None else self.db.get_open_positions()
        reg_fn = getattr(self.broker, "register_tracked_positions", None)
        if callable(reg_fn):
            reg_fn(pos_map)
        return pos_map

    def _build_fetch_universe_with_open_positions(
        self,
        open_pos: Optional[Dict[str, PositionRecord]] = None,
    ) -> List[SymbolConfig]:
        """P0-ENG-1: 收盘拉取日线时自动纳入已调出 universe_34.yaml 但仍未平仓的存量卫星股，仅供移损/退出评估。"""
        pos_map = self._sync_tracked_positions_to_broker(open_pos)
        fetch_uni = list(self.universe)
        known = {u.symbol.upper() for u in fetch_uni}
        for sym, pos in pos_map.items():
            s_up = sym.strip().upper()
            if s_up in known or pos.status != "OPEN" or pos.engine == "CORE":
                continue
            if s_up == "BRKBUSDT":
                yahoo_t = "BRK-B"
            elif s_up.endswith("USDT"):
                yahoo_t = s_up[:-4].replace(".", "-")
            else:
                yahoo_t = s_up.replace(".", "-")
            fetch_uni.append(
                SymbolConfig(
                    symbol=s_up,
                    yahoo=yahoo_t,
                    stooq=f"{yahoo_t.lower()}.us",
                    cn_name=pos.cn_name or s_up,
                    category="tech_us",
                )
            )
            known.add(s_up)
        return fetch_uni

    def _query_recent_exit_fill(self, sym: str, since_ms: int, direction: int, expected_qty: float):
        """P1-ENG-3: 兼容真适配器 expected_qty 多单聚合与单测 3 参 Mock Broker。"""
        try:
            return self.broker.get_recent_exit_fill(sym, since_ms, direction=direction, expected_qty=expected_qty)
        except TypeError:
            return self.broker.get_recent_exit_fill(sym, since_ms, direction=direction)

    def run_daily_rebalance_check(self, sibling_db_path: Optional[str] = None, force: bool = False) -> Dict:
        """4.4/P2-2: 每日跨赛道 65/35 偏离度检查，兄弟库读取失败时明确告警（禁止静默）。"""
        today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if (not force) and self.db.get_state("last_rebalance_check_utc_date", "") == today_utc:
            return {"skipped_duplicate": True, "date": today_utc}
        self._sync_tracked_positions_to_broker()
        acc = self.broker.get_account_snapshot()
        us_eq = float(acc.total_margin_balance)
        sib_path = sibling_db_path or str(BOT_DIR / "data_crypto" / "sop_crypto.db")
        cr_eq, err = read_latest_equity_from_db_with_status(sib_path)
        self.db.set_state("last_rebalance_check_utc_date", today_utc)
        if cr_eq is None:
            self.db.set_state("rebalance_sibling_error", err or "unknown")
            if force or self.db.get_state("last_rebalance_err_alert_date", "") != today_utc:
                self.db.set_state("last_rebalance_err_alert_date", today_utc)
                self.notifier.send_message(
                    f"⚠️ <b>[{self.strategy.name} 跨赛道再平衡巡检异常]</b>\n"
                    f"无法读取加密子账号账本净值：{html.escape(str(err))}\n"
                    f"请检查容器只读挂载，或手动发送 <code>/rebalance 加密净值U</code> 核对。"
                )
            return {"error": err, "us_equity": us_eq}
        self.db.set_state("rebalance_sibling_error", "")
        res_rb = evaluate_cross_account_rebalance(us_eq, cr_eq)
        if res_rb.get("needs_rebalance"):
            self.db.set_state(
                "last_rebalance_alert_json",
                json.dumps({"ts_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **res_rb}, ensure_ascii=False),
            )
            self.notifier.send_message(format_rebalance_card(res_rb))
        return res_rb

    def _prefetch_passive_yield_outside_lock(self):
        """P0-1 + B21: 在锁外按统一独立派息游标预取生息流水，携带真实覆盖区间防止故障后漏补。"""
        if self.mode == "paper" or not hasattr(self.broker, "get_passive_yield_records"):
            return None
        now_ms = int(time.time() * 1000)
        since_ms = compute_passive_yield_since_ms(self.db, now_ms)
        try:
            rows = self.broker.get_passive_yield_records(start_time_ms=since_ms) or []
            cov_end = (
                int(self.broker.get_last_yield_covered_end_ms() or 0)
                if hasattr(self.broker, "get_last_yield_covered_end_ms")
                else 0
            )
            fetch_end_ms = cov_end if cov_end > 0 else int(time.time() * 1000)
            return (rows, None, since_ms, fetch_end_ms)
        except Exception as exc:
            return ([], exc, since_ms, now_ms)

    def _sync_nav_status(
        self,
        notify_flows: bool = True,
        sync_passive_yield: bool = True,
        prefetched_yield=None,
    ):
        self._sync_tracked_positions_to_broker()
        cap = float(self.settings.get("capital", {}).get("capital_cap_usdt", 0.0))
        return sync_capital_and_nav(
            db=self.db,
            broker=self.broker,
            notifier=self.notifier,
            mode=self.mode,
            strategy_label=self.strategy.name,
            capital_cap_usdt=cap,
            max_dd_breaker_pct=self._max_dd_breaker_pct(),
            notify_flows=notify_flows,
            sync_passive_yield=sync_passive_yield,
            prefetched_yield=prefetched_yield,
        )

    def _get_cached_contract_specs(self, symbols: List[str], ttl_sec: float = 3600.0) -> Dict[str, ContractSpec]:
        """缓存合约规格（默认 1 小时），避免 15 秒止损守护高频全量拉取 exchangeInfo。"""
        now_ts = time.time()
        missing = [s for s in symbols if s not in self._specs_cache]
        if missing or (now_ts - self._specs_cache_ts) >= ttl_sec or not self._specs_cache:
            fresh = self.broker.get_contract_specs(symbols)
            if isinstance(fresh, dict):
                self._specs_cache.update(fresh)
                self._specs_cache_ts = now_ts
        return {s: self._specs_cache[s] for s in symbols if s in self._specs_cache}

    def _max_dd_breaker_pct(self) -> float:
        return float(self.settings.get("capital", {}).get("max_dd_breaker_pct", 0.35))

    def _is_core_sweep_active(self) -> bool:
        """核卫闲钱扫入仅在 0% 资金费率普通美股现货（无原生服务端止损载体）启用。"""
        return bool(self.core_cfg.get("enabled", False)) and (
            not getattr(self.broker, "supports_native_stop_loss", True)
        )

    def _is_simple_earn_auto_sweep_active(self, dry_run: bool = False) -> bool:
        """美股现货 Simple Earn 活期全自动申购/赎回仅在 equity_spot + live + 严格布尔开启 + 资产与股票计价币一致 + 未暂停/未熔断 + 权限通过时生效。"""
        if dry_run or self.mode != "live":
            return False
        if getattr(self.broker, "supports_native_stop_loss", True):
            return False
        if self.earn_sweep_cfg.get("enabled") is not True:
            return False
        if not self._earn_api_perm_ok:
            return False
        earn_asset = str(self.earn_sweep_cfg.get("asset", "USDC") or "USDC").strip().upper()
        if earn_asset != self._equity_quote_asset():
            return False
        if self.db.is_paused() or self.db.get_state("breaker_latched", "0") == "1":
            return False
        return True

    def _get_pending_earn_op(self) -> Optional[Dict]:
        raw = str(self.db.get_state("simple_earn_pending_op_json", "") or "").strip()
        if not raw:
            return None
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except Exception:
            return {"status": "UNKNOWN_PENDING", "raw": raw}

    def _write_states_atomic(self, kv: Dict[str, str]) -> None:
        if hasattr(self.db, "set_states_atomic"):
            self.db.set_states_atomic(kv)
        else:
            for k, v in kv.items():
                self.db.set_state(k, v)

    def _next_earn_epoch(self) -> str:
        cur = int(self.db.get_state("simple_earn_op_epoch", "0") or 0)
        return str(cur + 1)

    def _set_pending_earn_op(self, op: Optional[Dict], extra_kv: Optional[Dict[str, str]] = None) -> None:
        """B03/B23: 原子更新在途操作并单调递增 simple_earn_op_epoch，供净值同步校验跨钱包撕裂读。"""
        kv: Dict[str, str] = {
            "simple_earn_pending_op_json": "" if op is None else json.dumps(op, ensure_ascii=False),
            "simple_earn_op_epoch": self._next_earn_epoch(),
        }
        if extra_kv:
            kv.update(extra_kv)
        self._write_states_atomic(kv)

    def _cas_update_pending_earn_op(
        self,
        expected_op_id: str,
        new_op: Optional[Dict],
        extra_kv: Optional[Dict[str, str]] = None,
    ) -> bool:
        """B05/B23: 按本地唯一 op_id 原子更新/清除在途记录（拒绝空 expected_op_id 覆盖已有 op_id）。"""
        with self._op_lock:
            cur = self._get_pending_earn_op()
            if cur is None:
                return False
            cur_id = str(cur.get("op_id", "") or "")
            if cur_id and ((not expected_op_id) or cur_id != expected_op_id):
                logger.warning("Simple Earn CAS 跳过过期或空 op_id 写入: expected=%r, current=%r", expected_op_id, cur_id)
                return False
            if (not cur_id) and expected_op_id:
                logger.warning("Simple Earn CAS 跳过不匹配写入: expected=%r, current=''", expected_op_id)
                return False
            self._set_pending_earn_op(new_op, extra_kv=extra_kv)
            return True

    def _get_daily_redeemed_amount(self, exec_date: str) -> Decimal:
        raw = str(self.db.get_state("simple_earn_daily_redeemed_json", "") or "").strip()
        if not raw:
            return Decimal("0")
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and str(obj.get("date", "")) == str(exec_date):
                return self._dec_money(obj.get("amount", "0"), ROUND_DOWN)
        except Exception:
            pass
        return Decimal("0")

    def _build_consumed_biz_ids_json(self, biz_id: str) -> Optional[str]:
        bid = str(biz_id or "").strip()
        if not bid:
            return None
        raw = str(self.db.get_state("simple_earn_consumed_biz_ids_json", "") or "").strip()
        arr: List[str] = []
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    arr = [str(x).strip() for x in parsed if str(x).strip()]
            except Exception:
                arr = []
        if bid not in arr:
            arr.append(bid)
            if len(arr) > 200:
                arr = arr[-200:]
        return json.dumps(arr, ensure_ascii=False)

    def _finalize_pending_earn_op(
        self,
        op_id: str,
        *,
        biz_id: str = "",
        rev_cd_sec: float = 0.0,
        record_redeem_amt_d: Optional[Decimal] = None,
        exec_date: str = "",
        settled_funding: Optional[float] = None,
        settled_earn: Optional[float] = None,
        settled_op_meta: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """B03/B23/B10: 在单事务中原子完成清除 pending + 记录已消费 biz_id + 持久化反向冷却 + 日累额 + 结案可信基线 + epoch 递增。"""
        with self._op_lock:
            now_ms = int(time.time() * 1000)
            extra_kv: Dict[str, str] = {}
            c_json = self._build_consumed_biz_ids_json(biz_id)
            if c_json is not None:
                extra_kv["simple_earn_consumed_biz_ids_json"] = c_json
            cd = max(0.0, float(rev_cd_sec or 0.0))
            if cd > 0.0:
                extra_kv["simple_earn_reverse_cooldown_until_ms"] = str(now_ms + int(cd * 1000))
            if record_redeem_amt_d is not None and record_redeem_amt_d > Decimal("0") and exec_date:
                prev_d = self._get_daily_redeemed_amount(exec_date)
                tot_d = prev_d + record_redeem_amt_d
                extra_kv["simple_earn_daily_redeemed_json"] = json.dumps(
                    {"date": str(exec_date), "amount": f"{tot_d:.2f}"}, ensure_ascii=False
                )
            if settled_funding is not None and settled_earn is not None:
                sf = max(0.0, float(settled_funding))
                se = max(0.0, float(settled_earn))
                prev_notional = 0.0
                prev_open_cnt = 0
                raw_prev_base = str(self.db.get_state("trusted_cash_baseline_json", "") or "").strip()
                if raw_prev_base:
                    try:
                        pb = json.loads(raw_prev_base)
                        if isinstance(pb, dict):
                            prev_notional = max(0.0, float(pb.get("notional", 0.0) or 0.0))
                            prev_open_cnt = int(pb.get("open_positions_count", 0) or 0)
                    except Exception:
                        pass
                extra_kv["trusted_cash_baseline_json"] = json.dumps(
                    {
                        "earn": round(se, 6),
                        "wallet": round(sf, 6),
                        "unsettled": 0.0,
                        "notional": round(prev_notional, 6),
                        "total_equity": round(sf + se + prev_notional, 6),
                        "open_positions_count": prev_open_cnt,
                        "updated_ms": now_ms,
                    },
                    ensure_ascii=False,
                )
                if isinstance(settled_op_meta, dict):
                    extra_kv["simple_earn_last_settled_json"] = json.dumps(
                        {
                            "op_type": str(settled_op_meta.get("op_type", "")).upper(),
                            "amount": float(settled_op_meta.get("amount", 0.0) or 0.0),
                            "baseline_funding": float(settled_op_meta.get("baseline_funding", 0.0) or 0.0),
                            "baseline_earn": float(settled_op_meta.get("baseline_earn", 0.0) or 0.0),
                            "settled_funding": round(sf, 6),
                            "settled_earn": round(se, 6),
                            "settled_ms": now_ms,
                        },
                        ensure_ascii=False,
                    )
            ok = self._cas_update_pending_earn_op(op_id, None, extra_kv=extra_kv)
            if ok:
                if cd > 0.0:
                    self._last_earn_redeem_monotonic = time.monotonic()
                if settled_funding is not None and settled_earn is not None:
                    sync_fn = getattr(self.broker, "sync_trusted_cash_baseline", None)
                    if callable(sync_fn):
                        try:
                            sync_fn(wallet_cash=float(settled_funding), earn_cash=float(settled_earn))
                        except Exception:
                            pass
            return ok

    def _get_consumed_earn_biz_ids(self) -> set:
        raw = str(self.db.get_state("simple_earn_consumed_biz_ids_json", "") or "").strip()
        if not raw:
            return set()
        try:
            arr = json.loads(raw)
            return {str(x).strip() for x in arr if str(x).strip()} if isinstance(arr, list) else set()
        except Exception:
            return set()

    def _record_consumed_earn_biz_id(self, biz_id: str) -> None:
        bid = str(biz_id or "").strip()
        if not bid:
            return
        with self._op_lock:
            raw = str(self.db.get_state("simple_earn_consumed_biz_ids_json", "") or "").strip()
            arr: List[str] = []
            if raw:
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, list):
                        arr = [str(x).strip() for x in parsed if str(x).strip()]
                except Exception:
                    arr = []
            if bid not in arr:
                arr.append(bid)
                if len(arr) > 200:
                    arr = arr[-200:]
                self.db.set_state("simple_earn_consumed_biz_ids_json", json.dumps(arr, ensure_ascii=False))

    def _set_earn_reverse_cooldown(self, rev_cd_sec: float) -> None:
        """B23: 持久化赎回后反向申购冷却截止时刻，并同步更新进程内单调时钟。"""
        cd = max(0.0, float(rev_cd_sec or 0.0))
        self._last_earn_redeem_monotonic = time.monotonic()
        if cd > 0.0:
            until_ms = int(time.time() * 1000) + int(cd * 1000)
            with self._op_lock:
                self.db.set_state("simple_earn_reverse_cooldown_until_ms", str(until_ms))

    def _is_earn_reverse_cooldown_active(self, rev_cd_sec: float) -> bool:
        """B23: 同时校验持久化冷却截止时刻（跨重启有效）与进程内单调时钟。"""
        cd = max(0.0, float(rev_cd_sec or 0.0))
        if cd <= 0.0:
            return False
        if self._last_earn_redeem_monotonic > 0.0 and (time.monotonic() - self._last_earn_redeem_monotonic) < cd:
            return True
        until_ms = int(self.db.get_state("simple_earn_reverse_cooldown_until_ms", "0") or 0)
        if until_ms > 0 and int(time.time() * 1000) < until_ms:
            return True
        return False

    def _verify_earn_op_balance_converged(self, pending: Dict) -> Tuple[bool, Dict]:
        """B03: 核验双侧 Funding/Earn 真实余额均已收敛且资金守恒（防止历史终态早到导致重复赎回或双算假峰值）。"""
        op_type = str(pending.get("op_type", "")).upper()
        asset = str(pending.get("asset", "USDC")).upper()
        pid = str(pending.get("product_id", "") or "").strip() or None
        try:
            amt_d = self._dec_money(pending.get("amount_str") or pending.get("amount", 0.0), ROUND_DOWN)
            base_f = Decimal(str(pending.get("baseline_funding_str", pending.get("baseline_funding", 0.0))))
            base_e = Decimal(str(pending.get("baseline_earn_str", pending.get("baseline_earn", 0.0))))
        except Exception as exc:
            return False, {"reason": f"invalid_baseline:{exc}"}
        if amt_d <= Decimal("0"):
            return False, {"reason": "zero_amount"}
        try:
            cur_f = Decimal(str(self.broker.get_funding_asset_free(asset)))
            try:
                cur_e = Decimal(str(self.broker.get_simple_earn_flexible_balance(asset, product_id=pid)))
            except TypeError:
                cur_e = Decimal(str(self.broker.get_simple_earn_flexible_balance(asset)))
        except Exception as exc:
            return False, {"reason": f"balance_read_error:{exc}"}

        tol_strict = Decimal("0.02")
        tol_interest = max(Decimal("0.05"), amt_d * Decimal("0.002"))
        delta_f = cur_f - base_f
        delta_e = cur_e - base_e
        total_delta = (cur_f + cur_e) - (base_f + base_e)
        info = {
            "cur_funding": float(cur_f),
            "cur_earn": float(cur_e),
            "delta_funding": float(delta_f),
            "delta_earn": float(delta_e),
            "total_delta": float(total_delta),
        }
        # B03: 双向有界校验（既防少到账，也防 100 变 200 的异额或跨操作污染被误判收敛）
        if op_type == "REDEEM":
            funding_ok = abs(delta_f - amt_d) <= tol_strict
            earn_ok = abs(delta_e + amt_d) <= tol_interest
            conserved_ok = abs(total_delta) <= tol_interest
            return bool(funding_ok and earn_ok and conserved_ok), info
        if op_type == "SUBSCRIBE":
            funding_ok = abs(delta_f + amt_d) <= tol_strict
            earn_ok = abs(delta_e - amt_d) <= tol_interest
            conserved_ok = abs(total_delta) <= tol_interest
            return bool(funding_ok and earn_ok and conserved_ok), info
        return False, {"reason": f"unknown_op_type:{op_type}"}

    def _reconcile_pending_earn_op(self) -> bool:
        """锁外对账在途 Simple Earn 申购/赎回（B03/B05/B06/B23）：严守 op_id CAS、发送中防抢先结案、双侧余额收敛后才解冻。"""
        with self._op_lock:
            pending = self._get_pending_earn_op()
        if not pending:
            return True
        now_ms = int(time.time() * 1000)
        created_ms = int(pending.get("created_ms", 0) or 0)
        op_id = str(pending.get("op_id", "") or "")
        op_type = str(pending.get("op_type", "")).upper()
        biz_id = str(pending.get("biz_id", "") or "").strip()
        asset = str(pending.get("asset", "USDC")).upper()
        pid = str(pending.get("product_id", "") or "").strip() or None
        state = str(pending.get("status", "") or "").upper()
        rev_cd = max(0.0, float(self.earn_sweep_cfg.get("reverse_cooldown_sec", 1800.0) or 0.0))

        # B05: 正在执行 HTTP POST 的发送中窗口内（60s），禁止无号对账抢先结案
        if bool(pending.get("sending", False)) and (now_ms - created_ms) < 60_000:
            return False

        # B06: 超时未决超过 30 分钟绝不自动放行，保持仅减仓并节流告警
        if created_ms > 0 and (now_ms - created_ms) > 1800_000:
            last_esc = int(self.db.get_state("simple_earn_pending_escalated_ms", "0") or 0)
            if (now_ms - last_esc) >= 3600_000:
                self.db.set_state("simple_earn_pending_escalated_ms", str(now_ms))
                try:
                    self.notifier.send_message(
                        f"🚨 <b>[Simple Earn 在途操作超时未收敛]</b> {op_type} {pending.get('amount')} {asset}\n"
                        f"状态={html.escape(state)} | biz_id={html.escape(biz_id or '无')} | 已挂起 {(now_ms - created_ms)//60000} 分钟。\n"
                        f"系统已锁定新增买入并冻结峰值/熔断，切勿盲目重试，请先核查币安官方申赎历史与 Funding/Earn 余额！"
                    )
                except Exception:
                    pass

        # 若此前已见到官方终态，直接复核双侧余额是否已收敛
        if state == "HIST_DONE_WAIT_BALANCE":
            if not biz_id:
                return False
            conv_ok, conv_info = self._verify_earn_op_balance_converged(pending)
            if conv_ok:
                amt_rec = self._dec_money(pending.get("amount_str") or pending.get("amount", 0.0), ROUND_DOWN) if op_type == "REDEEM" else None
                if self._finalize_pending_earn_op(
                    op_id,
                    biz_id=biz_id,
                    rev_cd_sec=(rev_cd if op_type == "REDEEM" else 0.0),
                    record_redeem_amt_d=amt_rec,
                    exec_date=str(pending.get("exec_date", "") or now_et().strftime("%Y-%m-%d")),
                    settled_funding=conv_info.get("cur_funding"),
                    settled_earn=conv_info.get("cur_earn"),
                    settled_op_meta=pending,
                ):
                    try:
                        self.db.log_audit("SIMPLE_EARN_CONVERGED", asset, pending, conv_info)
                    except Exception:
                        pass
                    return True
            return False

        exp_amt = pending.get("amount_str") or pending.get("amount")
        query = dict(asset=asset, product_id=pid, start_time_ms=max(0, created_ms - (60000 if biz_id else 5000)))
        checks = dict(expected_amount=exp_amt, expected_wallet="FUNDING")
        if not biz_id:
            checks["exclude_biz_ids"] = self._get_consumed_earn_biz_ids()
        try:
            try:
                st = self.broker.get_simple_earn_op_status(op_type, biz_id, **query, **checks)
            except TypeError:
                # 仅兼容旧接口替身，真实适配器异常时不得降级到宽松查询。
                if isinstance(self.broker, BinanceEquitySpotAdapter):
                    raise
                st = self.broker.get_simple_earn_op_status(op_type, biz_id, **query)
        except Exception as exc:
            logger.warning("查询 Simple Earn 在途单 %s(%s) 终态失败，维持冻结保护: %s", op_type, biz_id, exc)
            return False

        if str(st.get("status", "")).upper() == "AMBIGUOUS":
            logger.warning("无号在途 Simple Earn 对账命中多条歧义记录(%s)，保持冻结等待人工核查", st)
            return False

        if st.get("terminal"):
            found_bid = str(st.get("biz_id", "") or biz_id).strip()
            if not found_bid:
                return False
            if st.get("ok"):
                # 核对历史记录币种/钱包/金额
                rec = st.get("record") or {}
                w_key = "sourceAccount" if op_type == "SUBSCRIBE" else "destAccount"
                r_w = str(rec.get(w_key, "") or "").strip().upper()
                if r_w and r_w not in ("FUND", "FUNDING"):
                    logger.error("Simple Earn 历史钱包不匹配(%s=%s)，保持冻结待人工核查", w_key, r_w)
                    return False
                pending_updated = dict(pending)
                pending_updated["biz_id"] = found_bid
                pending_updated["status"] = "HIST_DONE_WAIT_BALANCE"
                pending_updated["sending"] = False
                self._cas_update_pending_earn_op(op_id, pending_updated)
                conv_ok, conv_info = self._verify_earn_op_balance_converged(pending_updated)
                if conv_ok:
                    amt_rec = self._dec_money(pending_updated.get("amount_str") or pending_updated.get("amount", 0.0), ROUND_DOWN) if op_type == "REDEEM" else None
                    if self._finalize_pending_earn_op(
                        op_id,
                        biz_id=found_bid,
                        rev_cd_sec=(rev_cd if op_type == "REDEEM" else 0.0),
                        record_redeem_amt_d=amt_rec,
                        exec_date=str(pending_updated.get("exec_date", "") or now_et().strftime("%Y-%m-%d")),
                        settled_funding=conv_info.get("cur_funding"),
                        settled_earn=conv_info.get("cur_earn"),
                        settled_op_meta=pending_updated,
                    ):
                        try:
                            self.db.log_audit("SIMPLE_EARN_RECONCILED", asset, pending_updated, {"hist": st, "conv": conv_info})
                        except Exception:
                            pass
                        logger.info("Simple Earn 在途单 %s(%s) 终态且双侧余额已收敛结案", op_type, found_bid)
                        return True
                return False
            else:
                # 明确 FAILED 终态：单事务原子清理在途锁并记录已消费 ID
                if self._finalize_pending_earn_op(op_id, biz_id=found_bid):
                    try:
                        self.db.log_audit("SIMPLE_EARN_RECONCILED_FAILED", asset, pending, st)
                    except Exception:
                        pass
                    return True
        return False

    def _quote_cash_available(self, acc: AccountSnapshot, asset: str = "USDC") -> float:
        """B16: 返回指定计价稳定币在 Funding 钱包中的实际可用购买力；真实美股适配器缺明细绝不回退总额。"""
        a = str(asset or "USDC").strip().upper()
        fmap = getattr(acc, "funding_asset_free", None)
        if getattr(acc, "funding_asset_free_complete", False) or bool(fmap):
            return float((fmap or {}).get(a, 0.0) or 0.0)
        if isinstance(self.broker, BinanceEquitySpotAdapter):
            return 0.0
        return float(acc.available_balance)

    def _authorized_earn_subscribe_room(
        self,
        acc: AccountSnapshot,
        asset: str = "USDC",
        cur_earn_fresh: Optional[Decimal] = None,
    ) -> Optional[Decimal]:
        """B10: 计算授权范围内允许新增申购的精确 Decimal 上限；任一降级或余额读失败返回 None 中止申购（绝不回退 0）。"""
        if (
            getattr(acc, "earn_degraded", False)
            or getattr(acc, "unsettled_degraded", False)
            or getattr(acc, "valuation_fallback", False)
        ):
            return None
        if cur_earn_fresh is None:
            try:
                cur_earn_d = Decimal(str(self.broker.get_simple_earn_flexible_balance(asset)))
            except Exception as exc:
                logger.warning("读取存量 Simple Earn 余额失败，中止自动申购防止越界: %s", exc)
                return None
        else:
            cur_earn_d = cur_earn_fresh

        # B10: 交叉校验快照总活期与当前产品活期，若快照显式高于直查 >1U（含他品/未对齐），拒绝申购并按较大者扣减上限
        acc_earn_d = Decimal(str(float(getattr(acc, "earn_balance_total", 0.0) or 0.0)))
        if acc_earn_d > cur_earn_d + Decimal("1.00"):
            logger.warning(
                "B10: 快照活期总额(%.2f)显著高于直查活期余额(%.2f)，中止自动申购防止越界",
                float(acc_earn_d),
                float(cur_earn_d),
            )
            return None
        eff_earn_d = max(cur_earn_d, acc_earn_d)

        cap_usdt = Decimal(str(float(self.settings.get("capital", {}).get("capital_cap_usdt", 0.0) or 0.0)))
        max_manage = Decimal(str(float(self.earn_sweep_cfg.get("max_manage_usdt", 0.0) or 0.0)))
        allow_exceed = self.earn_sweep_cfg.get("allow_exceed_capital_cap") is True
        notional_d = Decimal(str(float(acc.total_notional or 0.0)))

        bounds: List[Decimal] = []
        if max_manage > Decimal("0"):
            bounds.append(max(Decimal("0"), max_manage - eff_earn_d))
        if cap_usdt > Decimal("0") and (max_manage <= Decimal("0") or not allow_exceed):
            bounds.append(max(Decimal("0"), cap_usdt - notional_d - eff_earn_d))
        if not bounds:
            return Decimal("1000000000")
        return min(bounds)

    def _estimate_pre_open_cash_need(
        self,
        exec_date: str,
        acc: AccountSnapshot,
        pending_rows: List[Dict],
        open_pos: Dict[str, PositionRecord],
        nav_st: Any,
    ) -> float:
        """B12: 与开盘主流程共用同一套只读交易计划（宏观缺省不默认牛市、对齐 H1/动态风险/有效槽位/死区）。"""
        cap_cfg = self.settings.get("capital") or {}
        exe_cfg = self.settings.get("execution") or {}
        scfg = self.strategy_cfg
        cap_usdt = float(cap_cfg.get("capital_cap_usdt", 0.0) or 0.0)
        max_lev = float(cap_cfg.get("max_total_leverage", 1.0) or 1.0)
        if not getattr(self.broker, "supports_native_stop_loss", True):
            max_lev = min(max_lev, 1.0)
        base_risk = float(cap_cfg.get("risk_per_trade", 0.015) or 0.015)
        max_single_pct = float(cap_cfg.get("max_single_notional_pct", 0.50) or 0.50)
        retry_slip = float(exe_cfg.get("entry_retry_slippage_pct", 0.0025) or 0.0025)
        dyn_sizing_cfg = cap_cfg.get("dynamic_sizing")

        eff_eq = min(acc.total_margin_balance, cap_usdt) if (cap_usdt and cap_usdt > 0) else acc.total_margin_balance
        if eff_eq <= 0:
            return 0.0

        risk_mult, core_cap_mult, _ = self._resolve_risk_throttle(nav_st, allow_state_mutation=False)
        core_sym = self._core_symbol()
        core_pos = open_pos.get(core_sym)
        core_qty = float(core_pos.qty) if (core_pos and core_pos.engine == "CORE" and core_pos.qty > 0) else 0.0
        cur_qqq_val = 0.0
        if core_qty > 0:
            try:
                c_bid, c_ask = self.broker.get_book_ticker(core_sym)
                cur_qqq_val = core_qty * ((c_bid + c_ask) / 2.0)
            except Exception:
                cur_qqq_val = 0.0
        sat_val = max(0.0, acc.total_notional - cur_qqq_val)
        cap_limit = eff_eq * max_lev

        max_tot_slots = int(scfg.get("max_total_slots", 8))
        cap_a = int(scfg.get("cap_a", 4))
        cap_b = int(scfg.get("cap_b", 2))
        default_cap_c = 0 if (scfg.get("enable_c") is False) else 2
        cap_c = int(scfg.get("cap_c", default_cap_c))
        anti_merge = bool(scfg.get("anti_merge", True))

        cur_sats = [p for p in open_pos.values() if p.engine != "CORE"]
        used_syms = set(open_pos.keys())
        tot_sat = len(cur_sats)
        cnt_a = sum(1 for p in cur_sats if p.engine == "A")
        cnt_b = sum(1 for p in cur_sats if p.engine == "B")
        cnt_c = sum(1 for p in cur_sats if p.engine == "C")
        sector_counts: Dict[str, int] = {}
        for p_sat in cur_sats:
            sec = self._get_symbol_sector(p_sat.symbol)
            sector_counts[sec] = sector_counts.get(sec, 0) + 1

        eng_order = {"A": 0, "B": 1, "C": 2}
        ordered = sorted(
            pending_rows,
            key=lambda r: (
                -float(r.get("rs63") or 0.0),
                eng_order.get(str(r.get("engine", "")), 9),
                str(r.get("symbol", "")),
            ),
        )

        min_24h_vol = float((self.settings.get("liquidity") or {}).get("min_24h_vol_usdt", 5000000.0))
        vols_24h = None
        if ordered and min_24h_vol > 0 and hasattr(self.broker, "get_24h_quote_volumes"):
            try:
                vols_24h = self.broker.get_24h_quote_volumes()
            except Exception as exc:
                logger.warning("预赎回未取得 24h 成交额，沿用原需求估算: %s", exc)

        sat_need_total = 0.0
        for r in ordered:
            if r.get("status") != "PENDING":
                continue
            if self.mode == "semi_auto" and r.get("approval_status") != "APPROVED":
                continue
            sym = str(r.get("symbol", ""))
            eng = str(r.get("engine", ""))
            if tot_sat >= max_tot_slots:
                break
            if anti_merge and sym in used_syms:
                continue
            if (eng == "A" and cnt_a >= cap_a) or (eng == "B" and cnt_b >= cap_b) or (eng == "C" and cnt_c >= cap_c):
                continue
            if isinstance(vols_24h, dict) and float(vols_24h.get(sym, 0.0) or 0.0) < min_24h_vol:
                continue
            px_est = float(r.get("signal_close", 0.0) or 0.0)
            sl_est = float(r.get("initial_sl", 0.0) or 0.0)
            if px_est <= 0 or sl_est <= 0 or px_est <= sl_est:
                continue
            sec = self._get_symbol_sector(sym)
            eff_r, _ = resolve_us_entry_risk(
                base_risk=base_risk,
                throttle_mult=risk_mult,
                rs63=float(r.get("rs63") or 0.0),
                same_sector_open_count=sector_counts.get(sec, 0),
                sizing_cfg=dyn_sizing_cfg,
            )
            est_notional = min((eff_eq * eff_r) / max(1e-6, (px_est - sl_est) / px_est), eff_eq * max_single_pct)
            sat_need_total += est_notional * (1.0 + retry_slip + 0.001) + 0.25
            used_syms.add(sym)
            sector_counts[sec] = sector_counts.get(sec, 0) + 1
            tot_sat += 1
            if eng == "A":
                cnt_a += 1
            elif eng == "B":
                cnt_b += 1
            else:
                cnt_c += 1

        qqq_buy_need = 0.0
        macro_raw = self.db.get_state("last_macro_json", "").strip()
        if self._is_core_sweep_active() and macro_raw:
            _, shield_frac = self._get_core_shield_frac()
            if shield_frac > 0.0 and core_cap_mult < 1.0:
                shield_frac = min(shield_frac, max(0.0, float(core_cap_mult)))
            if shield_frac > 0.0:
                free_budget = max(0.0, eff_eq - sat_val - sat_need_total)
                max_qqq_pct = float(self.core_cfg.get("max_qqq_pct", 1.0))
                target_qqq = min(free_budget, eff_eq * max_qqq_pct) * shield_frac
                diff_qqq = target_qqq - cur_qqq_val
                deadband = float(self.core_cfg.get("rebalance_deadband_pct", 0.05))
                flip_on = (cur_qqq_val <= 1e-6) and (target_qqq >= deadband * eff_eq)
                big_drift = abs(diff_qqq) >= deadband * eff_eq
                if diff_qqq > 0.0 and (flip_on or big_drift):
                    qqq_buy_need = diff_qqq * (1.0 + retry_slip + 0.001) + 1.0

        max_new_exposure = max(0.0, cap_limit - (sat_val + cur_qqq_val))
        return min(sat_need_total + qqq_buy_need, max_new_exposure * (1.0 + retry_slip + 0.002) + 2.0)

    def run_pre_open_earn_redeem(
        self,
        dry_run: bool = False,
        exec_date_override: Optional[str] = None,
    ) -> Optional[Dict]:
        """美东 09:20 ET（及开盘 Phase 1）锁外合并预赎回（B03/B05/B06/B10/B11/B12/B23/B24）。"""
        if not self._reconcile_pending_earn_op():
            logger.warning("存在未结案的 Simple Earn 在途操作，跳过本轮新赎回以防重复赎回")
            return {"action": "PENDING_OP_ACTIVE"}

        with self._op_lock:
            if not self._is_simple_earn_auto_sweep_active(dry_run=dry_run):
                return None
            exec_date = exec_date_override or now_et().strftime("%Y-%m-%d")
            if self.db.get_state("last_market_open_date") == exec_date:
                return None
            pending_rows = self.db.get_pending_signals(exec_date)
            open_pos = self.db.get_open_positions()
            pre_pos_ver = self._position_version
            pre_earn_epoch = int(self.db.get_state("simple_earn_op_epoch", "0") or 0)
            asset = str(self.earn_sweep_cfg.get("asset", "USDC")).strip().upper() or "USDC"
            pid = str(self.earn_sweep_cfg.get("product_id", "") or "").strip() or None
            raw_wait = float(self.earn_sweep_cfg.get("redeem_wait_sec", 10.0) or 0.0)
            wait_sec = min(max(0.0, raw_wait if math.isfinite(raw_wait) else 10.0), 30.0)
            rev_cd = max(0.0, float(self.earn_sweep_cfg.get("reverse_cooldown_sec", 1800.0) or 0.0))
            max_manage = Decimal(str(float(self.earn_sweep_cfg.get("max_manage_usdt", 0.0) or 0.0)))
            allow_redeem_above = self.earn_sweep_cfg.get("allow_redeem_above_max_manage") is True

        # B06/B12: 全部只读预检均在写入 IN_FLIGHT 之前、锁外完成！
        try:
            nav_st = self._sync_nav_status(notify_flows=False, sync_passive_yield=False)
            if not self._is_nav_trusted_for_risk(nav_st):
                logger.warning("净值快照或流水不可信，跳过开盘前自动预赎回(%s)", exec_date)
                return {"action": "SKIP_UNTRUSTED_NAV"}
            if nav_st.tripped or self._check_probation_relatch(nav_st, exec_date, dry_run=True):
                logger.warning("B12: 净值已触发熔断或试运行期二次锁存条件，跳过开盘前自动预赎回(%s)", exec_date)
                return {"action": "SKIP_BREAKER_TRIPPED"}
            acc = getattr(nav_st, "snapshot", None) or self.broker.get_account_snapshot()
            quote_free_d = Decimal(str(self._quote_cash_available(acc, asset)))
            total_cash_need = self._estimate_pre_open_cash_need(exec_date, acc, pending_rows, open_pos, nav_st)
            if Decimal(str(total_cash_need)) <= quote_free_d:
                return None

            # 新鲜产品资格预检（真实适配器强制检查 canRedeem is True）
            if isinstance(self.broker, BinanceEquitySpotAdapter):
                pinfo = self.broker.get_simple_earn_product_info(asset, product_id=pid, force_refresh=True)
                if not pinfo or (pinfo.get("canRedeem") is not True):
                    logger.warning("Simple Earn 产品不可赎回，中止预赎回: %s", pinfo)
                    return None
                pid = str(pinfo.get("productId", "")).strip() or pid

            try:
                earn_bal_raw = self.broker.get_simple_earn_flexible_balance(asset, product_id=pid, redeemable_only=True)
            except TypeError:
                earn_bal_raw = self.broker.get_simple_earn_flexible_balance(asset)
            try:
                earn_total_raw = self.broker.get_simple_earn_flexible_balance(asset, product_id=pid, redeemable_only=False)
            except TypeError:
                earn_total_raw = earn_bal_raw
            earn_bal_d = self._dec_money(earn_bal_raw, ROUND_DOWN)
            earn_total_d = Decimal(str(earn_total_raw))
            if earn_bal_d < Decimal("0.01"):
                return None

            deficit_d = self._dec_money((Decimal(str(total_cash_need)) - quote_free_d) * Decimal("1.005") + Decimal("1.00"), ROUND_UP)
            req_d = min(deficit_d, earn_bal_d)
            if max_manage > Decimal("0") and (not allow_redeem_above):
                already_red = self._get_daily_redeemed_amount(exec_date)
                rem_red_cap = max(Decimal("0"), self._dec_money(max_manage, ROUND_DOWN) - already_red)
                req_d = min(req_d, rem_red_cap)
            if req_d < Decimal("0.01"):
                return None

            # B06/B11: 将轮询所需的 Funding 基线读取前移到登记 SENDING 之前，防止读取超时误锁 SENT_UNKNOWN 或途中被 /pause 抢占仍发单
            pre_funding_free: Optional[float] = None
            if wait_sec > 0.0 and hasattr(self.broker, "get_funding_asset_free"):
                pre_funding_free = float(self.broker.get_funding_asset_free(asset))

            # B03 + B11 + B05 + B24: 短临界区复核暂停/锁存/批次/仓位版本，生成唯一 op_id 并原子获取发送权
            now_ms = int(time.time() * 1000)
            op_id = uuid.uuid4().hex
            op_intent = {
                "op_id": op_id,
                "op_type": "REDEEM",
                "asset": asset,
                "product_id": pid or "",
                "amount": float(req_d),
                "amount_str": f"{req_d:.2f}",
                "biz_id": "",
                "status": "SENDING",
                "sending": True,
                "baseline_funding": float(quote_free_d),
                "baseline_funding_str": f"{quote_free_d:.6f}",
                "baseline_earn": float(earn_total_d),
                "baseline_earn_str": f"{earn_total_d:.6f}",
                "created_ms": now_ms,
                "exec_date": exec_date,
                "reason": f"开盘合并预赎回({exec_date})",
            }
            with self._op_lock:
                if not self._is_simple_earn_auto_sweep_active(dry_run=dry_run):
                    return None
                if self.db.get_state("last_market_open_date") == exec_date:
                    return None
                if self._position_version != pre_pos_ver:
                    logger.info("预检期间持仓或状态版本已变更，取消本轮预赎回")
                    return None
                if self._get_pending_earn_op() is not None:
                    return {"action": "PENDING_OP_ACTIVE"}
                # B10: 锁外预检可能跨过另一笔完整申赎，旧余额和旧日额度均不可复用。
                if int(self.db.get_state("simple_earn_op_epoch", "0") or 0) != pre_earn_epoch:
                    return None
                if max_manage > 0 and not allow_redeem_above:
                    already_red_locked = self._get_daily_redeemed_amount(exec_date)
                    rem_red_cap_locked = max(Decimal("0"), self._dec_money(max_manage, ROUND_DOWN) - already_red_locked)
                    req_d = min(req_d, rem_red_cap_locked)
                    if req_d < Decimal("0.01"):
                        return None
                    op_intent["amount"] = float(req_d)
                    op_intent["amount_str"] = f"{req_d:.2f}"
                self._set_pending_earn_op(op_intent)

            try:
                redeem_fn = self.broker.redeem_simple_earn_flexible
                redeem_kw = {
                    "asset": asset,
                    "product_id": pid,
                    "redeem_all": False,
                    "allow_redeem_all": False,
                    "wait_sec": wait_sec,
                }
                try:
                    r_params = inspect.signature(redeem_fn).parameters
                    if "skip_precheck" in r_params and pid:
                        redeem_kw["skip_precheck"] = True
                    if "baseline_earn_total" in r_params:
                        redeem_kw["baseline_earn_total"] = float(earn_total_d)
                    if "baseline_funding_free" in r_params and pre_funding_free is not None:
                        redeem_kw["baseline_funding_free"] = pre_funding_free
                    if "pre_submit_check" in r_params:
                        redeem_kw["pre_submit_check"] = lambda: self._can_submit_earn_op(op_id, dry_run=dry_run)
                except Exception:
                    pass
                res = redeem_fn(req_d, **redeem_kw)
            except Exception as exc:
                # 未知发送异常：转入 SENT_UNKNOWN 保护，绝不清除也不重复发
                op_intent["status"] = "SENT_UNKNOWN"
                op_intent["sending"] = False
                self._cas_update_pending_earn_op(op_id, op_intent)
                logger.warning("开盘合并预赎回 POST 异常（已锁定 SENT_UNKNOWN 防重发）: %s", exc)
                return {"success": False, "unknown_outcome": True, "reason": str(exc)}

            # B06 + B23: 先按 op_id CAS 优先持久化 biz_id/终态，收敛时单事务原子清锁+记已消费+冷却+日累额+结案基线
            converged_now = False
            if res.get("success"):
                rid = str(res.get("redeem_id", "") or "").strip()
                op_intent["biz_id"] = rid
                op_intent["sending"] = False
                if res.get("settled") or res.get("history_terminal"):
                    op_intent["status"] = "HIST_DONE_WAIT_BALANCE"
                    self._cas_update_pending_earn_op(op_id, op_intent)
                    conv_ok, conv_info = self._verify_earn_op_balance_converged(op_intent)
                    if conv_ok:
                        if self._finalize_pending_earn_op(
                            op_id,
                            biz_id=rid,
                            rev_cd_sec=rev_cd,
                            record_redeem_amt_d=req_d,
                            exec_date=exec_date,
                            settled_funding=conv_info.get("cur_funding"),
                            settled_earn=conv_info.get("cur_earn"),
                            settled_op_meta=op_intent,
                        ):
                            converged_now = True
                    else:
                        self._set_earn_reverse_cooldown(rev_cd)
                else:
                    op_intent["status"] = str(res.get("terminal_status", "ACCEPTED"))
                    self._cas_update_pending_earn_op(op_id, op_intent)
                    self._set_earn_reverse_cooldown(rev_cd)
            elif res.get("unknown_outcome"):
                op_intent["status"] = "SENT_UNKNOWN"
                op_intent["sending"] = False
                self._cas_update_pending_earn_op(op_id, op_intent)
            else:
                # 明确未发送 (sent=False) 或确定的业务拒绝 (unknown_outcome=False)：安全释放
                self._cas_update_pending_earn_op(op_id, None)

            try:
                with self._op_lock:
                    self.db.log_audit(
                        "SIMPLE_EARN_REDEEM",
                        asset,
                        {"total_cash_need": round(total_cash_need, 2), "req_amt": f"{req_d:.2f}", "exec_date": exec_date, "op_id": op_id},
                        res,
                    )
            except Exception as exc:
                logger.warning("写入 Simple Earn 赎回审计日志失败（已忽略，biz_id 已安全持久化）: %s", exc)

            if res.get("success"):
                try:
                    self.notifier.send_message(
                        f"💧 <b>[活期合并预赎回] {float(res.get('redeemed', float(req_d)) or 0.0):.2f} {asset} → Funding</b>\n"
                        f"执行日: {exec_date} | 终态对账: {'✅ PAID 且双侧到账收敛' if converged_now else '⏳ 在途/待余额收敛(已冻结峰值/熔断与加仓)'}"
                    )
                except Exception:
                    pass
                return res
            if res.get("unknown_outcome"):
                try:
                    self.notifier.send_message(
                        f"⚠️ <b>[活期赎回结果未知]</b> {exec_date}\n"
                        f"已锁定在途状态并冻结净值峰值/熔断与新增买入，严禁重复赎回，待下次巡检查单对账：{html.escape(str(res.get('reason', ''))[:160])}"
                    )
                except Exception:
                    pass
            return res
        except Exception as exc:
            logger.warning("开盘合并预赎回预检异常（未发单，不阻塞止损与开盘）: %s", exc)
            return None

    def _sweep_idle_cash_to_simple_earn(
        self,
        reason: str,
        dry_run: bool = False,
    ) -> Optional[Dict]:
        """锁外将 Funding 钱包单币 USDC 超出缓冲且在授权上限内的闲置资金自动申购至 Simple Earn（B03/B05/B06/B10/B11/B23/B24）。"""
        if not self._reconcile_pending_earn_op():
            logger.info("存在未决 Simple Earn 在途操作，跳过本轮申购(%s)", reason)
            return None
        if self._has_unresolved_buy_orders():
            logger.info("B09: 存在未决在途买单，跳过本轮 Simple Earn 自动申购(%s)", reason)
            return None
        with self._op_lock:
            if not self._is_simple_earn_auto_sweep_active(dry_run=dry_run):
                return None
            pre_pos_ver = self._position_version
            asset = str(self.earn_sweep_cfg.get("asset", "USDC")).strip().upper() or "USDC"
            pid = str(self.earn_sweep_cfg.get("product_id", "") or "").strip() or None
            reserve_d = self._dec_money(max(10.0, float(self.earn_sweep_cfg.get("reserve_cash_usdt", 20.0) or 20.0)), ROUND_UP)
            min_sub_d = self._dec_money(max(1.0, float(self.earn_sweep_cfg.get("min_subscribe_usdt", 50.0) or 50.0)), ROUND_DOWN)
            rev_cd = max(0.0, float(self.earn_sweep_cfg.get("reverse_cooldown_sec", 1800.0) or 0.0))

        # B23: 持久化 + 单调时钟双重反向冷却检查
        if self._is_earn_reverse_cooldown_active(rev_cd):
            logger.info("处于赎回后反向冷却期(%ds)，跳过本轮自动申购(%s)", int(rev_cd), reason)
            return None

        # B06/B15: 全部只读预检前移到持久化 IN_FLIGHT 之前
        try:
            if self.mode != "paper" and self.db.get_state("flow_sync_degraded", "0") == "1":
                logger.warning("B15: 外部资金流水降级中，跳过本轮 Simple Earn 自动申购(%s)", reason)
                return None
            acc = self.broker.get_account_snapshot()
            if getattr(acc, "earn_degraded", False) or getattr(acc, "unsettled_degraded", False) or getattr(acc, "valuation_fallback", False):
                logger.warning("快照存在降级，跳过本轮 Simple Earn 自动申购(%s)", reason)
                return None
            quote_free_d = Decimal(str(self._quote_cash_available(acc, asset)))
            try:
                cur_earn_fresh = Decimal(str(self.broker.get_simple_earn_flexible_balance(asset, product_id=pid)))
            except TypeError:
                cur_earn_fresh = Decimal(str(self.broker.get_simple_earn_flexible_balance(asset)))
            auth_room_d = self._authorized_earn_subscribe_room(acc, asset, cur_earn_fresh=cur_earn_fresh)
            if auth_room_d is None:
                return None
            raw_excess_d = min(quote_free_d - reserve_d, auth_room_d)
            if raw_excess_d < min_sub_d:
                return None
            excess_d = self._dec_money(raw_excess_d, ROUND_DOWN)
            if excess_d < min_sub_d:
                return None

            if isinstance(self.broker, BinanceEquitySpotAdapter):
                pinfo = self.broker.get_simple_earn_product_info(asset, product_id=pid, force_refresh=True)
                if (
                    not pinfo
                    or str(pinfo.get("status", "")).upper() != "PURCHASING"
                    or (pinfo.get("canPurchase") is not True)
                    or (pinfo.get("isSoldOut") is not False)
                    or (pinfo.get("canRedeem") is not True)
                ):
                    logger.warning("Simple Earn 产品资格不满足申购/可赎条件，跳过申购: %s", pinfo)
                    return None
                min_p = BinanceEquitySpotAdapter.parse_min_purchase_amount(pinfo)
                if min_p is None:
                    logger.warning("Simple Earn 产品最低申购额缺失或无效，跳过申购")
                    return None
                eff_min_sub = max(min_sub_d, min_p)
                if excess_d < eff_min_sub:
                    logger.info("拟申购额 %s 低于有效最低申购额 %s，跳过申购", excess_d, eff_min_sub)
                    return None
                pid = str(pinfo.get("productId", "")).strip() or pid
                left_q = self.broker.get_simple_earn_personal_left_quota(pid or "")
                if excess_d > left_q:
                    logger.warning("拟申购额 %s 超过个人剩余额度 %s，跳过申购", excess_d, left_q)
                    return None

            now_ms = int(time.time() * 1000)
            op_id = uuid.uuid4().hex
            op_intent = {
                "op_id": op_id,
                "op_type": "SUBSCRIBE",
                "asset": asset,
                "product_id": pid or "",
                "amount": float(excess_d),
                "amount_str": f"{excess_d:.2f}",
                "biz_id": "",
                "status": "SENDING",
                "sending": True,
                "baseline_funding": float(quote_free_d),
                "baseline_funding_str": f"{quote_free_d:.6f}",
                "baseline_earn": float(cur_earn_fresh),
                "baseline_earn_str": f"{cur_earn_fresh:.6f}",
                "created_ms": now_ms,
                "reason": reason,
            }
            with self._op_lock:
                if (
                    (not self._is_simple_earn_auto_sweep_active(dry_run=dry_run))
                    or (self._position_version != pre_pos_ver)
                    or (self._get_pending_earn_op() is not None)
                    or self._is_earn_reverse_cooldown_active(rev_cd)
                    or (self.mode != "paper" and self.db.get_state("flow_sync_degraded", "0") == "1")
                ):
                    return None
                self._set_pending_earn_op(op_intent)

            try:
                sub_fn = self.broker.subscribe_simple_earn_flexible
                sub_kw = {"asset": asset, "product_id": pid}
                try:
                    s_params = inspect.signature(sub_fn).parameters
                    if "skip_precheck" in s_params and pid:
                        sub_kw["skip_precheck"] = True
                    if "pre_submit_check" in s_params:
                        sub_kw["pre_submit_check"] = lambda: self._can_submit_earn_op(op_id, dry_run=dry_run)
                except Exception:
                    pass
                res = sub_fn(excess_d, **sub_kw)
            except Exception as exc:
                op_intent["status"] = "SENT_UNKNOWN"
                op_intent["sending"] = False
                self._cas_update_pending_earn_op(op_id, op_intent)
                logger.warning("Simple Earn 自动申购 POST 异常（已锁定 SENT_UNKNOWN 防重发）: %s", exc)
                return None

            converged_now = False
            if res.get("success"):
                purchase_id = str(res.get("purchase_id", "") or "").strip()
                op_intent["biz_id"] = purchase_id
                op_intent["sending"] = False
                op_intent["status"] = "ACCEPTED"
                # B06: 立即持久化 purchase_id（先于后续查历史与审计日志）
                self._cas_update_pending_earn_op(op_id, op_intent)
                try:
                    query = dict(asset=asset, product_id=res.get("product_id") or pid, start_time_ms=now_ms - 60000)
                    try:
                        st = self.broker.get_simple_earn_op_status(
                            "SUBSCRIBE", purchase_id, **query, expected_amount=excess_d, expected_wallet="FUNDING"
                        )
                    except TypeError:
                        if isinstance(self.broker, BinanceEquitySpotAdapter):
                            raise
                        st = self.broker.get_simple_earn_op_status("SUBSCRIBE", purchase_id, **query)
                    if purchase_id and st.get("terminal") and st.get("ok"):
                        op_intent["status"] = "HIST_DONE_WAIT_BALANCE"
                        self._cas_update_pending_earn_op(op_id, op_intent)
                        conv_ok, conv_info = self._verify_earn_op_balance_converged(op_intent)
                        if conv_ok:
                            if self._finalize_pending_earn_op(
                                op_id,
                                biz_id=purchase_id,
                                settled_funding=conv_info.get("cur_funding"),
                                settled_earn=conv_info.get("cur_earn"),
                                settled_op_meta=op_intent,
                            ):
                                converged_now = True
                except Exception:
                    pass
            elif res.get("unknown_outcome"):
                op_intent["status"] = "SENT_UNKNOWN"
                op_intent["sending"] = False
                self._cas_update_pending_earn_op(op_id, op_intent)
            else:
                self._cas_update_pending_earn_op(op_id, None)

            try:
                with self._op_lock:
                    self.db.log_audit(
                        "SIMPLE_EARN_SUBSCRIBE",
                        asset,
                        {"excess": f"{excess_d:.2f}", "reserve": f"{reserve_d:.2f}", "reason": reason, "op_id": op_id},
                        res,
                    )
            except Exception as exc:
                logger.warning("写入 Simple Earn 申购审计日志失败（已忽略，biz_id 已安全持久化）: %s", exc)

            if res.get("success"):
                amt = float(res.get("amount", float(excess_d)) or 0.0)
                logger.info("Simple Earn 自动申购已受理: %.2f %s (原因=%s, 收敛=%s)", amt, asset, reason, converged_now)
                try:
                    self.notifier.send_message(
                        f"💰 <b>[闲钱自动生息] Funding → Simple Earn +{amt:.2f} {asset}</b>\n"
                        f"原因: {html.escape(reason)} | Funding 保留缓冲 ≈ {float(reserve_d):.0f} {asset} | 状态: {'✅ SUCCESS 且双侧收敛' if converged_now else '⏳ 在途待余额收敛'}"
                    )
                except Exception:
                    pass
                return res
            if res.get("unknown_outcome"):
                try:
                    self.notifier.send_message(
                        f"⚠️ <b>[闲钱申购结果未知]</b> {html.escape(reason)}\n"
                        f"已锁定在途对账并冻结净值峰值/熔断（切勿盲目重复操作）：{html.escape(str(res.get('reason', ''))[:160])}"
                    )
                except Exception:
                    pass
            return None
        except Exception as exc:
            logger.warning("Simple Earn 自动申购预检异常(%s): %s", reason, exc)
            try:
                self.db.log_audit("SIMPLE_EARN_SUBSCRIBE_ERR", asset, {"reason": reason}, {"error": str(exc)})
            except Exception:
                pass
            return None

    def _load_last_sig_dates(self) -> Dict[str, str]:
        raw = self.db.get_state("us_last_sig_dates_json", "")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_last_sig_dates(self, m: Dict[str, str]) -> None:
        self.db.set_state("us_last_sig_dates_json", json.dumps(m, ensure_ascii=False))

    def _core_symbol(self) -> str:
        return str(self.core_cfg.get("symbol", "QQQUSDT")).strip().upper()

    def _get_core_shield_frac(self) -> Tuple[int, float]:
        """读取上一交易日收盘（t-1）宏观三态并映射 QQQ 目标仓位系数（B12: 缺失或损坏返回 -99/0.0，绝不默认牛市）。"""
        macro_raw = str(self.db.get_state("last_macro_json", "") or "").strip()
        if not macro_raw:
            return -99, 0.0
        try:
            parsed = json.loads(macro_raw)
            if not isinstance(parsed, dict) or "regime" not in parsed:
                return -99, 0.0
            raw_regime = parsed["regime"]
            if isinstance(raw_regime, bool) or not isinstance(raw_regime, int) or raw_regime not in (-1, 0, 1, 2):
                return -99, 0.0
            regime = raw_regime
        except Exception:
            return -99, 0.0
        if regime == 2:
            return regime, float(self.core_cfg.get("regime2_mult", 1.0))
        if regime == 1:
            return regime, float(self.core_cfg.get("regime1_mult", 0.5))
        return regime, float(self.core_cfg.get("regime_bear_mult", 0.0))

    _cash_poll_attempts = 4
    _cash_poll_delay = 0.5

    def _snapshot_after_core_sale(self, asset: str, before: float, sold_usd: float):
        snapshot = self.broker.get_account_snapshot()
        if sold_usd > 0:
            for _ in range(self._cash_poll_attempts):
                if self._quote_cash_available(snapshot, asset) >= before + sold_usd * 0.90:
                    break
                time.sleep(self._cash_poll_delay)
                snapshot = self.broker.get_account_snapshot()
        return snapshot

    def _sell_core_position(
        self,
        sell_qty: float,
        exec_date: str,
        reason: str,
        spec: ContractSpec,
        *,
        failure_info: Optional[Dict[str, Any]] = None,
        allow_dust_sweep: bool = True,
    ) -> Optional[Dict]:
        """同标的退出互斥。诊断仅传回本次调用，成交和业务目标分别判定。"""
        core_sym = self._core_symbol()
        actual_qty = sell_qty

        def fail(code: str, detail: str, pending: bool = False) -> None:
            if failure_info is not None:
                failure_info.update(code=code, pending=pending, reason=detail, requested_qty=actual_qty)

        with self._op_lock:
            if not self._try_begin_symbol_exit(core_sym):
                orders = self._get_pending_sell_orders()
                if core_sym in orders:
                    return fail("pending_sell", "已有未决卖单", True)
                if "_corrupt" in orders:
                    return fail("corrupt_pending_sell", "未决卖单记录损坏")
                pos = self.db.get_open_positions().get(core_sym)
                if not pos or pos.qty <= 0:
                    return fail("already_closed", "底仓已结案")
                return fail("concurrent_exit", "同标的正在退出")
        try:
            with self._op_lock:
                pos = self.db.get_open_positions().get(core_sym)
            if not pos or pos.engine != "CORE" or pos.qty <= 0:
                return fail("already_closed", "底仓已结案")

            try:
                bid1, _ = self.broker.get_book_ticker(core_sym)
            except Exception as exc:
                if failure_info is None:
                    raise
                return fail("get_book_ticker", f"查询盘口 get_book_ticker 异常 {exc}")
            if not math.isfinite(bid1) or bid1 <= 0:
                return fail("below_minimum", "买一价无效，低于最小名义金额")
            step_d = Decimal(str(spec.step_size))
            pos_d = Decimal(str(pos.qty))
            req_d = min(pos_d, Decimal(str(sell_qty)))
            actual_d = (req_d / step_d).to_integral_value(rounding=ROUND_DOWN) * step_d
            bid_d = Decimal(str(bid1))
            min_qty_d = Decimal(str(spec.min_qty))
            min_not_d = Decimal(str(spec.min_notional))
            rem_after_d = pos_d - actual_d
            # 熔断有保留目标时，禁止为清理碎股而扩大卖量。
            if allow_dust_sweep and rem_after_d > 0 and rem_after_d * bid_d < min_not_d:
                actual_d = (pos_d / step_d).to_integral_value(rounding=ROUND_DOWN) * step_d
            actual_qty = float(actual_d)
            if actual_d < min_qty_d or actual_d * bid_d < min_not_d:
                return fail("below_minimum", "低于最小数量或名义金额")

            exit_slip = float(self.settings.get("execution", {}).get("exit_slippage_pct", 0.0015))
            res = self._submit_sell(pos, actual_qty, spec, exit_slip, "CLOSE", "CORE")
            pending = self._sell_pending(res)
            with self._op_lock:
                self.db.log_audit("CORE_SELL", core_sym, {"qty": actual_qty, "reason": reason}, res.__dict__)
                if res.filled_qty <= 0:
                    return fail(res.action, res.message or res.action, pending)
                fully_closed, filled, _ = self._apply_close_fill_to_position(
                    pos, res, spec, exec_date, bid1, reason, fill_side="CLOSE", fill_category="CORE",
                )
                if not filled:
                    return fail("not_applied", "成交未入账，请核查", pending)
                self._position_version += 1
            self._check_and_alert_us_slippage()
            shortfall = max(Decimal("0"), Decimal(str(actual_qty)) - Decimal(str(filled)))
            target_met = (fully_closed or shortfall < Decimal(str(spec.min_qty))
                          or shortfall * Decimal(str(bid1)) < Decimal(str(spec.min_notional)))
            if failure_info is not None and not fully_closed:
                failure_info["execution_message"] = res.message
            return {
                "action": "SELL", "symbol": core_sym, "qty": filled, "avg_price": res.avg_price, "reason": reason,
                "fully_closed": fully_closed, "pending": pending, "remaining_qty": 0.0 if fully_closed else pos.qty,
                "target_met": target_met,
            }
        finally:
            self._end_symbol_exit(core_sym)

    def _close_late_buy(self, pos, spec, slip, pending_key, tier_filled, order_ref="", already_flattened=0.0):
        """全平期间晚到的买入也须持有退出权，保留未卖出的实仓和末档未决量。"""
        sym = pos.symbol
        deadline = time.monotonic() + 1.0
        while True:
            with self._op_lock:
                acquired = self._try_begin_symbol_exit(sym)
                if acquired:
                    break
                pending_sells = self._get_pending_sell_orders()
                if sym not in self._active_exit_syms or sym in pending_sells or "_corrupt" in pending_sells:
                    break
            # 仅等正在收尾的退出释放标的，等待期间全平线程仍可持锁入账。
            wait = deadline - time.monotonic()
            if wait <= 0:
                break
            time.sleep(min(0.02, wait))
        try:
            order_ref = order_ref or pos.sl_order_id
            saved_reverse = None
            if pending_key:
                with self._op_lock:
                    rec = self._get_pending_buy_orders().get(pending_key)
                    if not rec or rec.get("symbol") != sym or rec.get("exec_date") != pos.entry_date:
                        raise ValueError("晚到买入挂单缺失或批次不匹配")
                    already_flattened = min(pos.qty, _sanitize_positive_float(rec.get("late_closed_qty")))
                    saved_reverse = rec.get("pending_reverse_sell")
            net_d = max(Decimal(0), Decimal(str(pos.qty)) - Decimal(str(already_flattened)))
            # 已有反手成交只补记流水，不能再提交或覆盖原成交。
            target = 0.0 if saved_reverse else float(net_d)
            if acquired and already_flattened > 0 and target >= spec.min_qty:
                try:
                    live = self.broker.get_exchange_positions().get(sym, {})
                    target = min(target, _sanitize_positive_float(live.get("qty")))
                except Exception as exc:
                    logger.warning("%s 晚到买入可卖余额复核失败，保留净仓: %s", sym, exc)
                    target = 0.0
            bid1 = 0.0
            if acquired and target > 1e-8 and target >= spec.min_qty:
                try:
                    bid1, _ = self.broker.get_book_ticker(sym)
                except Exception as exc:
                    logger.warning("%s 晚到反手参考价不可用，沿用买入价: %s", sym, exc)
                res = self._submit_sell(pos, target, spec, slip, "CLOSE", "MANUAL_EXIT")
            else:
                res = ExecutionResult(False, sym, "EXIT_BUSY" if not acquired else "NO_SELLABLE_QTY")
            closed = float(res.filled_qty or 0.0)
            remaining = max(0.0, float(net_d - Decimal(str(closed))))
            reverse_sell = None
            if closed > 0:
                price = res.avg_price or pos.entry_price
                reverse_sell = {
                    "idempotency_key": f"US_LATE_CLOSE:{sym}:{pos.entry_date}:{pending_key or order_ref}",
                    "trade_date": pos.entry_date, "engine": pos.engine,
                    "qty": closed, "price": price, "expected_price": bid1 or pos.entry_price,
                    "fee": self._estimate_leg_fee(price * closed), "note": "全平期间晚到买入保护性反手平仓",
                }
            with self._op_lock:
                keep = remaining > 1e-8 and (
                    self._sell_pending(res) or self._sell_protect_remainder(res)
                    or (remaining >= spec.min_qty and remaining * pos.entry_price >= spec.min_notional)
                )
                last = getattr(res, "last_order_filled_qty", None)
                progress = (closed if last is None else float(last)) if self._sell_pending(res) else None
                # 未决卖单的末档仍会单独查单。只抵扣查单无法恢复的已平数量。
                settled = Decimal(str(closed)) - Decimal(str(progress or 0.0))
                if pending_key and settled > 0 and reverse_sell:
                    prior_closed = Decimal(str(rec.get("late_closed_qty") or 0.0))
                    # 崩溃后末档会按未决卖单重新入账，恢复流水只覆盖已结算部分。
                    recovery_sell = reverse_sell
                    if progress:
                        recovery_sell = {
                            **reverse_sell, "qty": float(settled),
                            "fee": self._estimate_leg_fee(reverse_sell["price"] * float(settled)),
                        }
                    if not self.db.patch_pending_buy(pending_key, {
                        "late_closed_qty": float(prior_closed + settled),
                        "pending_reverse_sell": recovery_sell,
                    }, expected=rec):
                        raise ValueError("晚到买入挂单已变化，无法登记反手成交")
                audit = "CORE_LATE_FILL_FLATTEN" if pos.engine == "CORE" else "OPEN_LATE_FILL_FLATTEN"
                self.db.log_audit(audit, sym, {"late_filled": pos.qty, "closed_late": closed}, res.__dict__)
                self.db.apply_initial_buy_fill_atomic(
                    pos, pending_key, tier_filled, order_ref,
                    pos.entry_price, self._estimate_leg_fee(pos.entry_price * pos.qty),
                    "全平期间晚到买入", remaining if keep else 0.0, progress, reverse_sell=reverse_sell,
                )
                if keep:
                    self._position_version += 1
            return closed, remaining
        finally:
            if acquired:
                self._end_symbol_exit(sym)

    def _buy_core_position(
        self,
        buy_usd: float,
        exec_date: str,
        reason: str,
        spec: ContractSpec,
        max_notional_budget: Optional[float] = None,
        max_cash_budget: Optional[float] = None,
    ) -> Optional[Dict]:
        """用闲置现金买入 CORE（QQQ）核心底仓，若已有底仓则按加权均价合并（B08/B09: 按标的加锁 + 分档硬预算）。"""
        core_sym = self._core_symbol()
        with self._symbol_lock(core_sym):
            bid1, ask1 = self.broker.get_book_ticker(core_sym)
            if ask1 <= 0:
                return None
            spread = (ask1 - bid1) / ask1
            max_spread = float(self.settings.get("liquidity", {}).get("max_spread_pct", 0.0025))
            if spread > max_spread:
                logger.warning("CORE %s 盘口价差过大 (%.3f%% > %.3f%%)，跳过本次买入", core_sym, spread * 100.0, max_spread * 100.0)
                return None

            exe_cfg = self.settings.get("execution", {})
            entry_slip = float(exe_cfg.get("entry_slippage_pct", 0.0015))
            retry_slip = float(exe_cfg.get("entry_retry_slippage_pct", 0.0025))
            tier1_px = round(ask1 * (1.0 + entry_slip), 2) if ask1 > 0 else ask1
            eff_notional_cap = float(max_notional_budget) if max_notional_budget is not None else float(buy_usd)
            buy_qty = floor_to_step(min(buy_usd, eff_notional_cap) / max(tier1_px, ask1), spec.step_size)
            if buy_qty < spec.min_qty or buy_qty * ask1 < spec.min_notional:
                return None

            # B01/B09/B11: get_book_ticker 后再次短锁复核是否中途被 /pause、/flatten、流水/快照降级、在途或未决买单抢占
            if not self._can_submit_new_buy():
                logger.warning("B01/B11: CORE %s 下单前最终门禁拦截（已暂停/熔断/降级/在途/未决买单），中止买入", core_sym)
                return None

            flatten_epoch_before = self._flatten_epoch
            cn_name = self.uni_map[core_sym].cn_name if core_sym in self.uni_map else "纳指100 ETF"
            submitted_keys, submitted, settled = self._buy_callbacks(exec_date, 0.0, cn_name)

            try:
                res = self._call_open_position_with_budget(
                    symbol=core_sym,
                    engine="CORE",
                    qty=buy_qty,
                    initial_sl=0.0,
                    spec=spec,
                    entry_slippage_pct=entry_slip,
                    retry_slippage_pct=retry_slip,
                    pull_tp_r=2.5,
                    sl_working_type=str(exe_cfg.get("sl_working_type", "CONTRACT_PRICE")),
                    sl_price_protect=bool(exe_cfg.get("sl_price_protect", True)),
                    max_notional_budget=eff_notional_cap,
                    max_cash_budget=max_cash_budget,
                    pre_submit_check=lambda: self._can_submit_new_buy(submitted_keys[-1] if submitted_keys else None),
                    on_order_submitted=submitted, on_order_settled=settled,
                )
            except Exception:
                with self._op_lock:
                    orders = self._get_pending_buy_orders()
                    for key in submitted_keys:
                        self._book_prior_buy(key, orders.get(key, {}), exec_date)
                raise
            pending_key, tier_filled, _ = self._finish_buy_submission(
                res, submitted_keys, core_sym, "CORE", tier1_px, exec_date, 0.0, cn_name,
            )
            has_fill = res.filled_qty > 0 and (res.success or res.action == "EQUITY_OPEN_PENDING_UNKNOWN")

            with self._op_lock:
                self.db.log_audit("CORE_BUY", core_sym, {"buy_usd": round(buy_usd, 2), "qty": buy_qty, "reason": reason}, res.__dict__)
                if not has_fill:
                    return None

                filled = res.filled_qty
                pos = PositionRecord(core_sym, cn_name, "CORE", filled, res.avg_price, 0.0, 0.0,
                                     None, res.avg_price, "MACRO_SHIELD", "", exec_date)
                late = self._flatten_epoch != flatten_epoch_before
                if not late:
                    self.db.apply_initial_buy_fill_atomic(
                        pos, pending_key, tier_filled, res.order_id or uuid.uuid4().hex, ask1,
                        self._estimate_leg_fee(res.avg_price * filled), reason, filled,
                    )
                    self._position_version += 1
            # 晚到买单的行情与反手委托必须在操作锁外执行。
            if late:
                exit_slip = float(exe_cfg.get("exit_slippage_pct", 0.0015))
                late_filled = float(res.filled_qty)
                closed_late, rem_late = self._close_late_buy(
                    pos, spec, exit_slip, pending_key, tier_filled, res.order_id or uuid.uuid4().hex,
                )
                self.notifier.send_message(
                    f"🛡️ <b>[全平期间晚到买单处理] {core_sym}</b>\n"
                    f"晚到成交 {late_filled:.4f} 股 @ {res.avg_price:.2f} → 已反手平仓 {closed_late:.4f} 股"
                    + (f"，剩余 {rem_late:.4f} 股仍需核查！" if rem_late >= spec.min_qty else "（已完全清零）。")
                )
                return None

            self._check_and_alert_us_slippage()
            return {"action": "BUY", "symbol": core_sym, "qty": filled, "avg_price": res.avg_price, "reason": reason}

    def _alert_core_sell_failure(self, title: str, qty: float, detail: str, *, incomplete: bool = False) -> None:
        """发送前移除签名链接、令牌和密钥，再限制长度并转义 Telegram HTML。"""
        safe = re.sub(r"https?://\S+", "[链接已隐藏]", str(detail), flags=re.I)
        safe = re.sub(
            r"""(?i)(?:x-mbx-apikey|api[_-]?(?:key|secret)|secret|signature|token|authorization|password)["']?\s*[:=]\s*(?:bearer\s+)?["']?[^\s&,;"']+""",
            "***", safe,
        )
        for key in ("api_key", "api_secret"):
            value = getattr(self.broker, key, None)
            if isinstance(value, str) and value:
                safe = safe.replace(value, "***")
        icon = "⚠️" if incomplete else "🚨"
        self.notifier.send_message(
            f"{icon} <b>[紧急告警 · {title}]</b>\n"
            f"{self._core_symbol()} 目标 {qty:.9f} 股，{html.escape(safe[:360])}"
        )

    def _rebalance_core_sweep(
        self,
        exec_date: str,
        dry_run: bool,
        allow_buy: bool = True,
        core_cap_mult: float = 1.0,
    ) -> Dict:
        """核卫闲钱动态扫入再平衡（严格零杠杆 + 宏观三态系数 + H1 回撤上限 + 5% 调仓死区）。"""
        core_sym = self._core_symbol()
        breaker_active = self.db.get_state("breaker_latched", "0") == "1"
        regime, shield_frac = self._get_core_shield_frac()
        if regime == -99 and (not breaker_active):
            return {"action": "SKIP_MACRO_UNINITIALIZED", "symbol": core_sym}
        if shield_frac > 0.0 and core_cap_mult < 1.0:
            shield_frac = min(shield_frac, max(0.0, float(core_cap_mult)))
        open_pos = self.db.get_open_positions()
        core_pos = open_pos.get(core_sym)
        if core_pos and core_pos.engine != "CORE":
            return {"action": "SKIP_NON_CORE_CONFLICT", "symbol": core_sym}

        liquidating = shield_frac <= 0 and core_pos is not None and core_pos.qty > 0
        failure_info: Dict[str, Any] = {}

        def bear_failure(detail: str, action: str = "LIQUIDATE_BEAR_FAILED") -> Dict:
            if liquidating and not dry_run and not failure_info.get("pending") and failure_info.get("code") != "already_closed":
                with self._op_lock:
                    pending = core_sym in self._get_pending_sell_orders()
                if not pending:
                    self._alert_core_sell_failure("核卫深熊清仓失败", core_pos.qty, detail)
            return {"action": action, "symbol": core_sym}

        try:
            spec = self.broker.get_contract_specs([core_sym]).get(core_sym)
        except Exception as exc:
            if not liquidating:
                raise
            return bear_failure(f"查询规格 get_contract_specs 异常 {exc}")
        if not spec or (spec.status != "TRADING" and not (spec.status == "SELL_ONLY" and shield_frac <= 0)):
            return bear_failure("标的不可交易或规格缺失", "SKIP_UNAVAILABLE")

        if shield_frac <= 0.0:
            if not liquidating:
                return {"action": "HOLD_ZERO_BEAR", "regime": regime, "shield_frac": shield_frac}
            if dry_run:
                return {"action": "DRY_LIQUIDATE_BEAR", "symbol": core_sym, "qty": core_pos.qty, "regime": regime}
            sold = self._sell_core_position(core_pos.qty, exec_date, "宏观深熊护盾清零QQQ底仓", spec,
                                            failure_info=failure_info)
            if not sold:
                return bear_failure(failure_info.get("reason", "卖单无成交"))
            if sold.get("pending"):
                return sold
            if sold.get("fully_closed"):
                self.notifier.send_message(
                    f"🛡️ <b>[核卫深熊避险] 已清零 {core_sym} 底仓</b>\n"
                    f"宏观状态=深熊({regime}) | 卖出 {sold['qty']:.9f} 股 @ {sold['avg_price']:.2f}"
                )
            else:
                self._alert_core_sell_failure(
                    "核卫深熊清仓未完成", core_pos.qty,
                    f"已卖 {sold['qty']:.9f} 股，剩余 {sold['remaining_qty']:.9f} 股。{failure_info.get('execution_message', '')}",
                    incomplete=True,
                )
            return sold

        bid1, ask1 = self.broker.get_book_ticker(core_sym)
        mid_px = (bid1 + ask1) / 2.0
        acc = self.broker.get_account_snapshot()
        # B01: 实时快照出现降级或在途时，禁止按缺腿净值做任何比例买卖
        if (
            getattr(acc, "earn_degraded", False)
            or getattr(acc, "unsettled_degraded", False)
            or getattr(acc, "valuation_fallback", False)
            or self._get_pending_earn_op() is not None
            or (self.mode != "paper" and self.db.get_state("flow_sync_degraded", "0") == "1")
        ):
            logger.warning("B01: 核卫再平衡实时快照/流水不可信或在途，跳过本次再平衡")
            return {"action": "SKIP_UNTRUSTED_SNAPSHOT", "symbol": core_sym}
        cap = float(self.settings.get("capital", {}).get("capital_cap_usdt", 0.0))
        eff_eq = min(acc.total_margin_balance, cap) if (cap and cap > 0) else acc.total_margin_balance
        if eff_eq <= 0:
            return {"action": "SKIP_ZERO_EQUITY"}

        cur_qqq_val = (core_pos.qty * mid_px) if core_pos else 0.0
        reserved_buy_val = self._reserved_buy_notional()
        sat_val = max(0.0, acc.total_notional - cur_qqq_val) + reserved_buy_val
        free_budget = max(0.0, eff_eq - sat_val)
        max_qqq_pct = float(self.core_cfg.get("max_qqq_pct", 1.0))
        max_lev = float(self.settings.get("capital", {}).get("max_total_leverage", 1.0) or 1.0)
        target_qqq_val = min(free_budget, eff_eq * max_qqq_pct) * shield_frac
        diff = target_qqq_val - cur_qqq_val
        deadband = float(self.core_cfg.get("rebalance_deadband_pct", 0.05))

        over_cap = (sat_val > 1e-6) and ((sat_val + cur_qqq_val) > (eff_eq * max_lev * 1.0005))
        flip_on = (cur_qqq_val <= 1e-6) and (target_qqq_val >= deadband * eff_eq)
        big_drift = abs(diff) >= deadband * eff_eq
        if not (flip_on or big_drift or over_cap):
            return {
                "action": "HOLD_DEADBAND",
                "regime": regime,
                "cur_qqq_usd": round(cur_qqq_val, 2),
                "target_qqq_usd": round(target_qqq_val, 2),
            }

        if diff > 0.0:
            if (not allow_buy) or (not self._can_submit_new_buy()):
                return {"action": "SKIP_BUY_HALTED", "regime": regime, "target_qqq_usd": round(target_qqq_val, 2)}
            if (not dry_run) and self.mode != "paper" and is_us_settlement_blackout_now():
                logger.warning("4.5: 美东 19:00-20:00 清算空窗禁止买入 QQQ 核心仓")
                return {"action": "SKIP_SETTLEMENT_BLACKOUT", "symbol": core_sym}
            quote_asset = self._equity_quote_asset()
            quote_free = self._quote_cash_available(acc, quote_asset)
            rem_cap_usd = max(0.0, eff_eq * max_lev - sat_val - cur_qqq_val)
            avail_cash = max(0.0, min(quote_free, rem_cap_usd))
            buy_usd = min(diff, avail_cash)
            if buy_usd < spec.min_notional:
                return {"action": "SKIP_LOW_CASH", "avail_cash": round(avail_cash, 2)}
            if dry_run:
                return {"action": "DRY_BUY", "symbol": core_sym, "buy_usd": round(buy_usd, 2), "regime": regime}
            bought = self._buy_core_position(
                buy_usd,
                exec_date,
                f"核卫闲钱扫入(宏观={regime}/系数={shield_frac:.0%})",
                spec,
                max_notional_budget=min(diff, rem_cap_usd),
                max_cash_budget=quote_free,
            )
            return bought or {"action": "BUY_SKIPPED", "symbol": core_sym}

        if core_pos and core_pos.qty > 0:
            sell_usd = min(-diff, cur_qqq_val)
            sell_qty = floor_to_step(min(core_pos.qty, sell_usd / max(bid1, 1e-6)), spec.step_size)
            if dry_run:
                return {"action": "DRY_SELL", "symbol": core_sym, "sell_qty": sell_qty, "regime": regime}
            sold = self._sell_core_position(
                sell_qty, exec_date, f"核卫宏观降档减仓(宏观={regime}/系数={shield_frac:.0%})", spec,
                failure_info=failure_info,
            )
            if (diff < 0 and sell_qty >= spec.min_qty and not failure_info.get("pending")
                    and failure_info.get("code") != "already_closed"
                    and (not sold or (not sold.get("target_met") and not sold.get("pending")))):
                detail = (f"已卖 {sold['qty']:.9f} 股。{failure_info.get('execution_message', '')}" if sold
                          else failure_info.get("reason", "卖单无成交"))
                self._alert_core_sell_failure("核卫降档减仓失败", sell_qty, detail)
            return sold or {"action": "SELL_SKIPPED", "symbol": core_sym}

        return {"action": "NOOP", "regime": regime}

    def _apply_breaker_core_action(
        self, exec_date: str, dry_run: bool, *, failure_info: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict]:
        """触发回撤熔断锁存时，按实证最优参数 breaker_core_target_mult（默认 0.0 同步清零）联动减持存量 QQQ 核心仓。"""
        if not self._is_core_sweep_active():
            return None
        target_mult = float(self.core_cfg.get("breaker_core_target_mult", 0.0))
        if target_mult >= 0.999:
            return {"action": "BREAKER_HOLD_CORE", "target_mult": target_mult}
        core_sym = self._core_symbol()
        with self._op_lock:
            core_pos = self.db.get_open_positions().get(core_sym)
            if not core_pos or core_pos.engine != "CORE" or core_pos.qty <= 0:
                return {"action": "BREAKER_CORE_EMPTY", "target_mult": target_mult}
            target_keep_d = Decimal(0)
            if target_mult > 0.001:
                # 同一轮熔断在部分成交或重启后仍以首次锁存的绝对股数为准。
                try:
                    target_keep_d = Decimal(self.db.get_state("breaker_core_target_qty", "") or "-1")
                except InvalidOperation:
                    target_keep_d = Decimal(-1)
                if not target_keep_d.is_finite() or target_keep_d < 0:
                    target_keep_d = Decimal(str(core_pos.qty)) * Decimal(str(max(0.0, target_mult)))
                    if not dry_run:
                        self.db.set_state("breaker_core_target_qty", f"{target_keep_d:.9f}")
        specs = self.broker.get_contract_specs([core_sym])
        spec = specs.get(core_sym)
        if not spec or spec.status not in ("TRADING", "SELL_ONLY"):
            if failure_info is not None:
                failure_info.update(code="unavailable", reason="标的不可交易或规格缺失")
            return {"action": "BREAKER_CORE_NO_SPEC", "symbol": core_sym}
        sell_qty_d = max(Decimal(0), Decimal(str(core_pos.qty)) - target_keep_d)
        step_d = Decimal(str(spec.step_size))
        sell_qty = float((sell_qty_d / step_d).to_integral_value(rounding=ROUND_DOWN) * step_d)
        if sell_qty < spec.min_qty:
            if target_mult > 0.001:
                return {"action": "BREAKER_CORE_TARGET_MET", "symbol": core_sym,
                        "target_qty": float(target_keep_d), "remaining_qty": core_pos.qty}
            return {"action": "BREAKER_CORE_DUST", "symbol": core_sym}
        if dry_run:
            return {"action": "DRY_BREAKER_SELL_CORE", "symbol": core_sym, "sell_qty": sell_qty, "target_mult": target_mult}
        reason = f"回撤熔断锁存联动减持QQQ核心仓(目标保留{target_mult*100:.0f}%)"
        local_fail = failure_info if failure_info is not None else {}
        res = self._sell_core_position(
            sell_qty, exec_date, reason, spec, failure_info=local_fail, allow_dust_sweep=(target_mult <= 0.001),
        )
        if res is None and target_mult > 0.001 and local_fail.get("code") == "below_minimum":
            return {"action": "BREAKER_CORE_TARGET_MET", "symbol": core_sym,
                    "target_qty": float(target_keep_d), "remaining_qty": core_pos.qty}
        return res

    def _ensure_breaker_core_liquidated(self, exec_date: str, dry_run: bool = False) -> Optional[Dict]:
        """熔断锁存后持续收敛 QQQ 核心仓直至达标并持久化 breaker_core_done=1（异常时不放弃，下轮重试）。"""
        lock = self.__dict__.setdefault("_breaker_core_lock", threading.Lock())
        if dry_run:
            return self._run_breaker_core_liquidation(exec_date, dry_run=True)
        # 锁序固定为熔断锁 → 操作锁。卖出、完成标记和建议发送均由同一线程收尾。
        with lock:
            core_sym = self._core_symbol()
            with self._op_lock:
                if self.db.get_state("breaker_core_done", "0") == "1":
                    return {"action": "BREAKER_CORE_ALREADY_DONE", "symbol": core_sym}
            return self._run_breaker_core_liquidation(exec_date, dry_run=False)

    def _run_breaker_core_liquidation(self, exec_date: str, dry_run: bool) -> Optional[Dict]:
        core_sym = self._core_symbol()
        if not self._is_core_sweep_active():
            if not dry_run:
                with self._op_lock:
                    pending = self._get_pending_sell_orders()
                    if core_sym in pending or "_corrupt" in pending:
                        self.db.set_state("breaker_core_done", "0")
                    else:
                        self.db.set_states_atomic({"breaker_core_done": "1", "breaker_core_target_qty": ""})
            return None
        target_mult = float(self.core_cfg.get("breaker_core_target_mult", 0.0))
        failure_info: Dict[str, Any] = {}
        try:
            res = self._apply_breaker_core_action(exec_date, dry_run=dry_run, failure_info=failure_info)
        except Exception as exc:
            failure_info.update(code="exception", reason=str(exc))
            res = {"action": "BREAKER_CORE_RETRY_PENDING", "symbol": core_sym}
        if dry_run:
            return res

        act = (res or {}).get("action")
        with self._op_lock:
            orders = self._get_pending_sell_orders()
            pending = core_sym in orders or failure_info.get("pending") or (res or {}).get("pending")
            pos = self.db.get_open_positions().get(core_sym)
            remaining = pos.qty if pos and pos.engine == "CORE" else 0.0
            complete = (act in ("BREAKER_HOLD_CORE", "BREAKER_CORE_TARGET_MET") or remaining <= 0 or
                        (target_mult > 0.001 and act == "SELL" and res.get("target_met")))
            done = bool(not pending and "_corrupt" not in orders and complete)
            if done:
                self.db.set_states_atomic({"breaker_core_done": "1", "breaker_core_target_qty": ""})
            else:
                self.db.set_state("breaker_core_done", "0")
            now = time.monotonic()
            alert = (not done and not pending and failure_info.get("code") != "already_closed"
                     and now - self._breaker_failure_alert_ts >= 60)
            if alert:
                self._breaker_failure_alert_ts = now
        if alert:
            detail = failure_info.get("reason") or failure_info.get("execution_message") or "减持未达目标"
            self._alert_core_sell_failure("熔断清仓失败", remaining, detail)
        if done and act == "SELL" and (res.get("fully_closed") if target_mult <= 0.001 else res.get("target_met")):
            sold_b = float(res.get("qty", 0.0) or 0.0) * float(res.get("avg_price", 0.0) or 0.0)
            key = "pending_manual_earn_advice_json"
            with self._op_lock:
                pending_sw_raw = self.db.get_state(key, "")
            res["_manual_earn_advice_attempted"] = True
            adv_b = self._notify_manual_earn_advice(
                trigger_reason=f"熔断清零 QQQ 后资金扫描({exec_date})",
                sold_qqq_usd=sold_b,
                force_latched_bear=(target_mult <= 0.001),
            )
            if adv_b is not None:
                res["manual_earn_advice"] = adv_b
                if adv_b.get("action") != "DEGRADED":
                    with self._op_lock:
                        if pending_sw_raw and self.db.get_state(key, "") == pending_sw_raw:
                            self.db.set_state(key, "")
                    res["_manual_earn_advice_sent"] = True
        return res

    @staticmethod
    def _capture_breaker_advice(state: Dict, result: Optional[Dict]) -> None:
        if result and result.get("_manual_earn_advice_attempted"):
            state["_manual_earn_advice_attempted"] = True
            if result.get("_manual_earn_advice_sent"):
                state["_manual_earn_advice_sent"] = True

    @staticmethod
    def _regime_label_short(regime: int, shield_frac: float) -> str:
        """返回大白话短模式标签（含目标仓位系数）。"""
        if shield_frac <= 0.0 or regime <= 0:
            return "深熊空仓 (0%)"
        if shield_frac >= 0.999 or regime == 2:
            return "强牛满配 (100%)"
        return f"谨慎半配 ({shield_frac * 100:.0f}%)"

    def _compute_manual_earn_advice(
        self,
        acc: AccountSnapshot,
        regime: int,
        shield_frac: float,
        prev_regime: Optional[int] = None,
        sold_qqq_usd: float = 0.0,
        trigger_reason: str = "",
        force_latched_bear: bool = False,
    ) -> Dict[str, Any]:
        """纯只读计算方案 1 精确活期转入/赎回金额，绝不发单、不修改任何状态。"""
        quote_asset = self._equity_quote_asset()
        funding_free = max(0.0, float(self._quote_cash_available(acc, quote_asset)))
        earn_bal = max(0.0, float(getattr(acc, "earn_balance_total", 0.0) or 0.0))
        unsettled_cash = max(0.0, float(getattr(acc, "unsettled_cash_total", 0.0) or 0.0))
        hold_notional = max(0.0, float(getattr(acc, "total_notional", 0.0) or 0.0))
        total_eq = max(0.0, float(getattr(acc, "total_margin_balance", 0.0) or 0.0))

        cap = float((self.settings.get("capital") or {}).get("capital_cap_usdt", 0.0) or 0.0)
        eff_eq = min(total_eq, cap) if cap > 0.0 else total_eq
        reserve_bear = float(self.earn_sweep_cfg.get("reserve_cash_usdt", 20.0) or 20.0)
        min_action_usdc = float(self.earn_sweep_cfg.get("manual_earn_min_action_usdt", 1000.0) or 1000.0)

        eff_shield = 0.0 if force_latched_bear else max(0.0, float(shield_frac))
        mode_label = (
            "熔断避险清零 (0%)"
            if force_latched_bear
            else self._regime_label_short(regime, eff_shield)
        )
        prev_label = ""
        if prev_regime is not None and prev_regime in (-1, 0, 1, 2):
            if prev_regime == 2:
                prev_sh = float(self.core_cfg.get("regime2_mult", 1.0))
            elif prev_regime == 1:
                prev_sh = float(self.core_cfg.get("regime1_mult", 0.5))
            else:
                prev_sh = float(self.core_cfg.get("regime_bear_mult", 0.0))
            prev_label = self._regime_label_short(prev_regime, prev_sh)

        degraded = bool(
            getattr(acc, "earn_degraded", False)
            or getattr(acc, "unsettled_degraded", False)
            or getattr(acc, "valuation_fallback", False)
        )
        base_out: Dict[str, Any] = {
            "action": "DEGRADED",
            "quote_asset": quote_asset,
            "mode_label": mode_label,
            "prev_label": prev_label,
            "funding_free": round(funding_free, 2),
            "earn_bal": round(earn_bal, 2),
            "unsettled_cash": round(unsettled_cash, 2),
            "hold_notional": round(hold_notional, 2),
            "total_eq": round(total_eq, 2),
            "eff_eq": round(eff_eq, 2),
            "capital_cap_usdt": round(cap, 2),
            "required_funding": 0.0,
            "transfer_now": 0.0,
            "transfer_after_settle": 0.0,
            "redeem_now": 0.0,
            "min_action_usdc": round(min_action_usdc, 2),
            "sold_qqq_usd": round(max(0.0, float(sold_qqq_usd or 0.0)), 2),
            "trigger_reason": str(trigger_reason or ""),
            "regime": int(regime),
            "shield_frac": round(eff_shield, 4),
        }
        if degraded:
            return base_out

        def _floor2(v: float) -> float:
            return max(0.0, math.floor(max(0.0, v) * 100.0 + 1e-9) / 100.0)

        def _ceil2(v: float) -> float:
            return max(0.0, math.ceil(max(0.0, v) * 100.0 - 1e-9) / 100.0)

        if eff_shield <= 0.0:
            required_funding = round(reserve_bear, 2)
            transfer_now = _floor2(funding_free - required_funding)
            transfer_after_settle = _floor2(funding_free + unsettled_cash - required_funding)
            redeem_now = 0.0
            if transfer_now >= min_action_usdc:
                action = "TRANSFER_TO_EARN"
            elif transfer_after_settle >= min_action_usdc:
                action = "WAIT_SETTLE_THEN_TRANSFER"
            else:
                action = "HOLD_BELOW_THRESHOLD"
        elif eff_shield < 0.999:
            required_funding = max(round(reserve_bear, 2), round(eff_eq * 0.25, 2))
            target_active_pool = eff_eq * min(1.0, eff_shield + 0.25)
            need_in_funding = max(required_funding, max(0.0, target_active_pool - hold_notional))
            transfer_now = _floor2(funding_free - need_in_funding)
            transfer_after_settle = _floor2(funding_free + unsettled_cash - need_in_funding)
            funding_deficit = max(0.0, need_in_funding - funding_free - unsettled_cash)
            redeem_now = (
                min(round(earn_bal, 2), _ceil2(funding_deficit))
                if (funding_deficit >= 1.0 and earn_bal >= 1.0)
                else 0.0
            )
            if redeem_now >= 1.0:
                action = "REDEEM_TO_FUNDING"
                required_funding = round(need_in_funding, 2)
            elif transfer_now >= min_action_usdc:
                action = "TRANSFER_TO_EARN"
                required_funding = round(need_in_funding, 2)
            elif transfer_after_settle >= min_action_usdc:
                action = "WAIT_SETTLE_THEN_TRANSFER"
                required_funding = round(need_in_funding, 2)
            else:
                action = "HOLD_BELOW_THRESHOLD"
                required_funding = round(need_in_funding, 2)
        else:
            required_funding = round(max(0.0, eff_eq - hold_notional), 2)
            if cap > 0.0:
                transfer_now = _floor2(funding_free - required_funding)
                transfer_after_settle = _floor2(funding_free + unsettled_cash - required_funding)
                deficit = max(0.0, required_funding - funding_free - unsettled_cash)
                redeem_now = (
                    min(round(earn_bal, 2), _ceil2(deficit))
                    if (deficit >= 1.0 and earn_bal >= 1.0)
                    else 0.0
                )
            else:
                transfer_now = 0.0
                transfer_after_settle = 0.0
                redeem_now = round(earn_bal, 2) if earn_bal >= 1.0 else 0.0
            if redeem_now >= 1.0:
                action = "REDEEM_TO_FUNDING"
            elif cap > 0.0 and transfer_now >= min_action_usdc:
                action = "TRANSFER_TO_EARN"
            else:
                action = "ALL_IN_FUNDING"

        base_out.update(
            {
                "action": action,
                "required_funding": round(required_funding, 2),
                "transfer_now": round(transfer_now, 2),
                "transfer_after_settle": round(transfer_after_settle, 2),
                "redeem_now": round(redeem_now, 2),
            }
        )
        return base_out

    def _format_manual_earn_advice_card(self, advice: Dict[str, Any]) -> str:
        """格式化精确数字的 Telegram 活期资金调拨建议卡片。"""
        qa = str(advice.get("quote_asset") or "USDC")
        trig = html.escape(str(advice.get("trigger_reason") or "资金扫描"))
        mode_lbl = html.escape(str(advice.get("mode_label") or ""))
        prev_lbl = html.escape(str(advice.get("prev_label") or ""))
        sold_qqq = float(advice.get("sold_qqq_usd") or 0.0)
        total_eq = float(advice.get("total_eq") or 0.0)
        eff_eq = float(advice.get("eff_eq") or 0.0)
        hold_notional = float(advice.get("hold_notional") or 0.0)
        funding_free = float(advice.get("funding_free") or 0.0)
        earn_bal = float(advice.get("earn_bal") or 0.0)
        unsettled = float(advice.get("unsettled_cash") or 0.0)
        req_f = float(advice.get("required_funding") or 0.0)
        t_now = float(advice.get("transfer_now") or 0.0)
        t_after = float(advice.get("transfer_after_settle") or 0.0)
        r_now = float(advice.get("redeem_now") or 0.0)
        min_act = float(advice.get("min_action_usdc") or 1000.0)
        act = str(advice.get("action") or "DEGRADED")

        lines = [f"💰 <b>[美股活期资金调拨建议] {trig}</b>"]
        if prev_lbl and prev_lbl != mode_lbl:
            lines.append(f"模式切换: {prev_lbl} → <b>{mode_lbl}</b>")
        else:
            lines.append(f"当前模式: <b>{mode_lbl}</b>")
        if sold_qqq >= 0.01:
            lines.append(f"刚卖出 QQQ: <b>{sold_qqq:,.2f} {qa}</b>")
        lines.append(
            f"资金扫描: 总净值 {total_eq:,.2f}U | 有效本金 {eff_eq:,.2f}U | 股票持仓 {hold_notional:,.2f}U"
        )
        w_line = f"钱包分布: Funding可用 <b>{funding_free:,.2f} {qa}</b> | Simple Earn <b>{earn_bal:,.2f} {qa}</b>"
        if unsettled >= 0.01:
            w_line += f" | 待结算 <b>{unsettled:,.2f} {qa}</b>"
        lines.append(w_line)

        if act == "DEGRADED":
            lines.append(
                "⚠️ <b>余额快照降级</b>: 当前无法精确计算可转金额，请直接打开币安 App 核对 Funding 与 Simple Earn 余额后再按规则手动操作。"
            )
        elif act == "TRANSFER_TO_EARN":
            lines.append(
                f"✅ <b>建议立即转入活期: {t_now:,.2f} {qa}</b>\n"
                f"操作路径: 币安 App 美股子账号 → Funding 转出 <b>{t_now:,.2f} {qa}</b> → Spot → 申购 Simple Earn 活期"
                f"（Funding 保留 <b>{req_f:,.2f} {qa}</b>）"
            )
            if unsettled >= 0.01 and t_after > t_now + 0.01:
                lines.append(
                    f"⏳ 另有 <b>{unsettled:,.2f} {qa}</b> 卖股待结算，到账后可追加转入（累计可转 <b>{t_after:,.2f} {qa}</b>）。"
                )
        elif act == "WAIT_SETTLE_THEN_TRANSFER":
            lines.append(
                f"⏳ <b>卖股资金待结算</b>: 当前已结算可转 <b>{t_now:,.2f} {qa}</b>，另有 <b>{unsettled:,.2f} {qa}</b> 待结算；"
                f"到账后建议将 <b>{t_after:,.2f} {qa}</b> 从 Funding → Spot → 申购 Simple Earn 活期"
                f"（Funding 保留 <b>{req_f:,.2f} {qa}</b>）。"
            )
        elif act == "HOLD_BELOW_THRESHOLD":
            lines.append(
                f"💤 <b>暂无需搬钱</b>: 当前可转额 <b>{t_now:,.2f} {qa}</b>（Funding 须留 <b>{req_f:,.2f} {qa}</b>），"
                f"未达 <b>{min_act:,.0f} {qa}</b> 动手门槛，留在 Funding 即可。"
            )
        elif act == "REDEEM_TO_FUNDING":
            lines.append(
                f"🔔 <b>建议立即从活期赎回: {r_now:,.2f} {qa}</b>\n"
                f"操作路径: 币安 App 美股子账号 → Simple Earn 活期赎回 <b>{r_now:,.2f} {qa}</b> → Spot → 划转回 Funding"
                f"（供开盘自动扫入 QQQ / 开仓，Funding 目标至少 <b>{req_f:,.2f} {qa}</b>）"
            )
        else:
            lines.append(
                f"✅ <b>资金已全部就位</b>: 当前处于强牛满配，Simple Earn 余额 <b>{earn_bal:,.2f} {qa}</b>，无需手动调拨。"
            )
        return "\n".join(lines)

    def _notify_manual_earn_advice(
        self,
        trigger_reason: str,
        prev_regime: Optional[int] = None,
        sold_qqq_usd: float = 0.0,
        force_latched_bear: bool = False,
        regime_override: Optional[int] = None,
        shield_override: Optional[float] = None,
        force_send: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """锁外扫描最新资金快照并推送精确活期调拨建议卡片（全异常隔离，绝不影响主交易流）。"""
        try:
            if (not force_send) and ((not self._is_core_sweep_active()) or ((self.earn_sweep_cfg.get("enabled") is True and self.mode == "live") or self._is_simple_earn_auto_sweep_active())):
                return None
            if regime_override is not None and shield_override is not None:
                regime, shield_frac = int(regime_override), float(shield_override)
            else:
                with self._op_lock:
                    regime, shield_frac = self._get_core_shield_frac()
            if regime == -99:
                if force_send:
                    self.notifier.send_message(
                        "💰 <b>[美股活期资金调拨建议]</b>\n"
                        "⚠️ 尚未完成首次收盘宏观扫描，暂无法判定大盘模式；请待收盘扫描后再发送 /earn 查询。"
                    )
                return None
            with self._op_lock:
                latched_now = (
                    self.db.get_state("breaker_latched", "0") == "1"
                    and float(self.core_cfg.get("breaker_core_target_mult", 0.0)) <= 0.001
                )
            eff_latched = bool(force_latched_bear or latched_now)
            acc = self.broker.get_account_snapshot()
            advice = self._compute_manual_earn_advice(
                acc=acc,
                regime=regime,
                shield_frac=shield_frac,
                prev_regime=prev_regime,
                sold_qqq_usd=sold_qqq_usd,
                trigger_reason=trigger_reason,
                force_latched_bear=eff_latched,
            )
            if self.notifier.send_message(self._format_manual_earn_advice_card(advice)) is False:
                return None
            return advice
        except Exception as exc:
            logger.warning("推送手动活期资金调拨建议卡片异常（已隔离不影响主流程）: %s", exc)
            return None

    def _check_and_alert_us_slippage(self) -> Optional[Dict]:
        """美股非跳空执行滑点监控：最近 N 笔（默认 15 笔）ENTRY/SL/CORE 均滑点超阈值（默认 25 bps）告警，全异常隔离绝不中断主循环。"""
        try:
            mon = self.settings.get("monitoring") or {}
            win = max(1, int(mon.get("exec_slippage_alert_window") or 15))
            thr_bps = float(mon.get("exec_slippage_alert_bps") or 25.0)
            stats = self.db.get_recent_category_slippage_stats(["ENTRY", "SL", "CORE"], limit=win)
            if stats["count"] >= win and stats["avg_bps"] > thr_bps:
                today_str = now_et().strftime("%Y-%m-%d")
                if self.db.get_state("last_us_exec_slip_alert_date", "") != today_str:
                    self.db.set_state("last_us_exec_slip_alert_date", today_str)
                    self.notifier.send_message(
                        f"⚠️ <b>[{self.strategy.name} 非跳空执行滑点告警]</b>\n"
                        f"近 {stats['count']} 笔常规执行（开仓/常规止损/核卫）均滑点 <b>{stats['avg_bps']:+.1f} bps</b> "
                        f"(P50 {stats['p50_bps']:+.1f} / P90 {stats['p90_bps']:+.1f} / 最差 {stats['max_bps']:+.1f} bps)，"
                        f"已超过 {thr_bps:.0f} bps 红线（已自动剔除隔夜跳空 GAP_SL）。"
                    )
            return stats
        except Exception as exc:
            logger.warning("美股执行滑点告警检查异常（已隔离，不影响主交易流程）: %s", exc)
            return None

    def _apply_close_fill_to_position(
        self,
        pos: PositionRecord,
        res,
        spec: Optional[ContractSpec],
        trade_date: str,
        ref_px: float,
        reason: str,
        fill_side: str = "CLOSE",
        fill_category: str = "",
        pending_sell_orders: Optional[Dict] = None,
    ) -> Tuple[bool, float, float]:
        """按实际成交数量 filled_qty 扣减持仓，防止部分成交误判全平造成剩余裸仓（修复 E4）。"""
        pre_qty = pos.qty
        filled = float(res.filled_qty or 0.0)
        if filled <= 0.0:
            return False, 0.0, 0.0
        fee_est = self._estimate_leg_fee(pos.entry_price * filled) + self._estimate_leg_fee(res.avg_price * filled)
        rem_qty = max(0.0, float(Decimal(str(pre_qty)) - Decimal(str(filled))))
        if pending_sell_orders is None:
            pending_sell_orders = self._pending_sell_state_after_fill(pos.symbol, res)
        if pending_sell_orders is not None:
            is_fully_closed = not getattr(res, "is_partial", False) and (
                rem_qty <= 1e-8 or (pos.symbol not in pending_sell_orders and spec is not None
                                   and (rem_qty < spec.min_qty or rem_qty * res.avg_price < spec.min_notional))
            )
        else:
            is_fully_closed = (not getattr(res, "is_partial", False)) and (
                rem_qty < spec.min_qty or (rem_qty * res.avg_price < spec.min_notional)
            )
        state_kw = {}
        if pending_sell_orders is not None:
            state_kw["pending_sell_orders_json"] = json.dumps(pending_sell_orders, ensure_ascii=False) if pending_sell_orders else ""
        idem = f"US_CLOSE:{pos.symbol}:{res.order_id}:{pre_qty:.8f}:{filled:.8f}" if getattr(res, "order_id", "") else None
        applied, net_r = self.db.apply_close_position_atomic(
            pos=pos,
            exit_date=trade_date,
            exit_price=res.avg_price,
            filled_qty=filled,
            fee_usdt=fee_est,
            funding_usdt=0.0,
            exit_reason=reason,
            is_fully_closed=is_fully_closed,
            remaining_qty=rem_qty,
            record_fill=True,
            fill_side=fill_side,
            expected_price=ref_px if ref_px > 0 else res.avg_price,
            fill_fee_usdt=self._estimate_leg_fee(res.avg_price * filled),
            idempotency_key=idem,
            fill_category=fill_category,
            **state_kw,
        )
        if not applied:
            return False, 0.0, 0.0
        if not is_fully_closed:
            pos.qty = rem_qty
            self.notifier.send_message(
                f"⚠️ <b>[部分成交提醒] {pos.symbol}({pos.cn_name}) · {reason}</b>\n"
                f"已成交 {filled:.4f} 股 @ {res.avg_price:.2f}，剩余 <b>{rem_qty:.4f} 股</b> 仍保持 OPEN，待核查后继续处理。"
            )
        return is_fully_closed, filled, net_r

    def _get_pending_sell_orders(self) -> Dict[str, Dict[str, Any]]:
        try:
            orders = json.loads(self.db.get_state("pending_sell_orders_json", "") or "{}")
            if isinstance(orders, dict) and all(isinstance(v, dict) for v in orders.values()):
                return orders
        except (TypeError, ValueError):
            pass
        return {"_corrupt": {"symbol": "UNKNOWN", "status": "记录损坏"}}

    def _upsert_pending_sell_order(self, rec: Dict[str, Any]) -> None:
        with self._op_lock:
            orders = self._get_pending_sell_orders()
            orders[rec["symbol"]] = rec
            self.db.set_state("pending_sell_orders_json", json.dumps(orders, ensure_ascii=False))

    def _remove_pending_sell_order(self, sym: str) -> None:
        with self._op_lock:
            orders = self._get_pending_sell_orders()
            orders.pop(sym, None)
            self.db.set_state("pending_sell_orders_json", json.dumps(orders, ensure_ascii=False) if orders else "")

    def _alert_pending_sell(self, rec: Dict) -> None:
        sym = rec["symbol"]
        with self._op_lock:
            now = time.monotonic()
            if now - self._pending_sell_alert_ts.get(sym, -60.0) < 60:
                return
            self._pending_sell_alert_ts[sym] = now
        self.notifier.send_message(
            f"🚨 <b>[紧急告警 · 卖单未决] {sym}</b> 订单 {rec.get('order_id') or '未知'} "
            f"状态 {html.escape(str(rec.get('status')))}，已阻止重复卖出，请立即核查交易所成交与持仓。"
        )

    def _track_pending_sell(self, pos, res, qty: float, side: str, category: str) -> Dict:
        rec = {
            "symbol": pos.symbol, "engine": pos.engine, "cur_sl": pos.cur_sl,
            "order_id": str(getattr(res, "order_id", "") or ""),
            "client_order_id": str(getattr(res, "client_order_id", "") or ""),
            "requested_qty": float(getattr(res, "requested_qty", 0) or qty),
            "recorded_filled_qty": 0.0, "created_ms": int(time.time() * 1000),
            "status": getattr(res, "order_status", "") or "UNKNOWN",
            "side": side, "category": category,
            "protect_remainder": self._sell_protect_remainder(res),
        }
        if pos.engine == "?":
            rec["expected_price"] = getattr(pos, "expected_price", 0.0)
        self._upsert_pending_sell_order(rec)
        self._alert_pending_sell(rec)
        return rec

    @staticmethod
    def _sell_pending(res) -> bool:
        status = str(getattr(res, "order_status", "") or "").upper()
        return (getattr(res, "action", "") in ("EQUITY_CLOSE_PENDING_CANCEL", "EQUITY_CLOSE_PENDING_UNKNOWN")
                or float(getattr(res, "unresolved_qty", 0.0) or 0.0) > 0
                or status not in ("", "FILLED", "CANCELED", "REJECTED", "EXPIRED"))

    @staticmethod
    def _sell_protect_remainder(res) -> bool:
        if hasattr(res, "_protect_remainder"):
            return bool(res._protect_remainder)
        return bool(getattr(res, "is_partial", False) and not SopBotEngine._sell_pending(res))

    def _submit_sell(self, pos, qty, spec, slip, side, category):
        """调用方持有标的退出权。先登记未决，再把本单已入账数量与持仓一起提交。"""
        try:
            res = self.broker.close_position_protective(pos.symbol, qty, spec, slip)
        except Exception as exc:
            # 真适配器已在发单边界拆分结果；兼容旧适配器直接抛出的传输异常。
            unknown = (isinstance(exc, OSError) or getattr(exc, "client_order_id", None)
                       or getattr(exc, "order_id", None)
                       or (isinstance(exc, BinanceAPIError)
                           and BinanceEquitySpotAdapter._is_unknown_outcome_api_error(exc)))
            rejected = not unknown
            if rejected:
                logger.warning("%s 卖单未提交或被拒绝: %s", pos.symbol, exc)
            res = ExecutionResult(
                False, pos.symbol, "EQUITY_CLOSE_REJECTED" if rejected else "EQUITY_CLOSE_PENDING_UNKNOWN",
                order_status="REJECTED" if rejected else "UNKNOWN", message=str(exc),
                order_id=str(getattr(exc, "order_id", "") or ""),
                client_order_id=str(getattr(exc, "client_order_id", "") or ""),
                unresolved_qty=0.0 if rejected else qty,
            )
        if self._sell_pending(res):
            self._track_pending_sell(pos, res, qty, side, category)
        return res

    def _pending_sell_state_after_fill(self, sym, res):
        if not self._sell_pending(res):
            return None
        orders = self._get_pending_sell_orders()
        last = getattr(res, "last_order_filled_qty", None)
        orders[sym]["recorded_filled_qty"] = float(res.filled_qty if last is None else last)
        return orders

    def _reconcile_pending_sell_orders(self) -> Dict[str, Dict]:
        """锁外查撤，按标的独占退出权。只有终态增量已记账才解除防重。"""
        terminal = ("FILLED", "CANCELED", "REJECTED", "EXPIRED")
        for sym, rec in self._get_pending_sell_orders().items():
            oid = rec.get("order_id")
            with self._op_lock:
                if sym in self._active_exit_syms or self._get_pending_sell_orders().get(sym) != rec:
                    continue
                self._active_exit_syms.add(sym)
            try:
                row = None
                if not oid:
                    row = self._find_submitted_order(sym, rec, "SELL")
                    if not row:
                        self._alert_pending_sell(rec)
                        continue
                    oid = rec["order_id"] = str(row["orderId"])
                    self._upsert_pending_sell_order(rec)
                st, fq, px = self._pending_order_detail(oid, rec, row)
                if str(st).upper() not in terminal:
                    try:
                        self.broker._cancel_order(oid)
                    except Exception as exc:
                        logger.warning("未决卖单 %s 撤单异常，继续复查: %s", oid, exc)
                    st, fq2, px2 = self._pending_order_detail(oid, rec)
                    if fq2 >= fq and px2 > 0:
                        px = px2
                    fq = max(fq, fq2)
                recorded = float(rec.get("recorded_filled_qty") or 0.0)
                if (str(st).upper() not in terminal or not math.isfinite(float(fq))
                        or float(fq) < recorded - 1e-8 or (str(st).upper() == "FILLED" and not fq)):
                    self._alert_pending_sell(rec)
                    continue
                delta = float(Decimal(str(fq)) - Decimal(str(recorded)))
                if delta <= 1e-8:
                    delta = 0.0
                trail = bool(rec.get("trail_date") and rec.get("fill_id"))
                spec = None
                if not trail:
                    try:
                        spec = self._get_cached_contract_specs([sym]).get(sym)
                    except Exception as exc:
                        logger.warning("%s 终态对账精度查询失败: %s", sym, exc)
                        spec = self._specs_cache.get(sym)
                min_qty = rec["min_qty"] if trail else (spec.min_qty if spec else 0.0)
                min_notional = rec["min_notional"] if trail else (spec.min_notional if spec else 0.0)
                protect = bool(rec.get("protect_remainder"))
                # 仅当终态将核销超过一格的残仓时复核。持有标的退出权，钱包请求在操作锁外。
                check_balance = getattr(self.broker, "_get_funding_symbol_balance", None)
                if not protect and callable(check_balance):
                    pos = self.db.get_open_positions().get(sym)
                    if pos:
                        rem = Decimal(str(pos.qty)) - Decimal(str(delta))
                        if rem > Decimal("1e-8") and (
                            float(rem) < min_qty or (px > 0 and float(rem) * px < min_notional)
                        ):
                            bal = check_balance(sym, fast=True)
                            protect = bool(bal is not None and bal[2] and bal[0] + bal[1] > Decimal("1e-7"))
                if trail:
                    with self._op_lock:
                        self._apply_trail_sell(rec, delta, px, now_et().strftime("%Y-%m-%d"),
                                               protect_remainder=protect)
                    self._pending_sell_alert_ts.pop(sym, None)
                    continue
                with self._op_lock:
                    if delta > 1e-8:
                        pos = self.db.get_open_positions().get(sym)
                        if not px or not math.isfinite(px) or px <= 0:
                            self._alert_pending_sell(rec)
                            continue
                        if rec.get("category") == "MANUAL_EXIT":
                            self.db.apply_manual_flatten_atomic(
                                sym, delta, px, float(rec.get("expected_price") or rec.get("cur_sl") or 0),
                                now_et().strftime("%Y-%m-%d"), "未决全平卖单终态增量成交", oid,
                                self._estimate_leg_fee, terminal_sell=rec,
                                min_qty=min_qty, min_notional=min_notional, protect_remainder=protect,
                            )
                        elif not pos and rec.get("engine") == "?":
                            # 孤儿仓没有本地持仓可扣。先幂等登记末档增量，再清理未决记录。
                            ref = float(rec.get("expected_price") or 0)
                            self.db.record_execution_fill(
                                now_et().strftime("%Y-%m-%d"), sym, "?", "CLOSE",
                                ref if ref > 0 else px, px, delta, self._estimate_leg_fee(px * delta),
                                "全平孤儿仓未决卖单终态增量成交", idempotency_key=f"US_ORPHAN_CLOSE:{sym}:{oid}",
                                direction=1, category="MANUAL_EXIT",
                            )
                            self._remove_pending_sell_order(sym)
                        elif not pos or delta > pos.qty + 1e-8:
                            self._alert_pending_sell(rec)
                            continue
                        else:
                            orders = self._get_pending_sell_orders()
                            orders.pop(sym)
                            result = ExecutionResult(
                                True, sym, "SELL_RECONCILED", delta, px, order_id=oid,
                                is_partial=protect and Decimal(str(pos.qty)) - Decimal(str(delta)) > Decimal("1e-8"),
                            )
                            _, applied, _ = self._apply_close_fill_to_position(
                                pos, result, spec, now_et().strftime("%Y-%m-%d"), rec.get("cur_sl", 0.0),
                                "未决卖单终态增量成交", fill_side=rec.get("side", "SL_CLOSE"),
                                fill_category=rec.get("category", "SL"), pending_sell_orders=orders,
                            )
                            if not applied:
                                self._alert_pending_sell(rec)
                                continue
                        self._position_version += 1
                    else:
                        pos = self.db.get_open_positions().get(sym)
                        if recorded > 0 and pos and (
                            pos.qty <= 1e-8 or (not protect and (
                                pos.qty < min_qty or (px > 0 and pos.qty * px < min_notional)
                            ))
                        ):
                            self.db.mark_position_closed(sym)
                            self._position_version += 1
                        self._remove_pending_sell_order(sym)
                    self._pending_sell_alert_ts.pop(sym, None)
            except Exception as exc:
                logger.warning("卖单 %s(%s) 对账异常，继续禁止重复卖出: %s", sym, oid, exc)
                self._alert_pending_sell(rec)
            finally:
                self._end_symbol_exit(sym)
        return self._get_pending_sell_orders()


    def run_client_sl_guard(self, force_session_open: bool = False) -> Dict:
        """美股现货专属 15 秒高频客户端止损守护（B08: 慢行情与平仓移出全局 _op_lock，按标的互斥防双卖，监控锁等待耗时）。"""
        self._reconcile_pending_sell_orders()
        t_lock_req = time.monotonic()
        with self._op_lock:
            lock_wait_sec = time.monotonic() - t_lock_req
            if lock_wait_sec > 2.0:
                logger.warning("B08: 15s 客户端止损守护等待 _op_lock 耗时 %.2fs (>2s)", lock_wait_sec)
            self._last_sl_guard_heartbeat_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if getattr(self.broker, "supports_native_stop_loss", True):
                return {"skipped": "native_stop_loss_enabled", "triggered": []}
            open_pos = self.db.get_open_positions()
            if not open_pos:
                self._sl_breach_ticks.clear()
                return {"skipped": "no_open_positions", "triggered": []}
            self._sync_tracked_positions_to_broker(open_pos)
            rth_only = bool(self.settings.get("execution", {}).get("sl_guard_rth_only", False))
            if not force_session_open:
                if rth_only and (not is_nyse_rth_now()):
                    return {"skipped": "outside_nyse_rth", "triggered": []}
                if (not rth_only) and (not is_us_equity_23x5_open()):
                    return {"skipped": "equity_market_closed", "triggered": []}
            self.db.set_state("sl_guard_last_heartbeat_utc", self._last_sl_guard_heartbeat_utc)
            sat_syms = [s for s, p in open_pos.items() if p.engine != "CORE" and p.cur_sl > 0]
            today_str = now_et().strftime("%Y-%m-%d")
            exe_cfg = self.settings.get("execution", {})
            exit_slip = float(exe_cfg.get("exit_slippage_pct", 0.0015))
            in_rth = True if force_session_open else is_nyse_rth_now()
            off_max_spread = float(exe_cfg.get("sl_guard_offhours_max_spread_pct", 0.008))
            off_confirm_ticks = max(2, int(exe_cfg.get("sl_guard_offhours_confirm_ticks", 3)))

        # 以下网络拉取与平仓全部在 _op_lock 之外执行（绝不被开盘慢快照/挂单排队阻塞）
        try:
            specs = self._get_cached_contract_specs(list(open_pos.keys()))
        except Exception as exc:
            with self._op_lock:
                self._sl_quote_fail_streak += 1
                self.db.set_state("sl_guard_quote_fail_streak", str(self._sl_quote_fail_streak))
                if self._sl_quote_fail_streak >= 20 and not self._sl_quote_alerted:
                    self._sl_quote_alerted = True
                    self.notifier.send_message(
                        f"🚨 <b>[{self.strategy.name} 15s止损守护连续故障]</b> 已连续 {self._sl_quote_fail_streak} 次拉取合约规格失败: {html.escape(str(exc)[:180])}"
                    )
            return {"checked": len(open_pos), "triggered": [], "error": str(exc)}

        triggered: List[Dict] = []
        tick_quote_failed = False

        for sym, pos in open_pos.items():
            if pos.engine == "CORE" or pos.cur_sl <= 0:
                continue
            try:
                bid1, ask1 = self.broker.get_book_ticker(sym)
            except Exception:
                tick_quote_failed = True
                continue
            if bid1 <= 0:
                tick_quote_failed = True
                continue

            # 1) 止损触发判定（P1-6: 非 RTH 夜盘增加宽点差虚价过滤与连续确认，防止 Blue Ocean 空盘虚价扫损）
            if bid1 <= pos.cur_sl:
                if (not in_rth) and ask1 > 0:
                    spread_pct = (ask1 - bid1) / ask1
                    mid_px = 0.5 * (bid1 + ask1)
                    if spread_pct > off_max_spread and ask1 > pos.cur_sl and mid_px > pos.cur_sl:
                        logger.warning(
                            "夜盘宽点差虚价过滤(%s): bid=%.2f ask=%.2f spread=%.2f%% > %.2f%% 且 mid=%.2f > SL=%.2f，忽略本跳",
                            sym, bid1, ask1, spread_pct * 100.0, off_max_spread * 100.0, mid_px, pos.cur_sl,
                        )
                        continue
                    ticks = self._sl_breach_ticks.get(sym, 0) + 1
                    self._sl_breach_ticks[sym] = ticks
                    if ticks == 1:
                        last_ok_ts = self._last_healthy_quote_ts.get(sym, 0.0)
                        crossed_gap_boundary = (last_ok_ts <= 0.0) or ((time.time() - last_ok_ts) > 120.0)
                        self._sl_breach_started_as_gap[sym] = bool(
                            pos.cur_sl > 0 and bid1 < pos.cur_sl * 0.992 and crossed_gap_boundary
                        )
                    should_fire = (ticks >= off_confirm_ticks) or (ask1 <= pos.cur_sl * 0.99)
                else:
                    ticks = self._sl_breach_ticks.get(sym, 0) + 1
                    self._sl_breach_ticks[sym] = ticks
                    if ticks == 1:
                        last_ok_ts = self._last_healthy_quote_ts.get(sym, 0.0)
                        crossed_gap_boundary = (last_ok_ts <= 0.0) or ((time.time() - last_ok_ts) > 120.0)
                        self._sl_breach_started_as_gap[sym] = bool(
                            pos.cur_sl > 0 and bid1 < pos.cur_sl * 0.992 and crossed_gap_boundary
                        )
                    deep_breach = bid1 <= pos.cur_sl * 0.995
                    should_fire = (ticks >= 2 or deep_breach)
                if should_fire:
                    spec = specs.get(sym)
                    if not spec:
                        continue
                    if not self._try_begin_symbol_exit(sym):
                        logger.info("15s 止损守护跳过并发平仓在途标的 %s", sym)
                        continue
                    try:
                        with self._op_lock:
                            fresh_pos = self.db.get_open_positions().get(sym)
                        if not fresh_pos or fresh_pos.qty <= 0 or fresh_pos.engine == "CORE":
                            continue
                        is_gap_sl = bool(self._sl_breach_started_as_gap.get(sym, False))
                        sl_side = "GAP_SL" if is_gap_sl else "SL_CLOSE"
                        sl_cat = "GAP_SL" if is_gap_sl else "SL"
                        res = self._submit_sell(fresh_pos, fresh_pos.qty, spec, exit_slip, sl_side, sl_cat)
                        if self._sell_pending(res) and not res.filled_qty:
                            continue
                        if res.filled_qty > 0:
                            sl_reason = (
                                f"客户端止损触发(跳空穿止损,bid={bid1:.2f})"
                                if is_gap_sl
                                else f"客户端实时止损触发(bid={bid1:.2f})"
                            )
                            sl_exp_px = fresh_pos.cur_sl
                            with self._op_lock:
                                fully_closed, filled_q, net_r = self._apply_close_fill_to_position(
                                    fresh_pos, res, spec, today_str, sl_exp_px, sl_reason,
                                    fill_side=sl_side, fill_category=sl_cat,
                                )
                                self._position_version += 1
                            if fully_closed:
                                self._sl_breach_ticks.pop(sym, None)
                                self._last_healthy_quote_ts.pop(sym, None)
                                self._sl_breach_started_as_gap.pop(sym, None)
                            triggered.append({
                                "symbol": sym, "reason": "CLIENT_SL", "exit_price": res.avg_price,
                                "filled_qty": filled_q, "fully_closed": fully_closed, "net_r": round(net_r, 2),
                            })
                            net_pct = ((res.avg_price - fresh_pos.entry_price) / fresh_pos.entry_price * 100.0) if fresh_pos.entry_price > 0 else 0.0
                            self._sl_unfilled_alert_ts.pop(sym, None)
                            self.notifier.send_message(
                                f"🛡️ <b>[客户端止损触发] {sym} ({fresh_pos.cn_name}) · 引擎 {fresh_pos.engine}</b>\n"
                                f"止损线 {fresh_pos.cur_sl:.2f} | 实时买一 {bid1:.2f} → 成交 {filled_q:.4f} 股 @ {res.avg_price:.2f} ({net_pct:+.2f}%)"
                            )
                            if not is_gap_sl:
                                self._check_and_alert_us_slippage()
                        else:
                            logger.error(
                                "15s 止损守护平仓未成交(%s): bid=%.2f sl=%.2f qty=%.4f msg=%s",
                                sym, bid1, fresh_pos.cur_sl, fresh_pos.qty, res.message,
                            )
                            with self._op_lock:
                                self.db.log_audit(
                                    "CLIENT_SL_UNFILLED",
                                    sym,
                                    {"qty": fresh_pos.qty, "bid": bid1, "cur_sl": fresh_pos.cur_sl},
                                    res.__dict__,
                                )
                            now_ts = time.time()
                            if now_ts - self._sl_unfilled_alert_ts.get(sym, 0.0) >= 60.0:
                                self._sl_unfilled_alert_ts[sym] = now_ts
                                self.notifier.send_message(
                                    f"🚨 <b>[紧急告警 · 美股止损卖单未成交] {sym} ({fresh_pos.cn_name}) · 引擎 {fresh_pos.engine}</b>\n"
                                    f"止损线 {fresh_pos.cur_sl:.2f} | 实时买一 {bid1:.2f} | 待平 {fresh_pos.qty:.4f} 股\n"
                                    f"原因: {html.escape(str(res.message or '保护限价单未成交')[:180])}\n"
                                    f"15s 守护将在下轮继续重试，若遇极端跳空流动性真空请立即核查币安账户！"
                                )
                    finally:
                        self._end_symbol_exit(sym)
                continue

            self._sl_breach_ticks[sym] = 0
            self._sl_breach_started_as_gap.pop(sym, None)
            self._last_healthy_quote_ts[sym] = time.time()

            # 2) 模拟盘引擎 B 固定止盈检测（实盘由交易所原生 GTC LIMIT SELL 执行）
            if self.mode == "paper" and pos.tp_price and bid1 >= pos.tp_price:
                spec = specs.get(sym)
                if not spec:
                    continue
                if not self._try_begin_symbol_exit(sym):
                    continue
                try:
                    with self._op_lock:
                        fresh_pos = self.db.get_open_positions().get(sym)
                    if not fresh_pos or fresh_pos.qty <= 0:
                        continue
                    try:
                        res = self._submit_sell(fresh_pos, fresh_pos.qty, spec, exit_slip, "TP_CLOSE", "TP")
                    except Exception as exc:
                        logger.error("15s 止盈守护平仓异常(%s): %s", sym, exc)
                        continue
                    if res.success and res.filled_qty > 0:
                        with self._op_lock:
                            fully_closed, filled_q, net_r = self._apply_close_fill_to_position(
                                fresh_pos, res, spec, today_str, bid1, "模拟盘引擎B止盈触发",
                                fill_side="TP_CLOSE", fill_category="TP",
                            )
                            self._position_version += 1
                        triggered.append({
                            "symbol": sym, "reason": "PAPER_TP", "exit_price": res.avg_price,
                            "filled_qty": filled_q, "fully_closed": fully_closed, "net_r": round(net_r, 2),
                        })
                        net_pct = ((res.avg_price - fresh_pos.entry_price) / fresh_pos.entry_price * 100.0) if fresh_pos.entry_price > 0 else 0.0
                        self.notifier.send_message(
                            f"🎯 <b>[模拟盘止盈平仓] {sym} ({fresh_pos.cn_name}) · 引擎 {fresh_pos.engine}</b>\n"
                            f"目标 {fresh_pos.tp_price:.2f} → 成交 {filled_q:.4f} 股 @ {res.avg_price:.2f} ({net_pct:+.2f}%)"
                        )
                finally:
                    self._end_symbol_exit(sym)

        if sat_syms:
            with self._op_lock:
                if tick_quote_failed:
                    self._sl_quote_fail_streak += 1
                    self.db.set_state("sl_guard_quote_fail_streak", str(self._sl_quote_fail_streak))
                    if self._sl_quote_fail_streak >= 20 and not self._sl_quote_alerted:
                        self._sl_quote_alerted = True
                        self.notifier.send_message(
                            f"🚨 <b>[{self.strategy.name} 15s止损守护报价异常]</b> 已连续 {self._sl_quote_fail_streak} 次无法获取有效盘口报价，请立即检查币安美股行情接口！"
                        )
                else:
                    self._sl_quote_fail_streak = 0
                    self._sl_quote_alerted = False
                    self.db.set_state("sl_guard_quote_fail_streak", "0")

        return {"checked": len(open_pos), "triggered": triggered, "lock_wait_sec": round(lock_wait_sec, 4)}

    def run_watchdog(self, fast_verify_fills: bool = False, skip_yield_sync: bool = False) -> Dict:
        """每 15 分钟全天候巡检（B02/B08/B09/B15: 锁外读取持仓/挂单/生息防阻塞止损、复用单份快照、分离普通熔断与试运行锁存）。"""
        self._reconcile_pending_sell_orders()
        if not skip_yield_sync:
            try:
                self._reconcile_pending_earn_op()
            except Exception as exc:
                logger.debug("看门狗在途 Simple Earn 对账跳过: %s", exc)
        try:
            self._reconcile_pending_buy_orders(cancel_if_paused=self.db.is_paused())
        except Exception as exc:
            logger.debug("看门狗未决买单对账跳过: %s", exc)
        prefetched_yield = None if skip_yield_sync else self._prefetch_passive_yield_outside_lock()

        # B08: 慢速交易所持仓与挂单查询移出全局 _op_lock，避免阻塞 15s 客户端止损守护
        with self._op_lock:
            self._sync_clock_offset()
            self._sync_tracked_positions_to_broker()
        try:
            ex_pos = self.broker.get_exchange_positions()
            ex_orders = self.broker.get_open_orders()
        except Exception as exc:
            logger.error("美股看门狗读取交易所持仓/挂单失败，立即中止对账（防误判全平）: %s", exc)
            self.notifier.send_message(
                f"⚠️ <b>[{self.strategy.name} 对账中止]</b> 读取钱包/持仓接口异常，已跳过本轮对账以防误判：{html.escape(str(exc)[:200])}"
            )
            return {"closed": [], "rescued": [], "orphans": [], "error": str(exc) or type(exc).__name__}

        with self._op_lock:
            local_pos = self.db.get_open_positions()
            pending_sells = self._get_pending_sell_orders()
            orders_by_sym: Dict[str, List[Dict]] = {}
            for o in ex_orders:
                orders_by_sym.setdefault(o["symbol"], []).append(o)

            closed_syms: List[str] = []
            rescued_syms: List[str] = []
            orphan_syms: List[str] = []
            today_str = now_et().strftime("%Y-%m-%d")

            # 1) 本地有仓但交易所已无仓（定期巡检需连续 2 次确认；扫描前置 fast_verify_fills=True 且查到真实平仓成交则 0 延迟立即核销）
            for sym, pos in local_pos.items():
                if sym in pending_sells or sym in self._active_exit_syms:
                    self._missing_pos_ticks.pop(sym, None)
                    continue
                if sym in ex_pos:
                    self._missing_pos_ticks.pop(sym, None)
                    continue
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
                real_fill = None
                if ticks < 2:
                    if fast_verify_fills:
                        real_fill = self._query_recent_exit_fill(sym, since_ms, direction=1, expected_qty=pos.qty)
                    if not (real_fill and float(real_fill.get("avg_price", 0.0)) > 0):
                        logger.warning("美股看门狗首次发现 %s 交易所无仓，等待下轮二次确认", sym)
                        continue
                self._missing_pos_ticks.pop(sym, None)
                self.broker.cancel_all_orders(sym)
                if real_fill is None:
                    real_fill = self._query_recent_exit_fill(sym, since_ms, direction=1, expected_qty=pos.qty)
                is_estimated = False
                if real_fill and float(real_fill.get("avg_price", 0.0)) > 0:
                    exit_px = float(real_fill["avg_price"])
                    fee_est = float(real_fill.get("fee_usdt", 0.0)) or (
                        self._estimate_leg_fee(pos.entry_price * pos.qty) + self._estimate_leg_fee(exit_px * pos.qty)
                    )
                else:
                    is_estimated = True
                    try:
                        last_px = self.broker.get_last_price(sym)
                    except Exception:
                        last_px = pos.cur_sl
                    exit_px = (
                        last_px
                        if (pos.engine == "CORE" or pos.cur_sl <= 0)
                        else (
                            pos.tp_price
                            if (pos.tp_price and abs(last_px - pos.tp_price) < abs(last_px - pos.cur_sl))
                            else pos.cur_sl
                        )
                    )
                    fee_est = self._estimate_leg_fee(pos.entry_price * pos.qty) + self._estimate_leg_fee(exit_px * pos.qty)
                reason = "24H原生挂单触发平仓 [估算]" if is_estimated else "24H原生挂单触发平仓"
                self.db.apply_close_position_atomic(
                    pos=pos,
                    exit_date=today_str,
                    exit_price=exit_px,
                    filled_qty=pos.qty,
                    fee_usdt=fee_est,
                    funding_usdt=0.0,
                    exit_reason=reason,
                    is_fully_closed=True,
                    record_fill=False,
                    idempotency_key=f"US_WD:{sym}:{pos.entry_date}:{getattr(pos, 'created_at', '') or today_str}",
                )
                closed_syms.append(sym)
                net_pct = ((exit_px - pos.entry_price) / pos.entry_price * 100.0) if pos.entry_price > 0 else 0.0
                self.notifier.send_message(
                    f"🔔 <b>[{reason}] {sym} ({pos.cn_name}) · 引擎 {pos.engine}</b>\n"
                    f"入场 {pos.entry_price:.2f} → 落点 {exit_px:.2f} ({net_pct:+.2f}%)\n"
                    f"已自动撤销残余对手挂单并释放槽位。"
                )

            # 1.5) 双向对账：发现交易所有仓、本地无记录的孤儿仓立即告警
            for sym, ex_info in ex_pos.items():
                if sym in local_pos:
                    continue
                if abs(float(ex_info.get("qty", 0.0))) > 1e-8:
                    orphan_syms.append(sym)
                    self.notifier.send_message(
                        f"🚨 <b>[{self.strategy.name} 发现孤儿持仓] {sym}</b>\n"
                        f"交易所持有数量={ex_info.get('qty')} 但本地数据库无记录，请立即登录币安核查！"
                    )

            # 1.6) 4.6 live 模式持仓对账一致性防呆：连续 3 次发现不一致自动 /pause 新开仓并保留止损守护
            qty_div_syms: List[str] = []
            for sym, pos in self.db.get_open_positions().items():
                if sym in ex_pos:
                    ex_q = abs(float(ex_pos[sym].get("qty", 0.0)))
                    if abs(ex_q - pos.qty) > 1e-4 and abs(ex_q - pos.qty) / max(pos.qty, 1e-8) > 0.05:
                        qty_div_syms.append(sym)
            mismatch_syms = sorted(set(orphan_syms) | set(self._missing_pos_ticks.keys()) | set(qty_div_syms))
            if self.mode == "live":
                if mismatch_syms:
                    self._recon_mismatch_streak += 1
                    self.db.set_state("recon_mismatch_streak", str(self._recon_mismatch_streak))
                    logger.warning(
                        "美股 live 对账不一致 (连续 %d/3 次): %s",
                        self._recon_mismatch_streak, ",".join(mismatch_syms),
                    )
                    if self._recon_mismatch_streak >= 3 and not self.db.is_paused():
                        self.db.set_paused(True)
                        self.notifier.send_message(
                            f"🚨 <b>[{self.strategy.name} 连续3次持仓对账不一致，已自动 /pause]</b>\n"
                            f"异常标的: <code>{', '.join(mismatch_syms)}</code>\n"
                            f"已自动暂停新开仓（已有持仓 15s 止损守护照常运行），请人工核对交易所持仓后发送 /resume 恢复。"
                        )
                elif self._recon_mismatch_streak > 0:
                    self._recon_mismatch_streak = 0
                    self.db.set_state("recon_mismatch_streak", "0")

            # 2) 本地与交易所均有仓，仅在支持原生止损的载体（如永续合约）上检查裸仓补挂
            specs = None
            if getattr(self.broker, "supports_native_stop_loss", True):
                for sym, pos in self.db.get_open_positions().items():
                    if pos.engine == "CORE":
                        continue
                    if sym in ex_pos:
                        sym_orders = orders_by_sym.get(sym, [])
                        has_sl = any(o.get("type") == "STOP_MARKET" for o in sym_orders)
                        if not has_sl:
                            if specs is None:
                                specs = self.broker.get_contract_specs([sym])
                            spec = specs.get(sym)
                            if spec:
                                res = self.broker.replace_stop_loss_atomic(
                                    sym,
                                    abs(float(ex_pos[sym]["qty"])),
                                    "",
                                    pos.cur_sl,
                                    spec,
                                    self.settings["execution"].get("sl_working_type", "CONTRACT_PRICE"),
                                    bool(self.settings["execution"].get("sl_price_protect", True)),
                                )
                                if res.success and res.sl_order_id:
                                    pos.sl_order_id = res.sl_order_id
                                    self.db.update_open_position(pos)
                                rescued_syms.append(sym)
                                self.notifier.send_message(
                                    f"🚨 <b>[裸仓止损补挂自救] {sym} ({pos.cn_name})</b>\n"
                                    f"巡检发现持仓缺少原生止损单，已自动补挂 SL={pos.cur_sl:.4f} ({res.message})"
                                )

        # B08 & B15: 净值对齐在锁外执行，且严格复用 nav_st.snapshot 单份快照（绝不再二次拉取 get_account_snapshot）
        try:
            nav_st = self._sync_nav_status(
                notify_flows=True,
                sync_passive_yield=(not skip_yield_sync),
                prefetched_yield=prefetched_yield,
            )
            acc = getattr(nav_st, "snapshot", None)
            if acc is None:
                acc = self.broker.get_account_snapshot()
        except Exception as exc:
            with self._op_lock:
                self.db.set_state("nav_snapshot_degraded", "1")
                logger.error("美股看门狗读取账户净值/报价异常，跳过本次净值快照以防误触熔断: %s", exc)
                now_ts = time.time()
                last_alert_ts = float(self.db.get_state("last_nav_snap_err_alert_ts", "0") or 0.0)
                if now_ts - last_alert_ts >= 3600.0:
                    self.db.set_state("last_nav_snap_err_alert_ts", str(int(now_ts)))
                    self.notifier.send_message(
                        f"⚠️ <b>[{self.strategy.name} 净值快照降级]</b> 读取账户净值/报价异常，已跳过本轮净值更新：{html.escape(str(exc)[:180])}"
                    )
            return {"closed": closed_syms, "rescued": rescued_syms, "orphans": orphan_syms, "snapshot_error": str(exc)}

        need_fresh_breaker_actions = False
        need_retry_breaker_core = False
        with self._op_lock:
            self.db.set_state("nav_snapshot_degraded", "1" if getattr(nav_st, "snapshot_untrusted", False) else "0")
            self._record_equity_snapshot(acc=acc, nav_st=nav_st)
        # 试运行锁存内部自行加锁写状态，核心仓清仓与卫星查价期间不能持有外层锁。
        advice_state = {}
        probation_relatched = self._check_probation_relatch(nav_st, today_str, dry_run=False, advice_state=advice_state)
        with self._op_lock:
            if nav_st.tripped and self.db.get_state("breaker_latched", "0") != "1":
                self.db.set_paused(True)
                self._position_version += 1
                self.db.set_state("breaker_latched", "1")
                self.db.set_state("breaker_latched_at_utc", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
                self.db.set_states_atomic({"breaker_core_done": "0", "breaker_core_target_qty": ""})
                need_fresh_breaker_actions = True
            elif (
                self.db.get_state("breaker_latched", "0") == "1"
                and self.db.get_state("breaker_core_done", "0") != "1"
                and self._is_core_sweep_active()
            ):
                if (
                    self.mode == "paper"
                    or getattr(self.broker, "supports_native_stop_loss", True)
                    or is_us_equity_23x5_open()
                ):
                    need_retry_breaker_core = True

        # B08: 熔断联动清零核心仓与收紧卫星止损在 _op_lock 之外执行，绝不阻塞 15s 止损守护
        core_act = None
        if need_fresh_breaker_actions:
            core_act = self._ensure_breaker_core_liquidated(today_str, dry_run=False)
            tightened = self._tighten_satellites_on_breaker()
            with self._op_lock:
                sat_rem = sum(1 for p in self.db.get_open_positions().values() if p.engine != "CORE")
            tight_txt = f"\n卫星止损收紧: {', '.join(tightened)}" if tightened else ""
            sat_warn = f"\n⚠️ 当前仍存 {sat_rem} 只卫星仓（可发送 /flatten 一键清仓）" if sat_rem > 0 else ""
            self.notifier.send_message(
                f"🛑 <b>[{self.strategy.name} 回撤熔断已锁存]</b>\n"
                f"策略回撤 {nav_st.dd_pct*100:.2f}% 触及 {self._max_dd_breaker_pct()*100:.0f}% 熔断线，已永久锁存暂停新开仓。\n"
                f"QQQ 核心仓联动结果: {html.escape(str(core_act))}{tight_txt}{sat_warn}\n"
                f"需人工 /resume 二次确认解除（重启后自动进入 50% 风险试运行期）。"
            )
        elif need_retry_breaker_core:
            core_act = self._ensure_breaker_core_liquidated(today_str, dry_run=False)
        self._capture_breaker_advice(advice_state, core_act)

        return {
            **advice_state,
            "closed": closed_syms,
            "rescued": rescued_syms,
            "orphans": orphan_syms,
            "dd_pct": round(nav_st.dd_pct * 100.0, 2),
            "tripped": nav_st.tripped,
            "probation_relatched": probation_relatched,
        }

    def _apply_trail_sell(
        self, rec: Dict, filled: float, price: float, trade_date: str, *,
        initial_sell: bool = False, pending: bool = False, protect_remainder: bool = False,
    ) -> bool:
        applied = self.db.apply_us_trail_atomic(
            rec["symbol"], rec["entry_date"], rec["trail_date"], rec["trail_peak"], rec["cur_sl"],
            sell=rec, filled=filled, price=price, trade_date=trade_date, estimate_fee=self._estimate_leg_fee,
            initial_sell=initial_sell, pending=pending, protect_remainder=protect_remainder,
        )
        if applied and filled > 0:
            self._position_version += 1
            remaining = self.db.get_open_positions().get(rec["symbol"])
            if remaining:
                self.notifier.send_message(
                    f"⚠️ <b>[部分成交提醒] {remaining.symbol}({remaining.cn_name}) · 收盘追踪止损击穿平仓</b>\n"
                    f"已成交 {filled:.4f} 股 @ {price:.2f}，剩余 <b>{remaining.qty:.4f} 股</b> 仍保持 OPEN，待核查后继续处理。"
                )
        return applied

    def _record_trail_result(self, pos, plan, sig_date, spec, res, breached, pending):
        if not breached or (not pending and not res.filled_qty):
            return self.db.apply_us_trail_atomic(
                pos.symbol, pos.entry_date, sig_date, plan.new_peak_fav, plan.new_sl,
                None if breached else res.sl_order_id,
            )
        last = getattr(res, "last_order_filled_qty", None)
        rec = {
            "symbol": pos.symbol, "engine": "A", "entry_date": pos.entry_date,
            "cur_sl": plan.new_sl, "trail_peak": plan.new_peak_fav, "trail_date": sig_date,
            "order_id": res.order_id, "client_order_id": res.client_order_id,
            "requested_qty": res.requested_qty or pos.qty,
            "recorded_filled_qty": res.filled_qty if last is None else last,
            "status": res.order_status or "UNKNOWN", "created_ms": int(time.time() * 1000),
            "side": "SL_CLOSE", "category": "SL", "min_qty": spec.min_qty,
            "protect_remainder": self._sell_protect_remainder(res),
            "min_notional": spec.min_notional,
            "fill_id": res.order_id or res.client_order_id or uuid.uuid4().hex,
        }
        return self._apply_trail_sell(
            rec, res.filled_qty, res.avg_price, sig_date, initial_sell=True, pending=pending,
        )

    def run_post_close(self, dry_run: bool = False) -> Dict:
        """美东 16:05 收盘任务：P1-1/B08 将耗时行情拉取与净值快照移出 _op_lock，确保 15 秒止损守护全程无阻塞。"""
        with self._post_close_lock:
            if not dry_run:
                self.run_watchdog(fast_verify_fills=True)
            with self._op_lock:
                fetch_uni = self._build_fetch_universe_with_open_positions()
            fetched = self.fetcher.fetch_universe_daily(fetch_uni, self.macro_cfg)
            res = self._run_post_close_locked(
                dry_run=dry_run, prefetched_data=fetched, skip_watchdog=True, record_snapshot=False
            )
            if res.get("skipped_regression") or res.get("trail_incomplete"):
                return res
            # B08: 收盘末尾净值快照移出 _op_lock，防止慢快照阻塞 15s 止损守护
            if (not dry_run) and (not res.get("skipped_duplicate")):
                self._record_equity_snapshot(sync_passive_yield=False)
                sw_info = res.pop("_manual_earn_switch_now", None)
                if isinstance(sw_info, dict):
                    adv = self._notify_manual_earn_advice(
                        trigger_reason=f"收盘模式切换({sw_info.get('signal_date', '')})",
                        prev_regime=sw_info.get("prev_regime"),
                        regime_override=sw_info.get("new_regime"),
                        shield_override=sw_info.get("new_shield_frac"),
                    )
                    if adv is not None:
                        res["manual_earn_advice"] = adv
            # B13: 仅在本次收盘有效运行、非重复跳过、显式含 candidates_ranked 且次日待开队列确实为空时才申购
            exec_d_pc = str(res.get("exec_date") or "")
            has_pending_next = False
            if exec_d_pc:
                with self._op_lock:
                    has_pending_next = any(
                        p.get("status") == "PENDING" for p in self.db.get_pending_signals(exec_d_pc)
                    )
            if (
                (not dry_run)
                and (not res.get("skipped_duplicate"))
                and ("candidates_ranked" in res)
                and len(res["candidates_ranked"]) == 0
                and (not has_pending_next)
            ):
                earn_res = self._sweep_idle_cash_to_simple_earn(
                    reason=f"盘后无待开仓闲置扫入({res.get('signal_date', '')})",
                    dry_run=dry_run,
                )
                if earn_res is not None:
                    res["earn_sweep"] = earn_res
            return res

    def _run_post_close_locked(
        self,
        dry_run: bool = False,
        prefetched_data: Optional[Tuple] = None,
        skip_watchdog: bool = False,
        record_snapshot: bool = True,
    ) -> Dict:
        if (not dry_run) and (not skip_watchdog):
            self.run_watchdog(fast_verify_fills=True)

        with self._op_lock:
            active_pos = self.db.get_open_positions()
            last_sig_dates = self._load_last_sig_dates()
        if prefetched_data is not None:
            qqq_bars, spy_bars, vix_bars, bars_by_sym, notes = prefetched_data
        else:
            fetch_uni = self._build_fetch_universe_with_open_positions(active_pos)
            qqq_bars, spy_bars, vix_bars, bars_by_sym, notes = self.fetcher.fetch_universe_daily(
                fetch_uni, self.macro_cfg
            )
        eval_entry_dates = {sym: pos.entry_date for sym, pos in active_pos.items()}
        eval_res = self.strategy.evaluate_post_close(
            bars_by_sym, qqq_bars, spy_bars, vix_bars, self.universe, active_pos, last_signal_dates=last_sig_dates
        )
        sig_date = eval_res.signal_date

        # 兼容旧库和使用原日期键的调度器，拒绝用更早的基准日覆盖最新状态。
        last_post_close_sig_date = max(
            self.db.get_state("last_post_close_sig_date", ""),
            self.db.get_state("last_post_close_date", ""),
        )
        if not dry_run and sig_date < last_post_close_sig_date:
            reason = f"QQQ 基准日倒退至 {sig_date}，早于上次收盘日 {last_post_close_sig_date}，跳过收盘任务"
            logger.warning(reason)
            self.notifier.send_message(f"⚠️ {reason}")
            return {"signal_date": sig_date, "skipped_regression": True, "reason": reason}
        if not dry_run and sig_date == last_post_close_sig_date:
            today_et = now_et().strftime("%Y-%m-%d")
            logger.info("收盘任务 %s 已执行过，跳过重复运行", sig_date)
            if sig_date < today_et:
                logger.warning("行情最新日 %s 早于美东今日 %s，疑似数据源尚未更新当日日线", sig_date, today_et)
                self.notifier.send_message(
                    f"⚠️ <b>[{self.strategy.name} 收盘任务跳过]</b>\n"
                    f"行情最新日为 {sig_date}（早于美东今日 {today_et}），且 {sig_date} 已执行过，请核查数据源是否尚未更新当日日线。"
                )
            return {"signal_date": sig_date, "skipped_duplicate": True}

        exec_date = next_trading_day(datetime.strptime(sig_date, "%Y-%m-%d").date()).strftime("%Y-%m-%d")

        # 1) 引擎 A 追踪止损立即原子上移（逐只异常隔离，未成交绝不删仓）
        moved_trails = []
        incomplete = []
        if eval_res.trailing_updates and not dry_run:
            specs = self.broker.get_contract_specs([t.symbol for t in eval_res.trailing_updates])
            for t in eval_res.trailing_updates:
                if not (_sanitize_positive_float(t.new_sl) and _sanitize_positive_float(t.new_peak_fav)):
                    continue
                spec = specs.get(t.symbol)
                if not spec or not self._try_begin_symbol_exit(t.symbol):
                    continue
                pos = None
                res = None
                try:
                    with self._op_lock:
                        pos = self.db.get_open_positions().get(t.symbol)
                    if (not pos or pos.qty <= 0 or pos.engine != "A" or pos.trail_date > sig_date
                            or pos.entry_date != eval_entry_dates.get(t.symbol) or sig_date < pos.entry_date
                            or pos.cur_sl >= t.new_sl):
                        continue
                    res = self.broker.replace_stop_loss_atomic(
                        t.symbol, pos.qty, pos.sl_order_id, t.new_sl, spec,
                        self.settings["execution"].get("sl_working_type", "CONTRACT_PRICE"),
                        bool(self.settings["execution"].get("sl_price_protect", True)),
                    )
                    breached = res.action == "TRAIL_BREACHED_CLOSE"
                    pending = self._sell_pending(res)
                    if breached or res.success:
                        with self._op_lock:
                            self._record_trail_result(pos, t, sig_date, spec, res, breached, pending)
                        if pending:
                            rec = self._get_pending_sell_orders().get(t.symbol)
                            if rec:
                                self._alert_pending_sell(rec)
                    if breached and res.filled_qty > 0:
                        self._check_and_alert_us_slippage()
                    elif breached and not pending:
                        self.notifier.send_message(
                            f"⚠️ <b>[收盘击穿平仓未成交] {t.symbol}({pos.cn_name})</b>\n"
                            f"已保持 OPEN 并更新止损线至 {t.new_sl:.2f}，交由 15 秒守护继续平仓！"
                        )
                    moved_trails.append((t.symbol, t.old_sl, t.new_sl, res.message))
                except Exception as exc:
                    if res is None and pos:
                        # 报价失败仍保留当日峰值。入账失败时不能另行写入部分状态。
                        self.db.apply_us_trail_atomic(t.symbol, pos.entry_date, sig_date, t.new_peak_fav)
                    else:
                        incomplete.append(t.symbol)
                    logger.error("收盘追踪移损单标异常(%s)，继续处理其余标的: %s", t.symbol, exc)
                    self.notifier.send_message(
                        f"⚠️ <b>[{self.strategy.name} 收盘移损异常] {t.symbol}</b>\n目标 SL={t.new_sl:.2f} 失败: {html.escape(str(exc)[:180])}"
                    )
                    moved_trails.append((t.symbol, t.old_sl, t.new_sl, f"异常: {exc}"))
                finally:
                    self._end_symbol_exit(t.symbol)

        if incomplete:
            return {"signal_date": sig_date, "trail_incomplete": incomplete}
        with self._op_lock:
            active_pos = self.db.get_open_positions()
            # P1-2: 无条件持久化有利极值 peak_fav（即使尚未推动 cur_sl）
            if not dry_run:
                for pk_sym, new_pk in getattr(eval_res, "peak_updates", {}).items():
                    pos = active_pos.get(pk_sym)
                    expected_entry_date = eval_entry_dates.get(pk_sym)
                    if (pos and pos.entry_date == expected_entry_date and math.isfinite(new_pk)
                            and new_pk > 0.0 and new_pk > pos.peak_fav):
                        self.db.apply_us_trail_atomic(pk_sym, expected_entry_date, sig_date, new_pk)

            # 2) 引擎 C 标记次日开盘平仓 + 全部持仓交易日数 +1
            if not dry_run:
                for ep in eval_res.exit_plans:
                    pos = active_pos.get(ep.symbol)
                    if pos:
                        pos.pending_exit = True
                        pos.pending_exit_reason = ep.reason
                        self.db.update_open_position(pos)
                for sym, pos in active_pos.items():
                    if pos.entry_date == sig_date or (pos.engine == "A" and pos.entry_date > sig_date):
                        continue
                    self.db.increment_hold_days(sym)

        # 3) 按 RS63 排序并按 8 槽配额筛选候选单（P1-4: paper/live 保留替补队列防跳空拒单漏槽）
        scfg = self.strategy_cfg
        default_cap_c = 0 if (scfg.get("enable_c") is False) else 2
        ranked = rank_and_filter_candidates(
            eval_res.new_candidates,
            active_pos,
            max_total_slots=int(scfg.get("max_total_slots", 8)),
            cap_a=int(scfg.get("cap_a", 4)),
            cap_b=int(scfg.get("cap_b", 2)),
            cap_c=int(scfg.get("cap_c", default_cap_c)),
            anti_merge=bool(scfg.get("anti_merge", True)),
            pre_truncate=(self.mode == "semi_auto"),
        )

        prev_regime_pc = -99
        prev_shield_pc = 0.0
        manual_earn_preview_line = ""
        manual_earn_switch_now: Optional[Dict[str, Any]] = None
        if not dry_run:
            with self._op_lock:
                prev_regime_pc, prev_shield_pc = self._get_core_shield_frac()
                approval = "PENDING_APPROVAL" if self.mode == "semi_auto" else "AUTO"
                self.db.save_pending_signals(ranked, exec_date, approval_status=approval)
                raw_sig_syms = getattr(eval_res, "raw_signal_symbols", None) or [c.symbol for c in eval_res.new_candidates]
                if raw_sig_syms:
                    for rs_sym in raw_sig_syms:
                        last_sig_dates[rs_sym] = sig_date
                    self._save_last_sig_dates(last_sig_dates)
                self.db.set_states_atomic({
                    "last_post_close_date": sig_date,
                    "last_post_close_sig_date": sig_date,
                })
                self.db.set_state("last_macro_json", json.dumps(eval_res.macro.__dict__, ensure_ascii=False))
                if (
                    prev_regime_pc != -99
                    and prev_regime_pc != eval_res.macro.regime
                    and self._is_core_sweep_active()
                    and (not ((self.earn_sweep_cfg.get("enabled") is True and self.mode == "live") or self._is_simple_earn_auto_sweep_active()))
                ):
                    new_reg_pc, new_sh_pc = self._get_core_shield_frac()
                    core_pos_pc = active_pos.get(self._core_symbol())
                    has_core_pos = bool(core_pos_pc and core_pos_pc.engine == "CORE" and core_pos_pc.qty > 0)
                    if new_sh_pc < prev_shield_pc and has_core_pos:
                        self.db.set_state(
                            "pending_manual_earn_advice_json",
                            json.dumps(
                                {
                                    "prev_regime": prev_regime_pc,
                                    "new_regime": new_reg_pc,
                                    "signal_date": sig_date,
                                },
                                ensure_ascii=False,
                            ),
                        )
                        manual_earn_preview_line = (
                            f"⏳ <b>活期资金预告</b>: 模式已切换（{self._regime_label_short(prev_regime_pc, prev_shield_pc)} → "
                            f"{self._regime_label_short(new_reg_pc, new_sh_pc)}），明早开盘自动卖出 {self._core_symbol()} 后将立即扫描余额并推送精确活期转出金额"
                        )
                    else:
                        self.db.set_state("pending_manual_earn_advice_json", "")
                        manual_earn_switch_now = {
                            "prev_regime": prev_regime_pc,
                            "new_regime": new_reg_pc,
                            "new_shield_frac": new_sh_pc,
                            "signal_date": sig_date,
                        }
            if record_snapshot:
                self._record_equity_snapshot(sync_passive_yield=False)
            if self.mode == "semi_auto" and ranked:
                for p in self.db.get_pending_signals(exec_date):
                    if p.get("approval_status") == "PENDING_APPROVAL":
                        detail = (
                            f"参考收盘 {float(p['signal_close']):.2f} | 初始止损 {float(p['initial_sl']):.2f}\n"
                            f"ATR%={float(p['atr_pct']):.1f}% | RS超额={float(p['rs63'])*100:+.1f}% | 计划执行日 {exec_date}"
                        )
                        self.notifier.send_semi_auto_approval(
                            int(p["id"]),
                            p["symbol"],
                            p["cn_name"],
                            p["engine"],
                            detail,
                            expiry_hint=f"请在 {exec_date} 09:32 ET 美股开盘前点击确认，开盘后自动失效。",
                        )

        # 4) 推送晚间中文战报
        sat_cnt = sum(1 for p in active_pos.values() if p.engine != "CORE")
        lines = [
            f"📊 <b>[{self.strategy.name} 收盘扫描] {sig_date} ({'演练' if dry_run else self.mode})</b>",
            f"大盘四态: <b>{eval_res.macro.regime_text}</b> (QQQ={eval_res.macro.qqq_close:.2f}, VIX={eval_res.macro.vix_close:.2f})",
            f"当前持仓: 卫星 {sat_cnt} 槽 | 追踪移损: {len(eval_res.trailing_updates)} | 引擎C待平: {len(eval_res.exit_plans)} | 次日候选: {len(ranked)}",
        ]
        if str(notes.get("VIX", "")).startswith("⚠️"):
            lines.append(f"⚠️ <b>数据告警</b>: {html.escape(str(notes['VIX']))}")
        if self._is_core_sweep_active():
            _, sh_f = self._get_core_shield_frac()
            en_b = bool(self.strategy_cfg.get("enable_b", True))
            en_c = bool(self.strategy_cfg.get("enable_c", True))
            lines.append(
                f"核卫底仓: {self._core_symbol()} 宏观目标系数 <b>{sh_f*100:.0f}%</b> | 引擎B: {'启用' if en_b else '已关闭'} | 引擎C: {'启用' if en_c else '已关闭'}"
            )
        if manual_earn_preview_line:
            lines.append(manual_earn_preview_line)
        for c in ranked:
            lines.append(
                f"  • [{c.engine}] {c.symbol}({c.cn_name}) 收={c.signal_close:.2f} 损={c.initial_sl:.2f} "
                f"ATR%={c.atr_pct:.1f}% RS超额={c.rs63*100:+.1f}%"
            )
        self.notifier.send_message("\n".join(lines))

        out_pc = {
            "signal_date": sig_date,
            "exec_date": exec_date,
            "macro": eval_res.macro.__dict__,
            "trailing_updates": [t.__dict__ for t in eval_res.trailing_updates],
            "exit_plans": [e.__dict__ for e in eval_res.exit_plans],
            "candidates_raw": len(eval_res.new_candidates),
            "candidates_ranked": [c.__dict__ for c in ranked],
            "data_notes_count": len(notes),
        }
        if manual_earn_switch_now is not None:
            out_pc["_manual_earn_switch_now"] = manual_earn_switch_now
        return out_pc

    def run_market_open(self, dry_run: bool = False, exec_date_override: Optional[str] = None) -> Dict:
        """美东 09:32 开盘任务（B01/B08: 独立 _market_open_lock 串行开盘，慢快照与两档下单移出 _op_lock 绝不阻塞 15s 止损守护）。"""
        with self._market_open_lock:
            if not dry_run:
                self.run_pre_open_earn_redeem(dry_run=dry_run, exec_date_override=exec_date_override)
            res = self._run_market_open_locked(dry_run=dry_run, exec_date_override=exec_date_override)
            if (
                (not dry_run)
                and (not res.get("skipped_duplicate"))
                and (not res.get("halted"))
                and (not res.get("halted_untrusted"))
            ):
                exec_date = str(res.get("exec_date") or exec_date_override or now_et().strftime("%Y-%m-%d"))
                earn_sweep_res = self._sweep_idle_cash_to_simple_earn(
                    reason=f"开盘调仓后闲置扫入({exec_date})",
                    dry_run=dry_run,
                )
                res["earn_sweep"] = earn_sweep_res
                if earn_sweep_res is not None:
                    self._record_equity_snapshot(sync_passive_yield=False)
            if (
                (not dry_run)
                and (not res.get("skipped_duplicate"))
                and self._is_core_sweep_active()
                and (not ((self.earn_sweep_cfg.get("enabled") is True and self.mode == "live") or self._is_simple_earn_auto_sweep_active()))
            ):
                self._handle_open_earn_advice(res, exec_date_override)
            return res

    def _handle_open_earn_advice(self, res: Dict, exec_date_override: Optional[str]) -> None:
        """只在确认完成目标后发送建议，发送期间产生的新待办留给下次开盘。"""
        key = "pending_manual_earn_advice_json"
        core_res = res.get("core_rebalance") if isinstance(res.get("core_rebalance"), dict) else {}
        # 熔断在发送点完成原值比较。这里不再读取并消费发送期间产生的新待办。
        if any(r.get("_manual_earn_advice_attempted") or r.get("_manual_earn_advice_sent")
               for r in (res, core_res)):
            return
        core_sym = self._core_symbol()
        with self._op_lock:
            pending_sw_raw = self.db.get_state(key, "")
            core_pos_after = self.db.get_open_positions().get(core_sym)
            pending_sells_after = self._get_pending_sell_orders()
            _, shield_frac = self._get_core_shield_frac()
            latched_open = (self.db.get_state("breaker_latched", "0") == "1"
                            and float(self.core_cfg.get("breaker_core_target_mult", 0.0)) <= 0.001)

        if (core_sym in pending_sells_after or "_corrupt" in pending_sells_after or core_res.get("pending")
                or res.get("halted_untrusted") or res.get("recon_errors")):
            return
        sold = core_res.get("action") == "SELL"
        empty = not core_pos_after or core_pos_after.qty <= 0
        if sold:
            can_send_advice = (core_res.get("fully_closed") and empty if shield_frac <= 0 or latched_open
                               else core_res.get("target_met"))
        else:
            can_send_advice = pending_sw_raw and core_res.get("action") == "HOLD_ZERO_BEAR" and empty
        if not can_send_advice:
            return

        prev_regime = None
        if pending_sw_raw:
            try:
                parsed = json.loads(pending_sw_raw)
                if isinstance(parsed, dict) and isinstance(parsed.get("prev_regime"), int):
                    prev_regime = parsed["prev_regime"]
            except (TypeError, ValueError):
                pass
        sold_usd = float(core_res.get("qty") or 0) * float(core_res.get("avg_price") or 0) if sold else 0.0
        day = res.get("exec_date") or exec_date_override or now_et().strftime("%Y-%m-%d")
        label = "开盘模式切换"
        if sold:
            label = "熔断清零 QQQ 后" if latched_open else "开盘卖出 QQQ 后"
        adv_open = self._notify_manual_earn_advice(
            trigger_reason=f"{label}资金扫描({day})", prev_regime=prev_regime,
            sold_qqq_usd=sold_usd, force_latched_bear=latched_open,
        )
        if adv_open is not None:
            res["manual_earn_advice"] = adv_open
            if pending_sw_raw and adv_open.get("action") != "DEGRADED":
                with self._op_lock:
                    if self.db.get_state(key, "") == pending_sw_raw:
                        self.db.set_state(key, "")

    def _run_market_open_locked(self, dry_run: bool = False, exec_date_override: Optional[str] = None) -> Dict:
        exec_date = exec_date_override or now_et().strftime("%Y-%m-%d")
        with self._op_lock:
            if (not dry_run) and self.db.get_state("last_market_open_date") == exec_date:
                logger.info("开盘任务 %s 已执行过，跳过重复运行", exec_date)
                return {"exec_date": exec_date, "skipped_duplicate": True}

        recon_errors = []
        advice_state = {}
        if not dry_run:
            try:
                wd = self.run_watchdog(fast_verify_fills=True, skip_yield_sync=True)
                self._capture_breaker_advice(advice_state, wd)
                if wd.get("error") or wd.get("snapshot_error"):
                    recon_errors.append(str(wd.get("error") or wd["snapshot_error"]))
                if wd.get("orphans"):
                    recon_errors.append(f"孤儿持仓 {wd['orphans']}")
            except Exception as exc:
                recon_errors.append(f"前置对账异常 {exc}")
            if self._has_unresolved_buy_orders():
                recon_errors.append("存在未决买单")
            if self._get_pending_sell_orders():
                recon_errors.append("存在未决卖单")
            if recon_errors:
                detail = "，".join(recon_errors)
                logger.warning("开盘前对账未通过，阻断新增买入: %s", detail)
                self.db.log_audit("OPEN_RECON_BLOCKED", "*", {"exec_date": exec_date}, {"errors": recon_errors})
                self.notifier.send_message(
                    f"🚨 <b>[开盘前对账未通过]</b> {html.escape(detail[:300])}，本轮禁止卫星和 QQQ 新买单，保留减仓与止损。"
                )

        # 1) 优先执行引擎 C 待平仓单（释放短槽与保证金，按标的加锁移出全局 _op_lock）
        closed_c = []
        with self._op_lock:
            open_pos = self.db.get_open_positions()
        c_exits = [p for p in open_pos.values() if p.pending_exit]
        if c_exits and not dry_run:
            specs = self.broker.get_contract_specs([p.symbol for p in c_exits])
            for pos in c_exits:
                spec = specs.get(pos.symbol)
                if not spec:
                    continue
                if not self._try_begin_symbol_exit(pos.symbol):
                    continue
                try:
                    with self._op_lock:
                        fresh_c = self.db.get_open_positions().get(pos.symbol)
                    if not fresh_c or fresh_c.qty <= 0:
                        continue
                    try:
                        try:
                            bid1_c, _ = self.broker.get_book_ticker(fresh_c.symbol)
                        except Exception:
                            bid1_c = 0.0
                        res = self._submit_sell(
                            fresh_c, fresh_c.qty, spec, float(self.settings["execution"].get("exit_slippage_pct", 0.0015)),
                            "CLOSE", "MANUAL_EXIT",
                        )
                        if res.filled_qty > 0:
                            with self._op_lock:
                                fully_closed, filled_q, net_r = self._apply_close_fill_to_position(
                                    fresh_c, res, spec, exec_date, bid1_c if bid1_c > 0 else res.avg_price,
                                    fresh_c.pending_exit_reason or "引擎C条件平仓",
                                    fill_side="CLOSE", fill_category="MANUAL_EXIT",
                                )
                                self._position_version += 1
                            net_pct = ((res.avg_price - fresh_c.entry_price) / fresh_c.entry_price * 100.0) if fresh_c.entry_price > 0 else 0.0
                            closed_c.append({
                                "symbol": fresh_c.symbol, "exit_price": res.avg_price,
                                "filled_qty": filled_q, "fully_closed": fully_closed,
                                "net_r": round(net_r, 2), "net_pct": round(net_pct, 2),
                            })
                    except Exception as exc:
                        logger.error("引擎C开盘平仓异常(%s)，继续处理其余标的: %s", pos.symbol, exc)
                        self.notifier.send_message(
                            f"⚠️ <b>[{self.strategy.name} 引擎C平仓异常] {pos.symbol}</b>\n{html.escape(str(exc)[:180])}"
                        )
                finally:
                    self._end_symbol_exit(pos.symbol)

        # 2) 核卫深熊优先风控：不受暂停/熔断/不可信阻拦，永远放行深熊清零 QQQ 底仓
        core_rebal_res: Optional[Dict] = None
        if self._is_core_sweep_active():
            sh_reg_open, sh_frac_open = self._get_core_shield_frac()
            if sh_reg_open != -99 and sh_frac_open <= 0.0:
                core_rebal_res = self._rebalance_core_sweep(exec_date, dry_run=dry_run, allow_buy=False)

        if recon_errors:
            if (core_rebal_res is None and self._is_core_sweep_active()
                    and self._core_symbol() in open_pos):
                core_rebal_res = self._rebalance_core_sweep(exec_date, dry_run=False, allow_buy=False)
            return {
                "exec_date": exec_date, "closed_c": closed_c, "opened": [], "skipped": [],
                "halted_untrusted": "，".join(recon_errors), "core_rebalance": core_rebal_res, **advice_state,
            }

        # 3) 检查暂停状态、基金净值（NAV）动态回撤熔断及 B01 新增风险准入闸门（锁外读取快照，短锁写状态）
        nav_st = self._sync_nav_status(notify_flows=not dry_run, sync_passive_yield=False)
        acc = getattr(nav_st, "snapshot", None) or self.broker.get_account_snapshot()
        prob_relatched = self._check_probation_relatch(nav_st, exec_date, dry_run=dry_run, advice_state=advice_state)
        with self._op_lock:
            breaker_pct = self._max_dd_breaker_pct()
            tripped, dd = nav_st.tripped, nav_st.dd_pct
            paused_now = self.db.is_paused()
            allow_new_risk = self._is_nav_trusted_for_risk(nav_st)

        if paused_now or tripped or prob_relatched:
            if tripped and not dry_run and self.db.get_state("breaker_latched", "0") != "1":
                with self._op_lock:
                    self.db.set_paused(True)
                    self._position_version += 1
                    self.db.set_state("breaker_latched", "1")
                    self.db.set_state("breaker_latched_at_utc", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
                    self.db.set_states_atomic({"breaker_core_done": "0", "breaker_core_target_qty": ""})
                self._tighten_satellites_on_breaker()
            is_latched = tripped or prob_relatched or (self.db.get_state("breaker_latched", "0") == "1")
            if self._is_core_sweep_active() and core_rebal_res is None:
                if is_latched and self.db.get_state("breaker_core_done", "0") != "1":
                    core_rebal_res = self._ensure_breaker_core_liquidated(exec_date, dry_run=dry_run)
                else:
                    core_rebal_res = self._rebalance_core_sweep(exec_date, dry_run=dry_run, allow_buy=False)
            reason = "人工暂停或熔断锁存" if (paused_now and not tripped) else f"策略净值回撤 {dd*100:.2f}% (NAV {nav_st.nav:.4f}) 触发 {breaker_pct*100:.0f}% 熔断并已锁存"
            self.notifier.send_message(f"🛑 <b>[暂停新开仓]</b> {reason}，已有持仓照常受止损保护（降风险减仓照常执行）。")
            return {
                "exec_date": exec_date,
                "closed_c": closed_c,
                "opened": [],
                "halted": reason,
                "core_rebalance": core_rebal_res, **advice_state,
            }

        # B01: 不可信快照 / 流水降级 / 在途生息操作未收敛期间，严禁任何卫星新开仓或基于缺腿净值的 QQQ 比例调仓（深熊清零已在步骤 2 独立放行）
        if not allow_new_risk:
            untrusted_rsn = (
                f"净值/流水不可信或在途操作未收敛(untrusted={getattr(nav_st, 'snapshot_untrusted', False)}, "
                f"flow_deg={getattr(nav_st, 'flow_sync_degraded', False)}, in_flight={self._get_pending_earn_op() is not None})"
            )
            logger.warning("B01: %s，本轮开盘禁止新增买入（仅保留止损与降风险）", untrusted_rsn)
            self.notifier.send_message(
                f"🛡️ <b>[新增风险闸门拦截]</b> {exec_date}\n"
                f"{html.escape(untrusted_rsn)}，已拒绝全部卫星与 QQQ 新买单（止损与降风险减仓不受影响）。"
            )
            return {
                "exec_date": exec_date,
                "closed_c": closed_c,
                "opened": [],
                "skipped": [],
                "halted_untrusted": untrusted_rsn,
                "core_rebalance": core_rebal_res, **advice_state,
            }

        # 4) 拉取当日待开仓卫星队列并逐一校验执行（锁外网络交互，短锁写库）
        with self._op_lock:
            risk_mult, core_cap_mult, throttle_lbl = self._resolve_risk_throttle(nav_st, allow_state_mutation=not dry_run)
            pending = self.db.get_pending_signals(exec_date)
        opened = []
        skipped = []
        core_sells_for_sat: List[Dict] = []

        if pending and (not dry_run) and self.mode != "paper" and is_us_settlement_blackout_now():
            logger.warning("4.5: 美东 19:00-20:00 清算维护空窗禁止开新仓，已跳过 %d 条待开仓信号", len(pending))
            for row in pending:
                skipped.append({"symbol": row["symbol"], "reason": "美东19:00-20:00清算空窗禁开新仓"})
            pending = []

        if pending:
            syms = [p["symbol"] for p in pending]
            core_sym = self._core_symbol()
            spec_syms = list(dict.fromkeys(syms + ([core_sym] if self._is_core_sweep_active() else [])))
            specs = self.broker.get_contract_specs(spec_syms)
            vols_24h = self.broker.get_24h_quote_volumes()
            liq_cfg = self.settings["liquidity"]
            cap_cfg = self.settings["capital"]
            exe_cfg = self.settings["execution"]
            scfg_open = self.strategy_cfg
            max_tot_slots = int(scfg_open.get("max_total_slots", 8))
            cap_a = int(scfg_open.get("cap_a", 4))
            cap_b = int(scfg_open.get("cap_b", 2))
            default_cap_c_open = 0 if (scfg_open.get("enable_c") is False) else 2
            cap_c = int(scfg_open.get("cap_c", default_cap_c_open))
            anti_merge = bool(scfg_open.get("anti_merge", True))
            with self._op_lock:
                cur_open_map = self.db.get_open_positions()
            cur_sats = [p for p in cur_open_map.values() if p.engine != "CORE"]
            used_syms_open = set(cur_open_map.keys())
            tot_sat = len(cur_sats)
            cnt_a = sum(1 for p in cur_sats if p.engine == "A")
            cnt_b = sum(1 for p in cur_sats if p.engine == "B")
            cnt_c = sum(1 for p in cur_sats if p.engine == "C")
            base_risk_cfg = float(cap_cfg.get("risk_per_trade", 0.015))
            dyn_sizing_cfg = cap_cfg.get("dynamic_sizing")
            sector_open_counts: Dict[str, int] = {}
            for p_sat in cur_sats:
                if dry_run and p_sat.pending_exit:
                    continue
                p_sec = self._get_symbol_sector(p_sat.symbol)
                sector_open_counts[p_sec] = sector_open_counts.get(p_sec, 0) + 1

            eng_order = {"A": 0, "B": 1, "C": 2}
            pending = sorted(
                pending,
                key=lambda r: (
                    -float(r.get("rs63") or 0.0),
                    eng_order.get(str(r.get("engine", "")), 9),
                    str(r.get("symbol", "")),
                ),
            )

            cur_notional = acc.total_notional
            if self._is_core_sweep_active():
                core_pos_now = cur_open_map.get(core_sym)
                if core_pos_now and core_pos_now.engine == "CORE" and core_pos_now.qty > 0:
                    try:
                        c_px = self.broker.get_last_price(core_sym)
                    except Exception:
                        c_px = core_pos_now.entry_price
                    cur_notional = max(0.0, acc.total_notional - core_pos_now.qty * c_px)

            quote_asset = self._equity_quote_asset()
            for row in pending:
                sym = row["symbol"]
                eng = row["engine"]
                sig_id = int(row["id"])
                # B01/B08/B09/B11: 每只候选提交前短锁复核是否中途被 /pause、锁存、降级、在途或未决买单抢占
                if not self._can_submit_new_buy():
                    skipped.append({"symbol": sym, "reason": "执行中途触发暂停/熔断/降级/在途或未决买单保护"})
                    continue
                try:
                    slot_full_rsn = ""
                    if tot_sat >= max_tot_slots:
                        slot_full_rsn = f"总卫星槽位已满({tot_sat}/{max_tot_slots})"
                    elif anti_merge and sym in used_syms_open:
                        slot_full_rsn = "防合仓跳过已持仓标的"
                    elif eng == "A" and cnt_a >= cap_a:
                        slot_full_rsn = f"引擎A槽位已满({cnt_a}/{cap_a})"
                    elif eng == "B" and cnt_b >= cap_b:
                        slot_full_rsn = f"引擎B槽位已满({cnt_b}/{cap_b})"
                    elif eng == "C" and cnt_c >= cap_c:
                        slot_full_rsn = f"引擎C槽位已满({cnt_c}/{cap_c})"
                    if slot_full_rsn:
                        skipped.append({"symbol": sym, "reason": slot_full_rsn})
                        if not dry_run:
                            self.db.update_pending_signal_status(sig_id, "SKIPPED", slot_full_rsn)
                        continue
                    if self.mode == "semi_auto" and row.get("approval_status") != "APPROVED":
                        skipped.append({"symbol": sym, "reason": "半自动模式未获确认跳过"})
                        if not dry_run:
                            self.db.update_pending_signal_status(sig_id, "SKIPPED", "半自动未确认")
                        continue

                    spec = specs.get(sym)
                    if not spec or spec.status != "TRADING":
                        rsn = "币安未上线或暂停交易"
                        skipped.append({"symbol": sym, "reason": rsn})
                        if not dry_run:
                            self.db.update_pending_signal_status(sig_id, "SKIPPED", rsn)
                        continue

                    v24 = vols_24h.get(sym, 0.0)
                    if v24 < float(liq_cfg.get("min_24h_vol_usdt", 5000000.0)):
                        rsn = f"24H成交额不足({v24/1e6:.2f}M < 5M)"
                        skipped.append({"symbol": sym, "reason": rsn})
                        if not dry_run:
                            self.db.update_pending_signal_status(sig_id, "SKIPPED", rsn)
                        continue

                    bid1, ask1 = self.broker.get_book_ticker(sym)
                    spread = (ask1 - bid1) / ask1 if ask1 > 0 else 1.0
                    if spread > float(liq_cfg.get("max_spread_pct", 0.0025)):
                        rsn = f"盘口价差过大({spread*100:.2f}% > 0.25%)"
                        skipped.append({"symbol": sym, "reason": rsn})
                        if not dry_run:
                            self.db.update_pending_signal_status(sig_id, "SKIPPED", rsn)
                        continue

                    cand_sec = self._get_symbol_sector(sym)
                    same_sec_cnt = sector_open_counts.get(cand_sec, 0)
                    cand_eff_risk, risk_meta = resolve_us_entry_risk(
                        base_risk=base_risk_cfg,
                        throttle_mult=risk_mult,
                        rs63=float(row.get("rs63") or 0.0),
                        same_sector_open_count=same_sec_cnt,
                        sizing_cfg=dyn_sizing_cfg,
                    )

                    eff_max_lev = float(cap_cfg.get("max_total_leverage", 2.5))
                    if not getattr(self.broker, "supports_native_stop_loss", True):
                        eff_max_lev = min(eff_max_lev, 1.0)
                    plan = compute_order_plan(
                        real_equity=acc.total_margin_balance,
                        capital_cap_usdt=float(cap_cfg.get("capital_cap_usdt", 0.0)),
                        symbol=sym,
                        engine=eng,
                        entry_est=ask1,
                        initial_sl=float(row["initial_sl"]),
                        atr14=float(row["atr14"]),
                        current_total_notional=cur_notional,
                        spec=spec,
                        risk_per_trade=cand_eff_risk,
                        max_single_notional_pct=float(cap_cfg.get("max_single_notional_pct", 0.35)),
                        max_total_leverage=eff_max_lev,
                        min_risk_ratio=float(cap_cfg.get("min_risk_ratio", 0.50)),
                        max_risk_ratio=float(cap_cfg.get("max_risk_ratio", 1.35)),
                        min_sd_atr=float(self.strategy_cfg.get("min_sd_atr", 0.0)),
                    )
                    if not plan.accepted:
                        skipped.append({"symbol": sym, "reason": plan.reject_reason})
                        if not dry_run:
                            self.db.update_pending_signal_status(sig_id, "SKIPPED", plan.reject_reason)
                        continue

                    if dry_run:
                        opened.append({
                            **plan.__dict__,
                            "sector": cand_sec,
                            "target_risk_pct": round(cand_eff_risk * 100.0, 4),
                            "risk_tag": risk_meta["tag"],
                        })
                        cur_notional += plan.target_notional
                        used_syms_open.add(sym)
                        sector_open_counts[cand_sec] = same_sec_cnt + 1
                        tot_sat += 1
                        if eng == "A":
                            cnt_a += 1
                        elif eng == "B":
                            cnt_b += 1
                        else:
                            cnt_c += 1
                        continue

                    # B09/B16: 固定使用股票计价资产 USDC，复核组合硬上限与单币购买力，并透传分档预算至下单层
                    entry_slip = float(exe_cfg.get("entry_slippage_pct", 0.0015))
                    retry_slip = float(exe_cfg.get("entry_retry_slippage_pct", 0.0025))
                    need_cash_sat = plan.target_notional * (1.0 + retry_slip + 0.001) + 0.25
                    cap_limit = float(nav_st.effective_equity) * eff_max_lev
                    acc_now = self.broker.get_account_snapshot()
                    # B01: 卫星买入前复核实时快照可信度，严禁中途降级后继续买入
                    if (
                        getattr(acc_now, "earn_degraded", False)
                        or getattr(acc_now, "unsettled_degraded", False)
                        or getattr(acc_now, "valuation_fallback", False)
                        or self._get_pending_earn_op() is not None
                        or (self.mode != "paper" and self.db.get_state("flow_sync_degraded", "0") == "1")
                    ):
                        skipped.append({"symbol": sym, "reason": "开盘中途快照/流水降级或在途，中止新买单"})
                        continue
                    quote_free_now = self._quote_cash_available(acc_now, quote_asset)

                    exposure_excess = max(0.0, (float(acc_now.total_notional) + plan.target_notional) - cap_limit)
                    cash_deficit = max(0.0, need_cash_sat - quote_free_now)
                    sold_usd = 0.0
                    need_qqq_free_usd = max(exposure_excess, cash_deficit)
                    if self._is_core_sweep_active() and need_qqq_free_usd > 1e-6:
                        with self._op_lock:
                            core_pos_now = self.db.get_open_positions().get(core_sym)
                        core_spec = specs.get(core_sym)
                        if core_pos_now and core_pos_now.engine == "CORE" and core_pos_now.qty > 0 and core_spec:
                            c_bid, _ = self.broker.get_book_ticker(core_sym)
                            if c_bid > 0:
                                min_sell_usd = max(need_qqq_free_usd * 1.003, float(core_spec.min_notional) * 1.02)
                                sell_q = floor_to_step(
                                    min(core_pos_now.qty, min_sell_usd / c_bid), core_spec.step_size
                                )
                                sold_core = self._sell_core_position(
                                    sell_q, exec_date, f"为卫星{sym}开仓腾挪敞口/现金", core_spec
                                )
                                if sold_core:
                                    core_sells_for_sat.append(sold_core)
                                    sold_usd = sold_core["qty"] * sold_core["avg_price"]

                    acc_post = self._snapshot_after_core_sale(quote_asset, quote_free_now, sold_usd)
                    if (
                        getattr(acc_post, "earn_degraded", False)
                        or getattr(acc_post, "unsettled_degraded", False)
                        or getattr(acc_post, "valuation_fallback", False)
                        or self._get_pending_earn_op() is not None
                        or (self.mode != "paper" and self.db.get_state("flow_sync_degraded", "0") == "1")
                    ):
                        skipped.append({"symbol": sym, "reason": "开盘中途快照/流水降级或在途，中止新买单"})
                        continue
                    quote_free_post = self._quote_cash_available(acc_post, quote_asset)
                    reserved_buy_now = self._reserved_buy_notional()
                    rem_cap_notional = max(0.0, cap_limit - float(acc_post.total_notional) - reserved_buy_now)
                    max_afford_notional = max(0.0, (quote_free_post - 0.25) / (1.0 + retry_slip + 0.001))
                    allowed_notional = min(plan.target_notional, rem_cap_notional, max_afford_notional)
                    if allowed_notional < plan.target_notional - 1e-6:
                        clamped_qty = floor_to_step(min(plan.qty, allowed_notional / ask1), spec.step_size)
                        risk_cap_usd = cand_eff_risk * float(nav_st.effective_equity)
                        clamped_risk = clamped_qty * max(0.0, ask1 - plan.initial_sl)
                        if clamped_qty < spec.min_qty or (clamped_qty * ask1) < spec.min_notional or (risk_cap_usd > 0 and clamped_risk < 0.25 * risk_cap_usd):
                            msg_skip = f"可用{quote_asset}({quote_free_post:.2f}U)或剩余敞口额度({rem_cap_notional:.2f}U)不足，无法满足最小下单/风控额"
                            self.db.update_pending_signal_status(sig_id, "SKIPPED", msg_skip)
                            skipped.append({"symbol": sym, "reason": msg_skip})
                            continue
                        plan.qty = clamped_qty
                        plan.target_notional = round(clamped_qty * ask1, 4)
                        plan.actual_risk_usd = round(clamped_risk, 4)

                    with self._symbol_lock(sym):
                        # B01/B09/B11: get_book_ticker / 腾挪后最终门禁复核，防止已被 /pause、/flatten、降级或未决买单抢占
                        if not self._can_submit_new_buy():
                            skipped.append({"symbol": sym, "reason": "下单前最终门禁触发暂停/熔断/降级/在途或未决买单保护"})
                            continue
                        self.broker.ensure_account_settings(
                            sym, int(cap_cfg.get("account_leverage", 5)), str(cap_cfg.get("margin_type", "CROSSED"))
                        )
                        sat_notional_cap = min(plan.target_notional * (1.0 + retry_slip), rem_cap_notional)
                        flatten_epoch_before = self._flatten_epoch
                        entry_atr = _sanitize_positive_float(row["atr14"]) if eng == "A" else 0.0
                        sat_submitted_keys, submitted, settled = self._buy_callbacks(
                            exec_date, float(plan.initial_sl), row["cn_name"], entry_atr=entry_atr,
                        )

                        try:
                            res = self._call_open_position_with_budget(
                                symbol=sym,
                                engine=eng,
                                qty=plan.qty,
                                initial_sl=plan.initial_sl,
                                spec=spec,
                                entry_slippage_pct=entry_slip,
                                retry_slippage_pct=retry_slip,
                                pull_tp_r=float(self.strategy_cfg.get("pull_tp_r", 2.5)),
                                sl_working_type=str(exe_cfg.get("sl_working_type", "CONTRACT_PRICE")),
                                sl_price_protect=bool(exe_cfg.get("sl_price_protect", True)),
                                max_notional_budget=sat_notional_cap,
                                max_cash_budget=quote_free_post,
                                pre_submit_check=lambda: self._can_submit_new_buy(
                                    sat_submitted_keys[-1] if sat_submitted_keys else None
                                ),
                                on_order_submitted=submitted, on_order_settled=settled,
                            )
                        except Exception:
                            # 第二档查单异常时，首档已确定成交，不等待看门狗或末档终态。
                            with self._op_lock:
                                orders = self._get_pending_buy_orders()
                                for key in sat_submitted_keys:
                                    self._book_prior_buy(key, orders.get(key, {}), exec_date)
                            raise
                        pending_key, tier_filled, reserved = self._finish_buy_submission(
                            res, sat_submitted_keys, sym, eng, round(ask1 * (1.0 + entry_slip), 2),
                            exec_date, float(plan.initial_sl), row["cn_name"], entry_atr=entry_atr,
                        )
                        cur_notional += reserved
                        has_fill = res.success or (res.action == "EQUITY_OPEN_PENDING_UNKNOWN" and res.filled_qty > 0)

                        if has_fill:
                            tp_px = (
                                res.avg_price + float(self.strategy_cfg.get("pull_tp_r", 2.5)) * (res.avg_price - plan.initial_sl)
                                if eng == "B"
                                else None
                            )
                            pos = PositionRecord(
                                symbol=sym, cn_name=row["cn_name"], engine=eng, qty=res.filled_qty,
                                entry_price=res.avg_price, initial_sl=plan.initial_sl, cur_sl=plan.initial_sl,
                                tp_price=tp_px, peak_fav=res.avg_price, sl_order_id=res.sl_order_id,
                                tp_order_id=res.tp_order_id, entry_date=exec_date, entry_atr=entry_atr,
                            )
                            fee = self._estimate_leg_fee(res.avg_price * res.filled_qty)
                        with self._op_lock:
                            self.db.log_audit("OPEN", sym, {**plan.__dict__, "sector": cand_sec, "risk_meta": risk_meta}, res.__dict__)
                            late = has_fill and res.filled_qty > 0 and self._flatten_epoch != flatten_epoch_before
                            if has_fill and not late:
                                self.db.apply_initial_buy_fill_atomic(
                                    pos, pending_key, tier_filled, res.order_id or str(sig_id),
                                    ask1, fee, f"开仓({self.mode})", pos.qty,
                                )
                                self._position_version += 1
                                self.db.update_pending_signal_status(sig_id, "EXECUTED", res.message)
                                cur_notional += res.filled_qty * res.avg_price
                                used_syms_open.add(sym)
                                sector_open_counts[cand_sec] = same_sec_cnt + 1
                                tot_sat += 1
                                if eng == "A":
                                    cnt_a += 1
                                elif eng == "B":
                                    cnt_b += 1
                                else:
                                    cnt_c += 1
                                opened.append({
                                    "symbol": sym,
                                    "engine": eng,
                                    "qty": res.filled_qty,
                                    "avg_price": res.avg_price,
                                    "sector": cand_sec,
                                    "target_risk_pct": round(cand_eff_risk * 100.0, 4),
                                    "risk_tag": risk_meta["tag"],
                                })
                                self._check_and_alert_us_slippage()
                            elif not has_fill:
                                self.db.update_pending_signal_status(sig_id, "FAILED", res.message)
                                skipped.append({"symbol": sym, "reason": res.message})
                                if res.action == "OPEN_NAKED_EMERGENCY_FAILED" and res.filled_qty > 0:
                                    self.db.open_new_position(
                                        PositionRecord(
                                            symbol=sym, cn_name=row["cn_name"], engine="ORPHAN", qty=res.filled_qty,
                                            entry_price=res.avg_price, initial_sl=plan.initial_sl, cur_sl=plan.initial_sl,
                                            tp_price=None, peak_fav=res.avg_price, sl_order_id="", tp_order_id="",
                                            entry_date=exec_date, hold_days=0,
                                        )
                                    )
                                    self.notifier.send_message(f"🚨 <b>[CRITICAL 裸仓待接管] {sym}</b>\n{html.escape(res.message)}")
                                elif res.action == "OPEN_UNKNOWN_BLIND":
                                    self.notifier.send_message(
                                        f"🚨 <b>[CRITICAL 开仓双盲异常] {sym}</b>\n{html.escape(res.message)}"
                                    )
                                elif res.emergency_flattened:
                                    self.notifier.send_message(f"🚨 <b>[紧急自救平仓] {sym}</b>\n{res.message}")
                        if late:
                            exit_slip = float(exe_cfg.get("exit_slippage_pct", 0.0015))
                            late_filled = float(res.filled_qty)
                            late_pos = PositionRecord(
                                sym, row["cn_name"], eng, late_filled, res.avg_price, plan.initial_sl, plan.initial_sl,
                                None, res.avg_price, res.sl_order_id or "CLIENT_GUARD", "", exec_date,
                                entry_atr=entry_atr,
                            )
                            _, rem_late = self._close_late_buy(
                                late_pos, spec, exit_slip, pending_key, tier_filled, res.order_id or str(sig_id),
                            )
                            reason = f"下单途中触发全平，晚到成交已平 {late_filled - rem_late:.4f} 股，剩余 {rem_late:.4f} 股"
                            with self._op_lock:
                                self.db.update_pending_signal_status(sig_id, "FAILED", reason)
                            skipped.append({"symbol": sym, "reason": reason})
                            continue
                except Exception as exc:
                    logger.error("开盘候选单标异常(%s)，继续处理其余候选: %s", sym, exc)
                    skipped.append({"symbol": sym, "reason": f"执行异常: {exc}"})

        # 5) 开盘末尾执行核卫闲钱动态扫入再平衡（复核中途未被暂停/锁存/降级/未决买单抢占）
        if self._is_core_sweep_active() and core_rebal_res is None:
            allow_core_buy = self._can_submit_new_buy()
            core_rebal_res = self._rebalance_core_sweep(
                exec_date, dry_run=dry_run, allow_buy=allow_core_buy, core_cap_mult=core_cap_mult
            )

        if not dry_run:
            with self._op_lock:
                self.db.set_state("last_market_open_date", exec_date)
            self._record_equity_snapshot(sync_passive_yield=False)
            has_core_rebal_fill = bool(core_rebal_res and core_rebal_res.get("action") in ("BUY", "SELL"))
            if closed_c or opened or skipped or core_sells_for_sat or has_core_rebal_fill:
                open_lines = [
                    f"🚀 <b>[{self.strategy.name} 开盘执行战报] {exec_date} ({self.mode})</b>",
                    f"引擎C平仓: {len(closed_c)} | 新开卫星: {len(opened)} | 跳过候选: {len(skipped)} | QQQ腾挪: {len(core_sells_for_sat)}",
                ]
                for c_item in closed_c:
                    open_lines.append(
                        f"  • 📤 [C平仓] {c_item['symbol']} 成交={c_item['exit_price']:.2f} ({c_item.get('net_pct', 0.0):+.2f}%)"
                    )
                for cs in core_sells_for_sat:
                    open_lines.append(
                        f"  • 🔄 [QQQ腾挪] 卖出 {cs['qty']:.4f} 股 @ {cs['avg_price']:.2f} ({html.escape(str(cs.get('reason', '')))})"
                    )
                for o_item in opened:
                    r_note = f" [风险{o_item['target_risk_pct']:.2f}%·{o_item['risk_tag']}]" if o_item.get("risk_tag") else ""
                    open_lines.append(
                        f"  • ✅ [{o_item['engine']}开仓] {o_item['symbol']} 数量={o_item['qty']} 均价={o_item['avg_price']:.2f}{r_note}"
                    )
                if has_core_rebal_fill and core_rebal_res:
                    act_lbl = "扫入买入" if core_rebal_res["action"] == "BUY" else "再平衡卖出"
                    open_lines.append(
                        f"  • 🛡️ [核卫{act_lbl}] {core_rebal_res['symbol']} 数量={core_rebal_res['qty']:.9f} @ {core_rebal_res['avg_price']:.2f}"
                    )
                for sk in skipped:
                    open_lines.append(
                        f"  • ⏭️ [跳过] {sk['symbol']}: {html.escape(str(sk.get('reason', '')))}"
                    )
                self.notifier.send_message("\n".join(open_lines))

        return {
            "exec_date": exec_date,
            "closed_c": closed_c,
            "opened": opened,
            "skipped": skipped,
            "core_sells_for_sat": core_sells_for_sat,
            "core_rebalance": core_rebal_res, **advice_state,
            "earn_sweep": None,
        }

    def _record_equity_snapshot(
        self,
        acc: Optional[AccountSnapshot] = None,
        nav_st: Optional[Any] = None,
        sync_passive_yield: bool = True,
    ) -> None:
        """持久化当前净值、基金份额 NAV 与真实回撤快照，严格复用同一份已核验快照（修复审计 #02）。"""
        try:
            if nav_st is None:
                nav_st = self._sync_nav_status(notify_flows=True, sync_passive_yield=sync_passive_yield)
            # B15: 不可信快照或实盘流水降级（在途/降级/休市回退）绝不污染正式净值历史曲线
            if getattr(nav_st, "snapshot_untrusted", False) or (
                self.mode != "paper" and getattr(nav_st, "flow_sync_degraded", False)
            ):
                return
            if acc is None:
                acc = getattr(nav_st, "snapshot", None) or self.broker.get_account_snapshot()
            active_cnt = len(self.db.get_open_positions())
            self.db.record_equity_snapshot(
                acc.total_margin_balance,
                nav_st.effective_equity,
                nav_st.eq_peak_adjusted,
                nav_st.dd_pct * 100.0,
                acc.total_notional,
                active_cnt,
                nav=nav_st.nav,
                peak_nav=nav_st.peak_nav,
                shares=nav_st.shares,
                net_principal=nav_st.net_principal,
            )
        except Exception as exc:
            logger.warning("记录净值快照失败: %s", exc)

    def flatten_all_positions(self, reason: str = "Telegram人工紧急全平") -> Dict:
        """紧急一键全平（B08/B11: 先阻断新单并撤查在途买单，获取退出权后重查实时持仓防旧数量重卖，未确认撤单显式列为待处理）。"""
        with self._op_lock:
            self.db.set_paused(True)
            self._position_version += 1
            self._flatten_epoch += 1
        self._reconcile_pending_buy_orders(cancel_if_paused=True)
        pending_sells = self._reconcile_pending_sell_orders()
        with self._op_lock:
            local_pos = self.db.get_open_positions()
            pending_buys = self._get_pending_buy_orders()
        ex_pos_err: Optional[str] = None
        try:
            ex_pos = self.broker.get_exchange_positions()
        except Exception as exc:
            ex_pos = {}
            ex_pos_err = str(exc)
        ex_orders_err: Optional[str] = None
        ex_orders: List[Dict] = []
        if hasattr(self.broker, "get_open_orders"):
            try:
                ex_orders = self.broker.get_open_orders() or []
            except Exception as exc:
                ex_orders = []
                ex_orders_err = str(exc)

        closed: List[Dict] = []
        failed: List[Dict] = []
        pending_orders: List[Dict] = []

        # B11: 先处理全部在途/未决买单与交易所活动委托，无法确认终态绝不得伪造空仓成功回执
        handled_oids: set = set()
        if ex_pos_err is not None:
            failed.append({"symbol": "*", "reason": f"查询交易所持仓失败({ex_pos_err})，无法确认空仓"})
        blocked_sells = set(pending_sells)
        for rec in pending_sells.values():
            handled_oids.add(rec.get("order_id"))
            item = {**rec, "reason": "卖单未决，禁止重复卖出"}
            pending_orders.append(item)
            failed.append(item)
        for key, rec in pending_buys.items():
            sym_b = str(rec.get("symbol", "") or "UNKNOWN").upper()
            oid_b = str(rec.get("order_id", "") or "").strip()
            if oid_b:
                handled_oids.add(oid_b)
            # 本轮已在 _reconcile_pending_buy_orders 内按编号撤查；保留尚未核销的买单。
            if not oid_b and sym_b != "UNKNOWN":
                try:
                    self.broker.cancel_all_orders(sym_b)
                except Exception as exc:
                    logger.warning("%s 未决买单批量撤单失败: %s", sym_b, exc)
            item = {
                "symbol": sym_b,
                "order_id": oid_b,
                "status": str(rec.get("status", "UNKNOWN") or "UNKNOWN"),
                "reason": f"存在在途未决买单(oid={oid_b or key})，尚未确认撤单终态，晚到成交将自动二次全平或需复核",
            }
            pending_orders.append(item)
            failed.append(item)

        for o in ex_orders:
            if not isinstance(o, dict):
                continue
            oid_o = str(o.get("orderId", "") or "").strip()
            sym_o = str(o.get("symbol", "") or "UNKNOWN").upper()
            if oid_o and oid_o in handled_oids:
                continue
            ok_c = False
            status = str(o.get("status") or "OPEN")
            try:
                if oid_o and hasattr(self.broker, "_cancel_order"):
                    self.broker._cancel_order(oid_o)
                else:
                    self.broker.cancel_all_orders(sym_o)
            except Exception as exc:
                logger.warning("全平撤单 %s 异常，继续核查终态: %s", oid_o, exc)
            if oid_o and hasattr(self.broker, "_poll_order_detail"):
                try:
                    st, fq, _ = self.broker._poll_order_detail(oid_o, timeout_sec=0.5)
                    status = str(st or "UNKNOWN").upper()
                    ok_c = status in ("CANCELED", "REJECTED", "EXPIRED") and float(fq) == 0.0
                except Exception as exc:
                    logger.warning("全平撤单 %s 复查失败: %s", oid_o, exc)
            if not ok_c:
                item = {
                    "symbol": sym_o,
                    "order_id": oid_o,
                    "status": status,
                    "reason": f"交易所活动委托(oid={oid_o})未确认撤单终态，待人工复核",
                }
                if str(o.get("side") or "").upper() == "SELL":
                    blocked_sells.add(sym_o)
                pending_orders.append(item)
                failed.append(item)

        if ex_orders_err is not None:
            failed.append({"symbol": "*", "reason": f"查询交易所活动挂单失败({ex_orders_err})，无法确认无在途委托"})

        all_syms = sorted(set(local_pos.keys()) | set(ex_pos.keys()))
        if (not all_syms) and (not pending_orders) and (not failed):
            self.notifier.send_message("📭 当前无任何持仓与活动委托，系统已切换至暂停状态（发送 /resume 恢复）。")
            return {"closed": [], "failed": [], "pending_orders": [], "paused": True}

        specs = self.broker.get_contract_specs(all_syms) if all_syms else {}
        exit_slip = float(self.settings["execution"].get("exit_slippage_pct", 0.0015))
        today_str = now_et().strftime("%Y-%m-%d")

        for sym in all_syms:
            if sym in blocked_sells:
                continue
            if not self._try_begin_symbol_exit(sym):
                logger.info("紧急全平跳过已有并发止损/平仓在途标的 %s，防双卖", sym)
                item = {"symbol": sym, "status": "EXIT_BUSY", "reason": "已有平仓在途或卖单未决，待复核"}
                pending_orders.append(item)
                failed.append(item)
                continue
            try:
                # B08a: 取得退出权后必须重查本地持仓与交易所最新可卖股数，绝不复用锁外旧 ex_pos 防二次卖出
                with self._op_lock:
                    pos = self.db.get_open_positions().get(sym)
                try:
                    fresh_ex_map = self.broker.get_exchange_positions()
                except Exception as exc:
                    failed.append({"symbol": sym, "reason": f"取得退出权后复核实时持仓失败({exc})，中止卖出防双卖"})
                    continue
                ex_info = fresh_ex_map.get(sym) if isinstance(fresh_ex_map, dict) else None
                if ex_info is not None:
                    qty = abs(float(ex_info["qty"]))
                elif sym in ex_pos:
                    # 交易所先前有仓但最新复核已清零（已被并发止损守护卖完），绝不按旧数量重卖
                    qty = 0.0
                else:
                    qty = pos.qty if pos else 0.0
                if qty <= 0:
                    if pos:
                        with self._op_lock:
                            if hasattr(self.db, "mark_position_closed"):
                                self.db.mark_position_closed(sym)
                    continue
                spec = specs.get(sym)
                if not spec:
                    failed.append({"symbol": sym, "reason": "未获取到合约精度"})
                    continue
                try:
                    try:
                        bid1, _ = self.broker.get_book_ticker(sym)
                    except Exception:
                        bid1 = 0.0
                    owner = pos or SimpleNamespace(symbol=sym, engine="?", cur_sl=0.0, expected_price=bid1)
                    res = self._submit_sell(owner, qty, spec, exit_slip, "CLOSE", "MANUAL_EXIT")
                    if self._sell_pending(res):
                        item = {**self._get_pending_sell_orders()[sym], "reason": "全平卖单未决，禁止重卖"}
                        pending_orders.append(item)
                        failed.append(item)
                    with self._op_lock:
                        self.db.log_audit("FLATTEN", sym, {"qty": qty, "reason": reason}, res.__dict__)
                        if float(res.filled_qty or 0.0) > 0:
                            filled_q = float(res.filled_qty)
                            last = getattr(res, "last_order_filled_qty", None)
                            progress = (filled_q if last is None else float(last)) if self._sell_pending(res) else None
                            fully_closed, net_r, net_pct = self.db.apply_manual_flatten_atomic(
                                sym, filled_q, res.avg_price, bid1, today_str, reason, res.order_id,
                                self._estimate_leg_fee, sell_progress=progress,
                                protect_remainder=self._sell_protect_remainder(res),
                                min_qty=spec.min_qty, min_notional=spec.min_notional,
                            )
                            if not fully_closed:
                                failed.append({"symbol": sym, "reason": f"部分成交 {filled_q:.4f}/{qty:.4f}，剩余仍 OPEN"})
                            self._position_version += 1
                            closed.append({"symbol": sym, "qty": filled_q, "exit_price": res.avg_price, "net_r": round(net_r, 2), "net_pct": round(net_pct, 2)})
                        elif not self._sell_pending(res):
                            failed.append({"symbol": sym, "reason": res.message or "平仓未成交"})
                except Exception as exc:
                    logger.error("紧急全平单标异常(%s)，继续处理其余标的: %s", sym, exc)
                    failed.append({"symbol": sym, "reason": str(exc)})
            finally:
                self._end_symbol_exit(sym)

        self._record_equity_snapshot()
        lines = [
            f"🚨 <b>[紧急一键全平完成]</b> ({reason})",
            f"已平仓: <b>{len(closed)}</b> 只 | 失败/待处理: <b>{len(failed)}</b> 项 | 系统状态: 🛑 <b>已自动暂停</b>",
        ]
        for c in closed:
            lines.append(f"  • ✅ {c['symbol']} 数量={c['qty']} 成交={c['exit_price']:.2f} ({c.get('net_pct', 0.0):+.2f}%)")
        for f_item in failed:
            lines.append(f"  • ❌ {f_item['symbol']} 失败: {f_item['reason']}（请立即登录币安 App 手动核查！）")
        lines.append("后续需恢复运行请发送 /resume。")
        self.notifier.send_message("\n".join(lines))
        return {"closed": closed, "failed": failed, "pending_orders": pending_orders, "paused": True}

    def format_monthly_report(self, year_month: Optional[str] = None) -> str:
        """生成中文月度实盘归因战报（出入金本金 vs 纯交易Alpha vs 生息三拆、NAV 真实收益、手续费与五维滑点）。"""
        ym = year_month or now_et().strftime("%Y-%m")
        m = self.db.get_monthly_attribution(ym)
        cap_lines = format_monthly_capital_section(m)
        sb = (m.get("slippage_breakdown") or {}).get("categories") or {}
        slip_parts: List[str] = []
        for code, lbl in (("ENTRY", "开仓"), ("SL", "止损"), ("GAP_SL", "跳空止损"), ("CORE", "核卫")):
            st_c = sb.get(code) or {}
            if int(st_c.get("count", 0)) > 0:
                slip_parts.append(f"{lbl} {st_c['avg_bps']:+.1f}bp(P90 {st_c['p90_bps']:+.1f}/{st_c['count']}笔)")
        slip_detail = ("\n  • 分类滑点: " + " | ".join(slip_parts)) if slip_parts else ""
        lines = [
            f"📅 <b>[{self.strategy.name} 月度实盘归因] {m['year_month']}</b>",
            *cap_lines,
            f"卫星策略(A/C): {m['sat_trade_count']} 笔 | 胜率 {m['sat_win_rate_pct']:.1f}% | 净盈亏 <b>{m['sat_net_pnl_usdt']:+.2f}U</b>",
            f"核卫底仓(CORE): {m['core_trade_count']} 次卖出调仓 | 净盈亏 {m['core_net_pnl_usdt']:+.2f}U (估算费 -{m['core_fee_usdt']:.2f}U)",
            f"平仓费用拆解: 毛利 {m['gross_pnl_usdt']:+.2f}U | 手续费 -{m['fee_usdt']:.2f}U | 资金费 -{m['funding_usdt']:.2f}U | 平仓净额 <b>{m['net_pnl_usdt']:+.2f} USDT</b>",
            f"成交滑点: {m['fill_count']} 次成交 | 平均 <b>{m['avg_slippage_bps']:+.2f} bps</b> ({m['avg_slippage_bps']/100.0:+.3f}%) | 最差 {m['max_slippage_bps']:+.2f} bps{slip_detail}",
            f"成交名义: {m['total_notional_usdt']:.1f} USDT",
        ]
        return "\n".join(lines)

    def run_monthly_report(self, year_month: Optional[str] = None, force: bool = False) -> Dict:
        """每月 1 日自动推送上月归因战报（支持手动指定 YYYY-MM）。"""
        if year_month is None:
            dt = now_et()
            prev_y, prev_m = (dt.year - 1, 12) if dt.month == 1 else (dt.year, dt.month - 1)
            ym = f"{prev_y:04d}-{prev_m:02d}"
        else:
            ym = year_month
        if (not force) and self.db.get_state("last_monthly_report_ym", "") == ym:
            return {"year_month": ym, "skipped_duplicate": True}
        msg = self.format_monthly_report(ym)
        self.notifier.send_message(msg)
        self.db.set_state("last_monthly_report_ym", ym)
        return self.db.get_monthly_attribution(ym)

    def handle_telegram_update(self, upd: Dict) -> str:
        """处理单条白名单 Telegram 回调或文本指令（B08: 不在最外层长持 _op_lock，避免 /status 等慢查阻塞 15s 止损守护）。"""
        return self._handle_telegram_update_locked(upd)

    def _active_flatten_prompt(self) -> Dict:
        """仅接受仍在有效期内的全平确认，调用方持有 _op_lock。"""
        try:
            pf = json.loads(self.db.get_state("pending_flatten_json", "") or "{}")
            if isinstance(pf, dict) and pf.get("token") and float(pf.get("expires_at", 0)) > time.time():
                return pf
        except (TypeError, ValueError, OverflowError):
            pass
        return {}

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
                    # P2-5: 美股开盘执行窗口已过时拒绝事后批准
                    last_open_d = self.db.get_state("last_market_open_date", "")
                    if action == "APPROVE" and sig and last_open_d and str(sig.get("exec_date", "")) and last_open_d >= str(sig["exec_date"]):
                        self.db.update_pending_signal_status(sig_id, "SKIPPED", "开盘窗口09:32 ET已过")
                        reply = f"⚠️ {sig['symbol']}({sig['cn_name']}) 对应开盘窗口({sig['exec_date']} 09:32 ET)已过，已自动失效跳过"
                        self.notifier.answer_callback_query(cb_id, "开盘窗口已过")
                        self.notifier.send_message(f"<b>[半自动审批结果]</b> {reply}")
                        return "EXPIRED"
                    new_st = "APPROVED" if action == "APPROVE" else "REJECTED"
                    ok = self.db.set_signal_approval(sig_id, new_st)
                    sym_lbl = f"{sig['symbol']}({sig['cn_name']})" if sig else f"#{sig_id}"
                    reply = f"{'✅ 已批准' if action == 'APPROVE' else '❌ 已跳过'} {sym_lbl}" if ok else f"⚠️ 信号 #{sig_id} 已处理或过期"
                    self.notifier.answer_callback_query(cb_id, reply)
                    self.notifier.send_message(f"<b>[半自动审批结果]</b> {reply}")
                    return new_st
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
                    if pr.get("token") != raw_id or float(pr.get("expires_at", 0.0)) < time.time():
                        self.notifier.answer_callback_query(cb_id, "恢复确认已过期")
                        return "RESUME_EXPIRED"
                    try:
                        nav_st = self._sync_nav_status(notify_flows=False)
                    except Exception as exc:
                        logger.error("解除熔断前获取可信净值失败，维持暂停与锁存状态: %s", exc)
                        self.notifier.answer_callback_query(cb_id, "净值核验失败，维持暂停")
                        self.notifier.send_message(
                            f"⚠️ <b>[解除熔断中止]</b> 读取账户净值失败，系统已保持暂停与锁存原状：{html.escape(str(exc)[:180])}"
                        )
                        return "RESUME_FAILED_UNTRUSTED_NAV"
                    if getattr(nav_st, "snapshot_untrusted", False) or getattr(nav_st, "flow_sync_degraded", False):
                        self.notifier.answer_callback_query(cb_id, "当前净值处于降级/在途，维持暂停")
                        self.notifier.send_message(
                            "⚠️ <b>[解除熔断中止]</b> 当前存在在途资金或余额/流水降级，暂不解除暂停与熔断锁存，请稍后重试。"
                        )
                        return "RESUME_FAILED_UNTRUSTED_NAV"
                    reanchored_peak_nav = nav_st.nav / 0.90 if nav_st.nav > 0 else 1.0
                    reanchored_peak_eq = (nav_st.real_equity / 0.90) if nav_st.real_equity > 0 else 0.0
                    self.db.save_nav_state_atomic(
                        shares=nav_st.shares, peak_nav=reanchored_peak_nav, net_principal=nav_st.net_principal,
                        last_equity=nav_st.real_equity, peak_equity=reanchored_peak_eq,
                        extra_state={
                            "paused": "0",
                            "breaker_latched": "0",
                            "breaker_core_done": "0",
                            "breaker_core_target_qty": "",
                            "resume_probation_active": "1",
                            "resume_probation_anchor_nav": f"{nav_st.nav:.8f}",
                            "resume_probation_started_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                    )
                    self.notifier.answer_callback_query(cb_id, "已解除熔断并进入试运行期")
                    self.notifier.send_message(
                        f"▶️ <b>已人工确认解除熔断并恢复新开仓</b>（峰值 NAV 已按 NAV/0.90 锚定至 {reanchored_peak_nav:.4f}，保留 10% 风控缓冲）。\n"
                        f"🛡️ 已自动启用 <b>50% 风险试运行期</b>，待净值自当前修复 +10% 后自动恢复满档；试运行期若再跌 -15% 将立即重新锁存。"
                    )
                    return "RESUMED"
                if action in ("FLATTEN_CONFIRM", "FLATTEN_CANCEL"):
                    with self._op_lock:
                        pf = self._active_flatten_prompt()
                        valid = bool(raw_id) and pf.get("token") == raw_id
                        if valid:
                            self.db.set_state("pending_flatten_json", "")
                            if action == "FLATTEN_CANCEL" and pf.get("prev_paused") is False:
                                self.db.set_paused(False)
                    if msg_id:
                        self.notifier.clear_inline_buttons(msg_id)
                    if not valid:
                        self.notifier.answer_callback_query(cb_id, "确认已过期")
                        self.notifier.send_message("⚠️ 全平确认已失效或过期（5 分钟有效），请重新发送 /flatten。")
                        return "FLATTEN_EXPIRED"
                    if action == "FLATTEN_CANCEL":
                        self.notifier.answer_callback_query(cb_id, "已取消全平")
                        self.notifier.send_message("❎ 已取消紧急全平操作，系统维持原状。")
                        return "FLATTEN_CANCELLED"
                    self.notifier.answer_callback_query(cb_id, "正在执行紧急全平...")
                    self.flatten_all_positions("Telegram人工紧急全平")
                    return "FLATTENED"
            self.notifier.answer_callback_query(cb_id, "未知操作")
            return "UNKNOWN_CB"

        msg = upd.get("message") or {}
        text = str(msg.get("text", "")).strip()
        if not text.startswith("/"):
            return "IGNORED"
        cmd = text.split()[0].lower()

        if cmd == "/pause":
            with self._op_lock:
                self.db.set_paused(True)
                # 确认窗内显式 /pause 优先，随后取消全平也不得解除这次暂停。
                pf = self._active_flatten_prompt()
                if pf.get("prev_paused") is False:
                    pf["prev_paused"] = True
                    self.db.set_state("pending_flatten_json", json.dumps(pf))
                self._position_version += 1
                pending_op = self._get_pending_earn_op()
                pending_buys = self._get_pending_buy_orders()
            pend_notes: List[str] = []
            if pending_buys:
                buy_desc = ", ".join(
                    f"{v.get('symbol', '?')}(oid={v.get('order_id') or '待核'},状态={v.get('status', 'NEW')})"
                    for v in pending_buys.values()
                )
                pend_notes.append(f"\n⏳ 存在已发未决买单：{html.escape(buy_desc)}（暂停不会自动撤单，如需撤单清仓请发送 /flatten）。")
            if pending_op:
                op_st = str(pending_op.get("status", "") or "").upper()
                stage_lbl = "尚未确认发送/发送中" if op_st == "SENDING" else ("已发待查(结果未知)" if op_st == "SENT_UNKNOWN" else "已受理待对账")
                pend_notes.append(
                    f"\n⏳ 当前存在在途生息操作[{stage_lbl}]：{pending_op.get('op_type')} "
                    f"{pending_op.get('amount')} {pending_op.get('asset', 'USDC')} "
                    f"(状态={op_st}, biz_id={pending_op.get('biz_id') or '待核对'})，系统将仅做只读对账不新增发起。"
                )
            pend_note = "".join(pend_notes)
            if not getattr(self.broker, "supports_native_stop_loss", True):
                hb = self._last_sl_guard_heartbeat_utc or "尚未记录"
                self.notifier.send_message(
                    f"🛑 <b>已暂停新开仓与自动生息申赎</b>（美股现货已有持仓由本机 15s 客户端实时止损守护，最近守护心跳：{hb}）。发送 /resume 恢复。{pend_note}"
                )
            else:
                self.notifier.send_message(f"🛑 <b>已暂停新开仓</b>（已有持仓仍由币安原生止损保护）。发送 /resume 恢复。{pend_note}")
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
                    "⚠️ <b>[熔断锁存二次确认]</b>\n"
                    "当前处于回撤熔断锁存状态，点击确认后将恢复新开仓，峰值 NAV 将按 <code>当前NAV / 0.90</code> 重锚并开启 50% 风险试运行期"
                    "（试运行期再跌 -15% 将立即重新锁存，5 分钟内有效）。" + cooldown_warn,
                    reply_markup=markup,
                )
                return "RESUME_PROMPTED"
            with self._op_lock:
                self.db.set_paused(False)
            self.notifier.send_message("▶️ <b>已恢复新开仓</b>，次日开盘将按策略队列正常执行。")
            return "RESUMED"
        if cmd in ("/earn", "/cash"):
            self._notify_manual_earn_advice(trigger_reason="手动查询 /earn", force_send=True)
            return "EARN_ADVICE"
        if cmd == "/status":
            open_pos = self._sync_tracked_positions_to_broker()
            nav_st = self._sync_nav_status(notify_flows=False)
            acc = getattr(nav_st, "snapshot", None) or self.broker.get_account_snapshot()
            # B02: /status 为纯只读查询，严禁修改试运行状态或触发自动毕业
            r_mult, _, throttle_lbl = self._resolve_risk_throttle(nav_st, allow_state_mutation=False)
            breaker_pct = self._max_dd_breaker_pct()
            cap_cfg_st = self.settings.get("capital") or {}
            cap = float(cap_cfg_st.get("capital_cap_usdt", 0.0))
            cap_lbl = "全额自动复利" if cap <= 0 else f"封顶 {cap:.0f}U"
            base_r_st = float(cap_cfg_st.get("risk_per_trade", 0.015))
            dyn_cfg_st = cap_cfg_st.get("dynamic_sizing")
            r_lo, _ = resolve_us_entry_risk(base_r_st, r_mult, 0.05, 0, dyn_cfg_st)
            r_mid, _ = resolve_us_entry_risk(base_r_st, r_mult, 0.20, 0, dyn_cfg_st)
            r_hi, hi_meta = resolve_us_entry_risk(base_r_st, r_mult, 0.35, 0, dyn_cfg_st)
            dyn_txt = (
                f"RS三档 {r_lo*100:.2f}%/{r_mid*100:.2f}%/{r_hi*100:.2f}% · 同业1.00x/0.80x/0.60x"
                if hi_meta.get("enabled")
                else f"固定 {r_mid*100:.2f}%"
            )
            sat_cnt = sum(1 for p in open_pos.values() if p.engine != "CORE")
            core_pos = open_pos.get(self._core_symbol())
            core_txt = f"{core_pos.qty:.4f} 股 (约 {core_pos.qty * core_pos.entry_price:.1f}U)" if (core_pos and core_pos.engine == "CORE") else "空仓"
            macro_raw = self.db.get_state("last_macro_json", "{}")
            macro = json.loads(macro_raw) if macro_raw else {}
            venue_lbl = "永续合约" if getattr(self.broker, "supports_native_stop_loss", True) else "普通美股现货 (0%费率 · 客户端止损守护)"
            val_note = " (休市收盘参考价)" if getattr(acc, "valuation_fallback", False) else ""
            flow_deg = nav_st.flow_sync_degraded or (self.db.get_state("flow_sync_degraded", "0") == "1")
            flow_warn = (
                "\n🚨 <b>流水同步告警: 外部出入金接口降级（高点与自动熔断已临时冻结保护，请核查 API 权限）</b>"
                if flow_deg
                else ""
            )
            yield_deg = nav_st.yield_sync_degraded or (self.db.get_state("yield_sync_degraded", "0") == "1")
            yield_warn = (
                "\n⚠️ <b>生息流水提示: Simple Earn 派息接口读取异常（不影响主净值与熔断，可用 /yield 补登）</b>"
                if yield_deg
                else ""
            )
            cum_y = self.db.get_total_passive_yield() if hasattr(self.db, "get_total_passive_yield") else 0.0
            cum_alpha = nav_st.cum_strategy_pnl - cum_y
            self.notifier.send_message(
                f"📡 <b>[{self.strategy.name} 系统状态]</b>\n"
                f"载体: <b>{venue_lbl}</b>\n"
                f"模式: <code>{self.mode}</code> | 状态: {'🛑 暂停' if self.db.is_paused() else '🟢 运行中'}\n"
                f"账户总资产: <b>{acc.total_margin_balance:.2f}U</b>{val_note} | 定仓口径: {cap_lbl}\n"
                f"单位净值 NAV: <b>{nav_st.nav:.4f}</b> (高点 {nav_st.peak_nav:.4f} | 真实回撤 {nav_st.dd_pct*100:.2f}% / 熔断 {breaker_pct*100:.0f}%)\n"
                f"风控档位(H1): <b>{throttle_lbl}</b>\n"
                f"动态定仓(U1/U4): <b>{dyn_txt}</b>\n"
                f"累计净投入本金: {nav_st.net_principal:.2f}U | 累计策略盈亏: <b>{nav_st.cum_strategy_pnl:+.2f}U</b> (纯交易 {cum_alpha:+.2f}U + 生息 {cum_y:+.2f}U)\n"
                f"卫星持仓: {sat_cnt} 槽 | 核卫底仓({self._core_symbol()}): {core_txt}\n"
                f"名义总仓位: {acc.total_notional:.1f}U\n"
                f"大盘宏观: {macro.get('regime_text', '待收盘更新')}{flow_warn}{yield_warn}"
            )
            return "STATUS"
        if cmd == "/rebalance":
            parts = text.split()
            self._sync_tracked_positions_to_broker()
            acc = self.broker.get_account_snapshot()
            us_eq = float(acc.total_margin_balance)
            cr_eq: Optional[float] = None
            read_err: Optional[str] = None
            if len(parts) > 1:
                try:
                    cr_eq = float(parts[1])
                except Exception:
                    cr_eq = None
            if cr_eq is None:
                cr_eq, read_err = read_latest_equity_from_db_with_status(str(BOT_DIR / "data_crypto" / "sop_crypto.db"))
            if cr_eq is None:
                err_hint = f"\n⚠️ 自动读取兄弟账本失败：{html.escape(read_err)}" if read_err else ""
                self.notifier.send_message(f"用法: <code>/rebalance 加密子账号净值U</code>（例如 <code>/rebalance 7000</code>）{err_hint}")
                return "REBALANCE_HELP"
            res_rb = evaluate_cross_account_rebalance(us_eq, cr_eq)
            self.notifier.send_message(format_rebalance_card(res_rb))
            return "REBALANCE"
        if cmd == "/screen":
            parts = text.split()
            arg = parts[1].strip().lower() if len(parts) > 1 else ""
            if arg in ("all", "broad", "us_broad"):
                scope = "us_broad"
                scope_lbl = "标普500 + 纳指100 + 币安全量"
            elif arg in ("fast", "watch", "watchlist"):
                scope = "watchlist"
                scope_lbl = "现网34池 + 备选快速体检"
            else:
                scope = "binance_all"
                scope_lbl = "34池 + 币安全量在架美股 + 加密6核"
            with self._screen_lock:
                if self._screen_running:
                    self.notifier.send_message("⏳ 观察池只读体检已在后台运行中，请稍候结果推送。")
                    return "SCREEN_BUSY"
                self._screen_running = True
            t = threading.Thread(
                target=self._run_screen_background,
                args=(scope,),
                daemon=True,
                name="sop-screen-worker",
            )
            t.start()
            self.notifier.send_message(
                f"🔍 <b>已启动观察池只读体检</b>（范围: <code>{html.escape(scope_lbl)}</code>），完成后将自动推送摘要。"
            )
            return "SCREEN_STARTED"
        if cmd == "/positions":
            pos_map = self.db.get_open_positions()
            if not pos_map:
                self.notifier.send_message("📭 当前无持仓。")
            else:
                lines = [f"📦 <b>当前持仓 ({len(pos_map)} 笔)</b>"]
                for p in pos_map.values():
                    if p.engine == "CORE":
                        lines.append(f"• [CORE] {p.symbol}({p.cn_name}) 数量={p.qty:.4f} 均价={p.entry_price:.2f} 护盾=宏观三态 ({p.hold_days}天)")
                    else:
                        tp_txt = f" | 盈={p.tp_price:.2f}" if p.tp_price else ""
                        lines.append(f"• [{p.engine}] {p.symbol}({p.cn_name}) 均价={p.entry_price:.2f} 损={p.cur_sl:.2f}{tp_txt} ({p.hold_days}天)")
                self.notifier.send_message("\n".join(lines))
            return "POSITIONS"
        if cmd == "/pending":
            rows = [r for r in self.db.get_recent_pending_signals(15) if r.get("status") == "PENDING"]
            if not rows:
                self.notifier.send_message("📭 当前无待执行开仓信号。")
            else:
                lines = [f"📝 <b>待执行开仓队列 ({len(rows)} 笔)</b>"]
                for r in rows:
                    lines.append(f"• #{r['id']} [{r['engine']}] {r['symbol']}({r['cn_name']}) {r['exec_date']} [{r['approval_status']}]")
                self.notifier.send_message("\n".join(lines))
            return "PENDING"
        if cmd == "/monthly":
            parts = text.split()
            ym_arg = parts[1].strip() if len(parts) > 1 else None
            self.notifier.send_message(self.format_monthly_report(ym_arg))
            return "MONTHLY"
        if cmd == "/slippage":
            parts = text.split()
            arg = parts[1].strip().lower() if len(parts) > 1 else "recent"
            mon = self.settings.get("monitoring") or {}
            win = max(1, int(mon.get("exec_slippage_alert_window") or 15))
            thr_bps = float(mon.get("exec_slippage_alert_bps") or 25.0)
            if arg in ("recent", "all"):
                bd = self.db.get_slippage_breakdown(limit=60 if arg == "recent" else None)
                scope_lbl = "最近 60 笔" if arg == "recent" else "全部历史"
            elif re.fullmatch(r"\d{4}-\d{2}", arg):
                bd = self.db.get_slippage_breakdown(year_month=arg)
                scope_lbl = f"月份 {arg}"
            else:
                self.notifier.send_message(
                    f"❌ 参数格式无效 (<code>{html.escape(arg[:32])}</code>)。用法: <code>/slippage [recent|all|YYYY-MM]</code>"
                )
                return "SLIPPAGE_ERROR"
            rec_st = self.db.get_recent_category_slippage_stats(["ENTRY", "SL", "CORE"], limit=win)
            a_lines = [
                f"🔔 非跳空执行警戒线（近 {rec_st['count']}/{win} 笔）: 均 <b>{rec_st['avg_bps']:+.1f} bps</b> / 阈值 {thr_bps:.0f} bps"
            ]
            self.notifier.send_message(format_slippage_report_card(self.strategy.name, bd, scope_lbl, a_lines))
            return "SLIPPAGE"
        if cmd == "/yield_undo":
            try:
                res_u = undo_manual_passive_yield(self.db)
                rm = res_u["removed"]
                self.notifier.send_message(
                    f"↩️ <b>[{self.strategy.name} 已撤销最近手动生息]</b>\n"
                    f"已移除: {rm['yield_date']} <b>{float(rm['amount_usdt']):+.4f} {rm['asset']}</b> ({html.escape(str(rm['note']))})\n"
                    f"剩余累计生息: <b>{res_u['total_yield_usdt']:+.2f}U</b>"
                )
                return "YIELD_UNDONE"
            except Exception as exc:
                self.notifier.send_message(f"❌ 撤销失败: {html.escape(str(exc))}")
                return "YIELD_ERROR"
        if cmd == "/yield":
            parts = text.split(maxsplit=2)
            if len(parts) < 2:
                rows = self.db.get_recent_passive_yields(8)
                tot_y = self.db.get_total_passive_yield()
                if not rows:
                    self.notifier.send_message(
                        f"💰 <b>[{self.strategy.name} 闲置生息账本]</b> 累计 <b>{tot_y:+.2f}U</b>\n"
                        "暂无记录。手动补登用法: <code>/yield 12.50 [YYYY-MM-DD] [SimpleEarn补登]</code>"
                    )
                else:
                    lines = [f"💰 <b>[{self.strategy.name} 闲置生息账本]</b> 累计 <b>{tot_y:+.2f}U</b>（最近 {len(rows)} 笔）"]
                    for yr in rows:
                        lines.append(
                            f"  • {yr['yield_date']} <b>{float(yr['amount_usdt']):+.4f} {yr['asset']}</b> [{yr['source']}] {html.escape(str(yr['note']))}"
                        )
                    self.notifier.send_message("\n".join(lines))
                return "YIELD_LIST"
            try:
                amt_y = float(parts[1])
                if (not math.isfinite(amt_y)) or amt_y <= 0.0 or amt_y > 1e12:
                    raise ValueError("生息金额必须为有限正数")
                rest = parts[2].strip() if len(parts) > 2 else ""
                y_date_override: Optional[str] = now_et().strftime("%Y-%m-%d")
                note_y = "Simple Earn手动补登"
                if rest:
                    toks = rest.split(maxsplit=1)
                    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", toks[0]):
                        y_date_override = toks[0]
                        note_y = toks[1].strip() if len(toks) > 1 else "Simple Earn手动补登"
                    else:
                        note_y = rest
                tg_msg_id = msg.get("message_id")
                ext_override = f"YIELD_MANUAL:TG:{tg_msg_id}" if tg_msg_id else None
                res_y = apply_manual_passive_yield(
                    self.db,
                    amt_y,
                    asset="USDC",
                    source="MANUAL",
                    note=note_y,
                    external_id_override=ext_override,
                    yield_date_override=y_date_override,
                )
                self.notifier.send_message(
                    f"💰 <b>[{self.strategy.name} 闲置生息已登记]</b>\n"
                    f"日期: {res_y['yield_date']} | 金额: <b>{res_y['amount_usdt']:+.4f} {res_y['asset']}</b> ({html.escape(note_y)})\n"
                    f"累计生息总额: <b>{res_y['total_yield_usdt']:+.2f}U</b>（误输可发 /yield_undo 撤销）"
                )
                return "YIELD_ADDED"
            except Exception as exc:
                self.notifier.send_message(f"❌ 生息登记失败: {html.escape(str(exc))}")
                return "YIELD_ERROR"
        if cmd in ("/deposit", "/withdraw"):
            parts = text.split(maxsplit=2)
            if len(parts) < 2:
                self.notifier.send_message(f"用法: <code>{cmd} 1000 [备注]</code>")
                return "FLOW_HELP"
            try:
                raw_amt = float(parts[1])
                if (not math.isfinite(raw_amt)) or raw_amt <= 0.0 or raw_amt > 1e12:
                    raise ValueError("金额必须为有限正数且在合理范围内")
                signed_amt = raw_amt if cmd == "/deposit" else -raw_amt
                note = parts[2].strip() if len(parts) > 2 else "Telegram手动登记"
                tg_msg_id = msg.get("message_id")
                ext_override = f"MANUAL:TG:{tg_msg_id}" if tg_msg_id else None
                self._sync_tracked_positions_to_broker()
                res = apply_manual_capital_flow(
                    self.db, self.broker, self.mode, signed_amt, note=note, external_id_override=ext_override
                )
                d_txt = "转入" if signed_amt > 0 else "转出"
                if res.get("queued"):
                    self.notifier.send_message(
                        f"⏳ <b>[{self.strategy.name} 手工资金流水已暂挂队列]</b>\n"
                        f"类型: {d_txt} <b>{res['amount_usdt']:+.2f}U</b> ({html.escape(note)})\n"
                        f"当前存在在途资金或净值/流水降级，为防错位折算份额已暂挂，待账务恢复可信后将按统一基线自动核销。"
                    )
                    return "DEPOSIT_QUEUED" if signed_amt > 0 else "WITHDRAW_QUEUED"
                self.notifier.send_message(
                    f"💵 <b>[{self.strategy.name} 资金流水已登记]</b>\n"
                    f"类型: {d_txt} <b>{res['amount_usdt']:+.2f}U</b> ({html.escape(note)})\n"
                    f"当前总净值: <b>{res['equity_after']:.2f}U</b> | 单位净值 NAV: <b>{res['nav']:.4f}</b>\n"
                    f"累计净投入本金: {res['net_principal']:.2f}U（下笔新信号将自动按最新净值缩放开仓）"
                )
                return "DEPOSIT" if signed_amt > 0 else "WITHDRAW"
            except Exception as exc:
                self.notifier.send_message(f"❌ 登记失败: {html.escape(str(exc))}")
                return "FLOW_ERROR"
        if cmd == "/flows":
            flows = self.db.get_recent_capital_flows(10)
            if not flows:
                self.notifier.send_message("📭 暂无外部资金转入/转出记录。")
            else:
                lines = [f"💵 <b>[{self.strategy.name} 最近资金流水 ({len(flows)} 笔)]</b>"]
                for fl in flows:
                    lines.append(
                        f"• {fl['flow_date']} <b>{float(fl['amount_usdt']):+.2f} {fl['asset']}</b> "
                        f"[{fl['source']}] NAV={float(fl['nav_before']):.4f} {html.escape(str(fl['note']))}"
                    )
                self.notifier.send_message("\n".join(lines))
            return "FLOWS"
        if cmd == "/flatten":
            pos_map = self._sync_tracked_positions_to_broker()
            ex_pos_err_cmd: Optional[str] = None
            try:
                ex_map = self.broker.get_exchange_positions()
            except Exception as exc:
                ex_map = {}
                ex_pos_err_cmd = str(exc)
                with self._op_lock:
                    self.db.set_paused(True)
            ex_orders_err_cmd: Optional[str] = None
            ex_orders_cmd: List[Dict] = []
            if hasattr(self.broker, "get_open_orders"):
                try:
                    ex_orders_cmd = self.broker.get_open_orders() or []
                except Exception as exc:
                    ex_orders_cmd = []
                    ex_orders_err_cmd = str(exc)
            pending_buys_cmd = self._get_pending_buy_orders()
            pending_sells_cmd = self._get_pending_sell_orders()
            all_syms = sorted(set(pos_map.keys()) | set(ex_map.keys()))
            if (not all_syms and not ex_orders_cmd and not pending_buys_cmd and not pending_sells_cmd
                    and ex_orders_err_cmd is None and ex_pos_err_cmd is None):
                self.notifier.send_message("📭 当前无任何持仓与活动挂单，无需平仓。")
                return "FLATTEN_EMPTY"
            tok = secrets.token_hex(4)
            with self._op_lock:
                prev_paused = self._active_flatten_prompt().get("prev_paused")
                if ex_pos_err_cmd is not None or not isinstance(prev_paused, bool):
                    prev_paused = bool(self.db.is_paused())
                self.db.set_paused(True)
                self.db.set_state("pending_flatten_json", json.dumps({
                    "token": tok, "expires_at": time.time() + 300.0, "prev_paused": prev_paused,
                }))
            summary_lines = [f"当前待清空持仓 <b>{len(all_syms)}</b> 只 | 活动挂单/未决买单 <b>{len(ex_orders_cmd) + len(pending_buys_cmd)}</b> 笔："]
            for s in all_syms:
                p = pos_map.get(s)
                if p:
                    summary_lines.append(f"  • [{p.engine}] {s}({p.cn_name}) 数量={p.qty} 均价={p.entry_price:.2f}")
                else:
                    summary_lines.append(f"  • [交易所] {s} 数量={abs(float(ex_map[s]['qty']))}")
            for o in ex_orders_cmd:
                if isinstance(o, dict):
                    summary_lines.append(f"  • [活动挂单] {o.get('symbol', '?')} {o.get('side', '')} oid={o.get('orderId', '')} 状态={o.get('status', '')}")
            for pb in pending_buys_cmd.values():
                summary_lines.append(f"  • [未决买单] {pb.get('symbol', '?')} oid={pb.get('order_id', '')} 状态={pb.get('status', '')}")
            for ps in pending_sells_cmd.values():
                summary_lines.append(f"  • [未决卖单] {ps.get('symbol', '?')} oid={ps.get('order_id', '')} 状态={ps.get('status', '')}")
            if ex_pos_err_cmd is not None:
                summary_lines.append(f"  • ⚠️ 查询交易所持仓异常，实际持仓未知，已暂停: {html.escape(ex_pos_err_cmd[:120])}")
            if ex_orders_err_cmd is not None:
                summary_lines.append(f"  • ⚠️ 查询活动挂单异常: {html.escape(ex_orders_err_cmd[:120])}")
            if hasattr(self.notifier, "send_flatten_confirmation"):
                self.notifier.send_flatten_confirmation(tok, summary_lines)
            else:
                self.notifier.send_message("\n".join(summary_lines))
            return "FLATTEN_PROMPTED"
        if cmd == "/help":
            self.notifier.send_message(
                "🤖 <b>SOP_US_v4 远程指令清单</b>\n"
                "/status — 查看净值、回撤、大盘宏观与运行状态\n"
                "/positions — 查看当前持仓与止损/止盈挂单\n"
                "/pending — 查看待开仓信号队列与审批状态\n"
                "/monthly [YYYY-MM] — 查看月度本金/纯交易Alpha/生息三拆归因\n"
                "/slippage [YYYY-MM|recent|all] — 查看五维成交滑点与跳空体检\n"
                "/yield [金额U] [YYYY-MM-DD] [备注] — 查看或补登 Simple Earn 闲置生息\n"
                "/yield_undo — 撤销最近一笔手动生息补登\n"
                "/earn — 扫描当前余额并计算精确活期转入/赎回金额\n"
                "/rebalance [加密净值U] — 检查 65/35 跨赛道再平衡偏离度\n"
                "/screen [fast|all] — 后台只读体检观察池与美股全盘替补（不改配置）\n"
                "/deposit &lt;金额&gt; / /withdraw &lt;金额&gt; — 手动登记出入金\n"
                "/flows — 查看最近外部资金划转流水\n"
                "/pause — 紧急暂停新开仓（不影响已有止损）\n"
                "/resume — 恢复新开仓\n"
                "/flatten — 紧急一键全平全部持仓并暂停（需二次确认按钮）"
            )
            return "HELP"
        return "UNKNOWN_CMD"

    def _run_screen_background(self, scope: str) -> None:
        """后台异步执行只读观察池与全盘体检，不阻塞主交易锁与 15s 止损守护。"""
        try:
            from bot.tools.universe_screener import format_screen_telegram_card, run_screening

            proxy_url = str((self.settings.get("network") or {}).get("proxy_url", ""))
            res = run_screening(
                source="live",
                scope=scope,
                us_db_path=self.db.db_path,
                proxy_url=proxy_url,
                max_workers=8,
            )
            rep_path = BOT_DIR / "data" / "reports" / "universe_review_latest.md"
            rep_path.parent.mkdir(parents=True, exist_ok=True)
            rep_path.write_text(str(res.get("markdown", "")), encoding="utf-8")
            self.notifier.send_message(format_screen_telegram_card(res))
        except Exception as exc:
            logger.exception("后台观察池体检失败(scope=%s): %s", scope, exc)
            self.notifier.send_message(f"❌ 观察池体检执行失败: {html.escape(str(exc))}")
        finally:
            with self._screen_lock:
                self._screen_running = False

    def process_telegram_updates(self) -> int:
        """守护进程定时轮询 Telegram 白名单消息与半自动审批按钮。"""
        raw_off = self.db.get_state("last_tg_offset", "")
        bootstrapped = self.db.get_state("tg_offset_initialized", "") == "1"
        offset = int(raw_off) + 1 if raw_off.isdigit() else None
        updates = self.notifier.poll_updates(offset=offset)
        max_uid = getattr(self.notifier, "last_seen_update_id", None)
        if not bootstrapped and not raw_off:
            if not bool(getattr(self.notifier, "last_poll_succeeded", True)):
                logger.warning("全新库首次拉取 Telegram 指令失败，暂不标记 tg_offset_initialized")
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
                logger.warning("全新库首次启动跳过 %d 条历史 Telegram 积压指令", total_drained)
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
                logger.warning("处理 Telegram 指令异常: %s", exc)
        if max_uid is not None and (not raw_off or (raw_off.isdigit() and max_uid > int(raw_off))):
            self.db.set_state("last_tg_offset", str(max_uid))
        return handled


def run_inspect_binance(settings: Dict, universe: List[SymbolConfig]) -> Dict:
    """阶段 0 只读合约摸底：核查 34 只标的币安上线状态、精度、流动性、标记价偏离与 1,000U 兼容性。"""
    net = settings.get("network", {})
    client = BinanceFuturesAdapter(proxy_url=net.get("proxy_url", ""), timeout_sec=int(net.get("timeout_sec", 20)))
    syms = [u.symbol for u in universe]
    specs = client.get_contract_specs(syms)
    vols = client.get_24h_quote_volumes()
    books = client.get_all_book_tickers()
    prems = client.get_all_premium_index()

    rows = []
    pass_1k = 0
    pass_10k = 0
    pass_liq = 0
    online_cnt = 0

    for u in universe:
        spec = specs.get(u.symbol)
        if not spec or spec.status != "TRADING":
            rows.append({"symbol": u.symbol, "cn_name": u.cn_name, "category": u.category, "online": False})
            continue
        online_cnt += 1
        bid1, ask1 = books.get(u.symbol, (0.0, 0.0))
        spread_pct = ((ask1 - bid1) / ask1 * 100.0) if ask1 > 0 else 99.0
        vol_m = vols.get(u.symbol, 0.0) / 1e6
        prem = prems.get(u.symbol, {})
        mark_px = prem.get("markPrice", ask1)
        idx_px = prem.get("indexPrice", ask1)
        mark_dev_pct = (abs(mark_px - idx_px) / idx_px * 100.0) if idx_px > 0 else 0.0
        fund_8h_pct = prem.get("lastFundingRate", 0.0) * 100.0
        liq_ok = (vol_m >= 5.0) and (spread_pct <= 0.25)
        if liq_ok:
            pass_liq += 1

        # 按典型 3.0% ATR（引擎A 6%止损距）测试 1,000U 与 10,000U 算仓兼容性
        est_atr = ask1 * 0.03
        est_sl = ask1 - 2.0 * est_atr
        p1k = compute_order_plan(1000.0, 1000.0, u.symbol, "A", ask1, est_sl, est_atr, 0.0, spec)
        p10k = compute_order_plan(10000.0, 10000.0, u.symbol, "A", ask1, est_sl, est_atr, 0.0, spec)
        if p1k.accepted:
            pass_1k += 1
        if p10k.accepted:
            pass_10k += 1

        rows.append(
            {
                "symbol": u.symbol,
                "cn_name": u.cn_name,
                "category": u.category,
                "online": True,
                "contract_type": spec.contract_type,
                "price": round(ask1, 4),
                "step_size": spec.step_size,
                "min_qty": spec.min_qty,
                "min_notional": spec.min_notional,
                "tick_size": spec.tick_size,
                "vol24h_m": round(vol_m, 2),
                "spread_pct": round(spread_pct, 4),
                "mark_dev_pct": round(mark_dev_pct, 4),
                "funding_8h_pct": round(fund_8h_pct, 4),
                "liq_ok": liq_ok,
                "compat_1k": p1k.accepted,
                "compat_1k_note": f"{p1k.qty}股/{p1k.target_notional:.1f}U" if p1k.accepted else p1k.reject_reason,
                "compat_10k": p10k.accepted,
            }
        )

    out = {
        "inspected_at_bjt": now_bjt().strftime("%Y-%m-%d %H:%M:%S"),
        "total": len(universe),
        "online": online_cnt,
        "pass_liquidity": pass_liq,
        "compat_1k_count": pass_1k,
        "compat_10k_count": pass_10k,
        "items": rows,
    }
    out_path = BOT_DIR / "data" / "binance_inspect_latest.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return out


def run_inspect_equity(settings: Dict, universe: List[SymbolConfig]) -> Dict:
    """只读摸底币安普通美股现货（/sapi/v1/equity/*）与 bStocks 代币化现货覆盖率及权限。"""
    net = settings.get("network", {})
    probe = BinanceEquityProbe(
        api_key=os.getenv("BINANCE_API_KEY", ""),
        api_secret=os.getenv("BINANCE_API_SECRET", ""),
        proxy_url=net.get("proxy_url", ""),
        timeout_sec=int(net.get("timeout_sec", 20)),
    )
    out_path = BOT_DIR / "data" / "binance_equity_inspect_latest.json"
    out = probe.run_full_probe(universe, out_path=out_path)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return out


def build_engine(
    settings: Dict,
    macro_cfg: Dict,
    universe: List[SymbolConfig],
    mode_override: Optional[str] = None,
    reset_ledger: bool = False,
) -> SopBotEngine:
    exe_cfg = settings.get("execution", {})
    mode = validate_runtime_mode(mode_override if mode_override is not None else exe_cfg.get("mode"))
    venue = validate_us_venue(exe_cfg.get("venue"))
    if mode == "live" and bool(settings.get("_loaded_from_example", False)):
        raise RuntimeError("安全红线：实盘 live 模式禁止回退加载 settings.example.yaml，请先显式创建正式 bot/config/settings.yaml！")
    net = settings.get("network", {})
    proxy = net.get("proxy_url", "")
    timeout = int(net.get("timeout_sec", 20))
    db = StateDB(settings["storage"].get("db_path", "bot/data/sop_bot.db"))
    db.check_or_bind_runtime_identity(mode=mode, venue=venue, allow_reset=reset_ledger)
    api_key = os.getenv("BINANCE_API_KEY", "")
    api_secret = os.getenv("BINANCE_API_SECRET", "")

    md = settings.get("market_data", {})
    cap_cfg = settings.get("capital", {})
    if venue == "equity_spot":
        live_client: BrokerAdapter = BinanceEquitySpotAdapter(
            universe=universe,
            api_key=api_key,
            api_secret=api_secret,
            proxy_url=proxy,
            timeout_sec=timeout,
            tokenize=bool(exe_cfg.get("equity_tokenize", False)),
            ohlcv_cache_dir=str(md.get("cache_dir", "bot/data/ohlcv_cache")),
            enable_sub_transfer_query=bool(cap_cfg.get("enable_sub_transfer_query", True)),
        )
    else:
        live_client = BinanceFuturesAdapter(
            api_key=api_key,
            api_secret=api_secret,
            proxy_url=proxy,
            timeout_sec=timeout,
        )

    if mode == "paper":
        broker: BrokerAdapter = PaperBrokerAdapter(
            db, live_client, float(settings["capital"].get("paper_initial_equity", 1000.0))
        )
    else:
        broker = live_client
        try:
            live_client.sync_server_time()
        except Exception as exc:
            logger.warning("美股启动对时 sync_server_time 跳过: %s", exc)
        earn_perm_ok = False
        try:
            perm = broker.check_api_restrictions()
            if perm.get("checked"):
                if not perm.get("ipRestrict", True):
                    logger.warning("安全提醒：美股子账号 API Key 未开启 IP 白名单限制！")
                earn_perm_ok = (perm.get("enableWithdrawals") is False) and (perm.get("enableSpotAndMarginTrading") is True)
                if (settings.get("simple_earn_auto_sweep") or {}).get("enabled") is True and not earn_perm_ok:
                    logger.warning("安全降级：美股子账号未确认开启现货及杠杆交易权限，已自动禁用 Simple Earn 写入操作！")
        except SecurityViolation:
            raise
        except Exception as exc:
            logger.warning("校验美股 API 权限失败（已安全禁用 Simple Earn 写入操作，保留监控与止损）: %s", exc)
        settings["_earn_api_perm_ok"] = earn_perm_ok
    fetcher = MarketDataFetcher(
        proxy_url=proxy,
        timeout_sec=timeout,
        history_range=md.get("history_range", "2y"),
        include_pre_post=bool(md.get("include_pre_post", False)),
        dual_source_max_diff_pct=float(md.get("dual_source_max_diff_pct", 0.003)),
        request_delay_sec=float(md.get("request_delay_sec", 0.18)),
        cache_dir=md.get("cache_dir", "bot/data/ohlcv_cache"),
        provider=md.get("provider", "auto"),
        twelvedata_rpm=int(md.get("twelvedata_rpm", 8)),
    )
    notifier = TelegramNotifier(proxy_url=proxy, timeout_sec=timeout, async_queue=True)
    atexit.register(notifier.flush)
    return SopBotEngine(settings, macro_cfg, universe, mode, db, broker, fetcher, notifier)


def main() -> None:
    parser = argparse.ArgumentParser(description="SOP_US_v3B 币安美股永续 24H 全自动交易机器人")
    parser.add_argument("--settings", type=str, default=None, help="自定义 settings.yaml 路径")
    parser.add_argument("--mode", type=str, choices=["paper", "semi_auto", "live"], default=None)
    parser.add_argument(
        "--job",
        type=str,
        choices=["inspect_binance", "inspect_equity", "post_close", "market_open", "watchdog", "monthly_report", "check_rebalance"],
        default=None,
    )
    parser.add_argument("--dry-run", action="store_true", help="只算不落库不下单")
    parser.add_argument("--daemon", action="store_true", help="启动 7x24H 常驻定时调度器")
    parser.add_argument("--reset-ledger", action="store_true", help="切换 mode/venue 时显式备份并重置运行期账本")
    args = parser.parse_args()

    settings, macro_cfg, universe = load_configs(args.settings)
    setup_logging(settings["storage"].get("log_dir", "bot/logs"))

    if args.job == "inspect_binance":
        run_inspect_binance(settings, universe)
        return
    if args.job == "inspect_equity":
        run_inspect_equity(settings, universe)
        return

    engine = build_engine(settings, macro_cfg, universe, args.mode, reset_ledger=args.reset_ledger)

    if args.job == "post_close":
        res = engine.run_post_close(dry_run=args.dry_run)
        engine.notifier.flush()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    if args.job == "market_open":
        res = engine.run_market_open(dry_run=args.dry_run)
        engine.notifier.flush()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    if args.job == "watchdog":
        res = engine.run_watchdog()
        engine.notifier.flush()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    if args.job == "monthly_report":
        res = engine.run_monthly_report(force=True)
        engine.notifier.flush()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    if args.job == "check_rebalance":
        res = engine.run_daily_rebalance_check(force=True)
        engine.notifier.flush()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    if args.daemon:
        engine.db.start_wal_keepalive()
        atexit.register(engine.db.close_wal_keepalive)
        sched = BlockingScheduler(timezone=ET_TZ)

        def _guarded_post_close() -> None:
            if is_nyse_trading_day(now_et().date()):
                try:
                    engine.run_post_close(dry_run=args.dry_run)
                except Exception as exc:
                    logger.exception("收盘定时任务 post_close 执行异常")
                    engine.notifier.send_message(
                        f"🚨 <b>[定时任务异常] 收盘扫描 post_close 失败</b>\n"
                        f"{html.escape(str(exc)[:300])}\n"
                        f"请检查 VPS 日志：sudo docker logs --tail 80 sop-us-v4-bot"
                    )

        def _guarded_market_open() -> None:
            if is_nyse_trading_day(now_et().date()):
                try:
                    engine.run_market_open(dry_run=args.dry_run)
                except Exception as exc:
                    logger.exception("开盘定时任务 market_open 执行异常")
                    engine.notifier.send_message(
                        f"🚨 <b>[定时任务异常] 开盘执行 market_open 失败</b>\n"
                        f"{html.escape(str(exc)[:300])}\n"
                        f"请检查 VPS 日志：sudo docker logs --tail 80 sop-us-v4-bot"
                    )

        def _guarded_post_close_retry() -> None:
            cur_d = now_et().date()
            if is_nyse_trading_day(cur_d) and engine.db.get_state("last_post_close_date", "") < cur_d.strftime("%Y-%m-%d"):
                logger.warning("16:25 ET 兜底重试：检测到 %s 尚未完成收盘扫描，立即补跑", cur_d.strftime("%Y-%m-%d"))
                _guarded_post_close()

        def _guarded_pre_open_earn_redeem() -> None:
            if is_nyse_trading_day(now_et().date()):
                try:
                    engine.run_pre_open_earn_redeem(dry_run=args.dry_run)
                except Exception as exc:
                    logger.warning("09:20 ET 锁外预赎回定时任务异常（不阻塞开盘与止损）: %s", exc)

        touch_daemon_heartbeat()
        sched.add_job(touch_daemon_heartbeat, IntervalTrigger(seconds=30, timezone=ET_TZ), id="daemon_heartbeat", max_instances=1, misfire_grace_time=60, coalesce=True)
        sched.add_job(_guarded_post_close, CronTrigger(hour=16, minute=5, timezone=ET_TZ), id="post_close", max_instances=1, misfire_grace_time=600, coalesce=True)
        sched.add_job(_guarded_post_close_retry, CronTrigger(day_of_week="mon-fri", hour=16, minute=25, timezone=ET_TZ), id="post_close_retry", max_instances=1, misfire_grace_time=600, coalesce=True)
        sched.add_job(_guarded_pre_open_earn_redeem, CronTrigger(day_of_week="mon-fri", hour=9, minute=20, timezone=ET_TZ), id="pre_open_earn_redeem", max_instances=1, misfire_grace_time=600, coalesce=True)
        sched.add_job(_guarded_market_open, CronTrigger(hour=9, minute=32, timezone=ET_TZ), id="market_open", max_instances=1, misfire_grace_time=600, coalesce=True)
        sched.add_job(engine.run_watchdog, IntervalTrigger(minutes=15, timezone=ET_TZ), id="watchdog", max_instances=1, misfire_grace_time=600, coalesce=True)
        sched.add_job(engine.process_telegram_updates, IntervalTrigger(seconds=5, timezone=ET_TZ), id="tg_poll", max_instances=1, misfire_grace_time=60, coalesce=True)
        sched.add_job(engine.run_monthly_report, CronTrigger(day=1, hour=9, minute=0, timezone=ET_TZ), id="monthly_report", max_instances=1, misfire_grace_time=3600, coalesce=True)
        if not getattr(engine.broker, "supports_native_stop_loss", True):
            sl_sec = int(settings.get("execution", {}).get("equity_sl_guard_interval_sec", 15))
            sched.add_job(engine.run_client_sl_guard, IntervalTrigger(seconds=sl_sec, timezone=ET_TZ), id="client_sl_guard", max_instances=1, misfire_grace_time=60, coalesce=True)
            logger.info("已启用普通美股现货客户端实时止损守护 (每 %d 秒轮询)", sl_sec)
        # 启动补跑交给调度器，避免阻塞心跳和客户端止损。
        try:
            cur_et = now_et()
            today_et = cur_et.strftime("%Y-%m-%d")
            if is_nyse_trading_day(cur_et.date()) and (cur_et.hour > 16 or (cur_et.hour == 16 and cur_et.minute >= 10)):
                if engine.db.get_state("last_post_close_date", "") < today_et:
                    logger.warning("启动自检发现 %s 收盘扫描尚未执行，排队补跑一次", today_et)
                    sched.add_job(
                        _guarded_post_close,
                        DateTrigger(run_date=datetime.now(ET_TZ) + timedelta(seconds=3)),
                        id="startup_post_close_catchup", misfire_grace_time=600,
                    )
        except Exception as exc:
            logger.warning("启动收盘漏跑自检异常: %s", exc)
        logger.info("%s 机器人守护进程已启动 (mode=%s, ET 16:05 / 09:32 / 15m watchdog / 5s tg_poll / 月度归因)", engine.strategy.name, engine.mode)
        sched.start()
        return

    parser.print_help()


if __name__ == "__main__":
    main()
