# SOP_Crypto_v7 升级路线 A / B / C 综合大 PK 引擎 (v2 独立审计纠偏终版)
# 修复 1: 2018-2021 GLD 严格因果对齐 (仅美股开盘后 >=16:00 UTC 用 open 调仓, >=20:00 UTC 用 close/low 盯市) + 5 截点物理删未来自检
# 修复 2: 现货/合约双钱包严格隔离 (CASH1X 1x现金腾挪 & PM85 统一账户85%质押) + 真实 0.10% 现货费 + 0.05% 滑点 + 新增 A2 保守 2% 生息
# 修复 3: 10,000 次 5 年逐日 30 天移动块抽样 (Moving Block Bootstrap，保留完整月内波谷，精准校准熔断线)
# 修复 4: 单一标准双轨黑天鹅休克矩阵 (常规穿仓 & 全阵营同等流动性真空直穿，黄金 +5% / -5% 对称呈现)
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_crypto_abc_pk.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$LongDir     = Join-Path $BacktestDir "data\v6_longterm"
$AuditDir    = Join-Path $BacktestDir "data\crypto_v8_audit"
$Gold1dPath  = Join-Path $BacktestDir "data\us_v2_expand\gold_XAUUSDT_1d.csv"
$OutJson     = Join-Path $BacktestDir "results_crypto_abc_pk.json"

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Web.Script.Serialization;

public class CryptoAbcPkV2Engine
{
    public static int LookaheadViolations = 0;

    public struct Bar
    {
        public long openMs, closeMs;
        public double o, h, l, c, v;
        public int utcKey, utcHour, ymKey, year;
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

    public class Cfg
    {
        public string id, name, group;
        public double riskPct = 0.01;
        public double idleApr = 0.0;           // Option A: idle cash APR (0 / 0.02 / 0.04)
        public string coreAsset = "";          // "" | "GOLD" | "BTC"
        public double coreMaxPct = 0.0;
        public bool coreTrendSwitch = true;
        public bool coreBtcMutex = false;
        public double coreTrailSlPct = 0.0;
        public int coreCooldownDays = 3;
        public string walletMode = "NONE";     // "NONE" | "ORIG_UNISOLATED" | "CASH1X" | "PM85"
        public double spotFeeSide = 0.0010;    // 0.10% Binance spot taker fee
        public double spotSlip = 0.0005;       // 0.05% Binance spot slippage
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
        public long entryMs, exitMs;
        public double pnl, rMult;
    }

    public class Metrics
    {
        public string id, name, group, walletMode;
        public int trades, posYears;
        public double wr, pf, retPct, cagrPct, maxDdPct, intradayMaxDdPct, maxUwMonths, calmar, sharpe;
        public double satPnl, corePnl, interestPnl, avgLev, maxLev;
        public double minFutWalletPct, peakEffFutLev;
        public double dd312Pct, dd519Pct;
        public Dictionary<string, double> yearlyRet = new Dictionary<string, double>();
        public List<double> dailyRets = new List<double>();
        public Dictionary<int, double> dailyEqMap = new Dictionary<int, double>();
        public List<TradeRec> tradeList = new List<TradeRec>();
    }

    public class BootstrapStats
    {
        public string id, name, group;
        public double cagrP5, cagrMed, ddMed, ddP95;
        public double pDd20, pDd25, pDd30, pDd35, pDd40;
    }

    public class ShockRow
    {
        public string id, name, group;
        public double riskPct, coreMaxPct;
        // Track 1: Normal SL breach (+2% / +5% slip on all crypto stops)
        public double s1aLossPct, s1bLossPct, s2aLossPct, s2bLossPct;
        // Track 2: Single-standard Liquidity Vacuum gap-through (ALL open crypto longs gap -35% / -50%)
        public double vacS1aLossPct, vacS1bLossPct, vacS2aLossPct, vacS2bLossPct;
    }

    public class CutoffAuditRow
    {
        public string period, cutoffDate, cfgId;
        public int fullTrades, cutTrades, tradeDiff;
        public double maxTradePnlDiff, maxDailyEqDiff;
        public bool passed;
    }

    public class SummaryRow
    {
        public string id, name, group, walletMode;
        public bool passDualDd25;
        public double c6RetPct, c6CagrPct, c6DdPct, c6IntraDdPct, c6UwMonths, c6Calmar, c6Sharpe;
        public double minFutWalletPct, peakEffFutLev;
        public double extRetPct, extSharpe;
        public double oosRetPct, oosCagrPct, oosDdPct, oosSharpe, y2018Pct, y2021H2Pct, dd312Pct, dd519Pct;
        public double bootDdMed, bootDdP95, bootPDd25, bootPDd30, bootPDd35;
        public double s2aLossPct, s2bLossPct, vacS2aLossPct, vacS2bLossPct;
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

    static Bar[] LoadCsv(string path, long maxOpenMs)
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
            if (maxOpenMs > 0 && om >= maxOpenMs) continue;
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
                utcHour = dtUtc.Hour,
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

    static GoldDailySeries BuildGoldDaily(string path, long maxOpenMs)
    {
        var gs = new GoldDailySeries();
        gs.bars = LoadCsv(path, maxOpenMs);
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

    static CoinData BuildCoin(string sym, string csvPath, string fundingPath, Bar[] btc1d, long maxOpenMs)
    {
        var cd = new CoinData { sym = sym };
        cd.b4h = LoadCsv(csvPath, maxOpenMs);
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

    static Metrics RunCfg(
        Cfg cfg, List<CoinData> coins, CoinData btcCoin, CoinData paxg4h, GoldDailySeries gold1d,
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
        int lastDayKey = -1, lastIdleDay = -1, lastCoreRebalDay = -1;
        double sumLev = 0.0, maxLev = 0.0; int levN = 0;
        double satPnl = 0.0, corePnl = 0.0, interestPnl = 0.0;
        double minFutWalletPct = 1.0, peakEffFutLev = 0.0;

        double coreQty = 0.0, coreAvg = 0.0, corePeakPx = 0.0;
        int coreCooldownDaysLeft = 0;
        double lastKnownGoldPx = 0.0;
        int gPrevPtr = -1;
        double spotCostRate = cfg.spotFeeSide + cfg.spotSlip;

        var yearStart = new Dictionary<int, double>();
        var yearEnd = new Dictionary<int, double>();
        double pk312 = 0.0, dd312 = 0.0, pk519 = 0.0, dd519 = 0.0;

        foreach (long ts in timeline)
        {
            int curBarDayKey = -1, curBarUtcHour = 0;
            int btcIdxNow = -1;
            if (btcCoin.idx4h.TryGetValue(ts, out btcIdxNow))
            {
                curBarDayKey = btcCoin.b4h[btcIdxNow].utcKey;
                curBarUtcHour = btcCoin.b4h[btcIdxNow].utcHour;
            }

            // Strictly causal gold1d prev pointer: strictly < curBarDayKey
            if (gold1d != null && curBarDayKey > 0)
            {
                while (gPrevPtr + 1 < gold1d.bars.Length && gold1d.bars[gPrevPtr + 1].utcKey < curBarDayKey) gPrevPtr++;
                if (gPrevPtr >= 0)
                {
                    if (gold1d.bars[gPrevPtr].utcKey >= curBarDayKey) LookaheadViolations++;
                    if (lastKnownGoldPx <= 0.0) lastKnownGoldPx = gold1d.bars[gPrevPtr].c;
                }
            }

            // A) Option A: conservative daily idle cash interest at start of each new UTC day
            if (cfg.idleApr > 0.0 && curBarDayKey > 0 && curBarDayKey != lastIdleDay)
            {
                lastIdleDay = curBarDayKey;
                double satNotNow = openMap.Values.Sum(p => p.notional);
                double idleCash = Math.Max(0.0, eq - satNotNow);
                double dailyInt = idleCash * (cfg.idleApr / 365.0);
                eq += dailyInt;
                interestPnl += dailyInt;
            }

            // B/C) Core spot daily rebalance
            // For 24/7 BTC or PAXG 4H: rebalance at first 4H bar of UTC day (utcHour == 0 or new utcKey).
            // For 2018-2021 US GLD daily: strictly causal! Only rebalance at/after US market open (utcHour >= 16).
            bool shouldTryCoreRebal = false;
            if (cfg.coreMaxPct > 0.0 && curBarDayKey > 0 && curBarDayKey != lastCoreRebalDay)
            {
                if (cfg.coreAsset == "GOLD" && paxg4h == null && gold1d != null)
                {
                    if (curBarUtcHour >= 16) shouldTryCoreRebal = true;
                }
                else
                {
                    shouldTryCoreRebal = true;
                }
            }

            if (shouldTryCoreRebal)
            {
                lastCoreRebalDay = curBarDayKey;
                if (coreCooldownDaysLeft > 0) coreCooldownDaysLeft--;

                bool canTradeCore = false, coreSignalOn = false;
                double coreExecPx = 0.0;

                if (cfg.coreAsset == "BTC" && btcIdxNow >= 0)
                {
                    canTradeCore = true;
                    coreExecPx = btcCoin.b4h[btcIdxNow].o;
                    coreSignalOn = (!cfg.coreTrendSwitch) || (btcCoin.hDayReady[btcIdxNow] && btcCoin.hDayBull[btcIdxNow]);
                    if (coreCooldownDaysLeft > 0) coreSignalOn = false;
                }
                else if (cfg.coreAsset == "GOLD")
                {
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
                            coreExecPx = gold1d.bars[todayGIdx].o; // strictly >= 16:00 UTC (after US open)
                            lastKnownGoldPx = coreExecPx;
                            coreSignalOn = (!cfg.coreTrendSwitch) || gold1d.bull[gPrevPtr];
                        }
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

                    if (cfg.coreAsset == "BTC" && cfg.coreBtcMutex && rawTargetNot > 0.0)
                    {
                        OpenPos btcSat;
                        if (openMap.TryGetValue("BTCUSDT", out btcSat) && btcSat.dir == 1)
                            rawTargetNot = Math.Max(0.0, rawTargetNot - btcSat.notional);
                    }

                    double maxByWallet = 0.0;
                    if (cfg.walletMode == "CASH1X")
                        maxByWallet = Math.Max(0.0, coreMtm - satNot);
                    else if (cfg.walletMode == "PM85")
                        // satNot + coreNot <= 2 * (coreMtm - 0.15 * coreNot) => 1.30 * coreNot <= 2*coreMtm - satNot
                        maxByWallet = Math.Max(0.0, (coreMtm * 2.0 - satNot) / 1.30);
                    else
                        maxByWallet = Math.Max(0.0, coreMtm * 2.0 - satNot);

                    double targetNot = Math.Max(0.0, Math.Min(rawTargetNot, maxByWallet));
                    double curCoreNot = coreQty * coreExecPx;
                    double diffPct = coreMtm > 0 ? Math.Abs(targetNot - curCoreNot) / coreMtm : 0.0;

                    if (targetNot == 0.0 && coreQty > 0.0)
                    {
                        double gross = coreQty * (coreExecPx - coreAvg);
                        double cost = coreQty * coreExecPx * spotCostRate;
                        eq += (gross - cost); corePnl += (gross - cost);
                        coreQty = 0.0; coreAvg = 0.0; corePeakPx = 0.0;
                    }
                    else if (diffPct >= 0.05)
                    {
                        double deltaNot = targetNot - curCoreNot;
                        if (deltaNot > 0.0)
                        {
                            double addQty = deltaNot / coreExecPx;
                            double cost = deltaNot * spotCostRate;
                            eq -= cost; corePnl -= cost;
                            double newQty = coreQty + addQty;
                            coreAvg = (coreQty * coreAvg + addQty * coreExecPx) / newQty;
                            coreQty = newQty;
                            if (corePeakPx <= 0.0 || coreExecPx > corePeakPx) corePeakPx = coreExecPx;
                        }
                        else if (deltaNot < 0.0 && coreQty > 0.0)
                        {
                            double sellQty = Math.Min(coreQty, (-deltaNot) / coreExecPx);
                            double gross = sellQty * (coreExecPx - coreAvg);
                            double cost = sellQty * coreExecPx * spotCostRate;
                            eq += (gross - cost); corePnl += (gross - cost);
                            coreQty -= sellQty;
                            if (coreQty <= 1e-10) { coreQty = 0.0; coreAvg = 0.0; corePeakPx = 0.0; }
                        }
                    }
                }
            }

            // 1) Process pending satellite entries at bar open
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
                    double corePxNow = 0.0;
                    if (coreQty > 0.0)
                    {
                        if (cfg.coreAsset == "BTC" && btcIdxNow >= 0) corePxNow = btcCoin.b4h[btcIdxNow].o;
                        else if (cfg.coreAsset == "GOLD")
                        {
                            int pIdx2;
                            if (paxg4h != null && paxg4h.idx4h.TryGetValue(ts, out pIdx2)) corePxNow = paxg4h.b4h[pIdx2].o;
                            else corePxNow = lastKnownGoldPx;
                        }
                    }
                    double coreNot = coreQty * corePxNow;

                    double rDol = eq * cfg.riskPct;
                    double qty = rDol / dist;
                    double not = qty * cnd.entryOpen;

                    // CASH1X satellite priority: sell spot core to free cash if satNot + coreNot > eq
                    if (cfg.walletMode == "CASH1X" && coreQty > 0.0 && corePxNow > 0.0 && (curNot + not + coreNot > eq))
                    {
                        double needCash = (curNot + not + coreNot) - eq;
                        double sellQty = Math.Min(coreQty, needCash / corePxNow);
                        double gross = sellQty * (corePxNow - coreAvg);
                        double cost = sellQty * corePxNow * spotCostRate;
                        eq += (gross - cost); corePnl += (gross - cost);
                        coreQty -= sellQty;
                        if (coreQty <= 1e-10) { coreQty = 0.0; coreAvg = 0.0; corePeakPx = 0.0; }
                        coreNot = coreQty * corePxNow;
                    }

                    double availNot = 0.0;
                    if (cfg.walletMode == "PM85")
                    {
                        double effMargin = Math.Max(0.0, eq - 0.15 * coreNot);
                        availNot = effMargin * 2.0 - curNot - coreNot;
                    }
                    else
                    {
                        availNot = eq * 2.0 - curNot - coreNot;
                    }
                    if (availNot <= 50.0) continue;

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

                    if (cfg.coreAsset == "BTC" && cfg.coreBtcMutex && cnd.sym == "BTCUSDT" && cnd.dir == 1 && coreQty > 0.0 && btcIdxNow >= 0)
                    {
                        double bOpen = btcCoin.b4h[btcIdxNow].o;
                        double maxAllowedCore = Math.Max(0.0, eq * cfg.coreMaxPct - not);
                        double curCore = coreQty * bOpen;
                        if (curCore > maxAllowedCore)
                        {
                            double sellQty = Math.Min(coreQty, (curCore - maxAllowedCore) / bOpen);
                            double gross = sellQty * (bOpen - coreAvg);
                            double cost = sellQty * bOpen * spotCostRate;
                            eq += (gross - cost); corePnl += (gross - cost);
                            coreQty -= sellQty;
                            if (coreQty <= 1e-10) { coreQty = 0.0; coreAvg = 0.0; corePeakPx = 0.0; }
                        }
                    }
                }
            }

            // 2a) Option C: 4H hard trailing SL on BTC core
            if (cfg.coreAsset == "BTC" && cfg.coreTrailSlPct > 0.0 && coreQty > 0.0 && btcIdxNow >= 0)
            {
                var bb = btcCoin.b4h[btcIdxNow];
                double slPx = corePeakPx * (1.0 - cfg.coreTrailSlPct);
                bool hit = false; double exPx = 0.0;
                if (bb.o <= slPx) { exPx = bb.o; hit = true; }
                else if (bb.l <= slPx) { exPx = slPx; hit = true; }
                if (hit)
                {
                    if (slSlip > 0.0) exPx = exPx * (1.0 - slSlip);
                    double gross = coreQty * (exPx - coreAvg);
                    double cost = coreQty * exPx * cfg.spotFeeSide;
                    eq += (gross - cost); corePnl += (gross - cost);
                    coreQty = 0.0; coreAvg = 0.0; corePeakPx = 0.0;
                    coreCooldownDaysLeft = cfg.coreCooldownDays;
                }
                else
                {
                    if (bb.h > corePeakPx) corePeakPx = bb.h;
                }
            }

            // 2b) Manage open satellite positions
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
                    double net = gross - fees - fund;
                    eq += net; satPnl += net;
                    trades.Add(new TradeRec { dir = pos.dir, entryMs = pos.entryMs, exitMs = bar.closeMs, pnl = net, rMult = pos.rDol > 0 ? net / pos.rDol : 0.0 });
                    toClose.Add(pos.sym);
                }
            }
            foreach (var s in toClose) openMap.Remove(s);

            // 3) Strictly causal MTM & Wallet leverage diagnostics
            double mtm = eq, worstMtm = eq, coreNotMtm = 0.0, satNotMtm = 0.0;
            int curDayKey = -1, curYear = 0;
            if (coreQty > 0.0)
            {
                if (cfg.coreAsset == "BTC" && btcIdxNow >= 0)
                {
                    var bb = btcCoin.b4h[btcIdxNow];
                    mtm += coreQty * (bb.c - coreAvg);
                    worstMtm += coreQty * (bb.l - coreAvg);
                    coreNotMtm = coreQty * bb.c;
                }
                else if (cfg.coreAsset == "GOLD")
                {
                    int pIdx3;
                    if (paxg4h != null && paxg4h.idx4h.TryGetValue(ts, out pIdx3))
                    {
                        var gb = paxg4h.b4h[pIdx3];
                        mtm += coreQty * (gb.c - coreAvg);
                        worstMtm += coreQty * (gb.l - coreAvg);
                        coreNotMtm = coreQty * gb.c;
                        lastKnownGoldPx = gb.c;
                    }
                    else if (gold1d != null)
                    {
                        // Strictly causal: only use today's US close/low at/after 20:00 UTC!
                        int gIdx;
                        if (curBarUtcHour >= 20 && gold1d.byKey.TryGetValue(curBarDayKey, out gIdx))
                        {
                            var gb = gold1d.bars[gIdx];
                            mtm += coreQty * (gb.c - coreAvg);
                            worstMtm += coreQty * (gb.l - coreAvg);
                            coreNotMtm = coreQty * gb.c;
                            lastKnownGoldPx = gb.c;
                        }
                        else if (lastKnownGoldPx > 0.0)
                        {
                            mtm += coreQty * (lastKnownGoldPx - coreAvg);
                            worstMtm += coreQty * (lastKnownGoldPx - coreAvg);
                            coreNotMtm = coreQty * lastKnownGoldPx;
                        }
                    }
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
                        worstMtm += p.dir == 1 ? p.qty * (b.l - p.entry) : p.qty * (p.entry - b.h);
                        satNotMtm += p.qty * b.c;
                    }
                }
            }

            double totNot = coreNotMtm + satNotMtm;
            if (mtm > 0.0)
            {
                double futWalletBal = Math.Max(0.0, mtm - coreNotMtm);
                double fwPct = futWalletBal / mtm;
                if (fwPct < minFutWalletPct) minFutWalletPct = fwPct;
                if (satNotMtm > 0.0)
                {
                    double effLev = futWalletBal > 1.0 ? (satNotMtm / futWalletBal) : 99.0;
                    if (effLev > peakEffFutLev) peakEffFutLev = effLev;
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
            sumLev += lev; levN++; if (lev > maxLev) maxLev = lev;
            if (curDayKey != -1 && curDayKey != lastDayKey) { dailyEq.Add(Tuple.Create(curDayKey, mtm)); lastDayKey = curDayKey; }
            if (curYear > 0) { if (!yearStart.ContainsKey(curYear)) yearStart[curYear] = mtm; yearEnd[curYear] = mtm; }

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
        if (coreQty > 0.0 && timeline.Length > 0)
        {
            long lastTs = timeline[timeline.Length - 1];
            double endPx = 0.0;
            if (cfg.coreAsset == "BTC")
            {
                int bEnd; if (btcCoin.idx4h.TryGetValue(lastTs, out bEnd)) endPx = btcCoin.b4h[bEnd].c;
            }
            else if (cfg.coreAsset == "GOLD")
            {
                int pEnd;
                if (paxg4h != null && paxg4h.idx4h.TryGetValue(lastTs, out pEnd)) endPx = paxg4h.b4h[pEnd].c;
                else endPx = lastKnownGoldPx;
            }
            if (endPx > 0.0) { double u = coreQty * (endPx - coreAvg); finalEq += u; corePnl += u; }
        }

        var m = new Metrics { id = cfg.id, name = cfg.name, group = cfg.group, walletMode = cfg.walletMode, trades = trades.Count };
        m.tradeList = trades;
        double gw = 0, gl = 0; int wins = 0;
        foreach (var t in trades) { if (t.pnl > 0) { wins++; gw += t.pnl; } else gl += -t.pnl; }
        double yrs = (timeline[timeline.Length - 1] - timeline[0]) / (86400000.0 * 365.25);
        m.wr = trades.Count > 0 ? Math.Round(100.0 * wins / trades.Count, 1) : 0.0;
        m.pf = gl > 0 ? Math.Round(gw / gl, 2) : 99.0;
        m.retPct = Math.Round((finalEq / 10000.0 - 1.0) * 100.0, 1);
        m.cagrPct = finalEq > 0 ? Math.Round((Math.Pow(finalEq / 10000.0, 1.0 / yrs) - 1.0) * 100.0, 1) : -100.0;
        m.maxDdPct = Math.Round(maxDd * 100.0, 2);
        m.intradayMaxDdPct = Math.Round(intradayMaxDd * 100.0, 2);
        m.dd312Pct = Math.Round(dd312 * 100.0, 2);
        m.dd519Pct = Math.Round(dd519 * 100.0, 2);
        m.calmar = maxDd > 0 ? Math.Round((m.cagrPct / 100.0) / maxDd, 2) : 0.0;
        m.satPnl = Math.Round(satPnl, 1);
        m.corePnl = Math.Round(corePnl, 1);
        m.interestPnl = Math.Round(interestPnl, 1);
        m.avgLev = levN > 0 ? Math.Round(sumLev / levN, 2) : 0.0;
        m.maxLev = Math.Round(maxLev, 2);
        m.minFutWalletPct = Math.Round(minFutWalletPct * 100.0, 1);
        m.peakEffFutLev = Math.Round(peakEffFutLev, 2);

        if (dailyEq.Count > 1)
        {
            double dPeak = dailyEq[0].Item2; int peakIdx = 0, maxUwDays = 0;
            for (int i = 0; i < dailyEq.Count; i++) m.dailyEqMap[dailyEq[i].Item1] = dailyEq[i].Item2;
            for (int i = 1; i < dailyEq.Count; i++)
            {
                if (dailyEq[i].Item2 >= dPeak) { dPeak = dailyEq[i].Item2; peakIdx = i; }
                else { int uw = i - peakIdx; if (uw > maxUwDays) maxUwDays = uw; }
                if (dailyEq[i - 1].Item2 > 0) m.dailyRets.Add(dailyEq[i].Item2 / dailyEq[i - 1].Item2 - 1.0);
            }
            m.maxUwMonths = Math.Round(maxUwDays / 30.4375, 1);
            if (m.dailyRets.Count > 20)
            {
                double mean = m.dailyRets.Average();
                double sd = Math.Sqrt(m.dailyRets.Sum(r => (r - mean) * (r - mean)) / (m.dailyRets.Count - 1));
                if (sd > 0) m.sharpe = Math.Round((mean / sd) * Math.Sqrt(365.0), 2);
            }
        }

        int posY = 0;
        foreach (int y in yearStart.Keys.OrderBy(k => k))
        {
            double yr = yearStart[y] > 0 ? (yearEnd[y] / yearStart[y] - 1.0) * 100.0 : 0.0;
            m.yearlyRet[y.ToString()] = Math.Round(yr, 1);
            if (yr > 0) posY++;
        }
        m.posYears = posY;
        return m;
    }

    static BootstrapStats RunDailyBlockBootstrap(Metrics m, int iters, int totalDays, int blockLen, int seed)
    {
        // Moving Block Bootstrap on DAILY MTM returns (preserves intra-month troughs!)
        var rng = new Random(seed);
        var arr = m.dailyRets.ToArray();
        int n = arr.Length;
        int maxStart = Math.Max(1, n - blockLen);
        var cagrs = new double[iters];
        var dds = new double[iters];
        int c20 = 0, c25 = 0, c30 = 0, c35 = 0, c40 = 0;
        for (int it = 0; it < iters; it++)
        {
            double eq = 1.0, pk = 1.0, md = 0.0;
            int dCnt = 0;
            while (dCnt < totalDays)
            {
                int st = rng.Next(maxStart);
                for (int k = 0; k < blockLen && dCnt < totalDays; k++, dCnt++)
                {
                    eq *= (1.0 + arr[st + k]);
                    if (eq > pk) pk = eq;
                    double d = (pk - eq) / pk;
                    if (d > md) md = d;
                }
            }
            cagrs[it] = (Math.Pow(eq, 365.0 / totalDays) - 1.0) * 100.0;
            dds[it] = md * 100.0;
            if (dds[it] >= 20.0) c20++;
            if (dds[it] >= 25.0) c25++;
            if (dds[it] >= 30.0) c30++;
            if (dds[it] >= 35.0) c35++;
            if (dds[it] >= 40.0) c40++;
        }
        Array.Sort(cagrs); Array.Sort(dds);
        return new BootstrapStats
        {
            id = m.id, name = m.name, group = m.group,
            cagrP5 = Math.Round(cagrs[(int)(iters * 0.05)], 1),
            cagrMed = Math.Round(cagrs[iters / 2], 1),
            ddMed = Math.Round(dds[iters / 2], 1),
            ddP95 = Math.Round(dds[(int)(iters * 0.95)], 1),
            pDd20 = Math.Round(100.0 * c20 / iters, 1),
            pDd25 = Math.Round(100.0 * c25 / iters, 1),
            pDd30 = Math.Round(100.0 * c30 / iters, 1),
            pDd35 = Math.Round(100.0 * c35 / iters, 1),
            pDd40 = Math.Round(100.0 * c40 / iters, 1)
        };
    }

    static ShockRow ComputeSingleStandardShock(Cfg c)
    {
        // Single-standard dual-track Black Swan Shock Test (worst-case bull full-load: 3 long sat slots, 5% typical SL dist)
        // Typical 3-slot satellite notional = 3 * (riskPct / 0.05) -> 45% (R075) or 60% (R100)
        double satNotPct = 3.0 * (c.riskPct / 0.05) * 100.0;

        // Track 1: Normal SL breach (+2% / +5% slip on all stops -> 1.4R / 2.0R per slot)
        double satS1 = 3.0 * 1.4 * c.riskPct * 100.0;
        double satS2 = 3.0 * 2.0 * c.riskPct * 100.0;

        // Track 2: True Liquidity Vacuum gap-through (ALL open crypto longs gap full -35% / -50%)
        double vacSatS1 = satNotPct * 0.35;
        double vacSatS2 = satNotPct * 0.50;

        double coreS1a = 0.0, coreS1b = 0.0, coreS2a = 0.0, coreS2b = 0.0;
        double vacCoreS1a = 0.0, vacCoreS1b = 0.0, vacCoreS2a = 0.0, vacCoreS2b = 0.0;

        if (c.coreAsset == "GOLD")
        {
            // Under CASH1X, gold core is capped at min(coreMaxPct, 1.0 - satNotPct/100)
            double effGoldPct = (c.walletMode == "CASH1X") ? Math.Min(c.coreMaxPct, Math.Max(0.0, 1.0 - satNotPct / 100.0)) : c.coreMaxPct;
            coreS1a = -effGoldPct * 3.0; coreS1b = effGoldPct * 3.0;
            coreS2a = -effGoldPct * 5.0; coreS2b = effGoldPct * 5.0;
            vacCoreS1a = coreS1a; vacCoreS1b = coreS1b;
            vacCoreS2a = coreS2a; vacCoreS2b = coreS2b;
        }
        else if (c.coreAsset == "BTC")
        {
            coreS1a = c.coreMaxPct * (c.coreTrailSlPct * 100.0 + 2.0); coreS1b = coreS1a;
            coreS2a = c.coreMaxPct * (c.coreTrailSlPct * 100.0 + 5.0); coreS2b = coreS2a;
            vacCoreS1a = c.coreMaxPct * 35.0; vacCoreS1b = vacCoreS1a;
            vacCoreS2a = c.coreMaxPct * 50.0; vacCoreS2b = vacCoreS2a;
        }

        return new ShockRow
        {
            id = c.id, name = c.name, group = c.group,
            riskPct = c.riskPct * 100.0, coreMaxPct = c.coreMaxPct * 100.0,
            s1aLossPct = Math.Round(satS1 + coreS1a, 2),
            s1bLossPct = Math.Round(satS1 + coreS1b, 2),
            s2aLossPct = Math.Round(satS2 + coreS2a, 2),
            s2bLossPct = Math.Round(satS2 + coreS2b, 2),
            vacS1aLossPct = Math.Round(vacSatS1 + vacCoreS1a, 2),
            vacS1bLossPct = Math.Round(vacSatS1 + vacCoreS1b, 2),
            vacS2aLossPct = Math.Round(vacSatS2 + vacCoreS2a, 2),
            vacS2bLossPct = Math.Round(vacSatS2 + vacCoreS2b, 2)
        };
    }

    static CutoffAuditRow VerifyCutoff(
        string period, string cutoffDate, long cutoffMs, Cfg cfg, Metrics fullM,
        string[] syms, string dataDir, string filePrefix, string auditDir, string paxgPath, string gold1dPath,
        long startMs, int maxSlots, bool useRealFunding)
    {
        var btc1d = AggregateDaily(LoadCsv(Path.Combine(dataDir, filePrefix + "BTCUSDT_4h.csv"), cutoffMs));
        var coins = new List<CoinData>();
        foreach (var s in syms)
            coins.Add(BuildCoin(s, Path.Combine(dataDir, filePrefix + s + "_4h.csv"), useRealFunding ? Path.Combine(auditDir, "funding_" + s + ".csv") : null, btc1d, cutoffMs));
        var btcC = coins.First(x => x.sym == "BTCUSDT");
        var paxg = string.IsNullOrEmpty(paxgPath) ? null : BuildCoin("PAXGUSDT", paxgPath, null, btc1d, cutoffMs);
        var g1d  = string.IsNullOrEmpty(gold1dPath) ? null : BuildGoldDaily(gold1dPath, cutoffMs);

        var cutM = RunCfg(cfg, coins, btcC, paxg, g1d, startMs, cutoffMs, maxSlots, 0.0005, 0.0020, useRealFunding, 0.10, 0.05);

        var fullBefore = fullM.tradeList.Where(t => t.exitMs < cutoffMs).ToList();
        var cutBefore  = cutM.tradeList.Where(t => t.exitMs < cutoffMs).ToList();
        int tDiff = Math.Abs(fullBefore.Count - cutBefore.Count);
        double maxPnlDiff = 0.0;
        int nT = Math.Min(fullBefore.Count, cutBefore.Count);
        for (int i = 0; i < nT; i++)
        {
            double d = Math.Abs(fullBefore[i].pnl - cutBefore[i].pnl);
            if (d > maxPnlDiff) maxPnlDiff = d;
        }
        int cutDayKey = int.Parse(cutoffDate.Replace("-", ""));
        double maxEqDiff = 0.0;
        foreach (var kv in cutM.dailyEqMap)
        {
            if (kv.Key >= cutDayKey) continue;
            double fv;
            if (fullM.dailyEqMap.TryGetValue(kv.Key, out fv))
            {
                double d = Math.Abs(fv - kv.Value);
                if (d > maxEqDiff) maxEqDiff = d;
            }
        }
        return new CutoffAuditRow
        {
            period = period, cutoffDate = cutoffDate, cfgId = cfg.id,
            fullTrades = fullBefore.Count, cutTrades = cutBefore.Count, tradeDiff = tDiff,
            maxTradePnlDiff = Math.Round(maxPnlDiff, 8), maxDailyEqDiff = Math.Round(maxEqDiff, 8),
            passed = (tDiff == 0 && maxPnlDiff < 1e-6 && maxEqDiff < 1e-6)
        };
    }

    public static string RunAll(string longDir, string auditDir, string gold1dPath)
    {
        LookaheadViolations = 0;
        string[] core6 = { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "SUIUSDT", "LINKUSDT" };
        string[] oos10 = { "BTCUSDT", "ETHUSDT", "BNBUSDT", "XRPUSDT", "ADAUSDT", "LINKUSDT", "LTCUSDT", "TRXUSDT", "ETCUSDT", "XLMUSDT" };
        string paxgPath = Path.Combine(auditDir, "paxg_PAXGUSDT_4h.csv");

        var btc1dLong = AggregateDaily(LoadCsv(Path.Combine(longDir, "crypto_BTCUSDT_4h.csv"), 0));
        var c6 = new List<CoinData>();
        foreach (var s in core6)
            c6.Add(BuildCoin(s, Path.Combine(longDir, "crypto_" + s + "_4h.csv"), Path.Combine(auditDir, "funding_" + s + ".csv"), btc1dLong, 0));
        var btcLong = c6.First(x => x.sym == "BTCUSDT");
        var paxg4h = BuildCoin("PAXGUSDT", paxgPath, null, btc1dLong, 0);

        var btc1dOos = AggregateDaily(LoadCsv(Path.Combine(auditDir, "oos18_BTCUSDT_4h.csv"), 0));
        var oosCoins = new List<CoinData>();
        foreach (var s in oos10)
            oosCoins.Add(BuildCoin(s, Path.Combine(auditDir, "oos18_" + s + "_4h.csv"), null, btc1dOos, 0));
        var btcOos = oosCoins.First(x => x.sym == "BTCUSDT");
        var gold1d = BuildGoldDaily(gold1dPath, 0);

        long start21 = (long)(new DateTime(2021, 8, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        long end26   = (long)(new DateTime(2027, 1, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        long start18 = (long)(new DateTime(2018, 1, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
        long end21   = (long)(new DateTime(2021, 8, 1, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;

        var cands = new List<Cfg>
        {
            // Option A (6)
            new Cfg { id="A0_R075", name="A: 纯V7+0%现金(0.75%)", group="A_纯V7生息", riskPct=0.0075, idleApr=0.00, walletMode="NONE" },
            new Cfg { id="A0_R100", name="A: 纯V7+0%现金(1.00%)", group="A_纯V7生息", riskPct=0.0100, idleApr=0.00, walletMode="NONE" },
            new Cfg { id="A2_R075", name="A: 纯V7+2%保守生息(0.75%)", group="A_纯V7生息", riskPct=0.0075, idleApr=0.02, walletMode="NONE" },
            new Cfg { id="A2_R100", name="A: 纯V7+2%保守生息(1.00%)", group="A_纯V7生息", riskPct=0.0100, idleApr=0.02, walletMode="NONE" },
            new Cfg { id="A4_R075", name="A: 纯V7+4%生息(0.75%)", group="A_纯V7生息", riskPct=0.0075, idleApr=0.04, walletMode="NONE" },
            new Cfg { id="A4_R100", name="A: 纯V7+4%生息(1.00%)", group="A_纯V7生息", riskPct=0.0100, idleApr=0.04, walletMode="NONE" },

            // Option B: CASH1X (strict 1x wallet isolation + 0.10% fee + 0.05% slip)
            new Cfg { id="B_CASH1X_TR50_R075", name="B(1x隔离): 黄金趋势50%(0.75%)", group="B_黄金合规", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.50, coreTrendSwitch=true,  walletMode="CASH1X", spotFeeSide=0.0010, spotSlip=0.0005 },
            new Cfg { id="B_CASH1X_TR70_R075", name="B(1x隔离): 黄金趋势70%(0.75%)", group="B_黄金合规", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.70, coreTrendSwitch=true,  walletMode="CASH1X", spotFeeSide=0.0010, spotSlip=0.0005 },
            new Cfg { id="B_CASH1X_TR70_R100", name="B(1x隔离): 黄金趋势70%(1.00%)", group="B_黄金合规", riskPct=0.0100, coreAsset="GOLD", coreMaxPct=0.70, coreTrendSwitch=true,  walletMode="CASH1X", spotFeeSide=0.0010, spotSlip=0.0005 },
            new Cfg { id="B_CASH1X_AW50_R075", name="B(1x隔离): 黄金常驻50%(0.75%)", group="B_黄金合规", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.50, coreTrendSwitch=false, walletMode="CASH1X", spotFeeSide=0.0010, spotSlip=0.0005 },

            // Option B: PM85 (Portfolio Margin 85% PAXG collateral + 0.10% fee + 0.05% slip)
            new Cfg { id="B_PM85_TR50_R075", name="B(PM85): 黄金趋势50%(0.75%)", group="B_黄金合规", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.50, coreTrendSwitch=true,  walletMode="PM85", spotFeeSide=0.0010, spotSlip=0.0005 },
            new Cfg { id="B_PM85_TR70_R075", name="B(PM85): 黄金趋势70%(0.75%)", group="B_黄金合规", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.70, coreTrendSwitch=true,  walletMode="PM85", spotFeeSide=0.0010, spotSlip=0.0005 },
            new Cfg { id="B_PM85_TR70_R100", name="B(PM85): 黄金趋势70%(1.00%)", group="B_黄金合规", riskPct=0.0100, coreAsset="GOLD", coreMaxPct=0.70, coreTrendSwitch=true,  walletMode="PM85", spotFeeSide=0.0010, spotSlip=0.0005 },
            new Cfg { id="B_PM85_AW50_R075", name="B(PM85): 黄金常驻50%(0.75%)", group="B_黄金合规", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.50, coreTrendSwitch=false, walletMode="PM85", spotFeeSide=0.0010, spotSlip=0.0005 },

            // Legacy reference (unisolated 0.05% zero slip - for audit delta transparency only)
            new Cfg { id="B_ORIG_TR70_R075", name="B(原未隔离对照): 黄金趋势70%(0.75%)", group="B_原口径对照", riskPct=0.0075, coreAsset="GOLD", coreMaxPct=0.70, coreTrendSwitch=true, walletMode="ORIG_UNISOLATED", spotFeeSide=0.0005, spotSlip=0.0000 },

            // Option C (3 realistic references)
            new Cfg { id="C_15_SL8_R075", name="C(1x隔离): 装甲BTC15%-SL8(0.75%)", group="C_装甲BTC", riskPct=0.0075, coreAsset="BTC", coreMaxPct=0.15, coreTrendSwitch=true, coreBtcMutex=true, coreTrailSlPct=0.08, walletMode="CASH1X", spotFeeSide=0.0010, spotSlip=0.0005 },
            new Cfg { id="C_20_SL8_R075", name="C(1x隔离): 装甲BTC20%-SL8(0.75%)", group="C_装甲BTC", riskPct=0.0075, coreAsset="BTC", coreMaxPct=0.20, coreTrendSwitch=true, coreBtcMutex=true, coreTrailSlPct=0.08, walletMode="CASH1X", spotFeeSide=0.0010, spotSlip=0.0005 },
            new Cfg { id="C_20_SL8_R100", name="C(1x隔离): 装甲BTC20%-SL8(1.00%)", group="C_装甲BTC", riskPct=0.0100, coreAsset="BTC", coreMaxPct=0.20, coreTrendSwitch=true, coreBtcMutex=true, coreTrailSlPct=0.08, walletMode="CASH1X", spotFeeSide=0.0010, spotSlip=0.0005 }
        };

        var c6Real = new List<Metrics>();
        var c6Ext  = new List<Metrics>();
        var oos18  = new List<Metrics>();
        var boots  = new List<BootstrapStats>();
        var shocks = new List<ShockRow>();
        var summary = new List<SummaryRow>();

        var c6ById = new Dictionary<string, Metrics>();
        var oosById = new Dictionary<string, Metrics>();
        var cfgById = new Dictionary<string, Cfg>();

        foreach (var c in cands)
        {
            cfgById[c.id] = c;
            var mReal = RunCfg(c, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0020, true, 0.10, 0.05);
            var mExt  = RunCfg(c, c6, btcLong, paxg4h, null, start21, end26, 3, 0.0005, 0.0050, true, 0.10, 0.05);
            var mOos  = RunCfg(c, oosCoins, btcOos, null, gold1d, start18, end21, 3, 0.0005, 0.0020, false, 0.10, 0.05);
            var bt    = RunDailyBlockBootstrap(mReal, 10000, 1825, 30, 42);
            var sk    = ComputeSingleStandardShock(c);

            c6ById[c.id] = mReal; oosById[c.id] = mOos;
            c6Real.Add(mReal); c6Ext.Add(mExt); oos18.Add(mOos); boots.Add(bt); shocks.Add(sk);
            summary.Add(new SummaryRow
            {
                id = c.id, name = c.name, group = c.group, walletMode = c.walletMode,
                passDualDd25 = (mReal.maxDdPct <= 25.0 && mOos.maxDdPct <= 25.0),
                c6RetPct = mReal.retPct, c6CagrPct = mReal.cagrPct, c6DdPct = mReal.maxDdPct, c6IntraDdPct = mReal.intradayMaxDdPct,
                c6UwMonths = mReal.maxUwMonths, c6Calmar = mReal.calmar, c6Sharpe = mReal.sharpe,
                minFutWalletPct = mReal.minFutWalletPct, peakEffFutLev = mReal.peakEffFutLev,
                extRetPct = mExt.retPct, extSharpe = mExt.sharpe,
                oosRetPct = mOos.retPct, oosCagrPct = mOos.cagrPct, oosDdPct = mOos.maxDdPct, oosSharpe = mOos.sharpe,
                y2018Pct = mOos.yearlyRet.ContainsKey("2018") ? mOos.yearlyRet["2018"] : 0.0,
                y2021H2Pct = mReal.yearlyRet.ContainsKey("2021") ? mReal.yearlyRet["2021"] : 0.0,
                dd312Pct = mOos.dd312Pct, dd519Pct = mOos.dd519Pct,
                bootDdMed = bt.ddMed, bootDdP95 = bt.ddP95, bootPDd25 = bt.pDd25, bootPDd30 = bt.pDd30, bootPDd35 = bt.pDd35,
                s2aLossPct = sk.s2aLossPct, s2bLossPct = sk.s2bLossPct, vacS2aLossPct = sk.vacS2aLossPct, vacS2bLossPct = sk.vacS2bLossPct
            });
        }

        // Physical Future-Data Deletion Cutoff Audit (5 cutoffs across both periods!)
        var cutoffs = new List<CutoffAuditRow>();
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        foreach (var cdStr in new[] { "2023-01-01", "2024-07-01", "2025-07-01" })
        {
            long cms = (long)(DateTime.ParseExact(cdStr, "yyyy-MM-dd", CultureInfo.InvariantCulture) - epoch).TotalMilliseconds;
            foreach (var cid in new[] { "A4_R075", "A4_R100", "B_CASH1X_TR70_R075" })
                cutoffs.Add(VerifyCutoff("2021-2026", cdStr, cms, cfgById[cid], c6ById[cid], core6, longDir, "crypto_", auditDir, paxgPath, null, start21, 3, true));
        }
        foreach (var cdStr in new[] { "2019-07-01", "2020-07-01" })
        {
            long cms = (long)(DateTime.ParseExact(cdStr, "yyyy-MM-dd", CultureInfo.InvariantCulture) - epoch).TotalMilliseconds;
            cutoffs.Add(VerifyCutoff("2018-2021", cdStr, cms, cfgById["B_CASH1X_TR70_R075"], oosById["B_CASH1X_TR70_R075"], oos10, auditDir, "oos18_", auditDir, null, gold1dPath, start18, 3, false));
        }

        foreach (var x in c6Real) { x.dailyRets = null; x.dailyEqMap = null; x.tradeList = null; }
        foreach (var x in c6Ext)  { x.dailyRets = null; x.dailyEqMap = null; x.tradeList = null; }
        foreach (var x in oos18)  { x.dailyRets = null; x.dailyEqMap = null; x.tradeList = null; }

        var res = new Dictionary<string, object>
        {
            { "lookaheadViolations", LookaheadViolations },
            { "cutoff_audit", cutoffs },
            { "summary", summary },
            { "c6_real_funding", c6Real },
            { "c6_extreme_slip", c6Ext },
            { "oos_2018_2021", oos18 },
            { "bootstrap_10k_daily30", boots },
            { "black_swan_shock_single_std", shocks }
        };
        return new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Serialize(res);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions", "System.Core" -Language CSharp
$json = [CryptoAbcPkV2Engine]::RunAll($LongDir, $AuditDir, $Gold1dPath)
Set-Content -Path $OutJson -Value $json -Encoding UTF8

$obj = $json | ConvertFrom-Json
Write-Host "=== LookaheadViolations: $($obj.lookaheadViolations) ==="
$g0c6 = $obj.c6_real_funding | Where-Object { $_.id -eq "A0_R100" }
$g0oos = $obj.oos_2018_2021 | Where-Object { $_.id -eq "A0_R100" }
Write-Host "=== GATE 0 (A0_R100): C6=$($g0c6.trades) / $($g0c6.retPct)% / DD=$($g0c6.maxDdPct)% / Sh=$($g0c6.sharpe) | OOS=$($g0oos.trades) / $($g0oos.retPct)% / DD=$($g0oos.maxDdPct)% / Sh=$($g0oos.sharpe) ==="

Write-Host "`n--- 0. PHYSICAL FUTURE-DATA DELETION CUTOFF AUDIT ---"
$obj.cutoff_audit | Format-Table period, cutoffDate, cfgId, fullTrades, cutTrades, tradeDiff, maxTradePnlDiff, maxDailyEqDiff, passed -AutoSize

Write-Host "`n--- 1. REAL HISTORICAL PK SUMMARY (WALLET ISOLATION + REAL SPOT FRICTION) ---"
$obj.summary | Format-Table id, passDualDd25, c6RetPct, c6CagrPct, c6DdPct, c6UwMonths, c6Calmar, c6Sharpe, minFutWalletPct, peakEffFutLev, oosRetPct, oosDdPct, oosSharpe -AutoSize

Write-Host "`n--- 2. DAILY 30-DAY MOVING BLOCK BOOTSTRAP (10,000x, 5Y) ---"
$obj.bootstrap_10k_daily30 | Format-Table id, cagrP5, cagrMed, ddMed, ddP95, pDd20, pDd25, pDd30, pDd35, pDd40 -AutoSize

Write-Host "`n--- 3. SINGLE-STANDARD DUAL-TRACK BLACK SWAN SHOCK (% Equity Loss) ---"
$obj.black_swan_shock_single_std | Format-Table id, s1aLossPct, s1bLossPct, s2aLossPct, s2bLossPct, vacS1aLossPct, vacS2aLossPct, vacS2bLossPct -AutoSize
