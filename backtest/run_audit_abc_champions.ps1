# 独立洁净室取证审计引擎：B_TR70_R075 / A4_R075 / A4_R100
# 绝不修改既有数据、脚本或报告；仅输出审计取证 JSON：backtest/results_audit_abc_champions.json
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_audit_abc_champions.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$LongDir     = Join-Path $BacktestDir "data\v6_longterm"
$AuditDir    = Join-Path $BacktestDir "data\crypto_v8_audit"
$Gold1dPath  = Join-Path $BacktestDir "data\us_v2_expand\gold_XAUUSDT_1d.csv"
$OrigJson    = Join-Path $BacktestDir "results_crypto_abc_pk.json"
$OutJson     = Join-Path $BacktestDir "results_audit_abc_champions.json"

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Web.Script.Serialization;

public class IndependentAbcAuditEngine
{
    public struct Bar
    {
        public long openMs, closeMs;
        public double o, h, l, c, v;
        public int utcKey, ymKey, year, hourUtc;
        public bool isWeekendUtc;
    }

    public class FundingSeries
    {
        public long[] times;
        public double[] rates;
    }

    public class GoldDailySeries
    {
        public Bar[] bars;
        public bool[] bull;
        public Dictionary<int, int> byKey = new Dictionary<int, int>();
    }

    public class AuditCfg
    {
        public string id, label;
        public double riskPct = 0.01;
        public double idleApr = 0.0;
        public string coreAsset = "";       // "" | "GOLD"
        public double coreMaxPct = 0.0;
        public bool coreTrendSwitch = true;

        // Audit toggles
        public double entrySlip = 0.0;
        public double coreFeeSide = 0.0005;
        public double coreSlip = 0.0;
        public bool strictCausalGold1d = false;
        public bool fundingJitterFix = false;
        public bool satSizeUseMtm = false;
        public bool cash1xTrimCore = false; // B1: total notional <= 1.0x, trim PAXG on sat entry
        public double pmCollateralHaircut = 1.0; // B2: e.g. 0.85 for PAXG PM collateral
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
        public string sym;
        public int dir;
        public long entryMs, exitMs;
        public double entry, exit, qty, pnl, rMult;
    }

    public class RunResult
    {
        public string id, label;
        public int trades;
        public double wr, pf, retPct, cagrPct, maxDdPct, intradayMaxDdPct, maxUwMonths, calmar, sharpe;
        public double satPnl, corePnl, interestPnl, avgLev, maxLev;
        public double avgSatNotPct, maxSatNotPct;
        public double dd312Pct, dd519Pct;
        // Dual-wallet telemetry (assuming Spot holds PAXG, Futures holds remaining cash)
        public double futWalletLevAvg, futWalletLevP95, futWalletLevMax, minFutWalletPct;
        public int barsFutLevGt3, barsFutLevGt5, barsFutLiq;
        public Dictionary<string, double> yearlyRetOrig = new Dictionary<string, double>();
        public Dictionary<string, double> yearlyRetContinuous = new Dictionary<string, double>();
        public List<TradeRec> tradeList;
        public List<Tuple<int, double>> dailyEq;
        public Dictionary<int, List<double>> dailyRetsByMonth;
        public List<double> monthlyRets;
    }

    public class CoinData
    {
        public string sym;
        public Bar[] b4h, b1d;
        public FundingSeries funding;
        public double[] hE200, hAtr14, hBbM, hBbS, hRsi7, hVolSma20, hh40, ll40;
        public bool[] hDayReady, hDayBull, hDayBear;
        public double[] hDayAdx14, hRs63;
        public Dictionary<long, int> idx4h = new Dictionary<long, int>();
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

    static Bar[] LoadCsv(string path, long truncateAfterMs, bool skipZeroVolMaint)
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
            if (truncateAfterMs > 0 && om >= truncateAfterMs) continue;
            double v = double.Parse(p[6], CultureInfo.InvariantCulture);
            if (skipZeroVolMaint && (cm <= om || v <= 0.0)) continue;
            DateTime dtUtc = epoch.AddMilliseconds(om);
            list.Add(new Bar
            {
                openMs = om, closeMs = cm,
                o = double.Parse(p[2], CultureInfo.InvariantCulture),
                h = double.Parse(p[3], CultureInfo.InvariantCulture),
                l = double.Parse(p[4], CultureInfo.InvariantCulture),
                c = double.Parse(p[5], CultureInfo.InvariantCulture),
                v = v,
                utcKey = dtUtc.Year * 10000 + dtUtc.Month * 100 + dtUtc.Day,
                ymKey = dtUtc.Year * 100 + dtUtc.Month,
                year = dtUtc.Year,
                hourUtc = dtUtc.Hour,
                isWeekendUtc = (dtUtc.DayOfWeek == DayOfWeek.Saturday || dtUtc.DayOfWeek == DayOfWeek.Sunday)
            });
        }
        return list.ToArray();
    }

    static FundingSeries LoadFunding(string path, long truncateAfterMs)
    {
        if (string.IsNullOrEmpty(path) || !File.Exists(path)) return null;
        var lines = File.ReadAllLines(path);
        var ts = new List<long>(lines.Length);
        var rs = new List<double>(lines.Length);
        for (int i = 1; i < lines.Length; i++)
        {
            var ln = lines[i].Trim();
            if (ln.Length == 0) continue;
            var p = ln.Split(',');
            if (p.Length < 2) continue;
            long t = long.Parse(p[0], CultureInfo.InvariantCulture);
            if (truncateAfterMs > 0 && t >= truncateAfterMs) continue;
            ts.Add(t);
            rs.Add(double.Parse(p[1], CultureInfo.InvariantCulture));
        }
        return new FundingSeries { times = ts.ToArray(), rates = rs.ToArray() };
    }

    static double SumRealFunding(FundingSeries fs, long entryMs, long exitMs, int dir, double notional, bool jitterFix)
    {
        if (fs == null || fs.times.Length == 0) return 0.0;
        long startKey = jitterFix ? (entryMs + 60000L) : entryMs;
        int idx = Array.BinarySearch(fs.times, startKey);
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

    static GoldDailySeries BuildGoldDaily(string path)
    {
        var gs = new GoldDailySeries();
        gs.bars = LoadCsv(path, 0, false);
        int m = gs.bars.Length;
        var dc = new double[m];
        for (int i = 0; i < m; i++) { dc[i] = gs.bars[i].c; gs.byKey[gs.bars[i].utcKey] = i; }
        var e10 = Ema(dc, 10);
        var e34 = Ema(dc, 34);
        gs.bull = new bool[m];
        for (int i = 0; i < m; i++)
            gs.bull[i] = !double.IsNaN(e10[i]) && !double.IsNaN(e34[i]) && dc[i] > e34[i] && e10[i] > e34[i];
        return gs;
    }

    static CoinData BuildCoin(string sym, string csvPath, string fundingPath, Bar[] btc1d, long truncateAfterMs, bool skipZeroVolMaint)
    {
        var cd = new CoinData { sym = sym };
        cd.b4h = LoadCsv(csvPath, truncateAfterMs, skipZeroVolMaint);
        cd.b1d = AggregateDaily(cd.b4h);
        cd.funding = LoadFunding(fundingPath, truncateAfterMs);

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

    static RunResult RunCfg(
        AuditCfg cfg, List<CoinData> coins, CoinData btcCoin, CoinData paxg4h, GoldDailySeries gold1d,
        long startMs, long endMs, int maxSlots, double feeSide, double slSlip,
        bool useRealFunding, double fallbackLongFund, double fallbackShortFund)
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
        var dailyRetsByMonth = new Dictionary<int, List<double>>();
        var monthEndEq = new Dictionary<int, double>();
        int lastDayKey = -1, lastIdleDay = -1, lastCoreRebalDay = -1;
        double sumLev = 0.0, maxLev = 0.0, sumSatNotPct = 0.0, maxSatNotPct = 0.0; int levN = 0;
        double satPnl = 0.0, corePnl = 0.0, interestPnl = 0.0;

        // Dual wallet telemetry
        var futLevs = new List<double>();
        double minFutPct = 1.0;
        int barsFutGt3 = 0, barsFutGt5 = 0, barsFutLiq = 0;

        double coreQty = 0.0, coreAvg = 0.0;
        double lastKnownGoldPx = 0.0;
        int gPrevPtr = -1;

        var yearStartOrig = new Dictionary<int, double>();
        var yearEndOrig = new Dictionary<int, double>();
        double pk312 = 0.0, dd312 = 0.0, pk519 = 0.0, dd519 = 0.0;

        foreach (long ts in timeline)
        {
            int curBarDayKey = -1, curBarHourUtc = 0;
            int btcIdxNow = -1;
            if (btcCoin.idx4h.TryGetValue(ts, out btcIdxNow))
            {
                curBarDayKey = btcCoin.b4h[btcIdxNow].utcKey;
                curBarHourUtc = btcCoin.b4h[btcIdxNow].hourUtc;
            }

            if (gold1d != null && curBarDayKey > 0)
            {
                while (gPrevPtr + 1 < gold1d.bars.Length && gold1d.bars[gPrevPtr + 1].utcKey < curBarDayKey) gPrevPtr++;
                if (gPrevPtr >= 0) lastKnownGoldPx = gold1d.bars[gPrevPtr].c;
            }

            // A) Daily idle cash interest
            if (cfg.idleApr > 0.0 && curBarDayKey > 0 && curBarDayKey != lastIdleDay)
            {
                lastIdleDay = curBarDayKey;
                double satNotNow = openMap.Values.Sum(p => p.notional);
                double idleCash = Math.Max(0.0, eq - satNotNow);
                double dailyInt = idleCash * (cfg.idleApr / 365.0);
                eq += dailyInt;
                interestPnl += dailyInt;
            }

            // B) Core spot daily rebalance
            if (cfg.coreMaxPct > 0.0 && cfg.coreAsset == "GOLD" && curBarDayKey > 0 && curBarDayKey != lastCoreRebalDay)
            {
                lastCoreRebalDay = curBarDayKey;
                bool canTradeCore = false, coreSignalOn = false;
                double coreExecPx = 0.0;

                if (paxg4h != null)
                {
                    int pIdx;
                    if (paxg4h.idx4h.TryGetValue(ts, out pIdx))
                    {
                        canTradeCore = true;
                        coreExecPx = paxg4h.b4h[pIdx].o;
                        lastKnownGoldPx = coreExecPx;
                        coreSignalOn = (!cfg.coreTrendSwitch) || (paxg4h.hDayReady[pIdx] && paxg4h.hDayBull[pIdx]);
                    }
                }
                else if (gold1d != null)
                {
                    int todayGIdx;
                    if (gold1d.byKey.TryGetValue(curBarDayKey, out todayGIdx) && gPrevPtr >= 0)
                    {
                        canTradeCore = true;
                        // Strict causal fix: at 00:00 UTC, today's NYSE GLD open (13:30 UTC) is in the future -> use T-1 close
                        coreExecPx = cfg.strictCausalGold1d ? gold1d.bars[gPrevPtr].c : gold1d.bars[todayGIdx].o;
                        lastKnownGoldPx = coreExecPx;
                        coreSignalOn = (!cfg.coreTrendSwitch) || gold1d.bull[gPrevPtr];
                    }
                }

                if (canTradeCore && coreExecPx > 0.0)
                {
                    double coreMtm = eq + coreQty * (coreExecPx - coreAvg);
                    foreach (var kv in openMap)
                    {
                        var p = kv.Value;
                        var pCd = coins.First(x => x.sym == p.sym);
                        int pBi;
                        if (pCd.idx4h.TryGetValue(ts, out pBi))
                            coreMtm += p.dir == 1 ? p.qty * (pCd.b4h[pBi].o - p.entry) : p.qty * (p.entry - pCd.b4h[pBi].o);
                    }
                    double satNot = openMap.Values.Sum(p => p.notional);
                    double rawTargetNot = coreSignalOn ? (coreMtm * cfg.coreMaxPct) : 0.0;
                    double capMult = cfg.cash1xTrimCore ? 1.0 : 2.0;
                    double targetNot = Math.Max(0.0, Math.Min(rawTargetNot, Math.Max(0.0, coreMtm * capMult - satNot)));
                    double curCoreNot = coreQty * coreExecPx;
                    double diffPct = coreMtm > 0 ? Math.Abs(targetNot - curCoreNot) / coreMtm : 0.0;

                    if (targetNot == 0.0 && coreQty > 0.0)
                    {
                        double fillPx = coreExecPx * (1.0 - cfg.coreSlip);
                        double gross = coreQty * (fillPx - coreAvg);
                        double fee = coreQty * fillPx * cfg.coreFeeSide;
                        eq += (gross - fee); corePnl += (gross - fee);
                        coreQty = 0.0; coreAvg = 0.0;
                    }
                    else if (diffPct >= 0.05)
                    {
                        double deltaNot = targetNot - curCoreNot;
                        if (deltaNot > 0.0)
                        {
                            double fillPx = coreExecPx * (1.0 + cfg.coreSlip);
                            double addQty = deltaNot / fillPx;
                            double fee = deltaNot * cfg.coreFeeSide;
                            eq -= fee; corePnl -= fee;
                            double newQty = coreQty + addQty;
                            coreAvg = (coreQty * coreAvg + addQty * fillPx) / newQty;
                            coreQty = newQty;
                        }
                        else if (deltaNot < 0.0 && coreQty > 0.0)
                        {
                            double fillPx = coreExecPx * (1.0 - cfg.coreSlip);
                            double sellQty = Math.Min(coreQty, (-deltaNot) / fillPx);
                            double gross = sellQty * (fillPx - coreAvg);
                            double fee = sellQty * fillPx * cfg.coreFeeSide;
                            eq += (gross - fee); corePnl += (gross - fee);
                            coreQty -= sellQty;
                            if (coreQty <= 1e-10) { coreQty = 0.0; coreAvg = 0.0; }
                        }
                    }
                }
            }

            // 1) Pending satellite entries at bar open
            if (pending.Count > 0)
            {
                var due = pending.Where(p => p.entryOpenMs == ts).OrderByDescending(p => p.score).ToList();
                pending.RemoveAll(p => p.entryOpenMs <= ts);
                foreach (var cnd in due)
                {
                    if (openMap.ContainsKey(cnd.sym) || openMap.Count >= maxSlots) continue;
                    double execEntry = cfg.entrySlip > 0.0
                        ? (cnd.dir == 1 ? cnd.entryOpen * (1.0 + cfg.entrySlip) : cnd.entryOpen * (1.0 - cfg.entrySlip))
                        : cnd.entryOpen;
                    double dist = cnd.dir == 1 ? (execEntry - cnd.sl) : (cnd.sl - execEntry);
                    if (dist <= 0.0 || dist < 0.5 * cnd.atr || dist > 5.0 * cnd.atr) continue;

                    double curNot = openMap.Values.Sum(p => p.notional);
                    double coreNot = 0.0, goldPxNow = 0.0;
                    if (coreQty > 0.0 && cfg.coreAsset == "GOLD")
                    {
                        int pIdx2;
                        if (paxg4h != null && paxg4h.idx4h.TryGetValue(ts, out pIdx2)) goldPxNow = paxg4h.b4h[pIdx2].o;
                        else goldPxNow = lastKnownGoldPx;
                        coreNot = coreQty * goldPxNow;
                    }

                    double baseEq = eq;
                    if (cfg.satSizeUseMtm)
                    {
                        double liveMtm = eq + (coreQty > 0.0 ? coreQty * (goldPxNow - coreAvg) : 0.0);
                        foreach (var kv in openMap)
                        {
                            var p = kv.Value;
                            var pCd = coins.First(x => x.sym == p.sym);
                            int pBi;
                            if (pCd.idx4h.TryGetValue(ts, out pBi))
                                liveMtm += p.dir == 1 ? p.qty * (pCd.b4h[pBi].o - p.entry) : p.qty * (p.entry - pCd.b4h[pBi].o);
                        }
                        baseEq = liveMtm;
                    }

                    double rDol = baseEq * cfg.riskPct;
                    double qty = rDol / dist;
                    double not = qty * execEntry;

                    if (cfg.cash1xTrimCore)
                    {
                        // B1: strict 1.0x total exposure; if cash short, trim PAXG spot first
                        double maxSingle = baseEq * 0.50;
                        if (not > maxSingle) { not = maxSingle; qty = not / execEntry; }
                        double availTotal = baseEq * 1.0 - curNot;
                        if (availTotal <= 50.0) continue;
                        if (not > availTotal) { not = availTotal; qty = not / execEntry; }
                        double cashNeeded = curNot + not + coreNot - baseEq * 1.0;
                        if (cashNeeded > 0.0 && coreQty > 0.0 && goldPxNow > 0.0)
                        {
                            double fillPx = goldPxNow * (1.0 - cfg.coreSlip);
                            double sellQty = Math.Min(coreQty, cashNeeded / fillPx);
                            double gross = sellQty * (fillPx - coreAvg);
                            double fee = sellQty * fillPx * cfg.coreFeeSide;
                            eq += (gross - fee); corePnl += (gross - fee);
                            coreQty -= sellQty;
                            if (coreQty <= 1e-10) { coreQty = 0.0; coreAvg = 0.0; }
                            coreNot = coreQty * goldPxNow;
                        }
                    }
                    else
                    {
                        // Standard / Portfolio Margin haircut
                        double effCollateral = baseEq - coreNot * (1.0 - cfg.pmCollateralHaircut);
                        double availNot = effCollateral * 2.0 - curNot - coreNot;
                        if (availNot <= 50.0) continue;
                        double cap = Math.Min(baseEq * 0.50, availNot);
                        if (not > cap) { not = cap; qty = not / execEntry; }
                    }

                    if (qty <= 0.0 || not < 20.0) continue;
                    double tpPx = cnd.tpMult > 0 ? (cnd.dir == 1 ? execEntry + cnd.tpMult * dist : execEntry - cnd.tpMult * dist) : 0.0;
                    openMap[cnd.sym] = new OpenPos
                    {
                        sym = cnd.sym, eng = cnd.eng, dir = cnd.dir, entryMs = ts,
                        entry = execEntry, curSl = cnd.sl,
                        qty = qty, notional = not, rDol = qty * dist,
                        tpPrice = tpPx, trailAtr = cnd.trailAtr, peakFav = execEntry
                    };
                }
            }

            // 2) Manage open satellite positions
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
                        ? SumRealFunding(cd.funding, pos.entryMs, bar.closeMs, pos.dir, pos.notional, cfg.fundingJitterFix)
                        : (pos.dir == 1 ? (pos.notional * fallbackLongFund * holdDays / 365.0) : -(pos.notional * fallbackShortFund * holdDays / 365.0));
                    double net = gross - fees - fund;
                    eq += net; satPnl += net;
                    trades.Add(new TradeRec { sym = pos.sym, dir = pos.dir, entryMs = pos.entryMs, exitMs = bar.closeMs, entry = pos.entry, exit = exPx, qty = pos.qty, pnl = net, rMult = pos.rDol > 0 ? net / pos.rDol : 0.0 });
                    toClose.Add(pos.sym);
                }
            }
            foreach (var s in toClose) openMap.Remove(s);

            // 3) MTM, Intraday DD, and Dual-Wallet Telemetry
            double mtm = eq, worstMtm = eq, totNot = 0.0, satNotMtm = 0.0, coreValNow = 0.0;
            int curDayKey = -1, curYm = 0, curYear = 0;

            if (coreQty > 0.0 && cfg.coreAsset == "GOLD")
            {
                int pIdx3;
                if (paxg4h != null && paxg4h.idx4h.TryGetValue(ts, out pIdx3))
                {
                    var gb = paxg4h.b4h[pIdx3];
                    mtm += coreQty * (gb.c - coreAvg);
                    worstMtm += coreQty * (gb.l - coreAvg);
                    coreValNow = coreQty * gb.c;
                    totNot += coreValNow;
                    lastKnownGoldPx = gb.c;
                }
                else if (gold1d != null)
                {
                    int gIdx;
                    if (!cfg.strictCausalGold1d && gold1d.byKey.TryGetValue(curBarDayKey, out gIdx))
                    {
                        var gb = gold1d.bars[gIdx];
                        mtm += coreQty * (gb.c - coreAvg);
                        worstMtm += coreQty * (gb.l - coreAvg);
                        coreValNow = coreQty * gb.c;
                        totNot += coreValNow;
                        lastKnownGoldPx = gb.c;
                    }
                    else if (cfg.strictCausalGold1d && curBarHourUtc >= 20 && gold1d.byKey.TryGetValue(curBarDayKey, out gIdx))
                    {
                        var gb = gold1d.bars[gIdx];
                        mtm += coreQty * (gb.c - coreAvg);
                        worstMtm += coreQty * (gb.l - coreAvg);
                        coreValNow = coreQty * gb.c;
                        totNot += coreValNow;
                        lastKnownGoldPx = gb.c;
                    }
                    else if (lastKnownGoldPx > 0.0)
                    {
                        mtm += coreQty * (lastKnownGoldPx - coreAvg);
                        worstMtm += coreQty * (lastKnownGoldPx - coreAvg);
                        coreValNow = coreQty * lastKnownGoldPx;
                        totNot += coreValNow;
                    }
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
                        double sn = p.qty * b.c;
                        satNotMtm += sn;
                        totNot += sn;
                    }
                }
            }

            if (mtm > peakEq) peakEq = mtm;
            double dd = peakEq > 0 ? (peakEq - mtm) / peakEq : 0.0;
            if (dd > maxDd) maxDd = dd;

            if (mtm > intradayPeak) intradayPeak = mtm;
            double idd = intradayPeak > 0 ? (intradayPeak - worstMtm) / intradayPeak : 0.0;
            if (idd > intradayMaxDd) intradayMaxDd = idd;

            if (curDayKey >= 20200215 && curDayKey <= 20200415)
            {
                if (mtm > pk312) pk312 = mtm;
                double d = pk312 > 0 ? (pk312 - mtm) / pk312 : 0.0;
                if (d > dd312) dd312 = d;
            }
            if (curDayKey >= 20210501 && curDayKey <= 20210630)
            {
                if (mtm > pk519) pk519 = mtm;
                double d = pk519 > 0 ? (pk519 - mtm) / pk519 : 0.0;
                if (d > dd519) dd519 = d;
            }

            double lev = mtm > 0 ? totNot / mtm : 0.0;
            double snPct = mtm > 0 ? satNotMtm / mtm : 0.0;
            sumLev += lev; sumSatNotPct += snPct; levN++;
            if (lev > maxLev) maxLev = lev;
            if (snPct > maxSatNotPct) maxSatNotPct = snPct;

            // Dual-wallet telemetry (isolated Spot + Futures)
            double futWalletEq = mtm - coreValNow;
            double futPct = mtm > 0 ? futWalletEq / mtm : 0.0;
            if (futPct < minFutPct) minFutPct = futPct;
            if (futWalletEq <= 0.0 && satNotMtm > 0.0) barsFutLiq++;
            double fLev = (futWalletEq > 0.0 && satNotMtm > 0.0) ? (satNotMtm / futWalletEq) : 0.0;
            if (satNotMtm > 0.0)
            {
                futLevs.Add(fLev);
                if (fLev > 3.0) barsFutGt3++;
                if (fLev > 5.0) barsFutGt5++;
            }

            if (curDayKey != -1 && curDayKey != lastDayKey)
            {
                if (dailyEq.Count > 0)
                {
                    double prevD = dailyEq[dailyEq.Count - 1].Item2;
                    if (prevD > 0.0)
                    {
                        if (!dailyRetsByMonth.ContainsKey(curYm)) dailyRetsByMonth[curYm] = new List<double>();
                        dailyRetsByMonth[curYm].Add(mtm / prevD - 1.0);
                    }
                }
                dailyEq.Add(Tuple.Create(curDayKey, mtm));
                lastDayKey = curDayKey;
            }
            if (curYm > 0) monthEndEq[curYm] = mtm;
            if (curYear > 0) { if (!yearStartOrig.ContainsKey(curYear)) yearStartOrig[curYear] = mtm; yearEndOrig[curYear] = mtm; }

            // 4) Satellite signal generation (frozen V7_VOL12_NOWKND)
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
        if (coreQty > 0.0 && timeline.Length > 0 && cfg.coreAsset == "GOLD")
        {
            long lastTs = timeline[timeline.Length - 1];
            int pEnd;
            double endPx = (paxg4h != null && paxg4h.idx4h.TryGetValue(lastTs, out pEnd)) ? paxg4h.b4h[pEnd].c : lastKnownGoldPx;
            if (endPx > 0.0) { double u = coreQty * (endPx - coreAvg); finalEq += u; corePnl += u; }
        }

        var r = new RunResult
        {
            id = cfg.id, label = cfg.label, trades = trades.Count,
            tradeList = trades, dailyEq = dailyEq, dailyRetsByMonth = dailyRetsByMonth,
            monthlyRets = new List<double>()
        };
        double gw = 0, gl = 0; int wins = 0;
        foreach (var t in trades) { if (t.pnl > 0) { wins++; gw += t.pnl; } else gl += -t.pnl; }
        double yrs = (timeline[timeline.Length - 1] - timeline[0]) / (86400000.0 * 365.25);
        r.wr = trades.Count > 0 ? Math.Round(100.0 * wins / trades.Count, 1) : 0.0;
        r.pf = gl > 0 ? Math.Round(gw / gl, 2) : 99.0;
        r.retPct = Math.Round((finalEq / 10000.0 - 1.0) * 100.0, 1);
        r.cagrPct = finalEq > 0 ? Math.Round((Math.Pow(finalEq / 10000.0, 1.0 / yrs) - 1.0) * 100.0, 1) : -100.0;
        r.maxDdPct = Math.Round(maxDd * 100.0, 2);
        r.intradayMaxDdPct = Math.Round(intradayMaxDd * 100.0, 2);
        r.dd312Pct = Math.Round(dd312 * 100.0, 2);
        r.dd519Pct = Math.Round(dd519 * 100.0, 2);
        r.calmar = maxDd > 0 ? Math.Round((r.cagrPct / 100.0) / maxDd, 2) : 0.0;
        r.satPnl = Math.Round(satPnl, 1);
        r.corePnl = Math.Round(corePnl, 1);
        r.interestPnl = Math.Round(interestPnl, 1);
        r.avgLev = levN > 0 ? Math.Round(sumLev / levN, 2) : 0.0;
        r.maxLev = Math.Round(maxLev, 2);
        r.avgSatNotPct = levN > 0 ? Math.Round(100.0 * sumSatNotPct / levN, 1) : 0.0;
        r.maxSatNotPct = Math.Round(100.0 * maxSatNotPct, 1);

        if (futLevs.Count > 0)
        {
            futLevs.Sort();
            r.futWalletLevAvg = Math.Round(futLevs.Average(), 2);
            r.futWalletLevP95 = Math.Round(futLevs[(int)(futLevs.Count * 0.95)], 2);
            r.futWalletLevMax = Math.Round(futLevs[futLevs.Count - 1], 2);
        }
        r.minFutWalletPct = Math.Round(minFutPct * 100.0, 1);
        r.barsFutLevGt3 = barsFutGt3;
        r.barsFutLevGt5 = barsFutGt5;
        r.barsFutLiq = barsFutLiq;

        if (dailyEq.Count > 1)
        {
            double dPeak = dailyEq[0].Item2; int peakIdx = 0, maxUwDays = 0;
            for (int i = 1; i < dailyEq.Count; i++)
            {
                if (dailyEq[i].Item2 >= dPeak) { dPeak = dailyEq[i].Item2; peakIdx = i; }
                else { int uw = i - peakIdx; if (uw > maxUwDays) maxUwDays = uw; }
            }
            r.maxUwMonths = Math.Round(maxUwDays / 30.4375, 1);
        }
        if (dailyEq.Count > 20)
        {
            var rets = new List<double>();
            for (int i = 1; i < dailyEq.Count; i++) if (dailyEq[i - 1].Item2 > 0) rets.Add(dailyEq[i].Item2 / dailyEq[i - 1].Item2 - 1.0);
            double mean = rets.Average();
            double sd = Math.Sqrt(rets.Sum(x => (x - mean) * (x - mean)) / (rets.Count - 1));
            if (sd > 0) r.sharpe = Math.Round((mean / sd) * Math.Sqrt(365.0), 2);
        }

        double prevYearEnd = 10000.0;
        foreach (int y in yearStartOrig.Keys.OrderBy(k => k))
        {
            double yrOrig = yearStartOrig[y] > 0 ? (yearEndOrig[y] / yearStartOrig[y] - 1.0) * 100.0 : 0.0;
            double yrCont = prevYearEnd > 0 ? (yearEndOrig[y] / prevYearEnd - 1.0) * 100.0 : 0.0;
            r.yearlyRetOrig[y.ToString()] = Math.Round(yrOrig, 1);
            r.yearlyRetContinuous[y.ToString()] = Math.Round(yrCont, 1);
            prevYearEnd = yearEndOrig[y];
        }

        double prevM = 10000.0;
        foreach (int ym in monthEndEq.Keys.OrderBy(k => k))
        {
            double curM = monthEndEq[ym];
            if (prevM > 0) r.monthlyRets.Add(curM / prevM - 1.0);
            prevM = curM;
        }
        return r;
    }

    static Dictionary<string, object> RunTrueDailyPathBlockBootstrap(RunResult rr, int blockMonths, int totalMonths, int iters, int seed)
    {
        var rng = new Random(seed);
        var ymKeys = rr.dailyRetsByMonth.Keys.OrderBy(k => k).ToList();
        var blocks = new List<double[]>();
        foreach (int ym in ymKeys) blocks.Add(rr.dailyRetsByMonth[ym].ToArray());
        int mCount = blocks.Count;
        var cagrs = new double[iters];
        var dds = new double[iters];
        int c20 = 0, c25 = 0, c30 = 0, c35 = 0;

        for (int it = 0; it < iters; it++)
        {
            double eq = 1.0, pk = 1.0, md = 0.0;
            int sampled = 0;
            while (sampled < totalMonths)
            {
                int startIdx = rng.Next(mCount);
                for (int b = 0; b < blockMonths && sampled < totalMonths; b++)
                {
                    int idx = (startIdx + b) % mCount;
                    var dayArr = blocks[idx];
                    for (int d = 0; d < dayArr.Length; d++)
                    {
                        eq *= (1.0 + dayArr[d]);
                        if (eq > pk) pk = eq;
                        double dd = (pk - eq) / pk;
                        if (dd > md) md = dd;
                    }
                    sampled++;
                }
            }
            cagrs[it] = (Math.Pow(eq, 12.0 / totalMonths) - 1.0) * 100.0;
            dds[it] = md * 100.0;
            if (dds[it] >= 20.0) c20++;
            if (dds[it] >= 25.0) c25++;
            if (dds[it] >= 30.0) c30++;
            if (dds[it] >= 35.0) c35++;
        }
        Array.Sort(cagrs); Array.Sort(dds);
        return new Dictionary<string, object>
        {
            { "id", rr.id },
            { "blockMonths", blockMonths },
            { "cagrP5", Math.Round(cagrs[(int)(iters * 0.05)], 1) },
            { "cagrMed", Math.Round(cagrs[iters / 2], 1) },
            { "ddMed", Math.Round(dds[iters / 2], 1) },
            { "ddP95", Math.Round(dds[(int)(iters * 0.95)], 1) },
            { "pDd20", Math.Round(100.0 * c20 / iters, 1) },
            { "pDd25", Math.Round(100.0 * c25 / iters, 1) },
            { "pDd30", Math.Round(100.0 * c30 / iters, 1) },
            { "pDd35", Math.Round(100.0 * c35 / iters, 1) }
        };
    }

    static Dictionary<string, object> StripLarge(RunResult r)
    {
        return new Dictionary<string, object>
        {
            { "id", r.id }, { "label", r.label }, { "trades", r.trades }, { "wr", r.wr }, { "pf", r.pf },
            { "retPct", r.retPct }, { "cagrPct", r.cagrPct }, { "maxDdPct", r.maxDdPct },
            { "intradayMaxDdPct", r.intradayMaxDdPct }, { "maxUwMonths", r.maxUwMonths },
            { "calmar", r.calmar }, { "sharpe", r.sharpe },
            { "satPnl", r.satPnl }, { "corePnl", r.corePnl }, { "interestPnl", r.interestPnl },
            { "avgLev", r.avgLev }, { "maxLev", r.maxLev },
            { "avgSatNotPct", r.avgSatNotPct }, { "maxSatNotPct", r.maxSatNotPct },
            { "dd312Pct", r.dd312Pct }, { "dd519Pct", r.dd519Pct },
            { "futWalletLevAvg", r.futWalletLevAvg }, { "futWalletLevP95", r.futWalletLevP95 },
            { "futWalletLevMax", r.futWalletLevMax }, { "minFutWalletPct", r.minFutWalletPct },
            { "barsFutLevGt3", r.barsFutLevGt3 }, { "barsFutLevGt5", r.barsFutLevGt5 }, { "barsFutLiq", r.barsFutLiq },
            { "yearlyRetOrig", r.yearlyRetOrig }, { "yearlyRetContinuous", r.yearlyRetContinuous }
        };
    }

    public static string RunAudit(string longDir, string auditDir, string gold1dPath)
    {
        string[] core6 = { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "SUIUSDT", "LINKUSDT" };
        string[] oos10 = { "BTCUSDT", "ETHUSDT", "BNBUSDT", "XRPUSDT", "ADAUSDT", "LINKUSDT", "LTCUSDT", "TRXUSDT", "ETCUSDT", "XLMUSDT" };

        long start21 = (long)(new DateTime(2021, 8, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        long end26   = (long)(new DateTime(2027, 1, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        long start18 = (long)(new DateTime(2018, 1, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        long end21   = (long)(new DateTime(2021, 8, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;

        // 1) Cross-source gold correlation (PAXGUSDT daily vs gold_XAUUSDT_1d.csv / GLD)
        var paxgRaw = LoadCsv(Path.Combine(auditDir, "paxg_PAXGUSDT_4h.csv"), 0, false);
        var paxg1d = AggregateDaily(paxgRaw);
        var gold1d = BuildGoldDaily(gold1dPath);
        var paxgByDay = new Dictionary<int, double>();
        foreach (var b in paxg1d) paxgByDay[b.utcKey] = b.c;
        var gRets = new List<double>(); var pRets = new List<double>(); var ratios = new List<double>();
        double prevG = -1, prevP = -1;
        foreach (var gb in gold1d.bars)
        {
            double pc;
            if (paxgByDay.TryGetValue(gb.utcKey, out pc))
            {
                ratios.Add(pc / gb.c);
                if (prevG > 0 && prevP > 0) { gRets.Add(gb.c / prevG - 1.0); pRets.Add(pc / prevP - 1.0); }
                prevG = gb.c; prevP = pc;
            }
        }
        double gMean = gRets.Average(), pMean = pRets.Average();
        double cov = 0, gVar = 0, pVar = 0;
        for (int i = 0; i < gRets.Count; i++)
        {
            double dg = gRets[i] - gMean, dp = pRets[i] - pMean;
            cov += dg * dp; gVar += dg * dg; pVar += dp * dp;
        }
        double goldCorr = cov / Math.Sqrt(gVar * pVar);
        double ratioMean = ratios.Average();
        double ratioSd = Math.Sqrt(ratios.Sum(x => (x - ratioMean) * (x - ratioMean)) / (ratios.Count - 1));

        // Funding jitter stats
        int jitterTotal = 0, fundTotal = 0;
        foreach (var s in core6)
        {
            var fs = LoadFunding(Path.Combine(auditDir, "funding_" + s + ".csv"), 0);
            fundTotal += fs.times.Length;
            foreach (long t in fs.times) if (t % 1000L != 0L) jitterTotal++;
        }

        // Load full datasets
        var btc1dLong = AggregateDaily(LoadCsv(Path.Combine(longDir, "crypto_BTCUSDT_4h.csv"), 0, false));
        var c6 = new List<CoinData>();
        foreach (var s in core6)
            c6.Add(BuildCoin(s, Path.Combine(longDir, "crypto_" + s + "_4h.csv"), Path.Combine(auditDir, "funding_" + s + ".csv"), btc1dLong, 0, false));
        var btcLong = c6.First(x => x.sym == "BTCUSDT");
        var paxg4h = BuildCoin("PAXGUSDT", Path.Combine(auditDir, "paxg_PAXGUSDT_4h.csv"), null, btc1dLong, 0, false);

        var btc1dOos = AggregateDaily(LoadCsv(Path.Combine(auditDir, "oos18_BTCUSDT_4h.csv"), 0, false));
        var oosCoins = new List<CoinData>();
        foreach (var s in oos10)
            oosCoins.Add(BuildCoin(s, Path.Combine(auditDir, "oos18_" + s + "_4h.csv"), null, btc1dOos, 0, false));
        var btcOos = oosCoins.First(x => x.sym == "BTCUSDT");

        // 2) Baseline reproduction + 2017 maintenance bar invariance check
        var cfgA0_075 = new AuditCfg { id="A0_R075", label="纯V7·0%生息(0.75%)", riskPct=0.0075, idleApr=0.0 };
        var cfgA0_100 = new AuditCfg { id="A0_R100", label="纯V7·0%生息(1.00%)", riskPct=0.0100, idleApr=0.0 };
        var cfgA4_075 = new AuditCfg { id="A4_R075", label="纯V7·4%生息(0.75%)", riskPct=0.0075, idleApr=0.04 };
        var cfgA4_100 = new AuditCfg { id="A4_R100", label="纯V7·4%生息(1.00%)", riskPct=0.0100, idleApr=0.04 };
        var cfgB_TR70 = new AuditCfg { id="B_TR70_R075", label="趋势黄金70%(0.75%)", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.70, coreTrendSwitch=true };

        var rA0_075 = RunCfg(cfgA0_075, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05);
        var rA0_100 = RunCfg(cfgA0_100, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05);
        var rA4_075 = RunCfg(cfgA4_075, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05);
        var rA4_100 = RunCfg(cfgA4_100, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05);
        var rB_TR70 = RunCfg(cfgB_TR70, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05);

        // OOS baseline + 2017 maint bar skip check + strict causal GLD fix
        var oosA4_075 = RunCfg(cfgA4_075, oosCoins, btcOos, null, gold1d, start18, end21, 3, 0.0005, 0.0020, false, 0.10, 0.05);
        var oosA4_100 = RunCfg(cfgA4_100, oosCoins, btcOos, null, gold1d, start18, end21, 3, 0.0005, 0.0020, false, 0.10, 0.05);
        var oosB_Orig = RunCfg(cfgB_TR70, oosCoins, btcOos, null, gold1d, start18, end21, 3, 0.0005, 0.0020, false, 0.10, 0.05);

        var cfgB_StrictOos = new AuditCfg { id="B_TR70_R075_STRICT_OOS", label="趋势黄金70%·严格因果GLD", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.70, coreTrendSwitch=true, strictCausalGold1d=true };
        var oosB_Strict = RunCfg(cfgB_StrictOos, oosCoins, btcOos, null, gold1d, start18, end21, 3, 0.0005, 0.0020, false, 0.10, 0.05);

        var btc1dOosClean = AggregateDaily(LoadCsv(Path.Combine(auditDir, "oos18_BTCUSDT_4h.csv"), 0, true));
        var oosCoinsClean = new List<CoinData>();
        foreach (var s in oos10)
            oosCoinsClean.Add(BuildCoin(s, Path.Combine(auditDir, "oos18_" + s + "_4h.csv"), null, btc1dOosClean, 0, true));
        var oosA0_Clean = RunCfg(cfgA0_100, oosCoinsClean, oosCoinsClean.First(x => x.sym == "BTCUSDT"), null, gold1d, start18, end21, 3, 0.0005, 0.0020, false, 0.10, 0.05);
        var oosA0_Orig  = RunCfg(cfgA0_100, oosCoins, btcOos, null, gold1d, start18, end21, 3, 0.0005, 0.0020, false, 0.10, 0.05);

        // 3) Physical Truncation Invariance Test (3 cutoffs on 2021-2026)
        long[] cutoffs = {
            (long)(new DateTime(2023, 1, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds,
            (long)(new DateTime(2024, 7, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds,
            (long)(new DateTime(2025, 7, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds
        };
        string[] cutNames = { "2023-01-01", "2024-07-01", "2025-07-01" };
        var truncTests = new List<Dictionary<string, object>>();
        var fullMap = new Dictionary<string, RunResult> { { "A4_R075", rA4_075 }, { "A4_R100", rA4_100 }, { "B_TR70_R075", rB_TR70 } };
        var cfgList = new[] { cfgA4_075, cfgA4_100, cfgB_TR70 };

        for (int ci = 0; ci < cutoffs.Length; ci++)
        {
            long cutMs = cutoffs[ci];
            var btc1dT = AggregateDaily(LoadCsv(Path.Combine(longDir, "crypto_BTCUSDT_4h.csv"), cutMs, false));
            var c6T = new List<CoinData>();
            foreach (var s in core6)
                c6T.Add(BuildCoin(s, Path.Combine(longDir, "crypto_" + s + "_4h.csv"), Path.Combine(auditDir, "funding_" + s + ".csv"), btc1dT, cutMs, false));
            var btcT = c6T.First(x => x.sym == "BTCUSDT");
            var paxgT = BuildCoin("PAXGUSDT", Path.Combine(auditDir, "paxg_PAXGUSDT_4h.csv"), null, btc1dT, cutMs, false);

            foreach (var cf in cfgList)
            {
                var rt = RunCfg(cf, c6T, btcT, paxgT, null, start21, cutMs, 3, 0.0005, 0.0020, true, 0.10, 0.05);
                var rf = fullMap[cf.id];
                var fullTradesBefore = rf.tradeList.Where(t => t.exitMs < cutMs).ToList();
                bool cntMatch = (rt.tradeList.Count == fullTradesBefore.Count);
                double maxPnlDiff = 0.0;
                int minC = Math.Min(rt.tradeList.Count, fullTradesBefore.Count);
                for (int k = 0; k < minC; k++)
                {
                    double d = Math.Abs(rt.tradeList[k].pnl - fullTradesBefore[k].pnl);
                    if (d > maxPnlDiff) maxPnlDiff = d;
                }
                double maxEqDiff = 0.0;
                int minD = Math.Min(rt.dailyEq.Count, rf.dailyEq.Count);
                for (int k = 0; k < minD; k++)
                {
                    if (rt.dailyEq[k].Item1 != rf.dailyEq[k].Item1) { maxEqDiff = 999999.0; break; }
                    double d = Math.Abs(rt.dailyEq[k].Item2 - rf.dailyEq[k].Item2);
                    if (d > maxEqDiff) maxEqDiff = d;
                }
                truncTests.Add(new Dictionary<string, object>
                {
                    { "id", cf.id }, { "cutoff", cutNames[ci] },
                    { "truncTrades", rt.tradeList.Count }, { "fullTradesBefore", fullTradesBefore.Count },
                    { "tradeCountMatch", cntMatch },
                    { "maxTradePnlDiff", Math.Round(maxPnlDiff, 10) },
                    { "maxDailyEqDiff", Math.Round(maxEqDiff, 10) }
                });
            }
        }

        // 4) Compliance & Friction Stress Tests
        var stressList = new List<Dictionary<string, object>>();
        // Funding jitter fix
        stressList.Add(StripLarge(RunCfg(new AuditCfg { id="A4_R075_JITTERFIX", label="A4_R075·修正资金费毫秒抖动", riskPct=0.0075, idleApr=0.04, fundingJitterFix=true }, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05)));
        stressList.Add(StripLarge(RunCfg(new AuditCfg { id="B_TR70_JITTERFIX", label="B_TR70_R075·修正资金费毫秒抖动", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.70, coreTrendSwitch=true, fundingJitterFix=true }, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05)));
        // B1 (Cash 1x + trim PAXG + 0.10% spot fee + 0.05% spot slip) & B2 (PM 85% + 0.10% spot fee + 0.05% spot slip) & MTM sizing
        stressList.Add(StripLarge(RunCfg(new AuditCfg { id="B_TR70_B1_CASH1X", label="B_TR70·合规B1(1x现金+卫星优先腾挪+0.10%费+0.05%滑)", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.70, coreTrendSwitch=true, cash1xTrimCore=true, coreFeeSide=0.0010, coreSlip=0.0005 }, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05)));
        stressList.Add(StripLarge(RunCfg(new AuditCfg { id="B_TR70_B2_PM85", label="B_TR70·合规B2(统一账户85%质押+0.10%费+0.05%滑)", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.70, coreTrendSwitch=true, pmCollateralHaircut=0.85, coreFeeSide=0.0010, coreSlip=0.0005 }, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05)));
        stressList.Add(StripLarge(RunCfg(new AuditCfg { id="B_TR70_MTM_SIZE", label="B_TR70·卫星统一按盯市MTM定仓", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.70, coreTrendSwitch=true, satSizeUseMtm=true }, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05)));
        // A4 APR sensitivity (2%, 3%) & Entry slip 0.05%
        stressList.Add(StripLarge(RunCfg(new AuditCfg { id="A2_R075", label="纯V7·2%保守生息(0.75%)", riskPct=0.0075, idleApr=0.02 }, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05)));
        stressList.Add(StripLarge(RunCfg(new AuditCfg { id="A3_R075", label="纯V7·3%中性生息(0.75%)", riskPct=0.0075, idleApr=0.03 }, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05)));
        stressList.Add(StripLarge(RunCfg(new AuditCfg { id="A2_R100", label="纯V7·2%保守生息(1.00%)", riskPct=0.0100, idleApr=0.02 }, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05)));
        stressList.Add(StripLarge(RunCfg(new AuditCfg { id="A4_R075_ESLIP05", label="A4_R075·加0.05%开仓滑点", riskPct=0.0075, idleApr=0.04, entrySlip=0.0005 }, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05)));
        stressList.Add(StripLarge(RunCfg(new AuditCfg { id="A4_R100_ESLIP05", label="A4_R100·加0.05%开仓滑点", riskPct=0.0100, idleApr=0.04, entrySlip=0.0005 }, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05)));
        stressList.Add(StripLarge(RunCfg(new AuditCfg { id="B_TR70_ESLIP05", label="B_TR70_R075·加0.05%开仓滑点+0.10%现货费", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.70, coreTrendSwitch=true, entrySlip=0.0005, coreFeeSide=0.0010, coreSlip=0.0005 }, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05)));

        // OOS short-pays-borrow stress (-5%/yr and -10%/yr instead of +5%/yr rebate)
        var oosShortStress = new List<Dictionary<string, object>>();
        oosShortStress.Add(StripLarge(RunCfg(new AuditCfg { id="A4_R075_OOS_SHORTPAY10", label="A4_R075·OOS空头付10%借币费", riskPct=0.0075, idleApr=0.04 }, oosCoins, btcOos, null, gold1d, start18, end21, 3, 0.0005, 0.0020, false, 0.10, -0.10)));
        oosShortStress.Add(StripLarge(RunCfg(new AuditCfg { id="A4_R100_OOS_SHORTPAY10", label="A4_R100·OOS空头付10%借币费", riskPct=0.0100, idleApr=0.04 }, oosCoins, btcOos, null, gold1d, start18, end21, 3, 0.0005, 0.0020, false, 0.10, -0.10)));
        oosShortStress.Add(StripLarge(RunCfg(new AuditCfg { id="B_TR70_OOS_SHORTPAY10", label="B_TR70_R075·OOS严格因果+空头付10%", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.70, coreTrendSwitch=true, strictCausalGold1d=true }, oosCoins, btcOos, null, gold1d, start18, end21, 3, 0.0005, 0.0020, false, 0.10, -0.10)));

        // 5) True Daily-Path Block Bootstrap (1-month block and 3-month block)
        var trueBoot = new List<Dictionary<string, object>>();
        foreach (var rr in new[] { rA0_100, rA4_075, rA4_100, rB_TR70 })
        {
            trueBoot.Add(RunTrueDailyPathBlockBootstrap(rr, 1, 60, 10000, 42));
            trueBoot.Add(RunTrueDailyPathBlockBootstrap(rr, 3, 60, 10000, 42));
        }

        // 6) Symmetric Black Swan Stress Matrix (using actual avg & peak satellite notional!)
        var symShock = new List<Dictionary<string, object>>();
        foreach (var item in new[] { Tuple.Create(rA4_075, 0.0), Tuple.Create(rA4_100, 0.0), Tuple.Create(rB_TR70, 0.70) })
        {
            var rr = item.Item1; double gW = item.Item2;
            double avgSat = rr.avgSatNotPct / 100.0;
            double maxSat = rr.maxSatNotPct / 100.0;
            double rPct = rr.id.Contains("R100") ? 0.0100 : 0.0075;
            // S2_Gold0: -50% crypto protocol crash, SL 2.0R, Gold unchanged 0%
            double s2Gold0 = 3.0 * 2.0 * rPct * 100.0;
            // S2b: -50% crypto crash, SL 2.0R, Gold -5% liquidity crunch
            double s2bGoldDn5 = s2Gold0 + gW * 5.0;
            // Symmetric Vacuum Gap (-25% and -35% unfilled gap on ALL crypto futures simultaneously, Gold 0% and -5%)
            double vac25Avg = avgSat * 25.0 + gW * 0.0;
            double vac35Avg = avgSat * 35.0 + gW * 5.0;
            double vac35Peak = maxSat * 35.0 + gW * 5.0;
            double vac50Peak = maxSat * 50.0 + gW * 5.0;
            symShock.Add(new Dictionary<string, object>
            {
                { "id", rr.id },
                { "avgSatNotPct", rr.avgSatNotPct },
                { "maxSatNotPct", rr.maxSatNotPct },
                { "s2Gold0LossPct", Math.Round(s2Gold0, 2) },
                { "s2bGoldDn5LossPct", Math.Round(s2bGoldDn5, 2) },
                { "vac25AvgSatLossPct", Math.Round(vac25Avg, 2) },
                { "vac35AvgSatGoldDn5LossPct", Math.Round(vac35Avg, 2) },
                { "vac35PeakSatGoldDn5LossPct", Math.Round(vac35Peak, 2) },
                { "vac50PeakSatGoldDn5LossPct", Math.Round(vac50Peak, 2) }
            });
        }

        var output = new Dictionary<string, object>
        {
            { "data_forensics", new Dictionary<string, object> {
                { "paxg_vs_gld_overlap_days", gRets.Count },
                { "paxg_vs_gld_daily_ret_corr", Math.Round(goldCorr, 4) },
                { "paxg_div_gld_ratio_mean", Math.Round(ratioMean, 3) },
                { "paxg_div_gld_ratio_sd", Math.Round(ratioSd, 3) },
                { "funding_rows_total", fundTotal },
                { "funding_rows_with_ms_jitter", jitterTotal },
                { "oos_maint_bar_invariance_orig_ret", oosA0_Orig.retPct },
                { "oos_maint_bar_invariance_clean_ret", oosA0_Clean.retPct },
                { "oos_maint_bar_invariance_orig_trades", oosA0_Orig.trades },
                { "oos_maint_bar_invariance_clean_trades", oosA0_Clean.trades }
            }},
            { "baselines_c6", new[] { StripLarge(rA0_075), StripLarge(rA0_100), StripLarge(rA4_075), StripLarge(rA4_100), StripLarge(rB_TR70) } },
            { "oos_comparison", new[] { StripLarge(oosA4_075), StripLarge(oosA4_100), StripLarge(oosB_Orig), StripLarge(oosB_Strict) } },
            { "truncation_invariance", truncTests },
            { "compliance_stress_c6", stressList },
            { "oos_short_funding_stress", oosShortStress },
            { "true_daily_path_bootstrap", trueBoot },
            { "symmetric_black_swan", symShock }
        };
        return new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Serialize(output);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions", "System.Core" -Language CSharp
$json = [IndependentAbcAuditEngine]::RunAudit($LongDir, $AuditDir, $Gold1dPath)
Set-Content -Path $OutJson -Value $json -Encoding UTF8

$obj = $json | ConvertFrom-Json
Write-Host "=== 1. DATA FORENSICS ==="
$obj.data_forensics | Format-List

Write-Host "=== 2. TRUNCATION INVARIANCE (ZERO LOOK-AHEAD PROOF) ==="
$obj.truncation_invariance | Format-Table id, cutoff, truncTrades, fullTradesBefore, tradeCountMatch, maxTradePnlDiff, maxDailyEqDiff -AutoSize

Write-Host "=== 3. BASELINES C6 & DUAL-WALLET TELEMETRY ==="
$obj.baselines_c6 | Format-Table id, trades, retPct, maxDdPct, sharpe, avgSatNotPct, maxSatNotPct, futWalletLevAvg, futWalletLevP95, futWalletLevMax, minFutWalletPct, barsFutLevGt3, barsFutLevGt5, barsFutLiq -AutoSize

Write-Host "=== 4. OOS 2018-2021 (ORIG vs STRICT CAUSAL GLD) ==="
$obj.oos_comparison | Format-Table id, trades, retPct, cagrPct, maxDdPct, sharpe, dd312Pct, dd519Pct -AutoSize

Write-Host "=== 5. COMPLIANCE & FRICTION STRESS (C6) ==="
$obj.compliance_stress_c6 | Format-Table id, retPct, cagrPct, maxDdPct, calmar, sharpe, futWalletLevMax -AutoSize

Write-Host "=== 6. OOS SHORT FUNDING STRESS ==="
$obj.oos_short_funding_stress | Format-Table id, retPct, cagrPct, maxDdPct, sharpe -AutoSize

Write-Host "=== 7. TRUE DAILY-PATH BLOCK BOOTSTRAP (1M & 3M BLOCKS) ==="
$obj.true_daily_path_bootstrap | Format-Table id, blockMonths, cagrP5, cagrMed, ddMed, ddP95, pDd20, pDd25, pDd30, pDd35 -AutoSize

Write-Host "=== 8. SYMMETRIC BLACK SWAN MATRIX ==="
$obj.symmetric_black_swan | Format-Table id, avgSatNotPct, maxSatNotPct, s2Gold0LossPct, s2bGoldDn5LossPct, vac25AvgSatLossPct, vac35AvgSatGoldDn5LossPct, vac35PeakSatGoldDn5LossPct, vac50PeakSatGoldDn5LossPct -AutoSize
