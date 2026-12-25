"""Isolate browser evidence rules. No network or credentials required."""
import pytest

from app.tools.local import goal_contract as gc

URL = "https://docs.example.org/reference"
READ = f"Открой {URL} и укажи заголовок. Только чтение."


@pytest.mark.parametrize(("request_text", "changes", "source", "ok"), [
    (READ, {}, "model", True),
    (f"Read-only. Open {URL}", {}, "model", True),
    (READ, {"url": URL + "/other"}, "model", False),
    (READ, {"verified": False}, "model", False),
    (READ, {"excerpt": ""}, "model", False),
    (READ, {"excerpt": "wrong content"}, "model", False),
    (READ, {"source_tool_run_id": ""}, "model", False),
    (READ, {}, "user", False),
    (READ + " Затем отправь форму.", {}, "model", False),
    (READ + " " + URL + "/other", {}, "model", False),
    (f"Submit the form at {URL}", {}, "model", False),
])
def test_browser_evidence(request_text, changes, source, ok):
    page = dict(kind="BROWSER_PAGE", verified=True, source_tool_run_id="run-1",
                url=URL, excerpt="Interface specification")
    page.update(changes)
    item = dict(id="d1", kind="browser_result", source=source, must_mention=["specification"])
    contract = dict(original_request=request_text, deliverables=[item])
    gaps = gc.unmet(contract, "", {"verified": [page]})
    assert (not gaps) == ok, gaps
