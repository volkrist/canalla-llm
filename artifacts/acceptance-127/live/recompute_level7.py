"""Recompute the LEVEL 7 verdict from the run's own primary fields (no network, no GPU)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

HERE = Path("artifacts/acceptance-127/live")
spec = importlib.util.spec_from_file_location("scenario_contract", HERE / "scenario_contract.py")
contract = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(contract)

path = HERE / "level7-live.json"
report = json.loads(path.read_text(encoding="utf-8"))
build = report.get("build") or contract.load_build(Path(".").resolve())
current = contract.load_build(Path(".").resolve())
for field in contract.BUILD_FIELDS:
    assert str(build.get(field) or "") == str(current.get(field) or ""), (
        field,
        build.get(field),
        current.get(field),
    )
result = contract.evaluate_level7(report, build)
report["contract"] = result
report["verdict"] = result["scenario_verdict"]
path.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print(json.dumps({"verdict": report["verdict"], "checks": result["checks"]}, indent=1))
