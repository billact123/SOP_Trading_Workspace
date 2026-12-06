# SOP_US_v4 美股财报日避雷护栏 — 10 年零未来函数严格认证实验
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_v4_earnings_cert.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir  = $PSScriptRoot
$DataRoot     = Join-Path $BacktestDir "data"
$MetaPath     = Join-Path $DataRoot "us_v2_expand\meta_37.json"
$EarningsPath = Join-Path $DataRoot "us_earnings_10y\earnings_28.json"
$OutJson      = Join-Path $BacktestDir "results_v4_earnings_cert.json"

if (-not (Test-Path -LiteralPath $MetaPath))     { throw "未找到元数据: $MetaPath" }
if (-not (Test-Path -LiteralPath $EarningsPath)) { throw "未找到财报日历: $EarningsPath" }

$csCode = @'
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;

public class V4EarningsCert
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

    public class EarningsEvent
    {
        public string FilingDate;
        public string Timing; // BMO or AMC
        public int GapIdx;
        public string GapDate;
    }

    public class GuardCfg
    {
        public string Id;
        public string Family;
        public string Desc;
        public double MinAtrPct = 0.025;
        // Entry blackout window [BlockMinD, BlockMaxD] on DaysToNextEarningsGap[entryIdx]
        public int BlockMinD = -1;
        public int BlockMaxD = -1;
        public bool BlockA = true;
        public bool BlockC = true;
        // Existing position pre-earnings exit at gapIdx - 1 open
        public bool ExitAllPre = false;
        public bool ExitThin1RPre = false;
        public bool ExitCPre = false;
    }

    public class TradeRec
    {
        public string Symbol, CnName, Cat, Eng, EntryDate, ExitDate;
        public int SigIdx, EntryIdx, ExitIdx, EntryYear, ExitYear;
        public long EntryMs, ExitMs;
        public double EntryPrice, ExitPrice, InitialSl, RiskDist, HoldDays;
        public double GrossR, FeeR, Rs63AtSig, AtrPctAtSig;
        public double RiskFrac = 0.01;
        // Earnings diagnostics
        public int DAtEntry = 9999;
        public bool CrossedEarnings = false;
        public string FirstGapDate = "";
        public double PreEarnFloatR = double.NaN;
        public bool ExitedPreEarn = false;

        public double NetR(double annualFunding)
        {
            double fundR = (annualFunding * (HoldDays / 365.0) * EntryPrice) / RiskDist;
            return GrossR - FeeR - fundR;
        }
    }

    public class UsPre
    {
        public string Symbol, CnName, Cat;
        public bool IsEquity;
        public List<Bar> Bars;
        public int N;
        public double[] Close, High, Low, Volume, Sma5, Ema20, Ema50, Ema100, Ema200, Atr14, Rsi2, Rsi7, Hh40, VolSma20, MyR63, SpyR63, AtrPct;
        public int[] Regime;
        public List<EarningsEvent> Earnings;
        public int[] DaysToNextGap;   // for each bar idx: min(gapIdx - idx) >= 0, else 9999
        public bool[] IsPreGapBar;    // true if idx + 1 is a gapIdx
        public int[] GapIndices;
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

    static List<TradeRec> RunV4WithGuard(UsPre pre, GuardCfg cfg, double gapSlipFrac)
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
                bool blocked = false;
                if (pre.IsEquity && cfg.BlockMinD >= 0)
                {
                    int d = pre.DaysToNextGap[i];
                    if (d >= cfg.BlockMinD && d <= cfg.BlockMaxD)
                    {
                        if ((pendEng == "A" && cfg.BlockA) || (pendEng == "C" && cfg.BlockC))
                            blocked = true;
                    }
                }
                if (!blocked)
                {
                    double sd = o - pendSl;
                    if (sd > 0 && sd >= 0.5 * pendAtr && sd <= 5.0 * pendAtr)
                    {
                        hasPos = true; posEng = pendEng; posSigIdx = pendSigIdx; posEb = i;
                        posEntry = o; posSl = pendSl; posInitSl = pendSl;
                        posTp = (pendEng == "B") ? (o + 2.5 * sd) : double.NaN;
                        peakFav = o; posRs = pendRs; posAtrPct = pendAtrPct; pendExit = false;
                    }
                }
                pendEntry = false;
            }

            if (hasPos && i > posEb)
            {
                bool cl = false; double exPx = double.NaN; bool exitedPre = false;

                // Pre-earnings exit at gapIdx - 1 open (strictly before BMO/AMC earnings release)
                if (!pendExit && pre.IsEquity && pre.IsPreGapBar[i])
                {
                    bool trig = false;
                    if (cfg.ExitAllPre) trig = true;
                    else if (cfg.ExitCPre && posEng == "C") trig = true;
                    else if (cfg.ExitThin1RPre)
                    {
                        double sdInit = posEntry - posInitSl;
                        double prevFloatR = (pre.Close[i - 1] - posEntry) / sdInit;
                        if (prevFloatR < 1.0) trig = true;
                    }
                    if (trig)
                    {
                        cl = true; exPx = o; hasPos = false; exitedPre = true;
                    }
                }

                if (!cl)
                {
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
                }

                if (cl)
                {
                    if (posEb != posSigIdx + 1 || i <= posEb || Math.Abs(posEntry - pre.Bars[posEb].Open) > 1e-9) LookaheadViolations++;
                    double sd = posEntry - posInitSl;
                    double hd = Math.Max(1.0, (b.OpenTime - pre.Bars[posEb].OpenTime) / 86400000.0);

                    bool crossed = false; string firstGap = ""; double preFloat = double.NaN;
                    if (pre.IsEquity && pre.GapIndices.Length > 0)
                    {
                        foreach (int gIdx in pre.GapIndices)
                        {
                            if (gIdx > posEb && gIdx <= i)
                            {
                                crossed = true;
                                firstGap = pre.Bars[gIdx].DateStr;
                                preFloat = (pre.Close[gIdx - 1] - posEntry) / sd;
                                break;
                            }
                        }
                    }

                    trades.Add(new TradeRec
                    {
                        Symbol = pre.Symbol, CnName = pre.CnName, Cat = pre.Cat, Eng = posEng,
                        SigIdx = posSigIdx, EntryIdx = posEb, ExitIdx = i,
                        EntryMs = pre.Bars[posEb].OpenTime, ExitMs = b.OpenTime,
                        EntryDate = pre.Bars[posEb].DateStr, ExitDate = b.DateStr,
                        EntryYear = pre.Bars[posEb].Year, ExitYear = b.Year,
                        EntryPrice = posEntry, ExitPrice = exPx, InitialSl = posInitSl, RiskDist = sd, HoldDays = hd,
                        GrossR = (exPx - posEntry) / sd, FeeR = (FEE_RT * posEntry) / sd,
                        Rs63AtSig = posRs, AtrPctAtSig = posAtrPct, RiskFrac = 0.01,
                        DAtEntry = pre.IsEquity ? pre.DaysToNextGap[posEb] : 9999,
                        CrossedEarnings = crossed, FirstGapDate = firstGap, PreEarnFloatR = preFloat,
                        ExitedPreEarn = exitedPre
                    });
                }
            }

            bool indOk = !double.IsNaN(pre.Ema200[i]) && !double.IsNaN(pre.Atr14[i]) && pre.Atr14[i] > 0
                         && !double.IsNaN(pre.Hh40[i]) && !double.IsNaN(pre.Rsi2[i]) && !double.IsNaN(pre.Sma5[i]);
            if (indOk && pre.AtrPct[i] >= cfg.MinAtrPct)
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

    static Tuple<Dictionary<string, object>, List<TradeRec>> SimPortfolio(List<TradeRec> allTrades, double funding, int minYear, int maxYear)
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
        var takenList = new List<TradeRec>();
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
                    active.Add(tr); taken++; takenList.Add(tr);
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
        var summary = new Dictionary<string, object>
        {
            { "trades", taken },
            { "wr", taken > 0 ? Math.Round((double)wins / taken * 100.0, 1) : 0.0 },
            { "pf", Math.Round(gl > 0 ? gw / gl : 99.9, 2) },
            { "retPct", Math.Round(retPct, 2) }, { "cagrPct", Math.Round(cagr, 1) },
            { "maxDdPct", Math.Round(maxDd, 2) }, { "calmar", Math.Round(calmar, 2) },
            { "sharpe", Math.Round(sharpe, 2) }, { "posYears", posY },
            { "ret2022", yrRet.ContainsKey("2022") ? yrRet["2022"] : 0.0 },
            { "yearlyRet", yrRet }
        };
        return Tuple.Create(summary, takenList);
    }

    static Dictionary<string, object> BucketStats(string label, List<TradeRec> list, double funding)
    {
        int n = list.Count;
        if (n == 0)
            return new Dictionary<string, object> { { "bucket", label }, { "n", 0 }, { "wr", 0.0 }, { "pf", 0.0 }, { "avgR", 0.0 }, { "sumR", 0.0 }, { "minR", 0.0 } };
        int w = 0; double gp = 0, gl = 0, sum = 0, minR = double.MaxValue;
        foreach (var t in list)
        {
            double r = t.NetR(funding);
            sum += r;
            if (r < minR) minR = r;
            if (r > 0) { w++; gp += r; } else gl += -r;
        }
        return new Dictionary<string, object>
        {
            { "bucket", label }, { "n", n },
            { "wr", Math.Round((double)w / n * 100.0, 1) },
            { "pf", Math.Round(gl > 0 ? gp / gl : 99.9, 2) },
            { "avgR", Math.Round(sum / n, 3) },
            { "sumR", Math.Round(sum, 2) },
            { "minR", Math.Round(minR, 2) }
        };
    }

    public static string RunAll(string dataRoot, string metaPath, string earningsPath)
    {
        var jss = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        var meta = jss.Deserialize<Dictionary<string, object>>(File.ReadAllText(metaPath));
        var earnDoc = jss.Deserialize<Dictionary<string, object>>(File.ReadAllText(earningsPath));

        var earnMap = new Dictionary<string, List<Tuple<string, string>>>();
        foreach (Dictionary<string, object> item in (IEnumerable)earnDoc["items"])
        {
            string sym = (string)item["symbol"];
            var evs = new List<Tuple<string, string>>();
            foreach (Dictionary<string, object> ev in (IEnumerable)item["events"])
                evs.Add(Tuple.Create((string)ev["filingDate"], (string)ev["timing"]));
            earnMap[sym] = evs;
        }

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

            bool isEq = (cat == "tech_us" || cat == "nontech_us");
            var evList = new List<EarningsEvent>();
            var gapSet = new SortedSet<int>();
            if (isEq && earnMap.ContainsKey(sym))
            {
                foreach (var kv in earnMap[sym])
                {
                    string fd = kv.Item1, tm = kv.Item2;
                    int gIdx = -1;
                    for (int k = 0; k < n; k++)
                    {
                        int cmp = string.CompareOrdinal(bars[k].DateStr, fd);
                        if ((tm == "AMC" && cmp > 0) || (tm != "AMC" && cmp >= 0))
                        {
                            gIdx = k; break;
                        }
                    }
                    if (gIdx >= 1 && gIdx < n)
                    {
                        evList.Add(new EarningsEvent { FilingDate = fd, Timing = tm, GapIdx = gIdx, GapDate = bars[gIdx].DateStr });
                        gapSet.Add(gIdx);
                    }
                }
            }
            var gapArr = gapSet.ToArray();
            var dNext = new int[n];
            var isPre = new bool[n];
            int gp = 0;
            for (int i = 0; i < n; i++)
            {
                while (gp < gapArr.Length && gapArr[gp] < i) gp++;
                dNext[i] = (gp < gapArr.Length) ? (gapArr[gp] - i) : 9999;
                isPre[i] = gapSet.Contains(i + 1);
            }

            pres.Add(new UsPre
            {
                Symbol = sym, CnName = cn, Cat = cat, IsEquity = isEq, Bars = bars, N = n,
                Close = cl, High = hi, Low = lo, Volume = vl,
                Sma5 = CalcSma(cl, 5), Ema20 = CalcEma(cl, 20), Ema50 = CalcEma(cl, 50),
                Ema100 = CalcEma(cl, 100), Ema200 = CalcEma(cl, 200),
                Atr14 = atr, Rsi2 = CalcRsi(cl, 2), Rsi7 = CalcRsi(cl, 7),
                Hh40 = CalcHighestPrev(hi, 40), VolSma20 = CalcSma(vl, 20),
                MyR63 = myR63, SpyR63 = AlignByDate(bars, spyBars, sR63), AtrPct = atrPct, Regime = regI,
                Earnings = evList, DaysToNextGap = dNext, IsPreGapBar = isPre, GapIndices = gapArr
            });
        }

        // 1) Baseline parity assertion
        var baseCfg = new GuardCfg { Id = "E_BASE", Family = "基准", Desc = "SOP_US_v4 原版基准(无财报护栏)" };
        var baseTr30 = pres.SelectMany(p => RunV4WithGuard(p, baseCfg, 0.30)).ToList();
        var baseTr100 = pres.SelectMany(p => RunV4WithGuard(p, baseCfg, 1.00)).ToList();
        var baseSim30 = SimPortfolio(baseTr30, 0.08, 2017, 2026);
        var baseSim100 = SimPortfolio(baseTr100, 0.08, 2017, 2026);
        var bf = baseSim30.Item1;
        if ((int)bf["trades"] != 392 || Math.Abs((double)bf["retPct"] - 648.70) > 0.05 || Math.Abs((double)bf["maxDdPct"] - 12.49) > 0.05)
            throw new Exception("V4 BASE parity mismatch! Got trades=" + bf["trades"] + " ret=" + bf["retPct"] + " dd=" + bf["maxDdPct"]);

        // 2) Forensics on 392 taken trades
        var taken30 = baseSim30.Item2;
        var taken100 = baseSim100.Item2;
        var buckets30 = new List<Dictionary<string, object>>
        {
            BucketStats("d=0(开盘直撞财报)",   taken30.Where(t => t.Cat != "etf_pos" && t.DAtEntry == 0).ToList(), 0.08),
            BucketStats("d=1(持仓过夜撞财报)", taken30.Where(t => t.Cat != "etf_pos" && t.DAtEntry == 1).ToList(), 0.08),
            BucketStats("d=2..3(2-3日后财报)", taken30.Where(t => t.Cat != "etf_pos" && t.DAtEntry >= 2 && t.DAtEntry <= 3).ToList(), 0.08),
            BucketStats("d=4..5(4-5日后财报)", taken30.Where(t => t.Cat != "etf_pos" && t.DAtEntry >= 4 && t.DAtEntry <= 5).ToList(), 0.08),
            BucketStats("d=6..10(6-10日后)",   taken30.Where(t => t.Cat != "etf_pos" && t.DAtEntry >= 6 && t.DAtEntry <= 10).ToList(), 0.08),
            BucketStats("d>10(正股安全区)",    taken30.Where(t => t.Cat != "etf_pos" && t.DAtEntry > 10).ToList(), 0.08),
            BucketStats("ETF(无财报)",         taken30.Where(t => t.Cat == "etf_pos").ToList(), 0.08),
            BucketStats("引擎A且d<=5",         taken30.Where(t => t.Cat != "etf_pos" && t.Eng == "A" && t.DAtEntry <= 5).ToList(), 0.08),
            BucketStats("引擎C且d<=5",         taken30.Where(t => t.Cat != "etf_pos" && t.Eng == "C" && t.DAtEntry <= 5).ToList(), 0.08)
        };
        var buckets100 = new List<Dictionary<string, object>>
        {
            BucketStats("d=0(开盘直撞财报)",   taken100.Where(t => t.Cat != "etf_pos" && t.DAtEntry == 0).ToList(), 0.08),
            BucketStats("d=1(持仓过夜撞财报)", taken100.Where(t => t.Cat != "etf_pos" && t.DAtEntry == 1).ToList(), 0.08),
            BucketStats("d=2..3(2-3日后财报)", taken100.Where(t => t.Cat != "etf_pos" && t.DAtEntry >= 2 && t.DAtEntry <= 3).ToList(), 0.08),
            BucketStats("d=4..5(4-5日后财报)", taken100.Where(t => t.Cat != "etf_pos" && t.DAtEntry >= 4 && t.DAtEntry <= 5).ToList(), 0.08),
            BucketStats("d>10(正股安全区)",    taken100.Where(t => t.Cat != "etf_pos" && t.DAtEntry > 10).ToList(), 0.08)
        };
        var cross30 = new List<Dictionary<string, object>>
        {
            BucketStats("持仓穿越财报(全部)",     taken30.Where(t => t.CrossedEarnings).ToList(), 0.08),
            BucketStats("穿越前浮盈<0R(浮亏)",    taken30.Where(t => t.CrossedEarnings && t.PreEarnFloatR < 0.0).ToList(), 0.08),
            BucketStats("穿越前浮盈0..+1R(薄垫)", taken30.Where(t => t.CrossedEarnings && t.PreEarnFloatR >= 0.0 && t.PreEarnFloatR < 1.0).ToList(), 0.08),
            BucketStats("穿越前浮盈>=+1R(厚垫)",  taken30.Where(t => t.CrossedEarnings && t.PreEarnFloatR >= 1.0).ToList(), 0.08),
            BucketStats("穿越财报-引擎A",         taken30.Where(t => t.CrossedEarnings && t.Eng == "A").ToList(), 0.08),
            BucketStats("穿越财报-引擎C",         taken30.Where(t => t.CrossedEarnings && t.Eng == "C").ToList(), 0.08)
        };

        var worstEarn = taken30
            .Where(t => t.CrossedEarnings || t.DAtEntry <= 5)
            .OrderBy(t => t.NetR(0.08))
            .Take(10)
            .Select(t => new Dictionary<string, object>
            {
                { "symbol", t.Symbol }, { "cnName", t.CnName }, { "eng", t.Eng },
                { "entryDate", t.EntryDate }, { "gapDate", t.FirstGapDate }, { "exitDate", t.ExitDate },
                { "dAtEntry", t.DAtEntry }, { "crossed", t.CrossedEarnings },
                { "netR30", Math.Round(t.NetR(0.08), 2) }
            }).ToList();

        // 3) Guardrail ablation matrix (15 cases)
        var cfgs = new List<GuardCfg>
        {
            baseCfg,
            new GuardCfg { Id = "E_NO_D0",          Family = "A族-开仓静默", Desc = "仅禁d=0(开盘直撞财报)",       BlockMinD = 0, BlockMaxD = 0 },
            new GuardCfg { Id = "E_NO_0_1",         Family = "A族-开仓静默", Desc = "禁d∈[0,1](财报前1日+当日)",   BlockMinD = 0, BlockMaxD = 1 },
            new GuardCfg { Id = "E_NO_0_2",         Family = "A族-开仓静默", Desc = "禁d∈[0,2](财报前2日)",        BlockMinD = 0, BlockMaxD = 2 },
            new GuardCfg { Id = "E_NO_0_3",         Family = "A族-开仓静默", Desc = "禁d∈[0,3](财报前3日)",        BlockMinD = 0, BlockMaxD = 3 },
            new GuardCfg { Id = "E_NO_0_5",         Family = "A族-开仓静默", Desc = "禁d∈[0,5](财报前1周)",        BlockMinD = 0, BlockMaxD = 5 },
            new GuardCfg { Id = "E_NO_0_10",        Family = "A族-开仓静默", Desc = "禁d∈[0,10](财报前2周)",       BlockMinD = 0, BlockMaxD = 10 },
            new GuardCfg { Id = "E_NO_1_3_ALLOW_D0",Family = "A族-开仓静默", Desc = "禁d∈[1,3]但允许d=0",          BlockMinD = 1, BlockMaxD = 3 },
            new GuardCfg { Id = "E_A_ONLY_0_3",     Family = "B族-分引擎",   Desc = "仅引擎A禁d∈[0,3]",            BlockMinD = 0, BlockMaxD = 3, BlockA = true,  BlockC = false },
            new GuardCfg { Id = "E_A_ONLY_0_5",     Family = "B族-分引擎",   Desc = "仅引擎A禁d∈[0,5]",            BlockMinD = 0, BlockMaxD = 5, BlockA = true,  BlockC = false },
            new GuardCfg { Id = "E_C_ONLY_0_3",     Family = "B族-分引擎",   Desc = "仅引擎C禁d∈[0,3]",            BlockMinD = 0, BlockMaxD = 3, BlockA = false, BlockC = true },
            new GuardCfg { Id = "E_C_ONLY_0_5",     Family = "B族-分引擎",   Desc = "仅引擎C禁d∈[0,5]",            BlockMinD = 0, BlockMaxD = 5, BlockA = false, BlockC = true },
            new GuardCfg { Id = "M_EXIT_ALL_PRE",   Family = "C族-持仓管理", Desc = "财报前1日开盘全平正股",       ExitAllPre = true },
            new GuardCfg { Id = "M_EXIT_THIN_1R_PRE",Family = "C族-持仓管理",Desc = "财报前1日平浮盈<1R正股",      ExitThin1RPre = true },
            new GuardCfg { Id = "M_EXIT_C_PRE",     Family = "C族-持仓管理", Desc = "财报前1日仅平引擎C",          ExitCPre = true }
        };

        var blocks = new[] { Tuple.Create("17-18", 2017, 2018), Tuple.Create("19-20", 2019, 2020), Tuple.Create("21-22", 2021, 2022), Tuple.Create("23-24", 2023, 2024), Tuple.Create("25-26", 2025, 2026) };
        var caseResults = new List<Dictionary<string, object>>();

        foreach (var cfg in cfgs)
        {
            var tr30 = pres.SelectMany(p => RunV4WithGuard(p, cfg, 0.30)).ToList();
            var tr100 = pres.SelectMany(p => RunV4WithGuard(p, cfg, 1.00)).ToList();
            var bMap = new Dictionary<string, object>();
            foreach (var bk in blocks) bMap[bk.Item1] = SimPortfolio(tr30, 0.08, bk.Item2, bk.Item3).Item1;

            caseResults.Add(new Dictionary<string, object>
            {
                { "id", cfg.Id }, { "family", cfg.Family }, { "desc", cfg.Desc },
                { "full8",  SimPortfolio(tr30, 0.08, 2017, 2026).Item1 },
                { "is8",    SimPortfolio(tr30, 0.08, 2017, 2021).Item1 },
                { "oos8",   SimPortfolio(tr30, 0.08, 2022, 2026).Item1 },
                { "s30_f0", SimPortfolio(tr30, 0.00, 2017, 2026).Item1 },
                { "s30_f15",SimPortfolio(tr30, 0.15, 2017, 2026).Item1 },
                { "s100_f0", SimPortfolio(tr100, 0.00, 2017, 2026).Item1 },
                { "s100_f8", SimPortfolio(tr100, 0.08, 2017, 2026).Item1 },
                { "s100_f15",SimPortfolio(tr100, 0.15, 2017, 2026).Item1 },
                { "blocks2y", bMap }
            });
        }

        // 4) Cross-pool ATR >= 2.0% generalization
        var crossPoolIds = new[] { "E_BASE", "E_NO_D0", "E_NO_0_1", "E_NO_0_3", "E_NO_0_5", "E_C_ONLY_0_3", "M_EXIT_THIN_1R_PRE", "M_EXIT_C_PRE" };
        var crossPoolRes = new List<Dictionary<string, object>>();
        foreach (string cid in crossPoolIds)
        {
            var src = cfgs.First(c => c.Id == cid);
            var c20 = new GuardCfg
            {
                Id = src.Id + "_ATR20", Family = "跨池ATR>=2.0%", Desc = src.Desc, MinAtrPct = 0.020,
                BlockMinD = src.BlockMinD, BlockMaxD = src.BlockMaxD, BlockA = src.BlockA, BlockC = src.BlockC,
                ExitAllPre = src.ExitAllPre, ExitThin1RPre = src.ExitThin1RPre, ExitCPre = src.ExitCPre
            };
            var tr = pres.SelectMany(p => RunV4WithGuard(p, c20, 0.30)).ToList();
            crossPoolRes.Add(new Dictionary<string, object>
            {
                { "id", c20.Id }, { "desc", c20.Desc },
                { "full8", SimPortfolio(tr, 0.08, 2017, 2026).Item1 },
                { "is8",   SimPortfolio(tr, 0.08, 2017, 2021).Item1 },
                { "oos8",  SimPortfolio(tr, 0.08, 2022, 2026).Item1 }
            });
        }

        return jss.Serialize(new Dictionary<string, object>
        {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) },
            { "lookaheadViolations", LookaheadViolations },
            { "forensics", new Dictionary<string, object> {
                { "entryBuckets30", buckets30 }, { "entryBuckets100", buckets100 },
                { "crossingBuckets30", cross30 }, { "worstEarningsTrades", worstEarn }
            }},
            { "cases", caseResults },
            { "crossPoolAtr20", crossPoolRes }
        });
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies "System.Web.Extensions"
$jsonStr = [V4EarningsCert]::RunAll($DataRoot, $MetaPath, $EarningsPath)
[System.IO.File]::WriteAllText($OutJson, $jsonStr, (New-Object System.Text.UTF8Encoding($false)))

$obj = $jsonStr | ConvertFrom-Json
Write-Host ("LookaheadViolations: " + $obj.lookaheadViolations)
Write-Host ""
Write-Host "=== 第一部分：基准 392 笔交易开仓撞财报分桶 (30%滑点 / 8%费率) ==="
foreach ($b in $obj.forensics.entryBuckets30) {
    Write-Host ("{0,-20} | N={1,3} | WR={2,5:F1}% | PF={3,4:F2} | AvgR={4,6:F3} | SumR={5,7:F2} | MinR={6,6:F2}" -f `
        $b.bucket, $b.n, $b.wr, $b.pf, $b.avgR, $b.sumR, $b.minR)
}
Write-Host ""
Write-Host "=== 第二部分：15 组财报护栏消融矩阵 (8%费率 / 30%滑点 vs 100%保守滑点) ==="
Write-Host "ID                 |   N |  WR% |   PF | 10Y30%  |   DD% |  Cal |  Shp |  IS(8%) | OOS(8%)/DD  | 10Y100%"
foreach ($c in $obj.cases) {
    $f = $c.full8; $is = $c.is8; $oo = $c.oos8; $s100 = $c.s100_f8
    Write-Host ("{0,-18} | {1,3} | {2,4:F1} | {3,4:F2} | {4,6:F1}% | {5,5:F2} | {6,4:F2} | {7,4:F2} | {8,6:F1}% | {9,5:F1}%/{10,4:F1} | {11,6:F1}%" -f `
        $c.id, $f.trades, $f.wr, $f.pf, $f.retPct, $f.maxDdPct, $f.calmar, $f.sharpe, $is.retPct, $oo.retPct, $oo.maxDdPct, $s100.retPct)
}
