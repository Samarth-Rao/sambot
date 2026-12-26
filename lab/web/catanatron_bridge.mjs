// SamBot (shared/sambot, the Tradefolk bot) as a Catanatron player.
//
// A long-lived process: one JSON object per line on stdin, one answer per line
// on stdout. The Python side (lab/src/sambot_js.py) sends the Catanatron
// map once per game and then the state at each decision; this file rebuilds
// the position as a Tradefolk game state (same board graph, built from the
// Catanatron tiles), asks samAction for its move and answers with the
// Catanatron action [ACTION_TYPE, value].
//
//   {type:'hello'}                                   -> {ok, model}
//   {type:'game', id, tiles, vps, friendlyRobber}    -> {ok, vertices, edges}
//   {type:'decide', id, seat, opts, st, legal}       -> {action:[TYPE, value], ms} | {action:null, why}
//   {type:'end', id}                                 -> {ok}
//
// Geometry: Catanatron cube (x, y, z) is Tradefolk axial (q = x, r = z); both
// are pointy-top with corners N, NE, SE, S, SW, NW, so Catanatron node ids and
// Tradefolk vertex ids pair up corner by corner (checked to be a bijection).
// Edges are node pairs on one side and vertex pairs on the other.

import readline from 'node:readline';
import { viewFor, normalizeConfig } from '../../shared/engine.js';
import { buildBoard, DIRS } from '../../shared/hex.js';
import { RES } from '../../shared/constants.js';
import * as R from '../../shared/rules.js';
import { samAction, SAM_MODEL_VERSION } from '../../shared/sambot/index.js';

const CAT_RES = ['WOOD', 'BRICK', 'SHEEP', 'WHEAT', 'ORE']; // same order as RES: wood brick wool grain stone
const TERRAIN = { WOOD: 'forest', BRICK: 'hills', SHEEP: 'pasture', WHEAT: 'fields', ORE: 'mountains' };
const HARBOR = { WOOD: 'wood', BRICK: 'brick', SHEEP: 'wool', WHEAT: 'grain', ORE: 'stone' };
const CORNERS = ['NORTH', 'NORTHEAST', 'SOUTHEAST', 'SOUTH', 'SOUTHWEST', 'NORTHWEST']; // Tradefolk corner order
// Catanatron directions as axial (q, r) steps.
const DIR_AXIAL = { EAST: [1, 0], WEST: [-1, 0], NORTHEAST: [1, -1], SOUTHWEST: [-1, 1], NORTHWEST: [0, -1], SOUTHEAST: [0, 1] };
// A port tile's two harbor nodes (catanatron.models.map.PORT_DIRECTION_TO_NODEREFS).
const PORT_NODES = {
  WEST: ['NORTHWEST', 'SOUTHWEST'], NORTHWEST: ['NORTH', 'NORTHWEST'], NORTHEAST: ['NORTHEAST', 'NORTH'],
  EAST: ['SOUTHEAST', 'NORTHEAST'], SOUTHEAST: ['SOUTH', 'SOUTHEAST'], SOUTHWEST: ['SOUTHWEST', 'SOUTH'],
};
const DEV_TYPE = { KNIGHT: 'soldier', YEAR_OF_PLENTY: 'yearOfPlenty', MONOPOLY: 'monopoly', ROAD_BUILDING: 'roadBuilding', VICTORY_POINT: 'victoryPoint' };
const COLORS = ['red', 'blue', 'orange', 'white'];

const games = new Map();

const ckey = (c) => c.join(',');
const ekey = (a, b) => (a < b ? `${a},${b}` : `${b},${a}`);
const toHand = (arr) => Object.fromEntries(RES.map((r, i) => [r, arr[i] || 0]));
const toCards = (arr) => Object.fromEntries(RES.map((r, i) => [r, arr[i] || 0]).filter(([, n]) => n > 0));
const fromCards = (c) => RES.map((r) => (c && c[r]) || 0);

/** The Tradefolk board for a Catanatron map, and the id maps both ways. */
function setupGame(msg) {
  const tiles = msg.tiles.map((t) => ({
    q: t.c[0], r: t.c[2],
    terrain: t.t === 'LAND' ? (t.res ? TERRAIN[t.res] : 'desert') : 'sea',
    number: t.t === 'LAND' && t.res ? t.num : null,
  }));
  const harbors = [];
  for (const t of msg.tiles) {
    if (t.t !== 'PORT') continue;
    const [dq, dr] = DIR_AXIAL[t.dir];
    const side = DIRS.findIndex(([a, b]) => a === -dq && b === -dr); // the land hex's side facing the port
    harbors.push({ q: t.c[0] + dq, r: t.c[2] + dr, side, type: t.res ? HARBOR[t.res] : 'any', _nodes: PORT_NODES[t.dir].map((k) => t.nodes[k]) });
  }
  const board = buildBoard(tiles, harbors);
  const node2v = new Map(), v2node = new Map(), coord2hex = new Map(), hex2coord = new Map();
  msg.tiles.forEach((t, i) => {
    const h = board.hexes[i];
    if (h.q !== t.c[0] || h.r !== t.c[2]) throw new Error(`tile order mismatch at ${ckey(t.c)}`);
    coord2hex.set(ckey(t.c), i);
    hex2coord.set(i, t.c);
    CORNERS.forEach((k, j) => {
      const n = t.nodes[k], v = h.corners[j];
      if (node2v.has(n) && node2v.get(n) !== v) throw new Error(`node ${n} maps to two vertices`);
      if (v2node.has(v) && v2node.get(v) !== n) throw new Error(`vertex ${v} maps to two nodes`);
      node2v.set(n, v); v2node.set(v, n);
    });
  });
  if (node2v.size !== board.vertices.length) throw new Error(`node/vertex count mismatch ${node2v.size} vs ${board.vertices.length}`);
  const e2v = new Map();
  for (const e of board.edges) e2v.set(ekey(e.v[0], e.v[1]), e.id);
  const edgeOf = (a, b) => e2v.get(ekey(node2v.get(a), node2v.get(b)));
  // Harbors must sit on the port's own two nodes.
  board.harbors.forEach((hb, i) => {
    const want = harbors[i]._nodes.map((n) => node2v.get(n)).sort((a, b) => a - b);
    const got = [...hb.vertices].sort((a, b) => a - b);
    if (want[0] !== got[0] || want[1] !== got[1]) throw new Error(`harbor ${i} misplaced`);
  });
  const config = normalizeConfig({ vpTarget: msg.vps, variants: { friendlyRobber: !!msg.friendlyRobber } });
  const g = { board, node2v, v2node, coord2hex, hex2coord, edgeOf, config, vps: msg.vps, colors: msg.colors, discardLimit: msg.discardLimit };
  games.set(msg.id, g);
  if (games.size > 64) games.delete(games.keys().next().value); // callers that never send 'end'
  return { ok: true, vertices: board.vertices.length, edges: board.edges.length, harbors: board.harbors.length };
}

/** The Tradefolk game state for a Catanatron state (st), as seat `me` sees the table. */
function hexState(g, st, me) {
  const n = st.players.length;
  const buildings = {}, roads = {};
  for (const [node, p, kind] of st.buildings) buildings[g.node2v.get(node)] = { p, kind: kind === 'CITY' ? 'city' : 'settlement' };
  for (const [a, b, p] of st.roads) roads[g.edgeOf(a, b)] = p;
  const setup = st.prompt === 'BUILD_INITIAL_SETTLEMENT' || st.prompt === 'BUILD_INITIAL_ROAD';
  const turn = setup ? 0 : st.turns + 1;
  const players = st.players.map((pl, i) => {
    let dev;
    if (i === me) {
      dev = [];
      for (const k in st.myDev) for (let j = 0; j < st.myDev[k]; j++) {
        // Catanatron keeps one flag per card type: held since the start of this turn (playable).
        const old = k === 'VICTORY_POINT' || (st.myDevOld && st.myDevOld[k]);
        dev.push({ type: DEV_TYPE[k], turn: old ? turn - 1 : turn });
      }
    } else dev = Array.from({ length: pl.devCount }, () => ({ type: 'hidden', turn: 0 }));
    return {
      name: `P${i}`, color: COLORS[i % 4], isBot: true, hand: toHand(pl.hand || [0, 0, 0, 0, 0]), dev,
      soldiers: pl.knights, vp: pl.vp, roadLen: pl.roadLen, islandVp: 0, bonusIslands: [], homeIslands: [],
    };
  });
  const awards = { longestRoad: null, largestArmy: null, harbormaster: null };
  st.players.forEach((pl, i) => { if (pl.road) awards.longestRoad = i; if (pl.army) awards.largestArmy = i; });
  const s = {
    v: 0, boardV: 0, config: g.config, vpTarget: g.vps, board: g.board, hidden: {}, islands: {}, res: [...RES],
    players, buildings, roads, ships: {}, vpieces: {}, eblocked: {}, vblocked: {}, noRoads: {},
    robber: g.coord2hex.get(ckey(st.robber)), pirate: null,
    phase: 'main', pending: null, stack: [], current: st.turnIdx, turn, dice: null,
    setupOrder: [...Array(n).keys(), ...[...Array(n).keys()].reverse()], setupIdx: 0,
    bank: toHand(st.bank), devDeck: Array(st.deck).fill('x'), trade: null, tradeSeq: 0,
    awards, turnFlags: { devPlayed: st.devPlayed ? 1 : 0, shipMoved: false, offers: st.offers || 0 },
    pairedFrom: null, log: [], winner: null, mod: {},
    bankMax: toHand([19, 19, 19, 19, 19]), deckMax: 25,
  };
  switch (st.prompt) {
    case 'BUILD_INITIAL_SETTLEMENT':
      s.phase = 'setup'; s.current = me;
      s.pending = { step: 'settlement', round: st.mySettlements >= 1 ? 2 : 1, vertex: null, kind: 'settlement', noRoad: false };
      break;
    case 'BUILD_INITIAL_ROAD':
      s.phase = 'setup'; s.current = me;
      s.pending = { step: 'road', round: st.mySettlements >= 2 ? 2 : 1, vertex: g.node2v.get(st.lastSettlement), kind: 'settlement', noRoad: false };
      break;
    case 'PLAY_TURN':
      s.current = me;
      if (st.roadBuilding) { s.phase = 'roadBuilding'; s.pending = { left: st.freeRoads }; } else s.phase = st.rolled ? 'main' : 'roll';
      break;
    case 'DISCARD':
      s.phase = 'discard'; s.pending = { need: { [me]: 1 } }; // one card at a time, as Catanatron asks
      break;
    case 'MOVE_ROBBER':
      s.phase = 'robber'; s.current = me; s.pending = {};
      break;
    case 'DECIDE_TRADE':
    case 'DECIDE_ACCEPTEES': {
      const t = st.trade;
      const responses = {};
      if (st.prompt === 'DECIDE_ACCEPTEES') st.acceptees.forEach((ok, q) => { if (q !== st.offerer) responses[q] = ok ? 'accept' : 'decline'; });
      s.current = st.offerer;
      // counters: null -> Catanatron has no counteroffers, so SamBot makes none.
      s.trade = { id: `${st.turns}:${t.join('')}`, from: st.offerer, give: toCards(t.slice(0, 5)), get: toCards(t.slice(5, 10)), to: null, responses, counters: null };
      break;
    }
    default:
      throw new Error(`unknown prompt ${st.prompt}`);
  }
  return s;
}

function viewOf(g, s, me) {
  const v = viewFor(s, me, { board: false });
  v.board = g.board; // shared, never written by the bot (as play.mjs botView)
  if (g.discardLimit != null) v.handLimit = g.discardLimit;
  return v;
}

const sameCoord = (a, b) => a[0] === b[0] && a[1] === b[1] && a[2] === b[2];

/** Catanatron action [TYPE, value] for a Tradefolk action. */
function toCatan(g, st, me, a, s, opts, legal) {
  const node = (v) => g.v2node.get(v);
  const edge = (e) => g.board.edges[e].v.map(node).sort((x, y) => x - y);
  switch (a.type) {
    case 'placeSettlement': return ['BUILD_SETTLEMENT', node(a.vertex)];
    case 'placeRoad': return ['BUILD_ROAD', edge(a.edge)];
    case 'build':
      if (a.kind === 'road') return ['BUILD_ROAD', edge(a.at)];
      if (a.kind === 'settlement') return ['BUILD_SETTLEMENT', node(a.at)];
      if (a.kind === 'city') return ['BUILD_CITY', node(a.at)];
      return null;
    case 'buyDev': return ['BUY_DEVELOPMENT_CARD', null];
    case 'roll': return ['ROLL', null];
    case 'endTurn': return ['END_TURN', null];
    case 'bankTrade': {
      const g0 = Object.keys(a.give).find((r) => a.give[r] > 0), r0 = Object.keys(a.get).find((r) => a.get[r] > 0);
      const k = a.give[g0], G = CAT_RES[RES.indexOf(g0)];
      return ['MARITIME_TRADE', [...Array(k).fill(G), ...Array(4 - k).fill(null), CAT_RES[RES.indexOf(r0)]]];
    }
    case 'playDev':
      if (a.card === 'soldier') return ['PLAY_KNIGHT_CARD', null];
      if (a.card === 'roadBuilding') return ['PLAY_ROAD_BUILDING', null];
      if (a.card === 'monopoly') return ['PLAY_MONOPOLY', CAT_RES[RES.indexOf(a.res)]];
      if (a.card === 'yearOfPlenty') {
        const list = [];
        RES.forEach((r, i) => { for (let j = 0; j < (a.cards[r] || 0); j++) list.push(CAT_RES[i]); });
        return ['PLAY_YEAR_OF_PLENTY', list];
      }
      return null;
    case 'discard': {
      const r = Object.keys(a.cards).find((x) => a.cards[x] > 0);
      return r ? ['DISCARD_RESOURCE', CAT_RES[RES.indexOf(r)]] : null;
    }
    case 'moveRobber': {
      // Tradefolk moves the robber, then steals; Catanatron does both in one action.
      const coord = g.hex2coord.get(a.hex);
      const opts2 = legal.filter((x) => x[0] === 'MOVE_ROBBER' && sameCoord(x[1][0], coord));
      if (!opts2.length) return null;
      const victims = opts2.map((x) => x[1][1]).filter((c) => c != null);
      if (victims.length <= 1) return ['MOVE_ROBBER', [coord, victims[0] ?? null]];
      const s2 = { ...s, phase: 'steal', robber: a.hex, pending: { victims: victims.map((c) => g.colors.indexOf(c)).sort((x, y) => x - y) } };
      const b = samAction(viewOf(g, s2, me), me, opts);
      const vic = b && b.type === 'steal' ? g.colors[b.victim] : null;
      return ['MOVE_ROBBER', [coord, victims.includes(vic) ? vic : victims[0]]];
    }
    case 'offerTrade': return ['OFFER_TRADE', [...fromCards(a.give), ...fromCards(a.get)]];
    case 'respondTrade': return [a.accept ? 'ACCEPT_TRADE' : 'REJECT_TRADE', null];
    case 'confirmTrade': return ['CONFIRM_TRADE', [...st.trade.slice(0, 10), g.colors[a.with]]];
    case 'cancelTrade': return ['CANCEL_TRADE', null];
    default: return null;
  }
}

function decide(msg) {
  const g = games.get(msg.id);
  if (!g) throw new Error(`unknown game ${msg.id}`);
  const me = msg.seat, st = msg.st;
  const s = hexState(g, st, me);
  const peek = msg.opts.peek !== false;
  const opts = { ...msg.opts, gameId: msg.id };
  const offers = opts.offers !== false;
  delete opts.peek; delete opts.offers;
  if (peek) opts.peekHands = Object.fromEntries(st.players.map((pl, i) => [i, toHand(pl.hand)]));
  const view = viewOf(g, s, me);
  // No offers of its own (it still answers others'): SamBot makes none when the
  // view marks a paired turn (5-6 player rule), which changes nothing else here.
  if (!offers && s.phase === 'main' && !s.trade) view.paired = { from: me, to: me };
  const t0 = performance.now();
  const a = samAction(view, me, opts);
  if (a === undefined || a === null) return { action: null, why: `samAction gave nothing in ${s.phase}`, ms: performance.now() - t0 };
  if (a.type === 'wait') return { action: null, why: 'wait', ms: performance.now() - t0 };
  const out = toCatan(g, st, me, a, s, opts, msg.legal || []);
  return out ? { action: out, ms: performance.now() - t0, hex: a.type } : { action: null, why: `unmapped ${JSON.stringify(a)}`, ms: performance.now() - t0 };
}

/** Tradefolk's legal spots for a Catanatron state, in Catanatron ids (for tests: lab/src/test_sambot_js.py). */
function check(msg) {
  const g = games.get(msg.id);
  const me = msg.seat, s = hexState(g, msg.st, me);
  const node = (v) => g.v2node.get(v);
  const edge = (e) => g.board.edges[e].v.map(node).sort((x, y) => x - y);
  const main = { ...s, phase: 'main', pending: null, current: me };
  const rob = { ...s, phase: 'robber', pending: {}, current: me };
  return {
    setupSettlements: R.legalSettlements({ ...s, phase: 'setup', pending: { step: 'settlement' } }, me).map(node).sort((a, b) => a - b),
    settlements: R.legalSettlements(main, me).map(node).sort((a, b) => a - b),
    roads: R.legalRoads(main, me).map(edge).sort((a, b) => a[0] - b[0] || a[1] - b[1]),
    robber: R.legalRobberHexes(rob, me).map((h) => g.hex2coord.get(h)),
    rates: R.bankRates(main, me),
    production: Object.fromEntries(g.board.vertices.map((v) => [node(v.id), v.hexes.map((h) => g.board.hexes[h]).filter((h) => h.number).map((h) => [h.terrain, h.number])])),
  };
}

function handle(msg) {
  switch (msg.type) {
    case 'hello': return { ok: true, model: SAM_MODEL_VERSION };
    case 'game': return setupGame(msg);
    case 'decide': return decide(msg);
    case 'check': return check(msg);
    case 'end': games.delete(msg.id); return { ok: true };
    default: throw new Error(`unknown message ${msg.type}`);
  }
}

const rl = readline.createInterface({ input: process.stdin, terminal: false });
rl.on('line', (line) => {
  if (!line.trim()) return;
  let out;
  try { out = handle(JSON.parse(line)); } catch (e) { out = { error: String(e && e.stack || e) }; }
  process.stdout.write(JSON.stringify(out) + '\n');
});
