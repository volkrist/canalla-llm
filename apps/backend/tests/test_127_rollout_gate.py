"""Negative regressions for the rollout gate.

A stored `verdict: PASS` must never be enough to upgrade production. These cases are the exact
shapes the independent review found: a FAILED task with a good artifact, a stale build, a missing
scenario, failed/stale tests, a broken LEVEL 7 and an audit that ended outside its scope.
"""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LIVE = ROOT / "artifacts" / "acceptance-127" / "live"
spec = importlib.util.spec_from_file_location("rollout_gate", LIVE / "rollout_gate.py")
gate = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(gate)

BUILD = {
    "commit": "9a4575f",
    "installer_sha256": "installer",
    "desktop_sha256": "desktop",
    "sidecar_sha256": "sidecar",
    "source_digest": "digest",
}


def scenario(name: str) -> dict:
    entry = {
        "run_id": f"run-{name}",
        "task_id": f"task-{name}",
        "started_at": "2026-12-06T12:00:00Z",
        "finished_at": "2026-12-06T12:05:00Z",
        "tools": {"web_search": 1},
        "tool_call_ids": ["a", "b"],
        "final": {"status": "COMPLETED"},
        "verification": {"tests": "not_applicable", "evidence_ok": True},
        "artifact_check": {"ok": True},
        "build": dict(BUILD),
    }
    if name == "research":
        entry["artifact_check"].update({"sources_exists": True, "report_exists": True})
    elif name == "repair":
        entry["verification"]["tests"] = "passed"
    elif name == "security":
        entry["artifact_check"].update({"file_exists": True, "report_exists": True})
    elif name == "computer":
        entry["artifact_check"].update({"observed_exists": True})
    elif name == "memory":
        entry["ok"] = True
    return entry


def valid_evidence() -> dict[str, dict]:
    capabilities = {name: scenario(name) for name in gate.contract.REQUIRED_SCENARIOS}
    level7 = {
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
    audit = scenario("audit")
    audit["final"] = {"status": "COMPLETED", "last_error": None}
    audit["artifact_check"].update({"report_exists": True, "observations_exists": True})
    return {"capabilities": capabilities, "level7": level7, "audit": audit}


def write_evidence(tmp_path: Path, evidence: dict[str, dict]) -> None:
    for key, doc in evidence.items():
        (tmp_path / gate.EVIDENCE[key]).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def run(tmp_path: Path, evidence: dict[str, dict], build: dict | None = None) -> dict:
    write_evidence(tmp_path, evidence)
    return gate.evaluate_evidence(build or BUILD, tmp_path)


def blocked(result: dict, name: str) -> bool:
    return result["verdict"] == "BLOCKED" and name in result["blocked"]


def test_a_complete_build_bound_batch_is_ready(tmp_path):
    result = run(tmp_path, valid_evidence())
    assert result["verdict"] == "READY", result["blocked"]


def test_a_stored_pass_on_a_failed_task_is_blocked(tmp_path):
    evidence = valid_evidence()
    evidence["capabilities"]["research"]["final"] = {"status": "FAILED", "phase": "partial"}
    evidence["capabilities"]["research"]["verdict"] = "PASS"
    result = run(tmp_path, evidence)
    assert blocked(result, "scenario.research")
    assert result["verdict"] != "READY"


def test_a_different_build_is_blocked(tmp_path):
    evidence = valid_evidence()
    evidence["capabilities"]["repair"]["build"] = {**BUILD, "sidecar_sha256": "other"}
    result = run(tmp_path, evidence)
    assert blocked(result, "scenario.repair")


def test_a_missing_scenario_is_blocked(tmp_path):
    evidence = valid_evidence()
    del evidence["capabilities"]["computer"]
    result = run(tmp_path, evidence)
    assert blocked(result, "scenario.computer")


def test_stale_tests_are_blocked(tmp_path):
    evidence = valid_evidence()
    evidence["capabilities"]["security"]["verification"]["tests"] = "stale"
    evidence["capabilities"]["security"]["stale"] = True
    result = run(tmp_path, evidence)
    assert blocked(result, "scenario.security")


def test_failed_tests_in_a_coding_scenario_are_blocked(tmp_path):
    evidence = valid_evidence()
    evidence["capabilities"]["repair"]["verification"]["tests"] = "failed"
    result = run(tmp_path, evidence)
    assert blocked(result, "scenario.repair")


def test_missing_evidence_ok_is_blocked(tmp_path):
    evidence = valid_evidence()
    evidence["capabilities"]["research"]["verification"]["evidence_ok"] = False
    result = run(tmp_path, evidence)
    assert blocked(result, "scenario.research")


def test_a_missing_level7_check_is_blocked(tmp_path):
    evidence = valid_evidence()
    evidence["level7"]["checks"]["same_pod_adopted"] = False
    result = run(tmp_path, evidence)
    assert blocked(result, "scenario.level7")


def test_an_audit_that_ended_out_of_scope_is_blocked(tmp_path):
    evidence = valid_evidence()
    evidence["audit"]["final"] = {
        "status": "FAILED",
        "phase": "partial",
        "last_error": "security_target_out_of_scope",
    }
    evidence["audit"]["verdict"] = "PASS"
    result = run(tmp_path, evidence)
    assert blocked(result, "scenario.audit")


def test_missing_files_are_blocked_not_ready(tmp_path):
    evidence = valid_evidence()
    del evidence["audit"]
    result = run(tmp_path, evidence)
    assert blocked(result, "scenario.audit")


def test_a_stage_binary_that_does_not_match_is_blocked(tmp_path):
    evidence = valid_evidence()
    stage = tmp_path / "stage.exe"
    stage.write_bytes(b"not the desktop binary")
    write_evidence(tmp_path, evidence)
    result = gate.evaluate_evidence(BUILD, tmp_path, stage)
    assert blocked(result, "stage.matches_desktop")


def test_replayed_tool_call_ids_are_blocked(tmp_path):
    evidence = valid_evidence()
    evidence["capabilities"]["computer"]["tool_call_ids"] = ["same", "same"]
    result = run(tmp_path, evidence)
    assert blocked(result, "scenario.computer")


def test_evidence_is_not_mutated_by_evaluation(tmp_path):
    evidence = valid_evidence()
    snapshot = copy.deepcopy(evidence)
    run(tmp_path, evidence)
    assert evidence == snapshot
