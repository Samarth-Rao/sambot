# SamBot

A Catan bot. It uses a learned win-probability model, a short search over its own turn, card counting,
and human-style trading: it makes offers, answers them, counters them, and won't feed the leader.
Plain JavaScript with no dependencies, about 1 ms per move.

It plays in two engines:
- **Tradefolk**, the browser game it was built for. That engine is in `shared/` and covers every expansion.
- **[Catanatron](https://github.com/bcollazo/catanatron)**, the usual place to compare Catan bots. A bridge (`lab/src/sambot_js.py`) makes SamBot a normal Catanatron player.

## How strong it is

4-player games against Catanatron's built-in bots (fair share is 25%):

| Table | SamBot wins | Each opponent |
|---|---|---|
| SamBot vs 3 AlphaBeta | 69.8% | 10.1% |
| SamBot vs 3 F (value function) | 72.5% | 9.2% |
| SamBot vs 2 AlphaBeta (3 players, fair 33%) | 78.3% | 10.8% |

400 games each (300 for 3 players), December 2026. Like AlphaBeta and F, SamBot sees everyone's resource
cards here. With `SAMJS:honest=true` it sees only what card counting from the public log gives:
72.8% vs 3 F and 70.5% vs 3 AlphaBeta.

Catanatron's bots never trade, so these numbers leave out SamBot's trading, which is a big part of its
strength. Ratings on Tradefolk's ladder (hard bot pinned at 1500): level 10 = 1696, max mode = 1738.
Those two were measured before the two updates of 26 December, which made level 10 stronger (86.3% against 3 hard bots, from 77.1% on the same
8,000 boards). The second one is about trading: it learns who accepts what during a game and can have two offers open at once. The table above was
measured before that one.
More in [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

## Try to beat it

```sh
git clone --recurse-submodules https://github.com/Samarth-Rao/sambot && cd sambot
python3 -m venv .venv && .venv/bin/pip install -e ./catanatron numpy pytest
```

Write a Catanatron player (start from [examples/mybot.py](examples/mybot.py)), then:

```sh
# win rate at a table with SamBot
.venv/bin/python lab/src/bench.py MINE,SAMJS,SAMJS,SAMJS -n 400 --bot MINE=./examples/mybot.py

# an Elo rating against SamBot levels, AlphaBeta and F (AlphaBeta = 1500)
.venv/bin/python lab/src/arena.py gauntlet MINE --pool sambot --games 400 --bot MINE=./examples/mybot.py
.venv/bin/python lab/src/arena.py ratings --rank
```

Requires Node 20+ on your PATH. Seats: `SAMJS` is level 10 in max mode, `SAMJS:level=1..10` are weaker
levels, `SAMJS:trade=true` makes offers. If you beat it, open an issue with the command and the output.

## What's in here

| Path | What |
|---|---|
| `shared/sambot/` | The bot |
| `shared/` | Tradefolk's game engine, rules, expansions and its own easy/normal/hard bots |
| `catanatron/` | Catanatron with four rule fixes (submodule; see below) |
| `lab/src/` | Catanatron side: the bridge, benchmark, Elo arena, and Catanatron bots with trading added (`TF`, `TAB`) |
| `lab/web/` | Tradefolk side: benchmarks and paired tests (`node lab/web/pairbench.mjs A B 2000`) |
| `ranked/` | Rates Tradefolk's bot levels on one Elo scale |
| `docs/` | Benchmarks, and the full research log: how the bot works and what was tried |

## Catanatron fixes

The `sambot` branch of [the fork](https://github.com/Samarth-Rao/catanatron/tree/sambot):
- the player making a trade offer was asked to answer it themselves, unless they sat last;
- players could offer cards they didn't hold, or offer during Road Building;
- AlphaBeta crashed as soon as it was offered a trade;
- after a settlement cut someone's road, they could build roads out from an opponent's settlement again.

The same fixes are open upstream as #397, #399, #409 and #394.

## Tests

```sh
npm test                                                       # the bot, every expansion
.venv/bin/python -m pytest lab/src/test_sambot_js.py lab/src/test_trading.py -q   # the bridge, trading
```

## License

GPL-3.0, like Catanatron. The human-like opponents used in some lab tests were fitted on the STAC
corpus (CC BY-NC-SA), so they are left out; `hp:` seats won't load.
