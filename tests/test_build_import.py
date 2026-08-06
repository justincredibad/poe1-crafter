import pytest

from poe1crafter import data_loader
from poe1crafter.build_import import (
    RELEVANT_ITEM_CLASSES,
    build_recipe_candidate,
    influence_extra_tags,
    match_item_mod,
    normalize_mod_text,
    recipe_candidate_to_dict,
)


def test_normalize_mod_text_keeps_sign_blanks_digits():
    # Regression: an earlier version of the regex consumed the leading
    # +/- into the "#" placeholder, so "+97 to maximum Life" normalized to
    # "# to maximum life" (no leading +) and silently never matched
    # MOD_TEXT_TO_STAT_ID's "+# to maximum life" key.
    assert normalize_mod_text("+97 to maximum Life") == "+# to maximum life"
    assert normalize_mod_text("+48% to Lightning Resistance") == "+#% to lightning resistance"
    assert normalize_mod_text("30% increased Movement Speed") == "#% increased movement speed"


def test_normalize_mod_text_handles_decimals_and_whitespace():
    assert normalize_mod_text("  +12.5% increased Cast Speed  ") == "+#% increased cast speed"


def test_match_item_mod_finds_real_mod_and_tier():
    data = data_loader.load()
    base = data.base_item("Agate Amulet")
    # IncreasedLife8 at ilvl 85 covers [80, 89]; see the affix_pool
    # exploration in this project's history.
    m = match_item_mod(data, base, 85, "+85 to maximum Life")
    assert m is not None
    assert m.side == "prefix"
    assert m.group == "IncreasedLife"
    assert m.mod_id == "IncreasedLife8"
    assert m.tier_rank == 1


def test_match_item_mod_unmapped_pattern_returns_none():
    data = data_loader.load()
    base = data.base_item("Agate Amulet")
    assert match_item_mod(data, base, 85, "Enemies you kill explode dealing 5% of their Life as Physical Damage") is None


def test_match_item_mod_value_outside_any_tier_returns_none():
    data = data_loader.load()
    base = data.base_item("Vermillion Ring")
    # Rings structurally cap around T7 life (higher tiers exclude 'ring'
    # in their spawn_weights) -- a value beyond every tier's range must
    # not be force-matched to the closest one.
    assert match_item_mod(data, base, 90, "+9999 to maximum Life") is None


def test_match_item_mod_wrong_slot_for_group_returns_none():
    data = data_loader.load()
    # Movement Velocity only spawns on boots; asking on a ring must not
    # match anything.
    base = data.base_item("Vermillion Ring")
    assert match_item_mod(data, base, 90, "30% increased Movement Speed") is None


def _fake_item(base_type: str, ilvl: int, mods: list[tuple[str, bool]], rarity: str = "Rare") -> dict:
    return {
        "rarity": rarity,
        "baseType": base_type,
        "name": "Test Item",
        "ilvl": ilvl,
        "explicitMods": [
            {"description": desc, **({"flags": {"crafted": True}} if crafted else {})}
            for desc, crafted in mods
        ],
    }


def test_build_recipe_candidate_requires_min_targets():
    data = data_loader.load()
    item = _fake_item("Agate Amulet", 85, [("+85 to maximum Life", False)])
    assert build_recipe_candidate(data, item, "test", "TestLeague", min_targets=2) is None


def test_build_recipe_candidate_keeps_all_six_matched_mods():
    # Regression: an earlier version capped max_targets at 3 by default,
    # silently discarding real matches beyond the first 3 (found via a
    # real "Iron Ring" with 4 matched mods truncated to 3). A rare can
    # have up to 3 prefixes + 3 suffixes -- all 6 should survive when all
    # 6 are matchable.
    data = data_loader.load()
    item = _fake_item("Astral Plate", 90, [
        ("+120 to maximum Life", False),
        ("+48% to Fire Resistance", False),
        ("+48% to Cold Resistance", False),
        ("+48% to Lightning Resistance", False),
        ("+30% to Chaos Resistance", False),
        ("+40 to Strength", False),
    ])
    cand = build_recipe_candidate(data, item, "test", "TestLeague", min_targets=2)
    assert cand is not None
    assert len(cand.matches) == 6


def test_build_recipe_candidate_notes_mention_implicits_not_league_hardcoded():
    data = data_loader.load()
    item = _fake_item("Agate Amulet", 85, [
        ("+85 to maximum Life", False), ("+35% to Chaos Resistance", False),
    ])
    item["implicitMods"] = [{"description": "16% increased Mana Regeneration Rate"}]
    cand = build_recipe_candidate(data, item, "test", "SomeOtherLeague", min_targets=2)
    assert cand is not None
    assert "SomeOtherLeague" in cand.notes
    assert "Allflame" not in cand.notes
    assert "16% increased Mana Regeneration Rate" in cand.notes


def test_build_recipe_candidate_labels_eldritch_implicits():
    data = data_loader.load()
    item = _fake_item("Astral Plate", 85, [
        ("+85 to maximum Life", False), ("+35% to Chaos Resistance", False),
    ])
    item["implicitMods"] = [
        {"description": "23% chance to Avoid Elemental Ailments"},
        {"description": "Drops Brittle Ground while moving, lasting 2 seconds"},
    ]
    item["searing"] = True
    item["tangled"] = True
    cand = build_recipe_candidate(data, item, "test", "TestLeague", min_targets=2)
    assert cand is not None
    assert "Searing Exarch" in cand.notes
    assert "Eater of Worlds" in cand.notes
    assert "23% chance to Avoid Elemental Ailments" in cand.notes


def test_build_recipe_candidate_skips_crafted_mods():
    data = data_loader.load()
    item = _fake_item("Agate Amulet", 85, [
        ("+85 to maximum Life", False),
        ("+20% to Fire Resistance", True),  # crafted -- shouldn't count
        ("+35% to Chaos Resistance", False),
    ])
    cand = build_recipe_candidate(data, item, "test", "TestLeague", min_targets=2)
    assert cand is not None
    groups = {m.group for m in cand.matches}
    assert "FireResistance" not in groups
    assert "IncreasedLife" in groups and "ChaosResistance" in groups


def test_match_item_mod_handles_global_critical_strike_wording():
    # Regression: GGG's rendered text for these two mods includes "Global"
    # ("+#% to Global Critical Strike Multiplier" / "#% increased Global
    # Critical Strike Chance"), but the mapping table only had the
    # non-"Global" wording, so a real "+23% to Global Critical Strike
    # Multiplier" line matched nothing at all.
    data = data_loader.load()
    base = data.base_item("Agate Amulet")
    m = match_item_mod(data, base, 85, "+15% to Global Critical Strike Multiplier")
    assert m is not None and m.group == "CriticalStrikeMultiplier"
    m2 = match_item_mod(data, base, 85, "20% increased Global Critical Strike Chance")
    assert m2 is not None and m2.group == "CriticalStrikeChanceIncrease"


def test_influence_extra_tags_uses_conqueror_monster_form_names():
    # Regression: the API's `influences` dict is keyed by conqueror name
    # (warlord, hunter, redeemer, crusader, shaper, elder), but RePoE's
    # spawn_weight tags for the four "Conquerors of the Atlas" influences
    # use each conqueror's monster-form name instead -- Drox the Warlord's
    # beast form is "the Adjudicator", so it's "helmet_adjudicator", not
    # "helmet_warlord". Shaper/Elder use their own name directly.
    data = data_loader.load()
    base = data.base_item("Blizzard Crown")
    tags = influence_extra_tags(base, {"warlord": True})
    assert "helmet_adjudicator" in tags
    assert not any("warlord" in t for t in tags)

    tags_shaper = influence_extra_tags(base, {"shaper": True})
    assert "helmet_shaper" in tags_shaper


def test_match_item_mod_finds_influence_exclusive_mod_with_correct_tag():
    data = data_loader.load()
    base = data.base_item("Blizzard Crown")
    tags = influence_extra_tags(base, {"warlord": True})
    # CriticalStrikeMultiplierInfluence1 (helmet_adjudicator-only, [11,13])
    # isn't reachable at all without the influence tag.
    assert match_item_mod(data, base, 87, "+12% to Global Critical Strike Multiplier") is None
    m = match_item_mod(data, base, 87, "+12% to Global Critical Strike Multiplier", extra_tags=tags)
    assert m is not None
    assert m.mod_id == "CriticalStrikeMultiplierInfluence1"


def test_build_recipe_candidate_labels_influence_exclusive_mods_instead_of_dropping_silently():
    data = data_loader.load()
    item = {
        "rarity": "Rare", "baseType": "Blizzard Crown", "name": "Test", "ilvl": 87,
        "influences": {"warlord": True},
        "explicitMods": [
            {"description": "+46% to Lightning Resistance"},
            {"description": "+35% to Chaos Resistance"},
            {"description": "+12% to Global Critical Strike Multiplier"},
        ],
    }
    cand = build_recipe_candidate(data, item, "test", "TestLeague", min_targets=2)
    assert cand is not None
    assert len(cand.matches) == 2  # the influence-exclusive mod isn't a target
    assert "Warlord-influenced" in cand.notes
    assert "Global Critical Strike Multiplier" in cand.notes
    assert "Awakener's Orb" in cand.notes


def test_build_recipe_candidate_notes_unrecognized_mods_instead_of_dropping_silently():
    data = data_loader.load()
    item = _fake_item("Agate Amulet", 85, [
        ("+85 to maximum Life", False),
        ("+35% to Chaos Resistance", False),
        ("Some Totally Made Up Mod Text That Matches Nothing", False),
    ])
    cand = build_recipe_candidate(data, item, "test", "TestLeague", min_targets=2)
    assert cand is not None
    assert "Some Totally Made Up Mod Text That Matches Nothing" in cand.notes


def test_match_item_mod_finds_hybrid_mods():
    # Regression: match_item_mod used to require len(mod.stats) == 1,
    # silently discarding every hybrid mod (e.g. a combined local-Armour +
    # Life prefix) entirely -- a real "Golem Mitts" (Hydrascale Gauntlets)
    # item surfaced this: LocalBaseArmourAndLife1 has two stats
    # (local_base_physical_damage_reduction_rating, base_maximum_life),
    # each of which renders as its own tooltip line and must be matchable
    # via that specific stat's own [min, max] range.
    data = data_loader.load()
    base = data.base_item("Astral Plate")
    armour_line = match_item_mod(data, base, 40, "+26 to Armour")
    life_line = match_item_mod(data, base, 40, "+20 to maximum Life")
    assert armour_line is not None and life_line is not None
    assert armour_line.mod_id == life_line.mod_id == "LocalBaseArmourAndLife1"
    assert armour_line.group == life_line.group == "BaseLocalDefencesAndLife"


def test_build_recipe_candidate_dedupes_hybrid_mod_to_one_target():
    # A hybrid mod's two stat lines must collapse to one target, not two
    # -- they come from a single prefix/suffix slot.
    data = data_loader.load()
    item = _fake_item("Astral Plate", 40, [
        ("+26 to Armour", False),
        ("+20 to maximum Life", False),
        ("+15 to Strength", False),
    ])
    cand = build_recipe_candidate(data, item, "test", "TestLeague", min_targets=2)
    assert cand is not None
    assert len(cand.matches) == 2
    mod_ids = {m.mod_id for m in cand.matches}
    assert mod_ids == {"LocalBaseArmourAndLife1", "Strength2"}


def test_build_recipe_candidate_ignores_non_rare():
    data = data_loader.load()
    item = _fake_item("Agate Amulet", 85, [
        ("+85 to maximum Life", False), ("+35% to Chaos Resistance", False),
    ], rarity="Magic")
    assert build_recipe_candidate(data, item, "test", "TestLeague") is None


def test_build_recipe_candidate_unknown_base_returns_none():
    data = data_loader.load()
    item = _fake_item("Not A Real Base XYZ", 85, [
        ("+85 to maximum Life", False), ("+35% to Chaos Resistance", False),
    ])
    assert build_recipe_candidate(data, item, "test", "TestLeague") is None


def test_recipe_candidate_to_dict_widens_tiers_and_solves():
    from poe1crafter import constants
    from poe1crafter.scan import Recipe, evaluate_recipe
    from poe1crafter.pricing import PriceBook, SAMPLE_PRICES_PATH

    data = data_loader.load()
    item = _fake_item("Agate Amulet", 85, [
        ("+85 to maximum Life", False), ("+35% to Chaos Resistance", False),
    ])
    cand = build_recipe_candidate(data, item, "test", "TestLeague", min_targets=2)
    assert cand is not None
    d = recipe_candidate_to_dict(cand, tier_slack=2)
    assert all(t["n_tiers"] >= 1 for t in d["targets"])
    # tier 1 + slack 2, capped at how many tiers actually exist
    life_target = next(t for t in d["targets"] if t["group"] == "IncreasedLife")
    assert life_target["n_tiers"] == 3

    recipe = Recipe.from_dict({**d, "sell_price_chaos": d["sell_price_chaos"]})
    pb = PriceBook.load(SAMPLE_PRICES_PATH)
    result = evaluate_recipe(data, pb, recipe)
    assert result.error is None
    assert result.expected_cost_chaos > 0


def test_relevant_item_classes_excludes_flasks_and_gems():
    assert "Boots" in RELEVANT_ITEM_CLASSES
    assert "Life Flask" not in RELEVANT_ITEM_CLASSES
    assert "Active Skill Gem" not in RELEVANT_ITEM_CLASSES
