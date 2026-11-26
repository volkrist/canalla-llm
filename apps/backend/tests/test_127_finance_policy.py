"""The one financial policy the paid acceptance must obey.

These tests pin the owner's authorization of 26 Nov 2026 and, more importantly, the direction of
the safety margin: a pricier card raises the required budget, and a shortage above the reserve is
never silently rounded down.
"""

from __future__ import annotations

import importlib.util
import sys
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "artifacts" / "acceptance-127" / "live" / "finance_policy.py"


def _policy():
    spec = importlib.util.spec_from_file_location("finance_policy_under_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolves string annotations through sys.modules, so the module must be registered
    # before it is executed.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_authorized_ceiling_is_219():
    policy = _policy()
    assert policy.MAX_HOURLY_PRICE_USD == Decimal("2.19")
    assert policy.PER_TASK_CAP_USD == Decimal("2.00")
    assert policy.SERIES_CAP_USD == Decimal("7.00")
    assert policy.RESERVE_USD == Decimal("8.50")
    assert policy.MAX_PODS == 1


def test_the_working_minimum_never_drops_below_the_floor():
    policy = _policy()
    assert policy.required_usd(Decimal("0.59")) == Decimal("1.00")
    # $2.19/h for 20 minutes, retried once, is 1.095 — above the floor, so the floor does not hide it.
    assert policy.required_usd(Decimal("2.19")) == Decimal("1.095")


def test_a_window_that_fits_is_allowed():
    policy = _policy()
    verdict = policy.assess(balance=Decimal("9.60"), spent=Decimal("3.85"), hourly=Decimal("2.19"))
    assert verdict.ok, verdict.reasons
    assert verdict.required_usd == Decimal("1.095")
    assert verdict.affordable_usd == Decimal("1.10")


def test_the_measured_balance_is_refused_with_the_exact_shortfall():
    policy = _policy()
    balance = Decimal("8.978779661")
    verdict = policy.assess(balance=balance, spent=Decimal("3.85"), hourly=Decimal("2.19"))
    assert not verdict.ok
    assert "budget_below_working_minimum" in verdict.reasons
    assert policy.shortfall_usd(balance, Decimal("2.19")) == Decimal("0.616220339")


def test_an_unauthorized_price_is_refused_even_with_money():
    policy = _policy()
    verdict = policy.assess(balance=Decimal("50.00"), spent=Decimal("3.85"), hourly=Decimal("4.39"))
    assert not verdict.ok
    assert "price_above_authorized_ceiling" in verdict.reasons
    assert "window_exceeds_task_cap" in verdict.reasons


def test_the_series_cap_binds_when_the_balance_is_large():
    policy = _policy()
    verdict = policy.assess(balance=Decimal("50.00"), spent=Decimal("6.50"), hourly=Decimal("2.19"))
    assert not verdict.ok
    assert "window_exceeds_series_cap" in verdict.reasons


def test_the_reserve_is_never_spent():
    policy = _policy()
    verdict = policy.assess(balance=Decimal("8.50"), spent=Decimal("3.85"), hourly=Decimal("0.59"))
    assert not verdict.ok
    assert "reserve_would_be_touched" in verdict.reasons
