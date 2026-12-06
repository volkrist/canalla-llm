"""Update the project checkpoint with the final 1.2.7 state (no secrets, no user data)."""

from __future__ import annotations

import json
from pathlib import Path

PATH = Path("artifacts/agent-state.json")
state = json.loads(PATH.read_text(encoding="utf-8"))
state["head"] = "9a4575fa863af7f55b91ece1c3564df681b03068"
state["updated_at"] = "2026-12-06"
state["phase"] = (
    "Final 1.2.7 artifact 12efb376 installed on the native host. LEVEL 7, all five capability "
    "scenarios, the 12testers.store audit, the 1000-event history and the permission/native-host "
    "E2E pass on the final code. Tor transport/fetch pass; Tor Search is externally blocked on the "
    "final build by Ahmia's GET redirect (a real Tor Search PASS exists on 406c55d9). No single "
    "model-driven task exceeded 30 minutes; the executor has no fixed time limit."
)
state["goal"] = "Publish the verified 1.2.7 release and keep the production data intact"
state["state_machine"] = "LOCAL_RELEASE_VERIFIED"
state["production"] = {
    "installed_version": "1.2.7",
    "installed_exe_sha256": "0bd4c8e3704f7e3c310748da44a562ccee1d0ba69dbbe48197405e8dbab84b",
    "installed_sidecar_sha256": "d9ecea20e9cf38eb0f828015b54c910f88d7fd2a82d00afb711bc42ee0da380f",
    "db_counts": {"users": 2, "chats": 56, "messages": 135, "tasks": 31, "memories": 2},
    "integrity": "ok",
    "foreign_key_violations": 0,
    "alembic": "0019",
    "touched": True,
    "verified_at": "2026-12-06",
    "upgrade": "1.2.6 -> 1.2.7 UPGRADED; final artifact re-installed over 1.2.7 UPGRADED",
    "rollback_points": "local only under %LOCALAPPDATA%\\Alex LLM\\rollback-1.2.6 and backups/",
}
state["release_artifact"] = {
    "name": "Canalla LLM_1.2.7_x64-setup.exe",
    "size": 94903040,
    "sha256": "12efb3763bdf4be483a3197bec0229c422f90baa528cf88d60bc4030c8e4c701",
    "built_from": "9a4575f",
    "desktop_sha256": "d91c0cac6d8e70c401c5846e8fe92e641d20bb301944792fe39d240140620b37",
    "sidecar_sha256": "d9ecea20e9cf38eb0f828015b54c910f88d7fd2a82d00afb711bc42ee0da380f",
    "sidecar_source_digest": "800473df09cc39baf9754cecc7b6647d65499a1fedad81f3e5ce95f53df7e356",
    "updater_key": "9B328EFF111D1FB2",
    "authenticode": "WAIVED_BY_OWNER",
    "release_gate": "22/22 PASS at 9a4575f (artifacts/release-gate-1.2.7-9a4575f.txt)",
    "installed_exe_sha256": "0bd4c8e3704f7e3c310748da44a562ccee1d0ba69dbbe48197405e8dbab84b",
    "published": False,
}
state["live_pass"] = {
    "level7": {
        "task": "c3b01382-cc72-4b68-9d22-225bdbe06a8e",
        "pod": "26xudhyy8z6s1v",
        "verdict": "PASS",
        "checks": "kill/restart, same task, same pod, Resume, new model responses and tool ids, pytest, evidence, exactly one COMPLETED",
    },
    "capabilities": {
        "verdict": "PASS",
        "scenarios": {
            "research": "PASS",
            "repair": "PASS",
            "security": "PASS",
            "computer": "PASS",
            "memory": "PASS",
        },
    },
    "audit_12testers": "PASS (black-box, 3279-char report with CSP/HSTS/X-Frame-Options/TLS)",
    "scroll_1000": "PASS (1068 events, wheel, keyboard, jump, composer clear)",
    "network": {
        "web_search": "PASS",
        "web_fetch": "PASS",
        "tor_fetch": "PASS",
        "tor_search": "EXTERNAL_PROVIDER_BLOCKED on final build (Ahmia GET redirect); PASS on 406c55d9",
    },
    "long_task": "PASS offline: 47 calls / 45 files, tools_max=null, files_max=null",
    "single_task_over_30_minutes": "NOT_PROVEN (clock not altered)",
}
state["blockers"] = [
    {
        "kind": "EXTERNAL_PROVIDER_BLOCKED",
        "what": "Tor Search on the final build: Ahmia redirects GET /search to its homepage; two bounded attempts returned tor_search_failed. Tor connection and tor_fetch pass; a real Tor Search PASS exists on build 406c55d9.",
        "evidence": "artifacts/acceptance-127/live/network-tools-check.json",
    },
    {
        "kind": "NOT_PROVEN",
        "what": "No single model-driven task longer than 30 minutes was produced; the executor has no fixed time limit and the clock was not changed.",
        "evidence": "artifacts/acceptance-127/live/long-task-e2e.json, capabilities-live.json",
    },
    {
        "kind": "OPEN_LIMITATION",
        "what": "WM-07 TinyFish Browser live lifecycle and CD-08 stale-SHA coverage remain open.",
        "evidence": "docs/release-1.2.7.md",
    },
]
state["next_executable_action"] = "Publish the tag/release, then write and copy the final report"
state["report"] = "CANALLA LLM 1.2.7 — FINAL COMPLETE PRODUCT RELEASE"
state["money"] = {
    **state.get("money", {}),
    "balance_usd": "6.6189473612",
    "pods_active": 0,
    "read_at": "2026-12-06T13:22:01+00:00",
    "state": "AUTHORIZED_WHOLE_BALANCE",
    "note": "A top-up landed during the acceptance; all paid runs used one Pod at a time and every created Pod was terminated and confirmed absent.",
}
PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
print("updated", PATH, "head", state["head"])
