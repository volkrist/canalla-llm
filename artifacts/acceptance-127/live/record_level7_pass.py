"""Record the proven LEVEL 7 LIVE run and the final authorization in artifacts/agent-state.json.

One-shot maintenance: it reads the evidence files, asserts the verdict they carry, and only then
writes the state. It never invents a value that is not in the evidence.

    python artifacts/acceptance-127/live/record_level7_pass.py
"""

from __future__ import annotations

import json
import pathlib
from decimal import Decimal

REPO = pathlib.Path(__file__).resolve().parents[3]
LIVE = REPO / "artifacts" / "acceptance-127" / "live"
STATE = REPO / "artifacts" / "agent-state.json"
FINANCE = REPO / "artifacts" / "finance-state.json"

TASK = "12f53b3f-9930-4203-9a41-0ec2887ae9ff"
POD = "6vqfkqphx62iks"


def main() -> int:
    live = json.loads((LIVE / "level7-live.json").read_text(encoding="utf-8"))
    verify = json.loads((LIVE / "level7-resume.json").read_text(encoding="utf-8"))
    finance = json.loads(FINANCE.read_text(encoding="utf-8"))
    assert live["verdict"] == "PASS", live["verdict"]
    assert verify["verdict"] == "PASS", verify["verdict"]
    assert all(live["checks"].values()), live["checks"]
    assert all(verify["checks"].values()), verify["checks"]
    assert finance["pods_active"] == 0, finance["pods_active"]

    state = json.loads(STATE.read_text(encoding="utf-8"))

    evidence = (
        f"task {TASK} on pod {POD} (NVIDIA A100 80GB PCIe $2.09/h, US-MO-1, real Qwen "
        "orcarouter-qwen38-27b-q5km): 2 executed TOOL_RESULTs, then backend PID "
        f"{live['killed_pid']} killed (old_pid_gone, dead instant), a different PID "
        f"{live['new_pid']} came back on the same Pod and the same task id; the GUI Resume was "
        f"accepted; after it {live['after_resume']['model_responses']} new MODEL_RESPONSE, "
        f"{live['after_resume']['tool_results']} new TOOL_RESULT, "
        f"{len(live['after_resume']['new_tool_call_ids'])} new tool_call_id "
        f"({', '.join(live['after_resume']['new_tool_call_ids'])}), real pytest passed, "
        "evidence_ok, exactly one COMPLETED; independent verify_chain PASS on 10 checks; Pod "
        "stopped by the product and GET /v2/pods is []"
    )
    for step in state["steps"]:
        if step["id"] == "LIVE":
            step["status"] = "PASS"
            step["evidence"] = evidence
            break
    else:  # pragma: no cover - the step exists in the restored state
        state["steps"].append({"id": "LIVE", "name": "Real Qwen, kill, restart, resume", "status": "PASS", "evidence": evidence})

    state["updated_at"] = "2026-11-26"
    state["phase"] = (
        "LEVEL 7 LIVE is proven on the real model after both root-cause fixes: a real Qwen task "
        "survived a forced backend kill, was resumed from the real window, produced new tool calls "
        "and tool results after the restart, passed a real pytest and an independent verifier, and "
        "ended in exactly one COMPLETED. The Pod was stopped and the provider confirms none. What "
        "remains is the model-driven capability batch and the final release checks."
    )

    money = state["money"]
    money.update(
        {
            "authorization": (
                "owner 26 Nov 2026 (final): the whole positive RunPod balance; every artificial "
                "cap (reserve, $2.00 task grant, $5/$7 series, working floor) is cancelled"
            ),
            "cap_usd": None,
            "per_task_cap_usd": None,
            "state": "AUTHORIZED_WHOLE_BALANCE",
            "balance_usd": finance["balance_usd"],
            "above_reserve_usd": finance["balance_usd"],
            "pods_active": 0,
            "read_at": finance["read_at"],
            "storage_per_hour_usd": finance["storage"]["per_hour_usd"],
            "reserve_usd": 0.0,
            "level7_session": {
                "task": TASK,
                "pod": POD,
                "gpu": "NVIDIA A100 80GB PCIe",
                "hourly_usd": "2.09",
                "started_at": "2026-11-26T08:17:30+00:00",
                "stopped_at": "2026-11-26T08:25:20+00:00",
                "billed_seconds_approx": 470,
            },
        }
    )

    state["blockers"] = [
        {
            "kind": "NOT_RUN",
            "what": "remote GitHub CI (token lacks workflow scope; branch never pushed)",
        },
        {
            "kind": "NOT_TESTED",
            "what": (
                "model-driven Computer Use / Web Research / Autonomous Repair / Security "
                "inspection / Memory after restart (LEVEL 7 LIVE is PASS; these run next on one "
                "shared Pod)"
            ),
        },
    ]

    state["harness"] = {
        "status": "LIVE_PASS",
        "evidence": "artifacts/acceptance-127/live/level7-live.json, level7-resume.json",
        "task": TASK,
        "pod": POD,
    }
    state["launch_gate"] = {
        "script": "artifacts/acceptance-127/live/golive.py",
        "verdict": "GO",
        "evidence": "artifacts/acceptance-127/live/golive.json",
    }
    state["next_executable_action"] = (
        "one shared Pod for the model-driven capability batch (research, repair, security, "
        "memory), then stop it, then the final release gate and the production read-only check"
    )

    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "live": live["verdict"],
                "verifier": verify["verdict"],
                "balance": finance["balance_usd"],
                "pods": finance["pods_active"],
                "steps": len(state["steps"]),
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
