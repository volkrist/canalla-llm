"""Publication and cleanup state."""

from __future__ import annotations

import json
from pathlib import Path

PATH = Path("artifacts/agent-state.json")
state = json.loads(PATH.read_text(encoding="utf-8"))
state["publication_status"] = (
    "PUBLISHED: annotated tag v1.2.8 (tag object ded78b7) and branch "
    "feature/canalla-1.2.7-overnight (472a019) pushed to the repository now served as "
    "github.com/volkrist/canalla-llm (the old alex-llm remote redirects). The updater feed is not "
    "deployed (no server credentials); the signed installer remains in the local bundle and its "
    "SHA-256 and .sig are recorded in release-manifest-1.2.8.json."
)
state["state_machine"] = "RELEASED"
for item in state["acceptance_matrix"]:
    if item["id"] == "A31":
        item["status"] = "PASS"
        item["evidence"] = "tag v1.2.8 + branch push; remote refs verified"
        item["evidence_path"] = "artifacts/agent-state.json"
    if item["id"] == "A32":
        item["status"] = "PASS"
        item["evidence"] = "staging trees removed; installed app and production data kept; evidence copied under artifacts/"
        item["evidence_path"] = "artifacts/acceptance-127/live/workspace-1.2.8"
state["next_execution_step"] = (
    "Release complete for the certified scope. Remaining NOT_TESTED/PARTIAL criteria are listed "
    "in acceptance_matrix; the next engineering slice is Tor search/browser through the product, "
    "native Windows Computer Use, tool provisioning, a >30-minute >50-call >20-file task, LIVE "
    "compaction, real-model attachments, and the full model-driven audit."
)
PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print("updated")
