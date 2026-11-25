"""Resume the interrupted task from the real window and prove the post-restart chain.

The kill half already happened: the owned backend was terminated, the API was unreachable, and the
task went INTERRUPTED with real tool calls behind it. This half presses Resume in the window, waits
for the task to settle, and reads every claim back from the product's own records plus the
workspace on disk.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

API = "http://127.0.0.1:8000"
CDP = "http://127.0.0.1:9243"
HERE = Path(__file__).resolve().parent
WORKSPACE = Path(os.environ.get("TEMP", "")) / "canalla-127-stage" / "workspace"
STAGE_LOGS = Path(os.environ.get("TEMP", "")) / "canalla-127-stage" / "root" / "logs"
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"


def api() -> httpx.Client:
    http = httpx.Client(base_url=API, timeout=40)
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
    http.headers["Authorization"] = f"Bearer {token['access_token']}"
    return http


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")


def main() -> int:
    task_id = os.environ.get("LEVEL7_TASK_ID", "").strip()
    if not task_id:
        raise SystemExit("LEVEL7_TASK_ID is required")
    http = api()
    report: dict = {"phase": "resume", "started_at": now(), "task_id": task_id}

    before = http.get(f"/tasks/{task_id}").json()
    report["before_resume"] = {
        k: before.get(k) for k in ("status", "phase", "files_changed", "tool_calls_used", "recoverable")
    }
    session = (http.get("/compute/status").json().get("session") or {})
    report["pod_before"] = session.get("pod_id")
    pre_events = http.get(f"/tasks/{task_id}", params={"include_events": "true"}).json().get("events") or []
    report["events_before"] = {
        kind: sum(1 for e in pre_events if e["kind"] == kind)
        for kind in ("MODEL_RESPONSE", "TOOL_RESULT", "CHECKPOINT_CREATED", "RESUMED", "COMPLETED")
    }

    resume_marker = now()
    report["resume_marker"] = resume_marker

    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = [p for c in browser.contexts for p in c.pages if not p.is_closed()][0]
        for _ in range(20):
            if page.get_by_role("textbox", name="Сообщение", exact=True).count():
                break
            page.reload()
            page.wait_for_timeout(4000)

        chats = page.locator(".chat-item .chat-select")
        for index in range(min(chats.count(), 10)):
            try:
                chats.nth(index).click()
            except Exception:  # noqa: BLE001
                continue
            page.wait_for_timeout(2000)
            panel = page.locator("[aria-label='Статус задачи']")
            if panel.count() and "Прервано" in panel.inner_text():
                break
        resume = page.get_by_role("button", name="Resume")
        report["resume_visible"] = resume.count()
        report["resumed_from_window"] = False
        if resume.count():
            resume.first.click()
            report["resumed_from_window"] = True
            report["resume_marker"] = now()
        page.screenshot(path=str(HERE / "shots" / "l7-05-resume-pressed.png"))

        deadline, task = time.time() + 900, {}
        while time.time() < deadline:
            allow = page.get_by_role("button", name="Разрешить один раз")
            if allow.count():
                try:
                    allow.first.click()
                except Exception:  # noqa: BLE001
                    pass
            try:
                task = http.get(f"/tasks/{task_id}").json()
            except httpx.HTTPError:
                time.sleep(5)
                continue
            if task.get("status") in {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}:
                break
            page.wait_for_timeout(5000)
        page.screenshot(path=str(HERE / "shots" / "l7-06-final.png"))
        browser.close()

    detail = http.get(f"/tasks/{task_id}", params={"include_events": "true"}).json()
    events = detail.get("events") or []
    after = [e for e in events if str(e.get("created_at") or "") >= report["resume_marker"]]
    kind = lambda rows, name: [e for e in rows if e["kind"] == name]  # noqa: E731
    verification = detail.get("verification") or {}
    if isinstance(verification, str):
        try:
            verification = json.loads(verification)
        except ValueError:
            verification = {}

    produced = sorted(
        str(path.relative_to(WORKSPACE)) for path in WORKSPACE.rglob("*")
        if path.is_file() and "ledger" in path.name.lower()
    ) if WORKSPACE.exists() else []

    report["final"] = {
        k: detail.get(k) for k in ("id", "status", "phase", "files_changed", "tool_calls_used")
    }
    report["verification"] = {
        "tests": verification.get("tests"),
        "evidence_ok": verification.get("evidence_ok"),
        "evidence_count": len(verification.get("evidence") or []),
    }
    report["completed_events"] = len(kind(events, "COMPLETED"))
    report["resumed_events"] = len(kind(events, "RESUMED"))
    report["after_resume"] = {
        "model_responses": len(kind(after, "MODEL_RESPONSE")),
        "tool_results": len(kind(after, "TOOL_RESULT")),
        "checkpoints": len(kind(after, "CHECKPOINT_CREATED")),
        "completed": len(kind(after, "COMPLETED")),
        "verify_passed": len(kind(after, "VERIFY_PASSED")),
    }
    report["workspace_files"] = produced
    report["same_task"] = detail.get("id") == task_id
    logs = sorted(p.name for p in STAGE_LOGS.glob("backend.log*"))
    report["backend_logs"] = logs

    checks = {
        "task_was_interrupted": report["before_resume"]["status"] == "INTERRUPTED",
        "same_task_id": bool(report["same_task"]),
        "resumed": report["resumed_from_window"] or report["after_resume"]["model_responses"] >= 1,
        "new_model_response_after_restart": report["after_resume"]["model_responses"] >= 1,
        "new_tool_result_after_restart": report["after_resume"]["tool_results"] >= 1,
        "tests_passed": report["verification"]["tests"] == "passed",
        "evidence_ok": report["verification"]["evidence_ok"] is True,
        "exactly_one_completed": report["completed_events"] == 1,
        "task_completed": detail.get("status") == "COMPLETED",
        "workspace_has_project": len(produced) >= 2,
    }
    report["checks"] = checks
    report["verdict"] = "PASS" if all(checks.values()) else "FAIL"
    (HERE / "level7-resume.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8"
    )
    print(json.dumps({"verdict": report["verdict"], "checks": checks}, ensure_ascii=False, indent=1))
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
