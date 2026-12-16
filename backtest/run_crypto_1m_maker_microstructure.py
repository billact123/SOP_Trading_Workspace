"""a96ebae 加密入场分钟级离线认证。只读本地归档，输出同目录 JSON。"""
from __future__ import annotations

import hashlib
import json
import math
import random
import sys
import uuid
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from itertools import product
from pathlib import Path
from statistics import fmean
from typing import NamedTuple

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_crypto_anti_slippage_research as ref
from cleanroom_core import (
    CORE6, DATA_CRYPTO_4H, DATA_CRYPTO_AUDIT, CleanUsCfg, agg_utc_1d,
    build_clean_btc_atrp_map, build_clean_spy_r63, build_clean_us_macro,
    load_all_clean_us_data, load_crypto_4h_csv, load_funding_csv,
    run_clean_joint, run_clean_us,
)

WINDOWS = HERE / "data" / "crypto_1m_entry_windows"
OUTPUT = HERE / "results_crypto_1m_maker_microstructure.json"
START = 1609459200000
END = 1796342400000  # 2026-12-04 UTC 零时，右开
MINUTE = 60000
CUTS = ("2022-06-30", "2024-06-30")
TIMES = (1, 2, 3, 5, 10, 15)
OFFSETS = (0, 2, 5, 10)
COSTS = tuple(product((0, 5, 10), (20, 30, 40)))
POINTS = tuple(product(TIMES, OFFSETS))
REP = tuple(product((3, 5), (0, 2, 5)))
FOUR = "4H_BASELINE_REF"
TAKER = "1M_TAKER_BASELINE"
FB = "POST_ONLY_IOC_FB"
SKIP = "POST_ONLY_SKIP"
HV = "HYBRID_V6_MAKER_DC_TAKER"
HD = "HYBRID_DC_MAKER_V6_TAKER"
SEED = 20261213


def require(ok, message):
    if not ok:
        raise ValueError(message)


@dataclass(frozen=True)
class Config:
    mode: str = TAKER
    timeout: int = 0
    off: int = 0
    slip: int = 0
    stop: int = 20
    touch: bool = False
    engine: str = "BOTH"
    h1: bool = True


class Minute(NamedTuple):
    open: float
    high: float
    low: float
    close: float


class Signal(NamedTuple):
    sym: str
    sig_ms: int
    entry_ms: int
    index: int
    eng: str
    d: int
    sl: float
    atr: float
    scale: float
    score: float


def raw_signal(cd, i, btc):
    """冻结 V0_A96 的原始信号。持仓、冷却和槽位由各路径独立推进。"""
    b, prev, nxt = cd.bars[i], cd.bars[i - 1], cd.bars[i + 1]
    atr = cd.atr14[i]
    if b.is_wknd or nxt.is_wknd or not atr > 0 or math.isnan(cd.e200[i]):
        return None
    d, eng = 0, "V6"
    r, r1 = cd.rsi7[i], cd.rsi7[i - 1]
    if (abs(b.close - b.open) <= 2.2 * atr and 1.8 * cd.bb_s[i] / atr >= 1.6
            and cd.day_adx14[i] >= 25 and not math.isnan(r) and not math.isnan(r1)):
        lo = cd.bb_m[i] - 1.8 * cd.bb_s[i]
        hi = cd.bb_m[i] + 1.8 * cd.bb_s[i]
        lo1 = cd.bb_m[i - 1] - 1.8 * cd.bb_s[i - 1]
        hi1 = cd.bb_m[i - 1] + 1.8 * cd.bb_s[i - 1]
        if ((not cd.day_ready[i] or cd.day_bull[i]) and (b.low <= lo or prev.low <= lo1)
                and min(r, r1) <= 30 and b.close > lo and b.close > b.open
                and r > r1 and b.close >= cd.e200[i]):
            d = 1
        elif ((not cd.day_ready[i] or cd.day_bear[i]) and (b.high >= hi or prev.high >= hi1)
              and max(r, r1) >= 70 and b.close < hi and b.close < b.open
              and r < r1 and b.close <= cd.e200[i]):
            d = -1
    if (not d and cd.day_ready[i] and cd.vol_sma20[i] > 0
            and b.volume >= 1.2 * cd.vol_sma20[i]):
        eng = "DC"
        if cd.day_bull[i] and b.close > cd.hh_dc[i] and b.close > cd.e200[i]:
            d = 1
        elif cd.day_bear[i] and b.close < cd.ll_dc[i] and b.close < cd.e200[i]:
            d = -1
    if d:
        scale = 0.70 if btc.get(b.utc_key, 0) > 0.06 else 1.0
        return Signal(cd.sym, b.open_ms, nxt.open_ms, i, eng, d, b.close - d * 2 * atr,
                      atr, scale, d * cd.rs63[i])


def read_windows(path, expected):
    windows = defaultdict(list)
    with path.open("r", encoding="utf-8-sig") as f:
        next(f)
        for line in f:
            key, t, o, h, l, c, _, end = line.split(",")
            key = int(key)
            rows = windows[key]
            m = Minute(float(o), float(h), float(l), float(c))
            if (int(t) != key + len(rows) * MINUTE or int(end) != int(t) + MINUTE - 1
                    or not 0 < m.low <= min(m.open, m.close) <= max(m.open, m.close) <= m.high
                    or not all(map(math.isfinite, m))):
                raise ValueError(f"分钟时间或价格异常 {path.name} {t}")
            rows.append(m)
    require(windows.keys() == expected.keys(), f"原始信号与窗口集合不一致 {path.name}")
    diffs = []
    for t, rows in windows.items():
        require(len(rows) == 240, f"分钟数异常 {path.name} {t}")
        b = expected[t]
        actual = [rows[0].open, max(r.high for r in rows), min(r.low for r in rows), rows[-1].close]
        target = [b.open, b.high, b.low, b.close]
        if actual != target:
            diffs.append(dict(entry_bar_ms=t, date=b.date_str, len=len(rows),
                              bar_4h=target, agg_1m=actual))
    return dict(windows), diffs


@dataclass
class Market:
    coins: dict
    btc: dict
    funding: dict
    windows: dict
    timeline: list
    audit: dict
    paths: dict = field(default_factory=dict)


def load_market(folder=None):
    full = folder is None
    manifest = json.loads((WINDOWS / "manifest.json").read_text("utf-8")) if full else None
    bars = {s: load_crypto_4h_csv((folder or DATA_CRYPTO_4H) / f"crypto_{s}_4h.csv") for s in CORE6}
    btc_days = agg_utc_1d(bars["BTCUSDT"])
    btc = build_clean_btc_atrp_map(bars["BTCUSDT"])
    coins, funding, windows, audit = {}, {}, {}, {}
    dates, signals = {}, defaultdict(list)
    for s in CORE6:
        cd = coins[s] = ref.FlexCoinData(s, bars[s], agg_utc_1d(bars[s]), btc_days)
        funding[s] = load_funding_csv((folder or DATA_CRYPTO_AUDIT) / f"funding_{s}.csv")
        require(not bars[s] or funding[s][0], f"缺资金费 {s}")
        expected = {}
        for i, b in enumerate(bars[s]):
            if START <= b.open_ms < END:
                dates[b.open_ms] = b.date_str
            if i == 0 or i + 1 >= len(bars[s]) or not START <= bars[s][i + 1].open_ms < END:
                continue
            sig = raw_signal(cd, i, btc)
            if sig:
                require(sig.entry_ms > b.close_ms, f"信号时间异常 {sig}")
                expected[sig.entry_ms] = bars[s][i + 1]
                if sig.sig_ms >= START:
                    signals[sig.sig_ms].append(sig)
        path = (folder or WINDOWS) / f"{s}_1m_windows.csv"
        source = path.read_bytes()
        windows[s], diffs = read_windows(path, expected)
        # Git 以 LF 存储，manifest 按原归档 CRLF 计算。
        sha = hashlib.sha256(source.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")).hexdigest()
        audit[s] = dict(windows=len(expected), exact=len(expected) - len(diffs),
                        discrepancies=diffs, sha256=sha)
        if full:
            m = manifest["coins"][s]
            require(sha == m["csv_sha256"] and len(expected) == m["expected_windows"]
                    and diffs == m["discrepancies"] and audit[s]["exact"] == m["reconciled_ok"],
                    f"归档核验失败 {s} {diffs[:3]}")
    count = sum(v["windows"] for v in audit.values())
    exact = sum(v["exact"] for v in audit.values())
    if full:
        require((count, exact) == (2221, 2219), "归档总数不符")
        known = {(s, d["entry_bar_ms"]) for s, v in audit.items() for d in v["discrepancies"]}
        require(known == {("BTCUSDT", 1730145600000), ("SOLUSDT", 1699617600000)},
                "出现清单以外的差异窗口")
    timeline = [(t, dates[t], signals.get(t, ())) for t in sorted(dates)]
    return Market(coins, btc, funding, windows, timeline,
                  dict(windows=count, exact=exact, rows=count * 240, coins=audit))


class Fill(NamedTuple):
    kind: str
    minute: int
    price: float
    chase: float = 0.0

    @property
    def fee(self):
        return 0.0002 if self.kind == "maker" else 0.0005


def valid_distance(sig, price):
    return 0.5 * sig.atr <= sig.d * (price - sig.sl) <= 5 * sig.atr


def execute(sig, rows, cfg):
    d = sig.d
    o = rows[0].open
    if (cfg.mode in (FOUR, TAKER) or (cfg.mode == HV and sig.eng == "DC")
            or (cfg.mode == HD and sig.eng == "V6")):
        px = o * (1 + d * cfg.slip / 10000)
        return Fill("taker", 0, px) if valid_distance(sig, px) else Fill("invalid", 0, 0)
    limit = o * (1 - d * cfg.off / 10000)
    if not valid_distance(sig, limit):
        return Fill("invalid", 0, 0)
    for i in range(cfg.timeout):
        extreme = rows[i].low if d == 1 else rows[i].high
        if d * (extreme - limit) < 0 or (cfg.touch and extreme == limit):
            return Fill("maker", i, limit)
    if cfg.mode == SKIP:
        return Fill("skipped", cfg.timeout, 0)
    ot = rows[cfg.timeout].open
    chase = d * (ot - o) / o * 10000
    px = ot * (1 + d * cfg.slip / 10000)
    if d * (ot - sig.sl) <= 0 or not valid_distance(sig, px):
        return Fill("fallback_aborted", cfg.timeout, 0, chase)
    return Fill("fallback", cfg.timeout, px, chase)


def minute_path(rows, minute, d, sl, tp, entry):
    """成交分钟只查止损。收盘追踪使用的极值不含成交前的分钟。"""
    peak = entry
    for j in range(minute, len(rows)):
        b = rows[j]
        adverse, good = (b.low, b.high) if d == 1 else (b.high, b.low)
        if d * (adverse - sl) <= 0:
            return sl, True, j, peak
        if j > minute and tp and d * (good - tp) >= 0:
            return tp, False, j, peak
        if d * (good - peak) > 0:
            peak = good
    return 0, False, None, peak


def four_hour_path(b, d, sl, tp, peak, held):
    adverse, good = (b.low, b.high) if d == 1 else (b.high, b.low)
    if held and d * (b.open - sl) <= 0:
        return b.open, True, None, peak
    if d * (adverse - sl) <= 0:
        return sl, True, None, peak
    if tp and d * (good - tp) >= 0:
        return b.open if held and d * (b.open - tp) >= 0 else tp, False, None, peak
    return 0, False, None, good if d * (good - peak) > 0 else peak


@dataclass
class Trade:
    sig: Signal
    fill: Fill
    qty: float
    notional: float
    sl: float
    tp: float
    peak: float
    exit_ms: int = 0
    exit_px: float = 0.0
    pnl: float = 0.0
    first_sl: bool = False

    @property
    def entry_ms(self):
        return self.sig.entry_ms + self.fill.minute * MINUTE

    @property
    def net_bp(self):
        return 10000 * self.pnl / self.notional

    @property
    def net_r(self):
        return self.pnl / (self.qty * abs(self.fill.price - self.sig.sl))


@dataclass
class Run:
    cfg: Config
    dates: list = field(default_factory=list)
    equity: list = field(default_factory=list)
    free: list = field(default_factory=list)
    signals: list = field(default_factory=list)
    attempts: dict = field(default_factory=dict)
    trades: dict = field(default_factory=dict)
    trips: int = 0
    fee: float = 0.0
    fund: float = 0.0


def open_trade(sig, fill, equity, risk_mult, available):
    d, ent = sig.d, fill.price
    dist = d * (ent - sig.sl)
    risk = 0.0143 * risk_mult * (0.85 if d == -1 else 1.0) * sig.scale
    notional = min((equity * risk / dist) * ent, equity * 0.714, available)
    if available > 50 and notional >= 20:
        tp = ent + d * 1.15 * dist if sig.eng == "V6" else 0
        return Trade(sig, fill, notional / ent, notional, sig.sl, tp, ent)


def advance(data, p, t, b, atr, run):
    sig, ent = p.sig, p.fill.price
    d = sig.d
    first = t == sig.entry_ms
    if first and run.cfg.mode != FOUR:
        key = (sig, p.fill.minute, ent)
        if key not in data.paths:
            data.paths[key] = minute_path(data.windows[sig.sym][t], p.fill.minute, d, p.sl, p.tp, ent)
        ex, stop, minute, p.peak = data.paths[key]
    else:
        ex, stop, minute, p.peak = four_hour_path(b, d, p.sl, p.tp, p.peak, not first)
    if not ex:
        if sig.eng == "DC":
            trail = p.peak - d * 3.5 * atr
            if d * (trail - p.sl) > 0:
                p.sl = trail
        return
    p.exit_ms = b.close_ms if minute is None else t + (minute + 1) * MINUTE - 1
    p.first_sl = first and stop
    p.exit_px = ex * (1 - d * run.cfg.stop / 10000) if stop else ex
    times, rates = data.funding[sig.sym]
    # 保留 V0_A96 逐项浮点累加次序，Python 3.12 的 sum 会改用补偿求和。
    sr = 0.0
    for i in range(bisect_right(times, p.entry_ms), bisect_right(times, p.exit_ms)):
        sr += rates[i]
    fund = d * p.notional * sr
    fee = p.qty * (ent * p.fill.fee + p.exit_px * 0.0005)
    run.fund += fund
    run.fee += fee
    p.pnl = d * p.qty * (p.exit_px - ent) - fee - fund


def simulate(data, cfg):
    run = Run(cfg)
    eq = peak = 10000.0
    positions, last_sig, due = {}, {}, defaultdict(list)
    for t, date, raw in data.timeline:
        mtm = eq
        for s, p in positions.items():
            cd = data.coins[s]
            i = cd.idx_by_ms.get(t)
            if i is not None:
                mtm += p.sig.d * p.qty * (cd.bars[i].open - p.fill.price)
        dd = (peak - mtm) / peak if cfg.h1 else 0
        mult = 0.35 if dd >= 0.28 else 0.65 if dd >= 0.18 else 1.0
        if t in due and not run.trips:
            # 开盘即按原分数预留挂单槽，不用未来未成交结果给低分信号补发第 0 分钟订单。
            slots = 3 - len(positions)
            for sig in sorted(due.pop(t), key=lambda x: -x.score):
                if not slots or sig.sym in positions:
                    continue
                cd = data.coins[sig.sym]
                rows = ((cd.bars[cd.idx_by_ms[t]],) if cfg.mode == FOUR
                        else data.windows[sig.sym][t])
                fill = execute(sig, rows, cfg)
                run.attempts[sig] = fill
                if fill.kind == "invalid":
                    continue
                slots -= 1
                if not fill.price:
                    continue
                available = eq * 3 - sum(p.notional for p in positions.values())
                p = open_trade(sig, fill, eq, mult, available)
                if p is not None:
                    positions[sig.sym] = run.trades[sig] = p

        closed = []
        for s, p in positions.items():
            cd = data.coins[s]
            i = cd.idx_by_ms.get(t)
            if i is None:
                continue
            advance(data, p, t, cd.bars[i], cd.atr14[i], run)
            if p.exit_ms:
                eq += p.pnl
                closed.append(s)
        for s in closed:
            del positions[s]

        mtm, used = eq, 0.0
        for s, p in positions.items():
            cd = data.coins[s]
            i = cd.idx_by_ms.get(t)
            if i is not None:
                mark = cd.bars[i].close
                mtm += p.sig.d * p.qty * (mark - p.fill.price)
                used += p.qty * mark
                if t == data.timeline[-1][0]:
                    p.pnl = p.sig.d * p.qty * (mark - p.fill.price)
        peak = max(peak, mtm)
        if (peak - mtm) / peak >= 0.40:
            run.trips = 1
        if not run.dates or run.dates[-1] != date:
            run.dates.append(date)
            run.equity.append(0)
            run.free.append(0)
        run.equity[-1] = mtm
        run.free[-1] = max(0, min(1, 1 - (used / 5) / max(mtm, 1)))
        if run.trips:
            continue
        for sig in raw:
            if (sig.sym in positions or cfg.engine not in ("BOTH", sig.eng)
                    or sig.index - last_sig.get(sig.sym, -99999) < 4):
                continue
            last_sig[sig.sym] = sig.index
            run.signals.append(sig)
            due[sig.entry_ms].append(sig)
    return run


def curve(equity):
    arr = np.asarray(equity)
    peak = np.maximum.accumulate(arr)
    dd = float(np.max((peak - arr) / peak)) * 100
    cagr = ((equity[-1] / equity[0]) ** (365.25 / len(arr)) - 1) * 100
    return dict(cagr_pct=cagr, maxdd_pct=dd, calmar=cagr / dd if dd else 0)


def summary(run):
    closed = [p for p in run.trades.values() if p.exit_ms]
    return dict(**asdict(run.cfg), **curve(run.equity), trades=len(closed),
                signals=len(run.signals), orders=dict(Counter(x.kind for x in run.attempts.values())),
                open_end=len(run.trades) - len(closed), trips=run.trips,
                win_pct=100 * sum(p.pnl > 0 for p in closed) / max(1, len(closed)),
                fee=run.fee, funding=run.fund, end_equity=run.equity[-1])


def check_reference(data, run):
    cfg = ref.ResearchCfg("V0_A96", "冻结基线", "BASE",
                          taker_entry_slip=run.cfg.slip / 10000, sl_slip=run.cfg.stop / 10000)
    original = ref.run_flex_crypto(data.coins, data.btc, data.funding, START, END, cfg)
    require(original["_dates"] == run.dates and original["_eq"] == run.equity
            and original["trades"] == summary(run)["trades"], "4H 基线偏离 V0_A96")
    return dict(days=len(run.dates), trades=original["trades"], max_abs_eq_diff=0.0)


def average(values):
    return fmean(values) if values else None


def groups(run):
    result = {}
    for kind in ("maker", "fallback", "fallback_aborted", "skipped", "taker", "invalid"):
        attempts = [s for s, f in run.attempts.items() if f.kind == kind]
        closed = [run.trades[s] for s in attempts if s in run.trades and run.trades[s].exit_ms]
        wins = [p.net_r for p in closed if p.pnl > 0]
        losses = [-p.net_r for p in closed if p.pnl < 0]
        result[kind] = dict(
            attempts=len(attempts), share_pct=100 * len(attempts) / max(1, len(run.attempts)),
            closed=len(closed), win_pct=100 * len(wins) / len(closed) if closed else None,
            payoff_r=fmean(wins) / fmean(losses) if wins and losses else None,
            mean_r=average([p.net_r for p in closed]),
            first_sl_pct=100 * sum(p.first_sl for p in closed) / len(closed) if closed else None,
            chase_bp=average([run.attempts[s].chase for s in attempts])
            if kind in ("fallback", "fallback_aborted") else None)
    return result


def paired(run, base, detail=False):
    """同信号等名义本金，未成交一侧记零，保留路径变动产生的非重合交易。"""
    require((run.cfg.slip, run.cfg.stop) == (base.cfg.slip, base.cfg.stop), "配对成本不同")
    common, one_sided, fees, improvement, chase, ledger = [], [], [], [], [], []
    closed_pairs = []
    for sig in sorted(run.trades.keys() | base.trades.keys()):
        a, b = run.trades.get(sig), base.trades.get(sig)
        edge = (a.net_bp if a else 0) - (b.net_bp if b else 0)
        both = a is not None and b is not None
        if both and a.exit_ms and b.exit_ms:
            closed_pairs.append(edge)
        (common if both else one_sided).append(edge)
        maker = both and a.fill.kind == "maker"
        fees.append(3 if maker else 0)
        # 以 open_0 为分母，限价相对同成本直接吃单的改善含避免的冲击。
        improvement.append(run.cfg.off + run.cfg.slip if maker else 0)
        chase.append(a.fill.chase if both else 0)
        if detail:
            f = run.attempts.get(sig)
            ledger.append(dict(sym=sig.sym, sig_ms=sig.sig_ms, eng=sig.eng, d=sig.d,
                               kind=f.kind if f else "absent", minute=f.minute if f else None,
                               entry=a.fill.price if a else None, baseline_entry=b.fill.price if b else None,
                               exit_ms=a.exit_ms if a else None, baseline_exit_ms=b.exit_ms if b else None,
                               net_bp=a.net_bp if a else None, baseline_bp=b.net_bp if b else None,
                               edge_bp=edge, fee_bp=fees[-1], improvement_bp=improvement[-1],
                               chase_bp=chase[-1], residual_bp=fees[-1] + improvement[-1] - chase[-1] - edge))
    n = len(common) + len(one_sided)
    fee, price, delay = map(fmean, (fees, improvement, chase))
    net = (sum(common) + sum(one_sided)) / n
    miss = -sum(one_sided) / n
    stats = dict(n=n, matched=len(common), matched_net_bp=average(common),
                 closed_pairs=len(closed_pairs), closed_net_bp=average(closed_pairs),
                 candidate_only=len(run.trades) - len(common), baseline_only=len(base.trades) - len(common),
                 fee_bp=fee, improvement_bp=price, chase_bp=delay, missed_cost_bp=miss,
                 selection_cost_bp=fee + price - delay - net - miss, net_bp=net)
    if detail:
        stats["ledger"] = ledger
    return stats


def truncate_copy(folder, cutoff):
    end = int(datetime.fromisoformat(cutoff).replace(tzinfo=timezone.utc).timestamp() * 1000) + 86400000
    removed = Counter()
    for s in CORE6:
        for name, path, col in (
            ("4h", DATA_CRYPTO_4H / f"crypto_{s}_4h.csv", 1),
            ("1m", WINDOWS / f"{s}_1m_windows.csv", 7),
            ("funding", DATA_CRYPTO_AUDIT / f"funding_{s}.csv", 0),
        ):
            with path.open("rb") as src, (folder / path.name).open("xb") as dst:
                dst.write(next(src))
                for line in src:
                    if int(line.split(b",")[col]) < end:
                        dst.write(line)
                    else:
                        removed[name] += 1
    require(removed["4h"] and removed["1m"], "未截去未来行情")
    return end, dict(removed)


def compare_prefix(full, short, end):
    # 最后一根之后的入场不在交集内。比较完整键集，避免缺单被交集掩盖。
    signals = [s for s in full.signals if s.entry_ms < end]
    attempts = {s: f for s, f in full.attempts.items() if s.entry_ms < end}

    def events(run):
        entries = [(s, p.entry_ms, p.fill, p.qty, p.notional, p.tp)
                   for s, p in run.trades.items() if p.entry_ms < end]
        exits = [(s, p.exit_ms, p.exit_px, p.pnl, p.first_sl)
                 for s, p in run.trades.items() if 0 < p.exit_ms < end]
        return entries, exits

    entries, exits = events(short)
    require(signals and entries and exits and signals == short.signals
            and attempts == short.attempts and events(full) == (entries, exits), "截断信号或成交偏移")
    dates = [d for d in full.dates if datetime.fromisoformat(d).replace(
        tzinfo=timezone.utc).timestamp() * 1000 < end]
    require(dates and dates == short.dates, "截断日历缺失")
    err = max(abs(x - y) for x, y in zip(full.equity[:len(dates)], short.equity, strict=True))
    require(err == 0.0, f"截断净值偏移 {err}")
    return dict(**asdict(short.cfg), days=len(dates), signals=len(signals), attempts=len(attempts),
                entries=len(entries), exits=len(exits), signals_equal=True, fills_equal=True,
                max_abs_eq_diff=err)


def physical_checks(data, point, cuts=CUTS):
    full = [simulate(data, Config(mode, *pt, slip))
            for mode, pt in ((TAKER, (0, 0)), (FB, point), (HV, point)) for slip in (0, 5)]
    checks = []
    for cutoff in cuts:
        # 继承工作区权限。Windows 的临时目录 0700 会阻断沙箱自身读取。
        tmp = HERE / f"micro_cut_{uuid.uuid4().hex}"
        tmp.mkdir()
        try:
            end, removed = truncate_copy(tmp, cutoff)
            short = load_market(tmp)
            checks.append(dict(cutoff=cutoff, removed=removed, windows=short.audit["windows"],
                               checks=[compare_prefix(r, simulate(short, r.cfg), end) for r in full]))
        finally:
            for csv in tmp.glob("*.csv"):
                csv.unlink()
            tmp.rmdir()
    return checks


def bootstrap(paired_noh1, runs=5000, seed=SEED):
    """与 a96ebae 的随机序列、分位下标和 H5b 逐日算法对齐，沿路径维向量化。"""
    rng = random.Random(seed)
    n = len(paired_noh1)
    require(n >= 30, "抽样日历不足")
    starts = np.array([[rng.randrange(max(1, n - 30)) for _ in range(61)]
                       for _ in range(runs)], dtype=np.int32).T.copy()
    u, c = np.array([(row[1], row[3]) for row in paired_noh1]).T
    us, cr = np.full(runs, 0.65), np.full(runs, 0.35)
    un, cn, up, cp, peak = (np.ones(runs) for _ in range(5))
    max_u, max_c, dd, counts = (np.zeros(runs) for _ in range(4))
    for j in range(1825):
        k = starts[j // 30] + j % 30
        du, dc = (up - un) / up, (cp - cn) / cp
        ru = np.maximum(0.01, 1 + u[k] * np.where(du >= .22, .35, np.where(du >= .15, .65, 1)))
        rc = np.maximum(0.01, 1 + c[k] * np.where(dc >= .28, .35, np.where(dc >= .18, .65, 1)))
        us *= ru
        cr *= rc
        un *= ru
        cn *= rc
        up = np.maximum(up, un)
        cp = np.maximum(cp, cn)
        max_u = np.maximum(max_u, (up - un) / up)
        max_c = np.maximum(max_c, (cp - cn) / cp)
        total = us + cr
        reb = (total > 1e-9) & (np.abs(cr / total - .35) >= .08)
        diff = cr - total * .35
        amount = np.where(reb, np.minimum(np.abs(diff), total * .15), 0)
        credit = amount - amount * .0005
        cr += np.where(diff > 0, -amount, credit)
        us += np.where(diff > 0, credit, -amount)
        counts += reb
        total = us + cr
        peak = np.maximum(peak, total)
        dd = np.maximum(dd, (peak - total) / peak)
    ordered = np.sort(dd * 100)
    cg = (total ** (1 / (1825 / 365.25)) - 1) * 100
    med = float(np.sort(cg)[runs // 2])
    p50 = float(ordered[runs // 2])
    ut, ct = max_u * 100 >= 35, max_c * 100 >= 40
    return dict(runs=runs, seed=seed, block_days=30, horizon_days=1825, paired_days=n,
                med_cagr=med, med_calmar=med / max(p50, .1), p50_dd=p50,
                p95_dd=float(ordered[int(.95 * runs)]), p99_dd=float(ordered[int(.99 * runs)]),
                any_leg_trip_pct=int((ut | ct).sum()) / runs * 100,
                us_trip_pct=int(ut.sum()) / runs * 100, cr_trip_pct=int(ct.sum()) / runs * 100,
                avg_rebals_5y=float(counts.mean()))


def us_legs():
    symbols = load_all_clean_us_data()
    qqq = symbols["QQQUSDT"]
    regimes, shield = build_clean_us_macro(qqq, symbols["VIX"], vix_thr=28.0)
    spy = build_clean_spy_r63(symbols["SPYUSDT"])
    q4 = [symbols[s] for s in ref.Q4_NEW34_SYMS]
    pit = [x for s, x in symbols.items() if s not in ("QQQUSDT", "SPYUSDT", "VIX")
           and x.cat not in ("macro", "etf_pos", "etf_inv", "gold")]
    for name, stocks in (("Q4_NEW34", q4), ("PIT_TOP30", pit)):
        legs = {}
        for h1 in (True, False):
            kwargs = dict(pit_mode="PIT_TOP30_DV_ANNUAL") if name == "PIT_TOP30" else {}
            cfg = CleanUsCfg(name, risk_pct=.015, fee_side=.0005, dd_throttle=h1,
                             sector_scales=(1., .80, .60), tilt_mode="RS_MILD", **kwargs)
            legs[h1] = run_clean_us(stocks, qqq, regimes, shield, spy, cfg, "2017-01-01", "2026-12-03")
        yield name, legs


def joint_tests(data, point):
    crypto = {(slip, mode, h1): simulate(data, Config(mode, *pt, slip, h1=h1))
              for slip in (0, 5) for mode, pt in ((TAKER, (0, 0)), (FB, point))
              for h1 in (True, False)}
    results = []
    for name, legs in us_legs():
        for slip, mode in product((0, 5), (TAKER, FB)):
            joint = {}
            for h1, us in legs.items():
                cr = crypto[slip, mode, h1]
                joint[h1] = run_clean_joint(
                    us["_dates"], us["_eq"], us["_idle_frac"], cr.dates, cr.equity, cr.free,
                    "2021-01-01", rebalance_mode="H5B" if h1 else "NONE",
                    add_yield=False, fix_lagged_idle_yield=True)
            hist = joint[True]
            results.append(dict(universe=name, slip=slip, stop=20, mode=mode,
                                start=hist["start_date"], end=hist["end_date"],
                                **curve(hist["_eq"]), rebalances=hist["rebal_count"],
                                bootstrap=bootstrap(joint[False]["_paired"])))
    return results


def grid(data):
    baselines, matrix, strict, parity = [], [], {}, []
    for slip, stop in COSTS:
        base = simulate(data, Config(slip=slip, stop=stop))
        four = simulate(data, replace(base.cfg, mode=FOUR))
        parity.append(dict(slip=slip, stop=stop, **check_reference(data, four)))
        b = summary(base)
        baselines.extend([summary(four), b])
        for mode, points in ((FB, POINTS), (SKIP, product((3, 5, 10, 15), (0, 5)))):
            for pt in points:
                for touch in (False, True):
                    r = simulate(data, Config(mode, *pt, slip, stop, touch))
                    row = summary(r)
                    row.update(lift_pp=row["cagr_pct"] - b["cagr_pct"],
                               dd_delta_pp=row["maxdd_pct"] - b["maxdd_pct"],
                               calmar_delta=row["calmar"] - b["calmar"])
                    matrix.append(row)
                    if not touch and mode == FB:
                        strict[pt, slip, stop] = row
    # 先固定同一个点，再做联合抽样。按 5bp 下两档止损滑点较小的年化增量排序。
    best = max(POINTS, key=lambda pt: min(strict[pt, 5, stop]["lift_pp"] for stop in (20, 30)))
    return baselines, matrix, strict, parity, best


def breakdown(data, best):
    ablation, adverse = [], []
    for slip, stop in COSTS:
        base = simulate(data, Config(slip=slip, stop=stop))
        for eng in ("V6", "DC"):
            ablation.append(summary(simulate(data, replace(base.cfg, engine=eng))))
        for pt in sorted(set(REP) | {best}):
            cfg = Config(FB, *pt, slip, stop)
            for spec in (replace(cfg, mode=HV), replace(cfg, mode=HD),
                         replace(cfg, engine="V6"), replace(cfg, engine="DC")):
                ablation.append(summary(simulate(data, spec)))
            r = simulate(data, cfg)
            adverse.append(dict(**asdict(cfg), groups=groups(r),
                                paired=paired(r, base, detail=slip in (0, 5) and stop == 20)))
    return ablation, adverse


def neighbors(pt):
    i, j = TIMES.index(pt[0]), OFFSETS.index(pt[1])
    return [(t, o) for a, t in enumerate(TIMES) for b, o in enumerate(OFFSETS)
            if max(abs(a - i), abs(b - j)) == 1]


def assess(best, strict, adverse, joint, checks, audit):
    gate1 = (audit["windows"] == 2221 and audit["exact"] == 2219
             and tuple(x["cutoff"] for x in checks) == CUTS
             and all(len(x["checks"]) == 6 and all(
                 r["max_abs_eq_diff"] == 0 and r["signals_equal"] and r["fills_equal"]
                 for r in x["checks"]) for x in checks))
    gates = {}
    for slip in (0, 5):
        details = []
        for stop in (20, 30):
            row = strict[best, slip, stop]
            around = neighbors(best)
            pos = sum(strict[p, slip, stop]["lift_pp"] > 0 for p in around)
            edge = next(x["paired"] for x in adverse if (x["timeout"], x["off"]) == best
                        and x["slip"] == slip and x["stop"] == stop and not x["touch"])
            ok = (row["lift_pp"] >= (1.0 if slip else .5) and row["dd_delta_pp"] <= .2
                  and row["calmar_delta"] >= 0 and pos / len(around) >= .60)
            details.append(dict(stop=stop, lift_pp=row["lift_pp"], dd_delta_pp=row["dd_delta_pp"],
                                calmar_delta=row["calmar_delta"], positive=pos, neighbors=around,
                                net_bp=edge["net_bp"], matched_net_bp=edge["matched_net_bp"],
                                gate2=ok, gate3=min(edge["net_bp"], edge["matched_net_bp"]) > 0))
        tails = {}
        for name in ("Q4_NEW34", "PIT_TOP30"):
            b, a = [next(x for x in joint if x["universe"] == name and x["slip"] == slip
                         and x["mode"] == mode) for mode in (TAKER, FB)]
            delta = {k: a["bootstrap"][k] - b["bootstrap"][k]
                     for k in ("p95_dd", "p99_dd", "any_leg_trip_pct", "med_calmar")}
            ok = (max(delta["p95_dd"], delta["p99_dd"], delta["any_leg_trip_pct"]) <= 0
                  and delta["med_calmar"] > 0)
            tails[name] = dict(**delta, historical_calmar_delta=a["calmar"] - b["calmar"], gate4=ok)
        flags = [gate1, all(x["gate2"] for x in details), all(x["gate3"] for x in details),
                 all(x["gate4"] for x in tails.values())]
        gates[slip] = dict(gate1=flags[0], gate2=flags[1], gate3=flags[2], gate4=flags[3],
                           passed=all(flags), details=details, tails=tails)
    verdict = "No-Go"
    if gates[5]["passed"]:
        if gates[0]["passed"]:
            verdict = "Go"
        # 规格未量化“微负”，以零冲击年化门槛的相反数作下界。
        elif min(x["lift_pp"] for x in gates[0]["details"]) >= -.5:
            verdict = "Conditional-Go"
    return gates, verdict


def main():
    data = load_market()
    print("windows", data.audit["windows"], "exact", data.audit["exact"], flush=True)
    baselines, matrix, strict, parity, best = grid(data)
    print("4H parity", len(parity), "matrix", len(matrix), "best", best, flush=True)
    ablation, adverse = breakdown(data, best)
    checks = physical_checks(data, best)
    print("ablation", len(ablation), "physical", sum(len(x["checks"]) for x in checks),
          "max_abs_eq_diff", max(r["max_abs_eq_diff"] for x in checks for r in x["checks"]), flush=True)
    joint = joint_tests(data, best)
    gates, verdict = assess(best, strict, adverse, joint, checks, data.audit)
    result = dict(version="a96ebae", start=data.timeline[0][1], end=data.timeline[-1][1],
                  audit=data.audit, parity=parity, baselines=baselines, matrix=matrix,
                  best=dict(timeout=best[0], off=best[1]), ablation=ablation, adverse=adverse,
                  physical=checks, joint=joint, gates=gates, verdict=verdict)
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                      encoding="utf-8")
    print("joint", len(joint), "runs", joint[0]["bootstrap"]["runs"], "verdict", verdict)


if __name__ == "__main__":
    main()
