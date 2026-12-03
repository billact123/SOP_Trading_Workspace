$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$dataRoot = Join-Path $PSScriptRoot 'data'
$metaPath = Join-Path $dataRoot 'us_v2_expand\meta_37.json'
$outJson  = Join-Path $PSScriptRoot 'results_verify_us_v2_pine.json'

$csCode = @'
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;

public class Bar {
    public long OpenTime;
    public long CloseTime;
    public string DateStr;
    public int Year;
    public double Open;
    public double High;
    public double Low;
    public double Close;
    public double Volume;
}

public class TradeRec {
    public string Symbol;
    public string Cat;
    public string Eng;
    public int SigIdx;
    public int EntryIdx;
    public int ExitIdx;
    public string EntryDate;
    public string ExitDate;
    public int EntryYear;
    public int ExitYear;
    public double EntryPrice;
    public double ExitPrice;
    public double InitialSl;
    public double RiskDist;
    public double HoldDays;
    public double NetR;
    public double SpotR;
    public string ExitReason;
    public bool IsOos;
}

public class VerifyUsV2 {
    public static int LookaheadViolations = 0;

    static List<Bar> LoadCsv(string path) {
        var list = new List<Bar>();
        var lines = File.ReadAllLines(path);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++) {
            var line = lines[i].Trim();
            if (line.Length == 0) continue;
            var p = line.Split(',');
            if (p.Length < 7) continue;
            long ot = long.Parse(p[0], CultureInfo.InvariantCulture);
            long ct = long.Parse(p[1], CultureInfo.InvariantCulture);
            var dt = epoch.AddMilliseconds(ot);
            list.Add(new Bar {
                OpenTime = ot,
                CloseTime = ct,
                DateStr = dt.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture),
                Year = dt.Year,
                Open = double.Parse(p[2], CultureInfo.InvariantCulture),
                High = double.Parse(p[3], CultureInfo.InvariantCulture),
                Low = double.Parse(p[4], CultureInfo.InvariantCulture),
                Close = double.Parse(p[5], CultureInfo.InvariantCulture),
                Volume = double.Parse(p[6], CultureInfo.InvariantCulture)
            });
        }
        return list;
    }

    static double[] CalcSma(double[] src, int len) {
        int n = src.Length;
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        double sum = 0;
        for (int i = 0; i < n; i++) {
            sum += src[i];
            if (i >= len) sum -= src[i - len];
            if (i >= len - 1) res[i] = sum / len;
        }
        return res;
    }

    static double[] CalcEma(double[] src, int len) {
        int n = src.Length;
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        if (n < len) return res;
        double sum = 0;
        for (int i = 0; i < len; i++) sum += src[i];
        double prev = sum / len;
        res[len - 1] = prev;
        double alpha = 2.0 / (len + 1.0);
        for (int i = len; i < n; i++) {
            prev = alpha * src[i] + (1.0 - alpha) * prev;
            res[i] = prev;
        }
        return res;
    }

    static double[] CalcAtr(List<Bar> bars, int len) {
        int n = bars.Count;
        var tr = new double[n];
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        if (n == 0) return res;
        tr[0] = bars[0].High - bars[0].Low;
        for (int i = 1; i < n; i++) {
            double hl = bars[i].High - bars[i].Low;
            double hc = Math.Abs(bars[i].High - bars[i - 1].Close);
            double lc = Math.Abs(bars[i].Low - bars[i - 1].Close);
            tr[i] = Math.Max(hl, Math.Max(hc, lc));
        }
        if (n < len) return res;
        double sum = 0;
        for (int i = 0; i < len; i++) sum += tr[i];
        double rma = sum / len;
        res[len - 1] = rma;
        for (int i = len; i < n; i++) {
            rma = (rma * (len - 1) + tr[i]) / len;
            res[i] = rma;
        }
        return res;
    }

    static double[] CalcRsi(double[] src, int len) {
        int n = src.Length;
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        if (n <= len) return res;
        double avgGain = 0, avgLoss = 0;
        for (int i = 1; i <= len; i++) {
            double chg = src[i] - src[i - 1];
            if (chg > 0) avgGain += chg;
            else avgLoss += -chg;
        }
        avgGain /= len;
        avgLoss /= len;
        res[len] = avgLoss == 0 ? 100.0 : (avgGain == 0 ? 0.0 : 100.0 - 100.0 / (1.0 + avgGain / avgLoss));
        for (int i = len + 1; i < n; i++) {
            double chg = src[i] - src[i - 1];
            double g = chg > 0 ? chg : 0.0;
            double l = chg < 0 ? -chg : 0.0;
            avgGain = (avgGain * (len - 1) + g) / len;
            avgLoss = (avgLoss * (len - 1) + l) / len;
            res[i] = avgLoss == 0 ? 100.0 : (avgGain == 0 ? 0.0 : 100.0 - 100.0 / (1.0 + avgGain / avgLoss));
        }
        return res;
    }

    static double[] CalcHighestPrev(double[] high, int len) {
        int n = high.Length;
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        for (int i = len; i < n; i++) {
            double mx = double.MinValue;
            for (int j = i - len; j < i; j++) {
                if (high[j] > mx) mx = high[j];
            }
            res[i] = mx;
        }
        return res;
    }

    static Dictionary<string, double> BuildDateSeries(List<Bar> bars, double[] vals) {
        var d = new Dictionary<string, double>();
        for (int i = 0; i < bars.Count; i++) {
            d[bars[i].DateStr] = vals[i];
        }
        return d;
    }

    static double[] AlignSeries(List<Bar> target, List<Bar> srcBars, double[] srcVals) {
        int n = target.Count;
        var res = new double[n];
        for (int i = 0; i < n; i++) res[i] = double.NaN;
        int j = -1;
        for (int i = 0; i < n; i++) {
            string dt = target[i].DateStr;
            while (j + 1 < srcBars.Count && string.CompareOrdinal(srcBars[j + 1].DateStr, dt) <= 0) {
                j++;
            }
            if (j >= 0) res[i] = srcVals[j];
        }
        return res;
    }

    static double NormCdf(double x) {
        // Abramowitz & Stegun 7.1.26
        double sign = x < 0 ? -1.0 : 1.0;
        double ax = Math.Abs(x) / Math.Sqrt(2.0);
        double t = 1.0 / (1.0 + 0.3275911 * ax);
        double y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.Exp(-ax * ax);
        return 0.5 * (1.0 + sign * y);
    }

    static Dictionary<string, object> SummarizeTrades(List<TradeRec> trades, bool useSpot) {
        var m = new Dictionary<string, object>();
        int n = trades.Count;
        m["trades"] = n;
        int nA = 0, nB = 0, nC = 0;
        int wins = 0;
        double sumPos = 0, sumNeg = 0, sumR = 0;
        int isN = 0, oosN = 0;
        double isPos = 0, isNeg = 0, isSumR = 0;
        double oosPos = 0, oosNeg = 0, oosSumR = 0;
        double eq = 10000.0, peakEq = 10000.0, maxDd = 0.0;
        int curLoss = 0, maxConsecLoss = 0;
        double sumHold = 0;
        var rList = new List<double>();
        var yearlyR = new Dictionary<string, double>();

        var ordered = trades.OrderBy(t => t.ExitIdx).ThenBy(t => t.EntryIdx).ToList();
        foreach (var t in ordered) {
            double r = useSpot ? t.SpotR : t.NetR;
            rList.Add(r);
            if (t.Eng == "A") nA++;
            else if (t.Eng == "B") nB++;
            else if (t.Eng == "C") nC++;

            sumR += r;
            sumHold += t.HoldDays;
            if (r > 0) {
                wins++;
                sumPos += r;
                curLoss = 0;
            } else {
                sumNeg += -r;
                curLoss++;
                if (curLoss > maxConsecLoss) maxConsecLoss = curLoss;
            }

            if (t.IsOos) {
                oosN++;
                oosSumR += r;
                if (r > 0) oosPos += r; else oosNeg += -r;
            } else {
                isN++;
                isSumR += r;
                if (r > 0) isPos += r; else isNeg += -r;
            }

            eq = eq * (1.0 + 0.01 * r);
            if (eq > peakEq) peakEq = eq;
            double dd = (peakEq - eq) / peakEq * 100.0;
            if (dd > maxDd) maxDd = dd;

            string yk = t.EntryYear.ToString(CultureInfo.InvariantCulture);
            if (!yearlyR.ContainsKey(yk)) yearlyR[yk] = 0.0;
            yearlyR[yk] += r;
        }

        double wr = n > 0 ? (double)wins / n * 100.0 : 0.0;
        double pf = sumNeg > 0 ? sumPos / sumNeg : (sumPos > 0 ? 99.99 : 0.0);
        double expR = n > 0 ? sumR / n : 0.0;
        double isPf = isNeg > 0 ? isPos / isNeg : (isPos > 0 ? 99.99 : 0.0);
        double oosPf = oosNeg > 0 ? oosPos / oosNeg : (oosPos > 0 ? 99.99 : 0.0);

        double exTop2R = 0.0;
        if (rList.Count > 2) {
            var sortedR = rList.OrderByDescending(x => x).ToList();
            exTop2R = sumR - sortedR[0] - sortedR[1];
        } else {
            exTop2R = 0.0;
        }

        var yrRound = new Dictionary<string, double>();
        foreach (var kv in yearlyR.OrderBy(k => k.Key)) {
            yrRound[kv.Key] = Math.Round(kv.Value, 2);
        }

        m["tradesA"] = nA;
        m["tradesB"] = nB;
        m["tradesC"] = nC;
        m["wr"] = Math.Round(wr, 1);
        m["pf"] = Math.Round(pf, 2);
        m["expR"] = Math.Round(expR, 3);
        m["sumR"] = Math.Round(sumR, 2);
        m["exTop2R"] = Math.Round(exTop2R, 2);
        m["isTrades"] = isN;
        m["isPf"] = Math.Round(isPf, 2);
        m["isSumR"] = Math.Round(isSumR, 2);
        m["oosTrades"] = oosN;
        m["oosPf"] = Math.Round(oosPf, 2);
        m["oosSumR"] = Math.Round(oosSumR, 2);
        m["retPct"] = Math.Round((eq - 10000.0) / 100.0, 2);
        m["maxDdPct"] = Math.Round(maxDd, 2);
        m["maxConsecLoss"] = maxConsecLoss;
        m["avgHoldDays"] = n > 0 ? Math.Round(sumHold / n, 1) : 0.0;
        m["yearlyR"] = yrRound;
        return m;
    }

    static Dictionary<string, object> SummarizeSector(string name, List<TradeRec> trades, bool useSpot) {
        var m = SummarizeTrades(trades, useSpot);
        m["sector"] = name;
        // 5-day cluster-adjusted t-stat and one-sided p-value
        var clusters = new Dictionary<long, double>();
        foreach (var t in trades) {
            var dt = DateTime.ParseExact(t.EntryDate, "yyyy-MM-dd", CultureInfo.InvariantCulture);
            long bucket = (long)(dt - new DateTime(2016, 1, 1)).TotalDays / 5;
            if (!clusters.ContainsKey(bucket)) clusters[bucket] = 0.0;
            clusters[bucket] += (useSpot ? t.SpotR : t.NetR);
        }
        int k = clusters.Count;
        double tStat = 0.0, pVal = 1.0;
        if (k >= 3) {
            var vals = clusters.Values.ToList();
            double mean = vals.Average();
            double varSum = vals.Sum(v => (v - mean) * (v - mean));
            double sd = Math.Sqrt(varSum / (k - 1));
            if (sd > 1e-9) {
                tStat = mean / (sd / Math.Sqrt(k));
                pVal = 1.0 - NormCdf(tStat);
            }
        }
        m["clusters5d"] = k;
        m["tStat"] = Math.Round(tStat, 2);
        m["pVal"] = Math.Round(pVal, 4);
        return m;
    }

    static List<TradeRec> RunPineStateMachine(
        string symbol, string cat, List<Bar> bars,
        int[] regimeArr, double[] spyR63Arr,
        bool enableEngC, double feeRoundTrip, double annualFunding
    ) {
        int n = bars.Count;
        var close = bars.Select(b => b.Close).ToArray();
        var high  = bars.Select(b => b.High).ToArray();

        var sma5   = CalcSma(close, 5);
        var ema20  = CalcEma(close, 20);
        var ema50  = CalcEma(close, 50);
        var ema100 = CalcEma(close, 100);
        var ema200 = CalcEma(close, 200);
        var atr14  = CalcAtr(bars, 14);
        var rsi2   = CalcRsi(close, 2);
        var rsi7   = CalcRsi(close, 7);
        var hhPrev = CalcHighestPrev(high, 40);

        bool isEtfPos = (cat == "etf_pos");
        bool isInvEtf = (cat == "etf_inv");
        bool isGold   = (cat == "gold");

        bool engAOn = (!isEtfPos) && (!isInvEtf) && (!isGold);
        bool engBOn = isEtfPos;
        bool engCOn = enableEngC && (!isInvEtf) && (!isGold);

        var trades = new List<TradeRec>();

        bool hasPos = false;
        string posEng = "";
        int posSigIdx = -1;
        int posEb = -1;
        double posEntry = double.NaN;
        double posSl = double.NaN;
        double posInitSl = double.NaN;
        double posTp = double.NaN;
        double peakFav = double.NaN;
        bool pendExit = false;

        bool pendEntry = false;
        string pendEng = "";
        int pendSigIdx = -1;
        double pendSl = double.NaN;
        double pendAtr = double.NaN;
        int lastSig = -999;

        for (int i = 0; i < n; i++) {
            double o = bars[i].Open;
            double h = bars[i].High;
            double l = bars[i].Low;
            double c = bars[i].Close;

            // 1. Fill pending entry at bar open
            if (pendEntry) {
                double sd = o - pendSl;
                if (sd > 0 && sd <= 5.0 * pendAtr) {
                    hasPos = true;
                    posEng = pendEng;
                    posSigIdx = pendSigIdx;
                    posEb = i;
                    posEntry = o;
                    posSl = pendSl;
                    posInitSl = pendSl;
                    posTp = (pendEng == "B") ? (o + 2.5 * sd) : double.NaN;
                    peakFav = o;
                    pendExit = false;
                }
                pendEntry = false;
            }

            // 2. Manage open position (bar_index > pos_eb)
            if (hasPos && i > posEb) {
                bool closed = false;
                double exitPx = double.NaN;
                string reason = "";

                if (pendExit) {
                    closed = true;
                    exitPx = o;
                    reason = (o > posEntry) ? "均线落袋[C]" : "时间平仓[C]";
                    hasPos = false;
                    pendExit = false;
                } else if (posEng == "A") {
                    if (o <= posSl || l <= posSl) {
                        exitPx = (o <= posSl) ? o : posSl;
                        closed = true;
                        reason = (exitPx > posEntry) ? "追踪止盈[A]" : "突破止损[A]";
                        hasPos = false;
                    } else if (!double.IsNaN(atr14[i])) {
                        peakFav = Math.Max(peakFav, h);
                        double cnd = peakFav - 3.5 * atr14[i];
                        if (cnd > posSl) posSl = cnd;
                    }
                } else if (posEng == "B") {
                    if (o <= posSl || l <= posSl) {
                        exitPx = (o <= posSl) ? o : posSl;
                        closed = true;
                        reason = "回踩止损[B]";
                        hasPos = false;
                    } else if (!double.IsNaN(posTp) && (o >= posTp || h >= posTp)) {
                        exitPx = (o >= posTp) ? o : posTp;
                        closed = true;
                        reason = "回踩止盈[B]";
                        hasPos = false;
                    }
                } else if (posEng == "C") {
                    if (o <= posSl || l <= posSl) {
                        exitPx = (o <= posSl) ? o : posSl;
                        closed = true;
                        reason = "硬止损[C]";
                        hasPos = false;
                    } else if (c > sma5[i] || (i - posEb) >= 10) {
                        pendExit = true;
                    }
                }

                if (closed) {
                    if (posEb != posSigIdx + 1 || i <= posEb || Math.Abs(posEntry - bars[posEb].Open) > 1e-9) {
                        LookaheadViolations++;
                    }
                    double sd = posEntry - posInitSl;
                    double holdDays = (bars[i].OpenTime - bars[posEb].OpenTime) / 86400000.0;
                    if (holdDays < 1.0) holdDays = 1.0;
                    double grossR = (exitPx - posEntry) / sd;
                    double feeR = (feeRoundTrip * posEntry) / sd;
                    double fundR = (annualFunding * (holdDays / 365.0) * posEntry) / sd;
                    double spotR = grossR - feeR;
                    double netR  = grossR - feeR - fundR;

                    trades.Add(new TradeRec {
                        Symbol = symbol,
                        Cat = cat,
                        Eng = posEng,
                        SigIdx = posSigIdx,
                        EntryIdx = posEb,
                        ExitIdx = i,
                        EntryDate = bars[posEb].DateStr,
                        ExitDate = bars[i].DateStr,
                        EntryYear = bars[posEb].Year,
                        ExitYear = bars[i].Year,
                        EntryPrice = posEntry,
                        ExitPrice = exitPx,
                        InitialSl = posInitSl,
                        RiskDist = sd,
                        HoldDays = holdDays,
                        NetR = netR,
                        SpotR = spotR,
                        ExitReason = reason,
                        IsOos = (bars[posEb].Year >= 2022)
                    });
                }
            }

            // 3. Evaluate new signal if flat & cooldown >= 3
            if (!hasPos && (i - lastSig >= 3)) {
                bool indOk = !double.IsNaN(ema200[i]) && !double.IsNaN(atr14[i]) && atr14[i] > 0
                             && !double.IsNaN(hhPrev[i]) && !double.IsNaN(rsi2[i]) && !double.IsNaN(sma5[i]);
                if (indOk) {
                    int reg = regimeArr[i];
                    bool passA  = (reg >= 1);
                    bool passBC = (reg == 2);

                    double myR63 = (i >= 63 && close[i - 63] > 0) ? (c / close[i - 63] - 1.0) : double.NaN;
                    bool rsOk = double.IsNaN(spyR63Arr[i]) || (!double.IsNaN(myR63) && myR63 >= spyR63Arr[i]);

                    bool rawA = engAOn && passA && rsOk && (c > hhPrev[i]) && (c > ema100[i]) && (c > o);

                    bool trdB = (c > ema200[i]) && (ema20[i] > ema50[i]) && (ema50[i] > ema200[i]);
                    bool tchB = (i >= 1) && (
                        (l <= ema20[i]) ||
                        (bars[i - 1].Low <= ema20[i - 1]) ||
                        (!double.IsNaN(rsi7[i]) && !double.IsNaN(rsi7[i - 1]) && Math.Min(rsi7[i], rsi7[i - 1]) <= 40.0)
                    );
                    bool rawB = engBOn && passBC && trdB && tchB && (c > ema20[i]) && (c > o);

                    bool rawC = engCOn && passBC && (c > ema200[i]) && (rsi2[i] <= 5.0);

                    if (rawA) {
                        lastSig = i;
                        pendEntry = true;
                        pendEng = "A";
                        pendSigIdx = i;
                        pendSl = c - 2.0 * atr14[i];
                        pendAtr = atr14[i];
                    } else if (rawB) {
                        lastSig = i;
                        pendEntry = true;
                        pendEng = "B";
                        pendSigIdx = i;
                        pendSl = c - 2.0 * atr14[i];
                        pendAtr = atr14[i];
                    } else if (rawC) {
                        lastSig = i;
                        pendEntry = true;
                        pendEng = "C";
                        pendSigIdx = i;
                        pendSl = c - 3.0 * atr14[i];
                        pendAtr = atr14[i];
                    }
                }
            }
        }

        return trades;
    }

    static Dictionary<string, object> RunCoreHold(
        string symbol, string cnName, string cat, List<Bar> bars, int[] regimeArr,
        double feeRoundTrip, double annualFunding
    ) {
        int n = bars.Count;
        var close = bars.Select(b => b.Close).ToArray();
        var ema50 = CalcEma(close, 50);
        var ema200 = CalcEma(close, 200);

        bool isGold = (cat == "gold");
        bool hasPos = false;
        int entryIdx = -1;
        double entryPx = 0.0;
        bool pendEnter = false;
        bool pendExit = false;

        double eqSpot = 10000.0, peakSpot = 10000.0, maxDdSpot = 0.0;
        double eqFund = 10000.0, peakFund = 10000.0, maxDdFund = 0.0;
        int trades = 0, winsSpot = 0, winsFund = 0;
        double totalHoldDays = 0.0;
        int totalBarsInPos = 0;

        for (int i = 0; i < n; i++) {
            double o = bars[i].Open;
            double c = bars[i].Close;

            if (pendEnter && !hasPos) {
                hasPos = true;
                entryIdx = i;
                entryPx = o;
                pendEnter = false;
            } else if (pendExit && hasPos) {
                double holdDays = Math.Max(1.0, (bars[i].OpenTime - bars[entryIdx].OpenTime) / 86400000.0);
                double grossRet = (o - entryPx) / entryPx;
                double spotRet = grossRet - feeRoundTrip;
                double fundRet = grossRet - feeRoundTrip - annualFunding * (holdDays / 365.0);
                eqSpot *= (1.0 + spotRet);
                eqFund *= (1.0 + fundRet);
                if (spotRet > 0) winsSpot++;
                if (fundRet > 0) winsFund++;
                trades++;
                totalHoldDays += holdDays;
                hasPos = false;
                pendExit = false;
            }

            if (hasPos) {
                totalBarsInPos++;
                double mtmRet = (c - entryPx) / entryPx;
                double holdNow = Math.Max(0.0, (bars[i].OpenTime - bars[entryIdx].OpenTime) / 86400000.0);
                double curSpot = eqSpot * (1.0 + mtmRet);
                double curFund = eqFund * (1.0 + mtmRet - annualFunding * (holdNow / 365.0));
                if (curSpot > peakSpot) peakSpot = curSpot;
                if (curFund > peakFund) peakFund = curFund;
                double ddS = (peakSpot - curSpot) / peakSpot * 100.0;
                double ddF = (peakFund - curFund) / peakFund * 100.0;
                if (ddS > maxDdSpot) maxDdSpot = ddS;
                if (ddF > maxDdFund) maxDdFund = ddF;
            } else {
                if (eqSpot > peakSpot) peakSpot = eqSpot;
                if (eqFund > peakFund) peakFund = eqFund;
            }

            bool cond = false;
            if (!isGold) {
                cond = (regimeArr[i] == 2) && !double.IsNaN(ema50[i]) && (c > ema50[i]);
            } else {
                cond = (regimeArr[i] <= 1) && !double.IsNaN(ema50[i]) && !double.IsNaN(ema200[i]) && (c > ema50[i]) && (ema50[i] > ema200[i]);
            }

            if (!hasPos && cond) pendEnter = true;
            else if (hasPos && !cond) pendExit = true;
        }

        // Close open position at last bar close for accounting
        if (hasPos) {
            int last = n - 1;
            double holdDays = Math.Max(1.0, (bars[last].OpenTime - bars[entryIdx].OpenTime) / 86400000.0);
            double grossRet = (bars[last].Close - entryPx) / entryPx;
            double spotRet = grossRet - feeRoundTrip;
            double fundRet = grossRet - feeRoundTrip - annualFunding * (holdDays / 365.0);
            eqSpot *= (1.0 + spotRet);
            eqFund *= (1.0 + fundRet);
            if (spotRet > 0) winsSpot++;
            if (fundRet > 0) winsFund++;
            trades++;
            totalHoldDays += holdDays;
        }

        double years = (bars[n - 1].OpenTime - bars[0].OpenTime) / 86400000.0 / 365.25;
        double cagrSpot = (Math.Pow(eqSpot / 10000.0, 1.0 / years) - 1.0) * 100.0;
        double cagrFund = (Math.Pow(eqFund / 10000.0, 1.0 / years) - 1.0) * 100.0;

        var res = new Dictionary<string, object>();
        res["symbol"] = symbol;
        res["cnName"] = cnName;
        res["cat"] = cat;
        res["rule"] = isGold ? "黄金避险底仓(早警/熊市且站上EMA50>EMA200)" : "强牛基金底仓(强牛态且站上EMA50)";
        res["trades"] = trades;
        res["exposurePct"] = Math.Round((double)totalBarsInPos / n * 100.0, 1);
        res["avgHoldDays"] = trades > 0 ? Math.Round(totalHoldDays / trades, 1) : 0.0;
        res["spotRetPct"] = Math.Round((eqSpot - 10000.0) / 100.0, 2);
        res["spotCagrPct"] = Math.Round(cagrSpot, 2);
        res["spotMaxDdPct"] = Math.Round(maxDdSpot, 2);
        res["spotWr"] = trades > 0 ? Math.Round((double)winsSpot / trades * 100.0, 1) : 0.0;
        res["fund8RetPct"] = Math.Round((eqFund - 10000.0) / 100.0, 2);
        res["fund8CagrPct"] = Math.Round(cagrFund, 2);
        res["fund8MaxDdPct"] = Math.Round(maxDdFund, 2);
        res["fund8Wr"] = trades > 0 ? Math.Round((double)winsFund / trades * 100.0, 1) : 0.0;
        return res;
    }

    public static void Run(string dataRoot, string metaPath, string outJson) {
        var ser = new JavaScriptSerializer();
        ser.MaxJsonLength = 67108864;
        var meta = ser.Deserialize<Dictionary<string, object>>(File.ReadAllText(metaPath));
        var itemsObj = (System.Collections.ArrayList)meta["items"];
        var vixObj = (Dictionary<string, object>)meta["vix"];

        string vixPath = Path.Combine(Path.Combine(dataRoot, (string)vixObj["dir"]), (string)vixObj["csv"]);
        var vixBars = LoadCsv(vixPath);
        var vixClose = vixBars.Select(b => b.Close).ToArray();

        // Load QQQ and SPY first for macro
        List<Bar> qqqBars = null, spyBars = null;
        var itemList = new List<Dictionary<string, object>>();
        foreach (Dictionary<string, object> it in itemsObj) {
            itemList.Add(it);
            string sym = (string)it["symbol"];
            string p = Path.Combine(Path.Combine(dataRoot, (string)it["dir"]), (string)it["csv"]);
            if (sym == "QQQUSDT") qqqBars = LoadCsv(p);
            if (sym == "SPYUSDT") spyBars = LoadCsv(p);
        }

        var qClose = qqqBars.Select(b => b.Close).ToArray();
        var qE50   = CalcEma(qClose, 50);
        var qE200  = CalcEma(qClose, 200);

        var spyClose = spyBars.Select(b => b.Close).ToArray();
        var spyR63 = new double[spyBars.Count];
        for (int i = 0; i < spyBars.Count; i++) {
            spyR63[i] = (i >= 63 && spyClose[i - 63] > 0) ? (spyClose[i] / spyClose[i - 63] - 1.0) : double.NaN;
        }

        double feeRt = 0.0010;
        double fund8 = 0.08;

        var perSymbol = new List<Dictionary<string, object>>();
        var coreHolds = new List<Dictionary<string, object>>();

        var defAll = new List<TradeRec>();
        var defTech = new List<TradeRec>();
        var defNonTech = new List<TradeRec>();
        var defStocks = new List<TradeRec>();
        var defEtfPos = new List<TradeRec>();

        var nocAll = new List<TradeRec>();
        var nocTech = new List<TradeRec>();
        var nocNonTech = new List<TradeRec>();
        var nocStocks = new List<TradeRec>();
        var nocEtfPos = new List<TradeRec>();

        foreach (var it in itemList) {
            string sym = (string)it["symbol"];
            string cn  = (string)it["cnName"];
            string cat = (string)it["cat"];
            string p   = Path.Combine(Path.Combine(dataRoot, (string)it["dir"]), (string)it["csv"]);
            var bars   = LoadCsv(p);

            var qcAl    = AlignSeries(bars, qqqBars, qClose);
            var qe50Al  = AlignSeries(bars, qqqBars, qE50);
            var qe200Al = AlignSeries(bars, qqqBars, qE200);
            var vixAl   = AlignSeries(bars, vixBars, vixClose);
            var spyAl   = AlignSeries(bars, spyBars, spyR63);

            var regimeArr = new int[bars.Count];
            for (int i = 0; i < bars.Count; i++) {
                bool qReady = !double.IsNaN(qcAl[i]) && !double.IsNaN(qe50Al[i]) && !double.IsNaN(qe200Al[i]);
                bool vixHigh = !double.IsNaN(vixAl[i]) && vixAl[i] >= 28.0;
                bool qBear = qReady && (qcAl[i] < qe200Al[i] && qe50Al[i] < qe200Al[i]);
                bool qSBull = qReady && (qcAl[i] > qe50Al[i] && qe50Al[i] > qe200Al[i] && !vixHigh);
                regimeArr[i] = !qReady ? 2 : (qBear ? -1 : (qSBull ? 2 : 1));
            }

            // Suite 1: Default Pine (enable_eng_c = true)
            var tDef = RunPineStateMachine(sym, cat, bars, regimeArr, spyAl, true, feeRt, fund8);
            // Suite 2: Pure main engine (enable_eng_c = false)
            var tNoC = RunPineStateMachine(sym, cat, bars, regimeArr, spyAl, false, feeRt, fund8);

            defAll.AddRange(tDef);
            nocAll.AddRange(tNoC);
            if (cat == "tech_us") { defTech.AddRange(tDef); defStocks.AddRange(tDef); nocTech.AddRange(tNoC); nocStocks.AddRange(tNoC); }
            else if (cat == "nontech_us") { defNonTech.AddRange(tDef); defStocks.AddRange(tDef); nocNonTech.AddRange(tNoC); nocStocks.AddRange(tNoC); }
            else if (cat == "etf_pos") { defEtfPos.AddRange(tDef); nocEtfPos.AddRange(tNoC); }

            var rec = new Dictionary<string, object>();
            rec["symbol"] = sym;
            rec["cnName"] = cn;
            rec["cat"] = cat;
            rec["bars"] = bars.Count;
            rec["start"] = bars[0].DateStr;
            rec["end"] = bars[bars.Count - 1].DateStr;
            rec["default_fund8"] = SummarizeTrades(tDef, false);
            rec["default_spot0"] = SummarizeTrades(tDef, true);
            rec["noC_fund8"]     = SummarizeTrades(tNoC, false);
            rec["noC_spot0"]     = SummarizeTrades(tNoC, true);
            perSymbol.Add(rec);

            if (cat == "etf_pos" || cat == "gold") {
                coreHolds.Add(RunCoreHold(sym, cn, cat, bars, regimeArr, feeRt, fund8));
            }
        }

        var sectors = new List<Dictionary<string, object>>();
        sectors.Add(SummarizeSector("科技正股(20只)-默认含C-8%费率", defTech, false));
        sectors.Add(SummarizeSector("科技正股(20只)-纯主引擎A-8%费率", nocTech, false));
        sectors.Add(SummarizeSector("科技正股(20只)-默认含C-0%现货", defTech, true));

        sectors.Add(SummarizeSector("非科技龙头(8只)-默认含C-8%费率", defNonTech, false));
        sectors.Add(SummarizeSector("非科技龙头(8只)-纯主引擎A-8%费率", nocNonTech, false));
        sectors.Add(SummarizeSector("非科技龙头(8只)-默认含C-0%现货", defNonTech, true));

        sectors.Add(SummarizeSector("全部美股正股(28只)-默认含C-8%费率", defStocks, false));
        sectors.Add(SummarizeSector("全部美股正股(28只)-纯主引擎A-8%费率", nocStocks, false));
        sectors.Add(SummarizeSector("全部美股正股(28只)-默认含C-0%现货", defStocks, true));

        sectors.Add(SummarizeSector("正向美股基金(6只)-默认含C-8%费率", defEtfPos, false));
        sectors.Add(SummarizeSector("正向美股基金(6只)-纯主引擎B-8%费率", nocEtfPos, false));
        sectors.Add(SummarizeSector("正向美股基金(6只)-默认含C-0%现货", defEtfPos, true));

        sectors.Add(SummarizeSector("全池有效标的(34只)-默认含C-8%费率", defAll, false));
        sectors.Add(SummarizeSector("全池有效标的(34只)-纯主引擎A/B-8%费率", nocAll, false));
        sectors.Add(SummarizeSector("全池有效标的(34只)-默认含C-0%现货", defAll, true));

        var rootOut = new Dictionary<string, object>();
        rootOut["generatedAtBjt"] = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss");
        rootOut["pineFile"] = "pine/SOP_US_v2_美股全天候核心版.pine";
        rootOut["totalSymbols"] = itemList.Count;
        rootOut["lookaheadViolations"] = LookaheadViolations;
        rootOut["sectors"] = sectors;
        rootOut["perSymbol"] = perSymbol;
        rootOut["coreHolds"] = coreHolds;

        File.WriteAllText(outJson, ser.Serialize(rootOut), new System.Text.UTF8Encoding(false));
        Console.WriteLine("DONE. Symbols=" + itemList.Count + " LookaheadViolations=" + LookaheadViolations);
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies @('System.Web.Extensions')
[VerifyUsV2]::Run($dataRoot, $metaPath, $outJson)
