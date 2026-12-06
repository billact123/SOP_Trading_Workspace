# SOP_US_v4 风险档位放大（1.0%~2.0%）与美股现货（0%费率·1.0x硬顶）10 年零未来函数精确回测
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_v4_risk_scaling.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataRoot    = Join-Path $BacktestDir "data"
$MetaPath    = Join-Path $DataRoot "us_v2_expand\meta_37.json"
$OutJson     = Join-Path $BacktestDir "results_v4_risk_scaling.json"

if (-not (Test-Path $MetaPath)) { throw "未找到元数据: $MetaPath" }

$csCode = @'
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;

public class V4RiskScalingCert
{
    public const double FEE_RT_BASE = 0.0010;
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
        public string Symbol, CnName, Cat, Eng, EntryDate, ExitDate;
        public int SigIdx, EntryIdx, ExitIdx, EntryYear, ExitYear;
        public long EntryMs, ExitMs;
        public double EntryPrice, ExitPrice, InitialSl, RiskDist, HoldDays;
        public double GrossR, Rs63AtSig, AtrPctAtSig;

        public double NetR(double annualFunding, double feeRt)
        {
            double feeR = (feeRt * EntryPrice) / RiskDist;
            double fundR = (annualFunding * (HoldDays / 365.0) * EntryPrice) / RiskDist;
            return GrossR - feeR - fundR;
        }
    }

    public class ActivePos
    {
        public TradeRec Tr;
        public double EntryEq;
        public double EffRiskFrac;
        public double NotionalUsd;
    }

    public class UsPre
    {
        public string Symbol, CnName, Cat;
        public List<Bar> Bars;
        public int N;
        public double[] Close, High, Low, Volume, Sma5, Ema20, Ema50, Ema100, Ema200, Atr14, Rsi2, Rsi7, Hh40, VolSma20, MyR63, SpyR63, AtrPct;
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
            double vol = 0.0;
            double.TryParse(p[6], NumberStyles.Any, CultureInfo.InvariantCulture, out vol);
            list.Add(new Bar
            {
                OpenTime = ot, CloseTime = ct,
                DateStr = dt.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture),
                Year = dt.Year,
                Open = double.Parse(p[2], CultureInfo.InvariantCulture),
                High = double.Parse(p[3], CultureInfo.InvariantCulture),
                Low = double.Parse(p[4], CultureInfo.InvariantCulture),
                Close = double.Parse(p[5], CultureInfo.InvariantCulture),
                Volume = vol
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

    static List<TradeRec> RunV4Core(UsPre pre, double gapSlipFrac)
    {
        var trades = new List<TradeRec>();
        if (pre.Cat == "etf_inv" || pre.Cat == "gold") return trades;

        bool isEtfPos = (pre.Cat == "etf_pos");
        bool engAOn = (!isEtfPos), engBOn = isEtfPos, engCOn = true;

        bool hasPos = false; string posEng = ""; int posSigIdx = -1, posEb = -1;
        double posEntry = 0, posSl = 0, posInitSl = 0, posTp = double.NaN, peakFav = 0, posRs = 0, posAtrPct = 0;
        bool pendExit = false, pendEntry = false; string pendEng = ""; int pendSigIdx = -1;
        double pendSl = 0, pendAtr = 0, pendRs = 0, pendAtrPct = 0; int lastSig = -999;

        int n = pre.N;
        for (int i = 0; i < n; i++)
        {
            var b = pre.Bars[i];
            double o = b.Open, h = b.High, l = b.Low, c = b.Close;

            if (pendEntry)
            {
                double sd = o - pendSl;
                if (sd > 0 && sd >= 0.5 * pendAtr && sd <= 5.0 * pendAtr)
                {
                    hasPos = true; posEng = pendEng; posSigIdx = pendSigIdx; posEb = i;
                    posEntry = o; posSl = pendSl; posInitSl = pendSl;
                    posTp = (pendEng == "B") ? (o + 2.5 * sd) : double.NaN;
                    peakFav = o; posRs = pendRs; posAtrPct = pendAtrPct; pendExit = false;
                }
                pendEntry = false;
            }

            if (hasPos && i > posEb)
            {
                bool cl = false; double exPx = double.NaN;
                if (pendExit) { cl = true; exPx = o; hasPos = false; pendExit = false; }
                else if (posEng == "A")
                {
                    if (o <= posSl || l <= posSl) { exPx = (o <= posSl) ? (posSl - gapSlipFrac * (posSl - o)) : posSl; cl = true; hasPos = false; }
                    else if (!double.IsNaN(pre.Atr14[i])) { if (h > peakFav) peakFav = h; double cnd = peakFav - 3.5 * pre.Atr14[i]; if (cnd > posSl) posSl = cnd; }
                }
                else if (posEng == "B")
                {
                    if (o <= posSl || l <= posSl) { exPx = (o <= posSl) ? (posSl - gapSlipFrac * (posSl - o)) : posSl; cl = true; hasPos = false; }
                    else if (!double.IsNaN(posTp) && (o >= posTp || h >= posTp)) { exPx = (o >= posTp) ? ((gapSlipFrac >= 0.999) ? o : posTp) : posTp; cl = true; hasPos = false; }
                }
                else if (posEng == "C")
                {
                    if (o <= posSl || l <= posSl) { exPx = (o <= posSl) ? (posSl - gapSlipFrac * (posSl - o)) : posSl; cl = true; hasPos = false; }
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
                        GrossR = (exPx - posEntry) / sd,
                        Rs63AtSig = posRs, AtrPctAtSig = posAtrPct
                    });
                }
            }

            bool indOk = !double.IsNaN(pre.Ema200[i]) && !double.IsNaN(pre.Atr14[i]) && pre.Atr14[i] > 0
                         && !double.IsNaN(pre.Hh40[i]) && !double.IsNaN(pre.Rsi2[i]) && !double.IsNaN(pre.Sma5[i]);
            if (indOk && pre.AtrPct[i] >= 0.025)
            {
                int reg = pre.Regime[i];
                bool passA = (reg >= 1), passBC = (reg == 2);
                double myR = pre.MyR63[i], spR = pre.SpyR63[i];
                bool rsOk = double.IsNaN(spR) || (!double.IsNaN(myR) && myR >= spR);
                double rsVal = (!double.IsNaN(myR) && !double.IsNaN(spR)) ? (myR - spR) : 0.0;
                bool volOk = !double.IsNaN(pre.VolSma20[i]) && pre.VolSma20[i] > 0 && b.Volume >= 1.2 * pre.VolSma20[i];
                bool reg1Ok = (reg != 1) || (rsVal >= 0.15);

                bool rawA = engAOn && passA && rsOk && reg1Ok && volOk && (c > pre.Hh40[i]) && (c > pre.Ema100[i]) && (c > o);
                bool trdB = (c > pre.Ema200[i]) && (pre.Ema20[i] > pre.Ema50[i]) && (pre.Ema50[i] > pre.Ema200[i]);
                bool tchB = (i >= 1) && ((l <= pre.Ema20[i]) || (pre.Bars[i - 1].Low <= pre.Ema20[i - 1]) ||
                            (!double.IsNaN(pre.Rsi7[i]) && !double.IsNaN(pre.Rsi7[i - 1]) && Math.Min(pre.Rsi7[i], pre.Rsi7[i - 1]) <= 40.0));
                bool rawB = engBOn && passBC && trdB && tchB && (c > pre.Ema20[i]) && (c > o);
                bool rawC = engCOn && passBC && (c > pre.Ema200[i]) && (pre.Rsi2[i] <= 3.0);

                if (!hasPos && (i - lastSig >= 3))
                {
                    if (rawA) { lastSig = i; pendEntry = true; pendEng = "A"; pendSigIdx = i; pendSl = c - 2.0 * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i]; }
                    else if (rawB) { lastSig = i; pendEntry = true; pendEng = "B"; pendSigIdx = i; pendSl = c - 2.0 * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i]; }
                    else if (rawC) { lastSig = i; pendEntry = true; pendEng = "C"; pendSigIdx = i; pendSl = c - 3.0 * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i]; }
                }
            }
        }
        return trades;
    }

    // 原版无上限基线回归校验（必须严格等于 392 / +648.70% / 12.49%）
    static void VerifyBaselineParity(List<TradeRec> allTrades)
    {
        var trs = allTrades.Where(t => t.EntryYear >= 2017 && t.EntryYear <= 2026).ToList();
        var byEntry = new SortedDictionary<long, List<TradeRec>>();
        var allTimes = new SortedSet<long>();
        foreach (var t in trs)
        {
            if (!byEntry.ContainsKey(t.EntryMs)) byEntry[t.EntryMs] = new List<TradeRec>();
            byEntry[t.EntryMs].Add(t);
            allTimes.Add(t.EntryMs); allTimes.Add(t.ExitMs);
        }
        double eq = 10000.0, peak = 10000.0, maxDd = 0.0;
        int taken = 0;
        var active = new List<TradeRec>();
        foreach (long ts in allTimes)
        {
            for (int i = active.Count - 1; i >= 0; i--)
            {
                var tr = active[i];
                if (tr.ExitMs <= ts)
                {
                    eq += eq * 0.01 * tr.NetR(0.08, FEE_RT_BASE);
                    if (eq > peak) peak = eq;
                    double dd = (peak - eq) / peak * 100.0;
                    if (dd > maxDd) maxDd = dd;
                    active.RemoveAt(i);
                }
            }
            List<TradeRec> cands;
            if (byEntry.TryGetValue(ts, out cands))
            {
                cands.Sort((a, b) => b.Rs63AtSig.CompareTo(a.Rs63AtSig));
                foreach (var tr in cands)
                {
                    bool busy = false; int cA = 0, cB = 0, cC = 0;
                    foreach (var a in active)
                    {
                        if (a.Symbol == tr.Symbol) busy = true;
                        if (a.Eng == "A") cA++; else if (a.Eng == "B") cB++; else cC++;
                    }
                    if (busy || active.Count >= 8) continue;
                    if (tr.Eng == "A" && cA >= 4) continue;
                    if (tr.Eng == "B" && cB >= 2) continue;
                    if (tr.Eng == "C" && cC >= 2) continue;
                    active.Add(tr); taken++;
                }
            }
        }
        double retPct = Math.Round((eq / 10000.0 - 1.0) * 100.0, 2);
        double ddPct = Math.Round(maxDd, 2);
        if (taken != 392 || Math.Abs(retPct - 648.70) > 0.05 || Math.Abs(ddPct - 12.49) > 0.05)
            throw new Exception(string.Format("V4 BASE parity mismatch! trades={0}, ret={1}%, dd={2}%", taken, retPct, ddPct));
    }

    // 带真实单仓上限、组合总杠杆上限、入场净值锁仓与动态杠杆跟踪的实盘级组合模拟器
    static Dictionary<string, object> SimPortfolioRealistic(
        List<TradeRec> allTrades, double riskFrac, double maxSingleFrac, double maxTotalLev,
        double annualFunding, double feeRt, int minYear, int maxYear)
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

        double eq = 10000.0, peak = 10000.0, maxDd = 0.0, gw = 0.0, gl = 0.0, worstTradeEqPct = 0.0;
        int taken = 0, wins = 0, cappedTrades = 0, skippedCap = 0;
        var active = new List<ActivePos>();
        var yrEndEq = new Dictionary<int, double>();
        var monthlyRet = new Dictionary<string, double>();
        var levSamples = new List<double>();

        foreach (long ts in allTimes)
        {
            for (int i = active.Count - 1; i >= 0; i--)
            {
                var ap = active[i];
                if (ap.Tr.ExitMs <= ts)
                {
                    double r = ap.Tr.NetR(annualFunding, feeRt);
                    double prevEq = eq;
                    double pnl = ap.EntryEq * ap.EffRiskFrac * r;
                    eq += pnl;
                    if (eq < 1.0) eq = 1.0;
                    if (eq > peak) peak = eq;
                    double dd = (peak - eq) / peak * 100.0;
                    if (dd > maxDd) maxDd = dd;
                    double trPct = (prevEq > 0) ? (pnl / prevEq * 100.0) : 0.0;
                    if (trPct < worstTradeEqPct) worstTradeEqPct = trPct;
                    if (pnl > 0) { wins++; gw += pnl; } else gl += -pnl;
                    yrEndEq[ap.Tr.ExitYear] = eq;
                    string ym = ap.Tr.ExitDate.Substring(0, 7);
                    if (!monthlyRet.ContainsKey(ym)) monthlyRet[ym] = 0.0;
                    monthlyRet[ym] += (prevEq > 0 ? pnl / prevEq : 0.0);
                    active.RemoveAt(i);
                }
            }

            List<TradeRec> cands;
            if (byEntry.TryGetValue(ts, out cands))
            {
                cands.Sort((a, b) => b.Rs63AtSig.CompareTo(a.Rs63AtSig));
                foreach (var tr in cands)
                {
                    bool busy = false; int cA = 0, cB = 0, cC = 0;
                    double curNotionalUsd = 0.0;
                    foreach (var a in active)
                    {
                        if (a.Tr.Symbol == tr.Symbol) busy = true;
                        if (a.Tr.Eng == "A") cA++; else if (a.Tr.Eng == "B") cB++; else cC++;
                        curNotionalUsd += a.NotionalUsd;
                    }
                    if (busy || active.Count >= 8) continue;
                    if (tr.Eng == "A" && cA >= 4) continue;
                    if (tr.Eng == "B" && cB >= 2) continue;
                    if (tr.Eng == "C" && cC >= 2) continue;

                    double curLev = curNotionalUsd / eq;
                    double availFrac = Math.Max(0.0, maxTotalLev - curLev);
                    if (availFrac < 0.02) { skippedCap++; continue; }

                    double rawNotionalFrac = riskFrac * (tr.EntryPrice / tr.RiskDist);
                    double actualNotionalFrac = Math.Min(rawNotionalFrac, Math.Min(maxSingleFrac, availFrac));
                    if (actualNotionalFrac < rawNotionalFrac - 1e-9) cappedTrades++;

                    double effRiskFrac = actualNotionalFrac * (tr.RiskDist / tr.EntryPrice);
                    double notionalUsd = eq * actualNotionalFrac;

                    active.Add(new ActivePos { Tr = tr, EntryEq = eq, EffRiskFrac = effRiskFrac, NotionalUsd = notionalUsd });
                    taken++;
                }
                double totLev = 0.0;
                foreach (var a in active) totLev += a.NotionalUsd / eq;
                levSamples.Add(totLev);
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
        double prevY = 10000.0; int posY = 0;
        for (int y = minYear; y <= maxYear; y++)
        {
            double endY = yrEndEq.ContainsKey(y) ? yrEndEq[y] : prevY;
            double rY = Math.Round((endY / prevY - 1.0) * 100.0, 1);
            yrRet[y.ToString(CultureInfo.InvariantCulture)] = rY;
            if (rY > 0) posY++;
            prevY = endY;
        }
        double avgLev = 0.0, p95Lev = 0.0, maxLev = 0.0;
        if (levSamples.Count > 0)
        {
            avgLev = Math.Round(levSamples.Average(), 2);
            levSamples.Sort();
            p95Lev = Math.Round(levSamples[(int)(levSamples.Count * 0.95)], 2);
            maxLev = Math.Round(levSamples[levSamples.Count - 1], 2);
        }

        return new Dictionary<string, object>
        {
            { "trades", taken }, { "cappedTrades", cappedTrades }, { "skippedCap", skippedCap },
            { "wr", taken > 0 ? Math.Round((double)wins / taken * 100.0, 1) : 0.0 },
            { "pf", Math.Round(gl > 0 ? gw / gl : 99.9, 2) },
            { "retPct", Math.Round(retPct, 1) }, { "cagrPct", Math.Round(cagr, 1) },
            { "maxDdPct", Math.Round(maxDd, 2) }, { "calmar", Math.Round(calmar, 2) },
            { "sharpe", Math.Round(sharpe, 2) }, { "posYears", posY },
            { "ret2022", yrRet.ContainsKey("2022") ? yrRet["2022"] : 0.0 },
            { "worstTradeEqPct", Math.Round(worstTradeEqPct, 2) },
            { "avgLev", avgLev }, { "p95Lev", p95Lev }, { "maxLev", maxLev },
            { "yearlyRet", yrRet }
        };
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
            var vl = bars.Select(b => b.Volume).ToArray();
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
                Close = cl, High = hi, Low = lo, Volume = vl,
                Sma5 = CalcSma(cl, 5), Ema20 = CalcEma(cl, 20), Ema50 = CalcEma(cl, 50),
                Ema100 = CalcEma(cl, 100), Ema200 = CalcEma(cl, 200),
                Atr14 = atr, Rsi2 = CalcRsi(cl, 2), Rsi7 = CalcRsi(cl, 7),
                Hh40 = CalcHighestPrev(hi, 40), VolSma20 = CalcSma(vl, 20),
                MyR63 = myR63, SpyR63 = AlignByDate(bars, spyBars, sR63), AtrPct = atrPct, Regime = regI
            });
        }

        var core30 = new List<TradeRec>();
        var core100 = new List<TradeRec>();
        foreach (var pre in pres)
        {
            core30.AddRange(RunV4Core(pre, 0.30));
            core100.AddRange(RunV4Core(pre, 1.00));
        }

        VerifyBaselineParity(core30);

        var specs = new object[][]
        {
            new object[] { "FUT_100_BASE",    "永续合约 1.0%风险 (单仓35%·总2.5x·8%费)",       core30,  0.0100, 0.35, 2.50, 0.08, 0.0010 },
            new object[] { "FUT_125",         "永续合约 1.25%风险 (单仓45%·总2.5x·8%费)",      core30,  0.0125, 0.45, 2.50, 0.08, 0.0010 },
            new object[] { "FUT_150",         "永续合约 1.5%风险 (单仓55%·总2.5x·8%费)",       core30,  0.0150, 0.55, 2.50, 0.08, 0.0010 },
            new object[] { "FUT_175",         "永续合约 1.75%风险 (单仓65%·总2.5x·8%费)",      core30,  0.0175, 0.65, 2.50, 0.08, 0.0010 },
            new object[] { "FUT_200",         "永续合约 2.0%风险 (单仓75%·总2.5x·8%费)",       core30,  0.0200, 0.75, 2.50, 0.08, 0.0010 },
            new object[] { "FUT_200_CAP35",   "永续合约 2.0%风险但保留单仓35%上限 (8%费)",     core30,  0.0200, 0.35, 2.50, 0.08, 0.0010 },
            new object[] { "FUT_150_F15",     "永续合约 1.5%风险 · 15%极端高费率压测",         core30,  0.0150, 0.55, 2.50, 0.15, 0.0010 },
            new object[] { "FUT_200_F15",     "永续合约 2.0%风险 · 15%极端高费率压测",         core30,  0.0200, 0.75, 2.50, 0.15, 0.0010 },
            new object[] { "SPOT_100_G100",   "美股现货 1.0%风险 (1.0x硬顶·0%费·100%跳空)",    core100, 0.0100, 0.35, 1.00, 0.00, 0.0010 },
            new object[] { "SPOT_100_G100_SM","美股现货 1.0%风险 · 1000U碎股固定费(0.35%)",    core100, 0.0100, 0.35, 1.00, 0.00, 0.0035 },
            new object[] { "SPOT_150_G100",   "美股现货 1.5%风险 (1.0x硬顶·0%费·100%跳空)",    core100, 0.0150, 0.50, 1.00, 0.00, 0.0010 },
            new object[] { "SPOT_200_G100",   "美股现货 2.0%风险 (1.0x硬顶·0%费·100%跳空)",    core100, 0.0200, 0.50, 1.00, 0.00, 0.0010 }
        };

        var outList = new List<Dictionary<string, object>>();
        foreach (var sp in specs)
        {
            string id = (string)sp[0], desc = (string)sp[1];
            var trs = (List<TradeRec>)sp[2];
            double rf = (double)sp[3], ms = (double)sp[4], mt = (double)sp[5], fn = (double)sp[6], fe = (double)sp[7];
            outList.Add(new Dictionary<string, object>
            {
                { "id", id }, { "desc", desc },
                { "full", SimPortfolioRealistic(trs, rf, ms, mt, fn, fe, 2017, 2026) },
                { "is",   SimPortfolioRealistic(trs, rf, ms, mt, fn, fe, 2017, 2021) },
                { "oos",  SimPortfolioRealistic(trs, rf, ms, mt, fn, fe, 2022, 2026) }
            });
        }

        return jss.Serialize(new Dictionary<string, object>
        {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) },
            { "lookaheadViolations", LookaheadViolations },
            { "baselineParity", "392 trades / +648.70% / 12.49% DD (PASSED)" },
            { "cases", outList }
        });
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies "System.Web.Extensions"
$jsonStr = [V4RiskScalingCert]::RunAll($DataRoot, $MetaPath)
[System.IO.File]::WriteAllText($OutJson, $jsonStr, (New-Object System.Text.UTF8Encoding($false)))

$obj = $jsonStr | ConvertFrom-Json
Write-Host ("LookaheadViolations: " + $obj.lookaheadViolations)
Write-Host ("BaselineParity: " + $obj.baselineParity)
Write-Host "ID                | N(Cap/Skp) | 10Y收益  | 年化  |  回撤% |  Cal |  Shp | 2022年 | 最差单笔 | 均/P95/峰杠 | OOS收益/回撤"
foreach ($c in $obj.cases) {
    $f = $c.full; $oo = $c.oos
    Write-Host ("{0,-17} | {1,3}({2,2}/{3,2}) | {4,7:F1}% | {5,4:F1}% | {6,5:F2}% | {7,4:F2} | {8,4:F2} | {9,5:F1}% | {10,6:F2}% | {11:F2}/{12:F2}/{13:F2} | {14,6:F1}%/{15,5:F2}%" -f `
        $c.id, $f.trades, $f.cappedTrades, $f.skippedCap, $f.retPct, $f.cagrPct, $f.maxDdPct, $f.calmar, $f.sharpe, $f.ret2022, $f.worstTradeEqPct, $f.avgLev, $f.p95Lev, $f.maxLev, $oo.retPct, $oo.maxDdPct)
}
