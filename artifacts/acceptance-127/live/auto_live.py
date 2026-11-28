"""One executor for the paid window: wait read-only, prove the gate, then run LEVEL 7.

The provider's stock appears in short windows, and the gate (`make_armed` + `golive`) has to be
evaluated in the same moment as the booking decision. This loop is the only process that may act:

1. every 15 s it regenerates the ARMED manifest (which refuses to arm without a bookable candidate
   inside the $2.19 ceiling) and asks `golive` for GO;
2. on GO it relaunches the isolated staging window against the real model, starts the harness
   through `start-live.ps1` (which binds the watchdog to the runner's real PID) and waits for the
   verdict in level7-live.json;
3. it never creates, stops or deletes anything itself, and it records every pass.

    python artifacts/acceptance-127/live/auto_live.py --minutes 180
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PY = REPO / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"
LOG = HERE / "auto-live.log"
OUT = HERE / "auto-live.json"
LIVE = HERE / "level7-live.json"


def log(message: str) -> None:
    line = f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {message}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def json_of(script: str, *arguments: str) -> dict:
    result = subprocess.run(
        [str(PY), str(HERE / script), *arguments],
        cwd=HERE,
        capture_output=True,
        text=True,
        timeout=300,
    )
    text = result.stdout.strip()
    start = text.find("{")
    if start < 0:
        raise ValueError(f"{script}: no JSON in stdout ({text[-300:]})")
    return json.loads(text[start:])


def staging_health() -> dict | None:
    try:
        return httpx.get("http://127.0.0.1:8000/health", timeout=5).json()
    except httpx.HTTPError:
        return None


def wait_health(seconds: int = 90) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        body = staging_health()
        if body and body.get("status") == "ok" and body.get("version") == "1.2.7":
            return True
        time.sleep(2)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=180)
    parser.add_argument("--every", type=float, default=15)
    args = parser.parse_args()

    passes: list[dict] = []
    deadline = time.time() + args.minutes * 60
    log(f"start minutes={args.minutes} every={args.every}")
    while time.time() < deadline:
        entry: dict = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        try:
            armed = json_of("make_armed.py")
            entry["armed"] = armed.get("armed")
            entry["blockers"] = armed.get("blockers")
            if not armed.get("armed"):
                passes.append(entry)
                OUT.write_text(json.dumps({"passes": passes}, ensure_ascii=False, indent=1), encoding="utf-8")
                time.sleep(args.every)
                continue
            gate = json_of("golive.py", "--minutes", "20")
            entry["golive"] = gate.get("verdict")
            entry["cheapest"] = gate.get("cheapest_compatible")
            entry["budget"] = gate.get("budget")
            if gate.get("verdict") != "GO":
                entry["reasons"] = gate.get("reasons")
                passes.append(entry)
                OUT.write_text(json.dumps({"passes": passes}, ensure_ascii=False, indent=1), encoding="utf-8")
                time.sleep(args.every)
                continue

            log(f"GO {json_of('golive.py', '--minutes', '20').get('cheapest_compatible')}")
            entry["stage"] = "relaunch"
            passes.append(entry)
            OUT.write_text(json.dumps({"passes": passes}, ensure_ascii=False, indent=1), encoding="utf-8")

            # The staged window must run the release binary under test, not an older copy.
            stage = Path.home() / "AppData" / "Local" / "Temp" / "canalla-127-stage"
            release = REPO / "apps" / "desktop" / "src-tauri" / "target" / "release" / "alex-llm.exe"
            (stage / "alex-llm.exe").write_bytes(release.read_bytes())
            launched = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(REPO / "artifacts" / "acceptance-127" / "staging" / "launch-stage.ps1"),
                    "-Live",
                ],
                capture_output=True,
                text=True,
                timeout=180,
                cwd=str(REPO),
            )
            log(f"stage relaunch rc={launched.returncode} {launched.stdout.strip()[:120]}")
            if not wait_health(120):
                log("staging never became healthy; backing off")
                time.sleep(args.every)
                continue

            started = time.time()
            runner = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(HERE / "start-live.ps1"),
                    "-Script",
                    "level7_gui.py",
                    "-Minutes",
                    "120",
                ],
                capture_output=True,
                text=True,
                timeout=180,
            )
            log(f"runner start rc={runner.returncode} {runner.stdout.strip()[:200]}")
            entry["runner"] = (runner.stdout or "").strip()[:200]

            verdict = None
            wait_deadline = time.time() + 45 * 60
            while time.time() < wait_deadline:
                time.sleep(15)
                if LIVE.exists() and LIVE.stat().st_mtime > started:
                    try:
                        verdict = json.loads(LIVE.read_text(encoding="utf-8")).get("verdict")
                    except ValueError:
                        verdict = None
                    if verdict:
                        break
            entry["verdict"] = verdict
            passes.append(entry)
            OUT.write_text(
                json.dumps({"passes": passes, "verdict": verdict}, ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
            log(f"verdict={verdict}")
            return 0 if verdict == "PASS" else 1
        except Exception as error:  # noqa: BLE001 - one bad pass must not stop the wait
            entry["error"] = f"{type(error).__name__}: {error}"[:300]
            passes.append(entry)
            OUT.write_text(json.dumps({"passes": passes}, ensure_ascii=False, indent=1), encoding="utf-8")
            log(f"pass failed {entry['error']}")
            time.sleep(args.every)

    log("deadline reached without GO")
    OUT.write_text(json.dumps({"passes": passes, "verdict": "NO_GO"}, ensure_ascii=False, indent=1), encoding="utf-8")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
