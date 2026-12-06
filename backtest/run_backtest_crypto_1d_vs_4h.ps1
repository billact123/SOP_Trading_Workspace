# 加密永续 1D 趋势突破（移植 SOP_US_v4）vs 4H SOP v6/v7 5.9年零未来函数实战 PK
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_crypto_1d_vs_4h.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataDir     = Join-Path $BacktestDir "data\v6_longterm"
$OutJson     = Join-Path $BacktestDir "results_crypto_1d_vs_4h.json"

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Web.Script.Serialization;

public class Crypto1dVs4hEngine
{
    public static int LookaheadViolations = 0;

    public struct Bar
    {
        public long openMs, closeMs;
        public double o, h, l, c, v;
        public int utcKey, year;
    }

    public class Cand
    {
        public string sym, eng;
        public int dir; // 1 long, -1 short
        public long sigCloseMs, entryOpenMs;
        public int entryIdx;
        public double entryOpen, sl, atr, score;
        public double tpMult; // >0 fixed TP (e.g. 1.15R), 0 trailing
        public double trailAtr; // >0 chandelier trail
        public bool isEngC;
        public int maxHoldBars;
    }

    public class TradeRec
    {
        public string sym, eng;
        public int dir, entryYear;
        public long entryMs, exitMs;
        public double entry, sl, exit, notional, pnl, rMult, holdDays;
    }

    public class StratMetrics
    {
        public string id, name, tf;
        public int trades, skippedSlots, posYears, clusters;
        public double wr, pf, expR, retPct, cagrPct, maxDdPct, calmar, sharpe;
        public double isRetPct, isPf, isDdPct, oosRetPct, oosPf, oosDdPct;
        public double exTop2R, clusterT, clusterP, avgHoldDays, avgLev, maxLev;
        public Dictionary<string, double> yearlyRet = new Dictionary<string, double>();
    }

    // ---- Causal Indicators ----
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
            else
            {
                double pc = b[i - 1].c;
                tr[i] = Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - pc), Math.Abs(b[i].l - pc)));
            }
        }
        return Rma(tr, len);
    }

    static double[] Adx(Bar[] b, int len)
    {
        int n = b.Length;
        var tr = new double[n]; var dmP = new double[n]; var dmM = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i == 0) { tr[i] = b[i].h - b[i].l; continue; }
            double pc = b[i - 1].c;
            tr[i] = Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - pc), Math.Abs(b[i].l - pc)));
            double up = b[i].h - b[i - 1].h, dn = b[i - 1].l - b[i].l;
            dmP[i] = (up > dn && up > 0.0) ? up : 0.0;
            dmM[i] = (dn > up && dn > 0.0) ? dn : 0.0;
        }
        var atr = Rma(tr, len); var smP = Rma(dmP, len); var smM = Rma(dmM, len);
        var dx = new double[n];
        for (int i = 0; i < n; i++)
        {
            dx[i] = double.NaN;
            if (!double.IsNaN(atr[i]) && atr[i] > 0.0 && !double.IsNaN(smP[i]) && !double.IsNaN(smM[i]))
            {
                double pdi = 100.0 * smP[i] / atr[i], mdi = 100.0 * smM[i] / atr[i];
                double s = pdi + mdi;
                dx[i] = s > 0.0 ? 100.0 * Math.Abs(pdi - mdi) / s : 0.0;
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
                year = dtUtc.Year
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
                acc.closeMs = bars4h[i].closeMs;
                acc.v += bars4h[i].v;
            }
        }
        if (hasAcc) list.Add(acc);
        return list.ToArray();
    }

    class CoinData
    {
        public string sym;
        public Bar[] b4h, b1d;
        // 1D indicators
        public double[] dE50, dE100, dE200, dSma5, dAtr14, dAdx14, dRsi2, dHh20, dLl20, dHh40, dLl40, dVolSma20, dRs63;
        // 4H indicators
        public double[] hE200, hAtr14, hBbM, hBbS, hRsi7, hHh40, hLl40;
        // Daily aligned onto 4H (strictly completed prior UTC day)
        public bool[] hDayReady, hDayBull, hDayBear;
        public double[] hDayAdx14, hRs63;
        public Dictionary<long, int> idx1dByMs = new Dictionary<long, int>();
        public Dictionary<long, int> idx4hByMs = new Dictionary<long, int>();
    }

    static CoinData BuildCoin(string sym, string csvPath, Bar[] btc1d)
    {
        var cd = new CoinData { sym = sym };
        cd.b4h = LoadCsv(csvPath);
        cd.b1d = AggregateDailyFrom4H(cd.b4h);

        int m = cd.b1d.Length;
        var dc = new double[m]; var dh = new double[m]; var dl = new double[m]; var dv = new double[m];
        for (int i = 0; i < m; i++)
        {
            dc[i] = cd.b1d[i].c; dh[i] = cd.b1d[i].h; dl[i] = cd.b1d[i].l; dv[i] = cd.b1d[i].v;
            cd.idx1dByMs[cd.b1d[i].openMs] = i;
        }
        cd.dE50 = Ema(dc, 50);
        cd.dE100 = Ema(dc, 100);
        cd.dE200 = Ema(dc, 200);
        cd.dSma5 = Sma(dc, 5);
        cd.dAtr14 = Atr(cd.b1d, 14);
        cd.dAdx14 = Adx(cd.b1d, 14);
        cd.dRsi2 = Rsi(dc, 2);
        cd.dHh20 = HighestPrev(dh, 20);
        cd.dLl20 = LowestPrev(dl, 20);
        cd.dHh40 = HighestPrev(dh, 40);
        cd.dLl40 = LowestPrev(dl, 40);
        cd.dVolSma20 = Sma(dv, 20);
        cd.dRs63 = new double[m];

        // RS63 vs BTC on 1D (strictly causal)
        var btcByKey = new Dictionary<int, int>();
        for (int i = 0; i < btc1d.Length; i++) btcByKey[btc1d[i].utcKey] = i;
        for (int i = 0; i < m; i++)
        {
            cd.dRs63[i] = 0.0;
            if (i >= 63)
            {
                double myRet = (dc[i] - dc[i - 63]) / dc[i - 63];
                int bi;
                if (btcByKey.TryGetValue(cd.b1d[i].utcKey, out bi) && bi >= 63)
                {
                    if (btc1d[bi].closeMs > cd.b1d[i].closeMs + 60000L) LookaheadViolations++;
                    double btcRet = (btc1d[bi].c - btc1d[bi - 63].c) / btc1d[bi - 63].c;
                    cd.dRs63[i] = myRet - btcRet;
                }
                else cd.dRs63[i] = myRet;
            }
        }

        // 4H indicators
        int n = cd.b4h.Length;
        var hc = new double[n]; var hh = new double[n]; var hl = new double[n];
        for (int i = 0; i < n; i++)
        {
            hc[i] = cd.b4h[i].c; hh[i] = cd.b4h[i].h; hl[i] = cd.b4h[i].l;
            cd.idx4hByMs[cd.b4h[i].openMs] = i;
        }
        cd.hE200 = Ema(hc, 200);
        cd.hAtr14 = Atr(cd.b4h, 14);
        cd.hBbM = Sma(hc, 20);
        cd.hBbS = Stdev(hc, 20);
        cd.hRsi7 = Rsi(hc, 7);
        cd.hHh40 = HighestPrev(hh, 40);
        cd.hLl40 = LowestPrev(hl, 40);

        // Align strictly completed previous UTC day onto 4H
        var dE10 = Ema(dc, 10);
        var dE34 = Ema(dc, 34);
        cd.hDayReady = new bool[n];
        cd.hDayBull = new bool[n];
        cd.hDayBear = new bool[n];
        cd.hDayAdx14 = new double[n];
        cd.hRs63 = new double[n];

        int ptr = -1;
        for (int i = 0; i < n; i++)
        {
            int key = cd.b4h[i].utcKey;
            while (ptr + 1 < m && cd.b1d[ptr + 1].utcKey < key) ptr++;
            if (ptr >= 0)
            {
                if (cd.b1d[ptr].utcKey >= key) LookaheadViolations++;
                cd.hDayAdx14[i] = cd.dAdx14[ptr];
                cd.hRs63[i] = cd.dRs63[ptr];
                if (!double.IsNaN(dE10[ptr]) && !double.IsNaN(dE34[ptr]))
                {
                    cd.hDayReady[i] = true;
                    cd.hDayBull[i] = dc[ptr] > dE34[ptr] && dE10[ptr] > dE34[ptr];
                    cd.hDayBear[i] = dc[ptr] < dE34[ptr] && dE10[ptr] < dE34[ptr];
                }
            }
            else
            {
                cd.hDayAdx14[i] = double.NaN;
                cd.hRs63[i] = 0.0;
            }
        }
        return cd;
    }

    class OpenPos
    {
        public string sym, eng;
        public int dir, entryBarIdx, holdBars;
        public long entryMs;
        public double entry, initSl, curSl, qty, notional, rDol, tpPrice, trailAtr, peakFav;
        public bool isEngC;
        public int maxHoldBars;
    }

    static StratMetrics RunPortfolio(
        string id, string name, string tf,
        List<CoinData> coins, CoinData btc,
        long startMs, int maxSlots,
        double feeSide, double longFundAnn, double shortFundAnn)
    {
        bool is1d = (tf == "1D");
        var allTs = new SortedSet<long>();
        foreach (var c in coins)
        {
            var bars = is1d ? c.b1d : c.b4h;
            for (int i = 0; i < bars.Length; i++)
                if (bars[i].openMs >= startMs) allTs.Add(bars[i].openMs);
        }
        var timeline = allTs.ToArray();

        // BTC 1D lookup by utcKey
        var btcKeyIdx = new Dictionary<int, int>();
        for (int i = 0; i < btc.b1d.Length; i++) btcKeyIdx[btc.b1d[i].utcKey] = i;

        double eq = 10000.0;
        double peakEq = eq;
        double maxDd = 0.0;
        var openMap = new Dictionary<string, OpenPos>();
        var pending = new List<Cand>();
        var lastSigBar = new Dictionary<string, int>();
        var trades = new List<TradeRec>();
        int skippedSlots = 0;

        // For equity curve & yearly/IS/OOS stats
        var dailyEq = new List<Tuple<int, double>>();
        int lastDayKey = -1;
        double sumLev = 0.0, maxLev = 0.0; int levSamples = 0;

        // Separate IS/OOS sub-curves (tracked by closed trade R & equity)
        long oosStartMs = (long)(new DateTime(2024, 1, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        var yearStartEq = new Dictionary<int, double>();
        var yearEndEq = new Dictionary<int, double>();
        double isStartEq = eq, isEndEq = eq, isPeak = eq, isMaxDd = 0.0;
        double oosStartEq = 0.0, oosPeak = 0.0, oosMaxDd = 0.0;
        bool oosInit = false;

        foreach (long ts in timeline)
        {
            // 1) Execute pending entries scheduled for this bar open
            if (pending.Count > 0)
            {
                var due = pending.Where(p => p.entryOpenMs == ts).OrderByDescending(p => p.score).ToList();
                pending.RemoveAll(p => p.entryOpenMs <= ts);
                foreach (var cnd in due)
                {
                    if (openMap.ContainsKey(cnd.sym)) continue;
                    if (openMap.Count >= maxSlots) { skippedSlots++; continue; }

                    double dist = cnd.dir == 1 ? (cnd.entryOpen - cnd.sl) : (cnd.sl - cnd.entryOpen);
                    if (dist <= 0.0 || dist < 0.5 * cnd.atr || dist > 5.0 * cnd.atr) continue;

                    double curNotional = openMap.Values.Sum(p => p.notional);
                    double maxTotalNot = eq * 2.0;
                    double availNot = maxTotalNot - curNotional;
                    if (availNot <= 50.0) { skippedSlots++; continue; }

                    double rDol = eq * 0.01;
                    double targetQty = rDol / dist;
                    double targetNot = targetQty * cnd.entryOpen;
                    double capNot = Math.Min(eq * 0.50, availNot);
                    if (targetNot > capNot)
                    {
                        targetNot = capNot;
                        targetQty = targetNot / cnd.entryOpen;
                    }
                    if (targetQty <= 0.0 || targetNot < 20.0) continue;

                    double tpPx = 0.0;
                    if (cnd.tpMult > 0.0)
                        tpPx = cnd.dir == 1 ? (cnd.entryOpen + cnd.tpMult * dist) : (cnd.entryOpen - cnd.tpMult * dist);

                    openMap[cnd.sym] = new OpenPos
                    {
                        sym = cnd.sym, eng = cnd.eng, dir = cnd.dir,
                        entryBarIdx = cnd.entryIdx, holdBars = 0,
                        entryMs = ts, entry = cnd.entryOpen,
                        initSl = cnd.sl, curSl = cnd.sl,
                        qty = targetQty, notional = targetNot, rDol = targetQty * dist,
                        tpPrice = tpPx, trailAtr = cnd.trailAtr,
                        peakFav = cnd.entryOpen,
                        isEngC = cnd.isEngC, maxHoldBars = cnd.maxHoldBars
                    };
                }
            }

            // 2) Manage open positions on this bar (intrabar stop-first conservative fill)
            var toClose = new List<string>();
            foreach (var kv in openMap)
            {
                var pos = kv.Value;
                var cd = coins.First(x => x.sym == pos.sym);
                int bi;
                var idxMap = is1d ? cd.idx1dByMs : cd.idx4hByMs;
                if (!idxMap.TryGetValue(ts, out bi)) continue;
                var bar = (is1d ? cd.b1d : cd.b4h)[bi];
                pos.holdBars++;

                bool closed = false;
                double exPx = 0.0;

                if (pos.dir == 1)
                {
                    if (bar.o <= pos.curSl) { exPx = bar.o; closed = true; }
                    else if (bar.l <= pos.curSl) { exPx = pos.curSl; closed = true; }
                    else if (pos.tpPrice > 0.0 && bar.h >= pos.tpPrice) { exPx = bar.o >= pos.tpPrice ? bar.o : pos.tpPrice; closed = true; }
                    else if (pos.isEngC && (!double.IsNaN(cd.dSma5[bi]) && bar.c > cd.dSma5[bi] || pos.holdBars >= pos.maxHoldBars))
                    {
                        exPx = bar.c; closed = true;
                    }
                    else if (pos.trailAtr > 0.0)
                    {
                        if (bar.h > pos.peakFav) pos.peakFav = bar.h;
                        double atrVal = is1d ? cd.dAtr14[bi] : cd.hAtr14[bi];
                        if (!double.IsNaN(atrVal))
                        {
                            double tr = pos.peakFav - pos.trailAtr * atrVal;
                            if (tr > pos.curSl) pos.curSl = tr;
                        }
                    }
                }
                else
                {
                    if (bar.o >= pos.curSl) { exPx = bar.o; closed = true; }
                    else if (bar.h >= pos.curSl) { exPx = pos.curSl; closed = true; }
                    else if (pos.tpPrice > 0.0 && bar.l <= pos.tpPrice) { exPx = bar.o <= pos.tpPrice ? bar.o : pos.tpPrice; closed = true; }
                    else if (pos.trailAtr > 0.0)
                    {
                        if (bar.l < pos.peakFav) pos.peakFav = bar.l;
                        double atrVal = is1d ? cd.dAtr14[bi] : cd.hAtr14[bi];
                        if (!double.IsNaN(atrVal))
                        {
                            double tr = pos.peakFav + pos.trailAtr * atrVal;
                            if (tr < pos.curSl) pos.curSl = tr;
                        }
                    }
                }

                if (closed)
                {
                    double holdDays = Math.Max(0.1667, (bar.closeMs - pos.entryMs) / 86400000.0);
                    double gross = pos.dir == 1 ? pos.qty * (exPx - pos.entry) : pos.qty * (pos.entry - exPx);
                    double fees = pos.qty * (pos.entry + exPx) * feeSide;
                    double fund = pos.dir == 1
                        ? (pos.notional * longFundAnn * holdDays / 365.0)
                        : -(pos.notional * shortFundAnn * holdDays / 365.0);
                    double netPnl = gross - fees - fund;
                    eq += netPnl;
                    double rMult = pos.rDol > 0 ? netPnl / pos.rDol : 0.0;
                    trades.Add(new TradeRec
                    {
                        sym = pos.sym, eng = pos.eng, dir = pos.dir,
                        entryYear = bar.year, entryMs = pos.entryMs, exitMs = bar.closeMs,
                        entry = pos.entry, sl = pos.initSl, exit = exPx,
                        notional = pos.notional, pnl = netPnl, rMult = rMult, holdDays = holdDays
                    });
                    toClose.Add(pos.sym);
                }
            }
            foreach (var s in toClose) openMap.Remove(s);

            // 3) Mark-to-market equity & drawdown tracking
            double mtm = eq;
            double totNot = 0.0;
            int curDayKey = -1; int curYear = 0;
            foreach (var cd in coins)
            {
                int bi;
                var idxMap = is1d ? cd.idx1dByMs : cd.idx4hByMs;
                if (idxMap.TryGetValue(ts, out bi))
                {
                    var b = (is1d ? cd.b1d : cd.b4h)[bi];
                    if (curDayKey == -1) { curDayKey = b.utcKey; curYear = b.year; }
                    OpenPos p;
                    if (openMap.TryGetValue(cd.sym, out p))
                    {
                        double upnl = p.dir == 1 ? p.qty * (b.c - p.entry) : p.qty * (p.entry - b.c);
                        mtm += upnl;
                        totNot += p.qty * b.c;
                    }
                }
            }
            if (mtm > peakEq) peakEq = mtm;
            double dd = peakEq > 0 ? (peakEq - mtm) / peakEq : 0.0;
            if (dd > maxDd) maxDd = dd;

            double lev = mtm > 0 ? totNot / mtm : 0.0;
            sumLev += lev; levSamples++;
            if (lev > maxLev) maxLev = lev;

            if (curDayKey != -1 && curDayKey != lastDayKey)
            {
                dailyEq.Add(Tuple.Create(curDayKey, mtm));
                lastDayKey = curDayKey;
            }
            if (curYear > 0)
            {
                if (!yearStartEq.ContainsKey(curYear)) yearStartEq[curYear] = mtm;
                yearEndEq[curYear] = mtm;
            }
            if (ts < oosStartMs)
            {
                isEndEq = mtm;
                if (mtm > isPeak) isPeak = mtm;
                double idd = isPeak > 0 ? (isPeak - mtm) / isPeak : 0.0;
                if (idd > isMaxDd) isMaxDd = idd;
            }
            else
            {
                if (!oosInit) { oosStartEq = mtm; oosPeak = mtm; oosInit = true; }
                if (mtm > oosPeak) oosPeak = mtm;
                double odd = oosPeak > 0 ? (oosPeak - mtm) / oosPeak : 0.0;
                if (odd > oosMaxDd) oosMaxDd = odd;
            }

            // 4) Generate new signals at bar close -> schedule for next bar open (i + 1)
            foreach (var cd in coins)
            {
                if (openMap.ContainsKey(cd.sym)) continue;
                int bi;
                var idxMap = is1d ? cd.idx1dByMs : cd.idx4hByMs;
                if (!idxMap.TryGetValue(ts, out bi)) continue;
                var bars = is1d ? cd.b1d : cd.b4h;
                if (bi + 1 >= bars.Length) continue;

                int lastS;
                int cdBars = is1d ? 3 : 4;
                if (lastSigBar.TryGetValue(cd.sym, out lastS) && (bi - lastS < cdBars)) continue;

                var x = bars[bi];
                var nxt = bars[bi + 1];

                if (is1d)
                {
                    if (double.IsNaN(cd.dAtr14[bi]) || cd.dAtr14[bi] <= 0.0) continue;
                    int bIdx;
                    if (!btcKeyIdx.TryGetValue(x.utcKey, out bIdx)) continue;
                    if (btc.b1d[bIdx].closeMs > x.closeMs + 60000L) LookaheadViolations++;
                    if (double.IsNaN(btc.dE200[bIdx]) || double.IsNaN(btc.dE50[bIdx])) continue;

                    double btcC = btc.b1d[bIdx].c;
                    bool btcBullStrong = btcC > btc.dE50[bIdx] && btcC > btc.dE200[bIdx];
                    bool btcBullAny = btcC > btc.dE200[bIdx];
                    bool btcBear = btcC < btc.dE200[bIdx];

                    int dir = 0;
                    double sl = 0.0, trail = 0.0;
                    bool isC = false; int maxH = 0; string eng = "A";

                    if (id == "CR1D_V4_DC40_LONG" || id == "CR1D_V4_LONG_PLUS_C")
                    {
                        bool volOk = !double.IsNaN(cd.dVolSma20[bi]) && x.v >= 1.2 * cd.dVolSma20[bi];
                        bool macroOk = btcBullStrong || (btcBullAny && cd.dRs63[bi] >= 0.15);
                        if (macroOk && volOk && !double.IsNaN(cd.dHh40[bi]) && !double.IsNaN(cd.dE200[bi])
                            && x.c > cd.dHh40[bi] && x.c > cd.dE200[bi])
                        {
                            dir = 1; sl = x.c - 2.0 * cd.dAtr14[bi]; trail = 3.5; eng = "A";
                        }
                        else if (id == "CR1D_V4_LONG_PLUS_C" && btcBullStrong && !double.IsNaN(cd.dE200[bi])
                            && !double.IsNaN(cd.dRsi2[bi]) && x.c > cd.dE200[bi] && cd.dRsi2[bi] <= 3.0)
                        {
                            dir = 1; sl = x.c - 3.0 * cd.dAtr14[bi]; trail = 0.0; isC = true; maxH = 10; eng = "C";
                        }
                    }
                    else if (id == "CR1D_DC20_LONG")
                    {
                        bool volOk = !double.IsNaN(cd.dVolSma20[bi]) && x.v >= 1.2 * cd.dVolSma20[bi];
                        if (btcBullAny && volOk && !double.IsNaN(cd.dHh20[bi]) && !double.IsNaN(cd.dE100[bi])
                            && x.c > cd.dHh20[bi] && x.c > cd.dE100[bi])
                        {
                            dir = 1; sl = x.c - 2.0 * cd.dAtr14[bi]; trail = 3.0;
                        }
                    }
                    else if (id == "CR1D_DC40_BOTH_BTC")
                    {
                        if (btcBullAny && !double.IsNaN(cd.dHh40[bi]) && !double.IsNaN(cd.dE200[bi]) && x.c > cd.dHh40[bi] && x.c > cd.dE200[bi])
                        { dir = 1; sl = x.c - 2.0 * cd.dAtr14[bi]; trail = 3.5; }
                        else if (btcBear && !double.IsNaN(cd.dLl40[bi]) && !double.IsNaN(cd.dE200[bi]) && x.c < cd.dLl40[bi] && x.c < cd.dE200[bi])
                        { dir = -1; sl = x.c + 2.0 * cd.dAtr14[bi]; trail = 3.5; }
                    }
                    else if (id == "CR1D_DC20_BOTH_BTC")
                    {
                        if (btcBullAny && !double.IsNaN(cd.dHh20[bi]) && !double.IsNaN(cd.dE100[bi]) && x.c > cd.dHh20[bi] && x.c > cd.dE100[bi])
                        { dir = 1; sl = x.c - 2.0 * cd.dAtr14[bi]; trail = 3.0; }
                        else if (btcBear && !double.IsNaN(cd.dLl20[bi]) && !double.IsNaN(cd.dE100[bi]) && x.c < cd.dLl20[bi] && x.c < cd.dE100[bi])
                        { dir = -1; sl = x.c + 2.0 * cd.dAtr14[bi]; trail = 3.0; }
                    }
                    else if (id == "CR1D_DC20_BOTH_OWN")
                    {
                        bool volOk = !double.IsNaN(cd.dVolSma20[bi]) && x.v >= 1.1 * cd.dVolSma20[bi];
                        if (volOk && !double.IsNaN(cd.dHh20[bi]) && !double.IsNaN(cd.dE100[bi]) && x.c > cd.dHh20[bi] && x.c > cd.dE100[bi])
                        { dir = 1; sl = x.c - 2.0 * cd.dAtr14[bi]; trail = 3.0; }
                        else if (volOk && !double.IsNaN(cd.dLl20[bi]) && !double.IsNaN(cd.dE100[bi]) && x.c < cd.dLl20[bi] && x.c < cd.dE100[bi])
                        { dir = -1; sl = x.c + 2.0 * cd.dAtr14[bi]; trail = 3.0; }
                    }
                    else if (id == "CR1D_DC40_BOTH_OWN")
                    {
                        if (!double.IsNaN(cd.dHh40[bi]) && !double.IsNaN(cd.dE100[bi]) && x.c > cd.dHh40[bi] && x.c > cd.dE100[bi])
                        { dir = 1; sl = x.c - 2.0 * cd.dAtr14[bi]; trail = 3.5; }
                        else if (!double.IsNaN(cd.dLl40[bi]) && !double.IsNaN(cd.dE100[bi]) && x.c < cd.dLl40[bi] && x.c < cd.dE100[bi])
                        { dir = -1; sl = x.c + 2.0 * cd.dAtr14[bi]; trail = 3.5; }
                    }

                    if (dir != 0)
                    {
                        lastSigBar[cd.sym] = bi;
                        pending.Add(new Cand
                        {
                            sym = cd.sym, eng = eng, dir = dir,
                            sigCloseMs = x.closeMs, entryOpenMs = nxt.openMs, entryIdx = bi + 1,
                            entryOpen = nxt.o, sl = sl, atr = cd.dAtr14[bi],
                            score = dir == 1 ? cd.dRs63[bi] : -cd.dRs63[bi],
                            tpMult = 0.0, trailAtr = trail, isEngC = isC, maxHoldBars = maxH
                        });
                    }
                }
                else
                {
                    // 4H strategies
                    if (bi < 1 || double.IsNaN(cd.hAtr14[bi]) || cd.hAtr14[bi] <= 0.0 || double.IsNaN(cd.hE200[bi])) continue;
                    double eff = cd.hAtr14[bi];

                    bool tryV6 = (id == "CR4H_V6_BASE" || id == "CR4H_V6_ADX25" || id == "CR4H_BLEND_ADX25_DC40");
                    bool tryDc = (id == "CR4H_DC40_BOTH" || id == "CR4H_BLEND_ADX25_DC40");
                    bool reqAdx = (id == "CR4H_V6_ADX25" || id == "CR4H_BLEND_ADX25_DC40");

                    int dir = 0; double sl = 0.0, tpM = 0.0, trA = 0.0; string eng = "V6";

                    if (tryV6 && !double.IsNaN(cd.hBbM[bi]) && !double.IsNaN(cd.hBbS[bi]) && !double.IsNaN(cd.hRsi7[bi]) && !double.IsNaN(cd.hRsi7[bi - 1]))
                    {
                        if (Math.Abs(x.c - x.o) <= 2.2 * eff && (1.8 * cd.hBbS[bi] / eff) >= 1.6)
                        {
                            bool adxOk = !reqAdx || (!double.IsNaN(cd.hDayAdx14[bi]) && cd.hDayAdx14[bi] >= 25.0);
                            if (adxOk)
                            {
                                bool tL = !cd.hDayReady[bi] || cd.hDayBull[bi];
                                bool tS = !cd.hDayReady[bi] || cd.hDayBear[bi];
                                double lo = cd.hBbM[bi] - 1.8 * cd.hBbS[bi], hi = cd.hBbM[bi] + 1.8 * cd.hBbS[bi];
                                double lo1 = cd.hBbM[bi - 1] - 1.8 * cd.hBbS[bi - 1], hi1 = cd.hBbM[bi - 1] + 1.8 * cd.hBbS[bi - 1];
                                bool eL = (x.l <= lo || bars[bi - 1].l <= lo1) && Math.Min(cd.hRsi7[bi], cd.hRsi7[bi - 1]) <= 30.0;
                                bool eS = (x.h >= hi || bars[bi - 1].h >= hi1) && Math.Max(cd.hRsi7[bi], cd.hRsi7[bi - 1]) >= 70.0;
                                if (tL && eL && x.c > lo && x.c > x.o && cd.hRsi7[bi] > cd.hRsi7[bi - 1] && x.c >= cd.hE200[bi])
                                { dir = 1; sl = x.c - 2.0 * eff; tpM = 1.15; trA = 0.0; eng = "V6"; }
                                else if (tS && eS && x.c < hi && x.c < x.o && cd.hRsi7[bi] < cd.hRsi7[bi - 1] && x.c <= cd.hE200[bi])
                                { dir = -1; sl = x.c + 2.0 * eff; tpM = 1.15; trA = 0.0; eng = "V6"; }
                            }
                        }
                    }

                    if (dir == 0 && tryDc && !double.IsNaN(cd.hHh40[bi]) && !double.IsNaN(cd.hLl40[bi]))
                    {
                        bool tL = cd.hDayReady[bi] && cd.hDayBull[bi];
                        bool tS = cd.hDayReady[bi] && cd.hDayBear[bi];
                        if (tL && x.c > cd.hHh40[bi] && x.c > cd.hE200[bi])
                        { dir = 1; sl = x.c - 2.0 * eff; tpM = 0.0; trA = 3.5; eng = "DC40"; }
                        else if (tS && x.c < cd.hLl40[bi] && x.c < cd.hE200[bi])
                        { dir = -1; sl = x.c + 2.0 * eff; tpM = 0.0; trA = 3.5; eng = "DC40"; }
                    }

                    if (dir != 0)
                    {
                        lastSigBar[cd.sym] = bi;
                        pending.Add(new Cand
                        {
                            sym = cd.sym, eng = eng, dir = dir,
                            sigCloseMs = x.closeMs, entryOpenMs = nxt.openMs, entryIdx = bi + 1,
                            entryOpen = nxt.o, sl = sl, atr = eff,
                            score = dir == 1 ? cd.hRs63[bi] : -cd.hRs63[bi],
                            tpMult = tpM, trailAtr = trA, isEngC = false, maxHoldBars = 0
                        });
                    }
                }
            }
        }

        // Compute final metrics
        var m = new StratMetrics { id = id, name = name, tf = tf, trades = trades.Count, skippedSlots = skippedSlots };
        double gw = 0.0, gl = 0.0, sumR = 0.0, sumHold = 0.0;
        int wins = 0;
        double isGw = 0.0, isGl = 0.0, oosGw = 0.0, oosGl = 0.0;
        foreach (var t in trades)
        {
            if (t.pnl > 0) { wins++; gw += t.pnl; } else { gl += -t.pnl; }
            sumR += t.rMult; sumHold += t.holdDays;
            if (t.entryMs < oosStartMs) { if (t.pnl > 0) isGw += t.pnl; else isGl += -t.pnl; }
            else { if (t.pnl > 0) oosGw += t.pnl; else oosGl += -t.pnl; }
        }
        m.wr = trades.Count > 0 ? Math.Round(100.0 * wins / trades.Count, 1) : 0.0;
        m.pf = gl > 0 ? Math.Round(gw / gl, 2) : (gw > 0 ? 99.0 : 0.0);
        m.expR = trades.Count > 0 ? Math.Round(sumR / trades.Count, 3) : 0.0;
        m.retPct = Math.Round((eq / 10000.0 - 1.0) * 100.0, 1);
        double yrs = (timeline.Length > 1 ? (timeline[timeline.Length - 1] - timeline[0]) / (86400000.0 * 365.25) : 1.0);
        m.cagrPct = eq > 0 ? Math.Round((Math.Pow(eq / 10000.0, 1.0 / yrs) - 1.0) * 100.0, 1) : -100.0;
        m.maxDdPct = Math.Round(maxDd * 100.0, 2);
        m.calmar = maxDd > 0 ? Math.Round((m.cagrPct / 100.0) / maxDd, 2) : 0.0;
        m.avgHoldDays = trades.Count > 0 ? Math.Round(sumHold / trades.Count, 1) : 0.0;
        m.avgLev = levSamples > 0 ? Math.Round(sumLev / levSamples, 2) : 0.0;
        m.maxLev = Math.Round(maxLev, 2);

        // Sharpe from daily equity returns
        if (dailyEq.Count > 20)
        {
            var rets = new List<double>();
            for (int i = 1; i < dailyEq.Count; i++)
                if (dailyEq[i - 1].Item2 > 0) rets.Add(dailyEq[i].Item2 / dailyEq[i - 1].Item2 - 1.0);
            double mean = rets.Average();
            double varSum = rets.Sum(r => (r - mean) * (r - mean)) / (rets.Count - 1);
            double sd = Math.Sqrt(varSum);
            m.sharpe = sd > 0 ? Math.Round((mean / sd) * Math.Sqrt(365.0), 2) : 0.0;
        }

        // Yearly returns
        int posY = 0;
        foreach (int y in yearStartEq.Keys.OrderBy(k => k))
        {
            double yr = yearStartEq[y] > 0 ? (yearEndEq[y] / yearStartEq[y] - 1.0) * 100.0 : 0.0;
            m.yearlyRet[y.ToString()] = Math.Round(yr, 1);
            if (yr > 0) posY++;
        }
        m.posYears = posY;

        m.isRetPct = Math.Round((isEndEq / isStartEq - 1.0) * 100.0, 1);
        m.isPf = isGl > 0 ? Math.Round(isGw / isGl, 2) : (isGw > 0 ? 99.0 : 0.0);
        m.isDdPct = Math.Round(isMaxDd * 100.0, 2);
        m.oosRetPct = (oosInit && oosStartEq > 0) ? Math.Round((eq / oosStartEq - 1.0) * 100.0, 1) : 0.0;
        m.oosPf = oosGl > 0 ? Math.Round(oosGw / oosGl, 2) : (oosGw > 0 ? 99.0 : 0.0);
        m.oosDdPct = Math.Round(oosMaxDd * 100.0, 2);

        // Ex-top-2 R
        var sortedR = trades.Select(t => t.rMult).OrderByDescending(r => r).ToList();
        double ex2 = sortedR.Count > 2 ? sortedR.Skip(2).Sum() : 0.0;
        m.exTop2R = Math.Round(ex2, 1);

        // 3-day independent cluster t-test
        var clMap = new Dictionary<long, double>();
        foreach (var t in trades)
        {
            long bucket = t.entryMs / (3L * 86400000L);
            if (!clMap.ContainsKey(bucket)) clMap[bucket] = 0.0;
            clMap[bucket] += t.rMult;
        }
        m.clusters = clMap.Count;
        if (clMap.Count >= 5)
        {
            var vals = clMap.Values.ToList();
            double cm = vals.Average();
            double cv = vals.Sum(v => (v - cm) * (v - cm)) / (vals.Count - 1);
            double csd = Math.Sqrt(cv);
            double tstat = csd > 0 ? cm / (csd / Math.Sqrt(vals.Count)) : 0.0;
            m.clusterT = Math.Round(tstat, 2);
            m.clusterP = Math.Round(NormSf(tstat), 4);
        }
        return m;
    }

    public static string RunAll(string dataDir)
    {
        LookaheadViolations = 0;
        string[] core6 = { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "SUIUSDT", "LINKUSDT" };
        string[] all10 = { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "SUIUSDT", "LINKUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "AVAXUSDT" };

        var btc4h = LoadCsv(Path.Combine(dataDir, "crypto_BTCUSDT_4h.csv"));
        var btc1d = AggregateDailyFrom4H(btc4h);

        var allCoins = new Dictionary<string, CoinData>();
        foreach (var s in all10)
            allCoins[s] = BuildCoin(s, Path.Combine(dataDir, "crypto_" + s + "_4h.csv"), btc1d);

        var c6List = core6.Select(s => allCoins[s]).ToList();
        var c10List = all10.Select(s => allCoins[s]).ToList();
        var btcCoin = allCoins["BTCUSDT"];

        long startMs = (long)(new DateTime(2021, 8, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;

        var specs = new List<Tuple<string, string, string>>
        {
            Tuple.Create("CR1D_V4_DC40_LONG",     "1D 美股v4直译纯多 (DC40+放量+BTC宏)", "1D"),
            Tuple.Create("CR1D_V4_LONG_PLUS_C",   "1D 美股v4纯多+引擎C (RSI2<=3)",      "1D"),
            Tuple.Create("CR1D_DC20_LONG",        "1D 20日突破纯多 (DC20+放量+BTC宏)",  "1D"),
            Tuple.Create("CR1D_DC40_BOTH_BTC",    "1D 40日双向突破 (BTC大盘过滤)",      "1D"),
            Tuple.Create("CR1D_DC20_BOTH_BTC",    "1D 20日双向突破 (BTC大盘过滤)",      "1D"),
            Tuple.Create("CR1D_DC20_BOTH_OWN",    "1D 20日双向突破 (个币EMA100+放量)",  "1D"),
            Tuple.Create("CR1D_DC40_BOTH_OWN",    "1D 40日双向突破 (个币EMA100)",       "1D"),
            Tuple.Create("CR4H_V6_BASE",          "4H 现网纯 SOP v6 (BB20+双盾)",       "4H"),
            Tuple.Create("CR4H_V6_ADX25",         "4H SOP v6 + 日线ADX14>=25",          "4H"),
            Tuple.Create("CR4H_DC40_BOTH",        "4H 40根唐奇安双向突破 (日线顺势)",   "4H"),
            Tuple.Create("CR4H_BLEND_ADX25_DC40", "4H 双引擎混编 (V6+ADX25 & DC40)",    "4H"),
        };

        var c6Std = new List<StratMetrics>();
        var c6Stress = new List<StratMetrics>();
        var c10Std = new List<StratMetrics>();

        foreach (var sp in specs)
        {
            c6Std.Add(RunPortfolio(sp.Item1, sp.Item2, sp.Item3, c6List, btcCoin, startMs, 3, 0.0005, 0.10, 0.05));
            c6Stress.Add(RunPortfolio(sp.Item1, sp.Item2, sp.Item3, c6List, btcCoin, startMs, 3, 0.0008, 0.15, 0.00));
            c10Std.Add(RunPortfolio(sp.Item1, sp.Item2, sp.Item3, c10List, btcCoin, startMs, 4, 0.0005, 0.10, 0.05));
        }

        var result = new Dictionary<string, object>
        {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss") },
            { "evalRangeUtc", "2021-08-01 ~ 2026-12-03" },
            { "lookaheadViolations", LookaheadViolations },
            { "c6_std", c6Std },
            { "c6_stress", c6Stress },
            { "c10_std", c10Std }
        };
        var ser = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        return ser.Serialize(result);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions", "System.Core" -Language CSharp
$json = [Crypto1dVs4hEngine]::RunAll($DataDir)
Set-Content -Path $OutJson -Value $json -Encoding UTF8

$obj = $json | ConvertFrom-Json
Write-Host "=== LookaheadViolations: $($obj.lookaheadViolations) | Range: $($obj.evalRangeUtc) ==="
Write-Host "`n--- C6_STD (6-Core, 3 slots, 1% risk, 0.10% RT + 10%L/-5%S funding) ---"
$obj.c6_std | Format-Table id, tf, trades, wr, pf, retPct, cagrPct, maxDdPct, calmar, sharpe, posYears, isRetPct, oosRetPct, clusterP -AutoSize
Write-Host "`n--- C6_STRESS (0.16% RT + 15%L/0%S funding) ---"
$obj.c6_stress | Format-Table id, tf, trades, pf, retPct, cagrPct, maxDdPct, calmar, sharpe -AutoSize
Write-Host "`n--- C10_STD (All 10 coins, 4 slots) ---"
$obj.c10_std | Format-Table id, tf, trades, wr, pf, retPct, cagrPct, maxDdPct, calmar, sharpe, posYears -AutoSize
