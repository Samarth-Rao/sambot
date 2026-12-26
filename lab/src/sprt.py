"""Is a change an improvement? Sequential A/B test, Stockfish-testing style.

Plays the candidate and the baseline in the same seat of the same deal (same
seed, same opponents), in pairs, and stops as soon as a sequential
probability ratio test (SPRT) decides, instead of a fixed game count.

Only pairs where exactly one of the two won carry information; among those,
p = P(candidate is the one that won). H0: p = 0.5 (no better); H1: p = p1,
the smallest improvement worth detecting (default 0.55, about +35 Elo in a
head-to-head sense). alpha/beta are the error rates.

    python src/sprt.py SAM:model=v6a:trade=true SAM:trade=true --opponents TF,TF,TF
    python src/sprt.py SAM:honest=true:trade=true SAM:trade=true --p1 0.45 --p0 0.5
"""

import argparse
import math
import os
import sys
import time
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bench  # noqa: E402


def play_pair(job):
    cand, base, opponents, seed = job
    ra = bench.play_one(([cand] + opponents, seed, 10))
    rb = bench.play_one(([base] + opponents, seed, 10))
    return ra["winner"] == cand, rb["winner"] == base


def llr(wins, losses, p0, p1):
    return wins * math.log(p1 / p0) + losses * math.log((1 - p1) / (1 - p0))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("candidate")
    ap.add_argument("baseline")
    ap.add_argument("--opponents", default="TF,TF,TF")
    ap.add_argument("--p0", type=float, default=0.5)
    ap.add_argument("--p1", type=float, default=0.55)
    ap.add_argument("--alpha", type=float, default=0.05)
    ap.add_argument("--beta", type=float, default=0.05)
    ap.add_argument("--max-pairs", type=int, default=4000)
    ap.add_argument("--seed", type=int, default=7000)
    ap.add_argument("--procs", type=int, default=max(1, os.cpu_count() - 2))
    a = ap.parse_args()
    opponents = a.opponents.split(",")
    if a.candidate in opponents or a.baseline in opponents:
        sys.exit("candidate/baseline must differ from the opponents' specs")
    lo, hi = math.log(a.beta / (1 - a.alpha)), math.log((1 - a.beta) / a.alpha)
    jobs = [(a.candidate, a.baseline, opponents, a.seed + i) for i in range(a.max_pairs)]
    w = l = both = neither = 0
    t0 = time.time()
    verdict = "inconclusive (max pairs reached)"
    with Pool(a.procs) as pool:
        for i, (ca, ba) in enumerate(pool.imap_unordered(play_pair, jobs)):
            if ca and not ba:
                w += 1
            elif ba and not ca:
                l += 1
            elif ca and ba:
                both += 1
            else:
                neither += 1
            x = llr(w, l, a.p0, a.p1)
            if (i + 1) % 50 == 0:
                print(f"  {i + 1} pairs: cand-only {w}  base-only {l}  LLR {x:+.2f} in ({lo:.2f}, {hi:.2f})  {time.time() - t0:.0f}s", flush=True)
            if x >= hi:
                verdict = "H1 accepted: candidate is better" if a.p1 > a.p0 else "H1 accepted: candidate is worse"
                break
            if x <= lo:
                verdict = "H0 accepted: no improvement of that size"
                break
        pool.terminate()
    n = w + l + both + neither
    print(f"{verdict}\n{n} pairs: candidate won {w + both} ({(w + both) / n:.1%}), baseline won {l + both} ({(l + both) / n:.1%}), "
          f"discordant {w}:{l}")


if __name__ == "__main__":
    main()
