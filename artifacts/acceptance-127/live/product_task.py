"""Send one real prompt to the product backend and collect the task it creates.

The transport is the product's own `POST /chats/{id}/stream`; the planner, tools, permissions,
verifier and task journal are the product's. The model is the live Pod behind `product_backend.py`
in static direct mode. Nothing here fakes an answer or scripts a tool call.

    python artifacts/acceptance-127/live/product_task.py --prompt "..." --out task.json
"""

from __future__ import annotations

import argparse
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx

from evidence_scope import run_header, select_task

API = "http://127.0.0.1:8010"
HERE = Path(__file__).resolve().parent
EMAIL = "live-owner-127@example.com"
PASSWORD = "live-owner-password-127"
TERMINAL = {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}


def none_if_empty(value: str) -> str | None:
    return value or None


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def login() -> httpx.Client:
    http = httpx.Client(base_url=API, timeout=60)
    response = http.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})
    if response.status_code not in {201, 409}:
        response.raise_for_status()
    token = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    token.raise_for_status()
    http.headers["Authorization"] = f"Bearer {token.json()['access_token']}"
    return http


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prompt", default="")
    parser.add_argument("--prompt-file", default="")
    parser.add_argument("--out", default="product-task.json")
    parser.add_argument("--web", action="store_true")
    parser.add_argument("--tor", action="store_true")
    parser.add_argument("--computer", action="store_true")
    parser.add_argument("--budget", type=float, default=1800)
    parser.add_argument("--workspace", default="")
    parser.add_argument("--chat-id")
    args = parser.parse_args()
    if args.prompt_file:
        args.prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    if not args.prompt:
        parser.error("--prompt or --prompt-file is required")

    http = login()
    if args.workspace:
        # Harness configuration only: the task's own workspace root and the computer permission.
        # Nothing here decides what the model does inside it.
        prefs = http.get("/tools/preferences").json()
        prefs["workspace_roots"] = [str(Path(args.workspace).resolve())]
        prefs["computer_mode"] = "trusted"
        prefs["autonomy_mode"] = "trusted"
        response = http.put("/tools/preferences", json=prefs)
        response.raise_for_status()
    run_id = uuid.uuid4().hex
    run_started = now()
    chat_id = args.chat_id
    if not chat_id:
        chat = http.post("/chats", json={"title": "LIVE " + now()})
        chat.raise_for_status()
        chat_id = chat.json()["id"]

    body = {
        "content": args.prompt,
        "web_mode": "on" if args.web else "off",
        "tor_mode": "on" if args.tor else "off",
        "computer_mode": "trusted" if args.computer else "off",
    }
    started = time.time()
    events: list[dict] = []
    text = ""
    status = 0
    interrupted: str | None = None
    try:
        with http.stream("POST", f"/chats/{chat_id}/stream", json=body, timeout=httpx.Timeout(args.budget, connect=30)) as response:
            status = response.status_code
            for line in response.iter_lines():
                if not line:
                    continue
                if line.startswith("data:"):
                    payload = line[5:].strip()
                    if payload in {"[DONE]", ""}:
                        continue
                    try:
                        events.append(json.loads(payload))
                    except ValueError:
                        events.append({"raw": payload[:400]})
                else:
                    events.append({"raw": line[:400]})
                text += line + "\n"
                if time.time() - started > args.budget:
                    break
    except httpx.HTTPError as error:
        # The product owns the task, not this socket. A reset mid-stream (WinError 10054 was seen
        # on a healthy 33-action task) must never be read as a task verdict: the turn keeps
        # running in the backend and is recovered below by its own id.
        interrupted = f"{type(error).__name__}: {error}"

    # The task row is the product's own journal: plan, steps, tools and the final verdict.
    # A task is only this run's when its chat matches and it started after the run began. A chat
    # turn that needed no tools creates no LocalTask, and reporting an older task as this run's
    # was the defect that put a measurements.csv task id on the Tor and PDF evidence.
    # The first SSE event is `meta` and carries `assistant.id`, the request that owns this turn.
    # Selecting by that id is exact; time alone cannot separate two tasks in one chat.
    meta = next(
        (e for e in events if isinstance(e, dict) and isinstance(e.get("assistant"), dict)),
        None,
    )
    exact_request = str((meta or {}).get("assistant", {}).get("id") or "") or None
    matching = None
    deadline = time.time() + max(180, args.budget)
    interval = 3.0
    while time.time() < deadline:
        try:
            tasks = http.get("/tasks", params={"chat_id": chat_id, "limit": 50}).json()
        except (httpx.HTTPError, ValueError):
            # A controlled backend restart is part of the acceptance: the task lives in the
            # database, not in this socket. Keep polling until the restarted backend answers.
            time.sleep(2.0)
            continue
        matching = select_task(
            tasks, chat_id=chat_id, started_at=run_started, generation_id=exact_request
        )
        if matching and str(matching.get("status") or "").upper() in TERMINAL:
            break
        # A plain chat turn creates no task at all, so an absence 40 s after the stream ended is
        # an answer, not something to keep polling for. This was two minutes of billed silence
        # per document turn.
        if not matching and time.time() - started > 40:
            break
        # Back off: a long task is polled every 15 s instead of every 3 s, so the wait for a real
        # result does not become 600 requests against the backend under test.
        time.sleep(interval)
        interval = min(interval * 1.5, 15.0)
    detail = (
        http.get(f"/tasks/{matching['id']}", params={"include_events": "true"}).json()
        if matching
        else {}
    )
    messages = http.get(f"/chats/{chat_id}/messages").json()
    assistant = [row for row in messages if row.get("role") == "assistant"]
    assistant_content = assistant[-1]["content"] if assistant else ""
    request_id = exact_request or none_if_empty(assistant[-1].get("id") if assistant else "")

    out = {
        "at": now(),
        **run_header(run_id=run_id, chat_id=chat_id, started_at=run_started),
        "request_id": request_id,
        "stream_status": status,
        "stream_interrupted": interrupted,
        "elapsed_seconds": round(time.time() - started, 1),
        "prompt": args.prompt,
        "modes": {"web": args.web, "tor": args.tor, "computer": args.computer},
        # `None` is the honest answer when this turn created no task. The assistant message id
        # above is then the identity the evidence is bound to.
        "task": {
            "id": detail.get("id"),
            "status": detail.get("status"),
            "chat_id": detail.get("chat_id"),
            "title": detail.get("title"),
            "plan": detail.get("plan"),
            "steps": detail.get("steps"),
            "events": (detail.get("events") or [])[:400],
        },
        "stream_events": events[:600],
        "assistant_content": assistant_content,
        "stream_text_tail": text[-8000:],
    }
    target = Path(args.out)
    if not target.is_absolute():
        target = HERE / target
    target.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(
        json.dumps(
            {
                "task_id": out["task"]["id"],
                "status": out["task"]["status"],
                "events": len(out["task"]["events"]),
                "stream_events": len(events),
                "elapsed_seconds": out["elapsed_seconds"],
                "saved": str(target),
            },
            ensure_ascii=False,
        )
    )
    return 0 if str(out["task"]["status"]).upper() == "COMPLETED" else 3


if __name__ == "__main__":
    raise SystemExit(main())
