"""SOP 季度观察池只读筛选、量化体检与态势感知辅助程序。

严格只读原则：
1. 仅读取行情、币安公开规则、只读 SQLite 持仓状态与态势感知配置文件；
2. 绝不自动修改 `universe_34.yaml`、`crypto_universe_6.yaml` 或任何交易状态库；
3. 态势感知（财报/时政/热点）仅作软参考加减分（封顶 ±10 分），绝不覆盖量化硬淘汰红线。

常用命令:
  python -m bot.tools.universe_screener --source offline --out docs/reports/universe_review.md
  python -m bot.tools.universe_screener --source live --us-db bot/data/sop_bot.db --notify
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import html
import io
import json
import logging
import math
import os
import sqlite3
import statistics
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
import yaml

from bot.core.indicators import align_by_date, calc_atr, calc_ema
from bot.core.models import Bar, SymbolConfig
from bot.core.strategy_crypto_v7 import Bar4H, aggregate_utc_daily
from bot.data.calendar_us import is_nyse_early_close, is_nyse_trading_day, now_et
from bot.data.market_data import MarketDataFetcher, load_local_csv_bars
from bot.exchange.binance_equity_probe import BinanceEquityProbe
from bot.notify.telegram_bot import TelegramNotifier

ROOT_DIR = Path(__file__).resolve().parents[2]
BOT_DIR = ROOT_DIR / "bot"

logger = logging.getLogger("sop.universe_screener")

SECTOR_MAP: Dict[str, str] = {
    "NVDA": "半导体与AI算力",
    "AVGO": "半导体与AI算力",
    "TSM": "半导体与AI算力",
    "AMD": "半导体与AI算力",
    "QCOM": "半导体与AI算力",
    "INTC": "半导体与AI算力",
    "ARM": "半导体与AI算力",
    "MU": "半导体与AI算力",
    "MRVL": "半导体与AI算力",
    "DELL": "半导体与AI算力",
    "ANET": "半导体与AI算力",
    "VRT": "半导体与AI算力",
    "ASML": "半导体与AI算力",
    "AMAT": "半导体与AI算力",
    "KLAC": "半导体与AI算力",
    "LRCX": "半导体与AI算力",
    "AAPL": "大型科技与云计算",
    "MSFT": "大型科技与云计算",
    "AMZN": "大型科技与云计算",
    "GOOGL": "大型科技与云计算",
    "META": "大型科技与云计算",
    "ORCL": "大型科技与云计算",
    "IBM": "大型科技与云计算",
    "ACN": "大型科技与云计算",
    "PLTR": "软件与网络安全",
    "CRWD": "软件与网络安全",
    "PANW": "软件与网络安全",
    "NET": "软件与网络安全",
    "NOW": "软件与网络安全",
    "SNOW": "软件与网络安全",
    "DDOG": "软件与网络安全",
    "ADBE": "软件与网络安全",
    "CRM": "软件与网络安全",
    "APP": "软件与网络安全",
    "TSLA": "消费与零售",
    "BABA": "消费与零售",
    "WMT": "消费与零售",
    "COST": "消费与零售",
    "PDD": "消费与零售",
    "CCL": "消费与零售",
    "UBER": "消费与零售",
    "SHOP": "消费与零售",
    "NKE": "消费与零售",
    "HD": "消费与零售",
    "MCD": "消费与零售",
    "SBUX": "消费与零售",
    "NFLX": "通信与媒体",
    "SPOT": "通信与媒体",
    "DIS": "通信与媒体",
    "LLY": "医药与医疗",
    "MRNA": "医药与医疗",
    "UNH": "医药与医疗",
    "NVO": "医药与医疗",
    "JNJ": "医药与医疗",
    "ABBV": "医药与医疗",
    "MRK": "医药与医疗",
    "REGN": "医药与医疗",
    "JPM": "金融与投行",
    "GS": "金融与投行",
    "BRK-B": "金融与投行",
    "RKT": "金融与投行",
    "V": "金融与投行",
    "MA": "金融与投行",
    "COIN": "金融与投行",
    "HOOD": "金融与投行",
    "MSTR": "金融与投行",
    "XOM": "工业与能源电力",
    "CAT": "工业与能源电力",
    "CEG": "工业与能源电力",
    "VST": "工业与能源电力",
    "GEV": "工业与能源电力",
    "LMT": "工业与能源电力",
    "RTX": "工业与能源电力",
    "BA": "工业与能源电力",
    "QQQ": "正向指数ETF",
    "SPY": "正向指数ETF",
    "IWM": "正向指数ETF",
    "SMH": "正向指数ETF",
    "SOXL": "正向指数ETF",
    "TQQQ": "正向指数ETF",
}

EXCLUDED_NEW_TICKERS: Set[str] = {
    "QQQ", "SPY", "IWM", "SMH", "SOXL", "TQQQ", "SQQQ", "SOXS",
    "GLD", "SLV", "IAU", "GDX", "TLT", "BIL", "SHV", "SGOV", "BOXX",
    "VOO", "VTI", "IVV", "ARKK", "DIA", "XLF", "XLK", "XLE", "XLV",
    "XLI", "XLY", "XLP", "XLU", "XLB", "XLRE", "XLC", "UVXY", "VXX",
    "SPXS", "SPXU", "QID", "PSQ", "SDOW",
}

GICS_TO_CN_SECTOR: Dict[str, str] = {
    "Information Technology": "大型科技与云计算",
    "Communication Services": "通信与媒体",
    "Consumer Discretionary": "消费与零售",
    "Consumer Staples": "消费与零售",
    "Financials": "金融与投行",
    "Health Care": "医药与医疗",
    "Industrials": "工业与能源电力",
    "Energy": "工业与能源电力",
    "Utilities": "工业与能源电力",
    "Materials": "工业与能源电力",
    "Real Estate": "金融与投行",
}

NASDAQ100_EXTRA: List[Tuple[str, str, str]] = [
    ("ARM", "Arm控股", "半导体与AI算力"),
    ("MRVL", "迈威尔科技", "半导体与AI算力"),
    ("ASML", "阿斯麦", "半导体与AI算力"),
    ("PDD", "拼多多", "消费与零售"),
    ("MELI", "美客多", "消费与零售"),
    ("MSTR", "MicroStrategy", "金融与投行"),
    ("APP", "AppLovin", "软件与网络安全"),
    ("COIN", "Coinbase", "金融与投行"),
    ("HOOD", "Robinhood", "金融与投行"),
    ("CEG", "Constellation能源", "工业与能源电力"),
    ("VRT", "Vertiv", "半导体与AI算力"),
    ("GEV", "GE Vernova", "工业与能源电力"),
    ("NET", "Cloudflare", "软件与网络安全"),
    ("SNOW", "Snowflake", "软件与网络安全"),
    ("DDOG", "Datadog", "软件与网络安全"),
    ("SHOP", "Shopify", "软件与网络安全"),
    ("SPOT", "Spotify", "通信与媒体"),
]


@dataclass
class UsScreenRow:
    symbol: str
    yahoo: str
    cn_name: str
    category: str
    sector: str
    in_pool: bool
    is_held: bool
    last_date: str
    last_close: float
    atr_pct_now: float
    atr_pct_med63: float
    atr_pct_med126: float
    rs63_excess: float
    rs126_excess: float
    above_ema100: bool
    above_ema200: bool
    pct_from_ema200: float
    below_ema200_ratio_126: float
    avg_dollar_vol_20d_m: float
    quant_score: float
    awareness_delta: float
    final_score: float
    verdict: str
    reasons: List[str] = field(default_factory=list)
    awareness_tags: List[str] = field(default_factory=list)
    awareness_note: str = ""
    binance_online: Optional[bool] = None
    binance_vol_24h_m: Optional[float] = None
    binance_spread_pct: Optional[float] = None
    smoothness_pct: float = 0.0
    er63: float = 0.0
    r2_63: float = 0.0
    med_dollar_vol_126d_m: float = 0.0
    s7_quant_score: float = 0.0
    s7_rank: int = 0
    buffer_status: str = ""
    rev_growth_yoy_pct: Optional[float] = None
    eps_growth_yoy_pct: Optional[float] = None
    gross_margin_pct: Optional[float] = None
    fcf_positive: Optional[bool] = None
    fundamental_delta: float = 0.0
    fundamental_tag: str = ""


@dataclass
class CryptoScreenRow:
    symbol: str
    cn_name: str
    in_pool: bool
    last_date: str
    last_close: float
    atr_pct_med63: float
    rs63_vs_btc: float
    rs126_vs_btc: float
    above_ema200: bool
    vol_24h_m: Optional[float]
    spread_pct: Optional[float]
    verdict: str
    note: str = ""


def infer_sector(yahoo_ticker: str, category: str = "", explicit_sector: str = "") -> str:
    if explicit_sector:
        return explicit_sector
    if category == "etf_pos":
        return "正向指数ETF"
    return SECTOR_MAP.get(yahoo_ticker.strip().upper(), "其他")


def read_open_position_symbols(db_path: Optional[str]) -> Set[str]:
    """以严格只读 URI 打开本地状态库，获取当前持仓标的代码集合。"""
    if not db_path:
        return set()
    p = Path(db_path)
    if not p.exists() or not p.is_file():
        return set()
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=5.0)
        rows = conn.execute("SELECT symbol FROM positions WHERE status = 'OPEN'").fetchall()
        return {str(r[0]).strip().upper() for r in rows if r and r[0]}
    except Exception as exc:
        logger.warning("只读读取持仓锁失败(%s): %s", db_path, exc)
        return set()
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception as exc:
                logger.debug("关闭只读连接异常: %s", exc)


def load_awareness_config(path: Optional[Path]) -> Dict[str, Any]:
    if path is None or not path.exists():
        return {
            "review_quarter": datetime.now(timezone.utc).strftime("%Y-Q") + str((datetime.now(timezone.utc).month - 1) // 3 + 1),
            "max_quarterly_swaps": 5,
            "max_sector_weight_pct": 35.0,
            "themes": [],
            "stock_notes": {},
            "extra_us_candidates": [],
        }
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return {
        "review_quarter": str(data.get("review_quarter", "季度复盘")),
        "max_quarterly_swaps": int(data.get("max_quarterly_swaps", 5)),
        "max_sector_weight_pct": float(data.get("max_sector_weight_pct", 35.0)),
        "themes": list(data.get("themes") or []),
        "stock_notes": dict(data.get("stock_notes") or {}),
        "extra_us_candidates": list(data.get("extra_us_candidates") or []),
    }


def _compute_awareness(yahoo: str, awareness_cfg: Dict[str, Any]) -> Tuple[float, List[str], str]:
    tk = yahoo.strip().upper()
    delta = 0.0
    tags: List[str] = []
    notes: List[str] = []

    for th in awareness_cfg.get("themes", []):
        tickers = {str(x).strip().upper() for x in (th.get("tickers") or [])}
        if tk in tickers:
            d = max(-6.0, min(6.0, float(th.get("score_delta", 0.0) or 0.0)))
            delta += d
            stance = str(th.get("stance", "中性"))
            name = str(th.get("name", "主题"))
            tags.append(f"{stance}:{name}")
            if th.get("note"):
                notes.append(str(th["note"]))

    s_note = (awareness_cfg.get("stock_notes") or {}).get(tk)
    if isinstance(s_note, dict):
        d = max(-6.0, min(6.0, float(s_note.get("score_delta", 0.0) or 0.0)))
        delta += d
        et = str(s_note.get("earnings_trend", "")).strip()
        pr = str(s_note.get("policy_risk", "")).strip()
        if et:
            tags.append(f"财报:{et}")
        if pr and pr != "低":
            tags.append(f"政策风险:{pr}")
        if s_note.get("note"):
            notes.append(str(s_note["note"]))

    clamped = max(-10.0, min(10.0, delta))
    return round(clamped, 1), tags, "；".join(notes[:2])


def calc_trend_smoothness(closes: List[float], window: int = 63) -> Tuple[float, float, float]:
    """计算近 window 日趋势平滑度（0-100），结合考夫曼上涨效率比 ER63 与对数线性回归 R²。"""
    if len(closes) <= window or window < 10:
        return 0.0, 0.0, 0.0
    seg = closes[-(window + 1):]
    if any(x <= 0 for x in seg):
        return 0.0, 0.0, 0.0

    # 1) 考夫曼趋势效率比 ER（仅上涨时有效）
    net = seg[-1] - seg[0]
    path = sum(abs(seg[k] - seg[k - 1]) for k in range(1, len(seg)))
    er_up = (net / path) if (net > 0 and path > 1e-12) else 0.0

    # 2) 对数价格线性回归 R²（仅斜率向上时有效）
    n = len(seg)
    xs = list(range(n))
    ys = [math.log(x) for x in seg]
    mx = (n - 1) / 2.0
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx > 1e-12 and syy > 1e-12 and sxy > 0:
        r2_up = min(1.0, max(0.0, (sxy * sxy) / (sxx * syy)))
    else:
        r2_up = 0.0

    er_norm = min(1.0, max(0.0, er_up / 0.40))
    smooth_pct = round((0.5 * er_norm + 0.5 * r2_up) * 100.0, 1)
    return smooth_pct, round(er_up, 3), round(r2_up, 3)


def evaluate_us_symbol(
    symbol: str,
    yahoo: str,
    cn_name: str,
    category: str,
    sector: str,
    in_pool: bool,
    is_held: bool,
    bars: List[Bar],
    spy_bars: List[Bar],
    awareness_cfg: Dict[str, Any],
    binance_online: Optional[bool] = None,
    binance_vol_24h_m: Optional[float] = None,
    binance_spread_pct: Optional[float] = None,
) -> Optional[UsScreenRow]:
    """对单只美股进行 0-100 量化体检并叠加封顶 ±10 分态势感知参考分。"""
    if len(bars) < 210 or len(spy_bars) < 130:
        return None

    closes = [b.close for b in bars]
    ema100 = calc_ema(closes, 100)
    ema200 = calc_ema(closes, 200)
    atr14 = calc_atr(bars, 14)

    spy_closes = [b.close for b in spy_bars]
    spy_r63_raw = [
        (spy_closes[i] / spy_closes[i - 63] - 1.0) if (i >= 63 and spy_closes[i - 63] > 0) else math.nan
        for i in range(len(spy_closes))
    ]
    spy_r126_raw = [
        (spy_closes[i] / spy_closes[i - 126] - 1.0) if (i >= 126 and spy_closes[i - 126] > 0) else math.nan
        for i in range(len(spy_closes))
    ]
    spy_r63_aligned = align_by_date(bars, spy_bars, spy_r63_raw)
    spy_r126_aligned = align_by_date(bars, spy_bars, spy_r126_raw)

    i = len(bars) - 1
    b = bars[i]
    if b.close <= 0 or math.isnan(ema200[i]) or math.isnan(atr14[i]):
        return None

    atr_pcts = [
        (atr14[k] / bars[k].close * 100.0)
        for k in range(max(0, i - 125), i + 1)
        if not math.isnan(atr14[k]) and bars[k].close > 0
    ]
    atr_pct_now = atr14[i] / b.close * 100.0
    atr_pct_med63 = statistics.median(atr_pcts[-63:]) if atr_pcts else atr_pct_now
    atr_pct_med126 = statistics.median(atr_pcts) if atr_pcts else atr_pct_now

    my_r63 = (closes[i] / closes[i - 63] - 1.0) if (i >= 63 and closes[i - 63] > 0) else 0.0
    my_r126 = (closes[i] / closes[i - 126] - 1.0) if (i >= 126 and closes[i - 126] > 0) else 0.0
    sp63 = spy_r63_aligned[i] if not math.isnan(spy_r63_aligned[i]) else 0.0
    sp126 = spy_r126_aligned[i] if not math.isnan(spy_r126_aligned[i]) else 0.0
    rs63_ex = (my_r63 - sp63) * 100.0
    rs126_ex = (my_r126 - sp126) * 100.0

    above_e100 = (not math.isnan(ema100[i])) and (b.close > ema100[i])
    above_e200 = b.close > ema200[i]
    pct_from_e200 = (b.close / ema200[i] - 1.0) * 100.0 if ema200[i] > 0 else 0.0

    w126_start = max(0, i - 125)
    valid_e200 = [k for k in range(w126_start, i + 1) if not math.isnan(ema200[k])]
    below_cnt = sum(1 for k in valid_e200 if bars[k].close < ema200[k])
    below_ratio = below_cnt / max(1, len(valid_e200))

    dv20 = sum(bars[k].close * bars[k].volume for k in range(max(0, i - 19), i + 1)) / min(20, i + 1) / 1e6
    dvs_126 = [
        bars[k].close * bars[k].volume / 1e6
        for k in range(max(0, i - 125), i + 1)
        if bars[k].close > 0 and bars[k].volume > 0
    ]
    med_dv126 = statistics.median(dvs_126) if dvs_126 else dv20

    # 1) 波动率护城河适配分 (0-25): 甜点区 2.5% ~ 6.5%
    if 2.5 <= atr_pct_med63 <= 6.5:
        vol_score = 25.0
    elif 2.0 <= atr_pct_med63 < 2.5:
        vol_score = 10.0 + (atr_pct_med63 - 2.0) / 0.5 * 11.0
    elif atr_pct_med63 < 2.0:
        vol_score = max(0.0, atr_pct_med63 / 2.0 * 7.0)
    else:
        vol_score = max(15.0, 25.0 - (atr_pct_med63 - 6.5) * 1.8)

    # 2) 相对强度分 (0-30): RS63 (0-18) + RS126 (0-12)
    rs63_clamped = max(-30.0, min(40.0, rs63_ex))
    rs63_score = (rs63_clamped + 30.0) / 70.0 * 18.0
    rs126_clamped = max(-40.0, min(60.0, rs126_ex))
    rs126_score = (rs126_clamped + 40.0) / 100.0 * 12.0

    # 3) 中长期趋势结构分 (0-18)
    trend_score = (7.0 if above_e200 else 0.0) + (4.0 if above_e100 else 0.0) + 7.0 * (1.0 - below_ratio)

    # 4) 趋势平滑度分 (0-15): 优先挑丝滑慢牛，避开反复插针锯齿票
    smooth_pct, er63_val, r2_63_val = calc_trend_smoothness(closes, window=63)
    smooth_score = smooth_pct / 100.0 * 15.0

    # 5) 流动性分 (0-12)
    liq_score = min(12.0, max(0.0, dv20 / 500.0 * 12.0))
    if binance_online is False:
        liq_score = 0.0
    elif binance_vol_24h_m is not None and binance_vol_24h_m < 5.0:
        liq_score = min(liq_score, 3.0)
    if binance_spread_pct is not None and binance_spread_pct > 0.25:
        liq_score = max(0.0, liq_score - 4.0)

    quant_score = round(min(100.0, vol_score + rs63_score + rs126_score + trend_score + smooth_score + liq_score), 1)
    aw_delta, aw_tags, aw_note = _compute_awareness(yahoo, awareness_cfg)
    final_score = round(max(0.0, min(100.0, quant_score + aw_delta)), 1)

    reasons: List[str] = []
    if symbol.upper() == "QQQUSDT":
        verdict = "🏛️ 核卫底仓（永久保留）"
        reasons.append("宏观三态动态底仓锚")
    elif category == "etf_pos":
        verdict = "⚪ 正向ETF（现网引擎B/C已关·仅观察）"
        reasons.append("现网 B 1.5% 已关闭引擎 B/C")
    elif in_pool:
        hard_elim = False
        if binance_online is False:
            hard_elim = True
            reasons.append("币安现货未上架或暂停交易")
        if binance_vol_24h_m is not None and binance_vol_24h_m < 3.0:
            hard_elim = True
            reasons.append(f"币安24H成交额过低({binance_vol_24h_m:.1f}M < 3M)")
        if atr_pct_med126 < 2.0:
            hard_elim = True
            reasons.append(f"连续2季低波僵尸(126日ATR%={atr_pct_med126:.2f}% < 2.0%)")
        if below_ratio >= 0.70 and rs126_ex < -15.0:
            hard_elim = True
            reasons.append(f"长期弱势熊途(EMA200下方占比{below_ratio*100:.0f}%且RS126={rs126_ex:+.1f}%)")

        if hard_elim:
            verdict = "🔴 建议淘汰"
        else:
            yellow = False
            if atr_pct_med63 < 2.5:
                yellow = True
                reasons.append(f"近1季波动低于门槛(63日ATR%={atr_pct_med63:.2f}% < 2.5%)")
            if not above_e200:
                yellow = True
                reasons.append("收盘位于EMA200下方")
            if rs63_ex < -10.0:
                yellow = True
                reasons.append(f"近63日跑输SPY较深({rs63_ex:+.1f}%)")
            if binance_spread_pct is not None and binance_spread_pct > 0.25:
                yellow = True
                reasons.append(f"币安点差偏宽({binance_spread_pct:.2f}% > 0.25%)")
            verdict = "🟡 黄牌观察" if yellow else "🟢 核心保留"
            if not reasons:
                reasons.append("高弹性且趋势跑赢基准")
    else:
        quant_qual = (
            atr_pct_med63 >= 2.5
            and above_e200
            and rs63_ex > 0.0
            and rs126_ex > 0.0
            and dv20 >= 100.0
        )
        bn_ok = (
            (binance_online is not False)
            and (binance_vol_24h_m is None or binance_vol_24h_m >= 5.0)
            and (binance_spread_pct is None or binance_spread_pct <= 0.25)
        )
        if quant_qual and (binance_online is False):
            verdict = "🔭 全盘强势（币安暂未上架）"
            reasons.append(f"全盘量化达标(ATR%={atr_pct_med63:.2f}% · RS63={rs63_ex:+.1f}%)，待币安上架")
            if smooth_pct < 35.0:
                reasons.append(f"⚠️ 趋势偏锯齿(平滑度{smooth_pct:.0f})")
        elif quant_qual and bn_ok:
            verdict = "🌟 建议纳入候选"
            reasons.append(f"满足ATR%={atr_pct_med63:.2f}%且RS63={rs63_ex:+.1f}%/RS126={rs126_ex:+.1f}%双强")
            if smooth_pct < 35.0:
                reasons.append(f"⚠️ 趋势偏锯齿(平滑度{smooth_pct:.0f})")
        else:
            verdict = "⚪ 暂不纳入"
            if atr_pct_med63 < 2.5:
                reasons.append(f"ATR%={atr_pct_med63:.2f}%<2.5%")
            if not above_e200:
                reasons.append("未站上EMA200")
            if rs63_ex <= 0.0 or rs126_ex <= 0.0:
                reasons.append("相对SPY强度不足")

    if is_held and verdict == "🔴 建议淘汰":
        reasons.insert(0, "🔒 持仓保护(仅禁开新仓，待追踪止损离场后再移出)")

    return UsScreenRow(
        symbol=symbol,
        yahoo=yahoo,
        cn_name=cn_name,
        category=category,
        sector=sector,
        in_pool=in_pool,
        is_held=is_held,
        last_date=b.date_str,
        last_close=round(b.close, 2),
        atr_pct_now=round(atr_pct_now, 2),
        atr_pct_med63=round(atr_pct_med63, 2),
        atr_pct_med126=round(atr_pct_med126, 2),
        rs63_excess=round(rs63_ex, 1),
        rs126_excess=round(rs126_ex, 1),
        above_ema100=above_e100,
        above_ema200=above_e200,
        pct_from_ema200=round(pct_from_e200, 1),
        below_ema200_ratio_126=round(below_ratio, 2),
        avg_dollar_vol_20d_m=round(dv20, 1),
        quant_score=quant_score,
        awareness_delta=aw_delta,
        final_score=final_score,
        verdict=verdict,
        reasons=reasons,
        awareness_tags=aw_tags,
        awareness_note=aw_note,
        binance_online=binance_online,
        binance_vol_24h_m=round(binance_vol_24h_m, 2) if binance_vol_24h_m is not None else None,
        binance_spread_pct=round(binance_spread_pct, 3) if binance_spread_pct is not None else None,
        smoothness_pct=smooth_pct,
        er63=er63_val,
        r2_63=r2_63_val,
        med_dollar_vol_126d_m=round(med_dv126, 1),
    )


def _pct_ranks(vals: List[float]) -> List[float]:
    """计算 0.0~1.0 横截面百分位排位（越大越接近 1.0）。"""
    n = len(vals)
    if n <= 1:
        return [1.0] * n
    order = sorted(range(n), key=lambda i: vals[i])
    out = [0.0] * n
    for rank, idx in enumerate(order):
        out[idx] = rank / (n - 1)
    return out


def score_fundamental_accelerator(
    rev_yoy_pct: Optional[float],
    eps_yoy_pct: Optional[float],
    gross_margin_pct: Optional[float],
    fcf_positive: Optional[bool],
) -> Tuple[float, str]:
    """根据公开财报季度同比增速与盈利质量计算基本面加速器软分（硬封顶 -4.0 ~ +8.0）。"""
    if rev_yoy_pct is None and eps_yoy_pct is None and gross_margin_pct is None and fcf_positive is None:
        return 0.0, "—"

    delta = 0.0
    if rev_yoy_pct is not None:
        if rev_yoy_pct >= 25.0:
            delta += 3.0
        elif rev_yoy_pct >= 12.0:
            delta += 1.5
        elif rev_yoy_pct < 0.0:
            delta -= 1.5

    if eps_yoy_pct is not None:
        if eps_yoy_pct >= 25.0:
            delta += 3.0
        elif eps_yoy_pct >= 10.0:
            delta += 1.5
        elif eps_yoy_pct < -20.0:
            delta -= 1.5

    if gross_margin_pct is not None and fcf_positive is True and gross_margin_pct >= 40.0:
        delta += 2.0
    elif fcf_positive is False:
        delta -= 1.0

    clamped = round(max(-4.0, min(8.0, delta)), 1)
    if clamped >= 5.0:
        tag = "🔥 业绩加速"
    elif clamped >= 2.0:
        tag = "✅ 基本面稳健"
    elif clamped <= -2.0:
        tag = "⚠️ 基本面承压"
    else:
        tag = "⚪ 基本面中性"
    return clamped, tag


def _extract_quarterly_series(
    facts_us_gaap: Dict[str, Any],
    concept_names: List[str],
    unit: str = "USD",
) -> List[Tuple[str, float]]:
    """从 SEC EDGAR XBRL companyfacts 提取去重按截止日期升序的季度流量序列。"""
    for cname in concept_names:
        cnode = facts_us_gaap.get(cname) or {}
        items = (cnode.get("units") or {}).get(unit) or []
        if not items:
            continue
        by_end: Dict[str, float] = {}
        for it in items:
            form = str(it.get("form") or "").upper()
            if form not in ("10-Q", "10-K"):
                continue
            start_s = str(it.get("start") or "")
            end_s = str(it.get("end") or "")
            if not start_s or not end_s:
                continue
            try:
                days = (datetime.strptime(end_s, "%Y-%m-%d") - datetime.strptime(start_s, "%Y-%m-%d")).days
            except Exception:
                continue
            # 仅取单季(约 75~105 天)数据以计算同比，避免把年度累计误当单季
            if 70 <= days <= 110 and it.get("val") is not None:
                by_end[end_s] = float(it["val"])
        if len(by_end) >= 5:
            return sorted(by_end.items(), key=lambda x: x[0])
    return []


def parse_sec_xbrl_facts(payload: Dict[str, Any]) -> Dict[str, Any]:
    """解析 SEC EDGAR companyfacts JSON，返回最新季度营收同比、盈利同比、毛利率与自由现金流。"""
    us_gaap = ((payload.get("facts") or {}).get("us-gaap")) or {}
    rev_ser = _extract_quarterly_series(
        us_gaap,
        ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"],
    )
    ni_ser = _extract_quarterly_series(us_gaap, ["NetIncomeLoss", "ProfitLoss"])
    gp_ser = _extract_quarterly_series(us_gaap, ["GrossProfit"])
    ocf_ser = _extract_quarterly_series(us_gaap, ["NetCashProvidedByUsedInOperatingActivities"])
    capex_ser = _extract_quarterly_series(us_gaap, ["PaymentsToAcquirePropertyPlantAndEquipment"])

    def _yoy(ser: List[Tuple[str, float]]) -> Optional[float]:
        if len(ser) < 5:
            return None
        cur_d, cur_v = ser[-1]
        cur_dt = datetime.strptime(cur_d, "%Y-%m-%d")
        best: Optional[Tuple[int, float]] = None
        for pd, pv in ser[:-1]:
            pdt = datetime.strptime(pd, "%Y-%m-%d")
            diff = abs((cur_dt - pdt).days - 365)
            if diff <= 35 and (best is None or diff < best[0]):
                best = (diff, pv)
        if best is None or abs(best[1]) < 1e-6:
            return None
        return round((cur_v - best[1]) / abs(best[1]) * 100.0, 1)

    rev_yoy = _yoy(rev_ser)
    eps_yoy = _yoy(ni_ser)
    gm_pct: Optional[float] = None
    if rev_ser and gp_ser and rev_ser[-1][0] == gp_ser[-1][0] and rev_ser[-1][1] > 0:
        gm_pct = round(gp_ser[-1][1] / rev_ser[-1][1] * 100.0, 1)
    fcf_pos: Optional[bool] = None
    if ocf_ser:
        cap_v = capex_ser[-1][1] if (capex_ser and capex_ser[-1][0] == ocf_ser[-1][0]) else 0.0
        fcf_pos = (ocf_ser[-1][1] - abs(cap_v)) > 0.0

    return {
        "rev_growth_yoy_pct": rev_yoy,
        "eps_growth_yoy_pct": eps_yoy,
        "gross_margin_pct": gm_pct,
        "fcf_positive": fcf_pos,
    }


def load_sec_cik_map_cached(cache_dir: Path, ttl_hours: float = 168.0, proxy_url: str = "") -> Dict[str, str]:
    """拉取并缓存 SEC 官方 ticker -> 10位CIK 映射表。"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    p = cache_dir / "sec_company_tickers.json"
    if p.exists() and (time.time() - p.stat().st_mtime) < ttl_hours * 3600.0:
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    try:
        sess = requests.Session()
        if proxy_url:
            sess.proxies = {"http": proxy_url, "https": proxy_url}
        resp = sess.get(
            "https://www.sec.gov/files/company_tickers.json",
            headers={"User-Agent": "SOPTradingResearch/1.0 (contact@sop-research.local)"},
            timeout=8,
        )
        resp.raise_for_status()
        raw = resp.json()
        mapping: Dict[str, str] = {}
        for item in (raw.values() if isinstance(raw, dict) else []):
            tk = str(item.get("ticker") or "").strip().upper().replace(".", "-")
            cik = str(item.get("cik_str") or "").strip()
            if tk and cik.isdigit():
                mapping[tk] = cik.zfill(10)
        if mapping:
            p.write_text(json.dumps(mapping), encoding="utf-8")
        return mapping
    except Exception as exc:
        logger.debug("拉取 SEC CIK 映射失败: %s", exc)
        return {}


def fetch_sec_fundamentals_cached(
    yahoo_ticker: str,
    cache_dir: Path,
    cik_map: Dict[str, str],
    ttl_hours: float = 168.0,
    proxy_url: str = "",
) -> Dict[str, Any]:
    """拉取并缓存单只美股 SEC XBRL 季度基本面摘要（失败自动写 24H 负缓存）。"""
    tk = yahoo_ticker.strip().upper()
    cik = cik_map.get(tk)
    if not cik:
        return {}
    f_dir = cache_dir / "sec_fundamentals"
    f_dir.mkdir(parents=True, exist_ok=True)
    cp = f_dir / f"{tk}.json"
    if cp.exists():
        age = time.time() - cp.stat().st_mtime
        try:
            cached = json.loads(cp.read_text(encoding="utf-8"))
            if cached.get("_neg") and age < 86400.0:
                return {}
            if (not cached.get("_neg")) and age < ttl_hours * 3600.0:
                return cached
        except Exception:
            pass
    try:
        sess = requests.Session()
        if proxy_url:
            sess.proxies = {"http": proxy_url, "https": proxy_url}
        resp = sess.get(
            f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json",
            headers={"User-Agent": "SOPTradingResearch/1.0 (contact@sop-research.local)"},
            timeout=5,
        )
        resp.raise_for_status()
        parsed = parse_sec_xbrl_facts(resp.json())
        cp.write_text(json.dumps(parsed, ensure_ascii=False), encoding="utf-8")
        return parsed
    except Exception as exc:
        logger.debug("拉取 SEC 财报失败(%s): %s", tk, exc)
        try:
            cp.write_text(json.dumps({"_neg": True}), encoding="utf-8")
        except Exception:
            pass
        return {}


def apply_s7_cross_sectional_ranking(
    in_pool_rows: List[UsScreenRow],
    out_pool_rows: List[UsScreenRow],
    buffer_enter_rank: int = 20,
    buffer_exit_rank: int = 45,
) -> None:
    """使用 27 年回测冠军公式 S7（35%成交额+25%半年波幅+25%强弱+15%平滑度）重算全池横截面排位与缓冲区状态。"""
    equities = [r for r in (in_pool_rows + out_pool_rows) if r.category != "etf_pos"]
    if len(equities) < 5:
        for r in equities:
            r.s7_quant_score = r.quant_score
            r.buffer_status = "观察"
        return

    r_dv = _pct_ranks([r.med_dollar_vol_126d_m for r in equities])
    r_atr = _pct_ranks([r.atr_pct_med126 for r in equities])
    r_rs = _pct_ranks([r.rs126_excess for r in equities])
    r_sm = _pct_ranks([r.smoothness_pct for r in equities])

    for idx, r in enumerate(equities):
        s7 = (0.35 * r_dv[idx] + 0.25 * r_atr[idx] + 0.25 * r_rs[idx] + 0.15 * r_sm[idx]) * 100.0
        # 币安未上架仍保留真实量化排位，但在综合得分上维持可见提示
        r.s7_quant_score = round(s7, 1)
        r.quant_score = r.s7_quant_score
        r.final_score = round(max(0.0, min(100.0, r.quant_score + r.awareness_delta + r.fundamental_delta)), 1)

    ranked = sorted(equities, key=lambda x: (-x.s7_quant_score, -x.final_score, x.yahoo))
    for rank_idx, r in enumerate(ranked, 1):
        r.s7_rank = rank_idx
        if r.in_pool:
            if r.verdict == "🔴 建议淘汰":
                r.buffer_status = "🔴 硬淘汰"
            elif rank_idx <= buffer_exit_rank:
                r.buffer_status = "🛡️ 缓冲留任"
            else:
                r.buffer_status = "⚠️ 跌出缓冲"
        else:
            r.buffer_status = "🚀 冲进前20" if rank_idx <= buffer_enter_rank else "观察"


def compute_sector_rotation_thermometer(all_rows: List[UsScreenRow]) -> List[Dict[str, Any]]:
    """统计 8 大行业景气度与资金主线轮动温度计（覆盖全部扫描正股）。"""
    eq_rows = [r for r in all_rows if r.category != "etf_pos"]
    if not eq_rows:
        return []
    groups: Dict[str, List[UsScreenRow]] = {}
    for r in eq_rows:
        groups.setdefault(r.sector, []).append(r)

    out: List[Dict[str, Any]] = []
    for sec, rows in groups.items():
        n = len(rows)
        avg_s7 = round(sum(r.s7_quant_score or r.quant_score for r in rows) / n, 1)
        avg_rs63 = round(sum(r.rs63_excess for r in rows) / n, 1)
        avg_rs126 = round(sum(r.rs126_excess for r in rows) / n, 1)
        above200_pct = round(sum(1 for r in rows if r.above_ema200) / n * 100.0, 0)
        top30_cnt = sum(1 for r in rows if 0 < r.s7_rank <= 30)
        leaders = [r.yahoo for r in sorted(rows, key=lambda x: (-x.final_score, x.yahoo))[:3]]
        if avg_rs63 >= 8.0 and above200_pct >= 65.0:
            temp = "🔥 主线领涨"
        elif avg_rs63 >= 0.0 and above200_pct >= 50.0:
            temp = "🌤️ 景气偏强"
        elif avg_rs63 <= -8.0 or above200_pct < 35.0:
            temp = "❄️ 弱势退潮"
        else:
            temp = "⚪ 震荡分化"
        out.append({
            "sector": sec,
            "count": n,
            "avg_s7": avg_s7,
            "avg_rs63": avg_rs63,
            "avg_rs126": avg_rs126,
            "above200_pct": above200_pct,
            "top30_cnt": top30_cnt,
            "leaders": leaders,
            "temp": temp,
        })
    out.sort(key=lambda x: (-x["avg_s7"], -x["avg_rs63"], x["sector"]))
    return out


def compute_sector_breakdown(rows: List[UsScreenRow], max_sector_weight_pct: float = 35.0) -> List[Dict[str, Any]]:
    """统计现网活跃正股（排除 ETF）的行业集中度。"""
    active_eq = [r for r in rows if r.in_pool and r.category != "etf_pos"]
    total = len(active_eq)
    if total == 0:
        return []
    counts: Dict[str, List[str]] = {}
    for r in active_eq:
        counts.setdefault(r.sector, []).append(r.yahoo)
    out: List[Dict[str, Any]] = []
    for sec, tks in sorted(counts.items(), key=lambda x: (-len(x[1]), x[0])):
        pct = round(len(tks) / total * 100.0, 1)
        out.append({
            "sector": sec,
            "count": len(tks),
            "weight_pct": pct,
            "overweight": pct > max_sector_weight_pct,
            "tickers": tks,
        })
    return out


def build_us_swap_plan(
    in_pool_rows: List[UsScreenRow],
    out_pool_rows: List[UsScreenRow],
    max_swaps: int = 5,
    max_sector_weight_pct: float = 35.0,
    use_buffer: bool = True,
    buffer_enter_rank: int = 20,
    buffer_exit_rank: int = 45,
) -> List[Dict[str, Any]]:
    """按量化与行业分散约束生成最多 max_swaps 对季度换股建议（支持进20出45留任缓冲区）。"""
    active_eq = [r for r in in_pool_rows if r.category != "etf_pos"]
    total_eq = max(1, len(active_eq))
    sec_counts: Dict[str, int] = {}
    for r in active_eq:
        sec_counts[r.sector] = sec_counts.get(r.sector, 0) + 1

    elims = [r for r in active_eq if r.verdict == "🔴 建议淘汰"]
    yellows = [
        r for r in active_eq
        if r.verdict == "🟡 黄牌观察" and (not use_buffer or r.s7_rank == 0 or r.s7_rank > buffer_exit_rank)
    ]
    elims.sort(key=lambda r: (r.is_held, r.final_score))
    yellows.sort(key=lambda r: (r.is_held, r.final_score))
    outgoing = elims + yellows

    incoming = [r for r in out_pool_rows if r.verdict == "🌟 建议纳入候选"]
    # 优先选冲进全市场前20名的新龙头，再按综合分降序
    incoming.sort(key=lambda r: (-(1 if (0 < r.s7_rank <= buffer_enter_rank) else 0), -r.final_score))

    swaps: List[Dict[str, Any]] = []
    used_in: Set[str] = set()
    for out_r in outgoing:
        if len(swaps) >= max_swaps:
            break
        picked: Optional[UsScreenRow] = None
        for cand in incoming:
            if cand.symbol in used_in:
                continue
            new_sec_cnt = sec_counts.get(cand.sector, 0) + (0 if cand.sector == out_r.sector else 1)
            new_pct = new_sec_cnt / total_eq * 100.0
            cur_pct = sec_counts.get(cand.sector, 0) / total_eq * 100.0
            if new_pct > max_sector_weight_pct and new_pct > cur_pct:
                continue
            if cand.final_score <= out_r.final_score + 3.0 and out_r.verdict != "🔴 建议淘汰":
                continue
            picked = cand
            break
        if picked is None:
            continue
        used_in.add(picked.symbol)
        sec_counts[out_r.sector] = max(0, sec_counts.get(out_r.sector, 0) - 1)
        sec_counts[picked.sector] = sec_counts.get(picked.sector, 0) + 1
        swaps.append({
            "out_symbol": out_r.symbol,
            "out_yahoo": out_r.yahoo,
            "out_cn_name": out_r.cn_name,
            "out_sector": out_r.sector,
            "out_score": out_r.final_score,
            "out_rank": out_r.s7_rank,
            "out_verdict": out_r.verdict,
            "out_is_held": out_r.is_held,
            "in_symbol": picked.symbol,
            "in_yahoo": picked.yahoo,
            "in_cn_name": picked.cn_name,
            "in_sector": picked.sector,
            "in_score": picked.final_score,
            "in_rank": picked.s7_rank,
            "in_atr_pct": picked.atr_pct_med63,
            "in_rs63": picked.rs63_excess,
            "in_smoothness": picked.smoothness_pct,
            "in_fundamental_tag": picked.fundamental_tag,
            "in_med_dv126_m": picked.med_dollar_vol_126d_m,
            "in_binance_spread_pct": picked.binance_spread_pct,
        })
    return swaps


def _yahoo_to_binance_equity_ticker(yahoo_ticker: str) -> str:
    """将 Yahoo 美股代码（如 BRK-B）转换为币安现货代码（如 BRK.B）。"""
    return yahoo_ticker.strip().upper().replace("-", ".")


def sync_binance_equity_liquidity(
    in_pool_rows: List[UsScreenRow],
    out_pool_rows: List[UsScreenRow],
    probe: Optional[BinanceEquityProbe] = None,
    proxy_url: str = "",
    max_workers: int = 6,
    top_out_limit: int = 25,
) -> Dict[str, Any]:
    """实时探测币安美股现货盘口点差（/sapi/v1/equity/market/quote），并把宽点差标的降档把关。"""
    p_cli = probe or BinanceEquityProbe(proxy_url=proxy_url)
    eq_in = [r for r in in_pool_rows if r.category != "etf_pos" and r.binance_online is True]
    eq_out = sorted(
        [r for r in out_pool_rows if r.category != "etf_pos" and r.binance_online is True],
        key=lambda x: (x.s7_rank if x.s7_rank > 0 else 9999, -x.final_score),
    )[:max(0, top_out_limit)]
    targets = eq_in + eq_out
    if not targets:
        return {"probed": 0, "quoted": 0, "closed_market": 0, "wide_spread": 0}

    def _probe_one(row: UsScreenRow) -> Tuple[UsScreenRow, Dict[str, Any]]:
        tk = _yahoo_to_binance_equity_ticker(row.yahoo)
        try:
            return row, p_cli.probe_equity_quote(tk)
        except Exception as exc:
            logger.debug("探测币安美股点差失败(%s): %s", tk, exc)
            return row, {"ok": False}

    probed = quoted = closed_mkt = wide_cnt = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(max(1, max_workers), len(targets))) as ex:
        for row, qres in ex.map(_probe_one, targets):
            probed += 1
            if not qres.get("ok"):
                continue
            if not qres.get("market_open_quote"):
                closed_mkt += 1
                continue
            try:
                bid = float(qres.get("bidPrice") or 0.0)
                ask = float(qres.get("askPrice") or 0.0)
            except Exception:
                continue
            if bid <= 0.0 or ask <= 0.0 or ask < bid:
                continue
            quoted += 1
            sp_pct = round((ask - bid) / ((ask + bid) / 2.0) * 100.0, 3)
            row.binance_spread_pct = sp_pct
            if sp_pct > 0.25:
                wide_cnt += 1
                msg = f"币安实测点差偏宽({sp_pct:.3f}% > 0.25%)"
                if msg not in row.reasons:
                    row.reasons.append(msg)
                row.final_score = round(max(0.0, row.final_score - 4.0), 1)
                if row.in_pool and row.verdict == "🟢 核心保留":
                    row.verdict = "🟡 黄牌观察"
                elif (not row.in_pool) and row.verdict == "🌟 建议纳入候选":
                    row.verdict = "⚪ 暂不纳入"
    return {
        "probed": probed,
        "quoted": quoted,
        "closed_market": closed_mkt,
        "wide_spread": wide_cnt,
    }


def _load_4h_bars(path: Path) -> List[Bar4H]:
    out: List[Bar4H] = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        for row in r:
            ot = int(row["open_time"])
            ct = int(row["close_time"])
            dt = datetime.fromtimestamp(ot / 1000.0, tz=timezone.utc)
            out.append(Bar4H(
                ot, ct, float(row["open"]), float(row["high"]), float(row["low"]),
                float(row["close"]), float(row["volume"]),
                dt.year * 10000 + dt.month * 100 + dt.day, dt.strftime("%Y-%m-%d"), dt.weekday() >= 5,
            ))
    return out


def _fetch_binance_futures_4h(symbol: str, limit: int = 1000, proxy_url: str = "") -> List[Bar4H]:
    sess = requests.Session()
    if proxy_url:
        sess.proxies = {"http": proxy_url, "https": proxy_url}
    resp = sess.get(
        "https://fapi.binance.com/fapi/v1/klines",
        params={"symbol": symbol, "interval": "4h", "limit": limit},
        timeout=15,
    )
    resp.raise_for_status()
    out: List[Bar4H] = []
    for k in resp.json():
        ot = int(k[0])
        ct = int(k[6])
        dt = datetime.fromtimestamp(ot / 1000.0, tz=timezone.utc)
        out.append(Bar4H(
            ot, ct, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]),
            dt.year * 10000 + dt.month * 100 + dt.day, dt.strftime("%Y-%m-%d"), dt.weekday() >= 5,
        ))
    return out[:-1] if len(out) > 2 else out


def evaluate_crypto_universe(
    crypto_cfg_path: Path,
    source: str,
    proxy_url: str = "",
) -> Tuple[List[CryptoScreenRow], List[Dict[str, Any]]]:
    """评估加密 6 核心币健康度（并在 live 模式下探测币安永续流动性备选池）。"""
    with open(crypto_cfg_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    items = list(cfg.get("symbols") or [])
    bench_sym = str(cfg.get("benchmark_symbol", "BTCUSDT")).upper()

    bars_map: Dict[str, List[Bar4H]] = {}
    if source == "offline":
        d4 = ROOT_DIR / "backtest" / "data" / "v6_longterm"
        for it in items:
            s = str(it["symbol"]).upper()
            p = d4 / f"crypto_{s}_4h.csv"
            if p.exists():
                bars_map[s] = _load_4h_bars(p)
    else:
        for it in items:
            s = str(it["symbol"]).upper()
            try:
                bars_map[s] = _fetch_binance_futures_4h(s, limit=1000, proxy_url=proxy_url)
            except Exception as exc:
                logger.warning("拉取加密 4H K线失败(%s): %s", s, exc)

    vol_24h_map: Dict[str, float] = {}
    spread_map: Dict[str, float] = {}
    backups: List[Dict[str, Any]] = []
    if source == "live":
        try:
            sess = requests.Session()
            if proxy_url:
                sess.proxies = {"http": proxy_url, "https": proxy_url}
            ex_info = sess.get("https://fapi.binance.com/fapi/v1/exchangeInfo", timeout=15).json()
            trading_perps = {
                str(s["symbol"]).upper()
                for s in ex_info.get("symbols", [])
                if s.get("contractType") == "PERPETUAL" and s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING"
            }
            tickers = sess.get("https://fapi.binance.com/fapi/v1/ticker/24hr", timeout=15).json()
            books = sess.get("https://fapi.binance.com/fapi/v1/ticker/bookTicker", timeout=15).json()
            for t in tickers:
                sym = str(t.get("symbol", "")).upper()
                if sym in trading_perps:
                    vol_24h_map[sym] = float(t.get("quoteVolume", 0.0) or 0.0) / 1e6
            for b in books:
                sym = str(b.get("symbol", "")).upper()
                bid = float(b.get("bidPrice", 0.0) or 0.0)
                ask = float(b.get("askPrice", 0.0) or 0.0)
                if ask > 0 and bid > 0:
                    spread_map[sym] = (ask - bid) / ask * 100.0
            core_set = {str(it["symbol"]).upper() for it in items}
            ranked_all = sorted(vol_24h_map.items(), key=lambda x: -x[1])
            for sym, v_m in ranked_all:
                if sym in core_set or sym.startswith(("USDC", "FDUSD", "USDE")):
                    continue
                sp = spread_map.get(sym, 9.9)
                if v_m >= 50.0 and sp <= 0.20:
                    backups.append({"symbol": sym, "vol_24h_m": round(v_m, 1), "spread_pct": round(sp, 3)})
                if len(backups) >= 5:
                    break
        except Exception as exc:
            logger.warning("拉取币安永续流动性排行失败: %s", exc)

    btc_daily = aggregate_utc_daily(bars_map[bench_sym]) if bench_sym in bars_map else []
    btc_closes = [b.close for b in btc_daily]
    btc_r63 = [(btc_closes[i] / btc_closes[i - 63] - 1.0) if (i >= 63 and btc_closes[i - 63] > 0) else math.nan for i in range(len(btc_closes))]
    btc_r126 = [(btc_closes[i] / btc_closes[i - 126] - 1.0) if (i >= 126 and btc_closes[i - 126] > 0) else math.nan for i in range(len(btc_closes))]

    rows: List[CryptoScreenRow] = []
    for it in items:
        s = str(it["symbol"]).upper()
        cn = str(it.get("cn_name", s))
        b4 = bars_map.get(s) or []
        if len(b4) < 50:
            continue
        d_bars = aggregate_utc_daily(b4)
        if len(d_bars) < 65:
            continue
        dc = [b.close for b in d_bars]
        e200 = calc_ema(dc, min(200, len(dc)))
        atr14 = calc_atr(d_bars, 14)
        idx = len(d_bars) - 1
        atr_pcts = [
            (atr14[k] / d_bars[k].close * 100.0)
            for k in range(max(0, idx - 62), idx + 1)
            if not math.isnan(atr14[k]) and d_bars[k].close > 0
        ]
        atr_med63 = statistics.median(atr_pcts) if atr_pcts else 0.0
        my_r63 = (dc[idx] / dc[idx - 63] - 1.0) if idx >= 63 and dc[idx - 63] > 0 else 0.0
        my_r126 = (dc[idx] / dc[idx - 126] - 1.0) if idx >= 126 and dc[idx - 126] > 0 else 0.0
        b_r63_al = align_by_date(d_bars, btc_daily, btc_r63) if btc_daily else [0.0] * len(d_bars)
        b_r126_al = align_by_date(d_bars, btc_daily, btc_r126) if btc_daily else [0.0] * len(d_bars)
        rs63 = (my_r63 - (0.0 if math.isnan(b_r63_al[idx]) else b_r63_al[idx])) * 100.0
        rs126 = (my_r126 - (0.0 if math.isnan(b_r126_al[idx]) else b_r126_al[idx])) * 100.0
        above_e200 = (not math.isnan(e200[idx])) and d_bars[idx].close >= e200[idx]

        v24 = vol_24h_map.get(s)
        sp = spread_map.get(s)
        verdict = "🟢 核心保留"
        note = "流动性与多空双引擎适配正常"
        if (v24 is not None and v24 < 20.0) or (sp is not None and sp > 0.20):
            verdict = "🟡 流动性关注"
            note = f"24H成交额={v24 or 0:.1f}M / 点差={sp or 0:.3f}%"

        rows.append(CryptoScreenRow(
            symbol=s,
            cn_name=cn,
            in_pool=True,
            last_date=d_bars[idx].date_str,
            last_close=round(d_bars[idx].close, 4),
            atr_pct_med63=round(atr_med63, 2),
            rs63_vs_btc=round(rs63, 1),
            rs126_vs_btc=round(rs126, 1),
            above_ema200=above_e200,
            vol_24h_m=round(v24, 1) if v24 is not None else None,
            spread_pct=round(sp, 3) if sp is not None else None,
            verdict=verdict,
            note=note,
        ))
    return rows, backups


def _normalize_binance_equity_ticker(raw_sym: str) -> str:
    """将币安普通美股现货代码（如 BRK.B / NVDA）标准化为 Yahoo 美股代码（如 BRK-B / NVDA）。"""
    t = raw_sym.strip().upper()
    if t.endswith("USDT"):
        t = t[:-4]
    elif t.endswith("USDC"):
        t = t[:-4]
    return t.replace(".", "-")


def discover_binance_equity_universe(
    proxy_url: str = "",
    api_key: str = "",
    api_secret: str = "",
    probe: Optional[BinanceEquityProbe] = None,
) -> Tuple[List[Dict[str, str]], Dict[str, bool]]:
    """自动拉取币安 /sapi/v1/equity/market/exchangeInfo 全量在架美股，返回(候选正股清单, Yahoo代码->是否可交易)。"""
    eff_key = (api_key or os.getenv("BINANCE_API_KEY", "")).strip()
    eff_secret = (api_secret or os.getenv("BINANCE_API_SECRET", "")).strip()
    cli = probe or BinanceEquityProbe(api_key=eff_key, api_secret=eff_secret, proxy_url=proxy_url)
    res = cli._safe_get("/sapi/v1/equity/market/exchangeInfo")
    if not res.get("ok"):
        logger.warning("拉取币安全量美股列表失败: %s", res.get("error_msg"))
        return [], {}

    raw = res.get("data")
    sym_list: List[Dict[str, Any]] = []
    if isinstance(raw, list):
        sym_list = [x for x in raw if isinstance(x, dict)]
    elif isinstance(raw, dict):
        if isinstance(raw.get("symbols"), list):
            sym_list = [x for x in raw["symbols"] if isinstance(x, dict)]
        elif isinstance(raw.get("data"), list):
            sym_list = [x for x in raw["data"] if isinstance(x, dict)]

    online_map: Dict[str, bool] = {}
    discovered: List[Dict[str, str]] = []
    seen: Set[str] = set()
    for obj in sym_list:
        raw_sym = str(obj.get("symbol", "")).strip().upper()
        if not raw_sym:
            continue
        yh = _normalize_binance_equity_ticker(raw_sym)
        tradability = str(obj.get("tradability", "")).strip().upper()
        is_online = tradability in ("BUY_SELL", "TRADING", "")
        online_map[yh] = is_online
        asset_type = str(obj.get("assetType") or obj.get("securityType") or "").strip().upper()
        if not is_online or yh in EXCLUDED_NEW_TICKERS or asset_type == "ETF" or yh in seen:
            continue
        seen.add(yh)
        internal_sym = f"{yh.replace('-', '')}USDT"
        cn_name = str(obj.get("companyName") or obj.get("name") or yh).strip()
        discovered.append({
            "symbol": internal_sym,
            "yahoo": yh,
            "cn_name": cn_name,
            "category": "stock_cand",
            "sector": infer_sector(yh),
        })
    return discovered, online_map


def fetch_us_broad_constituents(
    cache_dir: Path,
    ttl_hours: float = 168.0,
    proxy_url: str = "",
) -> List[Dict[str, str]]:
    """获取美股全盘主流池（标普 500 + 纳指 100 补充，带本地 7 天缓存）。"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / "us_broad_constituents.json"
    if cache_file.exists():
        age_h = (time.time() - cache_file.stat().st_mtime) / 3600.0
        if age_h <= ttl_hours:
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(cached, list) and cached:
                    return cached
            except Exception as exc:
                logger.debug("读取美股全盘成分缓存失败，将重拉: %s", exc)

    out: List[Dict[str, str]] = []
    seen: Set[str] = set()
    try:
        sess = requests.Session()
        if proxy_url:
            sess.proxies = {"http": proxy_url, "https": proxy_url}
        resp = sess.get(
            "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv",
            timeout=20,
        )
        resp.raise_for_status()
        reader = csv.DictReader(io.StringIO(resp.text))
        for row in reader:
            raw_tk = str(row.get("Symbol", "")).strip().upper().replace(".", "-")
            if not raw_tk or raw_tk in EXCLUDED_NEW_TICKERS or raw_tk in seen:
                continue
            seen.add(raw_tk)
            gics = str(row.get("GICS Sector", "")).strip()
            sec = SECTOR_MAP.get(raw_tk) or GICS_TO_CN_SECTOR.get(gics, "其他")
            out.append({
                "symbol": f"{raw_tk.replace('-', '')}USDT",
                "yahoo": raw_tk,
                "cn_name": str(row.get("Security", raw_tk)).strip(),
                "category": "stock_cand",
                "sector": sec,
            })
    except Exception as exc:
        logger.warning("拉取标普 500 成分股失败，将回退内置主流池: %s", exc)

    for yh, cn_name, sec in NASDAQ100_EXTRA:
        if yh not in seen and yh not in EXCLUDED_NEW_TICKERS:
            seen.add(yh)
            out.append({
                "symbol": f"{yh.replace('-', '')}USDT",
                "yahoo": yh,
                "cn_name": cn_name,
                "category": "stock_cand",
                "sector": sec,
            })

    if out:
        try:
            cache_file.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            logger.debug("写入美股全盘成分缓存失败: %s", exc)
    return out


def fetch_nasdaq_daily(
    yahoo_ticker: str,
    is_etf: bool = False,
    proxy_url: str = "",
    timeout_sec: int = 10,
) -> List[Bar]:
    """从 Nasdaq 官方公开历史行情接口拉取美股/ETF 近 2 年日线（云端 VPS 免 Yahoo 429 降级主源）。"""
    sym = yahoo_ticker.strip().upper().replace("-", ".")
    to_dt = datetime.now(timezone.utc).date()
    from_dt = to_dt - timedelta(days=760)
    asset_order = ("etf", "stocks") if is_etf else ("stocks",)
    hdrs = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json",
    }
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None

    rows: List[Dict[str, Any]] = []
    for ac in asset_order:
        url = f"https://api.nasdaq.com/api/quote/{sym}/historical"
        params = {
            "assetclass": ac,
            "fromdate": from_dt.strftime("%Y-%m-%d"),
            "todate": to_dt.strftime("%Y-%m-%d"),
            "limit": 550,
        }
        try:
            resp = requests.get(url, params=params, headers=hdrs, proxies=proxies, timeout=timeout_sec)
            if resp.status_code != 200:
                continue
            payload = resp.json() or {}
            cand_rows = (((payload.get("data") or {}).get("tradesTable") or {}).get("rows")) or []
            if cand_rows:
                rows = cand_rows
                break
        except Exception as exc:
            logger.debug("Nasdaq 拉取 %s(%s) 异常: %s", sym, ac, exc)

    if not rows:
        return []

    def _pnum(val: Any) -> float:
        s = str(val or "").replace("$", "").replace(",", "").strip()
        if not s or s.upper() in ("N/A", "NA", "--"):
            return 0.0
        return float(s)

    bars: List[Bar] = []
    seen_dates: Set[str] = set()
    for row in reversed(rows):
        raw_d = str(row.get("date", "")).strip()
        if not raw_d:
            continue
        try:
            dt = datetime.strptime(raw_d, "%m/%d/%Y").replace(tzinfo=timezone.utc)
            dstr = dt.strftime("%Y-%m-%d")
            if dstr in seen_dates:
                continue
            c = _pnum(row.get("close"))
            if c <= 0:
                continue
            o = _pnum(row.get("open")) or c
            h = _pnum(row.get("high")) or max(o, c)
            l = _pnum(row.get("low")) or min(o, c)
            v = _pnum(row.get("volume"))
        except Exception:
            continue
        seen_dates.add(dstr)
        ts_ms = int(dt.timestamp() * 1000)
        bars.append(
            Bar(
                open_time_ms=ts_ms,
                close_time_ms=ts_ms + 86399999,
                date_str=dstr,
                year=dt.year,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=v,
            )
        )

    cur_et = now_et()
    today_et_str = cur_et.strftime("%Y-%m-%d")
    if bars and bars[-1].date_str == today_et_str:
        close_h = 13 if is_nyse_early_close(cur_et.date()) else 16
        if (not is_nyse_trading_day(cur_et.date())) or (cur_et.hour < close_h):
            bars = bars[:-1]
    return bars


def fetch_yahoo_daily_cached(
    fetcher: MarketDataFetcher,
    yahoo_ticker: str,
    cache_dir: Path,
    ttl_hours: float = 24.0,
    is_etf: bool = False,
    proxy_url: str = "",
    yahoo_blocked: Optional[List[bool]] = None,
    ohlcv_cache_dir: Optional[Path] = None,
    allow_twelvedata: bool = False,
    td_fetcher: Optional[MarketDataFetcher] = None,
    td_lock: Optional[threading.Lock] = None,
) -> List[Bar]:
    """4级弹性日线拉取：本地24H缓存(含负缓存) -> 机器人ohlcv_cache -> Yahoo(429即熔断) -> Nasdaq -> TwelveData。"""
    bars_dir = cache_dir / "bars"
    bars_dir.mkdir(parents=True, exist_ok=True)
    safe_tk = yahoo_ticker.strip().upper().replace("/", "_")
    cpath = bars_dir / f"{safe_tk}.json"
    if ttl_hours > 0 and cpath.exists():
        age_h = (time.time() - cpath.stat().st_mtime) / 3600.0
        if age_h <= ttl_hours:
            try:
                raw = json.loads(cpath.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("empty") is True:
                    return []
                if isinstance(raw, list):
                    if len(raw) >= 210:
                        return [Bar(**item) for item in raw]
                    return []
            except Exception as exc:
                logger.debug("读取日线缓存失败(%s): %s", safe_tk, exc)

    if ttl_hours > 0 and ohlcv_cache_dir is not None:
        ocsv = ohlcv_cache_dir / f"{safe_tk}_1d.csv"
        if ocsv.exists():
            age_h = (time.time() - ocsv.stat().st_mtime) / 3600.0
            if age_h <= max(ttl_hours, 36.0):
                try:
                    cached_bars = load_local_csv_bars(ocsv)
                    if len(cached_bars) >= 210:
                        return cached_bars
                except Exception as exc:
                    logger.debug("复用 ohlcv_cache 失败(%s): %s", safe_tk, exc)

    bars: List[Bar] = []
    if not (yahoo_blocked and yahoo_blocked[0]):
        try:
            bars = fetcher.fetch_yahoo_daily(yahoo_ticker)
        except Exception as exc:
            msg = str(exc)
            if "429" in msg or "Too Many Requests" in msg:
                if yahoo_blocked is not None and not yahoo_blocked[0]:
                    yahoo_blocked[0] = True
                    logger.warning("Yahoo Finance 触发 429 限流，本轮自动熔断并切换至 Nasdaq / TwelveData 源")
            else:
                logger.debug("Yahoo 拉取 %s 失败: %s", safe_tk, exc)

    if not bars:
        bars = fetch_nasdaq_daily(yahoo_ticker, is_etf=is_etf, proxy_url=proxy_url)

    eff_td = td_fetcher or fetcher
    if (not bars) and allow_twelvedata and getattr(eff_td, "twelvedata_api_key", ""):
        try:
            if td_lock is not None:
                with td_lock:
                    bars = eff_td.fetch_twelvedata_daily(yahoo_ticker)
            else:
                bars = eff_td.fetch_twelvedata_daily(yahoo_ticker)
        except Exception as exc:
            logger.debug("TwelveData 兜底拉取 %s 失败: %s", safe_tk, exc)

    try:
        if bars and len(bars) >= 210:
            cpath.write_text(json.dumps([asdict(b) for b in bars], ensure_ascii=False), encoding="utf-8")
        else:
            cpath.write_text(json.dumps({"empty": True, "count": len(bars)}, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:
        logger.debug("写入日线缓存失败(%s): %s", safe_tk, exc)
    return bars


def _load_offline_us_bars(
    awareness_cfg: Dict[str, Any],
    us_universe: List[SymbolConfig],
    scope: str = "us_broad",
    limit: int = 0,
) -> Tuple[Dict[str, List[Bar]], List[Bar], List[Dict[str, str]]]:
    meta_path = ROOT_DIR / "backtest" / "data" / "us_27y_audit" / "meta_27y.json"
    with open(meta_path, "r", encoding="utf-8-sig") as f:
        meta = json.load(f)
    data_dir = meta_path.parent
    by_sym: Dict[str, Dict[str, Any]] = {str(it["symbol"]).upper(): it for it in meta.get("items", [])}
    in_pool_syms = {u.symbol.upper() for u in us_universe}

    bars_map: Dict[str, List[Bar]] = {}
    for u in us_universe:
        it = by_sym.get(u.symbol.upper())
        if it:
            bars_map[u.symbol.upper()] = load_local_csv_bars(data_dir / it["csv"])
    spy_it = by_sym.get("SPYUSDT")
    spy_bars = load_local_csv_bars(data_dir / spy_it["csv"]) if spy_it else []

    out_cands: List[Dict[str, str]] = []
    seen_out: Set[str] = set()
    for c in awareness_cfg.get("extra_us_candidates", []):
        sym = str(c.get("symbol", "")).upper()
        if sym and sym not in in_pool_syms and sym in by_sym and sym not in seen_out:
            seen_out.add(sym)
            out_cands.append({
                "symbol": sym,
                "yahoo": str(c.get("yahoo", sym.replace("USDT", ""))).upper(),
                "cn_name": str(c.get("cn_name", sym)),
                "category": "stock_cand",
                "sector": infer_sector(str(c.get("yahoo", "")), "", str(c.get("sector", ""))),
            })
            bars_map[sym] = load_local_csv_bars(data_dir / by_sym[sym]["csv"])

    if scope != "watchlist":
        for sym, it in by_sym.items():
            if sym in in_pool_syms or sym in seen_out or it.get("cat") in ("macro", "etf_pos", "etf_inv", "gold"):
                continue
            tags = set(it.get("tags") or [])
            if "crashed" in tags:
                continue
            seen_out.add(sym)
            yh = str(it.get("yahoo", "")).upper()
            out_cands.append({
                "symbol": sym,
                "yahoo": yh,
                "cn_name": str(it.get("cnName", yh)),
                "category": "stock_cand",
                "sector": infer_sector(yh),
            })
            bars_map[sym] = load_local_csv_bars(data_dir / it["csv"])

    if limit > 0:
        out_cands = out_cands[:limit]
    return bars_map, spy_bars, out_cands


def _load_live_us_bars(
    us_universe: List[SymbolConfig],
    awareness_cfg: Dict[str, Any],
    scope: str = "binance_all",
    proxy_url: str = "",
    cache_ttl_hours: float = 24.0,
    max_workers: int = 8,
    limit: int = 0,
) -> Tuple[Dict[str, List[Bar]], List[Bar], List[Dict[str, str]], Dict[str, Dict[str, Any]]]:
    cache_dir = BOT_DIR / "data" / "screener_cache"
    ohlcv_cache_dir = BOT_DIR / "data" / "ohlcv_cache"
    yahoo_blocked = [False]
    fetcher = MarketDataFetcher(proxy_url=proxy_url, history_range="2y", provider="yahoo", request_delay_sec=0.05)
    bars_map: Dict[str, List[Bar]] = {}
    spy_cfg = next((u for u in us_universe if u.symbol.upper() == "SPYUSDT"), SymbolConfig("SPYUSDT", "SPY", "spy.us", "标普500", "etf_pos"))
    spy_bars = fetch_yahoo_daily_cached(
        fetcher,
        spy_cfg.yahoo,
        cache_dir,
        ttl_hours=cache_ttl_hours,
        is_etf=True,
        proxy_url=proxy_url,
        yahoo_blocked=yahoo_blocked,
        ohlcv_cache_dir=ohlcv_cache_dir,
        allow_twelvedata=True,
    )
    if not spy_bars:
        raise RuntimeError("SPY 基准日线全部数据源（缓存/Yahoo/Nasdaq/TwelveData）拉取失败")
    bars_map["SPYUSDT"] = spy_bars

    # 1) 币安普通美股现货公开只读全量发现
    bn_discovered, bn_online_by_yahoo = discover_binance_equity_universe(proxy_url=proxy_url)

    # 2) 按 scope 组装池外海选候选列表
    in_pool_yhs = {u.yahoo.strip().upper() for u in us_universe}
    out_cands: List[Dict[str, str]] = []
    seen_yhs: Set[str] = set()

    def _add_cand(c: Dict[str, str]) -> None:
        yh = str(c.get("yahoo", "")).strip().upper()
        if not yh or yh in in_pool_yhs or yh in seen_yhs or yh in EXCLUDED_NEW_TICKERS:
            return
        seen_yhs.add(yh)
        out_cands.append({
            "symbol": str(c.get("symbol") or f"{yh.replace('-', '')}USDT").upper(),
            "yahoo": yh,
            "cn_name": str(c.get("cn_name") or yh),
            "category": "stock_cand",
            "sector": infer_sector(yh, "", str(c.get("sector", ""))),
        })

    curated_yhs: Set[str] = set()
    for c in awareness_cfg.get("extra_us_candidates", []):
        yh_cur = str(c.get("yahoo", "")).strip().upper()
        if yh_cur:
            curated_yhs.add(yh_cur)
        _add_cand(c)
    if scope == "binance_all":
        if len(bn_discovered) > 300:
            broad_cands = fetch_us_broad_constituents(cache_dir, ttl_hours=168.0, proxy_url=proxy_url)
            for c in broad_cands:
                yh_b = str(c.get("yahoo", "")).strip().upper()
                if bn_online_by_yahoo.get(yh_b, False):
                    _add_cand(c)
            logger.info(
                "币安在架美股共 %d 只，按主流高流动性交集（标普500+纳指100+精选备选）过滤出 %d 只在架候选",
                len(bn_discovered),
                len(out_cands),
            )
        else:
            for c in bn_discovered:
                _add_cand(c)
    elif scope == "us_broad":
        if len(bn_discovered) <= 300:
            for c in bn_discovered:
                _add_cand(c)
        for c in fetch_us_broad_constituents(cache_dir, ttl_hours=168.0, proxy_url=proxy_url):
            _add_cand(c)
    if limit > 0:
        out_cands = out_cands[:limit]

    # 3) 并发拉取日线（带 24H 本地缓存/负缓存 + Yahoo 429 自动熔断降级 Nasdaq + 共享加锁 TwelveData）
    targets: List[Tuple[str, str, bool, bool]] = [
        (u.symbol.upper(), u.yahoo, u.category == "etf_pos", True)
        for u in us_universe
        if u.symbol.upper() != "SPYUSDT"
    ]
    targets.extend(
        (c["symbol"].upper(), c["yahoo"], False, c["yahoo"].strip().upper() in curated_yhs)
        for c in out_cands
    )

    td_lock = threading.Lock()
    logger.info("开始拉取美股日线: 共 %d 只（scope=%s, workers=%d）", len(targets), scope, max_workers)

    def _fetch_one(item: Tuple[str, str, bool, bool]) -> Tuple[str, Optional[List[Bar]]]:
        sym, yh, is_etf, allow_td = item
        local_fetcher = MarketDataFetcher(proxy_url=proxy_url, history_range="2y", provider="yahoo", request_delay_sec=0.02)
        try:
            b = fetch_yahoo_daily_cached(
                local_fetcher,
                yh,
                cache_dir,
                ttl_hours=cache_ttl_hours,
                is_etf=is_etf,
                proxy_url=proxy_url,
                yahoo_blocked=yahoo_blocked,
                ohlcv_cache_dir=ohlcv_cache_dir,
                allow_twelvedata=allow_td,
                td_fetcher=fetcher,
                td_lock=td_lock,
            )
            return sym, (b or None)
        except Exception as exc:
            logger.debug("拉取美股日线失败(%s): %s", yh, exc)
            return sym, None

    done_cnt = 0
    ok_cnt = 0
    total_cnt = len(targets)
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool_exec:
        for sym, b_res in pool_exec.map(_fetch_one, targets):
            done_cnt += 1
            if b_res:
                bars_map[sym] = b_res
                ok_cnt += 1
            if done_cnt % 50 == 0 or done_cnt == total_cnt:
                logger.info("美股日线拉取进度: %d/%d (有效=%d)", done_cnt, total_cnt, ok_cnt)

    bn_meta: Dict[str, Dict[str, Any]] = {}
    if bn_online_by_yahoo:
        for u in us_universe:
            yh = u.yahoo.strip().upper()
            if yh in bn_online_by_yahoo:
                bn_meta[u.symbol.upper()] = {"online": bn_online_by_yahoo[yh], "vol_24h_m": None, "spread_pct": None}
            else:
                bn_meta[u.symbol.upper()] = {"online": False, "vol_24h_m": None, "spread_pct": None}
        for c in out_cands:
            yh = c["yahoo"].strip().upper()
            bn_meta[c["symbol"].upper()] = {"online": bn_online_by_yahoo.get(yh, False), "vol_24h_m": None, "spread_pct": None}

    return bars_map, spy_bars, out_cands, bn_meta


def render_markdown_report(
    source: str,
    scope: str,
    awareness_cfg: Dict[str, Any],
    in_pool_rows: List[UsScreenRow],
    out_pool_rows: List[UsScreenRow],
    sector_stats: List[Dict[str, Any]],
    swaps: List[Dict[str, Any]],
    crypto_rows: List[CryptoScreenRow],
    crypto_backups: List[Dict[str, Any]],
    held_syms: Set[str],
    bn_verified: bool = False,
    bn_online_count: int = 0,
    sector_thermometer: Optional[List[Dict[str, Any]]] = None,
    bn_liquidity_stats: Optional[Dict[str, Any]] = None,
) -> str:
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    quarter = awareness_cfg.get("review_quarter", "季度复盘")
    max_sec = float(awareness_cfg.get("max_sector_weight_pct", 35.0))
    elims = [r for r in in_pool_rows if r.verdict == "🔴 建议淘汰"]
    yellows = [r for r in in_pool_rows if r.verdict == "🟡 黄牌观察"]
    over_secs = [s for s in sector_stats if s["overweight"]]
    scope_cn = {
        "binance_all": "币安全量在架美股海选",
        "us_broad": "美股全盘主流（标普500+纳指100+币安全量）",
        "watchlist": "现有观察池+备选快速体检",
    }.get(scope, scope)

    def _fmt_bn_cell(row: UsScreenRow) -> str:
        if row.binance_online is False:
            return "❌ 未上架"
        if row.binance_spread_pct is not None:
            flag = "⚠️" if row.binance_spread_pct > 0.25 else "✅"
            return f"{flag} {row.binance_spread_pct:.3f}%"
        if row.binance_online is True:
            return "✅ 在架(休市)"
        return "— 未校验"

    liq_extra = ""
    if bn_verified and bn_liquidity_stats:
        q_n = int(bn_liquidity_stats.get("quoted", 0) or 0)
        w_n = int(bn_liquidity_stats.get("wide_spread", 0) or 0)
        c_n = int(bn_liquidity_stats.get("closed_market", 0) or 0)
        if q_n > 0:
            liq_extra = f" · 实时盘口点差实测 {q_n} 只" + (f"（⚠️ 宽点差 {w_n} 只）" if w_n > 0 else "（全部达标）")
        elif c_n > 0:
            liq_extra = f" · 当前美股休市暂无实时盘口报价（{c_n} 只已核验在架）"

    bn_status_line = (
        f"✅ 币安美股在架已实测校验（可交易 {bn_online_count} 只{liq_extra}）"
        if bn_verified
        else "⚠️ 未校验币安上架状态（本机未配 BINANCE_API_KEY 或离线模式；换股前请在币安或 VPS 上核对上架）"
    )

    lines: List[str] = [
        f"# SOP 观察池量化体检与态势感知报告（{quarter}）",
        "",
        f"> **生成时间**：{now_str} | **数据源**：`{source}` | **扫描范围**：`{scope}`（{scope_cn}，池外实测 **{len(out_pool_rows)}** 只）  ",
        f"> **币安在架校验**：{bn_status_line}  ",
        f"> **当前持仓锁**：{len(held_syms)} 只（{', '.join(sorted(held_syms)) if held_syms else '空仓/未挂载'}）——被淘汰标的若在持仓中，仅禁止开新仓，待追踪止损自然离场后再移出。",
        "",
        "---",
        "",
        "## 一、核心诊断摘要",
        "",
        f"- **美股 34 池体检结果**：`🟢 核心保留` **{sum(1 for r in in_pool_rows if r.verdict == '🟢 核心保留')}** 只 | `🟡 黄牌观察` **{len(yellows)}** 只 | `🔴 建议淘汰` **{len(elims)}** 只 | `🏛️/⚪ ETF` **{sum(1 for r in in_pool_rows if r.category == 'etf_pos')}** 只。",
        f"- **行业集中度红线（≤ {max_sec:.0f}%）**：" + (
            "、".join(f"⚠️ **{s['sector']}** 占比 `{s['weight_pct']:.1f}%`（{s['count']} 只）" for s in over_secs)
            if over_secs else "✅ 全行业占比均控制在上限以内。"
        ),
        f"- **季度建议替换配额**：建议换出 **{len(swaps)}** 对（上限 `{awareness_cfg.get('max_quarterly_swaps', 5)}` 只/季）。",
        f"- **加密 6 币核心池**：全部处于 **{'🟢 核心保留' if all(c.verdict == '🟢 核心保留' for c in crypto_rows) else '存在关注项'}** 状态（季度默认不换币）。",
        "",
        "---",
        "",
        "## 二、现网美股 34 池全量健康评分表（S7 27年冠军排位 + 进20出45缓冲）",
        "",
        "| 代码 | 名称 | 行业 | 排位 | S7量化 | 财报加速 | 态势分 | 综合分 | 缓冲状态 | 日成交额(百万$) | 币安在架/点差 | 平滑度 | 63日ATR% | RS126超额 | 站上EMA200 | 持仓锁 | 判定结论 | 核心原因 |",
        "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :--- |",
    ]

    for r in sorted(in_pool_rows, key=lambda x: (-x.final_score, x.yahoo)):
        lock_s = "🔒持仓" if r.is_held else "—"
        e200_s = "✅" if r.above_ema200 else "❌"
        rsn_s = "；".join(r.reasons[:2])
        rk_s = f"#{r.s7_rank}" if r.s7_rank > 0 else "—"
        fund_s = f"{r.fundamental_tag}({r.fundamental_delta:+.1f})" if r.fundamental_tag and r.fundamental_tag != "—" else "—"
        dv_s = f"{r.med_dollar_vol_126d_m:.0f}M" if r.med_dollar_vol_126d_m > 0 else f"{r.avg_dollar_vol_20d_m:.0f}M"
        lines.append(
            f"| `{r.yahoo}` | {r.cn_name} | {r.sector} | {rk_s} | {r.quant_score:.1f} | {fund_s} | {r.awareness_delta:+.1f} | **{r.final_score:.1f}** | "
            f"{r.buffer_status or '—'} | {dv_s} | {_fmt_bn_cell(r)} | {r.smoothness_pct:.0f} | {r.atr_pct_med63:.2f}% | {r.rs126_excess:+.1f}% | {e200_s} | {lock_s} | {r.verdict} | {rsn_s} |"
        )

    if sector_thermometer:
        lines.extend([
            "",
            "---",
            "",
            "## 二之二、8 大行业主线轮动温度计（全盘扫描视角）",
            "",
            "| 行业主线 | 扫描股数 | 平均S7分 | 平均63日超额 | 平均126日超额 | 站上200日线占比 | 进前30强数 | 领涨代表股 | 景气温度 |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :--- |",
        ])
        for t in sector_thermometer:
            lines.append(
                f"| {t['sector']} | {t['count']} | **{t['avg_s7']:.1f}** | {t['avg_rs63']:+.1f}% | {t['avg_rs126']:+.1f}% | "
                f"{t['above200_pct']:.0f}% | {t['top30_cnt']} 只 | `{', '.join(t['leaders'])}` | {t['temp']} |"
            )

    lines.extend([
        "",
        "---",
        "",
        "## 三、正股行业集中度分布（不含 6 只 ETF）",
        "",
        "| 行业分类 | 标的数量 | 占正股池比例 | 是否超 35% 红线 | 包含标的 |",
        "| :--- | :---: | :---: | :---: | :--- |",
    ])
    for s in sector_stats:
        flag = "⚠️ 超限" if s["overweight"] else "✅ 正常"
        lines.append(f"| {s['sector']} | {s['count']} | {s['weight_pct']:.1f}% | {flag} | `{', '.join(s['tickers'])}` |")

    lines.extend([
        "",
        "---",
        "",
        "## 四、美股全盘海选替补候选与季度建议替换对",
        "",
        "### 4.1 可立即替换的币安在架替补候选（Top 15）" if bn_verified else "### 4.1 池外强势替补候选（Top 15 · ⚠️ 未校验币安上架状态）",
        "",
        "| 代码 | 名称 | 行业 | 排位 | 量化分 | 态势分 | 综合分 | 日成交额(百万$) | 币安在架/点差 | 平滑度 | 63日ATR% | RS63超额 | RS126超额 | 判定 |",
        "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
    ])
    top_out = sorted(
        [r for r in out_pool_rows if r.verdict != "🔭 全盘强势（币安暂未上架）"],
        key=lambda x: (-int(x.verdict == "🌟 建议纳入候选"), -x.final_score),
    )[:15]
    for r in top_out:
        rk_s = f"#{r.s7_rank}" if r.s7_rank > 0 else "—"
        dv_s = f"{r.med_dollar_vol_126d_m:.0f}M" if r.med_dollar_vol_126d_m > 0 else f"{r.avg_dollar_vol_20d_m:.0f}M"
        lines.append(
            f"| `{r.yahoo}` | {r.cn_name} | {r.sector} | {rk_s} | {r.quant_score:.1f} | {r.awareness_delta:+.1f} | **{r.final_score:.1f}** | "
            f"{dv_s} | {_fmt_bn_cell(r)} | {r.smoothness_pct:.0f} | {r.atr_pct_med63:.2f}% | {r.rs63_excess:+.1f}% | {r.rs126_excess:+.1f}% | {r.verdict} |"
        )

    broad_unlisted = sorted(
        [r for r in out_pool_rows if r.verdict == "🔭 全盘强势（币安暂未上架）"],
        key=lambda x: -x.final_score,
    )[:10]
    if broad_unlisted:
        lines.extend([
            "",
            "### 4.2 美股全盘强势龙头追踪榜（暂未在币安上架，Top 10）",
            "",
            "| 代码 | 名称 | 行业 | 综合分 | 平滑度 | 63日ATR% | RS63超额 | RS126超额 | 状态 |",
            "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |",
        ])
        for r in broad_unlisted:
            lines.append(
                f"| `{r.yahoo}` | {r.cn_name} | {r.sector} | **{r.final_score:.1f}** | "
                f"{r.smoothness_pct:.0f} | {r.atr_pct_med63:.2f}% | {r.rs63_excess:+.1f}% | {r.rs126_excess:+.1f}% | {r.verdict} |"
            )

    lines.extend([
        "",
        "### 4.3 季度建议替换对（仅从币安已上架候选中匹配，含行业分散约束）" if bn_verified else "### 4.3 季度建议替换对（⚠️ 未校验币安上架状态，换股前请核对币安上架，含行业分散约束）",
        "",
    ])
    if not swaps:
        lines.append("> ✅ 当前无必须触发替换的标的，本季可维持现网 34 池不变。")
    else:
        lines.extend([
            "| 序号 | 拟换出标的 | 原综合分 / 状态 | 拟换入替补 | 新综合分 / 行业 | 替换依据 |",
            "| :---: | :--- | :---: | :--- | :---: | :--- |",
        ])
        for idx, sw in enumerate(swaps, 1):
            lock_tip = "（🔒持仓中，先禁新开）" if sw["out_is_held"] else ""
            sp_part = f" · 点差={sw['in_binance_spread_pct']:.3f}%" if sw.get("in_binance_spread_pct") is not None else ""
            dv_part = f" · 日成交={sw['in_med_dv126_m']:.0f}M" if (sw.get("in_med_dv126_m") or 0) > 0 else ""
            lines.append(
                f"| {idx} | `{sw['out_yahoo']}` ({sw['out_cn_name']}){lock_tip} | {sw['out_score']:.1f} / {sw['out_verdict']} | "
                f"`{sw['in_yahoo']}` ({sw['in_cn_name']}) | **{sw['in_score']:.1f}** / {sw['in_sector']} | "
                f"ATR%={sw['in_atr_pct']:.2f}% · RS63={sw['in_rs63']:+.1f}% · 平滑度={sw.get('in_smoothness', 0.0):.0f}{dv_part}{sp_part} |"
            )

    lines.extend([
        "",
        "---",
        "",
        "## 五、财报 / 时政 / 热点态势感知参考卡片（仅作软参考）",
        "",
        "| 主题名称 | 景气判断 | 软分权重 | 覆盖标的 | 备忘说明 |",
        "| :--- | :---: | :---: | :--- | :--- |",
    ])
    for th in awareness_cfg.get("themes", []):
        tks = ", ".join(str(x) for x in (th.get("tickers") or []))
        lines.append(
            f"| {th.get('name', '')} | {th.get('stance', '中性')} | {float(th.get('score_delta', 0.0)):+.1f} | `{tks}` | {th.get('note', '')} |"
        )

    lines.extend([
        "",
        "---",
        "",
        "## 六、加密 6 核心币健康体检表",
        "",
        "| 合约代码 | 名称 | 最新收盘 | 63日日线ATR% | 相对BTC 63日RS | 相对BTC 126日RS | 币安24H成交额(百万$) | 币安盘口点差 | 站上EMA200 | 判定结论 | 备注 |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :--- |",
    ])
    for c in crypto_rows:
        e_s = "✅" if c.above_ema200 else "❌"
        v_s = f"{c.vol_24h_m:.0f}M" if c.vol_24h_m is not None else "—"
        sp_s = f"{c.spread_pct:.3f}%" if c.spread_pct is not None else "—"
        lines.append(
            f"| `{c.symbol}` | {c.cn_name} | {c.last_close:.4f} | {c.atr_pct_med63:.2f}% | {c.rs63_vs_btc:+.1f}% | "
            f"{c.rs126_vs_btc:+.1f}% | {v_s} | {sp_s} | {e_s} | {c.verdict} | {c.note} |"
        )
    if crypto_backups:
        bk_str = "、".join(f"`{b['symbol']}` (24H={b['vol_24h_m']:.0f}M, 点差={b['spread_pct']:.3f}%)" for b in crypto_backups)
        lines.append(f"\n> 币安永续高流动性池外备选参考（每半年最多微调 0–1 只）：{bk_str}")

    return "\n".join(lines) + "\n"


def run_screening(
    source: str = "offline",
    scope: str = "auto",
    us_cfg_path: Optional[Path] = None,
    crypto_cfg_path: Optional[Path] = None,
    awareness_path: Optional[Path] = None,
    us_db_path: Optional[str] = None,
    proxy_url: str = "",
    cache_ttl_hours: float = 24.0,
    max_workers: int = 8,
    limit: int = 0,
    enable_fundamentals: bool = True,
) -> Dict[str, Any]:
    """执行完整美股 + 加密观察池只读筛选体检并返回结构化结果与 Markdown 文本。"""
    eff_scope = ("binance_all" if source == "live" else "us_broad") if scope == "auto" else scope
    u_path = us_cfg_path or (BOT_DIR / "config" / "universe_34.yaml")
    c_path = crypto_cfg_path or (BOT_DIR / "config" / "crypto_universe_6.yaml")
    aw_path = awareness_path or (
        (BOT_DIR / "config" / "universe_awareness.yaml")
        if (BOT_DIR / "config" / "universe_awareness.yaml").exists()
        else (BOT_DIR / "config" / "universe_awareness.example.yaml")
    )

    with open(u_path, "r", encoding="utf-8") as f:
        u_raw = yaml.safe_load(f) or {}
    us_universe = [
        SymbolConfig(
            symbol=str(item["symbol"]).upper(),
            yahoo=str(item["yahoo"]).upper(),
            stooq=str(item.get("stooq", "")),
            cn_name=str(item.get("cn_name", item["yahoo"])),
            category=str(item.get("category", "tech_us")),
        )
        for item in (u_raw.get("symbols") or [])
    ]
    awareness_cfg = load_awareness_config(aw_path)
    held_syms = read_open_position_symbols(us_db_path)

    bn_meta: Dict[str, Dict[str, Any]] = {}
    if source == "offline":
        bars_map, spy_bars, out_cands = _load_offline_us_bars(
            awareness_cfg, us_universe, scope=eff_scope, limit=limit,
        )
    else:
        bars_map, spy_bars, out_cands, bn_meta = _load_live_us_bars(
            us_universe, awareness_cfg, scope=eff_scope, proxy_url=proxy_url,
            cache_ttl_hours=cache_ttl_hours, max_workers=max_workers, limit=limit,
        )

    in_pool_rows: List[UsScreenRow] = []
    for u in us_universe:
        b = bars_map.get(u.symbol.upper()) or []
        bm = bn_meta.get(u.symbol.upper(), {})
        row = evaluate_us_symbol(
            symbol=u.symbol,
            yahoo=u.yahoo,
            cn_name=u.cn_name,
            category=u.category,
            sector=infer_sector(u.yahoo, u.category),
            in_pool=True,
            is_held=(u.symbol.upper() in held_syms),
            bars=b,
            spy_bars=spy_bars,
            awareness_cfg=awareness_cfg,
            binance_online=bm.get("online"),
            binance_vol_24h_m=bm.get("vol_24h_m"),
            binance_spread_pct=bm.get("spread_pct"),
        )
        if row is not None:
            in_pool_rows.append(row)

    out_pool_rows: List[UsScreenRow] = []
    for c in out_cands:
        sym = c["symbol"].upper()
        b = bars_map.get(sym) or []
        bm = bn_meta.get(sym, {})
        row = evaluate_us_symbol(
            symbol=sym,
            yahoo=c["yahoo"],
            cn_name=c["cn_name"],
            category=c["category"],
            sector=c["sector"],
            in_pool=False,
            is_held=False,
            bars=b,
            spy_bars=spy_bars,
            awareness_cfg=awareness_cfg,
            binance_online=bm.get("online"),
            binance_vol_24h_m=bm.get("vol_24h_m"),
            binance_spread_pct=bm.get("spread_pct"),
        )
        if row is not None:
            out_pool_rows.append(row)

    # 第一遍先按 27 年总冠军 S7（35%成交额 + 25%半年波幅 + 25%半年强弱 + 15%平滑度）全池横截面排位
    apply_s7_cross_sectional_ranking(in_pool_rows, out_pool_rows, buffer_enter_rank=20, buffer_exit_rank=45)

    # live 模式下对池内正股 + S7 排名前 25 的池外替补，并发补拉 SEC 官方公开财报基本面加速器（7 天缓存，失败安静降级）
    if source == "live" and enable_fundamentals:
        f_cache_dir = BOT_DIR / "data" / "screener_cache"
        cik_map = load_sec_cik_map_cached(f_cache_dir, ttl_hours=168.0, proxy_url=proxy_url)
        if cik_map:
            eq_in = [r for r in in_pool_rows if r.category != "etf_pos"]
            eq_out_top = sorted([r for r in out_pool_rows if r.category != "etf_pos"], key=lambda x: x.s7_rank or 9999)[:25]
            f_targets = eq_in + eq_out_top

            def _fetch_fund(r_obj: UsScreenRow) -> Tuple[UsScreenRow, Dict[str, Any]]:
                return r_obj, fetch_sec_fundamentals_cached(r_obj.yahoo, f_cache_dir, cik_map, ttl_hours=168.0, proxy_url=proxy_url)

            with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, max(1, max_workers))) as f_exec:
                for r_obj, f_data in f_exec.map(_fetch_fund, f_targets):
                    if not f_data:
                        continue
                    r_obj.rev_growth_yoy_pct = f_data.get("rev_growth_yoy_pct")
                    r_obj.eps_growth_yoy_pct = f_data.get("eps_growth_yoy_pct")
                    r_obj.gross_margin_pct = f_data.get("gross_margin_pct")
                    r_obj.fcf_positive = f_data.get("fcf_positive")
                    f_delta, f_tag = score_fundamental_accelerator(
                        r_obj.rev_growth_yoy_pct,
                        r_obj.eps_growth_yoy_pct,
                        r_obj.gross_margin_pct,
                        r_obj.fcf_positive,
                    )
                    r_obj.fundamental_delta = f_delta
                    r_obj.fundamental_tag = f_tag
                    r_obj.final_score = round(max(0.0, min(100.0, r_obj.quant_score + r_obj.awareness_delta + r_obj.fundamental_delta)), 1)

    bn_verified = bool(bn_meta)
    bn_online_count = sum(1 for v in bn_meta.values() if v.get("online"))
    bn_liquidity_stats: Dict[str, Any] = {"probed": 0, "quoted": 0, "closed_market": 0, "wide_spread": 0}
    if source == "live" and bn_verified:
        bn_liquidity_stats = sync_binance_equity_liquidity(
            in_pool_rows, out_pool_rows, proxy_url=proxy_url, max_workers=min(6, max(1, max_workers)), top_out_limit=25,
        )

    max_sec = float(awareness_cfg.get("max_sector_weight_pct", 35.0))
    max_swaps = int(awareness_cfg.get("max_quarterly_swaps", 5))
    sector_stats = compute_sector_breakdown(in_pool_rows, max_sector_weight_pct=max_sec)
    sector_thermometer = compute_sector_rotation_thermometer(in_pool_rows + out_pool_rows)
    swaps = build_us_swap_plan(
        in_pool_rows, out_pool_rows,
        max_swaps=max_swaps, max_sector_weight_pct=max_sec,
        use_buffer=True, buffer_enter_rank=20, buffer_exit_rank=45,
    )
    crypto_rows, crypto_backups = evaluate_crypto_universe(c_path, source=source, proxy_url=proxy_url)

    md = render_markdown_report(
        source=source,
        scope=eff_scope,
        awareness_cfg=awareness_cfg,
        in_pool_rows=in_pool_rows,
        out_pool_rows=out_pool_rows,
        sector_stats=sector_stats,
        swaps=swaps,
        crypto_rows=crypto_rows,
        crypto_backups=crypto_backups,
        held_syms=held_syms,
        bn_verified=bn_verified,
        bn_online_count=bn_online_count,
        sector_thermometer=sector_thermometer,
        bn_liquidity_stats=bn_liquidity_stats,
    )
    return {
        "source": source,
        "scope": eff_scope,
        "scoring_model": "S7_CROSS_SECTIONAL_35_25_25_15",
        "review_quarter": awareness_cfg.get("review_quarter"),
        "held_symbols": sorted(held_syms),
        "in_pool": [asdict(r) for r in in_pool_rows],
        "out_pool": [asdict(r) for r in out_pool_rows],
        "sector_stats": sector_stats,
        "sector_thermometer": sector_thermometer,
        "swaps": swaps,
        "bn_verified": bn_verified,
        "bn_online_count": bn_online_count,
        "bn_liquidity_stats": bn_liquidity_stats,
        "crypto": [asdict(c) for c in crypto_rows],
        "crypto_backups": crypto_backups,
        "markdown": md,
    }


def format_screen_telegram_card(res: Dict[str, Any]) -> str:
    """将筛选结果渲染为紧凑、严格 HTML 转义的中文 Telegram 体检卡片（≤3600 字符）。"""
    in_pool = list(res.get("in_pool") or [])
    out_pool = list(res.get("out_pool") or [])
    swaps = list(res.get("swaps") or [])
    sector_stats = list(res.get("sector_stats") or [])
    sector_therm = list(res.get("sector_thermometer") or [])
    crypto = list(res.get("crypto") or [])
    crypto_backups = list(res.get("crypto_backups") or [])
    held = list(res.get("held_symbols") or [])

    scope_map = {
        "binance_all": "币安全量在架",
        "us_broad": "标普500+纳指100全盘",
        "watchlist": "现网观察池",
    }
    scope_lbl = scope_map.get(str(res.get("scope", "")), str(res.get("scope", "")))
    bn_verified = bool(res.get("bn_verified", False))
    bn_cnt = int(res.get("bn_online_count", 0) or 0)
    bn_liq = res.get("bn_liquidity_stats") or {}
    liq_tag = ""
    if bn_verified and bn_liq:
        qn = int(bn_liq.get("quoted", 0) or 0)
        cn = int(bn_liq.get("closed_market", 0) or 0)
        if qn > 0:
            liq_tag = f"·点差{qn}只"
        elif cn > 0:
            liq_tag = "·休市无盘口"
    bn_lbl = f"✅ 币安在架已校验({bn_cnt}只{liq_tag})" if bn_verified else "⚠️ 未校验币安上架"

    n_green = sum(1 for r in in_pool if r.get("verdict") == "🟢 核心保留")
    n_yellow = sum(1 for r in in_pool if r.get("verdict") == "🟡 黄牌观察")
    elims = [r for r in in_pool if r.get("verdict") == "🔴 建议淘汰"]
    over_secs = [s for s in sector_stats if s.get("overweight")]

    lines: List[str] = [
        f"📋 <b>[SOP 观察池只读体检] ({html.escape(str(res.get('review_quarter', '')))})</b>",
        f"范围: <code>{html.escape(scope_lbl)}</code> (池外实测 {len(out_pool)} 只) | {html.escape(bn_lbl)}",
        f"美股34池: 🟢{n_green} | 🟡{n_yellow} | 🔴{len(elims)} | 持仓锁 {len(held)} 只",
    ]
    if over_secs:
        sec_txt = "、".join(f"{s['sector']} {s['weight_pct']:.1f}%" for s in over_secs)
        lines.append(f"⚠️ 行业超35%: {html.escape(sec_txt)}")
    if sector_therm:
        top_secs = " | ".join(f"{t['sector']}({t['avg_s7']:.0f}分/{t['temp'][:2]})" for t in sector_therm[:3])
        lines.append(f"🌡️ <b>主线领涨行业:</b> {html.escape(top_secs)}")
    if elims:
        elim_txt = ", ".join(f"{r['yahoo']}({r['final_score']:.0f}分)" for r in elims[:8])
        lines.append(f"🔴 建议淘汰: <code>{html.escape(elim_txt)}</code>")

    cands = sorted(
        [r for r in out_pool if r.get("verdict") == "🌟 建议纳入候选"],
        key=lambda x: -float(x.get("final_score", 0.0)),
    )[:5]
    if cands:
        lines.append("")
        lines.append("<b>🌟 Top 5 替补候选 (综合分 / 平滑度 / ATR% / RS63):</b>")
        for r in cands:
            lines.append(
                f"• <code>{html.escape(str(r['yahoo']))}</code>({html.escape(str(r.get('cn_name', ''))[:10])}) "
                f"<b>{float(r['final_score']):.1f}</b> | 平滑{float(r.get('smoothness_pct', 0.0)):.0f} | "
                f"ATR {float(r['atr_pct_med63']):.2f}% | RS {float(r['rs63_excess']):+.1f}%"
            )

    if swaps:
        lines.append("")
        lines.append(f"<b>🔄 建议替换对 ({len(swaps)} 对):</b>")
        for idx, sw in enumerate(swaps[:5], 1):
            lk = "🔒" if sw.get("out_is_held") else ""
            lines.append(
                f"{idx}. <code>{html.escape(str(sw['out_yahoo']))}</code>{lk} → "
                f"<code>{html.escape(str(sw['in_yahoo']))}</code> "
                f"({float(sw['in_score']):.1f}分·平滑{float(sw.get('in_smoothness', 0.0)):.0f}·{html.escape(str(sw['in_sector']))})"
            )

    unlisted = sorted(
        [r for r in out_pool if r.get("verdict") == "🔭 全盘强势（币安暂未上架）"],
        key=lambda x: -float(x.get("final_score", 0.0)),
    )[:3]
    if unlisted:
        ul_txt = "、".join(f"{r['yahoo']}({float(r['final_score']):.0f}分/平滑{float(r.get('smoothness_pct', 0.0)):.0f})" for r in unlisted)
        lines.append(f"🔭 <b>全盘强势待币安上架 Top3:</b> {html.escape(ul_txt)}")

    cr_ok = all(c.get("verdict") == "🟢 核心保留" for c in crypto)
    lines.append("")
    lines.append(f"🪙 <b>加密6核:</b> {'🟢 全部健康保留' if cr_ok else '🟡 存在流动性关注项'}")
    if crypto_backups:
        bk_txt = "、".join(f"{b['symbol']}({b['vol_24h_m']:.0f}M)" for b in crypto_backups[:3])
        lines.append(f"   备选参考: <code>{html.escape(bk_txt)}</code>")

    card = "\n".join(lines)
    if len(card) > 3600:
        card = card[:3580].rstrip() + "\n...（完整报告已落盘）"
    return card


def main() -> None:
    parser = argparse.ArgumentParser(description="SOP 季度观察池只读筛选与态势感知工具")
    parser.add_argument("--source", choices=["offline", "live"], default="offline", help="数据源：offline(本地历史库) | live(Yahoo+币安)")
    parser.add_argument("--scope", choices=["auto", "binance_all", "us_broad", "watchlist"], default="auto", help="扫描范围：auto / binance_all(币安全量美股) / us_broad(标普500+纳指100全盘) / watchlist(仅观察池)")
    parser.add_argument("--awareness", type=str, default=None, help="态势感知 YAML 路径")
    parser.add_argument("--us-db", type=str, default=str(BOT_DIR / "data" / "sop_bot.db"), help="美股状态库路径（只读持仓锁）")
    parser.add_argument("--proxy", type=str, default="", help="HTTP 代理（可选）")
    parser.add_argument("--cache-ttl-hours", type=float, default=24.0, help="live 模式日线缓存有效小时数（默认 24）")
    parser.add_argument("--max-workers", type=int, default=8, help="live 模式并发拉取线程数（默认 8）")
    parser.add_argument("--limit", type=int, default=0, help="限制池外候选最大扫描数量（0=不限制）")
    parser.add_argument("--out", type=str, default=None, help="输出 Markdown 报告路径")
    parser.add_argument("--json-out", type=str, default=None, help="输出 JSON 路径")
    parser.add_argument("--notify", action="store_true", help="将简明中文摘要推送到 Telegram")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    res = run_screening(
        source=args.source,
        scope=args.scope,
        awareness_path=Path(args.awareness) if args.awareness else None,
        us_db_path=args.us_db,
        proxy_url=args.proxy,
        cache_ttl_hours=args.cache_ttl_hours,
        max_workers=args.max_workers,
        limit=args.limit,
    )

    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(res["markdown"], encoding="utf-8")
        print(f"Markdown 报告已生成: {out_p}")
    else:
        print(res["markdown"])

    if args.json_out:
        jp = Path(args.json_out)
        jp.parent.mkdir(parents=True, exist_ok=True)
        payload = {k: v for k, v in res.items() if k != "markdown"}
        jp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.notify:
        notifier = TelegramNotifier(proxy_url=args.proxy)
        notifier.send_message(format_screen_telegram_card(res))
        notifier.flush()


if __name__ == "__main__":
    main()
