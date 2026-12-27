"""第一阶段验收：真实物理截断与独立基线，加上可控的边界场景。"""
import math
from dataclasses import replace
from types import SimpleNamespace as NS

import numpy as np
import pytest

if __package__:
    from . import chan_complement_engine as e, chan_complement_gates as h
else:
    import chan_complement_engine as e
    import chan_complement_gates as h

d, cr, prev = e.d, e.cr, e.prev
C = e.CENTERS


@pytest.fixture(scope="module")
def study():
    return prev.Study()


@pytest.fixture(scope="module")
def reference():
    bundle = e.ref.load_crypto_bundle()
    return {key: cr.run_clean_crypto(
        bundle["coins_" + key], bundle["btc_atrp_" + key],
        {} if oos else bundle["funding_main"], d.ms(e.WINDOWS[name][0]),
        d.ms("2021-01-01" if oos else "2027-01-01"), d.crypto_cfg(oos))
        for key, name, oos in (("main", e.CORE, False), ("oos", e.OOS, True))}


@pytest.mark.parametrize("m", e.BASELINES, ids=lambda m: m.code)
@pytest.mark.parametrize("key", [*e.WINDOWS, *e.JOINT_WINDOWS])
def test_exact(study, reference, m, key):
    if key in e.ref.US_POOLS:
        a, b = study.reference_us(key, m), e.us_run(study.data, key, m)
    elif key in (e.CORE, e.OOS):
        a = reference["main" if key == e.CORE else "oos"]
        b = e.crypto_run(study.bundle, m, oos=key == e.OOS)
    else:
        label, term = key.split("_")
        start = e.g.TERMS[term]
        u = study.reference_us(e.g.POOLS[label], m, start, prev.CR_END)
        c = reference["main"]
        if term == "89":
            c = d.splice(reference["oos"], c)
        a = cr.run_clean_joint(u["_dates"], u["_eq"], u["_idle_frac"],
                               c["_dates"], c["_eq"], c["_free_frac"], start)
        b = e.account(study.data, study.bundle, m, key)["joint"]
    prev.check_exact(b, a)
    assert max(abs(x-y) for x, y in zip(a["_eq"], b["_eq"], strict=True)) == 0.
    if key in e.WINDOWS:
        assert not b["interventions"]
        assert prev.winner_check(b, b)["loss"] == pytest.approx(0., abs=1e-12)


def prefix(full, part, last, crypto):
    axis, nav = ("_times", "_4h_eq") if crypto else ("_dates", "_eq")
    cutoff = last - d.H4 + 1 if crypto else last
    times = [t for t in full[axis] if t <= cutoff]
    n = len(times)
    assert 0 < n < len(full[axis]) and times == part[axis]
    assert full[nav][:n] == part[nav]
    if crypto:
        daily = {e.datetime.fromtimestamp(t / 1000, e.timezone.utc).date().isoformat(): v
                 for t, v in zip(times, full[nav])}
        assert list(daily.values()) == part["_eq"] and list(daily) == part["_dates"]
    else:
        assert full["_idle_frac"][:n] == part["_idle_frac"]
    a, b = full["_journal"], part["_journal"]
    assert b.states == a.states[:n] and len(b.states) == n
    assert b.pending == list(a.states[n-1][-4])
    assert (b.last_native, b.last_comp) == a.states[n-1][-3:-1]
    assert b.flows == [x for x in a.flows if x[0] <= last]
    assert b.extra_changes == [x for x in a.extra_changes if x[0] <= last]
    assert b.conflicts == [x for x in a.conflicts if x[0] <= cutoff]
    assert b.core_orders == [x for x in a.core_orders if x[0] <= cutoff]
    assert b.open_audit == [x for x in a.open_audit if x[0] <= cutoff]
    assert b.signals == [x for x in a.signals if x.time <= cutoff]
    assert b.orders == [x for x in a.orders if x["time"] <= cutoff]
    assert b.exits == [x for x in a.exits if x["time"] <= last]
    assert b.lives == [x for x in a.lives if x["end"] <= last]
    assert any(x[-1] for x in b.states) and any(x[-4] for x in b.states)
    assert b.extra_changes and b.flows and b.orders
    for s, frames in full["_frames"].items():
        assert part["_frames"].get(s, ()) == tuple(x for x in frames if x.snap.bar.timestamp <= last)


@pytest.mark.parametrize("cut", ["2012-12-31", "2022-06-30"])
def test_us_physical_cut(study, cut):
    data = e.load_us(cut)
    assert all(max(u.by_date) <= cut for u in data.values())
    for m in (C[e.A], e.Model(a=e.Bear(), c=e.Overhead(e.C3))):
        full, part = (e.us_run(x, e.PIT, m, trace=True) for x in (study.data, data))
        prefix(full, part, cut, False)
        log = part["_journal"]
        for _, cash, native, comp, core in log.open_audit:
            assert cash >= 0 and (native + comp + core) / (native + comp + core + cash) <= 1.
        assert all(x["actual_risk_pct"] <= .0175 * x["throttle"] for x in log.orders)
        assert all(s[1] >= 0 and 0 <= idle <= 1 for s, idle in zip(log.states, part["_idle_frac"]))


@pytest.mark.parametrize("cut", ["2023-06-30 23:59", "2024-12-31 23:59", "2024-06-15 12:00"])
def test_crypto_physical_cut(study, cut):
    limit = d.ms(cut) + (59999 if cut.endswith("23:59") else 0)
    bundle = e.load_crypto(cut)
    for sym, cd in bundle["coins_main"][40].items():
        full = study.bundle["coins_main"][40][sym]
        assert cd.b4h == [b for b in full.b4h if b.close_ms <= limit]
        assert cd.day_adx14 == full.day_adx14[:len(cd.b4h)]
        assert list(zip(*bundle["funding_main"][sym])) == [
            p for p in zip(*study.bundle["funding_main"][sym]) if p[0] <= limit]
        if cut.endswith("12:00"):
            assert cd.b4h[-1].close_ms == limit - 1 and cd.b1d[-1].date_str == "2024-06-14"
    full, part = (e.crypto_run(x, C[e.B], trace=True) for x in (study.bundle, bundle))
    prefix(full, part, limit, True)
    log = part["_journal"]
    assert log.last_comp and log.last_native and log.conflicts
    assert all(amount <= cash * .714 and used <= cash * 3 and n <= 3 and k <= 2
               for _, cash, amount, used, n, k in log.open_audit)
    assert all(x["actual_risk_pct"] <= .0143 * x["throttle"] for x in log.orders)
    flows = h.daily_flows(part)
    assert len(flows["rows"]) == len(part["_dates"]) and math.isfinite(flows["correlation"])
    for life in log.lives:
        if life["source"] == e.CHOP:
            pnl = math.fsum(v for _, sym, start, _, label, v in log.flows
                            if (sym, start, label) == (life["sym"], life["start"], "ADX_LT_25"))
            assert pnl == pytest.approx(life["net"])


def test_real_c3_and_fixed_qty(study):
    m = C[e.C3]
    fixed, = e.controls(m)
    base, control, trial = (e.us_run(study.data, e.PIT, x) for x in (e.BASE_A1, fixed, m))
    row = e.attribution(base, control, trial)
    assert row["overhead_branch_count"] > 0 and row["support_sl_branch_count"] > 0
    assert row["count"] == row["overhead_branch_count"] + row["support_sl_branch_count"]
    assert row["filtered_counterfactual_pnl_delta"] != 0
    assert abs(sum(row[k] for k in ("gap_reject_pnl_delta", "early_stop_pnl_delta",
                                     "sizing_pnl_delta", "path_residual_delta"))
               - (trial["_eq"][-1] - base["_eq"][-1])) < 1e-6
    assert all(o.fixed_qty == (o.branch == "support") for o in control["_journal"].signals)
    assert set(h.crisis_deltas(base, trial)) == set(e.ref.US_CRISIS_WINDOWS)


@pytest.mark.parametrize("key", h.SHORT)
def test_raw_coupled_real(study, key):
    base = e.account(study.data, study.bundle, e.BASE_A1, key, raw=True)
    trial = e.account(study.data, study.bundle, C[e.B], key, raw=True)
    row = h.coupled_calmar(base, trial)
    assert row["runs"] == 5000 and row["days"] == 2159 and row["invalid_zero_mdd_count"] == 0
    assert 0 < row["p_calmar_win"] < 1
    trial["joint"]["_paired"].pop()
    with pytest.raises(ValueError):
        h.coupled_calmar(base, trial)
    base["us"]["_cfg"].dd_throttle = True
    with pytest.raises(ValueError):
        h.coupled_calmar(base, base)


def snap(t=0, close=100., side=1, zg=120., zd=100., both=True):
    f1 = NS(price=92.)
    f2 = NS(price=99.)
    return NS(bar=NS(timestamp=t, close=close, open=close, low=close-1, high=close+1),
              zhongshu=NS(zd=zd, zg=zg), one_buy=NS(direction=side, f1=f1),
              two_buy=NS(direction=side, f2=f2) if both else None)


def fake_us(monkeypatch, regimes, *, missing=(), native_days=(), low=None, high=None, cfg=None,
            m=C[e.A], count=1):
    days = [f"t{i:03d}" for i in range(len(regimes))]
    reg = dict(zip(days, regimes))
    shares = {t: {-1: 0., 1: .5, 2: 1.}[v] for t, v in reg.items()}
    q = NS(by_date={t: i for i, t in enumerate(days)},
           bars=[dict(open=100., close=100., year=2020) for t in days])
    assets = []
    for j in range(count):
        u = NS(symbol=f"S{j}", cat="stock", by_date={}, bars=[None]*200, frames=[None]*200,
               atr14=[2.5]*(200+len(days)))
        for i, t in enumerate(days):
            if i in missing:
                continue
            u.by_date[t] = len(u.bars)
            s = snap(t)
            s.bar.low = (low or {}).get(i, 99.)
            s.bar.high = (high or {}).get(i, 101.)
            if i != 1:
                s.one_buy = s.two_buy = None
            u.bars.append(vars(s.bar))
            u.frames.append(NS(snap=s))
        assets.append(u)

    def native(u, i, ds, *args):
        if days.index(ds) in native_days:
            return d.Signal(u.symbol, ds, 1, 2.5, 95., (0,), .33)

    monkeypatch.setattr(e.ref, "make_us_pools", lambda data: {e.Q4: assets[::-1]})
    monkeypatch.setattr(cr, "build_clean_us_macro", lambda *args: (reg, shares))
    monkeypatch.setattr(cr, "build_clean_spy_r63", lambda *args: {})
    monkeypatch.setattr(e, "structures", lambda u, m: u.frames)
    monkeypatch.setattr(d, "us_signal", native)
    return e.us_run(dict(QQQUSDT=q, VIX=None, SPYUSDT=None), m=m, cfg=cfg, trace=True,
                    start=days[1], end=days[-1])


def test_core_cash_and_warning_sequence(monkeypatch):
    # 第 0 日提供前收盘状态；第 1 日发信号，第 2 日开盘执行。
    r = fake_us(monkeypatch, [1]*7, count=3)
    log = r["_journal"]
    assert [x["sym"] for x in log.orders] == ["S0", "S1"]
    assert len(log.core_orders) == 1 and log.core_orders[0][1] > 0
    assert all(cash >= 0 and core > 4900 for _, cash, _, _, core in log.open_audit)
    assert log.open_audit[1][3] > 3500
    assert all(p.tranches[0].trail_mult == 0 and p.tranches[0].cur_sl == p.origin["init_sl"]
               for p in r["_active"].values())
    assert e.core_delta(10000, 0, 4000, 5000, .5) == 0
    assert e.core_delta(10000, 0, 4000, 5000, 1.) == 1000
    assert e.core_delta(10000, 0, 2000, 6000, .5) == -1000
    assert e.core_delta(10000, 0, 0, 5499, .5) == 0
    assert e.core_delta(10000, 0, 0, 50, 0.) == -50
    assert e.affordable(1234.567, .0005) * 1.0005 <= 1234.567 + 1e-12


def test_us_double_scope_conflict_and_latch(monkeypatch):
    for reg in ([2, 1, 1], [1, 2, 1]):
        assert not fake_us(monkeypatch, reg)["_journal"].orders
    bear = e.Model(a=e.Bear(scope="BEAR_ONLY"))
    assert not fake_us(monkeypatch, [1]*3, m=bear)["_journal"].orders
    held = fake_us(monkeypatch, [-1, -1, 2, 2], m=bear, native_days=(2,))
    assert held["_active"]["S0"].source == e.BEAR and held["comp_blocked_native_count"] == 1
    first = fake_us(monkeypatch, [1]*4, native_days=(1,), low={2: 85.})
    assert [o["source"] for o in first["_journal"].orders] == [e.NATIVE]
    assert not first["_journal"].exits
    tripped = fake_us(monkeypatch, [1]*5, cfg=d.us_cfg(breaker_dd=.00001))
    assert tripped["trips"] == 1 and not tripped["_journal"].orders
    assert tripped["_journal"].core_orders[-1][1] < 0


def test_native_can_finance_but_cannot_displace_existing_comp(monkeypatch):
    r = fake_us(monkeypatch, [1]*5, count=5, native_days=(2,))
    log = r["_journal"]
    assert r["comp_resized_native_count"] == 1 and r["comp_blocked_native_count"] == 3
    assert [o["source"] for o in log.orders] == [e.BEAR, e.BEAR, e.NATIVE, e.NATIVE]
    assert all(x[0] == "t003" for x in log.core_orders if x[1] < 0)
    assert sum(p.source == e.BEAR for p in r["_active"].values()) == 2


def test_filter_counterfactual_is_not_gap_reject(monkeypatch):
    base, fixed, trial = (fake_us(monkeypatch, [1]*5, native_days=(1,), low={3: 90.}, m=m)
                          for m in (e.BASE_A1, *e.controls(C[e.C3]), C[e.C3]))
    row = e.attribution(base, fixed, trial)
    assert row["count"] == row["overhead_branch_count"] == 1
    assert row["filtered_counterfactual_pnl_delta"] == -base["_journal"].lives[0]["net"]
    assert row["gap_reject_pnl_delta"] == 0 and row["path_residual_delta"] == row["total_delta"]


@pytest.mark.parametrize("lo,hi,reason", [(90, 115, "SL_HIT"), (99, 115, "TP"), (99, 101, "TIME_STOP")])
def test_day20_valid_bars(monkeypatch, lo, hi, reason):
    r = fake_us(monkeypatch, [1]*24, missing=(12,), low={22: lo}, high={22: hi})
    life, = r["_journal"].lives
    assert (life["start"], life["end"], life["hold_bars"]) == ("t002", "t022", 20)
    assert life["exit_reason"] == reason
    x, = r["_journal"].exits
    assert x["fees"] > 0 and x["ex"] == {"SL_HIT": 96.25, "TP": 110., "TIME_STOP": 100.}[reason] * .9995
    assert h.daily_flows(r)["net"] == pytest.approx(x["net"])


def test_us_entry_bar_and_partial_horizon(monkeypatch):
    r = fake_us(monkeypatch, [1]*4, low={2: 90.}, high={2: 120.})
    life, = r["_journal"].lives
    assert life["hold_bars"] == 1 and life["exit_reason"] == "SL_HIT"
    r = fake_us(monkeypatch, [1]*6)
    assert not r["_journal"].lives and r["_active"]["S0"].hold_bars == 4
    r = fake_us(monkeypatch, [1]*2)
    assert len(r["_journal"].pending) == 1 and not r["_journal"].orders


def test_us_signal_guardrails_and_priority():
    u = NS(symbol="S", cat="etf_pos", atr14=[2.5]*201)
    s = snap()
    o = e.comp_signal(u, 200, s, e.Bear(), 1)
    assert o.confirm_fractal is s.two_buy.f2 and o.sl == 96.25
    s.two_buy = None
    one = e.comp_signal(u, 200, s, e.Bear(), -1)
    assert one.confirm_fractal is s.one_buy.f1 and one.sl == 90.75
    assert not e.comp_signal(u, 199, s, e.Bear(), -1)
    for sym, cat, atr in (("QQQUSDT", "etf_pos", 3.), ("S", "etf_inv", 3.), ("S", "stock", 2.4999)):
        u.symbol, u.cat, u.atr14[200] = sym, cat, atr
        assert not e.comp_signal(u, 200, s, e.Bear(), 1)
    assert e.native_signal(o, s, e.Overhead(e.C3)) is o
    assert e.target_price(replace(o, signal_bar_zs=NS(zg=102., zd=101.75)), 100., 2.) == 107.5
    for price in (95., 97., 110.):
        assert prev.size(o, price, 100., 10000., 50.) == 0.


def test_c_branches_and_qty():
    native = d.Signal("S", "t", 1, 4., 90., (0,), .4)
    c = e.Overhead(e.C3)
    for mode, w in (("FILTER", 0.), ("TILT50", .5)):
        o = e.native_signal(native, snap(zg=100.), replace(c, mode=mode, fixed_qty=True))
        assert o.mult == w and o.sl == 90. and o.branch == "overhead" and not o.fixed_qty
    assert e.native_signal(native, snap(zg=92.), c).branch == ""
    f, x = [e.native_signal(native, snap(zg=98.), replace(c, fixed_qty=flag)) for flag in (True, False)]
    assert f.sl == x.sl == 96. and f.mult == x.mult == 1.
    assert prev.size(f, 100., 100., 5000., 50.) == 1000.
    assert prev.size(x, 100., 100., 5000., 50.) == 2500.
    assert e.native_signal(native, snap(zg=101.), e.Overhead(e.C1, pad=-.5)).mult == 1.
    assert e.native_signal(native, snap(zg=101.), e.Overhead(e.C2)).mult == .5
    assert [m.c.fixed_scale for m in e.controls(C[e.C2])] == [.75, .85, .95, 1.]


def coin(symbol="X", start="2024-06-12 20:00", n=3, side=1):
    bars, frames = [], []
    for i in range(n):
        t = d.ms(start) + i*d.H4
        dt = e.datetime.fromtimestamp(t/1000, e.timezone.utc)
        b = cr.CrBar4H(t, t+d.H4-1, 100., 101., 99., 100., 10., int(dt.strftime("%Y%m%d")),
                       dt.date().isoformat(), dt.weekday() >= 5)
        bars.append(b)
        s = snap(b.close_ms, side=side)
        s.zhongshu = None
        frames.append(NS(snap=s))
    return NS(sym=symbol, b4h=bars, idx4h={b.open_ms: i for i, b in enumerate(bars)},
              frames=frames, atr14=[2.5]*n, day_adx14=[24.]*n)


def fake_crypto(monkeypatch, *coins, native=None, rates=None, vol=0., cfg=None):
    b = dict(coins_main={40: {x.sym: x for x in coins}}, funding_main=rates or {},
             btc_atrp_main={bar.utc_key: vol for x in coins for bar in x.b4h})
    monkeypatch.setattr(e, "structures", lambda cd, m: cd.frames)
    monkeypatch.setattr(d, "crypto_signal", native or (lambda *args: None))
    return e.crypto_run(b, C[e.B], trace=True, cfg=cfg)


@pytest.mark.parametrize("adx", [25., 26., math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("index", [0, 1])
def test_adx_utc_recheck(monkeypatch, adx, index):
    cd = coin(n=2)
    cd.day_adx14[index] = adx
    log = fake_crypto(monkeypatch, cd)["_journal"]
    assert not log.orders and not log.last_comp
    assert any(x.time == cd.b4h[0].open_ms for x in log.signals) == (index == 1)


@pytest.mark.parametrize("start", ["2024-06-14 20:00", "2024-06-16 20:00"])
def test_weekend_either_bar(monkeypatch, start):
    log = fake_crypto(monkeypatch, coin(start=start, n=2))["_journal"]
    assert not log.orders and not log.last_comp


def test_dc_priority_cooldowns_and_rejections(monkeypatch):
    def native(cd, i, *_):
        if (i == 0 and cd.sym in ("Z", "Y")) or (i == 1 and cd.sym == "A"):
            return d.Signal(cd.sym, cd.b4h[i].open_ms, 1, 2.5, 95., (0,), -1., "DC")

    coins = [coin(s) for s in "ABYZ"]
    coins[0].b4h[1].low = 94.
    log = fake_crypto(monkeypatch, *coins, native=native)["_journal"]
    assert [(x["sym"], x["source"]) for x in log.orders] == [
        ("Y", e.NATIVE), ("Z", e.NATIVE), ("A", e.CHOP), ("A", e.NATIVE)]
    assert log.last_native == {"Y": 0, "Z": 0, "A": 1} and log.last_comp == {"A": 1}
    assert [o.sym for o in log.states[0][-4]] == ["Y", "Z", "A", "B"]
    assert len([o for o in log.signals if o.sym == "B"]) == 3
    cd = coin(n=7, start="2024-06-10 00:00")
    cd.b4h[1].open = 94.
    cd.b4h[2].low = 94.
    log = fake_crypto(monkeypatch, cd)["_journal"]
    assert log.rejected[0][-1] == "gap_through"
    assert log.last_comp == {"X": 2} and not log.last_native
    assert [x.time for x in log.signals] == [cd.b4h[i].open_ms for i in (0, 1, 6)]


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("reason", ["SL_HIT", "TP", "TIME_STOP"])
def test_crypto_48_and_funding(monkeypatch, reason, side):
    cd = coin(n=49, side=side, start="2024-06-10 00:00")
    end = cd.b4h[-1]
    if reason in ("SL_HIT", "TP"):
        if side == 1:
            end.high = 110.
        else:
            end.low = 90.
    if reason == "SL_HIT":
        end.low, end.high = 90., 110.
    t = cd.b4h[1].open_ms
    rates = {"X": ([t, t+d.H4, end.close_ms+1], [.01, .0001, .02])}
    r = fake_crypto(monkeypatch, cd, vol=.061, rates=rates)
    log = r["_journal"]
    x, = log.exits
    o, = log.orders
    assert x["tag"] == reason and x["time"] == end.close_ms and log.lives[0]["hold_bars"] == 48
    assert o["risk"] == pytest.approx(10000*.01*.7*(.85 if side < 0 else 1.))
    assert o["tp_price"] == 100 + side * 7.5
    assert x["funding"] == pytest.approx(side * o["amount"] * .0001)
    assert r["_eq"][-1] == pytest.approx(10000. + x["net"])
    daily = h.daily_flows(r)
    assert daily["net"] == pytest.approx(x["net"]) and daily["correlation"] is None
    assert daily["rows"]["2024-06-10"][e.CHOP, "ADX_LT_25"] == pytest.approx(-o["fee"]-x["funding"])


@pytest.mark.parametrize("price,reason", [(92., "SL_GAP"), (108., "TP")])
def test_open_exit_excludes_later_funding(monkeypatch, price, reason):
    cd = coin(n=3, start="2024-06-10 00:00")
    b = cd.b4h[2]
    b.open = b.close = b.low = b.high = price
    rates = {"X": ([b.open_ms, b.open_ms + 2], [.0001, .0003])}
    x, = fake_crypto(monkeypatch, cd, rates=rates)["_journal"].exits
    assert x["time"] == b.open_ms and x["tag"] == reason
    assert x["funding"] == pytest.approx(x["notional"] * .0001)


def test_crypto_entry_exit_leverage_and_tp_boundary(monkeypatch):
    coins = [coin(s, n=2) for s in "ABC"]
    for cd in coins:
        cd.atr14[0] = .1
        cd.b4h[1].high, cd.b4h[1].low = 105., 95.
    log = fake_crypto(monkeypatch, *coins)["_journal"]
    assert len(log.orders) == 2 and all(x["amount"] == 7140. for x in log.orders)
    assert all(x["exit_reason"] == "SL_HIT" and x["hold_bars"] == 1 for x in log.lives)
    o = e.comp_signal(coin(), 0, snap(0, side=-1, zd=95., zg=100.), e.Chop())
    assert e.target_price(o, 100., 1.5) == 97.5


def test_metrics_invalid_and_precision():
    curve = [100., 101., 98., 103., 99.]
    for us, annual in ((True, 252.), (False, 365.25)):
        x = h.metrics(curve, us=us)
        returns = np.diff(curve)/curve[:-1]
        assert x["sharpe"] == pytest.approx(returns.mean()/returns.std(ddof=0)*math.sqrt(annual))
        assert x["cagr_pct"] == d.metrics(curve, annual)["cagr_pct"]
        assert x["calmar"] == x["cagr_pct"]/x["maxdd_pct"]
    assert h.metrics([1., 2., 4.])["sharpe"] is None
    assert h.metrics([1., 1., 1.])["calmar"] is None
    for v in ([], [1.], [1., math.inf], [1., 0.]):
        with pytest.raises(ValueError):
            h.metrics(v)
    r = dict(_dates=["2020-03-01", "2020-03-02"], _eq=[10., 12.])
    with pytest.raises(ValueError):
        h.crisis_deltas(r, r)


@pytest.mark.parametrize("s", ["", "{}", "[]", '{"a":NaN}', '{"a":1e999}', '{"a":-Infinity}',
                               '{"a":{"b":2,"b":3}}', '{"a":1,}'])
def test_illegal_json(s):
    with pytest.raises(ValueError):
        h.strict_json(s)


def test_calmar_comparison():
    dd = np.arange(1., 5001.)
    a = dict(cagr_pct=dd.copy(), mdd_pct=dd, us_trip=dd <= 3, cr_trip=dd <= 5)
    b = dict(a, cagr_pct=np.where(dd <= 3250, dd * 2, dd))
    row = h.compare_paths_calmar(a, b)
    assert row["p_calmar_win"] == .65 and row["p_tie"] == .35 and row["delta_p50_calmar"] == 1.
    assert row["base"]["p99_mdd"] == 4951. and row["trial"]["p_trip"] == .001
    b["cagr_pct"][0] = math.inf
    a["mdd_pct"][1] = 0.
    row = h.compare_paths_calmar(a, b)
    assert row["invalid_zero_mdd_count"] == 2 and row["p_calmar_win"] == 3248/5000
    assert row["delta_p50_calmar"] is None and not h.path_gate(dict(row, sampling=h.SAMPLING, days=2159))
    with pytest.raises(ValueError):
        h.compare_paths_calmar({"cagr_pct": []}, {})


def evidence(m):
    def delta():
        return dict(calmar=.021, sharpe=.01, cagr_pct=-.2, maxdd_pct=.2, trips=0)

    return dict(joints={k: delta() for k in h.JOINT}, legs={k: delta() for k in e.WINDOWS},
                unchanged=dict.fromkeys(e.WINDOWS, 0.), blind={e.Q4: 1., e.PIT: 1., e.CORE: 1., "correlation": .34},
                crises={k: dict.fromkeys(e.ref.US_CRISIS_WINDOWS, 0.) for k in (e.LEGACY, e.PIT)},
                friction={k: delta() for k in d.US_STRESS + d.CR_STRESS}, winners=dict.fromkeys(e.WINDOWS, .05),
                counts=dict(a={e.Q4: 20, e.PIT: 20}, b={e.CORE: 20}, c={e.Q4: 10, e.PIT: 20, e.LEGACY: 20}),
                neighbors={x: dict.fromkeys(h.SHORT, .001) for x in e.neighbors(m)},
                paths={k: dict(runs=5000, days=2159, sampling=h.SAMPLING.copy(), invalid_zero_mdd_count=0,
                               delta_p50_calmar=.001, delta_p99_mdd=0., delta_trip=0.,
                               p_calmar_win=.65, p_tie=.35) for k in h.SHORT})


def test_registry():
    assert [len(set(e.grid(k))) for k in C] == [8, 12, 4, 6, 12]
    assert sum(len(list(e.neighbors(m))) for m in C.values()) == 37
    assert [h.judge(m, **evidence(m))["needed"] for m in C.values()] == [5, 8, 2, 4, 8]
    with pytest.raises(ValueError):
        h.judge(C[e.A], baseline=e.BASE, **evidence(C[e.A]))


@pytest.mark.parametrize("routes", ["ab", "ac", "bc", "abc"])
def test_combination_and_neighborhood(routes):
    models = {k: m for k, m in C.items() if m.routes[0] in routes}
    results = {k: h.judge(m, **evidence(m)) for k, m in models.items()}
    m = h.select_combo(results)["model"]
    assert m.code == e.COMBO and m.routes == tuple(routes)
    if "c" in routes:
        assert m.c.code == e.C1
    evidence_set = evidence(m)
    row = h.judge(m, **evidence_set)
    expected = sum(dict(a=7, b=11, c=3)[r] for r in routes)
    assert row["passed"] and row["neighbor_count"] == expected
    assert all(sum(getattr(x, k) != getattr(m, k) for k in routes) == 1 for x in evidence_set["neighbors"])
    for i, x in enumerate(evidence_set["neighbors"].values()):
        if i >= row["needed"]:
            x["PIT_59"] = 0.
    assert h.judge(m, **evidence_set)["passed"]
    next(iter(evidence_set["neighbors"].values()))["Q4_59"] = 0.
    assert not h.judge(m, **evidence_set)["gates"]["5"]
    for r in routes:
        bad = evidence(m)
        if r == "a":
            bad["blind"][e.Q4] = 0.
        elif r == "b":
            bad["blind"]["correlation"] = .35
        else:
            bad["crises"][e.PIT]["2008金融危机"] = .0001
        assert not h.judge(m, **bad)["gates"]["2"]


def test_selection_and_ties():
    rows = {k: h.judge(m, **evidence(m)) for k, m in C.items() if k != e.B}
    assert h.select_combo({e.A: rows[e.A]}) == dict(skipped_reason="fewer_than_2_routes_passed")
    rows[e.C3]["calmar"]["Q4_89"] = .05
    assert h.select_combo(rows)["model"].c.code == e.C3
    rows[e.C2]["calmar"].update(Q4_59=.015625, PIT_59=.03125)
    rows[e.C3]["calmar"].update(Q4_59=.03125, PIT_59=.015625, Q4_89=.021)
    assert h.select_combo(rows)["model"].c.code == e.C2
    rows[e.C3]["calmar"]["PIT_59"] += .000000001
    assert h.select_combo(rows)["model"].c.code == e.C3
    rows[e.C3]["gates"]["6"] = False
    assert h.select_combo(rows)["model"].c.code == e.C2


def test_six_gates_strict_boundaries():
    m = e.Model(a=e.Bear(), b=e.Chop(), c=e.Overhead(e.C3))
    scenarios = [
        ("1", "joints", "PIT_59", "calmar", .02),
        ("1", "joints", "Q4_59", "sharpe", 0.),
        ("1", "joints", "PIT_89", "calmar", -.030000001),
        ("2", "legs", e.LEGACY, "calmar", None),
        ("3", "friction", "SL40", "trips", 1),
        ("3", "friction", "PIT_5+15", "calmar", 0.),
        ("5", "counts", "c", e.Q4, 9),
        ("5", "counts", "b", e.CORE, 19),
        ("5", "counts", "a", e.PIT, 19),
        ("6", "paths", "PIT_59", "p_calmar_win", .6499999999),
        ("6", "paths", "Q4_59", "delta_trip", .0001),
        ("6", "paths", "Q4_59", "delta_p50_calmar", 0.),
        ("6", "paths", "Q4_59", "delta_p99_mdd", .0001),
    ]
    for gate, section, key, field, value in scenarios:
        x = evidence(m)
        x[section][key][field] = value
        assert not h.judge(m, **x)["gates"][gate]
    x = evidence(m)
    x["winners"][e.PIT] = .0500000001
    assert not h.judge(m, **x)["gates"]["4"]
    x["crises"][e.LEGACY].popitem()
    with pytest.raises(ValueError):
        h.judge(m, **x)
    x = evidence(C[e.B])
    x["legs"][e.OOS].update(calmar=-.1, cagr_pct=-.30, maxdd_pct=.50)
    assert h.judge(C[e.B], **x)["passed"]
    x["unchanged"][e.CRASH] = 1e-16
    assert not h.judge(C[e.B], **x)["gates"]["2"]
