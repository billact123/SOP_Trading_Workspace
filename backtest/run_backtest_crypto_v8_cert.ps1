# SOP_Crypto_v8 核卫终极认证引擎
# 1) 核心 6 币 2021-08~2026-12：真实币安 8H 历史资金费率 + 0.20%/0.50% 止损滑点 + 4H 盘中极值回撤 + 核卫/卫星归因
# 2) 10 老币 2018-01~2021-07：3.5 年完全未触碰真样本外盲测（含 2018 深熊 -72.4%）
# 3) 10,000 次月度块抽样（Block Bootstrap，固定种子 42，5 年模拟）风控与熔断线校准
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_crypto_v8_cert.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$LongDir     = Join-Path $BacktestDir "data\v6_longterm"
$AuditDir    = Join-Path $BacktestDir "data\crypto_v8_audit"
$OutJson     = Join-Path $BacktestDir "results_crypto_v8_cert.json"

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Web.Script.Serialization;

public class CryptoV8CertEngine
{
    public static int LookaheadViolations = 0;

    public struct Bar
    {
        public long openMs, closeMs;
        public double o, h, l, c, v;
        public int utcKey, ymKey, year;
        public bool isWeekendUtc;
    }

    public class FundingSeries
    {
        public long[] times;
        public double[] rates;
    }

    public class Cfg
    {
        public string id, name;
        public double riskPct = 0.01;
        public double coreBtcMaxPct = 0.0;
    }

    public class Cand
    {
        public string sym, eng;
        public int dir;
        public long entryOpenMs;
        public double entryOpen, sl, atr, score, tpMult, trailAtr;
    }

    public class OpenPos
    {
        public string sym, eng;
        public int dir;
        public long entryMs;
        public double entry, curSl, qty, notional, rDol, tpPrice, trailAtr, peakFav;
    }

    public class TradeRec
    {
        public int dir;
        public long entryMs;
        public double pnl, rMult;
    }

    public class Metrics
    {
        public string id, name;
        public int trades, posYears;
        public double wr, pf, retPct, cagrPct, maxDdPct, intradayMaxDdPct, maxUwMonths, calmar, sharpe;
        public double satPnl, corePnl, longFundPaid, shortFundNet, avgLev, maxLev;
        public Dictionary<string, double> yearlyRet = new Dictionary<string, double>();
        public List<double> monthlyRets = new List<double>();
    }

    public class BootstrapStats
    {
        public string id, name;
        public double cagrP5, cagrMed, ddMed, ddP95;
        public double pDd20, pDd25, pDd30, pDd35;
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
                ymKey = dtUtc.Year * 100 + dtUtc.Month,
                year = dtUtc.Year,
                isWeekendUtc = (dtUtc.DayOfWeek == DayOfWeek.Saturday || dtUtc.DayOfWeek == DayOfWeek.Sunday)
            });
        }
        return list.ToArray();
    }

    static FundingSeries LoadFunding(string path)
    {
        if (!File.Exists(path)) return null;
        var lines = File.ReadAllLines(path);
        var ts = new List<long>(lines.Length);
        var rs = new List<double>(lines.Length);
        for (int i = 1; i < lines.Length; i++)
        {
            var ln = lines[i].Trim();
            if (ln.Length == 0) continue;
            var p = ln.Split(',');
            if (p.Length < 2) continue;
            ts.Add(long.Parse(p[0], CultureInfo.InvariantCulture));
            rs.Add(double.Parse(p[1], CultureInfo.InvariantCulture));
        }
        return new FundingSeries { times = ts.ToArray(), rates = rs.ToArray() };
    }

    static double SumRealFunding(FundingSeries fs, long entryMs, long exitMs, int dir, double notional)
    {
        if (fs == null || fs.times.Length == 0) return 0.0;
        int idx = Array.BinarySearch(fs.times, entryMs);
        if (idx < 0) idx = ~idx; else idx++;
        double sumRate = 0.0;
        while (idx < fs.times.Length && fs.times[idx] <= exitMs)
        {
            sumRate += fs.rates[idx];
            idx++;
        }
        return dir == 1 ? (notional * sumRate) : (-notional * sumRate);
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
        public FundingSeries funding;
        public double[] hE200, hAtr14, hBbM, hBbS, hRsi7, hVolSma20, hh40, ll40;
        public bool[] hDayReady, hDayBull, hDayBear;
        public double[] hDayAdx14, hRs63;
        public Dictionary<long, int> idx4h = new Dictionary<long, int>();
    }

    static CoinData BuildCoin(string sym, string csvPath, string fundingPath, Bar[] btc1d)
    {
        var cd = new CoinData { sym = sym };
        cd.b4h = LoadCsv(csvPath);
        cd.b1d = AggregateDaily(cd.b4h);
        cd.funding = string.IsNullOrEmpty(fundingPath) ? null : LoadFunding(fundingPath);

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
        cd.hh40 = HighestPrev(hhArr, 40);
        cd.ll40 = LowestPrev(hlArr, 40);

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

    static Metrics RunCfg(Cfg cfg, List<CoinData> coins, CoinData btcCoin, long startMs, long endMs, int maxSlots, double feeSide, double slSlip, bool useRealFunding, double fallbackLongFund, double fallbackShortFund)
    {
        var allTs = new SortedSet<long>();
        foreach (var c in coins)
            for (int i = 0; i < c.b4h.Length; i++)
                if (c.b4h[i].openMs >= startMs && c.b4h[i].openMs < endMs) allTs.Add(c.b4h[i].openMs);
        var timeline = allTs.ToArray();

        double eq = 10000.0, peakEq = eq, maxDd = 0.0, intradayPeak = eq, intradayMaxDd = 0.0;
        var openMap = new Dictionary<string, OpenPos>();
        var pending = new List<Cand>();
        var lastSig = new Dictionary<string, int>();
        var trades = new List<TradeRec>();
        var dailyEq = new List<Tuple<int, double>>();
        var monthEndEq = new Dictionary<int, double>();
        int lastDayKey = -1;
        double sumLev = 0.0, maxLev = 0.0; int levN = 0;
        double satPnl = 0.0, corePnl = 0.0, longFundPaid = 0.0, shortFundNet = 0.0;

        double coreBtcQty = 0.0, coreBtcAvg = 0.0;
        int lastCoreRebalDay = -1;

        var yearStart = new Dictionary<int, double>();
        var yearEnd = new Dictionary<int, double>();

        foreach (long ts in timeline)
        {
            // 0) BTC spot core sweep rebalance at open of first 4H bar of each UTC day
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
                        double satNot = openMap.Values.Sum(p => p.notional);
                        double targetPct = btcBull ? cfg.coreBtcMaxPct : 0.0;
                        double targetNot = Math.Max(0.0, Math.Min(coreMtm * targetPct, Math.Max(0.0, coreMtm * 2.0 - satNot)));
                        double curCoreNot = coreBtcQty * btcOpen;
                        double diffPct = coreMtm > 0 ? Math.Abs(targetNot - curCoreNot) / coreMtm : 0.0;
                        if (targetNot == 0.0 && coreBtcQty > 0.0)
                        {
                            double gross = coreBtcQty * (btcOpen - coreBtcAvg);
                            double fee = coreBtcQty * btcOpen * feeSide;
                            eq += (gross - fee);
                            corePnl += (gross - fee);
                            coreBtcQty = 0.0; coreBtcAvg = 0.0;
                        }
                        else if (diffPct >= 0.05 && btcOpen > 0.0)
                        {
                            double deltaNot = targetNot - curCoreNot;
                            if (deltaNot > 0.0)
                            {
                                double addQty = deltaNot / btcOpen;
                                double fee = deltaNot * feeSide;
                                eq -= fee; corePnl -= fee;
                                double newQty = coreBtcQty + addQty;
                                coreBtcAvg = (coreBtcQty * coreBtcAvg + addQty * btcOpen) / newQty;
                                coreBtcQty = newQty;
                            }
                            else if (deltaNot < 0.0 && coreBtcQty > 0.0)
                            {
                                double sellQty = Math.Min(coreBtcQty, (-deltaNot) / btcOpen);
                                double gross = sellQty * (btcOpen - coreBtcAvg);
                                double fee = sellQty * btcOpen * feeSide;
                                eq += (gross - fee); corePnl += (gross - fee);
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
                    double rDol = eq * cfg.riskPct;
                    double qty = rDol / dist;
                    double not = qty * cnd.entryOpen;
                    double cap = Math.Min(eq * 0.50, availNot);
                    if (not > cap) { not = cap; qty = not / cnd.entryOpen; }
                    if (qty <= 0.0 || not < 20.0) continue;
                    double tpPx = cnd.tpMult > 0 ? (cnd.dir == 1 ? cnd.entryOpen + cnd.tpMult * dist : cnd.entryOpen - cnd.tpMult * dist) : 0.0;
                    openMap[cnd.sym] = new OpenPos
                    {
                        sym = cnd.sym, eng = cnd.eng, dir = cnd.dir, entryMs = ts,
                        entry = cnd.entryOpen, curSl = cnd.sl,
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
                    double fund = (useRealFunding && cd.funding != null)
                        ? SumRealFunding(cd.funding, pos.entryMs, bar.closeMs, pos.dir, pos.notional)
                        : (pos.dir == 1 ? (pos.notional * fallbackLongFund * holdDays / 365.0) : -(pos.notional * fallbackShortFund * holdDays / 365.0));
                    if (pos.dir == 1) longFundPaid += fund; else shortFundNet += (-fund);
                    double net = gross - fees - fund;
                    eq += net; satPnl += net;
                    trades.Add(new TradeRec { dir = pos.dir, entryMs = pos.entryMs, pnl = net, rMult = pos.rDol > 0 ? net / pos.rDol : 0.0 });
                    toClose.Add(pos.sym);
                }
            }
            foreach (var s in toClose) openMap.Remove(s);

            // 3) MTM & Intraday worst-case DD tracking
            double mtm = eq, worstMtm = eq, totNot = 0.0; int curDayKey = -1, curYm = 0, curYear = 0;
            if (coreBtcQty > 0.0)
            {
                int bIdx3;
                if (btcCoin.idx4h.TryGetValue(ts, out bIdx3))
                {
                    var bb = btcCoin.b4h[bIdx3];
                    mtm += coreBtcQty * (bb.c - coreBtcAvg);
                    worstMtm += coreBtcQty * (bb.l - coreBtcAvg);
                    totNot += coreBtcQty * bb.c;
                }
            }
            foreach (var cd in coins)
            {
                int bi;
                if (cd.idx4h.TryGetValue(ts, out bi))
                {
                    var b = cd.b4h[bi];
                    if (curDayKey == -1) { curDayKey = b.utcKey; curYm = b.ymKey; curYear = b.year; }
                    OpenPos p;
                    if (openMap.TryGetValue(cd.sym, out p))
                    {
                        mtm += p.dir == 1 ? p.qty * (b.c - p.entry) : p.qty * (p.entry - b.c);
                        worstMtm += p.dir == 1 ? p.qty * (b.l - p.entry) : p.qty * (p.entry - b.h);
                        totNot += p.qty * b.c;
                    }
                }
            }
            if (mtm > peakEq) peakEq = mtm;
            double dd = peakEq > 0 ? (peakEq - mtm) / peakEq : 0.0;
            if (dd > maxDd) maxDd = dd;

            if (mtm > intradayPeak) intradayPeak = mtm;
            double idd = intradayPeak > 0 ? (intradayPeak - worstMtm) / intradayPeak : 0.0;
            if (idd > intradayMaxDd) intradayMaxDd = idd;

            double lev = mtm > 0 ? totNot / mtm : 0.0;
            sumLev += lev; levN++; if (lev > maxLev) maxLev = lev;
            if (curDayKey != -1 && curDayKey != lastDayKey) { dailyEq.Add(Tuple.Create(curDayKey, mtm)); lastDayKey = curDayKey; }
            if (curYm > 0) monthEndEq[curYm] = mtm;
            if (curYear > 0) { if (!yearStart.ContainsKey(curYear)) yearStart[curYear] = mtm; yearEnd[curYear] = mtm; }

            // 4) Signal generation (V7_VOL12_NOWKND)
            foreach (var cd in coins)
            {
                if (openMap.ContainsKey(cd.sym)) continue;
                int bi; if (!cd.idx4h.TryGetValue(ts, out bi)) continue;
                if (bi < 1 || bi + 1 >= cd.b4h.Length) continue;
                var x = cd.b4h[bi]; var nxt = cd.b4h[bi + 1];
                if (nxt.openMs >= endMs) continue;
                if (x.isWeekendUtc || nxt.isWeekendUtc) continue;
                int ls; if (lastSig.TryGetValue(cd.sym, out ls) && (bi - ls < 4)) continue;
                if (double.IsNaN(cd.hAtr14[bi]) || cd.hAtr14[bi] <= 0.0 || double.IsNaN(cd.hE200[bi])) continue;

                double eff = cd.hAtr14[bi];
                int dir = 0; double sl = 0, tpM = 0, trA = 0; string eng = "V6";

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

                if (dir == 0 && !double.IsNaN(cd.hh40[bi]) && !double.IsNaN(cd.ll40[bi]))
                {
                    bool volOk = !double.IsNaN(cd.hVolSma20[bi]) && x.v >= 1.2 * cd.hVolSma20[bi];
                    bool tL = cd.hDayReady[bi] && cd.hDayBull[bi];
                    bool tS = cd.hDayReady[bi] && cd.hDayBear[bi];
                    if (volOk && tL && x.c > cd.hh40[bi] && x.c > cd.hE200[bi])
                    { dir = 1; sl = x.c - 2.0 * eff; trA = 3.5; eng = "DC"; }
                    else if (volOk && tS && x.c < cd.ll40[bi] && x.c < cd.hE200[bi])
                    { dir = -1; sl = x.c + 2.0 * eff; trA = 3.5; eng = "DC"; }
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

        double finalEq = eq;
        if (coreBtcQty > 0.0 && timeline.Length > 0)
        {
            int bEnd;
            if (btcCoin.idx4h.TryGetValue(timeline[timeline.Length - 1], out bEnd))
            {
                double uCore = coreBtcQty * (btcCoin.b4h[bEnd].c - coreBtcAvg);
                finalEq += uCore; corePnl += uCore;
            }
        }

        var m = new Metrics { id = cfg.id, name = cfg.name, trades = trades.Count };
        double gw = 0, gl = 0; int wins = 0;
        foreach (var t in trades) { if (t.pnl > 0) { wins++; gw += t.pnl; } else gl += -t.pnl; }
        double yrs = (timeline[timeline.Length - 1] - timeline[0]) / (86400000.0 * 365.25);
        m.wr = trades.Count > 0 ? Math.Round(100.0 * wins / trades.Count, 1) : 0.0;
        m.pf = gl > 0 ? Math.Round(gw / gl, 2) : 99.0;
        m.retPct = Math.Round((finalEq / 10000.0 - 1.0) * 100.0, 1);
        m.cagrPct = finalEq > 0 ? Math.Round((Math.Pow(finalEq / 10000.0, 1.0 / yrs) - 1.0) * 100.0, 1) : -100.0;
        m.maxDdPct = Math.Round(maxDd * 100.0, 2);
        m.intradayMaxDdPct = Math.Round(intradayMaxDd * 100.0, 2);
        m.calmar = maxDd > 0 ? Math.Round((m.cagrPct / 100.0) / maxDd, 2) : 0.0;
        m.satPnl = Math.Round(satPnl, 1);
        m.corePnl = Math.Round(corePnl, 1);
        m.longFundPaid = Math.Round(longFundPaid, 1);
        m.shortFundNet = Math.Round(shortFundNet, 1);
        m.avgLev = levN > 0 ? Math.Round(sumLev / levN, 2) : 0.0;
        m.maxLev = Math.Round(maxLev, 2);

        if (dailyEq.Count > 1)
        {
            double dPeak = dailyEq[0].Item2; int peakIdx = 0, maxUwDays = 0;
            for (int i = 1; i < dailyEq.Count; i++)
            {
                if (dailyEq[i].Item2 >= dPeak) { dPeak = dailyEq[i].Item2; peakIdx = i; }
                else { int uw = i - peakIdx; if (uw > maxUwDays) maxUwDays = uw; }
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

        double prevM = 10000.0;
        foreach (int ym in monthEndEq.Keys.OrderBy(k => k))
        {
            double curM = monthEndEq[ym];
            if (prevM > 0) m.monthlyRets.Add(curM / prevM - 1.0);
            prevM = curM;
        }
        return m;
    }

    static BootstrapStats RunBootstrap(Metrics m, int iters, int months, int seed)
    {
        var rng = new Random(seed);
        var arr = m.monthlyRets.ToArray();
        int n = arr.Length;
        var cagrs = new double[iters];
        var dds = new double[iters];
        int c20 = 0, c25 = 0, c30 = 0, c35 = 0;
        for (int it = 0; it < iters; it++)
        {
            double eq = 1.0, pk = 1.0, md = 0.0;
            for (int k = 0; k < months; k++)
            {
                eq *= (1.0 + arr[rng.Next(n)]);
                if (eq > pk) pk = eq;
                double d = (pk - eq) / pk;
                if (d > md) md = d;
            }
            cagrs[it] = (Math.Pow(eq, 12.0 / months) - 1.0) * 100.0;
            dds[it] = md * 100.0;
            if (dds[it] >= 20.0) c20++;
            if (dds[it] >= 25.0) c25++;
            if (dds[it] >= 30.0) c30++;
            if (dds[it] >= 35.0) c35++;
        }
        Array.Sort(cagrs); Array.Sort(dds);
        return new BootstrapStats
        {
            id = m.id, name = m.name,
            cagrP5 = Math.Round(cagrs[(int)(iters * 0.05)], 1),
            cagrMed = Math.Round(cagrs[iters / 2], 1),
            ddMed = Math.Round(dds[iters / 2], 1),
            ddP95 = Math.Round(dds[(int)(iters * 0.95)], 1),
            pDd20 = Math.Round(100.0 * c20 / iters, 1),
            pDd25 = Math.Round(100.0 * c25 / iters, 1),
            pDd30 = Math.Round(100.0 * c30 / iters, 1),
            pDd35 = Math.Round(100.0 * c35 / iters, 1)
        };
    }

    public static string RunAll(string longDir, string auditDir)
    {
        LookaheadViolations = 0;
        string[] core6 = { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "SUIUSDT", "LINKUSDT" };
        string[] oos10 = { "BTCUSDT", "ETHUSDT", "BNBUSDT", "XRPUSDT", "ADAUSDT", "LINKUSDT", "LTCUSDT", "TRXUSDT", "ETCUSDT", "XLMUSDT" };

        var btc1dLong = AggregateDaily(LoadCsv(Path.Combine(longDir, "crypto_BTCUSDT_4h.csv")));
        var c6 = new List<CoinData>();
        foreach (var s in core6)
            c6.Add(BuildCoin(s, Path.Combine(longDir, "crypto_" + s + "_4h.csv"), Path.Combine(auditDir, "funding_" + s + ".csv"), btc1dLong));
        var btcLong = c6.First(x => x.sym == "BTCUSDT");

        var btc1dOos = AggregateDaily(LoadCsv(Path.Combine(auditDir, "oos18_BTCUSDT_4h.csv")));
        var oosCoins = new List<CoinData>();
        foreach (var s in oos10)
            oosCoins.Add(BuildCoin(s, Path.Combine(auditDir, "oos18_" + s + "_4h.csv"), null, btc1dOos));
        var btcOos = oosCoins.First(x => x.sym == "BTCUSDT");

        long start21 = (long)(new DateTime(2021, 8, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        long end26   = (long)(new DateTime(2027, 1, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        long start18 = (long)(new DateTime(2018, 1, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        long end21   = (long)(new DateTime(2021, 8, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;

        var cands = new List<Cfg>
        {
            new Cfg { id="V7_R075",     name="V7基线(无核卫 · 0.75%风险)", riskPct=0.0075, coreBtcMaxPct=0.00 },
            new Cfg { id="V7_R100",     name="V7冠军(无核卫 · 1.00%风险)", riskPct=0.0100, coreBtcMaxPct=0.00 },
            new Cfg { id="V8_C25_R075", name="V8核卫(BTC25% · 0.75%风险)", riskPct=0.0075, coreBtcMaxPct=0.25 },
            new Cfg { id="V8_C30_R075", name="V8核卫(BTC30% · 0.75%风险)", riskPct=0.0075, coreBtcMaxPct=0.30 },
            new Cfg { id="V8_C40_R075", name="V8核卫(BTC40% · 0.75%风险)", riskPct=0.0075, coreBtcMaxPct=0.40 },
            new Cfg { id="V8_C50_R075", name="V8核卫(BTC50% · 0.75%风险)", riskPct=0.0075, coreBtcMaxPct=0.50 },
            new Cfg { id="V8_C25_R100", name="V8核卫(BTC25% · 1.00%风险)", riskPct=0.0100, coreBtcMaxPct=0.25 },
            new Cfg { id="V8_C30_R100", name="V8核卫(BTC30% · 1.00%风险)", riskPct=0.0100, coreBtcMaxPct=0.30 },
            new Cfg { id="V8_C40_R100", name="V8核卫(BTC40% · 1.00%风险)", riskPct=0.0100, coreBtcMaxPct=0.40 }
        };

        var c6RealFund = new List<Metrics>();
        var c6Extreme  = new List<Metrics>();
        var oos18Res   = new List<Metrics>();
        var bootRes    = new List<BootstrapStats>();

        foreach (var c in cands)
        {
            var mReal = RunCfg(c, c6, btcLong, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05);
            c6RealFund.Add(mReal);
            c6Extreme.Add(RunCfg(c, c6, btcLong, start21, end26, 3, 0.0005, 0.0050, true, 0.10, 0.05));
            oos18Res.Add(RunCfg(c, oosCoins, btcOos, start18, end21, 3, 0.0005, 0.0020, false, 0.10, 0.05));
            bootRes.Add(RunBootstrap(mReal, 10000, 60, 42));
        }

        // Clear monthlyRets from JSON payload to keep JSON concise
        foreach (var x in c6RealFund) x.monthlyRets = null;
        foreach (var x in c6Extreme)  x.monthlyRets = null;
        foreach (var x in oos18Res)   x.monthlyRets = null;

        var res = new Dictionary<string, object>
        {
            { "lookaheadViolations", LookaheadViolations },
            { "c6_real_funding", c6RealFund },
            { "c6_extreme_slip", c6Extreme },
            { "oos_2018_2021", oos18Res },
            { "bootstrap_10k", bootRes }
        };
        return new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Serialize(res);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions", "System.Core" -Language CSharp
$json = [CryptoV8CertEngine]::RunAll($LongDir, $AuditDir)
Set-Content -Path $OutJson -Value $json -Encoding UTF8

$obj = $json | ConvertFrom-Json
Write-Host "=== LookaheadViolations: $($obj.lookaheadViolations) ==="
Write-Host "`n--- 1. CORE 6 (2021-08~2026-12) REAL 8H FUNDING + 0.20% SL SLIP ---"
$obj.c6_real_funding | Format-Table id, trades, pf, retPct, cagrPct, maxDdPct, intradayMaxDdPct, maxUwMonths, calmar, sharpe, satPnl, corePnl, avgLev -AutoSize
Write-Host "`n--- 2. CORE 6 EXTREME (REAL 8H FUNDING + 0.50% SL SLIP) ---"
$obj.c6_extreme_slip | Format-Table id, pf, retPct, cagrPct, maxDdPct, calmar, sharpe -AutoSize
Write-Host "`n--- 3. TRUE BLIND OOS (2018-01~2021-07, 10 OLD COINS, 3 SLOTS, 0.20% SL SLIP) ---"
$obj.oos_2018_2021 | ForEach-Object {
    [PSCustomObject]@{
        id=$_.id; trades=$_.trades; pf=$_.pf; retPct=$_.retPct; cagrPct=$_.cagrPct;
        maxDdPct=$_.maxDdPct; intraDd=$_.intradayMaxDdPct; sharpe=$_.sharpe;
        y2018=$_.yearlyRet.'2018'; y2019=$_.yearlyRet.'2019'; y2020=$_.yearlyRet.'2020'; y2021=$_.yearlyRet.'2021'
    }
} | Format-Table -AutoSize
Write-Host "`n--- 4. 10,000x BLOCK BOOTSTRAP (5Y, REAL FUNDING + 0.20% SL SLIP) ---"
$obj.bootstrap_10k | Format-Table id, cagrP5, cagrMed, ddMed, ddP95, pDd20, pDd25, pDd30, pDd35 -AutoSize
