"""Evidence must belong to the run that produced it.

The published Tor and PDF evidence carried the task id of an earlier `measurements.csv` run. The
cause was a driver that took the newest task globally. These cases are the regression: a task from
another chat, a task from an earlier turn, and no task at all must never be reported as this run's.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "artifacts" / "acceptance-127" / "live"))

from evidence_scope import run_header, select_task  # noqa: E402

NOW = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)


def _task(task_id: str, chat_id: str, minutes_ago: float = 0, generation_id: str | None = None) -> dict:
    return {
        "id": task_id,
        "chat_id": chat_id,
        "generation_id": generation_id,
        "started_at": (NOW - timedelta(minutes=minutes_ago)).isoformat(),
        "title": task_id,
    }


def test_a_task_from_another_chat_is_never_returned():
    tasks = [_task("other-chat-task", "chat-A", 1), _task("mine", "chat-B", 0)]
    assert select_task(tasks, chat_id="chat-B", started_at=NOW)["id"] == "mine"
    # The old bug: the newest row of the global list, which was chat A's.
    assert select_task([tasks[0]], chat_id="chat-B", started_at=NOW) is None


def test_a_task_from_an_earlier_turn_is_not_this_run():
    old = _task("yesterday", "chat-B", minutes_ago=18 * 60)
    assert select_task([old], chat_id="chat-B", started_at=NOW) is None


def test_the_newest_task_of_this_run_wins():
    tasks = [_task("first", "chat-B", 3), _task("second", "chat-B", 0)]
    assert select_task(tasks, chat_id="chat-B", started_at=NOW)["id"] == "second"


def test_a_chat_without_a_task_returns_none():
    assert select_task([], chat_id="chat-C", started_at=NOW) is None
    assert select_task([_task("x", "chat-A")], chat_id="", started_at=NOW) is None


def test_small_clock_skew_is_tolerated_but_not_a_previous_turn():
    just_before = _task("skewed", "chat-B", minutes_ago=0.2)  # 12 s before the run
    too_early = _task("early", "chat-B", minutes_ago=2)
    assert select_task([just_before], chat_id="chat-B", started_at=NOW)["id"] == "skewed"
    assert select_task([too_early], chat_id="chat-B", started_at=NOW) is None


def test_the_run_header_always_names_the_chat():
    header = run_header(run_id="r1", chat_id="chat-B", started_at=NOW)
    assert header == {"run_id": "r1", "chat_id": "chat-B", "started_at": "2026-12-09T06:00:00+00:00"}


def test_a_naive_task_timestamp_is_read_as_utc():
    """SQLite returns `started_at` without an offset; a paid run died comparing it to an aware one."""
    naive = {
        "id": "naive-task",
        "chat_id": "chat-B",
        "started_at": "2026-12-09T06:00:10",  # no offset, as the API returns it
    }
    assert select_task([naive], chat_id="chat-B", started_at=NOW)["id"] == "naive-task"


def test_the_exact_request_wins_over_the_newest_task_in_the_chat():
    """Two tasks in one chat are indistinguishable by time; the request id is the identity."""
    first = _task("first", "chat-B", minutes_ago=1, generation_id="req-1")
    second = _task("second", "chat-B", minutes_ago=0, generation_id="req-2")
    # The older task must be returned when the caller names its request, even though `second` is
    # the newest row in the chat.
    assert select_task([first, second], chat_id="chat-B", started_at=NOW, generation_id="req-1")["id"] == "first"
    assert select_task([first, second], chat_id="chat-B", started_at=NOW, generation_id="req-2")["id"] == "second"


def test_a_known_request_without_a_task_never_borrows_another():
    other = _task("other", "chat-B", minutes_ago=0, generation_id="req-2")
    assert select_task([other], chat_id="chat-B", started_at=NOW, generation_id="req-1") is None


def test_a_request_from_another_chat_is_still_rejected():
    other_chat = _task("other", "chat-A", minutes_ago=0, generation_id="req-1")
    assert select_task([other_chat], chat_id="chat-B", started_at=NOW, generation_id="req-1") is None
