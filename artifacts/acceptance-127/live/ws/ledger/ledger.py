"""A small expense splitter used by a bookkeeping CLI."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Share:
    person: str
    amount_cents: int


class Ledger:
    def __init__(self) -> None:
        self.entries: list[tuple[str, int]] = []

    def add_expense(self, who: str, cents: int) -> None:
        if cents < 0:
            raise ValueError("an expense cannot be negative")
        self.entries.append((who.strip(), int(cents)))

    def total_cents(self) -> int:
        return sum(cents for _, cents in self.entries)

    def split(self, people: list[str]) -> list[Share]:
        if not people:
            raise ValueError("at least one person is required")
        total = self.total_cents()
        base, remainder = divmod(total, len(people))
        return [
            Share(person, base + 1 if index < remainder else base)
            for index, person in enumerate(people)
        ]

    def balances(self) -> dict[str, int]:
        paid: dict[str, int] = {}
        for who, cents in self.entries:
            paid[who] = paid.get(who, 0) + cents
        return paid
