# 美股 10 年高胜率引擎 C（55%~75% 短持仓专项）零未来函数研究引擎
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_us_highwr.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$TenDir      = Join-Path $BacktestDir "data\us_core_10y"
$MetaPath    = Join-Path $TenDir "meta.json"
$OutJson     = Join-Path $BacktestDir "results_us_highwr.json"

if (-not (Test-Path $MetaPath)) { throw "未找到元数据: $MetaPath" }
$metaRaw = Get-Content $MetaPath -Raw -Encoding UTF8

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Web.Script.Serialization;

public class UsHighWrEngine
{
    public const double FEE = 0.0005;
    public static int LookaheadViolations = 0;

    public struct Bar
    {
        public long openMs, closeMs;
        public double o, h, l, c, v;
        public int utcKey, bjtYear;
    }

    public class Tr
    {
        public string sym, grp, cn, engine, reason;
        public int year, sigBar, entryBar, exitBar;
        public long sigMs;
        public double entry, sl, exit, pnl, rMult, holdDays;
        public bool win;
    }

    public class Pre
    {
        public int n;
        public Bar[] bars;
        public double[] c, h, l, sma5, ema8, ema20, ema50, ema100, ema200, atr14, rsi2, rsi7, ibs, ll5, hh40, ret63;
        public bool[] rsBeatSpy;
        public int[] qqqRegime, macroRefKey;
    }

    public class Cfg
    {
        public string id, label, kind; // "B_FAST", "C1_RSI2", "C2_CONF", "C3_IBS", "C4_COMBO", "C5_FIXED", "A_DC40"
        public double slAtr, tpR, rsiThr, ibsThr, annualFunding;
        public int maxHoldBars; // 0 = no time stop
        public bool exitEma8;
    }

    static double[] Sma(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double s = 0; int vc = 0;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (!double.IsNaN(x)) { s += x; vc++; } else { s = 0; vc = 0; continue; }
            if (i >= len && !double.IsNaN(arr[i - len])) s -= arr[i - len];
            if (vc >= len) o[i] = s / len;
        }
        return o;
    }

    static double[] Ema(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double k = 2.0 / (len + 1.0), s = 0; int c = 0; bool sd = false;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (double.IsNaN(x)) { s = 0; c = 0; sd = false; continue; }
            if (!sd) { s += x; c++; if (c == len) { o[i] = s / len; sd = true; } }
            else o[i] = k * x + (1.0 - k) * o[i - 1];
        }
        return o;
    }

    static double[] Rma(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        double s = 0; int c = 0; bool sd = false;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i];
            if (double.IsNaN(x)) { s = 0; c = 0; sd = false; continue; }
            if (!sd) { s += x; c++; if (c == len) { o[i] = s / len; sd = true; } }
            else o[i] = (o[i - 1] * (len - 1) + x) / len;
        }
        return o;
    }

    static double[] Atr(Bar[] b, int len)
    {
        int n = b.Length; var tr = new double[n];
        for (int i = 0; i < n; i++)
            tr[i] = i == 0 ? (b[i].h - b[i].l) : Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - b[i - 1].c), Math.Abs(b[i].l - b[i - 1].c)));
        return Rma(tr, len);
    }

    static double[] Rsi(double[] c, int len)
    {
        int n = c.Length; var u = new double[n]; var d = new double[n]; var o = new double[n];
        for (int i = 0; i < n; i++) { u[i] = double.NaN; d[i] = double.NaN; o[i] = double.NaN; }
        for (int i = 1; i < n; i++) { double x = c[i] - c[i - 1]; u[i] = x > 0 ? x : 0.0; d[i] = x < 0 ? -x : 0.0; }
        var au = Rma(u, len); var ad = Rma(d, len);
        for (int i = 0; i < n; i++) if (!double.IsNaN(au[i]) && !double.IsNaN(ad[i])) o[i] = ad[i] == 0 ? 100.0 : (au[i] == 0 ? 0.0 : (100.0 - 100.0 / (1.0 + au[i] / ad[i])));
        return o;
    }

    static double[] HighestPrev(double[] a, int len)
    {
        int n = a.Length; var o = new double[n];
        for (int i = 0; i < n; i++) { if (i < len) { o[i] = double.NaN; continue; } double m = double.MinValue; for (int j = i - len; j < i; j++) if (a[j] > m) m = a[j]; o[i] = m; }
        return o;
    }

    static double[] LowestPrev(double[] a, int len)
    {
        int n = a.Length; var o = new double[n];
        for (int i = 0; i < n; i++) { if (i < len) { o[i] = double.NaN; continue; } double m = double.MaxValue; for (int j = i - len; j < i; j++) if (a[j] < m) m = a[j]; o[i] = m; }
        return o;
    }

    static double[] RetN(double[] c, int len)
    {
        int n = c.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = (i >= len && c[i - len] > 0) ? (c[i] / c[i - len] - 1.0) : double.NaN;
        return o;
    }

    static double NormSf(double z)
    {
        if (z <= -8.0) return 1.0; if (z >= 8.0) return 0.0;
        if (z < 0) return 1.0 - NormSf(-z);
        double t = 1.0 / (1.0 + 0.2316419 * z);
        double d = 0.3989422804014327 * Math.Exp(-0.5 * z * z);
        return d * t * (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
    }

    static Bar[] LoadCsv(string p)
    {
        var lines = File.ReadAllLines(p); var list = new List<Bar>(lines.Length);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++)
        {
            string ln = lines[i].Trim(); if (ln.Length == 0) continue;
            var f = ln.Split(','); if (f.Length < 7) continue;
            long oms = long.Parse(f[0], CultureInfo.InvariantCulture);
            long cms = long.Parse(f[1], CultureInfo.InvariantCulture);
            var dt = epoch.AddMilliseconds(oms);
            list.Add(new Bar { openMs = oms, closeMs = cms, o = double.Parse(f[2], CultureInfo.InvariantCulture), h = double.Parse(f[3], CultureInfo.InvariantCulture), l = double.Parse(f[4], CultureInfo.InvariantCulture), c = double.Parse(f[5], CultureInfo.InvariantCulture), v = double.Parse(f[6], CultureInfo.InvariantCulture), utcKey = dt.Year * 10000 + dt.Month * 100 + dt.Day, bjtYear = dt.AddHours(8).Year });
        }
        return list.ToArray();
    }

    static Pre BuildPre(Bar[] bars, Bar[] qqqBars, Bar[] spyBars)
    {
        int n = bars.Length; var c = new double[n]; var h = new double[n]; var l = new double[n]; var ibs = new double[n];
        for (int i = 0; i < n; i++)
        {
            c[i] = bars[i].c; h[i] = bars[i].h; l[i] = bars[i].l;
            double rng = h[i] - l[i];
            ibs[i] = rng > 1e-9 ? (c[i] - l[i]) / rng : 0.5;
        }
        int nq = qqqBars.Length; var qc = new double[nq]; for (int i = 0; i < nq; i++) qc[i] = qqqBars[i].c;
        var qe50 = Ema(qc, 50); var qe200 = Ema(qc, 200);
        int ns = spyBars.Length; var sc = new double[ns]; for (int i = 0; i < ns; i++) sc[i] = spyBars[i].c;
        var sRet63 = RetN(sc, 63);

        var p = new Pre
        {
            n = n, bars = bars, c = c, h = h, l = l, ibs = ibs,
            sma5 = Sma(c, 5), ema8 = Ema(c, 8), ema20 = Ema(c, 20), ema50 = Ema(c, 50), ema100 = Ema(c, 100), ema200 = Ema(c, 200),
            atr14 = Atr(bars, 14), rsi2 = Rsi(c, 2), rsi7 = Rsi(c, 7),
            ll5 = LowestPrev(c, 5), hh40 = HighestPrev(h, 40), ret63 = RetN(c, 63),
            rsBeatSpy = new bool[n], qqqRegime = new int[n], macroRefKey = new int[n]
        };

        int pq = -1, ps = -1;
        for (int i = 0; i < n; i++)
        {
            int key = bars[i].utcKey;
            while (pq + 1 < nq && qqqBars[pq + 1].utcKey <= key) pq++;
            while (ps + 1 < ns && spyBars[ps + 1].utcKey <= key) ps++;
            p.macroRefKey[i] = pq >= 0 ? qqqBars[pq].utcKey : -1;
            if (pq >= 0 && !double.IsNaN(qe50[pq]) && !double.IsNaN(qe200[pq]))
            {
                bool b200 = qc[pq] > qe200[pq], b50 = qc[pq] > qe50[pq], bear = qc[pq] < qe200[pq] && qe50[pq] < qe200[pq];
                p.qqqRegime[i] = bear ? -1 : ((b200 && qe50[pq] > qe200[pq] && b50) ? 1 : 0);
            }
            if (ps >= 0 && !double.IsNaN(p.ret63[i]) && !double.IsNaN(sRet63[ps])) p.rsBeatSpy[i] = p.ret63[i] >= sRet63[ps];
        }
        return p;
    }

    static bool IsLevEtf(string sym) { return sym == "TQQQUSDT" || sym == "SOXLUSDT"; }
    static bool PassRegime(Pre pre, int i, string sym)
    {
        if (pre.qqqRegime[i] == -1) return false;
        if (IsLevEtf(sym) && pre.qqqRegime[i] != 1) return false;
        return true;
    }

    static bool CheckSignal(Pre pre, int i, string sym, Cfg cfg)
    {
        if (i < 205 || double.IsNaN(pre.ema200[i]) || double.IsNaN(pre.atr14[i]) || pre.atr14[i] <= 0) return false;
        if (!PassRegime(pre, i, sym)) return false;
        var x = pre.bars[i];
        if (cfg.kind == "B_FAST")
        {
            bool trd = x.c > pre.ema200[i] && pre.ema20[i] > pre.ema50[i] && pre.ema50[i] > pre.ema200[i];
            bool tch = x.l <= pre.ema20[i] || pre.bars[i - 1].l <= pre.ema20[i - 1] || (!double.IsNaN(pre.rsi7[i]) && Math.Min(pre.rsi7[i], pre.rsi7[i - 1]) <= 40.0);
            return trd && tch && x.c > pre.ema20[i] && x.c > x.o;
        }
        if (cfg.kind == "C1_RSI2")
            return x.c > pre.ema200[i] && !double.IsNaN(pre.rsi2[i]) && pre.rsi2[i] <= cfg.rsiThr;
        if (cfg.kind == "C2_CONF")
            return x.c > pre.ema200[i] && !double.IsNaN(pre.rsi2[i - 1]) && pre.rsi2[i - 1] <= cfg.rsiThr && x.c > x.o;
        if (cfg.kind == "C3_IBS")
            return x.c > pre.ema200[i] && !double.IsNaN(pre.ll5[i]) && pre.ibs[i] <= cfg.ibsThr && x.c <= pre.ll5[i];
        if (cfg.kind == "C4_COMBO" || cfg.kind == "C5_FIXED")
            return x.c > pre.ema200[i] && !double.IsNaN(pre.rsi2[i]) && pre.rsi2[i] <= cfg.rsiThr && pre.ibs[i] <= cfg.ibsThr;
        if (cfg.kind == "A_DC40")
            return pre.rsBeatSpy[i] && !double.IsNaN(pre.hh40[i]) && !double.IsNaN(pre.ema100[i]) && x.c > pre.hh40[i] && x.c > pre.ema100[i] && x.c > x.o;
        return false;
    }

    static List<Tr> SimOne(string sym, string grp, string cn, Pre pre, Cfg cfg)
    {
        int n = pre.n; var bars = pre.bars;
        var list = new List<Tr>();
        double eq = 10000.0;
        bool hasPos = false, pendExitNextOpen = false;
        int sb = -1, eb = -1, lastSig = -999;
        double ent = 0, qty = 0, curSl = 0, tp1 = 0, peakFav = 0, rDol = 0;

        for (int i = Math.Min(205, Math.Max(0, n - 2)); i < n - 1; i++)
        {
            var x = bars[i];
            if (hasPos && i > eb)
            {
                bool cl = false; double exPx = double.NaN; string rsn = "";
                if (pendExitNextOpen)
                {
                    exPx = x.o; rsn = "均线/时间次日开盘平仓"; cl = true; pendExitNextOpen = false;
                }
                else if (cfg.kind == "A_DC40")
                {
                    if (x.o <= curSl || x.l <= curSl) { exPx = x.o <= curSl ? x.o : curSl; rsn = "追踪止损"; cl = true; }
                    else if (!double.IsNaN(pre.atr14[i])) { if (x.h > peakFav) peakFav = x.h; double cnd = peakFav - 3.5 * pre.atr14[i]; if (cnd > curSl) curSl = cnd; }
                }
                else if (cfg.kind == "B_FAST" || cfg.kind == "C5_FIXED")
                {
                    if (x.o <= curSl) { exPx = x.o; rsn = "跳空止损"; cl = true; }
                    else if (x.l <= curSl) { exPx = curSl; rsn = "触发止损"; cl = true; }
                    else if (x.o >= tp1) { exPx = x.o; rsn = "跳空止盈"; cl = true; }
                    else if (x.h >= tp1) { exPx = tp1; rsn = "固定止盈"; cl = true; }
                }
                else // C1 / C2 / C3 / C4 dynamic SMA5/EMA8 + hard SL + time stop (strictly next-bar open exit!)
                {
                    if (x.o <= curSl) { exPx = x.o; rsn = "硬止损(跳空)"; cl = true; }
                    else if (x.l <= curSl) { exPx = curSl; rsn = "硬止损"; cl = true; }
                    else
                    {
                        double maRef = cfg.exitEma8 ? pre.ema8[i] : pre.sma5[i];
                        bool maHit = !double.IsNaN(maRef) && x.c > maRef;
                        bool ibsHit = (cfg.kind == "C3_IBS") && pre.ibs[i] >= 0.80;
                        bool timeHit = cfg.maxHoldBars > 0 && (i - eb) >= cfg.maxHoldBars;
                        if (maHit || ibsHit || timeHit) pendExitNextOpen = true;
                    }
                }

                if (cl)
                {
                    if (eb != sb + 1 || i <= eb) { LookaheadViolations++; throw new Exception("Lookahead violation"); }
                    if (pre.macroRefKey[sb] > bars[sb].utcKey) { LookaheadViolations++; throw new Exception("Macro lookahead"); }

                    double holdD = Math.Max(1.0, (x.openMs - bars[eb].openMs) / 86400000.0);
                    double fc = cfg.annualFunding > 0 ? (qty * ent * (cfg.annualFunding / 365.25) * holdD) : 0.0;
                    double pnl = qty * (exPx - ent) - qty * (ent + exPx) * FEE - fc;
                    eq += pnl;
                    double rM = rDol > 0 ? pnl / rDol : 0;
                    list.Add(new Tr { sym = sym, grp = grp, cn = cn, engine = cfg.id, year = bars[sb].bjtYear, sigBar = sb, entryBar = eb, exitBar = i, sigMs = bars[sb].openMs, entry = ent, sl = curSl, exit = exPx, pnl = pnl, rMult = rM, win = pnl > 0, reason = rsn, holdDays = holdD });
                    hasPos = false; pendExitNextOpen = false;
                }
            }

            if (hasPos || i - lastSig < 2) continue;
            if (CheckSignal(pre, i, sym, cfg))
            {
                lastSig = i;
                double sigSl = x.c - cfg.slAtr * pre.atr14[i];
                double entPx = bars[i + 1].o;
                double dist = entPx - sigSl;
                if (dist <= 0 || dist > 5.0 * pre.atr14[i]) continue;
                double rd = eq * 0.01;
                double q = Math.Min(rd / dist, (eq * 0.999) / (entPx * (1.0 + FEE)));
                if (q <= 0) continue;
                hasPos = true; pendExitNextOpen = false; sb = i; eb = i + 1; ent = entPx; qty = q; curSl = sigSl; peakFav = entPx;
                tp1 = entPx + cfg.tpR * dist; rDol = rd;
            }
        }
        return list;
    }

    static Dictionary<string, object> Summarize(string label, List<Tr> allT)
    {
        int n = 0, w = 0, isN = 0, oosN = 0, clCur = 0, maxCL = 0;
        double gw = 0, gl = 0, sumR = 0, isGw = 0, isGl = 0, isR = 0, oosGw = 0, oosGl = 0, oosR = 0, sumHold = 0, worstR = 0;
        var clusters = new Dictionary<long, List<double>>();
        var yrMap = new SortedDictionary<int, List<Tr>>();

        foreach (var t in allT)
        {
            n++; if (t.win) { w++; gw += t.rMult; clCur = 0; } else { gl -= t.rMult; clCur++; if (clCur > maxCL) maxCL = clCur; if (t.rMult < worstR) worstR = t.rMult; }
            sumR += t.rMult; sumHold += t.holdDays;
            if (t.year <= 2021) { isN++; if (t.rMult > 0) isGw += t.rMult; else isGl -= t.rMult; isR += t.rMult; }
            else { oosN++; if (t.rMult > 0) oosGw += t.rMult; else oosGl -= t.rMult; oosR += t.rMult; }
            long cid = (t.sigMs / 86400000L) / 5;
            if (!clusters.ContainsKey(cid)) clusters[cid] = new List<double>();
            clusters[cid].Add(t.rMult);
            if (!yrMap.ContainsKey(t.year)) yrMap[t.year] = new List<Tr>();
            yrMap[t.year].Add(t);
        }

        var cMeans = new List<double>();
        foreach (var kv in clusters) { double s = 0; foreach (double x in kv.Value) s += x; cMeans.Add(s / kv.Value.Count); }
        int nc = cMeans.Count; double cm = 0; foreach (double x in cMeans) cm += x; cm = nc > 0 ? cm / nc : 0;
        double cv = 0; foreach (double x in cMeans) cv += (x - cm) * (x - cm);
        double csd = nc > 1 ? Math.Sqrt(cv / (nc - 1)) : 1.0;
        double tClust = nc > 1 && csd > 0 ? (cm / (csd / Math.Sqrt(nc))) : 0.0;

        var rs = new List<double>(); foreach (var t in allT) rs.Add(t.rMult); rs.Sort();
        double ex2 = sumR; if (rs.Count > 2) ex2 -= (rs[rs.Count - 1] + rs[rs.Count - 2]);

        double pf = gl > 0 ? gw / gl : (gw > 0 ? 99.0 : 0.0);
        double isPf = isGl > 0 ? isGw / isGl : (isGw > 0 ? 99.0 : 0.0);
        double oosPf = oosGl > 0 ? oosGw / oosGl : (oosGw > 0 ? 99.0 : 0.0);
        double avgWinR = w > 0 ? gw / w : 0;
        double avgLossR = (n - w) > 0 ? gl / (n - w) : 0;
        double payoff = avgLossR > 0 ? avgWinR / avgLossR : 0;

        var yrOut = new List<Dictionary<string, object>>();
        foreach (var kv in yrMap)
        {
            int yn = kv.Value.Count, yw = 0; double ygw = 0, ygl = 0, ysr = 0;
            foreach (var t in kv.Value) { if (t.win) yw++; if (t.rMult > 0) ygw += t.rMult; else ygl -= t.rMult; ysr += t.rMult; }
            yrOut.Add(new Dictionary<string, object> { { "year", kv.Key }, { "n", yn }, { "wr", Math.Round(yn > 0 ? yw * 100.0 / yn : 0, 1) }, { "pf", Math.Round(Math.Min(99.0, ygl > 0 ? ygw / ygl : 99.0), 2) }, { "sumR", Math.Round(ysr, 2) } });
        }

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "{0,-28} | n={1,4}(簇={2,3}) WR={3,4:F1}% PF={4,4:F2} E={5,6:+0.000;-0.000}R 赚/亏={6,4:F2}/{7,4:F2}R | IS:{8,4:F2} OOS:{9,4:F2} | p={10:F4} Hold={11,4:F1}d",
            label, n, nc, n > 0 ? w * 100.0 / n : 0, Math.Min(99.0, pf), n > 0 ? sumR / n : 0, avgWinR, avgLossR, Math.Min(99.0, isPf), Math.Min(99.0, oosPf), NormSf(tClust), n > 0 ? sumHold / n : 0));

        return new Dictionary<string, object> {
            { "label", label }, { "n", n }, { "clusters", nc },
            { "wr", Math.Round(n > 0 ? w * 100.0 / n : 0, 1) },
            { "pf", Math.Round(Math.Min(99.0, pf), 2) },
            { "expR", Math.Round(n > 0 ? sumR / n : 0, 3) },
            { "sumR", Math.Round(sumR, 2) }, { "exTop2R", Math.Round(ex2, 2) },
            { "avgWinR", Math.Round(avgWinR, 2) }, { "avgLossR", Math.Round(avgLossR, 2) }, { "payoff", Math.Round(payoff, 2) },
            { "worstR", Math.Round(worstR, 2) }, { "maxConsecLoss", maxCL },
            { "isPf", Math.Round(Math.Min(99.0, isPf), 2) }, { "isSumR", Math.Round(isR, 2) },
            { "oosPf", Math.Round(Math.Min(99.0, oosPf), 2) }, { "oosSumR", Math.Round(oosR, 2) },
            { "clustP", Math.Round(NormSf(tClust), 5) }, { "avgHoldDays", Math.Round(n > 0 ? sumHold / n : 0, 1) },
            { "byYear", yrOut }
        };
    }

    class PSlot
    {
        public string sym; public Pre pre; public Cfg cfg; public Dictionary<long, int> tsMap;
        public bool hasPos, pendExit; public int sb, eb, lastSig;
        public double ent, qty, curSl, tp1, peakFav, rDol, rpnl, lastPx;
    }

    static Dictionary<string, object> RunPort(string portName, List<string> syms, Dictionary<string, Pre> preMap, List<Cfg> cfgs, int maxSlots, double annualFunding)
    {
        double initEq = 10000.0, cashEq = 10000.0, peak = 10000.0, maxDd = 0, gw = 0, gl = 0;
        int totN = 0, totW = 0, skip = 0;
        var tsSet = new SortedSet<long>(); var slots = new List<PSlot>(); var symOpen = new Dictionary<string, bool>();
        foreach (var s in syms)
        {
            symOpen[s] = false; var pre = preMap[s]; var m = new Dictionary<long, int>(pre.n);
            int fv = Math.Min(205, Math.Max(0, pre.n - 2));
            for (int i = 0; i < pre.n; i++) { m[pre.bars[i].openMs] = i; if (i >= fv && i < pre.n - 1) tsSet.Add(pre.bars[i].openMs); }
            foreach (var c in cfgs) slots.Add(new PSlot { sym = s, pre = pre, cfg = c, tsMap = m, sb = -1, eb = -1, lastSig = -999, lastPx = pre.bars[fv].c });
        }
        var tl = new List<long>(tsSet); var dEq = new SortedDictionary<int, double>();
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);

        for (int t = 0; t < tl.Count; t++)
        {
            long ts = tl[t];
            foreach (var st in slots)
            {
                int idx; if (!st.tsMap.TryGetValue(ts, out idx)) continue;
                var x = st.pre.bars[idx]; st.lastPx = x.c;
                if (st.hasPos && idx > st.eb)
                {
                    bool cl = false; double exPx = double.NaN;
                    if (st.pendExit) { exPx = x.o; cl = true; st.pendExit = false; }
                    else if (st.cfg.kind == "A_DC40")
                    {
                        if (x.o <= st.curSl || x.l <= st.curSl) { exPx = x.o <= st.curSl ? x.o : st.curSl; cl = true; }
                        else if (!double.IsNaN(st.pre.atr14[idx])) { if (x.h > st.peakFav) st.peakFav = x.h; double cnd = st.peakFav - 3.5 * st.pre.atr14[idx]; if (cnd > st.curSl) st.curSl = cnd; }
                    }
                    else if (st.cfg.kind == "B_FAST" || st.cfg.kind == "C5_FIXED")
                    {
                        if (x.o <= st.curSl) { exPx = x.o; cl = true; }
                        else if (x.l <= st.curSl) { exPx = st.curSl; cl = true; }
                        else if (x.o >= st.tp1) { exPx = x.o; cl = true; }
                        else if (x.h >= st.tp1) { exPx = st.tp1; cl = true; }
                    }
                    else
                    {
                        if (x.o <= st.curSl) { exPx = x.o; cl = true; }
                        else if (x.l <= st.curSl) { exPx = st.curSl; cl = true; }
                        else
                        {
                            double maRef = st.cfg.exitEma8 ? st.pre.ema8[idx] : st.pre.sma5[idx];
                            bool maHit = !double.IsNaN(maRef) && x.c > maRef;
                            bool ibsHit = (st.cfg.kind == "C3_IBS") && st.pre.ibs[idx] >= 0.80;
                            bool timeHit = st.cfg.maxHoldBars > 0 && (idx - st.eb) >= st.cfg.maxHoldBars;
                            if (maHit || ibsHit || timeHit) st.pendExit = true;
                        }
                    }
                    if (cl)
                    {
                        double holdD = Math.Max(1.0, (x.openMs - st.pre.bars[st.eb].openMs) / 86400000.0);
                        double fc = annualFunding > 0 ? (st.qty * st.ent * (annualFunding / 365.25) * holdD) : 0.0;
                        double net = st.qty * (exPx - st.ent) - st.qty * exPx * FEE - fc;
                        cashEq += net; st.rpnl += net; totN++;
                        if (st.rpnl > 0) { totW++; gw += st.rpnl; } else gl -= st.rpnl;
                        st.hasPos = false; st.pendExit = false; symOpen[st.sym] = false;
                    }
                }
            }

            double mtm = cashEq, curNot = 0; int ac = 0;
            foreach (var st in slots) if (st.hasPos) { ac++; mtm += st.qty * (st.lastPx - st.ent); curNot += st.qty * st.lastPx; }
            double baseEq = Math.Max(100.0, mtm);

            foreach (var st in slots)
            {
                int idx; if (!st.tsMap.TryGetValue(ts, out idx)) continue;
                if (idx < 205 || idx >= st.pre.n - 1 || st.hasPos || symOpen[st.sym] || idx - st.lastSig < 2) continue;
                if (CheckSignal(st.pre, idx, st.sym, st.cfg))
                {
                    st.lastSig = idx;
                    if (ac >= maxSlots) { skip++; continue; }
                    double sigSl = st.pre.bars[idx].c - st.cfg.slAtr * st.pre.atr14[idx];
                    double entPx = st.pre.bars[idx + 1].o;
                    double dist = entPx - sigSl;
                    if (dist <= 0 || dist > 5.0 * st.pre.atr14[idx]) continue;
                    double rd = baseEq * 0.01;
                    double q = Math.Min(rd / dist, (baseEq * 0.25) / entPx);
                    double notNew = q * entPx;
                    if (q <= 0 || curNot + notNew > baseEq * 3.0) { skip++; continue; }
                    double fee = notNew * FEE;
                    cashEq -= fee; curNot += notNew; ac++;
                    st.hasPos = true; st.pendExit = false; symOpen[st.sym] = true; st.sb = idx; st.eb = idx + 1;
                    st.ent = entPx; st.qty = q; st.curSl = sigSl; st.peakFav = entPx; st.tp1 = entPx + st.cfg.tpR * dist; st.rDol = rd; st.rpnl = -fee;
                }
            }

            if (mtm > peak) peak = mtm;
            double dd = (peak - mtm) / peak * 100.0; if (dd > maxDd) maxDd = dd;
            var dt = epoch.AddMilliseconds(ts); dEq[dt.Year * 10000 + dt.Month * 100 + dt.Day] = mtm;
        }

        double ret = (cashEq / initEq - 1.0) * 100.0;
        double days = tl.Count > 1 ? (tl[tl.Count - 1] - tl[0]) / 86400000.0 : 1.0;
        double cagr = (Math.Pow(Math.Max(0.01, cashEq / initEq), 365.25 / Math.Max(1.0, days)) - 1.0) * 100.0;
        double calmar = cagr / Math.Max(0.05, maxDd);
        var dv = new List<double>(dEq.Values); var dr = new List<double>();
        for (int i = 1; i < dv.Count; i++) if (dv[i - 1] > 0) dr.Add((dv[i] - dv[i - 1]) / dv[i - 1]);
        double mn = 0; foreach (double r in dr) mn += r; mn /= Math.Max(1, dr.Count);
        double vs = 0; foreach (double r in dr) vs += (r - mn) * (r - mn);
        double sd = dr.Count > 1 ? Math.Sqrt(vs / (dr.Count - 1)) : 1.0;
        double sh = sd > 0 ? (mn / sd) * Math.Sqrt(252.0) : 0;

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "PORT {0,-32} | N={1,4}(sk={2,4}) WR={3,4:F1}% PF={4,4:F2} Ret={5,7:+0.00;-0.00}% CAGR={6,5:+0.0;-0.0}% MaxDD={7,5:F2}% Calmar={8,4:F2} Sharpe={9,4:F2}",
            portName, totN, skip, totN > 0 ? totW * 100.0 / totN : 0, gl > 0 ? gw / gl : 99, ret, cagr, maxDd, calmar, sh));

        return new Dictionary<string, object> {
            { "portName", portName }, { "n", totN }, { "skipped", skip },
            { "wr", Math.Round(totN > 0 ? totW * 100.0 / totN : 0, 1) },
            { "pf", Math.Round(Math.Min(99.0, gl > 0 ? gw / gl : 99), 2) },
            { "totalRetPct", Math.Round(ret, 2) }, { "cagrPct", Math.Round(cagr, 1) },
            { "maxDdPct", Math.Round(maxDd, 2) }, { "calmar", Math.Round(calmar, 2) }, { "sharpe", Math.Round(sh, 2) }
        };
    }

    public static void MainRun(string tenDir, string metaJson, string outJsonPath)
    {
        var ser = new JavaScriptSerializer(); ser.MaxJsonLength = 67108864;
        var mo = ser.Deserialize<Dictionary<string, object>>(metaJson);
        var items = (System.Collections.ArrayList)mo["items"];

        var qqqBars = LoadCsv(Path.Combine(tenDir, "etf_QQQUSDT_1d.csv"));
        var spyBars = LoadCsv(Path.Combine(tenDir, "etf_SPYUSDT_1d.csv"));
        var us20 = new List<string>(); var etfPos6 = new List<string>(); var all26 = new List<string>();
        var grpMap = new Dictionary<string, string>(); var cnMap = new Dictionary<string, string>();
        var preMap = new Dictionary<string, Pre>();

        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"], grp = (string)it["group"], cn = (string)it["cnName"];
            if (sym == "SQQQUSDT" || sym == "SOXSUSDT") continue;
            all26.Add(sym); grpMap[sym] = grp; cnMap[sym] = cn;
            if (grp == "us") us20.Add(sym); else etfPos6.Add(sym);
            preMap[sym] = BuildPre(LoadCsv(Path.Combine(tenDir, (string)it["csv10y1d"])), qqqBars, spyBars);
        }

        var variants = new List<Cfg> {
            new Cfg { id="B_TP10", label="流派1·回踩快落袋 1.0R", kind="B_FAST", slAtr=2.0, tpR=1.0, annualFunding=0.08 },
            new Cfg { id="B_TP12", label="流派1·回踩快落袋 1.2R", kind="B_FAST", slAtr=2.0, tpR=1.2, annualFunding=0.08 },
            new Cfg { id="B_TP15", label="流派1·回踩快落袋 1.5R", kind="B_FAST", slAtr=2.0, tpR=1.5, annualFunding=0.08 },
            new Cfg { id="B_SL25_TP12", label="流派1·宽止损2.5ATR+1.2R", kind="B_FAST", slAtr=2.5, tpR=1.2, annualFunding=0.08 },
            new Cfg { id="C1_RSI2_5",  label="引擎C1·RSI2≤5+SMA5(3ATR损)", kind="C1_RSI2", rsiThr=5, slAtr=3.0, maxHoldBars=10, annualFunding=0.08 },
            new Cfg { id="C1_RSI2_10", label="引擎C1·RSI2≤10+SMA5(3ATR损)", kind="C1_RSI2", rsiThr=10, slAtr=3.0, maxHoldBars=10, annualFunding=0.08 },
            new Cfg { id="C1_RSI2_15", label="引擎C1·RSI2≤15+SMA5(3ATR损)", kind="C1_RSI2", rsiThr=15, slAtr=3.0, maxHoldBars=10, annualFunding=0.08 },
            new Cfg { id="C2_CONF",    label="引擎C2·RSI2≤10收阳确认+SMA5", kind="C2_CONF", rsiThr=10, slAtr=3.0, maxHoldBars=10, annualFunding=0.08 },
            new Cfg { id="C3_IBS",     label="引擎C3·IBS≤0.2+5日新低+SMA5", kind="C3_IBS", ibsThr=0.20, slAtr=3.0, maxHoldBars=10, annualFunding=0.08 },
            new Cfg { id="C4_SL25",    label="引擎C4·RSI2+IBS共振(2.5ATR)", kind="C4_COMBO", rsiThr=15, ibsThr=0.25, slAtr=2.5, maxHoldBars=10, annualFunding=0.08 },
            new Cfg { id="C4_SL30",    label="引擎C4·RSI2+IBS共振(3.0ATR)", kind="C4_COMBO", rsiThr=15, ibsThr=0.25, slAtr=3.0, maxHoldBars=10, annualFunding=0.08 },
            new Cfg { id="C4_SL35",    label="引擎C4·RSI2+IBS共振(3.5ATR)", kind="C4_COMBO", rsiThr=15, ibsThr=0.25, slAtr=3.5, maxHoldBars=10, annualFunding=0.08 },
            new Cfg { id="C4_EMA8",    label="引擎C4·RSI2+IBS共振+EMA8出", kind="C4_COMBO", rsiThr=15, ibsThr=0.25, slAtr=3.0, maxHoldBars=10, exitEma8=true, annualFunding=0.08 },
            new Cfg { id="C5_TP10",    label="引擎C5·C4入场+固定1.0R挂单", kind="C5_FIXED", rsiThr=15, ibsThr=0.25, slAtr=2.5, tpR=1.0, annualFunding=0.08 },
            new Cfg { id="C5_TP12",    label="引擎C5·C4入场+固定1.2R挂单", kind="C5_FIXED", rsiThr=15, ibsThr=0.25, slAtr=2.5, tpR=1.2, annualFunding=0.08 }
        };

        Console.WriteLine("==== [1] 全 26 正向池 (20正股 + 6基金) 10年高胜率横评 (年化8%合约费率) ====");
        var all26Out = new List<Dictionary<string, object>>();
        var us20Out = new List<Dictionary<string, object>>();
        var etf6Out = new List<Dictionary<string, object>>();

        foreach (var v in variants)
        {
            var tAll = new List<Tr>(); var tUs = new List<Tr>(); var tEtf = new List<Tr>();
            foreach (var s in all26)
            {
                var ts = SimOne(s, grpMap[s], cnMap[s], preMap[s], v);
                tAll.AddRange(ts);
                if (grpMap[s] == "us") tUs.AddRange(ts); else tEtf.AddRange(ts);
            }
            all26Out.Add(Summarize(v.label, tAll));
            us20Out.Add(Summarize("正股20|" + v.id, tUs));
            etf6Out.Add(Summarize("基金6|" + v.id, tEtf));
        }

        Console.WriteLine("\n==== [2] 10年共享资金组合对比 (8%合约费率, 10,000U, 1%风险) ====");
        var ports = new List<Dictionary<string, object>>();
        var bestC = variants[10]; // C4_SL30
        var bestC1 = variants[5]; // C1_RSI2_10
        var engA = new Cfg { id="A_DC40", kind="A_DC40", slAtr=2.0 };
        var engB = new Cfg { id="B_25R", kind="B_FAST", slAtr=2.0, tpR=2.5 };
        var engBFast = new Cfg { id="B_12R", kind="B_FAST", slAtr=2.0, tpR=1.2 };

        ports.Add(RunPort("纯高胜率C4(26全池·6仓)·8%费率", all26, preMap, new List<Cfg> { bestC }, 6, 0.08));
        ports.Add(RunPort("纯高胜率C4(26全池·6仓)·0%现货", all26, preMap, new List<Cfg> { bestC }, 6, 0.00));
        ports.Add(RunPort("纯高胜率C4(26全池·6仓)·15%费率", all26, preMap, new List<Cfg> { bestC }, 6, 0.15));
        ports.Add(RunPort("纯高胜率C1_RSI2(26全池·6仓)·8%费率", all26, preMap, new List<Cfg> { bestC1 }, 6, 0.08));
        ports.Add(RunPort("纯高胜率C4(正向基金6·3仓)·8%费率", etfPos6, preMap, new List<Cfg> { bestC }, 3, 0.08));
        ports.Add(RunPort("纯高胜率C4(美股正股20·4仓)·8%费率", us20, preMap, new List<Cfg> { bestC }, 4, 0.08));
        ports.Add(RunPort("高胜率双核(B快1.2R+C4·6仓)·8%费率", all26, preMap, new List<Cfg> { engBFast, bestC }, 6, 0.08));
        ports.Add(RunPort("全天候三核(A突破+B回踩+C4·6仓)·8%费率", all26, preMap, new List<Cfg> { engA, engB, bestC }, 6, 0.08));

        // Per-symbol breakdown for C4_SL30
        var perSym = new List<Dictionary<string, object>>();
        foreach (var s in all26)
        {
            var ts = SimOne(s, grpMap[s], cnMap[s], preMap[s], bestC);
            int w = 0; double gw = 0, gl = 0, sr = 0, oosR = 0;
            foreach (var t in ts) { if (t.win) { w++; gw += t.rMult; } else gl -= t.rMult; sr += t.rMult; if (t.year >= 2022) oosR += t.rMult; }
            perSym.Add(new Dictionary<string, object> {
                { "sym", s }, { "grp", grpMap[s] }, { "cn", cnMap[s] }, { "n", ts.Count },
                { "wr", Math.Round(ts.Count > 0 ? w * 100.0 / ts.Count : 0, 1) },
                { "pf", Math.Round(Math.Min(99.0, gl > 0 ? gw / gl : (gw > 0 ? 99.0 : 0)), 2) },
                { "sumR", Math.Round(sr, 2) }, { "oosR", Math.Round(oosR, 2) }
            });
        }

        var root = new Dictionary<string, object> {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) },
            { "lookaheadViolations", LookaheadViolations },
            { "all26", all26Out }, { "us20", us20Out }, { "etf6", etf6Out },
            { "portfolios", ports }, { "perSymbolC4", perSym }
        };
        File.WriteAllText(outJsonPath, ser.Serialize(root), new UTF8Encoding(false));
        Console.WriteLine("\nUS_HIGHWR_DONE -> " + outJsonPath + " | LookaheadViolations=" + LookaheadViolations);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions"
[UsHighWrEngine]::MainRun($TenDir, $metaRaw, $OutJson)
