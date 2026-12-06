# SOP_US_v3B 全面优化与逐项认证实验室 — 阶段 1（6 大方向 38 组单变量严格消融）
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_v3b_optimization_lab.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataRoot    = Join-Path $BacktestDir "data"
$MetaPath    = Join-Path $DataRoot "us_v2_expand\meta_37.json"
$OutJson     = Join-Path $BacktestDir "results_v3b_optimization_lab.json"

if (-not (Test-Path $MetaPath)) { throw "未找到元数据: $MetaPath" }

$csCode = @'
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;

public class V3bOptLab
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

    public class ExpCfg
    {
        public string Id = "BASE";
        public string Track = "基线";
        public string Desc = "";

        // State-machine knobs
        public double MinAtrPct = 0.025;
        public double MinAtrPctB = -1.0; // -1 => use MinAtrPct
        public double MinSdAtr = 0.0;
        public bool EnableC = true;
        public bool CEtfOnly = false;
        public double CRsi2Thr = 5.0;
        public bool CReqRsOk = false;
        public double CSlAtr = 3.0;
        public int BMaxHold = 0;
        public double BBeTriggerR = 0.0;
        public double BTrailAtr = 0.0;
        public double BTpR = 2.5;
        public bool BBearExit = false;
        public double AExtMaxAtr = 0.0;
        public double AVolMult = 0.0;
        public double AClosePosMin = 0.0;
        public double ASlAtr = 2.0;
        public double ATrailAtr = 3.5;
        public double ATrailStepR = 0.0;
        public double ATrailStepAtr = 2.5;
        public double ABearTrailAtr = 0.0;
        public double Reg1MinRs = -999.0;
        public bool QqqSlopeFilter = false;
        public bool SplitCSlot = false;

        // Portfolio knobs
        public int MaxTotalSlots = 8;
        public int CapA = 4;
        public int CapB = 2;
        public int CapC = 2;
        public int FlexABCap = 0;
        public double RiskA = 0.01;
        public double RiskB = 0.01;
        public double RiskC = 0.01;
        public double Reg1RiskMult = 1.0;
        public double DdThrottleOn = 0.0;
        public double DdThrottleOff = 0.0;
        public double DdThrottleMult = 0.5;
        public string SortMode = "RS63"; // "RS63" or "RS_PER_ATR"
        public bool AllowSameSymDiffSlot = false;
    }

    public class TradeRec
    {
        public string Symbol, CnName, Cat, Eng;
        public int SigIdx, EntryIdx, ExitIdx, EntryYear, ExitYear, RegimeAtSig;
        public long EntryMs, ExitMs;
        public string EntryDate, ExitDate;
        public double EntryPrice, ExitPrice, InitialSl, RiskDist, HoldDays;
        public double GrossR, FeeR, Rs63AtSig, AtrPctAtSig;
        public double RiskFrac; // assigned at portfolio entry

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
        public double[] Close, High, Low, Volume, Sma5, Ema20, Ema50, Ema100, Ema200, Atr14, Rsi2, Rsi7, Hh40, VolSma20, MyR63, SpyR63, AtrPct;
        public int[] Regime, RegimeSlope;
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

    // Abramowitz & Stegun 7.1.26 approximation for normal CDF -> 1-sided p-value for t-stat (df >= 30)
    static double NormalOneSidedP(double z)
    {
        if (double.IsNaN(z) || double.IsInfinity(z)) return 1.0;
        if (z <= 0) return 0.5;
        double x = z / Math.Sqrt(2.0);
        double t = 1.0 / (1.0 + 0.3275911 * x);
        double erfc = t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429)))) * Math.Exp(-x * x);
        return Math.Max(0.0, Math.Min(1.0, 0.5 * erfc));
    }

    static List<TradeRec> RunStateMachine(UsPre pre, ExpCfg cfg, double gapSlipFrac)
    {
        var trades = new List<TradeRec>();
        if (pre.Cat == "etf_inv" || pre.Cat == "gold") return trades;

        bool isEtfPos = (pre.Cat == "etf_pos");
        bool engAOn = (!isEtfPos);
        bool engBOn = isEtfPos;
        bool engCOn = cfg.EnableC && (!cfg.CEtfOnly || isEtfPos);

        var regArr = cfg.QqqSlopeFilter ? pre.RegimeSlope : pre.Regime;
        double minAtrB = (cfg.MinAtrPctB >= 0.0) ? cfg.MinAtrPctB : cfg.MinAtrPct;

        bool hasPos = false; string posEng = ""; int posSigIdx = -1, posEb = -1, posReg = 2;
        double posEntry = 0, posSl = 0, posInitSl = 0, posTp = double.NaN, peakFav = 0, posRs = 0, posAtrPct = 0;
        bool pendExit = false, pendEntry = false; string pendEng = ""; int pendSigIdx = -1, pendReg = 2;
        double pendSl = 0, pendAtr = 0, pendRs = 0, pendAtrPct = 0; int lastSig = -999;

        int n = pre.N;
        for (int i = 0; i < n; i++)
        {
            var b = pre.Bars[i];
            double o = b.Open, h = b.High, l = b.Low, c = b.Close;

            if (pendEntry)
            {
                double sd = o - pendSl;
                bool sdOk = (sd > 0) && (sd <= 5.0 * pendAtr) && (cfg.MinSdAtr <= 0.0 || sd >= cfg.MinSdAtr * pendAtr);
                if (sdOk)
                {
                    hasPos = true; posEng = pendEng; posSigIdx = pendSigIdx; posEb = i; posReg = pendReg;
                    posEntry = o; posSl = pendSl; posInitSl = pendSl;
                    posTp = (pendEng == "B" && cfg.BTrailAtr <= 0.0) ? (o + cfg.BTpR * sd) : double.NaN;
                    peakFav = o; posRs = pendRs; posAtrPct = pendAtrPct; pendExit = false;
                }
                pendEntry = false;
            }

            if (hasPos && i > posEb)
            {
                bool cl = false; double exPx = double.NaN;
                if (pendExit)
                {
                    cl = true; exPx = o; hasPos = false; pendExit = false;
                }
                else if (posEng == "A")
                {
                    if (o <= posSl || l <= posSl)
                    {
                        exPx = (o <= posSl) ? (posSl - gapSlipFrac * (posSl - o)) : posSl;
                        cl = true; hasPos = false;
                    }
                    else if (!double.IsNaN(pre.Atr14[i]))
                    {
                        if (h > peakFav) peakFav = h;
                        double sdInit = posEntry - posInitSl;
                        double mult = cfg.ATrailAtr;
                        if (cfg.ATrailStepR > 0.0 && sdInit > 0 && (peakFav - posEntry) >= cfg.ATrailStepR * sdInit)
                            mult = Math.Min(mult, cfg.ATrailStepAtr);
                        if (cfg.ABearTrailAtr > 0.0 && regArr[i] == -1)
                            mult = Math.Min(mult, cfg.ABearTrailAtr);
                        double cnd = peakFav - mult * pre.Atr14[i];
                        if (cnd > posSl) posSl = cnd;
                    }
                }
                else if (posEng == "B")
                {
                    if (o <= posSl || l <= posSl)
                    {
                        exPx = (o <= posSl) ? (posSl - gapSlipFrac * (posSl - o)) : posSl;
                        cl = true; hasPos = false;
                    }
                    else if (!double.IsNaN(posTp) && (o >= posTp || h >= posTp))
                    {
                        exPx = (o >= posTp) ? ((gapSlipFrac >= 0.999) ? o : posTp) : posTp;
                        cl = true; hasPos = false;
                    }
                    else
                    {
                        // Still open after surviving bar i SL/TP check
                        double sdInit = posEntry - posInitSl;
                        if (cfg.BTrailAtr > 0.0 && !double.IsNaN(pre.Atr14[i]))
                        {
                            if (h > peakFav) peakFav = h;
                            double cnd = peakFav - cfg.BTrailAtr * pre.Atr14[i];
                            if (cnd > posSl) posSl = cnd;
                        }
                        if (cfg.BBeTriggerR > 0.0 && sdInit > 0 && h >= posEntry + cfg.BBeTriggerR * sdInit)
                        {
                            if (posEntry > posSl) posSl = posEntry;
                        }
                        if (cfg.BMaxHold > 0 && (i - posEb) >= cfg.BMaxHold) pendExit = true;
                        if (cfg.BBearExit && regArr[i] == -1) pendExit = true;
                    }
                }
                else if (posEng == "C")
                {
                    if (o <= posSl || l <= posSl)
                    {
                        exPx = (o <= posSl) ? (posSl - gapSlipFrac * (posSl - o)) : posSl;
                        cl = true; hasPos = false;
                    }
                    else if (c > pre.Sma5[i] || (i - posEb) >= 10)
                    {
                        pendExit = true;
                    }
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
                        EntryYear = pre.Bars[posEb].Year, ExitYear = b.Year, RegimeAtSig = posReg,
                        EntryPrice = posEntry, ExitPrice = exPx, InitialSl = posInitSl, RiskDist = sd, HoldDays = hd,
                        GrossR = (exPx - posEntry) / sd, FeeR = (FEE_RT * posEntry) / sd,
                        Rs63AtSig = posRs, AtrPctAtSig = posAtrPct
                    });
                }
            }

            bool indOk = !double.IsNaN(pre.Ema200[i]) && !double.IsNaN(pre.Atr14[i]) && pre.Atr14[i] > 0
                         && !double.IsNaN(pre.Hh40[i]) && !double.IsNaN(pre.Rsi2[i]) && !double.IsNaN(pre.Sma5[i]);
            if (indOk)
            {
                int reg = regArr[i];
                bool passA = (reg >= 1);
                bool passBC = (reg == 2);
                double myR = pre.MyR63[i], spR = pre.SpyR63[i];
                bool rsOk = double.IsNaN(spR) || (!double.IsNaN(myR) && myR >= spR);
                double rsVal = (!double.IsNaN(myR) && !double.IsNaN(spR)) ? (myR - spR) : 0.0;

                bool volOkA = pre.AtrPct[i] >= cfg.MinAtrPct;
                bool volOkB = pre.AtrPct[i] >= minAtrB;
                bool volOkC = pre.AtrPct[i] >= cfg.MinAtrPct;

                bool extOkA = (cfg.AExtMaxAtr <= 0.0) || (!double.IsNaN(pre.Ema20[i]) && (c - pre.Ema20[i]) <= cfg.AExtMaxAtr * pre.Atr14[i]);
                bool volMultOkA = (cfg.AVolMult <= 0.0) || (!double.IsNaN(pre.VolSma20[i]) && pre.VolSma20[i] > 0 && b.Volume >= cfg.AVolMult * pre.VolSma20[i]);
                bool clPosOkA = (cfg.AClosePosMin <= 0.0) || (h > l && ((c - l) / (h - l) >= cfg.AClosePosMin));
                bool reg1RsOkA = (reg != 1) || (cfg.Reg1MinRs < -100.0) || (rsVal >= cfg.Reg1MinRs);

                bool rawA = engAOn && volOkA && passA && rsOk && reg1RsOkA && (c > pre.Hh40[i]) && (c > pre.Ema100[i]) && (c > o) && extOkA && volMultOkA && clPosOkA;

                bool trdB = (c > pre.Ema200[i]) && (pre.Ema20[i] > pre.Ema50[i]) && (pre.Ema50[i] > pre.Ema200[i]);
                bool tchB = (i >= 1) && ((l <= pre.Ema20[i]) || (pre.Bars[i - 1].Low <= pre.Ema20[i - 1]) ||
                            (!double.IsNaN(pre.Rsi7[i]) && !double.IsNaN(pre.Rsi7[i - 1]) && Math.Min(pre.Rsi7[i], pre.Rsi7[i - 1]) <= 40.0));
                bool rawB = engBOn && volOkB && passBC && trdB && tchB && (c > pre.Ema20[i]) && (c > o);

                bool rawC = engCOn && volOkC && passBC && (c > pre.Ema200[i]) && (pre.Rsi2[i] <= cfg.CRsi2Thr) && (!cfg.CReqRsOk || rsOk);

                if (!hasPos && (i - lastSig >= 3))
                {
                    if (rawA) { lastSig = i; pendEntry = true; pendEng = "A"; pendSigIdx = i; pendSl = c - cfg.ASlAtr * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i]; pendReg = reg; }
                    else if (rawB) { lastSig = i; pendEntry = true; pendEng = "B"; pendSigIdx = i; pendSl = c - 2.0 * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i]; pendReg = reg; }
                    else if (!cfg.SplitCSlot && rawC) { lastSig = i; pendEntry = true; pendEng = "C"; pendSigIdx = i; pendSl = c - cfg.CSlAtr * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i]; pendReg = reg; }
                }
            }
        }
        return trades;
    }

    static Dictionary<string, object> SimPortfolio(List<TradeRec> allTrades, ExpCfg cfg, double funding, int minYear, int maxYear)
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
        double peak26 = 0.0, maxDd26 = 0.0;
        int taken = 0, wins = 0;
        bool throttled = false;
        var active = new List<TradeRec>();
        var takenList = new List<TradeRec>();
        var yrEndEq = new Dictionary<int, double>();
        var monthlyRet = new Dictionary<string, double>();
        var notionalList = new List<double>();
        double engAR = 0, engBR = 0, engCR = 0;

        foreach (long ts in allTimes)
        {
            for (int i = active.Count - 1; i >= 0; i--)
            {
                var tr = active[i];
                if (tr.ExitMs <= ts)
                {
                    double r = tr.NetR(funding);
                    double prevEq = eq;
                    double pnl = eq * tr.RiskFrac * r;
                    eq += pnl;
                    if (eq > peak) peak = eq;
                    double dd = (peak - eq) / peak * 100.0;
                    if (dd > maxDd) maxDd = dd;
                    if (tr.ExitYear == 2026)
                    {
                        if (eq > peak26) peak26 = eq;
                        double dd26 = peak26 > 0 ? (peak26 - eq) / peak26 * 100.0 : 0.0;
                        if (dd26 > maxDd26) maxDd26 = dd26;
                    }
                    if (pnl > 0) { wins++; gw += pnl; } else gl += -pnl;
                    if (tr.Eng == "A") engAR += r; else if (tr.Eng == "B") engBR += r; else engCR += r;
                    yrEndEq[tr.ExitYear] = eq;
                    string ym = tr.ExitDate.Substring(0, 7);
                    if (!monthlyRet.ContainsKey(ym)) monthlyRet[ym] = 0.0;
                    monthlyRet[ym] += (pnl / prevEq);
                    active.RemoveAt(i);
                }
            }

            if (cfg.DdThrottleOn > 0.0)
            {
                double curDd = (peak - eq) / peak * 100.0;
                if (!throttled && curDd >= cfg.DdThrottleOn) throttled = true;
                else if (throttled && curDd < cfg.DdThrottleOff) throttled = false;
            }

            List<TradeRec> cands;
            if (byEntry.TryGetValue(ts, out cands))
            {
                if (cfg.SortMode == "RS_PER_ATR")
                    cands.Sort((a, b) => (b.Rs63AtSig / Math.Max(0.005, b.AtrPctAtSig)).CompareTo(a.Rs63AtSig / Math.Max(0.005, a.AtrPctAtSig)));
                else
                    cands.Sort((a, b) => b.Rs63AtSig.CompareTo(a.Rs63AtSig));

                foreach (var tr in cands)
                {
                    bool busy = false; int cA = 0, cB = 0, cC = 0;
                    foreach (var a in active)
                    {
                        if (a.Symbol == tr.Symbol)
                        {
                            if (!cfg.AllowSameSymDiffSlot || (a.Eng == tr.Eng) || (a.Eng != "C" && tr.Eng != "C")) busy = true;
                        }
                        if (a.Eng == "A") cA++; else if (a.Eng == "B") cB++; else cC++;
                    }
                    if (busy || active.Count >= cfg.MaxTotalSlots) continue;
                    if (cfg.FlexABCap > 0)
                    {
                        if ((tr.Eng == "A" || tr.Eng == "B") && (cA + cB) >= cfg.FlexABCap) continue;
                        if (tr.Eng == "C" && cC >= cfg.CapC) continue;
                    }
                    else
                    {
                        if (cfg.CapA > 0 && tr.Eng == "A" && cA >= cfg.CapA) continue;
                        if (cfg.CapB > 0 && tr.Eng == "B" && cB >= cfg.CapB) continue;
                        if (cfg.CapC > 0 && tr.Eng == "C" && cC >= cfg.CapC) continue;
                        if (cfg.CapC == 0 && tr.Eng == "C") continue;
                    }
                    double rf = (tr.Eng == "A") ? cfg.RiskA : ((tr.Eng == "B") ? cfg.RiskB : cfg.RiskC);
                    if (tr.RegimeAtSig == 1) rf *= cfg.Reg1RiskMult;
                    if (throttled) rf *= cfg.DdThrottleMult;
                    tr.RiskFrac = rf;
                    active.Add(tr); takenList.Add(tr); taken++;
                }
                double totLev = 0.0;
                foreach (var a in active) totLev += a.RiskFrac / (a.RiskDist / a.EntryPrice);
                notionalList.Add(totLev);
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
        int posYears = 0;
        for (int y = minYear; y <= maxYear; y++)
        {
            double endY = yrEndEq.ContainsKey(y) ? yrEndEq[y] : prevY;
            double rY = Math.Round((endY / prevY - 1.0) * 100.0, 1);
            yrRet[y.ToString(CultureInfo.InvariantCulture)] = rY;
            if (rY > 0) posYears++;
            prevY = endY;
        }

        // 5-day clustered t-test p-value
        var buckets = new Dictionary<long, double>();
        foreach (var tr in takenList)
        {
            long bk = tr.EntryMs / (5L * 86400000L);
            if (!buckets.ContainsKey(bk)) buckets[bk] = 0.0;
            buckets[bk] += tr.NetR(funding);
        }
        double pVal5d = 1.0;
        if (buckets.Count >= 10)
        {
            var bv = buckets.Values.ToList();
            double bm = bv.Average();
            double bsd = Math.Sqrt(bv.Sum(v => (v - bm) * (v - bm)) / (bv.Count - 1));
            double tstat = bsd > 1e-9 ? bm / (bsd / Math.Sqrt(bv.Count)) : 0.0;
            pVal5d = Math.Round(NormalOneSidedP(tstat), 4);
        }

        double p95Lev = 0.0, maxLev = 0.0;
        if (notionalList.Count > 0)
        {
            notionalList.Sort();
            p95Lev = Math.Round(notionalList[(int)(notionalList.Count * 0.95)], 2);
            maxLev = Math.Round(notionalList[notionalList.Count - 1], 2);
        }

        var m = new Dictionary<string, object>();
        m["trades"] = taken;
        m["wr"] = taken > 0 ? Math.Round((double)wins / taken * 100.0, 1) : 0.0;
        m["pf"] = Math.Round(gl > 0 ? gw / gl : (gw > 0 ? 99.99 : 0.0), 2);
        m["retPct"] = Math.Round(retPct, 2);
        m["cagrPct"] = Math.Round(cagr, 1);
        m["maxDdPct"] = Math.Round(maxDd, 2);
        m["calmar"] = Math.Round(calmar, 2);
        m["sharpe"] = Math.Round(sharpe, 2);
        m["posYears"] = posYears;
        m["p95Lev"] = p95Lev;
        m["maxLev"] = maxLev;
        m["pVal5d"] = pVal5d;
        m["dd2026"] = Math.Round(maxDd26, 2);
        m["engA_R"] = Math.Round(engAR, 2);
        m["engB_R"] = Math.Round(engBR, 2);
        m["engC_R"] = Math.Round(engCR, 2);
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
        var qRegSlope = new double[qqqBars.Count];
        for (int i = 0; i < qqqBars.Count; i++)
        {
            if (double.IsNaN(qE50[i]) || double.IsNaN(qE200[i])) { qReg[i] = 2; qRegSlope[i] = 2; continue; }
            bool vHigh = !double.IsNaN(vAligned[i]) && vAligned[i] >= 28.0;
            bool bear = (qClose[i] < qE200[i] && qE50[i] < qE200[i]);
            bool sbull = (qClose[i] > qE50[i] && qE50[i] > qE200[i] && !vHigh);
            bool slopeUp = (i >= 5 && !double.IsNaN(qE50[i - 5]) && qE50[i] > qE50[i - 5]);
            qReg[i] = bear ? -1 : (sbull ? 2 : 1);
            qRegSlope[i] = bear ? -1 : ((sbull && slopeUp) ? 2 : 1);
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
            var regSD = AlignByDate(bars, qqqBars, qRegSlope);
            var regI = new int[n]; var regSI = new int[n];
            for (int i = 0; i < n; i++)
            {
                regI[i] = double.IsNaN(regD[i]) ? 2 : (int)Math.Round(regD[i]);
                regSI[i] = double.IsNaN(regSD[i]) ? 2 : (int)Math.Round(regSD[i]);
            }
            pres.Add(new UsPre
            {
                Symbol = sym, CnName = cn, Cat = cat, Bars = bars, N = n,
                Close = cl, High = hi, Low = lo, Volume = vl,
                Sma5 = CalcSma(cl, 5), Ema20 = CalcEma(cl, 20), Ema50 = CalcEma(cl, 50),
                Ema100 = CalcEma(cl, 100), Ema200 = CalcEma(cl, 200),
                Atr14 = atr, Rsi2 = CalcRsi(cl, 2), Rsi7 = CalcRsi(cl, 7),
                Hh40 = CalcHighestPrev(hi, 40), VolSma20 = CalcSma(vl, 20),
                MyR63 = myR63, SpyR63 = AlignByDate(bars, spyBars, sR63),
                AtrPct = atrPct, Regime = regI, RegimeSlope = regSI
            });
        }

        // Define all 38 experiments
        var exps = new List<ExpCfg>
        {
            new ExpCfg { Id = "BASE", Track = "基线", Desc = "V3B实盘基准(ATR≥2.5%·防合仓·A4B2C2)" },

            // Track 1: sd lower bound
            new ExpCfg { Id = "D1_SD_05", Track = "方向1_止损距下限", Desc = "开盘止损距≥0.5×ATR", MinSdAtr = 0.5 },
            new ExpCfg { Id = "D1_SD_08", Track = "方向1_止损距下限", Desc = "开盘止损距≥0.8×ATR", MinSdAtr = 0.8 },
            new ExpCfg { Id = "D1_SD_10", Track = "方向1_止损距下限", Desc = "开盘止损距≥1.0×ATR", MinSdAtr = 1.0 },

            // Track 2: Engine C
            new ExpCfg { Id = "D2_NO_C",       Track = "方向2_引擎C重构", Desc = "关闭引擎C(纯A4+B2)", EnableC = false, CapC = 0, MaxTotalSlots = 6 },
            new ExpCfg { Id = "D2_NO_C_A6B2",  Track = "方向2_引擎C重构", Desc = "关C并扩A至6槽(A6+B2)", EnableC = false, CapA = 6, CapC = 0, MaxTotalSlots = 8 },
            new ExpCfg { Id = "D2_C_HALF_RISK",Track = "方向2_引擎C重构", Desc = "保留C但风险减半(0.5%)", RiskC = 0.005 },
            new ExpCfg { Id = "D2_C_RSI3",     Track = "方向2_引擎C重构", Desc = "C收紧至RSI(2)≤3", CRsi2Thr = 3.0 },
            new ExpCfg { Id = "D2_C_RS_POS",   Track = "方向2_引擎C重构", Desc = "C叠加RS63≥SPY强股过滤", CReqRsOk = true },
            new ExpCfg { Id = "D2_C_SL20",     Track = "方向2_引擎C重构", Desc = "C硬止损收紧至2.0×ATR", CSlAtr = 2.0 },
            new ExpCfg { Id = "D2_C_ETF_ONLY", Track = "方向2_引擎C重构", Desc = "C仅限正向基金启用", CEtfOnly = true },

            // Track 3: Engine B
            new ExpCfg { Id = "D3_B_TS30",      Track = "方向3_引擎B治理", Desc = "B满30交易日时间止损", BMaxHold = 30 },
            new ExpCfg { Id = "D3_B_TS45",      Track = "方向3_引擎B治理", Desc = "B满45交易日时间止损", BMaxHold = 45 },
            new ExpCfg { Id = "D3_B_BE15",      Track = "方向3_引擎B治理", Desc = "B浮盈1.5R次日移保本", BBeTriggerR = 1.5 },
            new ExpCfg { Id = "D3_B_BE12",      Track = "方向3_引擎B治理", Desc = "B浮盈1.2R次日移保本", BBeTriggerR = 1.2 },
            new ExpCfg { Id = "D3_B_TRAIL35",   Track = "方向3_引擎B治理", Desc = "B改3.5×ATR追踪(无封顶)", BTrailAtr = 3.5 },
            new ExpCfg { Id = "D3_B_TRAIL30",   Track = "方向3_引擎B治理", Desc = "B改3.0×ATR追踪(无封顶)", BTrailAtr = 3.0 },
            new ExpCfg { Id = "D3_B_TP30",      Track = "方向3_引擎B治理", Desc = "B固定止盈调高至3.0R", BTpR = 3.0 },
            new ExpCfg { Id = "D3_B_ATR35",     Track = "方向3_引擎B治理", Desc = "B单独波动门槛ATR%≥3.5%", MinAtrPctB = 0.035 },
            new ExpCfg { Id = "D3_B_BEAR_EXIT", Track = "方向3_引擎B治理", Desc = "B遇大盘深熊次日平仓", BBearExit = true },

            // Track 4: Slots & Risk Budget
            new ExpCfg { Id = "D4_A5_B2_C2",             Track = "方向4_槽位与预算", Desc = "A扩至5槽(A5+B2+C2·总8)", CapA = 5 },
            new ExpCfg { Id = "D4_A6_B2_C2",             Track = "方向4_槽位与预算", Desc = "A扩至6槽(A6+B2+C2·总8)", CapA = 6 },
            new ExpCfg { Id = "D4_A6_B2_C1",             Track = "方向4_槽位与预算", Desc = "A6+B2+C1(总8槽)", CapA = 6, CapC = 1 },
            new ExpCfg { Id = "D4_FLEX_AB6_C2",          Track = "方向4_槽位与预算", Desc = "A/B共享6主槽+独立C2", FlexABCap = 6, CapC = 2 },
            new ExpCfg { Id = "D4_RISK_A125_B100_C050",  Track = "方向4_槽位与预算", Desc = "差异化风险A1.25%/B1%/C0.5%", RiskA = 0.0125, RiskB = 0.01, RiskC = 0.005 },
            new ExpCfg { Id = "D4_RISK_A150_B100_C000",  Track = "方向4_槽位与预算", Desc = "关C+风险倾斜A1.5%/B1%", EnableC = false, CapC = 0, MaxTotalSlots = 6, RiskA = 0.015, RiskB = 0.01 },
            new ExpCfg { Id = "D4_SORT_RS_ATR",          Track = "方向4_槽位与预算", Desc = "排槽改为RS63/ATR%信噪比", SortMode = "RS_PER_ATR" },

            // Track 5: Engine A
            new ExpCfg { Id = "D5_A_EXT_25",     Track = "方向5_引擎A微调", Desc = "A防追高(距EMA20≤2.5ATR)", AExtMaxAtr = 2.5 },
            new ExpCfg { Id = "D5_A_EXT_30",     Track = "方向5_引擎A微调", Desc = "A防追高(距EMA20≤3.0ATR)", AExtMaxAtr = 3.0 },
            new ExpCfg { Id = "D5_A_VOL12",      Track = "方向5_引擎A微调", Desc = "A突破日放量≥1.2×均量", AVolMult = 1.2 },
            new ExpCfg { Id = "D5_A_CLPOS70",    Track = "方向5_引擎A微调", Desc = "A强收盘(振幅前30%)", AClosePosMin = 0.70 },
            new ExpCfg { Id = "D5_A_TRAIL_STEP", Track = "方向5_引擎A微调", Desc = "A浮盈3R后追踪收紧至2.5ATR", ATrailStepR = 3.0, ATrailStepAtr = 2.5 },
            new ExpCfg { Id = "D5_A_TRAIL_30",   Track = "方向5_引擎A微调", Desc = "A全程追踪收紧至3.0ATR", ATrailAtr = 3.0 },
            new ExpCfg { Id = "D5_A_TRAIL_40",   Track = "方向5_引擎A微调", Desc = "A全程追踪放宽至4.0ATR", ATrailAtr = 4.0 },
            new ExpCfg { Id = "D5_A_SL18",       Track = "方向5_引擎A微调", Desc = "A初始止损收紧至1.8ATR", ASlAtr = 1.8 },
            new ExpCfg { Id = "D5_A_SL22",       Track = "方向5_引擎A微调", Desc = "A初始止损放宽至2.2ATR", ASlAtr = 2.2 },
            new ExpCfg { Id = "D5_A_BEAR_EXIT",  Track = "方向5_引擎A微调", Desc = "A遇大盘深熊追踪收紧2.0ATR", ABearTrailAtr = 2.0 },

            // Track 6: Macro & Portfolio DD Control
            new ExpCfg { Id = "D6_DD_THROTTLE_10", Track = "方向6_宏观与回撤控", Desc = "回撤≥10%减半/<5%恢复", DdThrottleOn = 10.0, DdThrottleOff = 5.0, DdThrottleMult = 0.5 },
            new ExpCfg { Id = "D6_DD_THROTTLE_8",  Track = "方向6_宏观与回撤控", Desc = "回撤≥8%减半/<4%恢复", DdThrottleOn = 8.0, DdThrottleOff = 4.0, DdThrottleMult = 0.5 },
            new ExpCfg { Id = "D6_REG1_HALF",      Track = "方向6_宏观与回撤控", Desc = "顶部早警态风险减半", Reg1RiskMult = 0.5 },
            new ExpCfg { Id = "D6_REG1_RS15",      Track = "方向6_宏观与回撤控", Desc = "早警态仅放行RS超额≥15%", Reg1MinRs = 0.15 },
            new ExpCfg { Id = "D6_QQQ_SLOPE",      Track = "方向6_宏观与回撤控", Desc = "强牛态要求QQQ_EMA50向上", QqqSlopeFilter = true }
        };

        var results = new List<Dictionary<string, object>>();
        foreach (var cfg in exps)
        {
            var trSlip30 = new List<TradeRec>();
            var trGap100 = new List<TradeRec>();
            var trIdeal0 = new List<TradeRec>();
            foreach (var pre in pres)
            {
                trSlip30.AddRange(RunStateMachine(pre, cfg, 0.30));
                trGap100.AddRange(RunStateMachine(pre, cfg, 1.00));
                trIdeal0.AddRange(RunStateMachine(pre, cfg, 0.00));
            }

            var full8  = SimPortfolio(trSlip30, cfg, 0.08, 2017, 2026);
            var is8    = SimPortfolio(trSlip30, cfg, 0.08, 2017, 2021);
            var oos8   = SimPortfolio(trSlip30, cfg, 0.08, 2022, 2026);
            var full0  = SimPortfolio(trSlip30, cfg, 0.00, 2017, 2026);
            var full15 = SimPortfolio(trSlip30, cfg, 0.15, 2017, 2026);
            var gap8   = SimPortfolio(trGap100, cfg, 0.08, 2017, 2026);
            var ideal8 = SimPortfolio(trIdeal0, cfg, 0.08, 2017, 2026);

            if (cfg.Id == "BASE")
            {
                int bt = (int)full8["trades"];
                double br = (double)full8["retPct"];
                double bd = (double)full8["maxDdPct"];
                if (bt != 494 || Math.Abs(br - 525.41) > 0.02 || Math.Abs(bd - 18.07) > 0.02)
                    throw new Exception(string.Format("BASE 基准回归校验失败! 期望 494/+525.41%/18.07%, 实际 {0}/{1}%/{2}%", bt, br, bd));
            }

            results.Add(new Dictionary<string, object>
            {
                { "id", cfg.Id }, { "track", cfg.Track }, { "desc", cfg.Desc },
                { "full8", full8 }, { "is8", is8 }, { "oos8", oos8 },
                { "full0", full0 }, { "full15", full15 },
                { "gapConserv8", gap8 }, { "ideal24h8", ideal8 }
            });
        }

        // Extra 1-line check: MinSdAtr=0.5 on VOL20 eliminates AMZNUSDT 2023-02-03 extreme anomaly
        var vol20NoFloor = new List<TradeRec>();
        var vol20Floor05 = new List<TradeRec>();
        var c20a = new ExpCfg { MinAtrPct = 0.020, MinSdAtr = 0.0 };
        var c20b = new ExpCfg { MinAtrPct = 0.020, MinSdAtr = 0.5 };
        foreach (var pre in pres)
        {
            vol20NoFloor.AddRange(RunStateMachine(pre, c20a, 1.0));
            vol20Floor05.AddRange(RunStateMachine(pre, c20b, 1.0));
        }
        bool amznBefore = vol20NoFloor.Any(t => t.Symbol == "AMZNUSDT" && t.EntryDate == "2023-02-03");
        bool amznAfter  = vol20Floor05.Any(t => t.Symbol == "AMZNUSDT" && t.EntryDate == "2023-02-03");

        var rootOut = new Dictionary<string, object>
        {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) },
            { "lookaheadViolations", LookaheadViolations },
            { "vol20AmznAnomalyCheck", new Dictionary<string, object> { { "presentBeforeFloor", amznBefore }, { "presentAfterFloor05", amznAfter } } },
            { "experiments", results }
        };
        return jss.Serialize(rootOut);
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies "System.Web.Extensions"
$jsonStr = [V3bOptLab]::RunAll($DataRoot, $MetaPath)
[System.IO.File]::WriteAllText($OutJson, $jsonStr, (New-Object System.Text.UTF8Encoding($false)))

$obj = $jsonStr | ConvertFrom-Json
Write-Host ("LookaheadViolations: " + $obj.lookaheadViolations)
Write-Host ("VOL20 AMZN 2023-02-03 Anomaly: before=" + $obj.vol20AmznAnomalyCheck.presentBeforeFloor + " -> after(sd>=0.5ATR)=" + $obj.vol20AmznAnomalyCheck.presentAfterFloor05)
Write-Host "========================================================================================================================================="
Write-Host "ID                         |   N |  WR% |   PF |  10Y(8%) |   DD% |  Cal |  Shp | PosY |  IS(8%) | OOS(8%)/DD  |  0%现货  | 15%高费 | 跳空保守 | 理想24H | P95/MaxLev | A/B/C净R"
Write-Host "-----------------------------------------------------------------------------------------------------------------------------------------"
foreach ($e in $obj.experiments) {
    $f = $e.full8; $is = $e.is8; $oo = $e.oos8; $f0 = $e.full0; $f15 = $e.full15; $gc = $e.gapConserv8; $id = $e.ideal24h8
    $line = "{0,-26} | {1,3} | {2,4:F1} | {3,4:F2} | {4,7:F1}% | {5,5:F2} | {6,4:F2} | {7,4:F2} | {8,2}/10 | {9,6:F1}% | {10,5:F1}%/{11,4:F1} | {12,7:F1}% | {13,6:F1}% | {14,7:F1}% | {15,6:F1}% | {16,4:F2}/{17,4:F2}x | {18:F0}/{19:F0}/{20:F0}" -f `
        $e.id, $f.trades, $f.wr, $f.pf, $f.retPct, $f.maxDdPct, $f.calmar, $f.sharpe, $f.posYears, `
        $is.retPct, $oo.retPct, $oo.maxDdPct, $f0.retPct, $f15.retPct, $gc.retPct, $id.retPct, `
        $f.p95Lev, $f.maxLev, $f.engA_R, $f.engB_R, $f.engC_R
    Write-Host $line
}
