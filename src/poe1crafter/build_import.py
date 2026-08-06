"""Turn real endgame characters' gear into recipe.json candidates.

Two independent pieces:

1. Fetching -- pulls public character data from the *official*
   pathofexile.com ladder/character API. poe.ninja's own build browser
   (https://poe.ninja/poe1/builds/...) is explicitly documented as an
   internal, unsupported, undocumented endpoint that poe.ninja asks
   third parties not to hit directly -- but poe.ninja itself sources that
   data from this same public ladder API, so that's what this module uses
   instead.
2. Matching -- a rare item's explicit mods come back from the API as
   rendered English text ("+97 to maximum Life"), not RePoE mod ids. This
   maps that text back to a real RePoE mod group by (a) normalizing the
   text to a template with numbers blanked out, (b) looking up which exact
   game stat id that template corresponds to (a small, hand-verified
   table -- see MOD_TEXT_TO_STAT_ID), and (c) finding which specific mod
   in that stat's real eligible pool for the item's base type/ilvl has a
   [min, max] range containing the observed value, which also tells us
   which tier it is.

Fractured/searing/crafted flags: a "crafted" (bench) mod isn't part of the
random prefix/suffix pool at all and is skipped outright. A "fractured"
mod *is* a real, normal prefix/suffix roll (Fracturing Orb just locks an
existing one in place) so it's matched like any other -- the point isn't
to reproduce how a specific character crafted their item, it's to use
real players' mod choices as a signal for which combos are worth pricing
out via this project's own (normal-currency) crafting model.
"""

from __future__ import annotations

import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .affix_pool import eligible_mods
from .data_loader import RePoEData

USER_AGENT = "poe1crafter/0.1 (github.com/justincredibad/poe1-crafter; research tool)"
LADDER_URL = "https://www.pathofexile.com/api/ladders"
ITEMS_URL = "https://www.pathofexile.com/character-window/get-items"

# Equipment slots worth considering as crafting targets (skip flasks,
# jewels, quivers-as-jewels, etc. -- anything RePoE's base_items domain
# "item" pool doesn't model the same way).
RELEVANT_ITEM_CLASSES = {
    "Amulet", "Ring", "Belt", "Boots", "Gloves", "Helmet",
    "Body Armour", "Shield", "Quiver",
}

# Deliberately doesn't consume a leading +/- -- that sign is meaningful,
# fixed punctuation (every MOD_TEXT_TO_STAT_ID key that has one keeps it
# literally), only the digits themselves vary per roll.
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")

# The API's `influences` dict is keyed by conqueror name (shaper, elder,
# crusader, hunter, redeemer, warlord), but RePoE's spawn_weight tags for
# influence-exclusive mods use each conqueror's monster-form name instead
# for the four "Conquerors of the Atlas" ones -- e.g. Drox, the Warlord's
# beast form is "the Adjudicator", so a Warlord-influenced item's
# exclusive mods are tagged "<slot>_adjudicator", not "<slot>_warlord".
# Shaper/Elder use their own name directly. Verified against
# data/repoe/tags.min.json (every "helmet_*" tag), not guessed.
_INFLUENCE_TO_TAG_SUFFIX = {
    "shaper": "shaper",
    "elder": "elder",
    "crusader": "crusader",
    "hunter": "basilisk",
    "redeemer": "eyrie",
    "warlord": "adjudicator",
}


def influence_extra_tags(base_item, influences: dict) -> frozenset[str]:
    """An item's active `influences` (e.g. {"warlord": True}) -> the actual
    spawn_weight tags its influence-exclusive mod pool uses. Combines
    every one of the base's own tags with the influence's tag suffix
    (rather than guessing which single tag is "the" slot tag), since
    eligible_mods only cares whether *any* of a mod's spawn_weight tags
    is present -- extra combinations that don't correspond to a real tag
    are simply never matched by anything, at no cost."""
    suffixes = {_INFLUENCE_TO_TAG_SUFFIX[k] for k, active in (influences or {}).items()
                if active and k in _INFLUENCE_TO_TAG_SUFFIX}
    if not suffixes:
        return frozenset()
    return frozenset(f"{tag}_{suffix}" for tag in base_item.tags for suffix in suffixes)


def normalize_mod_text(desc: str) -> str:
    """"+97 to maximum Life" -> "+# to maximum life": blank out numbers so
    the same mod at different rolled values normalizes identically."""
    s = _NUMBER_RE.sub("#", desc.strip().lower())
    return re.sub(r"\s+", " ", s)


# Normalized mod description -> exact RePoE stat id. Hand-verified against
# data/repoe/mods.min.json (see the exploration in this project's commit
# history) rather than guessed -- GGG's rendered mod text isn't 1:1 with
# internal stat ids, so getting this table right matters more than making
# it exhaustive. Deliberately covers the common "life + defense/offense"
# vocabulary that shows up on most endgame rares and that this project's
# crafting model already handles well; obscure/conditional mods are left
# unmapped (they just get skipped, not misattributed).
MOD_TEXT_TO_STAT_ID: dict[str, str] = {
    "+# to maximum life": "base_maximum_life",
    "+# to maximum mana": "base_maximum_mana",
    "+# to maximum energy shield": "base_maximum_energy_shield",
    "#% increased maximum energy shield": "maximum_energy_shield_+%",
    "+#% to fire resistance": "base_fire_damage_resistance_%",
    "+#% to cold resistance": "base_cold_damage_resistance_%",
    "+#% to lightning resistance": "base_lightning_damage_resistance_%",
    "+#% to chaos resistance": "base_chaos_damage_resistance_%",
    "#% increased movement speed": "base_movement_velocity_+%",
    "#% increased cast speed": "base_cast_speed_+%",
    "#% increased attack speed": "attack_speed_+%",
    "#% increased spell damage": "spell_damage_+%",
    "#% increased evasion rating": "evasion_rating_+%",
    "+# to accuracy rating": "accuracy_rating",
    "#% increased critical strike chance": "critical_strike_chance_+%",
    "#% increased global critical strike chance": "critical_strike_chance_+%",
    "+#% to critical strike multiplier": "base_critical_strike_multiplier_+",
    "+#% to global critical strike multiplier": "base_critical_strike_multiplier_+",
    "+# to strength": "additional_strength",
    "+# to dexterity": "additional_dexterity",
    "+# to intelligence": "additional_intelligence",
    "#% increased armour": "local_physical_damage_reduction_rating_+%",
    "+# to armour": "local_base_physical_damage_reduction_rating",
    "#% increased armour and evasion": "local_armour_and_evasion_+%",
    "#% increased armour and energy shield": "local_armour_and_energy_shield_+%",
    "#% increased evasion and energy shield": "local_evasion_and_energy_shield_+%",
    "#% increased life regeneration rate": "life_regeneration_rate_+%",
    "#% increased mana regeneration rate": "mana_regeneration_rate_+%",
    "#% increased stun and block recovery": "base_stun_recovery_+%",
    "#% increased rarity of items found": "base_item_found_rarity_+%",
}


@dataclass(frozen=True)
class MatchedMod:
    side: str
    group: str
    mod_id: str
    tier_rank: int  # 1 = best tier available at this ilvl
    n_tiers_available: int
    value: float
    description: str


def match_item_mod(
    data: RePoEData, base_item, item_level: int, description: str,
    extra_tags: frozenset[str] = frozenset(),
) -> MatchedMod | None:
    """Best-effort: map one rendered mod description to a real RePoE mod,
    or None if it's not in MOD_TEXT_TO_STAT_ID, or its value doesn't land
    in any tier's range (e.g. a mod from a different base's pool, a
    corrupted implicit, an influence-exclusive mod not eligible without
    that influence tag -- see `extra_tags` -- or a master/bench-crafted
    mod that isn't part of the random roll pool at all).

    Hybrid mods (more than one stat, e.g. a combined "local armour +%" /
    "maximum life" prefix) are legitimate candidates, not just
    single-stat ones -- a rendered tooltip line only ever describes one
    of the mod's stats at a time, so the search below matches against
    whichever of a candidate's stats has the right id, using *that
    specific stat's* [min, max] for the value-range check (not
    necessarily the mod's first stat).

    `extra_tags` widens the eligible pool the same way a base item's own
    tags do -- pass an item's active influence tags (e.g. {"warlord"}) to
    also consider influence-exclusive mods. Left empty by default (the
    normal, non-influence-exclusive pool), since this project's crafting
    model doesn't cover influence-exclusive crafting (Awakener's Orb) as
    an action; callers use this parameter only to *detect* that a mod is
    influence-exclusive, not to target one."""
    template = normalize_mod_text(description)
    stat_id = MOD_TEXT_TO_STAT_ID.get(template)
    if stat_id is None:
        return None
    values = [float(v) for v in _NUMBER_RE.findall(description)]
    if not values:
        return None
    value = values[0]

    for side in ("prefix", "suffix"):
        pool = eligible_mods(data, base_item, item_level, side, extra_tags=extra_tags)
        candidates = []
        for wm in pool:
            for stat in wm.mod.stats:
                if stat["id"] == stat_id:
                    candidates.append((wm, stat))
                    break
        if not candidates:
            continue
        tiers = sorted(candidates, key=lambda pair: -pair[0].mod.required_level)
        for rank, (wm, stat) in enumerate(tiers, start=1):
            lo, hi = stat["min"], stat["max"]
            if min(lo, hi) <= value <= max(lo, hi):
                group = wm.mod.groups[0] if wm.mod.groups else wm.mod.id
                return MatchedMod(
                    side=side, group=group, mod_id=wm.mod.id, tier_rank=rank,
                    n_tiers_available=len(tiers), value=value, description=description,
                )
    return None


# -- fetching -----------------------------------------------------------

def _api_get(url: str, params: dict[str, str], timeout: float = 20.0) -> dict | list:
    query = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{url}?{query}", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        import json
        return json.load(resp)


def fetch_ladder_page(league: str, limit: int = 200, offset: int = 0) -> list[dict]:
    data = _api_get(LADDER_URL, {"id": league, "limit": str(limit), "offset": str(offset)})
    return data.get("entries", [])


def fetch_character_profile(account_name: str, character_name: str) -> dict:
    """Raw {"items": [...], "character": {"name", "class", "level", ...}}
    from the official character-window API -- this is GGG's own public
    endpoint (distinct from poe.ninja's internal builds/profiles API,
    which this project deliberately doesn't call; see the module
    docstring). Only works if the character's official profile is public,
    which isn't guaranteed just because poe.ninja displays a build for it
    (poe.ninja's own tracking and the official profile-privacy toggle are
    independent) -- callers should handle that failing per character."""
    return _api_get(ITEMS_URL, {"accountName": account_name, "character": character_name})


def fetch_character_items(account_name: str, character_name: str) -> list[dict]:
    return fetch_character_profile(account_name, character_name).get("items", [])


def pick_one_public_character_per_class(
    league: str, n_classes: int = 7, max_pages: int = 5, page_size: int = 200,
    request_delay: float = 1.0,
) -> list[dict]:
    """Walk the ladder (highest level/experience first) and return the
    first public character seen for each distinct ascendancy encountered,
    stopping once `n_classes` distinct ones are found. Doesn't hardcode a
    class/ascendancy list -- new leagues add new ascendancies, and the
    ladder itself is the source of truth for what exists."""
    picked: dict[str, dict] = {}
    for page in range(max_pages):
        entries = fetch_ladder_page(league, limit=page_size, offset=page * page_size)
        if not entries:
            break
        for e in entries:
            cls = e["character"]["class"]
            if e.get("public") and cls not in picked:
                picked[cls] = e
                if len(picked) >= n_classes:
                    return list(picked.values())
        time.sleep(request_delay)
    return list(picked.values())


# -- turning matched items into recipe candidates ------------------------

# Rough, order-of-magnitude starting points for a plain (non-chase) rare
# of each slot, before any adjustment for how good the matched mods are.
# Exactly as much a judgment call as every other sell_price_chaos in this
# project -- flagged as an estimate in the generated recipe's notes so it
# gets reviewed, not trusted blindly.
_BASE_SELL_ESTIMATE = {
    "Amulet": 20.0, "Ring": 15.0, "Belt": 12.0, "Boots": 15.0, "Gloves": 12.0,
    "Helmet": 15.0, "Body Armour": 20.0, "Shield": 15.0, "Quiver": 18.0,
}


def _estimate_sell_price(item_class: str, chosen: list[MatchedMod]) -> float:
    base = _BASE_SELL_ESTIMATE.get(item_class, 15.0)
    # Each mod contributes 0 (worst available tier) to 1 (best available
    # tier) of "how good is this roll", averaged, then scales the base
    # price up by up to ~3x for a chosen set of great, wide-target mods.
    quality = sum((m.n_tiers_available - m.tier_rank + 1) / m.n_tiers_available for m in chosen) / len(chosen)
    return round(base * (1.0 + 2.0 * quality) * (1.0 + 0.3 * (len(chosen) - 1)), 1)


@dataclass(frozen=True)
class RecipeCandidate:
    name: str
    base_item_name: str
    item_level: int
    matches: tuple[MatchedMod, ...]
    sell_price_chaos: float
    notes: str


def _implicit_summary(item: dict) -> str:
    """Describe the item's implicit mod(s), if any, calling out Eldritch
    (Searing Exarch / Eater of Worlds) corruption specifically when the
    API's `searing`/`tangled` flags say so -- endgame gloves/boots/
    helmets/body armour very commonly carry both (see this project's
    commit history: every armour-slot item in a real sample had them,
    none of the jewelry did), and "why does this item have 2 implicits"
    deserves a real answer, not just "implicit(s), unmodeled"."""
    descs = [m["description"] for m in item.get("implicitMods", []) if m.get("description")]
    if not descs:
        return ""
    searing, tangled = item.get("searing"), item.get("tangled")
    if searing and tangled:
        source = "Eldritch-corrupted with both a Searing Exarch and an Eater of Worlds implicit"
    elif searing:
        source = "Eldritch-corrupted with a Searing Exarch implicit"
    elif tangled:
        source = "Eldritch-corrupted with an Eater of Worlds implicit"
    else:
        source = "has base implicit(s)"
    return f"{source}: " + "; ".join(descs)


def build_recipe_candidate(
    data: RePoEData, item: dict, source_label: str, league: str,
    min_targets: int = 2, max_targets: int = 6,
) -> RecipeCandidate | None:
    """One equipped Rare item -> a recipe candidate, or None if its base
    isn't in the RePoE snapshot or fewer than `min_targets` of its
    explicit mods could be matched to a real mod group.

    `max_targets` defaults to 6 -- the real mechanical cap (3 prefixes + 3
    suffixes on a rare) -- so every successfully matched mod becomes a
    target by default; it's a parameter only so callers can deliberately
    ask for a shorter/simpler recipe.

    The item's implicit mod(s), if any, are surfaced in the notes for
    context but never turned into targets: an implicit is either fixed by
    the base type (nothing to craft -- picking that base gets it for
    free) or comes from corruption/influence (Eldritch implicits via
    Awakener's Orb), an entirely different mechanic from the prefix/suffix
    currency crafting this project models."""
    if item.get("rarity") != "Rare":
        return None
    base_name = item.get("baseType")
    try:
        base = data.base_item(base_name)
    except KeyError:
        return None
    if base.item_class not in RELEVANT_ITEM_CLASSES:
        return None

    ilvl = item.get("ilvl", 84)
    influence_tags = influence_extra_tags(base, item.get("influences") or {})
    matches: list[MatchedMod] = []
    seen_mod_ids: set[str] = set()
    influence_exclusive_descs: list[str] = []
    unrecognized_descs: list[str] = []
    for m in item.get("explicitMods", []):
        if m.get("flags", {}).get("crafted"):
            continue
        desc = m["description"]
        matched = match_item_mod(data, base, ilvl, desc)
        if not matched:
            # Not eligible from the normal pool -- check whether it's
            # eligible *with* the item's influence tag(s), which means
            # it's a real mod, just from an influence-exclusive pool
            # (Awakener's Orb territory, not currency crafting) rather
            # than something unrecognized. This only catches mods from a
            # *single*-influence pool; an item combined via Awakener's
            # Orb can pull from an even wider dual-influence pool this
            # check doesn't reproduce, so it's a partial safety net, not
            # a complete one -- those still fall through to unrecognized.
            if influence_tags and match_item_mod(data, base, ilvl, desc, extra_tags=influence_tags):
                influence_exclusive_descs.append(desc)
            else:
                unrecognized_descs.append(desc)
            continue
        # A hybrid mod's stats each render as their own tooltip line (e.g.
        # "21% increased Armour" / "+14 to maximum Life" from one combined
        # affix), so two different description lines can independently
        # resolve to the same underlying mod_id -- that's still only one
        # prefix/suffix slot, not two separate targets.
        if matched.mod_id in seen_mod_ids:
            continue
        seen_mod_ids.add(matched.mod_id)
        matches.append(matched)
    if len(matches) < min_targets:
        return None

    matches.sort(key=lambda m: m.tier_rank)
    chosen = matches[:max_targets]
    label_bits = " + ".join(f"{m.group} (T{m.tier_rank})" for m in chosen)
    display_name = item.get("name") or base_name

    implicit_note = ""
    implicits = _implicit_summary(item)
    if implicits:
        implicit_note = (
            f" Base also {implicits}. Not modeled as a crafting target -- "
            "either fixed by the base type (nothing to craft) or, for Eldritch "
            "implicits, from a corruption gamble via Awakener's Orb, a "
            "completely different mechanic than the prefix/suffix currency "
            "crafting this project models."
        )

    influence_note = ""
    if influence_exclusive_descs:
        active_influences = sorted(k for k, v in (item.get("influences") or {}).items() if v)
        influence_note = (
            f" This item is {'/'.join(i.capitalize() for i in active_influences)}-influenced; "
            + "; ".join(influence_exclusive_descs)
            + " come from that influence's exclusive mod pool (needs an Awakener's Orb / influence-specific "
            "fossils to target, not plain currency crafting), so not turned into a target here."
        )

    unrecognized_note = ""
    if unrecognized_descs:
        unrecognized_note = (
            " Explicit mod(s) not reflected in the targets above: " + "; ".join(unrecognized_descs)
            + " -- couldn't confidently attribute these to a real, currently-obtainable mod. Possible "
            "causes: the mod text isn't in this generator's text->mod mapping table yet; the value "
            "exceeds every tier this project's data has for this base (which happens on "
            "Eldritch-corrupted items, where corruption can push a mod past its normal roll range, "
            "and on Awakener's-Orb-combined dual-influence items, which pull from an even wider pool "
            "than the single-influence check above covers); or the base/mod pool has changed since "
            "the RePoE snapshot this project uses was captured. Not a claim the item has no other "
            "good mods -- just that this generator couldn't pin these specific ones down."
        )

    return RecipeCandidate(
        name=f"{base_name}: {label_bits}",
        base_item_name=base_name,
        item_level=ilvl,
        matches=tuple(chosen),
        sell_price_chaos=_estimate_sell_price(base.item_class, chosen),
        notes=(
            f"Mod combo inspired by \"{display_name}\", real {league} ladder gear "
            f"({source_label}). sell_price_chaos is an ESTIMATE (order-of-magnitude "
            f"by slot + roll quality), not a real trade comp -- review before trusting."
            f"{implicit_note}{influence_note}{unrecognized_note}"
        ),
    )


def recipe_candidate_to_dict(c: RecipeCandidate, tier_slack: int = 2) -> dict:
    """`tier_slack` widens each target beyond the character's exact observed
    tier (accepting up to `tier_slack` tiers below it too) -- real crafters
    target "good enough", not literally the single roll a specific ladder
    character happens to have, and generating recipes at the narrowest
    possible tier makes nearly everything look artificially unprofitable
    (see the "over-ambitious" example already in data/recipes.json)."""
    def target(m: MatchedMod) -> dict:
        n_tiers = min(m.tier_rank + tier_slack, m.n_tiers_available)
        label = f"T1-T{n_tiers} {m.group}" if n_tiers > 1 else f"T1 {m.group}"
        return {"side": m.side, "group": m.group, "n_tiers": n_tiers, "label": label}

    return {
        "name": c.name,
        "base_item_name": c.base_item_name,
        "item_level": c.item_level,
        "targets": [target(m) for m in c.matches],
        "sell_price_chaos": c.sell_price_chaos,
        "base_item_cost_chaos": 0.5,
        "notes": c.notes,
    }
