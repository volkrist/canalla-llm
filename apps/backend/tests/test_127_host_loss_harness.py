"""The host-loss harness must not mistake an unreadable backend for a proven offline host.

The paid run that cost 11 minutes sent a prompt after treating an exception as "host offline".
These cases pin the three states and the refusal to spend a model turn on an unproven precondition.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

LIVE = Path(__file__).resolve().parents[3] / "artifacts" / "acceptance-127" / "live"
sys.path.insert(0, str(LIVE))

_spec = importlib.util.spec_from_file_location("live_p0_acceptance", LIVE / "live_p0_acceptance.py")
harness = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = harness
_spec.loader.exec_module(harness)


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class _Http:
    def __init__(self, payload=None, error: Exception | None = None):
        self.payload = payload
        self.error = error

    def get(self, _path):
        if self.error is not None:
            raise self.error
        return _Response(self.payload)


def _device(online: bool, name: str = harness.HOST_NAME, revoked: bool = False) -> dict:
    return {"display_name": name, "online": online, "revoked_at": "2026-01-01" if revoked else None}


def test_an_unreadable_backend_is_unknown_not_offline():
    assert harness.host_state(_Http(error=RuntimeError("connection refused"))) == harness.UNKNOWN
    assert harness.host_state(_Http(payload={"detail": "unauthorised"})) == harness.UNKNOWN


def test_no_matching_device_is_offline():
    assert harness.host_state(_Http(payload=[])) == harness.OFFLINE
    assert harness.host_state(_Http(payload=[_device(True, name="some-other-host")])) == harness.OFFLINE


def test_a_matching_online_device_is_online():
    assert harness.host_state(_Http(payload=[_device(True)])) == harness.ONLINE


def test_a_matching_stale_device_is_offline():
    assert harness.host_state(_Http(payload=[_device(False)])) == harness.OFFLINE


def test_a_revoked_device_is_not_a_live_host():
    assert harness.host_state(_Http(payload=[_device(True, revoked=True)])) == harness.OFFLINE
