"""Append this session's verified steps to artifacts/agent-state.json."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "artifacts" / "agent-state.json"

NEW = [
    {
        "id": "GATE-4",
        "name": "Release gate on the shipped installer, after the session start",
        "status": "PASS",
        "evidence": "22 steps, 0 FAIL, 0 BLOCKED on Canalla LLM_1.2.7_x64-setup.exe sha256 94ce9ddf… "
        "(artifacts/release-gate-1.2.7-e40c373.txt); Playwright 28/28 standalone.",
    },
    {
        "id": "HOST-RELAUNCH",
        "name": "Native-host force-kill and relaunch, no VM",
        "status": "PASS",
        "evidence": "HOST_RELAUNCH_PASS: healthy in ~10 s, sidecar gone in 0.1 s after a force-kill, "
        "relaunch healthy in 7 s, third launch in 7 s, migration ran once, 4 backup files "
        "(artifacts/acceptance-127/clean-install/host-relaunch.log).",
    },
    {
        "id": "MIGRATION-REHEARSAL",
        "name": "0016 -> 0018 on a copy of production",
        "status": "PASS",
        "evidence": "Copy sha256 5a4c3e7f…; 120/120 messages and 54/54 chats identical row by row; 2 users, "
        "30 tasks, 1 project, 2 memories; integrity ok; fk 0; second start does not re-migrate "
        "(artifacts/acceptance-127/migration-rehearsal.json).",
    },
    {
        "id": "ROLLBACK-POINT",
        "name": "A verified 1.2.6 rollback point",
        "status": "PASS",
        "evidence": "%LOCALAPPDATA%\\Alex LLM\\rollback-1.2.6\\20261128T105003Z: data/alex.db sha256 "
        "5a4c3e7f… with verified counts, program copy of 1.2.6 (21b50e46…), manifest.json; local only, "
        "never committed.",
    },
    {
        "id": "LIVE-STAGE-FIX",
        "name": "Live staging starts healthy again",
        "status": "PASS",
        "evidence": "launch-stage Stop-Stage now stops `python -m app.runtime_entry` too, auto_live runs the "
        "launcher from the repo root; live-start-check.json: -Live healthy in 7.6 s, no Pod, 0 pods in GET "
        "/v2/pods, GPU spend today $0.",
    },
    {
        "id": "FIX-RUNS-VISIBILITY",
        "name": "A run created outside the window's stream reaches the open chat",
        "status": "PASS",
        "evidence": "useChat re-reads /tools/runs every 5 s for the open chat (visible window, no live "
        "stream, digest-guarded); e2e/permissions.spec.ts gains a late-run case; Vitest/tsc/prettier clean; "
        "Playwright permissions spec 3/3. Found because a parked task resumed by the backend could wait in "
        "WAITING_CONFIRMATION with no dialog on screen.",
    },
    {
        "id": "PERMISSIONS-HOST-E2E",
        "name": "The permission dialog chain in the real Tauri window",
        "status": "PASS",
        "evidence": "permissions-e2e-host.json: allow-once closes the dialog, completes the tool and writes "
        "the file; remember on a run without a workspace runs the tool, stores no rule and says so honestly; "
        "the next call asks again; cancel writes nothing.",
    },
    {
        "id": "PERMISSIONS-TASK-E2E",
        "name": "Task-scoped remember, autonomy and revocation",
        "status": "PASS",
        "evidence": "permissions-task-e2e.json: task A asks once per remembered tool (write_file, "
        "create_directory) and completes; task B in a new chat asks for neither and completes; revoking "
        "brings the dialogs back; a trusted workspace completes with 12 tool calls and 0 dialogs.",
    },
    {
        "id": "HOST-DUPLICATE-EXECUTOR",
        "name": "One device must have one host executor",
        "status": "PASS",
        "evidence": "host_result_unknown came from running alex-host-loop.exe next to the window's own "
        "Computer service on the same device credential; stopping the extra loop made every task complete. "
        "Harness fault, not a product defect; documented so the next run does not repeat it.",
    },
    {
        "id": "GATE-5",
        "name": "The rebuilt installer, gated and signed",
        "status": "PASS",
        "evidence": "Built from 279145f with ALEX_GATEWAY_URL baked in; signer key 9B328EFF111D1FB2; "
        "verify-artifact 8/8; full candidate gate 22 steps, 0 FAIL, 0 BLOCKED on sha256 42716e4c… "
        "(artifacts/release-gate-1.2.7-279145f.txt). The gate must be launched with the backend venv "
        "interpreter; the system Python 3.14 has neither ruff nor a compatible FastAPI.",
    },
    {
        "id": "PERMISSIONS-FINAL-BINARY",
        "name": "Both permission harnesses on the artifact's own binary",
        "status": "PASS",
        "evidence": "Staged alex-llm.exe cd86b0e3… (the 279145f build): explicit-run chain PASS, and the "
        "task chain PASS - task A one dialog per remembered tool, task B none, revocation asks again, "
        "trusted workspace 12 tool calls with 0 dialogs.",
    },
    {
        "id": "ROLLBACK-POINT-2",
        "name": "A fresh, restore-tested rollback point",
        "status": "PASS",
        "evidence": "Production bytes had changed since 10:50Z (content identical: 2 users, 54 chats, 120 "
        "messages, 30 tasks, 1 project, 2 memories). New point 20261128T153124Z: alex.db sha256 "
        "5ebc948e… created through SQLite's online backup API, verified counts, 1.2.6 program copy "
        "21b50e46…; rollback-restore-check.json copies it elsewhere, opens it and gets the same counts, "
        "integrity ok, fk 0, alembic 0016.",
    },
    {
        "id": "UNLIMITED-TASKS",
        "name": "A task no longer stops at 40 calls / 20 files / 30 minutes",
        "status": "PASS",
        "evidence": "Migration 0019 makes the task budgets nullable; NULL means no fixed limit. Settings "
        "exposes all four limits with a 'no fixed limit' switch; status prints real counts; the "
        "resumed turn no longer re-caps at 40. Real window, long_task_e2e.json: 47 tool calls, 45 "
        "files, COMPLETED, tools_max/files_max/seconds_max all null. Backend 1318 passed / 4 skipped.",
    },
    {
        "id": "CATEGORY-PERMISSIONS",
        "name": "One approval covers a category of ordinary action",
        "status": "PASS",
        "evidence": "tool_permissions.kind (0019) + category_of + covering_rule. The same long run "
        "answered one 'write' category and 46 write/create calls ran without another dialog; "
        "SENSITIVE, CRITICAL, credential and system actions never inherit a category rule; a cwd "
        "outside the workspace is refused.",
    },
    {
        "id": "PATH-ERRORS-AND-MODES",
        "name": "Path refusals say why; file access is an explicit owner mode",
        "status": "PASS",
        "evidence": "path_not_absolute / path_parent_traversal / path_unc / path_invalid replace "
        "one generic sentence; access_mode workspace|selected|all_user_files persists in "
        "tool_preferences and widens only ordinary actions. Tests in "
        "test_127_unlimited_limits.py; all_user_files still refuses SENSITIVE.",
    },
    {
        "id": "TOR-SEARCH-DEFAULT",
        "name": "Tor Search is configured instead of saying 'not configured'",
        "status": "PASS (unit) / NOT_TESTED (live Tor)",
        "evidence": "A lawful default provider (Ahmia, SOCKS5h only) replaces the empty list; an "
        "operator file or an explicit env list still wins. The live Tor request was not executed "
        "in this block.",
    },
    {
        "id": "EVENT-HISTORY-SCROLL",
        "name": "A long event history scrolls in its own panel",
        "status": "PASS",
        "evidence": "Max-height, own scrollbar, keyboard focus, auto-scroll only while pinned, and a "
        "'К последнему событию' button; Vitest 334 and the Playwright suite pass.",
    },
    {
        "id": "MIGRATION-0019",
        "name": "0016 -> 0019 on a copy of production",
        "status": "PASS",
        "evidence": "migration-rehearsal.json: 135 messages and 56 chats identical row by row, 2 "
        "users, 31 tasks, integrity ok, fk 0, second start does not re-migrate, pre-upgrade backup "
        "created.",
    },
    {
        "id": "GATE-6",
        "name": "The rebuilt installer for this block",
        "status": "PASS",
        "evidence": "Installer sha256 9d094a46479726f22a2e224f0031850001ba41f400ecfe0633c7c151dfba5b62, "
        "94 881 054 B, built from 287c738 with the Gateway URL, signed 9B328EFF111D1FB2; full gate "
        "22/22 (artifacts/release-gate-1.2.7-287c738.txt).",
    },
]


def main() -> int:
    state = json.loads(STATE.read_text(encoding="utf-8"))
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()
    known = {step["id"] for step in state.get("steps", [])}
    for step in NEW:
        if step["id"] not in known:
            state.setdefault("steps", []).append(step)
    state["head"] = head
    state["updated_at"] = "2026-11-28"
    state["phase"] = (
        "The permission slice is proven in the real window, not only in the browser: a run created by the "
        "backend now surfaces in the open chat (bounded re-read), allow-once/remember/cancel behave as "
        "documented, a task-scoped remember survives into the next task, revocation asks again, and a "
        "trusted workspace completes twelve tool calls with no dialogs. The rebuilt installer for 279145f "
        "(sha256 42716e4c…) is signed and passed the 22-step gate, and both permission harnesses pass on "
        "its own staged binary. The native-host force-kill relaunch, the 0016->0018 rehearsal on a copy "
        "and a verified rollback point are done. Remaining before a release claim: LEVEL 7 LIVE and the "
        "model-driven capability scenarios on the final code (external blocker: no GPU <= $2.19/h), then "
        "the controlled production upgrade with the 1.2.6 backup kept."
    )
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("steps", len(state["steps"]), "head", head[:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
