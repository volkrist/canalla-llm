"""Final canonical state: the artifact passed LIVE, production is 1.2.8, publication next."""

from __future__ import annotations

import json
from pathlib import Path

PATH = Path("artifacts/agent-state.json")
state = json.loads(PATH.read_text(encoding="utf-8"))

state["updated_at"] = "2026-12-07"
state["installed_version"] = "1.2.8"
state["candidate_version"] = "1.2.8"
state["product_commit"] = "a3c00aab7f772a85211036da84c4f4331119b349"
state["release_gate_status"] = (
    "PASS 22/22 for installer 60bd31f7… (desktop 1fce3b26…, sidecar e1ca935c…) at product "
    "commit a3c00aa; log artifacts/release-gate-1.2.8-a3c00aa.txt"
)
state["live_acceptance_status"] = (
    "PASS on the final artifact: LEVEL 7 all 11 checks (same Pod adopted, same task id, new "
    "responses/tools/ids, pytest passed, evidence_ok, exactly one COMPLETED) and all five "
    "capabilities COMPLETED with independent evidence (research, repair, security, computer, "
    "memory). Evidence bound to desktop 1fce3b26…, sidecar e1ca935c…, source digest 81a95f18…, "
    "commit a3c00aa."
)
state["production_status"] = (
    "1.2.8 INSTALLED by the gated rollout (verdict UPGRADED): installer 60bd31f7… verified, fresh "
    "verified pre-upgrade snapshot, installed desktop 38cb9348… differs from the compiled desktop "
    "by exactly 3 Win32-resource bytes (Tauri bundle patch), the installed sidecar is the certified "
    "e1ca935c…; /health version 1.2.8; DB integrity ok, FK 0, alembic 0019; counts and content "
    "digests unchanged (2 users / 56 chats / 135 messages / 2 memories / 1 project); Start Menu "
    "and Desktop shortcuts present."
)
state["publication_status"] = "PENDING_TAG_v1.2.8"
state["state_machine"] = "PRODUCTION_VERIFIED"

status = {
    "A01": ("PROVEN_IN_CODE", "strict contract + 46 negative/positive regressions", "apps/backend/tests/test_127_acceptance_contract.py"),
    "A02": ("PASS", "repair COMPLETED, pytest 3 passed, patch_file", "artifacts/acceptance-127/live/capabilities-live.json"),
    "A03": ("PASS", "research COMPLETED, deep_research + 10 fetches, 2 deliverables", "artifacts/acceptance-127/live/capabilities-live.json"),
    "A04": ("PARTIAL", "search probe 2/3: FastAPI release tag and NVD applicability pass; Python 3.13 typed no_relevant_results (Bing RSS not query-specific, GitHub API rate-limited)", "artifacts/acceptance-127/live/search-live.json"),
    "A05": ("PROVEN_FREE", "real SOCKS5h bootstrap and onion fetch", "artifacts/acceptance-127/live/tor-live.json"),
    "A06": ("NOT_TESTED", "no model-driven Tor search on the final artifact", ""),
    "A07": ("NOT_TESTED", "no model-driven Tor Browser on the final artifact", ""),
    "A08": ("PASS", "computer task COMPLETED via browser_gui (14 calls), 8 screenshots + observed.json", "artifacts/acceptance-127/live/capabilities-live.json"),
    "A09": ("NOT_TESTED", "native Windows application GUI not driven by the model", ""),
    "A10": ("PASS", "repair COMPLETED, real pytest", "artifacts/acceptance-127/live/capabilities-live.json"),
    "A11": ("PASS", "security COMPLETED, fixed SQL/secret, report, py_compile", "artifacts/acceptance-127/live/capabilities-live.json"),
    "A12": ("PARTIAL", "operator-assisted source audit: 311 files, 6 findings, 75 OSV advisories; model-driven attempt STOPPED by the 40-minute window after 109 calls", "artifacts/audit-12testers/report.md"),
    "A13": ("PASS", "memory survived a forced backend restart and answered the codename", "artifacts/acceptance-127/live/capabilities-live.json"),
    "A14": ("NOT_TESTED", "no LIVE compaction on the final artifact", ""),
    "A15": ("NOT_TESTED", "no >30-minute single task on the final artifact", ""),
    "A16": ("NOT_TESTED", "no >50-necessary-call task on the final artifact (the audit reached 109 calls but was not completed)", ""),
    "A17": ("NOT_TESTED", "no >20-file task on the final artifact", ""),
    "A18": ("PROVEN_IN_CODE", "one effective policy for creation/resume/restart; 5 regressions", "apps/backend/tests/test_127_effective_limits.py"),
    "A19": ("NOT_TESTED", "standing permission categories not exercised end-to-end", ""),
    "A20": ("NOT_TESTED", "production workspace access modes not exercised", ""),
    "A21": ("NOT_TESTED", "no model-driven tool provisioning on the final artifact", ""),
    "A22": ("PROVEN_FREE", "native attach probe ok, 20 cycles", "artifacts/acceptance-127/live/attach-probe.json"),
    "A23": ("NOT_TESTED", "attachment content with the real model not run", ""),
    "A24": ("PARTIAL", "backend kill + resume proven (LEVEL 7); user Pause/Stop not in that run", "artifacts/acceptance-127/live/level7-live.json"),
    "A25": ("PASS", "LEVEL 7 all 11 checks on the final artifact", "artifacts/acceptance-127/live/level7-live.json"),
    "A26": ("BLOCKED_EXTERNAL", "Gateway generation cap not deployed; no server credentials; direct-mode Pod is stopped on Quit and by the idle policy", ""),
    "A27": ("PROVEN_FREE", "pre-upgrade snapshot created and verified by Apply; backup suite green", "artifacts/acceptance-127/rollout-apply.json"),
    "A28": ("PASS", "real rollback: installed_exe_hash_mismatch restored real 1.2.7 binaries and DB (health 1.2.7); rehearsal with real PE + real DB + restored sidecar health", "artifacts/acceptance-127/staging/rollback-rehearsal.json"),
    "A29": ("NOT_TESTED", "1000+ event history and composer interactions not re-run on the installed build", ""),
    "A30": ("PASS", "1.2.8 installed, /health 1.2.8, data preserved, shortcuts", "artifacts/acceptance-127/rollout-apply.json"),
    "A31": ("PENDING", "tag and publish v1.2.8", ""),
    "A32": ("PENDING", "final cleanup after publication", ""),
    "A33": ("PROVEN_BY_POLICY", "no VM tool was started or queried", "docs/AI-HANDOFF.md"),
}
for item in state["acceptance_matrix"]:
    if item["id"] in status:
        item["status"], item["evidence"], path = status[item["id"]][0], status[item["id"]][1], status[item["id"]][2]
        item["evidence_path"] = path

for defect in state["open_defects"]:
    if defect["id"] == "D10":
        defect["status"] = "NOT_TESTED"
        defect["what"] = "attachment content with the real model was not exercised; the native panel lifecycle is proven"
    if defect["id"] == "D11":
        defect["what"] = (
            "Tor search/browser, native Windows Computer Use, tool provisioning, long task, "
            "LLM attachments and the full model-driven audit remain not tested on the final artifact"
        )
    if defect["id"] == "D13":
        defect["status"] = "PARTIAL"
        defect["what"] = (
            "A01-A33: core acceptance (A02/A03/A08/A10/A11/A13/A25/A28/A30) passes on the final "
            "artifact; A04/A12/A24 are PARTIAL; the remaining LIVE criteria are listed as NOT_TESTED"
        )

state["next_execution_step"] = (
    "Tag v1.2.8, push the branch and tag, update publication_status, write the final report "
    "(md+html) to the Desktop and artifacts/reports, commit the evidence, and clean the temporary "
    "staging trees (keep the evidence files)."
)

PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print("updated", PATH)
