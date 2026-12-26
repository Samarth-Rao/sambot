// Opening strategies: describe a seat's opening, and force SamBot into one.
//
// Used by play.mjs (spec flag open=NAME, e.g. sam:10:::open=harbor) and by
// strategies.mjs (which measures what each strategy is worth).
//
// A filter is (w, me, at, second) -> keep this spot? SamBot falls back to all
// spots when none pass, so a forced strategy is "this kind of opening when the
// board allows it", and the rest of the game is played normally.
import * as R from '../../shared/rules.js';
import { TERRAIN_RES, pips } from '../../shared/constants.js';

const RES = ['wood', 'brick', 'wool', 'grain', 'stone'];

/** Per-spot facts: pips per resource, producing hexes (land), harbour ('any' / resource / null). */
export function spotFacts(board, at) {
  const vx = board.vertices[at];
  const prod = {};
  let land = 0, total = 0;
  for (const hid of vx.hexes) {
    const h = board.hexes[hid];
    if (!h || !R.isLandHex(h)) continue;
    const r = TERRAIN_RES[h.terrain];
    if (r && h.number) { land++; const p = pips(h.number); prod[r] = (prod[r] || 0) + p; total += p; }
  }
  const harbor = vx.harbor != null && board.harbors[vx.harbor] ? board.harbors[vx.harbor].type : null;
  return { prod, land, total, harbor };
}

const sum = (o, keys) => keys.reduce((t, k) => t + (o[k] || 0), 0);
const mine = (w, me) => Object.keys(w.buildings).map(Number).filter((v) => w.buildings[v] && w.buildings[v].p === me);
function union(board, spots) {
  const prod = {};
  for (const at of spots) for (const [r, p] of Object.entries(spotFacts(board, at).prod)) prod[r] = (prod[r] || 0) + p;
  return prod;
}
/** Vertices within `d` edges of `from` (ignoring buildings). */
function near(board, from, d) {
  let frontier = [from];
  const seen = new Set(frontier);
  for (let k = 0; k < d; k++) {
    const next = [];
    for (const v of frontier) for (const a of board.vertices[v].adj) if (!seen.has(a)) { seen.add(a); next.push(a); }
    frontier = next;
  }
  return seen;
}
const harborNear = (board, at, d, ok) => [...near(board, at, d)].some((v) => { const f = spotFacts(board, v); return f.harbor && ok(f.harbor); });

// ---------------------------------------------------------------- forced strategies
export const FILTERS = {
  // A settlement on a harbour from the start (usually a 1-2 hex coastal spot).
  harbor: (w, me, at, second) => !second || mine(w, me).some((v) => spotFacts(w.board, v).harbor) || !!spotFacts(w.board, at).harbor,
  // A settlement on a 2:1 harbour for a resource I produce well (4+ pips with this spot).
  harbor21: (w, me, at, second) => {
    const f = spotFacts(w.board, at);
    const have = mine(w, me);
    const ok = (h, prod) => h && h !== 'any' && (prod[h] || 0) >= 4;
    if (!second) return true;
    if (have.some((v) => ok(spotFacts(w.board, v).harbor, union(w.board, [...have, at])))) return true;
    return ok(f.harbor, union(w.board, [...have, at]));
  },
  // Both settlements on three producing hexes, with a 2:1 harbour for a resource I make 5+ pips of, two roads away to rush.
  portRush: (w, me, at, second) => {
    const f = spotFacts(w.board, at);
    if (f.land < 3) return false;
    if (!second) return true;
    const prod = union(w.board, [...mine(w, me), at]);
    return [...mine(w, me), at].some((v) => harborNear(w.board, v, 2, (h) => h !== 'any' && (prod[h] || 0) >= 5));
  },
  // Both settlements on three land hexes (no harbour plan).
  triple: (w, me, at) => spotFacts(w.board, at).land >= 3,
  // Ore-wheat-sheep: cities and action cards.
  ows: (w, me, at) => { const p = spotFacts(w.board, at).prod; return (p.stone || p.grain) && sum(p, ['stone', 'grain', 'wool']) >= 2 * sum(p, ['wood', 'brick']); },
  // Wood-brick: roads and settlements.
  roads: (w, me, at) => { const p = spotFacts(w.board, at).prod; return (p.wood || p.brick) && sum(p, ['wood', 'brick']) >= sum(p, ['stone', 'grain']); },
  // All five resources (or as many as any second spot gives), trading for the rest.
  balanced: (w, me, at, second, all) => {
    if (!second) return true;
    const have = mine(w, me);
    const kinds = (v) => Object.keys(union(w.board, [...have, v])).length;
    const best = Math.max(...(all || [at]).map(kinds));
    return kinds(at) >= Math.min(5, best);
  },
  // Most pips, nothing else.
  pips: (w, me, at, second, all) => {
    const t = (v) => spotFacts(w.board, v).total;
    return t(at) >= Math.max(...(all || [at]).map(t));
  },
};

/** SamBot opts.openFilter for a strategy name (passes the legal spots for "best available" rules). */
export function openFilter(name) {
  const f = FILTERS[name];
  if (!f) throw new Error('unknown opening strategy ' + name + ' (one of ' + Object.keys(FILTERS).join(', ') + ')');
  return (w, me, at, second) => f(w, me, at, second, R.legalSettlements(w, me));
}

// ---------------------------------------------------------------- describing an opening
/** What kind of opening seat p has (after setup): flags and numbers. */
export function describeOpening(s, p) {
  const spots = Object.keys(s.buildings).map(Number).filter((v) => s.buildings[v] && s.buildings[v].p === p);
  const facts = spots.map((v) => spotFacts(s.board, v));
  const prod = union(s.board, spots);
  const total = sum(prod, RES);
  const kinds = RES.filter((r) => prod[r]).length;
  const harbors = facts.map((f) => f.harbor).filter(Boolean);
  const h21 = harbors.some((h) => h !== 'any' && (prod[h] || 0) >= 4);
  const triples = facts.filter((f) => f.land >= 3).length;
  const portNear = spots.some((v) => harborNear(s.board, v, 2, (h) => h !== 'any' && (prod[h] || 0) >= 5));
  const ows = sum(prod, ['stone', 'grain', 'wool']) >= 2 * sum(prod, ['wood', 'brick']) && (prod.stone || 0) > 0 && (prod.grain || 0) > 0;
  const roads = sum(prod, ['wood', 'brick']) >= sum(prod, ['stone', 'grain']) && (prod.wood || 0) > 0 && (prod.brick || 0) > 0;
  let kind;
  if (harbors.length) kind = h21 ? 'harbor 2:1 at start' : 'harbor 3:1 at start';
  else if (triples === 2 && portNear) kind = 'port rush (two 3-hex spots, 2:1 near)';
  else if (ows) kind = 'ore-wheat-sheep';
  else if (roads) kind = 'wood-brick';
  else if (kinds === 5) kind = 'balanced (all 5)';
  else kind = 'mixed';
  return { kind, total, kinds, harbor: harbors.length > 0, h21, triples, portNear, ows, roads, prod };
}
