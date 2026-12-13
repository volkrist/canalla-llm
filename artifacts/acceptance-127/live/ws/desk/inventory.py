"""A tiny inventory service."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Item:
    name: str
    category: str
    quantity: float
    unit_price: float


class Inventory:
    def __init__(self) -> None:
        self.items: list[Item] = []

    def add(self, name: str, category: str, quantity: float, unit_price: float) -> Item:
        item = Item(name, category.strip(), quantity, unit_price)
        self.items.append(item)
        return item

    def by_category(self, category: str) -> list[Item]:
        wanted = category.strip().lower()
        return [item for item in self.items if item.category.lower() == wanted]

    def total_value(self) -> float:
        return round(sum(item.quantity * item.unit_price for item in self.items), 2)

    def low_stock(self, threshold: float = 2.0) -> list[Item]:
        return [item for item in self.items if item.quantity < threshold]
