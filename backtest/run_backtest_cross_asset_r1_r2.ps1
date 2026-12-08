# SOP 跨赛道联合回溯引擎：路线 1（BFUSD/LDUSDT 闲置生息）+ 路线 2（跨赛道资金分层至美股 SOP_US_v4 B 1.5% / 独立黄金）
# 100% 真实历史数据 + 零未来函数 + 3 截点物理删未来自检 + 10,000 次逐日 30 天移动块抽样 + 股币双杀休克矩阵
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_cross_asset_r1_r2.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataRoot    = Join-Path $BacktestDir "data"
$MetaPath    = Join-Path $DataRoot "us_v2_expand\meta_37.json"
$LongDir     = Join-Path $DataRoot "v6_longterm"
$AuditDir    = Join-Path $DataRoot "crypto_v8_audit"
$Gold1dPath  = Join-Path $DataRoot "us_v2_expand\gold_XAUUSDT_1d.csv"
$OutJson     = Join-Path $BacktestDir "results_cross_asset_r1_r2.json"

$csCode = @'
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;

public class CrossAssetR1R2Engine
{
    public static int LookaheadViolations = 0;

    // ==================== US ENGINE (Exact Parity with UsV4CloudAuditEngine) ====================
    public class UsBar
    {
        public long OpenTime, CloseTime;
        public string DateStr;
        public int Year, YmKey;
        public double Open, High, Low, Close, Volume;
    }

    public class UsPre
    {
        public string Symbol, CnName, Cat;
        public List<UsBar> Bars;
        public int N;
        public double[] Close, High, Low, Volume, Sma5, Ema20, Ema50, Ema100, Ema200, Atr14, Rsi2, Rsi7, Hh40, VolSma20, MyR63, SpyR63, AtrPct;
        public int[] Regime;
        public Dictionary<string, int> ByDate = new Dictionary<string, int>();
    }

    public class UsOpenPos
    {
        public string Symbol, Eng, EntryDate;
        public int EntryBarIdx, HoldDays;
        public double Qty, EntryPrice, InitialSl, CurSl, TpPrice, PeakFav, RiskDist;
        public bool PendingExit;
    }

    public class UsCand
    {
        public string Symbol, Eng, SignalDate;
        public double SignalClose, InitialSl, Atr14, Rs63;
    }

    public class UsRunResult
    {
        public int Trades;
        public double RetPct, MaxDdPct, MaxGrossLev;
        public Dictionary<string, double> DailyEq = new Dictionary<string, double>();
        public List<string> Dates = new List<string>();
    }

    static List<UsBar> LoadUsCsv(string path, string truncateOnOrAfterDate)
    {
        var list = new List<UsBar>();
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
            list.Add(new UsBar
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

    static double[] UsSma(double[] src, int len)
    {
        int n = src.Length; var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        double s = 0;
        for (int i = 0; i < n; i++) { s += src[i]; if (i >= len) s -= src[i - len]; if (i >= len - 1) res[i] = s / len; }
        return res;
    }

    static double[] UsEma(double[] src, int len)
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

    static double[] UsAtr(List<UsBar> bars, int len)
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

    static double[] UsRsi(double[] src, int len)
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

    static double[] UsHighestPrev(double[] high, int len)
    {
        int n = high.Length; var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        for (int i = len; i < n; i++) { double mx = double.MinValue; for (int j = i - len; j < i; j++) if (high[j] > mx) mx = high[j]; res[i] = mx; }
        return res;
    }

    static double[] UsAlignByDate(List<UsBar> target, List<UsBar> srcBars, double[] srcVals)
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

    static Tuple<List<UsPre>, UsPre> BuildUsUniverse(string dataRoot, string metaPath, string truncateDate)
    {
        var jss = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        var meta = jss.Deserialize<Dictionary<string, object>>(File.ReadAllText(metaPath));
        var items = (IEnumerable)meta["items"];
        var vixObj = (Dictionary<string, object>)meta["vix"];
        var vixBars = LoadUsCsv(Path.Combine(dataRoot, Path.Combine((string)vixObj["dir"], (string)vixObj["csv"])), truncateDate);

        List<UsBar> qqqBars = null, spyBars = null;
        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"];
            string p = Path.Combine(dataRoot, Path.Combine((string)it["dir"], (string)it["csv"]));
            if (sym == "QQQUSDT") qqqBars = LoadUsCsv(p, truncateDate);
            if (sym == "SPYUSDT") spyBars = LoadUsCsv(p, truncateDate);
        }

        var qClose = qqqBars.Select(b => b.Close).ToArray();
        var qE50 = UsEma(qClose, 50); var qE200 = UsEma(qClose, 200);
        var vRaw = vixBars.Select(b => b.Close).ToArray();
        var vAligned = UsAlignByDate(qqqBars, vixBars, vRaw);
        var qReg = new double[qqqBars.Count];
        for (int i = 0; i < qqqBars.Count; i++)
        {
            if (double.IsNaN(qE50[i]) || double.IsNaN(qE200[i])) { qReg[i] = 2; continue; }
            bool bear = (qClose[i] < qE200[i] && qE50[i] < qE200[i]);
            bool vHigh = !double.IsNaN(vAligned[i]) && vAligned[i] >= 28.0;
            bool sbull = (qClose[i] > qE50[i] && qE50[i] > qE200[i] && !vHigh);
            qReg[i] = bear ? -1 : (sbull ? 2 : 1);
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
            var bars = LoadUsCsv(p, truncateDate); int n = bars.Count;
            var cl = bars.Select(b => b.Close).ToArray();
            var hi = bars.Select(b => b.High).ToArray();
            var lo = bars.Select(b => b.Low).ToArray();
            var vl = bars.Select(b => b.Volume).ToArray();
            var atr = UsAtr(bars, 14);
            var atrPct = new double[n]; var myR63 = new double[n];
            var byDate = new Dictionary<string, int>(n);
            for (int i = 0; i < n; i++)
            {
                byDate[bars[i].DateStr] = i;
                atrPct[i] = (!double.IsNaN(atr[i]) && cl[i] > 0) ? (atr[i] / cl[i]) : 0.0;
                myR63[i] = (i >= 63 && cl[i - 63] > 0) ? (cl[i] / cl[i - 63] - 1.0) : double.NaN;
            }
            var regD = UsAlignByDate(bars, qqqBars, qReg);
            var regI = new int[n];
            for (int i = 0; i < n; i++) regI[i] = double.IsNaN(regD[i]) ? 2 : (int)Math.Round(regD[i]);
            var pre = new UsPre
            {
                Symbol = sym, CnName = cn, Cat = cat, Bars = bars, N = n,
                Close = cl, High = hi, Low = lo, Volume = vl,
                Sma5 = UsSma(cl, 5), Ema20 = UsEma(cl, 20), Ema50 = UsEma(cl, 50),
                Ema100 = UsEma(cl, 100), Ema200 = UsEma(cl, 200),
                Atr14 = atr, Rsi2 = UsRsi(cl, 2), Rsi7 = UsRsi(cl, 7),
                Hh40 = UsHighestPrev(hi, 40), VolSma20 = UsSma(vl, 20),
                MyR63 = myR63, SpyR63 = UsAlignByDate(bars, spyBars, sR63), AtrPct = atrPct, Regime = regI,
                ByDate = byDate
            };
            pres.Add(pre);
            if (sym == "QQQUSDT") qqqPre = pre;
        }
        return Tuple.Create(pres, qqqPre);
    }

    static UsRunResult RunUsB15(List<UsPre> pres, UsPre qqqPre, string startDate, string endDate)
    {
        var preMap = pres.ToDictionary(x => x.Symbol, x => x);
        var dates = qqqPre.Bars.Where(b => string.CompareOrdinal(b.DateStr, startDate) >= 0 && string.CompareOrdinal(b.DateStr, endDate) <= 0)
                               .Select(b => b.DateStr).ToList();
        double cash = 10000.0, coreQty = 0.0, feeSide = 0.0005, deadbandPct = 0.05, riskPct = 0.015, maxSingle = 0.50, maxTotalLev = 1.0;
        string coreSym = "QQQUSDT";
        var openMap = new Dictionary<string, UsOpenPos>();
        var pendingCands = new List<UsCand>();
        var lastSigIdx = new Dictionary<string, int>();
        int trades = 0;
        double peakEq = 10000.0, maxDd = 0.0, maxLev = 0.0;
        var res = new UsRunResult { Dates = dates };
        if (dates.Count == 0) return res;

        int lastMacroRegime = 2;
        int firstQIdx = qqqPre.ByDate[dates[0]];
        if (firstQIdx > 0) lastMacroRegime = qqqPre.Regime[firstQIdx - 1];

        foreach (var d in dates)
        {
            int qIdx = qqqPre.ByDate[d];
            var qBar = qqqPre.Bars[qIdx];

            // 1) Engine C pending exits
            var cExits = openMap.Values.Where(p => p.PendingExit).ToList();
            foreach (var p in cExits)
            {
                var pre = preMap[p.Symbol];
                int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                double exPx = pre.Bars[bi].Open;
                cash += p.Qty * exPx * (1.0 - feeSide);
                trades++;
                openMap.Remove(p.Symbol);
            }

            // 2) Core bear shield liquidation
            double shieldFrac = lastMacroRegime == 2 ? 1.0 : (lastMacroRegime == 1 ? 0.5 : 0.0);
            if (shieldFrac <= 0.0 && coreQty > 0.0)
            {
                cash += coreQty * qBar.Open * (1.0 - feeSide);
                coreQty = 0.0;
            }

            // 3) Pending satellite entries
            if (pendingCands.Count > 0)
            {
                pendingCands.Sort((a, b) => b.Rs63.CompareTo(a.Rs63));
                foreach (var cand in pendingCands)
                {
                    if (openMap.ContainsKey(cand.Symbol) || openMap.Count >= 8) continue;
                    int cA = 0, cC = 0;
                    foreach (var op in openMap.Values) { if (op.Eng == "A") cA++; else if (op.Eng == "C") cC++; }
                    if (cand.Eng == "A" && cA >= 4) continue;
                    if (cand.Eng == "C" && cC >= 2) continue;

                    var pre = preMap[cand.Symbol];
                    int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                    double openPx = pre.Bars[bi].Open;
                    double sd = openPx - cand.InitialSl;
                    if (sd <= 0.0 || sd < 0.5 * cand.Atr14 || sd > 5.0 * cand.Atr14) continue;

                    double satValOpen = 0.0;
                    foreach (var op in openMap.Values)
                    {
                        var opPre = preMap[op.Symbol]; int obi;
                        double opPx = opPre.ByDate.TryGetValue(d, out obi) ? opPre.Bars[obi].Open : op.EntryPrice;
                        satValOpen += op.Qty * opPx;
                    }
                    double eqOpen = cash + satValOpen + coreQty * qBar.Open;
                    double targetNot = Math.Min((eqOpen * riskPct / sd) * openPx, Math.Min(eqOpen * maxSingle, Math.Max(0.0, eqOpen * maxTotalLev - satValOpen)));
                    if (targetNot < 20.0) continue;

                    double needCash = targetNot * (1.0 + feeSide);
                    if (cash < needCash && coreQty > 0.0)
                    {
                        double sellQty = Math.Min(coreQty, ((needCash - cash) / qBar.Open) / (1.0 - feeSide));
                        cash += sellQty * qBar.Open * (1.0 - feeSide);
                        coreQty -= sellQty;
                        if (coreQty < 1e-8) coreQty = 0.0;
                    }
                    double maxAff = cash / (1.0 + feeSide);
                    if (targetNot > maxAff) targetNot = maxAff;
                    if (targetNot < 20.0) continue;

                    double qty = targetNot / openPx;
                    cash -= targetNot * (1.0 + feeSide);
                    openMap[cand.Symbol] = new UsOpenPos
                    {
                        Symbol = cand.Symbol, Eng = cand.Eng, EntryDate = d, EntryBarIdx = bi, HoldDays = 0,
                        Qty = qty, EntryPrice = openPx, InitialSl = cand.InitialSl, CurSl = cand.InitialSl,
                        TpPrice = double.NaN, PeakFav = openPx, RiskDist = sd, PendingExit = false
                    };
                }
                pendingCands.Clear();
            }

            // 4) Core sweep rebalance at open
            if (shieldFrac > 0.0)
            {
                double satValOpen = 0.0;
                foreach (var op in openMap.Values)
                {
                    var opPre = preMap[op.Symbol]; int obi;
                    double opPx = opPre.ByDate.TryGetValue(d, out obi) ? opPre.Bars[obi].Open : op.EntryPrice;
                    satValOpen += op.Qty * opPx;
                }
                double coreValOpen = coreQty * qBar.Open;
                double eqOpen = cash + satValOpen + coreValOpen;
                double targetQqq = Math.Max(0.0, eqOpen - satValOpen) * shieldFrac;
                double diff = targetQqq - coreValOpen;
                bool flipOn = (coreValOpen <= 1e-6) && (targetQqq >= deadbandPct * eqOpen);
                bool bigDrift = Math.Abs(diff) >= deadbandPct * eqOpen;
                if (flipOn || bigDrift)
                {
                    if (diff > 0.0)
                    {
                        double buyUsd = Math.Min(diff, cash / (1.0 + feeSide));
                        if (buyUsd >= 20.0) { coreQty += buyUsd / qBar.Open; cash -= buyUsd * (1.0 + feeSide); }
                    }
                    else if (diff < 0.0 && coreQty > 0.0)
                    {
                        double sellQty = Math.Min(coreQty, (-diff) / qBar.Open);
                        cash += sellQty * qBar.Open * (1.0 - feeSide);
                        coreQty -= sellQty;
                        if (coreQty < 1e-8) coreQty = 0.0;
                    }
                }
            }

            // 5) Intraday SL & Post-close management
            var toClose = new List<string>();
            foreach (var kv in openMap)
            {
                var p = kv.Value; var pre = preMap[p.Symbol]; int bi;
                if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                bool isEntryDay = (bi == p.EntryBarIdx);
                var bar = pre.Bars[bi];
                if (!isEntryDay && (bar.Open <= p.CurSl || bar.Low <= p.CurSl))
                {
                    double exPx = (bar.Open <= p.CurSl) ? bar.Open : p.CurSl;
                    cash += p.Qty * exPx * (1.0 - feeSide);
                    trades++;
                    toClose.Add(p.Symbol);
                }
                else if (!isEntryDay)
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

            // 6) Generate new post-close candidates
            foreach (var pre in pres)
            {
                if (openMap.ContainsKey(pre.Symbol) || pre.Symbol == coreSym) continue;
                int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                int ls; if (lastSigIdx.TryGetValue(pre.Symbol, out ls) && (bi - ls < 3)) continue;
                bool indOk = !double.IsNaN(pre.Ema200[bi]) && !double.IsNaN(pre.Atr14[bi]) && pre.Atr14[bi] > 0
                             && !double.IsNaN(pre.Hh40[bi]) && !double.IsNaN(pre.Rsi2[bi]) && !double.IsNaN(pre.Sma5[bi]);
                if (!indOk || pre.AtrPct[bi] < 0.025) continue;

                var bar = pre.Bars[bi]; int reg = pre.Regime[bi];
                bool passA = (reg >= 1), passBC = (reg == 2);
                double myR = pre.MyR63[bi], spR = pre.SpyR63[bi];
                bool rsOk = double.IsNaN(spR) || (!double.IsNaN(myR) && myR >= spR);
                double rsVal = (!double.IsNaN(myR) && !double.IsNaN(spR)) ? (myR - spR) : 0.0;
                bool reg1Ok = (reg != 1) || (rsVal >= 0.15);
                bool volOk = !double.IsNaN(pre.VolSma20[bi]) && pre.VolSma20[bi] > 0 && bar.Volume >= 1.2 * pre.VolSma20[bi];

                bool isEtf = (pre.Cat == "etf_pos");
                bool rawA = (!isEtf) && passA && rsOk && reg1Ok && volOk && (bar.Close > pre.Hh40[bi]) && (bar.Close > pre.Ema100[bi]) && (bar.Close > bar.Open);
                bool rawC = passBC && (bar.Close > pre.Ema200[bi]) && (pre.Rsi2[bi] <= 3.0);

                if (rawA)
                {
                    lastSigIdx[pre.Symbol] = bi;
                    pendingCands.Add(new UsCand { Symbol = pre.Symbol, Eng = "A", SignalDate = d, SignalClose = bar.Close, InitialSl = bar.Close - 2.0 * pre.Atr14[bi], Atr14 = pre.Atr14[bi], Rs63 = rsVal });
                }
                else if (rawC)
                {
                    lastSigIdx[pre.Symbol] = bi;
                    pendingCands.Add(new UsCand { Symbol = pre.Symbol, Eng = "C", SignalDate = d, SignalClose = bar.Close, InitialSl = bar.Close - 3.0 * pre.Atr14[bi], Atr14 = pre.Atr14[bi], Rs63 = rsVal });
                }
            }

            lastMacroRegime = qqqPre.Regime[qIdx];

            double satValClose = 0.0;
            foreach (var op in openMap.Values)
            {
                var opPre = preMap[op.Symbol]; int obi;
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
            res.DailyEq[d] = eqClose;
        }
        res.Trades = trades;
        res.RetPct = (res.DailyEq[dates[dates.Count - 1]] / 10000.0 - 1.0) * 100.0;
        res.MaxDdPct = maxDd * 100.0;
        res.MaxGrossLev = maxLev;
        return res;
    }

    // ==================== CRYPTO ENGINE (Exact Parity with CryptoAbcPkV2Engine) ====================
    public struct CBar
    {
        public long openMs, closeMs;
        public double o, h, l, c, v;
        public int utcKey, year;
        public string dateStr;
        public bool isWeekendUtc;
    }

    public class FundingSeries { public long[] times; public double[] rates; }

    public class CoinData
    {
        public string sym;
        public CBar[] b4h, b1d;
        public FundingSeries funding;
        public double[] hE200, hAtr14, hBbM, hBbS, hRsi7, hVolSma20, hh40, ll40, hDayAdx14, hRs63;
        public bool[] hDayReady, hDayBull, hDayBear;
        public Dictionary<long, int> idx4h = new Dictionary<long, int>();
    }

    public class CryptoCand
    {
        public string sym, eng;
        public int dir;
        public long entryOpenMs;
        public double entryOpen, sl, atr, score, tpMult, trailAtr;
    }

    public class CryptoOpenPos
    {
        public string sym, eng;
        public int dir;
        public long entryMs;
        public double entry, curSl, qty, notional, rDol, tpPrice, trailAtr, peakFav;
    }

    public class CryptoRunResult
    {
        public int Trades, BarsLevGt3, BarsLevGt5;
        public bool Liquidated;
        public double InitEq, FinalEq, RetPct, MaxDdPct, IntraMaxDdPct, PeakEffLev, MinEq;
        public Dictionary<string, double> DailyEq = new Dictionary<string, double>();
    }

    static double[] CSma(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double sum = 0.0; int vc = 0;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (!double.IsNaN(x)) { sum += x; vc++; } else { sum = 0.0; vc = 0; continue; }
            if (i >= len && !double.IsNaN(arr[i - len])) sum -= arr[i - len];
            if (vc >= len) o[i] = sum / len;
        }
        return o;
    }

    static double[] CEma(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double k = 2.0 / (len + 1.0), sum = 0.0; int c = 0; bool sd = false;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (double.IsNaN(x)) { sum = 0.0; c = 0; sd = false; continue; }
            if (!sd) { sum += x; c++; if (c == len) { o[i] = sum / len; sd = true; } }
            else o[i] = k * x + (1.0 - k) * o[i - 1];
        }
        return o;
    }

    static double[] CRma(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double sum = 0.0; int c = 0; bool sd = false;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (double.IsNaN(x)) { sum = 0.0; c = 0; sd = false; continue; }
            if (!sd) { sum += x; c++; if (c == len) { o[i] = sum / len; sd = true; } }
            else o[i] = (o[i - 1] * (len - 1) + x) / len;
        }
        return o;
    }

    static double[] CStdev(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        for (int i = len - 1; i < n; i++)
        {
            double s = 0.0; bool ok = true;
            for (int j = i - len + 1; j <= i; j++) { if (double.IsNaN(arr[j])) { ok = false; break; } s += arr[j]; }
            if (!ok) continue;
            double m = s / len, sq = 0.0;
            for (int j = i - len + 1; j <= i; j++) { double d = arr[j] - m; sq += d * d; }
            o[i] = Math.Sqrt(sq / len);
        }
        return o;
    }

    static double[] CAtr(CBar[] b, int len)
    {
        int n = b.Length; var tr = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i == 0) tr[i] = b[i].h - b[i].l;
            else { double pc = b[i - 1].c; tr[i] = Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - pc), Math.Abs(b[i].l - pc))); }
        }
        return CRma(tr, len);
    }

    static double[] CAdx(CBar[] b, int len)
    {
        int n = b.Length; var tr = new double[n]; var dmP = new double[n]; var dmM = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i == 0) { tr[i] = b[i].h - b[i].l; continue; }
            double pc = b[i - 1].c;
            tr[i] = Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - pc), Math.Abs(b[i].l - pc)));
            double up = b[i].h - b[i - 1].h, dn = b[i - 1].l - b[i].l;
            dmP[i] = (up > dn && up > 0.0) ? up : 0.0;
            dmM[i] = (dn > up && dn > 0.0) ? dn : 0.0;
        }
        var atr = CRma(tr, len); var smP = CRma(dmP, len); var smM = CRma(dmM, len);
        var dx = new double[n];
        for (int i = 0; i < n; i++)
        {
            dx[i] = double.NaN;
            if (!double.IsNaN(atr[i]) && atr[i] > 0.0 && !double.IsNaN(smP[i]) && !double.IsNaN(smM[i]))
            {
                double pdi = 100.0 * smP[i] / atr[i], mdi = 100.0 * smM[i] / atr[i], s = pdi + mdi;
                dx[i] = s > 0.0 ? 100.0 * Math.Abs(pdi - mdi) / s : 0.0;
            }
        }
        return CRma(dx, len);
    }

    static double[] CRsi(double[] c, int len)
    {
        int n = c.Length; var g = new double[n]; var l = new double[n];
        for (int i = 1; i < n; i++) { double d = c[i] - c[i - 1]; g[i] = d > 0.0 ? d : 0.0; l[i] = d < 0.0 ? -d : 0.0; }
        var ag = CRma(g, len); var al = CRma(l, len); var o = new double[n];
        for (int i = 0; i < n; i++)
        {
            o[i] = double.NaN;
            if (!double.IsNaN(ag[i]) && !double.IsNaN(al[i]))
                o[i] = (al[i] == 0.0) ? (ag[i] == 0.0 ? 50.0 : 100.0) : (100.0 - 100.0 / (1.0 + ag[i] / al[i]));
        }
        return o;
    }

    static double[] CHighestPrev(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i < len) { o[i] = double.NaN; continue; }
            double mx = double.MinValue;
            for (int j = i - len; j <= i - 1; j++) if (arr[j] > mx) mx = arr[j];
            o[i] = mx;
        }
        return o;
    }

    static double[] CLowestPrev(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i < len) { o[i] = double.NaN; continue; }
            double mn = double.MaxValue;
            for (int j = i - len; j <= i - 1; j++) if (arr[j] < mn) mn = arr[j];
            o[i] = mn;
        }
        return o;
    }

    static CBar[] LoadCryptoCsv(string path, long maxOpenMs)
    {
        var lines = File.ReadAllLines(path);
        var list = new List<CBar>(lines.Length);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++)
        {
            var ln = lines[i].Trim();
            if (ln.Length == 0) continue;
            var p = ln.Split(',');
            if (p.Length < 7) continue;
            long om = long.Parse(p[0], CultureInfo.InvariantCulture);
            if (maxOpenMs > 0 && om >= maxOpenMs) continue;
            long cm = long.Parse(p[1], CultureInfo.InvariantCulture);
            DateTime dtUtc = epoch.AddMilliseconds(om);
            list.Add(new CBar
            {
                openMs = om, closeMs = cm,
                o = double.Parse(p[2], CultureInfo.InvariantCulture),
                h = double.Parse(p[3], CultureInfo.InvariantCulture),
                l = double.Parse(p[4], CultureInfo.InvariantCulture),
                c = double.Parse(p[5], CultureInfo.InvariantCulture),
                v = double.Parse(p[6], CultureInfo.InvariantCulture),
                utcKey = dtUtc.Year * 10000 + dtUtc.Month * 100 + dtUtc.Day,
                year = dtUtc.Year,
                dateStr = dtUtc.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture),
                isWeekendUtc = (dtUtc.DayOfWeek == DayOfWeek.Saturday || dtUtc.DayOfWeek == DayOfWeek.Sunday)
            });
        }
        return list.ToArray();
    }

    static FundingSeries LoadFunding(string path)
    {
        if (!File.Exists(path)) return null;
        var lines = File.ReadAllLines(path);
        var ts = new List<long>(lines.Length); var rs = new List<double>(lines.Length);
        for (int i = 1; i < lines.Length; i++)
        {
            var ln = lines[i].Trim(); if (ln.Length == 0) continue;
            var p = ln.Split(','); if (p.Length < 2) continue;
            ts.Add(long.Parse(p[0], CultureInfo.InvariantCulture));
            rs.Add(double.Parse(p[1], CultureInfo.InvariantCulture));
        }
        return new FundingSeries { times = ts.ToArray(), rates = rs.ToArray() };
    }

    static double SumRealFunding(FundingSeries fs, long entryMs, long exitMs, int dir, double notional)
    {
        if (fs == null || fs.times.Length == 0) return 0.0;
        int idx = Array.BinarySearch(fs.times, entryMs);
        if (idx < 0) idx = ~idx; else idx++;
        double sumRate = 0.0;
        while (idx < fs.times.Length && fs.times[idx] <= exitMs) { sumRate += fs.rates[idx]; idx++; }
        return dir == 1 ? (notional * sumRate) : (-notional * sumRate);
    }

    static CBar[] AggregateDaily(CBar[] bars4h)
    {
        var list = new List<CBar>();
        int curD = -1; CBar acc = new CBar(); bool hasAcc = false;
        for (int i = 0; i < bars4h.Length; i++)
        {
            int dk = bars4h[i].utcKey;
            if (curD != -1 && dk != curD && hasAcc) list.Add(acc);
            if (dk != curD || !hasAcc) { acc = bars4h[i]; acc.utcKey = dk; curD = dk; hasAcc = true; }
            else
            {
                if (bars4h[i].h > acc.h) acc.h = bars4h[i].h;
                if (bars4h[i].l < acc.l) acc.l = bars4h[i].l;
                acc.c = bars4h[i].c; acc.closeMs = bars4h[i].closeMs; acc.v += bars4h[i].v;
            }
        }
        if (hasAcc) list.Add(acc);
        return list.ToArray();
    }

    static CoinData BuildCoin(string sym, string csvPath, string fundingPath, CBar[] btc1d, long maxOpenMs)
    {
        var cd = new CoinData { sym = sym };
        cd.b4h = LoadCryptoCsv(csvPath, maxOpenMs);
        cd.b1d = AggregateDaily(cd.b4h);
        cd.funding = string.IsNullOrEmpty(fundingPath) ? null : LoadFunding(fundingPath);

        int m = cd.b1d.Length; var dc = new double[m];
        for (int i = 0; i < m; i++) dc[i] = cd.b1d[i].c;
        var dE10 = CEma(dc, 10); var dE34 = CEma(dc, 34); var dAdx = CAdx(cd.b1d, 14);
        var dRs63 = new double[m];
        var btcByKey = new Dictionary<int, int>();
        for (int i = 0; i < btc1d.Length; i++) btcByKey[btc1d[i].utcKey] = i;
        for (int i = 0; i < m; i++)
        {
            if (i >= 63)
            {
                double myR = (dc[i] - dc[i - 63]) / dc[i - 63];
                int bi;
                if (btcByKey.TryGetValue(cd.b1d[i].utcKey, out bi) && bi >= 63)
                    dRs63[i] = myR - (btc1d[bi].c - btc1d[bi - 63].c) / btc1d[bi - 63].c;
                else dRs63[i] = myR;
            }
        }

        int n = cd.b4h.Length;
        var hc = new double[n]; var hhArr = new double[n]; var hlArr = new double[n]; var hv = new double[n];
        for (int i = 0; i < n; i++)
        {
            hc[i] = cd.b4h[i].c; hhArr[i] = cd.b4h[i].h; hlArr[i] = cd.b4h[i].l; hv[i] = cd.b4h[i].v;
            cd.idx4h[cd.b4h[i].openMs] = i;
        }
        cd.hE200 = CEma(hc, 200); cd.hAtr14 = CAtr(cd.b4h, 14);
        cd.hBbM = CSma(hc, 20); cd.hBbS = CStdev(hc, 20);
        cd.hRsi7 = CRsi(hc, 7); cd.hVolSma20 = CSma(hv, 20);
        cd.hh40 = CHighestPrev(hhArr, 40); cd.ll40 = CLowestPrev(hlArr, 40);

        cd.hDayReady = new bool[n]; cd.hDayBull = new bool[n]; cd.hDayBear = new bool[n];
        cd.hDayAdx14 = new double[n]; cd.hRs63 = new double[n];
        int ptr = -1;
        for (int i = 0; i < n; i++)
        {
            int key = cd.b4h[i].utcKey;
            while (ptr + 1 < m && cd.b1d[ptr + 1].utcKey < key) ptr++;
            if (ptr >= 0)
            {
                if (cd.b1d[ptr].utcKey >= key) LookaheadViolations++;
                cd.hDayAdx14[i] = dAdx[ptr]; cd.hRs63[i] = dRs63[ptr];
                if (!double.IsNaN(dE10[ptr]) && !double.IsNaN(dE34[ptr]))
                {
                    cd.hDayReady[i] = true;
                    cd.hDayBull[i] = dc[ptr] > dE34[ptr] && dE10[ptr] > dE34[ptr];
                    cd.hDayBear[i] = dc[ptr] < dE34[ptr] && dE10[ptr] < dE34[ptr];
                }
            }
            else cd.hDayAdx14[i] = double.NaN;
        }
        return cd;
    }

    static CryptoRunResult RunCryptoV7(
        List<CoinData> coins, CoinData btcCoin, long startMs, long endMs,
        double initEq, double subRiskPct, double idleApr, double maxSubSinglePct, double maxSubTotalLev,
        bool useRealFunding, double fallbackLongFund, double fallbackShortFund)
    {
        var allTs = new SortedSet<long>();
        foreach (var c in coins)
            for (int i = 0; i < c.b4h.Length; i++)
                if (c.b4h[i].openMs >= startMs && c.b4h[i].openMs < endMs) allTs.Add(c.b4h[i].openMs);
        var timeline = allTs.ToArray();

        double eq = initEq, peakEq = initEq, maxDd = 0.0, intraPeak = initEq, intraMaxDd = 0.0, minEq = initEq;
        double peakEffLev = 0.0, feeSide = 0.0005, slSlip = 0.0020;
        int trades = 0, barsGt3 = 0, barsGt5 = 0, lastIdleDay = -1;
        bool liquidated = false;

        var openMap = new Dictionary<string, CryptoOpenPos>();
        var pending = new List<CryptoCand>();
        var lastSig = new Dictionary<string, int>();
        var res = new CryptoRunResult { InitEq = initEq };

        foreach (long ts in timeline)
        {
            if (liquidated)
            {
                int bIdxL;
                if (btcCoin.idx4h.TryGetValue(ts, out bIdxL)) res.DailyEq[btcCoin.b4h[bIdxL].dateStr] = eq;
                continue;
            }

            int btcIdxNow = -1, curDayKey = -1;
            string curDateStr = "";
            if (btcCoin.idx4h.TryGetValue(ts, out btcIdxNow))
            {
                curDayKey = btcCoin.b4h[btcIdxNow].utcKey;
                curDateStr = btcCoin.b4h[btcIdxNow].dateStr;
            }

            // Daily idle cash interest (BFUSD/LDUSDT) on free margin inside sub-account
            if (idleApr > 0.0 && curDayKey > 0 && curDayKey != lastIdleDay)
            {
                lastIdleDay = curDayKey;
                double satNotNow = openMap.Values.Sum(p => p.notional);
                double idleCash = Math.Max(0.0, eq - satNotNow);
                eq += idleCash * (idleApr / 365.0);
            }

            // 1) Process pending entries
            if (pending.Count > 0)
            {
                var due = pending.Where(p => p.entryOpenMs == ts).OrderByDescending(p => p.score).ToList();
                pending.RemoveAll(p => p.entryOpenMs <= ts);
                foreach (var cnd in due)
                {
                    if (openMap.ContainsKey(cnd.sym) || openMap.Count >= 3) continue;
                    double dist = cnd.dir == 1 ? (cnd.entryOpen - cnd.sl) : (cnd.sl - cnd.entryOpen);
                    if (dist <= 0.0 || dist < 0.5 * cnd.atr || dist > 5.0 * cnd.atr) continue;

                    double curNot = openMap.Values.Sum(p => p.notional);
                    double availNot = eq * maxSubTotalLev - curNot;
                    if (availNot <= 50.0) continue;

                    double rDol = eq * subRiskPct;
                    double qty = rDol / dist;
                    double not = qty * cnd.entryOpen;
                    double cap = Math.Min(eq * maxSubSinglePct, availNot);
                    if (not > cap) { not = cap; qty = not / cnd.entryOpen; }
                    if (qty <= 0.0 || not < 20.0) continue;

                    double tpPx = cnd.tpMult > 0 ? (cnd.dir == 1 ? cnd.entryOpen + cnd.tpMult * dist : cnd.entryOpen - cnd.tpMult * dist) : 0.0;
                    openMap[cnd.sym] = new CryptoOpenPos
                    {
                        sym = cnd.sym, eng = cnd.eng, dir = cnd.dir, entryMs = ts,
                        entry = cnd.entryOpen, curSl = cnd.sl, qty = qty, notional = not,
                        rDol = qty * dist, tpPrice = tpPx, trailAtr = cnd.trailAtr, peakFav = cnd.entryOpen
                    };
                }
            }

            // 2) Manage open positions
            var toClose = new List<string>();
            foreach (var kv in openMap)
            {
                var pos = kv.Value;
                var cd = coins.First(x => x.sym == pos.sym);
                int bi; if (!cd.idx4h.TryGetValue(ts, out bi)) continue;
                var bar = cd.b4h[bi];
                bool closed = false, isSlExit = false; double exPx = 0.0;

                if (pos.dir == 1)
                {
                    if (bar.o <= pos.curSl) { exPx = bar.o; closed = true; isSlExit = true; }
                    else if (bar.l <= pos.curSl) { exPx = pos.curSl; closed = true; isSlExit = true; }
                    else if (pos.tpPrice > 0.0 && bar.h >= pos.tpPrice) { exPx = bar.o >= pos.tpPrice ? bar.o : pos.tpPrice; closed = true; }
                    else if (pos.trailAtr > 0.0 && !double.IsNaN(cd.hAtr14[bi]))
                    {
                        if (bar.h > pos.peakFav) pos.peakFav = bar.h;
                        double tr = pos.peakFav - pos.trailAtr * cd.hAtr14[bi];
                        if (tr > pos.curSl) pos.curSl = tr;
                    }
                }
                else
                {
                    if (bar.o >= pos.curSl) { exPx = bar.o; closed = true; isSlExit = true; }
                    else if (bar.h >= pos.curSl) { exPx = pos.curSl; closed = true; isSlExit = true; }
                    else if (pos.tpPrice > 0.0 && bar.l <= pos.tpPrice) { exPx = bar.o <= pos.tpPrice ? bar.o : pos.tpPrice; closed = true; }
                    else if (pos.trailAtr > 0.0 && !double.IsNaN(cd.hAtr14[bi]))
                    {
                        if (bar.l < pos.peakFav) pos.peakFav = bar.l;
                        double tr = pos.peakFav + pos.trailAtr * cd.hAtr14[bi];
                        if (tr < pos.curSl) pos.curSl = tr;
                    }
                }

                if (closed)
                {
                    if (isSlExit) exPx = pos.dir == 1 ? exPx * (1.0 - slSlip) : exPx * (1.0 + slSlip);
                    double holdDays = Math.Max(0.1667, (bar.closeMs - pos.entryMs) / 86400000.0);
                    double gross = pos.dir == 1 ? pos.qty * (exPx - pos.entry) : pos.qty * (pos.entry - exPx);
                    double fees = pos.qty * (pos.entry + exPx) * feeSide;
                    double fund = (useRealFunding && cd.funding != null)
                        ? SumRealFunding(cd.funding, pos.entryMs, bar.closeMs, pos.dir, pos.notional)
                        : (pos.dir == 1 ? (pos.notional * fallbackLongFund * holdDays / 365.0) : -(pos.notional * fallbackShortFund * holdDays / 365.0));
                    eq += (gross - fees - fund);
                    trades++;
                    toClose.Add(pos.sym);
                }
            }
            foreach (var s in toClose) openMap.Remove(s);

            // 3) 4H MTM & sub-account margin safety diagnostics
            double mtm = eq, worstMtm = eq, satNotMtm = 0.0;
            foreach (var cd in coins)
            {
                int bi;
                if (cd.idx4h.TryGetValue(ts, out bi))
                {
                    var b = cd.b4h[bi];
                    if (string.IsNullOrEmpty(curDateStr)) curDateStr = b.dateStr;
                    CryptoOpenPos p;
                    if (openMap.TryGetValue(cd.sym, out p))
                    {
                        mtm += p.dir == 1 ? p.qty * (b.c - p.entry) : p.qty * (p.entry - b.c);
                        worstMtm += p.dir == 1 ? p.qty * (b.l - p.entry) : p.qty * (p.entry - b.h);
                        satNotMtm += p.qty * b.c;
                    }
                }
            }

            if (satNotMtm > 0.0)
            {
                if (worstMtm <= 0.10 * satNotMtm)
                {
                    liquidated = true;
                    eq = Math.Max(0.0, worstMtm);
                    mtm = eq;
                    openMap.Clear();
                }
                else
                {
                    double effLev = mtm > 1.0 ? (satNotMtm / mtm) : 99.0;
                    if (effLev > peakEffLev) peakEffLev = effLev;
                    if (effLev > 3.0) barsGt3++;
                    if (effLev > 5.0) barsGt5++;
                }
            }

            if (mtm < minEq) minEq = mtm;
            if (mtm > peakEq) peakEq = mtm;
            double dd = peakEq > 0 ? (peakEq - mtm) / peakEq : 0.0;
            if (dd > maxDd) maxDd = dd;
            if (mtm > intraPeak) intraPeak = mtm;
            double idd = intraPeak > 0 ? (intraPeak - worstMtm) / intraPeak : 0.0;
            if (idd > intraMaxDd) intraMaxDd = idd;

            if (!string.IsNullOrEmpty(curDateStr)) res.DailyEq[curDateStr] = mtm;

            // 4) Generate new signals (V7_VOL12_NOWKND)
            if (!liquidated)
            {
                foreach (var cd in coins)
                {
                    if (openMap.ContainsKey(cd.sym)) continue;
                    int bi; if (!cd.idx4h.TryGetValue(ts, out bi)) continue;
                    if (bi < 1 || bi + 1 >= cd.b4h.Length) continue;
                    var x = cd.b4h[bi]; var nxt = cd.b4h[bi + 1];
                    if (nxt.openMs >= endMs) continue;
                    if (x.isWeekendUtc || nxt.isWeekendUtc) continue;
                    int ls; if (lastSig.TryGetValue(cd.sym, out ls) && (bi - ls < 4)) continue;
                    if (double.IsNaN(cd.hAtr14[bi]) || cd.hAtr14[bi] <= 0.0 || double.IsNaN(cd.hE200[bi])) continue;

                    double eff = cd.hAtr14[bi];
                    int dir = 0; double sl = 0, tpM = 0, trA = 0; string eng = "V6";

                    if (!double.IsNaN(cd.hBbM[bi]) && !double.IsNaN(cd.hBbS[bi]) && !double.IsNaN(cd.hRsi7[bi]) && !double.IsNaN(cd.hRsi7[bi - 1])
                        && Math.Abs(x.c - x.o) <= 2.2 * eff && (1.8 * cd.hBbS[bi] / eff) >= 1.6
                        && !double.IsNaN(cd.hDayAdx14[bi]) && cd.hDayAdx14[bi] >= 25.0)
                    {
                        bool tL = !cd.hDayReady[bi] || cd.hDayBull[bi];
                        bool tS = !cd.hDayReady[bi] || cd.hDayBear[bi];
                        double lo = cd.hBbM[bi] - 1.8 * cd.hBbS[bi], hi = cd.hBbM[bi] + 1.8 * cd.hBbS[bi];
                        double lo1 = cd.hBbM[bi - 1] - 1.8 * cd.hBbS[bi - 1], hi1 = cd.hBbM[bi - 1] + 1.8 * cd.hBbS[bi - 1];
                        bool eL = (x.l <= lo || cd.b4h[bi - 1].l <= lo1) && Math.Min(cd.hRsi7[bi], cd.hRsi7[bi - 1]) <= 30.0;
                        bool eS = (x.h >= hi || cd.b4h[bi - 1].h >= hi1) && Math.Max(cd.hRsi7[bi], cd.hRsi7[bi - 1]) >= 70.0;
                        if (tL && eL && x.c > lo && x.c > x.o && cd.hRsi7[bi] > cd.hRsi7[bi - 1] && x.c >= cd.hE200[bi])
                        { dir = 1; sl = x.c - 2.0 * eff; tpM = 1.15; eng = "V6"; }
                        else if (tS && eS && x.c < hi && x.c < x.o && cd.hRsi7[bi] < cd.hRsi7[bi - 1] && x.c <= cd.hE200[bi])
                        { dir = -1; sl = x.c + 2.0 * eff; tpM = 1.15; eng = "V6"; }
                    }

                    if (dir == 0 && !double.IsNaN(cd.hh40[bi]) && !double.IsNaN(cd.ll40[bi]))
                    {
                        bool volOk = !double.IsNaN(cd.hVolSma20[bi]) && x.v >= 1.2 * cd.hVolSma20[bi];
                        bool tL = cd.hDayReady[bi] && cd.hDayBull[bi];
                        bool tS = cd.hDayReady[bi] && cd.hDayBear[bi];
                        if (volOk && tL && x.c > cd.hh40[bi] && x.c > cd.hE200[bi])
                        { dir = 1; sl = x.c - 2.0 * eff; trA = 3.5; eng = "DC"; }
                        else if (volOk && tS && x.c < cd.ll40[bi] && x.c < cd.hE200[bi])
                        { dir = -1; sl = x.c + 2.0 * eff; trA = 3.5; eng = "DC"; }
                    }

                    if (dir != 0)
                    {
                        lastSig[cd.sym] = bi;
                        pending.Add(new CryptoCand
                        {
                            sym = cd.sym, eng = eng, dir = dir, entryOpenMs = nxt.openMs,
                            entryOpen = nxt.o, sl = sl, atr = eff,
                            score = dir == 1 ? cd.hRs63[bi] : -cd.hRs63[bi],
                            tpMult = tpM, trailAtr = trA
                        });
                    }
                }
            }
        }

        res.Trades = trades;
        res.FinalEq = res.DailyEq.Count > 0 ? res.DailyEq.OrderBy(k => k.Key).Last().Value : initEq;
        res.RetPct = (res.FinalEq / initEq - 1.0) * 100.0;
        res.MaxDdPct = maxDd * 100.0;
        res.IntraMaxDdPct = intraMaxDd * 100.0;
        res.PeakEffLev = peakEffLev;
        res.MinEq = minEq;
        res.BarsLevGt3 = barsGt3;
        res.BarsLevGt5 = barsGt5;
        res.Liquidated = liquidated;
        return res;
    }

    // ==================== COMBINED PORTFOLIO EVALUATION ====================
    public class PortMetrics
    {
        public string id, name, group;
        public double retPct, cagrPct, maxDdPct, maxUwMonths, calmar, sharpe;
        public double dd312Pct, dd519Pct;
        public double subMaxDdPct, subPeakEffLev, subMinEqPct;
        public int subBarsLevGt3, subBarsLevGt5;
        public bool subLiquidated;
        public Dictionary<string, double> yearlyRet = new Dictionary<string, double>();
        public List<double> dailyRets = new List<double>();
        public Dictionary<string, double> dailyEqMap = new Dictionary<string, double>();
    }

    static PortMetrics EvalCombined(
        string id, string name, string group, List<string> calDates,
        Dictionary<string, double> crEqMap, double crInit,
        Dictionary<string, double> usEqMap, double usWeight,
        Dictionary<string, double> gldPxMap, double gldWeight,
        bool quarterlyRebal, CryptoRunResult crMeta)
    {
        var pm = new PortMetrics
        {
            id = id, name = name, group = group,
            subMaxDdPct = crMeta != null ? Math.Round(crMeta.MaxDdPct, 2) : 0.0,
            subPeakEffLev = crMeta != null ? Math.Round(crMeta.PeakEffLev, 2) : 0.0,
            subMinEqPct = crMeta != null && crMeta.InitEq > 0 ? Math.Round((crMeta.MinEq / crMeta.InitEq) * 100.0, 1) : 100.0,
            subBarsLevGt3 = crMeta != null ? crMeta.BarsLevGt3 : 0,
            subBarsLevGt5 = crMeta != null ? crMeta.BarsLevGt5 : 0,
            subLiquidated = crMeta != null && crMeta.Liquidated
        };

        double wC = crInit / 10000.0;
        double lastCr = crInit > 0 ? crInit : 0.0;
        double lastUs = 10000.0;
        double gld0 = 0.0, lastGld = 0.0;
        if (gldWeight > 0 && gldPxMap != null)
        {
            foreach (var d in calDates) { if (gldPxMap.ContainsKey(d)) { gld0 = gldPxMap[d]; lastGld = gld0; break; } }
        }

        // For non-rebalanced: exact additive sub-account equity
        // For quarterly-rebalanced (strictly causal on quarter-end UTC date, 0.10% transfer/rebal friction):
        double dynCrScale = 1.0, dynUsScale = usWeight, dynGldScale = gldWeight;
        int lastQKey = -1;

        double peakEq = 10000.0, maxDd = 0.0, prevEq = 10000.0;
        int curUwDays = 0, maxUwDays = 0;
        double pk312 = 0.0, dd312 = 0.0, pk519 = 0.0, dd519 = 0.0;
        var yStart = new Dictionary<int, double>();
        var yEnd = new Dictionary<int, double>();
        double prevYearEnd = 10000.0;
        int prevYear = -1;

        foreach (var d in calDates)
        {
            if (crEqMap != null && crEqMap.ContainsKey(d)) lastCr = crEqMap[d];
            if (usEqMap != null && usEqMap.ContainsKey(d)) lastUs = usEqMap[d];
            if (gldPxMap != null && gldPxMap.ContainsKey(d)) lastGld = gldPxMap[d];

            double crVal = crInit > 0 ? (lastCr * dynCrScale) : 0.0;
            double usVal = usWeight > 0 ? (lastUs * dynUsScale) : 0.0;
            double gldVal = (gldWeight > 0 && gld0 > 0) ? (10000.0 * (lastGld / gld0) * dynGldScale) : 0.0;
            double tot = crVal + usVal + gldVal;

            int yr = int.Parse(d.Substring(0, 4), CultureInfo.InvariantCulture);
            int mo = int.Parse(d.Substring(5, 2), CultureInfo.InvariantCulture);
            int qKey = yr * 10 + ((mo - 1) / 3 + 1);
            if (quarterlyRebal && lastQKey != -1 && qKey != lastQKey && tot > 0 && crInit > 0 && usWeight > 0)
            {
                double targetCr = tot * wC;
                double targetUs = tot * usWeight;
                double moved = Math.Abs(targetCr - crVal);
                double cost = moved * 0.0010;
                tot -= cost;
                dynCrScale = (tot * wC) / Math.Max(1e-9, lastCr);
                dynUsScale = (tot * usWeight) / Math.Max(1e-9, lastUs);
            }
            lastQKey = qKey;

            if (pm.dailyEqMap.Count > 0 && prevEq > 0) pm.dailyRets.Add(tot / prevEq - 1.0);
            pm.dailyEqMap[d] = tot;
            prevEq = tot;

            if (tot > peakEq) { peakEq = tot; curUwDays = 0; }
            else { curUwDays++; if (curUwDays > maxUwDays) maxUwDays = curUwDays; }
            double dd = peakEq > 0 ? (peakEq - tot) / peakEq : 0.0;
            if (dd > maxDd) maxDd = dd;

            if (string.CompareOrdinal(d, "2020-02-15") >= 0 && string.CompareOrdinal(d, "2020-04-15") <= 0)
            {
                if (tot > pk312) pk312 = tot;
                double d3 = pk312 > 0 ? (pk312 - tot) / pk312 : 0.0;
                if (d3 > dd312) dd312 = d3;
            }
            if (string.CompareOrdinal(d, "2021-05-01") >= 0 && string.CompareOrdinal(d, "2021-06-30") <= 0)
            {
                if (tot > pk519) pk519 = tot;
                double d5 = pk519 > 0 ? (pk519 - tot) / pk519 : 0.0;
                if (d5 > dd519) dd519 = d5;
            }

            if (yr != prevYear)
            {
                yStart[yr] = prevYear == -1 ? 10000.0 : prevYearEnd;
                prevYear = yr;
            }
            yEnd[yr] = tot;
            prevYearEnd = tot;
        }

        double finalEq = prevEq;
        DateTime d0 = DateTime.ParseExact(calDates[0], "yyyy-MM-dd", CultureInfo.InvariantCulture);
        DateTime d1 = DateTime.ParseExact(calDates[calDates.Count - 1], "yyyy-MM-dd", CultureInfo.InvariantCulture);
        double yrs = Math.Max(0.5, (d1 - d0).TotalDays / 365.25);

        pm.retPct = Math.Round((finalEq / 10000.0 - 1.0) * 100.0, 2);
        pm.cagrPct = Math.Round((Math.Pow(Math.Max(1e-6, finalEq / 10000.0), 1.0 / yrs) - 1.0) * 100.0, 2);
        pm.maxDdPct = Math.Round(maxDd * 100.0, 2);
        pm.maxUwMonths = Math.Round(maxUwDays / 30.4375, 1);
        pm.calmar = maxDd > 1e-6 ? Math.Round((pm.cagrPct / 100.0) / maxDd, 2) : 0.0;

        if (pm.dailyRets.Count > 10)
        {
            double mean = pm.dailyRets.Average();
            double varSum = pm.dailyRets.Sum(r => (r - mean) * (r - mean));
            double sd = Math.Sqrt(varSum / (pm.dailyRets.Count - 1));
            pm.sharpe = sd > 1e-9 ? Math.Round((mean / sd) * Math.Sqrt(365.0), 2) : 0.0;
        }
        pm.dd312Pct = Math.Round(dd312 * 100.0, 2);
        pm.dd519Pct = Math.Round(dd519 * 100.0, 2);
        foreach (var yr in yStart.Keys.OrderBy(k => k))
            pm.yearlyRet[yr.ToString()] = Math.Round((yEnd[yr] / yStart[yr] - 1.0) * 100.0, 2);
        return pm;
    }

    static double PearsonCorr(List<double> a, List<double> b)
    {
        int n = Math.Min(a.Count, b.Count);
        if (n < 5) return 0.0;
        double ma = a.Take(n).Average(), mb = b.Take(n).Average();
        double num = 0.0, da = 0.0, db = 0.0;
        for (int i = 0; i < n; i++)
        {
            double xa = a[i] - ma, xb = b[i] - mb;
            num += xa * xb; da += xa * xa; db += xb * xb;
        }
        return (da > 1e-12 && db > 1e-12) ? Math.Round(num / Math.Sqrt(da * db), 4) : 0.0;
    }

    static Dictionary<string, object> RunMovingBlockBootstrap(string id, string name, List<double> dailyRets, int nSim, int simDays, int blockLen)
    {
        int n = dailyRets.Count;
        var rng = new Random(20261208);
        var cagrs = new double[nSim];
        var dds = new double[nSim];
        int c20 = 0, c25 = 0, c30 = 0, c35 = 0, c40 = 0;
        double yrs = simDays / 365.0;

        for (int s = 0; s < nSim; s++)
        {
            double eq = 1.0, pk = 1.0, mdd = 0.0;
            int d = 0;
            while (d < simDays)
            {
                int start = rng.Next(0, Math.Max(1, n - blockLen));
                int take = Math.Min(blockLen, simDays - d);
                for (int k = 0; k < take; k++)
                {
                    eq *= (1.0 + dailyRets[start + k]);
                    if (eq > pk) pk = eq;
                    double dd = (pk - eq) / pk;
                    if (dd > mdd) mdd = dd;
                }
                d += take;
            }
            cagrs[s] = (Math.Pow(Math.Max(1e-6, eq), 1.0 / yrs) - 1.0) * 100.0;
            dds[s] = mdd * 100.0;
            if (dds[s] >= 20.0) c20++;
            if (dds[s] >= 25.0) c25++;
            if (dds[s] >= 30.0) c30++;
            if (dds[s] >= 35.0) c35++;
            if (dds[s] >= 40.0) c40++;
        }
        Array.Sort(cagrs); Array.Sort(dds);
        return new Dictionary<string, object>
        {
            { "id", id }, { "name", name },
            { "cagrP5", Math.Round(cagrs[(int)(0.05 * nSim)], 2) },
            { "cagrMed", Math.Round(cagrs[nSim / 2], 2) },
            { "ddMed", Math.Round(dds[nSim / 2], 2) },
            { "ddP95", Math.Round(dds[(int)(0.95 * nSim)], 2) },
            { "pDd20", Math.Round(100.0 * c20 / nSim, 1) },
            { "pDd25", Math.Round(100.0 * c25 / nSim, 1) },
            { "pDd30", Math.Round(100.0 * c30 / nSim, 1) },
            { "pDd35", Math.Round(100.0 * c35 / nSim, 1) },
            { "pDd40", Math.Round(100.0 * c40 / nSim, 1) }
        };
    }

    static List<string> BuildCalDates(string startDate, string endDate)
    {
        var list = new List<string>();
        DateTime cur = DateTime.ParseExact(startDate, "yyyy-MM-dd", CultureInfo.InvariantCulture);
        DateTime end = DateTime.ParseExact(endDate, "yyyy-MM-dd", CultureInfo.InvariantCulture);
        while (cur <= end) { list.Add(cur.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture)); cur = cur.AddDays(1); }
        return list;
    }

    static Dictionary<string, double> LoadGoldDailyCloseMap(string paxg4hPath, string gld1dPath, bool usePaxg, long maxOpenMs, string truncateDate)
    {
        var map = new Dictionary<string, double>();
        if (usePaxg)
        {
            var bars = LoadCryptoCsv(paxg4hPath, maxOpenMs);
            foreach (var b in bars) map[b.dateStr] = b.c;
        }
        else
        {
            var bars = LoadUsCsv(gld1dPath, truncateDate);
            foreach (var b in bars) map[b.DateStr] = b.Close;
        }
        return map;
    }

    static long UtcMs(int y, int m, int d)
    {
        return (long)(new DateTime(y, m, d, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
    }

    public static void MainRun(string dataRoot, string metaPath, string longDir, string auditDir, string gold1dPath, string outJson)
    {
        string[] core6 = new[] { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "LINKUSDT", "SUIUSDT" };
        string[] oos10 = new[] { "BTCUSDT", "ETHUSDT", "BNBUSDT", "XRPUSDT", "ADAUSDT", "LINKUSDT", "LTCUSDT", "TRXUSDT", "ETCUSDT", "XLMUSDT" };

        // 1) Load full universes
        var usFull = BuildUsUniverse(dataRoot, metaPath, "");
        var usGate0 = RunUsB15(usFull.Item1, usFull.Item2, "2017-01-01", "2026-12-31");

        var btcMainRaw = LoadCryptoCsv(Path.Combine(longDir, "crypto_BTCUSDT_4h.csv"), 0);
        var btcMain1d = AggregateDaily(btcMainRaw);
        var coinsMain = new List<CoinData>();
        foreach (var s in core6)
            coinsMain.Add(BuildCoin(s, Path.Combine(longDir, "crypto_" + s + "_4h.csv"), Path.Combine(auditDir, "funding_" + s + ".csv"), btcMain1d, 0));
        var btcMainCoin = coinsMain[0];

        var btcOosRaw = LoadCryptoCsv(Path.Combine(auditDir, "oos18_BTCUSDT_4h.csv"), 0);
        var btcOos1d = AggregateDaily(btcOosRaw);
        var coinsOos = new List<CoinData>();
        foreach (var s in oos10)
            coinsOos.Add(BuildCoin(s, Path.Combine(auditDir, "oos18_" + s + "_4h.csv"), "", btcOos1d, 0));
        var btcOosCoin = coinsOos[0];

        long mainStartMs = UtcMs(2021, 8, 1), mainEndMs = UtcMs(2026, 12, 4);
        long oosStartMs = UtcMs(2018, 1, 1), oosEndMs = UtcMs(2021, 8, 1);

        // Gate 0 parity checks
        var crGate0Main = RunCryptoV7(coinsMain, btcMainCoin, mainStartMs, mainEndMs, 10000.0, 0.01, 0.0, 0.50, 2.0, true, 0.10, 0.05);
        var crGate0Oos  = RunCryptoV7(coinsOos, btcOosCoin, oosStartMs, oosEndMs, 10000.0, 0.01, 0.0, 0.50, 2.0, false, 0.10, 0.05);

        bool g0UsOk = usGate0.Trades == 317 && Math.Abs(usGate0.RetPct - 1652.9) < 1.0 && Math.Abs(usGate0.MaxDdPct - 25.68) < 0.10 && usGate0.MaxGrossLev <= 1.0001;
        bool g0CrMainOk = crGate0Main.Trades == 790 && Math.Abs(crGate0Main.RetPct - 407.1) < 0.5 && Math.Abs(crGate0Main.MaxDdPct - 23.71) < 0.10;
        bool g0CrOosOk = crGate0Oos.Trades == 604 && Math.Abs(crGate0Oos.RetPct - 698.4) < 0.5 && Math.Abs(crGate0Oos.MaxDdPct - 19.31) < 0.10;

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "Gate 0 US 10y: {0} trades / +{1:F1}% / DD {2:F2}% / MaxLev {3:F4} => {4}",
            usGate0.Trades, usGate0.RetPct, usGate0.MaxDdPct, usGate0.MaxGrossLev, g0UsOk ? "PASS" : "FAIL"));
        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "Gate 0 Crypto Main: {0} trades / +{1:F1}% / DD {2:F2}% => {3}",
            crGate0Main.Trades, crGate0Main.RetPct, crGate0Main.MaxDdPct, g0CrMainOk ? "PASS" : "FAIL"));
        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "Gate 0 Crypto OOS:  {0} trades / +{1:F1}% / DD {2:F2}% => {3}",
            crGate0Oos.Trades, crGate0Oos.RetPct, crGate0Oos.MaxDdPct, g0CrOosOk ? "PASS" : "FAIL"));

        // 2) Run US in Main (2021-08-01 ~ 2026-12-02) & OOS (2018-01-01 ~ 2021-07-31)
        var usMain = RunUsB15(usFull.Item1, usFull.Item2, "2021-08-01", "2026-12-02");
        var usOos  = RunUsB15(usFull.Item1, usFull.Item2, "2018-01-01", "2021-07-31");

        var paxgMap = LoadGoldDailyCloseMap(Path.Combine(auditDir, "paxg_PAXGUSDT_4h.csv"), gold1dPath, true, 0, "");
        var gldMap  = LoadGoldDailyCloseMap("", gold1dPath, false, 0, "");

        var mainCal = BuildCalDates("2021-08-01", "2026-12-02");
        var oosCal  = BuildCalDates("2018-01-01", "2021-07-31");

        // Helper to run full matrix for a window
        Func<bool, List<PortMetrics>> runMatrix = (isMain) =>
        {
            var coins = isMain ? coinsMain : coinsOos;
            var btc = isMain ? btcMainCoin : btcOosCoin;
            long sMs = isMain ? mainStartMs : oosStartMs;
            long eMs = isMain ? mainEndMs : oosEndMs;
            var usRes = isMain ? usMain : usOos;
            var gMap = isMain ? paxgMap : gldMap;
            var cal = isMain ? mainCal : oosCal;

            // Pure Crypto runs (for baselines & Group I splits)
            var crA0R100 = RunCryptoV7(coins, btc, sMs, eMs, 10000.0, 0.0100, 0.00, 0.50, 2.0, isMain, 0.10, 0.05);
            var crA2R100 = RunCryptoV7(coins, btc, sMs, eMs, 10000.0, 0.0100, 0.02, 0.50, 2.0, isMain, 0.10, 0.05);
            var crA4R100 = RunCryptoV7(coins, btc, sMs, eMs, 10000.0, 0.0100, 0.04, 0.50, 2.0, isMain, 0.10, 0.05);
            var crA2R075 = RunCryptoV7(coins, btc, sMs, eMs, 10000.0, 0.0075, 0.02, 0.50, 2.0, isMain, 0.10, 0.05);

            // Group I scaled sub-accounts (exact proportional equity)
            var cr70R100A2 = RunCryptoV7(coins, btc, sMs, eMs, 7000.0, 0.0100, 0.02, 0.50, 2.0, isMain, 0.10, 0.05);
            var cr50R100A2 = RunCryptoV7(coins, btc, sMs, eMs, 5000.0, 0.0100, 0.02, 0.50, 2.0, isMain, 0.10, 0.05);
            var cr50R075A2 = RunCryptoV7(coins, btc, sMs, eMs, 5000.0, 0.0075, 0.02, 0.50, 2.0, isMain, 0.10, 0.05);

            // Group II Overlays: Crypto sub-account has wC*10000 cash, runs riskPct = baseRisk / wC, maxSingle = min(1.0, 0.50/wC), maxTotalLev = 3.0
            var ov70R100A2 = RunCryptoV7(coins, btc, sMs, eMs, 7000.0, 0.0100 / 0.70, 0.02, 0.50 / 0.70, 3.0, isMain, 0.10, 0.05);
            var ov70R100A4 = RunCryptoV7(coins, btc, sMs, eMs, 7000.0, 0.0100 / 0.70, 0.04, 0.50 / 0.70, 3.0, isMain, 0.10, 0.05);
            var ov60R100A2 = RunCryptoV7(coins, btc, sMs, eMs, 6000.0, 0.0100 / 0.60, 0.02, 0.50 / 0.60, 3.0, isMain, 0.10, 0.05);
            var ov70R075A2 = RunCryptoV7(coins, btc, sMs, eMs, 7000.0, 0.0075 / 0.70, 0.02, 0.50 / 0.70, 3.0, isMain, 0.10, 0.05);

            var list = new List<PortMetrics>();
            // Baselines
            list.Add(EvalCombined("US_B15_100", "纯美股 SOP_US_v4 B 1.5%", "单轨基准", cal, null, 0.0, usRes.DailyEq, 1.0, null, 0.0, false, null));
            list.Add(EvalCombined("CR_A0_R100", "纯加密 V7 (1.00%·0%息)", "单轨基准", cal, crA0R100.DailyEq, 10000.0, null, 0.0, null, 0.0, false, crA0R100));
            list.Add(EvalCombined("CR_A2_R100", "纯加密 V7 (1.00%·路线1 2%息)", "单轨基准", cal, crA2R100.DailyEq, 10000.0, null, 0.0, null, 0.0, false, crA2R100));
            list.Add(EvalCombined("CR_A4_R100", "纯加密 V7 (1.00%·路线1 4%息)", "单轨基准", cal, crA4R100.DailyEq, 10000.0, null, 0.0, null, 0.0, false, crA4R100));
            list.Add(EvalCombined("CR_A2_R075", "纯加密 V7 (0.75%·路线1 2%息)", "单轨基准", cal, crA2R075.DailyEq, 10000.0, null, 0.0, null, 0.0, false, crA2R075));

            // Group I: Strict zero-hidden-leverage split
            list.Add(EvalCombined("SPLIT_70C_30US_R100_A2", "零杠杆分配 70%加密(1%·2%息)+30%美股B1.5%", "零隐性杠杆分配", cal, cr70R100A2.DailyEq, 7000.0, usRes.DailyEq, 0.30, null, 0.0, false, cr70R100A2));
            list.Add(EvalCombined("SPLIT_50C_50US_R100_A2", "零杠杆分配 50%加密(1%·2%息)+50%美股B1.5%", "零隐性杠杆分配", cal, cr50R100A2.DailyEq, 5000.0, usRes.DailyEq, 0.50, null, 0.0, false, cr50R100A2));
            list.Add(EvalCombined("SPLIT_50C_50US_R100_A2_Q", "零杠杆分配 50%加密+50%美股(季度再平衡)", "零隐性杠杆分配", cal, cr50R100A2.DailyEq, 5000.0, usRes.DailyEq, 0.50, null, 0.0, true, cr50R100A2));
            list.Add(EvalCombined("SPLIT_50C_50US_R075_A2", "零杠杆分配 50%加密(0.75%·2%息)+50%美股B1.5%", "零隐性杠杆分配", cal, cr50R075A2.DailyEq, 5000.0, usRes.DailyEq, 0.50, null, 0.0, false, cr50R075A2));
            list.Add(EvalCombined("SPLIT_50C_35US_15GLD", "零杠杆分配 50%加密+35%美股+15%独立黄金", "零隐性杠杆分配", cal, cr50R100A2.DailyEq, 5000.0, usRes.DailyEq, 0.35, gMap, 0.15, false, cr50R100A2));

            // Group II: Route 1 + Route 2 Margin-Efficiency Overlay
            list.Add(EvalCombined("OVL_70C_30US_R075_A2", "分层叠加 70%加密垫(等效0.75%→子1.07%)+30%美股", "路线1+2分层叠加", cal, ov70R075A2.DailyEq, 7000.0, usRes.DailyEq, 0.30, null, 0.0, false, ov70R075A2));
            list.Add(EvalCombined("OVL_70C_30US_R100_A2", "分层叠加 70%加密垫(等效1.00%→子1.43%)+30%美股", "路线1+2分层叠加", cal, ov70R100A2.DailyEq, 7000.0, usRes.DailyEq, 0.30, null, 0.0, false, ov70R100A2));
            list.Add(EvalCombined("OVL_70C_30US_R100_A4", "分层叠加 70%加密垫(等效1.00%·4%息)+30%美股", "路线1+2分层叠加", cal, ov70R100A4.DailyEq, 7000.0, usRes.DailyEq, 0.30, null, 0.0, false, ov70R100A4));
            list.Add(EvalCombined("OVL_60C_40US_R100_A2", "分层叠加 60%加密垫(等效1.00%→子1.67%)+40%美股", "路线1+2分层叠加", cal, ov60R100A2.DailyEq, 6000.0, usRes.DailyEq, 0.40, null, 0.0, false, ov60R100A2));
            list.Add(EvalCombined("OVL_70C_30GLD_R100_A2", "分层叠加 70%加密垫(等效1.00%→子1.43%)+30%独立黄金", "路线1+2分层叠加", cal, ov70R100A2.DailyEq, 7000.0, null, 0.0, gMap, 0.30, false, ov70R100A2));
            return list;
        };

        var mainList = runMatrix(true);
        var oosList  = runMatrix(false);

        // 3) Cross-track correlation diagnostics on overlapping US trading days
        Func<UsRunResult, Dictionary<string, double>, string, string, double> calcCorr = (usR, crMap, dMin, dMax) =>
        {
            var rU = new List<double>(); var rC = new List<double>();
            double prevU = -1, prevC = -1;
            foreach (var d in usR.Dates)
            {
                if (string.CompareOrdinal(d, dMin) < 0 || string.CompareOrdinal(d, dMax) > 0) continue;
                if (!crMap.ContainsKey(d)) continue;
                double cu = usR.DailyEq[d], cc = crMap[d];
                if (prevU > 0 && prevC > 0) { rU.Add(cu / prevU - 1.0); rC.Add(cc / prevC - 1.0); }
                prevU = cu; prevC = cc;
            }
            return PearsonCorr(rU, rC);
        };
        var crMainMap = mainList.First(x => x.id == "CR_A2_R100").dailyEqMap;
        var crOosMap  = oosList.First(x => x.id == "CR_A2_R100").dailyEqMap;
        var corrDiag = new Dictionary<string, object>
        {
            { "main_2021_2026_corr", calcCorr(usMain, crMainMap, "2021-08-01", "2026-12-02") },
            { "oos_2018_2021_corr", calcCorr(usOos, crOosMap, "2018-01-01", "2021-07-31") },
            { "covid_2020_312_corr", calcCorr(usOos, crOosMap, "2020-02-15", "2020-04-15") },
            { "bear_2022_corr", calcCorr(usMain, crMainMap, "2022-01-01", "2022-12-31") }
        };

        // 4) Physical Truncation Zero-Lookahead Self-Check (3 cutoffs)
        var cutoffs = new List<Dictionary<string, object>>();
        var cutoffSpecs = new[]
        {
            Tuple.Create("OOS", "2020-01-01", false, oosStartMs, UtcMs(2020, 1, 1)),
            Tuple.Create("MAIN", "2023-01-01", true, mainStartMs, UtcMs(2023, 1, 1)),
            Tuple.Create("MAIN", "2025-01-01", true, mainStartMs, UtcMs(2025, 1, 1))
        };
        foreach (var cs in cutoffSpecs)
        {
            string period = cs.Item1, cDate = cs.Item2; bool isM = cs.Item3; long sMs = cs.Item4, cutMs = cs.Item5;
            var usCutUni = BuildUsUniverse(dataRoot, metaPath, cDate);
            string prevDay = DateTime.ParseExact(cDate, "yyyy-MM-dd", CultureInfo.InvariantCulture).AddDays(-1).ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
            var usCutRes = RunUsB15(usCutUni.Item1, usCutUni.Item2, isM ? "2021-08-01" : "2018-01-01", prevDay);

            var btcCutRaw = LoadCryptoCsv(isM ? Path.Combine(longDir, "crypto_BTCUSDT_4h.csv") : Path.Combine(auditDir, "oos18_BTCUSDT_4h.csv"), cutMs);
            var btcCut1d = AggregateDaily(btcCutRaw);
            var coinsCut = new List<CoinData>();
            foreach (var s in (isM ? core6 : oos10))
                coinsCut.Add(BuildCoin(s, isM ? Path.Combine(longDir, "crypto_" + s + "_4h.csv") : Path.Combine(auditDir, "oos18_" + s + "_4h.csv"),
                    isM ? Path.Combine(auditDir, "funding_" + s + ".csv") : "", btcCut1d, cutMs));

            var calCut = BuildCalDates(isM ? "2021-08-01" : "2018-01-01", prevDay);
            var crCutSplit = RunCryptoV7(coinsCut, coinsCut[0], sMs, cutMs, 5000.0, 0.0100, 0.02, 0.50, 2.0, isM, 0.10, 0.05);
            var crCutOvl   = RunCryptoV7(coinsCut, coinsCut[0], sMs, cutMs, 7000.0, 0.0100 / 0.70, 0.02, 0.50 / 0.70, 3.0, isM, 0.10, 0.05);

            var pmCutSplit = EvalCombined("SPLIT_50C_50US_R100_A2", "", "", calCut, crCutSplit.DailyEq, 5000.0, usCutRes.DailyEq, 0.50, null, 0.0, false, crCutSplit);
            var pmCutOvl   = EvalCombined("OVL_70C_30US_R100_A2", "", "", calCut, crCutOvl.DailyEq, 7000.0, usCutRes.DailyEq, 0.30, null, 0.0, false, crCutOvl);

            var fullList = isM ? mainList : oosList;
            var fullSplit = fullList.First(x => x.id == "SPLIT_50C_50US_R100_A2");
            var fullOvl   = fullList.First(x => x.id == "OVL_70C_30US_R100_A2");

            double diffSplit = 0.0, diffOvl = 0.0;
            foreach (var d in calCut)
            {
                if (fullSplit.dailyEqMap.ContainsKey(d) && pmCutSplit.dailyEqMap.ContainsKey(d))
                    diffSplit = Math.Max(diffSplit, Math.Abs(fullSplit.dailyEqMap[d] - pmCutSplit.dailyEqMap[d]));
                if (fullOvl.dailyEqMap.ContainsKey(d) && pmCutOvl.dailyEqMap.ContainsKey(d))
                    diffOvl = Math.Max(diffOvl, Math.Abs(fullOvl.dailyEqMap[d] - pmCutOvl.dailyEqMap[d]));
            }
            cutoffs.Add(new Dictionary<string, object>
            {
                { "period", period }, { "cutoffDate", cDate },
                { "splitMaxDailyEqDiff", Math.Round(diffSplit, 6) },
                { "overlayMaxDailyEqDiff", Math.Round(diffOvl, 6) },
                { "passed", diffSplit < 1e-6 && diffOvl < 1e-6 }
            });
        }

        // 5) 10,000x 5-Year Daily 30-Day Moving Block Bootstrap (Main 2021-08 ~ 2026-12)
        string[] bootIds = new[] { "US_B15_100", "CR_A2_R075", "CR_A2_R100", "SPLIT_70C_30US_R100_A2", "SPLIT_50C_50US_R100_A2", "SPLIT_50C_50US_R075_A2", "OVL_70C_30US_R075_A2", "OVL_70C_30US_R100_A2", "OVL_60C_40US_R100_A2" };
        var bootList = new List<Dictionary<string, object>>();
        foreach (var bid in bootIds)
        {
            var pm = mainList.First(x => x.id == bid);
            bootList.Add(RunMovingBlockBootstrap(pm.id, pm.name, pm.dailyRets, 10000, 1825, 30));
        }

        // 6) Extreme Cross-Asset Crash Shock Matrix (Simultaneous US + Crypto Crash)
        // Worst case: US 100% invested (1.0x spot, eats full US drop); Crypto 3 full long slots with typical 5% SL distance:
        // Notional of 3 crypto slots = 3 * (subEq * subRiskPct / 0.05) = 60 * subRiskPct * subEq (capped at 3.0 * subEq)
        // Shock 1 (Normal Dual Crash): US -10%, Crypto -35% (SL fills with +2% slip => 1.4R loss per slot)
        // Shock 2 (Severe Dual Crash): US -20%, Crypto -50% (SL fills with +5% slip => 2.0R loss per slot)
        // Shock 3 (Liquidity Vacuum):  US -20%, Crypto -50% (No SL fill, full -50% gap on all 3 crypto slots!)
        var shockDefs = new[]
        {
            Tuple.Create("US_B15_100", "纯美股 B 1.5%", 0.0, 0.0, 1.0, 0.0),
            Tuple.Create("CR_A2_R075", "纯加密 0.75%", 1.0, 0.0075, 0.0, 0.0),
            Tuple.Create("CR_A2_R100", "纯加密 1.00%", 1.0, 0.0100, 0.0, 0.0),
            Tuple.Create("SPLIT_50C_50US_R100_A2", "零杠杆 50%加密(1%)+50%美股", 0.50, 0.0100, 0.50, 0.0),
            Tuple.Create("SPLIT_70C_30US_R100_A2", "零杠杆 70%加密(1%)+30%美股", 0.70, 0.0100, 0.30, 0.0),
            Tuple.Create("OVL_70C_30US_R075_A2", "分层 70%加密垫(子1.07%)+30%美股", 0.70, 0.0075 / 0.70, 0.30, 0.0),
            Tuple.Create("OVL_70C_30US_R100_A2", "分层 70%加密垫(子1.43%)+30%美股", 0.70, 0.0100 / 0.70, 0.30, 0.0),
            Tuple.Create("OVL_60C_40US_R100_A2", "分层 60%加密垫(子1.67%)+40%美股", 0.60, 0.0100 / 0.60, 0.40, 0.0),
            Tuple.Create("OVL_70C_30GLD_R100_A2", "分层 70%加密垫(子1.43%)+30%黄金", 0.70, 0.0100 / 0.70, 0.0, 0.30)
        };
        var shocks = new List<Dictionary<string, object>>();
        foreach (var sd in shockDefs)
        {
            double wC = sd.Item3, subR = sd.Item4, wU = sd.Item5, wG = sd.Item6;
            double crLevAt3Slots = Math.Min(3.0, 3.0 * subR / 0.05); // 3 slots at 5% SL distance
            double s1CrSubLoss = 3.0 * subR * 1.4;
            double s2CrSubLoss = 3.0 * subR * 2.0;
            double s3CrSubLoss = Math.Min(1.0, crLevAt3Slots * 0.50); // capped at 100% sub-account wipeout (isolated sub-account)

            double s1Tot = -(wC * s1CrSubLoss + wU * 0.10 + wG * 0.03) * 100.0;
            double s2Tot = -(wC * s2CrSubLoss + wU * 0.20 + wG * 0.05) * 100.0;
            double s3Tot = -(wC * s3CrSubLoss + wU * 0.20 + wG * 0.05) * 100.0;
            double s3SubRemPct = wC > 0 ? Math.Max(0.0, (1.0 - s3CrSubLoss) * 100.0) : 100.0;
            bool s3SubLiq = wC > 0 && (1.0 - s3CrSubLoss <= 0.10);

            shocks.Add(new Dictionary<string, object>
            {
                { "id", sd.Item1 }, { "name", sd.Item2 },
                { "crSubLev3Slots", Math.Round(crLevAt3Slots, 2) },
                { "shock1TotPct", Math.Round(s1Tot, 2) },
                { "shock2TotPct", Math.Round(s2Tot, 2) },
                { "shock3VacTotPct", Math.Round(s3Tot, 2) },
                { "shock3SubRemPct", Math.Round(s3SubRemPct, 1) },
                { "shock3SubLiq", s3SubLiq }
            });
        }

        Func<PortMetrics, Dictionary<string, object>> toObj = (pm) => new Dictionary<string, object>
        {
            { "id", pm.id }, { "name", pm.name }, { "group", pm.group },
            { "retPct", pm.retPct }, { "cagrPct", pm.cagrPct }, { "maxDdPct", pm.maxDdPct },
            { "maxUwMonths", pm.maxUwMonths }, { "calmar", pm.calmar }, { "sharpe", pm.sharpe },
            { "dd312Pct", pm.dd312Pct }, { "dd519Pct", pm.dd519Pct },
            { "subMaxDdPct", pm.subMaxDdPct }, { "subPeakEffLev", pm.subPeakEffLev },
            { "subMinEqPct", pm.subMinEqPct }, { "subBarsLevGt3", pm.subBarsLevGt3 },
            { "subBarsLevGt5", pm.subBarsLevGt5 }, { "subLiquidated", pm.subLiquidated },
            { "yearlyRet", pm.yearlyRet }
        };

        var root = new Dictionary<string, object>
        {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss") },
            { "lookaheadViolations", LookaheadViolations },
            { "gate0", new Dictionary<string, object>
                {
                    { "us10y", new Dictionary<string, object> { { "trades", usGate0.Trades }, { "retPct", Math.Round(usGate0.RetPct, 2) }, { "maxDdPct", Math.Round(usGate0.MaxDdPct, 2) }, { "maxLev", Math.Round(usGate0.MaxGrossLev, 4) }, { "passed", g0UsOk } } },
                    { "cryptoMain", new Dictionary<string, object> { { "trades", crGate0Main.Trades }, { "retPct", Math.Round(crGate0Main.RetPct, 2) }, { "maxDdPct", Math.Round(crGate0Main.MaxDdPct, 2) }, { "passed", g0CrMainOk } } },
                    { "cryptoOos", new Dictionary<string, object> { { "trades", crGate0Oos.Trades }, { "retPct", Math.Round(crGate0Oos.RetPct, 2) }, { "maxDdPct", Math.Round(crGate0Oos.MaxDdPct, 2) }, { "passed", g0CrOosOk } } }
                }
            },
            { "correlation", corrDiag },
            { "cutoff_audit", cutoffs },
            { "main_2021_2026", mainList.Select(toObj).ToList() },
            { "oos_2018_2021", oosList.Select(toObj).ToList() },
            { "bootstrap_10k_daily30", bootList },
            { "dual_crash_shock", shocks }
        };

        var jssOut = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        File.WriteAllText(outJson, jssOut.Serialize(root), new System.Text.UTF8Encoding(false));
        Console.WriteLine("LookaheadViolations: " + LookaheadViolations);
        Console.WriteLine("Saved JSON => " + outJson);
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies "System.Web.Extensions"
[CrossAssetR1R2Engine]::MainRun($DataRoot, $MetaPath, $LongDir, $AuditDir, $Gold1dPath, $OutJson)
