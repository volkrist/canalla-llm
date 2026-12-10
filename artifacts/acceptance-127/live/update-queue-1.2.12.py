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
    "A26": {
        "status": "TESTING",
        "evidence": [
            "artifacts/acceptance-127/live/a26-remote-controller.json",
            "artifacts/acceptance-127/live/a26-controller-free.json",
            "artifacts/acceptance-127/live/a26-watchdog.json",
            "artifacts/acceptance-127/live/alloc-intent-selftest.txt",
            "apps/backend/tests/test_127_lease_controller.py",
            "apps/backend/tests/test_127_allocation_intent.py",
            "scripts/canalla-lease-watchdog.py",
        ],
        "blocking_reason": (
            "The allocation-intent, ownership and keeper fixes are proven by the deterministic "
            "controller and client tests; the Gateway controller has not yet been redeployed, so "
            "the deployed build still runs the pre-intent lifecycle."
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
