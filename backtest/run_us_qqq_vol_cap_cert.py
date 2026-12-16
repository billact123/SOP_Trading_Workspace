"""方向 1A 离线认证。直接复用课题三四池和课题一双腿，禁止联网或接入交易接口。"""
from __future__ import annotations

import csv
import json
import math
import random
import shutil
import sys
from bisect import bisect_left, bisect_right
from datetime import date, datetime, timezone
from itertools import product
from pathlib import Path
from uuid import uuid4

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import run_topic1_cross_asset_frontier as frontier
from run_topic3_us_macro_risk import Q4_NEW34_SYMS
import cleanroom_core as cr

Q4, CRASH, LEGACY, PIT = POOLS = ("Q4_NEW34", "CRASHED_50", "LEGACY_27Y", "PIT_TOP30_27Y")
START = {Q4: "2017-01-01", CRASH: "2017-01-01", LEGACY: "2000-01-01", PIT: "2000-01-01"}
END = "2026-12-31"
CUTS = ("2012-12-31", "2022-06-30")
GRID = list(product((15, 20, 30), (.20, .22, .25, .28, .30), (.35, .50, .60)))
MAIN = (20, .25, .50)
CASES = {"base": None, "main": MAIN, "low": (20, .22, .50), "high": (20, .28, .50)}
BOOT = dict(runs=5000, seed=20261213, block_days=30, horizon_days=1825)
MAX_LOSS_PP, MIN_WAIT_REDUCTION = .50, .10
PERIODS = {
    "科网崩盘": ("2000-01-01", "2002-12-31"),
    "全球金融危机": ("2008-01-01", "2008-12-31"),
    "疫情熔断": ("2020-02-01", "2020-04-30"),
    "加息熊市": ("2022-01-01", "2022-12-31"),
    "近年市场": ("2023-01-01", END),
}


def read_json(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def realized_vol(closes, win):
    """下标 i 是信号收盘日。第 i+1 日开盘由引擎读取，避免重复滞后。"""
    if win < 2:
        raise ValueError("样本标准差至少需要两条收益")
    rets = [b / a - 1 for a, b in zip(closes, closes[1:])]
    vol = [None] * len(closes)
    for i in range(win, len(closes)):
        xs = rets[i-win:i]
        mean = sum(xs) / win
        vol[i] = math.sqrt(sum((r - mean) ** 2 for r in xs) / (win - 1) * 252)
    return vol


def capped(raw, vol, target, floor):
    if raw > 0 and vol is not None and vol > target:
        return min(raw, max(floor, target / vol))
    return raw


class Market:
    def __init__(self, data):
        self.qqq = q = data["QQQUSDT"]
        self.reg, self.raw = cr.build_clean_us_macro(q, data["VIX"], vix_thr=28.)
        self.spy = cr.build_clean_spy_r63(data["SPYUSDT"])
        self.vol = {win: realized_vol(q.close, win) for win in (15, 20, 30)}
        q4 = [data[s] for s in Q4_NEW34_SYMS if s in data]

        def mix(tag):
            extra = [s for s in data.values() if tag in s.tags]
            return list({s.symbol: s for s in q4 + extra}.values())

        broad = [s for sym, s in data.items() if sym not in ("QQQUSDT", "SPYUSDT", "VIX")
                 and s.cat not in ("macro", "etf_pos", "etf_inv", "gold")]
        self.pools = {Q4: q4, CRASH: mix("crashed19"), LEGACY: mix("legacy2000"), PIT: broad}

    def shield(self, params):
        if params is None:
            return self.raw
        win, target, floor = params
        return {d: capped(raw, v, target, floor)
                for (d, raw), v in zip(self.raw.items(), self.vol[win], strict=True)}

    def run(self, pool, shield, *, start=None, h1=True, stress=None):
        cfg = cr.CleanUsCfg(code=pool, tilt_mode="RS_MILD", sector_scales=(1., .80, .60),
                            pit_mode="PIT_TOP30_DV_ANNUAL" if pool == PIT else "NONE",
                            dd_throttle=h1)
        args = (self.pools[pool], self.qqq, self.reg, shield, self.spy, cfg, start or START[pool], END)
        if stress is None:
            return cr.run_clean_us(*args)
        return measured_us(*args, *stress)


def metrics(r):
    """保留洁净室的年化分母，门禁用未四舍五入的路径指标。"""
    eq = np.asarray(r["_eq"])
    peak = np.maximum.accumulate(eq)
    dd = float(np.max((peak - eq) / peak)) * 100
    freq = 365.25 if "rebal_count" in r else 252
    cagr = float((eq[-1] / eq[0]) ** (freq / len(eq)) - 1) * 100
    keys = ("start_date", "end_date", "years", "ret_pct", "maxuw_bars", "maxuw_months",
            "sharpe", "trades", "trips", "rebal_count", "qqq_orders", "turnover", "qqq_fees")
    return {k: r[k] for k in keys if k in r} | dict(cagr_pct=cagr, maxdd_pct=dd,
                                                    calmar=cagr / dd if dd else 0.)


def sync(r, ref):
    for k in ("start_date", "end_date", "cagr_pct", "maxdd_pct", "maxuw_bars",
              "trades", "trips", "sharpe", "rebal_count"):
        if k in ref:
            assert r[k] == ref[k], (k, r[k], ref[k])


def measured_us(pool, qqq, regimes, sh_map, spy63, cfg, start, end, bps, deadband):
    """洁净室 run_clean_us 的 RS_MILD 专用计量副本，默认档逐日对照原函数。

    只给 QQQ 四种实际成交单独计费，卫星仍为 5bp。换手分母为上一收盘净值。
    """
    sec_dict = cr.CUSTOM_8_SECTOR_MAP
    eff_pool = pool
    fee = bps / 10000
    orders, trace = [], []

    def core_fee(amount, kind):
        orders.append((ds, kind, amount, amount / (eq_series[-1] if eq_series else 10000.)))
        return amount * fee

    dates = [b["date"] for b in qqq.bars if start <= b["date"] <= end]
    by = {s.symbol: s for s in eff_pool}

    cash = 10000.0
    core_qty = 0.0
    active = {}
    last_sig = {}
    pending = []
    peak = 10000.0
    latched = False
    trips = 0
    trades = 0
    eq_series, idle_series = [], []
    last_rebal_key, pit_allowed = -1, None

    def leg_fee(notional):
        return notional * cfg.fee_side

    for di, ds in enumerate(dates):
        qi = qqq.by_date[ds]
        qb = qqq.bars[qi]
        prev_ds = dates[di - 1] if di > 0 else None
        sh_frac = sh_map.get(prev_ds, 1.0) if prev_ds is not None else 1.0

        # PIT 选池更新（严格只使用 < si 的历史数据，零前瞻）
        if cfg.pit_mode == "PIT_TOP30_DV_ANNUAL" and qb["year"] != last_rebal_key:
            last_rebal_key = qb["year"]
            scored = []
            for us in eff_pool:
                si = us.by_date.get(ds)
                if si is not None and si >= 200:
                    dvs = sorted(us.close[k] * us.vol[k] for k in range(si - 126, si))
                    scored.append((dvs[63], us.symbol))
            pit_allowed = {sym for _, sym in sorted(scored, reverse=True)[:30]}

        # 1) 深熊或熔断清零 QQQ
        if (sh_frac <= 0.0 or latched) and core_qty > 0.0:
            sell_not = core_qty * qb["open"] * (1.0 - cfg.slip_side)
            cash += sell_not - core_fee(sell_not, "exit")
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
                tilt_scale = (1.75 / 1.50) if c["rs"] >= .30 else ((1.20 / 1.50) if c["rs"] < .10 else 1.)
                assert c["sig_ds"] < ds
                risk_usd = open_eq * cfg.risk_pct * risk_mult * sec_scale * tilt_scale
                raw_not = (risk_usd / sd) * ent
                cap_single = open_eq * 0.50
                cap_lev = max(0.0, open_eq * 1.0 - sat_not)
                target = min(raw_not, min(cap_single, cap_lev))
                if target < 50.0:
                    continue
                need = target + leg_fee(target)
                if cash < need and core_qty > 0.0:
                    deficit = need - cash
                    q_sell_px = qb["open"] * (1.0 - cfg.slip_side)
                    sq = min(core_qty, deficit / (q_sell_px * (1.0 - fee)))
                    if sq > 0.0:
                        s_not = sq * q_sell_px
                        cash += s_not - core_fee(s_not, "fund")
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0
                afford = cash / (1.0 + cfg.fee_side)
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
            if (cur_q <= 1e-6 and tgt >= deadband * open_eq2) or abs(diff) >= deadband * open_eq2:
                if diff > 0.0:
                    afford_q = cash / (1.0 + fee)
                    buy = min(diff, max(0.0, afford_q))
                    if buy >= 50.0:
                        core_qty += buy / (qb["open"] * (1.0 + cfg.slip_side))
                        cash -= (buy + core_fee(buy, "buy"))
                elif core_qty > 0.0:
                    sell = min(-diff, cur_q)
                    sq = min(core_qty, sell / qb["open"])
                    if sq > 0.0:
                        s_not = sq * qb["open"] * (1.0 - cfg.slip_side)
                        cash += s_not - core_fee(s_not, "sell")
                        core_qty -= sq
                        if core_qty < 1e-8:
                            core_qty = 0.0

        trace.append((sh_frac, core_cap, 0. if latched else eff_sh, core_qty * qb["open"]))

        # 5) 盘中硬止损
        closed = []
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
                cash += ex_not - leg_fee(ex_not)
                trades += 1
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

    summary = cr.summarize_curve(dates, eq_series)
    return dict(summary, trades=trades, trips=trips, _dates=dates, _eq=eq_series,
                _idle_frac=idle_series, _orders=orders, _trace=trace, qqq_orders=len(orders),
                turnover=sum(o[3] for o in orders), qqq_fees=sum(o[2] * fee for o in orders))


def points(market):
    return {case: {p: market.run(p, market.shield(params)) for p in POOLS}
            for case, params in CASES.items()}


def plateau_stats(rows):
    return dict(total=len(rows), passed=sum(r["passed"] for r in rows),
                pass_pct=100 * sum(r["passed"] for r in rows) / len(rows),
                significant=sum(r["significant"] for r in rows),
                no_loss_passed=sum(r["passed"] and r["worst_10y_delta_pp"] >= 0 for r in rows))


def plateau(market, refs):
    base = {p: metrics(r) for p, r in refs["base"].items()}
    rows = []
    known = {v: k for k, v in CASES.items()}
    for params in GRID:
        win, target, floor = params
        sh = market.shield(params)
        results = refs[known[params]] if params in known else {p: market.run(p, sh) for p in POOLS}
        m = {p: metrics(r) for p, r in results.items()}
        worst = min(m[p]["cagr_pct"] - base[p]["cagr_pct"] for p in (Q4, CRASH))
        wait = min(1 - m[p]["maxuw_bars"] / base[p]["maxuw_bars"] for p in (LEGACY, PIT))
        dd = min(base[p]["maxdd_pct"] - m[p]["maxdd_pct"] for p in (LEGACY, PIT))
        passed = worst >= -MAX_LOSS_PP and dd > 0 and wait > 0
        rows.append(dict(win=win, target_vol=target, floor_cap=floor, pools=m,
                         core=.22 <= target <= .28, worst_10y_delta_pp=worst,
                         min_wait_reduction=wait, min_dd_gain_pp=dd, passed=passed,
                         significant=passed and wait >= MIN_WAIT_REDUCTION))
    core = [r for r in rows if r["core"]]
    assert len(rows) == 45 and len(core) == 27
    return dict(base=base, rows=rows, all=plateau_stats(rows), core=plateau_stats(core))


def physical_cut(cut):
    """在临时目录逐行裁剪原 CSV，再从零生成指标与动态池。"""
    source = cr.DATA_US_27Y
    until = int(datetime.fromisoformat(cut).replace(tzinfo=timezone.utc).timestamp() * 1000) + 86400000
    dest = HERE / f".qqq_cut_{uuid4().hex}"
    dest.mkdir()
    try:
        meta = "meta_27y.json"
        shutil.copyfile(source / meta, dest / meta)
        names = {r["csv"] for r in json.loads((dest / meta).read_text(encoding="utf-8-sig"))["items"]}
        names.update(f"us27y_{s}_1d.csv" for s in ("CRWD", "PDD", "CCL", "RKT"))
        for name in sorted(names):
            assert Path(name).name == name
            with (source / name).open("rb") as src, (dest / name).open("wb") as dst:
                header = next(src)
                assert header.decode("utf-8-sig").startswith("open_time,")
                dst.write(header)
                for line in src:
                    if int(line.partition(b",")[0]) < until:
                        dst.write(line)
        data = cr.load_all_clean_us_data(dest, max_date_inclusive=cut)
        assert all(s.bars[-1]["date"] <= cut for s in data.values())
        return Market(data), len(names)
    finally:
        for file in dest.iterdir():
            file.unlink()
        dest.rmdir()


def truncation(market, refs):
    checks = {}
    for cut in CUTS:
        sub, files = physical_cut(cut)
        dates = [d for d in market.raw if d <= cut]
        assert list(sub.raw) == dates and dates[-1] == cut
        assert sub.reg == {d: market.reg[d] for d in dates}
        error = 0.
        for params in GRID:
            a, b = market.shield(params), sub.shield(params)
            error = max(error, max(abs(a[d] - b[d]) for d in dates))
        assert error == 0.
        paths = {}
        for case in ("base", "main"):
            for pool in POOLS:
                if START[pool] > cut:
                    continue
                full = refs[case][pool]
                small = sub.run(pool, sub.shield(CASES[case]))
                n = bisect_right(full["_dates"], cut)
                assert small["_dates"] == full["_dates"][:n] and n > 0
                err = max(abs(a-b) for a, b in zip(small["_eq"], full["_eq"][:n], strict=True))
                assert err == 0., (pool, cut, case, err)
                paths[f"{case}_{pool}"] = dict(days=n, max_abs_error=err)
        checks[cut] = dict(csv_files=files, signal_days=len(dates), shields=len(GRID),
                           shield_max_abs_error=error, paths=paths,
                           equity_max_abs_error=max(v["max_abs_error"] for v in paths.values()))
        del sub
    return checks


def yield_curve(r, rates):
    """按前一交易日闲置现金和当时可得的 IRX 折八成，跨周末按实际日数。"""
    ds, eq = r["_dates"], r["_eq"]
    curve = [eq[0]]
    rd = sorted(rates)
    for i, (prev, now) in enumerate(zip(ds, ds[1:])):
        k = bisect_right(rd, prev) - 1
        apr = max(0., rates[rd[k]]) * .8 if k >= 0 else 0.
        days = (date.fromisoformat(now) - date.fromisoformat(prev)).days
        curve.append(curve[-1] * (eq[i+1] / eq[i] + r["_idle_frac"][i] * apr * days / 365.25))
    return curve


def friction(market, refs):
    with (HERE / "data/tbill_etf/IRX_1d.csv").open(encoding="utf-8-sig") as f:
        rates = {row["Date"]: float(row["Close"]) / 100 for row in csv.DictReader(f)}
    rows, traces = [], {}
    for p, band, bps in product(POOLS, (.05, .08), (5, 10, 20)):
        scenarios = {}
        for case, params in CASES.items():
            r = market.run(p, market.shield(params), stress=(bps, band))
            if (bps, band) == (5, .05):
                for key in ("_eq", "_dates", "_idle_frac", "trades", "trips"):
                    assert r[key] == refs[case][p][key], (case, p, key)
                if case in ("base", "main"):
                    traces[p, case] = r
            m = metrics(r)
            curve = yield_curve(r, rates)
            y = cr.summarize_curve(r["_dates"], curve)
            m["with_yield"] = metrics(dict(y, _eq=curve))
            base = scenarios.get("base", m)
            m.update(extra_orders=m["qqq_orders"] - base["qqq_orders"],
                     extra_turnover=m["turnover"] - base["turnover"],
                     delta_pp=m["cagr_pct"] - base["cagr_pct"],
                     yield_delta_pp=m["with_yield"]["cagr_pct"] - base["with_yield"]["cagr_pct"])
            scenarios[case] = m
        rows.append(dict(pool=p, deadband=band, bps=bps, cases=scenarios))
    return dict(irx_start=min(rates), irx_end=max(rates), rows=rows), traces


def crises(market, traces):
    rows = []
    for p in POOLS:
        base, main = traces[p, "base"], traces[p, "main"]
        ds = main["_dates"]
        for name, (start, end) in PERIODS.items():
            if start < START[p]:
                continue
            lo, hi = bisect_left(ds, start), bisect_right(ds, end)
            daily = []
            for i in range(lo, hi):
                prev = ds[i-1] if i else None
                vol = market.vol[20][market.qqq.by_date[prev]] if prev else None
                raw = base["_trace"][i][0]
                sh, cap, eff, notional = main["_trace"][i]
                assert sh == capped(raw, vol, .25, .50)
                active = sh < min(raw, cap) and eff == sh
                daily.append([ds[i], prev, vol, raw, sh, cap, eff, active,
                              base["_trace"][i][3], notional, base["_eq"][i], main["_eq"][i]])
            def stats(r):
                # 纳入区间第一天的涨跌，首个回测日从初始现金开始。
                before = r["_eq"][lo-1] if lo else 10000.
                s = cr.summarize_curve([ds[lo-1] if lo else start] + ds[lo:hi], [before] + r["_eq"][lo:hi])
                return {k: s[k] for k in ("ret_pct", "maxdd_pct", "maxuw_months", "maxuw_bars")}

            active_days = sum(d[7] for d in daily)
            rows.append(dict(pool=p, period=name, start=ds[lo], end=ds[hi-1], days=hi-lo,
                             base=stats(base), main=stats(main), raw_cap_days=sum(d[4] < d[3] for d in daily),
                             active_days=active_days, active_pct=100 * active_days / (hi-lo), daily=daily))
    return dict(columns=["date", "signal_date", "ann_vol", "raw_sh", "shield_frac", "main_h1_cap",
                         "effective_cap", "binding", "base_qqq_open_value", "main_qqq_open_value",
                         "base_close_equity", "main_close_equity"], rows=rows)


def crypto_legs(master):
    def ms(year):
        return int(datetime(year, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)

    segments = {}
    for oos, symbols in ((True, cr.OOS6), (False, cr.CORE6)):
        folder, prefix = (cr.DATA_CRYPTO_AUDIT, "oos18") if oos else (cr.DATA_CRYPTO_4H, "crypto")
        bars = {s: cr.load_crypto_4h_csv(folder / f"{prefix}_{s}_4h.csv") for s in symbols}
        funding = {s: cr.load_funding_csv(cr.DATA_CRYPTO_AUDIT / f"funding_{s}.csv") for s in symbols}
        btc = bars["BTCUSDT"]
        daily = cr.agg_utc_1d(btc)
        coins = {40: {s: cr.CleanCoinData(s, b, daily, 40) for s, b in bars.items()}}
        atr = cr.build_clean_btc_atrp_map(btc)
        start, end = (2018, 2021) if oos else (2021, 2027)
        code = "CR_A96_OOS18_20BP" if oos else "CR_A96_MAIN_20BP"
        # e373fd1 归档时尚无 ADA、XRP 资金费。保留当时口径，另做补齐后的配对复算。
        archived = {s: ([], []) if s in ("ADAUSDT", "XRPUSDT") else v for s, v in funding.items()}
        for h1 in (True, False):
            cfg = cr.CleanCryptoCfg(code=code, risk_pct=.0143, fee_side=.0005, sl_slip=.002,
                                    dd_throttle=h1, btc_atr_high_thr=.06, btc_vol_risk_mult=.70,
                                    short_risk_mult=.85, dc_be_r=0.)
            r = cr.run_clean_crypto(coins, atr, archived, ms(start), ms(end), cfg)
            if h1:
                sync(r, master["crypto"][code])
            segments[oos, h1] = r
            if oos:
                segments["updated", h1] = cr.run_clean_crypto(coins, atr, funding, ms(start), ms(end), cfg)
    legs = {}
    for h1 in (True, False):
        main = segments[False, h1]
        legs["5.9Y", h1] = main["_dates"], main["_eq"], main["_free_frac"]
        legs["8.9Y", h1] = cr.clean_splice_crypto(segments[True, h1], main)
        legs["8.9Y_updated", h1] = cr.clean_splice_crypto(segments["updated", h1], main)
    names = {True: "oos", False: "main", "updated": "updated"}
    return legs, {f"{names[oos]}_h1_{int(h)}":
                  {k: r[k] for k in ("start_date", "end_date", "cagr_pct", "maxdd_pct", "trades", "trips")}
                  for (oos, h), r in segments.items()}


def coupled(paired, runs, seed, block_days, horizon_days):
    """课题一的双腿算法，沿路径编号向量化。另存未舍入分位数和路径卡尔玛、夏普。"""
    raw = np.asarray([v for _, v in paired], dtype=float)
    assert len(raw) >= block_days and raw.shape[1] == 2 and np.isfinite(raw).all()
    rng = random.Random(seed)
    blocks = math.ceil(horizon_days / block_days)
    # 与课题一完全相同的随机数顺序和右开上界。
    starts = np.array([[rng.randrange(max(1, len(raw) - block_days)) for _ in range(blocks)]
                       for _ in range(runs)]).T.copy()
    nav = np.ones((runs, 2))
    peak = nav.copy()
    value = nav * [.65, .35]
    total = np.ones(runs)
    high = total.copy()
    worst = np.zeros(runs)
    trip = np.zeros_like(nav, dtype=bool)
    sums, squares = np.zeros(runs), np.zeros(runs)
    count = 0
    for t in range(horizon_days):
        dd = (peak - nav) / peak
        mult = np.where(dd >= [.22, .28], .35, np.where(dd >= [.15, .18], .65, 1.))
        idx = starts[t // block_days] + t % block_days
        gross = np.maximum(.01, 1. + raw[idx] * mult)
        nav *= gross
        peak = np.maximum(peak, nav)
        trip |= (peak - nav) / peak * 100 >= [35., 40.]
        value *= gross
        before = value[:, 0] + value[:, 1]
        reb = np.flatnonzero(np.abs(value[:, 1] / before - .35) >= .08)
        if len(reb):
            diff = value[reb, 1] - before[reb] * .35
            amt = np.minimum(np.abs(diff), before[reb] * .15)
            net = amt - amt * .0005
            value[reb, 0] += np.where(diff > 0, net, -amt)
            value[reb, 1] += np.where(diff > 0, -amt, net)
            count += len(reb)
        prev, total = total, value[:, 0] + value[:, 1]
        ret = total / prev - 1.
        sums += ret
        squares += ret ** 2
        high = np.maximum(high, total)
        worst = np.maximum(worst, (high - total) / high)
    cg = (total ** (365.25 / horizon_days) - 1.) * 100
    sd = np.sqrt(np.maximum(0., (squares - sums**2 / horizon_days) / (horizon_days - 1)))
    sharpe = np.divide(sums / horizon_days * math.sqrt(365.25), sd,
                       out=np.zeros_like(sd), where=sd > 1e-12)
    calmar = np.divide(cg, worst * 100, out=np.zeros_like(cg), where=worst > 0)

    def quantile(x, p=.50):
        return float(np.sort(x)[int(p * runs)])

    return dict(runs=runs, first=paired[0][0], last=paired[-1][0], sample_days=len(raw),
                med_cagr_pct=quantile(cg), med_calmar=quantile(calmar), med_sharpe=quantile(sharpe),
                p50_dd_pct=quantile(worst * 100), p95_dd_pct=quantile(worst * 100, .95),
                p99_dd_pct=quantile(worst * 100, .99), avg_rebals_5y=count / runs,
                us_trip_35_pct=float(trip[:, 0].mean() * 100),
                cr_trip_40_pct=float(trip[:, 1].mean() * 100),
                any_trip_count=int(trip.any(axis=1).sum()),
                any_trip_pct=float(trip.any(axis=1).mean() * 100))


def joint(market, master):
    crypto, info = crypto_legs(master)
    rows = []
    for p in (Q4, PIT):
        us = {(case, h1): market.run(p, market.shield(CASES[case]), start=START[Q4], h1=h1)
              for case, h1 in product(("base", "main"), (True, False))}
        code = "Q4" if p == Q4 else "PIT30"
        sync(us["base", True], master["us"][f"US_A96_{code}_10Y"])
        for period, start in (("5.9Y", "2021-01-01"), ("8.9Y", "2018-01-01"),
                              ("8.9Y_updated", "2018-01-01")):
            cases = {}
            for case in ("base", "main"):
                def combine(h1):
                    u = us[case, h1]
                    ds, eq, free = crypto[period, h1]
                    legs = [dict(name="us", weight=.65, dates=u["_dates"], eq=u["_eq"], idle=u["_idle_frac"]),
                            dict(name="cr", weight=.35, dates=ds, eq=eq, idle=free)]
                    return frontier.run_multi_asset_portfolio(legs, start,
                                                              rebalance_mode="BAND" if h1 else "NONE")
                history = combine(True)
                if case == "base" and period != "8.9Y_updated":
                    n = period[0]
                    sync(history, master[f"joint_{n}y"][f"J{n}_A96_{code}_NOYIELD"])
                paired = combine(False)["_paired"]
                if case == "base":
                    dates = [d for d, _ in paired]
                else:
                    assert dates == [d for d, _ in paired]
                cases[case] = dict(history=metrics(history), bootstrap=coupled(paired, **BOOT),
                                   no_h1_us_trips=us[case, False]["trips"])
            rows.append(dict(pool=Q4 if p == Q4 else "PIT_TOP30", period=period, **cases))
    return dict(crypto=info, settings=BOOT, rows=rows)


def decision(out):
    grid = out["plateau"]
    core = grid["core"]
    main = next(r for r in grid["rows"] if (r["win"], r["target_vol"], r["floor_cap"]) == MAIN)
    pressure = [r for r in out["friction"]["rows"] if r["deadband"] == .05 and r["bps"] > 5]
    failures = []
    for r in out["joint"]["rows"]:
        if r["period"] == "8.9Y_updated":
            continue
        for section, key, direction in (("history", "calmar", 1), ("bootstrap", "med_calmar", 1),
                                        ("bootstrap", "p95_dd_pct", -1), ("bootstrap", "p99_dd_pct", -1),
                                        ("bootstrap", "any_trip_pct", -1)):
            delta = r["main"][section][key] - r["base"][section][key]
            if delta * direction < 0:
                failures.append(dict(pool=r["pool"], period=r["period"], metric=key, delta=delta))
    gates = dict(
        zero_lookahead=all(v["shield_max_abs_error"] == v["equity_max_abs_error"] == 0.
                           for v in out["cuts"].values()),
        plateau=core["passed"] == core["total"] and main["significant"],
        friction=all(r["cases"]["main"]["delta_pp"] >= 0 for r in pressure),
        joint=not failures)
    return dict(gates=gates, joint_failures=failures, verdict="Go" if all(gates.values()) else "No-Go")


def main():
    master = read_json("results_deployed_a96ebae_master.json")
    market = Market(cr.load_all_clean_us_data())
    refs = points(market)
    counts = {p: len(market.pools[p]) for p in POOLS}
    assert list(counts.values()) == [34, 50, 50, 99]
    topic3 = read_json("results_topic3_us_macro_risk.json")["exp2_dynamic_risk"][0]
    for p, key, old in zip(POOLS, ("Q4_10Y", "TRUE_CRASH_Q4_10Y", "HYB27_Q4_27Y", "PIT30_27Y"),
                           ("q4_10y", "crash_10y", "hyb_27y", "pit_27y"), strict=True):
        sync(refs["base"][p], master["us"]["US_A96_" + key])
        sync(refs["main"][p], topic3[old])
    print("baseline_sync=OK", counts, flush=True)
    out = dict(pool_counts=counts, cases=CASES, baseline="a96ebae",
               max_loss_pp=MAX_LOSS_PP, min_wait_reduction=MIN_WAIT_REDUCTION)
    out["cuts"] = truncation(market, refs)
    print("cuts=OK", CUTS, flush=True)
    out["plateau"] = plateau(market, refs)
    print("grid", out["plateau"]["all"], out["plateau"]["core"], flush=True)
    out["friction"], traces = friction(market, refs)
    out["crises"] = crises(market, traces)
    print("friction_and_crises=OK", len(out["friction"]["rows"]), len(out["crises"]["rows"]), flush=True)
    out["joint"] = joint(market, master)
    out["decision"] = decision(out)
    path = HERE / "results_us_qqq_vol_cap_cert.json"
    path.write_text(json.dumps(out, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
    print("bootstrap=OK", BOOT)
    print("gates", out["decision"]["gates"], out["decision"]["verdict"])


if __name__ == "__main__":
    main()
