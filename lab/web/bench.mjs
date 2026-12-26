// Win rates in Tradefolk games, seats rotated each game.
//
//   node lab/web/bench.mjs SPECS GAMES [procs] [seed] [--variant NAME | --config JSON | --modules a,b,k=v | --variants x,y]
//
// SPECS: comma-separated seats, e.g. sam,hard,hard,hard or
// sam@lab/models/web1.json,sam,hard,hard (see play.mjs for spec syntax).
// Game variants: --variant sea (named configs in play.mjs VARIANTS), or
// --config '{"modules":{"seafarers":true}}'. Five or six seats make a 5-6 table.
import os from 'node:os';
import { fork } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { playGame, parseConfigArgs, configLabel } from './play.mjs';

if (process.env.BENCH_WORKER) {
  try { os.setPriority(15); } catch { /* keep default */ }
  process.on('message', ({ base, games, config }) => {
    const wins = {}, seats = {};
    const stats = { ms: 0, calls: 0, max: 0, offers: 0, trades: 0, errs: {}, samErrs: {}, delegated: 0, turns: 0, games: 0 };
    let unfinished = 0;
    for (const g of games) {
      // Seats rotate every game, and the order is reversed every other block of n games, so each
      // spec sits both before and after each other spec equally often. Plain rotation keeps the
      // first-listed spec always just before the second: two identical max-mode bots placed that way
      // scored 46.8% vs 37.0% (1,200 games). BENCH_ORDER=rotate gives the old behaviour.
      const n = base.length, rev = process.env.BENCH_ORDER !== 'rotate' && Math.floor(g / n) % 2 === 1;
      const order = rev ? [...base].reverse() : base;
      const specs = order.map((_, i) => order[(i + g) % n]);
      for (const sp of specs) seats[sp] = (seats[sp] || 0) + 1;
      const r = playGame(specs, g, { stats, config });
      if (!r) { unfinished++; continue; }
      stats.turns += r.turns; stats.games++;
      wins[specs[r.winner]] = (wins[specs[r.winner]] || 0) + 1;
    }
    process.send({ wins, seats, stats, unfinished }, () => process.exit(0));
  });
} else {
  const { config, args, name } = parseConfigArgs(process.argv.slice(2));
  const [specArg, gamesArg = '200', procsArg, seedArg = '1'] = args;
  const base = specArg.split(',');
  const N = Number(gamesArg);
  const procs = Number(procsArg || Math.max(1, os.cpus().length - 2));
  const all = Array.from({ length: N }, (_, k) => Number(seedArg) * 1000003 + k);
  const parts = Array.from({ length: procs }, (_, i) => all.filter((_, k) => k % procs === i)).filter((p) => p.length);
  const t0 = Date.now();
  const res = await Promise.all(parts.map((games) => new Promise((resolve, reject) => {
    const w = fork(fileURLToPath(import.meta.url), [], { env: { ...process.env, BENCH_WORKER: '1' } });
    let got = null;
    w.on('message', (m) => { got = m; });
    w.on('exit', (code) => (got ? resolve(got) : reject(new Error('worker exited ' + code))));
    w.send({ base, games, config });
  })));
  const wins = {}, seats = {};
  let ms = 0, calls = 0, max = 0, offers = 0, trades = 0, unfinished = 0, delegated = 0, turns = 0, played = 0, counters = 0, counterTrades = 0;
  const errs = {}, samErrs = {};
  for (const r of res) {
    for (const k in r.wins) wins[k] = (wins[k] || 0) + r.wins[k];
    for (const k in r.seats) seats[k] = (seats[k] || 0) + r.seats[k];
    ms += r.stats.ms; calls += r.stats.calls; max = Math.max(max, r.stats.max); offers += r.stats.offers; trades += r.stats.trades; counters += r.stats.counters || 0; counterTrades += r.stats.counterTrades || 0; unfinished += r.unfinished;
    for (const k in r.stats.errs) errs[k] = (errs[k] || 0) + r.stats.errs[k];
    for (const k in r.stats.samErrs || {}) samErrs[k] = (samErrs[k] || 0) + r.stats.samErrs[k];
    delegated += r.stats.delegated || 0; turns += r.stats.turns || 0; played += r.stats.games || 0;
  }
  const fair = 100 / base.length;
  console.log(`config: ${configLabel(config)}${name !== 'base' && name !== 'custom' ? ` (${name})` : ''}, ${base.length} seats`);
  for (const k of Object.keys(seats)) {
    const p = (wins[k] || 0) / seats[k];
    const se = Math.sqrt(p * (1 - p) / seats[k]);
    console.log(`${k.padEnd(40)} ${(100 * p).toFixed(1).padStart(5)}% ±${(196 * se).toFixed(1)}  (${wins[k] || 0}/${seats[k]} seat-games; fair share ${fair.toFixed(0)}%)`);
  }
  console.log(`${N} games, ${((Date.now() - t0) / 1000).toFixed(0)}s, ${procs} procs | SamBot ${calls ? (ms / calls).toFixed(1) : '-'} ms/move (max ${max.toFixed(0)}), ${calls ? (100 * delegated / calls).toFixed(0) : '-'}% delegated | offers ${offers}, counters ${counters}, trades ${trades} (${counterTrades} from counters), unfinished ${unfinished}, avg turns ${played ? (turns / played).toFixed(0) : '-'}`);
  if (Object.keys(errs).length) console.log('illegal moves:', JSON.stringify(errs));
  if (Object.keys(samErrs).length) console.log('SamBot seats illegal moves:', JSON.stringify(samErrs));
}
