# SOP v6 跨牛熊长周期终极验真引擎（加密 5.9 年 4H + 美股/ETF 2.9 年 4H + 美股/ETF 6 年日线）
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_backtest_v6_longterm.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataDir     = Join-Path $BacktestDir "data\v6_longterm"
$MetaPath    = Join-Path $DataDir "longterm_meta.json"
$OutJson     = Join-Path $BacktestDir "results_v6_longterm.json"

if (-not (Test-Path $MetaPath)) {
    throw "未找到长周期元数据: $MetaPath (请先运行 fetch_v6_longterm_data.ps1)"
}

$metaRaw = Get-Content $MetaPath -Raw -Encoding UTF8

$csharpCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Web.Script.Serialization;

public class V6LongTermEngine
{
    public const double FEE = 0.0005;

    public struct Bar
    {
        public long openMs, closeMs;
        public double o, h, l, c, v;
        public int utcDay, utcKey, weekKey;
    }

    public class Tr
    {
        public string sym, grp, reason, sigBjt, exitBjt;
        public int year, dir, sigBar, entryBar, exitBar;
        public double entry, sl, exit, pnl, rMult;
        public bool win;
    }

    public class SymSummary
    {
        public string sym, grp, cn;
        public int bars, n, wins, ln, lw, sn, sw;
        public double wr, pf, expR, retPct, maxDdPct, sumR, exTop2R, pBinom, days;
        public Dictionary<string, double> yearR = new Dictionary<string, double>();
        public Dictionary<string, int> yearN = new Dictionary<string, int>();
        public List<Tr> trades = new List<Tr>();
    }

    // ---- Indicators ----
    static double[] Sma(double[] arr, int len)
    {
        int n = arr.Length;
        var o = new double[n];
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

    static double[] Ema(double[] arr, int len)
    {
        int n = arr.Length;
        var o = new double[n];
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

    static double[] Rma(double[] arr, int len)
    {
        int n = arr.Length;
        var o = new double[n];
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

    static double[] TrueRange(Bar[] b)
    {
        int n = b.Length;
        var o = new double[n];
        for (int i = 0; i < n; i++)
            o[i] = i == 0 ? (b[i].h - b[i].l) : Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - b[i - 1].c), Math.Abs(b[i].l - b[i - 1].c)));
        return o;
    }

    static double[] Atr(Bar[] b, int len) { return Rma(TrueRange(b), len); }

    static double[] Adx(Bar[] b, int len)
    {
        int n = b.Length;
        var tr = TrueRange(b);
        var pdm = new double[n]; var mdm = new double[n];
        for (int i = 0; i < n; i++) { pdm[i] = double.NaN; mdm[i] = double.NaN; }
        for (int i = 1; i < n; i++)
        {
            double up = b[i].h - b[i - 1].h, dn = b[i - 1].l - b[i].l;
            pdm[i] = (up > dn && up > 0.0) ? up : 0.0;
            mdm[i] = (dn > up && dn > 0.0) ? dn : 0.0;
        }
        var st = Rma(tr, len); var sp = Rma(pdm, len); var sm = Rma(mdm, len);
        var dx = new double[n]; for (int i = 0; i < n; i++) dx[i] = double.NaN;
        for (int i = 0; i < n; i++)
        {
            if (double.IsNaN(st[i]) || double.IsNaN(sp[i]) || double.IsNaN(sm[i]) || st[i] <= 0.0) continue;
            double p = 100.0 * sp[i] / st[i], m = 100.0 * sm[i] / st[i];
            dx[i] = (p + m) > 0.0 ? (100.0 * Math.Abs(p - m) / (p + m)) : 0.0;
        }
        return Rma(dx, len);
    }

    static double[] Rsi(double[] c, int len)
    {
        int n = c.Length;
        var u = new double[n]; var d = new double[n]; var o = new double[n];
        for (int i = 0; i < n; i++) { u[i] = double.NaN; d[i] = double.NaN; o[i] = double.NaN; }
        for (int i = 1; i < n; i++) { double x = c[i] - c[i - 1]; u[i] = x > 0 ? x : 0.0; d[i] = x < 0 ? -x : 0.0; }
        var au = Rma(u, len); var ad = Rma(d, len);
        for (int i = 0; i < n; i++) if (!double.IsNaN(au[i]) && !double.IsNaN(ad[i])) o[i] = ad[i] == 0 ? 100.0 : (au[i] == 0 ? 0.0 : (100.0 - 100.0 / (1.0 + au[i] / ad[i])));
        return o;
    }

    static double[] Stdev(double[] a, int len)
    {
        int n = a.Length;
        var m = Sma(a, len); var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        for (int i = len - 1; i < n; i++)
        {
            if (double.IsNaN(m[i])) continue;
            double s = 0.0; bool ok = true;
            for (int j = i - len + 1; j <= i; j++) { if (double.IsNaN(a[j])) { ok = false; break; } s += (a[j] - m[i]) * (a[j] - m[i]); }
            if (ok) o[i] = Math.Sqrt(s / len);
        }
        return o;
    }

    static Bar[] LoadCsv(string p)
    {
        var lines = File.ReadAllLines(p);
        var list = new List<Bar>(lines.Length);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++)
        {
            string ln = lines[i].Trim();
            if (ln.Length == 0) continue;
            var f = ln.Split(',');
            if (f.Length < 7) continue;
            long oms = long.Parse(f[0], CultureInfo.InvariantCulture);
            long cms = long.Parse(f[1], CultureInfo.InvariantCulture);
            var dt = epoch.AddMilliseconds(oms);
            // Monday-based week key (days since 1970-01-05 Monday / 7)
            long daysEpoch = oms / 86400000L;
            int wk = (int)((daysEpoch + 3) / 7); // 1970-01-01 was Thursday (+3 -> Monday aligned)
            list.Add(new Bar
            {
                openMs = oms, closeMs = cms,
                o = double.Parse(f[2], CultureInfo.InvariantCulture),
                h = double.Parse(f[3], CultureInfo.InvariantCulture),
                l = double.Parse(f[4], CultureInfo.InvariantCulture),
                c = double.Parse(f[5], CultureInfo.InvariantCulture),
                v = double.Parse(f[6], CultureInfo.InvariantCulture),
                utcDay = (int)dt.DayOfWeek,
                utcKey = dt.Year * 10000 + dt.Month * 100 + dt.Day,
                weekKey = wk
            });
        }
        return list.ToArray();
    }

    static double NormSf(double z)
    {
        if (z < 0) return 1.0 - NormSf(-z);
        double t = 1.0 / (1.0 + 0.2316419 * z);
        double d = 0.3989422804014327 * Math.Exp(-0.5 * z * z);
        return d * t * (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
    }

    static double Comb(int n, int k)
    {
        if (k < 0 || k > n) return 0.0;
        double r = 1.0; for (int i = 1; i <= k; i++) r = r * (n - i + 1) / i;
        return r;
    }

    static double BinomGe(int n, int k, double p)
    {
        double s = 0.0; for (int i = k; i <= n; i++) s += Comb(n, i) * Math.Pow(p, i) * Math.Pow(1.0 - p, n - i);
        return s;
    }

    class MacroAlign
    {
        public bool[] ready, bull, bear, strong;
        public int[] prevMacroKey;
    }

    // Build strictly completed higher-timeframe macro switch from external bars (Daily or Weekly)
    static MacroAlign AlignExternalMacro(Bar[] execBars, Bar[] macroBars, bool byWeek)
    {
        int n = execBars.Length, m = macroBars.Length;
        var ma = new MacroAlign
        {
            ready = new bool[n], bull = new bool[n], bear = new bool[n], strong = new bool[n],
            prevMacroKey = new int[n]
        };
        if (m < 40) return ma;

        var mc = new double[m];
        for (int i = 0; i < m; i++) mc[i] = macroBars[i].c;
        var e10 = Ema(mc, 10);
        var e34 = Ema(mc, 34);
        var mAtr = Atr(macroBars, 14);
        var mAdx = Adx(macroBars, 14);

        int ptr = -1;
        for (int i = 0; i < n; i++)
        {
            int curKey = byWeek ? execBars[i].weekKey : execBars[i].utcKey;
            while (ptr + 1 < m && (byWeek ? macroBars[ptr + 1].weekKey : macroBars[ptr + 1].utcKey) < curKey)
            {
                ptr++;
            }
            ma.prevMacroKey[i] = ptr >= 0 ? (byWeek ? macroBars[ptr].weekKey : macroBars[ptr].utcKey) : -1;
            if (ptr >= 0 && !double.IsNaN(e10[ptr]) && !double.IsNaN(e34[ptr]))
            {
                ma.ready[i] = true;
                ma.bull[i] = mc[ptr] > e34[ptr] && e10[ptr] > e34[ptr];
                ma.bear[i] = mc[ptr] < e34[ptr] && e10[ptr] < e34[ptr];
                ma.strong[i] = (!double.IsNaN(mAdx[ptr]) && mAdx[ptr] >= 20.0) ||
                               (!double.IsNaN(mAtr[ptr]) && mAtr[ptr] > 0.0 && Math.Abs(e10[ptr] - e34[ptr]) / mAtr[ptr] >= 0.8);
            }
        }
        return ma;
    }

    static Bar[] AggregateDailyFrom4H(Bar[] bars4h)
    {
        var list = new List<Bar>();
        int curD = -1; Bar acc = new Bar(); bool hasAcc = false;
        for (int i = 0; i < bars4h.Length; i++)
        {
            int dk = bars4h[i].utcKey;
            if (curD != -1 && dk != curD && hasAcc) list.Add(acc);
            if (dk != curD || !hasAcc)
            {
                acc = bars4h[i]; acc.utcKey = dk; curD = dk; hasAcc = true;
            }
            else
            {
                if (bars4h[i].h > acc.h) acc.h = bars4h[i].h;
                if (bars4h[i].l < acc.l) acc.l = bars4h[i].l;
                acc.c = bars4h[i].c;
            }
        }
        return list.ToArray();
    }

    static Bar[] AggregateWeeklyFromDaily(Bar[] dailyBars)
    {
        var list = new List<Bar>();
        int curW = -1; Bar acc = new Bar(); bool hasAcc = false;
        for (int i = 0; i < dailyBars.Length; i++)
        {
            int wk = dailyBars[i].weekKey;
            if (curW != -1 && wk != curW && hasAcc) list.Add(acc);
            if (wk != curW || !hasAcc)
            {
                acc = dailyBars[i]; acc.weekKey = wk; curW = wk; hasAcc = true;
            }
            else
            {
                if (dailyBars[i].h > acc.h) acc.h = dailyBars[i].h;
                if (dailyBars[i].l < acc.l) acc.l = dailyBars[i].l;
                acc.c = dailyBars[i].c;
            }
        }
        return list.ToArray();
    }

    class RunCfg
    {
        public int warmup, bbLen;
        public double bbMult, rsiCut, slMult, minBarRatio, maxBodyMult, minBbwAtr;
        public bool useEffAtr, skipWeekend, shieldE200, splitEnabled, round1Cooldown, macroByWeek;
    }

    static SymSummary SimulateOne(string sym, string grp, string cn, Bar[] execBars, Bar[] macroBars, RunCfg cfg)
    {
        int n = execBars.Length;
        var closes = new double[n];
        for (int i = 0; i < n; i++) closes[i] = execBars[i].c;
        var bbM = Sma(closes, cfg.bbLen);
        var bbS = Stdev(closes, cfg.bbLen);
        var a14 = Atr(execBars, 14);
        var a42 = Atr(execBars, 42);
        var r7  = Rsi(closes, 7);
        var e50 = Ema(closes, 50);
        var e200 = Ema(closes, 200);
        var adx4 = Adx(execBars, 14);
        var macro = AlignExternalMacro(execBars, macroBars, cfg.macroByWeek);

        int startB = Math.Min(cfg.warmup, Math.Max(0, n - 2));
        double eq = 10000.0, peak = 10000.0, maxDd = 0.0;
        double gw = 0.0, gl = 0.0, sumR = 0.0;
        var res = new SymSummary { sym = sym, grp = grp, cn = cn, bars = n };

        bool hasPos = false, splitAct = false, tp1Hit = false;
        int pdir = 0, eb = -1, sb = -1, lastSig = -999;
        double ent = 0, qty = 0, remQ = 0, curSl = 0, initSl = 0, tp1 = 0, tp2 = 0, bePx = 0, rDol = 0, rpnl = 0;
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);

        for (int i = startB; i < n - 1; i++)
        {
            var x = execBars[i];
            if (hasPos && i > eb)
            {
                bool cl = false; double exPx = double.NaN; string rsn = "";
                if (!splitAct)
                {
                    if (pdir == 1)
                    {
                        if (x.o <= curSl) { exPx = x.o; rsn = "跳空止损"; }
                        else if (x.l <= curSl) { exPx = curSl; rsn = "触发止损"; }
                        else if (x.o >= tp1) { exPx = x.o; rsn = "跳空止盈"; }
                        else if (x.h >= tp1) { exPx = tp1; rsn = "触发止盈"; }
                    }
                    else
                    {
                        if (x.o >= curSl) { exPx = x.o; rsn = "跳空止损"; }
                        else if (x.h >= curSl) { exPx = curSl; rsn = "触发止损"; }
                        else if (x.o <= tp1) { exPx = x.o; rsn = "跳空止盈"; }
                        else if (x.l <= tp1) { exPx = tp1; rsn = "触发止盈"; }
                    }
                    if (!double.IsNaN(exPx))
                    {
                        rpnl += (pdir == 1 ? remQ * (exPx - ent) : remQ * (ent - exPx)) - remQ * exPx * FEE;
                        cl = true;
                    }
                }
                else
                {
                    if (!tp1Hit)
                    {
                        bool hs = pdir == 1 ? (x.o <= curSl || x.l <= curSl) : (x.o >= curSl || x.h >= curSl);
                        if (hs)
                        {
                            exPx = pdir == 1 ? (x.o <= curSl ? x.o : curSl) : (x.o >= curSl ? x.o : curSl);
                            rsn = "全仓止损";
                            rpnl += (pdir == 1 ? remQ * (exPx - ent) : remQ * (ent - exPx)) - remQ * exPx * FEE;
                            cl = true;
                        }
                        else if (pdir == 1 ? (x.o >= tp1 || x.h >= tp1) : (x.o <= tp1 || x.l <= tp1))
                        {
                            double t1px = pdir == 1 ? (x.o >= tp1 ? x.o : tp1) : (x.o <= tp1 ? x.o : tp1);
                            double hq = qty * 0.5;
                            rpnl += (pdir == 1 ? hq * (t1px - ent) : hq * (ent - t1px)) - hq * t1px * FEE;
                            remQ -= hq; tp1Hit = true; curSl = bePx;
                            if (pdir == 1 ? (x.o >= tp2) : (x.o <= tp2))
                            {
                                exPx = x.o; rsn = "跳空双止盈";
                                rpnl += (pdir == 1 ? remQ * (exPx - ent) : remQ * (ent - exPx)) - remQ * exPx * FEE;
                                cl = true;
                            }
                        }
                    }
                    else
                    {
                        bool hs2 = pdir == 1 ? (x.o <= curSl || x.l <= curSl) : (x.o >= curSl || x.h >= curSl);
                        if (hs2)
                        {
                            exPx = pdir == 1 ? (x.o <= curSl ? x.o : curSl) : (x.o >= curSl ? x.o : curSl);
                            rsn = "半仓+保本";
                            rpnl += (pdir == 1 ? remQ * (exPx - ent) : remQ * (ent - exPx)) - remQ * exPx * FEE;
                            cl = true;
                        }
                        else if (pdir == 1 ? (x.o >= tp2 || x.h >= tp2) : (x.o <= tp2 || x.l <= tp2))
                        {
                            exPx = pdir == 1 ? (x.o >= tp2 ? x.o : tp2) : (x.o <= tp2 ? x.o : tp2);
                            rsn = "半仓+TP2";
                            rpnl += (pdir == 1 ? remQ * (exPx - ent) : remQ * (ent - exPx)) - remQ * exPx * FEE;
                            cl = true;
                        }
                    }
                }

                if (cl)
                {
                    if (eb != sb + 1 || i <= eb) throw new Exception("Lookahead assertion failed");
                    int sigCurK = cfg.macroByWeek ? execBars[sb].weekKey : execBars[sb].utcKey;
                    if (macro.prevMacroKey[sb] >= sigCurK) throw new Exception("Macro lookahead assertion failed");

                    eq += rpnl;
                    if (eq > peak) peak = eq;
                    double dd = (peak - eq) / peak * 100.0;
                    if (dd > maxDd) maxDd = dd;
                    double rM = rDol > 0 ? (rpnl / rDol) : 0.0;
                    int yr = epoch.AddMilliseconds(execBars[sb].openMs).AddHours(8).Year;
                    var tr = new Tr
                    {
                        sym = sym, grp = grp, year = yr, dir = pdir, sigBar = sb, entryBar = eb, exitBar = i,
                        sigBjt = epoch.AddMilliseconds(execBars[sb].openMs).AddHours(8).ToString("yyyy-MM-dd HH:mm"),
                        exitBjt = epoch.AddMilliseconds(x.openMs).AddHours(8).ToString("yyyy-MM-dd HH:mm"),
                        entry = ent, sl = initSl, exit = exPx, pnl = rpnl, rMult = rM, win = rpnl > 0.0, reason = rsn
                    };
                    res.trades.Add(tr);
                    res.n++; if (tr.win) res.wins++;
                    if (rpnl > 0) gw += rpnl; else gl -= rpnl;
                    sumR += rM;
                    if (pdir == 1) { res.ln++; if (tr.win) res.lw++; } else { res.sn++; if (tr.win) res.sw++; }
                    string yk = yr.ToString(CultureInfo.InvariantCulture);
                    if (!res.yearR.ContainsKey(yk)) { res.yearR[yk] = 0.0; res.yearN[yk] = 0; }
                    res.yearR[yk] += rM; res.yearN[yk]++;
                    hasPos = false;
                }
            }

            bool cdOk = cfg.round1Cooldown ? (i - lastSig >= 4) : (!hasPos && i - lastSig >= 4);
            if (!cdOk) continue;
            if (double.IsNaN(e200[i]) || double.IsNaN(a14[i]) || double.IsNaN(r7[i]) || double.IsNaN(bbM[i]) || double.IsNaN(bbS[i])) continue;
            if (cfg.useEffAtr && double.IsNaN(a42[i])) continue;
            if (cfg.skipWeekend && (x.utcDay == 0 || x.utcDay == 6)) continue;

            double eff = cfg.useEffAtr ? Math.Max(a14[i], a42[i]) : a14[i];
            if (!(eff > 0.0)) continue;
            if (cfg.minBarRatio > 0.0 && (x.h - x.l) < cfg.minBarRatio * eff) continue;
            if (Math.Abs(x.c - x.o) > cfg.maxBodyMult * eff) continue;

            bool tL = !macro.ready[i] || macro.bull[i];
            bool tS = !macro.ready[i] || macro.bear[i];
            double lo = bbM[i] - cfg.bbMult * bbS[i], hi = bbM[i] + cfg.bbMult * bbS[i];
            double lo1 = bbM[i - 1] - cfg.bbMult * bbS[i - 1], hi1 = bbM[i - 1] + cfg.bbMult * bbS[i - 1];
            bool eL = (x.l <= lo || execBars[i - 1].l <= lo1) && Math.Min(r7[i], r7[i - 1]) <= cfg.rsiCut;
            bool eS = (x.h >= hi || execBars[i - 1].h >= hi1) && Math.Max(r7[i], r7[i - 1]) >= (100.0 - cfg.rsiCut);

            int sd0 = 0;
            if (tL && eL && x.c > lo && x.c > x.o && r7[i] > r7[i - 1]) sd0 = 1;
            else if (tS && eS && x.c < hi && x.c < x.o && r7[i] < r7[i - 1]) sd0 = -1;

            if (sd0 != 0)
            {
                if (cfg.round1Cooldown && hasPos) { lastSig = i; continue; }
                if (cfg.minBbwAtr > 0.0 && (cfg.bbMult * bbS[i] / eff) < cfg.minBbwAtr) continue;
                if (cfg.shieldE200 && ((sd0 == 1 && x.c < e200[i]) || (sd0 == -1 && x.c > e200[i]))) continue;

                lastSig = i;
                double sigSl = sd0 == 1 ? (x.c - cfg.slMult * eff) : (x.c + cfg.slMult * eff);
                double entPx = execBars[i + 1].o;
                double dist = sd0 == 1 ? (entPx - sigSl) : (sigSl - entPx);
                if (dist <= 0.0 || dist > 4.0 * eff) continue;

                double rd = eq * 0.01;
                double q = Math.Min(rd / dist, (eq * 0.999) / (entPx * (1.0 + FEE)));
                if (q <= 0.0) continue;

                bool hOk = !double.IsNaN(adx4[i]) && adx4[i] >= 20.0;
                bool hE = !double.IsNaN(e50[i]) && ((sd0 == 1 && x.c > e200[i] && e50[i] > e200[i]) || (sd0 == -1 && x.c < e200[i] && e50[i] < e200[i]));
                hasPos = true; pdir = sd0; sb = i; eb = i + 1; ent = entPx; qty = q; remQ = q;
                curSl = sigSl; initSl = sigSl;
                tp1 = pdir == 1 ? (ent + 1.15 * dist) : (ent - 1.15 * dist);
                tp2 = pdir == 1 ? (ent + 2.5 * dist) : (ent - 2.5 * dist);
                bePx = pdir == 1 ? (ent * 1.0012) : (ent * 0.9988);
                splitAct = cfg.splitEnabled && macro.strong[i] && hOk && hE;
                tp1Hit = false; rDol = rd; rpnl = -(q * ent * FEE);
            }
        }

        if (hasPos)
        {
            double ex = execBars[n - 1].c;
            rpnl += (pdir == 1 ? remQ * (ex - ent) : remQ * (ent - ex)) - remQ * ex * FEE;
            eq += rpnl; if (eq > peak) peak = eq;
            double dd = (peak - eq) / peak * 100.0; if (dd > maxDd) maxDd = dd;
            double rM = rDol > 0 ? (rpnl / rDol) : 0.0;
            int yr = epoch.AddMilliseconds(execBars[sb].openMs).AddHours(8).Year;
            var tr = new Tr { sym = sym, grp = grp, year = yr, dir = pdir, sigBar = sb, entryBar = eb, exitBar = n - 1, entry = ent, sl = initSl, exit = ex, pnl = rpnl, rMult = rM, win = rpnl > 0.0, reason = "期末平仓" };
            res.trades.Add(tr);
            res.n++; if (tr.win) res.wins++;
            if (rpnl > 0) gw += rpnl; else gl -= rpnl;
            sumR += rM;
            if (pdir == 1) { res.ln++; if (tr.win) res.lw++; } else { res.sn++; if (tr.win) res.sw++; }
            string yk = yr.ToString(CultureInfo.InvariantCulture);
            if (!res.yearR.ContainsKey(yk)) { res.yearR[yk] = 0.0; res.yearN[yk] = 0; }
            res.yearR[yk] += rM; res.yearN[yk]++;
        }

        var rs = new List<double>();
        foreach (var t in res.trades) rs.Add(t.rMult);
        rs.Sort();
        double ex2 = sumR; if (rs.Count > 2) ex2 -= (rs[rs.Count - 1] + rs[rs.Count - 2]);

        res.days = Math.Round((execBars[n - 1].openMs - execBars[startB].openMs) / 86400000.0, 1);
        res.wr = res.n > 0 ? Math.Round(res.wins * 100.0 / res.n, 1) : 0.0;
        res.pf = Math.Round(Math.Min(99.0, gl > 0 ? gw / gl : (gw > 0 ? 99.0 : 0.0)), 2);
        res.expR = res.n > 0 ? Math.Round(sumR / res.n, 3) : 0.0;
        res.retPct = Math.Round((eq / 10000.0 - 1.0) * 100.0, 2);
        res.maxDdPct = Math.Round(maxDd, 2);
        res.sumR = Math.Round(sumR, 2);
        res.exTop2R = Math.Round(ex2, 2);
        res.pBinom = res.n > 0 ? Math.Round(BinomGe(res.n, res.wins, 0.475), 4) : 1.0;
        return res;
    }

    static Dictionary<string, object> SummarizeGroup(string label, List<SymSummary> list, int clusterDays)
    {
        var allT = new List<Tr>();
        var sigMsLookup = new List<long>();
        double sumRet = 0, worstDd = 0; int winSyms = 0;
        var yrTrades = new SortedDictionary<int, List<Tr>>();

        // Collect trades
        int n = 0, w = 0, ln = 0, lw = 0, sn = 0, sw = 0;
        double gw = 0, gl = 0, sumR = 0, sLr = 0, sSr = 0;
        var clusters = new Dictionary<long, List<double>>();

        foreach (var s in list)
        {
            if (s.retPct > 0) winSyms++;
            sumRet += s.retPct; if (s.maxDdPct > worstDd) worstDd = s.maxDdPct;
            foreach (var t in s.trades)
            {
                allT.Add(t); n++; if (t.win) w++;
                if (t.rMult > 0) gw += t.rMult; else gl -= t.rMult;
                sumR += t.rMult;
                if (t.dir == 1) { ln++; if (t.win) lw++; sLr += t.rMult; }
                else { sn++; if (t.win) sw++; sSr += t.rMult; }
                if (!yrTrades.ContainsKey(t.year)) yrTrades[t.year] = new List<Tr>();
                yrTrades[t.year].Add(t);
            }
        }
        // Cluster using exact openMs parsed from sigBjt (or year/day bucket)
        foreach (var t in allT)
        {
            DateTime dt;
            if (DateTime.TryParseExact(t.sigBjt, "yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture, DateTimeStyles.None, out dt))
            {
                long dayIdx = (long)(dt - new DateTime(2020, 1, 1)).TotalDays;
                long cid = dayIdx / clusterDays;
                if (!clusters.ContainsKey(cid)) clusters[cid] = new List<double>();
                clusters[cid].Add(t.rMult);
            }
        }

        double mean = n > 0 ? sumR / n : 0.0, v = 0.0;
        foreach (var t in allT) v += (t.rMult - mean) * (t.rMult - mean);
        double sd = n > 1 ? Math.Sqrt(v / (n - 1)) : 1.0;
        double tRaw = n > 1 && sd > 0 ? (mean / (sd / Math.Sqrt(n))) : 0.0;

        var cMeans = new List<double>();
        foreach (var kv in clusters) { double ss = 0; foreach (double x in kv.Value) ss += x; cMeans.Add(ss / kv.Value.Count); }
        int nc = cMeans.Count; double cm = 0; foreach (double x in cMeans) cm += x; cm = nc > 0 ? cm / nc : 0;
        double cv = 0; foreach (double x in cMeans) cv += (x - cm) * (x - cm);
        double csd = nc > 1 ? Math.Sqrt(cv / (nc - 1)) : 1.0;
        double tClust = nc > 1 && csd > 0 ? (cm / (csd / Math.Sqrt(nc))) : 0.0;

        double wr = n > 0 ? w * 100.0 / n : 0.0;
        double pf = gl > 0 ? gw / gl : (gw > 0 ? 99.0 : 0.0);

        var yrOut = new List<Dictionary<string, object>>();
        foreach (var kv in yrTrades)
        {
            int yn = kv.Value.Count, yw = 0; double ygw = 0, ygl = 0, ysr = 0;
            foreach (var t in kv.Value) { if (t.win) yw++; if (t.rMult > 0) ygw += t.rMult; else ygl -= t.rMult; ysr += t.rMult; }
            var yd = new Dictionary<string, object>();
            yd["year"] = kv.Key; yd["n"] = yn; yd["wr"] = Math.Round(yn > 0 ? yw * 100.0 / yn : 0.0, 1);
            yd["pf"] = Math.Round(Math.Min(99.0, ygl > 0 ? ygw / ygl : (ygw > 0 ? 99.0 : 0.0)), 2);
            yd["expR"] = Math.Round(yn > 0 ? ysr / yn : 0.0, 3);
            yd["sumR"] = Math.Round(ysr, 2);
            yrOut.Add(yd);
        }

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "{0,-24} | n={1,4} (独立簇={2,3}) WR={3,4:F1}% PF={4,4:F2} E={5,6:+0.000;-0.000}R AvgRet={6,6:+0.00;-0.00}% | 多:{7,3}({8,4:F1}%/{9,6:+0.00;-0.00}R) 空:{10,3}({11,4:F1}%/{12,6:+0.00;-0.00}R) | 簇t={13,4:F2}(p={14:F4})",
            label, n, nc, wr, Math.Min(99.0, pf), mean, sumRet / Math.Max(1, list.Count),
            ln, ln > 0 ? lw * 100.0 / ln : 0, ln > 0 ? sLr / ln : 0,
            sn, sn > 0 ? sw * 100.0 / sn : 0, sn > 0 ? sSr / sn : 0,
            tClust, NormSf(tClust)));

        var d = new Dictionary<string, object>();
        d["label"] = label; d["symCount"] = list.Count; d["winSyms"] = winSyms;
        d["n"] = n; d["clusters"] = nc; d["wr"] = Math.Round(wr, 1); d["pf"] = Math.Round(Math.Min(99.0, pf), 2);
        d["expR"] = Math.Round(mean, 3); d["sumR"] = Math.Round(sumR, 2);
        d["avgRetPct"] = Math.Round(sumRet / Math.Max(1, list.Count), 2); d["worstDdPct"] = Math.Round(worstDd, 2);
        d["longN"] = ln; d["longWr"] = Math.Round(ln > 0 ? lw * 100.0 / ln : 0.0, 1); d["longExpR"] = Math.Round(ln > 0 ? sLr / ln : 0.0, 3);
        d["shortN"] = sn; d["shortWr"] = Math.Round(sn > 0 ? sw * 100.0 / sn : 0.0, 1); d["shortExpR"] = Math.Round(sn > 0 ? sSr / sn : 0.0, 3);
        d["rawT"] = Math.Round(tRaw, 2); d["rawP"] = Math.Round(NormSf(tRaw), 5);
        d["clustT"] = Math.Round(tClust, 2); d["clustP"] = Math.Round(NormSf(tClust), 5);
        d["byYear"] = yrOut;
        return d;
    }

    class PortSt
    {
        public string sym; public Bar[] b; public double[] bbM, bbS, a14, r7, e200;
        public bool[] dR, dB, dS;
        public bool hasPos; public int pdir, eb, lastSig;
        public double ent, qty, curSl, tp1, rDol, rpnl, lastPx;
    }

    static Dictionary<string, object> RunCryptoPortfolio(string portName, List<string> syms, Dictionary<string, Bar[]> barsMap, bool useV6)
    {
        double initEq = 10000.0, cashEq = 10000.0, peak = 10000.0, maxDd = 0.0;
        double gw = 0.0, gl = 0.0, sumR = 0.0; int totN = 0, totW = 0, skip = 0, maxC = 0;
        var lk = new Dictionary<string, Dictionary<long, int>>();
        var tsSet = new SortedSet<long>();
        var sts = new List<PortSt>();

        foreach (var s in syms)
        {
            var b = barsMap[s]; int n = b.Length;
            var m = new Dictionary<long, int>(n);
            for (int i = 0; i < n; i++) { m[b[i].openMs] = i; if (i >= 300 && i < n - 1) tsSet.Add(b[i].openMs); }
            lk[s] = m;
            var c = new double[n]; for (int i = 0; i < n; i++) c[i] = b[i].c;
            var dBars = AggregateDailyFrom4H(b);
            var ma = AlignExternalMacro(b, dBars, false);
            sts.Add(new PortSt
            {
                sym = s, b = b, bbM = Sma(c, 20), bbS = Stdev(c, 20), a14 = Atr(b, 14), r7 = Rsi(c, 7), e200 = Ema(c, 200),
                dR = ma.ready, dB = ma.bull, dS = ma.bear, eb = -1, lastSig = -999, lastPx = b[Math.Min(300, n - 1)].c
            });
        }

        var tl = new List<long>(tsSet);
        var dEq = new SortedDictionary<int, double>();
        var yrEq = new SortedDictionary<int, double[]>(); // [startEq, endEq]
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);

        foreach (long ts in tl)
        {
            foreach (var st in sts)
            {
                int idx; if (!lk[st.sym].TryGetValue(ts, out idx)) continue;
                var b = st.b[idx]; st.lastPx = b.c;
                if (st.hasPos && idx > st.eb)
                {
                    double ex = double.NaN;
                    if (st.pdir == 1) { if (b.o <= st.curSl) ex = b.o; else if (b.l <= st.curSl) ex = st.curSl; else if (b.o >= st.tp1) ex = b.o; else if (b.h >= st.tp1) ex = st.tp1; }
                    else { if (b.o >= st.curSl) ex = b.o; else if (b.h >= st.curSl) ex = st.curSl; else if (b.o <= st.tp1) ex = b.o; else if (b.l <= st.tp1) ex = st.tp1; }
                    if (!double.IsNaN(ex))
                    {
                        double net = (st.pdir == 1 ? st.qty * (ex - st.ent) : st.qty * (st.ent - ex)) - st.qty * ex * FEE;
                        cashEq += net; st.rpnl += net;
                        totN++; if (st.rpnl > 0) { totW++; gw += st.rpnl; } else gl -= st.rpnl;
                        sumR += st.rpnl / st.rDol; st.hasPos = false;
                    }
                }
            }
            double unreal = 0.0, gn = 0.0; int ac = 0;
            foreach (var st in sts) if (st.hasPos) { ac++; unreal += st.pdir == 1 ? st.qty * (st.lastPx - st.ent) : st.qty * (st.ent - st.lastPx); gn += st.qty * st.lastPx; }
            double mtm = cashEq + unreal;

            foreach (var st in sts)
            {
                int idx; if (!lk[st.sym].TryGetValue(ts, out idx)) continue;
                if (idx < 300 || idx >= st.b.Length - 1) continue;
                if (idx - st.lastSig < 4) continue;
                var b = st.b[idx];
                if (double.IsNaN(st.e200[idx]) || double.IsNaN(st.a14[idx]) || double.IsNaN(st.r7[idx]) || double.IsNaN(st.bbM[idx]) || double.IsNaN(st.bbS[idx])) continue;
                double eff = st.a14[idx]; if (!(eff > 0.0)) continue;
                if (Math.Abs(b.c - b.o) > 2.2 * eff) continue;
                bool tL = !st.dR[idx] || st.dB[idx], tS = !st.dR[idx] || st.dS[idx];
                double lo = st.bbM[idx] - 1.8 * st.bbS[idx], hi = st.bbM[idx] + 1.8 * st.bbS[idx];
                double lo1 = st.bbM[idx - 1] - 1.8 * st.bbS[idx - 1], hi1 = st.bbM[idx - 1] + 1.8 * st.bbS[idx - 1];
                bool eL = (b.l <= lo || st.b[idx - 1].l <= lo1) && Math.Min(st.r7[idx], st.r7[idx - 1]) <= 30.0;
                bool eS = (b.h >= hi || st.b[idx - 1].h >= hi1) && Math.Max(st.r7[idx], st.r7[idx - 1]) >= 70.0;
                int sd0 = 0;
                if (tL && eL && b.c > lo && b.c > b.o && st.r7[idx] > st.r7[idx - 1]) sd0 = 1;
                else if (tS && eS && b.c < hi && b.c < b.o && st.r7[idx] < st.r7[idx - 1]) sd0 = -1;
                if (sd0 != 0)
                {
                    if (st.hasPos) { st.lastSig = idx; continue; }
                    if (useV6)
                    {
                        if ((1.8 * st.bbS[idx] / eff) < 1.6) continue;
                        if ((sd0 == 1 && b.c < st.e200[idx]) || (sd0 == -1 && b.c > st.e200[idx])) continue;
                    }
                    st.lastSig = idx;
                    double sigSl = sd0 == 1 ? (b.c - 2.0 * eff) : (b.c + 2.0 * eff);
                    double entPx = st.b[idx + 1].o, dist = sd0 == 1 ? (entPx - sigSl) : (sigSl - entPx);
                    if (dist <= 0.0 || dist > 4.0 * eff) continue;
                    double curEq = Math.Max(100.0, mtm), rd = curEq * 0.01, q = Math.Min(rd / dist, (curEq * 0.25) / (entPx * (1.0 + FEE)));
                    if (q <= 0.0 || gn + q * entPx > curEq * 3.0) { skip++; continue; }
                    double ef = q * entPx * FEE; cashEq -= ef;
                    st.hasPos = true; st.pdir = sd0; st.eb = idx + 1; st.ent = entPx; st.qty = q;
                    st.curSl = sigSl; st.tp1 = sd0 == 1 ? (entPx + 1.15 * dist) : (entPx - 1.15 * dist);
                    st.rDol = rd; st.rpnl = -ef; gn += q * entPx; ac++;
                }
            }

            unreal = 0.0; ac = 0;
            foreach (var st in sts) if (st.hasPos) { ac++; unreal += st.pdir == 1 ? st.qty * (st.lastPx - st.ent) : st.qty * (st.ent - st.lastPx); }
            mtm = cashEq + unreal;
            if (mtm > peak) peak = mtm;
            double dd = (peak - mtm) / peak * 100.0; if (dd > maxDd) maxDd = dd;
            if (ac > maxC) maxC = ac;
            var dt = epoch.AddMilliseconds(ts);
            dEq[dt.Year * 10000 + dt.Month * 100 + dt.Day] = mtm;
            int y = dt.AddHours(8).Year;
            if (!yrEq.ContainsKey(y)) yrEq[y] = new double[] { mtm, mtm };
            else yrEq[y][1] = mtm;
        }
        foreach (var st in sts) if (st.hasPos)
        {
            double lx = st.b[st.b.Length - 1].c;
            double net = (st.pdir == 1 ? st.qty * (lx - st.ent) : st.qty * (st.ent - lx)) - st.qty * lx * FEE;
            cashEq += net; st.rpnl += net; totN++; if (st.rpnl > 0) { totW++; gw += st.rpnl; } else gl -= st.rpnl; sumR += st.rpnl / st.rDol;
        }

        double ret = (cashEq / initEq - 1.0) * 100.0, days = (tl[tl.Count - 1] - tl[0]) / 86400000.0;
        double cagr = (Math.Pow(Math.Max(0.01, cashEq / initEq), 365.0 / days) - 1.0) * 100.0;
        double calmar = cagr / Math.Max(0.05, maxDd);
        var dv = new List<double>(dEq.Values); var dr = new List<double>();
        for (int i = 1; i < dv.Count; i++) if (dv[i - 1] > 0) dr.Add((dv[i] - dv[i - 1]) / dv[i - 1]);
        double mn = 0; foreach (double r in dr) mn += r; mn /= Math.Max(1, dr.Count);
        double vs = 0; foreach (double r in dr) vs += (r - mn) * (r - mn);
        double sd = dr.Count > 1 ? Math.Sqrt(vs / (dr.Count - 1)) : 1.0;
        double sh = sd > 0 ? (mn / sd) * Math.Sqrt(365.0) : 0.0;

        var yrRets = new List<Dictionary<string, object>>();
        double prevEnd = initEq;
        foreach (var kv in yrEq)
        {
            double rPct = prevEnd > 0 ? ((kv.Value[1] - prevEnd) / prevEnd * 100.0) : 0.0;
            prevEnd = kv.Value[1];
            var yd = new Dictionary<string, object>();
            yd["year"] = kv.Key; yd["retPct"] = Math.Round(rPct, 2);
            yrRets.Add(yd);
        }

        Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
            "PORT {0,-28} | N={1,4}(sk={2}) WR={3,4:F1}% PF={4,4:F2} Ret={5,7:+0.00;-0.00}% CAGR={6,5:+0.0;-0.0}% MaxDD={7,5:F2}% Calmar={8,5:F2} Sharpe={9,4:F2} MaxPos={10,2}",
            portName, totN, skip, totN > 0 ? totW * 100.0 / totN : 0, gl > 0 ? gw / gl : 99, ret, cagr, maxDd, calmar, sh, maxC));

        var res = new Dictionary<string, object>();
        res["portName"] = portName; res["days"] = Math.Round(days, 1);
        res["n"] = totN; res["wr"] = Math.Round(totN > 0 ? totW * 100.0 / totN : 0, 1);
        res["pf"] = Math.Round(Math.Min(99.0, gl > 0 ? gw / gl : 99), 2);
        res["totalRetPct"] = Math.Round(ret, 2); res["cagrPct"] = Math.Round(cagr, 1);
        res["maxDdPct"] = Math.Round(maxDd, 2); res["calmar"] = Math.Round(calmar, 2);
        res["sharpe"] = Math.Round(sh, 2); res["maxConcurrent"] = maxC; res["byYear"] = yrRets;
        return res;
    }

    public static void MainRun(string dataDir, string metaJson, string outJsonPath)
    {
        var ser = new JavaScriptSerializer();
        ser.MaxJsonLength = 67108864;
        var mo = ser.Deserialize<Dictionary<string, object>>(metaJson);
        var crMeta = (System.Collections.ArrayList)mo["cryptoItems"];
        var usMeta = (System.Collections.ArrayList)mo["usItems"];

        // ==================== MODULE 1: CRYPTO 5.9Y 4H ====================
        Console.WriteLine("==== [1] 加密主流 10 币 5.9 年跨牛熊 4H 压力测试 (2021-01 ~ 2026-12) ====");
        var crBarsMap = new Dictionary<string, Bar[]>();
        var crDailyMap = new Dictionary<string, Bar[]>();
        var crInfo = new List<Dictionary<string, string>>();
        foreach (Dictionary<string, object> m in crMeta)
        {
            string sym = (string)m["symbol"], cn = (string)m["cnName"], f = (string)m["csv4h"];
            var b4 = LoadCsv(Path.Combine(dataDir, f));
            crBarsMap[sym] = b4;
            crDailyMap[sym] = AggregateDailyFrom4H(b4);
            var d = new Dictionary<string, string>(); d["sym"] = sym; d["cn"] = cn;
            crInfo.Add(d);
        }

        var crVariants = new Dictionary<string, RunCfg>();
        crVariants["CR_V4_BASE"]  = new RunCfg { warmup = 300, bbLen = 20, bbMult = 1.8, rsiCut = 30, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.2, minBbwAtr = 0.0, useEffAtr = false, skipWeekend = false, shieldE200 = false, splitEnabled = false, round1Cooldown = true, macroByWeek = false };
        crVariants["CR_ONLY_A1"]  = new RunCfg { warmup = 300, bbLen = 20, bbMult = 1.8, rsiCut = 30, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.2, minBbwAtr = 1.6, useEffAtr = false, skipWeekend = false, shieldE200 = false, splitEnabled = false, round1Cooldown = true, macroByWeek = false };
        crVariants["CR_ONLY_E200"]= new RunCfg { warmup = 300, bbLen = 20, bbMult = 1.8, rsiCut = 30, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.2, minBbwAtr = 0.0, useEffAtr = false, skipWeekend = false, shieldE200 = true,  splitEnabled = false, round1Cooldown = true, macroByWeek = false };
        crVariants["CR_V6_FULL"]  = new RunCfg { warmup = 300, bbLen = 20, bbMult = 1.8, rsiCut = 30, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.2, minBbwAtr = 1.6, useEffAtr = false, skipWeekend = false, shieldE200 = true,  splitEnabled = false, round1Cooldown = true, macroByWeek = false };

        var crSummaryOut = new List<Dictionary<string, object>>();
        List<SymSummary> crV6PerSym = null;
        List<SymSummary> crV4PerSym = null;

        foreach (var kv in crVariants)
        {
            var list = new List<SymSummary>();
            foreach (var info in crInfo)
                list.Add(SimulateOne(info["sym"], "crypto", info["cn"], crBarsMap[info["sym"]], crDailyMap[info["sym"]], kv.Value));
            crSummaryOut.Add(SummarizeGroup(kv.Key, list, 3));
            if (kv.Key == "CR_V6_FULL") crV6PerSym = list;
            if (kv.Key == "CR_V4_BASE") crV4PerSym = list;
        }

        Console.WriteLine("\n-- 加密 10 币按年份穿越明细 (CR_V4_BASE vs CR_V6_FULL) --");
        var crV6SummaryDict = crSummaryOut[3];
        var crV4SummaryDict = crSummaryOut[0];
        var v4Yrs = (List<Dictionary<string, object>>)crV4SummaryDict["byYear"];
        var v6Yrs = (List<Dictionary<string, object>>)crV6SummaryDict["byYear"];
        foreach (var y6 in v6Yrs)
        {
            int yr = (int)y6["year"];
            Dictionary<string, object> y4 = null;
            foreach (var yy in v4Yrs) if ((int)yy["year"] == yr) { y4 = yy; break; }
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "  {0}年 | V4基线: n={1,3} WR={2,4:F1}% PF={3,4:F2} SumR={4,6:+0.0;-0.0}R | V6新版: n={5,3} WR={6,4:F1}% PF={7,4:F2} SumR={8,6:+0.0;-0.0}R",
                yr, y4["n"], y4["wr"], y4["pf"], y4["sumR"], y6["n"], y6["wr"], y6["pf"], y6["sumR"]));
        }

        Console.WriteLine("\n-- 加密 10 币逐币 5.9 年 V6 明细 --");
        var crSymListJson = new List<Dictionary<string, object>>();
        foreach (var s in crV6PerSym)
        {
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "  {0,-9}({1,-5}) bars={2,5} | n={3,3} WR={4,4:F1}% PF={5,4:F2} Ret={6,6:+0.00;-0.00}% DD={7,5:F2}% SumR={8,6:+0.0;-0.0} ExTop2={9,6:+0.0;-0.0} | 多:{10,2}/{11,2} 空:{12,2}/{13,2} | p={14:F4}",
                s.sym, s.cn, s.bars, s.n, s.wr, s.pf, s.retPct, s.maxDdPct, s.sumR, s.exTop2R, s.lw, s.ln, s.sw, s.sn, s.pBinom));
            var sd = new Dictionary<string, object>();
            sd["sym"] = s.sym; sd["cn"] = s.cn; sd["bars"] = s.bars; sd["days"] = s.days;
            sd["n"] = s.n; sd["wr"] = s.wr; sd["pf"] = s.pf; sd["expR"] = s.expR;
            sd["retPct"] = s.retPct; sd["maxDdPct"] = s.maxDdPct; sd["sumR"] = s.sumR; sd["exTop2R"] = s.exTop2R;
            sd["longW"] = s.lw; sd["longN"] = s.ln; sd["shortW"] = s.sw; sd["shortN"] = s.sn; sd["pBinom"] = s.pBinom;
            sd["yearR"] = s.yearR;
            crSymListJson.Add(sd);
        }

        Console.WriteLine("\n-- 加密 5.9 年共享账户并发组合对比 --");
        var crPortOut = new List<Dictionary<string, object>>();
        var p6 = new List<string> { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "AVAXUSDT", "LINKUSDT" };
        var p8 = new List<string> { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "AVAXUSDT", "LINKUSDT", "XRPUSDT", "DOGEUSDT" };
        var p10 = new List<string> { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "AVAXUSDT", "LINKUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "SUIUSDT" };
        crPortOut.Add(RunCryptoPortfolio("原6币·5.9年 V4基线", p6, crBarsMap, false));
        crPortOut.Add(RunCryptoPortfolio("原6币·5.9年 V6新版", p6, crBarsMap, true));
        crPortOut.Add(RunCryptoPortfolio("8币含XRP/DOGE·5.9年 V4基线", p8, crBarsMap, false));
        crPortOut.Add(RunCryptoPortfolio("8币含XRP/DOGE·5.9年 V6新版", p8, crBarsMap, true));
        crPortOut.Add(RunCryptoPortfolio("全10币·5.9年 V4基线", p10, crBarsMap, false));
        crPortOut.Add(RunCryptoPortfolio("全10币·5.9年 V6新版", p10, crBarsMap, true));

        // ==================== MODULE 2: US 20 + ETF 8 (~2.9Y 4H) ====================
        Console.WriteLine("\n==== [2] 美股 20 正股 + 8 ETF 近 2.9 年 4H 验真 (2024-01 ~ 2026-12, 外挂6年日线) ====");
        var us4hMap = new Dictionary<string, Bar[]>();
        var us1dMap = new Dictionary<string, Bar[]>();
        var usWkMap = new Dictionary<string, Bar[]>();
        var usListInfo = new List<Dictionary<string, string>>();
        foreach (Dictionary<string, object> m in usMeta)
        {
            string sym = (string)m["symbol"], grp = (string)m["group"], cn = (string)m["cnName"];
            string f4 = (string)m["csv4h"], f1 = (string)m["csv1d"];
            us4hMap[sym] = LoadCsv(Path.Combine(dataDir, f4));
            var d1 = LoadCsv(Path.Combine(dataDir, f1));
            us1dMap[sym] = d1;
            usWkMap[sym] = AggregateWeeklyFromDaily(d1);
            var d = new Dictionary<string, string>(); d["sym"] = sym; d["grp"] = grp; d["cn"] = cn;
            usListInfo.Add(d);
        }

        var usCfgs = new Dictionary<string, RunCfg>();
        usCfgs["US_V4_BASE"] = new RunCfg { warmup = 200, bbLen = 42, bbMult = 1.8, rsiCut = 35, slMult = 2.5, minBarRatio = 0.35, maxBodyMult = 2.4, minBbwAtr = 0.0, useEffAtr = true, skipWeekend = true, shieldE200 = false, splitEnabled = true, round1Cooldown = false, macroByWeek = false };
        usCfgs["US_V6_BB42"] = new RunCfg { warmup = 200, bbLen = 42, bbMult = 1.8, rsiCut = 35, slMult = 2.5, minBarRatio = 0.35, maxBodyMult = 2.4, minBbwAtr = 1.6, useEffAtr = true, skipWeekend = true, shieldE200 = false, splitEnabled = true, round1Cooldown = false, macroByWeek = false };
        usCfgs["US_V6_BB24"] = new RunCfg { warmup = 200, bbLen = 24, bbMult = 1.8, rsiCut = 35, slMult = 2.5, minBarRatio = 0.35, maxBodyMult = 2.4, minBbwAtr = 1.6, useEffAtr = true, skipWeekend = true, shieldE200 = false, splitEnabled = true, round1Cooldown = false, macroByWeek = false };

        var us4hOut = new List<Dictionary<string, object>>();
        List<SymSummary> us4hV6Bb42 = null;
        foreach (var kv in usCfgs)
        {
            var lAll = new List<SymSummary>(); var lUs = new List<SymSummary>(); var lEtf = new List<SymSummary>();
            foreach (var info in usListInfo)
            {
                var r = SimulateOne(info["sym"], info["grp"], info["cn"], us4hMap[info["sym"]], us1dMap[info["sym"]], kv.Value);
                lAll.Add(r);
                if (info["grp"] == "us") lUs.Add(r); else lEtf.Add(r);
            }
            us4hOut.Add(SummarizeGroup(kv.Key + "_28合", lAll, 3));
            us4hOut.Add(SummarizeGroup(kv.Key + "_正股20", lUs, 3));
            us4hOut.Add(SummarizeGroup(kv.Key + "_ETF8",  lEtf, 3));
            if (kv.Key == "US_V6_BB42") us4hV6Bb42 = lAll;
        }

        Console.WriteLine("\n-- 美股 20 + ETF 8 近 2.9 年 4H 逐票明细 (US_V6_BB42) --");
        var us4hSymJson = new List<Dictionary<string, object>>();
        foreach (var s in us4hV6Bb42)
        {
            Console.WriteLine(string.Format(CultureInfo.InvariantCulture,
                "  [{0,-3}] {1,-9}({2,-6}) | n={3,2} WR={4,4:F1}% PF={5,5:F2} Ret={6,6:+0.00;-0.00}% DD={7,4:F2}% SumR={8,6:+0.0;-0.0} | 多:{9,2}/{10,2} 空:{11,2}/{12,2} | p={13:F3}",
                s.grp.ToUpper(), s.sym, s.cn, s.n, s.wr, s.pf, s.retPct, s.maxDdPct, s.sumR, s.lw, s.ln, s.sw, s.sn, s.pBinom));
            var sd = new Dictionary<string, object>();
            sd["sym"] = s.sym; sd["grp"] = s.grp; sd["cn"] = s.cn; sd["bars"] = s.bars; sd["days"] = s.days;
            sd["n"] = s.n; sd["wr"] = s.wr; sd["pf"] = s.pf; sd["expR"] = s.expR;
            sd["retPct"] = s.retPct; sd["maxDdPct"] = s.maxDdPct; sd["sumR"] = s.sumR; sd["pBinom"] = s.pBinom;
            sd["longW"] = s.lw; sd["longN"] = s.ln; sd["shortW"] = s.sw; sd["shortN"] = s.sn;
            sd["yearR"] = s.yearR;
            us4hSymJson.Add(sd);
        }

        // ==================== MODULE 3: US 20 + ETF 8 (6Y DAILY STRESS TEST) ====================
        Console.WriteLine("\n==== [3] 美股 20 + ETF 8 六年跨牛熊日线压力测试 (2021-09 ~ 2026-12, 周线大方向) ====");
        var us1dCfgs = new Dictionary<string, RunCfg>();
        us1dCfgs["US1D_V4_BASE"] = new RunCfg { warmup = 200, bbLen = 20, bbMult = 1.8, rsiCut = 35, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.4, minBbwAtr = 0.0, useEffAtr = false, skipWeekend = false, shieldE200 = false, splitEnabled = true, round1Cooldown = false, macroByWeek = true };
        us1dCfgs["US1D_V6_A1"]   = new RunCfg { warmup = 200, bbLen = 20, bbMult = 1.8, rsiCut = 35, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.4, minBbwAtr = 1.6, useEffAtr = false, skipWeekend = false, shieldE200 = false, splitEnabled = true, round1Cooldown = false, macroByWeek = true };
        us1dCfgs["US1D_V6_FULL"] = new RunCfg { warmup = 200, bbLen = 20, bbMult = 1.8, rsiCut = 35, slMult = 2.0, minBarRatio = 0.0, maxBodyMult = 2.4, minBbwAtr = 1.6, useEffAtr = false, skipWeekend = false, shieldE200 = true,  splitEnabled = true, round1Cooldown = false, macroByWeek = true };

        var us1dOut = new List<Dictionary<string, object>>();
        foreach (var kv in us1dCfgs)
        {
            var lAll = new List<SymSummary>(); var lUs = new List<SymSummary>(); var lEtf = new List<SymSummary>();
            foreach (var info in usListInfo)
            {
                var r = SimulateOne(info["sym"], info["grp"], info["cn"], us1dMap[info["sym"]], usWkMap[info["sym"]], kv.Value);
                lAll.Add(r);
                if (info["grp"] == "us") lUs.Add(r); else lEtf.Add(r);
            }
            us1dOut.Add(SummarizeGroup(kv.Key + "_28合", lAll, 5));
            us1dOut.Add(SummarizeGroup(kv.Key + "_正股20", lUs, 5));
            us1dOut.Add(SummarizeGroup(kv.Key + "_ETF8",  lEtf, 5));
        }

        var root = new Dictionary<string, object>();
        root["generatedAtBjt"] = DateTime.UtcNow.AddHours(8).ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture);
        root["cryptoSummaries"] = crSummaryOut;
        root["cryptoPerSymbol"] = crSymListJson;
        root["cryptoPortfolios"] = crPortOut;
        root["us4hSummaries"] = us4hOut;
        root["us4hPerSymbol"] = us4hSymJson;
        root["us1dSummaries"] = us1dOut;

        File.WriteAllText(outJsonPath, ser.Serialize(root), new UTF8Encoding(false));
        Console.WriteLine("\nLONGTERM_BACKTEST_DONE -> " + outJsonPath);
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies "System.Web.Extensions"
[V6LongTermEngine]::MainRun($DataDir, $metaRaw, $OutJson)
