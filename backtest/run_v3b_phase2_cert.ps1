# SOP_US_v3B 全面优化与逐项认证实验室 — 阶段 2（参数高原 + 公平扩槽 + 逐级组合 + 3×3压测 + 2年切块稳健性）
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_v3b_phase2_cert.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataRoot    = Join-Path $BacktestDir "data"
$MetaPath    = Join-Path $DataRoot "us_v2_expand\meta_37.json"
$OutJson     = Join-Path $BacktestDir "results_v3b_phase2_cert.json"

if (-not (Test-Path $MetaPath)) { throw "未找到元数据: $MetaPath" }

$csCode = @'
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;

public class V3bPhase2Cert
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
        public string Id = "C0_BASE";
        public string Group = "";
        public string Desc = "";
        public double MinAtrPct = 0.025;
        public double MinSdAtr = 0.0;
        public bool EnableC = true;
        public double CRsi2Thr = 5.0;
        public double ASlAtr = 2.0;
        public double ATrailAtr = 3.5;
        public double AVolMult = 0.0;
        public double Reg1MinRs = -999.0;
        public int MaxTotalSlots = 8;
        public int CapA = 4;
        public int CapB = 2;
        public int CapC = 2;
    }

    public class TradeRec
    {
        public string Symbol, CnName, Cat, Eng, EntryDate, ExitDate;
        public int SigIdx, EntryIdx, ExitIdx, EntryYear, ExitYear;
        public long EntryMs, ExitMs;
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
        bool engCOn = cfg.EnableC;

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
                bool sdOk = (sd > 0) && (sd <= 5.0 * pendAtr) && (cfg.MinSdAtr <= 0.0 || sd >= cfg.MinSdAtr * pendAtr);
                if (sdOk)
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
                    if (o <= posSl || l <= posSl)
                    {
                        exPx = (o <= posSl) ? (posSl - gapSlipFrac * (posSl - o)) : posSl;
                        cl = true; hasPos = false;
                    }
                    else if (!double.IsNaN(pre.Atr14[i]))
                    {
                        if (h > peakFav) peakFav = h;
                        double cnd = peakFav - cfg.ATrailAtr * pre.Atr14[i];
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
                }
                else if (posEng == "C")
                {
                    if (o <= posSl || l <= posSl)
                    {
                        exPx = (o <= posSl) ? (posSl - gapSlipFrac * (posSl - o)) : posSl;
                        cl = true; hasPos = false;
                    }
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

            bool indOk = !double.IsNaN(pre.Ema200[i]) && !double.IsNaN(pre.Atr14[i]) && pre.Atr14[i] > 0
                         && !double.IsNaN(pre.Hh40[i]) && !double.IsNaN(pre.Rsi2[i]) && !double.IsNaN(pre.Sma5[i]);
            if (indOk && pre.AtrPct[i] >= cfg.MinAtrPct)
            {
                int reg = pre.Regime[i];
                bool passA = (reg >= 1);
                bool passBC = (reg == 2);
                double myR = pre.MyR63[i], spR = pre.SpyR63[i];
                bool rsOk = double.IsNaN(spR) || (!double.IsNaN(myR) && myR >= spR);
                double rsVal = (!double.IsNaN(myR) && !double.IsNaN(spR)) ? (myR - spR) : 0.0;

                bool volMultOkA = (cfg.AVolMult <= 0.0) || (!double.IsNaN(pre.VolSma20[i]) && pre.VolSma20[i] > 0 && b.Volume >= cfg.AVolMult * pre.VolSma20[i]);
                bool reg1RsOkA = (reg != 1) || (cfg.Reg1MinRs < -100.0) || (rsVal >= cfg.Reg1MinRs);

                bool rawA = engAOn && passA && rsOk && reg1RsOkA && (c > pre.Hh40[i]) && (c > pre.Ema100[i]) && (c > o) && volMultOkA;
                bool trdB = (c > pre.Ema200[i]) && (pre.Ema20[i] > pre.Ema50[i]) && (pre.Ema50[i] > pre.Ema200[i]);
                bool tchB = (i >= 1) && ((l <= pre.Ema20[i]) || (pre.Bars[i - 1].Low <= pre.Ema20[i - 1]) ||
                            (!double.IsNaN(pre.Rsi7[i]) && !double.IsNaN(pre.Rsi7[i - 1]) && Math.Min(pre.Rsi7[i], pre.Rsi7[i - 1]) <= 40.0));
                bool rawB = engBOn && passBC && trdB && tchB && (c > pre.Ema20[i]) && (c > o);
                bool rawC = engCOn && passBC && (c > pre.Ema200[i]) && (pre.Rsi2[i] <= cfg.CRsi2Thr);

                if (!hasPos && (i - lastSig >= 3))
                {
                    if (rawA) { lastSig = i; pendEntry = true; pendEng = "A"; pendSigIdx = i; pendSl = c - cfg.ASlAtr * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i]; }
                    else if (rawB) { lastSig = i; pendEntry = true; pendEng = "B"; pendSigIdx = i; pendSl = c - 2.0 * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i]; }
                    else if (rawC) { lastSig = i; pendEntry = true; pendEng = "C"; pendSigIdx = i; pendSl = c - 3.0 * pre.Atr14[i]; pendAtr = pre.Atr14[i]; pendRs = rsVal; pendAtrPct = pre.AtrPct[i]; }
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
                    double pnl = eq * 0.01 * r;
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
                    if (busy || active.Count >= cfg.MaxTotalSlots) continue;
                    if (tr.Eng == "A" && cA >= cfg.CapA) continue;
                    if (tr.Eng == "B" && cB >= cfg.CapB) continue;
                    if (tr.Eng == "C" && (cfg.CapC == 0 || cC >= cfg.CapC)) continue;
                    active.Add(tr); takenList.Add(tr); taken++;
                }
                double totLev = 0.0;
                foreach (var a in active) totLev += 0.01 / (a.RiskDist / a.EntryPrice);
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
        int totalActiveBars = 0, zeroVolBars = 0;
        var zeroVolSyms = new List<string>();
        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"], cn = (string)it["cnName"], cat = (string)it["cat"];
            string p = Path.Combine(dataRoot, Path.Combine((string)it["dir"], (string)it["csv"]));
            var bars = LoadCsv(p); int n = bars.Count;
            if (cat != "etf_inv" && cat != "gold")
            {
                int zv = bars.Count(b => double.IsNaN(b.Volume) || b.Volume <= 0);
                totalActiveBars += n; zeroVolBars += zv;
                if (zv > 0) zeroVolSyms.Add(sym + "(" + zv + ")");
            }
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
                MyR63 = myR63, SpyR63 = AlignByDate(bars, spyBars, sR63),
                AtrPct = atrPct, Regime = regI
            });
        }

        // Section A: Parameter Plateaus & Fair Slot Checks (all with MinSdAtr = 0.5)
        var secA = new List<ExpCfg>
        {
            // A1: Volume plateau
            new ExpCfg { Id = "A1_VOL_00", Group = "A1_放量高原", Desc = "无放量过滤(SD05基线)", MinSdAtr = 0.5, AVolMult = 0.0 },
            new ExpCfg { Id = "A1_VOL_10", Group = "A1_放量高原", Desc = "突破量≥1.0×20日均量", MinSdAtr = 0.5, AVolMult = 1.0 },
            new ExpCfg { Id = "A1_VOL_11", Group = "A1_放量高原", Desc = "突破量≥1.1×20日均量", MinSdAtr = 0.5, AVolMult = 1.1 },
            new ExpCfg { Id = "A1_VOL_12", Group = "A1_放量高原", Desc = "突破量≥1.2×20日均量", MinSdAtr = 0.5, AVolMult = 1.2 },
            new ExpCfg { Id = "A1_VOL_13", Group = "A1_放量高原", Desc = "突破量≥1.3×20日均量", MinSdAtr = 0.5, AVolMult = 1.3 },
            new ExpCfg { Id = "A1_VOL_15", Group = "A1_放量高原", Desc = "突破量≥1.5×20日均量", MinSdAtr = 0.5, AVolMult = 1.5 },

            // A2: Trail plateau
            new ExpCfg { Id = "A2_TR_300", Group = "A2_追踪高原", Desc = "引擎A追踪3.00×ATR", MinSdAtr = 0.5, ATrailAtr = 3.00 },
            new ExpCfg { Id = "A2_TR_325", Group = "A2_追踪高原", Desc = "引擎A追踪3.25×ATR", MinSdAtr = 0.5, ATrailAtr = 3.25 },
            new ExpCfg { Id = "A2_TR_350", Group = "A2_追踪高原", Desc = "引擎A追踪3.50×ATR(默认)", MinSdAtr = 0.5, ATrailAtr = 3.50 },
            new ExpCfg { Id = "A2_TR_375", Group = "A2_追踪高原", Desc = "引擎A追踪3.75×ATR", MinSdAtr = 0.5, ATrailAtr = 3.75 },
            new ExpCfg { Id = "A2_TR_400", Group = "A2_追踪高原", Desc = "引擎A追踪4.00×ATR", MinSdAtr = 0.5, ATrailAtr = 4.00 },
            new ExpCfg { Id = "A2_TR_425", Group = "A2_追踪高原", Desc = "引擎A追踪4.25×ATR", MinSdAtr = 0.5, ATrailAtr = 4.25 },
            new ExpCfg { Id = "A2_TR_450", Group = "A2_追踪高原", Desc = "引擎A追踪4.50×ATR", MinSdAtr = 0.5, ATrailAtr = 4.50 },

            // A3: Reg1 RS plateau
            new ExpCfg { Id = "A3_RS_00", Group = "A3_早警RS高原", Desc = "早警RS超额≥0%(默认)", MinSdAtr = 0.5, Reg1MinRs = 0.00 },
            new ExpCfg { Id = "A3_RS_05", Group = "A3_早警RS高原", Desc = "早警RS超额≥5%", MinSdAtr = 0.5, Reg1MinRs = 0.05 },
            new ExpCfg { Id = "A3_RS_10", Group = "A3_早警RS高原", Desc = "早警RS超额≥10%", MinSdAtr = 0.5, Reg1MinRs = 0.10 },
            new ExpCfg { Id = "A3_RS_15", Group = "A3_早警RS高原", Desc = "早警RS超额≥15%", MinSdAtr = 0.5, Reg1MinRs = 0.15 },
            new ExpCfg { Id = "A3_RS_20", Group = "A3_早警RS高原", Desc = "早警RS超额≥20%", MinSdAtr = 0.5, Reg1MinRs = 0.20 },
            new ExpCfg { Id = "A3_RS_25", Group = "A3_早警RS高原", Desc = "早警RS超额≥25%", MinSdAtr = 0.5, Reg1MinRs = 0.25 },

            // A4: Engine C RSI2 plateau
            new ExpCfg { Id = "A4_C_OFF",  Group = "A4_引擎C高原", Desc = "关闭引擎C(A4+B2)", MinSdAtr = 0.5, EnableC = false, CapC = 0, MaxTotalSlots = 6 },
            new ExpCfg { Id = "A4_C_RSI2", Group = "A4_引擎C高原", Desc = "引擎C_RSI(2)≤2", MinSdAtr = 0.5, CRsi2Thr = 2.0 },
            new ExpCfg { Id = "A4_C_RSI3", Group = "A4_引擎C高原", Desc = "引擎C_RSI(2)≤3", MinSdAtr = 0.5, CRsi2Thr = 3.0 },
            new ExpCfg { Id = "A4_C_RSI4", Group = "A4_引擎C高原", Desc = "引擎C_RSI(2)≤4", MinSdAtr = 0.5, CRsi2Thr = 4.0 },
            new ExpCfg { Id = "A4_C_RSI5", Group = "A4_引擎C高原", Desc = "引擎C_RSI(2)≤5(默认)", MinSdAtr = 0.5, CRsi2Thr = 5.0 },

            // A5: Engine A initial SL plateau
            new ExpCfg { Id = "A5_SL_16", Group = "A5_初始止损高原", Desc = "A初始止损1.6×ATR", MinSdAtr = 0.5, ASlAtr = 1.6 },
            new ExpCfg { Id = "A5_SL_18", Group = "A5_初始止损高原", Desc = "A初始止损1.8×ATR", MinSdAtr = 0.5, ASlAtr = 1.8 },
            new ExpCfg { Id = "A5_SL_19", Group = "A5_初始止损高原", Desc = "A初始止损1.9×ATR", MinSdAtr = 0.5, ASlAtr = 1.9 },
            new ExpCfg { Id = "A5_SL_20", Group = "A5_初始止损高原", Desc = "A初始止损2.0×ATR(默认)", MinSdAtr = 0.5, ASlAtr = 2.0 },
            new ExpCfg { Id = "A5_SL_22", Group = "A5_初始止损高原", Desc = "A初始止损2.2×ATR", MinSdAtr = 0.5, ASlAtr = 2.2 },

            // A6: Fair slot re-check WITH MinSdAtr=0.5
            new ExpCfg { Id = "A6_A4B2C2",   Group = "A6_公平扩槽复核", Desc = "A4+B2+C2(总8·SD05)", MinSdAtr = 0.5, CapA = 4, CapB = 2, CapC = 2, MaxTotalSlots = 8 },
            new ExpCfg { Id = "A6_A5B2C2",   Group = "A6_公平扩槽复核", Desc = "A5+B2+C2(总8·SD05)", MinSdAtr = 0.5, CapA = 5, CapB = 2, CapC = 2, MaxTotalSlots = 8 },
            new ExpCfg { Id = "A6_A6B2C2",   Group = "A6_公平扩槽复核", Desc = "A6+B2+C2(总8·SD05)", MinSdAtr = 0.5, CapA = 6, CapB = 2, CapC = 2, MaxTotalSlots = 8 },
            new ExpCfg { Id = "A6_A5B2_NOC", Group = "A6_公平扩槽复核", Desc = "纯A5+B2无C(总7·SD05)", MinSdAtr = 0.5, EnableC = false, CapA = 5, CapB = 2, CapC = 0, MaxTotalSlots = 7 },
            new ExpCfg { Id = "A6_A6B2_NOC", Group = "A6_公平扩槽复核", Desc = "纯A6+B2无C(总8·SD05)", MinSdAtr = 0.5, EnableC = false, CapA = 6, CapB = 2, CapC = 0, MaxTotalSlots = 8 }
        };

        // Section B: Progressive Additive Combinations + Cross-pool VOL20 check
        var secB = new List<ExpCfg>
        {
            new ExpCfg { Id = "C0_BASE",           Group = "B_逐级组合", Desc = "原版V3B基准(ATR≥2.5%)" },
            new ExpCfg { Id = "C1_SD05",           Group = "B_逐级组合", Desc = "+开盘止损距下限0.5ATR", MinSdAtr = 0.5 },
            new ExpCfg { Id = "C2_PLUS_REG1RS15",  Group = "B_逐级组合", Desc = "+早警RS超额≥15%", MinSdAtr = 0.5, Reg1MinRs = 0.15 },
            new ExpCfg { Id = "C3_PLUS_VOL12",     Group = "B_逐级组合", Desc = "+突破放量≥1.2×均量", MinSdAtr = 0.5, Reg1MinRs = 0.15, AVolMult = 1.2 },
            new ExpCfg { Id = "C4_PLUS_CRSI3",     Group = "B_逐级组合", Desc = "+引擎C收紧RSI(2)≤3", MinSdAtr = 0.5, Reg1MinRs = 0.15, AVolMult = 1.2, CRsi2Thr = 3.0 },
            new ExpCfg { Id = "C4_ALT_NOC",        Group = "B_逐级组合", Desc = "C3+关闭引擎C(纯A4B2)", MinSdAtr = 0.5, Reg1MinRs = 0.15, AVolMult = 1.2, EnableC = false, CapC = 0, MaxTotalSlots = 6 },
            new ExpCfg { Id = "C5_PLUS_TRAIL40",   Group = "B_逐级组合", Desc = "C4+追踪4.0×ATR(全核旗舰)", MinSdAtr = 0.5, Reg1MinRs = 0.15, AVolMult = 1.2, CRsi2Thr = 3.0, ATrailAtr = 4.0 },
            new ExpCfg { Id = "C5_ALT_TRAIL375",   Group = "B_逐级组合", Desc = "C4+追踪3.75×ATR(高原中点)", MinSdAtr = 0.5, Reg1MinRs = 0.15, AVolMult = 1.2, CRsi2Thr = 3.0, ATrailAtr = 3.75 },
            new ExpCfg { Id = "C5_NOC_TRAIL40",    Group = "B_逐级组合", Desc = "极简双核A4B2+放量+4.0ATR", MinSdAtr = 0.5, Reg1MinRs = 0.15, AVolMult = 1.2, EnableC = false, CapC = 0, MaxTotalSlots = 6, ATrailAtr = 4.0 },
            new ExpCfg { Id = "C5_NOC_TRAIL375",   Group = "B_逐级组合", Desc = "极简双核A4B2+放量+3.75ATR", MinSdAtr = 0.5, Reg1MinRs = 0.15, AVolMult = 1.2, EnableC = false, CapC = 0, MaxTotalSlots = 6, ATrailAtr = 3.75 },
            new ExpCfg { Id = "C6_PLUS_A5",        Group = "B_逐级组合", Desc = "C5+扩A至5槽(A5B2C2)", MinSdAtr = 0.5, Reg1MinRs = 0.15, AVolMult = 1.2, CRsi2Thr = 3.0, ATrailAtr = 4.0, CapA = 5 },
            new ExpCfg { Id = "C6_NOC_A5",         Group = "B_逐级组合", Desc = "极简双核A5B2+放量+4.0ATR", MinSdAtr = 0.5, Reg1MinRs = 0.15, AVolMult = 1.2, EnableC = false, CapA = 5, CapC = 0, MaxTotalSlots = 7, ATrailAtr = 4.0 },
            new ExpCfg { Id = "C6_NO_VOL_TRAIL40", Group = "B_逐级组合", Desc = "纯价格无放量版(SD05+早警RS15+C3+4.0ATR)", MinSdAtr = 0.5, Reg1MinRs = 0.15, AVolMult = 0.0, CRsi2Thr = 3.0, ATrailAtr = 4.0 },
            new ExpCfg { Id = "C7_VOL20_BASE",     Group = "B_跨池2.0%泛化", Desc = "宽池ATR≥2.0%原版基线", MinAtrPct = 0.020 },
            new ExpCfg { Id = "C7_VOL20_C5",       Group = "B_跨池2.0%泛化", Desc = "宽池ATR≥2.0%应用C5旗舰", MinAtrPct = 0.020, MinSdAtr = 0.5, Reg1MinRs = 0.15, AVolMult = 1.2, CRsi2Thr = 3.0, ATrailAtr = 4.0 },
            new ExpCfg { Id = "C7_VOL20_C5_NOVOL", Group = "B_跨池2.0%泛化", Desc = "宽池ATR≥2.0%纯价格无放量版", MinAtrPct = 0.020, MinSdAtr = 0.5, Reg1MinRs = 0.15, AVolMult = 0.0, CRsi2Thr = 3.0, ATrailAtr = 4.0 }
        };

        var resA = new List<Dictionary<string, object>>();
        foreach (var cfg in secA)
        {
            var tr30 = new List<TradeRec>();
            foreach (var pre in pres) tr30.AddRange(RunStateMachine(pre, cfg, 0.30));
            resA.Add(new Dictionary<string, object>
            {
                { "id", cfg.Id }, { "group", cfg.Group }, { "desc", cfg.Desc },
                { "full8", SimPortfolio(tr30, cfg, 0.08, 2017, 2026) },
                { "is8",   SimPortfolio(tr30, cfg, 0.08, 2017, 2021) },
                { "oos8",  SimPortfolio(tr30, cfg, 0.08, 2022, 2026) }
            });
        }

        var resB = new List<Dictionary<string, object>>();
        int[][] blocks2y = new int[][] { new[]{2017,2018}, new[]{2019,2020}, new[]{2021,2022}, new[]{2023,2024}, new[]{2025,2026} };
        foreach (var cfg in secB)
        {
            var tr100 = new List<TradeRec>();
            var tr30  = new List<TradeRec>();
            var tr0   = new List<TradeRec>();
            foreach (var pre in pres)
            {
                tr100.AddRange(RunStateMachine(pre, cfg, 1.00));
                tr30.AddRange(RunStateMachine(pre, cfg, 0.30));
                tr0.AddRange(RunStateMachine(pre, cfg, 0.00));
            }
            var f8 = SimPortfolio(tr30, cfg, 0.08, 2017, 2026);
            if (cfg.Id == "C0_BASE")
            {
                int bt = (int)f8["trades"]; double br = (double)f8["retPct"]; double bd = (double)f8["maxDdPct"];
                if (bt != 494 || Math.Abs(br - 525.41) > 0.02 || Math.Abs(bd - 18.07) > 0.02)
                    throw new Exception("C0_BASE parity failed!");
            }

            // 3x3 matrix: slip in {gap100, slip30, ideal0} x funding in {0, 8, 15}
            var mat3x3 = new Dictionary<string, object>
            {
                { "gap100_f0",  SimPortfolio(tr100, cfg, 0.00, 2017, 2026) },
                { "gap100_f8",  SimPortfolio(tr100, cfg, 0.08, 2017, 2026) },
                { "gap100_f15", SimPortfolio(tr100, cfg, 0.15, 2017, 2026) },
                { "slip30_f0",  SimPortfolio(tr30,  cfg, 0.00, 2017, 2026) },
                { "slip30_f8",  f8 },
                { "slip30_f15", SimPortfolio(tr30,  cfg, 0.15, 2017, 2026) },
                { "ideal0_f0",  SimPortfolio(tr0,   cfg, 0.00, 2017, 2026) },
                { "ideal0_f8",  SimPortfolio(tr0,   cfg, 0.08, 2017, 2026) },
                { "ideal0_f15", SimPortfolio(tr0,   cfg, 0.15, 2017, 2026) }
            };

            var b2y = new Dictionary<string, object>();
            foreach (var blk in blocks2y)
            {
                string key = blk[0] + "-" + blk[1];
                var bm = SimPortfolio(tr30, cfg, 0.08, blk[0], blk[1]);
                b2y[key] = new Dictionary<string, object>
                {
                    { "trades", bm["trades"] }, { "pf", bm["pf"] }, { "retPct", bm["retPct"] }, { "maxDdPct", bm["maxDdPct"] }
                };
            }

            resB.Add(new Dictionary<string, object>
            {
                { "id", cfg.Id }, { "group", cfg.Group }, { "desc", cfg.Desc },
                { "full8", f8 },
                { "is8",   SimPortfolio(tr30, cfg, 0.08, 2017, 2021) },
                { "oos8",  SimPortfolio(tr30, cfg, 0.08, 2022, 2026) },
                { "matrix3x3", mat3x3 },
                { "blocks2y", b2y }
            });
        }

        var rootOut = new Dictionary<string, object>
        {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) },
            { "lookaheadViolations", LookaheadViolations },
            { "volumeAudit", new Dictionary<string, object> { { "totalActiveBars", totalActiveBars }, { "zeroVolBars", zeroVolBars }, { "zeroVolSyms", zeroVolSyms } } },
            { "sectionA", resA },
            { "sectionB", resB }
        };
        return jss.Serialize(rootOut);
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies "System.Web.Extensions"
$jsonStr = [V3bPhase2Cert]::RunAll($DataRoot, $MetaPath)
[System.IO.File]::WriteAllText($OutJson, $jsonStr, (New-Object System.Text.UTF8Encoding($false)))

$obj = $jsonStr | ConvertFrom-Json
Write-Host ("LookaheadViolations: " + $obj.lookaheadViolations)
Write-Host ("Volume Audit: totalActiveBars=" + $obj.volumeAudit.totalActiveBars + ", zeroVolBars=" + $obj.volumeAudit.zeroVolBars + ", syms=" + ($obj.volumeAudit.zeroVolSyms -join ", "))
Write-Host "`n=== SECTION A: PARAMETER PLATEAUS & FAIR SLOT CHECKS (SD>=0.5ATR, 30% SLIP, 8% FUNDING) ==="
Write-Host "ID               |   N |  WR% |   PF |  10Y(8%) |   DD% |  Cal |  Shp | PosY |  IS(8%) | OOS(8%)/DD  | P95/MaxLev | A/B/C净R"
foreach ($e in $obj.sectionA) {
    $f = $e.full8; $is = $e.is8; $oo = $e.oos8
    Write-Host ("{0,-16} | {1,3} | {2,4:F1} | {3,4:F2} | {4,7:F1}% | {5,5:F2} | {6,4:F2} | {7,4:F2} | {8,2}/10 | {9,6:F1}% | {10,5:F1}%/{11,4:F1} | {12,4:F2}/{13,4:F2}x | {14:F0}/{15:F0}/{16:F0}" -f `
        $e.id, $f.trades, $f.wr, $f.pf, $f.retPct, $f.maxDdPct, $f.calmar, $f.sharpe, $f.posYears, `
        $is.retPct, $oo.retPct, $oo.maxDdPct, $f.p95Lev, $f.maxLev, $f.engA_R, $f.engB_R, $f.engC_R)
}
Write-Host "`n=== SECTION B: PROGRESSIVE COMBINATIONS & CROSS-POOL (30% SLIP, 8% FUNDING) ==="
Write-Host "ID                 |   N |  WR% |   PF |  10Y(8%) |   DD% |  Cal |  Shp | PosY |  IS(8%) | OOS(8%)/DD  |  0%现货  | 15%高费 | 跳空保守 | 理想24H | DD26 | P95/MaxLev | pVal5d"
foreach ($e in $obj.sectionB) {
    $f = $e.full8; $is = $e.is8; $oo = $e.oos8; $m = $e.matrix3x3
    Write-Host ("{0,-18} | {1,3} | {2,4:F1} | {3,4:F2} | {4,7:F1}% | {5,5:F2} | {6,4:F2} | {7,4:F2} | {8,2}/10 | {9,6:F1}% | {10,5:F1}%/{11,4:F1} | {12,7:F1}% | {13,6:F1}% | {14,7:F1}% | {15,6:F1}% | {16,4:F1} | {17,4:F2}/{18,4:F2}x | {19:F4}" -f `
        $e.id, $f.trades, $f.wr, $f.pf, $f.retPct, $f.maxDdPct, $f.calmar, $f.sharpe, $f.posYears, `
        $is.retPct, $oo.retPct, $oo.maxDdPct, $m.slip30_f0.retPct, $m.slip30_f15.retPct, $m.gap100_f8.retPct, $m.ideal0_f8.retPct, `
        $f.dd2026, $f.p95Lev, $f.maxLev, $f.pVal5d)
}
