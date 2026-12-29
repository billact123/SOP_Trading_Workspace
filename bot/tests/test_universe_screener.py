"""观察池只读筛选、量化体检、态势感知软加权与行业分散约束单元测试。"""

from __future__ import annotations

from pathlib import Path
from typing import List

import pytest

from bot.core.models import Bar, PositionRecord
from bot.storage.state_db import StateDB
from bot.tools.universe_screener import (
    build_us_swap_plan,
    compute_sector_breakdown,
    discover_binance_equity_universe,
    evaluate_us_symbol,
    fetch_yahoo_daily_cached,
    read_open_position_symbols,
    run_screening,
)


def _make_bars(closes: List[float], vol: float = 5_000_000.0, range_pct: float = 0.03) -> List[Bar]:
    out: List[Bar] = []
    base_ms = 1700000000000
    for idx, c in enumerate(closes):
        d = f"2026-{(idx // 28) + 1:02d}-{(idx % 28) + 1:02d}"
        half = c * range_pct * 0.5
        out.append(Bar(base_ms + idx * 86400000, base_ms + idx * 86400000, d, 2026, c, c + half, max(0.01, c - half), c, vol))
    return out


def test_screening_window_uses_session_and_excludes_future():
    from dataclasses import replace
    from bot.tools.universe_screener import us_screening_window
    first = _make_bars([100])[0]
    rows = [replace(first, date_str=d) for d in
            ("2022-02-28", "2022-03-01", "2024-02-29", "2024-03-01")]
    assert us_screening_window(rows, 3) == rows[1:3]
    assert us_screening_window(rows) == rows[2:]
    assert us_screening_window([]) == []


def test_hard_quant_elimination_cannot_be_overridden_by_awareness():
    """低波僵尸股 (126日 ATR% < 2.0%) 即使叠加满分正面态势感知仍必须触发 🔴 建议淘汰。"""
    spy = _make_bars([100.0 + i * 0.1 for i in range(240)], range_pct=0.01)
    # 振幅仅 0.8% -> ATR% 远低于 2.0%
    zombie = _make_bars([100.0 + i * 0.12 for i in range(240)], range_pct=0.008)
    aw_cfg = {
        "themes": [{"name": "强顺风", "stance": "顺风", "score_delta": 6.0, "tickers": ["ZOMB"], "note": "题材很热"}],
        "stock_notes": {"ZOMB": {"earnings_trend": "超预期加速", "score_delta": 6.0, "note": "业绩好"}},
    }
    row = evaluate_us_symbol(
        symbol="ZOMBUSDT", yahoo="ZOMB", cn_name="僵尸股", category="tech_us", sector="大型科技与云计算",
        in_pool=True, is_held=False, bars=zombie, spy_bars=spy, awareness_cfg=aw_cfg,
    )
    assert row is not None
    assert row.awareness_delta == 10.0  # 封顶 ±10
    assert row.verdict == "🔴 建议淘汰"


def test_out_of_pool_candidate_and_swap_respects_sector_cap():
    """池外强趋势高波股触发 🌟 建议纳入候选，且换股计划遵守单一行业 ≤35% 约束。"""
    spy = _make_bars([100.0 + i * 0.1 for i in range(240)], range_pct=0.012)
    weak = _make_bars([150.0 - i * 0.25 for i in range(240)], range_pct=0.03)
    strong_semi = _make_bars([100.0 + i * 0.35 for i in range(240)], vol=8_000_000.0, range_pct=0.04)
    strong_sw = _make_bars([100.0 + i * 0.32 for i in range(240)], vol=8_000_000.0, range_pct=0.04)
    aw_cfg = {"themes": [], "stock_notes": {}}

    # 构造 4 只正股：2 只在“半导体与AI算力”(50% > 35%) + 1 只金融(淘汰) + 1 只医药
    r_weak = evaluate_us_symbol("WEAKUSDT", "WEAK", "弱股", "nontech_us", "金融与投行", True, False, weak, spy, aw_cfg)
    r_s1 = evaluate_us_symbol("NVDAUSDT", "NVDA", "英伟达", "tech_us", "半导体与AI算力", True, False, strong_semi, spy, aw_cfg)
    r_s2 = evaluate_us_symbol("AVGOUSDT", "AVGO", "博通", "tech_us", "半导体与AI算力", True, False, strong_semi, spy, aw_cfg)
    r_med = evaluate_us_symbol("LLYUSDT", "LLY", "礼来", "nontech_us", "医药与医疗", True, False, strong_sw, spy, aw_cfg)
    assert r_weak and r_s1 and r_s2 and r_med
    assert r_weak.verdict == "🔴 建议淘汰"

    verified = dict(binance_online=True, binance_vol_24h_m=5.0, binance_spread_pct=0.25)
    c_semi = evaluate_us_symbol("ANETUSDT", "ANET", "Arista", "stock_cand", "半导体与AI算力", False, False, strong_semi, spy, aw_cfg, **verified)
    c_sw = evaluate_us_symbol("CRWDUSDT", "CRWD", "CrowdStrike", "stock_cand", "软件与网络安全", False, False, strong_sw, spy, aw_cfg, **verified)
    assert c_semi and c_sw
    assert c_semi.verdict == "🌟 建议纳入候选"
    assert c_sw.verdict == "🌟 建议纳入候选"

    sec_stats = compute_sector_breakdown([r_weak, r_s1, r_s2, r_med], max_sector_weight_pct=35.0)
    assert any(s["sector"] == "半导体与AI算力" and s["overweight"] is True for s in sec_stats)

    # 半导体已超限(50%)，用 金融(WEAK) 换股时应跳过半导体 ANET、改选软件 CRWD
    swaps = build_us_swap_plan([r_weak, r_s1, r_s2, r_med], [c_semi, c_sw], max_swaps=2, max_sector_weight_pct=35.0)
    assert len(swaps) == 1
    assert swaps[0]["out_yahoo"] == "WEAK"
    assert swaps[0]["in_yahoo"] == "CRWD"


def test_readonly_open_position_lock_and_real_offline_run(tmp_path: Path):
    """只读读取持仓锁正确标记持仓股，校验现网 34 池结构与行业映射，且离线体检无报错。"""
    import yaml
    from bot.tools.universe_screener import infer_sector

    u_raw = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "universe_34.yaml").read_text(encoding="utf-8"))
    syms = u_raw.get("symbols") or []
    assert len(syms) == 34
    assert len({s["symbol"] for s in syms}) == 34
    for tk, exp_sec in [
        ("CRWD", "软件与网络安全"),
        ("PDD", "消费与零售"),
        ("CCL", "消费与零售"),
        ("RKT", "金融与投行"),
        ("MRNA", "医药与医疗"),
        ("PANW", "软件与网络安全"),
        ("SHOP", "消费与零售"),
        ("ACN", "大型科技与云计算"),
        ("SPOT", "通信与媒体"),
        ("REGN", "医药与医疗"),
    ]:
        assert infer_sector(tk) == exp_sec

    db_p = tmp_path / "ro_lock.db"
    db = StateDB(str(db_p))
    db.open_new_position(
        PositionRecord(
            symbol="NVDAUSDT", cn_name="英伟达", engine="A", qty=10.0,
            entry_price=125.0, initial_sl=115.0, cur_sl=115.0, tp_price=None,
            peak_fav=125.0, sl_order_id="CLIENT", tp_order_id="", entry_date="2026-12-10",
        )
    )
    held = read_open_position_symbols(str(db_p))
    assert held == {"NVDAUSDT"}

    meta_p = Path(__file__).resolve().parents[2] / "backtest" / "data" / "us_27y_audit" / "meta_27y.json"
    if not meta_p.exists():
        # B27: Docker 精简镜像不含 backtest/ 历史库时显式 pytest.skip，绝不静默 return 伪装通过
        pytest.skip("离线 27 年历史库 meta_27y.json 不存在，跳过静态离线覆盖断言")

    res = run_screening(source="offline", scope="us_broad", us_db_path=str(db_p))
    # 原库未登记的四股和独立补充库五股均有真实日线。
    in_pool_yahoos = {r["yahoo"] for r in res["in_pool"]}
    all_yahoos = {s["yahoo"] for s in syms}
    assert all_yahoos == in_pool_yahoos
    assert len(res["in_pool"]) == 34
    assert res["coverage"]["missing"] == [] and res["coverage"]["ranked"] == 104
    assert all(r["sector"] != "其他" for r in res["out_pool"])
    assert res["coverage"]["equities"] == 28 and res["swaps"] == []
    assert res["sector_stats"][0]["weight_pct"] == 28.6
    assert not any(r["overweight"] for r in res["sector_stats"])
    assert "34/34" in res["markdown"] and "暂停正式替换建议" in res["markdown"]
    assert all(r["verdict"] == "⚪ 待核验" and r["last_date"] == "2026-12-02" for r in res["crypto"])
    assert len(res["out_pool"]) > 20
    assert len(res["crypto"]) == 6
    assert "SOP 观察池量化体检与态势感知报告" in res["markdown"]
    nvda_row = next(r for r in res["in_pool"] if r["symbol"] == "NVDAUSDT")
    assert nvda_row["is_held"] is True

    res_wl = run_screening(source="offline", scope="watchlist", us_db_path=str(db_p))
    assert len(res_wl["out_pool"]) < len(res["out_pool"])
    assert not res_wl["swaps"] and res_wl["coverage"]["ranked"] == 0


def test_binance_all_discovery_unlisted_broad_guard_and_disk_cache(tmp_path: Path):
    """验证币安全量发现、未上架强势股隔离（不进入换股）与 24H 磁盘缓存。"""
    class _FakeProbe:
        def _safe_get(self, path: str):
            return {
                "ok": True,
                "data": {
                    "symbols": [
                        {"symbol": "ANET", "tradability": "BUY_SELL", "companyName": "Arista"},
                        {"symbol": "BRK.B", "tradability": "BUY_SELL", "companyName": "Berkshire"},
                        {"symbol": "QQQ", "tradability": "BUY_SELL", "assetType": "ETF"},
                        {"symbol": "HALT", "tradability": "HALTED", "companyName": "HaltedCo"},
                    ]
                },
            }

    disc, online_map = discover_binance_equity_universe(probe=_FakeProbe())  # type: ignore[arg-type]
    assert online_map["ANET"] is True
    assert online_map["BRK-B"] is True
    assert online_map["HALT"] is False
    assert [d["yahoo"] for d in disc] == ["ANET", "BRK-B"]  # ETF 与停牌均被剔除

    # 币安未上架的强势股标记为 🔭 全盘强势（币安暂未上架），且绝不进入换股推荐
    spy = _make_bars([100.0 + i * 0.1 for i in range(240)], range_pct=0.012)
    weak = _make_bars([150.0 - i * 0.25 for i in range(240)], range_pct=0.03)
    strong = _make_bars([100.0 + i * 0.35 for i in range(240)], vol=8_000_000.0, range_pct=0.04)
    aw_cfg = {"themes": [], "stock_notes": {}}
    r_weak = evaluate_us_symbol("WEAKUSDT", "WEAK", "弱股", "nontech_us", "金融与投行", True, False, weak, spy, aw_cfg)
    r_unlisted = evaluate_us_symbol(
        "UNLISTUSDT", "UNLIST", "未上架龙头", "stock_cand", "软件与网络安全",
        False, False, strong, spy, aw_cfg, binance_online=False,
    )
    assert r_weak and r_unlisted
    assert r_unlisted.verdict == "🔭 全盘强势（币安暂未上架）"
    swaps = build_us_swap_plan([r_weak], [r_unlisted], max_swaps=2)
    assert swaps == []

    # 24H 本地磁盘缓存命中，不重复触发网络请求
    calls = {"n": 0}
    sample_bars = _make_bars([100.0 + i * 0.1 for i in range(220)])

    class _FakeFetcher:
        def fetch_yahoo_daily(self, ticker: str):
            calls["n"] += 1
            return sample_bars

    c_dir = tmp_path / "cache"
    b1 = fetch_yahoo_daily_cached(_FakeFetcher(), "ANET", c_dir, ttl_hours=24.0)  # type: ignore[arg-type]
    b2 = fetch_yahoo_daily_cached(_FakeFetcher(), "ANET", c_dir, ttl_hours=24.0)  # type: ignore[arg-type]
    assert len(b1) == 220 and len(b2) == 220
    assert calls["n"] == 1



def test_trend_smoothness_prefers_clean_uptrend_over_jagged_chop():
    from bot.tools.universe_screener import calc_trend_smoothness, evaluate_us_symbol, load_awareness_config

    # 同样 63 日涨幅 ~+30%：丝滑慢牛 vs 锯齿剧烈震荡
    clean_tail = [100.0 * (1.0042 ** k) for k in range(64)]
    jagged_tail = [
        clean_tail[k] * (1.06 if k % 2 == 0 else 0.94) if 0 < k < 63 else clean_tail[k]
        for k in range(64)
    ]

    sm_clean, er_clean, r2_clean = calc_trend_smoothness(clean_tail, window=63)
    sm_jagged, er_jagged, r2_jagged = calc_trend_smoothness(jagged_tail, window=63)

    assert sm_clean > 85.0 and er_clean > 0.35 and r2_clean > 0.95
    assert sm_jagged < 45.0 and er_jagged < 0.15
    assert sm_clean > sm_jagged + 40.0

    # 完整评分严格不超过 100，且丝滑股显著高于锯齿股
    prefix = [80.0 + i * 0.11 for i in range(170)]
    spy = _make_bars([100.0 + i * 0.02 for i in range(234)])
    aw = load_awareness_config(None)
    r_clean = evaluate_us_symbol(
        "CLEANUSDT", "CLEAN", "丝滑龙头", "stock", "软件与网络安全",
        in_pool=False, is_held=False, bars=_make_bars(prefix + clean_tail, vol=2e6),
        spy_bars=spy, awareness_cfg=aw, binance_online=True,
    )
    r_jag = evaluate_us_symbol(
        "JAGUSDT", "JAG", "锯齿股", "stock", "软件与网络安全",
        in_pool=False, is_held=False, bars=_make_bars(prefix + jagged_tail, vol=2e6),
        spy_bars=spy, awareness_cfg=aw, binance_online=True,
    )
    assert r_clean is not None and r_jag is not None
    assert 0.0 <= r_clean.quant_score <= 100.0
    assert r_clean.smoothness_pct > r_jag.smoothness_pct + 30.0
    assert r_clean.quant_score > r_jag.quant_score


def test_telegram_screen_command_async_nonblocking_and_busy_guard(tmp_path: Path, monkeypatch):
    import threading
    from bot.runner import SopBotEngine, StateDB
    from bot.tools import universe_screener as us_mod

    started = threading.Event()
    release = threading.Event()
    sent_msgs: list[str] = []

    class _FakeNotifier:
        def send_message(self, text: str, **_kwargs):
            sent_msgs.append(text)
            return True

    def _fake_run_screening(**kwargs):
        started.set()
        assert release.wait(timeout=5.0)
        return {
            "source": "live",
            "scope": kwargs.get("scope", "binance_all"),
            "review_quarter": "2026-Q4",
            "held_symbols": ["NVDAUSDT"],
            "bn_verified": True,
            "bn_online_count": 42,
            "in_pool": [
                {"yahoo": "PLTR", "final_score": 90.0, "verdict": "🟢 核心保留"},
                {"yahoo": "ORCL", "final_score": 45.0, "verdict": "🔴 建议淘汰"},
            ],
            "out_pool": [
                {
                    "yahoo": "PANW", "cn_name": "Palo Alto", "final_score": 96.5,
                    "smoothness_pct": 82.0, "atr_pct_med63": 3.8, "rs63_excess": 28.0,
                    "verdict": "🌟 建议纳入候选",
                },
                {
                    "yahoo": "UNL", "cn_name": "Unlisted", "final_score": 91.0,
                    "smoothness_pct": 75.0, "verdict": "🔭 全盘强势（币安暂未上架）",
                },
            ],
            "sector_stats": [{"sector": "半导体与AI算力", "weight_pct": 35.7, "overweight": True}],
            "swaps": [
                {
                    "out_yahoo": "ORCL", "out_is_held": False, "in_yahoo": "PANW",
                    "in_score": 96.5, "in_smoothness": 82.0, "in_sector": "软件与网络安全",
                }
            ],
            "crypto": [{"symbol": "BTCUSDT", "verdict": "🟢 核心保留"}],
            "crypto_backups": [{"symbol": "ZECUSDT", "vol_24h_m": 1500.0}],
            "markdown": "# 报告正文\n",
        }

    monkeypatch.setattr(us_mod, "run_screening", _fake_run_screening)
    monkeypatch.setattr("bot.runner.BOT_DIR", tmp_path)

    eng = SopBotEngine.__new__(SopBotEngine)
    eng.db = StateDB(str(tmp_path / "sop_test.db"))
    eng.settings = {"network": {"proxy_url": ""}}
    eng.notifier = _FakeNotifier()  # type: ignore[assignment]
    eng._op_lock = threading.RLock()
    eng._screen_lock = threading.Lock()
    eng._screen_running = False

    try:
        res1 = eng.handle_telegram_update({"message": {"text": "/screen"}})
        assert res1 == "SCREEN_STARTED"
        assert started.wait(timeout=3.0)

        # 后台运行期间再次发送 /screen 应被防重拦截，不阻塞主锁
        res2 = eng.handle_telegram_update({"message": {"text": "/screen all"}})
        assert res2 == "SCREEN_BUSY"

        release.set()
        for _ in range(100):
            if not eng._screen_running and len(sent_msgs) >= 3:
                break
            threading.Event().wait(0.03)

        assert not eng._screen_running
        assert (tmp_path / "data" / "reports" / "universe_review_latest.md").exists()
        card = sent_msgs[-1]
        assert len(card) < 4000
        assert "PANW" in card and "平滑82" in card and "币安在架已校验(42只)" in card
    finally:
        close_fn = getattr(eng.db, "close", None)
        if callable(close_fn):
            close_fn()



def test_nasdaq_daily_fallback_when_yahoo_429_and_ohlcv_cache_reuse(tmp_path: Path, monkeypatch):
    """验证 ohlcv_cache 复用与 Yahoo 429 熔断自动降级 Nasdaq 官方接口。"""
    import csv
    from datetime import datetime, timedelta, timezone
    from bot.tools import universe_screener as us_mod
    from bot.tools.universe_screener import fetch_yahoo_daily_cached

    # 1) 机器人 ohlcv_cache 新鲜 CSV 直接零网络复用
    oc_dir = tmp_path / "ohlcv_cache"
    oc_dir.mkdir(parents=True, exist_ok=True)
    csv_p = oc_dir / "SPY_1d.csv"
    base_dt = datetime(2025, 1, 1, tzinfo=timezone.utc)
    with open(csv_p, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["open_time", "close_time", "open", "high", "low", "close", "volume"])
        for i in range(220):
            ot = int((base_dt + timedelta(days=i)).timestamp() * 1000)
            w.writerow([ot, ot + 86399999, 500 + i * 0.1, 501 + i * 0.1, 499 + i * 0.1, 500.5 + i * 0.1, 1e6])

    class _NeverCallFetcher:
        twelvedata_api_key = ""
        def fetch_yahoo_daily(self, ticker: str):
            raise AssertionError("不应触发网络请求")

    bars_oc = fetch_yahoo_daily_cached(
        _NeverCallFetcher(), "SPY", tmp_path / "sc_cache", ttl_hours=24.0, ohlcv_cache_dir=oc_dir  # type: ignore[arg-type]
    )
    assert len(bars_oc) == 220

    # 2) Yahoo 抛 429 时自动置位 yahoo_blocked 并降级 Nasdaq
    class _Yahoo429Fetcher:
        twelvedata_api_key = ""
        def fetch_yahoo_daily(self, ticker: str):
            raise RuntimeError("Yahoo 拉取 NVDA 失败: HTTP 429 Too Many Requests (NVDA)")

    class _FakeResp:
        status_code = 200
        def json(self):
            rows = []
            # Nasdaq 返回倒序（最新在前），应被解析为升序
            for k in range(220):
                dt = datetime(2025, 12, 1, tzinfo=timezone.utc) - timedelta(days=k)
                px = 200.0 - k * 0.2
                rows.append({
                    "date": dt.strftime("%m/%d/%Y"),
                    "open": f"${px:.2f}",
                    "high": f"${px + 1.0:.2f}",
                    "low": f"${px - 1.0:.2f}",
                    "close": f"${px:.2f}",
                    "volume": "12,345,678",
                })
            return {"data": {"tradesTable": {"rows": rows}}}

    monkeypatch.setattr(us_mod.requests, "get", lambda *a, **kw: _FakeResp())
    y_blocked = [False]
    bars_nq = fetch_yahoo_daily_cached(
        _Yahoo429Fetcher(), "NVDA", tmp_path / "sc_cache2", ttl_hours=24.0, yahoo_blocked=y_blocked  # type: ignore[arg-type]
    )
    assert y_blocked[0] is True
    assert len(bars_nq) == 220
    assert bars_nq[0].date_str < bars_nq[-1].date_str
    assert bars_nq[-1].close == 200.0


def test_binance_all_intersects_mainstream_pool_negative_cache_and_td_scope(tmp_path: Path, monkeypatch):
    """验证币安全量 >300 只时自动与主流高流动性池取交集、负缓存免重拉且池外广扫不消耗 TwelveData。"""
    import json
    from bot.core.models import SymbolConfig
    from bot.tools import universe_screener as us_mod

    # 1) 负缓存与 <210 根短缓存均应直接命中缓存返回 []，不再打网络
    c_dir = tmp_path / "neg_cache"
    bars_dir = c_dir / "bars"
    bars_dir.mkdir(parents=True, exist_ok=True)
    (bars_dir / "EMPTYCO.json").write_text(json.dumps({"empty": True, "count": 0}), encoding="utf-8")
    (bars_dir / "SHORTIPO.json").write_text(json.dumps([{"close": 10.0}] * 50), encoding="utf-8")

    class _NeverCall:
        twelvedata_api_key = "fake_key"
        def fetch_yahoo_daily(self, ticker: str):
            raise AssertionError("负缓存/短缓存不应触发 Yahoo 网络请求")
        def fetch_twelvedata_daily(self, ticker: str):
            raise AssertionError("负缓存/短缓存不应触发 TwelveData 网络请求")

    monkeypatch.setattr(us_mod, "fetch_nasdaq_daily", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("不应触发 Nasdaq")))
    assert fetch_yahoo_daily_cached(_NeverCall(), "EMPTYCO", c_dir, ttl_hours=24.0, allow_twelvedata=True) == []  # type: ignore[arg-type]
    assert fetch_yahoo_daily_cached(_NeverCall(), "SHORTIPO", c_dir, ttl_hours=24.0, allow_twelvedata=True) == []  # type: ignore[arg-type]

    # 2) 币安返回 400+ 只全美股时，binance_all 仅拉主流交集（不拉 400 只垃圾小票），且广扫候选 allow_twelvedata=False
    fake_disc = [{"symbol": f"PENNY{i}USDT", "yahoo": f"PENNY{i}", "cn_name": f"Penny{i}", "category": "stock_cand", "sector": "其他"} for i in range(380)]
    fake_disc.append({"symbol": "PANWUSDT", "yahoo": "PANW", "cn_name": "Palo Alto", "category": "stock_cand", "sector": "软件与网络安全"})
    fake_disc.append({"symbol": "CRWDUSDT", "yahoo": "CRWD", "cn_name": "CrowdStrike", "category": "stock_cand", "sector": "软件与网络安全"})
    fake_online = {d["yahoo"]: True for d in fake_disc}
    fake_online["SPY"] = True
    fake_online["NVDA"] = True
    fake_online["UNLISTED"] = False

    monkeypatch.setattr(us_mod, "BOT_DIR", tmp_path)
    monkeypatch.setattr(us_mod, "discover_binance_equity_universe", lambda **kw: (fake_disc, fake_online))
    monkeypatch.setattr(
        us_mod,
        "fetch_us_broad_constituents",
        lambda *a, **kw: [
            {"symbol": "CRWDUSDT", "yahoo": "CRWD", "cn_name": "CrowdStrike", "category": "stock_cand", "sector": "软件与网络安全"},
            {"symbol": "UNLISTEDUSDT", "yahoo": "UNLISTED", "cn_name": "Unlisted", "category": "stock_cand", "sector": "其他"},
        ],
    )

    seen_calls: list[tuple[str, bool]] = []
    sample_bars = _make_bars([100.0 + i * 0.1 for i in range(220)])

    def _fake_cached(fetcher, yahoo_ticker, *args, allow_twelvedata=False, **kwargs):
        seen_calls.append((yahoo_ticker, allow_twelvedata))
        return sample_bars

    monkeypatch.setattr(us_mod, "fetch_yahoo_daily_cached", _fake_cached)

    uni = [
        SymbolConfig("SPYUSDT", "SPY", "spy.us", "标普500", "etf_pos"),
        SymbolConfig("NVDAUSDT", "NVDA", "nvda.us", "英伟达", "tech_us"),
    ]
    aw = {
        "extra_us_candidates": [
            {"symbol": "PANWUSDT", "yahoo": "PANW", "cn_name": "Palo Alto", "sector": "软件与网络安全"},
        ]
    }
    bars_map, spy_bars, out_cands, bn_meta = us_mod._load_live_us_bars(uni, aw, scope="binance_all", max_workers=2)
    out_yhs = {c["yahoo"] for c in out_cands}
    assert out_yhs == {"PANW", "CRWD"}  # 380 只小票和未上架的 UNLISTED 全部过滤
    assert len(bars_map) == 4 and len(spy_bars) == 220
    assert bn_meta["NVDAUSDT"]["online"] is True
    assert bn_meta["CRWDUSDT"]["online"] is True
    td_flags = dict(seen_calls)
    assert td_flags["NVDA"] is True   # 34池内允许 TwelveData 兜底
    assert td_flags["PANW"] is True   # 精选备选允许 TwelveData 兜底
    assert td_flags["CRWD"] is False  # 广扫标普/纳指候选禁止消耗 TwelveData


def test_s7_cross_sectional_ranking_weights_and_order():
    """验证 S7 冠军公式（35%成交额+25%波幅+25%强弱+15%平滑度）全池排位与分数边界。"""
    from bot.tools.universe_screener import UsScreenRow, apply_s7_cross_sectional_ranking

    def _row(sym: str, dv: float, atr: float, rs: float, sm: float, in_pool: bool = True, verdict: str = "🟢 核心保留") -> UsScreenRow:
        return UsScreenRow(
            symbol=f"{sym}USDT", yahoo=sym, cn_name=sym, category="tech_us", sector="半导体与AI算力",
            in_pool=in_pool, is_held=False, last_date="2026-12-12", last_close=100.0,
            atr_pct_now=atr, atr_pct_med63=atr, atr_pct_med126=atr,
            rs63_excess=rs, rs126_excess=rs, above_ema100=True, above_ema200=True,
            pct_from_ema200=10.0, below_ema200_ratio_126=0.05, avg_dollar_vol_20d_m=dv,
            quant_score=50.0, awareness_delta=0.0, final_score=50.0, verdict=verdict,
            smoothness_pct=sm, med_dollar_vol_126d_m=dv,
        )

    rows = [
        _row("LEADER", 900.0, 4.5, 45.0, 85.0, in_pool=False, verdict="🌟 建议纳入候选"),
        _row("SOLID", 500.0, 3.5, 25.0, 70.0),
        _row("MID", 300.0, 2.8, 10.0, 50.0),
        _row("WEAK", 120.0, 2.2, -5.0, 30.0, verdict="🟡 黄牌观察"),
        _row("ZOMBIE", 60.0, 1.4, -25.0, 15.0, verdict="🔴 建议淘汰"),
    ]
    apply_s7_cross_sectional_ranking(rows[1:], [rows[0]], buffer_enter_rank=2, buffer_exit_rank=4)
    assert rows[0].s7_rank == 1 and rows[0].s7_quant_score == 100.0
    assert rows[0].buffer_status == "🚀 冲进前20"
    assert rows[1].buffer_status == "🛡️ 缓冲留任"
    assert rows[-1].s7_rank == 5 and rows[-1].s7_quant_score == 0.0
    assert rows[-1].buffer_status == "🔴 硬淘汰"


def test_hysteresis_buffer_protects_yellow_inside_top45_but_never_shields_red():
    """验证 黄牌在缓冲区内受保护不换出、跌出缓冲区才换出；红牌硬淘汰绝不受保护。"""
    from bot.tools.universe_screener import UsScreenRow

    def _row(sym: str, rk: int, score: float, verdict: str, in_pool: bool = True) -> UsScreenRow:
        return UsScreenRow(
            symbol=f"{sym}USDT", yahoo=sym, cn_name=sym, category="tech_us",
            sector="软件与网络安全" if not in_pool else "消费与零售",
            in_pool=in_pool, is_held=False, last_date="2026-12-12", last_close=100.0,
            atr_pct_now=3.5, atr_pct_med63=3.5, atr_pct_med126=3.5,
            rs63_excess=15.0, rs126_excess=15.0, above_ema100=True, above_ema200=True,
            pct_from_ema200=10.0, below_ema200_ratio_126=0.05, avg_dollar_vol_20d_m=300.0,
            quant_score=score, awareness_delta=0.0, final_score=score, verdict=verdict,
            s7_quant_score=score, s7_rank=rk,
            binance_online=True, binance_vol_24h_m=10.0, binance_spread_pct=0.1,
        )

    y_keep = _row("YKEEP", rk=35, score=60.0, verdict="🟡 黄牌观察", in_pool=True)
    y_drop = _row("YDROP", rk=52, score=45.0, verdict="🟡 黄牌观察", in_pool=True)
    r_elim = _row("RELIM", rk=30, score=50.0, verdict="🔴 建议淘汰", in_pool=True)
    cand1 = _row("NEW1", rk=12, score=92.0, verdict="🌟 建议纳入候选", in_pool=False)
    cand2 = _row("NEW2", rk=18, score=88.0, verdict="🌟 建议纳入候选", in_pool=False)
    cand3 = _row("NEW3", rk=25, score=85.0, verdict="🌟 建议纳入候选", in_pool=False)

    swaps = build_us_swap_plan(
        [y_keep, y_drop, r_elim], [cand1, cand2, cand3],
        max_swaps=5, max_sector_weight_pct=80.0,
        use_buffer=True, buffer_enter_rank=20, buffer_exit_rank=45,
    )
    out_syms = [s["out_yahoo"] for s in swaps]
    assert "RELIM" in out_syms   # 红牌哪怕排第30名也必须淘汰
    assert "YDROP" in out_syms   # 黄牌跌出45名后允许替换
    assert "YKEEP" not in out_syms  # 黄牌排35名在45名缓冲区内受保护


def test_fundamental_accelerator_scoring_and_sec_xbrl_parser():
    """验证 SEC XBRL 季度财报解析与基本面加速器打分封顶 [-4, +8]。"""
    from bot.tools.universe_screener import parse_sec_xbrl_facts, score_fundamental_accelerator

    sc_hi, tag_hi = score_fundamental_accelerator(32.0, 45.0, 58.0, True)
    assert sc_hi == 8.0 and "加速" in tag_hi

    sc_lo, tag_lo = score_fundamental_accelerator(-12.0, -35.0, 22.0, False)
    assert sc_lo == -4.0 and "承压" in tag_lo

    fake_xbrl = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            {"form": "10-Q", "start": "2025-07-01", "end": "2025-09-30", "val": 100.0},
                            {"form": "10-Q", "start": "2025-10-01", "end": "2025-12-31", "val": 110.0},
                            {"form": "10-Q", "start": "2026-01-01", "end": "2026-03-31", "val": 115.0},
                            {"form": "10-Q", "start": "2026-04-01", "end": "2026-06-30", "val": 120.0},
                            {"form": "10-Q", "start": "2026-07-01", "end": "2026-09-30", "val": 140.0},
                        ]
                    }
                },
                "NetIncomeLoss": {
                    "units": {
                        "USD": [
                            {"form": "10-Q", "start": "2025-07-01", "end": "2025-09-30", "val": 20.0},
                            {"form": "10-Q", "start": "2025-10-01", "end": "2025-12-31", "val": 22.0},
                            {"form": "10-Q", "start": "2026-01-01", "end": "2026-03-31", "val": 24.0},
                            {"form": "10-Q", "start": "2026-04-01", "end": "2026-06-30", "val": 25.0},
                            {"form": "10-Q", "start": "2026-07-01", "end": "2026-09-30", "val": 30.0},
                        ]
                    }
                },
                "GrossProfit": {
                    "units": {
                        "USD": [
                            {"form": "10-Q", "start": "2025-07-01", "end": "2025-09-30", "val": 50.0},
                            {"form": "10-Q", "start": "2025-10-01", "end": "2025-12-31", "val": 55.0},
                            {"form": "10-Q", "start": "2026-01-01", "end": "2026-03-31", "val": 58.0},
                            {"form": "10-Q", "start": "2026-04-01", "end": "2026-06-30", "val": 60.0},
                            {"form": "10-Q", "start": "2026-07-01", "end": "2026-09-30", "val": 70.0},
                        ]
                    }
                },
                "NetCashProvidedByUsedInOperatingActivities": {
                    "units": {
                        "USD": [
                            {"form": "10-Q", "start": "2025-07-01", "end": "2025-09-30", "val": 25.0},
                            {"form": "10-Q", "start": "2025-10-01", "end": "2025-12-31", "val": 26.0},
                            {"form": "10-Q", "start": "2026-01-01", "end": "2026-03-31", "val": 27.0},
                            {"form": "10-Q", "start": "2026-04-01", "end": "2026-06-30", "val": 28.0},
                            {"form": "10-Q", "start": "2026-07-01", "end": "2026-09-30", "val": 35.0},
                        ]
                    }
                },
            }
        }
    }
    parsed = parse_sec_xbrl_facts(fake_xbrl)
    assert parsed["rev_growth_yoy_pct"] == 40.0
    assert parsed["eps_growth_yoy_pct"] == 50.0
    assert parsed["gross_margin_pct"] == 50.0
    assert parsed["fcf_positive"] is True


def test_sector_rotation_thermometer_and_report_rendering():
    """验证 8 大行业主线轮动温度计与 Telegram 卡片渲染。"""
    from bot.tools.universe_screener import (
        UsScreenRow,
        compute_sector_rotation_thermometer,
        format_screen_telegram_card,
        render_markdown_report,
    )

    r1 = UsScreenRow(
        symbol="NVDAUSDT", yahoo="NVDA", cn_name="英伟达", category="tech_us", sector="半导体与AI算力",
        in_pool=True, is_held=False, last_date="2026-12-12", last_close=150.0,
        atr_pct_now=3.5, atr_pct_med63=3.5, atr_pct_med126=3.5,
        rs63_excess=20.0, rs126_excess=30.0, above_ema100=True, above_ema200=True,
        pct_from_ema200=15.0, below_ema200_ratio_126=0.0, avg_dollar_vol_20d_m=900.0,
        quant_score=88.0, awareness_delta=0.0, final_score=94.0, verdict="🟢 核心保留",
        s7_quant_score=88.0, s7_rank=2, buffer_status="🛡️ 缓冲留任",
        fundamental_delta=6.0, fundamental_tag="🔥 业绩加速",
    )
    r2 = UsScreenRow(
        symbol="XOMUSDT", yahoo="XOM", cn_name="埃克森美孚", category="nontech_us", sector="工业与能源电力",
        in_pool=True, is_held=False, last_date="2026-12-12", last_close=110.0,
        atr_pct_now=2.2, atr_pct_med63=2.2, atr_pct_med126=2.2,
        rs63_excess=-12.0, rs126_excess=-18.0, above_ema100=False, above_ema200=False,
        pct_from_ema200=-5.0, below_ema200_ratio_126=0.7, avg_dollar_vol_20d_m=400.0,
        quant_score=32.0, awareness_delta=0.0, final_score=32.0, verdict="🟡 黄牌观察",
        s7_quant_score=32.0, s7_rank=48, buffer_status="⚠️ 跌出缓冲",
    )
    therm = compute_sector_rotation_thermometer([r1, r2])
    assert len(therm) == 2
    assert therm[0]["sector"] == "半导体与AI算力" and therm[0]["temp"] == "🔥 主线领涨"
    assert therm[1]["sector"] == "工业与能源电力" and therm[1]["temp"] == "❄️ 弱势退潮"

    md = render_markdown_report(
        source="offline", scope="us_broad", awareness_cfg={"review_quarter": "2026-Q4"},
        in_pool_rows=[r1, r2], out_pool_rows=[], sector_stats=[], swaps=[],
        crypto_rows=[], crypto_backups=[], held_syms=set(), sector_thermometer=therm,
    )
    assert "8 大行业主线轮动温度计" in md and "🔥 业绩加速" in md
    card = format_screen_telegram_card({
        "scope": "binance_all", "review_quarter": "2026-Q4", "in_pool": [], "out_pool": [],
        "sector_thermometer": therm, "crypto": [],
    })
    assert "主线领涨行业" in card and len(card) <= 3600


def test_binance_equity_spread_probe_penalizes_wide_spread_and_renders_liquidity():
    """验证币安美股实时盘口点差探测：宽点差降档扣分、休市不误伤，且报告与加密表完整渲染流动性列。"""
    from bot.tools.universe_screener import (
        CryptoScreenRow,
        UsScreenRow,
        format_screen_telegram_card,
        render_markdown_report,
        sync_binance_equity_liquidity,
    )

    def _row(sym: str, in_pool: bool, verdict: str, score: float = 85.0) -> UsScreenRow:
        return UsScreenRow(
            symbol=f"{sym}USDT", yahoo=sym, cn_name=sym, category="tech_us", sector="半导体与AI算力",
            in_pool=in_pool, is_held=False, last_date="2026-12-12", last_close=120.0,
            atr_pct_now=3.5, atr_pct_med63=3.5, atr_pct_med126=3.5,
            rs63_excess=20.0, rs126_excess=25.0, above_ema100=True, above_ema200=True,
            pct_from_ema200=12.0, below_ema200_ratio_126=0.0, avg_dollar_vol_20d_m=600.0,
            quant_score=score, awareness_delta=0.0, final_score=score, verdict=verdict,
            binance_online=True, med_dollar_vol_126d_m=650.0, s7_quant_score=score, s7_rank=3,
        )

    r_ok = _row("NVDA", True, "🟢 核心保留", 90.0)
    r_wide_in = _row("WPOOL", True, "🟢 核心保留", 82.0)
    r_wide_out = _row("WOUT", False, "🌟 建议纳入候选", 88.0)
    r_closed = _row("CLSD", False, "🌟 建议纳入候选", 80.0)

    class _FakeProbe:
        def probe_equity_quote(self, ticker: str):
            if ticker == "NVDA":
                return {"ok": True, "market_open_quote": True, "bidPrice": "100.00", "askPrice": "100.04"}
            if ticker in ("WPOOL", "WOUT"):
                return {"ok": True, "market_open_quote": True, "bidPrice": "100.00", "askPrice": "100.45"}
            return {"ok": True, "market_open_quote": False}

    stats = sync_binance_equity_liquidity([r_ok, r_wide_in], [r_wide_out, r_closed], probe=_FakeProbe())  # type: ignore[arg-type]
    assert stats == {"probed": 4, "quoted": 3, "no_quote": 1, "wide_spread": 2}
    assert r_ok.binance_spread_pct == pytest.approx(4 / 100.02) and r_ok.verdict == "🟢 核心保留"
    assert r_wide_in.binance_spread_pct == pytest.approx(45 / 100.225) and r_wide_in.verdict == "🟡 黄牌观察"
    assert r_wide_in.final_score == 78.0
    assert r_wide_out.verdict == "⚪ 暂不纳入" and r_wide_out.final_score == 84.0
    assert r_closed.verdict == "🔎 量化达标·待核验" and r_closed.binance_spread_pct is None

    c_row = CryptoScreenRow(
        symbol="BTCUSDT", cn_name="比特币", in_pool=True, last_date="2026-12-12", last_close=100000.0,
        atr_pct_med63=3.2, rs63_vs_btc=0.0, rs126_vs_btc=0.0, above_ema200=True,
        vol_24h_m=15000.0, spread_pct=0.001, verdict="🟢 核心保留", note="流动性与趋势健康",
    )
    md = render_markdown_report(
        source="live", scope="binance_all", awareness_cfg={"review_quarter": "2026-Q4"},
        in_pool_rows=[r_ok, r_wide_in], out_pool_rows=[r_wide_out, r_closed],
        sector_stats=[], swaps=[], crypto_rows=[c_row], crypto_backups=[], held_syms=set(),
        bn_verified=True, bn_online_count=4, bn_liquidity_stats=stats,
    )
    assert "日成交额(百万$)" in md and "币安在架/点差" in md
    assert "币安24H成交额(百万$)" in md and "币安盘口点差" in md
    assert "15000M" in md and "0.040%" in md and "暂无报价" in md and "在架(休市)" not in md
    card = format_screen_telegram_card({
        "scope": "binance_all", "review_quarter": "2026-Q4", "bn_verified": True, "bn_online_count": 4,
        "bn_liquidity_stats": stats, "in_pool": [], "out_pool": [], "crypto": [],
    })
    assert "点差3只" in card


def test_five_new_q4_s7_stocks_ohlcv_and_trading_eligibility() -> None:
    """B27: 为新增 5 只正股（PANW/SHOP/ACN/REGN/SPOT）提供确定性行情样本、行业映射与可交易性核验。"""
    import yaml

    from bot.core.models import SymbolConfig
    from bot.core.portfolio import resolve_symbol_sector
    from bot.exchange.binance_equity_spot import BinanceEquitySpotAdapter

    uni_path = Path(__file__).resolve().parents[1] / "config" / "universe_34.yaml"
    raw = yaml.safe_load(uni_path.read_text(encoding="utf-8")) or {}
    by_yahoo = {x["yahoo"]: x for x in raw["symbols"]}
    new_five = ("PANW", "SHOP", "ACN", "REGN", "SPOT")
    spy_bars = _make_bars([100.0 + i * 0.05 for i in range(260)], vol=50_000_000.0, range_pct=0.01)

    uni_objs = []
    for idx, tk in enumerate(new_five):
        cfg = by_yahoo[tk]
        sym = cfg["symbol"]
        sec = resolve_symbol_sector(sym, tk, cfg.get("sector", ""))
        assert sec and sec != "其他未分类"
        bars = _make_bars([100.0 + i * (0.25 + idx * 0.02) for i in range(260)], vol=8_000_000.0, range_pct=0.035)
        row = evaluate_us_symbol(
            symbol=sym,
            yahoo=tk,
            cn_name=cfg["cn_name"],
            category=cfg["category"],
            sector=sec,
            in_pool=True,
            bars=bars,
            spy_bars=spy_bars,
            awareness_cfg={},
            is_held=False,
        )
        assert row is not None
        assert row.above_ema200 is True
        assert row.atr_pct_med63 >= 2.5
        assert row.rs63_excess > 0.0
        uni_objs.append(SymbolConfig(symbol=sym, yahoo=tk, stooq=cfg["stooq"], cn_name=cfg["cn_name"], category=cfg["category"], sector=sec))

    # 验证 5 只新股均可在 BinanceEquitySpotAdapter 中解析为 TRADING 合约
    adp = BinanceEquitySpotAdapter(universe=uni_objs, api_key="k", api_secret="s")
    adp._market_get = lambda path, params=None: {  # type: ignore[method-assign]
        "symbols": [
            {"symbol": tk, "stepSize": "0.0001", "minQty": "0.0001", "minNotional": "5.0", "tradability": "BUY_SELL"}
            for tk in new_five
        ]
    }
    specs = adp.get_contract_specs([u.symbol for u in uni_objs])
    assert len(specs) == 5
    assert all(sp.status == "TRADING" for sp in specs.values())


def _equity(sym, **changes):
    import dataclasses
    import bot.tools.universe_screener as screen

    bars = _make_bars([100 + i * 0.35 for i in range(240)], vol=8e6, range_pct=0.04)
    spy = _make_bars([100 + i * 0.1 for i in range(240)])
    row = evaluate_us_symbol(sym + "USDT", sym, sym, "stock", "消费与零售", False, False, bars, spy, {},
                             binance_online=True, binance_vol_24h_m=5, binance_spread_pct=0.25)
    assert row and row.verdict == screen.APPROVED
    return dataclasses.replace(row, **changes)


def test_s7_shuffle_tied_boundaries_and_duplicate_protection():
    import random
    import bot.tools.universe_screener as screen

    assert screen._pct_ranks([9, 1, 1, 5]) == [1, 1/6, 1/6, 2/3]
    rows = [_equity(f"T{i:02}", in_pool=i >= 30, smoothness_pct=0.0,
                    verdict="🟡 黄牌观察" if i >= 30 else screen.APPROVED) for i in range(60)]
    for seed in range(10):
        random.Random(seed).shuffle(rows)
        screen.apply_s7_cross_sectional_ranking([r for r in rows if r.in_pool], [r for r in rows if not r.in_pool])
        assert all(r.s7_quant_score == 50 and r.s7_rank == int(r.yahoo[1:]) + 1 for r in rows)
        buf = {r.s7_rank: r.buffer_status for r in rows}
        assert "前20" in buf[20] and "前20" not in buf[21]
        assert "留任" in buf[45] and "跌出" in buf[46]
    with pytest.raises(ValueError, match="重复"):
        screen.apply_s7_cross_sectional_ranking(rows, [rows[0]])
    rows[0].last_date = "2020-10-12"
    with pytest.raises(ValueError, match="同一收盘日"):
        screen.apply_s7_cross_sectional_ranking(rows, [])


def test_position_readonly_uri_escapes_and_missing_state(tmp_path):
    import sqlite3

    absent = tmp_path / "missing.db"
    assert read_open_position_symbols(None) is None
    assert read_open_position_symbols(str(absent)) is None
    assert not absent.exists()
    special = tmp_path / "中文 #100%.db"
    db = sqlite3.connect(special)
    try:
        assert read_open_position_symbols(str(special)) is None
        db.execute("CREATE TABLE positions(symbol text, status text)")
        db.commit()
        assert read_open_position_symbols(str(special)) == set()
        db.execute("INSERT INTO positions VALUES ('nvdausdt','OPEN')")
        db.commit()
    finally:
        db.close()
    before = special.read_bytes()
    assert read_open_position_symbols(str(special)) == {"NVDAUSDT"}
    assert special.read_bytes() == before


@pytest.mark.parametrize("field,value", [
    ("binance_online", None), ("binance_online", False),
    ("binance_vol_24h_m", None), ("binance_vol_24h_m", 4.9999),
    ("binance_vol_24h_m", float("nan")), ("binance_vol_24h_m", float("inf")),
    ("binance_spread_pct", None), ("binance_spread_pct", -1),
    ("binance_spread_pct", 0.25001), ("is_held", True),
])
def test_swap_rechecks_every_candidate_and_protects_open_positions(field, value):
    old = _equity("OLD", in_pool=True, verdict="🔴 建议淘汰")
    new = _equity("NEW")
    assert len(build_us_swap_plan([old], [new])) == 1
    old.is_held = True
    assert not build_us_swap_plan([old], [new])
    old.is_held = False
    setattr(new, field, value)
    assert not build_us_swap_plan([old], [new])


def test_equity_quote_checks_reserves_and_rejects_incomplete_books():
    import bot.tools.universe_screener as screen

    class Probe:
        def probe_equity_quote(self, symbol):
            if symbol == "T26":
                raise TimeoutError()
            data = {"T27": "nan", "T28": 99, "T29": 100.2504}
            return dict(ok=True, market_open_quote=True, bidPrice=100, askPrice=data.get(symbol, 100.1))

    rows = [_equity(f"T{i}", s7_rank=i) for i in range(1, 31)]
    rows[-1].binance_vol_24h_m = None
    stats = screen.sync_binance_equity_liquidity([], rows, probe=Probe())
    assert stats["probed"] == 30 and stats["quoted"] == 27
    assert rows[24].verdict == screen.APPROVED
    assert all(x.verdict == screen.PENDING and x.binance_spread_pct is None for x in rows[25:28])
    assert rows[28].verdict == "⚪ 暂不纳入" and rows[28].binance_spread_pct > 0.25
    assert rows[29].verdict == screen.PENDING


def test_volume_snapshot_rejects_stale_wrong_venue_invalid_and_future(tmp_path):
    import json
    from datetime import datetime, timezone, timedelta
    import bot.tools.universe_screener as screen

    p = tmp_path / "volume.json"
    now = datetime.now(timezone.utc)
    base = dict(venue="equity_spot", source="样例", as_of_utc=now.isoformat(),
                quote_volume_24h_usd={"BRK.B": 5_000_000})
    p.write_text(json.dumps(base))
    assert screen._read_equity_volume(p)[0] == {"BRK-B": 5}
    for diff in [dict(venue="futures"), dict(source=""), dict(as_of_utc="bad"),
                 dict(as_of_utc=(now-timedelta(hours=25)).isoformat()),
                 dict(as_of_utc=(now+timedelta(minutes=2)).isoformat()),
                 dict(quote_volume_24h_usd={"NVDA": float("nan")}),
                 dict(quote_volume_24h_usd={"BRK.B": 5e6, "BRK-B": 6e6})]:
        p.write_text(json.dumps({**base, **diff}))
        assert screen._read_equity_volume(p)[0] == {}


def test_synthetic_full_fast_locked_and_incomplete(tmp_path, monkeypatch):
    """只用临时目录和合成行情，验证能够出建议的正常路径和拒绝路径。"""
    import sqlite3
    import json
    from datetime import datetime, timezone
    import bot.tools.universe_screener as screen

    cfg = tmp_path / "pool.yaml"
    cfg.write_text(json.dumps({"symbols": [
        dict(symbol=f"{s}USDT", yahoo=s, sector="示例行业") for s in ["ONE", "TWO", "THREE", "OLD"]
    ]}))
    db_path = tmp_path / "acct#1.db"
    db = sqlite3.connect(db_path)
    db.execute("CREATE TABLE positions(symbol text, status text)")
    db.close()
    spy = _make_bars([100 + i/10 for i in range(240)])
    weak = _make_bars([150 - i/4 for i in range(240)])
    good = _make_bars([100 + i * 0.35 for i in range(240)], vol=8e6, range_pct=0.04)
    session = spy[-1].date_str
    candidates = [dict(symbol=f"T{i}USDT", yahoo=f"T{i}", category="stock", sector="软件与网络安全",
                       cn_name="候选") for i in range(50)]
    bars = {c["symbol"]: good for c in candidates}
    bars.update(ONEUSDT=good, TWOUSDT=good, THREEUSDT=good, OLDUSDT=weak)
    meta = {k: dict(online=True) for k in bars}
    volume = tmp_path / "volume.json"
    volume.write_text(json.dumps(dict(venue="equity_spot", source="模拟来源", as_of_utc=datetime.now(timezone.utc).isoformat(),
                                      quote_volume_24h_usd={"T1": 5_000_000})))
    monkeypatch.setattr(screen, "BOT_DIR", tmp_path)
    monkeypatch.setattr(screen, "_last_us_session", lambda: session)
    monkeypatch.setattr(screen, "evaluate_crypto_universe", lambda *a, **kw: ([], []))
    monkeypatch.setattr(screen, "_load_live_us_bars", lambda *a, **kw: (bars, spy, candidates, meta))
    monkeypatch.setattr(screen.BinanceEquityProbe, "probe_equity_quote",
                        lambda self, sym: dict(ok=True, market_open_quote=True, bidPrice=100, askPrice=100.1))
    def scan(**kw):
        params = dict(source="live", scope="binance_all", us_cfg_path=cfg, us_db_path=str(db_path),
                      equity_volume_path=volume, enable_fundamentals=False)
        return screen.run_screening(**{**params, **kw})

    full = scan()
    assert [(s["out_yahoo"], s["in_yahoo"]) for s in full["swaps"]] == [("OLD", "T1")]
    assert full["in_pool"][0]["sector"] == "示例行业"
    assert "全部健康" not in screen.format_screen_telegram_card(full)
    assert not scan(limit=5)["swaps"] and not scan(scope="us_broad")["swaps"]
    assert not scan(equity_volume_path=None)["swaps"]
    unknown = scan(us_db_path=None)
    assert unknown["held_symbols"] is None and not unknown["swaps"] and "持仓未知" in unknown["markdown"]
    assert all(x["is_held"] is None for x in unknown["in_pool"])
    cache = tmp_path / "data/screener_cache/s7_binance_all.json"
    prior = cache.read_bytes()
    bars["T2USDT"] = good[:-1]
    stale = scan()
    assert not stale["swaps"] and "候选行情覆盖不足" in stale["coverage"]["swap_blockers"]
    assert cache.read_bytes() == prior
    bars["T2USDT"] = good[-40:]
    recent_ipo = scan()
    assert recent_ipo["swaps"] and recent_ipo["coverage"]["short_history"] == ["T2"]
    bars["T2USDT"] = good
    def opened_while_scanning(*args, **kw):
        db = sqlite3.connect(db_path)
        db.execute("INSERT INTO positions VALUES ('OLDUSDT','OPEN')")
        db.commit()
        db.close()
        return [], []

    monkeypatch.setattr(screen, "evaluate_crypto_universe", opened_while_scanning)
    locked = scan()
    monkeypatch.setattr(screen, "evaluate_crypto_universe", lambda *a, **kw: ([], []))
    assert locked["coverage"]["deferred"] == ["OLD"] and not locked["swaps"]
    bars["ONEUSDT"] = good[:-1]
    partial = scan()
    assert partial["coverage"]["missing"] == ["ONE"] and not partial["swaps"]
    fast = scan(scope="watchlist")
    assert not fast["swaps"] and fast["coverage"]["previous_session"] == session
    assert all(r["s7_rank"] == 0 and r["previous_rank"] for r in fast["in_pool"])
    assert cache.read_bytes() == prior and session in screen.format_screen_telegram_card(fast)
    assert screen._aligned_us_bars(good + [good[-1]], session) == []
    assert screen._aligned_us_bars(good, good[-2].date_str) == good[:-1]


def _four_hour_sample(n_days=205):
    from datetime import datetime, timezone, timedelta
    from bot.core.strategy_crypto_v7 import Bar4H
    utc = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    start = utc - timedelta(days=n_days)
    bars = []
    for i in range(6*n_days + 1):
        t = start + timedelta(hours=i*4)
        ms = int(t.timestamp()*1000)
        bars.append(Bar4H(ms, ms+14_399_999, 10, 12, 9, 11, 100, int(t.strftime("%Y%m%d")),
                          t.date().isoformat(), t.weekday() >= 5))
    return bars


def test_full_utc_days_only_no_compression_over_gaps():
    import dataclasses
    from datetime import datetime, timezone
    import bot.tools.universe_screener as screen
    sample = _four_hour_sample()
    now = datetime.now(timezone.utc)
    days = screen._complete_crypto_days(sample, now)
    assert len(days) == 205 and days[-1].date_str == sample[-2].date_str
    for replacing in ([], [sample[-9]]*2, [dataclasses.replace(sample[-9], volume=0)],
                      [dataclasses.replace(sample[-9], close=float("nan"))]):
        # 前天的某根柱缺失、重复或异常，只能用其后完整的一天。
        remaining = screen._complete_crypto_days(sample[:-9] + replacing + sample[-8:], now)
        assert len(remaining) == 1 and remaining[0].date_str == days[-1].date_str


def test_crypto_all_missing_and_partial_data_never_green(monkeypatch):
    import bot.tools.universe_screener as screen
    path = screen.BOT_DIR / "config/crypto_universe_6.yaml"
    sample = _four_hour_sample()
    def timeout(*args, **kw):
        raise TimeoutError("模拟接口不可用")

    monkeypatch.setattr(screen.requests.Session, "get", timeout)
    monkeypatch.setattr(screen, "_fetch_binance_futures_4h", timeout)
    rows, backups = screen.evaluate_crypto_universe(path, "live")
    assert len(rows) == 6 and not backups
    assert all(r.last_close is None and r.above_ema200 is None and "缺少完整" in r.note for r in rows)
    for payload in ([], [dict(symbol="BTCUSDT", verdict="🟢 核心保留")]*6, [screen.asdict(x) for x in rows]):
        assert "全部健康" not in screen.format_screen_telegram_card(dict(crypto=payload))
    md = screen.render_markdown_report("live", "binance_all", {}, [], [], [], [], rows, [], set())
    assert "缺少完整日线" in md and "全部健康" not in md
    monkeypatch.setattr(screen, "_fetch_binance_futures_4h", lambda *a, **kw: sample[-1000:])
    rows, _ = screen.evaluate_crypto_universe(path, "live")
    assert all(r.above_ema200 is None and r.rs126_vs_btc == 0 and "样本不足" in r.note for r in rows)


def test_crypto_books_status_and_benchmark_use_local_responses(monkeypatch):
    from datetime import datetime, timezone
    import bot.tools.universe_screener as screen
    path = screen.BOT_DIR / "config/crypto_universe_6.yaml"
    sample = _four_hour_sample()
    contracts = ["BTC", "ETH", "SOL", "BNB", "LINK", "SUI", "TEST", "OTHER"]
    now = int(datetime.now(timezone.utc).timestamp()*1000)
    exchange = [dict(symbol=c+"USDT", contractType="PERPETUAL", quoteAsset="USDT", status="TRADING",
                     underlyingType="COIN" if c != "OTHER" else "EQUITY") for c in contracts]
    ticker = [dict(symbol=c+"USDT", quoteVolume="50000000", closeTime=now) for c in contracts]
    books = [dict(symbol=c+"USDT", bidPrice="99.9", askPrice="100", time=now) for c in contracts]
    api = {"exchangeInfo": {"symbols": exchange}, "24hr": ticker, "bookTicker": books}

    class Response:
        def __init__(self, obj):
            self.obj = obj
        def raise_for_status(self):
            pass
        def json(self):
            return self.obj

    def get(_self, url, **kwargs):
        return Response(api[url.split("/")[-1]])

    bars = {c+"USDT": sample for c in contracts}
    def history(sym, limit, proxy_url):
        assert limit >= 1206
        return bars[sym]

    monkeypatch.setattr(screen.requests.Session, "get", get)
    monkeypatch.setattr(screen, "_fetch_binance_futures_4h", history)
    rows, backups = screen.evaluate_crypto_universe(path, "live")
    assert len(rows) == 6 and all(r.verdict == "🟢 核心保留" and r.above_ema200 for r in rows)
    assert [b["symbol"] for b in backups] == ["TESTUSDT"]
    assert "全部健康" in screen.format_screen_telegram_card(dict(crypto=[screen.asdict(x) for x in rows]))
    bars["BTCUSDT"] = sample[:-7]
    exchange[1]["status"] = "SETTLING"
    ticker[2]["quoteVolume"] = "nan"
    ticker[3]["quoteVolume"] = "19999999"
    books[4]["bidPrice"] = "101"
    books[5]["time"] = now-3_600_000
    rows, _ = screen.evaluate_crypto_universe(path, "live")
    by = {r.symbol:r for r in rows}
    assert all(r.verdict != "🟢 核心保留" for r in rows)
    assert "过期" in by["BTCUSDT"].note and by["ETHUSDT"].rs63_vs_btc is None
    assert by["ETHUSDT"].verdict == "🔴 不可交易"
    assert by["SOLUSDT"].vol_24h_m is None and "成交额缺失" in by["SOLUSDT"].note
    assert by["BNBUSDT"].verdict == "🟡 流动性关注"
    assert by["LINKUSDT"].spread_pct is None and by["SUIUSDT"].spread_pct is None


def test_cache_stale_session_refresh_and_early_close(tmp_path, monkeypatch):
    import json
    from dataclasses import asdict
    from datetime import datetime
    from bot.tools import universe_screener as screen

    # 感恩节后的早收盘与假日跳过。
    monkeypatch.setattr(screen, "now_et", lambda: datetime(2026, 11, 27, 12, 59))
    assert screen._last_us_session() == "2026-11-25"
    monkeypatch.setattr(screen, "now_et", lambda: datetime(2026, 11, 27, 13))
    assert screen._last_us_session() == "2026-11-27"
    bars = _make_bars([100.0] * 250)
    cache = tmp_path / "bars"
    cache.mkdir()
    (cache / "ABC.json").write_text(json.dumps([asdict(b) for b in bars[:-2]]))
    class Fetch:
        def fetch_yahoo_daily(self, ticker):
            assert ticker == "ABC"
            return bars
    fresh = fetch_yahoo_daily_cached(Fetch(), "ABC", tmp_path, required_session=bars[-2].date_str)
    assert fresh == bars[:-1]
    assert json.loads((cache / "ABC.json").read_text())[-1]["date_str"] == bars[-2].date_str



