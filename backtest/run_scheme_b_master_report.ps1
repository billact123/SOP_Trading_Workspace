# 方案 B 进取档终极综合收益与多资金规模回溯引擎（65% 美股 SOP_US_v4 B 1.5% + 35% 加密 SOP_Crypto_v7 @ 1.43% 子账号风险）
# 100% 真实历史数据（2018-01 ~ 2026-12 共 8.9 年）+ Gate 0 精确对齐 + 10,000 次块抽样 + 2W/5W/10W/20W/50W 资金缩放
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_scheme_b_master_report.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataRoot    = Join-Path $BacktestDir "data"
$MetaPath    = Join-Path $DataRoot "us_v2_expand\meta_37.json"
$LongDir     = Join-Path $DataRoot "v6_longterm"
$AuditDir    = Join-Path $DataRoot "crypto_v8_audit"
$OutJson     = Join-Path $BacktestDir "results_scheme_b_master.json"

# Directly load and reuse the already-verified CrossAssetR1R2Engine from run_backtest_cross_asset_r1_r2.ps1?
# Better: standalone self-contained C# class with exact same Gate 0 engines + Scheme B 65/35 Master analytics!
$csCode = @'
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;

public class SchemeBMasterEngine
{
    public static int LookaheadViolations = 0;

    // --- US Engine (Exact Gate 0 Parity) ---
    public class UsBar { public long OpenTime, CloseTime; public string DateStr; public int Year, YmKey; public double Open, High, Low, Close, Volume; }
    public class UsPre
    {
        public string Symbol, CnName, Cat;
        public List<UsBar> Bars;
        public int N;
        public double[] Close, High, Low, Volume, Sma5, Ema20, Ema50, Ema100, Ema200, Atr14, Rsi2, Rsi7, Hh40, VolSma20, MyR63, SpyR63, AtrPct;
        public int[] Regime;
        public Dictionary<string, int> ByDate = new Dictionary<string, int>();
    }
    public class UsOpenPos { public string Symbol, Eng, EntryDate; public int EntryBarIdx, HoldDays; public double Qty, EntryPrice, InitialSl, CurSl, PeakFav, RiskDist; public bool PendingExit; }
    public class UsCand { public string Symbol, Eng, SignalDate; public double SignalClose, InitialSl, Atr14, Rs63; }
    public class UsRunResult { public int Trades; public double RetPct, MaxDdPct, MaxGrossLev; public Dictionary<string, double> DailyEq = new Dictionary<string, double>(); public List<string> Dates = new List<string>(); }

    static List<UsBar> LoadUsCsv(string path)
    {
        var list = new List<UsBar>(); var lines = File.ReadAllLines(path);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++)
        {
            var ln = lines[i].Trim(); if (ln.Length == 0) continue;
            var p = ln.Split(','); if (p.Length < 7) continue;
            long ot = long.Parse(p[0], CultureInfo.InvariantCulture), ct = long.Parse(p[1], CultureInfo.InvariantCulture);
            var dt = epoch.AddMilliseconds(ot); double vol = 0.0; double.TryParse(p[6], NumberStyles.Any, CultureInfo.InvariantCulture, out vol);
            list.Add(new UsBar { OpenTime = ot, CloseTime = ct, DateStr = dt.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture), Year = dt.Year, YmKey = dt.Year * 100 + dt.Month, Open = double.Parse(p[2], CultureInfo.InvariantCulture), High = double.Parse(p[3], CultureInfo.InvariantCulture), Low = double.Parse(p[4], CultureInfo.InvariantCulture), Close = double.Parse(p[5], CultureInfo.InvariantCulture), Volume = vol });
        }
        return list;
    }

    static double[] UsSma(double[] s, int l) { int n = s.Length; var r = new double[n]; for (int i = 0; i < n; i++) r[i] = double.NaN; double a = 0; for (int i = 0; i < n; i++) { a += s[i]; if (i >= l) a -= s[i - l]; if (i >= l - 1) r[i] = a / l; } return r; }
    static double[] UsEma(double[] s, int l) { int n = s.Length; var r = new double[n]; for (int i = 0; i < n; i++) r[i] = double.NaN; if (n < l) return r; double a = 0; for (int i = 0; i < l; i++) a += s[i]; double p = a / l; r[l - 1] = p; double k = 2.0 / (l + 1.0); for (int i = l; i < n; i++) { p = k * s[i] + (1.0 - k) * p; r[i] = p; } return r; }
    static double[] UsAtr(List<UsBar> b, int l) { int n = b.Count; var tr = new double[n]; var r = new double[n]; for (int i = 0; i < n; i++) r[i] = double.NaN; if (n == 0) return r; tr[0] = b[0].High - b[0].Low; for (int i = 1; i < n; i++) tr[i] = Math.Max(b[i].High - b[i].Low, Math.Max(Math.Abs(b[i].High - b[i - 1].Close), Math.Abs(b[i].Low - b[i - 1].Close))); if (n < l) return r; double s = 0; for (int i = 0; i < l; i++) s += tr[i]; double m = s / l; r[l - 1] = m; for (int i = l; i < n; i++) { m = (m * (l - 1) + tr[i]) / l; r[i] = m; } return r; }
    static double[] UsRsi(double[] s, int l) { int n = s.Length; var r = new double[n]; for (int i = 0; i < n; i++) r[i] = double.NaN; if (n <= l) return r; double ag = 0, al = 0; for (int i = 1; i <= l; i++) { double d = s[i] - s[i - 1]; if (d > 0) ag += d; else al += -d; } ag /= l; al /= l; r[l] = al == 0 ? 100.0 : (ag == 0 ? 0.0 : 100.0 - 100.0 / (1.0 + ag / al)); for (int i = l + 1; i < n; i++) { double d = s[i] - s[i - 1]; ag = (ag * (l - 1) + (d > 0 ? d : 0.0)) / l; al = (al * (l - 1) + (d < 0 ? -d : 0.0)) / l; r[i] = al == 0 ? 100.0 : (ag == 0 ? 0.0 : 100.0 - 100.0 / (1.0 + ag / al)); } return r; }
    static double[] UsHhPrev(double[] h, int l) { int n = h.Length; var r = new double[n]; for (int i = 0; i < n; i++) r[i] = double.NaN; for (int i = l; i < n; i++) { double mx = double.MinValue; for (int j = i - l; j < i; j++) if (h[j] > mx) mx = h[j]; r[i] = mx; } return r; }
    static double[] UsAlign(List<UsBar> t, List<UsBar> sb, double[] sv) { int n = t.Count; var r = new double[n]; for (int i = 0; i < n; i++) r[i] = double.NaN; int j = -1; for (int i = 0; i < n; i++) { string dt = t[i].DateStr; while (j + 1 < sb.Count && string.CompareOrdinal(sb[j + 1].DateStr, dt) <= 0) j++; if (j >= 0) r[i] = sv[j]; } return r; }

    static Tuple<List<UsPre>, UsPre> BuildUsUniverse(string dataRoot, string metaPath)
    {
        var jss = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        var meta = jss.Deserialize<Dictionary<string, object>>(File.ReadAllText(metaPath));
        var items = (IEnumerable)meta["items"]; var vixObj = (Dictionary<string, object>)meta["vix"];
        var vixBars = LoadUsCsv(Path.Combine(dataRoot, Path.Combine((string)vixObj["dir"], (string)vixObj["csv"])));
        List<UsBar> qqqBars = null, spyBars = null;
        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"], p = Path.Combine(dataRoot, Path.Combine((string)it["dir"], (string)it["csv"]));
            if (sym == "QQQUSDT") qqqBars = LoadUsCsv(p); if (sym == "SPYUSDT") spyBars = LoadUsCsv(p);
        }
        var qClose = qqqBars.Select(b => b.Close).ToArray(); var qE50 = UsEma(qClose, 50); var qE200 = UsEma(qClose, 200);
        var vAligned = UsAlign(qqqBars, vixBars, vixBars.Select(b => b.Close).ToArray());
        var qReg = new double[qqqBars.Count];
        for (int i = 0; i < qqqBars.Count; i++)
        {
            if (double.IsNaN(qE50[i]) || double.IsNaN(qE200[i])) { qReg[i] = 2; continue; }
            bool bear = (qClose[i] < qE200[i] && qE50[i] < qE200[i]);
            bool vHigh = !double.IsNaN(vAligned[i]) && vAligned[i] >= 28.0;
            qReg[i] = bear ? -1 : ((qClose[i] > qE50[i] && qE50[i] > qE200[i] && !vHigh) ? 2 : 1);
        }
        var sClose = spyBars.Select(b => b.Close).ToArray(); var sR63 = new double[spyBars.Count];
        for (int i = 0; i < spyBars.Count; i++) sR63[i] = (i >= 63 && sClose[i - 63] > 0) ? (sClose[i] / sClose[i - 63] - 1.0) : double.NaN;

        var pres = new List<UsPre>(); UsPre qqqPre = null;
        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"], cn = (string)it["cnName"], cat = (string)it["cat"];
            if (cat == "etf_inv" || cat == "gold") continue;
            var bars = LoadUsCsv(Path.Combine(dataRoot, Path.Combine((string)it["dir"], (string)it["csv"]))); int n = bars.Count;
            var cl = bars.Select(b => b.Close).ToArray(); var hi = bars.Select(b => b.High).ToArray(); var lo = bars.Select(b => b.Low).ToArray(); var vl = bars.Select(b => b.Volume).ToArray();
            var atr = UsAtr(bars, 14); var atrPct = new double[n]; var myR63 = new double[n]; var byDate = new Dictionary<string, int>(n);
            for (int i = 0; i < n; i++) { byDate[bars[i].DateStr] = i; atrPct[i] = (!double.IsNaN(atr[i]) && cl[i] > 0) ? (atr[i] / cl[i]) : 0.0; myR63[i] = (i >= 63 && cl[i - 63] > 0) ? (cl[i] / cl[i - 63] - 1.0) : double.NaN; }
            var regD = UsAlign(bars, qqqBars, qReg); var regI = new int[n]; for (int i = 0; i < n; i++) regI[i] = double.IsNaN(regD[i]) ? 2 : (int)Math.Round(regD[i]);
            var pre = new UsPre { Symbol = sym, CnName = cn, Cat = cat, Bars = bars, N = n, Close = cl, High = hi, Low = lo, Volume = vl, Sma5 = UsSma(cl, 5), Ema20 = UsEma(cl, 20), Ema50 = UsEma(cl, 50), Ema100 = UsEma(cl, 100), Ema200 = UsEma(cl, 200), Atr14 = atr, Rsi2 = UsRsi(cl, 2), Rsi7 = UsRsi(cl, 7), Hh40 = UsHhPrev(hi, 40), VolSma20 = UsSma(vl, 20), MyR63 = myR63, SpyR63 = UsAlign(bars, spyBars, sR63), AtrPct = atrPct, Regime = regI, ByDate = byDate };
            pres.Add(pre); if (sym == "QQQUSDT") qqqPre = pre;
        }
        return Tuple.Create(pres, qqqPre);
    }

    static UsRunResult RunUsB15(List<UsPre> pres, UsPre qqqPre, string startDate, string endDate)
    {
        var preMap = pres.ToDictionary(x => x.Symbol, x => x);
        var dates = qqqPre.Bars.Where(b => string.CompareOrdinal(b.DateStr, startDate) >= 0 && string.CompareOrdinal(b.DateStr, endDate) <= 0).Select(b => b.DateStr).ToList();
        double cash = 10000.0, coreQty = 0.0, feeSide = 0.0005;
        var openMap = new Dictionary<string, UsOpenPos>(); var pendingCands = new List<UsCand>(); var lastSigIdx = new Dictionary<string, int>();
        int trades = 0; double peakEq = 10000.0, maxDd = 0.0, maxLev = 0.0;
        var res = new UsRunResult { Dates = dates }; if (dates.Count == 0) return res;
        int lastMacroRegime = 2; int fIdx = qqqPre.ByDate[dates[0]]; if (fIdx > 0) lastMacroRegime = qqqPre.Regime[fIdx - 1];

        foreach (var d in dates)
        {
            int qIdx = qqqPre.ByDate[d]; var qBar = qqqPre.Bars[qIdx];
            foreach (var p in openMap.Values.Where(x => x.PendingExit).ToList())
            {
                var pre = preMap[p.Symbol]; int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                cash += p.Qty * pre.Bars[bi].Open * (1.0 - feeSide); trades++; openMap.Remove(p.Symbol);
            }
            double sh = lastMacroRegime == 2 ? 1.0 : (lastMacroRegime == 1 ? 0.5 : 0.0);
            if (sh <= 0.0 && coreQty > 0.0) { cash += coreQty * qBar.Open * (1.0 - feeSide); coreQty = 0.0; }
            if (pendingCands.Count > 0)
            {
                pendingCands.Sort((a, b) => b.Rs63.CompareTo(a.Rs63));
                foreach (var cand in pendingCands)
                {
                    if (openMap.ContainsKey(cand.Symbol) || openMap.Count >= 8) continue;
                    int cA = openMap.Values.Count(o => o.Eng == "A"), cC = openMap.Values.Count(o => o.Eng == "C");
                    if ((cand.Eng == "A" && cA >= 4) || (cand.Eng == "C" && cC >= 2)) continue;
                    var pre = preMap[cand.Symbol]; int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                    double openPx = pre.Bars[bi].Open, sd = openPx - cand.InitialSl;
                    if (sd <= 0.0 || sd < 0.5 * cand.Atr14 || sd > 5.0 * cand.Atr14) continue;
                    double satVal = 0.0; foreach (var op in openMap.Values) { var opP = preMap[op.Symbol]; int obi; satVal += op.Qty * (opP.ByDate.TryGetValue(d, out obi) ? opP.Bars[obi].Open : op.EntryPrice); }
                    double eqOpen = cash + satVal + coreQty * qBar.Open;
                    double targetNot = Math.Min((eqOpen * 0.015 / sd) * openPx, Math.Min(eqOpen * 0.50, Math.Max(0.0, eqOpen - satVal)));
                    if (targetNot < 20.0) continue;
                    double needCash = targetNot * (1.0 + feeSide);
                    if (cash < needCash && coreQty > 0.0) { double sq = Math.Min(coreQty, ((needCash - cash) / qBar.Open) / (1.0 - feeSide)); cash += sq * qBar.Open * (1.0 - feeSide); coreQty -= sq; if (coreQty < 1e-8) coreQty = 0.0; }
                    targetNot = Math.Min(targetNot, cash / (1.0 + feeSide)); if (targetNot < 20.0) continue;
                    cash -= targetNot * (1.0 + feeSide);
                    openMap[cand.Symbol] = new UsOpenPos { Symbol = cand.Symbol, Eng = cand.Eng, EntryDate = d, EntryBarIdx = bi, HoldDays = 0, Qty = targetNot / openPx, EntryPrice = openPx, InitialSl = cand.InitialSl, CurSl = cand.InitialSl, PeakFav = openPx, RiskDist = sd };
                }
                pendingCands.Clear();
            }
            if (sh > 0.0)
            {
                double satVal = 0.0; foreach (var op in openMap.Values) { var opP = preMap[op.Symbol]; int obi; satVal += op.Qty * (opP.ByDate.TryGetValue(d, out obi) ? opP.Bars[obi].Open : op.EntryPrice); }
                double coreVal = coreQty * qBar.Open, eqOpen = cash + satVal + coreVal, tgt = Math.Max(0.0, eqOpen - satVal) * sh, diff = tgt - coreVal;
                if ((coreVal <= 1e-6 && tgt >= 0.05 * eqOpen) || Math.Abs(diff) >= 0.05 * eqOpen)
                {
                    if (diff > 0.0) { double buyUsd = Math.Min(diff, cash / (1.0 + feeSide)); if (buyUsd >= 20.0) { coreQty += buyUsd / qBar.Open; cash -= buyUsd * (1.0 + feeSide); } }
                    else if (diff < 0.0 && coreQty > 0.0) { double sq = Math.Min(coreQty, (-diff) / qBar.Open); cash += sq * qBar.Open * (1.0 - feeSide); coreQty -= sq; if (coreQty < 1e-8) coreQty = 0.0; }
                }
            }
            var toClose = new List<string>();
            foreach (var kv in openMap)
            {
                var p = kv.Value; var pre = preMap[p.Symbol]; int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                bool isEd = (bi == p.EntryBarIdx); var bar = pre.Bars[bi];
                if (!isEd && (bar.Open <= p.CurSl || bar.Low <= p.CurSl)) { double exPx = (bar.Open <= p.CurSl) ? bar.Open : p.CurSl; cash += p.Qty * exPx * (1.0 - feeSide); trades++; toClose.Add(p.Symbol); }
                else if (!isEd)
                {
                    if (p.Eng == "A" && !double.IsNaN(pre.Atr14[bi])) { if (bar.High > p.PeakFav) p.PeakFav = bar.High; double cnd = p.PeakFav - 3.5 * pre.Atr14[bi]; if (cnd > p.CurSl) p.CurSl = cnd; }
                    else if (p.Eng == "C") { p.HoldDays++; if ((!double.IsNaN(pre.Sma5[bi]) && bar.Close > pre.Sma5[bi]) || p.HoldDays >= 10) p.PendingExit = true; }
                }
            }
            foreach (var s in toClose) openMap.Remove(s);
            foreach (var pre in pres)
            {
                if (openMap.ContainsKey(pre.Symbol) || pre.Symbol == "QQQUSDT") continue;
                int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                int ls; if (lastSigIdx.TryGetValue(pre.Symbol, out ls) && (bi - ls < 3)) continue;
                if (double.IsNaN(pre.Ema200[bi]) || double.IsNaN(pre.Atr14[bi]) || pre.Atr14[bi] <= 0 || double.IsNaN(pre.Hh40[bi]) || double.IsNaN(pre.Rsi2[bi]) || double.IsNaN(pre.Sma5[bi]) || pre.AtrPct[bi] < 0.025) continue;
                var bar = pre.Bars[bi]; int reg = pre.Regime[bi];
                double myR = pre.MyR63[bi], spR = pre.SpyR63[bi]; bool rsOk = double.IsNaN(spR) || (!double.IsNaN(myR) && myR >= spR);
                double rsVal = (!double.IsNaN(myR) && !double.IsNaN(spR)) ? (myR - spR) : 0.0;
                bool volOk = !double.IsNaN(pre.VolSma20[bi]) && pre.VolSma20[bi] > 0 && bar.Volume >= 1.2 * pre.VolSma20[bi];
                bool rawA = (pre.Cat != "etf_pos") && (reg >= 1) && rsOk && ((reg != 1) || (rsVal >= 0.15)) && volOk && (bar.Close > pre.Hh40[bi]) && (bar.Close > pre.Ema100[bi]) && (bar.Close > bar.Open);
                bool rawC = (reg == 2) && (bar.Close > pre.Ema200[bi]) && (pre.Rsi2[bi] <= 3.0);
                if (rawA) { lastSigIdx[pre.Symbol] = bi; pendingCands.Add(new UsCand { Symbol = pre.Symbol, Eng = "A", SignalDate = d, SignalClose = bar.Close, InitialSl = bar.Close - 2.0 * pre.Atr14[bi], Atr14 = pre.Atr14[bi], Rs63 = rsVal }); }
                else if (rawC) { lastSigIdx[pre.Symbol] = bi; pendingCands.Add(new UsCand { Symbol = pre.Symbol, Eng = "C", SignalDate = d, SignalClose = bar.Close, InitialSl = bar.Close - 3.0 * pre.Atr14[bi], Atr14 = pre.Atr14[bi], Rs63 = rsVal }); }
            }
            lastMacroRegime = qqqPre.Regime[qIdx];
            double satClose = 0.0; foreach (var op in openMap.Values) { var opP = preMap[op.Symbol]; int obi; satClose += op.Qty * (opP.ByDate.TryGetValue(d, out obi) ? opP.Bars[obi].Close : op.EntryPrice); }
            double eqClose = cash + satClose + coreQty * qBar.Close;
            if (eqClose > peakEq) peakEq = eqClose;
            maxDd = Math.Max(maxDd, peakEq > 0 ? (peakEq - eqClose) / peakEq : 0.0);
            maxLev = Math.Max(maxLev, eqClose > 0 ? (satClose + coreQty * qBar.Close) / eqClose : 0.0);
            res.DailyEq[d] = eqClose;
        }
        res.Trades = trades; res.RetPct = (res.DailyEq[dates[dates.Count - 1]] / 10000.0 - 1.0) * 100.0; res.MaxDdPct = maxDd * 100.0; res.MaxGrossLev = maxLev;
        return res;
    }

    // --- Crypto Engine (Exact Gate 0 Parity) ---
    public struct CBar { public long openMs, closeMs; public double o, h, l, c, v; public int utcKey, year; public string dateStr; public bool isWeekendUtc; }
    public class FundingSeries { public long[] times; public double[] rates; }
    public class CoinData { public string sym; public CBar[] b4h, b1d; public FundingSeries funding; public double[] hE200, hAtr14, hBbM, hBbS, hRsi7, hVolSma20, hh40, ll40, hDayAdx14, hRs63; public bool[] hDayReady, hDayBull, hDayBear; public Dictionary<long, int> idx4h = new Dictionary<long, int>(); }
    public class CryptoCand { public string sym, eng; public int dir; public long entryOpenMs; public double entryOpen, sl, atr, score, tpMult, trailAtr; }
    public class CryptoOpenPos { public string sym, eng; public int dir; public long entryMs; public double entry, curSl, qty, notional, rDol, tpPrice, trailAtr, peakFav; }
    public class CryptoRunResult { public int Trades, BarsLevGt3; public bool Liquidated; public double InitEq, FinalEq, RetPct, MaxDdPct, PeakEffLev; public Dictionary<string, double> DailyEq = new Dictionary<string, double>(); public List<double> DailyRets = new List<double>(); }

    static double[] CSma(double[] arr, int len) { int n = arr.Length; var o = new double[n]; for (int i = 0; i < n; i++) o[i] = double.NaN; double s = 0; int vc = 0; for (int i = 0; i < n; i++) { double x = arr[i]; if (!double.IsNaN(x)) { s += x; vc++; } else { s = 0; vc = 0; continue; } if (i >= len && !double.IsNaN(arr[i - len])) s -= arr[i - len]; if (vc >= len) o[i] = s / len; } return o; }
    static double[] CEma(double[] arr, int len) { int n = arr.Length; var o = new double[n]; for (int i = 0; i < n; i++) o[i] = double.NaN; double k = 2.0 / (len + 1.0), s = 0; int c = 0; bool sd = false; for (int i = 0; i < n; i++) { double x = arr[i]; if (double.IsNaN(x)) { s = 0; c = 0; sd = false; continue; } if (!sd) { s += x; c++; if (c == len) { o[i] = s / len; sd = true; } } else o[i] = k * x + (1.0 - k) * o[i - 1]; } return o; }
    static double[] CRma(double[] arr, int len) { int n = arr.Length; var o = new double[n]; for (int i = 0; i < n; i++) o[i] = double.NaN; double s = 0; int c = 0; bool sd = false; for (int i = 0; i < n; i++) { double x = arr[i]; if (double.IsNaN(x)) { s = 0; c = 0; sd = false; continue; } if (!sd) { s += x; c++; if (c == len) { o[i] = s / len; sd = true; } } else o[i] = (o[i - 1] * (len - 1) + x) / len; } return o; }
    static double[] CStdev(double[] arr, int len) { int n = arr.Length; var o = new double[n]; for (int i = 0; i < n; i++) o[i] = double.NaN; for (int i = len - 1; i < n; i++) { double s = 0; bool ok = true; for (int j = i - len + 1; j <= i; j++) { if (double.IsNaN(arr[j])) { ok = false; break; } s += arr[j]; } if (!ok) continue; double m = s / len, sq = 0; for (int j = i - len + 1; j <= i; j++) { double d = arr[j] - m; sq += d * d; } o[i] = Math.Sqrt(sq / len); } return o; }
    static double[] CAtr(CBar[] b, int len) { int n = b.Length; var tr = new double[n]; for (int i = 0; i < n; i++) tr[i] = i == 0 ? (b[i].h - b[i].l) : Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - b[i - 1].c), Math.Abs(b[i].l - b[i - 1].c))); return CRma(tr, len); }
    static double[] CAdx(CBar[] b, int len) { int n = b.Length; var tr = new double[n]; var dmP = new double[n]; var dmM = new double[n]; for (int i = 0; i < n; i++) { if (i == 0) { tr[i] = b[i].h - b[i].l; continue; } double pc = b[i - 1].c; tr[i] = Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - pc), Math.Abs(b[i].l - pc))); double up = b[i].h - b[i - 1].h, dn = b[i - 1].l - b[i].l; dmP[i] = (up > dn && up > 0) ? up : 0; dmM[i] = (dn > up && dn > 0) ? dn : 0; } var atr = CRma(tr, len); var smP = CRma(dmP, len); var smM = CRma(dmM, len); var dx = new double[n]; for (int i = 0; i < n; i++) { dx[i] = double.NaN; if (!double.IsNaN(atr[i]) && atr[i] > 0 && !double.IsNaN(smP[i]) && !double.IsNaN(smM[i])) { double pdi = 100.0 * smP[i] / atr[i], mdi = 100.0 * smM[i] / atr[i], s = pdi + mdi; dx[i] = s > 0 ? 100.0 * Math.Abs(pdi - mdi) / s : 0; } } return CRma(dx, len); }
    static double[] CRsi(double[] c, int len) { int n = c.Length; var g = new double[n]; var l = new double[n]; for (int i = 1; i < n; i++) { double d = c[i] - c[i - 1]; g[i] = d > 0 ? d : 0; l[i] = d < 0 ? -d : 0; } var ag = CRma(g, len); var al = CRma(l, len); var o = new double[n]; for (int i = 0; i < n; i++) { o[i] = double.NaN; if (!double.IsNaN(ag[i]) && !double.IsNaN(al[i])) o[i] = (al[i] == 0) ? (ag[i] == 0 ? 50.0 : 100.0) : (100.0 - 100.0 / (1.0 + ag[i] / al[i])); } return o; }
    static double[] CHhPrev(double[] a, int len) { int n = a.Length; var o = new double[n]; for (int i = 0; i < n; i++) { if (i < len) { o[i] = double.NaN; continue; } double mx = double.MinValue; for (int j = i - len; j < i; j++) if (a[j] > mx) mx = a[j]; o[i] = mx; } return o; }
    static double[] CLlPrev(double[] a, int len) { int n = a.Length; var o = new double[n]; for (int i = 0; i < n; i++) { if (i < len) { o[i] = double.NaN; continue; } double mn = double.MaxValue; for (int j = i - len; j < i; j++) if (a[j] < mn) mn = a[j]; o[i] = mn; } return o; }

    static CBar[] LoadCryptoCsv(string path)
    {
        var lines = File.ReadAllLines(path); var list = new List<CBar>(lines.Length); var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++)
        {
            var ln = lines[i].Trim(); if (ln.Length == 0) continue; var p = ln.Split(','); if (p.Length < 7) continue;
            long om = long.Parse(p[0], CultureInfo.InvariantCulture), cm = long.Parse(p[1], CultureInfo.InvariantCulture); DateTime dt = epoch.AddMilliseconds(om);
            list.Add(new CBar { openMs = om, closeMs = cm, o = double.Parse(p[2], CultureInfo.InvariantCulture), h = double.Parse(p[3], CultureInfo.InvariantCulture), l = double.Parse(p[4], CultureInfo.InvariantCulture), c = double.Parse(p[5], CultureInfo.InvariantCulture), v = double.Parse(p[6], CultureInfo.InvariantCulture), utcKey = dt.Year * 10000 + dt.Month * 100 + dt.Day, year = dt.Year, dateStr = dt.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture), isWeekendUtc = (dt.DayOfWeek == DayOfWeek.Saturday || dt.DayOfWeek == DayOfWeek.Sunday) });
        }
        return list.ToArray();
    }

    static FundingSeries LoadFunding(string path) { if (!File.Exists(path)) return null; var lines = File.ReadAllLines(path); var ts = new List<long>(lines.Length); var rs = new List<double>(lines.Length); for (int i = 1; i < lines.Length; i++) { var ln = lines[i].Trim(); if (ln.Length == 0) continue; var p = ln.Split(','); if (p.Length < 2) continue; ts.Add(long.Parse(p[0], CultureInfo.InvariantCulture)); rs.Add(double.Parse(p[1], CultureInfo.InvariantCulture)); } return new FundingSeries { times = ts.ToArray(), rates = rs.ToArray() }; }
    static double SumRealFunding(FundingSeries fs, long eMs, long xMs, int dir, double not) { if (fs == null || fs.times.Length == 0) return 0.0; int idx = Array.BinarySearch(fs.times, eMs); if (idx < 0) idx = ~idx; else idx++; double sr = 0; while (idx < fs.times.Length && fs.times[idx] <= xMs) { sr += fs.rates[idx]; idx++; } return dir == 1 ? (not * sr) : (-not * sr); }
    static CBar[] AggregateDaily(CBar[] b4h) { var list = new List<CBar>(); int curD = -1; CBar acc = new CBar(); bool has = false; for (int i = 0; i < b4h.Length; i++) { int dk = b4h[i].utcKey; if (curD != -1 && dk != curD && has) list.Add(acc); if (dk != curD || !has) { acc = b4h[i]; acc.utcKey = dk; curD = dk; has = true; } else { if (b4h[i].h > acc.h) acc.h = b4h[i].h; if (b4h[i].l < acc.l) acc.l = b4h[i].l; acc.c = b4h[i].c; acc.closeMs = b4h[i].closeMs; acc.v += b4h[i].v; } } if (has) list.Add(acc); return list.ToArray(); }

    static CoinData BuildCoin(string sym, string csvPath, string fundingPath, CBar[] btc1d)
    {
        var cd = new CoinData { sym = sym, b4h = LoadCryptoCsv(csvPath) }; cd.b1d = AggregateDaily(cd.b4h); cd.funding = string.IsNullOrEmpty(fundingPath) ? null : LoadFunding(fundingPath);
        int m = cd.b1d.Length; var dc = new double[m]; for (int i = 0; i < m; i++) dc[i] = cd.b1d[i].c;
        var dE10 = CEma(dc, 10); var dE34 = CEma(dc, 34); var dAdx = CAdx(cd.b1d, 14); var dRs63 = new double[m];
        var btcByKey = new Dictionary<int, int>(); for (int i = 0; i < btc1d.Length; i++) btcByKey[btc1d[i].utcKey] = i;
        for (int i = 63; i < m; i++) { double myR = (dc[i] - dc[i - 63]) / dc[i - 63]; int bi; dRs63[i] = (btcByKey.TryGetValue(cd.b1d[i].utcKey, out bi) && bi >= 63) ? (myR - (btc1d[bi].c - btc1d[bi - 63].c) / btc1d[bi - 63].c) : myR; }
        int n = cd.b4h.Length; var hc = new double[n]; var hh = new double[n]; var hl = new double[n]; var hv = new double[n];
        for (int i = 0; i < n; i++) { hc[i] = cd.b4h[i].c; hh[i] = cd.b4h[i].h; hl[i] = cd.b4h[i].l; hv[i] = cd.b4h[i].v; cd.idx4h[cd.b4h[i].openMs] = i; }
        cd.hE200 = CEma(hc, 200); cd.hAtr14 = CAtr(cd.b4h, 14); cd.hBbM = CSma(hc, 20); cd.hBbS = CStdev(hc, 20); cd.hRsi7 = CRsi(hc, 7); cd.hVolSma20 = CSma(hv, 20); cd.hh40 = CHhPrev(hh, 40); cd.ll40 = CLlPrev(hl, 40);
        cd.hDayReady = new bool[n]; cd.hDayBull = new bool[n]; cd.hDayBear = new bool[n]; cd.hDayAdx14 = new double[n]; cd.hRs63 = new double[n];
        int ptr = -1;
        for (int i = 0; i < n; i++)
        {
            int key = cd.b4h[i].utcKey; while (ptr + 1 < m && cd.b1d[ptr + 1].utcKey < key) ptr++;
            if (ptr >= 0) { if (cd.b1d[ptr].utcKey >= key) LookaheadViolations++; cd.hDayAdx14[i] = dAdx[ptr]; cd.hRs63[i] = dRs63[ptr]; if (!double.IsNaN(dE10[ptr]) && !double.IsNaN(dE34[ptr])) { cd.hDayReady[i] = true; cd.hDayBull[i] = dc[ptr] > dE34[ptr] && dE10[ptr] > dE34[ptr]; cd.hDayBear[i] = dc[ptr] < dE34[ptr] && dE10[ptr] < dE34[ptr]; } }
            else cd.hDayAdx14[i] = double.NaN;
        }
        return cd;
    }

    static CryptoRunResult RunCryptoV7(List<CoinData> coins, CoinData btcCoin, long startMs, long endMs, double initEq, double subRiskPct, double idleApr, double maxSubSinglePct, double maxSubTotalLev, bool useRealFunding)
    {
        var allTs = new SortedSet<long>(); foreach (var c in coins) for (int i = 0; i < c.b4h.Length; i++) if (c.b4h[i].openMs >= startMs && c.b4h[i].openMs < endMs) allTs.Add(c.b4h[i].openMs);
        double eq = initEq, peakEq = initEq, maxDd = 0.0, peakEffLev = 0.0; int trades = 0, barsGt3 = 0, lastIdleDay = -1; bool liquidated = false;
        var openMap = new Dictionary<string, CryptoOpenPos>(); var pending = new List<CryptoCand>(); var lastSig = new Dictionary<string, int>();
        var res = new CryptoRunResult { InitEq = initEq };

        foreach (long ts in allTs)
        {
            if (liquidated) continue;
            int btcIdx = -1, curDayKey = -1; string curDateStr = "";
            if (btcCoin.idx4h.TryGetValue(ts, out btcIdx)) { curDayKey = btcCoin.b4h[btcIdx].utcKey; curDateStr = btcCoin.b4h[btcIdx].dateStr; }
            if (idleApr > 0.0 && curDayKey > 0 && curDayKey != lastIdleDay) { lastIdleDay = curDayKey; eq += Math.Max(0.0, eq - openMap.Values.Sum(p => p.notional)) * (idleApr / 365.0); }
            if (pending.Count > 0)
            {
                var due = pending.Where(p => p.entryOpenMs == ts).OrderByDescending(p => p.score).ToList();
                pending.RemoveAll(p => p.entryOpenMs <= ts);
                foreach (var cnd in due)
                {
                    if (openMap.ContainsKey(cnd.sym) || openMap.Count >= 3) continue;
                    double dist = cnd.dir == 1 ? (cnd.entryOpen - cnd.sl) : (cnd.sl - cnd.entryOpen);
                    if (dist <= 0.0 || dist < 0.5 * cnd.atr || dist > 5.0 * cnd.atr) continue;
                    double availNot = eq * maxSubTotalLev - openMap.Values.Sum(p => p.notional); if (availNot <= 50.0) continue;
                    double qty = (eq * subRiskPct) / dist, not = qty * cnd.entryOpen, cap = Math.Min(eq * maxSubSinglePct, availNot);
                    if (not > cap) { not = cap; qty = not / cnd.entryOpen; } if (qty <= 0.0 || not < 20.0) continue;
                    double tpPx = cnd.tpMult > 0 ? (cnd.dir == 1 ? cnd.entryOpen + cnd.tpMult * dist : cnd.entryOpen - cnd.tpMult * dist) : 0.0;
                    openMap[cnd.sym] = new CryptoOpenPos { sym = cnd.sym, eng = cnd.eng, dir = cnd.dir, entryMs = ts, entry = cnd.entryOpen, curSl = cnd.sl, qty = qty, notional = not, rDol = qty * dist, tpPrice = tpPx, trailAtr = cnd.trailAtr, peakFav = cnd.entryOpen };
                }
            }
            var toClose = new List<string>();
            foreach (var kv in openMap)
            {
                var pos = kv.Value; var cd = coins.First(x => x.sym == pos.sym); int bi; if (!cd.idx4h.TryGetValue(ts, out bi)) continue; var bar = cd.b4h[bi];
                bool closed = false, isSl = false; double exPx = 0.0;
                if (pos.dir == 1)
                {
                    if (bar.o <= pos.curSl) { exPx = bar.o; closed = true; isSl = true; }
                    else if (bar.l <= pos.curSl) { exPx = pos.curSl; closed = true; isSl = true; }
                    else if (pos.tpPrice > 0 && bar.h >= pos.tpPrice) { exPx = bar.o >= pos.tpPrice ? bar.o : pos.tpPrice; closed = true; }
                    else if (pos.trailAtr > 0 && !double.IsNaN(cd.hAtr14[bi])) { if (bar.h > pos.peakFav) pos.peakFav = bar.h; double tr = pos.peakFav - pos.trailAtr * cd.hAtr14[bi]; if (tr > pos.curSl) pos.curSl = tr; }
                }
                else
                {
                    if (bar.o >= pos.curSl) { exPx = bar.o; closed = true; isSl = true; }
                    else if (bar.h >= pos.curSl) { exPx = pos.curSl; closed = true; isSl = true; }
                    else if (pos.tpPrice > 0 && bar.l <= pos.tpPrice) { exPx = bar.o <= pos.tpPrice ? bar.o : pos.tpPrice; closed = true; }
                    else if (pos.trailAtr > 0 && !double.IsNaN(cd.hAtr14[bi])) { if (bar.l < pos.peakFav) pos.peakFav = bar.l; double tr = pos.peakFav + pos.trailAtr * cd.hAtr14[bi]; if (tr < pos.curSl) pos.curSl = tr; }
                }
                if (closed)
                {
                    if (isSl) exPx = pos.dir == 1 ? exPx * 0.998 : exPx * 1.002;
                    double hd = Math.Max(0.1667, (bar.closeMs - pos.entryMs) / 86400000.0);
                    double gross = pos.dir == 1 ? pos.qty * (exPx - pos.entry) : pos.qty * (pos.entry - exPx);
                    double fees = pos.qty * (pos.entry + exPx) * 0.0005;
                    double fund = (useRealFunding && cd.funding != null) ? SumRealFunding(cd.funding, pos.entryMs, bar.closeMs, pos.dir, pos.notional) : (pos.dir == 1 ? (pos.notional * 0.10 * hd / 365.0) : -(pos.notional * 0.05 * hd / 365.0));
                    eq += (gross - fees - fund); trades++; toClose.Add(pos.sym);
                }
            }
            foreach (var s in toClose) openMap.Remove(s);

            double mtm = eq, worstMtm = eq, satNot = 0.0;
            foreach (var cd in coins) { int bi; if (cd.idx4h.TryGetValue(ts, out bi)) { var b = cd.b4h[bi]; if (string.IsNullOrEmpty(curDateStr)) curDateStr = b.dateStr; CryptoOpenPos p; if (openMap.TryGetValue(cd.sym, out p)) { mtm += p.dir == 1 ? p.qty * (b.c - p.entry) : p.qty * (p.entry - b.c); worstMtm += p.dir == 1 ? p.qty * (b.l - p.entry) : p.qty * (p.entry - b.h); satNot += p.qty * b.c; } } }
            if (satNot > 0.0) { if (worstMtm <= 0.10 * satNot) { liquidated = true; eq = Math.Max(0.0, worstMtm); mtm = eq; openMap.Clear(); } else { double el = mtm > 1.0 ? satNot / mtm : 99.0; if (el > peakEffLev) peakEffLev = el; if (el > 3.0) barsGt3++; } }
            if (mtm > peakEq) peakEq = mtm; maxDd = Math.Max(maxDd, peakEq > 0 ? (peakEq - mtm) / peakEq : 0.0);
            if (!string.IsNullOrEmpty(curDateStr)) res.DailyEq[curDateStr] = mtm;

            if (!liquidated)
            {
                foreach (var cd in coins)
                {
                    if (openMap.ContainsKey(cd.sym)) continue; int bi; if (!cd.idx4h.TryGetValue(ts, out bi) || bi < 1 || bi + 1 >= cd.b4h.Length) continue;
                    var x = cd.b4h[bi]; var nxt = cd.b4h[bi + 1]; if (nxt.openMs >= endMs || x.isWeekendUtc || nxt.isWeekendUtc) continue;
                    int ls; if (lastSig.TryGetValue(cd.sym, out ls) && (bi - ls < 4)) continue;
                    if (double.IsNaN(cd.hAtr14[bi]) || cd.hAtr14[bi] <= 0.0 || double.IsNaN(cd.hE200[bi])) continue;
                    double eff = cd.hAtr14[bi]; int dir = 0; double sl = 0, tpM = 0, trA = 0; string eng = "V6";
                    if (!double.IsNaN(cd.hBbM[bi]) && !double.IsNaN(cd.hBbS[bi]) && !double.IsNaN(cd.hRsi7[bi]) && !double.IsNaN(cd.hRsi7[bi - 1]) && Math.Abs(x.c - x.o) <= 2.2 * eff && (1.8 * cd.hBbS[bi] / eff) >= 1.6 && !double.IsNaN(cd.hDayAdx14[bi]) && cd.hDayAdx14[bi] >= 25.0)
                    {
                        bool tL = !cd.hDayReady[bi] || cd.hDayBull[bi], tS = !cd.hDayReady[bi] || cd.hDayBear[bi];
                        double lo = cd.hBbM[bi] - 1.8 * cd.hBbS[bi], hi = cd.hBbM[bi] + 1.8 * cd.hBbS[bi], lo1 = cd.hBbM[bi - 1] - 1.8 * cd.hBbS[bi - 1], hi1 = cd.hBbM[bi - 1] + 1.8 * cd.hBbS[bi - 1];
                        bool eL = (x.l <= lo || cd.b4h[bi - 1].l <= lo1) && Math.Min(cd.hRsi7[bi], cd.hRsi7[bi - 1]) <= 30.0;
                        bool eS = (x.h >= hi || cd.b4h[bi - 1].h >= hi1) && Math.Max(cd.hRsi7[bi], cd.hRsi7[bi - 1]) >= 70.0;
                        if (tL && eL && x.c > lo && x.c > x.o && cd.hRsi7[bi] > cd.hRsi7[bi - 1] && x.c >= cd.hE200[bi]) { dir = 1; sl = x.c - 2.0 * eff; tpM = 1.15; eng = "V6"; }
                        else if (tS && eS && x.c < hi && x.c < x.o && cd.hRsi7[bi] < cd.hRsi7[bi - 1] && x.c <= cd.hE200[bi]) { dir = -1; sl = x.c + 2.0 * eff; tpM = 1.15; eng = "V6"; }
                    }
                    if (dir == 0 && !double.IsNaN(cd.hh40[bi]) && !double.IsNaN(cd.ll40[bi]))
                    {
                        bool volOk = !double.IsNaN(cd.hVolSma20[bi]) && x.v >= 1.2 * cd.hVolSma20[bi];
                        if (volOk && cd.hDayReady[bi] && cd.hDayBull[bi] && x.c > cd.hh40[bi] && x.c > cd.hE200[bi]) { dir = 1; sl = x.c - 2.0 * eff; trA = 3.5; eng = "DC"; }
                        else if (volOk && cd.hDayReady[bi] && cd.hDayBear[bi] && x.c < cd.ll40[bi] && x.c < cd.hE200[bi]) { dir = -1; sl = x.c + 2.0 * eff; trA = 3.5; eng = "DC"; }
                    }
                    if (dir != 0) { lastSig[cd.sym] = bi; pending.Add(new CryptoCand { sym = cd.sym, eng = eng, dir = dir, entryOpenMs = nxt.openMs, entryOpen = nxt.o, sl = sl, atr = eff, score = dir == 1 ? cd.hRs63[bi] : -cd.hRs63[bi], tpMult = tpM, trailAtr = trA }); }
                }
            }
        }
        res.Trades = trades; var ordered = res.DailyEq.OrderBy(k => k.Key).ToList();
        res.FinalEq = ordered.Count > 0 ? ordered.Last().Value : initEq;
        res.RetPct = (res.FinalEq / initEq - 1.0) * 100.0; res.MaxDdPct = maxDd * 100.0; res.PeakEffLev = peakEffLev; res.BarsLevGt3 = barsGt3; res.Liquidated = liquidated;
        for (int i = 1; i < ordered.Count; i++) if (ordered[i - 1].Value > 0) res.DailyRets.Add(ordered[i].Value / ordered[i - 1].Value - 1.0);
        return res;
    }

    public class PortStats
    {
        public string id, name;
        public double retPct, cagrPct, maxDdPct, maxUwMonths, calmar, sharpe, sortino, dd312Pct, dd519Pct;
        public double winMonthPct, worstMonthPct, bestMonthPct, avgMonthPct;
        public int totalMonths, winMonths, posYears, totalYears;
        public double subMaxDdPct, subPeakEffLev;
        public bool subLiquidated;
        public Dictionary<string, double> yearlyRet = new Dictionary<string, double>();
        public List<double> dailyRets = new List<double>();
        public List<Tuple<string, double>> eqCurve = new List<Tuple<string, double>>();
    }

    static List<string> BuildCalDates(string s, string e)
    {
        var l = new List<string>(); var c = DateTime.ParseExact(s, "yyyy-MM-dd", CultureInfo.InvariantCulture); var end = DateTime.ParseExact(e, "yyyy-MM-dd", CultureInfo.InvariantCulture);
        while (c <= end) { l.Add(c.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture)); c = c.AddDays(1); } return l;
    }

    static PortStats EvalPort(string id, string name, List<string> calDates, Dictionary<string, double> usEq, double wU, Dictionary<string, double> crEq, double crInit, int rebalMonths, CryptoRunResult crMeta)
    {
        var ps = new PortStats { id = id, name = name, subMaxDdPct = crMeta != null ? Math.Round(crMeta.MaxDdPct, 2) : 0.0, subPeakEffLev = crMeta != null ? Math.Round(crMeta.PeakEffLev, 2) : 0.0, subLiquidated = crMeta != null && crMeta.Liquidated };
        double wC = 1.0 - wU;
        double lastUs = 10000.0, lastCr = crInit > 0 ? crInit : 0.0;
        double scaleUs = wU, scaleCr = crInit > 0 ? (10000.0 * wC / crInit) : 0.0;
        int lastPeriod = -1;
        double peak = 10000.0, maxDd = 0.0, prev = 10000.0; int curUw = 0, maxUw = 0;
        double pk312 = 0.0, dd312 = 0.0, pk519 = 0.0, dd519 = 0.0;
        var yStart = new Dictionary<int, double>(); var yEnd = new Dictionary<int, double>();
        var mStart = new Dictionary<string, double>(); var mEnd = new Dictionary<string, double>();
        double prevYEnd = 10000.0, prevMEnd = 10000.0; int prevY = -1; string prevM = "";

        foreach (var d in calDates)
        {
            if (usEq != null && usEq.ContainsKey(d)) lastUs = usEq[d];
            if (crEq != null && crEq.ContainsKey(d)) lastCr = crEq[d];
            double uVal = wU > 0 ? lastUs * scaleUs : 0.0;
            double cVal = wC > 0 ? lastCr * scaleCr : 0.0;
            double tot = uVal + cVal;

            int yr = int.Parse(d.Substring(0, 4), CultureInfo.InvariantCulture), mo = int.Parse(d.Substring(5, 2), CultureInfo.InvariantCulture);
            if (rebalMonths > 0 && wU > 0 && wC > 0)
            {
                int per = yr * 12 + ((mo - 1) / rebalMonths);
                if (lastPeriod != -1 && per != lastPeriod && tot > 0)
                {
                    double moved = Math.Abs(tot * wC - cVal);
                    tot -= moved * 0.0010;
                    scaleUs = (tot * wU) / Math.Max(1e-9, lastUs);
                    scaleCr = (tot * wC) / Math.Max(1e-9, lastCr);
                }
                lastPeriod = per;
            }

            if (ps.eqCurve.Count > 0 && prev > 0) ps.dailyRets.Add(tot / prev - 1.0);
            ps.eqCurve.Add(Tuple.Create(d, tot)); prev = tot;

            if (tot > peak) { peak = tot; curUw = 0; } else { curUw++; if (curUw > maxUw) maxUw = curUw; }
            maxDd = Math.Max(maxDd, peak > 0 ? (peak - tot) / peak : 0.0);

            if (string.CompareOrdinal(d, "2020-02-15") >= 0 && string.CompareOrdinal(d, "2020-04-15") <= 0) { if (tot > pk312) pk312 = tot; dd312 = Math.Max(dd312, pk312 > 0 ? (pk312 - tot) / pk312 : 0.0); }
            if (string.CompareOrdinal(d, "2021-05-01") >= 0 && string.CompareOrdinal(d, "2021-06-30") <= 0) { if (tot > pk519) pk519 = tot; dd519 = Math.Max(dd519, pk519 > 0 ? (pk519 - tot) / pk519 : 0.0); }

            if (yr != prevY) { yStart[yr] = prevY == -1 ? 10000.0 : prevYEnd; prevY = yr; } yEnd[yr] = tot; prevYEnd = tot;
            string ym = d.Substring(0, 7);
            if (ym != prevM) { mStart[ym] = string.IsNullOrEmpty(prevM) ? 10000.0 : prevMEnd; prevM = ym; } mEnd[ym] = tot; prevMEnd = tot;
        }

        double finalEq = prev;
        DateTime d0 = DateTime.ParseExact(calDates[0], "yyyy-MM-dd", CultureInfo.InvariantCulture), d1 = DateTime.ParseExact(calDates[calDates.Count - 1], "yyyy-MM-dd", CultureInfo.InvariantCulture);
        double yrs = Math.Max(0.5, (d1 - d0).TotalDays / 365.25);
        ps.retPct = Math.Round((finalEq / 10000.0 - 1.0) * 100.0, 2);
        ps.cagrPct = Math.Round((Math.Pow(Math.Max(1e-6, finalEq / 10000.0), 1.0 / yrs) - 1.0) * 100.0, 2);
        ps.maxDdPct = Math.Round(maxDd * 100.0, 2);
        ps.maxUwMonths = Math.Round(maxUw / 30.4375, 1);
        ps.calmar = maxDd > 1e-6 ? Math.Round((ps.cagrPct / 100.0) / maxDd, 2) : 0.0;
        if (ps.dailyRets.Count > 10)
        {
            double mean = ps.dailyRets.Average();
            double sd = Math.Sqrt(ps.dailyRets.Sum(r => (r - mean) * (r - mean)) / (ps.dailyRets.Count - 1));
            double downSq = ps.dailyRets.Where(r => r < 0).Sum(r => r * r);
            double dsd = Math.Sqrt(downSq / ps.dailyRets.Count);
            ps.sharpe = sd > 1e-9 ? Math.Round((mean / sd) * Math.Sqrt(365.0), 2) : 0.0;
            ps.sortino = dsd > 1e-9 ? Math.Round((mean / dsd) * Math.Sqrt(365.0), 2) : 0.0;
        }
        ps.dd312Pct = Math.Round(dd312 * 100.0, 2); ps.dd519Pct = Math.Round(dd519 * 100.0, 2);
        foreach (var yr in yStart.Keys.OrderBy(k => k))
        {
            double r = Math.Round((yEnd[yr] / yStart[yr] - 1.0) * 100.0, 2);
            ps.yearlyRet[yr.ToString()] = r; ps.totalYears++; if (r > 0) ps.posYears++;
        }
        var mRets = mStart.Keys.OrderBy(k => k).Select(ym => (mEnd[ym] / mStart[ym] - 1.0) * 100.0).ToList();
        ps.totalMonths = mRets.Count; ps.winMonths = mRets.Count(r => r > 0);
        ps.winMonthPct = mRets.Count > 0 ? Math.Round(100.0 * ps.winMonths / mRets.Count, 1) : 0.0;
        ps.worstMonthPct = mRets.Count > 0 ? Math.Round(mRets.Min(), 2) : 0.0;
        ps.bestMonthPct = mRets.Count > 0 ? Math.Round(mRets.Max(), 2) : 0.0;
        ps.avgMonthPct = mRets.Count > 0 ? Math.Round(mRets.Average(), 2) : 0.0;
        return ps;
    }

    static Dictionary<string, object> StitchTwoPeriods(PortStats oos, PortStats main)
    {
        double mult = (1.0 + oos.retPct / 100.0) * (1.0 + main.retPct / 100.0);
        double yrs = 8.916;
        double cagr = (Math.Pow(mult, 1.0 / yrs) - 1.0) * 100.0;
        double maxDd = Math.Max(oos.maxDdPct, main.maxDdPct);
        var allRets = new List<double>(); allRets.AddRange(oos.dailyRets); allRets.AddRange(main.dailyRets);
        double mean = allRets.Average(), sd = Math.Sqrt(allRets.Sum(r => (r - mean) * (r - mean)) / (allRets.Count - 1));
        double sharpe = sd > 1e-9 ? (mean / sd) * Math.Sqrt(365.0) : 0.0;
        int totM = oos.totalMonths + main.totalMonths, winM = oos.winMonths + main.winMonths;
        return new Dictionary<string, object>
        {
            { "id", main.id }, { "name", main.name },
            { "stitchedRetPct", Math.Round((mult - 1.0) * 100.0, 1) },
            { "stitchedMultiple", Math.Round(mult, 2) },
            { "stitchedCagrPct", Math.Round(cagr, 2) },
            { "maxDdPct", Math.Round(maxDd, 2) },
            { "sharpe89y", Math.Round(sharpe, 2) },
            { "calmar89y", Math.Round(cagr / Math.Max(0.01, maxDd), 2) },
            { "winMonths", winM }, { "totalMonths", totM }, { "winMonthPct", Math.Round(100.0 * winM / Math.Max(1, totM), 1) },
            { "worstMonthPct", Math.Min(oos.worstMonthPct, main.worstMonthPct) },
            { "bestMonthPct", Math.Max(oos.bestMonthPct, main.bestMonthPct) }
        };
    }

    static Dictionary<string, object> RunBootstrap(string id, string name, List<double> dailyRets)
    {
        int n = dailyRets.Count, nSim = 10000, simDays = 1825, blockLen = 30;
        var rng = new Random(20261208); var cagrs = new double[nSim]; var dds = new double[nSim];
        int c20 = 0, c25 = 0, c30 = 0, c35 = 0, c40 = 0; double yrs = simDays / 365.0;
        for (int s = 0; s < nSim; s++)
        {
            double eq = 1.0, pk = 1.0, mdd = 0.0; int d = 0;
            while (d < simDays)
            {
                int start = rng.Next(0, Math.Max(1, n - blockLen)), take = Math.Min(blockLen, simDays - d);
                for (int k = 0; k < take; k++) { eq *= (1.0 + dailyRets[start + k]); if (eq > pk) pk = eq; mdd = Math.Max(mdd, (pk - eq) / pk); }
                d += take;
            }
            cagrs[s] = (Math.Pow(Math.Max(1e-6, eq), 1.0 / yrs) - 1.0) * 100.0; dds[s] = mdd * 100.0;
            if (dds[s] >= 20) c20++; if (dds[s] >= 25) c25++; if (dds[s] >= 30) c30++; if (dds[s] >= 35) c35++; if (dds[s] >= 40) c40++;
        }
        Array.Sort(cagrs); Array.Sort(dds);
        return new Dictionary<string, object>
        {
            { "id", id }, { "name", name },
            { "cagrP5", Math.Round(cagrs[(int)(0.05 * nSim)], 2) }, { "cagrP25", Math.Round(cagrs[(int)(0.25 * nSim)], 2) },
            { "cagrP50", Math.Round(cagrs[nSim / 2], 2) }, { "cagrP75", Math.Round(cagrs[(int)(0.75 * nSim)], 2) },
            { "ddP50", Math.Round(dds[nSim / 2], 2) }, { "ddP90", Math.Round(dds[(int)(0.90 * nSim)], 2) },
            { "ddP95", Math.Round(dds[(int)(0.95 * nSim)], 2) }, { "ddP99", Math.Round(dds[(int)(0.99 * nSim)], 2) },
            { "pDd20", Math.Round(100.0 * c20 / nSim, 1) }, { "pDd25", Math.Round(100.0 * c25 / nSim, 1) },
            { "pDd30", Math.Round(100.0 * c30 / nSim, 1) }, { "pDd35", Math.Round(100.0 * c35 / nSim, 1) },
            { "pDd40", Math.Round(100.0 * c40 / nSim, 1) }
        };
    }

    static long UtcMs(int y, int m, int d) { return (long)(new DateTime(y, m, d, 0, 0, 0, DateTimeKind.Utc) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds; }

    public static void MainRun(string dataRoot, string metaPath, string longDir, string auditDir, string outJson)
    {
        string[] core6 = new[] { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "LINKUSDT", "SUIUSDT" };
        string[] oos10 = new[] { "BTCUSDT", "ETHUSDT", "BNBUSDT", "XRPUSDT", "ADAUSDT", "LINKUSDT", "LTCUSDT", "TRXUSDT", "ETCUSDT", "XLMUSDT" };

        var usFull = BuildUsUniverse(dataRoot, metaPath);
        var usMain = RunUsB15(usFull.Item1, usFull.Item2, "2021-08-01", "2026-12-02");
        var usOos  = RunUsB15(usFull.Item1, usFull.Item2, "2018-01-01", "2021-07-31");

        var btcM = AggregateDaily(LoadCryptoCsv(Path.Combine(longDir, "crypto_BTCUSDT_4h.csv")));
        var coinsM = core6.Select(s => BuildCoin(s, Path.Combine(longDir, "crypto_" + s + "_4h.csv"), Path.Combine(auditDir, "funding_" + s + ".csv"), btcM)).ToList();
        var btcO = AggregateDaily(LoadCryptoCsv(Path.Combine(auditDir, "oos18_BTCUSDT_4h.csv")));
        var coinsO = oos10.Select(s => BuildCoin(s, Path.Combine(auditDir, "oos18_" + s + "_4h.csv"), "", btcO)).ToList();

        long mS = UtcMs(2021, 8, 1), mE = UtcMs(2026, 12, 4), oS = UtcMs(2018, 1, 1), oE = UtcMs(2021, 8, 1);
        var mCal = BuildCalDates("2021-08-01", "2026-12-02");
        var oCal = BuildCalDates("2018-01-01", "2021-07-31");

        Func<bool, Tuple<List<PortStats>, CryptoRunResult>> runWin = (isM) =>
        {
            var c = isM ? coinsM : coinsO; var b = c[0]; long s = isM ? mS : oS, e = isM ? mE : oE;
            var u = isM ? usMain.DailyEq : usOos.DailyEq; var cal = isM ? mCal : oCal;
            var cr100A2 = RunCryptoV7(c, b, s, e, 10000.0, 0.0100, 0.02, 0.50, 2.0, isM);
            var cr107A2 = RunCryptoV7(c, b, s, e, 7000.0, 0.0075 / 0.70, 0.02, 0.50 / 0.70, 3.0, isM);
            var cr143A0 = RunCryptoV7(c, b, s, e, 7000.0, 0.0100 / 0.70, 0.00, 0.50 / 0.70, 3.0, isM);
            var cr143A2 = RunCryptoV7(c, b, s, e, 7000.0, 0.0100 / 0.70, 0.02, 0.50 / 0.70, 3.0, isM);
            var cr143A4 = RunCryptoV7(c, b, s, e, 7000.0, 0.0100 / 0.70, 0.04, 0.50 / 0.70, 3.0, isM);

            var list = new List<PortStats>
            {
                EvalPort("US_B15_100", "纯美股 SOP_US_v4 B 1.5%", cal, u, 1.00, null, 0.0, 0, null),
                EvalPort("CR_A2_R100", "纯加密 SOP_Crypto_v7 (1.00%·2%息)", cal, null, 0.00, cr100A2.DailyEq, 10000.0, 0, cr100A2),
                EvalPort("SA_50_50_A2", "方案A：50%美股 + 50%加密(1.00%·2%息)", cal, u, 0.50, cr100A2.DailyEq, 10000.0, 0, cr100A2),
                EvalPort("SB_STEADY_A2", "方案B稳健：65%美股 + 35%加密(子1.07%·2%息)", cal, u, 0.65, cr107A2.DailyEq, 7000.0, 0, cr107A2),
                EvalPort("SB_AGG_A0", "方案B进取：65%美股 + 35%加密(子1.43%·0%息)", cal, u, 0.65, cr143A0.DailyEq, 7000.0, 0, cr143A0),
                EvalPort("SB_AGG_A2", "方案B进取：65%美股 + 35%加密(子1.43%·2%息·无再平衡)", cal, u, 0.65, cr143A2.DailyEq, 7000.0, 0, cr143A2),
                EvalPort("SB_AGG_A2_SEMI", "方案B进取：65%美股 + 35%加密(子1.43%·2%息·半年再平衡)", cal, u, 0.65, cr143A2.DailyEq, 7000.0, 6, cr143A2),
                EvalPort("SB_AGG_A2_QTR", "方案B进取：65%美股 + 35%加密(子1.43%·2%息·季度再平衡)", cal, u, 0.65, cr143A2.DailyEq, 7000.0, 3, cr143A2),
                EvalPort("SB_AGG_A4", "方案B进取：65%美股 + 35%加密(子1.43%·4%息·无再平衡)", cal, u, 0.65, cr143A4.DailyEq, 7000.0, 0, cr143A4)
            };
            return Tuple.Create(list, cr143A2);
        };

        var mainPair = runWin(true); var oosPair = runWin(false);
        var mainList = mainPair.Item1; var oosList = oosPair.Item1; var cr143MainSub = mainPair.Item2;

        var stitched = new List<Dictionary<string, object>>();
        for (int i = 0; i < mainList.Count; i++) stitched.Add(StitchTwoPeriods(oosList[i], mainList[i]));

        var boots = new List<Dictionary<string, object>>
        {
            RunBootstrap("SA_50_50_A2", "方案A (50/50 零杠杆)", mainList.First(x => x.id == "SA_50_50_A2").dailyRets),
            RunBootstrap("SB_STEADY_A2", "方案B稳健 (65/35 子1.07%)", mainList.First(x => x.id == "SB_STEADY_A2").dailyRets),
            RunBootstrap("SB_AGG_A2", "方案B进取 总组合 (65/35 子1.43%·2%息)", mainList.First(x => x.id == "SB_AGG_A2").dailyRets),
            RunBootstrap("SB_AGG_A2_SEMI", "方案B进取 总组合 (半年再平衡)", mainList.First(x => x.id == "SB_AGG_A2_SEMI").dailyRets),
            RunBootstrap("SB_AGG_CRYPTO_SUB", "方案B进取 加密子账号独立 (1.43%·2%息)", cr143MainSub.DailyRets)
        };

        // Multi-capital scaling table (20k / 50k / 100k / 200k / 500k USDT)
        var sbMain = mainList.First(x => x.id == "SB_AGG_A2");
        var sbBoot = boots.First(x => (string)x["id"] == "SB_AGG_A2");
        double p5Cagr = Convert.ToDouble(sbBoot["cagrP5"]) / 100.0;
        double p50Cagr = Convert.ToDouble(sbBoot["cagrP50"]) / 100.0;
        double histCagr = sbMain.cagrPct / 100.0;
        double[] caps = new[] { 20000.0, 50000.0, 100000.0, 200000.0, 500000.0 };
        var scales = new List<Dictionary<string, object>>();
        foreach (var cap in caps)
        {
            double usCap = cap * 0.65, crCap = cap * 0.35;
            double us1R = usCap * 0.015, cr1R = crCap * (0.01 / 0.70);
            double usQqqRebalMin = usCap * 0.05;
            double crTypNot = cr1R / 0.05; // typical 5% SL distance
            scales.Add(new Dictionary<string, object>
            {
                { "totalUsdt", cap }, { "usUsdt", usCap }, { "cryptoUsdt", crCap },
                { "us1RUsd", Math.Round(us1R, 1) }, { "crypto1RUsd", Math.Round(cr1R, 1) },
                { "usQqqMinRebalUsd", Math.Round(usQqqRebalMin, 0) },
                { "usPassMinFee340", usQqqRebalMin >= 340.0 },
                { "cryptoTypOrderUsd", Math.Round(crTypNot, 0) },
                { "end5yP5Usd", Math.Round(cap * Math.Pow(1.0 + p5Cagr, 5.0), 0) },
                { "end5yP50Usd", Math.Round(cap * Math.Pow(1.0 + p50Cagr, 5.0), 0) },
                { "end5yHistUsd", Math.Round(cap * Math.Pow(1.0 + histCagr, 5.0), 0) }
            });
        }

        // Dual crash shock for 65% US + 35% Crypto(1.43%)
        // 3 crypto slots at 5% SL => subLev = 3 * 0.014286 / 0.05 = 0.857x
        double subR = 0.01 / 0.70, crLev3 = 3.0 * subR / 0.05;
        var shock = new Dictionary<string, object>
        {
            { "crSubLev3Slots", Math.Round(crLev3, 2) },
            { "shock1_US10_CR35_SL14R_totPct", Math.Round(-(0.65 * 0.10 + 0.35 * (3.0 * subR * 1.4)) * 100.0, 2) },
            { "shock2_US20_CR50_SL20R_totPct", Math.Round(-(0.65 * 0.20 + 0.35 * (3.0 * subR * 2.0)) * 100.0, 2) },
            { "shock3_US20_CR50_VAC_totPct", Math.Round(-(0.65 * 0.20 + 0.35 * (crLev3 * 0.50)) * 100.0, 2) },
            { "shock3_crSubRemPct", Math.Round((1.0 - crLev3 * 0.50) * 100.0, 1) }
        };

        Func<PortStats, Dictionary<string, object>> toD = (p) => new Dictionary<string, object>
        {
            { "id", p.id }, { "name", p.name }, { "retPct", p.retPct }, { "cagrPct", p.cagrPct }, { "maxDdPct", p.maxDdPct },
            { "maxUwMonths", p.maxUwMonths }, { "calmar", p.calmar }, { "sharpe", p.sharpe }, { "sortino", p.sortino },
            { "dd312Pct", p.dd312Pct }, { "dd519Pct", p.dd519Pct },
            { "winMonths", p.winMonths }, { "totalMonths", p.totalMonths }, { "winMonthPct", p.winMonthPct },
            { "worstMonthPct", p.worstMonthPct }, { "bestMonthPct", p.bestMonthPct }, { "avgMonthPct", p.avgMonthPct },
            { "subMaxDdPct", p.subMaxDdPct }, { "subPeakEffLev", p.subPeakEffLev }, { "subLiquidated", p.subLiquidated },
            { "yearlyRet", p.yearlyRet }
        };

        var root = new Dictionary<string, object>
        {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss") },
            { "lookaheadViolations", LookaheadViolations },
            { "main_2021_2026", mainList.Select(toD).ToList() },
            { "oos_2018_2021", oosList.Select(toD).ToList() },
            { "stitched_8_9y_2018_2026", stitched },
            { "bootstrap_10k_daily30", boots },
            { "multi_capital_scaling", scales },
            { "dual_crash_shock_65_35", shock }
        };
        File.WriteAllText(outJson, new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Serialize(root), new System.Text.UTF8Encoding(false));
        Console.WriteLine("LookaheadViolations: " + LookaheadViolations);
        Console.WriteLine("Saved => " + outJson);
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies "System.Web.Extensions"
[SchemeBMasterEngine]::MainRun($DataRoot, $MetaPath, $LongDir, $AuditDir, $OutJson)
