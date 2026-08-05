"""Game constants that aren't part of the RePoE data dump.

RePoE gives us the exact, real mod pool and spawn weights straight out of
the game client. What it does *not* give us is the engine-internal RNG
table that decides *how many* affixes a freshly rolled magic/rare item
gets (that logic lives in GGG's server code, not in exported game data,
and is not publicly documented to exact precision).

The values below are commonly-cited community approximations (see e.g.
maxroll.gg's and the PoE Wiki's crafting-basics writeups), not verified
GGG source. They are deliberately isolated here, one call site
(`rarity.py`), so a user with better data (e.g. a large logged sample of
real craft outcomes) can drop in more accurate numbers without touching
the rest of the model. Where a mechanic *is* certain -- e.g. "a 2-affix
magic item always has exactly one prefix and one suffix", or "rares cap
at 3 prefixes / 3 suffixes" -- it's treated as fact, not a tunable.
"""

from __future__ import annotations

# Max affixes by rarity (certain -- these are hard game limits).
MAGIC_MAX_PREFIXES = 1
MAGIC_MAX_SUFFIXES = 1
RARE_MAX_PREFIXES = 3
RARE_MAX_SUFFIXES = 3

# --- Approximations below this line ---

# P(a freshly-rolled magic item has 1 vs 2 affixes). Community rule of
# thumb: a 2-mod result is roughly twice as likely as a 1-mod result.
# A 1-affix result's prefix/suffix split is NOT approximated -- it's
# derived exactly from the relative total weight of the eligible prefix
# vs. suffix pools for the specific base item (see rarity.py).
MAGIC_AFFIX_COUNT_WEIGHTS: dict[int, float] = {1: 1.0, 2: 2.0}

# P(a rare item created "from scratch" -- Chaos Orb, Essence random-fill,
# fossil crafting -- ends up with N prefixes / N suffixes), sampled
# independently per side. Mildly favors more affixes, matching the
# commonly repeated claim that 6-affix ("hit everything") rares are the
# single most common outcome but not overwhelmingly so.
RARE_SIDE_COUNT_WEIGHTS: dict[int, float] = {1: 1.0, 2: 2.0, 3: 3.0}

# Currency names used throughout the model (as they appear in poe.ninja's
# `currencyDetails` / `lines` output), so pricing.py and cli.py agree on
# spelling.
CURRENCY_CHAOS = "Chaos Orb"
CURRENCY_DIVINE = "Divine Orb"
CURRENCY_ALTERATION = "Orb of Alteration"
CURRENCY_AUGMENTATION = "Orb of Augmentation"
CURRENCY_TRANSMUTATION = "Orb of Transmutation"
CURRENCY_REGAL = "Regal Orb"
CURRENCY_EXALTED = "Exalted Orb"
CURRENCY_ANNULMENT = "Orb of Annulment"
CURRENCY_SCOURING = "Orb of Scouring"
CURRENCY_ALCHEMY = "Orb of Alchemy"
CURRENCY_BLESSED = "Blessed Orb"
