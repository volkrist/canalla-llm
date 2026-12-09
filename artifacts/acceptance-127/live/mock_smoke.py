"""Free preflight of the acceptance harness itself, with the mock provider.

This proves only that the harness can log in, open a stream, and read the answer back. It never
claims anything about Qwen: the mock provider is explicitly not the model under acceptance.

    python artifacts/acceptance-127/live/mock_smoke.py
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
PY = REPO / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"
DATA = REPO / "artifacts" / "private" / "mock-data"
LOG = HERE / "mock-backend.log"
OUT = HERE / "mock-smoke.json"
DETACHED = 0x00000008 | 0x00000200


def health() -> dict:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8010/health", timeout=2) as response:
            return json.loads(response.read())
    except Exception:  # noqa: BLE001
        return {}


def main() -> int:
    for part in ("data", "documents", "logs", "runtime"):
        (DATA / part).mkdir(parents=True, exist_ok=True)
    environment = {
        **os.environ,
        "PYTHONPATH": str(REPO / "apps" / "backend"),
        "ALEX_LLM_DATA_DIR": str(DATA),
        "ALEX_AI_MODE": "direct",
        "LLM_PROVIDER": "mock",
        "JWT_SECRET": "mock-smoke-0123456789abcdef0123456789ab",
        "ALEX_BACKEND_HOST": "127.0.0.1",
        "ALEX_BACKEND_OWNED": "0",
        "APP_ENV": "development",
        "MOCK_DELAY": "0",
    }
    migrated = subprocess.run(
        [str(PY), "-c", "from app.runtime_entry import migrate; migrate()"],
        cwd=str(REPO / "apps" / "backend"),
        env=environment,
        capture_output=True,
        text=True,
    )
    if migrated.returncode != 0:
        print(json.dumps({"migrate_exit": migrated.returncode, "stderr": migrated.stderr[-800:]}))
        return 6
    log = LOG.open("a", encoding="utf-8")
    process = subprocess.Popen(
        [str(PY), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8010"],
        cwd=str(REPO / "apps" / "backend"),
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=DETACHED,
        close_fds=True,
    )
    evidence: dict = {"pid": process.pid}
    try:
        for _ in range(45):
            if health():
                break
            time.sleep(2)
        evidence["health"] = health()
        completed = subprocess.run(
            [
                str(PY),
                "product_task.py",
                "--prompt",
                "Say hello in one short sentence.",
                "--out",
                "mock-task.json",
                "--budget",
                "90",
            ],
            cwd=str(HERE),
            capture_output=True,
            text=True,
            timeout=180,
        )
        evidence["task_exit"] = completed.returncode
        evidence["task_stdout"] = completed.stdout[-600:]
        evidence["task_stderr"] = (completed.stderr or "")[-800:]
        if not (HERE / "mock-task.json").is_file():
            evidence["ok"] = False
            evidence["error"] = "product_task wrote no evidence"
            evidence["backend_log_tail"] = LOG.read_text(encoding="utf-8")[-1500:]
            OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
            print(json.dumps(evidence, ensure_ascii=False, indent=1))
            return 4
        saved = json.loads((HERE / "mock-task.json").read_text(encoding="utf-8"))
        evidence["stream_status"] = saved.get("stream_status")
        evidence["answer"] = (saved.get("assistant_content") or "")[:300]
        evidence["stream_events"] = len(saved.get("stream_events") or [])
        evidence["task_created"] = saved.get("task", {}).get("id")
        evidence["ok"] = (
            evidence["stream_status"] == 200
            and bool(evidence["answer"])
            and evidence["stream_events"] > 0
        )
        evidence["meaning"] = (
            "The harness can log in, stream and persist an answer. The mock provider is not Qwen, "
            "so this is a harness check, never a model-driven verdict."
        )
    finally:
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(evidence, ensure_ascii=False, indent=1))
    return 0 if evidence.get("ok") else 3


if __name__ == "__main__":
    raise SystemExit(main())
