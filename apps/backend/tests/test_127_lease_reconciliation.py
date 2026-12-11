"""Reconciliation tests for the independent lease guard (A26).

The defect these cover: an expired intent used to be closed as `abandoned` on the first empty
listing. A provider create whose answer was lost can still materialise after that moment, and the
Pod would then bill with no lease. The guard now reconciles by name for a grace period and also
stops an old `alex-llm-` orphan that no lease or intent accounts for.
"""

from __future__ import annotations

import time

from test_127_lease_controller import _controller, lease


def _list(pods, ok=True, kind=lease.PRESENT):
    return lease.PodList(ok, pods=list(pods), kind=kind, detail="test")


def test_an_expired_intent_is_reconciled_before_it_is_abandoned(tmp_path, monkeypatch):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.add_intent(
        lease.Intent(
            intent_id="intent-late-1",
            pod_name="alex-llm-1234abcd",
            session_id="session-1",
            expires_at=clock[0] - 1,
        )
    )
    monkeypatch.setattr(lease, "list_pods", lambda key: _list([]))

    result = controller.tick()

    intent = registry.intent("intent-late-1")
    assert intent is not None
    assert intent.status == "reconciling"
    assert intent.intent_id in result.intents_reconciling
    assert intent.intent_id not in result.intents_abandoned


def test_a_pod_that_appears_after_expiry_is_adopted_and_stopped(tmp_path, monkeypatch):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.add_intent(
        lease.Intent(
            intent_id="intent-late-2",
            pod_name="alex-llm-latepod01",
            session_id="session-2",
            expires_at=clock[0] - 1,
        )
    )
    pod = {
        "id": "podlate00001",
        "name": "alex-llm-latepod01",
        "status": "RUNNING",
        "cost": 1.09,
        "createdAt": "1970-01-01T00:16:40Z",
    }
    monkeypatch.setattr(lease, "list_pods", lambda key: _list([pod]))
    alive = {"value": True}

    def terminate(key, pod_id):
        alive["value"] = False
        return lease.TerminateAttempt("ACCEPTED", 204, "")

    def read(key, pod_id):
        if alive["value"]:
            return lease.PodState(lease.PRESENT, pod=pod, http_status=200)
        return lease.PodState(lease.ABSENT, http_status=404, detail="HTTP 404")

    monkeypatch.setattr(lease, "terminate_pod", terminate)
    # The adopted lease is created expired, so `_stop` reads it, terminates it and verifies it.
    monkeypatch.setattr(lease, "read_pod", read)

    result = controller.tick()

    assert "podlate00001" in result.terminated
    assert registry.intent("intent-late-2").status == "claimed"
    assert registry.get("podlate00001").status == "terminated"


def test_two_empty_listings_after_the_grace_period_are_required(tmp_path, monkeypatch):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.add_intent(
        lease.Intent(
            intent_id="intent-late-3",
            pod_name="alex-llm-neverpod1",
            session_id="session-3",
            expires_at=clock[0] - 1,
        )
    )
    monkeypatch.setattr(lease, "list_pods", lambda key: _list([]))

    controller.tick()
    assert registry.intent("intent-late-3").status == "reconciling"
    controller.tick()
    assert registry.intent("intent-late-3").status == "reconciling"

    clock[0] += lease.RECONCILE_GRACE_SECONDS + 1
    controller.tick()
    assert registry.intent("intent-late-3").status == "abandoned"


def test_an_unreadable_provider_never_abandons_an_intent(tmp_path, monkeypatch):
    clock = [1000.0]
    controller, registry = _controller(tmp_path, clock)
    registry.add_intent(
        lease.Intent(
            intent_id="intent-late-4",
            pod_name="alex-llm-blindpod1",
            session_id="session-4",
            expires_at=clock[0] - 1,
        )
    )
    monkeypatch.setattr(lease, "list_pods", lambda key: _list([], ok=False, kind=lease.TRANSIENT))

    result = controller.tick()

    assert registry.intent("intent-late-4").status == "pending"
    assert "intent-late-4" in result.intents_unverified


def test_an_old_unregistered_pod_is_stopped_as_an_orphan(tmp_path, monkeypatch):
    clock = [time.time()]
    controller, registry = _controller(tmp_path, clock)
    orphan = {
        "id": "podorphan001",
        "name": "alex-llm-orphan001",
        "status": "RUNNING",
        "cost": 1.09,
        "createdAt": "2026-01-01T00:00:00Z",
    }
    monkeypatch.setattr(lease, "list_pods", lambda key: _list([orphan]))
    stopped: list[str] = []
    monkeypatch.setattr(
        lease,
        "terminate_pod",
        lambda key, pod_id: (stopped.append(pod_id), lease.TerminateAttempt("ACCEPTED", 204, ""))[1],
    )

    result = controller.tick()

    assert stopped == ["podorphan001"]
    assert result.orphans_stopped == ["podorphan001"]


def test_a_young_pod_is_not_an_orphan(tmp_path, monkeypatch):
    clock = [time.time()]
    controller, registry = _controller(tmp_path, clock)
    young = {
        "id": "podyoung0001",
        "name": "alex-llm-youngpod1",
        "status": "RUNNING",
        "cost": 1.09,
        "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock[0] - 10)),
    }
    monkeypatch.setattr(lease, "list_pods", lambda key: _list([young]))
    stopped: list[str] = []
    monkeypatch.setattr(
        lease,
        "terminate_pod",
        lambda key, pod_id: (stopped.append(pod_id), lease.TerminateAttempt("ACCEPTED", 204, ""))[1],
    )

    controller.tick()

    assert stopped == []
