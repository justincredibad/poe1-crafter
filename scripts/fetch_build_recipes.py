#!/usr/bin/env python3
"""Generate recipe.json candidates from real endgame characters' gear.

Picks one public, high-level character per distinct ascendancy off the
official Path of Exile ladder API (the same data source poe.ninja's own
build browser is built on -- poe.ninja's own builds endpoint is
undocumented/unsupported for third parties and explicitly asks not to be
hit directly, see src/poe1crafter/build_import.py's docstring), pulls
their equipped Rare items, and maps each item's explicit mods back to
real RePoE mod groups to build target-mod recipe candidates.

For each candidate, also looks up a *real* sell price by searching the
official trade API (no login needed, see src/poe1crafter/trade_price.py)
for currently-listed items matching the same target mods -- this replaces
the earlier order-of-magnitude heuristic wherever live comps exist (which
turned out to matter a lot: an "SpellDamage + EnergyShield" Agate Amulet
combo the heuristic guessed at ~76c actually has 78 live listings
starting around 1-2c, since accepting several tiers makes it a very
common roll). Falls back to the heuristic when nothing is currently
listed for that exact combo. Use --no-trade-price to skip this and go
heuristic-only (faster, no extra network calls).

This is a *candidate generator*, not an auto-merge into data/recipes.json
-- not every matched combo is necessarily a sensible crafting target
(e.g. two mods that don't actually make sense as a combined goal).
Review the output JSON and copy the entries worth keeping into
data/recipes.json by hand.

Usage:
    python scripts/fetch_build_recipes.py Allflame
    python scripts/fetch_build_recipes.py Allflame --classes 7 --out data/recipes_from_builds.json
    python scripts/fetch_build_recipes.py Allflame --no-trade-price
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))

from poe1crafter import data_loader  # noqa: E402
from poe1crafter.build_import import (  # noqa: E402
    build_recipe_candidate,
    fetch_character_items,
    pick_one_public_character_per_class,
    recipe_candidate_to_dict,
)
from poe1crafter.pricing import DEFAULT_PRICES_PATH, PriceBook  # noqa: E402
from poe1crafter.scan import RecipeTarget  # noqa: E402
from poe1crafter.trade_price import estimate_sell_price_from_trade  # noqa: E402


def _attach_trade_price(recipe_dict: dict, data, price_book: PriceBook, league: str, request_delay: float) -> None:
    base = data.base_item(recipe_dict["base_item_name"])
    targets = [RecipeTarget(side=t["side"], group=t["group"], n_tiers=t["n_tiers"]) for t in recipe_dict["targets"]]
    try:
        est = estimate_sell_price_from_trade(
            league, data, price_book, base, recipe_dict["item_level"], targets, request_delay=request_delay,
        )
    except Exception as exc:  # noqa: BLE001 -- best-effort; heuristic estimate already in the dict
        print(f"    trade lookup failed ({exc}), keeping heuristic estimate")
        return
    if est is None:
        recipe_dict["notes"] += " No live trade listings currently match this exact combo; sell_price_chaos is the heuristic estimate."
        return
    heuristic = recipe_dict["sell_price_chaos"]
    recipe_dict["sell_price_chaos"] = est.chaos_price
    recipe_dict["notes"] += (
        f" sell_price_chaos updated from real trade data: median of {len(est.sample_prices_chaos)} "
        f"live listings ({est.n_listings_total} total match) was {est.chaos_price}c "
        f"(heuristic guess had been {heuristic}c) -- see {est.search_url}"
    )


def main() -> int:
    # Character names can contain arbitrary Unicode (Cyrillic, CJK, emoji);
    # Windows consoles default to a codepage that can't encode most of it.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("league", help='PoE league name, e.g. "Allflame"')
    parser.add_argument("--classes", type=int, default=7, help="how many distinct ascendancies to sample")
    parser.add_argument("--items-per-character", type=int, default=2, help="max recipe candidates kept per character")
    parser.add_argument("--out", default=None, help="output path (default: data/recipes_from_builds.json)")
    parser.add_argument("--request-delay", type=float, default=1.0, help="seconds between API requests (be a good citizen)")
    parser.add_argument("--no-trade-price", action="store_true", help="skip real trade price lookups, use the heuristic estimate only")
    parser.add_argument("--prices", default=None, help="price snapshot for currency conversion when pricing trade listings (default: live snapshot if fetched, else sample)")
    args = parser.parse_args()

    out_path = pathlib.Path(args.out) if args.out else (
        pathlib.Path(__file__).resolve().parent.parent / "data" / "recipes_from_builds.json"
    )

    print("loading RePoE data...")
    data = data_loader.load()
    price_book = PriceBook.load(pathlib.Path(args.prices) if args.prices else DEFAULT_PRICES_PATH)

    print(f"scanning the {args.league!r} ladder for {args.classes} distinct ascendancies...")
    characters = pick_one_public_character_per_class(
        args.league, n_classes=args.classes, request_delay=args.request_delay
    )
    print(f"picked {len(characters)}: " + ", ".join(
        f"{e['character']['name']} ({e['character']['class']})" for e in characters
    ))

    candidates = []
    for e in characters:
        char_name = e["character"]["name"]
        account_name = e["account"]["name"]
        cls = e["character"]["class"]
        print(f"fetching items for {char_name} ({cls})...")
        time.sleep(args.request_delay)
        try:
            items = fetch_character_items(account_name, char_name)
        except Exception as exc:  # noqa: BLE001 -- best-effort across many characters
            print(f"  skipped ({exc})")
            continue

        source_label = f"{char_name}, level {e['character']['level']} {cls}"
        per_char = []
        for item in items:
            cand = build_recipe_candidate(data, item, source_label, args.league)
            if cand:
                per_char.append(cand)
        per_char.sort(key=lambda c: -len(c.matches))
        kept = per_char[: args.items_per_character]
        for c in kept:
            print(f"  + {c.name} (heuristic sell~{c.sell_price_chaos}c)")
        candidates.extend(kept)

    recipe_dicts = [recipe_candidate_to_dict(c) for c in candidates]

    if not args.no_trade_price:
        print("\nchecking real trade listings for each candidate...")
        for d in recipe_dicts:
            time.sleep(args.request_delay)
            print(f"  {d['name']}...")
            _attach_trade_price(d, data, price_book, args.league, args.request_delay)
            print(f"    -> sell_price_chaos = {d['sell_price_chaos']}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"recipes": recipe_dicts}, indent=2), encoding="utf-8")
    print(f"\nwrote {len(candidates)} candidate recipes to {out_path}")
    print("review before merging into data/recipes.json.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
