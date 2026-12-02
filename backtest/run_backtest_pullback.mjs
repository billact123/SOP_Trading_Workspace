import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const BASE_DIR = path.dirname(fileURLToPath(import.meta.url));
const DATA_DIR = path.join(BASE_DIR, 'data');

const US_SYMS = ['QQQ', 'NVDA', 'MSFT', 'GOOGL', 'META', 'TSLA', 'AAPL', 'CAT', 'ASML', 'LLY'];
const CRYPTO_SYMS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT', 'AVAXUSDT', 'DOGEUSDT'];

function loadCsv(filePath) {
  const txt = fs.readFileSync(filePath, 'utf8').trim();
  const lines = txt.split(/\r?\n/);
  const out = [];
  for (let i = 1; i < lines.length; i++) {
    const p = lines[i].split(',');
    if (p.length < 7) continue;
    out.push({
      openMs: Number(p[0]),
      closeMs: Number(p[1]),
      o: Number(p[2]),
      h: Number(p[3]),
      l: Number(p[4]),
      c: Number(p[5]),
      v: Number(p[6]),
    });
  }
  return out;
}

// Pair intraday US 2H bars within the same UTC/NY session date into clean 4H bars
function resampleUs2hTo4h(bars2h) {
  const out = [];
  let cur = null;
  let curDay = '';
  let countInDay = 0;
  for (const b of bars2h) {
    // Shift -5h so US RTH bars fall cleanly on their NY session date
    const nyDay = new Date(b.openMs - 5 * 3600 * 1000).toISOString().slice(0, 10);
    if (nyDay !== curDay || countInDay >= 2) {
      if (cur) out.push(cur);
      curDay = nyDay;
      countInDay = 1;
      cur = { ...b };
    } else {
      cur.closeMs = b.closeMs;
      cur.h = Math.max(cur.h, b.h);
      cur.l = Math.min(cur.l, b.l);
      cur.c = b.c;
      cur.v += b.v;
      countInDay++;
    }
  }
  if (cur) out.push(cur);
  return out;
}

// ============================================================================
// Exact Pine Script v5 Math Primitives
// ============================================================================
function pineSma(arr, len) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  let sum = 0, valid = 0;
  for (let i = 0; i < n; i++) {
    const x = arr[i];
    if (Number.isFinite(x)) { sum += x; valid++; }
    else { sum = 0; valid = 0; continue; }
    if (i >= len && Number.isFinite(arr[i - len])) sum -= arr[i - len];
    if (valid >= len) out[i] = sum / len;
  }
  return out;
}

function pineEma(arr, len) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  const alpha = 2 / (len + 1);
  let sum = 0, cnt = 0, seeded = false;
  for (let i = 0; i < n; i++) {
    const x = arr[i];
    if (!Number.isFinite(x)) { sum = 0; cnt = 0; seeded = false; continue; }
    if (!seeded) {
      sum += x; cnt++;
      if (cnt === len) { out[i] = sum / len; seeded = true; }
    } else {
      out[i] = alpha * x + (1 - alpha) * out[i - 1];
    }
  }
  return out;
}

function pineRma(arr, len) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  let sum = 0, cnt = 0, seeded = false;
  for (let i = 0; i < n; i++) {
    const x = arr[i];
    if (!Number.isFinite(x)) { sum = 0; cnt = 0; seeded = false; continue; }
    if (!seeded) {
      sum += x; cnt++;
      if (cnt === len) { out[i] = sum / len; seeded = true; }
    } else {
      out[i] = (out[i - 1] * (len - 1) + x) / len;
    }
  }
  return out;
}

function pineTr(bars) {
  const n = bars.length;
  const out = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    if (i === 0) out[i] = bars[i].h - bars[i].l;
    else {
      const pc = bars[i - 1].c;
      out[i] = Math.max(bars[i].h - bars[i].l, Math.abs(bars[i].h - pc), Math.abs(bars[i].l - pc));
    }
  }
  return out;
}

function pineAtr(bars, len) { return pineRma(pineTr(bars), len); }

function pineStdev(arr, len) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  for (let i = len - 1; i < n; i++) {
    let sum = 0, ok = true;
    for (let j = i - len + 1; j <= i; j++) { if (!Number.isFinite(arr[j])) { ok = false; break; } sum += arr[j]; }
    if (!ok) continue;
    const m = sum / len;
    let sq = 0;
    for (let j = i - len + 1; j <= i; j++) sq += (arr[j] - m) ** 2;
    out[i] = Math.sqrt(sq / len);
  }
  return out;
}

function pineHighest(arr, len) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  for (let i = len - 1; i < n; i++) {
    let m = -Infinity, ok = true;
    for (let j = i - len + 1; j <= i; j++) { if (!Number.isFinite(arr[j])) { ok = false; break; } if (arr[j] > m) m = arr[j]; }
    if (ok) out[i] = m;
  }
  return out;
}

function pineLowest(arr, len) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  for (let i = len - 1; i < n; i++) {
    let m = Infinity, ok = true;
    for (let j = i - len + 1; j <= i; j++) { if (!Number.isFinite(arr[j])) { ok = false; break; } if (arr[j] < m) m = arr[j]; }
    if (ok) out[i] = m;
  }
  return out;
}

function pineRsi(arr, len) {
  const n = arr.length;
  const up = new Float64Array(n).fill(NaN);
  const dn = new Float64Array(n).fill(NaN);
  for (let i = 1; i < n; i++) {
    const d = arr[i] - arr[i - 1];
    up[i] = d > 0 ? d : 0;
    dn[i] = d < 0 ? -d : 0;
  }
  const avgUp = pineRma(up, len);
  const avgDn = pineRma(dn, len);
  const out = new Float64Array(n).fill(NaN);
  for (let i = 0; i < n; i++) {
    if (Number.isFinite(avgUp[i]) && Number.isFinite(avgDn[i])) {
      out[i] = avgDn[i] === 0 ? 100 : 100 - 100 / (1 + avgUp[i] / avgDn[i]);
    }
  }
  return out;
}

function computeBarssince(boolArr) {
  const n = boolArr.length;
  const out = new Int32Array(n).fill(-1);
  let last = -1;
  for (let i = 0; i < n; i++) {
    if (boolArr[i]) last = i;
    out[i] = last >= 0 ? i - last : -1;
  }
  return out;
}

function computeMacdV(bars) {
  const closes = bars.map((b) => b.c);
  const ema12 = pineEma(closes, 12);
  const ema26 = pineEma(closes, 26);
  const atr26 = pineAtr(bars, 26);
  const n = bars.length;
  const mv = new Float64Array(n).fill(NaN);
  for (let i = 0; i < n; i++) {
    if (Number.isFinite(ema12[i]) && Number.isFinite(ema26[i]) && Number.isFinite(atr26[i]) && atr26[i] > 0) {
      mv[i] = ((ema12[i] - ema26[i]) / atr26[i]) * 100.0;
    }
  }
  const sig = pineEma(mv, 9);
  const hist = new Float64Array(n).fill(NaN);
  for (let i = 0; i < n; i++) {
    if (Number.isFinite(mv[i]) && Number.isFinite(sig[i])) hist[i] = mv[i] - sig[i];
  }
  return { mv, sig, hist };
}

function computeIndicators(bars, dailyBars, preset) {
  const n = bars.length;
  const closes = bars.map((b) => b.c);
  const highs = bars.map((b) => b.h);
  const lows = bars.map((b) => b.l);
  const vols = bars.map((b) => b.v);

  const ema20 = pineEma(closes, 20);
  const ema50 = pineEma(closes, 50);
  const ema144 = pineEma(closes, 144);
  const ema200 = pineEma(closes, 200);
  const atr14 = pineAtr(bars, 14);
  const volMa = pineSma(vols, 20);
  const rsi7 = pineRsi(closes, 7);
  const { mv, sig: mvSig, hist: mvHist } = computeMacdV(bars);
  const low5 = pineLowest(lows, 5);
  const high5 = pineHighest(highs, 5);
  const low10 = pineLowest(lows, 10);
  const high10 = pineHighest(highs, 10);

  // VixFix
  const hiC20 = pineHighest(closes, 20);
  const wvf = new Float64Array(n).fill(NaN);
  for (let i = 0; i < n; i++) if (Number.isFinite(hiC20[i]) && hiC20[i] > 0) wvf[i] = ((hiC20[i] - lows[i]) / hiC20[i]) * 100;
  const wvfStd = pineStdev(wvf, 20), wvfMid = pineSma(wvf, 20), wvfHiQ = pineHighest(wvf, preset.vixLb);
  const isFear = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    if (Number.isFinite(wvf[i]) && Number.isFinite(wvfMid[i]) && Number.isFinite(wvfStd[i]) && Number.isFinite(wvfHiQ[i])) {
      if (wvf[i] >= wvfMid[i] + preset.vixMult * wvfStd[i] || wvf[i] >= wvfHiQ[i] * 0.85) isFear[i] = 1;
    }
  }
  const bsFear = computeBarssince(isFear);

  // HTF Daily indicators
  const dC = dailyBars.map((b) => b.c);
  const dEma50 = pineEma(dC, 50);
  const dEma144 = pineEma(dC, 144);
  const dEma200 = pineEma(dC, 200);
  const { mv: dMv, sig: dMvSig } = computeMacdV(dailyBars);

  return {
    n, closes, highs, lows, vols,
    ema20, ema50, ema144, ema200, atr14, volMa, rsi7,
    mv, mvSig, mvHist, low5, high5, low10, high10, bsFear,
    dC, dEma50, dEma144, dEma200, dMv, dMvSig,
  };
}

// Generate strictly zero-lookahead events (events.length === bars.length, events[i].i === i)
function generatePullbackEvents(bars, dailyBars, ind, strategy) {
  const n = bars.length;
  const events = new Array(n);
  events[0] = { i: 0, longSig: null, shortSig: null, warnOb: false, warnOs: false, atr: ind.atr14[0] };

  let dPtr = -1;
  let lastLong = -999, lastShort = -999;

  for (let i = 1; i < n; i++) {
    while (dPtr + 1 < dailyBars.length && dailyBars[dPtr + 1].closeMs <= bars[i].closeMs) {
      dPtr++;
    }

    const eff200 = Number.isFinite(ind.ema200[i]) ? ind.ema200[i] : Number.isFinite(ind.ema144[i]) ? ind.ema144[i] : ind.ema50[i];
    const a14 = ind.atr14[i];
    const mv = ind.mv[i], mvPrev = ind.mv[i - 1];
    const warnOb = Number.isFinite(mvPrev) && mvPrev > 150.0 && mv < mvPrev;
    const warnOs = Number.isFinite(mvPrev) && mvPrev < -150.0 && mv > mvPrev;

    if (i < 35 || dPtr < 0 || !Number.isFinite(eff200) || !Number.isFinite(ind.ema50[i]) || !Number.isFinite(ind.ema20[i]) ||
        !Number.isFinite(a14) || a14 <= 0 || !Number.isFinite(mv) || !Number.isFinite(ind.mvSig[i]) ||
        !Number.isFinite(ind.mvHist[i - 1]) || !Number.isFinite(ind.mvHist[i - 2])) {
      events[i] = { i, longSig: null, shortSig: null, warnOb, warnOs, atr: a14 };
      continue;
    }

    const dEff = Number.isFinite(ind.dEma200[dPtr]) ? ind.dEma200[dPtr] : Number.isFinite(ind.dEma144[dPtr]) ? ind.dEma144[dPtr] : ind.dEma50[dPtr];
    const dReady = Number.isFinite(dEff);
    const dBull = !dReady || (ind.dC[dPtr] > dEff && (!Number.isFinite(ind.dEma50[dPtr]) || ind.dEma50[dPtr] >= dEff));
    const dBear = !dReady || (ind.dC[dPtr] < dEff && (!Number.isFinite(ind.dEma50[dPtr]) || ind.dEma50[dPtr] <= dEff));

    const locBull = ind.closes[i] > eff200 && ind.ema50[i] > eff200 && (!strategy.locSlope || ind.ema50[i] > ind.ema50[i - 5]);
    const locBear = ind.closes[i] < eff200 && ind.ema50[i] < eff200 && (!strategy.locSlope || ind.ema50[i] < ind.ema50[i - 5]);

    const c = ind.closes[i], o = bars[i].o;
    const recentFear = ind.bsFear[i] >= 0 && ind.bsFear[i] <= 5;
    const mvMin3 = Math.min(mv, ind.mv[i - 1], ind.mv[i - 2]);
    const mvMax3 = Math.max(mv, ind.mv[i - 1], ind.mv[i - 2]);
    const rsiMin3 = Math.min(ind.rsi7[i], ind.rsi7[i - 1], ind.rsi7[i - 2]);
    const rsiMax3 = Math.max(ind.rsi7[i], ind.rsi7[i - 1], ind.rsi7[i - 2]);

    // Sub-conditions
    const m1L = mvMin3 <= (strategy.mvCeil ?? 20) && mvMin3 >= (strategy.mvFloor ?? -60) &&
      ind.mvHist[i] > ind.mvHist[i - 1] && ind.mvHist[i - 1] <= ind.mvHist[i - 2] &&
      c > o && (!strategy.ema50Floor || c >= ind.ema50[i] - 0.5 * a14);
    const m1S = mvMax3 >= -(strategy.mvCeil ?? 20) && mvMax3 <= -(strategy.mvFloor ?? -60) &&
      ind.mvHist[i] < ind.mvHist[i - 1] && ind.mvHist[i - 1] >= ind.mvHist[i - 2] &&
      c < o && (!strategy.ema50Floor || c <= ind.ema50[i] + 0.5 * a14);

    const m2L = (rsiMin3 <= (strategy.rsiOs ?? 32) || (strategy.useFear && recentFear)) &&
      ind.rsi7[i] > ind.rsi7[i - 1] && c > o && c > ind.closes[i - 1] && mv <= 60;
    const m2S = (rsiMax3 >= (100 - (strategy.rsiOs ?? 32))) &&
      ind.rsi7[i] < ind.rsi7[i - 1] && c < o && c < ind.closes[i - 1] && mv >= -60;

    const touchedZoneL = (ind.lows[i] <= ind.ema20[i] + 0.2 * a14 || ind.lows[i - 1] <= ind.ema20[i - 1] + 0.2 * a14) &&
      ind.lows[i] >= ind.ema50[i] - 0.5 * a14;
    const touchedZoneS = (ind.highs[i] >= ind.ema20[i] - 0.2 * a14 || ind.highs[i - 1] >= ind.ema20[i - 1] - 0.2 * a14) &&
      ind.highs[i] <= ind.ema50[i] + 0.5 * a14;
    const m3L = touchedZoneL && c > o && c > ind.ema20[i] && ind.mvHist[i] > ind.mvHist[i - 1] && mv >= -40 && mv <= 70;
    const m3S = touchedZoneS && c < o && c < ind.ema20[i] && ind.mvHist[i] < ind.mvHist[i - 1] && mv <= 40 && mv >= -70;

    // Hybrid: M1 (momentum pullback) OR M2 (panic washout), plus optional zone filter
    let fireL = false, fireS = false, nameL = '', nameS = '', tierL = 'T1', tierS = 'T1';
    if (strategy.kind === 'M1_MACDV') {
      fireL = m1L; fireS = m1S; nameL = 'P1_MV回踩'; nameS = 'P1_MV反抽';
    } else if (strategy.kind === 'M2_RSI_FEAR') {
      fireL = m2L; fireS = m2S; nameL = 'P2_RSI低吸'; nameS = 'P2_RSI高空';
    } else if (strategy.kind === 'M3_EMA_ZONE') {
      fireL = m3L; fireS = m3S; nameL = 'P3_均线带回踩'; nameS = 'P3_均线带反抽';
    } else if (strategy.kind === 'M4_M1_M2_HYBRID') {
      if (m1L) { fireL = true; nameL = m2L ? 'P1+P2共振' : 'P1_MV回踩'; tierL = 'T1'; }
      else if (m2L) { fireL = true; nameL = 'P2_急洗低吸'; tierL = 'T2'; }
      if (m1S) { fireS = true; nameS = m2S ? 'P1+P2共振' : 'P1_MV反抽'; tierS = 'T1'; }
      else if (m2S) { fireS = true; nameS = 'P2_急冲高空'; tierS = 'T2'; }
    } else if (strategy.kind === 'M5_M1_M3_HYBRID') {
      if (m1L) { fireL = true; nameL = m3L ? 'P1+P3共振' : 'P1_MV回踩'; tierL = 'T1'; }
      else if (m3L) { fireL = true; nameL = 'P3_价值带回踩'; tierL = 'T2'; }
      if (m1S) { fireS = true; nameS = m3S ? 'P1+P3共振' : 'P1_MV反抽'; tierS = 'T1'; }
      else if (m3S) { fireS = true; nameS = 'P3_价值带反抽'; tierS = 'T2'; }
    }

    const cool = strategy.cooldown ?? 6;
    const canL = (i - lastLong >= cool) && dBull && locBull;
    const canS = (i - lastShort >= cool) && dBear && locBear;

    let longSig = null, shortSig = null;
    if (canL && fireL) {
      const sl = Math.min(ind.low5[i], bars[i].l) - a14 * (strategy.slAtr ?? 0.5);
      const estRisk = c - sl;
      if (estRisk > a14 * 0.3 && estRisk <= a14 * (strategy.maxRiskAtr ?? 3.5)) {
        longSig = { dir: 1, tier: tierL, name: nameL, sl, tp1: c + estRisk * (strategy.tpR ?? 1.8), sigClose: c };
        lastLong = i;
      }
    }
    if (canS && fireS) {
      const sl = Math.max(ind.high5[i], bars[i].h) + a14 * (strategy.slAtr ?? 0.5);
      const estRisk = sl - c;
      if (estRisk > a14 * 0.3 && estRisk <= a14 * (strategy.maxRiskAtr ?? 3.5)) {
        shortSig = { dir: -1, tier: tierS, name: nameS, sl, tp1: c - estRisk * (strategy.tpR ?? 1.8), sigClose: c };
        lastShort = i;
      }
    }

    events[i] = { i, longSig, shortSig, warnOb, warnOs, atr: a14 };
  }
  return events;
}

// Strict Zero-Lookahead Portfolio Simulator (Lens 1 + Window Filter + Fixed R Comparison)
function simulatePortfolioAndSignals(bars, events, opts) {
  if (events.length !== bars.length) throw new Error(`Alignment bug: events(${events.length}) !== bars(${bars.length})`);
  for (let k = 0; k < events.length; k++) if (events[k].i !== k) throw new Error(`Index mismatch at ${k}`);

  const { sym, winStartMs, winEndMs, costRate, allowShort, tpR, useTpWarnExit } = opts;
  const riskMap = { T1: 0.015, T2: 0.010 };
  const initEq = 10000;
  let equity = initEq, peakEq = initEq, maxDd = 0;
  let pos = null;
  const trades = [];

  const closePortion = (frac, exitPx, reason, exitBar) => {
    const qty = pos.qty * frac;
    const rawPnl = pos.dir === 1 ? (exitPx - pos.entry) * qty : (pos.entry - exitPx) * qty;
    const fee = exitPx * qty * costRate;
    const net = rawPnl - fee;
    equity += net;
    pos.realizedPnl += net;
    pos.remFrac -= frac;
    if (pos.remFrac <= 1e-6) {
      trades.push({
        sym, dir: pos.dir, tier: pos.tier, name: pos.name,
        entryTs: pos.entryTs, exitTs: bars[exitBar].openMs,
        entry: pos.entry, exit: exitPx, pnl: pos.realizedPnl,
        rMult: pos.riskDollar > 0 ? pos.realizedPnl / pos.riskDollar : 0,
        reason,
      });
      pos = null;
    }
  };

  // Fixed-R standalone evaluator (every signal independent, next bar open entry)
  const fixedTrades = [];
  for (let i = 0; i < bars.length - 1; i++) {
    const b = bars[i];
    if (b.openMs < winStartMs || b.openMs > winEndMs) continue;
    const ev = events[i];
    for (const sig of [ev.longSig, allowShort ? ev.shortSig : null]) {
      if (!sig) continue;
      const entry = bars[i + 1].o;
      const risk = sig.dir === 1 ? entry - sig.sl : sig.sl - entry;
      if (risk <= 0) continue;
      const tp = sig.dir === 1 ? entry + risk * tpR : entry - risk * tpR;
      const costR = (entry * 2 * costRate) / risk;
      let outR = null;
      for (let j = i + 1; j < bars.length; j++) {
        const bj = bars[j];
        const chkOpen = j > i + 1;
        if (sig.dir === 1) {
          if (chkOpen && bj.o <= sig.sl) { outR = (bj.o - entry) / risk - costR; break; }
          if (bj.l <= sig.sl) { outR = -1 - costR; break; }
          if (bj.h >= tp) { outR = tpR - costR; break; }
        } else {
          if (chkOpen && bj.o >= sig.sl) { outR = (entry - bj.o) / risk - costR; break; }
          if (bj.h >= sig.sl) { outR = -1 - costR; break; }
          if (bj.l <= tp) { outR = tpR - costR; break; }
        }
      }
      if (outR === null) {
        const lc = bars[bars.length - 1].c;
        outR = (sig.dir === 1 ? (lc - entry) / risk : (entry - lc) / risk) - costR;
      }
      fixedTrades.push({ sym, dir: sig.dir, tier: sig.tier, name: sig.name, outR });
    }
  }

  // Portfolio Lens 1 simulation strictly inside [winStartMs, winEndMs]
  for (let i = 0; i < bars.length - 1; i++) {
    const b = bars[i];
    const ev = events[i];

    if (pos) {
      if ((pos.dir === 1 && b.o <= pos.curStop) || (pos.dir === -1 && b.o >= pos.curStop)) {
        closePortion(pos.remFrac, b.o, pos.tp1Hit ? 'Trail/BE Gap' : 'SL Gap', i);
      } else if ((pos.dir === 1 && b.l <= pos.curStop) || (pos.dir === -1 && b.h >= pos.curStop)) {
        closePortion(pos.remFrac, pos.curStop, pos.tp1Hit ? 'Trail/BE' : 'SL', i);
      } else {
        if (!pos.tp1Hit && ((pos.dir === 1 && b.h >= pos.tp1) || (pos.dir === -1 && b.l <= pos.tp1))) {
          closePortion(0.5, pos.tp1, 'TP1(50%)', i);
          if (pos) {
            pos.tp1Hit = true;
            pos.curStop = pos.dir === 1 ? Math.max(pos.curStop, pos.entry) : Math.min(pos.curStop, pos.entry);
            pos.peakClose = b.c;
          }
        }
        if (pos && pos.tp1Hit && Number.isFinite(ev.atr)) {
          if (pos.dir === 1) {
            pos.peakClose = Math.max(pos.peakClose, b.c);
            pos.curStop = Math.max(pos.curStop, pos.entry, pos.peakClose - 2.0 * ev.atr);
          } else {
            pos.peakClose = Math.min(pos.peakClose, b.c);
            pos.curStop = Math.min(pos.curStop, pos.entry, pos.peakClose + 2.0 * ev.atr);
          }
          if (useTpWarnExit && ((pos.dir === 1 && ev.warnOb) || (pos.dir === -1 && ev.warnOs))) {
            closePortion(pos.remFrac, bars[i + 1].o, 'TP Warn', i + 1);
          }
        }
      }
    }

    if (b.openMs >= winStartMs && b.openMs <= winEndMs) {
      let mtm = equity;
      if (pos) {
        const remQty = pos.qty * pos.remFrac;
        mtm += pos.dir === 1 ? (b.c - pos.entry) * remQty : (pos.entry - b.c) * remQty;
      }
      if (mtm > peakEq) peakEq = mtm;
      const dd = peakEq > 0 ? (peakEq - mtm) / peakEq : 0;
      if (dd > maxDd) maxDd = dd;
    }

    if (b.openMs < winStartMs || b.openMs > winEndMs) continue;

    const lSig = ev.longSig;
    const sSig = allowShort ? ev.shortSig : null;

    if (pos && pos.dir === 1 && sSig) closePortion(pos.remFrac, bars[i + 1].o, 'OppSignal', i + 1);
    else if (pos && pos.dir === -1 && lSig) closePortion(pos.remFrac, bars[i + 1].o, 'OppSignal', i + 1);

    if (!pos) {
      const chosen = lSig || sSig;
      if (chosen) {
        const entry = bars[i + 1].o;
        const stopDist = chosen.dir === 1 ? entry - chosen.sl : chosen.sl - entry;
        if (stopDist > 0) {
          const tp1 = chosen.dir === 1 ? entry + stopDist * tpR : entry - stopDist * tpR;
          const riskPct = riskMap[chosen.tier] ?? 0.015;
          const riskDollar = equity * riskPct;
          const qty = Math.min(riskDollar / stopDist, (equity * 3.0) / entry);
          if (qty > 0) {
            const fee = entry * qty * costRate;
            equity -= fee;
            pos = {
              dir: chosen.dir, tier: chosen.tier, name: chosen.name,
              entryTs: bars[i + 1].openMs, entry, qty, remFrac: 1.0,
              curStop: chosen.sl, tp1, tp1Hit: false, peakClose: entry,
              riskDollar, realizedPnl: -fee,
            };
          }
        }
      }
    }
  }

  if (pos) {
    // Close at window end bar or last bar
    let closeIdx = bars.length - 1;
    while (closeIdx > 0 && bars[closeIdx].openMs > winEndMs) closeIdx--;
    closePortion(pos.remFrac, bars[closeIdx].c, 'EOW', closeIdx);
  }

  return {
    finalEquity: equity,
    retPct: ((equity - initEq) / initEq) * 100,
    maxDdPct: maxDd * 100,
    trades,
    fixedTrades,
  };
}

function summarize(arr, rField = 'rMult', valField = 'pnl') {
  const n = arr.length;
  if (!n) return { n: 0, winRate: 0, pf: 0, avgR: 0, sumR: 0 };
  let w = 0, gw = 0, gl = 0, sr = 0;
  for (const t of arr) {
    const val = t[valField] ?? t[rField];
    const r = t[rField];
    if (val > 0) { w++; gw += val; } else { gl += Math.abs(val); }
    sr += r;
  }
  return {
    n,
    winRate: Number(((w / n) * 100).toFixed(1)),
    pf: Number((gl > 0 ? gw / gl : gw > 0 ? 99 : 0).toFixed(2)),
    avgR: Number((sr / n).toFixed(3)),
    sumR: Number(sr.toFixed(1)),
  };
}

const STRATEGIES = [
  { id: 'M1_LS_1.8R', label: 'M1 MACD-V回零轴拐头 (L+S, 1.8R)', kind: 'M1_MACDV', allowShort: true, locSlope: true, ema50Floor: false, mvCeil: 20, mvFloor: -60, tpR: 1.8, slAtr: 0.5, maxRiskAtr: 3.5, cooldown: 6 },
  { id: 'M1_LO_1.8R', label: 'M1 MACD-V回零轴拐头 (纯多, 1.8R)', kind: 'M1_MACDV', allowShort: false, locSlope: true, ema50Floor: false, mvCeil: 20, mvFloor: -60, tpR: 1.8, slAtr: 0.5, maxRiskAtr: 3.5, cooldown: 6 },
  { id: 'M1_LS_1.5R_F50', label: 'M1+结构底线 (EMA50撑住, L+S, 1.5R)', kind: 'M1_MACDV', allowShort: true, locSlope: true, ema50Floor: true, mvCeil: 25, mvFloor: -55, tpR: 1.5, slAtr: 0.5, maxRiskAtr: 3.5, cooldown: 6 },
  { id: 'M2_LS_1.5R', label: 'M2 RSI7+VixFix顺势低吸 (L+S, 1.5R)', kind: 'M2_RSI_FEAR', allowShort: true, locSlope: false, useFear: true, rsiOs: 32, tpR: 1.5, slAtr: 0.5, maxRiskAtr: 3.5, cooldown: 6 },
  { id: 'M2_LO_1.5R', label: 'M2 RSI7+VixFix顺势低吸 (纯多, 1.5R)', kind: 'M2_RSI_FEAR', allowShort: false, locSlope: false, useFear: true, rsiOs: 32, tpR: 1.5, slAtr: 0.5, maxRiskAtr: 3.5, cooldown: 6 },
  { id: 'M3_LS_1.5R', label: 'M3 EMA20-50价值带回踩 (L+S, 1.5R)', kind: 'M3_EMA_ZONE', allowShort: true, locSlope: true, tpR: 1.5, slAtr: 0.5, maxRiskAtr: 3.5, cooldown: 6 },
  { id: 'M4_HYB_LS_1.6R', label: 'M4 M1+M2双模式融合 (L+S, 1.6R)', kind: 'M4_M1_M2_HYBRID', allowShort: true, locSlope: true, ema50Floor: false, mvCeil: 20, mvFloor: -60, useFear: true, rsiOs: 32, tpR: 1.6, slAtr: 0.5, maxRiskAtr: 3.5, cooldown: 6 },
  { id: 'M4_HYB_LO_1.6R', label: 'M4 M1+M2双模式融合 (纯多, 1.6R)', kind: 'M4_M1_M2_HYBRID', allowShort: false, locSlope: true, ema50Floor: false, mvCeil: 20, mvFloor: -60, useFear: true, rsiOs: 32, tpR: 1.6, slAtr: 0.5, maxRiskAtr: 3.5, cooldown: 6 },
  { id: 'M5_M1M3_LS_1.6R', label: 'M5 M1+M3价值动能融合 (L+S, 1.6R)', kind: 'M5_M1_M3_HYBRID', allowShort: true, locSlope: true, ema50Floor: false, mvCeil: 20, mvFloor: -60, tpR: 1.6, slAtr: 0.5, maxRiskAtr: 3.5, cooldown: 6 },
];

function evaluateUniverse(label, syms, prefix, tf, preset, costRate) {
  const loaded = syms.map((sym) => {
    const rawBars = tf === '4h' && prefix === 'us'
      ? resampleUs2hTo4h(loadCsv(path.join(DATA_DIR, `us_${sym}_2h.csv`)))
      : loadCsv(path.join(DATA_DIR, `${prefix}_${sym}_${tf}.csv`));
    const dailyBars = tf === '1d' ? rawBars : loadCsv(path.join(DATA_DIR, `${prefix}_${sym}_1d.csv`));
    const ind = computeIndicators(rawBars, dailyBars, preset);
    const lastTs = rawBars[rawBars.length - 1].openMs;
    const start1Y = lastTs - 365 * 86400 * 1000;
    const midSplit = lastTs - 182 * 86400 * 1000;
    return { sym, bars: rawBars, dailyBars, ind, start1Y, midSplit, lastTs };
  });

  const windowStart = new Date(loaded[0].start1Y).toISOString().slice(0, 10);
  const windowMid = new Date(loaded[0].midSplit).toISOString().slice(0, 10);
  const windowEnd = new Date(loaded[0].lastTs).toISOString().slice(0, 10);

  console.log(`\n==================== ${label} [${windowStart} ~ ${windowEnd} | OOS>=${windowMid}] ====================`);
  const results = {};

  for (const st of STRATEGIES) {
    const windows = [
      ['full', (d) => d.start1Y, (d) => d.lastTs],
      ['is',   (d) => d.start1Y, (d) => d.midSplit - 1],
      ['oos',  (d) => d.midSplit, (d) => d.lastTs],
    ];
    const stratOut = { label: st.label, allowShort: st.allowShort };

    for (const [wName, getS, getE] of windows) {
      let l1Trades = [], fxTrades = [], eqSum = 0, worstDd = 0, posSyms = 0;
      const perSym = {};
      for (const item of loaded) {
        const events = generatePullbackEvents(item.bars, item.dailyBars, item.ind, st);
        const sim = simulatePortfolioAndSignals(item.bars, events, {
          sym: item.sym,
          winStartMs: getS(item),
          winEndMs: getE(item),
          costRate,
          allowShort: st.allowShort,
          tpR: st.tpR,
          useTpWarnExit: true,
        });
        l1Trades.push(...sim.trades);
        fxTrades.push(...sim.fixedTrades);
        eqSum += sim.finalEquity;
        if (sim.maxDdPct > worstDd) worstDd = sim.maxDdPct;
        if (sim.retPct > 0) posSyms++;
        const sL1 = summarize(sim.trades, 'rMult', 'pnl');
        perSym[item.sym] = { retPct: Number(sim.retPct.toFixed(2)), maxDdPct: Number(sim.maxDdPct.toFixed(2)), n: sL1.n, winRate: sL1.winRate, pf: sL1.pf };
      }
      const aggL1 = summarize(l1Trades, 'rMult', 'pnl');
      const aggFx = summarize(fxTrades, 'outR', 'outR');
      const aggLong = summarize(l1Trades.filter((t) => t.dir === 1), 'rMult', 'pnl');
      const aggShort = summarize(l1Trades.filter((t) => t.dir === -1), 'rMult', 'pnl');
      const portRet = Number((((eqSum - syms.length * 10000) / (syms.length * 10000)) * 100).toFixed(2));
      const freqPerSymMonth = Number((aggL1.n / syms.length / (wName === 'full' ? 12 : 6)).toFixed(2));
      stratOut[wName] = {
        portRet,
        worstDd: Number(worstDd.toFixed(2)),
        posSyms,
        totSyms: syms.length,
        freqPerSymMonth,
        l1: aggL1,
        longL1: aggLong,
        shortL1: aggShort,
        fixedR: aggFx,
        perSym,
      };
    }

    // Go/No-Go Check on L1 metrics
    const f = stratOut.full;
    const o = stratOut.oos;
    const gatePass =
      f.l1.pf >= 1.35 &&
      o.l1.pf >= 1.25 &&
      o.l1.avgR > 0 &&
      (f.posSyms / f.totSyms) >= 0.6 &&
      f.worstDd <= 15.0;
    stratOut.gatePass = gatePass;
    results[st.id] = stratOut;

    console.log(
      `${st.id.padEnd(18)} | Gate=${gatePass ? 'PASS✅' : 'FAIL❌'} | 1Y: Ret=${String(f.portRet).padStart(5)}% WstDD=${String(f.worstDd).padStart(5)}% Pos=${f.posSyms}/${f.totSyms} L1(n=${String(f.l1.n).padStart(3)}, WR=${f.l1.winRate}%, PF=${f.l1.pf}, R=${f.l1.avgR}) [L:${f.longL1.n}/${f.longL1.pf} S:${f.shortL1.n}/${f.shortL1.pf}] Fx(${f.fixedR.winRate}%, PF=${f.fixedR.pf}) | IS: PF=${stratOut.is.l1.pf}(n=${stratOut.is.l1.n}) | OOS: PF=${o.l1.pf}(n=${o.l1.n}, WR=${o.l1.winRate}%, R=${o.l1.avgR})`
    );
  }
  return results;
}

const usPreset = { vixMult: 2.0, vixLb: 50 };
const crPreset = { vixMult: 2.5, vixLb: 100 };

const report = {
  meta: { generatedAt: new Date().toISOString(), zeroLookahead: true, walkForward: 'IS=first 6M, OOS=last 6M' },
  us_2h: evaluateUniverse('US 10 Stocks 2H (RTH)', US_SYMS, 'us', '2h', usPreset, 0.0003),
  us_4h: evaluateUniverse('US 10 Stocks 4H (Resampled RTH)', US_SYMS, 'us', '4h', usPreset, 0.0003),
  us_1d: evaluateUniverse('US 10 Stocks 1D (RTH)', US_SYMS, 'us', '1d', usPreset, 0.0003),
  crypto_4h: evaluateUniverse('CRYPTO 7 Coins 4H (24x7)', CRYPTO_SYMS, 'crypto', '4h', crPreset, 0.0007),
};

fs.writeFileSync(path.join(BASE_DIR, 'results_pullback.json'), JSON.stringify(report, null, 2), 'utf8');
console.log('\nSaved results_pullback.json');
