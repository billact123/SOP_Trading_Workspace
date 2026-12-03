# SOP v5（单标的专属模型） vs SOP v6（默认状态自适应）极限长周期全维深度对比引擎
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_v5_vs_v6.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$FullDir     = Join-Path $BacktestDir "data\v5_vs_v6_full"
$LongDir     = Join-Path $BacktestDir "data\v6_longterm"
$ScaleDir    = Join-Path $BacktestDir "data\v4_scale"
$MetaPath    = Join-Path $FullDir "meta.json"
$OutJson     = Join-Path $BacktestDir "results_v5_vs_v6_full.json"

if (-not (Test-Path $MetaPath)) {
    throw "未找到元数据文件: $MetaPath (请先运行 fetch_v5_vs_v6_full.ps1)"
}

$metaRaw = Get-Content $MetaPath -Raw -Encoding UTF8

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Web.Script.Serialization;

public class V5VsV6Engine
{
    public const double FEE = 0.0005;

    public struct Bar
    {
        public long openMs, closeMs;
        public double o, h, l, c, v;
        public int utcDay, utcKey, weekKey;
    }

    public class MacroAlign
    {
        public bool[] ready, d1034B, d1034S, d34B, d34S, strong;
        public int[] prevMacroKey;
    }

    public class PreData
    {
        public int n;
        public Bar[] bars;
        public double[] closes, ema50, ema200, atr14, atr42, adx4h, rsi7;
        public double[] bb20Mid, bb20Sd, bb24Mid, bb24Sd, bb42Mid, bb42Sd;
        public MacroAlign macro;
        public bool macroByWeek;
    }

    public class Cfg
    {
        public string label;
        public int warmup, bbLen;
        public double bbMult, rsiCut, slMult, minBarRatio, maxBodyMult, minBbwAtr, tp1R, tp2R, trailAtr;
        public bool useEffAtr, skipWeekend, useEma200, daily34Only, shieldE200, splitEnabled, round1Cooldown, macroByWeek;
    }

    public class Tr
    {
        public string sym, grp, cn, reason, sigBjt, exitBjt;
        public int year, dir, sigBar, entryBar, exitBar;
        public long sigMs;
        public double entry, sl, exit, pnl, rMult, bbwAtr;
        public bool win, counterE200, isSplit;
    }

    public class SymRes
    {
        public string sym, grp, cn, v5Model;
        public int bars, n, wins, ln, lw, sn, sw, maxConsecLoss;
        public double wr, pf, expR, retPct, maxDdPct, sumR, exTop2R, pBinom, days;
        public Dictionary<string, double> yearR = new Dictionary<string, double>();
        public Dictionary<string, int> yearN = new Dictionary<string, int>();
        public List<Tr> trades = new List<Tr>();
    }

    // ---- Technical Indicators ----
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

    static double[] TrueRange(Bar[] b)
    {
        int n = b.Length;
        var o = new double[n];
        for (int i = 0; i < n; i++)
            o[i] = i == 0 ? (b[i].h - b[i].l) : Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - b[i - 1].c), Math.Abs(b[i].l - b[i - 1].c)));
        return o;
    }

    static double[] Atr(Bar[] b, int len) { return Rma(TrueRange(b), len); }

    static double[] Adx(Bar[] b, int len)
    {
        int n = b.Length;
        var tr = TrueRange(b);
        var pdm = new double[n]; var mdm = new double[n];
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
        int n = c.Length;
        var u = new double[n]; var d = new double[n]; var o = new double[n];
        for (int i = 0; i < n; i++) { u[i] = double.NaN; d[i] = double.NaN; o[i] = double.NaN; }
        for (int i = 1; i < n; i++) { double x = c[i] - c[i - 1]; u[i] = x > 0 ? x : 0.0; d[i] = x < 0 ? -x : 0.0; }
        var au = Rma(u, len); var ad = Rma(d, len);
        for (int i = 0; i < n; i++) if (!double.IsNaN(au[i]) && !double.IsNaN(ad[i])) o[i] = ad[i] == 0 ? 100.0 : (au[i] == 0 ? 0.0 : (100.0 - 100.0 / (1.0 + au[i] / ad[i])));
        return o;
    }

    static double[] Stdev(double[] a, int len)
    {
        int n = a.Length;
        var m = Sma(a, len); var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        for (int i = len - 1; i < n; i++)
        {
            if (double.IsNaN(m[i])) continue;
            double s = 0.0; bool ok = true;
            for (int j = i - len + 1; j <= i; j++) { if (double.IsNaN(a[j])) { ok = false; break; } s += (a[j] - m[i]) * (a[j] - m[i]); }
            if (ok) o[i] = Math.Sqrt(s / len);
        }
        return o;
    }

    static Bar[] LoadCsv(string p)
    {
        var lines = File.ReadAllLines(p);
        var list = new List<Bar>(lines.Length);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++)
        {
            string ln = lines[i].Trim();
            if (ln.Length == 0) continue;
            var f = ln.Split(',');
            if (f.Length < 7) continue;
            long oms = long.Parse(f[0], CultureInfo.InvariantCulture);
            long cms = long.Parse(f[1], CultureInfo.InvariantCulture);
            var dt = epoch.AddMilliseconds(oms);
            long daysEpoch = oms / 86400000L;
            int wk = (int)((daysEpoch + 3) / 7);
            list.Add(new Bar
            {
                openMs = oms, closeMs = cms,
                o = double.Parse(f[2], CultureInfo.InvariantCulture),
                h = double.Parse(f[3], CultureInfo.InvariantCulture),
                l = double.Parse(f[4], CultureInfo.InvariantCulture),
                c = double.Parse(f[5], CultureInfo.InvariantCulture),
                v = double.Parse(f[6], CultureInfo.InvariantCulture),
                utcDay = (int)dt.DayOfWeek,
                utcKey = dt.Year * 10000 + dt.Month * 100 + dt.Day,
                weekKey = wk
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
            if (dk != curD || !hasAcc) { acc = bars4h[i]; acc.utcKey = dk; curD = dk; hasAcc = true; }
            else
            {
                if (bars4h[i].h > acc.h) acc.h = bars4h[i].h;
                if (bars4h[i].l < acc.l) acc.l = bars4h[i].l;
                acc.c = bars4h[i].c;
            }
        }
        return list.ToArray();
    }

    static Bar[] AggregateWeeklyFromDaily(Bar[] dailyBars)
    {
        var list = new List<Bar>();
        int curW = -1; Bar acc = new Bar(); bool hasAcc = false;
        for (int i = 0; i < dailyBars.Length; i++)
        {
            int wk = dailyBars[i].weekKey;
            if (curW != -1 && wk != curW && hasAcc) list.Add(acc);
            if (wk != curW || !hasAcc) { acc = dailyBars[i]; acc.weekKey = wk; curW = wk; hasAcc = true; }
            else
            {
                if (dailyBars[i].h > acc.h) acc.h = dailyBars[i].h;
                if (dailyBars[i].l < acc.l) acc.l = dailyBars[i].l;
                acc.c = dailyBars[i].c;
            }
        }
        return list.ToArray();
    }

    static MacroAlign AlignExternalMacro(Bar[] execBars, Bar[] macroBars, bool byWeek)
    {
        int n = execBars.Length, m = macroBars.Length;
        var ma = new MacroAlign
        {
            ready = new bool[n], d1034B = new bool[n], d1034S = new bool[n],
            d34B = new bool[n], d34S = new bool[n], strong = new bool[n], prevMacroKey = new int[n]
        };
        if (m < 40) return ma;

        var mc = new double[m];
        for (int i = 0; i < m; i++) mc[i] = macroBars[i].c;
        var e10 = Ema(mc, 10);
        var e34 = Ema(mc, 34);
        var mAtr = Atr(macroBars, 14);
        var mAdx = Adx(macroBars, 14);

        int ptr = -1;
        for (int i = 0; i < n; i++)
        {
            int curKey = byWeek ? execBars[i].weekKey : execBars[i].utcKey;
            while (ptr + 1 < m && (byWeek ? macroBars[ptr + 1].weekKey : macroBars[ptr + 1].utcKey) < curKey) ptr++;
            ma.prevMacroKey[i] = ptr >= 0 ? (byWeek ? macroBars[ptr].weekKey : macroBars[ptr].utcKey) : -1;
            if (ptr >= 0 && !double.IsNaN(e10[ptr]) && !double.IsNaN(e34[ptr]))
            {
                ma.ready[i] = true;
                ma.d1034B[i] = mc[ptr] > e34[ptr] && e10[ptr] > e34[ptr];
                ma.d1034S[i] = mc[ptr] < e34[ptr] && e10[ptr] < e34[ptr];
                ma.d34B[i] = mc[ptr] > e34[ptr];
                ma.d34S[i] = mc[ptr] < e34[ptr];
                ma.strong[i] = (!double.IsNaN(mAdx[ptr]) && mAdx[ptr] >= 20.0) ||
                               (!double.IsNaN(mAtr[ptr]) && mAtr[ptr] > 0.0 && Math.Abs(e10[ptr] - e34[ptr]) / mAtr[ptr] >= 0.8);
            }
        }
        return ma;
    }

    static PreData BuildPre(Bar[] execBars, Bar[] macroBars, bool macroByWeek)
    {
        int n = execBars.Length;
        var c = new double[n];
        for (int i = 0; i < n; i++) c[i] = execBars[i].c;
        return new PreData
        {
            n = n, bars = execBars, closes = c,
            ema50 = Ema(c, 50), ema200 = Ema(c, 200),
            atr14 = Atr(execBars, 14), atr42 = Atr(execBars, 42),
            adx4h = Adx(execBars, 14), rsi7 = Rsi(c, 7),
            bb20Mid = Sma(c, 20), bb20Sd = Stdev(c, 20),
            bb24Mid = Sma(c, 24), bb24Sd = Stdev(c, 24),
            bb42Mid = Sma(c, 42), bb42Sd = Stdev(c, 42),
            macro = AlignExternalMacro(execBars, macroBars, macroByWeek),
            macroByWeek = macroByWeek
        };
    }

    // ---- Config Factories (1:1 aligned with Pine v5 & v6) ----
    static Cfg GetV5Cfg4H(string sym, bool isCrypto, int usBbLen, int warmup)
    {
        if (sym == "NVDAUSDT" || sym == "AAPLUSDT" || sym == "ARMUSDT" || sym == "METAUSDT" || sym == "QQQUSDT" || sym == "SQQQUSDT")
            return new Cfg { label = "V5严格趋势+2D", warmup = warmup, bbLen = usBbLen, bbMult = 1.8, rsiCut = 32.0, slMult = 2.5, minBarRatio = 0.35, maxBodyMult = 2.4, minBbwAtr = 0.0, tp1R = 1.15, tp2R = 2.5, trailAtr = 0.0, useEffAtr = true, skipWeekend = true, useEma200 = true, daily34Only = true, shieldE200 = false, splitEnabled = true, round1Cooldown = false, macroByWeek = false };
        if (sym == "DELLUSDT")
            return new Cfg { label = "V5稳健+2E移动止损", warmup = warmup, bbLen = usBbLen, bbMult = 1.8, rsiCut = 35.0, slMult = 2.5, minBarRatio = 0.35, maxBodyMult = 2.4, minBbwAtr = 0.0, tp1R = 1.15, tp2R = 3.0, trailAtr = 2.0, useEffAtr = true, skipWeekend = true, useEma200 = false, daily34Only = false, shieldE200 = false, splitEnabled = true, round1Cooldown = false, macroByWeek = false };
        if (sym == "SOLUSDT" || sym == "AVAXUSDT")
            return new Cfg { label = "V5敏捷+2E移动止损", warmup = warmup, bbLen = 20, bbMult = 1.8, rsiCut = 30.0, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.2, minBbwAtr = 0.0, tp1R = 1.15, tp2R = 3.0, trailAtr = 2.0, useEffAtr = false, skipWeekend = false, useEma200 = false, daily34Only = false, shieldE200 = false, splitEnabled = true, round1Cooldown = true, macroByWeek = false };
        if (sym == "ETHUSDT")
            return new Cfg { label = "V5严格趋势+单一", warmup = warmup, bbLen = 42, bbMult = 1.8, rsiCut = 32.0, slMult = 2.5, minBarRatio = 0.35, maxBodyMult = 2.4, minBbwAtr = 0.0, tp1R = 1.15, tp2R = 2.5, trailAtr = 0.0, useEffAtr = true, skipWeekend = true, useEma200 = true, daily34Only = true, shieldE200 = false, splitEnabled = false, round1Cooldown = false, macroByWeek = false };
        if (isCrypto)
            return new Cfg { label = "V5敏捷+单一", warmup = warmup, bbLen = 20, bbMult = 1.8, rsiCut = 30.0, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.2, minBbwAtr = 0.0, tp1R = 1.15, tp2R = 3.0, trailAtr = 0.0, useEffAtr = false, skipWeekend = false, useEma200 = false, daily34Only = false, shieldE200 = false, splitEnabled = false, round1Cooldown = true, macroByWeek = false };
        return new Cfg { label = "V5稳健+2D", warmup = warmup, bbLen = usBbLen, bbMult = 1.8, rsiCut = 35.0, slMult = 2.5, minBarRatio = 0.35, maxBodyMult = 2.4, minBbwAtr = 0.0, tp1R = 1.15, tp2R = 2.5, trailAtr = 0.0, useEffAtr = true, skipWeekend = true, useEma200 = false, daily34Only = false, shieldE200 = false, splitEnabled = true, round1Cooldown = false, macroByWeek = false };
    }

    static Cfg GetV6Cfg4H(bool isCrypto, int usBbLen, int warmup)
    {
        if (isCrypto)
            return new Cfg { label = "V6默认(加密敏捷+双盾)", warmup = warmup, bbLen = 20, bbMult = 1.8, rsiCut = 30.0, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.2, minBbwAtr = 1.6, tp1R = 1.15, tp2R = 3.0, trailAtr = 0.0, useEffAtr = false, skipWeekend = false, useEma200 = false, daily34Only = false, shieldE200 = true, splitEnabled = false, round1Cooldown = true, macroByWeek = false };
        return new Cfg { label = "V6默认(美股稳健+A1盾)", warmup = warmup, bbLen = usBbLen, bbMult = 1.8, rsiCut = 35.0, slMult = 2.5, minBarRatio = 0.35, maxBodyMult = 2.4, minBbwAtr = 1.6, tp1R = 1.15, tp2R = 2.5, trailAtr = 0.0, useEffAtr = true, skipWeekend = true, useEma200 = false, daily34Only = false, shieldE200 = false, splitEnabled = true, round1Cooldown = false, macroByWeek = false };
    }

    static Cfg GetV5Cfg1D(string sym)
    {
        if (sym == "NVDAUSDT" || sym == "AAPLUSDT" || sym == "ARMUSDT" || sym == "METAUSDT" || sym == "QQQUSDT" || sym == "SQQQUSDT")
            return new Cfg { label = "V5严格趋势+2D(1D)", warmup = 200, bbLen = 20, bbMult = 1.8, rsiCut = 32.0, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.4, minBbwAtr = 0.0, tp1R = 1.15, tp2R = 2.5, trailAtr = 0.0, useEffAtr = false, skipWeekend = false, useEma200 = true, daily34Only = true, shieldE200 = false, splitEnabled = true, round1Cooldown = false, macroByWeek = true };
        if (sym == "DELLUSDT")
            return new Cfg { label = "V5稳健+2E(1D)", warmup = 200, bbLen = 20, bbMult = 1.8, rsiCut = 35.0, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.4, minBbwAtr = 0.0, tp1R = 1.15, tp2R = 3.0, trailAtr = 2.0, useEffAtr = false, skipWeekend = false, useEma200 = false, daily34Only = false, shieldE200 = false, splitEnabled = true, round1Cooldown = false, macroByWeek = true };
        return new Cfg { label = "V5稳健+2D(1D)", warmup = 200, bbLen = 20, bbMult = 1.8, rsiCut = 35.0, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.4, minBbwAtr = 0.0, tp1R = 1.15, tp2R = 2.5, trailAtr = 0.0, useEffAtr = false, skipWeekend = false, useEma200 = false, daily34Only = false, shieldE200 = false, splitEnabled = true, round1Cooldown = false, macroByWeek = true };
    }

    static Cfg GetV6Cfg1D()
    {
        return new Cfg { label = "V6默认(1D+A1盾)", warmup = 200, bbLen = 20, bbMult = 1.8, rsiCut = 35.0, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.4, minBbwAtr = 1.6, tp1R = 1.15, tp2R = 2.5, trailAtr = 0.0, useEffAtr = false, skipWeekend = false, useEma200 = false, daily34Only = false, shieldE200 = false, splitEnabled = true, round1Cooldown = false, macroByWeek = true };
    }

    static double NormSf(double z)
    {
        if (z < 0) return 1.0 - NormSf(-z);
        double t = 1.0 / (1.0 + 0.2316419 * z);
        double d = 0.3989422804014327 * Math.Exp(-0.5 * z * z);
        return d * t * (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
    }

    static double Comb(int n, int k)
    {
        if (k < 0 || k > n) return 0.0;
        double r = 1.0; for (int i = 1; i <= k; i++) r = r * (n - i + 1) / i;
        return r;
    }

    static double BinomGe(int n, int k, double p)
    {
        if (n > 170)
        {
            double mu = n * p, sd = Math.Sqrt(n * p * (1.0 - p));
            return sd > 0 ? NormSf((k - 0.5 - mu) / sd) : 1.0;
        }
        double s = 0.0; for (int i = k; i <= n; i++) s += Comb(n, i) * Math.Pow(p, i) * Math.Pow(1.0 - p, n - i);
        return s;
    }

    // ---- Single Symbol Simulation ----
    static SymRes SimOne(string sym, string grp, string cn, string v5Model, PreData pre, Cfg cfg, long minOpenMs)
    {
        int n = pre.n;
        var bars = pre.bars;
        var bbM = cfg.bbLen == 20 ? pre.bb20Mid : (cfg.bbLen == 24 ? pre.bb24Mid : pre.bb42Mid);
        var bbS = cfg.bbLen == 20 ? pre.bb20Sd  : (cfg.bbLen == 24 ? pre.bb24Sd  : pre.bb42Sd);
        var a14 = pre.atr14; var a42 = pre.atr42; var r7 = pre.rsi7;
        var e50 = pre.ema50; var e200 = pre.ema200; var adx4 = pre.adx4h;
        var ma = pre.macro;

        int startB = Math.Min(cfg.warmup, Math.Max(0, n - 2));
        if (minOpenMs > 0)
        {
            while (startB < n - 2 && bars[startB].openMs < minOpenMs) startB++;
        }

        double eq = 10000.0, peak = 10000.0, maxDd = 0.0, gw = 0.0, gl = 0.0, sumR = 0.0;
        int consecLoss = 0, maxCL = 0;
        var res = new SymRes { sym = sym, grp = grp, cn = cn, v5Model = v5Model, bars = n };

        bool hasPos = false, splitAct = false, tp1Hit = false;
        int pdir = 0, eb = -1, sb = -1, lastSig = -999;
        double ent = 0, qty = 0, remQ = 0, curSl = 0, initSl = 0, tp1 = 0, tp2 = 0, bePx = 0, peakFav = 0, rDol = 0, rpnl = 0;
        double sigBbwAtr = 0; bool sigCounterE200 = false;
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);

        for (int i = startB; i < n - 1; i++)
        {
            var x = bars[i];
            if (hasPos && i > eb)
            {
                bool cl = false; double exPx = double.NaN; string rsn = "";
                if (!splitAct)
                {
                    if (pdir == 1)
                    {
                        if (x.o <= curSl) { exPx = x.o; rsn = "跳空止损"; }
                        else if (x.l <= curSl) { exPx = curSl; rsn = "触发止损"; }
                        else if (x.o >= tp1) { exPx = x.o; rsn = "跳空止盈"; }
                        else if (x.h >= tp1) { exPx = tp1; rsn = "触发止盈"; }
                    }
                    else
                    {
                        if (x.o >= curSl) { exPx = x.o; rsn = "跳空止损"; }
                        else if (x.h >= curSl) { exPx = curSl; rsn = "触发止损"; }
                        else if (x.o <= tp1) { exPx = x.o; rsn = "跳空止盈"; }
                        else if (x.l <= tp1) { exPx = tp1; rsn = "触发止盈"; }
                    }
                    if (!double.IsNaN(exPx))
                    {
                        rpnl += (pdir == 1 ? remQ * (exPx - ent) : remQ * (ent - exPx)) - remQ * exPx * FEE;
                        cl = true;
                    }
                }
                else
                {
                    if (!tp1Hit)
                    {
                        bool hs = pdir == 1 ? (x.o <= curSl || x.l <= curSl) : (x.o >= curSl || x.h >= curSl);
                        if (hs)
                        {
                            exPx = pdir == 1 ? (x.o <= curSl ? x.o : curSl) : (x.o >= curSl ? x.o : curSl);
                            rsn = "全仓止损";
                            rpnl += (pdir == 1 ? remQ * (exPx - ent) : remQ * (ent - exPx)) - remQ * exPx * FEE;
                            cl = true;
                        }
                        else if (pdir == 1 ? (x.o >= tp1 || x.h >= tp1) : (x.o <= tp1 || x.l <= tp1))
                        {
                            double t1px = pdir == 1 ? (x.o >= tp1 ? x.o : tp1) : (x.o <= tp1 ? x.o : tp1);
                            double hq = qty * 0.5;
                            rpnl += (pdir == 1 ? hq * (t1px - ent) : hq * (ent - t1px)) - hq * t1px * FEE;
                            remQ -= hq; tp1Hit = true; curSl = bePx;
                            peakFav = pdir == 1 ? x.h : x.l;
                            if (pdir == 1 ? (x.o >= tp2) : (x.o <= tp2))
                            {
                                exPx = x.o; rsn = "跳空双止盈";
                                rpnl += (pdir == 1 ? remQ * (exPx - ent) : remQ * (ent - exPx)) - remQ * exPx * FEE;
                                cl = true;
                            }
                        }
                    }
                    else
                    {
                        bool hs2 = pdir == 1 ? (x.o <= curSl || x.l <= curSl) : (x.o >= curSl || x.h >= curSl);
                        if (hs2)
                        {
                            exPx = pdir == 1 ? (x.o <= curSl ? x.o : curSl) : (x.o >= curSl ? x.o : curSl);
                            bool isTrailGain = (pdir == 1 && curSl > bePx + 1e-9) || (pdir == -1 && curSl < bePx - 1e-9);
                            rsn = isTrailGain ? "半仓+移动止盈" : "半仓+尾仓保本";
                            rpnl += (pdir == 1 ? remQ * (exPx - ent) : remQ * (ent - exPx)) - remQ * exPx * FEE;
                            cl = true;
                        }
                        else if (pdir == 1 ? (x.o >= tp2 || x.h >= tp2) : (x.o <= tp2 || x.l <= tp2))
                        {
                            exPx = pdir == 1 ? (x.o >= tp2 ? x.o : tp2) : (x.o <= tp2 ? x.o : tp2);
                            rsn = "半仓+TP2";
                            rpnl += (pdir == 1 ? remQ * (exPx - ent) : remQ * (ent - exPx)) - remQ * exPx * FEE;
                            cl = true;
                        }
                    }

                    if (!cl && tp1Hit && cfg.trailAtr > 0.0 && !double.IsNaN(a14[i]))
                    {
                        if (pdir == 1)
                        {
                            if (x.h > peakFav) peakFav = x.h;
                            double cand = peakFav - cfg.trailAtr * a14[i];
                            if (cand > curSl) curSl = cand;
                        }
                        else
                        {
                            if (x.l < peakFav) peakFav = x.l;
                            double cand = peakFav + cfg.trailAtr * a14[i];
                            if (cand < curSl) curSl = cand;
                        }
                    }
                }

                if (cl)
                {
                    if (eb != sb + 1 || i <= eb) throw new Exception("Lookahead assertion failed: bar order");
                    int sigCurK = cfg.macroByWeek ? bars[sb].weekKey : bars[sb].utcKey;
                    if (ma.prevMacroKey[sb] >= sigCurK) throw new Exception("Lookahead assertion failed: macro key");

                    eq += rpnl;
                    if (eq > peak) peak = eq;
                    double dd = (peak - eq) / peak * 100.0;
                    if (dd > maxDd) maxDd = dd;
                    if (rpnl > 0) consecLoss = 0; else { consecLoss++; if (consecLoss > maxCL) maxCL = consecLoss; }
                    double rM = rDol > 0 ? (rpnl / rDol) : 0.0;
                    int yr = epoch.AddMilliseconds(bars[sb].openMs).AddHours(8).Year;
                    var tr = new Tr
                    {
                        sym = sym, grp = grp, cn = cn, year = yr, dir = pdir, sigBar = sb, entryBar = eb, exitBar = i,
                        sigMs = bars[sb].openMs,
                        sigBjt = epoch.AddMilliseconds(bars[sb].openMs).AddHours(8).ToString("yyyy-MM-dd HH:mm"),
                        exitBjt = epoch.AddMilliseconds(x.openMs).AddHours(8).ToString("yyyy-MM-dd HH:mm"),
                        entry = ent, sl = initSl, exit = exPx, pnl = rpnl, rMult = rM, win = rpnl > 0.0, reason = rsn,
                        bbwAtr = sigBbwAtr, counterE200 = sigCounterE200, isSplit = splitAct
                    };
                    res.trades.Add(tr);
                    res.n++; if (tr.win) res.wins++;
                    if (rpnl > 0) gw += rpnl; else gl -= rpnl;
                    sumR += rM;
                    if (pdir == 1) { res.ln++; if (tr.win) res.lw++; } else { res.sn++; if (tr.win) res.sw++; }
                    string yk = yr.ToString(CultureInfo.InvariantCulture);
                    if (!res.yearR.ContainsKey(yk)) { res.yearR[yk] = 0.0; res.yearN[yk] = 0; }
                    res.yearR[yk] += rM; res.yearN[yk]++;
                    hasPos = false;
                }
            }

            bool cdOk = cfg.round1Cooldown ? (i - lastSig >= 4) : (!hasPos && i - lastSig >= 4);
            if (!cdOk) continue;
            if (double.IsNaN(e200[i]) || double.IsNaN(a14[i]) || double.IsNaN(r7[i]) || double.IsNaN(bbM[i]) || double.IsNaN(bbS[i])) continue;
            if (cfg.useEffAtr && double.IsNaN(a42[i])) continue;
            if (cfg.skipWeekend && (x.utcDay == 0 || x.utcDay == 6)) continue;

            double eff = cfg.useEffAtr ? Math.Max(a14[i], a42[i]) : a14[i];
            if (!(eff > 0.0)) continue;
            if (cfg.minBarRatio > 0.0 && (x.h - x.l) < cfg.minBarRatio * eff) continue;
            if (Math.Abs(x.c - x.o) > cfg.maxBodyMult * eff) continue;

            bool dBull = cfg.daily34Only ? ma.d34B[i] : ma.d1034B[i];
            bool dBear = cfg.daily34Only ? ma.d34S[i] : ma.d1034S[i];
            bool tL = (!ma.ready[i] || dBull) && (!cfg.useEma200 || x.c > e200[i]);
            bool tS = (!ma.ready[i] || dBear) && (!cfg.useEma200 || x.c < e200[i]);

            double lo = bbM[i] - cfg.bbMult * bbS[i], hi = bbM[i] + cfg.bbMult * bbS[i];
            double lo1 = bbM[i - 1] - cfg.bbMult * bbS[i - 1], hi1 = bbM[i - 1] + cfg.bbMult * bbS[i - 1];
            bool eL = (x.l <= lo || bars[i - 1].l <= lo1) && Math.Min(r7[i], r7[i - 1]) <= cfg.rsiCut;
            bool eS = (x.h >= hi || bars[i - 1].h >= hi1) && Math.Max(r7[i], r7[i - 1]) >= (100.0 - cfg.rsiCut);

            int sd0 = 0;
            if (tL && eL && x.c > lo && x.c > x.o && r7[i] > r7[i - 1]) sd0 = 1;
            else if (tS && eS && x.c < hi && x.c < x.o && r7[i] < r7[i - 1]) sd0 = -1;

            if (sd0 != 0)
            {
                if (cfg.round1Cooldown && hasPos) { lastSig = i; continue; }
                double bbwAtrVal = cfg.bbMult * bbS[i] / eff;
                bool ctrE200 = (sd0 == 1 && x.c < e200[i]) || (sd0 == -1 && x.c > e200[i]);
                if (cfg.minBbwAtr > 0.0 && bbwAtrVal < cfg.minBbwAtr) continue;
                if (cfg.shieldE200 && ctrE200) continue;

                lastSig = i;
                double sigSl = sd0 == 1 ? (x.c - cfg.slMult * eff) : (x.c + cfg.slMult * eff);
                double entPx = bars[i + 1].o;
                double dist = sd0 == 1 ? (entPx - sigSl) : (sigSl - entPx);
                if (dist <= 0.0 || dist > 4.0 * eff) continue;

                double rd = eq * 0.01;
                double q = Math.Min(rd / dist, (eq * 0.999) / (entPx * (1.0 + FEE)));
                if (q <= 0.0) continue;

                bool hOk = !double.IsNaN(adx4[i]) && adx4[i] >= 20.0;
                bool hE = !double.IsNaN(e50[i]) && ((sd0 == 1 && x.c > e200[i] && e50[i] > e200[i]) || (sd0 == -1 && x.c < e200[i] && e50[i] < e200[i]));
                hasPos = true; pdir = sd0; sb = i; eb = i + 1; ent = entPx; qty = q; remQ = q;
                curSl = sigSl; initSl = sigSl;
                tp1 = pdir == 1 ? (ent + cfg.tp1R * dist) : (ent - cfg.tp1R * dist);
                tp2 = pdir == 1 ? (ent + cfg.tp2R * dist) : (ent - cfg.tp2R * dist);
                bePx = pdir == 1 ? (ent * 1.0012) : (ent * 0.9988);
                splitAct = cfg.splitEnabled && ma.strong[i] && hOk && hE;
                tp1Hit = false; peakFav = ent; rDol = rd; rpnl = -(q * ent * FEE);
                sigBbwAtr = bbwAtrVal; sigCounterE200 = ctrE200;
            }
        }

        if (hasPos)
        {
            double ex = bars[n - 1].c;
            rpnl += (pdir == 1 ? remQ * (ex - ent) : remQ * (ent - ex)) - remQ * ex * FEE;
            eq += rpnl; if (eq > peak) peak = eq;
            double dd = (peak - eq) / peak * 100.0; if (dd > maxDd) maxDd = dd;
            if (rpnl > 0) consecLoss = 0; else { consecLoss++; if (consecLoss > maxCL) maxCL = consecLoss; }
            double rM = rDol > 0 ? (rpnl / rDol) : 0.0;
            int yr = epoch.AddMilliseconds(bars[sb].openMs).AddHours(8).Year;
            var tr = new Tr
            {
                sym = sym, grp = grp, cn = cn, year = yr, dir = pdir, sigBar = sb, entryBar = eb, exitBar = n - 1,
                sigMs = bars[sb].openMs,
                sigBjt = epoch.AddMilliseconds(bars[sb].openMs).AddHours(8).ToString("yyyy-MM-dd HH:mm"),
                exitBjt = epoch.AddMilliseconds(bars[n - 1].openMs).AddHours(8).ToString("yyyy-MM-dd HH:mm"),
                entry = ent, sl = initSl, exit = ex, pnl = rpnl, rMult = rM, win = rpnl > 0.0, reason = "期末平仓",
                bbwAtr = sigBbwAtr, counterE200 = sigCounterE200, isSplit = splitAct
            };
            res.trades.Add(tr);
            res.n++; if (tr.win) res.wins++;
            if (rpnl > 0) gw += rpnl; else gl -= rpnl;
            sumR += rM;
            if (pdir == 1) { res.ln++; if (tr.win) res.lw++; } else { res.sn++; if (tr.win) res.sw++; }
            string yk = yr.ToString(CultureInfo.InvariantCulture);
            if (!res.yearR.ContainsKey(yk)) { res.yearR[yk] = 0.0; res.yearN[yk] = 0; }
            res.yearR[yk] += rM; res.yearN[yk]++;
        }

        var rs = new List<double>();
        foreach (var t in res.trades) rs.Add(t.rMult);
        rs.Sort();
        double ex2 = sumR; if (rs.Count > 2) ex2 -= (rs[rs.Count - 1] + rs[rs.Count - 2]);

        res.days = Math.Round((bars[n - 1].openMs - bars[startB].openMs) / 86400000.0, 1);
        res.wr = res.n > 0 ? Math.Round(res.wins * 100.0 / res.n, 1) : 0.0;
        res.pf = Math.Round(Math.Min(99.0, gl > 0 ? gw / gl : (gw > 0 ? 99.0 : 0.0)), 2);
        res.expR = res.n > 0 ? Math.Round(sumR / res.n, 3) : 0.0;
        res.retPct = Math.Round((eq / 10000.0 - 1.0) * 100.0, 2);
        res.maxDdPct = Math.Round(maxDd, 2);
        res.sumR = Math.Round(sumR, 2);
        res.exTop2R = Math.Round(ex2, 2);
        res.maxConsecLoss = maxCL;
        res.pBinom = res.n > 0 ? Math.Round(BinomGe(res.n, res.wins, 0.475), 4) : 1.0;
        return res;
    }

    static Dictionary<string, object> SummarizeGroup(string label, List<SymRes> list, int clusterDays)
    {
        var allT = new List<Tr>();
        double sumRet = 0, worstDd = 0; int winSyms = 0, worstCL = 0;
        var yrTrades = new SortedDictionary<int, List<Tr>>();
        int n = 0, w = 0, ln = 0, lw = 0, sn = 0, sw = 0;
        double gw = 0, gl = 0, sumR = 0, sLr = 0, sSr = 0;
        var clusters = new Dictionary<long, List<double>>();

        foreach (var s in list)
        {
            if (s.retPct > 0) winSyms++;
            sumRet += s.retPct;
            if (s.maxDdPct > worstDd) worstDd = s.maxDdPct;
            if (s.maxConsecLoss > worstCL) worstCL = s.maxConsecLoss;
            foreach (var t in s.trades)
            {
                allT.Add(t); n++; if (t.win) w++;
                if (t.rMult > 0) gw += t.rMult; else gl -= t.rMult;
                sumR += t.rMult;
                if (t.dir == 1) { ln++; if (t.win) lw++; sLr += t.rMult; }
                else { sn++; if (t.win) sw++; sSr += t.rMult; }
                if (!yrTrades.ContainsKey(t.year)) yrTrades[t.year] = new List<Tr>();
                yrTrades[t.year].Add(t);
            }
        }

        foreach (var t in allT)
        {
            long dayIdx = t.sigMs / 86400000L;
            long cid = dayIdx / clusterDays;
            if (!clusters.ContainsKey(cid)) clusters[cid] = new List<double>();
            clusters[cid].Add(t.rMult);
        }

        double mean = n > 0 ? sumR / n : 0.0, v = 0.0;
        foreach (var t in allT) v += (t.rMult - mean) * (t.rMult - mean);
        double sd = n > 1 ? Math.Sqrt(v / (n - 1)) : 1.0;
        double tRaw = n > 1 && sd > 0 ? (mean / (sd / Math.Sqrt(n))) : 0.0;

        var cMeans = new List<double>();
        foreach (var kv in clusters) { double ss = 0; foreach (double x in kv.Value) ss += x; cMeans.Add(ss / kv.Value.Count); }
        int nc = cMeans.Count; double cm = 0; foreach (double x in cMeans) cm += x; cm = nc > 0 ? cm / nc : 0;
        double cv = 0; foreach (double x in cMeans) cv += (x - cm) * (x - cm);
        double csd = nc > 1 ? Math.Sqrt(cv / (nc - 1)) : 1.0;
        double tClust = nc > 1 && csd > 0 ? (cm / (csd / Math.Sqrt(nc))) : 0.0;

        var rs = new List<double>();
        foreach (var t in allT) rs.Add(t.rMult);
        rs.Sort();
        double ex2 = sumR; if (rs.Count > 2) ex2 -= (rs[rs.Count - 1] + rs[rs.Count - 2]);

        double wr = n > 0 ? w * 100.0 / n : 0.0;
        double pf = gl > 0 ? gw / gl : (gw > 0 ? 99.0 : 0.0);

        var yrOut = new List<Dictionary<string, object>>();
        foreach (var kv in yrTrades)
        {
            int yn = kv.Value.Count, yw = 0, yln = 0, ylw = 0, ysn = 0, ysw = 0;
            double ygw = 0, ygl = 0, ysr = 0, ylr = 0, ysr2 = 0;
            foreach (var t in kv.Value)
            {
                if (t.win) yw++;
                if (t.rMult > 0) ygw += t.rMult; else ygl -= t.rMult;
                ysr += t.rMult;
                if (t.dir == 1) { yln++; if (t.win) ylw++; ylr += t.rMult; }
                else { ysn++; if (t.win) ysw++; ysr2 += t.rMult; }
            }
            var yd = new Dictionary<string, object>();
            yd["year"] = kv.Key; yd["n"] = yn; yd["wr"] = Math.Round(yn > 0 ? yw * 100.0 / yn : 0.0, 1);
            yd["pf"] = Math.Round(Math.Min(99.0, ygl > 0 ? ygw / ygl : (ygw > 0 ? 99.0 : 0.0)), 2);
            yd["expR"] = Math.Round(yn > 0 ? ysr / yn : 0.0, 3);
            yd["sumR"] = Math.Round(ysr, 2);
            yd["longN"] = yln; yd["longWr"] = Math.Round(yln > 0 ? ylw * 100.0 / yln : 0.0, 1); yd["longR"] = Math.Round(ylr, 2);
            yd["shortN"] = ysn; yd["shortWr"] = Math.Round(ysn > 0 ? ysw * 100.0 / ysn : 0.0, 1); yd["shortR"] = Math.Round(ysr2, 2);
            yrOut.Add(yd);
        }

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "{0,-28} | n={1,4}(簇={2,3}) WR={3,4:F1}% PF={4,4:F2} E={5,6:+0.000;-0.000}R SumR={6,7:+0.0;-0.0}R AvgRet={7,6:+0.00;-0.00}% Win={8}/{9} | 簇t={10,5:F2}(p={11:F4})",
            label, n, nc, wr, Math.Min(99.0, pf), mean, sumR, sumRet / Math.Max(1, list.Count), winSyms, list.Count, tClust, NormSf(tClust)));

        var d = new Dictionary<string, object>();
        d["label"] = label; d["symCount"] = list.Count; d["winSyms"] = winSyms;
        d["n"] = n; d["clusters"] = nc; d["wr"] = Math.Round(wr, 1); d["pf"] = Math.Round(Math.Min(99.0, pf), 2);
        d["expR"] = Math.Round(mean, 3); d["sumR"] = Math.Round(sumR, 2); d["exTop2R"] = Math.Round(ex2, 2);
        d["avgRetPct"] = Math.Round(sumRet / Math.Max(1, list.Count), 2);
        d["worstDdPct"] = Math.Round(worstDd, 2); d["worstConsecLoss"] = worstCL;
        d["longN"] = ln; d["longWr"] = Math.Round(ln > 0 ? lw * 100.0 / ln : 0.0, 1); d["longExpR"] = Math.Round(ln > 0 ? sLr / ln : 0.0, 3); d["longSumR"] = Math.Round(sLr, 2);
        d["shortN"] = sn; d["shortWr"] = Math.Round(sn > 0 ? sw * 100.0 / sn : 0.0, 1); d["shortExpR"] = Math.Round(sn > 0 ? sSr / sn : 0.0, 3); d["shortSumR"] = Math.Round(sSr, 2);
        d["rawT"] = Math.Round(tRaw, 2); d["rawP"] = Math.Round(NormSf(tRaw), 5);
        d["clustT"] = Math.Round(tClust, 2); d["clustP"] = Math.Round(NormSf(tClust), 5);
        d["byYear"] = yrOut;
        return d;
    }

    static List<Dictionary<string, object>> BuildPerSymCompare(List<SymRes> v5List, List<SymRes> v6List)
    {
        var outList = new List<Dictionary<string, object>>();
        for (int i = 0; i < v5List.Count; i++)
        {
            var a = v5List[i]; var b = v6List[i];
            var d = new Dictionary<string, object>();
            d["sym"] = a.sym; d["grp"] = a.grp; d["cn"] = a.cn; d["v5Model"] = a.v5Model; d["bars"] = a.bars; d["days"] = a.days;
            d["v5_n"] = a.n; d["v5_wr"] = a.wr; d["v5_pf"] = a.pf; d["v5_expR"] = a.expR; d["v5_sumR"] = a.sumR; d["v5_retPct"] = a.retPct; d["v5_dd"] = a.maxDdPct; d["v5_exTop2R"] = a.exTop2R; d["v5_yearR"] = a.yearR;
            d["v6_n"] = b.n; d["v6_wr"] = b.wr; d["v6_pf"] = b.pf; d["v6_expR"] = b.expR; d["v6_sumR"] = b.sumR; d["v6_retPct"] = b.retPct; d["v6_dd"] = b.maxDdPct; d["v6_exTop2R"] = b.exTop2R; d["v6_yearR"] = b.yearR;
            d["diffRet"] = Math.Round(b.retPct - a.retPct, 2);
            d["diffSumR"] = Math.Round(b.sumR - a.sumR, 2);
            d["diffPf"] = Math.Round(b.pf - a.pf, 2);
            d["diffDd"] = Math.Round(b.maxDdPct - a.maxDdPct, 2);
            outList.Add(d);
        }
        return outList;
    }

    // ---- Divergence & Shield Audit ----
    static Dictionary<string, object> SummarizeTradeBucket(string name, List<Tr> list)
    {
        int n = list.Count, w = 0; double gw = 0, gl = 0, sumR = 0;
        foreach (var t in list) { if (t.win) w++; if (t.rMult > 0) gw += t.rMult; else gl -= t.rMult; sumR += t.rMult; }
        var d = new Dictionary<string, object>();
        d["name"] = name; d["n"] = n;
        d["wr"] = Math.Round(n > 0 ? w * 100.0 / n : 0.0, 1);
        d["pf"] = Math.Round(Math.Min(99.0, gl > 0 ? gw / gl : (gw > 0 ? 99.0 : 0.0)), 2);
        d["expR"] = Math.Round(n > 0 ? sumR / n : 0.0, 3);
        d["sumR"] = Math.Round(sumR, 2);
        return d;
    }

    static Dictionary<string, object> AuditDivergence(string title, List<SymRes> v5List, List<SymRes> v6List, Dictionary<string, PreData> preMap, bool isCryptoPool, int usBbLen)
    {
        var consV5 = new List<Tr>(); var consV6 = new List<Tr>();
        var cons2eV5 = new List<Tr>(); var cons2eV6 = new List<Tr>();
        var v5OnlyA1 = new List<Tr>();
        var v5OnlyE200 = new List<Tr>();
        var v5OnlyBoth = new List<Tr>();
        var v5OnlyArch = new List<Tr>();
        var v5OnlyState = new List<Tr>();
        var v6OnlyArch = new List<Tr>();
        var v6OnlyState = new List<Tr>();

        for (int idx = 0; idx < v5List.Count; idx++)
        {
            var s5 = v5List[idx]; var s6 = v6List[idx];
            string sym = s5.sym;
            bool isCr = (s5.grp == "crypto");
            bool isArchDiffSym = (sym == "ETHUSDT" || sym == "NVDAUSDT" || sym == "AAPLUSDT" || sym == "ARMUSDT" || sym == "METAUSDT" || sym == "QQQUSDT" || sym == "SQQQUSDT");
            bool is2eSym = (sym == "SOLUSDT" || sym == "AVAXUSDT" || sym == "DELLUSDT");

            var map6 = new Dictionary<string, Tr>();
            foreach (var t in s6.trades) map6[t.sigBar + "_" + t.dir] = t;
            var map5 = new Dictionary<string, Tr>();
            foreach (var t in s5.trades) map5[t.sigBar + "_" + t.dir] = t;

            var pre = preMap[sym];
            int v6BbLen = isCr ? 20 : usBbLen;
            var v6BbS = v6BbLen == 20 ? pre.bb20Sd : (v6BbLen == 24 ? pre.bb24Sd : pre.bb42Sd);

            foreach (var t5 in s5.trades)
            {
                string key = t5.sigBar + "_" + t5.dir;
                if (map6.ContainsKey(key))
                {
                    var t6 = map6[key];
                    consV5.Add(t5); consV6.Add(t6);
                    if (is2eSym) { cons2eV5.Add(t5); cons2eV6.Add(t6); }
                }
                else
                {
                    if (isArchDiffSym)
                    {
                        v5OnlyArch.Add(t5);
                    }
                    else
                    {
                        int b = t5.sigBar;
                        double eff = isCr ? pre.atr14[b] : Math.Max(pre.atr14[b], pre.atr42[b]);
                        double bbwAtr = (eff > 0 && !double.IsNaN(v6BbS[b])) ? (1.8 * v6BbS[b] / eff) : 99.0;
                        bool blkA1 = bbwAtr < 1.6;
                        bool blkE200 = isCr && ((t5.dir == 1 && pre.bars[b].c < pre.ema200[b]) || (t5.dir == -1 && pre.bars[b].c > pre.ema200[b]));
                        if (blkA1 && blkE200) v5OnlyBoth.Add(t5);
                        else if (blkA1) v5OnlyA1.Add(t5);
                        else if (blkE200) v5OnlyE200.Add(t5);
                        else v5OnlyState.Add(t5);
                    }
                }
            }

            foreach (var t6 in s6.trades)
            {
                string key = t6.sigBar + "_" + t6.dir;
                if (!map5.ContainsKey(key))
                {
                    if (isArchDiffSym) v6OnlyArch.Add(t6);
                    else v6OnlyState.Add(t6);
                }
            }
        }

        var d = new Dictionary<string, object>();
        d["title"] = title;
        d["consensusV5"] = SummarizeTradeBucket("共识单(V5执行)", consV5);
        d["consensusV6"] = SummarizeTradeBucket("共识单(V6执行)", consV6);
        d["consensus2eV5"] = SummarizeTradeBucket("2E标的共识单(V5含移动止损)", cons2eV5);
        d["consensus2eV6"] = SummarizeTradeBucket("2E标的共识单(V6默认止盈)", cons2eV6);
        d["v5OnlyA1"] = SummarizeTradeBucket("V5独有·被A1挤压盾拦截", v5OnlyA1);
        d["v5OnlyE200"] = SummarizeTradeBucket("V5独有·被4H_EMA200盾拦截", v5OnlyE200);
        d["v5OnlyBoth"] = SummarizeTradeBucket("V5独有·被双盾同时拦截", v5OnlyBoth);
        d["v5OnlyArch"] = SummarizeTradeBucket("V5独有·策略架构差异(严格趋势版)", v5OnlyArch);
        d["v5OnlyState"] = SummarizeTradeBucket("V5独有·前序持仓与冷却偏移", v5OnlyState);
        d["v6OnlyArch"] = SummarizeTradeBucket("V6独有·架构切换释放机会", v6OnlyArch);
        d["v6OnlyState"] = SummarizeTradeBucket("V6独有·前序持仓与冷却偏移", v6OnlyState);
        return d;
    }

    // ---- Shared-Account Concurrent Portfolio Simulation ----
    class PSt
    {
        public string sym;
        public PreData pre;
        public Cfg cfg;
        public double[] bbM, bbS;
        public Dictionary<long, int> tsMap;
        public bool hasPos, splitAct, tp1Hit;
        public int pdir, eb, sb, lastSig;
        public double ent, qty, remQ, curSl, tp1, tp2, bePx, peakFav, rDol, rpnl, lastPx;
    }

    static Dictionary<string, object> RunPortfolio(string portName, List<string> syms, Dictionary<string, PreData> preMap, Dictionary<string, Cfg> cfgMap, long startMs, bool isDaily)
    {
        double initEq = 10000.0, cashEq = 10000.0, peak = 10000.0, maxDd = 0.0;
        double gw = 0.0, gl = 0.0, sumR = 0.0;
        int totN = 0, totW = 0, skip = 0, maxC = 0;
        var tsSet = new SortedSet<long>();
        var sts = new List<PSt>();

        foreach (var s in syms)
        {
            var pre = preMap[s]; var cfg = cfgMap[s];
            int n = pre.n;
            var m = new Dictionary<long, int>(n);
            int firstValid = Math.Min(cfg.warmup, Math.Max(0, n - 2));
            for (int i = 0; i < n; i++)
            {
                m[pre.bars[i].openMs] = i;
                if (i >= firstValid && i < n - 1 && (startMs <= 0 || pre.bars[i].openMs >= startMs))
                    tsSet.Add(pre.bars[i].openMs);
            }
            sts.Add(new PSt
            {
                sym = s, pre = pre, cfg = cfg, tsMap = m,
                bbM = cfg.bbLen == 20 ? pre.bb20Mid : (cfg.bbLen == 24 ? pre.bb24Mid : pre.bb42Mid),
                bbS = cfg.bbLen == 20 ? pre.bb20Sd  : (cfg.bbLen == 24 ? pre.bb24Sd  : pre.bb42Sd),
                eb = -1, sb = -1, lastSig = -999, lastPx = pre.bars[firstValid].c
            });
        }

        var tl = new List<long>(tsSet);
        var dEq = new SortedDictionary<int, double>();
        var yrEq = new SortedDictionary<int, double[]>();
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);

        for (int t = 0; t < tl.Count; t++)
        {
            long ts = tl[t];
            // 1) Update lastPx & check exits
            foreach (var st in sts)
            {
                int idx;
                if (!st.tsMap.TryGetValue(ts, out idx)) continue;
                var x = st.pre.bars[idx];
                st.lastPx = x.c;

                if (st.hasPos && idx > st.eb)
                {
                    bool cl = false; double exPx = double.NaN;
                    if (!st.splitAct)
                    {
                        if (st.pdir == 1)
                        {
                            if (x.o <= st.curSl) exPx = x.o;
                            else if (x.l <= st.curSl) exPx = st.curSl;
                            else if (x.o >= st.tp1) exPx = x.o;
                            else if (x.h >= st.tp1) exPx = st.tp1;
                        }
                        else
                        {
                            if (x.o >= st.curSl) exPx = x.o;
                            else if (x.h >= st.curSl) exPx = st.curSl;
                            else if (x.o <= st.tp1) exPx = x.o;
                            else if (x.l <= st.tp1) exPx = st.tp1;
                        }
                        if (!double.IsNaN(exPx))
                        {
                            double net = (st.pdir == 1 ? st.remQ * (exPx - st.ent) : st.remQ * (st.ent - exPx)) - st.remQ * exPx * FEE;
                            cashEq += net; st.rpnl += net; cl = true;
                        }
                    }
                    else
                    {
                        if (!st.tp1Hit)
                        {
                            bool hs = st.pdir == 1 ? (x.o <= st.curSl || x.l <= st.curSl) : (x.o >= st.curSl || x.h >= st.curSl);
                            if (hs)
                            {
                                exPx = st.pdir == 1 ? (x.o <= st.curSl ? x.o : st.curSl) : (x.o >= st.curSl ? x.o : st.curSl);
                                double net = (st.pdir == 1 ? st.remQ * (exPx - st.ent) : st.remQ * (st.ent - exPx)) - st.remQ * exPx * FEE;
                                cashEq += net; st.rpnl += net; cl = true;
                            }
                            else if (st.pdir == 1 ? (x.o >= st.tp1 || x.h >= st.tp1) : (x.o <= st.tp1 || x.l <= st.tp1))
                            {
                                double t1px = st.pdir == 1 ? (x.o >= st.tp1 ? x.o : st.tp1) : (x.o <= st.tp1 ? x.o : st.tp1);
                                double hq = st.qty * 0.5;
                                double net1 = (st.pdir == 1 ? hq * (t1px - st.ent) : hq * (st.ent - t1px)) - hq * t1px * FEE;
                                cashEq += net1; st.rpnl += net1; st.remQ -= hq; st.tp1Hit = true; st.curSl = st.bePx;
                                st.peakFav = st.pdir == 1 ? x.h : x.l;
                                if (st.pdir == 1 ? (x.o >= st.tp2) : (x.o <= st.tp2))
                                {
                                    double net2 = (st.pdir == 1 ? st.remQ * (x.o - st.ent) : st.remQ * (st.ent - x.o)) - st.remQ * x.o * FEE;
                                    cashEq += net2; st.rpnl += net2; cl = true;
                                }
                            }
                        }
                        else
                        {
                            bool hs2 = st.pdir == 1 ? (x.o <= st.curSl || x.l <= st.curSl) : (x.o >= st.curSl || x.h >= st.curSl);
                            if (hs2)
                            {
                                exPx = st.pdir == 1 ? (x.o <= st.curSl ? x.o : st.curSl) : (x.o >= st.curSl ? x.o : st.curSl);
                                double net = (st.pdir == 1 ? st.remQ * (exPx - st.ent) : st.remQ * (st.ent - exPx)) - st.remQ * exPx * FEE;
                                cashEq += net; st.rpnl += net; cl = true;
                            }
                            else if (st.pdir == 1 ? (x.o >= st.tp2 || x.h >= st.tp2) : (x.o <= st.tp2 || x.l <= st.tp2))
                            {
                                exPx = st.pdir == 1 ? (x.o >= st.tp2 ? x.o : st.tp2) : (x.o <= st.tp2 ? x.o : st.tp2);
                                double net = (st.pdir == 1 ? st.remQ * (exPx - st.ent) : st.remQ * (st.ent - exPx)) - st.remQ * exPx * FEE;
                                cashEq += net; st.rpnl += net; cl = true;
                            }
                        }

                        if (!cl && st.tp1Hit && st.cfg.trailAtr > 0.0 && !double.IsNaN(st.pre.atr14[idx]))
                        {
                            if (st.pdir == 1)
                            {
                                if (x.h > st.peakFav) st.peakFav = x.h;
                                double cand = st.peakFav - st.cfg.trailAtr * st.pre.atr14[idx];
                                if (cand > st.curSl) st.curSl = cand;
                            }
                            else
                            {
                                if (x.l < st.peakFav) st.peakFav = x.l;
                                double cand = st.peakFav + st.cfg.trailAtr * st.pre.atr14[idx];
                                if (cand < st.curSl) st.curSl = cand;
                            }
                        }
                    }

                    if (cl)
                    {
                        totN++;
                        if (st.rpnl > 0) { totW++; gw += st.rpnl; } else gl -= st.rpnl;
                        sumR += st.rDol > 0 ? (st.rpnl / st.rDol) : 0.0;
                        st.hasPos = false;
                    }
                }
            }

            // 2) Compute MTM equity & current gross notional
            double mtm = cashEq, curNot = 0.0; int ac = 0;
            foreach (var st in sts) if (st.hasPos)
            {
                ac++;
                mtm += (st.pdir == 1 ? st.remQ * (st.lastPx - st.ent) : st.remQ * (st.ent - st.lastPx));
                curNot += st.remQ * st.lastPx;
            }
            double baseEq = Math.Max(100.0, mtm);

            // 3) Evaluate new entries
            foreach (var st in sts)
            {
                int idx;
                if (!st.tsMap.TryGetValue(ts, out idx)) continue;
                var cfg = st.cfg; var pre = st.pre;
                if (idx < cfg.warmup || idx >= pre.n - 1) continue;

                bool cdOk = cfg.round1Cooldown ? (idx - st.lastSig >= 4) : (!st.hasPos && idx - st.lastSig >= 4);
                if (!cdOk) continue;

                var x = pre.bars[idx];
                if (double.IsNaN(pre.ema200[idx]) || double.IsNaN(pre.atr14[idx]) || double.IsNaN(pre.rsi7[idx]) || double.IsNaN(st.bbM[idx]) || double.IsNaN(st.bbS[idx])) continue;
                if (cfg.useEffAtr && double.IsNaN(pre.atr42[idx])) continue;
                if (cfg.skipWeekend && (x.utcDay == 0 || x.utcDay == 6)) continue;

                double eff = cfg.useEffAtr ? Math.Max(pre.atr14[idx], pre.atr42[idx]) : pre.atr14[idx];
                if (!(eff > 0.0)) continue;
                if (cfg.minBarRatio > 0.0 && (x.h - x.l) < cfg.minBarRatio * eff) continue;
                if (Math.Abs(x.c - x.o) > cfg.maxBodyMult * eff) continue;

                var ma = pre.macro;
                bool dBull = cfg.daily34Only ? ma.d34B[idx] : ma.d1034B[idx];
                bool dBear = cfg.daily34Only ? ma.d34S[idx] : ma.d1034S[idx];
                bool tL = (!ma.ready[idx] || dBull) && (!cfg.useEma200 || x.c > pre.ema200[idx]);
                bool tS = (!ma.ready[idx] || dBear) && (!cfg.useEma200 || x.c < pre.ema200[idx]);

                double lo = st.bbM[idx] - cfg.bbMult * st.bbS[idx], hi = st.bbM[idx] + cfg.bbMult * st.bbS[idx];
                double lo1 = st.bbM[idx - 1] - cfg.bbMult * st.bbS[idx - 1], hi1 = st.bbM[idx - 1] + cfg.bbMult * st.bbS[idx - 1];
                bool eL = (x.l <= lo || pre.bars[idx - 1].l <= lo1) && Math.Min(pre.rsi7[idx], pre.rsi7[idx - 1]) <= cfg.rsiCut;
                bool eS = (x.h >= hi || pre.bars[idx - 1].h >= hi1) && Math.Max(pre.rsi7[idx], pre.rsi7[idx - 1]) >= (100.0 - cfg.rsiCut);

                int sd0 = 0;
                if (tL && eL && x.c > lo && x.c > x.o && pre.rsi7[idx] > pre.rsi7[idx - 1]) sd0 = 1;
                else if (tS && eS && x.c < hi && x.c < x.o && pre.rsi7[idx] < pre.rsi7[idx - 1]) sd0 = -1;

                if (sd0 != 0)
                {
                    if (cfg.round1Cooldown && st.hasPos) { st.lastSig = idx; continue; }
                    if (cfg.minBbwAtr > 0.0 && (cfg.bbMult * st.bbS[idx] / eff) < cfg.minBbwAtr) continue;
                    if (cfg.shieldE200 && ((sd0 == 1 && x.c < pre.ema200[idx]) || (sd0 == -1 && x.c > pre.ema200[idx]))) continue;

                    st.lastSig = idx;
                    double sigSl = sd0 == 1 ? (x.c - cfg.slMult * eff) : (x.c + cfg.slMult * eff);
                    double entPx = pre.bars[idx + 1].o;
                    double dist = sd0 == 1 ? (entPx - sigSl) : (sigSl - entPx);
                    if (dist <= 0.0 || dist > 4.0 * eff) continue;

                    double rd = baseEq * 0.01;
                    double q = Math.Min(rd / dist, (baseEq * 0.25) / entPx);
                    double notNew = q * entPx;
                    if (q <= 0.0 || curNot + notNew > baseEq * 3.0) { skip++; continue; }

                    bool hOk = !double.IsNaN(pre.adx4h[idx]) && pre.adx4h[idx] >= 20.0;
                    bool hE = !double.IsNaN(pre.ema50[idx]) && ((sd0 == 1 && x.c > pre.ema200[idx] && pre.ema50[idx] > pre.ema200[idx]) || (sd0 == -1 && x.c < pre.ema200[idx] && pre.ema50[idx] < pre.ema200[idx]));
                    double fee = notNew * FEE;
                    cashEq -= fee; curNot += notNew; ac++;
                    st.hasPos = true; st.pdir = sd0; st.sb = idx; st.eb = idx + 1; st.ent = entPx; st.qty = q; st.remQ = q;
                    st.curSl = sigSl; st.tp1 = sd0 == 1 ? (entPx + cfg.tp1R * dist) : (entPx - cfg.tp1R * dist);
                    st.tp2 = sd0 == 1 ? (entPx + cfg.tp2R * dist) : (entPx - cfg.tp2R * dist);
                    st.bePx = sd0 == 1 ? (entPx * 1.0012) : (entPx * 0.9988);
                    st.splitAct = cfg.splitEnabled && ma.strong[idx] && hOk && hE;
                    st.tp1Hit = false; st.peakFav = entPx; st.rDol = rd; st.rpnl = -fee;
                }
            }

            if (mtm > peak) peak = mtm;
            double dd = (peak - mtm) / peak * 100.0; if (dd > maxDd) maxDd = dd;
            if (ac > maxC) maxC = ac;
            var dt = epoch.AddMilliseconds(ts);
            dEq[dt.Year * 10000 + dt.Month * 100 + dt.Day] = mtm;
            int y = dt.AddHours(8).Year;
            if (!yrEq.ContainsKey(y)) yrEq[y] = new double[] { mtm, mtm };
            else yrEq[y][1] = mtm;
        }

        foreach (var st in sts) if (st.hasPos)
        {
            double lx = st.pre.bars[st.pre.n - 1].c;
            double net = (st.pdir == 1 ? st.remQ * (lx - st.ent) : st.remQ * (st.ent - lx)) - st.remQ * lx * FEE;
            cashEq += net; st.rpnl += net; totN++;
            if (st.rpnl > 0) { totW++; gw += st.rpnl; } else gl -= st.rpnl;
            sumR += st.rDol > 0 ? (st.rpnl / st.rDol) : 0.0;
        }

        double ret = (cashEq / initEq - 1.0) * 100.0;
        double days = tl.Count > 1 ? ((tl[tl.Count - 1] - tl[0]) / 86400000.0) : 1.0;
        double cagr = (Math.Pow(Math.Max(0.01, cashEq / initEq), 365.25 / Math.Max(1.0, days)) - 1.0) * 100.0;
        double calmar = cagr / Math.Max(0.05, maxDd);
        var dv = new List<double>(dEq.Values); var dr = new List<double>();
        for (int i = 1; i < dv.Count; i++) if (dv[i - 1] > 0) dr.Add((dv[i] - dv[i - 1]) / dv[i - 1]);
        double mn = 0; foreach (double r in dr) mn += r; mn /= Math.Max(1, dr.Count);
        double vs = 0; foreach (double r in dr) vs += (r - mn) * (r - mn);
        double sd = dr.Count > 1 ? Math.Sqrt(vs / (dr.Count - 1)) : 1.0;
        double annFac = isDaily ? 252.0 : 365.0;
        double sh = sd > 0 ? (mn / sd) * Math.Sqrt(annFac) : 0.0;

        var yrRets = new List<Dictionary<string, object>>();
        double prevEnd = initEq;
        foreach (var kv in yrEq)
        {
            double rPct = prevEnd > 0 ? ((kv.Value[1] - prevEnd) / prevEnd * 100.0) : 0.0;
            prevEnd = kv.Value[1];
            var yd = new Dictionary<string, object>();
            yd["year"] = kv.Key; yd["retPct"] = Math.Round(rPct, 2);
            yrRets.Add(yd);
        }

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "PORT {0,-32} | N={1,4}(sk={2}) WR={3,4:F1}% PF={4,4:F2} Ret={5,7:+0.00;-0.00}% CAGR={6,6:+0.0;-0.0}% MaxDD={7,5:F2}% Calmar={8,5:F2} Sharpe={9,4:F2} MaxPos={10,2}",
            portName, totN, skip, totN > 0 ? totW * 100.0 / totN : 0, gl > 0 ? gw / gl : 99, ret, cagr, maxDd, calmar, sh, maxC));

        var res = new Dictionary<string, object>();
        res["portName"] = portName; res["days"] = Math.Round(days, 1);
        res["n"] = totN; res["skipped"] = skip;
        res["wr"] = Math.Round(totN > 0 ? totW * 100.0 / totN : 0, 1);
        res["pf"] = Math.Round(Math.Min(99.0, gl > 0 ? gw / gl : 99), 2);
        res["totalRetPct"] = Math.Round(ret, 2); res["cagrPct"] = Math.Round(cagr, 1);
        res["maxDdPct"] = Math.Round(maxDd, 2); res["calmar"] = Math.Round(calmar, 2);
        res["sharpe"] = Math.Round(sh, 2); res["maxConcurrent"] = maxC; res["byYear"] = yrRets;
        return res;
    }

    public static void MainRun(string fullDir, string longDir, string scaleDir, string metaJson, string outJsonPath)
    {
        var ser = new JavaScriptSerializer();
        ser.MaxJsonLength = 67108864;
        var mo = ser.Deserialize<Dictionary<string, object>>(metaJson);
        var crMeta = (System.Collections.ArrayList)mo["cryptoItems"];
        var usMeta = (System.Collections.ArrayList)mo["usItems"];

        // Load all data
        var crSyms = new List<string>();
        var usMainSyms = new List<string>();
        var etfSyms = new List<string>();
        var all21Syms = new List<string>();
        var infoMap = new Dictionary<string, Dictionary<string, string>>();

        var crFullPre = new Dictionary<string, PreData>();
        var usYh4hPre = new Dictionary<string, PreData>();
        var usYh1dPre = new Dictionary<string, PreData>();
        var scalePre  = new Dictionary<string, PreData>();

        foreach (Dictionary<string, object> m in crMeta)
        {
            string sym = (string)m["symbol"], cn = (string)m["cnName"], v5m = (string)m["v5Model"];
            crSyms.Add(sym); all21Syms.Add(sym);
            infoMap[sym] = new Dictionary<string, string> { { "grp", "crypto" }, { "cn", cn }, { "v5Model", v5m } };

            var bFull = LoadCsv(Path.Combine(fullDir, (string)m["csvFull4h"]));
            crFullPre[sym] = BuildPre(bFull, AggregateDailyFrom4H(bFull), false);

            var bSc = LoadCsv(Path.Combine(scaleDir, (string)m["scaleCsv4h"]));
            scalePre[sym] = BuildPre(bSc, AggregateDailyFrom4H(bSc), false);
        }

        foreach (Dictionary<string, object> m in usMeta)
        {
            string sym = (string)m["symbol"], grp = (string)m["group"], cn = (string)m["cnName"], v5m = (string)m["v5Model"];
            if (grp == "us") usMainSyms.Add(sym); else etfSyms.Add(sym);
            all21Syms.Add(sym);
            infoMap[sym] = new Dictionary<string, string> { { "grp", grp }, { "cn", cn }, { "v5Model", v5m } };

            var b4 = LoadCsv(Path.Combine(longDir, (string)m["yahooCsv4h"]));
            var b1 = LoadCsv(Path.Combine(longDir, (string)m["yahooCsv1d"]));
            usYh4hPre[sym] = BuildPre(b4, b1, false);
            usYh1dPre[sym] = BuildPre(b1, AggregateWeeklyFromDaily(b1), true);

            var bSc = LoadCsv(Path.Combine(scaleDir, (string)m["scaleCsv4h"]));
            scalePre[sym] = BuildPre(bSc, AggregateDailyFrom4H(bSc), false);
        }

        // ==================== STAGE 0: REGRESSION CHECK ON v4_scale 21 POOL ====================
        Console.WriteLine("==== [阶段 0] 币安实盘 v4_scale 21 池回归基线校验 ====");
        var scCfgV5 = new Dictionary<string, Cfg>();
        var scCfgV6 = new Dictionary<string, Cfg>();
        foreach (var sym in all21Syms)
        {
            bool isCr = infoMap[sym]["grp"] == "crypto";
            scCfgV5[sym] = GetV5Cfg4H(sym, isCr, 42, 300);
            scCfgV6[sym] = GetV6Cfg4H(isCr, 42, 300);
        }
        var regV5Port = RunPortfolio("回归校验·币安21池·V5", all21Syms, scalePre, scCfgV5, 0, false);
        var regV6Port = RunPortfolio("回归校验·币安21池·V6", all21Syms, scalePre, scCfgV6, 0, false);

        // ==================== TRACK 1A: CRYPTO 6 FULL HISTORY (~6.2-7.2Y 4H) ====================
        Console.WriteLine("\n==== [轨道 1A] 加密主力 6 币极限全历史 4H (2019/2020 ~ 2026-12) ====");
        var crV5List = new List<SymRes>(); var crV6List = new List<SymRes>();
        var crV5Common = new List<SymRes>(); var crV6Common = new List<SymRes>();
        long commonCrMs = new DateTimeOffset(2020, 10, 15, 0, 0, 0, TimeSpan.Zero).ToUnixTimeMilliseconds();
        var crCfgV5 = new Dictionary<string, Cfg>(); var crCfgV6 = new Dictionary<string, Cfg>();

        foreach (var sym in crSyms)
        {
            var c5 = GetV5Cfg4H(sym, true, 42, 300);
            var c6 = GetV6Cfg4H(true, 42, 300);
            crCfgV5[sym] = c5; crCfgV6[sym] = c6;
            crV5List.Add(SimOne(sym, "crypto", infoMap[sym]["cn"], infoMap[sym]["v5Model"], crFullPre[sym], c5, 0));
            crV6List.Add(SimOne(sym, "crypto", infoMap[sym]["cn"], infoMap[sym]["v5Model"], crFullPre[sym], c6, 0));
            crV5Common.Add(SimOne(sym, "crypto", infoMap[sym]["cn"], infoMap[sym]["v5Model"], crFullPre[sym], c5, commonCrMs));
            crV6Common.Add(SimOne(sym, "crypto", infoMap[sym]["cn"], infoMap[sym]["v5Model"], crFullPre[sym], c6, commonCrMs));
        }

        var crSumV5 = SummarizeGroup("加密6币极限·V5单标的", crV5List, 3);
        var crSumV6 = SummarizeGroup("加密6币极限·V6默认", crV6List, 3);
        var crSumV5Com = SummarizeGroup("加密6币共同窗·V5单标的", crV5Common, 3);
        var crSumV6Com = SummarizeGroup("加密6币共同窗·V6默认", crV6Common, 3);
        var crAudit = AuditDivergence("加密6币极限4H分歧审计", crV5List, crV6List, crFullPre, true, 42);

        // ==================== TRACK 1B: US 10 + ETF 5 YAHOO 2.9Y 4H (BB42) ====================
        Console.WriteLine("\n==== [轨道 1B] 美股主力 10 + 美股基金 5 Yahoo 2.9 年 4H (原版 BB42) ====");
        var usMainV5 = new List<SymRes>(); var usMainV6 = new List<SymRes>();
        var etfV5 = new List<SymRes>(); var etfV6 = new List<SymRes>();
        var us15V5 = new List<SymRes>(); var us15V6 = new List<SymRes>();
        var usCfgV5 = new Dictionary<string, Cfg>(); var usCfgV6 = new Dictionary<string, Cfg>();
        var us15Syms = new List<string>(); us15Syms.AddRange(usMainSyms); us15Syms.AddRange(etfSyms);

        foreach (var sym in us15Syms)
        {
            var c5 = GetV5Cfg4H(sym, false, 42, 200);
            var c6 = GetV6Cfg4H(false, 42, 200);
            usCfgV5[sym] = c5; usCfgV6[sym] = c6;
            var r5 = SimOne(sym, infoMap[sym]["grp"], infoMap[sym]["cn"], infoMap[sym]["v5Model"], usYh4hPre[sym], c5, 0);
            var r6 = SimOne(sym, infoMap[sym]["grp"], infoMap[sym]["cn"], infoMap[sym]["v5Model"], usYh4hPre[sym], c6, 0);
            us15V5.Add(r5); us15V6.Add(r6);
            if (infoMap[sym]["grp"] == "us") { usMainV5.Add(r5); usMainV6.Add(r6); } else { etfV5.Add(r5); etfV6.Add(r6); }
        }
        var usMainSumV5 = SummarizeGroup("美股主力10(2.9Y 4H)·V5", usMainV5, 3);
        var usMainSumV6 = SummarizeGroup("美股主力10(2.9Y 4H)·V6", usMainV6, 3);
        var etfSumV5    = SummarizeGroup("美股基金5(2.9Y 4H)·V5", etfV5, 3);
        var etfSumV6    = SummarizeGroup("美股基金5(2.9Y 4H)·V6", etfV6, 3);
        var us15SumV5   = SummarizeGroup("美股+基金15(2.9Y 4H)·V5", us15V5, 3);
        var us15SumV6   = SummarizeGroup("美股+基金15(2.9Y 4H)·V6", us15V6, 3);
        var us15Audit   = AuditDivergence("美股+基金15(2.9Y 4H)分歧审计", us15V5, us15V6, usYh4hPre, false, 42);

        // ==================== TRACK 2: BINANCE REAL PERP 21 POOL (v4_scale) ====================
        Console.WriteLine("\n==== [轨道 2] 币安真实永续 21 池 4H 实盘微结构交叉印证 ====");
        var scCrV5 = new List<SymRes>(); var scCrV6 = new List<SymRes>();
        var scUsV5 = new List<SymRes>(); var scUsV6 = new List<SymRes>();
        var scEtfV5 = new List<SymRes>(); var scEtfV6 = new List<SymRes>();
        var scAllV5 = new List<SymRes>(); var scAllV6 = new List<SymRes>();
        foreach (var sym in all21Syms)
        {
            var r5 = SimOne(sym, infoMap[sym]["grp"], infoMap[sym]["cn"], infoMap[sym]["v5Model"], scalePre[sym], scCfgV5[sym], 0);
            var r6 = SimOne(sym, infoMap[sym]["grp"], infoMap[sym]["cn"], infoMap[sym]["v5Model"], scalePre[sym], scCfgV6[sym], 0);
            scAllV5.Add(r5); scAllV6.Add(r6);
            if (infoMap[sym]["grp"] == "crypto") { scCrV5.Add(r5); scCrV6.Add(r6); }
            else if (infoMap[sym]["grp"] == "us") { scUsV5.Add(r5); scUsV6.Add(r6); }
            else { scEtfV5.Add(r5); scEtfV6.Add(r6); }
        }
        var scAllSumV5 = SummarizeGroup("币安实盘21池·V5单标的", scAllV5, 3);
        var scAllSumV6 = SummarizeGroup("币安实盘21池·V6默认", scAllV6, 3);
        var scCrSumV5  = SummarizeGroup("币安加密6币(16月)·V5", scCrV5, 3);
        var scCrSumV6  = SummarizeGroup("币安加密6币(16月)·V6", scCrV6, 3);
        var scUsSumV5  = SummarizeGroup("币安美股10(4-8月)·V5", scUsV5, 3);
        var scUsSumV6  = SummarizeGroup("币安美股10(4-8月)·V6", scUsV6, 3);
        var scEtfSumV5 = SummarizeGroup("币安基金5(4-8月)·V5", scEtfV5, 3);
        var scEtfSumV6 = SummarizeGroup("币安基金5(4-8月)·V6", scEtfV6, 3);
        var scAudit    = AuditDivergence("币安实盘21池4H分歧审计", scAllV5, scAllV6, scalePre, false, 42);

        // ==================== TRACK 3: US 10 + ETF 5 6Y DAILY 1D ====================
        Console.WriteLine("\n==== [轨道 3] 美股主力 10 + 美股基金 5 六年跨牛熊日线 1D (周线大方向) ====");
        var d1UsV5 = new List<SymRes>(); var d1UsV6 = new List<SymRes>();
        var d1EtfV5 = new List<SymRes>(); var d1EtfV6 = new List<SymRes>();
        var d1AllV5 = new List<SymRes>(); var d1AllV6 = new List<SymRes>();
        var d1CfgV5 = new Dictionary<string, Cfg>(); var d1CfgV6 = new Dictionary<string, Cfg>();
        foreach (var sym in us15Syms)
        {
            var c5 = GetV5Cfg1D(sym); var c6 = GetV6Cfg1D();
            d1CfgV5[sym] = c5; d1CfgV6[sym] = c6;
            var r5 = SimOne(sym, infoMap[sym]["grp"], infoMap[sym]["cn"], infoMap[sym]["v5Model"], usYh1dPre[sym], c5, 0);
            var r6 = SimOne(sym, infoMap[sym]["grp"], infoMap[sym]["cn"], infoMap[sym]["v5Model"], usYh1dPre[sym], c6, 0);
            d1AllV5.Add(r5); d1AllV6.Add(r6);
            if (infoMap[sym]["grp"] == "us") { d1UsV5.Add(r5); d1UsV6.Add(r6); } else { d1EtfV5.Add(r5); d1EtfV6.Add(r6); }
        }
        var d1AllSumV5 = SummarizeGroup("美股+基金15(6Y 1D)·V5", d1AllV5, 5);
        var d1AllSumV6 = SummarizeGroup("美股+基金15(6Y 1D)·V6", d1AllV6, 5);
        var d1UsSumV5  = SummarizeGroup("美股主力10(6Y 1D)·V5", d1UsV5, 5);
        var d1UsSumV6  = SummarizeGroup("美股主力10(6Y 1D)·V6", d1UsV6, 5);
        var d1EtfSumV5 = SummarizeGroup("美股基金5(6Y 1D)·V5", d1EtfV5, 5);
        var d1EtfSumV6 = SummarizeGroup("美股基金5(6Y 1D)·V6", d1EtfV6, 5);

        // ==================== APPENDIX: YAHOO 2.9Y 4H BB24 SENSITIVITY ====================
        Console.WriteLine("\n==== [附录] 美股+基金 15 只 Yahoo 2.9 年 4H 时间等价 BB24 敏感性对照 ====");
        var b24UsV5 = new List<SymRes>(); var b24UsV6 = new List<SymRes>();
        var b24EtfV5 = new List<SymRes>(); var b24EtfV6 = new List<SymRes>();
        var b24AllV5 = new List<SymRes>(); var b24AllV6 = new List<SymRes>();
        foreach (var sym in us15Syms)
        {
            var r5 = SimOne(sym, infoMap[sym]["grp"], infoMap[sym]["cn"], infoMap[sym]["v5Model"], usYh4hPre[sym], GetV5Cfg4H(sym, false, 24, 200), 0);
            var r6 = SimOne(sym, infoMap[sym]["grp"], infoMap[sym]["cn"], infoMap[sym]["v5Model"], usYh4hPre[sym], GetV6Cfg4H(false, 24, 200), 0);
            b24AllV5.Add(r5); b24AllV6.Add(r6);
            if (infoMap[sym]["grp"] == "us") { b24UsV5.Add(r5); b24UsV6.Add(r6); } else { b24EtfV5.Add(r5); b24EtfV6.Add(r6); }
        }
        var b24AllSumV5 = SummarizeGroup("BB24等价·15合·V5", b24AllV5, 3);
        var b24AllSumV6 = SummarizeGroup("BB24等价·15合·V6", b24AllV6, 3);
        var b24UsSumV5  = SummarizeGroup("BB24等价·美股10·V5", b24UsV5, 3);
        var b24UsSumV6  = SummarizeGroup("BB24等价·美股10·V6", b24UsV6, 3);
        var b24EtfSumV5 = SummarizeGroup("BB24等价·基金5·V5", b24EtfV5, 3);
        var b24EtfSumV6 = SummarizeGroup("BB24等价·基金5·V6", b24EtfV6, 3);

        // ==================== PORTFOLIOS (DUAL VIEW) ====================
        Console.WriteLine("\n==== [双视图共享资金并发组合模拟] ====");
        var ports = new List<Dictionary<string, object>>();
        ports.Add(RunPortfolio("加密6币极限全历史·V5", crSyms, crFullPre, crCfgV5, 0, false));
        ports.Add(RunPortfolio("加密6币极限全历史·V6", crSyms, crFullPre, crCfgV6, 0, false));
        ports.Add(RunPortfolio("加密6币共同窗(2020-10起)·V5", crSyms, crFullPre, crCfgV5, commonCrMs, false));
        ports.Add(RunPortfolio("加密6币共同窗(2020-10起)·V6", crSyms, crFullPre, crCfgV6, commonCrMs, false));
        ports.Add(RunPortfolio("美股主力10(2.9Y 4H)·V5", usMainSyms, usYh4hPre, usCfgV5, 0, false));
        ports.Add(RunPortfolio("美股主力10(2.9Y 4H)·V6", usMainSyms, usYh4hPre, usCfgV6, 0, false));
        ports.Add(RunPortfolio("美股基金5(2.9Y 4H)·V5", etfSyms, usYh4hPre, usCfgV5, 0, false));
        ports.Add(RunPortfolio("美股基金5(2.9Y 4H)·V6", etfSyms, usYh4hPre, usCfgV6, 0, false));

        // Merged 21-pool overlap (2024-01-22 ~ 2026-12)
        var mergedPre = new Dictionary<string, PreData>();
        var mergedV5 = new Dictionary<string, Cfg>();
        var mergedV6 = new Dictionary<string, Cfg>();
        foreach (var sym in crSyms) { mergedPre[sym] = crFullPre[sym]; mergedV5[sym] = crCfgV5[sym]; mergedV6[sym] = crCfgV6[sym]; }
        foreach (var sym in us15Syms) { mergedPre[sym] = usYh4hPre[sym]; mergedV5[sym] = usCfgV5[sym]; mergedV6[sym] = usCfgV6[sym]; }
        long overlap29Ms = new DateTimeOffset(2024, 1, 22, 0, 0, 0, TimeSpan.Zero).ToUnixTimeMilliseconds();
        ports.Add(RunPortfolio("21池2.9年重叠总账户·V5", all21Syms, mergedPre, mergedV5, overlap29Ms, false));
        ports.Add(RunPortfolio("21池2.9年重叠总账户·V6", all21Syms, mergedPre, mergedV6, overlap29Ms, false));

        // Binance real 21-pool full & 2026-04-20 overlap
        long bn2026Ms = new DateTimeOffset(2026, 4, 20, 0, 0, 0, TimeSpan.Zero).ToUnixTimeMilliseconds();
        ports.Add(regV5Port);
        ports.Add(regV6Port);
        ports.Add(RunPortfolio("币安实盘21池(2026重叠窗)·V5", all21Syms, scalePre, scCfgV5, bn2026Ms, false));
        ports.Add(RunPortfolio("币安实盘21池(2026重叠窗)·V6", all21Syms, scalePre, scCfgV6, bn2026Ms, false));

        // US 15 6Y 1D shared account
        ports.Add(RunPortfolio("美股+基金15(6Y 1D)·V5", us15Syms, usYh1dPre, d1CfgV5, 0, true));
        ports.Add(RunPortfolio("美股+基金15(6Y 1D)·V6", us15Syms, usYh1dPre, d1CfgV6, 0, true));

        // Serialize output
        var root = new Dictionary<string, object>();
        root["generatedAtBjt"] = DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture);
        root["regression"] = new Dictionary<string, object> { { "v5", regV5Port }, { "v6", regV6Port } };
        root["track1Crypto"] = new Dictionary<string, object> {
            { "v5Full", crSumV5 }, { "v6Full", crSumV6 },
            { "v5Common", crSumV5Com }, { "v6Common", crSumV6Com },
            { "perSymbol", BuildPerSymCompare(crV5List, crV6List) },
            { "audit", crAudit }
        };
        root["track1Us4h"] = new Dictionary<string, object> {
            { "usMainV5", usMainSumV5 }, { "usMainV6", usMainSumV6 },
            { "etfV5", etfSumV5 }, { "etfV6", etfSumV6 },
            { "all15V5", us15SumV5 }, { "all15V6", us15SumV6 },
            { "perSymbol", BuildPerSymCompare(us15V5, us15V6) },
            { "audit", us15Audit }
        };
        root["track2Binance"] = new Dictionary<string, object> {
            { "all21V5", scAllSumV5 }, { "all21V6", scAllSumV6 },
            { "cryptoV5", scCrSumV5 }, { "cryptoV6", scCrSumV6 },
            { "usMainV5", scUsSumV5 }, { "usMainV6", scUsSumV6 },
            { "etfV5", scEtfSumV5 }, { "etfV6", scEtfSumV6 },
            { "perSymbol", BuildPerSymCompare(scAllV5, scAllV6) },
            { "audit", scAudit }
        };
        root["track3Us1d"] = new Dictionary<string, object> {
            { "all15V5", d1AllSumV5 }, { "all15V6", d1AllSumV6 },
            { "usMainV5", d1UsSumV5 }, { "usMainV6", d1UsSumV6 },
            { "etfV5", d1EtfSumV5 }, { "etfV6", d1EtfSumV6 },
            { "perSymbol", BuildPerSymCompare(d1AllV5, d1AllV6) }
        };
        root["appendixBb24"] = new Dictionary<string, object> {
            { "all15V5", b24AllSumV5 }, { "all15V6", b24AllSumV6 },
            { "usMainV5", b24UsSumV5 }, { "usMainV6", b24UsSumV6 },
            { "etfV5", b24EtfSumV5 }, { "etfV6", b24EtfSumV6 }
        };
        root["portfolios"] = ports;

        File.WriteAllText(outJsonPath, ser.Serialize(root), new UTF8Encoding(false));
        Console.WriteLine("\nV5_VS_V6_BACKTEST_DONE -> " + outJsonPath);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions"
[V5VsV6Engine]::MainRun($FullDir, $LongDir, $ScaleDir, $metaRaw, $OutJson)
