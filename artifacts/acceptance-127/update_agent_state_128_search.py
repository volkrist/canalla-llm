"""Second canonical-state update: rollback rehearsal, tightened search, matrix evidence."""

from __future__ import annotations

import json
from pathlib import Path

PATH = Path("artifacts/agent-state.json")
state = json.loads(PATH.read_text(encoding="utf-8"))

status = {
    "A04": (
        "PARTIAL",
        "search-live.json: FastAPI -> /releases/tag/0.165.2 with release notes; urllib3 -> "
        "NVD CVE-2026-44431 with applicability stated; Python 3.13 -> typed "
        "no_relevant_results because Bing RSS is not query-specific here and the GitHub API "
        "answered 403 (shared-IP rate limit). No false PASS.",
        "artifacts/acceptance-127/live/search-live.json",
    ),
    "A05": ("PROVEN_FREE", "tor_probe.py: real SOCKS5h bootstrap and onion fetch", "artifacts/acceptance-127/live/tor-live.json"),
    "A18": (
        "PROVEN_IN_CODE",
        "effective_limits is the single policy for creation/resume/restart; 5 regressions",
        "apps/backend/tests/test_127_effective_limits.py",
    ),
    "A22": ("PROVEN_FREE", "native attach probe: ok, 20 cycles, 0 failures", "artifacts/acceptance-127/live/attach-probe.json"),
    "A27": ("PROVEN_FREE", "WAL-consistent snapshot + verified restore", "artifacts/acceptance-127/staging/rollback-rehearsal.json"),
    "A28": (
        "PROVEN_FREE",
        "real PE binaries, real-schema DB, restored sidecar answers /health 1.2.7",
        "artifacts/acceptance-127/staging/rollback-rehearsal.json",
    ),
    "A33": ("PROVEN_BY_POLICY", "no virtualization tool was started or queried", "docs/AI-HANDOFF.md"),
}
for item in state["acceptance_matrix"]:
    if item["id"] in status:
        item["status"], item["evidence"], path = status[item["id"]][0], status[item["id"]][1], status[item["id"]][2]
        item["evidence_path"] = path

for defect in state["open_defects"]:
    if defect["id"] == "D09":
        defect.update(
            {
                "status": "FIXED",
                "resolution": (
                    "rollout-1.2.7.ps1 takes a release manifest, selects the rollback point by "
                    "installed version and verified hashes, creates a fresh verified point before "
                    "Apply and fails closed; rollback-rehearsal.ps1 restores real PE binaries and a "
                    "real-schema WAL-consistent database, then launches the restored sidecar and "
                    "checks its own /health version."
                ),
                "evidence": [
                    "artifacts/acceptance-127/rollout-1.2.7.ps1",
                    "artifacts/acceptance-127/staging/rollback-rehearsal.ps1",
                    "artifacts/acceptance-127/staging/rollback-rehearsal.json",
                ],
            }
        )
    if defect["id"] == "D11":
        defect["what"] = (
            "Tor search/browser, native Windows Computer Use, toolchain provisioning, long task, "
            "attachments-with-real-model, audit still need model-driven LIVE proof"
        )

state["next_execution_step"] = (
    "Free checks are green; rebuild the sidecar/Desktop/NSIS with "
    "ALEX_GATEWAY_URL=https://gateway.12testers.store, sign with the updater key, run the "
    "release gate with an explicit release manifest, then run LEVEL 7 and the capability batch "
    "on the new binary (one Pod), install 1.2.8 with a verified pre-upgrade snapshot, verify the "
    "installed product, publish v1.2.8 and clean up."
)

PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print("updated", PATH)
