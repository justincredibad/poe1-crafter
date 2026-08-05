from poe1crafter import data_loader


def test_load_real_repoe_snapshot():
    data = data_loader.load()
    assert len(data.mods) > 10_000
    assert len(data.base_items) > 1_000
    assert len(data.essences) > 50
    assert len(data.fossils) > 50


def test_load_is_memoized():
    assert data_loader.load() is data_loader.load()


def test_base_item_lookup():
    data = data_loader.load()
    base = data.base_item("Agate Amulet")
    assert base.item_class == "Amulet"
    assert base.domain == "item"
    assert "amulet" in base.tags
    assert "default" in base.tags


def test_base_item_lookup_missing_raises():
    data = data_loader.load()
    try:
        data.base_item("Not A Real Item Name XYZ")
    except KeyError:
        pass
    else:
        raise AssertionError("expected KeyError")


def test_known_mod_fields():
    data = data_loader.load()
    mod = data.mods["IncreasedLife8"]
    assert mod.generation_type == "prefix"
    assert mod.domain == "item"
    assert "IncreasedLife" in mod.groups
    assert mod.required_level > 0
    assert mod.stats
