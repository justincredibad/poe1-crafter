import pytest

from poe1crafter import data_loader, trade_price
from poe1crafter.scan import RecipeTarget


@pytest.fixture(autouse=True)
def seeded_stat_index(monkeypatch):
    """Pre-seed the trade stat-text index so tests never make a live
    network call to pathofexile.com/api/trade/data/stats -- this project's
    test suite must run offline. The entries mirror real trade site text
    (verified during development), just a small fixed subset."""
    index = {
        "+# to maximum life": "explicit.stat_3299347043",
        "+#% to fire resistance": "explicit.stat_3372524247",
        "+#% to chaos resistance": "explicit.stat_2923486259",
        "#% increased cast speed": "explicit.stat_2891184298",
    }
    monkeypatch.setattr(trade_price, "_stat_text_index_cache", index)
    yield
    monkeypatch.setattr(trade_price, "_stat_text_index_cache", None)


def test_trade_filter_for_known_target():
    data = data_loader.load()
    base = data.base_item("Agate Amulet")
    stat_index = trade_price._load_trade_stat_text_index()
    f = trade_price._trade_filter_for_target(data, base, 85, "prefix", "IncreasedLife", 4, stat_index)
    assert f is not None
    assert f["id"] == "explicit.stat_3299347043"
    assert f["value"]["min"] > 0


def test_trade_filter_for_unmapped_group_returns_none():
    data = data_loader.load()
    base = data.base_item("Agate Amulet")
    stat_index = trade_price._load_trade_stat_text_index()
    # "IncreasedMana" isn't in the seeded index -- no trade filter available.
    f = trade_price._trade_filter_for_target(data, base, 85, "prefix", "IncreasedMana", 3, stat_index)
    assert f is None


def test_trade_filter_wrong_side_returns_none():
    data = data_loader.load()
    base = data.base_item("Agate Amulet")
    stat_index = trade_price._load_trade_stat_text_index()
    # IncreasedLife is a prefix group; asking for it as a suffix must fail
    # rather than silently building a wrong filter.
    f = trade_price._trade_filter_for_target(data, base, 85, "suffix", "IncreasedLife", 4, stat_index)
    assert f is None


def test_estimate_sell_price_returns_none_when_filter_unbuildable(monkeypatch):
    data = data_loader.load()
    from poe1crafter.pricing import PriceBook, SAMPLE_PRICES_PATH

    pb = PriceBook.load(SAMPLE_PRICES_PATH)
    base = data.base_item("Agate Amulet")
    targets = [RecipeTarget(side="prefix", group="IncreasedMana", n_tiers=3)]

    def fail_if_called(*args, **kwargs):
        raise AssertionError("should not reach the network when a filter can't be built")

    monkeypatch.setattr(trade_price.urllib.request, "urlopen", fail_if_called)
    result = trade_price.estimate_sell_price_from_trade("Allflame", data, pb, base, 85, targets)
    assert result is None


def test_trade_currency_map_covers_common_currencies():
    for code in ("chaos", "divine", "exalted", "alch", "vaal", "regal"):
        assert code in trade_price.TRADE_CURRENCY_TO_PRICEBOOK
