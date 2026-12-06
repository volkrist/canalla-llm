"""Negative regressions for the LIVE acceptance contract.

Every case here is one of the false-PASS shapes an independent review can produce. The contract must
refuse all of them; only a completed, verified, build-bound scenario may pass.
"""

from __future__ import annotations

import copy
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CONTRACT_PATH = ROOT / "artifacts" / "acceptance-127" / "live" / "scenario_contract.py"
spec = importlib.util.spec_from_file_location("scenario_contract", CONTRACT_PATH)
contract = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(contract)

BUILD = {
    "commit": "9a4575f",
    "installer_sha256": "installer",
    "desktop_sha256": "desktop",
    "sidecar_sha256": "sidecar",
    "source_digest": "digest",
}


def research_entry() -> dict:
    return {
        "run_id": "run-1",
        "task_id": "task-1",
        "started_at": "2026-12-06T12:00:00Z",
        "finished_at": "2026-12-06T12:05:00Z",
        "tools": {"web_search": 2, "web_fetch": 2},
        "tool_call_ids": ["a", "b", "c"],
        "final": {"status": "COMPLETED"},
        "verification": {"tests": "not_applicable", "evidence_ok": True},
        "artifact_check": {"ok": True, "sources_exists": True, "report_exists": True},
        "build": dict(BUILD),
    }


def repair_entry() -> dict:
    entry = research_entry()
    entry["tools"] = {"write_file": 2, "run_python": 2}
    entry["verification"] = {"tests": "passed", "evidence_ok": True}
    entry["artifact_check"] = {"ok": True}
    return entry


def verdict(entry: dict, name: str = "research") -> str:
    return contract.evaluate(name, entry, BUILD)["scenario_verdict"]


def test_a_completed_verified_scenario_passes():
    assert verdict(research_entry()) == contract.PASS


def test_failed_task_with_a_good_artifact_is_partial_never_pass():
    entry = research_entry()
    entry["final"] = {"status": "FAILED", "phase": "partial"}
    result = contract.evaluate("research", entry, BUILD)
    assert result["scenario_verdict"] == contract.PARTIAL
    assert result["scenario_verdict"] != contract.PASS
    assert result["product_task_status"] == "FAILED"
    assert result["artifact_check_status"] == contract.PASS


def test_completed_but_tests_failed_is_not_pass():
    entry = repair_entry()
    entry["verification"]["tests"] = "failed"
    assert verdict(entry, "repair") != contract.PASS


def test_completed_but_artifact_missing_is_not_pass():
    entry = research_entry()
    entry["artifact_check"] = {"ok": False, "sources_exists": True, "report_exists": False}
    assert verdict(entry) != contract.PASS


def test_evidence_ok_false_is_not_pass():
    entry = research_entry()
    entry["verification"]["evidence_ok"] = False
    assert verdict(entry) != contract.PASS


def test_stale_verification_is_not_pass():
    entry = research_entry()
    entry["verification"]["tests"] = "stale"
    assert verdict(entry) != contract.PASS


def test_artifact_from_another_build_is_not_pass():
    entry = research_entry()
    entry["build"] = {**BUILD, "sidecar_sha256": "other"}
    assert verdict(entry) != contract.PASS


def test_missing_build_binding_is_not_pass():
    entry = research_entry()
    del entry["build"]
    assert verdict(entry) != contract.PASS


def test_missing_run_id_is_not_pass():
    entry = research_entry()
    del entry["run_id"]
    assert verdict(entry) != contract.PASS


def test_replayed_tool_call_id_is_not_pass():
    entry = research_entry()
    entry["tool_call_ids"] = ["a", "a"]
    assert verdict(entry) != contract.PASS


def test_stale_or_replay_flags_are_not_pass():
    entry = research_entry()
    entry["stale"] = True
    assert verdict(entry) != contract.PASS
    entry = research_entry()
    entry["replay_detected"] = True
    assert verdict(entry) != contract.PASS


def test_a_fake_top_level_pass_does_not_help():
    entry = research_entry()
    entry["verdict"] = "PASS"
    entry["final"] = {"status": "FAILED", "phase": "partial"}
    assert contract.evaluate("research", entry, BUILD)["scenario_verdict"] != contract.PASS


def test_missing_scenario_fails_the_aggregate():
    entries = {
        "research": research_entry(),
        "repair": repair_entry(),
        "security": research_entry(),
        "computer": research_entry(),
    }
    assert contract.aggregate(entries, BUILD)["verdict"] == contract.FAIL


def test_a_valid_level7_passes_and_a_missing_check_fails():
    entry = {
        "run_id": "run-l7",
        "build": dict(BUILD),
        "final": {"status": "COMPLETED"},
        "checks": {
            "backend_process_killed": True,
            "backend_really_restarted": True,
            "same_task_id": True,
            "same_pod_adopted": True,
            "new_model_response_after_restart": True,
            "new_tool_result_after_restart": True,
            "new_tool_call_id_after_restart": True,
            "tests_passed": True,
            "evidence_ok": True,
            "exactly_one_completed": True,
            "task_completed": True,
        },
    }
    assert contract.evaluate_level7(copy.deepcopy(entry), BUILD)["scenario_verdict"] == contract.PASS
    broken = copy.deepcopy(entry)
    broken["checks"]["same_pod_adopted"] = False
    assert contract.evaluate_level7(broken, BUILD)["scenario_verdict"] == contract.FAIL
