"""Update the canonical agent state after the P0 mechanism fixes.

Deterministic: it only rewrites the keys it owns and preserves the 1.2.7 history.
"""

from __future__ import annotations

import json
from pathlib import Path

PATH = Path("artifacts/agent-state.json")
state = json.loads(PATH.read_text(encoding="utf-8"))

state["updated_at"] = "2026-12-07"
state["phase"] = (
    "P0 mechanism fixes are implemented and unit-proven: per-requirement evidence identity, "
    "progress-aware harness supervision with chat-scoped task adoption, one effective task policy "
    "for creation/resume/restart, compaction that respects the served window and keeps complete "
    "assistant/tool blocks, explicit installer binding and running-backend identity. The product "
    "keeps the owner-gated manual Stop; the batch driver now issues the same explicit Start a user "
    "does. Next: free checks, rebuild, real LIVE acceptance on the new binary, then install and "
    "publish."
)
state["state_machine"] = "RELEASE_BLOCKED_PRODUCT"

fixes = {
    "D01": {
        "status": "FIXED_IN_HARNESS",
        "what": "shared-mode manual_disconnect latch blocked a new chat message",
        "resolution": (
            "The latch is the owner's rule (a Stop lasts until an explicit Start) and is preserved. "
            "The root cause of the six zero-tool tasks was the batch driver: it stopped a Pod "
            "through /compute/stop and then sent the next scenario without Start. "
            "capabilities_gui.ensure_compute now presses the explicit Start first."
        ),
        "evidence": [
            "apps/backend/tests/test_127_demand_latch.py",
            "apps/backend/tests/test_cloud_demand.py::test_a_manual_stop_is_not_undone_by_a_new_chat",
        ],
    },
    "D02": {
        "status": "FIXED",
        "what": "harness stopped a progressing task at 600 s",
        "resolution": (
            "wait_terminal is progress-aware: a real MODEL_RESPONSE/TOOL_RESULT/VERIFY_PASSED/"
            "FILE_CHANGED/COMPACTION extends the observation window; only a lack of progress ends "
            "it, and termination_source=HARNESS is recorded separately from a product terminal state."
        ),
        "evidence": ["artifacts/acceptance-127/live/capabilities_gui.py"],
    },
    "D03": {
        "status": "FIXED",
        "what": "evidence ledger must replace a failed requirement only by the same key",
        "resolution": (
            "EvidenceLedger.ok is per (kind, target); a green re-check retires only its own failure; "
            "CHECK_INVALID/CHECK_REFUSED stay in history but are not requirements; "
            "verification.requirements exposes the current set."
        ),
        "evidence": [
            "apps/backend/app/agent/evidence.py",
            "apps/backend/tests/test_127_agent_core.py",
        ],
    },
    "D04": {
        "status": "FIXED",
        "what": "memory scenario artifact/verdict inconsistency (F05)",
        "resolution": (
            "The memory profile derives its artifact status from its own restart/codename result, so "
            "artifact_check_status and scenario_verdict can no longer disagree."
        ),
        "evidence": ["apps/backend/tests/test_127_acceptance_contract.py"],
    },
    "D05": {
        "status": "FIXED",
        "what": "replay detection needs operation digests, not only ids",
        "resolution": (
            "audit_operations classifies duplicate ids, repeated reads, repeated side effects "
            "(same tool+args+result with no file change between) and legitimate reverifications."
        ),
        "evidence": ["artifacts/acceptance-127/live/scenario_contract.py"],
    },
    "D06": {
        "status": "FIXED",
        "what": "build binding must name the explicit installer and separate product/evidence commits",
        "resolution": (
            "load_build takes an explicit installer (or CANALLA_INSTALLER), checks that it exists and "
            "carries the certified version, and records product_commit separately from the evidence "
            "commit. The gate no longer uses HEAD as the product commit."
        ),
        "evidence": [
            "artifacts/acceptance-127/live/scenario_contract.py",
            "artifacts/acceptance-127/live/rollout_gate.py",
        ],
    },
    "D07": {
        "status": "FIXED",
        "what": "Resume ToolLimits must carry the same effective policy",
        "resolution": (
            "effective_limits in app/tools/policy.py is the single policy used by chat_stream and "
            "continue_task; unlimited lifts search/fetch/page/local/Tor task quotas while keeping "
            "per-operation bounds, depth/candidate bounds and provider rate limits."
        ),
        "evidence": [
            "apps/backend/app/tools/policy.py",
            "apps/backend/app/tools/local/continue_task.py",
            "apps/backend/tests/test_127_effective_limits.py",
        ],
    },
    "D08": {
        "status": "FIXED",
        "what": "compaction may exceed the physical window; tail ordering incomplete",
        "resolution": (
            "summarise honours window_tokens - reserve_tokens, keeps the system message once, "
            "keeps only complete assistant/multi-tool blocks, has no 80-requirement cap, and records "
            "physical_overflow instead of silently truncating the request."
        ),
        "evidence": [
            "apps/backend/app/tools/local/compaction.py",
            "apps/backend/tests/test_127_compaction.py",
        ],
    },
    "D09": {"status": "OPEN", "what": "rollback rehearsal uses text surrogate EXE; rollout defaults are 1.2.7"},
    "D10": {"status": "OPEN", "what": "attachment content has only been proven with mock LLM"},
    "D11": {"status": "NOT_PROVEN", "what": "Tor/Computer Use/toolchain/audit live through the product"},
    "D12": {"status": "BLOCKED_EXTERNAL", "what": "Gateway generation cap not deployed; no server credentials"},
    "D13": {
        "status": "OPEN",
        "what": "the full A01-A33 acceptance matrix is not yet demonstrated on the final binary",
    },
    "D14": {
        "status": "FIXED",
        "what": "evidence did not identify the backend that actually answered",
        "resolution": (
            "/health now publishes the sidecar's non-secret build stamp (version, source digest, exe "
            "hash); every scenario records it and the contract refuses a mismatch."
        ),
        "evidence": [
            "apps/backend/app/packaging.py",
            "apps/backend/app/main.py",
            "artifacts/acceptance-127/live/capabilities_gui.py",
        ],
    },
}
existing = {item["id"]: item for item in state.get("open_defects") or []}
for key, value in fixes.items():
    existing.setdefault(key, {"id": key})
    existing[key].update(value)
state["open_defects"] = [existing[key] for key in sorted(existing)]

# The canonical matrix the owner's directive asks for. Stage and current status are explicit; a
# criterion only becomes PASS when its own evidence is build-bound and independently checked.
matrix = [
    ("A01", "strict acceptance contract", "pre-release engineering", "PROVEN_IN_CODE"),
    ("A02", "autonomous coding", "model-driven LIVE", "NOT_TESTED"),
    ("A03", "research", "model-driven LIVE", "NOT_TESTED"),
    ("A04", "current web search", "real network", "PROVEN_FREE"),
    ("A05", "Tor connection", "native host", "PROVEN_FREE"),
    ("A06", "Tor search through the product", "model-driven LIVE", "NOT_TESTED"),
    ("A07", "Tor browser", "model-driven LIVE", "NOT_TESTED"),
    ("A08", "computer use in a browser", "model-driven LIVE", "NOT_TESTED"),
    ("A09", "computer use in a native Windows app", "native host", "NOT_TESTED"),
    ("A10", "autonomous repair", "model-driven LIVE", "NOT_TESTED"),
    ("A11", "security review", "model-driven LIVE", "NOT_TESTED"),
    ("A12", "12testers.store audit", "real network", "BLOCKED_EXTERNAL"),
    ("A13", "memory across restart", "model-driven LIVE", "NOT_TESTED"),
    ("A14", "context compaction", "model-driven LIVE", "NOT_TESTED"),
    ("A15", "long autonomous task (>30 min)", "model-driven LIVE", "NOT_TESTED"),
    ("A16", "more than 50 necessary tool calls", "model-driven LIVE", "NOT_TESTED"),
    ("A17", "more than 20 files", "model-driven LIVE", "NOT_TESTED"),
    ("A18", "unlimited and Resume", "pre-release engineering", "PROVEN_IN_CODE"),
    ("A19", "standing permissions", "native host", "NOT_TESTED"),
    ("A20", "file access", "native host", "NOT_TESTED"),
    ("A21", "tool provisioning", "model-driven LIVE", "NOT_TESTED"),
    ("A22", "attachment lifecycle", "native host", "PROVEN_FREE"),
    ("A23", "attachment content used by the real model", "model-driven LIVE", "NOT_TESTED"),
    ("A24", "Pause / Stop / Resume", "model-driven LIVE", "NOT_TESTED"),
    ("A25", "LEVEL 7", "model-driven LIVE", "NOT_TESTED"),
    ("A26", "independent GPU lifecycle", "model-driven LIVE", "BLOCKED_EXTERNAL"),
    ("A27", "backup and migration", "pre-release engineering", "PROVEN_FREE"),
    ("A28", "rollback", "native host", "NOT_TESTED"),
    ("A29", "interface and long history", "native host", "NOT_TESTED"),
    ("A30", "installed product", "post-rollout", "NOT_TESTED"),
    ("A31", "publication", "publication", "NOT_TESTED"),
    ("A32", "cleanup", "final cleanup", "NOT_TESTED"),
    ("A33", "VM interactions = 0", "all stages", "PROVEN_BY_POLICY"),
]
state["acceptance_matrix"] = [
    {
        "id": cid,
        "criterion": text,
        "stage": stage,
        "status": status,
        "evidence": "",
    }
    for cid, text, stage, status in matrix
]

state["next_execution_step"] = (
    "Run the free checks (backend pytest, ruff, gateway pytest, vitest, tsc, prettier, vite, "
    "playwright, cargo), rebuild the sidecar/Desktop/NSIS with ALEX_GATEWAY_URL set, sign with the "
    "updater key, run the release gate, then execute the real model-driven acceptance "
    "(level7_gui + capabilities_gui, one Pod), install 1.2.8 over 1.2.7 with a verified backup, "
    "verify the installed product, and publish the v1.2.8 tag."
)

PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print("updated", PATH)
