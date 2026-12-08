# SOP_US_v4 B 1.5% 核卫架构 · 深熊/闲置现金停泊 BOXX / SGOV / SHV / BIL 历史回测认证
# 严格零未来函数（t-1 宏观三态、次日开盘成交、除息日实时扣税、支持 T+1 结算延迟压测与 3 截点物理删未来校验）
# 运行方式：powershell -ExecutionPolicy Bypass -File backtest\run_v4_boxx_cash_cert.ps1

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$BacktestDir = $PSScriptRoot
$DataRoot    = Join-Path $BacktestDir "data"
$MetaPath    = Join-Path $DataRoot "us_v2_expand\meta_37.json"
$TbillDir    = Join-Path $DataRoot "tbill_etf"
$OutJson     = Join-Path $BacktestDir "results_v4_boxx_cash_cert.json"

if (-not (Test-Path $MetaPath)) { throw "未找到元数据: $MetaPath" }
if (-not (Test-Path (Join-Path $TbillDir "BOXX_1d.csv"))) { throw "未找到短债 ETF 数据，请先运行 fetch_tbill_etf_data.ps1" }

$csCode = @'
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Web.Script.Serialization;

public class UsV4BoxxCashCertEngine
{
    public class Bar
    {
        public string DateStr;
        public int Year, YmKey;
        public double Open, High, Low, Close, Dividend, Volume;
    }

    public class UsPre
    {
        public string Symbol, CnName, Cat;
        public List<Bar> Bars;
        public int N;
        public double[] Close, High, Low, Volume, Sma5, Ema20, Ema50, Ema100, Ema200, Atr14, Rsi2, Rsi7, Hh40, VolSma20, MyR63, SpyR63, AtrPct;
        public int[] Regime;
        public Dictionary<string, int> ByDate = new Dictionary<string, int>();
    }

    public class ParkSeries
    {
        public string Ticker;
        public List<Bar> Bars;
        public Dictionary<string, int> ByDate = new Dictionary<string, int>();
    }

    public class TradeRec
    {
        public string Symbol, Eng, EntryDate, ExitDate;
        public double EntryPrice, ExitPrice, Qty, Pnl, GrossR;
    }

    public class OpenPos
    {
        public string Symbol, Eng, EntryDate;
        public int EntryBarIdx, HoldDays;
        public double Qty, EntryPrice, InitialSl, CurSl, TpPrice, PeakFav, RiskDist;
        public bool PendingExit;
    }

    public class Cand
    {
        public string Symbol, Eng, SignalDate;
        public double SignalClose, InitialSl, Atr14, Rs63;
    }

    public class ParkCfg
    {
        public string Id, Label;
        public double RiskPct = 0.015;
        public double MaxSinglePct = 0.50;
        public double MaxTotalLev = 1.0;
        public double DeadbandPct = 0.05;
        public double FeeSide = 0.0005;       // QQQ & 卫星单边 0.05%
        public double CashEarnApr = 0.0;      // 活期生息年化（例如 0.02 / 0.03）
        public string ParkTicker = "";        // "" | "BOXX" | "SGOV" | "SHV" | "BIL"
        public string ParkMode = "NONE";      // "NONE" | "BEAR" (仅深熊) | "ALL_IDLE" (深熊+早警闲置)
        public int ConfirmDays = 5;           // 连续确认天数防抖
        public double ParkFeeSide = 0.00055;  // 停泊 ETF 单边总摩擦（0.05% 费 + ~0.5bps 半点差 = 双边 0.11%）
        public double DivTaxRate = 0.0;       // 股息预扣税（0.0 或 0.30）
        public bool TPlus1Lag = false;        // 卖出停泊 ETF 是否受 T+1 结算延迟限制
        public double MinParkUsd = 100.0;
    }

    public class ParkResult
    {
        public string Id, Label, ParkTicker, ParkMode;
        public int ConfirmDays, Trades, SatEntries, CoreRebals, ParkBuys, ParkSells, ParkDays, T1BlockedBuys;
        public double DivTaxRate, ParkFeeSide, RetPct, CagrPct, MaxDdPct, MaxUwMonths, Calmar, Sharpe;
        public double ParkNetProfitUsd, ParkDivNetUsd, ParkFrictionUsd, CashEarnUsd, AvgParkPct, MaxGrossLev;
        public Dictionary<string, double> YearlyRet = new Dictionary<string, double>();
        public List<TradeRec> TradeList;
        public List<Tuple<string, double>> DailyEq;
    }

    static List<Bar> LoadUsCsv(string path, string truncateDate)
    {
        var list = new List<Bar>(3000);
        var epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
        using (var sr = new StreamReader(path))
        {
            sr.ReadLine();
            string line;
            while ((line = sr.ReadLine()) != null)
            {
                if (string.IsNullOrWhiteSpace(line)) continue;
                var p = line.Split(',');
                if (p.Length < 7) continue;
                long ot = long.Parse(p[0], CultureInfo.InvariantCulture);
                var dt = epoch.AddMilliseconds(ot);
                string ds = dt.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
                if (!string.IsNullOrEmpty(truncateDate) && string.CompareOrdinal(ds, truncateDate) > 0) continue;
                double vol = 0.0;
                double.TryParse(p[6], NumberStyles.Any, CultureInfo.InvariantCulture, out vol);
                list.Add(new Bar
                {
                    DateStr = ds,
                    Year = dt.Year,
                    YmKey = dt.Year * 100 + dt.Month,
                    Open = double.Parse(p[2], CultureInfo.InvariantCulture),
                    High = double.Parse(p[3], CultureInfo.InvariantCulture),
                    Low = double.Parse(p[4], CultureInfo.InvariantCulture),
                    Close = double.Parse(p[5], CultureInfo.InvariantCulture),
                    Dividend = 0.0,
                    Volume = vol
                });
            }
        }
        return list;
    }

    static List<Bar> LoadTbillCsv(string path, string truncateDate)
    {
        var list = new List<Bar>(3000);
        using (var sr = new StreamReader(path))
        {
            sr.ReadLine();
            string line;
            while ((line = sr.ReadLine()) != null)
            {
                if (string.IsNullOrWhiteSpace(line)) continue;
                var p = line.Split(',');
                if (p.Length < 8) continue;
                string ds = p[0].Trim();
                if (truncateDate != null && string.CompareOrdinal(ds, truncateDate) > 0) continue;
                list.Add(new Bar
                {
                    DateStr = ds,
                    Year = int.Parse(ds.Substring(0, 4)),
                    YmKey = int.Parse(ds.Substring(0, 4)) * 100 + int.Parse(ds.Substring(5, 2)),
                    Open = double.Parse(p[1], CultureInfo.InvariantCulture),
                    High = double.Parse(p[2], CultureInfo.InvariantCulture),
                    Low = double.Parse(p[3], CultureInfo.InvariantCulture),
                    Close = double.Parse(p[4], CultureInfo.InvariantCulture),
                    Dividend = double.Parse(p[6], CultureInfo.InvariantCulture),
                    Volume = double.Parse(p[7], CultureInfo.InvariantCulture)
                });
            }
        }
        return list;
    }

    // 严格因果 BOXX 10年拼接序列：2023-01-03 起 100% 真实 BOXX OHLCV+分红；此前按前日真实 ^IRX[t-1] - 0.19% 费率合成
    static ParkSeries BuildBoxxStitched(List<Bar> qqqBars, List<Bar> realBoxx, List<Bar> irxBars, string truncateDate)
    {
        var boxxByDate = new Dictionary<string, Bar>();
        foreach (var b in realBoxx) boxxByDate[b.DateStr] = b;
        var irxByDate = new Dictionary<string, double>();
        foreach (var b in irxBars) irxByDate[b.DateStr] = b.Close;

        string realStart = "2023-01-03";
        double anchorPrice = 100.0;
        Bar firstReal = null;
        if (boxxByDate.TryGetValue(realStart, out firstReal)) anchorPrice = firstReal.Open;

        var preDates = qqqBars.Where(b => string.CompareOrdinal(b.DateStr, realStart) < 0 && (truncateDate == null || string.CompareOrdinal(b.DateStr, truncateDate) <= 0))
                              .Select(b => b.DateStr).ToList();

        // 从 realStart 倒推合成 2016~2022 净值，每日增长率严格使用前一日 ^IRX[t-1]（零未来函数）
        var synthBars = new List<Bar>(preDates.Count);
        double[] prevRates = new double[preDates.Count];
        double curIrx = 0.25;
        for (int i = 0; i < preDates.Count; i++)
        {
            prevRates[i] = curIrx;
            double v;
            if (irxByDate.TryGetValue(preDates[i], out v)) curIrx = v;
        }
        double[] px = new double[preDates.Count + 1];
        px[preDates.Count] = anchorPrice;
        for (int i = preDates.Count - 1; i >= 0; i--)
        {
            double netAnn = Math.Max(0.0, prevRates[i] / 100.0 - 0.0019);
            double dailyFactor = Math.Pow(1.0 + netAnn, 1.0 / 252.0);
            px[i] = px[i + 1] / dailyFactor;
        }
        for (int i = 0; i < preDates.Count; i++)
        {
            string ds = preDates[i];
            synthBars.Add(new Bar
            {
                DateStr = ds, Year = int.Parse(ds.Substring(0, 4)),
                YmKey = int.Parse(ds.Substring(0, 4)) * 100 + int.Parse(ds.Substring(5, 2)),
                Open = px[i], High = px[i + 1], Low = px[i], Close = px[i + 1], Dividend = 0.0, Volume = 0.0
            });
        }
        foreach (var b in realBoxx)
        {
            if (string.CompareOrdinal(b.DateStr, realStart) >= 0) synthBars.Add(b);
        }
        var ps = new ParkSeries { Ticker = "BOXX", Bars = synthBars };
        for (int i = 0; i < synthBars.Count; i++) ps.ByDate[synthBars[i].DateStr] = i;
        return ps;
    }

    static double[] CalcSma(double[] arr, int len)
    {
        int n = arr.Length; var res = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i < len - 1) { res[i] = double.NaN; continue; }
            double s = 0; for (int k = i - len + 1; k <= i; k++) s += arr[k];
            res[i] = s / len;
        }
        return res;
    }

    static double[] CalcEma(double[] arr, int len)
    {
        int n = arr.Length; var res = new double[n];
        double k = 2.0 / (len + 1.0), sum = 0; bool init = false;
        for (int i = 0; i < n; i++)
        {
            if (double.IsNaN(arr[i])) { res[i] = double.NaN; continue; }
            if (!init)
            {
                sum += arr[i];
                if (i == len - 1) { res[i] = sum / len; init = true; } else res[i] = double.NaN;
            }
            else res[i] = arr[i] * k + res[i - 1] * (1.0 - k);
        }
        return res;
    }

    static double[] CalcAtr(List<Bar> bars, int len)
    {
        int n = bars.Count; var tr = new double[n]; var res = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i == 0) tr[i] = bars[i].High - bars[i].Low;
            else
            {
                double hl = bars[i].High - bars[i].Low;
                double hc = Math.Abs(bars[i].High - bars[i - 1].Close);
                double lc = Math.Abs(bars[i].Low - bars[i - 1].Close);
                tr[i] = Math.Max(hl, Math.Max(hc, lc));
            }
            if (i < len - 1) res[i] = double.NaN;
            else if (i == len - 1) { double s = 0; for (int k = 0; k < len; k++) s += tr[k]; res[i] = s / len; }
            else res[i] = (res[i - 1] * (len - 1) + tr[i]) / len;
        }
        return res;
    }

    static double[] CalcRsi(double[] close, int len)
    {
        int n = close.Length; var res = new double[n];
        double avgG = 0, avgL = 0;
        for (int i = 0; i < n; i++)
        {
            if (i == 0) { res[i] = double.NaN; continue; }
            double chg = close[i] - close[i - 1];
            double g = chg > 0 ? chg : 0.0, l = chg < 0 ? -chg : 0.0;
            if (i < len) { avgG += g; avgL += l; res[i] = double.NaN; }
            else if (i == len)
            {
                avgG = (avgG + g) / len; avgL = (avgL + l) / len;
                res[i] = avgL == 0 ? 100.0 : (100.0 - 100.0 / (1.0 + avgG / avgL));
            }
            else
            {
                avgG = (avgG * (len - 1) + g) / len; avgL = (avgL * (len - 1) + l) / len;
                res[i] = avgL == 0 ? 100.0 : (100.0 - 100.0 / (1.0 + avgG / avgL));
            }
        }
        return res;
    }

    static double[] CalcHighestPrev(double[] arr, int len)
    {
        int n = arr.Length; var res = new double[n];
        for (int i = 0; i < n; i++)
        {
            if (i < len) { res[i] = double.NaN; continue; }
            double mx = double.MinValue; for (int k = i - len; k < i; k++) if (arr[k] > mx) mx = arr[k];
            res[i] = mx;
        }
        return res;
    }

    static double[] AlignByDate(List<Bar> targetBars, List<Bar> srcBars, double[] srcVals)
    {
        var map = new Dictionary<string, double>(srcBars.Count);
        for (int i = 0; i < srcBars.Count; i++) if (!double.IsNaN(srcVals[i])) map[srcBars[i].DateStr] = srcVals[i];
        var res = new double[targetBars.Count];
        double last = double.NaN;
        for (int i = 0; i < targetBars.Count; i++)
        {
            double v;
            if (map.TryGetValue(targetBars[i].DateStr, out v)) { last = v; res[i] = v; }
            else res[i] = last;
        }
        return res;
    }

    static Tuple<List<UsPre>, UsPre, Dictionary<string, ParkSeries>> BuildAllData(string dataRoot, string metaPath, string tbillDir, string truncateDate)
    {
        var ser = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        var meta = ser.Deserialize<Dictionary<string, object>>(File.ReadAllText(metaPath));
        var items = (ArrayList)meta["items"];

        List<Bar> qqqBars = null, spyBars = null, vixBars = null;
        var vixObj = (Dictionary<string, object>)meta["vix"];
        vixBars = LoadUsCsv(Path.Combine(dataRoot, Path.Combine((string)vixObj["dir"], (string)vixObj["csv"])), truncateDate);
        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"];
            string p = Path.Combine(dataRoot, Path.Combine((string)it["dir"], (string)it["csv"]));
            if (sym == "QQQUSDT") qqqBars = LoadUsCsv(p, truncateDate);
            else if (sym == "SPYUSDT") spyBars = LoadUsCsv(p, truncateDate);
        }

        var qClose = qqqBars.Select(b => b.Close).ToArray();
        var qE50 = CalcEma(qClose, 50);
        var qE200 = CalcEma(qClose, 200);
        var vClose = vixBars.Select(b => b.Close).ToArray();
        var vAligned = AlignByDate(qqqBars, vixBars, vClose);
        var qReg = new double[qqqBars.Count];
        for (int i = 0; i < qqqBars.Count; i++)
        {
            if (double.IsNaN(qE50[i]) || double.IsNaN(qE200[i])) { qReg[i] = 2; continue; }
            bool bear = (qClose[i] < qE200[i] && qE50[i] < qE200[i]);
            bool vHigh = !double.IsNaN(vAligned[i]) && vAligned[i] >= 28.0;
            bool sbull = (qClose[i] > qE50[i] && qE50[i] > qE200[i] && !vHigh);
            qReg[i] = bear ? -1 : (sbull ? 2 : 1);
        }
        var sClose = spyBars.Select(b => b.Close).ToArray();
        var sR63 = new double[spyBars.Count];
        for (int i = 0; i < spyBars.Count; i++) sR63[i] = (i >= 63 && sClose[i - 63] > 0) ? (sClose[i] / sClose[i - 63] - 1.0) : double.NaN;

        var pres = new List<UsPre>();
        UsPre qqqPre = null;
        foreach (Dictionary<string, object> it in items)
        {
            string sym = (string)it["symbol"], cn = (string)it["cnName"], cat = (string)it["cat"];
            if (cat == "etf_inv" || cat == "gold") continue;
            string p = Path.Combine(dataRoot, Path.Combine((string)it["dir"], (string)it["csv"]));
            var bars = LoadUsCsv(p, truncateDate); int n = bars.Count;
            var cl = bars.Select(b => b.Close).ToArray();
            var hi = bars.Select(b => b.High).ToArray();
            var lo = bars.Select(b => b.Low).ToArray();
            var vl = bars.Select(b => b.Volume).ToArray();
            var atr = CalcAtr(bars, 14);
            var atrPct = new double[n]; var myR63 = new double[n];
            var byDate = new Dictionary<string, int>(n);
            for (int i = 0; i < n; i++)
            {
                byDate[bars[i].DateStr] = i;
                atrPct[i] = (!double.IsNaN(atr[i]) && cl[i] > 0) ? (atr[i] / cl[i]) : 0.0;
                myR63[i] = (i >= 63 && cl[i - 63] > 0) ? (cl[i] / cl[i - 63] - 1.0) : double.NaN;
            }
            var regD = AlignByDate(bars, qqqBars, qReg);
            var regI = new int[n];
            for (int i = 0; i < n; i++) regI[i] = double.IsNaN(regD[i]) ? 2 : (int)Math.Round(regD[i]);
            var pre = new UsPre
            {
                Symbol = sym, CnName = cn, Cat = cat, Bars = bars, N = n,
                Close = cl, High = hi, Low = lo, Volume = vl,
                Sma5 = CalcSma(cl, 5), Ema20 = CalcEma(cl, 20), Ema50 = CalcEma(cl, 50),
                Ema100 = CalcEma(cl, 100), Ema200 = CalcEma(cl, 200),
                Atr14 = atr, Rsi2 = CalcRsi(cl, 2), Rsi7 = CalcRsi(cl, 7),
                Hh40 = CalcHighestPrev(hi, 40), VolSma20 = CalcSma(vl, 20),
                MyR63 = myR63, SpyR63 = AlignByDate(bars, spyBars, sR63), AtrPct = atrPct, Regime = regI,
                ByDate = byDate
            };
            pres.Add(pre);
            if (sym == "QQQUSDT") qqqPre = pre;
        }

        var parkMap = new Dictionary<string, ParkSeries>();
        var realBoxx = LoadTbillCsv(Path.Combine(tbillDir, "BOXX_1d.csv"), truncateDate);
        var irxBars  = LoadTbillCsv(Path.Combine(tbillDir, "IRX_1d.csv"), truncateDate);
        parkMap["BOXX"] = BuildBoxxStitched(qqqBars, realBoxx, irxBars, truncateDate);

        foreach (string tk in new[] { "SGOV", "SHV", "BIL" })
        {
            var bs = LoadTbillCsv(Path.Combine(tbillDir, tk + "_1d.csv"), truncateDate);
            var ps = new ParkSeries { Ticker = tk, Bars = bs };
            for (int i = 0; i < bs.Count; i++) ps.ByDate[bs[i].DateStr] = i;
            parkMap[tk] = ps;
        }

        return Tuple.Create(pres, qqqPre, parkMap);
    }

    static ParkResult RunDailyMtm(ParkCfg cfg, List<UsPre> pres, UsPre qqqPre, Dictionary<string, ParkSeries> parkMap, string startDate, string endDate)
    {
        var preMap = pres.ToDictionary(x => x.Symbol, x => x);
        var dates = qqqPre.Bars.Where(b => string.CompareOrdinal(b.DateStr, startDate) >= 0 && string.CompareOrdinal(b.DateStr, endDate) <= 0)
                               .Select(b => b.DateStr).ToList();
        ParkSeries parkSer = (!string.IsNullOrEmpty(cfg.ParkTicker) && parkMap.ContainsKey(cfg.ParkTicker)) ? parkMap[cfg.ParkTicker] : null;

        double cash = 10000.0;
        double unsettledCash = 0.0; // T+1 压测时卖出停泊 ETF 的在途资金
        double coreQty = 0.0;
        double parkQty = 0.0;

        var openMap = new Dictionary<string, OpenPos>();
        var pendingCands = new List<Cand>();
        var lastSigIdx = new Dictionary<string, int>();
        var trades = new List<TradeRec>();
        var dailyEq = new List<Tuple<string, double>>();
        var yearEndEq = new Dictionary<int, double>();

        int lastMacroRegime = 2;
        int consecBear = 0, consecNonBull = 0;
        int firstQIdx = qqqPre.ByDate[dates[0]];
        if (firstQIdx > 0)
        {
            lastMacroRegime = qqqPre.Regime[firstQIdx - 1];
            if (lastMacroRegime <= 0) consecBear = 1;
            if (lastMacroRegime < 2) consecNonBull = 1;
        }

        int satEntries = 0, coreRebals = 0, parkBuys = 0, parkSells = 0, parkDays = 0, t1Blocked = 0;
        double parkFriction = 0.0, parkDivNet = 0.0, parkCashSpent = 0.0, parkCashRecv = 0.0, cashEarnTotal = 0.0;
        double peakEq = 10000.0, maxDd = 0.0, sumParkPct = 0.0, maxLev = 0.0;
        int daysCount = 0;
        double lastParkPx = 100.0;

        foreach (var d in dates)
        {
            // 0) 解锁前一日 T+1 未结算现金 + 现金活期利息
            if (unsettledCash > 0.0)
            {
                cash += unsettledCash;
                unsettledCash = 0.0;
            }
            if (cfg.CashEarnApr > 0.0 && cash > 0.0)
            {
                double earn = cash * (cfg.CashEarnApr / 252.0);
                cash += earn;
                cashEarnTotal += earn;
            }

            int qIdx = qqqPre.ByDate[d];
            var qBar = qqqPre.Bars[qIdx];
            Bar pBar = null;
            int pIdx;
            if (parkSer != null && parkSer.ByDate.TryGetValue(d, out pIdx))
            {
                pBar = parkSer.Bars[pIdx];
                lastParkPx = pBar.Close;
            }

            // 0b) 停泊 ETF 除息日派息入账（严格扣除预扣税）
            if (parkQty > 0.0 && pBar != null && pBar.Dividend > 0.0)
            {
                double dvNet = parkQty * pBar.Dividend * (1.0 - cfg.DivTaxRate);
                cash += dvNet;
                parkDivNet += dvNet;
            }

            // --- MORNING 09:32 ET (OPEN) ---
            // 1) Engine C pending exits at open
            var cExits = openMap.Values.Where(p => p.PendingExit).ToList();
            foreach (var p in cExits)
            {
                var pre = preMap[p.Symbol];
                int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                double exPx = pre.Bars[bi].Open;
                double gross = p.Qty * (exPx - p.EntryPrice);
                double fee = p.Qty * exPx * cfg.FeeSide;
                cash += p.Qty * exPx - fee;
                trades.Add(new TradeRec { Symbol = p.Symbol, Eng = p.Eng, EntryDate = p.EntryDate, ExitDate = d, EntryPrice = p.EntryPrice, ExitPrice = exPx, Qty = p.Qty, Pnl = gross - p.Qty * (p.EntryPrice + exPx) * cfg.FeeSide, GrossR = (exPx - p.EntryPrice) / p.RiskDist });
                openMap.Remove(p.Symbol);
            }

            // 2) Core bear shield liquidation at open (using T-1 lastMacroRegime)
            double shieldFrac = lastMacroRegime == 2 ? 1.0 : (lastMacroRegime == 1 ? 0.5 : 0.0);
            if (shieldFrac <= 0.0 && coreQty > 0.0)
            {
                double fee = coreQty * qBar.Open * cfg.FeeSide;
                cash += coreQty * qBar.Open - fee;
                coreQty = 0.0;
                coreRebals++;
            }

            // Helper: 卖出停泊 ETF（支持 T+1 结算延迟压测）
            Action<double> sellParkUsd = (double needUsd) =>
            {
                if (parkQty <= 0.0 || pBar == null || pBar.Open <= 0.0) return;
                double qSell = Math.Min(parkQty, (needUsd / pBar.Open) / (1.0 - cfg.ParkFeeSide));
                if (qSell * pBar.Open < cfg.MinParkUsd && qSell < parkQty * 0.99) return;
                if (parkQty - qSell < 1e-6) qSell = parkQty;
                double gross = qSell * pBar.Open;
                double fee = gross * cfg.ParkFeeSide;
                double net = gross - fee;
                parkQty -= qSell;
                if (parkQty < 1e-8) parkQty = 0.0;
                parkFriction += fee;
                parkCashRecv += net;
                parkSells++;
                if (cfg.TPlus1Lag) unsettledCash += net;
                else cash += net;
            };

            // 若大盘脱离停泊区间（如强牛恢复或 BEAR 模式退出深熊），在开盘先释放停泊 ETF 现金
            bool wantParkBear = (cfg.ParkMode == "BEAR" && lastMacroRegime <= 0 && consecBear >= cfg.ConfirmDays);
            bool wantParkAll  = (cfg.ParkMode == "ALL_IDLE" && lastMacroRegime < 2 && consecNonBull >= cfg.ConfirmDays);
            bool parkActiveNow = (parkSer != null) && (wantParkBear || wantParkAll);

            if (!parkActiveNow && parkQty > 0.0 && pBar != null)
            {
                sellParkUsd(parkQty * pBar.Open * 2.0);
            }

            // 3) Pending satellite entries at open (ranked by RS63, satellite-first cash trim from QQQ / Park ETF)
            if (pendingCands.Count > 0)
            {
                pendingCands.Sort((a, b) => b.Rs63.CompareTo(a.Rs63));
                int capA = 4, capC = 2;
                foreach (var cand in pendingCands)
                {
                    if (openMap.ContainsKey(cand.Symbol) || openMap.Count >= 8) continue;
                    int cA = 0, cC = 0;
                    foreach (var op in openMap.Values) { if (op.Eng == "A") cA++; else cC++; }
                    if (cand.Eng == "A" && cA >= capA) continue;
                    if (cand.Eng == "C" && cC >= capC) continue;

                    var pre = preMap[cand.Symbol];
                    int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                    double openPx = pre.Bars[bi].Open;
                    double sd = openPx - cand.InitialSl;
                    if (sd <= 0.0 || sd < 0.5 * cand.Atr14 || sd > 5.0 * cand.Atr14) continue;

                    double satValOpen = 0.0;
                    foreach (var op in openMap.Values)
                    {
                        var opPre = preMap[op.Symbol];
                        int obi;
                        double opPx = opPre.ByDate.TryGetValue(d, out obi) ? opPre.Bars[obi].Open : op.EntryPrice;
                        satValOpen += op.Qty * opPx;
                    }
                    double coreValOpen = coreQty * qBar.Open;
                    double parkValOpen = (pBar != null) ? (parkQty * pBar.Open) : (parkQty * lastParkPx);
                    double eqOpen = cash + unsettledCash + satValOpen + coreValOpen + parkValOpen;

                    double rUsd = eqOpen * cfg.RiskPct;
                    double rawNot = (rUsd / sd) * openPx;
                    double capSingle = eqOpen * cfg.MaxSinglePct;
                    double capPort = Math.Max(0.0, eqOpen * cfg.MaxTotalLev - satValOpen);
                    double targetNot = Math.Min(rawNot, Math.Min(capSingle, capPort));
                    if (targetNot < 20.0) continue;

                    double needCash = targetNot * (1.0 + cfg.FeeSide);
                    if (cash < needCash && coreQty > 0.0)
                    {
                        double deficit = needCash - cash;
                        double sellQty = Math.Min(coreQty, (deficit / qBar.Open) / (1.0 - cfg.FeeSide));
                        double feeSell = sellQty * qBar.Open * cfg.FeeSide;
                        cash += sellQty * qBar.Open - feeSell;
                        coreQty -= sellQty;
                        if (coreQty < 1e-8) coreQty = 0.0;
                        coreRebals++;
                    }
                    if (cash < needCash && parkQty > 0.0)
                    {
                        sellParkUsd(needCash - cash);
                    }
                    if (cash < needCash && unsettledCash > 0.0) t1Blocked++;

                    double maxAffordable = cash / (1.0 + cfg.FeeSide);
                    if (targetNot > maxAffordable) targetNot = maxAffordable;
                    if (targetNot < 20.0) continue;

                    double qty = targetNot / openPx;
                    double feeBuy = targetNot * cfg.FeeSide;
                    cash -= (targetNot + feeBuy);
                    openMap[cand.Symbol] = new OpenPos
                    {
                        Symbol = cand.Symbol, Eng = cand.Eng, EntryDate = d, EntryBarIdx = bi, HoldDays = 0,
                        Qty = qty, EntryPrice = openPx, InitialSl = cand.InitialSl, CurSl = cand.InitialSl,
                        TpPrice = double.NaN, PeakFav = openPx, RiskDist = sd, PendingExit = false
                    };
                    satEntries++;
                }
                pendingCands.Clear();
            }

            // 4) Core sweep rebalance at open (QQQ 5% deadband)
            if (shieldFrac > 0.0)
            {
                double satValOpen = 0.0;
                foreach (var op in openMap.Values)
                {
                    var opPre = preMap[op.Symbol];
                    int obi;
                    double opPx = opPre.ByDate.TryGetValue(d, out obi) ? opPre.Bars[obi].Open : op.EntryPrice;
                    satValOpen += op.Qty * opPx;
                }
                double coreValOpen = coreQty * qBar.Open;
                double parkValOpen = (pBar != null) ? (parkQty * pBar.Open) : (parkQty * lastParkPx);
                double eqOpen = cash + unsettledCash + satValOpen + coreValOpen + parkValOpen;
                double freeBudget = Math.Max(0.0, eqOpen - satValOpen);
                double targetQqq = freeBudget * shieldFrac;
                double diff = targetQqq - coreValOpen;
                bool flipOn = (coreValOpen <= 1e-6) && (targetQqq >= cfg.DeadbandPct * eqOpen);
                bool bigDrift = Math.Abs(diff) >= cfg.DeadbandPct * eqOpen;
                if (flipOn || bigDrift)
                {
                    if (diff > 0.0)
                    {
                        if (cash < diff * (1.0 + cfg.FeeSide) && parkQty > 0.0) sellParkUsd(diff * (1.0 + cfg.FeeSide) - cash);
                        if (cash < diff * (1.0 + cfg.FeeSide) && unsettledCash > 0.0) t1Blocked++;
                        double buyUsd = Math.Min(diff, cash / (1.0 + cfg.FeeSide));
                        if (buyUsd >= 20.0)
                        {
                            coreQty += buyUsd / qBar.Open;
                            cash -= buyUsd * (1.0 + cfg.FeeSide);
                            coreRebals++;
                        }
                    }
                    else if (diff < 0.0 && coreQty > 0.0)
                    {
                        double sellQty = Math.Min(coreQty, (-diff) / qBar.Open);
                        double proceeds = sellQty * qBar.Open;
                        cash += proceeds * (1.0 - cfg.FeeSide);
                        coreQty -= sellQty;
                        if (coreQty < 1e-8) coreQty = 0.0;
                        coreRebals++;
                    }
                }
            }

            // 4b) 若满足停泊条件（连续深熊/早警确认 >= ConfirmDays），将多余闲置现金扫入停泊 ETF
            if (parkActiveNow && pBar != null && pBar.Open > 0.0)
            {
                double buyUsd = cash / (1.0 + cfg.ParkFeeSide);
                if (buyUsd >= cfg.MinParkUsd)
                {
                    double qBuy = buyUsd / pBar.Open;
                    double fee = buyUsd * cfg.ParkFeeSide;
                    parkQty += qBuy;
                    cash -= (buyUsd + fee);
                    parkFriction += fee;
                    parkCashSpent += buyUsd;
                    parkBuys++;
                }
            }

            // --- INTRADAY / POST-CLOSE 16:05 ET ---
            // 5) Check SL/TP hits & post-close trailing/exit management
            var toClose = new List<string>();
            foreach (var kv in openMap)
            {
                var p = kv.Value;
                var pre = preMap[p.Symbol];
                int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                bool isEntryDay = (bi == p.EntryBarIdx);
                var bar = pre.Bars[bi];
                bool closed = false; double exPx = double.NaN;

                if (!isEntryDay)
                {
                    if (bar.Open <= p.CurSl || bar.Low <= p.CurSl)
                    {
                        exPx = (bar.Open <= p.CurSl) ? bar.Open : p.CurSl;
                        closed = true;
                    }
                }
                if (closed)
                {
                    double gross = p.Qty * (exPx - p.EntryPrice);
                    double fee = p.Qty * exPx * cfg.FeeSide;
                    cash += p.Qty * exPx - fee;
                    trades.Add(new TradeRec { Symbol = p.Symbol, Eng = p.Eng, EntryDate = p.EntryDate, ExitDate = d, EntryPrice = p.EntryPrice, ExitPrice = exPx, Qty = p.Qty, Pnl = gross - p.Qty * (p.EntryPrice + exPx) * cfg.FeeSide, GrossR = (exPx - p.EntryPrice) / p.RiskDist });
                    toClose.Add(p.Symbol);
                    continue;
                }

                if (!isEntryDay)
                {
                    p.HoldDays++;
                    if (p.Eng == "A")
                    {
                        double atr = pre.Atr14[bi];
                        if (!double.IsNaN(atr) && atr > 0)
                        {
                            p.PeakFav = Math.Max(p.PeakFav, bar.High);
                            double cnd = p.PeakFav - 3.5 * atr;
                            if (cnd > p.CurSl) p.CurSl = cnd;
                        }
                    }
                    else if (p.Eng == "C")
                    {
                        double sma5 = pre.Sma5[bi];
                        if ((!double.IsNaN(sma5) && bar.Close > sma5) || p.HoldDays >= 10) p.PendingExit = true;
                    }
                }
            }
            foreach (var s in toClose) openMap.Remove(s);

            // 6) Scan new EOD signals (strictly causal bar[bi])
            int regNow = qqqPre.Regime[qIdx];
            lastMacroRegime = regNow;
            consecBear = (regNow <= 0) ? (consecBear + 1) : 0;
            consecNonBull = (regNow < 2) ? (consecNonBull + 1) : 0;

            foreach (var pre in pres)
            {
                if (pre.Symbol == "QQQUSDT") continue;
                int bi; if (!pre.ByDate.TryGetValue(d, out bi)) continue;
                if (openMap.ContainsKey(pre.Symbol)) continue;
                int ls; if (lastSigIdx.TryGetValue(pre.Symbol, out ls) && (bi - ls < 3)) continue;

                bool indOk = !double.IsNaN(pre.Ema200[bi]) && !double.IsNaN(pre.Atr14[bi]) && pre.Atr14[bi] > 0
                             && !double.IsNaN(pre.Hh40[bi]) && !double.IsNaN(pre.Rsi2[bi]) && !double.IsNaN(pre.Sma5[bi]);
                if (!indOk || pre.AtrPct[bi] < 0.025) continue;

                var bar = pre.Bars[bi];
                int reg = pre.Regime[bi];
                bool passA = (reg >= 1), passBC = (reg == 2);
                double myR = pre.MyR63[bi], spR = pre.SpyR63[bi];
                bool rsOk = double.IsNaN(spR) || (!double.IsNaN(myR) && myR >= spR);
                double rsVal = (!double.IsNaN(myR) && !double.IsNaN(spR)) ? (myR - spR) : 0.0;
                bool reg1Ok = (reg != 1) || (rsVal >= 0.15);
                bool volOk = !double.IsNaN(pre.VolSma20[bi]) && pre.VolSma20[bi] > 0 && bar.Volume >= 1.2 * pre.VolSma20[bi];

                bool isEtf = (pre.Cat == "etf_pos");
                bool rawA = (!isEtf) && passA && rsOk && reg1Ok && volOk && (bar.Close > pre.Hh40[bi]) && (bar.Close > pre.Ema100[bi]) && (bar.Close > bar.Open);
                bool rawC = passBC && (bar.Close > pre.Ema200[bi]) && (pre.Rsi2[bi] <= 3.0);

                if (rawA) { lastSigIdx[pre.Symbol] = bi; pendingCands.Add(new Cand { Symbol = pre.Symbol, Eng = "A", SignalDate = d, SignalClose = bar.Close, InitialSl = bar.Close - 2.0 * pre.Atr14[bi], Atr14 = pre.Atr14[bi], Rs63 = rsVal }); }
                else if (rawC) { lastSigIdx[pre.Symbol] = bi; pendingCands.Add(new Cand { Symbol = pre.Symbol, Eng = "C", SignalDate = d, SignalClose = bar.Close, InitialSl = bar.Close - 3.0 * pre.Atr14[bi], Atr14 = pre.Atr14[bi], Rs63 = rsVal }); }
            }

            // 7) Daily Close MTM
            double satValClose = 0.0;
            foreach (var op in openMap.Values)
            {
                var opPre = preMap[op.Symbol];
                int obi;
                double opPx = opPre.ByDate.TryGetValue(d, out obi) ? opPre.Bars[obi].Close : op.EntryPrice;
                satValClose += op.Qty * opPx;
            }
            double coreValClose = coreQty * qBar.Close;
            double parkValClose = (pBar != null) ? (parkQty * pBar.Close) : (parkQty * lastParkPx);
            if (parkQty > 0.0) parkDays++;

            double eqClose = cash + unsettledCash + satValClose + coreValClose + parkValClose;
            if (eqClose > peakEq) peakEq = eqClose;
            double dd = peakEq > 0 ? (peakEq - eqClose) / peakEq : 0.0;
            if (dd > maxDd) maxDd = dd;
            double lev = eqClose > 0 ? (satValClose + coreValClose + parkValClose) / eqClose : 0.0;
            if (lev > maxLev) maxLev = lev;
            sumParkPct += eqClose > 0 ? (parkValClose / eqClose) : 0.0;
            daysCount++;

            dailyEq.Add(Tuple.Create(d, eqClose));
            yearEndEq[qBar.Year] = eqClose;
        }

        double finalEq = dailyEq[dailyEq.Count - 1].Item2;
        DateTime d0 = DateTime.ParseExact(dates[0], "yyyy-MM-dd", CultureInfo.InvariantCulture);
        DateTime d1 = DateTime.ParseExact(dates[dates.Count - 1], "yyyy-MM-dd", CultureInfo.InvariantCulture);
        double yrs = Math.Max(0.5, (d1 - d0).TotalDays / 365.25);
        double retPct = (finalEq / 10000.0 - 1.0) * 100.0;
        double cagr = finalEq > 0 ? (Math.Pow(finalEq / 10000.0, 1.0 / yrs) - 1.0) * 100.0 : -100.0;
        double calmar = maxDd > 0.0001 ? (cagr / 100.0) / maxDd : 0.0;
        double sharpe = 0.0;
        if (dailyEq.Count > 20)
        {
            var rets = new List<double>();
            for (int i = 1; i < dailyEq.Count; i++) if (dailyEq[i - 1].Item2 > 0) rets.Add(dailyEq[i].Item2 / dailyEq[i - 1].Item2 - 1.0);
            double mean = rets.Average();
            double sd = Math.Sqrt(rets.Sum(x => (x - mean) * (x - mean)) / (rets.Count - 1));
            if (sd > 0) sharpe = (mean / sd) * Math.Sqrt(252.0);
        }
        double pk = dailyEq[0].Item2; int pkIdx = 0, maxUw = 0;
        for (int i = 1; i < dailyEq.Count; i++)
        {
            if (dailyEq[i].Item2 >= pk) { pk = dailyEq[i].Item2; pkIdx = i; }
            else { int uw = i - pkIdx; if (uw > maxUw) maxUw = uw; }
        }
        var yRet = new Dictionary<string, double>();
        double prevY = 10000.0;
        foreach (int y in yearEndEq.Keys.OrderBy(k => k))
        {
            yRet[y.ToString()] = Math.Round((yearEndEq[y] / prevY - 1.0) * 100.0, 1);
            prevY = yearEndEq[y];
        }
        double parkNetProfit = (parkCashRecv + (parkQty * lastParkPx) + parkDivNet) - parkCashSpent;

        return new ParkResult
        {
            Id = cfg.Id, Label = cfg.Label, ParkTicker = cfg.ParkTicker, ParkMode = cfg.ParkMode,
            ConfirmDays = cfg.ConfirmDays, DivTaxRate = cfg.DivTaxRate, ParkFeeSide = cfg.ParkFeeSide,
            Trades = trades.Count, SatEntries = satEntries, CoreRebals = coreRebals,
            ParkBuys = parkBuys, ParkSells = parkSells, ParkDays = parkDays, T1BlockedBuys = t1Blocked,
            RetPct = Math.Round(retPct, 1), CagrPct = Math.Round(cagr, 1), MaxDdPct = Math.Round(maxDd * 100.0, 2),
            MaxUwMonths = Math.Round(maxUw / 21.0, 1), Calmar = Math.Round(calmar, 2), Sharpe = Math.Round(sharpe, 2),
            ParkNetProfitUsd = Math.Round(parkNetProfit, 1), ParkDivNetUsd = Math.Round(parkDivNet, 1),
            ParkFrictionUsd = Math.Round(parkFriction, 1), CashEarnUsd = Math.Round(cashEarnTotal, 1),
            AvgParkPct = daysCount > 0 ? Math.Round(100.0 * sumParkPct / daysCount, 1) : 0.0,
            MaxGrossLev = Math.Round(maxLev, 4), YearlyRet = yRet, TradeList = trades, DailyEq = dailyEq
        };
    }

    static Dictionary<string, object> Strip(ParkResult r)
    {
        return new Dictionary<string, object>
        {
            { "id", r.Id }, { "label", r.Label }, { "ticker", r.ParkTicker }, { "mode", r.ParkMode },
            { "confirmDays", r.ConfirmDays }, { "divTaxRate", r.DivTaxRate }, { "trades", r.Trades },
            { "parkBuys", r.ParkBuys }, { "parkSells", r.ParkSells }, { "parkDays", r.ParkDays },
            { "t1BlockedBuys", r.T1BlockedBuys }, { "retPct", r.RetPct }, { "cagrPct", r.CagrPct },
            { "maxDdPct", r.MaxDdPct }, { "maxUwMonths", r.MaxUwMonths }, { "calmar", r.Calmar }, { "sharpe", r.Sharpe },
            { "parkNetProfitUsd", r.ParkNetProfitUsd }, { "parkDivNetUsd", r.ParkDivNetUsd },
            { "parkFrictionUsd", r.ParkFrictionUsd }, { "cashEarnUsd", r.CashEarnUsd },
            { "avgParkPct", r.AvgParkPct }, { "maxGrossLev", r.MaxGrossLev }, { "yearlyRet", r.YearlyRet }
        };
    }

    public static string RunCert(string dataRoot, string metaPath, string tbillDir)
    {
        var full = BuildAllData(dataRoot, metaPath, tbillDir, null);

        var cfgs10y = new[]
        {
            new ParkCfg { Id="BASE_CASH_0", Label="基准 B1.5%（0息现金避险）" },
            new ParkCfg { Id="EARN_2PCT", Label="币安活期生息（2.0%年化·0摩擦）", CashEarnApr=0.02 },
            new ParkCfg { Id="EARN_3PCT", Label="币安活期生息（3.0%年化·0摩擦）", CashEarnApr=0.03 },
            new ParkCfg { Id="BOXX_BEAR_D1", Label="BOXX 仅深熊（1日即进·0.11%摩擦）", ParkTicker="BOXX", ParkMode="BEAR", ConfirmDays=1 },
            new ParkCfg { Id="BOXX_BEAR_D3", Label="BOXX 仅深熊（连续3日·0.11%摩擦）", ParkTicker="BOXX", ParkMode="BEAR", ConfirmDays=3 },
            new ParkCfg { Id="BOXX_BEAR_D5", Label="BOXX 仅深熊（连续5日·0.11%摩擦）", ParkTicker="BOXX", ParkMode="BEAR", ConfirmDays=5 },
            new ParkCfg { Id="BOXX_BEAR_D10", Label="BOXX 仅深熊（连续10日·0.11%摩擦）", ParkTicker="BOXX", ParkMode="BEAR", ConfirmDays=10 },
            new ParkCfg { Id="BOXX_ALL_D5", Label="BOXX 深熊+早警闲钱（连续5日·0.11%摩擦）", ParkTicker="BOXX", ParkMode="ALL_IDLE", ConfirmDays=5 },
            new ParkCfg { Id="BOXX_ALL_D1", Label="BOXX 深熊+早警闲钱（1日即进·0.11%摩擦）", ParkTicker="BOXX", ParkMode="ALL_IDLE", ConfirmDays=1 },
            new ParkCfg { Id="BIL_BEAR_D5_TAX0", Label="BIL 仅深熊（连续5日·免税0%）", ParkTicker="BIL", ParkMode="BEAR", ConfirmDays=5, DivTaxRate=0.0 },
            new ParkCfg { Id="BIL_BEAR_D5_TAX30", Label="BIL 仅深熊（连续5日·扣30%税）", ParkTicker="BIL", ParkMode="BEAR", ConfirmDays=5, DivTaxRate=0.30 },
            new ParkCfg { Id="BIL_ALL_D5_TAX30", Label="BIL 深熊+早警（连续5日·扣30%税）", ParkTicker="BIL", ParkMode="ALL_IDLE", ConfirmDays=5, DivTaxRate=0.30 },
            new ParkCfg { Id="BOXX_BEAR_D5_F2X", Label="压测: BOXX深熊5日（双倍0.22%摩擦）", ParkTicker="BOXX", ParkMode="BEAR", ConfirmDays=5, ParkFeeSide=0.0011 },
            new ParkCfg { Id="BOXX_BEAR_D5_T1LAG", Label="压测: BOXX深熊5日（T+1延迟解锁）", ParkTicker="BOXX", ParkMode="BEAR", ConfirmDays=5, TPlus1Lag=true },
            new ParkCfg { Id="BOXX_ALL_D5_T1LAG", Label="压测: BOXX全闲钱5日（T+1延迟解锁）", ParkTicker="BOXX", ParkMode="ALL_IDLE", ConfirmDays=5, TPlus1Lag=true }
        };

        var res10yFull = new List<ParkResult>();
        foreach (var c in cfgs10y) res10yFull.Add(RunDailyMtm(c, full.Item1, full.Item2, full.Item3, "2017-01-01", "2026-12-31"));

        var base10 = res10yFull[0];
        bool gate0Pass = (base10.Trades == 317 && Math.Abs(base10.RetPct - 1652.9) < 0.2 && Math.Abs(base10.MaxDdPct - 25.68) < 0.05);

        // 纯真实 4 年窗口（2023-01-03 ~ 2026-12-08，BOXX/SGOV/SHV 全真实历史 OHLCV+分红，零合成）
        var cfgs4y = new[]
        {
            new ParkCfg { Id="BASE_CASH_0", Label="基准 B1.5%（0息现金）" },
            new ParkCfg { Id="EARN_2PCT", Label="币安活期生息（2.0%）", CashEarnApr=0.02 },
            new ParkCfg { Id="BOXX_BEAR_D5", Label="BOXX 仅深熊（连续5日）", ParkTicker="BOXX", ParkMode="BEAR", ConfirmDays=5 },
            new ParkCfg { Id="BOXX_ALL_D5", Label="BOXX 深熊+早警（连续5日）", ParkTicker="BOXX", ParkMode="ALL_IDLE", ConfirmDays=5 },
            new ParkCfg { Id="SGOV_BEAR_D5_TAX0", Label="SGOV 仅深熊（连续5日·免税0%）", ParkTicker="SGOV", ParkMode="BEAR", ConfirmDays=5, DivTaxRate=0.0 },
            new ParkCfg { Id="SGOV_BEAR_D5_TAX30", Label="SGOV 仅深熊（连续5日·扣30%税）", ParkTicker="SGOV", ParkMode="BEAR", ConfirmDays=5, DivTaxRate=0.30 },
            new ParkCfg { Id="SGOV_ALL_D5_TAX30", Label="SGOV 深熊+早警（连续5日·扣30%税）", ParkTicker="SGOV", ParkMode="ALL_IDLE", ConfirmDays=5, DivTaxRate=0.30 },
            new ParkCfg { Id="SHV_ALL_D5_TAX30", Label="SHV 深熊+早警（连续5日·扣30%税）", ParkTicker="SHV", ParkMode="ALL_IDLE", ConfirmDays=5, DivTaxRate=0.30 },
            new ParkCfg { Id="BOXX_ALL_D5_T1LAG", Label="压测: BOXX全闲钱（T+1延迟解锁）", ParkTicker="BOXX", ParkMode="ALL_IDLE", ConfirmDays=5, TPlus1Lag=true }
        };
        var res4yReal = cfgs4y.Select(c => Strip(RunDailyMtm(c, full.Item1, full.Item2, full.Item3, "2023-01-03", "2026-12-31"))).ToList();

        // 3 截点物理删未来校验（针对 BOXX_ALL_D5）
        var boxxAllFull = res10yFull.First(x => x.Id == "BOXX_ALL_D5");
        var cfgTest = cfgs10y.First(x => x.Id == "BOXX_ALL_D5");
        var truncList = new List<Dictionary<string, object>>();
        foreach (var cut in new[] { "2020-01-01", "2023-01-01", "2025-01-01" })
        {
            var uT = BuildAllData(dataRoot, metaPath, tbillDir, cut);
            var rT = RunDailyMtm(cfgTest, uT.Item1, uT.Item2, uT.Item3, "2017-01-01", cut);
            double maxDiff = 0.0;
            for (int k = 0; k < Math.Min(rT.DailyEq.Count, boxxAllFull.DailyEq.Count); k++)
            {
                if (rT.DailyEq[k].Item1 != boxxAllFull.DailyEq[k].Item1) { maxDiff = 999999.0; break; }
                double d = Math.Abs(rT.DailyEq[k].Item2 - boxxAllFull.DailyEq[k].Item2);
                if (d > maxDiff) maxDiff = d;
            }
            truncList.Add(new Dictionary<string, object> { { "cutoff", cut }, { "maxEqDiff", Math.Round(maxDiff, 8) }, { "pass", maxDiff < 1e-6 } });
        }

        var root = new Dictionary<string, object>
        {
            { "gate0", new Dictionary<string, object> { { "pass", gate0Pass }, { "trades", base10.Trades }, { "retPct", base10.RetPct }, { "maxDdPct", base10.MaxDdPct } } },
            { "win10y", res10yFull.Select(Strip).ToList() },
            { "win4yReal", res4yReal },
            { "truncationTests", truncList }
        };
        var ser = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
        return ser.Serialize(root);
    }
}
'@

Add-Type -TypeDefinition $csCode -ReferencedAssemblies @("System.Web.Extensions")
$json = [UsV4BoxxCashCertEngine]::RunCert($DataRoot, $MetaPath, $TbillDir)
[System.IO.File]::WriteAllText($OutJson, $json, [System.Text.UTF8Encoding]::new($false))

$res = $json | ConvertFrom-Json
Write-Host ("=== GATE 0: pass={0} trades={1} ret={2}% dd={3}% ===" -f $res.gate0.pass, $res.gate0.trades, $res.gate0.retPct, $res.gate0.maxDdPct)
Write-Host "`n=== 10Y (2017-2026) COMPARISON ==="
foreach ($r in $res.win10y) {
    Write-Host ("{0,-19} | Ret={1,7}% | CAGR={2,5}% | DD={3,5}% | Sharpe={4,4} | 2022={5,5}% | Buy/Sell={6,2}/{7,2} | ParkNet=${8,7} | Fric=${9,5} | Earn=${10,6} | T1Blk={11}" -f $r.id, $r.retPct, $r.cagrPct, $r.maxDdPct, $r.sharpe, $r.yearlyRet.'2022', $r.parkBuys, $r.parkSells, $r.parkNetProfitUsd, $r.parkFrictionUsd, $r.cashEarnUsd, $r.t1BlockedBuys)
}
Write-Host "`n=== 4Y REAL (2023-2026, ZERO SYNTHETIC) ==="
foreach ($r in $res.win4yReal) {
    Write-Host ("{0,-19} | Ret={1,7}% | CAGR={2,5}% | DD={3,5}% | Sharpe={4,4} | Buy/Sell={5,2}/{6,2} | ParkNet=${7,6} | DivNet=${8,5} | Fric=${9,5} | T1Blk={10}" -f $r.id, $r.retPct, $r.cagrPct, $r.maxDdPct, $r.sharpe, $r.parkBuys, $r.parkSells, $r.parkNetProfitUsd, $r.parkDivNetUsd, $r.parkFrictionUsd, $r.t1BlockedBuys)
}
Write-Host "`n=== 3-CUTOFF TRUNCATION ==="
foreach ($t in $res.truncationTests) {
    Write-Host ("Cutoff={0} | MaxEqDiff={1} | Pass={2}" -f $t.cutoff, $t.maxEqDiff, $t.pass)
}
