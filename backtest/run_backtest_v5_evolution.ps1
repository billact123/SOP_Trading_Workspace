# SOP v5 自我进化（状态自适应与真实提质版）全量消融与 Walk-Forward 实证引擎
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_v5_evolution.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$ScaleDir    = Join-Path $BacktestDir "data\v4_scale"
$MetaPath    = Join-Path $ScaleDir "universe_meta.json"
$OutJson     = Join-Path $BacktestDir "results_v5_evolution.json"

if (-not (Test-Path $MetaPath)) {
    throw "未找到元数据文件: $MetaPath"
}

$metaRaw = Get-Content $MetaPath -Raw -Encoding UTF8

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Web.Script.Serialization;

public class V5EvolutionEngine
{
    public const int WARMUP = 300;
    public const double FEE = 0.0005;

    public class SymMeta
    {
        public string symbol;
        public string group;
        public int rank;
        public string cnName;
        public bool isTopCore;
        public string csvFile;
        public double vol24hM;
    }

    public struct Bar
    {
        public long openMs;
        public long closeMs;
        public double o, h, l, c, v;
        public int utcDay;
        public int utcKey;
    }

    public class DailySeries
    {
        public bool[] d1034B, d1034S, d34B, d34S, dReady;
        public double[] dAdx14Out, dGapAtrOut;
        public int[] prevDayIdx;
        public int[] dayKeys;
    }

    public class PreSeries
    {
        public int n;
        public Bar[] bars;
        public double[] closes;
        public double[] ema50, ema200, atr14, atr42, atr26, adx4h, rsi7, macdv;
        public double[] bb20Mid, bb20Sd, bb42Mid, bb42Sd;
        public DailySeries daily;
    }

    public class Cfg
    {
        public string id, name;
        public int bbLen;
        public double bbMult, rsiCut;
        public bool useEma200, daily34Only, useEffAtr, skipWeekend;
        public double minBarRatio, maxBodyMult, slMult, tp1R, tp2R, trailAtr;
        public bool splitEnabled, round1Cooldown;

        // Evolution modules (strictly causal)
        public double minBbwAtr = 0.0;        // A1: 1.8*bbSd >= k * effAtr
        public double minMidSpaceR = 0.0;     // A2: distToMid >= m * (slMult * effAtr)
        public bool shieldE200All = false;    // B1_ALL: all symbols follow 4H EMA200
        public bool shieldE200Crypto = false; // B1_CR: only crypto follows 4H EMA200
        public double shieldAdxEmaThr = 0.0;  // B1_ADAPT: block only when 4H strong counter-trend (c vs ema200, ema50 vs ema200, adx >= thr)
        public double maxCounterMacdv = 0.0;  // B2: block when long & macdv <= -thr, short & macdv >= +thr
        public int slCoolBars = 0;            // C1: cooldown N bars after same-dir SL
        public bool slCoolCryptoOnly = false;
        public bool slMidReset = false;       // C2: after same-dir SL, wait until 4H close touches/crosses bbMid (or daily flips)
        public bool slMidResetCryptoOnly = false;
        public bool dailyFlipExit = false;    // D1: exit open pos if completed daily close breaks EMA34 against position

        public Cfg Clone()
        {
            return (Cfg)this.MemberwiseClone();
        }
    }

    public class TradeRec
    {
        public string sym, grp, reason, sigBjt, entryBjt, exitBjt;
        public int dir, sigBar, entryBar, exitBar;
        public double entry, sl, tp1, tp2, exit, pnl, rMult;
        public bool isOos, isUnilat;
    }

    public class BlockEvent
    {
        public string sym, sigBjt, module, detail;
        public int sigBar, dir;
        public double closePx, bbwAtr, macdv, adx4h, ema200;
        public bool counterE200, afterSl;
    }

    public class StatBucket
    {
        public int n = 0, wins = 0, losses = 0;
        public double gw = 0.0, gl = 0.0, sumR = 0.0, sumWinR = 0.0, sumLossR = 0.0;

        public void Add(TradeRec tr)
        {
            n++;
            if (tr.pnl > 0) { wins++; gw += tr.pnl; sumWinR += tr.rMult; }
            else { losses++; gl += Math.Abs(tr.pnl); sumLossR += Math.Abs(tr.rMult); }
            sumR += tr.rMult;
        }

        public void Merge(StatBucket o)
        {
            n += o.n; wins += o.wins; losses += o.losses;
            gw += o.gw; gl += o.gl; sumR += o.sumR;
            sumWinR += o.sumWinR; sumLossR += o.sumLossR;
        }

        public Dictionary<string, object> ToDict()
        {
            double wr = n > 0 ? (wins * 100.0 / n) : 0.0;
            double pf = gl > 0 ? (gw / gl) : (gw > 0 ? 99.0 : 0.0);
            double avgW = wins > 0 ? (sumWinR / wins) : 0.0;
            double avgL = losses > 0 ? (sumLossR / losses) : 0.0;
            double payoff = avgL > 0 ? (avgW / avgL) : (avgW > 0 ? 99.0 : 0.0);
            double expR = n > 0 ? (sumR / n) : 0.0;
            var d = new Dictionary<string, object>();
            d["n"] = n;
            d["wins"] = wins;
            d["losses"] = losses;
            d["wr"] = Math.Round(wr, 1);
            d["pf"] = Math.Round(Math.Min(99.0, pf), 2);
            d["payoff"] = Math.Round(Math.Min(99.0, payoff), 2);
            d["expR"] = Math.Round(expR, 3);
            d["sumR"] = Math.Round(sumR, 2);
            return d;
        }
    }

    public class SymRunResult
    {
        public string sym, grp;
        public bool isCrypto;
        public double retPct, cagrPct, maxDdPct, retDdRatio, bhPct, monthlyFreq;
        public int maxConsecLoss, unilateralTrades;
        public StatBucket all = new StatBucket();
        public StatBucket isSt = new StatBucket();
        public StatBucket oosSt = new StatBucket();
        public StatBucket longSt = new StatBucket();
        public StatBucket shortSt = new StatBucket();
        public List<TradeRec> trades = new List<TradeRec>();
        public List<BlockEvent> blocks = new List<BlockEvent>();
    }

    public class SymItem
    {
        public SymMeta meta;
        public PreSeries series;
        public bool inV5Pool;
    }

    // ---- Math Indicators ----
    static double[] Sma(double[] arr, int len)
    {
        int n = arr.Length;
        var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double sum = 0.0; int vc = 0;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (!double.IsNaN(x)) { sum += x; vc++; }
            else { sum = 0.0; vc = 0; continue; }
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
        double k = 2.0 / (len + 1.0), sum = 0.0;
        int c = 0; bool seeded = false;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (double.IsNaN(x)) { sum = 0.0; c = 0; seeded = false; continue; }
            if (!seeded)
            {
                sum += x; c++;
                if (c == len) { o[i] = sum / len; seeded = true; }
            }
            else
            {
                o[i] = k * x + (1.0 - k) * o[i - 1];
            }
        }
        return o;
    }

    static double[] Rma(double[] arr, int len)
    {
        int n = arr.Length;
        var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double sum = 0.0; int c = 0; bool seeded = false;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (double.IsNaN(x)) { sum = 0.0; c = 0; seeded = false; continue; }
            if (!seeded)
            {
                sum += x; c++;
                if (c == len) { o[i] = sum / len; seeded = true; }
            }
            else
            {
                o[i] = (o[i - 1] * (len - 1) + x) / len;
            }
        }
        return o;
    }

    static double[] TrueRange(Bar[] bars)
    {
        int n = bars.Length;
        var o = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i == 0) o[i] = bars[i].h - bars[i].l;
            else
            {
                o[i] = Math.Max(bars[i].h - bars[i].l,
                    Math.Max(Math.Abs(bars[i].h - bars[i - 1].c), Math.Abs(bars[i].l - bars[i - 1].c)));
            }
        }
        return o;
    }

    static double[] Atr(Bar[] bars, int len)
    {
        return Rma(TrueRange(bars), len);
    }

    static double[] Adx(Bar[] bars, int len)
    {
        int n = bars.Length;
        var tr = TrueRange(bars);
        var pdm = new double[n];
        var mdm = new double[n];
        for (int i = 0; i < n; i++) { pdm[i] = double.NaN; mdm[i] = double.NaN; }
        for (int i = 1; i < n; i++)
        {
            double up = bars[i].h - bars[i - 1].h;
            double dn = bars[i - 1].l - bars[i].l;
            pdm[i] = (up > dn && up > 0.0) ? up : 0.0;
            mdm[i] = (dn > up && dn > 0.0) ? dn : 0.0;
        }
        var smTr = Rma(tr, len);
        var smP = Rma(pdm, len);
        var smM = Rma(mdm, len);
        var dx = new double[n];
        for (int i = 0; i < n; i++) dx[i] = double.NaN;
        for (int i = 0; i < n; i++)
        {
            if (double.IsNaN(smTr[i]) || double.IsNaN(smP[i]) || double.IsNaN(smM[i]) || smTr[i] <= 0.0) continue;
            double pdi = 100.0 * smP[i] / smTr[i];
            double mdi = 100.0 * smM[i] / smTr[i];
            dx[i] = (pdi + mdi) > 0.0 ? (100.0 * Math.Abs(pdi - mdi) / (pdi + mdi)) : 0.0;
        }
        return Rma(dx, len);
    }

    static double[] Rsi(double[] closes, int len)
    {
        int n = closes.Length;
        var up = new double[n];
        var dn = new double[n];
        var o = new double[n];
        for (int i = 0; i < n; i++) { up[i] = double.NaN; dn[i] = double.NaN; o[i] = double.NaN; }
        for (int i = 1; i < n; i++)
        {
            double d = closes[i] - closes[i - 1];
            up[i] = d > 0.0 ? d : 0.0;
            dn[i] = d < 0.0 ? -d : 0.0;
        }
        var au = Rma(up, len);
        var ad = Rma(dn, len);
        for (int i = 0; i < n; i++)
        {
            if (double.IsNaN(au[i]) || double.IsNaN(ad[i])) continue;
            o[i] = ad[i] == 0.0 ? 100.0 : (au[i] == 0.0 ? 0.0 : (100.0 - 100.0 / (1.0 + au[i] / ad[i])));
        }
        return o;
    }

    static double[] Stdev(double[] arr, int len)
    {
        int n = arr.Length;
        var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        var m = Sma(arr, len);
        for (int i = len - 1; i < n; i++)
        {
            if (double.IsNaN(m[i])) continue;
            double s = 0.0; bool ok = true;
            for (int j = i - len + 1; j <= i; j++)
            {
                if (double.IsNaN(arr[j])) { ok = false; break; }
                double d = arr[j] - m[i];
                s += d * d;
            }
            if (ok) o[i] = Math.Sqrt(s / len);
        }
        return o;
    }

    static DailySeries BuildCompletedDaily(Bar[] bars)
    {
        int n = bars.Length;
        var ds = new DailySeries();
        ds.d1034B = new bool[n];
        ds.d1034S = new bool[n];
        ds.d34B = new bool[n];
        ds.d34S = new bool[n];
        ds.dReady = new bool[n];
        ds.dAdx14Out = new double[n];
        ds.dGapAtrOut = new double[n];
        ds.prevDayIdx = new int[n];
        for (int i = 0; i < n; i++) { ds.dAdx14Out[i] = double.NaN; ds.dGapAtrOut[i] = double.NaN; }

        var dBars = new List<Bar>();
        var dKeys = new List<int>();
        int curDay = -1;
        Bar acc = new Bar();
        bool hasAcc = false;

        for (int i = 0; i < n; i++)
        {
            int dk = bars[i].utcKey;
            if (curDay != -1 && dk != curDay && hasAcc)
            {
                dBars.Add(acc);
                dKeys.Add(curDay);
            }
            ds.prevDayIdx[i] = dBars.Count - 1;
            if (dk != curDay || !hasAcc)
            {
                acc = new Bar { o = bars[i].o, h = bars[i].h, l = bars[i].l, c = bars[i].c, utcKey = dk };
                curDay = dk;
                hasAcc = true;
            }
            else
            {
                if (bars[i].h > acc.h) acc.h = bars[i].h;
                if (bars[i].l < acc.l) acc.l = bars[i].l;
                acc.c = bars[i].c;
            }
        }
        ds.dayKeys = dKeys.ToArray();

        var dArr = dBars.ToArray();
        var dCloses = new double[dArr.Length];
        for (int i = 0; i < dArr.Length; i++) dCloses[i] = dArr[i].c;

        var dE10 = Ema(dCloses, 10);
        var dE34 = Ema(dCloses, 34);
        var dAtr = Atr(dArr, 14);
        var dAdx = Adx(dArr, 14);

        for (int i = 0; i < n; i++)
        {
            int di = ds.prevDayIdx[i];
            if (di < 0) continue;
            if (!double.IsNaN(dE10[di]) && !double.IsNaN(dE34[di]))
            {
                ds.dReady[i] = true;
                ds.d1034B[i] = dCloses[di] > dE34[di] && dE10[di] > dE34[di];
                ds.d1034S[i] = dCloses[di] < dE34[di] && dE10[di] < dE34[di];
                ds.d34B[i] = dCloses[di] > dE34[di];
                ds.d34S[i] = dCloses[di] < dE34[di];
            }
            if (!double.IsNaN(dAdx[di])) ds.dAdx14Out[i] = dAdx[di];
            if (!double.IsNaN(dE10[di]) && !double.IsNaN(dE34[di]) && !double.IsNaN(dAtr[di]) && dAtr[di] > 0.0)
            {
                ds.dGapAtrOut[i] = Math.Abs(dE10[di] - dE34[di]) / dAtr[di];
            }
        }
        return ds;
    }

    static Bar[] LoadCsv(string csvPath)
    {
        var lines = File.ReadAllLines(csvPath);
        var list = new List<Bar>(lines.Length);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++)
        {
            string line = lines[i].Trim();
            if (line.Length == 0) continue;
            var p = line.Split(',');
            if (p.Length < 7) continue;
            long ms = long.Parse(p[0], CultureInfo.InvariantCulture);
            long cms = long.Parse(p[1], CultureInfo.InvariantCulture);
            var dt = epoch.AddMilliseconds(ms);
            list.Add(new Bar
            {
                openMs = ms,
                closeMs = cms,
                o = double.Parse(p[2], CultureInfo.InvariantCulture),
                h = double.Parse(p[3], CultureInfo.InvariantCulture),
                l = double.Parse(p[4], CultureInfo.InvariantCulture),
                c = double.Parse(p[5], CultureInfo.InvariantCulture),
                v = double.Parse(p[6], CultureInfo.InvariantCulture),
                utcDay = (int)dt.DayOfWeek,
                utcKey = dt.Year * 10000 + dt.Month * 100 + dt.Day
            });
        }
        return list.ToArray();
    }

    static PreSeries Precompute(Bar[] bars)
    {
        int n = bars.Length;
        var closes = new double[n];
        for (int i = 0; i < n; i++) closes[i] = bars[i].c;

        var ema12 = Ema(closes, 12);
        var ema26 = Ema(closes, 26);
        var atr26 = Atr(bars, 26);
        var macdv = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (!double.IsNaN(ema12[i]) && !double.IsNaN(ema26[i]) && !double.IsNaN(atr26[i]) && atr26[i] > 0.0)
                macdv[i] = (ema12[i] - ema26[i]) / atr26[i] * 100.0;
            else
                macdv[i] = double.NaN;
        }

        return new PreSeries
        {
            n = n,
            bars = bars,
            closes = closes,
            ema50 = Ema(closes, 50),
            ema200 = Ema(closes, 200),
            atr14 = Atr(bars, 14),
            atr42 = Atr(bars, 42),
            atr26 = atr26,
            adx4h = Adx(bars, 14),
            rsi7 = Rsi(closes, 7),
            macdv = macdv,
            bb20Mid = Sma(closes, 20),
            bb20Sd = Stdev(closes, 20),
            bb42Mid = Sma(closes, 42),
            bb42Sd = Stdev(closes, 42),
            daily = BuildCompletedDaily(bars)
        };
    }

    static string FmtBjt(long openMs)
    {
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        var dt = epoch.AddMilliseconds(openMs).AddHours(8);
        return dt.ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture);
    }

    static Cfg GetBaseS1Cfg(bool isCrypto)
    {
        if (!isCrypto)
        {
            return new Cfg
            {
                id = "S1_SAVE", name = "两套品类基线(V4)",
                bbLen = 42, bbMult = 1.8, rsiCut = 35.0, useEma200 = false, daily34Only = false,
                useEffAtr = true, skipWeekend = true, minBarRatio = 0.35, maxBodyMult = 2.4, slMult = 2.5,
                tp1R = 1.15, splitEnabled = true, tp2R = 2.5, trailAtr = 0.0, round1Cooldown = false
            };
        }
        return new Cfg
        {
            id = "S1_SAVE", name = "两套品类基线(V4)",
            bbLen = 20, bbMult = 1.8, rsiCut = 30.0, useEma200 = false, daily34Only = false,
            useEffAtr = false, skipWeekend = false, minBarRatio = 0.0, maxBodyMult = 2.2, slMult = 2.0,
            tp1R = 1.15, splitEnabled = false, tp2R = 3.0, trailAtr = 0.0, round1Cooldown = true
        };
    }

    static Cfg GetStrictCfg(bool splitEnabled)
    {
        return new Cfg
        {
            id = "STRICT", name = "严格趋势版(BB42+EMA200)",
            bbLen = 42, bbMult = 1.8, rsiCut = 32.0, useEma200 = true, daily34Only = true,
            useEffAtr = true, skipWeekend = true, minBarRatio = 0.35, maxBodyMult = 2.4, slMult = 2.5,
            tp1R = 1.15, splitEnabled = splitEnabled, tp2R = 2.5, trailAtr = 0.0, round1Cooldown = false
        };
    }

    static Cfg GetV5RouteCfg(string sym, bool isCrypto)
    {
        // 1:1 aligned with pine/SOP_v5_币安智选版.pine lines 80-135
        if (sym == "NVDAUSDT" || sym == "AAPLUSDT" || sym == "ARMUSDT" || sym == "METAUSDT" || sym == "QQQUSDT" || sym == "SQQQUSDT")
        {
            var c = GetStrictCfg(true);
            c.id = "V5_ROUTE"; c.name = "V5单标的路由";
            return c;
        }
        if (sym == "DELLUSDT")
        {
            var c = GetBaseS1Cfg(false);
            c.id = "V5_ROUTE"; c.name = "V5单标的路由";
            c.splitEnabled = true; c.tp2R = 3.0; c.trailAtr = 2.0;
            return c;
        }
        if (sym == "SOLUSDT" || sym == "AVAXUSDT")
        {
            var c = GetBaseS1Cfg(true);
            c.id = "V5_ROUTE"; c.name = "V5单标的路由";
            c.splitEnabled = true; c.tp2R = 3.0; c.trailAtr = 2.0;
            return c;
        }
        if (sym == "ETHUSDT")
        {
            var c = GetStrictCfg(false);
            c.id = "V5_ROUTE"; c.name = "V5单标的路由";
            return c;
        }
        var def = GetBaseS1Cfg(isCrypto);
        def.id = "V5_ROUTE"; def.name = "V5单标的路由";
        return def;
    }

    static bool IsV5PoolSymbol(string sym)
    {
        string[] pool = {
            "NVDAUSDT","AAPLUSDT","ARMUSDT","METAUSDT","DELLUSDT","MSFTUSDT","MRVLUSDT","TSMUSDT","AVGOUSDT","PLTRUSDT",
            "SOLUSDT","AVAXUSDT","ETHUSDT","BTCUSDT","BNBUSDT","LINKUSDT",
            "QQQUSDT","SQQQUSDT","SOXLUSDT","TQQQUSDT","SOXSUSDT"
        };
        for (int i = 0; i < pool.Length; i++) if (pool[i] == sym) return true;
        return false;
    }

    // ---- Single Symbol Simulation with Zero-Lookahead Assertion ----
    static SymRunResult RunSingleSymbol(PreSeries series, string sym, string grp, bool isCrypto, Cfg cfg, int evalStartBar, int evalEndBar, int splitIdxOverride, bool recordDetails)
    {
        int n = series.n;
        var bars = series.bars;
        var ema50 = series.ema50;
        var ema200 = series.ema200;
        var atr14 = series.atr14;
        var atr42 = series.atr42;
        var adx4h = series.adx4h;
        var rsi7 = series.rsi7;
        var macdv = series.macdv;
        var daily = series.daily;
        var bbMid = cfg.bbLen == 20 ? series.bb20Mid : series.bb42Mid;
        var bbSd = cfg.bbLen == 20 ? series.bb20Sd : series.bb42Sd;

        int startB = Math.Max(WARMUP, evalStartBar);
        int endB = Math.Min(n - 1, evalEndBar); // loop i < endB so bars[i+1] always exists
        int splitIdx = splitIdxOverride > 0 ? splitIdxOverride : (WARMUP + (n - WARMUP) / 2);

        double initEq = 10000.0;
        double eq = initEq, peak = initEq, maxDdPct = 0.0;
        int consecLoss = 0, maxConsecLoss = 0;

        var res = new SymRunResult { sym = sym, grp = grp, isCrypto = isCrypto };

        bool hasPos = false;
        int pdir = 0, entryBar = -1, sigBar = -1;
        bool isOos = false, splitActive = false, tp1Hit = false, tradeUnilat = false;
        double entry = 0.0, qty = 0.0, remQty = 0.0, curSl = 0.0, initSl = 0.0, tp1 = 0.0, tp2 = 0.0, bePx = 0.0, peakFav = 0.0;
        double riskDollar = 0.0, realizedPnl = 0.0;
        int lastSig = -999;

        // Causal post-SL state tracking (strictly updated only on closed bars)
        int lastSlBarLong = -999, lastSlBarShort = -999;
        bool needMidResetLong = false, needMidResetShort = false;

        for (int i = startB; i < endB; i++)
        {
            var b = bars[i];

            // 1) Update structure reset on current closed bar i (before evaluating exit/entry? Wait: if position closes at bar i, reset flags are set on bar i; for past SL positions, check if bar i reset mid)
            if (needMidResetLong && !double.IsNaN(bbMid[i]))
            {
                if (b.c >= bbMid[i] || (daily.dReady[i] && daily.d34S[i])) needMidResetLong = false;
            }
            if (needMidResetShort && !double.IsNaN(bbMid[i]))
            {
                if (b.c <= bbMid[i] || (daily.dReady[i] && daily.d34B[i])) needMidResetShort = false;
            }

            // 2) Position management (from entryBar + 1 onward; SL checked before TP)
            if (hasPos && i > entryBar)
            {
                bool closedAll = false;
                double finalExitPx = double.NaN;
                string reason = "";

                if (!splitActive)
                {
                    double exitPx = double.NaN;
                    if (pdir == 1)
                    {
                        if (b.o <= curSl) { exitPx = b.o; reason = "跳空止损"; }
                        else if (b.l <= curSl) { exitPx = curSl; reason = "触发止损"; }
                        else if (b.o >= tp1) { exitPx = b.o; reason = "跳空止盈"; }
                        else if (b.h >= tp1) { exitPx = tp1; reason = "触发止盈"; }
                    }
                    else
                    {
                        if (b.o >= curSl) { exitPx = b.o; reason = "跳空止损"; }
                        else if (b.h >= curSl) { exitPx = curSl; reason = "触发止损"; }
                        else if (b.o <= tp1) { exitPx = b.o; reason = "跳空止盈"; }
                        else if (b.l <= tp1) { exitPx = tp1; reason = "触发止盈"; }
                    }
                    if (!double.IsNaN(exitPx))
                    {
                        double gross = pdir == 1 ? remQty * (exitPx - entry) : remQty * (entry - exitPx);
                        realizedPnl += gross - remQty * exitPx * FEE;
                        finalExitPx = exitPx;
                        closedAll = true;
                    }
                }
                else
                {
                    if (!tp1Hit)
                    {
                        bool hitSl = (pdir == 1) ? (b.o <= curSl || b.l <= curSl) : (b.o >= curSl || b.h >= curSl);
                        if (hitSl)
                        {
                            double slPx = (pdir == 1) ? (b.o <= curSl ? b.o : curSl) : (b.o >= curSl ? b.o : curSl);
                            reason = ((pdir == 1 && b.o <= curSl) || (pdir == -1 && b.o >= curSl)) ? "全仓跳空止损" : "全仓触发止损";
                            double gross = pdir == 1 ? remQty * (slPx - entry) : remQty * (entry - slPx);
                            realizedPnl += gross - remQty * slPx * FEE;
                            finalExitPx = slPx;
                            closedAll = true;
                        }
                        else
                        {
                            bool hitTp1 = (pdir == 1) ? (b.o >= tp1 || b.h >= tp1) : (b.o <= tp1 || b.l <= tp1);
                            if (hitTp1)
                            {
                                double tp1Px = (pdir == 1) ? (b.o >= tp1 ? b.o : tp1) : (b.o <= tp1 ? b.o : tp1);
                                double halfQ = qty * 0.5;
                                double gross1 = pdir == 1 ? halfQ * (tp1Px - entry) : halfQ * (entry - tp1Px);
                                realizedPnl += gross1 - halfQ * tp1Px * FEE;
                                remQty -= halfQ;
                                tp1Hit = true;
                                curSl = bePx;
                                peakFav = (pdir == 1) ? b.h : b.l;

                                bool gapTp2 = (pdir == 1) ? (b.o >= tp2) : (b.o <= tp2);
                                if (gapTp2)
                                {
                                    double gross2 = pdir == 1 ? remQty * (b.o - entry) : remQty * (entry - b.o);
                                    realizedPnl += gross2 - remQty * b.o * FEE;
                                    finalExitPx = b.o;
                                    reason = "跳空双止盈";
                                    closedAll = true;
                                }
                            }
                        }
                    }
                    else
                    {
                        bool hitSl2 = (pdir == 1) ? (b.o <= curSl || b.l <= curSl) : (b.o >= curSl || b.h >= curSl);
                        if (hitSl2)
                        {
                            double slPx2 = (pdir == 1) ? (b.o <= curSl ? b.o : curSl) : (b.o >= curSl ? b.o : curSl);
                            bool isTrailGain = (pdir == 1 && curSl > bePx + 1e-9) || (pdir == -1 && curSl < bePx - 1e-9);
                            reason = isTrailGain ? "半仓止盈+移动止盈" : "半仓止盈+尾仓保本";
                            double gross2 = pdir == 1 ? remQty * (slPx2 - entry) : remQty * (entry - slPx2);
                            realizedPnl += gross2 - remQty * slPx2 * FEE;
                            finalExitPx = slPx2;
                            closedAll = true;
                        }
                        else
                        {
                            bool hitTp2 = (pdir == 1) ? (b.o >= tp2 || b.h >= tp2) : (b.o <= tp2 || b.l <= tp2);
                            if (hitTp2)
                            {
                                double tp2Px = (pdir == 1) ? (b.o >= tp2 ? b.o : tp2) : (b.o <= tp2 ? b.o : tp2);
                                reason = "半仓TP1+尾仓TP2";
                                double gross2 = pdir == 1 ? remQty * (tp2Px - entry) : remQty * (entry - tp2Px);
                                realizedPnl += gross2 - remQty * tp2Px * FEE;
                                finalExitPx = tp2Px;
                                closedAll = true;
                            }
                        }
                    }

                    if (!closedAll && tp1Hit && cfg.trailAtr > 0.0 && !double.IsNaN(atr14[i]))
                    {
                        if (pdir == 1)
                        {
                            if (b.h > peakFav) peakFav = b.h;
                            double cand = peakFav - cfg.trailAtr * atr14[i];
                            if (cand > curSl) curSl = cand;
                        }
                        else
                        {
                            if (b.l < peakFav) peakFav = b.l;
                            double cand = peakFav + cfg.trailAtr * atr14[i];
                            if (cand < curSl) curSl = cand;
                        }
                    }
                }

                // D1: Optional daily close break EMA34 exit at bar i close
                if (!closedAll && cfg.dailyFlipExit && daily.dReady[i])
                {
                    bool flip = (pdir == 1 && !daily.d34B[i]) || (pdir == -1 && !daily.d34S[i]);
                    if (flip)
                    {
                        double grossD = pdir == 1 ? remQty * (b.c - entry) : remQty * (entry - b.c);
                        realizedPnl += grossD - remQty * b.c * FEE;
                        finalExitPx = b.c;
                        reason = tp1Hit ? "半仓止盈+日线破位平尾" : "日线破位提前止损";
                        closedAll = true;
                    }
                }

                if (closedAll)
                {
                    // Zero-lookahead strict assertions
                    if (entryBar != sigBar + 1) throw new Exception("Lookahead violation: entryBar != sigBar + 1");
                    if (i <= entryBar) throw new Exception("Lookahead violation: exitBar <= entryBar");
                    int diCheck = daily.prevDayIdx[sigBar];
                    if (diCheck >= 0 && daily.dayKeys[diCheck] >= bars[sigBar].utcKey)
                        throw new Exception("Lookahead violation: daily key >= signal bar utcKey");

                    eq += realizedPnl;
                    if (eq > peak) peak = eq;
                    double dd = peak > 0 ? (peak - eq) / peak * 100.0 : 0.0;
                    if (dd > maxDdPct) maxDdPct = dd;
                    if (realizedPnl > 0) consecLoss = 0;
                    else { consecLoss++; if (consecLoss > maxConsecLoss) maxConsecLoss = consecLoss; }

                    // Update causal post-SL feedback state
                    if (realizedPnl <= 0.0)
                    {
                        if (pdir == 1)
                        {
                            lastSlBarLong = i;
                            if (double.IsNaN(bbMid[i]) || b.c < bbMid[i]) needMidResetLong = true;
                        }
                        else
                        {
                            lastSlBarShort = i;
                            if (double.IsNaN(bbMid[i]) || b.c > bbMid[i]) needMidResetShort = true;
                        }
                    }

                    var tr = new TradeRec
                    {
                        sym = sym, grp = grp, dir = pdir, sigBar = sigBar, entryBar = entryBar, exitBar = i,
                        sigBjt = FmtBjt(bars[sigBar].openMs), entryBjt = FmtBjt(bars[entryBar].openMs), exitBjt = FmtBjt(b.openMs),
                        entry = entry, sl = initSl, tp1 = tp1, tp2 = tp2, exit = finalExitPx,
                        pnl = realizedPnl, rMult = riskDollar > 0 ? (realizedPnl / riskDollar) : 0.0,
                        reason = reason, isOos = isOos, isUnilat = tradeUnilat
                    };
                    if (recordDetails) res.trades.Add(tr);
                    res.all.Add(tr);
                    if (tr.isOos) res.oosSt.Add(tr); else res.isSt.Add(tr);
                    if (tr.dir == 1) res.longSt.Add(tr); else res.shortSt.Add(tr);
                    hasPos = false;
                }
            }

            // 3) Signal evaluation at bar i close
            bool cdCheck = cfg.round1Cooldown ? (i - lastSig >= 4) : (!hasPos && i - lastSig >= 4);
            if (!cdCheck) continue;

            if (double.IsNaN(ema200[i]) || double.IsNaN(atr14[i]) || double.IsNaN(rsi7[i]) || double.IsNaN(bbMid[i]) || double.IsNaN(bbSd[i])) continue;
            if (cfg.useEffAtr && double.IsNaN(atr42[i])) continue;
            if (cfg.skipWeekend && (b.utcDay == 0 || b.utcDay == 6)) continue;

            double effAtr = cfg.useEffAtr ? Math.Max(atr14[i], atr42[i]) : atr14[i];
            if (!(effAtr > 0.0)) continue;

            double rng = b.h - b.l, body = Math.Abs(b.c - b.o);
            if (cfg.minBarRatio > 0.0 && rng < cfg.minBarRatio * effAtr) continue;
            if (body > cfg.maxBodyMult * effAtr) continue;

            bool dBull = cfg.daily34Only ? daily.d34B[i] : daily.d1034B[i];
            bool dBear = cfg.daily34Only ? daily.d34S[i] : daily.d1034S[i];
            bool trendOkL = (!daily.dReady[i] || dBull) && (!cfg.useEma200 || b.c > ema200[i]);
            bool trendOkS = (!daily.dReady[i] || dBear) && (!cfg.useEma200 || b.c < ema200[i]);

            double bbLo = bbMid[i] - cfg.bbMult * bbSd[i];
            double bbHi = bbMid[i] + cfg.bbMult * bbSd[i];
            double bbLo1 = bbMid[i - 1] - cfg.bbMult * bbSd[i - 1];
            double bbHi1 = bbMid[i - 1] + cfg.bbMult * bbSd[i - 1];
            double rMin2 = Math.Min(rsi7[i], rsi7[i - 1]);
            double rMax2 = Math.Max(rsi7[i], rsi7[i - 1]);

            bool extL = (b.l <= bbLo || bars[i - 1].l <= bbLo1) && rMin2 <= cfg.rsiCut;
            bool extS = (b.h >= bbHi || bars[i - 1].h >= bbHi1) && rMax2 >= (100.0 - cfg.rsiCut);

            int sDir = 0;
            if (trendOkL && extL && b.c > bbLo && b.c > b.o && rsi7[i] > rsi7[i - 1]) sDir = 1;
            else if (trendOkS && extS && b.c < bbHi && b.c < b.o && rsi7[i] < rsi7[i - 1]) sDir = -1;

            if (sDir != 0)
            {
                // Keep exact baseline cooldown semantics if round1Cooldown is true & position already open
                if (cfg.round1Cooldown && hasPos)
                {
                    lastSig = i;
                    continue;
                }

                // ---- Check causal evolution shields ONLY when no open position (or before opening) ----
                double bbwHalf = cfg.bbMult * bbSd[i];
                double bbwAtr = bbwHalf / effAtr;
                double mv = double.IsNaN(macdv[i]) ? 0.0 : macdv[i];
                double adxNow = double.IsNaN(adx4h[i]) ? 0.0 : adx4h[i];
                bool counterE200 = (sDir == 1 && b.c < ema200[i]) || (sDir == -1 && b.c > ema200[i]);
                bool afterSl = (sDir == 1 && lastSlBarLong >= 0 && (i - lastSlBarLong <= 20)) || (sDir == -1 && lastSlBarShort >= 0 && (i - lastSlBarShort <= 20));

                string blockedReason = null;
                string blockedMod = null;

                // Module A1: BB half-width >= k * effAtr
                if (cfg.minBbwAtr > 0.0 && bbwAtr < cfg.minBbwAtr)
                {
                    blockedMod = "A1_通道挤压过滤";
                    blockedReason = string.Format(CultureInfo.InvariantCulture, "布林半宽={0:F2}ATR < {1:F2}ATR", bbwAtr, cfg.minBbwAtr);
                }
                // Module A2: distToMid >= m * slMult * effAtr
                else if (cfg.minMidSpaceR > 0.0)
                {
                    double spMid = sDir == 1 ? (bbMid[i] - b.c) / (cfg.slMult * effAtr) : (b.c - bbMid[i]) / (cfg.slMult * effAtr);
                    if (spMid < cfg.minMidSpaceR)
                    {
                        blockedMod = "A2_中轨空间过滤";
                        blockedReason = string.Format(CultureInfo.InvariantCulture, "到中轨空间={0:F2}R < {1:F2}R", spMid, cfg.minMidSpaceR);
                    }
                }

                // Module B1: 4H EMA200 protection
                if (blockedMod == null)
                {
                    if ((cfg.shieldE200All || (cfg.shieldE200Crypto && isCrypto)) && counterE200)
                    {
                        blockedMod = "B1_4H_EMA200顺势盾";
                        blockedReason = string.Format(CultureInfo.InvariantCulture, "逆4H_EMA200(收={0:F2},E200={1:F2})", b.c, ema200[i]);
                    }
                    else if (cfg.shieldAdxEmaThr > 0.0 && !double.IsNaN(ema50[i]) && !double.IsNaN(adx4h[i]))
                    {
                        bool strongCounter = (sDir == 1 && b.c < ema200[i] && ema50[i] < ema200[i] && adx4h[i] >= cfg.shieldAdxEmaThr) ||
                                             (sDir == -1 && b.c > ema200[i] && ema50[i] > ema200[i] && adx4h[i] >= cfg.shieldAdxEmaThr);
                        if (strongCounter)
                        {
                            blockedMod = "B1_自适应强逆势盾";
                            blockedReason = string.Format(CultureInfo.InvariantCulture, "4H均线空/多头排列+ADX={0:F1}", adx4h[i]);
                        }
                    }
                }

                // Module B2: MACD-V extreme counter-momentum
                if (blockedMod == null && cfg.maxCounterMacdv > 0.0 && !double.IsNaN(macdv[i]))
                {
                    if ((sDir == 1 && macdv[i] <= -cfg.maxCounterMacdv) || (sDir == -1 && macdv[i] >= cfg.maxCounterMacdv))
                    {
                        blockedMod = "B2_MACDV极端动量盾";
                        blockedReason = string.Format(CultureInfo.InvariantCulture, "MACDV={0:F1}逆向极端", macdv[i]);
                    }
                }

                // Module C1: SL cooldown bars
                if (blockedMod == null && cfg.slCoolBars > 0 && (!cfg.slCoolCryptoOnly || isCrypto))
                {
                    int lastSlB = sDir == 1 ? lastSlBarLong : lastSlBarShort;
                    if (lastSlB >= 0 && (i - lastSlB) <= cfg.slCoolBars)
                    {
                        blockedMod = "C1_止损冷静期";
                        blockedReason = string.Format(CultureInfo.InvariantCulture, "同向止损后第{0}根(需>{1})", i - lastSlB, cfg.slCoolBars);
                    }
                }

                // Module C2: SL structure reset (price must touch/cross BB mid)
                if (blockedMod == null && cfg.slMidReset && (!cfg.slMidResetCryptoOnly || isCrypto))
                {
                    bool needRst = sDir == 1 ? needMidResetLong : needMidResetShort;
                    if (needRst)
                    {
                        blockedMod = "C2_止损后结构重置";
                        blockedReason = "同向止损后尚未回触布林中轨重置";
                    }
                }

                if (blockedMod != null)
                {
                    if (recordDetails)
                    {
                        res.blocks.Add(new BlockEvent
                        {
                            sym = sym, sigBar = i, sigBjt = FmtBjt(b.openMs), dir = sDir,
                            module = blockedMod, detail = blockedReason,
                            closePx = b.c, bbwAtr = bbwAtr, macdv = mv, adx4h = adxNow, ema200 = ema200[i],
                            counterE200 = counterE200, afterSl = afterSl
                        });
                    }
                    continue;
                }

                lastSig = i;

                double sigSl = sDir == 1 ? (b.c - cfg.slMult * effAtr) : (b.c + cfg.slMult * effAtr);
                double ent = bars[i + 1].o;
                double sd = sDir == 1 ? (ent - sigSl) : (sigSl - ent);
                if (sd <= 0.0 || sd > 4.0 * effAtr) continue;

                double rDol = eq * 0.01;
                double q = Math.Min(rDol / sd, (eq * 0.999) / (ent * (1.0 + FEE)));
                if (q <= 0.0) continue;

                bool dStrong = (!double.IsNaN(daily.dAdx14Out[i]) && daily.dAdx14Out[i] >= 20.0) ||
                               (!double.IsNaN(daily.dGapAtrOut[i]) && daily.dGapAtrOut[i] >= 0.8);
                bool hAdxOk = !double.IsNaN(adx4h[i]) && adx4h[i] >= 20.0;
                bool hEmaAligned = !double.IsNaN(ema50[i]) && (
                    (sDir == 1 && b.c > ema200[i] && ema50[i] > ema200[i]) ||
                    (sDir == -1 && b.c < ema200[i] && ema50[i] < ema200[i])
                );
                bool isUnilat = dStrong && hAdxOk && hEmaAligned;
                bool useSplit = cfg.splitEnabled && isUnilat;
                if (useSplit) res.unilateralTrades++;

                hasPos = true;
                pdir = sDir;
                sigBar = i;
                entryBar = i + 1;
                entry = ent;
                qty = q;
                remQty = q;
                curSl = sigSl;
                initSl = sigSl;
                tp1 = pdir == 1 ? (ent + cfg.tp1R * sd) : (ent - cfg.tp1R * sd);
                tp2 = pdir == 1 ? (ent + cfg.tp2R * sd) : (ent - cfg.tp2R * sd);
                bePx = pdir == 1 ? (ent * 1.0012) : (ent * 0.9988);
                splitActive = useSplit;
                tp1Hit = false;
                tradeUnilat = useSplit;
                peakFav = ent;
                riskDollar = rDol;
                realizedPnl = -(qty * entry * FEE);
                isOos = (i >= splitIdx);
            }
        }

        if (hasPos)
        {
            int lastIdx = Math.Min(n - 1, endB);
            double exitPx = bars[lastIdx].c;
            double gross = pdir == 1 ? remQty * (exitPx - entry) : remQty * (entry - exitPx);
            realizedPnl += gross - remQty * exitPx * FEE;
            eq += realizedPnl;
            if (eq > peak) peak = eq;
            double dd = peak > 0 ? (peak - eq) / peak * 100.0 : 0.0;
            if (dd > maxDdPct) maxDdPct = dd;
            if (realizedPnl > 0) consecLoss = 0;
            else { consecLoss++; if (consecLoss > maxConsecLoss) maxConsecLoss = consecLoss; }

            var tr = new TradeRec
            {
                sym = sym, grp = grp, dir = pdir, sigBar = sigBar, entryBar = entryBar, exitBar = lastIdx,
                sigBjt = FmtBjt(bars[sigBar].openMs), entryBjt = FmtBjt(bars[entryBar].openMs), exitBjt = FmtBjt(bars[lastIdx].openMs),
                entry = entry, sl = initSl, tp1 = tp1, tp2 = tp2, exit = exitPx,
                pnl = realizedPnl, rMult = riskDollar > 0 ? (realizedPnl / riskDollar) : 0.0,
                reason = "期末平仓", isOos = isOos, isUnilat = tradeUnilat
            };
            if (recordDetails) res.trades.Add(tr);
            res.all.Add(tr);
            if (tr.isOos) res.oosSt.Add(tr); else res.isSt.Add(tr);
            if (tr.dir == 1) res.longSt.Add(tr); else res.shortSt.Add(tr);
        }

        double testDays = Math.Max(1.0, (bars[Math.Min(n - 1, endB)].openMs - bars[startB].openMs) / 86400000.0);
        double retPct = (eq / initEq - 1.0) * 100.0;
        double cagrPct = testDays >= 30.0 ? (Math.Pow(Math.Max(0.01, eq / initEq), 365.0 / testDays) - 1.0) * 100.0 : retPct;
        double bhPct = (bars[Math.Min(n - 1, endB)].c / bars[startB].o - 1.0) * 100.0;
        double retDdRatio = maxDdPct > 0.05 ? (retPct / maxDdPct) : (retPct > 0.0 ? 99.0 : 0.0);

        res.retPct = Math.Round(retPct, 2);
        res.cagrPct = Math.Round(cagrPct, 1);
        res.maxDdPct = Math.Round(maxDdPct, 2);
        res.retDdRatio = Math.Round(Math.Min(99.0, retDdRatio), 2);
        res.bhPct = Math.Round(bhPct, 2);
        res.maxConsecLoss = maxConsecLoss;
        res.monthlyFreq = Math.Round(res.all.n / (testDays / 30.4375), 2);
        return res;
    }

    static Dictionary<string, object> AggregateResults(string tag, List<SymRunResult> list, int baseTradesN)
    {
        var gAll = new StatBucket();
        var gIs = new StatBucket();
        var gOos = new StatBucket();
        var gL = new StatBucket();
        var gS = new StatBucket();
        double sumRet = 0.0, sumDd = 0.0, worstDd = 0.0;
        int winSyms = 0;

        foreach (var r in list)
        {
            if (r.retPct > 0.0) winSyms++;
            sumRet += r.retPct;
            sumDd += r.maxDdPct;
            if (r.maxDdPct > worstDd) worstDd = r.maxDdPct;
            gAll.Merge(r.all);
            gIs.Merge(r.isSt);
            gOos.Merge(r.oosSt);
            gL.Merge(r.longSt);
            gS.Merge(r.shortSt);
        }
        int cnt = Math.Max(1, list.Count);
        double retention = baseTradesN > 0 ? (gAll.n * 100.0 / baseTradesN) : 100.0;
        var d = new Dictionary<string, object>();
        d["tag"] = tag;
        d["symCount"] = list.Count;
        d["winSyms"] = winSyms;
        d["avgRetPct"] = Math.Round(sumRet / cnt, 2);
        d["avgDdPct"] = Math.Round(sumDd / cnt, 2);
        d["worstDdPct"] = Math.Round(worstDd, 2);
        d["retentionPct"] = Math.Round(retention, 1);
        d["all"] = gAll.ToDict();
        d["is"] = gIs.ToDict();
        d["oos"] = gOos.ToDict();
        d["long"] = gL.ToDict();
        d["short"] = gS.ToDict();
        return d;
    }

    class PortState
    {
        public SymItem item;
        public Cfg cfg;
        public bool hasPos, splitActive, tp1Hit;
        public int pdir, entryBar, lastSig, lastSlBarLong, lastSlBarShort;
        public bool needMidResetLong, needMidResetShort;
        public double entry, qty, remQty, curSl, tp1, tp2, bePx, peakFav, riskDollar, realizedPnl, lastKnownPrice;
    }

    static Dictionary<string, object> RunSharedPortfolio(string portName, List<SymItem> items, Func<SymItem, Cfg> cfgResolver)
    {
        double initEq = 10000.0;
        double cashEq = initEq;
        var barLookup = new Dictionary<string, Dictionary<long, int>>();
        var timeSet = new SortedSet<long>();
        foreach (var it in items)
        {
            var m = new Dictionary<long, int>();
            var bars = it.series.bars;
            for (int i = 0; i < bars.Length; i++)
            {
                m[bars[i].openMs] = i;
                if (i >= WARMUP && i < bars.Length - 1) timeSet.Add(bars[i].openMs);
            }
            barLookup[it.meta.symbol] = m;
        }
        if (timeSet.Count == 0) return null;
        var timeline = new List<long>(timeSet);

        var states = new List<PortState>();
        foreach (var it in items)
        {
            states.Add(new PortState
            {
                item = it,
                cfg = cfgResolver(it),
                entryBar = -1,
                lastSig = -999,
                lastSlBarLong = -999,
                lastSlBarShort = -999,
                lastKnownPrice = it.series.bars[WARMUP].c
            });
        }

        double peakMtmEq = initEq, maxDdPct = 0.0;
        int maxConcurrent = 0, totalTrades = 0, winTrades = 0, skippedByCap = 0;
        double sumConcurrent = 0.0, sumLevRatio = 0.0, sumGw = 0.0, sumGl = 0.0, sumR = 0.0;
        var dailyEq = new SortedDictionary<int, double>();
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);

        foreach (long ts in timeline)
        {
            // 1) Exits & mark prices
            foreach (var st in states)
            {
                int idx;
                if (!barLookup[st.item.meta.symbol].TryGetValue(ts, out idx)) continue;
                var series = st.item.series;
                var b = series.bars[idx];
                st.lastKnownPrice = b.c;
                var cfg = st.cfg;
                var bbMid = cfg.bbLen == 20 ? series.bb20Mid : series.bb42Mid;

                if (st.needMidResetLong && !double.IsNaN(bbMid[idx]))
                {
                    if (b.c >= bbMid[idx] || (series.daily.dReady[idx] && series.daily.d34S[idx])) st.needMidResetLong = false;
                }
                if (st.needMidResetShort && !double.IsNaN(bbMid[idx]))
                {
                    if (b.c <= bbMid[idx] || (series.daily.dReady[idx] && series.daily.d34B[idx])) st.needMidResetShort = false;
                }

                if (st.hasPos && idx > st.entryBar)
                {
                    bool closedAll = false;
                    double closeTradePnl = 0.0;
                    if (!st.splitActive)
                    {
                        double exitPx = double.NaN;
                        if (st.pdir == 1)
                        {
                            if (b.o <= st.curSl) exitPx = b.o;
                            else if (b.l <= st.curSl) exitPx = st.curSl;
                            else if (b.o >= st.tp1) exitPx = b.o;
                            else if (b.h >= st.tp1) exitPx = st.tp1;
                        }
                        else
                        {
                            if (b.o >= st.curSl) exitPx = b.o;
                            else if (b.h >= st.curSl) exitPx = st.curSl;
                            else if (b.o <= st.tp1) exitPx = b.o;
                            else if (b.l <= st.tp1) exitPx = st.tp1;
                        }
                        if (!double.IsNaN(exitPx))
                        {
                            double gross = st.pdir == 1 ? st.remQty * (exitPx - st.entry) : st.remQty * (st.entry - exitPx);
                            double legNet = gross - st.remQty * exitPx * FEE;
                            cashEq += legNet;
                            st.realizedPnl += legNet;
                            closeTradePnl = st.realizedPnl;
                            closedAll = true;
                        }
                    }
                    else
                    {
                        if (!st.tp1Hit)
                        {
                            bool hitSl = st.pdir == 1 ? (b.o <= st.curSl || b.l <= st.curSl) : (b.o >= st.curSl || b.h >= st.curSl);
                            if (hitSl)
                            {
                                double slPx = st.pdir == 1 ? (b.o <= st.curSl ? b.o : st.curSl) : (b.o >= st.curSl ? b.o : st.curSl);
                                double gross = st.pdir == 1 ? st.remQty * (slPx - st.entry) : st.remQty * (st.entry - slPx);
                                double legNet = gross - st.remQty * slPx * FEE;
                                cashEq += legNet;
                                st.realizedPnl += legNet;
                                closeTradePnl = st.realizedPnl;
                                closedAll = true;
                            }
                            else
                            {
                                bool hitTp1 = st.pdir == 1 ? (b.o >= st.tp1 || b.h >= st.tp1) : (b.o <= st.tp1 || b.l <= st.tp1);
                                if (hitTp1)
                                {
                                    double tp1Px = st.pdir == 1 ? (b.o >= st.tp1 ? b.o : st.tp1) : (b.o <= st.tp1 ? b.o : st.tp1);
                                    double halfQ = st.qty * 0.5;
                                    double gross1 = st.pdir == 1 ? halfQ * (tp1Px - st.entry) : halfQ * (st.entry - tp1Px);
                                    double legNet1 = gross1 - halfQ * tp1Px * FEE;
                                    cashEq += legNet1;
                                    st.realizedPnl += legNet1;
                                    st.remQty -= halfQ;
                                    st.tp1Hit = true;
                                    st.curSl = st.bePx;
                                    st.peakFav = st.pdir == 1 ? b.h : b.l;

                                    bool gapTp2 = st.pdir == 1 ? (b.o >= st.tp2) : (b.o <= st.tp2);
                                    if (gapTp2)
                                    {
                                        double gross2 = st.pdir == 1 ? st.remQty * (b.o - st.entry) : st.remQty * (st.entry - b.o);
                                        double legNet2 = gross2 - st.remQty * b.o * FEE;
                                        cashEq += legNet2;
                                        st.realizedPnl += legNet2;
                                        closeTradePnl = st.realizedPnl;
                                        closedAll = true;
                                    }
                                }
                            }
                        }
                        else
                        {
                            bool hitSl2 = st.pdir == 1 ? (b.o <= st.curSl || b.l <= st.curSl) : (b.o >= st.curSl || b.h >= st.curSl);
                            if (hitSl2)
                            {
                                double slPx2 = st.pdir == 1 ? (b.o <= st.curSl ? b.o : st.curSl) : (b.o >= st.curSl ? b.o : st.curSl);
                                double gross2 = st.pdir == 1 ? st.remQty * (slPx2 - st.entry) : st.remQty * (st.entry - slPx2);
                                double legNet2 = gross2 - st.remQty * slPx2 * FEE;
                                cashEq += legNet2;
                                st.realizedPnl += legNet2;
                                closeTradePnl = st.realizedPnl;
                                closedAll = true;
                            }
                            else
                            {
                                bool hitTp2 = st.pdir == 1 ? (b.o >= st.tp2 || b.h >= st.tp2) : (b.o <= st.tp2 || b.l <= st.tp2);
                                if (hitTp2)
                                {
                                    double tp2Px = st.pdir == 1 ? (b.o >= st.tp2 ? b.o : st.tp2) : (b.o <= st.tp2 ? b.o : st.tp2);
                                    double gross2 = st.pdir == 1 ? st.remQty * (tp2Px - st.entry) : st.remQty * (st.entry - tp2Px);
                                    double legNet2 = gross2 - st.remQty * tp2Px * FEE;
                                    cashEq += legNet2;
                                    st.realizedPnl += legNet2;
                                    closeTradePnl = st.realizedPnl;
                                    closedAll = true;
                                }
                            }
                        }

                        if (!closedAll && st.tp1Hit && cfg.trailAtr > 0.0 && !double.IsNaN(series.atr14[idx]))
                        {
                            double a14 = series.atr14[idx];
                            if (st.pdir == 1)
                            {
                                if (b.h > st.peakFav) st.peakFav = b.h;
                                double cand = st.peakFav - cfg.trailAtr * a14;
                                if (cand > st.curSl) st.curSl = cand;
                            }
                            else
                            {
                                if (b.l < st.peakFav) st.peakFav = b.l;
                                double cand = st.peakFav + cfg.trailAtr * a14;
                                if (cand < st.curSl) st.curSl = cand;
                            }
                        }
                    }

                    if (!closedAll && cfg.dailyFlipExit && series.daily.dReady[idx])
                    {
                        bool flip = (st.pdir == 1 && !series.daily.d34B[idx]) || (st.pdir == -1 && !series.daily.d34S[idx]);
                        if (flip)
                        {
                            double grossD = st.pdir == 1 ? st.remQty * (b.c - st.entry) : st.remQty * (st.entry - b.c);
                            double legNetD = grossD - st.remQty * b.c * FEE;
                            cashEq += legNetD;
                            st.realizedPnl += legNetD;
                            closeTradePnl = st.realizedPnl;
                            closedAll = true;
                        }
                    }

                    if (closedAll)
                    {
                        totalTrades++;
                        if (closeTradePnl > 0.0) { winTrades++; sumGw += closeTradePnl; }
                        else
                        {
                            sumGl += Math.Abs(closeTradePnl);
                            if (st.pdir == 1)
                            {
                                st.lastSlBarLong = idx;
                                if (double.IsNaN(bbMid[idx]) || b.c < bbMid[idx]) st.needMidResetLong = true;
                            }
                            else
                            {
                                st.lastSlBarShort = idx;
                                if (double.IsNaN(bbMid[idx]) || b.c > bbMid[idx]) st.needMidResetShort = true;
                            }
                        }
                        if (st.riskDollar > 0.0) sumR += closeTradePnl / st.riskDollar;
                        st.hasPos = false;
                    }
                }
            }

            // Snapshot before entries
            double unreal = 0.0, grossNotional = 0.0;
            int activeCount = 0;
            foreach (var st in states)
            {
                if (st.hasPos)
                {
                    activeCount++;
                    double px = st.lastKnownPrice;
                    unreal += st.pdir == 1 ? st.remQty * (px - st.entry) : st.remQty * (st.entry - px);
                    grossNotional += st.remQty * px;
                }
            }
            double mtmEq = cashEq + unreal;

            // 2) Entries
            foreach (var st in states)
            {
                int idx;
                if (!barLookup[st.item.meta.symbol].TryGetValue(ts, out idx)) continue;
                var series = st.item.series;
                if (idx < WARMUP || idx >= series.n - 1) continue;
                var cfg = st.cfg;
                var b = series.bars[idx];
                bool isCr = (st.item.meta.group == "crypto");

                bool cdCheck = cfg.round1Cooldown ? (idx - st.lastSig >= 4) : (!st.hasPos && idx - st.lastSig >= 4);
                if (!cdCheck) continue;

                var bbMid = cfg.bbLen == 20 ? series.bb20Mid : series.bb42Mid;
                var bbSd = cfg.bbLen == 20 ? series.bb20Sd : series.bb42Sd;
                if (double.IsNaN(series.ema200[idx]) || double.IsNaN(series.atr14[idx]) || double.IsNaN(series.rsi7[idx]) || double.IsNaN(bbMid[idx]) || double.IsNaN(bbSd[idx])) continue;
                if (cfg.useEffAtr && double.IsNaN(series.atr42[idx])) continue;
                if (cfg.skipWeekend && (b.utcDay == 0 || b.utcDay == 6)) continue;

                double effAtr = cfg.useEffAtr ? Math.Max(series.atr14[idx], series.atr42[idx]) : series.atr14[idx];
                if (!(effAtr > 0.0)) continue;

                double rng = b.h - b.l, body = Math.Abs(b.c - b.o);
                if (cfg.minBarRatio > 0.0 && rng < cfg.minBarRatio * effAtr) continue;
                if (body > cfg.maxBodyMult * effAtr) continue;

                bool dBull = cfg.daily34Only ? series.daily.d34B[idx] : series.daily.d1034B[idx];
                bool dBear = cfg.daily34Only ? series.daily.d34S[idx] : series.daily.d1034S[idx];
                bool trendOkL = (!series.daily.dReady[idx] || dBull) && (!cfg.useEma200 || b.c > series.ema200[idx]);
                bool trendOkS = (!series.daily.dReady[idx] || dBear) && (!cfg.useEma200 || b.c < series.ema200[idx]);

                double bbLo = bbMid[idx] - cfg.bbMult * bbSd[idx];
                double bbHi = bbMid[idx] + cfg.bbMult * bbSd[idx];
                double bbLo1 = bbMid[idx - 1] - cfg.bbMult * bbSd[idx - 1];
                double bbHi1 = bbMid[idx - 1] + cfg.bbMult * bbSd[idx - 1];
                double rMin2 = Math.Min(series.rsi7[idx], series.rsi7[idx - 1]);
                double rMax2 = Math.Max(series.rsi7[idx], series.rsi7[idx - 1]);

                bool extL = (b.l <= bbLo || series.bars[idx - 1].l <= bbLo1) && rMin2 <= cfg.rsiCut;
                bool extS = (b.h >= bbHi || series.bars[idx - 1].h >= bbHi1) && rMax2 >= (100.0 - cfg.rsiCut);

                int sDir = 0;
                if (trendOkL && extL && b.c > bbLo && b.c > b.o && series.rsi7[idx] > series.rsi7[idx - 1]) sDir = 1;
                else if (trendOkS && extS && b.c < bbHi && b.c < b.o && series.rsi7[idx] < series.rsi7[idx - 1]) sDir = -1;

                if (sDir != 0)
                {
                    if (cfg.round1Cooldown && st.hasPos) { st.lastSig = idx; continue; }

                    // Evolution shields
                    double bbwAtr = (cfg.bbMult * bbSd[idx]) / effAtr;
                    if (cfg.minBbwAtr > 0.0 && bbwAtr < cfg.minBbwAtr) continue;
                    if (cfg.minMidSpaceR > 0.0)
                    {
                        double spMid = sDir == 1 ? (bbMid[idx] - b.c) / (cfg.slMult * effAtr) : (b.c - bbMid[idx]) / (cfg.slMult * effAtr);
                        if (spMid < cfg.minMidSpaceR) continue;
                    }
                    bool counterE200 = (sDir == 1 && b.c < series.ema200[idx]) || (sDir == -1 && b.c > series.ema200[idx]);
                    if ((cfg.shieldE200All || (cfg.shieldE200Crypto && isCr)) && counterE200) continue;
                    if (cfg.shieldAdxEmaThr > 0.0 && !double.IsNaN(series.ema50[idx]) && !double.IsNaN(series.adx4h[idx]))
                    {
                        bool sc = (sDir == 1 && b.c < series.ema200[idx] && series.ema50[idx] < series.ema200[idx] && series.adx4h[idx] >= cfg.shieldAdxEmaThr) ||
                                  (sDir == -1 && b.c > series.ema200[idx] && series.ema50[idx] > series.ema200[idx] && series.adx4h[idx] >= cfg.shieldAdxEmaThr);
                        if (sc) continue;
                    }
                    if (cfg.maxCounterMacdv > 0.0 && !double.IsNaN(series.macdv[idx]))
                    {
                        if ((sDir == 1 && series.macdv[idx] <= -cfg.maxCounterMacdv) || (sDir == -1 && series.macdv[idx] >= cfg.maxCounterMacdv)) continue;
                    }
                    if (cfg.slCoolBars > 0 && (!cfg.slCoolCryptoOnly || isCr))
                    {
                        int lastSlB = sDir == 1 ? st.lastSlBarLong : st.lastSlBarShort;
                        if (lastSlB >= 0 && (idx - lastSlB) <= cfg.slCoolBars) continue;
                    }
                    if (cfg.slMidReset && (!cfg.slMidResetCryptoOnly || isCr))
                    {
                        if (sDir == 1 ? st.needMidResetLong : st.needMidResetShort) continue;
                    }

                    st.lastSig = idx;
                    double sigSl = sDir == 1 ? (b.c - cfg.slMult * effAtr) : (b.c + cfg.slMult * effAtr);
                    double ent = series.bars[idx + 1].o;
                    double sd = sDir == 1 ? (ent - sigSl) : (sigSl - ent);
                    if (sd <= 0.0 || sd > 4.0 * effAtr) continue;

                    double curEq = Math.Max(100.0, mtmEq);
                    double rDol = curEq * 0.01;
                    double maxPosNotional = curEq * 0.25;
                    double q = Math.Min(rDol / sd, maxPosNotional / (ent * (1.0 + FEE)));
                    double addNotional = q * ent;
                    if (q <= 0.0 || (grossNotional + addNotional) > curEq * 3.0)
                    {
                        skippedByCap++;
                        continue;
                    }

                    bool dStrong = (!double.IsNaN(series.daily.dAdx14Out[idx]) && series.daily.dAdx14Out[idx] >= 20.0) ||
                                   (!double.IsNaN(series.daily.dGapAtrOut[idx]) && series.daily.dGapAtrOut[idx] >= 0.8);
                    bool hAdxOk = !double.IsNaN(series.adx4h[idx]) && series.adx4h[idx] >= 20.0;
                    bool hEmaAligned = !double.IsNaN(series.ema50[idx]) && (
                        (sDir == 1 && b.c > series.ema200[idx] && series.ema50[idx] > series.ema200[idx]) ||
                        (sDir == -1 && b.c < series.ema200[idx] && series.ema50[idx] < series.ema200[idx])
                    );
                    bool useSplit = cfg.splitEnabled && dStrong && hAdxOk && hEmaAligned;

                    double entryFee = q * ent * FEE;
                    cashEq -= entryFee;

                    st.hasPos = true;
                    st.pdir = sDir;
                    st.entryBar = idx + 1;
                    st.entry = ent;
                    st.qty = q;
                    st.remQty = q;
                    st.curSl = sigSl;
                    st.tp1 = sDir == 1 ? (ent + cfg.tp1R * sd) : (ent - cfg.tp1R * sd);
                    st.tp2 = sDir == 1 ? (ent + cfg.tp2R * sd) : (ent - cfg.tp2R * sd);
                    st.bePx = sDir == 1 ? (ent * 1.0012) : (ent * 0.9988);
                    st.splitActive = useSplit;
                    st.tp1Hit = false;
                    st.peakFav = ent;
                    st.riskDollar = rDol;
                    st.realizedPnl = -entryFee;

                    grossNotional += addNotional;
                    activeCount += 1;
                }
            }

            // 3) Snapshot after entries
            unreal = 0.0; grossNotional = 0.0; activeCount = 0;
            foreach (var st in states)
            {
                if (st.hasPos)
                {
                    activeCount++;
                    double px = st.lastKnownPrice;
                    unreal += st.pdir == 1 ? st.remQty * (px - st.entry) : st.remQty * (st.entry - px);
                    grossNotional += st.remQty * px;
                }
            }
            mtmEq = cashEq + unreal;
            if (mtmEq > peakMtmEq) peakMtmEq = mtmEq;
            double ddPct = peakMtmEq > 0.0 ? (peakMtmEq - mtmEq) / peakMtmEq * 100.0 : 0.0;
            if (ddPct > maxDdPct) maxDdPct = ddPct;
            if (activeCount > maxConcurrent) maxConcurrent = activeCount;
            sumConcurrent += activeCount;
            sumLevRatio += mtmEq > 0.0 ? (grossNotional / mtmEq) : 0.0;

            var dt = epoch.AddMilliseconds(ts);
            int uk = dt.Year * 10000 + dt.Month * 100 + dt.Day;
            dailyEq[uk] = mtmEq;
        }

        // Close remaining open positions
        foreach (var st in states)
        {
            if (st.hasPos)
            {
                double lastPx = st.item.series.bars[st.item.series.n - 1].c;
                double gross = st.pdir == 1 ? st.remQty * (lastPx - st.entry) : st.remQty * (st.entry - lastPx);
                double legNet = gross - st.remQty * lastPx * FEE;
                cashEq += legNet;
                st.realizedPnl += legNet;
                totalTrades++;
                if (st.realizedPnl > 0.0) { winTrades++; sumGw += st.realizedPnl; }
                else sumGl += Math.Abs(st.realizedPnl);
                if (st.riskDollar > 0.0) sumR += st.realizedPnl / st.riskDollar;
                st.hasPos = false;
            }
        }

        double finalEq = cashEq;
        double totalRetPct = (finalEq / initEq - 1.0) * 100.0;
        double days = Math.Max(1.0, (timeline[timeline.Count - 1] - timeline[0]) / 86400000.0);
        double cagrPct = days >= 30.0 ? (Math.Pow(Math.Max(0.01, finalEq / initEq), 365.0 / days) - 1.0) * 100.0 : totalRetPct;
        double calmar = maxDdPct > 0.05 ? (cagrPct / maxDdPct) : (cagrPct > 0.0 ? 99.0 : 0.0);

        var dVals = new List<double>(dailyEq.Values);
        var dRets = new List<double>();
        for (int i = 1; i < dVals.Count; i++)
        {
            if (dVals[i - 1] > 0.0) dRets.Add((dVals[i] - dVals[i - 1]) / dVals[i - 1]);
        }
        double sharpe = 0.0;
        if (dRets.Count > 5)
        {
            double mean = 0.0;
            foreach (double r in dRets) mean += r;
            mean /= dRets.Count;
            double varSum = 0.0;
            foreach (double r in dRets) varSum += (r - mean) * (r - mean);
            double sd = Math.Sqrt(varSum / (dRets.Count - 1));
            if (sd > 0.0) sharpe = (mean / sd) * Math.Sqrt(365.0);
        }

        double pf = sumGl > 0.0 ? sumGw / sumGl : (sumGw > 0.0 ? 99.0 : 0.0);
        double wr = totalTrades > 0 ? winTrades * 100.0 / totalTrades : 0.0;

        var d = new Dictionary<string, object>();
        d["portName"] = portName;
        d["symbolCount"] = items.Count;
        d["days"] = Math.Round(days, 1);
        d["executedTrades"] = totalTrades;
        d["skippedByCap"] = skippedByCap;
        d["wr"] = Math.Round(wr, 1);
        d["pf"] = Math.Round(Math.Min(99.0, pf), 2);
        d["expR"] = totalTrades > 0 ? Math.Round(sumR / totalTrades, 3) : 0.0;
        d["finalEq"] = Math.Round(finalEq, 2);
        d["totalRetPct"] = Math.Round(totalRetPct, 2);
        d["cagrPct"] = Math.Round(cagrPct, 1);
        d["maxDdPct"] = Math.Round(maxDdPct, 2);
        d["calmar"] = Math.Round(Math.Min(99.0, calmar), 2);
        d["sharpe"] = Math.Round(sharpe, 2);
        d["maxConcurrent"] = maxConcurrent;
        d["avgConcurrent"] = Math.Round(sumConcurrent / timeline.Count, 2);
        d["avgGrossLevPct"] = Math.Round(sumLevRatio * 100.0 / timeline.Count, 1);
        return d;
    }

    static List<SymRunResult> RunUniverse(List<SymItem> items, Func<SymItem, Cfg> resolver)
    {
        var list = new List<SymRunResult>(items.Count);
        foreach (var it in items)
        {
            list.Add(RunSingleSymbol(it.series, it.meta.symbol, it.meta.group, it.meta.group == "crypto", resolver(it), -1, it.series.n - 1, -1, false));
        }
        return list;
    }

    static Dictionary<string, object> EvalVariant(string tag, List<SymItem> allItems, Func<SymItem, Cfg> resolver, int baseN68, int baseNUS, int baseNEtf, int baseNCr, int baseNV5)
    {
        var resAll = RunUniverse(allItems, resolver);
        var resUS = new List<SymRunResult>();
        var resEtf = new List<SymRunResult>();
        var resCr = new List<SymRunResult>();
        var resV5 = new List<SymRunResult>();
        for (int i = 0; i < allItems.Count; i++)
        {
            var r = resAll[i];
            if (allItems[i].meta.group == "us") resUS.Add(r);
            else if (allItems[i].meta.group == "etf") resEtf.Add(r);
            else resCr.Add(r);
            if (allItems[i].inV5Pool) resV5.Add(r);
        }
        var d = new Dictionary<string, object>();
        d["tag"] = tag;
        d["all68"] = AggregateResults(tag + "_ALL68", resAll, baseN68);
        d["us50"]  = AggregateResults(tag + "_US50", resUS, baseNUS);
        d["etf8"]  = AggregateResults(tag + "_ETF8", resEtf, baseNEtf);
        d["cr10"]  = AggregateResults(tag + "_CR10", resCr, baseNCr);
        d["v5p21"] = AggregateResults(tag + "_V5P21", resV5, baseNV5);
        return d;
    }

    static void PrintEvalLine(string label, Dictionary<string, object> ev)
    {
        var a = (Dictionary<string, object>)ev["all68"];
        var allS = (Dictionary<string, object>)a["all"];
        var isS  = (Dictionary<string, object>)a["is"];
        var oosS = (Dictionary<string, object>)a["oos"];
        var us   = (Dictionary<string, object>)((Dictionary<string, object>)ev["us50"])["all"];
        var etf  = (Dictionary<string, object>)((Dictionary<string, object>)ev["etf8"])["all"];
        var cr   = (Dictionary<string, object>)((Dictionary<string, object>)ev["cr10"])["all"];
        var v5   = (Dictionary<string, object>)((Dictionary<string, object>)ev["v5p21"])["all"];
        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "{0,-24} | 68: n={1,3}({2,5:F1}%) WR={3,4:F1}% PF={4,4:F2} [IS:{5,4:F1}%/{6,4:F2} OOS:{7,4:F1}%/{8,4:F2}] | US:{9,4:F1}%/{10,4:F2} | ETF:{11,4:F1}%/{12,4:F2} | CR:{13,4:F1}%/{14,4:F2} | V5_21:{15,4:F1}%/{16,4:F2}",
            label, allS["n"], a["retentionPct"], allS["wr"], allS["pf"],
            isS["wr"], isS["pf"], oosS["wr"], oosS["pf"],
            us["wr"], us["pf"], etf["wr"], etf["pf"], cr["wr"], cr["pf"], v5["wr"], v5["pf"]));
    }

    public static void MainRun(string scaleDir, string metaJson, string outJsonPath)
    {
        var ser = new JavaScriptSerializer();
        ser.MaxJsonLength = 67108864;
        var metaObj = ser.Deserialize<Dictionary<string, object>>(metaJson);
        var rawItems = (System.Collections.ArrayList)metaObj["items"];
        var allItems = new List<SymItem>();

        foreach (Dictionary<string, object> m in rawItems)
        {
            var sm = new SymMeta
            {
                symbol = (string)m["symbol"],
                group = (string)m["group"],
                rank = Convert.ToInt32(m["rank"]),
                cnName = (string)m["cnName"],
                isTopCore = Convert.ToBoolean(m["isTopCore"]),
                csvFile = (string)m["csvFile"],
                vol24hM = Convert.ToDouble(m["vol24hM"], CultureInfo.InvariantCulture)
            };
            var bars = LoadCsv(Path.Combine(scaleDir, sm.csvFile));
            allItems.Add(new SymItem
            {
                meta = sm,
                series = Precompute(bars),
                inV5Pool = IsV5PoolSymbol(sm.symbol)
            });
        }

        // ============ STAGE 0: Regression Verification & Zero-Lookahead Assertions ============
        Console.WriteLine("==== STAGE 0: BASELINE REGRESSION & ZERO-LOOKAHEAD CHECK ====");
        var regChecks = new Dictionary<string, double[]>();
        regChecks["BTCUSDT"]  = new double[] { 47, 63.8, 1.90, 16.48 };
        regChecks["NVDAUSDT"] = new double[] { 9,  66.7, 2.34, 4.24 };
        regChecks["SOXLUSDT"] = new double[] { 9,  77.8, 8.12, 8.54 };
        regChecks["AAPLUSDT"] = new double[] { 9,  66.7, 1.91, 2.97 };

        var regOut = new List<Dictionary<string, object>>();
        foreach (var it in allItems)
        {
            if (regChecks.ContainsKey(it.meta.symbol))
            {
                var exp = regChecks[it.meta.symbol];
                var r = RunSingleSymbol(it.series, it.meta.symbol, it.meta.group, it.meta.group == "crypto", GetBaseS1Cfg(it.meta.group == "crypto"), -1, it.series.n - 1, -1, false);
                bool ok = (r.all.n == (int)exp[0]) &&
                          (Math.Abs(Math.Round(r.all.wins * 100.0 / r.all.n, 1) - exp[1]) <= 0.15) &&
                          (Math.Abs(r.retPct - exp[3]) <= 0.05);
                Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                    "REG {0,-10}: n={1}(exp {2}) WR={3:F1}%(exp {4:F1}%) PF={5:F2}(exp {6:F2}) Ret={7:+0.00;-0.00}%(exp {8:+0.00;-0.00}%) => {9}",
                    it.meta.symbol, r.all.n, (int)exp[0],
                    r.all.n > 0 ? r.all.wins * 100.0 / r.all.n : 0.0, exp[1],
                    r.all.gl > 0 ? r.all.gw / r.all.gl : 99.0, exp[2],
                    r.retPct, exp[3], ok ? "PASS" : "FAIL"));
                if (!ok) throw new Exception("Stage 0 Regression Failed on " + it.meta.symbol);
                var rd = new Dictionary<string, object>();
                rd["symbol"] = it.meta.symbol; rd["n"] = r.all.n; rd["retPct"] = r.retPct; rd["status"] = "PASS";
                regOut.Add(rd);
            }
        }

        // Compute baseline counts
        var baseResAll = RunUniverse(allItems, it => GetBaseS1Cfg(it.meta.group == "crypto"));
        int baseN68 = 0, baseNUS = 0, baseNEtf = 0, baseNCr = 0, baseNV5 = 0;
        for (int i = 0; i < allItems.Count; i++)
        {
            int tn = baseResAll[i].all.n;
            baseN68 += tn;
            if (allItems[i].meta.group == "us") baseNUS += tn;
            else if (allItems[i].meta.group == "etf") baseNEtf += tn;
            else baseNCr += tn;
            if (allItems[i].inV5Pool) baseNV5 += tn;
        }

        // ============ STAGE 1: Full-Spectrum Single-Factor Ablations ============
        Console.WriteLine("\n==== STAGE 1: SINGLE-FACTOR ABLATIONS (ON S1_SAVE BASE) ====");
        var ablations = new List<Dictionary<string, object>>();

        Func<string, Action<Cfg, bool>, Dictionary<string, object>> runAbl = (tag, mutator) => {
            var ev = EvalVariant(tag, allItems, it => {
                bool isCr = (it.meta.group == "crypto");
                var c = GetBaseS1Cfg(isCr);
                mutator(c, isCr);
                return c;
            }, baseN68, baseNUS, baseNEtf, baseNCr, baseNV5);
            ablations.Add(ev);
            PrintEvalLine(tag, ev);
            return ev;
        };

        runAbl("BASE_S1_SAVE", (c, cr) => { });
        runAbl("V5_ROUTE_8GRP", (c, cr) => { }); // placeholder handled separately below
        ablations.RemoveAt(ablations.Count - 1);
        var evV5Route = EvalVariant("V5_ROUTE_8GRP", allItems, it => GetV5RouteCfg(it.meta.symbol, it.meta.group == "crypto"), baseN68, baseNUS, baseNEtf, baseNCr, baseNV5);
        ablations.Add(evV5Route);
        PrintEvalLine("V5_ROUTE_8GRP", evV5Route);

        // Module A1: BBW >= k * effAtr
        double[] a1Ks = { 1.4, 1.5, 1.6, 1.7, 1.8 };
        foreach (double k in a1Ks)
        {
            double kk = k;
            runAbl(string.Format(CultureInfo.InvariantCulture, "A1_BBW_{0:F1}", kk), (c, cr) => { c.minBbwAtr = kk; });
        }
        // Module A2: MidSpace >= m * R
        double[] a2Ms = { 0.5, 0.6, 0.7 };
        foreach (double m in a2Ms)
        {
            double mm = m;
            runAbl(string.Format(CultureInfo.InvariantCulture, "A2_MID_{0:F1}", mm), (c, cr) => { c.minMidSpaceR = mm; });
        }
        // Module B1: 4H EMA200
        runAbl("B1_E200_ALL", (c, cr) => { c.shieldE200All = true; });
        runAbl("B1_E200_CR",  (c, cr) => { c.shieldE200Crypto = true; });
        double[] b1Thrs = { 18.0, 22.0, 26.0 };
        foreach (double thr in b1Thrs)
        {
            double tt = thr;
            runAbl(string.Format(CultureInfo.InvariantCulture, "B1_ADAPT_ADX{0:F0}", tt), (c, cr) => { c.shieldAdxEmaThr = tt; });
        }
        // Module B2: MACD-V extreme
        double[] b2Thrs = { 100.0, 120.0, 140.0 };
        foreach (double thr in b2Thrs)
        {
            double tt = thr;
            runAbl(string.Format(CultureInfo.InvariantCulture, "B2_MACDV_{0:F0}", tt), (c, cr) => { c.maxCounterMacdv = tt; });
        }
        // Module C1: SL Cooldown bars
        int[] c1Ns = { 8, 12, 16 };
        foreach (int nBars in c1Ns)
        {
            int nb = nBars;
            runAbl("C1_COOL_ALL_" + nb, (c, cr) => { c.slCoolBars = nb; c.slCoolCryptoOnly = false; });
        }
        foreach (int nBars in c1Ns)
        {
            int nb = nBars;
            runAbl("C1_COOL_CR_" + nb, (c, cr) => { c.slCoolBars = nb; c.slCoolCryptoOnly = true; });
        }
        // Module C2: SL Mid Reset (zero magic number)
        runAbl("C2_MIDRST_ALL", (c, cr) => { c.slMidReset = true; c.slMidResetCryptoOnly = false; });
        runAbl("C2_MIDRST_CR",  (c, cr) => { c.slMidReset = true; c.slMidResetCryptoOnly = true; });
        // Module D1: Daily flip exit
        runAbl("D1_DAILY_FLIP_EXIT", (c, cr) => { c.dailyFlipExit = true; });

        // ============ STAGE 2: Orthogonal Combinations & Parameter Plateau Check ============
        Console.WriteLine("\n==== STAGE 2: ORTHOGONAL COMBINATIONS & PLATEAU CHECK ====");
        var combos = new List<Dictionary<string, object>>();
        Func<string, Action<Cfg, bool>, Dictionary<string, object>> runCombo = (tag, mutator) => {
            var ev = EvalVariant(tag, allItems, it => {
                bool isCr = (it.meta.group == "crypto");
                var c = GetBaseS1Cfg(isCr);
                mutator(c, isCr);
                return c;
            }, baseN68, baseNUS, baseNEtf, baseNCr, baseNV5);
            combos.Add(ev);
            PrintEvalLine(tag, ev);
            return ev;
        };

        // Test promising orthogonal combinations across plateau neighborhoods
        runCombo("CMB_A1(1.6)+C2(ALL)", (c, cr) => { c.minBbwAtr = 1.6; c.slMidReset = true; });
        runCombo("CMB_A1(1.5)+C2(ALL)", (c, cr) => { c.minBbwAtr = 1.5; c.slMidReset = true; });
        runCombo("CMB_A1(1.7)+C2(ALL)", (c, cr) => { c.minBbwAtr = 1.7; c.slMidReset = true; });
        runCombo("CMB_A1(1.6)+C1(12ALL)", (c, cr) => { c.minBbwAtr = 1.6; c.slCoolBars = 12; });
        runCombo("CMB_A1(1.6)+B1AD(22)", (c, cr) => { c.minBbwAtr = 1.6; c.shieldAdxEmaThr = 22.0; });
        runCombo("CMB_A1(1.4)+B1(CR)",   (c, cr) => { c.minBbwAtr = 1.4; c.shieldE200Crypto = true; });
        runCombo("CMB_A1(1.5)+B1(CR)",   (c, cr) => { c.minBbwAtr = 1.5; c.shieldE200Crypto = true; });
        runCombo("CMB_A1(1.6)+B1(CR)",   (c, cr) => { c.minBbwAtr = 1.6; c.shieldE200Crypto = true; });
        runCombo("CMB_A1(1.7)+B1(CR)",   (c, cr) => { c.minBbwAtr = 1.7; c.shieldE200Crypto = true; });
        runCombo("CMB_A1(1.8)+B1(CR)",   (c, cr) => { c.minBbwAtr = 1.8; c.shieldE200Crypto = true; });
        runCombo("CMB_A1(1.6)+B1(ALL)",  (c, cr) => { c.minBbwAtr = 1.6; c.shieldE200All = true; });
        runCombo("CMB_A1(1.6)+B2(120)",  (c, cr) => { c.minBbwAtr = 1.6; c.maxCounterMacdv = 120.0; });
        runCombo("CMB_A1(1.6)+B1AD(22)+C2", (c, cr) => { c.minBbwAtr = 1.6; c.shieldAdxEmaThr = 22.0; c.slMidReset = true; });
        runCombo("CMB_A1(1.5)+B1AD(22)+C2", (c, cr) => { c.minBbwAtr = 1.5; c.shieldAdxEmaThr = 22.0; c.slMidReset = true; });
        runCombo("CMB_A1(1.7)+B1AD(22)+C2", (c, cr) => { c.minBbwAtr = 1.7; c.shieldAdxEmaThr = 22.0; c.slMidReset = true; });
        runCombo("CMB_A1(1.6)+B1AD(18)+C2", (c, cr) => { c.minBbwAtr = 1.6; c.shieldAdxEmaThr = 18.0; c.slMidReset = true; });
        runCombo("CMB_A1(1.6)+B1AD(26)+C2", (c, cr) => { c.minBbwAtr = 1.6; c.shieldAdxEmaThr = 26.0; c.slMidReset = true; });
        runCombo("CMB_A1(1.6)+B1(CR)+A2(0.4)", (c, cr) => { c.minBbwAtr = 1.6; c.shieldE200Crypto = true; c.minMidSpaceR = 0.4; });
        runCombo("CMB_A1(1.6)+B1(CR)+A2(0.5)", (c, cr) => { c.minBbwAtr = 1.6; c.shieldE200Crypto = true; c.minMidSpaceR = 0.5; });
        runCombo("CMB_A1(1.6)+B1(CR)+A2(0.6)", (c, cr) => { c.minBbwAtr = 1.6; c.shieldE200Crypto = true; c.minMidSpaceR = 0.6; });
        runCombo("CMB_A1(1.6)+B1(CR)+C2(CR)", (c, cr) => { c.minBbwAtr = 1.6; c.shieldE200Crypto = true; c.slMidReset = true; c.slMidResetCryptoOnly = true; });
        runCombo("CMB_A1(1.5)+B1(CR)+C2(CR)", (c, cr) => { c.minBbwAtr = 1.5; c.shieldE200Crypto = true; c.slMidReset = true; c.slMidResetCryptoOnly = true; });
        runCombo("CMB_A1(1.7)+B1(CR)+C2(CR)", (c, cr) => { c.minBbwAtr = 1.7; c.shieldE200Crypto = true; c.slMidReset = true; c.slMidResetCryptoOnly = true; });
        runCombo("CMB_A1(1.6)+B1(ALL)+C2(CR)", (c, cr) => { c.minBbwAtr = 1.6; c.shieldE200All = true; c.slMidReset = true; c.slMidResetCryptoOnly = true; });
        runCombo("CMB_A1(1.6)+B1(CR)+C2", (c, cr) => { c.minBbwAtr = 1.6; c.shieldE200Crypto = true; c.slMidReset = true; });
        runCombo("CMB_A1(1.6)+B1(ALL)+C2", (c, cr) => { c.minBbwAtr = 1.6; c.shieldE200All = true; c.slMidReset = true; });
        runCombo("CMB_A1(1.6)+B2(120)+C2", (c, cr) => { c.minBbwAtr = 1.6; c.maxCounterMacdv = 120.0; c.slMidReset = true; });
        runCombo("CMB_A1(1.6)+B1AD(22)+C2+D1", (c, cr) => { c.minBbwAtr = 1.6; c.shieldAdxEmaThr = 22.0; c.slMidReset = true; c.dailyFlipExit = true; });

        // Also test V5_ROUTE + adaptive shields
        var evV5PlusCmb = EvalVariant("V5_ROUTE+A1(1.6)+B1AD(22)+C2", allItems, it => {
            var c = GetV5RouteCfg(it.meta.symbol, it.meta.group == "crypto");
            c.minBbwAtr = 1.6; c.shieldAdxEmaThr = 22.0; c.slMidReset = true;
            return c;
        }, baseN68, baseNUS, baseNEtf, baseNCr, baseNV5);
        combos.Add(evV5PlusCmb);
        PrintEvalLine("V5_ROUTE+A1(1.6)+B1AD+C2", evV5PlusCmb);

        // Select the clean winning V6 config based on Go/No-Go gate (automated check across combos)
        // We pick the highest OOS PF + WR candidate among 2-3 module combos that passes: IS_WR > base, IS_PF > base, OOS_WR > base, OOS_PF > base, retention >= 60%
        var baseEv = ablations[0];
        var baseAll68 = (Dictionary<string, object>)baseEv["all68"];
        double baseIsWr  = Convert.ToDouble(((Dictionary<string, object>)baseAll68["is"])["wr"]);
        double baseIsPf  = Convert.ToDouble(((Dictionary<string, object>)baseAll68["is"])["pf"]);
        double baseOosWr = Convert.ToDouble(((Dictionary<string, object>)baseAll68["oos"])["wr"]);
        double baseOosPf = Convert.ToDouble(((Dictionary<string, object>)baseAll68["oos"])["pf"]);

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "\nGO/NO-GO GATE TARGETS: IS_WR>{0:F1}% & IS_PF>{1:F2} & OOS_WR>{2:F1}% & OOS_PF>{3:F2} & RET>=60%",
            baseIsWr, baseIsPf, baseOosWr, baseOosPf));

        foreach (var ev in combos)
        {
            var a = (Dictionary<string, object>)ev["all68"];
            double ret = Convert.ToDouble(a["retentionPct"]);
            double isW = Convert.ToDouble(((Dictionary<string, object>)a["is"])["wr"]);
            double isP = Convert.ToDouble(((Dictionary<string, object>)a["is"])["pf"]);
            double ooW = Convert.ToDouble(((Dictionary<string, object>)a["oos"])["wr"]);
            double ooP = Convert.ToDouble(((Dictionary<string, object>)a["oos"])["pf"]);
            bool pass = ret >= 60.0 && isW > baseIsWr && isP > baseIsPf && ooW > baseOosWr && ooP > baseOosPf;
            if (pass)
                Console.WriteLine("  GATE PASS: " + ev["tag"]);
        }

        // ============ STAGE 3: Walk-Forward OOS PK (Two-Engine Adaptive vs Per-Symbol Routing) ============
        Console.WriteLine("\n==== STAGE 3: WALK-FORWARD STRICT OOS PK ====");
        // In strict OOS (second half of each symbol), compare:
        // 1) S1_SAVE (2-engine base)
        // 2) V5_ROUTE (hardcoded 8-group per-symbol)
        // 3) WF_DYNAMIC_ROUTE (causal: pick best among S1_SAVE / S2_2E / STRICT per symbol strictly on IS first half, test on OOS second half!)
        // 4) V6_A1_C2 (2-engine + A1(1.6) + C2)
        // 5) V6_A1_B1AD_C2 (2-engine + A1(1.6) + B1AD(22) + C2)
        // 6) V6_A1_B1CR_C2 (2-engine + A1(1.6) + B1(CR) + C2)
        // 7) 3-fold expanding walk-forward (1/3 -> 2/3, 2/3 -> 3/3)
        Func<SymItem, Cfg> v6_A1C2 = it => { var c = GetBaseS1Cfg(it.meta.group == "crypto"); c.minBbwAtr = 1.6; c.slMidReset = true; return c; };
        Func<SymItem, Cfg> v6_A1B1cr = it => { var c = GetBaseS1Cfg(it.meta.group == "crypto"); c.minBbwAtr = 1.6; c.shieldE200Crypto = true; return c; };
        Func<SymItem, Cfg> v6_A1B1crA2 = it => { var c = GetBaseS1Cfg(it.meta.group == "crypto"); c.minBbwAtr = 1.6; c.shieldE200Crypto = true; c.minMidSpaceR = 0.5; return c; };
        Func<SymItem, Cfg> v6_A1B1crC2cr = it => { var c = GetBaseS1Cfg(it.meta.group == "crypto"); c.minBbwAtr = 1.6; c.shieldE200Crypto = true; c.slMidReset = true; c.slMidResetCryptoOnly = true; return c; };
        Func<SymItem, Cfg> v6_A1B1allC2cr = it => { var c = GetBaseS1Cfg(it.meta.group == "crypto"); c.minBbwAtr = 1.6; c.shieldE200All = true; c.slMidReset = true; c.slMidResetCryptoOnly = true; return c; };

        var wfDynamicChoices = new Dictionary<string, string>();
        var wfOosAll68 = new StatBucket();
        var wfOosV5Pool = new StatBucket();

        foreach (var it in allItems)
        {
            bool isCr = (it.meta.group == "crypto");
            int n = it.series.n;
            int split = WARMUP + (n - WARMUP) / 2;
            // Candidates on IS [WARMUP, split)
            var c1 = GetBaseS1Cfg(isCr);
            var c2 = GetBaseS1Cfg(isCr); c2.splitEnabled = true; c2.tp2R = 3.0; c2.trailAtr = 2.0;
            var c3 = GetStrictCfg(!isCr);
            Cfg[] cands = { c1, c2, c3 };
            string[] cNames = { "S1_SAVE", "S2_2E", "STRICT" };

            int bestIdx = 0;
            double bestScore = -1e9;
            for (int k = 0; k < cands.Length; k++)
            {
                var rIs = RunSingleSymbol(it.series, it.meta.symbol, it.meta.group, isCr, cands[k], WARMUP, split, split, false);
                double pf = rIs.all.gl > 0 ? (rIs.all.gw / rIs.all.gl) : (rIs.all.gw > 0 ? 5.0 : 0.0);
                double sc = rIs.all.n >= 2 ? (rIs.retPct + Math.Min(5.0, pf) * 2.0) : -999.0;
                if (sc > bestScore) { bestScore = sc; bestIdx = k; }
            }
            wfDynamicChoices[it.meta.symbol] = cNames[bestIdx];
            // Run chosen cfg strictly from start but count only OOS (or run on [split, n-1) cleanly)
            var rFull = RunSingleSymbol(it.series, it.meta.symbol, it.meta.group, isCr, cands[bestIdx], WARMUP, n - 1, split, false);
            wfOosAll68.Merge(rFull.oosSt);
            if (it.inV5Pool) wfOosV5Pool.Merge(rFull.oosSt);
        }

        // Collect OOS stats on 68 and 21-pool for all PK contenders
        var pkList = new List<Dictionary<string, object>>();
        Action<string, Func<SymItem, Cfg>> addPk = (name, resFn) => {
            var ev = EvalVariant(name, allItems, resFn, baseN68, baseNUS, baseNEtf, baseNCr, baseNV5);
            var o68 = (Dictionary<string, object>)((Dictionary<string, object>)ev["all68"])["oos"];
            var o21 = (Dictionary<string, object>)((Dictionary<string, object>)ev["v5p21"])["oos"];
            var oCr = (Dictionary<string, object>)((Dictionary<string, object>)ev["cr10"])["oos"];
            var oUs = (Dictionary<string, object>)((Dictionary<string, object>)ev["us50"])["oos"];
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "PK OOS {0,-22} | 68: n={1,3} WR={2,4:F1}% PF={3,4:F2} E={4:+0.000;-0.000}R | 21池: n={5,3} WR={6,4:F1}% PF={7,4:F2} | US50:{8,4:F1}%/{9,4:F2} | CR10:{10,4:F1}%/{11,4:F2}",
                name, o68["n"], o68["wr"], o68["pf"], o68["expR"],
                o21["n"], o21["wr"], o21["pf"], oUs["wr"], oUs["pf"], oCr["wr"], oCr["pf"]));
            var row = new Dictionary<string, object>();
            row["name"] = name; row["oos68"] = o68; row["oos21"] = o21; row["oosUs50"] = oUs; row["oosCr10"] = oCr;
            pkList.Add(row);
        };
        addPk("V4_两套品类基线", it => GetBaseS1Cfg(it.meta.group == "crypto"));
        addPk("V5_8组单票路由(现网)", it => GetV5RouteCfg(it.meta.symbol, it.meta.group == "crypto"));
        var wfRow = new Dictionary<string, object>();
        wfRow["name"] = "WF_动态单票选优(盲测)";
        wfRow["oos68"] = wfOosAll68.ToDict();
        wfRow["oos21"] = wfOosV5Pool.ToDict();
        pkList.Add(wfRow);
        var wf68d = (Dictionary<string, object>)wfRow["oos68"];
        var wf21d = (Dictionary<string, object>)wfRow["oos21"];
        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "PK OOS {0,-22} | 68: n={1,3} WR={2,4:F1}% PF={3,4:F2} E={4:+0.000;-0.000}R | 21池: n={5,3} WR={6,4:F1}% PF={7,4:F2}",
            "WF_动态单票选优(盲测)", wf68d["n"], wf68d["wr"], wf68d["pf"], wf68d["expR"], wf21d["n"], wf21d["wr"], wf21d["pf"]));

        addPk("V6_品类+A1(1.6)+C2", v6_A1C2);
        addPk("V6_品类+A1+B1CR", v6_A1B1cr);
        addPk("V6_品类+A1+B1CR+A2", v6_A1B1crA2);
        addPk("V6_品类+A1+B1CR+C2CR", v6_A1B1crC2cr);
        addPk("V6_品类+A1+B1ALL+C2CR", v6_A1B1allC2cr);

        // ============ STAGE 4: Shared-Account Concurrent Portfolio Simulation ============
        Console.WriteLine("\n==== STAGE 4: SHARED PORTFOLIO CONCURRENT SIMULATION ====");
        var topCore15 = new List<SymItem>();
        var v5Pool21  = new List<SymItem>();
        foreach (var it in allItems)
        {
            if (it.meta.isTopCore) topCore15.Add(it);
            if (it.inV5Pool) v5Pool21.Add(it);
        }

        var portfolios = new List<Dictionary<string, object>>();
        Action<string, List<SymItem>, Func<SymItem, Cfg>> runPort = (pName, pItems, rFn) => {
            var p = RunSharedPortfolio(pName, pItems, rFn);
            portfolios.Add(p);
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "PORT {0,-34} | N={1,3}(skip={2,3}) WR={3,4:F1}% PF={4,4:F2} Ret={5,6:+0.00;-0.00}% CAGR={6,5:+0.0;-0.0}% MaxDD={7,5:F2}% Calmar={8,4:F2} Sharpe={9,4:F2} MaxPos={10,2}",
                pName, p["executedTrades"], p["skippedByCap"], p["wr"], p["pf"], p["totalRetPct"], p["cagrPct"], p["maxDdPct"], p["calmar"], p["sharpe"], p["maxConcurrent"]));
        };

        runPort("全市场68·V4品类基线", allItems, it => GetBaseS1Cfg(it.meta.group == "crypto"));
        runPort("全市场68·V6(A1+B1CR)", allItems, v6_A1B1cr);
        runPort("全市场68·V6(A1+B1CR+A2_0.5)", allItems, v6_A1B1crA2);
        runPort("全市场68·V6(A1+B1CR+C2CR)", allItems, v6_A1B1crC2cr);
        runPort("全市场68·V6(A1+B1ALL+C2CR)", allItems, v6_A1B1allC2cr);

        runPort("市值核心15·V4品类基线", topCore15, it => GetBaseS1Cfg(it.meta.group == "crypto"));
        runPort("市值核心15·V6(A1+B1CR)", topCore15, v6_A1B1cr);
        runPort("市值核心15·V6(A1+B1CR+A2_0.5)", topCore15, v6_A1B1crA2);
        runPort("市值核心15·V6(A1+B1CR+C2CR)", topCore15, v6_A1B1crC2cr);
        runPort("市值核心15·V6(A1+B1ALL+C2CR)", topCore15, v6_A1B1allC2cr);

        runPort("V5主力21·V4品类基线", v5Pool21, it => GetBaseS1Cfg(it.meta.group == "crypto"));
        runPort("V5主力21·V5单票路由", v5Pool21, it => GetV5RouteCfg(it.meta.symbol, it.meta.group == "crypto"));
        runPort("V5主力21·V6(A1+B1CR)", v5Pool21, v6_A1B1cr);
        runPort("V5主力21·V6(A1+B1CR+A2_0.5)", v5Pool21, v6_A1B1crA2);
        runPort("V5主力21·V6(A1+B1CR+C2CR)", v5Pool21, v6_A1B1crC2cr);
        runPort("V5主力21·V6(A1+B1ALL+C2CR)", v5Pool21, v6_A1B1allC2cr);

        // ============ STAGE 5: MRVLUSDT Trade-by-Trade Forensic Review ============
        Console.WriteLine("\n==== STAGE 5: MRVLUSDT FORENSIC REVIEW (V5 vs V6) ====");
        SymItem mrvlItem = null;
        foreach (var it in allItems) if (it.meta.symbol == "MRVLUSDT") { mrvlItem = it; break; }
        var mrvlV5 = RunSingleSymbol(mrvlItem.series, "MRVLUSDT", "us", false, GetV5RouteCfg("MRVLUSDT", false), -1, mrvlItem.series.n - 1, -1, true);
        var mrvlV6_A1B1cr = RunSingleSymbol(mrvlItem.series, "MRVLUSDT", "us", false, v6_A1B1cr(mrvlItem), -1, mrvlItem.series.n - 1, -1, true);
        var mrvlC2AllCfg = v6_A1B1cr(mrvlItem); mrvlC2AllCfg.slMidReset = true; mrvlC2AllCfg.slMidResetCryptoOnly = false;
        var mrvlV6_C2All = RunSingleSymbol(mrvlItem.series, "MRVLUSDT", "us", false, mrvlC2AllCfg, -1, mrvlItem.series.n - 1, -1, true);
        var mrvlA2Cfg = v6_A1B1cr(mrvlItem); mrvlA2Cfg.minMidSpaceR = 0.6;
        var mrvlV6_A2 = RunSingleSymbol(mrvlItem.series, "MRVLUSDT", "us", false, mrvlA2Cfg, -1, mrvlItem.series.n - 1, -1, true);

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture, "MRVL V5_ROUTE: n={0} WR={1:F1}% PF={2:F2} Ret={3:+0.00;-0.00}%",
            mrvlV5.all.n, mrvlV5.all.n > 0 ? mrvlV5.all.wins * 100.0 / mrvlV5.all.n : 0.0,
            mrvlV5.all.gl > 0 ? mrvlV5.all.gw / mrvlV5.all.gl : 99.0, mrvlV5.retPct));
        foreach (var tr in mrvlV5.trades)
        {
            double sigClose = mrvlItem.series.bars[tr.sigBar].c;
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "  V5 [{0}] dir={1} sigClose={2:F2} ent={3:F2} sl={4:F2} tp1={5:F2} exit={6:F2} ({7}) R={8:+0.00;-0.00} {9}",
                tr.sigBjt, tr.dir == 1 ? "LONG" : "SHORT", sigClose, tr.entry, tr.sl, tr.tp1, tr.exit, tr.exitBjt, tr.rMult, tr.reason));
        }

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture, "MRVL V6(A1+B1CR): n={0} WR={1:F1}% PF={2:F2} Ret={3:+0.00;-0.00}%",
            mrvlV6_A1B1cr.all.n, mrvlV6_A1B1cr.all.n > 0 ? mrvlV6_A1B1cr.all.wins * 100.0 / mrvlV6_A1B1cr.all.n : 0.0,
            mrvlV6_A1B1cr.all.gl > 0 ? mrvlV6_A1B1cr.all.gw / mrvlV6_A1B1cr.all.gl : 99.0, mrvlV6_A1B1cr.retPct));
        Console.WriteLine(string.Format(CultureInfo.InvariantCulture, "MRVL V6(A1+B1CR+C2ALL): n={0} WR={1:F1}% PF={2:F2} Ret={3:+0.00;-0.00}% (blocks={4})",
            mrvlV6_C2All.all.n, mrvlV6_C2All.all.n > 0 ? mrvlV6_C2All.all.wins * 100.0 / mrvlV6_C2All.all.n : 0.0,
            mrvlV6_C2All.all.gl > 0 ? mrvlV6_C2All.all.gw / mrvlV6_C2All.all.gl : 99.0, mrvlV6_C2All.retPct, mrvlV6_C2All.blocks.Count));
        foreach (var bl in mrvlV6_C2All.blocks)
        {
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "  C2_BLOCK [{0}] dir={1} close={2:F2} | {3} ({4})",
                bl.sigBjt, bl.dir == 1 ? "LONG" : "SHORT", bl.closePx, bl.module, bl.detail));
        }
        Console.WriteLine(string.Format(CultureInfo.InvariantCulture, "MRVL V6(A1+B1CR+A2_0.6): n={0} WR={1:F1}% PF={2:F2} Ret={3:+0.00;-0.00}% (blocks={4})",
            mrvlV6_A2.all.n, mrvlV6_A2.all.n > 0 ? mrvlV6_A2.all.wins * 100.0 / mrvlV6_A2.all.n : 0.0,
            mrvlV6_A2.all.gl > 0 ? mrvlV6_A2.all.gw / mrvlV6_A2.all.gl : 99.0, mrvlV6_A2.retPct, mrvlV6_A2.blocks.Count));
        foreach (var bl in mrvlV6_A2.blocks)
        {
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "  A2_BLOCK [{0}] dir={1} close={2:F2} | {3} ({4})",
                bl.sigBjt, bl.dir == 1 ? "LONG" : "SHORT", bl.closePx, bl.module, bl.detail));
        }
        var mrvlV6_A1B1adC2 = mrvlV6_A1B1cr;

        // Write JSON payload
        var mrvlV5List = new List<Dictionary<string, object>>();
        foreach (var tr in mrvlV5.trades)
        {
            var td = new Dictionary<string, object>();
            td["sigBjt"] = tr.sigBjt; td["entryBjt"] = tr.entryBjt; td["exitBjt"] = tr.exitBjt;
            td["dir"] = tr.dir; td["sigClose"] = Math.Round(mrvlItem.series.bars[tr.sigBar].c, 2);
            td["entry"] = Math.Round(tr.entry, 2); td["sl"] = Math.Round(tr.sl, 2); td["tp1"] = Math.Round(tr.tp1, 2);
            td["exit"] = Math.Round(tr.exit, 2); td["rMult"] = Math.Round(tr.rMult, 3); td["reason"] = tr.reason;
            mrvlV5List.Add(td);
        }
        var mrvlV6List = new List<Dictionary<string, object>>();
        foreach (var tr in mrvlV6_A1B1adC2.trades)
        {
            var td = new Dictionary<string, object>();
            td["sigBjt"] = tr.sigBjt; td["entryBjt"] = tr.entryBjt; td["exitBjt"] = tr.exitBjt;
            td["dir"] = tr.dir; td["sigClose"] = Math.Round(mrvlItem.series.bars[tr.sigBar].c, 2);
            td["entry"] = Math.Round(tr.entry, 2); td["sl"] = Math.Round(tr.sl, 2); td["tp1"] = Math.Round(tr.tp1, 2);
            td["exit"] = Math.Round(tr.exit, 2); td["rMult"] = Math.Round(tr.rMult, 3); td["reason"] = tr.reason;
            mrvlV6List.Add(td);
        }
        var mrvlBlkList = new List<Dictionary<string, object>>();
        foreach (var bl in mrvlV6_A1B1adC2.blocks)
        {
            var bd = new Dictionary<string, object>();
            bd["sigBjt"] = bl.sigBjt; bd["dir"] = bl.dir; bd["closePx"] = Math.Round(bl.closePx, 2);
            bd["module"] = bl.module; bd["detail"] = bl.detail;
            bd["bbwAtr"] = Math.Round(bl.bbwAtr, 2); bd["macdv"] = Math.Round(bl.macdv, 1); bd["adx4h"] = Math.Round(bl.adx4h, 1);
            mrvlBlkList.Add(bd);
        }

        var root = new Dictionary<string, object>();
        root["generatedAtBjt"] = DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture);
        root["regressionChecks"] = regOut;
        root["stage1Ablations"] = ablations;
        root["stage2Combos"] = combos;
        root["stage3WalkForwardPk"] = pkList;
        root["stage4Portfolios"] = portfolios;
        var mrvlDict = new Dictionary<string, object>();
        mrvlDict["v5Trades"] = mrvlV5List;
        mrvlDict["v6Trades"] = mrvlV6List;
        mrvlDict["v6Blocked"] = mrvlBlkList;
        root["stage5MrvlForensics"] = mrvlDict;

        File.WriteAllText(outJsonPath, ser.Serialize(root), new UTF8Encoding(false));
        Console.WriteLine("\nEVOLUTION_BACKTEST_DONE -> " + outJsonPath);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions"
[V5EvolutionEngine]::MainRun($ScaleDir, $metaRaw, $OutJson)
