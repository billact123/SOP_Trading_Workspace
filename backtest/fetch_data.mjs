import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const BASE_DIR = path.dirname(fileURLToPath(import.meta.url));
const DATA_DIR = path.join(BASE_DIR, 'data');
fs.mkdirSync(DATA_DIR, { recursive: true });

const CRYPTO_SYMS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT', 'AVAXUSDT', 'DOGEUSDT'];
const US_SYMS = ['QQQ', 'NVDA', 'MSFT', 'GOOGL', 'META', 'TSLA', 'AAPL', 'CAT', 'ASML', 'LLY'];

const BINANCE_BASES = [
  'https://data-api.binance.vision/api/v3/klines',
  'https://api.binance.com/api/v3/klines',
  'https://fapi.binance.com/fapi/v1/klines',
];

const YAHOO_BASES = [
  'https://query1.finance.yahoo.com/v8/finance/chart',
  'https://query2.finance.yahoo.com/v8/finance/chart',
];

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36';

async function fetchJson(url) {
  const res = await fetch(url, { headers: { 'User-Agent': UA, Accept: 'application/json' } });
  if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
  return res.json();
}

async function fetchBinanceKlines(symbol, interval, targetBars) {
  for (const base of BINANCE_BASES) {
    try {
      const map = new Map();
      let endTime = undefined;
      for (let page = 0; page < 5 && map.size < targetBars; page++) {
        const qs = new URLSearchParams({ symbol, interval, limit: '1000' });
        if (endTime !== undefined) qs.set('endTime', String(endTime));
        const rows = await fetchJson(`${base}?${qs.toString()}`);
        if (!Array.isArray(rows) || rows.length === 0) break;
        for (const r of rows) {
          const openMs = Number(r[0]);
          const closeMs = Number(r[6]);
          const o = Number(r[1]), h = Number(r[2]), l = Number(r[3]), c = Number(r[4]), v = Number(r[5]);
          if ([openMs, closeMs, o, h, l, c, v].every(Number.isFinite)) {
            map.set(openMs, { openMs, closeMs, o, h, l, c, v });
          }
        }
        const earliest = Number(rows[0][0]);
        if (!Number.isFinite(earliest) || rows.length < 1000) break;
        endTime = earliest - 1;
      }
      const sorted = [...map.values()].sort((a, b) => a.openMs - b.openMs);
      if (sorted.length >= Math.min(targetBars, 500)) {
        return { rows: sorted.slice(-targetBars), source: base };
      }
    } catch (err) {
      // Try next mirror
    }
  }
  throw new Error(`Failed to fetch Binance data for ${symbol} ${interval}`);
}

const nyFmt = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'America/New_York',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});

function getNyParts(ms) {
  const parts = nyFmt.formatToParts(new Date(ms));
  const get = (t) => parts.find((p) => p.type === t)?.value ?? '';
  const dateStr = `${get('year')}-${get('month')}-${get('day')}`;
  const hour = Number(get('hour'));
  const minute = Number(get('minute'));
  return { dateStr, mins: hour * 60 + minute };
}

async function fetchYahoo(symbol, range, interval) {
  let lastErr;
  for (const base of YAHOO_BASES) {
    try {
      const url = `${base}/${encodeURIComponent(symbol)}?range=${range}&interval=${interval}&includePrePost=false&events=div,splits`;
      const data = await fetchJson(url);
      const res = data?.chart?.result?.[0];
      if (!res || !Array.isArray(res.timestamp)) throw new Error(`Empty Yahoo result for ${symbol} ${interval}`);
      const q = res.indicators?.quote?.[0] || {};
      const adj = res.indicators?.adjclose?.[0]?.adjclose;
      const out = [];
      for (let i = 0; i < res.timestamp.length; i++) {
        const ts = res.timestamp[i];
        const o = q.open?.[i], h = q.high?.[i], l = q.low?.[i], c = q.close?.[i], v = q.volume?.[i] ?? 0;
        if (ts == null || o == null || h == null || l == null || c == null) continue;
        // Adjust OHLC by adjclose/close ratio on daily bars if split/dividend adjusted close differs cleanly?
        // Actually TradingView default charts use split-adjusted OHLC without dividend deduction (Yahoo `quote` is already split-adjusted!).
        // Only filter invalid NaN bars.
        if (![o, h, l, c].every(Number.isFinite)) continue;
        out.push({
          openMs: ts * 1000,
          o: Number(o),
          h: Number(h),
          l: Number(l),
          c: Number(c),
          v: Number.isFinite(Number(v)) ? Number(v) : 0,
        });
      }
      // Deduplicate and sort
      const map = new Map();
      for (const bar of out) map.set(bar.openMs, bar);
      return [...map.values()].sort((a, b) => a.openMs - b.openMs);
    } catch (err) {
      lastErr = err;
    }
  }
  throw lastErr;
}

function buildUs2hFrom1h(bars1h) {
  // Group RTH 1h bars within each NY trading date into 2h sequential session buckets:
  // 09:30+10:30 -> block 0 (close +2h)
  // 11:30+12:30 -> block 1 (close +2h)
  // 13:30+14:30 -> block 2 (close +2h)
  // 15:30       -> block 3 (close +30m -> 16:00 ET)
  const buckets = new Map();
  for (const b of bars1h) {
    const { dateStr, mins } = getNyParts(b.openMs);
    if (mins < 570 || mins >= 960) continue; // RTH 09:30 (570) .. 15:59 (959)
    const blockIdx = Math.floor((mins - 570) / 120); // 0, 1, 2, 3
    const key = `${dateStr}_${blockIdx}`;
    const barCloseMs = blockIdx < 3 ? b.openMs + 3600 * 1000 : b.openMs + 1800 * 1000;
    const cur = buckets.get(key);
    if (!cur) {
      buckets.set(key, {
        openMs: b.openMs,
        closeMs: barCloseMs,
        o: b.o,
        h: b.h,
        l: b.l,
        c: b.c,
        v: b.v,
      });
    } else {
      cur.h = Math.max(cur.h, b.h);
      cur.l = Math.min(cur.l, b.l);
      cur.c = b.c;
      cur.v += b.v;
      cur.closeMs = Math.max(cur.closeMs, barCloseMs);
    }
  }
  return [...buckets.values()].sort((a, b) => a.openMs - b.openMs);
}

function formatUs1d(bars1d) {
  // Yahoo 1d timestamp is 09:30 ET; RTH close is +6.5h (23,400,000 ms) -> 16:00 ET
  return bars1d.map((b) => ({
    ...b,
    closeMs: b.openMs + 23400 * 1000,
  }));
}

function writeCsv(filePath, rows) {
  const lines = ['timestamp_ms,close_ms,open,high,low,close,volume'];
  for (const r of rows) {
    lines.push(`${r.openMs},${r.closeMs},${r.o},${r.h},${r.l},${r.c},${r.v}`);
  }
  fs.writeFileSync(filePath, lines.join('\n'), 'utf8');
}

function fmtDate(ms) {
  return new Date(ms).toISOString().slice(0, 10);
}

async function main() {
  const summary = [];

  for (const sym of CRYPTO_SYMS) {
    const r4h = await fetchBinanceKlines(sym, '4h', 2800);
    writeCsv(path.join(DATA_DIR, `crypto_${sym}_4h.csv`), r4h.rows);
    summary.push(`crypto_${sym}_4h: ${r4h.rows.length} bars (${fmtDate(r4h.rows[0].openMs)} .. ${fmtDate(r4h.rows.at(-1).openMs)})`);

    const r1d = await fetchBinanceKlines(sym, '1d', 800);
    writeCsv(path.join(DATA_DIR, `crypto_${sym}_1d.csv`), r1d.rows);
    summary.push(`crypto_${sym}_1d: ${r1d.rows.length} bars (${fmtDate(r1d.rows[0].openMs)} .. ${fmtDate(r1d.rows.at(-1).openMs)})`);
  }

  for (const sym of US_SYMS) {
    const raw1h = await fetchYahoo(sym, '730d', '1h');
    const bars2h = buildUs2hFrom1h(raw1h);
    writeCsv(path.join(DATA_DIR, `us_${sym}_2h.csv`), bars2h);
    summary.push(`us_${sym}_2h: ${bars2h.length} bars (${fmtDate(bars2h[0].openMs)} .. ${fmtDate(bars2h.at(-1).openMs)})`);

    const raw1d = await fetchYahoo(sym, '3y', '1d');
    const bars1d = formatUs1d(raw1d);
    writeCsv(path.join(DATA_DIR, `us_${sym}_1d.csv`), bars1d);
    summary.push(`us_${sym}_1d: ${bars1d.length} bars (${fmtDate(bars1d[0].openMs)} .. ${fmtDate(bars1d.at(-1).openMs)})`);
  }

  console.log(`Downloaded ${summary.length} datasets successfully:`);
  for (const s of summary) console.log('  ' + s);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
