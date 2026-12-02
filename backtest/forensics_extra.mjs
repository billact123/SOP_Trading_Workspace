import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

// Check exact T1 pass rates per sub-condition across Crypto 4H, Crypto 1D, US 2H, US 1D
const BASE_DIR = path.dirname(fileURLToPath(import.meta.url));
const res = JSON.parse(fs.readFileSync(path.join(BASE_DIR, 'results.json'), 'utf8'));

console.log('=== SUMMARY COMPARISON ===');
for (const [label, obj] of [
  ['Crypto 4H (L+S)', res.crypto['4h_LS']],
  ['Crypto 1D (L+S)', res.crypto['1d_LS']],
  ['US 2H (L+S)', res.us['2h_LS']],
  ['US 2H (Long-Only)', res.us['2h_LO']],
  ['US 1D (L+S)', res.us['1d_LS']],
  ['US 1D (Long-Only)', res.us['1d_LO']],
]) {
  console.log(`\n[${label}] Window: ${obj.perVariant.v2.window}`);
  for (const v of ['v2', 'v3A', 'v3B']) {
    const d = obj.perVariant[v];
    console.log(
      `  ${v.padEnd(3)}: PortRet=${d.portfolioRetPct}% | AvgDD=${d.avgSymbolMaxDdPct}% | WorstDD=${d.worstSymbolMaxDdPct}% | L1_Trades=${d.l1.n} (WR=${d.l1.winRate}%, PF=${d.l1.pf}, AvgR=${d.l1.avgR}) | T1_Staged(n=${d.t1Staged.n}, WR=${d.t1Staged.winRate}%, PF=${d.t1Staged.pf}, R=${d.t1Staged.avgR}) | T1_1.8R(n=${d.t1Fixed18R.n}, WR=${d.t1Fixed18R.winRate}%, PF=${d.t1Fixed18R.pf}, R=${d.t1Fixed18R.avgR})`
    );
  }
}
