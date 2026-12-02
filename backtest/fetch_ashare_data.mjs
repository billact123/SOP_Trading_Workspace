import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const BASE_DIR = path.dirname(fileURLToPath(import.meta.url));
const DATA_DIR = path.join(BASE_DIR, 'data');
fs.mkdirSync(DATA_DIR, { recursive: true });

const SYMBOLS = [
  // Plate benchmark ETFs
  { code: '588000', name: '科创50ETF', market: 'SH', plate: 'STAR_ETF' },
  { code: '159915', name: '创业板ETF', market: 'SZ', plate: 'CHINEXT_ETF' },
  // STAR Market (688) leaders
  { code: '688981', name: '中芯国际', market: 'SH', plate: 'STAR' },
  { code: '688041', name: '海光信息', market: 'SH', plate: 'STAR' },
  { code: '688256', name: '寒武纪', market: 'SH', plate: 'STAR' },
  { code: '688012', name: '中微公司', market: 'SH', plate: 'STAR' },
  { code: '688111', name: '金山办公', market: 'SH', plate: 'STAR' },
  // ChiNext (300) leaders
  { code: '300750', name: '宁德时代', market: 'SZ', plate: 'CHINEXT' },
  { code: '300308', name: '中际旭创', market: 'SZ', plate: 'CHINEXT' },
  { code: '300059', name: '东方财富', market: 'SZ', plate: 'CHINEXT' },
  { code: '300274', name: '阳光电源', market: 'SZ', plate: 'CHINEXT' },
  { code: '300502', name: '新易盛', market: 'SZ', plate: 'CHINEXT' },
];

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36';

async function fetchJson(url, extraHeaders = {}) {
  const res = await fetch(url, {
    headers: { 'User-Agent': UA, Accept: 'application/json', ...extraHeaders },
  });
  if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
  return res.json();
}

function dateToShanghaiOpenClose(dateStr) {
  const openMs = Date.parse(`${dateStr}T09:30:00+08:00`);
  const closeMs = Date.parse(`${dateStr}T15:00:00+08:00`);
  return { openMs, closeMs };
}

async function fetchEastMoneyDaily(sym) {
  const secPrefix = sym.market === 'SH' ? '1' : '0';
  const secid = `${secPrefix}.${sym.code}`;
  const url = `https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=${secid}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57&klt=101&fqt=1&end=20500101&lmt=800`;
  const data = await fetchJson(url, { Referer: 'https://quote.eastmoney.com/' });
  const klines = data?.data?.klines;
  if (!Array.isArray(klines) || klines.length === 0) {
    throw new Error(`Empty EastMoney klines for ${sym.code}`);
  }
  const rows = [];
  for (const line of klines) {
    // f51=date, f52=open, f53=close, f54=high, f55=low, f56=volume
    const parts = String(line).split(',');
    if (parts.length < 6) continue;
    const dateStr = parts[0];
    const o = Number(parts[1]);
    const c = Number(parts[2]);
    const h = Number(parts[3]);
    const l = Number(parts[4]);
    const v = Number(parts[5]);
    const { openMs, closeMs } = dateToShanghaiOpenClose(dateStr);
    if (![openMs, closeMs, o, h, l, c, v].every(Number.isFinite)) continue;
    if (o <= 0 || h <= 0 || l <= 0 || c <= 0) continue;
    rows.push({ dateStr, openMs, closeMs, o, h, l, c, v });
  }
  return { rows, source: 'EastMoney(fqt=1)' };
}

const YAHOO_BASES = [
  'https://query1.finance.yahoo.com/v8/finance/chart',
  'https://query2.finance.yahoo.com/v8/finance/chart',
];

const shDateFmt = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

async function fetchYahooDaily(sym) {
  const ticker = `${sym.code}.${sym.market === 'SH' ? 'SS' : 'SZ'}`;
  let lastErr;
  for (const base of YAHOO_BASES) {
    try {
      const url = `${base}/${encodeURIComponent(ticker)}?range=3y&interval=1d&includePrePost=false&events=div,splits`;
      const data = await fetchJson(url);
      const res = data?.chart?.result?.[0];
      if (!res || !Array.isArray(res.timestamp)) throw new Error(`Empty Yahoo result for ${ticker}`);
      const q = res.indicators?.quote?.[0] || {};
      const rows = [];
      for (let i = 0; i < res.timestamp.length; i++) {
        const ts = res.timestamp[i];
        const o = q.open?.[i], h = q.high?.[i], l = q.low?.[i], c = q.close?.[i], v = q.volume?.[i] ?? 0;
        if (ts == null || o == null || h == null || l == null || c == null) continue;
        if (![o, h, l, c].every(Number.isFinite)) continue;
        if (o <= 0 || h <= 0 || l <= 0 || c <= 0) continue;
        const dateStr = shDateFmt.format(new Date(ts * 1000));
        const { openMs, closeMs } = dateToShanghaiOpenClose(dateStr);
        rows.push({
          dateStr,
          openMs,
          closeMs,
          o: Number(o),
          h: Number(h),
          l: Number(l),
          c: Number(c),
          v: Number.isFinite(Number(v)) ? Number(v) : 0,
        });
      }
      return { rows, source: `Yahoo(${ticker})` };
    } catch (err) {
      lastErr = err;
    }
  }
  throw lastErr;
}

function validateAndNormalize(rows, code) {
  const map = new Map();
  for (const r of rows) {
    map.set(r.openMs, r);
  }
  const sorted = [...map.values()].sort((a, b) => a.openMs - b.openMs);
  if (sorted.length < 450) {
    throw new Error(`${code}: insufficient bars (${sorted.length} < 450)`);
  }
  for (let i = 1; i < sorted.length; i++) {
    if (sorted[i].openMs <= sorted[i - 1].openMs) {
      throw new Error(`${code}: non-ascending timestamps at index ${i}`);
    }
  }
  return sorted;
}

function writeCsv(filePath, rows) {
  const lines = ['timestamp_ms,close_ms,open,high,low,close,volume'];
  for (const r of rows) {
    lines.push(`${r.openMs},${r.closeMs},${r.o},${r.h},${r.l},${r.c},${r.v}`);
  }
  fs.writeFileSync(filePath, lines.join('\n'), 'utf8');
}

async function main() {
  const summary = [];
  const failures = [];

  for (const sym of SYMBOLS) {
    let fetched = null;
    try {
      fetched = await fetchEastMoneyDaily(sym);
      const norm = validateAndNormalize(fetched.rows, sym.code);
      fetched = { rows: norm, source: fetched.source };
    } catch (emErr) {
      try {
        const yRes = await fetchYahooDaily(sym);
        const norm = validateAndNormalize(yRes.rows, sym.code);
        fetched = { rows: norm, source: yRes.source };
      } catch (yErr) {
        failures.push({ code: sym.code, name: sym.name, emErr: emErr.message, yErr: yErr.message });
      }
    }

    if (fetched) {
      const outPath = path.join(DATA_DIR, `cn_${sym.code}_1d.csv`);
      writeCsv(outPath, fetched.rows);
      summary.push(
        `${sym.code} (${sym.name}, ${sym.plate}) [${fetched.source}]: ${fetched.rows.length} bars (${fetched.rows[0].dateStr} .. ${fetched.rows.at(-1).dateStr})`
      );
    }
  }

  console.log(`Downloaded ${summary.length}/${SYMBOLS.length} A-share datasets:`);
  for (const s of summary) console.log('  ' + s);
  if (failures.length > 0) {
    console.error(`Failures (${failures.length}):`);
    for (const f of failures) console.error('  ', f);
    process.exitCode = 1;
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
