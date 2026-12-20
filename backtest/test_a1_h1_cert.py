"""A1（波动率封顶吊灯）与 H1（波动率压缩突破）零未来函数认证单测。"""
from __future__ import annotations

import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
CR_DIR = HERE / "audit_2adb957_cleanroom"
for d in (str(HERE), str(CR_DIR)):
    if d not in sys.path:
        sys.path.insert(0, d)

import run_a1_h1_cert as cert  # noqa: E402
from cleanroom_core import (  # noqa: E402
    CleanUsCfg,
    build_clean_spy_r63,
    build_clean_us_macro,
    build_clean_us_sym,
    load_all_clean_us_data,
    run_clean_crypto,
    run_clean_us,
)


def _synth_us_sym(symbol: str, closes: list[float], cat: str = "tech_us") -> object:
    bars = []
    for i, c in enumerate(closes):
        y = 2020 + (i // 252)
        m = ((i % 252) // 21) + 1
        d = (i % 21) + 1
        ds = f"{y:04d}-{m:02d}-{d:02d}"
        bars.append({
            "date": ds, "year": y, "month": m,
            "open": c, "high": c * 1.02, "low": c * 0.98, "close": c, "volume": 1_000_000.0,
        })
    return build_clean_us_sym(symbol, symbol.replace("USDT", ""), cat, set(), bars)


def test_us_and_crypto_baseline_zero_error_parity():
    """验证 a1_cap_mult=None 且 h1_*=None 时与 cleanroom_core 逐日误差严格 == 0.0。"""
    all_us = load_all_clean_us_data()
    qqq = all_us["QQQUSDT"]
    spy = all_us["SPYUSDT"]
    vix = all_us["VIX"]
    reg, sh_map = build_clean_us_macro(qqq, vix, vix_thr=28.0)
    spy63 = build_clean_spy_r63(spy)
    pool = cert.make_us_pools(all_us)["Q4_NEW34"]
    uc = CleanUsCfg(code="P", tilt_mode="RS_MILD", sector_scales=(1.0, 0.80, 0.60), dd_throttle=True)
    ref = run_clean_us(pool, qqq, reg, sh_map, spy63, uc, "2017-01-01", "2026-12-31")
    got = cert.run_us_a1_h1(pool, qqq, reg, sh_map, spy63, uc, "2017-01-01", "2026-12-31")
    assert len(ref["_eq"]) == len(got["_eq"])
    assert max(abs(a - b) for a, b in zip(ref["_eq"], got["_eq"])) == 0.0
    assert ref["trades"] == got["trades"]
    assert ref["trips"] == got["trips"]

    cr_bundle = cert.load_crypto_bundle()
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    cc = cert.CleanCryptoCfg(code="PC", risk_pct=0.0143, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, short_risk_mult=0.85, dd_throttle=True, dc_be_r=0.0)
    cref = run_clean_crypto(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, cc)
    cgot = cert.run_crypto_a1(cr_bundle["coins_main"], cr_bundle["btc_atrp_main"], cr_bundle["funding_main"], ms_2021, ms_2027, cc)
    assert max(abs(a - b) for a, b in zip(cref["_eq"], cgot["_eq"])) == 0.0
    assert cref["trades"] == cgot["trades"]
    assert cref["trips"] == cgot["trips"]


def test_h1_precompute_strictly_causal():
    """改动未来第 t 根及之后的价格，绝不得影响 <= t-1 的 comp_rank 与 <= t 的 hh_map[20]。"""
    closes_a = [100.0 + i * 0.1 + (i % 5) * 0.2 for i in range(400)]
    closes_b = list(closes_a)
    # 篡改第 350 根及以后的价格
    for j in range(350, 400):
        closes_b[j] = closes_a[j] * 2.5
    us_a = _synth_us_sym("TESTUSDT", closes_a)
    us_b = _synth_us_sym("TESTUSDT", closes_b)
    fa = cert.precompute_h1_features(us_a, dc_shorts=(15, 20, 25))
    fb = cert.precompute_h1_features(us_b, dc_shorts=(15, 20, 25))
    for i in range(351):
        ra, rb = fa["comp_rank"][i], fb["comp_rank"][i]
        if math.isnan(ra):
            assert math.isnan(rb)
        else:
            assert ra == rb
        ha, hb = fa["hh_map"][20][i], fb["hh_map"][20][i]
        if math.isnan(ha):
            assert math.isnan(hb)
        else:
            assert ha == hb


def test_top5_paired_winner_check():
    """验证红线 #5 前 5% 大赢家配对检验逻辑。"""
    base = [{"sym": f"S{i}", "entry_ds": f"2020-01-{i+1:02d}", "pnl_pct_eq": float(i + 1)} for i in range(20)]
    # top_n = ceil(20 * 0.05) = 1 -> S19 (20.0)
    cand_ok = [dict(t) for t in base]
    cand_ok[-1]["pnl_pct_eq"] = 18.5  # -7.5% >= -10%
    r_ok = cert.paired_top5_winner_check(base, cand_ok)
    assert r_ok["top_n"] == 1 and r_ok["matched"] == 1 and r_ok["pass_redline5"] is True

    cand_bad = [dict(t) for t in base]
    cand_bad[-1]["pnl_pct_eq"] = 17.0  # -15.0% < -10%
    r_bad = cert.paired_top5_winner_check(base, cand_bad)
    assert r_bad["pass_redline5"] is False
    assert r_bad["chg_pct"] == pytest.approx(-15.0)


def test_a1_and_h1_physical_truncation_zero_lookahead():
    """真实数据物理截断测试：美股 PIT（2022-06-30）与加密主段（2023-06-30）截断误差严格 == 0.0。"""
    all_us = load_all_clean_us_data()
    reg, sh_map = build_clean_us_macro(all_us["QQQUSDT"], all_us["VIX"], vix_thr=28.0)
    spy63 = build_clean_spy_r63(all_us["SPYUSDT"])
    p_full = cert.make_us_pools(all_us)["PIT_TOP30_27Y"]
    ex_full = cert.build_h1_extras(all_us, dc_shorts=(15, 20, 25))
    uc = CleanUsCfg(code="T", tilt_mode="RS_MILD", sector_scales=(1.0, 0.80, 0.60), pit_mode="PIT_TOP30_DV_ANNUAL", dd_throttle=True)
    r_full = cert.run_us_a1_h1(
        p_full, all_us["QQQUSDT"], reg, sh_map, spy63, uc, "2000-01-01", "2026-12-31",
        a1_cap_mult=1.50, h1_dc_short=20, h1_pct_q=0.20, h1_extras=ex_full,
    )
    cut = "2022-06-30"
    all_cut = load_all_clean_us_data(max_date_inclusive=cut)
    reg_c, sh_c = build_clean_us_macro(all_cut["QQQUSDT"], all_cut["VIX"], vix_thr=28.0)
    spy_c = build_clean_spy_r63(all_cut["SPYUSDT"])
    p_c = cert.make_us_pools(all_cut)["PIT_TOP30_27Y"]
    ex_c = cert.build_h1_extras(all_cut, dc_shorts=(15, 20, 25))
    r_cut = cert.run_us_a1_h1(
        p_c, all_cut["QQQUSDT"], reg_c, sh_c, spy_c, uc, "2000-01-01", cut,
        a1_cap_mult=1.50, h1_dc_short=20, h1_pct_q=0.20, h1_extras=ex_c,
    )
    fm = dict(zip(r_full["_dates"], r_full["_eq"]))
    assert max(abs(fm[d] - v) for d, v in zip(r_cut["_dates"], r_cut["_eq"])) == 0.0

    # 加密截断
    b_full = cert.load_crypto_bundle()
    ms_2021 = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    ms_2027 = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    cc = cert.CleanCryptoCfg(code="CT", risk_pct=0.0143, btc_atr_high_thr=0.060, btc_vol_risk_mult=0.70, short_risk_mult=0.85, dd_throttle=True, dc_be_r=0.0)
    cf = cert.run_crypto_a1(b_full["coins_main"], b_full["btc_atrp_main"], b_full["funding_main"], ms_2021, ms_2027, cc, a1_cap_mult=1.50)
    ccut = "2023-06-30"
    b_cut = cert.load_crypto_bundle(max_date_inclusive=ccut)
    end_ms = int(datetime.strptime(ccut, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000) + 86400000
    cc_res = cert.run_crypto_a1(b_cut["coins_main"], b_cut["btc_atrp_main"], b_cut["funding_main"], ms_2021, end_ms, cc, a1_cap_mult=1.50)
    cfm = dict(zip(cf["_dates"], cf["_eq"]))
    assert max(abs(cfm[d] - v) for d, v in zip(cc_res["_dates"], cc_res["_eq"])) == 0.0
