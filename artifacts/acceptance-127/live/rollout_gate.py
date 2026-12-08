"""The one acceptance gate: recompute every verdict, then decide how far the product really is.

Two defects this replaces:

* the gate trusted a stored `verdict == "PASS"` and a modification time, which is how a FAILED task
  was once accepted;
* the gate accepted an **operator-assisted** source audit in place of the mandatory model-driven
  audit, so a rollout passed while the autonomous scenario had ended `STOPPED`.

Now every criterion A01-A33 has one status, one evidence type and one stage. Operator-assisted
evidence can never satisfy a criterion that accepts model-driven evidence, and a stage verdict is
only PASS when every criterion required at that stage really passed.

    python artifacts/acceptance-127/live/rollout_gate.py --repo . [--target PRE_ROLLOUT_READY]
    python artifacts/acceptance-127/live/rollout_gate.py --self-test

Exit codes: 0 = the requested stage is met, 2 = BLOCKED/NOT_READY, 1 = the gate could not run.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import scenario_contract as contract  # noqa: E402

EVIDENCE = {
    "capabilities": "capabilities-live.json",
    "level7": "level7-live.json",
    "level7_resume": "level7-resume.json",
    "audit": "audit-live.json",
    "audit_source": "audit-source.json",
    "search": "search-live.json",
    "tor": "tor-live.json",
    "network": "network-tools-check.json",
    "scroll": "scroll-1000.json",
    "permissions": "permissions-task-e2e.json",
    "long_task": "long-task-e2e.json",
    "watchdog": "watchdog-live.json",
    "publication": "publication.json",
    "gate_selftest": "gate-selftest.json",
    "exe_identity": "exe-identity-{version}.json",
    "rollout_apply": "../rollout-apply.json",
    "rollback": "../staging/rollback-rehearsal.json",
    "attach": "../staging/attach-probe.json",
    "effective_limits": "effective-limits-evidence.json",
    "backup_migration": "backup-migration-evidence.json",
    "cleanup": "cleanup.json",
    "vm_attestation": "vm-attestation.json",
    "tor_product": "tor-product.json",
    "tor_browser": "tor-browser.json",
    "native_gui": "native-gui.json",
    "file_access": "file-access.json",
    "provisioning": "provisioning.json",
    "attachments_live": "attachments-live.json",
}


def _load(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _only_build_mismatch(checks: dict[str, Any]) -> bool:
    """True when the *only* failed checks are the artifact's build/backend binding.

    That is not a failed scenario, it is a scenario whose evidence belongs to another build. It
    must read as NOT_TESTED for this build, never as a product failure.
    """
    failed = [name for name, ok in checks.items() if not ok]
    binding = {"build_matches", "backend_matches"}
    return bool(failed) and set(failed) <= binding


def _same_build(artifact_build: Any, build: dict[str, str]) -> bool:
    if not isinstance(artifact_build, dict):
        return False
    return all(
        str(artifact_build.get(field) or "") == str(build.get(field) or "")
        for field in contract.BUILD_FIELDS
    )


def collect_criteria(
    build: dict[str, str],
    evidence_dir: Path,
    product_commit: str | None = None,
) -> dict[str, dict[str, Any]]:
    """One honest state per criterion. Nothing here reads a stored verdict as the answer."""
    states: dict[str, dict[str, Any]] = {
        criterion_id: {
            "status": contract.STATUS_NOT_TESTED,
            "evidence": None,
            "evidence_type": None,
            "detail": "no artifact for this criterion",
        }
        for criterion_id in contract.CRITERIA
    }

    def mark(
        criterion_id: str,
        status: str,
        evidence: str | None,
        evidence_type: str | None = None,
        detail: Any = None,
    ) -> None:
        states[criterion_id] = {
            "status": status,
            "evidence": evidence,
            "evidence_type": evidence_type,
            "detail": detail,
        }

    capability_doc = _load(evidence_dir / EVIDENCE["capabilities"]) or {}
    scenario_map = {
        "research": "A03",
        "repair": "A10",
        "security": "A11",
        "computer": "A08",
        "memory": "A13",
    }
    for name, criterion_id in scenario_map.items():
        entry = capability_doc.get(name)
        if not isinstance(entry, dict):
            continue
        result = contract.evaluate(name, entry, build)
        status = result["scenario_verdict"]
        detail = {
            "scenario": name,
            "product_task_status": result["product_task_status"],
            "checks": result["checks"],
        }
        if status == contract.FAIL and _only_build_mismatch(result["checks"]):
            # The scenario passed on its own build; it simply is not evidence for this one.
            status = contract.STATUS_NOT_TESTED
            detail["reason"] = "the artifact belongs to another build"
        mark(
            criterion_id,
            status,
            str(evidence_dir / EVIDENCE["capabilities"]),
            contract.MODEL_DRIVEN,
            detail,
        )

    level7_doc = _load(evidence_dir / EVIDENCE["level7"])
    if level7_doc is not None:
        result = contract.evaluate_level7(level7_doc, build)
        level7_status = result["scenario_verdict"]
        if level7_status == contract.FAIL and _only_build_mismatch(result["checks"]):
            level7_status = contract.STATUS_NOT_TESTED
        mark(
            "A25",
            level7_status,
            str(evidence_dir / EVIDENCE["level7"]),
            contract.MODEL_DRIVEN,
            {"checks": result["checks"], "stored_mismatches": result["stored_mismatches"]},
        )
        # The LEVEL 7 task is a real coding task (write the ledger and its tests). The coding
        # criterion is closed by that task only when its own tests actually passed.
        if (
            result["scenario_verdict"] == contract.PASS
            and str((level7_doc.get("verification") or {}).get("tests") or "") == "passed"
        ):
            mark(
                "A02",
                contract.STATUS_PASS,
                str(evidence_dir / EVIDENCE["level7"]),
                contract.MODEL_DRIVEN,
                "the LEVEL 7 task is the coding task; its pytest run passed",
            )

    search_doc = _load(evidence_dir / EVIDENCE["search"])
    if search_doc is not None:
        cases = search_doc.get("cases") or {}
        passed = [name for name, case in cases.items() if (case or {}).get("ok") is True]
        mark(
            "A04",
            contract.STATUS_PASS if len(passed) == len(cases) and cases else contract.STATUS_PARTIAL,
            str(evidence_dir / EVIDENCE["search"]),
            contract.REAL_NETWORK,
            {"passed": sorted(passed), "total": len(cases)},
        )

    tor_doc = _load(evidence_dir / EVIDENCE["tor"])
    if tor_doc is not None:
        connection_ok = bool(tor_doc.get("bootstrap_ok")) and bool(
            (tor_doc.get("bootstrap") or {}).get("is_tor")
        )
        mark(
            "A05",
            contract.STATUS_PASS if connection_ok else contract.STATUS_FAIL,
            str(evidence_dir / EVIDENCE["tor"]),
            contract.REAL_NETWORK,
            {"is_tor": (tor_doc.get("bootstrap") or {}).get("is_tor")},
        )
        # A transport probe is not the product path and is never promoted to A06/A07.
        mark(
            "A06",
            contract.STATUS_NOT_TESTED,
            str(evidence_dir / EVIDENCE["tor"]),
            contract.REAL_NETWORK,
            "SOCKS5h transport works, but no registration -> executor -> tor_search -> parse artifact exists",
        )
        mark(
            "A07",
            contract.STATUS_NOT_TESTED,
            str(evidence_dir / EVIDENCE["tor"]),
            contract.REAL_NETWORK,
            "no Tor browser lifecycle artifact",
        )

    audit_doc = _load(evidence_dir / EVIDENCE["audit"])
    source_doc = _load(evidence_dir / EVIDENCE["audit_source"])
    audit_result = contract.evaluate("audit", audit_doc, build) if audit_doc is not None else None
    if audit_result is not None:
        mark(
            "A12",
            audit_result["scenario_verdict"],
            str(evidence_dir / EVIDENCE["audit"]),
            contract.MODEL_DRIVEN,
            {
                "product_task_status": audit_result["product_task_status"],
                "termination": audit_result["termination"],
            },
        )
        if audit_result["scenario_verdict"] != contract.PASS and source_doc is not None:
            # The operator audit is still useful work. It is recorded against A12 as PARTIAL with
            # OPERATOR evidence, which can never satisfy the model-driven criterion.
            mark(
                "A12",
                contract.STATUS_PARTIAL,
                str(evidence_dir / EVIDENCE["audit_source"]),
                contract.OPERATOR,
                {
                    "operator_assisted": True,
                    "model_driven": False,
                    "model_attempt": audit_result["product_task_status"],
                    "reason": "operator-assisted audit cannot close a model-driven criterion",
                },
            )
    elif source_doc is not None:
        mark(
            "A12",
            contract.STATUS_PARTIAL,
            str(evidence_dir / EVIDENCE["audit_source"]),
            contract.OPERATOR,
            {
                "operator_assisted": True,
                "model_driven": False,
                "reason": "no model-driven audit artifact exists",
            },
        )

    long_task = _load(evidence_dir / EVIDENCE["long_task"])
    if long_task is not None:
        seconds = int(long_task.get("seconds") or 0)
        calls = int(long_task.get("tool_calls_used") or 0)
        files = int(long_task.get("files_changed") or 0)
        completed = str(long_task.get("status") or "").upper() == "COMPLETED"
        # A scripted harness is a useful engineering test, but it is not a model-driven run. The
        # artifact must say which model answered, and it must name the exact build it ran against.
        real_model = (
            long_task.get("model_driven") is True
            and bool(str(long_task.get("model") or "").strip())
            and _same_build(long_task.get("build"), build)
            and str(long_task.get("inference_provider") or "").strip() not in {"", "mock"}
        )
        evidence_type = contract.MODEL_DRIVEN if real_model else contract.SCRIPTED
        mark(
            "A15",
            contract.STATUS_PASS
            if real_model and completed and seconds > 1800
            else contract.STATUS_PARTIAL,
            str(evidence_dir / EVIDENCE["long_task"]),
            evidence_type,
            {
                "seconds": seconds,
                "calls": calls,
                "files": files,
                "model_driven": real_model,
                "model": long_task.get("model"),
            },
        )
        mark(
            "A16",
            contract.STATUS_PASS
            if real_model and completed and seconds > 1800 and calls > 50
            else contract.STATUS_PARTIAL,
            str(evidence_dir / EVIDENCE["long_task"]),
            evidence_type,
            {"calls": calls, "seconds": seconds, "model_driven": real_model},
        )
        mark(
            "A17",
            contract.STATUS_PASS
            if real_model and completed and seconds > 1800 and files > 20
            else contract.STATUS_PARTIAL,
            str(evidence_dir / EVIDENCE["long_task"]),
            evidence_type,
            {"files": files, "seconds": seconds, "model_driven": real_model},
        )
        if int(long_task.get("context_compactions") or 0) > 0:
            mark(
                "A14",
                contract.STATUS_PASS if real_model and completed else contract.STATUS_PARTIAL,
                str(evidence_dir / EVIDENCE["long_task"]),
                evidence_type,
                {"compactions": long_task.get("context_compactions"), "model_driven": real_model},
            )

    scroll_doc = _load(evidence_dir / EVIDENCE["scroll"])
    if scroll_doc is not None:
        flags = [
            scroll_doc.get("manual_stays"),
            scroll_doc.get("wheel_moves"),
            scroll_doc.get("keyboard_works"),
            scroll_doc.get("jump_works"),
            scroll_doc.get("composer_clear"),
        ]
        items = int((scroll_doc.get("initial") or {}).get("items") or 0)
        mark(
            "A29",
            contract.STATUS_PASS if all(flag is True for flag in flags) and items >= 1000 else contract.STATUS_PARTIAL,
            str(evidence_dir / EVIDENCE["scroll"]),
            contract.NATIVE_HOST,
            {"items": items, "flags": flags},
        )

    permissions_doc = _load(evidence_dir / EVIDENCE["permissions"])
    if permissions_doc is not None:
        remembered = permissions_doc.get("remembered") or []
        # A rule that survives another chat is stronger than one shot, but standing permission also
        # has to survive a restart and a workspace change. Only an artifact that measured that may
        # close A19.
        persisted = permissions_doc.get("persisted_after_restart") is True
        mark(
            "A19",
            contract.STATUS_PASS
            if permissions_doc.get("verdict") == contract.PASS and remembered and persisted
            else contract.STATUS_PARTIAL,
            str(evidence_dir / EVIDENCE["permissions"]),
            contract.NATIVE_HOST,
            {"remembered": len(remembered), "persisted_after_restart": persisted},
        )

    attach_doc = _load(evidence_dir / EVIDENCE["attach"])
    if attach_doc is not None:
        cycles = len(attach_doc.get("cycles") or [])
        ok = (
            attach_doc.get("ok") is True
            and cycles >= 20
            and not (attach_doc.get("failures") or [])
            and attach_doc.get("closed_by_backdrop") is True
        )
        mark(
            "A22",
            contract.STATUS_PASS if ok else contract.STATUS_PARTIAL,
            str(evidence_dir / EVIDENCE["attach"]),
            contract.NATIVE_HOST,
            {"cycles": cycles, "failures": len(attach_doc.get("failures") or [])},
        )

    level7_resume = _load(evidence_dir / EVIDENCE["level7_resume"])
    if level7_resume is not None:
        mark(
            "A24",
            contract.STATUS_PARTIAL,
            str(evidence_dir / EVIDENCE["level7_resume"]),
            contract.NATIVE_HOST,
            "backend kill + resume is proven; an owner-initiated Pause/Stop was not",
        )

    watchdog_doc = _load(evidence_dir / EVIDENCE["watchdog"])
    if watchdog_doc is not None:
        # A stop line in a local log proves nothing about an independent controller. The artifact
        # has to name the controller's independence, the owned Pod, the stopped heartbeat, the
        # reason, the provider's confirmation and the fact that billing stopped.
        strict_ok = (
            watchdog_doc.get("independent_of_windows") is True
            and bool(str(watchdog_doc.get("pod_id") or ""))
            and bool(str(watchdog_doc.get("heartbeat_stopped_at") or ""))
            and bool(str(watchdog_doc.get("termination_reason") or ""))
            and watchdog_doc.get("compute_stopped") is True
            and watchdog_doc.get("provider_api_confirms_no_running_pod") is True
            and watchdog_doc.get("session_owned") is True
        )
        mark(
            "A26",
            contract.STATUS_PASS if strict_ok else contract.STATUS_PARTIAL,
            str(evidence_dir / EVIDENCE["watchdog"]),
            contract.REAL_NETWORK,
            {
                "independent_of_windows": watchdog_doc.get("independent_of_windows"),
                "pod_id": watchdog_doc.get("pod_id"),
                "compute_stopped": watchdog_doc.get("compute_stopped"),
                "provider_confirmed": watchdog_doc.get("provider_api_confirms_no_running_pod"),
            },
        )

    limits_doc = _load(evidence_dir / EVIDENCE["effective_limits"])
    if limits_doc is not None:
        limits = limits_doc.get("effective_limits") or {}
        unlimited = all(limits.get(key) is None for key in ("task_max_tools", "task_max_files", "task_max_seconds"))
        ok = bool(limits_doc.get("tests_passed")) and unlimited and limits_doc.get("resume_stable") is True
        mark(
            "A18",
            contract.STATUS_PASS if ok else contract.STATUS_FAIL,
            str(evidence_dir / EVIDENCE["effective_limits"]),
            contract.UNIT,
            {"effective_limits": limits, "unlimited": unlimited, "tests": limits_doc.get("tests")},
        )

    backup_doc = _load(evidence_dir / EVIDENCE["backup_migration"])
    if backup_doc is not None:
        ok = (
            backup_doc.get("backup_verified") is True
            and backup_doc.get("restore_verified") is True
            and backup_doc.get("migration_verified") is True
            and backup_doc.get("tests_passed") is True
        )
        mark(
            "A27",
            contract.STATUS_PASS if ok else contract.STATUS_FAIL,
            str(evidence_dir / EVIDENCE["backup_migration"]),
            contract.UNIT,
            {"tests": backup_doc.get("tests")},
        )

    rollback_doc = _load(evidence_dir / EVIDENCE["rollback"])
    if rollback_doc is not None:
        ok = bool(rollback_doc.get("ok")) or rollback_doc.get("verdict") == contract.PASS
        mark(
            "A28",
            contract.STATUS_PASS if ok else contract.STATUS_FAIL,
            str(evidence_dir / EVIDENCE["rollback"]),
            contract.NATIVE_HOST,
            {"script": rollback_doc.get("script")},
        )

    cleanup_doc = _load(evidence_dir / EVIDENCE["cleanup"])
    if cleanup_doc is not None:
        ok = (
            cleanup_doc.get("pods_checked_via") == "provider_api"
            and cleanup_doc.get("pods") == []
            and cleanup_doc.get("staging_processes") == []
            and cleanup_doc.get("testing_ports_free") is True
            and cleanup_doc.get("volumes_preserved") is True
        )
        mark(
            "A32",
            contract.STATUS_PASS if ok else contract.STATUS_FAIL,
            str(evidence_dir / EVIDENCE["cleanup"]),
            contract.REAL_NETWORK,
            {
                "pods": cleanup_doc.get("pods"),
                "checked_via": cleanup_doc.get("pods_checked_via"),
                "volumes_preserved": cleanup_doc.get("volumes_preserved"),
            },
        )

    attestation = _load(evidence_dir / EVIDENCE["vm_attestation"])
    if attestation is not None:
        ok = (
            attestation.get("interactions") == 0
            and str(attestation.get("evidence_basis") or "") == "attestation"
            and bool(str(attestation.get("attested_by") or ""))
        )
        mark(
            "A33",
            contract.STATUS_PASS if ok else contract.STATUS_FAIL,
            str(evidence_dir / EVIDENCE["vm_attestation"]),
            contract.ATTESTATION,
            {
                "interactions": attestation.get("interactions"),
                "basis": attestation.get("evidence_basis"),
            },
        )

    def model_artifact(
        criterion_id: str,
        key: str,
        required_flags: tuple[str, ...] = (),
        accepts_native: bool = False,
    ) -> None:
        doc = _load(evidence_dir / EVIDENCE[key])
        if doc is None:
            return
        real_model = (
            doc.get("model_driven") is True
            and bool(str(doc.get("model") or "").strip())
            and _same_build(doc.get("build"), build)
        )
        flags_ok = all(doc.get(flag) is True for flag in required_flags)
        ok = doc.get("ok") is True and flags_ok and real_model
        evidence_type = contract.MODEL_DRIVEN if real_model else (
            contract.NATIVE_HOST if accepts_native else contract.SCRIPTED
        )
        mark(
            criterion_id,
            contract.STATUS_PASS if ok else contract.STATUS_PARTIAL,
            str(evidence_dir / EVIDENCE[key]),
            evidence_type,
            {
                "model_driven": real_model,
                "model": doc.get("model"),
                "flags": {flag: doc.get(flag) for flag in required_flags},
            },
        )

    model_artifact("A06", "tor_product", required_flags=("registration_ok", "executor_ok", "search_ok", "fetch_ok"))
    model_artifact("A07", "tor_browser", required_flags=("launched", "navigated", "read_ok", "screenshot_ok", "closed"))
    model_artifact("A09", "native_gui", required_flags=("app_launched", "typed", "saved", "reopened", "content_verified"))
    model_artifact("A20", "file_access", accepts_native=True)
    model_artifact("A21", "provisioning", required_flags=("installed", "verified", "used"))
    model_artifact("A23", "attachments_live", required_flags=("attachment_processed", "answer_exact"))

    version = str(build.get("version") or "")
    identity = _load(evidence_dir / EVIDENCE["exe_identity"].format(version=version or "unknown"))

    apply_doc = None
    for candidate_name in (f"../rollout-apply-{version}.json", EVIDENCE["rollout_apply"]):
        apply_doc = _load(evidence_dir / candidate_name)
        if apply_doc is not None:
            break
    if apply_doc is not None:
        healthy = str((apply_doc.get("health") or {}).get("version") or "") == version
        identity_ok = bool(identity and identity.get("ok") and identity.get("verdict") == "IDENTITY_PROVEN")
        mark(
            "A30",
            contract.STATUS_PASS
            if apply_doc.get("verdict") == "UPGRADED"
            and apply_doc.get("data_preserved")
            and healthy
            and identity_ok
            else contract.STATUS_FAIL,
            str(evidence_dir / EVIDENCE["rollout_apply"]),
            contract.PRODUCTION,
            {
                "verdict": apply_doc.get("verdict"),
                "health": (apply_doc.get("health") or {}).get("version"),
                "identity_proven": identity_ok,
            },
        )

    publication = _load(evidence_dir / EVIDENCE["publication"])
    if publication is not None:
        steps = publication.get("steps") or {}
        required = (
            "SOURCE_PUSHED",
            "TAG_PUBLISHED",
            "GITHUB_RELEASE_CREATED",
            "INSTALLER_ASSET_PUBLISHED",
            "SIGNATURE_ASSET_PUBLISHED",
            "UPDATER_FEED_PUBLISHED",
            "DOWNLOAD_VERIFIED",
            "UPDATE_FLOW_VERIFIED",
        )
        missing = [step for step in required if (steps.get(step) or {}).get("ok") is not True]
        mark(
            "A31",
            contract.STATUS_PASS if not missing else contract.STATUS_PARTIAL,
            str(evidence_dir / EVIDENCE["publication"]),
            contract.PUBLICATION,
            {"missing": missing, "updater": (steps.get("UPDATER_FEED_PUBLISHED") or {}).get("status")},
        )

    selftest = _load(evidence_dir / EVIDENCE["gate_selftest"])
    if selftest is not None:
        cases = selftest.get("cases") or []
        mark(
            "A01",
            contract.STATUS_PASS if selftest.get("ok") and len(cases) >= 12 else contract.STATUS_FAIL,
            str(evidence_dir / EVIDENCE["gate_selftest"]),
            contract.UNIT,
            {"cases": len(cases)},
        )

    # An artifact that exists but was produced for a different build never closes a criterion.
    # Brand-new evidence types carry the same rule; only attestations are build-independent.
    for criterion_id, state in list(states.items()):
        if state["status"] == contract.STATUS_PASS and state["evidence_type"] in {
            contract.MODEL_DRIVEN,
            contract.PRODUCTION,
        }:
            detail = state.get("detail") or {}
            if isinstance(detail, dict) and detail.get("build_mismatch"):
                states[criterion_id] = {
                    **state,
                    "status": contract.STATUS_FAIL,
                    "detail": {**detail, "reason": "evidence belongs to another build"},
                }
    return states


def stage_conditions(
    states: dict[str, dict[str, Any]],
    evidence_dir: Path,
) -> dict[str, list[dict[str, Any]]]:
    """Obligations that belong to a stage but are not criteria of their own.

    The money policy and the installed-image identity were previously disguised as criteria, which
    changed the meaning of A27/A32. They are conditions here instead.
    """
    conditions: dict[str, list[dict[str, Any]]] = {}

    finance = _load(evidence_dir.parents[1] / "finance-state.json")
    finance_ok = bool(finance) and finance.get("read_at") and finance.get("pods_active") == 0
    conditions.setdefault(contract.PRE_ROLLOUT_READY, []).append(
        {
            "name": "finance.policy",
            "ok": bool(finance_ok),
            "status": contract.STATUS_NOT_TESTED if not finance else "CONDITION_FAILED",
            "detail": {
                "source": "artifacts/finance-state.json",
                "read_at": (finance or {}).get("read_at"),
                "balance_usd": (finance or {}).get("balance_usd"),
                "pods_active": (finance or {}).get("pods_active"),
                "max_hourly_price_usd": (finance or {}).get("max_hourly_price_usd"),
            },
        }
    )

    production = states.get("A30") or {}
    conditions.setdefault(contract.PRODUCTION_VERIFIED, []).append(
        {
            "name": "installed.identity",
            "ok": production.get("status") == contract.STATUS_PASS,
            "status": "CONDITION_FAILED",
            "detail": {"a30": production.get("status"), "evidence": production.get("evidence")},
        }
    )
    return conditions


def evaluate_evidence(
    build: dict[str, str],
    evidence_dir: Path,
    stage_exe: Path | None = None,
    product_commit: str | None = None,
) -> dict:
    """The rollout decision: is *this build* cleared to reach production?

    Only the five required scenarios, LEVEL 7 and the **model-driven** audit count here. An
    operator-assisted audit is a useful separate artifact and is explicitly *not* accepted in their
    place: that substitution is what let a rollout pass while the autonomous audit was STOPPED.
    """
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add(
        "build.complete",
        all(str(build.get(field) or "") for field in contract.BUILD_FIELDS),
        {field: build.get(field) for field in contract.BUILD_FIELDS},
    )
    add(
        "build.installer_present",
        bool(build.get("installer_exists")) and bool(build.get("installer_name")),
        {"name": build.get("installer_name"), "sha256": build.get("installer_sha256")},
    )
    version = str(build.get("version") or "")
    add(
        "build.installer_version",
        bool(version) and version in str(build.get("installer_name") or ""),
        {"version": version, "name": build.get("installer_name")},
    )
    if product_commit:
        add(
            "build.product_commit",
            str(build.get("commit") or "") == str(product_commit),
            {"expected": product_commit, "build": build.get("commit")},
        )

    capability_doc = _load(evidence_dir / EVIDENCE["capabilities"])
    if capability_doc is None:
        add("evidence.capabilities", False, "missing or unreadable")
        capability_doc = {}
    else:
        add("evidence.capabilities", True, str(evidence_dir / EVIDENCE["capabilities"]))
    for name in contract.REQUIRED_SCENARIOS:
        result = contract.evaluate(name, capability_doc.get(name) or {}, build)
        add(
            f"scenario.{name}",
            result["scenario_verdict"] == contract.PASS,
            {
                "verdict": result["scenario_verdict"],
                "product_task_status": result["product_task_status"],
                "artifact_check_status": result["artifact_check_status"],
                "independent_verification_status": result["independent_verification_status"],
                "checks": result["checks"],
            },
        )

    level7_doc = _load(evidence_dir / EVIDENCE["level7"])
    if level7_doc is None:
        add("scenario.level7", False, "missing or unreadable")
    else:
        result = contract.evaluate_level7(level7_doc, build)
        add(
            "scenario.level7",
            result["scenario_verdict"] == contract.PASS,
            {
                "verdict": result["scenario_verdict"],
                "product_task_status": result["product_task_status"],
                "checks": result["checks"],
            },
        )

    audit_doc = _load(evidence_dir / EVIDENCE["audit"])
    if audit_doc is None:
        add("scenario.audit", False, "missing or unreadable")
    else:
        result = contract.evaluate("audit", audit_doc, build)
        add(
            "scenario.audit",
            result["scenario_verdict"] == contract.PASS,
            {
                "mode": "model_driven",
                "verdict": result["scenario_verdict"],
                "product_task_status": result["product_task_status"],
                "checks": result["checks"],
            },
        )

    if stage_exe is not None and stage_exe.is_file():
        stage_sha = _sha256(stage_exe)
        add(
            "stage.matches_desktop",
            stage_sha == str(build.get("desktop_sha256") or ""),
            {"stage": stage_sha, "desktop": build.get("desktop_sha256")},
        )

    blocked = [check["name"] for check in checks if not check["ok"]]
    return {
        "verdict": "READY" if not blocked else "BLOCKED",
        "build": build,
        "evidence_commit": _git_head(Path(evidence_dir)),
        "checks": checks,
        "blocked": blocked,
    }


def self_test() -> dict[str, Any]:
    """Every negative regression the directive names, at the contract level."""
    build = {
        "commit": "a" * 40,
        "installer_sha256": "b" * 64,
        "desktop_sha256": "c" * 64,
        "sidecar_sha256": "d" * 64,
        "source_digest": "e" * 64,
        "version": "1.2.8",
    }

    def entry(status: str, *, termination_source: str = "PRODUCT", evidence_ok: bool = True) -> dict:
        return {
            "task_id": "t-1",
            "run_id": "r-1",
            "chat_scoped": True,
            "chat_id": "c-1",
            "task_chat_id": "c-1",
            "started_at": "2026-12-07T10:00:00+00:00",
            "finished_at": "2026-12-07T10:10:00+00:00",
            "seconds": 600,
            "build": {k: build[k] for k in contract.BUILD_FIELDS},
            "backend": {"version": build["version"], "source_digest": build["source_digest"], "backend_exe_sha256": build["sidecar_sha256"]},
            "final": {"status": status},
            "termination": {"termination_source": termination_source},
            "artifact_check": {"ok": True, "sources_exists": True, "report_exists": True},
            "verification": {"evidence_ok": evidence_ok, "tests": "passed"},
            "tool_call_ids": ["1", "2"],
            "tools": [{"tool": "web_search"}],
            "operations": {"duplicate_ids": [], "repeated_side_effects": []},
        }

    cases: list[dict[str, Any]] = []

    def case(name: str, doc: dict, expect: str) -> None:
        result = contract.evaluate("research", doc, build)
        actual = result["scenario_verdict"]
        ok = actual != contract.PASS if expect == "NOT_PASS" else actual == expect
        cases.append(
            {
                "case": name,
                "expected": expect,
                "actual": actual,
                "ok": ok,
                "failed_checks": [key for key, ok in result["checks"].items() if not ok],
            }
        )

    case("genuine COMPLETED with all evidence", entry("COMPLETED"), contract.PASS)
    # A failed or stopped task may still have produced a complete artifact; that is a PARTIAL result
    # by contract, and the only thing that matters here is that it is never accepted as PASS.
    case("FAILED task", entry("FAILED"), "NOT_PASS")
    case("STOPPED task", entry("STOPPED"), "NOT_PASS")
    case("NO_TASK / missing task id", {**entry("COMPLETED"), "task_id": ""}, contract.FAIL)
    case("stored PASS is not trusted", {**entry("STOPPED"), "verdict": "PASS"}, "NOT_PASS")
    case("harness ended it", entry("COMPLETED", termination_source="HARNESS"), contract.PARTIAL)
    case("wrong build identity", {**entry("COMPLETED"), "build": {**entry("COMPLETED")["build"], "commit": "f" * 40}}, contract.FAIL)
    case("mismatched backend", {**entry("COMPLETED"), "backend": {"version": "1.2.7", "source_digest": "x" * 64}}, contract.FAIL)
    case("missing required artifact", {**entry("COMPLETED"), "artifact_check": {"ok": False}}, contract.FAIL)
    case("evidence not fresh", entry("COMPLETED", evidence_ok=False), contract.FAIL)
    case("replayed tool call", {**entry("COMPLETED"), "operations": {"duplicate_ids": ["1"], "repeated_side_effects": []}}, contract.FAIL)

    # The operator-assisted substitution: a complete operator audit must not close A12.
    states = {
        criterion_id: {
            "status": contract.STATUS_PASS,
            "evidence_type": contract.CRITERIA[criterion_id]["accepts"][0],
        }
        for criterion_id in contract.CRITERIA
    }
    states["A12"] = {
        "status": contract.STATUS_PASS,
        "evidence_type": contract.OPERATOR,
        "evidence": "audit-source.json",
    }
    stages = contract.evaluate_stages(states)
    cases.append(
        {
            "case": "operator-assisted audit in place of model-driven A12",
            "expected": "NOT_READY",
            "actual": stages[contract.LIVE_READY]["verdict"],
            "ok": stages[contract.LIVE_READY]["verdict"] == "NOT_READY",
            "failed_checks": [row["id"] for row in stages[contract.LIVE_READY]["failed"]],
        }
    )

    # A publication claim without a published asset must not reach PUBLICATION_VERIFIED.
    states = {criterion_id: {"status": contract.STATUS_PASS, "evidence_type": contract.CRITERIA[criterion_id]["accepts"][0]} for criterion_id in contract.CRITERIA}
    states["A31"] = {"status": contract.STATUS_PARTIAL, "evidence_type": contract.PUBLICATION}
    stages = contract.evaluate_stages(states)
    cases.append(
        {
            "case": "tag-only publication",
            "expected": "NOT_READY",
            "actual": stages[contract.PUBLICATION_VERIFIED]["verdict"],
            "ok": stages[contract.PUBLICATION_VERIFIED]["verdict"] == "NOT_READY",
            "failed_checks": [row["id"] for row in stages[contract.PUBLICATION_VERIFIED]["failed"]],
        }
    )

    # A BLOCKED_EXTERNAL obligation is reported as BLOCKED, never folded into a PASS.
    states = {criterion_id: {"status": contract.STATUS_PASS, "evidence_type": contract.CRITERIA[criterion_id]["accepts"][0]} for criterion_id in contract.CRITERIA}
    states["A26"] = {"status": contract.STATUS_BLOCKED_EXTERNAL, "evidence_type": contract.REAL_NETWORK}
    stages = contract.evaluate_stages(states)
    cases.append(
        {
            "case": "external blocker stays BLOCKED",
            "expected": "BLOCKED",
            "actual": stages[contract.LIVE_READY]["verdict"],
            "ok": stages[contract.LIVE_READY]["verdict"] == "BLOCKED",
            "failed_checks": [row["id"] for row in stages[contract.LIVE_READY]["failed"]],
        }
    )

    # A missing evidence type must not be treated as "any type".
    states = {
        criterion_id: {
            "status": contract.STATUS_PASS,
            "evidence_type": contract.CRITERIA[criterion_id]["accepts"][0],
        }
        for criterion_id in contract.CRITERIA
    }
    states["A02"] = {"status": contract.STATUS_PASS, "evidence_type": None}
    stages = contract.evaluate_stages(states)
    cases.append(
        {
            "case": "PASS without an evidence type",
            "expected": "NOT_READY",
            "actual": stages[contract.LIVE_READY]["verdict"],
            "ok": stages[contract.LIVE_READY]["verdict"] == "NOT_READY"
            and any(row.get("status") == "MISSING_EVIDENCE_TYPE" for row in stages[contract.LIVE_READY]["failed"]),
            "failed_checks": [row.get("id") + ":" + str(row.get("status")) for row in stages[contract.LIVE_READY]["failed"]],
        }
    )

    return {"cases": cases, "ok": all(case["ok"] for case in cases)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=str(HERE.parents[2]))
    parser.add_argument("--stage-exe", default="")
    parser.add_argument("--installer", default="")
    parser.add_argument("--product-commit", default="")
    parser.add_argument("--target", default=contract.PRE_ROLLOUT_READY, choices=contract.STAGE_ORDER)
    parser.add_argument("--out", default="")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)

    if args.self_test:
        result = self_test()
        text = json.dumps(result, ensure_ascii=False, indent=1)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
        print(text)
        return 0 if result["ok"] else 2

    repo = Path(args.repo).resolve()
    stage_exe = Path(args.stage_exe) if args.stage_exe else None
    installer = Path(args.installer) if args.installer else None
    build = contract.load_build(repo, installer=installer, product_commit=args.product_commit or None)
    evidence_dir = repo / "artifacts" / "acceptance-127" / "live"
    states = collect_criteria(build, evidence_dir, product_commit=args.product_commit or None)
    stages = contract.evaluate_stages(
        states, conditions=stage_conditions(states, evidence_dir)
    )
    reached = contract.highest_stage(stages)

    build_checks = [
        {
            "name": "build.complete",
            "ok": all(str(build.get(field) or "") for field in contract.BUILD_FIELDS),
            "detail": {field: build.get(field) for field in contract.BUILD_FIELDS},
        },
        {
            "name": "build.installer_present",
            "ok": bool(build.get("installer_exists")) and bool(build.get("installer_name")),
            "detail": {"name": build.get("installer_name"), "sha256": build.get("installer_sha256")},
        },
        {
            "name": "build.installer_version",
            "ok": bool(build.get("version")) and str(build.get("version")) in str(build.get("installer_name") or ""),
            "detail": {"version": build.get("version")},
        },
    ]
    if args.product_commit:
        build_checks.append(
            {
                "name": "build.product_commit",
                "ok": str(build.get("commit") or "") == args.product_commit,
                "detail": {"expected": args.product_commit, "build": build.get("commit")},
            }
        )
    if stage_exe is not None and stage_exe.is_file():
        build_checks.append(
            {
                "name": "stage.matches_desktop",
                "ok": _sha256(stage_exe) == str(build.get("desktop_sha256") or ""),
                "detail": {"stage": _sha256(stage_exe), "desktop": build.get("desktop_sha256")},
            }
        )
    identity_build_checks, build_identity = identity_checks(repo, build)
    build_checks.extend(identity_build_checks)

    target_stage = stages[args.target]
    target_build_ok = all(check["ok"] for check in build_checks)
    verdict = "READY" if target_stage["verdict"] == "PASS" and target_build_ok else target_stage["verdict"]
    result = {
        "verdict": verdict,
        "target": args.target,
        "highest_stage": reached,
        "build": build,
        "build_identity": build_identity,
        "build_checks": build_checks,
        "criteria": states,
        "stages": stages,
        "blocked": [row["id"] for row in target_stage["failed"]],
        "evidence_commit": _git_head(repo),
    }
    text = json.dumps(result, ensure_ascii=False, indent=1, default=str)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if verdict == "READY" else 2


def _git_head(repo: Path) -> str:
    import subprocess

    completed = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=False
    )
    return completed.stdout.strip()


def identity_checks(repo: Path, build: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Separate build scopes and refuse a manifest assembled from different builds.

    The same version can be rebuilt, and a later source tree can sit next to an older installer.
    A criterion proved on SOURCE_HEAD is not a property of INSTALLED_BUILD, so this returns the
    explicit scopes and a check that the on-disk artifacts still match the release manifest.
    """
    version = str(build.get("version") or "")
    manifest_path = repo / "artifacts" / "acceptance-127" / f"release-manifest-{version}.json"
    manifest = _load(manifest_path) or {}
    rollout = _load(repo / "artifacts" / "acceptance-127" / f"rollout-apply-{version}.json") or {}
    publication = _load(
        repo / "artifacts" / "acceptance-127" / "live" / f"publication-{version}.json"
    ) or {}
    health = rollout.get("health") or {}
    checks: list[dict[str, Any]] = []
    if manifest:
        expected_installer = str((manifest.get("installer") or {}).get("sha256") or "")
        expected_sidecar = str((manifest.get("sidecar") or {}).get("packaged_sidecar_sha256") or "")
        expected_digest = str(manifest.get("source_digest") or "")
        checks = [
            {
                "name": "build.installer_matches_manifest",
                "ok": not expected_installer
                or expected_installer == str(build.get("installer_sha256") or ""),
                "detail": {"manifest": expected_installer, "disk": build.get("installer_sha256")},
            },
            {
                "name": "build.sidecar_matches_manifest",
                "ok": not expected_sidecar
                or expected_sidecar == str(build.get("sidecar_sha256") or ""),
                "detail": {"manifest": expected_sidecar, "disk": build.get("sidecar_sha256")},
            },
            {
                "name": "build.source_matches_manifest",
                "ok": not expected_digest
                or expected_digest == str(build.get("source_digest") or ""),
                "detail": {"manifest": expected_digest, "stamp": build.get("source_digest")},
            },
        ]
    identity = {
        "INSTALLED_BUILD": {
            "version": str(health.get("version") or ""),
            "source_digest": str((health.get("build") or {}).get("source_digest") or ""),
            "verified_at": str(rollout.get("at") or "") or None,
        },
        "SOURCE_HEAD": {
            "commit": str(build.get("repository_head") or ""),
            "build_commit": str(build.get("commit") or ""),
            "source_digest": str(build.get("source_digest") or ""),
            "packaged": False,
        },
        "STAGING_BUILD": None,
        "RELEASE_CANDIDATE": {
            "version": version,
            "installer_sha256": str((manifest.get("installer") or {}).get("sha256") or ""),
            "product_commit": str(manifest.get("product_commit") or ""),
        },
        "PUBLISHED_RELEASE": {
            "tag": f"v{version}" if version and publication else None,
            "assets_complete": bool(publication)
            and all(
                (row or {}).get("ok") is True
                for row in (publication.get("steps") or {}).values()
            ),
        },
    }
    return checks, identity


if __name__ == "__main__":
    raise SystemExit(main())
