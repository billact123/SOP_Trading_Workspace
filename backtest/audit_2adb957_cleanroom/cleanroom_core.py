"""独立洁净室量化审计核心引擎（针对提交 2adb957）。

硬性洁净室纪律：
1. 绝对不 import 任何待审研究脚本（run_crypto_v7_phase1_research / run_us_v4_phase2_research / run_joint_phase3_diagnostics）、
   不 import 任何旧回测脚本（run_deployed_ef3b079_master_backtest / us_engine），亦不 import 任何 bot/ 生产模块。
2. 仅使用 Python 标准库与 numpy，直接从 backtest/data/ 原始 CSV 文件从零独立计算全部技术指标、因果对齐与账户撮合。
"""
from __future__ import annotations

import bisect
import csv
import json
import math
import random
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_CRYPTO_4H = ROOT_DIR / "backtest" / "data" / "v6_longterm"
DATA_CRYPTO_AUDIT = ROOT_DIR / "backtest" / "data" / "crypto_v8_audit"
DATA_US_27Y = ROOT_DIR / "backtest" / "data" / "us_27y_audit"

CORE6 = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "LINKUSDT", "SUIUSDT"]
OOS6 = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "LINKUSDT", "ADAUSDT", "XRPUSDT"]

# ── 1. 自定义 8 行业映射（复刻 universe_screener.py 口径）vs 官方标准 GICS 11 行业映射 ──
CUSTOM_8_SECTOR_MAP: Dict[str, str] = {
    "NVDAUSDT": "半导体与AI算力", "AVGOUSDT": "半导体与AI算力", "TSMUSDT": "半导体与AI算力",
    "AMDUSDT": "半导体与AI算力", "QCOMUSDT": "半导体与AI算力", "INTCUSDT": "半导体与AI算力",
    "ARMUSDT": "半导体与AI算力", "MUUSDT": "半导体与AI算力", "MRVLUSDT": "半导体与AI算力",
    "DELLUSDT": "半导体与AI算力", "AMATUSDT": "半导体与AI算力", "KLACUSDT": "半导体与AI算力",
    "LRCXUSDT": "半导体与AI算力", "TXNUSDT": "半导体与AI算力", "CSCOUSDT": "半导体与AI算力",
    "HPQUSDT": "半导体与AI算力", "NOKUSDT": "半导体与AI算力", "XRXUSDT": "半导体与AI算力",
    "AAPLUSDT": "大型科技与云计算", "MSFTUSDT": "大型科技与云计算", "AMZNUSDT": "大型科技与云计算",
    "GOOGLUSDT": "大型科技与云计算", "METAUSDT": "大型科技与云计算", "ORCLUSDT": "大型科技与云计算",
    "IBM_USDT": "大型科技与云计算",
    "PLTRUSDT": "软件与网络安全", "CRWDUSDT": "软件与网络安全", "ADBEUSDT": "软件与网络安全",
    "DOCUUSDT": "软件与网络安全", "ZM_USDT": "软件与网络安全", "U_USDT": "软件与网络安全",
    "SNAPUSDT": "通信与媒体",
    "TSLAUSDT": "消费与零售", "BABAUSDT": "消费与零售", "PDDUSDT": "消费与零售",
    "CCLUSDT": "消费与零售", "WMTUSDT": "消费与零售", "COSTUSDT": "消费与零售",
    "NKEUSDT": "消费与零售", "HD_USDT": "消费与零售", "LOWUSDT": "消费与零售",
    "MCDUSDT": "消费与零售", "SBUXUSDT": "消费与零售", "KO_USDT": "消费与零售",
    "PEPUSDT": "消费与零售", "PG_USDT": "消费与零售", "F_USDT": "消费与零售",
    "BYNDUSDT": "消费与零售", "CHWYUSDT": "消费与零售", "ETSYUSDT": "消费与零售",
    "LCIDUSDT": "消费与零售", "NIOUSDT": "消费与零售", "PTONUSDT": "消费与零售",
    "RIVNUSDT": "消费与零售",
    "NFLXUSDT": "通信与媒体", "DISUSDT": "通信与媒体", "T_USDT": "通信与媒体", "VZ_USDT": "通信与媒体",
    "LLYUSDT": "医药与医疗", "MRNAUSDT": "医药与医疗", "UNHUSDT": "医药与医疗",
    "JNJUSDT": "医药与医疗", "ABBVUSDT": "医药与医疗", "MRKUSDT": "医药与医疗",
    "PFEUSDT": "医药与医疗", "GILDUSDT": "医药与医疗", "DHRUSDT": "医药与医疗",
    "MDTUSDT": "医药与医疗", "TMOUSDT": "医药与医疗", "TDOCUSDT": "医药与医疗",
    "JPMUSDT": "金融与投行", "GSUSDT": "金融与投行", "BRKBUSDT": "金融与投行",
    "RKTUSDT": "金融与投行", "V_USDT": "金融与投行", "MA_USDT": "金融与投行",
    "COINUSDT": "金融与投行", "HOODUSDT": "金融与投行", "BACUSDT": "金融与投行",
    "WFCUSDT": "金融与投行", "C_USDT": "金融与投行", "AXPUSDT": "金融与投行",
    "BLKUSDT": "金融与投行", "AIGUSDT": "金融与投行", "PYPLUSDT": "金融与投行",
    "XYZUSDT": "金融与投行",
    "XOMUSDT": "工业与能源电力", "CATUSDT": "工业与能源电力", "CVXUSDT": "工业与能源电力",
    "COPUSDT": "工业与能源电力", "SLBUSDT": "工业与能源电力", "BA_USDT": "工业与能源电力",
    "RTXUSDT": "工业与能源电力", "GE_USDT": "工业与能源电力", "HONUSDT": "工业与能源电力",
    "DE_USDT": "工业与能源电力", "MMMUSDT": "工业与能源电力", "UNPUSDT": "工业与能源电力",
    "UPSUSDT": "工业与能源电力",
    "QQQUSDT": "正向指数ETF", "SPYUSDT": "正向指数ETF", "IWMUSDT": "正向指数ETF",
    "SMHUSDT": "正向指数ETF", "SOXLUSDT": "正向指数ETF", "TQQQUSDT": "正向指数ETF",
}

# 标准 S&P / MSCI 官方 GICS 11 大一级行业映射（消除人为将科技拆成 3 个子行业的自由度）
OFFICIAL_GICS11_SECTOR_MAP: Dict[str, str] = {
    # Information Technology (半导体 + 硬件 + 软件 + IT服务全部归属同一 GICS 一级行业)
    "NVDAUSDT": "Information Technology", "AVGOUSDT": "Information Technology", "TSMUSDT": "Information Technology",
    "AMDUSDT": "Information Technology", "QCOMUSDT": "Information Technology", "INTCUSDT": "Information Technology",
    "ARMUSDT": "Information Technology", "MUUSDT": "Information Technology", "MRVLUSDT": "Information Technology",
    "DELLUSDT": "Information Technology", "AMATUSDT": "Information Technology", "KLACUSDT": "Information Technology",
    "LRCXUSDT": "Information Technology", "TXNUSDT": "Information Technology", "CSCOUSDT": "Information Technology",
    "HPQUSDT": "Information Technology", "NOKUSDT": "Information Technology", "XRXUSDT": "Information Technology",
    "AAPLUSDT": "Information Technology", "MSFTUSDT": "Information Technology", "ORCLUSDT": "Information Technology",
    "IBM_USDT": "Information Technology", "PLTRUSDT": "Information Technology", "CRWDUSDT": "Information Technology",
    "ADBEUSDT": "Information Technology", "DOCUUSDT": "Information Technology", "ZM_USDT": "Information Technology",
    "U_USDT": "Information Technology",
    # Communication Services
    "GOOGLUSDT": "Communication Services", "METAUSDT": "Communication Services", "NFLXUSDT": "Communication Services",
    "DISUSDT": "Communication Services", "SNAPUSDT": "Communication Services", "T_USDT": "Communication Services",
    "VZ_USDT": "Communication Services",
    # Consumer Discretionary
    "AMZNUSDT": "Consumer Discretionary", "TSLAUSDT": "Consumer Discretionary", "BABAUSDT": "Consumer Discretionary",
    "PDDUSDT": "Consumer Discretionary", "CCLUSDT": "Consumer Discretionary", "NKEUSDT": "Consumer Discretionary",
    "HD_USDT": "Consumer Discretionary", "LOWUSDT": "Consumer Discretionary", "MCDUSDT": "Consumer Discretionary",
    "SBUXUSDT": "Consumer Discretionary", "F_USDT": "Consumer Discretionary", "CHWYUSDT": "Consumer Discretionary",
    "ETSYUSDT": "Consumer Discretionary", "LCIDUSDT": "Consumer Discretionary", "NIOUSDT": "Consumer Discretionary",
    "PTONUSDT": "Consumer Discretionary", "RIVNUSDT": "Consumer Discretionary",
    # Consumer Staples
    "WMTUSDT": "Consumer Staples", "COSTUSDT": "Consumer Staples", "KO_USDT": "Consumer Staples",
    "PEPUSDT": "Consumer Staples", "PG_USDT": "Consumer Staples", "BYNDUSDT": "Consumer Staples",
    # Health Care
    "LLYUSDT": "Health Care", "MRNAUSDT": "Health Care", "UNHUSDT": "Health Care",
    "JNJUSDT": "Health Care", "ABBVUSDT": "Health Care", "MRKUSDT": "Health Care",
    "PFEUSDT": "Health Care", "GILDUSDT": "Health Care", "DHRUSDT": "Health Care",
    "MDTUSDT": "Health Care", "TMOUSDT": "Health Care", "TDOCUSDT": "Health Care",
    # Financials (注：2023 GICS 修订后 V/MA/PYPL/SQ(XYZ) 均由 IT 划归 Financials)
    "JPMUSDT": "Financials", "GSUSDT": "Financials", "BRKBUSDT": "Financials",
    "RKTUSDT": "Financials", "V_USDT": "Financials", "MA_USDT": "Financials",
    "COINUSDT": "Financials", "HOODUSDT": "Financials", "BACUSDT": "Financials",
    "WFCUSDT": "Financials", "C_USDT": "Financials", "AXPUSDT": "Financials",
    "BLKUSDT": "Financials", "AIGUSDT": "Financials", "PYPLUSDT": "Financials",
    "XYZUSDT": "Financials",
    # Energy
    "XOMUSDT": "Energy", "CVXUSDT": "Energy", "COPUSDT": "Energy", "SLBUSDT": "Energy",
    # Industrials
    "CATUSDT": "Industrials", "BA_USDT": "Industrials", "RTXUSDT": "Industrials",
    "GE_USDT": "Industrials", "HONUSDT": "Industrials", "DE_USDT": "Industrials",
    "MMMUSDT": "Industrials", "UNPUSDT": "Industrials", "UPSUSDT": "Industrials",
    # ETFs
    "QQQUSDT": "ETF", "SPYUSDT": "ETF", "IWMUSDT": "ETF",
    "SMHUSDT": "ETF", "SOXLUSDT": "ETF", "TQQQUSDT": "ETF",
}


# ── 2. 基础指标计算原语（纯洁净室实现）──────────────────────────────────────
def cr_sma(arr: List[float], length: int) -> List[float]:
    n = len(arr)
    out = [math.nan] * n
    s = 0.0
    vc = 0
    for i, x in enumerate(arr):
        if math.isnan(x):
            s = 0.0
            vc = 0
            continue
        s += x
        vc += 1
        if i >= length and not math.isnan(arr[i - length]):
            s -= arr[i - length]
        if vc >= length:
            out[i] = s / length
    return out


def cr_ema(arr: List[float], length: int) -> List[float]:
    n = len(arr)
    out = [math.nan] * n
    k = 2.0 / (length + 1.0)
    s = 0.0
    c = 0
    seeded = False
    for i, x in enumerate(arr):
        if math.isnan(x):
            s = 0.0
            c = 0
            seeded = False
            continue
        if not seeded:
            s += x
            c += 1
            if c == length:
                out[i] = s / length
                seeded = True
        else:
            out[i] = k * x + (1.0 - k) * out[i - 1]
    return out


def cr_rma(arr: List[float], length: int) -> List[float]:
    n = len(arr)
    out = [math.nan] * n
    s = 0.0
    c = 0
    seeded = False
    for i, x in enumerate(arr):
        if math.isnan(x):
            s = 0.0
            c = 0
            seeded = False
            continue
        if not seeded:
            s += x
            c += 1
            if c == length:
                out[i] = s / length
                seeded = True
        else:
            out[i] = (out[i - 1] * (length - 1) + x) / length
    return out


def cr_stdev_pop(arr: List[float], length: int) -> List[float]:
    n = len(arr)
    out = [math.nan] * n
    for i in range(length - 1, n):
        seg = arr[i - length + 1 : i + 1]
        if any(math.isnan(v) for v in seg):
            continue
        m = sum(seg) / length
        out[i] = math.sqrt(sum((v - m) ** 2 for v in seg) / length)
    return out


def cr_highest_prev(arr: List[float], length: int) -> List[float]:
    n = len(arr)
    out = [math.nan] * n
    for i in range(length, n):
        out[i] = max(arr[i - length : i])
    return out


def cr_lowest_prev(arr: List[float], length: int) -> List[float]:
    n = len(arr)
    out = [math.nan] * n
    for i in range(length, n):
        out[i] = min(arr[i - length : i])
    return out


def cr_rsi_closes(closes: List[float], length: int) -> List[float]:
    """Wilder RSI（索引 0 涨跌置 0，前 length 根均值种子，与 Pine ta.rsi / C# 引擎一致）。"""
    n = len(closes)
    out = [math.nan] * n
    if n <= length:
        return out
    g = [0.0] * n
    l = [0.0] * n
    for i in range(1, n):
        d = closes[i] - closes[i - 1]
        g[i] = d if d > 0.0 else 0.0
        l[i] = -d if d < 0.0 else 0.0
    ag = cr_rma(g, length)
    al = cr_rma(l, length)
    for i in range(n):
        if not math.isnan(ag[i]) and not math.isnan(al[i]):
            if al[i] == 0.0:
                out[i] = 50.0 if ag[i] == 0.0 else 100.0
            else:
                out[i] = 100.0 - 100.0 / (1.0 + ag[i] / al[i])
    return out


def cr_rsi_us(closes: List[float], length: int) -> List[float]:
    """美股日线 Wilder RSI（从 i=1..length 的 length 个差分起步做种子，对齐美股 C# 认证基准）。"""
    n = len(closes)
    out = [math.nan] * n
    if n <= length:
        return out
    ag = al = 0.0
    for i in range(1, length + 1):
        d = closes[i] - closes[i - 1]
        if d > 0:
            ag += d
        else:
            al -= d
    ag /= length
    al /= length
    out[length] = 100.0 if al == 0 else (0.0 if ag == 0 else 100.0 - 100.0 / (1.0 + ag / al))
    for i in range(length + 1, n):
        d = closes[i] - closes[i - 1]
        ag = (ag * (length - 1) + (d if d > 0 else 0.0)) / length
        al = (al * (length - 1) + (-d if d < 0 else 0.0)) / length
        out[i] = 100.0 if al == 0 else (0.0 if ag == 0 else 100.0 - 100.0 / (1.0 + ag / al))
    return out


# ── 3. 净值曲线评价函数（洁净室独立实现）────────────────────────────────────
def summarize_curve(dates: List[str], eq: List[float], bars_per_year: float = 252.0) -> Dict[str, Any]:
    if not eq or len(eq) < 2:
        return {}
    n = len(eq)
    yrs = max(0.25, n / bars_per_year)
    ret_pct = (eq[-1] / eq[0] - 1.0) * 100.0
    cagr_pct = ((eq[-1] / eq[0]) ** (1.0 / yrs) - 1.0) * 100.0
    rets = [(eq[i] - eq[i - 1]) / eq[i - 1] for i in range(1, n) if eq[i - 1] > 0]

    peak = eq[0]
    peak_i = 0
    maxdd = 0.0
    maxuw = 0
    dds: List[float] = []
    for i, v in enumerate(eq):
        if v >= peak:
            peak = v
            peak_i = i
        dd = (peak - v) / peak if peak > 0 else 0.0
        dds.append(dd)
        if dd > maxdd:
            maxdd = dd
        if i - peak_i > maxuw:
            maxuw = i - peak_i

    mean = sum(rets) / len(rets) if rets else 0.0
    sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / max(1, len(rets) - 1)) if rets else 0.0
    sharpe = (mean / sd * math.sqrt(bars_per_year)) if sd > 1e-12 else 0.0
    dn = [r for r in rets if r < 0]
    dsd = math.sqrt(sum(r * r for r in dn) / len(dn)) if dn else 0.0
    sortino = (mean / dsd * math.sqrt(bars_per_year)) if dsd > 1e-12 else 0.0
    ulcer = math.sqrt(sum(d * d for d in dds) / len(dds)) * 100.0 if dds else 0.0

    yearly: Dict[str, Dict[str, float]] = {}
    yr_seq: Dict[str, List[float]] = {}
    for i, d in enumerate(dates):
        y = d[:4]
        if y not in yr_seq:
            yr_seq[y] = [eq[i - 1] if i > 0 else eq[0]]
        yr_seq[y].append(eq[i])
    for y, seq in yr_seq.items():
        y_ret = (seq[-1] / seq[0] - 1.0) * 100.0 if seq[0] > 0 else 0.0
        pk_y = seq[0]
        mdd_y = 0.0
        for v in seq:
            pk_y = max(pk_y, v)
            if pk_y > 0:
                mdd_y = max(mdd_y, (pk_y - v) / pk_y * 100.0)
        yearly[y] = {"ret_pct": round(y_ret, 2), "maxdd_pct": round(mdd_y, 2)}

    maxdd_pct = maxdd * 100.0
    calmar = (cagr_pct / maxdd_pct) if maxdd_pct > 1e-9 else 0.0
    months_per_bar = 12.0 / bars_per_year
    return {
        "start_date": dates[0],
        "end_date": dates[-1],
        "years": round(yrs, 2),
        "ret_pct": round(ret_pct, 2),
        "cagr_pct": round(cagr_pct, 2),
        "maxdd_pct": round(maxdd_pct, 2),
        "calmar": round(calmar, 2),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "ulcer": round(ulcer, 2),
        "maxuw_bars": maxuw,
        "maxuw_months": round(maxuw * months_per_bar, 1),
        "yearly": yearly,
        "_rets": rets,
    }


# ── 4. 加密 4H 洁净室数据结构与独立回测引擎 ──────────────────────────────────
@dataclass
class CrBar4H:
    open_ms: int
    close_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    utc_key: int
    date_str: str
    is_wknd: bool


def load_crypto_4h_csv(path: Path, max_date_inclusive: Optional[str] = None) -> List[CrBar4H]:
    out: List[CrBar4H] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            ot = int(row["open_time"])
            ct = int(row["close_time"])
            dt = datetime.fromtimestamp(ot / 1000.0, tz=timezone.utc)
            ds = dt.strftime("%Y-%m-%d")
            if max_date_inclusive is not None and ds > max_date_inclusive:
                continue
            out.append(
                CrBar4H(
                    open_ms=ot,
                    close_ms=ct,
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row["volume"]),
                    utc_key=dt.year * 10000 + dt.month * 100 + dt.day,
                    date_str=ds,
                    is_wknd=(dt.weekday() >= 5),
                )
            )
    return out


def load_funding_csv(path: Path, max_ms_inclusive: Optional[int] = None) -> Tuple[List[int], List[float]]:
    times: List[int] = []
    rates: List[float] = []
    if not path.exists():
        return times, rates
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            t = int(row["fundingTime"])
            if max_ms_inclusive is not None and t > max_ms_inclusive:
                continue
            times.append(t)
            rates.append(float(row["fundingRate"]))
    return times, rates


def agg_utc_1d(bars_4h: List[CrBar4H]) -> List[CrBar4H]:
    out: List[CrBar4H] = []
    cur_k = -1
    acc: Optional[CrBar4H] = None
    for b in bars_4h:
        if cur_k != -1 and b.utc_key != cur_k and acc is not None:
            out.append(acc)
        if b.utc_key != cur_k or acc is None:
            acc = CrBar4H(b.open_ms, b.close_ms, b.open, b.high, b.low, b.close, b.volume, b.utc_key, b.date_str, b.is_wknd)
            cur_k = b.utc_key
        else:
            acc.high = max(acc.high, b.high)
            acc.low = min(acc.low, b.low)
            acc.close = b.close
            acc.close_ms = b.close_ms
            acc.volume += b.volume
    if acc is not None:
        out.append(acc)
    return out


def cr_atr_4h(bars: List[CrBar4H], length: int = 14) -> List[float]:
    tr = [0.0] * len(bars)
    for i, b in enumerate(bars):
        if i == 0:
            tr[i] = b.high - b.low
        else:
            pc = bars[i - 1].close
            tr[i] = max(b.high - b.low, abs(b.high - pc), abs(b.low - pc))
    return cr_rma(tr, length)


def cr_adx_4h(bars: List[CrBar4H], length: int = 14) -> List[float]:
    n = len(bars)
    tr = [0.0] * n
    dmp = [0.0] * n
    dmm = [0.0] * n
    for i in range(1, n):
        pc = bars[i - 1].close
        tr[i] = max(bars[i].high - bars[i].low, abs(bars[i].high - pc), abs(bars[i].low - pc))
        up = bars[i].high - bars[i - 1].high
        dn = bars[i - 1].low - bars[i].low
        dmp[i] = up if (up > dn and up > 0.0) else 0.0
        dmm[i] = dn if (dn > up and dn > 0.0) else 0.0
    if n > 0:
        tr[0] = bars[0].high - bars[0].low
    atr = cr_rma(tr, length)
    smp = cr_rma(dmp, length)
    smm = cr_rma(dmm, length)
    dx = [math.nan] * n
    for i in range(n):
        if not math.isnan(atr[i]) and atr[i] > 0.0 and not math.isnan(smp[i]) and not math.isnan(smm[i]):
            pdi = 100.0 * smp[i] / atr[i]
            mdi = 100.0 * smm[i] / atr[i]
            s = pdi + mdi
            dx[i] = (100.0 * abs(pdi - mdi) / s) if s > 0.0 else 0.0
    return cr_rma(dx, length)


class CleanCoinData:
    def __init__(self, sym: str, bars_4h: List[CrBar4H], btc_1d: List[CrBar4H], dc_len: int = 40) -> None:
        self.sym = sym
        self.b4h = bars_4h
        self.b1d = agg_utc_1d(bars_4h)
        m = len(self.b1d)
        dc = [b.close for b in self.b1d]
        de10 = cr_ema(dc, 10)
        de34 = cr_ema(dc, 34)
        dadx = cr_adx_4h(self.b1d, 14)

        drs63 = [0.0] * m
        btc_map = {b.utc_key: idx for idx, b in enumerate(btc_1d)}
        for i in range(63, m):
            my_r = (dc[i] - dc[i - 63]) / dc[i - 63]
            bi = btc_map.get(self.b1d[i].utc_key, -1)
            if bi >= 63:
                drs63[i] = my_r - (btc_1d[bi].close - btc_1d[bi - 63].close) / btc_1d[bi - 63].close
            else:
                drs63[i] = my_r

        n = len(bars_4h)
        hc = [b.close for b in bars_4h]
        hh = [b.high for b in bars_4h]
        hl = [b.low for b in bars_4h]
        hv = [b.volume for b in bars_4h]
        self.idx4h = {b.open_ms: i for i, b in enumerate(bars_4h)}
        self.e200 = cr_ema(hc, 200)
        self.atr14 = cr_atr_4h(bars_4h, 14)
        self.bb_m = cr_sma(hc, 20)
        self.bb_s = cr_stdev_pop(hc, 20)
        self.rsi7 = cr_rsi_closes(hc, 7)
        self.vol_sma20 = cr_sma(hv, 20)
        self.hh = cr_highest_prev(hh, dc_len)
        self.ll = cr_lowest_prev(hl, dc_len)

        self.day_ready = [False] * n
        self.day_bull = [False] * n
        self.day_bear = [False] * n
        self.day_adx14 = [math.nan] * n
        self.rs63 = [0.0] * n
        ptr = -1
        for i in range(n):
            k = bars_4h[i].utc_key
            while ptr + 1 < m and self.b1d[ptr + 1].utc_key < k:
                ptr += 1
            if ptr >= 0:
                self.day_adx14[i] = dadx[ptr]
                self.rs63[i] = drs63[ptr]
                if not math.isnan(de10[ptr]) and not math.isnan(de34[ptr]):
                    self.day_ready[i] = True
                    self.day_bull[i] = dc[ptr] > de34[ptr] and de10[ptr] > de34[ptr]
                    self.day_bear[i] = dc[ptr] < de34[ptr] and de10[ptr] < de34[ptr]


def build_clean_btc_atrp_map(btc_4h: List[CrBar4H]) -> Dict[int, float]:
    b1d = agg_utc_1d(btc_4h)
    a14 = cr_atr_4h(b1d, 14)
    dkeys = [b.utc_key for b in b1d]
    datrp = [(a14[i] / b1d[i].close) if (not math.isnan(a14[i]) and b1d[i].close > 0) else math.nan for i in range(len(b1d))]
    out: Dict[int, float] = {}
    ukeys = sorted({b.utc_key for b in btc_4h})
    j = -1
    for dk in ukeys:
        while j + 1 < len(dkeys) and dkeys[j + 1] < dk:
            j += 1
        out[dk] = datrp[j] if j >= 0 else math.nan
    return out


@dataclass
class CleanCryptoCfg:
    code: str = "V0_BASE"
    risk_pct: float = 0.0143
    fee_side: float = 0.0005
    sl_slip: float = 0.0020
    extra_all_exit_slip: float = 0.0  # 对所有出场额外加滑点（水下期扰动测试用）
    dd_throttle: bool = True
    d1: float = 0.18
    d2: float = 0.28
    m1: float = 0.65
    m2: float = 0.35
    breaker_dd: float = 0.40
    # C1 / C2 / C3 全量参数
    max_same_dir: int = 3
    same_dir_scales: Tuple[float, float, float] = (1.0, 1.0, 1.0)
    loss_cooldown_bars: int = 4
    btc_atr_low_thr: float = 0.0
    btc_atr_high_thr: float = 0.0
    btc_vol_risk_mult: float = 0.70
    dc_len: int = 40
    dc_min_adx: float = 0.0
    dc_vol_mult: float = 1.2
    dc_trail_long: float = 3.5
    dc_trail_short: float = 3.5
    dc_be_r: float = 0.0
    dc_be_offset_r: float = 0.10
    # HIGH_WICK: 原脚本逻辑(盘中high>=1.5R于收盘移SL，次根生效)
    # HIGH_WICK_LIVE_BREACH: 实盘同构逻辑(若收盘已跌破新保本线，实盘 replace_stop_loss_atomic 立即按收盘市价保护平仓!)
    # CLOSE_CONFIRMED: 保守收盘确认(4H收盘价 close>=1.5R 才移保本，100%免疫-2021)
    be_trigger_mode: str = "HIGH_WICK"
    dc_max_slots: int = 3
    dc_risk_mult: float = 1.0
    fund_mode: str = "NONE"
    fund_thr: float = 0.0005
    fund_scale_mult: float = 0.50
    short_risk_mult: float = 1.0
    # 审计对抗参数
    synthetic_8h_fund_rate: Optional[float] = None  # 若设置(如 0.0001 = 1bp/8h)，无历史费率时按每8h合成资金费
    synthetic_fund_short_receives: bool = True      # True=正费率多付空收; False=多空双向对称摩擦扣费(极端压力)
    exclude_symbols: Set[str] = field(default_factory=set)


def run_clean_crypto(
    coins_by_dc: Dict[int, Dict[str, CleanCoinData]],
    btc_atrp_map: Dict[int, float],
    funding_by_sym: Dict[str, Tuple[List[int], List[float]]],
    start_ms: int,
    end_ms: int,
    cfg: CleanCryptoCfg,
    record_details: bool = False,
) -> Dict[str, Any]:
    coins = {s: c for s, c in coins_by_dc[cfg.dc_len].items() if s not in cfg.exclude_symbols}
    all_ts = sorted({b.open_ms for cd in coins.values() for b in cd.b4h if start_ms <= b.open_ms < end_ms})

    eq = 10000.0
    peak = eq
    latched = False
    trips = 0
    trades = 0
    wins = 0
    gross_win = 0.0
    gross_loss = 0.0
    total_funding = 0.0

    open_map: Dict[str, Dict[str, Any]] = {}
    pending: List[Dict[str, Any]] = []
    last_sig: Dict[str, int] = {}
    last_loss_bar: Dict[str, int] = {}

    daily_eq: Dict[str, float] = {}
    daily_free: Dict[str, float] = {}
    bars_4h_eq: List[float] = []
    pnl_by_sym: Dict[str, float] = {s: 0.0 for s in coins}
    trades_by_sym: Dict[str, int] = {s: 0 for s in coins}
    trade_log: List[Dict[str, Any]] = []
    signal_trace: List[Tuple[int, str, int, float]] = []

    be_armed_trades = 0
    be_immediate_breach_bars = 0

    def calc_funding(sym: str, entry_ms: int, exit_ms: int, direction: int, notional: float) -> float:
        fs = funding_by_sym.get(sym)
        has_real = False
        sr = 0.0
        if fs and fs[0]:
            times, rates = fs
            i = bisect.bisect_right(times, entry_ms)
            while i < len(times) and times[i] <= exit_ms:
                sr += rates[i]
                has_real = True
                i += 1
        if has_real:
            return (notional * sr) if direction == 1 else (-notional * sr)
        if cfg.synthetic_8h_fund_rate is not None and exit_ms > entry_ms:
            # 统计 (entry_ms, exit_ms] 内跨越的 UTC 00:00 / 08:00 / 16:00 结算点数
            eight_h = 8 * 3600 * 1000
            first_settle = ((entry_ms // eight_h) + 1) * eight_h
            n_settles = max(0, (exit_ms - first_settle) // eight_h + 1) if exit_ms >= first_settle else 0
            tot_r = n_settles * cfg.synthetic_8h_fund_rate
            if cfg.synthetic_fund_short_receives:
                return (notional * tot_r) if direction == 1 else (-notional * tot_r)
            return notional * abs(tot_r)
        return 0.0

    def get_causal_fund(sym: str, close_ms: int, n_p: int) -> Optional[float]:
        fs = funding_by_sym.get(sym)
        if not fs or not fs[0]:
            return None
        times, rates = fs
        idx = bisect.bisect_right(times, close_ms) - 1
        if idx < 0 or (close_ms - times[idx] > 24 * 3600 * 1000):
            return None
        st = max(0, idx - n_p + 1)
        w = rates[st : idx + 1]
        return sum(w) / len(w) if w else None

    for ts in all_ts:
        cur_mtm = eq
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                cur_mtm += p["dir"] * p["qty"] * (cd.b4h[bi].open - p["entry"])
        risk_mult = 1.0
        if cfg.dd_throttle and peak > 0 and (not latched):
            dd_now = (peak - cur_mtm) / peak
            if dd_now >= cfg.d2:
                risk_mult = cfg.m2
            elif dd_now >= cfg.d1:
                risk_mult = cfg.m1

        # 1) 执行挂单（次根 4H 开盘成交）
        if pending and (not latched):
            due = sorted([p for p in pending if p["entry_ms"] == ts], key=lambda x: -x["score"])
            pending = [p for p in pending if p["entry_ms"] > ts]
            for c in due:
                if c["sym"] in open_map or len(open_map) >= 3:
                    continue
                d = c["dir"]
                same_dir_cnt = sum(1 for op in open_map.values() if op["dir"] == d)
                if same_dir_cnt >= cfg.max_same_dir:
                    continue
                if c["eng"] == "DC":
                    dc_cnt = sum(1 for op in open_map.values() if op["eng"] == "DC")
                    if dc_cnt >= cfg.dc_max_slots:
                        continue
                ent = c["entry_open"]
                dist = (ent - c["sl"]) if d == 1 else (c["sl"] - ent)
                if dist <= 0 or dist < 0.5 * c["atr"] or dist > 5.0 * c["atr"]:
                    continue
                cur_not = sum(p["notional"] for p in open_map.values())
                avail = eq * 3.0 - cur_not
                if avail <= 50.0:
                    continue
                dir_scale = cfg.same_dir_scales[min(same_dir_cnt, 2)]
                eng_scale = cfg.dc_risk_mult if c["eng"] == "DC" else 1.0
                side_scale = cfg.short_risk_mult if d == -1 else 1.0
                eff_risk = cfg.risk_pct * risk_mult * dir_scale * eng_scale * side_scale * c["sig_scale"]
                r_usd = eq * eff_risk
                notional = min((r_usd / dist) * ent, min(eq * 0.714, avail))
                qty = notional / ent
                if qty <= 0 or notional < 20.0:
                    continue
                tp = (ent + d * c["tp_mult"] * dist) if c["tp_mult"] > 0 else 0.0
                open_map[c["sym"]] = {
                    "sym": c["sym"], "eng": c["eng"], "dir": d, "entry_ms": ts,
                    "entry": ent, "init_dist": dist, "cur_sl": c["sl"],
                    "qty": qty, "notional": notional, "tp": tp, "trail": c["trail_atr"],
                    "peak": ent, "be_armed": False, "entry_eq": eq,
                }

        # 2) 盘中 SL/TP 与收盘追踪/保本
        to_close: List[str] = []
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is None:
                continue
            bar = cd.b4h[bi]
            closed = is_sl = False
            ex = 0.0
            exit_tag = ""
            if p["dir"] == 1:
                if bar.open <= p["cur_sl"]:
                    ex, closed, is_sl, exit_tag = bar.open, True, True, "SL_GAP"
                elif bar.low <= p["cur_sl"]:
                    ex, closed, is_sl, exit_tag = p["cur_sl"], True, True, "SL_HIT"
                elif p["tp"] > 0 and bar.high >= p["tp"]:
                    ex, closed, exit_tag = (bar.open if bar.open >= p["tp"] else p["tp"]), True, "TP"
                elif p["trail"] > 0 and not math.isnan(cd.atr14[bi]):
                    if bar.high > p["peak"]:
                        p["peak"] = bar.high
                    tr = p["peak"] - p["trail"] * cd.atr14[bi]
                    if cfg.dc_be_r > 0:
                        if cfg.be_trigger_mode == "CLOSE_CONFIRMED":
                            if p["be_armed"] or (bar.close - p["entry"]) >= cfg.dc_be_r * p["init_dist"]:
                                if not p["be_armed"]:
                                    p["be_armed"] = True
                                    be_armed_trades += 1
                                tr = max(tr, p["entry"] + cfg.dc_be_offset_r * p["init_dist"])
                        else:
                            if (p["peak"] - p["entry"]) >= cfg.dc_be_r * p["init_dist"]:
                                was_armed = p["be_armed"]
                                if not was_armed:
                                    p["be_armed"] = True
                                    be_armed_trades += 1
                                be_px = p["entry"] + cfg.dc_be_offset_r * p["init_dist"]
                                tr = max(tr, be_px)
                                cand_sl = max(p["cur_sl"], tr)
                                if bar.close <= cand_sl * 1.001 and cand_sl > p["cur_sl"]:
                                    be_immediate_breach_bars += 1
                                    if cfg.be_trigger_mode == "HIGH_WICK_LIVE_BREACH":
                                        ex, closed, is_sl, exit_tag = bar.close, True, True, "LIVE_BREACH_CLOSE"
                    if (not closed) and tr > p["cur_sl"]:
                        p["cur_sl"] = tr
            else:
                if bar.open >= p["cur_sl"]:
                    ex, closed, is_sl, exit_tag = bar.open, True, True, "SL_GAP"
                elif bar.high >= p["cur_sl"]:
                    ex, closed, is_sl, exit_tag = p["cur_sl"], True, True, "SL_HIT"
                elif p["tp"] > 0 and bar.low <= p["tp"]:
                    ex, closed, exit_tag = (bar.open if bar.open <= p["tp"] else p["tp"]), True, "TP"
                elif p["trail"] > 0 and not math.isnan(cd.atr14[bi]):
                    if bar.low < p["peak"]:
                        p["peak"] = bar.low
                    tr = p["peak"] + p["trail"] * cd.atr14[bi]
                    if cfg.dc_be_r > 0:
                        if cfg.be_trigger_mode == "CLOSE_CONFIRMED":
                            if p["be_armed"] or (p["entry"] - bar.close) >= cfg.dc_be_r * p["init_dist"]:
                                if not p["be_armed"]:
                                    p["be_armed"] = True
                                    be_armed_trades += 1
                                tr = min(tr, p["entry"] - cfg.dc_be_offset_r * p["init_dist"])
                        else:
                            if (p["entry"] - p["peak"]) >= cfg.dc_be_r * p["init_dist"]:
                                was_armed = p["be_armed"]
                                if not was_armed:
                                    p["be_armed"] = True
                                    be_armed_trades += 1
                                be_px = p["entry"] - cfg.dc_be_offset_r * p["init_dist"]
                                tr = min(tr, be_px)
                                cand_sl = min(p["cur_sl"], tr)
                                if bar.close >= cand_sl * 0.999 and cand_sl < p["cur_sl"]:
                                    be_immediate_breach_bars += 1
                                    if cfg.be_trigger_mode == "HIGH_WICK_LIVE_BREACH":
                                        ex, closed, is_sl, exit_tag = bar.close, True, True, "LIVE_BREACH_CLOSE"
                    if (not closed) and tr < p["cur_sl"]:
                        p["cur_sl"] = tr

            if closed:
                slip = (cfg.sl_slip if is_sl else 0.0) + cfg.extra_all_exit_slip
                if slip != 0.0:
                    ex = ex * (1.0 - slip) if p["dir"] == 1 else ex * (1.0 + slip)
                gross = p["dir"] * p["qty"] * (ex - p["entry"])
                fees = p["qty"] * (p["entry"] + ex) * cfg.fee_side
                fund = calc_funding(sym, p["entry_ms"], bar.close_ms, p["dir"], p["notional"])
                net_pnl = gross - fees - fund
                eq += net_pnl
                total_funding += fund
                trades += 1
                pnl_by_sym[sym] = pnl_by_sym.get(sym, 0.0) + net_pnl
                trades_by_sym[sym] = trades_by_sym.get(sym, 0) + 1
                if net_pnl > 0:
                    wins += 1
                    gross_win += net_pnl
                else:
                    gross_loss += abs(net_pnl)
                    last_loss_bar[sym] = bi
                if record_details:
                    trade_log.append({
                        "sym": sym, "eng": p["eng"], "dir": p["dir"],
                        "entry_ms": p["entry_ms"], "exit_ms": bar.close_ms,
                        "date": bar.date_str, "net_pnl": net_pnl,
                        "pnl_pct_eq": net_pnl / max(p["entry_eq"], 1e-9) * 100.0,
                        "r_mult": (p["dir"] * (ex - p["entry"])) / max(p["init_dist"], 1e-9),
                        "be_armed": p["be_armed"], "exit_tag": exit_tag,
                    })
                to_close.append(sym)
        for s in to_close:
            del open_map[s]

        # 3) 收盘盯市
        mtm = eq
        cur_not_close = 0.0
        for sym, p in open_map.items():
            cd = coins[sym]
            bi = cd.idx4h.get(ts)
            if bi is not None:
                mtm += p["dir"] * p["qty"] * (cd.b4h[bi].close - p["entry"])
                cur_not_close += p["qty"] * cd.b4h[bi].close
        if mtm > peak:
            peak = mtm
        if (not latched) and cfg.breaker_dd > 0 and peak > 0 and (peak - mtm) / peak >= cfg.breaker_dd:
            latched = True
            trips += 1

        margin_used = cur_not_close / 5.0
        dt_str = datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        daily_eq[dt_str] = mtm
        daily_free[dt_str] = max(0.0, mtm - margin_used) / max(mtm, 1e-9)
        bars_4h_eq.append(mtm)

        # 4) 收盘信号生成
        if latched:
            continue
        for sym, cd in coins.items():
            if sym in open_map:
                continue
            bi = cd.idx4h.get(ts)
            if bi is None or bi < 1 or bi + 1 >= len(cd.b4h):
                continue
            x = cd.b4h[bi]
            nxt = cd.b4h[bi + 1]
            if nxt.open_ms >= end_ms or x.is_wknd or nxt.is_wknd:
                continue
            if sym in last_sig and (bi - last_sig[sym] < 4):
                continue
            if cfg.loss_cooldown_bars > 4 and sym in last_loss_bar and (bi - last_loss_bar[sym] < cfg.loss_cooldown_bars):
                continue
            atr = cd.atr14[bi]
            if math.isnan(atr) or atr <= 0.0 or math.isnan(cd.e200[bi]):
                continue
            d = 0
            sl = tp_m = tr_a = 0.0
            eng = "V6"
            if (
                not math.isnan(cd.bb_m[bi]) and not math.isnan(cd.bb_s[bi])
                and not math.isnan(cd.rsi7[bi]) and not math.isnan(cd.rsi7[bi - 1])
                and abs(x.close - x.open) <= 2.2 * atr
                and (1.8 * cd.bb_s[bi] / atr) >= 1.6
                and not math.isnan(cd.day_adx14[bi]) and cd.day_adx14[bi] >= 25.0
            ):
                t_l = (not cd.day_ready[bi]) or cd.day_bull[bi]
                t_s = (not cd.day_ready[bi]) or cd.day_bear[bi]
                lo = cd.bb_m[bi] - 1.8 * cd.bb_s[bi]
                hi = cd.bb_m[bi] + 1.8 * cd.bb_s[bi]
                lo1 = cd.bb_m[bi - 1] - 1.8 * cd.bb_s[bi - 1]
                hi1 = cd.bb_m[bi - 1] + 1.8 * cd.bb_s[bi - 1]
                e_l = (x.low <= lo or cd.b4h[bi - 1].low <= lo1) and min(cd.rsi7[bi], cd.rsi7[bi - 1]) <= 30.0
                e_s = (x.high >= hi or cd.b4h[bi - 1].high >= hi1) and max(cd.rsi7[bi], cd.rsi7[bi - 1]) >= 70.0
                if t_l and e_l and x.close > lo and x.close > x.open and cd.rsi7[bi] > cd.rsi7[bi - 1] and x.close >= cd.e200[bi]:
                    d, sl, tp_m, eng = 1, x.close - 2.0 * atr, 1.15, "V6"
                elif t_s and e_s and x.close < hi and x.close < x.open and cd.rsi7[bi] < cd.rsi7[bi - 1] and x.close <= cd.e200[bi]:
                    d, sl, tp_m, eng = -1, x.close + 2.0 * atr, 1.15, "V6"
            if d == 0 and not math.isnan(cd.hh[bi]) and not math.isnan(cd.ll[bi]):
                vol_ok = not math.isnan(cd.vol_sma20[bi]) and x.volume >= cfg.dc_vol_mult * cd.vol_sma20[bi]
                adx_ok = (cfg.dc_min_adx <= 0.0) or (not math.isnan(cd.day_adx14[bi]) and cd.day_adx14[bi] >= cfg.dc_min_adx)
                if vol_ok and adx_ok and cd.day_ready[bi]:
                    if cd.day_bull[bi] and x.close > cd.hh[bi] and x.close > cd.e200[bi]:
                        d, sl, tr_a, eng = 1, x.close - 2.0 * atr, cfg.dc_trail_long, "DC"
                    elif cd.day_bear[bi] and x.close < cd.ll[bi] and x.close < cd.e200[bi]:
                        d, sl, tr_a, eng = -1, x.close + 2.0 * atr, cfg.dc_trail_short, "DC"
            if d == 0:
                continue

            sig_scale = 1.0
            if cfg.btc_atr_low_thr > 0 or cfg.btc_atr_high_thr > 0:
                ba = btc_atrp_map.get(x.utc_key, math.nan)
                if not math.isnan(ba):
                    if (cfg.btc_atr_low_thr > 0 and ba < cfg.btc_atr_low_thr) or (cfg.btc_atr_high_thr > 0 and ba > cfg.btc_atr_high_thr):
                        sig_scale *= cfg.btc_vol_risk_mult

            if cfg.fund_mode != "NONE":
                n_p = 1 if cfg.fund_mode == "LAST_SKIP" else 3
                fv = get_causal_fund(sym, x.close_ms, n_p)
                if fv is not None:
                    crowded = (d == 1 and fv >= cfg.fund_thr) or (d == -1 and fv <= -cfg.fund_thr)
                    if crowded:
                        if cfg.fund_mode in ("LAST_SKIP", "AVG3_SKIP"):
                            continue
                        elif cfg.fund_mode == "AVG3_SCALE":
                            sig_scale *= cfg.fund_scale_mult

            last_sig[sym] = bi
            sc = cd.rs63[bi] if not math.isnan(cd.rs63[bi]) else 0.0
            if record_details:
                signal_trace.append((ts, sym, d, round(sig_scale, 6)))
            pending.append({
                "sym": sym, "eng": eng, "dir": d, "entry_ms": nxt.open_ms,
                "entry_open": nxt.open, "sl": sl, "atr": atr, "tp_mult": tp_m,
                "trail_atr": tr_a, "score": sc if d == 1 else -sc, "sig_scale": sig_scale,
            })

    d_dates = sorted(daily_eq.keys())
    d_eq = [daily_eq[d] for d in d_dates]
    summary = summarize_curve(d_dates, d_eq, bars_per_year=365.25)
    summary.update({
        "code": cfg.code,
        "trades": trades,
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "profit_factor": round(gross_win / max(gross_loss, 1e-9), 2),
        "trips": trips,
        "net_funding_usd": round(total_funding, 2),
        "be_armed_trades": be_armed_trades,
        "be_immediate_breach_bars": be_immediate_breach_bars,
        "pnl_by_sym": {k: round(v, 2) for k, v in pnl_by_sym.items()},
        "trades_by_sym": trades_by_sym,
        "_dates": d_dates,
        "_eq": d_eq,
        "_free_frac": [daily_free[d] for d in d_dates],
        "_4h_eq": bars_4h_eq,
        "_trade_log": trade_log,
        "_signal_trace": signal_trace,
    })
    return summary


# ── 5. 美股日线洁净室数据结构与独立回测引擎 ──────────────────────────────────
@dataclass
class CleanUsSym:
    symbol: str
    yahoo: str
    cat: str
    tags: Set[str]
    bars: List[Dict[str, Any]]
    close: List[float]
    high: List[float]
    low: List[float]
    vol: List[float]
    sma5: List[float]
    ema20: List[float]
    ema50: List[float]
    ema100: List[float]
    ema200: List[float]
    atr14: List[float]
    rsi2: List[float]
    hh40: List[float]
    volsma20: List[float]
    atrpct: List[float]
    er63: List[float]
    by_date: Dict[str, int]


def load_us_1d_csv(path: Path, max_date_inclusive: Optional[str] = None) -> List[Dict[str, Any]]:
    bars: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            ot = int(row["open_time"])
            dt = datetime.fromtimestamp(ot / 1000.0, tz=timezone.utc)
            ds = dt.strftime("%Y-%m-%d")
            if max_date_inclusive is not None and ds > max_date_inclusive:
                continue
            bars.append({
                "ot": ot, "date": ds, "year": dt.year, "month": dt.month,
                "open": float(row["open"]), "high": float(row["high"]),
                "low": float(row["low"]), "close": float(row["close"]),
                "volume": float(row["volume"]),
            })
    return bars


def build_clean_us_sym(symbol: str, yahoo: str, cat: str, tags: Set[str], bars: List[Dict[str, Any]]) -> CleanUsSym:
    n = len(bars)
    c = [b["close"] for b in bars]
    h = [b["high"] for b in bars]
    l = [b["low"] for b in bars]
    v = [b["volume"] for b in bars]
    tr = [0.0] * n
    for i in range(n):
        if i == 0:
            tr[i] = h[i] - l[i]
        else:
            pc = c[i - 1]
            tr[i] = max(h[i] - l[i], abs(h[i] - pc), abs(l[i] - pc))
    a14 = cr_rma(tr, 14)
    atrp = [(a14[i] / c[i] * 100.0) if (not math.isnan(a14[i]) and c[i] > 0) else math.nan for i in range(n)]

    er63 = [math.nan] * n
    diffs = [abs(c[i] - c[i - 1]) if i > 0 else 0.0 for i in range(n)]
    psum = [0.0] * n
    acc = 0.0
    for i in range(n):
        acc += diffs[i]
        psum[i] = acc
        if i >= 63:
            path_len = psum[i] - psum[i - 63]
            if path_len > 1e-12:
                er63[i] = abs(c[i] - c[i - 63]) / path_len

    return CleanUsSym(
        symbol=symbol, yahoo=yahoo, cat=cat, tags=tags, bars=bars,
        close=c, high=h, low=l, vol=v,
        sma5=cr_sma(c, 5), ema20=cr_ema(c, 20), ema50=cr_ema(c, 50),
        ema100=cr_ema(c, 100), ema200=cr_ema(c, 200), atr14=a14,
        rsi2=cr_rsi_us(c, 2), hh40=cr_highest_prev(h, 40), volsma20=cr_sma(v, 20),
        atrpct=atrp, er63=er63, by_date={b["date"]: i for i, b in enumerate(bars)},
    )


def load_all_clean_us_data(data_dir: Path = DATA_US_27Y, max_date_inclusive: Optional[str] = None) -> Dict[str, CleanUsSym]:
    meta = json.loads((data_dir / "meta_27y.json").read_text(encoding="utf-8-sig"))
    out: Dict[str, CleanUsSym] = {}
    for it in meta["items"]:
        sym = it["symbol"]
        p = data_dir / it["csv"]
        if not p.exists():
            continue
        bars = load_us_1d_csv(p, max_date_inclusive=max_date_inclusive)
        if len(bars) < 210 and max_date_inclusive is None:
            continue
        if not bars:
            continue
        out[sym] = build_clean_us_sym(sym, it.get("yahoo", sym), it.get("cat", ""), set(it.get("tags", [])), bars)
    # 额外加载 Q4 新补拉 4 股（CRWD/PDD/CCL/RKT）
    for tk in ("CRWD", "PDD", "CCL", "RKT"):
        sym = f"{tk}USDT"
        if sym not in out:
            p = data_dir / f"us27y_{tk}_1d.csv"
            if p.exists():
                bars = load_us_1d_csv(p, max_date_inclusive=max_date_inclusive)
                if bars:
                    out[sym] = build_clean_us_sym(sym, tk, "stock", {"q4_new"}, bars)
    return out


def build_clean_us_macro(qqq: CleanUsSym, vix: CleanUsSym, vix_thr: float = 28.0) -> Tuple[Dict[str, int], Dict[str, float]]:
    reg: Dict[str, int] = {}
    sh: Dict[str, float] = {}
    for i, b in enumerate(qqq.bars):
        ds = b["date"]
        e50 = qqq.ema50[i]
        e200 = qqq.ema200[i]
        if math.isnan(e50) or math.isnan(e200):
            reg[ds] = 2
            sh[ds] = 1.0
            continue
        vi = vix.by_date.get(ds)
        vix_high = (vi is not None) and (vix.close[vi] >= vix_thr)
        qc = b["close"]
        if qc < e200 and e50 < e200:
            reg[ds], sh[ds] = -1, 0.0
        elif qc > e50 and e50 > e200 and not vix_high:
            reg[ds], sh[ds] = 2, 1.0
        else:
            reg[ds], sh[ds] = 1, 0.50
    return reg, sh


def build_clean_spy_r63(spy: CleanUsSym) -> Dict[str, float]:
    out: Dict[str, float] = {}
    c = spy.close
    for i, b in enumerate(spy.bars):
        out[b["date"]] = (c[i] / c[i - 63] - 1.0) if (i >= 63 and c[i - 63] > 0) else math.nan
    return out


@dataclass
class CleanUsCfg:
    code: str = "V0_BASE"
    risk_pct: float = 0.015
    fee_side: float = 0.0005
    min_leg_fee_usd: float = 0.0   # 实盘 equity_spot 单边最低 $0.17 底费测试开关
    slip_side: float = 0.0
    dd_throttle: bool = True
    d1: float = 0.15
    d2: float = 0.22
    r1: float = 0.65
    r2: float = 0.35
    c1: float = 0.75
    c2: float = 0.50
    breaker_dd: float = 0.35
    max_per_sector: int = 99
    sector_scales: Tuple[float, float, float] = (1.0, 1.0, 1.0)
    sector_map_mode: str = "CUSTOM8"  # CUSTOM8 | GICS11
    max_slots_a: int = 4
    tilt_mode: str = "NONE"  # NONE | RS_MILD | RS_STRONG | RS_CUSTOM | ER63_MILD
    rs_hi_thr: float = 0.30
    rs_lo_thr: float = 0.10
    rs_hi_risk: float = 0.0175
    rs_mid_risk: float = 0.0150
    rs_lo_risk: float = 0.0120
    # PIT 按时点动态选池模式: NONE | PIT_TOP30_DV_ANNUAL | PIT_TOP30_DV_SEMI | PIT_TOP30_DV_VOL | PIT_ALL_BROAD
    pit_mode: str = "NONE"
    exclude_symbols: Set[str] = field(default_factory=set)


def run_clean_us(
    pool: List[CleanUsSym],
    qqq: CleanUsSym,
    regimes: Dict[str, int],
    sh_map: Dict[str, float],
    spy63: Dict[str, float],
    cfg: CleanUsCfg,
    start: str,
    end: str,
    record_details: bool = False,
) -> Dict[str, Any]:
    sec_dict = OFFICIAL_GICS11_SECTOR_MAP if cfg.sector_map_mode == "GICS11" else CUSTOM_8_SECTOR_MAP
    eff_pool = [s for s in pool if s.symbol not in cfg.exclude_symbols]
    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in eff_pool}

    cash = 10000.0
    core_qty = 0.0
    active: Dict[str, Dict[str, Any]] = {}
    last_sig: Dict[str, int] = {}
    pending: List[Dict[str, Any]] = []
    peak = 10000.0
    latched = False
    trips = 0
    trades = 0
    wins = 0
    gross_win = 0.0
    gross_loss = 0.0
    eq_series: List[float] = []
    idle_series: List[float] = []
    pnl_by_sym: Dict[str, float] = {}
    trade_log: List[Dict[str, Any]] = []
    entry_trace: List[Tuple[str, str, float, float, int]] = []
    sum_entry_risk_pct = 0.0
    entry_cnt = 0
    capped_by_50pct_cnt = 0
    capped_by_100lev_cnt = 0

    # PIT 动态选池状态
    last_rebal_key = -1
    pit_allowed: Optional[Set[str]] = None
    broad_stocks = [s for s in eff_pool if s.cat != "etf_pos" and s.symbol != "QQQUSDT"]

    def leg_fee(notional: float) -> float:
        if notional <= 0.0:
            return 0.0
        f = notional * cfg.fee_side
        return max(cfg.min_leg_fee_usd, f) if cfg.min_leg_fee_usd > 0 else f

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        prev_ds = dates[di - 1] if di > 0 else None
        sh_frac = sh_map.get(prev_ds, 1.0) if prev_ds is not None else 1.0

        # PIT 选池更新（严格只使用 < si 的历史数据，零前瞻）
        if cfg.pit_mode in ("PIT_TOP30_DV_ANNUAL", "PIT_TOP30_DV_SEMI", "PIT_TOP30_DV_VOL"):
            semi = cfg.pit_mode == "PIT_TOP30_DV_SEMI"
            rk = (qb["year"] * 10 + (1 if qb["month"] <= 6 else 2)) if semi else qb["year"]
            if rk != last_rebal_key:
                last_rebal_key = rk
                scored: List[Tuple[float, str]] = []
                for us in broad_stocks:
                    si = us.by_date.get(ds)
                    if si is None or si < 200:
                        continue
                    look_dv = min(126, si)
                    dvs = sorted(us.close[si - 1 - k] * us.vol[si - 1 - k] for k in range(look_dv))
                    med_dv = dvs[look_dv // 2]
                    if cfg.pit_mode == "PIT_TOP30_DV_VOL":
                        look_v = min(60, si)
                        aps = [us.atrpct[si - 1 - k] for k in range(look_v) if not math.isnan(us.atrpct[si - 1 - k])]
                        if not aps or (sum(aps) / len(aps)) < 2.0:
                            continue
                    scored.append((med_dv, us.symbol))
                scored.sort(reverse=True)
                pit_allowed = {sym for _, sym in scored[:30]}

        # 1) 深熊或熔断清零 QQQ
        if (sh_frac <= 0.0 or latched) and core_qty > 0.0:
            sell_not = core_qty * qb["open"] * (1.0 - cfg.slip_side)
            cash += sell_not - leg_fee(sell_not)
            core_qty = 0.0

        # 2) 开盘净值与 H1_US 降档
        open_eq = cash + core_qty * qb["open"]
        sat_not = 0.0
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            px = us.bars[si]["open"] if si is not None else p["entry"]
            open_eq += p["qty"] * px
            sat_not += p["qty"] * px

        risk_mult, core_cap = 1.0, 1.0
        if cfg.dd_throttle and peak > 0 and (not latched):
            dd_now = (peak - open_eq) / peak
            if dd_now >= cfg.d2:
                risk_mult, core_cap = cfg.r2, cfg.c2
            elif dd_now >= cfg.d1:
                risk_mult, core_cap = cfg.r1, cfg.c1

        # 3) 卫星次日开盘成交
        if pending and (not latched):
            pending.sort(key=lambda x: (-x["rs"], x["symbol"]))
            cntA = len(active)
            for c in pending:
                if c["symbol"] in active or cntA >= cfg.max_slots_a:
                    continue
                if pit_allowed is not None and c["symbol"] not in pit_allowed:
                    continue
                sec = sec_dict.get(c["symbol"], "其他")
                sec_cnt = sum(1 for p in active.values() if sec_dict.get(p["symbol"], "其他") == sec)
                if sec_cnt >= cfg.max_per_sector:
                    continue
                us = by[c["symbol"]]
                si = us.by_date.get(ds)
                if si is None:
                    continue
                ent = us.bars[si]["open"] * (1.0 + cfg.slip_side)
                sd = ent - c["sl"]
                if sd <= 0 or sd < 0.5 * c["atr"] or sd > 5.0 * c["atr"]:
                    continue

                sec_scale = cfg.sector_scales[min(sec_cnt, 2)]
                tilt_scale = 1.0
                if cfg.tilt_mode == "RS_MILD":
                    tilt_scale = (1.75 / 1.50) if c["rs"] >= 0.30 else ((1.20 / 1.50) if c["rs"] < 0.10 else 1.0)
                elif cfg.tilt_mode == "RS_STRONG":
                    tilt_scale = (2.00 / 1.50) if c["rs"] >= 0.30 else ((1.00 / 1.50) if c["rs"] < 0.10 else 1.0)
                elif cfg.tilt_mode == "RS_CUSTOM":
                    r_t = cfg.rs_hi_risk if c["rs"] >= cfg.rs_hi_thr else (cfg.rs_lo_risk if c["rs"] < cfg.rs_lo_thr else cfg.rs_mid_risk)
                    tilt_scale = r_t / cfg.risk_pct
                elif cfg.tilt_mode == "ER63_MILD":
                    ev = c.get("er63", math.nan)
                    if not math.isnan(ev):
                        tilt_scale = (1.75 / 1.50) if ev >= 0.35 else ((1.20 / 1.50) if ev < 0.20 else 1.0)

                risk_usd = open_eq * cfg.risk_pct * risk_mult * sec_scale * tilt_scale
                raw_not = (risk_usd / sd) * ent
                cap_single = open_eq * 0.50
                cap_lev = max(0.0, open_eq * 1.0 - sat_not)
                if raw_not > cap_single:
                    capped_by_50pct_cnt += 1
                if min(raw_not, cap_single) > cap_lev:
                    capped_by_100lev_cnt += 1
                target = min(raw_not, min(cap_single, cap_lev))
                if target < 50.0:
                    continue
                need = target + leg_fee(target)
                if cash < need and core_qty > 0.0:
                    deficit = need - cash
                    q_sell_px = qb["open"] * (1.0 - cfg.slip_side)
                    sq = min(core_qty, deficit / (q_sell_px * (1.0 - cfg.fee_side)))
                    if sq > 0.0:
                        s_not = sq * q_sell_px
                        cash += s_not - leg_fee(s_not)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0
                afford = (cash - cfg.min_leg_fee_usd) if (cfg.min_leg_fee_usd > 0 and cash * cfg.fee_side < cfg.min_leg_fee_usd) else (cash / (1.0 + cfg.fee_side))
                final = min(target, max(0.0, afford))
                if final < 50.0:
                    continue
                qty = final / ent
                cash -= (final + leg_fee(final))
                eff_r_no_h1 = cfg.risk_pct * sec_scale * tilt_scale
                active[c["symbol"]] = {
                    "symbol": c["symbol"], "qty": qty, "entry": ent, "init_dist": sd,
                    "cur_sl": c["sl"], "peak": ent, "entry_i": si, "entry_ds": ds,
                    "entry_eq": open_eq, "rs_at_sig": c["rs"], "sec": sec,
                    "sec_cnt_at_entry": sec_cnt, "budget_risk_pct": eff_r_no_h1 * risk_mult * 100.0,
                }
                sat_not += final
                cntA += 1
                sum_entry_risk_pct += eff_r_no_h1 * 100.0
                entry_cnt += 1
                if record_details:
                    entry_trace.append((ds, c["symbol"], round(c["rs"], 6), round(eff_r_no_h1 * risk_mult, 6), sec_cnt))
        pending = []

        # 4) QQQ 核卫扫入
        eff_sh = min(sh_frac, core_cap) if (sh_frac > 0.0 and core_cap < 1.0) else sh_frac
        if (not latched) and eff_sh > 0.0:
            open_eq2 = cash + core_qty * qb["open"]
            sat_val = 0.0
            for p in active.values():
                us = by[p["symbol"]]
                si = us.by_date.get(ds)
                px = us.bars[si]["open"] if si is not None else p["entry"]
                open_eq2 += p["qty"] * px
                sat_val += p["qty"] * px
            cur_q = core_qty * qb["open"]
            free = max(0.0, open_eq2 - sat_val)
            tgt = free * eff_sh
            diff = tgt - cur_q
            if (cur_q <= 1e-6 and tgt >= 0.05 * open_eq2) or abs(diff) >= 0.05 * open_eq2:
                if diff > 0.0:
                    afford_q = (cash - cfg.min_leg_fee_usd) if (cfg.min_leg_fee_usd > 0 and cash * cfg.fee_side < cfg.min_leg_fee_usd) else (cash / (1.0 + cfg.fee_side))
                    buy = min(diff, max(0.0, afford_q))
                    if buy >= 50.0:
                        core_qty += buy / (qb["open"] * (1.0 + cfg.slip_side))
                        cash -= (buy + leg_fee(buy))
                elif core_qty > 0.0:
                    sell = min(-diff, cur_q)
                    sq = min(core_qty, sell / qb["open"])
                    if sq > 0.0:
                        s_not = sq * qb["open"] * (1.0 - cfg.slip_side)
                        cash += s_not - leg_fee(s_not)
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0

        # 5) 盘中硬止损
        closed: List[str] = []
        for sym, p in active.items():
            us = by[sym]
            si = us.by_date.get(ds)
            if si is None or si <= p["entry_i"]:
                continue
            b = us.bars[si]
            if b["low"] <= p["cur_sl"]:
                is_gap = b["open"] <= p["cur_sl"]
                ex = (min(b["open"], p["cur_sl"]) if is_gap else p["cur_sl"]) * (1.0 - cfg.slip_side)
                ex_not = p["qty"] * ex
                ent_not = p["qty"] * p["entry"]
                pnl = (ex_not - leg_fee(ex_not)) - (ent_not + leg_fee(ent_not))
                pnl_by_sym[sym] = pnl_by_sym.get(sym, 0.0) + pnl
                if pnl > 0:
                    wins += 1
                    gross_win += pnl
                else:
                    gross_loss += abs(pnl)
                cash += ex_not - leg_fee(ex_not)
                trades += 1
                if record_details:
                    trade_log.append({
                        "sym": sym, "sec": p["sec"], "sec_cnt": p["sec_cnt_at_entry"],
                        "entry_ds": p["entry_ds"], "exit_ds": ds,
                        "rs_at_sig": round(p["rs_at_sig"], 4),
                        "budget_risk_pct": round(p["budget_risk_pct"], 3),
                        "pnl_usd": round(pnl, 2),
                        "pnl_pct_eq": round(pnl / max(p["entry_eq"], 1e-9) * 100.0, 3),
                        "ret_pct": round((ex / p["entry"] - 1.0) * 100.0, 2),
                        "r_mult": round((ex - p["entry"]) / max(p["init_dist"], 1e-9), 3),
                        "is_gap_sl": is_gap,
                    })
                closed.append(sym)
        for s in closed:
            del active[s]

        # 6) 收盘盯市
        qqq_val = core_qty * qb["close"]
        sat_close = 0.0
        for p in active.values():
            us = by[p["symbol"]]
            si = us.by_date.get(ds)
            px = us.bars[si]["close"] if si is not None else p["entry"]
            sat_close += p["qty"] * px
        close_eq = cash + qqq_val + sat_close
        if close_eq > peak:
            peak = close_eq
        if (not latched) and cfg.breaker_dd > 0 and peak > 0 and (peak - close_eq) / peak >= cfg.breaker_dd:
            latched = True
            trips += 1

        eq_series.append(close_eq)
        idle_series.append(max(0.0, cash) / max(close_eq, 1e-9))

        # 7) 收盘后移损与信号扫描
        if latched:
            continue
        reg = regimes.get(ds, 2)
        sp_r = spy63.get(ds, math.nan)
        for us in eff_pool:
            si = us.by_date.get(ds)
            if si is None:
                continue
            b = us.bars[si]
            if us.symbol in active:
                p = active[us.symbol]
                if si > p["entry_i"] and not math.isnan(us.atr14[si]):
                    if b["high"] > p["peak"]:
                        p["peak"] = b["high"]
                    nsl = p["peak"] - 3.5 * us.atr14[si]
                    if nsl > p["cur_sl"]:
                        p["cur_sl"] = nsl
                continue
            if us.symbol == "QQQUSDT":
                continue
            if pit_allowed is not None and us.symbol not in pit_allowed:
                continue
            if (
                si < 200 or math.isnan(us.ema100[si]) or math.isnan(us.ema200[si])
                or math.isnan(us.atr14[si]) or us.atr14[si] <= 0
                or math.isnan(us.hh40[si]) or math.isnan(us.rsi2[si]) or math.isnan(us.sma5[si])
            ):
                continue
            if math.isnan(us.atrpct[si]) or us.atrpct[si] < 2.5:
                continue
            if us.symbol in last_sig and (di - last_sig[us.symbol] < 3):
                continue
            my_r = (us.close[si] / us.close[si - 63] - 1.0) if (si >= 63 and us.close[si - 63] > 0) else math.nan
            rs_ok = math.isnan(sp_r) or (not math.isnan(my_r) and my_r >= sp_r)
            rs_val = (my_r - sp_r) if (not math.isnan(my_r) and not math.isnan(sp_r)) else 0.0
            is_etf = us.cat == "etf_pos"
            reg1_ok = (reg != 1) or (rs_val >= 0.15)
            vol_ok = (not math.isnan(us.volsma20[si]) and us.volsma20[si] > 0 and b["volume"] >= 1.2 * us.volsma20[si])
            if (not is_etf) and (reg >= 1) and reg1_ok and vol_ok and b["close"] > us.ema100[si] and b["close"] > b["open"] and rs_ok and b["close"] > us.hh40[si]:
                pending.append({
                    "symbol": us.symbol, "sl": b["close"] - 2.0 * us.atr14[si],
                    "atr": us.atr14[si], "rs": rs_val, "er63": us.er63[si],
                    "sig_si": si, "sig_ds": ds,
                })
                last_sig[us.symbol] = di

    summary = summarize_curve(dates, eq_series, bars_per_year=252.0)
    summary.update({
        "code": cfg.code,
        "trades": trades,
        "win_rate_pct": round(wins / max(1, trades) * 100.0, 1),
        "profit_factor": round(gross_win / max(gross_loss, 1e-9), 2),
        "trips": trips,
        "avg_entry_risk_pct": round(sum_entry_risk_pct / max(1, entry_cnt), 3),
        "capped_by_50pct_cnt": capped_by_50pct_cnt,
        "capped_by_100lev_cnt": capped_by_100lev_cnt,
        "pnl_by_sym": {k: round(v, 2) for k, v in pnl_by_sym.items()},
        "_dates": dates,
        "_eq": eq_series,
        "_idle_frac": idle_series,
        "_trade_log": trade_log,
        "_entry_trace": entry_trace,
    })
    return summary


# ── 6. 跨赛道 65/35 + H5b 洁净室联合引擎与耦合块抽样 ──────────────────────────
def clean_splice_crypto(oos: Dict[str, Any], main: Dict[str, Any]) -> Tuple[List[str], List[float], List[float]]:
    o_d, o_eq, o_fr = oos["_dates"], oos["_eq"], oos["_free_frac"]
    m_d, m_eq, m_fr = main["_dates"], main["_eq"], main["_free_frac"]
    scale = o_eq[-1] / m_eq[0] if m_eq and m_eq[0] > 0 else 1.0
    dates, eqs, frs = list(o_d), list(o_eq), list(o_fr)
    last_o = o_d[-1]
    for d, v, fr in zip(m_d, m_eq, m_fr):
        if d > last_o:
            dates.append(d)
            eqs.append(v * scale)
            frs.append(fr)
    return dates, eqs, frs


def run_clean_joint(
    us_dates: List[str],
    us_eq: List[float],
    us_idle: List[float],
    cr_dates: List[str],
    cr_eq: List[float],
    cr_free: List[float],
    start_date: str,
    rebalance_mode: str = "H5B",
    add_yield: bool = False,
    fix_lagged_idle_yield: bool = False,  # True=修正原代码用当日期末idle计当日利息的小瑕疵，改用t-1期末idle
    extra_daily_drag_bps: float = 0.0,    # 每日净值扰动（bps/交易日，检验水下期临界脆弱度）
    target_cr_w: float = 0.35,
    drift_band: float = 0.08,
    max_transfer_pct: float = 0.15,
    transfer_fee: float = 0.0005,
    us_earn_apr: float = 0.04,
    cr_earn_apr: float = 0.045,
) -> Dict[str, Any]:
    us_map = {d: (us_eq[i], us_idle[i]) for i, d in enumerate(us_dates) if d >= start_date}
    cr_map = {d: (cr_eq[i], cr_free[i]) for i, d in enumerate(cr_dates) if d >= start_date}
    all_days = sorted(set(us_map.keys()) | set(cr_map.keys()))
    first_both = next((d for d in all_days if d in us_map and d in cr_map), None)
    if not first_both:
        return {}
    all_days = [d for d in all_days if d >= first_both]

    us_val = 10000.0 * (1.0 - target_cr_w)
    cr_val = 10000.0 * target_cr_w
    prev_u, prev_u_idle = us_map[first_both]
    prev_c, prev_c_free = cr_map[first_both]

    out_dates: List[str] = [first_both]
    out_eq: List[float] = [10000.0]
    paired_series: List[Tuple[str, float, float, float, float]] = []
    rebal_count = 0

    for d in all_days[1:]:
        ru = 0.0
        rc = 0.0
        lag_u_idle = prev_u_idle
        lag_c_free = prev_c_free
        if d in us_map:
            cur_u, cur_u_idle = us_map[d]
            ru = (cur_u / prev_u - 1.0) if prev_u > 0 else 0.0
            prev_u, prev_u_idle = cur_u, cur_u_idle
        if d in cr_map:
            cur_c, cur_c_free = cr_map[d]
            rc = (cur_c / prev_c - 1.0) if prev_c > 0 else 0.0
            prev_c, prev_c_free = cur_c, cur_c_free

        u_idle_used = lag_u_idle if fix_lagged_idle_yield else prev_u_idle
        c_free_used = lag_c_free if fix_lagged_idle_yield else prev_c_free
        if add_yield:
            ru += (us_earn_apr / 365.25) * u_idle_used
            rc += (cr_earn_apr / 365.25) * (0.85 * c_free_used)
        if extra_daily_drag_bps != 0.0:
            drag = extra_daily_drag_bps * 1e-4
            if abs(ru) > 1e-12:
                ru -= drag
            if abs(rc) > 1e-12:
                rc -= drag

        paired_series.append((d, ru, u_idle_used, rc, c_free_used))
        us_val *= max(0.01, 1.0 + ru)
        cr_val *= max(0.01, 1.0 + rc)
        tot = us_val + cr_val
        if rebalance_mode == "H5B" and tot > 1e-6:
            cr_w = cr_val / tot
            if abs(cr_w - target_cr_w) >= drift_band:
                diff_c = cr_val - tot * target_cr_w
                amt = min(abs(diff_c), tot * max_transfer_pct)
                if amt >= 10.0:
                    fee = amt * transfer_fee
                    if diff_c > 0:
                        cr_val -= amt
                        us_val += (amt - fee)
                    else:
                        us_val -= amt
                        cr_val += (amt - fee)
                    rebal_count += 1
                    tot = us_val + cr_val
        out_dates.append(d)
        out_eq.append(tot)

    res = summarize_curve(out_dates, out_eq, bars_per_year=365.25)
    res["rebal_count"] = rebal_count
    res["_dates"] = out_dates
    res["_eq"] = out_eq
    res["_paired"] = paired_series
    return res


def coupled_joint_block_bootstrap(
    paired_noh1: List[Tuple[str, float, float, float, float]],
    block_days: int = 30,
    horizon_days: int = 1825,
    runs: int = 2000,
    seed: int = 20261211,
    apply_leg_h1: bool = True,
    target_cr_w: float = 0.35,
    drift_band: float = 0.08,
    max_transfer_pct: float = 0.15,
    transfer_fee: float = 0.0005,
) -> Dict[str, Any]:
    """真正耦合双腿动态块抽样（Coupled Multi-Asset Block Bootstrap）：
    按相同历史日历块同步抽取 (ru, rc)，在每条抽样路径内独立维护美股 NAV/H1_US 降档、
    加密 NAV/H1a 降档，并实时执行 H5b ±8% 偏离再平衡与 15% 单次划转上限！
    """
    rnd = random.Random(seed)
    n = len(paired_noh1)
    yrs = horizon_days / 365.25
    dds: List[float] = []
    cagrs: List[float] = []
    rebals: List[int] = []

    for _ in range(runs):
        seq: List[Tuple[str, float, float, float, float]] = []
        while len(seq) < horizon_days:
            k = rnd.randrange(0, max(1, n - block_days))
            seq.extend(paired_noh1[k : k + block_days])

        us_val = 1.0 - target_cr_w
        cr_val = target_cr_w
        us_nav = 1.0
        us_pk_nav = 1.0
        cr_nav = 1.0
        cr_pk_nav = 1.0
        tot_pk = 1.0
        max_dd = 0.0
        rb_cnt = 0

        for _, ru_raw, _, rc_raw, _ in seq[:horizon_days]:
            us_mult = 1.0
            cr_mult = 1.0
            if apply_leg_h1:
                dd_u = (us_pk_nav - us_nav) / us_pk_nav if us_pk_nav > 0 else 0.0
                if dd_u >= 0.22:
                    us_mult = 0.35
                elif dd_u >= 0.15:
                    us_mult = 0.65
                dd_c = (cr_pk_nav - cr_nav) / cr_pk_nav if cr_pk_nav > 0 else 0.0
                if dd_c >= 0.28:
                    cr_mult = 0.35
                elif dd_c >= 0.18:
                    cr_mult = 0.65

            ru = ru_raw * us_mult
            rc = rc_raw * cr_mult
            us_val *= max(0.01, 1.0 + ru)
            cr_val *= max(0.01, 1.0 + rc)
            us_nav *= max(0.01, 1.0 + ru)
            cr_nav *= max(0.01, 1.0 + rc)
            if us_nav > us_pk_nav:
                us_pk_nav = us_nav
            if cr_nav > cr_pk_nav:
                cr_pk_nav = cr_nav

            tot = us_val + cr_val
            if tot > 1e-9:
                cr_w = cr_val / tot
                if abs(cr_w - target_cr_w) >= drift_band:
                    diff_c = cr_val - tot * target_cr_w
                    amt = min(abs(diff_c), tot * max_transfer_pct)
                    fee = amt * transfer_fee
                    if diff_c > 0:
                        cr_val -= amt
                        us_val += (amt - fee)
                    else:
                        us_val -= amt
                        cr_val += (amt - fee)
                    rb_cnt += 1
                    tot = us_val + cr_val

            if tot > tot_pk:
                tot_pk = tot
            dd = (tot_pk - tot) / tot_pk if tot_pk > 0 else 0.0
            if dd > max_dd:
                max_dd = dd

        dds.append(max_dd * 100.0)
        cagrs.append((tot ** (1.0 / yrs) - 1.0) * 100.0)
        rebals.append(rb_cnt)

    dds.sort()
    cagrs.sort()
    med_cg = round(cagrs[runs // 2], 2)
    p50 = round(dds[runs // 2], 2)
    return {
        "med_cagr": med_cg,
        "med_calmar": round(med_cg / max(p50, 0.1), 2),
        "p50_dd": p50,
        "p90_dd": round(dds[int(0.90 * runs)], 2),
        "p95_dd": round(dds[int(0.95 * runs)], 2),
        "p99_dd": round(dds[int(0.99 * runs)], 2),
        "p_ge_25": round(sum(1 for x in dds if x >= 25.0) / runs * 100.0, 2),
        "p_ge_30": round(sum(1 for x in dds if x >= 30.0) / runs * 100.0, 2),
        "p_ge_35": round(sum(1 for x in dds if x >= 35.0) / runs * 100.0, 2),
        "avg_rebals_5y": round(sum(rebals) / runs, 1),
    }


# ── 7. 多重检验统计审判原语（DSR / White's Reality Check / BH-FDR / CSCV-PBO）──
def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_ppf(p: float) -> float:
    """Acklam 高精度标准正态分位数反函数（无需 scipy，相对误差 < 1.15e-9）。"""
    p = min(max(p, 1e-15), 1.0 - 1e-15)
    a = [-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02, 1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00]
    b = [-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02, 6.680131188771972e01, -1.328068155288572e01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00, -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00, 3.754408661907416e00]
    plow = 0.02425
    phigh = 1.0 - plow
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)


def compute_deflated_sharpe_ratio(
    cand_rets: List[float],
    all_trial_sharpes_non_ann: List[float],
    n_effective_trials: int,
    bars_per_year: float,
) -> Dict[str, Any]:
    """Bailey & López de Prado (2014) Deflated Sharpe Ratio (DSR)。
    同时计算：
      1) DSR_vs_Zero (SR0 基于 N 次试验期望最大夏普，检验绝对夏普是否为噪音)
      2) PSR_vs_Base (相对现网基准 V0_BASE 夏普的概率夏普比，以及经 N 次试验膨胀后的 DSR_excess_vs_Base)
    """
    arr = np.asarray(cand_rets, dtype=float)
    T = len(arr)
    if T < 30:
        return {}
    mu = float(np.mean(arr))
    sd = float(np.std(arr, ddof=1))
    sr_non_ann = mu / sd if sd > 1e-12 else 0.0
    sr_ann = sr_non_ann * math.sqrt(bars_per_year)

    z = (arr - mu) / max(sd, 1e-12)
    skew = float(np.mean(z ** 3))
    kurt = float(np.mean(z ** 4))  # 原始四阶中心矩（正态=3.0）

    var_trials = float(np.var(all_trial_sharpes_non_ann, ddof=1)) if len(all_trial_sharpes_non_ann) > 1 else 0.0
    sd_trials = math.sqrt(max(var_trials, 1e-12))
    euler_gamma = 0.5772156649015329
    N = max(2, n_effective_trials)
    max_z = (1.0 - euler_gamma) * norm_ppf(1.0 - 1.0 / N) + euler_gamma * norm_ppf(1.0 - 1.0 / (N * math.e))
    sr0_non_ann = float(np.mean(all_trial_sharpes_non_ann)) + sd_trials * max_z
    sr0_ann = sr0_non_ann * math.sqrt(bars_per_year)

    denom = math.sqrt(max(1e-9, 1.0 - skew * sr_non_ann + ((kurt - 1.0) / 4.0) * (sr_non_ann ** 2)))
    z_dsr = (sr_non_ann - sr0_non_ann) * math.sqrt(T - 1) / denom
    dsr_prob = norm_cdf(z_dsr)
    return {
        "T_days": T,
        "N_trials": N,
        "cand_sharpe_ann": round(sr_ann, 3),
        "expected_max_sr0_ann": round(sr0_ann, 3),
        "skewness": round(skew, 3),
        "kurtosis": round(kurt, 3),
        "z_dsr": round(z_dsr, 3),
        "dsr_prob": round(dsr_prob, 4),
    }


def compute_multiple_testing_pvalues(
    base_rets: List[float],
    cands_rets: Dict[str, List[float]],
    block_len: int = 20,
    n_boot: int = 2000,
    seed: int = 20261211,
) -> Dict[str, Any]:
    """对全量候选池相对 V0_BASE 的超额日收益矩阵执行：
    1) 单策略成对移动块自举检验（Paired Block Bootstrap p-value）
    2) Benjamini-Hochberg FDR 校正 q-value
    3) White's Reality Check (2000) / Romano-Wolf Stepdown 最大统计量族系误差率（FWER）p-value！
    """
    b = np.asarray(base_rets, dtype=float)
    codes = list(cands_rets.keys())
    T = len(b)
    M = len(codes)
    # D shape: (T, M), d_{t, m} = r_{t, m} - r_{t, base}
    D = np.column_stack([np.asarray(cands_rets[c], dtype=float)[:T] - b for c in codes])
    mean_diff = np.mean(D, axis=0)  # (M,)
    sd_diff = np.std(D, axis=0, ddof=1) + 1e-12
    t_obs = mean_diff / (sd_diff / math.sqrt(T))  # studentized t-stat

    # 中心化 D0 = D - mean_diff 用于生成零假设抽样分布
    D0 = D - mean_diff[None, :]
    rng = np.random.default_rng(seed)
    n_blocks = (T + block_len - 1) // block_len

    boot_means = np.empty((n_boot, M), dtype=float)
    boot_t = np.empty((n_boot, M), dtype=float)
    for bi in range(n_boot):
        starts = rng.integers(0, max(1, T - block_len + 1), size=n_blocks)
        idx = np.concatenate([np.arange(s, s + block_len) for s in starts])[:T]
        sample = D0[idx, :]
        bm = np.mean(sample, axis=0)
        bsd = np.std(sample, axis=0, ddof=1) + 1e-12
        boot_means[bi, :] = bm
        boot_t[bi, :] = bm / (bsd / math.sqrt(T))

    # 单项右尾 p 值
    raw_p = {}
    for j, c in enumerate(codes):
        raw_p[c] = float(np.mean(boot_t[:, j] >= t_obs[j]))

    # BH-FDR 校正
    sorted_pairs = sorted(raw_p.items(), key=lambda kv: kv[1])
    bh_q: Dict[str, float] = {}
    running_min = 1.0
    for rank_rev in range(M - 1, -1, -1):
        c, p_val = sorted_pairs[rank_rev]
        q_val = min(running_min, p_val * M / (rank_rev + 1))
        running_min = q_val
        bh_q[c] = round(q_val, 4)

    # White's Reality Check (非标准化均差最大值 & 学生化 Hansen SPA / Romano-Wolf 第一步最大值)
    max_mean_boot = np.max(boot_means, axis=1)
    max_t_boot = np.max(boot_t, axis=1)
    wrc_p = {c: round(float(np.mean(max_mean_boot >= mean_diff[j])), 4) for j, c in enumerate(codes)}
    spa_max_t_p = {c: round(float(np.mean(max_t_boot >= t_obs[j])), 4) for j, c in enumerate(codes)}

    return {
        "n_candidates": M,
        "T_days": T,
        "best_t_code": codes[int(np.argmax(t_obs))],
        "best_t_stat": round(float(np.max(t_obs)), 3),
        "global_wrc_p": round(float(np.mean(max_mean_boot >= np.max(mean_diff))), 4),
        "global_max_t_p": round(float(np.mean(max_t_boot >= np.max(t_obs))), 4),
        "per_code": {
            c: {
                "ann_excess_ret_pct": round(float(mean_diff[j] * 365.25 * 100.0), 3),
                "t_stat": round(float(t_obs[j]), 3),
                "raw_p": round(raw_p[c], 4),
                "bh_fdr_q": bh_q[c],
                "white_rc_p": wrc_p[c],
                "romano_wolf_max_t_p": spa_max_t_p[c],
            }
            for j, c in enumerate(codes)
        },
    }


def compute_cscv_pbo(
    rets_matrix: Dict[str, List[float]],
    n_slices: int = 10,
    bars_per_year: float = 365.25,
) -> Dict[str, Any]:
    """Bailey et al. (2017) 组合对称交叉验证过拟合概率（CSCV-PBO）。
    将 T 日收益矩阵切分为 S=10 个等长连续时间块，遍历全部 C(10,5)=252 种训练/测试对称划分：
    统计样本内（IS）夏普第 1 名的配置在样本外（OOS）排名落入后半区（相对秩 < 0.5，即 logit < 0）的比例 = PBO！
    """
    from itertools import combinations

    codes = list(rets_matrix.keys())
    M = len(codes)
    T = min(len(v) for v in rets_matrix.values())
    R = np.column_stack([np.asarray(rets_matrix[c][:T], dtype=float) for c in codes])

    slice_len = T // n_slices
    slices = [R[i * slice_len : (i + 1) * slice_len, :] for i in range(n_slices)]
    half = n_slices // 2

    logits: List[float] = []
    oos_rel_ranks: List[float] = []
    is_winner_counts: Dict[str, int] = {}
    oos_beats_median = 0
    total_splits = 0

    all_idx = set(range(n_slices))
    for is_idx in combinations(range(n_slices), half):
        oos_idx = sorted(all_idx - set(is_idx))
        R_is = np.vstack([slices[i] for i in is_idx])
        R_oos = np.vstack([slices[i] for i in oos_idx])

        sr_is = np.mean(R_is, axis=0) / (np.std(R_is, axis=0, ddof=1) + 1e-12) * math.sqrt(bars_per_year)
        sr_oos = np.mean(R_oos, axis=0) / (np.std(R_oos, axis=0, ddof=1) + 1e-12) * math.sqrt(bars_per_year)

        best_j = int(np.argmax(sr_is))
        win_code = codes[best_j]
        is_winner_counts[win_code] = is_winner_counts.get(win_code, 0) + 1

        # 计算 best_j 在 OOS 中的分位秩 w in (0, 1)，1 代表 OOS 第 1 名
        rank_asc = int(np.sum(sr_oos < sr_oos[best_j])) + 0.5 * int(np.sum(sr_oos == sr_oos[best_j]))
        w = max(1.0 / (2 * M), min(1.0 - 1.0 / (2 * M), rank_asc / M))
        logit = math.log(w / (1.0 - w))
        logits.append(logit)
        oos_rel_ranks.append(w)
        if logit > 0:
            oos_beats_median += 1
        total_splits += 1

    pbo = sum(1 for l in logits if l <= 0.0) / max(1, total_splits)
    top_winners = sorted(is_winner_counts.items(), key=lambda x: -x[1])[:5]
    return {
        "n_candidates": M,
        "n_slices": n_slices,
        "n_combinations": total_splits,
        "pbo_pct": round(pbo * 100.0, 2),
        "median_oos_percentile": round(float(np.median(oos_rel_ranks)) * 100.0, 1),
        "mean_logit": round(float(np.mean(logits)), 3),
        "top_is_winners": [[k, v, round(v / total_splits * 100.0, 1)] for k, v in top_winners],
    }
