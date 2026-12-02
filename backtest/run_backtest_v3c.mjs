import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const BASE_DIR = path.dirname(fileURLToPath(import.meta.url));
const DATA_DIR = path.join(BASE_DIR, 'data');

const CRYPTO_SYMS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT', 'AVAXUSDT', 'DOGEUSDT'];
const US_SYMS = ['QQQ', 'NVDA', 'MSFT', 'GOOGL', 'META', 'TSLA', 'AAPL', 'CAT', 'ASML', 'LLY'];

function loadCsv(filePath) {
  const txt = fs.readFileSync(filePath, 'utf8').trim();
  const lines = txt.split(/\r?\n/);
  const out = [];
  for (let i = 1; i < lines.length; i++) {
    const parts = lines[i].split(',');
    if (parts.length < 7) continue;
    out.push({
      openMs: Number(parts[0]),
      closeMs: Number(parts[1]),
      o: Number(parts[2]),
      h: Number(parts[3]),
      l: Number(parts[4]),
      c: Number(parts[5]),
      v: Number(parts[6]),
    });
  }
  return out;
}

// ============================================================================
// Pine Script v5 Exact Math Primitives
// ============================================================================
function pineSma(arr, len) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  let sum = 0;
  let validCount = 0;
  for (let i = 0; i < n; i++) {
    const x = arr[i];
    if (Number.isFinite(x)) {
      sum += x;
      validCount++;
    } else {
      sum = 0;
      validCount = 0;
      continue;
    }
    if (i >= len) {
      const old = arr[i - len];
      if (Number.isFinite(old)) sum -= old;
    }
    if (validCount >= len) out[i] = sum / len;
  }
  return out;
}

function pineEma(arr, len) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  const alpha = 2 / (len + 1);
  let sum = 0;
  let count = 0;
  let seeded = false;
  for (let i = 0; i < n; i++) {
    const x = arr[i];
    if (!Number.isFinite(x)) {
      sum = 0;
      count = 0;
      seeded = false;
      continue;
    }
    if (!seeded) {
      sum += x;
      count++;
      if (count === len) {
        out[i] = sum / len;
        seeded = true;
      }
    } else {
      out[i] = alpha * x + (1 - alpha) * out[i - 1];
    }
  }
  return out;
}

function pineRma(arr, len) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  let sum = 0;
  let count = 0;
  let seeded = false;
  for (let i = 0; i < n; i++) {
    const x = arr[i];
    if (!Number.isFinite(x)) {
      sum = 0;
      count = 0;
      seeded = false;
      continue;
    }
    if (!seeded) {
      sum += x;
      count++;
      if (count === len) {
        out[i] = sum / len;
        seeded = true;
      }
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

function pineAtr(bars, len) {
  return pineRma(pineTr(bars), len);
}

function pineStdev(arr, len) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  for (let i = len - 1; i < n; i++) {
    let sum = 0;
    let ok = true;
    for (let j = i - len + 1; j <= i; j++) {
      if (!Number.isFinite(arr[j])) { ok = false; break; }
      sum += arr[j];
    }
    if (!ok) continue;
    const mean = sum / len;
    let sq = 0;
    for (let j = i - len + 1; j <= i; j++) {
      const d = arr[j] - mean;
      sq += d * d;
    }
    out[i] = Math.sqrt(sq / len);
  }
  return out;
}

function pineHighest(arr, len) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  for (let i = len - 1; i < n; i++) {
    let m = -Infinity;
    let ok = true;
    for (let j = i - len + 1; j <= i; j++) {
      if (!Number.isFinite(arr[j])) { ok = false; break; }
      if (arr[j] > m) m = arr[j];
    }
    if (ok) out[i] = m;
  }
  return out;
}

function pineLowest(arr, len) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  for (let i = len - 1; i < n; i++) {
    let m = Infinity;
    let ok = true;
    for (let j = i - len + 1; j <= i; j++) {
      if (!Number.isFinite(arr[j])) { ok = false; break; }
      if (arr[j] < m) m = arr[j];
    }
    if (ok) out[i] = m;
  }
  return out;
}

function pineHighestSlice(arr, start, end) {
  if (start < 0) return NaN;
  let m = -Infinity;
  for (let k = start; k <= end; k++) if (arr[k] > m) m = arr[k];
  return m;
}
function pineLowestSlice(arr, start, end) {
  if (start < 0) return NaN;
  let m = Infinity;
  for (let k = start; k <= end; k++) if (arr[k] < m) m = arr[k];
  return m;
}

function pineLinreg(arr, len) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  const sumX = (len * (len - 1)) / 2;
  const sumX2 = ((len - 1) * len * (2 * len - 1)) / 6;
  const denom = len * sumX2 - sumX * sumX;
  for (let i = len - 1; i < n; i++) {
    let sumY = 0;
    let sumXY = 0;
    let ok = true;
    for (let x = 0; x < len; x++) {
      const y = arr[i - (len - 1 - x)];
      if (!Number.isFinite(y)) { ok = false; break; }
      sumY += y;
      sumXY += x * y;
    }
    if (!ok) continue;
    const slope = (len * sumXY - sumX * sumY) / denom;
    const intercept = (sumY - slope * sumX) / len;
    out[i] = intercept + slope * (len - 1);
  }
  return out;
}

function pinePivotHigh(arr, left, right) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  for (let i = left + right; i < n; i++) {
    const p = i - right;
    const val = arr[p];
    if (!Number.isFinite(val)) continue;
    let ok = true;
    for (let j = p - left; j < p; j++) {
      if (!Number.isFinite(arr[j]) || arr[j] > val) { ok = false; break; }
    }
    if (!ok) continue;
    for (let j = p + 1; j <= p + right; j++) {
      if (!Number.isFinite(arr[j]) || arr[j] >= val) { ok = false; break; }
    }
    if (ok) out[i] = val;
  }
  return out;
}

function pinePivotLow(arr, left, right) {
  const n = arr.length;
  const out = new Float64Array(n).fill(NaN);
  for (let i = left + right; i < n; i++) {
    const p = i - right;
    const val = arr[p];
    if (!Number.isFinite(val)) continue;
    let ok = true;
    for (let j = p - left; j < p; j++) {
      if (!Number.isFinite(arr[j]) || arr[j] < val) { ok = false; break; }
    }
    if (!ok) continue;
    for (let j = p + 1; j <= p + right; j++) {
      if (!Number.isFinite(arr[j]) || arr[j] <= val) { ok = false; break; }
    }
    if (ok) out[i] = val;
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

function computeReversalCore(bars, lb = 20, conf = 3) {
  const n = bars.length;
  const lows = bars.map((b) => b.l);
  const highs = bars.map((b) => b.h);
  const ancLo = pineLowest(lows, Math.max(1, lb - 1));
  const ancHi = pineHighest(highs, Math.max(1, lb - 1));
  const isBAnc = new Uint8Array(n);
  const isSAnc = new Uint8Array(n);
  for (let i = 1; i < n; i++) {
    if (Number.isFinite(ancLo[i - 1]) && bars[i].c < ancLo[i - 1]) isBAnc[i] = 1;
    if (Number.isFinite(ancHi[i - 1]) && bars[i].c > ancHi[i - 1]) isSAnc[i] = 1;
  }
  const rUp = new Uint8Array(n);
  const rUpLo = new Float64Array(n).fill(NaN);
  const rDn = new Uint8Array(n);
  const rDnHi = new Float64Array(n).fill(NaN);

  for (let i = conf + 1; i < n; i++) {
    if (!isBAnc[i]) {
      for (let k = 1; k <= conf + 1; k++) {
        if (isBAnc[i - k]) {
          let valid = true;
          for (let j = 1; j < k; j++) {
            if (bars[i - j].c < bars[i - k].l || bars[i - j].c > bars[i - k].h) {
              valid = false;
              break;
            }
          }
          if (valid && bars[i].c > bars[i - k].h) {
            rUp[i] = 1;
            rUpLo[i] = bars[i - k].l;
          }
          break;
        }
      }
    }
    if (!isSAnc[i]) {
      for (let k = 1; k <= conf + 1; k++) {
        if (isSAnc[i - k]) {
          let valid = true;
          for (let j = 1; j < k; j++) {
            if (bars[i - j].c > bars[i - k].h || bars[i - j].c < bars[i - k].l) {
              valid = false;
              break;
            }
          }
          if (valid && bars[i].c < bars[i - k].l) {
            rDn[i] = 1;
            rDnHi[i] = bars[i - k].h;
          }
          break;
        }
      }
    }
  }
  return { rUp, rUpLo, rDn, rDnHi };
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

// ============================================================================
// Signal Generation (v2 + Gentle v3C1 / v3C2 / v3C3)
// ============================================================================
function generateSignals(bars, dailyBars, preset, variant, isLowerTf, opts = {}) {
  const { strictHtf = true, emaAlign = false, cleanMode = false } = opts;
  const n = bars.length;
  const closes = bars.map((b) => b.c);
  const highs = bars.map((b) => b.h);
  const lows = bars.map((b) => b.l);
  const vols = bars.map((b) => b.v);

  const ema50 = pineEma(closes, 50);
  const ema144 = pineEma(closes, 144);
  const ema169 = pineEma(closes, 169);
  const ema200 = pineEma(closes, 200);
  const atr14 = pineAtr(bars, 14);
  const volMa = pineSma(vols, 20);

  // HTF daily computation (zero lookahead)
  const dCloses = dailyBars.map((b) => b.c);
  const dEma200 = pineEma(dCloses, 200);
  const dEma144 = pineEma(dCloses, 144);
  const dEma50 = pineEma(dCloses, 50);
  const dRev = computeReversalCore(dailyBars, 20, 3);
  const dBsRup = computeBarssince(dRev.rUp);
  const dBsRdn = computeBarssince(dRev.rDn);

  const { mv: macdv, sig: macdvSig, hist: macdvHist } = computeMacdV(bars);
  const macdvMin8 = pineLowest(macdv, 8);
  const macdvMax8 = pineHighest(macdv, 8);

  // VixFix
  const wvfHiC = pineHighest(closes, 20);
  const wvf = new Float64Array(n).fill(NaN);
  for (let i = 0; i < n; i++) {
    if (Number.isFinite(wvfHiC[i]) && wvfHiC[i] > 0) {
      wvf[i] = ((wvfHiC[i] - lows[i]) / wvfHiC[i]) * 100.0;
    }
  }
  const wvfStd = pineStdev(wvf, 20);
  const wvfMid = pineSma(wvf, 20);
  const wvfHiQ = pineHighest(wvf, preset.vixLb);
  const isFear = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    const up = Number.isFinite(wvfMid[i]) && Number.isFinite(wvfStd[i]) ? wvfMid[i] + preset.vixMult * wvfStd[i] : NaN;
    const hq = Number.isFinite(wvfHiQ[i]) ? wvfHiQ[i] * 0.85 : NaN;
    if ((Number.isFinite(up) && wvf[i] >= up) || (Number.isFinite(hq) && wvf[i] >= hq)) isFear[i] = 1;
  }
  const bsFear = computeBarssince(isFear);

  // Fixed SQZMOM_DIV_v2
  const sqzBasis = pineSma(closes, 20);
  const sqzDev = pineStdev(closes, 20);
  const sqzRma = pineSma(pineTr(bars), 20);
  const sqzHi20 = pineHighest(highs, 20);
  const sqzLo20 = pineLowest(lows, 20);
  const sqzRawDiff = new Float64Array(n).fill(NaN);
  const sqzOn = new Uint8Array(n);
  const sqzOff = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    if (Number.isFinite(sqzBasis[i]) && Number.isFinite(sqzDev[i]) && Number.isFinite(sqzRma[i])) {
      const upBB = sqzBasis[i] + 2.0 * sqzDev[i];
      const loBB = sqzBasis[i] - 2.0 * sqzDev[i];
      const upKC = sqzBasis[i] + 1.5 * sqzRma[i];
      const loKC = sqzBasis[i] - 1.5 * sqzRma[i];
      if (loBB > loKC && upBB < upKC) sqzOn[i] = 1;
      if (loBB < loKC && upBB > upKC) sqzOff[i] = 1;
    }
    if (Number.isFinite(sqzHi20[i]) && Number.isFinite(sqzLo20[i]) && Number.isFinite(sqzBasis[i])) {
      const avg1 = (sqzHi20[i] + sqzLo20[i]) / 2;
      const avg2 = (avg1 + sqzBasis[i]) / 2;
      sqzRawDiff[i] = closes[i] - avg2;
    }
  }
  const sqzVal = pineLinreg(sqzRawDiff, 20);
  const bsSqzOn = computeBarssince(sqzOn);

  const plArr = pinePivotLow(sqzVal, 5, 3);
  const phArr = pinePivotHigh(sqzVal, 5, 3);
  const bullDiv = new Uint8Array(n);
  const bearDiv = new Uint8Array(n);
  let lastPlIdx = -1, prevPlOsc = NaN, prevPlPx = NaN;
  let lastPhIdx = -1, prevPhOsc = NaN, prevPhPx = NaN;
  for (let i = 8; i < n; i++) {
    if (Number.isFinite(plArr[i])) {
      const dist = lastPlIdx >= 0 ? i - lastPlIdx : -1;
      if (dist >= 2 && dist <= 45 && Number.isFinite(prevPlOsc)) {
        if (sqzVal[i - 3] > prevPlOsc && lows[i - 3] < prevPlPx) bullDiv[i] = 1;
      }
      lastPlIdx = i;
      prevPlOsc = sqzVal[i - 3];
      prevPlPx = lows[i - 3];
    }
    if (Number.isFinite(phArr[i])) {
      const dist = lastPhIdx >= 0 ? i - lastPhIdx : -1;
      if (dist >= 2 && dist <= 45 && Number.isFinite(prevPhOsc)) {
        if (sqzVal[i - 3] < prevPhOsc && highs[i - 3] > prevPhPx) bearDiv[i] = 1;
      }
      lastPhIdx = i;
      prevPhOsc = sqzVal[i - 3];
      prevPhPx = highs[i - 3];
    }
  }
  const bsBullDiv = computeBarssince(bullDiv);
  const bsBearDiv = computeBarssince(bearDiv);

  // Swing Structure (Pivot 3, 2)
  const shB = pinePivotHigh(highs, 3, 2);
  const slB = pinePivotLow(lows, 3, 2);
  let sh0 = NaN, sh1 = NaN, sl0 = NaN, sl1 = NaN;

  const rev = computeReversalCore(bars, 20, 3);
  const prevLowLb = pineLowest(lows, preset.lookBack);
  const prevHighLb = pineHighest(highs, preset.lookBack);
  const boxLowB = pineLowest(lows, 10);
  const boxHighB = pineHighest(highs, 10);
  const low5Arr = pineLowest(lows, 5);
  const high5Arr = pineHighest(highs, 5);

  let bullActive = false, bullLow = 0, bullHigh = 0, bullBars = 0, bullHasVol = false;
  let bearActive = false, bearLow = 0, bearHigh = 0, bearBars = 0, bearHasVol = false;
  let lastLongBar = -999, lastShortBar = -999;
  let dPtr = -1;

  const events = [{ i: 0, longSig: null, shortSig: null, warnOb: false, warnOs: false, atr: atr14[0], dbg: null }];

  for (let i = 1; i < n; i++) {
    if (Number.isFinite(shB[i])) { sh1 = sh0; sh0 = shB[i]; }
    if (Number.isFinite(slB[i])) { sl1 = sl0; sl0 = slB[i]; }

    while (dPtr + 1 < dailyBars.length && dailyBars[dPtr + 1].closeMs <= bars[i].closeMs) {
      dPtr++;
    }

    const effEma200 = Number.isFinite(ema200[i]) ? ema200[i] : Number.isFinite(ema144[i]) ? ema144[i] : ema50[i];
    const effEma144 = Number.isFinite(ema144[i]) ? ema144[i] : effEma200;
    const effEma169 = Number.isFinite(ema169[i]) ? ema169[i] : effEma200;
    const a14 = atr14[i];
    const hasVol = Number.isFinite(vols[i]) && vols[i] > 0 && Number.isFinite(volMa[i]) && volMa[i] > 0;

    let htfBullish = true, htfBearish = true, htfRevBull = false, htfRevBear = false;
    let htfAlignedL = true, htfAlignedS = true, htfEmaStackL = true, htfEmaStackS = true;
    if (dPtr >= 0) {
      const dEff = Number.isFinite(dEma200[dPtr]) ? dEma200[dPtr] : Number.isFinite(dEma144[dPtr]) ? dEma144[dPtr] : dEma50[dPtr];
      if (Number.isFinite(dEff)) {
        htfAlignedL = dailyBars[dPtr].c > dEff;
        htfAlignedS = dailyBars[dPtr].c < dEff;
        if (Number.isFinite(dEma50[dPtr]) && dEma50[dPtr] !== dEff) {
          htfEmaStackL = dEma50[dPtr] > dEff;
          htfEmaStackS = dEma50[dPtr] < dEff;
        }
      }
      if (isLowerTf) {
        const rup = dBsRup[dPtr], rdn = dBsRdn[dPtr];
        htfRevBull = rup >= 0 && rup <= 3 && (rdn < 0 || rup < rdn);
        htfRevBear = rdn >= 0 && rdn <= 3 && (rup < 0 || rdn < rup);
      }
    }
    htfBullish = strictHtf ? htfAlignedL : true;
    htfBearish = strictHtf ? htfAlignedS : true;

    const mv = macdv[i], mvSig = macdvSig[i], mvH = macdvHist[i], mvHPrev = macdvHist[i - 1];
    const mvPrev = macdv[i - 1];
    const macdvRising = Number.isFinite(mvH) && Number.isFinite(mvHPrev) && mvH > mvHPrev;
    const macdvFalling = Number.isFinite(mvH) && Number.isFinite(mvHPrev) && mvH < mvHPrev;
    const recentFear = bsFear[i] >= 0 && bsFear[i] <= 8;
    const recentBullDiv = bsBullDiv[i] >= 0 && bsBullDiv[i] <= 10;
    const recentBearDiv = bsBearDiv[i] >= 0 && bsBearDiv[i] <= 10;
    const recentBullDiv15 = bsBullDiv[i] >= 0 && bsBullDiv[i] <= 15;
    const recentBearDiv15 = bsBearDiv[i] >= 0 && bsBearDiv[i] <= 15;
    const hadSqzOn = bsSqzOn[i] >= 0 && bsSqzOn[i] <= 6;
    const sqzRising = Number.isFinite(sqzVal[i]) && Number.isFinite(sqzVal[i - 1]) && sqzVal[i] > sqzVal[i - 1];
    const sqzFalling = Number.isFinite(sqzVal[i]) && Number.isFinite(sqzVal[i - 1]) && sqzVal[i] < sqzVal[i - 1];

    const isBullAnchor = Number.isFinite(prevLowLb[i - 1]) && closes[i] < prevLowLb[i - 1];
    const isBearAnchor = Number.isFinite(prevHighLb[i - 1]) && closes[i] > prevHighLb[i - 1];
    const isAnchorVolOk = !hasVol || vols[i] > volMa[i] * preset.anchorVol;
    const isConfirmVolOk = !hasVol || vols[i] > volMa[i] * 1.2;

    if (isBullAnchor && isAnchorVolOk) {
      bullActive = true;
      bullLow = lows[i];
      bullHigh = highs[i];
      bullBars = 0;
      bullHasVol = hasVol && vols[i] > volMa[i] * preset.anchorVol;
      bearActive = false;
    }
    if (isBearAnchor && isAnchorVolOk) {
      bearActive = true;
      bearLow = lows[i];
      bearHigh = highs[i];
      bearBars = 0;
      bearHasVol = hasVol && vols[i] > volMa[i] * preset.anchorVol;
      bullActive = false;
    }

    if (bullActive) {
      bullBars += 1;
      if (closes[i] < bullLow || bullBars > 6) bullActive = false;
    }
    if (bearActive) {
      bearBars += 1;
      if (closes[i] > bearHigh || bearBars > 6) bearActive = false;
    }

    let aLongRaw = false, aShortRaw = false, aSlLong = NaN, aSlShort = NaN;
    if (bullActive && bullBars >= 2 && closes[i] > bullHigh && Number.isFinite(effEma200) && Number.isFinite(a14)) {
      const trendOk = closes[i] > effEma200 && htfBullish;
      const macdvOk = Number.isFinite(mv) && mv <= 150.0;
      const subRes = macdvRising || sqzRising || recentFear || recentBullDiv || htfRevBull;
      const sc = 1 + (bullHasVol ? 1 : 0) + (isConfirmVolOk ? 1 : 0) + (subRes && trendOk ? 1 : 0);
      if (trendOk && macdvOk && subRes && sc >= 3) {
        aLongRaw = true;
        aSlLong = bullLow - a14 * 0.5;
      }
      bullActive = false;
    }
    if (bearActive && bearBars >= 2 && closes[i] < bearLow && Number.isFinite(effEma200) && Number.isFinite(a14)) {
      const trendOk = closes[i] < effEma200 && htfBearish;
      const macdvOk = Number.isFinite(mv) && mv >= -150.0;
      const subRes = macdvFalling || sqzFalling || recentBearDiv || htfRevBear;
      const sc = 1 + (bearHasVol ? 1 : 0) + (isConfirmVolOk ? 1 : 0) + (subRes && trendOk ? 1 : 0);
      if (trendOk && macdvOk && subRes && sc >= 3) {
        aShortRaw = true;
        aSlShort = bearHigh + a14 * 0.5;
      }
      bearActive = false;
    }

    if (!Number.isFinite(effEma200) || !Number.isFinite(a14) || !Number.isFinite(mv) || !Number.isFinite(mvSig)) {
      events.push({ i, longSig: null, shortSig: null, warnOb: false, warnOs: false, atr: a14, dbg: null });
      continue;
    }

    // Mode R
    const revUp = rev.rUp[i] === 1;
    const revDn = rev.rDn[i] === 1;
    const rTrendLongRaw = revUp && closes[i] > effEma200 && mv <= 150.0 && (macdvRising || sqzRising || recentFear || recentBullDiv || htfRevBull);
    const rCtrLongRaw = revUp && closes[i] <= effEma200 && (recentFear || (Number.isFinite(macdvMin8[i]) && macdvMin8[i] <= -80) || recentBullDiv || htfRevBull) && (macdvRising || sqzRising) && closes[i] > bars[i].o;
    const rTrendShortRaw = revDn && closes[i] < effEma200 && mv >= -150.0 && (macdvFalling || sqzFalling || recentBearDiv || htfRevBear);
    const rCtrShortRaw = revDn && closes[i] >= effEma200 && ((Number.isFinite(macdvMax8[i]) && macdvMax8[i] >= 80) || recentBearDiv || htfRevBear) && (macdvFalling || sqzFalling) && closes[i] < bars[i].o;

    // Gentle v3C gates
    const dgMode = variant.endsWith('_DG');
    const baseV = dgMode ? variant.slice(0, -3) : variant;
    const isLhDown = Number.isFinite(sh0) && Number.isFinite(sh1) && sh0 < sh1 && closes[i] < sh0;
    const isHlUp = Number.isFinite(sl0) && Number.isFinite(sl1) && sl0 > sl1 && closes[i] > sl0;
    const ema50Ok3 = i >= 3 && Number.isFinite(ema50[i]) && Number.isFinite(ema50[i - 3]);
    const ema50Ok5 = i >= 5 && Number.isFinite(ema50[i]) && Number.isFinite(ema50[i - 5]);

    let t1GateL = true, t1GateS = true;
    if (baseV === 'v3C1') {
      // 温和结构 EMA50 + 拒绝 Lower High (无 EMA20 限制)
      t1GateL = (!ema50Ok3 || closes[i] > ema50[i] || ema50[i] >= ema50[i - 3]) && !isLhDown;
      t1GateS = (!ema50Ok3 || closes[i] < ema50[i] || ema50[i] <= ema50[i - 3]) && !isHlUp;
    } else if (baseV === 'v3C2') {
      // 精准防陷阱：拒绝 Lower High + MACD-V > -25 + 15根内 Bear 顶背离且死叉封锁
      t1GateL = !isLhDown && mv > -25.0 && !(recentBearDiv15 && mv < mvSig);
      t1GateS = !isHlUp && mv < 25.0 && !(recentBullDiv15 && mv > mvSig);
    } else if (baseV === 'v3C3') {
      // 纯动量底线 + EMA50 5周期斜率 + 顶背离死叉封锁 (无 Pivot 滞后)
      t1GateL = (!ema50Ok5 || ema50[i] >= ema50[i - 5]) && mv > -20.0 && !(recentBearDiv15 && mv < mvSig);
      t1GateS = (!ema50Ok5 || ema50[i] <= ema50[i - 5]) && mv < 20.0 && !(recentBullDiv15 && mv > mvSig);
    } else if (baseV === 'v3C6') {
      // 极简反抽防雷 (最终优胜温和方案)：仅拦截 [15根内顶背离+死叉] OR [Lower High 且 MACD-V < 0]
      t1GateL = !((recentBearDiv15 && mv < mvSig) || (isLhDown && mv < 0.0));
      t1GateS = !((recentBullDiv15 && mv > mvSig) || (isHlUp && mv > 0.0));
    }

    const emaAlignL = !emaAlign || ((Number.isFinite(ema50[i]) ? ema50[i] >= effEma200 : true) && (!strictHtf || htfEmaStackL));
    const emaAlignS = !emaAlign || ((Number.isFinite(ema50[i]) ? ema50[i] <= effEma200 : true) && (!strictHtf || htfEmaStackS));

    const aLongPass = aLongRaw && t1GateL && emaAlignL;
    const rTrendLongPass = rTrendLongRaw && t1GateL && (!cleanMode || htfBullish) && emaAlignL;
    const aLongBlk = aLongRaw && !t1GateL;
    const rTrendLongBlk = rTrendLongRaw && !t1GateL && (!cleanMode || htfBullish);

    const aShortPass = aShortRaw && t1GateS && emaAlignS;
    const rTrendShortPass = rTrendShortRaw && t1GateS && (!cleanMode || htfBearish) && emaAlignS;
    const aShortBlk = aShortRaw && !t1GateS;
    const rTrendShortBlk = rTrendShortRaw && !t1GateS && (!cleanMode || htfBearish);

    // Mode B & C
    const sqzReleaseUp = hadSqzOn && ((sqzOff[i] === 1 && sqzVal[i] > 0 && sqzRising) || (sqzVal[i] > 0 && sqzVal[i - 1] <= 0));
    const sqzReleaseDn = hadSqzOn && ((sqzOff[i] === 1 && sqzVal[i] < 0 && sqzFalling) || (sqzVal[i] < 0 && sqzVal[i - 1] >= 0));
    const bLongCond = closes[i] > effEma144 && closes[i] > effEma169 && closes[i] > effEma200 && htfBullish && emaAlignL &&
      sqzReleaseUp && mv >= 15 && mv <= 135 && mv > mvSig && macdvRising &&
      Number.isFinite(prevHighLb[i - 1]) && Number.isFinite(boxHighB[i - 1]) &&
      closes[i] > pineHighestSlice(highs, i - 10, i - 1) && (!hasVol || vols[i] > volMa[i] * 1.05);
    const bShortCond = closes[i] < effEma144 && closes[i] < effEma169 && closes[i] < effEma200 && htfBearish && emaAlignS &&
      sqzReleaseDn && mv <= -15 && mv >= -135 && mv < mvSig && macdvFalling &&
      i >= 10 && closes[i] < pineLowestSlice(lows, i - 10, i - 1) && (!hasVol || vols[i] > volMa[i] * 1.05);
    const cLongCond = !cleanMode && closes[i] < effEma200 && recentFear && Number.isFinite(macdvMin8[i]) && macdvMin8[i] <= -120.0 &&
      (macdvRising || recentBullDiv) && sqzRising && closes[i] > bars[i].o && closes[i] > closes[i - 1];

    const warnOb = (Number.isFinite(mvPrev) && mvPrev > 150.0 && mv < mvPrev) || (bullDiv[i] === 0 && bearDiv[i] === 1 && mv > 80);
    const warnOs = (Number.isFinite(mvPrev) && mvPrev < -150.0 && mv > mvPrev) || (bullDiv[i] === 1 && mv < -80);

    const canLong = i - lastLongBar >= 5;
    const canShort = i - lastShortBar >= 5;

    const anyRLongPass = rTrendLongPass || (!cleanMode && rCtrLongRaw);
    const anyRShortPass = rTrendShortPass || (!cleanMode && rCtrShortRaw);

    const sigArL = canLong && aLongPass && anyRLongPass;
    const sigAL = canLong && aLongPass && !anyRLongPass;
    const sigBrL = canLong && !aLongPass && bLongCond && anyRLongPass;
    const sigBL = canLong && !aLongPass && bLongCond && !anyRLongPass;
    const sigRtL = canLong && !aLongPass && !bLongCond && rTrendLongPass;
    const sigRcL = canLong && !cleanMode && !aLongPass && !bLongCond && !rTrendLongPass && rCtrLongRaw;
    const sigCL = canLong && !cleanMode && !aLongPass && !bLongCond && !anyRLongPass && cLongCond;

    const sigArS = canShort && aShortPass && anyRShortPass;
    const sigAS = canShort && aShortPass && !anyRShortPass;
    const sigBrS = canShort && !aShortPass && bShortCond && anyRShortPass;
    const sigBS = canShort && !aShortPass && bShortCond && !anyRShortPass;
    const sigRtS = canShort && !aShortPass && !bShortCond && rTrendShortPass;
    const sigRcS = canShort && !cleanMode && !aShortPass && !bShortCond && !rTrendShortPass && rCtrShortRaw;

    const dbg = {
      close: closes[i],
      ema50: ema50[i],
      ema50_3: i >= 3 ? ema50[i - 3] : NaN,
      ema50_5: i >= 5 ? ema50[i - 5] : NaN,
      ema200: effEma200,
      mv,
      mvSig,
      isLhDown,
      recentBearDiv15,
      sh0, sh1,
    };

    let longSig = null;
    if (sigArL || sigAL || sigBrL || sigBL || sigRtL || sigRcL || sigCL) {
      const tier = (sigArL || sigAL || sigRtL) ? 'T1' : (sigBrL || sigBL) ? 'T2' : 'T3';
      const name = sigArL ? 'A+R' : sigAL ? 'A' : sigBrL ? 'B+R' : sigBL ? 'B' : sigRtL ? 'R顺' : sigRcL ? 'R逆' : 'C';
      const sl = (sigArL || sigAL) ? aSlLong : (sigBrL || sigBL) ? (boxLowB[i] - a14 * 0.3) : (sigRtL || sigRcL) ? ((Number.isFinite(rev.rUpLo[i]) ? rev.rUpLo[i] : low5Arr[i]) - a14 * 0.4) : (low5Arr[i] - a14 * 0.3);
      const risk = Math.max(closes[i] - sl, a14 * 0.5);
      const maxT3 = closes[i] + Math.min(risk * 1.8, a14 * 4.0);
      const tp1 = tier === 'T3' ? (Number.isFinite(ema144[i]) && ema144[i] > closes[i] ? Math.min(ema144[i], maxT3) : maxT3) : (closes[i] + risk * 1.8);
      longSig = { dir: 1, tier, name, sl, tp1, sigClose: closes[i] };
      lastLongBar = i;
    } else if (canLong && (aLongBlk || rTrendLongBlk)) {
      const sl = aLongBlk ? aSlLong : ((Number.isFinite(rev.rUpLo[i]) ? rev.rUpLo[i] : low5Arr[i]) - a14 * 0.4);
      const risk = Math.max(closes[i] - sl, a14 * 0.5);
      if (dgMode) {
        const maxT3 = closes[i] + Math.min(risk * 1.8, a14 * 4.0);
        const tp1 = Number.isFinite(ema144[i]) && ema144[i] > closes[i] ? Math.min(ema144[i], maxT3) : maxT3;
        longSig = { dir: 1, tier: 'T3', name: aLongBlk ? 'A降' : 'R降', sl, tp1, sigClose: closes[i] };
        lastLongBar = i;
      } else {
        longSig = { dir: 1, tier: 'BLK_T1', name: aLongBlk ? 'BLK_A' : 'BLK_R', sl, tp1: closes[i] + risk * 1.8, sigClose: closes[i] };
      }
    }

    let shortSig = null;
    if (sigArS || sigAS || sigBrS || sigBS || sigRtS || sigRcS) {
      const tier = (sigArS || sigAS || sigRtS) ? 'T1' : (sigBrS || sigBS) ? 'T2' : 'T3';
      const name = sigArS ? 'A+R' : sigAS ? 'A' : sigBrS ? 'B+R' : sigBS ? 'B' : sigRtS ? 'R顺' : 'R逆';
      const sl = (sigArS || sigAS) ? aSlShort : (sigBrS || sigBS) ? (boxHighB[i] + a14 * 0.3) : ((Number.isFinite(rev.rDnHi[i]) ? rev.rDnHi[i] : high5Arr[i]) + a14 * 0.4);
      const risk = Math.max(sl - closes[i], a14 * 0.5);
      const minT3 = closes[i] - Math.min(risk * 1.8, a14 * 4.0);
      const tp1 = tier === 'T3' ? (Number.isFinite(ema144[i]) && ema144[i] < closes[i] ? Math.max(ema144[i], minT3) : minT3) : (closes[i] - risk * 1.8);
      shortSig = { dir: -1, tier, name, sl, tp1, sigClose: closes[i] };
      lastShortBar = i;
    } else if (canShort && (aShortBlk || rTrendShortBlk)) {
      const sl = aShortBlk ? aSlShort : ((Number.isFinite(rev.rDnHi[i]) ? rev.rDnHi[i] : high5Arr[i]) + a14 * 0.4);
      const risk = Math.max(sl - closes[i], a14 * 0.5);
      if (dgMode) {
        const minT3 = closes[i] - Math.min(risk * 1.8, a14 * 4.0);
        const tp1 = Number.isFinite(ema144[i]) && ema144[i] < closes[i] ? Math.max(ema144[i], minT3) : minT3;
        shortSig = { dir: -1, tier: 'T3', name: aShortBlk ? 'A降' : 'R降', sl, tp1, sigClose: closes[i] };
        lastShortBar = i;
      } else {
        shortSig = { dir: -1, tier: 'BLK_T1', name: aShortBlk ? 'BLK_A' : 'BLK_R', sl, tp1: closes[i] - risk * 1.8, sigClose: closes[i] };
      }
    }

    events.push({ i, longSig, shortSig, warnOb, warnOs, atr: a14, dbg });
  }
  return events;
}

// ============================================================================
// Simulators (Exact match to run_backtest.mjs)
// ============================================================================
function simulateLens1(bars, events, opts) {
  if (events.length !== bars.length) {
    throw new Error(`Alignment bug: events(${events.length}) !== bars(${bars.length})`);
  }
  for (let k = 0; k < events.length; k++) {
    if (events[k].i !== k) throw new Error(`Alignment bug at ${k}: events[k].i=${events[k].i}`);
  }
  const { startTs, costRate, allowShort, onlyTier1 } = opts;
  const riskMap = { T1: 0.015, T2: 0.012, T3: 0.006 };
  const initEq = 10000;
  let equity = initEq;
  let peakEq = initEq;
  let maxDd = 0;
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
        sym: opts.sym,
        dir: pos.dir,
        tier: pos.tier,
        name: pos.name,
        entryTs: pos.entryTs,
        exitTs: bars[exitBar].openMs,
        entry: pos.entry,
        exit: exitPx,
        pnl: pos.realizedPnl,
        rMult: pos.riskDollar > 0 ? pos.realizedPnl / pos.riskDollar : 0,
        reason,
      });
      pos = null;
    }
  };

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
          if ((pos.dir === 1 && ev.warnOb) || (pos.dir === -1 && ev.warnOs)) {
            closePortion(pos.remFrac, bars[i + 1].o, 'TP Warn', i + 1);
          }
        }
      }
    }

    let mtm = equity;
    if (pos) {
      const remQty = pos.qty * pos.remFrac;
      mtm += pos.dir === 1 ? (b.c - pos.entry) * remQty : (pos.entry - b.c) * remQty;
    }
    if (mtm > peakEq) peakEq = mtm;
    const dd = peakEq > 0 ? (peakEq - mtm) / peakEq : 0;
    if (dd > maxDd) maxDd = dd;

    if (b.openMs < startTs) continue;

    const lSig = ev.longSig && ev.longSig.tier !== 'BLK_T1' ? ev.longSig : null;
    const sSig = ev.shortSig && ev.shortSig.tier !== 'BLK_T1' ? ev.shortSig : null;

    if (pos && pos.dir === 1 && sSig && (!onlyTier1 || sSig.tier === 'T1')) {
      closePortion(pos.remFrac, bars[i + 1].o, 'OppSignal', i + 1);
    } else if (pos && pos.dir === -1 && lSig && (!onlyTier1 || lSig.tier === 'T1')) {
      closePortion(pos.remFrac, bars[i + 1].o, 'OppSignal', i + 1);
    }

    if (!pos) {
      let chosen = null;
      if (lSig && (!onlyTier1 || lSig.tier === 'T1')) chosen = lSig;
      else if (allowShort && sSig && (!onlyTier1 || sSig.tier === 'T1')) chosen = sSig;

      if (chosen) {
        const entry = bars[i + 1].o;
        const stopDist = chosen.dir === 1 ? entry - chosen.sl : chosen.sl - entry;
        if (stopDist > 0 && Number.isFinite(chosen.tp1)) {
          const riskPct = onlyTier1 ? 0.015 : riskMap[chosen.tier];
          const riskDollar = equity * riskPct;
          const maxQty = (equity * 3.0) / entry;
          const qty = Math.min(riskDollar / stopDist, maxQty);
          if (qty > 0) {
            const entryFee = entry * qty * costRate;
            equity -= entryFee;
            pos = {
              dir: chosen.dir,
              tier: chosen.tier,
              name: chosen.name,
              entryTs: bars[i + 1].openMs,
              entry,
              qty,
              remFrac: 1.0,
              curStop: chosen.sl,
              tp1: chosen.tp1,
              tp1Hit: false,
              peakClose: entry,
              riskDollar,
              realizedPnl: -entryFee,
            };
          }
        }
      }
    }
  }

  if (pos) {
    const lastIdx = bars.length - 1;
    closePortion(pos.remFrac, bars[lastIdx].c, 'EOD', lastIdx);
  }

  return {
    finalEquity: equity,
    retPct: ((equity - initEq) / initEq) * 100,
    maxDdPct: maxDd * 100,
    trades,
  };
}

function evalPureT1Signals(bars, events, { startTs, costRate, allowShort, includeBlockedOnly = false }) {
  if (events.length !== bars.length) {
    throw new Error(`Alignment bug: events(${events.length}) !== bars(${bars.length})`);
  }
  for (let k = 0; k < events.length; k++) {
    if (events[k].i !== k) throw new Error(`Alignment bug at ${k}: events[k].i=${events[k].i}`);
  }
  const results = [];
  for (let i = 0; i < bars.length - 1; i++) {
    if (bars[i].openMs < startTs) continue;
    const ev = events[i];
    const cands = [];
    if (ev.longSig) {
      if (includeBlockedOnly ? ev.longSig.tier === 'BLK_T1' : ev.longSig.tier === 'T1') cands.push(ev.longSig);
    }
    if (allowShort && ev.shortSig) {
      if (includeBlockedOnly ? ev.shortSig.tier === 'BLK_T1' : ev.shortSig.tier === 'T1') cands.push(ev.shortSig);
    }
    for (const sig of cands) {
      const entry = bars[i + 1].o;
      const risk = sig.dir === 1 ? entry - sig.sl : sig.sl - entry;
      if (risk <= 0) continue;
      const tp = sig.dir === 1 ? entry + risk * 1.8 : entry - risk * 1.8;
      const roundTripCostR = (entry * 2 * costRate) / risk;
      let outcomeR = null;
      for (let j = i + 1; j < bars.length; j++) {
        const b = bars[j];
        if (sig.dir === 1) {
          if (b.o <= sig.sl) { outcomeR = ((b.o - entry) / risk) - roundTripCostR; break; }
          if (b.l <= sig.sl) { outcomeR = -1.0 - roundTripCostR; break; }
          if (b.h >= tp) { outcomeR = 1.8 - roundTripCostR; break; }
        } else {
          if (b.o >= sig.sl) { outcomeR = ((entry - b.o) / risk) - roundTripCostR; break; }
          if (b.h >= sig.sl) { outcomeR = -1.0 - roundTripCostR; break; }
          if (b.l <= tp) { outcomeR = 1.8 - roundTripCostR; break; }
        }
      }
      if (outcomeR === null) {
        const lastC = bars[bars.length - 1].c;
        outcomeR = (sig.dir === 1 ? (lastC - entry) / risk : (entry - lastC) / risk) - roundTripCostR;
      }
      results.push({ barIdx: i, ts: bars[i].openMs, dir: sig.dir, name: sig.name, outcomeR, win: outcomeR > 0 });
    }
  }
  return results;
}

function summarizeTrades(trades) {
  const n = trades.length;
  if (n === 0) return { n: 0, winRate: 0, pf: 0, avgR: 0, netPnl: 0 };
  let wins = 0, grossWin = 0, grossLoss = 0, sumR = 0, netPnl = 0;
  for (const t of trades) {
    const val = t.pnl ?? t.outcomeR;
    const r = t.rMult ?? t.outcomeR;
    if (val > 0) { wins++; grossWin += val; }
    else { grossLoss += Math.abs(val); }
    sumR += r;
    netPnl += val;
  }
  return {
    n,
    winRate: (wins / n) * 100,
    pf: grossLoss > 0 ? grossWin / grossLoss : grossWin > 0 ? 99 : 0,
    avgR: sumR / n,
    netPnl,
  };
}

function runSuite() {
  const cryptoPreset = { lookBack: 15, anchorVol: 1.5, vixMult: 2.5, vixLb: 100 };
  const usPreset = { lookBack: 12, anchorVol: 1.2, vixMult: 2.0, vixLb: 50 };

  const variants = [
    'v2', 'v3C1', 'v3C1_DG', 'v3C2', 'v3C3', 'v3C6', 'v3C6_DG',
    'v3C6_Clean_Smart', 'v3C6_Clean_Strict', 'v3C6_Clean_Strict_EmaAlign',
  ];
  const variantOpts = {
    v3C6_Clean_Smart: { baseVariant: 'v3C6', strictHtf: false, emaAlign: false, cleanMode: true },
    v3C6_Clean_Strict: { baseVariant: 'v3C6', strictHtf: true, emaAlign: false, cleanMode: true },
    v3C6_Clean_Strict_EmaAlign: { baseVariant: 'v3C6', strictHtf: true, emaAlign: true, cleanMode: true },
  };
  const report = { meta: { generatedAt: new Date().toISOString() }, crypto: {}, us: {}, btcInspection: {} };

  function evaluateBasket(syms, prefix, tfs, preset, costRate, allowShortOptions) {
    const out = {};
    for (const tf of tfs) {
      for (const allowShort of allowShortOptions) {
        const key = `${tf}_${allowShort ? 'LS' : 'LO'}`;
        out[key] = { perVariant: {}, forensics: {} };
        const blockedByVariant = { v3C1: [], v3C2: [], v3C3: [], v3C6: [] };

        for (const variant of variants) {
          const allTradesL1 = [];
          const allTradesT1L1 = [];
          const allPureT1 = [];
          const perSym = {};
          let eqSum = 0;
          let maxDdWorst = 0;
          let avgDdSum = 0;
          let startDate = '';
          let endDate = '';

          for (const sym of syms) {
            const bars = loadCsv(path.join(DATA_DIR, `${prefix}_${sym}_${tf}.csv`));
            const dailyBars = tf === '1d' ? bars : loadCsv(path.join(DATA_DIR, `${prefix}_${sym}_1d.csv`));
            const lastTs = bars[bars.length - 1].openMs;
            const startTs = lastTs - 365 * 86400 * 1000;
            startDate = new Date(startTs).toISOString().slice(0, 10);
            endDate = new Date(lastTs).toISOString().slice(0, 10);

            const vCfg = variantOpts[variant] || { baseVariant: variant, strictHtf: true, emaAlign: false, cleanMode: false };
            const events = generateSignals(bars, dailyBars, preset, vCfg.baseVariant, tf !== '1d', vCfg);
            const simL1 = simulateLens1(bars, events, { sym, startTs, costRate, allowShort, onlyTier1: false });
            const simT1L1 = simulateLens1(bars, events, { sym, startTs, costRate, allowShort, onlyTier1: true });
            const pureT1 = evalPureT1Signals(bars, events, { startTs, costRate, allowShort, includeBlockedOnly: false });

            if (variant !== 'v2' && !variant.endsWith('_DG') && !variant.includes('Clean') && blockedByVariant[variant]) {
              const blk = evalPureT1Signals(bars, events, { startTs, costRate, allowShort, includeBlockedOnly: true });
              blockedByVariant[variant].push(...blk);
            }

            allTradesL1.push(...simL1.trades);
            allTradesT1L1.push(...simT1L1.trades);
            allPureT1.push(...pureT1);
            eqSum += simL1.finalEquity;
            avgDdSum += simL1.maxDdPct;
            if (simL1.maxDdPct > maxDdWorst) maxDdWorst = simL1.maxDdPct;

            const l1Sum = summarizeTrades(simL1.trades);
            const t1Sum = summarizeTrades(pureT1);
            perSym[sym] = {
              l1RetPct: Number(simL1.retPct.toFixed(2)),
              l1MaxDdPct: Number(simL1.maxDdPct.toFixed(2)),
              l1Trades: l1Sum.n,
              l1WinRate: Number(l1Sum.winRate.toFixed(1)),
              l1PF: Number(l1Sum.pf.toFixed(2)),
              t1Trades: t1Sum.n,
              t1WinRate: Number(t1Sum.winRate.toFixed(1)),
              t1AvgR: Number(t1Sum.avgR.toFixed(3)),
            };
          }

          const initTot = syms.length * 10000;
          const l1Agg = summarizeTrades(allTradesL1);
          const t1L1Agg = summarizeTrades(allTradesT1L1);
          const pureT1Agg = summarizeTrades(allPureT1);

          out[key].perVariant[variant] = {
            window: `${startDate} ~ ${endDate}`,
            portfolioRetPct: Number((((eqSum - initTot) / initTot) * 100).toFixed(2)),
            avgSymbolMaxDdPct: Number((avgDdSum / syms.length).toFixed(2)),
            worstSymbolMaxDdPct: Number(maxDdWorst.toFixed(2)),
            l1: {
              n: l1Agg.n,
              winRate: Number(l1Agg.winRate.toFixed(1)),
              pf: Number(l1Agg.pf.toFixed(2)),
              avgR: Number(l1Agg.avgR.toFixed(3)),
              netPnl: Number(l1Agg.netPnl.toFixed(2)),
            },
            t1Staged: {
              n: t1L1Agg.n,
              winRate: Number(t1L1Agg.winRate.toFixed(1)),
              pf: Number(t1L1Agg.pf.toFixed(2)),
              avgR: Number(t1L1Agg.avgR.toFixed(3)),
            },
            t1Fixed18R: {
              n: pureT1Agg.n,
              winRate: Number(pureT1Agg.winRate.toFixed(1)),
              pf: Number(pureT1Agg.pf.toFixed(2)),
              avgR: Number(pureT1Agg.avgR.toFixed(3)),
            },
            perSym,
          };
        }

        const sumFmt = (arr) => {
          const s = summarizeTrades(arr);
          return { n: s.n, winRate: Number(s.winRate.toFixed(1)), pf: Number(s.pf.toFixed(2)), avgR: Number(s.avgR.toFixed(3)) };
        };
        out[key].forensics = {
          blockedByV3C1: sumFmt(blockedByVariant.v3C1),
          blockedByV3C2: sumFmt(blockedByVariant.v3C2),
          blockedByV3C3: sumFmt(blockedByVariant.v3C3),
          blockedByV3C6: sumFmt(blockedByVariant.v3C6),
        };
      }
    }
    return out;
  }

  report.crypto = evaluateBasket(CRYPTO_SYMS, 'crypto', ['4h', '1d'], cryptoPreset, 0.0007, [true]);
  report.us = evaluateBasket(US_SYMS, 'us', ['2h', '1d'], usPreset, 0.0003, [true, false]);

  // Inspect BTCUSDT 1D Aug-Nov 2026 signals across all variants
  const btcBars = loadCsv(path.join(DATA_DIR, 'crypto_BTCUSDT_1d.csv'));
  const augStartMs = Date.UTC(2026, 7, 1);
  for (const variant of variants) {
    const vCfg = variantOpts[variant] || { baseVariant: variant, strictHtf: true, emaAlign: false, cleanMode: false };
    const events = generateSignals(btcBars, btcBars, cryptoPreset, vCfg.baseVariant, false, vCfg);
    const list = [];
    for (const ev of events) {
      if (btcBars[ev.i].openMs < augStartMs) continue;
      for (const s of [ev.longSig, ev.shortSig]) {
        if (!s) continue;
        if (s.tier === 'T1' || s.tier === 'BLK_T1' || s.tier === 'T2' || s.tier === 'T3') {
          const d = ev.dbg;
          list.push({
            date: new Date(btcBars[ev.i].openMs).toISOString().slice(0, 10),
            dir: s.dir === 1 ? 'LONG' : 'SHORT',
            tier: s.tier,
            name: s.name,
            close: Number(d.close.toFixed(1)),
            mv: Number(d.mv.toFixed(1)),
            mvSig: Number(d.mvSig.toFixed(1)),
            ema50: Number(d.ema50.toFixed(1)),
            slope5: Number((d.ema50 - d.ema50_5).toFixed(1)),
            isLhDown: d.isLhDown,
            bearDiv15: d.recentBearDiv15,
          });
        }
      }
    }
    report.btcInspection[variant] = list;
  }

  fs.writeFileSync(path.join(BASE_DIR, 'results_v3c.json'), JSON.stringify(report, null, 2), 'utf8');

  for (const [mktName, mktObj] of [['CRYPTO (7 coins)', report.crypto], ['US STOCKS (10 equities)', report.us]]) {
    console.log(`\n==================== ${mktName} ====================`);
    for (const [k, block] of Object.entries(mktObj)) {
      console.log(`\n--- ${k} ---`);
      for (const v of variants) {
        const d = block.perVariant[v];
        console.log(
          `${v.padEnd(26)} | PortRet=${String(d.portfolioRetPct).padStart(6)}% | AvgDD=${String(d.avgSymbolMaxDdPct).padStart(5)}% | WorstDD=${String(d.worstSymbolMaxDdPct).padStart(5)}% | L1(n=${d.l1.n}, WR=${d.l1.winRate}%, PF=${d.l1.pf}, R=${d.l1.avgR}) | T1_Stg(n=${d.t1Staged.n}, WR=${d.t1Staged.winRate}%, PF=${d.t1Staged.pf}, R=${d.t1Staged.avgR}) | T1_1.8R(n=${d.t1Fixed18R.n}, WR=${d.t1Fixed18R.winRate}%, PF=${d.t1Fixed18R.pf}, R=${d.t1Fixed18R.avgR})`
        );
      }
      const f = block.forensics;
      console.log(`  Forensics Blk_v3C1: n=${f.blockedByV3C1.n}, WR=${f.blockedByV3C1.winRate}%, PF=${f.blockedByV3C1.pf}, AvgR=${f.blockedByV3C1.avgR}`);
      console.log(`  Forensics Blk_v3C2: n=${f.blockedByV3C2.n}, WR=${f.blockedByV3C2.winRate}%, PF=${f.blockedByV3C2.pf}, AvgR=${f.blockedByV3C2.avgR}`);
      console.log(`  Forensics Blk_v3C3: n=${f.blockedByV3C3.n}, WR=${f.blockedByV3C3.winRate}%, PF=${f.blockedByV3C3.pf}, AvgR=${f.blockedByV3C3.avgR}`);
      console.log(`  Forensics Blk_v3C6: n=${f.blockedByV3C6.n}, WR=${f.blockedByV3C6.winRate}%, PF=${f.blockedByV3C6.pf}, AvgR=${f.blockedByV3C6.avgR}`);
    }
  }

  console.log('\n==================== BTCUSDT 1D (2026-08 ~ 2026-11) ====================');
  for (const v of variants) {
    console.log(`\n[${v}]`);
    for (const item of report.btcInspection[v]) {
      console.log(`  ${item.date} | ${item.dir.padEnd(5)} | ${item.tier.padEnd(6)} | ${item.name.padEnd(5)} | C=${item.close} | MV=${item.mv}(Sig=${item.mvSig}) | E50=${item.ema50}(d5=${item.slope5}) | LH=${item.isLhDown} | BearDiv15=${item.bearDiv15}`);
    }
  }
}

runSuite();
