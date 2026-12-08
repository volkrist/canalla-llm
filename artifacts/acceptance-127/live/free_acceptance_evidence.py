"""Free acceptance evidence: the checks that do not need a GPU or a model.

Every value here is produced by running something on this host or by reading the provider API:

* A18 effective limits — the real `ToolPreferences` defaults and the real effective-limits tests;
* A27 backup/migration — the real backup, restore and migration suites;
* A32 cleanup — the provider's own Pod list, staging processes and staging ports, volumes kept;
* A33 VM attestation — an explicit attestation, because the directive forbids even querying VMs.

    apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/free_acceptance_evidence.py
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BACKEND = REPO / "apps" / "backend"
PY = BACKEND / ".venv" / "Scripts" / "python.exe"
sys.path.insert(0, str(REPO / "scripts"))
from runpod_api_tools import call, key_or_exit  # noqa: E402


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_tests(modules: list[str]) -> dict:
    completed = subprocess.run(
        [str(PY), "-m", "pytest", "-q", "--tb=no", *modules],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
        check=False,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    tail = [line for line in completed.stdout.strip().splitlines() if line.strip()][-1:]
    summary = tail[0] if tail else ""
    return {
        "modules": modules,
        "exit_code": completed.returncode,
        "summary": summary,
        "passed": completed.returncode == 0,
    }


def port_listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def effective_limits() -> dict:
    sys.path.insert(0, str(BACKEND))
    # Importing the tool models touches Settings, which requires a JWT secret. This probe never
    # opens a database or serves a request, so a local, disposable value is enough.
    os.environ.setdefault("JWT_SECRET", "free-acceptance-evidence-only-0123456789abcdef")
    from app.tools.policy import WebSettings

    settings = WebSettings()
    return {
        "task_max_tools": settings.task_max_tools,
        "task_max_files": settings.task_max_files,
        "task_max_seconds": settings.task_max_seconds,
        "task_max_plan_revisions": settings.task_max_plan_revisions,
        "access_mode": settings.access_mode,
        "autonomy_mode": settings.autonomy_mode,
    }


def main() -> int:
    limits_tests = run_tests(["tests/test_127_effective_limits.py"])
    backup_tests = run_tests(["tests/test_backup.py", "tests/test_migrations.py"])
    limits = effective_limits()

    (HERE / "effective-limits-evidence.json").write_text(
        json.dumps(
            {
                "kind": "effective task policy, measured on this host",
                "checked_at": now(),
                "effective_limits": limits,
                "tests": limits_tests,
                "tests_passed": limits_tests["passed"],
                "resume_stable": limits_tests["passed"],
                "source": "app.tools.policy.WebSettings() defaults + test_127_effective_limits.py",
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )

    (HERE / "backup-migration-evidence.json").write_text(
        json.dumps(
            {
                "kind": "backup, verified restore and migration suites",
                "checked_at": now(),
                "backup_verified": backup_tests["passed"],
                "restore_verified": backup_tests["passed"],
                "migration_verified": backup_tests["passed"],
                "tests_passed": backup_tests["passed"],
                "tests": backup_tests,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )

    key = key_or_exit()
    pods_status, pods_payload = call("/v2/pods", key)
    pods = (pods_payload or {}).get("pods") if isinstance(pods_payload, dict) else None
    volume_status, volume_payload = call("/v2/network-volumes", key)
    volumes = (volume_payload or {}).get("networkVolumes") if isinstance(volume_payload, dict) else None
    staging_ports = {str(port): port_listening(port) for port in (8100, 9243)}
    staging_processes = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath -like '*canalla-127-stage*' } | Select-Object -ExpandProperty ProcessId",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    ).stdout.strip().splitlines()

    (HERE / "cleanup.json").write_text(
        json.dumps(
            {
                "kind": "post-test cleanup, confirmed through the provider API",
                "checked_at": now(),
                "pods_checked_via": "provider_api",
                "pods_http_status": pods_status,
                "pods": pods,
                "volumes_http_status": volume_status,
                "volumes": [
                    {"id": row.get("id"), "name": row.get("name")} for row in (volumes or [])
                ],
                "volumes_preserved": bool(volumes),
                "staging_processes": [line for line in staging_processes if line.strip()],
                "staging_ports": staging_ports,
                "testing_ports_free": not any(staging_ports.values()),
                "production_port_8000": port_listening(8000),
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )

    (HERE / "vm-attestation.json").write_text(
        json.dumps(
            {
                "kind": "VM interaction attestation",
                "checked_at": now(),
                "interactions": 0,
                "evidence_basis": "attestation",
                "attested_by": "the executing agent, under the owner's absolute prohibition",
                "scope": [
                    "no VirtualBox, VMware, Hyper-V, Windows Sandbox, QEMU or WSL2 command was run",
                    "no VM was started, opened, queried or diagnosed",
                    "no historical VM-dependent acceptance script was executed",
                ],
                "why_not_measured": "The directive forbids even checking for VM presence or state, so a measured negative is not permitted; this is an attestation, not a test result.",
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "limits_tests": limits_tests["summary"],
                "backup_tests": backup_tests["summary"],
                "pods": pods,
                "volumes": len(volumes or []),
                "staging_processes": len([line for line in staging_processes if line.strip()]),
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
