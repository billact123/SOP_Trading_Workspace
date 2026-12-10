"""SQLite WAL 本地持久化状态库：持仓元数据、待执行信号队列、历史账本、净值高水位与审计日志。"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from bot.core.models import PositionRecord, SignalCandidate


def _utc_now() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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
                """
            )
            # 幂等迁移：为多空双向策略补齐 direction 列（1=做多, -1=做空），兼容存量美股数据库
            for tbl in ("positions", "pending_signals", "trade_history"):
                cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if "direction" not in cols:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN direction INTEGER NOT NULL DEFAULT 1")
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
        self._backfill_legacy_nav_if_needed()
        self._ensure_legacy_nav_init_ms()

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

    def is_paused(self) -> bool:
        return self.get_state("paused", "0") == "1"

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
    ) -> List[Dict[str, Any]]:
        """在单个 BEGIN IMMEDIATE 原子事务内一次性写入出入金流水、手工绑定与 NAV 状态，消除并发撕裂。"""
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
                    for tbl in ("positions", "pending_signals", "equity_snapshots", "capital_flows", "funding_income", "trade_history", "execution_fills"):
                        conn.execute(f"DELETE FROM {tbl}")
                    conn.execute(
                        "DELETE FROM bot_state WHERE key LIKE 'nav_%' OR key IN ('peak_equity','paused','breaker_latched','breaker_core_done','paper_wallet_balance','last_post_close_date','last_market_open_date','crypto_last_4h_bar_ms','crypto_last_sig_ms_json','us_last_sig_dates_json','pending_resume_json','pending_flatten_json')"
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

    # --- positions ---
    def get_open_positions(self) -> Dict[str, PositionRecord]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM positions WHERE status = 'OPEN'").fetchall()
        res: Dict[str, PositionRecord] = {}
        for r in rows:
            res[r["symbol"]] = PositionRecord(
                symbol=r["symbol"],
                cn_name=r["cn_name"],
                engine=r["engine"],
                qty=float(r["qty"]),
                entry_price=float(r["entry_price"]),
                initial_sl=float(r["initial_sl"]),
                cur_sl=float(r["cur_sl"]),
                tp_price=float(r["tp_price"]) if r["tp_price"] is not None else None,
                peak_fav=float(r["peak_fav"]),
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
        return res

    def upsert_position(self, pos: PositionRecord, allow_reopen: bool = False) -> bool:
        """写入或更新持仓；默认严格单调（禁止旧对象覆写复活已 CLOSED 仓位），仅新开仓/孤儿接管可传 allow_reopen=True。"""
        now = _utc_now()
        where_clause = "" if allow_reopen else " WHERE positions.status = 'OPEN'"
        with self._connect() as conn:
            cur = conn.execute(
                f"""
                INSERT INTO positions(
                    symbol, cn_name, engine, qty, entry_price, initial_sl, cur_sl, tp_price,
                    peak_fav, sl_order_id, tp_order_id, entry_date, hold_days,
                    pending_exit, pending_exit_reason, status, direction, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    cn_name=excluded.cn_name, engine=excluded.engine, qty=excluded.qty,
                    entry_price=excluded.entry_price, initial_sl=excluded.initial_sl,
                    cur_sl=excluded.cur_sl, tp_price=excluded.tp_price, peak_fav=excluded.peak_fav,
                    sl_order_id=excluded.sl_order_id, tp_order_id=excluded.tp_order_id,
                    entry_date=excluded.entry_date, hold_days=excluded.hold_days,
                    pending_exit=excluded.pending_exit, pending_exit_reason=excluded.pending_exit_reason,
                    status=excluded.status, direction=excluded.direction, updated_at=excluded.updated_at{where_clause}
                """,
                (
                    pos.symbol, pos.cn_name, pos.engine, pos.qty, pos.entry_price,
                    pos.initial_sl, pos.cur_sl, pos.tp_price, pos.peak_fav,
                    pos.sl_order_id, pos.tp_order_id, pos.entry_date, pos.hold_days,
                    1 if pos.pending_exit else 0, pos.pending_exit_reason,
                    pos.status, 1 if getattr(pos, "direction", 1) >= 0 else -1, now, now,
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
                    pending_exit=?, pending_exit_reason=?, direction=?, updated_at=?
                WHERE symbol=? AND status='OPEN'
                """,
                (
                    pos.cn_name, pos.engine, pos.qty, pos.entry_price,
                    pos.initial_sl, pos.cur_sl, pos.tp_price, pos.peak_fav,
                    pos.sl_order_id, pos.tp_order_id, pos.entry_date, pos.hold_days,
                    1 if pos.pending_exit else 0, pos.pending_exit_reason,
                    1 if getattr(pos, "direction", 1) >= 0 else -1, now, pos.symbol,
                ),
            )
            return cur.rowcount > 0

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
        if exp_px > 0:
            if side_u == "OPEN":
                slip_bps = ((exit_price - exp_px) / exp_px) * 10000.0
            else:
                slip_bps = ((exp_px - exit_price) / exp_px) * 10000.0
        else:
            slip_bps = 0.0
        notional = abs(exit_price * qty)
        f_fee = float(fill_fee_usdt) if fill_fee_usdt is not None else float(fee_usdt)

        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("BEGIN IMMEDIATE;")
                if idempotency_key:
                    dup = conn.execute(
                        "SELECT 1 FROM trade_history WHERE idempotency_key = ? LIMIT 1",
                        (idempotency_key,),
                    ).fetchone()
                    if dup is not None:
                        conn.execute("COMMIT;")
                        return False, 0.0
                if is_fully_closed:
                    cur = conn.execute(
                        "UPDATE positions SET status='CLOSED', pending_exit=0, updated_at=? WHERE symbol=? AND status='OPEN'",
                        (now_iso, pos.symbol),
                    )
                else:
                    cur = conn.execute(
                        """
                        UPDATE positions SET
                            cn_name=?, engine=?, qty=?, entry_price=?, initial_sl=?, cur_sl=?, tp_price=?,
                            peak_fav=?, sl_order_id=?, tp_order_id=?, entry_date=?, hold_days=?,
                            pending_exit=?, pending_exit_reason=?, direction=?, updated_at=?
                        WHERE symbol=? AND status='OPEN'
                        """,
                        (
                            pos.cn_name, pos.engine, float(remaining_qty), pos.entry_price,
                            pos.initial_sl, pos.cur_sl, pos.tp_price, pos.peak_fav,
                            pos.sl_order_id, pos.tp_order_id, pos.entry_date, pos.hold_days,
                            1 if pos.pending_exit else 0, pos.pending_exit_reason,
                            direction, now_iso, pos.symbol,
                        ),
                    )
                if cur.rowcount == 0:
                    conn.execute("COMMIT;")
                    return False, 0.0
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
                        gross, fee_usdt, funding_usdt, net, net_r, exit_reason, direction, now_iso, idempotency_key,
                    ),
                )
                if record_fill:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO execution_fills(
                            ts, trade_date, symbol, engine, side, expected_price, filled_price,
                            slippage_bps, qty, notional_usdt, fee_usdt, note, idempotency_key
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            now_iso, exit_date, pos.symbol, pos.engine, side_u, exp_px, exit_price,
                            slip_bps, qty, notional, f_fee, exit_reason, idempotency_key,
                        ),
                    )
                conn.execute("COMMIT;")
                return True, net_r
            except Exception:
                try:
                    conn.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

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
    ) -> float:
        """记录实盘/模拟成交滑点（bps，正数表示不利滑点），用于月度归因。"""
        side_u = side.upper()
        if expected_price > 0:
            if side_u == "OPEN":
                slip_bps = ((filled_price - expected_price) / expected_price) * 10000.0
            else:
                slip_bps = ((expected_price - filled_price) / expected_price) * 10000.0
        else:
            slip_bps = 0.0
        notional = abs(filled_price * qty)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO execution_fills(
                    ts, trade_date, symbol, engine, side, expected_price, filled_price,
                    slippage_bps, qty, notional_usdt, fee_usdt, note, idempotency_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _utc_now(), trade_date, symbol, engine, side_u, expected_price, filled_price,
                    slip_bps, qty, notional, fee_usdt, note, idempotency_key,
                ),
            )
        return slip_bps

    def get_recent_sl_slippage_stats(self, limit: int = 30) -> Dict[str, Any]:
        """统计最近 N 笔真实止损平仓成交的平均与最差滑点（bps），自动剔除 [估算] 记录。"""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT slippage_bps FROM execution_fills
                WHERE side IN ('SL_CLOSE', 'CLOSE')
                  AND (side = 'SL_CLOSE' OR note LIKE '%止损%')
                  AND note NOT LIKE '%[估算]%'
                ORDER BY id DESC LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
        vals = [float(r["slippage_bps"]) for r in rows]
        cnt = len(vals)
        avg_bps = (sum(vals) / cnt) if cnt > 0 else 0.0
        max_bps = max(vals) if vals else 0.0
        return {"count": cnt, "avg_bps": round(avg_bps, 2), "max_bps": round(max_bps, 2)}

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

        fill_count = len(fill_rows)
        slips = [float(r["slippage_bps"]) for r in fill_rows]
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

        start_nav = (
            float(anchor_row["nav"])
            if (anchor_row is not None and "nav" in anchor_row.keys() and float(anchor_row["nav"] or 0.0) > 0)
            else 1.0
        )
        end_nav = float(eq_rows[-1]["nav"]) if eq_rows and "nav" in eq_rows[-1].keys() else 1.0
        twr_ret_pct = ((end_nav / start_nav - 1.0) * 100.0) if (eq_rows and start_nav > 0) else 0.0

        total_equity_change_usdt = (end_eq - start_eq) if eq_rows else (net_flow_usdt + net_pnl + real_funding_income_usdt)
        total_equity_change_pct = ((total_equity_change_usdt / start_eq) * 100.0) if start_eq > 0 else 0.0
        start_np = float(anchor_row["net_principal"] or 0.0) if (anchor_row is not None and "net_principal" in anchor_row.keys()) else 0.0
        end_np = float(eq_rows[-1]["net_principal"] or 0.0) if (eq_rows and "net_principal" in eq_rows[-1].keys()) else 0.0
        effective_net_flow = (end_np - start_np) if (eq_rows and start_np > 0 and end_np > 0) else net_flow_usdt
        strategy_pnl_usdt = (end_eq - start_eq - effective_net_flow) if eq_rows else (net_pnl + real_funding_income_usdt)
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
        }
