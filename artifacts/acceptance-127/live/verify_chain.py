"""Read-only proof of the LEVEL 7 chain for one task, from the product's own records.

The kill half was performed by the harness (owned backend process terminated, API unreachable, task
INTERRUPTED). This script finds the RESUMED event the window produced after the backend came back
and counts everything the LEVEL 7 criteria need on both sides of it.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx

API = "http://127.0.0.1:8000"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"
HERE = Path(__file__).resolve().parent
WORKSPACE = Path(os.environ.get("TEMP", "")) / "canalla-127-stage" / "workspace"
LOG_DIR = Path(os.environ.get("TEMP", "")) / "canalla-127-stage" / "root" / "logs"


def main() -> int:
    task_id = os.environ.get("LEVEL7_TASK_ID", "").strip()
    if not task_id:
        raise SystemExit("LEVEL7_TASK_ID is required")
    http = httpx.Client(base_url=API, timeout=60)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
    http.headers["Authorization"] = f"Bearer {token['access_token']}"

    detail = http.get(f"/tasks/{task_id}", params={"include_events": "true"}).json()
    events = detail.get("events") or []
    resumed = [e for e in events if e["kind"] == "RESUMED"]
    boundary = str(resumed[-1]["created_at"]) if resumed else "9999"
    after = [e for e in events if str(e.get("created_at") or "") > boundary]
    kind = lambda rows, name: [e for e in rows if e["kind"] == name]  # noqa: E731
    verification = detail.get("verification") or {}
    if isinstance(verification, str):
        try:
            verification = json.loads(verification)
        except ValueError:
            verification = {}

    on_disk = sorted(
        str(p.relative_to(WORKSPACE)) for p in WORKSPACE.rglob("*")
        if p.is_file() and ("ledger" in p.name.lower() or p.name.lower().startswith("test_"))
    ) if WORKSPACE.exists() else []

    report = {
        "task_id": task_id,
        "status": detail.get("status"),
        "phase": detail.get("phase"),
        "files_changed": detail.get("files_changed"),
        "tool_calls_used": detail.get("tool_calls_used"),
        "resume_boundary": boundary,
        "resumed_events": len(resumed),
        "events_total": len(events),
        "events_after_resume": {
            "model_responses": len(kind(after, "MODEL_RESPONSE")),
            "tool_results": len(kind(after, "TOOL_RESULT")),
            "checkpoints": len(kind(after, "CHECKPOINT_CREATED")),
            "verify_passed": len(kind(after, "VERIFY_PASSED")),
            "completed": len(kind(after, "COMPLETED")),
        },
        "before_resume": {
            "model_responses": len(kind([e for e in events if str(e.get("created_at") or "") <= boundary], "MODEL_RESPONSE")),
            "tool_results": len(kind([e for e in events if str(e.get("created_at") or "") <= boundary], "TOOL_RESULT")),
            "checkpoints": len(kind([e for e in events if str(e.get("created_at") or "") <= boundary], "CHECKPOINT_CREATED")),
        },
        "verification": {
            "tests": verification.get("tests"),
            "evidence_ok": verification.get("evidence_ok"),
            "evidence": [
                {"kind": e.get("kind"), "target": e.get("target"), "ok": e.get("ok"),
                 "observed": str(e.get("observed"))[:120]}
                for e in (verification.get("evidence") or [])
            ],
        },
        "completed_events": len(kind(events, "COMPLETED")),
        "workspace_files": on_disk,
        "backend_logs": sorted(p.name for p in LOG_DIR.glob("backend.log*")),
        "tool_sequence": [
            e["payload"].get("tool") for e in events if e["kind"] == "TOOL_COMPLETED"
        ],
        "models_seen": sorted({
            e["payload"].get("model") for e in events
            if e["kind"] == "MODEL_RESPONSE" and e.get("payload")
        }),
    }
    checks = {
        "real_model_responses": bool(report["models_seen"]) and all(
            m and "qwen" in str(m).lower() for m in report["models_seen"]
        ),
        "model_worked_before_kill": report["before_resume"]["tool_results"] >= 1,
        "resumed_after_restart": report["resumed_events"] >= 1,
        "new_model_response_after_restart": report["events_after_resume"]["model_responses"] >= 1,
        "new_tool_result_after_restart": report["events_after_resume"]["tool_results"] >= 1,
        "tests_passed": report["verification"]["tests"] == "passed",
        "evidence_ok": report["verification"]["evidence_ok"] is True,
        "exactly_one_completed": report["completed_events"] == 1,
        "task_completed": report["status"] == "COMPLETED",
        "workspace_has_project": len(report["workspace_files"]) >= 2,
    }
    report["checks"] = checks
    report["verdict"] = "PASS" if all(checks.values()) else "FAIL"
    (HERE / "level7-resume.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8"
    )
    print(json.dumps({"verdict": report["verdict"], "checks": checks,
                      "after": report["events_after_resume"]}, ensure_ascii=False, indent=1))
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
