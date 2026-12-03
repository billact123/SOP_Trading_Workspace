# SOP_US_v2 美股全天候核心架构（37 标的跨板块 + 基金双层 + 熊市空头引擎D + 动态风险刹车器）10 年消融与终极 PK 引擎
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_us_v2.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataRoot    = Join-Path $BacktestDir "data"
$MetaPath    = Join-Path $BacktestDir "data\us_v2_expand\meta_37.json"
$OutJson     = Join-Path $BacktestDir "results_us_v2.json"

if (-not (Test-Path $MetaPath)) { throw "未找到 37 标的元数据: $MetaPath" }
$metaRaw = Get-Content $MetaPath -Raw -Encoding UTF8

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Web.Script.Serialization;

public class UsCoreV2Engine
{
    public const double FEE = 0.0005;
    public static int LookaheadViolations = 0;

    public struct Bar { public long openMs; public double o, h, l, c, v; public int utcKey, bjtYear; }

    public class Tr
    {
        public string sym, cat, engine;
        public int year, dir, sb, eb, xb;
        public long sigMs;
        public double rMult, pnl, holdD;
        public bool win;
    }

    public class Pre
    {
        public int n; public Bar[] bars;
        public double[] c, h, l, sma5, ema20, ema50, ema100, ema200, atr14, rsi2, rsi7, hh40, ret63, vol20;
        public bool[] rsBeatSpy, rsWeakSpy;
        // 4-State Macro Regime: 2=StrongBull (QQQ>E50>E200 & VIX<28), 1=EarlyWarn (QQQ>E200 & (QQQ<E50 or VIX>=28)), -1=DeepBear (QQQ<E200 & E50<E200), 0=Transition
        public int[] regime, macroRefKey;
        public double[] vixArr;
    }

    static double[] Sma(double[] a, int len)
    {
        int n = a.Length; var o = new double[n]; for (int i = 0; i < n; i++) o[i] = double.NaN;
        double s = 0; int vc = 0;
        for (int i = 0; i < n; i++) { double x = a[i]; if (!double.IsNaN(x)) { s += x; vc++; } else { s = 0; vc = 0; continue; } if (i >= len && !double.IsNaN(a[i - len])) s -= a[i - len]; if (vc >= len) o[i] = s / len; }
        return o;
    }

    static double[] Ema(double[] a, int len)
    {
        int n = a.Length; var o = new double[n]; for (int i = 0; i < n; i++) o[i] = double.NaN;
        double k = 2.0 / (len + 1.0), s = 0; int c = 0; bool sd = false;
        for (int i = 0; i < n; i++) { double x = a[i]; if (double.IsNaN(x)) { s = 0; c = 0; sd = false; continue; } if (!sd) { s += x; c++; if (c == len) { o[i] = s / len; sd = true; } } else o[i] = k * x + (1.0 - k) * o[i - 1]; }
        return o;
    }

    static double[] Rma(double[] a, int len)
    {
        int n = a.Length; var o = new double[n]; for (int i = 0; i < n; i++) o[i] = double.NaN;
        double s = 0; int c = 0; bool sd = false;
        for (int i = 0; i < n; i++) { double x = a[i]; if (double.IsNaN(x)) { s = 0; c = 0; sd = false; continue; } if (!sd) { s += x; c++; if (c == len) { o[i] = s / len; sd = true; } } else o[i] = (o[i - 1] * (len - 1) + x) / len; }
        return o;
    }

    static double[] Atr(Bar[] b, int len)
    {
        int n = b.Length; var tr = new double[n];
        for (int i = 0; i < n; i++) tr[i] = i == 0 ? (b[i].h - b[i].l) : Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - b[i - 1].c), Math.Abs(b[i].l - b[i - 1].c)));
        return Rma(tr, len);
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

    static double[] HighestPrev(double[] a, int len)
    {
        int n = a.Length; var o = new double[n];
        for (int i = 0; i < n; i++) { if (i < len) { o[i] = double.NaN; continue; } double m = double.MinValue; for (int j = i - len; j < i; j++) if (a[j] > m) m = a[j]; o[i] = m; }
        return o;
    }

    static double[] RetN(double[] c, int len)
    {
        int n = c.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = (i >= len && c[i - len] > 0) ? (c[i] / c[i - len] - 1.0) : double.NaN;
        return o;
    }

    static double[] AnnVol(double[] c, int len)
    {
        int n = c.Length; var r = new double[n]; var o = new double[n];
        for (int i = 0; i < n; i++) { r[i] = (i > 0 && c[i - 1] > 0) ? (c[i] / c[i - 1] - 1.0) : double.NaN; o[i] = double.NaN; }
        for (int i = len; i < n; i++)
        {
            double s = 0; for (int j = i - len + 1; j <= i; j++) s += r[j];
            double m = s / len, v = 0; for (int j = i - len + 1; j <= i; j++) v += (r[j] - m) * (r[j] - m);
            o[i] = Math.Sqrt(v / (len - 1)) * Math.Sqrt(252.0);
        }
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
        var lines = File.ReadAllLines(p); var list = new List<Bar>(lines.Length);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++)
        {
            string ln = lines[i].Trim(); if (ln.Length == 0) continue;
            var f = ln.Split(','); if (f.Length < 7) continue;
            long oms = long.Parse(f[0], CultureInfo.InvariantCulture);
            var dt = epoch.AddMilliseconds(oms);
            list.Add(new Bar { openMs = oms, o = double.Parse(f[2], CultureInfo.InvariantCulture), h = double.Parse(f[3], CultureInfo.InvariantCulture), l = double.Parse(f[4], CultureInfo.InvariantCulture), c = double.Parse(f[5], CultureInfo.InvariantCulture), v = double.Parse(f[6], CultureInfo.InvariantCulture), utcKey = dt.Year * 10000 + dt.Month * 100 + dt.Day, bjtYear = dt.AddHours(8).Year });
        }
        return list.ToArray();
    }

    static Pre BuildPre(Bar[] bars, Bar[] qqqBars, Bar[] spyBars, Bar[] vixBars)
    {
        int n = bars.Length; var c = new double[n]; var h = new double[n]; var l = new double[n];
        for (int i = 0; i < n; i++) { c[i] = bars[i].c; h[i] = bars[i].h; l[i] = bars[i].l; }
        int nq = qqqBars.Length; var qc = new double[nq]; for (int i = 0; i < nq; i++) qc[i] = qqqBars[i].c;
        var qe50 = Ema(qc, 50); var qe200 = Ema(qc, 200);
        int ns = spyBars.Length; var sc = new double[ns]; for (int i = 0; i < ns; i++) sc[i] = spyBars[i].c;
        var sRet63 = RetN(sc, 63);
        int nv = vixBars.Length;

        var p = new Pre { n = n, bars = bars, c = c, h = h, l = l, sma5 = Sma(c, 5), ema20 = Ema(c, 20), ema50 = Ema(c, 50), ema100 = Ema(c, 100), ema200 = Ema(c, 200), atr14 = Atr(bars, 14), rsi2 = Rsi(c, 2), rsi7 = Rsi(c, 7), hh40 = HighestPrev(h, 40), ret63 = RetN(c, 63), vol20 = AnnVol(c, 20), rsBeatSpy = new bool[n], rsWeakSpy = new bool[n], regime = new int[n], macroRefKey = new int[n], vixArr = new double[n] };
        int pq = -1, ps = -1, pv = -1;
        for (int i = 0; i < n; i++)
        {
            int key = bars[i].utcKey;
            while (pq + 1 < nq && qqqBars[pq + 1].utcKey <= key) pq++;
            while (ps + 1 < ns && spyBars[ps + 1].utcKey <= key) ps++;
            while (pv + 1 < nv && vixBars[pv + 1].utcKey <= key) pv++;
            p.macroRefKey[i] = pq >= 0 ? qqqBars[pq].utcKey : -1;
            double vix = pv >= 0 ? vixBars[pv].c : 18.0;
            p.vixArr[i] = vix;
            if (pq >= 0 && !double.IsNaN(qe50[pq]) && !double.IsNaN(qe200[pq]))
            {
                bool bear = qc[pq] < qe200[pq] && qe50[pq] < qe200[pq];
                bool sbull = qc[pq] > qe50[pq] && qe50[pq] > qe200[pq] && vix < 28.0;
                bool warn = !bear && !sbull;
                p.regime[i] = bear ? -1 : (sbull ? 2 : (warn ? 1 : 0));
            }
            if (ps >= 0 && !double.IsNaN(p.ret63[i]) && !double.IsNaN(sRet63[ps]))
            {
                p.rsBeatSpy[i] = p.ret63[i] >= sRet63[ps];
                p.rsWeakSpy[i] = p.ret63[i] < sRet63[ps] - 0.05;
            }
        }
        return p;
    }

    static Dictionary<string, object> SummarizeTrs(string label, List<Tr> trs)
    {
        int n = 0, w = 0; double gw = 0, gl = 0, sumR = 0, isGw = 0, isGl = 0, oosGw = 0, oosGl = 0, sumH = 0;
        var cl = new Dictionary<long, List<double>>();
        foreach (var t in trs)
        {
            n++; if (t.win) { w++; gw += t.rMult; } else gl -= t.rMult;
            sumR += t.rMult; sumH += t.holdD;
            if (t.year <= 2021) { if (t.rMult > 0) isGw += t.rMult; else isGl -= t.rMult; }
            else { if (t.rMult > 0) oosGw += t.rMult; else oosGl -= t.rMult; }
            long cid = (t.sigMs / 86400000L) / 5;
            if (!cl.ContainsKey(cid)) cl[cid] = new List<double>();
            cl[cid].Add(t.rMult);
        }
        var cm = new List<double>(); foreach (var kv in cl) { double s = 0; foreach (double x in kv.Value) s += x; cm.Add(s / kv.Value.Count); }
        int nc = cm.Count; double m = 0; foreach (double x in cm) m += x; m = nc > 0 ? m / nc : 0;
        double v = 0; foreach (double x in cm) v += (x - m) * (x - m);
        double sd = nc > 1 ? Math.Sqrt(v / (nc - 1)) : 1.0;
        double tc = nc > 1 && sd > 0 ? (m / (sd / Math.Sqrt(nc))) : 0;
        double pf = gl > 0 ? gw / gl : (gw > 0 ? 99 : 0), isPf = isGl > 0 ? isGw / isGl : (isGw > 0 ? 99 : 0), oosPf = oosGl > 0 ? oosGw / oosGl : (oosGw > 0 ? 99 : 0);
        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "{0,-28} | n={1,4}(簇={2,3}) WR={3,4:F1}% PF={4,4:F2} E={5,6:+0.000;-0.000}R SumR={6,7:+0.0;-0.0}R | IS:{7,4:F2} OOS:{8,4:F2} | p={9:F4} Hold={10,4:F1}d",
            label, n, nc, n > 0 ? w * 100.0 / n : 0, Math.Min(99, pf), n > 0 ? sumR / n : 0, sumR, Math.Min(99, isPf), Math.Min(99, oosPf), NormSf(tc), n > 0 ? sumH / n : 0));
        return new Dictionary<string, object> {
            { "label", label }, { "n", n }, { "clusters", nc }, { "wr", Math.Round(n > 0 ? w * 100.0 / n : 0, 1) },
            { "pf", Math.Round(Math.Min(99, pf), 2) }, { "expR", Math.Round(n > 0 ? sumR / n : 0, 3) },
            { "sumR", Math.Round(sumR, 2) }, { "isPf", Math.Round(Math.Min(99, isPf), 2) }, { "oosPf", Math.Round(Math.Min(99, oosPf), 2) },
            { "clustP", Math.Round(NormSf(tc), 5) }, { "avgHold", Math.Round(n > 0 ? sumH / n : 0, 1) }
        };
    }

    // ---- Ablation 1: Engine A single-symbol tests ----
    static List<Tr> SimEngA(string sym, string cat, Pre pre, double maxExtAtr, double beTriggerR, double beHalfFrac, bool tightOnWarn, double annualFunding)
    {
        var list = new List<Tr>(); double eq = 10000.0;
        bool hasPos = false, beHit = false; int sb = -1, eb = -1, lastSig = -999;
        double ent = 0, qty = 0, remQ = 0, curSl = 0, bePx = 0, tpBe = 0, peakFav = 0, rDol = 0, rpnl = 0;

        for (int i = Math.Min(205, Math.Max(0, pre.n - 2)); i < pre.n - 1; i++)
        {
            var x = pre.bars[i];
            if (hasPos && i > eb)
            {
                bool cl = false; double exPx = double.NaN;
                if (x.o <= curSl || x.l <= curSl) { exPx = x.o <= curSl ? x.o : curSl; cl = true; }
                else
                {
                    if (!beHit && beTriggerR > 0 && (x.o >= tpBe || x.h >= tpBe))
                    {
                        double bpx = x.o >= tpBe ? x.o : tpBe;
                        double pq = qty * beHalfFrac;
                        rpnl += pq * (bpx - ent) - pq * bpx * FEE;
                        remQ -= pq; beHit = true; if (bePx > curSl) curSl = bePx;
                    }
                    if (!double.IsNaN(pre.atr14[i]))
                    {
                        if (x.h > peakFav) peakFav = x.h;
                        double trMult = (tightOnWarn && pre.regime[i] <= 1) ? 2.2 : 3.5;
                        double cnd = peakFav - trMult * pre.atr14[i];
                        if (cnd > curSl) curSl = cnd;
                    }
                }
                if (cl)
                {
                    double holdD = Math.Max(1.0, (x.openMs - pre.bars[eb].openMs) / 86400000.0);
                    double fc = annualFunding > 0 ? (qty * ent * (annualFunding / 365.25) * holdD) : 0.0;
                    rpnl += remQ * (exPx - ent) - remQ * exPx * FEE - fc;
                    eq += rpnl;
                    list.Add(new Tr { sym = sym, cat = cat, engine = "A", year = pre.bars[sb].bjtYear, dir = 1, sb = sb, eb = eb, xb = i, sigMs = pre.bars[sb].openMs, rMult = rDol > 0 ? rpnl / rDol : 0, pnl = rpnl, holdD = holdD, win = rpnl > 0 });
                    hasPos = false;
                }
            }
            if (hasPos || i - lastSig < 3) continue;
            if (double.IsNaN(pre.ema200[i]) || double.IsNaN(pre.atr14[i]) || pre.atr14[i] <= 0 || double.IsNaN(pre.hh40[i]) || double.IsNaN(pre.ema100[i])) continue;
            // Non-tech stocks allowed even in deep bear if strong RS & own uptrend; tech stocks blocked in deep bear
            if (cat == "tech_us" && pre.regime[i] == -1) continue;
            if (!pre.rsBeatSpy[i]) continue;
            if (maxExtAtr > 0 && !double.IsNaN(pre.ema20[i]) && (x.c - pre.ema20[i]) > maxExtAtr * pre.atr14[i]) continue;
            if (x.c > pre.hh40[i] && x.c > pre.ema100[i] && x.c > x.o)
            {
                lastSig = i;
                double sigSl = x.c - 2.0 * pre.atr14[i], entPx = pre.bars[i + 1].o, dist = entPx - sigSl;
                if (dist <= 0 || dist > 4.5 * pre.atr14[i]) continue;
                double rd = eq * 0.01, q = Math.Min(rd / dist, (eq * 0.999) / (entPx * (1.0 + FEE)));
                if (q <= 0) continue;
                hasPos = true; beHit = false; sb = i; eb = i + 1; ent = entPx; qty = q; remQ = q;
                curSl = sigSl; bePx = entPx * 1.0015; tpBe = entPx + beTriggerR * dist; peakFav = entPx; rDol = rd; rpnl = -(q * entPx * FEE);
            }
        }
        return list;
    }

    // ---- Ablation 3: Bear Short Engine D ----
    static List<Tr> SimShortD(string sym, string cat, Pre pre, string mode)
    {
        var list = new List<Tr>(); double eq = 10000.0;
        bool hasPos = false, pendExit = false; int sb = -1, eb = -1, lastSig = -999;
        double ent = 0, qty = 0, curSl = 0, tp1 = 0, peakFav = 0, rDol = 0;

        for (int i = Math.Min(205, Math.Max(0, pre.n - 2)); i < pre.n - 1; i++)
        {
            var x = pre.bars[i];
            if (hasPos && i > eb)
            {
                bool cl = false; double exPx = double.NaN;
                if (pendExit) { exPx = x.o; cl = true; pendExit = false; }
                else if (mode == "D2_IDX_TREND")
                {
                    if (x.o >= curSl || x.h >= curSl) { exPx = x.o >= curSl ? x.o : curSl; cl = true; }
                    else if (x.c > pre.ema50[i]) pendExit = true;
                    else if (!double.IsNaN(pre.atr14[i])) { if (x.l < peakFav) peakFav = x.l; double cnd = peakFav + 2.5 * pre.atr14[i]; if (cnd < curSl) curSl = cnd; }
                }
                else
                {
                    if (x.o >= curSl) { exPx = x.o; cl = true; }
                    else if (x.h >= curSl) { exPx = curSl; cl = true; }
                    else if (x.o <= tp1) { exPx = x.o; cl = true; }
                    else if (x.l <= tp1) { exPx = tp1; cl = true; }
                }
                if (cl)
                {
                    double holdD = Math.Max(1.0, (x.openMs - pre.bars[eb].openMs) / 86400000.0);
                    double pnl = qty * (ent - exPx) - qty * (ent + exPx) * FEE; // Shorts pay 0% funding conservatively
                    eq += pnl;
                    list.Add(new Tr { sym = sym, cat = cat, engine = mode, year = pre.bars[sb].bjtYear, dir = -1, sb = sb, eb = eb, xb = i, sigMs = pre.bars[sb].openMs, rMult = rDol > 0 ? pnl / rDol : 0, pnl = pnl, holdD = holdD, win = pnl > 0 });
                    hasPos = false; pendExit = false;
                }
            }
            if (hasPos || i - lastSig < 3) continue;
            if (double.IsNaN(pre.ema200[i]) || double.IsNaN(pre.atr14[i]) || pre.atr14[i] <= 0) continue;
            if (pre.regime[i] != -1) continue; // Strictly Deep Bear only

            bool fire = false; double tpR = 1.8;
            if (mode == "D1_BOUNCE_15" || mode == "D1_BOUNCE_20")
            {
                tpR = mode == "D1_BOUNCE_15" ? 1.5 : 2.0;
                bool dn = x.c < pre.ema200[i] && pre.ema20[i] < pre.ema50[i] && pre.ema50[i] < pre.ema200[i];
                bool bounce = x.h >= pre.ema20[i] || pre.bars[i - 1].h >= pre.ema20[i - 1] || (!double.IsNaN(pre.rsi2[i - 1]) && pre.rsi2[i - 1] >= 85.0) || (!double.IsNaN(pre.rsi7[i - 1]) && pre.rsi7[i - 1] >= 60.0);
                fire = dn && bounce && x.c < pre.ema20[i] && x.c < x.o;
            }
            else if (mode == "D2_IDX_TREND")
            {
                fire = (sym == "QQQUSDT" || sym == "SMHUSDT") && x.c < pre.ema20[i] && pre.ema20[i] < pre.ema50[i] && pre.vixArr[i] < 35.0;
            }
            else if (mode == "D3_WEAK_RS")
            {
                tpR = 1.8;
                bool dn = x.c < pre.ema200[i] && pre.ema20[i] < pre.ema50[i] && pre.rsWeakSpy[i];
                bool bounce = x.h >= pre.ema20[i] || (!double.IsNaN(pre.rsi2[i - 1]) && pre.rsi2[i - 1] >= 85.0);
                fire = dn && bounce && x.c < pre.ema20[i] && x.c < x.o;
            }

            if (fire)
            {
                lastSig = i;
                double sigSl = x.c + 2.0 * pre.atr14[i], entPx = pre.bars[i + 1].o, dist = sigSl - entPx;
                if (dist <= 0 || dist > 4.5 * pre.atr14[i]) continue;
                double rd = eq * 0.01, q = Math.Min(rd / dist, (eq * 0.999) / (entPx * (1.0 + FEE)));
                if (q <= 0) continue;
                hasPos = true; pendExit = false; sb = i; eb = i + 1; ent = entPx; qty = q; curSl = sigSl; tp1 = entPx - tpR * dist; peakFav = entPx; rDol = rd;
            }
        }
        return list;
    }

    // ---- Full V2 Portfolio Simulator ----
    public class PortCfg
    {
        public string id, name;
        public bool useEqA, useFundCore, useGoldCore, useFundB, useStrongBullC, useShortD, useBrake, tightWarn, useBeHalf, rankByRs;
        public int capA, capB, capC, capD;
        public double baseRisk, maxSingleNot, annualFunding;
    }

    class Slot
    {
        public string sym, cat, eng; // "A", "FCORE", "GCORE", "B", "C", "D"
        public Pre pre; public Dictionary<long, int> tsMap;
        public bool hasPos, pendExit, beHit; public int dir, sb, eb, lastSig;
        public double ent, qty, remQ, curSl, bePx, tp1, peakFav, rDol, rpnl, lastPx;
    }

    static Dictionary<string, object> RunPortV2(List<string> syms, Dictionary<string, Pre> preMap, Dictionary<string, string> catMap, PortCfg pc)
    {
        double initEq = 10000.0, cashEq = 10000.0, peak = 10000.0, maxDd = 0, gw = 0, gl = 0;
        int totN = 0, totW = 0, curDdDays = 0, maxDdDays = 0;
        var pnlByGrp = new Dictionary<string, double> { { "stockA", 0 }, { "fundCore", 0 }, { "goldCore", 0 }, { "fundB", 0 }, { "shortC", 0 }, { "bearD", 0 } };
        var nByGrp = new Dictionary<string, int> { { "stockA", 0 }, { "fundCore", 0 }, { "goldCore", 0 }, { "fundB", 0 }, { "shortC", 0 }, { "bearD", 0 } };

        var tsSet = new SortedSet<long>(); var slots = new List<Slot>(); var symOpen = new Dictionary<string, bool>();
        foreach (var s in syms)
        {
            symOpen[s] = false; var pre = preMap[s]; var m = new Dictionary<long, int>(pre.n);
            int fv = Math.Min(205, Math.Max(0, pre.n - 2));
            for (int i = 0; i < pre.n; i++) { m[pre.bars[i].openMs] = i; if (i >= fv && i < pre.n - 1) tsSet.Add(pre.bars[i].openMs); }
            string cat = catMap[s];
            if (pc.useEqA && (cat == "tech_us" || cat == "nontech_us"))
                slots.Add(new Slot { sym = s, cat = cat, eng = "A", pre = pre, tsMap = m, sb = -1, eb = -1, lastSig = -999, lastPx = pre.bars[fv].c });
            if (pc.useFundCore && (s == "TQQQUSDT" || s == "SOXLUSDT" || s == "QQQUSDT" || s == "SMHUSDT"))
                slots.Add(new Slot { sym = s, cat = cat, eng = "FCORE", pre = pre, tsMap = m, sb = -1, eb = -1, lastSig = -999, lastPx = pre.bars[fv].c });
            if (pc.useGoldCore && cat == "gold")
                slots.Add(new Slot { sym = s, cat = cat, eng = "GCORE", pre = pre, tsMap = m, sb = -1, eb = -1, lastSig = -999, lastPx = pre.bars[fv].c });
            if (pc.useFundB && (s == "TQQQUSDT" || s == "SOXLUSDT" || s == "QQQUSDT" || s == "SMHUSDT"))
                slots.Add(new Slot { sym = s, cat = cat, eng = "B", pre = pre, tsMap = m, sb = -1, eb = -1, lastSig = -999, lastPx = pre.bars[fv].c });
            if (pc.useStrongBullC && (cat == "tech_us" || cat == "nontech_us" || cat == "etf_pos"))
                slots.Add(new Slot { sym = s, cat = cat, eng = "C", pre = pre, tsMap = m, sb = -1, eb = -1, lastSig = -999, lastPx = pre.bars[fv].c });
            if (pc.useShortD && (cat == "tech_us" || s == "QQQUSDT" || s == "SMHUSDT"))
                slots.Add(new Slot { sym = s, cat = cat, eng = "D", pre = pre, tsMap = m, sb = -1, eb = -1, lastSig = -999, lastPx = pre.bars[fv].c });
        }

        var tl = new List<long>(tsSet); var dEq = new SortedDictionary<int, double>(); var yrEq = new SortedDictionary<int, double[]>();
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);

        for (int t = 0; t < tl.Count; t++)
        {
            long ts = tl[t];
            // 1) Exits
            foreach (var st in slots)
            {
                int idx; if (!st.tsMap.TryGetValue(ts, out idx)) continue;
                var x = st.pre.bars[idx]; st.lastPx = x.c;
                if (st.hasPos && idx > st.eb)
                {
                    bool cl = false; double exPx = double.NaN;
                    if (st.pendExit) { exPx = x.o; cl = true; st.pendExit = false; }
                    else if (st.eng == "A")
                    {
                        if (x.o <= st.curSl || x.l <= st.curSl) { exPx = x.o <= st.curSl ? x.o : st.curSl; cl = true; }
                        else
                        {
                            if (!st.beHit && pc.useBeHalf && (x.o >= st.tp1 || x.h >= st.tp1))
                            {
                                double bpx = x.o >= st.tp1 ? x.o : st.tp1; double pq = st.qty * 0.4;
                                double np = pq * (bpx - st.ent) - pq * bpx * FEE;
                                cashEq += np; st.rpnl += np; st.remQ -= pq; st.beHit = true; if (st.bePx > st.curSl) st.curSl = st.bePx;
                            }
                            if (!double.IsNaN(st.pre.atr14[idx]))
                            {
                                if (x.h > st.peakFav) st.peakFav = x.h;
                                double tm = (pc.tightWarn && st.pre.regime[idx] <= 1) ? 2.2 : 3.5;
                                double cnd = st.peakFav - tm * st.pre.atr14[idx]; if (cnd > st.curSl) st.curSl = cnd;
                            }
                        }
                    }
                    else if (st.eng == "FCORE")
                    {
                        if (x.o <= st.curSl || x.l <= st.curSl) { exPx = x.o <= st.curSl ? x.o : st.curSl; cl = true; }
                        else if (st.pre.regime[idx] != 2 || x.c < st.pre.ema50[idx]) st.pendExit = true;
                    }
                    else if (st.eng == "GCORE")
                    {
                        if (x.o <= st.curSl || x.l <= st.curSl) { exPx = x.o <= st.curSl ? x.o : st.curSl; cl = true; }
                        else if (x.c < st.pre.ema50[idx]) st.pendExit = true;
                    }
                    else if (st.eng == "B")
                    {
                        if (x.o <= st.curSl) { exPx = x.o; cl = true; }
                        else if (x.l <= st.curSl) { exPx = st.curSl; cl = true; }
                        else if (x.o >= st.tp1) { exPx = x.o; cl = true; }
                        else if (x.h >= st.tp1) { exPx = st.tp1; cl = true; }
                    }
                    else if (st.eng == "C")
                    {
                        if (x.o <= st.curSl) { exPx = x.o; cl = true; }
                        else if (x.l <= st.curSl) { exPx = st.curSl; cl = true; }
                        else if ((!double.IsNaN(st.pre.sma5[idx]) && x.c > st.pre.sma5[idx]) || (idx - st.eb) >= 10) st.pendExit = true;
                    }
                    else if (st.eng == "D")
                    {
                        if (x.o >= st.curSl) { exPx = x.o; cl = true; }
                        else if (x.h >= st.curSl) { exPx = st.curSl; cl = true; }
                        else if (x.o <= st.tp1) { exPx = x.o; cl = true; }
                        else if (x.l <= st.tp1) { exPx = st.tp1; cl = true; }
                    }

                    if (cl)
                    {
                        if (st.eb != st.sb + 1 || idx <= st.eb) { LookaheadViolations++; throw new Exception("Lookahead"); }
                        if (st.pre.macroRefKey[st.sb] > st.pre.bars[st.sb].utcKey) { LookaheadViolations++; throw new Exception("Macro Lookahead"); }
                        double holdD = Math.Max(1.0, (x.openMs - st.pre.bars[st.eb].openMs) / 86400000.0);
                        double fc = (st.dir == 1 && pc.annualFunding > 0) ? (st.qty * st.ent * (pc.annualFunding / 365.25) * holdD) : 0.0;
                        double net = (st.dir == 1 ? st.remQ * (exPx - st.ent) : st.remQ * (st.ent - exPx)) - st.remQ * exPx * FEE - fc;
                        cashEq += net; st.rpnl += net; totN++;
                        if (st.rpnl > 0) { totW++; gw += st.rpnl; } else gl -= st.rpnl;
                        string gk = st.eng == "A" ? "stockA" : (st.eng == "FCORE" ? "fundCore" : (st.eng == "GCORE" ? "goldCore" : (st.eng == "B" ? "fundB" : (st.eng == "C" ? "shortC" : "bearD"))));
                        pnlByGrp[gk] += st.rpnl; nByGrp[gk]++;
                        st.hasPos = false; st.pendExit = false; symOpen[st.sym] = false;
                    }
                }
            }

            // 2) MTM & Drawdown Brake
            double mtm = cashEq, curNot = 0; int acA = 0, acB = 0, acC = 0, acD = 0, acFC = 0;
            foreach (var st in slots) if (st.hasPos)
            {
                if (st.eng == "A") acA++; else if (st.eng == "B") acB++; else if (st.eng == "C") acC++; else if (st.eng == "D") acD++; else if (st.eng == "FCORE") acFC++;
                mtm += (st.dir == 1 ? st.remQ * (st.lastPx - st.ent) : st.remQ * (st.ent - st.lastPx));
                curNot += st.remQ * st.lastPx;
            }
            if (mtm >= peak) { peak = mtm; curDdDays = 0; } else { curDdDays++; if (curDdDays > maxDdDays) maxDdDays = curDdDays; }
            double curDd = peak > 0 ? (peak - mtm) / peak * 100.0 : 0.0;
            if (curDd > maxDd) maxDd = curDd;
            double baseEq = Math.Max(100.0, mtm);
            double riskMult = !pc.useBrake ? 1.0 : (curDd >= 10.0 ? 0.30 : (curDd >= 6.0 ? 0.50 : 1.0));
            double effRisk = pc.baseRisk * riskMult;

            // 3) Collect & Rank Candidates (RS63 descending for A)
            var cands = new List<Tuple<double, Slot, int, int, double, double>>(); // score, slot, idx, dir, slAtr, tpR
            foreach (var st in slots)
            {
                int idx; if (!st.tsMap.TryGetValue(ts, out idx)) continue;
                if (idx < 205 || idx >= st.pre.n - 1 || st.hasPos || symOpen[st.sym] || idx - st.lastSig < 3) continue;
                var pre = st.pre; var x = pre.bars[idx];
                if (double.IsNaN(pre.ema200[idx]) || double.IsNaN(pre.atr14[idx]) || pre.atr14[idx] <= 0) continue;

                if (st.eng == "A")
                {
                    if (st.cat == "tech_us" && pre.regime[idx] == -1) continue;
                    if (pc.useBrake && curDd >= 10.0 && pre.regime[idx] != 2) continue;
                    if (!pre.rsBeatSpy[idx] || double.IsNaN(pre.hh40[idx]) || double.IsNaN(pre.ema100[idx])) continue;
                    if (x.c > pre.hh40[idx] && x.c > pre.ema100[idx] && x.c > x.o)
                        cands.Add(Tuple.Create(pc.rankByRs ? (double.IsNaN(pre.ret63[idx]) ? 0.0 : pre.ret63[idx]) : 0.0, st, idx, 1, 2.0, 1.8));
                }
                else if (st.eng == "FCORE")
                {
                    if (pre.regime[idx] == 2 && x.c > pre.ema50[idx] && !double.IsNaN(pre.vol20[idx]) && pre.vol20[idx] > 0.05)
                        cands.Add(Tuple.Create(10.0 + (st.sym == "TQQQUSDT" ? 2.0 : (st.sym == "SOXLUSDT" ? 1.5 : 1.0)), st, idx, 1, 3.0, 0.0));
                }
                else if (st.eng == "GCORE")
                {
                    if (pre.regime[idx] <= 1 && x.c > pre.ema50[idx] && pre.ema50[idx] > pre.ema200[idx])
                        cands.Add(Tuple.Create(9.0, st, idx, 1, 2.5, 0.0));
                }
                else if (st.eng == "B")
                {
                    if (pre.regime[idx] != 2) continue;
                    bool trd = x.c > pre.ema200[idx] && pre.ema20[idx] > pre.ema50[idx] && pre.ema50[idx] > pre.ema200[idx];
                    bool tch = x.l <= pre.ema20[idx] || pre.bars[idx - 1].l <= pre.ema20[idx - 1] || (!double.IsNaN(pre.rsi7[idx]) && Math.Min(pre.rsi7[idx], pre.rsi7[idx - 1]) <= 40.0);
                    if (trd && tch && x.c > pre.ema20[idx] && x.c > x.o) cands.Add(Tuple.Create(5.0, st, idx, 1, 2.0, 2.5));
                }
                else if (st.eng == "C")
                {
                    if (pre.regime[idx] != 2) continue; // Strictly Strong Bull only -> kills 2018Q4 falling-knife crash!
                    if (x.c > pre.ema200[idx] && !double.IsNaN(pre.rsi2[idx]) && pre.rsi2[idx] <= 5.0)
                        cands.Add(Tuple.Create(3.0, st, idx, 1, 3.0, 0.0));
                }
                else if (st.eng == "D")
                {
                    if (pre.regime[idx] != -1) continue;
                    bool dn = x.c < pre.ema200[idx] && pre.ema20[idx] < pre.ema50[idx] && pre.ema50[idx] < pre.ema200[idx];
                    bool bnc = x.h >= pre.ema20[idx] || (!double.IsNaN(pre.rsi2[idx - 1]) && pre.rsi2[idx - 1] >= 85.0);
                    if (dn && bnc && x.c < pre.ema20[idx] && x.c < x.o) cands.Add(Tuple.Create(4.0, st, idx, -1, 2.0, 1.5));
                }
            }

            cands.Sort((a, b) => b.Item1.CompareTo(a.Item1));
            foreach (var cd in cands)
            {
                var st = cd.Item2; int idx = cd.Item3; int dir = cd.Item4; double slAtr = cd.Item5; double tpR = cd.Item6;
                if (symOpen[st.sym]) continue;
                if (st.eng == "A" && acA >= pc.capA) continue;
                if (st.eng == "B" && acB >= pc.capB) continue;
                if (st.eng == "C" && acC >= pc.capC) continue;
                if (st.eng == "D" && acD >= pc.capD) continue;
                if (st.eng == "FCORE" && acFC >= 2) continue;

                var pre = st.pre; var x = pre.bars[idx];
                double sigSl = dir == 1 ? (x.c - slAtr * pre.atr14[idx]) : (x.c + slAtr * pre.atr14[idx]);
                double entPx = pre.bars[idx + 1].o;
                double dist = dir == 1 ? (entPx - sigSl) : (sigSl - entPx);
                if (dist <= 0 || dist > 5.0 * pre.atr14[idx]) continue;

                double rd = baseEq * effRisk;
                double maxNot = baseEq * pc.maxSingleNot;
                double q;
                if (st.eng == "FCORE")
                {
                    // Volatility-targeted core fund sizing (target 22% ann vol, capped at maxSingleNot)
                    double tgtNot = baseEq * 0.25 * Math.Min(1.4, 0.22 / Math.Max(0.10, pre.vol20[idx])) * riskMult;
                    q = Math.Min(tgtNot / entPx, maxNot / entPx);
                }
                else if (st.eng == "GCORE")
                {
                    double tgtNot = baseEq * 0.30 * riskMult;
                    q = Math.Min(tgtNot / entPx, maxNot / entPx);
                }
                else
                {
                    q = Math.Min(rd / dist, maxNot / entPx);
                }
                double notNew = q * entPx;
                if (q <= 0 || curNot + notNew > baseEq * 3.0) continue;

                st.lastSig = idx;
                double fee = notNew * FEE;
                cashEq -= fee; curNot += notNew;
                if (st.eng == "A") acA++; else if (st.eng == "B") acB++; else if (st.eng == "C") acC++; else if (st.eng == "D") acD++; else if (st.eng == "FCORE") acFC++;
                st.hasPos = true; st.pendExit = false; st.beHit = false; symOpen[st.sym] = true;
                st.dir = dir; st.sb = idx; st.eb = idx + 1; st.ent = entPx; st.qty = q; st.remQ = q;
                st.curSl = sigSl; st.bePx = entPx * 1.0015; st.tp1 = dir == 1 ? (entPx + tpR * dist) : (entPx - tpR * dist);
                st.peakFav = entPx; st.rDol = rd; st.rpnl = -fee;
            }

            var dt = epoch.AddMilliseconds(ts);
            dEq[dt.Year * 10000 + dt.Month * 100 + dt.Day] = mtm;
            int y = dt.Year; if (!yrEq.ContainsKey(y)) yrEq[y] = new double[] { mtm, mtm }; else yrEq[y][1] = mtm;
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
        double sh = sd > 0 ? (mn / sd) * Math.Sqrt(252.0) : 0;

        var yrRets = new List<Dictionary<string, object>>(); double prevE = initEq;
        foreach (var kv in yrEq) { double rp = prevE > 0 ? (kv.Value[1] - prevE) / prevE * 100.0 : 0; prevE = kv.Value[1]; yrRets.Add(new Dictionary<string, object> { { "year", kv.Key }, { "retPct", Math.Round(rp, 2) } }); }

        double totPnl = cashEq - initEq;
        double fundGoldPct = totPnl > 0 ? Math.Round((pnlByGrp["fundCore"] + pnlByGrp["goldCore"] + pnlByGrp["fundB"]) / totPnl * 100.0, 1) : 0;

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "{0,-32} | N={1,3} WR={2,4:F1}% PF={3,4:F2} Ret={4,7:+0.00;-0.00}% CAGR={5,5:+0.0;-0.0}% DD={6,5:F2}%({7,3}d) Calmar={8,4:F2} Sharpe={9,4:F2} 基金金占比={10,4:F1}%",
            pc.name, totN, totN > 0 ? totW * 100.0 / totN : 0, gl > 0 ? gw / gl : 99, ret, cagr, maxDd, maxDdDays, calmar, sh, fundGoldPct));

        return new Dictionary<string, object> {
            { "id", pc.id }, { "name", pc.name }, { "fundingPct", (int)(pc.annualFunding * 100) },
            { "n", totN }, { "wr", Math.Round(totN > 0 ? totW * 100.0 / totN : 0, 1) },
            { "pf", Math.Round(Math.Min(99.0, gl > 0 ? gw / gl : 99), 2) },
            { "totalRetPct", Math.Round(ret, 2) }, { "cagrPct", Math.Round(cagr, 1) },
            { "maxDdPct", Math.Round(maxDd, 2) }, { "maxDdDays", maxDdDays },
            { "calmar", Math.Round(calmar, 2) }, { "sharpe", Math.Round(sh, 2) },
            { "fundGoldSharePct", fundGoldPct }, { "pnlByGrp", pnlByGrp }, { "nByGrp", nByGrp }, { "byYear", yrRets }
        };
    }

    public static void MainRun(string dataRoot, string metaJson, string outJsonPath)
    {
        var ser = new JavaScriptSerializer(); ser.MaxJsonLength = 67108864;
        var mo = ser.Deserialize<Dictionary<string, object>>(metaJson);
        var vixObj = (Dictionary<string, object>)mo["vix"];
        var items = (System.Collections.ArrayList)mo["items"];

        var vixBars = LoadCsv(Path.Combine(dataRoot, (string)vixObj["dir"], (string)vixObj["csv"]));
        var qqqBars = LoadCsv(Path.Combine(dataRoot, "us_core_10y", "etf_QQQUSDT_1d.csv"));
        var spyBars = LoadCsv(Path.Combine(dataRoot, "us_core_10y", "etf_SPYUSDT_1d.csv"));

        var all35 = new List<string>(); // exclude SQQQ/SOXS
        var stocks28 = new List<string>(); var tech20 = new List<string>(); var nontech8 = new List<string>();
        var catMap = new Dictionary<string, string>(); var preMap = new Dictionary<string, Pre>();

        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"], cat = (string)it["cat"];
            if (cat == "etf_inv") continue;
            all35.Add(sym); catMap[sym] = cat;
            if (cat == "tech_us") { stocks28.Add(sym); tech20.Add(sym); }
            else if (cat == "nontech_us") { stocks28.Add(sym); nontech8.Add(sym); }
            preMap[sym] = BuildPre(LoadCsv(Path.Combine(dataRoot, (string)it["dir"], (string)it["csv"])), qqqBars, spyBars, vixBars);
        }

        Console.WriteLine("==== [消融 1] 28只跨板块正股 · 引擎A四项提质单因子消融 (8%合约费率) ====");
        var ablA = new List<Dictionary<string, object>>();
        var a0 = new List<Tr>(); var a1 = new List<Tr>(); var a2 = new List<Tr>(); var a3 = new List<Tr>(); var a4 = new List<Tr>();
        foreach (var s in stocks28)
        {
            a0.AddRange(SimEngA(s, catMap[s], preMap[s], 0, 0, 0, false, 0.08));
            a1.AddRange(SimEngA(s, catMap[s], preMap[s], 2.8, 0, 0, false, 0.08));
            a2.AddRange(SimEngA(s, catMap[s], preMap[s], 0, 1.8, 0.4, false, 0.08));
            a3.AddRange(SimEngA(s, catMap[s], preMap[s], 0, 0, 0, true, 0.08));
            a4.AddRange(SimEngA(s, catMap[s], preMap[s], 0, 1.8, 0.4, true, 0.08));
        }
        ablA.Add(SummarizeTrs("A0_跨板块28基准(DC40+RS)", a0));
        ablA.Add(SummarizeTrs("A1_叠加防追高乖离≤2.8ATR", a1));
        ablA.Add(SummarizeTrs("A2_叠加1.8R平4成移保本", a2));
        ablA.Add(SummarizeTrs("A3_叠加早警收紧追踪2.2ATR", a3));
        ablA.Add(SummarizeTrs("A4_1.8R锁利+早警收紧双合", a4));

        Console.WriteLine("\n==== [消融 2] 全新熊市空头引擎D 3套打法10年严测 (仅深熊确认触发) ====");
        var ablD = new List<Dictionary<string, object>>();
        var d1a = new List<Tr>(); var d1b = new List<Tr>(); var d2 = new List<Tr>(); var d3 = new List<Tr>();
        foreach (var s in tech20)
        {
            d1a.AddRange(SimShortD(s, "tech_us", preMap[s], "D1_BOUNCE_15"));
            d1b.AddRange(SimShortD(s, "tech_us", preMap[s], "D1_BOUNCE_20"));
            d3.AddRange(SimShortD(s, "tech_us", preMap[s], "D3_WEAK_RS"));
        }
        foreach (var s in new string[] { "QQQUSDT", "SMHUSDT" }) d2.AddRange(SimShortD(s, "etf_pos", preMap[s], "D2_IDX_TREND"));
        ablD.Add(SummarizeTrs("D1_死猫跳反抽衰竭空(1.5R)", d1a));
        ablD.Add(SummarizeTrs("D1_死猫跳反抽衰竭空(2.0R)", d1b));
        ablD.Add(SummarizeTrs("D2_QQQ/SMH指数深熊趋势空", d2));
        ablD.Add(SummarizeTrs("D3_最弱RS科技股反抽空(1.8R)", d3));

        Console.WriteLine("\n==== [终极 PK] V2全天候家族 vs V1基线 (全35正向池 · 年化8%合约费率) ====");
        var ports = new List<Dictionary<string, object>>();
        var cfgs = new List<PortCfg> {
            new PortCfg { id="V1_S1", name="V1基线·S1纯科技A(1%风险)", useEqA=true, capA=6, baseRisk=0.01, maxSingleNot=0.25, annualFunding=0.08 },
            new PortCfg { id="V2_A",  name="V2_跨板块正股A(1.5%+刹车)", useEqA=true, capA=6, useBrake=true, tightWarn=false, useBeHalf=false, rankByRs=true, baseRisk=0.015, maxSingleNot=0.35, annualFunding=0.08 },
            new PortCfg { id="V2_B",  name="V2_基金+黄金双层发动机", useFundCore=true, useGoldCore=true, useFundB=true, capB=2, useBrake=true, baseRisk=0.015, maxSingleNot=0.35, annualFunding=0.08 },
            new PortCfg { id="V2_C",  name="V2_全天候双支柱(正股+基金黄金)", useEqA=true, useFundCore=true, useGoldCore=true, useFundB=true, capA=5, capB=2, useBrake=true, tightWarn=false, useBeHalf=false, rankByRs=true, baseRisk=0.015, maxSingleNot=0.35, annualFunding=0.08 },
            new PortCfg { id="V2_D",  name="V2_全天候双支柱+强牛高胜率C", useEqA=true, useFundCore=true, useGoldCore=true, useFundB=true, useStrongBullC=true, capA=5, capB=2, capC=2, useBrake=true, tightWarn=false, useBeHalf=false, rankByRs=true, baseRisk=0.015, maxSingleNot=0.35, annualFunding=0.08 },
            new PortCfg { id="V2_E",  name="V2_全天候多空终极版(+空头D)", useEqA=true, useFundCore=true, useGoldCore=true, useFundB=true, useStrongBullC=true, useShortD=true, capA=5, capB=2, capC=2, capD=2, useBrake=true, tightWarn=false, useBeHalf=false, rankByRs=true, baseRisk=0.015, maxSingleNot=0.35, annualFunding=0.08 }
        };
        foreach (var c in cfgs)
        {
            var pool = c.id == "V1_S1" ? tech20 : all35;
            ports.Add(RunPortV2(pool, preMap, catMap, c));
        }

        Console.WriteLine("\n==== [三档费率压测] V2_D 全天候双支柱+强牛C (0%现货 / 8%正常 / 15%高费率) ====");
        var feeStress = new List<Dictionary<string, object>>();
        foreach (double fr in new double[] { 0.0, 0.08, 0.15 })
        {
            var c = new PortCfg { id="V2_D_" + (int)(fr*100), name="V2_D全天候·费率" + (int)(fr*100) + "%", useEqA=true, useFundCore=true, useGoldCore=true, useFundB=true, useStrongBullC=true, capA=5, capB=2, capC=2, useBrake=true, tightWarn=false, useBeHalf=false, rankByRs=true, baseRisk=0.015, maxSingleNot=0.35, annualFunding=fr };
            feeStress.Add(RunPortV2(all35, preMap, catMap, c));
        }

        var root = new Dictionary<string, object> {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) },
            { "lookaheadViolations", LookaheadViolations },
            { "ablationA", ablA }, { "ablationD", ablD }, { "portfolios", ports }, { "feeStress", feeStress }
        };
        File.WriteAllText(outJsonPath, ser.Serialize(root), new UTF8Encoding(false));
        Console.WriteLine("\nUS_CORE_V2_DONE -> " + outJsonPath + " | LookaheadViolations=" + LookaheadViolations);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions"
[UsCoreV2Engine]::MainRun($DataRoot, $metaRaw, $OutJson)
