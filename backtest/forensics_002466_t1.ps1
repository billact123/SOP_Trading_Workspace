$ErrorActionPreference = 'Stop'

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataDir = Join-Path $BaseDir 'data'

$CSharpCode = @'
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;

namespace SopForensics002466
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
    }

    public class SignalInfo
    {
        public string Tier;
        public string Name;
        public string OrigTier;
        public double Sl;
        public double Tp1;
        public double SlPct;
        public bool IsDeathCross;
        public bool HistRising;
        public bool MvNegative;
    }

    public class BarEvent
    {
        public int Index;
        public SignalInfo LongSig;
        public bool WarnOb;
        public double Atr;
    }

    public class TradeRecord
    {
        public string Sym;
        public string Tier;
        public string Name;
        public int SigBar;
        public double Entry;
        public double Exit;
        public double Pnl;
        public double RMult;
        public string Reason;
        public bool IsDeathCross;
        public bool HistRising;
        public bool MvNegative;
    }

    public class SimResult
    {
        public double FinalEquity;
        public double RetPct;
        public double MaxDdPct;
        public List<TradeRecord> Trades = new List<TradeRecord>();
    }

    public class T1Stats
    {
        public int N;
        public int Wins;
        public double GrossWin;
        public double GrossLoss;
        public double SumR;
        public double Pf { get { return GrossLoss > 0 ? GrossWin / GrossLoss : (GrossWin > 0 ? 99.0 : 0.0); } }
        public double WinRate { get { return N > 0 ? (Wins * 100.0 / N) : 0.0; } }
        public double AvgR { get { return N > 0 ? (SumR / N) : 0.0; } }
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
                list.Add(b);
            }
            return list.ToArray();
        }

        private static double[] MakeNaN(int n) { double[] a = new double[n]; for (int i = 0; i < n; i++) a[i] = double.NaN; return a; }

        public static double[] PineSma(double[] arr, int len)
        {
            int n = arr.Length; double[] outArr = MakeNaN(n); double sum = 0.0; int vc = 0;
            for (int i = 0; i < n; i++)
            {
                double x = arr[i];
                if (!double.IsNaN(x) && !double.IsInfinity(x)) { sum += x; vc++; } else { sum = 0.0; vc = 0; continue; }
                if (i >= len) { double old = arr[i - len]; if (!double.IsNaN(old) && !double.IsInfinity(old)) sum -= old; }
                if (vc >= len) outArr[i] = sum / len;
            }
            return outArr;
        }

        public static double[] PineEma(double[] arr, int len)
        {
            int n = arr.Length; double[] outArr = MakeNaN(n); double alpha = 2.0 / (len + 1.0); double sum = 0.0; int count = 0; bool seeded = false;
            for (int i = 0; i < n; i++)
            {
                double x = arr[i];
                if (double.IsNaN(x) || double.IsInfinity(x)) { sum = 0.0; count = 0; seeded = false; continue; }
                if (!seeded) { sum += x; count++; if (count == len) { outArr[i] = sum / len; seeded = true; } }
                else outArr[i] = alpha * x + (1.0 - alpha) * outArr[i - 1];
            }
            return outArr;
        }

        public static double[] PineRma(double[] arr, int len)
        {
            int n = arr.Length; double[] outArr = MakeNaN(n); double sum = 0.0; int count = 0; bool seeded = false;
            for (int i = 0; i < n; i++)
            {
                double x = arr[i];
                if (double.IsNaN(x) || double.IsInfinity(x)) { sum = 0.0; count = 0; seeded = false; continue; }
                if (!seeded) { sum += x; count++; if (count == len) { outArr[i] = sum / len; seeded = true; } }
                else outArr[i] = (outArr[i - 1] * (len - 1) + x) / len;
            }
            return outArr;
        }

        public static double[] PineTr(Bar[] bars)
        {
            int n = bars.Length; double[] outArr = new double[n];
            for (int i = 0; i < n; i++)
            {
                if (i == 0) outArr[i] = bars[i].H - bars[i].L;
                else { double pc = bars[i - 1].C; outArr[i] = Math.Max(bars[i].H - bars[i].L, Math.Max(Math.Abs(bars[i].H - pc), Math.Abs(bars[i].L - pc))); }
            }
            return outArr;
        }

        public static double[] PineAtr(Bar[] bars, int len) { return PineRma(PineTr(bars), len); }

        public static double[] PineStdev(double[] arr, int len)
        {
            int n = arr.Length; double[] outArr = MakeNaN(n);
            for (int i = len - 1; i < n; i++)
            {
                double sum = 0.0; bool ok = true;
                for (int j = i - len + 1; j <= i; j++) { if (double.IsNaN(arr[j])) { ok = false; break; } sum += arr[j]; }
                if (!ok) continue;
                double mean = sum / len; double sq = 0.0;
                for (int j = i - len + 1; j <= i; j++) { double d = arr[j] - mean; sq += d * d; }
                outArr[i] = Math.Sqrt(sq / len);
            }
            return outArr;
        }

        public static double[] PineHighest(double[] arr, int len)
        {
            int n = arr.Length; double[] outArr = MakeNaN(n);
            for (int i = len - 1; i < n; i++)
            {
                double m = double.NegativeInfinity; bool ok = true;
                for (int j = i - len + 1; j <= i; j++) { if (double.IsNaN(arr[j])) { ok = false; break; } if (arr[j] > m) m = arr[j]; }
                if (ok) outArr[i] = m;
            }
            return outArr;
        }

        public static double[] PineLowest(double[] arr, int len)
        {
            int n = arr.Length; double[] outArr = MakeNaN(n);
            for (int i = len - 1; i < n; i++)
            {
                double m = double.PositiveInfinity; bool ok = true;
                for (int j = i - len + 1; j <= i; j++) { if (double.IsNaN(arr[j])) { ok = false; break; } if (arr[j] < m) m = arr[j]; }
                if (ok) outArr[i] = m;
            }
            return outArr;
        }

        public static double PineHighestSlice(double[] arr, int start, int end)
        {
            if (start < 0) return double.NaN; double m = double.NegativeInfinity;
            for (int k = start; k <= end; k++) if (arr[k] > m) m = arr[k]; return m;
        }

        public static double[] PineLinreg(double[] arr, int len)
        {
            int n = arr.Length; double[] outArr = MakeNaN(n);
            double sumX = (len * (len - 1)) / 2.0; double sumX2 = ((len - 1) * len * (2 * len - 1)) / 6.0; double denom = len * sumX2 - sumX * sumX;
            for (int i = len - 1; i < n; i++)
            {
                double sumY = 0.0; double sumXY = 0.0; bool ok = true;
                for (int x = 0; x < len; x++) { double y = arr[i - (len - 1 - x)]; if (double.IsNaN(y)) { ok = false; break; } sumY += y; sumXY += x * y; }
                if (!ok) continue;
                double slope = (len * sumXY - sumX * sumY) / denom; double intercept = (sumY - slope * sumX) / len;
                outArr[i] = intercept + slope * (len - 1);
            }
            return outArr;
        }

        public static double[] PinePivotHigh(double[] arr, int left, int right)
        {
            int n = arr.Length; double[] outArr = MakeNaN(n);
            for (int i = left + right; i < n; i++)
            {
                int p = i - right; double val = arr[p]; if (double.IsNaN(val)) continue;
                bool ok = true;
                for (int j = p - left; j < p; j++) if (double.IsNaN(arr[j]) || arr[j] > val) { ok = false; break; }
                if (!ok) continue;
                for (int j = p + 1; j <= p + right; j++) if (double.IsNaN(arr[j]) || arr[j] >= val) { ok = false; break; }
                if (ok) outArr[i] = val;
            }
            return outArr;
        }

        public static double[] PinePivotLow(double[] arr, int left, int right)
        {
            int n = arr.Length; double[] outArr = MakeNaN(n);
            for (int i = left + right; i < n; i++)
            {
                int p = i - right; double val = arr[p]; if (double.IsNaN(val)) continue;
                bool ok = true;
                for (int j = p - left; j < p; j++) if (double.IsNaN(arr[j]) || arr[j] < val) { ok = false; break; }
                if (!ok) continue;
                for (int j = p + 1; j <= p + right; j++) if (double.IsNaN(arr[j]) || arr[j] <= val) { ok = false; break; }
                if (ok) outArr[i] = val;
            }
            return outArr;
        }

        public static int[] ComputeBarssince(bool[] arr)
        {
            int n = arr.Length; int[] outArr = new int[n]; int last = -1;
            for (int i = 0; i < n; i++) { if (arr[i]) last = i; outArr[i] = last >= 0 ? (i - last) : -1; }
            return outArr;
        }

        private static void ComputeReversalCore(Bar[] bars, int lb, int conf, out bool[] rUp, out double[] rUpLo)
        {
            int n = bars.Length; double[] lows = new double[n];
            for (int i = 0; i < n; i++) lows[i] = bars[i].L;
            double[] ancLo = PineLowest(lows, Math.Max(1, lb - 1));
            bool[] isBAnc = new bool[n];
            for (int i = 1; i < n; i++) if (!double.IsNaN(ancLo[i - 1]) && bars[i].C < ancLo[i - 1]) isBAnc[i] = true;
            rUp = new bool[n]; rUpLo = MakeNaN(n);
            for (int i = conf + 1; i < n; i++)
            {
                if (!isBAnc[i])
                {
                    for (int k = 1; k <= conf + 1; k++)
                    {
                        if (isBAnc[i - k])
                        {
                            bool valid = true;
                            for (int j = 1; j < k; j++) if (bars[i - j].C < bars[i - k].L || bars[i - j].C > bars[i - k].H) { valid = false; break; }
                            if (valid && bars[i].C > bars[i - k].H) { rUp[i] = true; rUpLo[i] = bars[i - k].L; }
                            break;
                        }
                    }
                }
            }
        }

        private static void ComputeMacdV(Bar[] bars, out double[] mv, out double[] sig, out double[] hist)
        {
            int n = bars.Length; double[] closes = new double[n];
            for (int i = 0; i < n; i++) closes[i] = bars[i].C;
            double[] ema12 = PineEma(closes, 12); double[] ema26 = PineEma(closes, 26); double[] atr26 = PineAtr(bars, 26);
            mv = MakeNaN(n);
            for (int i = 0; i < n; i++) if (!double.IsNaN(ema12[i]) && !double.IsNaN(ema26[i]) && !double.IsNaN(atr26[i]) && atr26[i] > 0.0) mv[i] = ((ema12[i] - ema26[i]) / atr26[i]) * 100.0;
            sig = PineEma(mv, 9); hist = MakeNaN(n);
            for (int i = 0; i < n; i++) if (!double.IsNaN(mv[i]) && !double.IsNaN(sig[i])) hist[i] = mv[i] - sig[i];
        }

        // dcMode: 0=SOP_A_v1_CB (baseline), 1=Block_DC, 2=DG_DC, 3=DG_DC_NegOrFall, 4=Block_DC_NegOrFall, 5=DG_DC_Fall
        public static List<BarEvent> Generate1DSignals(Bar[] bars, int dcMode, bool dumpWindow, StringBuilder dumpSb, long dumpStartMs, long dumpEndMs)
        {
            CultureInfo inv = CultureInfo.InvariantCulture;
            int n = bars.Length;
            double[] closes = new double[n]; double[] highs = new double[n]; double[] lows = new double[n]; double[] vols = new double[n];
            for (int i = 0; i < n; i++) { closes[i] = bars[i].C; highs[i] = bars[i].H; lows[i] = bars[i].L; vols[i] = bars[i].V; }

            double[] ema20 = PineEma(closes, 20); double[] ema50 = PineEma(closes, 50);
            double[] ema144 = PineEma(closes, 144); double[] ema169 = PineEma(closes, 169); double[] ema200 = PineEma(closes, 200);
            double[] atr14 = PineAtr(bars, 14); double[] volMa = PineSma(vols, 20);
            double[] mv, mvSig, mvHist; ComputeMacdV(bars, out mv, out mvSig, out mvHist);
            double[] mvMin8 = PineLowest(mv, 8);

            double[] wvfHiC = PineHighest(closes, 20); double[] wvf = MakeNaN(n);
            for (int i = 0; i < n; i++) if (!double.IsNaN(wvfHiC[i]) && wvfHiC[i] > 0.0) wvf[i] = ((wvfHiC[i] - lows[i]) / wvfHiC[i]) * 100.0;
            double[] wvfStd = PineStdev(wvf, 20); double[] wvfMid = PineSma(wvf, 20); double[] wvfHiQ = PineHighest(wvf, 50);
            bool[] isFear = new bool[n];
            for (int i = 0; i < n; i++)
            {
                double up = (!double.IsNaN(wvfMid[i]) && !double.IsNaN(wvfStd[i])) ? (wvfMid[i] + 2.0 * wvfStd[i]) : double.NaN;
                double hq = !double.IsNaN(wvfHiQ[i]) ? (wvfHiQ[i] * 0.85) : double.NaN;
                if ((!double.IsNaN(up) && wvf[i] >= up) || (!double.IsNaN(hq) && wvf[i] >= hq)) isFear[i] = true;
            }
            int[] bsFear = ComputeBarssince(isFear);

            double[] sqzBasis = PineSma(closes, 20); double[] sqzDev = PineStdev(closes, 20); double[] sqzRma = PineSma(PineTr(bars), 20);
            double[] sqzHi20 = PineHighest(highs, 20); double[] sqzLo20 = PineLowest(lows, 20);
            double[] sqzRawDiff = MakeNaN(n); bool[] sqzOn = new bool[n]; bool[] sqzOff = new bool[n];
            for (int i = 0; i < n; i++)
            {
                if (!double.IsNaN(sqzBasis[i]) && !double.IsNaN(sqzDev[i]) && !double.IsNaN(sqzRma[i]))
                {
                    double upBB = sqzBasis[i] + 2.0 * sqzDev[i]; double loBB = sqzBasis[i] - 2.0 * sqzDev[i];
                    double upKC = sqzBasis[i] + 1.5 * sqzRma[i]; double loKC = sqzBasis[i] - 1.5 * sqzRma[i];
                    if (loBB > loKC && upBB < upKC) sqzOn[i] = true; if (loBB < loKC && upBB > upKC) sqzOff[i] = true;
                }
                if (!double.IsNaN(sqzHi20[i]) && !double.IsNaN(sqzLo20[i]) && !double.IsNaN(sqzBasis[i]))
                    sqzRawDiff[i] = closes[i] - (((sqzHi20[i] + sqzLo20[i]) / 2.0 + sqzBasis[i]) / 2.0);
            }
            double[] sqzVal = PineLinreg(sqzRawDiff, 20); int[] bsSqzOn = ComputeBarssince(sqzOn);
            double[] plArr = PinePivotLow(sqzVal, 5, 3); double[] phArr = PinePivotHigh(sqzVal, 5, 3);
            bool[] bullDiv = new bool[n]; bool[] bearDiv = new bool[n];
            int lastPlIdx = -1; double prevPlOsc = double.NaN; double prevPlPx = double.NaN;
            int lastPhIdx = -1; double prevPhOsc = double.NaN; double prevPhPx = double.NaN;
            for (int i = 8; i < n; i++)
            {
                if (!double.IsNaN(plArr[i]))
                {
                    int dist = lastPlIdx >= 0 ? (i - lastPlIdx) : -1;
                    if (dist >= 2 && dist <= 45 && !double.IsNaN(prevPlOsc) && sqzVal[i - 3] > prevPlOsc && lows[i - 3] < prevPlPx) bullDiv[i] = true;
                    lastPlIdx = i; prevPlOsc = sqzVal[i - 3]; prevPlPx = lows[i - 3];
                }
                if (!double.IsNaN(phArr[i]))
                {
                    int dist = lastPhIdx >= 0 ? (i - lastPhIdx) : -1;
                    if (dist >= 2 && dist <= 45 && !double.IsNaN(prevPhOsc) && sqzVal[i - 3] < prevPhOsc && highs[i - 3] > prevPhPx) bearDiv[i] = true;
                    lastPhIdx = i; prevPhOsc = sqzVal[i - 3]; prevPhPx = highs[i - 3];
                }
            }
            int[] bsBullDiv = ComputeBarssince(bullDiv); int[] bsBearDiv = ComputeBarssince(bearDiv);
            double[] shB = PinePivotHigh(highs, 3, 2); double sh0 = double.NaN, sh1 = double.NaN;
            bool[] revUpArr; double[] revUpLo; ComputeReversalCore(bars, 20, 3, out revUpArr, out revUpLo);
            double[] prevLowLb = PineLowest(lows, 12); double[] prevHighLb = PineHighest(highs, 12);
            double[] boxLowB = PineLowest(lows, 10); double[] boxHighB = PineHighest(highs, 10); double[] low5Arr = PineLowest(lows, 5);

            bool bullActive = false; double bullLow = 0.0; double bullHigh = 0.0; int bullBars = 0; bool bullHasVol = false;
            int lastLongBar = -999; bool t3Locked = false; double lastT3Sl = double.NaN; bool trackingT3Sl = false;

            List<BarEvent> events = new List<BarEvent>(n);
            BarEvent ev0 = new BarEvent(); ev0.Index = 0; ev0.Atr = atr14[0]; events.Add(ev0);

            for (int i = 1; i < n; i++)
            {
                if (!double.IsNaN(shB[i])) { sh1 = sh0; sh0 = shB[i]; }
                double effEma200 = !double.IsNaN(ema200[i]) ? ema200[i] : !double.IsNaN(ema144[i]) ? ema144[i] : ema50[i];
                double effEma144 = !double.IsNaN(ema144[i]) ? ema144[i] : effEma200;
                double effEma169 = !double.IsNaN(ema169[i]) ? ema169[i] : effEma200;
                double a14 = atr14[i];
                bool hasVol = !double.IsNaN(vols[i]) && vols[i] > 0.0 && !double.IsNaN(volMa[i]) && volMa[i] > 0.0;

                if (trackingT3Sl && !double.IsNaN(lastT3Sl) && closes[i] < lastT3Sl) { t3Locked = true; trackingT3Sl = false; }
                if (t3Locked)
                {
                    if ((!double.IsNaN(effEma200) && closes[i] > effEma200) || (!double.IsNaN(ema20[i]) && closes[i] > ema20[i]) || bullDiv[i]) t3Locked = false;
                }

                double curMv = mv[i]; double curSig = mvSig[i]; double curH = mvHist[i]; double prevH = mvHist[i - 1]; double prevMv = mv[i - 1];
                bool macdvRising = !double.IsNaN(curH) && !double.IsNaN(prevH) && curH > prevH;
                bool recentFear = bsFear[i] >= 0 && bsFear[i] <= 8;
                bool recentBullDiv = bsBullDiv[i] >= 0 && bsBullDiv[i] <= 10;
                bool recentBearDiv15 = bsBearDiv[i] >= 0 && bsBearDiv[i] <= 15;
                bool hadSqzOn = bsSqzOn[i] >= 0 && bsSqzOn[i] <= 6;
                bool sqzRising = !double.IsNaN(sqzVal[i]) && !double.IsNaN(sqzVal[i - 1]) && sqzVal[i] > sqzVal[i - 1];

                bool isBullAnchor = !double.IsNaN(prevLowLb[i - 1]) && closes[i] < prevLowLb[i - 1];
                bool isAnchorVolOk = !hasVol || vols[i] > volMa[i] * 1.4;
                bool isConfirmVolOk = !hasVol || vols[i] > volMa[i] * 1.2;

                if (isBullAnchor && isAnchorVolOk) { bullActive = true; bullLow = lows[i]; bullHigh = highs[i]; bullBars = 0; bullHasVol = hasVol && vols[i] > volMa[i] * 1.4; }
                if (bullActive) { bullBars += 1; if (closes[i] < bullLow || bullBars > 6) bullActive = false; }

                bool aLongRaw = false; double aSlLong = double.NaN; int aScore = 0;
                if (bullActive && bullBars >= 2 && closes[i] > bullHigh && !double.IsNaN(effEma200) && !double.IsNaN(a14))
                {
                    bool trendOk = closes[i] > effEma200;
                    bool macdvOk = !double.IsNaN(curMv) && curMv <= 150.0;
                    bool subRes = macdvRising || sqzRising || recentFear || recentBullDiv;
                    int sc = 1 + (bullHasVol ? 1 : 0) + (isConfirmVolOk ? 1 : 0) + ((subRes && trendOk) ? 1 : 0);
                    if (trendOk && macdvOk && subRes && sc >= 3) { aLongRaw = true; aSlLong = bullLow - a14 * 0.5; aScore = sc; }
                    bullActive = false;
                }

                if (double.IsNaN(effEma200) || double.IsNaN(a14) || double.IsNaN(curMv) || double.IsNaN(curSig))
                {
                    BarEvent evSkip = new BarEvent(); evSkip.Index = i; evSkip.Atr = a14; events.Add(evSkip); continue;
                }

                bool revUp = revUpArr[i];
                bool rTrendLongRaw = revUp && closes[i] > effEma200 && curMv <= 150.0 && (macdvRising || sqzRising || recentFear || recentBullDiv);
                bool rCtrLongRaw = revUp && closes[i] <= effEma200 && (recentFear || (!double.IsNaN(mvMin8[i]) && mvMin8[i] <= -80.0) || recentBullDiv) && (macdvRising || sqzRising) && closes[i] > bars[i].O;
                bool isLhDown = !double.IsNaN(sh0) && !double.IsNaN(sh1) && sh0 < sh1 && closes[i] < sh0;
                bool t1GateL = !((recentBearDiv15 && curMv < curSig) || (isLhDown && curMv < 0.0));

                // Death-cross gate options on T1
                bool isDC = curMv < curSig;
                bool isMvNeg = curMv < 0.0;
                bool dcTrig = false;
                if (dcMode == 1 || dcMode == 2) dcTrig = isDC;
                else if (dcMode == 3 || dcMode == 4) dcTrig = isDC && (isMvNeg || !macdvRising);
                else if (dcMode == 5) dcTrig = isDC && !macdvRising;

                bool dcBlk = (dcMode == 1 || dcMode == 4) && dcTrig;
                bool dcDg  = (dcMode == 2 || dcMode == 3 || dcMode == 5) && dcTrig;

                bool aLongPass = aLongRaw && t1GateL && !dcBlk && !dcDg;
                bool rTrendLongPass = rTrendLongRaw && t1GateL && !dcBlk && !dcDg;
                bool aLongBlk = aLongRaw && (!t1GateL || dcDg);
                bool rTrendLongBlk = rTrendLongRaw && (!t1GateL || dcDg);

                bool sqzReleaseUp = hadSqzOn && ((sqzOff[i] && sqzVal[i] > 0.0 && sqzRising) || (sqzVal[i] > 0.0 && sqzVal[i - 1] <= 0.0));
                bool bLongCond = closes[i] > effEma144 && closes[i] > effEma169 && closes[i] > effEma200 &&
                    sqzReleaseUp && curMv >= 15.0 && curMv <= 135.0 && curMv > curSig && macdvRising &&
                    !double.IsNaN(prevHighLb[i - 1]) && !double.IsNaN(boxHighB[i - 1]) &&
                    closes[i] > PineHighestSlice(highs, i - 10, i - 1) && (!hasVol || vols[i] > volMa[i] * 1.05);
                bool cLongCond = closes[i] < effEma200 && recentFear && !double.IsNaN(mvMin8[i]) && mvMin8[i] <= -120.0 &&
                    (macdvRising || recentBullDiv) && sqzRising && closes[i] > bars[i].O && closes[i] > closes[i - 1];
                bool warnOb = (!double.IsNaN(prevMv) && prevMv > 150.0 && curMv < prevMv) || (!bullDiv[i] && bearDiv[i] && curMv > 80.0);

                bool canLong = (i - lastLongBar) >= 5;
                bool anyRLongPass = rTrendLongPass || rCtrLongRaw;
                bool sigArL = canLong && aLongPass && anyRLongPass;
                bool sigAL  = canLong && aLongPass && !anyRLongPass;
                bool sigBrL = canLong && !aLongPass && bLongCond && anyRLongPass;
                bool sigBL  = canLong && !aLongPass && bLongCond && !anyRLongPass;
                bool sigRtL = canLong && !aLongPass && !bLongCond && rTrendLongPass;
                bool sigRcL = canLong && !aLongPass && !bLongCond && !rTrendLongPass && rCtrLongRaw;
                bool sigCL  = canLong && !aLongPass && !bLongCond && !anyRLongPass && cLongCond;
                bool sigBlkL = canLong && !aLongPass && !bLongCond && !rTrendLongPass && !rCtrLongRaw && !cLongCond && (aLongBlk || rTrendLongBlk);

                SignalInfo cand = null;
                if (sigArL || sigAL || sigBrL || sigBL || sigRtL || sigRcL || sigCL || sigBlkL)
                {
                    string tier = (sigArL || sigAL || sigRtL) ? "T1" : (sigBrL || sigBL) ? "T2" : "T3";
                    string origTier = tier;
                    string name = sigArL ? ("A+R*" + aScore) : sigAL ? ("A*" + aScore) : sigBrL ? "B+R" : sigBL ? "B" : sigRtL ? "R顺" : sigRcL ? "R逆" : sigCL ? "C恐" : (aLongBlk ? "A降" : "R降");
                    double sl = (sigArL || sigAL || (sigBlkL && aLongBlk)) ? aSlLong : (sigBrL || sigBL) ? (boxLowB[i] - a14 * 0.3) : (sigRtL || sigRcL || sigBlkL) ? ((!double.IsNaN(revUpLo[i]) ? revUpLo[i] : low5Arr[i]) - a14 * 0.4) : (low5Arr[i] - a14 * 0.3);
                    double risk = Math.Max(closes[i] - sl, a14 * 0.5);
                    double maxT3 = closes[i] + Math.Min(risk * 1.8, a14 * 4.0);
                    double slPct = closes[i] > 0 ? ((closes[i] - sl) / closes[i]) * 100.0 : 0.0;
                    if (slPct > 12.0 && tier != "T3") { tier = "T3"; name = name + "宽SL"; }
                    double tp1 = tier == "T3" ? (!double.IsNaN(ema144[i]) && ema144[i] > closes[i] ? Math.Min(ema144[i], maxT3) : maxT3) : (closes[i] + risk * 1.8);
                    cand = new SignalInfo { Tier = tier, Name = name, OrigTier = origTier, Sl = sl, Tp1 = tp1, SlPct = slPct, IsDeathCross = isDC, HistRising = macdvRising, MvNegative = isMvNeg };
                }

                if (cand != null && cand.Tier == "T3" && t3Locked) cand = null;

                if (dumpWindow && bars[i].OpenMs >= dumpStartMs && bars[i].OpenMs <= dumpEndMs)
                {
                    string dt = DateTimeOffset.FromUnixTimeMilliseconds(bars[i].OpenMs).ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd", inv);
                    string sigTag = cand != null ? string.Format(inv, "[{0}] {1} SL={2:F2}(-{3:F1}%) TP1={4:F2}", cand.Tier, cand.Name, cand.Sl, cand.SlPct, cand.Tp1) : "-";
                    if (cand != null || revUp || aLongRaw || Math.Abs(bars[i].OpenMs - DateTimeOffset.ParseExact("2026-06-09 09:30:00 +08:00", "yyyy-MM-dd HH:mm:ss zzz", inv).ToUnixTimeMilliseconds()) <= 10L * 86400000L)
                    {
                        double volRatio = hasVol ? vols[i] / volMa[i] : 0.0;
                        dumpSb.AppendLine(string.Format(inv,
                            "{0} | O={1:F2} H={2:F2} L={3:F2} C={4:F2} Vol={5:F2}x | E20={6:F2} E50={7:F2} E200={8:F2} | MV={9:F1} Sig={10:F1} H={11:F1}(Rise={12}) | Fear={13} SQZ={14:F2}(Rise={15},BDiv15={16}) | LH={17}(sh0={18:F2},sh1={19:F2}) | Gate={20} | RawA={21} RawR={22} | {23}",
                            dt, bars[i].O, bars[i].H, bars[i].L, bars[i].C, volRatio,
                            ema20[i], ema50[i], effEma200,
                            curMv, curSig, curH, macdvRising ? "Y" : "N",
                            recentFear ? "Y" : "N", sqzVal[i], sqzRising ? "Y" : "N", recentBearDiv15 ? "Y" : "N",
                            isLhDown ? "Y" : "N", sh0, sh1, t1GateL ? "PASS" : "BLK",
                            aLongRaw ? "Y" : "N", rTrendLongRaw ? "Y" : "N", sigTag));
                    }
                }

                if (cand != null)
                {
                    lastLongBar = i;
                    if (cand.Tier == "T3") { lastT3Sl = cand.Sl; trackingT3Sl = true; }
                    else { t3Locked = false; trackingT3Sl = false; }
                }

                BarEvent ev = new BarEvent(); ev.Index = i; ev.LongSig = cand; ev.WarnOb = warnOb; ev.Atr = a14; events.Add(ev);
            }
            return events;
        }

        public static SimResult SimulateAShare(Bar[] bars, List<BarEvent> events, string sym, long startTs, double limitPct)
        {
            double buyCost = 0.0008; double sellCost = 0.0013;
            double initEq = 10000.0; double equity = initEq; double peakEq = initEq; double maxDd = 0.0;
            SimResult res = new SimResult();
            bool hasPos = false; string tier = ""; string name = ""; int entryBar = -1; int sigBar = -1;
            double entry = 0.0; double qty = 0.0; double remFrac = 0.0; double curStop = 0.0; double tp1 = 0.0;
            bool tp1Hit = false; double peakClose = 0.0; double riskDollar = 0.0; double realizedPnl = 0.0;
            bool isDC = false; bool hRise = false; bool mvNeg = false; bool pendingWarnExit = false;

            for (int i = 0; i < bars.Length - 1; i++)
            {
                Bar b = bars[i]; BarEvent ev = events[i];
                if (hasPos && i > entryBar)
                {
                    bool limitDn = (b.O <= bars[i - 1].C * (1.0 - limitPct + 0.005)) && Math.Abs(b.O - b.H) < 1e-6 && Math.Abs(b.O - b.L) < 1e-6;
                    if (!limitDn)
                    {
                        double exitPx = double.NaN; string reason = ""; double closeFrac = 0.0;
                        if (pendingWarnExit) { exitPx = b.O; reason = "TP Warn"; closeFrac = remFrac; pendingWarnExit = false; }
                        else if (b.O <= curStop) { exitPx = b.O; reason = tp1Hit ? "Trail/BE Gap" : "SL Gap"; closeFrac = remFrac; }
                        else if (b.L <= curStop) { exitPx = curStop; reason = tp1Hit ? "Trail/BE" : "SL"; closeFrac = remFrac; }
                        else
                        {
                            if (!tp1Hit && b.H >= tp1)
                            {
                                double qHalf = qty * 0.5; double netHalf = (tp1 - entry) * qHalf - tp1 * qHalf * sellCost;
                                equity += netHalf; realizedPnl += netHalf; remFrac -= 0.5;
                                tp1Hit = true; curStop = Math.Max(curStop, entry); peakClose = b.C;
                            }
                            if (tp1Hit && !double.IsNaN(ev.Atr))
                            {
                                peakClose = Math.Max(peakClose, b.C); curStop = Math.Max(curStop, Math.Max(entry, peakClose - 2.0 * ev.Atr));
                                if (ev.WarnOb) pendingWarnExit = true;
                            }
                        }
                        if (!double.IsNaN(exitPx))
                        {
                            double qExit = qty * closeFrac; double netEx = (exitPx - entry) * qExit - exitPx * qExit * sellCost;
                            equity += netEx; realizedPnl += netEx; remFrac -= closeFrac;
                            res.Trades.Add(new TradeRecord { Sym = sym, Tier = tier, Name = name, SigBar = sigBar, Entry = entry, Exit = exitPx, Pnl = realizedPnl, RMult = riskDollar > 0 ? realizedPnl / riskDollar : 0, Reason = reason, IsDeathCross = isDC, HistRising = hRise, MvNegative = mvNeg });
                            hasPos = false;
                        }
                    }
                }
                double mtm = equity + (hasPos ? (b.C - entry) * (qty * remFrac) : 0.0);
                if (mtm > peakEq) peakEq = mtm; double dd = peakEq > 0 ? (peakEq - mtm) / peakEq : 0.0; if (dd > maxDd) maxDd = dd;
                if (b.OpenMs < startTs) continue;
                if (!hasPos && ev.LongSig != null)
                {
                    Bar nextBar = bars[i + 1];
                    bool limitUp = (nextBar.O >= b.C * (1.0 + limitPct - 0.005)) && Math.Abs(nextBar.O - nextBar.H) < 1e-6 && Math.Abs(nextBar.O - nextBar.L) < 1e-6;
                    if (!limitUp)
                    {
                        double ent = nextBar.O; double stopDist = ent - ev.LongSig.Sl;
                        if (stopDist > 0.0 && !double.IsNaN(ev.LongSig.Tp1))
                        {
                            double riskPct = ev.LongSig.Tier == "T1" ? 0.015 : ev.LongSig.Tier == "T2" ? 0.012 : 0.006;
                            double rDollar = equity * riskPct;
                            double q = Math.Min(rDollar / stopDist, (equity * 0.999) / (ent * (1.0 + buyCost)));
                            if (q > 0.0)
                            {
                                double fee = ent * q * buyCost; equity -= fee;
                                hasPos = true; tier = ev.LongSig.Tier; name = ev.LongSig.Name; sigBar = i; entryBar = i + 1;
                                entry = ent; qty = q; remFrac = 1.0; curStop = ev.LongSig.Sl; tp1 = ev.LongSig.Tp1;
                                tp1Hit = false; peakClose = ent; riskDollar = rDollar; realizedPnl = -fee;
                                isDC = ev.LongSig.IsDeathCross; hRise = ev.LongSig.HistRising; mvNeg = ev.LongSig.MvNegative; pendingWarnExit = false;
                            }
                        }
                    }
                }
            }
            if (hasPos)
            {
                Bar lastB = bars[bars.Length - 1]; double qExit = qty * remFrac; double netEx = (lastB.C - entry) * qExit - lastB.C * qExit * sellCost;
                equity += netEx; realizedPnl += netEx;
                res.Trades.Add(new TradeRecord { Sym = sym, Tier = tier, Name = name, SigBar = sigBar, Entry = entry, Exit = lastB.C, Pnl = realizedPnl, RMult = riskDollar > 0 ? realizedPnl / riskDollar : 0, Reason = "EOD", IsDeathCross = isDC, HistRising = hRise, MvNegative = mvNeg });
            }
            res.FinalEquity = equity; res.RetPct = ((equity - initEq) / initEq) * 100.0; res.MaxDdPct = maxDd * 100.0;
            return res;
        }

        private static void AddStat(T1Stats st, TradeRecord t)
        {
            st.N++; if (t.Pnl > 0) { st.Wins++; st.GrossWin += t.Pnl; } else { st.GrossLoss += Math.Abs(t.Pnl); }
            st.SumR += t.RMult;
        }

        public static string Run(string dataDir)
        {
            CultureInfo inv = CultureInfo.InvariantCulture;
            StringBuilder outSb = new StringBuilder();
            Bar[] b002466 = LoadCsv(Path.Combine(dataDir, "cn_002466_1d.csv"));

            StringBuilder dumpSb = new StringBuilder();
            long s2026 = DateTimeOffset.ParseExact("2026-05-20 00:00:00 +08:00", "yyyy-MM-dd HH:mm:ss zzz", inv).ToUnixTimeMilliseconds();
            long e2026 = DateTimeOffset.ParseExact("2026-07-10 00:00:00 +08:00", "yyyy-MM-dd HH:mm:ss zzz", inv).ToUnixTimeMilliseconds();
            List<BarEvent> ev002466 = Generate1DSignals(b002466, 0, true, dumpSb, s2026, e2026);
            outSb.AppendLine("=== PART 1: 002466 (天齐锂业) [1D] EXACT DIAGNOSTIC AROUND 2026-06-09 ===");
            outSb.Append(dumpSb.ToString());

            // Also print all 002466 signals in 2025-01 ~ 2026-11 and forward returns
            long s2025 = DateTimeOffset.ParseExact("2025-01-01 00:00:00 +08:00", "yyyy-MM-dd HH:mm:ss zzz", inv).ToUnixTimeMilliseconds();
            SimResult sim2466 = SimulateAShare(b002466, ev002466, "002466", s2025, 0.10);
            outSb.AppendLine("\n=== PART 2: 002466 [1D] ALL SIGNALS (2025-01 ~ 2026-11) & OUTCOMES ===");
            for (int i = 0; i < ev002466.Count - 1; i++)
            {
                if (b002466[i].OpenMs < s2025 || ev002466[i].LongSig == null) continue;
                SignalInfo sig = ev002466[i].LongSig;
                string dt = DateTimeOffset.FromUnixTimeMilliseconds(b002466[i].OpenMs).ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd", inv);
                double ent = b002466[i + 1].O;
                string f5 = (i + 5 < b002466.Length) ? string.Format(inv, "{0:F1}%", (b002466[i + 5].C - ent) / ent * 100.0) : "-";
                string f10 = (i + 10 < b002466.Length) ? string.Format(inv, "{0:F1}%", (b002466[i + 10].C - ent) / ent * 100.0) : "-";
                string f20 = (i + 20 < b002466.Length) ? string.Format(inv, "{0:F1}%", (b002466[i + 20].C - ent) / ent * 100.0) : "-";
                string trStr = "SKIPPED";
                for (int ti = 0; ti < sim2466.Trades.Count; ti++)
                {
                    if (sim2466.Trades[ti].SigBar == i)
                    {
                        TradeRecord tr = sim2466.Trades[ti];
                        trStr = string.Format(inv, "Entry={0:F2} Exit={1:F2} [{2}] R={3:F2}", tr.Entry, tr.Exit, tr.Reason, tr.RMult);
                        break;
                    }
                }
                outSb.AppendLine(string.Format(inv, "  {0} | [{1}] {2,-8} | DC={3} HRise={4} MV<0={5} | F5d={6,6} F10d={7,6} F20d={8,6} | {9}",
                    dt, sig.Tier, sig.Name, sig.IsDeathCross ? "Y" : "N", sig.HistRising ? "Y" : "N", sig.MvNegative ? "Y" : "N", f5, f10, f20, trStr));
            }

            // PART 3: Split T1 Death-Cross vs Golden-Cross + Portfolio Ablation across 13 stocks (12 STAR/ChiNext + 002466)
            string[] codes = new string[] { "588000", "159915", "688981", "688041", "688256", "688012", "688111", "300750", "300308", "300059", "300274", "300502", "002466" };
            Dictionary<string, Bar[]> bMap = new Dictionary<string, Bar[]>();
            for (int c = 0; c < codes.Length; c++) bMap[codes[c]] = LoadCsv(Path.Combine(dataDir, "cn_" + codes[c] + "_1d.csv"));

            int[] wins = new int[] { 245, 490 }; string[] wNames = new string[] { "1Y", "2Y" };
            string[] modeNames = new string[] { "0_SOP_A_v1_CB", "1_Block_DC", "2_DG_DC", "3_DG_DC_NegOrFall", "4_Blk_DC_NegOrFall", "5_DG_DC_Fall" };

            outSb.AppendLine("\n=== PART 3: 13-STOCK A-SHARE [1D] T1 DEATH-CROSS ABLATION (1Y & 2Y) ===");
            for (int w = 0; w < wins.Length; w++)
            {
                outSb.AppendLine("--- " + wNames[w] + " ---");
                // T1 breakdown under mode 0
                T1Stats t1All = new T1Stats(), t1GC = new T1Stats(), t1DC = new T1Stats(), t1DC_Rise = new T1Stats(), t1DC_Fall = new T1Stats(), t1DC_Neg = new T1Stats(), t1DC_Pos = new T1Stats();
                for (int m = 0; m < modeNames.Length; m++)
                {
                    List<TradeRecord> allTr = new List<TradeRecord>();
                    double eqSum = 0.0; double ddSum = 0.0; double wstDd = 0.0;
                    T1Stats portStats = new T1Stats();
                    for (int c = 0; c < codes.Length; c++)
                    {
                        Bar[] b = bMap[codes[c]];
                        long stTs = b[Math.Max(0, b.Length - wins[w])].OpenMs;
                        double lim = codes[c] == "002466" ? 0.10 : 0.20;
                        List<BarEvent> ev = Generate1DSignals(b, m, false, null, 0, 0);
                        SimResult sr = SimulateAShare(b, ev, codes[c], stTs, lim);
                        allTr.AddRange(sr.Trades);
                        eqSum += sr.FinalEquity; ddSum += sr.MaxDdPct; if (sr.MaxDdPct > wstDd) wstDd = sr.MaxDdPct;
                        for (int ti = 0; ti < sr.Trades.Count; ti++)
                        {
                            TradeRecord tr = sr.Trades[ti];
                            AddStat(portStats, tr);
                            if (m == 0 && tr.Tier == "T1")
                            {
                                AddStat(t1All, tr);
                                if (tr.IsDeathCross)
                                {
                                    AddStat(t1DC, tr);
                                    if (tr.HistRising) AddStat(t1DC_Rise, tr); else AddStat(t1DC_Fall, tr);
                                    if (tr.MvNegative) AddStat(t1DC_Neg, tr); else AddStat(t1DC_Pos, tr);
                                }
                                else AddStat(t1GC, tr);
                            }
                        }
                    }
                    double portRet = ((eqSum - codes.Length * 10000.0) / (codes.Length * 10000.0)) * 100.0;
                    outSb.AppendLine(string.Format(inv, "{0,-19} | Port={1,6:F2}% AvgDD={2,5:F2}% WstDD={3,5:F2}% | n={4,3} WR={5,5:F1}% PF={6,4:F2} AvgR={7,6:F3}",
                        modeNames[m], portRet, ddSum / codes.Length, wstDd, portStats.N, portStats.WinRate, portStats.Pf, portStats.AvgR));
                }
                outSb.AppendLine(string.Format(inv, "  [T1 Breakdown] All(n={0}, WR={1:F1}%, PF={2:F2}, R={3:F3}) | GoldenCross(n={4}, WR={5:F1}%, PF={6:F2}, R={7:F3}) | DeathCross(n={8}, WR={9:F1}%, PF={10:F2}, R={11:F3})",
                    t1All.N, t1All.WinRate, t1All.Pf, t1All.AvgR, t1GC.N, t1GC.WinRate, t1GC.Pf, t1GC.AvgR, t1DC.N, t1DC.WinRate, t1DC.Pf, t1DC.AvgR));
                outSb.AppendLine(string.Format(inv, "  [DC Sub-split]  DC+HistRise(n={0}, WR={1:F1}%, PF={2:F2}, R={3:F3}) | DC+HistFall(n={4}, WR={5:F1}%, PF={6:F2}, R={7:F3}) | DC+MV<0(n={8}, WR={9:F1}%, PF={10:F2}, R={11:F3}) | DC+MV>=0(n={12}, WR={13:F1}%, PF={14:F2}, R={15:F3})",
                    t1DC_Rise.N, t1DC_Rise.WinRate, t1DC_Rise.Pf, t1DC_Rise.AvgR, t1DC_Fall.N, t1DC_Fall.WinRate, t1DC_Fall.Pf, t1DC_Fall.AvgR,
                    t1DC_Neg.N, t1DC_Neg.WinRate, t1DC_Neg.Pf, t1DC_Neg.AvgR, t1DC_Pos.N, t1DC_Pos.WinRate, t1DC_Pos.Pf, t1DC_Pos.AvgR));
            }
            return outSb.ToString();
        }
    }
}
'@

Add-Type -TypeDefinition $CSharpCode -Language CSharp
$Out = [SopForensics002466.Engine]::Run($DataDir)
Write-Output $Out
