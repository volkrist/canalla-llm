"""Bring artifacts/agent-state.json up to the measured state after the restart-loop fixes.

One-shot maintenance script: it asserts what it found, patches only the fields this session
changed, and prints the numbers it wrote. It never invents a balance, a spend or a PASS.

    python artifacts/acceptance-127/live/update_state_127.py
"""

from __future__ import annotations

import json
import pathlib

REPO = pathlib.Path(__file__).resolve().parents[3]
STATE = REPO / "artifacts" / "agent-state.json"

HEAD = "479b1bd42928e922070294056f6ad427c175e1f1"
BALANCE = "7.4333732889"
BALANCE_READ_AT = "2026-11-26T05:55:46+00:00"
TASK_GPU = "1.506517"
TASK_SPEND = "1.564145"
TASK_REMAINING = "0.435855"
SERIES_SPENT = 5.3673535
REQUIRED = "1.095"
SHORTFALL = "0.659145"


def patch_steps(state: dict) -> None:
    live = (
        "6598661b Desktop LIVE PASS (21 tool calls, 3 files, pytest passed, evidence_ok, "
        "1 COMPLETED); 2485c5ab killed pid 5720 (gone), restarted as pid 6668 with the same pod "
        "3yepn4a202s1y3 and the same task id, resume accepted (RESUMED); 76294f9e resumed with "
        "2 new MODEL_RESPONSE, tests=passed, 1 COMPLETED. The final A100 run 80cfced5 / pod "
        "j9v5zewedqfzir then proved the kill, the restart (19612 -> 22020), the same task, the same "
        "Pod and an accepted GUI Resume, but produced 0 new MODEL_RESPONSE, 0 new TOOL_RESULT and "
        "0 new tool_call_id, and the task ended READY. A new TOOL_RESULT after a restart on the "
        "real model is still unproven."
    )
    artifact = (
        "rebuilt from 479b1bd: setup.exe sha256 393d396d… 95 291 567 B, alex-llm.exe ac2231b4…, "
        "sidecar 91fcc90d…, updater key 9B328EFF111D1FB2; verify-artifact 8/8 PASS; candidate "
        "release gate 22/22 PASS (0 FAIL, 0 BLOCKED)"
    )
    for step in state["steps"]:
        if step["id"] == "LIVE":
            step["status"] = "PARTIAL"
            step["evidence"] = live
        elif step["id"] == "ARTIFACT":
            step["status"] = "PASS"
            step["evidence"] = artifact

    known = {step["id"] for step in state["steps"]}
    additions = [
        {
            "id": "FIX-HEALTH",
            "name": "/health is a liveness answer, not a model probe",
            "status": "PASS",
            "evidence": (
                "LlamaCppProvider.health() returns a cached _ready and refreshes in the background "
                "(READY_TTL_SECONDS=2.0, single-flight, never raises); status() keeps the fresh "
                "probe. Root cause of the ~50 s restart loop: the 400 ms desktop probe raced a 5 s "
                "model probe, so the supervisor killed a healthy backend. 4 tests in "
                "tests/test_127_health_liveness.py; free repro repro-loop.json: one kill, exactly "
                "one restart, 330 s stable"
            ),
        },
        {
            "id": "FIX-LEASE",
            "name": "A dead process's compute lease no longer blocks the resumed generation",
            "status": "PASS",
            "evidence": (
                "controller.initialize() reclaims a lease it cannot own exactly once per instance "
                "(_lease_reclaimed); the stale 120 s row used to fail the first request with "
                "generation_failed type=ComputeBusy and park the task in READY. 4 tests in "
                "tests/test_127_compute_lease_reclaim.py; seeded dead-process-abc123 -> (None, None) "
                "after restart, health in 6 s"
            ),
        },
        {
            "id": "BUILD-GATEWAY-ENV",
            "name": "A cached compile can no longer ship an EXE without the Gateway URL",
            "status": "PASS",
            "evidence": (
                "build.rs now emits cargo:rerun-if-env-changed=ALEX_GATEWAY_URL; the 1.2.0 defect "
                "(bundled EXE without the bare Gateway URL) cannot recur silently. Verified by a "
                "full cargo clean -p alex-llm + npx tauri build of the release binary"
            ),
        },
        {
            "id": "REBUILD-SIGNED",
            "name": "Rebuilt and re-signed the 1.2.7 installer from the fixed code",
            "status": "PASS",
            "evidence": (
                "sidecar + staged runtime + npx tauri build + sign-production.ps1 (key id "
                "9B328EFF111D1FB2, password read from Credential Manager, never printed); "
                "SHA256SUMS-1.2.7.txt updated; Authenticode WAIVED_BY_OWNER"
            ),
        },
        {
            "id": "FINANCE-POLICY-ONCE",
            "name": "One money policy even in the read-only finance report",
            "status": "PASS",
            "evidence": (
                "finance_now.py carried its own RESERVE = 8.50 and priced GPU hours at 1.09 after "
                "the owner waived the reserve and authorized 2.19; it now imports RESERVE_USD / "
                "MAX_HOURLY_PRICE_USD from finance_policy. Regression test added, 4 tests in "
                "tests/test_127_finance_now.py"
            ),
        },
    ]
    state["steps"].extend(step for step in additions if step["id"] not in known)


def money_block(state: dict) -> dict:
    money = state["money"]
    money.update(
        {
            "cap_usd": 7.0,
            "per_task_cap_usd": "2.00",
            "max_hourly_price_usd": "2.19",
            "spent_usd": SERIES_SPENT,
            "task_spend_usd": TASK_SPEND,
            "task_gpu_spend_usd": TASK_GPU,
            "task_remaining_usd": TASK_REMAINING,
            "sessions": [
                "304b7ebb 7q52wg3bjsb033 A100-SXM4 $2.19 372 s $0.2263 manual",
                "9fce13bb gq4lzn4dyj4dui A100-PCIe $2.09 946 s $0.549206 idle_timeout",
                "8b9e9165 j9v5zewedqfzir A100-SXM4 $2.19 1208 s $0.734867 manual terminate (stall)",
                "80cfced5 j9v5zewedqfzir task id of that same Pod session (level7-live.json)",
            ],
            "balance_usd": BALANCE,
            "reserve_usd": 0.0,
            "above_reserve_usd": BALANCE,
            "storage_per_hour_usd": "0.009722",
            "pods_active": 0,
            "state": "BLOCKED_AUTHORIZATION",
            "required_above_reserve_usd": REQUIRED,
            "shortfall_usd": SHORTFALL,
            "bookable_candidate": "NVIDIA A100-SXM4-80GB $2.19/h, US-MO-1, y92bt25ru8",
            "reserve_note": (
                "reserve waived by the owner for this acceptance (RESERVE_WAIVED_BY_OWNER). The "
                "binding limit is the $2.00 task grant: 1.564145 used, 0.435855 left, while one "
                "20-minute A100 window with one retry needs 1.095. Series 5.3673535 of 7.00."
            ),
            "accounting": (
                "task_gpu_spend = provider /v2/billing/pods total for 2026-11-26 (all three final "
                "runs); task_spend adds the measured 0.009722/h storage for the task window. Series "
                "spend = the recorded 4.6363425 (01:10Z) plus the provider GPU delta since then."
            ),
            "gpu_billed_today_usd": TASK_GPU,
            "read_at": BALANCE_READ_AT,
        }
    )
    return money


def main() -> int:
    state = json.loads(STATE.read_text(encoding="utf-8"))
    assert state["head"] == "9987689", f"unexpected starting head {state['head']}"

    state["updated_at"] = "2026-11-26"
    state["head"] = HEAD
    state["head_note"] = (
        "479b1bd is the fixed product code the installer was rebuilt from. It carries both "
        "root-cause fixes, the Gateway-URL rerun trigger and the finance-policy alignment; "
        "nothing after it is product code."
    )
    state["phase"] = (
        "Both root causes of the 50-second restart loop are found, fixed, tested and committed, and "
        "the installer was rebuilt, signed and verified from that code: (1) /health waited on the "
        "model (5 s) while the desktop probe allows 400 ms, so every probe failed and the "
        "supervisor killed a healthy backend; (2) a dead process's compute lease blocked the "
        "resumed generation. The free reproduction now shows one kill -> exactly one restart -> "
        "330 s stable, and offline LEVEL 7 proves new MODEL_RESPONSE, tool_call_id and TOOL_RESULT "
        "after resume. The paid LEVEL 7 LIVE is still not proven: the owner's $2.00 task grant is "
        "spent (1.564145 of 2.00), leaving 0.435855, below the policy's 1.00 working minimum for a "
        "20-minute A100 window. No Pod is running and none will be started on this grant."
    )

    patch_steps(state)
    money_block(state)

    state["release_artifact"] = {
        "name": "Canalla LLM_1.2.7_x64-setup.exe",
        "size": 95291567,
        "sha256": "393d396d7daa2c28601bb20a0637c18b03fc396c368288b04f96d98840c3fa66",
        "built_from": HEAD,
        "updater_key": "9B328EFF111D1FB2",
        "authenticode": "WAIVED_BY_OWNER",
        "verify_artifact": "8/8 PASS",
        "sidecar_sha256": "91fcc90d8792fa5b7a504e2c79915980f9a5c50b684207cca8f1ddb783078316",
        "installed_exe_sha256": "ac2231b4f152a258b32d10b42344a95f5da33ef98fda936c2f83d8812f78a706",
    }

    state["blockers"] = [
        {
            "kind": "BLOCKED_AUTHORIZATION",
            "what": (
                "LEVEL 7 LIVE: the $2.00 final-run grant is spent (1.564145 used, 0.435855 left) "
                "and one 20-minute A100 window with a retry needs 1.095. The gate refuses (NO-GO, "
                "budget_below_working_minimum); no Pod is started on an unaffordable window"
            ),
            "evidence": "artifacts/acceptance-127/live/golive.json, artifacts/finance-state.json",
        },
        {
            "kind": "NOT_TESTED",
            "what": (
                "LEVEL 7 LIVE: new real tool calls after the backend restart (both fixes are in; "
                "the run is not affordable)"
            ),
            "evidence": "level7-live.json: new_tool_call_id_after_restart false in the pre-fix run",
        },
        {
            "kind": "NOT_TESTED",
            "what": "model-driven live research / computer use / memory",
            "evidence": (
                "offline suites only (48 passed for computer use, security, memory, recovery, "
                "provenance)"
            ),
        },
        {
            "kind": "BLOCKED_EXTERNAL",
            "what": "US-TX-3 has no compatible stock at any ceiling; US-MO-1 does have the authorized A100",
            "evidence": "artifacts/acceptance-127/live/preflight-both.json",
        },
        {
            "kind": "NOT_RUN",
            "what": "remote GitHub CI (token lacks workflow scope; branch never pushed)",
        },
    ]

    state["next_executable_action"] = (
        "owner adds >= 0.66 to the run authorization (or issues a new grant) -> golive.py GO -> "
        "watchdog + level7_gui.py (kill on the tool ledger, a new tool_call_id required) -> "
        "verify_chain"
    )
    state["launch_gate"] = {
        "script": "artifacts/acceptance-127/live/golive.py",
        "verdict": "NO-GO",
        "reasons": ["budget_below_working_minimum"],
        "evidence": "artifacts/acceptance-127/live/golive.json",
    }
    state["harness"] = {
        "status": "READY_FOR_LIVE",
        "evidence": "artifacts/acceptance-127/live/level7-harness-offline.json",
        "kill_trigger": "two executed TOOL_RESULTs with the plan still open",
        "replay_guard": "new_tool_call_id_after_restart",
        "repro": "artifacts/acceptance-127/live/repro-loop.json (one kill, one restart, 330 s stable)",
    }

    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "head": state["head"],
                "steps": len(state["steps"]),
                "task_remaining_usd": state["money"]["task_remaining_usd"],
                "blockers": [row["kind"] for row in state["blockers"]],
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
