"""Parallel head-to-head benchmark for Catan bots.

Usage (from the repo root):
    python lab/src/bench.py SAMJS,AB,AB,AB -n 400
    python lab/src/bench.py MINE,SAMJS,SAMJS,SAMJS -n 400 --bot MINE=./mybot.py

Player specs are the same as catanatron-play's (AB:2, F, R, ...) plus the
bots in roster.py (SAMJS, SAM, TF, TAB, ...). Seating is shuffled by the
engine each game, so seat order in the spec doesn't matter.
"""

import argparse
import math
import os
import sys
import time
from collections import Counter, defaultdict
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from catanatron.game import Game
from catanatron.models.player import Color
from catanatron.players import register_builtins
from catanatron.registry import REGISTRY
from catanatron.state_functions import player_key

COLORS = [Color.RED, Color.BLUE, Color.ORANGE, Color.WHITE]


def add_bots(sources):
    """Your own bots, as catanatron-play's --bot: NAME=SOURCE or SOURCE (a .py file, optionally #Class).
    Kept in an environment variable so worker processes register them too."""
    if sources:
        os.environ["BENCH_BOTS"] = "\n".join(sources)
        os.environ["BENCH_BOTS_DIR"] = os.getcwd()


def _setup_registry():
    import roster

    roster.register_all()
    for src in filter(None, os.environ.get("BENCH_BOTS", "").split("\n")):
        name, path = src.split("=", 1) if "=" in src else (None, src)
        REGISTRY.register_source(path, name, base_dir=os.environ.get("BENCH_BOTS_DIR"))


def play_one(args):
    # Re-raise as RuntimeError: a StopIteration escaping a Pool worker
    # silently truncates imap results instead of failing.
    try:
        return _play_one(args)
    except Exception as e:
        import traceback

        raise RuntimeError(f"game {args[1]} failed:\n{traceback.format_exc()}") from None


def _play_one(args):
    specs, seed, vps_to_win = args
    _setup_registry()
    players = [REGISTRY.build(spec, color) for spec, color in zip(specs, COLORS)]
    game = Game(players, seed=seed, vps_to_win=vps_to_win)
    t0 = time.time()
    winner = game.play()
    elapsed = time.time() - t0
    vps = {}
    breakdown = {}
    ps = game.state.player_state
    for spec, color in zip(specs, COLORS):
        key = player_key(game.state, color)
        vps[color] = ps[f"{key}_ACTUAL_VICTORY_POINTS"]
        # How the points were made (win conditions).
        breakdown[color] = {
            "road": int(ps[f"{key}_HAS_ROAD"]),
            "army": int(ps[f"{key}_HAS_ARMY"]),
            "vp_cards": ps[f"{key}_VICTORY_POINT_IN_HAND"],
            "cities": 4 - ps[f"{key}_CITIES_AVAILABLE"],
            "settlements": 5 - ps[f"{key}_SETTLEMENTS_AVAILABLE"],
        }
    labels = {color: spec for spec, color in zip(specs, COLORS)}
    return {
        "winner": labels.get(winner) if winner else None,
        "winner_color": winner,
        "vps": {labels[c]: v for c, v in vps.items()},
        "vps_by_color": vps,
        "breakdown": breakdown,
        "labels": labels,
        "turns": game.state.num_turns,
        "elapsed": elapsed,
    }


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return center - half, center + half


def run(specs, n, seed=0, procs=None, vps_to_win=10, quiet=False):
    procs = procs or (os.cpu_count() or 2)
    jobs = [(specs, seed * 1_000_003 + i, vps_to_win) for i in range(n)]
    t0 = time.time()
    results = []
    with Pool(procs) as pool:
        for i, r in enumerate(pool.imap_unordered(play_one, jobs, chunksize=1)):
            results.append(r)
            if not quiet and (i + 1) % max(1, n // 10) == 0:
                tally = Counter(x["winner"] for x in results)
                print(
                    f"  {i + 1}/{n} games ({time.time() - t0:.0f}s)  wins: "
                    + ", ".join(f"{k}={v}" for k, v in tally.most_common()),
                    flush=True,
                )
    wall = time.time() - t0
    assert len(results) == n, f"only {len(results)}/{n} games returned"

    # Aggregate per seat-color so duplicate specs (e.g. AB,AB,AB) are pooled.
    wins = Counter()
    vp_sum = defaultdict(float)
    seats = Counter(specs)
    for r in results:
        for color, label in r["labels"].items():
            vp_sum[label] += r["vps_by_color"][color]
        if r["winner_color"] is not None:
            wins[r["labels"][r["winner_color"]]] += 1
    no_winner = sum(1 for r in results if r["winner_color"] is None)

    summary = {}
    for label, count in seats.items():
        # Per-seat win rate: wins / (games * seats occupied by this label).
        trials = n * count
        k = wins[label]
        lo, hi = wilson(k, trials)
        summary[label] = {
            "win_rate": k / trials,
            "ci": (lo, hi),
            "avg_vp": vp_sum[label] / trials,
            "seats": count,
        }

    if not quiet:
        fair = 1 / len(specs)
        print(
            f"\n{','.join(specs)}  n={n}  wall={wall:.0f}s  "
            f"avg_game={sum(r['elapsed'] for r in results) / n:.2f}s  "
            f"avg_turns={sum(r['turns'] for r in results) / n:.0f}  "
            f"no_winner={no_winner}"
        )
        for label, s in summary.items():
            lo, hi = s["ci"]
            print(
                f"  {label:>14} x{s['seats']}: win/seat {s['win_rate']:6.1%} "
                f"[{lo:.1%}, {hi:.1%}]  (fair {fair:.0%})  avg VP {s['avg_vp']:.2f}"
            )
    return summary, results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("players")
    ap.add_argument("-n", "--num", type=int, default=200)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--procs", type=int, default=None)
    ap.add_argument("--vps", type=int, default=10)
    ap.add_argument("--bot", action="append", default=[], help="your bot: NAME=./file.py[#Class] (repeatable)")
    a = ap.parse_args()
    add_bots(a.bot)
    run(a.players.split(","), a.num, a.seed, a.procs, a.vps)
