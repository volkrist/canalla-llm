"""A rejected check must explain itself, and a scratch helper is not a deliverable.

A real 69-tool task produced five `CHECK_INVALID` results and two `CHECK_REFUSED` results. The
invalid ones carried only a count, so the model resent the same malformed check five times; the
refused ones were the product's *own* re-verification of a file in the task's throwaway scratch
directory, which its own workspace policy rejects. The real deliverable had already passed twice.
"""

from __future__ import annotations

import json

from app.agent.verifier import SUPPORTED_KINDS, Verifier, normalise_check


def test_a_path_field_is_accepted_as_the_target():
    """`path` is the obvious spelling and the schema cannot forbid it inside a dict."""
    cleaned, unknown = normalise_check({"kind": "file_exists", "path": "C:/tmp/a.txt"})
    assert cleaned["target"] == "C:/tmp/a.txt"
    assert unknown == []


def test_an_unknown_field_is_named_instead_of_silently_dropped():
    verifier = Verifier()
    evidence = verifier.check({"kind": "file_exists", "targt": "C:/tmp/a.txt"})
    assert evidence.kind == "CHECK_INVALID"
    assert evidence.expected == "field"
    assert "targt" in evidence.observed
    assert "target" in (evidence.detail or {}).get("allowed_fields", [])


def test_a_missing_kind_lists_every_supported_kind_and_an_example():
    evidence = Verifier().check({"target": "C:/tmp/a.txt"})
    assert evidence.kind == "CHECK_INVALID"
    detail = evidence.detail or {}
    assert detail.get("supported_kinds") == list(SUPPORTED_KINDS)
    assert detail.get("example", {}).get("kind")


def test_a_missing_target_shows_a_valid_example_for_that_kind():
    evidence = Verifier().check({"kind": "file_sha256"})
    assert evidence.kind == "CHECK_INVALID"
    example = (evidence.detail or {}).get("example") or {}
    assert example.get("kind") == "file_sha256"
    assert example.get("expected")


def test_an_unsupported_kind_is_not_mistaken_for_a_failed_requirement():
    evidence = Verifier().check({"kind": "file_exists_now", "target": "C:/tmp/a.txt"})
    assert evidence.kind == "CHECK_INVALID"
    assert "unsupported" in evidence.observed
    assert SUPPORTED_KINDS and evidence.detail["supported_kinds"] == list(SUPPORTED_KINDS)


def test_a_valid_check_with_a_relative_target_still_runs(tmp_path):
    target = tmp_path / "out.txt"
    target.write_text("hello", encoding="utf-8")
    report = Verifier().run([{"kind": "file_exists", "target": str(target)}])
    assert report.ok is True
    assert json.loads(json.dumps(report.to_dict()))["ok"] is True
