# poe1-crafter

Estimates how many crafting actions (and how much currency) it costs to
craft a specific item in Path of Exile 1, and scans a catalog of candidate
crafts to find which ones are actually worth doing.

Inspired by Denny Britz's [*Solving Path of Exile item crafting with
Reinforcement Learning*](https://dennybritz.com/posts/poe-crafting/), which
frames PoE crafting as a model-based RL problem: states are "what's on the
item right now", actions are the currency orbs, and the optimal policy is
whatever minimizes expected cost to reach a target. This project uses the
same framing (a Markov Decision Process solved for its optimal policy)
built on top of the real, current game data rather than a toy model.

## What it actually does

1. **Loads the real affix pool.** [RePoE](https://github.com/brather1ng/RePoE)
   mirrors Path of Exile's mod data (spawn weights, tags, tiers, essences,
   fossils) straight out of the game client. `data/repoe/*.json` is a
   snapshot of it, checked into this repo so the model doesn't depend on
   any particular network access to run.
2. **Builds a Markov Decision Process per (base item, target mods).**
   States track which target mods are locked in, which are permanently
   blocked (their mod group got used by something else), and how many
   affix slots are filled. Actions are the classic currency items
   (Transmutation, Alteration, Augmentation, Regal, Exalted, Chaos,
   Alchemy, targeted Essences). Transition probabilities come from the
   real per-mod spawn weights, not guesses.
3. **Solves it exactly.** `markov.py` implements both value iteration and
   policy iteration for finite MDPs / absorbing Markov chains. The solver
   automatically discovers which strategy is cheapest for a given item and
   target -- it isn't told "use alt-regal" or "use chaos spam", it finds
   whichever mix is actually optimal, including strategies that blend
   several currencies.
4. **Cross-checks itself with Monte Carlo simulation.** The MDP uses one
   documented approximation (see below); `simulate.py` plays out the
   discovered policy against literal weighted-without-replacement rolls
   over the real mod pool, so the analytical answer can be checked against
   ground truth.
5. **Turns cost into profit.** `scan.py` combines expected crafting cost
   with a price book (poe.ninja currency/essence prices, or a hand-entered
   market estimate for the finished item) to rank a catalog of candidate
   crafts by expected profit.

## Install

```
pip install -e .
```

## Usage

Solve one item:

```
poe1craft craft "Agate Amulet" --ilvl 85 \
    --prefix IncreasedLife:4 --suffix IncreasedCastSpeed:2
```

```
Agate Amulet (ilvl 85)
  target: IncreasedLife (top 4) [prefix] -> ['IncreasedLife5', 'IncreasedLife6', 'IncreasedLife7', 'IncreasedLife8']
  target: IncreasedCastSpeed (top 2) [suffix] -> ['IncreasedCastSpeed3', 'IncreasedCastSpeed4']
  expected currency cost: 35.632 chaos-equivalent
  expected steps (currency uses): 1775.336
  first action: Orb of Transmutation
```

`--prefix GROUP:N` / `--suffix GROUP:N` accept the top `N` tiers of a mod
group (`N` defaults to 1, i.e. "only the single best roll"). Widening `N`
is often the single biggest lever on cost -- see the scan output below.

Scan a catalog of candidate crafts for profit:

```
poe1craft scan --recipes data/recipes.json --prices data/sample_prices.json
```

```
recipe                                                             cost    steps     sell    profit     roi
-----------------------------------------------------------------------------------------------------------
Conjurer Boots: Intelligence (T1) + ColdResistance (T1)           14.66    22.50    20.00     +5.34 +36.4%
Lapis Amulet: Strength (T4) + IncreasedEnergyShield (T8)           4.39   188.47     1.50     -2.89 -65.9%
Agate Amulet: SpellDamage (T1) + IncreasedEnergyShield (T2)      186.85   223.00     1.00   -185.85 -99.5%
Two-Stone Ring: Intelligence (T1) + IncreasedAccuracy (T1) + IncreasedEnergyShield (T2) + LightningResistance (T3) 20905.90 20172.25   203.40 -20702.50 -99.0%
...
```

(this recipe catalog is generated from real endgame characters' gear with
*real trade-listing sell prices*, see
[Generating recipes from real characters](#generating-recipes-from-real-characters)
below. Only 1 of these 8 recipes is actually profitable -- with real
prices, most "inspired by a real character's item" combos turn out
*cheaper to just buy on trade* than to self-craft, which the sell-price
heuristic this catalog used before didn't reveal. The Two-Stone Ring
is the other interesting case: it's a 4-target combo, and only 3 people
are currently selling one -- stacking a 4th required mod compounds the
odds against self-crafting it fast, and the real market agrees it's rare.)

Run the test suite:

```
pip install -e ".[dev]"
pytest
```

## GUI

A local web GUI wraps the same `craft`/`scan` logic behind a browser
interface -- no data leaves your machine, it's just a thin frontend over
the same solver.

```
pip install -e ".[web]"
poe1craft serve
```

Then open <http://127.0.0.1:5000>. Two tabs:

- **Craft Calculator** -- pick a base item and item level, add prefix/suffix
  target mod groups (the tier dropdown/count updates from the real affix
  pool as you type), hit Solve. Same output as `poe1craft craft`.
- **Profit Scanner** -- shows `data/recipes.json` ranked by expected
  profit (click column headers to re-sort), plus a form to price your own
  ad-hoc recipe against the same base-item/target-mod picker without
  editing the JSON file.

Both pages show a warning badge when the active price data is the
illustrative sample rather than a real snapshot. `--prices`/`--recipes`
point `serve` at alternate files the same way the CLI's flags do; `--host`/
`--port` control the bind address (default `127.0.0.1:5000`, local-only).

This is Flask's built-in development server -- fine for personal/local
use, not meant to be exposed to the internet as-is.

## The model, precisely

### States and actions

A state is `(matched, blocked, rarity, n_prefix, n_suffix)`:

- `matched`: which target mods are currently on the item.
- `blocked`: which targets can *never* be hit without a full reroll,
  because a different mod from the same (mutually-exclusive) mod group is
  already occupying that slot.
- `rarity`, `n_prefix`, `n_suffix`: the item's current rarity and how many
  prefix/suffix slots are filled (matched + blocked + unrelated "junk"
  mods).

Actions are Transmutation, Alteration, Augmentation, Regal, Exalted,
Chaos, Alchemy, and one action per Essence that forces a mod matching one
of the targets. Each action's transition probabilities are computed from
the real spawn-weight pool for the specific base item and item level (see
`affix_pool.py` -- it reproduces the game's actual "walk `spawn_weights` in
order, first tag match wins" rule, plus the `generation_weights`
percentage-multiplier rule used for e.g. attack/caster hybrid mods).

### Solving it

`markov.py` implements two solvers for this class of MDP (a
"stochastic shortest path" problem -- non-negative costs, an absorbing set
you're trying to reach cheaply):

- **`value_iteration`**: the textbook synchronous fixed-point sweep,
  `V(s) = min_a [cost(s,a) + sum_s' P(s'|s,a) V(s')]`. Simple and always
  correct, but its convergence rate degrades badly when the optimal policy
  involves any low-probability event (e.g. a single tier-1 mod out of a
  hundred-plus pool) -- it can need hundreds of thousands of iterations.
- **`policy_iteration`**: alternates an *exact* linear solve of the current
  policy's expected cost (`evaluate_policy`, via the standard absorbing
  Markov chain identity `(I - Q) x = c`) with a greedy one-step
  improvement, until the policy stops changing. This is what `solve()`
  actually uses -- it converges in a handful of iterations regardless of
  how rare the target combo is, because each step solves exactly rather
  than slowly relaxing toward the answer.

`solve()` seeds policy iteration with a policy that's provably *proper*
(reaches the goal with probability 1 from every state): always fully
reroll (Alchemy from a normal item, Chaos from a rare, and critically
**Regal** -- not Alteration -- from a magic item, since Alteration re-rolls
a magic item but never promotes it to rare, so a policy built around it
would trap every magic state in a rarity-locked cycle that never reaches
absorption).

### What's exact vs. approximate

Exact, straight from RePoE:

- Which mods can spawn on a given base item at a given item level.
- Their relative spawn weights (including the hybrid-mod
  `generation_weights` multiplier, using the item's *static* tags).
- Mod group mutual exclusivity, essence forced mods, prefix/suffix
  classification.

One documented approximation, isolated to `strategies.py`'s multi-draw
combinatorics: when a multi-mod roll (e.g. 3 prefix draws from a Chaos
Orb) draws a "junk" (non-target) mod, later draws in that same roll treat
the junk pool as undepleted, rather than exactly removing that one
mod's weight. This is because real PoE pools have many small-weight junk
mods, not one big one, so removing any single one barely moves the total
-- `simulate.py`'s Monte Carlo cross-check (which *does* sample exactly,
without replacement, over the real pool) confirms this tracks within
noise for realistic pools (see `tests/test_simulate.py`), and diverges
only in adversarial synthetic cases with one dominant junk mod that don't
occur in the real data.

One more approximation, isolated to `constants.py`: *how many* affixes a
freshly rolled magic/rare item gets is engine-internal RNG that isn't in
the public data dump. The values there are commonly-cited community
approximations, not verified GGG source -- swap them out if you have
better data. Everything that *is* certain (2-affix magic items are always
exactly 1 prefix + 1 suffix, rares cap at 3/3) is treated as fact, not a
tunable.

### Known limitations

- Orb of Annulment and Orb of Scouring aren't modeled as actions (they're
  situational refinements on the core loop, not usually cost-optimal on
  their own).
- Multimod / veiled chaos / Harvest reforge / influence-exclusive fossils
  aren't modeled. The action set covers the classic currency-only crafting
  loop, which is already enough to show large, real cost differences
  between strategies and targets.
- Dynamic hybrid-mod tags (`adds_tags`, e.g. "has_caster_mod") are only
  applied via each mod's *static* base-item tags in the analytical engine,
  not tracked live as mods get added mid-roll. `simulate.py`'s Monte Carlo
  path *does* track this correctly, since it actually samples mods one at
  a time.

## Data sources

- **Affix pool, essences, fossils**: [RePoE](https://github.com/brather1ng/RePoE)
  (`data/repoe/*.json`, fetched via `scripts/fetch_repoe_data.py`, mirrored
  off `raw.githubusercontent.com`). Re-run the script whenever you want a
  fresher snapshot.
- **Prices**: `data/sample_prices.json` is **hand-authored illustrative
  data**, not real market prices -- kept around as a deterministic
  fallback/demo dataset. `scripts/fetch_poe_ninja_prices.py <league>`
  fetches a real snapshot from poe.ninja's exchange API and writes it to
  `data/prices_live.json` by default; once that file exists,
  `pricing.DEFAULT_PRICES_PATH` (and so the CLI and GUI, unless `--prices`
  points elsewhere) prefer it automatically over the sample.
  `pricing.PriceBook.is_sample_data()` tells you which kind of data you're
  looking at, and both the CLI and GUI show a warning when they're using
  the sample. Re-run the fetch script periodically -- prices drift, and
  it's tied to whatever league you last fetched (e.g. `data/prices_live.json`
  in this repo is a Standard/current-league Allflame snapshot; nothing
  re-fetches it automatically).
- **Recipe targets** (`data/recipes.json`'s base item + target mods):
  generated from real endgame characters via `scripts/fetch_build_recipes.py
  <league>` (see below), then hand-curated for slot/class diversity.
- **Finished-item sell prices** (`data/recipes.json`'s
  `sell_price_chaos`): still a market judgment call, the same way it is
  for a human crafter checking trade-site comps -- poe.ninja doesn't
  price the combinatorial space of rare items, only bulk
  currency/base/unique prices. `fetch_build_recipes.py` *does* automate
  this, though, by querying the **official pathofexile.com trade API**
  (`trade_price.py`) for currently-listed items matching the same "at
  least this good" target mods and using the median of the cheapest live
  listings -- no login required for read-only search, the same as
  browsing trade.pathofexile.com anonymously. It falls back to an
  order-of-magnitude heuristic (by slot + roll quality) only when nothing
  is currently listed for that exact combo; each recipe's `notes` say
  which source was used and link the live search when real data was
  found, so it's always inspectable rather than trusted blindly.

  **Never give this project (or anyone) your Path of Exile account
  credentials.** They are not needed -- trade search/fetch and the ladder
  API are both fully public and unauthenticated.

### Generating recipes from real characters

```
python scripts/fetch_build_recipes.py Allflame
```

Picks one public, level-100 character per distinct ascendancy off the
**official Path of Exile ladder API** (`pathofexile.com/api/ladders`), pulls
their equipped Rare items via the classic public `character-window/get-items`
endpoint, and maps each item's rendered mod text (e.g. `"+97 to maximum
Life"`) back to a real RePoE mod group and tier by finding which mod in
that base item's actual eligible pool has a matching stat id and a
`[min, max]` range containing the rolled value (`build_import.py`).
For each candidate, it then searches the official trade API for real
listings matching those same targets and uses that as the sell price
when comps exist (`--no-trade-price` skips this and goes heuristic-only,
faster and no extra network calls). Writes everything to
`data/recipes_from_builds.json` for review -- it's a generator, not an
auto-merge, since not every matched combo is a sensible crafting target.
Copy the ones worth keeping into `data/recipes.json` by hand (that's how
the current file was built).

This deliberately does *not* scrape poe.ninja's own build browser
(`poe.ninja/poe1/builds/...`): that's an internal, undocumented endpoint
that poe.ninja explicitly asks third parties not to hit directly, and
poe.ninja itself sources build data from the same official ladder API
this script uses instead.

A "fractured" mod on a real character's item is matched like any other --
Fracturing Orb just locks an already-normal prefix/suffix roll in place,
it doesn't change what mod it is. The point isn't to reproduce *how* a
specific character crafted their item (which might involve influence-only
mods, veiled crafts, or bench crafts this project doesn't model -- those
get skipped, not misattributed), it's to use real players' mod choices as
a signal for which combos are worth pricing out via this project's own
normal-currency crafting model.

**Implicit mods are surfaced, never modeled as targets.** Endgame gloves,
boots, helmets, and body armour very commonly carry two Eldritch
implicits (Searing Exarch + Eater of Worlds, from corrupting with
Awakener's Orb) -- in a real sample, every armour-slot item had both and
none of the jewelry did. `build_import.py` detects this from the API's
`searing`/`tangled` flags and labels it explicitly in each recipe's
`notes` (e.g. *"Eldritch-corrupted with both a Searing Exarch and an
Eater of Worlds implicit: ..."*) rather than a generic "has implicits".
They're still never turned into crafting targets, though: an implicit is
either fixed by the base type (nothing to craft) or won via a corruption
gamble, not the prefix/suffix currency crafting this project's MDP models.

## Layout

```
src/poe1crafter/
  data_loader.py   RePoE JSON -> typed ModDef/BaseItemDef indexes
  affix_pool.py    real weighted prefix/suffix pool per base item + ilvl
  rarity.py        samples a fresh magic/rare roll (used by Monte Carlo)
  constants.py     game constants not in the data dump (documented approximations)
  markov.py        generic finite MDP: value iteration + policy iteration
  strategies.py    builds the crafting MDP for a (base item, targets) problem
  simulate.py      Monte Carlo cross-check against the analytical model
  pricing.py       currency/item price lookup (poe.ninja fetch + local snapshot)
  scan.py          ranks a recipe catalog by expected profit
  build_import.py  maps real characters' equipped mods -> recipe targets
  trade_price.py   real sell-price estimates via the official trade API
  cli.py           `poe1craft craft` / `poe1craft scan` / `poe1craft serve`
  webapp.py        Flask app powering the local GUI (poe1craft serve)
  webstatic/       single-page GUI frontend (vanilla HTML/CSS/JS, no build step)
data/
  repoe/           RePoE game-data snapshot
  sample_prices.json   illustrative price snapshot (NOT live data)
  prices_live.json     real poe.ninja snapshot (written by the fetch script; preferred by default when present)
  recipes.json     crafting recipes for the scanner, generated from real ladder characters' gear
scripts/
  fetch_repoe_data.py       re-download the RePoE snapshot
  fetch_poe_ninja_prices.py fetch a live poe.ninja price snapshot
  fetch_build_recipes.py    generate recipe.json candidates from real ladder characters' gear
tests/             pytest suite (data parsing, solver correctness, Monte Carlo agreement)
```
