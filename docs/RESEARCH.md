# SamBot research log

How SamBot works and everything tried on it, as written for outside reviewers over six rounds of
"here is the bot, propose improvements, here is what your ideas did". Sections 1–13 describe the bot;
14 onward are the rounds, oldest first. **When numbers disagree, the later section wins**: early figures
come from an older bot and, before round 3, from a harness with a seat-order bias (section 15, result 4).

Scripts named `lab/research/...` are the private lab's and are not in this repo; their results are.

All numbers are win share at a table (a fair share is 25% at 4 players), with 95% intervals where
given. "Paired" means both versions played the same boards with the same dice.

Please read section 9 (already tried), the "ideas that showed nothing" in section 15, and
section 11 (constraints) before proposing anything.

---


## 1. The setting

- **The game.** Standard Catan rules: hex board of 19 land tiles (5 resources plus desert), number
  tokens 2–12, harbors (3:1 any, 2:1 per resource), settlements, cities, roads, development cards
  (14 knights, 5 VP, 2 each of road building, year of plenty, monopoly), Longest Road (5+, +2 VP),
  Largest Army (3+ knights, +2 VP), the robber on 7, discard half above 7 cards, first to 10 VP.
  Domestic trading with offers to the whole table, accepts, **counteroffers**, and a confirm step.
  An engine cap allows 8 offers per player per turn.
- **The site** ("Tradefolk") is a browser multiplayer game in plain JavaScript with Node on the server.
  The bot must run in both, with no dependencies.
- **Modules and variants the bot must play:** seafarers (ships, islands map, fog map with hidden tiles
  and gold), knights (a cities-and-knights-like module), fishing, rivers (coins, bridges), caravans,
  raids, merchant wagons, events (an event-card deck replacing dice), explorers (several scenarios);
  rule variants friendly robber, harbormaster (+2 for most harbor points) and special build (an extra
  build phase between turns); 3–8 players, with paired turns at big tables. The engine accepts single
  modules and pairs of modules.
- **Opponents in testing:** the site's own bots (easy, normal, hard: hand-written heuristics; "hard"
  is the usual benchmark), SamBot itself at other settings, and scripted attackers.
- **Real-time budget:** a move should take well under 300 ms on a server. The bot is currently
  about 0.7 ms per move on average in the base game (1.2 ms in max mode), and its worst moves stay
  under about 90 ms.
- **Fairness:** the bot sees only what a player sees: the board, everyone's card *counts*, its own
  cards, development card counts, and the public game log (the last 80 lines). It never peeks at hands.

## 2. The strongest version and how strong it is

**SamBot level 10, max mode, with the `next` research settings and opponent-skill reading**
(level id `sam10max`; `samAction(view, seat, { mode: 'max' })`; `next` is on by default at level 10).

| Test (live engine) | Result |
|---|---|
| vs 3 hard bots, base game | 66.5–71.8% across runs of 400–600 games (fair share 25%) |
| default level 10 (human-like trading) vs 3 hard bots | 57.5–60.8% |
| max + `next` vs max without `next` (3,000 boards, paired) | 68.5% vs 52.5% (+15.9 ±2.2) |
| max + `next` with two other max-mode SamBots and a hard bot (2,000) | 50.7% vs 33.0% (+17.7) |
| ranked scale (Plackett–Luce, hard bot pinned at 1500) | sam10max 1691, sam10 1647, sam9 1511, normal 1355, easy 985 |
| variants vs 3 hard bots (default level 10, 400 games) | events 65.5%, fishing 64.8%, caravans 57.5%, harbormaster 57.0%, friendly robber 56.8%, fog 51.2%, rivers 48.0%, special build 47.8%, raids 45.8%, islands 41.5%, wagons 41.3%, knights 29.8%, explorers 24.3% |

History of the main jumps, for orientation:
- Learned evaluation + own-turn search, first version: 44% vs 3 heuristic bots (one-step lookahead
  alone: 33%).
- Retraining on its own games (policy iteration), the biggest single jump: 44% → 57%.
- Domestic trading on: 43.7% → 68.2% against 3 trading heuristic bots (old lab).
- Ported to the website: 42% vs 3 hard bots.
- `next` (the forecast move choice, opening recipe and action-card bonus): 43% → 58%.
- Max mode adds about 10 more points on top.

## 3. What it knows: information and beliefs

- **Card tracker (`tracker.js`).** It reads the game log like a careful player: production per roll,
  builds, buys, bank trades, player trades, discards, monopoly, year of plenty, steals.
  - Steals between two other players are uncertain; each card type is split by likelihood.
  - Estimates are reconciled against the public hand counts and the bank's stock (iterative
    proportional fitting).
  - Log flooding (more lines than the 80-line window) is handled by keeping counts, charging
    purchases seen on the board, and recovering a missed roll from the bank's totals.
  - Typical error: 0.25 cards per opponent hand. Playing on perfect knowledge of hands instead of
    counted cards was worth about 3–5 points in the old lab, so the tracker leaves little on the table.
- **Hidden VP belief (`brain.js hiddenVp`).** The per-card probability that an opponent's unplayed
  development card is a VP card starts from (VP cards unseen) / (dev cards unseen). The odds then rise
  by a factor of 1/0.7 for every turn the card is held without being played. Expected hidden VP = n · p.
  This enters the features, the trade refusals and the win-now check.
- **Game identity (`gamekey.js`).** Per-game memory is keyed by a server-provided game id, or by a
  board fingerprint whose fog tiles act as wildcards.

## 4. How it evaluates a position: the win model

- **Form:** a conditional logit, P(seat i wins) = softmax over seats of w · f_i. It is linear in 46
  features per seat. Because the softmax is over seats, anything that lowers an opponent's score
  raises mine, so blocking needs no special rule.
- **The 46 features (`features.js`):**
  - points and production: vp; prod_wood/brick/sheep/wheat/ore and prod_div; tprod_* (production
    including trade value); prod_x_vp and tprod_x_vp (production × VP interactions);
  - robber and harbors: robbed (hand-fixed at −0.5, because the learned weight was confounded: the
    robber sits on leaders); port3; port2_prod;
  - hand: hand_n; hand_over7; hand_wood..hand_ore; can_city, can_settle, can_dev, can_road;
    miss_city, miss_settle, miss_dev (cards short of each);
  - buildings and room: n_cities; settle_left0; bnodes and bnode_best (buildable spots);
    reach1_best, reach2_best, reach_n (spots one and two roads away);
  - awards and cards: road_len; road_gap; knights; army_gap; devs_hidden;
  - turn order: turn_rel1..3.
  - VP features are scaled by 10/target in variants with another target.
- **Training:** self-play games log (features, winner) and the model is fitted by maximum likelihood,
  then retrained on games played by the new model; one round of this gave +13 points. Training data
  also includes trading games. It was first trained in a Python lab on the Catanatron engine, then
  ported and retrained on games from the website engine.
- **Lessons from model work:**
  - An MLP had better validation loss but played worse (41–45% vs 57–60%); linear stayed.
  - Removing the binary can_* flags collapsed play (45% → 28%).
  - A model trained only on knights-module games did no better than the base model there.
  - Offline, on 54,474 mid-game positions, two things the model lacks were found but not yet added:
    - robber exposure early on: most production on a single hex, z −5.9;
    - production weights that fade late in the game: production is overvalued from turn 41 on, z −4.5
      to −5.1.
- **Styles and personas.** Additive weight tilts (cities, expand, army, ports, bully, trader,
  noleader) and trade personas (default, cautious, friendly, shark, impulsive) exist for human-like
  levels. Max mode uses none of them.

## 5. How it chooses a move

- **Own-turn search.** It searches over its own moves (builds, buys, bank trades, dev card plays,
  ship moves, module moves): depth 3, top 10 candidates expanded. Since Dec 24 it stops after a fixed amount of *work* (not
  time), so its strength doesn't drop when the server is busy; a 1.5 s clock remains only as a backstop.
  Chance nodes (dev card draws, steals) are expected over outcomes. Opponents don't move inside the
  search.
- **Fast kernel (`kernel.js`, `fast.js`).** A typed-array, incremental re-implementation of the
  features and the search. It gives bit-identical decisions 8–10× faster. It covers the base game,
  friendly robber, special build and the event deck; harbormaster and the other modules use the plain
  code, with a per-position feature cache.
- **Forecast (`forecast.js`).** A Monte Carlo of the next 2 rounds:
  - dice at the real odds (event deck and wagon odds included);
  - every seat's production; discards on 7;
  - every seat builds greedily (city > settlement > road toward a spot > dev card), paying shortfalls
    by bank trades at its own 2:1/3:1/4:1 rates;
  - the endpoints are scored by the win model;
  - common random numbers: the same dice for every candidate.
  - Opponents' hands come from the tracker, never the true hands. About 0.2 ms per forecast with the
    kernel.
  - It never plays dev cards, so no soldiers, robber moves or army, and nobody trades with anyone.
- **Forecast move choice (`next.js forecastPick`).**
  - Take the search's best 4 moves (ending the turn counts as one) and follow each through the forecast
    (finish my turn greedily, then 2 rounds, 120 samples).
  - Pick by ½ search value + ½ forecast value, plus **+0.05 win-probability for buying a development
    card**, a correction for the model and the forecast both undervaluing cards.
  - It changes about 19% of decisions, mostly bank trades, buying a card instead of passing, and roads.
  - It's worth +8.4 points; the card bonus adds +4.9.
- **Robber.** Each legal hex and victim is scored by the expected model value after the steal. A
  steal's outcome is expected over the victim's estimated hand.
- **Discards.** It searches discard combinations by model value, with a small cost per card discarded.

## 6. Opening placement

- **Shortlists** come from the general model: each spot is valued with its best adjacent road (or ship),
  plus the starting cards it gives for the second pick.
- **First pick.** For each of the top 3 spots, the snake draft is played out: the seats after me pick
  greedily by the general model from their own seat, then my second pick, then the rest.
- **Scoring finished drafts (`setupByFinal`)** is ½ general model + ½ **opening model**.
  - The opening model is a conditional logit on 30 features of a completed opening, fitted on 30,000
    self-play games with openings sampled around the bot's choice.
  - Held-out log loss: 1.3492, against 1.3707 for the general model at the end of setup and 1.3863 for
    "everyone 25%".
  - It's worth +4.9 alone and +3.3 on top of the forecast choice.
- **What the opening model learned** (weight per standard deviation):
  - my share of each resource's total production on this board: +0.195, by far the strongest
    ("own what is scarce here");
  - ore × wheat: +0.132; the ore-wheat-sheep triple is also positive;
  - best spot only I can reach in time: +0.084;
  - distinct numbers: −0.051, so spreading over many numbers is *worse* at equal production;
  - starting cards: +0.073;
  - most production on one hex: −0.044 (robber exposure);
  - wood × brick only pays with room to expand: wood × brick × best reachable spot +0.128, while wood ×
    brick alone is not significant;
  - a 3:1 harbor: small, +0.022; a matching 2:1 harbor: no effect found;
  - first seat: a small edge.
- **How much the opening decides:** in held-out games, the best fifth of openings won 35.9% and the
  worst fifth 16.3%.

### Strategy experiment (Dec 24)

The experiment: 18,000 games, one SamBot forced into an opening type against 3 free SamBots, on the
same 2,000 boards for every type. 25% means the forced opening costs nothing compared with choosing
freely.

| Forced opening type | Win share |
|---|---|
| free choice (control) | 25.8% |
| two 3-hex spots | 24.9% |
| ore-wheat-sheep | 24.4% (27.9% on boards where it cost no pips) |
| balanced, all five resources | 24.1% |
| port rush (two 3-hex spots, 2:1 harbor two roads away) | 23.1% |
| most pips, nothing else | 22.9% |
| settle on a harbor at the start | 21.4% (24.5% when free) |
| wood-brick | 19.6% (20.5% even when free) |
| settle on a matching 2:1 harbor at the start | 16.6% |

**How winners scored:**
- 56% held Longest Road, 38% Largest Army, 79% at least one VP card;
- 0.9% won with no award and no VP card;
- seat 1 won 27.1% of games.

**Winning style by opening:**
- wood-brick winners took Longest Road 75% of the time;
- ore-wheat-sheep winners took Largest Army 49% of the time and built the most cities.

## 7. Trading (max mode)

- **Judging a trade (`trade.js tradeGain`).** The change in my win probability, ½ from the model after
  my best follow-up moves and ½ from the 2-round forecast.
- **Offers.**
  - Candidates: 1:1, 2:1, 1:2, 2-for-two-kinds, and 3:1. Each offer goes to the whole table.
  - For each partner, P(accept) is estimated from the partner's own judgement of the trade, computed
    from their seat with a default persona:
    P = sigmoid((their gain − margin)/scale) × grudge × willingness.
    - The scale is wider for weaker players.
    - The grudge factor is 0.85^(times I robbed them), people only.
    - Willingness is (took + 1)/(predicted + 1) from this game's history, clamped to 0.2–1.5.
  - The value of an offer is the expected best taker across the table. The top 4 candidates are
    rescored with the full tradeGain for their top 2 partners.
- **Answers and counteroffers.**
  - Accept if the gain beats a tiny margin.
  - Otherwise counter with the deal that maximizes P(they take it) × my gain, among variations of
    their offer: one card fewer, a different card, one more card, or plain swaps. A counter needs
    P ≥ 0.25.
  - On my own offers it weighs every accept and counter, then confirms the best one or withdraws.
  - Counters add about +1 to +4 points; not significant on every table.
- **Hard rules (from a trade audit that judges every trade with the true hands):**
  - **Never hand the player on turn the win.** `winnow.js` estimates P(they reach the target this
    turn) with and without the trade: every order of up to 4 builds at their bank rates, a knight for
    Largest Army, and their hidden VP. It refuses, and filters counters, if the trade raises that by
    more than 1 point. This halved same-turn handed wins and was worth +10 points in max mode
    head-to-head.
  - **Never give a player what the bank would take for the same cards** (`bankBeats`): at an equal
    price the bank is better, because the partner gains too.
- **The trade advisor** (`evaluateTrade`) explains a trade's pros and cons with forecast build odds.
  It is meant for human assistance and is off in ranked games.

## 8. Opponent modeling and exploit resistance

- **Skill read (`opponents.js`).** It uses only costly signals, so it can't be gamed cheaply:
  - opening quality relative to the best available, and resource kinds;
  - bank trades worse than the player's rate;
  - cards lost to 7s.
  - The resulting rating maps to a logit offset in the win model (strong players are treated as bigger
    threats), capped at −0.75 to +0.5. Known ratings (ranked games) are shrunk 50% toward the read.
  - On a weak table this was worth +8 points, and +12.6 on a hard one.
  - Completed-trade balance was tested and dropped: it predicted nothing, and feeding the bot trades
    could fake a weak profile.
- **The attacker suite** (fisher, spammer, flooder, feeder, sandbag, griefer, roads, army, hoarder,
  random): none hurt the bot except the griefer. The griefer always robs SamBot and refuses its offers,
  and costs about 19 points, but it loses too, and a hard bot targeted the same way loses the same
  share. The `next` settings did better than the old bot against all ten (+11 to +17).
- **Standing requirement:** no cheap signal may change the bot's judgement. Anything that reads
  opponents must be tested with attackers before shipping.

## 9. Already tried: please don't re-propose these without a new angle

**Adopted (gain measured, paired):**

| Change | Gain |
|---|---|
| retrain on own games | +13 |
| forecast move choice (top 4, ½/½, 2 rounds) | +8.4 ±1.7 |
| action-card bonus 0.05 in that choice | +4.9 ±1.3 (max mode +5.8) |
| opening: finished drafts ½ general + ½ opening model | +3.3 to +4.9 |
| max-mode trading (pure win-probability, forecast-blended) | about +10 vs the human-like level 10 (52.5% vs 42.9% vs 3 hard, before `next`) |
| skill read | +8 to +12.6 on mixed tables |
| counteroffers | +1 to +10 depending on table |
| win-now trade refusal | +10 in max head-to-head |
| fast kernel | 8–10× speed, identical play |

**Tried, no gain or worse:**
- **Search.** Depth 4 on top of the forecast: −0.1 ±0.7. Depth 5: +2.5 before the forecast, but 750 ms
  at worst. A 60k node budget: +0.9 at double the time.
- **Forecast settings.** 3 rounds instead of 2: −0.1. Forecast weight 0.75: −2.0; 0.25: −0.3.
  8 candidates instead of 4: +0.5. A richer forecast (seats compete for spots, harbors gained): +0.8,
  not significant.
- **Forecast in other decisions.** For robber/steal: +0.4. For discards: −0.2.
- **Card bonus sizes.** 0.005: +1.3; 0.015: +2.9; 0.025: +4.2; 0.04: +5.2; 0.08: +5.0; 0.16: +3.4;
  always buying when it's among the top 4: +1.6. The bonus not overriding a city, settlement or road:
  +0.4, not significant.
- **Other root bonuses.** A road bonus: −0.6. A bank-trade bonus: −1.3.
- **Opening.**
  - A wider draft lookahead (10 first picks): −0.3.
  - The opening model alone: −0.8; as a correction on top of the general model: −0.8.
  - Forecast-scored openings, 8 rounds ahead: +2.5, but not additive with the opening model.
  - Opening by playouts at a small budget (0.1 s): +0.4.
  - Harbor synergy at the opening: no effect.
- **Trading.** 8 offer candidates through the forecast instead of 4: −0.4.
- **Modules.**
  - The opening model in the islands map and explorers: even or worse, so only the forecast choice is
    on there.
  - SamBot voting on caravans itself: 2–3 points worse; a bigger-bid version 4.5 worse.
  - A value for revealing fog tiles: nothing. Valuing the knights second opening as a city: nothing.
  - SamBot's own Extra Build search: worse at 6 players, 30% vs 37%; delegated to the heuristic bot.
- **Models.** An MLP evaluation: worse play despite better loss. A per-variant model (knights): no gain.
- **Style tilts vs base:** the cities tilt is at most slightly better; noleader and bully are worse.

**Measured ceilings, real but not yet usable in real time:**
- **Playouts through everyone's next two rounds** at each turn decision (24 playouts per move, real
  engine, the opponents' own policies, hidden cards re-dealt at random so no cheating):
  - +11.5 ±5.5 before the card bonus, at 0.5 s per decision;
  - the gain was as large with a *wrong* opponent model (+15.5), and hidden cards were not the limit;
  - on top of the current settings, +4.0 ±4.7: positive but not established;
  - a seventh of the work keeps only a third of the gain.
- **The opening by full playouts:** 64 per spot, 40 turns. +6.2 ±4.3, at 7.5 s per pick. The small
  budget gives nothing.

**Tried since round 1 (Dec 24 evening):**
- **Retraining the win model on the new bot's games, with or without new terms** (action-card kinds,
  settlement count): it *predicts winners better and plays worse*, in all 8 refits: −2 to −8 points over
  1,500 paired boards each. This is now the main open puzzle (section 14).
- Early stopping of forecasts that are clearly behind: the first rule lost 6 games and won none over
  3,500 paired boards, because forecasts look certain after 24 samples before the rare decisive dice
  come up. A rule chosen by replaying 48 candidates on the full forecasts of 10,000 games changes 1 move
  in 10,000 and keeps most of the saving. Lesson: low-sample forecasts are overconfident.
- **Opening by deep playouts, first numbers (57 boards):** choosing the first settlement by playouts is
  worth +5.3 ±1.5 points of win probability over the bot's own pick; the second settlement only +0.1 to
  +1.7. The fast model distilled from them recovers +1.5 ±1.1 so far.
- **Speed:** forecasts with fewer allocations plus early stopping give 23–30% less CPU per move, with
  identical games. Merged.

**Queued (being built now):**
- an offline opening-book generator that solves openings by deep playouts and distils them into the
  fast opening model, continuously, shipping only on a benchmark gain;
- a retrain with robber-exposure and stage-dependent production features;
- counter-to-counter offers, using a counter as proof of a price, and sequenced trades (pairs of trades
  that together complete a build);
- running the playout search off the main thread.

## 10. Known weaknesses

- **Knights module (about 30%) and explorers (about 24%) are barely above fair share.** Most module
  decisions there (knight actions, scenario moves) are delegated to the module's own heuristic bot,
  because SamBot has no model of those mechanics.
- **The special build variant gains least** (47.8%). The forecast knows nothing of building between
  turns.
- **6 players with paired turns:** the turn-order features treat the paired player as the one on turn;
  29.7% where the fair share is 17%.
- **Root-level corrections stand in for model flaws:** the action-card bonus is a patch for the model
  undervaluing cards; production is overvalued late; robber exposure is absent.
- **The forecast is crude:** no dev-card play, no trading, no robber, greedy fixed build order, and
  opponents build greedily rather than by their own policy.
- **No search through opponents' turns** in real time; only the forecast's greedy simulation.
- **The opening's first pick uses greedy replies,** not opponents' actual policies.
- **Trading:** only base resources, never module cards. One trade at a time, not sequences. Counters
  don't inform the next offer.
- **Bot-vs-bot only:** nothing has been measured against people yet. Humans trade more loosely, hold
  grudges, gang up on the leader, and make mistakes the bot could exploit. The skill read is only a
  start.

## 11. Constraints any idea must fit

1. **Latency:** about 300 ms worst case per move on a shared server; averages are now around 1 ms, so
   there's room. Heavier work is possible during setup, since people take seconds there, if it runs off
   the main thread (worker threads are an option). Offline compute is unlimited.
2. **Fair information:** no peeking at hidden hands or deck order. Playouts must re-deal hidden cards
   consistently with what's known.
3. **Exploit resistance:** no cheap action by an opponent may shift the bot's judgement. Anything
   reading opponents needs attacker tests.
4. **Plain JavaScript, no dependencies,** running in the browser and in Node. WebAssembly is possible:
   a C port of the search core ran 2–2.8× faster, but that speed bought no strength because depth adds
   nothing once the forecast is in.
5. **Measurement:** paired boards, at least 2,000–6,000 boards for effects of 2–5 points (the noise is
   about ±1.5–2 points at 4,000–6,000 boards). Tests run against 3 hard bots and against SamBot tables,
   plus the attacker suite before shipping.

## 12. How to test an idea (for whoever builds it)

- **Benchmark:** `node lab/web/bench.mjs SPECS GAMES [procs] [seed] [--variant NAME]`.
  - SPECS are comma-separated seats, e.g. `sam:10:::max,hard,hard,hard`.
  - The seat spec is `sam:level:style:persona:flags`. Flags include `max`, `noco`, `nowin`, `nonext`,
    `open=NAME`, `d4`, `k10`, `f2`, `m5`.
- **Trade audit:** `node lab/web/tradeaudit.mjs SPECS GAMES`.
- **Strategy experiment:** `node lab/web/strategies.mjs all 2000`.
- **Every expansion combination:** `node lab/web/sweep.mjs`.
- **Attackers:** `adv:fisher`, `adv:griefer`, and so on, as seats in bench.
- **Tests:** `node test/run.js`.
- **Source:** `shared/sambot/`, with `index.js` as the entry point. The research write-up with all 107
  paired tests is `lab/research/REPORT.md`.

## 13. What we'd like from you

Ideas we haven't tried, ranked by expected gain and cost. For each one, give the mechanism (why it
should help), roughly how to build it within the constraints above, how to measure it (what to pair
against, how many games), and what could go wrong, including how an opponent might exploit it. Ideas
that need no human data are best for now, since all testing is bot-vs-bot. Bold ideas are welcome,
for example new training targets, search methods that fit 300 ms, better use of the 4-player
political structure, or ways to model and exploit typical human mistakes safely.

---

## 14. Round 2: our response to your proposals

We received three sets of proposals. Thank you. Here is what we're doing with them, where our data
disagrees with an assumption, and what we'd most like you to think about next.

### Being built now, from your proposals

| Idea (proposed by several of you) | Why we're taking it |
|---|---|
| Special-build-aware forecast: a build step for every seat between turns, and "end turn, then special build" as a candidate | a mechanical blind spot in our weakest base-rule variant |
| `winnow` extended: buying a dev card and drawing a VP card; the next-turn win threat for every seat, not just the player on turn; a 2-turn horizon for trades | a real gap: it enumerates builds, a knight and *held* hidden VP, but not a fresh card purchase |
| Development cards valued by the unseen deck's composition, as a **replacement** for the flat +0.05 bonus (Monopoly yield from the card tracker, knight value from the army race, Road Building from the longest-road race) | the bonus is a patch; tested as a replacement, not on top |
| Pair-aware turn order for 6 players with paired turns | a known structural error |
| Adaptive forecast samples: more on the top two when they are close; stratified dice | we already use common random numbers and early stopping; stratification is untested |
| Rollouts only at close calls, capped by a work budget | the research agent's next item; matches the "measured ceiling" in section 9 |
| A module-action evaluator for knights and explorers that uses the module's heuristic as a candidate generator and scores its top 3–5 actions with short rollouts | our biggest variant hole |

### Where our data disagrees with an assumption

1. **"Opponent policy accuracy is the bottleneck."** The playout experiment (section 9) gained as much
   with a *wrong* opponent model (default SamBots standing in for hard bots: +15.5) as with the right one
   (+11.5). What helped was looking through the opponents' turns at all, not predicting them well. A
   learned opponent policy inside the forecast may still help, but the evidence points first at the
   forecast's *own* gaps: it never plays dev cards, never moves the robber, never trades.
2. **"Add features and retrain."** Every retrain on the current bot's games has played worse, even with
   better held-out log loss (section 9). Any idea that needs a retrain has to say why it would escape
   this. A residual fitted with the base weights frozen, as one of you suggested, is untested and on our list.
3. **"Trades ignore externalities."** Every trade is judged by the change in *my* win probability under
   a softmax over all seats, after the partner's follow-up builds in the forecast. So a trade that makes
   the partner (or anyone) much stronger already scores worse. What is missing is a third party
   benefiting *through a second trade*, and information leakage, which bots don't exploit but people might.
4. **"Use opponents' trade behaviour online."** This is deliberately limited: offers cost nothing, so
   any signal from them can be faked (section 8). Only costly signals move the bot's beliefs, and every
   effect is capped. A proposal here needs an argument for why an attacker can't cheaply steer it.
5. **"League training."** This is plausible, but it runs into point 2: self-play retraining currently
   hurts. A league is a different data mix for the same failing step.

### What we'd most like from round 2

1. **Why does a better-predicting model play worse?** Explain the mechanism and how to test it cheaply.
   Our guesses:
   - the search and forecast exploit the model's errors, and a sharper model has sharper, more
     exploitable errors;
   - distribution shift: the new bot reaches positions its training games never had;
   - log loss on positions is the wrong target for ranking moves;
   - the root corrections (the dev-card bonus, the ½/½ blend) were tuned to the old model's biases and
     now overcorrect.

   Which of these, or what else? What training target or procedure would make "better model" mean
   "better play"? We have a playout oracle that gives move-level labels: about 0.5 s per decision, with
   no cheating.
2. **Distilling the playout oracle into real-time play.** For openings we're distilling deep playouts
   into a fast model, continuously, gated on benchmarks. Should the same be done for turn decisions? If
   so, what is the target: a move-level Q residual, a correction to the ½/½ blend, or regret
   classification ("is this a decision where the bot is likely wrong")? And what are the features?
3. **The forecast's missing mechanics.** Dev-card play (knights moving the robber, Largest Army
   changing hands), robber placement, and trades between other seats. Which is worth the most, and how
   would you add it to a forecast that costs about 0.2 ms, without breaking common random numbers?
4. **Anything that should change because the opponents will be people.** The bot has been measured only
   against bots. What are cheap, safe ways to exploit predictable human tendencies (ganging up on the
   leader, loose trades, revenge robbing, holding cards too long)? Each needs a guard against an
   opponent faking that tendency.

As before: rank by expected gain and cost, give the mechanism, a build sketch, a measurement plan,
failure modes and exploit risks, and skip anything in sections 9 and 14 unless you bring a new angle.

---

## 15. Round 3 update

### Results since round 2

#### 1. The forecast now plays knights, the robber, Largest Army and action cards (shipped)

This was your top-ranked forecast mechanic.
- **Robber:** on a 7 or a knight, a seat moves the robber by a cheap rule: the hex that most hurts the others, weighted by their points, and never its own. It then steals one card drawn from the victim's hand. The blocked hex stops producing.
- **Knights:** a seat plays one before rolling, if the robber sits on its hex or the knight takes Largest Army. The +2 moves with it.
- **Other cards:** Monopoly, Year of Plenty and Road Building are played by simple rules.
- **Hidden cards:** opponents' unplayed cards are knights at the unseen deck's odds.
- **Common random numbers:** every new random draw is a stateless hash of (seed, sample, stream, seat, turn), so the dice stream and the paired comparisons survive.

All paired (same boards and dice in both arms), 95% intervals:

| Test | Boards | Result |
|---|---|---|
| shipped vs previous default, 3 hard bots | 4,000 | **+4.4 ±1.5** (63.7% vs 59.3%) |
| shipped vs previous default, max mode | 3,000 | **+5.3 ±1.9** (74.3% vs 69.1%) |
| knights, robber and army only, vs off | 4,000 | +1.9 ±1.4 |
| adding the other action cards on top | 4,000 | +0.6 ±1.2 (not significant) |
| vs off, at a table of two SamBots and a hard bot | 2,000 | +2.4 ±2.2 |

- **Robust against our attacker bots** (same seeds, 600 games each, new forecast minus old):
  - default play: griefer +3.9, army +1.2, fisher +3.5, feeder +1.5, sandbag +3.7, spammer +0.9;
  - max mode: griefer **+9.5**, army **+6.5**;
  - 6 players: +3.3.
- **Per-decision check by oracle playouts:** the new forecast roughly halved the bot's regret per decision, from 0.85 to 0.46 points of win probability.
- The flat dev-card bonus was retuned from 0.05 to 0.025. With the new forecast, bonus 0 vs 0.05 is −0.9 ±1.6, so the forecast now covers most of what the patch did.
- Cost: 0.35 ms per forecast (was 0.22). About 0.8 ms per move by default, 1.6 ms in max mode; worst move under 80 ms.

#### 2. The retrain puzzle: solved, mostly

Your diagnosis order worked.
- **Not overconfidence:** scaling the refit's weights by T = 0.9 / 0.75 / 0.6 recovered nothing (+0.2, +2.7, −4.1).
- **It was the dev-card bonus double counting.** The refit was trained on games where the bot already bought cards because of the bonus, so it learned their value: its hidden-card weight is 0.41, against 0.26 in the model in use. Adding +0.05 on top overshoots.

| Same settings for both models (1,500 paired boards each) | Refit | In use | Difference |
|---|---|---|---|
| bot as it is (bonus on) | 52.2% | 58.5% | −6.3 ±3.3 |
| **bonus off** | **57.7%** | 51.2% | **+6.5 ±3.3** |
| forecast choice and bonus off | 39.2% | 43.0% | −3.8 ±3.3 |
| everything off (plain search) | 34.3% | 41.6% | −7.3 ±3.3 |

- A refit with the bonus off is level with the current bot: −1.6 ±3.3 on fresh boards.
- **Still unexplained:** the refit is worse when the forecast choice is off (−3.8, −7.3), so it isn't simply a better model.
- **Closed:**
  - refits with the bonus retuned are level or slightly worse, never better: −1.6, −4.0, −2.5 and −1.1 over 1,500 boards each;
  - judged by playouts, a refit's picks are worth the same as the current model's (+0.03 ±0.12 points per decision);
  - its search value orders 78.2% of the oracle-clear move pairs correctly, against 79.4% for the model in use.

  **The win model is not what limits turn decisions.**

#### 3. More forecast samples buy nothing

Per root move, against the current 120 samples, 2,000 paired boards each:

| Samples | Difference | ms per move |
|---|---|---|
| 480 | −0.5 ±1.4 | 1.11 vs 0.67 |
| 60 | −0.2 ±1.4 | 0.58 vs 0.66 |
| 30 | −0.3 ±1.7 | 0.50 vs 0.58 |

Sampling noise does not limit the move choice; the forecast's value comes from what it corrects on average. So close-call sampling, stratified dice and two-stage allocation are dropped as strength items. The extra-compute budget should go to richer rollouts, which is what #1 did.

#### 4. A bias in our own test harness (a lesson, and a warning about earlier numbers)

- **The bias:** our head-to-head benchmark rotated seats cyclically, so the first-listed bot always sat directly before the second. A null test with two *identical* max-mode bots gave **46.8% vs 37.0%** (1,200 games): a 9.8-point artifact for the first-listed seat, probably because max mode trades so heavily with its neighbours.
- **The fix:** the seat order now reverses every other block of games. The null test then gave 41.4 vs 43.6.
- **The paired harness** (separate games on identical boards) was never affected; every number in sections 1–3 comes from it.
- **Earlier head-to-head numbers are suspect**, including some in your first briefing: "max with counteroffers vs without, 39.4% vs 29.6%", "max with the win-now check vs without, 47.5% vs 37.4%", and the skill-reading rows. Re-checks are running.

#### 5. Ideas that showed nothing when measured properly

Each ran on the same seeds, in separate games:
- **Win-now check v2:** adds buying a card and drawing a VP, and checks a partner who isn't on turn, at 2 points. +1.1 ±3.3 at a max-mode table; 0.0 against 3 hard bots. (Biased head-to-head had shown +10.7.)
- **Robber threat bonus:** steal from whoever could win next turn. +0.9 at a max-mode table. (Biased: +7.8.)
- **Calibrated hidden-VP belief:** a real miscalibration, but no playing gain. Measured on 56,000 card-holdings: an opponent's unplayed card is a VP card about 50% of the time right after purchase (deck share about 30%), rising to 83–86% after 6 idle turns. A two-parameter fit beats the old rule in likelihood on every table type. Playing gain: +0.3 at a max-mode table, −0.5 against 3 hard bots.
- **Special-build forecast** (seats build between turns in the forecast): +0.4 in max mode. (Biased: +6.4.)
- **Pair-aware turn order** at 5–6 players (who rolls next; paired phases in the forecast): −0.8 at 5 players, +2.8 ±4.4 at 6. (Biased: +9.3.)
- **Counteroffers in max mode:** re-checked on the paired harness, +0.3 ±2.2. Still harmless, but the old +9.8 was the artifact.

Five plausible, mechanically correct fixes each gained nothing. With the forecast and the search in place, local rule fixes that a careful player would call "obviously right" mostly don't move the win rate.

#### 6. Where the remaining mistakes are (oracle playouts, pre-fk bot vs 3 hard bots)

- Playing the bot's best 4 moves out with playouts is worth +0.85 ±0.19 points of win probability per decision.
- **Bank-trade choices carry about half of that regret:** which trade 22%, trade vs card 10%, trade vs road 9%, trade vs pass 8%. Then road vs pass 17%, which road 6%, card vs build 13%.
- It isn't only close calls: decisions with a top-2 margin over 0.05 still carry 9% of the regret.
- **The forecast rates "end the turn" too high relative to spending, more so with a big hand:** by 1.5 points at 5–7 cards, 2 at 8–10, 8 at 11+.
- **The flat card bonus is wrong by situation:**

| Situation | Oracle value of buying a card | What the bot's score said |
|---|---|---|
| the next knight takes or keeps the army, no card in hand | +9.0 ±2.3 | +3.2 |
| I hold the army and rivals are 2+ behind | about −1.4 | +3.4 |
| 2–3 knights short, already holding a card | about 0 | +2.4 to +4.5 |

- **Root correction terms:** 25 situational terms fitted on oracle pairs give +0.12 ±0.08 points per decision held out, against the 0.85 ceiling. A first cut.
- **A gate for when to spend playouts:** AUC 0.63, only slightly better than spending equally everywhere.
- **The dataset reproduces game benchmarks** (it recovers the tuned blend 0.5 and bonus 0.05 as best for that bot). So root settings can now be tuned in 12 minutes instead of thousands of games.

#### 7. Human data: almost none is publicly available

- The large colonist.io dataset (about 44,000 games) was withdrawn after a takedown; we didn't use derived copies.
- What exists legally:
  - the STAC corpus: 45 human games with full logs, including about 585 formal trade offers and their answers, and chat (non-commercial license);
  - a 60-game state/action dump from the same project;
  - small aggregate datasets.
- Published aggregates from the withdrawn set, which are correlations only:
  - pick-order win rates 24.9–25.2%;
  - the VP leader at the halfway point wins only 34%;
  - ore and grain are net acquired through trades, lumber and wool net given away;
  - 1–2 knights played correlates with lower win rates than 0, while 3 or more with Largest Army correlates with about 52%.
- Human-like testing therefore remains bot-proxy only.

### Where things stand

- **Strength against 3 hard bots:** about 64 to 65% by default, about 75 to 77% in max mode, on the paired harness. A level moves by a point or two with the set of boards.
- **Shipped on 12/24 after the results above.** Each row is the change against the bot just before it, paired, 95% intervals:

| Change | 3 hard bots | A SamBot and 2 hard bots | Max mode, 3 hard bots |
|---|---|---|---|
| Root corrections: 36 situational terms fitted on oracle playouts, added to a move's score at the root, capped at 6 points | **+1.1 ±0.8** (16,000 boards) | +2.5 ±1.6 (4,000) | +2.5 ±1.6 (3,000) |
| Forced win on my own turn: an exact search for builds and bank trades that reach the target this turn | **+1.1 ±0.2** (8,000) | +1.0 ±0.3 (4,000) | +0.9 ±0.3 (3,000) |
| Opening book: a model of opening spots fitted on playouts of 1,232 opening picks on 214 boards | **+1.2 ±1.0** (8,000) | +1.8 ±1.4 (4,000) | +0.9 ±1.4 (3,000) |

  - **Root corrections:** more than half of the gain is four terms that play Road Building, Year of Plenty and Monopoly instead of holding them. Held out, they recover +0.12 ±0.04 of the 0.43 regret per decision.
  - **Forced win:** the turn search counts every bank trade as a move, so "trade, trade, trade, city" was beyond its 3 moves. Of 8,000 games, 92 were won only with the rule and none only without it.
  - **Opening book:** on the bot of the early afternoon it gained +2.0 ±0.9 against 3 hard bots and +0.9 ±0.8 against three copies of itself (10,000 fresh boards each). It is used in the base game at 3 to 6 players: +0.9 ±0.8 at 3 players, +2.5 ±1.9 at 5, +2.4 ±1.9 at 6.
  - Attacker bots gained nothing from any of the three.
- **Regret left per turn decision** (oracle playouts, with the corrections): +0.23 ±0.09 points. The largest shares are which road 26%, which bank trade 22%, and road or pass 20%.
- **Speed:** about 0.5 ms per move by default and 1.0 ms in max mode; the worst move is under 100 ms of CPU.
- **Weakest areas:** the knights and explorers modules (a dedicated agent is working on module-decision rollouts), special build, and 6 players.

### Questions for round 3

1. **Bank trades and passing.** Half the remaining regret is which bank trade to make, and whether to trade, build or pass, and the forecast overvalues passing with a big hand. What model of a bank trade's value would fix this? For example: the forecast doesn't plan builds two turns ahead, so it can't see that a trade sets up a city next turn. And what cheap features would a correction term need?
2. **The refit is worse without the forecast choice.** A refit with the bonus off matches the current bot with the full stack, but loses 4–7 points under plain search or without the forecast choice. What does that say about what the refit learned? What would you test?
3. **What next for the forecast?** It now plays cards, the robber and the army race, for +4.4 to +5.3. Ideas so far:
   - opponents' robber choice by the model's leader instead of by most points;
   - placing settlements and roads by contest, where seats compete for the same spot;
   - a crude trade step;
   - a longer horizon now that it's richer (3 rounds gave nothing before the card mechanics).

   Rank these, or propose better.
4. **The hidden-VP belief was badly miscalibrated, yet fixing it changed nothing.** Why might a large input error not matter for play? Is there a decision where it *should* matter (for example the final turns, or trade refusals near the end) that we should test in isolation?
5. **Harness hygiene.** Our biggest error this round was a test-harness bias. What other systematic biases should a Catan bot benchmark guard against? For example seat order, shared random streams, nondeterminism, opponents that adapt to the tested bot, or table composition.
6. **People.** With essentially no human data, what is the most informative *small* human experiment we could run once the bot is live on the site (a handful of friends)? What should we log so it pays off?

---

## 16. Round 4 update

### Results since round 3

#### 1. Your bank-trade, pass and road proposals: flat

Measured on the current bot (with the 36 root corrections, the forced-win check and the opening book).

- **Regret re-measured first**, as one of you asked: 360 games, 4,040 decisions, **+0.27 ±0.10 points
  of win probability per decision**. Shares: which road 32%, road or pass 19%, which bank trade 15%
  (the 26/20/22% split you saw was on the older bot).
- **"Bank trades, then build" as one root candidate** (the cheapest trade chain to each affordable
  build, so it no longer uses up search depth):

| Version | Paired result |
|---|---|
| any number of trades, any build | +0.4 ±1.1 (4,000 boards) |
| 2+ trades only | -0.2 ±0.4 |
| city, settlement or card only | +0.9 ±0.9 (4,000), then -0.1 ±0.6 on 8,000 fresh boards |
| roads only | -0.7 ±0.9 |

- **Correction features** fitted on oracle pairs, model frozen, capped, on a held-out board set: discard
  EV saved, a flag for a hand going from 8+ to 7 or less, cards short of each build, trades to the best
  build, trade waste, road-contest urgency, opens/nears a spot, Longest Road. With ablations and hand
  strata (≤4, 5–7, 8–10, 11+): **-0.01 ±0.03 per decision out of sample**. Refitting the 36 installed
  terms on the new data also gives 0.00. **The root corrections look saturated**: the remaining regret
  is not explained by any cheap feature we or you could name.

#### 2. Opponent about to win: little to gain

- **Upper bound with true hands and hidden VP cards** (800 games, offline): in 51 of 286 losses the
  winner already held a sure winning line at the end of SamBot's last turn. SamBot had a lever in only
  about 13 of them (Longest Road within 1 in 9, a playable knight in 4).
- **A threat rule** (take Longest Road or Largest Army, rob or steal from the threatening seat, found by
  running the forced-win search from their seat): -0.1 ±0.1, with 99% of games identical. Dropped.

#### 3. Shipped: win offers (+0.8 to +1.2)

When one card from another player completes a winning line this turn, SamBot offers exactly that trade
to the table (at most 3 a turn) and confirms any taker whose deal wins. The normal offer logic missed
it: it asks whether a player like SamBot would accept, and that player refuses a leader at 8+ points.

| Table | Paired result |
|---|---|
| 3 hard bots | +1.2 ±0.2 and +0.8 ±0.2 (8,000 boards each; 99 games won only with it, 0 only without) |
| a SamBot and 2 hard bots | +1.3 ±0.4 (4,000) |
| max mode, 3 hard bots | +0.6 ±0.3 (3,000) |

No attacker gained. Most of the gain is against the hard bot, which takes any trade giving it a card it
needs; SamBot opponents refuse these offers.

#### 4. Harness: two more fixes (one was a real bias)

- **A replayed board reused SamBot's memory.** One of our two paired tools played seed g with version A,
  then with version B, in the same process. SamBot recognises a game by a fingerprint of the board, so in
  B's game it matched A's game and reused A's memory (card tracker, offers already made, opponent reads).
  **Identical bots came out 4 to 10 points apart.** Every lab game now gets its own id, and replays are
  identical. Our other paired tool runs arms in separate processes and was not affected; the installs
  above (root corrections, forced win, opening book, win offers) were measured with it. The knights and
  explorers module results were measured with the affected tool and are being re-checked.
- **Dice keyed by turn.** The engine's luck (dice, steals, module dice) now comes from a stream keyed by
  seed, turn, move type and count, not the stream the bots draw from. A turn's roll is the same in both
  arms even after the bots choose differently. Paired intervals shrank by about 8%. (This was one of
  your round-3 suggestions.)

#### 5. Still running

On the fixed harness, 2,000 paired boards each: the forecast's robber targeting the leader by visible
plus expected hidden points, or by the win model's chance; a third forecast round now that the forecast
plays cards; a 50/50 blend of the in-use and refit win models.

### Where things stand

- **Strength:** about 65 to 67% against 3 hard bots by default (fair share 25%), about 77% in max mode.
  Against Catanatron's AlphaBeta, about 66% (61% when SamBot sees only what a card counter could).
- **Regret left:** +0.27 ±0.10 per turn decision, spread over road choice, road-or-pass and bank trades,
  and not captured by any cheap correction feature.
- **Speed:** about 0.6 ms per move, worst move under 100 ms.
- **Weakest areas:** 6 players, special build, and the module variants (results being re-checked).

### Questions for round 4

1. **Root corrections are saturated, yet regret remains.** Every cheap feature for road choice and bank
   trades is flat out of sample. What does that suggest the remaining regret *is*? Noise in the oracle
   playouts themselves, decisions only a deeper search can get right, or something structural in how the
   forecast plays roads? How would you tell those apart cheaply?
2. **Which road** is now the biggest share (32%). The forecast's greedy road step builds toward the best
   spot. What would a better road model look like that is cheap enough for 120 samples × 4 candidates?
3. **Where is the next +3?** Gains now come in +1 steps. If you had to find +3 against 3 hard bots, or
   +3 against copies of SamBot, where would you look, given everything tried?
4. **Against people.** Win offers work on bots that take any helpful trade. What is the human analogue:
   offers that people accept although they shouldn't, and that a bot can find safely?
5. **Harness.** Given the two biases we found (seat order, and memory carried over between replays), what
   other carry-over or leakage would you check for in a bot that keeps per-game memory?

---

## 17. Round 5 update

This continues the briefings you already have; only what's new since your round-4 answers is here.
Four of five of you put a road layer in the forecast first. We built it; it was flat. The gains this
round came from trade offers instead.

### Results since round 4

#### 1. Your forecast proposals: all flat

Each was measured paired against the bot just before it, 95% intervals.

| Idea | Paired result |
|---|---|
| Road layer in the forecast: distance rule, edge claims, Longest Road race, roads aimed at Longest Road (5 strengths) | +0.1 to +0.7 at 4,000 boards; the best one on 8,000 fresh boards +0.1 ±0.6; at 6 players -0.1 ±1.5; at a SamBot table +0.7 ±0.9 |
| Forecast builder that pays with its most-spare cards | +0.3 ±0.3 |
| ... and saves for its next build | +0.3 ±0.5 (8,000 fresh); 0.0 ±0.8 at a SamBot table |
| Every seat saves | +0.3 ±0.7 |
| Road layer plus builder | +0.7 ±0.7 (8,000) |
| Continuation-policy split (4 policies × 30 samples) | +0.3 ±1.2 |
| Forecast's robber aimed at visible plus expected hidden points | +0.7 ±1.0 (2,000) |
| ... or at the win model's chance | +0.5 ±1.3 |
| A third forecast round | -0.8 ±1.6 |
| 50/50 blend of the in-use and refit win models | +1.2 ±2.4 (2,000; not significant) |

Why the road layer did nothing: the Longest Road award changed hands in only about 0.2% of forecast
samples. The forecast's two rounds are too short for a road race to resolve.

#### 2. Shipped: more offers in default mode (+7.3 against hard bots, +2 to +4 at SamBot tables)

Before, the default bot made at most one offer a turn, and only one that a player like SamBot would
accept. Now it makes up to 5 a turn. Offers a player like it would accept come first; when none of
those pays, it makes the offer best for itself alone. It never repeats the next turn an offer it made
this turn.

| Version (paired, 95%) | vs 3 hard bots | at a table of 4 SamBots |
|---|---|---|
| best-for-me only, 1 a turn | -3.9 ±1.7 | — |
| best-for-me only, 3 a turn | +6.5 ±1.2 (8,000 fresh) | -0.4 ±1.7 |
| best-for-me only, 8 a turn | +14.1 | — |
| 3 screened offers | +3.6 ±1.1 (8,000 fresh) | +3.0 ±1.5 |
| **hybrid, 3 a turn (m9, shipped)** | **+7.3 ±1.2** (8,000) | **+2.3 ±1.7** |
| **hybrid, 5 a turn (m9b, shipped), vs m9** | **+1.2 ±1.0** | **+1.7 ±1.5** |

- At 2 SamBots + 2 hard bots: m9 +9.7 ±1.8; m9b over m9, +2.5 ±1.7. At a 3-player table of SamBots,
  m9 +1.3 ±1.9.
- Max mode is unaffected (it has its own offer logic). Six attacker bots (spammer, griefer, fisher,
  feeder, flooder, hoarder) gained nothing.
- **Most of the gain against hard bots is their readiness to accept.** Only a part carries to tables
  of SamBots, and we have no human data to say how much carries to people.
- A real bug turned up on the way: SamBot sometimes sent a 9th offer in a turn, over the engine's cap
  of 8. This was illegal, and it made one of the tests fail about 1 run in 3. Fixed.

#### 3. Also tried on the endgame and in max mode

| Idea | Paired result |
|---|---|
| Endgame (m8, shipped on top of last round's win offers): up to 7 win offers a turn asking up to 3 cards; robber, victim and knight valued by the chance the steal wins this turn | +1.2 ±0.2 vs hard; +1.1 ±0.4 at a SamBot table; +0.7 ±0.3 in max mode |
| Discards that keep a winning line | +0.1 ±0.1 (6 games won only with it, 0 only without); not shipped |
| A cost for crossing to target−2 public points | null |
| Max mode: a floor on predicted acceptance | -0.4 / -0.5 |
| Max mode: 6 offers a turn instead of 4 | +1.8 ±1.5 vs hard; +1.4 ±1.7 at 4 SamBots (a candidate) |

#### 4. Regret re-measured on the new bot

240 games, 2,644 decisions: **+0.33 ±0.13 points of win probability per decision** (it was 0.27 ±0.10
on the older bot; the two overlap).

| Kind of decision | Share of regret |
|---|---|
| road or pass | 26.5% |
| which build (road or settlement) | 16.3% |
| which bank trade | 15.3% |
| which road | 14.2% |
| play a card or pass | 11.3% |
| bank trade or road | 9.0% |

- Roads, in some form, are still over half.
- **Split-half reliability of the oracle is 0.79**, so the regret is real, not playout noise.
- On road-versus-road pairs the forecast orders moves *worse* than the plain search: 0.81 agreement with
  the oracle against 0.85.

#### 5. Confirmations and harness

- **Fresh-seed re-checks of three earlier installs** (a statistician among you asked): opening book at
  3 players +1.2 ±1.5; root corrections at a SamBot table +0.4 ±1.7; root corrections in max mode
  +0.6 ±1.5. All positive; none significant on its own.
- **Module play re-checked on the fixed harness** (1,500 paired boards): knights +4.5 ±2.1, explorers
  +4.9 ±2.7. It holds.
- **Flags placed in the wrong field were silently ignored.** Two lab specs put a flag in the persona
  slot; both arms were the same bot. The lab now rejects an unknown persona or style. One check tool
  had run "max mode" as the default bot this way for weeks; fixed.
- Every result file now records git hashes (with a dirty flag), code hashes and the worker count.

#### 6. Running now

- **The new offers, win offers and forced-win check in module games.** All of these are off in module
  games today: they ship only where the knight forecast is on, which is the base game. Being measured
  on 6 variants (islands, fog, knights, explorers, events, rivers).
- Max mode against the new default bot: since default mode gained +9 this round and max mode didn't,
  the gap between them may have closed.

### Where things stand

- **Strength:** level 10 against 3 hard bots about 75% (a fair share is 25%). Max mode was 77% before
  this round's default-mode gains.
- **Regret left:** +0.33 per decision, mostly road choices, and not captured by any cheap feature or by
  a road layer in the forecast.
- **Speed:** about 0.6 ms per move; worst move about 150 ms under load.
- **Weakest areas:** module games (none of this round's or last round's endgame and offer work applies
  there yet), 6 players, and play against people (no human data).

### Questions for round 5

1. **Roads, again.** A road layer in the forecast was flat because road races don't resolve in two
   rounds. The forecast orders road pairs worse than plain search. So what *would* value a road
   correctly? A longer horizon only for roads, a learned "road option value", something about blocking?
   It must be cheap enough to run on 4 candidates.
2. **Offers against people.** The offer gain is largest against bots that accept readily. Which offers
   do people accept, though they shouldn't, that a bot can make safely and without flooding them (5 a
   turn is the current cap)? How would you test that without human games?
3. **Self-play tables.** Gains against SamBot copies are the smallest (+1 to +3) and the hardest to
   find. Where is the next +3 at a table of four SamBots?
4. **Module games.** SamBot plays the 13 module variants with a weaker toolkit (no knight forecast, no
   root corrections, no endgame offers). Which piece is worth porting first, and what is specific to
   modules (ships, fog, knights, events) that a base-game bot misses?
5. **Anything structural** we haven't asked about: given everything tried in sections 9, 15 and 16 and
   here, what would you try that is unlike all of it?

## 18. Round 6 update

This continues the briefings you already have; only what's new since your round-5 answers is here.
The round-5 base-game ideas were all flat. The gains came from turning on, in the 13 module
variants, the trade and endgame pieces that were base-game only.

### Results since round 5

All paired, 95% intervals, against 3 hard bots unless stated.

#### 1. Your base-game proposals: flat

| Idea | Paired result |
|---|---|
| Fix the 5–8 player turn-order bug in the features (code audit) | 4p identical; 6p +0.3 ±1.3 and −0.5 ±1.5 (two strengths); 5p −0.1 ±1.1 and −0.8 ±1.3 |
| Root candidates of different kinds instead of 4 versions of one move | 0.0 ±0.7; at 4 SamBots +0.5 ±0.9 (4,000 each) |
| Offer only when P(partner holds the cards) ≥ 25% | −1.0 ±1.4; at 4 SamBots −0.5 ±1.5 |
| Ceiling of that idea: offers with the true hands visible | +0.9 ±1.9 |
| Road weights set to zero (two-roads-out spot −0.38, and with one-road-out) | −0.3 ±1.3 and +0.1 ±1.6; at a SamBot table −1.1 ±1.7 |
| "Robbed" weight halved | 0.0 ±1.2; at a SamBot table +0.5 ±1.9 |

The bug fix ships off: it doesn't change play. Card holdings are already estimated well enough that
true hands add under 1 point in the base game.

#### 2. Shipped: trade and endgame play in module games (+5 to +16)

Last round's offers (up to 5 a turn), win offers, win steal and forced-win check were on only where
the knight forecast was on, which is the base game. Now they run in every module game.

| Variant | Offers alone | All four |
|---|---|---|
| sea (islands) | +9.9 | +11.0 |
| fog | +11.6 | +13.8 |
| knights | +9.3 | +11.6 |
| explorers | +5.4 | +6.6 |
| events | +13.1 | +15.3 |
| rivers | +13.4 | +15.6 |
| fishing / caravans / raids / wagons | — | +11.4 / +13.8 / +12.6 / +8.9 |

All 11 combinations of modules tested were positive (+3.4 to +15.8). The base game is unchanged.

Also shipped for modules, smaller:
- The knight forecast in events, fishing, rivers, caravans and their combinations: pooled +2.1 ±1.1.
- The card tracker counts knights-mode commodities separately (+1.5 ±2.7) and charges module purchases
  and payments (explorers +1.8, rivers +1.2). Tracking errors fell about 10× in explorers.

Flat in modules: a wagon route planner (+1.0 ±3.5); a cap on offer search time in islands (−1.9).
Knowing true hands in knights would be worth +6.4 ±4.0 there: the tracker still loses cards to
module effects it doesn't see.

#### 3. Max mode ("Expert")

Default mode gained about +9 last round; max mode, which has its own offer logic, gained nothing.

| Idea | Paired result |
|---|---|
| **Max mode falls back to default-mode offers when its forecast offer finds none (shipped)** | **+3.5 ±1.9**; at 2 SamBots + hard +0.3 ±2.3 |
| Max mode uses default-mode offers only | +0.5 ±2.2 |
| Default-mode offers first, forecast offers as fallback | −0.3 ±2.2 (vs the shipped version) |
| Search depth 4 instead of 3 | +0.1 ±1.4 |
| Search width 20 instead of 10 | 0.0 ±0.3 |
| 400 forecast samples instead of 120 | +1.1 ±1.4 |

**More compute doesn't help.** Moves take about 2 ms against a 300 ms budget, and depth, width and
samples are all flat. The limit is the evaluation, not the search.

#### 4. Level ladder rebuilt

The trading gains reached levels 7–9 (the full bot with a share of random decisions; trades aren't
randomized) and widened the step from level 6 to 7 to +183. New random-decision shares are 100%, 76%
and 35%. Ratings from two 4,000-game calibrations (hard = 1500):

| 5 | 6 | 7 | 8 | 9 | 10 ("Hard") | max ("Expert") |
|---|---|---|---|---|---|---|
| 1225 | 1306 | 1392 | 1478 | 1598 | 1696 | 1738 |

Repeat calibrations of the same bots differ by up to 35 points, so steps are good to about ±30.

#### 5. Running now

- **Tuning on wins (SPSA)**, as one of you proposed: 23 parameters (road, expansion and hand weights,
  root corrections, dev-card bias, residual cap), 400 paired boards per step, alternating 3 hard bots
  and 3 SamBots.
- Module work: a phantom dev deck, ships in the forecast, re-gating the knight forecast for islands
  and explorers, consistency flags, and checks at SamBot tables.

### Where things stand

- **Strength:** level 10 wins about 76% of games against 3 hard bots, and max mode about 80%. A fair
  share is 25%.
- **Regret left:** +0.33 points per decision, over half of it road choices.
- **Speed:** about 0.7 ms per move in the base game. Worst move about 270 ms in islands, from the
  offer searches.
- **Weakest areas:** play against people (still no human data), tables of SamBots (gains there are
  +0 to +3), 6 players.

### Questions for round 6

1. **The evaluation is the limit.** More search is flat, refits that predict better play worse, and
   road weights set to zero change nothing. What would change the evaluation's *move ordering* in road
   decisions, if neither features nor forecast rounds do?
2. **Gains don't carry to SamBot tables.** Nearly every recent win is large against hard bots and small
   or nothing against copies of SamBot. Is that a ceiling of self-play (copies cancel out), or is there
   a class of idea that wins against strong, similar opponents?
3. **People.** With no human games, what is the cheapest credible stand-in for how a person accepts
   an offer, places a robber, or plays a knight? What would you build so the next 10 ideas can be
   checked against it?
4. **Module games.** Knowing true hands is worth +6.4 in knights, against under 1 point in the base
   game. Which module effects hide cards from the tracker, and what else in modules does a base-game
   bot misjudge?
5. **Anything structural** unlike everything in sections 1–18 of the full briefing.
