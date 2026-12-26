"""Every bot the harnesses can seat, registered under one key each.

    SAM...      SamBot (my_player.py); params e.g. SAM:model=v4a:trade=true
    F, AB, ...  Catanatron builtins (official, no domestic trading)
    TF, TAB...  builtins with domestic trading added (trading.py);
                TF_CAUTIOUS etc. use other trading personas
    SAMJS...    SamBot's JavaScript version (../shared/sambot) through Node: SAMJS, SAMJS_T, SAMJS_HL
"""

import dataclasses
import os
import sys

from catanatron.players import register_builtins
from catanatron.registry import REGISTRY

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
_done = False


def register_all():
    global _done
    if _done:
        return REGISTRY
    register_builtins()
    import my_player
    import trading

    for key, cls in my_player.BOTS.items():
        REGISTRY.register(key, cls, replace=True)
    for key, cls in trading.trading_builtins().items():
        REGISTRY.register(key, cls, replace=True)
    try:  # SamBot's JavaScript version (Tradefolk's bot), run in Node: SAMJS, SAMJS_T, SAMJS_HL
        import sambot_js

        sambot_js.register(REGISTRY)
    except Exception as e:  # e.g. no node on this machine
        print(f"[roster] SAMJS unavailable: {e}", file=sys.stderr)
    _done = True
    return REGISTRY
