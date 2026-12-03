# 美股核心 8 套整合架构（单核 / 分仓双核 / 混池三核 / 分仓三核）10 年终极对比引擎
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_us_integration.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$TenDir      = Join-Path $BacktestDir "data\us_core_10y"
$MetaPath    = Join-Path $TenDir "meta.json"
$OutJson     = Join-Path $BacktestDir "results_us_integration.json"

if (-not (Test-Path $MetaPath)) { throw "未找到元数据: $MetaPath" }
$metaRaw = Get-Content $MetaPath -Raw -Encoding UTF8

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Web.Script.Serialization;

public class UsIntegrationEngine
{
    public const double FEE = 0.0005;
    public static int LookaheadViolations = 0;

    public struct Bar { public long openMs; public double o, h, l, c; public int utcKey, bjtYear; }

    public class Pre
    {
        public int n; public Bar[] bars;
        public double[] c, h, l, sma5, ema20, ema50, ema100, ema200, atr14, rsi2, rsi7, hh40, ret63;
        public bool[] rsBeatSpy; public int[] qqqRegime, macroRefKey;
    }

    static double[] Sma(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n]; for (int i = 0; i < n; i++) o[i] = double.NaN;
        double s = 0; int vc = 0;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i]; if (!double.IsNaN(x)) { s += x; vc++; } else { s = 0; vc = 0; continue; }
            if (i >= len && !double.IsNaN(arr[i - len])) s -= arr[i - len];
            if (vc >= len) o[i] = s / len;
        }
        return o;
    }

    static double[] Ema(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n]; for (int i = 0; i < n; i++) o[i] = double.NaN;
        double k = 2.0 / (len + 1.0), s = 0; int c = 0; bool sd = false;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i]; if (double.IsNaN(x)) { s = 0; c = 0; sd = false; continue; }
            if (!sd) { s += x; c++; if (c == len) { o[i] = s / len; sd = true; } } else o[i] = k * x + (1.0 - k) * o[i - 1];
        }
        return o;
    }

    static double[] Rma(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n]; for (int i = 0; i < n; i++) o[i] = double.NaN;
        double s = 0; int c = 0; bool sd = false;
        for (int i = 0; i < n; i++)
        {
            double x = arr[i]; if (double.IsNaN(x)) { s = 0; c = 0; sd = false; continue; }
            if (!sd) { s += x; c++; if (c == len) { o[i] = s / len; sd = true; } } else o[i] = (o[i - 1] * (len - 1) + x) / len;
        }
        return o;
    }

    static double[] Atr(Bar[] b, int len)
    {
        int n = b.Length; var tr = new double[n];
        for (int i = 0; i < n; i++) tr[i] = i == 0 ? (b[i].h - b[i].l) : Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - b[i - 1].c), Math.Abs(b[i].l - b[i - 1].c)));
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

    static double[] RetN(double[] c, int len)
    {
        int n = c.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = (i >= len && c[i - len] > 0) ? (c[i] / c[i - len] - 1.0) : double.NaN;
        return o;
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
            var dt = epoch.AddMilliseconds(oms);
            list.Add(new Bar { openMs = oms, o = double.Parse(f[2], CultureInfo.InvariantCulture), h = double.Parse(f[3], CultureInfo.InvariantCulture), l = double.Parse(f[4], CultureInfo.InvariantCulture), c = double.Parse(f[5], CultureInfo.InvariantCulture), utcKey = dt.Year * 10000 + dt.Month * 100 + dt.Day, bjtYear = dt.AddHours(8).Year });
        }
        return list.ToArray();
    }

    static Pre BuildPre(Bar[] bars, Bar[] qqqBars, Bar[] spyBars)
    {
        int n = bars.Length; var c = new double[n]; var h = new double[n]; var l = new double[n];
        for (int i = 0; i < n; i++) { c[i] = bars[i].c; h[i] = bars[i].h; l[i] = bars[i].l; }
        int nq = qqqBars.Length; var qc = new double[nq]; for (int i = 0; i < nq; i++) qc[i] = qqqBars[i].c;
        var qe50 = Ema(qc, 50); var qe200 = Ema(qc, 200);
        int ns = spyBars.Length; var sc = new double[ns]; for (int i = 0; i < ns; i++) sc[i] = spyBars[i].c;
        var sRet63 = RetN(sc, 63);

        var p = new Pre { n = n, bars = bars, c = c, h = h, l = l, sma5 = Sma(c, 5), ema20 = Ema(c, 20), ema50 = Ema(c, 50), ema100 = Ema(c, 100), ema200 = Ema(c, 200), atr14 = Atr(bars, 14), rsi2 = Rsi(c, 2), rsi7 = Rsi(c, 7), hh40 = HighestPrev(h, 40), ret63 = RetN(c, 63), rsBeatSpy = new bool[n], qqqRegime = new int[n], macroRefKey = new int[n] };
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
    static bool PassRegime(Pre pre, int i, string sym) { if (pre.qqqRegime[i] == -1) return false; if (IsLevEtf(sym) && pre.qqqRegime[i] != 1) return false; return true; }

    public class ArchSpec
    {
        public string id, name;
        public int capA, capB, capC, capTotal;
        public bool aUsOnly, bEtfOnly, sharedPool; // sharedPool = true means S6 mix fighting for capTotal
    }

    class PSlot
    {
        public string sym, grp, eng; public Pre pre; public Dictionary<long, int> tsMap;
        public bool hasPos, pendExit; public int sb, eb, lastSig;
        public double ent, qty, curSl, tp1, peakFav, rDol, rpnl, lastPx;
    }

    class PortOut
    {
        public Dictionary<string, object> summary;
        public SortedDictionary<int, double> dailyRet;
    }

    static bool SigCheck(Pre pre, int idx, string sym, string eng)
    {
        if (idx < 205 || double.IsNaN(pre.ema200[idx]) || double.IsNaN(pre.atr14[idx]) || pre.atr14[idx] <= 0) return false;
        if (!PassRegime(pre, idx, sym)) return false;
        var x = pre.bars[idx];
        if (eng == "A") return pre.rsBeatSpy[idx] && !double.IsNaN(pre.hh40[idx]) && !double.IsNaN(pre.ema100[idx]) && x.c > pre.hh40[idx] && x.c > pre.ema100[idx] && x.c > x.o;
        if (eng == "B")
        {
            bool trd = x.c > pre.ema200[idx] && pre.ema20[idx] > pre.ema50[idx] && pre.ema50[idx] > pre.ema200[idx];
            bool tch = x.l <= pre.ema20[idx] || pre.bars[idx - 1].l <= pre.ema20[idx - 1] || (!double.IsNaN(pre.rsi7[idx]) && Math.Min(pre.rsi7[idx], pre.rsi7[idx - 1]) <= 40.0);
            return trd && tch && x.c > pre.ema20[idx] && x.c > x.o;
        }
        if (eng == "C") return x.c > pre.ema200[idx] && !double.IsNaN(pre.rsi2[idx]) && pre.rsi2[idx] <= 5.0;
        return false;
    }

    static PortOut RunArch(string poolTag, List<string> syms, Dictionary<string, Pre> preMap, Dictionary<string, string> grpMap, ArchSpec spec, double annualFunding)
    {
        double initEq = 10000.0, cashEq = 10000.0, peak = 10000.0, maxDd = 0, gw = 0, gl = 0;
        int totN = 0, totW = 0, skip = 0;
        var engN = new Dictionary<string, int> { { "A", 0 }, { "B", 0 }, { "C", 0 } };
        var engW = new Dictionary<string, int> { { "A", 0 }, { "B", 0 }, { "C", 0 } };
        var engPnl = new Dictionary<string, double> { { "A", 0.0 }, { "B", 0.0 }, { "C", 0.0 } };

        var tsSet = new SortedSet<long>(); var slots = new List<PSlot>(); var symOpen = new Dictionary<string, bool>();
        // Order slots A -> B -> C so A always gets priority when evaluating
        string[] engOrder = { "A", "B", "C" };
        foreach (var s in syms)
        {
            symOpen[s] = false; var pre = preMap[s]; var m = new Dictionary<long, int>(pre.n);
            int fv = Math.Min(205, Math.Max(0, pre.n - 2));
            for (int i = 0; i < pre.n; i++) { m[pre.bars[i].openMs] = i; if (i >= fv && i < pre.n - 1) tsSet.Add(pre.bars[i].openMs); }
            foreach (var e in engOrder)
            {
                if (e == "A" && (spec.capA <= 0 || (spec.aUsOnly && grpMap[s] != "us"))) continue;
                if (e == "B" && (spec.capB <= 0 || (spec.bEtfOnly && grpMap[s] != "etf"))) continue;
                if (e == "C" && spec.capC <= 0) continue;
                slots.Add(new PSlot { sym = s, grp = grpMap[s], eng = e, pre = pre, tsMap = m, sb = -1, eb = -1, lastSig = -999, lastPx = pre.bars[fv].c });
            }
        }

        var tl = new List<long>(tsSet);
        var dEq = new SortedDictionary<int, double>();
        var yrEq = new SortedDictionary<int, double[]>();
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        int curDdDays = 0, maxDdDays = 0;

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
                    else if (st.eng == "A")
                    {
                        if (x.o <= st.curSl || x.l <= st.curSl) { exPx = x.o <= st.curSl ? x.o : st.curSl; cl = true; }
                        else if (!double.IsNaN(st.pre.atr14[idx])) { if (x.h > st.peakFav) st.peakFav = x.h; double cnd = st.peakFav - 3.5 * st.pre.atr14[idx]; if (cnd > st.curSl) st.curSl = cnd; }
                    }
                    else if (st.eng == "B")
                    {
                        if (x.o <= st.curSl) { exPx = x.o; cl = true; }
                        else if (x.l <= st.curSl) { exPx = st.curSl; cl = true; }
                        else if (x.o >= st.tp1) { exPx = x.o; cl = true; }
                        else if (x.h >= st.tp1) { exPx = st.tp1; cl = true; }
                    }
                    else // C
                    {
                        if (x.o <= st.curSl) { exPx = x.o; cl = true; }
                        else if (x.l <= st.curSl) { exPx = st.curSl; cl = true; }
                        else if ((!double.IsNaN(st.pre.sma5[idx]) && x.c > st.pre.sma5[idx]) || (idx - st.eb) >= 10) st.pendExit = true;
                    }
                    if (cl)
                    {
                        if (st.eb != st.sb + 1 || idx <= st.eb) { LookaheadViolations++; throw new Exception("Lookahead"); }
                        if (st.pre.macroRefKey[st.sb] > st.pre.bars[st.sb].utcKey) { LookaheadViolations++; throw new Exception("Macro Lookahead"); }
                        double holdD = Math.Max(1.0, (x.openMs - st.pre.bars[st.eb].openMs) / 86400000.0);
                        double fc = annualFunding > 0 ? (st.qty * st.ent * (annualFunding / 365.25) * holdD) : 0.0;
                        double net = st.qty * (exPx - st.ent) - st.qty * exPx * FEE - fc;
                        cashEq += net; st.rpnl += net; totN++; engN[st.eng]++; engPnl[st.eng] += st.rpnl;
                        if (st.rpnl > 0) { totW++; engW[st.eng]++; gw += st.rpnl; } else gl -= st.rpnl;
                        st.hasPos = false; st.pendExit = false; symOpen[st.sym] = false;
                    }
                }
            }

            double mtm = cashEq, curNot = 0; int ac = 0, acA = 0, acB = 0, acC = 0;
            foreach (var st in slots) if (st.hasPos)
            {
                ac++; if (st.eng == "A") acA++; else if (st.eng == "B") acB++; else acC++;
                mtm += st.qty * (st.lastPx - st.ent); curNot += st.qty * st.lastPx;
            }
            double baseEq = Math.Max(100.0, mtm);

            foreach (var st in slots)
            {
                int idx; if (!st.tsMap.TryGetValue(ts, out idx)) continue;
                if (idx < 205 || idx >= st.pre.n - 1 || st.hasPos || symOpen[st.sym] || idx - st.lastSig < 3) continue;
                if (SigCheck(st.pre, idx, st.sym, st.eng))
                {
                    st.lastSig = idx;
                    bool capOk = spec.sharedPool ? (ac < spec.capTotal) :
                        (ac < spec.capTotal && ((st.eng == "A" && acA < spec.capA) || (st.eng == "B" && acB < spec.capB) || (st.eng == "C" && acC < spec.capC)));
                    if (!capOk) { skip++; continue; }

                    double slAtr = st.eng == "C" ? 3.0 : 2.0;
                    double sigSl = st.pre.bars[idx].c - slAtr * st.pre.atr14[idx];
                    double entPx = st.pre.bars[idx + 1].o;
                    double dist = entPx - sigSl;
                    if (dist <= 0 || dist > 5.0 * st.pre.atr14[idx]) continue;

                    double rd = baseEq * 0.01;
                    double q = Math.Min(rd / dist, (baseEq * 0.25) / entPx);
                    double notNew = q * entPx;
                    if (q <= 0 || curNot + notNew > baseEq * 3.0) { skip++; continue; }

                    double fee = notNew * FEE;
                    cashEq -= fee; curNot += notNew; ac++;
                    if (st.eng == "A") acA++; else if (st.eng == "B") acB++; else acC++;
                    st.hasPos = true; st.pendExit = false; symOpen[st.sym] = true; st.sb = idx; st.eb = idx + 1;
                    st.ent = entPx; st.qty = q; st.curSl = sigSl; st.peakFav = entPx; st.tp1 = entPx + 2.5 * dist; st.rDol = rd; st.rpnl = -fee;
                }
            }

            if (mtm >= peak) { peak = mtm; curDdDays = 0; } else { curDdDays++; if (curDdDays > maxDdDays) maxDdDays = curDdDays; }
            double dd = (peak - mtm) / peak * 100.0; if (dd > maxDd) maxDd = dd;
            var dt = epoch.AddMilliseconds(ts); int dk = dt.Year * 10000 + dt.Month * 100 + dt.Day;
            dEq[dk] = mtm;
            int y = dt.Year; if (!yrEq.ContainsKey(y)) yrEq[y] = new double[] { mtm, mtm }; else yrEq[y][1] = mtm;
        }

        double ret = (cashEq / initEq - 1.0) * 100.0;
        double days = tl.Count > 1 ? (tl[tl.Count - 1] - tl[0]) / 86400000.0 : 1.0;
        double cagr = (Math.Pow(Math.Max(0.01, cashEq / initEq), 365.25 / Math.Max(1.0, days)) - 1.0) * 100.0;
        double calmar = cagr / Math.Max(0.05, maxDd);
        var dRet = new SortedDictionary<int, double>();
        double prevV = -1; var dr = new List<double>();
        foreach (var kv in dEq) { if (prevV > 0) { double r = (kv.Value - prevV) / prevV; dRet[kv.Key] = r; dr.Add(r); } prevV = kv.Value; }
        double mn = 0; foreach (double r in dr) mn += r; mn /= Math.Max(1, dr.Count);
        double vs = 0; foreach (double r in dr) vs += (r - mn) * (r - mn);
        double sd = dr.Count > 1 ? Math.Sqrt(vs / (dr.Count - 1)) : 1.0;
        double sh = sd > 0 ? (mn / sd) * Math.Sqrt(252.0) : 0;

        var yrRets = new List<Dictionary<string, object>>(); double prevE = initEq;
        foreach (var kv in yrEq)
        {
            double rp = prevE > 0 ? (kv.Value[1] - prevE) / prevE * 100.0 : 0; prevE = kv.Value[1];
            yrRets.Add(new Dictionary<string, object> { { "year", kv.Key }, { "retPct", Math.Round(rp, 2) } });
        }

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "[{0}] {1,-26} | N={2,3}(A:{3,3} B:{4,3} C:{5,3}) WR={6,4:F1}% PF={7,4:F2} Ret={8,7:+0.00;-0.00}% CAGR={9,5:+0.0;-0.0}% DD={10,5:F2}% Calmar={11,4:F2} Sharpe={12,4:F2}",
            poolTag, spec.name, totN, engN["A"], engN["B"], engN["C"], totN > 0 ? totW * 100.0 / totN : 0, gl > 0 ? gw / gl : 99, ret, cagr, maxDd, calmar, sh));

        var sum = new Dictionary<string, object> {
            { "pool", poolTag }, { "id", spec.id }, { "name", spec.name }, { "fundingPct", (int)(annualFunding * 100) },
            { "n", totN }, { "nA", engN["A"] }, { "nB", engN["B"] }, { "nC", engN["C"] },
            { "pnlA", Math.Round(engPnl["A"], 1) }, { "pnlB", Math.Round(engPnl["B"], 1) }, { "pnlC", Math.Round(engPnl["C"], 1) },
            { "wr", Math.Round(totN > 0 ? totW * 100.0 / totN : 0, 1) },
            { "pf", Math.Round(Math.Min(99.0, gl > 0 ? gw / gl : 99), 2) },
            { "totalRetPct", Math.Round(ret, 2) }, { "cagrPct", Math.Round(cagr, 1) },
            { "maxDdPct", Math.Round(maxDd, 2) }, { "maxDdDays", maxDdDays },
            { "calmar", Math.Round(calmar, 2) }, { "sharpe", Math.Round(sh, 2) }, { "byYear", yrRets }
        };
        return new PortOut { summary = sum, dailyRet = dRet };
    }

    static double Corr(SortedDictionary<int, double> a, SortedDictionary<int, double> b)
    {
        var xs = new List<double>(); var ys = new List<double>();
        foreach (var kv in a) if (b.ContainsKey(kv.Key)) { xs.Add(kv.Value); ys.Add(b[kv.Key]); }
        int n = xs.Count; if (n < 20) return 0;
        double mx = 0, my = 0; for (int i = 0; i < n; i++) { mx += xs[i]; my += ys[i]; } mx /= n; my /= n;
        double num = 0, vx = 0, vy = 0;
        for (int i = 0; i < n; i++) { double dx = xs[i] - mx, dy = ys[i] - my; num += dx * dy; vx += dx * dx; vy += dy * dy; }
        return (vx > 0 && vy > 0) ? Math.Round(num / Math.Sqrt(vx * vy), 3) : 0;
    }

    public static void MainRun(string tenDir, string metaJson, string outJsonPath)
    {
        var ser = new JavaScriptSerializer(); ser.MaxJsonLength = 67108864;
        var mo = ser.Deserialize<Dictionary<string, object>>(metaJson);
        var items = (System.Collections.ArrayList)mo["items"];

        var qqqBars = LoadCsv(Path.Combine(tenDir, "etf_QQQUSDT_1d.csv"));
        var spyBars = LoadCsv(Path.Combine(tenDir, "etf_SPYUSDT_1d.csv"));
        var all26 = new List<string>();
        var core16Set = new HashSet<string> { "DELLUSDT","AMDUSDT","NVDAUSDT","MRVLUSDT","TSMUSDT","GOOGLUSDT","MUUSDT","AVGOUSDT","METAUSDT","MSFTUSDT","AAPLUSDT","PLTRUSDT","TQQQUSDT","QQQUSDT","SOXLUSDT","SMHUSDT" };
        var core16 = new List<string>();
        var grpMap = new Dictionary<string, string>(); var preMap = new Dictionary<string, Pre>();

        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"], grp = (string)it["group"];
            if (sym == "SQQQUSDT" || sym == "SOXSUSDT") continue;
            all26.Add(sym); if (core16Set.Contains(sym)) core16.Add(sym);
            grpMap[sym] = grp;
            preMap[sym] = BuildPre(LoadCsv(Path.Combine(tenDir, (string)it["csv10y1d"])), qqqBars, spyBars);
        }

        var specs = new List<ArchSpec> {
            new ArchSpec { id="S1", name="S1_纯引擎A(正股突破6仓)", capA=6, capB=0, capC=0, capTotal=6, aUsOnly=true },
            new ArchSpec { id="S2", name="S2_纯引擎B(全池回踩6仓)", capA=0, capB=6, capC=0, capTotal=6 },
            new ArchSpec { id="S3", name="S3_纯引擎C(RSI2≤5·6仓)", capA=0, capB=0, capC=6, capTotal=6 },
            new ArchSpec { id="S4", name="S4_品类分流双核(正股A4+基金B2)", capA=4, capB=2, capC=0, capTotal=6, aUsOnly=true, bEtfOnly=true },
            new ArchSpec { id="S5", name="S5_高低胜率双核(A4+C2分仓)", capA=4, capB=0, capC=2, capTotal=6, aUsOnly=true },
            new ArchSpec { id="S6", name="S6_混池三核(A+B+C共抢6仓)", capA=6, capB=6, capC=6, capTotal=6, aUsOnly=true, sharedPool=true },
            new ArchSpec { id="S7", name="S7_分仓三核标准(A3+B2+C2)", capA=3, capB=2, capC=2, capTotal=7, aUsOnly=true },
            new ArchSpec { id="S8", name="S8_分仓精锐三核(正股A4+基金B2+C2)", capA=4, capB=2, capC=2, capTotal=8, aUsOnly=true, bEtfOnly=true }
        };

        Console.WriteLine("==== [1] 全 26 正向池 (防幸存者偏差基准 · 年化8%合约费率) ====");
        var res26 = new List<Dictionary<string, object>>();
        SortedDictionary<int, double> retA = null, retB = null, retC = null;
        foreach (var sp in specs)
        {
            var o = RunArch("全26池", all26, preMap, grpMap, sp, 0.08);
            res26.Add(o.summary);
            if (sp.id == "S1") retA = o.dailyRet; if (sp.id == "S2") retB = o.dailyRet; if (sp.id == "S3") retC = o.dailyRet;
        }

        Console.WriteLine("\n==== [2] 实盘精选 16 核心池 (12正股 + 4基金 · 年化8%合约费率) ====");
        var res16 = new List<Dictionary<string, object>>();
        foreach (var sp in specs) res16.Add(RunArch("精选16", core16, preMap, grpMap, sp, 0.08).summary);

        Console.WriteLine("\n==== [3] 核心胜出方案三档费率压测 (0%现货 / 8%正常 / 15%高费率 · 全26池) ====");
        var resFee = new List<Dictionary<string, object>>();
        foreach (var sid in new string[] { "S1", "S4", "S5", "S8" })
        {
            var sp = specs.Find(x => x.id == sid);
            foreach (double fr in new double[] { 0.0, 0.08, 0.15 })
                resFee.Add(RunArch("费率" + (int)(fr * 100) + "%", all26, preMap, grpMap, sp, fr).summary);
        }

        var corr = new Dictionary<string, double> { { "AB", Corr(retA, retB) }, { "AC", Corr(retA, retC) }, { "BC", Corr(retB, retC) } };
        Console.WriteLine(string.Format(CultureInfo.InvariantCulture, "\n日收益相关系数矩阵: Corr(A,B)={0:F3} | Corr(A,C)={1:F3} | Corr(B,C)={2:F3}", corr["AB"], corr["AC"], corr["BC"]));

        var root = new Dictionary<string, object> {
            { "generatedAtBjt", DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) },
            { "lookaheadViolations", LookaheadViolations },
            { "all26_8pct", res26 }, { "core16_8pct", res16 }, { "feeStress26", resFee }, { "corrMatrix", corr }
        };
        File.WriteAllText(outJsonPath, ser.Serialize(root), new UTF8Encoding(false));
        Console.WriteLine("US_INTEGRATION_DONE -> " + outJsonPath + " | LookaheadViolations=" + LookaheadViolations);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions"
[UsIntegrationEngine]::MainRun($TenDir, $metaRaw, $OutJson)
