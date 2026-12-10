"""Record the live multi-step results with their independent verification.

The task journals come from `product_task.py`; the verdicts are recomputed here from disk and the
hidden expected fixtures. The source digest is the one the live source tree had during the run; the
installed build is a different artifact and is named separately.

    python artifacts/acceptance-127/live/record_live_round.py
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PRIVATE = REPO / "artifacts" / "private" / "prepared"
OUT = HERE / "live-multistep-1.2.12e.json"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "scripts"))

import verify_workspaces as verifier  # noqa: E402
from agent_state import current_source_digest  # noqa: E402


def task(name: str, fallback: str | None = None) -> dict:
    data = json.loads((HERE / name).read_text(encoding="utf-8"))
    row = data.get("task") or {}
    task_id = row.get("id") or data.get("task_id")
    live: dict = {}
    try:
        import httpx

        client = httpx.Client(base_url="http://127.0.0.1:8010", timeout=30)
        token = client.post(
            "/auth/login",
            json={"email": "live-owner-127@example.com", "password": "live-owner-password-127"},
        ).json()["access_token"]
        live = client.get(f"/tasks/{task_id}", headers={"Authorization": "Bearer " + token}).json()
    except Exception:  # noqa: BLE001 - evidence must still be written
        live = {}
    prompt = data.get("prompt")
    if fallback:
        other = json.loads((HERE / fallback).read_text(encoding="utf-8"))
        prompt = prompt or other.get("prompt")
    return {
        "file": name,
        "task_id": task_id,
        "status": live.get("status") or row.get("status"),
        "tool_calls_used": live.get("tool_calls_used"),
        "elapsed_seconds": data.get("elapsed_seconds"),
        "chat_id": data.get("chat_id") or row.get("chat_id"),
        "prompt": prompt,
        "stream_interrupted": data.get("stream_interrupted"),
        "last_error": live.get("last_error"),
    }


def main() -> int:
    source_digest, source_files = current_source_digest()
    session = json.loads((REPO / "artifacts" / "private" / "session.json").read_text(encoding="utf-8"))
    long_plan = dict(verifier.expected()["long"])
    long_plan["root"] = str((PRIVATE / "workspace-long-run").resolve())
    long_check = verifier.verify_long(long_plan)

    expected = json.loads((PRIVATE / "expected-generalise.json").read_text(encoding="utf-8"))
    run = (PRIVATE / "workspace-generalise-run").resolve()
    summary = (run / "summary.md").read_text(encoding="utf-8") if (run / "summary.md").is_file() else ""
    lines = [line.strip() for line in summary.splitlines() if line.strip().startswith("- ")]
    report = json.loads((run / "report.json").read_text(encoding="utf-8")) if (run / "report.json").is_file() else {}
    import hashlib

    def tree(root: Path) -> str:
        digest = hashlib.sha256()
        for path in sorted((root / "sales").rglob("*")):
            if path.is_file():
                digest.update(path.name.encode())
                digest.update(path.read_bytes())
        return digest.hexdigest()

    generalise_check = {
        "summary_lines": len(lines),
        "summary_matches": lines == expected["summary_lines"],
        "report": report,
        "report_matches": report == expected["report"],
        "inputs_unchanged": tree(run) == tree(PRIVATE / "workspace-generalise"),
    }
    generalise_check["ok"] = all(
        [
            generalise_check["summary_matches"],
            generalise_check["report_matches"],
            generalise_check["inputs_unchanged"],
        ]
    )
    evidence = {
        "criterion": "A15/A16/A17 and the generalisation of the multi-step fix, real model",
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": "orcarouter-qwen38-27b-q5km",
        "runtime": "llama.cpp on the paid Pod",
        "pod": {
            "id": session.get("pod_id"),
            "gpu": session.get("gpu"),
            "rate": session.get("rate"),
            "datacenter": session.get("datacenter"),
            "volume": session.get("volume"),
        },
        "source": {
            "source_digest": source_digest,
            "source_files": source_files,
            "installed_build_source_digest": "8ee102b48c3794f557178753a33b4b2bde335c03e15cecdb261393e7f335c0af",
            "note": "the live backend runs the source tree; the installed sidecar predates these commits",
        },
        "tasks": [
            task("long-1.2.12e-resume.json", fallback="long-1.2.12e.json"),
            task("generalise-1.2.12e.json"),
        ],
        "verification": {
            "long": long_check,
            "generalise": generalise_check,
        },
        "history_note": (
            "The 26-file task was first launched with no paired host and waited 45 minutes in "
            "WAITING_DEVICE; that attempt is recorded separately. The same task was then resumed "
            "with the host online and completed."
        ),
        "verdict": "PASS"
        if (
            long_check.get("ok")
            and generalise_check["ok"]
            and all(
                item["status"] == "COMPLETED"
                for item in [
                    task("long-1.2.12e-resume.json", fallback="long-1.2.12e.json"),
                    task("generalise-1.2.12e.json"),
                ]
            )
        )
        else "FAIL",
    }
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in evidence.items() if k != "verification"}, ensure_ascii=False, indent=1))
    print(json.dumps(evidence["verification"], ensure_ascii=False, indent=1))
    return 0 if evidence["verdict"] == "PASS" else 3


if __name__ == "__main__":
    raise SystemExit(main())
