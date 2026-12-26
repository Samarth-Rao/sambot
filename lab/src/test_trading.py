"""The trade judge's human-like quirks, as tests.

    vendor/catanatron/venv/bin/python -m pytest lab/src/test_trading.py -q
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bench  # noqa: E402
from catanatron.game import Game  # noqa: E402
from catanatron.models.enums import RESOURCES  # noqa: E402
from catanatron.registry import REGISTRY  # noqa: E402
from catanatron.state_functions import player_key  # noqa: E402

from beliefs import believed_hands, hidden_vp_beliefs  # noqa: E402
from trading import PERSONAS, TradeJudge, trade_after  # noqa: E402

R = {r: i for i, r in enumerate(RESOURCES)}
SEEDS = range(12)


def midgame(seed, turns=24):
    bench._setup_registry()
    g = Game([REGISTRY.build("F", c) for c in bench.COLORS], seed=seed)
    while g.state.num_turns < turns and g.winning_color() is None:
        g.execute(g.state.current_player().decide(g, g.playable_actions))
    return g


def put(g, color, field, value):
    g.state.player_state[f"{player_key(g.state, color)}_{field}"] = value


def get(g, color, field):
    return g.state.player_state[f"{player_key(g.state, color)}_{field}"]


def mean_utility(persona, tweak, offer):
    """Average utility to seat 1 of `offer` from seat 0, after tweak(g, offerer, me)."""
    j = TradeJudge(PERSONAS[persona])
    us = []
    for seed in SEEDS:
        g = midgame(seed)
        off, me = g.state.colors[0], g.state.colors[1]
        put(g, off, "ORE_IN_HAND", 2)
        put(g, me, "WOOD_IN_HAND", 2)
        tweak(g, off, me)
        u = j.utility(g, me, off, trade_after(g, off, me, offer))
        us.append(-1.0 if u is None else u)
    return sum(us) / len(us)


ORE_FOR_WOOD = tuple(1 if i == R["ORE"] else 0 for i in range(5)) + tuple(
    1 if i == R["WOOD"] else 0 for i in range(5)
)


def none(g, off, me):
    pass


def offerer_leads(g, off, me):
    for f in ("VICTORY_POINTS", "ACTUAL_VICTORY_POINTS"):
        put(g, off, f, get(g, off, f) + 3)


def offerer_hoards_devs(g, off, me):
    put(g, off, "KNIGHT_IN_HAND", 3)


@pytest.mark.parametrize("persona", ["friendly", "default", "cautious"])
def test_less_willing_to_help_the_leader(persona):
    assert mean_utility(persona, offerer_leads, ORE_FOR_WOOD) < mean_utility(persona, none, ORE_FOR_WOOD)


@pytest.mark.parametrize("persona", ["default", "cautious"])
def test_unplayed_dev_cards_look_like_hidden_points(persona):
    assert mean_utility(persona, offerer_hoards_devs, ORE_FOR_WOOD) < mean_utility(persona, none, ORE_FOR_WOOD)


def test_cautious_minds_the_leader_more_than_friendly():
    drop = {
        p: mean_utility(p, none, ORE_FOR_WOOD) - mean_utility(p, offerer_leads, ORE_FOR_WOOD)
        for p in ("friendly", "cautious")
    }
    assert drop["cautious"] > drop["friendly"]


def test_pays_to_get_under_eight_cards_before_a_seven():
    """1 ore for 2 of my sheep is worth more when it takes my hand from 8 to 7."""
    offer = [0] * 10
    offer[R["ORE"]] = 1
    offer[5 + R["SHEEP"]] = 2
    offer = tuple(offer)

    def hand(sheep):
        def tweak(g, off, me):
            for r in RESOURCES:
                put(g, me, f"{r}_IN_HAND", 0)
            put(g, me, "SHEEP_IN_HAND", sheep)
            for r in ("WOOD", "BRICK", "WHEAT"):
                put(g, me, f"{r}_IN_HAND", 1)

        return tweak

    six, eight = mean_utility("default", hand(3), offer), mean_utility("default", hand(5), offer)
    assert eight > six


def test_refuses_anyone_about_to_win():
    def near_win(g, off, me):
        for f in ("VICTORY_POINTS", "ACTUAL_VICTORY_POINTS"):
            put(g, off, f, 9)

    assert mean_utility("default", near_win, ORE_FOR_WOOD) == -1.0


def test_hidden_vp_belief_uses_only_public_counts():
    g = midgame(3, turns=40)
    me = g.state.colors[0]
    b = hidden_vp_beliefs(g, me)
    for c, v in b.items():
        n = sum(get(g, c, f"{d}_IN_HAND") for d in ("KNIGHT", "YEAR_OF_PLENTY", "MONOPOLY", "ROAD_BUILDING", "VICTORY_POINT"))
        assert 0.0 <= v <= n


def test_believed_hands_keep_public_totals():
    g = midgame(5, turns=60)
    me = g.state.colors[0]
    for c, h in believed_hands(g, me).items():
        total = sum(get(g, c, f"{r}_IN_HAND") for r in RESOURCES)
        assert abs(sum(h) - total) < 1e-9
        assert min(h) >= 0
