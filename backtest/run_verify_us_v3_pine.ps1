# SOP_US_v3 美股动态全天候版 — 37 只标的 10 年 1:1 源码独立验算与组合压测引擎
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_verify_us_v3_pine.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataRoot    = Join-Path $BacktestDir "data"
$MetaPath    = Join-Path $DataRoot "us_v2_expand\meta_37.json"
$OutJson     = Join-Path $BacktestDir "results_verify_us_v3_pine.json"

if (-not (Test-Path $MetaPath)) { throw "未找到元数据: $MetaPath" }

$csCode = @'
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;

public class VerifyUsV3
{
    public const double FEE_RT = 0.0010;
    public static int LookaheadViolations = 0;

    public class Bar
    {
        public long OpenTime, CloseTime;
        public string DateStr;
        public int Year;
        public double Open, High, Low, Close, Volume;
    }

    public class TradeRec
    {
        public string Symbol, CnName, Cat, Eng;
        public int SigIdx, EntryIdx, ExitIdx;
        public long EntryMs, ExitMs;
        public string EntryDate, ExitDate;
        public int EntryYear, ExitYear;
        public double EntryPrice, ExitPrice, InitialSl, RiskDist, HoldDays;
        public double GrossR, FeeR, Rs63AtSig, AtrPctAtSig;
        public double NetR(double annualFunding)
        {
            double fundR = (annualFunding * (HoldDays / 365.0) * EntryPrice) / RiskDist;
            return GrossR - FeeR - fundR;
        }
    }

    public class UsPre
    {
        public string Symbol, CnName, Cat;
        public List<Bar> Bars;
        public int N;
        public double[] Close, High, Low, Sma5, Ema20, Ema50, Ema100, Ema200, Atr14, Rsi2, Rsi7, Hh40, MyR63, SpyR63, AtrPct;
        public int[] Regime;
    }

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
                OpenTime = ot, CloseTime = ct,
                DateStr = dt.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture),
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
        int n = src.Length; var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        double s = 0;
        for (int i = 0; i < n; i++) { s += src[i]; if (i >= len) s -= src[i - len]; if (i >= len - 1) res[i] = s / len; }
        return res;
    }

    static double[] CalcEma(double[] src, int len)
    {
        int n = src.Length; var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        if (n < len) return res;
        double s = 0; for (int i = 0; i < len; i++) s += src[i];
        double prev = s / len; res[len - 1] = prev;
        double a = 2.0 / (len + 1.0);
        for (int i = len; i < n; i++) { prev = a * src[i] + (1.0 - a) * prev; res[i] = prev; }
        return res;
    }

    static double[] CalcAtr(List<Bar> bars, int len)
    {
        int n = bars.Count; var tr = new double[n]; var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        if (n == 0) return res;
        tr[0] = bars[0].High - bars[0].Low;
        for (int i = 1; i < n; i++)
            tr[i] = Math.Max(bars[i].High - bars[i].Low, Math.Max(Math.Abs(bars[i].High - bars[i - 1].Close), Math.Abs(bars[i].Low - bars[i - 1].Close)));
        if (n < len) return res;
        double s = 0; for (int i = 0; i < len; i++) s += tr[i];
        double rma = s / len; res[len - 1] = rma;
        for (int i = len; i < n; i++) { rma = (rma * (len - 1) + tr[i]) / len; res[i] = rma; }
        return res;
    }

    static double[] CalcRsi(double[] src, int len)
    {
        int n = src.Length; var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        if (n <= len) return res;
        double ag = 0, al = 0;
        for (int i = 1; i <= len; i++) { double d = src[i] - src[i - 1]; if (d > 0) ag += d; else al += -d; }
        ag /= len; al /= len;
        res[len] = al == 0 ? 100.0 : (ag == 0 ? 0.0 : 100.0 - 100.0 / (1.0 + ag / al));
        for (int i = len + 1; i < n; i++)
        {
            double d = src[i] - src[i - 1];
            ag = (ag * (len - 1) + (d > 0 ? d : 0.0)) / len;
            al = (al * (len - 1) + (d < 0 ? -d : 0.0)) / len;
            res[i] = al == 0 ? 100.0 : (ag == 0 ? 0.0 : 100.0 - 100.0 / (1.0 + ag / al));
        }
        return res;
    }

    static double[] CalcHighestPrev(double[] high, int len)
    {
        int n = high.Length; var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        for (int i = len; i < n; i++) { double mx = double.MinValue; for (int j = i - len; j < i; j++) if (high[j] > mx) mx = high[j]; res[i] = mx; }
        return res;
    }

    static double[] AlignByDate(List<Bar> target, List<Bar> srcBars, double[] srcVals)
    {
        int n = target.Count; var res = new double[n];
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

    // 1:1 Pine State Machine for SOP_US_v2 (splitCSlot=false, minAtrPct=0) and SOP_US_v3 (splitCSlot=true, minAtrPct=0.02/0.025)
    static List<TradeRec> RunPineStateMachine(UsPre pre, bool enableEngA, bool enableEngB, bool enableEngC, bool splitCSlot, double minAtrPct)
    {
        var trades = new List<TradeRec>();
        if (pre.Cat == "etf_inv" || pre.Cat == "gold") return trades;

        bool isEtfPos = (pre.Cat == "etf_pos");
        bool engAOn = enableEngA && (!isEtfPos);
        bool engBOn = enableEngB && isEtfPos;
        bool engCOn = enableEngC;

        // Main slot (A/B, or serial C if !splitCSlot)
        bool hasPos = false; string posEng = ""; int posSigIdx = -1, posEb = -1;
        double posEntry = 0, posSl = 0, posInitSl = 0, posTp = double.NaN, peakFav = 0, posRs = 0, posAtrPct = 0;
        bool pendExit = false, pendEntry = false; string pendEng = ""; int pendSigIdx = -1;
        double pendSl = 0, pendAtr = 0, pendRs = 0, pendAtrPct = 0; int lastSig = -999;

        // Independent C slot (when splitCSlot == true)
        bool hasC = false; int cSigIdx = -1, cEb = -1;
        double cEntry = 0, cSl = 0, cInitSl = 0, cRs = 0, cAtrPct = 0;
        bool cPendExit = false, cPendEntry = false; int cPendSigIdx = -1;
        double cPendSl = 0, cPendAtr = 0, cPendRs = 0, cPendAtrPct = 0; int cLastSig = -999;

        int n = pre.N;
        for (int i = 0; i < n; i++)
        {
            var b = pre.Bars[i];
            double o = b.Open, h = b.High, l = b.Low, c = b.Close;

            // 1. Fill pending main entry
            if (pendEntry)
            {
                double sd = o - pendSl;
                if (sd > 0 && sd <= 5.0 * pendAtr)
                {
                    hasPos = true; posEng = pendEng; posSigIdx = pendSigIdx; posEb = i;
                    posEntry = o; posSl = pendSl; posInitSl = pendSl;
                    posTp = (pendEng == "B") ? (o + 2.5 * sd) : double.NaN;
                    peakFav = o; posRs = pendRs; posAtrPct = pendAtrPct; pendExit = false;
                }
                pendEntry = false;
            }
            // 2. Fill pending independent C entry
            if (cPendEntry)
            {
                double sd = o - cPendSl;
                if (sd > 0 && sd <= 5.0 * cPendAtr)
                {
                    hasC = true; cSigIdx = cPendSigIdx; cEb = i;
                    cEntry = o; cSl = cPendSl; cInitSl = cPendSl;
                    cRs = cPendRs; cAtrPct = cPendAtrPct; cPendExit = false;
                }
                cPendEntry = false;
            }

            // 3. Manage main position
            if (hasPos && i > posEb)
            {
                bool cl = false; double exPx = double.NaN;
                if (pendExit) { cl = true; exPx = o; hasPos = false; pendExit = false; }
                else if (posEng == "A")
                {
                    if (o <= posSl || l <= posSl) { exPx = o <= posSl ? o : posSl; cl = true; hasPos = false; }
                    else if (!double.IsNaN(pre.Atr14[i])) { if (h > peakFav) peakFav = h; double cnd = peakFav - 3.5 * pre.Atr14[i]; if (cnd > posSl) posSl = cnd; }
                }
                else if (posEng == "B")
                {
                    if (o <= posSl || l <= posSl) { exPx = o <= posSl ? o : posSl; cl = true; hasPos = false; }
                    else if (!double.IsNaN(posTp) && (o >= posTp || h >= posTp)) { exPx = o >= posTp ? o : posTp; cl = true; hasPos = false; }
                }
                else if (posEng == "C")
                {
                    if (o <= posSl || l <= posSl) { exPx = o <= posSl ? o : posSl; cl = true; hasPos = false; }
                    else if (c > pre.Sma5[i] || (i - posEb) >= 10) pendExit = true;
                }
                if (cl)
                {
                    if (posEb != posSigIdx + 1 || i <= posEb || Math.Abs(posEntry - pre.Bars[posEb].Open) > 1e-9) LookaheadViolations++;
                    double sd = posEntry - posInitSl;
                    double hd = Math.Max(1.0, (b.OpenTime - pre.Bars[posEb].OpenTime) / 86400000.0);
                    trades.Add(new TradeRec
                    {
                        Symbol = pre.Symbol, CnName = pre.CnName, Cat = pre.Cat, Eng = posEng,
                        SigIdx = posSigIdx, EntryIdx = posEb, ExitIdx = i,
                        EntryMs = pre.Bars[posEb].OpenTime, ExitMs = b.OpenTime,
                        EntryDate = pre.Bars[posEb].DateStr, ExitDate = b.DateStr,
                        EntryYear = pre.Bars[posEb].Year, ExitYear = b.Year,
                        EntryPrice = posEntry, ExitPrice = exPx, InitialSl = posInitSl, RiskDist = sd, HoldDays = hd,
                        GrossR = (exPx - posEntry) / sd, FeeR = (FEE_RT * posEntry) / sd,
                        Rs63AtSig = posRs, AtrPctAtSig = posAtrPct
                    });
                }
            }

            // 4. Manage independent C position
            if (hasC && i > cEb)
            {
                bool cl = false; double exPx = double.NaN;
                if (cPendExit) { cl = true; exPx = o; hasC = false; cPendExit = false; }
                else if (o <= cSl || l <= cSl) { exPx = o <= cSl ? o : cSl; cl = true; hasC = false; }
                else if (c > pre.Sma5[i] || (i - cEb) >= 10) cPendExit = true;
                if (cl)
                {
                    if (cEb != cSigIdx + 1 || i <= cEb || Math.Abs(cEntry - pre.Bars[cEb].Open) > 1e-9) LookaheadViolations++;
                    double sd = cEntry - cInitSl;
                    double hd = Math.Max(1.0, (b.OpenTime - pre.Bars[cEb].OpenTime) / 86400000.0);
                    trades.Add(new TradeRec
                    {
                        Symbol = pre.Symbol, CnName = pre.CnName, Cat = pre.Cat, Eng = "C",
                        SigIdx = cSigIdx, EntryIdx = cEb, ExitIdx = i,
                        EntryMs = pre.Bars[cEb].OpenTime, ExitMs = b.OpenTime,
                        EntryDate = pre.Bars[cEb].DateStr, ExitDate = b.DateStr,
                        EntryYear = pre.Bars[cEb].Year, ExitYear = b.Year,
                        EntryPrice = cEntry, ExitPrice = exPx, InitialSl = cInitSl, RiskDist = sd, HoldDays = hd,
                        GrossR = (exPx - cEntry) / sd, FeeR = (FEE_RT * cEntry) / sd,
                        Rs63AtSig = cRs, AtrPctAtSig = cAtrPct
                    });
                }
            }

            // 5. Evaluate new signals
            bool indOk = !double.IsNaN(pre.Ema200[i]) && !double.IsNaN(pre.Atr14[i]) && pre.Atr14[i] > 0
                         && !double.IsNaN(pre.Hh40[i]) && !double.IsNaN(pre.Rsi2[i]) && !double.IsNaN(pre.Sma5[i]);
            if (indOk && pre.AtrPct[i] >= minAtrPct)
            {
                int reg = pre.Regime[i];
                bool passA = (reg >= 1);
                bool passBC = (reg == 2);
                double myR = pre.MyR63[i], spR = pre.SpyR63[i];
                bool rsOk = double.IsNaN(spR) || (!double.IsNaN(myR) && myR >= spR);
                double rsVal = (!double.IsNaN(myR) && !double.IsNaN(spR)) ? (myR - spR) : 0.0;

                bool rawA = engAOn && passA && rsOk && (c > pre.Hh40[i]) && (c > pre.Ema100[i]) && (c > o);
                bool trdB = (c > pre.Ema200[i]) && (pre.Ema20[i] > pre.Ema50[i]) && (pre.Ema50[i] > pre.Ema200[i]);
                bool tchB = (i >= 1) && ((l <= pre.Ema20[i]) || (pre.Bars[i - 1].Low <= pre.Ema20[i - 1]) ||
                            (!double.IsNaN(pre.Rsi7[i]) && !double.IsNaN(pre.Rsi7[i - 1]) && Math.Min(pre.Rsi7[i], pre.Rsi7[i - 1]) <= 40.0));
                bool rawB = engBOn && passBC && trdB && tchB && (c > pre.Ema20[i]) && (c > o);
                bool rawC = engCOn && passBC && (c > pre.Ema200[i]) && (pre.Rsi2[i] <= 5.0);

                if (!hasPos && (i - lastSig >= 3))
                {
                    if (rawA) { lastSig = i; pendEntry = true; pendEng = "A"; pendSigIdx = i; pendSl = c - 2.0 * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i]; }
                    else if (rawB) { lastSig = i; pendEntry = true; pendEng = "B"; pendSigIdx = i; pendSl = c - 2.0 * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i]; }
                    else if (!splitCSlot && rawC) { lastSig = i; pendEntry = true; pendEng = "C"; pendSigIdx = i; pendSl = c - 3.0 * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i]; }
                }
                if (splitCSlot && !hasC && (i - cLastSig >= 3) && rawC)
                {
                    cLastSig = i; cPendEntry = true; cPendSigIdx = i; cPendSl = c - 3.0 * pre.Atr14[i]; cPendAtr = pre.Atr14[i]; cPendRs = rsVal; cPendAtrPct = pre.AtrPct[i];
                }
            }
        }
        return trades;
    }

    static Dictionary<string, object> SummarizeAgg(string name, List<TradeRec> trades, double funding)
    {
        var m = new Dictionary<string, object>();
        m["name"] = name;
        int n = trades.Count, nA = 0, nB = 0, nC = 0, wins = 0;
        double sumPos = 0, sumNeg = 0, sumR = 0, isPos = 0, isNeg = 0, isR = 0, oosPos = 0, oosNeg = 0, oosR = 0;
        double eq = 10000.0, peak = 10000.0, maxDd = 0.0;
        var clusters = new Dictionary<long, double>();
        var epoch = new DateTime(2016, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        foreach (var t in trades.OrderBy(x => x.ExitMs).ThenBy(x => x.EntryMs))
        {
            double r = t.NetR(funding);
            if (t.Eng == "A") nA++; else if (t.Eng == "B") nB++; else nC++;
            sumR += r;
            if (r > 0) { wins++; sumPos += r; } else sumNeg += -r;
            if (t.EntryYear >= 2022) { oosR += r; if (r > 0) oosPos += r; else oosNeg += -r; }
            else { isR += r; if (r > 0) isPos += r; else isNeg += -r; }
            eq *= (1.0 + 0.01 * r);
            if (eq > peak) peak = eq;
            double dd = (peak - eq) / peak * 100.0;
            if (dd > maxDd) maxDd = dd;
            var dt = DateTime.ParseExact(t.EntryDate, "yyyy-MM-dd", CultureInfo.InvariantCulture);
            long bkt = (long)(dt - epoch).TotalDays / 5;
            if (!clusters.ContainsKey(bkt)) clusters[bkt] = 0.0;
            clusters[bkt] += r;
        }
        int k = clusters.Count;
        double tStat = 0, pVal = 1.0;
        if (k >= 3)
        {
            var vals = clusters.Values.ToList();
            double mean = vals.Average();
            double sd = Math.Sqrt(vals.Sum(v => (v - mean) * (v - mean)) / (k - 1));
            if (sd > 1e-9) { tStat = mean / (sd / Math.Sqrt(k)); pVal = 1.0 - NormCdf(tStat); }
        }
        m["trades"] = n; m["nA"] = nA; m["nB"] = nB; m["nC"] = nC;
        m["wr"] = n > 0 ? Math.Round((double)wins / n * 100.0, 1) : 0.0;
        m["pf"] = Math.Round(sumNeg > 0 ? sumPos / sumNeg : (sumPos > 0 ? 99.99 : 0.0), 2);
        m["sumR"] = Math.Round(sumR, 2);
        m["isPf"] = Math.Round(isNeg > 0 ? isPos / isNeg : (isPos > 0 ? 99.99 : 0.0), 2);
        m["isR"] = Math.Round(isR, 2);
        m["oosPf"] = Math.Round(oosNeg > 0 ? oosPos / oosNeg : (oosPos > 0 ? 99.99 : 0.0), 2);
        m["oosR"] = Math.Round(oosR, 2);
        m["retPct"] = Math.Round((eq / 10000.0 - 1.0) * 100.0, 2);
        m["maxDdPct"] = Math.Round(maxDd, 2);
        m["clusters"] = k; m["tStat"] = Math.Round(tStat, 2); m["pVal"] = Math.Round(pVal, 4);
        return m;
    }

    static Dictionary<string, object> SimPortfolio(
        string name, List<TradeRec> allTrades, double funding,
        int maxTotalSlots, int capA, int capB, int capC, bool sortByRs, bool allowSameSymDiffSlot,
        int minYear, int maxYear
    )
    {
        var trs = allTrades.Where(t => t.EntryYear >= minYear && t.EntryYear <= maxYear).ToList();
        var byEntry = new SortedDictionary<long, List<TradeRec>>();
        var allTimes = new SortedSet<long>();
        foreach (var t in trs)
        {
            if (!byEntry.ContainsKey(t.EntryMs)) byEntry[t.EntryMs] = new List<TradeRec>();
            byEntry[t.EntryMs].Add(t);
            allTimes.Add(t.EntryMs); allTimes.Add(t.ExitMs);
        }

        double eq = 10000.0, peak = 10000.0, maxDd = 0.0, gw = 0.0, gl = 0.0;
        int taken = 0, wins = 0;
        var active = new List<TradeRec>();
        var yrEndEq = new Dictionary<int, double>();
        var yrStartEq = new Dictionary<int, double>();
        var monthlyRet = new Dictionary<string, double>();

        foreach (long ts in allTimes)
        {
            for (int i = active.Count - 1; i >= 0; i--)
            {
                var tr = active[i];
                if (tr.ExitMs <= ts)
                {
                    double r = tr.NetR(funding);
                    double prevEq = eq;
                    double pnl = eq * 0.01 * r;
                    eq += pnl;
                    if (eq > peak) peak = eq;
                    double dd = (peak - eq) / peak * 100.0;
                    if (dd > maxDd) maxDd = dd;
                    if (pnl > 0) { wins++; gw += pnl; } else gl += -pnl;
                    if (!yrStartEq.ContainsKey(tr.ExitYear)) yrStartEq[tr.ExitYear] = prevEq;
                    yrEndEq[tr.ExitYear] = eq;
                    string ym = tr.ExitDate.Substring(0, 7);
                    if (!monthlyRet.ContainsKey(ym)) monthlyRet[ym] = 0.0;
                    monthlyRet[ym] += (pnl / prevEq);
                    active.RemoveAt(i);
                }
            }
            List<TradeRec> cands;
            if (byEntry.TryGetValue(ts, out cands))
            {
                if (sortByRs) cands.Sort((a, b) => b.Rs63AtSig.CompareTo(a.Rs63AtSig));
                else cands.Sort((a, b) => string.CompareOrdinal(a.Symbol, b.Symbol));
                foreach (var tr in cands)
                {
                    bool busy = false; int cA = 0, cB = 0, cC = 0;
                    foreach (var a in active)
                    {
                        if (a.Symbol == tr.Symbol)
                        {
                            if (!allowSameSymDiffSlot || (a.Eng == tr.Eng) || (a.Eng != "C" && tr.Eng != "C")) busy = true;
                        }
                        if (a.Eng == "A") cA++; else if (a.Eng == "B") cB++; else cC++;
                    }
                    if (busy || active.Count >= maxTotalSlots) continue;
                    if (capA > 0 && tr.Eng == "A" && cA >= capA) continue;
                    if (capB > 0 && tr.Eng == "B" && cB >= capB) continue;
                    if (capC > 0 && tr.Eng == "C" && cC >= capC) continue;
                    active.Add(tr); taken++;
                }
            }
        }

        double years = Math.Max(1.0, (maxYear - minYear + 1) - (maxYear == 2026 ? 0.08 : 0.0));
        double retPct = (eq / 10000.0 - 1.0) * 100.0;
        double cagr = eq > 0 ? (Math.Pow(eq / 10000.0, 1.0 / years) - 1.0) * 100.0 : 0.0;
        double calmar = maxDd > 0.01 ? cagr / maxDd : 0.0;
        double sharpe = 0.0;
        if (monthlyRet.Count >= 6)
        {
            var mv = monthlyRet.Values.ToList();
            double mean = mv.Average();
            double sd = Math.Sqrt(mv.Sum(v => (v - mean) * (v - mean)) / (mv.Count - 1));
            if (sd > 1e-9) sharpe = (mean / sd) * Math.Sqrt(12.0);
        }
        var yrRet = new Dictionary<string, double>();
        double prevY = 10000.0;
        for (int y = minYear; y <= maxYear; y++)
        {
            double endY = yrEndEq.ContainsKey(y) ? yrEndEq[y] : prevY;
            yrRet[y.ToString(CultureInfo.InvariantCulture)] = Math.Round((endY / prevY - 1.0) * 100.0, 1);
            prevY = endY;
        }
        var m = new Dictionary<string, object>();
        m["name"] = name; m["trades"] = taken;
        m["wr"] = taken > 0 ? Math.Round((double)wins / taken * 100.0, 1) : 0.0;
        m["pf"] = Math.Round(gl > 0 ? gw / gl : (gw > 0 ? 99.99 : 0.0), 2);
        m["retPct"] = Math.Round(retPct, 2);
        m["cagrPct"] = Math.Round(cagr, 1);
        m["maxDdPct"] = Math.Round(maxDd, 2);
        m["calmar"] = Math.Round(calmar, 2);
        m["sharpe"] = Math.Round(sharpe, 2);
        m["yearlyRet"] = yrRet;
        return m;
    }

    public static string RunAll(string dataRoot, string metaPath)
    {
        var jss = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        var meta = jss.Deserialize<Dictionary<string, object>>(File.ReadAllText(metaPath));
        var items = (IEnumerable)meta["items"];
        var vixObj = (Dictionary<string, object>)meta["vix"];
        var vixBars = LoadCsv(Path.Combine(dataRoot, Path.Combine((string)vixObj["dir"], (string)vixObj["csv"])));

        List<Bar> qqqBars = null, spyBars = null;
        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"];
            string p = Path.Combine(dataRoot, Path.Combine((string)it["dir"], (string)it["csv"]));
            if (sym == "QQQUSDT") qqqBars = LoadCsv(p);
            if (sym == "SPYUSDT") spyBars = LoadCsv(p);
        }

        var qClose = qqqBars.Select(b => b.Close).ToArray();
        var qE50 = CalcEma(qClose, 50); var qE200 = CalcEma(qClose, 200);
        var vAligned = AlignByDate(qqqBars, vixBars, vixBars.Select(b => b.Close).ToArray());
        var qReg = new double[qqqBars.Count];
        for (int i = 0; i < qqqBars.Count; i++)
        {
            if (double.IsNaN(qE50[i]) || double.IsNaN(qE200[i])) { qReg[i] = 2; continue; }
            bool vHigh = !double.IsNaN(vAligned[i]) && vAligned[i] >= 28.0;
            bool bear = (qClose[i] < qE200[i] && qE50[i] < qE200[i]);
            bool sbull = (qClose[i] > qE50[i] && qE50[i] > qE200[i] && !vHigh);
            qReg[i] = bear ? -1 : (sbull ? 2 : 1);
        }
        var sClose = spyBars.Select(b => b.Close).ToArray();
        var sR63 = new double[spyBars.Count];
        for (int i = 0; i < spyBars.Count; i++) sR63[i] = (i >= 63 && sClose[i - 63] > 0) ? (sClose[i] / sClose[i - 63] - 1.0) : double.NaN;

        var pres = new List<UsPre>();
        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"], cn = (string)it["cnName"], cat = (string)it["cat"];
            string p = Path.Combine(dataRoot, Path.Combine((string)it["dir"], (string)it["csv"]));
            var bars = LoadCsv(p); int n = bars.Count;
            var cl = bars.Select(b => b.Close).ToArray();
            var hi = bars.Select(b => b.High).ToArray();
            var lo = bars.Select(b => b.Low).ToArray();
            var atr = CalcAtr(bars, 14);
            var atrPct = new double[n]; var myR63 = new double[n];
            for (int i = 0; i < n; i++)
            {
                atrPct[i] = (!double.IsNaN(atr[i]) && cl[i] > 0) ? (atr[i] / cl[i]) : 0.0;
                myR63[i] = (i >= 63 && cl[i - 63] > 0) ? (cl[i] / cl[i - 63] - 1.0) : double.NaN;
            }
            var regD = AlignByDate(bars, qqqBars, qReg);
            var regI = new int[n];
            for (int i = 0; i < n; i++) regI[i] = double.IsNaN(regD[i]) ? 2 : (int)Math.Round(regD[i]);
            pres.Add(new UsPre
            {
                Symbol = sym, CnName = cn, Cat = cat, Bars = bars, N = n,
                Close = cl, High = hi, Low = lo,
                Sma5 = CalcSma(cl, 5), Ema20 = CalcEma(cl, 20), Ema50 = CalcEma(cl, 50),
                Ema100 = CalcEma(cl, 100), Ema200 = CalcEma(cl, 200),
                Atr14 = atr, Rsi2 = CalcRsi(cl, 2), Rsi7 = CalcRsi(cl, 7),
                Hh40 = CalcHighestPrev(hi, 40), MyR63 = myR63, SpyR63 = AlignByDate(bars, spyBars, sR63),
                AtrPct = atrPct, Regime = regI
            });
        }

        // Generate trades for V2 & V3 variants
        var v2Def = new List<TradeRec>();
        var v2PureAB = new List<TradeRec>();
        var v3Vol20All = new List<TradeRec>();
        var v3Vol25All = new List<TradeRec>();
        var v3Vol20PureA = new List<TradeRec>();
        var v3Vol25PureA = new List<TradeRec>();
        var v3Vol20AB = new List<TradeRec>();
        var perSym = new List<Dictionary<string, object>>();

        foreach (var pre in pres)
        {
            var tV2 = RunPineStateMachine(pre, true, true, true, false, 0.0);
            var tV2AB = RunPineStateMachine(pre, true, true, false, false, 0.0);
            var tV3_20 = RunPineStateMachine(pre, true, true, true, true, 0.020);
            var tV3_25 = RunPineStateMachine(pre, true, true, true, true, 0.025);
            var tV3_20AB = RunPineStateMachine(pre, true, true, false, true, 0.020);
            var tV3_20A = RunPineStateMachine(pre, true, false, false, true, 0.020);
            var tV3_25A = RunPineStateMachine(pre, true, false, false, true, 0.025);

            v2Def.AddRange(tV2); v2PureAB.AddRange(tV2AB);
            v3Vol20All.AddRange(tV3_20); v3Vol25All.AddRange(tV3_25);
            v3Vol20AB.AddRange(tV3_20AB); v3Vol20PureA.AddRange(tV3_20A); v3Vol25PureA.AddRange(tV3_25A);

            var sV2 = SummarizeAgg("v2", tV2, 0.08);
            var sV3 = SummarizeAgg("v3", tV3_20, 0.08);
            var sV3Spot = SummarizeAgg("v3spot", tV3_20, 0.0);
            perSym.Add(new Dictionary<string, object>
            {
                { "symbol", pre.Symbol }, { "cnName", pre.CnName }, { "cat", pre.Cat },
                { "v2", sV2 }, { "v3", sV3 }, { "v3Spot", sV3Spot }
            });
        }

        // Sector summaries for V3 default (ATR% >= 2.0%, independent C slot)
        var sectors = new List<Dictionary<string, object>>
        {
            SummarizeAgg("科技正股(20只)-V3默认-8%费率", v3Vol20All.Where(t => t.Cat == "tech_us").ToList(), 0.08),
            SummarizeAgg("非科技龙头(8只)-V3默认-8%费率", v3Vol20All.Where(t => t.Cat == "nontech_us").ToList(), 0.08),
            SummarizeAgg("全部美股正股(28只)-V3默认-8%费率", v3Vol20All.Where(t => t.Cat == "tech_us" || t.Cat == "nontech_us").ToList(), 0.08),
            SummarizeAgg("正向美股基金(6只)-V3默认-8%费率", v3Vol20All.Where(t => t.Cat == "etf_pos").ToList(), 0.08),
            SummarizeAgg("全池有效标的(34只)-V3默认-8%费率", v3Vol20All, 0.08),
            SummarizeAgg("全池有效标的(34只)-V3默认-0%现货", v3Vol20All, 0.0),
            SummarizeAgg("全池有效标的(34只)-V2默认-8%费率", v2Def, 0.08)
        };

        // Portfolio head-to-head across Full 10Y (2017-2026), IS (2017-2021), OOS (2022-2026) and 0%/8%/15% funding
        var portSpecs = new List<object[]>
        {
            new object[] { "V2_DEF_6S",         v2Def,        6, 0, 0, 0, false, false },
            new object[] { "V2_PURE_AB_6S",     v2PureAB,     6, 0, 0, 0, false, false },
            new object[] { "V3_D1_AB_VOL20",    v3Vol20AB,    6, 4, 2, 0, true,  false },
            new object[] { "V3_D4_S8_VOL20",    v3Vol20All,   8, 4, 2, 2, true,  true  },
            new object[] { "V3_D4_S8_VOL25",    v3Vol25All,   8, 4, 2, 2, true,  true  },
            new object[] { "V3_D3_PUREA_VOL20", v3Vol20PureA, 6, 6, 0, 0, true,  false },
            new object[] { "V3_D3_PUREA_VOL25", v3Vol25PureA, 6, 6, 0, 0, true,  false }
        };

        var portResults = new List<Dictionary<string, object>>();
        foreach (var sp in portSpecs)
        {
            string id = (string)sp[0];
            var trs = (List<TradeRec>)sp[1];
            int maxS = (int)sp[2], cA = (int)sp[3], cB = (int)sp[4], cC = (int)sp[5];
            bool sortRs = (bool)sp[6], allowDiff = (bool)sp[7];
            portResults.Add(new Dictionary<string, object>
            {
                { "id", id },
                { "full8",  SimPortfolio(id, trs, 0.08, maxS, cA, cB, cC, sortRs, allowDiff, 2017, 2026) },
                { "is8",    SimPortfolio(id, trs, 0.08, maxS, cA, cB, cC, sortRs, allowDiff, 2017, 2021) },
                { "oos8",   SimPortfolio(id, trs, 0.08, maxS, cA, cB, cC, sortRs, allowDiff, 2022, 2026) },
                { "full0",  SimPortfolio(id, trs, 0.00, maxS, cA, cB, cC, sortRs, allowDiff, 2017, 2026) },
                { "full15", SimPortfolio(id, trs, 0.15, maxS, cA, cB, cC, sortRs, allowDiff, 2017, 2026) }
            });
        }

        var rootOut = new Dictionary<string, object>
        {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) },
            { "lookaheadViolations", LookaheadViolations },
            { "v2Regression", SummarizeAgg("V2_REG", v2Def, 0.08) },
            { "sectors", sectors },
            { "portfolios", portResults },
            { "perSymbol", perSym }
        };
        return jss.Serialize(rootOut);
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies "System.Web.Extensions"
$jsonStr = [VerifyUsV3]::RunAll($DataRoot, $MetaPath)
[System.IO.File]::WriteAllText($OutJson, $jsonStr, (New-Object System.Text.UTF8Encoding($false)))

$obj = $jsonStr | ConvertFrom-Json
Write-Host ("LookaheadViolations: " + $obj.lookaheadViolations)
Write-Host ("V2 Regression: trades=" + $obj.v2Regression.trades + " sumR=" + $obj.v2Regression.sumR + " pf=" + $obj.v2Regression.pf)
Write-Host "=== 10Y Full (2017-2026, 8% funding) ==="
foreach ($p in $obj.portfolios) {
    $f = $p.full8; $is = $p.is8; $oo = $p.oos8
    Write-Host ($p.id.PadRight(20) + " | 10Y: Ret=" + $f.retPct + "% CAGR=" + $f.cagrPct + "% DD=" + $f.maxDdPct + "% PF=" + $f.pf + " Cal=" + $f.calmar + " Shp=" + $f.sharpe + " | IS=" + $is.retPct + "% | OOS=" + $oo.retPct + "%(DD " + $oo.maxDdPct + "%)")
}
Write-Host "=== Sectors (10Y) ==="
foreach ($s in $obj.sectors) {
    Write-Host ($s.name.PadRight(32) + " | n=" + $s.trades + " WR=" + $s.wr + "% PF=" + $s.pf + " SumR=" + $s.sumR + " IS_PF=" + $s.isPf + " OOS_PF=" + $s.oosPf + " p=" + $s.pVal)
}
