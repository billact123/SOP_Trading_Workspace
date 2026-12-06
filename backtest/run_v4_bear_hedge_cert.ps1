# SOP_US_v4 深熊期黄金趋势多 & 收息轻仓空头对冲 — 10 年零未来函数补测认证
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_v4_bear_hedge_cert.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataRoot    = Join-Path $BacktestDir "data"
$MetaPath    = Join-Path $DataRoot "us_v2_expand\meta_37.json"
$OutJson     = Join-Path $BacktestDir "results_v4_bear_hedge_cert.json"

if (-not (Test-Path $MetaPath)) { throw "未找到元数据: $MetaPath" }

$csCode = @'
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;

public class V4BearHedgeCert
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
        public string Symbol, CnName, Cat, Eng, EntryDate, ExitDate;
        public int SigIdx, EntryIdx, ExitIdx, EntryYear, ExitYear;
        public long EntryMs, ExitMs;
        public double EntryPrice, ExitPrice, InitialSl, RiskDist, HoldDays;
        public double GrossR, FeeR, Rs63AtSig, AtrPctAtSig;
        public double RiskFrac = 0.01;
        public bool IsShort = false;
        public double FundingSign = 1.0; // +1 = pay funding (long), -1 = receive funding credit (short)
        public double CustomFundingRate = -1.0; // >=0 overrides portfolio funding

        public double NetR(double annualFunding)
        {
            double rate = (CustomFundingRate >= 0.0) ? CustomFundingRate : annualFunding;
            double fundR = FundingSign * (rate * (HoldDays / 365.0) * EntryPrice) / RiskDist;
            return GrossR - FeeR - fundR;
        }
    }

    public class UsPre
    {
        public string Symbol, CnName, Cat;
        public List<Bar> Bars;
        public int N;
        public double[] Close, High, Low, Volume, Sma5, Ema20, Ema50, Ema100, Ema200, Atr14, Rsi2, Rsi7, Hh40, Hh20, VolSma20, MyR63, SpyR63, AtrPct;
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

    // Core SOP_US_v4 (C4_PLUS_CRSI3) long trades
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
                        GrossR = (exPx - posEntry) / sd, FeeR = (FEE_RT * posEntry) / sd,
                        Rs63AtSig = posRs, AtrPctAtSig = posAtrPct, RiskFrac = 0.01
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

    // H1: Bear-regime XAUUSDT Gold trend long
    static List<TradeRec> RunGoldBearHedge(UsPre gold, bool breakoutOnly, double riskFrac, double customFunding, double gapSlipFrac)
    {
        var trades = new List<TradeRec>();
        bool hasPos = false, pendExit = false, pendEntry = false;
        int posSig = -1, posEb = -1, pendSig = -1, lastSig = -999;
        double posEntry = 0, posSl = 0, posInitSl = 0, peakFav = 0, pendSl = 0, pendAtr = 0;

        for (int i = 0; i < gold.N; i++)
        {
            var b = gold.Bars[i]; double o = b.Open, h = b.High, l = b.Low, c = b.Close;
            if (pendEntry)
            {
                double sd = o - pendSl;
                if (sd > 0 && sd >= 0.5 * pendAtr && sd <= 5.0 * pendAtr)
                {
                    hasPos = true; posSig = pendSig; posEb = i; posEntry = o; posSl = pendSl; posInitSl = pendSl; peakFav = o; pendExit = false;
                }
                pendEntry = false;
            }
            if (hasPos && i > posEb)
            {
                bool cl = false; double exPx = double.NaN;
                if (pendExit) { cl = true; exPx = o; hasPos = false; pendExit = false; }
                else if (o <= posSl || l <= posSl) { exPx = (o <= posSl) ? (posSl - gapSlipFrac * (posSl - o)) : posSl; cl = true; hasPos = false; }
                else
                {
                    if (gold.Regime[i] == 2 || (!breakoutOnly && !double.IsNaN(gold.Ema50[i]) && c < gold.Ema50[i])) pendExit = true;
                    else if (breakoutOnly && !double.IsNaN(gold.Atr14[i])) { if (h > peakFav) peakFav = h; double cnd = peakFav - 3.5 * gold.Atr14[i]; if (cnd > posSl) posSl = cnd; }
                }
                if (cl)
                {
                    if (posEb != posSig + 1 || i <= posEb) LookaheadViolations++;
                    double sd = posEntry - posInitSl;
                    double hd = Math.Max(1.0, (b.OpenTime - gold.Bars[posEb].OpenTime) / 86400000.0);
                    trades.Add(new TradeRec
                    {
                        Symbol = gold.Symbol, CnName = gold.CnName, Cat = "gold", Eng = "H",
                        SigIdx = posSig, EntryIdx = posEb, ExitIdx = i,
                        EntryMs = gold.Bars[posEb].OpenTime, ExitMs = b.OpenTime,
                        EntryDate = gold.Bars[posEb].DateStr, ExitDate = b.DateStr,
                        EntryYear = gold.Bars[posEb].Year, ExitYear = b.Year,
                        EntryPrice = posEntry, ExitPrice = exPx, InitialSl = posInitSl, RiskDist = sd, HoldDays = hd,
                        GrossR = (exPx - posEntry) / sd, FeeR = (FEE_RT * posEntry) / sd,
                        Rs63AtSig = 0.0, AtrPctAtSig = gold.AtrPct[posSig], RiskFrac = riskFrac,
                        FundingSign = 1.0, CustomFundingRate = customFunding
                    });
                }
            }
            bool indOk = !double.IsNaN(gold.Ema50[i]) && !double.IsNaN(gold.Ema200[i]) && !double.IsNaN(gold.Atr14[i]) && gold.Atr14[i] > 0 && !double.IsNaN(gold.Hh20[i]);
            if (indOk && !hasPos && (i - lastSig >= 3) && gold.Regime[i] == -1)
            {
                bool trd = c > gold.Ema50[i] && gold.Ema50[i] > gold.Ema200[i];
                bool sig = breakoutOnly ? (trd && c > gold.Hh20[i] && c > o) : trd;
                if (sig) { lastSig = i; pendEntry = true; pendSig = i; pendSl = c - 2.0 * gold.Atr14[i]; pendAtr = gold.Atr14[i]; }
            }
        }
        return trades;
    }

    // H2: Bear-regime short hedge with explicit short funding credit
    static List<TradeRec> RunShortBearHedge(UsPre pre, bool weakTechMode, double riskFrac, double shortCreditRate, double gapSlipFrac)
    {
        var trades = new List<TradeRec>();
        bool hasPos = false, pendExit = false, pendEntry = false;
        int posSig = -1, posEb = -1, pendSig = -1, lastSig = -999;
        double posEntry = 0, posSl = 0, posInitSl = 0, posTp = double.NaN, pendSl = 0, pendAtr = 0, posRs = 0;

        for (int i = 0; i < pre.N; i++)
        {
            var b = pre.Bars[i]; double o = b.Open, h = b.High, l = b.Low, c = b.Close;
            if (pendEntry)
            {
                double sd = pendSl - o;
                if (sd > 0 && sd >= 0.5 * pendAtr && sd <= 5.0 * pendAtr)
                {
                    hasPos = true; posSig = pendSig; posEb = i; posEntry = o; posSl = pendSl; posInitSl = pendSl;
                    posTp = o - 2.0 * sd; pendExit = false;
                }
                pendEntry = false;
            }
            if (hasPos && i > posEb)
            {
                bool cl = false; double exPx = double.NaN;
                if (pendExit) { cl = true; exPx = o; hasPos = false; pendExit = false; }
                else if (o >= posSl || h >= posSl) { exPx = (o >= posSl) ? (posSl + gapSlipFrac * (o - posSl)) : posSl; cl = true; hasPos = false; }
                else if (o <= posTp || l <= posTp) { exPx = (o <= posTp) ? ((gapSlipFrac >= 0.999) ? o : posTp) : posTp; cl = true; hasPos = false; }
                else if (pre.Regime[i] >= 1) pendExit = true;

                if (cl)
                {
                    if (posEb != posSig + 1 || i <= posEb) LookaheadViolations++;
                    double sd = posInitSl - posEntry;
                    double hd = Math.Max(1.0, (b.OpenTime - pre.Bars[posEb].OpenTime) / 86400000.0);
                    trades.Add(new TradeRec
                    {
                        Symbol = pre.Symbol, CnName = pre.CnName, Cat = pre.Cat, Eng = "H",
                        SigIdx = posSig, EntryIdx = posEb, ExitIdx = i,
                        EntryMs = pre.Bars[posEb].OpenTime, ExitMs = b.OpenTime,
                        EntryDate = pre.Bars[posEb].DateStr, ExitDate = b.DateStr,
                        EntryYear = pre.Bars[posEb].Year, ExitYear = b.Year,
                        EntryPrice = posEntry, ExitPrice = exPx, InitialSl = posInitSl, RiskDist = sd, HoldDays = hd,
                        GrossR = (posEntry - exPx) / sd, FeeR = (FEE_RT * posEntry) / sd,
                        Rs63AtSig = -posRs, AtrPctAtSig = pre.AtrPct[posSig], RiskFrac = riskFrac,
                        IsShort = true, FundingSign = -1.0, CustomFundingRate = shortCreditRate
                    });
                }
            }
            bool indOk = !double.IsNaN(pre.Ema20[i]) && !double.IsNaN(pre.Ema50[i]) && !double.IsNaN(pre.Atr14[i]) && pre.Atr14[i] > 0;
            if (indOk && !hasPos && (i - lastSig >= 3) && pre.Regime[i] == -1)
            {
                double myR = pre.MyR63[i], spR = pre.SpyR63[i];
                double rsVal = (!double.IsNaN(myR) && !double.IsNaN(spR)) ? (myR - spR) : 0.0;
                bool rallyFail = (c < pre.Ema20[i]) && (h >= pre.Ema20[i]) && (c < o);
                bool sig = weakTechMode ? (pre.AtrPct[i] >= 0.025 && rsVal < 0.0 && c < pre.Ema50[i] && rallyFail) : rallyFail;
                if (sig) { lastSig = i; pendEntry = true; pendSig = i; pendSl = c + 2.0 * pre.Atr14[i]; pendAtr = pre.Atr14[i]; posRs = rsVal; }
            }
        }
        return trades;
    }

    static Dictionary<string, object> SimPortfolio(List<TradeRec> allTrades, double funding, int minYear, int maxYear)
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
        int taken = 0, wins = 0, hedgeTrades = 0; double hedgeNetR = 0.0;
        var active = new List<TradeRec>();
        var yrEndEq = new Dictionary<int, double>();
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
                    double pnl = eq * tr.RiskFrac * r;
                    eq += pnl;
                    if (eq > peak) peak = eq;
                    double dd = (peak - eq) / peak * 100.0;
                    if (dd > maxDd) maxDd = dd;
                    if (pnl > 0) { wins++; gw += pnl; } else gl += -pnl;
                    if (tr.Eng == "H") { hedgeTrades++; hedgeNetR += r; }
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
                cands.Sort((a, b) => b.Rs63AtSig.CompareTo(a.Rs63AtSig));
                foreach (var tr in cands)
                {
                    bool busy = false; int cA = 0, cB = 0, cC = 0, cH = 0;
                    foreach (var a in active)
                    {
                        if (a.Symbol == tr.Symbol) busy = true;
                        if (a.Eng == "A") cA++; else if (a.Eng == "B") cB++; else if (a.Eng == "C") cC++; else cH++;
                    }
                    if (busy || active.Count >= 8) continue;
                    if (tr.Eng == "A" && cA >= 4) continue;
                    if (tr.Eng == "B" && cB >= 2) continue;
                    if (tr.Eng == "C" && cC >= 2) continue;
                    if (tr.Eng == "H" && cH >= 2) continue;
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
        double prevY = 10000.0; int posY = 0;
        for (int y = minYear; y <= maxYear; y++)
        {
            double endY = yrEndEq.ContainsKey(y) ? yrEndEq[y] : prevY;
            double rY = Math.Round((endY / prevY - 1.0) * 100.0, 1);
            yrRet[y.ToString(CultureInfo.InvariantCulture)] = rY;
            if (rY > 0) posY++;
            prevY = endY;
        }
        return new Dictionary<string, object>
        {
            { "trades", taken }, { "hedgeTrades", hedgeTrades }, { "hedgeNetR", Math.Round(hedgeNetR, 2) },
            { "wr", taken > 0 ? Math.Round((double)wins / taken * 100.0, 1) : 0.0 },
            { "pf", Math.Round(gl > 0 ? gw / gl : 99.9, 2) },
            { "retPct", Math.Round(retPct, 2) }, { "cagrPct", Math.Round(cagr, 1) },
            { "maxDdPct", Math.Round(maxDd, 2) }, { "calmar", Math.Round(calmar, 2) },
            { "sharpe", Math.Round(sharpe, 2) }, { "posYears", posY }, { "ret2022", yrRet.ContainsKey("2022") ? yrRet["2022"] : 0.0 },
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
        UsPre goldPre = null, qqqPre = null;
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
            var u = new UsPre
            {
                Symbol = sym, CnName = cn, Cat = cat, Bars = bars, N = n,
                Close = cl, High = hi, Low = lo, Volume = vl,
                Sma5 = CalcSma(cl, 5), Ema20 = CalcEma(cl, 20), Ema50 = CalcEma(cl, 50),
                Ema100 = CalcEma(cl, 100), Ema200 = CalcEma(cl, 200),
                Atr14 = atr, Rsi2 = CalcRsi(cl, 2), Rsi7 = CalcRsi(cl, 7),
                Hh40 = CalcHighestPrev(hi, 40), Hh20 = CalcHighestPrev(hi, 20), VolSma20 = CalcSma(vl, 20),
                MyR63 = myR63, SpyR63 = AlignByDate(bars, spyBars, sR63), AtrPct = atrPct, Regime = regI
            };
            pres.Add(u);
            if (cat == "gold") goldPre = u;
            if (sym == "QQQUSDT") qqqPre = u;
        }

        var core30 = new List<TradeRec>();
        foreach (var pre in pres) core30.AddRange(RunV4Core(pre, 0.30));

        var baseFull = SimPortfolio(core30, 0.08, 2017, 2026);
        if ((int)baseFull["trades"] != 392 || Math.Abs((double)baseFull["retPct"] - 648.70) > 0.05 || Math.Abs((double)baseFull["maxDdPct"] - 12.49) > 0.05)
            throw new Exception("V4 BASE parity mismatch!");

        var cases = new List<Tuple<string, string, List<TradeRec>>>
        {
            Tuple.Create("V4_PURE_LONG",         "SOP_US_v4 纯多头+深熊空仓(基准)", core30),
            Tuple.Create("H1_GOLD_BRK_05_F8",    "深熊黄金20日突破(0.5%风险·8%合约费)", core30.Concat(RunGoldBearHedge(goldPre, true, 0.005, 0.08, 0.30)).ToList()),
            Tuple.Create("H1_GOLD_BRK_05_F0",    "深熊黄金20日突破(0.5%风险·0%现货)",   core30.Concat(RunGoldBearHedge(goldPre, true, 0.005, 0.00, 0.30)).ToList()),
            Tuple.Create("H1_GOLD_HOLD_05_F8",   "深熊黄金EMA50持有(0.5%风险·8%合约费)", core30.Concat(RunGoldBearHedge(goldPre, false, 0.005, 0.08, 0.30)).ToList()),
            Tuple.Create("H1_GOLD_HOLD_05_F0",   "深熊黄金EMA50持有(0.5%风险·0%现货)",   core30.Concat(RunGoldBearHedge(goldPre, false, 0.005, 0.00, 0.30)).ToList()),
            Tuple.Create("H2_SHORT_QQQ_C0",      "深熊QQQ反抽空(0.5%风险·0%费率)",      core30.Concat(RunShortBearHedge(qqqPre, false, 0.005, 0.00, 0.30)).ToList()),
            Tuple.Create("H2_SHORT_QQQ_CRED4",   "深熊QQQ反抽空(0.5%风险·收+4%息)",     core30.Concat(RunShortBearHedge(qqqPre, false, 0.005, 0.04, 0.30)).ToList()),
            Tuple.Create("H2_SHORT_QQQ_CRED8",   "深熊QQQ反抽空(0.5%风险·收+8%息)",     core30.Concat(RunShortBearHedge(qqqPre, false, 0.005, 0.08, 0.30)).ToList()),
            Tuple.Create("H2_SHORT_WEAK_CRED8",  "深熊弱RS科技反抽空(0.5%风险·收+8%息)", core30.Concat(pres.Where(p=>p.Cat=="tech_us").SelectMany(p=>RunShortBearHedge(p, true, 0.005, 0.08, 0.30))).ToList())
        };

        var outList = new List<Dictionary<string, object>>();
        foreach (var c in cases)
        {
            outList.Add(new Dictionary<string, object>
            {
                { "id", c.Item1 }, { "desc", c.Item2 },
                { "full8", SimPortfolio(c.Item3, 0.08, 2017, 2026) },
                { "is8",   SimPortfolio(c.Item3, 0.08, 2017, 2021) },
                { "oos8",  SimPortfolio(c.Item3, 0.08, 2022, 2026) }
            });
        }

        return jss.Serialize(new Dictionary<string, object>
        {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) },
            { "lookaheadViolations", LookaheadViolations },
            { "cases", outList }
        });
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies "System.Web.Extensions"
$jsonStr = [V4BearHedgeCert]::RunAll($DataRoot, $MetaPath)
[System.IO.File]::WriteAllText($OutJson, $jsonStr, (New-Object System.Text.UTF8Encoding($false)))

$obj = $jsonStr | ConvertFrom-Json
Write-Host ("LookaheadViolations: " + $obj.lookaheadViolations)
Write-Host "ID                    |  N (H) |  WR% |   PF | 10Y(8%) |   DD% |  Cal |  Shp | 2022年 |  IS(8%) | OOS(8%)/DD  | H净R"
foreach ($c in $obj.cases) {
    $f = $c.full8; $is = $c.is8; $oo = $c.oos8
    Write-Host ("{0,-21} | {1,3}({2,2}) | {3,4:F1} | {4,4:F2} | {5,6:F1}% | {6,5:F2} | {7,4:F2} | {8,4:F2} | {9,5:F1}% | {10,6:F1}% | {11,5:F1}%/{12,4:F1} | {13,5:F1}R" -f `
        $c.id, $f.trades, $f.hedgeTrades, $f.wr, $f.pf, $f.retPct, $f.maxDdPct, $f.calmar, $f.sharpe, $f.ret2022, $is.retPct, $oo.retPct, $oo.maxDdPct, $f.hedgeNetR)
}
