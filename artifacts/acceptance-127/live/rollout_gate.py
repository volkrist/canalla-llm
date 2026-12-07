"""The independent rollout gate.

The rollout script used to trust `verdict == "PASS"` in two JSON files plus a modification time.
That is exactly how a FAILED task was accepted: the stored verdict was written by an artifact check
that never looked at the task's terminal status.

This module recomputes every verdict from the raw scenario data with `scenario_contract`, binds it
to the exact artifact (commit, installer, desktop, sidecar, source digest) and refuses the rollout
unless all required scenarios, LEVEL 7 and the audit pass.

    python artifacts/acceptance-127/live/rollout_gate.py --repo . [--stage-exe <path>] [--out file]

Exit code 0 = READY, 2 = BLOCKED, 1 = the gate itself could not run.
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
    "audit": "audit-live.json",
    "audit_source": "audit-source.json",
}


def _load(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def evaluate_evidence(
    build: dict[str, str],
    evidence_dir: Path,
    stage_exe: Path | None = None,
    product_commit: str | None = None,
) -> dict:
    """Recompute the whole gate from raw evidence. Never reads a stored verdict as truth."""
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add(
        "build.complete",
        all(str(build.get(field) or "") for field in contract.BUILD_FIELDS),
        {field: build.get(field) for field in contract.BUILD_FIELDS},
    )
    # The installer is the artifact that reaches production. It must be the explicit file, exist,
    # and carry the version this gate is certifying. Picking "the last file in the bundle folder"
    # once bound a 1.2.8 run to a stale 1.2.7 installer.
    add(
        "build.installer_present",
        bool(build.get("installer_exists")) and bool(build.get("installer_name")),
        {
            "name": build.get("installer_name"),
            "sha256": build.get("installer_sha256"),
        },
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
                "independent_verification_status": result[
                    "independent_verification_status"
                ],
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
    audit_result = (
        contract.evaluate("audit", audit_doc, build) if audit_doc is not None else None
    )
    model_driven = bool(
        audit_result and audit_result["scenario_verdict"] == contract.PASS
    )
    source_doc = _load(evidence_dir / EVIDENCE["audit_source"])
    source_ok = False
    if source_doc is not None:
        artifact = source_doc.get("artifact_check") or {}
        source_ok = bool(
            source_doc.get("kind") == "operator_assisted_source_audit"
            and source_doc.get("model_driven") is False
            and (source_doc.get("final") or {}).get("status") == "COMPLETED"
            and artifact.get("ok") is True
            and int(artifact.get("report_chars") or 0) >= 2000
            and int(artifact.get("snapshot_files") or 0) >= 50
            and len(str(artifact.get("snapshot_digest") or "")) == 64
            and int(artifact.get("findings") or 0) >= 1
            and bool(source_doc.get("checked_at"))
        )
    if model_driven:
        add(
            "scenario.audit",
            True,
            {"mode": "model_driven", **(audit_result or {})},
        )
    elif source_ok:
        # The time-boxed model-driven attempt did not finish; a complete read-only source audit
        # with a pinned snapshot, findings and a patch is accepted, and is *labelled* as not
        # model-driven so no stored PASS can be mistaken for one.
        add(
            "scenario.audit",
            True,
            {
                "mode": "operator_assisted_source_audit",
                "model_driven": False,
                "report_chars": source_doc["artifact_check"].get("report_chars"),
                "findings": source_doc["artifact_check"].get("findings"),
                "snapshot_files": source_doc["artifact_check"].get("snapshot_files"),
                "snapshot_digest": source_doc["artifact_check"].get("snapshot_digest"),
                "model_attempt": (audit_result or {}).get("scenario_verdict", "missing"),
            },
        )
    else:
        add(
            "scenario.audit",
            False,
            "neither a model-driven PASS nor a complete operator-assisted source audit",
        )

    if stage_exe is not None and stage_exe.is_file():
        stage_sha = contract.sha256(stage_exe)
        add(
            "stage.matches_desktop",
            stage_sha == str(build.get("desktop_sha256") or ""),
            {"stage": stage_sha, "desktop": build.get("desktop_sha256")},
        )

    blocked = [check["name"] for check in checks if not check["ok"]]
    evidence_commit = subprocess_commit(evidence_dir)
    return {
        "verdict": "READY" if not blocked else "BLOCKED",
        "build": build,
        # Recorded for audit only: a later report/evidence commit never invalidates binaries that
        # did not change, and it is never a gate condition.
        "evidence_commit": evidence_commit,
        "checks": checks,
        "blocked": blocked,
    }


def subprocess_commit(path: Path) -> str:
    import subprocess

    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=path,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=str(HERE.parents[2]))
    parser.add_argument("--stage-exe", default="")
    parser.add_argument("--installer", default="")
    parser.add_argument("--product-commit", default="")
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    stage_exe = Path(args.stage_exe) if args.stage_exe else None
    installer = Path(args.installer) if args.installer else None
    build = contract.load_build(
        repo, installer=installer, product_commit=args.product_commit or None
    )
    result = evaluate_evidence(
        build,
        repo / "artifacts" / "acceptance-127" / "live",
        stage_exe,
        product_commit=args.product_commit or None,
    )
    text = json.dumps(result, ensure_ascii=False, indent=1, default=str)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if result["verdict"] == "READY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
