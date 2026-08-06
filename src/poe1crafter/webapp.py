"""Local web GUI for poe1crafter: `poe1craft serve`.

A small Flask app exposing the crafting solver and profit scanner over
HTTP, with a single-page vanilla-JS frontend (webstatic/index.html) --
deliberately no build step or JS framework, so `pip install -e ".[web]"`
is the entire setup.
"""

from __future__ import annotations

import pathlib

from flask import Flask, jsonify, request

from . import data_loader
from .pricing import DEFAULT_PRICES_PATH, PriceBook
from .scan import Recipe, RecipeTarget, build_price_map, evaluate_recipe, load_recipes, scan
from .strategies import CraftingProblem, solve, top_tier_target

STATIC_DIR = pathlib.Path(__file__).resolve().parent / "webstatic"
DEFAULT_RECIPES_PATH = pathlib.Path(__file__).resolve().parent.parent.parent / "data" / "recipes.json"


def _target_dicts_to_recipe_targets(raw: list[dict]) -> list[RecipeTarget]:
    return [
        RecipeTarget(side=t["side"], group=t["group"], n_tiers=int(t.get("n_tiers", 1)),
                     label=t.get("label", ""))
        for t in raw
    ]


def create_app(prices_path: pathlib.Path | None = None, recipes_path: pathlib.Path | None = None) -> Flask:
    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="")
    app.config["PRICES_PATH"] = pathlib.Path(prices_path) if prices_path else DEFAULT_PRICES_PATH
    app.config["RECIPES_PATH"] = pathlib.Path(recipes_path) if recipes_path else DEFAULT_RECIPES_PATH

    def _price_book() -> PriceBook:
        return PriceBook.load(app.config["PRICES_PATH"])

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    @app.get("/api/prices/meta")
    def prices_meta():
        pb = _price_book()
        return jsonify({
            "is_sample": pb.is_sample_data(),
            "path": str(app.config["PRICES_PATH"]),
            "meta": pb.meta,
        })

    @app.get("/api/bases")
    def bases():
        q = request.args.get("q", "").strip().lower()
        data = data_loader.load()
        seen = {}
        for b in data.base_items.values():
            if b.domain != "item":
                continue
            if q and q not in b.name.lower():
                continue
            # base_items.json has many near-duplicate historical entries
            # per name (leagues, art variants); keep the highest drop_level
            # one, which also tends to be the currently obtainable version.
            if b.name not in seen or b.drop_level > seen[b.name].drop_level:
                seen[b.name] = b
        results = sorted(seen.values(), key=lambda b: b.name)[:200]
        return jsonify([{"name": b.name, "item_class": b.item_class, "drop_level": b.drop_level} for b in results])

    @app.get("/api/groups")
    def groups():
        base_name = request.args.get("base", "")
        side = request.args.get("side", "prefix")
        try:
            ilvl = int(request.args.get("ilvl", "100"))
        except ValueError:
            return jsonify({"error": "ilvl must be an integer"}), 400
        if side not in ("prefix", "suffix"):
            return jsonify({"error": "side must be 'prefix' or 'suffix'"}), 400

        data = data_loader.load()
        try:
            base = data.base_item(base_name)
        except KeyError:
            return jsonify({"error": f"unknown base item {base_name!r}"}), 404

        from .affix_pool import eligible_mods

        pool = eligible_mods(data, base, ilvl, side)
        by_group: dict[str, list] = {}
        for wm in pool:
            for g in wm.mod.groups:
                by_group.setdefault(g, []).append(wm)

        out = []
        for g, wms in by_group.items():
            tiers = sorted(wms, key=lambda wm: -wm.mod.required_level)
            best = tiers[0].mod
            out.append({
                "group": g,
                "n_tiers": len(tiers),
                "total_weight": sum(wm.weight for wm in wms),
                "example_stat": best.stat_summary(),
                "best_required_level": best.required_level,
            })
        out.sort(key=lambda x: -x["total_weight"])
        return jsonify(out)

    @app.post("/api/craft")
    def craft():
        body = request.get_json(force=True)
        data = data_loader.load()
        try:
            base = data.base_item(body["base_item"])
        except KeyError:
            return jsonify({"error": f"unknown base item {body.get('base_item')!r}"}), 404
        ilvl = int(body["ilvl"])
        target_specs = [dict(t, side="prefix") for t in body.get("prefixes", [])] + [
            dict(t, side="suffix") for t in body.get("suffixes", [])
        ]
        if not target_specs:
            return jsonify({"error": "at least one prefix or suffix target is required"}), 400

        try:
            targets = [
                top_tier_target(data, base, ilvl, t["group"], t["side"], int(t.get("n_tiers", 1)))
                for t in target_specs
            ]
            problem = CraftingProblem(data=data, base_item=base, item_level=ilvl, targets=targets)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

        pb = _price_book()
        try:
            prices = build_price_map(pb)
        except KeyError as e:
            return jsonify({"error": str(e)}), 500
        result = solve(problem, prices)

        return jsonify({
            "expected_cost_chaos": result.expected_cost,
            "expected_steps": result.expected_steps,
            "first_action": result.policy[result.start_state],
            "is_sample_prices": pb.is_sample_data(),
            "targets": [
                {"side": t.side, "group": t.group, "label": t.label, "mod_ids": sorted(t.mod_ids)}
                for t in targets
            ],
        })

    @app.get("/api/recipes")
    def recipes():
        data = data_loader.load()
        pb = _price_book()
        try:
            recipe_list = load_recipes(app.config["RECIPES_PATH"])
            results = scan(data, pb, recipe_list)
        except KeyError as e:
            return jsonify({"error": str(e)}), 500
        return jsonify({
            "is_sample_prices": pb.is_sample_data(),
            "results": [_scan_result_to_dict(r) for r in results],
        })

    @app.post("/api/scan/custom")
    def scan_custom():
        body = request.get_json(force=True)
        data = data_loader.load()
        pb = _price_book()
        try:
            recipe = Recipe(
                name=body.get("name") or f"{body['base_item']} (custom)",
                base_item_name=body["base_item"],
                item_level=int(body["ilvl"]),
                targets=_target_dicts_to_recipe_targets(
                    [dict(t, side="prefix") for t in body.get("prefixes", [])]
                    + [dict(t, side="suffix") for t in body.get("suffixes", [])]
                ),
                sell_price_chaos=float(body["sell_price_chaos"]),
                base_item_cost_chaos=float(body.get("base_item_cost_chaos", 0.0)),
            )
        except (KeyError, ValueError) as e:
            return jsonify({"error": f"invalid recipe: {e}"}), 400

        result = evaluate_recipe(data, pb, recipe)
        return jsonify(_scan_result_to_dict(result))

    return app


def _scan_result_to_dict(r) -> dict:
    return {
        "name": r.recipe.name,
        "base_item_name": r.recipe.base_item_name,
        "item_level": r.recipe.item_level,
        "sell_price_chaos": r.recipe.sell_price_chaos,
        "notes": r.recipe.notes,
        "error": r.error,
        "expected_cost_chaos": None if r.error else r.expected_cost_chaos,
        "expected_steps": None if r.error else r.expected_steps,
        "expected_profit_chaos": None if r.error else r.expected_profit_chaos,
        "roi": None if r.error else r.roi,
        "targets": [
            {"side": t.side, "group": t.group, "label": t.label} for t in r.resolved_targets
        ],
    }


# Entry point is `poe1craft serve` (see cli.py); this module just builds
# the Flask app.
