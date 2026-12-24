"""甲二：加密成交量按交易时段标准化离线单元测试。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BACKTEST_DIR = ROOT / "backtest"
if str(BACKTEST_DIR) not in sys.path:
    sys.path.insert(0, str(BACKTEST_DIR))

import run_dir_b_us_alpha_expansion as b  # noqa: E402
import run_exp_jia2_crypto_tod_volume as j2  # noqa: E402

cr, ref, legacy = j2.cr, j2.ref, j2.legacy


@pytest.fixture(scope="module")
def bundle():
    return ref.load_crypto_bundle()


@pytest.fixture(scope="module")
def feats_main(bundle):
    return j2.build_vol_features(bundle["coins_main"][40])


@pytest.fixture(scope="module")
def feats_oos(bundle):
    return j2.build_vol_features(bundle["coins_oos"][40])


def _truncate_main_bundle(bundle, cutoff_date: str):
    """物理删去 cutoff_date 当日 23:59:59 UTC 之后的全部 4H K 线与资金费，完全重建特征。"""
    cutoff_end_ms = legacy.ms(cutoff_date) + 24 * 3600 * 1000
    raw_coins = bundle["coins_main"][40]
    trunc_bars = {
        sym: [bar for bar in cd.b4h if bar.open_ms < cutoff_end_ms]
        for sym, cd in raw_coins.items()
    }
    btc_bars = trunc_bars["BTCUSDT"]
    btc_1d = cr.agg_utc_1d(btc_bars)
    coins_40 = {
        sym: cr.CleanCoinData(sym, bars, btc_1d, dc_len=40)
        for sym, bars in trunc_bars.items()
        if bars
    }
    btc_atrp = cr.build_clean_btc_atrp_map(btc_bars)
    trunc_funding = {}
    for sym, (ts_list, r_list) in bundle["funding_main"].items():
        pts = [(t, r) for t, r in zip(ts_list, r_list) if t < cutoff_end_ms]
        trunc_funding[sym] = ([t for t, _ in pts], [r for _, r in pts])
    return {
        "coins_main": {40: coins_40},
        "btc_atrp_main": btc_atrp,
        "funding_main": trunc_funding,
    }


@pytest.mark.parametrize("oos", (False, True))
def test_base_crypto_exact_zero_error(bundle, feats_main, feats_oos, oos):
    key = "oos" if oos else "main"
    coins = bundle["coins_" + key][40]
    rates = {} if oos else bundle["funding_main"]
    lo, hi = (legacy.ms(s) for s in (("2018-01-01", "2021-01-01") if oos else ("2021-01-01", "2027-01-01")))
    oracle = cr.run_clean_crypto(bundle["coins_" + key], bundle["btc_atrp_" + key], rates, lo, hi, legacy.crypto_cfg(oos))
    oracle["_times"] = sorted({bar.open_ms for cd in coins.values() for bar in cd.b4h if lo <= bar.open_ms < hi})
    actual = j2.crypto_run_jia2(bundle, feats_oos if oos else feats_main, j2.Jia2Spec("BASE"), oos=oos)
    errs = b.exact_curve(oracle, actual, idle="_free_frac", intraday=True)
    assert all(v == 0.0 for v in errs.values())


def test_tod_hourly_pass_rates_match_frozen_snapshot(bundle, feats_main):
    base_main = j2.crypto_run_jia2(bundle, feats_main, j2.Jia2Spec("BASE"), oos=False)
    diag = j2.compute_tod_diagnostics(bundle, feats_main, base_main)
    expected = json.loads((ROOT / "docs/explorations/20261223_us_crypto/expected.json").read_text(encoding="utf-8"))
    exp_hourly = expected["crypto"]["main"]["hourly_pct"]
    for hr_int in (0, 4, 8, 12, 16, 20):
        got = diag["hourly_pass_rates"][f"{hr_int:02d}"]
        exp_orig, exp_tod = exp_hourly[str(hr_int)]
        assert got["orig_pct"] == exp_orig
        assert got["iso3_tod_wkday_pct"] == exp_tod


@pytest.mark.parametrize("cutoff", ("2023-06-30", "2024-12-31"))
@pytest.mark.parametrize(
    "mode",
    ("TIER", "EQ", "ISO1", "ISO2", "ISO3_WKDAY", "ISO4_P75", "ISO4_DUAL"),
)
def test_physical_truncation_zero_lookahead(bundle, feats_main, cutoff, mode):
    trunc_bundle = _truncate_main_bundle(bundle, cutoff)
    trunc_feats = j2.build_vol_features(trunc_bundle["coins_main"][40])
    spec = j2.Jia2Spec(mode=mode, window=20, thr=1.2)
    next_day = "2023-07-01" if cutoff == "2023-06-30" else "2025-01-01"

    full_r = j2.crypto_run_jia2(bundle, feats_main, spec, oos=False)
    trunc_r = j2.crypto_run_jia2(trunc_bundle, trunc_feats, spec, oos=False, end=next_day)

    nd = len(trunc_r["_dates"])
    nt = len(trunc_r["_times"])
    assert nd > 0 and nt > 0
    assert full_r["_dates"][:nd] == trunc_r["_dates"]
    assert full_r["_eq"][:nd] == trunc_r["_eq"]
    assert full_r["_times"][:nt] == trunc_r["_times"]
    assert full_r["_4h_eq"][:nt] == trunc_r["_4h_eq"]


def test_track_a_preserves_raw_signals_and_eq_risk_alignment(bundle, feats_main):
    base_r = j2.crypto_run_jia2(bundle, feats_main, j2.Jia2Spec("BASE"), oos=False)
    tier_r = j2.crypto_run_jia2(bundle, feats_main, j2.Jia2Spec("TIER", 20, 1.2), oos=False)
    eq_r = j2.crypto_run_jia2(bundle, feats_main, j2.Jia2Spec("EQ", 20, 1.2), oos=False)

    assert tier_r["_raw_signal_keys"] == base_r["_raw_signal_keys"]
    assert eq_r["_raw_signal_keys"] == base_r["_raw_signal_keys"]
    assert tier_r["trades"] == base_r["trades"]
    assert eq_r["trades"] == base_r["trades"]

    avg_mult = eq_r["diagnostics"]["avg_dc_tod_mult"]
    assert 0.96 <= avg_mult <= 1.04
    base_risk = base_r["diagnostics"]["avg_risk_pct"]
    eq_risk = eq_r["diagnostics"]["avg_risk_pct"]
    assert abs(eq_risk - base_risk) / max(base_risk, 1e-9) <= 0.10


def test_four_class_decomposition_identities_from_snapshot():
    saved = json.loads(j2.RESULT_PATH.read_text(encoding="utf-8"))
    check_entries = [saved["families"]["B_ISO3_TOD_WKDAY"], *saved["track_b_controls"].values()]
    for entry in check_entries:
        for dkey in ("decomp_core6", "decomp_oos6"):
            dc = entry[dkey]
            assert dc is not None
            assert dc["retained"]["n"] + dc["lost"]["n"] == dc["base_trades"]
            assert dc["lost_by_filter"]["n"] + dc["lost_by_slot_or_cd"]["n"] == dc["lost"]["n"]
            assert (
                dc["retained"]["n"]
                + dc["added_new_signal"]["n"]
                + dc["slot_substituted"]["n"]
                == dc["cand_trades"]
            )


def test_cli_verify_and_registry():
    proc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(BACKTEST_DIR / "run_exp_jia2_crypto_tod_volume.py"), "--verify"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "甲二 --verify 校验通过" in proc.stdout
    saved = json.loads(j2.RESULT_PATH.read_text(encoding="utf-8"))
    assert saved["experiment_registry"]["total_trials"] == 33
