"""SOP_US_v4 物理隔离只读 Web 监控看板（零外部依赖 · HTTP Basic Auth · SQLite 只读模式）。

安全设计红线:
1. 仅使用 Python 标准库 http.server + sqlite3(mode=ro)，零交易权限，不导入任何交易所模块。
2. 强制要求设置 WEB_DASHBOARD_PASS，未设置密码直接拒绝启动，杜绝公网裸奔。
3. Docker 部署时以 :ro 物理只读挂载 bot/data 与 bot/logs，且容器不注入任何币安 API 密钥。

启动方式:
  WEB_DASHBOARD_USER=admin WEB_DASHBOARD_PASS=你的强密码 python -m bot.web.dashboard
"""

from __future__ import annotations

import base64
import html
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional


def _read_db_overview(db_path: Path) -> Dict[str, Any]:
    """以 SQLite 只读 URI 模式读取监控总览，绝不创建或写入数据库。"""
    if not db_path.exists():
        return {
            "db_ready": False,
            "state": {},
            "macro": {},
            "positions": [],
            "pending": [],
            "trades": [],
            "equity": [],
            "monthly": {},
        }

    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        state = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM bot_state").fetchall()}
        state.pop("pending_resume_json", None)
        state.pop("pending_flatten_json", None)
        macro_raw = state.get("last_macro_json", "{}")
        try:
            macro = json.loads(macro_raw)
        except Exception:
            macro = {}
        positions = [dict(r) for r in conn.execute("SELECT * FROM positions WHERE status = 'OPEN' ORDER BY entry_date DESC").fetchall()]
        pending = [dict(r) for r in conn.execute("SELECT * FROM pending_signals ORDER BY id DESC LIMIT 20").fetchall()]
        trades = [dict(r) for r in conn.execute("SELECT * FROM trade_history ORDER BY id DESC LIMIT 30").fetchall()]
        equity = [dict(r) for r in reversed(conn.execute("SELECT * FROM equity_snapshots ORDER BY id DESC LIMIT 120").fetchall())]
        ym = datetime.now(tz=timezone.utc).strftime("%Y-%m")
        m_eq = [dict(r) for r in conn.execute("SELECT * FROM equity_snapshots WHERE ts LIKE ? ORDER BY id ASC", (f"{ym}%",)).fetchall()]
        prev_m_eq_row = conn.execute(
            "SELECT * FROM equity_snapshots WHERE ts < ? ORDER BY ts DESC, id DESC LIMIT 1",
            (f"{ym}-01T00:00:00Z",),
        ).fetchone()
        m_trades = conn.execute("SELECT * FROM trade_history WHERE exit_date LIKE ?", (f"{ym}%",)).fetchall()
        try:
            m_fills = conn.execute("SELECT * FROM execution_fills WHERE trade_date LIKE ?", (f"{ym}%",)).fetchall()
        except sqlite3.OperationalError:
            m_fills = []
        try:
            flows = [dict(r) for r in conn.execute("SELECT * FROM capital_flows ORDER BY id DESC LIMIT 20").fetchall()]
            if m_eq and prev_m_eq_row is not None:
                m_flows = conn.execute(
                    "SELECT * FROM capital_flows WHERE ts > ? AND ts <= ? AND COALESCE(note, '') != 'BASELINE_PRE_INIT'",
                    (str(prev_m_eq_row["ts"]), str(m_eq[-1]["ts"])),
                ).fetchall()
            else:
                m_flows = conn.execute(
                    "SELECT * FROM capital_flows WHERE flow_date LIKE ? AND COALESCE(note, '') != 'BASELINE_PRE_INIT'",
                    (f"{ym}%",),
                ).fetchall()
        except sqlite3.OperationalError:
            flows, m_flows = [], []
        try:
            m_fund = conn.execute("SELECT * FROM funding_income WHERE income_date LIKE ?", (f"{ym}%",)).fetchall()
        except sqlite3.OperationalError:
            m_fund = []
        try:
            y_cols = {r["name"] for r in conn.execute("PRAGMA table_info(passive_yield)").fetchall()}
            if "matched_external_id" in y_cols:
                m_yield = conn.execute(
                    "SELECT * FROM passive_yield WHERE yield_date LIKE ? AND COALESCE(matched_external_id, '') = '' AND COALESCE(note, '') NOT IN ('BASELINE_PRE_INIT', 'ARCHIVED_PREV_EPOCH', 'RECONCILED_BY_OFFICIAL')",
                    (f"{ym}%",),
                ).fetchall()
            else:
                m_yield = conn.execute(
                    "SELECT * FROM passive_yield WHERE yield_date LIKE ? AND COALESCE(note, '') NOT IN ('BASELINE_PRE_INIT', 'ARCHIVED_PREV_EPOCH', 'RECONCILED_BY_OFFICIAL')",
                    (f"{ym}%",),
                ).fetchall()
        except sqlite3.OperationalError:
            m_yield = []
        real_fills = [r for r in m_fills if "[估算]" not in str(r["note"] or "")]
        slips = [float(r["slippage_bps"]) for r in real_fills]
        entry_slips = [
            float(r["slippage_bps"])
            for r in real_fills
            if (
                (str(r["category"] or "").upper() == "ENTRY")
                if "category" in r.keys() and str(r["category"] or "")
                else (str(r["engine"] or "").upper() != "CORE" and str(r["side"] or "").upper().startswith("OPEN"))
            )
        ]
        sl_slips = [
            float(r["slippage_bps"])
            for r in real_fills
            if (
                (str(r["category"] or "").upper() == "SL")
                if "category" in r.keys() and str(r["category"] or "")
                else (str(r["side"] or "").upper() == "SL_CLOSE" or ("止损" in str(r["note"] or "") and "跳空" not in str(r["note"] or "")))
            )
        ]
        sat_cnt_m = sum(1 for r in m_trades if str(r["engine"]).upper() != "CORE")
        core_cnt_m = len(m_trades) - sat_cnt_m
        deposit_m = sum(float(r["amount_usdt"]) for r in m_flows if float(r["amount_usdt"]) > 0)
        withdraw_m = sum(-float(r["amount_usdt"]) for r in m_flows if float(r["amount_usdt"]) < 0)
        net_flow_m = deposit_m - withdraw_m
        real_fund_m = sum(float(r["amount_usdt"]) for r in m_fund)
        passive_yield_m = sum(float(r["amount_usdt"]) for r in m_yield)
        anchor_eq = dict(prev_m_eq_row) if (m_eq and prev_m_eq_row is not None) else (m_eq[0] if m_eq else None)
        start_eq_m = float(anchor_eq["real_equity"]) if anchor_eq is not None else 0.0
        end_eq_m = float(m_eq[-1]["real_equity"]) if m_eq else 0.0
        start_nav_m = float(anchor_eq.get("nav", 1.0) or 1.0) if anchor_eq is not None else 1.0
        end_nav_m = float(m_eq[-1].get("nav", 1.0) or 1.0) if m_eq else 1.0
        twr_ret_m = ((end_nav_m / start_nav_m - 1.0) * 100.0) if (m_eq and start_nav_m > 0) else 0.0
        if m_eq and abs(start_nav_m - 1.0) < 1e-6 and abs(end_nav_m - 1.0) < 1e-6 and abs(net_flow_m) < 1e-6 and start_eq_m > 0:
            twr_ret_m = (end_eq_m / start_eq_m - 1.0) * 100.0
        start_np_m = float(anchor_eq.get("net_principal", 0.0) or 0.0) if anchor_eq is not None else 0.0
        end_np_m = float(m_eq[-1].get("net_principal", 0.0) or 0.0) if m_eq else 0.0
        eff_flow_m = (end_np_m - start_np_m) if (m_eq and start_np_m > 0 and end_np_m > 0) else net_flow_m
        if m_eq:
            strat_pnl_m = end_eq_m - start_eq_m - eff_flow_m
            pure_trading_m = strat_pnl_m - passive_yield_m
        else:
            pure_trading_m = sum(float(r["net_pnl_usdt"]) for r in m_trades) + real_fund_m
            strat_pnl_m = pure_trading_m + passive_yield_m
        monthly = {
            "year_month": ym,
            "trade_count": len(m_trades),
            "sat_trade_count": sat_cnt_m,
            "core_trade_count": core_cnt_m,
            "net_pnl_usdt": round(sum(float(r["net_pnl_usdt"]) for r in m_trades), 2),
            "cost_usdt": round(sum(float(r["fee_usdt"]) + float(r["funding_usdt"]) for r in m_trades), 2),
            "fill_count": len(real_fills),
            "avg_slippage_bps": round(sum(slips) / len(slips), 2) if slips else 0.0,
            "deposit_usdt": round(deposit_m, 2),
            "withdraw_usdt": round(withdraw_m, 2),
            "net_flow_usdt": round(net_flow_m, 2),
            "strategy_pnl_usdt": round(strat_pnl_m, 2),
            "passive_yield_usdt": round(passive_yield_m, 2),
            "pure_trading_pnl_usdt": round(pure_trading_m, 2),
            "entry_avg_slippage_bps": round(sum(entry_slips) / len(entry_slips), 2) if entry_slips else 0.0,
            "sl_avg_slippage_bps": round(sum(sl_slips) / len(sl_slips), 2) if sl_slips else 0.0,
            "twr_ret_pct": round(twr_ret_m, 2),
            "real_funding_income_usdt": round(real_fund_m, 2),
        }
        return {
            "db_ready": True,
            "state": state,
            "macro": macro,
            "positions": positions,
            "pending": pending,
            "trades": trades,
            "equity": equity,
            "flows": flows,
            "monthly": monthly,
        }
    finally:
        conn.close()


def _check_db_health(db_path: Path) -> tuple[bool, str]:
    """实查 SQLite 只读连接可用性，防止 WAL -shm 缺失时 /health 掩盖只读看板故障（L-5）。"""
    if not db_path.exists():
        return False, "db_not_found"
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=3.0)
        conn.execute("SELECT 1 FROM bot_state LIMIT 1").fetchone()
        return True, "ok"
    except Exception as exc:
        return False, str(exc)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _read_tail_logs(log_dir: Path, max_lines: int = 80) -> List[str]:
    if not log_dir.exists():
        return []
    files = sorted(
        [*log_dir.glob("sop_bot_*.log"), *log_dir.glob("sop_crypto_*.log")],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not files:
        return []
    try:
        lines = files[0].read_text(encoding="utf-8", errors="replace").splitlines()
        return lines[-max_lines:]
    except Exception:
        return []


def _trade_net_pct(t: Dict[str, Any]) -> float:
    """计算单笔平仓的真实净涨跌幅百分比（优先净盈亏/入场名义额，彻底兼容 CORE 与多空）。"""
    entry = float(t.get("entry_price", 0.0) or 0.0)
    exit_px = float(t.get("exit_price", 0.0) or 0.0)
    qty = float(t.get("qty", 0.0) or 0.0)
    net_pnl = float(t.get("net_pnl_usdt", 0.0) or 0.0)
    notional = abs(entry * qty)
    if notional > 1e-8:
        return (net_pnl / notional) * 100.0
    if entry > 1e-8:
        d = 1 if int(t.get("direction", 1) or 1) >= 0 else -1
        return d * (exit_px - entry) / entry * 100.0
    return 0.0


def _render_equity_svg(equity: List[Dict[str, Any]]) -> str:
    if len(equity) < 2:
        return '<div class="muted">暂无足够净值快照，首个收盘/巡检周期后自动绘制。</div>'
    eq_vals = [float(x["real_equity"]) for x in equity]
    nav_vals = [float(x.get("nav", 1.0) or 1.0) for x in equity]
    nav_varies = any(abs(v - 1.0) > 1e-6 for v in nav_vals)
    if nav_varies:
        vals = nav_vals
    elif eq_vals[0] > 0:
        vals = [v / eq_vals[0] for v in eq_vals]
    else:
        vals = eq_vals
    has_nav = nav_varies or (eq_vals[0] > 0)
    mn, mx = min(vals), max(vals)
    span = max(mx - mn, 1e-6)
    w, h, pad = 640, 160, 14
    pts = []
    for idx, v in enumerate(vals):
        x = pad + (w - 2 * pad) * idx / (len(vals) - 1)
        y = h - pad - (h - 2 * pad) * (v - mn) / span
        pts.append(f"{x:.1f},{y:.1f}")
    lbl = (
        f"策略单位净值 NAV 最高 {mx:.4f} | 最低 {mn:.4f} | 最新 {vals[-1]:.4f}（总资产 {eq_vals[-1]:.2f}U）"
        if has_nav
        else f"最高 {mx:.2f}U | 最低 {mn:.2f}U | 最新 {vals[-1]:.2f}U"
    )
    return (
        f'<svg viewBox="0 0 {w} {h}" style="width:100%;height:160px;background:#0f172a;border-radius:8px">'
        f'<polyline fill="none" stroke="#22c55e" stroke-width="2.2" points="{" ".join(pts)}" />'
        f'<text x="12" y="18" fill="#94a3b8" font-size="11">{lbl}</text>'
        f"</svg>"
    )


def render_dashboard_html(overview: Dict[str, Any], logs: List[str]) -> str:
    st = overview.get("state", {})
    macro = overview.get("macro", {})
    paused = st.get("paused", "0") == "1"
    eq_list = overview.get("equity", [])
    latest_eq = eq_list[-1] if eq_list else {}
    monthly = overview.get("monthly", {})

    pos_list = overview.get("positions", [])
    sat_cnt = sum(1 for p in pos_list if str(p.get("engine", "")) != "CORE")
    core_list = [p for p in pos_list if str(p.get("engine", "")) == "CORE"]
    core_lbl = f"底仓 {core_list[0]['symbol']} ({float(core_list[0]['qty']):.2f}股)" if core_list else "底仓空仓"

    pos_row_parts: List[str] = []
    for p in pos_list:
        is_core = str(p.get("engine", "")) == "CORE"
        d_val = int(p.get("direction", 1) or 1)
        dir_badge = "" if is_core else (" 多" if d_val >= 0 else " 空")
        sl_txt = "宏观三态盾" if is_core else f"{float(p['cur_sl']):.2f}"
        tp_txt = "核卫扫入" if is_core else (f"{float(p['tp_price']):.2f}" if p.get("tp_price") is not None else "追踪")
        pos_row_parts.append(
            f"<tr><td>{html.escape(str(p['symbol']))}</td><td>{html.escape(str(p['cn_name']))}</td>"
            f"<td>{html.escape(str(p['engine']))}{dir_badge}</td><td>{float(p['qty']):.4f}</td>"
            f"<td>{float(p['entry_price']):.2f}</td><td>{sl_txt}</td>"
            f"<td>{tp_txt}</td><td>{int(p['hold_days'])}天</td></tr>"
        )
    pos_rows = "".join(pos_row_parts) or '<tr><td colspan="8" class="muted">当前空仓</td></tr>'

    pend_rows = "".join(
        f"<tr><td>#{p['id']}</td><td>{html.escape(str(p['exec_date']))}</td><td>{html.escape(str(p['symbol']))}</td>"
        f"<td>{html.escape(str(p['engine']))}</td><td>{float(p['signal_close']):.2f}</td>"
        f"<td>{float(p['initial_sl']):.2f}</td><td>{html.escape(str(p['status']))} / {html.escape(str(p['approval_status']))}</td></tr>"
        for p in overview.get("pending", [])
    ) or '<tr><td colspan="7" class="muted">暂无待开仓信号</td></tr>'

    trade_row_parts: List[str] = []
    for t in overview.get("trades", []):
        pct = _trade_net_pct(t)
        net_u = float(t.get("net_pnl_usdt", 0.0) or 0.0)
        is_win = net_u >= 0 if abs(net_u) > 1e-8 else (pct >= 0)
        col = "#22c55e" if is_win else "#ef4444"
        trade_row_parts.append(
            f"<tr><td>{html.escape(str(t['exit_date']))}</td><td>{html.escape(str(t['symbol']))}</td>"
            f"<td>{html.escape(str(t['engine']))}</td><td>{float(t['entry_price']):.2f} → {float(t['exit_price']):.2f}</td>"
            f"<td style='color:{col}'>{pct:+.2f}% ({net_u:+.2f}U)</td>"
            f"<td>{html.escape(str(t['exit_reason']))}</td></tr>"
        )
    trade_rows = "".join(trade_row_parts) or '<tr><td colspan="6" class="muted">暂无历史成交</td></tr>'

    flow_rows = "".join(
        f"<tr><td>{html.escape(str(fl['flow_date']))}</td>"
        f"<td style='color:{'#22c55e' if float(fl['amount_usdt']) >= 0 else '#f59e0b'}'>{'转入' if float(fl['amount_usdt']) >= 0 else '转出'}</td>"
        f"<td>{float(fl['amount_usdt']):+.2f} {html.escape(str(fl.get('asset', 'USDT')))}</td>"
        f"<td>{html.escape(str(fl.get('source', '-')))}</td>"
        f"<td>{float(fl.get('nav_before', 1.0)):.4f}</td>"
        f"<td>{float(fl.get('equity_after', 0.0)):.2f}U</td>"
        f"<td>{html.escape(str(fl.get('note', '')))}</td></tr>"
        for fl in overview.get("flows", [])
    ) or '<tr><td colspan="7" class="muted">暂无外部资金转入/转出记录</td></tr>'

    cur_nav = float(latest_eq.get("nav", 1.0) or 1.0)
    net_principal = float(st.get("nav_net_principal") or latest_eq.get("net_principal") or 0.0)
    log_txt = html.escape("\n".join(logs)) if logs else "暂无运行日志"
    dash_title = os.getenv("DASHBOARD_TITLE", "🛡️ SOP_US_v4 核卫全自动版（B 1.5% 档）只读监控看板")
    run_mode = str(st.get("runtime_mode") or os.getenv("SOP_RUN_MODE") or "paper").upper()
    mode_badge_color = "#dc2626" if run_mode == "LIVE" else ("#d97706" if run_mode == "SEMI_AUTO" else "#0284c7")
    mode_badge_txt = "🔴 LIVE 实盘" if run_mode == "LIVE" else ("🟠 SEMI_AUTO 半自动" if run_mode == "SEMI_AUTO" else "🔵 PAPER 模拟盘")
    max_slots_str = str(st.get("max_slots") or os.getenv("MAX_SLOTS") or "4")

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(dash_title)}</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#0b1120;color:#e2e8f0;margin:0;padding:16px}}
.wrap{{max-width:1100px;margin:0 auto}} .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin-bottom:16px}}
.card{{background:#111827;border:1px solid #1f2937;border-radius:10px;padding:14px}}
.kpi{{font-size:22px;font-weight:700;margin-top:4px}} .muted{{color:#94a3b8;font-size:13px}}
.badge{{display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:700;color:#fff;margin-left:10px;vertical-align:middle}}
h2{{font-size:16px;margin:18px 0 8px;color:#38bdf8}} table{{width:100%;border-collapse:collapse;font-size:13px;background:#111827;border-radius:8px;overflow:hidden}}
th,td{{padding:8px 10px;border-bottom:1px solid #1f2937;text-align:left}} th{{background:#1e293b;color:#cbd5e1}}
pre{{background:#0f172a;padding:12px;border-radius:8px;overflow:auto;max-height:260px;font-size:12px;color:#cbd5e1}}
</style></head><body><div class="wrap">
<h1 style="font-size:20px;margin:0 0 12px">{html.escape(dash_title)}<span class="badge" style="background:{mode_badge_color}">{mode_badge_txt}</span></h1>
<div class="grid">
  <div class="card"><div class="muted">系统状态</div><div class="kpi">{'🛑 已暂停' if paused else '🟢 运行中'}</div><div class="muted">模式: {html.escape(run_mode)} · 只读隔离</div></div>
  <div class="card"><div class="muted">账户总资产 / 策略净值</div><div class="kpi">{float(latest_eq.get('real_equity', 0.0)):.2f} U</div><div class="muted">NAV {cur_nav:.4f} | 真实回撤 {float(latest_eq.get('dd_pct', 0.0)):.2f}% | 杠杆 {float(latest_eq.get('leverage', 0.0)):.2f}x</div></div>
  <div class="card"><div class="muted">大盘四态宏观</div><div class="kpi" style="font-size:16px">{html.escape(str(macro.get('regime_text', '待收盘更新')))}</div><div class="muted">QQQ={html.escape(str(macro.get('qqq_close', '-')))} | VIX={html.escape(str(macro.get('vix_close', '-')))}</div></div>
  <div class="card"><div class="muted">持仓槽位</div><div class="kpi">卫星 {sat_cnt} / {html.escape(max_slots_str)} 槽</div><div class="muted">{html.escape(core_lbl)} | 收盘: {html.escape(str(st.get('last_post_close_date', '-')))}</div></div>
  <div class="card"><div class="muted">本月归因 ({html.escape(str(monthly.get('year_month', '-')))})</div><div class="kpi">{float(monthly.get('strategy_pnl_usdt', monthly.get('net_pnl_usdt', 0.0))):+.2f} U ({float(monthly.get('twr_ret_pct', 0.0)):+.2f}%)</div><div class="muted">纯交易 {float(monthly.get('pure_trading_pnl_usdt', monthly.get('strategy_pnl_usdt', 0.0))):+.2f}U | 生息 {float(monthly.get('passive_yield_usdt', 0.0)):+.2f}U | 净转入 {float(monthly.get('net_flow_usdt', 0.0)):+.2f}U</div><div class="muted">累计本金 {net_principal:.0f}U | 费 {float(monthly.get('cost_usdt', 0.0)):.2f}U | 滑点均 {float(monthly.get('avg_slippage_bps', 0.0)):+.1f} / 开 {float(monthly.get('entry_avg_slippage_bps', 0.0)):+.1f} / 损 {float(monthly.get('sl_avg_slippage_bps', 0.0)):+.1f}bps</div></div>
</div>
<h2>策略单位净值曲线（已剔除出入金干扰）</h2><div class="card">{_render_equity_svg(eq_list)}</div>
<h2>当前持仓与止损挂单</h2><table><thead><tr><th>标的</th><th>名称</th><th>引擎</th><th>数量</th><th>均价</th><th>当前止损</th><th>止盈</th><th>持仓</th></tr></thead><tbody>{pos_rows}</tbody></table>
<h2>待执行开仓队列</h2><table><thead><tr><th>ID</th><th>执行日</th><th>标的</th><th>引擎</th><th>信号收盘</th><th>初始止损</th><th>状态/审批</th></tr></thead><tbody>{pend_rows}</tbody></table>
<h2>最近历史成交</h2><table><thead><tr><th>平仓日</th><th>标的</th><th>引擎</th><th>进出价</th><th>净盈亏 (%)</th><th>原因</th></tr></thead><tbody>{trade_rows}</tbody></table>
<h2>外部资金转入 / 转出流水（最新 20 笔）</h2><table><thead><tr><th>日期</th><th>方向</th><th>金额</th><th>来源</th><th>变动前NAV</th><th>变动后净值</th><th>备注</th></tr></thead><tbody>{flow_rows}</tbody></table>
<h2>运行日志（最新 80 行）</h2><pre>{log_txt}</pre>
</div></body></html>"""


def create_dashboard_server(
    host: str,
    port: int,
    db_path: str,
    log_dir: str,
    username: str,
    password: str,
) -> ThreadingHTTPServer:
    if not password or len(password.strip()) < 6 or password.strip() == "请改为至少12位强密码":
        raise ValueError("安全红线：WEB_DASHBOARD_PASS 未设置、仍为默认占位符或长度不足 6 位，拒绝启动监控看板")

    db_p = Path(db_path)
    log_p = Path(log_dir)

    class Handler(BaseHTTPRequestHandler):
        def _is_authorized(self) -> bool:
            auth = self.headers.get("Authorization", "")
            if not auth.startswith("Basic "):
                return False
            try:
                raw = base64.b64decode(auth[6:].strip()).decode("utf-8")
                u, p = raw.split(":", 1)
                return secrets.compare_digest(u, username) and secrets.compare_digest(p, password)
            except Exception:
                return False

        def _require_auth(self) -> None:
            self.send_response(HTTPStatus.UNAUTHORIZED)
            self.send_header("WWW-Authenticate", 'Basic realm="SOP_US_v4 Monitor"')
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Unauthorized")

        def do_GET(self) -> None:
            if self.path == "/health":
                ok_db, db_msg = _check_db_health(db_p)
                if ok_db:
                    body = b'{"ok":true,"readonly":true,"db":"ok"}'
                    self.send_response(HTTPStatus.OK)
                else:
                    body = json.dumps({"ok": False, "readonly": True, "db_error": db_msg}, ensure_ascii=False).encode("utf-8")
                    self.send_response(HTTPStatus.SERVICE_UNAVAILABLE)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)
                return

            if not self._is_authorized():
                self._require_auth()
                return

            if self.path == "/api/overview":
                try:
                    ov = _read_db_overview(db_p)
                except sqlite3.OperationalError as exc:
                    body = json.dumps({"ok": False, "db_ready": False, "error": str(exc)}, ensure_ascii=False).encode("utf-8")
                    self.send_response(HTTPStatus.SERVICE_UNAVAILABLE)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = json.dumps(ov, ensure_ascii=False).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path in ("/", "/index.html"):
                try:
                    ov = _read_db_overview(db_p)
                except sqlite3.OperationalError as exc:
                    err_html = (
                        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
                        "<title>看板恢复中</title></head>"
                        "<body style='background:#0b1120;color:#e2e8f0;font-family:sans-serif;padding:32px'>"
                        "<h2>⏳ 只读监控看板数据库恢复中（503）</h2>"
                        f"<p style='color:#94a3b8'>SQLite WAL 正在同步，请几秒后刷新页面：{html.escape(str(exc))}</p>"
                        "</body></html>"
                    ).encode("utf-8")
                    self.send_response(HTTPStatus.SERVICE_UNAVAILABLE)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(err_html)
                    return
                logs = _read_tail_logs(log_p)
                body = render_dashboard_html(ov, logs).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)
                return

            self.send_response(HTTPStatus.NOT_FOUND)
            self.end_headers()

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    host = os.getenv("WEB_DASHBOARD_HOST", "0.0.0.0")
    port = int(os.getenv("WEB_DASHBOARD_PORT", "8080"))
    db_path = os.getenv("SOP_DB_PATH", "bot/data/sop_bot.db")
    log_dir = os.getenv("SOP_LOG_DIR", "bot/logs")
    user = os.getenv("WEB_DASHBOARD_USER", "admin")
    pwd = os.getenv("WEB_DASHBOARD_PASS", "")
    srv = create_dashboard_server(host, port, db_path, log_dir, user, pwd)
    print(f"SOP_US_v4 只读监控看板已启动: http://{host}:{port} (只读模式)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
