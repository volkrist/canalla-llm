"""Regression tests for the legacy GPU monitor's status path and its launch guard.

The monitor is deprecated in favour of `artifacts/acceptance-127/live/watchdog_arm.py`, but it is
still shipped under `artifacts/`, so the two things that used to make it dangerous are pinned here:

* `build_status()` must not raise. It used to call `is_paused(rdir)` with no `rdir` in scope, so
  every non-terminal status build died with `NameError` — the monitor could never record a PASS.
* a *paid* pass must not be reachable by accident. The scheduled task is Disabled; `--once` and the
  default pass now need `CANALLA_LEGACY_MONITOR=1`, while `--status` stays read-only and free.

Nothing here touches the provider, the filesystem outside a temp directory, or the network.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest

MONITOR = Path(__file__).with_name("monitor.py")


@pytest.fixture(scope="module")
def monitor():
    spec = importlib.util.spec_from_file_location("legacy_monitor", MONITOR)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def a_state(**overrides):
    state = {
        "monitoring_enabled": True,
        "consecutive_failures": 0,
        "live_execution_state": "WAITING_GPU",
        "paid_run_authorized": False,
        "paid_run_already_attempted": False,
    }
    state.update(overrides)
    return state


def test_status_builds_without_the_missing_rdir(monitor):
    status = monitor.build_status(a_state(), None, {"valid": False, "reason": "not_granted"})
    assert isinstance(status, dict)
    # The exact field the NameError used to take down.
    assert status["automatic_live"] == "WAITING_AUTHORIZATION"
    assert status["gpu_monitor"] in {"RUNNING", "ERROR", "STOPPED"}


def test_an_authorized_run_reports_armed(monitor):
    status = monitor.build_status(a_state(paid_run_authorized=True), None, {"valid": True})
    assert status["automatic_live"] == "ARMED"


def test_an_operator_pause_wins_over_authorization(monitor):
    assert monitor.automatic_live(a_state(paid_run_authorized=True), paused=True) == "PAUSED_BY_OPERATOR"
    status = monitor.build_status(a_state(paid_run_authorized=True), None, {"valid": True}, paused=True)
    assert status["automatic_live"] == "PAUSED_BY_OPERATOR"


def test_a_paid_pass_needs_an_explicit_opt_in(monitor, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("CANALLA_LEGACY_MONITOR", raising=False)
    assert monitor.main(["--once", "--state-dir", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "DEPRECATED" in err
    # A refused run must not have written any monitor state.
    assert not (tmp_path / "status.json").exists()


def test_status_stays_read_only_and_free(monitor, tmp_path, monkeypatch):
    monkeypatch.delenv("CANALLA_LEGACY_MONITOR", raising=False)
    assert monitor.main(["--status", "--state-dir", str(tmp_path)]) == 0
