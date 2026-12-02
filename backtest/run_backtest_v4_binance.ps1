$ErrorActionPreference = 'Stop'

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataDir = Join-Path $BaseDir 'data'

$CSharpCode = @'
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;

namespace SopV4Bench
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

    public class DailyBar
    {
        public int DayKey;
        public double O;
        public double H;
        public double L;
        public double C;
    }

    public class Sig
    {
        public int BarIdx;
        public int Dir; // +1 long, -1 short
        public double Sl;
        public double SlAtrMult;
    }

    public class Cfg
    {
        public string Name;
        public string Family; // F1..F6
        public int Variant;
        public double TpR;
        public double SlAtr; // if >0 use fixed ATR SL; if <=0 use swing SL clamped
        public bool UseDailyFilter;
        public bool SkipWeekend;
        public int TimeStopBars; // 0 = disabled
    }

    public class Trade
    {
        public string Sym;
        public int SigBar;
        public int Dir;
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
                double ch = closes[i] - closes[i - 1];
                up[i] = ch > 0 ? ch : 0.0;
                dn[i] = ch < 0 ? -ch : 0.0;
            }
            double[] au = Rma(up, len), ad = Rma(dn, len);
            for (int i = 0; i < n; i++)
            {
                if (!double.IsNaN(au[i]) && !double.IsNaN(ad[i]))
                {
                    if (ad[i] == 0.0) o[i] = 100.0;
                    else if (au[i] == 0.0) o[i] = 0.0;
                    else o[i] = 100.0 - 100.0 / (1.0 + au[i] / ad[i]);
                }
            }
            return o;
        }

        public static double[] Stdev(double[] arr, int len)
        {
            int n = arr.Length; double[] o = NaN(n);
            for (int i = len - 1; i < n; i++)
            {
                double sum = 0; bool ok = true;
                for (int j = i - len + 1; j <= i; j++) { if (double.IsNaN(arr[j])) { ok = false; break; } sum += arr[j]; }
                if (!ok) continue;
                double m = sum / len, sq = 0;
                for (int j = i - len + 1; j <= i; j++) { double d = arr[j] - m; sq += d * d; }
                o[i] = Math.Sqrt(sq / len);
            }
            return o;
        }

        public static double[] Highest(double[] arr, int len)
        {
            int n = arr.Length; double[] o = NaN(n);
            for (int i = len - 1; i < n; i++)
            {
                double m = double.NegativeInfinity; bool ok = true;
                for (int j = i - len + 1; j <= i; j++) { if (double.IsNaN(arr[j])) { ok = false; break; } if (arr[j] > m) m = arr[j]; }
                if (ok) o[i] = m;
            }
            return o;
        }

        public static double[] Lowest(double[] arr, int len)
        {
            int n = arr.Length; double[] o = NaN(n);
            for (int i = len - 1; i < n; i++)
            {
                double m = double.PositiveInfinity; bool ok = true;
                for (int j = i - len + 1; j <= i; j++) { if (double.IsNaN(arr[j])) { ok = false; break; } if (arr[j] < m) m = arr[j]; }
                if (ok) o[i] = m;
            }
            return o;
        }

        public static void SuperTrend(Bar[] bars, int atrLen, double mult, out int[] dir, out double[] stLine)
        {
            int n = bars.Length;
            double[] atr = Atr(bars, atrLen);
            dir = new int[n]; stLine = NaN(n);
            double upper = 0, lower = 0; int d = 1;
            for (int i = 0; i < n; i++)
            {
                if (double.IsNaN(atr[i])) { dir[i] = 0; continue; }
                double hl2 = (bars[i].H + bars[i].L) * 0.5;
                double bUpper = hl2 + mult * atr[i];
                double bLower = hl2 - mult * atr[i];
                if (i == 0 || double.IsNaN(atr[i - 1])) { upper = bUpper; lower = bLower; d = 1; }
                else
                {
                    lower = (bLower > lower || bars[i - 1].C < lower) ? bLower : lower;
                    upper = (bUpper < upper || bars[i - 1].C > upper) ? bUpper : upper;
                    if (d == 1 && bars[i].C < lower) d = -1;
                    else if (d == -1 && bars[i].C > upper) d = 1;
                }
                dir[i] = d;
                stLine[i] = d == 1 ? lower : upper;
            }
        }

        // Strict zero-lookahead daily EMA34 aligned to 4H bars (reads ONLY COMPLETED UTC days!)
        public static void BuildCompletedDailyTrend(Bar[] bars, out bool[] dBull, out bool[] dBear, out bool[] dReady)
        {
            int n = bars.Length;
            dBull = new bool[n]; dBear = new bool[n]; dReady = new bool[n];
            List<double> dCloses = new List<double>();
            double ema34 = double.NaN; double sum34 = 0; int cnt34 = 0; double k34 = 2.0 / 35.0;
            double ema10 = double.NaN; double sum10 = 0; int cnt10 = 0; double k10 = 2.0 / 11.0;

            int curDay = -1; double dayC = 0;
            bool lastBull = false, lastBear = false, lastReady = false;

            for (int i = 0; i < n; i++)
            {
                DateTime dt = DateTimeOffset.FromUnixTimeMilliseconds(bars[i].OpenMs).UtcDateTime;
                int dayKey = dt.Year * 10000 + dt.Month * 100 + dt.Day;
                if (curDay != -1 && dayKey != curDay)
                {
                    // Commit completed previous day!
                    dCloses.Add(dayC);
                    if (double.IsNaN(ema34)) { sum34 += dayC; cnt34++; if (cnt34 == 34) ema34 = sum34 / 34.0; }
                    else ema34 = k34 * dayC + (1.0 - k34) * ema34;

                    if (double.IsNaN(ema10)) { sum10 += dayC; cnt10++; if (cnt10 == 10) ema10 = sum10 / 10.0; }
                    else ema10 = k10 * dayC + (1.0 - k10) * ema10;

                    if (!double.IsNaN(ema34) && !double.IsNaN(ema10))
                    {
                        lastReady = true;
                        lastBull = dayC > ema34 && ema10 > ema34;
                        lastBear = dayC < ema34 && ema10 < ema34;
                    }
                }
                curDay = dayKey;
                dayC = bars[i].C;
                dReady[i] = lastReady;
                dBull[i] = lastBull;
                dBear[i] = lastBear;
            }
        }

        public static Sig[] GenerateSignals(Bar[] bars, Cfg cfg)
        {
            int n = bars.Length;
            Sig[] ev = new Sig[n];
            double[] closes = new double[n], highs = new double[n], lows = new double[n], opens = new double[n], vols = new double[n];
            for (int i = 0; i < n; i++) { closes[i] = bars[i].C; highs[i] = bars[i].H; lows[i] = bars[i].L; opens[i] = bars[i].O; vols[i] = bars[i].V; }

            double[] ema20 = Ema(closes, 20), ema50 = Ema(closes, 50), ema100 = Ema(closes, 100), ema200 = Ema(closes, 200);
            double[] ema12 = Ema(closes, 12), ema26 = Ema(closes, 26);
            double[] atr14 = Atr(bars, 14), atr26 = Atr(bars, 26);
            double[] rsi7 = Rsi(closes, 7), rsi14 = Rsi(closes, 14);
            double[] bbMid = Sma(closes, 20), bbSd = Stdev(closes, 20);
            double[] ll6 = Lowest(lows, 6), hh6 = Highest(highs, 6);
            double[] ll3 = Lowest(lows, 3), hh3 = Highest(highs, 3);

            double[] mv = NaN(n);
            for (int i = 0; i < n; i++) if (!double.IsNaN(ema12[i]) && !double.IsNaN(ema26[i]) && !double.IsNaN(atr26[i]) && atr26[i] > 0) mv[i] = (ema12[i] - ema26[i]) / atr26[i] * 100.0;
            double[] mvSig = Ema(mv, 9);
            double[] mvHist = NaN(n);
            for (int i = 0; i < n; i++) if (!double.IsNaN(mv[i]) && !double.IsNaN(mvSig[i])) mvHist[i] = mv[i] - mvSig[i];

            // VixFix bull & bear
            double[] hh20c = Highest(closes, 20), ll20c = Lowest(closes, 20);
            double[] wvf = NaN(n), rwvf = NaN(n);
            for (int i = 0; i < n; i++)
            {
                if (!double.IsNaN(hh20c[i]) && hh20c[i] > 0) wvf[i] = (hh20c[i] - lows[i]) / hh20c[i] * 100.0;
                if (!double.IsNaN(ll20c[i]) && ll20c[i] > 0) rwvf[i] = (highs[i] - ll20c[i]) / ll20c[i] * 100.0;
            }
            double[] wvfMid = Sma(wvf, 20), wvfSd = Stdev(wvf, 20), wvfHi = Highest(wvf, 50);
            double[] rwvfMid = Sma(rwvf, 20), rwvfSd = Stdev(rwvf, 20), rwvfHi = Highest(rwvf, 50);

            int[] stDir; double[] stLine; SuperTrend(bars, 10, 3.0, out stDir, out stLine);
            bool[] dBull, dBear, dReady; BuildCompletedDailyTrend(bars, out dBull, out dBear, out dReady);

            int lastSigBar = -999;
            for (int i = 300; i < n; i++)
            {
                if (double.IsNaN(ema200[i]) || double.IsNaN(atr14[i]) || double.IsNaN(rsi7[i]) || double.IsNaN(mvHist[i]) || double.IsNaN(mvHist[i - 2])) continue;
                if (i - lastSigBar < 4) continue;
                if (cfg.SkipWeekend && (bars[i].UtcDay == DayOfWeek.Saturday || bars[i].UtcDay == DayOfWeek.Sunday)) continue;

                double a14 = atr14[i];
                double body = Math.Abs(closes[i] - opens[i]);
                if (body > 2.2 * a14) continue; // anti-chase

                bool dLongOk = !cfg.UseDailyFilter || !dReady[i] || dBull[i];
                bool dShortOk = !cfg.UseDailyFilter || !dReady[i] || dBear[i];

                int dir = 0;
                double sl = double.NaN;

                if (cfg.Family == "F1") // ST_PB_RSI
                {
                    double rMin3 = Math.Min(rsi7[i], Math.Min(rsi7[i - 1], rsi7[i - 2]));
                    double rMax3 = Math.Max(rsi7[i], Math.Max(rsi7[i - 1], rsi7[i - 2]));
                    bool tL = (cfg.Variant == 0) ? (stDir[i] == 1) : (stDir[i] == 1 && closes[i] > ema200[i]);
                    bool tS = (cfg.Variant == 0) ? (stDir[i] == -1) : (stDir[i] == -1 && closes[i] < ema200[i]);
                    double thrL = (cfg.Variant == 2) ? 32.0 : 38.0;
                    double thrS = (cfg.Variant == 2) ? 68.0 : 62.0;

                    if (tL && dLongOk && rMin3 <= thrL && rsi7[i] > rsi7[i - 1] && closes[i] > opens[i] && closes[i] > closes[i - 1])
                        dir = 1;
                    else if (tS && dShortOk && rMax3 >= thrS && rsi7[i] < rsi7[i - 1] && closes[i] < opens[i] && closes[i] < closes[i - 1])
                        dir = -1;
                }
                else if (cfg.Family == "F2") // EMA_PB_Reclaim
                {
                    bool tL = (cfg.Variant == 0) ? (ema50[i] > ema200[i] && closes[i] > ema50[i]) : (ema20[i] > ema50[i] && ema50[i] > ema200[i]);
                    bool tS = (cfg.Variant == 0) ? (ema50[i] < ema200[i] && closes[i] < ema50[i]) : (ema20[i] < ema50[i] && ema50[i] < ema200[i]);
                    bool dipL = (lows[i] <= ema20[i] || lows[i - 1] <= ema20[i - 1]) && lows[i] >= ema50[i] - 0.8 * a14;
                    bool dipS = (highs[i] >= ema20[i] || highs[i - 1] >= ema20[i - 1]) && highs[i] <= ema50[i] + 0.8 * a14;

                    if (tL && dLongOk && dipL && closes[i] > ema20[i] && closes[i] > opens[i] && rsi7[i] > rsi7[i - 1] && rsi7[i] < 65.0)
                        dir = 1;
                    else if (tS && dShortOk && dipS && closes[i] < ema20[i] && closes[i] < opens[i] && rsi7[i] < rsi7[i - 1] && rsi7[i] > 35.0)
                        dir = -1;
                }
                else if (cfg.Family == "F3") // MACDV_PB_Fixed
                {
                    bool tL = (cfg.Variant == 0) ? (closes[i] > ema200[i] && ema50[i] > ema200[i]) : (closes[i] > ema100[i] && ema50[i] > ema50[i - 4]);
                    bool tS = (cfg.Variant == 0) ? (closes[i] < ema200[i] && ema50[i] < ema200[i]) : (closes[i] < ema100[i] && ema50[i] < ema50[i - 4]);
                    double mvMin3 = Math.Min(mv[i], Math.Min(mv[i - 1], mv[i - 2]));
                    double mvMax3 = Math.Max(mv[i], Math.Max(mv[i - 1], mv[i - 2]));

                    if (tL && dLongOk && mvMin3 >= -70.0 && mvMin3 <= 25.0 && mvHist[i] > mvHist[i - 1] && mvHist[i - 1] <= mvHist[i - 2] && closes[i] > opens[i] && closes[i] > closes[i - 1])
                        dir = 1;
                    else if (tS && dShortOk && mvMax3 <= 70.0 && mvMax3 >= -25.0 && mvHist[i] < mvHist[i - 1] && mvHist[i - 1] >= mvHist[i - 2] && closes[i] < opens[i] && closes[i] < closes[i - 1])
                        dir = -1;
                }
                else if (cfg.Family == "F4") // MR_RSI_BB_Snap
                {
                    if (double.IsNaN(bbMid[i]) || double.IsNaN(bbSd[i])) continue;
                    double mult = (cfg.Variant == 1) ? 1.8 : 2.0;
                    double bbLo = bbMid[i] - mult * bbSd[i], bbHi = bbMid[i] + mult * bbSd[i];
                    double bbLo1 = bbMid[i - 1] - mult * bbSd[i - 1], bbHi1 = bbMid[i - 1] + mult * bbSd[i - 1];
                    double rMin2 = Math.Min(rsi7[i], rsi7[i - 1]);
                    double rMax2 = Math.Max(rsi7[i], rsi7[i - 1]);
                    double rCut = (cfg.Variant == 1) ? 30.0 : 26.0;
                    bool extL = (lows[i] <= bbLo || lows[i - 1] <= bbLo1) && rMin2 <= rCut;
                    bool extS = (highs[i] >= bbHi || highs[i - 1] >= bbHi1) && rMax2 >= (100.0 - rCut);
                    bool trendOkL = (cfg.Variant == 2) ? (closes[i] > ema200[i] || dBull[i]) : true;
                    bool trendOkS = (cfg.Variant == 2) ? (closes[i] < ema200[i] || dBear[i]) : true;

                    if (trendOkL && dLongOk && extL && closes[i] > bbLo && closes[i] > opens[i] && rsi7[i] > rsi7[i - 1])
                        dir = 1;
                    else if (trendOkS && dShortOk && extS && closes[i] < bbHi && closes[i] < opens[i] && rsi7[i] < rsi7[i - 1])
                        dir = -1;
                }
                else if (cfg.Family == "F5") // VixFix_RSI_Trend
                {
                    bool fearL = false, fearS = false;
                    for (int k = 0; k <= 3; k++)
                    {
                        int j = i - k;
                        if (!double.IsNaN(wvf[j]) && !double.IsNaN(wvfMid[j]) && !double.IsNaN(wvfSd[j]) && !double.IsNaN(wvfHi[j]))
                            if (wvf[j] >= wvfMid[j] + 2.0 * wvfSd[j] || wvf[j] >= wvfHi[j] * 0.85) fearL = true;
                        if (!double.IsNaN(rwvf[j]) && !double.IsNaN(rwvfMid[j]) && !double.IsNaN(rwvfSd[j]) && !double.IsNaN(rwvfHi[j]))
                            if (rwvf[j] >= rwvfMid[j] + 2.0 * rwvfSd[j] || rwvf[j] >= rwvfHi[j] * 0.85) fearS = true;
                    }
                    double rMin3 = Math.Min(rsi7[i], Math.Min(rsi7[i - 1], rsi7[i - 2]));
                    double rMax3 = Math.Max(rsi7[i], Math.Max(rsi7[i - 1], rsi7[i - 2]));
                    bool tL = (cfg.Variant == 0) ? (closes[i] > ema200[i]) : (ema50[i] > ema200[i]);
                    bool tS = (cfg.Variant == 0) ? (closes[i] < ema200[i]) : (ema50[i] < ema200[i]);

                    if (tL && dLongOk && (fearL || rMin3 <= 32.0) && rsi7[i] > rsi7[i - 1] && closes[i] > opens[i] && closes[i] > closes[i - 1])
                        dir = 1;
                    else if (tS && dShortOk && (fearS || rMax3 >= 68.0) && rsi7[i] < rsi7[i - 1] && closes[i] < opens[i] && closes[i] < closes[i - 1])
                        dir = -1;
                }
                else if (cfg.Family == "F6") // Donchian_Mid_PB
                {
                    bool tL = (cfg.Variant == 0) ? (stDir[i] == 1 && closes[i] > ema200[i]) : (ema50[i] > ema200[i] && closes[i] > ema50[i]);
                    bool tS = (cfg.Variant == 0) ? (stDir[i] == -1 && closes[i] < ema200[i]) : (ema50[i] < ema200[i] && closes[i] < ema50[i]);
                    bool pbL = !double.IsNaN(ll6[i - 1]) && lows[i - 1] <= ll6[i - 1] && closes[i - 1] < opens[i - 1];
                    bool pbS = !double.IsNaN(hh6[i - 1]) && highs[i - 1] >= hh6[i - 1] && closes[i - 1] > opens[i - 1];

                    if (tL && dLongOk && pbL && closes[i] > highs[i - 1] && closes[i] > opens[i])
                        dir = 1;
                    else if (tS && dShortOk && pbS && closes[i] < lows[i - 1] && closes[i] < opens[i])
                        dir = -1;
                }

                if (dir != 0)
                {
                    if (cfg.SlAtr > 0)
                        sl = dir == 1 ? (closes[i] - cfg.SlAtr * a14) : (closes[i] + cfg.SlAtr * a14);
                    else
                    {
                        double swLo = ll3[i] - 0.6 * a14;
                        double swHi = hh3[i] + 0.6 * a14;
                        if (dir == 1) { double d = Math.Min(Math.Max(closes[i] - swLo, 1.3 * a14), 2.8 * a14); sl = closes[i] - d; }
                        else { double d = Math.Min(Math.Max(swHi - closes[i], 1.3 * a14), 2.8 * a14); sl = closes[i] + d; }
                    }
                    ev[i] = new Sig { BarIdx = i, Dir = dir, Sl = sl, SlAtrMult = Math.Abs(closes[i] - sl) / a14 };
                    lastSigBar = i;
                }
            }
            return ev;
        }

        public static void Simulate(Bar[] bars, Sig[] ev, string sym, Cfg cfg, out double finalEq, out double maxDdPct, out List<Trade> trades, out int testBars)
        {
            double fee = 0.0005; // 0.05% Binance Futures taker
            double initEq = 10000.0; double eq = initEq; double peak = initEq; maxDdPct = 0.0;
            trades = new List<Trade>();
            int warmup = 300;
            int splitIdx = warmup + (bars.Length - warmup) / 2;
            testBars = Math.Max(1, bars.Length - 1 - warmup);

            bool hasPos = false; int dir = 0; int entryBar = -1; int sigBar = -1; bool isOos = false;
            double entry = 0, qty = 0, sl = 0, tp = 0, riskDollar = 0, feeIn = 0;

            for (int i = warmup; i < bars.Length - 1; i++)
            {
                Bar b = bars[i];
                if (hasPos && i > entryBar)
                {
                    double exitPx = double.NaN; string reason = "";
                    if (dir == 1)
                    {
                        if (b.O <= sl) { exitPx = b.O; reason = "SL_Gap"; }
                        else if (b.L <= sl) { exitPx = sl; reason = "SL"; } // Conservative: SL checked before TP
                        else if (b.O >= tp) { exitPx = b.O; reason = "TP_Gap"; }
                        else if (b.H >= tp) { exitPx = tp; reason = "TP"; }
                        else if (cfg.TimeStopBars > 0 && (i - entryBar) >= cfg.TimeStopBars) { exitPx = b.C; reason = "Time"; }
                    }
                    else
                    {
                        if (b.O >= sl) { exitPx = b.O; reason = "SL_Gap"; }
                        else if (b.H >= sl) { exitPx = sl; reason = "SL"; }
                        else if (b.O <= tp) { exitPx = b.O; reason = "TP_Gap"; }
                        else if (b.L <= tp) { exitPx = tp; reason = "TP"; }
                        else if (cfg.TimeStopBars > 0 && (i - entryBar) >= cfg.TimeStopBars) { exitPx = b.C; reason = "Time"; }
                    }

                    if (!double.IsNaN(exitPx))
                    {
                        double gross = dir * (exitPx - entry) * qty;
                        double feeOut = exitPx * qty * fee;
                        double net = gross - feeIn - feeOut;
                        eq += (gross - feeOut);
                        trades.Add(new Trade { Sym = sym, SigBar = sigBar, Dir = dir, Pnl = net, RMult = riskDollar > 0 ? net / riskDollar : 0, Reason = reason, IsOos = isOos });
                        hasPos = false;
                    }
                }

                double mtm = eq + (hasPos ? dir * (b.C - entry) * qty : 0.0);
                if (mtm > peak) peak = mtm;
                double dd = peak > 0 ? (peak - mtm) / peak * 100.0 : 0.0;
                if (dd > maxDdPct) maxDdPct = dd;

                if (!hasPos && ev[i] != null)
                {
                    Bar nb = bars[i + 1];
                    double ent = nb.O;
                    double stopDist = ev[i].Dir == 1 ? (ent - ev[i].Sl) : (ev[i].Sl - ent);
                    if (stopDist > ent * 0.002)
                    {
                        double rDollar = eq * 0.01;
                        double q = Math.Min(rDollar / stopDist, (eq * 0.999) / (ent * (1.0 + fee)));
                        if (q > 0)
                        {
                            feeIn = ent * q * fee;
                            eq -= feeIn;
                            hasPos = true; dir = ev[i].Dir; entryBar = i + 1; sigBar = i; isOos = (i >= splitIdx);
                            entry = ent; qty = q; sl = ev[i].Sl;
                            tp = dir == 1 ? (ent + stopDist * cfg.TpR) : (ent - stopDist * cfg.TpR);
                            riskDollar = rDollar;
                        }
                    }
                }
            }

            if (hasPos)
            {
                Bar lb = bars[bars.Length - 1];
                double gross = dir * (lb.C - entry) * qty;
                double feeOut = lb.C * qty * fee;
                double net = gross - feeIn - feeOut;
                eq += (gross - feeOut);
                trades.Add(new Trade { Sym = sym, SigBar = sigBar, Dir = dir, Pnl = net, RMult = riskDollar > 0 ? net / riskDollar : 0, Reason = "EOD", IsOos = isOos });
            }
            finalEq = eq;
        }

        private static void Add(Stats st, Trade t)
        {
            st.N++;
            if (t.Pnl > 0) { st.Wins++; st.Gw += t.Pnl; } else { st.Gl += Math.Abs(t.Pnl); }
            st.SumR += t.RMult;
        }

        public static string RunSuite(string dataDir, string title, string prefix, string[] syms, List<Cfg> cfgs)
        {
            Dictionary<string, Bar[]> map = new Dictionary<string, Bar[]>();
            for (int s = 0; s < syms.Length; s++)
            {
                string p = Path.Combine(dataDir, prefix + syms[s] + "_4h.csv");
                if (File.Exists(p)) map[syms[s]] = LoadCsv(p);
            }

            StringBuilder sb = new StringBuilder();
            sb.AppendLine("\n==================== " + title + " (" + map.Count + " SYMBOLS, REAL BINANCE 4H) ====================");
            sb.AppendLine(string.Format("{0,-34} | {1,4} {2,5} {3,5} | {4,5} {5,4} {6,6} | {7,6} {8,5} {9,4} | {10,5} {11,5} {12,5} | {13,4} {14,4}",
                "Config", "N", "/Y/S", "D27", "WR%", "PF", "AvgR", "Ret%", "WstDD", "WinS", "IS_PF", "OOSWR", "OOSPF", "L_PF", "S_PF"));
            sb.AppendLine(new string('-', 128));

            for (int c = 0; c < cfgs.Count; c++)
            {
                Cfg cfg = cfgs[c];
                Stats all = new Stats(), isSt = new Stats(), oosSt = new Stats(), lSt = new Stats(), sSt = new Stats();
                double eqSum = 0, wstDd = 0; int winSyms = 0; int totBars = 0;

                foreach (KeyValuePair<string, Bar[]> kv in map)
                {
                    Bar[] bars = kv.Value;
                    if (bars.Length < 400) continue;
                    Sig[] ev = GenerateSignals(bars, cfg);
                    if (ev.Length != bars.Length) throw new Exception("Length mismatch");
                    double feq, dd; List<Trade> trs; int tb;
                    Simulate(bars, ev, kv.Key, cfg, out feq, out dd, out trs, out tb);
                    eqSum += feq; if (dd > wstDd) wstDd = dd; if (feq > 10000.0) winSyms++; totBars += tb;
                    for (int ti = 0; ti < trs.Count; ti++)
                    {
                        Trade t = trs[ti];
                        Add(all, t);
                        if (t.IsOos) Add(oosSt, t); else Add(isSt, t);
                        if (t.Dir == 1) Add(lSt, t); else Add(sSt, t);
                    }
                }
                int scnt = Math.Max(1, map.Count);
                double portRet = (eqSum - scnt * 10000.0) / (scnt * 10000.0) * 100.0;
                double trPerSymYr = totBars > 0 ? (all.N * 2190.0 / totBars) : 0;
                double d27 = totBars > 0 ? (all.N * 6.0 / totBars * 27.0) : 0;
                sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                    "{0,-34} | {1,4} {2,5:F1} {3,5:F1} | {4,5:F1} {5,4:F2} {6,6:F3} | {7,5:F2}% {8,4:F1}% {9,2}/{10,-2} | {11,5:F2} {12,5:F1} {13,5:F2} | {14,4:F2} {15,4:F2}",
                    cfg.Name, all.N, trPerSymYr, d27, all.Wr, all.Pf, all.AvgR, portRet, wstDd, winSyms, scnt, isSt.Pf, oosSt.Wr, oosSt.Pf, lSt.Pf, sSt.Pf));
            }
            return sb.ToString();
        }
    }
}
'@

Add-Type -TypeDefinition $CSharpCode -Language CSharp

$usSyms = @("TSLAUSDT","INTCUSDT","GOOGLUSDT","NVDAUSDT","METAUSDT","TSMUSDT","AAPLUSDT","QQQUSDT","AVGOUSDT","MSFTUSDT","SOXLUSDT","ASMLUSDT")
$crSyms = @("BTCUSDT","ETHUSDT","SOLUSDT","BNBUSDT","XRPUSDT","AVAXUSDT","DOGEUSDT")

function Make-Cfg($name, $fam, $var, $tp, $slAtr, $dFilt, $skipWknd, $ts) {
    $c = New-Object SopV4Bench.Cfg
    $c.Name = $name; $c.Family = $fam; $c.Variant = $var; $c.TpR = $tp; $c.SlAtr = $slAtr
    $c.UseDailyFilter = $dFilt; $c.SkipWeekend = $skipWknd; $c.TimeStopBars = $ts
    return $c
}

$cfgs = New-Object 'System.Collections.Generic.List[SopV4Bench.Cfg]'
# F1: SuperTrend + RSI(7) Pullback
$cfgs.Add((Make-Cfg "F1_ST_RSI38_TP1.2_SL2.0"      "F1" 0 1.20 2.0 $true  $false 0))
$cfgs.Add((Make-Cfg "F1_ST_RSI38_TP1.1_SL2.2"      "F1" 0 1.10 2.2 $true  $false 0))
$cfgs.Add((Make-Cfg "F1_ST_RSI38_NoD_TP1.2"        "F1" 0 1.20 2.0 $false $false 0))
$cfgs.Add((Make-Cfg "F1_ST+E200_RSI38_TP1.2"       "F1" 1 1.20 2.0 $true  $false 0))
$cfgs.Add((Make-Cfg "F1_ST_RSI32_TP1.25_SL2.0"     "F1" 2 1.25 2.0 $true  $false 0))
$cfgs.Add((Make-Cfg "F1_ST_RSI38_TP1.2_NoWknd"     "F1" 0 1.20 2.0 $true  $true  0))

# F2: EMA Trend + EMA20 Pullback Reclaim
$cfgs.Add((Make-Cfg "F2_EMA50>200_Reclm_TP1.2"     "F2" 0 1.20 2.0 $true  $false 0))
$cfgs.Add((Make-Cfg "F2_EMA20>50>200_TP1.15"       "F2" 1 1.15 2.0 $true  $false 0))
$cfgs.Add((Make-Cfg "F2_EMA50>200_NoD_TP1.2"       "F2" 0 1.20 2.0 $false $false 0))
$cfgs.Add((Make-Cfg "F2_EMA50>200_SwSL_TP1.2"      "F2" 0 1.20 0.0 $true  $false 0))

# F3: MACD-V Pullback + Fixed TP
$cfgs.Add((Make-Cfg "F3_MACDV_E200_TP1.2_SL2.0"    "F3" 0 1.20 2.0 $true  $false 0))
$cfgs.Add((Make-Cfg "F3_MACDV_E200_TP1.1_SL2.2"    "F3" 0 1.10 2.2 $true  $false 0))
$cfgs.Add((Make-Cfg "F3_MACDV_E100_TP1.2_NoD"      "F3" 1 1.20 2.0 $false $false 0))
$cfgs.Add((Make-Cfg "F3_MACDV_E200_SwSL_TP1.2"     "F3" 0 1.20 0.0 $true  $false 0))

# F4: Mean Reversion BB(20) + RSI(7) Snap
$cfgs.Add((Make-Cfg "F4_MR_BB2.0_R26_TP1.1_SL2.0"  "F4" 0 1.10 2.0 $false $false 0))
$cfgs.Add((Make-Cfg "F4_MR_BB1.8_R30_TP1.1_SL2.0"  "F4" 1 1.10 2.0 $false $false 0))
$cfgs.Add((Make-Cfg "F4_MR_BB2.0_R26_Trend_TP1.2"  "F4" 2 1.20 2.0 $true  $false 0))
$cfgs.Add((Make-Cfg "F4_MR_BB1.8_R30_Trend_TP1.15" "F4" 1 1.15 2.0 $true  $false 0))

# F5: VixFix + RSI(7) in Trend
$cfgs.Add((Make-Cfg "F5_VF_E200_D_TP1.2_SL2.0"     "F5" 0 1.20 2.0 $true  $false 0))
$cfgs.Add((Make-Cfg "F5_VF_E50_D_TP1.15_SL2.2"     "F5" 1 1.15 2.2 $true  $false 0))
$cfgs.Add((Make-Cfg "F5_VF_E200_NoD_TP1.2_SL2.0"   "F5" 0 1.20 2.0 $false $false 0))
$cfgs.Add((Make-Cfg "F5_VF_E50_NoWknd_TP1.15"      "F5" 1 1.15 2.2 $true  $true  0))

# F6: 2-Bar Pullback Reclaim (Donchian/HighReclaim)
$cfgs.Add((Make-Cfg "F6_PB2_ST+E200_TP1.2_SL2.0"   "F6" 0 1.20 2.0 $true  $false 0))
$cfgs.Add((Make-Cfg "F6_PB2_E50>200_TP1.2_SL2.0"   "F6" 1 1.20 2.0 $true  $false 0))
$cfgs.Add((Make-Cfg "F6_PB2_ST_NoD_TP1.15"         "F6" 0 1.15 2.0 $false $false 0))
$cfgs.Add((Make-Cfg "F6_PB2_E50>200_SwSL_TP1.2"    "F6" 1 1.20 0.0 $true  $false 0))

Write-Output ([SopV4Bench.Engine]::RunSuite($DataDir, "BINANCE US-STOCK PERPS (*.P)", "bn_us_", $usSyms, $cfgs))
Write-Output ([SopV4Bench.Engine]::RunSuite($DataDir, "BINANCE CRYPTO PERPS (*.P)", "bn_crypto_", $crSyms, $cfgs))
