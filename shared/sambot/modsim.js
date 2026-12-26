// Module state SamBot simulates in its search, and module actions it plays
// itself (scored by its win model) instead of taking the module bot's advice.
// Everything here reads public module state from the view (view.mod).
//
//   modPrepare(w, view)        copy the module state the search tracks into w
//   modBuilt(x, q, kind, at)   a core piece was placed in a hypothetical (sim.build)
//   modMoves(w, view, me)      [{ act, outs: () => [[view, p]] }] module actions for my turn
//   ownModules                 module ids whose turn actions SamBot decides itself

import { RES } from '../constants.js';
import * as R from '../rules.js';
import { fork, giveCards, updateRoads } from './sim.js';

// ---------------------------------------------------------------- rivers (Traders & Barbarians 2)
// Gold coins: 1 for settling or building a road by a river, 3 for a bridge; 2 coins buy a
// resource (twice a turn); a resource at the bank rate buys a coin. Richest +1 VP, poorest -2.
const BRIDGE_COST = { brick: 2, wood: 1 };
const BRIDGE_COINS = 3;

function riversVp(gold, q) {
  const max = Math.max(...gold), min = Math.min(...gold);
  let v = 0;
  if (max >= 1 && gold[q] === max && gold.filter((x) => x === max).length === 1) v += 1;
  if (min !== max && gold[q] === min) v -= 2;
  return v;
}

/** Change seat q's coins by k in hypothetical x (copy on write) and move the VP that follow. */
function coins(x, q, k) {
  const rv = x.rv;
  const got = k > 0 ? Math.min(k, rv.supply) : k;
  if (!got) return;
  const before = x.players.map((_, i) => riversVp(rv.gold, i));
  const gold = rv.gold.slice();
  gold[q] += got;
  x.rv = { ...rv, gold, supply: rv.supply - got };
  x.players = x.players.map((pl, i) => {
    const d = riversVp(gold, i) - before[i];
    if (!d) return pl;
    if (i === x.you) x.vpTotal = (x.vpTotal || 0) + d;
    return { ...pl, vp: (pl.vp || 0) + d };
  });
}

const byRiver = (x, hexes) => hexes.some((h) => x.board.hexes[h] && x.board.hexes[h].river);

function riversBuilt(x, q, kind, at) {
  if (kind === 'settlement' && byRiver(x, x.board.vertices[at].hexes)) coins(x, q, 1);
  else if (kind === 'road' && byRiver(x, x.board.edges[at].hexes)) coins(x, q, 1);
}

function riversMoves(w, view, me) {
  const out = [];
  const acts = (view.ui && view.ui.actions) || [];
  for (const d of acts) {
    const t = d.action && d.action.type;
    const opts = (d.picks && d.picks[0] && d.picks[0].options) || [];
    if (t === 'rivers.exchange') {
      for (const o of opts) {
        const r = o.value;
        if (!RES.includes(r) || !((w.bank[r] || 0) > 0)) continue;
        out.push({ act: { type: 'rivers.exchange', res: r }, outs: () => { const x = fork(w); giveCards(x, me, { [r]: 1 }, 1); x.bank[r]--; coins(x, me, -2); return [[x, 1]]; } });
      }
    } else if (t === 'rivers.buyGold') {
      for (const o of opts) {
        const r = o.value, k = parseInt(o.label, 10);
        if (!RES.includes(r) || !(k > 0) || (w.hand[r] || 0) < k) continue;
        out.push({ act: { type: 'rivers.buyGold', res: r }, outs: () => { const x = fork(w); giveCards(x, me, { [r]: k }, -1); x.bank[r] = (x.bank[r] || 0) + k; coins(x, me, 1); return [[x, 1]]; } });
      }
    } else if (t === 'rivers.bridge' && d.enabled !== false) {
      if (!R.canAfford(w.hand, BRIDGE_COST)) continue;
      for (const e of opts) {
        out.push({ act: { type: 'rivers.bridge', edge: e }, outs: () => {
          const x = fork(w);
          giveCards(x, me, BRIDGE_COST, -1);
          for (const r in BRIDGE_COST) x.bank[r] = (x.bank[r] || 0) + BRIDGE_COST[r];
          x.pk = { parent: w.pk, kind: 'road', q: me };
          x.roads[e] = me; // a bridge is a road for every rule
          x.players[me].piecesLeft.road = (x.players[me].piecesLeft.road || 0) - 1;
          if (x.eblocked) { x.eblocked = { ...x.eblocked }; delete x.eblocked[e]; }
          updateRoads(x, [me]);
          coins(x, me, BRIDGE_COINS);
          return [[x, 1]];
        } });
      }
    }
  }
  return out;
}

// ---------------------------------------------------------------- caravans (Traders & Barbarians)
// A building where two camel lines meet (a junction) is worth 1 VP.
function addVp(x, q, n) {
  x.players[q].vp = (x.players[q].vp || 0) + n;
  if (q === x.you) x.vpTotal = (x.vpTotal || 0) + n;
}
function caravansBuilt(x, q, kind, at) {
  if (kind === 'settlement' && x.cv.junctions[at]) addVp(x, q, 1);
}

// ---------------------------------------------------------------- plumbing
export const ownModules = new Set(['rivers']);

export function modPrepare(w, view) {
  const m = view.mod || {};
  if (m.rivers && Array.isArray(m.rivers.gold)) w.rv = { gold: m.rivers.gold.slice(), supply: m.rivers.supply ?? 99 };
  if (m.caravans && m.caravans.junctions) w.cv = { junctions: { ...m.caravans.junctions } };
}

export function modBuilt(x, q, kind, at) {
  if (x.rv) riversBuilt(x, q, kind, at);
  if (x.cv) caravansBuilt(x, q, kind, at);
}

export function modMoves(w, view, me) {
  const out = [];
  if (w.rv) out.push(...riversMoves(w, view, me));
  return out;
}
