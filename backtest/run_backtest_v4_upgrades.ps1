param(
    [string]$DataDir = (Join-Path $PSScriptRoot "data"),
    [string]$OutReport = (Join-Path (Split-Path $PSScriptRoot -Parent) "docs\v4_upgrades_backtest_report.md")
)

$ErrorActionPreference = "Stop"

$code = @'
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;

namespace SopV4Upgrades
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
        public string GroupTag;
        public string Name;
        public string Category;
        public int BbLen;
        public double BbMult;
        public double RsiCut;
        public bool UseEffAtr;
        public bool SkipWeekend;
        public double MinBarRatio;
        public double MaxBodyMult;
        public double SlMult;
        public double Tp1R;
        public bool Round1Cooldown;

        // Direction 1
        public int Dir1Mode; // 0=none, 1=mid+extRsi, 2=ema20+ultraRsi
        // Direction 2 (Partial TP + Regime Detection)
        public int SplitMode; // 0=SingleTP, 1=AlwaysSplit, 2=RegimeAdx22, 3=RegimeResonance
        public double Tp2R;
        public double TrailAtr; // 0=BE only, >0=trailing ATR after TP1
        // Direction 3 (Breakout legs)
        public int Dir3Mode; // 0=none, 1=SqzBrkOnly, 2=Don20Only, 3=Base+SqzBrk, 4=Base+Don20
    }

    public class Trade
    {
        public string Sym;
        public string Leg;
        public bool IsUnilateral;
        public long SigMs;
        public long EntryMs;
        public long ExitMs;
        public int Dir;
        public double Entry;
        public double Sl;
        public double Tp1;
        public double Tp2;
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
        public int Losses;
        public double Gw;
        public double Gl;
        public double SumR;
        public double SumWinR;
        public double SumLossR;
        public double Pf { get { return Gl > 0 ? Gw / Gl : (Gw > 0 ? 99.0 : 0.0); } }
        public double Wr { get { return N > 0 ? Wins * 100.0 / N : 0.0; } }
        public double AvgR { get { return N > 0 ? SumR / N : 0.0; } }
        public double PayoffRatio
        {
            get
            {
                double aw = Wins > 0 ? SumWinR / Wins : 0.0;
                double al = Losses > 0 ? SumLossR / Losses : 0.0;
                return al > 0 ? aw / al : (aw > 0 ? 99.0 : 0.0);
            }
        }
    }

    public class SymResult
    {
        public string Sym;
        public int TestBars;
        public double RetPct;
        public double MaxDdPct;
        public int UnilateralTrades;
        public Stats All = new Stats();
        public Stats Is = new Stats();
        public Stats Oos = new Stats();
        public List<Trade> Trades = new List<Trade>();
    }

    public class ExpSummary
    {
        public string MarketGroup;
        public Cfg Cfg;
        public int SymCount;
        public int WinSyms;
        public double AvgRetPct;
        public double WorstDdPct;
        public double EstDaily27;
        public int UnilateralTrades;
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

        public static double[] Adx(Bar[] bars, int len)
        {
            int n = bars.Length;
            double[] tr = Tr(bars);
            double[] pdm = NaN(n), mdm = NaN(n);
            for (int i = 1; i < n; i++)
            {
                double up = bars[i].H - bars[i - 1].H;
                double dn = bars[i - 1].L - bars[i].L;
                pdm[i] = (up > dn && up > 0) ? up : 0.0;
                mdm[i] = (dn > up && dn > 0) ? dn : 0.0;
            }
            double[] smTr = Rma(tr, len), smP = Rma(pdm, len), smM = Rma(mdm, len);
            double[] dx = NaN(n);
            for (int i = 0; i < n; i++)
            {
                if (double.IsNaN(smTr[i]) || double.IsNaN(smP[i]) || double.IsNaN(smM[i]) || smTr[i] <= 0) continue;
                double pdi = 100.0 * smP[i] / smTr[i];
                double mdi = 100.0 * smM[i] / smTr[i];
                dx[i] = (pdi + mdi) > 0 ? 100.0 * Math.Abs(pdi - mdi) / (pdi + mdi) : 0.0;
            }
            return Rma(dx, len);
        }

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

        public static double[] PrevHighest(double[] arr, int len)
        {
            int n = arr.Length; double[] o = NaN(n);
            for (int i = len; i < n; i++)
            {
                double mx = double.NegativeInfinity;
                for (int j = i - len; j < i; j++) if (arr[j] > mx) mx = arr[j];
                o[i] = mx;
            }
            return o;
        }

        public static double[] PrevLowest(double[] arr, int len)
        {
            int n = arr.Length; double[] o = NaN(n);
            for (int i = len; i < n; i++)
            {
                double mn = double.PositiveInfinity;
                for (int j = i - len; j < i; j++) if (arr[j] < mn) mn = arr[j];
                o[i] = mn;
            }
            return o;
        }

        public static void BuildCompletedDaily(
            Bar[] bars,
            out bool[] d1034B, out bool[] d1034S, out bool[] dReady,
            out double[] dAdx14Out, out double[] dGapAtrOut)
        {
            int n = bars.Length;
            d1034B = new bool[n]; d1034S = new bool[n]; dReady = new bool[n];
            dAdx14Out = NaN(n); dGapAtrOut = NaN(n);

            List<Bar> dBars = new List<Bar>();
            int[] prevDayIdx = new int[n];

            int curDay = -1;
            Bar acc = null;
            for (int i = 0; i < n; i++)
            {
                DateTime dt = DateTimeOffset.FromUnixTimeMilliseconds(bars[i].OpenMs).UtcDateTime;
                int dk = dt.Year * 10000 + dt.Month * 100 + dt.Day;
                if (curDay != -1 && dk != curDay && acc != null)
                    dBars.Add(acc);

                prevDayIdx[i] = dBars.Count - 1;
                if (dk != curDay || acc == null)
                {
                    acc = new Bar { O = bars[i].O, H = bars[i].H, L = bars[i].L, C = bars[i].C };
                    curDay = dk;
                }
                else
                {
                    if (bars[i].H > acc.H) acc.H = bars[i].H;
                    if (bars[i].L < acc.L) acc.L = bars[i].L;
                    acc.C = bars[i].C;
                }
            }

            Bar[] da = dBars.ToArray();
            int dn = da.Length;
            double[] dCloses = new double[dn];
            for (int j = 0; j < dn; j++) dCloses[j] = da[j].C;
            double[] dE10 = Ema(dCloses, 10);
            double[] dE34 = Ema(dCloses, 34);
            double[] dAtr = Atr(da, 14);
            double[] dAdx = Adx(da, 14);

            for (int i = 0; i < n; i++)
            {
                int di = prevDayIdx[i];
                if (di < 0) continue;
                if (!double.IsNaN(dE10[di]) && !double.IsNaN(dE34[di]))
                {
                    dReady[i] = true;
                    d1034B[i] = dCloses[di] > dE34[di] && dE10[di] > dE34[di];
                    d1034S[i] = dCloses[di] < dE34[di] && dE10[di] < dE34[di];
                }
                if (!double.IsNaN(dAdx[di])) dAdx14Out[i] = dAdx[di];
                if (!double.IsNaN(dE10[di]) && !double.IsNaN(dE34[di]) && !double.IsNaN(dAtr[di]) && dAtr[di] > 0)
                    dGapAtrOut[i] = Math.Abs(dE10[di] - dE34[di]) / dAtr[di];
            }
        }

        private static void AddStat(Stats st, Trade t)
        {
            st.N++;
            if (t.Pnl > 0) { st.Wins++; st.Gw += t.Pnl; st.SumWinR += t.RMult; }
            else { st.Losses++; st.Gl += Math.Abs(t.Pnl); st.SumLossR += Math.Abs(t.RMult); }
            st.SumR += t.RMult;
        }

        public static SymResult RunSymbol(string csvPath, string sym, Cfg cfg)
        {
            Bar[] bars = LoadCsv(csvPath);
            int n = bars.Length;
            double[] closes = new double[n], highs = new double[n], lows = new double[n], opens = new double[n];
            for (int i = 0; i < n; i++) { closes[i] = bars[i].C; highs[i] = bars[i].H; lows[i] = bars[i].L; opens[i] = bars[i].O; }

            double[] ema20 = Ema(closes, 20), ema50 = Ema(closes, 50), ema200 = Ema(closes, 200);
            double[] atr14 = Atr(bars, 14), atr42 = Atr(bars, 42);
            double[] adx4h = Adx(bars, 14);
            double[] rsi7 = Rsi(closes, 7);
            double[] bbMid = Sma(closes, cfg.BbLen), bbSd = Stdev(closes, cfg.BbLen);
            double[] bbW = NaN(n);
            for (int i = 0; i < n; i++) if (!double.IsNaN(bbMid[i]) && !double.IsNaN(bbSd[i]) && bbMid[i] > 0) bbW[i] = (2.0 * cfg.BbMult * bbSd[i]) / bbMid[i];
            double[] bbWSma30 = Sma(bbW, 30);
            double[] hh10Prev = PrevHighest(highs, 10), ll10Prev = PrevLowest(lows, 10);
            double[] hh20Prev = PrevHighest(highs, 20), ll20Prev = PrevLowest(lows, 20);

            bool[] d1034B, d1034S, dReady;
            double[] dAdx14, dGapAtr;
            BuildCompletedDaily(bars, out d1034B, out d1034S, out dReady, out dAdx14, out dGapAtr);

            int warmup = 300;
            int splitIdx = warmup + (n - warmup) / 2;
            double fee = 0.0005;
            double initEq = 10000.0;
            double eq = initEq, peak = initEq, maxDdPct = 0.0;

            SymResult res = new SymResult { Sym = sym, TestBars = Math.Max(1, n - 1 - warmup) };

            bool hasPos = false;
            int dir = 0, entryBar = -1, sigBar = -1;
            bool isOos = false, splitActive = false, tp1Hit = false, tradeUnilat = false;
            string tradeLeg = "";
            double entry = 0, qty = 0, remQty = 0, curSl = 0, tp1 = 0, tp2 = 0, bePx = 0, peakFav = 0;
            double riskDollar = 0, realizedPnl = 0;
            int lastSig = -999;

            for (int i = warmup; i < n - 1; i++)
            {
                Bar b = bars[i];

                // 1) Position management
                if (hasPos && i > entryBar)
                {
                    bool closedAll = false;
                    double finalExitPx = double.NaN;
                    string reason = "";

                    if (!splitActive)
                    {
                        double exitPx = double.NaN;
                        if (dir == 1)
                        {
                            if (b.O <= curSl) { exitPx = b.O; reason = "跳空止损"; }
                            else if (b.L <= curSl) { exitPx = curSl; reason = "触发止损"; }
                            else if (b.O >= tp1) { exitPx = b.O; reason = "跳空止盈"; }
                            else if (b.H >= tp1) { exitPx = tp1; reason = "触发止盈"; }
                        }
                        else
                        {
                            if (b.O >= curSl) { exitPx = b.O; reason = "跳空止损"; }
                            else if (b.H >= curSl) { exitPx = curSl; reason = "触发止损"; }
                            else if (b.O <= tp1) { exitPx = b.O; reason = "跳空止盈"; }
                            else if (b.L <= tp1) { exitPx = tp1; reason = "触发止盈"; }
                        }
                        if (!double.IsNaN(exitPx))
                        {
                            double gross = dir == 1 ? remQty * (exitPx - entry) : remQty * (entry - exitPx);
                            realizedPnl += gross - remQty * exitPx * fee;
                            finalExitPx = exitPx;
                            closedAll = true;
                        }
                    }
                    else
                    {
                        // Partial TP mode
                        if (!tp1Hit)
                        {
                            bool hitSl = (dir == 1) ? (b.O <= curSl || b.L <= curSl) : (b.O >= curSl || b.H >= curSl);
                            if (hitSl)
                            {
                                double slPx = (dir == 1) ? (b.O <= curSl ? b.O : curSl) : (b.O >= curSl ? b.O : curSl);
                                reason = ((dir == 1 && b.O <= curSl) || (dir == -1 && b.O >= curSl)) ? "全仓跳空止损" : "全仓触发止损";
                                double gross = dir == 1 ? remQty * (slPx - entry) : remQty * (entry - slPx);
                                realizedPnl += gross - remQty * slPx * fee;
                                finalExitPx = slPx;
                                closedAll = true;
                            }
                            else
                            {
                                bool hitTp1 = (dir == 1) ? (b.O >= tp1 || b.H >= tp1) : (b.O <= tp1 || b.L <= tp1);
                                if (hitTp1)
                                {
                                    double tp1Px = (dir == 1) ? (b.O >= tp1 ? b.O : tp1) : (b.O <= tp1 ? b.O : tp1);
                                    double halfQ = qty * 0.5;
                                    double gross1 = dir == 1 ? halfQ * (tp1Px - entry) : halfQ * (entry - tp1Px);
                                    realizedPnl += gross1 - halfQ * tp1Px * fee;
                                    remQty -= halfQ;
                                    tp1Hit = true;
                                    curSl = bePx;
                                    peakFav = (dir == 1) ? b.H : b.L;

                                    // Conservative: only if bar opened beyond TP2 would TP2 also fill same bar
                                    bool gapTp2 = (dir == 1) ? (b.O >= tp2) : (b.O <= tp2);
                                    if (gapTp2)
                                    {
                                        double gross2 = dir == 1 ? remQty * (b.O - entry) : remQty * (entry - b.O);
                                        realizedPnl += gross2 - remQty * b.O * fee;
                                        finalExitPx = b.O;
                                        reason = "跳空双止盈";
                                        closedAll = true;
                                    }
                                }
                            }
                        }
                        else
                        {
                            // Half already taken at TP1; check curSl (BE or trailed) BEFORE TP2
                            bool hitSl2 = (dir == 1) ? (b.O <= curSl || b.L <= curSl) : (b.O >= curSl || b.H >= curSl);
                            if (hitSl2)
                            {
                                double slPx2 = (dir == 1) ? (b.O <= curSl ? b.O : curSl) : (b.O >= curSl ? b.O : curSl);
                                bool isTrailGain = (dir == 1 && curSl > bePx + 1e-9) || (dir == -1 && curSl < bePx - 1e-9);
                                reason = isTrailGain ? "半仓止盈+移动止盈" : "半仓止盈+尾仓保本";
                                double gross2 = dir == 1 ? remQty * (slPx2 - entry) : remQty * (entry - slPx2);
                                realizedPnl += gross2 - remQty * slPx2 * fee;
                                finalExitPx = slPx2;
                                closedAll = true;
                            }
                            else
                            {
                                bool hitTp2 = (dir == 1) ? (b.O >= tp2 || b.H >= tp2) : (b.O <= tp2 || b.L <= tp2);
                                if (hitTp2)
                                {
                                    double tp2Px = (dir == 1) ? (b.O >= tp2 ? b.O : tp2) : (b.O <= tp2 ? b.O : tp2);
                                    reason = "半仓TP1+尾仓TP2";
                                    double gross2 = dir == 1 ? remQty * (tp2Px - entry) : remQty * (entry - tp2Px);
                                    realizedPnl += gross2 - remQty * tp2Px * fee;
                                    finalExitPx = tp2Px;
                                    closedAll = true;
                                }
                            }
                        }

                        // Update trailing stop at bar close if still holding remainder after TP1
                        if (!closedAll && tp1Hit && cfg.TrailAtr > 0 && !double.IsNaN(atr14[i]))
                        {
                            if (dir == 1)
                            {
                                if (b.H > peakFav) peakFav = b.H;
                                double cand = peakFav - cfg.TrailAtr * atr14[i];
                                if (cand > curSl) curSl = cand;
                            }
                            else
                            {
                                if (b.L < peakFav) peakFav = b.L;
                                double cand = peakFav + cfg.TrailAtr * atr14[i];
                                if (cand < curSl) curSl = cand;
                            }
                        }
                    }

                    if (closedAll)
                    {
                        eq += realizedPnl;
                        if (eq > peak) peak = eq;
                        double dd = peak > 0 ? (peak - eq) / peak * 100.0 : 0.0;
                        if (dd > maxDdPct) maxDdPct = dd;

                        Trade tr = new Trade
                        {
                            Sym = sym, Leg = tradeLeg, IsUnilateral = tradeUnilat,
                            SigMs = bars[sigBar].OpenMs, EntryMs = bars[entryBar].OpenMs, ExitMs = b.OpenMs,
                            Dir = dir, Entry = entry, Sl = curSl, Tp1 = tp1, Tp2 = tp2, Exit = finalExitPx,
                            Pnl = realizedPnl, RMult = riskDollar > 0 ? realizedPnl / riskDollar : 0.0,
                            Reason = reason, IsOos = isOos
                        };
                        res.Trades.Add(tr);
                        AddStat(res.All, tr);
                        if (tr.IsOos) AddStat(res.Oos, tr); else AddStat(res.Is, tr);
                        hasPos = false;
                    }
                }

                // 2) Signal evaluation
                bool cdCheck = cfg.Round1Cooldown ? (i - lastSig >= 4) : (!hasPos && i - lastSig >= 4);
                if (!cdCheck) continue;

                if (double.IsNaN(ema200[i]) || double.IsNaN(atr14[i]) || double.IsNaN(rsi7[i]) || double.IsNaN(bbMid[i]) || double.IsNaN(bbSd[i])) continue;
                if (cfg.UseEffAtr && double.IsNaN(atr42[i])) continue;
                if (cfg.SkipWeekend && (b.UtcDay == DayOfWeek.Saturday || b.UtcDay == DayOfWeek.Sunday)) continue;

                double effAtr = cfg.UseEffAtr ? Math.Max(atr14[i], atr42[i]) : atr14[i];
                if (effAtr <= 0) continue;

                double rng = b.H - b.L, body = Math.Abs(b.C - b.O);
                if (cfg.MinBarRatio > 0 && rng < cfg.MinBarRatio * effAtr) continue;
                if (body > cfg.MaxBodyMult * effAtr) continue;

                bool dL = !dReady[i] || d1034B[i];
                bool dS = !dReady[i] || d1034S[i];

                int sDir = 0;
                double sigSlMult = cfg.SlMult;
                double sigTp1R = cfg.Tp1R;
                string sigLeg = "回调";

                // Pullback leg (Baseline + Dir 1)
                if (cfg.Dir3Mode != 1 && cfg.Dir3Mode != 2)
                {
                    double bbLo = bbMid[i] - cfg.BbMult * bbSd[i], bbHi = bbMid[i] + cfg.BbMult * bbSd[i];
                    double bbLo1 = bbMid[i - 1] - cfg.BbMult * bbSd[i - 1], bbHi1 = bbMid[i - 1] + cfg.BbMult * bbSd[i - 1];
                    double rMin2 = Math.Min(rsi7[i], rsi7[i - 1]), rMax2 = Math.Max(rsi7[i], rsi7[i - 1]);

                    bool extL = (lows[i] <= bbLo || lows[i - 1] <= bbLo1) && rMin2 <= cfg.RsiCut;
                    bool extS = (highs[i] >= bbHi || highs[i - 1] >= bbHi1) && rMax2 >= (100.0 - cfg.RsiCut);

                    if (cfg.Dir1Mode == 1)
                    {
                        bool midL = (lows[i] <= bbMid[i] || lows[i - 1] <= bbMid[i - 1]) && rMin2 <= (cfg.RsiCut - 3.0);
                        bool midS = (highs[i] >= bbMid[i] || highs[i - 1] >= bbMid[i - 1]) && rMax2 >= (100.0 - (cfg.RsiCut - 3.0));
                        extL = extL || midL;
                        extS = extS || midS;
                    }
                    else if (cfg.Dir1Mode == 2 && !double.IsNaN(ema20[i]) && !double.IsNaN(ema20[i - 1]))
                    {
                        bool eL = (lows[i] <= ema20[i] || lows[i - 1] <= ema20[i - 1]) && rMin2 <= 28.0;
                        bool eS = (highs[i] >= ema20[i] || highs[i - 1] >= ema20[i - 1]) && rMax2 >= 72.0;
                        extL = extL || eL;
                        extS = extS || eS;
                    }

                    if (dL && extL && b.C > bbLo && b.C > b.O && rsi7[i] > rsi7[i - 1]) sDir = 1;
                    else if (dS && extS && b.C < bbHi && b.C < b.O && rsi7[i] < rsi7[i - 1]) sDir = -1;
                }

                // Breakout legs (Dir 3)
                if (sDir == 0 && cfg.Dir3Mode != 0)
                {
                    bool useSqz = (cfg.Dir3Mode == 1 || cfg.Dir3Mode == 3);
                    bool useDon = (cfg.Dir3Mode == 2 || cfg.Dir3Mode == 4);
                    if (useSqz && !double.IsNaN(bbWSma30[i]) && !double.IsNaN(hh10Prev[i]))
                    {
                        bool recentSqz = false;
                        for (int k = 0; k <= 6; k++)
                        {
                            int j = i - k;
                            if (j >= 0 && !double.IsNaN(bbW[j]) && !double.IsNaN(bbWSma30[j]) && bbW[j] < 0.85 * bbWSma30[j]) { recentSqz = true; break; }
                        }
                        double bbHi = bbMid[i] + cfg.BbMult * bbSd[i], bbLo = bbMid[i] - cfg.BbMult * bbSd[i];
                        if (recentSqz)
                        {
                            if (dL && b.C > bbHi && b.C > hh10Prev[i] && b.C > b.O) { sDir = 1; sigSlMult = 2.2; sigTp1R = 2.0; sigLeg = "缩口突破"; }
                            else if (dS && b.C < bbLo && b.C < ll10Prev[i] && b.C < b.O) { sDir = -1; sigSlMult = 2.2; sigTp1R = 2.0; sigLeg = "缩口破位"; }
                        }
                    }
                    else if (useDon && !double.IsNaN(hh20Prev[i]) && !double.IsNaN(hh20Prev[i - 1]))
                    {
                        if (dL && b.C > ema200[i] && b.C > hh20Prev[i] && closes[i - 1] <= hh20Prev[i - 1] && b.C > b.O) { sDir = 1; sigSlMult = 2.5; sigTp1R = 2.0; sigLeg = "唐奇安突破"; }
                        else if (dS && b.C < ema200[i] && b.C < ll20Prev[i] && closes[i - 1] >= ll20Prev[i - 1] && b.C < b.O) { sDir = -1; sigSlMult = 2.5; sigTp1R = 2.0; sigLeg = "唐奇安破位"; }
                    }
                }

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

                    double sigSl = sDir == 1 ? (b.C - sigSlMult * effAtr) : (b.C + sigSlMult * effAtr);
                    double ent = bars[i + 1].O;
                    double sd = sDir == 1 ? (ent - sigSl) : (sigSl - ent);
                    if (sd <= 0 || sd > 4.0 * effAtr) continue;

                    double rDol = eq * 0.01;
                    double q = Math.Min(rDol / sd, (eq * 0.999) / (ent * (1.0 + fee)));
                    if (q <= 0) continue;

                    // Regime detection at signal bar i close (Strict Zero-Lookahead!)
                    bool isUnilat = false;
                    if (cfg.SplitMode == 1) isUnilat = true;
                    else if (cfg.SplitMode == 2)
                    {
                        bool dAdxOk = !double.IsNaN(dAdx14[i]) && dAdx14[i] >= 22.0;
                        bool hAdxOk = !double.IsNaN(adx4h[i]) && adx4h[i] >= 22.0;
                        isUnilat = dAdxOk && hAdxOk;
                    }
                    else if (cfg.SplitMode == 3)
                    {
                        bool dStrong = (!double.IsNaN(dAdx14[i]) && dAdx14[i] >= 20.0) || (!double.IsNaN(dGapAtr[i]) && dGapAtr[i] >= 0.8);
                        bool hAdxOk = !double.IsNaN(adx4h[i]) && adx4h[i] >= 20.0;
                        bool hEmaAligned = !double.IsNaN(ema50[i]) && ((sDir == 1 && b.C > ema200[i] && ema50[i] > ema200[i]) || (sDir == -1 && b.C < ema200[i] && ema50[i] < ema200[i]));
                        isUnilat = dStrong && hAdxOk && hEmaAligned;
                    }

                    bool useSplit = (cfg.SplitMode != 0) && isUnilat && (sigLeg == "回调");
                    if (useSplit) res.UnilateralTrades++;

                    hasPos = true;
                    dir = sDir;
                    sigBar = i;
                    entryBar = i + 1;
                    entry = ent;
                    qty = q;
                    remQty = q;
                    curSl = sigSl;
                    tp1 = dir == 1 ? (ent + sigTp1R * sd) : (ent - sigTp1R * sd);
                    tp2 = dir == 1 ? (ent + cfg.Tp2R * sd) : (ent - cfg.Tp2R * sd);
                    bePx = dir == 1 ? (ent * 1.0012) : (ent * 0.9988);
                    splitActive = useSplit;
                    tp1Hit = false;
                    tradeUnilat = useSplit;
                    tradeLeg = sigLeg;
                    peakFav = ent;
                    riskDollar = rDol;
                    realizedPnl = -(qty * entry * fee);
                    isOos = i >= splitIdx;
                }
            }

            if (hasPos)
            {
                double exitPx = bars[n - 1].C;
                double gross = dir == 1 ? remQty * (exitPx - entry) : remQty * (entry - exitPx);
                realizedPnl += gross - remQty * exitPx * fee;
                eq += realizedPnl;
                if (eq > peak) peak = eq;
                double dd = peak > 0 ? (peak - eq) / peak * 100.0 : 0.0;
                if (dd > maxDdPct) maxDdPct = dd;

                Trade tr = new Trade
                {
                    Sym = sym, Leg = tradeLeg, IsUnilateral = tradeUnilat,
                    SigMs = bars[sigBar].OpenMs, EntryMs = bars[entryBar].OpenMs, ExitMs = bars[n - 1].OpenMs,
                    Dir = dir, Entry = entry, Sl = curSl, Tp1 = tp1, Tp2 = tp2, Exit = exitPx,
                    Pnl = realizedPnl, RMult = riskDollar > 0 ? realizedPnl / riskDollar : 0.0,
                    Reason = "期末平仓", IsOos = isOos
                };
                res.Trades.Add(tr);
                AddStat(res.All, tr);
                if (tr.IsOos) AddStat(res.Oos, tr); else AddStat(res.Is, tr);
            }

            res.RetPct = (eq / initEq - 1.0) * 100.0;
            res.MaxDdPct = maxDdPct;
            return res;
        }

        public static ExpSummary RunGroup(string marketGroup, string[] files, Cfg cfg)
        {
            ExpSummary es = new ExpSummary { MarketGroup = marketGroup, Cfg = cfg, SymCount = files.Length };
            double sumRet = 0, worstDd = 0, sumDaily = 0;
            foreach (string f in files)
            {
                string sym = Path.GetFileNameWithoutExtension(f).Replace("bn_us_", "").Replace("bn_crypto_", "").Replace("_4h", "");
                SymResult sr = RunSymbol(f, sym, cfg);
                es.PerSym.Add(sr);
                es.UnilateralTrades += sr.UnilateralTrades;
                if (sr.RetPct > 0) es.WinSyms++;
                sumRet += sr.RetPct;
                if (sr.MaxDdPct > worstDd) worstDd = sr.MaxDdPct;
                double days = sr.TestBars / 6.0;
                if (days > 0) sumDaily += sr.All.N / days;
                foreach (Trade t in sr.Trades)
                {
                    AddStat(es.All, t);
                    if (t.IsOos) AddStat(es.Oos, t); else AddStat(es.Is, t);
                }
            }
            int sc = Math.Max(1, files.Length);
            es.AvgRetPct = sumRet / sc;
            es.WorstDdPct = worstDd;
            es.EstDaily27 = (sumDaily / sc) * 27.0;
            return es;
        }

        public static string FmtUtc8(long ms)
        {
            return DateTimeOffset.FromUnixTimeMilliseconds(ms).ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture);
        }
    }
}
'@

Add-Type -TypeDefinition $code -Language CSharp

$usFiles = Get-ChildItem -Path $DataDir -Filter "bn_us_*_4h.csv" | Sort-Object Name | ForEach-Object { $_.FullName }
$crFiles = Get-ChildItem -Path $DataDir -Filter "bn_crypto_*_4h.csv" | Sort-Object Name | ForEach-Object { $_.FullName }

function New-BaseCfg($groupTag, $name, $cat, $isUs, $overrides) {
    $c = New-Object SopV4Upgrades.Cfg
    $c.GroupTag = $groupTag
    $c.Name = $name
    $c.Category = $cat
    if ($isUs) {
        $c.BbLen = 42; $c.BbMult = 1.8; $c.RsiCut = 35.0; $c.UseEffAtr = $true
        $c.SkipWeekend = $true; $c.MinBarRatio = 0.35; $c.MaxBodyMult = 2.4; $c.SlMult = 2.5
        $c.Tp1R = 1.15; $c.Round1Cooldown = $false
    } else {
        $c.BbLen = 20; $c.BbMult = 1.8; $c.RsiCut = 30.0; $c.UseEffAtr = $false
        $c.SkipWeekend = $false; $c.MinBarRatio = 0.0; $c.MaxBodyMult = 2.2; $c.SlMult = 2.0
        $c.Tp1R = 1.15; $c.Round1Cooldown = $true
    }
    $c.Dir1Mode = 0; $c.SplitMode = 0; $c.Tp2R = 2.5; $c.TrailAtr = 0.0; $c.Dir3Mode = 0
    foreach ($k in $overrides.Keys) { $c.$k = $overrides[$k] }
    return $c
}

function Build-Matrix($groupTag, $isUs) {
    return @(
        (New-BaseCfg $groupTag "现行基线 (单一1.15倍止盈)" "基线" $isUs @{})
        (New-BaseCfg $groupTag "方向1A：中轨+极端RSI补位" "方向1：反抽补位" $isUs @{ Dir1Mode = 1 })
        (New-BaseCfg $groupTag "方向1B：EMA20+超极端RSI补位" "方向1：反抽补位" $isUs @{ Dir1Mode = 2 })
        (New-BaseCfg $groupTag "方向1C：缩短布林周期(BB24)" "方向1：反抽补位" $isUs @{ BbLen = 24; UseEffAtr = $true })
        (New-BaseCfg $groupTag "方向2A：无检测全部分批 (TP2=2.5倍)" "方向2：分批止盈" $isUs @{ SplitMode = 1; Tp2R = 2.5; TrailAtr = 0.0 })
        (New-BaseCfg $groupTag "方向2B：双周期ADX≥22自适应 (TP2=2.5倍)" "方向2：分批止盈" $isUs @{ SplitMode = 2; Tp2R = 2.5; TrailAtr = 0.0 })
        (New-BaseCfg $groupTag "方向2C：双周期ADX≥22自适应 (TP2=3.0+移动止损)" "方向2：分批止盈" $isUs @{ SplitMode = 2; Tp2R = 3.0; TrailAtr = 2.0 })
        (New-BaseCfg $groupTag "方向2D：日线+均线+ADX共振 (TP2=2.5倍)" "方向2：分批止盈" $isUs @{ SplitMode = 3; Tp2R = 2.5; TrailAtr = 0.0 })
        (New-BaseCfg $groupTag "方向2E：日线+均线+ADX共振 (TP2=3.0+移动止损)" "方向2：分批止盈" $isUs @{ SplitMode = 3; Tp2R = 3.0; TrailAtr = 2.0 })
        (New-BaseCfg $groupTag "方向3A-独立：布林缩口突破" "方向3：突破腿" $isUs @{ Dir3Mode = 1; Round1Cooldown = $false })
        (New-BaseCfg $groupTag "方向3B-独立：唐奇安20顺势突破" "方向3：突破腿" $isUs @{ Dir3Mode = 2; Round1Cooldown = $false })
        (New-BaseCfg $groupTag "方向3C-合体：基线回调+布林缩口突破" "方向3：突破腿" $isUs @{ Dir3Mode = 3 })
        (New-BaseCfg $groupTag "方向3D-合体：基线回调+唐奇安20突破" "方向3：突破腿" $isUs @{ Dir3Mode = 4 })
    )
}

$usMatrix = Build-Matrix "币安美股永续 (12只)" $true
$crMatrix = Build-Matrix "币安加密永续 (7只)" $false

$usRes = @(); foreach ($c in $usMatrix) { $usRes += [SopV4Upgrades.Engine]::RunGroup($c.GroupTag, [string[]]$usFiles, $c) }
$crRes = @(); foreach ($c in $crMatrix) { $crRes += [SopV4Upgrades.Engine]::RunGroup($c.GroupTag, [string[]]$crFiles, $c) }

Write-Host "=== SOP v4 三大方向对比实测汇总 ==="
foreach ($r in ($usRes + $crRes)) {
    $uniPct = if ($r.All.N -gt 0) { $r.UnilateralTrades * 100.0 / $r.All.N } else { 0.0 }
    Write-Host ("{0,-15} | {1,-32} | N={2,3} | WR={3:F1}% Payoff={4:F2} PF={5:F2} AvgRet={6:+0.00;-0.00;0.00}% WstDD={7:F1}% WinS={8}/{9} Uni={10:F0}% | OOS_WR={11:F1}% OOS_PF={12:F2}" -f `
        $r.MarketGroup, $r.Cfg.Name, $r.All.N, $r.All.Wr, $r.All.PayoffRatio, $r.All.Pf, $r.AvgRetPct, $r.WorstDdPct, $r.WinSyms, $r.SymCount, $uniPct, $r.Oos.Wr, $r.Oos.Pf)
}

$inv = [System.Globalization.CultureInfo]::InvariantCulture
$nowStr = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss", $inv)
$sb = New-Object System.Text.StringBuilder

[void]$sb.AppendLine('# SOP v4 三大优化方向与「震荡/单边自适应分批止盈」本地实测报告')
[void]$sb.AppendLine('')
[void]$sb.AppendLine("> 生成时间：$nowStr (北京时间 UTC+8) | 回测脚本：[run_backtest_v4_upgrades.ps1](file:///D:/WORKING/SOP_Trading_Workspace/backtest/run_backtest_v4_upgrades.ps1)")
[void]$sb.AppendLine('')
[void]$sb.AppendLine('## 一、实验规则与检测指标说明')
[void]$sb.AppendLine('- **数据源与基线**：完全沿用 19 份币安真实 `4H` 合约 K 线（美股 12 只基线为`通用稳健版 BB42`；加密 7 只基线为`加密敏捷版 BB20`），次根开盘成交、双边 `0.10%` 吃单手续费、盘中止损优先。')
[void]$sb.AppendLine('- **平均盈亏比 vs 盈亏比因子**：`平均盈亏比` = 盈利单平均倍风险 ÷ 亏损单平均倍风险（单笔赔率）；`盈亏比因子` = 总盈利金额 ÷ 总亏损金额（综合盈利能力）。')
[void]$sb.AppendLine('- **方向 2「震荡 vs 单边」双周期检测规则（零未来函数，仅读已收盘 UTC 日线 + 当前已收盘 4H）**：')
[void]$sb.AppendLine('  - **震荡行情**：100% 仓位走单一 `1.15倍` 固定止盈；')
[void]$sb.AppendLine('  - **单边行情**：达到 `1.15倍` 先平半仓（50%），剩余半仓立即把止损移至保本位（含 `0.12%` 手续费缓冲），继续博弈 `TP2 = 2.5倍` 或 `TP2 = 3.0倍 + 2倍ATR移动止损`。')
[void]$sb.AppendLine('  - **检测方案 A（双周期 ADX）**：`日线 ADX(14) ≥ 22 且 4H ADX(14) ≥ 22` → 单边。')
[void]$sb.AppendLine('  - **检测方案 B（日线+均线+ADX共振）**：`(日线 ADX ≥ 20 或 日线EMA10/34开口 ≥ 0.8倍日线ATR) 且 4H ADX ≥ 20 且 4H 顺 EMA50/EMA200 排列` → 单边。')

function Append-GroupTable($SbObj, $Title, $Results) {
    [void]$SbObj.AppendLine('')
    [void]$SbObj.AppendLine("## $Title")
    [void]$SbObj.AppendLine('')
    [void]$SbObj.AppendLine('| 所属方向 | 实验方案 | 交易笔数 | 胜率 | 平均盈亏比 | 盈亏比因子 | 单币平均净收益 | 最差单币回撤 | 盈利标的数 | 判单边分批占比 | 样本外胜率 | 样本外盈亏比因子 |')
    [void]$SbObj.AppendLine('| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |')
    foreach ($r in $Results) {
        $uniPct = if ($r.All.N -gt 0) { $r.UnilateralTrades * 100.0 / $r.All.N } else { 0.0 }
        $uniStr = if ($r.Cfg.SplitMode -eq 0) { "-" } else { ("{0:F0}%" -f $uniPct) }
        [void]$SbObj.AppendLine(('| {0} | {1} | {2} | {3:F1}% | {4:F2} : 1 | {5:F2} | {6:+0.00;-0.00;0.00}% | {7:F1}% | {8}/{9} | {10} | {11:F1}% | {12:F2} |' -f `
            $r.Cfg.Category, $r.Cfg.Name, $r.All.N, $r.All.Wr, $r.All.PayoffRatio, $r.All.Pf, $r.AvgRetPct, $r.WorstDdPct, $r.WinSyms, $r.SymCount, $uniStr, $r.Oos.Wr, $r.Oos.Pf))
    }
}

Append-GroupTable -SbObj $sb -Title '二、币安加密永续 7 只标的三大方向实测对比（基线：加密敏捷版 BB20）' -Results $crRes
Append-GroupTable -SbObj $sb -Title '三、币安美股永续 12 只标的三大方向实测对比（基线：通用稳健版 BB42）' -Results $usRes

# Red-box forensic case check
[void]$sb.AppendLine('')
[void]$sb.AppendLine('## 四、你截图中两个红框行情的专项复盘对照')
[void]$sb.AppendLine('')
[void]$sb.AppendLine('### 4.1 案例一：`BNBUSDT.P`（`2026-09-08` ~ `2026-09-26` 红框前起涨与拉升段）')
[void]$sb.AppendLine('')
[void]$sb.AppendLine('| 测试方案 | 该区间实际触发信号（北京时间） | 方向 | 进场价 | 平仓原因 | 单笔盈亏 | 是否判单边分批 |')
[void]$sb.AppendLine('| :--- | :--- | :---: | ---: | :---: | ---: | :---: |')

$pickCr = @($crRes[0], $crRes[1], $crRes[5], $crRes[7], $crRes[11], $crRes[12])
foreach ($r in $pickCr) {
    $sr = $r.PerSym | Where-Object { $_.Sym -eq "BNBUSDT" } | Select-Object -First 1
    $hits = @($sr.Trades | Where-Object {
        $dtStr = [SopV4Upgrades.Engine]::FmtUtc8($_.SigMs)
        $dtStr -ge "2026-09-08 00:00" -and $dtStr -le "2026-09-26 23:59"
    })
    if ($hits.Count -eq 0) {
        [void]$sb.AppendLine(('| {0} | （未触发） | - | - | - | - | - |' -f $r.Cfg.Name))
    } else {
        foreach ($t in $hits) {
            $dStr = if ($t.Dir -eq 1) { "做多" } else { "做空" }
            $uStr = if ($t.IsUnilateral) { "是(单边分批)" } else { "否(单一止盈)" }
            [void]$sb.AppendLine(('| {0} | {1} ({2}) | {3} | {4:F2} | {5} | {6:+0.00;-0.00;0.00}倍 | {7} |' -f `
                $r.Cfg.Name, [SopV4Upgrades.Engine]::FmtUtc8($t.SigMs), $t.Leg, $dStr, $t.Entry, $t.Reason, $t.RMult, $uStr))
        }
    }
}

[void]$sb.AppendLine('')
[void]$sb.AppendLine('### 4.2 案例二：`GOOGLUSDT.P`（`2026-10-14` ~ `2026-11-06` 见顶暴跌与反抽段）')
[void]$sb.AppendLine('')
[void]$sb.AppendLine('| 测试方案 | 该区间实际触发信号（北京时间） | 方向 | 进场价 | 平仓原因 | 单笔盈亏 | 是否判单边分批 |')
[void]$sb.AppendLine('| :--- | :--- | :---: | ---: | :---: | ---: | :---: |')

$pickUs = @($usRes[0], $usRes[1], $usRes[3], $usRes[5], $usRes[7], $usRes[11], $usRes[12])
foreach ($r in $pickUs) {
    $sr = $r.PerSym | Where-Object { $_.Sym -eq "GOOGLUSDT" } | Select-Object -First 1
    $hits = @($sr.Trades | Where-Object {
        $dtStr = [SopV4Upgrades.Engine]::FmtUtc8($_.SigMs)
        $dtStr -ge "2026-10-14 00:00" -and $dtStr -le "2026-11-06 23:59"
    })
    if ($hits.Count -eq 0) {
        [void]$sb.AppendLine(('| {0} | （红框内无信号） | - | - | - | - | - |' -f $r.Cfg.Name))
    } else {
        foreach ($t in $hits) {
            $dStr = if ($t.Dir -eq 1) { "做多" } else { "做空" }
            $uStr = if ($t.IsUnilateral) { "是(单边分批)" } else { "否(单一止盈)" }
            [void]$sb.AppendLine(('| {0} | {1} ({2}) | {3} | {4:F2} | {5} | {6:+0.00;-0.00;0.00}倍 | {7} |' -f `
                $r.Cfg.Name, [SopV4Upgrades.Engine]::FmtUtc8($t.SigMs), $t.Leg, $dStr, $t.Entry, $t.Reason, $t.RMult, $uStr))
        }
    }
}

$outDir = Split-Path $OutReport -Parent
if (!(Test-Path $outDir)) { New-Item -ItemType Directory -Path $outDir -Force | Out-Null }
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($OutReport, $sb.ToString(), $utf8NoBom)
Write-Host "Upgrade report written to: $OutReport"
