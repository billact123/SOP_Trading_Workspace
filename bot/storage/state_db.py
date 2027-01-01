"""SQLite WAL 本地持久化状态库：持仓元数据、待执行信号队列、历史账本、净值高水位与审计日志。"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from bot.core.models import PositionRecord, SignalCandidate
from bot.core.strategy_us_v3b import _sanitize_positive_float


def validate_runtime_mode(raw_mode: Any) -> str:
    if not isinstance(raw_mode, str) or raw_mode not in ("paper", "semi_auto", "live"):
        raise ValueError(f"无效运行模式 mode={raw_mode!r}，仅允许 paper、semi_auto、live")
    return raw_mode


def validate_us_venue(raw_venue: Any) -> str:
    if not isinstance(raw_venue, str) or raw_venue not in ("equity_spot", "futures"):
        raise ValueError(f"无效美股交易场所 venue={raw_venue!r}，仅允许 equity_spot、futures")
    return raw_venue


def _utc_now() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def calc_adverse_slippage_bps(
    side: str,
    expected_price: float,
    filled_price: float,
    direction: int = 1,
) -> float:
    """计算有方向真实滑点（bps，正数恒代表不利滑点，负数代表有利价格改善）。

    - 买入成交（多头 OPEN 或空头 CLOSE/SL/TP）：filled > expected 为不利滑点（正）
    - 卖出成交（空头 OPEN 或多头 CLOSE/SL/TP）：filled < expected 为不利滑点（正）
    """
    exp = float(expected_price or 0.0)
    fil = float(filled_price or 0.0)
    if exp <= 0.0 or fil <= 0.0:
        return 0.0
    d = 1 if int(direction or 1) >= 0 else -1
    is_open = str(side or "").strip().upper().startswith("OPEN")
    is_buy_fill = (d == 1 and is_open) or (d == -1 and not is_open)
    if is_buy_fill:
        return ((fil - exp) / exp) * 10000.0
    return ((exp - fil) / exp) * 10000.0


def infer_fill_category(
    engine: str,
    side: str,
    note: str = "",
    explicit_category: str = "",
) -> str:
    """将成交归入标准五维滑点分类：ENTRY / SL / GAP_SL / TP / CORE / MANUAL_EXIT。"""
    exp = str(explicit_category or "").strip().upper()
    if exp:
        return exp
    eng_u = str(engine or "").strip().upper()
    side_u = str(side or "").strip().upper()
    note_s = str(note or "")
    if eng_u == "CORE":
        return "CORE"
    if side_u.startswith("OPEN"):
        return "ENTRY"
    if side_u == "GAP_SL" or "跳空" in note_s:
        return "GAP_SL"
    if "时间止损" in note_s or "满10" in note_s:
        return "MANUAL_EXIT"
    if side_u == "SL_CLOSE" or "止损" in note_s or "SL" in side_u:
        return "SL"
    if side_u == "TP_CLOSE" or "止盈" in note_s or "TP" in side_u:
        return "TP"
    return "MANUAL_EXIT"


def _calc_percentile(sorted_vals: List[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = max(0.0, min(1.0, q)) * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


class _AutoClosingConnection(sqlite3.Connection):
    """离开 with 上下文时保留 SQLite 自动提交/回滚语义并强制 close() 释放句柄。"""

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


class StateDB:
    """线程安全、WAL 模式的轻量状态数据库。"""

    def __init__(self, db_path: str = "bot/data/sop_bot.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._keepalive_conn: Optional[sqlite3.Connection] = None
        self._init_schema()

    def start_wal_keepalive(self) -> None:
        """在常驻守护进程内保持 1 条轻量 SQLite 连接，防止空闲期 -shm/-wal 被清理导致只读看板报错（L-5）。"""
        with self._lock:
            if self._keepalive_conn is not None:
                return
            conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("SELECT 1").fetchone()
            self._keepalive_conn = conn

    def close_wal_keepalive(self) -> None:
        with self._lock:
            if self._keepalive_conn is not None:
                try:
                    self._keepalive_conn.close()
                except Exception:
                    pass
                self._keepalive_conn = None

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, factory=_AutoClosingConnection)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS positions (
                    symbol TEXT PRIMARY KEY,
                    cn_name TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    qty REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    initial_sl REAL NOT NULL,
                    cur_sl REAL NOT NULL,
                    tp_price REAL,
                    peak_fav REAL NOT NULL,
                    entry_atr REAL NOT NULL DEFAULT 0.0,
                    trail_date TEXT NOT NULL DEFAULT '',
                    sl_order_id TEXT NOT NULL DEFAULT '',
                    tp_order_id TEXT NOT NULL DEFAULT '',
                    entry_date TEXT NOT NULL,
                    hold_days INTEGER NOT NULL DEFAULT 0,
                    pending_exit INTEGER NOT NULL DEFAULT 0,
                    pending_exit_reason TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'OPEN',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS pending_signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signal_date TEXT NOT NULL,
                    exec_date TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    cn_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    signal_close REAL NOT NULL,
                    initial_sl REAL NOT NULL,
                    atr14 REAL NOT NULL,
                    atr_pct REAL NOT NULL,
                    rs63 REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    approval_status TEXT NOT NULL DEFAULT 'AUTO',
                    reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(signal_date, symbol, engine)
                );

                CREATE TABLE IF NOT EXISTS trade_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    cn_name TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    entry_date TEXT NOT NULL,
                    exit_date TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    exit_price REAL NOT NULL,
                    initial_sl REAL NOT NULL,
                    qty REAL NOT NULL,
                    gross_pnl_usdt REAL NOT NULL,
                    fee_usdt REAL NOT NULL,
                    funding_usdt REAL NOT NULL,
                    net_pnl_usdt REAL NOT NULL,
                    net_r REAL NOT NULL,
                    exit_reason TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS equity_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    real_equity REAL NOT NULL,
                    effective_equity REAL NOT NULL,
                    peak_equity REAL NOT NULL,
                    dd_pct REAL NOT NULL,
                    total_notional REAL NOT NULL,
                    leverage REAL NOT NULL,
                    active_count INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS bot_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    symbol TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    result_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS execution_fills (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    trade_date TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    side TEXT NOT NULL,
                    expected_price REAL NOT NULL,
                    filled_price REAL NOT NULL,
                    slippage_bps REAL NOT NULL,
                    qty REAL NOT NULL,
                    notional_usdt REAL NOT NULL,
                    fee_usdt REAL NOT NULL DEFAULT 0.0,
                    note TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS capital_flows (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    flow_date TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    amount_usdt REAL NOT NULL,
                    asset TEXT NOT NULL DEFAULT 'USDT',
                    source TEXT NOT NULL DEFAULT 'MANUAL',
                    external_id TEXT NOT NULL UNIQUE,
                    nav_before REAL NOT NULL DEFAULT 1.0,
                    shares_delta REAL NOT NULL DEFAULT 0.0,
                    equity_after REAL NOT NULL DEFAULT 0.0,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS funding_income (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    income_date TEXT NOT NULL,
                    symbol TEXT NOT NULL DEFAULT '',
                    asset TEXT NOT NULL DEFAULT 'USDT',
                    amount_usdt REAL NOT NULL,
                    external_id TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS passive_yield (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    yield_date TEXT NOT NULL,
                    asset TEXT NOT NULL DEFAULT 'USDT',
                    amount_usdt REAL NOT NULL,
                    source TEXT NOT NULL DEFAULT 'MANUAL',
                    external_id TEXT NOT NULL UNIQUE,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            # executescript 会提交已有事务，必须在它之后取得写锁再检查列。
            conn.execute("BEGIN IMMEDIATE")
            # 幂等迁移：为多空双向策略补齐 direction 列（1=做多, -1=做空），兼容存量美股数据库
            for tbl in ("positions", "pending_signals", "trade_history"):
                cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if "direction" not in cols:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN direction INTEGER NOT NULL DEFAULT 1")
                if tbl == "positions" and "trail_date" not in cols:
                    conn.execute("ALTER TABLE positions ADD COLUMN trail_date TEXT NOT NULL DEFAULT ''")
                if tbl == "positions" and "entry_atr" not in cols:
                    try:
                        conn.execute("ALTER TABLE positions ADD COLUMN entry_atr REAL NOT NULL DEFAULT 0.0")
                    except sqlite3.OperationalError as exc:
                        if "duplicate column name: entry_atr" not in str(exc).lower():
                            raise
            fill_cols = {r["name"] for r in conn.execute("PRAGMA table_info(execution_fills)").fetchall()}
            if "direction" not in fill_cols:
                conn.execute("ALTER TABLE execution_fills ADD COLUMN direction INTEGER NOT NULL DEFAULT 1")
            if "category" not in fill_cols:
                conn.execute("ALTER TABLE execution_fills ADD COLUMN category TEXT NOT NULL DEFAULT ''")
            eq_cols = {r["name"] for r in conn.execute("PRAGMA table_info(equity_snapshots)").fetchall()}
            for col_name, col_def in (
                ("nav", "REAL NOT NULL DEFAULT 1.0"),
                ("peak_nav", "REAL NOT NULL DEFAULT 1.0"),
                ("shares", "REAL NOT NULL DEFAULT 0.0"),
                ("net_principal", "REAL NOT NULL DEFAULT 0.0"),
            ):
                if col_name not in eq_cols:
                    conn.execute(f"ALTER TABLE equity_snapshots ADD COLUMN {col_name} {col_def}")
            flow_cols = {r["name"] for r in conn.execute("PRAGMA table_info(capital_flows)").fetchall()}
            if "matched_external_id" not in flow_cols:
                conn.execute("ALTER TABLE capital_flows ADD COLUMN matched_external_id TEXT NOT NULL DEFAULT ''")
            yield_cols = {r["name"] for r in conn.execute("PRAGMA table_info(passive_yield)").fetchall()}
            if "matched_external_id" not in yield_cols:
                conn.execute("ALTER TABLE passive_yield ADD COLUMN matched_external_id TEXT NOT NULL DEFAULT ''")
            for tbl in ("trade_history", "execution_fills"):
                t_cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if "idempotency_key" not in t_cols:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN idempotency_key TEXT DEFAULT NULL")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_trade_history_idem ON trade_history(idempotency_key) WHERE idempotency_key IS NOT NULL"
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_execution_fills_idem ON execution_fills(idempotency_key) WHERE idempotency_key IS NOT NULL"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_execution_fills_cat_id ON execution_fills(category, id DESC)"
            )
        self._backfill_legacy_nav_if_needed()
        self._ensure_legacy_nav_init_ms()
        self._migrate_legacy_execution_fills()

    def _migrate_legacy_execution_fills(self) -> None:
        """存量库一次性幂等迁移：回填 execution_fills 的真实多空方向、五维分类，并用有方向公式重算历史反号滑点。"""
        if self.get_state("exec_fills_v2_migrated", "") == "1":
            return
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, trade_date, symbol, engine, side, expected_price, filled_price, note, idempotency_key, direction, category FROM execution_fills"
            ).fetchall()
            for r in rows:
                old_cat = str(r["category"] or "").strip()
                side_u = str(r["side"] or "").strip().upper()
                sym = str(r["symbol"] or "").strip().upper()
                tdate = str(r["trade_date"] or "")
                fil_px = float(r["filled_price"] or 0.0)
                exp_px = float(r["expected_price"] or 0.0)
                idem = r["idempotency_key"]
                real_dir: Optional[int] = None

                # 优先通过 idempotency_key 精确对齐 trade_history 真实多空方向
                if idem:
                    tr = conn.execute(
                        "SELECT direction FROM trade_history WHERE idempotency_key = ? LIMIT 1", (idem,)
                    ).fetchone()
                    if tr is not None:
                        real_dir = 1 if int(tr["direction"] or 1) >= 0 else -1

                if real_dir is None:
                    if side_u.startswith("OPEN"):
                        pos_rows = conn.execute(
                            "SELECT direction, entry_price FROM positions WHERE symbol = ? AND entry_date = ?",
                            (sym, tdate),
                        ).fetchall()
                        for pr in pos_rows:
                            if fil_px <= 0 or abs(float(pr["entry_price"] or 0.0) - fil_px) <= max(1e-4, 0.002 * fil_px):
                                real_dir = 1 if int(pr["direction"] or 1) >= 0 else -1
                                break
                        if real_dir is None:
                            tr_rows = conn.execute(
                                "SELECT direction, entry_price FROM trade_history WHERE symbol = ? AND entry_date = ?",
                                (sym, tdate),
                            ).fetchall()
                            for tr in tr_rows:
                                if fil_px <= 0 or abs(float(tr["entry_price"] or 0.0) - fil_px) <= max(1e-4, 0.002 * fil_px):
                                    real_dir = 1 if int(tr["direction"] or 1) >= 0 else -1
                                    break
                    else:
                        tr_rows = conn.execute(
                            "SELECT direction, exit_price FROM trade_history WHERE symbol = ? AND exit_date = ? ORDER BY id DESC",
                            (sym, tdate),
                        ).fetchall()
                        for tr in tr_rows:
                            if fil_px <= 0 or abs(float(tr["exit_price"] or 0.0) - fil_px) <= max(1e-4, 0.002 * fil_px):
                                real_dir = 1 if int(tr["direction"] or 1) >= 0 else -1
                                break
                        if real_dir is None and len(tr_rows) == 1:
                            real_dir = 1 if int(tr_rows[0]["direction"] or 1) >= 0 else -1

                if real_dir is None:
                    real_dir = 1 if int(r["direction"] or 1) >= 0 else -1
                new_cat = infer_fill_category(r["engine"], side_u, r["note"], explicit_category=old_cat)
                new_slip = calc_adverse_slippage_bps(side_u, exp_px, fil_px, direction=real_dir)
                conn.execute(
                    "UPDATE execution_fills SET direction = ?, category = ?, slippage_bps = ? WHERE id = ?",
                    (real_dir, new_cat, new_slip, int(r["id"])),
                )
            conn.execute(
                """
                INSERT INTO bot_state(key, value, updated_at)
                VALUES ('exec_fills_v2_migrated', '1', ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (_utc_now(),),
            )

    def _ensure_legacy_nav_init_ms(self) -> None:
        """存量升级兜底：若已标记 nav_initialized=1 但缺少 nav_init_ms，按最早快照或建账时间戳补齐。"""
        if self.get_state("nav_initialized", "") != "1":
            return
        cur_init = int(float(self.get_state("nav_init_ms", "0") or 0))
        if cur_init > 0:
            return
        derived_ms: Optional[int] = None
        with self._connect() as conn:
            row_eq = conn.execute(
                "SELECT ts FROM equity_snapshots WHERE real_equity > 0 ORDER BY id ASC LIMIT 1"
            ).fetchone()
            ts_cand = str(row_eq["ts"]) if (row_eq and row_eq["ts"]) else ""
            if not ts_cand:
                row_st = conn.execute(
                    "SELECT updated_at FROM bot_state WHERE key IN ('nav_initialized', 'nav_shares') ORDER BY updated_at ASC LIMIT 1"
                ).fetchone()
                ts_cand = str(row_st["updated_at"]) if (row_st and row_st["updated_at"]) else ""
            if ts_cand:
                try:
                    dt = datetime.strptime(ts_cand, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                    derived_ms = int(dt.timestamp() * 1000)
                except Exception:
                    derived_ms = None
        if not derived_ms or derived_ms <= 0:
            derived_ms = int(datetime.now(tz=timezone.utc).timestamp() * 1000)
        self.set_state("nav_init_ms", str(derived_ms))

    def _backfill_legacy_nav_if_needed(self) -> None:
        """存量旧库升级自愈：按最早快照锚定真实本金并逐条回填历史 NAV 与回撤。"""
        if self.get_state("nav_backfilled_v2", "") == "1":
            return
        nav_update: Optional[tuple[float, float, float, Optional[int]]] = None
        with self._connect() as conn:
            flow_cnt_row = conn.execute("SELECT COUNT(1) AS c FROM capital_flows").fetchone()
            flow_cnt = int(flow_cnt_row["c"]) if flow_cnt_row else 0
            rows = conn.execute(
                "SELECT id, ts, real_equity, shares FROM equity_snapshots ORDER BY id ASC"
            ).fetchall()
            has_legacy = any(float(r["shares"] or 0.0) <= 0 and float(r["real_equity"] or 0.0) > 0 for r in rows)
            if flow_cnt == 0 and has_legacy:
                valid_rows = [r for r in rows if float(r["real_equity"] or 0.0) > 0]
                if valid_rows:
                    base_shares = float(valid_rows[0]["real_equity"])
                    init_ms_parsed: Optional[int] = None
                    try:
                        ts0 = str(valid_rows[0]["ts"] or "")
                        if ts0:
                            dt0 = datetime.strptime(ts0, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                            init_ms_parsed = int(dt0.timestamp() * 1000)
                    except Exception:
                        init_ms_parsed = None
                    running_peak_nav = 1.0
                    last_eq = base_shares
                    for r in valid_rows:
                        eq_i = float(r["real_equity"])
                        nav_i = eq_i / base_shares
                        if nav_i > running_peak_nav:
                            running_peak_nav = nav_i
                        dd_pct_i = max(0.0, (running_peak_nav - nav_i) / running_peak_nav * 100.0)
                        peak_eq_i = running_peak_nav * base_shares
                        conn.execute(
                            """
                            UPDATE equity_snapshots
                            SET nav = ?, peak_nav = ?, shares = ?, net_principal = ?, peak_equity = ?, dd_pct = ?
                            WHERE id = ?
                            """,
                            (nav_i, running_peak_nav, base_shares, base_shares, peak_eq_i, dd_pct_i, int(r["id"])),
                        )
                        last_eq = eq_i
                    nav_update = (base_shares, running_peak_nav, last_eq, init_ms_parsed)
        if nav_update is not None:
            base_shares, running_peak_nav, last_eq, init_ms_parsed = nav_update
            existing_init = self.get_state("nav_init_ms", "")
            self.save_nav_state_atomic(
                shares=base_shares,
                peak_nav=running_peak_nav,
                net_principal=base_shares,
                last_equity=last_eq,
                peak_equity=running_peak_nav * base_shares,
                nav_init_ms=init_ms_parsed if (not existing_init and init_ms_parsed is not None) else None,
                mark_initialized=True,
            )
        self.set_state("nav_backfilled_v2", "1")

    # --- bot_state ---
    def get_state(self, key: str, default: str = "") -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM bot_state WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def set_state(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO bot_state(key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key, value, _utc_now()),
            )

    def crypto_intents(self) -> Dict[str, Dict[str, Any]]:
        """以 clientOrderId 索引，重启后仍能逐笔查证。"""
        with self._connect() as conn:
            rows = conn.execute("SELECT value FROM bot_state WHERE key GLOB 'crypto_intent:*'").fetchall()
        intents = [json.loads(row["value"]) for row in rows]
        return {item["clientOrderId"]: item for item in intents}

    def begin_crypto_intent(self, intent: Dict[str, Any]) -> None:
        """发单前占用标的，增险还需在同一事务内复核暂停与降级锁。"""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            pending = conn.execute("SELECT value FROM bot_state WHERE key GLOB 'crypto_intent:*'").fetchall()
            if any(json.loads(row["value"])["symbol"] == intent["symbol"] for row in pending):
                raise RuntimeError("该合约尚有待查订单")
            if not intent["reduceOnly"]:
                locked = conn.execute(
                    "SELECT 1 FROM bot_state WHERE key IN ('paused','breaker_latched',"
                    "'flow_sync_degraded','nav_snapshot_degraded','crypto_protection_blocked') AND value != '0'"
                ).fetchone()
                if pending or locked:
                    raise RuntimeError("交易暂停、流水降级或仍有待查订单")
            conn.execute("INSERT INTO bot_state(key,value,updated_at) VALUES (?,?,?)",
                         ("crypto_intent:" + intent["clientOrderId"], json.dumps(intent, allow_nan=False), _utc_now()))

    def finish_crypto_intent(self, cid: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM bot_state WHERE key=?", ("crypto_intent:" + cid,))

    def is_paused(self) -> bool:
        return self.get_state("paused", "0") == "1"

    def set_states_atomic(self, kv: Dict[str, str]) -> None:
        """B03/B23: 在单事务 BEGIN IMMEDIATE 内原子写入多条 bot_state 键值，杜绝清意图与写冷却/版本号之间崩溃撕裂。"""
        if not kv:
            return
        now_iso = _utc_now()
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None)
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("BEGIN IMMEDIATE;")
                for k, v in kv.items():
                    conn.execute(
                        """
                        INSERT INTO bot_state(key, value, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                        """,
                        (str(k), str(v), now_iso),
                    )
                conn.execute("COMMIT;")
            except Exception:
                try:
                    conn.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

    def set_paused(self, paused: bool) -> None:
        self.set_state("paused", "1" if paused else "0")

    def get_peak_equity(self, fallback: float) -> float:
        raw = self.get_state("peak_equity", "")
        if not raw:
            self.set_state("peak_equity", f"{fallback:.6f}")
            return fallback
        return max(float(raw), fallback)

    def update_peak_equity(self, equity: float) -> float:
        cur = self.get_peak_equity(equity)
        if equity > cur:
            self.set_state("peak_equity", f"{equity:.6f}")
            return equity
        return cur

    # --- 基金份额净值（NAV）与出入金/资金费账本 ---
    def ensure_nav_initialized(self, current_equity: float, now_ms: Optional[int] = None) -> Dict[str, float]:
        """首次建账或存量升级时初始化基金份额与单位净值，兼容既有 peak_equity 并记录建账纪元 nav_init_ms。"""
        with self._lock:
            if self.get_state("nav_initialized", "") == "1":
                return self.get_nav_state()
            if current_equity <= 0:
                return {
                    "shares": 0.0,
                    "peak_nav": 1.0,
                    "net_principal": 0.0,
                    "last_equity": 0.0,
                    "last_sync_ms": float(now_ms or 0),
                    "nav_init_ms": 0.0,
                }
            raw_legacy_peak = self.get_state("peak_equity", "")
            legacy_peak = float(raw_legacy_peak) if raw_legacy_peak else current_equity
            base_shares = max(legacy_peak, current_equity)
            with self._connect() as conn:
                first_snap = conn.execute(
                    "SELECT real_equity FROM equity_snapshots WHERE real_equity > 0 ORDER BY id ASC LIMIT 1"
                ).fetchone()
                if first_snap and float(first_snap["real_equity"]) > 0:
                    base_shares = float(first_snap["real_equity"])
            sync_ms = int(now_ms) if now_ms is not None else int(datetime.now(tz=timezone.utc).timestamp() * 1000)
            self.save_nav_state_atomic(
                shares=base_shares,
                peak_nav=1.0,
                net_principal=base_shares,
                last_equity=current_equity,
                last_sync_ms=sync_ms,
                peak_equity=base_shares,
                nav_init_ms=sync_ms,
                mark_initialized=True,
            )
            return self.get_nav_state()

    def get_nav_state(self) -> Dict[str, float]:
        with self._lock:
            return {
                "shares": float(self.get_state("nav_shares", "0.0") or 0.0),
                "peak_nav": float(self.get_state("nav_peak", "1.0") or 1.0),
                "net_principal": float(self.get_state("nav_net_principal", "0.0") or 0.0),
                "last_equity": float(self.get_state("nav_last_equity", "0.0") or 0.0),
                "last_sync_ms": float(self.get_state("nav_last_sync_ms", "0") or 0),
                "nav_init_ms": float(self.get_state("nav_init_ms", "0") or 0),
            }

    def save_nav_state(
        self,
        shares: float,
        peak_nav: float,
        net_principal: float,
        last_equity: float,
        last_sync_ms: Optional[int] = None,
        peak_equity: Optional[float] = None,
    ) -> None:
        self.save_nav_state_atomic(
            shares=shares,
            peak_nav=peak_nav,
            net_principal=net_principal,
            last_equity=last_equity,
            last_sync_ms=last_sync_ms,
            peak_equity=peak_equity,
        )

    def save_nav_state_atomic(
        self,
        shares: float,
        peak_nav: float,
        net_principal: float,
        last_equity: float,
        last_sync_ms: Optional[int] = None,
        peak_equity: Optional[float] = None,
        flows_to_insert: Optional[List[Dict[str, Any]]] = None,
        nav_init_ms: Optional[int] = None,
        mark_initialized: bool = False,
        manual_bindings: Optional[List[tuple[int, str]]] = None,
        extra_state: Optional[Dict[str, str]] = None,
        archive_prior_yield: bool = False,
    ) -> List[Dict[str, Any]]:
        """在单个 BEGIN IMMEDIATE 原子事务内一次性写入出入金流水、手工绑定与 NAV 状态，消除并发撕裂。"""
        # B14/B15: 事务入口底线校验，严禁 NaN/Inf 或非法份额/峰值写入账本
        for _fname, _fval in (
            ("shares", shares),
            ("peak_nav", peak_nav),
            ("net_principal", net_principal),
            ("last_equity", last_equity),
        ):
            if isinstance(_fval, bool) or not math.isfinite(float(_fval)):
                raise ValueError(f"save_nav_state_atomic 拒绝非有限数值 {_fname}={_fval!r}")
        if float(shares) < 0.0:
            raise ValueError(f"save_nav_state_atomic 拒绝负份额 shares={shares!r}")
        if float(peak_nav) <= 0.0:
            raise ValueError(f"save_nav_state_atomic 拒绝非法峰值 peak_nav={peak_nav!r}")
        if peak_equity is not None and (isinstance(peak_equity, bool) or not math.isfinite(float(peak_equity))):
            raise ValueError(f"save_nav_state_atomic 拒绝非有限 peak_equity={peak_equity!r}")
        for _fl in flows_to_insert or []:
            if not isinstance(_fl, dict):
                raise ValueError(f"save_nav_state_atomic 拒绝非字典流水记录: {_fl!r}")
            for _fk in ("amount_usdt", "nav_before", "shares_delta", "equity_after"):
                _fv = _fl.get(_fk)
                if isinstance(_fv, bool) or _fv is None or not math.isfinite(float(_fv)):
                    raise ValueError(f"save_nav_state_atomic 拒绝流水非有限字段 {_fk}={_fv!r}")
        now_iso = _utc_now()
        inserted_flows: List[Dict[str, Any]] = []
        kv_pairs = [
            ("nav_shares", f"{shares:.8f}"),
            ("nav_peak", f"{peak_nav:.8f}"),
            ("nav_net_principal", f"{net_principal:.6f}"),
            ("nav_last_equity", f"{last_equity:.6f}"),
        ]
        if last_sync_ms is not None:
            kv_pairs.append(("nav_last_sync_ms", str(int(last_sync_ms))))
        if peak_equity is not None:
            kv_pairs.append(("peak_equity", f"{peak_equity:.6f}"))
        if nav_init_ms is not None:
            kv_pairs.append(("nav_init_ms", str(int(nav_init_ms))))
        if mark_initialized:
            kv_pairs.append(("nav_initialized", "1"))
        if extra_state:
            for ek, ev in extra_state.items():
                kv_pairs.append((str(ek), str(ev)))

        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("BEGIN IMMEDIATE;")
                for fl in flows_to_insert or []:
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO capital_flows(
                            ts, flow_date, direction, amount_usdt, asset, source, external_id,
                            nav_before, shares_delta, equity_after, note, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            fl["ts_str"], fl["flow_date"], fl["direction"], float(fl["amount_usdt"]),
                            fl["asset"], fl["source"], fl["external_id"],
                            float(fl["nav_before"]), float(fl["shares_delta"]), float(fl["equity_after"]),
                            fl.get("note", ""), now_iso,
                        ),
                    )
                    if cur.rowcount > 0:
                        inserted_flows.append(fl)
                for row_id, official_ext_id in manual_bindings or []:
                    conn.execute(
                        """
                        UPDATE capital_flows
                        SET matched_external_id = ?
                        WHERE id = ? AND COALESCE(matched_external_id, '') = ''
                        """,
                        (official_ext_id, int(row_id)),
                    )
                for k, v in kv_pairs:
                    conn.execute(
                        """
                        INSERT INTO bot_state(key, value, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                        """,
                        (k, v, now_iso),
                    )
                if archive_prior_yield:
                    conn.execute(
                        """
                        UPDATE passive_yield
                        SET note = 'ARCHIVED_PREV_EPOCH'
                        WHERE COALESCE(note, '') NOT IN ('BASELINE_PRE_INIT', 'ARCHIVED_PREV_EPOCH')
                        """
                    )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise
            finally:
                conn.close()
        return inserted_flows

    def backup_to(self, target_path: Path) -> Path:
        """使用 SQLite 原生在线备份 API 将当前数据库完整备份到 target_path（失败直接抛错）。"""
        target = Path(target_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(str(self.db_path), timeout=15.0)
        dst = sqlite3.connect(str(target), timeout=15.0)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return target

    def check_or_bind_runtime_identity(self, mode: str, venue: str, allow_reset: bool = False) -> Dict[str, str]:
        """账本分组隔离守卫：semi_auto↔live 共享 real 账本无缝灰度，paper↔real 或切换 venue 严格拦截。"""
        mode_n = str(mode).strip().lower()
        venue_n = str(venue).strip().lower()
        new_group = "paper" if mode_n == "paper" else "real"
        with self._lock:
            cur_mode = self.get_state("runtime_mode", "").strip().lower()
            cur_venue = self.get_state("runtime_venue", "").strip().lower()
            cur_group = self.get_state("runtime_ledger_group", "").strip().lower()
            effective_cur_group = cur_group or (("paper" if cur_mode == "paper" else "real") if cur_mode else "")
            if effective_cur_group and (effective_cur_group != new_group or (cur_venue and cur_venue != venue_n)):
                if not allow_reset:
                    raise RuntimeError(
                        f"模式隔离拦截：当前数据库已绑定 ledger_group={effective_cur_group}(mode={cur_mode})/venue={cur_venue}，"
                        f"拒绝直接以 mode={mode_n}/venue={venue_n} 启动！请更换独立数据库文件，或显式传入 --reset-ledger 重置账本。"
                    )
                if effective_cur_group == "real":
                    open_pos = self.get_open_positions()
                    if open_pos:
                        syms = ",".join(sorted(open_pos.keys()))
                        raise RuntimeError(
                            f"安全拦截：检测到存在未平仓持仓 ({syms})，拒绝执行 --reset-ledger 清空账本！请先全部平仓后再重置。"
                        )
                if self.db_path.exists():
                    bak = self.db_path.with_suffix(f".bak_{datetime.now(tz=timezone.utc).strftime('%Y%m%d_%H%M%S')}.db")
                    self.backup_to(bak)
                with self._connect() as conn:
                    for tbl in ("positions", "pending_signals", "equity_snapshots", "capital_flows", "funding_income", "passive_yield", "trade_history", "execution_fills"):
                        conn.execute(f"DELETE FROM {tbl}")
                    conn.execute(
                        """
                        DELETE FROM bot_state
                        WHERE key NOT IN (
                            'runtime_mode', 'runtime_venue', 'runtime_ledger_group',
                            'last_tg_offset', 'tg_offset_initialized', 'exec_fills_v2_migrated'
                        )
                        """
                    )
            self.set_state("runtime_mode", mode_n)
            self.set_state("runtime_venue", venue_n)
            self.set_state("runtime_ledger_group", new_group)
            return {"mode": mode_n, "venue": venue_n, "ledger_group": new_group}

    def find_unbound_similar_manual_flow(
        self,
        direction: str,
        amount_usdt: float,
        ts_ms: int,
        window_sec: int = 48 * 3600,
        tol_pct: float = 0.01,
        exclude_ids: Optional[set[int]] = None,
    ) -> Optional[int]:
        """查找 ±window_sec 内尚未绑定官方流水的同方向、金额相近 MANUAL 记录 ID（用于一对一绑定）。"""
        excluded = exclude_ids or set()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, ts, amount_usdt FROM capital_flows
                WHERE source = 'MANUAL' AND direction = ? AND COALESCE(matched_external_id, '') = ''
                ORDER BY id ASC LIMIT 200
                """,
                (direction,),
            ).fetchall()
        for r in rows:
            rid = int(r["id"])
            if rid in excluded:
                continue
            try:
                r_amt = float(r["amount_usdt"])
                r_dt = datetime.strptime(str(r["ts"]), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                r_ms = int(r_dt.timestamp() * 1000)
                if abs(r_ms - ts_ms) <= window_sec * 1000:
                    denom = max(abs(amount_usdt), abs(r_amt), 1.0)
                    if abs(abs(r_amt) - abs(amount_usdt)) / denom <= tol_pct:
                        return rid
            except Exception:
                continue
        return None

    def has_similar_manual_flow(
        self,
        direction: str,
        amount_usdt: float,
        ts_ms: int,
        window_sec: int = 48 * 3600,
        tol_pct: float = 0.01,
    ) -> bool:
        """检查 ±window_sec 内是否存在未绑定的同方向、金额相近 MANUAL 流水。"""
        return (
            self.find_unbound_similar_manual_flow(
                direction=direction,
                amount_usdt=amount_usdt,
                ts_ms=ts_ms,
                window_sec=window_sec,
                tol_pct=tol_pct,
            )
            is not None
        )

    def find_similar_official_flow(
        self,
        direction: str,
        amount_usdt: float,
        ts_ms: int,
        window_sec: int = 48 * 3600,
        tol_pct: float = 0.01,
    ) -> Optional[Dict[str, Any]]:
        """检查 ±window_sec 内是否已存在同方向、金额相近的官方流水（防止手工重复登记）。"""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, ts, flow_date, amount_usdt, source, external_id, note FROM capital_flows
                WHERE source != 'MANUAL'
                  AND direction = ?
                  AND COALESCE(note, '') != 'BASELINE_PRE_INIT'
                  AND external_id NOT IN (
                      SELECT matched_external_id FROM capital_flows
                      WHERE COALESCE(matched_external_id, '') != ''
                  )
                ORDER BY id DESC LIMIT 200
                """,
                (direction,),
            ).fetchall()
        for r in rows:
            try:
                r_amt = float(r["amount_usdt"])
                r_dt = datetime.strptime(str(r["ts"]), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                r_ms = int(r_dt.timestamp() * 1000)
                if abs(r_ms - ts_ms) <= window_sec * 1000:
                    denom = max(abs(amount_usdt), abs(r_amt), 1.0)
                    if abs(abs(r_amt) - abs(amount_usdt)) / denom <= tol_pct:
                        return dict(r)
            except Exception:
                continue
        return None

    def has_capital_flow(self, external_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM capital_flows WHERE external_id = ? OR matched_external_id = ? LIMIT 1",
                (external_id, external_id),
            ).fetchone()
            return row is not None

    def record_capital_flow(
        self,
        ts_str: str,
        flow_date: str,
        direction: str,
        amount_usdt: float,
        asset: str,
        source: str,
        external_id: str,
        nav_before: float,
        shares_delta: float,
        equity_after: float,
        note: str = "",
    ) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO capital_flows(
                    ts, flow_date, direction, amount_usdt, asset, source, external_id,
                    nav_before, shares_delta, equity_after, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts_str, flow_date, direction, float(amount_usdt), asset, source, external_id,
                    float(nav_before), float(shares_delta), float(equity_after), note, _utc_now(),
                ),
            )
            return cur.rowcount > 0

    def get_recent_capital_flows(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM capital_flows ORDER BY id DESC LIMIT ?", (max(1, int(limit)),)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_capital_flows_by_month(self, year_month: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM capital_flows WHERE flow_date LIKE ? ORDER BY id ASC", (f"{year_month}%",)
            ).fetchall()
            return [dict(r) for r in rows]

    def record_funding_income(
        self,
        ts_str: str,
        income_date: str,
        symbol: str,
        asset: str,
        amount_usdt: float,
        external_id: str,
    ) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO funding_income(
                    ts, income_date, symbol, asset, amount_usdt, external_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (ts_str, income_date, symbol, asset, float(amount_usdt), external_id, _utc_now()),
            )
            return cur.rowcount > 0

    def get_funding_income_by_month(self, year_month: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM funding_income WHERE income_date LIKE ? ORDER BY id ASC", (f"{year_month}%",)
            ).fetchall()
            return [dict(r) for r in rows]

    def record_passive_yield(
        self,
        ts_str: str,
        yield_date: str,
        asset: str,
        amount_usdt: float,
        source: str,
        external_id: str,
        note: str = "",
    ) -> bool:
        """幂等记录闲置资金生息收益（Simple Earn / BFUSD / 手动 LDUSDT 补登），与交易盈亏独立分账。"""
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO passive_yield(
                    ts, yield_date, asset, amount_usdt, source, external_id, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts_str, yield_date, str(asset or "USDT").upper(), float(amount_usdt), str(source or "MANUAL").upper(), external_id, note, _utc_now()),
            )
            return cur.rowcount > 0

    def get_passive_yield_by_month(self, year_month: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM passive_yield WHERE yield_date LIKE ? AND COALESCE(matched_external_id, '') = '' AND COALESCE(note, '') NOT IN ('BASELINE_PRE_INIT', 'ARCHIVED_PREV_EPOCH', 'RECONCILED_BY_OFFICIAL') ORDER BY id ASC",
                (f"{year_month}%",),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_recent_passive_yields(self, limit: int = 10) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM passive_yield WHERE COALESCE(matched_external_id, '') = '' AND COALESCE(note, '') NOT IN ('BASELINE_PRE_INIT', 'ARCHIVED_PREV_EPOCH', 'RECONCILED_BY_OFFICIAL') ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_total_passive_yield(self, up_to_month: Optional[str] = None) -> float:
        with self._connect() as conn:
            if up_to_month:
                row = conn.execute(
                    "SELECT COALESCE(SUM(amount_usdt), 0.0) AS s FROM passive_yield WHERE COALESCE(matched_external_id, '') = '' AND COALESCE(note, '') NOT IN ('BASELINE_PRE_INIT', 'ARCHIVED_PREV_EPOCH', 'RECONCILED_BY_OFFICIAL') AND substr(yield_date, 1, 7) <= ?",
                    (up_to_month,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COALESCE(SUM(amount_usdt), 0.0) AS s FROM passive_yield WHERE COALESCE(matched_external_id, '') = '' AND COALESCE(note, '') NOT IN ('BASELINE_PRE_INIT', 'ARCHIVED_PREV_EPOCH', 'RECONCILED_BY_OFFICIAL')"
                ).fetchone()
            return float(row["s"] if row else 0.0)

    def delete_last_manual_passive_yield(self) -> Optional[Dict[str, Any]]:
        """撤销最近一条未核销的手动登记生息记录（用于 /yield_undo 纠偏，不动自动同步流水）。"""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM passive_yield
                WHERE source IN ('MANUAL', 'LDUSDT_MANUAL')
                  AND COALESCE(matched_external_id, '') = ''
                  AND COALESCE(note, '') NOT IN ('BASELINE_PRE_INIT', 'ARCHIVED_PREV_EPOCH', 'RECONCILED_BY_OFFICIAL')
                ORDER BY id DESC LIMIT 1
                """
            ).fetchone()
            if row is None:
                return None
            rec = dict(row)
            conn.execute("DELETE FROM passive_yield WHERE id = ?", (int(rec["id"]),))
            return rec

    @staticmethod
    def _select_manual_yield_match(
        rows: List[Any],
        dt_ref: datetime,
        amt: float,
    ) -> Optional[Dict[str, Any]]:
        """严格筛选待绑定的手工生息记录：紧容差、同日优先、多候选歧义拒绝误绑定（修复 B22）。"""
        tol = min(0.01, max(0.0005, abs(amt) * 0.005))
        tier_same_day: List[Dict[str, Any]] = []
        tier_adj_day: List[Dict[str, Any]] = []
        for r in rows:
            try:
                dt_r = datetime.strptime(str(r["yield_date"])[:10], "%Y-%m-%d")
            except Exception:
                continue
            day_diff = abs((dt_ref - dt_r).days)
            if day_diff > 1:
                continue
            if abs(float(r["amount_usdt"]) - amt) <= tol:
                if day_diff == 0:
                    tier_same_day.append(dict(r))
                else:
                    tier_adj_day.append(dict(r))
        if len(tier_same_day) == 1:
            return tier_same_day[0]
        if len(tier_same_day) > 1:
            return None
        if len(tier_adj_day) == 1:
            return tier_adj_day[0]
        return None

    def record_official_passive_yield_atomic(
        self,
        ts_str: str,
        yield_date: str,
        asset: str,
        amount_usdt: float,
        source: str,
        external_id: str,
        note: str = "",
    ) -> Tuple[bool, Optional[Dict[str, Any]]]:
        """单事务原子写入官方派息并一对一绑定唯一匹配的手工补登（保留原金额不置零、中断重跑可补绑，修复 B22）。"""
        a = str(asset or "USDT").upper()
        src = str(source or "SIMPLE_EARN").upper()
        amt = float(amount_usdt)
        now_iso = _utc_now()
        can_reconcile = note not in ("BASELINE_PRE_INIT", "ARCHIVED_PREV_EPOCH")
        dt_ref: Optional[datetime] = None
        if can_reconcile:
            try:
                dt_ref = datetime.strptime(str(yield_date)[:10], "%Y-%m-%d")
            except Exception:
                dt_ref = None

        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO passive_yield(
                        ts, yield_date, asset, amount_usdt, source, external_id, note, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (ts_str, yield_date, a, amt, src, external_id, note, now_iso),
                )
                inserted = cur.rowcount > 0
                bound_row: Optional[Dict[str, Any]] = None
                if can_reconcile and dt_ref is not None and external_id:
                    already_bound = conn.execute(
                        "SELECT id FROM passive_yield WHERE matched_external_id = ? LIMIT 1",
                        (external_id,),
                    ).fetchone()
                    if already_bound is None:
                        manual_rows = conn.execute(
                            """
                            SELECT * FROM passive_yield
                            WHERE source IN ('MANUAL', 'LDUSDT_MANUAL')
                              AND asset = ?
                              AND COALESCE(matched_external_id, '') = ''
                              AND COALESCE(note, '') NOT IN ('BASELINE_PRE_INIT', 'ARCHIVED_PREV_EPOCH', 'RECONCILED_BY_OFFICIAL')
                            ORDER BY id ASC
                            """,
                            (a,),
                        ).fetchall()
                        cand = self._select_manual_yield_match(manual_rows, dt_ref, amt)
                        if cand is not None:
                            conn.execute(
                                "UPDATE passive_yield SET matched_external_id = ? WHERE id = ? AND COALESCE(matched_external_id, '') = ''",
                                (external_id, int(cand["id"])),
                            )
                            bound_row = cand
                conn.execute("COMMIT;")
                return inserted, bound_row
            except Exception:
                try:
                    conn.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

    def reconcile_manual_passive_yield(
        self,
        asset: str,
        yield_date: str,
        amount_usdt: float,
        official_external_id: str = "OFFICIAL_RECONCILED",
    ) -> Optional[Dict[str, Any]]:
        """当官方自动派息到达时，严格一对一绑定同资产/精确日期与金额的手工补登记录（保留原金额，防误销）。"""
        a = str(asset or "USDT").upper()
        amt = float(amount_usdt)
        try:
            dt_ref = datetime.strptime(str(yield_date)[:10], "%Y-%m-%d")
        except Exception:
            return None
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM passive_yield
                WHERE source IN ('MANUAL', 'LDUSDT_MANUAL')
                  AND asset = ?
                  AND COALESCE(matched_external_id, '') = ''
                  AND COALESCE(note, '') NOT IN ('BASELINE_PRE_INIT', 'ARCHIVED_PREV_EPOCH', 'RECONCILED_BY_OFFICIAL')
                ORDER BY id ASC
                """,
                (a,),
            ).fetchall()
            cand = self._select_manual_yield_match(rows, dt_ref, amt)
            if cand is not None:
                conn.execute(
                    "UPDATE passive_yield SET matched_external_id = ? WHERE id = ? AND COALESCE(matched_external_id, '') = ''",
                    (str(official_external_id or "OFFICIAL_RECONCILED"), int(cand["id"])),
                )
                return cand
        return None

    # --- positions ---
    def get_open_positions(self) -> Dict[str, PositionRecord]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM positions WHERE status = 'OPEN'").fetchall()
        return {r["symbol"]: self._position_from_row(r) for r in rows}

    @staticmethod
    def _position_from_row(r: sqlite3.Row) -> PositionRecord:
        return PositionRecord(
            symbol=r["symbol"],
            cn_name=r["cn_name"],
            engine=r["engine"],
            qty=float(r["qty"]),
            entry_price=float(r["entry_price"]),
            initial_sl=float(r["initial_sl"]),
            cur_sl=float(r["cur_sl"]),
            tp_price=float(r["tp_price"]) if r["tp_price"] is not None else None,
            peak_fav=float(r["peak_fav"]),
            entry_atr=_sanitize_positive_float(r["entry_atr"]),
            trail_date=r["trail_date"],
            sl_order_id=r["sl_order_id"],
            tp_order_id=r["tp_order_id"],
            entry_date=r["entry_date"],
            hold_days=int(r["hold_days"]),
            pending_exit=bool(r["pending_exit"]),
            pending_exit_reason=r["pending_exit_reason"],
            status=r["status"],
            direction=int(r["direction"]) if "direction" in r.keys() else 1,
            created_at=str(r["created_at"]) if ("created_at" in r.keys() and r["created_at"]) else "",
        )

    def upsert_position(self, pos: PositionRecord, allow_reopen: bool = False) -> bool:
        """写入或更新持仓；默认严格单调（禁止旧对象覆写复活已 CLOSED 仓位），仅新开仓/孤儿接管可传 allow_reopen=True。"""
        with self._connect() as conn:
            return self._write_position(conn, pos, allow_reopen)

    @staticmethod
    def _write_position(conn: sqlite3.Connection, pos: PositionRecord, allow_reopen: bool) -> bool:
        now = _utc_now()
        where_clause = "" if allow_reopen else " WHERE positions.status = 'OPEN'"
        cur = conn.execute(
            f"""
            INSERT INTO positions(
                symbol, cn_name, engine, qty, entry_price, initial_sl, cur_sl, tp_price,
                peak_fav, sl_order_id, tp_order_id, entry_date, hold_days,
                pending_exit, pending_exit_reason, status, direction, created_at, updated_at, entry_atr, trail_date
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                cn_name=excluded.cn_name, engine=excluded.engine, qty=excluded.qty,
                entry_price=excluded.entry_price, initial_sl=excluded.initial_sl,
                cur_sl=excluded.cur_sl, tp_price=excluded.tp_price, peak_fav=excluded.peak_fav,
                sl_order_id=excluded.sl_order_id, tp_order_id=excluded.tp_order_id,
                entry_date=excluded.entry_date, hold_days=excluded.hold_days,
                pending_exit=excluded.pending_exit, pending_exit_reason=excluded.pending_exit_reason,
                entry_atr=excluded.entry_atr,
                trail_date=CASE WHEN positions.status='OPEN' AND positions.entry_date=excluded.entry_date
                    THEN MAX(positions.trail_date, excluded.trail_date) ELSE excluded.trail_date END,
                status=excluded.status, direction=excluded.direction, updated_at=excluded.updated_at{where_clause}
            """,
            (
                pos.symbol, pos.cn_name, pos.engine, pos.qty, pos.entry_price,
                pos.initial_sl, pos.cur_sl, pos.tp_price, pos.peak_fav,
                pos.sl_order_id, pos.tp_order_id, pos.entry_date, pos.hold_days,
                1 if pos.pending_exit else 0, pos.pending_exit_reason,
                pos.status, 1 if getattr(pos, "direction", 1) >= 0 else -1, now, now,
                _sanitize_positive_float(pos.entry_atr), pos.trail_date,
            ),
        )
        return cur.rowcount > 0

    def open_new_position(self, pos: PositionRecord) -> bool:
        """新开仓或孤儿仓接管专用写入（允许覆写历史 CLOSED 行并置为 OPEN）。"""
        return self.upsert_position(pos, allow_reopen=True)

    def update_open_position(self, pos: PositionRecord) -> bool:
        """仅更新仍处于 OPEN 状态的在途持仓，从 SQL 层杜绝已平仓位被旧对象覆写复活。"""
        now = _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE positions SET
                    cn_name=?, engine=?, qty=?, entry_price=?, initial_sl=?, cur_sl=?, tp_price=?,
                    peak_fav=?, sl_order_id=?, tp_order_id=?, entry_date=?, hold_days=?,
                    pending_exit=?, pending_exit_reason=?, direction=?, entry_atr=?, trail_date=MAX(trail_date, ?), updated_at=?
                WHERE symbol=? AND status='OPEN'
                """,
                (
                    pos.cn_name, pos.engine, pos.qty, pos.entry_price,
                    pos.initial_sl, pos.cur_sl, pos.tp_price, pos.peak_fav,
                    pos.sl_order_id, pos.tp_order_id, pos.entry_date, pos.hold_days,
                    1 if pos.pending_exit else 0, pos.pending_exit_reason,
                    1 if getattr(pos, "direction", 1) >= 0 else -1,
                    _sanitize_positive_float(pos.entry_atr), pos.trail_date, now, pos.symbol,
                ),
            )
            return cur.rowcount > 0

    @staticmethod
    def _orders_in_tx(conn: sqlite3.Connection, key: str) -> Dict[str, Dict]:
        row = conn.execute("SELECT value FROM bot_state WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"] or "{}") if row else {}

    @staticmethod
    def _save_orders_in_tx(conn: sqlite3.Connection, key: str, orders: Dict[str, Dict]) -> None:
        conn.execute(
            "INSERT INTO bot_state(key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, json.dumps(orders, ensure_ascii=False) if orders else "", _utc_now()),
        )

    def replace_pending_buy_order(self, old_key: str, rec: Dict[str, Any]) -> None:
        """下一档发送前，原子地用包含前档成交的委托替换原挂单。"""
        key = rec["client_order_id"]
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            orders = self._orders_in_tx(conn, "pending_buy_orders_json")
            old = orders.get(old_key)
            if not old or key in orders or old["symbol"] != rec["symbol"] or old["exec_date"] != rec["exec_date"]:
                raise ValueError("分档买单替换时原订单缺失或批次不匹配")
            del orders[old_key]
            orders[key] = {**rec, "created_ms": int(datetime.now(timezone.utc).timestamp() * 1000)}
            if old.get("late_closed_qty"):
                orders[key]["late_closed_qty"] = old["late_closed_qty"]
            self._save_orders_in_tx(conn, "pending_buy_orders_json", orders)

    def patch_pending_buy(
        self, key: str, changes: Optional[Dict], *, expected: Optional[Dict] = None, create: bool = False,
    ) -> bool:
        """锁内只改目标买单，过期查单结果不得恢复已核销的记录或覆盖保护状态。"""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            orders = self._orders_in_tx(conn, "pending_buy_orders_json")
            old = orders.get(key)
            if (old is None and not create) or (expected is not None and old != expected):
                return False
            if changes is None:
                del orders[key]
            else:
                item = {**(old or {}), **changes}
                item.setdefault("recorded_filled_qty", 0.0)
                item.setdefault("created_ms", int(datetime.now(timezone.utc).timestamp() * 1000))
                orders[key] = item
            self._save_orders_in_tx(conn, "pending_buy_orders_json", orders)
            return True

    def _merge_buy_in_tx(self, conn: sqlite3.Connection, pos: PositionRecord) -> None:
        row = conn.execute("SELECT * FROM positions WHERE symbol=? AND status='OPEN'", (pos.symbol,)).fetchone()
        if row and row["qty"] > 0:
            current = self._position_from_row(row)
            total = current.qty + pos.qty
            current.entry_price = (current.qty * current.entry_price + pos.qty * pos.entry_price) / total
            current.qty = total
            current.peak_fav = max(current.peak_fav, pos.entry_price)
            if current.engine == pos.engine == "A":
                current.entry_atr = current.entry_atr or _sanitize_positive_float(pos.entry_atr)
                if current.entry_date == pos.entry_date:
                    current.cur_sl = max(current.cur_sl, pos.cur_sl)
                    current.peak_fav = max(current.peak_fav, pos.peak_fav)
                    current.trail_date = max(current.trail_date, pos.trail_date)
            pos = current
        self._write_position(conn, pos, allow_reopen=True)

    def _credit_flatten_in_tx(self, conn: sqlite3.Connection, symbol: str, sold: float) -> None:
        """人工全平超出本地仓位的成交按时间抵扣同标的未决买单。"""
        orders = self._orders_in_tx(conn, "pending_buy_orders_json")
        pending = sorted(
            (rec for rec in orders.values() if isinstance(rec, dict) and rec.get("symbol") == symbol),
            key=lambda rec: rec.get("created_ms", 0),
        )
        for rec in pending:
            credited = float(rec.get("late_closed_qty") or 0.0)
            capacity = float(rec.get("prior_filled_qty") or 0.0) + max(
                float(rec.get("qty") or 0.0), float(rec.get("leg_qty") or 0.0),
            )
            take = sold if rec is pending[-1] else min(sold, max(0.0, capacity - credited))
            rec["late_closed_qty"] = credited + take
            sold -= take
            if sold <= 1e-8:
                break
        if pending:
            self._save_orders_in_tx(conn, "pending_buy_orders_json", orders)

    def apply_manual_flatten_atomic(
        self, symbol: str, filled_q: float, price: float, expected_price: float, trade_date: str,
        reason: str, order_id: str, estimate_fee: Callable[[float], float], *,
        terminal_sell: Optional[Dict] = None, sell_progress: Optional[float] = None,
        min_qty: float = 0.0, min_notional: float = 0.0,
        protect_remainder: bool = False,
    ) -> Tuple[bool, float, float]:
        """人工全平按写锁内实仓结算。历史仅计本地仓，卖出流水按完整成交量登记。"""
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            sells = self._orders_in_tx(conn, "pending_sell_orders_json")
            if terminal_sell is not None:
                if sells.get(symbol) != terminal_sell:
                    raise ValueError("未决全平卖单已变化")
                del sells[symbol]
            elif sell_progress is not None:
                sells[symbol]["recorded_filled_qty"] = sell_progress

            row = conn.execute("SELECT * FROM positions WHERE symbol=? AND status='OPEN'", (symbol,)).fetchone()
            pos = self._position_from_row(row) if row else None
            pos_covered = min(filled_q, pos.qty) if pos else 0.0
            unrecorded_sold = max(0.0, filled_q - pos_covered)
            phase = "final" if terminal_sell is not None else "first"
            idem = f"US_FLATTEN:{symbol}:{order_id}:{phase}" if order_id else None
            closed, net_r, net_pct = True, 0.0, 0.0
            if pos and pos_covered > 0:
                protect = protect_remainder or (terminal_sell or {}).get("protect_remainder")
                remaining = max(0.0, float(Decimal(str(pos.qty)) - Decimal(str(pos_covered))))
                closed = remaining <= 1e-8 or (not protect and sell_progress is None and (
                    remaining < min_qty or remaining * price < min_notional
                ))
                fee = estimate_fee(pos.entry_price * pos_covered) + estimate_fee(price * pos_covered)
                applied, net_r = self.apply_close_position_atomic(
                    pos, trade_date, price, pos_covered, fee, 0.0, reason, closed, remaining,
                    record_fill=False, idempotency_key=idem, _conn=conn,
                )
                if not applied:
                    raise RuntimeError("人工全平持仓扣减失败")
                if pos.entry_price > 0:
                    net_pct = (price - pos.entry_price) / pos.entry_price * 100.0
            self.record_execution_fill(
                trade_date, symbol, pos.engine if pos else "?", "CLOSE",
                expected_price if expected_price > 0 else price, price, filled_q,
                estimate_fee(price * filled_q), reason, idempotency_key=idem, category="MANUAL_EXIT",
                _conn=conn,
            )
            if unrecorded_sold > 1e-8:
                self._credit_flatten_in_tx(conn, symbol, unrecorded_sold)
            if terminal_sell is not None or sell_progress is not None:
                self._save_orders_in_tx(conn, "pending_sell_orders_json", sells)
            return closed, net_r, net_pct

    @staticmethod
    def _consume_late_closed(order: Dict[str, Any], qty: float) -> float:
        """仅消费当前入账部分，余量留给末档后续成交。"""
        credited = max(0.0, float(order.pop("late_closed_qty", 0.0) or 0.0))
        used = min(qty, credited)
        if credited - used > 1e-8:
            order["late_closed_qty"] = credited - used
        return qty - used

    def _record_reverse_sell_in_tx(
        self, conn: sqlite3.Connection, pos: PositionRecord, ref: str, rev: Optional[Dict[str, Any]],
    ) -> None:
        """首次入账和重启对账共用同一笔反手成交，失败时由买入事务整体回滚。"""
        if rev and rev.get("qty", 0) > 0:
            self.record_execution_fill(
                rev.get("trade_date", pos.entry_date), pos.symbol, rev.get("engine", pos.engine), "CLOSE",
                rev["expected_price"], rev["price"], rev["qty"], rev["fee"], rev["note"],
                idempotency_key=rev.get("idempotency_key") or f"US_LATE_CLOSE:{pos.symbol}:{pos.entry_date}:{ref}",
                category="MANUAL_EXIT", _conn=conn,
            )

    def apply_initial_buy_fill_atomic(
        self, pos: PositionRecord, pending_key: str, tier_filled: Optional[float], order_ref: str,
        expected_px: float, fee: float, note: str, remaining: float, sell_progress: Optional[float] = None,
        reverse_sell: Optional[Dict[str, Any]] = None,
    ) -> None:
        """首次买入、末档进度与流水同事务提交。未决买单失败后由终态对账接管。"""
        idem = f"US_INITIAL:{pos.symbol}:{pos.entry_date}:{pending_key or order_ref}"
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM execution_fills WHERE idempotency_key=?", (idem,)).fetchone():
                return
            qty, px = pos.qty, pos.entry_price
            if pending_key:
                orders = self._orders_in_tx(conn, "pending_buy_orders_json")
                if pending_key not in orders:
                    return
                order = orders[pending_key]
                if order.get("symbol") != pos.symbol or order.get("exec_date") != pos.entry_date:
                    raise ValueError("首次买入挂单批次不匹配")
                saved_reverse = order.pop("pending_reverse_sell", None)
                # 首次入账会同步登记末档卖出进度，优先采用包含该进度的完整成交。
                reverse_sell = reverse_sell or saved_reverse
                # remaining 已扣除本次保护性卖出，写锁内再以最新抵扣后的净量封顶。
                remaining = min(remaining, self._consume_late_closed(order, qty))
                if tier_filled is None:
                    del orders[pending_key]
                else:
                    order["recorded_filled_qty"] = tier_filled
                    order.pop("prior_filled_qty", None)
                    order.pop("prior_fill_price", None)
                self._save_orders_in_tx(conn, "pending_buy_orders_json", orders)
            if remaining > 1e-8:
                self._merge_buy_in_tx(conn, replace(pos, qty=remaining))
            if sell_progress is not None:
                sells = self._orders_in_tx(conn, "pending_sell_orders_json")
                sells[pos.symbol]["recorded_filled_qty"] = sell_progress
                self._save_orders_in_tx(conn, "pending_sell_orders_json", sells)
            slip = calc_adverse_slippage_bps("OPEN", expected_px, px, direction=1)
            conn.execute(
                """INSERT INTO execution_fills(
                    ts, trade_date, symbol, engine, side, expected_price, filled_price,
                    slippage_bps, qty, notional_usdt, fee_usdt, note, idempotency_key, direction, category
                ) VALUES (?, ?, ?, ?, 'OPEN', ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                (_utc_now(), pos.entry_date, pos.symbol, pos.engine, expected_px, px,
                 slip, qty, px * qty, fee, note, idem, "CORE" if pos.engine == "CORE" else "ENTRY"),
            )
            self._record_reverse_sell_in_tx(conn, pos, pending_key or order_ref, reverse_sell)

    def apply_pending_buy_prior_fill_atomic(
        self, key: str, expected_order: Dict[str, Any], trade_date: str, fee_usdt: float, fallback_name: str,
    ) -> bool:
        """只核销已确认前档，末档保留原委托和累计进度。"""
        return self.apply_pending_buy_fill_atomic(
            key, expected_order, 0.0, 0.0, trade_date, fee_usdt, fallback_name, prior_only=True,
        )

    def apply_pending_buy_fill_atomic(
        self, key: str, expected_order: Dict[str, Any], cumulative_qty: float,
        fill_price: float, trade_date: str, fee_usdt: float, fallback_name: str, *,
        prior_only: bool = False, partial: bool = False,
    ) -> bool:
        """写锁内复核挂单快照，持仓、挂单进度和成交流水同生效。"""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            orders = self._orders_in_tx(conn, "pending_buy_orders_json")
            rec = orders.get(key)
            if rec is None or rec != expected_order:
                return False
            prior_qty = float(rec.get("prior_filled_qty") or 0.0)
            threshold = Decimal("1e-12")
            delta_d = Decimal(str(prior_qty))
            if prior_only:
                fill_price = _sanitize_positive_float(rec.get("prior_fill_price"))
            else:
                recorded = Decimal(str(rec.get("recorded_filled_qty") or 0.0))
                cumulative_d = Decimal(str(cumulative_qty))
                if not recorded.is_finite() or not cumulative_d.is_finite():
                    return False
                if partial and cumulative_d - recorded <= threshold:
                    return False
                delta_d = delta_d + cumulative_d - recorded
            if not delta_d.is_finite() or delta_d <= threshold or not _sanitize_positive_float(fill_price):
                return False
            qty = float(delta_d)
            if not math.isfinite(float(rec.get("late_closed_qty") or 0.0)):
                return False
            net_qty = self._consume_late_closed(rec, qty)
            rev = rec.pop("pending_reverse_sell", None)

            sym = rec["symbol"].strip().upper()
            eng = str(rec.get("engine") or "A")
            oid = str(rec.get("order_id") or key).strip()
            idem = f"US_BUY_PRIOR:{sym}:{key}" if prior_only else f"US_BUY:{sym}:{oid}:{cumulative_qty}"
            now = _utc_now()
            entry_atr = _sanitize_positive_float(rec.get("entry_atr")) if eng == "A" else 0.0
            initial_sl = float(rec.get("initial_sl") or 0.0)
            pos = PositionRecord(
                symbol=sym, cn_name=rec.get("cn_name") or fallback_name, engine=eng,
                qty=net_qty, entry_price=fill_price, initial_sl=initial_sl,
                cur_sl=max(initial_sl, _sanitize_positive_float(rec.get("trail_sl"))),
                tp_price=None, peak_fav=max(fill_price, _sanitize_positive_float(rec.get("trail_peak"))),
                sl_order_id="MACRO_SHIELD" if eng == "CORE" else "CLIENT_GUARD",
                tp_order_id="", entry_date=rec.get("exec_date") or trade_date, entry_atr=entry_atr,
                trail_date=str(rec.get("trail_date") or ""),
            )
            if Decimal(str(net_qty)) > threshold:
                self._merge_buy_in_tx(conn, pos)

            if prior_only or partial:
                rec.pop("prior_filled_qty", None)
                rec.pop("prior_fill_price", None)
                if partial:
                    rec["recorded_filled_qty"] = cumulative_qty
                    rec["status"] = "PARTIALLY_FILLED"
            else:
                del orders[key]
            self._save_orders_in_tx(conn, "pending_buy_orders_json", orders)
            expected_px = float(rec.get("limit_price") or fill_price)
            slip = calc_adverse_slippage_bps("OPEN", expected_px, fill_price, direction=1)
            # 不能使用 INSERT OR IGNORE，流水冲突或写入失败必须回滚前两步。
            conn.execute(
                """INSERT INTO execution_fills(
                    ts, trade_date, symbol, engine, side, expected_price, filled_price,
                    slippage_bps, qty, notional_usdt, fee_usdt, note, idempotency_key, direction, category
                ) VALUES (?, ?, ?, ?, 'OPEN', ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                (now, trade_date, sym, eng, expected_px, fill_price, slip, qty, fill_price * qty,
                 fee_usdt, f"未决买单增量成交({oid})", idem, "CORE" if eng == "CORE" else "ENTRY"),
            )
            self._record_reverse_sell_in_tx(conn, pos, key, rev)
            return True

    def mark_position_closed(self, symbol: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE positions SET status='CLOSED', pending_exit=0, updated_at=? WHERE symbol=?",
                (_utc_now(), symbol),
            )

    def increment_hold_days(self, symbol: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE positions SET hold_days = hold_days + 1, updated_at=? WHERE symbol=? AND status='OPEN'",
                (_utc_now(), symbol),
            )

    # --- pending_signals ---
    def save_pending_signals(
        self,
        candidates: List[SignalCandidate],
        exec_date: str,
        approval_status: str = "AUTO",
    ) -> int:
        now = _utc_now()
        inserted = 0
        with self._connect() as conn:
            for c in candidates:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO pending_signals(
                        signal_date, exec_date, symbol, cn_name, category, engine,
                        signal_close, initial_sl, atr14, atr_pct, rs63,
                        status, approval_status, reason, direction, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, ?)
                    """,
                    (
                        c.signal_date, exec_date, c.symbol, c.cn_name, c.category, c.engine,
                        c.signal_close, c.initial_sl, c.atr14, c.atr_pct, c.rs63,
                        approval_status, c.reason, 1 if getattr(c, "direction", 1) >= 0 else -1, now,
                    ),
                )
                inserted += cur.rowcount
        return inserted

    def get_pending_signals(self, exec_date: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pending_signals WHERE exec_date = ? AND status = 'PENDING' ORDER BY rs63 DESC",
                (exec_date,),
            ).fetchall()
        return [dict(r) for r in rows]

    def update_pending_signal_status(self, sig_id: int, status: str, reason: str = "") -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE pending_signals SET status = ?, reason = CASE WHEN ? != '' THEN ? ELSE reason END WHERE id = ?",
                (status, reason, reason, sig_id),
            )

    # --- trade_history / equity_snapshots / audit_logs ---
    def record_trade_history(
        self,
        pos: PositionRecord,
        exit_date: str,
        exit_price: float,
        fee_usdt: float,
        funding_usdt: float,
        exit_reason: str,
        qty_override: Optional[float] = None,
        idempotency_key: Optional[str] = None,
    ) -> float:
        qty = float(qty_override) if (qty_override is not None and qty_override > 0) else pos.qty
        direction = 1 if getattr(pos, "direction", 1) >= 0 else -1
        gross = direction * (exit_price - pos.entry_price) * qty
        net = gross - fee_usdt - funding_usdt
        if pos.engine == "CORE" or pos.initial_sl <= 0:
            net_r = 0.0
        else:
            risk_usd = max(1e-9, direction * (pos.entry_price - pos.initial_sl) * qty)
            net_r = net / risk_usd
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO trade_history(
                    symbol, cn_name, engine, entry_date, exit_date, entry_price, exit_price,
                    initial_sl, qty, gross_pnl_usdt, fee_usdt, funding_usdt,
                    net_pnl_usdt, net_r, exit_reason, direction, created_at, idempotency_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pos.symbol, pos.cn_name, pos.engine, pos.entry_date, exit_date,
                    pos.entry_price, exit_price, pos.initial_sl, qty,
                    gross, fee_usdt, funding_usdt, net, net_r, exit_reason, direction, _utc_now(), idempotency_key,
                ),
            )
        return net_r

    def _protect_pending_buys(self, conn: sqlite3.Connection, pos: PositionRecord) -> None:
        orders = self._orders_in_tx(conn, "pending_buy_orders_json")
        changed = False
        for rec in orders.values():
            if (rec.get("symbol") != pos.symbol or rec.get("engine") != "A"
                    or rec.get("exec_date") != pos.entry_date):
                continue
            rec["trail_sl"] = max(_sanitize_positive_float(rec.get("trail_sl")), pos.cur_sl)
            rec["trail_peak"] = max(_sanitize_positive_float(rec.get("trail_peak")), pos.peak_fav)
            rec["trail_date"] = max(str(rec.get("trail_date") or ""), pos.trail_date)
            rec["entry_atr"] = pos.entry_atr or _sanitize_positive_float(rec.get("entry_atr"))
            changed = True
        if changed:
            self._save_orders_in_tx(conn, "pending_buy_orders_json", orders)

    def apply_us_trail_atomic(
        self, symbol: str, entry_date: str, trail_date: str, peak: float, sl: float = 0.0,
        sl_order_id: Optional[str] = None, *, sell: Optional[Dict] = None,
        filled: float = 0.0, price: float = 0.0, trade_date: str = "",
        initial_sell: bool = False, pending: bool = False,
        estimate_fee: Optional[Callable[[float], float]] = None,
        protect_remainder: bool = False,
    ) -> bool:
        """以写锁内的实仓为准，同步保护线、同批次买单、卖单进度及平仓账本。"""
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if trail_date < entry_date:
                return False
            if sell is not None:
                sells = self._orders_in_tx(conn, "pending_sell_orders_json")
                if initial_sell:
                    if symbol in sells:
                        raise RuntimeError("同标的已有未决卖单")
                elif sells.get(symbol) != sell:
                    return False
            row = conn.execute("SELECT * FROM positions WHERE symbol=? AND status='OPEN'", (symbol,)).fetchone()
            if not row and sell is not None and not initial_sell and filled <= 1e-8:
                # 钱包补记已关仓，终态仅核销写锁内复核过的同一笔挂单。
                del sells[symbol]
                self._save_orders_in_tx(conn, "pending_sell_orders_json", sells)
                return True
            if not row or row["engine"] != "A" or row["entry_date"] != entry_date:
                return False
            pos = self._position_from_row(row)
            if sell is None and trail_date < pos.trail_date:
                return False
            pos.cur_sl = max(pos.cur_sl, sl)
            pos.peak_fav = max(pos.peak_fav, peak)
            pos.trail_date = max(pos.trail_date, trail_date)
            if sl_order_id is not None:
                pos.sl_order_id = sl_order_id
            if sell is not None and (pending or not initial_sell):
                if pending:
                    sells[symbol] = sell
                else:
                    del sells[symbol]
                self._save_orders_in_tx(conn, "pending_sell_orders_json", sells)

            conn.execute(
                "UPDATE positions SET cur_sl=?, peak_fav=MAX(peak_fav, ?), trail_date=MAX(trail_date, ?), "
                "sl_order_id=?, updated_at=? WHERE symbol=? AND status='OPEN' AND entry_date=? AND entry_date<=?",
                (pos.cur_sl, pos.peak_fav, pos.trail_date, pos.sl_order_id, _utc_now(), symbol, entry_date, trail_date),
            )
            self._protect_pending_buys(conn, pos)
            protect = protect_remainder or (sell or {}).get("protect_remainder")
            if filled > 1e-8:
                if not sell or not estimate_fee or filled > pos.qty + 1e-8 or not _sanitize_positive_float(price):
                    raise ValueError("移损卖出回执与最新持仓不匹配")
                remaining = max(0.0, float(Decimal(str(pos.qty)) - Decimal(str(filled))))
                closed = remaining <= 1e-8 or (not protect and not pending and (
                    remaining < sell["min_qty"] or remaining * price < sell["min_notional"]
                ))
                fee = estimate_fee(price * filled)
                phase = "first" if initial_sell else "final"
                applied, _ = self.apply_close_position_atomic(
                    pos, trade_date, price, filled, estimate_fee(pos.entry_price * filled) + fee,
                    0.0, "收盘追踪止损击穿平仓" if initial_sell else "未决卖单终态增量成交",
                    closed, remaining, fill_side="SL_CLOSE", expected_price=sl,
                    fill_fee_usdt=fee, idempotency_key=f"US_TRAIL:{symbol}:{sell['fill_id']}:{phase}",
                    fill_category="SL", _conn=conn,
                )
                if not applied:
                    raise RuntimeError("移损卖出未入账")
            elif sell is not None and not initial_sell and not pending and filled <= 1e-8 and (
                pos.qty <= 1e-8 or (not protect and (
                    pos.qty < sell["min_qty"] or (price > 0 and pos.qty * price < sell["min_notional"])
                ))
            ):
                # 同批次末档已记账，核销遗留残尘不能再生成成交。
                conn.execute(
                    "UPDATE positions SET status='CLOSED', pending_exit=0, updated_at=? "
                    "WHERE symbol=? AND status='OPEN' AND entry_date=?",
                    (_utc_now(), symbol, entry_date),
                )
            return True

    def apply_close_position_atomic(
        self,
        pos: PositionRecord,
        exit_date: str,
        exit_price: float,
        filled_qty: float,
        fee_usdt: float,
        funding_usdt: float,
        exit_reason: str,
        is_fully_closed: bool,
        remaining_qty: float = 0.0,
        record_fill: bool = True,
        fill_side: str = "CLOSE",
        expected_price: float = 0.0,
        fill_fee_usdt: Optional[float] = None,
        idempotency_key: Optional[str] = None,
        fill_category: str = "",
        pending_sell_orders_json: Optional[str] = None,
        _conn: Optional[sqlite3.Connection] = None,
    ) -> Tuple[bool, float]:
        """在单个 BEGIN IMMEDIATE 事务内原子完成持仓扣减/关仓、历史盈亏落库与滑点记录（防撕裂与幂等防重）。"""
        qty = float(filled_qty)
        if qty <= 0:
            return False, 0.0
        now_iso = _utc_now()
        direction = 1 if getattr(pos, "direction", 1) >= 0 else -1
        gross = direction * (exit_price - pos.entry_price) * qty
        net = gross - fee_usdt - funding_usdt
        if pos.engine == "CORE" or pos.initial_sl <= 0:
            net_r = 0.0
        else:
            risk_usd = max(1e-9, direction * (pos.entry_price - pos.initial_sl) * qty)
            net_r = net / risk_usd

        exp_px = float(expected_price) if expected_price > 0 else float(exit_price)
        side_u = fill_side.upper()
        slip_bps = calc_adverse_slippage_bps(side_u, exp_px, exit_price, direction=direction)
        cat_u = infer_fill_category(pos.engine, side_u, exit_reason, explicit_category=fill_category)
        notional = abs(exit_price * qty)
        f_fee = float(fill_fee_usdt) if fill_fee_usdt is not None else float(fee_usdt)

        with self._lock:
            with (self._connect() if _conn is None else nullcontext(_conn)) as conn:
                if _conn is None:
                    conn.execute("BEGIN IMMEDIATE")
                if idempotency_key:
                    dup = conn.execute(
                        "SELECT 1 FROM trade_history WHERE idempotency_key = ? LIMIT 1",
                        (idempotency_key,),
                    ).fetchone()
                    if dup is not None:
                        return False, 0.0
                if is_fully_closed:
                    cur = conn.execute(
                        "UPDATE positions SET status='CLOSED', pending_exit=0, updated_at=? WHERE symbol=? AND status='OPEN'",
                        (now_iso, pos.symbol),
                    )
                else:
                    # 守护卖出期间可能已有收盘保护更新，按写锁内的同批次实仓扣减。
                    row = conn.execute(
                        "SELECT * FROM positions WHERE symbol=? AND status='OPEN'", (pos.symbol,),
                    ).fetchone()
                    update_pos = pos
                    if row and row["engine"] == "A" and int(row["direction"] or 1) == 1:
                        if row["entry_date"] != pos.entry_date:
                            return False, 0.0
                        remaining_qty = max(0.0, float(Decimal(str(row["qty"])) - Decimal(str(qty))))
                        update_pos = replace(
                            self._position_from_row(row),
                            cur_sl=max(float(row["cur_sl"]), pos.cur_sl),
                            peak_fav=max(float(row["peak_fav"]), pos.peak_fav),
                            trail_date=max(row["trail_date"] or "", pos.trail_date or ""),
                            sl_order_id=row["sl_order_id"] or pos.sl_order_id,
                        )
                    cur = conn.execute(
                        """
                        UPDATE positions SET
                            cn_name=?, engine=?, qty=?, entry_price=?, initial_sl=?, cur_sl=?, tp_price=?,
                            peak_fav=?, sl_order_id=?, tp_order_id=?, entry_date=?, hold_days=?,
                            pending_exit=?, pending_exit_reason=?, direction=?, trail_date=MAX(trail_date, ?), updated_at=?
                        WHERE symbol=? AND status='OPEN'
                        """,
                        (
                            update_pos.cn_name, update_pos.engine, float(remaining_qty), update_pos.entry_price,
                            update_pos.initial_sl, update_pos.cur_sl, update_pos.tp_price, update_pos.peak_fav,
                            update_pos.sl_order_id, update_pos.tp_order_id, update_pos.entry_date, update_pos.hold_days,
                            1 if update_pos.pending_exit else 0, update_pos.pending_exit_reason,
                            direction, update_pos.trail_date, now_iso, update_pos.symbol,
                        ),
                    )
                if cur.rowcount == 0:
                    return False, 0.0
                trade = conn.execute(
                    """
                    INSERT OR IGNORE INTO trade_history(
                        symbol, cn_name, engine, entry_date, exit_date, entry_price, exit_price,
                        initial_sl, qty, gross_pnl_usdt, fee_usdt, funding_usdt,
                        net_pnl_usdt, net_r, exit_reason, direction, created_at, idempotency_key
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pos.symbol, pos.cn_name, pos.engine, pos.entry_date, exit_date,
                        pos.entry_price, exit_price, pos.initial_sl, qty,
                        gross, fee_usdt, funding_usdt, net, net_r, exit_reason, direction, now_iso, idempotency_key,
                    ),
                )
                if _conn is not None and not trade.rowcount:
                    raise RuntimeError("保护性卖出历史未写入")
                if record_fill:
                    fill = conn.execute(
                        """
                        INSERT OR IGNORE INTO execution_fills(
                            ts, trade_date, symbol, engine, side, expected_price, filled_price,
                            slippage_bps, qty, notional_usdt, fee_usdt, note, idempotency_key, direction, category
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            now_iso, exit_date, pos.symbol, pos.engine, side_u, exp_px, exit_price,
                            slip_bps, qty, notional, f_fee, exit_reason, idempotency_key, direction, cat_u,
                        ),
                    )
                    if _conn is not None and not fill.rowcount:
                        raise RuntimeError("保护性卖出流水未写入")
                if pending_sell_orders_json is not None:
                    # 在同一事务中推进未决卖单进度，防止重启后再次扣减同一笔成交。
                    conn.execute(
                        "INSERT INTO bot_state(key, value, updated_at) VALUES ('pending_sell_orders_json', ?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                        (pending_sell_orders_json, now_iso),
                    )
                return True, net_r

    def record_equity_snapshot(
        self,
        real_equity: float,
        effective_equity: float,
        peak_equity: float,
        dd_pct: float,
        total_notional: float,
        active_count: int,
        nav: float = 1.0,
        peak_nav: float = 1.0,
        shares: float = 0.0,
        net_principal: float = 0.0,
    ) -> None:
        lev = (total_notional / real_equity) if real_equity > 0 else 0.0
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO equity_snapshots(
                    ts, real_equity, effective_equity, peak_equity, dd_pct,
                    total_notional, leverage, active_count, nav, peak_nav, shares, net_principal
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _utc_now(), real_equity, effective_equity, peak_equity, dd_pct,
                    total_notional, lev, active_count, nav, peak_nav, shares, net_principal,
                ),
            )

    def log_audit(self, event_type: str, symbol: str, payload: Any, result: Any) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO audit_logs(ts, event_type, symbol, payload_json, result_json) VALUES (?, ?, ?, ?, ?)",
                (
                    _utc_now(),
                    event_type,
                    symbol,
                    json.dumps(payload, ensure_ascii=False, default=str),
                    json.dumps(result, ensure_ascii=False, default=str),
                ),
            )

    # --- Telegram 审批与 Web 只读看板查询接口 ---
    def set_signal_approval(self, sig_id: int, approval_status: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE pending_signals SET approval_status = ? WHERE id = ? AND status = 'PENDING'",
                (approval_status, sig_id),
            )
            return cur.rowcount > 0

    def expire_stale_pending_signals(self, timeout_minutes: int = 30) -> int:
        """将超过审批时限的 PENDING_APPROVAL 信号自动标记为 EXPIRED/SKIPPED，防止陈旧队列堆积。"""
        cutoff = (datetime.now(tz=timezone.utc) - timedelta(minutes=max(1, int(timeout_minutes)))).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE pending_signals
                SET status = 'SKIPPED',
                    approval_status = 'EXPIRED',
                    reason = CASE WHEN COALESCE(reason, '') = '' THEN '半自动审批超时自动过期' ELSE reason END
                WHERE status = 'PENDING' AND approval_status = 'PENDING_APPROVAL' AND created_at < ?
                """,
                (cutoff,),
            )
            return int(cur.rowcount or 0)

    def get_pending_signal_by_id(self, sig_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM pending_signals WHERE id = ?", (sig_id,)).fetchone()
            return dict(row) if row else None

    def get_recent_pending_signals(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pending_signals ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_recent_trades(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trade_history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_recent_equity_snapshots(self, limit: int = 180) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM equity_snapshots ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in reversed(rows)]

    def get_recent_audit_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    # --- execution_fills & 月度实盘归因统计 ---
    def record_execution_fill(
        self,
        trade_date: str,
        symbol: str,
        engine: str,
        side: str,
        expected_price: float,
        filled_price: float,
        qty: float,
        fee_usdt: float = 0.0,
        note: str = "",
        idempotency_key: Optional[str] = None,
        direction: int = 1,
        category: str = "",
        _conn: Optional[sqlite3.Connection] = None,
    ) -> float:
        """记录实盘/模拟成交滑点（bps，按多空方向修正，正数恒表示不利滑点），用于五维监控与月度归因。"""
        side_u = side.upper()
        dir_n = 1 if int(direction or 1) >= 0 else -1
        slip_bps = calc_adverse_slippage_bps(side_u, expected_price, filled_price, direction=dir_n)
        cat_u = infer_fill_category(engine, side_u, note, explicit_category=category)
        notional = abs(filled_price * qty)
        with (self._connect() if _conn is None else nullcontext(_conn)) as conn:
            fill = conn.execute(
                """
                INSERT OR IGNORE INTO execution_fills(
                    ts, trade_date, symbol, engine, side, expected_price, filled_price,
                    slippage_bps, qty, notional_usdt, fee_usdt, note, idempotency_key, direction, category
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _utc_now(), trade_date, symbol, engine, side_u, expected_price, filled_price,
                    slip_bps, qty, notional, fee_usdt, note, idempotency_key, dir_n, cat_u,
                ),
            )
            if _conn is not None and not fill.rowcount:
                raise RuntimeError("人工全平流水未写入")
        return slip_bps

    @staticmethod
    def _summarize_slippage_values(vals: List[float], notional_usdt: float = 0.0) -> Dict[str, Any]:
        cnt = len(vals)
        if cnt == 0:
            return {
                "count": 0,
                "avg_bps": 0.0,
                "p50_bps": 0.0,
                "p90_bps": 0.0,
                "max_bps": 0.0,
                "notional_usdt": round(notional_usdt, 2),
            }
        sv = sorted(vals)
        return {
            "count": cnt,
            "avg_bps": round(sum(vals) / cnt, 2),
            "p50_bps": round(_calc_percentile(sv, 0.50), 2),
            "p90_bps": round(_calc_percentile(sv, 0.90), 2),
            "max_bps": round(sv[-1], 2),
            "notional_usdt": round(notional_usdt, 2),
        }

    def get_slippage_breakdown(
        self,
        year_month: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        """按五维分类（ENTRY / SL / GAP_SL / TP / CORE / MANUAL_EXIT）汇总真实滑点均值、P50、P90 与最差值（自动剔除 [估算]）。"""
        with self._connect() as conn:
            if year_month:
                rows = conn.execute(
                    "SELECT engine, side, slippage_bps, notional_usdt, note, category FROM execution_fills WHERE trade_date LIKE ? AND note NOT LIKE '%[估算]%' ORDER BY id DESC",
                    (f"{year_month}%",),
                ).fetchall()
            elif limit is not None:
                rows = conn.execute(
                    "SELECT engine, side, slippage_bps, notional_usdt, note, category FROM execution_fills WHERE note NOT LIKE '%[估算]%' ORDER BY id DESC LIMIT ?",
                    (max(1, int(limit)),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT engine, side, slippage_bps, notional_usdt, note, category FROM execution_fills WHERE note NOT LIKE '%[估算]%' ORDER BY id DESC"
                ).fetchall()

        buckets: Dict[str, List[float]] = {k: [] for k in ("ENTRY", "SL", "GAP_SL", "TP", "CORE", "MANUAL_EXIT")}
        not_by_cat: Dict[str, float] = {k: 0.0 for k in buckets}
        all_vals: List[float] = []
        all_not = 0.0
        for r in rows:
            cat = infer_fill_category(r["engine"], r["side"], r["note"], explicit_category=r["category"] or "")
            if cat not in buckets:
                buckets[cat] = []
                not_by_cat[cat] = 0.0
            v = float(r["slippage_bps"])
            nt = float(r["notional_usdt"] or 0.0)
            buckets[cat].append(v)
            not_by_cat[cat] += nt
            all_vals.append(v)
            all_not += nt

        return {
            "overall": self._summarize_slippage_values(all_vals, all_not),
            "categories": {k: self._summarize_slippage_values(vals, not_by_cat[k]) for k, vals in buckets.items()},
        }

    def get_recent_category_slippage_stats(self, categories: List[str], limit: int = 30) -> Dict[str, Any]:
        """统计最近 N 笔指定分类真实成交的滑点统计（SQL 原生按分类过滤 LIMIT，彻底杜绝高频他类成交截断）。"""
        wanted_list = sorted({str(c).strip().upper() for c in categories if str(c).strip()})
        if not wanted_list:
            return self._summarize_slippage_values([])
        lim = max(1, int(limit))
        placeholders = ",".join("?" for _ in wanted_list)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT engine, side, slippage_bps, notional_usdt, note, category
                FROM execution_fills
                WHERE category IN ({placeholders})
                  AND note NOT LIKE '%[估算]%'
                ORDER BY id DESC
                LIMIT ?
                """,
                (*wanted_list, lim),
            ).fetchall()
        wanted = set(wanted_list)
        vals: List[float] = []
        tot_not = 0.0
        for r in rows:
            cat = infer_fill_category(r["engine"], r["side"], r["note"], explicit_category=r["category"] or "")
            if cat in wanted:
                vals.append(float(r["slippage_bps"]))
                tot_not += float(r["notional_usdt"] or 0.0)
                if len(vals) >= lim:
                    break
        return self._summarize_slippage_values(vals, tot_not)

    def get_recent_sl_slippage_stats(self, limit: int = 30) -> Dict[str, Any]:
        """统计最近 N 笔真实止损平仓成交（不含隔夜跳空 GAP_SL 与 [估算]）的平均/P50/P90/最差滑点（bps）。"""
        return self.get_recent_category_slippage_stats(["SL"], limit=limit)

    def get_monthly_attribution(self, year_month: Optional[str] = None) -> Dict[str, Any]:
        """按月份汇总平仓盈亏、手续费/资金费、实盘成交滑点与净值回撤。"""
        ym = year_month or datetime.now(tz=timezone.utc).strftime("%Y-%m")
        like_pat = f"{ym}%"
        with self._connect() as conn:
            tr_rows = conn.execute(
                "SELECT * FROM trade_history WHERE exit_date LIKE ?", (like_pat,)
            ).fetchall()
            fill_rows = conn.execute(
                "SELECT * FROM execution_fills WHERE trade_date LIKE ?", (like_pat,)
            ).fetchall()
            eq_rows = conn.execute(
                "SELECT * FROM equity_snapshots WHERE ts LIKE ? ORDER BY id ASC", (like_pat,)
            ).fetchall()
            prev_eq_row = conn.execute(
                "SELECT * FROM equity_snapshots WHERE ts < ? ORDER BY ts DESC, id DESC LIMIT 1",
                (f"{ym}-01T00:00:00Z",),
            ).fetchone()
            if eq_rows and prev_eq_row is not None:
                flow_rows = conn.execute(
                    "SELECT * FROM capital_flows WHERE ts > ? AND ts <= ? AND COALESCE(note, '') != 'BASELINE_PRE_INIT' ORDER BY id ASC",
                    (str(prev_eq_row["ts"]), str(eq_rows[-1]["ts"])),
                ).fetchall()
            else:
                flow_rows = conn.execute(
                    "SELECT * FROM capital_flows WHERE flow_date LIKE ? AND COALESCE(note, '') != 'BASELINE_PRE_INIT' ORDER BY id ASC",
                    (like_pat,),
                ).fetchall()
            fund_rows = conn.execute(
                "SELECT * FROM funding_income WHERE income_date LIKE ? ORDER BY id ASC", (like_pat,)
            ).fetchall()
            yield_rows = conn.execute(
                "SELECT * FROM passive_yield WHERE yield_date LIKE ? AND COALESCE(matched_external_id, '') = '' AND COALESCE(note, '') NOT IN ('BASELINE_PRE_INIT', 'ARCHIVED_PREV_EPOCH', 'RECONCILED_BY_OFFICIAL') ORDER BY id ASC",
                (like_pat,),
            ).fetchall()

        trade_count = len(tr_rows)
        win_count = sum(1 for r in tr_rows if float(r["net_pnl_usdt"]) > 0)
        win_rate_pct = (win_count / trade_count * 100.0) if trade_count > 0 else 0.0
        gross_pnl = sum(float(r["gross_pnl_usdt"]) for r in tr_rows)
        fee_usdt = sum(float(r["fee_usdt"]) for r in tr_rows)
        funding_usdt = sum(float(r["funding_usdt"]) for r in tr_rows)
        net_pnl = sum(float(r["net_pnl_usdt"]) for r in tr_rows)
        sum_net_r = sum(float(r["net_r"]) for r in tr_rows)
        avg_net_r = (sum_net_r / trade_count) if trade_count > 0 else 0.0

        sat_rows = [r for r in tr_rows if str(r["engine"]).upper() != "CORE"]
        core_rows = [r for r in tr_rows if str(r["engine"]).upper() == "CORE"]
        sat_trade_count = len(sat_rows)
        sat_win_count = sum(1 for r in sat_rows if float(r["net_pnl_usdt"]) > 0)
        sat_win_rate_pct = (sat_win_count / sat_trade_count * 100.0) if sat_trade_count > 0 else 0.0
        sat_gross_pnl = sum(float(r["gross_pnl_usdt"]) for r in sat_rows)
        sat_fee_usdt = sum(float(r["fee_usdt"]) for r in sat_rows)
        sat_funding_usdt = sum(float(r["funding_usdt"]) for r in sat_rows)
        sat_net_pnl = sum(float(r["net_pnl_usdt"]) for r in sat_rows)
        sat_sum_net_r = sum(float(r["net_r"]) for r in sat_rows)
        sat_avg_net_r = (sat_sum_net_r / sat_trade_count) if sat_trade_count > 0 else 0.0

        core_trade_count = len(core_rows)
        core_gross_pnl = sum(float(r["gross_pnl_usdt"]) for r in core_rows)
        core_fee_usdt = sum(float(r["fee_usdt"]) for r in core_rows)
        core_net_pnl = sum(float(r["net_pnl_usdt"]) for r in core_rows)

        real_fill_rows = [r for r in fill_rows if "[估算]" not in str(r["note"] or "")]
        fill_count = len(real_fill_rows)
        slips = [float(r["slippage_bps"]) for r in real_fill_rows]
        avg_slip = (sum(slips) / fill_count) if fill_count > 0 else 0.0
        max_slip = max(slips) if slips else 0.0
        total_notional = sum(float(r["notional_usdt"]) for r in fill_rows)

        anchor_row = prev_eq_row if (eq_rows and prev_eq_row is not None) else (eq_rows[0] if eq_rows else None)
        start_eq = float(anchor_row["real_equity"]) if anchor_row is not None else 0.0
        end_eq = float(eq_rows[-1]["real_equity"]) if eq_rows else 0.0
        month_ret_pct = ((end_eq / start_eq - 1.0) * 100.0) if start_eq > 0 else 0.0
        max_dd_pct = max((float(r["dd_pct"]) for r in eq_rows), default=0.0)

        deposit_usdt = sum(float(r["amount_usdt"]) for r in flow_rows if float(r["amount_usdt"]) > 0)
        withdraw_usdt = sum(-float(r["amount_usdt"]) for r in flow_rows if float(r["amount_usdt"]) < 0)
        net_flow_usdt = deposit_usdt - withdraw_usdt
        real_funding_income_usdt = sum(float(r["amount_usdt"]) for r in fund_rows)
        passive_yield_usdt = sum(float(r["amount_usdt"]) for r in yield_rows)
        cum_passive_yield_usdt = self.get_total_passive_yield(up_to_month=ym)
        slip_breakdown = self.get_slippage_breakdown(year_month=ym)

        start_nav = (
            float(anchor_row["nav"])
            if (anchor_row is not None and "nav" in anchor_row.keys() and float(anchor_row["nav"] or 0.0) > 0)
            else 1.0
        )
        end_nav = float(eq_rows[-1]["nav"]) if eq_rows and "nav" in eq_rows[-1].keys() else 1.0
        twr_ret_pct = ((end_nav / start_nav - 1.0) * 100.0) if (eq_rows and start_nav > 0) else 0.0

        start_np = float(anchor_row["net_principal"] or 0.0) if (anchor_row is not None and "net_principal" in anchor_row.keys()) else 0.0
        end_np = float(eq_rows[-1]["net_principal"] or 0.0) if (eq_rows and "net_principal" in eq_rows[-1].keys()) else 0.0
        effective_net_flow = (end_np - start_np) if (eq_rows and start_np > 0 and end_np > 0) else net_flow_usdt
        if eq_rows:
            total_equity_change_usdt = end_eq - start_eq
            strategy_pnl_usdt = end_eq - start_eq - effective_net_flow
            pure_trading_pnl_usdt = strategy_pnl_usdt - passive_yield_usdt
        else:
            pure_trading_pnl_usdt = net_pnl + real_funding_income_usdt
            strategy_pnl_usdt = pure_trading_pnl_usdt + passive_yield_usdt
            total_equity_change_usdt = net_flow_usdt + strategy_pnl_usdt
        total_equity_change_pct = ((total_equity_change_usdt / start_eq) * 100.0) if start_eq > 0 else 0.0
        flow_pct_of_start = ((net_flow_usdt / start_eq) * 100.0) if start_eq > 0 else 0.0
        strategy_pnl_pct_of_start = ((strategy_pnl_usdt / start_eq) * 100.0) if start_eq > 0 else 0.0

        if abs(total_equity_change_usdt) > 1e-6 and (net_flow_usdt * strategy_pnl_usdt >= 0):
            flow_share_of_change_pct: Optional[float] = round(net_flow_usdt / total_equity_change_usdt * 100.0, 1)
            pnl_share_of_change_pct: Optional[float] = round(strategy_pnl_usdt / total_equity_change_usdt * 100.0, 1)
        else:
            flow_share_of_change_pct = None
            pnl_share_of_change_pct = None

        nav_state = self.get_nav_state()
        net_principal_usdt = nav_state["net_principal"]
        if eq_rows and "net_principal" in eq_rows[-1].keys() and float(eq_rows[-1]["net_principal"]) > 0:
            net_principal_usdt = float(eq_rows[-1]["net_principal"])
        cum_strategy_pnl_usdt = (end_eq - net_principal_usdt) if (eq_rows and net_principal_usdt > 0) else 0.0
        cum_pure_trading_pnl_usdt = (cum_strategy_pnl_usdt - cum_passive_yield_usdt) if (eq_rows and net_principal_usdt > 0) else 0.0

        return {
            "year_month": ym,
            "trade_count": trade_count,
            "win_count": win_count,
            "win_rate_pct": round(win_rate_pct, 1),
            "gross_pnl_usdt": round(gross_pnl, 2),
            "fee_usdt": round(fee_usdt, 2),
            "funding_usdt": round(funding_usdt, 2),
            "net_pnl_usdt": round(net_pnl, 2),
            "sum_net_r": round(sum_net_r, 2),
            "avg_net_r": round(avg_net_r, 2),
            "sat_trade_count": sat_trade_count,
            "sat_win_count": sat_win_count,
            "sat_win_rate_pct": round(sat_win_rate_pct, 1),
            "sat_gross_pnl_usdt": round(sat_gross_pnl, 2),
            "sat_fee_usdt": round(sat_fee_usdt, 2),
            "sat_funding_usdt": round(sat_funding_usdt, 2),
            "sat_net_pnl_usdt": round(sat_net_pnl, 2),
            "sat_sum_net_r": round(sat_sum_net_r, 2),
            "sat_avg_net_r": round(sat_avg_net_r, 2),
            "core_trade_count": core_trade_count,
            "core_gross_pnl_usdt": round(core_gross_pnl, 2),
            "core_fee_usdt": round(core_fee_usdt, 2),
            "core_net_pnl_usdt": round(core_net_pnl, 2),
            "fill_count": fill_count,
            "avg_slippage_bps": round(avg_slip, 2),
            "max_slippage_bps": round(max_slip, 2),
            "total_notional_usdt": round(total_notional, 2),
            "start_equity": round(start_eq, 2),
            "end_equity": round(end_eq, 2),
            "month_ret_pct": round(month_ret_pct, 2),
            "max_dd_pct": round(max_dd_pct, 2),
            "deposit_usdt": round(deposit_usdt, 2),
            "withdraw_usdt": round(withdraw_usdt, 2),
            "net_flow_usdt": round(net_flow_usdt, 2),
            "flow_count": len(flow_rows),
            "real_funding_income_usdt": round(real_funding_income_usdt, 2),
            "funding_record_count": len(fund_rows),
            "start_nav": round(start_nav, 4),
            "end_nav": round(end_nav, 4),
            "twr_ret_pct": round(twr_ret_pct, 2),
            "total_equity_change_usdt": round(total_equity_change_usdt, 2),
            "total_equity_change_pct": round(total_equity_change_pct, 2),
            "strategy_pnl_usdt": round(strategy_pnl_usdt, 2),
            "flow_pct_of_start": round(flow_pct_of_start, 2),
            "strategy_pnl_pct_of_start": round(strategy_pnl_pct_of_start, 2),
            "flow_share_of_change_pct": flow_share_of_change_pct,
            "pnl_share_of_change_pct": pnl_share_of_change_pct,
            "net_principal_usdt": round(net_principal_usdt, 2),
            "cum_strategy_pnl_usdt": round(cum_strategy_pnl_usdt, 2),
            "passive_yield_usdt": round(passive_yield_usdt, 2),
            "passive_yield_count": len(yield_rows),
            "pure_trading_pnl_usdt": round(pure_trading_pnl_usdt, 2),
            "cum_passive_yield_usdt": round(cum_passive_yield_usdt, 2),
            "cum_pure_trading_pnl_usdt": round(cum_pure_trading_pnl_usdt, 2),
            "slippage_breakdown": slip_breakdown,
        }
