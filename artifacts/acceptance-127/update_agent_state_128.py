"""Canonical checkpoint update for Canalla 1.2.8 (single source of truth)."""

from __future__ import annotations

import json
from pathlib import Path

PATH = Path("artifacts/agent-state.json")
state = json.loads(PATH.read_text(encoding="utf-8"))

state.update(
    {
        "version": "1.2.8",
        "updated_at": "2026-12-07",
        "head": "cfbcbb15589a090d7101e9c1b85eee54bf482d8b",
        "goal": (
            "Make real Qwen tasks finish COMPLETED, prove the remaining acceptance criteria, "
            "install 1.2.8 and publish it without losing owner data"
        ),
        "phase": (
            "Root-cause pass over the failed model-driven tasks. The final capability batch was "
            "parked with manual_disconnect (0 tool calls) because a manual Stop left a durable "
            "shared-mode latch that a new chat message did not lift. The harness then stopped the "
            "tasks at 600 s. Neither is a model failure; both are being fixed."
        ),
        "state_machine": "RELEASE_BLOCKED_PRODUCT",
        "installed_version": "1.2.7",
        "candidate_version": "1.2.8",
        "product_commit": "a209a638cf992fcee878e425478f35909a1c51ef",
        "repository_head": "cfbcbb15589a090d7101e9c1b85eee54bf482d8b",
        "release_gate_status": (
            "PASS 22/22 for installer a3c153a3… (desktop fd30ae0d…, sidecar 47f159cf…) at "
            "product commit a209a63; log artifacts/release-gate-1.2.8-a209a63.txt"
        ),
        "live_acceptance_status": (
            "FAIL. LEVEL 7 LIVE PASS belongs to desktop 141b9753… (commit c1f27c1), not to the "
            "final artifact. The final capability batch produced STOPPED/WAITING_LLM tasks with "
            "manual_disconnect and 0 calls; research/repair/security were stopped by the harness "
            "at 600 s and computer never reached a terminal state."
        ),
        "production_status": (
            "UNTOUCHED: 1.2.7 installed; 2 users / 56 chats / 135 messages / 31 tasks / 2 "
            "memories; integrity ok; FK 0; alembic 0019"
        ),
        "publication_status": "NOT_PUBLISHED",
        "next_execution_step": (
            "Fix the shared-mode manual-off latch for a new user message, the evidence ledger's "
            "per-requirement identity, and the harness's progress-aware supervision; then rebuild "
            "and run the real model-driven acceptance."
        ),
        "history_note": (
            "The steps below are the 1.2.7 history and keep their original statuses. They are not "
            "evidence for 1.2.8."
        ),
        "money": {
            "balance_usd": "5.1816487123",
            "read_at": "2026-12-06T20:11:12+00:00",
            "pods_active": 0,
            "max_hourly_price_usd": "2.19",
            "session_budget_usd": "3.00",
            "storage_per_hour_usd": "0.009722",
            "volumes": {"US-MO-1": "y92bt25ru8", "US-TX-3": "uwgeaie5b0"},
            "authorization": (
                "whole positive RunPod balance (owner, 26 Nov 2026); no artificial task/series/"
                "reserve caps; one Pod at a time"
            ),
            "session_note": (
                "The $3.00 acceptance session budget is the staging user's own preference, not a "
                "product cap. It may be raised for the long-task run but is not a product limit."
            ),
        },
        "release_artifact": {
            "name": "Canalla LLM_1.2.8_x64-setup.exe",
            "size": 94917220,
            "sha256": "a3c153a35c4c234a798207d518ea1e7204956761d3c3733432c9c398a2c55075",
            "built_from": "a209a638cf992fcee878e425478f35909a1c51ef",
            "desktop_sha256": "fd30ae0d4b23d28ecbf7ffd17c49bf10ac1bb817f40d347855ddd3fa5286eeb4",
            "sidecar_sha256": "47f159cf178cc38306ccdbc845813bb5a512aa40d210ec970a52beb2bcb01625",
            "sidecar_source_digest": "e833d6448b7dd62ff01e10531583bc896ab1adc07fb77f25bb6594b19e082051",
            "updater_key": "9B328EFF111D1FB2",
            "authenticode": "WAIVED_BY_OWNER",
            "release_gate": "PASS 22/22",
            "published": False,
        },
        "open_defects": [
            {"id": "D01", "status": "FIXING", "what": "shared-mode manual_disconnect latch blocks a new chat message"},
            {"id": "D02", "status": "FIXING", "what": "harness stops a progressing task at 600 s"},
            {"id": "D03", "status": "FIXING", "what": "evidence ledger must replace a failed requirement only by the same key"},
            {"id": "D04", "status": "OPEN", "what": "memory scenario artifact/verdict inconsistency (F05)"},
            {"id": "D05", "status": "OPEN", "what": "replay detection needs operation digests, not only ids"},
            {"id": "D06", "status": "OPEN", "what": "build binding must name the explicit installer and separate product/evidence commits"},
            {"id": "D07", "status": "OPEN", "what": "Resume ToolLimits must carry the same effective policy"},
            {"id": "D08", "status": "OPEN", "what": "compaction may exceed the physical window; tail ordering incomplete"},
            {"id": "D09", "status": "OPEN", "what": "rollback rehearsal uses text surrogate EXE; rollout defaults are 1.2.7"},
            {"id": "D10", "status": "OPEN", "what": "attachment content has only been proven with mock LLM"},
            {"id": "D11", "status": "NOT_PROVEN", "what": "Tor/Computer Use/toolchain/audit live through the product"},
            {"id": "D12", "status": "BLOCKED_EXTERNAL", "what": "Gateway generation cap not deployed; no server credentials"},
        ],
    }
)
existing = state.get("steps") or []
state["steps_1_2_7"] = existing
state["steps"] = [
    {
        "id": "D01",
        "name": "Lift the manual-off latch on a new chat message",
        "status": "FIXING",
        "evidence": "app/cloud/demand.py, app/compute/demand.py; regression pending",
    },
    {
        "id": "D02",
        "name": "Progress-aware harness supervision",
        "status": "FIXING",
        "evidence": "artifacts/acceptance-127/live/capabilities_gui.py",
    },
    {
        "id": "D03",
        "name": "Per-requirement evidence identity",
        "status": "FIXING",
        "evidence": "apps/backend/app/agent/evidence.py",
    },
]
PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print("agent-state updated: 1.2.8 /", state["state_machine"])
