"""The evidence ledger's replacement rule, pinned by the sequence that once broke it.

The hypothesis under test: a third record (a second PASS with the same expected/observed strings as
the first) must not be dropped because a later FAIL sits between them. `latest()` must end on the
newest record per requirement, and an unrelated PASS must never retire an open failure.
"""

from __future__ import annotations

from app.agent.evidence import Evidence, EvidenceLedger


def _file(target: str, ok: bool, observed: str) -> Evidence:
    return Evidence(
        kind="file_exists",
        target=target,
        ok=ok,
        expected="file >= 1 bytes",
        observed=observed,
        source="verify_result",
    )


def test_pass_fail_pass_ends_on_the_newest_pass():
    ledger = EvidenceLedger()
    ledger.add(_file("C:/w/out.txt", True, "exists=True size=10"))
    ledger.add(_file("C:/w/out.txt", False, "exists=False size=0"))
    ledger.add(_file("C:/w/out.txt", True, "exists=True size=10"))
    assert len(ledger) == 3, "the third record is a real observation, not a duplicate"
    assert ledger.latest()[-1].ok is True
    assert ledger.ok is True


def test_an_immediately_repeated_identical_observation_adds_nothing():
    ledger = EvidenceLedger()
    ledger.add(_file("C:/w/out.txt", True, "exists=True size=10"))
    ledger.add(_file("C:/w/out.txt", True, "exists=True size=10"))
    assert len(ledger) == 1


def test_unrelated_green_evidence_does_not_retire_an_open_failure():
    ledger = EvidenceLedger()
    ledger.add(_file("C:/w/missing.txt", False, "exists=False size=0"))
    ledger.add(_file("C:/w/other.txt", True, "exists=True size=5"))
    assert ledger.ok is False
    assert [item.target for item in ledger.latest() if not item.ok] == ["C:/w/missing.txt"]


def test_a_diagnostic_row_never_becomes_a_requirement():
    ledger = EvidenceLedger()
    ledger.add(_file("C:/w/out.txt", True, "exists=True size=10"))
    ledger.record("CHECK_INVALID", "", False, expected="target", observed="missing")
    assert ledger.ok is True
    assert len(ledger) == 2
