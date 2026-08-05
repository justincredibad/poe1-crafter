"""Profitability scanner: turn a catalog of candidate crafts into a ranked
list of expected-profit-per-attempt, using the crafting-cost model in
strategies.py and prices from pricing.py.

The "recipe" catalog (data/recipes.json) is the one piece of this project
that has to be curated by a human: how much a *finished* rare with a given
mod combo actually sells for isn't something poe.ninja tracks (it only has
bulk currency/base/unique prices, not the combinatorial space of rare
items) -- it's a market judgment call the same way it is for a real
crafter pricing a listing. `sell_price_chaos` on each recipe is exactly
that judgment call, made explicit and inspectable rather than hidden.
"""

from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass, field

from . import constants
from .data_loader import RePoEData
from .pricing import PriceBook
from .strategies import CraftingProblem, TargetMod, solve, top_tier_target

CURRENCY_ACTIONS = [
    constants.CURRENCY_TRANSMUTATION,
    constants.CURRENCY_ALTERATION,
    constants.CURRENCY_AUGMENTATION,
    constants.CURRENCY_REGAL,
    constants.CURRENCY_EXALTED,
    constants.CURRENCY_CHAOS,
    constants.CURRENCY_ALCHEMY,
]


@dataclass
class RecipeTarget:
    side: str
    group: str
    n_tiers: int = 1
    label: str = ""


@dataclass
class Recipe:
    name: str
    base_item_name: str
    item_level: int
    targets: list[RecipeTarget]
    sell_price_chaos: float
    base_item_cost_chaos: float = 0.0
    notes: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "Recipe":
        return cls(
            name=d["name"],
            base_item_name=d["base_item_name"],
            item_level=d["item_level"],
            targets=[RecipeTarget(**t) for t in d["targets"]],
            sell_price_chaos=d["sell_price_chaos"],
            base_item_cost_chaos=d.get("base_item_cost_chaos", 0.0),
            notes=d.get("notes", ""),
        )


def load_recipes(path: pathlib.Path) -> list[Recipe]:
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    return [Recipe.from_dict(d) for d in raw["recipes"]]


@dataclass
class ScanResult:
    recipe: Recipe
    expected_cost_chaos: float
    expected_steps: float
    expected_profit_chaos: float
    roi: float  # profit / cost; "how many multiples of your currency spend you clear"
    resolved_targets: list[TargetMod] = field(default_factory=list)
    error: str | None = None


def build_price_map(price_book: PriceBook) -> dict[str, float]:
    missing = [c for c in CURRENCY_ACTIONS if c not in price_book.prices]
    if missing:
        raise KeyError(
            f"price book is missing core currencies {missing!r} -- the solver "
            "would otherwise treat them as free, which silently biases every "
            "result. Add them to the price snapshot."
        )
    prices = {c: price_book.get(c) for c in CURRENCY_ACTIONS}
    prices.update(price_book.prices)  # essence/fossil names by their display name
    return prices


def evaluate_recipe(data: RePoEData, price_book: PriceBook, recipe: Recipe) -> ScanResult:
    try:
        base = data.base_item(recipe.base_item_name)
    except KeyError as e:
        return ScanResult(recipe, float("nan"), float("nan"), float("nan"), float("nan"), error=str(e))

    try:
        targets = [
            top_tier_target(data, base, recipe.item_level, t.group, t.side, t.n_tiers, t.label)
            for t in recipe.targets
        ]
    except ValueError as e:
        return ScanResult(recipe, float("nan"), float("nan"), float("nan"), float("nan"), error=str(e))

    problem = CraftingProblem(data=data, base_item=base, item_level=recipe.item_level, targets=targets)
    prices = build_price_map(price_book)
    result = solve(problem, prices)

    base_item_cost = recipe.base_item_cost_chaos or price_book.get(recipe.base_item_name, 0.0)
    total_cost = result.expected_cost + base_item_cost
    profit = recipe.sell_price_chaos - total_cost
    roi = profit / total_cost if total_cost > 0 else float("inf")

    return ScanResult(
        recipe=recipe,
        expected_cost_chaos=total_cost,
        expected_steps=result.expected_steps,
        expected_profit_chaos=profit,
        roi=roi,
        resolved_targets=targets,
    )


def scan(data: RePoEData, price_book: PriceBook, recipes: list[Recipe]) -> list[ScanResult]:
    results = [evaluate_recipe(data, price_book, r) for r in recipes]
    results.sort(key=lambda r: (r.error is not None, -(r.expected_profit_chaos if r.error is None else 0)))
    return results
