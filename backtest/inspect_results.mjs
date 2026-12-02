import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

// Re-use primitives by importing or quick inline check on results.json + condition telemetry
const BASE_DIR = path.dirname(fileURLToPath(import.meta.url));
const res = JSON.parse(fs.readFileSync(path.join(BASE_DIR, 'results.json'), 'utf8'));

console.log('=== CRYPTO 4H PER-SYMBOL ===');
for (const v of ['v2', 'v3A', 'v3B']) {
  console.log(`\nVariant ${v}:`);
  for (const [sym, d] of Object.entries(res.crypto['4h_LS'].perVariant[v].perSym)) {
    console.log(`  ${sym.padEnd(9)} Ret=${String(d.l1RetPct).padStart(6)}% DD=${String(d.l1MaxDdPct).padStart(5)}% L1(n=${d.l1Trades},WR=${d.l1WinRate}%,PF=${d.l1PF}) T1(n=${d.t1Trades},WR=${d.t1WinRate}%,R=${d.t1AvgR})`);
  }
}

console.log('\n=== US 2H_LS PER-SYMBOL ===');
for (const v of ['v2', 'v3A', 'v3B']) {
  console.log(`\nVariant ${v}:`);
  for (const [sym, d] of Object.entries(res.us['2h_LS'].perVariant[v].perSym)) {
    console.log(`  ${sym.padEnd(6)} Ret=${String(d.l1RetPct).padStart(6)}% DD=${String(d.l1MaxDdPct).padStart(5)}% L1(n=${d.l1Trades},WR=${d.l1WinRate}%,PF=${d.l1PF}) T1(n=${d.t1Trades},WR=${d.t1WinRate}%,R=${d.t1AvgR})`);
  }
}

console.log('\n=== US 1D_LS PER-SYMBOL ===');
for (const v of ['v2', 'v3A', 'v3B']) {
  console.log(`\nVariant ${v}:`);
  for (const [sym, d] of Object.entries(res.us['1d_LS'].perVariant[v].perSym)) {
    console.log(`  ${sym.padEnd(6)} Ret=${String(d.l1RetPct).padStart(6)}% DD=${String(d.l1MaxDdPct).padStart(5)}% L1(n=${d.l1Trades},WR=${d.l1WinRate}%,PF=${d.l1PF}) T1(n=${d.t1Trades},WR=${d.t1WinRate}%,R=${d.t1AvgR})`);
  }
}
