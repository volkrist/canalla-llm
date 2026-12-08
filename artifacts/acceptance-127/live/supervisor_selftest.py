"""Free supervision tests: the observer must not confuse noise, silence or money with completion.

Run:  apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/supervisor_selftest.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import capabilities_gui as cg  # noqa: E402

cg.POLL_SECONDS = 0.005


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class _Client:
    """A product stand-in: a fixed sequence of task details, repeating the last one."""

    def __init__(self, rows, status=None):
        self.rows = rows
        self.index = 0
        self.status = status or {"last_error": None}
        self.posts = []

    def get(self, path, **kwargs):
        if path.startswith("/compute/status"):
            return _Response(self.status)
        row = self.rows[min(self.index, len(self.rows) - 1)]
        self.index += 1
        return _Response(row)

    def post(self, path, **kwargs):
        self.posts.append((path, kwargs))
        return _Response({"status": "STOPPED"})


def _row(status="RUNNING", events=None):
    return {"status": status, "phase": status.lower(), "events": events or [], "tool_calls_used": 0}


def _heartbeat(count):
    return [{"kind": "HEARTBEAT", "payload": {}} for _ in range(count)]


def _tool_result(call_id, error=None, tool="read_file", result="r1"):
    return [
        {"kind": "MODEL_TOOL_CALL", "payload": {"tool_call_id": call_id, "tool": tool}},
        {
            "kind": "TOOL_RESULT",
            "payload": {
                "tool_call_id": call_id,
                "tool": tool,
                "arguments_digest": "a-" + call_id,
                "result_digest": result,
                "error": error,
            },
        },
    ]


def run() -> dict:
    cases = []

    def case(name, ok, detail):
        cases.append({"case": name, "ok": bool(ok), "detail": detail})

    # 1. Heartbeats only: the signature must not move.
    quiet = cg.progress_signature(_row(events=_heartbeat(10)))
    quiet_more = cg.progress_signature(_row(events=_heartbeat(100)))
    case("heartbeat rows are not progress", quiet == quiet_more, {"a": quiet, "b": quiet_more})

    # 2. A real tool result is progress.
    one = cg.progress_signature(_row(events=_tool_result("1")))
    two = cg.progress_signature(_row(events=_tool_result("1") + _tool_result("2")))
    case("a new tool result is progress", one != two, {"one": one, "two": two})

    # 2b. A tool call with no result is not progress, however many ids appear.
    call_only = [{"kind": "MODEL_TOOL_CALL", "payload": {"tool_call_id": str(i), "tool": "read_file"}} for i in range(5)]
    empty = cg.progress_signature(_row(events=call_only))
    baseline = cg.progress_signature(_row())
    case("a tool call without a result is not progress", empty == baseline, {"a": empty, "b": baseline})

    # 3. Repeating the same error is not progress, even under a new call id.
    err_a = cg.progress_signature(_row(events=_tool_result("1", "boom")))
    err_b = cg.progress_signature(
        _row(events=_tool_result("1", "boom") + _tool_result("2", "boom"))
    )
    case("a repeated identical error is not progress", err_a == err_b, {"a": err_a, "b": err_b})

    # 3b. A repeated failed verification of the same target is not progress either.
    def verify(kind, target):
        return [{"kind": kind, "payload": {"target": target}}]

    vf1 = cg.progress_signature(_row(events=verify("VERIFY_FAILED", "a.txt")))
    vf2 = cg.progress_signature(
        _row(events=verify("VERIFY_FAILED", "a.txt") + verify("VERIFY_FAILED", "a.txt"))
    )
    case("a repeated failed verification is not progress", vf1 == vf2, {"a": vf1, "b": vf2})
    vp = cg.progress_signature(
        _row(events=verify("VERIFY_FAILED", "a.txt") + verify("VERIFY_PASSED", "a.txt"))
    )
    case("a verification that passes is progress", vp != vf2, {"failed": vf2, "passed": vp})

    # 4. A completed task is attributed to the product.
    client = _Client([_row("RUNNING"), _row("COMPLETED")])
    detail, termination = cg.wait_terminal(client, "t", None, no_progress_seconds=5)
    case(
        "COMPLETED is attributed to the product",
        termination["termination_source"] == "PRODUCT" and termination["termination_reason"] == "COMPLETED",
        termination,
    )

    # 5. Silence ends the *observation*, not the task.
    client = _Client([_row("RUNNING", _heartbeat(5))])
    detail, termination = cg.wait_terminal(client, "t", None, no_progress_seconds=0.05)
    case(
        "silence ends observation with the executor still alive",
        termination["termination_source"] == "OBSERVER"
        and termination["termination_reason"] == "NO_USEFUL_PROGRESS"
        and termination["executor_continues"] is True,
        termination,
    )

    # 6. A user-granted duration is reported as such, never as a product result.
    client = _Client([_row("RUNNING", _tool_result("1"))])
    detail, termination = cg.wait_terminal(client, "t", 0.02, no_progress_seconds=5)
    case(
        "a user deadline is not a product completion",
        termination["termination_source"] == "USER_DEADLINE" and termination["executor_continues"] is True,
        termination,
    )

    # 7. An exhausted financial session stops gracefully and reports the real reason.
    client = _Client([_row("RUNNING", _tool_result("1"))], status={"last_error": "price_limit"})
    detail, termination = cg.wait_terminal(client, "t", None, watchdog=cg.FinanceWatchdog(client, every_seconds=0))
    case(
        "finance exhaustion is typed and requests a graceful stop",
        termination["termination_source"] == "FINANCE"
        and termination["termination_reason"] == "price_limit"
        and bool(client.posts),
        {"termination": termination, "posts": client.posts},
    )

    # 8. No fixed wall-clock cap exists in the supervisor.
    import inspect

    supervisor_source = inspect.getsource(cg.wait_terminal)
    case(
        "no arbitrary LIVE window remains",
        "LIVE_WINDOW_SECONDS" not in Path(cg.__file__).read_text(encoding="utf-8")
        and "while time.time() < deadline" not in supervisor_source,
        {},
    )
    ok = all(row["ok"] for row in cases)
    return {"cases": cases, "ok": ok}


if __name__ == "__main__":
    result = run()
    text = json.dumps(result, ensure_ascii=False, indent=1)
    (HERE / "supervisor-selftest.json").write_text(text, encoding="utf-8")
    print(text)
    raise SystemExit(0 if result["ok"] else 1)
