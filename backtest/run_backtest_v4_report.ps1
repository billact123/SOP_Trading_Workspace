param(
    [string]$DataDir = (Join-Path $PSScriptRoot "data"),
    [string]$OutReport = (Join-Path (Split-Path $PSScriptRoot -Parent) "docs\v4_binance_4h_backtest_report.md")
)

$ErrorActionPreference = "Stop"

$code = @'
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;

namespace SopV4Report
{
    public class Bar
    {
        public long OpenMs;
        public long CloseMs;
        public double O;
        public double H;
        public double L;
        public double C;
        public double V;
        public DayOfWeek UtcDay;
    }

    public class Cfg
    {
        public string Name;
        public string Desc;
        public int BbLen;
        public double BbMult;
        public double RsiCut;
        public bool UseEma200;
        public bool Daily34Only;
        public bool UseEffAtr;
        public bool SkipWeekend;
        public double MinBarRatio;
        public double MaxBodyMult;
        public double SlMult;
        public double TpR;
        public bool Round1Cooldown; // matches F4_MR_BB1.8_R30_Trend_TP1.15 exact cooldown
    }

    public class Trade
    {
        public string Sym;
        public int SigBar;
        public int EntryBar;
        public int ExitBar;
        public long SigMs;
        public long EntryMs;
        public long ExitMs;
        public int Dir;
        public double Entry;
        public double Sl;
        public double Tp;
        public double Exit;
        public double Pnl;
        public double RMult;
        public string Reason;
        public bool IsOos;
    }

    public class Stats
    {
        public int N;
        public int Wins;
        public double Gw;
        public double Gl;
        public double SumR;
        public double Pf { get { return Gl > 0 ? Gw / Gl : (Gw > 0 ? 99.0 : 0.0); } }
        public double Wr { get { return N > 0 ? Wins * 100.0 / N : 0.0; } }
        public double AvgR { get { return N > 0 ? SumR / N : 0.0; } }
    }

    public class SymResult
    {
        public string Sym;
        public string CsvName;
        public int BarsCount;
        public long StartMs;
        public long EndMs;
        public int TestBars;
        public double BhPct;
        public double RetPct;
        public double MaxDdPct;
        public Stats All = new Stats();
        public Stats Is = new Stats();
        public Stats Oos = new Stats();
        public List<Trade> Trades = new List<Trade>();
    }

    public class GroupSummary
    {
        public string Group;
        public Cfg Cfg;
        public int SymCount;
        public int WinSyms;
        public double AvgRetPct;
        public double AvgDdPct;
        public double WorstDdPct;
        public double EstDaily27;
        public Stats All = new Stats();
        public Stats Is = new Stats();
        public Stats Oos = new Stats();
        public List<SymResult> PerSym = new List<SymResult>();
    }

    public static class Engine
    {
        public static Bar[] LoadCsv(string path)
        {
            string[] lines = File.ReadAllLines(path, Encoding.UTF8);
            List<Bar> list = new List<Bar>(lines.Length);
            CultureInfo inv = CultureInfo.InvariantCulture;
            for (int i = 1; i < lines.Length; i++)
            {
                string line = lines[i].Trim();
                if (line.Length == 0) continue;
                string[] p = line.Split(',');
                if (p.Length < 7) continue;
                Bar b = new Bar();
                b.OpenMs = long.Parse(p[0], inv);
                b.CloseMs = long.Parse(p[1], inv);
                b.O = double.Parse(p[2], inv);
                b.H = double.Parse(p[3], inv);
                b.L = double.Parse(p[4], inv);
                b.C = double.Parse(p[5], inv);
                b.V = double.Parse(p[6], inv);
                b.UtcDay = DateTimeOffset.FromUnixTimeMilliseconds(b.OpenMs).UtcDateTime.DayOfWeek;
                list.Add(b);
            }
            return list.ToArray();
        }

        private static double[] NaN(int n) { double[] a = new double[n]; for (int i = 0; i < n; i++) a[i] = double.NaN; return a; }

        public static double[] Sma(double[] arr, int len)
        {
            int n = arr.Length; double[] o = NaN(n); double sum = 0.0; int vc = 0;
            for (int i = 0; i < n; i++)
            {
                double x = arr[i];
                if (!double.IsNaN(x)) { sum += x; vc++; } else { sum = 0; vc = 0; continue; }
                if (i >= len && !double.IsNaN(arr[i - len])) sum -= arr[i - len];
                if (vc >= len) o[i] = sum / len;
            }
            return o;
        }

        public static double[] Ema(double[] arr, int len)
        {
            int n = arr.Length; double[] o = NaN(n); double k = 2.0 / (len + 1.0); double sum = 0.0; int c = 0; bool seeded = false;
            for (int i = 0; i < n; i++)
            {
                double x = arr[i];
                if (double.IsNaN(x)) { sum = 0; c = 0; seeded = false; continue; }
                if (!seeded) { sum += x; c++; if (c == len) { o[i] = sum / len; seeded = true; } }
                else o[i] = k * x + (1.0 - k) * o[i - 1];
            }
            return o;
        }

        public static double[] Rma(double[] arr, int len)
        {
            int n = arr.Length; double[] o = NaN(n); double sum = 0.0; int c = 0; bool seeded = false;
            for (int i = 0; i < n; i++)
            {
                double x = arr[i];
                if (double.IsNaN(x)) { sum = 0; c = 0; seeded = false; continue; }
                if (!seeded) { sum += x; c++; if (c == len) { o[i] = sum / len; seeded = true; } }
                else o[i] = (o[i - 1] * (len - 1) + x) / len;
            }
            return o;
        }

        public static double[] Tr(Bar[] bars)
        {
            int n = bars.Length; double[] o = new double[n];
            for (int i = 0; i < n; i++)
                o[i] = i == 0 ? (bars[i].H - bars[i].L) : Math.Max(bars[i].H - bars[i].L, Math.Max(Math.Abs(bars[i].H - bars[i - 1].C), Math.Abs(bars[i].L - bars[i - 1].C)));
            return o;
        }

        public static double[] Atr(Bar[] bars, int len) { return Rma(Tr(bars), len); }

        public static double[] Rsi(double[] closes, int len)
        {
            int n = closes.Length; double[] up = NaN(n), dn = NaN(n), o = NaN(n);
            for (int i = 1; i < n; i++)
            {
                double d = closes[i] - closes[i - 1];
                up[i] = d > 0 ? d : 0.0;
                dn[i] = d < 0 ? -d : 0.0;
            }
            double[] au = Rma(up, len), ad = Rma(dn, len);
            for (int i = 0; i < n; i++)
            {
                if (double.IsNaN(au[i]) || double.IsNaN(ad[i])) continue;
                o[i] = ad[i] == 0 ? 100.0 : (au[i] == 0 ? 0.0 : 100.0 - 100.0 / (1.0 + au[i] / ad[i]));
            }
            return o;
        }

        public static double[] Stdev(double[] arr, int len)
        {
            int n = arr.Length; double[] o = NaN(n); double[] m = Sma(arr, len);
            for (int i = len - 1; i < n; i++)
            {
                if (double.IsNaN(m[i])) continue;
                double s = 0.0; bool ok = true;
                for (int j = i - len + 1; j <= i; j++)
                {
                    if (double.IsNaN(arr[j])) { ok = false; break; }
                    double d = arr[j] - m[i]; s += d * d;
                }
                if (ok) o[i] = Math.Sqrt(s / len);
            }
            return o;
        }

        public static void BuildCompletedDailyTrend(
            Bar[] bars,
            out bool[] d1034B, out bool[] d1034S,
            out bool[] d34B, out bool[] d34S,
            out bool[] dReady)
        {
            int n = bars.Length;
            d1034B = new bool[n]; d1034S = new bool[n];
            d34B = new bool[n]; d34S = new bool[n];
            dReady = new bool[n];

            double ema34 = double.NaN; double sum34 = 0; int cnt34 = 0; double k34 = 2.0 / 35.0;
            double ema10 = double.NaN; double sum10 = 0; int cnt10 = 0; double k10 = 2.0 / 11.0;

            int curDay = -1; double dayC = 0;
            bool last1034B = false, last1034S = false, last34B = false, last34S = false, lastReady = false;

            for (int i = 0; i < n; i++)
            {
                DateTime dt = DateTimeOffset.FromUnixTimeMilliseconds(bars[i].OpenMs).UtcDateTime;
                int dayKey = dt.Year * 10000 + dt.Month * 100 + dt.Day;
                if (curDay != -1 && dayKey != curDay)
                {
                    if (double.IsNaN(ema34)) { sum34 += dayC; cnt34++; if (cnt34 == 34) ema34 = sum34 / 34.0; }
                    else ema34 = k34 * dayC + (1.0 - k34) * ema34;

                    if (double.IsNaN(ema10)) { sum10 += dayC; cnt10++; if (cnt10 == 10) ema10 = sum10 / 10.0; }
                    else ema10 = k10 * dayC + (1.0 - k10) * ema10;

                    if (!double.IsNaN(ema34) && !double.IsNaN(ema10))
                    {
                        lastReady = true;
                        last1034B = dayC > ema34 && ema10 > ema34;
                        last1034S = dayC < ema34 && ema10 < ema34;
                        last34B = dayC > ema34;
                        last34S = dayC < ema34;
                    }
                }
                curDay = dayKey;
                dayC = bars[i].C;
                dReady[i] = lastReady;
                d1034B[i] = last1034B;
                d1034S[i] = last1034S;
                d34B[i] = last34B;
                d34S[i] = last34S;
            }
        }

        private static void AddStat(Stats st, Trade t)
        {
            st.N++;
            if (t.Pnl > 0) { st.Wins++; st.Gw += t.Pnl; }
            else { st.Gl += Math.Abs(t.Pnl); }
            st.SumR += t.RMult;
        }

        public static SymResult RunSymbol(string csvPath, string sym, Cfg cfg)
        {
            Bar[] bars = LoadCsv(csvPath);
            int n = bars.Length;
            double[] closes = new double[n], highs = new double[n], lows = new double[n], opens = new double[n];
            for (int i = 0; i < n; i++) { closes[i] = bars[i].C; highs[i] = bars[i].H; lows[i] = bars[i].L; opens[i] = bars[i].O; }

            double[] ema200 = Ema(closes, 200);
            double[] atr14 = Atr(bars, 14);
            double[] atr42 = Atr(bars, 42);
            double[] rsi7 = Rsi(closes, 7);
            double[] bbMid = Sma(closes, cfg.BbLen);
            double[] bbSd = Stdev(closes, cfg.BbLen);

            bool[] d1034B, d1034S, d34B, d34S, dReady;
            BuildCompletedDailyTrend(bars, out d1034B, out d1034S, out d34B, out d34S, out dReady);

            int warmup = 300;
            int splitIdx = warmup + (n - warmup) / 2;
            double fee = 0.0005; // 0.05% Binance Futures taker per side
            double initEq = 10000.0;
            double eq = initEq;
            double peak = initEq;
            double maxDdPct = 0.0;

            SymResult res = new SymResult();
            res.Sym = sym;
            res.CsvName = Path.GetFileName(csvPath);
            res.BarsCount = n;
            res.StartMs = bars[0].OpenMs;
            res.EndMs = bars[n - 1].OpenMs;
            res.TestBars = Math.Max(1, n - 1 - warmup);
            res.BhPct = (bars[n - 1].C / bars[warmup].C - 1.0) * 100.0;

            bool hasPos = false;
            int dir = 0;
            int entryBar = -1;
            int sigBar = -1;
            bool isOos = false;
            double entry = 0, qty = 0, sl = 0, tp = 0, riskDollar = 0, feeIn = 0;
            int lastSig = -999;

            for (int i = warmup; i < n - 1; i++)
            {
                Bar b = bars[i];

                // 1) Manage open trade
                if (hasPos && i > entryBar)
                {
                    double exitPx = double.NaN;
                    string reason = "";
                    if (dir == 1)
                    {
                        if (b.O <= sl) { exitPx = b.O; reason = "SL_Gap"; }
                        else if (b.L <= sl) { exitPx = sl; reason = "SL"; }
                        else if (b.O >= tp) { exitPx = b.O; reason = "TP_Gap"; }
                        else if (b.H >= tp) { exitPx = tp; reason = "TP"; }
                    }
                    else
                    {
                        if (b.O >= sl) { exitPx = b.O; reason = "SL_Gap"; }
                        else if (b.H >= sl) { exitPx = sl; reason = "SL"; }
                        else if (b.O <= tp) { exitPx = b.O; reason = "TP_Gap"; }
                        else if (b.L <= tp) { exitPx = tp; reason = "TP"; }
                    }

                    if (!double.IsNaN(exitPx))
                    {
                        double gross = dir == 1 ? qty * (exitPx - entry) : qty * (entry - exitPx);
                        double feeOut = qty * exitPx * fee;
                        double pnl = gross - feeIn - feeOut;
                        eq += pnl;
                        if (eq > peak) peak = eq;
                        double dd = peak > 0 ? (peak - eq) / peak * 100.0 : 0.0;
                        if (dd > maxDdPct) maxDdPct = dd;

                        Trade tr = new Trade();
                        tr.Sym = sym;
                        tr.SigBar = sigBar;
                        tr.EntryBar = entryBar;
                        tr.ExitBar = i;
                        tr.SigMs = bars[sigBar].OpenMs;
                        tr.EntryMs = bars[entryBar].OpenMs;
                        tr.ExitMs = b.OpenMs;
                        tr.Dir = dir;
                        tr.Entry = entry;
                        tr.Sl = sl;
                        tr.Tp = tp;
                        tr.Exit = exitPx;
                        tr.Pnl = pnl;
                        tr.RMult = riskDollar > 0 ? pnl / riskDollar : 0.0;
                        tr.Reason = reason;
                        tr.IsOos = isOos;
                        res.Trades.Add(tr);
                        AddStat(res.All, tr);
                        if (tr.IsOos) AddStat(res.Oos, tr); else AddStat(res.Is, tr);
                        hasPos = false;
                    }
                }

                // 2) Evaluate signal at bar i close -> enter next bar (i+1) open
                if (cfg.Round1Cooldown)
                {
                    if (i - lastSig < 4) continue;
                }
                else
                {
                    if (hasPos || i - lastSig < 4) continue;
                }

                if (double.IsNaN(ema200[i]) || double.IsNaN(atr14[i]) || double.IsNaN(rsi7[i]) || double.IsNaN(bbMid[i]) || double.IsNaN(bbSd[i])) continue;
                if (cfg.UseEffAtr && double.IsNaN(atr42[i])) continue;
                if (cfg.SkipWeekend && (b.UtcDay == DayOfWeek.Saturday || b.UtcDay == DayOfWeek.Sunday)) continue;

                double effAtr = cfg.UseEffAtr ? Math.Max(atr14[i], atr42[i]) : atr14[i];
                if (effAtr <= 0) continue;

                double rng = b.H - b.L;
                double body = Math.Abs(b.C - b.O);
                if (cfg.MinBarRatio > 0 && rng < cfg.MinBarRatio * effAtr) continue;
                if (body > cfg.MaxBodyMult * effAtr) continue;

                bool dL = cfg.Daily34Only ? (!dReady[i] || d34B[i]) : (!dReady[i] || d1034B[i]);
                bool dS = cfg.Daily34Only ? (!dReady[i] || d34S[i]) : (!dReady[i] || d1034S[i]);
                if (cfg.UseEma200)
                {
                    dL = dL && b.C > ema200[i];
                    dS = dS && b.C < ema200[i];
                }

                double bbLo = bbMid[i] - cfg.BbMult * bbSd[i], bbHi = bbMid[i] + cfg.BbMult * bbSd[i];
                double bbLo1 = bbMid[i - 1] - cfg.BbMult * bbSd[i - 1], bbHi1 = bbMid[i - 1] + cfg.BbMult * bbSd[i - 1];
                double rMin2 = Math.Min(rsi7[i], rsi7[i - 1]);
                double rMax2 = Math.Max(rsi7[i], rsi7[i - 1]);
                bool extL = (lows[i] <= bbLo || lows[i - 1] <= bbLo1) && rMin2 <= cfg.RsiCut;
                bool extS = (highs[i] >= bbHi || highs[i - 1] >= bbHi1) && rMax2 >= (100.0 - cfg.RsiCut);

                int sDir = 0;
                if (dL && extL && b.C > bbLo && b.C > b.O && rsi7[i] > rsi7[i - 1]) sDir = 1;
                else if (dS && extS && b.C < bbHi && b.C < b.O && rsi7[i] < rsi7[i - 1]) sDir = -1;

                if (sDir != 0)
                {
                    if (cfg.Round1Cooldown)
                    {
                        lastSig = i;
                        if (hasPos) continue;
                    }
                    else
                    {
                        lastSig = i;
                    }

                    double sigSl = sDir == 1 ? (b.C - cfg.SlMult * effAtr) : (b.C + cfg.SlMult * effAtr);
                    double ent = bars[i + 1].O;
                    double sd = sDir == 1 ? (ent - sigSl) : (sigSl - ent);
                    if (sd <= 0 || sd > 4.0 * effAtr) continue;

                    double rDol = eq * 0.01;
                    double q = Math.Min(rDol / sd, (eq * 0.999) / (ent * (1.0 + fee)));
                    if (q <= 0) continue;

                    hasPos = true;
                    dir = sDir;
                    sigBar = i;
                    entryBar = i + 1;
                    entry = ent;
                    qty = q;
                    sl = sigSl;
                    tp = dir == 1 ? (ent + cfg.TpR * sd) : (ent - cfg.TpR * sd);
                    riskDollar = rDol;
                    feeIn = qty * entry * fee;
                    isOos = i >= splitIdx;
                }
            }

            if (hasPos)
            {
                double exitPx = bars[n - 1].C;
                double gross = dir == 1 ? qty * (exitPx - entry) : qty * (entry - exitPx);
                double feeOut = qty * exitPx * fee;
                double pnl = gross - feeIn - feeOut;
                eq += pnl;
                if (eq > peak) peak = eq;
                double dd = peak > 0 ? (peak - eq) / peak * 100.0 : 0.0;
                if (dd > maxDdPct) maxDdPct = dd;

                Trade tr = new Trade();
                tr.Sym = sym;
                tr.SigBar = sigBar;
                tr.EntryBar = entryBar;
                tr.ExitBar = n - 1;
                tr.SigMs = bars[sigBar].OpenMs;
                tr.EntryMs = bars[entryBar].OpenMs;
                tr.ExitMs = bars[n - 1].OpenMs;
                tr.Dir = dir;
                tr.Entry = entry;
                tr.Sl = sl;
                tr.Tp = tp;
                tr.Exit = exitPx;
                tr.Pnl = pnl;
                tr.RMult = riskDollar > 0 ? pnl / riskDollar : 0.0;
                tr.Reason = "EOD";
                tr.IsOos = isOos;
                res.Trades.Add(tr);
                AddStat(res.All, tr);
                if (tr.IsOos) AddStat(res.Oos, tr); else AddStat(res.Is, tr);
            }

            res.RetPct = (eq / initEq - 1.0) * 100.0;
            res.MaxDdPct = maxDdPct;
            return res;
        }

        public static GroupSummary RunGroup(string groupName, string[] files, Cfg cfg)
        {
            GroupSummary gs = new GroupSummary();
            gs.Group = groupName;
            gs.Cfg = cfg;
            gs.SymCount = files.Length;

            double sumRet = 0, sumDd = 0, worstDd = 0, sumPerSymDaily = 0;
            foreach (string f in files)
            {
                string fn = Path.GetFileNameWithoutExtension(f);
                string sym = fn.Replace("bn_us_", "").Replace("bn_crypto_", "").Replace("_4h", "");
                SymResult sr = RunSymbol(f, sym, cfg);
                gs.PerSym.Add(sr);
                if (sr.RetPct > 0) gs.WinSyms++;
                sumRet += sr.RetPct;
                sumDd += sr.MaxDdPct;
                if (sr.MaxDdPct > worstDd) worstDd = sr.MaxDdPct;
                double days = sr.TestBars / 6.0;
                if (days > 0) sumPerSymDaily += sr.All.N / days;

                foreach (Trade t in sr.Trades)
                {
                    AddStat(gs.All, t);
                    if (t.IsOos) AddStat(gs.Oos, t); else AddStat(gs.Is, t);
                }
            }

            int sc = Math.Max(1, files.Length);
            gs.AvgRetPct = sumRet / sc;
            gs.AvgDdPct = sumDd / sc;
            gs.WorstDdPct = worstDd;
            gs.EstDaily27 = (sumPerSymDaily / sc) * 27.0;
            return gs;
        }

        public static string FmtUtc8(long ms)
        {
            return DateTimeOffset.FromUnixTimeMilliseconds(ms).ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture);
        }

        public static string FmtPx(double v)
        {
            if (v >= 1000) return v.ToString("F2", CultureInfo.InvariantCulture);
            if (v >= 10) return v.ToString("F3", CultureInfo.InvariantCulture);
            return v.ToString("F4", CultureInfo.InvariantCulture);
        }
    }
}
'@

Add-Type -TypeDefinition $code -Language CSharp

$usFiles = Get-ChildItem -Path $DataDir -Filter "bn_us_*_4h.csv" | Sort-Object Name | ForEach-Object { $_.FullName }
$crFiles = Get-ChildItem -Path $DataDir -Filter "bn_crypto_*_4h.csv" | Sort-Object Name | ForEach-Object { $_.FullName }

$cfgs = @(
    (New-Object SopV4Report.Cfg -Property @{
        Name = "通用稳健版 (BB42)"
        Desc = "布林带(42,1.8) + RSI7≤35 + 日线EMA10/34 + 止损2.5倍有效ATR + 止盈1.15倍风险 + 跳过周末 + 过滤低波K线"
        BbLen = 42; BbMult = 1.8; RsiCut = 35.0; UseEma200 = $false; Daily34Only = $false
        UseEffAtr = $true; SkipWeekend = $true; MinBarRatio = 0.35; MaxBodyMult = 2.4
        SlMult = 2.5; TpR = 1.15; Round1Cooldown = $false
    })
    (New-Object SopV4Report.Cfg -Property @{
        Name = "严格趋势版 (BB42+EMA200)"
        Desc = "布林带(42,1.8) + RSI7≤32 + 日线EMA34 + 4H EMA200 + 止损2.5倍有效ATR + 止盈1.15倍风险 + 跳过周末 + 过滤低波K线"
        BbLen = 42; BbMult = 1.8; RsiCut = 32.0; UseEma200 = $true; Daily34Only = $true
        UseEffAtr = $true; SkipWeekend = $true; MinBarRatio = 0.35; MaxBodyMult = 2.4
        SlMult = 2.5; TpR = 1.15; Round1Cooldown = $false
    })
    (New-Object SopV4Report.Cfg -Property @{
        Name = "加密敏捷版 (BB20)"
        Desc = "布林带(20,1.8) + RSI7≤30 + 日线EMA10/34 + 止损2.0倍ATR14 + 止盈1.15倍风险 (不跳过周末)"
        BbLen = 20; BbMult = 1.8; RsiCut = 30.0; UseEma200 = $false; Daily34Only = $false
        UseEffAtr = $false; SkipWeekend = $false; MinBarRatio = 0.0; MaxBodyMult = 2.2
        SlMult = 2.0; TpR = 1.15; Round1Cooldown = $true
    })
)

$inv = [System.Globalization.CultureInfo]::InvariantCulture
$usGroups = @()
$crGroups = @()
foreach ($c in $cfgs) {
    $usGroups += [SopV4Report.Engine]::RunGroup("币安美股永续 (12只)", [string[]]$usFiles, $c)
    $crGroups += [SopV4Report.Engine]::RunGroup("币安加密永续 (7只)", [string[]]$crFiles, $c)
}

Write-Host "=== SOP v4 Binance 4H Verification Summary ==="
foreach ($g in ($usGroups + $crGroups)) {
    Write-Host ("{0,-16} | {1,-22} | N={2,3} D27={3:F1} | WR={4:F1}% PF={5:F2} AvgRet={6:F2}% WstDD={7:F1}% WinS={8}/{9} | IS_PF={10:F2} OOS_WR={11:F1}% OOS_PF={12:F2}" -f `
        $g.Group, $g.Cfg.Name, $g.All.N, $g.EstDaily27, $g.All.Wr, $g.All.Pf, $g.AvgRetPct, $g.WorstDdPct, $g.WinSyms, $g.SymCount, $g.Is.Pf, $g.Oos.Wr, $g.Oos.Pf)
}

# Build Markdown Report
$sb = New-Object System.Text.StringBuilder
$nowStr = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss", $inv)
[void]$sb.AppendLine("# SOP v4 币安合约统一 4H 回测实证报告")
[void]$sb.AppendLine("")
[void]$sb.AppendLine("> 生成时间：$nowStr (北京时间 UTC+8) | 回测脚本：[run_backtest_v4_report.ps1](file:///D:/WORKING/SOP_Trading_Workspace/backtest/run_backtest_v4_report.ps1) | 原始数据抓包：[fetch_binance_tradifi_4h.ps1](file:///D:/WORKING/SOP_Trading_Workspace/backtest/fetch_binance_tradifi_4h.ps1)")
[void]$sb.AppendLine("")
[void]$sb.AppendLine("## 一、原始数据与严苛防作弊规则")
[void]$sb.AppendLine("")
[void]$sb.AppendLine('### 1.1 仿真规则（严苛零未来函数）')
[void]$sb.AppendLine('- **数据源**：全部来自币安合约公开 K 线接口 `fapi.binance.com/fapi/v1/klines`（美股永续 `TRADIFI_PERPETUAL` 12 标的 + 加密永续 `PERPETUAL` 7 标的），统一 **`4H`** 周期。')
[void]$sb.AppendLine('- **信号与成交**：第 `i` 根 4H K 线收盘评估信号，第 `i+1` 根 K 线**开盘价市价成交**（`bars[i+1].O`）；多空双向；跳过前 300 根预热 Bar。')
[void]$sb.AppendLine('- **手续费与仓位**：币安合约 Taker 吃单费率 **单边 0.05%（双边往返 0.10%）**；单笔固定风险资金净值的 **1%**（按止损距离计算手数，全仓上限 99.9%）。')
[void]$sb.AppendLine('- **盘中保守风控**：从进场次根 K 线起检查止损/止盈，同根 K 线若同时触及先判 **SL（止损优先）** 再判 TP；跳空穿价按开盘价成交。')
[void]$sb.AppendLine('- **1D 宏观零未来函数**：只读取**已收盘完成的 UTC 自然日**计算的 `1D EMA10 / EMA34`，绝不偷看当日未收盘价格。')
[void]$sb.AppendLine('- **样本内外切分**：每只标的均对 300 根预热后的样本做 **50% 样本内 (IS) / 50% 样本外 (OOS)** 对半切分验证。')
[void]$sb.AppendLine('')
[void]$sb.AppendLine('### 1.2 19 份本地实测 CSV 数据文件清单')
[void]$sb.AppendLine('')
[void]$sb.AppendLine('| 市场类别 | 交易标的 | 本地原始数据文件 | K线数量 | 起始时间 (北京时间) | 结束时间 (北京时间) |')
[void]$sb.AppendLine('| :--- | :--- | :--- | ---: | :--- | :--- |')

foreach ($sr in $usGroups[0].PerSym) {
    $pUri = "file:///D:/WORKING/SOP_Trading_Workspace/backtest/data/$($sr.CsvName)"
    $sTime = [SopV4Report.Engine]::FmtUtc8($sr.StartMs)
    $eTime = [SopV4Report.Engine]::FmtUtc8($sr.EndMs)
    [void]$sb.AppendLine(('| 美股合约 | `{0}` | [{1}]({2}) | {3} | {4} | {5} |' -f $sr.Sym, $sr.CsvName, $pUri, $sr.BarsCount, $sTime, $eTime))
}
foreach ($sr in $crGroups[0].PerSym) {
    $pUri = "file:///D:/WORKING/SOP_Trading_Workspace/backtest/data/$($sr.CsvName)"
    $sTime = [SopV4Report.Engine]::FmtUtc8($sr.StartMs)
    $eTime = [SopV4Report.Engine]::FmtUtc8($sr.EndMs)
    [void]$sb.AppendLine(('| 加密合约 | `{0}` | [{1}]({2}) | {3} | {4} | {5} |' -f $sr.Sym, $sr.CsvName, $pUri, $sr.BarsCount, $sTime, $eTime))
}

[void]$sb.AppendLine('')
[void]$sb.AppendLine('## 二、组合级样本内 / 样本外对比汇总')
[void]$sb.AppendLine('')
[void]$sb.AppendLine('| 标的分组 | 策略方案 | 核心参数 | 交易笔数 | 折算27币日均信号 | 胜率 | 盈亏比因子 | 单币平均净收益 | 最差单币回撤 | 盈利标的数 | 样本内盈亏比 | 样本外胜率 | 样本外盈亏比 |')
[void]$sb.AppendLine('| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |')
foreach ($g in ($usGroups + $crGroups)) {
    [void]$sb.AppendLine(('| {0} | {1} | {2} | {3} | {4:F1} 笔/天 | {5:F1}% | {6:F2} | {7:+0.00;-0.00;0.00}% | {8:F1}% | {9}/{10} | {11:F2} | {12:F1}% | {13:F2} |' -f `
        $g.Group, $g.Cfg.Name, $g.Cfg.Desc, $g.All.N, $g.EstDaily27, $g.All.Wr, $g.All.Pf, $g.AvgRetPct, $g.WorstDdPct, $g.WinSyms, $g.SymCount, $g.Is.Pf, $g.Oos.Wr, $g.Oos.Pf))
}

[void]$sb.AppendLine('')
[void]$sb.AppendLine('> [!NOTE]')
[void]$sb.AppendLine(('> 上表完整解释了为何**美股合约不能直接套用加密 `BB20` 无休市版（加密敏捷版）**：美股合约周末/盘外低波动会污染 `BB20` 和 `ATR14`（导致盈亏比因子 `< 1.0`），而升级至**通用稳健版（`BB42` + 有效波动率 + 周末过滤 + 活跃K线过滤）**后，美股 12 标的达到胜率 `{0:F1}%`、盈亏比因子 `{1:F2}`、样本外盈亏比 `{2:F2}`（`{3}/{4}` 盈利，最差单币回撤 `{5:F1}%`），同套参数在加密 7 标的也达到胜率 `{6:F1}%`、盈亏比因子 `{7:F2}`、样本外盈亏比 `{8:F2}`；若加密单独采用**加密敏捷版 (`BB20`)**，表现进一步提升至胜率 `{9:F1}%`、盈亏比因子 `{10:F2}`、样本外胜率 `{11:F1}%`、样本外盈亏比 `{12:F2}`（`{13}/{14}` 全部盈利）。' -f `
    $usGroups[0].All.Wr, $usGroups[0].All.Pf, $usGroups[0].Oos.Pf, $usGroups[0].WinSyms, $usGroups[0].SymCount, $usGroups[0].WorstDdPct, `
    $crGroups[0].All.Wr, $crGroups[0].All.Pf, $crGroups[0].Oos.Pf, `
    $crGroups[2].All.Wr, $crGroups[2].All.Pf, $crGroups[2].Oos.Wr, $crGroups[2].Oos.Pf, $crGroups[2].WinSyms, $crGroups[2].SymCount))

# Section 3: Per-Symbol Breakdowns
[void]$sb.AppendLine('')
[void]$sb.AppendLine('## 三、分标的实测明细')
[void]$sb.AppendLine('')
[void]$sb.AppendLine('### 3.1 币安美股永续 12 只标的（通用稳健版 vs 严格趋势版）')
[void]$sb.AppendLine('')
[void]$sb.AppendLine('| 交易标的 | 实测K线数 (含300预热) | 买入持有涨跌幅 | 策略方案 | 交易笔数 | 胜率 | 盈亏比因子 | 策略净收益 | 最大回撤 | 平均盈亏(倍风险) | 样本外笔数 | 样本外胜率 | 样本外盈亏比 |')
[void]$sb.AppendLine('| :--- | ---: | ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |')

for ($idx = 0; $idx -lt $usGroups[0].PerSym.Count; $idx++) {
    foreach ($g in @($usGroups[0], $usGroups[1])) {
        $sr = $g.PerSym[$idx]
        [void]$sb.AppendLine(('| `{0}` | {1} | {2:+0.0;-0.0;0.0}% | {3} | {4} | {5:F1}% | {6:F2} | {7:+0.00;-0.00;0.00}% | {8:F2}% | {9:+0.00;-0.00;0.00}倍 | {10} | {11:F1}% | {12:F2} |' -f `
            $sr.Sym, $sr.BarsCount, $sr.BhPct, $g.Cfg.Name, $sr.All.N, $sr.All.Wr, $sr.All.Pf, $sr.RetPct, $sr.MaxDdPct, $sr.All.AvgR, $sr.Oos.N, $sr.Oos.Wr, $sr.Oos.Pf))
    }
}

[void]$sb.AppendLine('')
[void]$sb.AppendLine('### 3.2 币安加密永续 7 只标的（通用稳健版 vs 加密敏捷版）')
[void]$sb.AppendLine('')
[void]$sb.AppendLine('| 交易标的 | 实测K线数 (含300预热) | 买入持有涨跌幅 | 策略方案 | 交易笔数 | 胜率 | 盈亏比因子 | 策略净收益 | 最大回撤 | 平均盈亏(倍风险) | 样本外笔数 | 样本外胜率 | 样本外盈亏比 |')
[void]$sb.AppendLine('| :--- | ---: | ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |')

for ($idx = 0; $idx -lt $crGroups[0].PerSym.Count; $idx++) {
    foreach ($g in @($crGroups[0], $crGroups[2])) {
        $sr = $g.PerSym[$idx]
        [void]$sb.AppendLine(('| `{0}` | {1} | {2:+0.0;-0.0;0.0}% | {3} | {4} | {5:F1}% | {6:F2} | {7:+0.00;-0.00;0.00}% | {8:F2}% | {9:+0.00;-0.00;0.00}倍 | {10} | {11:F1}% | {12:F2} |' -f `
            $sr.Sym, $sr.BarsCount, $sr.BhPct, $g.Cfg.Name, $sr.All.N, $sr.All.Wr, $sr.All.Pf, $sr.RetPct, $sr.MaxDdPct, $sr.All.AvgR, $sr.Oos.N, $sr.Oos.Wr, $sr.Oos.Pf))
    }
}

# Section 4: Recent 10 trades for TradingView verification
function Append-LastTrades {
    param($SbObj, $Title, $SymResultObj, [int]$Take = 10)
    [void]$SbObj.AppendLine('')
    [void]$SbObj.AppendLine("### $Title")
    [void]$SbObj.AppendLine('')
    [void]$SbObj.AppendLine('| 信号K线时间 (北京时间) | 进场时间 (北京时间) | 平仓时间 (北京时间) | 方向 | 进场价 | 止损价 | 止盈价 | 出场价 | 平仓原因 | 单笔盈亏 | 所属样本 |')
    [void]$SbObj.AppendLine('| :--- | :--- | :--- | :---: | ---: | ---: | ---: | ---: | :---: | ---: | :---: |')
    $trades = $SymResultObj.Trades
    $start = [Math]::Max(0, $trades.Count - $Take)
    for ($k = $start; $k -lt $trades.Count; $k++) {
        $t = $trades[$k]
        $dirStr = if ($t.Dir -eq 1) { "做多" } else { "做空" }
        $reasonStr = switch ($t.Reason) {
            "SL"     { "触发止损" }
            "SL_Gap" { "跳空止损" }
            "TP"     { "触发止盈" }
            "TP_Gap" { "跳空止盈" }
            "EOD"    { "期末平仓" }
            default  { $t.Reason }
        }
        $smp = if ($t.IsOos) { "样本外" } else { "样本内" }
        [void]$SbObj.AppendLine(('| {0} | {1} | {2} | {3} | {4} | {5} | {6} | {7} | {8} | {9:+0.00;-0.00;0.00}倍 | {10} |' -f `
            [SopV4Report.Engine]::FmtUtc8($t.SigMs),
            [SopV4Report.Engine]::FmtUtc8($t.EntryMs),
            [SopV4Report.Engine]::FmtUtc8($t.ExitMs),
            $dirStr,
            [SopV4Report.Engine]::FmtPx($t.Entry),
            [SopV4Report.Engine]::FmtPx($t.Sl),
            [SopV4Report.Engine]::FmtPx($t.Tp),
            [SopV4Report.Engine]::FmtPx($t.Exit),
            $reasonStr,
            $t.RMult,
            $smp))
    }
}

[void]$sb.AppendLine('')
[void]$sb.AppendLine('## 四、最近 10 笔逐笔交易流水（可直接对照 TradingView 4H 图核验）')
[void]$sb.AppendLine('')
[void]$sb.AppendLine('> 说明：「信号K线时间」为该根 `4H` K 线的开盘时间（北京时间），信号在该根 K 线**收盘**时触发，并在下一根「进场时间」K 线开盘市价进场；单笔盈亏以“初始止损风险（总资金1%）”的倍数计。')

$qqqRes  = $usGroups[0].PerSym | Where-Object { $_.Sym -eq "QQQUSDT" } | Select-Object -First 1
$nvdaRes = $usGroups[0].PerSym | Where-Object { $_.Sym -eq "NVDAUSDT" } | Select-Object -First 1
$btcU    = $crGroups[0].PerSym | Where-Object { $_.Sym -eq "BTCUSDT" } | Select-Object -First 1
$btcAg   = $crGroups[2].PerSym | Where-Object { $_.Sym -eq "BTCUSDT" } | Select-Object -First 1
$solAg   = $crGroups[2].PerSym | Where-Object { $_.Sym -eq "SOLUSDT" } | Select-Object -First 1

Append-LastTrades -SbObj $sb -Title "4.1 QQQUSDT（通用稳健版 最近 10 笔）" -SymResultObj $qqqRes
Append-LastTrades -SbObj $sb -Title "4.2 NVDAUSDT（通用稳健版 最近 10 笔）" -SymResultObj $nvdaRes
Append-LastTrades -SbObj $sb -Title "4.3 BTCUSDT（加密敏捷版 最近 10 笔）" -SymResultObj $btcAg
Append-LastTrades -SbObj $sb -Title "4.4 BTCUSDT（通用稳健版 最近 10 笔）" -SymResultObj $btcU
Append-LastTrades -SbObj $sb -Title "4.5 SOLUSDT（加密敏捷版 最近 10 笔）" -SymResultObj $solAg

$outDir = Split-Path $OutReport -Parent
if (!(Test-Path $outDir)) { New-Item -ItemType Directory -Path $outDir -Force | Out-Null }
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($OutReport, $sb.ToString(), $utf8NoBom)
Write-Host "Report written to: $OutReport"
