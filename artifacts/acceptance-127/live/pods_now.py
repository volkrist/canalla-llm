"""Read-only: list RunPod pods, volumes and balance for the 1.2.7 series."""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

from runpod_api_tools import call, key_or_exit, pod_summary  # noqa: E402

key = key_or_exit()
out = {}
status, payload = call("/v2/pods", key)
rows = (payload or {}).get("pods") if isinstance(payload, dict) else None
out["pods_http"] = status
out["pods"] = [pod_summary(r) for r in rows or []]

status, payload = call("/network-volumes", key)
out["volumes_http"] = status
out["volumes"] = [
    {
        "id": v.get("id"),
        "name": v.get("name"),
        "dataCenterId": v.get("dataCenterId"),
        "size": v.get("size"),
        "type": v.get("type"),
    }
    for v in (payload if isinstance(payload, list) else []) or []
]

out["balance"] = call("/billing/balance", key)
print(json.dumps(out, indent=1, ensure_ascii=False))
