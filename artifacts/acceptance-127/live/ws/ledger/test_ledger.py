import pytest

from ledger import Ledger


def one_hundred_three() -> Ledger:
    ledger = Ledger()
    ledger.add_expense("ada", 103)
    return ledger


def test_total():
    assert one_hundred_three().total_cents() == 103


def test_a_split_never_loses_or_invents_money():
    shares = one_hundred_three().split(["ada", "grace", "alan"])
    assert sum(share.amount_cents for share in shares) == 103


def test_shares_differ_by_at_most_one_cent():
    shares = one_hundred_three().split(["ada", "grace", "alan"])
    amounts = sorted(share.amount_cents for share in shares)
    assert amounts[-1] - amounts[0] <= 1


def test_the_same_split_is_deterministic():
    first = [share.amount_cents for share in one_hundred_three().split(["ada", "grace", "alan"])]
    second = [share.amount_cents for share in one_hundred_three().split(["ada", "grace", "alan"])]
    assert first == second


def test_balances_are_per_person():
    ledger = Ledger()
    ledger.add_expense("ada", 100)
    ledger.add_expense("ada", 50)
    ledger.add_expense("grace", 25)
    assert ledger.balances() == {"ada": 150, "grace": 25}


def test_a_negative_expense_is_refused():
    with pytest.raises(ValueError):
        Ledger().add_expense("ada", -1)
