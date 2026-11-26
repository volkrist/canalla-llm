"""The one financial policy the paid acceptance must obey.

These tests pin the owner's authorization of 26 Nov 2026 — $2.19/hour, $2.00 from the existing
balance, a $7.00 series and one Pod, with the former $8.50 reserve waived for this acceptance — and,
more importantly, the direction of the safety margin: the task cap and the real balance both bind,
a pricier card raises the required budget, and a shortage is never silently rounded down.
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


def test_the_authorization_is_pinned():
    policy = _policy()
    assert policy.MAX_HOURLY_PRICE_USD == Decimal("2.19")
    assert policy.PER_TASK_CAP_USD == Decimal("2.00")
    assert policy.TASK_SPEND_CAP_USD == Decimal("2.00")
    assert policy.SERIES_CAP_USD == Decimal("7.00")
    assert policy.MAX_PODS == 1
    # The owner cancelled the old reserve for this acceptance; the flag makes that explicit rather
    # than leaving a silent zero.
    assert policy.RESERVE_WAIVED_BY_OWNER is True
    assert policy.RESERVE_USD == Decimal("0.00")


def test_the_working_minimum_never_drops_below_the_floor():
    policy = _policy()
    assert policy.required_usd(Decimal("0.59")) == Decimal("1.00")
    # $2.19/h for 20 minutes, retried once, is 1.095 — above the floor, so the floor does not hide it.
    assert policy.required_usd(Decimal("2.19")) == Decimal("1.095")


def test_the_measured_balance_now_covers_the_window():
    policy = _policy()
    verdict = policy.assess(
        balance=Decimal("8.978779661"), spent=Decimal("3.85"), hourly=Decimal("2.19")
    )
    assert verdict.ok, verdict.reasons
    assert verdict.affordable_usd == Decimal("2.00")
    assert verdict.required_usd == Decimal("1.095")
    assert policy.shortfall_usd(Decimal("8.978779661"), Decimal("2.19")) == Decimal("0")


def test_the_task_cap_binds_even_with_a_large_balance():
    policy = _policy()
    verdict = policy.assess(balance=Decimal("50.00"), spent=Decimal("3.85"), hourly=Decimal("2.19"))
    assert verdict.ok, verdict.reasons
    # Two dollars, not the forty-six the account holds.
    assert verdict.affordable_usd == Decimal("2.00")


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
    assert "budget_below_working_minimum" in verdict.reasons


def test_an_empty_balance_is_refused():
    policy = _policy()
    verdict = policy.assess(balance=Decimal("0"), spent=Decimal("3.85"), hourly=Decimal("2.19"))
    assert not verdict.ok
    assert "balance_exhausted" in verdict.reasons


def test_the_task_grant_covers_every_final_run_together():
    policy = _policy()
    # $0.7863 was already spent on the first final run, so only $1.2137 of the $2.00 is left.
    verdict = policy.assess(
        balance=Decimal("8.1827149462"),
        spent=Decimal("4.6363425"),
        hourly=Decimal("2.19"),
        task_spent=Decimal("0.7863424926"),
    )
    assert verdict.ok, verdict.reasons
    assert verdict.affordable_usd == Decimal("1.2136575074")
    assert verdict.required_usd == Decimal("1.095")


def test_a_spent_task_grant_refuses_another_window():
    policy = _policy()
    verdict = policy.assess(
        balance=Decimal("20"),
        spent=Decimal("4.0"),
        hourly=Decimal("2.19"),
        task_spent=Decimal("1.50"),
    )
    assert not verdict.ok
    assert verdict.affordable_usd == Decimal("0.50")
    assert "budget_below_working_minimum" in verdict.reasons
