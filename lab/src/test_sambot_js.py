"""Checks the Catanatron <-> Tradefolk translation behind SAMJS (sambot_js.py).

For positions from real games on every Catanatron map type, the Tradefolk
rules (on the translated board) must give exactly Catanatron's legal
settlement spots, roads, robber tiles, harbor rates and tile production.
Then a few full games must run without a single fallback move.

    vendor/catanatron/venv/bin/python -m pytest lab/src/test_sambot_js.py -q
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import pytest
from catanatron.game import Game
from catanatron.models.enums import RESOURCES
from catanatron.models.map import LandTile, build_map
from catanatron.models.player import Color
from catanatron.players.value import ValueFunctionPlayer
from catanatron.models.actions import _robber_possibilities_without_friendly_robber

import sambot_js
from sambot_js import BRIDGE_PROC, SamJS, _map_message, _state_message

TERRAIN = {"WOOD": "forest", "BRICK": "hills", "SHEEP": "pasture", "WHEAT": "fields", "ORE": "mountains"}
HEX_RES = {"WOOD": "wood", "BRICK": "brick", "SHEEP": "wool", "WHEAT": "grain", "ORE": "stone"}


def _positions(map_type, seed, every=7):
    # every ply during setup, then every few plies
    """(game copy) every few plies of an F self-play game."""
    players = [ValueFunctionPlayer(c) for c in list(Color)]
    game = Game(players, seed=seed, catan_map=build_map(map_type, "random"))
    out, ply = [], 0
    while game.winning_color() is None and game.state.num_turns < 300:
        if game.state.is_initial_build_phase or ply % every == 0:
            out.append(game.copy())
        game.play_tick()
        ply += 1
    return game, out


def _compare(game, color):
    s = game.state
    seat = s.colors.index(color)
    st = _state_message(game, color, True)
    st["prompt"] = "PLAY_TURN"  # any prompt: check() looks at the board only
    st["rolled"] = True
    st["roadBuilding"] = False
    r = BRIDGE_PROC.ask({"type": "check", "id": game.id, "seat": seat, "st": st})
    assert "error" not in r, r.get("error")
    k = f"P{seat}"
    board = s.board
    if s.player_state[f"{k}_SETTLEMENTS_AVAILABLE"] > 0:
        assert sorted(board.buildable_node_ids(color)) == r["settlements"]
    if s.is_initial_build_phase:
        # (Later in the game Tradefolk's setup rule also wants a free edge for the
        # opening road, which only matters once roads are everywhere.)
        assert sorted(board.buildable_node_ids(color, initial_build_phase=True)) == r["setupSettlements"]
    if s.player_state[f"{k}_ROADS_AVAILABLE"] > 0:
        cat = sorted(tuple(sorted(e)) for e in board.buildable_edges(color))
        assert cat == [tuple(e) for e in r["roads"]]
    robber = sorted({tuple(a.value[0]) for a in _robber_possibilities_without_friendly_robber(s, color)})
    assert robber == sorted(tuple(c) for c in r["robber"])
    ports = board.get_player_port_resources(color)
    rates = {res: 4 for res in RESOURCES}
    if None in ports:
        rates = {res: 3 for res in RESOURCES}
    for res in ports:
        if res is not None:
            rates[res] = 2
    assert {HEX_RES[res]: n for res, n in rates.items()} == r["rates"]
    return r


@pytest.mark.parametrize("map_type", ["BASE", "MINI", "TOURNAMENT"])
def test_translation_matches_catanatron_rules(map_type):
    checked = 0
    for seed in range(3):
        final, positions = _positions(map_type, seed)
        r = BRIDGE_PROC.ask(_map_message(final))
        assert r.get("ok"), r
        BRIDGE_PROC.games.add(final.id)
        for g in positions + [final]:
            for color in g.state.colors:
                r = _compare(g, color)
                checked += 1
        # Production of every node: same tiles (terrain, number) around it.
        m = final.state.board.map
        for node, tiles in m.adjacent_tiles.items():
            want = sorted((TERRAIN[t.resource], t.number) for t in tiles if isinstance(t, LandTile) and t.resource)
            got = sorted(tuple(x) for x in r["production"][str(node)])
            assert want == got, (node, want, got)
    assert checked > 50


@pytest.mark.parametrize(
    "map_type,n,kw",
    [("BASE", 4, {}), ("BASE", 2, {}), ("BASE", 3, {"friendly_robber": True}), ("MINI", 4, {}), ("TOURNAMENT", 4, {"vps_to_win": 8})],
)
def test_full_games_no_fallbacks(map_type, n, kw):
    before = SamJS.stats["fallbacks"]
    colors = list(Color)[:n]
    for seed in range(2):
        players = [SamJS(colors[0])] + [ValueFunctionPlayer(c) for c in colors[1:]]
        number_placement = "random" if map_type == "TOURNAMENT" else "official_spiral"
        game = Game(players, seed=seed, catan_map=build_map(map_type, number_placement), **kw)
        game.play()
        assert game.state.num_turns > 10
    assert SamJS.stats["fallbacks"] == before, dict(SamJS.fallbacks)
