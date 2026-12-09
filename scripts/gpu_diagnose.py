"""One cheap GPU diagnostic: run the volume's own start-llm.sh and capture every marker.

This deliberately bypasses the product runtime and the lease. It answers one question: does the
mounted volume start llama.cpp and serve the expected model? It creates one Pod, polls its logs
continuously (saving them before any deletion), and deletes it in a finally block.

    python scripts/gpu_diagnose.py --datacenter US-TX-3 --volume uwgeaie5b0
    python scripts/gpu_diagnose.py --datacenter US-MO-1 --volume y92bt25ru8
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from runpod_api_tools import read_provider_secret  # noqa: E402

BASE = "https://api.runpod.io"
UA = "canalla-llm/1.2.10 (gpu diagnose)"
IMAGE = "runpod/pytorch:1.0.2-cu1281-torch280-ubuntu2404"
LIVE = {"RUNNING", "STARTING", "PROVISIONING"}
IN_STOCK = {"LOW", "MEDIUM", "HIGH"}
OUT = REPO / "artifacts" / "acceptance-127" / "live" / "gpu-diagnose.json"
LOG = REPO / "artifacts" / "acceptance-127" / "live" / "gpu-diagnose.log"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def call(path: str, key: str, *, method: str = "GET", payload: dict | None = None):
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Authorization": f"Bearer {key}", "User-Agent": UA, "Accept": "application/json"}
    if body:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(f"{BASE}{path}", data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw, status = response.read(), response.status
    except urllib.error.HTTPError as error:
        raw, status = error.read(), error.code
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as error:
        return 0, str(error)
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, raw.decode("utf-8", "replace")[:500]


def pods(key: str) -> list[dict]:
    status, payload = call("/v2/pods", key)
    rows = payload.get("pods") if isinstance(payload, dict) else []
    return [
        row
        for row in (rows or [])
        if str(row.get("status") or "").upper() in LIVE
    ]


def choose(key: str, datacenter: str) -> dict | None:
    status, payload = call("/v2/catalog/gpus?include=AVAILABILITY&product=POD", key)
    rows = (payload.get("gpus") if isinstance(payload, dict) else []) or []
    options = []
    for row in rows:
        if row.get("manufacturer") != "NVIDIA" or not row.get("secure"):
            continue
        memory = int(row.get("memory") or 0)
        price = float((row.get("price") or {}).get("secure") or 0)
        availability = next(
            (
                str(center.get("availability"))
                for center in row.get("dataCenters") or []
                if center.get("id") == datacenter
            ),
            "NONE",
        )
        if memory >= 48 and 0 < price <= 2.19 and availability in IN_STOCK:
            options.append(
                {
                    "id": row.get("id"),
                    "name": row.get("name"),
                    "vram": memory,
                    "price": price,
                    "availability": availability,
                }
            )
    return min(options, key=lambda item: (item["price"], item["id"])) if options else None


def logs(key: str, pod_id: str, tail: int = 3000) -> str:
    request = urllib.request.Request(
        f"{BASE}/v2/pods/{pod_id}/logs?tail={tail}",
        headers={"Authorization": f"Bearer {key}", "User-Agent": UA},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read(524288).decode("utf-8", "replace")
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, TimeoutError):
        return ""


def lines(text: str) -> list[str]:
    result = []
    for raw in text.splitlines():
        if raw.startswith("data:"):
            try:
                result.append(str(json.loads(raw[5:]).get("line") or ""))
            except ValueError:
                continue
        elif raw:
            result.append(raw)
    return result


def delete(key: str, pod_id: str) -> dict:
    status, payload = call(f"/v2/pods/{pod_id}/action", key, method="POST", payload={"action": "terminate"})
    return {"status": status, "payload": payload}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--datacenter", default="US-TX-3")
    parser.add_argument("--volume", default="uwgeaie5b0")
    parser.add_argument("--minutes", type=float, default=12.0)
    parser.add_argument("--name", default="canalla-gpu-diagnose")
    parser.add_argument("--no-mmap", action="store_true")
    parser.add_argument("--local-copy", action="store_true")
    args = parser.parse_args()

    key = read_provider_secret()
    if not key:
        raise SystemExit("RunPod credential is unavailable")
    live = pods(key)
    if live:
        raise SystemExit(f"refusing to create: {len(live)} Pod(s) already live: {[p.get('id') for p in live]}")
    offer = choose(key, args.datacenter)
    if not offer:
        raise SystemExit(f"no compatible selectable GPU in {args.datacenter} right now")
    script = (REPO / "scripts" / "gpu-smoke-in-pod.sh").read_text(encoding="utf-8")
    if args.no_mmap:
        # The GGUF lives on a Network Volume: llama.cpp's default mmap does random 4K reads over
        # the network and was measured at 18-61 minutes. `--no-mmap` reads it sequentially
        # (142-165 MB/s measured) instead. Patch a copy, never the volume script.
        script = (
            "sed 's#--model \"$MODEL\"#--model \"$MODEL\" --no-mmap#' "
            "/workspace/start-llm.sh > /tmp/start-nommap.sh\n"
            "chmod +x /tmp/start-nommap.sh\n"
            + script.replace(
                "nohup bash /workspace/start-llm.sh > /tmp/canalla-start.log 2>&1 &",
                "nohup bash /tmp/start-nommap.sh > /tmp/canalla-start.log 2>&1 &",
            )
        )
    if args.local_copy:
        # The pinned llama.cpp does not support --no-mmap. Copy the GGUF sequentially to the
        # container's local disk and point a patched script at that copy. The copy is the slow
        # part at network throughput; llama.cpp then mmaps a local file.
        script = (
            "MODEL=$(find /workspace -maxdepth 5 -name '*.gguf' -type f | head -1)\n"
            "echo CANALLA_D_COPY_START\n"
            "time cp \"$MODEL\" /tmp/alex-model.gguf\n"
            "echo CANALLA_D_COPY_DONE\n"
            "sed 's#^MODEL=.*#MODEL=\"/tmp/alex-model.gguf\"#' /workspace/start-llm.sh > /tmp/start-local.sh\n"
            "chmod +x /tmp/start-local.sh\n"
            + script.replace(
                "nohup bash /workspace/start-llm.sh > /tmp/canalla-start.log 2>&1 &",
                "nohup bash /tmp/start-local.sh > /tmp/canalla-start.log 2>&1 &",
            )
        )
    body = {
        "name": args.name,
        "cloud": "SECURE",
        "image": IMAGE,
        "disk": 60 if args.local_copy else 10,
        "gpu": {"id": offer["id"], "count": 1, "minCudaVersion": "12.8"},
        "entrypoint": ["/bin/bash", "-lc"],
        "cmd": [script],
        "dataCenterIds": [args.datacenter],
        "mounts": {"network": [{"volumeId": args.volume, "path": "/workspace"}]},
    }
    result: dict = {
        "started_at": now(),
        "gpu": offer,
        "datacenter": args.datacenter,
        "volume": args.volume,
        "image": IMAGE,
        "pod_id": None,
        "markers": {},
        "ok": False,
    }
    pod_id = ""
    try:
        status, payload = call("/v2/pods", key, method="POST", payload=body)
        if status not in {200, 201, 202}:
            result["create_error"] = {"status": status, "payload": payload}
            return 2
        pod = payload.get("pod") if isinstance(payload, dict) and isinstance(payload.get("pod"), dict) else payload
        pod_id = str((pod or {}).get("id") or "")
        result["pod_id"] = pod_id
        if not pod_id:
            result["create_error"] = {"status": status, "payload": payload}
            return 2
        deadline = time.time() + args.minutes * 60
        collected = ""
        while time.time() < deadline:
            chunk = logs(key, pod_id)
            if chunk and chunk not in collected:
                collected += "\n" + chunk
                LOG.write_text(collected, encoding="utf-8")
            text = "\n".join(lines(collected))
            if "CANALLA_G_DONE" in text:
                break
            if "CANALLA_G_GEN_FAILED" in text or "CANALLA_G_NOT_READY" in text:
                # Keep reading briefly: the tail lines after the marker are the diagnosis.
                time.sleep(5)
                break
            time.sleep(5)
        text = "\n".join(lines(collected))
        for line in text.splitlines():
            if "CANALLA_G_" in line:
                head, _, tail = line.partition(" ")
                result["markers"][head.strip()] = tail.strip()
        result["log_tail"] = "\n".join(text.splitlines()[-120:])
        result["ok"] = "CANALLA_G_ANSWER" in result["markers"]
    finally:
        if pod_id:
            result["delete"] = delete(key, pod_id)
            for _ in range(24):
                if not pods(key):
                    result["pods_after"] = []
                    break
                time.sleep(5)
            else:
                result["pods_after"] = pods(key)
        result["finished_at"] = now()
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=True, indent=1))
    return 0 if result.get("ok") else 3


if __name__ == "__main__":
    raise SystemExit(main())
