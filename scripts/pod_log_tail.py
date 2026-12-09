"""Read a Pod's log stream with a hard wall-clock bound, through curl.

``scripts/runpod_api_tools.read_logs`` streams the endpoint in three shapes and a follow-mode read
can hold the socket open, which is fine for a tail but not for an operator who needs the log *now*
while a Pod is billing. This wrapper asks curl for one bounded read and writes whatever arrived,
so partial evidence is never lost.

The credential is handed to curl on stdin through ``-K -``, never in argv and never on disk.

    python scripts/pod_log_tail.py <pod_id> [seconds]
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from runpod_api_tools import key_or_exit, USER_AGENT  # noqa: E402


def main() -> int:
    pod = sys.argv[1]
    seconds = sys.argv[2] if len(sys.argv) > 2 else "20"
    key = key_or_exit()
    config = (
        f'header = "Authorization: Bearer {key}"\n'
        f'header = "User-Agent: {USER_AGENT}"\n'
        f'url = "https://api.runpod.io/v2/pods/{pod}/logs?tail=400"\n'
    )
    try:
        completed = subprocess.run(
            ["curl", "-sS", "--max-time", seconds, "-K", "-"],
            input=config,
            capture_output=True,
            text=True,
            timeout=float(seconds) + 20,
        )
        text = completed.stdout or ""
        if completed.returncode != 0:
            text += "\n[curl exit %s] %s" % (completed.returncode, completed.stderr[:400])
    except subprocess.TimeoutExpired as error:
        text = (error.stdout or b"").decode("utf-8", "replace") if isinstance(error.stdout, bytes) else (error.stdout or "")
        text += "\n[curl killed by the wrapper after %s s]" % seconds
    out = ROOT / "artifacts" / "acceptance-127" / "live" / f"pod-{pod}.log"
    out.write_text(text, encoding="utf-8", errors="replace")
    print(text[-20000:])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
