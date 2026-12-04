# 严格零未来函数 Walk-Forward 盲测引擎：
# 检验「长数据版 V5 单票择优」 vs 「现有统一 SOP_US_v2 / SOP v6」 vs 「观察池分层 + 统一动态特征自适应」
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_wf_per_symbol_vs_unified.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataRoot    = Join-Path $BacktestDir "data"
$UsMetaPath  = Join-Path $DataRoot "us_v2_expand\meta_37.json"
$CrMetaPath  = Join-Path $DataRoot "v6_longterm\longterm_meta.json"
$OutJson     = Join-Path $BacktestDir "results_wf_per_symbol_vs_unified.json"

if (-not (Test-Path $UsMetaPath)) { throw "未找到美股元数据: $UsMetaPath" }
if (-not (Test-Path $CrMetaPath)) { throw "未找到加密元数据: $CrMetaPath" }

$csCode = @'
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;

public class WfPerSymbolVsUnified
{
    public const double FEE_RT = 0.0010;      // 0.05% per side = 0.10% round trip
    public const double ANNUAL_FUND = 0.08;   // 8% annual long funding for US perp
    public static int LookaheadViolations = 0;

    public class Bar
    {
        public long OpenTime;
        public long CloseTime;
        public string DateStr;
        public int UtcKey;
        public int Year;
        public double Open, High, Low, Close, Volume;
    }

    public class TradeRec
    {
        public string Symbol;
        public string CnName;
        public string Cat;
        public string Model;
        public string Eng;
        public int SigIdx, EntryIdx, ExitIdx;
        public long EntryMs, ExitMs;
        public string EntryDate, ExitDate;
        public int EntryYear, ExitYear;
        public double EntryPrice, ExitPrice, InitialSl, RiskDist, HoldDays;
        public double NetR, SpotR;
        public double Rs63AtSig, AtrPctAtSig;
    }

    public class UsPre
    {
        public string Symbol, CnName, Cat;
        public List<Bar> Bars;
        public int N;
        public double[] Close, High, Low, Sma5, Ema20, Ema50, Ema100, Ema200, Atr14, Rsi2, Rsi7;
        public double[] Hh20, Hh40, Hh55, MyR63, SpyR63, AtrPct;
        public int[] Regime;
    }

    // ==================== Common Helpers ====================
    static List<Bar> LoadCsv(string path)
    {
        var list = new List<Bar>();
        var lines = File.ReadAllLines(path);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++)
        {
            var ln = lines[i].Trim();
            if (ln.Length == 0) continue;
            var p = ln.Split(',');
            if (p.Length < 7) continue;
            long ot = long.Parse(p[0], CultureInfo.InvariantCulture);
            long ct = long.Parse(p[1], CultureInfo.InvariantCulture);
            var dt = epoch.AddMilliseconds(ot);
            list.Add(new Bar
            {
                OpenTime = ot,
                CloseTime = ct,
                DateStr = dt.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture),
                UtcKey = dt.Year * 10000 + dt.Month * 100 + dt.Day,
                Year = dt.Year,
                Open = double.Parse(p[2], CultureInfo.InvariantCulture),
                High = double.Parse(p[3], CultureInfo.InvariantCulture),
                Low = double.Parse(p[4], CultureInfo.InvariantCulture),
                Close = double.Parse(p[5], CultureInfo.InvariantCulture),
                Volume = double.Parse(p[6], CultureInfo.InvariantCulture)
            });
        }
        return list;
    }

    static double[] CalcSma(double[] src, int len)
    {
        int n = src.Length;
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        double sum = 0;
        for (int i = 0; i < n; i++)
        {
            sum += src[i];
            if (i >= len) sum -= src[i - len];
            if (i >= len - 1) res[i] = sum / len;
        }
        return res;
    }

    static double[] CalcEma(double[] src, int len)
    {
        int n = src.Length;
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        if (n < len) return res;
        double sum = 0;
        for (int i = 0; i < len; i++) sum += src[i];
        double prev = sum / len;
        res[len - 1] = prev;
        double alpha = 2.0 / (len + 1.0);
        for (int i = len; i < n; i++)
        {
            prev = alpha * src[i] + (1.0 - alpha) * prev;
            res[i] = prev;
        }
        return res;
    }

    static double[] CalcRma(double[] src, int len)
    {
        int n = src.Length;
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        double sum = 0; int cnt = 0; bool seeded = false;
        for (int i = 0; i < n; i++)
        {
            double x = src[i];
            if (double.IsNaN(x)) { sum = 0; cnt = 0; seeded = false; continue; }
            if (!seeded) { sum += x; cnt++; if (cnt == len) { res[i] = sum / len; seeded = true; } }
            else res[i] = (res[i - 1] * (len - 1) + x) / len;
        }
        return res;
    }

    static double[] CalcStdev(double[] src, int len)
    {
        int n = src.Length;
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        for (int i = len - 1; i < n; i++)
        {
            double s = 0;
            for (int j = i - len + 1; j <= i; j++) s += src[j];
            double m = s / len, sq = 0;
            for (int j = i - len + 1; j <= i; j++) { double d = src[j] - m; sq += d * d; }
            res[i] = Math.Sqrt(sq / len);
        }
        return res;
    }

    static double[] CalcAtr(List<Bar> bars, int len)
    {
        int n = bars.Count;
        var tr = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i == 0) tr[i] = bars[i].High - bars[i].Low;
            else tr[i] = Math.Max(bars[i].High - bars[i].Low, Math.Max(Math.Abs(bars[i].High - bars[i - 1].Close), Math.Abs(bars[i].Low - bars[i - 1].Close)));
        }
        return CalcRma(tr, len);
    }

    static double[] CalcRsi(double[] src, int len)
    {
        int n = src.Length;
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        if (n <= len) return res;
        double avgGain = 0, avgLoss = 0;
        for (int i = 1; i <= len; i++)
        {
            double chg = src[i] - src[i - 1];
            if (chg > 0) avgGain += chg; else avgLoss += -chg;
        }
        avgGain /= len; avgLoss /= len;
        res[len] = avgLoss == 0 ? 100.0 : (avgGain == 0 ? 0.0 : 100.0 - 100.0 / (1.0 + avgGain / avgLoss));
        for (int i = len + 1; i < n; i++)
        {
            double chg = src[i] - src[i - 1];
            double g = chg > 0 ? chg : 0.0;
            double l = chg < 0 ? -chg : 0.0;
            avgGain = (avgGain * (len - 1) + g) / len;
            avgLoss = (avgLoss * (len - 1) + l) / len;
            res[i] = avgLoss == 0 ? 100.0 : (avgGain == 0 ? 0.0 : 100.0 - 100.0 / (1.0 + avgGain / avgLoss));
        }
        return res;
    }

    static double[] CalcAdx(List<Bar> bars, int len)
    {
        int n = bars.Count;
        var tr = new double[n];
        var pdm = new double[n];
        var ndm = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i == 0) { tr[i] = bars[i].High - bars[i].Low; pdm[i] = 0; ndm[i] = 0; }
            else
            {
                tr[i] = Math.Max(bars[i].High - bars[i].Low, Math.Max(Math.Abs(bars[i].High - bars[i - 1].Close), Math.Abs(bars[i].Low - bars[i - 1].Close)));
                double up = bars[i].High - bars[i - 1].High;
                double dn = bars[i - 1].Low - bars[i].Low;
                pdm[i] = (up > dn && up > 0) ? up : 0.0;
                ndm[i] = (dn > up && dn > 0) ? dn : 0.0;
            }
        }
        var atr = CalcRma(tr, len);
        var pdiR = CalcRma(pdm, len);
        var ndiR = CalcRma(ndm, len);
        var dx = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (double.IsNaN(atr[i]) || atr[i] <= 0 || double.IsNaN(pdiR[i]) || double.IsNaN(ndiR[i])) { dx[i] = double.NaN; continue; }
            double pdi = 100.0 * pdiR[i] / atr[i];
            double ndi = 100.0 * ndiR[i] / atr[i];
            double s = pdi + ndi;
            dx[i] = s > 0 ? 100.0 * Math.Abs(pdi - ndi) / s : 0.0;
        }
        return CalcRma(dx, len);
    }

    static double[] CalcHighestPrev(double[] high, int len)
    {
        int n = high.Length;
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        for (int i = len; i < n; i++)
        {
            double mx = double.MinValue;
            for (int j = i - len; j < i; j++) if (high[j] > mx) mx = high[j];
            res[i] = mx;
        }
        return res;
    }

    static double[] CalcLowestPrev(double[] low, int len)
    {
        int n = low.Length;
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        for (int i = len; i < n; i++)
        {
            double mn = double.MaxValue;
            for (int j = i - len; j < i; j++) if (low[j] < mn) mn = low[j];
            res[i] = mn;
        }
        return res;
    }

    static double[] AlignByDate(List<Bar> target, List<Bar> srcBars, double[] srcVals)
    {
        int n = target.Count;
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        int j = -1;
        for (int i = 0; i < n; i++)
        {
            string dt = target[i].DateStr;
            while (j + 1 < srcBars.Count && string.CompareOrdinal(srcBars[j + 1].DateStr, dt) <= 0) j++;
            if (j >= 0) res[i] = srcVals[j];
        }
        return res;
    }

    static double NormCdf(double x)
    {
        double sign = x < 0 ? -1.0 : 1.0;
        double ax = Math.Abs(x) / Math.Sqrt(2.0);
        double t = 1.0 / (1.0 + 0.3275911 * ax);
        double y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.Exp(-ax * ax);
        return 0.5 * (1.0 + sign * y);
    }

    static Dictionary<string, object> SummarizeTradeList(string name, List<TradeRec> trades, bool useSpot, int clusterDays)
    {
        var m = new Dictionary<string, object>();
        m["name"] = name;
        int n = trades.Count;
        m["trades"] = n;
        int wins = 0;
        double sumPos = 0, sumNeg = 0, sumR = 0, sumHold = 0;
        var clusters = new Dictionary<long, double>();
        var rList = new List<double>();
        var yrR = new Dictionary<string, double>();
        var epoch = new DateTime(2016, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        foreach (var t in trades)
        {
            double r = useSpot ? t.SpotR : t.NetR;
            rList.Add(r);
            sumR += r;
            sumHold += t.HoldDays;
            if (r > 0) { wins++; sumPos += r; } else sumNeg += -r;
            var dt = DateTime.ParseExact(t.EntryDate, "yyyy-MM-dd", CultureInfo.InvariantCulture);
            long bkt = (long)(dt - epoch).TotalDays / clusterDays;
            if (!clusters.ContainsKey(bkt)) clusters[bkt] = 0.0;
            clusters[bkt] += r;
            string yk = t.EntryYear.ToString(CultureInfo.InvariantCulture);
            if (!yrR.ContainsKey(yk)) yrR[yk] = 0.0;
            yrR[yk] += r;
        }
        double wr = n > 0 ? (double)wins / n * 100.0 : 0.0;
        double pf = sumNeg > 0 ? sumPos / sumNeg : (sumPos > 0 ? 99.99 : 0.0);
        double expR = n > 0 ? sumR / n : 0.0;
        double ex2 = 0.0;
        if (rList.Count > 2) { rList.Sort(); ex2 = sumR - rList[rList.Count - 1] - rList[rList.Count - 2]; }

        int k = clusters.Count;
        double tStat = 0, pVal = 1.0;
        if (k >= 3)
        {
            var vals = clusters.Values.ToList();
            double mean = vals.Average();
            double vs = vals.Sum(v => (v - mean) * (v - mean));
            double sd = Math.Sqrt(vs / (k - 1));
            if (sd > 1e-9) { tStat = mean / (sd / Math.Sqrt(k)); pVal = 1.0 - NormCdf(tStat); }
        }
        var yrOut = new Dictionary<string, double>();
        foreach (var kv in yrR.OrderBy(x => x.Key)) yrOut[kv.Key] = Math.Round(kv.Value, 2);

        m["wr"] = Math.Round(wr, 1);
        m["pf"] = Math.Round(pf, 2);
        m["expR"] = Math.Round(expR, 3);
        m["sumR"] = Math.Round(sumR, 2);
        m["exTop2R"] = Math.Round(ex2, 2);
        m["clusters"] = k;
        m["tStat"] = Math.Round(tStat, 2);
        m["pVal"] = Math.Round(pVal, 4);
        m["avgHoldDays"] = n > 0 ? Math.Round(sumHold / n, 1) : 0.0;
        m["yearlyR"] = yrOut;
        return m;
    }

    // Shared-capital multi-slot portfolio simulator directly from pre-generated zero-lookahead trades
    // (Strict chronological event-driven: exits processed before entries on same timestamp; simultaneous entries sorted by sortByRs)
    static Dictionary<string, object> SimPortfolioFromTrades(
        string name, List<TradeRec> allTrades, bool useSpot,
        int maxTotalSlots, int capA, int capB, int capC,
        bool sortByRs, double riskPct, double yearsSpan
    )
    {
        var m = new Dictionary<string, object>();
        m["name"] = name;
        // Group entries and exits by EntryMs / ExitMs
        var byEntry = new SortedDictionary<long, List<TradeRec>>();
        foreach (var t in allTrades)
        {
            if (!byEntry.ContainsKey(t.EntryMs)) byEntry[t.EntryMs] = new List<TradeRec>();
            byEntry[t.EntryMs].Add(t);
        }

        double eq = 10000.0, peak = 10000.0, maxDd = 0.0;
        double gw = 0.0, gl = 0.0, sumR = 0.0;
        int taken = 0, wins = 0, skipped = 0;
        var active = new List<TradeRec>();
        var takenList = new List<TradeRec>();
        var yrEqStart = new Dictionary<int, double>();
        var yrEqEnd = new Dictionary<int, double>();

        var allTimes = new SortedSet<long>();
        foreach (var t in allTrades) { allTimes.Add(t.EntryMs); allTimes.Add(t.ExitMs); }

        foreach (long ts in allTimes)
        {
            // 1. Process exits at ts
            for (int i = active.Count - 1; i >= 0; i--)
            {
                var tr = active[i];
                if (tr.ExitMs <= ts)
                {
                    double r = useSpot ? tr.SpotR : tr.NetR;
                    double pnl = eq * riskPct * r;
                    eq += pnl;
                    if (eq > peak) peak = eq;
                    double dd = (peak - eq) / peak * 100.0;
                    if (dd > maxDd) maxDd = dd;
                    if (pnl > 0) { wins++; gw += pnl; } else gl += -pnl;
                    sumR += r;
                    if (!yrEqStart.ContainsKey(tr.ExitYear)) yrEqStart[tr.ExitYear] = eq - pnl;
                    yrEqEnd[tr.ExitYear] = eq;
                    active.RemoveAt(i);
                }
            }

            // 2. Process entries at ts
            List<TradeRec> cands;
            if (byEntry.TryGetValue(ts, out cands))
            {
                if (sortByRs)
                {
                    cands.Sort((a, b) => b.Rs63AtSig.CompareTo(a.Rs63AtSig));
                }
                else
                {
                    cands.Sort((a, b) => string.CompareOrdinal(a.Symbol, b.Symbol));
                }

                foreach (var tr in cands)
                {
                    // One position per symbol at a time
                    bool symBusy = false;
                    int cntA = 0, cntB = 0, cntC = 0;
                    foreach (var a in active)
                    {
                        if (a.Symbol == tr.Symbol) symBusy = true;
                        if (a.Eng == "A") cntA++;
                        else if (a.Eng == "B") cntB++;
                        else if (a.Eng == "C") cntC++;
                    }
                    if (symBusy) { skipped++; continue; }
                    if (active.Count >= maxTotalSlots) { skipped++; continue; }
                    if (capA > 0 && tr.Eng == "A" && cntA >= capA) { skipped++; continue; }
                    if (capB > 0 && tr.Eng == "B" && cntB >= capB) { skipped++; continue; }
                    if (capC > 0 && tr.Eng == "C" && cntC >= capC) { skipped++; continue; }

                    active.Add(tr);
                    takenList.Add(tr);
                    taken++;
                }
            }
        }

        // Close any remaining active (should be 0 since all ExitMs are in allTimes)
        double retPct = (eq / 10000.0 - 1.0) * 100.0;
        double cagr = (yearsSpan > 0 && eq > 0) ? (Math.Pow(eq / 10000.0, 1.0 / yearsSpan) - 1.0) * 100.0 : 0.0;
        double calmar = maxDd > 0.01 ? cagr / maxDd : 0.0;
        double pf = gl > 0 ? gw / gl : (gw > 0 ? 99.99 : 0.0);
        double wr = taken > 0 ? (double)wins / taken * 100.0 : 0.0;

        m["trades"] = taken;
        m["skipped"] = skipped;
        m["wr"] = Math.Round(wr, 1);
        m["pf"] = Math.Round(pf, 2);
        m["sumR"] = Math.Round(sumR, 2);
        m["retPct"] = Math.Round(retPct, 2);
        m["cagrPct"] = Math.Round(cagr, 1);
        m["maxDdPct"] = Math.Round(maxDd, 2);
        m["calmar"] = Math.Round(calmar, 2);
        return m;
    }

    // ==================== TRACK 1: US 34 SYMBOLS 10Y DAILY ====================
    static List<TradeRec> RunUsModel(UsPre pre, string modelId, double minAtrPct)
    {
        var trades = new List<TradeRec>();
        if (modelId == "M0_OFF") return trades;

        bool isEtfPos = (pre.Cat == "etf_pos");
        bool engAOn = false, engBOn = false, engCOn = false;
        int dcLen = 40;
        double trailAtr = 3.5;
        bool useRs = true;
        double pullTpR = 2.5;

        if (modelId == "M1_USV2_DEF") { engAOn = !isEtfPos; engBOn = isEtfPos; engCOn = true; }
        else if (modelId == "M2_PURE_A_DC40") { engAOn = true; dcLen = 40; trailAtr = 3.5; useRs = true; }
        else if (modelId == "M3_PURE_A_DC20") { engAOn = true; dcLen = 20; trailAtr = 3.0; useRs = true; }
        else if (modelId == "M4_PURE_A_DC55") { engAOn = true; dcLen = 55; trailAtr = 4.0; useRs = true; }
        else if (modelId == "M5_PURE_A_NORS") { engAOn = true; dcLen = 40; trailAtr = 3.5; useRs = false; }
        else if (modelId == "M6_PURE_B_25R")  { engBOn = true; pullTpR = 2.5; }
        else if (modelId == "M7_PURE_B_35R")  { engBOn = true; pullTpR = 3.5; }
        else if (modelId == "M8_PURE_C_RSI2") { engCOn = true; }
        else if (modelId == "U1_PURE_AB")     { engAOn = !isEtfPos; engBOn = isEtfPos; engCOn = false; }

        double[] hhArr = (dcLen == 20) ? pre.Hh20 : (dcLen == 55 ? pre.Hh55 : pre.Hh40);

        bool hasPos = false;
        string posEng = "";
        int posSigIdx = -1, posEb = -1;
        double posEntry = 0, posSl = 0, posInitSl = 0, posTp = double.NaN, peakFav = 0;
        double posRs = 0, posAtrPct = 0;
        bool pendExit = false;

        bool pendEntry = false;
        string pendEng = "";
        int pendSigIdx = -1;
        double pendSl = 0, pendAtr = 0, pendRs = 0, pendAtrPct = 0;
        int lastSig = -999;

        int n = pre.N;
        for (int i = 0; i < n; i++)
        {
            var b = pre.Bars[i];
            double o = b.Open, h = b.High, l = b.Low, c = b.Close;

            if (pendEntry)
            {
                double sd = o - pendSl;
                if (sd > 0 && sd <= 5.0 * pendAtr)
                {
                    hasPos = true;
                    posEng = pendEng;
                    posSigIdx = pendSigIdx;
                    posEb = i;
                    posEntry = o;
                    posSl = pendSl;
                    posInitSl = pendSl;
                    posTp = (pendEng == "B") ? (o + pullTpR * sd) : double.NaN;
                    peakFav = o;
                    posRs = pendRs;
                    posAtrPct = pendAtrPct;
                    pendExit = false;
                }
                pendEntry = false;
            }

            if (hasPos && i > posEb)
            {
                bool closed = false;
                double exitPx = double.NaN;

                if (pendExit)
                {
                    closed = true; exitPx = o; hasPos = false; pendExit = false;
                }
                else if (posEng == "A")
                {
                    if (o <= posSl || l <= posSl) { exitPx = (o <= posSl) ? o : posSl; closed = true; hasPos = false; }
                    else if (!double.IsNaN(pre.Atr14[i]))
                    {
                        if (h > peakFav) peakFav = h;
                        double cnd = peakFav - trailAtr * pre.Atr14[i];
                        if (cnd > posSl) posSl = cnd;
                    }
                }
                else if (posEng == "B")
                {
                    if (o <= posSl || l <= posSl) { exitPx = (o <= posSl) ? o : posSl; closed = true; hasPos = false; }
                    else if (!double.IsNaN(posTp) && (o >= posTp || h >= posTp)) { exitPx = (o >= posTp) ? o : posTp; closed = true; hasPos = false; }
                }
                else if (posEng == "C")
                {
                    if (o <= posSl || l <= posSl) { exitPx = (o <= posSl) ? o : posSl; closed = true; hasPos = false; }
                    else if (c > pre.Sma5[i] || (i - posEb) >= 10) { pendExit = true; }
                }

                if (closed)
                {
                    if (posEb != posSigIdx + 1 || i <= posEb || Math.Abs(posEntry - pre.Bars[posEb].Open) > 1e-9)
                    {
                        LookaheadViolations++;
                    }
                    double sd = posEntry - posInitSl;
                    double holdDays = Math.Max(1.0, (b.OpenTime - pre.Bars[posEb].OpenTime) / 86400000.0);
                    double grossR = (exitPx - posEntry) / sd;
                    double feeR = (FEE_RT * posEntry) / sd;
                    double fundR = (ANNUAL_FUND * (holdDays / 365.0) * posEntry) / sd;
                    trades.Add(new TradeRec
                    {
                        Symbol = pre.Symbol, CnName = pre.CnName, Cat = pre.Cat, Model = modelId, Eng = posEng,
                        SigIdx = posSigIdx, EntryIdx = posEb, ExitIdx = i,
                        EntryMs = pre.Bars[posEb].OpenTime, ExitMs = b.OpenTime,
                        EntryDate = pre.Bars[posEb].DateStr, ExitDate = b.DateStr,
                        EntryYear = pre.Bars[posEb].Year, ExitYear = b.Year,
                        EntryPrice = posEntry, ExitPrice = exitPx, InitialSl = posInitSl, RiskDist = sd,
                        HoldDays = holdDays, NetR = grossR - feeR - fundR, SpotR = grossR - feeR,
                        Rs63AtSig = posRs, AtrPctAtSig = posAtrPct
                    });
                }
            }

            if (!hasPos && (i - lastSig >= 3))
            {
                bool indOk = !double.IsNaN(pre.Ema200[i]) && !double.IsNaN(pre.Atr14[i]) && pre.Atr14[i] > 0
                             && !double.IsNaN(hhArr[i]) && !double.IsNaN(pre.Rsi2[i]) && !double.IsNaN(pre.Sma5[i]);
                if (indOk && pre.AtrPct[i] >= minAtrPct)
                {
                    int reg = pre.Regime[i];
                    bool passA = (reg >= 1);
                    bool passBC = (reg == 2);
                    double myR = pre.MyR63[i];
                    double spR = pre.SpyR63[i];
                    bool rsOk = (!useRs) || double.IsNaN(spR) || (!double.IsNaN(myR) && myR >= spR);
                    double rsVal = (!double.IsNaN(myR) && !double.IsNaN(spR)) ? (myR - spR) : 0.0;

                    bool rawA = engAOn && passA && rsOk && (c > hhArr[i]) && (c > pre.Ema100[i]) && (c > o);
                    bool trdB = (c > pre.Ema200[i]) && (pre.Ema20[i] > pre.Ema50[i]) && (pre.Ema50[i] > pre.Ema200[i]);
                    bool tchB = (i >= 1) && (
                        (l <= pre.Ema20[i]) || (pre.Bars[i - 1].Low <= pre.Ema20[i - 1]) ||
                        (!double.IsNaN(pre.Rsi7[i]) && !double.IsNaN(pre.Rsi7[i - 1]) && Math.Min(pre.Rsi7[i], pre.Rsi7[i - 1]) <= 40.0)
                    );
                    bool rawB = engBOn && passBC && trdB && tchB && (c > pre.Ema20[i]) && (c > o);
                    bool rawC = engCOn && passBC && (c > pre.Ema200[i]) && (pre.Rsi2[i] <= 5.0);

                    if (rawA)
                    {
                        lastSig = i; pendEntry = true; pendEng = "A"; pendSigIdx = i;
                        pendSl = c - 2.0 * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i];
                    }
                    else if (rawB)
                    {
                        lastSig = i; pendEntry = true; pendEng = "B"; pendSigIdx = i;
                        pendSl = c - 2.0 * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i];
                    }
                    else if (rawC)
                    {
                        lastSig = i; pendEntry = true; pendEng = "C"; pendSigIdx = i;
                        pendSl = c - 3.0 * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i];
                    }
                }
            }
        }
        return trades;
    }

    // ==================== TRACK 2: CRYPTO 10 COINS 5.9Y 4H ====================
    static List<Bar> AggregateDailyFrom4h(List<Bar> b4)
    {
        var list = new List<Bar>();
        Bar cur = null;
        foreach (var x in b4)
        {
            if (cur == null || x.UtcKey != cur.UtcKey)
            {
                if (cur != null) list.Add(cur);
                cur = new Bar { OpenTime = x.OpenTime, CloseTime = x.CloseTime, DateStr = x.DateStr, UtcKey = x.UtcKey, Year = x.Year, Open = x.Open, High = x.High, Low = x.Low, Close = x.Close, Volume = x.Volume };
            }
            else
            {
                if (x.High > cur.High) cur.High = x.High;
                if (x.Low < cur.Low) cur.Low = x.Low;
                cur.Close = x.Close; cur.CloseTime = x.CloseTime; cur.Volume += x.Volume;
            }
        }
        if (cur != null) list.Add(cur);
        return list;
    }

    static List<TradeRec> RunCryptoModel(string sym, string cn, List<Bar> b4, string modelId)
    {
        var trades = new List<TradeRec>();
        if (modelId == "C0_OFF") return trades;

        int n = b4.Count;
        var cl = b4.Select(x => x.Close).ToArray();
        var hi = b4.Select(x => x.High).ToArray();
        var lo = b4.Select(x => x.Low).ToArray();

        int bbLen = (modelId == "C3_V5_BB42") ? 42 : 20;
        var bbM = CalcSma(cl, bbLen);
        var bbS = CalcStdev(cl, bbLen);
        var a14 = CalcAtr(b4, 14);
        var r7 = CalcRsi(cl, 7);
        var e200 = CalcEma(cl, 200);
        var hh40 = CalcHighestPrev(hi, 40);
        var ll40 = CalcLowestPrev(lo, 40);

        var dBars = AggregateDailyFrom4h(b4);
        var dc = dBars.Select(x => x.Close).ToArray();
        var de10 = CalcEma(dc, 10);
        var de34 = CalcEma(dc, 34);
        var dAdx = CalcAdx(dBars, 14);

        var dReady = new bool[n];
        var dBull = new bool[n];
        var dBear = new bool[n];
        var dAdxArr = new double[n];
        int dp = -1;
        for (int i = 0; i < n; i++)
        {
            while (dp + 1 < dBars.Count && dBars[dp + 1].UtcKey < b4[i].UtcKey) dp++;
            if (dp >= 0 && !double.IsNaN(de10[dp]) && !double.IsNaN(de34[dp]))
            {
                dReady[i] = true;
                dBull[i] = dc[dp] > de34[dp] && de10[dp] > de34[dp];
                dBear[i] = dc[dp] < de34[dp] && de10[dp] < de34[dp];
                dAdxArr[i] = dAdx[dp];
            }
        }

        bool isDc = (modelId == "C5_DC40");
        bool useAdx = (modelId == "C2_V6_ADX25");
        bool useE200 = (modelId != "C6_V6_NO_E200");
        bool useA1 = (modelId != "C3_V5_BB42");
        bool use2E = (modelId == "C4_V6_2E");

        int startB = Math.Min(300, Math.Max(0, n - 2));
        bool hasPos = false, tp1Hit = false;
        int pdir = 0, eb = -1, sb = -1, lastSig = -999;
        double ent = 0, initSl = 0, curSl = 0, tp1 = 0, bePx = 0, peakH = 0, troughL = 0, realizedR = 0;

        for (int i = startB; i < n - 1; i++)
        {
            var x = b4[i];
            if (hasPos && i > eb)
            {
                bool clNow = false;
                double exPx = double.NaN;
                double sd = Math.Abs(ent - initSl);
                if (isDc)
                {
                    if (pdir == 1)
                    {
                        if (x.Open <= curSl || x.Low <= curSl) { exPx = x.Open <= curSl ? x.Open : curSl; clNow = true; }
                        else if (!double.IsNaN(a14[i])) { if (x.High > peakH) peakH = x.High; double cnd = peakH - 3.5 * a14[i]; if (cnd > curSl) curSl = cnd; }
                    }
                    else
                    {
                        if (x.Open >= curSl || x.High >= curSl) { exPx = x.Open >= curSl ? x.Open : curSl; clNow = true; }
                        else if (!double.IsNaN(a14[i])) { if (x.Low < troughL) troughL = x.Low; double cnd = troughL + 3.5 * a14[i]; if (cnd < curSl) curSl = cnd; }
                    }
                }
                else
                {
                    if (pdir == 1)
                    {
                        if (x.Open <= curSl || x.Low <= curSl) { exPx = x.Open <= curSl ? x.Open : curSl; clNow = true; }
                        else if (!tp1Hit && (x.Open >= tp1 || x.High >= tp1))
                        {
                            double px1 = x.Open >= tp1 ? x.Open : tp1;
                            if (!use2E) { exPx = px1; clNow = true; }
                            else
                            {
                                realizedR += 0.5 * ((px1 - ent) / sd - (FEE_RT * ent) / sd);
                                tp1Hit = true;
                                if (bePx > curSl) curSl = bePx;
                                peakH = x.High;
                            }
                        }
                        if (!clNow && tp1Hit && use2E && !double.IsNaN(a14[i]))
                        {
                            if (x.High > peakH) peakH = x.High;
                            double cnd = peakH - 2.0 * a14[i];
                            if (cnd > curSl) curSl = cnd;
                        }
                    }
                    else
                    {
                        if (x.Open >= curSl || x.High >= curSl) { exPx = x.Open >= curSl ? x.Open : curSl; clNow = true; }
                        else if (!tp1Hit && (x.Open <= tp1 || x.Low <= tp1))
                        {
                            double px1 = x.Open <= tp1 ? x.Open : tp1;
                            if (!use2E) { exPx = px1; clNow = true; }
                            else
                            {
                                realizedR += 0.5 * ((ent - px1) / sd - (FEE_RT * ent) / sd);
                                tp1Hit = true;
                                if (bePx < curSl) curSl = bePx;
                                troughL = x.Low;
                            }
                        }
                        if (!clNow && tp1Hit && use2E && !double.IsNaN(a14[i]))
                        {
                            if (x.Low < troughL) troughL = x.Low;
                            double cnd = troughL + 2.0 * a14[i];
                            if (cnd < curSl) curSl = cnd;
                        }
                    }
                }

                if (clNow)
                {
                    if (eb != sb + 1 || i <= eb || Math.Abs(ent - b4[eb].Open) > 1e-9) LookaheadViolations++;
                    double remW = (use2E && tp1Hit) ? 0.5 : 1.0;
                    double grossRem = (pdir == 1 ? (exPx - ent) : (ent - exPx)) / sd;
                    double feeRem = (FEE_RT * ent) / sd;
                    double totR = realizedR + remW * (grossRem - feeRem);
                    double holdDays = Math.Max(0.17, (x.OpenTime - b4[eb].OpenTime) / 86400000.0);
                    trades.Add(new TradeRec
                    {
                        Symbol = sym, CnName = cn, Cat = "crypto", Model = modelId, Eng = isDc ? "DC" : "SOP",
                        SigIdx = sb, EntryIdx = eb, ExitIdx = i,
                        EntryMs = b4[eb].OpenTime, ExitMs = x.OpenTime,
                        EntryDate = b4[eb].DateStr, ExitDate = x.DateStr,
                        EntryYear = b4[eb].Year, ExitYear = x.Year,
                        EntryPrice = ent, ExitPrice = exPx, InitialSl = initSl, RiskDist = sd,
                        HoldDays = holdDays, NetR = totR, SpotR = totR, Rs63AtSig = 0.0, AtrPctAtSig = 0.0
                    });
                    hasPos = false; tp1Hit = false; realizedR = 0;
                }
            }

            if (!hasPos && i - lastSig >= 4)
            {
                if (double.IsNaN(a14[i]) || a14[i] <= 0 || double.IsNaN(e200[i])) continue;
                int sigDir = 0;
                if (isDc)
                {
                    if (!double.IsNaN(hh40[i]) && !double.IsNaN(ll40[i]))
                    {
                        if (x.Close > hh40[i] && x.Close > e200[i] && x.Close > x.Open) sigDir = 1;
                        else if (x.Close < ll40[i] && x.Close < e200[i] && x.Close < x.Open) sigDir = -1;
                    }
                }
                else
                {
                    if (!dReady[i] || double.IsNaN(bbM[i]) || double.IsNaN(bbS[i]) || double.IsNaN(r7[i])) continue;
                    double effAtr = Math.Max(a14[i], x.Close * 0.002);
                    double bbHalf = 1.8 * bbS[i];
                    if (useA1 && bbHalf < 1.6 * effAtr) continue;
                    if (useAdx && (double.IsNaN(dAdxArr[i]) || dAdxArr[i] < 25.0)) continue;
                    double body = Math.Abs(x.Close - x.Open);
                    if (body > 2.2 * effAtr) continue;

                    double lowB = bbM[i] - bbHalf;
                    double upB = bbM[i] + bbHalf;
                    bool longOk = dBull[i] && (!useE200 || x.Close > e200[i]) && x.Low <= lowB && x.Close > lowB && r7[i] <= 30.0 && x.Close > x.Open;
                    bool shortOk = dBear[i] && (!useE200 || x.Close < e200[i]) && x.High >= upB && x.Close < upB && r7[i] >= 70.0 && x.Close < x.Open;
                    if (longOk) sigDir = 1;
                    else if (shortOk) sigDir = -1;
                }

                if (sigDir != 0)
                {
                    double nextO = b4[i + 1].Open;
                    double slDist = 2.0 * a14[i];
                    double slPx = (sigDir == 1) ? (x.Close - slDist) : (x.Close + slDist);
                    double realSd = (sigDir == 1) ? (nextO - slPx) : (slPx - nextO);
                    if (realSd > 0 && realSd <= 4.0 * a14[i])
                    {
                        lastSig = i; hasPos = true; tp1Hit = false; realizedR = 0;
                        pdir = sigDir; sb = i; eb = i + 1; ent = nextO; initSl = slPx; curSl = slPx;
                        tp1 = (sigDir == 1) ? (ent + 1.15 * realSd) : (ent - 1.15 * realSd);
                        bePx = (sigDir == 1) ? (ent * 1.0012) : (ent * 0.9988);
                        peakH = b4[eb].High; troughL = b4[eb].Low;
                    }
                }
            }
        }
        return trades;
    }

    public static string RunAll(string dataRoot, string usMetaPath, string crMetaPath)
    {
        var jss = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        var usMeta = jss.Deserialize<Dictionary<string, object>>(File.ReadAllText(usMetaPath));
        var usItems = (System.Collections.IEnumerable)usMeta["items"];

        // Load QQQ, SPY, VIX
        var vixObj = (Dictionary<string, object>)usMeta["vix"];
        var vixBars = LoadCsv(Path.Combine(dataRoot, Path.Combine((string)vixObj["dir"], (string)vixObj["csv"])));
        List<Bar> qqqBars = null, spyBars = null;
        foreach (Dictionary<string, object> it in usItems)
        {
            string sym = (string)it["symbol"];
            string p = Path.Combine(dataRoot, Path.Combine((string)it["dir"], (string)it["csv"]));
            if (sym == "QQQUSDT") qqqBars = LoadCsv(p);
            if (sym == "SPYUSDT") spyBars = LoadCsv(p);
        }

        var qClose = qqqBars.Select(b => b.Close).ToArray();
        var qE50 = CalcEma(qClose, 50);
        var qE200 = CalcEma(qClose, 200);
        var vClose = vixBars.Select(b => b.Close).ToArray();
        var vAlignedToQ = AlignByDate(qqqBars, vixBars, vClose);
        var qReg = new double[qqqBars.Count];
        for (int i = 0; i < qqqBars.Count; i++)
        {
            if (double.IsNaN(qE50[i]) || double.IsNaN(qE200[i])) { qReg[i] = 2; continue; }
            bool vHigh = !double.IsNaN(vAlignedToQ[i]) && vAlignedToQ[i] >= 28.0;
            bool bear = (qClose[i] < qE200[i] && qE50[i] < qE200[i]);
            bool sbull = (qClose[i] > qE50[i] && qE50[i] > qE200[i] && !vHigh);
            qReg[i] = bear ? -1 : (sbull ? 2 : 1);
        }

        var sClose = spyBars.Select(b => b.Close).ToArray();
        var sR63 = new double[spyBars.Count];
        for (int i = 0; i < spyBars.Count; i++) sR63[i] = (i >= 63 && sClose[i - 63] > 0) ? (sClose[i] / sClose[i - 63] - 1.0) : double.NaN;

        // Build UsPre for 34 valid symbols (exclude etf_inv and gold)
        var usPres = new List<UsPre>();
        foreach (Dictionary<string, object> it in usItems)
        {
            string cat = (string)it["cat"];
            if (cat == "etf_inv" || cat == "gold") continue;
            string sym = (string)it["symbol"];
            string cn = (string)it["cnName"];
            string p = Path.Combine(dataRoot, Path.Combine((string)it["dir"], (string)it["csv"]));
            var bars = LoadCsv(p);
            int n = bars.Count;
            var cl = bars.Select(b => b.Close).ToArray();
            var hi = bars.Select(b => b.High).ToArray();
            var lo = bars.Select(b => b.Low).ToArray();
            var atr14 = CalcAtr(bars, 14);
            var atrPct = new double[n];
            var myR63 = new double[n];
            for (int i = 0; i < n; i++)
            {
                atrPct[i] = (!double.IsNaN(atr14[i]) && cl[i] > 0) ? (atr14[i] / cl[i]) : 0.0;
                myR63[i] = (i >= 63 && cl[i - 63] > 0) ? (cl[i] / cl[i - 63] - 1.0) : double.NaN;
            }
            var regD = AlignByDate(bars, qqqBars, qReg);
            var regI = new int[n];
            for (int i = 0; i < n; i++) regI[i] = double.IsNaN(regD[i]) ? 2 : (int)Math.Round(regD[i]);

            usPres.Add(new UsPre
            {
                Symbol = sym, CnName = cn, Cat = cat, Bars = bars, N = n,
                Close = cl, High = hi, Low = lo,
                Sma5 = CalcSma(cl, 5), Ema20 = CalcEma(cl, 20), Ema50 = CalcEma(cl, 50),
                Ema100 = CalcEma(cl, 100), Ema200 = CalcEma(cl, 200),
                Atr14 = atr14, Rsi2 = CalcRsi(cl, 2), Rsi7 = CalcRsi(cl, 7),
                Hh20 = CalcHighestPrev(hi, 20), Hh40 = CalcHighestPrev(hi, 40), Hh55 = CalcHighestPrev(hi, 55),
                MyR63 = myR63, SpyR63 = AlignByDate(bars, spyBars, sR63),
                AtrPct = atrPct, Regime = regI
            });
        }

        // Precompute candidate models per US symbol
        string[] usModels = { "M0_OFF", "M1_USV2_DEF", "M2_PURE_A_DC40", "M3_PURE_A_DC20", "M4_PURE_A_DC55", "M5_PURE_A_NORS", "M6_PURE_B_25R", "M7_PURE_B_35R", "M8_PURE_C_RSI2" };
        var usCache = new Dictionary<string, Dictionary<string, List<TradeRec>>>();
        var u0All10Y = new List<TradeRec>();
        var u1All10Y = new List<TradeRec>();
        foreach (var pre in usPres)
        {
            var dict = new Dictionary<string, List<TradeRec>>();
            foreach (var mid in usModels) dict[mid] = RunUsModel(pre, mid, 0.0);
            dict["U1_PURE_AB"] = RunUsModel(pre, "U1_PURE_AB", 0.0);
            usCache[pre.Symbol] = dict;
            u0All10Y.AddRange(dict["M1_USV2_DEF"]);
            u1All10Y.AddRange(dict["U1_PURE_AB"]);
        }

        // Regression check against docs/us_v2_pine_full_verification_20261204.md
        var regU0 = SummarizeTradeList("U0_10Y_REGRESSION", u0All10Y, false, 5);
        var regU1 = SummarizeTradeList("U1_10Y_REGRESSION", u1All10Y, false, 5);

        // Build US OOS (2022-2026) trade lists for each strategy
        var usOosTrades = new Dictionary<string, List<TradeRec>>();
        usOosTrades["U0_USV2_DEFAULT"] = u0All10Y.Where(t => t.EntryYear >= 2022).ToList();
        usOosTrades["U1_USV2_PURE_AB"] = u1All10Y.Where(t => t.EntryYear >= 2022).ToList();

        // V5_ORACLE_CHEAT (10Y hindsight best model per symbol, including M0_OFF)
        var oracleList = new List<TradeRec>();
        // V5_WF_5Y_SPLIT (IS ExitYear <= 2021 -> OOS EntryYear >= 2022, including M0_OFF)
        var wf5yList = new List<TradeRec>();
        // V5_WF_5Y_NO_OFF (IS ExitYear <= 2021 -> OOS EntryYear >= 2022, M1..M8 only)
        var wf5yNoOffList = new List<TradeRec>();
        // V5_WF_ROLL_3Y (each year y in 2022..2026, select from ExitYear in [y-3, y-1])
        var wfRoll3yList = new List<TradeRec>();

        var perSymDetail = new List<Dictionary<string, object>>();

        foreach (var pre in usPres)
        {
            var dict = usCache[pre.Symbol];

            // 1. Oracle 10Y
            string bestOr = "M0_OFF"; double bestOrR = 0.0;
            foreach (var mid in usModels)
            {
                double r = dict[mid].Sum(t => t.NetR);
                if (r > bestOrR) { bestOrR = r; bestOr = mid; }
            }
            oracleList.AddRange(dict[bestOr].Where(t => t.EntryYear >= 2022));

            // 2. WF 5Y Split (Strict ExitYear <= 2021)
            int defIsCnt = dict["M1_USV2_DEF"].Count(t => t.ExitYear <= 2021);
            string best5y = "M1_USV2_DEF";
            string best5yNoOff = "M1_USV2_DEF";
            double best5yIsR = 0.0;
            if (defIsCnt >= 5)
            {
                best5y = "M0_OFF"; best5yIsR = 0.0;
                double bestNoOffR = -1e9;
                foreach (var mid in usModels)
                {
                    var isTr = dict[mid].Where(t => t.ExitYear <= 2021).ToList();
                    double r = isTr.Sum(t => t.NetR);
                    if (mid != "M0_OFF" && isTr.Count >= 3 && r > bestNoOffR) { bestNoOffR = r; best5yNoOff = mid; }
                    if (mid != "M0_OFF" && isTr.Count >= 3 && r > best5yIsR) { best5yIsR = r; best5y = mid; }
                }
            }
            else
            {
                best5yIsR = dict["M1_USV2_DEF"].Where(t => t.ExitYear <= 2021).Sum(t => t.NetR);
            }
            var wf5yOos = dict[best5y].Where(t => t.EntryYear >= 2022).ToList();
            wf5yList.AddRange(wf5yOos);
            wf5yNoOffList.AddRange(dict[best5yNoOff].Where(t => t.EntryYear >= 2022));

            double u0OosR = dict["M1_USV2_DEF"].Where(t => t.EntryYear >= 2022).Sum(t => t.NetR);
            double wfOosR = wf5yOos.Sum(t => t.NetR);
            perSymDetail.Add(new Dictionary<string, object>
            {
                { "symbol", pre.Symbol },
                { "cnName", pre.CnName },
                { "cat", pre.Cat },
                { "isModel", best5y },
                { "isTrades", dict[best5y].Count(t => t.ExitYear <= 2021) },
                { "isNetR", Math.Round(best5yIsR, 2) },
                { "wfOosTrades", wf5yOos.Count },
                { "wfOosNetR", Math.Round(wfOosR, 2) },
                { "usv2OosNetR", Math.Round(u0OosR, 2) },
                { "diffR", Math.Round(wfOosR - u0OosR, 2) }
            });

            // 3. WF Rolling 3Y
            for (int yr = 2022; yr <= 2026; yr++)
            {
                int wStart = yr - 3, wEnd = yr - 1;
                int defWinCnt = dict["M1_USV2_DEF"].Count(t => t.ExitYear >= wStart && t.ExitYear <= wEnd);
                string pick = "M1_USV2_DEF";
                if (defWinCnt >= 3)
                {
                    pick = "M0_OFF"; double bestR = 0.0;
                    foreach (var mid in usModels)
                    {
                        if (mid == "M0_OFF") continue;
                        var wTr = dict[mid].Where(t => t.ExitYear >= wStart && t.ExitYear <= wEnd).ToList();
                        if (wTr.Count >= 2)
                        {
                            double r = wTr.Sum(t => t.NetR);
                            if (r > bestR) { bestR = r; pick = mid; }
                        }
                    }
                }
                wfRoll3yList.AddRange(dict[pick].Where(t => t.EntryYear == yr));
            }
        }

        usOosTrades["V5_ORACLE_CHEAT"] = oracleList;
        usOosTrades["V5_WF_5Y_SPLIT"]  = wf5yList;
        usOosTrades["V5_WF_5Y_NO_OFF"] = wf5yNoOffList;
        usOosTrades["V5_WF_ROLL_3Y"]   = wfRoll3yList;

        // Dynamic unified volatility threshold strategies (zero symbol hardcoding!)
        double[] atrThrs = { 0.015, 0.020, 0.025 };
        var dynPlateau = new List<Dictionary<string, object>>();
        List<TradeRec> d1Vol20 = null, d3PureAVol20 = null, d4S8Vol20 = null;
        foreach (double thr in atrThrs)
        {
            var abList = new List<TradeRec>();
            var pureAList = new List<TradeRec>();
            var s8List = new List<TradeRec>();
            foreach (var pre in usPres)
            {
                var trAB = RunUsModel(pre, "U1_PURE_AB", thr).Where(t => t.EntryYear >= 2022).ToList();
                abList.AddRange(trAB);
                if (pre.Cat != "etf_pos") pureAList.AddRange(trAB);
                // S8: independent A (stocks), B (ETFs), C (all)
                s8List.AddRange(trAB);
                s8List.AddRange(RunUsModel(pre, "M8_PURE_C_RSI2", thr).Where(t => t.EntryYear >= 2022));
            }
            string lbl = "ATR>=" + (thr * 100.0).ToString("0.0", CultureInfo.InvariantCulture) + "%";
            var sumAgg = SummarizeTradeList(lbl, abList, false, 5);
            var sumPort = SimPortfolioFromTrades(lbl, abList, false, 6, 4, 2, 0, true, 0.01, 4.92);
            dynPlateau.Add(new Dictionary<string, object> { { "thr", lbl }, { "agg", sumAgg }, { "port", sumPort } });
            if (Math.Abs(thr - 0.020) < 1e-6)
            {
                d1Vol20 = abList;
                d3PureAVol20 = pureAList;
                d4S8Vol20 = s8List;
            }
        }
        usOosTrades["D1_POOL_DYN_VOL20"]    = d1Vol20;
        usOosTrades["D3_PURE_A_VOL20_RS"]   = d3PureAVol20;
        usOosTrades["D4_S8_VOL20_RS"]       = d4S8Vol20;

        // Summarize all US OOS strategies (8% funding + 0% spot + shared-capital portfolio)
        var usSummary = new List<Dictionary<string, object>>();
        string[] usOrder = {
            "U0_USV2_DEFAULT", "U1_USV2_PURE_AB",
            "V5_ORACLE_CHEAT", "V5_WF_5Y_SPLIT", "V5_WF_5Y_NO_OFF", "V5_WF_ROLL_3Y",
            "D1_POOL_DYN_VOL20", "D3_PURE_A_VOL20_RS", "D4_S8_VOL20_RS"
        };
        foreach (var k in usOrder)
        {
            var trs = usOosTrades[k];
            var agg8 = SummarizeTradeList(k, trs, false, 5);
            var agg0 = SummarizeTradeList(k, trs, true, 5);
            int maxS = 6, cA = 0, cB = 0, cC = 0;
            bool sortRs = false;
            if (k == "D1_POOL_DYN_VOL20") { maxS = 6; cA = 4; cB = 2; sortRs = true; }
            else if (k == "D3_PURE_A_VOL20_RS") { maxS = 6; cA = 6; sortRs = true; }
            else if (k == "D4_S8_VOL20_RS") { maxS = 8; cA = 4; cB = 2; cC = 2; sortRs = true; }
            var port8 = SimPortfolioFromTrades(k, trs, false, maxS, cA, cB, cC, sortRs, 0.01, 4.92);
            var port0 = SimPortfolioFromTrades(k, trs, true, maxS, cA, cB, cC, sortRs, 0.01, 4.92);
            usSummary.Add(new Dictionary<string, object>
            {
                { "id", k }, { "agg8", agg8 }, { "agg0", agg0 }, { "port8", port8 }, { "port0", port0 }
            });
        }

        // ==================== TRACK 2: CRYPTO 10 COINS 5.9Y 4H ====================
        var crMeta = jss.Deserialize<Dictionary<string, object>>(File.ReadAllText(crMetaPath));
        var crDir = Path.GetDirectoryName(crMetaPath);
        var crItems = (System.Collections.IEnumerable)crMeta["cryptoItems"];
        string[] crModels = { "C0_OFF", "C1_V6_BASE", "C2_V6_ADX25", "C3_V5_BB42", "C4_V6_2E", "C5_DC40", "C6_V6_NO_E200" };
        var crCache = new Dictionary<string, Dictionary<string, List<TradeRec>>>();
        var crSyms = new List<string>();
        foreach (Dictionary<string, object> it in crItems)
        {
            string sym = (string)it["symbol"];
            string cn = (string)it["cnName"];
            string csv = (string)it["csv4h"];
            var b4 = LoadCsv(Path.Combine(crDir, csv));
            var dict = new Dictionary<string, List<TradeRec>>();
            foreach (var mid in crModels) dict[mid] = RunCryptoModel(sym, cn, b4, mid);
            crCache[sym] = dict;
            crSyms.Add(sym);
        }

        var crOosTrades = new Dictionary<string, List<TradeRec>>();
        var crU0 = new List<TradeRec>();
        var crU1 = new List<TradeRec>();
        var crU2Blend = new List<TradeRec>();
        var crOracle = new List<TradeRec>();
        var crWf3y = new List<TradeRec>();
        var crWfRoll2y = new List<TradeRec>();

        foreach (var sym in crSyms)
        {
            var dict = crCache[sym];
            crU0.AddRange(dict["C1_V6_BASE"].Where(t => t.EntryYear >= 2024));
            crU1.AddRange(dict["C2_V6_ADX25"].Where(t => t.EntryYear >= 2024));
            crU2Blend.AddRange(dict["C2_V6_ADX25"].Where(t => t.EntryYear >= 2024));
            crU2Blend.AddRange(dict["C5_DC40"].Where(t => t.EntryYear >= 2024));

            // Oracle 5.9Y
            string bestOr = "C0_OFF"; double bestOrR = 0.0;
            foreach (var mid in crModels)
            {
                double r = dict[mid].Sum(t => t.NetR);
                if (r > bestOrR) { bestOrR = r; bestOr = mid; }
            }
            crOracle.AddRange(dict[bestOr].Where(t => t.EntryYear >= 2024));

            // WF 3Y Split (IS ExitYear <= 2023 -> OOS EntryYear >= 2024)
            int defIs = dict["C1_V6_BASE"].Count(t => t.ExitYear <= 2023);
            string best3y = "C1_V6_BASE";
            if (defIs >= 5)
            {
                best3y = "C0_OFF"; double bestR = 0.0;
                foreach (var mid in crModels)
                {
                    if (mid == "C0_OFF") continue;
                    var isTr = dict[mid].Where(t => t.ExitYear <= 2023).ToList();
                    if (isTr.Count >= 5)
                    {
                        double r = isTr.Sum(t => t.NetR);
                        if (r > bestR) { bestR = r; best3y = mid; }
                    }
                }
            }
            crWf3y.AddRange(dict[best3y].Where(t => t.EntryYear >= 2024));

            // WF Rolling 2Y
            for (int yr = 2024; yr <= 2026; yr++)
            {
                int wStart = yr - 2, wEnd = yr - 1;
                int defW = dict["C1_V6_BASE"].Count(t => t.ExitYear >= wStart && t.ExitYear <= wEnd);
                string pick = "C1_V6_BASE";
                if (defW >= 5)
                {
                    pick = "C0_OFF"; double bestR = 0.0;
                    foreach (var mid in crModels)
                    {
                        if (mid == "C0_OFF") continue;
                        var wTr = dict[mid].Where(t => t.ExitYear >= wStart && t.ExitYear <= wEnd).ToList();
                        if (wTr.Count >= 4)
                        {
                            double r = wTr.Sum(t => t.NetR);
                            if (r > bestR) { bestR = r; pick = mid; }
                        }
                    }
                }
                crWfRoll2y.AddRange(dict[pick].Where(t => t.EntryYear == yr));
            }
        }

        crOosTrades["CR_U0_V6_BASE"]      = crU0;
        crOosTrades["CR_U1_V7_ADX25"]     = crU1;
        crOosTrades["CR_U2_V7_BLEND"]     = crU2Blend;
        crOosTrades["CR_V5_ORACLE_CHEAT"] = crOracle;
        crOosTrades["CR_V5_WF_3Y_SPLIT"]  = crWf3y;
        crOosTrades["CR_V5_WF_ROLL_2Y"]   = crWfRoll2y;

        var crSummary = new List<Dictionary<string, object>>();
        string[] crOrder = { "CR_U0_V6_BASE", "CR_U1_V7_ADX25", "CR_U2_V7_BLEND", "CR_V5_ORACLE_CHEAT", "CR_V5_WF_3Y_SPLIT", "CR_V5_WF_ROLL_2Y" };
        foreach (var k in crOrder)
        {
            var trs = crOosTrades[k];
            var agg = SummarizeTradeList(k, trs, false, 3);
            var port = SimPortfolioFromTrades(k, trs, false, 3, 0, 0, 0, false, 0.01, 2.92);
            crSummary.Add(new Dictionary<string, object> { { "id", k }, { "agg", agg }, { "port", port } });
        }

        var rootOut = new Dictionary<string, object>
        {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) },
            { "lookaheadViolations", LookaheadViolations },
            { "usRegressionU0", regU0 },
            { "usRegressionU1", regU1 },
            { "usOosSummary", usSummary },
            { "usDynPlateau", dynPlateau },
            { "usPerSymWf5y", perSymDetail },
            { "cryptoOosSummary", crSummary }
        };
        return jss.Serialize(rootOut);
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies "System.Web.Extensions"
$jsonStr = [WfPerSymbolVsUnified]::RunAll($DataRoot, $UsMetaPath, $CrMetaPath)
[System.IO.File]::WriteAllText($OutJson, $jsonStr, (New-Object System.Text.UTF8Encoding($false)))

$obj = $jsonStr | ConvertFrom-Json
Write-Host ("LookaheadViolations: " + $obj.lookaheadViolations)
Write-Host ("Regression U0 (10Y 34-sym): trades=" + $obj.usRegressionU0.trades + " sumR=" + $obj.usRegressionU0.sumR + " pf=" + $obj.usRegressionU0.pf)
Write-Host ("Regression U1 (10Y 34-sym): trades=" + $obj.usRegressionU1.trades + " sumR=" + $obj.usRegressionU1.sumR + " pf=" + $obj.usRegressionU1.pf)
Write-Host "--- US OOS (2022-2026, 8% funding) ---"
foreach ($row in $obj.usOosSummary) {
    Write-Host ($row.id.PadRight(22) + " | Agg: n=" + $row.agg8.trades + " WR=" + $row.agg8.wr + "% PF=" + $row.agg8.pf + " SumR=" + $row.agg8.sumR + " p=" + $row.agg8.pVal + " | Port: Ret=" + $row.port8.retPct + "% DD=" + $row.port8.maxDdPct + "% PF=" + $row.port8.pf + " Calmar=" + $row.port8.calmar)
}
Write-Host "--- Crypto OOS (2024-2026, 10 coins 4H) ---"
foreach ($row in $obj.cryptoOosSummary) {
    Write-Host ($row.id.PadRight(22) + " | Agg: n=" + $row.agg.trades + " WR=" + $row.agg.wr + "% PF=" + $row.agg.pf + " SumR=" + $row.agg.sumR + " p=" + $row.agg.pVal + " | Port3S: Ret=" + $row.port.retPct + "% DD=" + $row.port.maxDdPct + "% PF=" + $row.port.pf)
}
