import pytest

from poe1crafter.pricing import PriceBook


def test_load_sample_prices():
    pb = PriceBook.load()
    assert pb.is_sample_data()
    assert pb.chaos_value("Chaos Orb") == 1.0
    assert pb.chaos_value("Divine Orb") > 1.0


def test_get_unknown_defaults():
    pb = PriceBook.load()
    assert pb.get("Not A Real Currency", 0.0) == 0.0


def test_chaos_value_unknown_raises_without_default():
    pb = PriceBook.load()
    with pytest.raises(KeyError):
        pb.chaos_value("Not A Real Currency")


def test_chaos_value_unknown_with_default():
    pb = PriceBook.load()
    assert pb.chaos_value("Not A Real Currency", default=5.0) == 5.0
