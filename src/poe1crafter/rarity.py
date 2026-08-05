"""Sampling of "what mods does a freshly rolled magic/rare item get".

Combines the exact, real per-mod weights from affix_pool.py with the
approximate affix-*count* distributions from constants.py to produce
concrete rolled mod lists. Used by the Monte Carlo simulator (simulate.py)
and by the analytical single-attempt probability helpers in methods.py.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from . import constants
from .affix_pool import WeightedMod, eligible_mods, total_weight
from .data_loader import BaseItemDef, ModDef, RePoEData


def weighted_pick(pool: list[WeightedMod], rng: random.Random) -> WeightedMod:
    tw = total_weight(pool)
    if tw <= 0:
        raise ValueError("empty or zero-weight pool")
    r = rng.uniform(0, tw)
    upto = 0.0
    for wm in pool:
        upto += wm.weight
        if upto >= r:
            return wm
    return pool[-1]


def _draw_n_without_group_repeat(
    pool: list[WeightedMod], n: int, rng: random.Random
) -> list[ModDef]:
    chosen: list[ModDef] = []
    remaining = list(pool)
    for _ in range(n):
        if not remaining:
            break
        pick = weighted_pick(remaining, rng)
        chosen.append(pick.mod)
        used_groups = set(pick.mod.groups)
        remaining = [
            wm for wm in remaining
            if wm.mod.id != pick.mod.id and not (used_groups & set(wm.mod.groups))
        ]
    return chosen


def _weighted_count(weights: dict[int, float], rng: random.Random) -> int:
    total = sum(weights.values())
    r = rng.uniform(0, total)
    upto = 0.0
    for count, w in sorted(weights.items()):
        upto += w
        if upto >= r:
            return count
    return max(weights)


@dataclass(frozen=True)
class RolledItem:
    prefixes: tuple[ModDef, ...]
    suffixes: tuple[ModDef, ...]
    rarity: str  # "magic" | "rare"

    @property
    def mods(self) -> tuple[ModDef, ...]:
        return self.prefixes + self.suffixes


def _pools(
    data: RePoEData, base_item: BaseItemDef, item_level: int, extra_tags: frozenset[str]
) -> tuple[list[WeightedMod], list[WeightedMod]]:
    prefixes = eligible_mods(data, base_item, item_level, "prefix", extra_tags=extra_tags)
    suffixes = eligible_mods(data, base_item, item_level, "suffix", extra_tags=extra_tags)
    return prefixes, suffixes


def roll_magic(
    data: RePoEData,
    base_item: BaseItemDef,
    item_level: int,
    rng: random.Random,
    extra_tags: frozenset[str] = frozenset(),
) -> RolledItem:
    """Simulate Orb of Transmutation / Orb of Alteration: a fresh magic item."""
    prefixes, suffixes = _pools(data, base_item, item_level, extra_tags)
    n = _weighted_count(constants.MAGIC_AFFIX_COUNT_WEIGHTS, rng)
    if n >= 2:
        p = _draw_n_without_group_repeat(prefixes, 1, rng) if prefixes else []
        s = _draw_n_without_group_repeat(suffixes, 1, rng) if suffixes else []
        return RolledItem(tuple(p), tuple(s), "magic")
    # 1 affix: prefix vs suffix chosen proportional to total pool weight.
    wp, ws = total_weight(prefixes), total_weight(suffixes)
    if wp + ws <= 0:
        return RolledItem((), (), "magic")
    if rng.uniform(0, wp + ws) < wp:
        return RolledItem(tuple(_draw_n_without_group_repeat(prefixes, 1, rng)), (), "magic")
    return RolledItem((), tuple(_draw_n_without_group_repeat(suffixes, 1, rng)), "magic")


def roll_rare(
    data: RePoEData,
    base_item: BaseItemDef,
    item_level: int,
    rng: random.Random,
    extra_tags: frozenset[str] = frozenset(),
    forced_prefixes: tuple[str, ...] = (),
    forced_suffixes: tuple[str, ...] = (),
) -> RolledItem:
    """Simulate a rare rolled "from scratch" (Chaos Orb / essence random-fill /
    fossil). `forced_*` are mod ids guaranteed to be present (essences,
    fossil forced_mods), consuming one of that side's slots each.
    """
    prefixes, suffixes = _pools(data, base_item, item_level, extra_tags)
    n_pre = max(_weighted_count(constants.RARE_SIDE_COUNT_WEIGHTS, rng), len(forced_prefixes))
    n_pre = min(n_pre, constants.RARE_MAX_PREFIXES)
    n_suf = max(_weighted_count(constants.RARE_SIDE_COUNT_WEIGHTS, rng), len(forced_suffixes))
    n_suf = min(n_suf, constants.RARE_MAX_SUFFIXES)

    by_id = {m.id: m for m in data.mods.values()}
    forced_pre_mods = [by_id[i] for i in forced_prefixes]
    forced_suf_mods = [by_id[i] for i in forced_suffixes]
    forced_groups = {g for m in (forced_pre_mods + forced_suf_mods) for g in m.groups}

    remaining_pre_slots = n_pre - len(forced_pre_mods)
    remaining_suf_slots = n_suf - len(forced_suf_mods)

    prefixes = [wm for wm in prefixes if not (forced_groups & set(wm.mod.groups))]
    suffixes = [wm for wm in suffixes if not (forced_groups & set(wm.mod.groups))]

    extra_pre = _draw_n_without_group_repeat(prefixes, max(remaining_pre_slots, 0), rng)
    extra_suf = _draw_n_without_group_repeat(suffixes, max(remaining_suf_slots, 0), rng)

    return RolledItem(
        tuple(forced_pre_mods + extra_pre),
        tuple(forced_suf_mods + extra_suf),
        "rare",
    )
