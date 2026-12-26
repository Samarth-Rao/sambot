"""Domestic (player-to-player) trading for any Catanatron player.

Catanatron's engine supports offers, but none of its bots use them: F always
rejects (accepting looks like a no-op to a one-step search) and AlphaBeta
crashed on the prompt. This module gives any bot trading, judged the way a
thoughtful human judges a trade:

- the change in my chance to win (learned model, from my seat), which already
  counts what the trade does for the partner;
- leader aversion: the more a partner leads (visible VP plus suspected hidden
  VP cards), the more a trade must pay me to help them; flat refusal at
  `refuse_at_vp`;
- suspicion: unplayed dev cards may be VP cards (card counting plus "held a
  long time and never played", see beliefs.py), scaled by the persona;
- needs now vs later: a bonus for trades that make a build affordable now;
- discard fear: getting under 8 cards before a possible 7 is worth paying for;
- margin: how much better than break-even a deal must be.

Personas (PERSONAS) set those knobs. `with_trading(PlayerClass)` wraps any
bot so it answers, confirms and makes offers with a TradeJudge.
"""

import os
from dataclasses import dataclass

from catanatron.models.actions import generate_playable_actions
from catanatron.models.enums import RESOURCES, Action, ActionPrompt, ActionType
from catanatron.state_functions import (
    get_player_freqdeck,
    player_freqdeck_add,
    player_freqdeck_subtract,
    player_has_rolled,
    player_key,
)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WOOD, BRICK, SHEEP, WHEAT, ORE = range(5)
BUILDS = (  # (cost freqdeck, how much completing it matters)
    ((0, 0, 0, 2, 3), 1.0),  # city
    ((1, 1, 1, 1, 0), 1.0),  # settlement
    ((0, 0, 1, 1, 1), 0.5),  # dev card
    ((1, 1, 0, 0, 0), 0.3),  # road
)


@dataclass(frozen=True)
class Persona:
    leader_aversion: float = 1.0  # x partner's VP lead x partner's gain
    refuse_at_vp: float = 8.0  # never trade with someone this close to winning
    suspicion: float = 1.0  # x expected hidden VP cards of others
    need_weight: float = 1.0  # bonus for completing a build now
    discard_fear: float = 1.0  # x cost of expected cards lost to a 7
    margin: float = 0.002  # minimum net gain (win-probability units)
    max_offers: int = 1  # offers per turn


PERSONAS = {
    "default": Persona(),
    # Distrusts leaders and hidden cards; wants clearly good deals.
    "cautious": Persona(leader_aversion=2.5, refuse_at_vp=7, suspicion=1.6, need_weight=0.6,
                        discard_fear=1.5, margin=0.006),
    # Easy to deal with; trades for what it needs now.
    "friendly": Persona(leader_aversion=0.3, refuse_at_vp=9, suspicion=0.8, need_weight=1.5,
                        margin=0.0),
    # Only takes trades that favor it; offers a lot.
    "shark": Persona(leader_aversion=1.2, refuse_at_vp=8, suspicion=1.2, need_weight=0.7,
                     margin=0.005, max_offers=2),
    # Lives in the moment: overpays to build now or to dodge a 7.
    "impulsive": Persona(leader_aversion=0.5, refuse_at_vp=9, need_weight=3.0, discard_fear=2.0,
                         margin=-0.002, max_offers=2),
}

# Logit cost per expected card lost to a 7 (≈ value of a card in hand).
DISCARD_COST = 0.10
# Win-probability bonus for a trade that completes a build (x need_weight x build weight).
NEED_BONUS = 0.008


# ---------- trade mechanics
def trade_after(game, offerer, partner, value10):
    """A copy of game with the trade (offerer gives value10[:5], gets [5:10]) done."""
    g = game.copy()
    give, get = list(value10[:5]), list(value10[5:10])
    player_freqdeck_subtract(g.state, offerer, give)
    player_freqdeck_add(g.state, offerer, get)
    player_freqdeck_subtract(g.state, partner, get)
    player_freqdeck_add(g.state, partner, give)
    # The copy inherits the old legal moves; hands changed, so regenerate.
    g.playable_actions = generate_playable_actions(g.state)
    return g


def candidate_offers(hand):
    """1:1, 2:1, 1:2 and 2:2 (two different wants) swaps the hand can pay for."""
    out = []
    for i in range(5):
        if hand[i] == 0:
            continue
        for j in range(5):
            if i == j:
                continue
            for give_n, get_n in ((1, 1), (2, 1), (1, 2)):
                if hand[i] < give_n:
                    continue
                v = [0] * 10
                v[i] = give_n
                v[5 + j] = get_n
                out.append(tuple(v))
            # one of each of two different resources for 2 of mine
            for k in range(j + 1, 5):
                if k == i or hand[i] < 2:
                    continue
                v = [0] * 10
                v[i] = 2
                v[5 + j] = 1
                v[5 + k] = 1
                out.append(tuple(v))
    return out


def can_pay(game, color, freqdeck):
    hand = get_player_freqdeck(game.state, color)
    return all(h >= n for h, n in zip(hand, freqdeck))


def is_offer_moment(game, color):
    s = game.state
    return (
        s.current_prompt == ActionPrompt.PLAY_TURN
        and s.current_color() == color
        and not s.is_road_building
        and player_has_rolled(s, color)
    )


class TradeMemory:
    """Per-turn bookkeeping so a player never loops on offers."""

    def __init__(self):
        self.turn = None
        self.made = set()

    def reset_if_new_turn(self, game):
        key = (game.state.num_turns, game.state.current_turn_index)
        if key != self.turn:
            self.turn = key
            self.made = set()


# ---------- judgment
def _builds_completed(hand_before, hand_after):
    total = 0.0
    for cost, weight in BUILDS:
        could = all(h >= c for h, c in zip(hand_before, cost))
        can = all(h >= c for h, c in zip(hand_after, cost))
        if can and not could:
            total += weight
    return total


class TradeJudge:
    """Scores trades for one seat with a learned win model plus a persona."""

    def __init__(self, persona=None, model=None):
        self.persona = persona or PERSONAS["default"]
        if model is None:
            from my_player import load_model

            model = load_model(os.path.join(ROOT, "models", "current.json"))
        self.model = model
        import sam_features as sf

        self.sf = sf
        self._dexp = sf.FEATURE_NAMES.index("discard_exp")
        self._beliefs = {}  # viewer -> (position key, beliefs)
        self._before = {}  # viewer -> (position key, win probs)

    @staticmethod
    def _key(game):
        return (id(game.state), len(game.state.action_records))

    def beliefs(self, game, me):
        from beliefs import hidden_vp_beliefs

        key = self._key(game)
        hit = self._beliefs.get(me)
        if hit is None or hit[0] != key:
            hit = (key, hidden_vp_beliefs(game, me, self.persona.suspicion))
            self._beliefs[me] = hit
        return hit[1]

    def before_probs(self, game, me, beliefs):
        key = self._key(game)
        hit = self._before.get(me)
        if hit is None or hit[0] != key:
            hit = (key, self.win_probs(game, me, beliefs))
            self._before[me] = hit
        return hit[1]

    def win_probs(self, game, me, beliefs):
        """P(each seat wins) from me's seat (hidden VP by my beliefs)."""
        import math

        feats = self.sf.all_player_features(game, me, None, beliefs)
        logits = self.model.logits(feats)
        cost = DISCARD_COST * self.persona.discard_fear
        logits = [lg - cost * f[self._dexp] for lg, f in zip(logits, feats)]
        m = max(logits)
        e = [math.exp(x - m) for x in logits]
        z = sum(e)
        return {c: e[i] / z for i, c in enumerate(game.state.colors)}

    def vp_est(self, game, color, me, beliefs):
        k = player_key(game.state, color)
        vis = game.state.player_state[f"{k}_VICTORY_POINTS"]
        if color == me:
            return game.state.player_state[f"{k}_ACTUAL_VICTORY_POINTS"]
        return vis + beliefs.get(color, 0.0)

    def utility(self, game, me, partner, after_game, beliefs=None):
        """Net worth to `me` of moving from game to after_game by trading with partner.
        Returns None if the persona refuses outright."""
        p = self.persona
        beliefs = beliefs if beliefs is not None else self.beliefs(game, me)
        partner_vp = self.vp_est(game, partner, me, beliefs)
        if partner_vp >= p.refuse_at_vp:
            return None
        before = self.before_probs(game, me, beliefs)
        after = self.win_probs(after_game, me, beliefs)
        u = after[me] - before[me]
        # Leader aversion: beyond what the model already counts, dislike
        # feeding whoever is ahead, in proportion to their lead.
        others_vp = max(
            self.vp_est(game, c, me, beliefs) for c in game.state.colors if c not in (partner,)
        )
        lead = max(0.0, partner_vp - others_vp)
        u -= p.leader_aversion * lead * max(0.0, after[partner] - before[partner])
        # Needs now: completing a build is worth a bit extra.
        hb = get_player_freqdeck(game.state, me)
        ha = get_player_freqdeck(after_game.state, me)
        u += NEED_BONUS * p.need_weight * _builds_completed(hb, ha)
        return u

    def accepts(self, game, me, offerer, value10):
        after = trade_after(game, offerer, me, value10)
        u = self.utility(game, me, offerer, after)
        return u is not None and u > self.persona.margin


# ---------- wrapper for any bot
def with_trading(base_cls, persona="default", label=None):
    """Subclass of base_cls that trades with a TradeJudge(persona)."""

    class Trading(base_cls):
        def __init__(self, color, params=None):
            super().__init__(color, params)
            self._trade_mem = TradeMemory()
            self._judge = None

        @property
        def judge(self):
            if self._judge is None:
                self._judge = TradeJudge(PERSONAS[persona])
                # how I expect a typical partner to judge my offers
                self._partner_judge = TradeJudge(PERSONAS["default"], self._judge.model)
            return self._judge

        def decide(self, game, playable_actions):
            s = game.state
            if s.current_prompt == ActionPrompt.DECIDE_TRADE:
                return self._answer(game, playable_actions)
            if s.current_prompt == ActionPrompt.DECIDE_ACCEPTEES:
                return self._choose_acceptee(game, playable_actions)
            if is_offer_moment(game, self.color):
                offer = self._maybe_offer(game)
                if offer is not None:
                    return offer
            return super().decide(game, playable_actions)

        def _answer(self, game, actions):
            accept = next((a for a in actions if a.action_type == ActionType.ACCEPT_TRADE), None)
            reject = next(a for a in actions if a.action_type == ActionType.REJECT_TRADE)
            if accept is None:
                return reject
            trade = game.state.current_trade
            offerer = game.state.colors[trade[10]]
            return accept if self.judge.accepts(game, self.color, offerer, trade[:10]) else reject

        def _choose_acceptee(self, game, actions):
            j = self.judge
            best, best_u = None, j.persona.margin
            for a in actions:
                if a.action_type != ActionType.CONFIRM_TRADE:
                    continue
                partner = a.value[10]
                u = j.utility(game, self.color, partner, trade_after(game, self.color, partner, a.value[:10]))
                if u is not None and u > best_u:
                    best, best_u = a, u
            return best or next(a for a in actions if a.action_type == ActionType.CANCEL_TRADE)

        def _maybe_offer(self, game):
            j = self.judge
            mem = self._trade_mem
            mem.reset_if_new_turn(game)
            if len(mem.made) >= j.persona.max_offers:
                return None
            hand = get_player_freqdeck(game.state, self.color)
            others = [c for c in game.state.colors if c != self.color]
            beliefs = j.beliefs(game, self.color)
            best, best_u = None, j.persona.margin
            pj = self._partner_judge
            for v10 in candidate_offers(hand):
                if v10 in mem.made:
                    continue
                for partner in others:
                    if not can_pay(game, partner, v10[5:10]):
                        continue
                    if not pj.accepts(game, partner, self.color, v10):
                        continue  # no point asking; they'd refuse
                    after = trade_after(game, self.color, partner, v10)
                    u = j.utility(game, self.color, partner, after, beliefs)
                    if u is not None and u > best_u:
                        best, best_u = v10, u
            if best is None:
                return None
            mem.made.add(best)
            return Action(self.color, ActionType.OFFER_TRADE, best)

    Trading.__name__ = "Trading" + base_cls.__name__ + ("" if persona == "default" else persona.title())
    Trading.__qualname__ = Trading.__name__
    Trading.LABEL = label or ("Trading " + (vars(base_cls).get("LABEL") or base_cls.__name__))
    Trading.__doc__ = f"{base_cls.__name__} plus domestic trading ({persona} persona)."
    return Trading


def trading_builtins():
    """Trading variants of Catanatron's builtin bots: 'T' + key, plus personas."""
    from catanatron.players import (
        AlphaBetaPlayer,
        SameTurnAlphaBetaPlayer,
        ValueFunctionPlayer,
        VictoryPointPlayer,
        WeightedRandomPlayer,
    )

    bots = {
        "TF": with_trading(ValueFunctionPlayer),
        "TAB": with_trading(AlphaBetaPlayer),
        "TSAB": with_trading(SameTurnAlphaBetaPlayer),
        "TW": with_trading(WeightedRandomPlayer),
        "TVP": with_trading(VictoryPointPlayer),
    }
    for name in ("cautious", "friendly", "shark", "impulsive"):
        bots[f"TF_{name.upper()}"] = with_trading(ValueFunctionPlayer, name)
        bots[f"TAB_{name.upper()}"] = with_trading(AlphaBetaPlayer, name)
    return bots
