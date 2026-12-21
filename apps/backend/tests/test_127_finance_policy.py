"""The one financial policy the paid acceptance must obey.

The 26 Nov 2026 cancellation of artificial limits (no per-task grant, no series caps, no working
floor) still holds, and the owner directive of 14 Dec 2026 adds two cumulative bounds on top of the
real RunPod balance: at most $4.00 of new GPU spend across the directive's windows and a protected
balance of at least $5.00. One window must also be stoppable, hence the stop margin. These tests
pin that direction: the balance is the cap, a pricier card raises the requirement, and the price
ceiling is refused by name.
"""

from __future__ import annotations

import importlib.util
import inspect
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


def test_the_final_authorization_is_pinned():
    policy = _policy()
    assert policy.MAX_HOURLY_PRICE_USD == Decimal("2.19")
    assert policy.MAX_PODS == 1
    assert policy.RESERVE_USD == Decimal("5.00")
    assert policy.RESERVE_WAIVED_BY_OWNER is False
    assert policy.DIRECTIVE_GPU_CAP_USD == Decimal("4.00")
    assert policy.FIRST_STAGE_CAP_USD == Decimal("1.00")
    assert policy.STOP_MARGIN_SECONDS > 0


def test_the_old_caps_are_gone_not_merely_zeroed():
    policy = _policy()
    for retired in (
        "SERIES_CAP_USD",
        "PER_TASK_CAP_USD",
        "TASK_SPEND_CAP_USD",
        "RETRY_FACTOR",
        "FLOOR_MINIMUM_USD",
    ):
        assert not hasattr(policy, retired), f"{retired} is still an active limit"


def test_the_real_balance_is_the_only_cap():
    policy = _policy()
    verdict = policy.assess(Decimal("7.40"), Decimal("2.09"))
    assert verdict.ok, verdict.reasons
    # Seven dollars, not the old two-dollar grant.
    assert verdict.affordable_usd == Decimal("7.40")


def test_a_window_needs_its_cost_plus_a_stop_margin():
    policy = _policy()
    assert policy.window_cost(Decimal("2.19")) == Decimal("0.73")
    assert policy.stop_margin(Decimal("2.19")) == Decimal("0.073")
    assert policy.required_usd(Decimal("2.19")) == Decimal("0.803")


def test_a_balance_below_the_requirement_is_refused_with_the_shortfall():
    policy = _policy()
    verdict = policy.assess(Decimal("0.10"), Decimal("2.19"))
    assert not verdict.ok
    assert "balance_insufficient" in verdict.reasons
    assert policy.shortfall_usd(Decimal("0.10"), Decimal("2.19")) == Decimal("0.703")


def test_an_unauthorized_price_is_refused_even_with_money():
    policy = _policy()
    verdict = policy.assess(Decimal("50.00"), Decimal("4.39"))
    assert not verdict.ok
    assert "price_above_authorized_ceiling" in verdict.reasons
    # The refusal names the price, not a fabricated budget floor.
    assert "balance_insufficient" not in verdict.reasons


def test_an_empty_balance_is_refused():
    policy = _policy()
    verdict = policy.assess(Decimal("0"), Decimal("2.19"))
    assert not verdict.ok
    assert "balance_exhausted" in verdict.reasons


def test_history_is_not_a_parameter_of_the_decision():
    policy = _policy()
    parameters = set(inspect.signature(policy.assess).parameters)
    # A spend argument would turn the ledger back into an active limit.
    assert parameters == {"balance", "hourly", "minutes"}


def test_no_artificial_floor_hides_a_payable_window():
    policy = _policy()
    # 0.85 covers a 20-minute window plus the stop margin at the ceiling; the old $1.00 floor would
    # have refused it although the account can pay.
    verdict = policy.assess(Decimal("0.85"), Decimal("2.19"))
    assert verdict.ok, verdict.reasons


def test_a_longer_window_needs_more_money():
    policy = _policy()
    short = policy.required_usd(Decimal("2.19"), Decimal(20))
    long = policy.required_usd(Decimal("2.19"), Decimal(40))
    assert long > short
    assert long == Decimal("1.533")
