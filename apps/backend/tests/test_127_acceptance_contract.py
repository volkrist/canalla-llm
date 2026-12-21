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
    "version": "1.2.8",
}
BACKEND = {"version": "1.2.8", "source_digest": "digest"}


def research_entry() -> dict:
    return {
        "run_id": "run-1",
        "task_id": "task-1",
        "chat_id": "chat-1",
        "chat_scoped": True,
        "task_chat_id": "chat-1",
        "started_at": "2026-12-06T12:00:00Z",
        "finished_at": "2026-12-06T12:05:00Z",
        "seconds": 300.0,
        "tools": {"web_search": 2, "web_fetch": 2},
        "tool_call_ids": ["a", "b", "c"],
        "operations": {
            "duplicate_ids": [],
            "repeated_side_effects": [],
            "repeat_reads": [],
            "reverifications": [],
            "replay_detected": False,
        },
        "termination": {"termination_source": "PRODUCT", "termination_reason": "COMPLETED"},
        "final": {"status": "COMPLETED"},
        "verification": {"tests": "not_applicable", "evidence_ok": True},
        "artifact_check": {"ok": True, "sources_exists": True, "report_exists": True},
        "build": dict(BUILD),
        "backend": dict(BACKEND),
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


def test_stopped_task_is_never_pass_even_with_a_perfect_artifact():
    entry = research_entry()
    entry["final"] = {"status": "STOPPED"}
    entry["termination"] = {"termination_source": "PRODUCT", "termination_reason": "STOPPED"}
    result = contract.evaluate("research", entry, BUILD)
    assert result["artifact_check_status"] == contract.PASS
    assert result["scenario_verdict"] == contract.PARTIAL


def test_harness_termination_is_not_a_product_completion():
    entry = research_entry()
    entry["termination"] = {
        "termination_source": "HARNESS",
        "termination_reason": "NO_PROGRESS",
    }
    result = contract.evaluate("research", entry, BUILD)
    assert result["checks"]["product_terminated_it"] is False
    assert result["scenario_verdict"] != contract.PASS


def test_missing_task_is_not_pass():
    entry = research_entry()
    entry["final"] = {"status": "NO_TASK"}
    entry["task_id"] = ""
    entry["termination"] = {"termination_source": "HARNESS", "termination_reason": "NO_TASK"}
    assert contract.evaluate("research", entry, BUILD)["scenario_verdict"] == contract.FAIL


def test_task_from_another_chat_is_not_pass():
    entry = research_entry()
    entry["task_chat_id"] = "chat-2"
    assert contract.evaluate("research", entry, BUILD)["scenario_verdict"] != contract.PASS


def test_impossible_timestamps_are_not_pass():
    entry = research_entry()
    entry["finished_at"] = "2026-12-06T11:59:00Z"
    assert contract.evaluate("research", entry, BUILD)["scenario_verdict"] != contract.PASS
    entry = research_entry()
    entry["started_at"] = "2026-12-06T12:05:00Z"
    entry["finished_at"] = "2026-12-06T12:05:00Z"
    assert contract.evaluate("research", entry, BUILD)["scenario_verdict"] != contract.PASS


def test_an_entry_older_than_the_read_artifact_is_not_pass():
    entry = research_entry()
    entry["build"] = {**BUILD, "captured_at": "2026-12-06T13:00:00+00:00"}
    assert contract.evaluate("research", entry, BUILD)["scenario_verdict"] != contract.PASS


def test_a_repeated_side_effect_is_not_pass():
    entry = research_entry()
    entry["operations"] = {
        "duplicate_ids": [],
        "repeated_side_effects": [{"tool": "write_file", "arguments_digest": "d"}],
        "repeat_reads": [],
        "reverifications": [],
        "replay_detected": True,
    }
    assert contract.evaluate("research", entry, BUILD)["scenario_verdict"] != contract.PASS


def test_a_legitimate_reverification_is_allowed():
    entry = repair_entry()
    entry["operations"] = {
        "duplicate_ids": [],
        "repeated_side_effects": [],
        "repeat_reads": [],
        "reverifications": [{"tool": "run_process", "arguments_digest": "d"}],
        "replay_detected": False,
    }
    assert contract.evaluate("repair", entry, BUILD)["scenario_verdict"] == contract.PASS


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
        "started_at": "2026-12-06T12:00:00Z",
        "finished_at": "2026-12-06T12:10:00Z",
        "seconds": 600.0,
        "task_id": "task-l7",
        "mode": "live",
        "backend": dict(BACKEND),
        "killed_pid": 111,
        "old_pid_gone": True,
        "backend_dead_instant": True,
        "new_pid": 222,
        "different_process": True,
        "backend_back": True,
        "pod_before_kill": "pod-1",
        "pod_after_restart": "pod-1",
        "before_kill": {"tool_calls_used": 3},
        "events_before_kill": {"MODEL_RESPONSE": 1, "TOOL_RESULT": 1, "COMPLETED": 0},
        "model_responses_total": 2,
        "tool_results_total": 2,
        "attempts": [{"attempt": 1, "task": "task-l7"}],
        "ledger_before_kill": {"tool_call_ids": ["a"]},
        "after_restart_row": {"status": "COMPLETED"},
        "after_resume": {
            "model_responses": 1,
            "tool_results": 1,
            "completed": 1,
            "new_tool_call_ids": ["b"],
        },
        "completed_events": 1,
        "same_task": True,
        "verification": {"tests": "passed", "evidence_ok": True},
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
    broken["pod_after_restart"] = "pod-2"
    broken["checks"]["same_pod_adopted"] = False
    assert contract.evaluate_level7(broken, BUILD)["scenario_verdict"] == contract.FAIL


def test_memory_status_and_verdict_agree():
    entry = {
        "run_id": "run-m",
        "started_at": "2026-12-06T12:00:00Z",
        "finished_at": "2026-12-06T12:04:00Z",
        "seconds": 240.0,
        "build": dict(BUILD),
        "backend": dict(BACKEND),
        "ok": True,
        "final": {"status": "COMPLETED"},
    }
    result = contract.evaluate("memory", entry, BUILD)
    assert result["artifact_check_status"] == contract.PASS
    assert result["scenario_verdict"] == contract.PASS
    entry["ok"] = False
    result = contract.evaluate("memory", entry, BUILD)
    assert result["artifact_check_status"] == contract.FAIL
    assert result["scenario_verdict"] == contract.FAIL


def _call(call_id: str, tool: str, digest: str) -> dict:
    return {
        "kind": "MODEL_TOOL_CALL",
        "payload": {"tool_call_id": call_id, "tool": tool, "arguments_digest": digest},
    }


def _result(call_id: str, tool: str, digest: str, result: str) -> dict:
    return {
        "kind": "TOOL_RESULT",
        "payload": {
            "tool_call_id": call_id,
            "tool": tool,
            "arguments_digest": digest,
            "result_digest": result,
        },
    }


def test_operation_audit_distinguishes_reads_from_repeated_side_effects():
    events = [
        _call("1", "read_file", "d-read"),
        _result("1", "read_file", "d-read", "r1"),
        _call("2", "read_file", "d-read"),
        _result("2", "read_file", "d-read", "r1"),
        _call("3", "write_file", "d-write"),
        _result("3", "write_file", "d-write", "ok"),
        _call("4", "write_file", "d-write"),
        _result("4", "write_file", "d-write", "ok"),
    ]
    audit = contract.audit_operations(events)
    assert len(audit["repeat_reads"]) == 1
    assert len(audit["repeated_side_effects"]) == 1
    assert audit["replay_detected"] is True


def test_operation_audit_allows_test_rerun_after_a_fix():
    events = [
        _call("1", "run_process", "d-pytest"),
        _result("1", "run_process", "d-pytest", "fail"),
        {"kind": "FILE_CHANGED", "payload": {"path": "broken/stats.py"}},
        _call("2", "run_process", "d-pytest"),
        _result("2", "run_process", "d-pytest", "pass"),
    ]
    audit = contract.audit_operations(events)
    assert audit["repeated_side_effects"] == []
    assert len(audit["reverifications"]) == 1
    assert audit["replay_detected"] is False


def test_operation_audit_flags_a_duplicate_id():
    events = [
        _call("same", "read_file", "d"),
        _result("same", "read_file", "d", "r"),
        _call("same", "read_file", "d"),
        _result("same", "read_file", "d", "r"),
    ]
    audit = contract.audit_operations(events)
    assert audit["duplicate_ids"] == ["same"]
    assert audit["replay_detected"] is True


def test_a_stored_level7_pass_is_recomputed_from_primary_evidence():
    """The eleven booleans are not the verdict: a stored true cannot hide absent primary data."""
    entry = {
        "run_id": "run-l7",
        "build": dict(BUILD),
        "started_at": "2026-12-06T12:00:00Z",
        "finished_at": "2026-12-06T12:10:00Z",
        "seconds": 600.0,
        "task_id": "task-l7",
        "mode": "live",
        "backend": dict(BACKEND),
        "final": {"status": "COMPLETED"},
        "checks": {
            key: True
            for key in (
                "backend_process_killed",
                "backend_really_restarted",
                "same_task_id",
                "same_pod_adopted",
                "new_model_response_after_restart",
                "new_tool_result_after_restart",
                "new_tool_call_id_after_restart",
                "tests_passed",
                "evidence_ok",
                "exactly_one_completed",
                "task_completed",
            )
        },
    }
    result = contract.evaluate_level7(entry, BUILD)
    assert result["scenario_verdict"] == contract.FAIL
    assert result["stored_mismatches"]["backend_process_killed"] == {
        "stored": True,
        "recomputed": False,
    }
