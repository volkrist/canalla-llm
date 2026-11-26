"""Summarise the supervisor trace: was any restart caused by a health verdict or by a real exit?

``watchdog_restart`` in the desktop is written only from the branch where the owned child really
exited (``try_wait`` returned ``Some``), so every one of them can be attributed. This script does
not judge semantics: it reports, per desktop process, the spawn/ready/restart sequence, the gaps,
and the longest interval a backend stayed up, which is the number the restart loop used to falsify.

    python artifacts/acceptance-127/live/supervisor_trace.py [path-to-supervisor.jsonl]
"""

from __future__ import annotations

import json
import pathlib
import sys
from datetime import datetime, timezone

DEFAULT = (
    pathlib.Path.home()
    / "AppData"
    / "Local"
    / "Temp"
    / "canalla-127-stage"
    / "root"
    / "logs"
    / "supervisor.jsonl"
)
OUT = pathlib.Path(__file__).resolve().parent / "supervisor-trace.json"


def stamp(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="seconds")


def main() -> int:
    path = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    sessions: dict[str, list[dict]] = {}
    for row in rows:
        sessions.setdefault(str(row.get("pid")), []).append(row)

    report: dict = {"trace": str(path), "events": len(rows), "sessions": []}
    for pid, events in sessions.items():
        spawns = [e for e in events if e["kind"] == "spawn"]
        readies = [e for e in events if e["kind"] == "ready"]
        restarts = [e for e in events if e["kind"] == "watchdog_restart"]
        # A ready followed by a restart is a real exit; a ready followed by nothing (or by the next
        # session) is the stable interval. Take the longest ready -> next-exit gap.
        gaps = []
        marks = sorted(
            [("ready", e["utc_ms"]) for e in readies] + [("exit", e["utc_ms"]) for e in restarts],
            key=lambda item: item[1],
        )
        open_ready: int | None = None
        for kind, at in marks:
            if kind == "ready":
                open_ready = at
            elif open_ready is not None:
                gaps.append((at - open_ready) / 1000.0)
                open_ready = None
        report["sessions"].append(
            {
                "desktop_pid": pid,
                "spawns": len(spawns),
                "readies": len(readies),
                "real_child_exits": len(restarts),
                "restart_attempt_counters": [e.get("attempts") for e in restarts],
                "restart_at": [stamp(e["utc_ms"]) for e in restarts],
                "longest_uptime_s": round(max(gaps), 1) if gaps else None,
                "sequence": [
                    {
                        "at": stamp(e["utc_ms"]),
                        "kind": e["kind"],
                        "child_pid": e.get("child_pid"),
                        "ready_in_ms": e.get("elapsed_ms"),
                    }
                    for e in events
                ],
            }
        )
        report["note"] = (
            "watchdog_restart is emitted only after try_wait() reports a real child exit; a health "
            "verdict never writes this event. The restart loop that killed the earlier live run was "
            "a probe-timeout path, and the ready->exit gaps below are what it used to shrink to "
            "about 50 s."
        )

    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        json.dumps(
            [
                {
                    key: row[key]
                    for key in ("desktop_pid", "spawns", "real_child_exits", "longest_uptime_s")
                }
                for row in report["sessions"]
            ],
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
