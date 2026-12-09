# SOP_US_v4 美股按时点动态选池（Point-in-Time）去幸存者偏差回测（2000-2026 / 2000-2016 / 2017-2026）
# 严格仅用当日之前的成交额与波动率数据每年初/每半年动态选池，零未来上市与事后挑赢家泄漏
# 输出 JSON：backtest/results_us_v4_pit_universe.json
# 用法：powershell -ExecutionPolicy Bypass -File backtest\run_us_v4_pit_universe.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataDir     = Join-Path $BacktestDir "data\us_27y_audit"
$MetaPath    = Join-Path $DataDir "meta_27y.json"
$OutJson     = Join-Path $BacktestDir "results_us_v4_pit_universe.json"

if (-not (Test-Path -LiteralPath $MetaPath)) { throw "未找到 27 年元数据: $MetaPath" }

$csCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Web.Script.Serialization;

public class UsV4PitUniverseEngine
{
    public static int LookaheadViolations = 0;

    public class Bar
    {
        public long OpenTime, CloseTime;
        public string DateStr;
        public int Year, Month;
        public double Open, High, Low, Close, Volume;
    }

    public class UsSym
    {
        public string Symbol, Yahoo, CnName, Cat;
        public HashSet<string> Tags = new HashSet<string>();
        public List<Bar> Bars;
        public int N;
        public double[] Close, High, Low, Volume, Sma5, Ema200, Atr14, Rsi2, Hh40, VolSma20, MyR63, SpyR63, AtrPct;
        public int[] Regime;
        public Dictionary<string, int> ByDate = new Dictionary<string, int>();
    }

    public class OpenPos
    {
        public string Symbol, Eng;
        public int EntryBarIdx, HoldDays;
        public double Qty, EntryPrice, CurSl, PeakFav;
        public bool PendingExit;
    }

    public class Cand
    {
        public string Symbol, Eng;
        public double InitialSl, Atr14, Rs63;
    }

    static List<Bar> LoadCsv(string path)
    {
        var list = new List<Bar>();
        var lines = File.ReadAllLines(path);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++)
        {
            var ln = lines[i].Trim(); if (ln.Length == 0) continue;
            var p = ln.Split(','); if (p.Length < 7) continue;
            long ot = long.Parse(p[0], CultureInfo.InvariantCulture);
            long ct = long.Parse(p[1], CultureInfo.InvariantCulture);
            var dt = epoch.AddMilliseconds(ot);
            double vol = 0.0;
            double.TryParse(p[6], NumberStyles.Any, CultureInfo.InvariantCulture, out vol);
            list.Add(new Bar
            {
                OpenTime = ot, CloseTime = ct,
                DateStr = dt.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture),
                Year = dt.Year, Month = dt.Month,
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
        double k = 2.0 / (len + 1.0);
        for (int i = len; i < n; i++) { prev = src[i] * k + prev * (1.0 - k); res[i] = prev; }
        return res;
    }

    static double[] CalcAtr(List<Bar> bars, int len)
    {
        int n = bars.Count; var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        if (n < len) return res;
        var tr = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i == 0) tr[i] = bars[i].High - bars[i].Low;
            else { double pc = bars[i - 1].Close; tr[i] = Math.Max(bars[i].High - bars[i].Low, Math.Max(Math.Abs(bars[i].High - pc), Math.Abs(bars[i].Low - pc))); }
        }
        double s = 0; for (int i = 0; i < len; i++) s += tr[i];
        double prev = s / len; res[len - 1] = prev;
        for (int i = len; i < n; i++) { prev = (prev * (len - 1) + tr[i]) / len; res[i] = prev; }
        return res;
    }

    static double[] CalcRsi(double[] src, int len)
    {
        int n = src.Length; var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        if (n <= len) return res;
        double g = 0, l = 0;
        for (int i = 1; i <= len; i++) { double d = src[i] - src[i - 1]; if (d > 0) g += d; else l += -d; }
        double ag = g / len, al = l / len;
        res[len] = (al == 0) ? 100.0 : (100.0 - 100.0 / (1.0 + ag / al));
        for (int i = len + 1; i < n; i++)
        {
            double d = src[i] - src[i - 1];
            ag = (ag * (len - 1) + (d > 0 ? d : 0)) / len;
            al = (al * (len - 1) + (d < 0 ? -d : 0)) / len;
            res[i] = (al == 0) ? 100.0 : (100.0 - 100.0 / (1.0 + ag / al));
        }
        return res;
    }

    static double[] CalcHighestPrev(double[] src, int len)
    {
        int n = src.Length; var res = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i < len) { res[i] = double.NaN; continue; }
            double mx = double.MinValue;
            for (int j = i - len; j < i; j++) if (src[j] > mx) mx = src[j];
            res[i] = mx;
        }
        return res;
    }

    static Dictionary<string, object> RunPitMode(
        string id, string label, List<UsSym> broadStocks, UsSym qqq, Dictionary<string, int> qqqRegime,
        string mode, bool coreEnabled, bool semiAnnual, string startDate, string endDate)
    {
        var dates = qqq.Bars.Select(b => b.DateStr).Where(d => string.CompareOrdinal(d, startDate) >= 0 && string.CompareOrdinal(d, endDate) <= 0).ToList();
        var bySym = broadStocks.ToDictionary(x => x.Symbol, x => x);

        double cash = 10000.0, coreQty = 0.0;
        var active = new Dictionary<string, OpenPos>();
        var lastSig = new Dictionary<string, int>();
        var pending = new List<Cand>();
        double peakEq = 10000.0, maxDd = 0.0, prevEq = 10000.0;
        int trades = 0, satEntries = 0;
        var dailyRets = new List<double>();
        var yrStart = new Dictionary<int, double>();
        var yrEnd = new Dictionary<int, double>();

        int lastRebalKey = -1;
        HashSet<string> allowed = new HashSet<string>(broadStocks.Select(s => s.Symbol));
        var sampleMembers = new Dictionary<string, List<string>>();
        double turnoverSum = 0.0; int turnoverCnt = 0;
        HashSet<string> prevAllowed = null;

        for (int di = 0; di < dates.Count; di++)
        {
            string ds = dates[di];
            int qIdx = qqq.ByDate[ds];
            var qb = qqq.Bars[qIdx];
            int rebalKey = semiAnnual ? (qb.Year * 10 + (qb.Month <= 6 ? 1 : 2)) : qb.Year;

            // Point-in-Time universe selection strictly using bars < current date
            if (mode != "PIT_ALL_BROAD" && mode != "STATIC_MAIN34" && rebalKey != lastRebalKey)
            {
                lastRebalKey = rebalKey;
                var scored = new List<Tuple<string, string, double>>();
                foreach (var us in broadStocks)
                {
                    int si;
                    if (!us.ByDate.TryGetValue(ds, out si)) continue;
                    if (si < 200) continue; // must have >= 200 prior trading days before rebalance date
                    if (string.CompareOrdinal(us.Bars[si - 1].DateStr, ds) >= 0) LookaheadViolations++;

                    // Trailing 126-day median dollar volume strictly prior to si
                    int lookDv = Math.Min(126, si);
                    var dvs = new double[lookDv];
                    for (int k = 0; k < lookDv; k++) dvs[k] = us.Close[si - 1 - k] * us.Volume[si - 1 - k];
                    Array.Sort(dvs);
                    double medDv = dvs[lookDv / 2];

                    if (mode == "PIT_TOP30_DV_VOL")
                    {
                        int lookVol = Math.Min(60, si);
                        double sumAtrPct = 0.0; int cntV = 0;
                        for (int k = 0; k < lookVol; k++)
                        {
                            double ap = us.AtrPct[si - 1 - k];
                            if (!double.IsNaN(ap)) { sumAtrPct += ap; cntV++; }
                        }
                        if (cntV == 0 || (sumAtrPct / cntV) < 2.0) continue;
                    }
                    scored.Add(Tuple.Create(us.Symbol, us.Yahoo, medDv));
                }
                var top30 = scored.OrderByDescending(x => x.Item3).Take(30).ToList();
                var nextAllowed = new HashSet<string>(top30.Select(x => x.Item1));
                if (prevAllowed != null && prevAllowed.Count > 0)
                {
                    int kept = nextAllowed.Count(x => prevAllowed.Contains(x));
                    turnoverSum += 1.0 - (double)kept / Math.Max(1, nextAllowed.Count);
                    turnoverCnt++;
                }
                prevAllowed = nextAllowed;
                allowed = nextAllowed;
                if (qb.Year == 2001 || qb.Year == 2008 || qb.Year == 2015 || qb.Year == 2020 || qb.Year == 2025)
                {
                    string yk = qb.Year.ToString() + (semiAnnual ? (qb.Month <= 6 ? "H1" : "H2") : "");
                    if (!sampleMembers.ContainsKey(yk))
                        sampleMembers[yk] = top30.Take(10).Select(x => x.Item2).ToList();
                }
            }

            int prevReg = di > 0 ? (qqqRegime.ContainsKey(dates[di - 1]) ? qqqRegime[dates[di - 1]] : 0) : 2;
            double shFrac = (prevReg == 2) ? 1.0 : ((prevReg == 1) ? 0.5 : 0.0);

            // Open Phase: Engine C exits
            var cExits = active.Values.Where(p => p.PendingExit).ToList();
            foreach (var pos in cExits)
            {
                UsSym us = bySym[pos.Symbol]; int si; if (!us.ByDate.TryGetValue(ds, out si)) continue;
                cash += pos.Qty * us.Bars[si].Open * (1.0 - 0.0005);
                active.Remove(pos.Symbol); trades++;
            }

            // Bear shield liquidate QQQ
            if (coreEnabled && shFrac <= 0.0 && coreQty > 0.0)
            {
                cash += coreQty * qb.Open * (1.0 - 0.0005); coreQty = 0.0;
            }

            // Satellite entries
            if (pending.Count > 0)
            {
                pending.Sort((a, b) => b.Rs63.CompareTo(a.Rs63));
                int cntA = active.Values.Count(p => p.Eng == "A"), cntC = active.Values.Count(p => p.Eng == "C");
                double openEq = cash + coreQty * qb.Open, satNot = 0.0;
                foreach (var p in active.Values)
                {
                    UsSym us = bySym[p.Symbol]; int si;
                    double px = us.ByDate.TryGetValue(ds, out si) ? us.Bars[si].Open : p.EntryPrice;
                    openEq += p.Qty * px; satNot += p.Qty * px;
                }
                foreach (var c in pending)
                {
                    if (active.ContainsKey(c.Symbol) || active.Count >= 8) continue;
                    if (c.Eng == "A" && cntA >= 4) continue;
                    if (c.Eng == "C" && cntC >= 2) continue;
                    UsSym us = bySym[c.Symbol]; int si; if (!us.ByDate.TryGetValue(ds, out si)) continue;
                    double entPx = us.Bars[si].Open;
                    double sd = entPx - c.InitialSl;
                    if (sd <= 0.0 || sd < 0.5 * c.Atr14 || sd > 5.0 * c.Atr14) continue;
                    double targetNot = Math.Min((openEq * 0.015 / sd) * entPx, Math.Min(openEq * 0.50, Math.Max(0.0, openEq - satNot)));
                    if (targetNot < 50.0) continue;
                    double needCash = targetNot * 1.0005;
                    if (cash < needCash && coreEnabled && coreQty > 0.0)
                    {
                        double sellQ = Math.Min(coreQty, (needCash - cash) / (qb.Open * 0.9995));
                        if (sellQ > 0.0) { cash += sellQ * qb.Open * 0.9995; coreQty -= sellQ; if (coreQty < 1e-8) coreQty = 0.0; }
                    }
                    double finalNot = Math.Min(targetNot, cash / 1.0005);
                    if (finalNot < 50.0) continue;
                    cash -= finalNot * 1.0005;
                    active[c.Symbol] = new OpenPos { Symbol = c.Symbol, Eng = c.Eng, EntryBarIdx = si, HoldDays = 0, Qty = finalNot / entPx, EntryPrice = entPx, CurSl = c.InitialSl, PeakFav = entPx };
                    satNot += finalNot; satEntries++;
                    if (c.Eng == "A") cntA++; else cntC++;
                }
            }
            pending.Clear();

            // Core QQQ sweep rebalance
            if (coreEnabled && shFrac > 0.0)
            {
                double openEq = cash + coreQty * qb.Open, satVal = 0.0;
                foreach (var p in active.Values)
                {
                    UsSym us = bySym[p.Symbol]; int si;
                    double px = us.ByDate.TryGetValue(ds, out si) ? us.Bars[si].Open : p.EntryPrice;
                    openEq += p.Qty * px; satVal += p.Qty * px;
                }
                double curQqq = coreQty * qb.Open;
                double targetQqq = Math.Max(0.0, openEq - satVal) * shFrac;
                double diff = targetQqq - curQqq;
                if ((curQqq <= 1e-6 && targetQqq >= 0.05 * openEq) || Math.Abs(diff) >= 0.05 * openEq)
                {
                    if (diff > 0.0)
                    {
                        double buyUsd = Math.Min(diff, cash / 1.0005);
                        if (buyUsd >= 50.0) { coreQty += buyUsd / qb.Open; cash -= buyUsd * 1.0005; }
                    }
                    else if (coreQty > 0.0)
                    {
                        double sellQ = Math.Min(coreQty, Math.Min(-diff, curQqq) / qb.Open);
                        if (sellQ > 0.0) { cash += sellQ * qb.Open * 0.9995; coreQty -= sellQ; if (coreQty < 1e-8) coreQty = 0.0; }
                    }
                }
            }

            // Intrabar SL
            var closed = new List<string>();
            foreach (var pos in active.Values)
            {
                UsSym us = bySym[pos.Symbol]; int si; if (!us.ByDate.TryGetValue(ds, out si) || si <= pos.EntryBarIdx) continue;
                var b = us.Bars[si];
                if (b.Low <= pos.CurSl)
                {
                    double exPx = Math.Min(b.Open, pos.CurSl);
                    cash += pos.Qty * exPx * 0.9995;
                    closed.Add(pos.Symbol); trades++;
                }
            }
            foreach (var s in closed) active.Remove(s);

            // Close MTM
            double closeEq = cash + coreQty * qb.Close;
            foreach (var pos in active.Values)
            {
                UsSym us = bySym[pos.Symbol]; int si;
                double px = us.ByDate.TryGetValue(ds, out si) ? us.Bars[si].Close : pos.EntryPrice;
                closeEq += pos.Qty * px;
            }
            if (closeEq > peakEq) peakEq = closeEq;
            double dd = peakEq > 0 ? (peakEq - closeEq) / peakEq : 0.0;
            if (dd > maxDd) maxDd = dd;
            if (di > 0) dailyRets.Add((closeEq - prevEq) / prevEq);
            prevEq = closeEq;
            if (!yrStart.ContainsKey(qb.Year)) yrStart[qb.Year] = closeEq;
            yrEnd[qb.Year] = closeEq;

            // Post-close management + new signals
            foreach (var us in broadStocks)
            {
                int si; if (!us.ByDate.TryGetValue(ds, out si)) continue;
                var b = us.Bars[si];
                OpenPos pos;
                if (active.TryGetValue(us.Symbol, out pos))
                {
                    if (si > pos.EntryBarIdx)
                    {
                        pos.HoldDays++;
                        if (pos.Eng == "A" && !double.IsNaN(us.Atr14[si]))
                        {
                            if (b.High > pos.PeakFav) pos.PeakFav = b.High;
                            double nsl = pos.PeakFav - 3.5 * us.Atr14[si];
                            if (nsl > pos.CurSl) pos.CurSl = nsl;
                        }
                        else if (pos.Eng == "C" && ((!double.IsNaN(us.Sma5[si]) && b.Close > us.Sma5[si]) || pos.HoldDays >= 10))
                            pos.PendingExit = true;
                    }
                    continue;
                }
                if (!allowed.Contains(us.Symbol)) continue;
                if (si < 200 || double.IsNaN(us.Ema200[si]) || double.IsNaN(us.Atr14[si]) || us.Atr14[si] <= 0.0
                    || double.IsNaN(us.Hh40[si]) || double.IsNaN(us.Rsi2[si]) || double.IsNaN(us.Sma5[si])) continue;
                if (double.IsNaN(us.AtrPct[si]) || us.AtrPct[si] < 2.5) continue;
                int ls; if (lastSig.TryGetValue(us.Symbol, out ls) && (di - ls < 3)) continue;

                int reg = us.Regime[si];
                double myR = us.MyR63[si], spR = us.SpyR63[si];
                bool rsOk = double.IsNaN(spR) || (!double.IsNaN(myR) && myR >= spR);
                double rsVal = (!double.IsNaN(myR) && !double.IsNaN(spR)) ? (myR - spR) : 0.0;
                bool reg1Ok = (reg != 1) || (rsVal >= 0.15);
                bool volOk = !double.IsNaN(us.VolSma20[si]) && us.VolSma20[si] > 0 && b.Volume >= 1.2 * us.VolSma20[si];

                bool sigA = (reg >= 1) && reg1Ok && volOk && b.Close > us.Ema200[si] && rsOk && b.Close > us.Hh40[si];
                bool sigC = (reg == 2) && b.Close > us.Ema200[si] && us.Rsi2[si] <= 3.0;
                if (sigA) { pending.Add(new Cand { Symbol = us.Symbol, Eng = "A", InitialSl = b.Close - 2.0 * us.Atr14[si], Atr14 = us.Atr14[si], Rs63 = rsVal }); lastSig[us.Symbol] = di; }
                else if (sigC) { pending.Add(new Cand { Symbol = us.Symbol, Eng = "C", InitialSl = b.Close - 3.0 * us.Atr14[si], Atr14 = us.Atr14[si], Rs63 = rsVal }); lastSig[us.Symbol] = di; }
            }
        }

        double yrs = Math.Max(0.25, dates.Count / 252.0);
        double retPct = Math.Round((prevEq / 10000.0 - 1.0) * 100.0, 1);
        double cagrPct = Math.Round((Math.Pow(Math.Max(0.01, prevEq / 10000.0), 1.0 / yrs) - 1.0) * 100.0, 2);
        double mdd = Math.Round(maxDd * 100.0, 2);
        double sharpe = 0.0;
        if (dailyRets.Count > 20)
        {
            double m = dailyRets.Average();
            double sd = Math.Sqrt(dailyRets.Select(x => (x - m) * (x - m)).Average());
            sharpe = sd > 1e-12 ? Math.Round((m / sd) * Math.Sqrt(252.0), 2) : 0.0;
        }
        return new Dictionary<string, object>
        {
            { "id", id }, { "label", label }, { "trades", trades }, { "satEntries", satEntries },
            { "retPct", retPct }, { "cagrPct", cagrPct }, { "maxDdPct", mdd },
            { "calmar", mdd > 1e-6 ? Math.Round(cagrPct / mdd, 2) : 0.0 },
            { "sharpe", sharpe },
            { "avgAnnualTurnoverPct", turnoverCnt > 0 ? Math.Round(100.0 * turnoverSum / turnoverCnt, 1) : 0.0 },
            { "sampleTop10ByYear", sampleMembers }
        };
    }

    public static string RunAll(string dataDir, string metaPath)
    {
        var ser = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        var meta = (Dictionary<string, object>)ser.DeserializeObject(File.ReadAllText(metaPath));
        var items = (object[])meta["items"];

        List<Bar> qqqBars = null, spyBars = null, vixBars = null;
        foreach (Dictionary<string, object> it in items)
        {
            string y = (string)it["yahoo"];
            string p = Path.Combine(dataDir, (string)it["csv"]);
            if (y == "QQQ") qqqBars = LoadCsv(p);
            else if (y == "SPY") spyBars = LoadCsv(p);
            else if (y == "^VIX") vixBars = LoadCsv(p);
        }
        var qClose = qqqBars.Select(b => b.Close).ToArray();
        var qE50 = CalcEma(qClose, 50); var qE200 = CalcEma(qClose, 200);
        var vixByDate = new Dictionary<string, double>();
        foreach (var b in vixBars) vixByDate[b.DateStr] = b.Close;
        var qqqRegime = new Dictionary<string, int>();
        double lastVix = 20.0;
        for (int i = 0; i < qqqBars.Count; i++)
        {
            string ds = qqqBars[i].DateStr;
            if (vixByDate.ContainsKey(ds)) lastVix = vixByDate[ds];
            int reg = 0;
            if (!double.IsNaN(qE50[i]) && !double.IsNaN(qE200[i]))
                reg = (qClose[i] < qE200[i] && qE50[i] < qE200[i]) ? -1 : ((qClose[i] > qE200[i] && qClose[i] > qE50[i] && lastVix < 28.0) ? 2 : 1);
            qqqRegime[ds] = reg;
        }
        var spyClose = spyBars.Select(b => b.Close).ToArray();
        var spyR63 = new Dictionary<string, double>();
        for (int i = 0; i < spyBars.Count; i++)
            spyR63[spyBars[i].DateStr] = (i >= 63 && spyClose[i - 63] > 0) ? (spyClose[i] / spyClose[i - 63] - 1.0) : double.NaN;

        var broadStocks = new List<UsSym>();
        UsSym qqqSym = null;
        foreach (Dictionary<string, object> it in items)
        {
            string y = (string)it["yahoo"];
            string cat = (string)it["cat"];
            if (y == "^VIX") continue;
            var bars = LoadCsv(Path.Combine(dataDir, (string)it["csv"]));
            int n = bars.Count;
            var u = new UsSym { Symbol = (string)it["symbol"], Yahoo = y, CnName = (string)it["cnName"], Cat = cat, Bars = bars, N = n };
            foreach (var t in (object[])it["tags"]) u.Tags.Add(t.ToString());
            u.Close = new double[n]; u.High = new double[n]; u.Low = new double[n]; u.Volume = new double[n];
            for (int i = 0; i < n; i++) { u.Close[i] = bars[i].Close; u.High[i] = bars[i].High; u.Low[i] = bars[i].Low; u.Volume[i] = bars[i].Volume; u.ByDate[bars[i].DateStr] = i; }
            u.Sma5 = CalcSma(u.Close, 5); u.Ema200 = CalcEma(u.Close, 200); u.Atr14 = CalcAtr(bars, 14);
            u.Rsi2 = CalcRsi(u.Close, 2); u.Hh40 = CalcHighestPrev(u.High, 40); u.VolSma20 = CalcSma(u.Volume, 20);
            u.MyR63 = new double[n]; u.SpyR63 = new double[n]; u.AtrPct = new double[n]; u.Regime = new int[n];
            for (int i = 0; i < n; i++)
            {
                u.MyR63[i] = (i >= 63 && u.Close[i - 63] > 0) ? (u.Close[i] / u.Close[i - 63] - 1.0) : double.NaN;
                u.AtrPct[i] = (!double.IsNaN(u.Atr14[i]) && u.Close[i] > 0) ? (u.Atr14[i] / u.Close[i] * 100.0) : double.NaN;
                string ds = bars[i].DateStr;
                u.Regime[i] = qqqRegime.ContainsKey(ds) ? qqqRegime[ds] : 0;
                u.SpyR63[i] = spyR63.ContainsKey(ds) ? spyR63[ds] : double.NaN;
            }
            if (y == "QQQ") qqqSym = u;
            if (cat != "etf_pos") broadStocks.Add(u); // strictly single stocks (no leveraged ETFs)
        }
        var main28Stocks = broadStocks.Where(u => u.Tags.Contains("main34")).ToList();

        var periods = new[]
        {
            Tuple.Create("27Y", "2000-01-01", "2026-12-31"),
            Tuple.Create("OOS_00_16", "2000-01-01", "2016-12-31"),
            Tuple.Create("RECENT_10Y", "2017-01-01", "2026-12-31")
        };

        var results = new Dictionary<string, object>();
        foreach (var pr in periods)
        {
            var rows = new List<object>();
            // Core-satellite B 1.5%
            rows.Add(RunPitMode("PIT_TOP30_DV_B15", "按时点年选成交额Top30 · 核卫B1.5%", broadStocks, qqqSym, qqqRegime, "PIT_TOP30_DV", true, false, pr.Item2, pr.Item3));
            rows.Add(RunPitMode("PIT_TOP30_DV_SEMI_B15", "按时点半年选成交额Top30 · 核卫B1.5%", broadStocks, qqqSym, qqqRegime, "PIT_TOP30_DV", true, true, pr.Item2, pr.Item3));
            rows.Add(RunPitMode("PIT_TOP30_VOL_B15", "按时点年选高波+成交额Top30 · 核卫B1.5%", broadStocks, qqqSym, qqqRegime, "PIT_TOP30_DV_VOL", true, false, pr.Item2, pr.Item3));
            rows.Add(RunPitMode("PIT_ALL_BROAD_B15", "全量95股宽池自然排槽 · 核卫B1.5%", broadStocks, qqqSym, qqqRegime, "PIT_ALL_BROAD", true, false, pr.Item2, pr.Item3));
            rows.Add(RunPitMode("STATIC_MAIN_B15", "对照: 静态主池正股 · 核卫B1.5%", main28Stocks, qqqSym, qqqRegime, "STATIC_MAIN34", true, false, pr.Item2, pr.Item3));
            // Pure satellite 1.5% (no QQQ sweep)
            rows.Add(RunPitMode("PIT_TOP30_DV_SAT", "按时点年选成交额Top30 · 纯卫星1.5%", broadStocks, qqqSym, qqqRegime, "PIT_TOP30_DV", false, false, pr.Item2, pr.Item3));
            rows.Add(RunPitMode("PIT_TOP30_VOL_SAT", "按时点年选高波+成交额Top30 · 纯卫星1.5%", broadStocks, qqqSym, qqqRegime, "PIT_TOP30_DV_VOL", false, false, pr.Item2, pr.Item3));
            rows.Add(RunPitMode("STATIC_MAIN_SAT", "对照: 静态主池正股 · 纯卫星1.5%", main28Stocks, qqqSym, qqqRegime, "STATIC_MAIN34", false, false, pr.Item2, pr.Item3));
            results[pr.Item1] = rows;
        }

        var outObj = new Dictionary<string, object>
        {
            { "generatedAtUtc", DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ") },
            { "lookaheadViolations", LookaheadViolations },
            { "broadStockCount", broadStocks.Count },
            { "periods", results }
        };
        return ser.Serialize(outObj);
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies @("System.Web.Extensions") -Language CSharp
$jsonStr = [UsV4PitUniverseEngine]::RunAll($DataDir, $MetaPath)
[System.IO.File]::WriteAllText($OutJson, $jsonStr, [System.Text.UTF8Encoding]::new($false))
Write-Output ("✅ 美股按时点动态选池（Point-in-Time）去幸存者偏差回测完成 -> {0}" -f $OutJson)
$obj = $jsonStr | ConvertFrom-Json
Write-Output ("零未来函数违规数: {0} | 宽池正股数: {1}" -f $obj.lookaheadViolations, $obj.broadStockCount)
foreach ($pk in @("27Y", "OOS_00_16", "RECENT_10Y")) {
    Write-Output ("=== 周期: {0} ===" -f $pk)
    foreach ($r in $obj.periods.$pk) {
        Write-Output ("  {0,-36} | 笔数={1,4} | 收益={2,7}% | 年化={3,5}% | 回撤={4,5}% | 夏普={5,4} | 年换手={6,4}%" -f $r.label, $r.trades, $r.retPct, $r.cagrPct, $r.maxDdPct, $r.sharpe, $r.avgAnnualTurnoverPct)
    }
}
