"""Free proof that the LIVE watchdog terminates and confirms, without touching the provider.

The watchdog is the safety net for a lost shell or a dead agent, so its *decision* path is worth
proving on its own: a Pod is seen, the wall-clock cap is reached, the Pod is terminated and the
termination is confirmed by a later read. The provider is a fixture; nothing here can spend money.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
MODULE_PATH = HERE / "watchdog_arm.py"


def load():
    spec = importlib.util.spec_from_file_location("watchdog_under_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def main() -> int:
    module = load()
    calls: list[str] = []
    pods = [{"id": "fixture-pod-1", "name": "alex-llm-fixture", "status": "RUNNING", "desiredStatus": "RUNNING"}]

    module.tools.read_provider_secret = lambda: "fixture-key"  # type: ignore[assignment]

    def fake_active(key):
        # First read: the Pod exists. Every later read: it is gone, which is what "confirmed" means.
        return list(pods)

    def fake_terminate(key, pod_id):
        calls.append(pod_id)
        pods.clear()
        return {"ok": True}

    module.active_pods = fake_active  # type: ignore[assignment]
    module.tools.terminate = fake_terminate  # type: ignore[assignment]

    with tempfile.TemporaryDirectory() as tmp:
        module.HERE = pathlib.Path(tmp)  # type: ignore[assignment]
        sys.argv = ["watchdog_arm.py", "--max-minutes", "0", "--discover-seconds", "6"]
        code = module.main()
        log = json.loads((pathlib.Path(tmp) / "watchdog-live.json").read_text(encoding="utf-8"))

    kinds = [event["kind"] for event in log["events"]]
    checks = {
        "pod_seen": "pod_seen" in kinds,
        "terminated": "terminating" in kinds,
        "confirmed": any(e["kind"] == "terminated" and e.get("confirmed") for e in log["events"]),
        "terminate_called_once": calls == ["fixture-pod-1"],
        "exit_zero": code == 0,
    }
    report = {"checks": checks, "events": kinds, "calls": calls}
    (HERE / "watchdog-selftest.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=1))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
