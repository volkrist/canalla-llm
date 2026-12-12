"""Free, real-Chromium proof of the product browser contract (no GPU, no TinyFish minutes).

It drives the *provider* the model uses (`web_execute`), not the controller in isolation, and feeds
every tool result into the same fact layer the task controller reads. The final verdict is the
product's own `browser_goal.unmet`, so this script cannot pass on a hand-written string.

Covered: open, snapshot with field values, two named fields, submit, result page, frames, tabs,
download into the workspace, upload from an allowed workspace path.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps" / "backend"))
os.environ.setdefault("JWT_SECRET", "browser-contract-free-0123456789abcdef")
os.environ["ALEX_BROWSER_LOCAL"] = "1"

import app.tools.tinyfish.browser as browser_module
from app.tools.local import facts as factlog
from app.tools.local.browser_goal import goal_from_prompt, unmet

FORM = """<!doctype html><html><body>
<h1>Web form</h1>
<form action="/result" method="get">
  <label>Text input <input name="my-text" id="my-text-id"></label>
  <label>Textarea <textarea name="my-textarea"></textarea></label>
  <label>File <input type="file" name="doc"></label>
  <button id="submit" type="submit">Submit</button>
</form>
<a href="/download">Download report</a>
</body></html>"""

RESULT = """<!doctype html><html><body><h1>Web form - target page</h1>
<div id="received">Received!</div>
<p id="echo">{echo}</p>
</body></html>"""

FRAME = """<!doctype html><html><body><h1>Outer</h1>
<iframe name="inner" src="/inner"></iframe></body></html>"""

INNER = """<!doctype html><html><body>
<input name="frame-field" id="frame-field">
<button type="button" onclick="document.getElementById('frame-out').textContent =
  document.getElementById('frame-field').value">Apply</button>
<div id="frame-out"></div></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, body: str, content_type="text/html; charset=utf-8", extra=None):
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        split = urlsplit(self.path)
        if split.path == "/form":
            self._send(FORM)
        elif split.path == "/result":
            query = parse_qs(split.query)
            echo = " | ".join(f"{key}={value[0]}" for key, value in query.items())
            self._send(RESULT.format(echo=echo))
        elif split.path == "/frame":
            self._send(FRAME)
        elif split.path == "/inner":
            self._send(INNER)
        elif split.path == "/download":
            self._send(
                "report contents\n",
                content_type="text/plain",
                extra={"Content-Disposition": 'attachment; filename="report.txt"'},
            )
        else:
            self._send("<h1>not found</h1>")


async def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    async def allow(value, _resolver=None):
        return value

    browser_module.validate_url = allow

    workspace = Path(tempfile.mkdtemp(prefix="canalla-browser-"))
    upload_file = workspace / "upload.txt"
    upload_file.write_text("uploaded by the browser test\n", encoding="utf-8")

    class Client:
        settings = SimpleNamespace(
            tinyfish_api_key=SimpleNamespace(get_secret_value=lambda: ""),
            tinyfish_browser_minute_price=0,
        )

    provider = browser_module.TinyFishBrowserProvider(client=Client())
    context = SimpleNamespace(
        user_id="free-check",
        run_id="free-check",
        task_id=None,
        resolver=None,
        secrets=(),
        workspace=SimpleNamespace(primary_root=str(workspace), allowed_roots=[str(workspace)]),
        progress=lambda **kwargs: _noop(),
    )

    prompt = (
        f"Open {base}/form in the browser. Fill the text input named my-text with "
        '"Canalla", fill the textarea named my-textarea with "autonomous browser check", '
        "submit the form and report the confirmation you actually see."
    )
    goal = goal_from_prompt(prompt)
    facts: dict = {}
    actions = []

    async def call(**kwargs):
        args = browser_module.WebBrowserArgs(**kwargs)
        result = await provider.web_execute(args, context)
        nonlocal facts
        facts = factlog.from_tool(
            facts,
            "web_browser",
            {
                "text": result.text,
                "sources": result.sources,
                "metadata": result.metadata,
                "window": None,
            },
            args.model_dump(exclude_none=True),
        )
        actions.append(
            {
                "operation": kwargs.get("operation"),
                "selector": kwargs.get("selector"),
                "text": kwargs.get("text"),
                "url": result.metadata.get("current_url"),
                "tag": result.metadata.get("clicked_tag"),
                "type": result.metadata.get("clicked_type"),
                "label": result.metadata.get("clicked_label"),
                "text_excerpt": result.text[:200],
            }
        )
        return result

    await call(operation="open", url=f"{base}/form")
    snapshot = await call(operation="snapshot")
    elements = json.loads(snapshot.text)["elements"]
    by_name = {item["name"]: item for item in elements if item.get("name")}
    assert by_name["my-text"].get("value", "") == "", by_name["my-text"]

    await call(operation="type", selector=by_name["my-text"]["selector"], text="Canalla")
    typed_once = list(unmet(facts, goal))
    await call(operation="type", selector=by_name["my-textarea"]["selector"], text="autonomous browser check")
    before_submit = list(unmet(facts, goal))

    # Upload from an allowed path, before the form is submitted.
    await call(operation="upload", selector='input[type="file"]', path=str(upload_file))
    file_count = await provider._owned_session("free-check").page.evaluate(
        "() => document.querySelector('input[type=file]').files.length"
    )

    submit = next(item for item in elements if item["tag"] == "button")
    submitted = await call(operation="click", selector=submit["selector"])
    after_submit = list(unmet(facts, goal))

    # Frames: snapshot lists the iframe, and a control inside it is addressable.
    await call(operation="open", url=f"{base}/frame")
    frame_snapshot = await call(operation="snapshot")
    frame_payload = json.loads(frame_snapshot.text)
    frame_descriptor = frame_payload["frames"][0]
    frame_index = str(frame_descriptor["index"])
    inside = await call(operation="snapshot", frame=frame_index)
    frame_elements = json.loads(inside.text)["elements"]
    field = next(item for item in frame_elements if item.get("name") == "frame-field")
    await call(
        operation="type",
        selector=field["selector"],
        text="inside-frame",
        frame=frame_index,
    )
    frame_value = frame_payload["url"] and await _frame_value(provider, "free-check")

    # Tabs: a second page becomes visible and switchable.
    session = provider._owned_session("free-check")
    second = await session.context_obj.new_page()
    await second.goto(f"{base}/inner", wait_until="domcontentloaded")
    tabs = json.loads((await call(operation="tabs")).text)
    await call(operation="tab", amount=1)
    active_after_tab = json.loads((await call(operation="tabs")).text)
    await call(operation="tab", amount=0)

    # Download into the workspace.
    await call(operation="open", url=f"{base}/form")
    await call(operation="download", selector='a[href="/download"]')
    downloaded = sorted((workspace / "downloads").glob("report*.txt"))
    download_text = downloaded[0].read_text(encoding="utf-8").strip() if downloaded else ""

    await call(operation="close")
    await provider.close_all()
    server.shutdown()

    report = {
        "goal": goal,
        "elements_with_values": len(elements),
        "typed_first_field": by_name["my-text"]["selector"],
        "missing_after_one_fill": typed_once,
        "missing_before_submit": before_submit,
        "missing_after_submit": after_submit,
        "submitted_url": submitted.metadata.get("current_url"),
        "file_input_count": file_count,
        "frame_selector": frame_descriptor["selector"],
        "frame_elements": len(frame_elements),
        "frame_value": frame_value,
        "tabs": tabs,
        "active_after_tab": active_after_tab,
        "download_path": str(downloaded[0]) if downloaded else "",
        "download_text": download_text,
        "actions": actions,
        "ok": (
            not after_submit
            and before_submit
            and after_submit != before_submit
            and file_count == 1
            and frame_value == "inside-frame"
            and len(tabs) >= 2
            and any(item.get("active") for item in active_after_tab)
            and download_text == "report contents"
        ),
    }
    print(json.dumps(report, indent=1, ensure_ascii=False))
    return 0 if report["ok"] else 1


async def _noop():
    return None


async def _frame_value(provider, user_id):
    session = provider._owned_session(user_id)
    page = session.page
    frame = next((item for item in page.frames if item != page.main_frame), None)
    if frame is None:
        return ""
    return await frame.locator("#frame-field").input_value()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
