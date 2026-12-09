"""Bind evidence to the run that produced it, never to "the newest task".

The published Tor and attachment evidence once carried the task id of a previous `measurements.csv`
run, because the driver took the first row of the global task list. A task id is a claim about
identity: if the chat does not own that task, the evidence is not evidence.

Three rules, all cheap and all checked here:

* the task must belong to this chat;
* it must have started at or after this run began;
* when several qualify, the newest one wins, and only one is ever returned.

If nothing qualifies the honest answer is `None`, and the caller must fall back to message and
stream identifiers instead of borrowing somebody else's task.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

# Provider clocks and the local clock drift; a task created a few seconds "before" the run is still
# this run's task. The window is small on purpose: it cannot reach a previous turn.
SKEW = timedelta(seconds=30)


def _moment(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    # SQLite stores naive timestamps and the API returns them as-is. Attaching UTC is the product's
    # own convention (rows are written in UTC), and without it the comparison against an aware run
    # start raised TypeError in the middle of a paid run.
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def select_task(tasks, *, chat_id: str, started_at, generation_id: str | None = None, skew: timedelta = SKEW):
    """The one task this run created, or None. Never another chat's task.

    When the caller knows the assistant message that owns the request (`generation_id`), only a
    task carrying that exact id may be returned. Two tasks in one chat are otherwise
    indistinguishable by time alone, and the older heuristic could hand a scenario the newer
    task's evidence or vice versa.
    """
    if not chat_id:
        return None
    rows = [
        row
        for row in tasks or ()
        if isinstance(row, dict) and str(row.get("chat_id") or "") == str(chat_id)
    ]
    if generation_id:
        rows = [row for row in rows if str(row.get("generation_id") or "") == str(generation_id)]
        if not rows:
            # The request is known and it created no LocalTask. Borrowing a different task would
            # attach this run's evidence to somebody else's work.
            return None
        # The assistant message id is unique, so it is a stronger identity than the clock. A
        # task created a moment before the driver's own timestamp is still this request.
        floor = None
    else:
        floor = _moment(started_at)
    candidates = []
    for row in rows:
        started = _moment(row.get("started_at") or row.get("created_at"))
        if floor is not None:
            if started is None or started < floor - skew:
                continue
        candidates.append((started or floor or datetime.min.replace(tzinfo=timezone.utc), row))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[-1][1]


def run_header(*, run_id: str, chat_id: str, started_at) -> dict:
    """The identity a scenario carries, whether or not it creates a task."""
    return {
        "run_id": run_id,
        "chat_id": chat_id,
        "started_at": _moment(started_at).isoformat(timespec="seconds") if _moment(started_at) else None,
    }
