"""SamBot (the JavaScript bot in ../shared/sambot) as a Catanatron player.

The bot itself runs in Node (lab/web/catanatron_bridge.mjs), one process
per Python process, kept for the whole run. This class sends it the map once
per game and the state at each decision, and maps its answer back to one of
``playable_actions``. Every decision returns a legal action: if the bridge
fails or answers with something that is not playable, a fallback (Catanatron's
ValueFunctionPlayer choice) is played and counted in ``SamJS.stats``.

Use it like any builtin bot:

    catanatron-play --bot ./lab/src/sambot_js.py --players SAMJS,AB,AB,AB --num 10
    catanatron-play --bot ./lab/src/sambot_js.py --players SAMJS:trade=true,F

    from sambot_js import SamJS
    Game([SamJS(Color.RED), AlphaBetaPlayer(Color.BLUE)]).play()

Keys registered on import (also for bench.py via roster.py):
    SAMJS      max mode (plays only for the win); answers trade offers but
               makes none (the builtins never accept one)
    SAMJS_T    max mode, also makes trade offers (for tables with bots that
               trade, e.g. the lab's TF/TAB or SAM:trade=true)
    SAMJS_HL   human-like SamBot level 10 (default persona), no offers

Information: like AlphaBeta and ValueFunction (which read the whole state),
SamBot is given every player's resource cards (SamBot's ``peekHands``; its own
card counter would approximate them from the log). It gets only the number of
development cards each opponent holds, never their types: hidden victory
points are estimated, as SamBot does in Tradefolk. ``honest=true`` replaces
the true hands with what a perfect card counter knows from Catanatron's public
log (beliefs.py: the card taken in a steal between two others is blurred).
``peek=false`` removes the hands altogether (hand sizes only: weaker).
"""

import atexit
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter
from dataclasses import dataclass

from catanatron.models.enums import (
    CITY,
    DEVELOPMENT_CARDS,
    RESOURCES,
    SETTLEMENT,
    Action,
    ActionPrompt,
    ActionType,
)
from catanatron.models.actions import road_building_possibilities
from catanatron.models.map import LandTile, Port
from catanatron.models.player import Player
from catanatron.state_functions import player_key

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BRIDGE = os.path.join(ROOT, "web", "catanatron_bridge.mjs")
TIMEOUT_S = float(os.environ.get("SAMJS_TIMEOUT", "60"))

PLAYABLE_DEVS = ("KNIGHT", "YEAR_OF_PLENTY", "MONOPOLY", "ROAD_BUILDING")


class BridgeError(RuntimeError):
    pass


class _Bridge:
    """The Node process: one per Python process, started on first use."""

    def __init__(self):
        self.proc = None
        self.lock = threading.Lock()
        self.games = set()

    def start(self):
        node = os.environ.get("SAMJS_NODE") or shutil.which("node")
        if not node:
            raise BridgeError("node not found (set SAMJS_NODE)")
        self.proc = subprocess.Popen(
            [node, BRIDGE],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=None,
            text=True,
            bufsize=1,
        )
        self.games = set()
        r = self._ask({"type": "hello"})
        if not r.get("ok"):
            raise BridgeError(f"bridge hello failed: {r}")

    def _ask(self, msg):
        self.proc.stdin.write(json.dumps(msg, separators=(",", ":")) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise BridgeError("bridge closed its output")
        return json.loads(line)

    def ask(self, msg):
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self.start()
            return self._ask(msg)

    def close(self):
        if self.proc is not None:
            try:
                self.proc.stdin.close()
                self.proc.terminate()
                self.proc.wait(timeout=2)
            except Exception:
                self.proc.kill()
            self.proc = None


BRIDGE_PROC = _Bridge()
atexit.register(BRIDGE_PROC.close)


def _map_message(game):
    tiles = []
    for coord, tile in game.state.board.map.tiles.items():
        t = {"c": list(coord), "nodes": {k.value: v for k, v in tile.nodes.items()}}
        if isinstance(tile, LandTile):
            t.update(t="LAND", res=tile.resource, num=tile.number)
        elif isinstance(tile, Port):
            t.update(t="PORT", res=tile.resource, dir=tile.direction.value)
        else:
            t.update(t="WATER")
        tiles.append(t)
    return {
        "type": "game",
        "id": game.id,
        "tiles": tiles,
        "vps": game.vps_to_win,
        "friendlyRobber": bool(getattr(game.state, "friendly_robber", False)),
        "discardLimit": getattr(game.state, "discard_limit", 7),
        "colors": [c.value for c in game.state.colors],
    }


def _plain(v):
    if hasattr(v, "value") and not isinstance(v, (int, str, float)):
        return v.value  # Color
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v


def _counted_hands(game, color):
    """Opponents' hands as a perfect card counter in color's seat knows them
    (beliefs.py: everything in the log is public except the card taken in a
    steal between two other players)."""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    from beliefs import _round_to_total, believed_hands

    out = {}
    for c, h in believed_hands(game, color).items():
        k = player_key(game.state, c)
        total = sum(game.state.player_state[f"{k}_{r}_IN_HAND"] for r in RESOURCES)
        out[c] = _round_to_total(h, total)
    return out


def _state_message(game, color, peek, honest=False):
    s = game.state
    ps = s.player_state
    me = s.colors.index(color)
    counted = _counted_hands(game, color) if honest and peek else {}
    players = []
    for i, c in enumerate(s.colors):
        k = f"P{i}"
        hand = [ps[f"{k}_{r}_IN_HAND"] for r in RESOURCES]
        players.append(
            {
                "hand": counted.get(c, hand) if (peek or i == me) else None,
                "handCount": sum(hand),
                "devCount": sum(ps[f"{k}_{d}_IN_HAND"] for d in DEVELOPMENT_CARDS),
                "vp": ps[f"{k}_VICTORY_POINTS"],
                "road": bool(ps[f"{k}_HAS_ROAD"]),
                "army": bool(ps[f"{k}_HAS_ARMY"]),
                "roadLen": ps[f"{k}_LONGEST_ROAD_LENGTH"],
                "knights": ps[f"{k}_PLAYED_KNIGHT"],
            }
        )
    k = f"P{me}"
    roads = {}
    for (a, b), c in s.board.roads.items():
        roads[(min(a, b), max(a, b))] = s.colors.index(c)
    my_settlements = s.buildings_by_color[color][SETTLEMENT]
    turn_color = s.colors[s.current_turn_index]
    return {
        "prompt": s.current_prompt.value,
        "turnIdx": s.current_turn_index,
        "turns": s.num_turns,
        "rolled": bool(ps[f"P{s.current_turn_index}_HAS_ROLLED"]),
        "devPlayed": bool(ps[f"{k}_HAS_PLAYED_DEVELOPMENT_CARD_IN_TURN"]),
        "buildings": [[n, s.colors.index(c), bt] for n, (c, bt) in s.board.buildings.items()],
        "roads": [[a, b, p] for (a, b), p in roads.items()],
        "robber": list(s.board.robber_coordinate),
        "bank": list(s.resource_freqdeck),
        "deck": len(s.development_listdeck),
        "players": players,
        "myDev": {d: ps[f"{k}_{d}_IN_HAND"] for d in DEVELOPMENT_CARDS},
        "myDevOld": {
            d: bool(ps[f"{k}_{d}_OWNED_AT_START"])
            # Catanatron only lets you play Road Building with somewhere to put a road
            and (d != "ROAD_BUILDING" or bool(road_building_possibilities(s, color, False)))
            for d in PLAYABLE_DEVS
        },
        "mySettlements": len(my_settlements) + len(s.buildings_by_color[color][CITY]),
        "lastSettlement": my_settlements[-1] if my_settlements else None,
        "roadBuilding": bool(s.is_road_building),
        "freeRoads": s.free_roads_available,
        "trade": list(s.current_trade[:10]) if s.is_resolving_trade else None,
        "offerer": s.current_turn_index,
        "acceptees": list(s.acceptees),
        "turnColor": turn_color.value,
    }


def _key(action_type, value):
    """Comparable form of an action (edges and Year of Plenty unordered)."""
    t = action_type
    if t == "BUILD_ROAD":
        return (t, tuple(sorted(value)))
    if t == "PLAY_YEAR_OF_PLENTY":
        return (t, tuple(sorted(value, key=RESOURCES.index)))
    if t in ("ACCEPT_TRADE", "REJECT_TRADE"):
        return (t,)
    if t == "MOVE_ROBBER":
        return (t, tuple(value[0]), value[1])
    if isinstance(value, list):
        return (t, tuple(value))
    return (t, value)


class SamJS(Player):
    """SamBot, the Tradefolk bot (learned win model + turn search + trading), run in Node."""

    LABEL = "SamBot (JS)"

    @dataclass(frozen=True)
    class Params:
        #: 1 (weakest) .. 10 (strongest)
        level: int = 10
        #: "max" plays only for the win; "" is the human-like bot
        mode: str = "max"
        #: make domestic trade offers (offers from others are always answered).
        #: Off by default: Catanatron's builtin bots never accept a trade, and
        #: stock (unpatched) Catanatron's AlphaBeta crashes when offered one.
        trade: bool = False
        #: see opponents' resource cards, as AB/F do (dev card types never)
        peek: bool = True
        #: with peek: opponents' cards as a perfect card counter knows them
        #: (steals between two other players blurred), not the true hands
        honest: bool = False
        #: SamBot style, e.g. "cities" (human-like mode)
        style: str = ""
        #: SamBot persona (human-like mode)
        persona: str = ""

    #: Per-process counters: decisions, fallbacks by reason, time in the bridge.
    stats = Counter()
    fallbacks = Counter()

    def __init__(self, color, params=None, *args, **kwargs):
        try:
            super().__init__(color, params)
        except TypeError:  # older Catanatron: Player(color, is_bot=True), no params
            super().__init__(color)
        if not isinstance(getattr(self, "params", None), type(self).Params):
            self.params = params if isinstance(params, type(self).Params) else type(self).Params()
        self._fallback_player = None
        self._offers = {}

    def _opts(self):
        p = self.params
        # SamBot always answers offers; `offers` says whether it makes its own.
        o = {"level": p.level, "trade": True, "offers": bool(p.trade), "peek": bool(p.peek)}
        if p.mode:
            o["mode"] = p.mode
        if p.style:
            o["style"] = p.style
        if p.persona:
            o["persona"] = p.persona
        return o

    def before(self, game):
        self._offers = {}

    def after(self, game):
        if game.id in BRIDGE_PROC.games and BRIDGE_PROC.proc is not None:
            try:
                BRIDGE_PROC.ask({"type": "end", "id": game.id})
            except Exception:
                pass
            BRIDGE_PROC.games.discard(game.id)
        out = os.environ.get("SAMJS_STATS")  # a folder: per-process counters, rewritten after each game
        if out:
            try:
                os.makedirs(out, exist_ok=True)
                with open(os.path.join(out, f"{os.getpid()}.json"), "w") as fh:
                    json.dump({"stats": dict(SamJS.stats), "fallbacks": dict(SamJS.fallbacks)}, fh)
            except OSError:
                pass

    def decide(self, game, playable_actions):
        playable_actions = list(playable_actions)
        SamJS.stats["decisions"] += 1
        if len(playable_actions) == 1 and playable_actions[0].action_type != ActionType.END_TURN:
            return playable_actions[0]
        try:
            action, why = self._ask(game, playable_actions)
        except Exception as error:  # a broken bridge costs this decision, not the run
            action, why = None, f"bridge error: {str(error).splitlines()[-1][:120]}"
            if os.environ.get("SAMJS_DEBUG"):
                print(f"[samjs] {error}", file=sys.stderr)
        if action is not None:
            return action
        if len(playable_actions) == 1:
            return playable_actions[0]
        return self._fallback(game, playable_actions, why)

    def _ask(self, game, playable_actions):
        if game.id not in BRIDGE_PROC.games:
            r = BRIDGE_PROC.ask(_map_message(game))
            if not r.get("ok"):
                raise BridgeError(r.get("error", r))
            BRIDGE_PROC.games.add(game.id)
        st = _state_message(game, self.color, self.params.peek, self.params.honest)
        turn = game.state.num_turns
        st["offers"] = self._offers.get(turn, 0) if hasattr(self, "_offers") else 0
        legal = [[a.action_type.value, _plain(a.value)] for a in playable_actions if a.action_type == ActionType.MOVE_ROBBER]
        msg = {"type": "decide", "id": game.id, "seat": game.state.colors.index(self.color), "opts": self._opts(), "st": st, "legal": legal}
        t0 = time.perf_counter()
        r = BRIDGE_PROC.ask(msg)
        if "unknown game" in str(r.get("error", "")):  # the bridge forgot it (restart or eviction)
            BRIDGE_PROC.ask(_map_message(game))
            r = BRIDGE_PROC.ask(msg)
        dt = time.perf_counter() - t0
        SamJS.stats["asked"] += 1
        SamJS.stats["ms_total"] += dt * 1000
        SamJS.stats["ms_max"] = max(SamJS.stats["ms_max"], dt * 1000)
        if "error" in r:
            raise BridgeError(r["error"])
        if r.get("action") is None:
            return None, r.get("why", "no action")
        t, value = r["action"]
        if t == "OFFER_TRADE":
            from catanatron.game import is_valid_action

            a = Action(self.color, ActionType.OFFER_TRADE, tuple(value))
            if is_valid_action(playable_actions, game.state, a):
                SamJS.stats["offers"] += 1
                if not hasattr(self, "_offers"):
                    self._offers = {}
                self._offers[turn] = self._offers.get(turn, 0) + 1
                return a, None
            return None, "invalid offer"
        want = _key(t, value)
        for a in playable_actions:
            if _key(a.action_type.value, _plain(a.value)) == want:
                if t == "CONFIRM_TRADE":
                    SamJS.stats["trades"] += 1
                return a, None
        return None, f"not playable: {t}"

    def _fallback(self, game, playable_actions, why):
        SamJS.fallbacks[why.split(":")[0] if why.startswith("bridge error") else why] += 1
        SamJS.stats["fallbacks"] += 1
        if os.environ.get("SAMJS_DEBUG"):
            print(f"[samjs] fallback ({why}) prompt={game.state.current_prompt}", file=sys.stderr)
        prompt = game.state.current_prompt
        if prompt == ActionPrompt.DECIDE_TRADE:
            return next(a for a in playable_actions if a.action_type == ActionType.REJECT_TRADE)
        if prompt == ActionPrompt.DECIDE_ACCEPTEES:
            return next(a for a in playable_actions if a.action_type == ActionType.CANCEL_TRADE)
        if self._fallback_player is None:
            from catanatron.players.value import ValueFunctionPlayer

            self._fallback_player = ValueFunctionPlayer(self.color)
        return self._fallback_player.decide(game, playable_actions)


def _variant(name, label, **defaults):
    fields = {k: getattr(SamJS.Params, k) for k in SamJS.Params.__dataclass_fields__}
    fields.update(defaults)
    params = dataclass(frozen=True)(
        type("Params", (), {"__annotations__": dict(SamJS.Params.__annotations__), **fields})
    )
    # A module of its own, so `--bot ./sambot_js.py` still finds one class here (SamJS).
    return type(name, (SamJS,), {"Params": params, "LABEL": label, "__doc__": label + ".", "__module__": "sambot_js_variants"})


SamJSTrade = _variant("SamJSTrade", "SamBot (JS), makes trade offers", trade=True)
SamJSHuman = _variant("SamJSHuman", "SamBot (JS), human-like level 10", mode="")

BOTS = {"SAMJS": SamJS, "SAMJS_T": SamJSTrade, "SAMJS_HL": SamJSHuman}


def register(registry=None):
    from catanatron.registry import REGISTRY

    registry = registry if registry is not None else REGISTRY
    for key, cls in BOTS.items():
        registry.register(key, cls, replace=True)
    return registry


register()

# Older Catanatron releases load players with `catanatron-play --code=FILE`
# and a registration call; register there too when that API is present.
try:
    from catanatron.cli import register_cli_player  # catanatron 3.x on PyPI

    for _key, _cls in BOTS.items():
        register_cli_player(_key, _cls)
except Exception:
    pass
