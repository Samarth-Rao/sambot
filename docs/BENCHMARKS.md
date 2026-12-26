# Benchmarks

Win share at a 4-player table (fair share 25%) unless stated, with 95% intervals.

## In Catanatron

`.venv/bin/python lab/src/bench.py SPECS -n N --procs 3`, seats shuffled every game.

| Table | Games | SamBot | Each opponent |
|---|---|---|---|
| SamBot vs 3 AlphaBeta | 400 | 69.8% [65.1, 74.0] | 10.1% |
| SamBot vs 3 F | 400 | 72.5% [67.9, 76.6] | 9.2% |
| SamBot vs 2 AlphaBeta (fair 33%) | 300 | 78.3% [73.3, 82.6] | 10.8% |
| honest SamBot vs 3 F | 400 | 72.8% [68.2, 76.9] | 9.1% |
| honest SamBot vs 3 AlphaBeta | 400 | 70.5% [65.9, 74.8] | 9.8% |

Notes:
- Catanatron's AlphaBeta and F read the whole game state, including everyone's cards. By default
  SamBot gets the same resource hands, but never the hidden development cards.
  `SAMJS:honest=true` limits it to what a perfect card counter knows from the public log.
- The built-in bots never trade, so SamBot's offers are off (`SAMJS`). `TF` and `TAB` are F and
  AlphaBeta with trading added (`lab/src/trading.py`). Seat `SAMJS_T` against them.

## In Tradefolk (the engine SamBot was built for)

`node lab/web/bench.mjs SPECS GAMES [procs]`, or paired: `node lab/web/pairbench.mjs A B GAMES`.
"Hard" is Tradefolk's strongest scripted bot (a value function, like Catanatron's F).

| Table | Result |
|---|---|
| level 10 vs 3 hard bots | 84.5% (76.3% before the 26 December update) |
| max mode vs 3 hard bots | about 80% (before the update) |
| level 10 at a table of human-like bots | 80–96% (those bots need the non-public STAC fit) |

Ratings (`node ranked/calibrate-bots.js 4000 --levels hard,sam1,...,sam10,sam10max`, Plackett–Luce
on finishing order, hard pinned at 1500). Level 10 and max were rated before the 26 December update:

| Level | sam1 | sam2 | sam3 | sam4 | sam5 | sam6 | sam7 | sam8 | sam9 | sam10 | max |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Elo | 820 | 930 | 1042 | 1121 | 1225 | 1306 | 1392 | 1478 | 1598 | 1696 | 1738 |

For reference, Tradefolk's own bots: easy 1010, normal 1360, hard 1500.

## How changes are tested

Every change is measured as a **paired** test. Both versions play the same boards with the same dice,
the dice coming from a stream keyed by board, turn and move, so the luck stays matched after the two
versions start choosing differently. The result is the difference in win share, with a 95% interval.
Usually 2,000–6,000 boards, at a table of 3 hard bots and at a table of SamBots. A change goes in
only if it wins at both.
[RESEARCH.md](RESEARCH.md) lists every idea tried and its result, including the many that showed nothing.
