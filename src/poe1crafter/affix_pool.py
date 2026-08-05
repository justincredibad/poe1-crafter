"""Weighted prefix/suffix pool computation using real PoE spawn-weight rules.

The game picks a random affix for a given item by walking the mod's
`spawn_weights` list *in order* and using the weight attached to the first
tag that the item itself carries; a weight of 0 (or no match at all)
excludes the mod. A second, optional `generation_weights` list applies a
percentage multiplier on top using the same first-match-tag rule -- this is
how e.g. attack/caster "hybrid" mods get down-weighted on the opposite
archetype. Both rules are reproduced here; see
https://github.com/brather1ng/RePoE/blob/master/RePoE/docs for the schema.

Base item rarity affix-count limits (3 prefixes / 3 suffixes on rares, 1/1
on magics) are game constants that aren't part of the data dump, so they're
hardcoded in `constants.py`.
"""

from __future__ import annotations

from dataclasses import dataclass

from .data_loader import BaseItemDef, ModDef, RePoEData


def _first_match_weight(weights: tuple[tuple[str, int], ...], item_tags: frozenset[str]) -> int | None:
    for tag, weight in weights:
        if tag in item_tags:
            return weight
    return None


def mod_weight(mod: ModDef, item_tags: frozenset[str]) -> int:
    """Effective spawn weight of `mod` on an item carrying `item_tags`.

    Returns 0 if the mod cannot spawn at all.
    """
    base = _first_match_weight(mod.spawn_weights, item_tags)
    if not base:
        return 0
    if mod.generation_weights:
        mult = _first_match_weight(mod.generation_weights, item_tags)
        if mult is None:
            return 0
        base = base * mult // 100
    return base


@dataclass(frozen=True)
class WeightedMod:
    mod: ModDef
    weight: int


_domain_gentype_index_cache: dict[int, dict[tuple[str, str], list[ModDef]]] = {}
_eligible_mods_cache: dict[tuple, list[WeightedMod]] = {}


def _domain_gentype_index(data: RePoEData) -> dict[tuple[str, str], list[ModDef]]:
    """(domain, generation_type) -> mods, built once per RePoEData instance
    so eligible_mods doesn't have to scan the full ~31k-mod table on every
    call (it's called very frequently -- once per crafting action in the
    Monte Carlo simulator)."""
    cached = _domain_gentype_index_cache.get(id(data))
    if cached is not None:
        return cached
    index: dict[tuple[str, str], list[ModDef]] = {}
    for mod in data.mods.values():
        if mod.is_essence_only:
            continue
        index.setdefault((mod.domain, mod.generation_type), []).append(mod)
    _domain_gentype_index_cache[id(data)] = index
    return index


def eligible_mods(
    data: RePoEData,
    base_item: BaseItemDef,
    item_level: int,
    generation_type: str,
    *,
    domain: str = "item",
    extra_tags: frozenset[str] = frozenset(),
    excluded_groups: frozenset[str] = frozenset(),
    excluded_ids: frozenset[str] = frozenset(),
) -> list[WeightedMod]:
    """All mods that can spawn as `generation_type` ("prefix"/"suffix") on
    `base_item` at `item_level`, with their effective spawn weight.

    `excluded_groups` lets a caller drop mod groups already present on the
    item (mutually-exclusive mod groups, e.g. can't have two life mods).
    """
    cache_key = (id(data), base_item.key, item_level, generation_type, domain, extra_tags, excluded_groups, excluded_ids)
    cached = _eligible_mods_cache.get(cache_key)
    if cached is not None:
        return cached

    item_tags = base_item.tags | extra_tags
    out: list[WeightedMod] = []
    for mod in _domain_gentype_index(data).get((domain, generation_type), []):
        if mod.required_level > item_level:
            continue
        if mod.id in excluded_ids:
            continue
        if excluded_groups and any(g in excluded_groups for g in mod.groups):
            continue
        w = mod_weight(mod, item_tags)
        if w > 0:
            out.append(WeightedMod(mod, w))
    _eligible_mods_cache[cache_key] = out
    return out


def total_weight(pool: list[WeightedMod]) -> int:
    return sum(wm.weight for wm in pool)


def find_mods(data: RePoEData, base_item: BaseItemDef, item_level: int, query: str,
              generation_type: str | None = None, domain: str = "item") -> list[ModDef]:
    """Find mods eligible on `base_item` whose stat id, mod id or name contains `query`."""
    query_l = query.lower()
    item_tags = base_item.tags
    out = []
    for mod in data.mods.values():
        if mod.domain != domain:
            continue
        if generation_type and mod.generation_type != generation_type:
            continue
        if mod.required_level > item_level:
            continue
        if mod_weight(mod, item_tags) <= 0:
            continue
        haystack = " ".join([mod.id, mod.name] + [s["id"] for s in mod.stats]).lower()
        if query_l in haystack:
            out.append(mod)
    return out
