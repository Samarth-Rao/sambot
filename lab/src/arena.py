"""Arena: logged games between bots, and multiplayer Elo ratings from them.

Every game is appended to results/games.jsonl. Ratings are a Plackett-Luce
("softmax over the table") fit of who won each game, the multiplayer
generalization of Elo/Bradley-Terry, reported on the Elo scale (400 points =
10x the odds) and anchored so the official Catanatron AlphaBeta = 1500.

    python lab/src/arena.py gauntlet MINE --pool sambot --games 400 --bot MINE=./mybot.py
    python lab/src/arena.py play SAMJS AB F TF TAB --mode random4 --tables 400
    python lab/src/arena.py ratings --rank   # 4-player leaderboard

A SamBot (or trading-bot) identity includes a hash of its code and model, so
changing the bot starts a fresh rating instead of mixing old and new games.
"""

import argparse
import hashlib
import itertools
import json
import math
import os
import random
import sys
import time
from collections import defaultdict
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import bench

GAMES_LOG = os.path.join(ROOT, "results", "games.jsonl")
ELO = 400 / math.log(10)
ANCHOR = ("AB", 1500.0)

S = "SAM:trade=true"  # flagship: SamBot with domestic trading
POOLS = {
    # SamBot's JS version at several strength levels, plus Catanatron's best builtins: rate your bot against these.
    "sambot": ["AB", "F", "SAMJS:level=3", "SAMJS:level=6", "SAMJS:level=8", "SAMJS"],
    # Catanatron's builtin bots, official and with trading added.
    "builtins": ["R", "W", "VP", "F", "AB", "TF", "TAB"],
    "core": ["F", "AB", "TF", "TAB", "SAM", S, "SAMJS"],
    # Same brain, different priorities (all trade).
    "styles": [S] + [f"{S}:style={x}" for x in ("cities", "expand", "army", "ports", "bully", "noleader")],
    # Same brain, different trading personalities.
    "personas": [f"{S}:persona={x}" for x in ("cautious", "friendly", "shark", "impulsive")]
    + ["TF_CAUTIOUS", "TF_FRIENDLY", "TF_SHARK", "TF_IMPULSIVE"],
    # Weakened SamBots for difficulty levels: soft move choice (temperature, in
    # win-probability units) and a shallow, no-lookahead version.
    # 3-player tables.
    "three": ["R", "W", "VP", "F", "TF", "AB", "TAB", "SAM", S,
              f"{S}:style=cities", f"{S}:style=noleader", f"{S}:persona=cautious", f"{S}:persona=friendly"]
    + [f"{S}:temperature={t}" for t in (0.01, 0.1, 1.0)],
    "ladder": [f"{S}:temperature={t}" for t in (0.003, 0.01, 0.03, 0.1, 0.3, 1.0, 3.0)]
    + [f"{S}:turn_depth=1:setup_lookahead=0:top_k=3"],
}


# ---------- identities
def _file_hash(*names):
    h = hashlib.sha1()
    for n in names:
        p = os.path.join(HERE, n) if n.endswith(".py") else os.path.join(ROOT, n)
        if os.path.exists(p):
            with open(p, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()[:7]


def identity(spec):
    """Rating identity: the spec, plus a code/model hash for our own bots."""
    key, _, rest = spec.partition(":")
    key = key.upper()
    if key == "SAM" or key.startswith("SAM_"):
        params = dict(kv.split("=", 1) for kv in rest.split(":") if "=" in kv)
        model = params.get("model", "current")
        model_file = model if model.endswith(".json") else os.path.join(ROOT, "models", f"{model}.json")
        files = ["my_player.py", "sam_features.py", "trading.py", "beliefs.py", model_file]
        if key.startswith("SAM_L"):
            files.append("models/difficulty.json")  # a level's strength comes from calibration
        return f"{spec}@{_file_hash(*files)}"
    if _is_trading(key):
        # the trade judge reads models/current.json
        return f"{spec}@{_file_hash('trading.py', 'beliefs.py', 'sam_features.py', 'models/current.json')}"
    return spec


def _is_trading(key):
    from roster import register_all

    entry = register_all().get(key)
    cls = getattr(entry, "cls", entry)
    return cls is not None and hasattr(cls, "_maybe_offer")


# ---------- playing
def schedule(specs, mode, games, tables, seats, rng):
    if mode == "all4":
        combos = list(itertools.combinations(specs, 4))
        return [list(c) for c in combos for _ in range(games)]
    if mode == "all2":
        combos = list(itertools.combinations(specs, 2))
        return [list(c) for c in combos for _ in range(games)]
    if mode == "all3":
        combos = list(itertools.combinations(specs, 3))
        return [list(c) for c in combos for _ in range(games)]
    if mode == "random4":
        return [rng.sample(specs, 4) for _ in range(tables)]
    if mode == "random3":
        return [rng.sample(specs, 3) for _ in range(tables)]
    raise ValueError(mode)


def run_tables(table_list, seed, procs, tag=""):
    """Play one game per table (in parallel) and append each to the log."""
    os.makedirs(os.path.dirname(GAMES_LOG), exist_ok=True)
    ids = {s: identity(s) for t in table_list for s in t}
    jobs = [(t, seed * 1_000_003 + i, 10) for i, t in enumerate(table_list)]
    t0 = time.time()
    n = len(jobs)
    with Pool(procs) as pool, open(GAMES_LOG, "a") as log:
        for i, r in enumerate(pool.imap_unordered(bench.play_one, jobs, chunksize=1)):
            colors = list(r["labels"])
            rec = {
                "t": round(time.time()),
                "players": [ids[r["labels"][c]] for c in colors],
                "winner": ids[r["winner"]] if r["winner"] else None,
                "vps": [r["vps_by_color"][c] for c in colors],
                "how": [r["breakdown"][c] for c in colors],
                "turns": r["turns"],
                "tag": tag,
            }
            log.write(json.dumps(rec) + "\n")
            log.flush()
            if (i + 1) % max(1, n // 20) == 0:
                print(f"  {i + 1}/{n} games ({time.time() - t0:.0f}s)", flush=True)


# ---------- rating
HEXSTEAD_LOG = os.path.join(os.path.dirname(ROOT), "data", "ranked", "games.jsonl")


def load_games(n_players=4, tag=None, log=None):
    """Games from the lab log (or `log`, e.g. Tradefolk's ranked games.jsonl,
    whose winner is a seat index and whose players are profile ids / bot:level)."""
    games = []
    path = log or GAMES_LOG
    if not os.path.exists(path):
        return games
    with open(path) as fh:
        for line in fh:
            g = json.loads(line)
            if isinstance(g.get("winner"), int):
                g["winner"] = g["players"][g["winner"]]
            if len(g["players"]) != n_players or g["winner"] is None:
                continue
            if tag is not None and g.get("tag") != tag:
                continue
            games.append(g)
    return games


def stages(games, rank=False):
    """(choice set, chosen) pairs: the winner among all players; with rank=True
    also 2nd place among the rest, and so on by final VP, stopping at a tie."""
    out = []
    for g in games:
        out.append((g["players"], g["winner"]))
        if not rank:
            continue
        rest = [(v, p) for p, v in zip(g["players"], g["vps"]) if p != g["winner"]]
        rest.sort(key=lambda t: -t[0])
        for k in range(len(rest) - 1):
            if rest[k][0] == rest[k + 1][0]:
                break  # tie: the order below is unknown
            out.append(([p for _, p in rest[k:]], rest[k][1]))
    return out


def fit_ratings(games, prior_sd=600.0, iters=50, rank=False):
    """MAP Plackett-Luce model of who wins (rank=True: of the whole finishing
    order by VP). Returns {bot: (elo, se, games, wins)}."""
    import numpy as np

    bots = sorted({p for g in games for p in g["players"]})
    idx = {b: i for i, b in enumerate(bots)}
    st = stages(games, rank)
    G, B = len(st), len(bots)
    C = np.zeros((G, B))
    w = np.zeros(G, dtype=int)
    for k, (players, chosen) in enumerate(st):
        for p in players:
            C[k, idx[p]] += 1
        w[k] = idx[chosen]
    logC = np.where(C > 0, np.log(np.maximum(C, 1e-300)), -np.inf)
    lam = (ELO / prior_sd) ** 2  # Gaussian prior on r (natural units), keeps 0-win bots finite
    r = np.zeros(B)
    for _ in range(iters):
        z = logC + r
        z = z - z.max(1, keepdims=True)
        p = np.exp(z)
        p /= p.sum(1, keepdims=True)  # P(bot b wins game k)
        Y = np.zeros((G, B))
        Y[np.arange(G), w] = 1
        grad = (Y - p).sum(0) - lam * r
        H = -(np.einsum("kb,kc->bc", p, p) * -1 + np.diag(p.sum(0))) - lam * np.eye(B)
        step = np.linalg.solve(H, grad)
        r = r - step
        if np.abs(step).max() < 1e-9:
            break
    cov = np.linalg.inv(-H)
    wins = defaultdict(int)
    count = defaultdict(int)
    for g in games:
        wins[g["winner"]] += 1
        for p in set(g["players"]):
            count[p] += 1
    # Anchor: the first bot whose spec part is exactly ANCHOR[0].
    anchor = next((b for b in bots if b.split("@")[0] == ANCHOR[0]), None)
    anchor_elo = ANCHOR[1]
    if anchor is None and "bot:hard" in idx:  # Tradefolk logs: its hard bot plays like F (~AB)
        anchor, anchor_elo = "bot:hard", 1500.0
    a = idx[anchor] if anchor else None
    out = {}
    for b, i in idx.items():
        if a is None:
            elo, var = r[i] * ELO, cov[i, i]
        else:
            elo = (r[i] - r[a]) * ELO + anchor_elo
            var = cov[i, i] + cov[a, a] - 2 * cov[i, a] if i != a else 0.0
        out[b] = (float(elo), float(math.sqrt(max(var, 0)) * ELO), count[b], wins[b])
    return out


def wincons(games):
    """How each bot's wins were made: share with road / army / VP cards."""
    stats = defaultdict(lambda: defaultdict(int))
    for g in games:
        if "how" not in g or g["winner"] is None:
            continue
        i = g["players"].index(g["winner"])
        h = g["how"][i]
        s = stats[g["winner"]]
        s["wins"] += 1
        s["road"] += h["road"]
        s["army"] += h["army"]
        s["either"] += int(h["road"] or h["army"])
        s["vp_card"] += int(h["vp_cards"] > 0)
        s["pure_build"] += int(not h["road"] and not h["army"] and h["vp_cards"] == 0)
        s["cities"] += h["cities"]
        s["settlements"] += h["settlements"]
    print(f"\n  {'how wins were made':<46} {'wins':>5} {'road':>5} {'army':>5} {'r|a':>5} {'vpcard':>6} {'build':>6} {'cit':>4} {'set':>4}")
    for b, s in sorted(stats.items(), key=lambda t: -t[1]["wins"]):
        n = s["wins"]
        print(
            f"  {b:<46} {n:5d} {s['road']/n:5.0%} {s['army']/n:5.0%} {s['either']/n:5.0%}"
            f" {s['vp_card']/n:6.0%} {s['pure_build']/n:6.0%} {s['cities']/n:4.1f} {s['settlements']/n:4.1f}"
        )


def print_ratings(ratings, title):
    print(f"\n{title}")
    print(f"  {'bot':<46} {'elo':>6} {'±95%':>6} {'games':>6} {'wins':>5}")
    for b, (elo, se, n, k) in sorted(ratings.items(), key=lambda t: -t[1][0]):
        print(f"  {b:<46} {elo:6.0f} {1.96 * se:6.0f} {n:6d} {k:5d}")


def save_ratings(ratings, n_players, suffix=""):
    path = os.path.join(ROOT, "results", f"ratings_{n_players}p{suffix}.json")
    with open(path, "w") as fh:
        json.dump(
            {b: {"elo": e, "se": s, "games": n, "wins": k} for b, (e, s, n, k) in ratings.items()},
            fh,
            indent=1,
        )
    return path


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("play")
    p.add_argument("specs", nargs="*")
    p.add_argument("--pool", action="append", default=[])
    p.add_argument("--mode", default="random4", choices=["all4", "all3", "all2", "random4", "random3"])
    p.add_argument("--games", type=int, default=20, help="games per table (all4/all2)")
    p.add_argument("--tables", type=int, default=200, help="tables (random4)")
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--procs", type=int, default=max(1, os.cpu_count() - 2))
    p.add_argument("--tag", default="")
    p.add_argument("--bot", action="append", default=[], help="your bot: NAME=./file.py[#Class]")

    gp = sub.add_parser("gauntlet", help="new bot + 3 random pool bots per table")
    gp.add_argument("spec")
    gp.add_argument("--pool", action="append", default=[])
    gp.add_argument("--games", type=int, default=300)
    gp.add_argument("--seed", type=int, default=None)
    gp.add_argument("--procs", type=int, default=max(1, os.cpu_count() - 2))
    gp.add_argument("--tag", default="")
    gp.add_argument("--bot", action="append", default=[], help="your bot: NAME=./file.py[#Class]")

    rp = sub.add_parser("ratings")
    rp.add_argument("--players", type=int, default=4)
    rp.add_argument("--tag", default=None)
    rp.add_argument("--rank", action="store_true", help="fit the whole finishing order by VP, not just the winner")
    rp.add_argument("--log", default=None, help="another game log, e.g. 'tradefolk' for ../data/ranked/games.jsonl")

    a = ap.parse_args()
    if a.cmd in ("play", "gauntlet"):
        bench.add_bots(a.bot)
        seed = a.seed if a.seed is not None else int(time.time()) % 100000
        rng = random.Random(seed)
        pool = [s for name in a.pool for s in POOLS[name]]
        if a.cmd == "play":
            specs = list(dict.fromkeys(a.specs + pool))
            tables = schedule(specs, a.mode, a.games, a.tables, 4, rng)
        else:
            others = [s for s in dict.fromkeys(pool) if s != a.spec]
            tables = [[a.spec] + rng.sample(others, 3) for _ in range(a.games)]
        rng.shuffle(tables)
        print(f"{len(tables)} games, seed {seed}")
        run_tables(tables, seed, a.procs, a.tag)
        n_players = len(tables[0])
        r = fit_ratings(load_games(n_players))
        print_ratings(r, f"{n_players}-player ratings (all logged games)")
        save_ratings(r, n_players)
    else:
        log = HEXSTEAD_LOG if a.log == "tradefolk" else a.log
        games = load_games(a.players, a.tag, log)
        r = fit_ratings(games, rank=a.rank)
        kind = "finishing order" if a.rank else "winner"
        print_ratings(r, f"{a.players}-player ratings by {kind} ({len(games)} games)")
        wincons(games)
        print("saved", save_ratings(r, a.players, "_rank" if a.rank else ""))


if __name__ == "__main__":
    main()
