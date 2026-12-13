from inventory import Inventory


def seeded() -> Inventory:
    inventory = Inventory()
    inventory.add("Hammer", "Tools", 2, 12.5)
    inventory.add("Screwdriver", "tools", 5, 4.0)
    inventory.add("Ladder", "Garden", 1, 89.9)
    return inventory


def test_total_value():
    assert seeded().total_value() == 134.9


def test_low_stock_uses_a_strict_threshold():
    names = [item.name for item in seeded().low_stock()]
    assert names == ["Ladder"]


def test_category_lookup_is_case_insensitive():
    names = sorted(item.name for item in seeded().by_category("TOOLS"))
    assert names == ["Hammer", "Screwdriver"]


def test_unknown_category_is_empty():
    assert seeded().by_category("office") == []
