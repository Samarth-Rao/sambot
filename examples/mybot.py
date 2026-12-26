"""A starter bot to benchmark against SamBot. Replace decide() with your own logic.

    python lab/src/bench.py MYBOT,SAMJS,SAMJS,SAMJS -n 200 --bot MYBOT=./examples/mybot.py
"""
import random

from catanatron.models.player import Player


class MyBot(Player):
    def decide(self, game, playable_actions):
        return random.choice(playable_actions)
