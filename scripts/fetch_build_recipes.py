#!/usr/bin/env python3
"""Generate recipe.json candidates from real endgame characters' gear.

Two ways to pick which characters:

1. **--character ACCOUNT:CHARACTER (repeatable, recommended).** You browse
   poe.ninja's build browser yourself -- e.g.
   https://poe.ninja/poe1/builds/allflame?class=Elementalist&sort=dps --
   and hand-pick a few account/character names sorted by actual build
   quality (DPS), then pass them here. This project deliberately does NOT
   automate scraping poe.ninja's build browser: their own API docs
   (https://poe.ninja/docs/api) say plainly that the builds/profiles API
   "are internal. They are undocumented, unsupported, and not available
   for third-party use" -- it's expensive for them to serve, and more
   importantly many players deliberately make characters/profiles
   private, so piping that data through a third-party tool would bypass
   a privacy choice players actually made. A human browsing the public
   page in their own browser and copying a name is a completely different
   thing from a script hitting that endpoint programmatically, which is
   why this stays a manual step. Once you hand us a name, everything after
   that (fetching gear, matching mods) goes through the official,
   sanctioned pathofexile.com character-window API, same as before.

2. **No --character given (fallback).** Walks the official ladder API and
   picks the first public character per ascendancy encountered. This is
   ranked by leveling speed, not gear quality -- someone who rushed to
   level 100 first often has mediocre gear -- so it's a weaker signal,
   kept only as a no-manual-effort default.

For each candidate, also looks up a *real* sell price by searching the
official trade API (no login needed, see src/poe1crafter/trade_price.py)
for currently-listed items matching the same target mods -- this replaces
the earlier order-of-magnitude heuristic wherever live comps exist. Falls
back to the heuristic when nothing is currently listed for that exact
combo. Use --no-trade-price to skip this and go heuristic-only (faster,
no extra network calls).

This is a *candidate generator*, not an auto-merge into data/recipes.json
-- not every matched combo is necessarily a sensible crafting target
(e.g. two mods that don't actually make sense as a combined goal).
Review the output JSON and copy the entries worth keeping into
data/recipes.json by hand.

Usage:
    python scripts/fetch_build_recipes.py Allflame \\
        --character "xXFireballXx#1234:Elementalist_char" \\
        --character "potato_witch#5678:PotatoWitch"

    python scripts/fetch_build_recipes.py Allflame --classes 7   # ladder fallback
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
    fetch_character_profile,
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


def _parse_character_arg(spec: str) -> tuple[str, str]:
    if ":" not in spec:
        raise argparse.ArgumentTypeError(
            f"expected ACCOUNT:CHARACTER (e.g. 'Name#1234:CharName'), got {spec!r}"
        )
    account, char = spec.split(":", 1)
    return account, char


def _resolve_hand_picked_characters(specs: list[str], request_delay: float) -> list[dict]:
    """--character args -> the same {"character": {...}, "account": {...}}
    shape pick_one_public_character_per_class returns, by asking the
    official (sanctioned) character API for each one's class/level."""
    out = []
    for spec in specs:
        account_name, char_name = _parse_character_arg(spec)
        print(f"looking up {char_name} ({account_name})...")
        time.sleep(request_delay)
        try:
            profile = fetch_character_profile(account_name, char_name)
        except Exception as exc:  # noqa: BLE001 -- best-effort across a hand-typed list
            print(f"  skipped: could not fetch ({exc}) -- is the official profile public?")
            continue
        char = profile.get("character", {})
        out.append({
            "character": {"name": char.get("name", char_name), "class": char.get("class", "Unknown"),
                          "level": char.get("level", "?")},
            "account": {"name": account_name},
            "_profile": profile,  # avoid re-fetching below
        })
    return out


def main() -> int:
    # Character names can contain arbitrary Unicode (Cyrillic, CJK, emoji);
    # Windows consoles default to a codepage that can't encode most of it.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("league", help='PoE league name, e.g. "Allflame"')
    parser.add_argument("--character", action="append", default=[], metavar="ACCOUNT:CHARACTER",
                         help="hand-picked character to pull gear from (repeatable); "
                              "see poe.ninja's build browser sorted by DPS for good picks")
    parser.add_argument("--classes", type=int, default=7,
                         help="ladder-fallback only: how many distinct ascendancies to sample when no --character given")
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

    if args.character:
        print(f"resolving {len(args.character)} hand-picked character(s)...")
        characters = _resolve_hand_picked_characters(args.character, args.request_delay)
    else:
        print(
            f"no --character given -- falling back to the ladder (ranked by leveling speed, "
            f"not gear quality) for {args.classes} distinct ascendancies..."
        )
        characters = pick_one_public_character_per_class(
            args.league, n_classes=args.classes, request_delay=args.request_delay
        )
    print(f"using {len(characters)}: " + ", ".join(
        f"{e['character']['name']} ({e['character']['class']})" for e in characters
    ))

    candidates = []
    for e in characters:
        char_name = e["character"]["name"]
        account_name = e["account"]["name"]
        cls = e["character"]["class"]
        print(f"fetching items for {char_name} ({cls})...")
        profile = e.get("_profile")
        if profile is None:
            time.sleep(args.request_delay)
            try:
                profile = fetch_character_profile(account_name, char_name)
            except Exception as exc:  # noqa: BLE001 -- best-effort across many characters
                print(f"  skipped ({exc})")
                continue
        items = profile.get("items", [])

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
