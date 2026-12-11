"""观察池只读筛选、量化体检、态势感知软加权与行业分散约束单元测试。"""

from __future__ import annotations

from pathlib import Path
from typing import List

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

    c_semi = evaluate_us_symbol("ANETUSDT", "ANET", "Arista", "stock_cand", "半导体与AI算力", False, False, strong_semi, spy, aw_cfg)
    c_sw = evaluate_us_symbol("CRWDUSDT", "CRWD", "CrowdStrike", "stock_cand", "软件与网络安全", False, False, strong_sw, spy, aw_cfg)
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
        # Docker 精简镜像不含 backtest/ 历史库时跳过离线 CSV 体检
        return

    res = run_screening(source="offline", scope="us_broad", us_db_path=str(db_p))
    assert len(res["in_pool"]) >= 28
    assert len(res["out_pool"]) > 20
    assert len(res["crypto"]) == 6
    assert "SOP 观察池量化体检与态势感知报告" in res["markdown"]
    nvda_row = next(r for r in res["in_pool"] if r["symbol"] == "NVDAUSDT")
    assert nvda_row["is_held"] is True

    res_wl = run_screening(source="offline", scope="watchlist", us_db_path=str(db_p))
    assert len(res_wl["out_pool"]) < len(res["out_pool"])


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

