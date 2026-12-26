// Paired A/B test against a fixed table: every game seed is played twice, once with spec A in the
// test seat and once with spec B there, on the same board, seat and random stream (play.mjs seeds
// Math.random per game), the other seats unchanged. Reports both win shares and the paired
// difference with its standard error.
//
//   node lab/web/pairbench.mjs A B GAMES [procs] [seed] [--variant NAME] [--others hard,hard,hard]
import os from 'node:os';
import { fork } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { playGame, parseConfigArgs, configLabel } from './play.mjs';

if (process.env.PB_WORKER) {
  try { os.setPriority(15); } catch { /* */ }
  process.on('message', ({ A, B, others, games, config }) => {
    const out = [];
    const st = { A: { ms: 0, calls: 0, max: 0, errs: {}, samErrs: {} }, B: { ms: 0, calls: 0, max: 0, errs: {}, samErrs: {} } };
    for (const g of games) {
      const n = others.length + 1, seat = g % n;
      const row = [];
      for (const [k, sp] of [['A', A], ['B', B]]) {
        const specs = others.slice();
        specs.splice(seat, 0, sp);
        const r = playGame(specs, g, { stats: st[k], config });
        row.push(r ? (r.winner === seat ? 1 : 0) : -1);
      }
      out.push(row);
    }
    process.send({ out, st }, () => process.exit(0));
  });
} else {
  const argv = process.argv.slice(2);
  let others = ['hard', 'hard', 'hard'];
  const oi = argv.indexOf('--others');
  if (oi >= 0) { others = argv[oi + 1].split(','); argv.splice(oi, 2); }
  const { config, args } = parseConfigArgs(argv);
  const [A, B, gamesArg = '200', procsArg = '2', seedArg = '1'] = args;
  const N = Number(gamesArg), procs = Number(procsArg);
  const all = Array.from({ length: N }, (_, k) => Number(seedArg) * 1000003 + k);
  const parts = Array.from({ length: procs }, (_, i) => all.filter((_, k) => k % procs === i)).filter((p) => p.length);
  const t0 = Date.now();
  const res = await Promise.all(parts.map((games) => new Promise((resolve, reject) => {
    const w = fork(fileURLToPath(import.meta.url), [], { env: { ...process.env, PB_WORKER: '1' } });
    let got = null;
    w.on('message', (m) => { got = m; });
    w.on('exit', (code) => (got ? resolve(got) : reject(new Error('worker exited ' + code))));
    w.send({ A, B, others, games, config });
  })));
  const rows = res.flatMap((r) => r.out).filter(([a, b]) => a >= 0 && b >= 0);
  const n = rows.length, wa = rows.reduce((t, r) => t + r[0], 0), wb = rows.reduce((t, r) => t + r[1], 0);
  const d = rows.map(([a, b]) => a - b), md = (wa - wb) / n;
  const sd = Math.sqrt(d.reduce((t, x) => t + (x - md) ** 2, 0) / Math.max(1, n - 1));
  const se = sd / Math.sqrt(n);
  const same = rows.filter(([a, b]) => a === b).length;
  const tm = (k) => { let ms = 0, c = 0, mx = 0; for (const r of res) { ms += r.st[k].ms; c += r.st[k].calls; mx = Math.max(mx, r.st[k].max); } return `${(ms / Math.max(1, c)).toFixed(1)} ms/move (max ${mx.toFixed(0)})`; };
  const errs = (k) => { const e = {}; for (const r of res) for (const x in r.st[k].samErrs || {}) e[x] = (e[x] || 0) + r.st[k].samErrs[x]; return Object.keys(e).length ? ' illegal: ' + JSON.stringify(e) : ''; };
  console.log(`config: ${configLabel(config)}; others ${others.join(',')}; ${n} paired games (${N - n} unfinished), ${((Date.now() - t0) / 1000).toFixed(0)}s`);
  console.log(`A ${A.padEnd(34)} ${(100 * wa / n).toFixed(1)}%  ${tm('A')}${errs('A')}`);
  console.log(`B ${B.padEnd(34)} ${(100 * wb / n).toFixed(1)}%  ${tm('B')}${errs('B')}`);
  console.log(`A-B ${(100 * md).toFixed(1)} ±${(196 * se).toFixed(1)} points (z ${(md / (se || 1e-9)).toFixed(2)}); same result in ${(100 * same / n).toFixed(0)}% of pairs`);
}
