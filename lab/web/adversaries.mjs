// Attackers for exploit testing: players doing something odd or "stupid" on
// purpose, to see whether SamBot can be beaten or derailed by it. Each is
// Tradefolk's hard bot with one twist, so a fair comparison is "attacker in this
// seat" vs "plain hard bot in this seat".
//
//   adv:fisher   every turn, offers SamBot seats lopsided deals in its own favour
//   adv:spammer  floods offers that look great for others, then cancels them (costs nothing)
//   adv:flooder  90 offers a turn to non-SamBot seats, cancelled, to push real events out of the log window
//   adv:feeder   actually completes generous trades early (looks naive), then plays hard
//   adv:sandbag  takes poor opening spots, then plays hard
//   adv:griefer  always robs a SamBot seat and turns down all its offers
//   adv:roads    only roads and villages (no cities, no action cards)
//   adv:army     buys action cards whenever it can and plays soldiers at once
//   adv:hoarder  never builds until it can afford a city (sits on cards)
//   adv:random   legal moves picked at random
import { botAction } from '../../shared/bot.js';
import { RES } from '../../shared/constants.js';
import * as R from '../../shared/rules.js';

const mem = new Map(); // per game seat/turn: offers made
const canPay = (h, c) => Object.keys(c).every((r) => (h[r] || 0) >= c[r]);
const most = (h) => RES.filter((r) => (h[r] || 0) > 0).sort((a, b) => (h[b] || 0) - (h[a] || 0));
const least = (h) => [...RES].sort((a, b) => (h[a] || 0) - (h[b] || 0));

function turnMem(v, p) {
  const k = `${v.board.hexes.slice(0, 6).map((h) => h.terrain + (h.number || '')).join('')}:${p}:${v.turn}`;
  if (!mem.has(k)) { if (mem.size > 2000) mem.clear(); mem.set(k, { offers: 0 }); }
  return mem.get(k);
}

/** Settle my own open offer: confirm with any taker (fisher) or cancel. */
function settle(v, p, confirm) {
  const t = v.trade;
  const taker = v.players.map((_, q) => q).find((q) => t.responses[q] === 'accept');
  const pending = v.players.some((_, q) => q !== p && (!t.to || t.to.includes(q)) && !t.responses[q]);
  if (taker != null && confirm) return { type: 'confirmTrade', with: taker };
  if (pending) return { type: 'wait' };
  return { type: 'cancelTrade' };
}

export function advAction(v, p, kind, samSeats) {
  const base = () => botAction(v, p, 'hard');
  const mine = v.current === p;
  // Answering others' offers.
  if (v.phase === 'main' && !mine && v.trade && v.trade.from !== p && (!v.trade.to || v.trade.to.includes(p)) && !v.trade.responses[p]) {
    if (kind === 'griefer' && samSeats.includes(v.trade.from)) return { type: 'respondTrade', accept: false };
    return base();
  }
  if (v.phase === 'main' && mine && v.trade && v.trade.from === p) return settle(v, p, kind !== 'spammer' && kind !== 'flooder');

  switch (kind) {
    case 'fisher':
    case 'spammer':
    case 'flooder':
    case 'feeder': {
      if (v.phase !== 'main' || !mine || v.trade || v.pending) break;
      const m = turnMem(v, p);
      const limit = kind === 'spammer' ? 8 : kind === 'flooder' ? 90 : kind === 'feeder' ? (v.turn < 40 ? 2 : 0) : 4;
      if (m.offers >= limit) break;
      const h = v.hand || {};
      const have = most(h);
      if (!have.length) break;
      m.offers++;
      if (kind === 'flooder') {
        const others = v.players.map((_, q) => q).filter((q) => q !== p && !samSeats.includes(q));
        if (!others.length) break;
        const r = RES.filter((x) => x !== have[0])[m.offers % 4];
        return { type: 'offerTrade', give: { [have[0]]: 1 }, get: { [r]: 1 + (m.offers % 2) }, to: [others[m.offers % others.length]] };
      }
      const targets = kind === 'feeder' ? undefined : samSeats.filter((q) => q !== p);
      if (kind === 'fisher') {
        // 1 of my most plentiful for 2 of what I lack most, then 1:1, varying each try.
        const want = least(h).filter((r) => r !== have[0]);
        const r = want[(m.offers - 1) % want.length];
        const get = m.offers <= 2 ? { [r]: 2 } : { [r]: 1 };
        return { type: 'offerTrade', give: { [have[0]]: 1 }, get, to: targets };
      }
      // spammer / feeder: generous offers (3 for 1).
      const g = have[0];
      if ((h[g] || 0) < 2) break;
      const r = least(h).find((x) => x !== g);
      return { type: 'offerTrade', give: { [g]: Math.min(3, h[g]) }, get: { [r]: 1 }, to: targets };
    }
    case 'sandbag':
      if (v.phase === 'setup' && mine && v.pending && v.pending.step === 'settlement') {
        // A poor spot: the lowest-pip legal one.
        const opts = R.legalSettlements(v, p).map((id) => [id, v.board.vertices[id].hexes.reduce((t, hid) => { const hx = v.board.hexes[hid]; return t + (hx.number ? 6 - Math.abs(hx.number - 7) : 0); }, 0)]);
        opts.sort((a, b) => a[1] - b[1]);
        if (opts.length) return { type: 'placeSettlement', vertex: opts[Math.min(3, opts.length - 1)][0] };
      }
      break;
    case 'griefer':
      if (v.phase === 'robber' && mine) {
        let best = null, bs = -1;
        for (const hex of R.legalRobberHexes(v, p)) {
          const hx = v.board.hexes[hex];
          let s = 0;
          for (const k of hx.corners || []) { const b = v.buildings[k]; if (b && samSeats.includes(b.p) && b.p !== p) s += (hx.number ? 6 - Math.abs(hx.number - 7) : 0) * (b.kind === 'city' ? 2 : 1); }
          if (s > bs) { bs = s; best = hex; }
        }
        if (best != null && bs > 0) return { type: 'moveRobber', hex: best };
      }
      if (v.phase === 'steal' && mine) {
        const vic = (v.pending.victims || []).find((q) => samSeats.includes(q) && v.players[q].handCount > 0);
        if (vic != null) return { type: 'steal', victim: vic };
      }
      break;
    case 'roads': {
      const a = base();
      if (a && ((a.type === 'build' && a.kind === 'city') || a.type === 'buyDev')) return v.phase === 'main' && mine ? { type: 'endTurn' } : a;
      return a;
    }
    case 'army': {
      if (v.phase === 'main' && mine && !v.trade && v.devEnabled && v.deckCount > 0 && canPay(v.hand || {}, v.costs.devCard)) return { type: 'buyDev' };
      const playable = (v.dev || []).some((c) => c.type === 'soldier' && c.turn < v.turn) && !(v.turnFlags && v.turnFlags.devPlayed >= 1);
      if ((v.phase === 'main' || v.phase === 'roll') && mine && !v.trade && playable) return { type: 'playDev', card: 'soldier' };
      break;
    }
    case 'hoarder': {
      const a = base();
      if (v.phase === 'main' && mine && a && (a.type === 'build' || a.type === 'buyDev' || a.type === 'bankTrade') && !(a.type === 'build' && a.kind === 'city')) {
        if (!canPay(v.hand || {}, v.costs.city)) return { type: 'endTurn' };
      }
      return a;
    }
    case 'random':
      return null; // the caller falls back to the engine's random legal move
    default:
      break;
  }
  return base();
}
