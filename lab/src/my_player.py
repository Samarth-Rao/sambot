"""SamBot: maximize a learned win probability.

The model (train.py) scores P(seat p wins) = softmax_p(w . f_p) from the
per-player features in sam_features.py. SamBot picks the action with the
highest expected P(me wins):

- chance is averaged, never peeked: dev-card buys over the unseen deck,
  robber steals over the victim's hand;
- in the main phase it searches its own remaining turn (depth-limited) and
  scores leaves "as if I ended the turn here";
- opening settlements are scored together with their best road.
"""

import json
import math
import os
import sys
from collections import Counter
from dataclasses import dataclass

from catanatron.models.enums import (
    DEVELOPMENT_CARDS,
    RESOURCES,
    SETTLEMENT,
    Action,
    ActionPrompt,
    ActionRecord,
    ActionType,
)
from catanatron.models.player import Player
from catanatron.state_functions import get_dev_cards_in_hand, player_key

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:  # catanatron-play --bot loads this file by path
    sys.path.insert(0, HERE)

import sam_features as sf
from beliefs import belief_game, hidden_vp_beliefs
from trading import (
    DISCARD_COST,
    PERSONAS,
    TradeJudge,
    TradeMemory,
    can_pay,
    candidate_offers,
    trade_after,
)


class LinearModel:
    """Per-unit weights over a named subset of sam_features.FEATURE_NAMES."""

    def __init__(self, path):
        with open(path) as fh:
            m = json.load(fh)
        if "w_unit" in m:
            names, w = list(m["w_unit"]), list(m["w_unit"].values())
        else:  # v1 format: standardized weights over a feature prefix
            names = m["features"]
            # Fold standardization in; the offset cancels in the softmax.
            w = [wi / s for wi, s in zip(m["w"], m["std"])]
        idx = [sf.FEATURE_NAMES.index(n) for n in names]
        self.terms = [(i, wi) for i, wi in zip(idx, w) if wi != 0.0]

    def logits(self, feats):
        terms = self.terms
        return [sum(f[i] * w for i, w in terms) for f in feats]


# Strategy "styles": tilts on the learned weights. Each is {feature: (mult, add)}
# applied as w' = w * mult + add (add is per feature unit). The bot still
# evaluates every move on the board in front of it; a style only shifts how
# much it cares about each thing, like a human's preferred plan.
STYLES = {
    # Cities & development ("ore-wheat-sheep", tall)
    "cities": {
        "tprod_ore": (1.6, 0), "tprod_wheat": (1.6, 0), "tprod_sheep": (1.2, 0),
        "tprod_wood": (0.7, 0), "tprod_brick": (0.7, 0),
        "can_city": (2.0, 0), "miss_city": (1.5, 0), "n_cities": (1.0, 0.15),
    },
    # Roads & settlements (wide), longest road
    "expand": {
        "tprod_wood": (1.5, 0), "tprod_brick": (1.5, 0), "road_len": (1.5, 0),
        "road_gap": (1.0, 0.08), "bnodes": (2.0, 0.05), "bnode_best": (1.5, 0),
        "reach1_best": (2.0, 0), "can_settle": (2.0, 0), "can_road": (1.5, 0),
    },
    # Knights / largest army via development cards
    "army": {
        "devs_hidden": (2.0, 0), "knights": (1.0, 0.15), "army_gap": (1.0, 0.15),
        "can_dev": (2.0, 0), "miss_dev": (1.5, 0),
    },
    # Port strategy: 2:1 port on a resource you produce a lot of
    "ports": {"port3": (2.0, 0), "port2_prod": (2.5, 0)},
    # Robber aggression: blocking opponents' production matters more
    "bully": {"robbed": (4.0, 0)},
    # Domestic trading on, and keen (trade params set in SamBot.__init__)
    "trader": {},
    # Folk rule: never trade with anyone on 7+ points (trade params too)
    "noleader": {},
}


class StyledModel:
    """Learned weights tilted by one or more styles, applied in order."""

    def __init__(self, base, styles):
        terms = dict(base.terms)
        for style in styles:
            for name, (mult, add) in STYLES[style].items():
                i = sf.FEATURE_NAMES.index(name)
                terms[i] = terms.get(i, 0.0) * mult + add
        self.terms = [(i, w) for i, w in terms.items() if w != 0.0]

    def logits(self, feats):
        terms = self.terms
        return [sum(f[i] * w for i, w in terms) for f in feats]


class MLPModel:
    """logit_p = w.z_p + v.relu(W z_p + b) + fixed terms (see train_mlp.py)."""

    def __init__(self, path):
        import numpy as np

        self.np = np
        with open(path) as fh:
            m = json.load(fh)
        self.idx = np.array([sf.FEATURE_NAMES.index(n) for n in m["features"]])
        mean, std = np.array(m["mean"]), np.array(m["std"])
        W, b = np.array(m["W"]), np.array(m["b"])
        # Fold standardization into the first layer and the skip weights.
        self.W = W / std[:, None]
        self.b = b - (mean / std) @ W
        self.v = np.array(m["v"])
        self.w = np.array(m["w"]) / std
        self.fixed = [(sf.FEATURE_NAMES.index(k), v) for k, v in m["fixed"].items()]

    def logits(self, feats):
        np = self.np
        F = np.asarray(feats)
        X = F[:, self.idx]
        out = np.maximum(X @ self.W + self.b, 0) @ self.v + X @ self.w
        for i, v in self.fixed:
            out = out + v * F[:, i]
        return out.tolist()


_MODELS = {}


def load_model(path):
    if path not in _MODELS:
        with open(path) as fh:
            kind = json.load(fh).get("type", "linear")
        _MODELS[path] = MLPModel(path) if kind == "mlp" else LinearModel(path)
    return _MODELS[path]


def softmax_at(logits, i):
    m = max(logits)
    exps = [math.exp(x - m) for x in logits]
    return exps[i] / sum(exps)


class SamBot(Player):
    """Maximizes a learned win-probability model with short own-turn search."""

    LABEL = "SamBot"

    @dataclass(frozen=True)
    class Params:
        #: models/<model>.json
        model: str = "current"
        #: own actions searched ahead in the main phase (1 = greedy)
        turn_depth: int = 2
        #: how many first actions get the deeper search
        top_k: int = 6
        #: first-settlement candidates to play the snake draft out for
        setup_lookahead: int = 8
        #: domestic trading: answer offers, confirm, and make offers
        trade: bool = False
        #: most offers per turn
        max_offers: int = 2
        #: strategy tilt, one of STYLES ("" = neutral learned weights)
        style: str = ""
        #: 0 = always the best move; >0 picks moves with P ~ exp(dV / T),
        #: dV in win-probability units (used for difficulty levels)
        temperature: float = 0.0
        #: trading personality, one of trading.PERSONAS (also sets suspicion
        #: of hidden VP cards and fear of discarding on a 7)
        persona: str = "default"
        #: play only on public information: opponents' cards are what a
        #: perfect card counter would know (steals between others are blurred)
        honest: bool = False

    def __init__(self, color, params=None):
        super().__init__(color, params)
        p = self.params
        self.turn_depth = p.turn_depth
        self.top_k = p.top_k
        self.setup_lookahead = p.setup_lookahead
        self._trade_mem = TradeMemory()
        path = p.model if p.model.endswith(".json") else os.path.join(ROOT, "models", p.model + ".json")
        self.model = load_model(path)
        styles = [x for x in p.style.split("+") if x]  # e.g. "cities+noleader"
        unknown = [x for x in styles if x not in STYLES]
        if unknown:
            raise ValueError(f"unknown style(s) {unknown}; known: {sorted(STYLES)}")
        self.trade = p.trade or "trader" in styles or "noleader" in styles
        self.persona = PERSONAS[p.persona]
        if "trader" in styles:
            self.max_offers = 4
        elif p.persona != "default":
            self.max_offers = self.persona.max_offers
        else:
            self.max_offers = p.max_offers
        self.trade_cap_vp = 7 if "noleader" in styles else None
        self._dexp = sf.FEATURE_NAMES.index("discard_exp")
        self._discard_cost = DISCARD_COST * self.persona.discard_fear
        self._beliefs = None
        self._judge = None
        if any(STYLES[x] for x in styles):
            self.model = StyledModel(self.model, [x for x in styles if STYLES[x]])
        import random as _random

        self._rng = _random.Random()

    # ---------- evaluation
    def value(self, game, as_if_ended=True, color=None):
        """P(color wins), default me. Hidden info is estimated from color's view."""
        color = color or self.color
        state = game.state
        winner = game.winning_color()
        if winner is not None:
            return 1.0 if winner == color else 0.0
        idx = state.colors.index(color)
        current = (idx + 1) % len(state.colors) if as_if_ended else None
        hidden = self._beliefs if color == self.color else None
        feats = sf.all_player_features(game, color, current, hidden)
        logits = self.model.logits(feats)
        c, d = self._discard_cost, self._dexp
        logits = [lg - c * f[d] for lg, f in zip(logits, feats)]
        return softmax_at(logits, idx)

    # ---------- chance
    def outcomes(self, game, action):
        """[(game_after, proba)] without peeking at hidden information."""
        t = action.action_type
        if t == ActionType.BUY_DEVELOPMENT_CARD:
            unseen = Counter(game.state.development_listdeck)
            for color in game.state.colors:
                if color == self.color:
                    continue
                for card in DEVELOPMENT_CARDS:
                    unseen[card] += get_dev_cards_in_hand(game.state, color, card)
            total = sum(unseen.values())
            res = []
            for card, n in unseen.items():
                if n == 0:
                    continue
                g = game.copy()
                try:
                    g.execute(Action(action.color, t, card), validate_action=False)
                except Exception:
                    continue
                res.append((g, n / total))
            return _renorm(res)
        if t == ActionType.MOVE_ROBBER:
            _coord, victim = action.value
            if victim is not None:
                key = player_key(game.state, victim)
                hand = {r: game.state.player_state[f"{key}_{r}_IN_HAND"] for r in RESOURCES}
                total = sum(hand.values())
                if total > 0:
                    res = []
                    for r, n in hand.items():
                        if n == 0:
                            continue
                        g = game.copy()
                        g.execute(
                            action,
                            validate_action=False,
                            action_record=ActionRecord(action=action, result=r),
                        )
                        res.append((g, n / total))
                    return res
        if t == ActionType.ROLL:
            raise RuntimeError("ROLL is handled separately")
        g = game.copy()
        g.execute(action, validate_action=False)
        return [(g, 1.0)]

    def expected(self, game, action, depth):
        """E[value] of taking `action`, then up to `depth` more of my actions."""
        total = 0.0
        for g, p in self.outcomes(game, action):
            total += p * self.search(g, depth)
        return total

    def search(self, game, depth):
        """Best value reachable from here while it is still my decision."""
        state = game.state
        if (
            depth <= 0
            or game.winning_color() is not None
            or state.current_color() != self.color
            or state.is_initial_build_phase
        ):
            return self.value(game)
        actions = game.playable_actions
        if state.current_prompt == ActionPrompt.PLAY_TURN and not state.is_road_building:
            # Stopping is always an option once rolled ("as if ended").
            if any(a.action_type == ActionType.ROLL for a in actions):
                return self.value(game)  # don't search through the dice
            best = self.value(game)
            for a in actions:
                if a.action_type == ActionType.END_TURN:
                    continue
                best = max(best, self.expected(game, a, depth - 1))
            return best
        # Forced sub-decisions (robber, free roads, discards): pick the best.
        return max(self.expected(game, a, depth - 1) for a in actions)

    # ---------- decisions
    def decide(self, game, playable_actions):
        if len(playable_actions) == 1:
            return playable_actions[0]
        # What I believe about hidden VP cards, from public info only.
        self._beliefs = hidden_vp_beliefs(game, self.color, self.persona.suspicion)
        if self.params.honest and not game.state.is_initial_build_phase:
            game = belief_game(game, self.color)
        state = game.state

        if state.is_initial_build_phase:
            return self.decide_setup(game, playable_actions)

        if state.current_prompt == ActionPrompt.PLAY_TURN and not state.is_road_building:
            return self.decide_turn(game, playable_actions)

        if self.trade and state.current_prompt == ActionPrompt.DECIDE_TRADE:
            return self.answer_trade(game, playable_actions)
        if self.trade and state.current_prompt == ActionPrompt.DECIDE_ACCEPTEES:
            return self.choose_acceptee(game, playable_actions)

        # Robber, discards, free roads, trade responses: chance averaged.
        # Free roads look through to the second road; the rest score directly
        # (searching my whole turn after every robber outcome is ~10x the cost).
        depth = 1 if state.is_road_building else 0
        return self._choose([(self.expected(game, a, depth), a) for a in playable_actions])[1]

    def decide_setup(self, game, actions):
        if actions[0].action_type != ActionType.BUILD_SETTLEMENT:
            return max(actions, key=lambda a: self._after(game, a))

        # Settlement: score each spot with its best road.
        scored = []
        for a in actions:
            g, v = self._settle_with_road(game, a, self.color)
            scored.append((v, a, g))
        scored.sort(key=lambda t: -t[0])
        first_pick = len(game.state.buildings_by_color[self.color][SETTLEMENT]) == 0
        if self.params.temperature > 0:
            return self._choose([(v, a) for v, a, _g in scored])[1]
        if not first_pick or self.setup_lookahead <= 0:
            return scored[0][1]

        # First settlement: play out the snake draft up to my second pick,
        # with opponents choosing by the same model from their own view.
        best, best_v = scored[0][1], -1.0
        for _v, a, g in scored[: self.setup_lookahead]:
            g = g.copy()
            while g.state.is_initial_build_phase and g.state.current_color() != self.color:
                color = g.state.current_color()
                opts = g.playable_actions
                if opts[0].action_type == ActionType.BUILD_SETTLEMENT:
                    choice = max(opts, key=lambda o: self._after(g, o, color))
                else:
                    choice = max(opts, key=lambda o: self._after(g, o, color))
                g.execute(choice, validate_action=False)
            if g.state.is_initial_build_phase and g.state.current_color() == self.color:
                v = max(self._settle_with_road(g, o, self.color)[1] for o in g.playable_actions)
            else:
                v = self.value(g, as_if_ended=False)
            if v > best_v:
                best, best_v = a, v
        return best

    def _settle_with_road(self, game, action, color):
        g = game.copy()
        g.execute(action, validate_action=False)
        if g.state.current_color() != color or not g.playable_actions:
            return g, self.value(g, False, color)
        best_g, best_v = None, -1.0
        for r in g.playable_actions:
            g2 = g.copy()
            g2.execute(r, validate_action=False)
            v = self.value(g2, False, color)
            if v > best_v:
                best_g, best_v = g2, v
        return best_g, best_v

    def _after(self, game, action, color=None):
        g = game.copy()
        g.execute(action, validate_action=False)
        return self.value(g, as_if_ended=False, color=color)

    def decide_turn(self, game, actions):
        has_roll = any(a.action_type == ActionType.ROLL for a in actions)
        if has_roll:
            # Before rolling: only dev cards compete with rolling. Play one
            # now only if it beats holding it (score both "as if ended").
            stay = self.value(game)
            best, best_v = None, stay
            for a in actions:
                if a.action_type == ActionType.ROLL:
                    continue
                v = self.expected(game, a, 2)
                if v > best_v + 1e-4:
                    best, best_v = a, v
            if best is not None:
                return best
            return next(a for a in actions if a.action_type == ActionType.ROLL)

        # After rolling: depth-1 for everything, deeper for the top few.
        end = next(a for a in actions if a.action_type == ActionType.END_TURN)
        scored = [(self.value(game), end)]
        others = [a for a in actions if a.action_type != ActionType.END_TURN]
        first = [(self.expected(game, a, 0), a) for a in others]
        first.sort(key=lambda t: -t[0])
        for v, a in first[: self.top_k]:
            if self.turn_depth > 1:
                v = max(v, self.expected(game, a, self.turn_depth - 1))
            scored.append((v, a))
        scored.extend(first[self.top_k:])
        best_v, best_a = self._choose(scored)

        if self.trade:
            offer = self.best_offer(game, best_v)
            if offer is not None:
                return offer
        return best_a

    def _choose(self, scored):
        """(value, action) with the best value, or a soft pick if temperature > 0."""
        best = max(scored, key=lambda t: t[0])
        T = self.params.temperature
        if T <= 0 or len(scored) == 1:
            return best
        weights = [math.exp((v - best[0]) / T) for v, _a in scored]
        r = self._rng.random() * sum(weights)
        for w, item in zip(weights, scored):
            r -= w
            if r <= 0:
                return item
        return best

    # ---------- domestic trading
    @property
    def judge(self):
        if self._judge is None:
            self._judge = TradeJudge(self.persona, self.model)
            self._partner_judge = TradeJudge(PERSONAS["default"], self.model)
        return self._judge

    def _refuses_partner(self, game, partner):
        return self.trade_cap_vp is not None and _visible_vp(game, partner) >= self.trade_cap_vp

    def answer_trade(self, game, actions):
        accept = next((a for a in actions if a.action_type == ActionType.ACCEPT_TRADE), None)
        reject = next(a for a in actions if a.action_type == ActionType.REJECT_TRADE)
        if accept is None:
            return reject
        trade = game.state.current_trade
        offerer = game.state.colors[trade[10]]
        if self._refuses_partner(game, offerer):
            return reject
        return accept if self.judge.accepts(game, self.color, offerer, trade[:10]) else reject

    def _persona_adjust(self, game, partner, after):
        """Persona terms of a trade beyond raw win probability, or None = refuse."""
        u = self.judge.utility(game, self.color, partner, after, self._beliefs)
        if u is None:
            return None
        raw = self.value(after, as_if_ended=False) - self.value(game, as_if_ended=False)
        return u - raw

    def choose_acceptee(self, game, actions):
        """Confirm with the acceptee whose trade (then my best follow-up) is worth most."""
        cancel = next(a for a in actions if a.action_type == ActionType.CANCEL_TRADE)
        g = game.copy()
        g.execute(cancel, validate_action=False)
        best, best_v = cancel, self.search(g, self.turn_depth - 1) + self.judge.persona.margin
        for a in actions:
            if a.action_type != ActionType.CONFIRM_TRADE:
                continue
            partner = a.value[10]
            if self._refuses_partner(game, partner):
                continue
            adj = self._persona_adjust(game, partner, trade_after(game, self.color, partner, a.value[:10]))
            if adj is None:
                continue
            g = game.copy()
            g.execute(a, validate_action=False)
            v = self.search(g, self.turn_depth - 1) + adj
            if v > best_v:
                best, best_v = a, v
        return best

    def best_offer(self, game, best_without):
        """An OFFER_TRADE that beats my best non-trading line, or None.

        A partner is predicted to accept if a default-persona judge in their
        seat would. The offer is worth trade + my best follow-up, plus my
        persona's terms (leader aversion, needs now, discard fear).
        """
        mem = self._trade_mem
        mem.reset_if_new_turn(game)
        if len(mem.made) >= self.max_offers:
            return None
        me = self.color
        j = self.judge
        pj = self._partner_judge
        hand = [game.state.player_state[f"{player_key(game.state, me)}_{r}_IN_HAND"] for r in RESOURCES]
        others = [c for c in game.state.colors if c != me]
        screened = []
        for v10 in candidate_offers(hand):
            if v10 in mem.made:
                continue
            best = None
            for partner in others:
                if not can_pay(game, partner, v10[5:10]) or self._refuses_partner(game, partner):
                    continue
                if not pj.accepts(game, partner, me, v10):
                    continue  # predicted to refuse
                g = trade_after(game, me, partner, v10)
                u = j.utility(game, me, partner, g, self._beliefs)
                if u is not None and u > j.persona.margin and (best is None or u > best[0]):
                    best = (u, g, partner)
            if best is not None:
                screened.append((best[0], v10, best[1], best[2]))
        screened.sort(key=lambda t: -t[0])
        pick, pick_v = None, best_without + j.persona.margin
        for _u, v10, g, partner in screened[:3]:
            adj = self._persona_adjust(game, partner, g) or 0.0
            v = self.search(g, self.turn_depth - 1) + adj  # trade, then my best follow-up
            if v > pick_v:
                pick, pick_v = v10, v
        if pick is None:
            return None
        mem.made.add(pick)
        return Action(me, ActionType.OFFER_TRADE, pick)

def _visible_vp(game, color):
    return game.state.player_state[f"{player_key(game.state, color)}_VICTORY_POINTS"]


def _renorm(res):
    total = sum(p for _, p in res)
    return [(g, p / total) for g, p in res] if total > 0 else res


# Keys usable in bench.py / datagen.py. Variants via params, e.g.
#   SAM:turn_depth=1   SAM:setup_lookahead=8   SAM:model=v2
BOTS = {
    "SAM": SamBot,
}

# Strength levels 1..10 (calibrated by difficulty.py from arena ratings):
# SamBot with trading, move choice softened to hit evenly spaced Elo targets.
# Until calibrated, a rough log-spaced temperature guess is used.
_GUESS = [1.0, 0.5, 0.25, 0.12, 0.06, 0.03, 0.015, 0.007, 0.003, 0.0]


def _level_bot(level):
    temp = _GUESS[level - 1]
    path = os.path.join(ROOT, "models", "difficulty.json")
    if os.path.exists(path):
        with open(path) as fh:
            temp = json.load(fh)["levels"][level - 1]["temperature"]

    @dataclass(frozen=True)
    class Params(SamBot.Params):
        trade: bool = True
        temperature: float = temp

    return type(f"SamBotL{level}", (SamBot,), {"Params": Params, "LABEL": f"SamBot level {level}"})


for _level in range(1, 11):
    BOTS[f"SAM_L{_level}"] = _level_bot(_level)
