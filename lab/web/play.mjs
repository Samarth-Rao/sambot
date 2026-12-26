// Shared game loop for the bot lab's Tradefolk tools (bench, datagen).
// Seats are specs: easy | normal | hard (Tradefolk's bots) or
// sam[:level[:style[:persona[:flags]]]] (SamBot; flags: rf1/rf3 = 5-8 player turn-order fix (ROOT_RELFIX), rdv1-3 = kind-diverse root candidates (ROOT_DIV), hp25 = offer partners by P(holds) >= 25% (ROOT_PHOLD), notrade, nolook, peek, d3 = search depth 3, k10 = top 10,
// max = win-only trading, nowin = no win-now trade check, open=NAME = forced opening strategy (openings.mjs), f2 = forecast rounds, so3 = default-mode offers a turn (so0 = one screened offer), wo7 = win offers a turn, wt6 = forced-win line length, ws2 = win-steal threshold /10, m5 = forecast weight 0.5, nomod = no module actions, modlate = module actions after core moves, mx=a+b = module actions SamBot plays itself (shared/sambot/modown.js; mx=none = none),
// nonext = research settings off, nx / nxr / nxo / nxd = research settings on in module games: all / forecast move choice / opening model / card bonus).
// A spec may end in @path/to/model.json to try other weights (w_unit, fixed); its "opts" object, if any, overrides samAction options (rootm, devbias, ...).
// adv:<kind> seats an attacker (see adversaries.mjs).
// hp:<personality> seats a human proxy (humanproxy.mjs: hard-bot building, trade answers / offers / robber / knights
// fitted on human games; rational | generous | leaderaverse | impulsive | grudge).
// Game variants: playGame(specs, seed, { config }) with a Tradefolk game config
// ({ modules: {...}, variants: {...}, vpTarget }); parseConfigArgs() reads
// --variant NAME (see VARIANTS), --config JSON, --modules a,b,key=value and
// --variants friendlyRobber,... from a command line.
import fs from 'node:fs';
import { createGame, applyAction, viewFor, whoMustAct, fallbackAction, totalVp, normalizeConfig } from '../../shared/engine.js';
import { PLAYER_COLORS, RES } from '../../shared/constants.js';
import { botAction, resetBot } from '../../shared/bot.js';
import { samAction } from '../../shared/sambot/index.js';
import { STYLES, PERSONAS } from '../../shared/sambot/weights.js';
import { advAction } from './adversaries.mjs';
// Human-proxy seats (hp:) need humanproxy.mjs, fitted on the STAC corpus (CC BY-NC-SA), which is not in this repo.
const HP = await import('./humanproxy.mjs').catch(() => null);
const HP_PERSONALITIES = HP ? HP.PERSONALITIES : {};
import { openFilter } from './openings.mjs';

// Counteroffers and whole-table offers, as the Tradefolk engine is adding them
// (counterTrade, trade.counters in the offerer's terms, confirmTrade takes a
// counter, offerTrade.to ignored). Until engine.js has them natively, this shim
// plays that protocol; once the engine creates trade.counters itself, it steps aside.
export function applyTrade(s, p, a) {
  if (a && a.type === 'offerTrade') {
    const r = applyAction(s, p, { ...a, to: undefined });
    if (!r.error && s.trade && s.trade.counters === undefined) { s.trade.counters = {}; s.trade._shim = true; }
    return r;
  }
  const tr = s.trade;
  if (!tr || !tr._shim || !a) return applyAction(s, p, a);
  const has = (h, c) => Object.keys(c).every((r) => (h[r] || 0) >= c[r]);
  const size = (c) => Object.values(c || {}).reduce((x, y) => x + y, 0);
  if (a.type === 'counterTrade') {
    if (tr.from === p || s.phase !== 'main') return { error: 'No offer for you' };
    if (!size(a.give) || !size(a.get) || Object.keys(a.give).some((r) => a.give[r] && a.get[r])) return { error: 'Counter must give and get something' };
    if (!has(s.players[p].hand, a.give)) return { error: 'You do not have those' };
    tr.counters[p] = { give: { ...a.get }, get: { ...a.give } }; // stored in the offerer's terms
    tr.responses[p] = 'counter';
    return { ok: true };
  }
  if (a.type === 'respondTrade') { delete tr.counters[p]; return applyAction(s, p, a); }
  if (a.type === 'confirmTrade' && tr.from === p && tr.responses[a.with] === 'counter' && tr.counters[a.with]) {
    const c = tr.counters[a.with];
    const saved = { give: tr.give, get: tr.get };
    tr.give = c.give; tr.get = c.get; tr.responses[a.with] = 'accept';
    const r = applyAction(s, p, { type: 'confirmTrade', with: a.with });
    if (r.error && s.trade) { s.trade.give = saved.give; s.trade.get = saved.get; s.trade.responses[a.with] = 'counter'; }
    return r;
  }
  return applyAction(s, p, a);
}

// Named game configs for the lab (every variant the website offers).
export const VARIANTS = {
  base: {},
  friendly: { variants: { friendlyRobber: true } },
  harbormaster: { variants: { harbormaster: true } },
  special: { variants: { specialBuild: true } },
  allvariants: { variants: { friendlyRobber: true, harbormaster: true, specialBuild: true } },
  events: { modules: { events: true } },
  sea: { modules: { seafarers: true, seaMap: 'islands' } },
  fog: { modules: { seafarers: true, seaMap: 'fog' } },
  fishing: { modules: { fishing: true } },
  rivers: { modules: { rivers: true } },
  caravans: { modules: { caravans: true } },
  raids: { modules: { raids: true } },
  wagons: { modules: { wagons: true } },
  knights: { modules: { knights: true } },
  explorers: { modules: { explorers: true, exScenario: 'full' } },
  'explorers-landHo': { modules: { explorers: true, exScenario: 'landHo' } },
  'explorers-lairs': { modules: { explorers: true, exScenario: 'lairs' } },
  'explorers-fish': { modules: { explorers: true, exScenario: 'fish' } },
  'explorers-spices': { modules: { explorers: true, exScenario: 'spices' } },
  'sea-events': { modules: { seafarers: true, seaMap: 'islands', events: true } },
  'sea-caravans': { modules: { seafarers: true, events: true } },
  'knights-sea': { modules: { knights: true, seafarers: true } },
};

/** Pull config flags out of argv: { config, args (the rest), name }. */
export function parseConfigArgs(argv) {
  const args = [];
  let config = {};
  let name = 'base';
  const modules = {}, variants = {};
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    const val = () => { const eq = a.indexOf('='); return eq > 0 && a.startsWith('--') ? a.slice(eq + 1) : argv[++i]; };
    if (a === '--config' || a.startsWith('--config=')) { config = JSON.parse(val()); name = 'custom'; }
    else if (a === '--variant' || a.startsWith('--variant=')) {
      name = val();
      if (!VARIANTS[name]) throw new Error(`unknown variant ${name}; known: ${Object.keys(VARIANTS).join(', ')}`);
      config = JSON.parse(JSON.stringify(VARIANTS[name]));
    } else if (a === '--modules' || a.startsWith('--modules=')) {
      for (const m of val().split(',').filter(Boolean)) { const [k, v] = m.split('='); modules[k] = v === undefined ? true : v; }
      name = 'custom';
    } else if (a === '--variants' || a.startsWith('--variants=')) {
      for (const k of val().split(',').filter(Boolean)) variants[k] = true;
      name = 'custom';
    } else if (a === '--vp' || a.startsWith('--vp=')) { config.vpTarget = Number(val()); }
    else args.push(a);
  }
  if (Object.keys(modules).length) config.modules = { ...(config.modules || {}), ...modules };
  if (Object.keys(variants).length) config.variants = { ...(config.variants || {}), ...variants };
  return { config, args, name };
}

/** Short label for a config (what normalizeConfig keeps). */
export function configLabel(config) {
  const c = normalizeConfig(config || {});
  const mods = Object.keys(c.modules).filter((k) => c.modules[k] === true);
  const opts = mods.includes('seafarers') ? [`seaMap=${c.modules.seaMap}`] : [];
  if (mods.includes('explorers')) opts.push(`exScenario=${c.modules.exScenario}`);
  const vars = Object.keys(c.variants).filter((k) => c.variants[k]);
  return [...mods, ...opts, ...vars].join('+') || 'base';
}

export function rng(a) { return () => { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }

const models = new Map();
function loadModel(path) {
  if (!models.has(path)) {
    const m = JSON.parse(fs.readFileSync(path, 'utf8'));
    models.set(path, { id: path, weights: { ...(m.fixed || {}), ...m.w_unit }, opts: m.opts || null }); // opts: samAction options the file also sets (research/spsa: rootm, devbias, ...)
  }
  return models.get(path);
}

export function parseSpec(spec) {
  // A trailing ! marks a seat the attackers treat as their target (default: every SamBot seat).
  if (spec.endsWith('!')) return { ...parseSpec(spec.slice(0, -1)), victim: true, name: spec };
  const [body, modelPath] = spec.split('@');
  const [kind, lv, style, persona, flags = ''] = body.split(':');
  if (kind === 'adv') return { kind, level: lv, style: lv, flags: '' }; // adv:<attacker>, see adversaries.mjs
  if (kind === 'hp') { // hp:<personality>, see humanproxy.mjs
    if (!HP) throw new Error(`hp: seats need humanproxy.mjs, which is not in this repo (${spec})`);
    if (lv && !HP_PERSONALITIES[lv]) throw new Error(`unknown human-proxy personality "${lv}" in ${spec} (known: ${Object.keys(HP_PERSONALITIES).join(', ')})`);
    return { kind, level: lv || 'rational', style: lv || 'rational', flags: '' };
  }
  // A flag put in the style or persona field was silently ignored before (it plays the default bot): refuse it.
  if (kind === 'sam' && style && !STYLES[style]) throw new Error(`unknown SamBot style "${style}" in ${spec} (flags go in the 5th field: sam:10:::flag)`);
  if (kind === 'sam' && persona && !PERSONAS[persona]) throw new Error(`unknown SamBot persona "${persona}" in ${spec} (flags go in the 5th field: sam:10:::flag)`);
  const om = /open=(\w+)/.exec(flags);
  return { kind, level: lv ? Number(lv) : 10, style, persona, flags, model: modelPath ? loadModel(modelPath) : null, openFilter: om ? openFilter(om[1]) : undefined };
}

// Lab flags for the research settings in module games: nx = all of them, nxr = forecast move choice, nxo = opening model, nxd = card bonus (combinable: nxrd).
function nxParts(flags) {
  const m = /nx([rod]*)/.exec(flags);
  if (!m[1]) return true;
  return [...m[1]].map((c) => ({ r: 'rootf', o: 'openw', d: 'devbias' })[c]);
}

// A bot's view with the board shared: one copy of the board per game and board version (boardV)
// instead of a deep copy of it inside every view. Games come out identical in the base game and in
// every variant and module, and no bot writes to the board (lab/research/views_check.mjs and
// play_views_check.mjs); bot-only games cost 3-22% less CPU. Everything else in the view is still a
// fresh copy: SamBot's kernel tells unchanged pieces by object identity, so raw views are not safe.
// PLAY_VIEWS=full in the environment gives plain viewFor views (to compare).
const boardCopies = new WeakMap(); // game state -> { v: its boardV, board: the copy the bots read }
export function botView(s, p) {
  if (process.env.PLAY_VIEWS === 'full') return viewFor(s, p);
  let c = boardCopies.get(s);
  if (!c || c.v !== s.boardV) { c = { v: s.boardV, board: viewFor(s, null).board }; boardCopies.set(s, c); }
  const v = viewFor(s, p, { board: false });
  v.board = c.board;
  if (s.labId != null) v.gameId = s.labId; // SamBot's per-game memory: one key per game played, even when a board is replayed
  return v;
}

export function decide(s, p, spec, stats, samSeats = []) {
  const v = botView(s, p);
  const sp = typeof spec === 'string' ? parseSpec(spec) : spec;
  if (sp.kind === 'adv') return advAction(v, p, sp.level || sp.style, samSeats);
  if (sp.kind === 'hp') return HP.hpAction(v, p, sp.level, (w, q) => botAction(w, q, 'hard'));
  if (sp.kind === 'sam') {
    const peekHands = sp.flags.includes('peek') ? Object.fromEntries(s.players.map((pl, i) => [i, sp.flags.includes('peekr') ? Object.fromEntries(RES.map((r) => [r, pl.hand[r] || 0])) : pl.hand])) : undefined; // peekr: resources only
    const t = performance.now();
    const a = samAction(v, p, { level: sp.level, style: sp.style, persona: sp.persona, peekHands, trade: !sp.flags.includes('notrade'), lookahead: sp.flags.includes('nolook') ? 0 : undefined, model: sp.model, mode: sp.flags.includes('max') ? 'max' : undefined, counter: sp.flags.includes('noco') ? false : undefined, winNow: sp.flags.includes('nowin') ? false : undefined, winNowV: sp.flags.includes('wn2') ? 2 : undefined, sbForecast: sp.flags.includes('sbf') || undefined, fk: sp.flags.includes('nofk') ? 0 : sp.flags.includes('fk2') || sp.flags.includes('fkx') ? 2 : sp.flags.includes('fk') || undefined, fkMods: sp.flags.includes('fkx') || undefined, trackCom: sp.flags.includes('notcom') ? false : sp.flags.includes('tcom') || undefined, trackFix: sp.flags.includes('notfix') ? false : sp.flags.includes('tfix') || undefined, trackFixWagon: sp.flags.includes('twg') || undefined, trackJoint: sp.flags.includes('tjoint') || undefined, trackComKeys: sp.flags.includes('tcomk') || undefined, trackMods: sp.flags.includes('notmod') ? false : sp.flags.includes('tmod') || undefined, offerwork: /(?<![a-z])ow(\d+)/.test(sp.flags) ? Number(/(?<![a-z])ow(\d+)/.exec(sp.flags)[1]) * 100 : undefined, resid: /rs(\d)/.test(sp.flags) ? Number(/rs(\d)/.exec(sp.flags)[1]) : undefined, modport: /mp(\d)/.test(sp.flags) ? Number(/mp(\d)/.exec(sp.flags)[1]) : undefined, phold: /(?<![a-z])hp(\d+)/.test(sp.flags) ? Number(/(?<![a-z])hp(\d+)/.exec(sp.flags)[1]) / 100 : undefined, rootdiv: /rdv(\d)/.test(sp.flags) ? Number(/rdv(\d)/.exec(sp.flags)[1]) : undefined, relfix: /(?<![a-z])rf(\d)/.test(sp.flags) ? Number(/(?<![a-z])rf(\d)/.exec(sp.flags)[1]) : undefined, ph: sp.flags.includes('phx') ? 0 : /ph\d/.test(sp.flags) ? [...sp.flags.matchAll(/ph(\d)/g)].reduce((t, m) => t | (1 << Number(m[1])), 0) : undefined, devbias: /db(\d+)/.test(sp.flags) ? Number(/db(\d+)/.exec(sp.flags)[1]) / 1000 : undefined, pairedFix: sp.flags.includes('pt') || undefined, wnRobber: sp.flags.includes('wr') || undefined, hvCal: sp.flags.includes('hv') || undefined, rootf: /hz(\d)/.test(sp.flags) ? Number(/hz(\d)/.exec(sp.flags)[1]) : undefined, winoffer: /wo(\d+)/.test(sp.flags) ? Number(/wo(\d+)/.exec(sp.flags)[1]) : undefined, winturn: /wt(\d+)/.test(sp.flags) ? Number(/wt(\d+)/.exec(sp.flags)[1]) : undefined, winsteal: /ws(\d+)/.test(sp.flags) ? Number(/ws(\d+)/.exec(sp.flags)[1]) / 10 : undefined, playbias: /(?<![a-z])pb(\d+)/.test(sp.flags) ? Number(/(?<![a-z])pb(\d+)/.exec(sp.flags)[1]) / 1000 : undefined, maxOfferMode: /mxo(\d)/.test(sp.flags) ? Number(/mxo(\d)/.exec(sp.flags)[1]) : undefined, selfoffer: /so(\d)/.test(sp.flags) ? Number(/so(\d)/.exec(sp.flags)[1]) : undefined, fkRob: /rbl(\d)/.test(sp.flags) ? Number(/rbl(\d)/.exec(sp.flags)[1]) : undefined, openFilter: sp.openFilter, modActs: sp.flags.includes('nomod') ? false : undefined, modLate: sp.flags.includes('modlate') || undefined, windowOwn: /(?<![a-z])win(?![a-z0-9])/.test(sp.flags), nextMods: /nx/.test(sp.flags) ? nxParts(sp.flags) : undefined, next: sp.flags.includes('nonext') ? false : undefined, skill: sp.flags.includes('sk') || undefined, forecast: /(?<![a-z])f(\d)/.test(sp.flags) ? Number(/(?<![a-z])f(\d)/.exec(sp.flags)[1]) : undefined, mix: /(?<![a-z])m(\d)/.test(sp.flags) ? Number(/(?<![a-z])m(\d)/.exec(sp.flags)[1]) / 10 : undefined, depth: /(?<![a-z])d(\d)/.test(sp.flags) ? Number(/(?<![a-z])d(\d)/.exec(sp.flags)[1]) : undefined, topK: /(?<![a-z])k(\d+)/.test(sp.flags) ? Number(/(?<![a-z])k(\d+)/.exec(sp.flags)[1]) : undefined, slip: /sl(\d+)/.test(sp.flags) ? Number(/sl(\d+)/.exec(sp.flags)[1]) / 100 : undefined, slipT: /st(\d+)/.test(sp.flags) ? Number(/st(\d+)/.exec(sp.flags)[1]) / 1000 : undefined, mx: /mx=([\w+]+)/.test(sp.flags) ? /mx=([\w+]+)/.exec(sp.flags)[1].split('+').filter((x) => x !== 'none') : undefined, ...((sp.model && sp.model.opts) || {}) });
    if (stats) { const dt = performance.now() - t; stats.ms += dt; stats.calls++; stats.max = Math.max(stats.max, dt); if (a === undefined) stats.delegated = (stats.delegated || 0) + 1; }
    sp.lastDelegated = a === undefined;
    if (a !== undefined) return a;
    return botAction(v, p, 'hard');
  }
  return botAction(v, p, sp.kind);
}

/**
 * Play one game. onTurnEnd(s) is called after every end of turn (and once after setup).
 * The dice, the steals and the bots' own random choices come from Math.random: it is seeded from the
 * game's seed for the length of the game, so a seed gives the same game in every run and process
 * (and two bots tested on the same seeds see the same luck until they first choose differently).
 * PLAY_RANDOM=free in the environment leaves Math.random alone, as it was before.
 */
export function playGame(specs, seed, opts = {}) {
  if (process.env.PLAY_RANDOM === 'free') return playSeeded(specs, seed, opts);
  const real = Math.random;
  Math.random = rng(Math.imul(seed | 0, 0x9E3779B1) ^ 0x5bd1e995); // a stream of its own, apart from the board's rng(seed)
  try { return playSeeded(specs, seed, opts); } finally { Math.random = real; }
}
/**
 * The engine's own luck (dice, steals, module dice) comes from a stream keyed by the game's seed, the
 * turn number, the move's type and how many moves of that type came before it in the turn, not from the shared stream the bots draw from. So
 * turn 40's roll is the same in both arms of a paired test even after the bots first chose differently,
 * which keeps the pairing tight for the whole game. PLAY_DICE=shared gives the old single stream.
 */
function applyKeyed(s, p, a, seed, keyed) {
  if (!keyed) return applyTrade(s, p, a);
  if (keyed.turn !== s.turn) { keyed.turn = s.turn; keyed.n = {}; }
  const t = String(a.type || ''), k = keyed.n[t] = (keyed.n[t] || 0) + 1;
  let h = 0; for (let i = 0; i < t.length; i++) h = Math.imul(h ^ t.charCodeAt(i), 0x01000193);
  const outer = Math.random;
  Math.random = rng(Math.imul(seed | 0, 0x2545F491) ^ Math.imul(s.turn + 1, 0x27D4EB2F) ^ Math.imul(k, 0x165667B1) ^ h);
  try { return applyTrade(s, p, a); } finally { Math.random = outer; }
}
let labGames = 0;
function playSeeded(specs, seed, { onTurnEnd, stats, config = {}, maxTurns = 600 } = {}) {
  resetBot();
  const parsed = specs.map(parseSpec);
  const s = createGame(config, specs.map((_, i) => ({ name: 'Player ' + (i + 1), color: PLAYER_COLORS[i % PLAYER_COLORS.length].id, isBot: !(process.env.PLAY_HUMANS || '').split(',').includes(String(i)) })), rng(seed));
  s.labId = `lab${++labGames}:${seed}`; // without it SamBot would match a replayed board to the earlier game and reuse its memory (gamekey.js)
  const marked = parsed.some((x) => x.victim);
  const samSeats = parsed.map((x, i) => ((marked ? x.victim : x.kind === 'sam') ? i : -1)).filter((i) => i >= 0);
  let guard = 0, wasSetup = true, lastTurn = s.turn;
  const keyed = process.env.PLAY_DICE !== 'shared' && process.env.PLAY_RANDOM !== 'free' ? { turn: -1, n: {} } : null;
  while (s.phase !== 'over' && s.turn < maxTurns && guard++ < 200000) {
    const who = whoMustAct(s);
    // Like the server should: bots that owe an answer to an open offer go before its maker.
    if (s.trade && who.length > 1) who.push(who.shift());
    for (const p of who) {
      if (!whoMustAct(s).includes(p)) continue; // an earlier move this pass may have changed who has to act
      const a = decide(s, p, parsed[p], stats, samSeats);
      if (a && a.type === 'wait') continue;
      if (stats && a) {
        if (a.type === 'offerTrade') stats.offers++;
        if (a.type === 'counterTrade') stats.counters = (stats.counters || 0) + 1;
        if (a.type === 'confirmTrade') { stats.trades++; if (s.trade && s.trade.responses[a.with] === 'counter') stats.counterTrades = (stats.counterTrades || 0) + 1; }
      }
      const r = a ? applyKeyed(s, p, a, seed, keyed) : { error: 'none' };
      if (r.error) {
        if (stats) {
          const k = (a ? a.type : 'null') + ': ' + r.error; stats.errs[k] = (stats.errs[k] || 0) + 1;
          if (parsed[p].kind === 'sam') { stats.samErrs = stats.samErrs || {}; const k2 = `${parsed[p].lastDelegated ? 'delegated' : 'own'} ${s.phase}/${k}`; stats.samErrs[k2] = (stats.samErrs[k2] || 0) + 1; }
        }
        const fb = fallbackAction(s, p); if (fb) applyAction(s, p, fb);
      }
      if (s.phase === 'over') break;
    }
    if (onTurnEnd && s.phase !== 'over') {
      if (wasSetup && s.phase !== 'setup') { onTurnEnd(s); lastTurn = s.turn; }
      else if (s.turn !== lastTurn && s.phase !== 'setup') { onTurnEnd(s); lastTurn = s.turn; }
    }
    wasSetup = s.phase === 'setup';
  }
  if (s.phase !== 'over') return null;
  return { winner: s.winner, vps: s.players.map((_, i) => totalVp(s, i)), turns: s.turn };
}
