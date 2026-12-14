"""The one financial policy every paid acceptance component obeys.

Owner decision of 26 Nov 2026 (final completion): **every artificial limit is cancelled** — the
$8.50 reserve, the $2.00 per-task grant, the $5.00/$7.00 series caps, the "previous grant left"
check and the $1.00 working floor. The only cumulative limit is the money that is really on the
RunPod account. Historical spend stays in the ledger as history; it is never a reason to refuse a
window while the account can still pay for one.

What remains is technical, not budgetary:

* at most **$2.19/hour**, with the A100 PCIe at $2.09 preferred when it is bookable;
* exactly **one** Pod;
* the balance must cover the planned window **and** a bounded stop margin, so a run can always be
  stopped safely instead of leaving a Pod the account can no longer pay for;
* no top-up, no credit, no negative balance, no new Network Volume.

``spent`` is therefore reported, never subtracted. A cheaper card lowers the requirement; a
pricier one above the ceiling is refused by name, not rounded into a budget failure.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

ORIGINAL_BATCH = "d516f71c83f347289452398e0f972f98"

# No artificial floor beyond the owner's current directive (14 Dec 2026): the balance must stay at
# or above $5.00, and at most $4.00 of new GPU money may be spent across the directive's windows.
RESERVE_USD = Decimal("5.00")
RESERVE_WAIVED_BY_OWNER = False
DIRECTIVE_GPU_CAP_USD = Decimal("4.00")
FIRST_STAGE_CAP_USD = Decimal("1.00")

MAX_HOURLY_PRICE_USD = Decimal("2.19")
MAX_PODS = 1

# How long one acceptance window is planned to take (model load, task, kill, resume, pytest). This
# is an estimate used to ask "does the balance cover this operation", never a hard stop.
PLANNED_MINUTES = Decimal(20)

# Time that must remain affordable to finish a generation and terminate the Pod after the window.
# Two minutes of GPU is the measured worst case for a clean stop plus the provider's settle time.
STOP_MARGIN_SECONDS = Decimal(120)

MIN_VRAM_GB = 48
TARGET_MODEL = "orcarouter-qwen38-27b-q5km"


def window_cost(hourly: Decimal, minutes: Decimal = PLANNED_MINUTES) -> Decimal:
    """What one uninterrupted window costs at ``hourly``."""
    return hourly * minutes / Decimal(60)


def stop_margin(hourly: Decimal) -> Decimal:
    """What must stay affordable to stop safely after the window."""
    return hourly * STOP_MARGIN_SECONDS / Decimal(3600)


def required_usd(hourly: Decimal, minutes: Decimal = PLANNED_MINUTES) -> Decimal:
    """The balance one window needs: the planned cost plus the stop margin."""
    return window_cost(hourly, minutes) + stop_margin(hourly)


@dataclass(frozen=True)
class BudgetVerdict:
    balance_usd: Decimal
    hourly_usd: Decimal
    window_usd: Decimal
    stop_margin_usd: Decimal
    required_usd: Decimal
    ok: bool
    reasons: tuple[str, ...]

    @property
    def affordable_usd(self) -> Decimal:
        """The money that may be spent: the real balance, never a smaller artificial cap."""
        return self.balance_usd

    def as_dict(self) -> dict:
        return {
            "balance_usd": str(self.balance_usd),
            "hourly_usd": str(self.hourly_usd),
            "window_usd": str(self.window_usd),
            "stop_margin_usd": str(self.stop_margin_usd),
            "required_usd": str(self.required_usd),
            "affordable_usd": str(self.affordable_usd),
            "ok": self.ok,
            "reasons": list(self.reasons),
        }


def assess(
    balance: Decimal,
    hourly: Decimal,
    minutes: Decimal = PLANNED_MINUTES,
) -> BudgetVerdict:
    """Decide whether one window at ``hourly`` is payable from the real balance.

    There is no spend history in this decision on purpose: the owner cancelled the former grants,
    and a series total from yesterday cannot make today's paid window unaffordable.
    """
    required = required_usd(hourly, minutes)
    reasons: list[str] = []
    if balance <= 0:
        reasons.append("balance_exhausted")
    elif balance < required:
        reasons.append("balance_insufficient")
    if hourly > MAX_HOURLY_PRICE_USD:
        reasons.append("price_above_authorized_ceiling")

    return BudgetVerdict(
        balance_usd=balance,
        hourly_usd=hourly,
        window_usd=window_cost(hourly, minutes),
        stop_margin_usd=stop_margin(hourly),
        required_usd=required,
        ok=not reasons,
        reasons=tuple(reasons),
    )


def shortfall_usd(balance: Decimal, hourly: Decimal, minutes: Decimal = PLANNED_MINUTES) -> Decimal:
    """How much more the account needs for this window (0 when it already fits)."""
    return max(Decimal(0), required_usd(hourly, minutes) - balance)


@dataclass(frozen=True)
class DirectiveVerdict:
    balance_usd: Decimal
    hourly_usd: Decimal
    estimated_usd: Decimal
    spent_usd: Decimal
    remaining_usd: Decimal
    protected_usd: Decimal
    session_budget_usd: Decimal
    ok: bool
    reasons: tuple[str, ...]

    def as_dict(self) -> dict:
        return {
            "balance_usd": str(self.balance_usd),
            "hourly_usd": str(self.hourly_usd),
            "estimated_usd": str(self.estimated_usd),
            "spent_usd": str(self.spent_usd),
            "remaining_usd": str(self.remaining_usd),
            "protected_usd": str(self.protected_usd),
            "session_budget_usd": str(self.session_budget_usd),
            "ok": self.ok,
            "reasons": list(self.reasons),
        }


def assess_directive(
    balance: Decimal,
    hourly: Decimal,
    lease_seconds: int,
    spent: Decimal,
    *,
    cap: Decimal = DIRECTIVE_GPU_CAP_USD,
    floor: Decimal = RESERVE_USD,
    min_session: Decimal = Decimal("0.10"),
) -> DirectiveVerdict:
    """The one decision a paid window may make, as a pure function.

    It is deliberately built from four independent numbers: the money on the account, the money
    this directive already spent, the cost of the window at this rate, and the protected floor.
    The old check computed `min(cap, estimated) > cap`, which can never be true, so the cumulative
    budget was never enforced. This function is unit-tested instead of trusted.
    """
    estimated = hourly * Decimal(str(max(60, int(lease_seconds)))) / Decimal(3600)
    remaining = cap - spent
    reasons: list[str] = []
    if hourly > MAX_HOURLY_PRICE_USD:
        reasons.append("price_above_authorized_ceiling")
    if estimated > cap:
        reasons.append("session_cap_exceeded")
    if estimated > remaining:
        reasons.append("directive_budget")
    if balance - estimated < floor:
        reasons.append("protected_balance")
    session_budget = min(max(remaining, Decimal(0)), max(balance - floor, Decimal(0)))
    if session_budget < min_session:
        reasons.append("session_budget_too_small")
    return DirectiveVerdict(
        balance_usd=balance,
        hourly_usd=hourly,
        estimated_usd=estimated,
        spent_usd=spent,
        remaining_usd=remaining,
        protected_usd=floor,
        session_budget_usd=session_budget,
        ok=not reasons,
        reasons=tuple(reasons),
    )
