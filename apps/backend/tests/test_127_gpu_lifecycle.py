"""GPU lifecycle: exact Pod ownership, a marker that never expires, and a confirmed model stop.

Three weaknesses were found by reading the code rather than the report:

* the watchdog matched `alex-llm-*`, so it could terminate another session's Pod;
* the lease marker expired after an hour, so a restart after a long outage would reload a 20 GB
  model for a session that no longer existed;
* the model was asked to stop with one signal and nobody checked whether it did.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "artifacts" / "acceptance-127" / "live"))

from watchdog_arm import owned  # noqa: E402

from app.compute import remote_runtime as runtime  # noqa: E402

IDENTITY = {
    "name": "alex-llm-live-session",
    "volume_id": "uwgeaie5b0",
    "created_after": "2026-12-09T05:50:00+00:00",
    "pod_id": "",
}


def _pod(**over) -> dict:
    row = {
        "id": "pod-1",
        "name": "alex-llm-live-session",
        "status": "RUNNING",
        "desiredStatus": "RUNNING",
        "createdAt": "2026-12-09T05:57:14.000Z",
        "mounts": {"network": [{"volumeId": "uwgeaie5b0", "path": "/workspace"}]},
    }
    row.update(over)
    return row


def test_the_owned_pod_is_selected():
    assert [row["id"] for row in owned([_pod()], IDENTITY)] == ["pod-1"]


def test_a_pod_from_another_session_is_not_owned():
    assert owned([_pod(name="alex-llm-live-session-2")], IDENTITY) == []
    assert owned([_pod(createdAt="2026-12-09T05:00:00.000Z")], IDENTITY) == []
    assert owned([_pod(mounts={"network": [{"volumeId": "y92bt25ru8"}]})], IDENTITY) == []


def test_an_explicit_id_wins_over_everything_else():
    identity = {**IDENTITY, "pod_id": "pod-9"}
    assert owned([_pod(), _pod(id="pod-9")], identity) == [_pod(id="pod-9")]


def test_a_terminated_pod_is_never_selected():
    assert owned([_pod(status="TERMINATED", desiredStatus="TERMINATED")], IDENTITY) == []


def test_the_lease_marker_never_expires_by_default(monkeypatch, tmp_path):
    marker = tmp_path / "lease-expired"
    monkeypatch.setattr(runtime, "LEASED_MARKER", str(marker))
    assert runtime.mark_lease_lost() is True
    # An hour is the shortest window that used to exist; the marker must outlive any outage.
    monkeypatch.setattr(runtime.time, "time", lambda: 10**12)
    assert runtime.lease_lost_recently() is True
    assert runtime.lease_lost_recently(window=-1) is False


class _Process:
    """A process that exits when asked, as llama.cpp normally does."""

    pid = 4242

    def __init__(self, exits: bool, ignores_terminate: bool = False):
        self.exits = exits
        self.ignores_terminate = ignores_terminate
        self.killed = False

    def poll(self):
        return 0 if self.exits else None

    def terminate(self):
        # A process that ignores SIGTERM is the case that needs the escalation.
        if not self.ignores_terminate:
            self.exits = True

    def kill(self):
        self.killed = True
        self.exits = True


def test_a_stopped_model_is_confirmed():
    assert runtime._stop_model(_Process(exits=True), sleep=lambda _s: None) == "terminated"


def test_a_stubborn_model_is_killed_after_the_grace():
    process = _Process(exits=False, ignores_terminate=True)
    assert runtime._stop_model(process, grace=0.2, sleep=lambda _s: None) == "killed"
    assert process.killed is True


def test_a_process_without_poll_is_only_signalled():
    class Bare:
        pid = 7

        def terminate(self):
            pass

    assert runtime._stop_model(Bare(), sleep=lambda _s: None) == "signalled"


def test_pid_alive_is_not_locale_dependent():
    """`tasklist` output is console-encoded; a running keeper once looked gone and cost a Pod."""
    import os
    import sys
    from pathlib import Path as _Path

    sys.path.insert(0, str(_Path(__file__).resolve().parents[3] / "artifacts" / "acceptance-127" / "live"))
    from proc import pid_alive

    assert pid_alive(os.getpid()) is True
    assert pid_alive(999_999) is False
    assert pid_alive(0) is False
    assert pid_alive(-1) is False


def test_the_watchdog_treats_a_missing_runner_pid_as_no_constraint():
    """pid 0 is the documented "no runner pid" value: it must not be read as a dead session."""
    import os
    import sys
    from pathlib import Path as _Path

    sys.path.insert(0, str(_Path(__file__).resolve().parents[3] / "artifacts" / "acceptance-127" / "live"))
    from watchdog_arm import pid_alive

    assert pid_alive(0) is True
    assert pid_alive(os.getpid()) is True
    assert pid_alive(999_999) is False
