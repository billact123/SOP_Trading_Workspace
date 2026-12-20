"""BRG Phase 1 只读洁净室引擎单测：基线零误差、合成 K 线全分支状态机与双截点物理截断零前瞻。"""
from __future__ import annotations

import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parent.parent
CR_DIR = ROOT / "backtest" / "audit_2adb957_cleanroom"
BT_DIR = ROOT / "backtest"
for p in (str(CR_DIR), str(BT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from cleanroom_core import (  # noqa: E402
    CleanCoinData,
    CleanCryptoCfg,
    CleanUsCfg,
    CleanUsSym,
    CrBar4H,
    agg_utc_1d,
    build_clean_spy_r63,
    build_clean_us_macro,
    load_all_clean_us_data,
    run_clean_crypto,
    run_clean_us,
)
from run_a1_h1_cert import US_END, US_POOLS, US_START, load_crypto_bundle, make_us_pools, run_us_a1_h1  # noqa: E402
from run_brg_phase1_cert import BrgCfg, run_crypto_brg, run_us_brg  # noqa: E402


def _make_us_sym(
    symbol: str,
    dates: List[str],
    ohlcv: List[tuple],
    *,
    cat: str = "stock",
    atr_val: float = 2.0,
    hh40_val: float = 100.0,
    volsma_val: float = 100.0,
) -> CleanUsSym:
    n = len(dates)
    bars = []
    closes, highs, lows, vols = [], [], [], []
    for ds, (o, h, l, c, v) in zip(dates, ohlcv):
        dt = datetime.strptime(ds, "%Y-%m-%d")
        bars.append({"date": ds, "year": dt.year, "month": dt.month, "open": o, "high": h, "low": l, "close": c, "volume": v})
        closes.append(c)
        highs.append(h)
        lows.append(l)
        vols.append(v)
    return CleanUsSym(
        symbol=symbol,
        yahoo=symbol,
        cat=cat,
        tags=set(),
        bars=bars,
        close=closes,
        high=highs,
        low=lows,
        vol=vols,
        sma5=[c for c in closes],
        ema20=[c * 0.9 for c in closes],
        ema50=[c * 0.85 for c in closes],
        ema100=[min(c * 0.8, 80.0) for c in closes],
        ema200=[min(c * 0.75, 75.0) for c in closes],
        atr14=[atr_val] * n,
        rsi2=[50.0] * n,
        volsma20=[volsma_val] * n,
        hh40=[hh40_val] * n,
        atrpct=[3.0] * n,
        er63=[0.4] * n,
        by_date={ds: i for i, ds in enumerate(dates)},
    )


def _gen_weekdays(n: int, start: str = "2020-01-01") -> List[str]:
    d = datetime.strptime(start, "%Y-%m-%d")
    out: List[str] = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.strftime("%Y-%m-%d"))
        d += timedelta(days=1)
    return out


def _make_cr_4h_bars(specs: List[tuple], start_dt: str = "2024-01-01") -> List[CrBar4H]:
    """specs: list of (open, high, low, close, volume)."""
    t0 = datetime.strptime(start_dt, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    # 确保起始为周一避免周末屏蔽干扰，除非用例显式指定周末日期
    out: List[CrBar4H] = []
    cur = t0
    for o, h, l, c, v in specs:
        ot = int(cur.timestamp() * 1000)
        ct = ot + 4 * 3600 * 1000 - 1
        out.append(CrBar4H(
            open_ms=ot, close_ms=ct, open=o, high=h, low=l, close=c, volume=v,
            utc_key=cur.year * 10000 + cur.month * 100 + cur.day,
            date_str=cur.strftime("%Y-%m-%d"),
            is_wknd=(cur.weekday() >= 5),
        ))
        cur += timedelta(hours=4)
    return out


def _make_synthetic_coin(sym: str, bars: List[CrBar4H], *, atr_val: float = 2.0, bull: bool = True, hh: float = 100.0, ll: float = 100.0) -> CleanCoinData:
    cd = CleanCoinData.__new__(CleanCoinData)
    n = len(bars)
    cd.sym = sym
    cd.b4h = bars
    cd.b1d = agg_utc_1d(bars)
    cd.idx4h = {b.open_ms: i for i, b in enumerate(bars)}
    cd.e200 = [80.0 if bull else 120.0] * n
    cd.atr14 = [atr_val] * n
    cd.bb_m = [math.nan] * n
    cd.bb_s = [math.nan] * n
    cd.rsi7 = [math.nan] * n
    cd.vol_sma20 = [100.0] * n
    cd.hh = [hh] * n
    cd.ll = [ll] * n
    cd.day_ready = [True] * n
    cd.day_bull = [bull] * n
    cd.day_bear = [not bull] * n
    cd.day_adx14 = [30.0] * n
    cd.rs63 = [0.2 if bull else -0.2] * n
    return cd


def test_baseline_and_a1_zero_parity() -> None:
    all_us = load_all_clean_us_data()
    qqq, spy, vix = all_us["QQQUSDT"], all_us["SPYUSDT"], all_us["VIX"]
    reg, sh_map = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)
    pools = make_us_pools(all_us)
    for p in US_POOLS:
        uc = CleanUsCfg(code=p, tilt_mode="RS_MILD", sector_scales=(1.0, 0.80, 0.60), pit_mode="PIT_TOP30_DV_ANNUAL" if p == "PIT_TOP30_27Y" else "NONE", fee_side=0.0005, slip_side=0.0005)
        ref = run_clean_us(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END)
        got = run_us_brg(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END, BrgCfg())
        assert max(abs(a - b) for a, b in zip(ref["_eq"], got["_eq"])) == 0.0
        assert ref["trades"] == got["trades"] and ref["trips"] == got["trips"]
        ref_a1 = run_us_a1_h1(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END, a1_cap_mult=1.50)
        got_a1 = run_us_brg(pools[p], qqq, reg, sh_map, spy63, uc, US_START[p], US_END, BrgCfg(a1_cap_mult=1.50))
        assert max(abs(a - b) for a, b in zip(ref_a1["_eq"], got_a1["_eq"])) == 0.0

    cb = load_crypto_bundle()
    ms_2018 = int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    for is_oos, key_c, s_ms, e_ms in ((False, "coins_main", ms_2021, ms_2027), (True, "coins_oos", ms_2018, ms_2021)):
        cc = CleanCryptoCfg(code="CR", risk_pct=0.0143, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, short_risk_mult=0.85, sl_slip=0.0020, fee_side=0.0005, dc_be_r=0.0, synthetic_8h_fund_rate=0.0001 if is_oos else None)
        ba = cb["btc_atrp_oos"] if is_oos else cb["btc_atrp_main"]
        fd = {} if is_oos else cb["funding_main"]
        ref_c = run_clean_crypto(cb[key_c], ba, fd, s_ms, e_ms, cc)
        got_c = run_crypto_brg(cb[key_c], ba, fd, s_ms, e_ms, cc, BrgCfg())
        assert max(abs(a - b) for a, b in zip(ref_c["_eq"], got_c["_eq"])) == 0.0
        assert ref_c["trades"] == got_c["trades"]


def test_synthetic_us_s1_addon_rules() -> None:
    dates = _gen_weekdays(225)
    flat = [(95.0, 96.0, 94.0, 95.0, 100.0)] * 205
    # b=205: 放量突破 hh40=100 (close=102, atr=2, sl=98)
    # 206: 开盘 102 成交父仓
    # 207: 回踩到 100.2 (区间 [99, 101]), 收 101.5 >= 100 -> RETEST_HOLD (hr=103)，即使放量也不得同根确认
    # 208: 放量阳线收 104 > hr=103 -> CONFIRM_GO
    # 209: 开盘 104 加仓 +0.5R
    # 210: 暴涨到 115
    # 211: 跌破追踪止损出场
    seq = flat + [
        (100.0, 102.5, 99.5, 102.0, 200.0),  # 205 BREAK
        (102.0, 104.0, 101.5, 103.5, 100.0),  # 206 ENTRY parent
        (103.0, 103.0, 100.2, 101.5, 250.0),  # 207 RETEST_HOLD (no same-bar confirm)
        (101.5, 104.5, 101.0, 104.0, 200.0),  # 208 CONFIRM_GO
        (104.0, 106.0, 103.5, 105.5, 100.0),  # 209 ADD_ENTRY
        (105.5, 115.0, 105.0, 114.0, 100.0),  # 210 move peak
        (100.0, 101.0, 90.0, 92.0, 100.0),    # 211 exit
    ] + [(92.0, 93.0, 91.0, 92.0, 100.0)] * (len(dates) - 212)

    sym = _make_us_sym("TESTUSDT", dates, seq, atr_val=2.0, hh40_val=100.0, volsma_val=100.0)
    qqq = _make_us_sym("QQQUSDT", dates, [(100.0, 101.0, 99.0, 100.0, 100.0)] * len(dates), cat="macro")
    reg = {d: 2 for d in dates}
    sh_map = {d: 0.0 for d in dates}  # 关闭 QQQ 聚焦测试加仓
    spy63 = {d: 0.0 for d in dates}
    cfg = CleanUsCfg(code="SYN_S1", dd_throttle=False, breaker_dd=0.0, fee_side=0.0, slip_side=0.0)

    res = run_us_brg([sym], qqq, reg, sh_map, spy63, cfg, dates[0], dates[-1], BrgCfg(enable_s1=True, k_bars=10, alpha_atr=0.50), record_details=True)
    assert res["funnel"]["S1"]["armed"] == 1
    assert res["funnel"]["S1"]["retest_hold"] == 1
    assert res["funnel"]["S1"]["confirm_go"] == 1
    assert res["funnel"]["S1"]["entry"] == 1
    assert len(res["_addon_log"]) == 1
    # 确保未出现加仓后再次重复加仓
    assert res["_trade_log"][0]["has_s1_addon"] is True

    # 验证跌破 B - αA (99.0) 立即销毁加仓观察（不影响父仓）
    seq_inv = list(seq)
    seq_inv[207] = (103.0, 103.0, 98.5, 101.5, 250.0)
    sym_inv = _make_us_sym("TESTUSDT", dates, seq_inv, atr_val=2.0, hh40_val=100.0, volsma_val=100.0)
    res_inv = run_us_brg([sym_inv], qqq, reg, sh_map, spy63, cfg, dates[0], dates[-1], BrgCfg(enable_s1=True, k_bars=10, alpha_atr=0.50), record_details=True)
    assert res_inv["funnel"]["S1"]["invalid"] == 1
    assert res_inv["funnel"]["S1"]["entry"] == 0
    assert len(res_inv["_trade_log"]) == 1


def test_synthetic_us_s2a_vs_s2b_post_sl_rules() -> None:
    dates = _gen_weekdays(225)
    flat = [(95.0, 96.0, 94.0, 95.0, 100.0)] * 205
    # 205: BREAK B=100, close=102, sl=98
    # 206: ENTRY parent @ 102
    # 207: 暴跌扫损低至 96 (< B - αA = 99), 亏损出场 -> 挂接 S2A & S2B
    # 208: 放量回收收 101 (> 100, > local_high=99.5) -> S2A 立即 CONFIRM_GO；S2B 进入 RETEST_HOLD (low=99.2, hr=101.5)
    # 209: S2A 开盘 101 成交；S2B 放量阳线收 103 > hr=101.5 -> CONFIRM_GO
    # 210: S2B 开盘 103 成交
    # 211: 均继续上涨后于 212 止损结束
    seq = flat + [
        (100.0, 102.5, 99.5, 102.0, 200.0),  # 205 BREAK
        (102.0, 103.0, 101.5, 102.0, 100.0),  # 206 ENTRY
        (101.0, 99.5, 96.0, 97.0, 100.0),     # 207 SL exit (< B-αA)
        (97.5, 101.5, 99.2, 101.0, 200.0),    # 208 reclaim + retest_hold
        (101.0, 103.5, 100.8, 103.0, 200.0),  # 209 S2A entry; S2B confirm_go
        (103.0, 106.0, 102.5, 105.0, 100.0),  # 210 S2B entry
        (105.0, 106.0, 90.0, 92.0, 100.0),    # 211 exit
    ] + [(92.0, 93.0, 91.0, 92.0, 100.0)] * (len(dates) - 212)

    sym = _make_us_sym("TESTUSDT", dates, seq, atr_val=2.0, hh40_val=100.0, volsma_val=100.0)
    # 206 以后将 hh40 抬高至 110，避免合成序列中同一价格二次触发新的原生突破干扰孤立测试
    for idx in range(206, len(dates)):
        sym.hh40[idx] = 110.0
    qqq = _make_us_sym("QQQUSDT", dates, [(100.0, 101.0, 99.0, 100.0, 100.0)] * len(dates), cat="macro")
    reg = {d: 2 for d in dates}
    sh_map = {d: 0.0 for d in dates}
    spy63 = {d: 0.0 for d in dates}
    cfg = CleanUsCfg(code="SYN_S2", dd_throttle=False, breaker_dd=0.0, fee_side=0.0, slip_side=0.0)

    r2a = run_us_brg([sym], qqq, reg, sh_map, spy63, cfg, dates[0], dates[-1], BrgCfg(enable_s2a=True, k_bars=10, alpha_atr=0.50), record_details=True)
    assert r2a["funnel"]["S2A"]["armed"] == 1
    assert r2a["funnel"]["S2A"]["entry"] == 1
    # S2A 禁止递归二次挂接
    assert sum(1 for t in r2a["_trade_log"] if t["source"] == "S2A") == 1

    r2b = run_us_brg([sym], qqq, reg, sh_map, spy63, cfg, dates[0], dates[-1], BrgCfg(enable_s2b=True, k_bars=10, alpha_atr=0.50), record_details=True)
    assert r2b["funnel"]["S2B"]["armed"] == 1
    assert r2b["funnel"]["S2B"]["reclaimed"] == 1
    assert r2b["funnel"]["S2B"]["retest_hold"] == 1
    assert r2b["funnel"]["S2B"]["entry"] == 1
    s2a_ent = next(t["entry_ds"] for t in r2a["_trade_log"] if t["source"] == "S2A")
    s2b_ent = next(t["entry_ds"] for t in r2b["_trade_log"] if t["source"] == "S2B")
    assert s2b_ent > s2a_ent


def test_synthetic_us_miss_and_priority() -> None:
    dates = _gen_weekdays(225)
    flat = [(95.0, 96.0, 94.0, 95.0, 100.0)] * 205
    # 205: 跳空突破 -> 206 开盘 115 (>5*ATR=10) 触发 MISS_GAP_5ATR
    seq = flat + [
        (100.0, 102.5, 99.5, 102.0, 200.0),  # 205 BREAK
        (115.0, 116.0, 100.5, 102.0, 100.0),  # 206 GAP > 5*ATR -> MISS_GAP_5ATR; also RETEST_HOLD (low=100.5, hr=116)
        (102.0, 105.0, 101.5, 104.0, 100.0),  # 207 wait cooling
        (104.0, 117.0, 103.5, 116.5, 200.0),  # 208 CONFIRM_GO (close > hr=116, cool ok)
        (116.0, 118.0, 115.5, 117.0, 100.0),  # 209 MISS entry @ 116
    ] + [(117.0, 118.0, 90.0, 92.0, 100.0)] * (len(dates) - 210)

    sym = _make_us_sym("MISSUSDT", dates, seq, atr_val=2.0, hh40_val=100.0, volsma_val=100.0)
    for idx in range(206, len(dates)):
        sym.hh40[idx] = 120.0
    qqq = _make_us_sym("QQQUSDT", dates, [(100.0, 101.0, 99.0, 100.0, 100.0)] * len(dates), cat="macro")
    reg = {d: 2 for d in dates}
    sh_map = {d: 0.0 for d in dates}
    spy63 = {d: 0.0 for d in dates}
    cfg = CleanUsCfg(code="SYN_MISS", dd_throttle=False, breaker_dd=0.0, fee_side=0.0, slip_side=0.0)

    res = run_us_brg([sym], qqq, reg, sh_map, spy63, cfg, dates[0], dates[-1], BrgCfg(enable_miss=True, k_bars=10, alpha_atr=0.50), record_details=True)
    assert res["funnel"]["MISS_GAP_5ATR"]["armed"] == 1
    assert res["funnel"]["MISS_GAP_5ATR"]["retest_hold"] == 1
    assert res["funnel"]["MISS_GAP_5ATR"]["entry"] == 1


def test_synthetic_crypto_bidirectional_and_v6_isolation() -> None:
    # 周一 2024-01-01 开始做空镜像 S2A/S2B 测试
    specs = [
        (105.0, 106.0, 104.0, 105.0, 100.0),  # 0
        (100.0, 100.5, 97.5, 98.0, 200.0),    # 1 BREAK short LL=100, sl=102 (last_sig=1)
        (98.0, 99.0, 97.0, 98.0, 100.0),      # 2 ENTRY short @ 98
        (99.0, 104.0, 100.5, 103.0, 100.0),   # 3 SL exit (>=102) -> arm S2A & S2B
        (102.5, 103.0, 101.0, 102.0, 100.0),  # 4 cool bar (bi-last_sig=3<4)
        (102.0, 100.8, 98.5, 99.0, 200.0),    # 5 reclaim short (<=100, bi-last_sig=4>=4) -> S2A confirm_go; S2B retest_hold
        (99.0, 99.2, 96.5, 97.0, 200.0),      # 6 S2A entry; S2B confirm_go
        (97.0, 98.0, 95.0, 96.0, 100.0),      # 7 S2B entry
        (96.0, 110.0, 95.5, 108.0, 100.0),    # 8 exit
        (108.0, 109.0, 107.0, 108.0, 100.0),  # 9
    ]
    bars = _make_cr_4h_bars(specs, start_dt="2024-01-01")
    cd = _make_synthetic_coin("BTCUSDT", bars, atr_val=2.0, bull=False, hh=120.0, ll=100.0)
    for idx in range(2, len(bars)):
        cd.ll[idx] = 80.0
    cc = CleanCryptoCfg(code="SYN_CR", dd_throttle=False, breaker_dd=0.0, fee_side=0.0, sl_slip=0.0)
    r2a = run_crypto_brg({40: {"BTCUSDT": cd}}, {}, {}, bars[0].open_ms, bars[-1].close_ms + 1000, cc, BrgCfg(enable_s2a=True), record_details=True)
    r2b = run_crypto_brg({40: {"BTCUSDT": cd}}, {}, {}, bars[0].open_ms, bars[-1].close_ms + 1000, cc, BrgCfg(enable_s2b=True), record_details=True)
    assert r2a["funnel"]["S2A"]["armed"] == 1 and r2a["funnel"]["S2A"]["entry"] == 1
    assert r2b["funnel"]["S2B"]["armed"] == 1 and r2b["funnel"]["S2B"]["entry"] == 1
    assert all(t["eng"] == "DC" and t["dir"] == -1 for t in r2a["_trade_log"])


def test_physical_truncation_zero_lookahead() -> None:
    all_us = load_all_clean_us_data()
    qqq, spy, vix = all_us["QQQUSDT"], all_us["SPYUSDT"], all_us["VIX"]
    reg, sh_map = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)
    pools = make_us_pools(all_us)
    uc_pit = CleanUsCfg(code="PIT", tilt_mode="RS_MILD", sector_scales=(1.0, 0.80, 0.60), pit_mode="PIT_TOP30_DV_ANNUAL", fee_side=0.0005, slip_side=0.0005)

    for cut in ("2012-12-31", "2022-06-30"):
        all_cut = load_all_clean_us_data(max_date_inclusive=cut)
        r_cut, sh_cut = build_clean_us_macro(all_cut["QQQUSDT"], all_cut["VIX"], vix_thr=28.0)
        spy_cut = build_clean_spy_r63(all_cut["SPYUSDT"])
        p_cut = make_us_pools(all_cut)["PIT_TOP30_27Y"]
        for bc in (
            BrgCfg(enable_s1=True, enable_s2a=True, enable_miss=True, a1_cap_mult=1.50),
            BrgCfg(enable_s1=True, enable_s2b=True, enable_miss=True, a1_cap_mult=1.50),
        ):
            full = run_us_brg(pools["PIT_TOP30_27Y"], qqq, reg, sh_map, spy63, uc_pit, "2000-01-01", US_END, bc)
            trunc = run_us_brg(p_cut, all_cut["QQQUSDT"], r_cut, sh_cut, spy_cut, uc_pit, "2000-01-01", cut, bc)
            fm = dict(zip(full["_dates"], full["_eq"]))
            assert max(abs(fm[d] - v) for d, v in zip(trunc["_dates"], trunc["_eq"])) == 0.0

    cb = load_crypto_bundle()
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    cc = CleanCryptoCfg(code="CR", risk_pct=0.0143, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, short_risk_mult=0.85, sl_slip=0.0020, fee_side=0.0005, dc_be_r=0.0)
    for cut in ("2023-06-30", "2024-12-31"):
        cb_cut = load_crypto_bundle(max_date_inclusive=cut)
        cut_end_ms = int(datetime.strptime(cut, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) + 86400000
        for bc in (
            BrgCfg(enable_s1=True, enable_s2a=True, enable_miss=True),
            BrgCfg(enable_s1=True, enable_s2b=True, enable_miss=True),
        ):
            full_c = run_crypto_brg(cb["coins_main"], cb["btc_atrp_main"], cb["funding_main"], ms_2021, ms_2027, cc, bc)
            trunc_c = run_crypto_brg(cb_cut["coins_main"], cb_cut["btc_atrp_main"], cb_cut["funding_main"], ms_2021, cut_end_ms, cc, bc)
            fm = dict(zip(full_c["_dates"], full_c["_eq"]))
            assert max(abs(fm[d] - v) for d, v in zip(trunc_c["_dates"], trunc_c["_eq"])) == 0.0
