import json

import pytest

from poe1crafter.pricing import SAMPLE_PRICES_PATH, PriceBook


def test_load_sample_prices():
    pb = PriceBook.load(SAMPLE_PRICES_PATH)
    assert pb.is_sample_data()
    assert pb.chaos_value("Chaos Orb") == 1.0
    assert pb.chaos_value("Divine Orb") > 1.0


def test_get_unknown_defaults():
    pb = PriceBook.load(SAMPLE_PRICES_PATH)
    assert pb.get("Not A Real Currency", 0.0) == 0.0


def test_chaos_value_unknown_raises_without_default():
    pb = PriceBook.load(SAMPLE_PRICES_PATH)
    with pytest.raises(KeyError):
        pb.chaos_value("Not A Real Currency")


def test_chaos_value_unknown_with_default():
    pb = PriceBook.load(SAMPLE_PRICES_PATH)
    assert pb.chaos_value("Not A Real Currency", default=5.0) == 5.0


def test_live_snapshot_is_not_flagged_as_sample(tmp_path):
    live = {
        "currency": {"Chaos Orb": 1.0, "Divine Orb": 200.0},
        "essences": {}, "fossils": {}, "bases": {},
        "_meta": {"description": "Live poe.ninja snapshot", "source": "poe.ninja API (Standard)"},
    }
    path = tmp_path / "prices_live.json"
    path.write_text(json.dumps(live), encoding="utf-8")
    pb = PriceBook.load(path)
    assert not pb.is_sample_data()
    assert pb.chaos_value("Divine Orb") == 200.0
