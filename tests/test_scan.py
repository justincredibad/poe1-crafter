import pathlib

import pytest

from poe1crafter import data_loader
from poe1crafter.pricing import PriceBook
from poe1crafter.scan import Recipe, RecipeTarget, build_price_map, evaluate_recipe, load_recipes, scan

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_build_price_map_requires_core_currencies():
    pb = PriceBook(prices={"Chaos Orb": 1.0})  # missing the rest
    with pytest.raises(KeyError):
        build_price_map(pb)


def test_load_shipped_recipes():
    recipes = load_recipes(REPO_ROOT / "data" / "recipes.json")
    assert len(recipes) >= 5
    for r in recipes:
        assert r.sell_price_chaos > 0
        assert r.targets


def test_evaluate_recipe_unknown_base_item_reports_error():
    data = data_loader.load()
    pb = PriceBook.load()
    bad = Recipe(
        name="bad", base_item_name="Not A Real Base Item XYZ", item_level=80,
        targets=[RecipeTarget(side="prefix", group="IncreasedLife")],
        sell_price_chaos=10.0,
    )
    result = evaluate_recipe(data, pb, bad)
    assert result.error is not None


def test_scan_ranks_by_profit_descending():
    data = data_loader.load()
    pb = PriceBook.load()
    cheap_easy = Recipe(
        name="cheap and easy", base_item_name="Agate Amulet", item_level=85,
        targets=[RecipeTarget(side="prefix", group="IncreasedLife", n_tiers=8)],
        sell_price_chaos=50.0,
    )
    expensive_hard = Recipe(
        name="narrow and pricey", base_item_name="Agate Amulet", item_level=85,
        targets=[
            RecipeTarget(side="prefix", group="IncreasedLife", n_tiers=1),
            RecipeTarget(side="suffix", group="IncreasedCastSpeed", n_tiers=1),
        ],
        sell_price_chaos=6.0,
    )
    results = scan(data, pb, [expensive_hard, cheap_easy])
    assert [r.recipe.name for r in results] == ["cheap and easy", "narrow and pricey"]
    assert results[0].expected_profit_chaos > results[1].expected_profit_chaos
