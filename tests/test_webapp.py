import pathlib

import pytest

flask = pytest.importorskip("flask")

from poe1crafter.pricing import SAMPLE_PRICES_PATH
from poe1crafter.webapp import create_app

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def client():
    # Pin to the sample price snapshot explicitly, rather than relying on
    # create_app()'s default -- that default prefers a live poe.ninja
    # snapshot when data/prices_live.json exists, which would make these
    # assertions (and the expected-cost values below) depend on whatever
    # currency prices happen to be live and which league they're from.
    app = create_app(prices_path=SAMPLE_PRICES_PATH)
    app.config["TESTING"] = True
    return app.test_client()


def test_index_serves_html(client):
    res = client.get("/")
    assert res.status_code == 200
    assert b"poe1crafter" in res.data


def test_prices_meta_reports_sample_data(client):
    res = client.get("/api/prices/meta")
    assert res.status_code == 200
    assert res.get_json()["is_sample"] is True


def test_bases_search(client):
    res = client.get("/api/bases?q=Agate")
    assert res.status_code == 200
    names = [b["name"] for b in res.get_json()]
    assert "Agate Amulet" in names


def test_bases_search_deduplicates_by_name():
    app = create_app()
    with app.test_client() as client:
        res = client.get("/api/bases?q=")
        names = [b["name"] for b in res.get_json()]
        assert len(names) == len(set(names))


def test_groups_for_known_base(client):
    res = client.get("/api/groups?base=Agate+Amulet&ilvl=85&side=prefix")
    assert res.status_code == 200
    groups = {g["group"]: g for g in res.get_json()}
    assert "IncreasedLife" in groups
    assert groups["IncreasedLife"]["n_tiers"] >= 4


def test_groups_unknown_base_404s(client):
    res = client.get("/api/groups?base=Not+A+Real+Item&ilvl=85&side=prefix")
    assert res.status_code == 404


def test_groups_bad_side_400s(client):
    res = client.get("/api/groups?base=Agate+Amulet&ilvl=85&side=sideways")
    assert res.status_code == 400


def test_craft_matches_cli_solver(client):
    res = client.post("/api/craft", json={
        "base_item": "Agate Amulet", "ilvl": 85,
        "prefixes": [{"group": "IncreasedLife", "n_tiers": 4}],
        "suffixes": [{"group": "IncreasedCastSpeed", "n_tiers": 2}],
    })
    assert res.status_code == 200
    data = res.get_json()
    assert data["expected_cost_chaos"] == pytest.approx(35.63, abs=0.05)
    assert data["expected_steps"] == pytest.approx(1775.3, abs=1.0)
    assert data["is_sample_prices"] is True
    assert len(data["targets"]) == 2


def test_craft_unknown_base_404s(client):
    res = client.post("/api/craft", json={
        "base_item": "Not A Real Item", "ilvl": 85,
        "prefixes": [{"group": "IncreasedLife", "n_tiers": 1}],
    })
    assert res.status_code == 404


def test_craft_no_targets_400s(client):
    res = client.post("/api/craft", json={"base_item": "Agate Amulet", "ilvl": 85})
    assert res.status_code == 400


def test_recipes_returns_ranked_results(client):
    res = client.get("/api/recipes")
    assert res.status_code == 200
    data = res.get_json()
    assert data["is_sample_prices"] is True
    profits = [r["expected_profit_chaos"] for r in data["results"] if not r["error"]]
    assert profits == sorted(profits, reverse=True)


def test_scan_custom_recipe(client):
    res = client.post("/api/scan/custom", json={
        "base_item": "Vermillion Ring", "ilvl": 84,
        "sell_price_chaos": 20, "base_item_cost_chaos": 0.1,
        "prefixes": [{"group": "IncreasedLife", "n_tiers": 3}],
        "suffixes": [{"group": "FireResistance", "n_tiers": 3}],
    })
    assert res.status_code == 200
    data = res.get_json()
    assert data["expected_profit_chaos"] == pytest.approx(20 - data["expected_cost_chaos"], abs=1e-6)
