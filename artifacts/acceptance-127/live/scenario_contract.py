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
import os
import subprocess
from datetime import datetime, timezone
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
# Tools whose repetition can produce a second visible effect. `run_process` is included, but a
# repeat with a *different* result (or after a file changed) is the legitimate "run the tests
# again after the fix" and is not flagged.
MUTATING_TOOLS = frozenset(
    {
        "write_file",
        "apply_patch",
        "edit_file",
        "copy_file",
        "move_file",
        "delete_file",
        "delete_directory",
        "create_directory",
        "run_process",
        "install_dependency",
        "install_software",
        "fill_form_field",
        "form_submit",
        "browser_write",
        "gui",
    }
)
TERMINAL = {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}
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


def load_build(
    repo: Path,
    stage_exe: Path | None = None,
    installer: Path | None = None,
    product_commit: str | None = None,
) -> dict[str, str]:
    """The exact artifact binding the evidence must name. Never a timestamp.

    `installer` may be passed explicitly (or via `CANALLA_INSTALLER`); sorting the bundle directory
    and taking the last name can bind a run to a stale 1.2.7 installer that sorts after 1.2.8.

    `product_commit` is the commit the binaries were built from. It is deliberately *not* `HEAD`: a
    report or evidence commit made after the build must not invalidate an unchanged binary, while
    an actual product-code change still needs a rebuild (the source digest catches that).
    """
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
    explicit = installer or (
        Path(os.environ["CANALLA_INSTALLER"]) if os.environ.get("CANALLA_INSTALLER") else None
    )
    if explicit is not None:
        installer_path = Path(explicit)
    elif installers:
        installer_path = installers[-1]
    else:
        installer_path = bundle_dir / "missing-installer.exe"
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
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    commit = str(product_commit or stamp.get("commit") or head or "").strip()
    version = str(stamp.get("version") or stamp.get("product_version") or "")
    build = {
        "commit": commit,
        "installer_sha256": sha256(installer_path) if installer_path.is_file() else "",
        "desktop_sha256": sha256(desktop) if desktop.is_file() else "",
        "sidecar_sha256": sha256(sidecar) if sidecar.is_file() else "",
        "source_digest": str(stamp.get("source_digest") or ""),
        "installer_name": installer_path.name,
        "installer_exists": installer_path.is_file(),
        "version": version,
        # When this harness read the artifacts. A scenario that claims to have started before
        # this instant is not from this process, and the contract rejects it.
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        # For the gate: no product-code change reaches production without a rebuild of this commit.
        "repository_head": head,
    }
    if stage_exe and stage_exe.is_file():
        build["stage_matches_desktop"] = str(
            sha256(stage_exe) == build["desktop_sha256"]
        )
    return build


def _parse_iso(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def timestamps_sane(entry: dict) -> bool:
    """The two stamps must bracket a real, forward-moving observation.

    Presence alone was the earlier check, so a copied pair of strings passed. A verification
    window that ends before it starts, or that is zero-length, is not evidence of a run.
    """
    started = _parse_iso(entry.get("started_at"))
    finished = _parse_iso(entry.get("finished_at"))
    if not started or not finished:
        return False
    if finished < started:
        return False
    recorded = entry.get("seconds")
    elapsed = (finished - started).total_seconds()
    if elapsed <= 0:
        return False
    if isinstance(recorded, (int, float)) and recorded >= 0 and elapsed + 120 < recorded:
        # The stamps claim a shorter window than the driver measured.
        return False
    captured = _parse_iso((entry.get("build") or {}).get("captured_at"))
    if captured and started < captured:
        # The scenario claims to have started before this harness read the artifact.
        return False
    return True


def audit_operations(events: list[dict]) -> dict:
    """Classify repeated operations, not merely repeated ids.

    A unique `tool_call_id` is necessary and not sufficient: the same irreversible operation can
    be re-issued under a new id. This walks the journal in order and reports

    * ``duplicate_ids``    — the same id twice (a real replay of the record itself);
    * ``repeat_reads``      — the same read-only call with the same arguments (allowed);
    * ``repeated_side_effects`` — the same mutating call with the same arguments, the same result
      and no file change between the two, i.e. a second visible effect with nothing new;
    * ``reverifications``   — the same mutating call whose result changed, or that ran after a
      file change (the legitimate "run the tests again").
    """
    seen_ids: set[str] = set()
    duplicate_ids: list[str] = []
    last_by_operation: dict[tuple[str, str], dict[str, Any]] = {}
    repeat_reads: list[dict[str, Any]] = []
    repeated_side_effects: list[dict[str, Any]] = []
    reverifications: list[dict[str, Any]] = []
    pending: dict[str, dict[str, Any]] = {}
    changed_since: dict[tuple[str, str], bool] = {}

    for event in events or []:
        kind = str(event.get("kind") or "")
        payload = event.get("payload") or {}
        if kind == "FILE_CHANGED":
            for key in changed_since:
                changed_since[key] = True
            continue
        if kind == "MODEL_TOOL_CALL":
            call_id = str(payload.get("tool_call_id") or "")
            tool = str(payload.get("tool") or "")
            digest = str(payload.get("arguments_digest") or "")
            if call_id and call_id in seen_ids:
                duplicate_ids.append(call_id)
            seen_ids.add(call_id)
            pending[call_id] = {"tool": tool, "digest": digest}
            continue
        if kind != "TOOL_RESULT":
            continue
        call_id = str(payload.get("tool_call_id") or "")
        call = pending.pop(call_id, None) or {}
        tool = str(payload.get("tool") or call.get("tool") or "")
        digest = str(payload.get("arguments_digest") or call.get("digest") or "")
        result = str(payload.get("result_digest") or "")
        key = (tool, digest)
        previous = last_by_operation.get(key)
        row = {"tool": tool, "arguments_digest": digest, "result_digest": result}
        if previous is not None:
            if tool in MUTATING_TOOLS:
                if previous.get("result_digest") == result and not changed_since.get(key):
                    repeated_side_effects.append({**row, "first_result_digest": previous.get("result_digest")})
                else:
                    reverifications.append(row)
            else:
                repeat_reads.append(row)
        last_by_operation[key] = row
        changed_since[key] = False
    return {
        "duplicate_ids": duplicate_ids,
        "repeat_reads": repeat_reads,
        "repeated_side_effects": repeated_side_effects,
        "reverifications": reverifications,
        "replay_detected": bool(duplicate_ids or repeated_side_effects),
    }


def _build_matches(entry_build: Any, expected: dict[str, str]) -> bool:
    """True only when the evidence names the exact artifact under rollout."""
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
    termination = entry.get("termination") or {}
    is_memory = name == "memory"
    # Memory owns its own proof (restart + codename), so its artifact status is `entry.ok` — not the
    # empty artifact block, which used to make the verdict PASS while the artifact status said FAIL.
    artifact_ok = bool(entry.get("ok")) if is_memory else artifact.get("ok") is True
    artifact_fields = True if is_memory else all(
        artifact.get(field) is True for field in profile["artifacts"]
    )
    operations = entry.get("operations") or {}
    checks: dict[str, bool] = {
        "task_reached_expected_status": product_status == expected_status,
        "no_final_error": not final.get("last_error"),
        "task_id_present": True if is_memory else bool(entry.get("task_id")),
        "run_id_present": bool(entry.get("run_id")),
        "timestamps_sane": timestamps_sane(entry),
        "build_matches": _build_matches(entry.get("build"), build),
        "artifact_ok": artifact_ok,
        "artifact_fields": artifact_fields,
        "tool_actions_present": True if is_memory else bool(entry.get("tools")),
        "no_duplicate_ids": True
        if is_memory
        else not operations.get("duplicate_ids"),
        "tool_call_ids_unique": True
        if is_memory
        else bool(entry.get("tool_call_ids"))
        and len(set(entry.get("tool_call_ids") or []))
        == len(entry.get("tool_call_ids") or []),
        "no_repeated_side_effects": True
        if is_memory
        else not operations.get("repeated_side_effects"),
        "backend_matches": str((entry.get("backend") or {}).get("source_digest") or "")
        == str(build.get("source_digest") or "")
        and str((entry.get("backend") or {}).get("version") or "")
        == str(build.get("version") or "")
        and (
            not (entry.get("backend") or {}).get("backend_exe_sha256")
            or str((entry.get("backend") or {}).get("backend_exe_sha256"))
            == str(build.get("sidecar_sha256") or "")
        ),
        "not_stale": entry.get("stale") is not True,
        "no_replay": entry.get("replay_detected") is not True,
    }
    if not is_memory:
        # A task owned by the harness is not evidence the product completed anything — even if a
        # later status string says STOPPED rather than COMPLETED.
        checks["product_terminated_it"] = (
            termination.get("termination_source") == "PRODUCT"
        )
        checks["chat_scoped"] = bool(entry.get("chat_scoped")) and (
            not entry.get("chat_id")
            or str(entry.get("task_chat_id") or "") == str(entry.get("chat_id"))
        )
    tests = str(verification.get("tests") or "unknown")
    if profile["tests"] == "passed":
        checks["tests_passed"] = tests == "passed"
    elif profile["tests"] == "not_failed":
        checks["tests_not_failed"] = tests not in {"failed", "stale"}
    if profile["evidence"]:
        checks["evidence_ok"] = verification.get("evidence_ok") is True
    # A memory scenario proves itself through its own restart/codename result.
    if is_memory:
        checks["memory_ok"] = entry.get("ok") is True
    artifact_status = PASS if (artifact_ok and artifact_fields) else FAIL
    verification_status = (
        PASS
        if all(
            checks.get(key, True)
            for key in ("tests_passed", "tests_not_failed", "evidence_ok")
        )
        else FAIL
    )
    if not checks["task_id_present"]:
        # An artifact without a task is not evidence the product did anything.
        verdict = FAIL
    elif product_status != expected_status:
        verdict = PARTIAL if artifact_status == PASS else FAIL
    elif termination.get("termination_source") == "HARNESS":
        # Even a COMPLETED status cannot rescue a run the harness ended itself.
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
        "termination": termination,
        "operations": operations,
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


def level7_primary_checks(entry: dict) -> dict[str, bool]:
    """Recompute LEVEL 7 from the evidence's own primary fields.

    The driver writes eleven booleans; trusting them is the same mistake as trusting a stored
    `verdict`. Every value here is derived from a PID, a task id, a Pod id, a journal count or a
    test result that the run itself recorded.
    """
    final = entry.get("final") or {}
    before = entry.get("before_kill") or {}
    ledger = entry.get("ledger_before_kill") or {}
    after = entry.get("after_resume") or {}
    verification = entry.get("verification") or {}
    pod_before = str(entry.get("pod_before_kill") or "")
    pod_after = str(entry.get("pod_after_restart") or "")
    previous_ids = {str(item) for item in ledger.get("tool_call_ids") or []}
    new_ids = [str(item) for item in after.get("new_tool_call_ids") or []]
    return {
        "backend_process_killed": bool(int(entry.get("killed_pid") or 0))
        and entry.get("old_pid_gone") is True,
        "backend_really_restarted": bool(int(entry.get("new_pid") or 0))
        and entry.get("different_process") is True
        and entry.get("backend_back") is True,
        "same_task_id": entry.get("same_task") is True
        and bool(entry.get("task_id"))
        and (entry.get("after_restart_row") or {}).get("status") == final.get("status"),
        "same_pod_adopted": bool(pod_before) and pod_before == pod_after,
        "new_model_response_after_restart": int(after.get("model_responses") or 0) > 0,
        "new_tool_result_after_restart": int(after.get("tool_results") or 0) > 0,
        "new_tool_call_id_after_restart": bool(new_ids)
        and all(item and item not in previous_ids for item in new_ids),
        "tests_passed": str(verification.get("tests") or "") == "passed",
        "evidence_ok": verification.get("evidence_ok") is True,
        "exactly_one_completed": int(entry.get("completed_events") or 0) == 1,
        "task_completed": str(final.get("status") or "") == "COMPLETED",
        "live_mode": str(entry.get("mode") or "") == "live",
        "actions_before_kill": int(before.get("tool_calls_used") or 0) > 0,
    }


def evaluate_level7(entry: dict, build: dict[str, str]) -> dict:
    stored = dict(entry.get("checks") or {})
    checks = level7_primary_checks(entry)
    final = entry.get("final") or {}
    checks["build_matches"] = _build_matches(entry.get("build"), build)
    checks["backend_matches"] = str(
        (entry.get("backend") or {}).get("source_digest") or ""
    ) == str(build.get("source_digest") or "")
    checks["run_id_present"] = bool(entry.get("run_id"))
    checks["timestamps_sane"] = timestamps_sane(entry)
    checks["product_task_completed"] = str(final.get("status") or "") == "COMPLETED"
    # A stored `true` that the primary evidence contradicts is itself a defect worth surfacing.
    mismatches = {
        key: {"stored": stored.get(key), "recomputed": value}
        for key, value in checks.items()
        if key in stored and stored.get(key) is not value
    }
    ok = all(checks.values())
    return {
        "scenario": "level7",
        "product_task_status": str(final.get("status") or "UNKNOWN"),
        "scenario_verdict": PASS if ok else FAIL,
        "checks": checks,
        "stored_mismatches": mismatches,
    }
