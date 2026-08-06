"""Command-line entry point: `poe1craft`.

    poe1craft craft "Agate Amulet" --ilvl 85 \\
        --prefix IncreasedLife:1 --suffix IncreasedCastSpeed:1 \\
        --prices data/sample_prices.json

    poe1craft scan --recipes data/recipes.json --prices data/sample_prices.json

    poe1craft serve
"""

from __future__ import annotations

import argparse
import pathlib
import sys

from . import data_loader
from .pricing import DEFAULT_PRICES_PATH, PriceBook
from .scan import build_price_map, load_recipes, scan
from .strategies import CraftingProblem, solve, top_tier_target


def _parse_target(spec: str, side: str) -> tuple[str, str, int]:
    """"GroupName" or "GroupName:2" -> (side, group, n_tiers)."""
    if ":" in spec:
        group, n = spec.rsplit(":", 1)
        return side, group, int(n)
    return side, spec, 1


def cmd_craft(args: argparse.Namespace) -> int:
    data = data_loader.load()
    price_book = PriceBook.load(pathlib.Path(args.prices))
    base = data.base_item(args.base_item)

    target_specs = [_parse_target(s, "prefix") for s in args.prefix] + [
        _parse_target(s, "suffix") for s in args.suffix
    ]
    if not target_specs:
        print("error: specify at least one --prefix or --suffix target", file=sys.stderr)
        return 1

    targets = [
        top_tier_target(data, base, args.ilvl, group, side, n_tiers)
        for side, group, n_tiers in target_specs
    ]
    problem = CraftingProblem(data=data, base_item=base, item_level=args.ilvl, targets=targets)
    prices = build_price_map(price_book)
    result = solve(problem, prices)

    print(f"{base.name} (ilvl {args.ilvl})")
    for t in targets:
        print(f"  target: {t.label} [{t.side}] -> {sorted(t.mod_ids)}")
    if price_book.is_sample_data():
        print("  (prices: SAMPLE data, not live -- see", args.prices, ")")
    print(f"  expected currency cost: {result.expected_cost:.3f} chaos-equivalent")
    print(f"  expected steps (currency uses): {result.expected_steps:.3f}")
    print(f"  first action: {result.policy[result.start_state]}")
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    data = data_loader.load()
    price_book = PriceBook.load(pathlib.Path(args.prices))
    recipes = load_recipes(pathlib.Path(args.recipes))
    if price_book.is_sample_data():
        print("NOTE: using SAMPLE price data (not live market prices) --", args.prices)
        print()

    results = scan(data, price_book, recipes)
    header = f"{'recipe':<62} {'cost':>8} {'steps':>8} {'sell':>8} {'profit':>9} {'roi':>7}"
    print(header)
    print("-" * len(header))
    for r in results:
        if r.error:
            print(f"{r.recipe.name:<62} ERROR: {r.error}")
            continue
        print(
            f"{r.recipe.name:<62} {r.expected_cost_chaos:>8.2f} {r.expected_steps:>8.2f} "
            f"{r.recipe.sell_price_chaos:>8.2f} {r.expected_profit_chaos:>+9.2f} {r.roi:>+6.1%}"
        )
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    try:
        from . import webapp
    except ImportError:
        print(
            "error: the web GUI needs Flask. Install it with:\n"
            "  pip install -e \".[web]\"",
            file=sys.stderr,
        )
        return 1

    app = webapp.create_app(
        prices_path=pathlib.Path(args.prices) if args.prices else None,
        recipes_path=pathlib.Path(args.recipes) if args.recipes else None,
    )
    print(f"poe1crafter GUI: http://{args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=args.debug)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="poe1craft", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    craft_p = sub.add_parser("craft", help="solve the cheapest crafting strategy for one item")
    craft_p.add_argument("base_item", help='base item name, e.g. "Agate Amulet"')
    craft_p.add_argument("--ilvl", type=int, required=True, help="item level")
    craft_p.add_argument("--prefix", action="append", default=[], metavar="GROUP[:N_TIERS]",
                          help="required prefix mod group, e.g. IncreasedLife:2 (top 2 tiers)")
    craft_p.add_argument("--suffix", action="append", default=[], metavar="GROUP[:N_TIERS]",
                          help="required suffix mod group")
    craft_p.add_argument("--prices", default=str(DEFAULT_PRICES_PATH), help="path to a price snapshot JSON (default: live snapshot if fetched, else the sample)")
    craft_p.set_defaults(func=cmd_craft)

    scan_p = sub.add_parser("scan", help="rank a catalog of recipes by expected profit")
    scan_p.add_argument("--recipes", required=True, help="path to a recipes JSON catalog")
    scan_p.add_argument("--prices", default=str(DEFAULT_PRICES_PATH), help="path to a price snapshot JSON (default: live snapshot if fetched, else the sample)")
    scan_p.set_defaults(func=cmd_scan)

    serve_p = sub.add_parser("serve", help="run the local web GUI")
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=5000)
    serve_p.add_argument("--prices", default=None, help="path to a price snapshot JSON (default: live snapshot if fetched, else the sample)")
    serve_p.add_argument("--recipes", default=None, help="path to a recipes JSON catalog (default: data/recipes.json)")
    serve_p.add_argument("--debug", action="store_true")
    serve_p.set_defaults(func=cmd_serve)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
