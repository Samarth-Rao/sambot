"""What a player can infer about hidden VP cards from public information.

Uses only what a careful human at the table knows: how many dev cards each
opponent holds (public count), how many dev cards are left in the deck, the
VP cards in my own hand, and the public log of who bought and who played dev
cards and when. It never reads which card anyone drew.

Base rate (card counting): unseen VP cards / unseen dev cards.
Holding signal: knights and progress cards tend to get played, VP cards never
are, so every turn an opponent ends holding dev cards without playing one
shifts the odds that what they hold is a VP card.
"""

from catanatron.models.enums import DEVELOPMENT_CARDS, RESOURCES, ActionType
from catanatron.state_functions import player_key

PLAY_TYPES = {
    ActionType.PLAY_KNIGHT_CARD,
    ActionType.PLAY_YEAR_OF_PLENTY,
    ActionType.PLAY_MONOPOLY,
    ActionType.PLAY_ROAD_BUILDING,
}
TOTAL_VP_CARDS = 5
RES_INDEX = {r: i for i, r in enumerate(RESOURCES)}
#: chance a non-VP dev card survives one of its owner's turns unplayed
KEEP_RATE = 0.7
MAX_IDLE = 6


def dev_count(state, color):
    k = player_key(state, color)
    return sum(state.player_state[f"{k}_{c}_IN_HAND"] for c in DEVELOPMENT_CARDS)


def idle_turns(state):
    """{color: turns ended holding dev cards without playing one, since their last play}."""
    held = {c: 0 for c in state.colors}
    played_this_turn = {c: False for c in state.colors}
    idle = {c: 0 for c in state.colors}
    for rec in state.action_records:
        a = rec.action
        t = a.action_type
        if t == ActionType.BUY_DEVELOPMENT_CARD:
            held[a.color] += 1
        elif t in PLAY_TYPES:
            held[a.color] = max(0, held[a.color] - 1)
            played_this_turn[a.color] = True
            idle[a.color] = 0
        elif t == ActionType.END_TURN:
            if held[a.color] > 0 and not played_this_turn[a.color]:
                idle[a.color] = min(MAX_IDLE, idle[a.color] + 1)
            played_this_turn[a.color] = False
    return idle


def hidden_vp_beliefs(game, viewer, suspicion=1.0):
    """{opponent color: expected number of VP cards in their hand}, from viewer's seat."""
    state = game.state
    vk = player_key(state, viewer)
    unseen_vp = max(0, TOTAL_VP_CARDS - state.player_state[f"{vk}_VICTORY_POINT_IN_HAND"])
    opp = {c: dev_count(state, c) for c in state.colors if c != viewer}
    unseen_total = len(state.development_listdeck) + sum(opp.values())
    if unseen_total == 0 or unseen_vp == 0:
        return {c: 0.0 for c in opp}
    base = min(0.999, unseen_vp / unseen_total)
    idle = idle_turns(state)
    out = {}
    for c, n in opp.items():
        if n == 0:
            out[c] = 0.0
            continue
        odds = base / (1 - base) * (1 / KEEP_RATE) ** idle[c]
        p = odds / (1 + odds)
        out[c] = min(float(n), n * p * suspicion)
    return out


# ---------- resource hands (card counting)
def _production_mix(state, color):
    """Share of each resource in color's production (prior for a hidden card)."""
    from catanatron.models.enums import CITY, SETTLEMENT
    from catanatron.state_functions import get_player_buildings

    m = state.board.map
    prod = [0.2] * 5  # small floor: anything is possible
    for kind, mult in ((SETTLEMENT, 1), (CITY, 2)):
        for node in get_player_buildings(state, color, kind):
            for res, p in m.node_production[node].items():
                prod[RES_INDEX[res]] += mult * p * 36
    s = sum(prod)
    return [x / s for x in prod]


def believed_hands(game, viewer):
    """{opponent: [wood, brick, sheep, wheat, ore] expected counts} as a perfect
    card counter in viewer's seat would know them.

    Everything in Catanatron's log is public except which card is taken by a
    robber steal between two other players. Each such steal is undone from
    the true hands and replaced by an unknown card, estimated from the
    victim's production mix. Totals (public hand sizes) are kept exact.
    """
    state = game.state
    hands = {}
    for c in state.colors:
        if c == viewer:
            continue
        k = player_key(state, c)
        hands[c] = [float(state.player_state[f"{k}_{r}_IN_HAND"]) for r in RESOURCES]
    mixes = {}
    for rec in state.action_records:
        a = rec.action
        if a.action_type != ActionType.MOVE_ROBBER or rec.result is None:
            continue
        thief, victim = a.color, a.value[1]
        if viewer in (thief, victim):
            continue  # I saw this card
        i = RES_INDEX[rec.result]
        if victim not in mixes:
            mixes[victim] = _production_mix(state, victim)
        d = mixes[victim]
        if thief in hands:
            hands[thief][i] -= 1
            hands[thief] = [h + x for h, x in zip(hands[thief], d)]
        if victim in hands:
            hands[victim][i] += 1
            hands[victim] = [h - x for h, x in zip(hands[victim], d)]
    for c, h in hands.items():
        k = player_key(state, c)
        total = sum(state.player_state[f"{k}_{r}_IN_HAND"] for r in RESOURCES)
        h = [max(0.0, x) for x in h]
        s = sum(h)
        hands[c] = [x * total / s for x in h] if s > 0 else [total / 5] * 5
    return hands


def _round_to_total(xs, total):
    """Largest-remainder rounding of xs to integers summing to total."""
    base = [int(x) for x in xs]
    rest = total - sum(base)
    order = sorted(range(len(xs)), key=lambda i: -(xs[i] - base[i]))
    for i in order[: max(0, rest)]:
        base[i] += 1
    return base


def belief_game(game, viewer):
    """A copy of game where opponents hold the hands viewer believes they hold."""
    g = game.copy()
    for c, h in believed_hands(game, viewer).items():
        k = player_key(g.state, c)
        total = sum(g.state.player_state[f"{k}_{r}_IN_HAND"] for r in RESOURCES)
        for r, n in zip(RESOURCES, _round_to_total(h, total)):
            g.state.player_state[f"{k}_{r}_IN_HAND"] = n
    return g
