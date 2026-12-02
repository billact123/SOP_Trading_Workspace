$ErrorActionPreference = 'Stop'

$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataDir = Join-Path $BaseDir 'data'

$CSharpCode = @'
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;

namespace SopAShareBacktest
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
        public int Dir;
        public string Tier;
        public string Name;
        public double Sl;
        public double Tp1;
        public double SigClose;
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
        public string Plate;
        public string Tier;
        public string Name;
        public long EntryTs;
        public long ExitTs;
        public double Entry;
        public double Exit;
        public double Pnl;
        public double RMult;
        public string Reason;
    }

    public class SimResult
    {
        public double FinalEquity;
        public double RetPct;
        public double MaxDdPct;
        public List<TradeRecord> Trades = new List<TradeRecord>();
    }

    public class VariantConfig
    {
        public string Id;
        public int LookBack = 12;
        public double AnchorVol = 1.2;
        public double ConfirmVol = 1.2;
        public double VixMult = 2.0;
        public int VixLb = 50;
        public int EmaV1 = 144;
        public int EmaV2 = 169;
        public int EmaMacLen = 200;
        public string GateMode = "none";      // none, v3C6, v3C1, v3C3
        public bool DowngradeMode = false;
        public double MaxSlPct = 0.0;         // 0 = disabled, e.g. 0.12 = 12%
        public bool AntiChaseDowngrade = false;
        public string IdxFilterMode = "none"; // none, block, downgrade
    }

    public class PlateRegime
    {
        public bool[] Bullish;
        public bool[] GateOk;
    }

    public class SymbolMeta
    {
        public string Code;
        public string Name;
        public string Plate; // STAR_ETF, CHINEXT_ETF, STAR, CHINEXT
        public string BenchmarkCode;
    }

    public class Position
    {
        public string Tier;
        public string Name;
        public int EntryBar;
        public long EntryTs;
        public double Entry;
        public double Qty;
        public double RemFrac;
        public double CurStop;
        public double Tp1;
        public bool Tp1Hit;
        public double PeakClose;
        public double RiskDollar;
        public double RealizedPnl;
    }

    public class SummaryStats
    {
        public int N;
        public double WinRate;
        public double Pf;
        public double AvgR;
        public double NetPnl;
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
                    sum = 0.0;
                    validCount = 0;
                    continue;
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
            double sum = 0.0;
            int count = 0;
            bool seeded = false;
            for (int i = 0; i < n; i++)
            {
                double x = arr[i];
                if (double.IsNaN(x) || double.IsInfinity(x))
                {
                    sum = 0.0;
                    count = 0;
                    seeded = false;
                    continue;
                }
                if (!seeded)
                {
                    sum += x;
                    count++;
                    if (count == len)
                    {
                        outArr[i] = sum / len;
                        seeded = true;
                    }
                }
                else
                {
                    outArr[i] = alpha * x + (1.0 - alpha) * outArr[i - 1];
                }
            }
            return outArr;
        }

        public static double[] PineRma(double[] arr, int len)
        {
            int n = arr.Length;
            double[] outArr = MakeNaN(n);
            double sum = 0.0;
            int count = 0;
            bool seeded = false;
            for (int i = 0; i < n; i++)
            {
                double x = arr[i];
                if (double.IsNaN(x) || double.IsInfinity(x))
                {
                    sum = 0.0;
                    count = 0;
                    seeded = false;
                    continue;
                }
                if (!seeded)
                {
                    sum += x;
                    count++;
                    if (count == len)
                    {
                        outArr[i] = sum / len;
                        seeded = true;
                    }
                }
                else
                {
                    outArr[i] = (outArr[i - 1] * (len - 1) + x) / len;
                }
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
                    double tr1 = bars[i].H - bars[i].L;
                    double tr2 = Math.Abs(bars[i].H - pc);
                    double tr3 = Math.Abs(bars[i].L - pc);
                    outArr[i] = Math.Max(tr1, Math.Max(tr2, tr3));
                }
            }
            return outArr;
        }

        public static double[] PineAtr(Bar[] bars, int len)
        {
            return PineRma(PineTr(bars), len);
        }

        public static double[] PineStdev(double[] arr, int len)
        {
            int n = arr.Length;
            double[] outArr = MakeNaN(n);
            for (int i = len - 1; i < n; i++)
            {
                double sum = 0.0;
                bool ok = true;
                for (int j = i - len + 1; j <= i; j++)
                {
                    if (double.IsNaN(arr[j]) || double.IsInfinity(arr[j])) { ok = false; break; }
                    sum += arr[j];
                }
                if (!ok) continue;
                double mean = sum / len;
                double sq = 0.0;
                for (int j = i - len + 1; j <= i; j++)
                {
                    double d = arr[j] - mean;
                    sq += d * d;
                }
                outArr[i] = Math.Sqrt(sq / len);
            }
            return outArr;
        }

        public static double[] PineHighest(double[] arr, int len)
        {
            int n = arr.Length;
            double[] outArr = MakeNaN(n);
            for (int i = len - 1; i < n; i++)
            {
                double m = double.NegativeInfinity;
                bool ok = true;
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
            int n = arr.Length;
            double[] outArr = MakeNaN(n);
            for (int i = len - 1; i < n; i++)
            {
                double m = double.PositiveInfinity;
                bool ok = true;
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
            for (int k = start; k <= end; k++)
            {
                if (arr[k] > m) m = arr[k];
            }
            return m;
        }

        public static double PineLowestSlice(double[] arr, int start, int end)
        {
            if (start < 0) return double.NaN;
            double m = double.PositiveInfinity;
            for (int k = start; k <= end; k++)
            {
                if (arr[k] < m) m = arr[k];
            }
            return m;
        }

        public static double[] PineLinreg(double[] arr, int len)
        {
            int n = arr.Length;
            double[] outArr = MakeNaN(n);
            double sumX = (len * (len - 1)) / 2.0;
            double sumX2 = ((len - 1) * len * (2 * len - 1)) / 6.0;
            double denom = len * sumX2 - sumX * sumX;
            for (int i = len - 1; i < n; i++)
            {
                double sumY = 0.0;
                double sumXY = 0.0;
                bool ok = true;
                for (int x = 0; x < len; x++)
                {
                    double y = arr[i - (len - 1 - x)];
                    if (double.IsNaN(y) || double.IsInfinity(y)) { ok = false; break; }
                    sumY += y;
                    sumXY += x * y;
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
            int n = arr.Length;
            double[] outArr = MakeNaN(n);
            for (int i = left + right; i < n; i++)
            {
                int p = i - right;
                double val = arr[p];
                if (double.IsNaN(val) || double.IsInfinity(val)) continue;
                bool ok = true;
                for (int j = p - left; j < p; j++)
                {
                    if (double.IsNaN(arr[j]) || arr[j] > val) { ok = false; break; }
                }
                if (!ok) continue;
                for (int j = p + 1; j <= p + right; j++)
                {
                    if (double.IsNaN(arr[j]) || arr[j] >= val) { ok = false; break; }
                }
                if (ok) outArr[i] = val;
            }
            return outArr;
        }

        public static double[] PinePivotLow(double[] arr, int left, int right)
        {
            int n = arr.Length;
            double[] outArr = MakeNaN(n);
            for (int i = left + right; i < n; i++)
            {
                int p = i - right;
                double val = arr[p];
                if (double.IsNaN(val) || double.IsInfinity(val)) continue;
                bool ok = true;
                for (int j = p - left; j < p; j++)
                {
                    if (double.IsNaN(arr[j]) || arr[j] < val) { ok = false; break; }
                }
                if (!ok) continue;
                for (int j = p + 1; j <= p + right; j++)
                {
                    if (double.IsNaN(arr[j]) || arr[j] <= val) { ok = false; break; }
                }
                if (ok) outArr[i] = val;
            }
            return outArr;
        }

        public static int[] ComputeBarssince(bool[] arr)
        {
            int n = arr.Length;
            int[] outArr = new int[n];
            int last = -1;
            for (int i = 0; i < n; i++)
            {
                if (arr[i]) last = i;
                outArr[i] = last >= 0 ? (i - last) : -1;
            }
            return outArr;
        }

        private static void ComputeReversalCore(Bar[] bars, int lb, int conf, out bool[] rUp, out double[] rUpLo)
        {
            int n = bars.Length;
            double[] lows = new double[n];
            double[] highs = new double[n];
            for (int i = 0; i < n; i++) { lows[i] = bars[i].L; highs[i] = bars[i].H; }

            double[] ancLo = PineLowest(lows, Math.Max(1, lb - 1));
            bool[] isBAnc = new bool[n];
            for (int i = 1; i < n; i++)
            {
                if (!double.IsNaN(ancLo[i - 1]) && bars[i].C < ancLo[i - 1]) isBAnc[i] = true;
            }

            rUp = new bool[n];
            rUpLo = MakeNaN(n);
            for (int i = conf + 1; i < n; i++)
            {
                if (!isBAnc[i])
                {
                    for (int k = 1; k <= conf + 1; k++)
                    {
                        if (isBAnc[i - k])
                        {
                            bool valid = true;
                            for (int j = 1; j < k; j++)
                            {
                                if (bars[i - j].C < bars[i - k].L || bars[i - j].C > bars[i - k].H)
                                {
                                    valid = false;
                                    break;
                                }
                            }
                            if (valid && bars[i].C > bars[i - k].H)
                            {
                                rUp[i] = true;
                                rUpLo[i] = bars[i - k].L;
                            }
                            break;
                        }
                    }
                }
            }
        }

        private static void ComputeMacdV(Bar[] bars, out double[] mv, out double[] sig, out double[] hist)
        {
            int n = bars.Length;
            double[] closes = new double[n];
            for (int i = 0; i < n; i++) closes[i] = bars[i].C;
            double[] ema12 = PineEma(closes, 12);
            double[] ema26 = PineEma(closes, 26);
            double[] atr26 = PineAtr(bars, 26);

            mv = MakeNaN(n);
            for (int i = 0; i < n; i++)
            {
                if (!double.IsNaN(ema12[i]) && !double.IsNaN(ema26[i]) && !double.IsNaN(atr26[i]) && atr26[i] > 0.0)
                {
                    mv[i] = ((ema12[i] - ema26[i]) / atr26[i]) * 100.0;
                }
            }
            sig = PineEma(mv, 9);
            hist = MakeNaN(n);
            for (int i = 0; i < n; i++)
            {
                if (!double.IsNaN(mv[i]) && !double.IsNaN(sig[i])) hist[i] = mv[i] - sig[i];
            }
        }

        public static PlateRegime ComputePlateRegime(Bar[] idxBars, int emaMacLen)
        {
            int n = idxBars.Length;
            double[] closes = new double[n];
            double[] highs = new double[n];
            double[] lows = new double[n];
            for (int i = 0; i < n; i++) { closes[i] = idxBars[i].C; highs[i] = idxBars[i].H; lows[i] = idxBars[i].L; }

            double[] emaMac = PineEma(closes, emaMacLen);
            double[] mv, mvSig, mvHist;
            ComputeMacdV(idxBars, out mv, out mvSig, out mvHist);

            double[] sqzBasis = PineSma(closes, 20);
            double[] sqzHi20 = PineHighest(highs, 20);
            double[] sqzLo20 = PineLowest(lows, 20);
            double[] sqzRawDiff = MakeNaN(n);
            for (int i = 0; i < n; i++)
            {
                if (!double.IsNaN(sqzHi20[i]) && !double.IsNaN(sqzLo20[i]) && !double.IsNaN(sqzBasis[i]))
                {
                    double avg1 = (sqzHi20[i] + sqzLo20[i]) / 2.0;
                    double avg2 = (avg1 + sqzBasis[i]) / 2.0;
                    sqzRawDiff[i] = closes[i] - avg2;
                }
            }
            double[] sqzVal = PineLinreg(sqzRawDiff, 20);
            double[] phArr = PinePivotHigh(sqzVal, 5, 3);
            bool[] bearDiv = new bool[n];
            int lastPhIdx = -1; double prevPhOsc = double.NaN; double prevPhPx = double.NaN;
            for (int i = 8; i < n; i++)
            {
                if (!double.IsNaN(phArr[i]))
                {
                    int dist = lastPhIdx >= 0 ? (i - lastPhIdx) : -1;
                    if (dist >= 2 && dist <= 45 && !double.IsNaN(prevPhOsc))
                    {
                        if (sqzVal[i - 3] < prevPhOsc && highs[i - 3] > prevPhPx) bearDiv[i] = true;
                    }
                    lastPhIdx = i;
                    prevPhOsc = sqzVal[i - 3];
                    prevPhPx = highs[i - 3];
                }
            }
            int[] bsBearDiv = ComputeBarssince(bearDiv);

            double[] shB = PinePivotHigh(highs, 3, 2);
            double sh0 = double.NaN, sh1 = double.NaN;

            PlateRegime reg = new PlateRegime();
            reg.Bullish = new bool[n];
            reg.GateOk = new bool[n];
            for (int i = 0; i < n; i++)
            {
                if (!double.IsNaN(shB[i])) { sh1 = sh0; sh0 = shB[i]; }
                bool bull = double.IsNaN(emaMac[i]) || closes[i] > emaMac[i];
                bool isLhDown = !double.IsNaN(sh0) && !double.IsNaN(sh1) && sh0 < sh1 && closes[i] < sh0;
                bool recentBearDiv15 = bsBearDiv[i] >= 0 && bsBearDiv[i] <= 15;
                bool gate = true;
                if (!double.IsNaN(mv[i]) && !double.IsNaN(mvSig[i]))
                {
                    gate = !((recentBearDiv15 && mv[i] < mvSig[i]) || (isLhDown && mv[i] < 0.0));
                }
                reg.Bullish[i] = bull;
                reg.GateOk[i] = gate;
            }
            return reg;
        }

        public static List<BarEvent> GenerateSignals(Bar[] bars, Bar[] idxBars, PlateRegime idxRegime, VariantConfig cfg)
        {
            int n = bars.Length;
            double[] closes = new double[n];
            double[] highs = new double[n];
            double[] lows = new double[n];
            double[] vols = new double[n];
            for (int i = 0; i < n; i++)
            {
                closes[i] = bars[i].C;
                highs[i] = bars[i].H;
                lows[i] = bars[i].L;
                vols[i] = bars[i].V;
            }

            double[] ema50 = PineEma(closes, 50);
            double[] emaV1 = PineEma(closes, cfg.EmaV1);
            double[] emaV2 = PineEma(closes, cfg.EmaV2);
            double[] emaMac = PineEma(closes, cfg.EmaMacLen);
            double[] atr14 = PineAtr(bars, 14);
            double[] volMa = PineSma(vols, 20);

            double[] mv, mvSig, mvHist;
            ComputeMacdV(bars, out mv, out mvSig, out mvHist);
            double[] mvMin8 = PineLowest(mv, 8);

            // VixFix
            double[] wvfHiC = PineHighest(closes, 20);
            double[] wvf = MakeNaN(n);
            for (int i = 0; i < n; i++)
            {
                if (!double.IsNaN(wvfHiC[i]) && wvfHiC[i] > 0.0)
                {
                    wvf[i] = ((wvfHiC[i] - lows[i]) / wvfHiC[i]) * 100.0;
                }
            }
            double[] wvfStd = PineStdev(wvf, 20);
            double[] wvfMid = PineSma(wvf, 20);
            double[] wvfHiQ = PineHighest(wvf, cfg.VixLb);
            bool[] isFear = new bool[n];
            for (int i = 0; i < n; i++)
            {
                double up = (!double.IsNaN(wvfMid[i]) && !double.IsNaN(wvfStd[i])) ? (wvfMid[i] + cfg.VixMult * wvfStd[i]) : double.NaN;
                double hq = !double.IsNaN(wvfHiQ[i]) ? (wvfHiQ[i] * 0.85) : double.NaN;
                if ((!double.IsNaN(up) && wvf[i] >= up) || (!double.IsNaN(hq) && wvf[i] >= hq)) isFear[i] = true;
            }
            int[] bsFear = ComputeBarssince(isFear);

            // SQZMOM_DIV_v2
            double[] sqzBasis = PineSma(closes, 20);
            double[] sqzDev = PineStdev(closes, 20);
            double[] sqzRma = PineSma(PineTr(bars), 20);
            double[] sqzHi20 = PineHighest(highs, 20);
            double[] sqzLo20 = PineLowest(lows, 20);
            double[] sqzRawDiff = MakeNaN(n);
            bool[] sqzOn = new bool[n];
            bool[] sqzOff = new bool[n];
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
            bool[] bullDiv = new bool[n];
            bool[] bearDiv = new bool[n];
            int lastPlIdx = -1; double prevPlOsc = double.NaN; double prevPlPx = double.NaN;
            int lastPhIdx = -1; double prevPhOsc = double.NaN; double prevPhPx = double.NaN;
            for (int i = 8; i < n; i++)
            {
                if (!double.IsNaN(plArr[i]))
                {
                    int dist = lastPlIdx >= 0 ? (i - lastPlIdx) : -1;
                    if (dist >= 2 && dist <= 45 && !double.IsNaN(prevPlOsc))
                    {
                        if (sqzVal[i - 3] > prevPlOsc && lows[i - 3] < prevPlPx) bullDiv[i] = true;
                    }
                    lastPlIdx = i; prevPlOsc = sqzVal[i - 3]; prevPlPx = lows[i - 3];
                }
                if (!double.IsNaN(phArr[i]))
                {
                    int dist = lastPhIdx >= 0 ? (i - lastPhIdx) : -1;
                    if (dist >= 2 && dist <= 45 && !double.IsNaN(prevPhOsc))
                    {
                        if (sqzVal[i - 3] < prevPhOsc && highs[i - 3] > prevPhPx) bearDiv[i] = true;
                    }
                    lastPhIdx = i; prevPhOsc = sqzVal[i - 3]; prevPhPx = highs[i - 3];
                }
            }
            int[] bsBullDiv = ComputeBarssince(bullDiv);
            int[] bsBearDiv = ComputeBarssince(bearDiv);

            double[] shB = PinePivotHigh(highs, 3, 2);
            double sh0 = double.NaN, sh1 = double.NaN;

            bool[] revUpArr; double[] revUpLo;
            ComputeReversalCore(bars, 20, 3, out revUpArr, out revUpLo);

            double[] prevLowLb = PineLowest(lows, cfg.LookBack);
            double[] prevHighLb = PineHighest(highs, cfg.LookBack);
            double[] boxLowB = PineLowest(lows, 10);
            double[] boxHighB = PineHighest(highs, 10);
            double[] low5Arr = PineLowest(lows, 5);

            bool bullActive = false; double bullLow = 0.0; double bullHigh = 0.0; int bullBars = 0; bool bullHasVol = false;
            int lastLongBar = -999;
            int idxPtr = -1;

            List<BarEvent> events = new List<BarEvent>(n);
            BarEvent ev0 = new BarEvent();
            ev0.Index = 0;
            ev0.Atr = atr14[0];
            events.Add(ev0);

            for (int i = 1; i < n; i++)
            {
                if (!double.IsNaN(shB[i])) { sh1 = sh0; sh0 = shB[i]; }

                if (idxBars != null)
                {
                    while (idxPtr + 1 < idxBars.Length && idxBars[idxPtr + 1].CloseMs <= bars[i].CloseMs)
                    {
                        idxPtr++;
                    }
                }

                double effEmaMac = !double.IsNaN(emaMac[i]) ? emaMac[i] : !double.IsNaN(emaV1[i]) ? emaV1[i] : ema50[i];
                double effEmaV1 = !double.IsNaN(emaV1[i]) ? emaV1[i] : effEmaMac;
                double effEmaV2 = !double.IsNaN(emaV2[i]) ? emaV2[i] : effEmaMac;
                double a14 = atr14[i];
                bool hasVol = !double.IsNaN(vols[i]) && vols[i] > 0.0 && !double.IsNaN(volMa[i]) && volMa[i] > 0.0;

                // On 1D, HTF is current symbol 1D itself (effEmaMac)
                bool htfBullish = double.IsNaN(effEmaMac) || closes[i] > effEmaMac;

                bool idxBullishOk = true;
                bool idxGateOk = true;
                if (idxRegime != null && idxPtr >= 0)
                {
                    idxBullishOk = idxRegime.Bullish[idxPtr];
                    idxGateOk = idxRegime.GateOk[idxPtr];
                }

                double curMv = mv[i];
                double curSig = mvSig[i];
                double curH = mvHist[i];
                double prevH = mvHist[i - 1];
                double prevMv = mv[i - 1];

                bool macdvRising = !double.IsNaN(curH) && !double.IsNaN(prevH) && curH > prevH;
                bool recentFear = bsFear[i] >= 0 && bsFear[i] <= 8;
                bool recentBullDiv = bsBullDiv[i] >= 0 && bsBullDiv[i] <= 10;
                bool recentBearDiv15 = bsBearDiv[i] >= 0 && bsBearDiv[i] <= 15;
                bool hadSqzOn = bsSqzOn[i] >= 0 && bsSqzOn[i] <= 6;
                bool sqzRising = !double.IsNaN(sqzVal[i]) && !double.IsNaN(sqzVal[i - 1]) && sqzVal[i] > sqzVal[i - 1];

                bool isBullAnchor = !double.IsNaN(prevLowLb[i - 1]) && closes[i] < prevLowLb[i - 1];
                bool isAnchorVolOk = !hasVol || vols[i] > volMa[i] * cfg.AnchorVol;
                bool isConfirmVolOk = !hasVol || vols[i] > volMa[i] * cfg.ConfirmVol;

                if (isBullAnchor && isAnchorVolOk)
                {
                    bullActive = true;
                    bullLow = lows[i];
                    bullHigh = highs[i];
                    bullBars = 0;
                    bullHasVol = hasVol && vols[i] > volMa[i] * cfg.AnchorVol;
                }

                if (bullActive)
                {
                    bullBars += 1;
                    if (closes[i] < bullLow || bullBars > 6) bullActive = false;
                }

                bool aLongRaw = false;
                double aSlLong = double.NaN;
                if (bullActive && bullBars >= 2 && closes[i] > bullHigh && !double.IsNaN(effEmaMac) && !double.IsNaN(a14))
                {
                    bool trendOk = closes[i] > effEmaMac && htfBullish;
                    bool macdvOk = !double.IsNaN(curMv) && curMv <= 150.0;
                    bool subRes = macdvRising || sqzRising || recentFear || recentBullDiv;
                    int sc = 1 + (bullHasVol ? 1 : 0) + (isConfirmVolOk ? 1 : 0) + ((subRes && trendOk) ? 1 : 0);
                    if (trendOk && macdvOk && subRes && sc >= 3)
                    {
                        aLongRaw = true;
                        aSlLong = bullLow - a14 * 0.5;
                    }
                    bullActive = false;
                }

                if (double.IsNaN(effEmaMac) || double.IsNaN(a14) || double.IsNaN(curMv) || double.IsNaN(curSig))
                {
                    BarEvent evSkip = new BarEvent();
                    evSkip.Index = i;
                    evSkip.Atr = a14;
                    events.Add(evSkip);
                    continue;
                }

                bool revUp = revUpArr[i];
                bool rTrendLongRaw = revUp && closes[i] > effEmaMac && curMv <= 150.0 && (macdvRising || sqzRising || recentFear || recentBullDiv);
                bool rCtrLongRaw = revUp && closes[i] <= effEmaMac && (recentFear || (!double.IsNaN(mvMin8[i]) && mvMin8[i] <= -80.0) || recentBullDiv) && (macdvRising || sqzRising) && closes[i] > bars[i].O;

                bool isLhDown = !double.IsNaN(sh0) && !double.IsNaN(sh1) && sh0 < sh1 && closes[i] < sh0;
                bool ema50Ok3 = i >= 3 && !double.IsNaN(ema50[i]) && !double.IsNaN(ema50[i - 3]);
                bool ema50Ok5 = i >= 5 && !double.IsNaN(ema50[i]) && !double.IsNaN(ema50[i - 5]);

                bool t1GateL = true;
                if (cfg.GateMode == "v3C1")
                {
                    t1GateL = (!ema50Ok3 || closes[i] > ema50[i] || ema50[i] >= ema50[i - 3]) && !isLhDown;
                }
                else if (cfg.GateMode == "v3C3")
                {
                    t1GateL = (!ema50Ok5 || ema50[i] >= ema50[i - 5]) && curMv > -20.0 && !(recentBearDiv15 && curMv < curSig);
                }
                else if (cfg.GateMode == "v3C6")
                {
                    t1GateL = !((recentBearDiv15 && curMv < curSig) || (isLhDown && curMv < 0.0));
                }

                bool idxAllowsT1 = true;
                if (cfg.IdxFilterMode != "none")
                {
                    idxAllowsT1 = idxBullishOk && idxGateOk;
                }

                bool aLongPass = aLongRaw && t1GateL && (cfg.IdxFilterMode == "none" || idxAllowsT1);
                bool rTrendLongPass = rTrendLongRaw && t1GateL && (cfg.IdxFilterMode == "none" || idxAllowsT1);

                bool forceDowngradeIdx = (cfg.IdxFilterMode == "downgrade") && !idxAllowsT1;
                bool aLongBlk = aLongRaw && (!t1GateL || !idxAllowsT1);
                bool rTrendLongBlk = rTrendLongRaw && (!t1GateL || !idxAllowsT1);

                bool sqzReleaseUp = hadSqzOn && ((sqzOff[i] && sqzVal[i] > 0.0 && sqzRising) || (sqzVal[i] > 0.0 && sqzVal[i - 1] <= 0.0));
                bool bLongCond = closes[i] > effEmaV1 && closes[i] > effEmaV2 && closes[i] > effEmaMac && htfBullish &&
                    sqzReleaseUp && curMv >= 15.0 && curMv <= 135.0 && curMv > curSig && macdvRising &&
                    !double.IsNaN(prevHighLb[i - 1]) && !double.IsNaN(boxHighB[i - 1]) &&
                    closes[i] > PineHighestSlice(highs, i - 10, i - 1) && (!hasVol || vols[i] > volMa[i] * 1.05);

                bool cLongCond = closes[i] < effEmaMac && recentFear && !double.IsNaN(mvMin8[i]) && mvMin8[i] <= -120.0 &&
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

                SignalInfo longSig = null;
                if (sigArL || sigAL || sigBrL || sigBL || sigRtL || sigRcL || sigCL)
                {
                    string tier = (sigArL || sigAL || sigRtL) ? "T1" : (sigBrL || sigBL) ? "T2" : "T3";
                    string name = sigArL ? "A+R" : sigAL ? "A" : sigBrL ? "B+R" : sigBL ? "B" : sigRtL ? "R顺" : sigRcL ? "R逆" : "C";
                    double sl = (sigArL || sigAL) ? aSlLong : (sigBrL || sigBL) ? (boxLowB[i] - a14 * 0.3) : (sigRtL || sigRcL) ? ((!double.IsNaN(revUpLo[i]) ? revUpLo[i] : low5Arr[i]) - a14 * 0.4) : (low5Arr[i] - a14 * 0.3);
                    double risk = Math.Max(closes[i] - sl, a14 * 0.5);
                    double maxT3 = closes[i] + Math.Min(risk * 1.8, a14 * 4.0);
                    double tp1 = tier == "T3" ? (!double.IsNaN(emaV1[i]) && emaV1[i] > closes[i] ? Math.Min(emaV1[i], maxT3) : maxT3) : (closes[i] + risk * 1.8);

                    double slPct = (closes[i] - sl) / closes[i];
                    if (cfg.MaxSlPct > 0.0 && slPct > cfg.MaxSlPct && tier != "T3")
                    {
                        if (cfg.AntiChaseDowngrade)
                        {
                            tier = "T3";
                            name = name + "宽SL降";
                            tp1 = !double.IsNaN(emaV1[i]) && emaV1[i] > closes[i] ? Math.Min(emaV1[i], maxT3) : maxT3;
                            SignalInfo si = new SignalInfo();
                            si.Dir = 1; si.Tier = tier; si.Name = name; si.Sl = sl; si.Tp1 = tp1; si.SigClose = closes[i];
                            longSig = si;
                            lastLongBar = i;
                        }
                        else
                        {
                            // Skip/Block chase
                            longSig = null;
                        }
                    }
                    else
                    {
                        SignalInfo si = new SignalInfo();
                        si.Dir = 1; si.Tier = tier; si.Name = name; si.Sl = sl; si.Tp1 = tp1; si.SigClose = closes[i];
                        longSig = si;
                        lastLongBar = i;
                    }
                }
                else if (canLong && (aLongBlk || rTrendLongBlk))
                {
                    bool doDg = cfg.DowngradeMode || (t1GateL && forceDowngradeIdx);
                    if (doDg)
                    {
                        double sl = aLongBlk ? aSlLong : ((!double.IsNaN(revUpLo[i]) ? revUpLo[i] : low5Arr[i]) - a14 * 0.4);
                        double slPct = (closes[i] - sl) / closes[i];
                        if (cfg.MaxSlPct > 0.0 && slPct > cfg.MaxSlPct && !cfg.AntiChaseDowngrade)
                        {
                            longSig = null;
                        }
                        else
                        {
                            double risk = Math.Max(closes[i] - sl, a14 * 0.5);
                            double maxT3 = closes[i] + Math.Min(risk * 1.8, a14 * 4.0);
                            double tp1 = !double.IsNaN(emaV1[i]) && emaV1[i] > closes[i] ? Math.Min(emaV1[i], maxT3) : maxT3;
                            SignalInfo si = new SignalInfo();
                            si.Dir = 1; si.Tier = "T3"; si.Name = aLongBlk ? "A降" : "R降"; si.Sl = sl; si.Tp1 = tp1; si.SigClose = closes[i];
                            longSig = si;
                            lastLongBar = i;
                        }
                    }
                }

                BarEvent ev = new BarEvent();
                ev.Index = i;
                ev.LongSig = longSig;
                ev.WarnOb = warnOb;
                ev.Atr = a14;
                events.Add(ev);
            }
            return events;
        }

        private static bool IsLimitUpLocked(Bar b, Bar prev)
        {
            return b.O >= prev.C * 1.195 && Math.Abs(b.O - b.H) < 1e-6 && Math.Abs(b.O - b.L) < 1e-6;
        }

        private static bool IsLimitDownLocked(Bar b, Bar prev)
        {
            return b.O <= prev.C * 0.805 && Math.Abs(b.O - b.H) < 1e-6 && Math.Abs(b.O - b.L) < 1e-6;
        }

        public static SimResult SimulateAShare(Bar[] bars, List<BarEvent> events, string sym, string plate, long startTs, double buyCost, double sellCost)
        {
            double initEq = 10000.0;
            double equity = initEq;
            double peakEq = initEq;
            double maxDd = 0.0;
            Position pos = null;
            bool pendingWarnExit = false;
            SimResult res = new SimResult();

            for (int i = 0; i < bars.Length - 1; i++)
            {
                Bar b = bars[i];
                BarEvent ev = events[i];

                // Exit handling (Strict T+1: only when i > pos.EntryBar)
                if (pos != null && i > pos.EntryBar)
                {
                    bool limitDn = IsLimitDownLocked(b, bars[i - 1]);
                    if (!limitDn)
                    {
                        if (pendingWarnExit)
                        {
                            ClosePortion(ref pos, ref equity, res.Trades, sym, plate, bars[i].O, "TP Warn", b.OpenMs, sellCost, pos.RemFrac);
                            pendingWarnExit = false;
                        }
                        else if (b.O <= pos.CurStop)
                        {
                            ClosePortion(ref pos, ref equity, res.Trades, sym, plate, b.O, pos.Tp1Hit ? "Trail/BE Gap" : "SL Gap", b.OpenMs, sellCost, pos.RemFrac);
                        }
                        else if (b.L <= pos.CurStop)
                        {
                            ClosePortion(ref pos, ref equity, res.Trades, sym, plate, pos.CurStop, pos.Tp1Hit ? "Trail/BE" : "SL", b.OpenMs, sellCost, pos.RemFrac);
                        }
                        else
                        {
                            if (!pos.Tp1Hit && b.H >= pos.Tp1)
                            {
                                ClosePortion(ref pos, ref equity, res.Trades, sym, plate, pos.Tp1, "TP1(50%)", b.OpenMs, sellCost, 0.5);
                                if (pos != null)
                                {
                                    pos.Tp1Hit = true;
                                    pos.CurStop = Math.Max(pos.CurStop, pos.Entry);
                                    pos.PeakClose = b.C;
                                }
                            }
                            if (pos != null && pos.Tp1Hit && !double.IsNaN(ev.Atr))
                            {
                                pos.PeakClose = Math.Max(pos.PeakClose, b.C);
                                pos.CurStop = Math.Max(pos.CurStop, Math.Max(pos.Entry, pos.PeakClose - 2.0 * ev.Atr));
                                if (ev.WarnOb)
                                {
                                    pendingWarnExit = true;
                                }
                            }
                        }
                    }
                }
                else if (pos != null && i == pos.EntryBar && pos.Tp1Hit == false)
                {
                    // On entry day i == pos.EntryBar, T+1 forbids selling; track peakClose only? No, wait until T+1.
                }

                double mtm = equity;
                if (pos != null)
                {
                    mtm += (b.C - pos.Entry) * (pos.Qty * pos.RemFrac);
                }
                if (mtm > peakEq) peakEq = mtm;
                double dd = peakEq > 0.0 ? (peakEq - mtm) / peakEq : 0.0;
                if (dd > maxDd) maxDd = dd;

                if (b.OpenMs < startTs) continue;

                if (pos == null && ev.LongSig != null)
                {
                    Bar nextBar = bars[i + 1];
                    if (!IsLimitUpLocked(nextBar, b))
                    {
                        double entry = nextBar.O;
                        double stopDist = entry - ev.LongSig.Sl;
                        if (stopDist > 0.0 && !double.IsNaN(ev.LongSig.Tp1))
                        {
                            double riskPct = ev.LongSig.Tier == "T1" ? 0.015 : ev.LongSig.Tier == "T2" ? 0.012 : 0.006;
                            double riskDollar = equity * riskPct;
                            double maxCashQty = (equity * 0.999) / (entry * (1.0 + buyCost));
                            double qty = Math.Min(riskDollar / stopDist, maxCashQty);
                            if (qty > 0.0)
                            {
                                double fee = entry * qty * buyCost;
                                equity -= fee;
                                pos = new Position();
                                pos.Tier = ev.LongSig.Tier;
                                pos.Name = ev.LongSig.Name;
                                pos.EntryBar = i + 1;
                                pos.EntryTs = nextBar.OpenMs;
                                pos.Entry = entry;
                                pos.Qty = qty;
                                pos.RemFrac = 1.0;
                                pos.CurStop = ev.LongSig.Sl;
                                pos.Tp1 = ev.LongSig.Tp1;
                                pos.Tp1Hit = false;
                                pos.PeakClose = entry;
                                pos.RiskDollar = riskDollar;
                                pos.RealizedPnl = -fee;
                                pendingWarnExit = false;
                            }
                        }
                    }
                }
            }

            if (pos != null)
            {
                Bar lastB = bars[bars.Length - 1];
                ClosePortion(ref pos, ref equity, res.Trades, sym, plate, lastB.C, "EOD", lastB.OpenMs, sellCost, pos.RemFrac);
            }

            res.FinalEquity = equity;
            res.RetPct = ((equity - initEq) / initEq) * 100.0;
            res.MaxDdPct = maxDd * 100.0;
            return res;
        }

        private static void ClosePortion(ref Position pos, ref double equity, List<TradeRecord> trades, string sym, string plate, double exitPx, string reason, long exitTs, double sellCost, double frac)
        {
            double qty = pos.Qty * frac;
            double rawPnl = (exitPx - pos.Entry) * qty;
            double fee = exitPx * qty * sellCost;
            double net = rawPnl - fee;
            equity += net;
            pos.RealizedPnl += net;
            pos.RemFrac -= frac;
            if (pos.RemFrac <= 1e-6)
            {
                TradeRecord tr = new TradeRecord();
                tr.Sym = sym;
                tr.Plate = plate;
                tr.Tier = pos.Tier;
                tr.Name = pos.Name;
                tr.EntryTs = pos.EntryTs;
                tr.ExitTs = exitTs;
                tr.Entry = pos.Entry;
                tr.Exit = exitPx;
                tr.Pnl = pos.RealizedPnl;
                tr.RMult = pos.RiskDollar > 0.0 ? pos.RealizedPnl / pos.RiskDollar : 0.0;
                tr.Reason = reason;
                trades.Add(tr);
                pos = null;
            }
        }

        public static SummaryStats Summarize(List<TradeRecord> trades)
        {
            SummaryStats s = new SummaryStats();
            s.N = trades.Count;
            if (s.N == 0) return s;
            int wins = 0; double grossWin = 0.0; double grossLoss = 0.0; double sumR = 0.0; double netPnl = 0.0;
            for (int i = 0; i < trades.Count; i++)
            {
                TradeRecord t = trades[i];
                if (t.Pnl > 0.0) { wins++; grossWin += t.Pnl; }
                else { grossLoss += Math.Abs(t.Pnl); }
                sumR += t.RMult;
                netPnl += t.Pnl;
            }
            s.WinRate = (wins * 100.0) / s.N;
            s.Pf = grossLoss > 0.0 ? (grossWin / grossLoss) : (grossWin > 0.0 ? 99.0 : 0.0);
            s.AvgR = sumR / s.N;
            s.NetPnl = netPnl;
            return s;
        }

        public static string RunSuite(string dataDir, string outJsonPath)
        {
            CultureInfo inv = CultureInfo.InvariantCulture;
            SymbolMeta[] syms = new SymbolMeta[]
            {
                new SymbolMeta { Code = "588000", Name = "科创50ETF", Plate = "STAR",    BenchmarkCode = "588000" },
                new SymbolMeta { Code = "159915", Name = "创业板ETF", Plate = "CHINEXT", BenchmarkCode = "159915" },
                new SymbolMeta { Code = "688981", Name = "中芯国际",  Plate = "STAR",    BenchmarkCode = "588000" },
                new SymbolMeta { Code = "688041", Name = "海光信息",  Plate = "STAR",    BenchmarkCode = "588000" },
                new SymbolMeta { Code = "688256", Name = "寒武纪",    Plate = "STAR",    BenchmarkCode = "588000" },
                new SymbolMeta { Code = "688012", Name = "中微公司",  Plate = "STAR",    BenchmarkCode = "588000" },
                new SymbolMeta { Code = "688111", Name = "金山办公",  Plate = "STAR",    BenchmarkCode = "588000" },
                new SymbolMeta { Code = "300750", Name = "宁德时代",  Plate = "CHINEXT", BenchmarkCode = "159915" },
                new SymbolMeta { Code = "300308", Name = "中际旭创",  Plate = "CHINEXT", BenchmarkCode = "159915" },
                new SymbolMeta { Code = "300059", Name = "东方财富",  Plate = "CHINEXT", BenchmarkCode = "159915" },
                new SymbolMeta { Code = "300274", Name = "阳光电源",  Plate = "CHINEXT", BenchmarkCode = "159915" },
                new SymbolMeta { Code = "300502", Name = "新易盛",    Plate = "CHINEXT", BenchmarkCode = "159915" }
            };

            Dictionary<string, Bar[]> barMap = new Dictionary<string, Bar[]>();
            for (int i = 0; i < syms.Length; i++)
            {
                barMap[syms[i].Code] = LoadCsv(Path.Combine(dataDir, "cn_" + syms[i].Code + "_1d.csv"));
            }

            List<VariantConfig> variants = new List<VariantConfig>();
            variants.Add(new VariantConfig { Id = "v2", GateMode = "none" });
            variants.Add(new VariantConfig { Id = "v3C6", GateMode = "v3C6", DowngradeMode = false });
            variants.Add(new VariantConfig { Id = "v3C6_DG", GateMode = "v3C6", DowngradeMode = true });
            variants.Add(new VariantConfig { Id = "v3C1", GateMode = "v3C1", DowngradeMode = false });
            variants.Add(new VariantConfig { Id = "v3C1_DG", GateMode = "v3C1", DowngradeMode = true });
            variants.Add(new VariantConfig { Id = "v3C3", GateMode = "v3C3", DowngradeMode = false });
            variants.Add(new VariantConfig { Id = "v3C3_DG", GateMode = "v3C3", DowngradeMode = true });

            variants.Add(new VariantConfig { Id = "A_Vol14", GateMode = "v3C6", DowngradeMode = false, AnchorVol = 1.4 });
            variants.Add(new VariantConfig { Id = "A_Vol14_DG", GateMode = "v3C6", DowngradeMode = true, AnchorVol = 1.4 });
            variants.Add(new VariantConfig { Id = "A_Chase12", GateMode = "v3C6", DowngradeMode = false, MaxSlPct = 0.12, AntiChaseDowngrade = false });
            variants.Add(new VariantConfig { Id = "A_Chase12_DG", GateMode = "v3C6", DowngradeMode = true, MaxSlPct = 0.12, AntiChaseDowngrade = true });
            variants.Add(new VariantConfig { Id = "A_Ema120", GateMode = "v3C6", DowngradeMode = false, EmaV1 = 60, EmaV2 = 120, EmaMacLen = 120 });
            variants.Add(new VariantConfig { Id = "A_Ema120_DG", GateMode = "v3C6", DowngradeMode = true, EmaV1 = 60, EmaV2 = 120, EmaMacLen = 120 });
            variants.Add(new VariantConfig { Id = "A_IdxBlk", GateMode = "v3C6", DowngradeMode = false, IdxFilterMode = "block" });
            variants.Add(new VariantConfig { Id = "A_IdxDG", GateMode = "v3C6", DowngradeMode = true, IdxFilterMode = "downgrade" });
            variants.Add(new VariantConfig { Id = "A_Ema120_Vol14", GateMode = "v3C6", DowngradeMode = false, EmaV1 = 60, EmaV2 = 120, EmaMacLen = 120, AnchorVol = 1.4 });
            variants.Add(new VariantConfig { Id = "A_Ema120_Vol14_DG", GateMode = "v3C6", DowngradeMode = true, EmaV1 = 60, EmaV2 = 120, EmaMacLen = 120, AnchorVol = 1.4 });
            variants.Add(new VariantConfig { Id = "A_Ema120_IdxDG", GateMode = "v3C6", DowngradeMode = true, EmaV1 = 60, EmaV2 = 120, EmaMacLen = 120, IdxFilterMode = "downgrade" });
            variants.Add(new VariantConfig { Id = "A_Opt_Blk", GateMode = "v3C6", DowngradeMode = false, EmaV1 = 60, EmaV2 = 120, EmaMacLen = 120, AnchorVol = 1.4, MaxSlPct = 0.12, AntiChaseDowngrade = false, IdxFilterMode = "block" });
            variants.Add(new VariantConfig { Id = "A_Opt_DG", GateMode = "v3C6", DowngradeMode = true, EmaV1 = 60, EmaV2 = 120, EmaMacLen = 120, AnchorVol = 1.4, MaxSlPct = 0.12, AntiChaseDowngrade = true, IdxFilterMode = "downgrade" });
            variants.Add(new VariantConfig { Id = "A_V3C1_Ema120_DG", GateMode = "v3C1", DowngradeMode = true, EmaV1 = 60, EmaV2 = 120, EmaMacLen = 120 });
            variants.Add(new VariantConfig { Id = "A_Chase12_IdxBlk", GateMode = "v3C6", DowngradeMode = false, MaxSlPct = 0.12, AntiChaseDowngrade = false, IdxFilterMode = "block" });
            variants.Add(new VariantConfig { Id = "A_Chase12_IdxDG", GateMode = "v3C6", DowngradeMode = true, MaxSlPct = 0.12, AntiChaseDowngrade = true, IdxFilterMode = "downgrade" });
            variants.Add(new VariantConfig { Id = "A_Chase12B_IdxDG", GateMode = "v3C6", DowngradeMode = true, MaxSlPct = 0.12, AntiChaseDowngrade = false, IdxFilterMode = "downgrade" });
            variants.Add(new VariantConfig { Id = "A_Vol14_Chase12", GateMode = "v3C6", DowngradeMode = false, AnchorVol = 1.4, MaxSlPct = 0.12, AntiChaseDowngrade = false });
            variants.Add(new VariantConfig { Id = "A_Vol14_Chase12_DG", GateMode = "v3C6", DowngradeMode = true, AnchorVol = 1.4, MaxSlPct = 0.12, AntiChaseDowngrade = true });
            variants.Add(new VariantConfig { Id = "A_V14_C12_IdxDG", GateMode = "v3C6", DowngradeMode = true, AnchorVol = 1.4, MaxSlPct = 0.12, AntiChaseDowngrade = true, IdxFilterMode = "downgrade" });
            variants.Add(new VariantConfig { Id = "A_V14_C12_IdxBlk", GateMode = "v3C6", DowngradeMode = false, AnchorVol = 1.4, MaxSlPct = 0.12, AntiChaseDowngrade = false, IdxFilterMode = "block" });
            variants.Add(new VariantConfig { Id = "A_Chase10_DG", GateMode = "v3C6", DowngradeMode = true, MaxSlPct = 0.10, AntiChaseDowngrade = true });
            variants.Add(new VariantConfig { Id = "SOP_A_v1", GateMode = "v3C6", DowngradeMode = true, AnchorVol = 1.4, MaxSlPct = 0.12, AntiChaseDowngrade = true });

            int[] windows = new int[] { 245, 490 };
            string[] winNames = new string[] { "1Y", "2Y" };

            StringBuilder consoleOut = new StringBuilder();
            StringBuilder json = new StringBuilder();
            json.AppendLine("{");
            json.AppendLine("  \"windows\": {");

            double buyCost = 0.0008;
            double sellCost = 0.0013;

            for (int w = 0; w < windows.Length; w++)
            {
                int lookBars = windows[w];
                string wName = winNames[w];
                consoleOut.AppendLine(string.Format(inv, "\n==================== A-SHARE STAR+CHINEXT ({0}, last {1} trading bars, T+1 Long-Only) ====================", wName, lookBars));
                json.AppendLine(string.Format(inv, "    \"{0}\": {{", wName));

                for (int vi = 0; vi < variants.Count; vi++)
                {
                    VariantConfig cfg = variants[vi];
                    PlateRegime starReg = ComputePlateRegime(barMap["588000"], cfg.EmaMacLen);
                    PlateRegime chiReg = ComputePlateRegime(barMap["159915"], cfg.EmaMacLen);

                    List<TradeRecord> allTrades = new List<TradeRecord>();
                    List<TradeRecord> starTrades = new List<TradeRecord>();
                    List<TradeRecord> chiTrades = new List<TradeRecord>();
                    double eqSum = 0.0, starEqSum = 0.0, chiEqSum = 0.0;
                    double ddSum = 0.0, worstDd = 0.0, starWorstDd = 0.0, chiWorstDd = 0.0;
                    int starCount = 0, chiCount = 0;

                    StringBuilder symJson = new StringBuilder();
                    symJson.Append("{");
                    string dateRange = "";

                    for (int si = 0; si < syms.Length; si++)
                    {
                        SymbolMeta sm = syms[si];
                        Bar[] bars = barMap[sm.Code];
                        int startIdx = Math.Max(0, bars.Length - lookBars);
                        long startTs = bars[startIdx].OpenMs;
                        if (si == 0)
                        {
                            string d1 = DateTimeOffset.FromUnixTimeMilliseconds(startTs).ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd", inv);
                            string d2 = DateTimeOffset.FromUnixTimeMilliseconds(bars[bars.Length - 1].OpenMs).ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd", inv);
                            dateRange = d1 + " ~ " + d2;
                        }

                        Bar[] idxBars = sm.BenchmarkCode == "588000" ? barMap["588000"] : barMap["159915"];
                        PlateRegime idxReg = sm.BenchmarkCode == "588000" ? starReg : chiReg;
                        List<BarEvent> evs = GenerateSignals(bars, idxBars, idxReg, cfg);
                        SimResult sim = SimulateAShare(bars, evs, sm.Code, sm.Plate, startTs, buyCost, sellCost);

                        allTrades.AddRange(sim.Trades);
                        eqSum += sim.FinalEquity;
                        ddSum += sim.MaxDdPct;
                        if (sim.MaxDdPct > worstDd) worstDd = sim.MaxDdPct;

                        if (sm.Plate == "STAR")
                        {
                            starTrades.AddRange(sim.Trades);
                            starEqSum += sim.FinalEquity;
                            starCount++;
                            if (sim.MaxDdPct > starWorstDd) starWorstDd = sim.MaxDdPct;
                        }
                        else
                        {
                            chiTrades.AddRange(sim.Trades);
                            chiEqSum += sim.FinalEquity;
                            chiCount++;
                            if (sim.MaxDdPct > chiWorstDd) chiWorstDd = sim.MaxDdPct;
                        }

                        SummaryStats ss = Summarize(sim.Trades);
                        if (si > 0) symJson.Append(", ");
                        symJson.Append(string.Format(inv, "\"{0}\": {{\"name\": \"{1}\", \"plate\": \"{2}\", \"retPct\": {3:F2}, \"maxDdPct\": {4:F2}, \"n\": {5}, \"wr\": {6:F1}, \"pf\": {7:F2}, \"avgR\": {8:F3} }}",
                            sm.Code, sm.Name, sm.Plate, sim.RetPct, sim.MaxDdPct, ss.N, ss.WinRate, ss.Pf, ss.AvgR));
                    }
                    symJson.Append("}");

                    double portRet = ((eqSum - syms.Length * 10000.0) / (syms.Length * 10000.0)) * 100.0;
                    double avgDd = ddSum / syms.Length;
                    double starRet = ((starEqSum - starCount * 10000.0) / (starCount * 10000.0)) * 100.0;
                    double chiRet = ((chiEqSum - chiCount * 10000.0) / (chiCount * 10000.0)) * 100.0;

                    SummaryStats agg = Summarize(allTrades);
                    SummaryStats sAgg = Summarize(starTrades);
                    SummaryStats cAgg = Summarize(chiTrades);

                    consoleOut.AppendLine(string.Format(inv,
                        "{0,-18} | Port={1,6:F2}% | AvgDD={2,5:F2}% | WstDD={3,5:F2}% | n={4,3} WR={5,5:F1}% PF={6,4:F2} AvgR={7,6:F3} | STAR({8,6:F2}% PF={9,4:F2}) | CHI({10,6:F2}% PF={11,4:F2})",
                        cfg.Id, portRet, avgDd, worstDd, agg.N, agg.WinRate, agg.Pf, agg.AvgR, starRet, sAgg.Pf, chiRet, cAgg.Pf));

                    string comma = (vi < variants.Count - 1) ? "," : "";
                    json.AppendLine(string.Format(inv,
                        "      \"{0}\": {{\"range\": \"{1}\", \"portRet\": {2:F2}, \"avgDd\": {3:F2}, \"worstDd\": {4:F2}, \"n\": {5}, \"wr\": {6:F1}, \"pf\": {7:F2}, \"avgR\": {8:F3}, \"starRet\": {9:F2}, \"starPf\": {10:F2}, \"starWstDd\": {11:F2}, \"chiRet\": {12:F2}, \"chiPf\": {13:F2}, \"chiWstDd\": {14:F2}, \"perSym\": {15}}}{16}",
                        cfg.Id, dateRange, portRet, avgDd, worstDd, agg.N, agg.WinRate, agg.Pf, agg.AvgR, starRet, sAgg.Pf, starWorstDd, chiRet, cAgg.Pf, chiWorstDd, symJson.ToString(), comma));
                }
                string wComma = (w < windows.Length - 1) ? "," : "";
                json.AppendLine("    }" + wComma);
            }

            json.AppendLine("  }");
            json.AppendLine("}");
            File.WriteAllText(outJsonPath, json.ToString(), new UTF8Encoding(false));
            return consoleOut.ToString();
        }
    }
}
'@

Add-Type -TypeDefinition $CSharpCode -Language CSharp
$OutJson = Join-Path $BaseDir 'results_ashare.json'
$ReportText = [SopAShareBacktest.Engine]::RunSuite($DataDir, $OutJson)
Write-Output $ReportText
