"""The one acceptance contract every LIVE scenario must satisfy.

A verdict is not a property of a file existing. It is the conjunction of:

* the product task actually ended in the expected terminal state (normally ``COMPLETED``);
* the artifact check saw the required result;
* the independent verifier saw fresh evidence (``evidence_ok`` and, for coding, passing tests);
* the evidence carries a real build binding, run id, task id, tool call ids and timestamps;
* the build binding equals the artifact under rollout.

A useful result from a failed task is ``PARTIAL``, never ``PASS``. This module is intentionally
free of product imports so the harnesses, the rollout and the unit tests can all use it.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

REQUIRED_SCENARIOS = ("research", "repair", "security", "computer", "memory")
BUILD_FIELDS = (
    "commit",
    "installer_sha256",
    "desktop_sha256",
    "sidecar_sha256",
    "source_digest",
)
PROFILES = {
    "research": {
        "tests": "not_failed",
        "evidence": True,
        "artifacts": ("sources_exists", "report_exists"),
    },
    "repair": {"tests": "passed", "evidence": True, "artifacts": ()},
    "security": {
        "tests": "not_failed",
        "evidence": True,
        "artifacts": ("file_exists", "report_exists"),
    },
    "computer": {
        "tests": "not_failed",
        "evidence": True,
        "artifacts": ("observed_exists",),
    },
    "memory": {"tests": "optional", "evidence": False, "artifacts": ()},
    "audit": {
        "tests": "not_failed",
        "evidence": True,
        "artifacts": ("report_exists", "observations_exists"),
    },
}

PASS = "PASS"
PARTIAL = "PARTIAL"
FAIL = "FAIL"
NOT_TESTED = "NOT_TESTED"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_build(repo: Path, stage_exe: Path | None = None) -> dict[str, str]:
    """The exact artifact binding the evidence must name. Never a timestamp."""
    repo = repo.resolve()
    desktop = (
        repo / "apps" / "desktop" / "src-tauri" / "target" / "release" / "alex-llm.exe"
    )
    sidecar = (
        repo
        / "apps"
        / "desktop"
        / "src-tauri"
        / "sidecar"
        / "alex-backend"
        / "alex-backend.exe"
    )
    bundle_dir = (
        repo
        / "apps"
        / "desktop"
        / "src-tauri"
        / "target"
        / "release"
        / "bundle"
        / "nsis"
    )
    installers = (
        sorted(bundle_dir.glob("Canalla LLM_*_x64-setup.exe"))
        if bundle_dir.is_dir()
        else []
    )
    installer = installers[-1] if installers else bundle_dir / "missing-installer.exe"
    stamp_path = (
        repo
        / "apps"
        / "desktop"
        / "src-tauri"
        / "sidecar"
        / "alex-backend"
        / "build-stamp.json"
    )
    stamp = (
        json.loads(stamp_path.read_text(encoding="utf-8"))
        if stamp_path.is_file()
        else {}
    )
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    build = {
        "commit": commit,
        "installer_sha256": sha256(installer) if installer.is_file() else "",
        "desktop_sha256": sha256(desktop) if desktop.is_file() else "",
        "sidecar_sha256": sha256(sidecar) if sidecar.is_file() else "",
        "source_digest": str(stamp.get("source_digest") or ""),
        "installer_name": installer.name,
        "version": str(stamp.get("version") or ""),
    }
    if stage_exe and stage_exe.is_file():
        build["stage_matches_desktop"] = str(
            sha256(stage_exe) == build["desktop_sha256"]
        )
    return build


def same_build(entry_build: Any, expected: dict[str, str]) -> bool:
    """True only when evidence names the exact artifact. Used before inheriting a scenario."""
    return _build_matches(entry_build, expected)


def _build_matches(entry_build: Any, expected: dict[str, str]) -> bool:
    if not isinstance(entry_build, dict):
        return False
    return all(
        str(entry_build.get(field) or "") == str(expected.get(field) or "")
        for field in BUILD_FIELDS
    )


def evaluate(
    name: str, entry: dict, build: dict[str, str], *, expected_status: str = "COMPLETED"
) -> dict:
    """Evaluate one scenario. Returns the four separate status fields and the verdict."""
    entry = entry or {}
    final = entry.get("final") or {}
    verification = entry.get("verification") or {}
    artifact = entry.get("artifact_check") or {}
    profile = PROFILES.get(name, PROFILES["research"])
    product_status = str(final.get("status") or "UNKNOWN")
    checks: dict[str, bool] = {
        "task_reached_expected_status": product_status == expected_status,
        "no_final_error": not final.get("last_error"),
        "task_id_present": True if name == "memory" else bool(entry.get("task_id")),
        "run_id_present": bool(entry.get("run_id")),
        "timestamps_present": bool(
            entry.get("started_at") and entry.get("finished_at")
        ),
        "build_matches": _build_matches(entry.get("build"), build),
        "artifact_ok": bool(entry.get("ok"))
        if name == "memory"
        else artifact.get("ok") is True,
        "artifact_fields": True
        if name == "memory"
        else all(artifact.get(field) is True for field in profile["artifacts"]),
        "tool_actions_present": True if name == "memory" else bool(entry.get("tools")),
        "tool_call_ids_unique": True
        if name == "memory"
        else bool(entry.get("tool_call_ids"))
        and len(set(entry.get("tool_call_ids") or []))
        == len(entry.get("tool_call_ids") or []),
        "not_stale": entry.get("stale") is not True,
        "no_replay": entry.get("replay_detected") is not True,
    }
    tests = str(verification.get("tests") or "unknown")
    if profile["tests"] == "passed":
        checks["tests_passed"] = tests == "passed"
    elif profile["tests"] == "not_failed":
        checks["tests_not_failed"] = tests not in {"failed", "stale"}
    if profile["evidence"]:
        checks["evidence_ok"] = verification.get("evidence_ok") is True
    # A memory scenario proves itself through its own restart/codename result.
    if name == "memory":
        checks["memory_ok"] = entry.get("ok") is True
    artifact_status = (
        PASS if (artifact.get("ok") is True and checks["artifact_fields"]) else FAIL
    )
    verification_status = (
        PASS
        if all(
            checks.get(key, True)
            for key in ("tests_passed", "tests_not_failed", "evidence_ok")
        )
        else FAIL
    )
    if product_status != expected_status:
        verdict = PARTIAL if artifact_status == PASS else FAIL
    elif not all(checks.values()):
        verdict = FAIL
    else:
        verdict = PASS
    return {
        "scenario": name,
        "product_task_status": product_status,
        "artifact_check_status": artifact_status,
        "independent_verification_status": verification_status,
        "scenario_verdict": verdict,
        "checks": checks,
        "expected_status": expected_status,
        "tests": tests,
        "evidence_ok": verification.get("evidence_ok"),
        "build_commit": (entry.get("build") or {}).get("commit"),
    }


def aggregate(entries: dict[str, dict], build: dict[str, str]) -> dict:
    results = {
        name: evaluate(name, entries.get(name) or {}, build)
        for name in REQUIRED_SCENARIOS
    }
    missing = [
        name for name, result in results.items() if result["scenario_verdict"] != PASS
    ]
    return {
        "build": build,
        "scenarios": results,
        "verdict": PASS if not missing else FAIL,
        "not_passed": missing,
    }


def evaluate_level7(entry: dict, build: dict[str, str]) -> dict:
    checks = dict(entry.get("checks") or {})
    final = entry.get("final") or {}
    required = {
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
    }
    checks["build_matches"] = _build_matches(entry.get("build"), build)
    checks["run_id_present"] = bool(entry.get("run_id"))
    checks["product_task_completed"] = str(final.get("status") or "") == "COMPLETED"
    ok = all(checks.get(key) is True for key in required) and all(
        checks.get(key) is True
        for key in ("build_matches", "run_id_present", "product_task_completed")
    )
    return {
        "scenario": "level7",
        "product_task_status": str(final.get("status") or "UNKNOWN"),
        "scenario_verdict": PASS if ok else FAIL,
        "checks": checks,
    }
