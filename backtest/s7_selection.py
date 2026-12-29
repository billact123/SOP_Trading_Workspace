"""S7 季度研究。仅从已收盘日线计算，未取得场内资格的标的绝不生成正式建议。"""
from collections import Counter
from dataclasses import replace
import json

import yaml

from bot.tools import universe_screener as screen
from . import run_dir_b_us_alpha_expansion as engine
from .fetch_s7_supplement import CUTOFF, DAY, ROOT, SUPPLEMENT, TICKERS, checksum

CONFIG = ROOT / "bot/config/universe_34.yaml"
SIZE = 28
CAP = 35.0
LIMIT = 5


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load_data(base, directory=SUPPLEMENT, cut=None):
    """浅复制旧库，新增五股。物理截断测试允许尚未上市的文件为空。"""
    data = dict(base)
    meta = json.loads((SUPPLEMENT / "manifest.json").read_text(encoding="utf-8"))
    require(tuple(r["ticker"] for r in meta["items"]) == TICKERS and meta["as_of"] == CUTOFF,
            "补充库清单不符")
    calendar = data["SPYUSDT"].by_date
    for item in meta["items"]:
        ticker = item["ticker"]
        sym = ticker + "USDT"
        path = directory / f"us27y_{ticker}_1d.csv"
        require(sym not in base and item["csv"] == path.name, f"补充标的重复或文件名错误 {ticker}")
        if cut is None:
            require(checksum(path.read_bytes()) == item["sha256"], f"日线校验失败 {ticker}")
        bars = engine.cr.load_us_1d_csv(path)
        days = [r["date"] for r in bars]
        require(days == [d for d in calendar if item["start"] <= d <= (cut or CUTOFF)],
                f"交易日缺失或重复 {ticker}")
        if cut is None:
            require(len(days) == item["rows"] and days[-1] == item["end"] == CUTOFF, f"覆盖不足 {ticker}")
        if bars:
            data[sym] = engine.cr.build_clean_us_sym(sym, ticker, "stock", {"s7"}, bars)
    return data


def validated_bars(u):
    bars = [screen.Bar(r["ot"], r["ot"] + DAY - 1, r["date"], r["year"], r["open"],
                       r["high"], r["low"], r["close"], r["volume"]) for r in u.bars]
    require(screen._aligned_us_bars(bars, bars[-1].date_str), f"行情异常 {u.symbol}")
    return bars


class Panel:
    """仅缓存未排名的单股结果，持仓、名次和缓冲状态随每次回放重算。"""

    def __init__(self, data, *, full_history=False):
        self.data = data
        self.full_history = full_history
        self.stocks = {u.symbol: u for u in engine.ref.make_us_pools(data)[engine.PIT]}
        self.qqq = data["QQQUSDT"]
        self.spy = data["SPYUSDT"]
        config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["symbols"]
        self.current = {r["symbol"]: r for r in config if r["category"] != "etf_pos"}
        self.etfs = [r["symbol"] for r in config if r["category"] == "etf_pos"]
        require(len(self.current) == SIZE and len(self.etfs) == 6, "观察池规模不符")
        self.sectors = {}
        self.bars = {self.spy.symbol: validated_bars(self.spy)}
        for sym, u in self.stocks.items():
            explicit = self.current.get(sym, {}).get("sector", "")
            sector = screen.infer_sector(u.yahoo, "", explicit)
            require(sector != "其他" and sector == engine.cr.CUSTOM_8_SECTOR_MAP.get(sym, sector),
                    f"行业映射不一致 {sym}")
            self.sectors[sym] = sector
            self.bars[sym] = validated_bars(u)
        self.awareness = screen.load_awareness_config(SUPPLEMENT / "neutral.yaml")
        require(not self.awareness["themes"] and not self.awareness["stock_notes"]
                and self.awareness["max_quarterly_swaps"] == LIMIT
                and self.awareness["max_sector_weight_pct"] == CAP, "历史参数不一致")
        self.cache = {}
        self.ranks = {}

    def window(self, sym, stop):
        bars = self.bars[sym]
        return bars[:stop] if self.full_history else screen.us_screening_window(bars, stop)

    def snapshot(self, day, members, held):
        """按上日收盘截断。允许尚未上市或历史不足的池外股票，不容许停更股票悄悄消失。"""
        j = self.spy.by_date[day]
        spy = self.window(self.spy.symbol, j + 1)
        inside, outside = [], []
        for sym, u in self.stocks.items():
            is_in = sym in members
            i = u.by_date.get(day)
            if i is None or i < 209:
                require(not is_in and (i is not None or u.bars[0]["date"] > day),
                        f"选池行情不完整 {day} {sym}")
                continue
            key = day, sym, is_in
            if key not in self.cache:
                row = screen.evaluate_us_symbol(
                    sym, u.yahoo, u.yahoo, "stock_cand", self.sectors[sym], is_in, False,
                    self.window(sym, i + 1), spy, self.awareness)
                require(row is not None and row.last_date == day, f"单股体检失败 {sym} {day}")
                self.cache[key] = row
            (inside if is_in else outside).append(replace(self.cache[key], is_held=sym in held))
        require(len(inside) == len(members) and len(inside) + len(outside) >= 45,
                f"池内缺失或横截面不足 {day}")
        screen.apply_s7_cross_sectional_ranking(inside, outside)
        ranks = [(r.symbol, r.s7_rank, r.s7_quant_score, r.med_dollar_vol_126d_m, r.atr_pct_med126,
                  r.rs126_excess, r.smoothness_pct) for r in sorted(inside + outside, key=lambda r: r.s7_rank)]
        require(self.ranks.setdefault(day, ranks) == ranks, f"相同交易日量化排名漂移 {day}")
        return inside, outside


def seed(rows):
    selected = set()
    counts = Counter()
    for row in sorted(rows, key=lambda r: r.s7_rank):
        if (counts[row.sector] + 1) * 100 > SIZE * CAP:
            continue
        selected.add(row.symbol)
        counts[row.sector] += 1
        if len(selected) == SIZE:
            return selected
    raise ValueError("建池样本不足")


class Selection:
    """strict 保留场内硬门槛。conditional 仅研究量化达标者全部通过外部核验的情景。"""

    def __init__(self, panel, mode):
        require(mode in ("strict", "conditional"), "未知情景")
        self.panel = panel
        self.mode = mode
        self.members = set()
        self.events = []

    def __call__(self, effective, held):
        qqq = self.panel.qqq
        index = qqq.by_date[effective]
        require(index > 0 and held <= self.members, f"无法核对持仓或前日 {effective}")
        day = qqq.bars[index - 1]["date"]
        inside, outside = self.panel.snapshot(day, self.members, held)
        pending = [r for r in outside if r.verdict == screen.PENDING]
        swaps = []
        if not self.members:
            after = seed(outside)
        else:
            if self.mode == "strict":
                swaps = screen.build_us_swap_plan(inside, outside, LIMIT, CAP)
            else:
                swaps = screen._match_us_swaps(inside, pending, LIMIT, CAP, True, 20, 45)
            after = (self.members - {p["out_symbol"] for p in swaps}) | {p["in_symbol"] for p in swaps}
        sectors = Counter(self.panel.sectors[s] for s in after)
        require(len(after) == SIZE and held <= after and len(swaps) <= LIMIT
                and max(sectors.values()) * 100 <= CAP * SIZE, f"换池约束异常 {day}")
        self.events.append(dict(
            effective=effective, as_of=day, ranked=len(inside) + len(outside),
            held=sorted(held), before=sorted(self.members), after=sorted(after),
            pending=sorted(r.symbol for r in pending), sectors=dict(sectors), swaps=swaps,
            flagged={r.symbol: r.verdict for r in inside if r.verdict.startswith(("🔴", "🟡"))}))
        self.members = after
        return after


def replay(panel, mode, start, end=CUTOFF, **costs):
    selection = Selection(panel, mode)
    result = engine.us_run(panel.data, engine.PIT, engine.BASE_A1, start=start, end=end,
                           membership=selection, sector_map=panel.sectors, **costs)
    result["events"] = selection.events
    return result
