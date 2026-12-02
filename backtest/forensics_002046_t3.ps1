$ErrorActionPreference = 'Stop'

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataDir = Join-Path $BaseDir 'data'

$CSharpCode = @'
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;

namespace SopForensics002046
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
        public double Sl;
        public double Tp1;
        public double SlPct;
    }

    public class BarEvent
    {
        public int Index;
        public SignalInfo LongSig;
        public bool WarnOb;
        public double Atr;
        public string DbgText;
    }

    public class TradeRecord
    {
        public string Sym;
        public string Tier;
        public string Name;
        public int SignalBar;
        public long SignalTs;
        public long EntryTs;
        public long ExitTs;
        public double Entry;
        public double Exit;
        public double Sl;
        public double Tp1;
        public double Pnl;
        public double RMult;
        public double MaePct;
        public double MfePct;
        public string Reason;
        public string DbgText;
    }

    public class SimResult
    {
        public double FinalEquity;
        public double RetPct;
        public double MaxDdPct;
        public List<TradeRecord> Trades = new List<TradeRecord>();
    }

    public class DefenseConfig
    {
        public string Id;
        public int HtfStopMode = 0;   // 0=none, 1=HTFStop, 2=HTFStrict, 3=HTFStrict+MV>-50
        public int CbMode = 0;        // 0=none, 1=E20/BDiv/E200, 2=Strict(E20+MVCross)/BDiv/E200
        public bool ForceRSmoothHtf = false;
        public bool RequireT3MvCross = false;
    }

    public class SummaryStats
    {
        public int N;
        public int T3N;
        public int T3LossN;
        public double WinRate;
        public double Pf;
        public double AvgR;
        public double T3AvgR;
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

        private static double[] MakeNaN(int n)
        {
            double[] arr = new double[n];
            for (int i = 0; i < n; i++) arr[i] = double.NaN;
            return arr;
        }

        public static double[] PineSma(double[] arr, int len)
        {
            int n = arr.Length;
            double[] outArr = MakeNaN(n);
            double sum = 0.0;
            int validCount = 0;
            for (int i = 0; i < n; i++)
            {
                double x = arr[i];
                if (!double.IsNaN(x) && !double.IsInfinity(x))
                {
                    sum += x;
                    validCount++;
                }
                else
                {
                    sum = 0.0; validCount = 0; continue;
                }
                if (i >= len)
                {
                    double old = arr[i - len];
                    if (!double.IsNaN(old) && !double.IsInfinity(old)) sum -= old;
                }
                if (validCount >= len) outArr[i] = sum / len;
            }
            return outArr;
        }

        public static double[] PineEma(double[] arr, int len)
        {
            int n = arr.Length;
            double[] outArr = MakeNaN(n);
            double alpha = 2.0 / (len + 1.0);
            double sum = 0.0; int count = 0; bool seeded = false;
            for (int i = 0; i < n; i++)
            {
                double x = arr[i];
                if (double.IsNaN(x) || double.IsInfinity(x)) { sum = 0.0; count = 0; seeded = false; continue; }
                if (!seeded)
                {
                    sum += x; count++;
                    if (count == len) { outArr[i] = sum / len; seeded = true; }
                }
                else outArr[i] = alpha * x + (1.0 - alpha) * outArr[i - 1];
            }
            return outArr;
        }

        public static double[] PineRma(double[] arr, int len)
        {
            int n = arr.Length;
            double[] outArr = MakeNaN(n);
            double sum = 0.0; int count = 0; bool seeded = false;
            for (int i = 0; i < n; i++)
            {
                double x = arr[i];
                if (double.IsNaN(x) || double.IsInfinity(x)) { sum = 0.0; count = 0; seeded = false; continue; }
                if (!seeded)
                {
                    sum += x; count++;
                    if (count == len) { outArr[i] = sum / len; seeded = true; }
                }
                else outArr[i] = (outArr[i - 1] * (len - 1) + x) / len;
            }
            return outArr;
        }

        public static double[] PineTr(Bar[] bars)
        {
            int n = bars.Length;
            double[] outArr = new double[n];
            for (int i = 0; i < n; i++)
            {
                if (i == 0) outArr[i] = bars[i].H - bars[i].L;
                else
                {
                    double pc = bars[i - 1].C;
                    outArr[i] = Math.Max(bars[i].H - bars[i].L, Math.Max(Math.Abs(bars[i].H - pc), Math.Abs(bars[i].L - pc)));
                }
            }
            return outArr;
        }

        public static double[] PineAtr(Bar[] bars, int len) { return PineRma(PineTr(bars), len); }

        public static double[] PineStdev(double[] arr, int len)
        {
            int n = arr.Length;
            double[] outArr = MakeNaN(n);
            for (int i = len - 1; i < n; i++)
            {
                double sum = 0.0; bool ok = true;
                for (int j = i - len + 1; j <= i; j++)
                {
                    if (double.IsNaN(arr[j]) || double.IsInfinity(arr[j])) { ok = false; break; }
                    sum += arr[j];
                }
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
                for (int j = i - len + 1; j <= i; j++)
                {
                    if (double.IsNaN(arr[j]) || double.IsInfinity(arr[j])) { ok = false; break; }
                    if (arr[j] > m) m = arr[j];
                }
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
                for (int j = i - len + 1; j <= i; j++)
                {
                    if (double.IsNaN(arr[j]) || double.IsInfinity(arr[j])) { ok = false; break; }
                    if (arr[j] < m) m = arr[j];
                }
                if (ok) outArr[i] = m;
            }
            return outArr;
        }

        public static double PineHighestSlice(double[] arr, int start, int end)
        {
            if (start < 0) return double.NaN;
            double m = double.NegativeInfinity;
            for (int k = start; k <= end; k++) if (arr[k] > m) m = arr[k];
            return m;
        }

        public static double[] PineLinreg(double[] arr, int len)
        {
            int n = arr.Length; double[] outArr = MakeNaN(n);
            double sumX = (len * (len - 1)) / 2.0;
            double sumX2 = ((len - 1) * len * (2 * len - 1)) / 6.0;
            double denom = len * sumX2 - sumX * sumX;
            for (int i = len - 1; i < n; i++)
            {
                double sumY = 0.0; double sumXY = 0.0; bool ok = true;
                for (int x = 0; x < len; x++)
                {
                    double y = arr[i - (len - 1 - x)];
                    if (double.IsNaN(y) || double.IsInfinity(y)) { ok = false; break; }
                    sumY += y; sumXY += x * y;
                }
                if (!ok) continue;
                double slope = (len * sumXY - sumX * sumY) / denom;
                double intercept = (sumY - slope * sumX) / len;
                outArr[i] = intercept + slope * (len - 1);
            }
            return outArr;
        }

        public static double[] PinePivotHigh(double[] arr, int left, int right)
        {
            int n = arr.Length; double[] outArr = MakeNaN(n);
            for (int i = left + right; i < n; i++)
            {
                int p = i - right; double val = arr[p];
                if (double.IsNaN(val) || double.IsInfinity(val)) continue;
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
                int p = i - right; double val = arr[p];
                if (double.IsNaN(val) || double.IsInfinity(val)) continue;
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
            int n = bars.Length;
            double[] lows = new double[n];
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
            double[] ema12 = PineEma(closes, 12);
            double[] ema26 = PineEma(closes, 26);
            double[] atr26 = PineAtr(bars, 26);
            mv = MakeNaN(n);
            for (int i = 0; i < n; i++)
            {
                if (!double.IsNaN(ema12[i]) && !double.IsNaN(ema26[i]) && !double.IsNaN(atr26[i]) && atr26[i] > 0.0)
                    mv[i] = ((ema12[i] - ema26[i]) / atr26[i]) * 100.0;
            }
            sig = PineEma(mv, 9);
            hist = MakeNaN(n);
            for (int i = 0; i < n; i++) if (!double.IsNaN(mv[i]) && !double.IsNaN(sig[i])) hist[i] = mv[i] - sig[i];
        }

        public static List<BarEvent> GenerateSignals(Bar[] bars, Bar[] dailyBars, bool isLowerTf, DefenseConfig def)
        {
            CultureInfo inv = CultureInfo.InvariantCulture;
            int n = bars.Length;
            double[] closes = new double[n]; double[] highs = new double[n]; double[] lows = new double[n]; double[] vols = new double[n];
            for (int i = 0; i < n; i++) { closes[i] = bars[i].C; highs[i] = bars[i].H; lows[i] = bars[i].L; vols[i] = bars[i].V; }

            double[] ema20 = PineEma(closes, 20);
            double[] ema50 = PineEma(closes, 50);
            double[] ema144 = PineEma(closes, 144);
            double[] ema169 = PineEma(closes, 169);
            double[] ema200 = PineEma(closes, 200);
            double[] atr14 = PineAtr(bars, 14);
            double[] volMa = PineSma(vols, 20);

            double[] mv, mvSig, mvHist;
            ComputeMacdV(bars, out mv, out mvSig, out mvHist);
            double[] mvMin8 = PineLowest(mv, 8);

            // Daily HTF features
            int dn = dailyBars.Length;
            double[] dCloses = new double[dn]; double[] dHighs = new double[dn]; double[] dLows = new double[dn];
            for (int i = 0; i < dn; i++) { dCloses[i] = dailyBars[i].C; dHighs[i] = dailyBars[i].H; dLows[i] = dailyBars[i].L; }
            double[] dEma200 = PineEma(dCloses, 200);
            double[] dMv, dMvSig, dMvHist;
            ComputeMacdV(dailyBars, out dMv, out dMvSig, out dMvHist);
            bool[] dRevUp; double[] dRevLo;
            ComputeReversalCore(dailyBars, 20, 3, out dRevUp, out dRevLo);
            int[] dBsRup = ComputeBarssince(dRevUp);

            // Daily VixFix
            double[] dWvfHiC = PineHighest(dCloses, 20);
            double[] dWvf = MakeNaN(dn);
            for (int i = 0; i < dn; i++) if (!double.IsNaN(dWvfHiC[i]) && dWvfHiC[i] > 0.0) dWvf[i] = ((dWvfHiC[i] - dLows[i]) / dWvfHiC[i]) * 100.0;
            double[] dWvfStd = PineStdev(dWvf, 20);
            double[] dWvfMid = PineSma(dWvf, 20);
            double[] dWvfHiQ = PineHighest(dWvf, 50);
            bool[] dFear = new bool[dn];
            for (int i = 0; i < dn; i++)
            {
                double up = (!double.IsNaN(dWvfMid[i]) && !double.IsNaN(dWvfStd[i])) ? (dWvfMid[i] + 2.0 * dWvfStd[i]) : double.NaN;
                double hq = !double.IsNaN(dWvfHiQ[i]) ? (dWvfHiQ[i] * 0.85) : double.NaN;
                if ((!double.IsNaN(up) && dWvf[i] >= up) || (!double.IsNaN(hq) && dWvf[i] >= hq)) dFear[i] = true;
            }
            int[] dBsFear = ComputeBarssince(dFear);

            // Daily SQZ BullDiv
            double[] dSqzBasis = PineSma(dCloses, 20);
            double[] dSqzHi20 = PineHighest(dHighs, 20);
            double[] dSqzLo20 = PineLowest(dLows, 20);
            double[] dSqzRaw = MakeNaN(dn);
            for (int i = 0; i < dn; i++)
            {
                if (!double.IsNaN(dSqzHi20[i]) && !double.IsNaN(dSqzLo20[i]) && !double.IsNaN(dSqzBasis[i]))
                {
                    double avg1 = (dSqzHi20[i] + dSqzLo20[i]) / 2.0;
                    double avg2 = (avg1 + dSqzBasis[i]) / 2.0;
                    dSqzRaw[i] = dCloses[i] - avg2;
                }
            }
            double[] dSqzVal = PineLinreg(dSqzRaw, 20);
            double[] dPlArr = PinePivotLow(dSqzVal, 5, 3);
            bool[] dBullDiv = new bool[dn];
            int dLastPl = -1; double dPrevOsc = double.NaN; double dPrevPx = double.NaN;
            for (int i = 8; i < dn; i++)
            {
                if (!double.IsNaN(dPlArr[i]))
                {
                    int dist = dLastPl >= 0 ? (i - dLastPl) : -1;
                    if (dist >= 2 && dist <= 45 && !double.IsNaN(dPrevOsc))
                    {
                        if (dSqzVal[i - 3] > dPrevOsc && dLows[i - 3] < dPrevPx) dBullDiv[i] = true;
                    }
                    dLastPl = i; dPrevOsc = dSqzVal[i - 3]; dPrevPx = dLows[i - 3];
                }
            }
            int[] dBsBullDiv = ComputeBarssince(dBullDiv);

            // Current TF VixFix
            double[] wvfHiC = PineHighest(closes, 20);
            double[] wvf = MakeNaN(n);
            for (int i = 0; i < n; i++) if (!double.IsNaN(wvfHiC[i]) && wvfHiC[i] > 0.0) wvf[i] = ((wvfHiC[i] - lows[i]) / wvfHiC[i]) * 100.0;
            double[] wvfStd = PineStdev(wvf, 20);
            double[] wvfMid = PineSma(wvf, 20);
            double[] wvfHiQ = PineHighest(wvf, 50);
            bool[] isFear = new bool[n];
            for (int i = 0; i < n; i++)
            {
                double up = (!double.IsNaN(wvfMid[i]) && !double.IsNaN(wvfStd[i])) ? (wvfMid[i] + 2.0 * wvfStd[i]) : double.NaN;
                double hq = !double.IsNaN(wvfHiQ[i]) ? (wvfHiQ[i] * 0.85) : double.NaN;
                if ((!double.IsNaN(up) && wvf[i] >= up) || (!double.IsNaN(hq) && wvf[i] >= hq)) isFear[i] = true;
            }
            int[] bsFear = ComputeBarssince(isFear);

            // Current TF SQZMOM_DIV_v2
            double[] sqzBasis = PineSma(closes, 20);
            double[] sqzDev = PineStdev(closes, 20);
            double[] sqzRma = PineSma(PineTr(bars), 20);
            double[] sqzHi20 = PineHighest(highs, 20);
            double[] sqzLo20 = PineLowest(lows, 20);
            double[] sqzRawDiff = MakeNaN(n);
            bool[] sqzOn = new bool[n]; bool[] sqzOff = new bool[n];
            for (int i = 0; i < n; i++)
            {
                if (!double.IsNaN(sqzBasis[i]) && !double.IsNaN(sqzDev[i]) && !double.IsNaN(sqzRma[i]))
                {
                    double upBB = sqzBasis[i] + 2.0 * sqzDev[i];
                    double loBB = sqzBasis[i] - 2.0 * sqzDev[i];
                    double upKC = sqzBasis[i] + 1.5 * sqzRma[i];
                    double loKC = sqzBasis[i] - 1.5 * sqzRma[i];
                    if (loBB > loKC && upBB < upKC) sqzOn[i] = true;
                    if (loBB < loKC && upBB > upKC) sqzOff[i] = true;
                }
                if (!double.IsNaN(sqzHi20[i]) && !double.IsNaN(sqzLo20[i]) && !double.IsNaN(sqzBasis[i]))
                {
                    double avg1 = (sqzHi20[i] + sqzLo20[i]) / 2.0;
                    double avg2 = (avg1 + sqzBasis[i]) / 2.0;
                    sqzRawDiff[i] = closes[i] - avg2;
                }
            }
            double[] sqzVal = PineLinreg(sqzRawDiff, 20);
            int[] bsSqzOn = ComputeBarssince(sqzOn);

            double[] plArr = PinePivotLow(sqzVal, 5, 3);
            double[] phArr = PinePivotHigh(sqzVal, 5, 3);
            bool[] bullDiv = new bool[n]; bool[] bearDiv = new bool[n];
            int lastPlIdx = -1; double prevPlOsc = double.NaN; double prevPlPx = double.NaN;
            int lastPhIdx = -1; double prevPhOsc = double.NaN; double prevPhPx = double.NaN;
            for (int i = 8; i < n; i++)
            {
                if (!double.IsNaN(plArr[i]))
                {
                    int dist = lastPlIdx >= 0 ? (i - lastPlIdx) : -1;
                    if (dist >= 2 && dist <= 45 && !double.IsNaN(prevPlOsc))
                        if (sqzVal[i - 3] > prevPlOsc && lows[i - 3] < prevPlPx) bullDiv[i] = true;
                    lastPlIdx = i; prevPlOsc = sqzVal[i - 3]; prevPlPx = lows[i - 3];
                }
                if (!double.IsNaN(phArr[i]))
                {
                    int dist = lastPhIdx >= 0 ? (i - lastPhIdx) : -1;
                    if (dist >= 2 && dist <= 45 && !double.IsNaN(prevPhOsc))
                        if (sqzVal[i - 3] < prevPhOsc && highs[i - 3] > prevPhPx) bearDiv[i] = true;
                    lastPhIdx = i; prevPhOsc = sqzVal[i - 3]; prevPhPx = highs[i - 3];
                }
            }
            int[] bsBullDiv = ComputeBarssince(bullDiv);
            int[] bsBearDiv = ComputeBarssince(bearDiv);

            double[] shB = PinePivotHigh(highs, 3, 2);
            double sh0 = double.NaN, sh1 = double.NaN;
            bool[] revUpArr; double[] revUpLo;
            ComputeReversalCore(bars, 20, 3, out revUpArr, out revUpLo);

            double[] prevLowLb = PineLowest(lows, 12);
            double[] prevHighLb = PineHighest(highs, 12);
            double[] boxLowB = PineLowest(lows, 10);
            double[] boxHighB = PineHighest(highs, 10);
            double[] low5Arr = PineLowest(lows, 5);

            bool bullActive = false; double bullLow = 0.0; double bullHigh = 0.0; int bullBars = 0; bool bullHasVol = false;
            int lastLongBar = -999;
            int dPtr = -1;

            // Circuit Breaker state for [T3]
            bool t3Locked = false;
            double lastT3Sl = double.NaN;
            bool trackingT3Sl = false;

            List<BarEvent> events = new List<BarEvent>(n);
            BarEvent ev0 = new BarEvent(); ev0.Index = 0; ev0.Atr = atr14[0]; events.Add(ev0);

            for (int i = 1; i < n; i++)
            {
                if (!double.IsNaN(shB[i])) { sh1 = sh0; sh0 = shB[i]; }

                while (dPtr + 1 < dn && dailyBars[dPtr + 1].CloseMs <= bars[i].CloseMs)
                {
                    dPtr++;
                }

                double effEma200 = !double.IsNaN(ema200[i]) ? ema200[i] : !double.IsNaN(ema144[i]) ? ema144[i] : ema50[i];
                double effEma144 = !double.IsNaN(ema144[i]) ? ema144[i] : effEma200;
                double effEma169 = !double.IsNaN(ema169[i]) ? ema169[i] : effEma200;
                double a14 = atr14[i];
                bool hasVol = !double.IsNaN(vols[i]) && vols[i] > 0.0 && !double.IsNaN(volMa[i]) && volMa[i] > 0.0;

                // Update Circuit Breaker on bar close i
                if (def.CbMode > 0)
                {
                    if (trackingT3Sl && !double.IsNaN(lastT3Sl) && closes[i] < lastT3Sl)
                    {
                        t3Locked = true;
                        trackingT3Sl = false;
                    }
                    if (t3Locked)
                    {
                        bool unlock = false;
                        bool aboveE200 = !double.IsNaN(effEma200) && closes[i] > effEma200;
                        bool aboveE20 = !double.IsNaN(ema20[i]) && closes[i] > ema20[i];
                        bool mvCrossUp = !double.IsNaN(mv[i]) && !double.IsNaN(mvSig[i]) && mv[i] > mvSig[i];
                        if (def.CbMode == 1)
                        {
                            unlock = aboveE200 || aboveE20 || bullDiv[i];
                        }
                        else
                        {
                            unlock = aboveE200 || (aboveE20 && mvCrossUp) || bullDiv[i];
                        }
                        if (unlock) t3Locked = false;
                    }
                }

                // HTF state
                bool htfReady = dPtr >= 0 && !double.IsNaN(dEma200[dPtr]);
                bool htfBullish = !htfReady || (dailyBars[dPtr].C > dEma200[dPtr]);
                bool htfRevBull = isLowerTf && dPtr >= 0 && dBsRup[dPtr] >= 0 && dBsRup[dPtr] <= 3;
                double htfMv = (dPtr >= 0) ? dMv[dPtr] : double.NaN;
                double htfMvSig = (dPtr >= 0) ? dMvSig[dPtr] : double.NaN;
                bool htfMvRising = (dPtr >= 1) && !double.IsNaN(dMvHist[dPtr]) && !double.IsNaN(dMvHist[dPtr - 1]) && (dMvHist[dPtr] > dMvHist[dPtr - 1]);
                bool htfRecentFear = (dPtr >= 0) && dBsFear[dPtr] >= 0 && dBsFear[dPtr] <= 8;
                bool htfRecentBullDiv = (dPtr >= 0) && dBsBullDiv[dPtr] >= 0 && dBsBullDiv[dPtr] <= 10;
                bool htfGreenBar = (dPtr >= 0) && (dailyBars[dPtr].C > dailyBars[dPtr].O);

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

                if (isBullAnchor && isAnchorVolOk)
                {
                    bullActive = true; bullLow = lows[i]; bullHigh = highs[i]; bullBars = 0;
                    bullHasVol = hasVol && vols[i] > volMa[i] * 1.4;
                }
                if (bullActive)
                {
                    bullBars += 1;
                    if (closes[i] < bullLow || bullBars > 6) bullActive = false;
                }

                bool aLongRaw = false; double aSlLong = double.NaN;
                if (bullActive && bullBars >= 2 && closes[i] > bullHigh && !double.IsNaN(effEma200) && !double.IsNaN(a14))
                {
                    bool trendOk = closes[i] > effEma200 && htfBullish;
                    bool macdvOk = !double.IsNaN(curMv) && curMv <= 150.0;
                    bool subRes = macdvRising || sqzRising || recentFear || recentBullDiv || htfRevBull;
                    int sc = 1 + (bullHasVol ? 1 : 0) + (isConfirmVolOk ? 1 : 0) + ((subRes && trendOk) ? 1 : 0);
                    if (trendOk && macdvOk && subRes && sc >= 3) { aLongRaw = true; aSlLong = bullLow - a14 * 0.5; }
                    bullActive = false;
                }

                if (double.IsNaN(effEma200) || double.IsNaN(a14) || double.IsNaN(curMv) || double.IsNaN(curSig))
                {
                    BarEvent evSkip = new BarEvent(); evSkip.Index = i; evSkip.Atr = a14; events.Add(evSkip); continue;
                }

                bool revUp = revUpArr[i];
                bool rTrendHtfOk = !def.ForceRSmoothHtf || htfBullish;
                bool rTrendLongRaw = revUp && closes[i] > effEma200 && rTrendHtfOk && curMv <= 150.0 && (macdvRising || sqzRising || recentFear || recentBullDiv || htfRevBull);
                bool rCtrLongRaw = revUp && closes[i] <= effEma200 && (recentFear || (!double.IsNaN(mvMin8[i]) && mvMin8[i] <= -80.0) || recentBullDiv || htfRevBull) && (macdvRising || sqzRising) && closes[i] > bars[i].O;

                bool isLhDown = !double.IsNaN(sh0) && !double.IsNaN(sh1) && sh0 < sh1 && closes[i] < sh0;
                bool t1GateL = !((recentBearDiv15 && curMv < curSig) || (isLhDown && curMv < 0.0));

                bool aLongPass = aLongRaw && t1GateL;
                bool rTrendLongPass = rTrendLongRaw && t1GateL;
                bool aLongBlk = aLongRaw && !t1GateL;
                bool rTrendLongBlk = rTrendLongRaw && !t1GateL;

                bool sqzReleaseUp = hadSqzOn && ((sqzOff[i] && sqzVal[i] > 0.0 && sqzRising) || (sqzVal[i] > 0.0 && sqzVal[i - 1] <= 0.0));
                bool bLongCond = closes[i] > effEma144 && closes[i] > effEma169 && closes[i] > effEma200 && htfBullish &&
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
                    string name = sigArL ? "A+R" : sigAL ? "A" : sigBrL ? "B+R" : sigBL ? "B" : sigRtL ? "R顺" : sigRcL ? (cLongCond ? "R逆+恐" : "R逆") : sigCL ? "C恐抽" : (aLongBlk ? "A降" : "R降");
                    double sl = (sigArL || sigAL || (sigBlkL && aLongBlk)) ? aSlLong : (sigBrL || sigBL) ? (boxLowB[i] - a14 * 0.3) : (sigRtL || sigRcL || sigBlkL) ? ((!double.IsNaN(revUpLo[i]) ? revUpLo[i] : low5Arr[i]) - a14 * 0.4) : (low5Arr[i] - a14 * 0.3);
                    double risk = Math.Max(closes[i] - sl, a14 * 0.5);
                    double maxT3 = closes[i] + Math.Min(risk * 1.8, a14 * 4.0);
                    double slPct = closes[i] > 0 ? ((closes[i] - sl) / closes[i]) * 100.0 : 0.0;

                    if (slPct > 12.0 && tier != "T3")
                    {
                        tier = "T3";
                        name = name + "宽SL";
                    }
                    double tp1 = tier == "T3" ? (!double.IsNaN(ema144[i]) && ema144[i] > closes[i] ? Math.Min(ema144[i], maxT3) : maxT3) : (closes[i] + risk * 1.8);

                    cand = new SignalInfo();
                    cand.Tier = tier; cand.Name = name; cand.Sl = sl; cand.Tp1 = tp1; cand.SlPct = slPct;
                }

                // Apply Unified T3 Defense (HTF Stop-Falling + Circuit Breaker)
                bool t3Allowed = true;
                if (cand != null && cand.Tier == "T3")
                {
                    if (isLowerTf && def.HtfStopMode > 0)
                    {
                        bool htfStopOk = false;
                        if (def.HtfStopMode == 1)
                        {
                            htfStopOk = htfBullish || htfMvRising || htfRecentBullDiv || htfRevBull || (htfRecentFear && htfGreenBar);
                        }
                        else if (def.HtfStopMode == 2)
                        {
                            htfStopOk = htfBullish || (htfMvRising && (htfRecentFear || htfRecentBullDiv || htfRevBull));
                        }
                        else if (def.HtfStopMode == 3)
                        {
                            bool htfTrueBull = htfBullish && (double.IsNaN(htfMv) || htfMv > -50.0);
                            htfStopOk = htfTrueBull || (htfMvRising && (htfRecentFear || htfRecentBullDiv || htfRevBull));
                        }
                        if (!htfStopOk) t3Allowed = false;
                    }
                    if (def.RequireT3MvCross && !double.IsNaN(curMv) && !double.IsNaN(curSig) && curMv <= curSig)
                    {
                        t3Allowed = false;
                    }
                    if (def.CbMode > 0 && t3Locked)
                    {
                        t3Allowed = false;
                    }
                }

                SignalInfo finalSig = (cand != null && t3Allowed) ? cand : null;
                if (finalSig != null)
                {
                    lastLongBar = i;
                    if (finalSig.Tier == "T3")
                    {
                        lastT3Sl = finalSig.Sl;
                        trackingT3Sl = true;
                    }
                    else
                    {
                        // T1/T2 clears any prior T3 lock
                        t3Locked = false;
                        trackingT3Sl = false;
                    }
                }

                string dbg = "";
                if (cand != null)
                {
                    dbg = string.Format(inv,
                        "C={0:F2} E20={1:F2} E50={2:F2} E200={3:F2} | MV={4:F1}(Sig={5:F1},H={6:F1}) Vix={7:F1}(Fear={8}) SQZ={9:F2}(BDiv={10}) | 1D:[>E200={11}, MV={12:F1}, H_Rise={13}, Fear={14}, BDiv={15}, C>O={16}] | CB_Lock={17}",
                        closes[i], ema20[i], ema50[i], effEma200,
                        curMv, curSig, curH, wvf[i], recentFear ? "Y" : "N", sqzVal[i], recentBullDiv ? "Y" : "N",
                        htfBullish ? "Y" : "N", double.IsNaN(htfMv) ? 0.0 : htfMv, htfMvRising ? "Y" : "N", htfRecentFear ? "Y" : "N", htfRecentBullDiv ? "Y" : "N", htfGreenBar ? "Y" : "N",
                        t3Locked ? "Y" : "N");
                }

                BarEvent ev = new BarEvent();
                ev.Index = i; ev.LongSig = finalSig; ev.WarnOb = warnOb; ev.Atr = a14; ev.DbgText = dbg;
                events.Add(ev);
            }
            return events;
        }

        public static SimResult SimulateAShare(Bar[] bars, List<BarEvent> events, string sym, long startTs, double limitPct, bool is2H)
        {
            double buyCost = 0.0008; double sellCost = 0.0013;
            double initEq = 10000.0; double equity = initEq; double peakEq = initEq; double maxDd = 0.0;
            SimResult res = new SimResult();

            // Active position state
            bool hasPos = false;
            string tier = ""; string name = ""; int entryBar = -1; long sigTs = 0; int sigBar = -1;
            long entryTs = 0; double entry = 0.0; double qty = 0.0; double remFrac = 0.0;
            double curStop = 0.0; double initSl = 0.0; double tp1 = 0.0; bool tp1Hit = false;
            double peakClose = 0.0; double riskDollar = 0.0; double realizedPnl = 0.0;
            double minLow = 0.0; double maxHigh = 0.0; string dbgText = "";
            bool pendingWarnExit = false;

            // T+1 date check: on 2H, cannot exit on same calendar date (UTC+8) as entry!
            CultureInfo inv = CultureInfo.InvariantCulture;
            string entryDateStr = "";

            for (int i = 0; i < bars.Length - 1; i++)
            {
                Bar b = bars[i];
                BarEvent ev = events[i];
                string curDateStr = DateTimeOffset.FromUnixTimeMilliseconds(b.OpenMs).ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd", inv);

                if (hasPos)
                {
                    if (b.L < minLow) minLow = b.L;
                    if (b.H > maxHigh) maxHigh = b.H;
                    bool canExitT1 = is2H ? (curDateStr != entryDateStr) : (i > entryBar);
                    if (canExitT1)
                    {
                        bool limitDn = (b.O <= bars[i - 1].C * (1.0 - limitPct + 0.005)) && Math.Abs(b.O - b.H) < 1e-6 && Math.Abs(b.O - b.L) < 1e-6;
                        if (!limitDn)
                        {
                            double exitPx = double.NaN; string reason = ""; double closeFrac = 0.0;
                            if (pendingWarnExit)
                            {
                                exitPx = b.O; reason = "TP Warn"; closeFrac = remFrac; pendingWarnExit = false;
                            }
                            else if (b.O <= curStop)
                            {
                                exitPx = b.O; reason = tp1Hit ? "Trail/BE Gap" : "SL Gap"; closeFrac = remFrac;
                            }
                            else if (b.L <= curStop)
                            {
                                exitPx = curStop; reason = tp1Hit ? "Trail/BE" : "SL"; closeFrac = remFrac;
                            }
                            else
                            {
                                if (!tp1Hit && b.H >= tp1)
                                {
                                    double qHalf = qty * 0.5;
                                    double feeHalf = tp1 * qHalf * sellCost;
                                    double netHalf = (tp1 - entry) * qHalf - feeHalf;
                                    equity += netHalf; realizedPnl += netHalf; remFrac -= 0.5;
                                    tp1Hit = true; curStop = Math.Max(curStop, entry); peakClose = b.C;
                                }
                                if (tp1Hit && !double.IsNaN(ev.Atr))
                                {
                                    peakClose = Math.Max(peakClose, b.C);
                                    curStop = Math.Max(curStop, Math.Max(entry, peakClose - 2.0 * ev.Atr));
                                    if (ev.WarnOb) pendingWarnExit = true;
                                }
                            }

                            if (!double.IsNaN(exitPx))
                            {
                                double qExit = qty * closeFrac;
                                double feeEx = exitPx * qExit * sellCost;
                                double netEx = (exitPx - entry) * qExit - feeEx;
                                equity += netEx; realizedPnl += netEx; remFrac -= closeFrac;
                                TradeRecord tr = new TradeRecord();
                                tr.Sym = sym; tr.Tier = tier; tr.Name = name; tr.SignalBar = sigBar;
                                tr.SignalTs = sigTs; tr.EntryTs = entryTs; tr.ExitTs = b.OpenMs;
                                tr.Entry = entry; tr.Exit = exitPx; tr.Sl = initSl; tr.Tp1 = tp1;
                                tr.Pnl = realizedPnl; tr.RMult = riskDollar > 0.0 ? realizedPnl / riskDollar : 0.0;
                                tr.MaePct = ((minLow - entry) / entry) * 100.0;
                                tr.MfePct = ((maxHigh - entry) / entry) * 100.0;
                                tr.Reason = reason; tr.DbgText = dbgText;
                                res.Trades.Add(tr);
                                hasPos = false;
                            }
                        }
                    }
                }

                double mtm = equity;
                if (hasPos) mtm += (b.C - entry) * (qty * remFrac);
                if (mtm > peakEq) peakEq = mtm;
                double dd = peakEq > 0.0 ? (peakEq - mtm) / peakEq : 0.0;
                if (dd > maxDd) maxDd = dd;

                if (b.OpenMs < startTs) continue;

                if (!hasPos && ev.LongSig != null)
                {
                    Bar nextBar = bars[i + 1];
                    bool limitUp = (nextBar.O >= b.C * (1.0 + limitPct - 0.005)) && Math.Abs(nextBar.O - nextBar.H) < 1e-6 && Math.Abs(nextBar.O - nextBar.L) < 1e-6;
                    if (!limitUp)
                    {
                        double ent = nextBar.O;
                        double stopDist = ent - ev.LongSig.Sl;
                        if (stopDist > 0.0 && !double.IsNaN(ev.LongSig.Tp1))
                        {
                            double riskPct = ev.LongSig.Tier == "T1" ? 0.015 : ev.LongSig.Tier == "T2" ? 0.012 : 0.006;
                            double rDollar = equity * riskPct;
                            double maxCashQty = (equity * 0.999) / (ent * (1.0 + buyCost));
                            double q = Math.Min(rDollar / stopDist, maxCashQty);
                            if (q > 0.0)
                            {
                                double fee = ent * q * buyCost;
                                equity -= fee;
                                hasPos = true; tier = ev.LongSig.Tier; name = ev.LongSig.Name;
                                sigBar = i; sigTs = b.OpenMs; entryBar = i + 1; entryTs = nextBar.OpenMs;
                                entryDateStr = DateTimeOffset.FromUnixTimeMilliseconds(nextBar.OpenMs).ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd", inv);
                                entry = ent; qty = q; remFrac = 1.0; curStop = ev.LongSig.Sl; initSl = ev.LongSig.Sl; tp1 = ev.LongSig.Tp1;
                                tp1Hit = false; peakClose = ent; riskDollar = rDollar; realizedPnl = -fee;
                                minLow = nextBar.L; maxHigh = nextBar.H; dbgText = ev.DbgText; pendingWarnExit = false;
                            }
                        }
                    }
                }
            }

            if (hasPos)
            {
                Bar lastB = bars[bars.Length - 1];
                double qExit = qty * remFrac;
                double feeEx = lastB.C * qExit * sellCost;
                double netEx = (lastB.C - entry) * qExit - feeEx;
                equity += netEx; realizedPnl += netEx;
                TradeRecord tr = new TradeRecord();
                tr.Sym = sym; tr.Tier = tier; tr.Name = name; tr.SignalBar = sigBar;
                tr.SignalTs = sigTs; tr.EntryTs = entryTs; tr.ExitTs = lastB.OpenMs;
                tr.Entry = entry; tr.Exit = lastB.C; tr.Sl = initSl; tr.Tp1 = tp1;
                tr.Pnl = realizedPnl; tr.RMult = riskDollar > 0.0 ? realizedPnl / riskDollar : 0.0;
                tr.MaePct = ((minLow - entry) / entry) * 100.0;
                tr.MfePct = ((maxHigh - entry) / entry) * 100.0;
                tr.Reason = "EOD"; tr.DbgText = dbgText;
                res.Trades.Add(tr);
            }

            res.FinalEquity = equity;
            res.RetPct = ((equity - initEq) / initEq) * 100.0;
            res.MaxDdPct = maxDd * 100.0;
            return res;
        }

        public static SummaryStats Summarize(List<TradeRecord> trades)
        {
            SummaryStats s = new SummaryStats();
            s.N = trades.Count;
            if (s.N == 0) return s;
            int wins = 0; double grossWin = 0.0; double grossLoss = 0.0; double sumR = 0.0;
            int t3n = 0; int t3l = 0; double t3r = 0.0;
            for (int i = 0; i < trades.Count; i++)
            {
                TradeRecord t = trades[i];
                if (t.Pnl > 0.0) { wins++; grossWin += t.Pnl; } else { grossLoss += Math.Abs(t.Pnl); }
                sumR += t.RMult;
                if (t.Tier == "T3") { t3n++; t3r += t.RMult; if (t.Pnl <= 0.0) t3l++; }
            }
            s.WinRate = (wins * 100.0) / s.N;
            s.Pf = grossLoss > 0.0 ? (grossWin / grossLoss) : (grossWin > 0.0 ? 99.0 : 0.0);
            s.AvgR = sumR / s.N;
            s.T3N = t3n; s.T3LossN = t3l; s.T3AvgR = t3n > 0 ? (t3r / t3n) : 0.0;
            return s;
        }

        public static string RunAll(string dataDir)
        {
            CultureInfo inv = CultureInfo.InvariantCulture;
            StringBuilder sb = new StringBuilder();

            Bar[] bars1d = LoadCsv(Path.Combine(dataDir, "cn_002046_1d.csv"));
            Bar[] bars2h = LoadCsv(Path.Combine(dataDir, "cn_002046_2h.csv"));

            DefenseConfig[] defs = new DefenseConfig[]
            {
                new DefenseConfig { Id = "Baseline",     HtfStopMode = 0, CbMode = 0, ForceRSmoothHtf = false },
                new DefenseConfig { Id = "D1_HTFStop",   HtfStopMode = 1, CbMode = 0, ForceRSmoothHtf = true },
                new DefenseConfig { Id = "D1_HTFStrict", HtfStopMode = 2, CbMode = 0, ForceRSmoothHtf = true },
                new DefenseConfig { Id = "D2_CB_E20",    HtfStopMode = 0, CbMode = 1, ForceRSmoothHtf = false },
                new DefenseConfig { Id = "D2_CB_Strict", HtfStopMode = 0, CbMode = 2, ForceRSmoothHtf = false },
                new DefenseConfig { Id = "D3_Dual_A",    HtfStopMode = 1, CbMode = 1, ForceRSmoothHtf = true },
                new DefenseConfig { Id = "D3_Dual_B",    HtfStopMode = 2, CbMode = 2, ForceRSmoothHtf = true },
                new DefenseConfig { Id = "D3_Dual_Mix",  HtfStopMode = 2, CbMode = 1, ForceRSmoothHtf = true },
                new DefenseConfig { Id = "D3_MV50_CB",   HtfStopMode = 3, CbMode = 1, ForceRSmoothHtf = true },
                new DefenseConfig { Id = "D3_Cross_CB",  HtfStopMode = 3, CbMode = 1, ForceRSmoothHtf = true, RequireT3MvCross = true }
            };

            // PART A: Forensic Dump on 002046 (2026-06-01 .. 2026-11-30) under Baseline
            long jun2026Ms = DateTimeOffset.ParseExact("2026-06-01 00:00:00 +08:00", "yyyy-MM-dd HH:mm:ss zzz", inv).ToUnixTimeMilliseconds();
            sb.AppendLine("=== PART A1: 002046 [2H] ALL SIGNALS (2026-06 ~ 2026-11) UNDER BASELINE SOP A_v1 ===");
            List<BarEvent> ev2hBase = GenerateSignals(bars2h, bars1d, true, defs[0]);
            SimResult sim2hBase = SimulateAShare(bars2h, ev2hBase, "002046", jun2026Ms, 0.10, true);
            for (int i = 0; i < ev2hBase.Count; i++)
            {
                if (bars2h[i].OpenMs < jun2026Ms) continue;
                if (ev2hBase[i].LongSig != null)
                {
                    SignalInfo s = ev2hBase[i].LongSig;
                    string dt = DateTimeOffset.FromUnixTimeMilliseconds(bars2h[i].OpenMs).ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd HH:mm", inv);
                    string trInfo = "SKIPPED(pos open or limit-up)";
                    for (int ti = 0; ti < sim2hBase.Trades.Count; ti++)
                    {
                        if (sim2hBase.Trades[ti].SignalBar == i)
                        {
                            TradeRecord tr = sim2hBase.Trades[ti];
                            string exDt = DateTimeOffset.FromUnixTimeMilliseconds(tr.ExitTs).ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd HH:mm", inv);
                            trInfo = string.Format(inv, "Entry={0:F2} Exit={1:F2}({2}) [{3}] R={4:F2} MAE={5:F1}% MFE={6:F1}%", tr.Entry, tr.Exit, exDt, tr.Reason, tr.RMult, tr.MaePct, tr.MfePct);
                            break;
                        }
                    }
                    sb.AppendLine(string.Format(inv, "  {0} | [{1}] {2,-8} | SL={3:F2}(-{4:F1}%) TP1={5:F2} | {6} | {7}", dt, s.Tier, s.Name, s.Sl, s.SlPct, s.Tp1, trInfo, ev2hBase[i].DbgText));
                }
            }

            sb.AppendLine("\n=== PART A2: 002046 [1D] ALL SIGNALS (2026-06 ~ 2026-11) UNDER BASELINE SOP A_v1 ===");
            List<BarEvent> ev1dBase = GenerateSignals(bars1d, bars1d, false, defs[0]);
            SimResult sim1dBase = SimulateAShare(bars1d, ev1dBase, "002046", jun2026Ms, 0.10, false);
            for (int i = 0; i < ev1dBase.Count; i++)
            {
                if (bars1d[i].OpenMs < jun2026Ms) continue;
                if (ev1dBase[i].LongSig != null)
                {
                    SignalInfo s = ev1dBase[i].LongSig;
                    string dt = DateTimeOffset.FromUnixTimeMilliseconds(bars1d[i].OpenMs).ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd", inv);
                    string trInfo = "SKIPPED(pos open or limit-up)";
                    for (int ti = 0; ti < sim1dBase.Trades.Count; ti++)
                    {
                        if (sim1dBase.Trades[ti].SignalBar == i)
                        {
                            TradeRecord tr = sim1dBase.Trades[ti];
                            string exDt = DateTimeOffset.FromUnixTimeMilliseconds(tr.ExitTs).ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd", inv);
                            trInfo = string.Format(inv, "Entry={0:F2} Exit={1:F2}({2}) [{3}] R={4:F2} MAE={5:F1}% MFE={6:F1}%", tr.Entry, tr.Exit, exDt, tr.Reason, tr.RMult, tr.MaePct, tr.MfePct);
                            break;
                        }
                    }
                    sb.AppendLine(string.Format(inv, "  {0} | [{1}] {2,-8} | SL={3:F2}(-{4:F1}%) TP1={5:F2} | {6} | {7}", dt, s.Tier, s.Name, s.Sl, s.SlPct, s.Tp1, trInfo, ev1dBase[i].DbgText));
                }
            }

            // PART B1: 002046 Dual-Defense Quantitative Comparison
            long julAugStart = DateTimeOffset.ParseExact("2026-07-01 00:00:00 +08:00", "yyyy-MM-dd HH:mm:ss zzz", inv).ToUnixTimeMilliseconds();
            long yr1Start2h = bars2h[Math.Max(0, bars2h.Length - 490)].OpenMs;
            long yr2Start2h = bars2h[Math.Max(0, bars2h.Length - 980)].OpenMs;
            long yr1Start1d = bars1d[Math.Max(0, bars1d.Length - 245)].OpenMs;
            long yr2Start1d = bars1d[Math.Max(0, bars1d.Length - 490)].OpenMs;

            sb.AppendLine("\n=== PART B1: 002046 [2H] JUL-NOV CRASH & FULL 1Y / 2Y DUAL-DEFENSE COMPARISON ===");
            for (int di = 0; di < defs.Length; di++)
            {
                List<BarEvent> ev2 = GenerateSignals(bars2h, bars1d, true, defs[di]);
                SimResult sJul = SimulateAShare(bars2h, ev2, "002046", julAugStart, 0.10, true);
                SimResult s1Y  = SimulateAShare(bars2h, ev2, "002046", yr1Start2h, 0.10, true);
                SimResult s2Y  = SimulateAShare(bars2h, ev2, "002046", yr2Start2h, 0.10, true);
                SummaryStats stJul = Summarize(sJul.Trades);
                SummaryStats st1Y  = Summarize(s1Y.Trades);
                SummaryStats st2Y  = Summarize(s2Y.Trades);
                sb.AppendLine(string.Format(inv,
                    "{0,-13} | Jul-Nov(Ret={1,6:F2}% DD={2,5:F2}% n={3,2} T3={4}/{5}loss T3R={6,5:F2}) | 1Y(Ret={7,6:F2}% DD={8,5:F2}% PF={9,4:F2} T3={10}) | 2Y(Ret={11,6:F2}% DD={12,5:F2}% PF={13,4:F2} T3={14})",
                    defs[di].Id, sJul.RetPct, sJul.MaxDdPct, stJul.N, stJul.T3N, stJul.T3LossN, stJul.T3AvgR,
                    s1Y.RetPct, s1Y.MaxDdPct, st1Y.Pf, st1Y.T3N, s2Y.RetPct, s2Y.MaxDdPct, st2Y.Pf, st2Y.T3N));
            }

            sb.AppendLine("\n=== PART B2: 002046 [1D] 1Y / 2Y DUAL-DEFENSE COMPARISON ===");
            for (int di = 0; di < defs.Length; di++)
            {
                List<BarEvent> ev1 = GenerateSignals(bars1d, bars1d, false, defs[di]);
                SimResult s1Y = SimulateAShare(bars1d, ev1, "002046", yr1Start1d, 0.10, false);
                SimResult s2Y = SimulateAShare(bars1d, ev1, "002046", yr2Start1d, 0.10, false);
                SummaryStats st1Y = Summarize(s1Y.Trades);
                SummaryStats st2Y = Summarize(s2Y.Trades);
                sb.AppendLine(string.Format(inv,
                    "{0,-13} | 1Y(Ret={1,6:F2}% DD={2,5:F2}% n={3,2} WR={4,5:F1}% PF={5,4:F2} T3={6}/{7}loss) | 2Y(Ret={8,6:F2}% DD={9,5:F2}% n={10,2} WR={11,5:F1}% PF={12,4:F2} T3={13}/{14}loss)",
                    defs[di].Id, s1Y.RetPct, s1Y.MaxDdPct, st1Y.N, st1Y.WinRate, st1Y.Pf, st1Y.T3N, st1Y.T3LossN,
                    s2Y.RetPct, s2Y.MaxDdPct, st2Y.N, st2Y.WinRate, st2Y.Pf, st2Y.T3N, st2Y.T3LossN));
            }

            // PART B3: 12-Stock STAR/ChiNext Basket Regression Check (1D, 1Y & 2Y)
            string[] codes = new string[] { "588000", "159915", "688981", "688041", "688256", "688012", "688111", "300750", "300308", "300059", "300274", "300502" };
            Dictionary<string, Bar[]> basket = new Dictionary<string, Bar[]>();
            for (int ci = 0; ci < codes.Length; ci++) basket[codes[ci]] = LoadCsv(Path.Combine(dataDir, "cn_" + codes[ci] + "_1d.csv"));

            sb.AppendLine("\n=== PART B3: 12-STOCK STAR+CHINEXT BASKET [1D] REGRESSION CHECK (1Y & 2Y) ===");
            int[] wins = new int[] { 245, 490 };
            string[] wNames = new string[] { "1Y", "2Y" };
            for (int w = 0; w < wins.Length; w++)
            {
                sb.AppendLine("--- " + wNames[w] + " ---");
                for (int di = 0; di < defs.Length; di++)
                {
                    if (defs[di].HtfStopMode > 0 && defs[di].CbMode == 0) continue; // on 1D only CB variants change signals
                    List<TradeRecord> allTr = new List<TradeRecord>();
                    double eqSum = 0.0; double ddSum = 0.0; double wstDd = 0.0;
                    for (int ci = 0; ci < codes.Length; ci++)
                    {
                        Bar[] b = basket[codes[ci]];
                        long stTs = b[Math.Max(0, b.Length - wins[w])].OpenMs;
                        List<BarEvent> ev = GenerateSignals(b, b, false, defs[di]);
                        SimResult sr = SimulateAShare(b, ev, codes[ci], stTs, 0.20, false);
                        allTr.AddRange(sr.Trades);
                        eqSum += sr.FinalEquity; ddSum += sr.MaxDdPct;
                        if (sr.MaxDdPct > wstDd) wstDd = sr.MaxDdPct;
                    }
                    double portRet = ((eqSum - codes.Length * 10000.0) / (codes.Length * 10000.0)) * 100.0;
                    SummaryStats agg = Summarize(allTr);
                    sb.AppendLine(string.Format(inv,
                        "{0,-13} | Port={1,6:F2}% | AvgDD={2,5:F2}% | WstDD={3,5:F2}% | n={4,3} WR={5,5:F1}% PF={6,4:F2} AvgR={7,6:F3} | T3={8}({9}loss, T3R={10,5:F3})",
                        defs[di].Id, portRet, ddSum / codes.Length, wstDd, agg.N, agg.WinRate, agg.Pf, agg.AvgR, agg.T3N, agg.T3LossN, agg.T3AvgR));
                }
            }

            return sb.ToString();
        }
    }
}
'@

Add-Type -TypeDefinition $CSharpCode -Language CSharp
$Out = [SopForensics002046.Engine]::RunAll($DataDir)
Write-Output $Out
