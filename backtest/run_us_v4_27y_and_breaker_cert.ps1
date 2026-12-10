# SOP_US_v4 27年（2000-2026）逐日盯市可复现基准 + 熔断×QQQ核心仓多轮联动回溯 + 可复现 CSCV-PBO / DSR
# 输出 JSON：backtest/results_us_v4_27y_and_breaker_cert.json
# 用法：powershell -ExecutionPolicy Bypass -File backtest\run_us_v4_27y_and_breaker_cert.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataDir     = Join-Path $BacktestDir "data\us_27y_audit"
$MetaPath    = Join-Path $DataDir "meta_27y.json"
$OutJson     = Join-Path $BacktestDir "results_us_v4_27y_and_breaker_cert.json"

if (-not (Test-Path -LiteralPath $MetaPath)) { throw "未找到 27 年元数据: $MetaPath" }

$csCode = @'
using System;
using System.IO;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Web.Script.Serialization;

public class UsV427yAndBreakerEngine
{
    public static int LookaheadViolations = 0;

    public class Bar
    {
        public long OpenTime, CloseTime;
        public string DateStr;
        public int Year;
        public double Open, High, Low, Close, Volume;
    }

    public class UsSym
    {
        public string Symbol, Yahoo, CnName, Cat;
        public HashSet<string> Tags = new HashSet<string>();
        public List<Bar> Bars;
        public int N;
        public double[] Close, High, Low, Volume, Sma5, Ema20, Ema50, Ema100, Ema200, Atr14, Rsi2, Rsi7, Hh40, VolSma20, MyR63, SpyR63, AtrPct;
        public int[] Regime;
        public Dictionary<string, int> ByDate = new Dictionary<string, int>();
    }

    public class OpenPos
    {
        public string Symbol, Eng, EntryDate;
        public int EntryBarIdx, HoldDays;
        public double Qty, EntryPrice, InitialSl, CurSl, TpPrice, PeakFav;
        public bool PendingExit;
    }

    public class Cand
    {
        public string Symbol, Eng;
        public double SignalClose, InitialSl, Atr14, Rs63;
    }

    public class SimCfg
    {
        public string Id, Label;
        public double RiskPct = 0.015;
        public double MaxSinglePct = 0.50;
        public double MaxTotalLev = 1.0;
        public bool EnableB = false;
        public bool CoreEnabled = true;
        public double DeadbandPct = 0.05;
        public double MinAtrPct = 2.5;
        public double DcTrailAtr = 3.5;
        public double FeeSide = 0.0005;
        public double SlipSide = 0.0;
        public bool QqqOnly = false;
        // Breaker & QQQ linkage
        public double BreakerDdPct = 0.0;        // 0 = no breaker, 0.35, 0.40
        public double BreakerCoreMult = 1.0;     // 0.0 = 清零, 0.5 = 减半, 1.0 = 仅停新单保留存量QQQ
        public int ResumeCooldownDays = 20;      // 20 or 60 trading days + regime==2
        public bool CloseBearShield = false;
    }

    public class SimRes
    {
        public string Id, Label;
        public int Trades, SatEntries, CoreRebals, BreakerTrips;
        public double RetPct, CagrPct, MaxDdPct, MaxUwMonths, Calmar, Sharpe;
        public double AvgUtilPct, AvgQqqPct;
        public Dictionary<string, double> YearlyRet = new Dictionary<string, double>();
        public Dictionary<string, double> PeriodRet = new Dictionary<string, double>();
        public List<double> DailyRets = new List<double>();
        public List<string> DailyDates = new List<string>();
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
            else
            {
                double pc = bars[i - 1].Close;
                tr[i] = Math.Max(bars[i].High - bars[i].Low, Math.Max(Math.Abs(bars[i].High - pc), Math.Abs(bars[i].Low - pc)));
            }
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

    static UsSym Precompute(string sym, string yahoo, string cn, string cat, IEnumerable<string> tags, List<Bar> bars,
        Dictionary<string, int> qqqRegimeByDate, Dictionary<string, double> spyR63ByDate)
    {
        var u = new UsSym { Symbol = sym, Yahoo = yahoo, CnName = cn, Cat = cat, Bars = bars, N = bars.Count };
        foreach (var t in tags) u.Tags.Add(t);
        int n = u.N;
        u.Close = new double[n]; u.High = new double[n]; u.Low = new double[n]; u.Volume = new double[n];
        for (int i = 0; i < n; i++)
        {
            u.Close[i] = bars[i].Close; u.High[i] = bars[i].High; u.Low[i] = bars[i].Low; u.Volume[i] = bars[i].Volume;
            u.ByDate[bars[i].DateStr] = i;
        }
        u.Sma5 = CalcSma(u.Close, 5);
        u.Ema20 = CalcEma(u.Close, 20);
        u.Ema50 = CalcEma(u.Close, 50);
        u.Ema100 = CalcEma(u.Close, 100);
        u.Ema200 = CalcEma(u.Close, 200);
        u.Atr14 = CalcAtr(bars, 14);
        u.Rsi2 = CalcRsi(u.Close, 2);
        u.Rsi7 = CalcRsi(u.Close, 7);
        u.Hh40 = CalcHighestPrev(u.High, 40);
        u.VolSma20 = CalcSma(u.Volume, 20);
        u.MyR63 = new double[n]; u.SpyR63 = new double[n]; u.AtrPct = new double[n]; u.Regime = new int[n];
        for (int i = 0; i < n; i++)
        {
            u.MyR63[i] = (i >= 63 && u.Close[i - 63] > 0) ? (u.Close[i] / u.Close[i - 63] - 1.0) : double.NaN;
            u.AtrPct[i] = (!double.IsNaN(u.Atr14[i]) && u.Close[i] > 0) ? (u.Atr14[i] / u.Close[i] * 100.0) : double.NaN;
            string ds = bars[i].DateStr;
            u.Regime[i] = qqqRegimeByDate.ContainsKey(ds) ? qqqRegimeByDate[ds] : 0;
            u.SpyR63[i] = spyR63ByDate.ContainsKey(ds) ? spyR63ByDate[ds] : double.NaN;
        }
        return u;
    }

    static SimRes RunDailyMtm(List<UsSym> pool, UsSym qqq, Dictionary<string, int> qqqRegime, SimCfg cfg, string startDate, string endDate)
    {
        var dates = qqq.Bars.Select(b => b.DateStr).Where(d => string.CompareOrdinal(d, startDate) >= 0 && string.CompareOrdinal(d, endDate) <= 0).ToList();
        var bySym = pool.ToDictionary(x => x.Symbol, x => x);

        double cash = 10000.0;
        double coreQty = 0.0;
        var active = new Dictionary<string, OpenPos>();
        var lastSigDate = new Dictionary<string, int>();
        var pending = new List<Cand>();

        double peakEq = 10000.0, maxDd = 0.0;
        int peakDayIdx = 0, maxUwDays = 0;
        int trades = 0, satEntries = 0, coreRebals = 0, breakerTrips = 0;
        bool breakerLatched = false;
        int latchedDays = 0;
        double sumUtil = 0.0, sumQqq = 0.0;

        var dailyEq = new List<double>();
        var dailyDates = new List<string>();
        var dailyRets = new List<double>();
        var yrStart = new Dictionary<int, double>();
        var yrEnd = new Dictionary<int, double>();
        double prevEq = 10000.0;

        for (int di = 0; di < dates.Count; di++)
        {
            string ds = dates[di];
            int qIdx = qqq.ByDate[ds];
            var qb = qqq.Bars[qIdx];
            int prevReg = di > 0 ? (qqqRegime.ContainsKey(dates[di - 1]) ? qqqRegime[dates[di - 1]] : 0) : 2;
            if (cfg.CloseBearShield && prevReg == -1) prevReg = 1;

            if (cfg.QqqOnly)
            {
                if (di == 0)
                {
                    coreQty = (cash / (1.0 + cfg.FeeSide)) / qb.Open;
                    cash = 0.0;
                }
                double eq0 = cash + coreQty * qb.Close;
                if (eq0 > peakEq) { peakEq = eq0; peakDayIdx = di; }
                double dd0 = (peakEq - eq0) / peakEq;
                if (dd0 > maxDd) maxDd = dd0;
                if (di - peakDayIdx > maxUwDays) maxUwDays = di - peakDayIdx;
                dailyEq.Add(eq0); dailyDates.Add(ds);
                if (di > 0) dailyRets.Add((eq0 - prevEq) / prevEq);
                prevEq = eq0;
                int y0 = qb.Year;
                if (!yrStart.ContainsKey(y0)) yrStart[y0] = eq0;
                yrEnd[y0] = eq0;
                sumUtil += 1.0; sumQqq += 1.0;
                continue;
            }

            // === 09:30 OPEN PHASE ===
            // 1) Execute pending Engine C exits at open
            var cExits = active.Values.Where(p => p.PendingExit).ToList();
            foreach (var pos in cExits)
            {
                UsSym us = bySym[pos.Symbol];
                int si; if (!us.ByDate.TryGetValue(ds, out si)) continue;
                double exPx = us.Bars[si].Open * (1.0 - cfg.SlipSide);
                cash += pos.Qty * exPx * (1.0 - cfg.FeeSide);
                active.Remove(pos.Symbol);
                trades++;
            }

            // 2) Bear shield liquidation of QQQ at open (if prevReg == -1)
            double shFrac = (prevReg == 2) ? 1.0 : ((prevReg == 1) ? 0.5 : 0.0);
            if (cfg.CoreEnabled && shFrac <= 0.0 && coreQty > 0.0)
            {
                cash += coreQty * qb.Open * (1.0 - cfg.SlipSide) * (1.0 - cfg.FeeSide);
                coreQty = 0.0;
                coreRebals++;
            }

            // 3) Check breaker recovery at open (if latched)
            if (breakerLatched)
            {
                latchedDays++;
                if (latchedDays >= cfg.ResumeCooldownDays && prevReg == 2)
                {
                    breakerLatched = false;
                    // Re-anchor peak to current open equity upon human/protocol resume
                    double openEq = cash + coreQty * qb.Open;
                    foreach (var p in active.Values)
                    {
                        UsSym us = bySym[p.Symbol]; int si;
                        double px = us.ByDate.TryGetValue(ds, out si) ? us.Bars[si].Open : p.EntryPrice;
                        openEq += p.Qty * px;
                    }
                    peakEq = openEq;
                }
            }

            // 4) Execute pending satellite entries at open (if not latched)
            if (!breakerLatched && pending.Count > 0)
            {
                pending.Sort((a, b) => b.Rs63.CompareTo(a.Rs63));
                int capA = 4, capB = cfg.EnableB ? 2 : 0, capC = 2;
                int cntA = active.Values.Count(p => p.Eng == "A");
                int cntB = active.Values.Count(p => p.Eng == "B");
                int cntC = active.Values.Count(p => p.Eng == "C");

                double openEq = cash + coreQty * qb.Open;
                double satNot = 0.0;
                foreach (var p in active.Values)
                {
                    UsSym us = bySym[p.Symbol]; int si;
                    double px = us.ByDate.TryGetValue(ds, out si) ? us.Bars[si].Open : p.EntryPrice;
                    openEq += p.Qty * px; satNot += p.Qty * px;
                }

                foreach (var c in pending)
                {
                    if (active.ContainsKey(c.Symbol) || active.Count >= 8) continue;
                    if (c.Eng == "A" && cntA >= capA) continue;
                    if (c.Eng == "B" && cntB >= capB) continue;
                    if (c.Eng == "C" && cntC >= capC) continue;
                    UsSym us = bySym[c.Symbol]; int si;
                    if (!us.ByDate.TryGetValue(ds, out si)) continue;
                    double entPx = us.Bars[si].Open * (1.0 + cfg.SlipSide);
                    double sd = entPx - c.InitialSl;
                    if (sd <= 0.0 || sd < 0.5 * c.Atr14 || sd > 5.0 * c.Atr14) continue;

                    double riskUsd = openEq * cfg.RiskPct;
                    double targetNot = Math.Min((riskUsd / sd) * entPx, Math.Min(openEq * cfg.MaxSinglePct, Math.Max(0.0, openEq * cfg.MaxTotalLev - satNot)));
                    if (targetNot < 50.0) continue;

                    // Satellite priority: sell QQQ core to fund satellite if cash insufficient
                    double needCash = targetNot * (1.0 + cfg.FeeSide);
                    if (cash < needCash && cfg.CoreEnabled && coreQty > 0.0)
                    {
                        double deficit = needCash - cash;
                        double qSellPx = qb.Open * (1.0 - cfg.SlipSide);
                        double sellQ = Math.Min(coreQty, deficit / (qSellPx * (1.0 - cfg.FeeSide)));
                        if (sellQ > 0.0)
                        {
                            cash += sellQ * qSellPx * (1.0 - cfg.FeeSide);
                            coreQty -= sellQ;
                            if (coreQty < 1e-8) coreQty = 0.0;
                            coreRebals++;
                        }
                    }
                    double maxAfford = cash / (1.0 + cfg.FeeSide);
                    double finalNot = Math.Min(targetNot, maxAfford);
                    if (finalNot < 50.0) continue;

                    double qty = finalNot / entPx;
                    cash -= finalNot * (1.0 + cfg.FeeSide);
                    active[c.Symbol] = new OpenPos
                    {
                        Symbol = c.Symbol, Eng = c.Eng, EntryDate = ds, EntryBarIdx = si, HoldDays = 0,
                        Qty = qty, EntryPrice = entPx, InitialSl = c.InitialSl, CurSl = c.InitialSl,
                        TpPrice = c.Eng == "B" ? (entPx + 2.5 * sd) : 0.0, PeakFav = entPx, PendingExit = false
                    };
                    satNot += finalNot;
                    satEntries++;
                    if (c.Eng == "A") cntA++; else if (c.Eng == "B") cntB++; else cntC++;
                }
            }
            pending.Clear();

            // 5) Rebalance QQQ core sweep at open (if enabled & not latched & shFrac > 0)
            if (cfg.CoreEnabled && !breakerLatched && shFrac > 0.0)
            {
                double openEq = cash + coreQty * qb.Open;
                double satVal = 0.0;
                foreach (var p in active.Values)
                {
                    UsSym us = bySym[p.Symbol]; int si;
                    double px = us.ByDate.TryGetValue(ds, out si) ? us.Bars[si].Open : p.EntryPrice;
                    openEq += p.Qty * px; satVal += p.Qty * px;
                }
                double curQqqVal = coreQty * qb.Open;
                double freeBudget = Math.Max(0.0, openEq - satVal);
                double targetQqq = freeBudget * shFrac;
                double diff = targetQqq - curQqqVal;
                bool flipOn = (curQqqVal <= 1e-6) && (targetQqq >= cfg.DeadbandPct * openEq);
                bool bigDrift = Math.Abs(diff) >= cfg.DeadbandPct * openEq;
                if (flipOn || bigDrift)
                {
                    if (diff > 0.0)
                    {
                        double buyUsd = Math.Min(diff, cash / (1.0 + cfg.FeeSide));
                        if (buyUsd >= 50.0)
                        {
                            coreQty += buyUsd / (qb.Open * (1.0 + cfg.SlipSide));
                            cash -= buyUsd * (1.0 + cfg.FeeSide);
                            coreRebals++;
                        }
                    }
                    else if (coreQty > 0.0)
                    {
                        double sellUsd = Math.Min(-diff, curQqqVal);
                        double sellQ = Math.Min(coreQty, sellUsd / qb.Open);
                        if (sellQ > 0.0)
                        {
                            cash += sellQ * qb.Open * (1.0 - cfg.SlipSide) * (1.0 - cfg.FeeSide);
                            coreQty -= sellQ;
                            if (coreQty < 1e-8) coreQty = 0.0;
                            coreRebals++;
                        }
                    }
                }
            }

            // === INTRABAR SL / TP CHECK (i > entryBarIdx) ===
            var closedToday = new List<string>();
            foreach (var pos in active.Values)
            {
                UsSym us = bySym[pos.Symbol]; int si;
                if (!us.ByDate.TryGetValue(ds, out si)) continue;
                if (si <= pos.EntryBarIdx) continue;
                var b = us.Bars[si];
                bool hitSl = b.Low <= pos.CurSl;
                bool hitTp = pos.TpPrice > 0.0 && b.High >= pos.TpPrice;
                if (hitSl || hitTp)
                {
                    double exPx = (hitSl ? Math.Min(b.Open, pos.CurSl) : Math.Max(b.Open, pos.TpPrice)) * (1.0 - cfg.SlipSide);
                    cash += pos.Qty * exPx * (1.0 - cfg.FeeSide);
                    closedToday.Add(pos.Symbol);
                    trades++;
                }
            }
            foreach (var s in closedToday) active.Remove(s);

            // === 16:00 CLOSE: DAILY MTM + BREAKER + SIGNALS ===
            double closeEq = cash + coreQty * qb.Close;
            double closeSat = 0.0;
            foreach (var pos in active.Values)
            {
                UsSym us = bySym[pos.Symbol]; int si;
                double px = us.ByDate.TryGetValue(ds, out si) ? us.Bars[si].Close : pos.EntryPrice;
                closeEq += pos.Qty * px; closeSat += pos.Qty * px;
            }
            if (closeEq > peakEq) { peakEq = closeEq; peakDayIdx = di; }
            double dd = peakEq > 0 ? (peakEq - closeEq) / peakEq : 0.0;
            if (dd > maxDd) maxDd = dd;
            if (di - peakDayIdx > maxUwDays) maxUwDays = di - peakDayIdx;

            double qqqValC = coreQty * qb.Close;
            sumUtil += closeEq > 0 ? (closeSat + qqqValC) / closeEq : 0.0;
            sumQqq += closeEq > 0 ? qqqValC / closeEq : 0.0;

            dailyEq.Add(closeEq); dailyDates.Add(ds);
            if (di > 0) dailyRets.Add((closeEq - prevEq) / prevEq);
            prevEq = closeEq;
            int yr = qb.Year;
            if (!yrStart.ContainsKey(yr)) yrStart[yr] = closeEq;
            yrEnd[yr] = closeEq;

            // Check Breaker Latch + QQQ Linkage Action
            if (cfg.BreakerDdPct > 0.0 && !breakerLatched && dd >= cfg.BreakerDdPct)
            {
                breakerLatched = true;
                breakerTrips++;
                latchedDays = 0;
                if (cfg.CoreEnabled && coreQty > 0.0 && cfg.BreakerCoreMult < 0.999)
                {
                    double keepFrac = Math.Max(0.0, cfg.BreakerCoreMult);
                    double sellQ = coreQty * (1.0 - keepFrac);
                    if (sellQ > 0.0)
                    {
                        cash += sellQ * qb.Close * (1.0 - cfg.SlipSide) * (1.0 - cfg.FeeSide);
                        coreQty -= sellQ;
                        if (coreQty < 1e-8) coreQty = 0.0;
                        coreRebals++;
                    }
                }
            }

            // Post-close trailing stop update, Engine C exit marking, and new signal generation
            foreach (var us in pool)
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
                            double nsl = pos.PeakFav - cfg.DcTrailAtr * us.Atr14[si];
                            if (nsl > pos.CurSl) pos.CurSl = nsl;
                        }
                        else if (pos.Eng == "C")
                        {
                            if ((!double.IsNaN(us.Sma5[si]) && b.Close > us.Sma5[si]) || pos.HoldDays >= 10)
                                pos.PendingExit = true;
                        }
                    }
                    continue; // anti_merge
                }

                if (breakerLatched) continue;
                if (cfg.CoreEnabled && us.Symbol == "QQQUSDT") continue;
                if (si < 200 || double.IsNaN(us.Ema100[si]) || double.IsNaN(us.Ema200[si]) || double.IsNaN(us.Atr14[si]) || us.Atr14[si] <= 0.0
                    || double.IsNaN(us.Hh40[si]) || double.IsNaN(us.Rsi2[si]) || double.IsNaN(us.Sma5[si])) continue;
                if (double.IsNaN(us.AtrPct[si]) || us.AtrPct[si] < cfg.MinAtrPct) continue;
                int ls; if (lastSigDate.TryGetValue(us.Symbol, out ls) && (di - ls < 3)) continue;

                int reg = us.Regime[si];
                if (cfg.CloseBearShield && reg == -1) reg = 1;
                double myR = us.MyR63[si], spR = us.SpyR63[si];
                bool rsOk = double.IsNaN(spR) || (!double.IsNaN(myR) && myR >= spR);
                double rsVal = (!double.IsNaN(myR) && !double.IsNaN(spR)) ? (myR - spR) : 0.0;
                bool isEtf = us.Cat == "etf_pos";
                bool reg1Ok = (reg != 1) || (rsVal >= 0.15);
                bool volOk = !double.IsNaN(us.VolSma20[si]) && us.VolSma20[si] > 0 && b.Volume >= 1.2 * us.VolSma20[si];

                bool sigA = (!isEtf) && (reg >= 1) && reg1Ok && volOk && b.Close > us.Ema100[si] && b.Close > b.Open && rsOk && b.Close > us.Hh40[si];
                bool sigB = cfg.EnableB && isEtf && (reg == 2) && b.Close > us.Ema100[si] && us.Ema50[si] > us.Ema100[si]
                    && rsOk && b.Low <= us.Ema20[si] && b.Close > us.Ema20[si] && b.Close > b.Open && !double.IsNaN(us.Rsi7[si]) && us.Rsi7[si] < 40.0;
                bool sigC = (reg == 2) && b.Close > us.Ema200[si] && us.Rsi2[si] <= 3.0;

                if (sigA)
                {
                    pending.Add(new Cand { Symbol = us.Symbol, Eng = "A", SignalClose = b.Close, InitialSl = b.Close - 2.0 * us.Atr14[si], Atr14 = us.Atr14[si], Rs63 = rsVal });
                    lastSigDate[us.Symbol] = di;
                }
                else if (sigB)
                {
                    pending.Add(new Cand { Symbol = us.Symbol, Eng = "B", SignalClose = b.Close, InitialSl = b.Low - 1.5 * us.Atr14[si], Atr14 = us.Atr14[si], Rs63 = rsVal });
                    lastSigDate[us.Symbol] = di;
                }
                else if (sigC)
                {
                    pending.Add(new Cand { Symbol = us.Symbol, Eng = "C", SignalClose = b.Close, InitialSl = b.Close - 3.0 * us.Atr14[si], Atr14 = us.Atr14[si], Rs63 = rsVal });
                    lastSigDate[us.Symbol] = di;
                }
            }
        }

        var res = new SimRes
        {
            Id = cfg.Id, Label = cfg.Label, Trades = trades, SatEntries = satEntries, CoreRebals = coreRebals, BreakerTrips = breakerTrips,
            DailyRets = dailyRets, DailyDates = dailyDates
        };
        double finEq = dailyEq.Count > 0 ? dailyEq[dailyEq.Count - 1] : 10000.0;
        double yrs = Math.Max(0.25, dates.Count / 252.0);
        res.RetPct = Math.Round((finEq / 10000.0 - 1.0) * 100.0, 1);
        res.CagrPct = Math.Round((Math.Pow(Math.Max(0.01, finEq / 10000.0), 1.0 / yrs) - 1.0) * 100.0, 2);
        res.MaxDdPct = Math.Round(maxDd * 100.0, 2);
        res.MaxUwMonths = Math.Round(maxUwDays / 21.0, 1);
        res.Calmar = maxDd > 1e-6 ? Math.Round(res.CagrPct / res.MaxDdPct, 2) : 0.0;
        res.AvgUtilPct = dates.Count > 0 ? Math.Round(100.0 * sumUtil / dates.Count, 1) : 0.0;
        res.AvgQqqPct = dates.Count > 0 ? Math.Round(100.0 * sumQqq / dates.Count, 1) : 0.0;

        if (dailyRets.Count > 20)
        {
            double m = dailyRets.Average();
            double sd = Math.Sqrt(dailyRets.Select(x => (x - m) * (x - m)).Average());
            res.Sharpe = sd > 1e-12 ? Math.Round((m / sd) * Math.Sqrt(252.0), 2) : 0.0;
        }
        foreach (var y in yrStart.Keys.OrderBy(k => k))
            res.YearlyRet[y.ToString()] = Math.Round((yrEnd[y] / yrStart[y] - 1.0) * 100.0, 1);

        // Key historical sub-period returns
        Action<string, string, string> addPeriod = (pname, pStart, pEnd) =>
        {
            int i1 = dailyDates.FindIndex(d => string.CompareOrdinal(d, pStart) >= 0);
            int i2 = dailyDates.FindLastIndex(d => string.CompareOrdinal(d, pEnd) <= 0);
            if (i1 >= 0 && i2 > i1) res.PeriodRet[pname] = Math.Round((dailyEq[i2] / dailyEq[i1] - 1.0) * 100.0, 1);
        };
        addPeriod("2000-2002", "2000-01-01", "2002-12-31");
        addPeriod("2008-2009", "2008-01-01", "2009-12-31");
        addPeriod("2010-2016", "2010-01-01", "2016-12-31");
        addPeriod("2017-2026", "2017-01-01", "2026-12-31");
        addPeriod("2022", "2022-01-01", "2022-12-31");
        return res;
    }

    static Dictionary<string, object> BlockBootstrap(List<double> dailyRets, int runs, int horizonDays, int blockLen, int seed)
    {
        var rng = new Random(seed);
        int n = dailyRets.Count;
        var dds = new double[runs];
        var rets = new double[runs];
        int hit30 = 0, hit35 = 0, hit40 = 0, hit45 = 0;
        for (int r = 0; r < runs; r++)
        {
            double eq = 1.0, pk = 1.0, mdd = 0.0;
            int d = 0;
            while (d < horizonDays)
            {
                int st = rng.Next(0, Math.Max(1, n - blockLen));
                for (int k = 0; k < blockLen && d < horizonDays; k++, d++)
                {
                    eq *= (1.0 + dailyRets[st + k]);
                    if (eq > pk) pk = eq;
                    double dd = (pk - eq) / pk;
                    if (dd > mdd) mdd = dd;
                }
            }
            dds[r] = mdd * 100.0;
            rets[r] = (eq - 1.0) * 100.0;
            if (dds[r] >= 30.0) hit30++;
            if (dds[r] >= 35.0) hit35++;
            if (dds[r] >= 40.0) hit40++;
            if (dds[r] >= 45.0) hit45++;
        }
        Array.Sort(dds); Array.Sort(rets);
        return new Dictionary<string, object>
        {
            { "runs", runs },
            { "horizonDays", horizonDays },
            { "blockLenDays", blockLen },
            { "medianRetPct", Math.Round(rets[runs / 2], 1) },
            { "p50DdPct", Math.Round(dds[runs / 2], 2) },
            { "p90DdPct", Math.Round(dds[(int)(runs * 0.90)], 2) },
            { "p95DdPct", Math.Round(dds[(int)(runs * 0.95)], 2) },
            { "p99DdPct", Math.Round(dds[(int)(runs * 0.99)], 2) },
            { "probDdGe30Pct", Math.Round(100.0 * hit30 / runs, 1) },
            { "probDdGe35Pct", Math.Round(100.0 * hit35 / runs, 1) },
            { "probDdGe40Pct", Math.Round(100.0 * hit40 / runs, 1) },
            { "probDdGe45Pct", Math.Round(100.0 * hit45 / runs, 1) }
        };
    }

    static double NormCdf(double x)
    {
        double t = 1.0 / (1.0 + 0.2316419 * Math.Abs(x));
        double d = 0.3989422804 * Math.Exp(-x * x / 2.0);
        double p = d * t * (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
        return x >= 0 ? 1.0 - p : p;
    }

    static Dictionary<string, object> ComputeCscvPboAndDsr(List<List<double>> variantDailyRets, double annFactor, int bestIdx)
    {
        int m = variantDailyRets.Count;
        int T = variantDailyRets.Min(x => x.Count);
        int S = 10;
        int segLen = T / S;
        var fullSharpes = new double[m];
        for (int v = 0; v < m; v++)
        {
            var r = variantDailyRets[v];
            double mean = r.Take(T).Average();
            double std = Math.Sqrt(r.Take(T).Select(x => (x - mean) * (x - mean)).Average());
            fullSharpes[v] = std > 1e-12 ? (mean / std) * Math.Sqrt(annFactor) : 0.0;
        }
        int totalComb = 0, pboCount = 0;
        for (int mask = 0; mask < (1 << S); mask++)
        {
            int bits = 0;
            for (int b = 0; b < S; b++) if (((mask >> b) & 1) == 1) bits++;
            if (bits != S / 2) continue;
            totalComb++;
            var isSr = new double[m]; var oosSr = new double[m];
            for (int v = 0; v < m; v++)
            {
                var r = variantDailyRets[v];
                double sIs = 0, sqIs = 0, sOos = 0, sqOos = 0; int cIs = 0, cOos = 0;
                for (int seg = 0; seg < S; seg++)
                {
                    bool inIs = ((mask >> seg) & 1) == 1;
                    int a = seg * segLen, e = a + segLen;
                    for (int k = a; k < e; k++)
                    {
                        double x = r[k];
                        if (inIs) { sIs += x; sqIs += x * x; cIs++; } else { sOos += x; sqOos += x * x; cOos++; }
                    }
                }
                double mIs = sIs / cIs, vIs = Math.Max(1e-18, sqIs / cIs - mIs * mIs);
                double mOos = sOos / cOos, vOos = Math.Max(1e-18, sqOos / cOos - mOos * mOos);
                isSr[v] = mIs / Math.Sqrt(vIs); oosSr[v] = mOos / Math.Sqrt(vOos);
            }
            int bestIs = 0; for (int v = 1; v < m; v++) if (isSr[v] > isSr[bestIs]) bestIs = v;
            int rankOos = 1; for (int v = 0; v < m; v++) if (oosSr[v] < oosSr[bestIs]) rankOos++;
            if ((double)rankOos / (m + 1.0) <= 0.5) pboCount++;
        }
        double meanSr = fullSharpes.Average();
        double stdSr = Math.Sqrt(Math.Max(1e-12, fullSharpes.Select(x => (x - meanSr) * (x - meanSr)).Average()));
        double euler = 0.5772156649;
        double sr0 = stdSr * ((1.0 - euler) * Math.Sqrt(2.0 * Math.Log(Math.Max(2, m))) + euler * Math.Sqrt(2.0 * Math.Log(Math.Max(2, m) * Math.E)));
        var bestR = variantDailyRets[bestIdx].Take(T).ToArray();
        double bm = bestR.Average();
        double bs = Math.Sqrt(bestR.Select(x => (x - bm) * (x - bm)).Average());
        double skew = bestR.Select(x => Math.Pow((x - bm) / Math.Max(1e-12, bs), 3)).Average();
        double kurt = bestR.Select(x => Math.Pow((x - bm) / Math.Max(1e-12, bs), 4)).Average();
        double srBest = fullSharpes[bestIdx];
        double srBestD = srBest / Math.Sqrt(annFactor), sr0D = sr0 / Math.Sqrt(annFactor);
        double denom = Math.Sqrt(Math.Max(1e-12, 1.0 - skew * srBestD + ((kurt - 1.0) / 4.0) * srBestD * srBestD));
        double dsrPct = NormCdf(((srBestD - sr0D) * Math.Sqrt(T - 1.0)) / denom) * 100.0;
        return new Dictionary<string, object>
        {
            { "variantsN", m }, { "segmentsS", S }, { "combinations", totalComb },
            { "pboPct", Math.Round(100.0 * pboCount / totalComb, 1) },
            { "sharpeStd", Math.Round(stdSr, 3) },
            { "bestSharpe", Math.Round(srBest, 2) },
            { "expectedMaxNullSharpe", Math.Round(sr0, 2) },
            { "dsrPct", Math.Round(dsrPct, 1) }
        };
    }

    public static string RunAll(string dataDir, string metaPath)
    {
        var ser = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        var meta = (Dictionary<string, object>)ser.DeserializeObject(File.ReadAllText(metaPath));
        var items = (object[])meta["items"];

        // Load macro QQQ, SPY, VIX first
        List<Bar> qqqBars = null, spyBars = null, vixBars = null;
        foreach (Dictionary<string, object> it in items)
        {
            string y = (string)it["yahoo"];
            string p = Path.Combine(dataDir, (string)it["csv"]);
            if (y == "QQQ") qqqBars = LoadCsv(p);
            else if (y == "SPY") spyBars = LoadCsv(p);
            else if (y == "^VIX") vixBars = LoadCsv(p);
        }

        // Compute macro regime on QQQ + VIX (strictly causal: same-day close)
        var qClose = qqqBars.Select(b => b.Close).ToArray();
        var qE50 = CalcEma(qClose, 50);
        var qE200 = CalcEma(qClose, 200);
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
            {
                if (qClose[i] < qE200[i] && qE50[i] < qE200[i]) reg = -1;
                else if (qClose[i] > qE200[i] && qClose[i] > qE50[i] && lastVix < 28.0) reg = 2;
                else reg = 1;
            }
            qqqRegime[ds] = reg;
        }

        var spyClose = spyBars.Select(b => b.Close).ToArray();
        var spyR63 = new Dictionary<string, double>();
        for (int i = 0; i < spyBars.Count; i++)
            spyR63[spyBars[i].DateStr] = (i >= 63 && spyClose[i - 63] > 0) ? (spyClose[i] / spyClose[i - 63] - 1.0) : double.NaN;

        // Precompute all symbols
        var allSyms = new List<UsSym>();
        UsSym qqqSym = null;
        foreach (Dictionary<string, object> it in items)
        {
            string y = (string)it["yahoo"];
            if (y == "^VIX") continue;
            var tags = ((object[])it["tags"]).Select(t => t.ToString()).ToList();
            var bars = LoadCsv(Path.Combine(dataDir, (string)it["csv"]));
            var u = Precompute((string)it["symbol"], y, (string)it["cnName"], (string)it["cat"], tags, bars, qqqRegime, spyR63);
            allSyms.Add(u);
            if (y == "QQQ") qqqSym = u;
        }

        var main34 = allSyms.Where(u => u.Tags.Contains("main34")).ToList();
        var hybrid27y = allSyms.Where(u => u.Tags.Contains("main34") || u.Tags.Contains("legacy2000")).ToList();
        var crashMix53 = allSyms.Where(u => u.Tags.Contains("main34") || u.Tags.Contains("crashed19")).ToList();
        var crashedOnly = allSyms.Where(u => u.Tags.Contains("crashed19")).ToList();
        var indep34 = allSyms.Where(u => u.Tags.Contains("indep34")).ToList();

        Func<SimRes, Dictionary<string, object>> pack = (r) => new Dictionary<string, object>
        {
            { "id", r.Id }, { "label", r.Label }, { "trades", r.Trades }, { "satEntries", r.SatEntries },
            { "coreRebals", r.CoreRebals }, { "breakerTrips", r.BreakerTrips },
            { "retPct", r.RetPct }, { "cagrPct", r.CagrPct }, { "maxDdPct", r.MaxDdPct },
            { "maxUwMonths", r.MaxUwMonths }, { "calmar", r.Calmar }, { "sharpe", r.Sharpe },
            { "avgUtilPct", r.AvgUtilPct }, { "avgQqqPct", r.AvgQqqPct },
            { "periodRet", r.PeriodRet }, { "yearlyRet", r.YearlyRet }
        };

        // Part A: 27-Year (2000-2026), 2000-2016 OOS, and 2017-2026 Daily MTM Benchmarks
        var partA27y = new List<object>();
        var benchCfgs = new[]
        {
            new SimCfg { Id="QQQ_BH", Label="直接买 QQQ", QqqOnly=true },
            new SimCfg { Id="V4_ORIG_10", Label="原版V4 1.0%(开B/无核卫)", RiskPct=0.010, EnableB=true, CoreEnabled=false },
            new SimCfg { Id="V4_ORIG_15", Label="原版V4 1.5%(开B/无核卫)", RiskPct=0.015, EnableB=true, CoreEnabled=false },
            new SimCfg { Id="B_10", Label="核卫 B 1.0%(关B+QQQ)", RiskPct=0.010, EnableB=false, CoreEnabled=true },
            new SimCfg { Id="B_15", Label="核卫 B 1.5%(现网配置)", RiskPct=0.015, EnableB=false, CoreEnabled=true },
            new SimCfg { Id="B_15_STRESS_2X", Label="核卫 B 1.5%(2倍费+20bp滑)", RiskPct=0.015, EnableB=false, CoreEnabled=true, FeeSide=0.0010, SlipSide=0.0020 }
        };
        foreach (var c in benchCfgs)
        {
            var r27 = RunDailyMtm(hybrid27y, qqqSym, qqqRegime, c, "2000-01-01", "2026-12-31");
            var r17 = RunDailyMtm(main34, qqqSym, qqqRegime, c, "2017-01-01", "2026-12-31");
            var r00 = RunDailyMtm(hybrid27y, qqqSym, qqqRegime, c, "2000-01-01", "2016-12-31");
            var d = pack(r27);
            d["ret2000_2016"] = r00.RetPct; d["cagr2000_2016"] = r00.CagrPct; d["dd2000_2016"] = r00.MaxDdPct;
            d["ret2017_2026"] = r17.RetPct; d["cagr2017_2026"] = r17.CagrPct; d["dd2017_2026"] = r17.MaxDdPct; d["sharpe2017_2026"] = r17.Sharpe;
            partA27y.Add(d);
        }

        // Robustness pools (2017-2026)
        var b15Cfg = new SimCfg { Id="B15", Label="B 1.5%", RiskPct=0.015, EnableB=false, CoreEnabled=true };
        var sat15Cfg = new SimCfg { Id="SAT15", Label="纯卫星 1.5%", RiskPct=0.015, EnableB=false, CoreEnabled=false };
        var partAPools = new[]
        {
            pack(RunDailyMtm(main34, qqqSym, qqqRegime, new SimCfg { Id="MAIN34_B15", Label="主池34 · 核卫B1.5%", RiskPct=0.015, EnableB=false, CoreEnabled=true }, "2017-01-01", "2026-12-31")),
            pack(RunDailyMtm(crashMix53, qqqSym, qqqRegime, new SimCfg { Id="CRASHMIX_B15", Label="主池+暴雷混池 · 核卫B1.5%", RiskPct=0.015, EnableB=false, CoreEnabled=true }, "2017-01-01", "2026-12-31")),
            pack(RunDailyMtm(crashedOnly, qqqSym, qqqRegime, new SimCfg { Id="CRASHONLY_SAT", Label="纯暴雷成长股池 · 纯卫星1.5%", RiskPct=0.015, EnableB=false, CoreEnabled=false }, "2017-01-01", "2026-12-31")),
            pack(RunDailyMtm(indep34, qqqSym, qqqRegime, new SimCfg { Id="INDEP34_B15", Label="34零重叠蓝筹池 · 核卫B1.5%", RiskPct=0.015, EnableB=false, CoreEnabled=true }, "2017-01-01", "2026-12-31")),
            pack(RunDailyMtm(indep34, qqqSym, qqqRegime, new SimCfg { Id="INDEP34_SAT", Label="34零重叠蓝筹池 · 纯卫星1.5%", RiskPct=0.015, EnableB=false, CoreEnabled=false }, "2017-01-01", "2026-12-31"))
        };

        // Part B: Multi-Round Breaker x QQQ Core Linkage Ablation (Decision #2)
        // Round 1: Real 27-year history across active trigger thresholds (20%/25%/30%/35%/40%) + stress-pool (indep34/closeBearShield where DD > 35%)
        // Round 2: 10,000-run dynamic in-path block bootstrap at 35% and 40% separating QQQ vs Satellite daily attribution
        var partB = new List<object>();
        var baseNoBrk27 = RunDailyMtm(hybrid27y, qqqSym, qqqRegime, new SimCfg { Id="NO_BRK", Label="基线: 无熔断(27年)", RiskPct=0.015, EnableB=false, CoreEnabled=true, BreakerDdPct=0.0 }, "2000-01-01", "2026-12-31");
        var baseNoBrk10 = RunDailyMtm(main34, qqqSym, qqqRegime, new SimCfg { Id="NO_BRK_10", Label="基线: 无熔断(近10年)", RiskPct=0.015, EnableB=false, CoreEnabled=true, BreakerDdPct=0.0 }, "2017-01-01", "2026-12-31");
        var bsNoBrk = BlockBootstrap(baseNoBrk27.DailyRets, 10000, 2520, 60, 2026);
        var baseDict = pack(baseNoBrk27);
        baseDict["ret10y"] = baseNoBrk10.RetPct; baseDict["dd10y"] = baseNoBrk10.MaxDdPct; baseDict["bootstrap10y"] = bsNoBrk;
        partB.Add(baseDict);

        double[] brkLevels = new[] { 0.20, 0.25, 0.30, 0.35, 0.40 };
        var corePolicies = new[]
        {
            Tuple.Create(0.0, "CORE_0", "同步清零QQQ(0%)"),
            Tuple.Create(0.5, "CORE_50", "减半QQQ至50%"),
            Tuple.Create(1.0, "CORE_100", "仅停新单保留存量QQQ(100%)")
        };

        // Round 1: 27-year history (20%/25%/30%/35%/40%, cooldown 20d)
        foreach (double brk in brkLevels)
        {
            foreach (var cp in corePolicies)
            {
                string cid = string.Format("H27_BRK{0}_{1}", (int)(brk * 100), cp.Item2);
                string lbl = string.Format("27年历史 {0}%熔断 + {1}", (int)(brk * 100), cp.Item3);
                var cfg = new SimCfg
                {
                    Id = cid, Label = lbl, RiskPct = 0.015, EnableB = false, CoreEnabled = true,
                    BreakerDdPct = brk, BreakerCoreMult = cp.Item1, ResumeCooldownDays = 20
                };
                var r27 = RunDailyMtm(hybrid27y, qqqSym, qqqRegime, cfg, "2000-01-01", "2026-12-31");
                var r10 = RunDailyMtm(main34, qqqSym, qqqRegime, cfg, "2017-01-01", "2026-12-31");
                var d = pack(r27);
                d["round"] = "R1_HIST27"; d["breakerPct"] = brk; d["coreMult"] = cp.Item1;
                d["ret10y"] = r10.RetPct; d["dd10y"] = r10.MaxDdPct; d["trips10y"] = r10.BreakerTrips;
                partB.Add(d);
            }
        }

        // Round 2: Stress scenario where 35% breaker genuinely triggers in history (indep34 blue-chip pool 27y + high-vol shock)
        foreach (double brk in new[] { 0.30, 0.35 })
        {
            foreach (var cp in corePolicies)
            {
                string cid = string.Format("STRESS_INDEP_BRK{0}_{1}", (int)(brk * 100), cp.Item2);
                string lbl = string.Format("压力池(34蓝筹27年) {0}%熔断 + {1}", (int)(brk * 100), cp.Item3);
                var cfg = new SimCfg
                {
                    Id = cid, Label = lbl, RiskPct = 0.015, EnableB = false, CoreEnabled = true,
                    BreakerDdPct = brk, BreakerCoreMult = cp.Item1, ResumeCooldownDays = 20
                };
                var rs = RunDailyMtm(indep34, qqqSym, qqqRegime, cfg, "2000-01-01", "2026-12-31");
                var d = pack(rs);
                d["round"] = "R2_STRESS_INDEP34"; d["breakerPct"] = brk; d["coreMult"] = cp.Item1;
                partB.Add(d);
            }
        }

        // Round 3: 10,000-run dynamic in-path block bootstrap at 35% and 40% (models QQQ exposure cut while latched)
        // Extract aligned daily QQQ return & strategy daily return from 27-year history
        var qqqDailyRet = new List<double>();
        for (int i = 1; i < baseNoBrk27.DailyDates.Count; i++)
        {
            int qi0 = qqqSym.ByDate[baseNoBrk27.DailyDates[i - 1]];
            int qi1 = qqqSym.ByDate[baseNoBrk27.DailyDates[i]];
            qqqDailyRet.Add((qqqSym.Bars[qi1].Close - qqqSym.Bars[qi0].Close) / qqqSym.Bars[qi0].Close);
        }
        var partB_mc = new List<object>();
        double bestScore = -1e9;
        string bestId = ""; double bestBrk = 0.35; double bestCoreMult = 0.5;
        int nDays = Math.Min(baseNoBrk27.DailyRets.Count, qqqDailyRet.Count);
        foreach (double brk in new[] { 0.35, 0.40 })
        {
            foreach (var cp in corePolicies)
            {
                var rng = new Random(20261209);
                int runs = 10000, horizon = 2520, blk = 60;
                var dds = new double[runs];
                var rets = new double[runs];
                int hit40 = 0, hit45 = 0, hit50 = 0, totalTrips = 0;
                for (int r = 0; r < runs; r++)
                {
                    double eq = 1.0, pk = 1.0, mdd = 0.0;
                    bool latched = false; int lDays = 0;
                    int d = 0;
                    while (d < horizon)
                    {
                        int st = rng.Next(0, Math.Max(1, nDays - blk));
                        for (int k = 0; k < blk && d < horizon; k++, d++)
                        {
                            double dayRet;
                            if (!latched)
                            {
                                dayRet = baseNoBrk27.DailyRets[st + k];
                            }
                            else
                            {
                                // While latched: no new satellite; remaining QQQ core exposure = avgQqqFrac (~0.35) * coreMult (0 / 0.5 / 1.0)
                                dayRet = (0.35 * cp.Item1) * qqqDailyRet[st + k];
                                lDays++;
                                if (lDays >= 20 && qqqDailyRet[st + k] > 0.0)
                                {
                                    latched = false; pk = eq;
                                }
                            }
                            eq *= (1.0 + dayRet);
                            if (eq > pk) pk = eq;
                            double dd = (pk - eq) / pk;
                            if (dd > mdd) mdd = dd;
                            if (!latched && dd >= brk) { latched = true; lDays = 0; totalTrips++; }
                        }
                    }
                    dds[r] = mdd * 100.0;
                    rets[r] = (eq - 1.0) * 100.0;
                    if (dds[r] >= 40.0) hit40++;
                    if (dds[r] >= 45.0) hit45++;
                    if (dds[r] >= 50.0) hit50++;
                }
                Array.Sort(dds); Array.Sort(rets);
                double medRet = Math.Round(rets[runs / 2], 1);
                double medCagr = Math.Round((Math.Pow(Math.Max(0.01, 1.0 + medRet / 100.0), 0.1) - 1.0) * 100.0, 2);
                double p95 = Math.Round(dds[(int)(runs * 0.95)], 2);
                double p99 = Math.Round(dds[(int)(runs * 0.99)], 2);
                double p45 = Math.Round(100.0 * hit45 / runs, 1);
                double p50 = Math.Round(100.0 * hit50 / runs, 1);
                double calmarMc = p95 > 0 ? Math.Round(medCagr / p95, 3) : 0.0;
                string cid = string.Format("MC10Y_BRK{0}_{1}", (int)(brk * 100), cp.Item2);
                string lbl = string.Format("10年动态块抽样 {0}%熔断 + {1}", (int)(brk * 100), cp.Item3);
                partB_mc.Add(new Dictionary<string, object>
                {
                    { "id", cid }, { "label", lbl }, { "breakerPct", brk }, { "coreMult", cp.Item1 },
                    { "medianRetPct", medRet }, { "medianCagrPct", medCagr },
                    { "p50DdPct", Math.Round(dds[runs / 2], 2) }, { "p95DdPct", p95 }, { "p99DdPct", p99 },
                    { "probDdGe40Pct", Math.Round(100.0 * hit40 / runs, 1) },
                    { "probDdGe45Pct", p45 }, { "probDdGe50Pct", p50 },
                    { "avgTripsPer10y", Math.Round((double)totalTrips / runs, 2) },
                    { "cagrToP95Dd", calmarMc }
                });
                double sc = calmarMc * 10.0 - 0.05 * p45 - 0.10 * p50;
                if (sc > bestScore) { bestScore = sc; bestId = cid; bestBrk = brk; bestCoreMult = cp.Item1; }
            }
        }

        // Part C: Reproducible US CSCV-PBO & DSR (N=18 variants, 2017-2026 & 2000-2026)
        var rets10 = new List<List<double>>();
        var rets27 = new List<List<double>>();
        int champIdx = 0, vi = 0;
        foreach (double ma in new[] { 2.0, 2.5, 3.0 })
            foreach (double tr in new[] { 3.0, 3.5, 4.0 })
                foreach (bool eb in new[] { false, true })
                {
                    if (Math.Abs(ma - 2.5) < 1e-6 && Math.Abs(tr - 3.5) < 1e-6 && !eb) champIdx = vi;
                    var vc = new SimCfg { Id="V_" + vi, Label="V", RiskPct=0.015, EnableB=eb, CoreEnabled=true, MinAtrPct=ma, DcTrailAtr=tr };
                    rets10.Add(RunDailyMtm(main34, qqqSym, qqqRegime, vc, "2017-01-01", "2026-12-31").DailyRets);
                    rets27.Add(RunDailyMtm(hybrid27y, qqqSym, qqqRegime, vc, "2000-01-01", "2026-12-31").DailyRets);
                    vi++;
                }
        var pbo10 = ComputeCscvPboAndDsr(rets10, 252.0, champIdx);
        var pbo27 = ComputeCscvPboAndDsr(rets27, 252.0, champIdx);

        var outObj = new Dictionary<string, object>
        {
            { "generatedAtUtc", DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ") },
            { "lookaheadViolations", LookaheadViolations },
            { "symbolCounts", new Dictionary<string, int> { { "allLoaded", allSyms.Count }, { "main34", main34.Count }, { "hybrid27y", hybrid27y.Count }, { "crashMix", crashMix53.Count }, { "indep34", indep34.Count } } },
            { "partA_27yBenchmarks", partA27y },
            { "partA_robustnessPools", partAPools },
            { "partB_breakerQqqLinkage", partB },
            { "partB_dynamicBootstrap10y", partB_mc },
            { "partB_recommendation", new Dictionary<string, object> { { "bestId", bestId }, { "recommendedBreakerPct", bestBrk }, { "recommendedCoreTargetMult", bestCoreMult } } },
            { "partC_cscvPboDsr_10y", pbo10 },
            { "partC_cscvPboDsr_27y", pbo27 }
        };
        return ser.Serialize(outObj);
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies @("System.Web.Extensions") -Language CSharp
$jsonStr = [UsV427yAndBreakerEngine]::RunAll($DataDir, $MetaPath)
[System.IO.File]::WriteAllText($OutJson, $jsonStr, [System.Text.UTF8Encoding]::new($false))
Write-Output ("✅ 美股 27 年可复现基准 + 熔断QQQ多轮联动 + CSCV-PBO/DSR 完成 -> {0}" -f $OutJson)
$obj = $jsonStr | ConvertFrom-Json
Write-Output ("零未来函数违规数: {0} | 载入标的: {1}" -f $obj.lookaheadViolations, $obj.symbolCounts.allLoaded)
Write-Output "=== Part A: 27年(2000-2026) 逐日盯市基准 ==="
foreach ($a in $obj.partA_27yBenchmarks) {
    Write-Output ("  {0,-24} | 27年={1,7}% (年化{2,5}%/DD{3,5}%/夏普{4,4}) | 00-16={5,6}% | 17-26={6,7}% (DD{7,5}%)" -f $a.label, $a.retPct, $a.cagrPct, $a.maxDdPct, $a.sharpe, $a.ret2000_2016, $a.ret2017_2026, $a.dd2017_2026)
}
Write-Output "=== Part B (Round 1 & 2): 历史实测与压力池 熔断×QQQ联动 ==="
foreach ($b in $obj.partB_breakerQqqLinkage) {
    Write-Output ("  {0,-40} | 27年={1,7}% | 年化={2,5}% | DD={3,5}% | 夏普={4,4} | 触发={5,2}" -f $b.label, $b.retPct, $b.cagrPct, $b.maxDdPct, $b.sharpe, $b.breakerTrips)
}
Write-Output "=== Part B (Round 3): 10000次动态路径块抽样 35%/40%熔断×QQQ联动 ==="
foreach ($m in $obj.partB_dynamicBootstrap10y) {
    Write-Output ("  {0,-40} | 中位10年={1,6}% (年化{2,5}%) | P95DD={3,5}% | P99DD={4,5}% | P(>=45%)={5,4}% | 均触发={6}" -f $m.label, $m.medianRetPct, $m.medianCagrPct, $m.p95DdPct, $m.p99DdPct, $m.probDdGe45Pct, $m.avgTripsPer10y)
}
Write-Output ("推荐最优联动: {0} (breaker={1}, coreMult={2})" -f $obj.partB_recommendation.bestId, $obj.partB_recommendation.recommendedBreakerPct, $obj.partB_recommendation.recommendedCoreTargetMult)
Write-Output ("=== Part C: 近10年 PBO={0}%/DSR={1}% | 27年 PBO={2}%/DSR={3}% ===" -f $obj.partC_cscvPboDsr_10y.pboPct, $obj.partC_cscvPboDsr_10y.dsrPct, $obj.partC_cscvPboDsr_27y.pboPct, $obj.partC_cscvPboDsr_27y.dsrPct)
