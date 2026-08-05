import pytest

from poe1crafter import constants
from poe1crafter.data_loader import BaseItemDef, ModDef, RePoEData
from poe1crafter.simulate import estimate
from poe1crafter.strategies import CraftingProblem, TargetMod, solve


def _mod(id_, gen_type, group, weight):
    return ModDef(
        id=id_, name=id_, domain="item", generation_type=gen_type, groups=(group,),
        required_level=1, spawn_weights=(("testitem", weight),),
        generation_weights=(), stats=(), is_essence_only=False, adds_tags=(), implicit_tags=(),
    )


@pytest.fixture
def synthetic_problem():
    mods = {
        "P_TARGET": _mod("P_TARGET", "prefix", "GTP", 100),
        "P_OTHER_SAMEGROUP": _mod("P_OTHER_SAMEGROUP", "prefix", "GTP", 300),
        "S_JUNK": _mod("S_JUNK", "suffix", "GJS", 1000),
    }
    for i in range(60):
        mods[f"P_JUNK{i}"] = _mod(f"P_JUNK{i}", "prefix", f"GJ{i}", 10)
    base = BaseItemDef(key="fake", name="Fake Test Item", item_class="TestClass", domain="item",
                        drop_level=1, tags=frozenset({"default", "testitem"}), implicits=())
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


def test_monte_carlo_agrees_with_analytical(synthetic_problem):
    result = solve(synthetic_problem, _ALL_CURRENCY_PRICES)
    sim = estimate(synthetic_problem, result.policy, _ALL_CURRENCY_PRICES, n_runs=4000, seed=42)

    # 4-sigma band around the Monte Carlo mean should contain the exact
    # analytical value; this is a real statistical assertion, not just a
    # loose sanity check, so a genuine modeling divergence would fail it.
    band = 4 * sim.cost_stderr
    assert abs(sim.mean_cost - result.expected_cost) < band
