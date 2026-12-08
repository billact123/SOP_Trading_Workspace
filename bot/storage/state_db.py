"""SQLite WAL 本地持久化状态库：持仓元数据、待执行信号队列、历史账本、净值高水位与审计日志。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from bot.core.models import PositionRecord, SignalCandidate


def _utc_now() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class StateDB:
    """线程安全、WAL 模式的轻量状态数据库。"""

    def __init__(self, db_path: str = "bot/data/sop_bot.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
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
                """
            )
            # 幂等迁移：为多空双向策略补齐 direction 列（1=做多, -1=做空），兼容存量美股数据库
            for tbl in ("positions", "pending_signals", "trade_history"):
                cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if "direction" not in cols:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN direction INTEGER NOT NULL DEFAULT 1")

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
            )
        return res

    def upsert_position(self, pos: PositionRecord) -> None:
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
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
                    status=excluded.status, direction=excluded.direction, updated_at=excluded.updated_at
                """,
                (
                    pos.symbol, pos.cn_name, pos.engine, pos.qty, pos.entry_price,
                    pos.initial_sl, pos.cur_sl, pos.tp_price, pos.peak_fav,
                    pos.sl_order_id, pos.tp_order_id, pos.entry_date, pos.hold_days,
                    1 if pos.pending_exit else 0, pos.pending_exit_reason,
                    pos.status, 1 if getattr(pos, "direction", 1) >= 0 else -1, now, now,
                ),
            )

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
                INSERT INTO trade_history(
                    symbol, cn_name, engine, entry_date, exit_date, entry_price, exit_price,
                    initial_sl, qty, gross_pnl_usdt, fee_usdt, funding_usdt,
                    net_pnl_usdt, net_r, exit_reason, direction, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pos.symbol, pos.cn_name, pos.engine, pos.entry_date, exit_date,
                    pos.entry_price, exit_price, pos.initial_sl, qty,
                    gross, fee_usdt, funding_usdt, net, net_r, exit_reason, direction, _utc_now(),
                ),
            )
        return net_r

    def record_equity_snapshot(
        self,
        real_equity: float,
        effective_equity: float,
        peak_equity: float,
        dd_pct: float,
        total_notional: float,
        active_count: int,
    ) -> None:
        lev = (total_notional / real_equity) if real_equity > 0 else 0.0
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO equity_snapshots(
                    ts, real_equity, effective_equity, peak_equity, dd_pct,
                    total_notional, leverage, active_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (_utc_now(), real_equity, effective_equity, peak_equity, dd_pct, total_notional, lev, active_count),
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
                INSERT INTO execution_fills(
                    ts, trade_date, symbol, engine, side, expected_price, filled_price,
                    slippage_bps, qty, notional_usdt, fee_usdt, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _utc_now(), trade_date, symbol, engine, side_u, expected_price, filled_price,
                    slip_bps, qty, notional, fee_usdt, note,
                ),
            )
        return slip_bps

    def get_recent_sl_slippage_stats(self, limit: int = 30) -> Dict[str, Any]:
        """统计最近 N 笔止损平仓成交的平均与最差滑点（bps），用于连续 30 笔 >30bps 实盘告警。"""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT slippage_bps FROM execution_fills
                WHERE side IN ('SL_CLOSE', 'CLOSE') AND (side = 'SL_CLOSE' OR note LIKE '%止损%')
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

        start_eq = float(eq_rows[0]["real_equity"]) if eq_rows else 0.0
        end_eq = float(eq_rows[-1]["real_equity"]) if eq_rows else 0.0
        month_ret_pct = ((end_eq / start_eq - 1.0) * 100.0) if start_eq > 0 else 0.0
        max_dd_pct = max((float(r["dd_pct"]) for r in eq_rows), default=0.0)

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
        }
