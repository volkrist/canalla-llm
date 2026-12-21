"""The browser exposes a page the model can reason about, not just its body text.

A live browser task fails when the model can see text but not the controls: it guesses selectors,
clicks the wrong thing and never recovers. `snapshot` returns the interactive elements with a
stable selector for each, and `scroll` changes the viewport. These tests use a fake Playwright page
so they are free and deterministic.
"""

from __future__ import annotations

import asyncio
import json

from app.tools.tinyfish.browser import (
    BrowserController,
    BrowserReadArgs,
    BrowserWriteArgs,
    WebBrowserArgs,
)


class FakePage:
    url = "https://example.com/form"

    async def title(self):
        return "Example form"

    async def evaluate(self, script, arg=None):
        if arg is not None:
            self.scrolled = arg
            return None
        return [
            {
                "index": 0,
                "tag": "input",
                "type": "text",
                "role": "",
                "name": "email",
                "id": "",
                "text": "",
                "href": "",
                "checked": False,
                "disabled": False,
                "selector": 'form > input[name="email"]',
                "visible": True,
            }
        ]


class FakeSession:
    active = True

    def __init__(self):
        self.page = FakePage()


def _resolver(host):
    async def resolve():
        return ["93.184.216.34"]

    return resolve()


def test_snapshot_returns_selectors_and_page_identity():
    result = asyncio.run(
        BrowserController().execute(
            FakeSession(),
            BrowserReadArgs(session_id="s1", action="snapshot"),
            resolver=_resolver,
        )
    )
    payload = json.loads(result)
    assert payload["url"] == "https://example.com/form"
    assert payload["title"] == "Example form"
    assert payload["elements"][0]["selector"] == 'form > input[name="email"]'


def test_scroll_passes_the_amount_to_the_page():
    session = FakeSession()
    result = asyncio.run(
        BrowserController().execute(
            session,
            BrowserReadArgs(session_id="s1", action="scroll", amount=-400),
            resolver=_resolver,
        )
    )
    assert "Scrolled" in result
    assert session.page.scrolled == -400


def test_write_actions_are_typed():
    assert BrowserWriteArgs(session_id="s", action="press", selector="#q", text="Enter").action == "press"
    assert BrowserWriteArgs(session_id="s", action="select", selector="#q", text="one").action == "select"
    assert WebBrowserArgs(operation="snapshot").operation == "snapshot"
    assert WebBrowserArgs(operation="scroll", amount=-300).amount == -300
