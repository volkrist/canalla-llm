"""Update the acceptance queue rows whose evidence this session produced or corrected.

Only the rows named here change; every other row keeps its recorded status and evidence. The matrix
script then derives the gate from the queue, so this is the single edit point.

    python artifacts/acceptance-127/live/update-queue-1.2.12.py
"""

from __future__ import annotations

import json
import pathlib

REPO = pathlib.Path(__file__).resolve().parents[3]
QUEUE = REPO / "artifacts" / "execution-queue.json"

UPDATES = {
    "A14": {
        "evidence_type": "MODEL_DRIVEN",
        "evidence": [
            "artifacts/acceptance-127/live/product-task-compaction.json",
            "artifacts/acceptance-127/live/compaction-completed-1.2.12.json",
            "apps/backend/tests/test_127_compaction.py",
            "apps/backend/tests/test_127_working_set.py",
        ],
    },
    "A21": {
        "evidence": [
            "artifacts/acceptance-127/live/provisioning-1.2.12b.json",
            "artifacts/acceptance-127/live/window2-evidence.json",
            "artifacts/acceptance-127/live/qr-a21-decode-1.2.12.json",
        ],
    },
    "A23": {
        "evidence_type": "MODEL_DRIVEN",
        "evidence": [
            "artifacts/acceptance-127/live/attachment-live.json",
            "artifacts/acceptance-127/live/attachments-completed-1.2.12.json",
            "artifacts/acceptance-127/live/attachments-live-1.2.12.json",
            "apps/backend/tests/test_127_obligations_adversarial.py",
        ],
    },
    "A24": {
        "evidence": [
            "artifacts/acceptance-127/live/pause-resume-1.2.12b.json",
            "artifacts/acceptance-127/live/window2-evidence.json",
            "artifacts/acceptance-127/live/pause-resume-journal-1.2.12.json",
            "artifacts/acceptance-127/live/recover-pause-journal.py",
        ],
    },
    "A19": {
        "status": "VERIFIED",
        "evidence_type": "NATIVE_HOST",
        "evidence": [
            "artifacts/acceptance-127/live/permissions-task-e2e.json",
            "artifacts/acceptance-127/live/a19-permission-restart.json",
            "artifacts/acceptance-127/live/a19_permission_restart.py",
            "apps/backend/tests/test_127_permissions.py",
        ],
    },
    "A27": {
        "evidence": [
            "artifacts/acceptance-127/live/a27-data-integrity.json",
            "artifacts/acceptance-127/live/a27_data_integrity.py",
            "artifacts/acceptance-127/live/backup-migration-evidence.json",
            "artifacts/acceptance-127/install-1.2.11/install-result.json",
        ],
    },
    "A28": {
        "evidence": [
            "artifacts/acceptance-127/live/a28-cross-version-rollback.json",
            "artifacts/acceptance-127/live/a28_cross_version_rollback.py",
            "artifacts/acceptance-127/live/a28-staging-rollback.json",
        ],
    },
    "A13": {
        "status": "VERIFIED",
        "evidence_type": "MODEL_DRIVEN",
        "evidence": [
            "artifacts/acceptance-127/live/memory-live-1.2.12b.json",
            "artifacts/acceptance-127/live/memory-two-projects-1.2.12.json",
            "artifacts/acceptance-127/live/memory_two_projects_live.py",
            "apps/backend/tests/test_127_memory_scope.py",
        ],
    },
    "A14": {
        "status": "VERIFIED",
        "evidence_type": "MODEL_DRIVEN",
        "evidence": [
            "artifacts/acceptance-127/live/live-multistep-1.2.12e.json",
            "artifacts/acceptance-127/live/long-1.2.12e-resume.json",
            "artifacts/acceptance-127/live/product-task-compaction.json",
            "apps/backend/tests/test_127_compaction.py",
            "apps/backend/tests/test_127_working_set.py",
        ],
    },
    "A15": {
        "status": "TESTING",
        "evidence": ["artifacts/acceptance-127/live/live-multistep-1.2.12e.json"],
        "blocking_reason": (
            "The 26-file task completed in 407 s and the generalisation in 181 s; the owner's "
            "criterion is more than 30 minutes of natural work, and these efficient runs do not "
            "meet it. No artificial padding was added."
        ),
    },
    "A16": {
        "status": "TESTING",
        "evidence": ["artifacts/acceptance-127/live/live-multistep-1.2.12e.json"],
        "blocking_reason": (
            "The two completed tasks used 21 and 20 necessary tool calls; the criterion asks for "
            "more than 50, and the calls were not duplicated to reach it."
        ),
    },
    "A17": {
        "status": "TESTING",
        "evidence_type": "MODEL_DRIVEN",
        "evidence": [
            "artifacts/acceptance-127/live/live-multistep-1.2.12e.json",
            "artifacts/acceptance-127/live/long-1.2.12e-resume.json",
            "artifacts/acceptance-127/live/live-window-1.2.12f.json",
        ],
        "blocking_reason": (
            "The live run processed 26 files and was model-driven, but its source digest "
            "(dcd27530) predates the last obligation fixes; the strict matrix keeps the claim "
            "PARTIAL until a run on the current source or an applicability proof exists."
        ),
    },
    "A25": {
        "status": "TESTING",
        "evidence": [
            "artifacts/acceptance-127/live/level7-restart-1.2.12e.json",
            "artifacts/acceptance-127/live/long-1.2.12e-l7c-resume.json",
            "artifacts/acceptance-127/live/long-1.2.12e-l7e-resume.json",
            "artifacts/acceptance-127/live/live-window-1.2.12f.json",
        ],
        "blocking_reason": (
            "Restart and resume are real: the same task id continued with new model responses "
            "and tool calls after the backend listener was replaced, twice in this window. No run "
            "produced all requested artifacts correctly, so the criterion is not closed."
        ),
    },
    "A31": {
        "status": "TESTING",
        "evidence_type": "PUBLICATION",
        "evidence": [
            "artifacts/acceptance-127/live/updater-signing-blocker-1.2.12.json",
            "artifacts/acceptance-127/live/updater-manifest-validation-1.2.12.txt",
            "artifacts/acceptance-127/live/updater-probe-1.2.11.json",
            "artifacts/acceptance-127/release-manifest-1.2.12.json",
            "artifacts/build-1.2.12-production.log",
        ],
        "blocking_reason": (
            "Production signing is recovered and the signed installer passes the artifact gate "
            "(key 9B328EFF111D1FB2, 8/8 steps). The staged update feed and the real updater "
            "chain from a previously published client have not been exercised yet, so the "
            "candidate is not published."
        ),
    },
    "A26": {
        "status": "TESTING",
        "evidence": [
            "artifacts/acceptance-127/live/live-window-1.2.12e.json",
            "artifacts/acceptance-127/live/a26-deployment.json",
            "artifacts/acceptance-127/live/a26-controller-free.json",
            "artifacts/acceptance-127/live/a26-remote-controller.json",
            "artifacts/acceptance-127/live/a26-watchdog.json",
            "artifacts/acceptance-127/live/alloc-intent-selftest.txt",
            "apps/backend/tests/test_127_lease_controller.py",
            "apps/backend/tests/test_127_lease_reconciliation.py",
            "apps/backend/tests/test_127_waiting_device_budget.py",
            "apps/backend/tests/test_127_allocation_intent.py",
            "scripts/canalla-lease-watchdog.py",
        ],
        "blocking_reason": (
            "The allocation intent and ownership were exercised live again (intent 12:13:45, "
            "Pod 12:13:47, lease 12:13:48, provider ABSENT after stop). The 60-second paid "
            "WAITING_DEVICE guard and the late-Pod reconciliation have free adversarial tests "
            "but no live missing-host scenario, so the criterion is not closed."
        ),
    },
    "A30": {
        "status": "TESTING",
        "evidence": [
            "artifacts/acceptance-127/live/installed-1.2.12-verification.json",
            "artifacts/acceptance-127/rollout-apply-1.2.12.json",
            "artifacts/acceptance-127/rollout-check.json",
        ],
        "blocking_reason": (
            "The installed 1.2.12 build (source digest 8ee102b4) was verified, but the current "
            "candidate (96a4c43) is not installed. A30 is about the candidate actually installed, "
            "so the historical install is evidence for the old build only."
        ),
    },
    "A02": {"blocking_reason": ""},
    "A10": {"blocking_reason": ""},
    "A11": {"blocking_reason": ""},
    "A21": {"blocking_reason": ""},
    "A08": {
        "blocking_reason": (
            "No model-driven Browser Computer Use scenario has been executed on this source. The "
            "browser runtime is present; the live scenario is queued after the free preflight."
        ),
    },
}


def main() -> int:
    queue = json.loads(QUEUE.read_text(encoding="utf-8"))
    changed = []
    for row in queue.get("tasks") or []:
        update = UPDATES.get(str(row.get("id")))
        if not update:
            continue
        row.update(update)
        changed.append(row["id"])
    QUEUE.write_text(json.dumps(queue, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"changed": changed}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
