// SamBot's judgement: the learned win model, beliefs about hidden cards, and
// the persona-based trade judge. Ported from catanai (my_player.py,
// beliefs.py, trading.py); the numbers come from weights.js.

import { RES } from '../constants.js';
import { MODEL, STYLES, PERSONAS, CONST } from './weights.js';
import { features, production, vpScale } from './features.js';
import { handSize, handOf } from './sim.js';
import { probsOf, noteCheck } from './fast.js';

// ---------------------------------------------------------------- model
const cache = new Map();
/** Weights as [name, weight] pairs, tilted by styles (e.g. ['cities', 'noleader']). */
export function modelTerms(styles = [], base = null) {
  const key = styles.join('+') + (base ? '|' + base.id : '');
  if (cache.has(key)) return cache.get(key);
  const w = { ...(base ? base.weights : MODEL.weights) };
  for (const s of styles) {
    const tilt = STYLES[s];
    if (!tilt) throw new Error(`unknown SamBot style: ${s}`);
    for (const f in tilt) w[f] = (w[f] || 0) * tilt[f][0] + tilt[f][1];
  }
  const terms = Object.entries(w).filter(([, x]) => x !== 0);
  cache.set(key, terms);
  return terms;
}

function logits(terms, feats, discardCost) {
  return feats.map((f) => {
    let s = 0;
    for (const [name, wt] of terms) s += (f[name] || 0) * wt;
    return s - discardCost * f.discard_exp;
  });
}

function softmax(xs) {
  const m = Math.max(...xs);
  const e = xs.map((x) => Math.exp(x - m));
  const z = e.reduce((a, b) => a + b, 0);
  return e.map((x) => x / z);
}

// ---------------------------------------------------------------- beliefs
/** Expected VP cards hidden in each opponent's hand, from public info only. */
// cal (lab: hv): fitted on SamBot and hard-bot games (lab/web/lab/keeprate.mjs):
// held cards are VP cards far more often than the deck share, even right after purchase
// (other cards get played), and more so the longer they are held:
// logit p = logit(base) + a + b * min(idle, cap).
export const HV_CAL = { a: 0.8, b: 0.3, cap: 6 };
export function hiddenVp(w, viewer, suspicion = 1, idle = {}, cal = null) {
  const mine = viewer === w.you ? (w.dev || []).filter((c) => c.type === 'victoryPoint').length : 0;
  const unseenVp = Math.max(0, CONST.VP_CARDS - mine);
  let unseen = w.deckCount || 0;
  w.players.forEach((pl, i) => { if (i !== viewer) unseen += pl.devCount || 0; });
  const out = {};
  const base = unseen > 0 ? Math.min(0.999, unseenVp / unseen) : 0;
  w.players.forEach((pl, i) => {
    if (i === viewer) return;
    const n = pl.devCount || 0;
    // Cards kept for turns without being played are more likely victory points.
    const odds = base >= 1 ? 1e9 : cal ? (base / (1 - base)) * Math.exp(cal.a + cal.b * Math.min(idle[i] || 0, cal.cap)) : (base / (1 - base)) * (1 / CONST.KEEP_RATE) ** (idle[i] || 0);
    out[i] = Math.min(n, n * (odds / (1 + odds)) * suspicion);
  });
  return out;
}

function roundToTotal(xs, total) {
  const fl = xs.map(Math.floor);
  let left = total - fl.reduce((a, b) => a + b, 0);
  const order = xs.map((x, i) => [x - Math.floor(x), i]).sort((a, b) => b[0] - a[0]);
  for (let k = 0; k < order.length && left > 0; k++, left--) fl[order[k][1]]++;
  return fl;
}

/** Opponents' hands as a viewer would guess them: card count split by what they produce. */
export function estimateHands(w, viewer) {
  const est = {};
  w.players.forEach((pl, i) => {
    if (i === viewer) return;
    const { tprod } = production(w, i);
    const mix = RES.map((r) => (tprod[r] || 0) + 0.02);
    const z = mix.reduce((a, b) => a + b, 0);
    const n = pl.handCount || 0;
    const counts = roundToTotal(mix.map((x) => (n * x) / z), n);
    est[i] = Object.fromEntries(RES.map((r, k) => [r, counts[k]]));
  });
  return est;
}

// ---------------------------------------------------------------- value
export function vpOf(w, q) {
  return q === w.you ? w.vpTotal || 0 : (w.players[q].vp || 0) + ((w.hidden && w.hidden[q]) || 0);
}

/** P(each seat wins) from w.you's seat. `asIfEnded` scores "if my turn stopped here". */
export function winProbs(bot, w, { asIfEnded = true, persona = bot.persona } = {}) {
  const me = w.you;
  const n = w.players.length;
  // The fast kernel gives the same numbers (kernel.js); null: a position it does not model.
  if (bot.fast === true) { const p = probsOf(bot, w, asIfEnded, persona); if (p) return p; }
  const out = winProbsPlain(bot, w, asIfEnded, persona, me, n);
  if (bot.fast === 'check') { const p = probsOf(bot, w, asIfEnded, persona); if (p) noteCheck('winProbs', out, p); }
  return out;
}

function winProbsPlain(bot, w, asIfEnded, persona, me, n) {
  if ((w.vpTotal || 0) >= w.vpTarget) return w.players.map((_, i) => (i === me ? 1 : 0));
  const current = asIfEnded ? (w.nextRoller ?? (me + 1) % n) : w.current;
  const feats = features(w, me, { current, hidden: w.hidden, hands: w.est });
  const xs = logits(bot.terms, feats, CONST.DISCARD_COST * persona.discard_fear);
  if (w.skillOff) for (let q = 0; q < n; q++) xs[q] += w.skillOff[q] || 0; // stronger players are bigger threats
  return softmax(xs);
}

export function value(bot, w, asIfEnded = true) {
  return winProbs(bot, w, { asIfEnded })[w.you];
}

// ---------------------------------------------------------------- trade judge
const BUILDS = [
  [{ grain: 2, stone: 3 }, 1.0],
  [{ wood: 1, brick: 1, wool: 1, grain: 1 }, 1.0],
  [{ wool: 1, grain: 1, stone: 1 }, 0.5],
  [{ wood: 1, brick: 1 }, 0.3],
];
const pays = (h, c) => Object.keys(c).every((r) => (h[r] || 0) >= c[r]);
function buildsCompleted(before, after) {
  let t = 0;
  for (const [c, wt] of BUILDS) if (pays(after, c) && !pays(before, c)) t += wt;
  return t;
}

/** The same position seen from seat q (their hand is my estimate of it). */
export function asSeat(w, q) {
  if (q === w.you) return w;
  const est = { ...w.est, [w.you]: { ...w.hand } };
  delete est[q];
  const hidden = hiddenVp({ ...w, you: q, dev: [] }, q);
  return {
    ...w,
    you: q,
    skillOff: null, // their judgement is modelled without my read of everyone's skill
    hand: { ...(w.est[q] || {}) },
    vpTotal: (w.players[q].vp || 0) + ((w.hidden && w.hidden[q]) || 0),
    dev: [],
    est,
    hidden,
  };
}

/**
 * Net worth to w.you of moving from w to `after` by trading with `partner`,
 * under `persona`; null if the persona refuses outright.
 */
// The position before a trade is the same for every offer a decision looks at: its probabilities are kept
// on it (checked against what they depend on), which halves the cost of screening offers.
const beforeMemo = new WeakMap(); // w -> [{ bot terms, persona, hidden, est, probs }]
function beforeProbs(bot, w, persona) {
  let l = beforeMemo.get(w);
  if (!l) beforeMemo.set(w, l = []);
  for (const e of l) if (e.terms === bot.terms && e.persona === persona && e.hidden === w.hidden && e.est === w.est && e.skill === w.skillOff && e.bot === bot) return e.probs;
  const probs = winProbs(bot, w, { asIfEnded: false, persona });
  l.push({ terms: bot.terms, persona, hidden: w.hidden, est: w.est, skill: w.skillOff, bot, probs });
  return probs;
}
export function tradeUtility(bot, w, partner, after, persona = bot.persona) {
  const me = w.you;
  const partnerVp = vpOf(w, partner);
  if (partnerVp * vpScale(w) >= persona.refuse_at_vp) return null; // on the 10-point scale
  const before = beforeProbs(bot, w, persona);
  const aft = winProbs(bot, after, { asIfEnded: false, persona });
  let u = aft[me] - before[me];
  let othersVp = 0;
  w.players.forEach((_, c) => { if (c !== partner) othersVp = Math.max(othersVp, vpOf(w, c)); });
  const lead = Math.max(0, partnerVp - othersVp) * vpScale(w);
  u -= persona.leader_aversion * lead * Math.max(0, aft[partner] - before[partner]);
  u += CONST.NEED_BONUS * persona.need_weight * buildsCompleted(handOf(w, me), handOf(after, me));
  return u;
}

export const PERSONA = (name) => PERSONAS[name] || PERSONAS.default;
export { handSize };
