"""Monte Carlo cross-check for the analytical MDP in strategies.py.

strategies.py solves a *reduced* state (which targets are matched/blocked,
how many affix slots are filled) using a documented approximation: a
"junk" (non-target) mod, once rolled, doesn't deplete the junk pool for
further draws in the same multi-mod roll. That's an excellent
approximation when the eligible pool has many small-weight junk mods (real
PoE affix pools do), but it IS an approximation.

This module simulates the *actual* full weighted-without-replacement mod
pool (real ModDef objects, real groups, real weights -- everything
affix_pool.py and rarity.py compute) and drives it with the same policy
strategies.solve() found, so the two can be compared directly: if they
agree closely, the analytical shortcut is trustworthy for that item; if
they diverge, the item's pool is unusual enough (e.g. very few eligible
mods) that the Monte Carlo number should be trusted instead.
"""

from __future__ import annotations

import random
import statistics
from dataclasses import dataclass, replace

from . import constants
from .affix_pool import eligible_mods
from .rarity import RolledItem, roll_magic, roll_rare, weighted_pick, _draw_n_without_group_repeat
from .strategies import CraftingProblem, State


@dataclass(frozen=True)
class SimResult:
    mean_steps: float
    mean_cost: float
    stdev_steps: float
    stdev_cost: float
    n_runs: int

    @property
    def steps_stderr(self) -> float:
        return self.stdev_steps / (self.n_runs ** 0.5) if self.n_runs > 1 else float("nan")

    @property
    def cost_stderr(self) -> float:
        return self.stdev_cost / (self.n_runs ** 0.5) if self.n_runs > 1 else float("nan")


def _abstract_state(problem: CraftingProblem, item: RolledItem) -> State:
    matched: set[int] = set()
    blocked: set[int] = set()
    for i, t in enumerate(problem.targets):
        side_mods = item.prefixes if t.side == "prefix" else item.suffixes
        present_groups = {g for m in side_mods for g in m.groups}
        if t.group not in present_groups:
            continue
        ids_present = {m.id for m in side_mods if t.group in m.groups}
        if ids_present & t.mod_ids:
            matched.add(i)
        else:
            blocked.add(i)
    return (frozenset(matched), frozenset(blocked), item.rarity if item.mods else "normal",
            len(item.prefixes), len(item.suffixes))


def _apply_augment(problem: CraftingProblem, item: RolledItem, rng: random.Random) -> RolledItem:
    side = "suffix" if len(item.prefixes) == 1 else "prefix"
    pool = eligible_mods(problem.data, problem.base_item, problem.item_level, side)
    excluded_groups = {g for m in (item.prefixes + item.suffixes) for g in m.groups}
    pool = [wm for wm in pool if not (excluded_groups & set(wm.mod.groups))]
    picked = _draw_n_without_group_repeat(pool, 1, rng)
    if side == "prefix":
        return replace(item, prefixes=item.prefixes + tuple(picked))
    return replace(item, suffixes=item.suffixes + tuple(picked))


def _apply_single_affix(problem: CraftingProblem, item: RolledItem, rng: random.Random, open_sides: set[str]) -> RolledItem:
    excluded_groups = {g for m in (item.prefixes + item.suffixes) for g in m.groups}
    pool = []
    if "prefix" in open_sides:
        pool += [wm for wm in eligible_mods(problem.data, problem.base_item, problem.item_level, "prefix")
                 if not (excluded_groups & set(wm.mod.groups))]
    if "suffix" in open_sides:
        pool += [wm for wm in eligible_mods(problem.data, problem.base_item, problem.item_level, "suffix")
                 if not (excluded_groups & set(wm.mod.groups))]
    pick = weighted_pick(pool, rng)
    if pick.mod.generation_type == "prefix":
        return replace(item, prefixes=item.prefixes + (pick.mod,), rarity="rare")
    return replace(item, suffixes=item.suffixes + (pick.mod,), rarity="rare")


def run_policy_once(
    problem: CraftingProblem,
    policy: dict[State, str],
    prices: dict[str, float],
    rng: random.Random,
    max_steps: int = 20_000,
) -> tuple[int, float]:
    """Play out `policy` against real weighted mod rolls once. Returns
    (n_currency_uses, total_cost)."""
    item = RolledItem((), (), "normal")
    steps = 0
    cost = 0.0
    full = problem.all_target_indices()
    for _ in range(max_steps):
        state = _abstract_state(problem, item)
        matched = state[0]
        if matched == full and state[2] == "rare":
            return steps, cost
        action = policy.get(state)
        if action is None:
            raise RuntimeError(f"policy has no entry for reached state {state!r}")
        if action.startswith("essence:"):
            _, ess_key, _idx = action.split(":")
            name = problem._essence_name_by_key.get(ess_key, ess_key)
            price = prices.get(name, prices.get(ess_key, 0.0))
        else:
            price = prices.get(action, 0.0)
        steps += 1
        cost += price

        if action in (constants.CURRENCY_TRANSMUTATION, constants.CURRENCY_ALTERATION):
            item = roll_magic(problem.data, problem.base_item, problem.item_level, rng)
        elif action in (constants.CURRENCY_ALCHEMY, constants.CURRENCY_CHAOS):
            item = roll_rare(problem.data, problem.base_item, problem.item_level, rng)
        elif action == constants.CURRENCY_AUGMENTATION:
            item = _apply_augment(problem, item, rng)
        elif action == constants.CURRENCY_REGAL:
            item = _apply_single_affix(problem, item, rng, {"prefix", "suffix"})
        elif action == constants.CURRENCY_EXALTED:
            open_sides = set()
            if len(item.prefixes) < constants.RARE_MAX_PREFIXES:
                open_sides.add("prefix")
            if len(item.suffixes) < constants.RARE_MAX_SUFFIXES:
                open_sides.add("suffix")
            item = _apply_single_affix(problem, item, rng, open_sides)
        elif action.startswith("essence:"):
            _, ess_key, idx_s = action.split(":")
            idx = int(idx_s)
            target = problem.targets[idx]
            ess = problem.data.essences[ess_key]
            forced_mod = ess["mods"][problem.base_item.item_class]
            kwargs = {"forced_prefixes": (forced_mod,)} if target.side == "prefix" else {"forced_suffixes": (forced_mod,)}
            item = roll_rare(problem.data, problem.base_item, problem.item_level, rng, **kwargs)
        else:
            raise ValueError(f"unknown action {action!r}")
    raise RuntimeError(f"policy did not reach target within {max_steps} steps (check for a zero-probability target)")


def estimate(
    problem: CraftingProblem,
    policy: dict[State, str],
    prices: dict[str, float],
    n_runs: int = 500,
    seed: int | None = None,
) -> SimResult:
    rng = random.Random(seed)
    steps_list = []
    cost_list = []
    for _ in range(n_runs):
        s, c = run_policy_once(problem, policy, prices, rng)
        steps_list.append(s)
        cost_list.append(c)
    return SimResult(
        mean_steps=statistics.fmean(steps_list),
        mean_cost=statistics.fmean(cost_list),
        stdev_steps=statistics.stdev(steps_list) if n_runs > 1 else 0.0,
        stdev_cost=statistics.stdev(cost_list) if n_runs > 1 else 0.0,
        n_runs=n_runs,
    )
