"""Per-player features for the win-probability model.

Every player gets the same feature vector (computed from their own point of
view), and the model scores P(player wins) = softmax over players of w . f.
So features only need to describe one player's position; comparing players
is the softmax's job.

Hidden information: for the player we decide for ("me") we use true VPs.
For everyone else we use visible VPs plus an estimate of hidden VP cards,
so the bot never reads opponents' dev cards. Opponents' resource hands are
treated as known, as all built-in Catanatron bots do (card-counting gets
close in a real game).
"""

from catanatron.models.enums import (
    RESOURCES,
    SETTLEMENT,
    CITY,
    ROAD,
    VICTORY_POINT,
    DEVELOPMENT_CARDS,
)
from catanatron.models.map import number_probability
from catanatron.models.board import STATIC_GRAPH

WOOD, BRICK, SHEEP, WHEAT, ORE = RESOURCES

FEATURE_NAMES = [
    "vp",
    "prod_wood",
    "prod_brick",
    "prod_sheep",
    "prod_wheat",
    "prod_ore",
    "prod_div",
    "robbed",
    "port3",
    "port2_prod",
    "hand_n",
    "hand_over7",
    "can_city",
    "can_settle",
    "can_dev",
    "can_road",
    "hand_wood",
    "hand_brick",
    "hand_sheep",
    "hand_wheat",
    "hand_ore",
    "n_cities",
    "settle_left0",
    "bnodes",
    "bnode_best",
    "reach1_best",
    "reach2_best",
    "reach_n",
    "road_len",
    "road_gap",
    "knights",
    "army_gap",
    "devs_hidden",
    "turn_rel1",
    "turn_rel2",
    "turn_rel3",
    "prod_x_vp",
    # v2 additions
    "tprod_wood",
    "tprod_brick",
    "tprod_sheep",
    "tprod_wheat",
    "tprod_ore",
    "miss_city",
    "miss_settle",
    "miss_dev",
    "tprod_x_vp",
]
# Base features are what datagen stores. Derived features are functions of
# base columns only, so old data can be retrained with them (train.py calls
# derive_np; inference appends them in all_player_features).
N_BASE = len(FEATURE_NAMES)
# discard_exp: expected cards lost to a 7 before this player can next spend:
#   P(a 7 in the k rolls up to and including their own) * half their hand,
#   k = 1 + seats until their turn. Not learned (the data confounds holding
#   cards with being rich); given a fixed cost per expected card lost.
DERIVED_NAMES = ["vp_ge7", "vp_ge8", "vp_ge9", "discard_exp"]
FEATURE_NAMES = FEATURE_NAMES + DERIVED_NAMES
N_FEATURES = len(FEATURE_NAMES)
_VP = FEATURE_NAMES.index("vp")
_HAND = FEATURE_NAMES.index("hand_n")
_REL = [FEATURE_NAMES.index(f"turn_rel{i}") for i in (1, 2, 3)]
_P7 = [1 - (5 / 6) ** k for k in range(1, 6)]


def _discard_exp(hand_n, r1, r2, r3):
    if hand_n <= 7:
        return 0.0
    k = 1 + int(r1 + 2 * r2 + 3 * r3)
    return (hand_n // 2) * _P7[k - 1]


def derive(row):
    vp = row[_VP]
    row.extend(
        (
            1.0 if vp >= 7 else 0.0,
            1.0 if vp >= 8 else 0.0,
            1.0 if vp >= 9 else 0.0,
            _discard_exp(row[_HAND], row[_REL[0]], row[_REL[1]], row[_REL[2]]),
        )
    )
    return row


def derive_np(X):
    """X [..., N_BASE] -> [..., N_FEATURES]"""
    import numpy as np

    vp = X[..., _VP]
    hand = X[..., _HAND]
    k = 1 + X[..., _REL[0]] + 2 * X[..., _REL[1]] + 3 * X[..., _REL[2]]
    p7 = 1 - (5 / 6) ** k
    dexp = np.where(hand > 7, np.floor(hand / 2) * p7, 0.0)
    extra = np.stack([vp >= 7, vp >= 8, vp >= 9, dexp], axis=-1).astype(X.dtype)
    return np.concatenate([X[..., :N_BASE], extra], axis=-1)

# Pass as `me` to use true VPs for every player (training data only).
ALL = object()

# Fraction of the development deck that is VP cards (5 of 25).
P_VP_CARD = 5 / 25


def node_value(catan_map, node_id, robber_tile=None):
    """Expected cards per roll from a node (sum over adjacent tiles)."""
    total = 0.0
    for tile in catan_map.adjacent_tiles[node_id]:
        if tile.resource is not None and tile is not robber_tile:
            total += number_probability(tile.number)
    return total


def _frontier(board, color):
    """Nodes on color's road network (where it can extend from)."""
    nodes = set()
    for component in board.connected_components[color]:
        nodes.update(component)
    return nodes


def expansion(board, color, enemy_nodes, enemy_roads):
    """Settlement spots reachable with 0, 1 and 2 more roads.

    Returns (n_buildable_now, best_now, best_1, best_2, n_reach_le2).
    """
    catan_map = board.map
    buildable = board.board_buildable_ids
    zero = _frontier(board, color)
    seen = set(zero)
    best = [0.0, 0.0, 0.0]
    n_now = 0
    n_reach = 0
    for n in zero:
        if n in buildable:
            v = node_value(catan_map, n)
            n_now += 1
            n_reach += 1
            if v > best[0]:
                best[0] = v
    layer = [n for n in zero if n not in enemy_nodes]
    for level in (1, 2):
        nxt = []
        for n in layer:
            for nb in STATIC_GRAPH.neighbors(n):
                if nb in seen:
                    continue
                edge = (n, nb) if n < nb else (nb, n)
                if edge in enemy_roads or nb not in catan_map.land_nodes:
                    continue
                seen.add(nb)
                if nb in enemy_nodes:
                    continue
                nxt.append(nb)
                if nb in buildable:
                    v = node_value(catan_map, nb)
                    n_reach += 1
                    if v > best[level]:
                        best[level] = v
        layer = nxt
    return n_now, best[0], best[1], best[2], n_reach


def all_player_features(game, me, current=None, hidden_vp=None):
    """Feature vectors for every seat, in state.colors order.

    `me` gets true VPs; others get visible + expected hidden VPs.
    `current` overrides whose turn it is (seat index): the model is trained
    on states right after END_TURN, so to score "if I stopped here" we pass
    the seat after mine.
    """
    state = game.state
    board = state.board
    catan_map = board.map
    ps = state.player_state
    colors = state.colors
    n_players = len(colors)
    robber_tile = catan_map.land_tiles.get(board.robber_coordinate)

    enemy_nodes_by_color = {}
    owner_nodes = {c: [] for c in colors}
    for node_id, (c, _kind) in board.buildings.items():
        owner_nodes[c].append(node_id)
    for c in colors:
        enemy_nodes_by_color[c] = frozenset(
            n for oc, nodes in owner_nodes.items() if oc != c for n in nodes
        )
    roads_by_color = {c: set() for c in colors}
    for edge, c in board.roads.items():
        roads_by_color[c].add(edge)

    road_lens = [ps[f"P{i}_LONGEST_ROAD_LENGTH"] for i in range(n_players)]
    knights = [ps[f"P{i}_PLAYED_KNIGHT"] for i in range(n_players)]
    if current is None:
        current = state.current_player_index

    feats = []
    for i, color in enumerate(colors):
        k = f"P{i}_"
        # --- VPs
        n_dev_hidden = 0
        for card in DEVELOPMENT_CARDS:
            n_dev_hidden += ps[k + f"{card}_IN_HAND"]
        if me is ALL or color == me:
            vp = ps[k + "ACTUAL_VICTORY_POINTS"]
        elif hidden_vp is not None and color in hidden_vp:
            vp = ps[k + "VICTORY_POINTS"] + hidden_vp[color]
        else:
            vp = ps[k + "VICTORY_POINTS"] + n_dev_hidden * P_VP_CARD

        # --- production (robber-aware) and total (ignoring the robber)
        prod = {r: 0.0 for r in RESOURCES}
        tprod = {r: 0.0 for r in RESOURCES}
        robbed = 0.0
        settlements = state.buildings_by_color[color][SETTLEMENT]
        cities = state.buildings_by_color[color][CITY]
        for mult, nodes in ((1, settlements), (2, cities)):
            for node_id in nodes:
                for tile in catan_map.adjacent_tiles[node_id]:
                    if tile.resource is None:
                        continue
                    p = number_probability(tile.number) * mult
                    tprod[tile.resource] += p
                    if tile is robber_tile:
                        robbed += p
                    else:
                        prod[tile.resource] += p
        prod_total = sum(prod.values())
        diversity = sum(1 for r in RESOURCES if prod[r] > 0)

        # --- ports
        ports = board.get_player_port_resources(color)
        port3 = 1.0 if None in ports else 0.0
        port2_prod = sum(prod[r] for r in ports if r is not None)

        # --- hand
        h = {r: ps[k + f"{r}_IN_HAND"] for r in RESOURCES}
        hand_n = sum(h.values())
        can_city = 1.0 if h[WHEAT] >= 2 and h[ORE] >= 3 else 0.0
        can_settle = (
            1.0 if h[WOOD] >= 1 and h[BRICK] >= 1 and h[SHEEP] >= 1 and h[WHEAT] >= 1 else 0.0
        )
        can_dev = 1.0 if h[SHEEP] >= 1 and h[WHEAT] >= 1 and h[ORE] >= 1 else 0.0
        can_road = 1.0 if h[WOOD] >= 1 and h[BRICK] >= 1 else 0.0

        # --- expansion
        n_now, best_now, best1, best2, n_reach = expansion(
            board, color, enemy_nodes_by_color[color], _enemy_roads(roads_by_color, color)
        )

        # --- road / army races
        others_road = max((road_lens[j] for j in range(n_players) if j != i), default=0)
        others_army = max((knights[j] for j in range(n_players) if j != i), default=0)

        rel = (i - current) % n_players
        feats.append(
            [
                vp,
                prod[WOOD],
                prod[BRICK],
                prod[SHEEP],
                prod[WHEAT],
                prod[ORE],
                diversity,
                robbed,
                port3,
                port2_prod,
                hand_n,
                max(0, hand_n - 7),
                can_city,
                can_settle,
                can_dev,
                can_road,
                min(h[WOOD], 4),
                min(h[BRICK], 4),
                min(h[SHEEP], 4),
                min(h[WHEAT], 4),
                min(h[ORE], 4),
                len(cities),
                1.0 if ps[k + "SETTLEMENTS_AVAILABLE"] == 0 else 0.0,
                min(n_now, 4),
                best_now,
                best1,
                best2,
                min(n_reach, 10),
                road_lens[i],
                max(-5, min(5, road_lens[i] - others_road)),
                knights[i],
                max(-3, min(3, knights[i] - others_army)),
                n_dev_hidden,
                1.0 if rel == 1 else 0.0,
                1.0 if rel == 2 else 0.0,
                1.0 if rel == 3 else 0.0,
                prod_total * vp,
                tprod[WOOD],
                tprod[BRICK],
                tprod[SHEEP],
                tprod[WHEAT],
                tprod[ORE],
                max(0, 2 - h[WHEAT]) + max(0, 3 - h[ORE]),
                sum(max(0, 1 - h[r]) for r in (WOOD, BRICK, SHEEP, WHEAT)),
                sum(max(0, 1 - h[r]) for r in (SHEEP, WHEAT, ORE)),
                sum(tprod.values()) * vp,
            ]
        )
    for row in feats:
        derive(row)
    return feats



def _enemy_roads(roads_by_color, color):
    out = set()
    for c, edges in roads_by_color.items():
        if c != color:
            out |= edges
    return out
