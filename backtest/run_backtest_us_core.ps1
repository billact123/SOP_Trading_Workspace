# 美股合约核心架构（SOP_US_v1 · 70% 仓位重头）10 年跨牛熊全量研究与四重门禁引擎
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_us_core.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$TenDir      = Join-Path $BacktestDir "data\us_core_10y"
$LongDir     = Join-Path $BacktestDir "data\v6_longterm"
$ScaleDir    = Join-Path $BacktestDir "data\v4_scale"
$MetaPath    = Join-Path $TenDir "meta.json"
$OutJson     = Join-Path $BacktestDir "results_us_core.json"

if (-not (Test-Path $MetaPath)) {
    throw "未找到 10 年元数据: $MetaPath (请先运行 fetch_us_core_10y.ps1)"
}

$metaRaw = Get-Content $MetaPath -Raw -Encoding UTF8

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Web.Script.Serialization;

public class UsCoreV1Engine
{
    public const double FEE = 0.0005; // 0.05% per side = 0.10% round trip
    public static int LookaheadViolations = 0;

    public struct Bar
    {
        public long openMs, closeMs;
        public double o, h, l, c, v;
        public int utcDay, utcHour, utcKey, bjtYear;
    }

    public class Tr
    {
        public string sym, grp, cn, engine, reason, sigDate;
        public int year, dir, sigBar, entryBar, exitBar;
        public long sigMs, entryMs, exitMs;
        public double entry, sl, exit, pnl, rMult, holdDays, fundCostR;
        public bool win;
    }

    public class SymRes
    {
        public string sym, grp, cn;
        public int bars, n, wins;
        public double wr, pf, expR, sumR, exTop2R, retPct, maxDdPct, avgHoldDays;
        public List<Tr> trades = new List<Tr>();
    }

    public class Pre1D
    {
        public int n;
        public Bar[] bars;
        public double[] c, h, l, e10, e20, e34, e50, e100, e200, atr14, rsi7, rsi14, adx14, ret63;
        public double[] hh20, hh30, hh40, hh55, ll20, ll40;
        // Aligned macro arrays (strictly refKey <= curKey for 1D)
        public bool[] qqqBull200, qqqBull50, qqqBear, spyBull200, vixOk, rsBeatSpy;
        public int[] qqqRegime; // 1=Bull, 0=Caution, -1=Bear
        public int[] macroRefKey;
    }

    public class Pre4H
    {
        public int n;
        public Bar[] bars;
        public double[] c, e10, e50, e200, atr14, atr42, rsi7, adx14;
        public double[] bb24M, bb24S, bb42M, bb42S, hh20, ll20;
        // Strictly previous completed 1D bar (refKey < curUtcKey)
        public bool[] dReady, dBull1034, dBull2050200, dQqqBull, dQqqBear;
        public double[] dAtr14;
        public int[] dRefKey;
    }

    // ---- Indicators ----
    static double[] Sma(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double s = 0; int vc = 0;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (!double.IsNaN(x)) { s += x; vc++; } else { s = 0; vc = 0; continue; }
            if (i >= len && !double.IsNaN(arr[i - len])) s -= arr[i - len];
            if (vc >= len) o[i] = s / len;
        }
        return o;
    }

    static double[] Ema(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double k = 2.0 / (len + 1.0), s = 0; int c = 0; bool sd = false;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (double.IsNaN(x)) { s = 0; c = 0; sd = false; continue; }
            if (!sd) { s += x; c++; if (c == len) { o[i] = s / len; sd = true; } }
            else o[i] = k * x + (1.0 - k) * o[i - 1];
        }
        return o;
    }

    static double[] Rma(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double s = 0; int c = 0; bool sd = false;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (double.IsNaN(x)) { s = 0; c = 0; sd = false; continue; }
            if (!sd) { s += x; c++; if (c == len) { o[i] = s / len; sd = true; } }
            else o[i] = (o[i - 1] * (len - 1) + x) / len;
        }
        return o;
    }

    static double[] Stdev(double[] a, int len)
    {
        int n = a.Length; var m = Sma(a, len); var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        for (int i = len - 1; i < n; i++)
        {
            if (double.IsNaN(m[i])) continue;
            double s = 0; bool ok = true;
            for (int j = i - len + 1; j <= i; j++) { if (double.IsNaN(a[j])) { ok = false; break; } s += (a[j] - m[i]) * (a[j] - m[i]); }
            if (ok) o[i] = Math.Sqrt(s / len);
        }
        return o;
    }

    static double[] TrueRange(Bar[] b)
    {
        int n = b.Length; var o = new double[n];
        for (int i = 0; i < n; i++)
            o[i] = i == 0 ? (b[i].h - b[i].l) : Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - b[i - 1].c), Math.Abs(b[i].l - b[i - 1].c)));
        return o;
    }

    static double[] Atr(Bar[] b, int len) { return Rma(TrueRange(b), len); }

    static double[] Adx(Bar[] b, int len)
    {
        int n = b.Length; var tr = TrueRange(b); var pdm = new double[n]; var mdm = new double[n];
        for (int i = 0; i < n; i++) { pdm[i] = double.NaN; mdm[i] = double.NaN; }
        for (int i = 1; i < n; i++)
        {
            double up = b[i].h - b[i - 1].h, dn = b[i - 1].l - b[i].l;
            pdm[i] = (up > dn && up > 0.0) ? up : 0.0;
            mdm[i] = (dn > up && dn > 0.0) ? dn : 0.0;
        }
        var st = Rma(tr, len); var sp = Rma(pdm, len); var sm = Rma(mdm, len);
        var dx = new double[n]; for (int i = 0; i < n; i++) dx[i] = double.NaN;
        for (int i = 0; i < n; i++)
        {
            if (double.IsNaN(st[i]) || double.IsNaN(sp[i]) || double.IsNaN(sm[i]) || st[i] <= 0.0) continue;
            double p = 100.0 * sp[i] / st[i], m = 100.0 * sm[i] / st[i];
            dx[i] = (p + m) > 0.0 ? (100.0 * Math.Abs(p - m) / (p + m)) : 0.0;
        }
        return Rma(dx, len);
    }

    static double[] Rsi(double[] c, int len)
    {
        int n = c.Length; var u = new double[n]; var d = new double[n]; var o = new double[n];
        for (int i = 0; i < n; i++) { u[i] = double.NaN; d[i] = double.NaN; o[i] = double.NaN; }
        for (int i = 1; i < n; i++) { double x = c[i] - c[i - 1]; u[i] = x > 0 ? x : 0.0; d[i] = x < 0 ? -x : 0.0; }
        var au = Rma(u, len); var ad = Rma(d, len);
        for (int i = 0; i < n; i++) if (!double.IsNaN(au[i]) && !double.IsNaN(ad[i])) o[i] = ad[i] == 0 ? 100.0 : (au[i] == 0 ? 0.0 : (100.0 - 100.0 / (1.0 + au[i] / ad[i])));
        return o;
    }

    static double[] HighestPrev(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i < len) { o[i] = double.NaN; continue; }
            double mx = double.MinValue;
            for (int j = i - len; j <= i - 1; j++) if (arr[j] > mx) mx = arr[j];
            o[i] = mx;
        }
        return o;
    }

    static double[] LowestPrev(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i < len) { o[i] = double.NaN; continue; }
            double mn = double.MaxValue;
            for (int j = i - len; j <= i - 1; j++) if (arr[j] < mn) mn = arr[j];
            o[i] = mn;
        }
        return o;
    }

    static double[] RetN(double[] c, int len)
    {
        int n = c.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = (i >= len && c[i - len] > 0) ? (c[i] / c[i - len] - 1.0) : double.NaN;
        return o;
    }

    static double NormSf(double z)
    {
        if (z <= -8.0) return 1.0; if (z >= 8.0) return 0.0;
        if (z < 0) return 1.0 - NormSf(-z);
        double t = 1.0 / (1.0 + 0.2316419 * z);
        double d = 0.3989422804014327 * Math.Exp(-0.5 * z * z);
        return d * t * (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
    }

    static Bar[] LoadCsv(string p)
    {
        var lines = File.ReadAllLines(p);
        var list = new List<Bar>(lines.Length);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++)
        {
            string ln = lines[i].Trim(); if (ln.Length == 0) continue;
            var f = ln.Split(','); if (f.Length < 7) continue;
            long oms = long.Parse(f[0], CultureInfo.InvariantCulture);
            long cms = long.Parse(f[1], CultureInfo.InvariantCulture);
            var dt = epoch.AddMilliseconds(oms);
            var dtBjt = dt.AddHours(8);
            list.Add(new Bar
            {
                openMs = oms, closeMs = cms,
                o = double.Parse(f[2], CultureInfo.InvariantCulture),
                h = double.Parse(f[3], CultureInfo.InvariantCulture),
                l = double.Parse(f[4], CultureInfo.InvariantCulture),
                c = double.Parse(f[5], CultureInfo.InvariantCulture),
                v = double.Parse(f[6], CultureInfo.InvariantCulture),
                utcDay = (int)dt.DayOfWeek, utcHour = dt.Hour,
                utcKey = dt.Year * 10000 + dt.Month * 100 + dt.Day,
                bjtYear = dtBjt.Year
            });
        }
        return list.ToArray();
    }

    static Pre1D BuildPre1D(Bar[] bars, Bar[] qqqBars, Bar[] spyBars, Bar[] vixBars)
    {
        int n = bars.Length;
        var c = new double[n]; var h = new double[n]; var l = new double[n];
        for (int i = 0; i < n; i++) { c[i] = bars[i].c; h[i] = bars[i].h; l[i] = bars[i].l; }

        // Macro series
        int nq = qqqBars.Length; var qc = new double[nq]; for (int i = 0; i < nq; i++) qc[i] = qqqBars[i].c;
        var qe50 = Ema(qc, 50); var qe200 = Ema(qc, 200);
        int ns = spyBars.Length; var sc = new double[ns]; for (int i = 0; i < ns; i++) sc[i] = spyBars[i].c;
        var se200 = Ema(sc, 200); var sRet63 = RetN(sc, 63);
        int nv = vixBars.Length;

        var pre = new Pre1D
        {
            n = n, bars = bars, c = c, h = h, l = l,
            e10 = Ema(c, 10), e20 = Ema(c, 20), e34 = Ema(c, 34), e50 = Ema(c, 50), e100 = Ema(c, 100), e200 = Ema(c, 200),
            atr14 = Atr(bars, 14), rsi7 = Rsi(c, 7), rsi14 = Rsi(c, 14), adx14 = Adx(bars, 14), ret63 = RetN(c, 63),
            hh20 = HighestPrev(h, 20), hh30 = HighestPrev(h, 30), hh40 = HighestPrev(h, 40), hh55 = HighestPrev(h, 55),
            ll20 = LowestPrev(l, 20), ll40 = LowestPrev(l, 40),
            qqqBull200 = new bool[n], qqqBull50 = new bool[n], qqqBear = new bool[n],
            spyBull200 = new bool[n], vixOk = new bool[n], rsBeatSpy = new bool[n],
            qqqRegime = new int[n], macroRefKey = new int[n]
        };

        int pq = -1, ps = -1, pv = -1;
        for (int i = 0; i < n; i++)
        {
            int key = bars[i].utcKey;
            while (pq + 1 < nq && qqqBars[pq + 1].utcKey <= key) pq++;
            while (ps + 1 < ns && spyBars[ps + 1].utcKey <= key) ps++;
            while (pv + 1 < nv && vixBars[pv + 1].utcKey <= key) pv++;
            pre.macroRefKey[i] = pq >= 0 ? qqqBars[pq].utcKey : -1;

            if (pq >= 0 && !double.IsNaN(qe50[pq]) && !double.IsNaN(qe200[pq]))
            {
                bool b200 = qc[pq] > qe200[pq];
                bool b50  = qc[pq] > qe50[pq];
                bool bear = qc[pq] < qe200[pq] && qe50[pq] < qe200[pq];
                pre.qqqBull200[i] = b200;
                pre.qqqBull50[i] = b50;
                pre.qqqBear[i] = bear;
                if (bear) pre.qqqRegime[i] = -1;
                else if (b200 && qe50[pq] > qe200[pq] && b50) pre.qqqRegime[i] = 1;
                else pre.qqqRegime[i] = 0;
            }
            if (ps >= 0 && !double.IsNaN(se200[ps]))
            {
                pre.spyBull200[i] = sc[ps] > se200[ps];
                pre.rsBeatSpy[i] = !double.IsNaN(pre.ret63[i]) && !double.IsNaN(sRet63[ps]) && pre.ret63[i] >= sRet63[ps];
            }
            pre.vixOk[i] = (pv < 0) || (vixBars[pv].c < 30.0);
        }
        return pre;
    }

    static Pre4H BuildPre4H(Bar[] bars4h, Pre1D dPre)
    {
        int n = bars4h.Length;
        var c = new double[n]; var h = new double[n]; var l = new double[n];
        for (int i = 0; i < n; i++) { c[i] = bars4h[i].c; h[i] = bars4h[i].h; l[i] = bars4h[i].l; }
        var p = new Pre4H
        {
            n = n, bars = bars4h, c = c,
            e10 = Ema(c, 10), e50 = Ema(c, 50), e200 = Ema(c, 200),
            atr14 = Atr(bars4h, 14), atr42 = Atr(bars4h, 42), rsi7 = Rsi(c, 7), adx14 = Adx(bars4h, 14),
            bb24M = Sma(c, 24), bb24S = Stdev(c, 24), bb42M = Sma(c, 42), bb42S = Stdev(c, 42),
            hh20 = HighestPrev(h, 20), ll20 = LowestPrev(l, 20),
            dReady = new bool[n], dBull1034 = new bool[n], dBull2050200 = new bool[n],
            dQqqBull = new bool[n], dQqqBear = new bool[n], dAtr14 = new double[n], dRefKey = new int[n]
        };

        int pd = -1;
        for (int i = 0; i < n; i++)
        {
            int curKey = bars4h[i].utcKey;
            while (pd + 1 < dPre.n && dPre.bars[pd + 1].utcKey < curKey) pd++; // Strictly previous UTC day!
            p.dRefKey[i] = pd >= 0 ? dPre.bars[pd].utcKey : -1;
            if (pd >= 0 && !double.IsNaN(dPre.e34[pd]) && !double.IsNaN(dPre.atr14[pd]))
            {
                p.dReady[i] = true;
                p.dAtr14[i] = dPre.atr14[pd];
                p.dBull1034[i] = dPre.c[pd] > dPre.e34[pd] && dPre.e10[pd] > dPre.e34[pd];
                p.dBull2050200[i] = !double.IsNaN(dPre.e200[pd]) && dPre.c[pd] > dPre.e200[pd] && dPre.e20[pd] > dPre.e50[pd] && dPre.e50[pd] > dPre.e200[pd];
                p.dQqqBull[i] = dPre.qqqBull200[pd];
                p.dQqqBear[i] = dPre.qqqBear[pd];
            }
        }
        return p;
    }

    // ---- 1D Strategy Config ----
    public class Cfg1D
    {
        public string name, engType; // "DC", "PULL", "BEAR_SHORT", "BEAR_INV"
        public int regimeMode; // 0=None, 1=QQQ200, 2=QQQ+SPY, 3=QQQ+VIX, 4=ThreeState
        public int dcLen; // 20,30,40,55
        public double slAtr, trailAtr, tpR, rsiCut, annualFunding, maxLevCap;
        public bool useRs, splitMode; // splitMode: TP1=1.5R half+BE, rest trail
    }

    static bool PassRegime1D(Pre1D pre, int i, int regimeMode, bool isLevEtf)
    {
        if (regimeMode == 0) return true;
        if (regimeMode == 1) return pre.qqqBull200[i];
        if (regimeMode == 2) return pre.qqqBull200[i] && pre.spyBull200[i];
        if (regimeMode == 3) return pre.qqqBull200[i] && pre.vixOk[i];
        // ThreeState: Bear(-1) blocks all; Caution(0) blocks 3x Lev ETF (TQQQ/SOXL)
        if (pre.qqqRegime[i] == -1) return false;
        if (isLevEtf && pre.qqqRegime[i] != 1) return false;
        return true;
    }

    static bool IsLevEtf(string sym) { return sym == "TQQQUSDT" || sym == "SOXLUSDT"; }
    static bool IsInvEtf(string sym) { return sym == "SQQQUSDT" || sym == "SOXSUSDT"; }

    static SymRes Sim1D(string sym, string grp, string cn, Pre1D pre, Cfg1D cfg)
    {
        int n = pre.n; var bars = pre.bars;
        int startB = Math.Min(205, Math.Max(0, n - 2));
        double eq = 10000.0, peak = 10000.0, maxDd = 0.0, gw = 0, gl = 0, sumR = 0, sumHold = 0;
        var res = new SymRes { sym = sym, grp = grp, cn = cn, bars = n };
        bool isLev = IsLevEtf(sym); bool isInv = IsInvEtf(sym);

        bool hasPos = false, tp1Hit = false;
        int pdir = 0, sb = -1, eb = -1, lastSig = -999;
        double ent = 0, qty = 0, remQ = 0, curSl = 0, initSl = 0, tp1 = 0, bePx = 0, peakFav = 0, rDol = 0, rpnl = 0;
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);

        double[] hh = cfg.dcLen == 20 ? pre.hh20 : (cfg.dcLen == 30 ? pre.hh30 : (cfg.dcLen == 55 ? pre.hh55 : pre.hh40));

        for (int i = startB; i < n - 1; i++)
        {
            var x = bars[i];
            if (hasPos && i > eb)
            {
                bool cl = false; double exPx = double.NaN; string rsn = "";
                if (cfg.engType == "DC" || cfg.engType == "BEAR_SHORT" || cfg.engType == "BEAR_INV")
                {
                    bool hs = pdir == 1 ? (x.o <= curSl || x.l <= curSl) : (x.o >= curSl || x.h >= curSl);
                    if (hs)
                    {
                        exPx = pdir == 1 ? (x.o <= curSl ? x.o : curSl) : (x.o >= curSl ? x.o : curSl);
                        rsn = "追踪/止损出场"; cl = true;
                    }
                    else if (!double.IsNaN(pre.atr14[i]))
                    {
                        if (pdir == 1)
                        {
                            if (x.h > peakFav) peakFav = x.h;
                            double cand = peakFav - cfg.trailAtr * pre.atr14[i];
                            if (cand > curSl) curSl = cand;
                        }
                        else
                        {
                            if (x.l < peakFav) peakFav = x.l;
                            double cand = peakFav + cfg.trailAtr * pre.atr14[i];
                            if (cand < curSl) curSl = cand;
                        }
                    }
                }
                else // PULL
                {
                    if (!cfg.splitMode)
                    {
                        if (x.o <= curSl) { exPx = x.o; rsn = "跳空止损"; cl = true; }
                        else if (x.l <= curSl) { exPx = curSl; rsn = "触发止损"; cl = true; }
                        else if (x.o >= tp1) { exPx = x.o; rsn = "跳空止盈"; cl = true; }
                        else if (x.h >= tp1) { exPx = tp1; rsn = "固定止盈"; cl = true; }
                    }
                    else
                    {
                        if (!tp1Hit)
                        {
                            if (x.o <= curSl || x.l <= curSl) { exPx = x.o <= curSl ? x.o : curSl; rsn = "全仓止损"; cl = true; }
                            else if (x.o >= tp1 || x.h >= tp1)
                            {
                                double t1p = x.o >= tp1 ? x.o : tp1;
                                double hq = qty * 0.5;
                                rpnl += hq * (t1p - ent) - hq * t1p * FEE;
                                remQ -= hq; tp1Hit = true; curSl = bePx; peakFav = x.h;
                            }
                        }
                        else
                        {
                            if (x.o <= curSl || x.l <= curSl) { exPx = x.o <= curSl ? x.o : curSl; rsn = curSl > bePx + 1e-9 ? "半仓+移动止盈" : "半仓+尾仓保本"; cl = true; }
                            else if (!double.IsNaN(pre.atr14[i]))
                            {
                                if (x.h > peakFav) peakFav = x.h;
                                double cand = peakFav - cfg.trailAtr * pre.atr14[i];
                                if (cand > curSl) curSl = cand;
                            }
                        }
                    }
                }

                if (cl)
                {
                    if (eb != sb + 1 || i <= eb) { LookaheadViolations++; throw new Exception("Lookahead violation"); }
                    if (pre.macroRefKey[sb] > bars[sb].utcKey) { LookaheadViolations++; throw new Exception("Macro lookahead violation"); }

                    double holdD = Math.Max(1.0, (x.openMs - bars[eb].openMs) / 86400000.0);
                    double fundCost = (pdir == 1 && cfg.annualFunding > 0.0) ? (qty * ent * (cfg.annualFunding / 365.25) * holdD) : 0.0;
                    rpnl += (pdir == 1 ? remQ * (exPx - ent) : remQ * (ent - exPx)) - remQ * exPx * FEE - fundCost;

                    eq += rpnl; if (eq > peak) peak = eq;
                    double dd = (peak - eq) / peak * 100.0; if (dd > maxDd) maxDd = dd;
                    double rM = rDol > 0 ? rpnl / rDol : 0.0;
                    double fR = rDol > 0 ? fundCost / rDol : 0.0;
                    var tr = new Tr
                    {
                        sym = sym, grp = grp, cn = cn, engine = cfg.engType, year = bars[sb].bjtYear, dir = pdir,
                        sigBar = sb, entryBar = eb, exitBar = i, sigMs = bars[sb].openMs, entryMs = bars[eb].openMs, exitMs = x.openMs,
                        sigDate = epoch.AddMilliseconds(bars[sb].openMs).ToString("yyyy-MM-dd"),
                        entry = ent, sl = initSl, exit = exPx, pnl = rpnl, rMult = rM, win = rpnl > 0, reason = rsn,
                        holdDays = holdD, fundCostR = fR
                    };
                    res.trades.Add(tr); res.n++; if (tr.win) res.wins++;
                    if (rpnl > 0) gw += rpnl; else gl -= rpnl;
                    sumR += rM; sumHold += holdD; hasPos = false;
                }
            }

            if (hasPos || i - lastSig < 3) continue;
            if (double.IsNaN(pre.e200[i]) || double.IsNaN(pre.atr14[i]) || pre.atr14[i] <= 0) continue;

            int sigDir = 0;
            if (cfg.engType == "DC")
            {
                if (isInv) continue;
                if (!PassRegime1D(pre, i, cfg.regimeMode, isLev)) continue;
                if (cfg.useRs && !pre.rsBeatSpy[i]) continue;
                if (!double.IsNaN(hh[i]) && !double.IsNaN(pre.e100[i]) && x.c > hh[i] && x.c > pre.e100[i] && x.c > x.o) sigDir = 1;
            }
            else if (cfg.engType == "PULL")
            {
                if (isInv) continue;
                if (!PassRegime1D(pre, i, cfg.regimeMode, isLev)) continue;
                if (cfg.useRs && !pre.rsBeatSpy[i]) continue;
                bool trend = x.c > pre.e200[i] && pre.e20[i] > pre.e50[i] && pre.e50[i] > pre.e200[i];
                bool touch = x.l <= pre.e20[i] || bars[i - 1].l <= pre.e20[i - 1] || (!double.IsNaN(pre.rsi7[i]) && Math.Min(pre.rsi7[i], pre.rsi7[i - 1]) <= cfg.rsiCut);
                if (trend && touch && x.c > pre.e20[i] && x.c > x.o) sigDir = 1;
            }
            else if (cfg.engType == "BEAR_SHORT")
            {
                if (isInv) continue;
                if (!pre.qqqBear[i]) continue;
                if (!double.IsNaN(pre.ll20[i]) && x.c < pre.e200[i] && x.c < pre.ll20[i] && x.c < x.o) sigDir = -1;
            }
            else if (cfg.engType == "BEAR_INV")
            {
                if (!isInv) continue;
                if (!pre.qqqBear[i]) continue;
                if (!double.IsNaN(pre.hh20[i]) && x.c > pre.e50[i] && x.c > pre.hh20[i] && x.c > x.o) sigDir = 1;
            }

            if (sigDir != 0)
            {
                lastSig = i;
                double sigSl = sigDir == 1 ? (x.c - cfg.slAtr * pre.atr14[i]) : (x.c + cfg.slAtr * pre.atr14[i]);
                double entPx = bars[i + 1].o;
                double dist = sigDir == 1 ? (entPx - sigSl) : (sigSl - entPx);
                if (dist <= 0.0 || dist > 4.5 * pre.atr14[i]) continue;

                double rd = eq * 0.01;
                double maxNot = eq * (cfg.maxLevCap > 0 ? cfg.maxLevCap : 0.999);
                double q = Math.Min(rd / dist, maxNot / (entPx * (1.0 + FEE)));
                if (q <= 0) continue;

                hasPos = true; pdir = sigDir; sb = i; eb = i + 1; ent = entPx; qty = q; remQ = q;
                curSl = sigSl; initSl = sigSl; peakFav = entPx;
                tp1 = entPx + cfg.tpR * dist; bePx = entPx * 1.0012;
                tp1Hit = false; rDol = rd; rpnl = -(q * entPx * FEE);
            }
        }

        if (hasPos)
        {
            double ex = bars[n - 1].c;
            double holdD = Math.Max(1.0, (bars[n - 1].openMs - bars[eb].openMs) / 86400000.0);
            double fundCost = (pdir == 1 && cfg.annualFunding > 0.0) ? (qty * ent * (cfg.annualFunding / 365.25) * holdD) : 0.0;
            rpnl += (pdir == 1 ? remQ * (ex - ent) : remQ * (ent - ex)) - remQ * ex * FEE - fundCost;
            eq += rpnl; if (eq > peak) peak = eq;
            double dd = (peak - eq) / peak * 100.0; if (dd > maxDd) maxDd = dd;
            double rM = rDol > 0 ? rpnl / rDol : 0.0;
            res.trades.Add(new Tr { sym = sym, grp = grp, cn = cn, engine = cfg.engType, year = bars[sb].bjtYear, dir = pdir, sigBar = sb, entryBar = eb, exitBar = n - 1, sigMs = bars[sb].openMs, entry = ent, sl = initSl, exit = ex, pnl = rpnl, rMult = rM, win = rpnl > 0, reason = "期末平仓", holdDays = holdD });
            res.n++; if (rpnl > 0) { res.wins++; gw += rpnl; } else gl -= rpnl;
            sumR += rM; sumHold += holdD;
        }

        var rs = new List<double>(); foreach (var t in res.trades) rs.Add(t.rMult); rs.Sort();
        double ex2 = sumR; if (rs.Count > 2) ex2 -= (rs[rs.Count - 1] + rs[rs.Count - 2]);
        res.wr = res.n > 0 ? Math.Round(res.wins * 100.0 / res.n, 1) : 0;
        res.pf = Math.Round(Math.Min(99.0, gl > 0 ? gw / gl : (gw > 0 ? 99.0 : 0)), 2);
        res.expR = res.n > 0 ? Math.Round(sumR / res.n, 3) : 0;
        res.sumR = Math.Round(sumR, 2); res.exTop2R = Math.Round(ex2, 2);
        res.retPct = Math.Round((eq / 10000.0 - 1.0) * 100.0, 2);
        res.maxDdPct = Math.Round(maxDd, 2);
        res.avgHoldDays = res.n > 0 ? Math.Round(sumHold / res.n, 1) : 0;
        return res;
    }

    static Dictionary<string, object> SummarizeTrades(string label, List<Tr> allT, int clusterDays, int isMaxYr)
    {
        int n = 0, w = 0, isN = 0, isW = 0, oosN = 0, oosW = 0;
        double gw = 0, gl = 0, sumR = 0, isGw = 0, isGl = 0, isR = 0, oosGw = 0, oosGl = 0, oosR = 0, sumHold = 0, sumFundR = 0;
        var clusters = new Dictionary<long, List<double>>();
        var yrMap = new SortedDictionary<int, List<Tr>>();

        foreach (var t in allT)
        {
            n++; if (t.win) w++;
            if (t.rMult > 0) gw += t.rMult; else gl -= t.rMult;
            sumR += t.rMult; sumHold += t.holdDays; sumFundR += t.fundCostR;
            if (t.year <= isMaxYr) { isN++; if (t.win) isW++; if (t.rMult > 0) isGw += t.rMult; else isGl -= t.rMult; isR += t.rMult; }
            else { oosN++; if (t.win) oosW++; if (t.rMult > 0) oosGw += t.rMult; else oosGl -= t.rMult; oosR += t.rMult; }
            long cid = (t.sigMs / 86400000L) / clusterDays;
            if (!clusters.ContainsKey(cid)) clusters[cid] = new List<double>();
            clusters[cid].Add(t.rMult);
            if (!yrMap.ContainsKey(t.year)) yrMap[t.year] = new List<Tr>();
            yrMap[t.year].Add(t);
        }

        var cMeans = new List<double>();
        foreach (var kv in clusters) { double s = 0; foreach (double x in kv.Value) s += x; cMeans.Add(s / kv.Value.Count); }
        int nc = cMeans.Count; double cm = 0; foreach (double x in cMeans) cm += x; cm = nc > 0 ? cm / nc : 0;
        double cv = 0; foreach (double x in cMeans) cv += (x - cm) * (x - cm);
        double csd = nc > 1 ? Math.Sqrt(cv / (nc - 1)) : 1.0;
        double tClust = nc > 1 && csd > 0 ? (cm / (csd / Math.Sqrt(nc))) : 0.0;

        var rs = new List<double>(); foreach (var t in allT) rs.Add(t.rMult); rs.Sort();
        double ex2 = sumR; if (rs.Count > 2) ex2 -= (rs[rs.Count - 1] + rs[rs.Count - 2]);

        var yrOut = new List<Dictionary<string, object>>();
        int posYrs = 0;
        foreach (var kv in yrMap)
        {
            int yn = kv.Value.Count, yw = 0; double ygw = 0, ygl = 0, ysr = 0;
            foreach (var t in kv.Value) { if (t.win) yw++; if (t.rMult > 0) ygw += t.rMult; else ygl -= t.rMult; ysr += t.rMult; }
            if (ysr > 0) posYrs++;
            var yd = new Dictionary<string, object>();
            yd["year"] = kv.Key; yd["n"] = yn; yd["wr"] = Math.Round(yn > 0 ? yw * 100.0 / yn : 0, 1);
            yd["pf"] = Math.Round(Math.Min(99.0, ygl > 0 ? ygw / ygl : (ygw > 0 ? 99.0 : 0)), 2);
            yd["sumR"] = Math.Round(ysr, 2);
            yrOut.Add(yd);
        }

        double pf = gl > 0 ? gw / gl : (gw > 0 ? 99.0 : 0.0);
        double isPf = isGl > 0 ? isGw / isGl : (isGw > 0 ? 99.0 : 0.0);
        double oosPf = oosGl > 0 ? oosGw / oosGl : (oosGw > 0 ? 99.0 : 0.0);

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "{0,-28} | n={1,4}(簇={2,3}) WR={3,4:F1}% PF={4,4:F2} E={5,6:+0.000;-0.000}R SumR={6,7:+0.0;-0.0}R(去2:{7,6:+0.0;-0.0}) | IS:{8,4:F2}({9,6:+0.0;-0.0}R) OOS:{10,4:F2}({11,6:+0.0;-0.0}R) | p={12:F4} Hold={13,4:F1}d",
            label, n, nc, n > 0 ? w * 100.0 / n : 0, Math.Min(99.0, pf), n > 0 ? sumR / n : 0, sumR, ex2,
            Math.Min(99.0, isPf), isR, Math.Min(99.0, oosPf), oosR, NormSf(tClust), n > 0 ? sumHold / n : 0));

        var d = new Dictionary<string, object>();
        d["label"] = label; d["n"] = n; d["clusters"] = nc;
        d["wr"] = Math.Round(n > 0 ? w * 100.0 / n : 0, 1);
        d["pf"] = Math.Round(Math.Min(99.0, pf), 2);
        d["expR"] = Math.Round(n > 0 ? sumR / n : 0, 3);
        d["sumR"] = Math.Round(sumR, 2); d["exTop2R"] = Math.Round(ex2, 2);
        d["isN"] = isN; d["isPf"] = Math.Round(Math.Min(99.0, isPf), 2); d["isSumR"] = Math.Round(isR, 2);
        d["oosN"] = oosN; d["oosPf"] = Math.Round(Math.Min(99.0, oosPf), 2); d["oosSumR"] = Math.Round(oosR, 2);
        d["clustT"] = Math.Round(tClust, 2); d["clustP"] = Math.Round(NormSf(tClust), 5);
        d["avgHoldDays"] = Math.Round(n > 0 ? sumHold / n : 0, 1);
        d["avgFundCostR"] = Math.Round(n > 0 ? sumFundR / n : 0, 3);
        d["posYears"] = posYrs; d["totalYears"] = yrMap.Count;
        d["byYear"] = yrOut;
        return d;
    }

    // ---- Shared-Account 1D Portfolio Simulation (supports Dual Engine A + B) ----
    class PSlot
    {
        public string sym, grp, eng;
        public Pre1D pre;
        public Cfg1D cfg;
        public Dictionary<long, int> tsMap;
        public bool hasPos, tp1Hit;
        public int pdir, sb, eb, lastSig;
        public double ent, qty, remQ, curSl, tp1, bePx, peakFav, rDol, rpnl, lastPx;
    }

    static Dictionary<string, object> RunPort1D(string portName, List<string> syms, Dictionary<string, Pre1D> preMap, Dictionary<string, string> grpMap, List<Cfg1D> engines, int maxSlots, double annualFunding)
    {
        double initEq = 10000.0, cashEq = 10000.0, peak = 10000.0, maxDd = 0.0, gw = 0, gl = 0;
        int totN = 0, totW = 0, skip = 0, maxC = 0;
        var tsSet = new SortedSet<long>();
        var slots = new List<PSlot>();
        var symOpen = new Dictionary<string, bool>();

        foreach (var s in syms)
        {
            symOpen[s] = false;
            var pre = preMap[s];
            var m = new Dictionary<long, int>(pre.n);
            int fv = Math.Min(205, Math.Max(0, pre.n - 2));
            for (int i = 0; i < pre.n; i++) { m[pre.bars[i].openMs] = i; if (i >= fv && i < pre.n - 1) tsSet.Add(pre.bars[i].openMs); }
            foreach (var ec in engines)
            {
                slots.Add(new PSlot { sym = s, grp = grpMap[s], eng = ec.engType, pre = pre, cfg = ec, tsMap = m, sb = -1, eb = -1, lastSig = -999, lastPx = pre.bars[fv].c });
            }
        }

        var tl = new List<long>(tsSet);
        var dEq = new SortedDictionary<int, double>();
        var yrEq = new SortedDictionary<int, double[]>();
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);

        for (int t = 0; t < tl.Count; t++)
        {
            long ts = tl[t];
            foreach (var st in slots)
            {
                int idx; if (!st.tsMap.TryGetValue(ts, out idx)) continue;
                var x = st.pre.bars[idx]; st.lastPx = x.c;
                if (st.hasPos && idx > st.eb)
                {
                    bool cl = false; double exPx = double.NaN;
                    if (st.eng == "DC" || st.eng == "BEAR_SHORT" || st.eng == "BEAR_INV")
                    {
                        bool hs = st.pdir == 1 ? (x.o <= st.curSl || x.l <= st.curSl) : (x.o >= st.curSl || x.h >= st.curSl);
                        if (hs) { exPx = st.pdir == 1 ? (x.o <= st.curSl ? x.o : st.curSl) : (x.o >= st.curSl ? x.o : st.curSl); cl = true; }
                        else if (!double.IsNaN(st.pre.atr14[idx]))
                        {
                            if (st.pdir == 1) { if (x.h > st.peakFav) st.peakFav = x.h; double cnd = st.peakFav - st.cfg.trailAtr * st.pre.atr14[idx]; if (cnd > st.curSl) st.curSl = cnd; }
                            else { if (x.l < st.peakFav) st.peakFav = x.l; double cnd = st.peakFav + st.cfg.trailAtr * st.pre.atr14[idx]; if (cnd < st.curSl) st.curSl = cnd; }
                        }
                    }
                    else
                    {
                        if (!st.cfg.splitMode)
                        {
                            if (x.o <= st.curSl) { exPx = x.o; cl = true; }
                            else if (x.l <= st.curSl) { exPx = st.curSl; cl = true; }
                            else if (x.o >= st.tp1) { exPx = x.o; cl = true; }
                            else if (x.h >= st.tp1) { exPx = st.tp1; cl = true; }
                        }
                        else
                        {
                            if (!st.tp1Hit)
                            {
                                if (x.o <= st.curSl || x.l <= st.curSl) { exPx = x.o <= st.curSl ? x.o : st.curSl; cl = true; }
                                else if (x.o >= st.tp1 || x.h >= st.tp1)
                                {
                                    double t1p = x.o >= st.tp1 ? x.o : st.tp1; double hq = st.qty * 0.5;
                                    double n1 = hq * (t1p - st.ent) - hq * t1p * FEE;
                                    cashEq += n1; st.rpnl += n1; st.remQ -= hq; st.tp1Hit = true; st.curSl = st.bePx; st.peakFav = x.h;
                                }
                            }
                            else
                            {
                                if (x.o <= st.curSl || x.l <= st.curSl) { exPx = x.o <= st.curSl ? x.o : st.curSl; cl = true; }
                                else if (!double.IsNaN(st.pre.atr14[idx])) { if (x.h > st.peakFav) st.peakFav = x.h; double cnd = st.peakFav - st.cfg.trailAtr * st.pre.atr14[idx]; if (cnd > st.curSl) st.curSl = cnd; }
                            }
                        }
                    }
                    if (cl)
                    {
                        double holdD = Math.Max(1.0, (x.openMs - st.pre.bars[st.eb].openMs) / 86400000.0);
                        double fc = (st.pdir == 1 && annualFunding > 0.0) ? (st.qty * st.ent * (annualFunding / 365.25) * holdD) : 0.0;
                        double net = (st.pdir == 1 ? st.remQ * (exPx - st.ent) : st.remQ * (st.ent - exPx)) - st.remQ * exPx * FEE - fc;
                        cashEq += net; st.rpnl += net; totN++;
                        if (st.rpnl > 0) { totW++; gw += st.rpnl; } else gl -= st.rpnl;
                        st.hasPos = false; symOpen[st.sym] = false;
                    }
                }
            }

            double mtm = cashEq, curNot = 0; int ac = 0;
            foreach (var st in slots) if (st.hasPos)
            {
                ac++;
                mtm += (st.pdir == 1 ? st.remQ * (st.lastPx - st.ent) : st.remQ * (st.ent - st.lastPx));
                curNot += st.remQ * st.lastPx;
            }
            double baseEq = Math.Max(100.0, mtm);

            foreach (var st in slots)
            {
                int idx; if (!st.tsMap.TryGetValue(ts, out idx)) continue;
                if (idx < 205 || idx >= st.pre.n - 1) continue;
                if (st.hasPos || symOpen[st.sym] || idx - st.lastSig < 3) continue;
                var pre = st.pre; var cfg = st.cfg; var x = pre.bars[idx];
                if (double.IsNaN(pre.e200[idx]) || double.IsNaN(pre.atr14[idx]) || pre.atr14[idx] <= 0) continue;

                bool isLev = IsLevEtf(st.sym), isInv = IsInvEtf(st.sym);
                int sigDir = 0;
                if (cfg.engType == "DC")
                {
                    if (isInv || !PassRegime1D(pre, idx, cfg.regimeMode, isLev)) continue;
                    if (cfg.useRs && !pre.rsBeatSpy[idx]) continue;
                    var hh = cfg.dcLen == 20 ? pre.hh20 : (cfg.dcLen == 30 ? pre.hh30 : (cfg.dcLen == 55 ? pre.hh55 : pre.hh40));
                    if (!double.IsNaN(hh[idx]) && !double.IsNaN(pre.e100[idx]) && x.c > hh[idx] && x.c > pre.e100[idx] && x.c > x.o) sigDir = 1;
                }
                else if (cfg.engType == "PULL")
                {
                    if (isInv || !PassRegime1D(pre, idx, cfg.regimeMode, isLev)) continue;
                    if (cfg.useRs && !pre.rsBeatSpy[idx]) continue;
                    bool trd = x.c > pre.e200[idx] && pre.e20[idx] > pre.e50[idx] && pre.e50[idx] > pre.e200[idx];
                    bool tch = x.l <= pre.e20[idx] || pre.bars[idx - 1].l <= pre.e20[idx - 1] || (!double.IsNaN(pre.rsi7[idx]) && Math.Min(pre.rsi7[idx], pre.rsi7[idx - 1]) <= cfg.rsiCut);
                    if (trd && tch && x.c > pre.e20[idx] && x.c > x.o) sigDir = 1;
                }
                else if (cfg.engType == "BEAR_SHORT")
                {
                    if (isInv || !pre.qqqBear[idx]) continue;
                    if (!double.IsNaN(pre.ll20[idx]) && x.c < pre.e200[idx] && x.c < pre.ll20[idx] && x.c < x.o) sigDir = -1;
                }
                else if (cfg.engType == "BEAR_INV")
                {
                    if (!isInv || !pre.qqqBear[idx]) continue;
                    if (!double.IsNaN(pre.hh20[idx]) && x.c > pre.e50[idx] && x.c > pre.hh20[idx] && x.c > x.o) sigDir = 1;
                }

                if (sigDir != 0)
                {
                    st.lastSig = idx;
                    if (ac >= maxSlots) { skip++; continue; }
                    double sigSl = sigDir == 1 ? (x.c - cfg.slAtr * pre.atr14[idx]) : (x.c + cfg.slAtr * pre.atr14[idx]);
                    double entPx = pre.bars[idx + 1].o;
                    double dist = sigDir == 1 ? (entPx - sigSl) : (sigSl - entPx);
                    if (dist <= 0 || dist > 4.5 * pre.atr14[idx]) continue;

                    double rd = baseEq * 0.01;
                    double q = Math.Min(rd / dist, (baseEq * 0.25) / entPx);
                    double notNew = q * entPx;
                    if (q <= 0 || curNot + notNew > baseEq * 3.0) { skip++; continue; }

                    double fee = notNew * FEE;
                    cashEq -= fee; curNot += notNew; ac++;
                    st.hasPos = true; symOpen[st.sym] = true; st.pdir = sigDir; st.sb = idx; st.eb = idx + 1;
                    st.ent = entPx; st.qty = q; st.remQ = q; st.curSl = sigSl; st.peakFav = entPx;
                    st.tp1 = entPx + cfg.tpR * dist; st.bePx = entPx * 1.0012; st.tp1Hit = false; st.rDol = rd; st.rpnl = -fee;
                }
            }

            if (mtm > peak) peak = mtm;
            double dd = (peak - mtm) / peak * 100.0; if (dd > maxDd) maxDd = dd;
            if (ac > maxC) maxC = ac;
            var dt = epoch.AddMilliseconds(ts);
            dEq[dt.Year * 10000 + dt.Month * 100 + dt.Day] = mtm;
            int y = dt.Year;
            if (!yrEq.ContainsKey(y)) yrEq[y] = new double[] { mtm, mtm }; else yrEq[y][1] = mtm;
        }

        foreach (var st in slots) if (st.hasPos)
        {
            double lx = st.pre.bars[st.pre.n - 1].c;
            double holdD = Math.Max(1.0, (st.pre.bars[st.pre.n - 1].openMs - st.pre.bars[st.eb].openMs) / 86400000.0);
            double fc = (st.pdir == 1 && annualFunding > 0.0) ? (st.qty * st.ent * (annualFunding / 365.25) * holdD) : 0.0;
            double net = (st.pdir == 1 ? st.remQ * (lx - st.ent) : st.remQ * (st.ent - lx)) - st.remQ * lx * FEE - fc;
            cashEq += net; st.rpnl += net; totN++;
            if (st.rpnl > 0) { totW++; gw += st.rpnl; } else gl -= st.rpnl;
        }

        double ret = (cashEq / initEq - 1.0) * 100.0;
        double days = tl.Count > 1 ? (tl[tl.Count - 1] - tl[0]) / 86400000.0 : 1.0;
        double cagr = (Math.Pow(Math.Max(0.01, cashEq / initEq), 365.25 / Math.Max(1.0, days)) - 1.0) * 100.0;
        double calmar = cagr / Math.Max(0.05, maxDd);
        var dv = new List<double>(dEq.Values); var dr = new List<double>();
        for (int i = 1; i < dv.Count; i++) if (dv[i - 1] > 0) dr.Add((dv[i] - dv[i - 1]) / dv[i - 1]);
        double mn = 0; foreach (double r in dr) mn += r; mn /= Math.Max(1, dr.Count);
        double vs = 0; foreach (double r in dr) vs += (r - mn) * (r - mn);
        double sd = dr.Count > 1 ? Math.Sqrt(vs / (dr.Count - 1)) : 1.0;
        double sh = sd > 0 ? (mn / sd) * Math.Sqrt(252.0) : 0.0;

        var yrRets = new List<Dictionary<string, object>>(); double prevE = initEq;
        foreach (var kv in yrEq)
        {
            double rp = prevE > 0 ? (kv.Value[1] - prevE) / prevE * 100.0 : 0.0; prevE = kv.Value[1];
            yrRets.Add(new Dictionary<string, object> { { "year", kv.Key }, { "retPct", Math.Round(rp, 2) } });
        }

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "PORT {0,-34} | N={1,4}(sk={2,3}) WR={3,4:F1}% PF={4,4:F2} Ret={5,7:+0.00;-0.00}% CAGR={6,5:+0.0;-0.0}% MaxDD={7,5:F2}% Calmar={8,4:F2} Sharpe={9,4:F2}",
            portName, totN, skip, totN > 0 ? totW * 100.0 / totN : 0, gl > 0 ? gw / gl : 99, ret, cagr, maxDd, calmar, sh));

        return new Dictionary<string, object>
        {
            { "portName", portName }, { "n", totN }, { "skipped", skip },
            { "wr", Math.Round(totN > 0 ? totW * 100.0 / totN : 0, 1) },
            { "pf", Math.Round(Math.Min(99.0, gl > 0 ? gw / gl : 99), 2) },
            { "totalRetPct", Math.Round(ret, 2) }, { "cagrPct", Math.Round(cagr, 1) },
            { "maxDdPct", Math.Round(maxDd, 2) }, { "calmar", Math.Round(calmar, 2) },
            { "sharpe", Math.Round(sh, 2) }, { "maxConcurrent", maxC }, { "byYear", yrRets }
        };
    }

    // ---- Module 4: 24H-Aware 4H Research Simulator ----
    static SymRes Sim4H(string sym, string grp, string cn, Pre4H pre, string mode, int bbLen, double annualFunding)
    {
        int n = pre.n; var bars = pre.bars;
        int startB = Math.Min(210, Math.Max(0, n - 2));
        double eq = 10000.0, peak = 10000.0, maxDd = 0, gw = 0, gl = 0, sumR = 0, sumHold = 0;
        var res = new SymRes { sym = sym, grp = grp, cn = cn, bars = n };
        if (IsInvEtf(sym)) return res;

        bool hasPos = false;
        int sb = -1, eb = -1, lastSig = -999;
        double ent = 0, qty = 0, curSl = 0, initSl = 0, tp1 = 0, peakFav = 0, rDol = 0, rpnl = 0;
        var bbM = bbLen == 24 ? pre.bb24M : pre.bb42M;
        var bbS = bbLen == 24 ? pre.bb24S : pre.bb42S;

        for (int i = startB; i < n - 1; i++)
        {
            var x = bars[i];
            if (hasPos && i > eb)
            {
                bool cl = false; double exPx = double.NaN; string rsn = "";
                if (mode == "H4_A")
                {
                    if (x.o <= curSl || x.l <= curSl) { exPx = x.o <= curSl ? x.o : curSl; rsn = "宽止损/追踪出场"; cl = true; }
                    else if (pre.dReady[i])
                    {
                        if (x.h > peakFav) peakFav = x.h;
                        double cand = peakFav - 2.5 * pre.dAtr14[i];
                        if (cand > curSl) curSl = cand;
                    }
                }
                else // H4_C (BB channel mean-reversion in regular hours)
                {
                    if (x.o <= curSl) { exPx = x.o; rsn = "跳空止损"; cl = true; }
                    else if (x.l <= curSl) { exPx = curSl; rsn = "触发止损"; cl = true; }
                    else if (x.o >= tp1) { exPx = x.o; rsn = "跳空止盈"; cl = true; }
                    else if (x.h >= tp1) { exPx = tp1; rsn = "固定止盈"; cl = true; }
                }

                if (cl)
                {
                    if (eb != sb + 1 || i <= eb) { LookaheadViolations++; throw new Exception("4H Lookahead"); }
                    if (pre.dRefKey[sb] >= bars[sb].utcKey) { LookaheadViolations++; throw new Exception("4H Daily Lookahead"); }

                    double holdD = Math.Max(0.2, (x.openMs - bars[eb].openMs) / 86400000.0);
                    double fc = annualFunding > 0 ? (qty * ent * (annualFunding / 365.25) * holdD) : 0.0;
                    rpnl += qty * (exPx - ent) - qty * exPx * FEE - fc;
                    eq += rpnl; if (eq > peak) peak = eq;
                    double dd = (peak - eq) / peak * 100.0; if (dd > maxDd) maxDd = dd;
                    double rM = rDol > 0 ? rpnl / rDol : 0;
                    res.trades.Add(new Tr { sym = sym, grp = grp, cn = cn, engine = mode, year = bars[sb].bjtYear, dir = 1, sigBar = sb, entryBar = eb, exitBar = i, sigMs = bars[sb].openMs, entry = ent, sl = initSl, exit = exPx, pnl = rpnl, rMult = rM, win = rpnl > 0, reason = rsn, holdDays = holdD });
                    res.n++; if (rpnl > 0) { res.wins++; gw += rpnl; } else gl -= rpnl;
                    sumR += rM; sumHold += holdD; hasPos = false;
                }
            }

            if (hasPos || i - lastSig < 4) continue;
            // Core US regular session filter: skip weekends and thin overnight bars (keep UTC 12:00 & 16:00 open 4H bars)
            if (x.utcDay == 0 || x.utcDay == 6) continue;
            bool isCoreSession = (x.utcHour == 12 || x.utcHour == 16);
            if (!isCoreSession) continue;
            if (!pre.dReady[i] || !pre.dQqqBull[i]) continue;

            bool fire = false; double sigSl = 0; double eff = 0;
            if (mode == "H4_A")
            {
                if (pre.dBull2050200[i] && !double.IsNaN(pre.hh20[i]) && x.c > pre.hh20[i] && x.c > x.o)
                {
                    eff = pre.dAtr14[i]; sigSl = x.c - 1.8 * eff; fire = true;
                }
            }
            else if (mode == "H4_C")
            {
                if (double.IsNaN(bbM[i]) || double.IsNaN(bbS[i]) || double.IsNaN(pre.atr14[i]) || double.IsNaN(pre.atr42[i]) || double.IsNaN(pre.rsi7[i])) continue;
                eff = Math.Max(pre.atr14[i], pre.atr42[i]); if (eff <= 0) continue;
                if ((1.8 * bbS[i] / eff) < 1.6) continue;
                double lo = bbM[i] - 1.8 * bbS[i], lo1 = bbM[i - 1] - 1.8 * bbS[i - 1];
                if (pre.dBull1034[i] && (x.l <= lo || bars[i - 1].l <= lo1) && Math.Min(pre.rsi7[i], pre.rsi7[i - 1]) <= 35.0 && x.c > lo && x.c > x.o && pre.rsi7[i] > pre.rsi7[i - 1])
                {
                    sigSl = x.c - 2.5 * eff; fire = true;
                }
            }

            if (fire)
            {
                lastSig = i;
                double entPx = bars[i + 1].o;
                double dist = entPx - sigSl;
                if (dist <= 0 || dist > 4.0 * eff) continue;
                double rd = eq * 0.01;
                double q = Math.Min(rd / dist, (eq * 0.999) / (entPx * (1.0 + FEE)));
                if (q <= 0) continue;
                hasPos = true; sb = i; eb = i + 1; ent = entPx; qty = q; curSl = sigSl; initSl = sigSl; peakFav = entPx;
                tp1 = entPx + 1.5 * dist; rDol = rd; rpnl = -(q * entPx * FEE);
            }
        }

        res.wr = res.n > 0 ? Math.Round(res.wins * 100.0 / res.n, 1) : 0;
        res.pf = Math.Round(Math.Min(99.0, gl > 0 ? gw / gl : (gw > 0 ? 99.0 : 0)), 2);
        res.expR = res.n > 0 ? Math.Round(sumR / res.n, 3) : 0;
        res.sumR = Math.Round(sumR, 2);
        res.retPct = Math.Round((eq / 10000.0 - 1.0) * 100.0, 2);
        res.maxDdPct = Math.Round(maxDd, 2);
        return res;
    }

    public static void MainRun(string tenDir, string longDir, string scaleDir, string metaJson, string outJsonPath)
    {
        var ser = new JavaScriptSerializer(); ser.MaxJsonLength = 67108864;
        var mo = ser.Deserialize<Dictionary<string, object>>(metaJson);
        var vixObj = (Dictionary<string, object>)mo["vix"];
        var items = (System.Collections.ArrayList)mo["items"];

        var vixBars = LoadCsv(Path.Combine(tenDir, (string)vixObj["csv"]));
        var qqqBars = LoadCsv(Path.Combine(tenDir, "etf_QQQUSDT_1d.csv"));
        var spyBars = LoadCsv(Path.Combine(tenDir, "etf_SPYUSDT_1d.csv"));

        var us20 = new List<string>(); var etf8 = new List<string>(); var etfPos6 = new List<string>(); var all28 = new List<string>();
        var grpMap = new Dictionary<string, string>(); var cnMap = new Dictionary<string, string>();
        var pre1DMap = new Dictionary<string, Pre1D>();
        var preYh4HMap = new Dictionary<string, Pre4H>();
        var preBn4HMap = new Dictionary<string, Pre4H>();

        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"], grp = (string)it["group"], cn = (string)it["cnName"];
            all28.Add(sym); grpMap[sym] = grp; cnMap[sym] = cn;
            if (grp == "us") us20.Add(sym);
            else { etf8.Add(sym); if (!IsInvEtf(sym)) etfPos6.Add(sym); }

            var b1d = LoadCsv(Path.Combine(tenDir, (string)it["csv10y1d"]));
            var p1d = BuildPre1D(b1d, qqqBars, spyBars, vixBars);
            pre1DMap[sym] = p1d;

            var bYh4 = LoadCsv(Path.Combine(longDir, (string)it["yahooCsv4h"]));
            preYh4HMap[sym] = BuildPre4H(bYh4, p1d);

            var bBn4 = LoadCsv(Path.Combine(scaleDir, (string)it["scaleCsv4h"]));
            preBn4HMap[sym] = BuildPre4H(bBn4, p1d);
        }

        // ==================== MODULE 1: MACRO REGIME & BEAR PK (10Y 1D, 8% FUNDING) ====================
        Console.WriteLine("==== [模块 1] 10年日线大盘牛熊体制消融 & 熊市应对 PK (年化8%合约费率) ====");
        var mod1Out = new List<Dictionary<string, object>>();
        var regNames = new string[] { "R0_无大盘开关", "R1_QQQ站稳EMA200", "R2_QQQ+SPY双共振", "R3_QQQ+VIX低于30", "R4_三态体制护盾" };
        for (int rm = 0; rm <= 4; rm++)
        {
            var cfg = new Cfg1D { engType = "DC", regimeMode = rm, dcLen = 40, slAtr = 2.0, trailAtr = 3.5, annualFunding = 0.08 };
            var trs = new List<Tr>();
            foreach (var s in all28) trs.AddRange(Sim1D(s, grpMap[s], cnMap[s], pre1DMap[s], cfg).trades);
            mod1Out.Add(SummarizeTrades(regNames[rm] + "(DC40)", trs, 5, 2021));
        }
        // Bear PK
        var bearShortCfg = new Cfg1D { engType = "BEAR_SHORT", regimeMode = 4, dcLen = 20, slAtr = 2.0, trailAtr = 3.0, annualFunding = 0.08 };
        var bsTrs = new List<Tr>(); foreach (var s in all28) bsTrs.AddRange(Sim1D(s, grpMap[s], cnMap[s], pre1DMap[s], bearShortCfg).trades);
        mod1Out.Add(SummarizeTrades("熊市解锁·弱势正股做空", bsTrs, 5, 2021));

        var bearInvCfg = new Cfg1D { engType = "BEAR_INV", regimeMode = 4, dcLen = 20, slAtr = 2.0, trailAtr = 3.0, annualFunding = 0.08 };
        var biTrs = new List<Tr>(); foreach (var s in etf8) biTrs.AddRange(Sim1D(s, grpMap[s], cnMap[s], pre1DMap[s], bearInvCfg).trades);
        mod1Out.Add(SummarizeTrades("熊市解锁·做多反向基金SQQQ/SOXS", biTrs, 5, 2021));

        // ==================== MODULE 2: 1D DUAL ENGINE ABLATION & PLATEAU (10Y 1D, 8% FUNDING) ====================
        Console.WriteLine("\n==== [模块 2] 10年日线双引擎参数高原 & 相对强度消融 (三态体制 + 8%费率) ====");
        var mod2Out = new List<Dictionary<string, object>>();
        int[] dcLens = { 20, 30, 40, 55 };
        foreach (int dl in dcLens)
        {
            var cfg = new Cfg1D { engType = "DC", regimeMode = 4, dcLen = dl, slAtr = 2.0, trailAtr = 3.5, annualFunding = 0.08 };
            var trs = new List<Tr>(); foreach (var s in us20) trs.AddRange(Sim1D(s, "us", cnMap[s], pre1DMap[s], cfg).trades);
            mod2Out.Add(SummarizeTrades("引擎A·美股20·DC" + dl + "_T3.5", trs, 5, 2021));
        }
        double[] trails = { 2.5, 3.0, 3.5 };
        foreach (double trM in trails)
        {
            var cfg = new Cfg1D { engType = "DC", regimeMode = 4, dcLen = 40, slAtr = 2.0, trailAtr = trM, annualFunding = 0.08 };
            var trs = new List<Tr>(); foreach (var s in us20) trs.AddRange(Sim1D(s, "us", cnMap[s], pre1DMap[s], cfg).trades);
            mod2Out.Add(SummarizeTrades("引擎A·美股20·DC40_T" + trM.ToString("F1", CultureInfo.InvariantCulture), trs, 5, 2021));
        }
        var dcRsCfg = new Cfg1D { engType = "DC", regimeMode = 4, dcLen = 40, slAtr = 2.0, trailAtr = 3.5, useRs = true, annualFunding = 0.08 };
        var dcRsTrs = new List<Tr>(); foreach (var s in us20) dcRsTrs.AddRange(Sim1D(s, "us", cnMap[s], pre1DMap[s], dcRsCfg).trades);
        mod2Out.Add(SummarizeTrades("引擎A·美股20·DC40+RS强于大盘", dcRsTrs, 5, 2021));

        // Engine B (Pullback)
        var pull20 = new Cfg1D { engType = "PULL", regimeMode = 4, slAtr = 2.0, tpR = 2.0, rsiCut = 40, annualFunding = 0.08 };
        var pull25 = new Cfg1D { engType = "PULL", regimeMode = 4, slAtr = 2.0, tpR = 2.5, rsiCut = 40, annualFunding = 0.08 };
        var pullSp = new Cfg1D { engType = "PULL", regimeMode = 4, slAtr = 2.0, tpR = 1.5, trailAtr = 2.5, rsiCut = 40, splitMode = true, annualFunding = 0.08 };
        var p20T = new List<Tr>(); foreach (var s in us20) p20T.AddRange(Sim1D(s, "us", cnMap[s], pre1DMap[s], pull20).trades);
        var p25T = new List<Tr>(); foreach (var s in us20) p25T.AddRange(Sim1D(s, "us", cnMap[s], pre1DMap[s], pull25).trades);
        var pSpT = new List<Tr>(); foreach (var s in us20) pSpT.AddRange(Sim1D(s, "us", cnMap[s], pre1DMap[s], pullSp).trades);
        mod2Out.Add(SummarizeTrades("引擎B·美股20·回踩固定2.0R", p20T, 5, 2021));
        mod2Out.Add(SummarizeTrades("引擎B·美股20·回踩固定2.5R", p25T, 5, 2021));
        mod2Out.Add(SummarizeTrades("引擎B·美股20·回踩1.5R分批追踪", pSpT, 5, 2021));

        // ==================== MODULE 3: ETF SPECIAL & TQQQ/SOXL vs QQQ/SMH TOOL PK ====================
        Console.WriteLine("\n==== [模块 3] 美股基金专项 & TQQQ/SOXL vs QQQ/SMH 10年工具选型终极对比 ====");
        var mod3Out = new List<Dictionary<string, object>>();
        var etfDcCfg = new Cfg1D { engType = "DC", regimeMode = 4, dcLen = 40, slAtr = 2.0, trailAtr = 3.5, annualFunding = 0.08 };
        var etfPuCfg = new Cfg1D { engType = "PULL", regimeMode = 4, slAtr = 2.0, tpR = 2.5, rsiCut = 40, annualFunding = 0.08 };
        var eDcT = new List<Tr>(); foreach (var s in etfPos6) eDcT.AddRange(Sim1D(s, "etf", cnMap[s], pre1DMap[s], etfDcCfg).trades);
        var ePuT = new List<Tr>(); foreach (var s in etfPos6) ePuT.AddRange(Sim1D(s, "etf", cnMap[s], pre1DMap[s], etfPuCfg).trades);
        mod3Out.Add(SummarizeTrades("正向基金6只·引擎A(DC40+三态)", eDcT, 5, 2021));
        mod3Out.Add(SummarizeTrades("正向基金6只·引擎B(回踩2.5R+三态)", ePuT, 5, 2021));

        // Tool PK: TQQQ vs QQQ(3x cap) & SOXL vs SMH(3x cap) across 0% / 8% / 15% funding
        var toolPk = new List<Dictionary<string, object>>();
        double[] fRates = { 0.0, 0.08, 0.15 };
        string[] toolSyms = { "QQQUSDT", "TQQQUSDT", "SMHUSDT", "SOXLUSDT" };
        foreach (double fr in fRates)
        {
            foreach (var ts in toolSyms)
            {
                double levCap = (ts == "QQQUSDT" || ts == "SMHUSDT") ? 3.0 : 1.0;
                var cA = new Cfg1D { engType = "DC", regimeMode = 4, dcLen = 40, slAtr = 2.0, trailAtr = 3.5, annualFunding = fr, maxLevCap = levCap };
                var cB = new Cfg1D { engType = "PULL", regimeMode = 4, slAtr = 2.0, tpR = 2.5, rsiCut = 40, annualFunding = fr, maxLevCap = levCap };
                var rA = Sim1D(ts, "etf", cnMap[ts], pre1DMap[ts], cA);
                var rB = Sim1D(ts, "etf", cnMap[ts], pre1DMap[ts], cB);
                toolPk.Add(new Dictionary<string, object> {
                    { "sym", ts }, { "cn", cnMap[ts] }, { "fundingPct", (int)(fr * 100) }, { "levCap", levCap },
                    { "dcN", rA.n }, { "dcWr", rA.wr }, { "dcPf", rA.pf }, { "dcRet", rA.retPct }, { "dcDd", rA.maxDdPct },
                    { "pullN", rB.n }, { "pullWr", rB.wr }, { "pullPf", rB.pf }, { "pullRet", rB.retPct }, { "pullDd", rB.maxDdPct }
                });
            }
        }

        // ==================== MODULE 4: 24H-AWARE 4H SPECIAL RESEARCH ====================
        Console.WriteLine("\n==== [模块 4] 面向未来 24H 美股交易的 4H 专项攻坚 (双轨验真 + 8%费率) ====");
        var mod4Out = new List<Dictionary<string, object>>();
        var h4aYh = new List<Tr>(); var h4aBn = new List<Tr>();
        var h4cYh24 = new List<Tr>(); var h4cYh42 = new List<Tr>(); var h4cBn42 = new List<Tr>();
        foreach (var s in all28)
        {
            h4aYh.AddRange(Sim4H(s, grpMap[s], cnMap[s], preYh4HMap[s], "H4_A", 42, 0.08).trades);
            h4aBn.AddRange(Sim4H(s, grpMap[s], cnMap[s], preBn4HMap[s], "H4_A", 42, 0.08).trades);
        }
        foreach (var s in etfPos6)
        {
            h4cYh24.AddRange(Sim4H(s, "etf", cnMap[s], preYh4HMap[s], "H4_C", 24, 0.08).trades);
            h4cYh42.AddRange(Sim4H(s, "etf", cnMap[s], preYh4HMap[s], "H4_C", 42, 0.08).trades);
            h4cBn42.AddRange(Sim4H(s, "etf", cnMap[s], preBn4HMap[s], "H4_C", 42, 0.08).trades);
        }
        mod4Out.Add(SummarizeTrades("H4_A正盘宽止损·Yahoo2.9年(28)", h4aYh, 3, 2024));
        mod4Out.Add(SummarizeTrades("H4_A正盘宽止损·币安24x7(28)", h4aBn, 3, 2026));
        mod4Out.Add(SummarizeTrades("H4_C基金波段BB24·Yahoo2.9年", h4cYh24, 3, 2024));
        mod4Out.Add(SummarizeTrades("H4_C基金波段BB42·Yahoo2.9年", h4cYh42, 3, 2024));
        mod4Out.Add(SummarizeTrades("H4_C基金波段BB42·币安24x7", h4cBn42, 3, 2026));

        // ==================== SHARED-ACCOUNT 10Y PORTFOLIOS (0% / 8% / 15% FUNDING) ====================
        Console.WriteLine("\n==== [10 年共享资金组合模拟 · 三档合约资金费率压测] ====");
        var ports = new List<Dictionary<string, object>>();
        var bestA = new Cfg1D { engType = "DC", regimeMode = 4, dcLen = 40, slAtr = 2.0, trailAtr = 3.5 };
        var bestB = new Cfg1D { engType = "PULL", regimeMode = 4, slAtr = 2.0, tpR = 2.5, rsiCut = 40 };
        var bestBSp = new Cfg1D { engType = "PULL", regimeMode = 4, slAtr = 2.0, tpR = 1.5, trailAtr = 2.5, rsiCut = 40, splitMode = true };
        var bearInv = new Cfg1D { engType = "BEAR_INV", regimeMode = 4, dcLen = 20, slAtr = 2.0, trailAtr = 3.0 };

        foreach (double fr in fRates)
        {
            string tag = fr == 0 ? "0%现货" : ((int)(fr * 100) + "%费率");
            ports.Add(RunPort1D("纯引擎A(DC40·28全池·6仓)·" + tag, all28, pre1DMap, grpMap, new List<Cfg1D> { bestA }, 6, fr));
            ports.Add(RunPort1D("纯引擎B(回踩2.5R·28全池·6仓)·" + tag, all28, pre1DMap, grpMap, new List<Cfg1D> { bestB }, 6, fr));
            ports.Add(RunPort1D("双引擎A+B(28全池·6仓)·" + tag, all28, pre1DMap, grpMap, new List<Cfg1D> { bestA, bestB }, 6, fr));
            ports.Add(RunPort1D("双引擎A+B(28全池·4仓)·" + tag, all28, pre1DMap, grpMap, new List<Cfg1D> { bestA, bestB }, 4, fr));
        }
        ports.Add(RunPort1D("双引擎A+B分批追踪(28全池·6仓)·8%费率", all28, pre1DMap, grpMap, new List<Cfg1D> { bestA, bestBSp }, 6, 0.08));
        ports.Add(RunPort1D("双引擎A+B+熊市反向基金(28·6仓)·8%费率", all28, pre1DMap, grpMap, new List<Cfg1D> { bestA, bestB, bearInv }, 6, 0.08));
        ports.Add(RunPort1D("纯美股正股20·双引擎A+B(4仓)·8%费率", us20, pre1DMap, grpMap, new List<Cfg1D> { bestA, bestB }, 4, 0.08));
        ports.Add(RunPort1D("纯正向基金6·双引擎A+B(3仓)·8%费率", etfPos6, pre1DMap, grpMap, new List<Cfg1D> { bestA, bestB }, 3, 0.08));

        // ==================== PER-SYMBOL 10Y HEALTH CHECK (28 SYMBOLS, 8% FUNDING) ====================
        var perSym = new List<Dictionary<string, object>>();
        var cfgA8 = new Cfg1D { engType = "DC", regimeMode = 4, dcLen = 40, slAtr = 2.0, trailAtr = 3.5, annualFunding = 0.08 };
        var cfgB8 = new Cfg1D { engType = "PULL", regimeMode = 4, slAtr = 2.0, tpR = 2.5, rsiCut = 40, annualFunding = 0.08 };
        foreach (var s in all28)
        {
            var rA = Sim1D(s, grpMap[s], cnMap[s], pre1DMap[s], cfgA8);
            var rB = Sim1D(s, grpMap[s], cnMap[s], pre1DMap[s], cfgB8);
            double oosRA = 0, oosRB = 0;
            foreach (var t in rA.trades) if (t.year >= 2022) oosRA += t.rMult;
            foreach (var t in rB.trades) if (t.year >= 2022) oosRB += t.rMult;
            perSym.Add(new Dictionary<string, object> {
                { "sym", s }, { "grp", grpMap[s] }, { "cn", cnMap[s] }, { "bars", rA.bars },
                { "aN", rA.n }, { "aWr", rA.wr }, { "aPf", rA.pf }, { "aSumR", rA.sumR }, { "aEx2R", rA.exTop2R }, { "aOosR", Math.Round(oosRA, 2) }, { "aRet", rA.retPct }, { "aDd", rA.maxDdPct },
                { "bN", rB.n }, { "bWr", rB.wr }, { "bPf", rB.pf }, { "bSumR", rB.sumR }, { "bEx2R", rB.exTop2R }, { "bOosR", Math.Round(oosRB, 2) }, { "bRet", rB.retPct }, { "bDd", rB.maxDdPct },
                { "combSumR", Math.Round(rA.sumR + rB.sumR, 2) }, { "combOosR", Math.Round(oosRA + oosRB, 2) }
            });
        }

        var root = new Dictionary<string, object>
        {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) },
            { "lookaheadViolations", LookaheadViolations },
            { "module1RegimeBear", mod1Out },
            { "module2DualEngine", mod2Out },
            { "module3EtfSpecial", mod3Out },
            { "module3ToolPk", toolPk },
            { "module4H4Research", mod4Out },
            { "portfolios", ports },
            { "perSymbol10y", perSym }
        };

        File.WriteAllText(outJsonPath, ser.Serialize(root), new UTF8Encoding(false));
        Console.WriteLine("\nUS_CORE_V1_DONE -> " + outJsonPath + " | LookaheadViolations=" + LookaheadViolations);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions"
[UsCoreV1Engine]::MainRun($TenDir, $LongDir, $ScaleDir, $metaRaw, $OutJson)
