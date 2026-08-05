from poe1crafter.affix_pool import eligible_mods, mod_weight
from poe1crafter.data_loader import BaseItemDef, ModDef


def _mod(id_, gen_type, group, spawn_weights, gen_weights=(), required_level=1):
    return ModDef(
        id=id_, name=id_, domain="item", generation_type=gen_type, groups=(group,),
        required_level=required_level, spawn_weights=tuple(spawn_weights),
        generation_weights=tuple(gen_weights), stats=(), is_essence_only=False,
        adds_tags=(), implicit_tags=(),
    )


def test_mod_weight_first_match_tag_rule():
    # spawn_weights is walked in order; first matching tag wins, even if a
    # later entry would also match.
    m = _mod("m1", "prefix", "G", [("ring", 500), ("default", 100)])
    assert mod_weight(m, frozenset({"ring", "default"})) == 500
    assert mod_weight(m, frozenset({"default"})) == 100
    assert mod_weight(m, frozenset({"amulet"})) == 0  # no matching tag at all


def test_mod_weight_zero_excludes():
    m = _mod("m1", "prefix", "G", [("amulet", 0), ("default", 100)])
    assert mod_weight(m, frozenset({"amulet"})) == 0
    assert mod_weight(m, frozenset({"default"})) == 100


def test_mod_weight_generation_weights_multiplier():
    m = _mod("m1", "prefix", "G", [("default", 1000)], gen_weights=[("has_caster_mod", 50), ("default", 100)])
    assert mod_weight(m, frozenset({"default", "has_caster_mod"})) == 500
    assert mod_weight(m, frozenset({"default"})) == 1000


def test_mod_weight_generation_weights_no_match_excludes():
    m = _mod("m1", "prefix", "G", [("default", 1000)], gen_weights=[("has_caster_mod", 50)])
    assert mod_weight(m, frozenset({"default"})) == 0


def _fake_data():
    from poe1crafter.data_loader import RePoEData

    mods = {
        "life": _mod("life", "prefix", "Life", [("testitem", 1000)]),
        "highlvl": _mod("highlvl", "prefix", "HighLvl", [("testitem", 1000)], required_level=90),
        "other_domain": ModDef(
            id="other_domain", name="x", domain="flask", generation_type="prefix",
            groups=("X",), required_level=1, spawn_weights=(("testitem", 1000),),
            generation_weights=(), stats=(), is_essence_only=False, adds_tags=(), implicit_tags=(),
        ),
    }
    base = BaseItemDef(
        key="fake", name="Fake Item", item_class="Test", domain="item",
        drop_level=1, tags=frozenset({"testitem", "default"}), implicits=(),
    )
    return RePoEData(mods=mods, base_items={"fake": base}, essences={}, fossils={}, tags=[], mod_types={}), base


def test_eligible_mods_filters_domain_level_and_weight():
    data, base = _fake_data()
    pool = eligible_mods(data, base, item_level=50, generation_type="prefix")
    ids = {wm.mod.id for wm in pool}
    assert ids == {"life"}  # highlvl excluded by required_level, other_domain by domain

    pool_90 = eligible_mods(data, base, item_level=90, generation_type="prefix")
    assert {wm.mod.id for wm in pool_90} == {"life", "highlvl"}
