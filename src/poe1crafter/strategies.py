"""Builds a unified crafting MDP for a (base item, target mods) problem.

The state is what's actually on the item: which target mods are already
locked in, which target mods are permanently blocked (their mod group got
used up by a non-matching roll), and how many prefix/suffix slots are
filled. Every classic crafting action (Transmutation, Alteration,
Augmentation, Regal, Exalted, Chaos, Alchemy, targeted Essences) is
expressed as a transition over that state, using the *real* per-mod spawn
weights from affix_pool.py. Solving the resulting MDP with
markov.value_iteration answers "what's the cheapest way to craft this,
and how many actions does it take" -- automatically picking between e.g.
alt-regal vs. chaos-spam vs. essence-spam, the same class of question the
dennybritz.com model-based-RL writeup this project is modeled after set
out to answer.

Simplifying assumptions (see README for the full list):
- Orb of Annulment and Orb of Scouring are not modeled as actions (they're
  strictly situational refinements on top of the core loop).
- A "junk" (non-target) mod, once rolled, is tracked only as an occupied
  slot -- not by its specific identity -- since nothing in this model
  cares which junk mod it was, only that it blocks its mod group.
- Draws that resolve a junk mod are treated as not depleting the general
  junk pool for *other* draws in the same multi-mod roll (removing one of
  many small junk-mod weights from a large pool barely moves the total);
  draws that resolve a *target's* mod group are removed exactly, since
  getting that right matters much more.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from . import constants
from .affix_pool import eligible_mods, total_weight
from .data_loader import BaseItemDef, RePoEData
from .markov import MDP

Side = Literal["prefix", "suffix"]


@dataclass(frozen=True)
class TargetMod:
    """One desired affix. `mod_ids` may hold several ids (e.g. tiers 1-2 of
    the same mod) that all satisfy this target; they must share `group`."""

    side: Side
    group: str
    mod_ids: frozenset[str]
    label: str = ""

    def __post_init__(self) -> None:
        if not self.label:
            object.__setattr__(self, "label", ", ".join(sorted(self.mod_ids)))


def top_tier_target(
    data: RePoEData,
    base_item: BaseItemDef,
    item_level: int,
    group: str,
    side: Side,
    n_tiers: int = 1,
    label: str = "",
) -> TargetMod:
    """Build a TargetMod accepting the top `n_tiers` highest-required-level
    (i.e. best) mods in `group` that can spawn on `base_item` at
    `item_level`. Convenience for "T1 life", "top 2 tiers of resistance"
    style targets without having to know exact mod ids."""
    pool = eligible_mods(data, base_item, item_level, side)
    candidates = sorted(
        (wm.mod for wm in pool if group in wm.mod.groups),
        key=lambda m: -m.required_level,
    )
    if not candidates:
        raise ValueError(f"no eligible mods in group {group!r} for {base_item.name} at ilvl {item_level}")
    ids = frozenset(m.id for m in candidates[:n_tiers])
    return TargetMod(side=side, group=group, mod_ids=ids, label=label or f"{group} (top {n_tiers})")


@dataclass(frozen=True)
class _TargetWeights:
    target: TargetMod
    hit_weight: float
    block_weight: float  # other mods in the same group

    @property
    def group_weight(self) -> float:
        return self.hit_weight + self.block_weight


State = tuple[frozenset, frozenset, str, int, int]  # matched, blocked, rarity, n_prefix, n_suffix
DONE = "DONE"


def _multi_draw_distribution(
    categories: list[tuple[int, float, float]], w_other: float, k: int
) -> dict[tuple[frozenset, frozenset, int], float]:
    """Distribution of outcomes for `k` weighted draws without replacement
    over `categories` (key, hit_weight, block_weight), where each drawn
    category is fully removed (both its hit and block mass) for
    subsequent draws, plus an undepleted `w_other` ("junk") mass.
    Returns {(hit_keys, block_keys, n_junk_draws): probability}.
    """
    cats = {key: (h, b) for key, h, b in categories}

    @lru_cache(maxsize=None)
    def rec(remaining: frozenset, draws_left: int) -> tuple[tuple, ...]:
        if draws_left == 0:
            return ((frozenset(), frozenset(), 0, 1.0),)
        total_w = w_other + sum(cats[i][0] + cats[i][1] for i in remaining)
        if total_w <= 0:
            return ((frozenset(), frozenset(), 0, 1.0),)
        out: dict[tuple[frozenset, frozenset, int], float] = {}

        def merge(h, b, j, p) -> None:
            out[(h, b, j)] = out.get((h, b, j), 0.0) + p

        if w_other > 0:
            for h, b, j, p in rec(remaining, draws_left - 1):
                merge(h, b, j + 1, p * (w_other / total_w))
        for i in remaining:
            w_hit, w_block = cats[i]
            rest = remaining - {i}
            if w_hit > 0:
                p_hit = w_hit / total_w
                for h, b, j, p in rec(rest, draws_left - 1):
                    merge(h | {i}, b, j, p * p_hit)
            if w_block > 0:
                p_block = w_block / total_w
                for h, b, j, p in rec(rest, draws_left - 1):
                    merge(h, b | {i}, j, p * p_block)
        return tuple((h, b, j, p) for (h, b, j), p in out.items())

    result = {(h, b, j): p for h, b, j, p in rec(frozenset(cats), k)}
    rec.cache_clear()
    return result


@dataclass
class CraftingProblem:
    data: RePoEData
    base_item: BaseItemDef
    item_level: int
    targets: list[TargetMod]

    def __post_init__(self) -> None:
        self._prefix_pool = eligible_mods(self.data, self.base_item, self.item_level, "prefix")
        self._suffix_pool = eligible_mods(self.data, self.base_item, self.item_level, "suffix")
        self._w_prefix_total = total_weight(self._prefix_pool)
        self._w_suffix_total = total_weight(self._suffix_pool)
        self._tw: list[_TargetWeights] = []
        for t in self.targets:
            pool = self._prefix_pool if t.side == "prefix" else self._suffix_pool
            hit = sum(wm.weight for wm in pool if wm.mod.id in t.mod_ids)
            group = sum(wm.weight for wm in pool if t.group in wm.mod.groups)
            if hit <= 0:
                raise ValueError(
                    f"target {t.label!r} ({t.side} group {t.group!r}, ids {sorted(t.mod_ids)}) "
                    f"cannot spawn on {self.base_item.name} at ilvl {self.item_level} -- "
                    "check the side/group/mod ids and item level"
                )
            self._tw.append(_TargetWeights(t, hit, max(group - hit, 0.0)))
        self._essences = self._resolve_essences()
        self._essence_name_by_key = {
            key: name for targets in self._essences.values() for key, name in targets
        }
        self._same_side_cache: dict = {}
        self._cross_side_cache: dict = {}
        self._fresh_rare_cache: dict = {}
        self._fresh_magic_cache = None

    # -- essence lookup --------------------------------------------------
    def _resolve_essences(self) -> dict[int, list[tuple[str, str]]]:
        """target_index -> list of (essence_key, essence_name) whose forced
        mod for this base item's class matches that target exactly."""
        out: dict[int, list[tuple[str, str]]] = {i: [] for i in range(len(self.targets))}
        item_class = self.base_item.item_class
        for key, ess in self.data.essences.items():
            mods = ess.get("mods", {})
            forced = mods.get(item_class)
            if not forced:
                continue
            restriction = ess.get("item_level_restriction")
            if restriction is not None and self.item_level > restriction:
                continue
            for i, t in enumerate(self.targets):
                if forced in t.mod_ids:
                    out[i].append((key, ess.get("name", key)))
        return out

    def targets_on(self, side: Side) -> list[int]:
        return [i for i, t in enumerate(self.targets) if t.side == side]

    def _live(self, side: Side, matched: frozenset, blocked: frozenset) -> list[int]:
        used = matched | blocked
        return [i for i in self.targets_on(side) if i not in used]

    def _side_pool_avail_weight(self, side: Side, matched: frozenset, blocked: frozenset) -> float:
        total = self._w_prefix_total if side == "prefix" else self._w_suffix_total
        used = matched | blocked
        excluded_group_weight = sum(
            self._tw[i].group_weight for i in self.targets_on(side) if i in used
        )
        return max(total - excluded_group_weight, 0.0)

    def _side_junk_weight(self, side: Side, matched: frozenset, blocked: frozenset) -> float:
        avail = self._side_pool_avail_weight(side, matched, blocked)
        live_group_weight = sum(self._tw[i].group_weight for i in self._live(side, matched, blocked))
        return max(avail - live_group_weight, 0.0)

    def _side_categories(self, side: Side, matched: frozenset, blocked: frozenset):
        return [(i, self._tw[i].hit_weight, self._tw[i].block_weight) for i in self._live(side, matched, blocked)]

    # -- action outcome builders -----------------------------------------
    def _same_side_multi_draw(self, side: Side, n: int, matched: frozenset, blocked: frozenset):
        """distribution over (matched_after, blocked_after, n_filled) for `n`
        draws on one side, given current matched/blocked."""
        cache_key = (side, n, matched, blocked)
        cached = self._same_side_cache.get(cache_key)
        if cached is not None:
            return cached
        cats = self._side_categories(side, matched, blocked)
        w_other = self._side_junk_weight(side, matched, blocked)
        dist = _multi_draw_distribution(cats, w_other, n)
        out = []
        for (h, b, j), p in dist.items():
            out.append((matched | h, blocked | b, n, p))
        self._same_side_cache[cache_key] = out
        return out

    def _fresh_rare_from_scratch(self, forced_target: int | None = None):
        """distribution over (matched, blocked, n_prefix, n_suffix) for a
        rare rolled completely from scratch (Chaos/Alchemy/Essence)."""
        cached = self._fresh_rare_cache.get(forced_target)
        if cached is not None:
            return cached
        results: dict[tuple, float] = {}
        weights = constants.RARE_SIDE_COUNT_WEIGHTS
        total_w = sum(weights.values())
        forced_side = self.targets[forced_target].side if forced_target is not None else None
        for n_pre, w_pre in weights.items():
            for n_suf, w_suf in weights.items():
                p_count = (w_pre / total_w) * (w_suf / total_w)
                pre_n = n_pre - 1 if forced_side == "prefix" else n_pre
                suf_n = n_suf - 1 if forced_side == "suffix" else n_suf
                pre_n, suf_n = max(pre_n, 0), max(suf_n, 0)
                base_matched = frozenset({forced_target}) if forced_target is not None else frozenset()
                pre_dist = self._same_side_multi_draw("prefix", pre_n, base_matched, frozenset())
                suf_dist = self._same_side_multi_draw("suffix", suf_n, base_matched, frozenset())
                for m1, b1, _, p1 in pre_dist:
                    for m2, b2, _, p2 in suf_dist:
                        matched = (m1 | m2)
                        blocked = (b1 | b2) - matched
                        key = (matched, blocked, n_pre, n_suf)
                        results[key] = results.get(key, 0.0) + p_count * p1 * p2
        out = [(m, b, np_, ns_, p) for (m, b, np_, ns_), p in results.items()]
        self._fresh_rare_cache[forced_target] = out
        return out

    def _fresh_magic(self):
        """distribution over (matched, blocked, n_prefix, n_suffix) for a
        fresh magic item (Transmutation, or Alteration reroll)."""
        if self._fresh_magic_cache is not None:
            return self._fresh_magic_cache
        results: dict[tuple, float] = {}
        w1 = constants.MAGIC_AFFIX_COUNT_WEIGHTS.get(1, 0.0)
        w2 = constants.MAGIC_AFFIX_COUNT_WEIGHTS.get(2, 0.0)
        wt = w1 + w2
        # n = 2: exactly one prefix + one suffix, independent single draws.
        if w2 > 0:
            pre_dist = self._same_side_multi_draw("prefix", 1, frozenset(), frozenset())
            suf_dist = self._same_side_multi_draw("suffix", 1, frozenset(), frozenset())
            for m1, b1, _, p1 in pre_dist:
                for m2, b2, _, p2 in suf_dist:
                    key = (m1 | m2, (b1 | b2) - (m1 | m2), 1, 1)
                    results[key] = results.get(key, 0.0) + (w2 / wt) * p1 * p2
        # n = 1: single cross-side draw, side chosen by relative pool weight.
        if w1 > 0:
            pre_cats = [(("P", i), h, b) for i, h, b in self._side_categories("prefix", frozenset(), frozenset())]
            suf_cats = [(("S", i), h, b) for i, h, b in self._side_categories("suffix", frozenset(), frozenset())]
            w_junk_pre = self._side_junk_weight("prefix", frozenset(), frozenset())
            w_junk_suf = self._side_junk_weight("suffix", frozenset(), frozenset())
            cats = pre_cats + suf_cats + [(("J", "prefix"), w_junk_pre, 0.0), (("J", "suffix"), w_junk_suf, 0.0)]
            dist = _multi_draw_distribution(cats, 0.0, 1)
            for (h, b, _j), p in dist.items():
                assert len(h) + len(b) <= 1
                if h:
                    (tag,) = h
                elif b:
                    (tag,) = b
                else:
                    continue
                kind, val = tag
                if kind == "J":
                    n_pre, n_suf = (1, 0) if val == "prefix" else (0, 1)
                    key = (frozenset(), frozenset(), n_pre, n_suf)
                else:
                    n_pre, n_suf = (1, 0) if kind == "P" else (0, 1)
                    matched = frozenset({val}) if tag in h else frozenset()
                    blocked = frozenset({val}) if tag in b else frozenset()
                    key = (matched, blocked, n_pre, n_suf)
                results[key] = results.get(key, 0.0) + (w1 / wt) * p
        out = [(m, b, np_, ns_, p) for (m, b, np_, ns_), p in results.items()]
        self._fresh_magic_cache = out
        return out

    def _cross_side_single_draw(self, matched: frozenset, blocked: frozenset, open_sides: set[Side]):
        """One draw (Regal / Exalted) across whichever sides are open."""
        cache_key = (matched, blocked, frozenset(open_sides))
        cached = self._cross_side_cache.get(cache_key)
        if cached is not None:
            return cached
        pre_cats = (
            [(("P", i), h, b) for i, h, b in self._side_categories("prefix", matched, blocked)]
            if "prefix" in open_sides else []
        )
        suf_cats = (
            [(("S", i), h, b) for i, h, b in self._side_categories("suffix", matched, blocked)]
            if "suffix" in open_sides else []
        )
        w_junk_pre = self._side_junk_weight("prefix", matched, blocked) if "prefix" in open_sides else 0.0
        w_junk_suf = self._side_junk_weight("suffix", matched, blocked) if "suffix" in open_sides else 0.0
        cats = pre_cats + suf_cats + [(("J", "prefix"), w_junk_pre, 0.0), (("J", "suffix"), w_junk_suf, 0.0)]
        dist = _multi_draw_distribution(cats, 0.0, 1)
        out = []
        for (h, b, _j), p in dist.items():
            if h:
                (tag,) = h
            elif b:
                (tag,) = b
            else:
                continue
            kind, val = tag
            if kind == "J":
                side = val
                out.append((matched, blocked, side, p))
            else:
                side = "prefix" if kind == "P" else "suffix"
                if tag in h:
                    out.append((matched | {val}, blocked, side, p))
                else:
                    out.append((matched, blocked | {val}, side, p))
        self._cross_side_cache[cache_key] = out
        return out

    # -- MDP construction --------------------------------------------------
    def all_target_indices(self) -> frozenset:
        return frozenset(range(len(self.targets)))

    def build_mdp(self, prices: dict[str, float]) -> MDP[State, str]:
        n_targets = len(self.targets)
        full = self.all_target_indices()

        def cost(state: State, action: str) -> float:
            if action.startswith("essence:"):
                _, ess_key, _idx = action.split(":")
                name = self._essence_name_by_key.get(ess_key, ess_key)
                return prices.get(name, prices.get(ess_key, 0.0))
            return prices.get(action, 0.0)

        def is_done(state: State) -> bool:
            matched, _blocked, rarity, _np, _ns = state
            return rarity == "rare" and matched == full

        def actions(state: State) -> list[str]:
            if is_done(state):
                return []
            _matched, _blocked, rarity, n_pre, n_suf = state
            acts = []
            if rarity == "normal":
                acts.append(constants.CURRENCY_TRANSMUTATION)
                acts.append(constants.CURRENCY_ALCHEMY)
            elif rarity == "magic":
                acts.append(constants.CURRENCY_ALTERATION)
                acts.append(constants.CURRENCY_REGAL)
                if n_pre + n_suf == 1:
                    acts.append(constants.CURRENCY_AUGMENTATION)
            elif rarity == "rare":
                acts.append(constants.CURRENCY_CHAOS)
                if n_pre < constants.RARE_MAX_PREFIXES or n_suf < constants.RARE_MAX_SUFFIXES:
                    acts.append(constants.CURRENCY_EXALTED)
            if rarity in ("normal", "magic", "rare"):
                for i in range(n_targets):
                    for ess_key, name in self._essences.get(i, []):
                        # Skip essences with no known price rather than let
                        # a missing price silently mean "free" -- an
                        # unpriced action must never look artificially
                        # better than priced alternatives.
                        if name in prices or ess_key in prices:
                            acts.append(f"essence:{ess_key}:{i}")
            return acts

        @lru_cache(maxsize=None)
        def transition(state: State, action: str) -> dict[State, float]:
            matched, blocked, rarity, n_pre, n_suf = state
            out: dict[State, float] = {}

            def add(ns: State, p: float) -> None:
                out[ns] = out.get(ns, 0.0) + p

            if action == constants.CURRENCY_TRANSMUTATION or action == constants.CURRENCY_ALTERATION:
                for m, b, np_, ns_, p in self._fresh_magic():
                    add((m, b - m, "magic", np_, ns_), p)
            elif action == constants.CURRENCY_ALCHEMY or action == constants.CURRENCY_CHAOS:
                for m, b, np_, ns_, p in self._fresh_rare_from_scratch():
                    add((m, b - m, "rare", np_, ns_), p)
            elif action == constants.CURRENCY_AUGMENTATION:
                side: Side = "suffix" if n_pre == 1 else "prefix"
                for m, b, filled, p in self._same_side_multi_draw(side, 1, matched, blocked):
                    np_, ns_ = (n_pre + 1, n_suf) if side == "prefix" else (n_pre, n_suf + 1)
                    add((m, b - m, "magic", np_, ns_), p)
            elif action == constants.CURRENCY_REGAL:
                for m, b, side, p in self._cross_side_single_draw(matched, blocked, {"prefix", "suffix"}):
                    np_, ns_ = (n_pre + 1, n_suf) if side == "prefix" else (n_pre, n_suf + 1)
                    add((m, b - m, "rare", np_, ns_), p)
            elif action == constants.CURRENCY_EXALTED:
                open_sides = set()
                if n_pre < constants.RARE_MAX_PREFIXES:
                    open_sides.add("prefix")
                if n_suf < constants.RARE_MAX_SUFFIXES:
                    open_sides.add("suffix")
                for m, b, side, p in self._cross_side_single_draw(matched, blocked, open_sides):
                    np_, ns_ = (n_pre + 1, n_suf) if side == "prefix" else (n_pre, n_suf + 1)
                    add((m, b - m, "rare", np_, ns_), p)
            elif action.startswith("essence:"):
                _, ess_key, idx_s = action.split(":")
                idx = int(idx_s)
                for m, b, np_, ns_, p in self._fresh_rare_from_scratch(forced_target=idx):
                    add((m, b - m, "rare", np_, ns_), p)
            else:
                raise ValueError(f"unknown action {action!r}")
            return out

        start = (frozenset(), frozenset(), "normal", 0, 0)
        absorbing = {(full, frozenset(), "rare", n_pre, n_suf) for n_pre in range(4) for n_suf in range(4)}
        states = _reachable_states(start, actions, transition, absorbing)

        return MDP(
            states=states,
            absorbing=absorbing & set(states),
            actions=actions,
            transition=transition,
            cost=cost,
        )

    def start_state(self) -> State:
        return (frozenset(), frozenset(), "normal", 0, 0)


def _reachable_states(start: State, actions, transition, absorbing: set[State]) -> list[State]:
    seen = {start}
    frontier = [start]
    while frontier:
        nxt = []
        for s in frontier:
            if s in absorbing:
                continue
            for a in actions(s):
                for s2 in transition(s, a):
                    if s2 not in seen:
                        seen.add(s2)
                        nxt.append(s2)
        frontier = nxt
    return list(seen)


@dataclass
class CraftResult:
    expected_cost: float
    expected_steps: float
    policy: dict[State, str]
    start_state: State


# One action per rarity that's guaranteed to make rarity *progress*
# (normal/magic -> rare) rather than just re-rolling in place. This matters:
# Alteration re-rolls a magic item but always stays magic, so a policy that
# picked Alteration for every magic state (plausible-looking as "the cheap
# full-reset action") would trap those states in a closed communicating
# class that never reaches the rare-only absorbing set -- an improper
# policy, which makes (I - Q) exactly singular. Regal always promotes
# magic -> rare, so it can't create that trap.
_RARITY_PROGRESS_ACTION = {
    "normal": constants.CURRENCY_ALCHEMY,
    "magic": constants.CURRENCY_REGAL,
    "rare": constants.CURRENCY_CHAOS,
}


def _safe_initial_policy(mdp: MDP[State, str]) -> dict[State, str]:
    """A policy guaranteed to reach absorption with probability 1, suitable
    as policy_iteration's starting point regardless of how the rest of the
    action space is shaped. Every non-absorbing state picks the action from
    `_RARITY_PROGRESS_ACTION` for its rarity (falling back to whatever's
    available if that specific action isn't offered), which -- combined
    with CraftingProblem's hit_weight > 0 validation -- guarantees no
    rarity-locked cycle can form."""
    policy = {}
    for s in mdp.transient_states():
        acts = mdp.actions(s)
        _matched, _blocked, rarity, _n_pre, _n_suf = s
        preferred = _RARITY_PROGRESS_ACTION[rarity]
        policy[s] = preferred if preferred in acts else acts[0]
    return policy


def solve(problem: CraftingProblem, prices: dict[str, float]) -> CraftResult:
    """Cheapest-in-expectation crafting policy for `problem` under `prices`
    (currency name -> cost in a common unit, e.g. Chaos Orbs), plus the
    expected number of currency uses ("steps") that policy takes."""
    from .markov import evaluate_policy, policy_iteration

    mdp = problem.build_mdp(prices)
    V, policy = policy_iteration(mdp, initial_policy=_safe_initial_policy(mdp))
    # Expected step count (currency uses) under that same policy: reuse the
    # MDP with a flat unit cost per action instead of currency price.
    price_cost = mdp.cost
    mdp.cost = lambda s, a: 1.0
    steps = evaluate_policy(mdp, policy)
    mdp.cost = price_cost
    start = problem.start_state()
    return CraftResult(
        expected_cost=V[start],
        expected_steps=steps[start],
        policy=policy,
        start_state=start,
    )
