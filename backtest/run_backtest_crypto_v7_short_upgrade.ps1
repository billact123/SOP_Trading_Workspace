# 加密 4H 双引擎 (V6+ADX25 & DC40) 多空解剖 + 迅猛砸盘捕捉升级消融实验
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_crypto_v7_short_upgrade.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataDir     = Join-Path $BacktestDir "data\v6_longterm"
$OutJson     = Join-Path $BacktestDir "results_crypto_v7_short_upgrade.json"

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Web.Script.Serialization;

public class CryptoV7ShortUpgradeEngine
{
    public static int LookaheadViolations = 0;

    public struct Bar
    {
        public long openMs, closeMs;
        public double o, h, l, c, v;
        public int utcKey, year;
        public bool isWeekendUtc;
    }

    public class Cand
    {
        public string sym, eng;
        public int dir;
        public long entryOpenMs;
        public int entryIdx;
        public double entryOpen, sl, atr, score, tpMult, trailAtr;
        public bool waterfallLock;
    }

    public class TradeRec
    {
        public string sym, eng;
        public int dir;
        public long entryMs, exitMs;
        public bool isWeekendEntry;
        public double entry, sl, exit, pnl, rMult;
    }

    public class SliceStats
    {
        public string label;
        public int trades;
        public double wr, pf, expR, sumR, netPnl;
    }

    public class CaseMetrics
    {
        public string id, name;
        public int trades, posYears;
        public double wr, pf, retPct, cagrPct, maxDdPct, calmar, sharpe;
        public double isRetPct, oosRetPct, shortWr, shortPf, shortSumR, longSumR;
    }

    static double[] Sma(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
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
        int n = arr.Length; var o = new double[n];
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
        int n = arr.Length; var o = new double[n];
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
        int n = arr.Length; var o = new double[n];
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
        int n = b.Length; var tr = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i == 0) tr[i] = b[i].h - b[i].l;
            else { double pc = b[i - 1].c; tr[i] = Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - pc), Math.Abs(b[i].l - pc))); }
        }
        return Rma(tr, len);
    }

    static double[] Adx(Bar[] b, int len)
    {
        int n = b.Length; var tr = new double[n]; var dmP = new double[n]; var dmM = new double[n];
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
                double pdi = 100.0 * smP[i] / atr[i], mdi = 100.0 * smM[i] / atr[i], s = pdi + mdi;
                dx[i] = s > 0.0 ? 100.0 * Math.Abs(pdi - mdi) / s : 0.0;
            }
        }
        return Rma(dx, len);
    }

    static double[] Rsi(double[] c, int len)
    {
        int n = c.Length; var g = new double[n]; var l = new double[n];
        for (int i = 1; i < n; i++) { double d = c[i] - c[i - 1]; g[i] = d > 0.0 ? d : 0.0; l[i] = d < 0.0 ? -d : 0.0; }
        var ag = Rma(g, len); var al = Rma(l, len); var o = new double[n];
        for (int i = 0; i < n; i++)
        {
            o[i] = double.NaN;
            if (!double.IsNaN(ag[i]) && !double.IsNaN(al[i]))
                o[i] = (al[i] == 0.0) ? (ag[i] == 0.0 ? 50.0 : 100.0) : (100.0 - 100.0 / (1.0 + ag[i] / al[i]));
        }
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
            list.Add(new Bar
            {
                openMs = om, closeMs = cm,
                o = double.Parse(p[2], CultureInfo.InvariantCulture),
                h = double.Parse(p[3], CultureInfo.InvariantCulture),
                l = double.Parse(p[4], CultureInfo.InvariantCulture),
                c = double.Parse(p[5], CultureInfo.InvariantCulture),
                v = double.Parse(p[6], CultureInfo.InvariantCulture),
                utcKey = dtUtc.Year * 10000 + dtUtc.Month * 100 + dtUtc.Day,
                year = dtUtc.Year,
                isWeekendUtc = (dtUtc.DayOfWeek == DayOfWeek.Saturday || dtUtc.DayOfWeek == DayOfWeek.Sunday)
            });
        }
        return list.ToArray();
    }

    static Bar[] AggregateDaily(Bar[] bars4h)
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
                acc.c = bars4h[i].c; acc.closeMs = bars4h[i].closeMs; acc.v += bars4h[i].v;
            }
        }
        if (hasAcc) list.Add(acc);
        return list.ToArray();
    }

    class CoinData
    {
        public string sym;
        public Bar[] b4h, b1d;
        public double[] hE200, hAtr14, hBbM, hBbS, hRsi7, hHh40, hLl40, hLl20, hVolSma20;
        public bool[] hDayReady, hDayBull, hDayBear;
        public double[] hDayAdx14, hRs63;
        public Dictionary<long, int> idx4h = new Dictionary<long, int>();
    }

    static CoinData BuildCoin(string sym, string csvPath, Bar[] btc1d)
    {
        var cd = new CoinData { sym = sym };
        cd.b4h = LoadCsv(csvPath);
        cd.b1d = AggregateDaily(cd.b4h);

        int m = cd.b1d.Length;
        var dc = new double[m];
        for (int i = 0; i < m; i++) dc[i] = cd.b1d[i].c;
        var dE10 = Ema(dc, 10); var dE34 = Ema(dc, 34); var dAdx = Adx(cd.b1d, 14);
        var dRs63 = new double[m];
        var btcByKey = new Dictionary<int, int>();
        for (int i = 0; i < btc1d.Length; i++) btcByKey[btc1d[i].utcKey] = i;
        for (int i = 0; i < m; i++)
        {
            if (i >= 63)
            {
                double myR = (dc[i] - dc[i - 63]) / dc[i - 63];
                int bi;
                if (btcByKey.TryGetValue(cd.b1d[i].utcKey, out bi) && bi >= 63)
                    dRs63[i] = myR - (btc1d[bi].c - btc1d[bi - 63].c) / btc1d[bi - 63].c;
                else dRs63[i] = myR;
            }
        }

        int n = cd.b4h.Length;
        var hc = new double[n]; var hh = new double[n]; var hl = new double[n]; var hv = new double[n];
        for (int i = 0; i < n; i++)
        {
            hc[i] = cd.b4h[i].c; hh[i] = cd.b4h[i].h; hl[i] = cd.b4h[i].l; hv[i] = cd.b4h[i].v;
            cd.idx4h[cd.b4h[i].openMs] = i;
        }
        cd.hE200 = Ema(hc, 200);
        cd.hAtr14 = Atr(cd.b4h, 14);
        cd.hBbM = Sma(hc, 20);
        cd.hBbS = Stdev(hc, 20);
        cd.hRsi7 = Rsi(hc, 7);
        cd.hHh40 = HighestPrev(hh, 40);
        cd.hLl40 = LowestPrev(hl, 40);
        cd.hLl20 = LowestPrev(hl, 20);
        cd.hVolSma20 = Sma(hv, 20);

        cd.hDayReady = new bool[n]; cd.hDayBull = new bool[n]; cd.hDayBear = new bool[n];
        cd.hDayAdx14 = new double[n]; cd.hRs63 = new double[n];
        int ptr = -1;
        for (int i = 0; i < n; i++)
        {
            int key = cd.b4h[i].utcKey;
            while (ptr + 1 < m && cd.b1d[ptr + 1].utcKey < key) ptr++;
            if (ptr >= 0)
            {
                if (cd.b1d[ptr].utcKey >= key) LookaheadViolations++;
                cd.hDayAdx14[i] = dAdx[ptr];
                cd.hRs63[i] = dRs63[ptr];
                if (!double.IsNaN(dE10[ptr]) && !double.IsNaN(dE34[ptr]))
                {
                    cd.hDayReady[i] = true;
                    cd.hDayBull[i] = dc[ptr] > dE34[ptr] && dE10[ptr] > dE34[ptr];
                    cd.hDayBear[i] = dc[ptr] < dE34[ptr] && dE10[ptr] < dE34[ptr];
                }
            }
            else cd.hDayAdx14[i] = double.NaN;
        }
        return cd;
    }

    class OpenPos
    {
        public string sym, eng;
        public int dir;
        public long entryMs;
        public bool isWeekendEntry, waterfallLock;
        public double entry, initSl, curSl, qty, notional, rDol, tpPrice, trailAtr, peakFav, dist;
    }

    static SliceStats CalcSlice(string label, List<TradeRec> list)
    {
        double gw = 0, gl = 0, sumR = 0, net = 0; int w = 0;
        foreach (var t in list)
        {
            if (t.pnl > 0) { w++; gw += t.pnl; } else gl += -t.pnl;
            sumR += t.rMult; net += t.pnl;
        }
        return new SliceStats
        {
            label = label, trades = list.Count,
            wr = list.Count > 0 ? Math.Round(100.0 * w / list.Count, 1) : 0.0,
            pf = gl > 0 ? Math.Round(gw / gl, 2) : (gw > 0 ? 99.0 : 0.0),
            expR = list.Count > 0 ? Math.Round(sumR / list.Count, 3) : 0.0,
            sumR = Math.Round(sumR, 1),
            netPnl = Math.Round(net, 1)
        };
    }

    static Tuple<CaseMetrics, List<TradeRec>> RunCase(
        string id, string name, List<CoinData> coins,
        long startMs, int maxSlots, double feeSide, double longFundAnn, double shortFundAnn)
    {
        var allTs = new SortedSet<long>();
        foreach (var c in coins)
            for (int i = 0; i < c.b4h.Length; i++)
                if (c.b4h[i].openMs >= startMs) allTs.Add(c.b4h[i].openMs);
        var timeline = allTs.ToArray();

        double eq = 10000.0, peakEq = eq, maxDd = 0.0;
        var openMap = new Dictionary<string, OpenPos>();
        var pending = new List<Cand>();
        var lastSig = new Dictionary<string, int>();
        var trades = new List<TradeRec>();
        var dailyEq = new List<Tuple<int, double>>();
        int lastDayKey = -1;
        long oosStartMs = (long)(new DateTime(2024, 1, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        var yearStart = new Dictionary<int, double>();
        var yearEnd = new Dictionary<int, double>();
        double isEnd = eq, oosStart = 0.0; bool oosInit = false;

        foreach (long ts in timeline)
        {
            if (pending.Count > 0)
            {
                var due = pending.Where(p => p.entryOpenMs == ts).OrderByDescending(p => p.score).ToList();
                pending.RemoveAll(p => p.entryOpenMs <= ts);
                foreach (var cnd in due)
                {
                    if (openMap.ContainsKey(cnd.sym) || openMap.Count >= maxSlots) continue;
                    double dist = cnd.dir == 1 ? (cnd.entryOpen - cnd.sl) : (cnd.sl - cnd.entryOpen);
                    if (dist <= 0.0 || dist < 0.5 * cnd.atr || dist > 5.0 * cnd.atr) continue;
                    double curNot = openMap.Values.Sum(p => p.notional);
                    double availNot = eq * 2.0 - curNot;
                    if (availNot <= 50.0) continue;
                    double rDol = eq * 0.01;
                    double qty = rDol / dist;
                    double not = qty * cnd.entryOpen;
                    double cap = Math.Min(eq * 0.50, availNot);
                    if (not > cap) { not = cap; qty = not / cnd.entryOpen; }
                    if (qty <= 0.0 || not < 20.0) continue;
                    double tpPx = cnd.tpMult > 0 ? (cnd.dir == 1 ? cnd.entryOpen + cnd.tpMult * dist : cnd.entryOpen - cnd.tpMult * dist) : 0.0;
                    var cd = coins.First(x => x.sym == cnd.sym);
                    openMap[cnd.sym] = new OpenPos
                    {
                        sym = cnd.sym, eng = cnd.eng, dir = cnd.dir, entryMs = ts,
                        isWeekendEntry = cd.b4h[cnd.entryIdx].isWeekendUtc,
                        waterfallLock = cnd.waterfallLock,
                        entry = cnd.entryOpen, initSl = cnd.sl, curSl = cnd.sl,
                        qty = qty, notional = not, rDol = qty * dist,
                        tpPrice = tpPx, trailAtr = cnd.trailAtr, peakFav = cnd.entryOpen, dist = dist
                    };
                }
            }

            var toClose = new List<string>();
            foreach (var kv in openMap)
            {
                var pos = kv.Value;
                var cd = coins.First(x => x.sym == pos.sym);
                int bi; if (!cd.idx4h.TryGetValue(ts, out bi)) continue;
                var bar = cd.b4h[bi];
                bool closed = false; double exPx = 0.0;

                if (pos.dir == 1)
                {
                    if (bar.o <= pos.curSl) { exPx = bar.o; closed = true; }
                    else if (bar.l <= pos.curSl) { exPx = pos.curSl; closed = true; }
                    else if (pos.tpPrice > 0.0 && bar.h >= pos.tpPrice) { exPx = bar.o >= pos.tpPrice ? bar.o : pos.tpPrice; closed = true; }
                    else if (pos.trailAtr > 0.0 && !double.IsNaN(cd.hAtr14[bi]))
                    {
                        if (bar.h > pos.peakFav) pos.peakFav = bar.h;
                        double effTrail = pos.trailAtr;
                        if (pos.waterfallLock && (pos.peakFav - pos.entry) >= 3.0 * pos.dist) effTrail = 2.0;
                        double tr = pos.peakFav - effTrail * cd.hAtr14[bi];
                        if (tr > pos.curSl) pos.curSl = tr;
                    }
                }
                else
                {
                    if (bar.o >= pos.curSl) { exPx = bar.o; closed = true; }
                    else if (bar.h >= pos.curSl) { exPx = pos.curSl; closed = true; }
                    else if (pos.tpPrice > 0.0 && bar.l <= pos.tpPrice) { exPx = bar.o <= pos.tpPrice ? bar.o : pos.tpPrice; closed = true; }
                    else if (pos.trailAtr > 0.0 && !double.IsNaN(cd.hAtr14[bi]))
                    {
                        if (bar.l < pos.peakFav) pos.peakFav = bar.l;
                        double effTrail = pos.trailAtr;
                        if (pos.waterfallLock && (pos.entry - pos.peakFav) >= 3.0 * pos.dist) effTrail = 2.0;
                        double tr = pos.peakFav + effTrail * cd.hAtr14[bi];
                        if (tr < pos.curSl) pos.curSl = tr;
                    }
                }

                if (closed)
                {
                    double holdDays = Math.Max(0.1667, (bar.closeMs - pos.entryMs) / 86400000.0);
                    double gross = pos.dir == 1 ? pos.qty * (exPx - pos.entry) : pos.qty * (pos.entry - exPx);
                    double fees = pos.qty * (pos.entry + exPx) * feeSide;
                    double fund = pos.dir == 1 ? (pos.notional * longFundAnn * holdDays / 365.0) : -(pos.notional * shortFundAnn * holdDays / 365.0);
                    double net = gross - fees - fund;
                    eq += net;
                    trades.Add(new TradeRec
                    {
                        sym = pos.sym, eng = pos.eng, dir = pos.dir,
                        entryMs = pos.entryMs, exitMs = bar.closeMs, isWeekendEntry = pos.isWeekendEntry,
                        entry = pos.entry, sl = pos.initSl, exit = exPx,
                        pnl = net, rMult = pos.rDol > 0 ? net / pos.rDol : 0.0
                    });
                    toClose.Add(pos.sym);
                }
            }
            foreach (var s in toClose) openMap.Remove(s);

            double mtm = eq; int curDayKey = -1; int curYear = 0;
            foreach (var cd in coins)
            {
                int bi;
                if (cd.idx4h.TryGetValue(ts, out bi))
                {
                    var b = cd.b4h[bi];
                    if (curDayKey == -1) { curDayKey = b.utcKey; curYear = b.year; }
                    OpenPos p;
                    if (openMap.TryGetValue(cd.sym, out p))
                        mtm += p.dir == 1 ? p.qty * (b.c - p.entry) : p.qty * (p.entry - b.c);
                }
            }
            if (mtm > peakEq) peakEq = mtm;
            double dd = peakEq > 0 ? (peakEq - mtm) / peakEq : 0.0;
            if (dd > maxDd) maxDd = dd;
            if (curDayKey != -1 && curDayKey != lastDayKey) { dailyEq.Add(Tuple.Create(curDayKey, mtm)); lastDayKey = curDayKey; }
            if (curYear > 0) { if (!yearStart.ContainsKey(curYear)) yearStart[curYear] = mtm; yearEnd[curYear] = mtm; }
            if (ts < oosStartMs) isEnd = mtm;
            else if (!oosInit) { oosStart = mtm; oosInit = true; }

            // Signals
            foreach (var cd in coins)
            {
                if (openMap.ContainsKey(cd.sym)) continue;
                int bi; if (!cd.idx4h.TryGetValue(ts, out bi)) continue;
                if (bi < 1 || bi + 1 >= cd.b4h.Length) continue;
                int ls; if (lastSig.TryGetValue(cd.sym, out ls) && (bi - ls < 4)) continue;
                if (double.IsNaN(cd.hAtr14[bi]) || cd.hAtr14[bi] <= 0.0 || double.IsNaN(cd.hE200[bi])) continue;

                var x = cd.b4h[bi]; var nxt = cd.b4h[bi + 1];
                double eff = cd.hAtr14[bi];
                int dir = 0; double sl = 0, tpM = 0, trA = 0; string eng = "V6"; bool wfLock = false;

                // Engine 1: V6 + ADX25 (always active)
                if (!double.IsNaN(cd.hBbM[bi]) && !double.IsNaN(cd.hBbS[bi]) && !double.IsNaN(cd.hRsi7[bi]) && !double.IsNaN(cd.hRsi7[bi - 1])
                    && Math.Abs(x.c - x.o) <= 2.2 * eff && (1.8 * cd.hBbS[bi] / eff) >= 1.6
                    && !double.IsNaN(cd.hDayAdx14[bi]) && cd.hDayAdx14[bi] >= 25.0)
                {
                    bool tL = !cd.hDayReady[bi] || cd.hDayBull[bi];
                    bool tS = !cd.hDayReady[bi] || cd.hDayBear[bi];
                    double lo = cd.hBbM[bi] - 1.8 * cd.hBbS[bi], hi = cd.hBbM[bi] + 1.8 * cd.hBbS[bi];
                    double lo1 = cd.hBbM[bi - 1] - 1.8 * cd.hBbS[bi - 1], hi1 = cd.hBbM[bi - 1] + 1.8 * cd.hBbS[bi - 1];
                    bool eL = (x.l <= lo || cd.b4h[bi - 1].l <= lo1) && Math.Min(cd.hRsi7[bi], cd.hRsi7[bi - 1]) <= 30.0;
                    bool eS = (x.h >= hi || cd.b4h[bi - 1].h >= hi1) && Math.Max(cd.hRsi7[bi], cd.hRsi7[bi - 1]) >= 70.0;
                    if (tL && eL && x.c > lo && x.c > x.o && cd.hRsi7[bi] > cd.hRsi7[bi - 1] && x.c >= cd.hE200[bi])
                    { dir = 1; sl = x.c - 2.0 * eff; tpM = 1.15; eng = "V6"; }
                    else if (tS && eS && x.c < hi && x.c < x.o && cd.hRsi7[bi] < cd.hRsi7[bi - 1] && x.c <= cd.hE200[bi])
                    { dir = -1; sl = x.c + 2.0 * eff; tpM = 1.15; eng = "V6"; }
                }

                // Engine 2: DC40 (with single-variable ablations)
                if (dir == 0 && !double.IsNaN(cd.hHh40[bi]) && !double.IsNaN(cd.hLl40[bi]))
                {
                    bool dayL = (id == "U2_NO_DAILY_BOTH") ? true : (cd.hDayReady[bi] && cd.hDayBull[bi]);
                    bool dayS = (id == "U1_NO_DAILY_SHORT" || id == "U2_NO_DAILY_BOTH" || id == "U4_FLASH_SHORT_DC20_VOL")
                        ? true : (cd.hDayReady[bi] && cd.hDayBear[bi]);
                    bool vol12 = (id != "U5_DC40_VOL12") || (!double.IsNaN(cd.hVolSma20[bi]) && x.v >= 1.2 * cd.hVolSma20[bi]);
                    bool shortBreak = (id == "U3_SHORT_DC20" || id == "U4_FLASH_SHORT_DC20_VOL")
                        ? (!double.IsNaN(cd.hLl20[bi]) && x.c < cd.hLl20[bi])
                        : (x.c < cd.hLl40[bi]);
                    bool flashVolOk = (id != "U4_FLASH_SHORT_DC20_VOL") || (!double.IsNaN(cd.hVolSma20[bi]) && x.v >= 1.5 * cd.hVolSma20[bi]);

                    if (dayL && vol12 && x.c > cd.hHh40[bi] && x.c > cd.hE200[bi])
                    {
                        dir = 1; sl = x.c - 2.0 * eff; trA = 3.5; eng = "DC40";
                        wfLock = (id == "U9_BOTH_WATERFALL_LOCK");
                    }
                    else if (dayS && vol12 && flashVolOk && shortBreak && x.c < cd.hE200[bi])
                    {
                        dir = -1; sl = x.c + 2.0 * eff; eng = "DC40";
                        trA = (id == "U6_SHORT_TRAIL_30") ? 3.0 : (id == "U7_SHORT_TRAIL_25") ? 2.5 : 3.5;
                        wfLock = (id == "U8_WATERFALL_LOCK" || id == "U9_BOTH_WATERFALL_LOCK");
                    }
                }

                if (dir != 0)
                {
                    lastSig[cd.sym] = bi;
                    pending.Add(new Cand
                    {
                        sym = cd.sym, eng = eng, dir = dir, entryOpenMs = nxt.openMs, entryIdx = bi + 1,
                        entryOpen = nxt.o, sl = sl, atr = eff,
                        score = dir == 1 ? cd.hRs63[bi] : -cd.hRs63[bi],
                        tpMult = tpM, trailAtr = trA, waterfallLock = wfLock
                    });
                }
            }
        }

        double gw = 0, gl = 0; int wins = 0;
        foreach (var t in trades) { if (t.pnl > 0) { wins++; gw += t.pnl; } else gl += -t.pnl; }
        double yrs = (timeline[timeline.Length - 1] - timeline[0]) / (86400000.0 * 365.25);
        double cagr = eq > 0 ? (Math.Pow(eq / 10000.0, 1.0 / yrs) - 1.0) * 100.0 : -100.0;
        double sharpe = 0.0;
        if (dailyEq.Count > 20)
        {
            var rets = new List<double>();
            for (int i = 1; i < dailyEq.Count; i++) if (dailyEq[i - 1].Item2 > 0) rets.Add(dailyEq[i].Item2 / dailyEq[i - 1].Item2 - 1.0);
            double mean = rets.Average();
            double sd = Math.Sqrt(rets.Sum(r => (r - mean) * (r - mean)) / (rets.Count - 1));
            if (sd > 0) sharpe = (mean / sd) * Math.Sqrt(365.0);
        }
        int posY = 0;
        foreach (var y in yearStart.Keys) if (yearEnd[y] > yearStart[y]) posY++;

        var shorts = trades.Where(t => t.dir == -1).ToList();
        var longs = trades.Where(t => t.dir == 1).ToList();
        var sSlice = CalcSlice("Short", shorts);
        var lSlice = CalcSlice("Long", longs);

        var cm = new CaseMetrics
        {
            id = id, name = name, trades = trades.Count, posYears = posY,
            wr = trades.Count > 0 ? Math.Round(100.0 * wins / trades.Count, 1) : 0.0,
            pf = gl > 0 ? Math.Round(gw / gl, 2) : 99.0,
            retPct = Math.Round((eq / 10000.0 - 1.0) * 100.0, 1),
            cagrPct = Math.Round(cagr, 1),
            maxDdPct = Math.Round(maxDd * 100.0, 2),
            calmar = maxDd > 0 ? Math.Round((cagr / 100.0) / maxDd, 2) : 0.0,
            sharpe = Math.Round(sharpe, 2),
            isRetPct = Math.Round((isEnd / 10000.0 - 1.0) * 100.0, 1),
            oosRetPct = (oosInit && oosStart > 0) ? Math.Round((eq / oosStart - 1.0) * 100.0, 1) : 0.0,
            shortWr = sSlice.wr, shortPf = sSlice.pf, shortSumR = sSlice.sumR, longSumR = lSlice.sumR
        };
        return Tuple.Create(cm, trades);
    }

    public static string RunAll(string dataDir)
    {
        LookaheadViolations = 0;
        string[] core6 = { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "SUIUSDT", "LINKUSDT" };
        string[] all10 = { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "SUIUSDT", "LINKUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "AVAXUSDT" };

        var btc1d = AggregateDaily(LoadCsv(Path.Combine(dataDir, "crypto_BTCUSDT_4h.csv")));
        var allCoins = new Dictionary<string, CoinData>();
        foreach (var s in all10) allCoins[s] = BuildCoin(s, Path.Combine(dataDir, "crypto_" + s + "_4h.csv"), btc1d);
        var c6 = core6.Select(s => allCoins[s]).ToList();
        var c10 = all10.Select(s => allCoins[s]).ToList();
        long startMs = (long)(new DateTime(2021, 8, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;

        var cases = new List<Tuple<string, string>>
        {
            Tuple.Create("BASE",                    "基线: V6+ADX25 & DC40 (日线顺势+3.5ATR追踪)"),
            Tuple.Create("U1_NO_DAILY_SHORT",       "U1: DC40空头免等日线死叉 (破LL40+4H EMA200即空)"),
            Tuple.Create("U2_NO_DAILY_BOTH",        "U2: DC40多空均免日线过滤 (仅4H EMA200+DC40)"),
            Tuple.Create("U3_SHORT_DC20",           "U3: 非对称唐奇安 (多DC40 / 空DC20加速破位)"),
            Tuple.Create("U4_FLASH_SHORT_DC20_VOL", "U4: 闪崩放量空 (破LL20+4H EMA200+量>=1.5x)"),
            Tuple.Create("U5_DC40_VOL12",           "U5: DC40多空叠加放量过滤 (量>=1.2x)"),
            Tuple.Create("U6_SHORT_TRAIL_30",       "U6: 空头追踪止损收紧至 3.0xATR"),
            Tuple.Create("U7_SHORT_TRAIL_25",       "U7: 空头追踪止损收紧至 2.5xATR"),
            Tuple.Create("U8_WATERFALL_LOCK",       "U8: 空头瀑布锁盈 (浮盈>=3R后追踪缩至2.0xATR)"),
            Tuple.Create("U9_BOTH_WATERFALL_LOCK",  "U9: 多空瀑布锁盈 (浮盈>=3R后追踪缩至2.0xATR)")
        };

        var c6Std = new List<CaseMetrics>();
        var c6Stress = new List<CaseMetrics>();
        var c10Std = new List<CaseMetrics>();
        var anatomy = new List<SliceStats>();

        foreach (var sp in cases)
        {
            var rStd = RunCase(sp.Item1, sp.Item2, c6, startMs, 3, 0.0005, 0.10, 0.05);
            c6Std.Add(rStd.Item1);
            if (sp.Item1 == "BASE")
            {
                var trs = rStd.Item2;
                anatomy.Add(CalcSlice("全量合并 (多+空)", trs));
                anatomy.Add(CalcSlice("仅做多 (Long)", trs.Where(t => t.dir == 1).ToList()));
                anatomy.Add(CalcSlice("仅做空 (Short)", trs.Where(t => t.dir == -1).ToList()));
                anatomy.Add(CalcSlice("引擎1: V6+ADX25 做多", trs.Where(t => t.eng == "V6" && t.dir == 1).ToList()));
                anatomy.Add(CalcSlice("引擎1: V6+ADX25 做空", trs.Where(t => t.eng == "V6" && t.dir == -1).ToList()));
                anatomy.Add(CalcSlice("引擎2: DC40 突破做多", trs.Where(t => t.eng == "DC40" && t.dir == 1).ToList()));
                anatomy.Add(CalcSlice("引擎2: DC40 破位做空", trs.Where(t => t.eng == "DC40" && t.dir == -1).ToList()));
                anatomy.Add(CalcSlice("工作日开仓 (周一~周五)", trs.Where(t => !t.isWeekendEntry).ToList()));
                anatomy.Add(CalcSlice("周末开仓 (周六~周日)", trs.Where(t => t.isWeekendEntry).ToList()));
            }
            c6Stress.Add(RunCase(sp.Item1, sp.Item2, c6, startMs, 3, 0.0008, 0.15, 0.00).Item1);
            c10Std.Add(RunCase(sp.Item1, sp.Item2, c10, startMs, 4, 0.0005, 0.10, 0.05).Item1);
        }

        var result = new Dictionary<string, object>
        {
            { "lookaheadViolations", LookaheadViolations },
            { "anatomy_base", anatomy },
            { "c6_std", c6Std },
            { "c6_stress", c6Stress },
            { "c10_std", c10Std }
        };
        return new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Serialize(result);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions", "System.Core" -Language CSharp
$json = [CryptoV7ShortUpgradeEngine]::RunAll($DataDir)
Set-Content -Path $OutJson -Value $json -Encoding UTF8

$obj = $json | ConvertFrom-Json
Write-Host "=== LookaheadViolations: $($obj.lookaheadViolations) ==="
Write-Host "`n--- PART A: BASE (CR4H_BLEND_ADX25_DC40) 多空与四象限解剖 ---"
$obj.anatomy_base | Format-Table label, trades, wr, pf, expR, sumR, netPnl -AutoSize
Write-Host "`n--- PART B: C6_STD 迅猛砸盘升级消融 ---"
$obj.c6_std | Format-Table id, trades, wr, pf, retPct, cagrPct, maxDdPct, calmar, sharpe, isRetPct, oosRetPct, shortSumR -AutoSize
Write-Host "`n--- C6_STRESS (0.16% RT + 15%L/0%S) ---"
$obj.c6_stress | Format-Table id, pf, retPct, maxDdPct, calmar, sharpe -AutoSize
Write-Host "`n--- C10_STD (全10币泛化 · 4槽) ---"
$obj.c10_std | Format-Table id, trades, pf, retPct, maxDdPct, calmar, sharpe, posYears -AutoSize
