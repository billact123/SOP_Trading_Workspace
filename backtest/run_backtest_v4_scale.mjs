import fs from 'node:fs';
import path from 'node:path';

const WORKSPACE = 'c:\\Users\\billl\\.gemini\\antigravity\\scratch\\SOP_Trading_Workspace';
const SCALE_DIR = path.join(WORKSPACE, 'backtest', 'data', 'v4_scale');
const BASE_DATA_DIR = path.join(WORKSPACE, 'backtest', 'data');
const META_PATH = path.join(SCALE_DIR, 'universe_meta.json');
const OUT_JSON = path.join(WORKSPACE, 'backtest', 'results_v4_scale.json');

const WARMUP = 300;
const FEE = 0.0005; // 0.05% taker per side (0.10% round trip)

function loadCsv(csvPath) {
  const lines = fs.readFileSync(csvPath, 'utf8').trim().split(/\r?\n/);
  const bars = [];
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    const p = line.split(',');
    if (p.length < 7) continue;
    const openMs = Number(p[0]);
    const dt = new Date(openMs);
    bars.push({
      openMs,
      closeMs: Number(p[1]),
      o: Number(p[2]),
      h: Number(p[3]),
      l: Number(p[4]),
      c: Number(p[5]),
      v: Number(p[6]),
      utcDay: dt.getUTCDay(), // 0=Sun, 6=Sat
      utcKey: dt.getUTCFullYear() * 10000 + (dt.getUTCMonth() + 1) * 100 + dt.getUTCDate(),
    });
  }
  return bars;
}

function sma(arr, len) {
  const n = arr.length;
  const o = new Array(n).fill(NaN);
  let sum = 0, vc = 0;
  for (let i = 0; i < n; i++) {
    const x = arr[i];
    if (!Number.isNaN(x)) { sum += x; vc++; } else { sum = 0; vc = 0; continue; }
    if (i >= len && !Number.isNaN(arr[i - len])) sum -= arr[i - len];
    if (vc >= len) o[i] = sum / len;
  }
  return o;
}

function ema(arr, len) {
  const n = arr.length;
  const o = new Array(n).fill(NaN);
  const k = 2.0 / (len + 1.0);
  let sum = 0, c = 0, seeded = false;
  for (let i = 0; i < n; i++) {
    const x = arr[i];
    if (Number.isNaN(x)) { sum = 0; c = 0; seeded = false; continue; }
    if (!seeded) {
      sum += x; c++;
      if (c === len) { o[i] = sum / len; seeded = true; }
    } else {
      o[i] = k * x + (1.0 - k) * o[i - 1];
    }
  }
  return o;
}

function rma(arr, len) {
  const n = arr.length;
  const o = new Array(n).fill(NaN);
  let sum = 0, c = 0, seeded = false;
  for (let i = 0; i < n; i++) {
    const x = arr[i];
    if (Number.isNaN(x)) { sum = 0; c = 0; seeded = false; continue; }
    if (!seeded) {
      sum += x; c++;
      if (c === len) { o[i] = sum / len; seeded = true; }
    } else {
      o[i] = (o[i - 1] * (len - 1) + x) / len;
    }
  }
  return o;
}

function trueRange(bars) {
  const n = bars.length;
  const o = new Array(n);
  for (let i = 0; i < n; i++) {
    if (i === 0) o[i] = bars[i].h - bars[i].l;
    else {
      o[i] = Math.max(
        bars[i].h - bars[i].l,
        Math.abs(bars[i].h - bars[i - 1].c),
        Math.abs(bars[i].l - bars[i - 1].c)
      );
    }
  }
  return o;
}

function atr(bars, len) {
  return rma(trueRange(bars), len);
}

function adx(bars, len) {
  const n = bars.length;
  const tr = trueRange(bars);
  const pdm = new Array(n).fill(NaN);
  const mdm = new Array(n).fill(NaN);
  for (let i = 1; i < n; i++) {
    const up = bars[i].h - bars[i - 1].h;
    const dn = bars[i - 1].l - bars[i].l;
    pdm[i] = (up > dn && up > 0) ? up : 0.0;
    mdm[i] = (dn > up && dn > 0) ? dn : 0.0;
  }
  const smTr = rma(tr, len), smP = rma(pdm, len), smM = rma(mdm, len);
  const dx = new Array(n).fill(NaN);
  for (let i = 0; i < n; i++) {
    if (Number.isNaN(smTr[i]) || Number.isNaN(smP[i]) || Number.isNaN(smM[i]) || smTr[i] <= 0) continue;
    const pdi = 100.0 * smP[i] / smTr[i];
    const mdi = 100.0 * smM[i] / smTr[i];
    dx[i] = (pdi + mdi) > 0 ? 100.0 * Math.abs(pdi - mdi) / (pdi + mdi) : 0.0;
  }
  return rma(dx, len);
}

function rsi(closes, len) {
  const n = closes.length;
  const up = new Array(n).fill(NaN);
  const dn = new Array(n).fill(NaN);
  const o = new Array(n).fill(NaN);
  for (let i = 1; i < n; i++) {
    const d = closes[i] - closes[i - 1];
    up[i] = d > 0 ? d : 0.0;
    dn[i] = d < 0 ? -d : 0.0;
  }
  const au = rma(up, len), ad = rma(dn, len);
  for (let i = 0; i < n; i++) {
    if (Number.isNaN(au[i]) || Number.isNaN(ad[i])) continue;
    o[i] = ad[i] === 0 ? 100.0 : (au[i] === 0 ? 0.0 : 100.0 - 100.0 / (1.0 + au[i] / ad[i]));
  }
  return o;
}

function stdev(arr, len) {
  const n = arr.length;
  const o = new Array(n).fill(NaN);
  const m = sma(arr, len);
  for (let i = len - 1; i < n; i++) {
    if (Number.isNaN(m[i])) continue;
    let s = 0, ok = true;
    for (let j = i - len + 1; j <= i; j++) {
      if (Number.isNaN(arr[j])) { ok = false; break; }
      const d = arr[j] - m[i];
      s += d * d;
    }
    if (ok) o[i] = Math.sqrt(s / len);
  }
  return o;
}

function buildCompletedDaily(bars) {
  const n = bars.length;
  const d1034B = new Array(n).fill(false);
  const d1034S = new Array(n).fill(false);
  const d34B = new Array(n).fill(false);
  const d34S = new Array(n).fill(false);
  const dReady = new Array(n).fill(false);
  const dAdx14Out = new Array(n).fill(NaN);
  const dGapAtrOut = new Array(n).fill(NaN);

  const dBars = [];
  const prevDayIdx = new Array(n).fill(-1);
  let curDay = -1;
  let acc = null;

  for (let i = 0; i < n; i++) {
    const dk = bars[i].utcKey;
    if (curDay !== -1 && dk !== curDay && acc !== null) {
      dBars.push(acc);
    }
    prevDayIdx[i] = dBars.length - 1;
    if (dk !== curDay || acc === null) {
      acc = { o: bars[i].o, h: bars[i].h, l: bars[i].l, c: bars[i].c };
      curDay = dk;
    } else {
      if (bars[i].h > acc.h) acc.h = bars[i].h;
      if (bars[i].l < acc.l) acc.l = bars[i].l;
      acc.c = bars[i].c;
    }
  }

  const dCloses = dBars.map(b => b.c);
  const dE10 = ema(dCloses, 10);
  const dE34 = ema(dCloses, 34);
  const dAtr = atr(dBars, 14);
  const dAdx = adx(dBars, 14);

  for (let i = 0; i < n; i++) {
    const di = prevDayIdx[i];
    if (di < 0) continue;
    if (!Number.isNaN(dE10[di]) && !Number.isNaN(dE34[di])) {
      dReady[i] = true;
      d1034B[i] = dCloses[di] > dE34[di] && dE10[di] > dE34[di];
      d1034S[i] = dCloses[di] < dE34[di] && dE10[di] < dE34[di];
      d34B[i] = dCloses[di] > dE34[di];
      d34S[i] = dCloses[di] < dE34[di];
    }
    if (!Number.isNaN(dAdx[di])) dAdx14Out[i] = dAdx[di];
    if (!Number.isNaN(dE10[di]) && !Number.isNaN(dE34[di]) && !Number.isNaN(dAtr[di]) && dAtr[di] > 0) {
      dGapAtrOut[i] = Math.abs(dE10[di] - dE34[di]) / dAtr[di];
    }
  }

  return { d1034B, d1034S, d34B, d34S, dReady, dAdx14Out, dGapAtrOut };
}

function precomputeSeries(bars) {
  const n = bars.length;
  const closes = bars.map(b => b.c);
  return {
    n,
    bars,
    closes,
    ema50: ema(closes, 50),
    ema200: ema(closes, 200),
    atr14: atr(bars, 14),
    atr42: atr(bars, 42),
    adx4h: adx(bars, 14),
    rsi7: rsi(closes, 7),
    bb20Mid: sma(closes, 20),
    bb20Sd: stdev(closes, 20),
    bb42Mid: sma(closes, 42),
    bb42Sd: stdev(closes, 42),
    daily: buildCompletedDaily(bars),
  };
}

function getSchemeCfg(schemeId, isCrypto) {
  const isUsLike = !isCrypto;
  if (schemeId === 'S1_SAVE') {
    if (isUsLike) {
      return {
        schemeId,
        schemeName: '方案1·省心挂单 (美股2D分批/加密单一)',
        bbLen: 42, bbMult: 1.8, rsiCut: 35.0, useEma200: false, daily34Only: false,
        useEffAtr: true, skipWeekend: true, minBarRatio: 0.35, maxBodyMult: 2.4, slMult: 2.5,
        tp1R: 1.15, splitEnabled: true, tp2R: 2.5, trailAtr: 0.0, round1Cooldown: false,
      };
    }
    return {
      schemeId,
      schemeName: '方案1·省心挂单 (美股2D分批/加密单一)',
      bbLen: 20, bbMult: 1.8, rsiCut: 30.0, useEma200: false, daily34Only: false,
      useEffAtr: false, skipWeekend: false, minBarRatio: 0.0, maxBodyMult: 2.2, slMult: 2.0,
      tp1R: 1.15, splitEnabled: false, tp2R: 3.0, trailAtr: 0.0, round1Cooldown: true,
    };
  }
  if (schemeId === 'S2_TREND2E') {
    if (isUsLike) {
      return {
        schemeId,
        schemeName: '方案2·趋势增强 (全市场单边2E移动止损)',
        bbLen: 42, bbMult: 1.8, rsiCut: 35.0, useEma200: false, daily34Only: false,
        useEffAtr: true, skipWeekend: true, minBarRatio: 0.35, maxBodyMult: 2.4, slMult: 2.5,
        tp1R: 1.15, splitEnabled: true, tp2R: 3.0, trailAtr: 2.0, round1Cooldown: false,
      };
    }
    return {
      schemeId,
      schemeName: '方案2·趋势增强 (全市场单边2E移动止损)',
      bbLen: 20, bbMult: 1.8, rsiCut: 30.0, useEma200: false, daily34Only: false,
      useEffAtr: false, skipWeekend: false, minBarRatio: 0.0, maxBodyMult: 2.2, slMult: 2.0,
      tp1R: 1.15, splitEnabled: true, tp2R: 3.0, trailAtr: 2.0, round1Cooldown: true,
    };
  }
  if (schemeId === 'S3_SINGLE') {
    if (isUsLike) {
      return {
        schemeId,
        schemeName: '方案3·单一止盈基线 (1.15倍)',
        bbLen: 42, bbMult: 1.8, rsiCut: 35.0, useEma200: false, daily34Only: false,
        useEffAtr: true, skipWeekend: true, minBarRatio: 0.35, maxBodyMult: 2.4, slMult: 2.5,
        tp1R: 1.15, splitEnabled: false, tp2R: 2.5, trailAtr: 0.0, round1Cooldown: false,
      };
    }
    return {
      schemeId,
      schemeName: '方案3·单一止盈基线 (1.15倍)',
      bbLen: 20, bbMult: 1.8, rsiCut: 30.0, useEma200: false, daily34Only: false,
      useEffAtr: false, skipWeekend: false, minBarRatio: 0.0, maxBodyMult: 2.2, slMult: 2.0,
      tp1R: 1.15, splitEnabled: false, tp2R: 3.0, trailAtr: 0.0, round1Cooldown: true,
    };
  }
  if (schemeId === 'S4_STRICT') {
    return {
      schemeId,
      schemeName: '方案4·严格趋势版 (BB42+EMA200)',
      bbLen: 42, bbMult: 1.8, rsiCut: 32.0, useEma200: true, daily34Only: true,
      useEffAtr: true, skipWeekend: true, minBarRatio: 0.35, maxBodyMult: 2.4, slMult: 2.5,
      tp1R: 1.15, splitEnabled: isUsLike, tp2R: 2.5, trailAtr: 0.0, round1Cooldown: false,
    };
  }
  throw new Error(`Unknown scheme ${schemeId}`);
}

function emptyStat() {
  return { n: 0, wins: 0, losses: 0, gw: 0, gl: 0, sumR: 0, sumWinR: 0, sumLossR: 0 };
}

function addStat(st, tr) {
  st.n++;
  if (tr.pnl > 0) {
    st.wins++;
    st.gw += tr.pnl;
    st.sumWinR += tr.rMult;
  } else {
    st.losses++;
    st.gl += Math.abs(tr.pnl);
    st.sumLossR += Math.abs(tr.rMult);
  }
  st.sumR += tr.rMult;
}

function finalizeStat(st) {
  const wr = st.n > 0 ? (st.wins * 100.0 / st.n) : 0.0;
  const pf = st.gl > 0 ? (st.gw / st.gl) : (st.gw > 0 ? 99.0 : 0.0);
  const avgW = st.wins > 0 ? (st.sumWinR / st.wins) : 0.0;
  const avgL = st.losses > 0 ? (st.sumLossR / st.losses) : 0.0;
  const payoff = avgL > 0 ? (avgW / avgL) : (avgW > 0 ? 99.0 : 0.0);
  const expR = st.n > 0 ? (st.sumR / st.n) : 0.0;
  return {
    n: st.n,
    wins: st.wins,
    losses: st.losses,
    wr: Number(wr.toFixed(1)),
    pf: Number(Math.min(99.0, pf).toFixed(2)),
    payoff: Number(Math.min(99.0, payoff).toFixed(2)),
    expR: Number(expR.toFixed(3)),
    gw: Number(st.gw.toFixed(2)),
    gl: Number(st.gl.toFixed(2)),
    sumR: Number(st.sumR.toFixed(2)),
  };
}

function runSingleSymbol(series, sym, isCrypto, cfg) {
  const { n, bars, ema50, ema200, atr14, atr42, adx4h, rsi7, daily } = series;
  const bbMid = cfg.bbLen === 20 ? series.bb20Mid : series.bb42Mid;
  const bbSd = cfg.bbLen === 20 ? series.bb20Sd : series.bb42Sd;

  const splitIdx = WARMUP + Math.floor((n - WARMUP) / 2);
  const initEq = 10000.0;
  let eq = initEq, peak = initEq, maxDdPct = 0.0;
  let consecLoss = 0, maxConsecLoss = 0;

  const all = emptyStat(), isSt = emptyStat(), oosSt = emptyStat();
  const longSt = emptyStat(), shortSt = emptyStat();
  let unilateralTrades = 0;
  const trades = [];

  let hasPos = false;
  let dir = 0, entryBar = -1, sigBar = -1;
  let isOos = false, splitActive = false, tp1Hit = false, tradeUnilat = false;
  let entry = 0, qty = 0, remQty = 0, curSl = 0, tp1 = 0, tp2 = 0, bePx = 0, peakFav = 0;
  let riskDollar = 0, realizedPnl = 0;
  let lastSig = -999;

  for (let i = WARMUP; i < n - 1; i++) {
    const b = bars[i];

    // 1) Position management (from entryBar + 1 onward; SL checked before TP)
    if (hasPos && i > entryBar) {
      let closedAll = false;
      let finalExitPx = NaN;
      let reason = '';

      if (!splitActive) {
        let exitPx = NaN;
        if (dir === 1) {
          if (b.o <= curSl) { exitPx = b.o; reason = '跳空止损'; }
          else if (b.l <= curSl) { exitPx = curSl; reason = '触发止损'; }
          else if (b.o >= tp1) { exitPx = b.o; reason = '跳空止盈'; }
          else if (b.h >= tp1) { exitPx = tp1; reason = '触发止盈'; }
        } else {
          if (b.o >= curSl) { exitPx = b.o; reason = '跳空止损'; }
          else if (b.h >= curSl) { exitPx = curSl; reason = '触发止损'; }
          else if (b.o <= tp1) { exitPx = b.o; reason = '跳空止盈'; }
          else if (b.l <= tp1) { exitPx = tp1; reason = '触发止盈'; }
        }
        if (!Number.isNaN(exitPx)) {
          const gross = dir === 1 ? remQty * (exitPx - entry) : remQty * (entry - exitPx);
          realizedPnl += gross - remQty * exitPx * FEE;
          finalExitPx = exitPx;
          closedAll = true;
        }
      } else {
        if (!tp1Hit) {
          const hitSl = (dir === 1) ? (b.o <= curSl || b.l <= curSl) : (b.o >= curSl || b.h >= curSl);
          if (hitSl) {
            const slPx = (dir === 1) ? (b.o <= curSl ? b.o : curSl) : (b.o >= curSl ? b.o : curSl);
            reason = ((dir === 1 && b.o <= curSl) || (dir === -1 && b.o >= curSl)) ? '全仓跳空止损' : '全仓触发止损';
            const gross = dir === 1 ? remQty * (slPx - entry) : remQty * (entry - slPx);
            realizedPnl += gross - remQty * slPx * FEE;
            finalExitPx = slPx;
            closedAll = true;
          } else {
            const hitTp1 = (dir === 1) ? (b.o >= tp1 || b.h >= tp1) : (b.o <= tp1 || b.l <= tp1);
            if (hitTp1) {
              const tp1Px = (dir === 1) ? (b.o >= tp1 ? b.o : tp1) : (b.o <= tp1 ? b.o : tp1);
              const halfQ = qty * 0.5;
              const gross1 = dir === 1 ? halfQ * (tp1Px - entry) : halfQ * (entry - tp1Px);
              realizedPnl += gross1 - halfQ * tp1Px * FEE;
              remQty -= halfQ;
              tp1Hit = true;
              curSl = bePx;
              peakFav = (dir === 1) ? b.h : b.l;

              const gapTp2 = (dir === 1) ? (b.o >= tp2) : (b.o <= tp2);
              if (gapTp2) {
                const gross2 = dir === 1 ? remQty * (b.o - entry) : remQty * (entry - b.o);
                realizedPnl += gross2 - remQty * b.o * FEE;
                finalExitPx = b.o;
                reason = '跳空双止盈';
                closedAll = true;
              }
            }
          }
        } else {
          const hitSl2 = (dir === 1) ? (b.o <= curSl || b.l <= curSl) : (b.o >= curSl || b.h >= curSl);
          if (hitSl2) {
            const slPx2 = (dir === 1) ? (b.o <= curSl ? b.o : curSl) : (b.o >= curSl ? b.o : curSl);
            const isTrailGain = (dir === 1 && curSl > bePx + 1e-9) || (dir === -1 && curSl < bePx - 1e-9);
            reason = isTrailGain ? '半仓止盈+移动止盈' : '半仓止盈+尾仓保本';
            const gross2 = dir === 1 ? remQty * (slPx2 - entry) : remQty * (entry - slPx2);
            realizedPnl += gross2 - remQty * slPx2 * FEE;
            finalExitPx = slPx2;
            closedAll = true;
          } else {
            const hitTp2 = (dir === 1) ? (b.o >= tp2 || b.h >= tp2) : (b.o <= tp2 || b.l <= tp2);
            if (hitTp2) {
              const tp2Px = (dir === 1) ? (b.o >= tp2 ? b.o : tp2) : (b.o <= tp2 ? b.o : tp2);
              reason = '半仓TP1+尾仓TP2';
              const gross2 = dir === 1 ? remQty * (tp2Px - entry) : remQty * (entry - tp2Px);
              realizedPnl += gross2 - remQty * tp2Px * FEE;
              finalExitPx = tp2Px;
              closedAll = true;
            }
          }
        }

        if (!closedAll && tp1Hit && cfg.trailAtr > 0 && !Number.isNaN(atr14[i])) {
          if (dir === 1) {
            if (b.h > peakFav) peakFav = b.h;
            const cand = peakFav - cfg.trailAtr * atr14[i];
            if (cand > curSl) curSl = cand;
          } else {
            if (b.l < peakFav) peakFav = b.l;
            const cand = peakFav + cfg.trailAtr * atr14[i];
            if (cand < curSl) curSl = cand;
          }
        }
      }

      if (closedAll) {
        eq += realizedPnl;
        if (eq > peak) peak = eq;
        const dd = peak > 0 ? (peak - eq) / peak * 100.0 : 0.0;
        if (dd > maxDdPct) maxDdPct = dd;
        if (realizedPnl > 0) consecLoss = 0;
        else { consecLoss++; if (consecLoss > maxConsecLoss) maxConsecLoss = consecLoss; }

        const tr = {
          sym, sigMs: bars[sigBar].openMs, entryMs: bars[entryBar].openMs, exitMs: b.openMs,
          dir, entry, sl: curSl, tp1, tp2, exit: finalExitPx,
          pnl: realizedPnl, rMult: riskDollar > 0 ? realizedPnl / riskDollar : 0.0,
          reason, isOos, isUnilat: tradeUnilat
        };
        trades.push(tr);
        addStat(all, tr);
        if (tr.isOos) addStat(oosSt, tr); else addStat(isSt, tr);
        if (tr.dir === 1) addStat(longSt, tr); else addStat(shortSt, tr);
        hasPos = false;
      }
    }

    // 2) Signal evaluation
    const cdCheck = cfg.round1Cooldown ? (i - lastSig >= 4) : (!hasPos && i - lastSig >= 4);
    if (!cdCheck) continue;

    if (Number.isNaN(ema200[i]) || Number.isNaN(atr14[i]) || Number.isNaN(rsi7[i]) || Number.isNaN(bbMid[i]) || Number.isNaN(bbSd[i])) continue;
    if (cfg.useEffAtr && Number.isNaN(atr42[i])) continue;
    if (cfg.skipWeekend && (b.utcDay === 0 || b.utcDay === 6)) continue;

    const effAtr = cfg.useEffAtr ? Math.max(atr14[i], atr42[i]) : atr14[i];
    if (!(effAtr > 0)) continue;

    const rng = b.h - b.l, body = Math.abs(b.c - b.o);
    if (cfg.minBarRatio > 0 && rng < cfg.minBarRatio * effAtr) continue;
    if (body > cfg.maxBodyMult * effAtr) continue;

    const dBull = cfg.daily34Only ? daily.d34B[i] : daily.d1034B[i];
    const dBear = cfg.daily34Only ? daily.d34S[i] : daily.d1034S[i];
    const trendOkL = (!daily.dReady[i] || dBull) && (!cfg.useEma200 || b.c > ema200[i]);
    const trendOkS = (!daily.dReady[i] || dBear) && (!cfg.useEma200 || b.c < ema200[i]);

    const bbLo = bbMid[i] - cfg.bbMult * bbSd[i];
    const bbHi = bbMid[i] + cfg.bbMult * bbSd[i];
    const bbLo1 = bbMid[i - 1] - cfg.bbMult * bbSd[i - 1];
    const bbHi1 = bbMid[i - 1] + cfg.bbMult * bbSd[i - 1];
    const rMin2 = Math.min(rsi7[i], rsi7[i - 1]);
    const rMax2 = Math.max(rsi7[i], rsi7[i - 1]);

    const extL = (b.l <= bbLo || bars[i - 1].l <= bbLo1) && rMin2 <= cfg.rsiCut;
    const extS = (b.h >= bbHi || bars[i - 1].h >= bbHi1) && rMax2 >= (100.0 - cfg.rsiCut);

    let sDir = 0;
    if (trendOkL && extL && b.c > bbLo && b.c > b.o && rsi7[i] > rsi7[i - 1]) sDir = 1;
    else if (trendOkS && extS && b.c < bbHi && b.c < b.o && rsi7[i] < rsi7[i - 1]) sDir = -1;

    if (sDir !== 0) {
      if (cfg.round1Cooldown) {
        lastSig = i;
        if (hasPos) continue;
      } else {
        lastSig = i;
      }

      const sigSl = sDir === 1 ? (b.c - cfg.slMult * effAtr) : (b.c + cfg.slMult * effAtr);
      const ent = bars[i + 1].o;
      const sd = sDir === 1 ? (ent - sigSl) : (sigSl - ent);
      if (sd <= 0 || sd > 4.0 * effAtr) continue;

      const rDol = eq * 0.01;
      const q = Math.min(rDol / sd, (eq * 0.999) / (ent * (1.0 + FEE)));
      if (q <= 0) continue;

      const dStrong = (!Number.isNaN(daily.dAdx14Out[i]) && daily.dAdx14Out[i] >= 20.0) ||
        (!Number.isNaN(daily.dGapAtrOut[i]) && daily.dGapAtrOut[i] >= 0.8);
      const hAdxOk = !Number.isNaN(adx4h[i]) && adx4h[i] >= 20.0;
      const hEmaAligned = !Number.isNaN(ema50[i]) && (
        (sDir === 1 && b.c > ema200[i] && ema50[i] > ema200[i]) ||
        (sDir === -1 && b.c < ema200[i] && ema50[i] < ema200[i])
      );
      const isUnilat = dStrong && hAdxOk && hEmaAligned;
      const useSplit = cfg.splitEnabled && isUnilat;
      if (useSplit) unilateralTrades++;

      hasPos = true;
      dir = sDir;
      sigBar = i;
      entryBar = i + 1;
      entry = ent;
      qty = q;
      remQty = q;
      curSl = sigSl;
      tp1 = dir === 1 ? (ent + cfg.tp1R * sd) : (ent - cfg.tp1R * sd);
      tp2 = dir === 1 ? (ent + cfg.tp2R * sd) : (ent - cfg.tp2R * sd);
      bePx = dir === 1 ? (ent * 1.0012) : (ent * 0.9988);
      splitActive = useSplit;
      tp1Hit = false;
      tradeUnilat = useSplit;
      peakFav = ent;
      riskDollar = rDol;
      realizedPnl = -(qty * entry * FEE);
      isOos = i >= splitIdx;
    }
  }

  if (hasPos) {
    const exitPx = bars[n - 1].c;
    const gross = dir === 1 ? remQty * (exitPx - entry) : remQty * (entry - exitPx);
    realizedPnl += gross - remQty * exitPx * FEE;
    eq += realizedPnl;
    if (eq > peak) peak = eq;
    const dd = peak > 0 ? (peak - eq) / peak * 100.0 : 0.0;
    if (dd > maxDdPct) maxDdPct = dd;
    if (realizedPnl > 0) consecLoss = 0;
    else { consecLoss++; if (consecLoss > maxConsecLoss) maxConsecLoss = consecLoss; }

    const tr = {
      sym, sigMs: bars[sigBar].openMs, entryMs: bars[entryBar].openMs, exitMs: bars[n - 1].openMs,
      dir, entry, sl: curSl, tp1, tp2, exit: exitPx,
      pnl: realizedPnl, rMult: riskDollar > 0 ? realizedPnl / riskDollar : 0.0,
      reason: '期末平仓', isOos, isUnilat: tradeUnilat
    };
    trades.push(tr);
    addStat(all, tr);
    if (tr.isOos) addStat(oosSt, tr); else addStat(isSt, tr);
    if (tr.dir === 1) addStat(longSt, tr); else addStat(shortSt, tr);
  }

  const testBars = Math.max(1, n - 1 - WARMUP);
  const testDays = Math.max(1, (bars[n - 1].openMs - bars[WARMUP].openMs) / 86400000.0);
  const retPct = (eq / initEq - 1.0) * 100.0;
  const cagrPct = testDays >= 30 ? (Math.pow(Math.max(0.01, eq / initEq), 365.0 / testDays) - 1.0) * 100.0 : retPct;
  const bhPct = (bars[n - 1].c / bars[WARMUP].o - 1.0) * 100.0;
  const retDdRatio = maxDdPct > 0.05 ? (retPct / maxDdPct) : (retPct > 0 ? 99.0 : 0.0);

  return {
    sym,
    barsCount: n,
    testBars,
    testDays: Number(testDays.toFixed(1)),
    bhPct: Number(bhPct.toFixed(2)),
    retPct: Number(retPct.toFixed(2)),
    cagrPct: Number(cagrPct.toFixed(1)),
    maxDdPct: Number(maxDdPct.toFixed(2)),
    retDdRatio: Number(Math.min(99.0, retDdRatio).toFixed(2)),
    maxConsecLoss,
    unilateralTrades,
    uniPct: all.n > 0 ? Number((unilateralTrades * 100.0 / all.n).toFixed(1)) : 0.0,
    monthlyFreq: Number((all.n / (testDays / 30.4375)).toFixed(2)),
    all: finalizeStat(all),
    is: finalizeStat(isSt),
    oos: finalizeStat(oosSt),
    longSt: finalizeStat(longSt),
    shortSt: finalizeStat(shortSt),
    // internal raw stat counters for exact group aggregation
    _rawAll: all,
    _rawIs: isSt,
    _rawOos: oosSt,
    _rawLong: longSt,
    _rawShort: shortSt,
  };
}

function aggregateGroup(groupName, schemeId, schemeName, symResults) {
  const gAll = emptyStat(), gIs = emptyStat(), gOos = emptyStat(), gLong = emptyStat(), gShort = emptyStat();
  let sumRet = 0, sumCagr = 0, sumDd = 0, worstDd = 0, winSyms = 0, uniTrades = 0, sumMonthly = 0;

  for (const r of symResults) {
    if (r.retPct > 0) winSyms++;
    sumRet += r.retPct;
    sumCagr += r.cagrPct;
    sumDd += r.maxDdPct;
    if (r.maxDdPct > worstDd) worstDd = r.maxDdPct;
    uniTrades += r.unilateralTrades;
    sumMonthly += r.monthlyFreq;

    for (const [dst, src] of [
      [gAll, r._rawAll], [gIs, r._rawIs], [gOos, r._rawOos], [gLong, r._rawLong], [gShort, r._rawShort]
    ]) {
      dst.n += src.n;
      dst.wins += src.wins;
      dst.losses += src.losses;
      dst.gw += src.gw;
      dst.gl += src.gl;
      dst.sumR += src.sumR;
      dst.sumWinR += src.sumWinR;
      dst.sumLossR += src.sumLossR;
    }
  }
  const cnt = Math.max(1, symResults.length);
  return {
    groupName,
    schemeId,
    schemeName,
    symCount: symResults.length,
    winSyms,
    winSymPct: Number((winSyms * 100.0 / cnt).toFixed(1)),
    avgRetPct: Number((sumRet / cnt).toFixed(2)),
    avgCagrPct: Number((sumCagr / cnt).toFixed(1)),
    avgDdPct: Number((sumDd / cnt).toFixed(2)),
    worstDdPct: Number(worstDd.toFixed(2)),
    avgMonthlySignalsPerSym: Number((sumMonthly / cnt).toFixed(2)),
    uniPct: gAll.n > 0 ? Number((uniTrades * 100.0 / gAll.n).toFixed(1)) : 0.0,
    all: finalizeStat(gAll),
    is: finalizeStat(gIs),
    oos: finalizeStat(gOos),
    longSt: finalizeStat(gLong),
    shortSt: finalizeStat(gShort),
  };
}

// Multi-symbol shared-account concurrent portfolio simulator
function runSharedPortfolio(portName, symDataList, schemeId) {
  const initEq = 10000.0;
  let cashEq = initEq; // realized equity + accrued realized pnl of partial closes

  // Build unified sorted timeline of bar timestamps after WARMUP for selected symbols
  const barLookup = new Map(); // sym -> Map(openMs -> index)
  const timeSet = new Set();
  for (const item of symDataList) {
    const m = new Map();
    const bars = item.series.bars;
    for (let i = 0; i < bars.length; i++) {
      m.set(bars[i].openMs, i);
      if (i >= WARMUP && i < bars.length - 1) timeSet.add(bars[i].openMs);
    }
    barLookup.set(item.meta.symbol, m);
  }
  const timeline = Array.from(timeSet).sort((a, b) => a - b);
  if (timeline.length === 0) return null;

  const states = new Map();
  for (const item of symDataList) {
    const isCrypto = item.meta.group === 'crypto';
    states.set(item.meta.symbol, {
      item,
      cfg: getSchemeCfg(schemeId, isCrypto),
      hasPos: false,
      dir: 0,
      entryBar: -1,
      entry: 0,
      qty: 0,
      remQty: 0,
      curSl: 0,
      tp1: 0,
      tp2: 0,
      bePx: 0,
      peakFav: 0,
      splitActive: false,
      tp1Hit: false,
      riskDollar: 0,
      realizedPnl: 0,
      lastSig: -999,
      lastKnownPrice: item.series.bars[WARMUP].c,
    });
  }

  let peakMtmEq = initEq;
  let maxDdPct = 0.0;
  let maxConcurrent = 0;
  let sumConcurrent = 0;
  let sumLevRatio = 0;
  let totalTrades = 0;
  let winTrades = 0;
  let skippedByCap = 0;
  let sumGw = 0, sumGl = 0, sumR = 0;

  const dailyEqMap = new Map(); // utcKey -> mtmEq
  const monthlyStartEnd = new Map(); // YYYY-MM -> { startEq, endEq }

  function calcMtmEquity() {
    let unreal = 0;
    let grossNotional = 0;
    let activeCount = 0;
    for (const st of states.values()) {
      if (st.hasPos) {
        activeCount++;
        const px = st.lastKnownPrice;
        unreal += st.dir === 1 ? st.remQty * (px - st.entry) : st.remQty * (st.entry - px);
        grossNotional += st.remQty * px;
      }
    }
    return { mtmEq: cashEq + unreal, grossNotional, activeCount };
  }

  for (const ts of timeline) {
    // 1) Update position exits & mark prices for symbols that have bar at ts
    for (const st of states.values()) {
      const idx = barLookup.get(st.item.meta.symbol).get(ts);
      if (idx === undefined) continue;
      const b = st.item.series.bars[idx];
      st.lastKnownPrice = b.c;

      if (st.hasPos && idx > st.entryBar) {
        let closedAll = false;
        let closeTradePnl = 0;
        const cfg = st.cfg;

        if (!st.splitActive) {
          let exitPx = NaN;
          if (st.dir === 1) {
            if (b.o <= st.curSl) exitPx = b.o;
            else if (b.l <= st.curSl) exitPx = st.curSl;
            else if (b.o >= st.tp1) exitPx = b.o;
            else if (b.h >= st.tp1) exitPx = st.tp1;
          } else {
            if (b.o >= st.curSl) exitPx = b.o;
            else if (b.h >= st.curSl) exitPx = st.curSl;
            else if (b.o <= st.tp1) exitPx = b.o;
            else if (b.l <= st.tp1) exitPx = st.tp1;
          }
          if (!Number.isNaN(exitPx)) {
            const gross = st.dir === 1 ? st.remQty * (exitPx - st.entry) : st.remQty * (st.entry - exitPx);
            const legNet = gross - st.remQty * exitPx * FEE;
            cashEq += legNet;
            st.realizedPnl += legNet;
            closeTradePnl = st.realizedPnl;
            closedAll = true;
          }
        } else {
          if (!st.tp1Hit) {
            const hitSl = st.dir === 1 ? (b.o <= st.curSl || b.l <= st.curSl) : (b.o >= st.curSl || b.h >= st.curSl);
            if (hitSl) {
              const slPx = st.dir === 1 ? (b.o <= st.curSl ? b.o : st.curSl) : (b.o >= st.curSl ? b.o : st.curSl);
              const gross = st.dir === 1 ? st.remQty * (slPx - st.entry) : st.remQty * (st.entry - slPx);
              const legNet = gross - st.remQty * slPx * FEE;
              cashEq += legNet;
              st.realizedPnl += legNet;
              closeTradePnl = st.realizedPnl;
              closedAll = true;
            } else {
              const hitTp1 = st.dir === 1 ? (b.o >= st.tp1 || b.h >= st.tp1) : (b.o <= st.tp1 || b.l <= st.tp1);
              if (hitTp1) {
                const tp1Px = st.dir === 1 ? (b.o >= st.tp1 ? b.o : st.tp1) : (b.o <= st.tp1 ? b.o : st.tp1);
                const halfQ = st.qty * 0.5;
                const gross1 = st.dir === 1 ? halfQ * (tp1Px - st.entry) : halfQ * (st.entry - tp1Px);
                const legNet1 = gross1 - halfQ * tp1Px * FEE;
                cashEq += legNet1;
                st.realizedPnl += legNet1;
                st.remQty -= halfQ;
                st.tp1Hit = true;
                st.curSl = st.bePx;
                st.peakFav = st.dir === 1 ? b.h : b.l;

                const gapTp2 = st.dir === 1 ? (b.o >= st.tp2) : (b.o <= st.tp2);
                if (gapTp2) {
                  const gross2 = st.dir === 1 ? st.remQty * (b.o - st.entry) : st.remQty * (st.entry - b.o);
                  const legNet2 = gross2 - st.remQty * b.o * FEE;
                  cashEq += legNet2;
                  st.realizedPnl += legNet2;
                  closeTradePnl = st.realizedPnl;
                  closedAll = true;
                }
              }
            }
          } else {
            const hitSl2 = st.dir === 1 ? (b.o <= st.curSl || b.l <= st.curSl) : (b.o >= st.curSl || b.h >= st.curSl);
            if (hitSl2) {
              const slPx2 = st.dir === 1 ? (b.o <= st.curSl ? b.o : st.curSl) : (b.o >= st.curSl ? b.o : st.curSl);
              const gross2 = st.dir === 1 ? st.remQty * (slPx2 - st.entry) : st.remQty * (st.entry - slPx2);
              const legNet2 = gross2 - st.remQty * slPx2 * FEE;
              cashEq += legNet2;
              st.realizedPnl += legNet2;
              closeTradePnl = st.realizedPnl;
              closedAll = true;
            } else {
              const hitTp2 = st.dir === 1 ? (b.o >= st.tp2 || b.h >= st.tp2) : (b.o <= st.tp2 || b.l <= st.tp2);
              if (hitTp2) {
                const tp2Px = st.dir === 1 ? (b.o >= st.tp2 ? b.o : st.tp2) : (b.o <= st.tp2 ? b.o : st.tp2);
                const gross2 = st.dir === 1 ? st.remQty * (tp2Px - st.entry) : st.remQty * (st.entry - tp2Px);
                const legNet2 = gross2 - st.remQty * tp2Px * FEE;
                cashEq += legNet2;
                st.realizedPnl += legNet2;
                closeTradePnl = st.realizedPnl;
                closedAll = true;
              }
            }
          }

          if (!closedAll && st.tp1Hit && cfg.trailAtr > 0 && !Number.isNaN(st.item.series.atr14[idx])) {
            const a14 = st.item.series.atr14[idx];
            if (st.dir === 1) {
              if (b.h > st.peakFav) st.peakFav = b.h;
              const cand = st.peakFav - cfg.trailAtr * a14;
              if (cand > st.curSl) st.curSl = cand;
            } else {
              if (b.l < st.peakFav) st.peakFav = b.l;
              const cand = st.peakFav + cfg.trailAtr * a14;
              if (cand < st.curSl) st.curSl = cand;
            }
          }
        }

        if (closedAll) {
          totalTrades++;
          if (closeTradePnl > 0) { winTrades++; sumGw += closeTradePnl; }
          else { sumGl += Math.abs(closeTradePnl); }
          if (st.riskDollar > 0) sumR += closeTradePnl / st.riskDollar;
          st.hasPos = false;
        }
      }
    }

    // 2) Evaluate new entries at bar ts close
    let snap = calcMtmEquity();
    for (const st of states.values()) {
      const idx = barLookup.get(st.item.meta.symbol).get(ts);
      if (idx === undefined) continue;
      const series = st.item.series;
      if (idx < WARMUP || idx >= series.n - 1) continue;
      const cfg = st.cfg;
      const b = series.bars[idx];

      const cdCheck = cfg.round1Cooldown ? (idx - st.lastSig >= 4) : (!st.hasPos && idx - st.lastSig >= 4);
      if (!cdCheck) continue;

      const bbMid = cfg.bbLen === 20 ? series.bb20Mid : series.bb42Mid;
      const bbSd = cfg.bbLen === 20 ? series.bb20Sd : series.bb42Sd;
      if (Number.isNaN(series.ema200[idx]) || Number.isNaN(series.atr14[idx]) || Number.isNaN(series.rsi7[idx]) || Number.isNaN(bbMid[idx]) || Number.isNaN(bbSd[idx])) continue;
      if (cfg.useEffAtr && Number.isNaN(series.atr42[idx])) continue;
      if (cfg.skipWeekend && (b.utcDay === 0 || b.utcDay === 6)) continue;

      const effAtr = cfg.useEffAtr ? Math.max(series.atr14[idx], series.atr42[idx]) : series.atr14[idx];
      if (!(effAtr > 0)) continue;
      const rng = b.h - b.l, body = Math.abs(b.c - b.o);
      if (cfg.minBarRatio > 0 && rng < cfg.minBarRatio * effAtr) continue;
      if (body > cfg.maxBodyMult * effAtr) continue;

      const dBull = cfg.daily34Only ? series.daily.d34B[idx] : series.daily.d1034B[idx];
      const dBear = cfg.daily34Only ? series.daily.d34S[idx] : series.daily.d1034S[idx];
      const trendOkL = (!series.daily.dReady[idx] || dBull) && (!cfg.useEma200 || b.c > series.ema200[idx]);
      const trendOkS = (!series.daily.dReady[idx] || dBear) && (!cfg.useEma200 || b.c < series.ema200[idx]);

      const bbLo = bbMid[idx] - cfg.bbMult * bbSd[idx];
      const bbHi = bbMid[idx] + cfg.bbMult * bbSd[idx];
      const bbLo1 = bbMid[idx - 1] - cfg.bbMult * bbSd[idx - 1];
      const bbHi1 = bbMid[idx - 1] + cfg.bbMult * bbSd[idx - 1];
      const rMin2 = Math.min(series.rsi7[idx], series.rsi7[idx - 1]);
      const rMax2 = Math.max(series.rsi7[idx], series.rsi7[idx - 1]);

      const extL = (b.l <= bbLo || series.bars[idx - 1].l <= bbLo1) && rMin2 <= cfg.rsiCut;
      const extS = (b.h >= bbHi || series.bars[idx - 1].h >= bbHi1) && rMax2 >= (100.0 - cfg.rsiCut);

      let sDir = 0;
      if (trendOkL && extL && b.c > bbLo && b.c > b.o && series.rsi7[idx] > series.rsi7[idx - 1]) sDir = 1;
      else if (trendOkS && extS && b.c < bbHi && b.c < b.o && series.rsi7[idx] < series.rsi7[idx - 1]) sDir = -1;

      if (sDir !== 0) {
        if (cfg.round1Cooldown) {
          st.lastSig = idx;
          if (st.hasPos) continue;
        } else {
          st.lastSig = idx;
        }

        const sigSl = sDir === 1 ? (b.c - cfg.slMult * effAtr) : (b.c + cfg.slMult * effAtr);
        const ent = series.bars[idx + 1].o;
        const sd = sDir === 1 ? (ent - sigSl) : (sigSl - ent);
        if (sd <= 0 || sd > 4.0 * effAtr) continue;

        const curEq = Math.max(100.0, snap.mtmEq);
        const rDol = curEq * 0.01;
        const maxPosNotional = curEq * 0.25; // 25% equity notional cap per symbol
        const q = Math.min(rDol / sd, maxPosNotional / (ent * (1.0 + FEE)));
        const addNotional = q * ent;
        if (q <= 0 || (snap.grossNotional + addNotional) > curEq * 3.0) {
          skippedByCap++;
          continue;
        }

        const dStrong = (!Number.isNaN(series.daily.dAdx14Out[idx]) && series.daily.dAdx14Out[idx] >= 20.0) ||
          (!Number.isNaN(series.daily.dGapAtrOut[idx]) && series.daily.dGapAtrOut[idx] >= 0.8);
        const hAdxOk = !Number.isNaN(series.adx4h[idx]) && series.adx4h[idx] >= 20.0;
        const hEmaAligned = !Number.isNaN(series.ema50[idx]) && (
          (sDir === 1 && b.c > series.ema200[idx] && series.ema50[idx] > series.ema200[idx]) ||
          (sDir === -1 && b.c < series.ema200[idx] && series.ema50[idx] < series.ema200[idx])
        );
        const useSplit = cfg.splitEnabled && dStrong && hAdxOk && hEmaAligned;

        const entryFee = q * ent * FEE;
        cashEq -= entryFee;

        st.hasPos = true;
        st.dir = sDir;
        st.entryBar = idx + 1;
        st.entry = ent;
        st.qty = q;
        st.remQty = q;
        st.curSl = sigSl;
        st.tp1 = sDir === 1 ? (ent + cfg.tp1R * sd) : (ent - cfg.tp1R * sd);
        st.tp2 = sDir === 1 ? (ent + cfg.tp2R * sd) : (ent - cfg.tp2R * sd);
        st.bePx = sDir === 1 ? (ent * 1.0012) : (ent * 0.9988);
        st.splitActive = useSplit;
        st.tp1Hit = false;
        st.peakFav = ent;
        st.riskDollar = rDol;
        st.realizedPnl = -entryFee;

        snap.grossNotional += addNotional;
        snap.activeCount += 1;
      }
    }

    // 3) Snapshot MTM equity & stats
    snap = calcMtmEquity();
    if (snap.mtmEq > peakMtmEq) peakMtmEq = snap.mtmEq;
    const ddPct = peakMtmEq > 0 ? (peakMtmEq - snap.mtmEq) / peakMtmEq * 100.0 : 0.0;
    if (ddPct > maxDdPct) maxDdPct = ddPct;
    if (snap.activeCount > maxConcurrent) maxConcurrent = snap.activeCount;
    sumConcurrent += snap.activeCount;
    sumLevRatio += snap.mtmEq > 0 ? (snap.grossNotional / snap.mtmEq) : 0.0;

    const dObj = new Date(ts);
    const utcKey = dObj.getUTCFullYear() * 10000 + (dObj.getUTCMonth() + 1) * 100 + dObj.getUTCDate();
    dailyEqMap.set(utcKey, snap.mtmEq);

    const ym = `${dObj.getUTCFullYear()}-${String(dObj.getUTCMonth() + 1).padStart(2, '0')}`;
    if (!monthlyStartEnd.has(ym)) monthlyStartEnd.set(ym, { startEq: snap.mtmEq, endEq: snap.mtmEq });
    else monthlyStartEnd.get(ym).endEq = snap.mtmEq;
  }

  // Close any open positions at end of timeline
  for (const st of states.values()) {
    if (st.hasPos) {
      const lastPx = st.item.series.bars[st.item.series.n - 1].c;
      const gross = st.dir === 1 ? st.remQty * (lastPx - st.entry) : st.remQty * (st.entry - lastPx);
      const legNet = gross - st.remQty * lastPx * FEE;
      cashEq += legNet;
      st.realizedPnl += legNet;
      totalTrades++;
      if (st.realizedPnl > 0) { winTrades++; sumGw += st.realizedPnl; }
      else { sumGl += Math.abs(st.realizedPnl); }
      if (st.riskDollar > 0) sumR += st.realizedPnl / st.riskDollar;
      st.hasPos = false;
    }
  }

  const finalEq = cashEq;
  const totalRetPct = (finalEq / initEq - 1.0) * 100.0;
  const days = Math.max(1, (timeline[timeline.length - 1] - timeline[0]) / 86400000.0);
  const cagrPct = days >= 30 ? (Math.pow(Math.max(0.01, finalEq / initEq), 365.0 / days) - 1.0) * 100.0 : totalRetPct;
  const calmar = maxDdPct > 0.05 ? (cagrPct / maxDdPct) : (cagrPct > 0 ? 99.0 : 0.0);

  // Daily Sharpe ratio (365 trading days/year for 24x7 crypto/tradfi perps)
  const dKeys = Array.from(dailyEqMap.keys()).sort((a, b) => a - b);
  const dRets = [];
  for (let i = 1; i < dKeys.length; i++) {
    const prev = dailyEqMap.get(dKeys[i - 1]);
    const cur = dailyEqMap.get(dKeys[i]);
    if (prev > 0) dRets.push((cur - prev) / prev);
  }
  let sharpe = 0.0;
  if (dRets.length > 5) {
    const mean = dRets.reduce((a, b) => a + b, 0) / dRets.length;
    const varSum = dRets.reduce((a, b) => a + (b - mean) * (b - mean), 0) / (dRets.length - 1);
    const sd = Math.sqrt(varSum);
    if (sd > 0) sharpe = (mean / sd) * Math.sqrt(365.0);
  }

  const monthlyReturns = [];
  const yms = Array.from(monthlyStartEnd.keys()).sort();
  let prevMonthEnd = initEq;
  for (const ym of yms) {
    const m = monthlyStartEnd.get(ym);
    const rPct = prevMonthEnd > 0 ? ((m.endEq - prevMonthEnd) / prevMonthEnd * 100.0) : 0.0;
    monthlyReturns.push({ month: ym, retPct: Number(rPct.toFixed(2)), endEq: Number(m.endEq.toFixed(2)) });
    prevMonthEnd = m.endEq;
  }

  const pf = sumGl > 0 ? sumGw / sumGl : (sumGw > 0 ? 99.0 : 0.0);
  const wr = totalTrades > 0 ? winTrades * 100.0 / totalTrades : 0.0;

  return {
    portName,
    schemeId,
    symbolCount: symDataList.length,
    days: Number(days.toFixed(1)),
    startBjt: new Date(timeline[0] + 8 * 3600000).toISOString().slice(0, 16).replace('T', ' '),
    endBjt: new Date(timeline[timeline.length - 1] + 8 * 3600000).toISOString().slice(0, 16).replace('T', ' '),
    executedTrades: totalTrades,
    skippedByCap,
    wr: Number(wr.toFixed(1)),
    pf: Number(Math.min(99.0, pf).toFixed(2)),
    expR: totalTrades > 0 ? Number((sumR / totalTrades).toFixed(3)) : 0.0,
    finalEq: Number(finalEq.toFixed(2)),
    totalRetPct: Number(totalRetPct.toFixed(2)),
    cagrPct: Number(cagrPct.toFixed(1)),
    maxDdPct: Number(maxDdPct.toFixed(2)),
    calmar: Number(Math.min(99.0, calmar).toFixed(2)),
    sharpe: Number(sharpe.toFixed(2)),
    maxConcurrent,
    avgConcurrent: Number((sumConcurrent / timeline.length).toFixed(2)),
    avgGrossLevPct: Number((sumLevRatio * 100.0 / timeline.length).toFixed(1)),
    monthlyReturns,
  };
}

// Regression sanity check against original 19-symbol baseline CSVs
function runBaselineRegression() {
  const checks = [
    { file: 'bn_crypto_BTCUSDT_4h.csv', sym: 'BTCUSDT', isCrypto: true, expNMin: 30, expPfMin: 1.1 },
    { file: 'bn_us_NVDAUSDT_4h.csv', sym: 'NVDAUSDT', isCrypto: false, expN: 9, expWr: 66.7, expPf: 2.14 },
    { file: 'bn_us_SOXLUSDT_4h.csv', sym: 'SOXLUSDT', isCrypto: false, expN: 9, expWr: 77.8, expPf: 5.35 },
    { file: 'bn_us_AAPLUSDT_4h.csv', sym: 'AAPLUSDT', isCrypto: false, expN: 9, expWr: 66.7, expPf: 1.72 },
  ];
  const out = [];
  for (const c of checks) {
    const bars = loadCsv(path.join(BASE_DATA_DIR, c.file));
    const series = precomputeSeries(bars);
    const r = runSingleSymbol(series, c.sym, c.isCrypto, getSchemeCfg('S3_SINGLE', c.isCrypto));
    out.push({ sym: c.sym, n: r.all.n, wr: r.all.wr, pf: r.all.pf, retPct: r.retPct });
    if (c.expN !== undefined) {
      if (r.all.n !== c.expN || Math.abs(r.all.wr - c.expWr) > 0.2 || Math.abs(r.all.pf - c.expPf) > 0.03) {
        throw new Error(`Regression mismatch on ${c.sym}: got N=${r.all.n}, WR=${r.all.wr}, PF=${r.all.pf}; expected N=${c.expN}, WR=${c.expWr}, PF=${c.expPf}`);
      }
    }
  }
  return out;
}

function main() {
  const reg = runBaselineRegression();
  console.log('REGRESSION_OK:', JSON.stringify(reg));

  const metaPayload = JSON.parse(fs.readFileSync(META_PATH, 'utf8'));
  const items = metaPayload.items;

  const symData = items.map(m => {
    const bars = loadCsv(path.join(SCALE_DIR, m.csvFile));
    return { meta: m, series: precomputeSeries(bars) };
  });

  const schemeIds = ['S1_SAVE', 'S2_TREND2E', 'S3_SINGLE', 'S4_STRICT'];
  const groups = [
    { key: 'us', name: '美股正股市值前 50（主池）' },
    { key: 'etf', name: '币安热门美股 ETF（8 只补充组）' },
    { key: 'crypto', name: '加密主流市值前 10' },
  ];

  // Run all 68 x 4
  const perSymbol = {}; // symbol -> { meta, schemes: { S1_SAVE: ..., ... } }
  for (const d of symData) {
    const isCrypto = d.meta.group === 'crypto';
    const scMap = {};
    for (const sid of schemeIds) {
      const r = runSingleSymbol(d.series, d.meta.symbol, isCrypto, getSchemeCfg(sid, isCrypto));
      scMap[sid] = r;
    }
    perSymbol[d.meta.symbol] = { meta: d.meta, schemes: scMap };
  }

  // Group summary matrix
  const groupSummaries = [];
  for (const g of groups) {
    const gSyms = symData.filter(d => d.meta.group === g.key);
    for (const sid of schemeIds) {
      const rList = gSyms.map(d => perSymbol[d.meta.symbol].schemes[sid]);
      const cfg = getSchemeCfg(sid, g.key === 'crypto');
      groupSummaries.push(aggregateGroup(g.name, sid, cfg.schemeName, rList));
    }
  }

  // Composite performance ranking under S1_SAVE (for WhiteList Top 10 US + Top 5 Crypto)
  function scoreSymbol(entry) {
    const s1 = entry.schemes.S1_SAVE;
    const vol = entry.meta.vol24hM;
    const minN = entry.meta.group === 'crypto' ? 10 : 5;
    const eligible = s1.all.n >= minN && vol >= 0.5;
    const pfCapped = Math.min(5.0, s1.all.pf);
    const oosPfCapped = s1.oos.n > 0 ? Math.min(5.0, s1.oos.pf) : 0.0;
    const retDdCapped = Math.max(-3.0, Math.min(5.0, s1.retDdRatio));
    const score = (pfCapped * 25.0) + (oosPfCapped * 25.0) + (s1.all.expR * 40.0) + (retDdCapped * 10.0) + (s1.all.wr * 0.4) - (s1.maxDdPct * 1.2);
    return {
      symbol: entry.meta.symbol,
      cnName: entry.meta.cnName,
      group: entry.meta.group,
      mcapRank: entry.meta.rank,
      vol24hM: vol,
      eligible,
      score: Number(score.toFixed(2)),
      s1: {
        n: s1.all.n, wr: s1.all.wr, payoff: s1.all.payoff, pf: s1.all.pf, expR: s1.all.expR,
        retPct: s1.retPct, maxDdPct: s1.maxDdPct, retDdRatio: s1.retDdRatio,
        oosN: s1.oos.n, oosWr: s1.oos.wr, oosPf: s1.oos.pf,
      }
    };
  }

  const usScores = Object.values(perSymbol)
    .filter(e => e.meta.group === 'us')
    .map(scoreSymbol)
    .sort((a, b) => (b.eligible - a.eligible) || (b.score - a.score));

  const cryptoScores = Object.values(perSymbol)
    .filter(e => e.meta.group === 'crypto')
    .map(scoreSymbol)
    .sort((a, b) => (b.eligible - a.eligible) || (b.score - a.score));

  const perfTop10UsSyms = new Set(usScores.slice(0, 10).map(x => x.symbol));
  const perfTop5CrSyms = new Set(cryptoScores.slice(0, 5).map(x => x.symbol));

  // Shared-account concurrent portfolios
  const portfolios = [
    runSharedPortfolio('美股正股 50 组合（方案1·省心挂单）', symData.filter(d => d.meta.group === 'us'), 'S1_SAVE'),
    runSharedPortfolio('加密主流 10 组合（方案1·省心单一）', symData.filter(d => d.meta.group === 'crypto'), 'S1_SAVE'),
    runSharedPortfolio('加密主流 10 组合（方案2·趋势增强2E）', symData.filter(d => d.meta.group === 'crypto'), 'S2_TREND2E'),
    runSharedPortfolio('市值核心 15 组合（美股前10+加密前5·方案1）', symData.filter(d => d.meta.isTopCore), 'S1_SAVE'),
    runSharedPortfolio('全市场 68 组合（方案1·省心挂单）', symData, 'S1_SAVE'),
    runSharedPortfolio('绩效优选白名单 15 组合（绩效前10美股+前5加密·方案1）', symData.filter(d => perfTop10UsSyms.has(d.meta.symbol) || perfTop5CrSyms.has(d.meta.symbol)), 'S1_SAVE'),
  ];

  // Strip _raw* internal fields before JSON dump
  const cleanPerSymbol = {};
  for (const [sym, val] of Object.entries(perSymbol)) {
    const cleanSchemes = {};
    for (const [sid, r] of Object.entries(val.schemes)) {
      const { _rawAll, _rawIs, _rawOos, _rawLong, _rawShort, ...rest } = r;
      cleanSchemes[sid] = rest;
    }
    cleanPerSymbol[sym] = { meta: val.meta, schemes: cleanSchemes };
  }

  const outPayload = {
    generatedAtBjt: new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 19).replace('T', ' '),
    fetchedAtBjt: metaPayload.fetchedAtBjt,
    regressionCheck: reg,
    delayedMegacaps: metaPayload.delayedMegacaps,
    groupSummaries,
    portfolios,
    usPerfRanking: usScores,
    cryptoPerfRanking: cryptoScores,
    perSymbol: cleanPerSymbol,
  };

  fs.writeFileSync(OUT_JSON, JSON.stringify(outPayload, null, 2), 'utf8');
  console.log('SCALE_BACKTEST_OK ->', OUT_JSON);
  for (const gs of groupSummaries) {
    console.log(`${gs.groupName} | ${gs.schemeId} | N=${gs.all.n} WR=${gs.all.wr}% Payoff=${gs.all.payoff} PF=${gs.all.pf} ExpR=${gs.all.expR} AvgRet=${gs.avgRetPct}% WstDD=${gs.worstDdPct}% WinS=${gs.winSyms}/${gs.symCount} | OOS_WR=${gs.oos.wr}% OOS_PF=${gs.oos.pf}`);
  }
  console.log('--- PORTFOLIOS ---');
  for (const p of portfolios) {
    console.log(`${p.portName} | N=${p.executedTrades}(skip=${p.skippedByCap}) | WR=${p.wr}% PF=${p.pf} Ret=${p.totalRetPct}% CAGR=${p.cagrPct}% MaxDD=${p.maxDdPct}% Calmar=${p.calmar} Sharpe=${p.sharpe} MaxPos=${p.maxConcurrent}`);
  }
}

main();
