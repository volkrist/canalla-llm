"""The browser goal is a contract, not a text answer.

The model could open a page, type one field and conclude; the controller then closed the browser
and accepted "Original request is addressed". These tests require the requested actions, a submit,
and a post-submit observation before completion.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from app.tools.local import facts as factlog
from app.tools.local.browser_goal import goal_from_prompt, status, unmet
from app.tools.local.grounding import goal_met
from app.tools.local.plan import looks_like_autonomous
from app.tools.local.task import LocalTaskController

PROMPT = (
    "Open https://www.selenium.dev/selenium/web/web-form.html in the browser. "
    'Fill the text input named my-text with "Canalla", fill the textarea named my-textarea '
    'with "autonomous browser check", submit the form, and report the result.'
)


def _action(
    operation: str,
    at: str,
    selector: str = "",
    text: str = "",
    ok: bool = True,
    *,
    tag: str = "",
    kind: str = "",
    label: str = "",
) -> dict:
    return {
        "kind": "BROWSER_ACTION",
        "operation": operation,
        "selector": selector,
        "text": text,
        "tag": tag,
        "type": kind,
        "label": label,
        "ok": ok,
        "timestamp": at,
    }


def _page(at: str, url: str = "https://example.test/form", title: str = "Form") -> dict:
    return {"kind": "BROWSER_PAGE", "url": url, "title": title, "timestamp": at}


def _state(at: str, values: dict[str, str], url: str = "https://example.test/form") -> dict:
    return {
        "kind": "BROWSER_STATE",
        "url": url,
        "title": "Form",
        "timestamp": at,
        "elements": [{"selector": selector, "value": value} for selector, value in values.items()],
    }


def test_the_request_becomes_two_named_fields_and_a_submit():
    goal = goal_from_prompt(PROMPT)
    assert [item["name"] for item in goal["fields"]] == ["my-text", "my-textarea"]
    assert [item["value"] for item in goal["fields"]] == ["Canalla", "autonomous browser check"]
    assert goal["submit"] is True


def test_unquoted_values_are_still_understood():
    goal = goal_from_prompt(
        "Open https://example.test in the browser and fill the field named email with owner@example.test, "
        "then click the Save button."
    )
    assert goal["fields"][0] == {"name": "email", "value": "owner@example.test", "clause": goal["fields"][0]["clause"]}
    assert goal["clicks"] == 1
    assert goal["submit"] is False


def test_nothing_done_is_not_completion():
    goal = goal_from_prompt(PROMPT)
    missing = unmet({"verified": [_page("2026-12-12T03:00:00")]}, goal)
    assert "browser_field:my-text" in missing
    assert "browser_field:my-textarea" in missing
    assert "browser_submit" in missing


def test_one_fill_is_still_incomplete():
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _page("2026-12-12T03:00:00"),
            _action("type", "2026-12-12T03:00:01", "#my-text-id", "Canalla"),
            _state("2026-12-12T03:00:01.5", {"#my-text-id": "Canalla"}),
        ]
    }
    assert "browser_field:my-textarea" in unmet(facts, goal)
    assert "browser_field:my-text" not in unmet(facts, goal)


def test_a_wrong_value_does_not_satisfy_the_field():
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _action("type", "2026-12-12T03:00:01", "#my-text-id", "something else"),
            _action("type", "2026-12-12T03:00:02", "[name=my-textarea]", "autonomous browser check"),
        ]
    }
    assert "browser_field:my-text" in unmet(facts, goal)


def test_a_write_to_a_similarly_named_control_does_not_satisfy_the_field():
    """`my-textarea` used to match `my-text` because one name contains the other."""
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _action("type", "2026-12-12T03:00:02", "[name=my-textarea]", "autonomous browser check"),
            _state("2026-12-12T03:00:02.5", {"[name=my-textarea]": "autonomous browser check"}),
        ]
    }
    missing = unmet(facts, goal)
    assert "browser_field:my-text" in missing
    assert "browser_field:my-textarea" not in missing


def test_the_requested_value_is_compared_case_sensitively():
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _action("type", "2026-12-12T03:00:01", "#my-text-id", "canalla"),
            _action("type", "2026-12-12T03:00:02", "[name=my-textarea]", "autonomous browser check"),
            _state(
                "2026-12-12T03:00:02.5",
                {"#my-text-id": "canalla", "[name=my-textarea]": "autonomous browser check"},
            ),
        ]
    }
    assert "browser_field:my-text" in unmet(facts, goal)


def test_a_failed_action_does_not_satisfy_the_field():
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _action("type", "2026-12-12T03:00:01", "#my-text-id", "Canalla", ok=False),
            _action("type", "2026-12-12T03:00:02", "[name=my-textarea]", "autonomous browser check"),
            _state("2026-12-12T03:00:02.5", {"[name=my-textarea]": "autonomous browser check"}),
        ]
    }
    assert "browser_field:my-text" in unmet(facts, goal)


def test_two_fills_submit_and_a_changed_page_complete_the_goal():
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _page("2026-12-12T03:00:00"),
            _action("type", "2026-12-12T03:00:01", "#my-text-id", "Canalla"),
            _action("type", "2026-12-12T03:00:02", "[name=my-textarea]", "autonomous browser check"),
            _state(
                "2026-12-12T03:00:02.5",
                {"#my-text-id": "Canalla", "[name=my-textarea]": "autonomous browser check"},
            ),
            _action("click", "2026-12-12T03:00:04", "#submit", tag="button", label="Submit"),
            _page("2026-12-12T03:00:05", "https://example.test/result", "Submitted"),
        ]
    }
    assert unmet(facts, goal) == []
    assert status(facts)["typed"] == 2
    assert status(facts)["submitted"] == 1
    assert goal_met(facts, PROMPT) is True


def test_option_clicks_are_not_a_submit():
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _page("2026-12-12T03:00:00"),
            _action("type", "2026-12-12T03:00:01", "#my-text-id", "Canalla"),
            _action("type", "2026-12-12T03:00:02", "[name=my-textarea]", "x"),
            _state("2026-12-12T03:00:02.5", {"#my-text-id": "Canalla", "[name=my-textarea]": "x"}),
            _action("click", "2026-12-12T03:00:03", 'input[name="size"]', tag="input", kind="radio", label="Medium"),
            _action("click", "2026-12-12T03:00:04", 'input[name="topping"]', tag="input", kind="checkbox", label="Cheese"),
            _page("2026-12-12T03:00:05", "https://example.test/form", "Form"),
        ]
    }
    assert "browser_submit" in unmet(facts, goal)
    assert status(facts)["submitted"] == 0
    assert status(facts)["clicked"] == 2


def test_submit_without_a_result_page_is_incomplete():
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _page("2026-12-12T03:00:00"),
            _action("type", "2026-12-12T03:00:01", "#my-text-id", "Canalla"),
            _action("type", "2026-12-12T03:00:02", "[name=my-textarea]", "x"),
            _state("2026-12-12T03:00:02.5", {"#my-text-id": "Canalla", "[name=my-textarea]": "x"}),
            _action("click", "2026-12-12T03:00:04", "#submit", tag="button", label="Submit"),
        ]
    }
    assert "browser_result_unobserved" in unmet(facts, goal)


def test_a_click_that_leaves_the_page_unchanged_is_not_a_result():
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _page("2026-12-12T03:00:00"),
            _action("type", "2026-12-12T03:00:01", "#my-text-id", "Canalla"),
            _action("type", "2026-12-12T03:00:02", "[name=my-textarea]", "x"),
            _state("2026-12-12T03:00:02.5", {"#my-text-id": "Canalla", "[name=my-textarea]": "x"}),
            _action("click", "2026-12-12T03:00:04", "#submit", tag="button", label="Submit"),
            _page("2026-12-12T03:00:05", "https://example.test/form", "Form"),
        ]
    }
    assert "browser_result_unchanged" in unmet(facts, goal)


def test_a_visited_page_is_not_goal_met():
    facts = {"verified": [_page("2026-12-12T03:00:00")]}
    assert goal_met(facts, PROMPT) is False


def test_the_report_quotes_the_observed_result_page():
    from app.tools.local.grounding import fallback_answer

    facts = {
        "verified": [
            _page("2026-12-12T07:58:01", "https://example.test/form", "Form"),
            _action("type", "2026-12-12T07:58:02", 'input[name="custname"]', "Ada Lovelace"),
            _state("2026-12-12T07:58:02.5", {'input[name="custname"]': "Ada Lovelace"}),
            _action("click", "2026-12-12T07:58:03", "form > button", tag="button", label="Submit"),
            {
                "kind": "BROWSER_PAGE",
                "url": "https://example.test/post",
                "title": "Result",
                "excerpt": '{"custname": "Ada Lovelace", "comments": "canalla"}',
                "timestamp": "2026-12-12T07:58:04",
            },
        ]
    }
    answer = fallback_answer(
        facts,
        'Open https://example.test/form in the browser. Fill the field named custname with '
        '"Ada Lovelace", submit the form and report what you see.',
    )
    assert "custname = Ada Lovelace" in answer
    assert "Ada Lovelace" in answer and "canalla" in answer
    assert "https://example.test/post" in answer
    assert "Все запрошенные браузерные действия подтверждены" in answer
    """The 1.2.12 live run did type both fields and submit; only the fact log dropped them.

    These are the actions reconstructed from that run, in the same order, ending with the real
    result page recorded by the browser.
    """
    goal = goal_from_prompt(
        "Open https://www.selenium.dev/selenium/web/web-form.html in the browser. Inspect the page "
        'controls, fill the text input named my-text with "Canalla", fill the textarea named '
        'my-textarea with "autonomous browser check", submit the form, and report the confirmation '
        "message you actually see on the resulting page."
    )
    facts = {
        "verified": [
            _page(
                "2026-12-12T06:52:50",
                "https://www.selenium.dev/selenium/web/web-form.html",
                "Web form",
            ),
            _action("type", "2026-12-12T06:53:09", "#my-text-id", "Canalla"),
            _action("type", "2026-12-12T06:53:57", "[name=my-textarea]", "autonomous browser check"),
            _state(
                "2026-12-12T06:53:57.5",
                {"#my-text-id": "Canalla", "[name=my-textarea]": "autonomous browser check"},
            ),
            _action("click", "2026-12-12T06:54:04", "#submit", tag="button", label="Submit"),
            _page(
                "2026-12-12T06:54:05",
                "https://www.selenium.dev/selenium/web/submitted-form.html",
                "Web form - target page",
            ),
        ]
    }
    assert unmet(facts, goal) == []


def test_a_click_that_navigated_is_a_submit_even_without_element_metadata():
    """Replay of the failed 1.2.12 httpbin run: the submit click did navigate to /post.

    The fact log had no tag/label for the click, so the earlier classifier treated it as an
    option click and failed a form that had really been sent. The URL change is the proof.
    """
    goal = goal_from_prompt(
        'Open https://httpbin.org/forms/post in the browser. Fill the field named custname '
        'with "Ada Lovelace", fill the field named custtel with "555-0100", fill the field '
        'named comments with "Canalla autonomous browser run", then submit the form.'
    )
    facts = {
        "verified": [
            _page("2026-12-12T08:06:00", "https://httpbin.org/forms/post", ""),
            _action("type", "2026-12-12T08:06:01", 'input[name="custname"]', "Ada Lovelace"),
            _action("type", "2026-12-12T08:06:02", 'input[name="custtel"]', "555-0100"),
            {
                **_action("click", "2026-12-12T08:06:03", 'input[name="size"]'),
                "url": "https://httpbin.org/forms/post",
            },
            {
                **_action("click", "2026-12-12T08:06:04", 'input[name="topping"]'),
                "url": "https://httpbin.org/forms/post",
            },
            _action("type", "2026-12-12T08:06:05", 'textarea[name="comments"]', "Canalla autonomous browser run"),
            _state(
                "2026-12-12T08:06:05.5",
                {
                    'input[name="custname"]': "Ada Lovelace",
                    'input[name="custtel"]': "555-0100",
                    'textarea[name="comments"]': "Canalla autonomous browser run",
                },
            ),
            {
                **_action("click", "2026-12-12T08:06:06", "html > body > form > p:nth-of-type(6) > button"),
                "url": "https://httpbin.org/post",
            },
            _page("2026-12-12T08:06:07", "https://httpbin.org/post", "Confirmed action completed."),
        ]
    }
    assert unmet(facts, goal) == []
    assert status(facts)["submitted"] == 1


# --- an explicit browser goal is a task, not a chat turn --------------------------------


def test_a_fill_and_submit_request_opens_a_task():
    assert looks_like_autonomous(PROMPT) is True


def test_open_in_the_browser_opens_a_task():
    assert looks_like_autonomous("Open https://example.test in the browser and show me the page.") is True


def test_a_bare_url_does_not_create_an_execution_task():
    assert looks_like_autonomous("Summarize https://example.test/article") is False


# --- the facts layer must record what really happened -------------------------------------


def test_a_successful_type_is_recorded_as_a_browser_action():
    payload = factlog.from_tool(
        {},
        "web_browser",
        {
            "text": "ok",
            "metadata": {"current_url": "https://example.test/form", "title": "Form"},
        },
        {"operation": "type", "selector": "#my-text-id", "text": "Canalla"},
    )
    actions = [item for item in payload["verified"] if item["kind"] == "BROWSER_ACTION"]
    assert actions and actions[0]["ok"] is True
    assert actions[0]["operation"] == "type"
    assert actions[0]["selector"] == "#my-text-id"
    assert actions[0]["text"] == "Canalla"


def test_a_link_click_that_changes_the_url_is_not_a_submit():
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _page("2026-12-12T03:00:00"),
            _action("type", "2026-12-12T03:00:01", "#my-text-id", "Canalla"),
            _action("type", "2026-12-12T03:00:02", "[name=my-textarea]", "autonomous browser check"),
            _state(
                "2026-12-12T03:00:02.5",
                {"#my-text-id": "Canalla", "[name=my-textarea]": "autonomous browser check"},
            ),
            {
                **_action("click", "2026-12-12T03:00:03", "a[href='/next']", tag="a"),
                "url": "https://example.test/next",
            },
            _page("2026-12-12T03:00:04", "https://example.test/next", "Next"),
        ]
    }
    assert status(facts)["submitted"] == 0
    assert "browser_submit" in unmet(facts, goal)


def test_a_press_without_a_submit_event_is_not_a_submission():
    """Escape, Tab or an arrow key is also `press`. Only the form event proves a submit."""
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _page("2026-12-12T03:00:00"),
            _action("type", "2026-12-12T03:00:01", "#my-text-id", "Canalla"),
            _action("type", "2026-12-12T03:00:02", "[name=my-textarea]", "autonomous browser check"),
            {
                **_action("press", "2026-12-12T03:00:03", "#my-text-id", "Enter"),
                "tag": "input",
                "url": "https://example.test/form",
            },
        ]
    }
    assert "browser_submit" in unmet(facts, goal)


def test_a_refused_submission_is_not_complete_even_after_a_submit_event():
    goal = {"fields": [], "fills": 0, "clicks": 0, "submit": True, "url": "", "criteria": []}
    facts = {
        "verified": [
            _page("2026-12-12T03:00:00"),
            {
                **_action("click", "2026-12-12T03:00:04", "#submit", tag="button", label="Submit"),
                "submit_event": True,
                "submit_status": 422,
                "url": "https://example.test/form",
            },
            _page("2026-12-12T03:00:05", title="Error"),
        ]
    }
    assert status(facts)["submitted"] == 1
    assert any(
        gap.startswith("browser_submit_rejected:422") for gap in unmet(facts, goal)
    ), unmet(facts, goal)


def test_an_spa_submit_event_counts_without_a_url_change():
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _page("2026-12-12T03:00:00"),
            _action("type", "2026-12-12T03:00:01", "#my-text-id", "Canalla"),
            _action("type", "2026-12-12T03:00:02", "[name=my-textarea]", "autonomous browser check"),
            _state(
                "2026-12-12T03:00:02.5",
                {"#my-text-id": "Canalla", "[name=my-textarea]": "autonomous browser check"},
            ),
            {
                **_action("click", "2026-12-12T03:00:03", "#send", tag="button", label="Send"),
                "submit_event": True,
                "url": "https://example.test/form",
            },
            {
                "kind": "BROWSER_STATE",
                "url": "https://example.test/form",
                "title": "Form",
                "elements": [{"selector": "#result", "text": "Saved"}],
                "timestamp": "2026-12-12T03:00:04",
            },
        ]
    }
    assert unmet(facts, goal) == []


def test_a_later_edit_shown_by_a_snapshot_undoes_the_field():
    """The live value, not the history of a `type` call, decides whether a field is filled."""
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _page("2026-12-12T03:00:00"),
            _action("type", "2026-12-12T03:00:01", "#my-text-id", "Canalla"),
            {
                "kind": "BROWSER_STATE",
                "url": "https://example.test/form",
                "elements": [{"selector": "#my-text-id", "value": "changed by the page"}],
                "timestamp": "2026-12-12T03:00:02",
            },
        ]
    }
    assert "browser_field:my-text" in unmet(facts, goal)


def test_a_submit_before_the_last_field_is_not_a_completion():
    goal = goal_from_prompt(PROMPT)
    facts = {
        "verified": [
            _page("2026-12-12T03:00:00"),
            _action("type", "2026-12-12T03:00:01", "#my-text-id", "Canalla"),
            {
                **_action("click", "2026-12-12T03:00:02", "#submit", tag="button", label="Submit"),
                "submit_event": True,
                "url": "https://example.test/result",
            },
            _action("type", "2026-12-12T03:00:03", "[name=my-textarea]", "autonomous browser check"),
            _page("2026-12-12T03:00:04", "https://example.test/result", "Result"),
        ]
    }
    assert "browser_submit_before_fields" in unmet(facts, goal)


def test_a_required_click_is_not_skipped_because_a_form_was_submitted():
    goal = {"fields": [], "fills": 0, "clicks": 1, "submit": True, "url": "", "criteria": []}
    facts = {
        "verified": [
            _page("2026-12-12T03:00:00"),
            {
                **_action("press", "2026-12-12T03:00:01", "#my-text", "Enter"),
                "submit_event": True,
                "url": "https://example.test/result",
            },
            _page("2026-12-12T03:00:02", "https://example.test/result", "Result"),
        ]
    }
    assert "browser_click:0/1" in unmet(facts, goal)


def test_a_snapshot_records_the_live_values_as_a_fact():
    payload = factlog.from_tool(
        {},
        "web_browser",
        {
            "text": json.dumps(
                {
                    "url": "https://example.test/form",
                    "title": "Form",
                    "elements": [
                        {"selector": "#my-text-id", "name": "my-text", "value": "Canalla"}
                    ],
                }
            ),
            "metadata": {"current_url": "https://example.test/form", "title": "Form"},
        },
        {"operation": "snapshot"},
    )
    states = [item for item in payload["verified"] if item["kind"] == "BROWSER_STATE"]
    assert states and states[0]["elements"][0]["value"] == "Canalla"


def test_a_failed_action_is_recorded_as_not_ok_and_never_counts():
    goal = goal_from_prompt(PROMPT)
    payload = factlog.from_tool(
        {},
        "web_browser",
        {"error": "selector_not_found", "text": "", "metadata": {"session_status": "ERROR"}},
        {"operation": "type", "selector": "#my-text-id", "text": "Canalla"},
    )
    actions = [item for item in payload["verified"] if item["kind"] == "BROWSER_ACTION"]
    assert actions and actions[0]["ok"] is False
    assert "browser_field:my-text" in unmet(payload, goal)


def test_repeating_the_same_snapshot_does_not_flood_the_fact_log():
    output = {
        "text": "Form",
        "metadata": {"current_url": "https://example.test/form", "title": "Form"},
    }
    payload = factlog.from_tool({}, "web_browser", output, {"operation": "snapshot"})
    payload = factlog.from_tool(payload, "web_browser", output, {"operation": "snapshot"})
    pages = [item for item in payload["verified"] if item["kind"] == "BROWSER_PAGE"]
    assert len(pages) == 1
    changed = factlog.from_tool(
        payload,
        "web_browser",
        {
            "text": "Thanks",
            "metadata": {"current_url": "https://example.test/thanks", "title": "Thanks"},
        },
        {"operation": "snapshot"},
    )
    pages = [item for item in changed["verified"] if item["kind"] == "BROWSER_PAGE"]
    assert len(pages) == 2


# --- bounded continuation, not a bare failure --------------------------------------------


class _DummySession:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def commit(self):
        pass


def test_browser_field_writes_are_normal_changes_not_sensitive():
    from app.tools.policy import RiskLevel, effective_risk

    definition = SimpleNamespace(name="web_browser", risk_level=RiskLevel.READ)
    for operation in ("type", "select", "press", "download"):
        assert effective_risk(definition, SimpleNamespace(operation=operation)) == RiskLevel.NORMAL_CHANGE
    # A button's name is not an authorisation (owner directive 14 Dec 2026): a `submit` selector is
    # still a sensitive click unless the user's own assignment asked to submit that form.
    assert (
        effective_risk(definition, SimpleNamespace(operation="click", selector="#submit"))
        == RiskLevel.SENSITIVE
    )
    assert (
        effective_risk(
            definition,
            SimpleNamespace(operation="click", selector="#submit"),
            SimpleNamespace(user_prompt="Fill the form at https://example.test and submit it"),
        )
        == RiskLevel.NORMAL_CHANGE
    )
    assert (
        effective_risk(definition, SimpleNamespace(operation="click", selector="#delete-account"))
        == RiskLevel.SENSITIVE
    )
    assert effective_risk(definition, SimpleNamespace(operation="upload")) == RiskLevel.SENSITIVE
    assert effective_risk(definition, SimpleNamespace(operation="snapshot")) == RiskLevel.READ


def test_the_controller_names_the_exact_next_browser_call(monkeypatch):
    import app.database

    class _Db:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, model, key):
            return row

    state = {
        "kind": "BROWSER_STATE",
        "url": "https://demoqa.com/text-box",
        "timestamp": "2026-12-12T15:00:00",
        "elements": [
            {"tag": "input", "selector": "#userName", "text": "Full Name"},
            {"tag": "input", "selector": "#userEmail", "text": "name@example.com"},
            {"tag": "button", "selector": "#submit", "text": "Submit"},
        ],
    }
    contract = {
        "deliverables": [
            {"kind": "browser_fill", "target": "Full Name input", "value": "Canalla Agent"},
            {"kind": "browser_submit", "description": "submit"},
        ]
    }
    row = SimpleNamespace(
        status="EXECUTING",
        facts={"goal_contract": contract, "verified": [state]},
        success_criteria={},
    )
    monkeypatch.setattr(app.database, "SessionLocal", lambda: _Db())
    controller = LocalTaskController()
    hint = controller.browser_next_action(SimpleNamespace(task_id="t-1"))
    assert 'selector="#userName"' in hint and 'text="Canalla Agent"' in hint

    state_after = {
        **state,
        "timestamp": "2026-12-12T15:00:02",
        "elements": state["elements"],
    }
    row.facts["verified"].append(
        {
            "kind": "BROWSER_ACTION",
            "operation": "type",
            "selector": "#userName",
            "text": "Canalla Agent",
            "ok": True,
            "timestamp": "2026-12-12T15:00:01",
        }
    )
    row.facts["verified"].append(state_after)
    hint = controller.browser_next_action(SimpleNamespace(task_id="t-1"))
    assert 'selector="#submit"' in hint


def test_a_browser_task_is_never_trivial_even_with_no_tool_yet():
    row = SimpleNamespace(
        tool_calls_used=0,
        facts={},
        success_criteria={"browser": goal_from_prompt(PROMPT)},
    )
    assert LocalTaskController._trivial(row) is False


def test_a_plain_question_with_no_observable_output_is_trivial():
    row = SimpleNamespace(tool_calls_used=0, facts={}, success_criteria={"all": ["answer"]})
    assert LocalTaskController._trivial(row) is True


def test_the_controller_names_the_gaps_and_continues_three_times(monkeypatch):
    import app.database
    import app.tools.local.journal as journal

    monkeypatch.setattr(app.database, "SessionLocal", _DummySession)
    monkeypatch.setattr(journal, "append_event", lambda *args, **kwargs: None)
    controller = LocalTaskController()
    row = SimpleNamespace(id="task-1", facts={}, status="EXECUTING")
    monkeypatch.setattr(controller, "_row", lambda db, context: row)
    monkeypatch.setattr(controller, "completion_gaps", lambda context: ["browser_submit"])
    for attempt in range(1, 4):
        text, gaps = controller.completion_intervention(SimpleNamespace(), "fill and submit")
        assert gaps == ["browser_submit"]
        assert "browser_submit" in text
        assert f"attempt {attempt} of 3" in text
    text, gaps = controller.completion_intervention(SimpleNamespace(), "fill and submit")
    assert text == "" and gaps == ["browser_submit"]


def test_progress_resets_the_continuation_budget(monkeypatch):
    import app.database
    import app.tools.local.journal as journal

    monkeypatch.setattr(app.database, "SessionLocal", _DummySession)
    monkeypatch.setattr(journal, "append_event", lambda *args, **kwargs: None)
    controller = LocalTaskController()
    row = SimpleNamespace(id="task-2", facts={}, status="EXECUTING")
    monkeypatch.setattr(controller, "_row", lambda db, context: row)
    gaps = ["browser_field:my-text", "browser_field:my-textarea", "browser_submit"]
    monkeypatch.setattr(controller, "completion_gaps", lambda context: list(gaps))
    for _ in range(3):
        assert controller.completion_intervention(SimpleNamespace(), "go")[0]
    text, _ = controller.completion_intervention(SimpleNamespace(), "go")
    assert text == ""
    gaps.pop(0)  # one field is now filled: real progress
    text, _ = controller.completion_intervention(SimpleNamespace(), "go")
    assert text and "attempt 1 of 3" in text
