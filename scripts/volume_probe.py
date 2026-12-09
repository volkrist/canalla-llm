"""Read the volume's launch script and measure sequential read throughput on a cheap CPU Pod.

No GPU. One CPU Pod, one mount, one command, terminated and confirmed gone.

    python scripts/volume_probe.py --datacenter US-MO-1 --volume y92bt25ru8
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from runpod_api_tools import cpu_probe, read_provider_secret  # noqa: E402

OUT = REPO / "artifacts" / "acceptance-127" / "live" / "volume-probe.json"

SCRIPT = r"""
echo CANALLA_D_START
echo CANALLA_D_SCRIPT_BEGIN
base64 /workspace/start-llm.sh
echo CANALLA_D_SCRIPT_END
echo CANALLA_D_LIST
ls -la /workspace 2>&1
find /workspace -maxdepth 5 -name '*.gguf' -type f 2>&1
MODEL=$(find /workspace -maxdepth 5 -name '*.gguf' -type f 2>/dev/null | head -1)
echo CANALLA_D_MODEL=$MODEL
if [ -n "$MODEL" ]; then
  stat -c 'CANALLA_D_BYTES %s' "$MODEL"
  echo CANALLA_D_SEQ
  ( time dd if="$MODEL" of=/dev/null bs=4M count=512 2>&1 ) 2>&1
  echo CANALLA_D_DIRECT
  ( time dd if="$MODEL" of=/dev/null bs=4M count=512 iflag=direct 2>&1 ) 2>&1
fi
echo CANALLA_D_DONE
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--datacenter", default="US-MO-1")
    parser.add_argument("--volume", default="y92bt25ru8")
    args = parser.parse_args()
    key = read_provider_secret()
    if not key:
        raise SystemExit("RunPod credential is unavailable")
    result = cpu_probe(
        key,
        name=f"canalla-volume-probe-{int(__import__('time').time())}",
        script=SCRIPT,
        datacenter=args.datacenter,
        volume_id=args.volume,
        poll_seconds=90,
        log_seconds=150,
        stop_markers=("CANALLA_D_DONE",),
    )
    result["read_at"] = now()
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    text = result.get("logs") or ""
    start = text.find("CANALLA_D_SCRIPT_BEGIN")
    end = text.find("CANALLA_D_SCRIPT_END")
    if start >= 0 and end > start:
        import base64

        blob = "\n".join(
            line for line in text[start:end].splitlines() if line and "CANALLA_D_SCRIPT" not in line
        )
        try:
            Path(OUT.parent / "start-llm.sh").write_text(
                base64.b64decode(blob).decode("utf-8", "replace"), encoding="utf-8"
            )
            result["script_saved"] = str(OUT.parent / "start-llm.sh")
        except Exception as error:  # noqa: BLE001
            result["script_error"] = f"{error.__class__.__name__}: {error}"
    print(json.dumps(result, ensure_ascii=True, indent=1)[:6000])
    return 0 if result.get("accepted") else 2


if __name__ == "__main__":
    raise SystemExit(main())
