"""The financial reader must not depend on there being spend to read.

A real crash on 26 Nov 2026 proved the risk: ``sum()`` over an empty generator returns ``int`` 0, so
``gpu_today.quantize(...)`` raised ``AttributeError`` on the first day with no GPU billing rows — the
exact day an operator most wants the storage projection. The helper is pinned here so the report
cannot regress into "works only when money was already spent".
"""

from __future__ import annotations

import importlib.util
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "artifacts" / "acceptance-127" / "live" / "finance_now.py"


def _finance_module():
    spec = importlib.util.spec_from_file_location("finance_now_under_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_day_without_rows_is_a_decimal_zero():
    module = _finance_module()
    total = module.day_total([], "2026-11-26")
    assert total == Decimal("0")
    assert isinstance(total, Decimal), "an int here crashes .quantize() in the report"


def test_only_rows_of_the_requested_day_are_summed():
    module = _finance_module()
    rows = [
        {"startTime": "2026-11-26T01:00:00Z", "totalAmount": "0.25"},
        {"startTime": "2026-11-25T23:00:00Z", "totalAmount": "9.99"},
        {"startTime": "2026-11-26T02:00:00Z", "totalAmount": None},
        {"startTime": None, "totalAmount": "3.00"},
    ]
    assert module.day_total(rows, "2026-11-26") == Decimal("0.25")


def test_a_missing_records_payload_is_still_a_decimal():
    module = _finance_module()
    assert module.day_total(None, "2026-11-26") == Decimal("0")


def test_the_reserve_is_the_authorized_policy_not_a_second_copy():
    """The report once carried its own ``RESERVE = 8.50`` next to the policy module, so it kept
    projecting a line the owner had waived and priced GPU hours at an A40 rate. Two limits for one
    account is a defect, not a default."""
    import sys

    live = REPO / "artifacts" / "acceptance-127" / "live"
    sys.path.insert(0, str(live))
    import finance_policy

    module = _finance_module()
    assert module.RESERVE == finance_policy.RESERVE_USD
    assert module.finance_policy.MAX_HOURLY_PRICE_USD == finance_policy.MAX_HOURLY_PRICE_USD
