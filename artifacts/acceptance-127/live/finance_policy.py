"""One financial policy for every component of the paid acceptance.

Before this module existed, ``preflight-both.py`` used a $0.60 working minimum, ``make_armed.py``
used $1.00 and ``golive.py`` had its own retry factor. Three different answers to "is this run
affordable" is the shape of a defect, so the numbers live here once and the scripts import them.

The limits encode the owner's authorization of 26 Nov 2026 for the final LEVEL 7 window:

* at most **$2.19/hour** and an A100 80GB (or anything cheaper) — H100 at $4.39 is not authorized;
* at most **$2.00** taken from the existing balance for this task;
* at most **$7.00** cumulative in the original series, historical spend included;
* exactly **one** Pod.

That instruction also **waived the former $8.50 reserve** for this final acceptance
(`RESERVE_WAIVED_BY_OWNER`). The waiver is scoped: the $2.00 task cap and the real balance remain
hard, so a window can never spend more than it was granted or more than the account holds.

Raising a limit here is a money decision and needs the owner. Lowering one to make a gate pass is
forbidden — the working minimum is ``max($1.00, retried window)``, so a pricier card raises it.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

ORIGINAL_BATCH = "d516f71c83f347289452398e0f972f98"

RESERVE_USD = Decimal("0.00")
# Owner decision of 26 Nov 2026 for the final LEVEL 7 acceptance: the former $8.50 reserve does not
# apply to this task. The $2.00 task cap is what bounds the exposure now, and the balance is still
# read and enforced, so the waiver cannot turn into an unbounded spend.
RESERVE_WAIVED_BY_OWNER = True
TASK_SPEND_CAP_USD = Decimal("2.00")
SERIES_CAP_USD = Decimal("7.00")
PER_TASK_CAP_USD = Decimal("2.00")
MAX_HOURLY_PRICE_USD = Decimal("2.19")
MAX_PODS = 1

RETRY_FACTOR = Decimal("1.5")
PLANNED_MINUTES = Decimal(20)

# The floor is a safety margin, not a product cap: below it a window has no room for model load,
# a stop that bills a little longer, or one retry after an infrastructure failure.
FLOOR_MINIMUM_USD = Decimal("1.00")

MIN_VRAM_GB = 48
TARGET_MODEL = "orcarouter-qwen38-27b-q5km"


def window_cost(hourly: Decimal, minutes: Decimal = PLANNED_MINUTES) -> Decimal:
    """What one uninterrupted window costs at ``hourly``."""
    return hourly * minutes / Decimal(60)


def required_usd(hourly: Decimal, minutes: Decimal = PLANNED_MINUTES) -> Decimal:
    """What must sit above the reserve before a window may start (retry included)."""
    return max(FLOOR_MINIMUM_USD, window_cost(hourly, minutes) * RETRY_FACTOR)


@dataclass(frozen=True)
class BudgetVerdict:
    affordable_usd: Decimal
    above_reserve_usd: Decimal
    series_remaining_usd: Decimal
    worst_case_usd: Decimal
    required_usd: Decimal
    per_task_cap_usd: Decimal
    ok: bool
    reasons: tuple[str, ...]

    def as_dict(self) -> dict:
        return {
            "affordable_usd": str(self.affordable_usd),
            "above_reserve_usd": str(self.above_reserve_usd),
            "series_remaining_usd": str(self.series_remaining_usd),
            "worst_case_usd": str(self.worst_case_usd),
            "required_usd": str(self.required_usd),
            "per_task_cap_usd": str(self.per_task_cap_usd),
            "ok": self.ok,
            "reasons": list(self.reasons),
        }


def assess(
    balance: Decimal,
    spent: Decimal,
    hourly: Decimal,
    minutes: Decimal = PLANNED_MINUTES,
    task_spent: Decimal = Decimal(0),
) -> BudgetVerdict:
    """Decide whether one window at ``hourly`` fits the authorization and the account.

    ``affordable`` is the tightest of three independent caps: what is left of the $2.00 granted for
    this task (the grant covers every final run, so what already went is subtracted), what is left in
    the series, and what the account actually holds.
    """
    above = balance - RESERVE_USD
    series_remaining = SERIES_CAP_USD - spent
    task_remaining = TASK_SPEND_CAP_USD - max(task_spent, Decimal(0))
    affordable = min(task_remaining, series_remaining, above)
    worst = window_cost(hourly, minutes) * RETRY_FACTOR
    required = max(FLOOR_MINIMUM_USD, worst)

    reasons: list[str] = []
    if above <= 0:
        reasons.append("balance_exhausted")
    if task_remaining <= 0:
        reasons.append("task_authorization_spent")
    if affordable < required:
        reasons.append("budget_below_working_minimum")
    if worst > PER_TASK_CAP_USD:
        reasons.append("window_exceeds_task_cap")
    if spent + worst > SERIES_CAP_USD:
        reasons.append("window_exceeds_series_cap")
    if hourly > MAX_HOURLY_PRICE_USD:
        reasons.append("price_above_authorized_ceiling")

    return BudgetVerdict(
        affordable_usd=affordable,
        above_reserve_usd=above,
        series_remaining_usd=series_remaining,
        worst_case_usd=worst,
        required_usd=required,
        per_task_cap_usd=PER_TASK_CAP_USD,
        ok=not reasons,
        reasons=tuple(reasons),
    )


def shortfall_usd(balance: Decimal, hourly: Decimal, minutes: Decimal = PLANNED_MINUTES) -> Decimal:
    """How much more the account needs above the reserve for this window (0 when it fits)."""
    needed = required_usd(hourly, minutes)
    above = balance - RESERVE_USD
    return max(Decimal(0), needed - above)
