import pytest

from poe1crafter import constants, data_loader
from poe1crafter.data_loader import BaseItemDef, ModDef, RePoEData
from poe1crafter.strategies import CraftingProblem, TargetMod, solve, top_tier_target


def _mod(id_, gen_type, group, weight, required_level=1):
    return ModDef(
        id=id_, name=id_, domain="item", generation_type=gen_type, groups=(group,),
        required_level=required_level, spawn_weights=(("testitem", weight),),
        generation_weights=(), stats=(), is_essence_only=False, adds_tags=(), implicit_tags=(),
    )


@pytest.fixture
def synthetic_problem():
    """A hand-computable pool: one prefix group with a target mod (weight
    100) and a same-group "wrong tier" mod (weight 300), plus 60 small,
    distinct-group junk prefixes (weight 10 each, mirroring how real PoE
    pools are shaped -- many small mods, not one big one) and a pure-junk
    suffix side."""
    mods = {
        "P_TARGET": _mod("P_TARGET", "prefix", "GTP", 100),
        "P_OTHER_SAMEGROUP": _mod("P_OTHER_SAMEGROUP", "prefix", "GTP", 300),
        "S_JUNK": _mod("S_JUNK", "suffix", "GJS", 1000),
    }
    for i in range(60):
        mods[f"P_JUNK{i}"] = _mod(f"P_JUNK{i}", "prefix", f"GJ{i}", 10)
    base = BaseItemDef(
        key="fake", name="Fake Test Item", item_class="TestClass", domain="item",
        drop_level=1, tags=frozenset({"default", "testitem"}), implicits=(),
    )
    data = RePoEData(mods=mods, base_items={"fake": base}, essences={}, fossils={}, tags=[], mod_types={})
    target = TargetMod(side="prefix", group="GTP", mod_ids=frozenset({"P_TARGET"}))
    return CraftingProblem(data=data, base_item=base, item_level=1, targets=[target])


_ALL_CURRENCY_PRICES = {
    constants.CURRENCY_TRANSMUTATION: 1.0,
    constants.CURRENCY_ALTERATION: 1.0,
    constants.CURRENCY_AUGMENTATION: 1.0,
    constants.CURRENCY_REGAL: 1.0,
    constants.CURRENCY_EXALTED: 1.0,
    constants.CURRENCY_CHAOS: 1.0,
    constants.CURRENCY_ALCHEMY: 1.0,
}


def test_single_target_matches_geometric_chaos_spam(synthetic_problem):
    # With all currencies priced equally at 1, and a target only reachable
    # via full rerolls, the optimal policy degenerates to "spam the
    # cheapest full-reroll action" -- a pure geometric process. Hand
    # derivation: P(a from-scratch rare roll hits the target in some
    # prefix draw) = 0.168 (see the module docstring-adjacent math in
    # strategies.py); expected cost = 1/0.168.
    result = solve(synthetic_problem, _ALL_CURRENCY_PRICES)
    dist = synthetic_problem._fresh_rare_from_scratch()
    p_hit = sum(p for m, b, np_, ns_, p in dist if 0 in m)
    assert result.expected_cost == pytest.approx(1 / p_hit, rel=1e-6)
    assert result.expected_steps == pytest.approx(1 / p_hit, rel=1e-6)


def test_essence_forces_target_deterministically(synthetic_problem):
    data = synthetic_problem.data
    essences = {
        "FakeEssence": {
            "mods": {"TestClass": "P_TARGET"},
            "name": "Essence of Testing",
            "item_level_restriction": None,
        }
    }
    data.essences.update(essences)
    problem = CraftingProblem(data=data, base_item=synthetic_problem.base_item, item_level=1,
                               targets=synthetic_problem.targets)
    assert problem._essences[0] == [("FakeEssence", "Essence of Testing")]

    prices = dict(_ALL_CURRENCY_PRICES)
    prices["Essence of Testing"] = 0.5
    result = solve(problem, prices)
    assert result.expected_cost == pytest.approx(0.5)
    assert result.policy[result.start_state] == "essence:FakeEssence:0"

    # If the essence is expensive, the solver should fall back to spam.
    prices["Essence of Testing"] = 500.0
    result_expensive = solve(problem, prices)
    assert result_expensive.expected_cost < 500.0
    assert not result_expensive.policy[result_expensive.start_state].startswith("essence:")


def test_multi_target_beats_naive_full_reroll_spam():
    # Two targets (one per side) should let the optimal policy lock in
    # partial progress (Regal/Exalt) instead of always discarding it on a
    # full reroll -- so its expected cost must be strictly better than
    # pure chaos-spam's geometric cost for hitting both at once.
    mods = {
        "P_TARGET": _mod("P_TARGET", "prefix", "GTP", 100),
        "S_TARGET": _mod("S_TARGET", "suffix", "GTS", 150),
        "S_JUNK": _mod("S_JUNK", "suffix", "GJS", 850),
    }
    for i in range(90):
        mods[f"P_JUNK{i}"] = _mod(f"P_JUNK{i}", "prefix", f"GJ{i}", 10)
    base = BaseItemDef(key="fake", name="Fake Test Item", item_class="TestClass", domain="item",
                        drop_level=1, tags=frozenset({"default", "testitem"}), implicits=())
    data = RePoEData(mods=mods, base_items={"fake": base}, essences={}, fossils={}, tags=[], mod_types={})
    t_pre = TargetMod(side="prefix", group="GTP", mod_ids=frozenset({"P_TARGET"}))
    t_suf = TargetMod(side="suffix", group="GTS", mod_ids=frozenset({"S_TARGET"}))
    problem = CraftingProblem(data=data, base_item=base, item_level=1, targets=[t_pre, t_suf])

    result = solve(problem, _ALL_CURRENCY_PRICES)
    dist = problem._fresh_rare_from_scratch()
    p_both = sum(p for m, b, np_, ns_, p in dist if {0, 1} <= m)
    naive_geometric = 1 / p_both
    assert result.expected_cost < naive_geometric


def test_infeasible_target_raises_clear_error():
    mods = {"S_ONLY": _mod("S_ONLY", "suffix", "G", 1000)}
    base = BaseItemDef(key="fake", name="Fake Test Item", item_class="TestClass", domain="item",
                        drop_level=1, tags=frozenset({"default", "testitem"}), implicits=())
    data = RePoEData(mods=mods, base_items={"fake": base}, essences={}, fossils={}, tags=[], mod_types={})
    # asking for a prefix mod that doesn't exist in the (suffix-only) pool
    bad_target = TargetMod(side="prefix", group="G", mod_ids=frozenset({"S_ONLY"}))
    with pytest.raises(ValueError):
        CraftingProblem(data=data, base_item=base, item_level=1, targets=[bad_target])


def test_top_tier_target_picks_highest_required_level_mods():
    data = data_loader.load()
    base = data.base_item("Agate Amulet")
    t = top_tier_target(data, base, item_level=85, group="IncreasedLife", side="prefix", n_tiers=2)
    assert t.mod_ids == {"IncreasedLife8", "IncreasedLife7"}


def test_real_data_multi_suffix_target_does_not_produce_improper_policy():
    # Regression test: Astral Plate + a life prefix + two resistance
    # suffixes used to blow up with a garbage (astronomically large
    # negative) expected cost because the naive "safe initial policy"
    # picked Alteration for every magic state, which never leaves magic
    # rarity and so can never reach the rare-only absorbing set -- an
    # improper policy that made (I - Q) exactly singular. Fixed by
    # picking Regal (which always promotes magic -> rare) instead.
    data = data_loader.load()
    base = data.base_item("Astral Plate")
    targets = [
        top_tier_target(data, base, 86, "IncreasedLife", "prefix", 5),
        top_tier_target(data, base, 86, "FireResistance", "suffix", 4),
        top_tier_target(data, base, 86, "ColdResistance", "suffix", 4),
    ]
    problem = CraftingProblem(data=data, base_item=base, item_level=86, targets=targets)
    prices = {
        constants.CURRENCY_TRANSMUTATION: 0.015, constants.CURRENCY_ALTERATION: 0.02,
        constants.CURRENCY_AUGMENTATION: 0.02, constants.CURRENCY_REGAL: 0.15,
        constants.CURRENCY_EXALTED: 12.0, constants.CURRENCY_CHAOS: 1.0,
        constants.CURRENCY_ALCHEMY: 0.3,
    }
    result = solve(problem, prices)
    assert 0 < result.expected_cost < 10_000
    assert 0 < result.expected_steps < 1_000_000
