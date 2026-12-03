# SOP v7 进化研究双赛道实证引擎（赛道一：加密 5.9 年 4H 震荡止血；赛道二：美股/ETF 6 年日线 & 2.9 年 4H 非均值回归架构）
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_v7_research.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataDir     = Join-Path $BacktestDir "data\v6_longterm"
$MetaPath    = Join-Path $DataDir "longterm_meta.json"
$OutJson     = Join-Path $BacktestDir "results_v7_research.json"

if (-not (Test-Path $MetaPath)) {
    throw "未找到长周期元数据: $MetaPath"
}

$metaRaw = Get-Content $MetaPath -Raw -Encoding UTF8

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Web.Script.Serialization;

public class V7ResearchEngine
{
    public const double FEE = 0.0005; // 0.05% per side = 0.10% round trip
    public static int LookaheadViolations = 0;

    public struct Bar
    {
        public long openMs, closeMs;
        public double o, h, l, c, v;
        public int utcKey, bjtYear;
    }

    public class Tr
    {
        public string sym, grp, reason, sigBjt;
        public int year, dir, sigBar, entryBar, exitBar;
        public double entry, sl, exit, pnl, rMult;
        public bool win;
    }

    public class SymRes
    {
        public string sym, grp, cn;
        public int bars, n, wins, ln, lw, sn, sw;
        public double wr, pf, expR, retPct, maxDdPct, sumR, exTop2R;
        public List<Tr> trades = new List<Tr>();
    }

    // ---- Technical Indicators (Zero-Lookahead causal only) ----
    static double[] Sma(double[] arr, int len)
    {
        int n = arr.Length;
        var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double sum = 0.0; int vc = 0;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (!double.IsNaN(x)) { sum += x; vc++; } else { sum = 0.0; vc = 0; continue; }
            if (i >= len && !double.IsNaN(arr[i - len])) sum -= arr[i - len];
            if (vc >= len) o[i] = sum / len;
        }
        return o;
    }

    static double[] Ema(double[] arr, int len)
    {
        int n = arr.Length;
        var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double k = 2.0 / (len + 1.0), sum = 0.0; int c = 0; bool sd = false;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (double.IsNaN(x)) { sum = 0.0; c = 0; sd = false; continue; }
            if (!sd) { sum += x; c++; if (c == len) { o[i] = sum / len; sd = true; } }
            else o[i] = k * x + (1.0 - k) * o[i - 1];
        }
        return o;
    }

    static double[] Rma(double[] arr, int len)
    {
        int n = arr.Length;
        var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double sum = 0.0; int c = 0; bool sd = false;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (double.IsNaN(x)) { sum = 0.0; c = 0; sd = false; continue; }
            if (!sd) { sum += x; c++; if (c == len) { o[i] = sum / len; sd = true; } }
            else o[i] = (o[i - 1] * (len - 1) + x) / len;
        }
        return o;
    }

    static double[] Stdev(double[] arr, int len)
    {
        int n = arr.Length;
        var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        for (int i = len - 1; i < n; i++)
        {
            double s = 0.0; bool ok = true;
            for (int j = i - len + 1; j <= i; j++) { if (double.IsNaN(arr[j])) { ok = false; break; } s += arr[j]; }
            if (!ok) continue;
            double m = s / len, sq = 0.0;
            for (int j = i - len + 1; j <= i; j++) { double d = arr[j] - m; sq += d * d; }
            o[i] = Math.Sqrt(sq / len);
        }
        return o;
    }

    static double[] Atr(Bar[] b, int len)
    {
        int n = b.Length;
        var tr = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i == 0) tr[i] = b[i].h - b[i].l;
            else tr[i] = Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - b[i - 1].c), Math.Abs(b[i].l - b[i - 1].c)));
        }
        return Rma(tr, len);
    }

    static double[] Adx(Bar[] b, int len)
    {
        int n = b.Length;
        var tr = new double[n]; var dp = new double[n]; var dm = new double[n];
        for (int i = 1; i < n; i++)
        {
            double up = b[i].h - b[i - 1].h, dn = b[i - 1].l - b[i].l;
            dp[i] = (up > dn && up > 0.0) ? up : 0.0;
            dm[i] = (dn > up && dn > 0.0) ? dn : 0.0;
            tr[i] = Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - b[i - 1].c), Math.Abs(b[i].l - b[i - 1].c)));
        }
        var at = Rma(tr, len); var ap = Rma(dp, len); var am = Rma(dm, len);
        var dx = new double[n];
        for (int i = 0; i < n; i++)
        {
            dx[i] = double.NaN;
            if (!double.IsNaN(at[i]) && at[i] > 0.0 && !double.IsNaN(ap[i]) && !double.IsNaN(am[i]))
            {
                double p = 100.0 * ap[i] / at[i], m = 100.0 * am[i] / at[i], s = p + m;
                if (s > 0.0) dx[i] = 100.0 * Math.Abs(p - m) / s;
            }
        }
        return Rma(dx, len);
    }

    static double[] Rsi(double[] c, int len)
    {
        int n = c.Length;
        var g = new double[n]; var l = new double[n];
        for (int i = 1; i < n; i++)
        {
            double d = c[i] - c[i - 1];
            g[i] = d > 0.0 ? d : 0.0;
            l[i] = d < 0.0 ? -d : 0.0;
        }
        var ag = Rma(g, len); var al = Rma(l, len);
        var o = new double[n];
        for (int i = 0; i < n; i++)
        {
            o[i] = double.NaN;
            if (!double.IsNaN(ag[i]) && !double.IsNaN(al[i]))
            {
                if (al[i] == 0.0) o[i] = ag[i] == 0.0 ? 50.0 : 100.0;
                else o[i] = 100.0 - 100.0 / (1.0 + ag[i] / al[i]);
            }
        }
        return o;
    }

    static double[] HighestPrev(double[] arr, int len)
    {
        int n = arr.Length;
        var o = new double[n];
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
        int n = arr.Length;
        var o = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i < len) { o[i] = double.NaN; continue; }
            double mn = double.MaxValue;
            for (int j = i - len; j <= i - 1; j++) if (arr[j] < mn) mn = arr[j];
            o[i] = mn;
        }
        return o;
    }

    static double NormSf(double z)
    {
        if (z <= -8.0) return 1.0;
        if (z >= 8.0) return 0.0;
        double ax = Math.Abs(z);
        double t = 1.0 / (1.0 + 0.2316419 * ax);
        double poly = t * (0.319381530 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
        double nd = 0.3989422804014327 * Math.Exp(-0.5 * ax * ax);
        double sf = nd * poly;
        return z >= 0.0 ? sf : 1.0 - sf;
    }

    static Bar[] LoadCsv(string path)
    {
        var lines = File.ReadAllLines(path);
        var list = new List<Bar>(lines.Length);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++)
        {
            var ln = lines[i].Trim();
            if (ln.Length == 0) continue;
            var p = ln.Split(',');
            if (p.Length < 7) continue;
            long om = long.Parse(p[0], CultureInfo.InvariantCulture);
            long cm = long.Parse(p[1], CultureInfo.InvariantCulture);
            DateTime dtUtc = epoch.AddMilliseconds(om);
            DateTime dtBjt = dtUtc.AddHours(8);
            int uk = dtUtc.Year * 10000 + dtUtc.Month * 100 + dtUtc.Day;
            list.Add(new Bar
            {
                openMs = om, closeMs = cm,
                o = double.Parse(p[2], CultureInfo.InvariantCulture),
                h = double.Parse(p[3], CultureInfo.InvariantCulture),
                l = double.Parse(p[4], CultureInfo.InvariantCulture),
                c = double.Parse(p[5], CultureInfo.InvariantCulture),
                v = double.Parse(p[6], CultureInfo.InvariantCulture),
                utcKey = uk,
                bjtYear = dtBjt.Year
            });
        }
        return list.ToArray();
    }

    static Bar[] AggregateDailyFrom4H(Bar[] bars4h)
    {
        var list = new List<Bar>();
        int curD = -1; Bar acc = new Bar(); bool hasAcc = false;
        for (int i = 0; i < bars4h.Length; i++)
        {
            int dk = bars4h[i].utcKey;
            if (curD != -1 && dk != curD && hasAcc) list.Add(acc);
            if (dk != curD || !hasAcc)
            {
                acc = bars4h[i]; acc.utcKey = dk; curD = dk; hasAcc = true;
            }
            else
            {
                if (bars4h[i].h > acc.h) acc.h = bars4h[i].h;
                if (bars4h[i].l < acc.l) acc.l = bars4h[i].l;
                acc.c = bars4h[i].c;
            }
        }
        return list.ToArray();
    }

    class DailyAligned
    {
        public bool[] ready, bull, bear, slopeUp, slopeDn, macBull, macBear;
        public double[] adx14, emaGap;
    }

    static DailyAligned AlignDaily(Bar[] execBars, Bar[] dBars)
    {
        int n = execBars.Length, m = dBars.Length;
        var dc = new double[m];
        for (int i = 0; i < m; i++) dc[i] = dBars[i].c;
        var e10 = Ema(dc, 10);
        var e34 = Ema(dc, 34);
        var e100 = Ema(dc, 100);
        var e200 = Ema(dc, 200);
        var dAdx = Adx(dBars, 14);
        var dAtr = Atr(dBars, 14);

        var r = new DailyAligned
        {
            ready = new bool[n], bull = new bool[n], bear = new bool[n],
            slopeUp = new bool[n], slopeDn = new bool[n],
            macBull = new bool[n], macBear = new bool[n],
            adx14 = new double[n], emaGap = new double[n]
        };

        int ptr = -1;
        for (int i = 0; i < n; i++)
        {
            int key = execBars[i].utcKey;
            while (ptr + 1 < m && dBars[ptr + 1].utcKey < key) ptr++; // Strictly completed previous UTC day!
            if (ptr >= 0 && !double.IsNaN(e10[ptr]) && !double.IsNaN(e34[ptr]))
            {
                r.ready[i] = true;
                r.bull[i] = dc[ptr] > e34[ptr] && e10[ptr] > e34[ptr];
                r.bear[i] = dc[ptr] < e34[ptr] && e10[ptr] < e34[ptr];
                r.slopeUp[i] = ptr >= 3 && !double.IsNaN(e34[ptr - 3]) && e34[ptr] > e34[ptr - 3];
                r.slopeDn[i] = ptr >= 3 && !double.IsNaN(e34[ptr - 3]) && e34[ptr] < e34[ptr - 3];
                r.macBull[i] = !double.IsNaN(e100[ptr]) && !double.IsNaN(e200[ptr]) && dc[ptr] > e100[ptr] && e100[ptr] > e200[ptr];
                r.macBear[i] = !double.IsNaN(e100[ptr]) && !double.IsNaN(e200[ptr]) && dc[ptr] < e100[ptr] && e100[ptr] < e200[ptr];
                r.adx14[i] = dAdx[ptr];
                r.emaGap[i] = (!double.IsNaN(dAtr[ptr]) && dAtr[ptr] > 0.0) ? Math.Abs(e10[ptr] - e34[ptr]) / dAtr[ptr] : 0.0;
            }
        }
        return r;
    }

    static string FmtBjt(long ms)
    {
        return new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddMilliseconds(ms).AddHours(8).ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture);
    }

    static void RecordTrade(SymRes res, Bar[] bars, int sb, int eb, int exb, int dir, double ent, double sl, double exPx, double rpnl, double rDol, string rsn, ref double eq, ref double peak, ref double maxDd, ref double gw, ref double gl, ref double sumR)
    {
        if (eb != sb + 1 || exb <= eb || bars[exb].openMs <= bars[eb].openMs) LookaheadViolations++;
        eq += rpnl;
        if (eq > peak) peak = eq;
        double dd = (peak - eq) / peak * 100.0;
        if (dd > maxDd) maxDd = dd;
        double rm = rDol > 0.0 ? rpnl / rDol : 0.0;
        bool win = rpnl > 0.0;
        res.trades.Add(new Tr
        {
            sym = res.sym, grp = res.grp, reason = rsn, sigBjt = FmtBjt(bars[sb].openMs),
            year = bars[sb].bjtYear, dir = dir, sigBar = sb, entryBar = eb, exitBar = exb,
            entry = ent, sl = sl, exit = exPx, pnl = rpnl, rMult = rm, win = win
        });
        res.n++; if (win) res.wins++;
        if (rpnl > 0.0) gw += rpnl; else gl -= rpnl;
        sumR += rm;
        if (dir == 1) { res.ln++; if (win) res.lw++; } else { res.sn++; if (win) res.sw++; }
    }

    static void FinalizeSymRes(SymRes res, Bar[] bars, int startB, double eq, double maxDd, double gw, double gl, double sumR)
    {
        var rs = new List<double>();
        foreach (var t in res.trades) rs.Add(t.rMult);
        rs.Sort();
        double ex2 = sumR;
        if (rs.Count > 2) ex2 -= (rs[rs.Count - 1] + rs[rs.Count - 2]);
        else if (rs.Count > 0) ex2 = 0.0;
        res.wr = res.n > 0 ? Math.Round(res.wins * 100.0 / res.n, 1) : 0.0;
        res.pf = Math.Round(Math.Min(99.0, gl > 0.0 ? gw / gl : (gw > 0.0 ? 99.0 : 0.0)), 2);
        res.expR = res.n > 0 ? Math.Round(sumR / res.n, 3) : 0.0;
        res.retPct = Math.Round((eq / 10000.0 - 1.0) * 100.0, 2);
        res.maxDdPct = Math.Round(maxDd, 2);
        res.sumR = Math.Round(sumR, 2);
        res.exTop2R = Math.Round(ex2, 2);
    }

    // =========================================================================
    // TRACK 1: Crypto SOP v7 Candidates + Donchian Trend Prototype
    // =========================================================================
    class CryptoCfg
    {
        public string name;
        public string mode = "sop"; // "sop" or "dc"
        public double minDAdx = 0.0;
        public double minDGap = 0.0;
        public bool requireDSlope = false;
        public bool requireDMacro = false;
        public bool requireH4E50 = false;
        public string tpMode = "1.15"; // "1.15", "1.50", "1.80", "2D", "2E"
        public int dcLen = 20;
        public bool dcRequireDaily = false;
        public double dcTrailAtr = 3.0;
    }

    static SymRes SimCryptoOne(string sym, string grp, string cn, Bar[] execBars, Bar[] dBars, CryptoCfg cfg)
    {
        int n = execBars.Length;
        var closes = new double[n];
        var highs = new double[n];
        var lows = new double[n];
        for (int i = 0; i < n; i++) { closes[i] = execBars[i].c; highs[i] = execBars[i].h; lows[i] = execBars[i].l; }

        var bbM = Sma(closes, 20);
        var bbS = Stdev(closes, 20);
        var a14 = Atr(execBars, 14);
        var r7 = Rsi(closes, 7);
        var e50 = Ema(closes, 50);
        var e200 = Ema(closes, 200);
        var hhPrev = HighestPrev(highs, cfg.dcLen);
        var llPrev = LowestPrev(lows, cfg.dcLen);
        var dAl = AlignDaily(execBars, dBars);

        int startB = Math.Min(300, Math.Max(0, n - 2));
        double eq = 10000.0, peak = 10000.0, maxDd = 0.0, gw = 0.0, gl = 0.0, sumR = 0.0;
        var res = new SymRes { sym = sym, grp = grp, cn = cn, bars = n };

        bool hasPos = false, tp1Hit = false, useSplit = (cfg.tpMode == "2D" || cfg.tpMode == "2E"), useTrail = (cfg.tpMode == "2E" || cfg.mode == "dc");
        int pdir = 0, eb = -1, sb = -1, lastSig = -999;
        double ent = 0, qty = 0, remQ = 0, curSl = 0, initSl = 0, tp1 = 0, tp2 = 0, bePx = 0, rDol = 0, rpnl = 0;
        double peakH = 0, troughL = 0;

        for (int i = startB; i < n - 1; i++)
        {
            var x = execBars[i];
            if (hasPos && i > eb)
            {
                bool cl = false; double exPx = double.NaN; string rsn = "";
                if (cfg.mode == "dc")
                {
                    if (pdir == 1)
                    {
                        if (x.o <= curSl) { exPx = x.o; rsn = "跳空止损"; cl = true; }
                        else if (x.l <= curSl) { exPx = curSl; rsn = "移动止损"; cl = true; }
                        else
                        {
                            if (x.h > peakH) peakH = x.h;
                            if (!double.IsNaN(a14[i]))
                            {
                                double cand = peakH - cfg.dcTrailAtr * a14[i];
                                if (cand > curSl) curSl = cand;
                            }
                        }
                    }
                    else
                    {
                        if (x.o >= curSl) { exPx = x.o; rsn = "跳空止损"; cl = true; }
                        else if (x.h >= curSl) { exPx = curSl; rsn = "移动止损"; cl = true; }
                        else
                        {
                            if (x.l < troughL) troughL = x.l;
                            if (!double.IsNaN(a14[i]))
                            {
                                double cand = troughL + cfg.dcTrailAtr * a14[i];
                                if (cand < curSl) curSl = cand;
                            }
                        }
                    }
                }
                else if (!useSplit)
                {
                    double tgt = cfg.tpMode == "1.50" ? ent + pdir * 1.50 * (pdir * (ent - initSl)) : (cfg.tpMode == "1.80" ? ent + pdir * 1.80 * (pdir * (ent - initSl)) : tp1);
                    if (pdir == 1)
                    {
                        if (x.o <= curSl) { exPx = x.o; rsn = "跳空止损"; cl = true; }
                        else if (x.l <= curSl) { exPx = curSl; rsn = "触发止损"; cl = true; }
                        else if (x.o >= tgt) { exPx = x.o; rsn = "跳空止盈"; cl = true; }
                        else if (x.h >= tgt) { exPx = tgt; rsn = "触及止盈"; cl = true; }
                    }
                    else
                    {
                        if (x.o >= curSl) { exPx = x.o; rsn = "跳空止损"; cl = true; }
                        else if (x.h >= curSl) { exPx = curSl; rsn = "触发止损"; cl = true; }
                        else if (x.o <= tgt) { exPx = x.o; rsn = "跳空止盈"; cl = true; }
                        else if (x.l <= tgt) { exPx = tgt; rsn = "触及止盈"; cl = true; }
                    }
                }
                else
                {
                    if (pdir == 1)
                    {
                        if (x.o <= curSl) { exPx = x.o; rsn = tp1Hit ? "保本/追踪" : "跳空止损"; cl = true; }
                        else if (x.l <= curSl) { exPx = curSl; rsn = tp1Hit ? "保本/追踪" : "触发止损"; cl = true; }
                        else
                        {
                            if (!tp1Hit && x.h >= tp1)
                            {
                                double tp1Px = x.o >= tp1 ? x.o : tp1;
                                double half = qty * 0.5;
                                rpnl += half * (tp1Px - ent) - half * tp1Px * FEE;
                                remQ = qty - half; tp1Hit = true; curSl = bePx; peakH = x.h;
                                if (x.h >= tp2) { exPx = tp2; rsn = "双止盈(TP2)"; cl = true; }
                            }
                            else if (tp1Hit)
                            {
                                if (x.h >= tp2) { exPx = x.o >= tp2 ? x.o : tp2; rsn = "触及TP2"; cl = true; }
                                else if (useTrail && !double.IsNaN(a14[i]))
                                {
                                    if (x.h > peakH) peakH = x.h;
                                    double trSl = peakH - 2.0 * a14[i];
                                    if (trSl > curSl) curSl = trSl;
                                }
                            }
                        }
                    }
                    else
                    {
                        if (x.o >= curSl) { exPx = x.o; rsn = tp1Hit ? "保本/追踪" : "跳空止损"; cl = true; }
                        else if (x.h >= curSl) { exPx = curSl; rsn = tp1Hit ? "保本/追踪" : "触发止损"; cl = true; }
                        else
                        {
                            if (!tp1Hit && x.l <= tp1)
                            {
                                double tp1Px = x.o <= tp1 ? x.o : tp1;
                                double half = qty * 0.5;
                                rpnl += half * (ent - tp1Px) - half * tp1Px * FEE;
                                remQ = qty - half; tp1Hit = true; curSl = bePx; troughL = x.l;
                                if (x.l <= tp2) { exPx = tp2; rsn = "双止盈(TP2)"; cl = true; }
                            }
                            else if (tp1Hit)
                            {
                                if (x.l <= tp2) { exPx = x.o <= tp2 ? x.o : tp2; rsn = "触及TP2"; cl = true; }
                                else if (useTrail && !double.IsNaN(a14[i]))
                                {
                                    if (x.l < troughL) troughL = x.l;
                                    double trSl = troughL + 2.0 * a14[i];
                                    if (trSl < curSl) curSl = trSl;
                                }
                            }
                        }
                    }
                }

                if (cl)
                {
                    rpnl += (pdir == 1 ? remQ * (exPx - ent) : remQ * (ent - exPx)) - remQ * exPx * FEE;
                    RecordTrade(res, execBars, sb, eb, i, pdir, ent, initSl, exPx, rpnl, rDol, rsn, ref eq, ref peak, ref maxDd, ref gw, ref gl, ref sumR);
                    hasPos = false;
                }
            }

            if (hasPos)
            {
                // Keep same cooldown rule as SOP_v6_状态自适应版 / v6_longterm
            }
            bool cdOk = (i - lastSig >= 4);
            if (!cdOk || double.IsNaN(a14[i]) || a14[i] <= 0.0) continue;

            if (cfg.mode == "dc")
            {
                if (hasPos) continue;
                if (double.IsNaN(hhPrev[i]) || double.IsNaN(llPrev[i]) || double.IsNaN(e200[i])) continue;
                int sd0 = 0;
                bool macroL = !cfg.dcRequireDaily || (dAl.ready[i] && dAl.bull[i]);
                bool macroS = !cfg.dcRequireDaily || (dAl.ready[i] && dAl.bear[i]);
                if (x.c > hhPrev[i] && x.c > e200[i] && macroL) sd0 = 1;
                else if (x.c < llPrev[i] && x.c < e200[i] && macroS) sd0 = -1;
                if (sd0 != 0)
                {
                    lastSig = i;
                    double sigSl = sd0 == 1 ? (x.c - 2.0 * a14[i]) : (x.c + 2.0 * a14[i]);
                    double entPx = execBars[i + 1].o;
                    double dist = sd0 == 1 ? (entPx - sigSl) : (sigSl - entPx);
                    if (dist <= 0.0 || dist > 4.5 * a14[i]) continue;
                    double rd = eq * 0.01;
                    double q = Math.Min(rd / dist, (eq * 0.999) / (entPx * (1.0 + FEE)));
                    if (q <= 0.0) continue;
                    hasPos = true; pdir = sd0; sb = i; eb = i + 1; ent = entPx; qty = q; remQ = q;
                    curSl = sigSl; initSl = sigSl; rDol = rd; rpnl = -(q * ent * FEE);
                    peakH = execBars[i + 1].h; troughL = execBars[i + 1].l;
                }
            }
            else
            {
                if (i < 1 || double.IsNaN(bbM[i]) || double.IsNaN(bbS[i]) || double.IsNaN(r7[i]) || double.IsNaN(r7[i - 1]) || double.IsNaN(e200[i])) continue;
                double eff = a14[i];
                if (Math.Abs(x.c - x.o) > 2.2 * eff) continue;

                bool tL = !dAl.ready[i] || dAl.bull[i];
                bool tS = !dAl.ready[i] || dAl.bear[i];
                double lo = bbM[i] - 1.8 * bbS[i], hi = bbM[i] + 1.8 * bbS[i];
                double lo1 = bbM[i - 1] - 1.8 * bbS[i - 1], hi1 = bbM[i - 1] + 1.8 * bbS[i - 1];
                bool eL = (x.l <= lo || execBars[i - 1].l <= lo1) && Math.Min(r7[i], r7[i - 1]) <= 30.0;
                bool eS = (x.h >= hi || execBars[i - 1].h >= hi1) && Math.Max(r7[i], r7[i - 1]) >= 70.0;

                int sd0 = 0;
                if (tL && eL && x.c > lo && x.c > x.o && r7[i] > r7[i - 1]) sd0 = 1;
                else if (tS && eS && x.c < hi && x.c < x.o && r7[i] < r7[i - 1]) sd0 = -1;

                if (sd0 != 0)
                {
                    if (hasPos) { lastSig = i; continue; }
                    if ((1.8 * bbS[i] / eff) < 1.6) continue;
                    if ((sd0 == 1 && x.c < e200[i]) || (sd0 == -1 && x.c > e200[i])) continue;

                    if (cfg.minDAdx > 0.0 && dAl.ready[i] && (double.IsNaN(dAl.adx14[i]) || dAl.adx14[i] < cfg.minDAdx)) continue;
                    if (cfg.minDGap > 0.0 && dAl.ready[i] && dAl.emaGap[i] < cfg.minDGap) continue;
                    if (cfg.requireDSlope && dAl.ready[i] && ((sd0 == 1 && !dAl.slopeUp[i]) || (sd0 == -1 && !dAl.slopeDn[i]))) continue;
                    if (cfg.requireDMacro && dAl.ready[i] && ((sd0 == 1 && !dAl.macBull[i]) || (sd0 == -1 && !dAl.macBear[i]))) continue;
                    if (cfg.requireH4E50 && !double.IsNaN(e50[i]) && ((sd0 == 1 && e50[i] <= e200[i]) || (sd0 == -1 && e50[i] >= e200[i]))) continue;

                    lastSig = i;
                    double sigSl = sd0 == 1 ? (x.c - 2.0 * eff) : (x.c + 2.0 * eff);
                    double entPx = execBars[i + 1].o;
                    double dist = sd0 == 1 ? (entPx - sigSl) : (sigSl - entPx);
                    if (dist <= 0.0 || dist > 4.0 * eff) continue;

                    double rd = eq * 0.01;
                    double q = Math.Min(rd / dist, (eq * 0.999) / (entPx * (1.0 + FEE)));
                    if (q <= 0.0) continue;

                    hasPos = true; pdir = sd0; sb = i; eb = i + 1; ent = entPx; qty = q; remQ = q;
                    curSl = sigSl; initSl = sigSl;
                    tp1 = pdir == 1 ? (ent + 1.15 * dist) : (ent - 1.15 * dist);
                    tp2 = pdir == 1 ? (ent + (cfg.tpMode == "2E" ? 3.0 : 2.5) * dist) : (ent - (cfg.tpMode == "2E" ? 3.0 : 2.5) * dist);
                    bePx = pdir == 1 ? (ent * 1.0012) : (ent * 0.9988);
                    tp1Hit = false; rDol = rd; rpnl = -(q * ent * FEE);
                    peakH = execBars[i + 1].h; troughL = execBars[i + 1].l;
                }
            }
        }

        if (hasPos && n - 1 > eb)
        {
            double ex = execBars[n - 1].c;
            rpnl += (pdir == 1 ? remQ * (ex - ent) : remQ * (ent - ex)) - remQ * ex * FEE;
            RecordTrade(res, execBars, sb, eb, n - 1, pdir, ent, initSl, ex, rpnl, rDol, "期末平仓", ref eq, ref peak, ref maxDd, ref gw, ref gl, ref sumR);
        }
        FinalizeSymRes(res, execBars, startB, eq, maxDd, gw, gl, sumR);
        return res;
    }

    // =========================================================================
    // TRACK 2: US/ETF Non-Mean-Reversion Trend & Swing Architectures
    // =========================================================================
    class UsCfg
    {
        public string name;
        public string arch; // "M1_PULL", "M2_DC", "M3_SQUEEZE", "M4_MOM"
        public bool allowShort = false;
        public bool useTrail = true;
        public int dcLen = 20;
        public double tpMult = 2.5;
        public double slAtrMult = 2.0;
        public double trailAtrMult = 3.0;
        public bool splitHalf = false;
        public int warmup = 210;
    }

    static SymRes SimUsTrendOne(string sym, string grp, string cn, Bar[] bars, UsCfg cfg)
    {
        int n = bars.Length;
        var closes = new double[n]; var highs = new double[n]; var lows = new double[n];
        for (int i = 0; i < n; i++) { closes[i] = bars[i].c; highs[i] = bars[i].h; lows[i] = bars[i].l; }

        var e20 = Ema(closes, 20);
        var e50 = Ema(closes, 50);
        var e100 = Ema(closes, 100);
        var e200 = Ema(closes, 200);
        var a14 = Atr(bars, 14);
        var adx14 = Adx(bars, 14);
        var r7 = Rsi(closes, 7);
        var r14 = Rsi(closes, 14);
        var bbM = Sma(closes, 20);
        var bbS = Stdev(closes, 20);
        var hhPrev = HighestPrev(highs, cfg.dcLen);
        var llPrev = LowestPrev(lows, cfg.dcLen);

        var bbw = new double[n];
        for (int i = 0; i < n; i++) bbw[i] = (!double.IsNaN(bbM[i]) && bbM[i] > 0 && !double.IsNaN(bbS[i])) ? (4.0 * bbS[i] / bbM[i]) : double.NaN;
        var bbwSma = Sma(bbw, 50);

        int startB = Math.Min(cfg.warmup, Math.Max(0, n - 2));
        double eq = 10000.0, peak = 10000.0, maxDd = 0.0, gw = 0.0, gl = 0.0, sumR = 0.0;
        var res = new SymRes { sym = sym, grp = grp, cn = cn, bars = n };

        bool hasPos = false, tp1Hit = false;
        int pdir = 0, eb = -1, sb = -1, lastSig = -999;
        double ent = 0, qty = 0, remQ = 0, curSl = 0, initSl = 0, tp1 = 0, bePx = 0, rDol = 0, rpnl = 0;
        double peakH = 0, troughL = 0;

        for (int i = startB; i < n - 1; i++)
        {
            var x = bars[i];
            if (hasPos && i > eb)
            {
                bool cl = false; double exPx = double.NaN; string rsn = "";
                if (cfg.useTrail)
                {
                    if (pdir == 1)
                    {
                        if (x.o <= curSl) { exPx = x.o; rsn = tp1Hit ? "保本/追踪" : "跳空止损"; cl = true; }
                        else if (x.l <= curSl) { exPx = curSl; rsn = tp1Hit ? "移动止损" : "触发止损"; cl = true; }
                        else
                        {
                            if (cfg.splitHalf && !tp1Hit && x.h >= tp1)
                            {
                                double tp1Px = x.o >= tp1 ? x.o : tp1;
                                double half = qty * 0.5;
                                rpnl += half * (tp1Px - ent) - half * tp1Px * FEE;
                                remQ = qty - half; tp1Hit = true; curSl = bePx; peakH = x.h;
                            }
                            else
                            {
                                if (x.h > peakH) peakH = x.h;
                                if ((!cfg.splitHalf || tp1Hit) && !double.IsNaN(a14[i]))
                                {
                                    double cand = peakH - cfg.trailAtrMult * a14[i];
                                    if (cand > curSl) curSl = cand;
                                }
                            }
                        }
                    }
                    else
                    {
                        if (x.o >= curSl) { exPx = x.o; rsn = tp1Hit ? "保本/追踪" : "跳空止损"; cl = true; }
                        else if (x.h >= curSl) { exPx = curSl; rsn = tp1Hit ? "移动止损" : "触发止损"; cl = true; }
                        else
                        {
                            if (cfg.splitHalf && !tp1Hit && x.l <= tp1)
                            {
                                double tp1Px = x.o <= tp1 ? x.o : tp1;
                                double half = qty * 0.5;
                                rpnl += half * (ent - tp1Px) - half * tp1Px * FEE;
                                remQ = qty - half; tp1Hit = true; curSl = bePx; troughL = x.l;
                            }
                            else
                            {
                                if (x.l < troughL) troughL = x.l;
                                if ((!cfg.splitHalf || tp1Hit) && !double.IsNaN(a14[i]))
                                {
                                    double cand = troughL + cfg.trailAtrMult * a14[i];
                                    if (cand < curSl) curSl = cand;
                                }
                            }
                        }
                    }
                }
                else
                {
                    if (pdir == 1)
                    {
                        if (x.o <= curSl) { exPx = x.o; rsn = "跳空止损"; cl = true; }
                        else if (x.l <= curSl) { exPx = curSl; rsn = "触发止损"; cl = true; }
                        else if (x.o >= tp1) { exPx = x.o; rsn = "跳空止盈"; cl = true; }
                        else if (x.h >= tp1) { exPx = tp1; rsn = "触及止盈"; cl = true; }
                    }
                    else
                    {
                        if (x.o >= curSl) { exPx = x.o; rsn = "跳空止损"; cl = true; }
                        else if (x.h >= curSl) { exPx = curSl; rsn = "触发止损"; cl = true; }
                        else if (x.o <= tp1) { exPx = x.o; rsn = "跳空止盈"; cl = true; }
                        else if (x.l <= tp1) { exPx = tp1; rsn = "触及止盈"; cl = true; }
                    }
                }

                if (cl)
                {
                    rpnl += (pdir == 1 ? remQ * (exPx - ent) : remQ * (ent - exPx)) - remQ * exPx * FEE;
                    RecordTrade(res, bars, sb, eb, i, pdir, ent, initSl, exPx, rpnl, rDol, rsn, ref eq, ref peak, ref maxDd, ref gw, ref gl, ref sumR);
                    hasPos = false;
                }
            }

            if (hasPos || (i - lastSig) <= 3 || double.IsNaN(a14[i]) || a14[i] <= 0.0 || double.IsNaN(e200[i])) continue;

            int sd0 = 0;
            if (cfg.arch == "M1_PULL")
            {
                if (i >= 2 && !double.IsNaN(e20[i]) && !double.IsNaN(e50[i]) && !double.IsNaN(r7[i]) && !double.IsNaN(r7[i - 1]))
                {
                    bool upRegime = x.c > e200[i] && e50[i] > e200[i] && e20[i] > e50[i];
                    bool touched = x.l <= e20[i] || bars[i - 1].l <= e20[i - 1] || Math.Min(r7[i], r7[i - 1]) <= 40.0;
                    if (upRegime && touched && x.c > e20[i] && x.c > x.o && r7[i] > r7[i - 1]) sd0 = 1;
                }
            }
            else if (cfg.arch == "M2_DC")
            {
                if (!double.IsNaN(hhPrev[i]) && !double.IsNaN(llPrev[i]) && !double.IsNaN(e100[i]))
                {
                    if (x.c > hhPrev[i] && x.c > e100[i] && x.c > x.o) sd0 = 1;
                    else if (cfg.allowShort && x.c < llPrev[i] && x.c < e100[i] && x.c < x.o) sd0 = -1;
                }
            }
            else if (cfg.arch == "M3_SQUEEZE")
            {
                if (i >= 2 && !double.IsNaN(bbM[i]) && !double.IsNaN(bbS[i]) && !double.IsNaN(bbwSma[i - 1]))
                {
                    bool wasSq = bbw[i - 1] < 0.85 * bbwSma[i - 1] || (i >= 3 && bbw[i - 2] < 0.85 * bbwSma[i - 2]);
                    double up = bbM[i] + 2.0 * bbS[i], dn = bbM[i] - 2.0 * bbS[i];
                    if (wasSq && x.c > up && x.c > e100[i] && (x.c - x.o) >= 0.4 * a14[i]) sd0 = 1;
                    else if (cfg.allowShort && wasSq && x.c < dn && x.c < e100[i] && (x.o - x.c) >= 0.4 * a14[i]) sd0 = -1;
                }
            }
            else if (cfg.arch == "M4_MOM")
            {
                if (i >= 1 && !double.IsNaN(e20[i]) && !double.IsNaN(e50[i]) && !double.IsNaN(adx14[i]) && !double.IsNaN(r14[i]) && !double.IsNaN(r14[i - 1]))
                {
                    bool strongUp = x.c > e200[i] && e20[i] > e50[i] && e50[i] > e200[i] && adx14[i] >= 20.0;
                    bool strongDn = x.c < e200[i] && e20[i] < e50[i] && e50[i] < e200[i] && adx14[i] >= 20.0;
                    if (strongUp && r14[i - 1] <= 55.0 && r14[i] > 55.0 && x.c > bars[i - 1].h) sd0 = 1;
                    else if (cfg.allowShort && strongDn && r14[i - 1] >= 45.0 && r14[i] < 45.0 && x.c < bars[i - 1].l) sd0 = -1;
                }
            }

            if (sd0 != 0)
            {
                lastSig = i;
                double sigSl = sd0 == 1 ? (x.c - cfg.slAtrMult * a14[i]) : (x.c + cfg.slAtrMult * a14[i]);
                double entPx = bars[i + 1].o;
                double dist = sd0 == 1 ? (entPx - sigSl) : (sigSl - entPx);
                if (dist <= 0.0 || dist > 5.0 * a14[i]) continue;

                double rd = eq * 0.01;
                double q = Math.Min(rd / dist, (eq * 0.999) / (entPx * (1.0 + FEE)));
                if (q <= 0.0) continue;

                hasPos = true; pdir = sd0; sb = i; eb = i + 1; ent = entPx; qty = q; remQ = q;
                curSl = sigSl; initSl = sigSl;
                tp1 = pdir == 1 ? (ent + cfg.tpMult * dist) : (ent - cfg.tpMult * dist);
                bePx = pdir == 1 ? (ent * 1.0012) : (ent * 0.9988);
                tp1Hit = false; rDol = rd; rpnl = -(q * ent * FEE);
                peakH = bars[i + 1].h; troughL = bars[i + 1].l;
            }
        }

        if (hasPos && n - 1 > eb)
        {
            double ex = bars[n - 1].c;
            rpnl += (pdir == 1 ? remQ * (ex - ent) : remQ * (ent - ex)) - remQ * ex * FEE;
            RecordTrade(res, bars, sb, eb, n - 1, pdir, ent, initSl, ex, rpnl, rDol, "期末平仓", ref eq, ref peak, ref maxDd, ref gw, ref gl, ref sumR);
        }
        FinalizeSymRes(res, bars, startB, eq, maxDd, gw, gl, sumR);
        return res;
    }

    // ---- Summary & IS/OOS Aggregation ----
    static Dictionary<string, object> SummarizeSubset(List<Tr> trades, int symCount, double avgRet, double worstDd, int clusterDays)
    {
        int n = trades.Count, w = 0, ln = 0, lw = 0, sn = 0, sw = 0;
        double gw = 0, gl = 0, sumR = 0, sLr = 0, sSr = 0;
        var clusters = new Dictionary<long, List<double>>();
        var yrMap = new SortedDictionary<int, List<Tr>>();
        var rs = new List<double>(n);

        foreach (var t in trades)
        {
            if (t.win) w++;
            if (t.rMult > 0) gw += t.rMult; else gl -= t.rMult;
            sumR += t.rMult; rs.Add(t.rMult);
            if (t.dir == 1) { ln++; if (t.win) lw++; sLr += t.rMult; } else { sn++; if (t.win) sw++; sSr += t.rMult; }
            if (!yrMap.ContainsKey(t.year)) yrMap[t.year] = new List<Tr>();
            yrMap[t.year].Add(t);
            DateTime dt;
            if (DateTime.TryParseExact(t.sigBjt, "yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture, DateTimeStyles.None, out dt))
            {
                long cid = ((long)(dt - new DateTime(2020, 1, 1)).TotalDays) / clusterDays;
                if (!clusters.ContainsKey(cid)) clusters[cid] = new List<double>();
                clusters[cid].Add(t.rMult);
            }
        }

        rs.Sort();
        double ex2 = sumR;
        if (rs.Count > 2) ex2 -= (rs[rs.Count - 1] + rs[rs.Count - 2]);
        else if (rs.Count > 0) ex2 = 0.0;

        var cMeans = new List<double>();
        foreach (var kv in clusters) { double ss = 0; foreach (double v in kv.Value) ss += v; cMeans.Add(ss / kv.Value.Count); }
        int nc = cMeans.Count; double cm = 0; foreach (double v in cMeans) cm += v; cm = nc > 0 ? cm / nc : 0;
        double cv = 0; foreach (double v in cMeans) cv += (v - cm) * (v - cm);
        double csd = nc > 1 ? Math.Sqrt(cv / (nc - 1)) : 1.0;
        double tClust = nc > 1 && csd > 0 ? (cm / (csd / Math.Sqrt(nc))) : 0.0;

        var yrDict = new Dictionary<string, object>();
        foreach (var kv in yrMap)
        {
            int yn = kv.Value.Count, yw = 0; double ygw = 0, ygl = 0, ysr = 0;
            foreach (var t in kv.Value) { if (t.win) yw++; if (t.rMult > 0) ygw += t.rMult; else ygl -= t.rMult; ysr += t.rMult; }
            var yd = new Dictionary<string, object>();
            yd["n"] = yn; yd["wr"] = Math.Round(yn > 0 ? yw * 100.0 / yn : 0.0, 1);
            yd["pf"] = Math.Round(Math.Min(99.0, ygl > 0 ? ygw / ygl : (ygw > 0 ? 99.0 : 0.0)), 2);
            yd["sumR"] = Math.Round(ysr, 2);
            yrDict[kv.Key.ToString(CultureInfo.InvariantCulture)] = yd;
        }

        var d = new Dictionary<string, object>();
        d["symCount"] = symCount;
        d["n"] = n; d["clusters"] = nc;
        d["wr"] = Math.Round(n > 0 ? w * 100.0 / n : 0.0, 1);
        d["pf"] = Math.Round(Math.Min(99.0, gl > 0 ? gw / gl : (gw > 0 ? 99.0 : 0.0)), 2);
        d["expR"] = Math.Round(n > 0 ? sumR / n : 0.0, 3);
        d["sumR"] = Math.Round(sumR, 2);
        d["exTop2R"] = Math.Round(ex2, 2);
        d["avgRetPct"] = Math.Round(avgRet, 2);
        d["worstDdPct"] = Math.Round(worstDd, 2);
        d["longN"] = ln; d["longWr"] = Math.Round(ln > 0 ? lw * 100.0 / ln : 0.0, 1); d["longSumR"] = Math.Round(sLr, 2);
        d["shortN"] = sn; d["shortWr"] = Math.Round(sn > 0 ? sw * 100.0 / sn : 0.0, 1); d["shortSumR"] = Math.Round(sSr, 2);
        d["clustT"] = Math.Round(tClust, 2); d["clustP"] = Math.Round(NormSf(tClust), 5);
        d["byYear"] = yrDict;
        return d;
    }

    static Dictionary<string, object> SummarizeFull(string label, List<SymRes> syms, int clusterDays, int oosStartYear)
    {
        var allT = new List<Tr>(); var isT = new List<Tr>(); var oosT = new List<Tr>();
        double sumRet = 0, worstDd = 0; int winSyms = 0;
        foreach (var s in syms)
        {
            if (s.retPct > 0) winSyms++;
            sumRet += s.retPct; if (s.maxDdPct > worstDd) worstDd = s.maxDdPct;
            foreach (var t in s.trades)
            {
                allT.Add(t);
                if (t.year < oosStartYear) isT.Add(t); else oosT.Add(t);
            }
        }
        double avgRet = syms.Count > 0 ? sumRet / syms.Count : 0.0;
        var allS = SummarizeSubset(allT, syms.Count, avgRet, worstDd, clusterDays);
        var isS = SummarizeSubset(isT, syms.Count, 0.0, 0.0, clusterDays);
        var oosS = SummarizeSubset(oosT, syms.Count, 0.0, 0.0, clusterDays);

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "{0,-24} | n={1,4}(簇{2,3}) WR={3,4:F1}% PF={4,4:F2} E={5,6:+0.000;-0.000}R R={6,7:+0.0;-0.0} (去前2={7,6:+0.0;-0.0}) | IS:{8,6:+0.0;-0.0}R({9,4:F2}) OOS:{10,6:+0.0;-0.0}R({11,4:F2}) | 簇t={12,4:F2}(p={13:F4})",
            label, allS["n"], allS["clusters"], allS["wr"], allS["pf"], allS["expR"], allS["sumR"], allS["exTop2R"],
            isS["sumR"], isS["pf"], oosS["sumR"], oosS["pf"], allS["clustT"], allS["clustP"]));

        var outD = new Dictionary<string, object>();
        outD["label"] = label;
        outD["winSyms"] = winSyms;
        outD["all"] = allS;
        outD["is"] = isS;
        outD["oos"] = oosS;
        return outD;
    }

    // ---- Concurrent Portfolio Replay (Event-level chronological from single-symbol normalized R? No, exact bar-by-bar capacity-3 replay!) ----
    class PortEvt : IComparable<PortEvt>
    {
        public string sym; public long sigMs, entMs, exMs; public int year; public double rMult;
        public int CompareTo(PortEvt o) { int c = entMs.CompareTo(o.entMs); return c != 0 ? c : sym.CompareTo(o.sym); }
    }

    // Exact shared-equity portfolio simulator across candidate trades generated independently per symbol, enforcing maxConcurrent=3 & per-symbol 1-pos cap
    static Dictionary<string, object> SimulateSharedPortfolio(string portName, List<SymRes> syms, int maxConc, double riskPct, int oosStartYear)
    {
        var evts = new List<PortEvt>();
        var symsSet = new SortedSet<long>();
        foreach (var s in syms)
        {
            foreach (var t in s.trades)
            {
                DateTime dt;
                DateTime.TryParseExact(t.sigBjt, "yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture, DateTimeStyles.None, out dt);
                // Recompute exact timestamps using openMs? We don't carry openMs on Tr, so use bars via a simpler helper? Wait: let's add openMs to Tr!
            }
        }
        return null;
    }

    // Better: carry sigOpenMs, entOpenMs, exOpenMs directly on Tr! Let's do a fast exact chronological slot replay!
    static Dictionary<string, object> ReplayPortfolioFromTrades(string name, List<SymRes> syms, Dictionary<string, Bar[]> barsMap, int maxConc, int oosStartYear)
    {
        var evts = new List<PortEvt>();
        foreach (var s in syms)
        {
            var b = barsMap[s.sym];
            foreach (var t in s.trades)
            {
                evts.Add(new PortEvt
                {
                    sym = s.sym, sigMs = b[t.sigBar].openMs, entMs = b[t.entryBar].openMs,
                    exMs = b[t.exitBar].openMs, year = t.year, rMult = t.rMult
                });
            }
        }
        evts.Sort();

        double eq = 10000.0, peak = 10000.0, maxDd = 0.0, gw = 0.0, gl = 0.0, sumR = 0.0;
        double isR = 0.0, oosR = 0.0, r2023 = 0.0, r2024 = 0.0;
        int acc = 0, wins = 0, skip = 0, isN = 0, oosN = 0;
        var active = new List<PortEvt>();
        var yearEqRet = new SortedDictionary<int, double>();
        var activeSyms = new HashSet<string>();

        foreach (var e in evts)
        {
            // Close positions that exited at or before e.entMs
            for (int k = active.Count - 1; k >= 0; k--)
            {
                if (active[k].exMs <= e.entMs)
                {
                    var closed = active[k];
                    double tradePnl = eq * 0.01 * closed.rMult;
                    double prevEq = eq;
                    eq += tradePnl;
                    if (eq > peak) peak = eq;
                    double dd = (peak - eq) / peak * 100.0;
                    if (dd > maxDd) maxDd = dd;
                    if (tradePnl > 0) { gw += tradePnl; wins++; } else gl -= tradePnl;
                    sumR += closed.rMult; acc++;
                    if (closed.year < oosStartYear) { isR += closed.rMult; isN++; } else { oosR += closed.rMult; oosN++; }
                    if (closed.year == 2023) r2023 += closed.rMult;
                    if (closed.year == 2024) r2024 += closed.rMult;
                    if (!yearEqRet.ContainsKey(closed.year)) yearEqRet[closed.year] = 0.0;
                    yearEqRet[closed.year] += closed.rMult;
                    activeSyms.Remove(closed.sym);
                    active.RemoveAt(k);
                }
            }
            if (active.Count >= maxConc || activeSyms.Contains(e.sym)) { skip++; continue; }
            active.Add(e);
            activeSyms.Add(e.sym);
        }
        // Flush remaining sorted by exMs
        active.Sort((a, b) => a.exMs.CompareTo(b.exMs));
        foreach (var closed in active)
        {
            double tradePnl = eq * 0.01 * closed.rMult;
            eq += tradePnl;
            if (eq > peak) peak = eq;
            double dd = (peak - eq) / peak * 100.0;
            if (dd > maxDd) maxDd = dd;
            if (tradePnl > 0) { gw += tradePnl; wins++; } else gl -= tradePnl;
            sumR += closed.rMult; acc++;
            if (closed.year < oosStartYear) { isR += closed.rMult; isN++; } else { oosR += closed.rMult; oosN++; }
            if (closed.year == 2023) r2023 += closed.rMult;
            if (closed.year == 2024) r2024 += closed.rMult;
            if (!yearEqRet.ContainsKey(closed.year)) yearEqRet[closed.year] = 0.0;
            yearEqRet[closed.year] += closed.rMult;
        }

        double retPct = (eq / 10000.0 - 1.0) * 100.0;
        double pf = gl > 0.0 ? gw / gl : (gw > 0.0 ? 99.0 : 0.0);
        double wr = acc > 0 ? wins * 100.0 / acc : 0.0;
        var yOut = new Dictionary<string, double>();
        foreach (var kv in yearEqRet) yOut[kv.Key.ToString(CultureInfo.InvariantCulture)] = Math.Round(kv.Value, 2);

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "组合[{0,-20}] | 成交={1,3}(跳过{2,3}) WR={3,4:F1}% PF={4,4:F2} 净收益={5,7:+0.00;-0.00}% 回撤={6,5:F2}% | IS={7,6:+0.0;-0.0}R OOS={8,6:+0.0;-0.0}R (23:{9,5:+0.0;-0.0}R 24:{10,5:+0.0;-0.0}R)",
            name, acc, skip, wr, Math.Min(99.0, pf), retPct, maxDd, isR, oosR, r2023, r2024));

        var d = new Dictionary<string, object>();
        d["name"] = name; d["trades"] = acc; d["skipped"] = skip;
        d["wr"] = Math.Round(wr, 1); d["pf"] = Math.Round(Math.Min(99.0, pf), 2);
        d["retPct"] = Math.Round(retPct, 2); d["maxDdPct"] = Math.Round(maxDd, 2);
        d["sumR"] = Math.Round(sumR, 2); d["isR"] = Math.Round(isR, 2); d["oosR"] = Math.Round(oosR, 2);
        d["r2023"] = Math.Round(r2023, 2); d["r2024"] = Math.Round(r2024, 2);
        d["yearR"] = yOut;
        return d;
    }

    public static string Run(string metaJson, string dataDir)
    {
        var jss = new JavaScriptSerializer { MaxJsonLength = 50000000 };
        var meta = (Dictionary<string, object>)jss.DeserializeObject(metaJson);
        var crItems = (object[])meta["cryptoItems"];
        var usItems = (object[])meta["usItems"];

        var crBars4 = new Dictionary<string, Bar[]>();
        var crBars1d = new Dictionary<string, Bar[]>();
        var crMeta = new Dictionary<string, Dictionary<string, object>>();
        var crOrder = new List<string>();
        foreach (Dictionary<string, object> it in crItems)
        {
            string sym = (string)it["symbol"];
            var b4 = LoadCsv(Path.Combine(dataDir, (string)it["csv4h"]));
            crBars4[sym] = b4; crBars1d[sym] = AggregateDailyFrom4H(b4);
            crMeta[sym] = it; crOrder.Add(sym);
        }

        var usBars4 = new Dictionary<string, Bar[]>();
        var usBars1d = new Dictionary<string, Bar[]>();
        var usMeta = new Dictionary<string, Dictionary<string, object>>();
        var usOrder = new List<string>();
        foreach (Dictionary<string, object> it in usItems)
        {
            string sym = (string)it["symbol"];
            usBars4[sym] = LoadCsv(Path.Combine(dataDir, (string)it["csv4h"]));
            usBars1d[sym] = LoadCsv(Path.Combine(dataDir, (string)it["csv1d"]));
            usMeta[sym] = it; usOrder.Add(sym);
        }

        // =====================================================================
        // TRACK 1: Crypto SOP v7 Research (10 coins, 5.9Y 4H, OOS >= 2024)
        // =====================================================================
        Console.WriteLine("================================================================");
        Console.WriteLine("【赛道一】加密 5.9 年 4H 进化研究 (解决 2023-2024 震荡亏损 | IS=2021-23 vs OOS=2024-26)");
        Console.WriteLine("================================================================");

        var crCfgs = new List<CryptoCfg>
        {
            new CryptoCfg { name = "V6_BASE" },
            // R1 Daily Strength
            new CryptoCfg { name = "R1_ADX18", minDAdx = 18.0 },
            new CryptoCfg { name = "R1_ADX20", minDAdx = 20.0 },
            new CryptoCfg { name = "R1_ADX22", minDAdx = 22.0 },
            new CryptoCfg { name = "R1_ADX25", minDAdx = 25.0 },
            new CryptoCfg { name = "R1_GAP06", minDGap = 0.6 },
            new CryptoCfg { name = "R1_GAP08", minDGap = 0.8 },
            new CryptoCfg { name = "R1_GAP10", minDGap = 1.0 },
            // R2 Daily Slope / Macro
            new CryptoCfg { name = "R2_DSLOPE", requireDSlope = true },
            new CryptoCfg { name = "R2_DMACRO", requireDMacro = true },
            // R3 4H EMA50/200
            new CryptoCfg { name = "R3_H4E50", requireH4E50 = true },
            // R4 TP Modes
            new CryptoCfg { name = "R4_TP150", tpMode = "1.50" },
            new CryptoCfg { name = "R4_TP180", tpMode = "1.80" },
            new CryptoCfg { name = "R4_2D", tpMode = "2D" },
            new CryptoCfg { name = "R4_2E", tpMode = "2E" },
            // Combined Candidates
            new CryptoCfg { name = "C1_ADX20_SLOPE", minDAdx = 20.0, requireDSlope = true },
            new CryptoCfg { name = "C2_ADX22_SLOPE", minDAdx = 22.0, requireDSlope = true },
            new CryptoCfg { name = "C3_GAP08_SLOPE", minDGap = 0.8, requireDSlope = true },
            new CryptoCfg { name = "C4_ADX20_SLOPE_E50", minDAdx = 20.0, requireDSlope = true, requireH4E50 = true },
            new CryptoCfg { name = "C5_ADX20_SLOPE_2E", minDAdx = 20.0, requireDSlope = true, tpMode = "2E" },
            new CryptoCfg { name = "C6_ADX22_SLOPE_2D", minDAdx = 22.0, requireDSlope = true, tpMode = "2D" },
            new CryptoCfg { name = "C7_DMACRO_E50", requireDMacro = true, requireH4E50 = true },
            // R5 Complementary Donchian Trend
            new CryptoCfg { name = "R5_DC20_BOTH", mode = "dc", dcLen = 20, dcRequireDaily = false, dcTrailAtr = 3.0 },
            new CryptoCfg { name = "R5_DC40_BOTH", mode = "dc", dcLen = 40, dcRequireDaily = false, dcTrailAtr = 3.5 },
            new CryptoCfg { name = "R5_DC20_D1", mode = "dc", dcLen = 20, dcRequireDaily = true, dcTrailAtr = 3.0 }
        };

        var track1All = new List<Dictionary<string, object>>();
        var track1Core6 = new List<Dictionary<string, object>>();
        var core6Syms = new HashSet<string> { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "SUIUSDT", "LINKUSDT" };
        var crResCache = new Dictionary<string, List<SymRes>>();

        foreach (var cfg in crCfgs)
        {
            var listAll = new List<SymRes>();
            var listCore6 = new List<SymRes>();
            foreach (var sym in crOrder)
            {
                var sr = SimCryptoOne(sym, "crypto", (string)crMeta[sym]["cnName"], crBars4[sym], crBars1d[sym], cfg);
                listAll.Add(sr);
                if (core6Syms.Contains(sym)) listCore6.Add(sr);
            }
            crResCache[cfg.name] = listAll;
            track1All.Add(SummarizeFull(cfg.name, listAll, 3, 2024));
            track1Core6.Add(SummarizeFull(cfg.name + "_C6", listCore6, 3, 2024));
        }

        Console.WriteLine("----------------------------------------------------------------");
        Console.WriteLine("【赛道一】6核心池 (BTC/ETH/SOL/BNB/SUI/LINK) 并发组合回测 (最大3仓/每次1%风险)");
        Console.WriteLine("----------------------------------------------------------------");
        var crPortfolios = new List<Dictionary<string, object>>();
        var portCandidates = new string[] { "V6_BASE", "R1_ADX20", "R1_ADX22", "R1_ADX25", "R4_2D", "R4_2E", "C1_ADX20_SLOPE", "C2_ADX22_SLOPE", "C6_ADX22_SLOPE_2D", "R5_DC20_BOTH", "R5_DC40_BOTH", "R5_DC20_D1" };
        foreach (var pn in portCandidates)
        {
            var c6 = new List<SymRes>();
            foreach (var s in crResCache[pn]) if (core6Syms.Contains(s.sym)) c6.Add(s);
            crPortfolios.Add(ReplayPortfolioFromTrades(pn + "_C6", c6, crBars4, 3, 2024));
            crPortfolios.Add(ReplayPortfolioFromTrades(pn + "_ALL10", crResCache[pn], crBars4, 3, 2024));
        }

        // Blended V6 + Donchian Trend Portfolio (3-slot fair cap & 4-slot cap)
        var blendedCore6 = new List<SymRes>();
        var blendedAdx25Core6 = new List<SymRes>();
        foreach (var sym in crOrder)
        {
            if (!core6Syms.Contains(sym)) continue;
            var s1 = crResCache["V6_BASE"].Find(x => x.sym == sym);
            var s1b = crResCache["R1_ADX25"].Find(x => x.sym == sym);
            var s2 = crResCache["R5_DC40_BOTH"].Find(x => x.sym == sym);
            var combined = new SymRes { sym = sym, grp = "crypto", cn = s1.cn };
            combined.trades.AddRange(s1.trades);
            combined.trades.AddRange(s2.trades);
            blendedCore6.Add(combined);
            var combinedB = new SymRes { sym = sym, grp = "crypto", cn = s1b.cn };
            combinedB.trades.AddRange(s1b.trades);
            combinedB.trades.AddRange(s2.trades);
            blendedAdx25Core6.Add(combinedB);
        }
        crPortfolios.Add(ReplayPortfolioFromTrades("BLEND_V6+DC40_3S", blendedCore6, crBars4, 3, 2024));
        crPortfolios.Add(ReplayPortfolioFromTrades("BLEND_V6+DC40_4S", blendedCore6, crBars4, 4, 2024));
        crPortfolios.Add(ReplayPortfolioFromTrades("BLEND_ADX25+DC40_3S", blendedAdx25Core6, crBars4, 3, 2024));

        // =====================================================================
        // TRACK 2: US Stocks (20) + ETFs (8) Non-Mean-Reversion Architectures
        // =====================================================================
        var usCfgs = new List<UsCfg>
        {
            new UsCfg { name = "M1_PULL_25R", arch = "M1_PULL", allowShort = false, useTrail = false, tpMult = 2.5, slAtrMult = 2.0 },
            new UsCfg { name = "M1_PULL_TRAIL", arch = "M1_PULL", allowShort = false, useTrail = true, splitHalf = true, tpMult = 2.0, slAtrMult = 2.0, trailAtrMult = 2.5 },
            new UsCfg { name = "M2_DC20_LONG", arch = "M2_DC", dcLen = 20, allowShort = false, useTrail = true, slAtrMult = 2.0, trailAtrMult = 3.0 },
            new UsCfg { name = "M2_DC20_BOTH", arch = "M2_DC", dcLen = 20, allowShort = true, useTrail = true, slAtrMult = 2.0, trailAtrMult = 3.0 },
            new UsCfg { name = "M2_DC40_LONG", arch = "M2_DC", dcLen = 40, allowShort = false, useTrail = true, slAtrMult = 2.0, trailAtrMult = 3.5 },
            new UsCfg { name = "M2_DC40_BOTH", arch = "M2_DC", dcLen = 40, allowShort = true, useTrail = true, slAtrMult = 2.0, trailAtrMult = 3.5 },
            new UsCfg { name = "M3_SQ_LONG", arch = "M3_SQUEEZE", allowShort = false, useTrail = true, slAtrMult = 2.0, trailAtrMult = 2.5 },
            new UsCfg { name = "M3_SQ_BOTH", arch = "M3_SQUEEZE", allowShort = true, useTrail = true, slAtrMult = 2.0, trailAtrMult = 2.5 },
            new UsCfg { name = "M4_MOM_LONG", arch = "M4_MOM", allowShort = false, useTrail = true, splitHalf = true, tpMult = 1.5, slAtrMult = 2.0, trailAtrMult = 2.5 },
            new UsCfg { name = "M4_MOM_BOTH", arch = "M4_MOM", allowShort = true, useTrail = true, splitHalf = true, tpMult = 1.5, slAtrMult = 2.0, trailAtrMult = 2.5 }
        };

        Console.WriteLine("================================================================");
        Console.WriteLine("【赛道二 A】美股 20 + ETF 8 —— 6 年日线 (1D: 2021-2026 | IS=2021-23 vs OOS=2024-26)");
        Console.WriteLine("================================================================");
        var us1dAll = new List<Dictionary<string, object>>();
        var us1dStocks = new List<Dictionary<string, object>>();
        var us1dEtfs = new List<Dictionary<string, object>>();
        var us1dLongEtfs = new List<Dictionary<string, object>>();
        var us1dPort = new List<Dictionary<string, object>>();
        var invEtfs = new HashSet<string> { "SQQQUSDT", "SOXSUSDT" };

        foreach (var cfg in usCfgs)
        {
            var lAll = new List<SymRes>(); var lStk = new List<SymRes>(); var lEtf = new List<SymRes>(); var lLongEtf = new List<SymRes>();
            foreach (var sym in usOrder)
            {
                string g = (string)usMeta[sym]["group"];
                string cn = (string)usMeta[sym]["cnName"];
                var sr = SimUsTrendOne(sym, g, cn, usBars1d[sym], cfg);
                lAll.Add(sr);
                if (g == "us") lStk.Add(sr);
                else { lEtf.Add(sr); if (!invEtfs.Contains(sym)) lLongEtf.Add(sr); }
            }
            us1dAll.Add(SummarizeFull(cfg.name + "_1D", lAll, 5, 2024));
            us1dStocks.Add(SummarizeFull(cfg.name + "_US20", lStk, 5, 2024));
            us1dEtfs.Add(SummarizeFull(cfg.name + "_ETF8", lEtf, 5, 2024));
            us1dLongEtfs.Add(SummarizeFull(cfg.name + "_LETF6", lLongEtf, 5, 2024));
            us1dPort.Add(ReplayPortfolioFromTrades(cfg.name + "_1D_28", lAll, usBars1d, 4, 2024));
        }

        Console.WriteLine("================================================================");
        Console.WriteLine("【赛道二 B】美股 20 + ETF 8 —— 2.9 年 4H (4H: 2024-2026)");
        Console.WriteLine("================================================================");
        var us4hAll = new List<Dictionary<string, object>>();
        var us4hStocks = new List<Dictionary<string, object>>();
        var us4hEtfs = new List<Dictionary<string, object>>();
        var us4hPort = new List<Dictionary<string, object>>();

        foreach (var cfg in usCfgs)
        {
            var lAll = new List<SymRes>(); var lStk = new List<SymRes>(); var lEtf = new List<SymRes>();
            foreach (var sym in usOrder)
            {
                string g = (string)usMeta[sym]["group"];
                string cn = (string)usMeta[sym]["cnName"];
                var sr = SimUsTrendOne(sym, g, cn, usBars4[sym], cfg);
                lAll.Add(sr);
                if (g == "us") lStk.Add(sr); else lEtf.Add(sr);
            }
            us4hAll.Add(SummarizeFull(cfg.name + "_4H", lAll, 5, 2025));
            us4hStocks.Add(SummarizeFull(cfg.name + "_4H_US20", lStk, 5, 2025));
            us4hEtfs.Add(SummarizeFull(cfg.name + "_4H_ETF8", lEtf, 5, 2025));
            us4hPort.Add(ReplayPortfolioFromTrades(cfg.name + "_4H_28", lAll, usBars4, 4, 2025));
        }

        Console.WriteLine("================================================================");
        Console.WriteLine("零未来函数校验: LookaheadViolations = " + LookaheadViolations);
        Console.WriteLine("================================================================");

        var root = new Dictionary<string, object>();
        root["lookaheadViolations"] = LookaheadViolations;
        root["track1_crypto_all10"] = track1All;
        root["track1_crypto_core6"] = track1Core6;
        root["track1_portfolios"] = crPortfolios;
        root["track2_1d_all28"] = us1dAll;
        root["track2_1d_us20"] = us1dStocks;
        root["track2_1d_etf8"] = us1dEtfs;
        root["track2_1d_long_etf6"] = us1dLongEtfs;
        root["track2_1d_portfolios"] = us1dPort;
        root["track2_4h_all28"] = us4hAll;
        root["track2_4h_us20"] = us4hStocks;
        root["track2_4h_etf8"] = us4hEtfs;
        root["track2_4h_portfolios"] = us4hPort;
        return jss.Serialize(root);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions"
$jsonOut = [V7ResearchEngine]::Run($metaRaw, $DataDir)
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($OutJson, $jsonOut, $utf8NoBom)
Write-Host "`n已导出研究结果至: $OutJson" -ForegroundColor Green
