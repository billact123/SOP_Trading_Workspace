# SOP_Crypto_v7 现网 1.43% 档位专项认证 + 按时点动态选池（Point-in-Time）回测 + 可复现 CSCV-PBO / DSR
# 输出 JSON：backtest/results_crypto_v7_pit_and_143_cert.json
# 用法：powershell -ExecutionPolicy Bypass -File backtest\run_crypto_v7_pit_and_143_cert.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$LongDir     = Join-Path $BacktestDir "data\v6_longterm"
$AuditDir    = Join-Path $BacktestDir "data\crypto_v8_audit"
$OutJson     = Join-Path $BacktestDir "results_crypto_v7_pit_and_143_cert.json"

$csCode = @'
using System;
using System.IO;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Web.Script.Serialization;

public class CryptoV7PitAnd143Engine
{
    public static int LookaheadViolations = 0;

    public struct Bar
    {
        public long openMs, closeMs;
        public double o, h, l, c, v;
        public int utcKey, year, qtrKey;
        public bool isWeekendUtc;
    }

    public class SymData
    {
        public string sym;
        public Bar[] bars;
        public Dictionary<long, int> idxByMs;
        public long[] fundTs;
        public double[] fundRate;
        // Precomputed V7 indicators
        public double[] ema200, atr14, bbMid, bbStd, rsi7, hh40, ll40, volSma20;
        public int[] dTrend;
        public double[] dAdx, dRs63;
    }

    public class SimCfg
    {
        public string id, label;
        public double riskPct = 0.0143;
        public double maxSinglePct = 0.714;
        public double maxTotalLev = 3.0;
        public double dcVolMult = 1.2;
        public double dcTrailAtr = 3.5;
        public bool blockWeekend = true;
        public double feeSide = 0.0005;
        public double slSlipPct = 0.0020;
        public bool useRealFunding = true;
        public double breakerDdPct = 0.0; // 0 = no breaker
        public int resumeCooldownBars = 120; // 20 days of 4H bars
        public bool pitTop6 = false;
    }

    public class OpenPos
    {
        public string sym, eng;
        public int dir;
        public double qty, entryPx, sl, tp, peakFav, riskDist, notionalInit;
        public long entryMs;
        public int fundPtr;
    }

    public class Cand
    {
        public string sym, eng;
        public int dir;
        public double entryOpen, sl, atr, score, tpMult, trailAtr;
    }

    public class SimRes
    {
        public string id, label;
        public int trades, posYears, breakerTrips;
        public double wr, pf, retPct, cagrPct, maxDdPct, calmar, sharpe;
        public double avgLev, maxLev, totalFundingUsd;
        public Dictionary<string, double> yearlyRet = new Dictionary<string, double>();
        public List<double> dailyRets = new List<double>();
        public Dictionary<string, List<string>> pitSnapshots = new Dictionary<string, List<string>>();
    }

    static double[] Sma(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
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
        int n = arr.Length; var o = new double[n];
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
        int n = arr.Length; var o = new double[n];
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

    static double[] Stdev(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++) o[i] = double.NaN;
        for (int i = len - 1; i < n; i++)
        {
            double s = 0.0; bool ok = true;
            for (int j = i - len + 1; j <= i; j++) { if (double.IsNaN(arr[j])) { ok = false; break; } s += arr[j]; }
            if (!ok) continue;
            double m = s / len, sq = 0.0;
            for (int j = i - len + 1; j <= i; j++) { double d = arr[j] - m; sq += d * d; }
            o[i] = Math.Sqrt(sq / len);
        }
        return o;
    }

    static double[] Atr(Bar[] b, int len)
    {
        int n = b.Length; var tr = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i == 0) tr[i] = b[i].h - b[i].l;
            else { double pc = b[i - 1].c; tr[i] = Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - pc), Math.Abs(b[i].l - pc))); }
        }
        return Rma(tr, len);
    }

    static double[] Adx(Bar[] b, int len)
    {
        int n = b.Length; var tr = new double[n]; var dmP = new double[n]; var dmM = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i == 0) { tr[i] = b[i].h - b[i].l; continue; }
            double pc = b[i - 1].c;
            tr[i] = Math.Max(b[i].h - b[i].l, Math.Max(Math.Abs(b[i].h - pc), Math.Abs(b[i].l - pc)));
            double up = b[i].h - b[i - 1].h, dn = b[i - 1].l - b[i].l;
            dmP[i] = (up > dn && up > 0.0) ? up : 0.0;
            dmM[i] = (dn > up && dn > 0.0) ? dn : 0.0;
        }
        var atr = Rma(tr, len); var smP = Rma(dmP, len); var smM = Rma(dmM, len);
        var dx = new double[n];
        for (int i = 0; i < n; i++)
        {
            dx[i] = double.NaN;
            if (!double.IsNaN(atr[i]) && atr[i] > 0.0 && !double.IsNaN(smP[i]) && !double.IsNaN(smM[i]))
            {
                double pdi = 100.0 * smP[i] / atr[i], mdi = 100.0 * smM[i] / atr[i], s = pdi + mdi;
                dx[i] = s > 0.0 ? 100.0 * Math.Abs(pdi - mdi) / s : 0.0;
            }
        }
        return Rma(dx, len);
    }

    static double[] Rsi(double[] c, int len)
    {
        int n = c.Length; var g = new double[n]; var l = new double[n];
        for (int i = 1; i < n; i++) { double d = c[i] - c[i - 1]; g[i] = d > 0.0 ? d : 0.0; l[i] = d < 0.0 ? -d : 0.0; }
        var ag = Rma(g, len); var al = Rma(l, len); var o = new double[n];
        for (int i = 0; i < n; i++)
        {
            o[i] = double.NaN;
            if (!double.IsNaN(ag[i]) && !double.IsNaN(al[i]))
                o[i] = (al[i] == 0.0) ? (ag[i] == 0.0 ? 50.0 : 100.0) : (100.0 - 100.0 / (1.0 + ag[i] / al[i]));
        }
        return o;
    }

    static double[] HighestPrev(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i < len) { o[i] = double.NaN; continue; }
            double mx = double.MinValue;
            for (int j = i - len; j <= i - 1; j++) if (arr[j] > mx) mx = arr[j];
            o[i] = mx;
        }
        return o;
    }

    static double[] LowestPrev(double[] arr, int len)
    {
        int n = arr.Length; var o = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i < len) { o[i] = double.NaN; continue; }
            double mn = double.MaxValue;
            for (int j = i - len; j <= i - 1; j++) if (arr[j] < mn) mn = arr[j];
            o[i] = mn;
        }
        return o;
    }

    static Bar[] Load4H(string path)
    {
        var list = new List<Bar>();
        var lines = File.ReadAllLines(path);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        for (int i = 1; i < lines.Length; i++)
        {
            var ln = lines[i].Trim(); if (ln.Length == 0) continue;
            var p = ln.Split(','); if (p.Length < 7) continue;
            long om = long.Parse(p[0], CultureInfo.InvariantCulture);
            long cm = long.Parse(p[1], CultureInfo.InvariantCulture);
            var dt = epoch.AddMilliseconds(om);
            int q = (dt.Month - 1) / 3 + 1;
            list.Add(new Bar
            {
                openMs = om, closeMs = cm,
                o = double.Parse(p[2], CultureInfo.InvariantCulture),
                h = double.Parse(p[3], CultureInfo.InvariantCulture),
                l = double.Parse(p[4], CultureInfo.InvariantCulture),
                c = double.Parse(p[5], CultureInfo.InvariantCulture),
                v = double.Parse(p[6], CultureInfo.InvariantCulture),
                utcKey = dt.Year * 10000 + dt.Month * 100 + dt.Day,
                year = dt.Year,
                qtrKey = dt.Year * 10 + q,
                isWeekendUtc = (dt.DayOfWeek == DayOfWeek.Saturday || dt.DayOfWeek == DayOfWeek.Sunday)
            });
        }
        return list.ToArray();
    }

    static void LoadFunding(string path, out long[] ts, out double[] rates)
    {
        if (!File.Exists(path)) { ts = new long[0]; rates = new double[0]; return; }
        var lt = new List<long>(); var lr = new List<double>();
        var lines = File.ReadAllLines(path);
        for (int i = 1; i < lines.Length; i++)
        {
            var ln = lines[i].Trim(); if (ln.Length == 0) continue;
            var p = ln.Split(','); if (p.Length < 2) continue;
            lt.Add(long.Parse(p[0], CultureInfo.InvariantCulture));
            lr.Add(double.Parse(p[1], CultureInfo.InvariantCulture));
        }
        ts = lt.ToArray(); rates = lr.ToArray();
    }

    static SymData PrepareSym(string sym, string csvPath, string fundPath, Bar[] btcDailyBars, double[] btcDailyR63, int[] btcDailyKeys)
    {
        var sd = new SymData { sym = sym, bars = Load4H(csvPath), idxByMs = new Dictionary<long, int>() };
        LoadFunding(fundPath, out sd.fundTs, out sd.fundRate);
        int n = sd.bars.Length;
        var close = new double[n]; var high = new double[n]; var low = new double[n]; var vol = new double[n];
        for (int i = 0; i < n; i++)
        {
            sd.idxByMs[sd.bars[i].openMs] = i;
            close[i] = sd.bars[i].c; high[i] = sd.bars[i].h; low[i] = sd.bars[i].l; vol[i] = sd.bars[i].v;
        }
        sd.ema200 = Ema(close, 200);
        sd.atr14 = Atr(sd.bars, 14);
        sd.bbMid = Sma(close, 20);
        sd.bbStd = Stdev(close, 20);
        sd.rsi7 = Rsi(close, 7);
        sd.hh40 = HighestPrev(high, 40);
        sd.ll40 = LowestPrev(low, 40);
        sd.volSma20 = Sma(vol, 20);

        // Build daily bars strictly by UTC day
        var dList = new List<Bar>();
        for (int i = 0; i < n; i++)
        {
            var b = sd.bars[i];
            if (dList.Count == 0 || dList[dList.Count - 1].utcKey != b.utcKey)
            {
                dList.Add(b);
            }
            else
            {
                var last = dList[dList.Count - 1];
                last.h = Math.Max(last.h, b.h);
                last.l = Math.Min(last.l, b.l);
                last.c = b.c;
                last.v += b.v;
                last.closeMs = b.closeMs;
                dList[dList.Count - 1] = last;
            }
        }
        var dBars = dList.ToArray();
        int dn = dBars.Length;
        var dClose = new double[dn];
        for (int i = 0; i < dn; i++) dClose[i] = dBars[i].c;
        var dEma10 = Ema(dClose, 10);
        var dEma34 = Ema(dClose, 34);
        var dAdxArr = Adx(dBars, 14);

        var btcMap = new Dictionary<int, double>();
        for (int i = 0; i < btcDailyKeys.Length; i++) btcMap[btcDailyKeys[i]] = btcDailyR63[i];

        sd.dTrend = new int[n];
        sd.dAdx = new double[n];
        sd.dRs63 = new double[n];
        int dp = -1;
        for (int i = 0; i < n; i++)
        {
            int curKey = sd.bars[i].utcKey;
            while (dp + 1 < dn && dBars[dp + 1].utcKey < curKey) dp++;
            if (dp >= 0)
            {
                if (dBars[dp].utcKey >= curKey) LookaheadViolations++;
                double e10 = dEma10[dp], e34 = dEma34[dp];
                if (!double.IsNaN(e10) && !double.IsNaN(e34))
                {
                    if (dClose[dp] > e34 && e10 > e34) sd.dTrend[i] = 1;
                    else if (dClose[dp] < e34 && e10 < e34) sd.dTrend[i] = -1;
                    else sd.dTrend[i] = 0;
                }
                else sd.dTrend[i] = 0;
                sd.dAdx[i] = dAdxArr[dp];
                double myR = (dp >= 63 && dClose[dp - 63] > 0) ? (dClose[dp] / dClose[dp - 63] - 1.0) : double.NaN;
                double bR = btcMap.ContainsKey(dBars[dp].utcKey) ? btcMap[dBars[dp].utcKey] : double.NaN;
                sd.dRs63[i] = (!double.IsNaN(myR) && !double.IsNaN(bR)) ? (myR - bR) : 0.0;
            }
            else
            {
                sd.dTrend[i] = 0; sd.dAdx[i] = double.NaN; sd.dRs63[i] = 0.0;
            }
        }
        return sd;
    }

    static SimRes RunSim(List<SymData> universe, SimCfg cfg, long startMs, long endMs)
    {
        var allMsSet = new SortedSet<long>();
        foreach (var sd in universe)
            foreach (var b in sd.bars)
                if (b.openMs >= startMs && b.openMs <= endMs) allMsSet.Add(b.openMs);
        var timeline = allMsSet.ToArray();

        double eq = 10000.0;
        double peakEq = 10000.0;
        double maxDd = 0.0;
        var active = new Dictionary<string, OpenPos>();
        var lastSigIdx = new Dictionary<string, int>();
        var lastPx = new Dictionary<string, double>();
        int trades = 0, wins = 0;
        double grossWin = 0.0, grossLoss = 0.0, totalFunding = 0.0;
        double sumLev = 0.0, maxLev = 0.0; int levCnt = 0;

        bool breakerLatched = false;
        int breakerTrips = 0;
        int latchedBars = 0;

        var yrStartEq = new Dictionary<int, double>();
        var yrEndEq = new Dictionary<int, double>();
        var dailyEq = new List<double>();
        int prevDayKey = -1;
        double prevDayEq = 10000.0;

        int prevQtr = -1;
        HashSet<string> allowedSyms = new HashSet<string>(universe.Select(u => u.sym));
        var pitSnaps = new Dictionary<string, List<string>>();

        for (int ti = 0; ti < timeline.Length; ti++)
        {
            long tMs = timeline[ti];
            var dt = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddMilliseconds(tMs);
            int curYear = dt.Year;
            int curDayKey = dt.Year * 10000 + dt.Month * 100 + dt.Day;
            int curQtr = dt.Year * 10 + ((dt.Month - 1) / 3 + 1);

            // PIT quarterly Top-6 dollar-volume selection (strictly using prior 90 days = 540 4H bars)
            if (cfg.pitTop6 && curQtr != prevQtr)
            {
                prevQtr = curQtr;
                var scored = new List<Tuple<string, double>>();
                foreach (var sd in universe)
                {
                    int idx;
                    if (!sd.idxByMs.TryGetValue(tMs, out idx)) continue;
                    if (idx < 200) continue; // require >= 200 prior bars
                    int look = Math.Min(540, idx);
                    double dvSum = 0.0;
                    for (int k = idx - look; k < idx; k++) dvSum += sd.bars[k].c * sd.bars[k].v;
                    scored.Add(Tuple.Create(sd.sym, dvSum / look));
                }
                var top6 = scored.OrderByDescending(x => x.Item2).Take(6).Select(x => x.Item1).ToList();
                allowedSyms = new HashSet<string>(top6);
                pitSnaps[dt.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture)] = top6;
            }

            // 1) Manage open positions on bar tMs (funding + intrabar SL/TP + DC trailing)
            var toClose = new List<string>();
            foreach (var kv in active)
            {
                var pos = kv.Value;
                var sd = universe.First(u => u.sym == pos.sym);
                int idx;
                if (!sd.idxByMs.TryGetValue(tMs, out idx)) continue;
                var b = sd.bars[idx];
                lastPx[pos.sym] = b.c;

                // Apply real 8H funding fees strictly during (entryMs, b.closeMs]
                if (cfg.useRealFunding && sd.fundTs.Length > 0)
                {
                    while (pos.fundPtr < sd.fundTs.Length && sd.fundTs[pos.fundPtr] <= b.openMs) pos.fundPtr++;
                    while (pos.fundPtr < sd.fundTs.Length && sd.fundTs[pos.fundPtr] <= b.closeMs)
                    {
                        double fr = sd.fundRate[pos.fundPtr];
                        double fUsd = -pos.dir * (pos.qty * b.c) * fr;
                        eq += fUsd;
                        totalFunding += fUsd;
                        pos.fundPtr++;
                    }
                }

                // Intrabar SL/TP (conservative: SL first)
                bool hitSl = pos.dir == 1 ? (b.l <= pos.sl) : (b.h >= pos.sl);
                bool hitTp = pos.tp > 0 && (pos.dir == 1 ? (b.h >= pos.tp) : (b.l <= pos.tp));
                if (hitSl || hitTp)
                {
                    double exitPx;
                    if (hitSl)
                    {
                        double rawSl = pos.dir == 1 ? Math.Min(b.o, pos.sl) : Math.Max(b.o, pos.sl);
                        exitPx = pos.dir == 1 ? rawSl * (1.0 - cfg.slSlipPct) : rawSl * (1.0 + cfg.slSlipPct);
                    }
                    else
                    {
                        exitPx = pos.dir == 1 ? Math.Max(b.o, pos.tp) : Math.Min(b.o, pos.tp);
                    }
                    double gross = pos.dir * (exitPx - pos.entryPx) * pos.qty;
                    double fee = (pos.entryPx + exitPx) * pos.qty * cfg.feeSide;
                    double net = gross - fee;
                    eq += net;
                    trades++;
                    if (net > 0) { wins++; grossWin += net; } else grossLoss += -net;
                    toClose.Add(pos.sym);
                    continue;
                }

                // DC trailing stop update at bar close
                if (pos.eng == "DC" && !double.IsNaN(sd.atr14[idx]))
                {
                    if (pos.dir == 1)
                    {
                        if (b.h > pos.peakFav) pos.peakFav = b.h;
                        double nsl = pos.peakFav - cfg.dcTrailAtr * sd.atr14[idx];
                        if (nsl > pos.sl) pos.sl = nsl;
                    }
                    else
                    {
                        if (b.l < pos.peakFav) pos.peakFav = b.l;
                        double nsl = pos.peakFav + cfg.dcTrailAtr * sd.atr14[idx];
                        if (nsl < pos.sl) pos.sl = nsl;
                    }
                }
            }
            foreach (var s in toClose) active.Remove(s);

            // Compute MTM equity at bar close
            double upnl = 0.0, totNotional = 0.0;
            foreach (var pos in active.Values)
            {
                double px = lastPx.ContainsKey(pos.sym) ? lastPx[pos.sym] : pos.entryPx;
                upnl += pos.dir * (px - pos.entryPx) * pos.qty;
                totNotional += pos.qty * px;
            }
            double mtmEq = Math.Max(1.0, eq + upnl);
            if (mtmEq > peakEq) peakEq = mtmEq;
            double dd = (peakEq - mtmEq) / peakEq;
            if (dd > maxDd) maxDd = dd;

            double curLev = totNotional / mtmEq;
            sumLev += curLev; levCnt++;
            if (curLev > maxLev) maxLev = curLev;

            if (!yrStartEq.ContainsKey(curYear)) yrStartEq[curYear] = mtmEq;
            yrEndEq[curYear] = mtmEq;

            if (curDayKey != prevDayKey)
            {
                if (prevDayKey != -1 && prevDayEq > 0) dailyEq.Add((mtmEq - prevDayEq) / prevDayEq);
                prevDayKey = curDayKey;
                prevDayEq = mtmEq;
            }

            // Latched breaker check
            if (cfg.breakerDdPct > 0)
            {
                if (!breakerLatched && dd >= cfg.breakerDdPct)
                {
                    breakerLatched = true;
                    breakerTrips++;
                    latchedBars = 0;
                }
                else if (breakerLatched)
                {
                    latchedBars++;
                    if (latchedBars >= cfg.resumeCooldownBars && active.Count == 0)
                    {
                        breakerLatched = false;
                        peakEq = mtmEq;
                    }
                }
            }

            // 2) Signal generation at bar tMs close -> enter at tMs+1 open (strictly zero lookahead)
            if (breakerLatched || ti + 1 >= timeline.Length) continue;
            long nextMs = timeline[ti + 1];
            var cands = new List<Cand>();
            foreach (var sd in universe)
            {
                if (!allowedSyms.Contains(sd.sym)) continue;
                if (active.ContainsKey(sd.sym)) continue;
                int idx, nextIdx;
                if (!sd.idxByMs.TryGetValue(tMs, out idx)) continue;
                if (!sd.idxByMs.TryGetValue(nextMs, out nextIdx)) continue;
                if (idx < 210 || nextIdx != idx + 1) continue;
                var b = sd.bars[idx];
                var nxt = sd.bars[nextIdx];
                if (cfg.blockWeekend && (b.isWeekendUtc || nxt.isWeekendUtc)) continue;
                if (lastSigIdx.ContainsKey(sd.sym) && (idx - lastSigIdx[sd.sym]) < 4) continue;

                double atr = sd.atr14[idx], e200 = sd.ema200[idx], mid = sd.bbMid[idx], std = sd.bbStd[idx], rsi = sd.rsi7[idx];
                double hh = sd.hh40[idx], ll = sd.ll40[idx], vsma = sd.volSma20[idx], adx = sd.dAdx[idx];
                if (double.IsNaN(atr) || atr <= 0 || double.IsNaN(e200)) continue;

                int dtDir = sd.dTrend[idx];
                double nextOpen = nxt.o;
                int dir = 0; double sl = 0.0; double tpM = 0.0; double trA = 0.0; string eng = "V6";

                // Engine 1: Exact V6 + ADX25 (1:1 with run_backtest_crypto_v7_cert.ps1)
                if (!double.IsNaN(mid) && !double.IsNaN(std) && !double.IsNaN(rsi) && !double.IsNaN(sd.rsi7[idx - 1])
                    && !double.IsNaN(sd.bbMid[idx - 1]) && !double.IsNaN(sd.bbStd[idx - 1])
                    && Math.Abs(b.c - b.o) <= 2.2 * atr && (1.8 * std / atr) >= 1.6
                    && !double.IsNaN(adx) && adx >= 25.0)
                {
                    double lo = mid - 1.8 * std, hi = mid + 1.8 * std;
                    double lo1 = sd.bbMid[idx - 1] - 1.8 * sd.bbStd[idx - 1], hi1 = sd.bbMid[idx - 1] + 1.8 * sd.bbStd[idx - 1];
                    bool eL = (b.l <= lo || sd.bars[idx - 1].l <= lo1) && Math.Min(rsi, sd.rsi7[idx - 1]) <= 30.0;
                    bool eS = (b.h >= hi || sd.bars[idx - 1].h >= hi1) && Math.Max(rsi, sd.rsi7[idx - 1]) >= 70.0;
                    if (dtDir == 1 && eL && b.c > lo && b.c > b.o && rsi > sd.rsi7[idx - 1] && b.c >= e200)
                    { dir = 1; sl = b.c - 2.0 * atr; tpM = 1.15; eng = "V6"; }
                    else if (dtDir == -1 && eS && b.c < hi && b.c < b.o && rsi < sd.rsi7[idx - 1] && b.c <= e200)
                    { dir = -1; sl = b.c + 2.0 * atr; tpM = 1.15; eng = "V6"; }
                }

                // Engine 2: Exact DC40 Breakout (1:1 with run_backtest_crypto_v7_cert.ps1)
                if (dir == 0 && !double.IsNaN(hh) && !double.IsNaN(ll))
                {
                    bool volOk = (cfg.dcVolMult <= 0.0) || (!double.IsNaN(vsma) && vsma > 0 && b.v >= cfg.dcVolMult * vsma);
                    if (volOk && dtDir == 1 && b.c > hh && b.c > e200)
                    { dir = 1; sl = b.c - 2.0 * atr; trA = cfg.dcTrailAtr; eng = "DC"; }
                    else if (volOk && dtDir == -1 && b.c < ll && b.c < e200)
                    { dir = -1; sl = b.c + 2.0 * atr; trA = cfg.dcTrailAtr; eng = "DC"; }
                }

                if (dir != 0)
                {
                    double sdDist = Math.Abs(nextOpen - sl);
                    if (sdDist >= 0.5 * atr && sdDist <= 5.0 * atr && (dir == 1 ? nextOpen > sl : nextOpen < sl))
                        cands.Add(new Cand { sym = sd.sym, eng = eng, dir = dir, entryOpen = nextOpen, sl = sl, atr = atr, score = dir * sd.dRs63[idx], tpMult = tpM, trailAtr = trA });
                }
            }

            if (cands.Count > 0 && active.Count < 3)
            {
                cands.Sort((a, b) => b.score.CompareTo(a.score));
                double curNot = totNotional;
                foreach (var c in cands)
                {
                    if (active.Count >= 3) break;
                    double riskUsd = mtmEq * cfg.riskPct;
                    double dist = Math.Abs(c.entryOpen - c.sl);
                    if (dist <= 0) continue;
                    double rawNotional = (riskUsd / dist) * c.entryOpen;
                    double capSingle = mtmEq * cfg.maxSinglePct;
                    double remLev = Math.Max(0.0, mtmEq * cfg.maxTotalLev - curNot);
                    double notional = Math.Min(rawNotional, Math.Min(capSingle, remLev));
                    if (notional < 50.0) continue;
                    double qty = notional / c.entryOpen;
                    var sd = universe.First(u => u.sym == c.sym);
                    int fp = 0;
                    while (fp < sd.fundTs.Length && sd.fundTs[fp] <= nextMs) fp++;
                    active[c.sym] = new OpenPos
                    {
                        sym = c.sym, eng = c.eng, dir = c.dir, qty = qty,
                        entryPx = c.entryOpen, sl = c.sl,
                        tp = c.tpMult > 0 ? (c.entryOpen + c.dir * c.tpMult * dist) : 0.0,
                        peakFav = c.entryOpen, riskDist = dist, notionalInit = notional,
                        entryMs = nextMs, fundPtr = fp
                    };
                    lastSigIdx[c.sym] = sd.idxByMs[tMs];
                    lastPx[c.sym] = c.entryOpen;
                    curNot += notional;
                }
            }
        }

        var res = new SimRes { id = cfg.id, label = cfg.label, trades = trades, breakerTrips = breakerTrips, totalFundingUsd = Math.Round(totalFunding, 2), pitSnapshots = pitSnaps };
        double finalEq = eq;
        foreach (var pos in active.Values)
        {
            double px = lastPx.ContainsKey(pos.sym) ? lastPx[pos.sym] : pos.entryPx;
            finalEq += pos.dir * (px - pos.entryPx) * pos.qty;
        }
        double years = Math.Max(0.25, (endMs - startMs) / (365.25 * 86400000.0));
        res.retPct = Math.Round((finalEq / 10000.0 - 1.0) * 100.0, 2);
        res.cagrPct = Math.Round((Math.Pow(Math.Max(0.01, finalEq / 10000.0), 1.0 / years) - 1.0) * 100.0, 2);
        res.maxDdPct = Math.Round(maxDd * 100.0, 2);
        res.calmar = maxDd > 1e-6 ? Math.Round(res.cagrPct / res.maxDdPct, 2) : 0.0;
        res.wr = trades > 0 ? Math.Round(100.0 * wins / trades, 1) : 0.0;
        res.pf = grossLoss > 0 ? Math.Round(grossWin / grossLoss, 2) : 0.0;
        res.avgLev = levCnt > 0 ? Math.Round(sumLev / levCnt, 2) : 0.0;
        res.maxLev = Math.Round(maxLev, 2);
        res.dailyRets = dailyEq;

        if (dailyEq.Count > 20)
        {
            double mean = dailyEq.Average();
            double std = Math.Sqrt(dailyEq.Select(x => (x - mean) * (x - mean)).Average());
            res.sharpe = std > 1e-9 ? Math.Round((mean / std) * Math.Sqrt(365.0), 2) : 0.0;
        }
        int py = 0;
        foreach (var y in yrStartEq.Keys.OrderBy(k => k))
        {
            double r = yrStartEq[y] > 0 ? (yrEndEq[y] / yrStartEq[y] - 1.0) * 100.0 : 0.0;
            res.yearlyRet[y.ToString()] = Math.Round(r, 1);
            if (r > 0) py++;
        }
        res.posYears = py;
        return res;
    }

    static Dictionary<string, object> BlockBootstrap(List<double> dailyRets, int runs, int horizonDays, int blockLen, int seed)
    {
        var rng = new Random(seed);
        int n = dailyRets.Count;
        var dds = new double[runs];
        var rets = new double[runs];
        int hit35 = 0, hit40 = 0, hit45 = 0;
        for (int r = 0; r < runs; r++)
        {
            double eq = 1.0, pk = 1.0, mdd = 0.0;
            int d = 0;
            while (d < horizonDays)
            {
                int st = rng.Next(0, Math.Max(1, n - blockLen));
                for (int k = 0; k < blockLen && d < horizonDays; k++, d++)
                {
                    eq *= (1.0 + dailyRets[st + k]);
                    if (eq > pk) pk = eq;
                    double dd = (pk - eq) / pk;
                    if (dd > mdd) mdd = dd;
                }
            }
            dds[r] = mdd * 100.0;
            rets[r] = (eq - 1.0) * 100.0;
            if (dds[r] >= 35.0) hit35++;
            if (dds[r] >= 40.0) hit40++;
            if (dds[r] >= 45.0) hit45++;
        }
        Array.Sort(dds); Array.Sort(rets);
        return new Dictionary<string, object>
        {
            { "runs", runs },
            { "horizonDays", horizonDays },
            { "blockLenDays", blockLen },
            { "medianRetPct", Math.Round(rets[runs / 2], 1) },
            { "p50DdPct", Math.Round(dds[runs / 2], 2) },
            { "p90DdPct", Math.Round(dds[(int)(runs * 0.90)], 2) },
            { "p95DdPct", Math.Round(dds[(int)(runs * 0.95)], 2) },
            { "p99DdPct", Math.Round(dds[(int)(runs * 0.99)], 2) },
            { "probDdGe35Pct", Math.Round(100.0 * hit35 / runs, 1) },
            { "probDdGe40Pct", Math.Round(100.0 * hit40 / runs, 1) },
            { "probDdGe45Pct", Math.Round(100.0 * hit45 / runs, 1) }
        };
    }

    static double NormCdf(double x)
    {
        double t = 1.0 / (1.0 + 0.2316419 * Math.Abs(x));
        double d = 0.3989422804 * Math.Exp(-x * x / 2.0);
        double p = d * t * (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
        return x >= 0 ? 1.0 - p : p;
    }

    static Dictionary<string, object> ComputeCscvPboAndDsr(List<List<double>> variantDailyRets, double annFactor, int bestIdx)
    {
        int m = variantDailyRets.Count;
        int T = variantDailyRets.Min(x => x.Count);
        int S = 10;
        int segLen = T / S;

        // Precompute segment sums/sumsq per variant
        var segSharpe = new double[m, S];
        var fullSharpes = new double[m];
        for (int v = 0; v < m; v++)
        {
            var r = variantDailyRets[v];
            double mean = r.Take(T).Average();
            double std = Math.Sqrt(r.Take(T).Select(x => (x - mean) * (x - mean)).Average());
            fullSharpes[v] = std > 1e-12 ? (mean / std) * Math.Sqrt(annFactor) : 0.0;
        }

        // Exact C(10,5)=252 combinations
        int totalComb = 0, pboCount = 0;
        for (int mask = 0; mask < (1 << S); mask++)
        {
            int bits = 0;
            for (int b = 0; b < S; b++) if (((mask >> b) & 1) == 1) bits++;
            if (bits != S / 2) continue;
            totalComb++;

            var isSr = new double[m];
            var oosSr = new double[m];
            for (int v = 0; v < m; v++)
            {
                var r = variantDailyRets[v];
                double sIs = 0, sqIs = 0, sOos = 0, sqOos = 0;
                int cIs = 0, cOos = 0;
                for (int seg = 0; seg < S; seg++)
                {
                    bool inIs = ((mask >> seg) & 1) == 1;
                    int a = seg * segLen, e = a + segLen;
                    for (int k = a; k < e; k++)
                    {
                        double x = r[k];
                        if (inIs) { sIs += x; sqIs += x * x; cIs++; }
                        else { sOos += x; sqOos += x * x; cOos++; }
                    }
                }
                double mIs = sIs / cIs, vIs = Math.Max(1e-18, sqIs / cIs - mIs * mIs);
                double mOos = sOos / cOos, vOos = Math.Max(1e-18, sqOos / cOos - mOos * mOos);
                isSr[v] = mIs / Math.Sqrt(vIs);
                oosSr[v] = mOos / Math.Sqrt(vOos);
            }

            int bestIs = 0;
            for (int v = 1; v < m; v++) if (isSr[v] > isSr[bestIs]) bestIs = v;
            int rankOos = 1;
            for (int v = 0; v < m; v++) if (oosSr[v] < oosSr[bestIs]) rankOos++;
            double relRank = (double)rankOos / (m + 1.0);
            if (relRank <= 0.5) pboCount++;
        }

        // DSR (Bailey & Lopez de Prado 2014)
        double meanSr = fullSharpes.Average();
        double varSr = fullSharpes.Select(x => (x - meanSr) * (x - meanSr)).Average();
        double stdSr = Math.Sqrt(Math.Max(1e-12, varSr));
        double euler = 0.5772156649;
        // Expected max Sharpe under null across m trials
        double z1 = Math.Sqrt(2.0 * Math.Log(Math.Max(2, m)));
        double sr0 = stdSr * ((1.0 - euler) * z1 + euler * Math.Sqrt(2.0 * Math.Log(Math.Max(2, m) * Math.E)));
        var bestR = variantDailyRets[bestIdx].Take(T).ToArray();
        double bm = bestR.Average();
        double bs = Math.Sqrt(bestR.Select(x => (x - bm) * (x - bm)).Average());
        double skew = bestR.Select(x => Math.Pow((x - bm) / Math.Max(1e-12, bs), 3)).Average();
        double kurt = bestR.Select(x => Math.Pow((x - bm) / Math.Max(1e-12, bs), 4)).Average();
        double srBest = fullSharpes[bestIdx];
        double srBestDaily = srBest / Math.Sqrt(annFactor);
        double sr0Daily = sr0 / Math.Sqrt(annFactor);
        double denom = Math.Sqrt(Math.Max(1e-12, 1.0 - skew * srBestDaily + ((kurt - 1.0) / 4.0) * srBestDaily * srBestDaily));
        double dsrZ = ((srBestDaily - sr0Daily) * Math.Sqrt(T - 1.0)) / denom;
        double dsrPct = NormCdf(dsrZ) * 100.0;

        return new Dictionary<string, object>
        {
            { "variantsN", m },
            { "segmentsS", S },
            { "combinations", totalComb },
            { "pboPct", Math.Round(100.0 * pboCount / totalComb, 1) },
            { "sharpeStd", Math.Round(stdSr, 3) },
            { "bestSharpe", Math.Round(srBest, 2) },
            { "expectedMaxNullSharpe", Math.Round(sr0, 2) },
            { "dsrPct", Math.Round(dsrPct, 1) }
        };
    }

    public static string RunAll(string longDir, string auditDir)
    {
        var core6Names = new[] { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "LINKUSDT", "SUIUSDT" };
        var all10Names = new[] { "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "LINKUSDT", "SUIUSDT", "XRPUSDT", "ADAUSDT", "DOGEUSDT", "AVAXUSDT" };
        var oos18Names = new[] { "BTCUSDT", "ETHUSDT", "BNBUSDT", "LINKUSDT", "XRPUSDT", "ADAUSDT", "LTCUSDT", "TRXUSDT", "XLMUSDT", "ETCUSDT" };

        // Helper to build BTC daily benchmark
        Func<string, Tuple<Bar[], double[], int[]>> buildBtcDaily = (btcCsv) =>
        {
            var b4 = Load4H(btcCsv);
            var dList = new List<Bar>();
            for (int i = 0; i < b4.Length; i++)
            {
                var b = b4[i];
                if (dList.Count == 0 || dList[dList.Count - 1].utcKey != b.utcKey) dList.Add(b);
                else { var last = dList[dList.Count - 1]; last.h = Math.Max(last.h, b.h); last.l = Math.Min(last.l, b.l); last.c = b.c; last.v += b.v; dList[dList.Count - 1] = last; }
            }
            var db = dList.ToArray();
            var r63 = new double[db.Length];
            var keys = new int[db.Length];
            for (int i = 0; i < db.Length; i++)
            {
                keys[i] = db[i].utcKey;
                r63[i] = (i >= 63 && db[i - 63].c > 0) ? (db[i].c / db[i - 63].c - 1.0) : double.NaN;
            }
            return Tuple.Create(db, r63, keys);
        };

        var btc21 = buildBtcDaily(Path.Combine(longDir, "crypto_BTCUSDT_4h.csv"));
        var all10 = new List<SymData>();
        foreach (var s in all10Names)
            all10.Add(PrepareSym(s, Path.Combine(longDir, "crypto_" + s + "_4h.csv"), Path.Combine(auditDir, "funding_" + s + ".csv"), btc21.Item1, btc21.Item2, btc21.Item3));
        var core6 = all10.Where(x => core6Names.Contains(x.sym)).ToList();
        var exSol5 = core6.Where(x => x.sym != "SOLUSDT").ToList();

        long s21 = new DateTimeOffset(2021, 8, 1, 0, 0, 0, TimeSpan.Zero).ToUnixTimeMilliseconds();
        long e26 = new DateTimeOffset(2026, 12, 4, 0, 0, 0, TimeSpan.Zero).ToUnixTimeMilliseconds();

        // Part A: Exact 1.43% + 0.714/3.0 + 40% live tier certification
        var tierCfgs = new[]
        {
            new SimCfg { id="LIVE_143_NOBRK", label="现网1.43%(0.714/3.0) 无熔断", riskPct=0.0143, maxSinglePct=0.714, maxTotalLev=3.0, breakerDdPct=0.0 },
            new SimCfg { id="LIVE_143_BRK40", label="现网1.43%(0.714/3.0) 40%锁存熔断", riskPct=0.0143, maxSinglePct=0.714, maxTotalLev=3.0, breakerDdPct=0.40 },
            new SimCfg { id="LIVE_143_BRK35", label="现网1.43%(0.714/3.0) 35%锁存熔断", riskPct=0.0143, maxSinglePct=0.714, maxTotalLev=3.0, breakerDdPct=0.35 },
            new SimCfg { id="STD_107_BRK35",  label="稳健1.07%(0.535/2.5) 35%锁存熔断", riskPct=0.0107, maxSinglePct=0.535, maxTotalLev=2.5, breakerDdPct=0.35 },
            new SimCfg { id="STD_100_BRK35",  label="标准1.00%(0.50/2.0) 35%锁存熔断", riskPct=0.0100, maxSinglePct=0.50, maxTotalLev=2.0, breakerDdPct=0.35 }
        };
        var partA = new List<object>();
        foreach (var c in tierCfgs)
        {
            var r = RunSim(core6, c, s21, e26);
            var bs = BlockBootstrap(r.dailyRets, 10000, 1825, 30, 42);
            partA.Add(new Dictionary<string, object>
            {
                { "id", r.id }, { "label", r.label }, { "trades", r.trades }, { "posYears", r.posYears },
                { "wr", r.wr }, { "pf", r.pf }, { "retPct", r.retPct }, { "cagrPct", r.cagrPct },
                { "maxDdPct", r.maxDdPct }, { "calmar", r.calmar }, { "sharpe", r.sharpe },
                { "avgLev", r.avgLev }, { "maxLev", r.maxLev }, { "breakerTrips", r.breakerTrips },
                { "totalFundingUsd", r.totalFundingUsd }, { "yearlyRet", r.yearlyRet }, { "bootstrap5y", bs }
            });
        }

        // Part B: Point-in-Time dynamic Top-6 selection (2021-2026 & 2018-2021)
        var pit21Top6 = RunSim(all10, new SimCfg { id="PIT21_TOP6_143", label="2021-26 按时点季度Top6(1.43%)", riskPct=0.0143, maxSinglePct=0.714, maxTotalLev=3.0, pitTop6=true }, s21, e26);
        var all10Res  = RunSim(all10, new SimCfg { id="ALL10_21_143",   label="2021-26 全10币自然排槽(1.43%)", riskPct=0.0143, maxSinglePct=0.714, maxTotalLev=3.0, pitTop6=false }, s21, e26);
        var core6Res  = RunSim(core6, new SimCfg { id="STATIC_C6_143",  label="2021-26 静态核心6币(1.43%)", riskPct=0.0143, maxSinglePct=0.714, maxTotalLev=3.0, pitTop6=false }, s21, e26);
        var exSolRes  = RunSim(exSol5, new SimCfg { id="EX_SOL5_143",   label="2021-26 剔除SOL核心5币(1.43%)", riskPct=0.0143, maxSinglePct=0.714, maxTotalLev=3.0, pitTop6=false }, s21, e26);

        var btc18 = buildBtcDaily(Path.Combine(auditDir, "oos18_BTCUSDT_4h.csv"));
        var oos18 = new List<SymData>();
        foreach (var s in oos18Names)
            oos18.Add(PrepareSym(s, Path.Combine(auditDir, "oos18_" + s + "_4h.csv"), "", btc18.Item1, btc18.Item2, btc18.Item3));
        long s18 = new DateTimeOffset(2018, 6, 1, 0, 0, 0, TimeSpan.Zero).ToUnixTimeMilliseconds();
        long e21 = new DateTimeOffset(2021, 7, 31, 23, 59, 59, TimeSpan.Zero).ToUnixTimeMilliseconds();
        var pit18Top6 = RunSim(oos18, new SimCfg { id="PIT18_TOP6_100", label="2018-21 样本外按时点Top6(1.00%)", riskPct=0.01, maxSinglePct=0.50, maxTotalLev=2.0, useRealFunding=false, pitTop6=true }, s18, e21);
        var all18Res  = RunSim(oos18, new SimCfg { id="ALL18_10_100",   label="2018-21 样本外全10老币(1.00%)", riskPct=0.01, maxSinglePct=0.50, maxTotalLev=2.0, useRealFunding=false, pitTop6=false }, s18, e21);

        Func<SimRes, Dictionary<string, object>> packPit = (r) => new Dictionary<string, object>
        {
            { "id", r.id }, { "label", r.label }, { "trades", r.trades }, { "posYears", r.posYears },
            { "wr", r.wr }, { "pf", r.pf }, { "retPct", r.retPct }, { "cagrPct", r.cagrPct },
            { "maxDdPct", r.maxDdPct }, { "calmar", r.calmar }, { "sharpe", r.sharpe },
            { "avgLev", r.avgLev }, { "maxLev", r.maxLev }, { "yearlyRet", r.yearlyRet },
            { "samplePitQuarters", r.pitSnapshots.Count > 0 ? r.pitSnapshots.Take(6).ToDictionary(k => k.Key, v => v.Value) : new Dictionary<string, List<string>>() }
        };

        // Part C: Reproducible CSCV-PBO & DSR across N=18 V7 variants
        var varRets = new List<List<double>>();
        int champIdx = 0, vi = 0;
        foreach (double vm in new[] { 1.0, 1.2, 1.4 })
            foreach (double tr in new[] { 3.0, 3.5, 4.0 })
                foreach (bool wk in new[] { false, true })
                {
                    if (Math.Abs(vm - 1.2) < 1e-6 && Math.Abs(tr - 3.5) < 1e-6 && wk) champIdx = vi;
                    var vr = RunSim(core6, new SimCfg { id="V_" + vi, label="V", riskPct=0.01, maxSinglePct=0.50, maxTotalLev=2.0, dcVolMult=vm, dcTrailAtr=tr, blockWeekend=wk }, s21, e26);
                    varRets.Add(vr.dailyRets);
                    vi++;
                }
        var pboDsr = ComputeCscvPboAndDsr(varRets, 365.0, champIdx);

        var outObj = new Dictionary<string, object>
        {
            { "generatedAtUtc", DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ") },
            { "lookaheadViolations", LookaheadViolations },
            { "partA_liveTier143Cert", partA },
            { "partB_pitDynamicUniverse", new[] { packPit(core6Res), packPit(pit21Top6), packPit(all10Res), packPit(exSolRes), packPit(pit18Top6), packPit(all18Res) } },
            { "partC_cscvPboAndDsr", pboDsr }
        };
        var ser = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        return ser.Serialize(outObj);
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies @("System.Web.Extensions") -Language CSharp
$jsonStr = [CryptoV7PitAnd143Engine]::RunAll($LongDir, $AuditDir)
[System.IO.File]::WriteAllText($OutJson, $jsonStr, [System.Text.UTF8Encoding]::new($false))
Write-Output ("✅ 加密 V7 现网1.43%档认证 + PIT动态选池 + CSCV-PBO/DSR 完成 -> {0}" -f $OutJson)
$obj = $jsonStr | ConvertFrom-Json
Write-Output ("零未来函数违规数: {0}" -f $obj.lookaheadViolations)
Write-Output "=== Part A: 现网档位认证 (2021-2026) ==="
foreach ($a in $obj.partA_liveTier143Cert) {
    Write-Output ("  {0,-28} | 收益={1,7}% | 年化={2,5}% | 回撤={3,5}% | 夏普={4,4} | 峰值杠杆={5,4}x | 触发熔断={6} | P(DD>=40%)={7}%" -f $a.label, $a.retPct, $a.cagrPct, $a.maxDdPct, $a.sharpe, $a.maxLev, $a.breakerTrips, $a.bootstrap5y.probDdGe40Pct)
}
Write-Output "=== Part B: 按时点动态选池对比 ==="
foreach ($b in $obj.partB_pitDynamicUniverse) {
    Write-Output ("  {0,-32} | 笔数={1,4} | 收益={2,7}% | 年化={3,5}% | 回撤={4,5}% | 夏普={5,4} | PF={6,4}" -f $b.label, $b.trades, $b.retPct, $b.cagrPct, $b.maxDdPct, $b.sharpe, $b.pf)
}
Write-Output ("=== Part C: CSCV-PBO={0}% | DSR={1}% | SharpeStd={2} ===" -f $obj.partC_cscvPboAndDsr.pboPct, $obj.partC_cscvPboAndDsr.dsrPct, $obj.partC_cscvPboAndDsr.sharpeStd)
