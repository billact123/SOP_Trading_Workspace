# SOP_Crypto_v7 -> V8 6大结构性方向 / 22项单变量消融实验 (零未来函数 + 实盘止损滑点口径)
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_crypto_v8_ablation.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataDir     = Join-Path $BacktestDir "data\v6_longterm"
$OutJson     = Join-Path $BacktestDir "results_crypto_v8_ablation.json"

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Web.Script.Serialization;

public class CryptoV8AblationEngine
{
    public static int LookaheadViolations = 0;

    public struct Bar
    {
        public long openMs, closeMs;
        public double o, h, l, c, v;
        public int utcKey, year;
        public bool isWeekendUtc;
    }

    public class Cfg
    {
        public string id, name, dirGroup;
        public double volMult = 1.2;
        public bool blockWeekendNew = true;
        public int dcLongLen = 40;
        public int dcShortLen = 40;
        public double trailAtr = 3.5;
        public double riskPct = 0.01;
        public double slAtrMult = 2.0;

        // D1: V6 engine controls
        public bool enableV6 = true;
        public bool enableV6Long = true;
        public double v6TpMult = 1.15;
        public int v6MaxSlots = 99;
        public bool v6VolFilter = false;

        // D2: BTC daily macro filter (0=off, 1=no_counter, 2=strict_align, 3=guard_long_only)
        public int btcMacroMode = 0;

        // D3: min ATR% filter & DC 2R breakeven
        public double minAtrPct = 0.0;
        public double dcBeR = 0.0;

        // D4: slot expansion & same-dir correlation scaling
        public int slotDelta = 0;
        public double corrRiskMult = 1.0; // applied when sameDirCount >= 2
        public int maxSameDirSlots = 99;

        // D5: BTC spot core sweep
        public double coreBtcMaxPct = 0.0;
        public double coreBtcMinAdx = 0.0;

        // D6: DC body ratio & cooldown
        public double dcMinBodyRatio = 0.0;
        public int cooldownBars = 4;
    }

    public class Cand
    {
        public string sym, eng;
        public int dir;
        public long entryOpenMs;
        public double entryOpen, sl, atr, score, tpMult, trailAtr;
    }

    public class TradeRec
    {
        public int dir;
        public long entryMs;
        public double pnl, rMult;
    }

    public class Metrics
    {
        public string id, name, dirGroup;
        public int trades, posYears, clusters;
        public double wr, pf, retPct, cagrPct, maxDdPct, maxUwMonths, calmar, sharpe;
        public double isRetPct, isPf, isDdPct, oosRetPct, oosPf, oosDdPct;
        public double exTop2R, clusterT, clusterP, avgLev, maxLev;
        public Dictionary<string, double> yearlyRet = new Dictionary<string, double>();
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
        public double[] hE200, hAtr14, hBbM, hBbS, hRsi7, hVolSma20;
        public Dictionary<int, double[]> hh = new Dictionary<int, double[]>();
        public Dictionary<int, double[]> ll = new Dictionary<int, double[]>();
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
        var hc = new double[n]; var hhArr = new double[n]; var hlArr = new double[n]; var hv = new double[n];
        for (int i = 0; i < n; i++)
        {
            hc[i] = cd.b4h[i].c; hhArr[i] = cd.b4h[i].h; hlArr[i] = cd.b4h[i].l; hv[i] = cd.b4h[i].v;
            cd.idx4h[cd.b4h[i].openMs] = i;
        }
        cd.hE200 = Ema(hc, 200);
        cd.hAtr14 = Atr(cd.b4h, 14);
        cd.hBbM = Sma(hc, 20);
        cd.hBbS = Stdev(hc, 20);
        cd.hRsi7 = Rsi(hc, 7);
        cd.hVolSma20 = Sma(hv, 20);
        foreach (int len in new[] { 40 })
        {
            cd.hh[len] = HighestPrev(hhArr, len);
            cd.ll[len] = LowestPrev(hlArr, len);
        }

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
        public double entry, initDist, curSl, qty, notional, rDol, tpPrice, trailAtr, peakFav;
    }

    static Metrics RunCfg(Cfg cfg, List<CoinData> coins, CoinData btcCoin, long startMs, int baseMaxSlots, double feeSide, double slSlip, double longFundAnn, double shortFundAnn)
    {
        int maxSlots = baseMaxSlots + cfg.slotDelta;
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
        double sumLev = 0.0, maxLev = 0.0; int levN = 0;

        // D5: BTC spot core sweep state (zero funding, 0.05% feeSide, 5% deadband, rebalanced at start of each new UTC day using prev closed BTC daily state)
        double coreBtcQty = 0.0, coreBtcAvg = 0.0;
        int lastCoreRebalDay = -1;

        long oosStartMs = (long)(new DateTime(2024, 1, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        var yearStart = new Dictionary<int, double>();
        var yearEnd = new Dictionary<int, double>();
        double isEnd = eq, isPeak = eq, isMaxDd = 0.0, oosStart = 0.0, oosPeak = 0.0, oosMaxDd = 0.0;
        bool oosInit = false;

        foreach (long ts in timeline)
        {
            // 0) D5 BTC spot core sweep rebalance at open of first 4H bar of each UTC day (strictly prev closed BTC daily state)
            if (cfg.coreBtcMaxPct > 0.0)
            {
                int bIdx;
                if (btcCoin.idx4h.TryGetValue(ts, out bIdx))
                {
                    var bBar = btcCoin.b4h[bIdx];
                    if (bBar.utcKey != lastCoreRebalDay)
                    {
                        lastCoreRebalDay = bBar.utcKey;
                        double btcOpen = bBar.o;
                        double coreMtm = eq + coreBtcQty * (btcOpen - coreBtcAvg);
                        foreach (var kv in openMap)
                        {
                            var p = kv.Value;
                            var pCd = coins.First(x => x.sym == p.sym);
                            int pBi;
                            if (pCd.idx4h.TryGetValue(ts, out pBi))
                                coreMtm += p.dir == 1 ? p.qty * (pCd.b4h[pBi].o - p.entry) : p.qty * (p.entry - pCd.b4h[pBi].o);
                        }
                        bool btcBull = btcCoin.hDayReady[bIdx] && btcCoin.hDayBull[bIdx];
                        bool adxOk = (cfg.coreBtcMinAdx <= 0.0) || (!double.IsNaN(btcCoin.hDayAdx14[bIdx]) && btcCoin.hDayAdx14[bIdx] >= cfg.coreBtcMinAdx);
                        double satNot = openMap.Values.Sum(p => p.notional);
                        double targetPct = (btcBull && adxOk) ? cfg.coreBtcMaxPct : 0.0;
                        double targetNot = Math.Max(0.0, Math.Min(coreMtm * targetPct, Math.Max(0.0, coreMtm * 2.0 - satNot)));
                        double curCoreNot = coreBtcQty * btcOpen;
                        double diffPct = coreMtm > 0 ? Math.Abs(targetNot - curCoreNot) / coreMtm : 0.0;
                        if (targetNot == 0.0 && coreBtcQty > 0.0)
                        {
                            double gross = coreBtcQty * (btcOpen - coreBtcAvg);
                            double fee = coreBtcQty * btcOpen * feeSide;
                            eq += (gross - fee);
                            coreBtcQty = 0.0; coreBtcAvg = 0.0;
                        }
                        else if (diffPct >= 0.05 && btcOpen > 0.0)
                        {
                            double deltaNot = targetNot - curCoreNot;
                            if (deltaNot > 0.0)
                            {
                                double addQty = deltaNot / btcOpen;
                                double fee = deltaNot * feeSide;
                                eq -= fee;
                                double newQty = coreBtcQty + addQty;
                                coreBtcAvg = (coreBtcQty * coreBtcAvg + addQty * btcOpen) / newQty;
                                coreBtcQty = newQty;
                            }
                            else if (deltaNot < 0.0 && coreBtcQty > 0.0)
                            {
                                double sellQty = Math.Min(coreBtcQty, (-deltaNot) / btcOpen);
                                double gross = sellQty * (btcOpen - coreBtcAvg);
                                double fee = sellQty * btcOpen * feeSide;
                                eq += (gross - fee);
                                coreBtcQty -= sellQty;
                                if (coreBtcQty <= 1e-10) { coreBtcQty = 0.0; coreBtcAvg = 0.0; }
                            }
                        }
                    }
                }
            }

            // 1) Process pending entries at bar open
            if (pending.Count > 0)
            {
                var due = pending.Where(p => p.entryOpenMs == ts).OrderByDescending(p => p.score).ToList();
                pending.RemoveAll(p => p.entryOpenMs <= ts);
                foreach (var cnd in due)
                {
                    if (openMap.ContainsKey(cnd.sym) || openMap.Count >= maxSlots) continue;
                    if (cnd.eng == "V6" && openMap.Values.Count(p => p.eng == "V6") >= cfg.v6MaxSlots) continue;
                    int sameDirCnt = openMap.Values.Count(p => p.dir == cnd.dir);
                    if (sameDirCnt >= cfg.maxSameDirSlots) continue;

                    double dist = cnd.dir == 1 ? (cnd.entryOpen - cnd.sl) : (cnd.sl - cnd.entryOpen);
                    if (dist <= 0.0 || dist < 0.5 * cnd.atr || dist > 5.0 * cnd.atr) continue;

                    double curNot = openMap.Values.Sum(p => p.notional);
                    double coreNot = 0.0;
                    if (coreBtcQty > 0.0)
                    {
                        int bIdx2;
                        if (btcCoin.idx4h.TryGetValue(ts, out bIdx2)) coreNot = coreBtcQty * btcCoin.b4h[bIdx2].o;
                    }
                    double availNot = eq * 2.0 - curNot - coreNot;
                    if (availNot <= 50.0) continue;

                    double effRisk = cfg.riskPct * (sameDirCnt >= 2 ? cfg.corrRiskMult : 1.0);
                    double rDol = eq * effRisk;
                    double qty = rDol / dist;
                    double not = qty * cnd.entryOpen;
                    double cap = Math.Min(eq * 0.50, availNot);
                    if (not > cap) { not = cap; qty = not / cnd.entryOpen; }
                    if (qty <= 0.0 || not < 20.0) continue;
                    double tpPx = cnd.tpMult > 0 ? (cnd.dir == 1 ? cnd.entryOpen + cnd.tpMult * dist : cnd.entryOpen - cnd.tpMult * dist) : 0.0;
                    openMap[cnd.sym] = new OpenPos
                    {
                        sym = cnd.sym, eng = cnd.eng, dir = cnd.dir, entryMs = ts,
                        entry = cnd.entryOpen, initDist = dist, curSl = cnd.sl,
                        qty = qty, notional = not, rDol = qty * dist,
                        tpPrice = tpPx, trailAtr = cnd.trailAtr, peakFav = cnd.entryOpen
                    };
                }
            }

            // 2) Manage open positions
            var toClose = new List<string>();
            foreach (var kv in openMap)
            {
                var pos = kv.Value;
                var cd = coins.First(x => x.sym == pos.sym);
                int bi; if (!cd.idx4h.TryGetValue(ts, out bi)) continue;
                var bar = cd.b4h[bi];
                bool closed = false, isSlExit = false; double exPx = 0.0;

                if (pos.dir == 1)
                {
                    if (bar.o <= pos.curSl) { exPx = bar.o; closed = true; isSlExit = true; }
                    else if (bar.l <= pos.curSl) { exPx = pos.curSl; closed = true; isSlExit = true; }
                    else if (pos.tpPrice > 0.0 && bar.h >= pos.tpPrice) { exPx = bar.o >= pos.tpPrice ? bar.o : pos.tpPrice; closed = true; }
                    else if (pos.trailAtr > 0.0 && !double.IsNaN(cd.hAtr14[bi]))
                    {
                        if (bar.h > pos.peakFav) pos.peakFav = bar.h;
                        double tr = pos.peakFav - pos.trailAtr * cd.hAtr14[bi];
                        if (cfg.dcBeR > 0.0 && (pos.peakFav - pos.entry) >= cfg.dcBeR * pos.initDist && pos.entry > tr)
                            tr = pos.entry;
                        if (tr > pos.curSl) pos.curSl = tr;
                    }
                }
                else
                {
                    if (bar.o >= pos.curSl) { exPx = bar.o; closed = true; isSlExit = true; }
                    else if (bar.h >= pos.curSl) { exPx = pos.curSl; closed = true; isSlExit = true; }
                    else if (pos.tpPrice > 0.0 && bar.l <= pos.tpPrice) { exPx = bar.o <= pos.tpPrice ? bar.o : pos.tpPrice; closed = true; }
                    else if (pos.trailAtr > 0.0 && !double.IsNaN(cd.hAtr14[bi]))
                    {
                        if (bar.l < pos.peakFav) pos.peakFav = bar.l;
                        double tr = pos.peakFav + pos.trailAtr * cd.hAtr14[bi];
                        if (cfg.dcBeR > 0.0 && (pos.entry - pos.peakFav) >= cfg.dcBeR * pos.initDist && pos.entry < tr)
                            tr = pos.entry;
                        if (tr < pos.curSl) pos.curSl = tr;
                    }
                }

                if (closed)
                {
                    if (isSlExit && slSlip > 0.0)
                        exPx = pos.dir == 1 ? exPx * (1.0 - slSlip) : exPx * (1.0 + slSlip);
                    double holdDays = Math.Max(0.1667, (bar.closeMs - pos.entryMs) / 86400000.0);
                    double gross = pos.dir == 1 ? pos.qty * (exPx - pos.entry) : pos.qty * (pos.entry - exPx);
                    double fees = pos.qty * (pos.entry + exPx) * feeSide;
                    double fund = pos.dir == 1 ? (pos.notional * longFundAnn * holdDays / 365.0) : -(pos.notional * shortFundAnn * holdDays / 365.0);
                    double net = gross - fees - fund;
                    eq += net;
                    trades.Add(new TradeRec { dir = pos.dir, entryMs = pos.entryMs, pnl = net, rMult = pos.rDol > 0 ? net / pos.rDol : 0.0 });
                    toClose.Add(pos.sym);
                }
            }
            foreach (var s in toClose) openMap.Remove(s);

            // 3) MTM & Drawdown tracking
            double mtm = eq, totNot = 0.0; int curDayKey = -1, curYear = 0;
            if (coreBtcQty > 0.0)
            {
                int bIdx3;
                if (btcCoin.idx4h.TryGetValue(ts, out bIdx3))
                {
                    double bc = btcCoin.b4h[bIdx3].c;
                    mtm += coreBtcQty * (bc - coreBtcAvg);
                    totNot += coreBtcQty * bc;
                }
            }
            foreach (var cd in coins)
            {
                int bi;
                if (cd.idx4h.TryGetValue(ts, out bi))
                {
                    var b = cd.b4h[bi];
                    if (curDayKey == -1) { curDayKey = b.utcKey; curYear = b.year; }
                    OpenPos p;
                    if (openMap.TryGetValue(cd.sym, out p))
                    {
                        mtm += p.dir == 1 ? p.qty * (b.c - p.entry) : p.qty * (p.entry - b.c);
                        totNot += p.qty * b.c;
                    }
                }
            }
            if (mtm > peakEq) peakEq = mtm;
            double dd = peakEq > 0 ? (peakEq - mtm) / peakEq : 0.0;
            if (dd > maxDd) maxDd = dd;
            double lev = mtm > 0 ? totNot / mtm : 0.0;
            sumLev += lev; levN++; if (lev > maxLev) maxLev = lev;
            if (curDayKey != -1 && curDayKey != lastDayKey) { dailyEq.Add(Tuple.Create(curDayKey, mtm)); lastDayKey = curDayKey; }
            if (curYear > 0) { if (!yearStart.ContainsKey(curYear)) yearStart[curYear] = mtm; yearEnd[curYear] = mtm; }
            if (ts < oosStartMs)
            {
                isEnd = mtm; if (mtm > isPeak) isPeak = mtm;
                double idd = isPeak > 0 ? (isPeak - mtm) / isPeak : 0.0; if (idd > isMaxDd) isMaxDd = idd;
            }
            else
            {
                if (!oosInit) { oosStart = mtm; oosPeak = mtm; oosInit = true; }
                if (mtm > oosPeak) oosPeak = mtm;
                double odd = oosPeak > 0 ? (oosPeak - mtm) / oosPeak : 0.0; if (odd > oosMaxDd) oosMaxDd = odd;
            }

            // 4) Signal generation at bar close (strictly next bar open entry)
            bool btcReady = false, btcBullNow = false, btcBearNow = false;
            int btcBi;
            if (btcCoin.idx4h.TryGetValue(ts, out btcBi))
            {
                btcReady = btcCoin.hDayReady[btcBi];
                btcBullNow = btcCoin.hDayBull[btcBi];
                btcBearNow = btcCoin.hDayBear[btcBi];
            }

            foreach (var cd in coins)
            {
                if (openMap.ContainsKey(cd.sym)) continue;
                int bi; if (!cd.idx4h.TryGetValue(ts, out bi)) continue;
                if (bi < 1 || bi + 1 >= cd.b4h.Length) continue;
                var x = cd.b4h[bi]; var nxt = cd.b4h[bi + 1];
                if (cfg.blockWeekendNew && (x.isWeekendUtc || nxt.isWeekendUtc)) continue;
                int ls; if (lastSig.TryGetValue(cd.sym, out ls) && (bi - ls < cfg.cooldownBars)) continue;
                if (double.IsNaN(cd.hAtr14[bi]) || cd.hAtr14[bi] <= 0.0 || double.IsNaN(cd.hE200[bi])) continue;

                double eff = cd.hAtr14[bi];
                if (cfg.minAtrPct > 0.0 && (eff / x.c * 100.0) < cfg.minAtrPct) continue;

                int dir = 0; double sl = 0, tpM = 0, trA = 0; string eng = "V6";

                // Engine 1: V6 + ADX25
                if (cfg.enableV6 && !double.IsNaN(cd.hBbM[bi]) && !double.IsNaN(cd.hBbS[bi]) && !double.IsNaN(cd.hRsi7[bi]) && !double.IsNaN(cd.hRsi7[bi - 1])
                    && Math.Abs(x.c - x.o) <= 2.2 * eff && (1.8 * cd.hBbS[bi] / eff) >= 1.6
                    && !double.IsNaN(cd.hDayAdx14[bi]) && cd.hDayAdx14[bi] >= 25.0)
                {
                    bool v6VolOk = (!cfg.v6VolFilter) || (!double.IsNaN(cd.hVolSma20[bi]) && x.v >= cfg.volMult * cd.hVolSma20[bi]);
                    if (v6VolOk)
                    {
                        bool tL = !cd.hDayReady[bi] || cd.hDayBull[bi];
                        bool tS = !cd.hDayReady[bi] || cd.hDayBear[bi];
                        double lo = cd.hBbM[bi] - 1.8 * cd.hBbS[bi], hi = cd.hBbM[bi] + 1.8 * cd.hBbS[bi];
                        double lo1 = cd.hBbM[bi - 1] - 1.8 * cd.hBbS[bi - 1], hi1 = cd.hBbM[bi - 1] + 1.8 * cd.hBbS[bi - 1];
                        bool eL = (x.l <= lo || cd.b4h[bi - 1].l <= lo1) && Math.Min(cd.hRsi7[bi], cd.hRsi7[bi - 1]) <= 30.0;
                        bool eS = (x.h >= hi || cd.b4h[bi - 1].h >= hi1) && Math.Max(cd.hRsi7[bi], cd.hRsi7[bi - 1]) >= 70.0;
                        if (cfg.enableV6Long && tL && eL && x.c > lo && x.c > x.o && cd.hRsi7[bi] > cd.hRsi7[bi - 1] && x.c >= cd.hE200[bi])
                        { dir = 1; sl = x.c - cfg.slAtrMult * eff; tpM = cfg.v6TpMult; eng = "V6"; }
                        else if (tS && eS && x.c < hi && x.c < x.o && cd.hRsi7[bi] < cd.hRsi7[bi - 1] && x.c <= cd.hE200[bi])
                        { dir = -1; sl = x.c + cfg.slAtrMult * eff; tpM = cfg.v6TpMult; eng = "V6"; }
                    }
                }

                // Engine 2: DC Breakout
                var hhArr = cd.hh[cfg.dcLongLen];
                var llArr = cd.ll[cfg.dcShortLen];
                if (dir == 0 && !double.IsNaN(hhArr[bi]) && !double.IsNaN(llArr[bi]))
                {
                    bool volOk = (cfg.volMult <= 0.0) || (!double.IsNaN(cd.hVolSma20[bi]) && x.v >= cfg.volMult * cd.hVolSma20[bi]);
                    bool bodyOk = true;
                    if (cfg.dcMinBodyRatio > 0.0)
                    {
                        double rng = x.h - x.l;
                        bodyOk = rng > 0.0 && (Math.Abs(x.c - x.o) / rng) >= cfg.dcMinBodyRatio;
                    }
                    bool tL = cd.hDayReady[bi] && cd.hDayBull[bi];
                    bool tS = cd.hDayReady[bi] && cd.hDayBear[bi];
                    if (volOk && bodyOk && tL && x.c > hhArr[bi] && x.c > cd.hE200[bi])
                    { dir = 1; sl = x.c - cfg.slAtrMult * eff; trA = cfg.trailAtr; eng = "DC"; }
                    else if (volOk && bodyOk && tS && x.c < llArr[bi] && x.c < cd.hE200[bi])
                    { dir = -1; sl = x.c + cfg.slAtrMult * eff; trA = cfg.trailAtr; eng = "DC"; }
                }

                // D2: BTC daily macro filter
                if (dir != 0 && cfg.btcMacroMode > 0 && btcReady)
                {
                    if (cfg.btcMacroMode == 1)
                    {
                        if (dir == 1 && btcBearNow) dir = 0;
                        if (dir == -1 && btcBullNow) dir = 0;
                    }
                    else if (cfg.btcMacroMode == 2)
                    {
                        if (dir == 1 && !btcBullNow) dir = 0;
                        if (dir == -1 && !btcBearNow) dir = 0;
                    }
                    else if (cfg.btcMacroMode == 3)
                    {
                        if (dir == 1 && btcBearNow) dir = 0;
                    }
                }

                if (dir != 0)
                {
                    lastSig[cd.sym] = bi;
                    pending.Add(new Cand
                    {
                        sym = cd.sym, eng = eng, dir = dir, entryOpenMs = nxt.openMs,
                        entryOpen = nxt.o, sl = sl, atr = eff,
                        score = dir == 1 ? cd.hRs63[bi] : -cd.hRs63[bi],
                        tpMult = tpM, trailAtr = trA
                    });
                }
            }
        }

        // Final equity includes unrealized core BTC if any at end
        double finalEq = eq;
        if (coreBtcQty > 0.0 && btcCoin.b4h.Length > 0)
            finalEq += coreBtcQty * (btcCoin.b4h[btcCoin.b4h.Length - 1].c - coreBtcAvg);

        var m = new Metrics { id = cfg.id, name = cfg.name, dirGroup = cfg.dirGroup, trades = trades.Count };
        double gw = 0, gl = 0, isGw = 0, isGl = 0, oosGw = 0, oosGl = 0; int wins = 0;
        foreach (var t in trades)
        {
            if (t.pnl > 0) { wins++; gw += t.pnl; } else gl += -t.pnl;
            if (t.entryMs < oosStartMs) { if (t.pnl > 0) isGw += t.pnl; else isGl += -t.pnl; }
            else { if (t.pnl > 0) oosGw += t.pnl; else oosGl += -t.pnl; }
        }
        double yrs = (timeline[timeline.Length - 1] - timeline[0]) / (86400000.0 * 365.25);
        m.wr = trades.Count > 0 ? Math.Round(100.0 * wins / trades.Count, 1) : 0.0;
        m.pf = gl > 0 ? Math.Round(gw / gl, 2) : 99.0;
        m.retPct = Math.Round((finalEq / 10000.0 - 1.0) * 100.0, 1);
        m.cagrPct = finalEq > 0 ? Math.Round((Math.Pow(finalEq / 10000.0, 1.0 / yrs) - 1.0) * 100.0, 1) : -100.0;
        m.maxDdPct = Math.Round(maxDd * 100.0, 2);
        m.calmar = maxDd > 0 ? Math.Round((m.cagrPct / 100.0) / maxDd, 2) : 0.0;
        m.avgLev = levN > 0 ? Math.Round(sumLev / levN, 2) : 0.0;
        m.maxLev = Math.Round(maxLev, 2);

        // Max underwater duration in months
        if (dailyEq.Count > 1)
        {
            double dPeak = dailyEq[0].Item2;
            int peakIdx = 0, maxUwDays = 0;
            for (int i = 1; i < dailyEq.Count; i++)
            {
                if (dailyEq[i].Item2 >= dPeak)
                {
                    dPeak = dailyEq[i].Item2;
                    peakIdx = i;
                }
                else
                {
                    int uw = i - peakIdx;
                    if (uw > maxUwDays) maxUwDays = uw;
                }
            }
            m.maxUwMonths = Math.Round(maxUwDays / 30.4375, 1);
        }

        if (dailyEq.Count > 20)
        {
            var rets = new List<double>();
            for (int i = 1; i < dailyEq.Count; i++) if (dailyEq[i - 1].Item2 > 0) rets.Add(dailyEq[i].Item2 / dailyEq[i - 1].Item2 - 1.0);
            double mean = rets.Average();
            double sd = Math.Sqrt(rets.Sum(r => (r - mean) * (r - mean)) / (rets.Count - 1));
            if (sd > 0) m.sharpe = Math.Round((mean / sd) * Math.Sqrt(365.0), 2);
        }

        int posY = 0;
        foreach (int y in yearStart.Keys.OrderBy(k => k))
        {
            double yr = yearStart[y] > 0 ? (yearEnd[y] / yearStart[y] - 1.0) * 100.0 : 0.0;
            m.yearlyRet[y.ToString()] = Math.Round(yr, 1);
            if (yr > 0) posY++;
        }
        m.posYears = posY;
        m.isRetPct = Math.Round((isEnd / 10000.0 - 1.0) * 100.0, 1);
        m.isPf = isGl > 0 ? Math.Round(isGw / isGl, 2) : 99.0;
        m.isDdPct = Math.Round(isMaxDd * 100.0, 2);
        m.oosRetPct = (oosInit && oosStart > 0) ? Math.Round((finalEq / oosStart - 1.0) * 100.0, 1) : 0.0;
        m.oosPf = oosGl > 0 ? Math.Round(oosGw / oosGl, 2) : 99.0;
        m.oosDdPct = Math.Round(oosMaxDd * 100.0, 2);

        var sortedR = trades.Select(t => t.rMult).OrderByDescending(r => r).ToList();
        m.exTop2R = Math.Round(sortedR.Count > 2 ? sortedR.Skip(2).Sum() : 0.0, 1);

        var clMap = new Dictionary<long, double>();
        foreach (var t in trades)
        {
            long b = t.entryMs / (3L * 86400000L);
            if (!clMap.ContainsKey(b)) clMap[b] = 0.0;
            clMap[b] += t.rMult;
        }
        m.clusters = clMap.Count;
        if (clMap.Count >= 5)
        {
            var vals = clMap.Values.ToList();
            double cm = vals.Average();
            double csd = Math.Sqrt(vals.Sum(v => (v - cm) * (v - cm)) / (vals.Count - 1));
            double ts0 = csd > 0 ? cm / (csd / Math.Sqrt(vals.Count)) : 0.0;
            m.clusterT = Math.Round(ts0, 2);
            m.clusterP = Math.Round(NormSf(ts0), 4);
        }
        return m;
    }

    public static string RunAll(string dataDir)
    {
        LookaheadViolations = 0;
        string[] core6 = { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "SUIUSDT", "LINKUSDT" };
        string[] all10 = { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "SUIUSDT", "LINKUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "AVAXUSDT" };

        var btc1d = AggregateDaily(LoadCsv(Path.Combine(dataDir, "crypto_BTCUSDT_4h.csv")));
        var allCoins = new Dictionary<string, CoinData>();
        foreach (var s in all10) allCoins[s] = BuildCoin(s, Path.Combine(dataDir, "crypto_" + s + "_4h.csv"), btc1d);
        var btcCoin = allCoins["BTCUSDT"];
        var c6 = core6.Select(s => allCoins[s]).ToList();
        var c10 = all10.Select(s => allCoins[s]).ToList();
        long startMs = (long)(new DateTime(2021, 8, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;

        var baseCfg = new Cfg { id = "V7_BASE", name = "基线: V7_VOL12_NOWKND", dirGroup = "0_基线" };
        var gate0 = RunCfg(baseCfg, c6, btcCoin, startMs, 3, 0.0005, 0.0, 0.10, 0.05);

        var cands = new List<Cfg>
        {
            baseCfg,
            // D1: V6 engine upgrade
            new Cfg { id="D1_NO_V6",         name="D1: 纯DC40单引擎(关闭V6)",              dirGroup="D1_引擎1提质", enableV6=false },
            new Cfg { id="D1_NO_V6_LONG",    name="D1: 关闭V6做多腿(保留V6空+DC40)",        dirGroup="D1_引擎1提质", enableV6Long=false },
            new Cfg { id="D1_V6_TP15",       name="D1: V6止盈放宽 1.15R->1.50R",           dirGroup="D1_引擎1提质", v6TpMult=1.50 },
            new Cfg { id="D1_V6_TP18",       name="D1: V6止盈放宽 1.15R->1.80R",           dirGroup="D1_引擎1提质", v6TpMult=1.80 },
            new Cfg { id="D1_V6_CAP1",       name="D1: V6最多占1槽(防挤占DC40)",            dirGroup="D1_引擎1提质", v6MaxSlots=1 },

            // D2: BTC daily macro filter
            new Cfg { id="D2_BTC_NO_COUNTER",   name="D2: 禁逆BTC日线趋势开仓",            dirGroup="D2_BTC宏观盾", btcMacroMode=1 },
            new Cfg { id="D2_BTC_STRICT_ALIGN", name="D2: 严格顺BTC日线同向",              dirGroup="D2_BTC宏观盾", btcMacroMode=2 },
            new Cfg { id="D2_BTC_GUARD_LONG",   name="D2: 仅BTC日线空头禁山寨做多",         dirGroup="D2_BTC宏观盾", btcMacroMode=3 },

            // D3: Wide SL / Low-vol filter / 2R BE
            new Cfg { id="D3_SL_25ATR",      name="D3: 初始止损放宽 2.0->2.5xATR",         dirGroup="D3_抗滑点止损", slAtrMult=2.5 },
            new Cfg { id="D3_SL_30ATR",      name="D3: 初始止损放宽 2.0->3.0xATR",         dirGroup="D3_抗滑点止损", slAtrMult=3.0 },
            new Cfg { id="D3_MIN_ATR_10",    name="D3: 最低波动率 4H ATR/C>=1.0%",         dirGroup="D3_抗滑点止损", minAtrPct=1.0 },
            new Cfg { id="D3_MIN_ATR_12",    name="D3: 最低波动率 4H ATR/C>=1.2%",         dirGroup="D3_抗滑点止损", minAtrPct=1.2 },
            new Cfg { id="D3_DC_BE_2R",      name="D3: DC40浮盈>=2R止损抬保本",             dirGroup="D3_抗滑点止损", dcBeR=2.0 },

            // D4: Slot expansion + correlation risk decay
            new Cfg { id="D4_SLOTS_4",        name="D4: 槽位扩容 +1槽 (C6:4槽/C10:5槽)",    dirGroup="D4_槽位与相关性", slotDelta=1 },
            new Cfg { id="D4_SLOTS_4_CORR70", name="D4: 扩容+1槽 & 同向>=2槽降风险0.7x",    dirGroup="D4_槽位与相关性", slotDelta=1, corrRiskMult=0.70 },
            new Cfg { id="D4_SLOTS_4_CORR50", name="D4: 扩容+1槽 & 同向>=2槽降风险0.5x",    dirGroup="D4_槽位与相关性", slotDelta=1, corrRiskMult=0.50 },
            new Cfg { id="D4_SLOTS_5_DIRCAP3",name="D4: 扩容+2槽 & 单方向上限3槽",          dirGroup="D4_槽位与相关性", slotDelta=2, maxSameDirSlots=3 },

            // D5: BTC spot core sweep
            new Cfg { id="D5_CORE_BTC_25",     name="D5: BTC现货核卫扫入(上限25%)",        dirGroup="D5_BTC现货核卫", coreBtcMaxPct=0.25 },
            new Cfg { id="D5_CORE_BTC_40",     name="D5: BTC现货核卫扫入(上限40%)",        dirGroup="D5_BTC现货核卫", coreBtcMaxPct=0.40 },
            new Cfg { id="D5_CORE_BTC_50_ADX", name="D5: BTC现货核卫(上限50%+日ADX>=20)",  dirGroup="D5_BTC现货核卫", coreBtcMaxPct=0.50, coreBtcMinAdx=20.0 },

            // D6: Entry quality & cooldown
            new Cfg { id="D6_DC_BODY40",     name="D6: DC40突破K线实心度>=40%",            dirGroup="D6_突破质量", dcMinBodyRatio=0.40 },
            new Cfg { id="D6_COOLDOWN_6",    name="D6: 同币冷却期 4->6根4H(24h)",          dirGroup="D6_突破质量", cooldownBars=6 },
            new Cfg { id="D6_V6_VOL12",      name="D6: V6同步叠加放量>=1.2x",              dirGroup="D6_突破质量", v6VolFilter=true }
        };

        var c6Real = new List<Metrics>();
        var c6Ext  = new List<Metrics>();
        var c10Real = new List<Metrics>();
        foreach (var c in cands)
        {
            c6Real.Add(RunCfg(c, c6, btcCoin, startMs, 3, 0.0005, 0.0020, 0.10, 0.05));
            c6Ext.Add(RunCfg(c, c6, btcCoin, startMs, 3, 0.0005, 0.0050, 0.10, 0.05));
            c10Real.Add(RunCfg(c, c10, btcCoin, startMs, 4, 0.0005, 0.0020, 0.10, 0.05));
        }

        var res = new Dictionary<string, object>
        {
            { "lookaheadViolations", LookaheadViolations },
            { "gate0_v7_std", gate0 },
            { "c6_real", c6Real },
            { "c6_extreme", c6Ext },
            { "c10_real", c10Real }
        };
        return new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Serialize(res);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions", "System.Core" -Language CSharp
$json = [CryptoV8AblationEngine]::RunAll($DataDir)
Set-Content -Path $OutJson -Value $json -Encoding UTF8

$obj = $json | ConvertFrom-Json
$g0 = $obj.gate0_v7_std
Write-Host "=== LookaheadViolations: $($obj.lookaheadViolations) ==="
Write-Host "=== GATE 0 (V7_BASE 0% Slip): trades=$($g0.trades), ret=$($g0.retPct)%, dd=$($g0.maxDdPct)%, pf=$($g0.pf), sharpe=$($g0.sharpe), uw=$($g0.maxUwMonths)m ==="
Write-Host "`n--- C6_REAL (Core 6, 0.20% SL Slip + 0.10% RT + 10%L/-5%S) ---"
$obj.c6_real | Format-Table id, trades, wr, pf, retPct, cagrPct, maxDdPct, maxUwMonths, calmar, sharpe, isRetPct, oosRetPct, avgLev, clusterP -AutoSize
Write-Host "`n--- C6_EXTREME (Core 6, 0.50% SL Slip) ---"
$obj.c6_extreme | Format-Table id, pf, retPct, maxDdPct, calmar, sharpe -AutoSize
Write-Host "`n--- C10_REAL (All 10, 0.20% SL Slip) ---"
$obj.c10_real | Format-Table id, trades, pf, retPct, maxDdPct, maxUwMonths, calmar, sharpe, isRetPct, oosRetPct -AutoSize
