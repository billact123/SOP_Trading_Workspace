"""A2（失败突破早退）与 A3（竞争相关性排序）零未来函数认证单测。"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
CR_DIR = HERE / "audit_2adb957_cleanroom"
for d in (str(HERE), str(CR_DIR)):
    if d not in sys.path:
        sys.path.insert(0, d)

import run_a1_h1_cert as a1h1  # noqa: E402
import run_a2_a3_cert as cert  # noqa: E402
from cleanroom_core import (  # noqa: E402
    CleanCryptoCfg,
    CleanUsCfg,
    build_clean_spy_r63,
    build_clean_us_macro,
    build_clean_us_sym,
    load_all_clean_us_data,
    run_clean_crypto,
    run_clean_us,
)


def _synth_us_sym(symbol: str, closes: list[float]) -> object:
    bars = []
    for i, c in enumerate(closes):
        y = 2020 + (i // 252)
        m = ((i % 252) // 21) + 1
        d = (i % 21) + 1
        bars.append({
            "date": f"{y:04d}-{m:02d}-{d:02d}", "year": y, "month": m,
            "open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "volume": 1_000_000.0,
        })
    return build_clean_us_sym(symbol, symbol.replace("USDT", ""), "tech_us", set(), bars)


def test_baseline_and_a1_zero_error_parity():
    """验证 A2/A3 关闭时与 cleanroom_core 及 A1_US_150 逐日误差严格 == 0.0。"""
    all_us = load_all_clean_us_data()
    qqq = all_us["QQQUSDT"]
    spy = all_us["SPYUSDT"]
    vix = all_us["VIX"]
    reg, sh_map = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)
    pool = cert.make_us_pools(all_us)["Q4_NEW34"]
    uc = CleanUsCfg(code="P", tilt_mode="RS_MILD", sector_scales=(1.0, 0.80, 0.60), dd_throttle=True)

    ref = run_clean_us(pool, qqq, reg, sh_map, spy63, uc, "2017-01-01", "2026-12-31")
    got = cert.run_us_a2_a3(pool, qqq, reg, sh_map, spy63, uc, "2017-01-01", "2026-12-31")
    assert max(abs(a - b) for a, b in zip(ref["_eq"], got["_eq"])) == 0.0
    assert ref["trades"] == got["trades"]

    a1_ref = a1h1.run_us_a1_h1(pool, qqq, reg, sh_map, spy63, uc, "2017-01-01", "2026-12-31", a1_cap_mult=1.50)
    a1_got = cert.run_us_a2_a3(pool, qqq, reg, sh_map, spy63, uc, "2017-01-01", "2026-12-31", a1_cap_mult=1.50)
    assert max(abs(a - b) for a, b in zip(a1_ref["_eq"], a1_got["_eq"])) == 0.0
    assert a1_ref["trades"] == a1_got["trades"]

    cr_bundle = cert.load_crypto_bundle()
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    cc = CleanCryptoCfg(code="PC", risk_pct=0.0143, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, short_risk_mult=0.85, dd_throttle=True, dc_be_r=0.0)
    cref = run_clean_crypto(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, cc)
    cgot = cert.run_crypto_a2(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, cc)
    assert max(abs(a - b) for a, b in zip(cref["_eq"], cgot["_eq"])) == 0.0
    assert cref["trades"] == cgot["trades"]


def test_a3_causal_corr_and_rs_percentile():
    """验证 A3 相关性严格只用 prior_dates 且 rs_percentiles 正确处理平局。"""
    closes_a = [100.0 + i * 0.5 + ((i * 7) % 5) * 0.3 for i in range(100)]
    closes_b = [50.0 + i * 0.25 + ((i * 7) % 5) * 0.15 for i in range(100)]  # 几乎完全正相关
    closes_b_fut = list(closes_b)
    for j in range(70, 100):
        closes_b_fut[j] = closes_b[j] * (0.5 if j % 2 == 0 else 1.8)
    us_a = _synth_us_sym("AAAUSDT", closes_a)
    us_b1 = _synth_us_sym("BBBUSDT", closes_b)
    us_b2 = _synth_us_sym("BBBUSDT", closes_b_fut)
    rm1 = cert.build_ret_maps({"AAAUSDT": us_a, "BBBUSDT": us_b1})
    rm2 = cert.build_ret_maps({"AAAUSDT": us_a, "BBBUSDT": us_b2})
    prior = [b["date"] for b in us_a.bars[10:70]]
    r1 = cert.causal_pair_corr("AAAUSDT", "BBBUSDT", prior, rm1, {})
    r2 = cert.causal_pair_corr("AAAUSDT", "BBBUSDT", prior, rm2, {})
    assert r1 == r2
    assert r1 > 0.99

    pcts = cert.rs_percentiles([
        {"symbol": "A", "rs": 0.1},
        {"symbol": "B", "rs": 0.2},
        {"symbol": "C", "rs": 0.2},
        {"symbol": "D", "rs": 0.5},
    ])
    assert pcts["A"] == pytest.approx(0.0)
    assert pcts["B"] == pytest.approx(0.5)
    assert pcts["C"] == pytest.approx(0.5)
    assert pcts["D"] == pytest.approx(1.0)


def test_a2_a3_physical_truncation_zero_lookahead():
    """真实数据物理截断校验：美股 PIT (A1+A2+A3) @ 2022-06-30 与加密 (A2=3) @ 2023-06-30 误差严格 == 0.0。"""
    all_us = load_all_clean_us_data()
    reg, sh_map = build_clean_us_macro(all_us["QQQUSDT"], all_us["VIX"], vix_thr=28.0)
    spy63 = build_clean_spy_r63(all_us["SPYUSDT"])
    p_full = cert.make_us_pools(all_us)["PIT_TOP30_27Y"]
    uc = CleanUsCfg(code="T", tilt_mode="RS_MILD", sector_scales=(1.0, 0.80, 0.60), pit_mode="PIT_TOP30_DV_ANNUAL", dd_throttle=True)
    rf = cert.run_us_a2_a3(
        p_full, all_us["QQQUSDT"], reg, sh_map, spy63, uc, "2000-01-01", "2026-12-31",
        a1_cap_mult=1.50, a2_window=3, a3_corr_lam=0.25, ret_maps=cert.build_ret_maps(all_us), corr_cache={},
    )
    cut = "2022-06-30"
    ac = load_all_clean_us_data(max_date_inclusive=cut)
    rc, shc = build_clean_us_macro(ac["QQQUSDT"], ac["VIX"], vix_thr=28.0)
    sc = build_clean_spy_r63(ac["SPYUSDT"])
    pc = cert.make_us_pools(ac)["PIT_TOP30_27Y"]
    r_cut = cert.run_us_a2_a3(
        pc, ac["QQQUSDT"], rc, shc, sc, uc, "2000-01-01", cut,
        a1_cap_mult=1.50, a2_window=3, a3_corr_lam=0.25, ret_maps=cert.build_ret_maps(ac), corr_cache={},
    )
    fm = dict(zip(rf["_dates"], rf["_eq"]))
    assert max(abs(fm[d] - v) for d, v in zip(r_cut["_dates"], r_cut["_eq"])) == 0.0

    b_full = cert.load_crypto_bundle()
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    cc = CleanCryptoCfg(code="CT", risk_pct=0.0143, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, short_risk_mult=0.85, dd_throttle=True, dc_be_r=0.0)
    cf = cert.run_crypto_a2(b_full["coins_main"], b_full["btc_atrp_main"], b_full["funding_main"], ms_2021, ms_2027, cc, a2_window=3)
    ccut = "2023-06-30"
    b_cut = cert.load_crypto_bundle(max_date_inclusive=ccut)
    end_ms = int(datetime.strptime(ccut, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) + 86400000
    c_cut = cert.run_crypto_a2(b_cut["coins_main"], b_cut["btc_atrp_main"], b_cut["funding_main"], ms_2021, end_ms, cc, a2_window=3)
    cfm = dict(zip(cf["_dates"], cf["_eq"]))
    assert max(abs(cfm[d] - v) for d, v in zip(c_cut["_dates"], c_cut["_eq"])) == 0.0
