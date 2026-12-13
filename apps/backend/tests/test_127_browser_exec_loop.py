"""The typed browser path under a looping planner: real Chromium, real tools, real contract.

The paid 1.2.12 run failed in exactly one way: the model opened the SPA, read it, snapshotted it
and repeated, while its own goal contract stayed empty, so the browser never received a write. The
controller's answer to that is `browser_next_action` plus the `BROWSER_NO_PROGRESS` intervention.
This test scripts that failure deliberately — the planner refuses to act until the controller names
the exact selector and value — and then requires the *product* to finish the user's goal on a live
page.

Provenance: the contract comes from the deterministic seed (origin=test_harness), the planner is
scripted, and the browser, the snapshot, the DOM and the submit are real. This is
MECHANIC_VERIFIED for the executive path, never MODEL_PROVEN.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import re
import socket
import threading

import pytest
from sqlalchemy import select

from app.database import SessionLocal
from app.models import Message
from app.tools.executor import ExecutionContext, ToolExecutor
from app.tools.local import machine
from app.tools.models import LocalTask, TaskEvent
from app.tools.orchestrator import ToolOrchestrator
from app.tools.policy import ToolLimits, WebSettings
from app.tools.registry import make_registry

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Registry</title></head>
<body>
<h1>Registry</h1>
<form id="registry" onsubmit="event.preventDefault();
  document.getElementById('out').textContent =
    'Saved: ' + document.getElementById('full_name').value + ' / ' +
    document.getElementById('email').value;">
  <input id="full_name" name="full_name" />
  <input id="email" name="email" />
  <button id="save" type="submit">Save</button>
</form>
<div id="out"></div>
</body></html>"""

PROMPT = (
    "В браузере перейди на страницу {url} и заполни поле named full_name значением \"Ada Lovelace\", "
    "заполни поле named email значением \"ada@example.test\", затем submit форму."
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server API
        body = PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # keep the test output clean
        return None


def _serve():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/"


def _call(name, arguments, call_id):
    return {
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
            }
        ]
    }


def _last_tool_text(messages) -> str:
    for message in reversed(messages or []):
        if isinstance(message, dict) and message.get("role") == "tool":
            return str(message.get("content") or "")
    return ""


def _selectors(blob: str) -> list[str]:
    return re.findall(r'"selector":\s*"([^"]+)"', blob)


class LoopingPlanner:
    """A model that loops until the controller names the exact call, then obeys it.

    Turns 1-4 reproduce the live failure verbatim: open/read/snapshot, no write, no contract
    progress. From turn 5 on the planner may only use a selector the controller itself supplied
    (the intervention text) or one present in the latest snapshot it was given — exactly what a
    real model sees.
    """

    supports_tools = True

    def __init__(self, url):
        self.url = url
        self.turn = 0
        self.opened = False
        self.typed: set[str] = set()
        self.clicked = False
        self.applied_hint = ""
        self.interventions: list[str] = []
        self.trace: list[str] = []

    def _hint(self, messages) -> str:
        """The controller's intervention is a *newest-turn* message, never a historical one."""
        if not messages:
            return ""
        last = messages[-1]
        if not isinstance(last, dict) or last.get("role") != "user":
            return ""
        content = str(last.get("content") or "")
        for marker in ("Make this exact call now", "Concrete next browser call:"):
            if marker in content:
                self.interventions.append(content)
                return content
        return ""

    @staticmethod
    def _parse_hint(content: str) -> tuple[str, str, str]:
        operation = re.search(r"operation=(\w+)", content)
        selector = re.search(r'selector=("(?:[^"\\]|\\.)*")', content)
        text = re.search(r'text=("(?:[^"\\]|\\.)*")', content)
        return (
            operation.group(1) if operation else "",
            json.loads(selector.group(1)) if selector else "",
            json.loads(text.group(1)) if text else "",
        )

    async def plan_tools(self, messages, tools, usage):
        self.turn += 1
        last = _last_tool_text(messages)
        selectors = _selectors(last)
        return await self._decide(messages, last, selectors)

    async def _decide(self, messages, last, selectors):

        if self.turn == 1 and not self.opened:
            return _call("web_browser", {"operation": "open", "url": self.url}, "turn-1")
        if "browser_already_active" in last:
            self.opened = True
        if "Advanced browser session started" in last or "browser_already_active" in last:
            self.opened = True

        # Phase 1 — the observed live failure: four turns that inspect but never write.
        if self.turn <= 5:
            if "browser_not_started" in last:
                return _call("web_browser", {"operation": "open", "url": self.url}, f"turn-{self.turn}")
            operation = "snapshot" if self.turn % 2 else "read"
            return _call("web_browser", {"operation": operation}, f"turn-{self.turn}")

        # Phase 2 — obey the controller, using only selectors it named or the snapshot showed.
        hint = self._hint(messages)
        if hint and hint != self.applied_hint:
            operation, selector, text = self._parse_hint(hint)
            if operation == "type" and selector:
                self.applied_hint = hint
                self.typed.add(selector)
                return _call(
                    "web_browser",
                    {"operation": "type", "selector": selector, "text": text},
                    f"type-{self.turn}",
                )
            if operation == "click" and selector:
                self.applied_hint = hint
                self.clicked = True
                return _call(
                    "web_browser", {"operation": "click", "selector": selector}, f"click-{self.turn}"
                )

        for name in ("full_name", "email"):
            selector = f"#{name}"
            if selector in selectors and selector not in self.typed:
                value = "Ada Lovelace" if name == "full_name" else "ada@example.test"
                self.typed.add(selector)
                return _call(
                    "web_browser",
                    {"operation": "type", "selector": selector, "text": value},
                    f"fill-{self.turn}",
                )
            token = re.search(rf'"(#[^\"]*{name}[^\"]*)"', last)
            if token and token.group(1) not in self.typed:
                value = "Ada Lovelace" if name == "full_name" else "ada@example.test"
                self.typed.add(token.group(1))
                return _call(
                    "web_browser",
                    {"operation": "type", "selector": token.group(1), "text": value},
                    f"fill-{self.turn}",
                )

        if not self.clicked and "#save" in selectors:
            self.clicked = True
            self.trace.append(f"{self.turn}:click")
            return _call("web_browser", {"operation": "click", "selector": "#save"}, f"submit-{self.turn}")

        if self.clicked:
            self.trace.append(f"{self.turn}:stop")
            # The last snapshot is the evidence the controller checks; stop here and let the
            # controller's completion predicate decide whether the goal is really done.
            return {"tool_calls": []}
        self.trace.append(f"{self.turn}:snapshot")
        return _call("web_browser", {"operation": "snapshot"}, f"turn-{self.turn}")


def test_controller_steers_a_looping_planner_to_finish_a_typed_browser_goal(
    client, auth, tmp_path, monkeypatch
):
    if not _browser_available():
        pytest.skip(
            "Playwright Chromium is not installed here; the typed browser path is BLOCKED, not passed."
        )

    # The SSRF guard refuses loopback by design and has its own tests; a fixture page must be
    # reachable somehow, so *only* 127.0.0.1 is let through here and every other URL still goes
    # through the real check. This is harness setup, not a product capability.
    import app.tools.tinyfish.browser as browser_module

    real_validate = browser_module.validate_url

    async def local_validate(value, resolver=None):
        if re.match(r"^http://127\.0\.0\.1:\d+(/|$)", str(value)):
            return value
        return await real_validate(value, resolver)

    monkeypatch.setattr(browser_module, "validate_url", local_validate)

    server, url = _serve()
    prompt = PROMPT.format(url=url)
    headers = auth("looper@example.com")
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    client.put(
        "/tools/preferences",
        headers=headers,
        json={"computer_mode": "trusted", "workspace_roots": [str(tmp_path)], "default_mode": "auto"},
    )
    with SessionLocal() as db:
        message = Message(chat_id=chat_id, role="assistant", content="")
        db.add(message)
        db.commit()
        generation_id = message.id

    async def emit(event, value):
        return None

    context = ExecutionContext(
        user_id,
        chat_id,
        generation_id,
        ToolLimits(max_calls=40, hard_max_calls=60),
        emit,
        mode="auto",
        computer_mode="trusted",
        settings=WebSettings(
            computer_mode="trusted",
            workspace_roots=[str(tmp_path)],
            default_mode="auto",
            browser_mode="auto",
        ),
        user_prompt=prompt,
        host_online=False,
    )
    planner = LoopingPlanner(url)
    try:
        orchestrator = ToolOrchestrator(make_registry(), ToolExecutor(make_registry()))
        asyncio.run(orchestrator.prepare(planner, [{"role": "user", "content": prompt}], 0, context, {}))
    finally:
        server.shutdown()

    # -- the controller really intervened, and it named a concrete call
    assert planner.interventions, "the loop was never steered; browser_next_action produced no hint"
    assert any("operation=type" in text or "operation=click" in text for text in planner.interventions), (
        planner.interventions[-2:],
    )

    with SessionLocal() as db:
        events = db.scalars(select(TaskEvent).where(TaskEvent.task_id == context.task_id)).all()
        kinds = {event.kind for event in events}
        assert "BROWSER_NO_PROGRESS" in kinds, kinds

        row = db.scalar(select(LocalTask).where(LocalTask.id == context.task_id))
        assert row is not None
        contract = dict(row.facts or {}).get("goal_contract") or {}
        # Honest provenance: the contract was seeded, not declared by a live model.
        assert contract.get("source") in {"prompt", "seed", "test_harness", "deterministic"}, contract.get(
            "source"
        )

        facts = dict(row.facts or {})
        actions = [
            item
            for item in facts.get("verified") or []
            if isinstance(item, dict) and item.get("kind") == "BROWSER_ACTION"
        ]
        writes = [item for item in actions if item.get("operation") == "type" and item.get("ok")]
        submits = [
            item
            for item in actions
            if item.get("operation") == "click" and (item.get("submit_event") or item.get("submit_requests"))
        ]
        assert writes, "the browser never received a real write"
        assert submits, (
            "the form never produced a submit event",
            " ".join(planner.trace),
            [a for a in actions[-3:]],
        )
        # The live snapshot, not the attempt, is what proves the values.
        states = [
            item
            for item in facts.get("verified") or []
            if isinstance(item, dict) and item.get("kind") == "BROWSER_STATE"
        ]
        values = {
            str(element.get("value") or "")
            for state in states
            for element in state.get("elements") or []
            if isinstance(element, dict)
        }
        assert "Ada Lovelace" in values, values
        assert "ada@example.test" in values, values
        assert row.status == machine.COMPLETED, (
            row.status,
            row.last_error,
            row.completion_summary,
            row.verification,
        )


def test_browser_evidence_survives_compaction_and_reaches_facts():
    """A real submit event must survive the two metadata allowlists into the facts.

    Regression guard for the defect this test found: `compact_tool_output` and the orchestrator
    kept a hand-written metadata allowlist without any browser evidence, so `submit_event`,
    `elements` and `clicked_*` were dropped and `browser_submit` could never be verified.
    """
    from app.tools.local.compact import compact_tool_output
    from app.tools.local.facts import from_tool

    output = {
        "text": "Confirmed action completed.\nRegistry",
        "metadata": {
            "session_id": "s1",
            "current_url": "http://example.test/form",
            "title": "Registry",
            "elements": [
                {"tag": "input", "name": "full_name", "selector": "#full_name", "value": "Ada"}
            ],
            "clicked_tag": "button",
            "clicked_type": "submit",
            "clicked_label": "Save",
            "clicked_form": True,
            "submit_event": True,
            "submit_requests": 1,
            "document_requests": 0,
            "navigated": False,
            "url_before": "http://example.test/form",
            "form_method": "GET",
            "form_action": "http://example.test/form",
            "page_text_excerpt": "Registry",
        },
    }
    packed = compact_tool_output("web_browser", output, ())
    meta = packed.get("metadata") or {}
    assert meta.get("submit_event") is True, meta
    assert meta.get("clicked_type") == "submit", meta
    assert meta.get("elements"), meta

    facts = from_tool({}, "web_browser", packed, {"operation": "click", "selector": "#save"})
    actions = [item for item in facts.get("verified") or [] if item.get("kind") == "BROWSER_ACTION"]
    states = [item for item in facts.get("verified") or [] if item.get("kind") == "BROWSER_STATE"]
    assert actions and actions[0]["submit_event"] is True, actions
    assert actions[0]["in_form"] is True, actions
    assert states and states[0]["elements"][0]["value"] == "Ada", states


def _browser_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            browser.close()
        return True
    except Exception:  # noqa: BLE001 - missing binary or deps is BLOCKED, never a pass
        return False
