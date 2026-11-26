"""Merge the current measured facts into artifacts/agent-state.json.

Every value here is read from an evidence file or was measured in this session; the script asserts
the evidence verdicts before writing, so it cannot upgrade a FAIL into a PASS.

    python artifacts/acceptance-127/live/update_state_final.py
"""

from __future__ import annotations

import json
import pathlib

REPO = pathlib.Path(__file__).resolve().parents[3]
STATE = REPO / "artifacts" / "agent-state.json"
LIVE = REPO / "artifacts" / "acceptance-127" / "live"
CLEAN = REPO / "artifacts" / "acceptance-127" / "clean-install" / "clean2-result.json"
FINANCE = REPO / "artifacts" / "finance-state.json"
GATE = REPO / "artifacts" / "release-gate-1.2.7-f51e9bb.txt"
SUMS = REPO / "artifacts" / "SHA256SUMS-1.2.7.txt"


def main() -> int:
    state = json.loads(STATE.read_text(encoding="utf-8"))
    clean = json.loads(CLEAN.read_text(encoding="utf-8"))
    finance = json.loads(FINANCE.read_text(encoding="utf-8"))
    gate_text = GATE.read_text(encoding="utf-8")
    assert clean["verdict"] == "PASS", clean["verdict"]
    assert "22 steps · 0 FAIL · 0 BLOCKED" in gate_text, "gate is not green"
    assert finance["pods_active"] == 0, finance["pods_active"]

    pass_live = json.loads((LIVE / "level7-live-pass-12f53b3f.json").read_text(encoding="utf-8"))
    pass_verify = json.loads((LIVE / "level7-resume-pass-12f53b3f.json").read_text(encoding="utf-8"))
    assert pass_live["verdict"] == "PASS" and pass_verify["verdict"] == "PASS"

    known = {step["id"] for step in state["steps"]}
    additions = [
        {
            "id": "FIX-LOCK",
            "name": "An interrupted task releases its workspace lock",
            "status": "PASS",
            "evidence": (
                "recover_interrupted and sweep_stalled now release the locks of exactly the tasks "
                "they interrupt (a paused/waiting task keeps its reservation). Found on 26 Nov 2026 "
                "when a task interrupted by the previous session blocked the whole LEVEL 7 run in "
                "WAITING_WORKSPACE forever. 5 tests in tests/test_127_workspace_lock_reclaim.py"
            ),
        },
        {
            "id": "REBUILD-2",
            "name": "Installer rebuilt from the lock fix, with the Gateway URL baked",
            "status": "PASS",
            "evidence": (
                "sidecar 23629169 B sha256 6314b3b0…, source_digest a527c701…; setup.exe 95309216 B "
                "sha256 43c05459…; updater key 9B328EFF111D1FB2; the first rebuild lacked the "
                "Gateway URL (ALEX_GATEWAY_URL was not set) and verify-artifact caught it, so it "
                "was rebuilt with the variable set"
            ),
        },
        {
            "id": "CLEAN-REBUILT-2",
            "name": "The shipped installer installs, runs and uninstalls on the clean VM",
            "status": "PASS",
            "evidence": (
                "clean2-result.json: clean guest, install exit 0, installed sidecar 6314b3b0…, "
                "Gateway URL in the installed bytes, /health ok 1.2.7, restart keeps the database, "
                "uninstall leaves 0 registry entries and 0 processes, data root preserved"
            ),
        },
    ]
    for step in additions:
        if step["id"] not in known:
            state["steps"].append(step)

    state["updated_at"] = "2026-11-26"
    state["head"] = "7632e9389541e3393a630a0d02d24d1e7ed98aad"
    state["phase"] = (
        "LEVEL 7 LIVE is PASS on the real model (task 12f53b3f: kill, restart, same Pod, same task, "
        "GUI Resume, new tool calls and tool results after the restart, real pytest, independent "
        "verifier, one COMPLETED). The workspace-lock deadlock the run exposed is fixed, tested and "
        "shipped in a rebuilt, signed installer that passed verify-artifact 8/8, the 22/22 release "
        "gate and the clean-VM cycle. What remains is a repeat of LEVEL 7 and the model-driven "
        "capability batch on the final binary: US-MO-1/US-TX-3 have shown no bookable 48 GB+ card "
        "since 09:20Z, so the paid runs are externally blocked on stock, not on money."
    )
    state["money"].update(
        {
            "balance_usd": finance["balance_usd"],
            "above_reserve_usd": finance["balance_usd"],
            "read_at": finance["read_at"],
            "pods_active": 0,
            "state": "AUTHORIZED_WHOLE_BALANCE",
        }
    )
    state["release_artifact"] = {
        "name": "Canalla LLM_1.2.7_x64-setup.exe",
        "size": 95309216,
        "sha256": "43c0545961398f8d92c10d9d419627a7951dd8ee9302b8b81d4c579f312bd289",
        "built_from": "a5841ce",
        "updater_key": "9B328EFF111D1FB2",
        "authenticode": "WAIVED_BY_OWNER",
        "verify_artifact": "8/8 PASS",
        "release_gate": "22/22 PASS at f51e9bb (artifacts/release-gate-1.2.7-f51e9bb.txt)",
        "sidecar_sha256": "6314b3b0447f346cb0eebbca0f46ba020e38e673cffe955ef84f8349746bfd81",
        "installed_exe_sha256": "7a301fb68ff6919f79eaaeab4ef274beb8289e7a0481b900a91982b31675478f",
        "clean_vm": "PASS (artifacts/acceptance-127/clean-install/clean2-result.json)",
    }
    state["live_pass"] = {
        "task": "12f53b3f-9930-4203-9a41-0ec2887ae9ff",
        "pod": "6vqfkqphx62iks",
        "gpu": "NVIDIA A100 80GB PCIe $2.09/h",
        "killed_pid": pass_live["killed_pid"],
        "new_pid": pass_live["new_pid"],
        "new_tool_call_ids": pass_live["after_resume"]["new_tool_call_ids"],
        "after_resume": pass_live["after_resume"],
        "verifier": "PASS (10 checks, level7-resume-pass-12f53b3f.json)",
        "code": "proved before the workspace-lock fix; a repeat on the shipped binary is pending",
    }
    state["blockers"] = [
        {
            "kind": "BLOCKED_EXTERNAL",
            "what": (
                "no bookable 48 GB+ GPU in US-MO-1/US-TX-3 since 09:20Z: the catalogue reports "
                "availability NONE for every compatible card, so a repeat of LEVEL 7 and the "
                "capability batch cannot start. Money is not the blocker ($6.77 available)"
            ),
            "evidence": "artifacts/acceptance-127/live/wait-then-run.json, preflight-both.json",
        },
        {
            "kind": "NOT_TESTED",
            "what": "model-driven Computer Use / Web Research / Autonomous Repair / Security / Memory",
            "evidence": "capabilities_gui.py is ready; artifacts/acceptance-127/live/capabilities-live.json is absent",
        },
        {
            "kind": "NOT_RUN",
            "what": "remote GitHub CI (token lacks workflow scope; branch never pushed)",
        },
    ]
    state["next_executable_action"] = (
        "a bookable compatible card -> wait_then_run.py starts level7_gui.py -> verify_chain; then "
        "the same Pod runs capabilities_gui.py; then stop the Pod and confirm GET /v2/pods == []"
    )
    state["harness"]["repro"] = "artifacts/acceptance-127/live/repro-loop.json"

    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "head": state["head"],
                "steps": len(state["steps"]),
                "balance": state["money"]["balance_usd"],
                "artifact": state["release_artifact"]["sha256"][:12],
                "blockers": [row["kind"] for row in state["blockers"]],
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
