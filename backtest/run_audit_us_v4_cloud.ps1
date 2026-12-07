# 美股云端落地策略（SOP_US_v4 B 1.5% 核卫机器人 + TradingView 测试版4）独立洁净室取证审计引擎
# 绝不修改既有数据、源码或报告；仅输出量化取证 JSON：backtest/results_audit_us_v4_cloud.json
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_audit_us_v4_cloud.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataRoot    = Join-Path $BacktestDir "data"
$MetaPath    = Join-Path $DataRoot "us_v2_expand\meta_37.json"
$OutJson     = Join-Path $BacktestDir "results_audit_us_v4_cloud.json"

if (-not (Test-Path $MetaPath)) { throw "未找到元数据: $MetaPath" }

$csCode = @'
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;

public class UsV4CloudAuditEngine
{
    public class Bar
    {
        public long OpenTime, CloseTime;
        public string DateStr;
        public int Year, YmKey;
        public double Open, High, Low, Close, Volume;
    }

    public class UsPre
    {
        public string Symbol, CnName, Cat;
        public List<Bar> Bars;
        public int N;
        public double[] Close, High, Low, Volume, Sma5, Ema20, Ema50, Ema100, Ema200, Atr14, Rsi2, Rsi7, Hh40, VolSma20, MyR63, SpyR63, AtrPct;
        public int[] Regime;
        public Dictionary<string, int> ByDate = new Dictionary<string, int>();
    }

    public class TradeRec
    {
        public string Symbol, Eng, EntryDate, ExitDate;
        public double EntryPrice, ExitPrice, Qty, Pnl, GrossR;
    }

    public class OpenPos
    {
        public string Symbol, Eng, EntryDate;
        public int EntryBarIdx, HoldDays;
        public double Qty, EntryPrice, InitialSl, CurSl, TpPrice, PeakFav, RiskDist;
        public bool PendingExit;
    }

    public class Cand
    {
        public string Symbol, Eng, SignalDate;
        public double SignalClose, InitialSl, Atr14, Rs63;
    }

    public class DmCfg
    {
        public string Id, Label;
        public double RiskPct = 0.015;
        public double MaxSinglePct = 0.50;
        public double MaxTotalLev = 1.0;
        public bool EnableB = false;
        public bool CoreEnabled = true;
        public string CoreSymbol = "QQQUSDT";
        public double DeadbandPct = 0.05;
        public double FeeSide = 0.0005;      // 0.05% per side = 0.10% RT
        public double GapSlipFrac = 1.0;     // 100% overnight gap slip for US equity spot
        public bool VixLag1Day = false;      // Simulate FRED VIXCLS T+1 lag bug
        public bool LiveSameDayPostClose = false; // Simulate bot/runner.py i >= posEb same-day post_close
        public bool QqqBuyHoldOnly = false;
    }

    public class DmResult
    {
        public string Id, Label;
        public int Trades, SatEntries, CoreRebals, VixMismatchDays;
        public double RetPct, CagrPct, MaxDdPct, MaxUwMonths, Calmar, Sharpe;
        public double AvgUtilPct, AvgQqqPct, MaxGrossLev;
        public Dictionary<string, double> YearlyRet = new Dictionary<string, double>();
        public List<TradeRec> TradeList;
        public List<Tuple<string, double>> DailyEq;
        public Dictionary<int, List<double>> DailyRetsByMonth;
    }

    static List<Bar> LoadCsv(string path, string truncateOnOrAfterDate)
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
            string dstr = dt.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
            if (!string.IsNullOrEmpty(truncateOnOrAfterDate) && string.CompareOrdinal(dstr, truncateOnOrAfterDate) >= 0) continue;
            double vol = 0.0;
            double.TryParse(p[6], NumberStyles.Any, CultureInfo.InvariantCulture, out vol);
            list.Add(new Bar
            {
                OpenTime = ot, CloseTime = ct, DateStr = dstr,
                Year = dt.Year, YmKey = dt.Year * 100 + dt.Month,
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

    static double[] AlignByDate(List<Bar> target, List<Bar> srcBars, double[] srcVals, bool lag1Day)
    {
        int n = target.Count; var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        int j = -1;
        for (int i = 0; i < n; i++)
        {
            string dt = target[i].DateStr;
            while (j + 1 < srcBars.Count && (lag1Day ? string.CompareOrdinal(srcBars[j + 1].DateStr, dt) < 0 : string.CompareOrdinal(srcBars[j + 1].DateStr, dt) <= 0)) j++;
            if (j >= 0) res[i] = srcVals[j];
        }
        return res;
    }

    static Tuple<List<UsPre>, UsPre, int> BuildUniverse(string dataRoot, string metaPath, string truncateDate, bool vixLag1Day)
    {
        var jss = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        var meta = jss.Deserialize<Dictionary<string, object>>(File.ReadAllText(metaPath));
        var items = (IEnumerable)meta["items"];
        var vixObj = (Dictionary<string, object>)meta["vix"];
        var vixBars = LoadCsv(Path.Combine(dataRoot, Path.Combine((string)vixObj["dir"], (string)vixObj["csv"])), truncateDate);

        List<Bar> qqqBars = null, spyBars = null;
        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"];
            string p = Path.Combine(dataRoot, Path.Combine((string)it["dir"], (string)it["csv"]));
            if (sym == "QQQUSDT") qqqBars = LoadCsv(p, truncateDate);
            if (sym == "SPYUSDT") spyBars = LoadCsv(p, truncateDate);
        }

        var qClose = qqqBars.Select(b => b.Close).ToArray();
        var qE50 = CalcEma(qClose, 50); var qE200 = CalcEma(qClose, 200);
        var vRaw = vixBars.Select(b => b.Close).ToArray();
        var vAligned = AlignByDate(qqqBars, vixBars, vRaw, vixLag1Day);
        var vAlignedTrue = AlignByDate(qqqBars, vixBars, vRaw, false);
        var qReg = new double[qqqBars.Count];
        int vixMismatch = 0;
        for (int i = 0; i < qqqBars.Count; i++)
        {
            if (double.IsNaN(qE50[i]) || double.IsNaN(qE200[i])) { qReg[i] = 2; continue; }
            bool bear = (qClose[i] < qE200[i] && qE50[i] < qE200[i]);
            bool vHigh = !double.IsNaN(vAligned[i]) && vAligned[i] >= 28.0;
            bool vHighTrue = !double.IsNaN(vAlignedTrue[i]) && vAlignedTrue[i] >= 28.0;
            bool sbull = (qClose[i] > qE50[i] && qE50[i] > qE200[i] && !vHigh);
            bool sbullTrue = (qClose[i] > qE50[i] && qE50[i] > qE200[i] && !vHighTrue);
            int reg = bear ? -1 : (sbull ? 2 : 1);
            int regTrue = bear ? -1 : (sbullTrue ? 2 : 1);
            if (reg != regTrue && qqqBars[i].Year >= 2017) vixMismatch++;
            qReg[i] = reg;
        }
        var sClose = spyBars.Select(b => b.Close).ToArray();
        var sR63 = new double[spyBars.Count];
        for (int i = 0; i < spyBars.Count; i++) sR63[i] = (i >= 63 && sClose[i - 63] > 0) ? (sClose[i] / sClose[i - 63] - 1.0) : double.NaN;

        var pres = new List<UsPre>();
        UsPre qqqPre = null;
        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"], cn = (string)it["cnName"], cat = (string)it["cat"];
            if (cat == "etf_inv" || cat == "gold") continue;
            string p = Path.Combine(dataRoot, Path.Combine((string)it["dir"], (string)it["csv"]));
            var bars = LoadCsv(p, truncateDate); int n = bars.Count;
            var cl = bars.Select(b => b.Close).ToArray();
            var hi = bars.Select(b => b.High).ToArray();
            var lo = bars.Select(b => b.Low).ToArray();
            var vl = bars.Select(b => b.Volume).ToArray();
            var atr = CalcAtr(bars, 14);
            var atrPct = new double[n]; var myR63 = new double[n];
            var byDate = new Dictionary<string, int>(n);
            for (int i = 0; i < n; i++)
            {
                byDate[bars[i].DateStr] = i;
                atrPct[i] = (!double.IsNaN(atr[i]) && cl[i] > 0) ? (atr[i] / cl[i]) : 0.0;
                myR63[i] = (i >= 63 && cl[i - 63] > 0) ? (cl[i] / cl[i - 63] - 1.0) : double.NaN;
            }
            var regD = AlignByDate(bars, qqqBars, qReg, false);
            var regI = new int[n];
            for (int i = 0; i < n; i++) regI[i] = double.IsNaN(regD[i]) ? 2 : (int)Math.Round(regD[i]);
            var pre = new UsPre
            {
                Symbol = sym, CnName = cn, Cat = cat, Bars = bars, N = n,
                Close = cl, High = hi, Low = lo, Volume = vl,
                Sma5 = CalcSma(cl, 5), Ema20 = CalcEma(cl, 20), Ema50 = CalcEma(cl, 50),
                Ema100 = CalcEma(cl, 100), Ema200 = CalcEma(cl, 200),
                Atr14 = atr, Rsi2 = CalcRsi(cl, 2), Rsi7 = CalcRsi(cl, 7),
                Hh40 = CalcHighestPrev(hi, 40), VolSma20 = CalcSma(vl, 20),
                MyR63 = myR63, SpyR63 = AlignByDate(bars, spyBars, sR63, false), AtrPct = atrPct, Regime = regI,
                ByDate = byDate
            };
            pres.Add(pre);
            if (sym == "QQQUSDT") qqqPre = pre;
        }
        return Tuple.Create(pres, qqqPre, vixMismatch);
    }

    static DmResult RunDailyMtm(DmCfg cfg, List<UsPre> pres, UsPre qqqPre, int vixMismatch, string startDate, string endDate)
    {
        var preMap = pres.ToDictionary(x => x.Symbol, x => x);
        var dates = qqqPre.Bars.Where(b => string.CompareOrdinal(b.DateStr, startDate) >= 0 && string.CompareOrdinal(b.DateStr, endDate) <= 0)
                               .Select(b => b.DateStr).ToList();

        double cash = 10000.0;
        double coreQty = 0.0;
        var openMap = new Dictionary<string, OpenPos>();
        var pendingCands = new List<Cand>();
        var lastSigIdx = new Dictionary<string, int>();
        var trades = new List<TradeRec>();
        var dailyEq = new List<Tuple<string, double>>();
        var dailyRetsByMonth = new Dictionary<int, List<double>>();
        var yearEndEq = new Dictionary<int, double>();

        int lastMacroRegime = 2;
        int satEntries = 0, coreRebals = 0;
        double peakEq = 10000.0, maxDd = 0.0, sumUtil = 0.0, sumQqq = 0.0, maxLev = 0.0;
        int daysCount = 0;

        if (cfg.QqqBuyHoldOnly)
        {
            double p0 = qqqPre.Bars[qqqPre.ByDate[dates[0]]].Close;
            double shares = 10000.0 / p0;
            foreach (var d in dates)
            {
                var qb = qqqPre.Bars[qqqPre.ByDate[d]];
                double eq = shares * qb.Close;
                if (eq > peakEq) peakEq = eq;
                double dd = (peakEq - eq) / peakEq;
                if (dd > maxDd) maxDd = dd;
                if (dailyEq.Count > 0)
                {
                    double prev = dailyEq[dailyEq.Count - 1].Item2;
                    if (!dailyRetsByMonth.ContainsKey(qb.YmKey)) dailyRetsByMonth[qb.YmKey] = new List<double>();
                    dailyRetsByMonth[qb.YmKey].Add(eq / prev - 1.0);
                }
                dailyEq.Add(Tuple.Create(d, eq));
                yearEndEq[qb.Year] = eq;
                sumUtil += 1.0; sumQqq += 1.0; maxLev = 1.0; daysCount++;
            }
            return FinalizeMetrics(cfg, dates, dailyEq, dailyRetsByMonth, yearEndEq, trades, satEntries, coreRebals, vixMismatch, maxDd, sumUtil, sumQqq, maxLev, daysCount);
        }

        // Initialize lastMacroRegime from day before startDate if available
        int firstQIdx = qqqPre.ByDate[dates[0]];
        if (firstQIdx > 0) lastMacroRegime = qqqPre.Regime[firstQIdx - 1];

        foreach (var d in dates)
        {
            int qIdx = qqqPre.ByDate[d];
            var qBar = qqqPre.Bars[qIdx];

            // --- MORNING 09:32 ET (OPEN) ---
            // 1) Engine C pending exits at open
            var cExits = openMap.Values.Where(p => p.PendingExit).ToList();
            foreach (var p in cExits)
            {
                var pre = preMap[p.Symbol];
                int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                double exPx = pre.Bars[bi].Open;
                double gross = p.Qty * (exPx - p.EntryPrice);
                double fee = p.Qty * exPx * cfg.FeeSide;
                cash += p.Qty * exPx - fee;
                trades.Add(new TradeRec { Symbol = p.Symbol, Eng = p.Eng, EntryDate = p.EntryDate, ExitDate = d, EntryPrice = p.EntryPrice, ExitPrice = exPx, Qty = p.Qty, Pnl = gross - p.Qty * (p.EntryPrice + exPx) * cfg.FeeSide, GrossR = (exPx - p.EntryPrice) / p.RiskDist });
                openMap.Remove(p.Symbol);
            }

            // 2) Core bear shield liquidation at open (using T-1 lastMacroRegime)
            double shieldFrac = lastMacroRegime == 2 ? 1.0 : (lastMacroRegime == 1 ? 0.5 : 0.0);
            if (cfg.CoreEnabled && shieldFrac <= 0.0 && coreQty > 0.0)
            {
                double fee = coreQty * qBar.Open * cfg.FeeSide;
                cash += coreQty * qBar.Open - fee;
                coreQty = 0.0;
                coreRebals++;
            }

            // 3) Pending satellite entries at open (ranked by RS63, satellite-first cash trim from QQQ)
            if (pendingCands.Count > 0)
            {
                pendingCands.Sort((a, b) => b.Rs63.CompareTo(a.Rs63));
                int capA = 4, capB = cfg.EnableB ? 2 : 0, capC = 2;
                foreach (var cand in pendingCands)
                {
                    if (openMap.ContainsKey(cand.Symbol) || openMap.Count >= 8) continue;
                    int cA = 0, cB = 0, cC = 0;
                    foreach (var op in openMap.Values) { if (op.Eng == "A") cA++; else if (op.Eng == "B") cB++; else cC++; }
                    if (cand.Eng == "A" && cA >= capA) continue;
                    if (cand.Eng == "B" && cB >= capB) continue;
                    if (cand.Eng == "C" && cC >= capC) continue;

                    var pre = preMap[cand.Symbol];
                    int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                    double openPx = pre.Bars[bi].Open;
                    double sd = openPx - cand.InitialSl;
                    if (sd <= 0.0 || sd < 0.5 * cand.Atr14 || sd > 5.0 * cand.Atr14) continue;

                    // Live MTM equity at open
                    double satValOpen = 0.0;
                    foreach (var op in openMap.Values)
                    {
                        var opPre = preMap[op.Symbol];
                        int obi;
                        double opPx = opPre.ByDate.TryGetValue(d, out obi) ? opPre.Bars[obi].Open : op.EntryPrice;
                        satValOpen += op.Qty * opPx;
                    }
                    double coreValOpen = coreQty * qBar.Open;
                    double eqOpen = cash + satValOpen + coreValOpen;

                    double rUsd = eqOpen * cfg.RiskPct;
                    double rawNot = (rUsd / sd) * openPx;
                    double capSingle = eqOpen * cfg.MaxSinglePct;
                    double capPort = Math.Max(0.0, eqOpen * cfg.MaxTotalLev - satValOpen);
                    double targetNot = Math.Min(rawNot, Math.Min(capSingle, capPort));
                    if (targetNot < 20.0) continue;

                    // Satellite-first cash trim from QQQ core if cash insufficient
                    double needCash = targetNot * (1.0 + cfg.FeeSide);
                    if (cfg.CoreEnabled && cash < needCash && coreQty > 0.0)
                    {
                        double deficit = needCash - cash;
                        double sellQty = Math.Min(coreQty, (deficit / qBar.Open) / (1.0 - cfg.FeeSide));
                        double feeSell = sellQty * qBar.Open * cfg.FeeSide;
                        cash += sellQty * qBar.Open - feeSell;
                        coreQty -= sellQty;
                        if (coreQty < 1e-8) coreQty = 0.0;
                        coreRebals++;
                    }
                    double maxAffordable = cash / (1.0 + cfg.FeeSide);
                    if (targetNot > maxAffordable) targetNot = maxAffordable;
                    if (targetNot < 20.0) continue;

                    double qty = targetNot / openPx;
                    double feeBuy = targetNot * cfg.FeeSide;
                    cash -= (targetNot + feeBuy);
                    openMap[cand.Symbol] = new OpenPos
                    {
                        Symbol = cand.Symbol, Eng = cand.Eng, EntryDate = d, EntryBarIdx = bi, HoldDays = 0,
                        Qty = qty, EntryPrice = openPx, InitialSl = cand.InitialSl, CurSl = cand.InitialSl,
                        TpPrice = cand.Eng == "B" ? (openPx + 2.5 * sd) : double.NaN,
                        PeakFav = openPx, RiskDist = sd, PendingExit = false
                    };
                    satEntries++;
                }
                pendingCands.Clear();
            }

            // 4) Core sweep rebalance at open (5% deadband, zero leverage <= 1.0x)
            if (cfg.CoreEnabled && shieldFrac > 0.0)
            {
                double satValOpen = 0.0;
                foreach (var op in openMap.Values)
                {
                    var opPre = preMap[op.Symbol];
                    int obi;
                    double opPx = opPre.ByDate.TryGetValue(d, out obi) ? opPre.Bars[obi].Open : op.EntryPrice;
                    satValOpen += op.Qty * opPx;
                }
                double coreValOpen = coreQty * qBar.Open;
                double eqOpen = cash + satValOpen + coreValOpen;
                double freeBudget = Math.Max(0.0, eqOpen - satValOpen);
                double targetQqq = freeBudget * shieldFrac;
                double diff = targetQqq - coreValOpen;
                bool flipOn = (coreValOpen <= 1e-6) && (targetQqq >= cfg.DeadbandPct * eqOpen);
                bool bigDrift = Math.Abs(diff) >= cfg.DeadbandPct * eqOpen;
                if (flipOn || bigDrift)
                {
                    if (diff > 0.0)
                    {
                        double buyUsd = Math.Min(diff, cash / (1.0 + cfg.FeeSide));
                        if (buyUsd >= 20.0)
                        {
                            coreQty += buyUsd / qBar.Open;
                            cash -= buyUsd * (1.0 + cfg.FeeSide);
                            coreRebals++;
                        }
                    }
                    else if (diff < 0.0 && coreQty > 0.0)
                    {
                        double sellQty = Math.Min(coreQty, (-diff) / qBar.Open);
                        double proceeds = sellQty * qBar.Open;
                        cash += proceeds * (1.0 - cfg.FeeSide);
                        coreQty -= sellQty;
                        if (coreQty < 1e-8) coreQty = 0.0;
                        coreRebals++;
                    }
                }
            }

            // --- INTRADAY / POST-CLOSE 16:05 ET ---
            // 5) Check SL/TP hits & post-close trailing/exit management
            var toClose = new List<string>();
            foreach (var kv in openMap)
            {
                var p = kv.Value;
                var pre = preMap[p.Symbol];
                int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                bool isEntryDay = (bi == p.EntryBarIdx);
                var bar = pre.Bars[bi];
                bool closed = false; double exPx = double.NaN;

                if (!isEntryDay)
                {
                    if (bar.Open <= p.CurSl || bar.Low <= p.CurSl)
                    {
                        exPx = (bar.Open <= p.CurSl) ? (p.CurSl - cfg.GapSlipFrac * (p.CurSl - bar.Open)) : p.CurSl;
                        closed = true;
                    }
                    else if (p.Eng == "B" && !double.IsNaN(p.TpPrice) && (bar.Open >= p.TpPrice || bar.High >= p.TpPrice))
                    {
                        exPx = (bar.Open >= p.TpPrice) ? bar.Open : p.TpPrice;
                        closed = true;
                    }
                }

                if (closed)
                {
                    double fee = p.Qty * exPx * cfg.FeeSide;
                    cash += p.Qty * exPx - fee;
                    trades.Add(new TradeRec { Symbol = p.Symbol, Eng = p.Eng, EntryDate = p.EntryDate, ExitDate = d, EntryPrice = p.EntryPrice, ExitPrice = exPx, Qty = p.Qty, Pnl = p.Qty * (exPx - p.EntryPrice) - p.Qty * (p.EntryPrice + exPx) * cfg.FeeSide, GrossR = (exPx - p.EntryPrice) / p.RiskDist });
                    toClose.Add(p.Symbol);
                }
                else if (!isEntryDay || cfg.LiveSameDayPostClose)
                {
                    if (p.Eng == "A" && !double.IsNaN(pre.Atr14[bi]))
                    {
                        if (bar.High > p.PeakFav) p.PeakFav = bar.High;
                        double cnd = p.PeakFav - 3.5 * pre.Atr14[bi];
                        if (cnd > p.CurSl) p.CurSl = cnd;
                    }
                    else if (p.Eng == "C")
                    {
                        p.HoldDays++;
                        if ((!double.IsNaN(pre.Sma5[bi]) && bar.Close > pre.Sma5[bi]) || p.HoldDays >= 10)
                            p.PendingExit = true;
                    }
                }
            }
            foreach (var s in toClose) openMap.Remove(s);

            // 6) Generate new post-close candidates for T+1 open
            foreach (var pre in pres)
            {
                if (openMap.ContainsKey(pre.Symbol)) continue;
                if (cfg.CoreEnabled && pre.Symbol == cfg.CoreSymbol) continue;
                int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                int ls; if (lastSigIdx.TryGetValue(pre.Symbol, out ls) && (bi - ls < 3)) continue;
                bool indOk = !double.IsNaN(pre.Ema200[bi]) && !double.IsNaN(pre.Atr14[bi]) && pre.Atr14[bi] > 0
                             && !double.IsNaN(pre.Hh40[bi]) && !double.IsNaN(pre.Rsi2[bi]) && !double.IsNaN(pre.Sma5[bi]);
                if (!indOk || pre.AtrPct[bi] < 0.025) continue;

                var bar = pre.Bars[bi];
                int reg = pre.Regime[bi];
                bool passA = (reg >= 1), passBC = (reg == 2);
                double myR = pre.MyR63[bi], spR = pre.SpyR63[bi];
                bool rsOk = double.IsNaN(spR) || (!double.IsNaN(myR) && myR >= spR);
                double rsVal = (!double.IsNaN(myR) && !double.IsNaN(spR)) ? (myR - spR) : 0.0;
                bool reg1Ok = (reg != 1) || (rsVal >= 0.15);
                bool volOk = !double.IsNaN(pre.VolSma20[bi]) && pre.VolSma20[bi] > 0 && bar.Volume >= 1.2 * pre.VolSma20[bi];

                bool isEtf = (pre.Cat == "etf_pos");
                bool rawA = (!isEtf) && passA && rsOk && reg1Ok && volOk && (bar.Close > pre.Hh40[bi]) && (bar.Close > pre.Ema100[bi]) && (bar.Close > bar.Open);
                bool trdB = (bar.Close > pre.Ema200[bi]) && (pre.Ema20[bi] > pre.Ema50[bi]) && (pre.Ema50[bi] > pre.Ema200[bi]);
                bool tchB = (bi >= 1) && ((bar.Low <= pre.Ema20[bi]) || (pre.Bars[bi - 1].Low <= pre.Ema20[bi - 1]) ||
                            (!double.IsNaN(pre.Rsi7[bi]) && !double.IsNaN(pre.Rsi7[bi - 1]) && Math.Min(pre.Rsi7[bi], pre.Rsi7[bi - 1]) <= 40.0));
                bool rawB = cfg.EnableB && isEtf && passBC && trdB && tchB && (bar.Close > pre.Ema20[bi]) && (bar.Close > bar.Open);
                bool rawC = passBC && (bar.Close > pre.Ema200[bi]) && (pre.Rsi2[bi] <= 3.0);

                if (rawA)
                {
                    lastSigIdx[pre.Symbol] = bi;
                    pendingCands.Add(new Cand { Symbol = pre.Symbol, Eng = "A", SignalDate = d, SignalClose = bar.Close, InitialSl = bar.Close - 2.0 * pre.Atr14[bi], Atr14 = pre.Atr14[bi], Rs63 = rsVal });
                }
                else if (rawB)
                {
                    lastSigIdx[pre.Symbol] = bi;
                    pendingCands.Add(new Cand { Symbol = pre.Symbol, Eng = "B", SignalDate = d, SignalClose = bar.Close, InitialSl = bar.Close - 2.0 * pre.Atr14[bi], Atr14 = pre.Atr14[bi], Rs63 = rsVal });
                }
                else if (rawC)
                {
                    lastSigIdx[pre.Symbol] = bi;
                    pendingCands.Add(new Cand { Symbol = pre.Symbol, Eng = "C", SignalDate = d, SignalClose = bar.Close, InitialSl = bar.Close - 3.0 * pre.Atr14[bi], Atr14 = pre.Atr14[bi], Rs63 = rsVal });
                }
            }

            // Update T's closed macro regime for T+1 open
            lastMacroRegime = qqqPre.Regime[qIdx];

            // 7) Daily Close Mark-to-Market (Daily MTM)
            double satValClose = 0.0;
            foreach (var op in openMap.Values)
            {
                var opPre = preMap[op.Symbol];
                int obi;
                double opPx = opPre.ByDate.TryGetValue(d, out obi) ? opPre.Bars[obi].Close : op.EntryPrice;
                satValClose += op.Qty * opPx;
            }
            double coreValClose = coreQty * qBar.Close;
            double eqClose = cash + satValClose + coreValClose;

            if (eqClose > peakEq) peakEq = eqClose;
            double dd = peakEq > 0 ? (peakEq - eqClose) / peakEq : 0.0;
            if (dd > maxDd) maxDd = dd;
            double lev = eqClose > 0 ? (satValClose + coreValClose) / eqClose : 0.0;
            if (lev > maxLev) maxLev = lev;
            sumUtil += lev;
            sumQqq += eqClose > 0 ? (coreValClose / eqClose) : 0.0;
            daysCount++;

            if (dailyEq.Count > 0)
            {
                double prev = dailyEq[dailyEq.Count - 1].Item2;
                if (prev > 0)
                {
                    if (!dailyRetsByMonth.ContainsKey(qBar.YmKey)) dailyRetsByMonth[qBar.YmKey] = new List<double>();
                    dailyRetsByMonth[qBar.YmKey].Add(eqClose / prev - 1.0);
                }
            }
            dailyEq.Add(Tuple.Create(d, eqClose));
            yearEndEq[qBar.Year] = eqClose;
        }

        return FinalizeMetrics(cfg, dates, dailyEq, dailyRetsByMonth, yearEndEq, trades, satEntries, coreRebals, vixMismatch, maxDd, sumUtil, sumQqq, maxLev, daysCount);
    }

    static DmResult FinalizeMetrics(
        DmCfg cfg, List<string> dates, List<Tuple<string, double>> dailyEq, Dictionary<int, List<double>> dailyRetsByMonth,
        Dictionary<int, double> yearEndEq, List<TradeRec> trades, int satEntries, int coreRebals, int vixMismatch,
        double maxDd, double sumUtil, double sumQqq, double maxLev, int daysCount)
    {
        double finalEq = dailyEq[dailyEq.Count - 1].Item2;
        DateTime d0 = DateTime.ParseExact(dates[0], "yyyy-MM-dd", CultureInfo.InvariantCulture);
        DateTime d1 = DateTime.ParseExact(dates[dates.Count - 1], "yyyy-MM-dd", CultureInfo.InvariantCulture);
        double yrs = Math.Max(0.5, (d1 - d0).TotalDays / 365.25);

        double retPct = (finalEq / 10000.0 - 1.0) * 100.0;
        double cagr = finalEq > 0 ? (Math.Pow(finalEq / 10000.0, 1.0 / yrs) - 1.0) * 100.0 : -100.0;
        double calmar = maxDd > 0.0001 ? (cagr / 100.0) / maxDd : 0.0;

        double sharpe = 0.0;
        if (dailyEq.Count > 20)
        {
            var rets = new List<double>();
            for (int i = 1; i < dailyEq.Count; i++) if (dailyEq[i - 1].Item2 > 0) rets.Add(dailyEq[i].Item2 / dailyEq[i - 1].Item2 - 1.0);
            double mean = rets.Average();
            double sd = Math.Sqrt(rets.Sum(x => (x - mean) * (x - mean)) / (rets.Count - 1));
            if (sd > 0) sharpe = (mean / sd) * Math.Sqrt(252.0);
        }

        double pk = dailyEq[0].Item2; int pkIdx = 0, maxUw = 0;
        for (int i = 1; i < dailyEq.Count; i++)
        {
            if (dailyEq[i].Item2 >= pk) { pk = dailyEq[i].Item2; pkIdx = i; }
            else { int uw = i - pkIdx; if (uw > maxUw) maxUw = uw; }
        }

        var yRet = new Dictionary<string, double>();
        double prevY = 10000.0;
        foreach (int y in yearEndEq.Keys.OrderBy(k => k))
        {
            yRet[y.ToString()] = Math.Round((yearEndEq[y] / prevY - 1.0) * 100.0, 1);
            prevY = yearEndEq[y];
        }

        return new DmResult
        {
            Id = cfg.Id, Label = cfg.Label, Trades = trades.Count, SatEntries = satEntries, CoreRebals = coreRebals, VixMismatchDays = vixMismatch,
            RetPct = Math.Round(retPct, 1), CagrPct = Math.Round(cagr, 1), MaxDdPct = Math.Round(maxDd * 100.0, 2),
            MaxUwMonths = Math.Round(maxUw / 21.0, 1), Calmar = Math.Round(calmar, 2), Sharpe = Math.Round(sharpe, 2),
            AvgUtilPct = daysCount > 0 ? Math.Round(100.0 * sumUtil / daysCount, 1) : 0.0,
            AvgQqqPct = daysCount > 0 ? Math.Round(100.0 * sumQqq / daysCount, 1) : 0.0,
            MaxGrossLev = Math.Round(maxLev, 4),
            YearlyRet = yRet, TradeList = trades, DailyEq = dailyEq, DailyRetsByMonth = dailyRetsByMonth
        };
    }

    static Dictionary<string, object> RunQuarterlyBlockBootstrap(DmResult rr, int blockMonths, int totalMonths, int iters, int seed)
    {
        var rng = new Random(seed);
        var ymKeys = rr.DailyRetsByMonth.Keys.OrderBy(k => k).ToList();
        var blocks = new List<double[]>();
        foreach (int ym in ymKeys) blocks.Add(rr.DailyRetsByMonth[ym].ToArray());
        int mCount = blocks.Count;
        var cagrs = new double[iters];
        var dds = new double[iters];
        int c20 = 0, c25 = 0, c30 = 0, c35 = 0, c40 = 0;

        for (int it = 0; it < iters; it++)
        {
            double eq = 1.0, pk = 1.0, md = 0.0;
            int sampled = 0;
            while (sampled < totalMonths)
            {
                int st = rng.Next(mCount);
                for (int b = 0; b < blockMonths && sampled < totalMonths; b++)
                {
                    var arr = blocks[(st + b) % mCount];
                    for (int k = 0; k < arr.Length; k++)
                    {
                        eq *= (1.0 + arr[k]);
                        if (eq > pk) pk = eq;
                        double d = (pk - eq) / pk;
                        if (d > md) md = d;
                    }
                    sampled++;
                }
            }
            cagrs[it] = (Math.Pow(eq, 12.0 / totalMonths) - 1.0) * 100.0;
            dds[it] = md * 100.0;
            if (dds[it] >= 20.0) c20++;
            if (dds[it] >= 25.0) c25++;
            if (dds[it] >= 30.0) c30++;
            if (dds[it] >= 35.0) c35++;
            if (dds[it] >= 40.0) c40++;
        }
        Array.Sort(cagrs); Array.Sort(dds);
        return new Dictionary<string, object>
        {
            { "id", rr.Id }, { "blockMonths", blockMonths }, { "simYears", totalMonths / 12 },
            { "cagrP5", Math.Round(cagrs[(int)(iters * 0.05)], 1) },
            { "cagrMed", Math.Round(cagrs[iters / 2], 1) },
            { "ddMed", Math.Round(dds[iters / 2], 1) },
            { "ddP95", Math.Round(dds[(int)(iters * 0.95)], 1) },
            { "pDd20", Math.Round(100.0 * c20 / iters, 1) },
            { "pDd25", Math.Round(100.0 * c25 / iters, 1) },
            { "pDd30", Math.Round(100.0 * c30 / iters, 1) },
            { "pDd35", Math.Round(100.0 * c35 / iters, 1) },
            { "pDd40", Math.Round(100.0 * c40 / iters, 1) }
        };
    }

    static Dictionary<string, object> Strip(DmResult r)
    {
        return new Dictionary<string, object>
        {
            { "id", r.Id }, { "label", r.Label }, { "trades", r.Trades }, { "satEntries", r.SatEntries },
            { "coreRebals", r.CoreRebals }, { "vixMismatchDays", r.VixMismatchDays },
            { "retPct", r.RetPct }, { "cagrPct", r.CagrPct }, { "maxDdPct", r.MaxDdPct },
            { "maxUwMonths", r.MaxUwMonths }, { "calmar", r.Calmar }, { "sharpe", r.Sharpe },
            { "avgUtilPct", r.AvgUtilPct }, { "avgQqqPct", r.AvgQqqPct }, { "maxGrossLev", r.MaxGrossLev },
            { "yearlyRet", r.YearlyRet }
        };
    }

    public static string RunAudit(string dataRoot, string metaPath)
    {
        var fullU = BuildUniverse(dataRoot, metaPath, null, false);
        var lagU  = BuildUniverse(dataRoot, metaPath, null, true);

        // 1) Data fingerprint check (QQQ vs SPY daily ret corr, VIX 2020 peak)
        var qqqPre = fullU.Item2;
        var spyPre = fullU.Item1.First(x => x.Symbol == "SPYUSDT");
        var qR = new List<double>(); var sR = new List<double>();
        for (int i = 1; i < qqqPre.N; i++)
        {
            int si;
            if (spyPre.ByDate.TryGetValue(qqqPre.Bars[i].DateStr, out si) && si > 0)
            {
                qR.Add(qqqPre.Close[i] / qqqPre.Close[i - 1] - 1.0);
                sR.Add(spyPre.Close[si] / spyPre.Close[si - 1] - 1.0);
            }
        }
        double qM = qR.Average(), sM = sR.Average(), cov = 0, qV = 0, sV = 0;
        for (int i = 0; i < qR.Count; i++) { double a = qR[i] - qM, b = sR[i] - sM; cov += a * b; qV += a * a; sV += b * b; }
        double qqqSpyCorr = Math.Round(cov / Math.Sqrt(qV * sV), 4);

        // 2) Multi-window Daily MTM comparison (10Y 2017-2026, 5Y 2022-2026, 3Y 2024-2026)
        var cfgQqq  = new DmCfg { Id="QQQ_BH", Label="直接买 QQQ", QqqBuyHoldOnly=true };
        var cfgV415 = new DmCfg { Id="V4_ORIG_150", Label="原策略 V4 (1.5%档·逐日盯市)", RiskPct=0.015, EnableB=true, CoreEnabled=false };
        var cfgB10  = new DmCfg { Id="B_100", Label="核卫 B (1.0%档·逐日盯市)", RiskPct=0.010, EnableB=false, CoreEnabled=true };
        var cfgB15  = new DmCfg { Id="B_150", Label="核卫 B (1.5%档·云端现网版)", RiskPct=0.015, EnableB=false, CoreEnabled=true };

        var win10 = new[] { cfgQqq, cfgV415, cfgB10, cfgB15 }.Select(c => Strip(RunDailyMtm(c, fullU.Item1, fullU.Item2, 0, "2017-01-01", "2026-12-31"))).ToList();
        var win5  = new[] { cfgQqq, cfgV415, cfgB10, cfgB15 }.Select(c => Strip(RunDailyMtm(c, fullU.Item1, fullU.Item2, 0, "2022-01-01", "2026-12-31"))).ToList();
        var win3  = new[] { cfgQqq, cfgV415, cfgB10, cfgB15 }.Select(c => Strip(RunDailyMtm(c, fullU.Item1, fullU.Item2, 0, "2024-01-01", "2026-12-31"))).ToList();

        var rB15Full = RunDailyMtm(cfgB15, fullU.Item1, fullU.Item2, 0, "2017-01-01", "2026-12-31");

        // 3) 3-Cutoff Physical Truncation Invariance Test on B 1.5%
        string[] cutoffs = { "2020-01-01", "2023-01-01", "2025-01-01" };
        var truncList = new List<Dictionary<string, object>>();
        foreach (var cut in cutoffs)
        {
            var uT = BuildUniverse(dataRoot, metaPath, cut, false);
            var rT = RunDailyMtm(cfgB15, uT.Item1, uT.Item2, 0, "2017-01-01", cut);
            var fullTrBefore = rB15Full.TradeList.Where(t => string.CompareOrdinal(t.ExitDate, cut) < 0).ToList();
            bool cntMatch = (rT.TradeList.Count == fullTrBefore.Count);
            double maxPnlDiff = 0.0;
            for (int k = 0; k < Math.Min(rT.TradeList.Count, fullTrBefore.Count); k++)
            {
                double d = Math.Abs(rT.TradeList[k].Pnl - fullTrBefore[k].Pnl);
                if (d > maxPnlDiff) maxPnlDiff = d;
            }
            double maxEqDiff = 0.0;
            for (int k = 0; k < Math.Min(rT.DailyEq.Count, rB15Full.DailyEq.Count); k++)
            {
                if (rT.DailyEq[k].Item1 != rB15Full.DailyEq[k].Item1) { maxEqDiff = 999999.0; break; }
                double d = Math.Abs(rT.DailyEq[k].Item2 - rB15Full.DailyEq[k].Item2);
                if (d > maxEqDiff) maxEqDiff = d;
            }
            truncList.Add(new Dictionary<string, object>
            {
                { "cutoff", cut }, { "truncTrades", rT.TradeList.Count }, { "fullTradesBefore", fullTrBefore.Count },
                { "tradeCountMatch", cntMatch }, { "maxTradePnlDiff", Math.Round(maxPnlDiff, 10) }, { "maxDailyEqDiff", Math.Round(maxEqDiff, 10) }
            });
        }

        // 4) Live Bot Code Deviation & Friction Stress Tests (2017-2026)
        var devStress = new List<Dictionary<string, object>>();
        devStress.Add(Strip(rB15Full));
        devStress.Add(Strip(RunDailyMtm(new DmCfg { Id="B_150_VIX_LAG1", Label="线上隐患1: FRED VIX T+1滞后1日", RiskPct=0.015, EnableB=false, CoreEnabled=true, VixLag1Day=true }, lagU.Item1, lagU.Item2, lagU.Item3, "2017-01-01", "2026-12-31")));
        devStress.Add(Strip(RunDailyMtm(new DmCfg { Id="B_150_SAME_DAY_PC", Label="线上偏差2: 入场当日16:05即判C平/移损", RiskPct=0.015, EnableB=false, CoreEnabled=true, LiveSameDayPostClose=true }, fullU.Item1, fullU.Item2, 0, "2017-01-01", "2026-12-31")));
        devStress.Add(Strip(RunDailyMtm(new DmCfg { Id="B_150_FRIC_030", Label="摩擦压测: 双边0.30%(含开平各0.10%滑点)", RiskPct=0.015, EnableB=false, CoreEnabled=true, FeeSide=0.0015 }, fullU.Item1, fullU.Item2, 0, "2017-01-01", "2026-12-31")));
        devStress.Add(Strip(RunDailyMtm(new DmCfg { Id="B_150_FRIC_050", Label="极端摩擦: 双边0.50%(含碎股/高滑点)", RiskPct=0.015, EnableB=false, CoreEnabled=true, FeeSide=0.0025 }, fullU.Item1, fullU.Item2, 0, "2017-01-01", "2026-12-31")));

        // 5) 10,000-iter Quarterly (3M) & Monthly (1M) Daily-Path Block Bootstrap (10Y horizon)
        var boot = new List<Dictionary<string, object>>
        {
            RunQuarterlyBlockBootstrap(rB15Full, 3, 120, 10000, 42),
            RunQuarterlyBlockBootstrap(rB15Full, 1, 120, 10000, 42)
        };

        var payload = new Dictionary<string, object>
        {
            { "qqq_spy_daily_ret_corr", qqqSpyCorr },
            { "vix_lag1_regime_mismatch_days", lagU.Item3 },
            { "window_10y_2017_2026", win10 },
            { "window_5y_2022_2026", win5 },
            { "window_3y_2024_2026", win3 },
            { "truncation_invariance", truncList },
            { "live_deviation_and_friction", devStress },
            { "block_bootstrap_10k", boot }
        };
        return new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Serialize(payload);
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies "System.Web.Extensions", "System.Core" -Language CSharp
$json = [UsV4CloudAuditEngine]::RunAudit($DataRoot, $MetaPath)
Set-Content -Path $OutJson -Value $json -Encoding UTF8

$obj = $json | ConvertFrom-Json
Write-Host ("=== DATA FINGERPRINT: QQQ-SPY Daily Ret Corr = " + $obj.qqq_spy_daily_ret_corr + " | VIX Lag1 Mismatch Days = " + $obj.vix_lag1_regime_mismatch_days + " ===")

Write-Host "`n=== 1. TRUNCATION INVARIANCE (B 1.5% ZERO LOOK-AHEAD PROOF) ==="
$obj.truncation_invariance | Format-Table cutoff, truncTrades, fullTradesBefore, tradeCountMatch, maxTradePnlDiff, maxDailyEqDiff -AutoSize

Write-Host "`n=== 2. WINDOW 10Y (2017-2026, LOCAL 2016-12 WARMUP) ==="
$obj.window_10y_2017_2026 | Format-Table id, trades, retPct, cagrPct, maxDdPct, sharpe, calmar, avgUtilPct, avgQqqPct, maxGrossLev -AutoSize

Write-Host "`n=== 3. WINDOW 5Y (2022-2026, FULLY PRE-WARMED) ==="
$obj.window_5y_2022_2026 | Format-Table id, trades, retPct, cagrPct, maxDdPct, sharpe, calmar, avgUtilPct, avgQqqPct, maxGrossLev -AutoSize

Write-Host "`n=== 4. WINDOW 3Y (2024-2026, FULLY PRE-WARMED) ==="
$obj.window_3y_2024_2026 | Format-Table id, trades, retPct, cagrPct, maxDdPct, sharpe, calmar, avgUtilPct, avgQqqPct, maxGrossLev -AutoSize

Write-Host "`n=== 5. LIVE BOT DEVIATION & FRICTION STRESS (2017-2026) ==="
$obj.live_deviation_and_friction | Format-Table id, trades, retPct, cagrPct, maxDdPct, sharpe, calmar, vixMismatchDays -AutoSize

Write-Host "`n=== 6. 10,000-ITER DAILY-PATH BLOCK BOOTSTRAP (10Y) ==="
$obj.block_bootstrap_10k | Format-Table id, blockMonths, simYears, cagrP5, cagrMed, ddMed, ddP95, pDd20, pDd25, pDd30, pDd35, pDd40 -AutoSize
