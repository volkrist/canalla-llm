"""A durable action contract for browser assignments.

An `open` or a single `type` is not the user's goal. This module turns the browser verbs in the
request ("fill the text input named my-text with Canalla", "submit the form", "click Save") into a
small, checkable contract, records the real browser actions the task performed, and refuses to
close the session or complete the task while an action is still missing.

The parser is generic: it reads imperative verbs and quoted values from the user's own sentence.
It knows nothing about any acceptance fixture, field name or site.
"""

from __future__ import annotations

import re

BROWSER = re.compile(r"(?i)(\bbrowser\b|\bбраузер|https?://|\bсайт|\bстраниц\w*|\b(?:site|page)\b(?!\.\w))")
FILL_VERB = re.compile(r"(?i)\b(fill|type|enter|input|set|введ\w*|заполн\w*)\b")
SUBMIT = re.compile(r"(?i)\b(submit|отправ\w*|подтверд\w*)\b")
CLICK = re.compile(r"(?i)\b(click|press|нажм\w*)\b")
QUOTED = re.compile(r"[\"'`«“]([^\"'`»”]{1,200})[\"'`»”]")
NAMED = re.compile(
    r"(?i)\b(?:named|called|name|id|field|поле)\b(?:\s+(?:named|called|name))?\s*[=:]?\s*[\"'`#]?([A-Za-z][\w\-.]{0,60})"
)
HASH_NAME = re.compile(r"#([A-Za-z][\w\-.]{0,60})")

WRITE_OPS = {"type", "select"}
CLICK_OPS = {"click", "press"}
SUBMIT_WORDS = ("submit", "send", "save", "отправ", "подтверд", "сохран")
_WORD = re.compile(r"[\w.\-]+")


def _is_submit_action(item: dict, before_url: str = "") -> bool:
    """Was this action a form submission rather than an option inside the form?

    A tag name is a hint; the page event is the fact. A real `submit` event, a document/XHR POST
    with form data, or a navigation are direct evidence and cover classic forms, SPA handlers and
    Enter presses alike. Without such evidence a click counts only when the element *is* a submit
    control. `press` alone is never a submission: pressing Escape or Tab is not sending a form.
    """
    # A form event or a POST with form data is direct proof. A submit event can only come from a
    # form, so it does not need a descriptor.
    if item.get("submit_event") or item.get("submit_requests"):
        return True
    current = _norm(item.get("url"))
    before = _norm(before_url) or _norm(item.get("url_before"))
    changed_url = bool(current and before and current != before)
    tag = str(item.get("tag") or "").casefold()
    kind = str(item.get("type") or "").casefold()
    label = str(item.get("label") or "").casefold()
    selector = str(item.get("selector") or "").casefold()
    # A selector path that passes through a `<form>` is form context even when older evidence
    # did not carry `in_form`. A bare button/link outside a form is not.
    in_form = bool(item.get("in_form")) or bool(
        re.search(r"(?:^|>)\s*form\s*(?:>|$)", selector)
    )
    submit_control = kind in {"submit", "image"} or (
        tag == "button"
        and kind in {"", "submit"}
        and (
            any(word in label for word in SUBMIT_WORDS)
            or any(word in selector for word in SUBMIT_WORDS)
        )
    )
    if submit_control:
        return True
    if changed_url or item.get("navigated"):
        # A link click also changes the URL. It is a submission only when the action happened
        # inside a form (or the element itself is a submit control, handled above).
        return in_form
    if tag == "input":
        return kind in {"submit", "image"}
    if str(item.get("operation") or "") in CLICK_OPS and any(word in selector for word in SUBMIT_WORDS):
        return in_form or submit_control
    return False


_RESERVED = {
    "with",
    "the",
    "and",
    "an",
    "value",
    "then",
    "named",
    "as",
    "to",
    "in",
    "on",
    "please",
    "form",
    "page",
    "button",
    # A human label is not an HTML control name. `the Full Name field with ...` used to create a
    # required field literally named `field`, which no page can satisfy. Words that are plausible
    # *explicit* names (email, address) are deliberately not reserved: `named email` is a name.
    "field",
}


def _split_clauses(text: str) -> list[str]:
    """Split on sentence/comma boundaries that are *outside* quotes.

    Quoted values may contain commas, and one sentence may carry several fills, so a plain
    regex would merge them or cut a value in half.
    """
    out: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    pairs = {'"': '"', "'": "'", "`": "`", "«": "»", "“": "”"}
    text = text or ""
    for index, char in enumerate(text):
        if quote is None and char in pairs:
            quote = char
        elif quote is not None and char == pairs[quote]:
            quote = None
        following = text[index + 1] if index + 1 < len(text) else " "
        boundary = quote is None and char in ".;!?\n," and (following.isspace() or char == "\n")
        if boundary:
            clause = "".join(buf).strip()
            if clause:
                out.append(clause)
            buf = []
        else:
            buf.append(char)
    clause = "".join(buf).strip()
    if clause:
        out.append(clause)
    return out


def _field_from_clause(clause: str) -> dict | None:
    """Extract `fill <...> named X with "Y"` from one clause, without guessing across clauses."""
    if not FILL_VERB.search(clause):
        return None
    named = NAMED.search(clause)
    name = named.group(1) if named else ""
    if not name:
        hashed = HASH_NAME.search(clause)
        name = hashed.group(1) if hashed else ""
    explicit = bool(
        named and re.search(r"(?i)\b(?:named|called)\b", clause[: named.end()])
    )
    if not name or (not explicit and name.casefold() in _RESERVED):
        return None
    value = ""
    quoted = QUOTED.search(clause, named.end() if named else 0) or QUOTED.search(clause)
    if quoted:
        value = quoted.group(1)
    else:
        after = re.search(
            r"(?i)\b(?:with|as|value|значение|=|:)\s*([^;]{1,120})",
            clause[named.end() :] if named else clause,
        )
        if after:
            value = after.group(1).strip().strip("\"'`«»“”")
    return {"name": name, "value": value[:200], "clause": clause[:200]}


_PROHIBITION = re.compile(
    r"(?i)\b(?:не(?!\s+только\b)|нельзя|запрещ\w*|без|никогда|избегай|"
    r"not(?!\s+only\b)|never|don['’]t|do\s+not|without|avoid|no)\b"
)


def _requested_actions(text: str) -> list[str]:
    """A prohibition cannot become a positive completion requirement."""
    # Keep a negative list together until its final noun, even across commas.
    text = re.sub(r"(?i)\bбез\b[^.!?;\n]{0,150}?\bотправки\b", "без передачи", text)
    result = []
    for clause in _split_clauses(text):
        masked = QUOTED.sub(lambda match: " " * len(match[0]), clause)
        # Only trim the action list when an action actually follows the negative.
        # Preserve requested fields before it and quoted values like "no thanks".
        for negative in _PROHIBITION.finditer(masked):
            tail = masked[negative.end():]
            if SUBMIT.search(tail) or CLICK.search(tail) or FILL_VERB.search(tail):
                clause = clause[:negative.start()].strip()
                break
        if clause:
            result.append(clause)
    return result


def goal_from_prompt(prompt: str) -> dict | None:
    text = prompt or ""
    if not BROWSER.search(text):
        return None
    fields: list[dict] = []
    clauses = _requested_actions(text)
    for clause in clauses:
        field = _field_from_clause(clause)
        if field and field["name"] not in {item["name"] for item in fields}:
            fields.append(field)
    text = " ".join(clauses)
    fills = len(fields) or len(FILL_VERB.findall(text))
    submit = bool(SUBMIT.search(text))
    clicks = len(CLICK.findall(text))
    if not fills and not submit and not clicks:
        return None
    url = (re.search(r"https?://\S+", text) or [None])[0]
    criteria: list[str] = []
    if fields:
        criteria.append(
            "Fill " + ", ".join(item["name"] for item in fields) + " through the browser"
        )
    elif fills:
        criteria.append(f"Fill {fills} requested control(s) through the browser")
    if submit:
        criteria.append("Submit the form and observe the resulting page")
    elif clicks:
        criteria.append(f"Click {clicks} requested control(s)")
    return {
        "fills": fills,
        "fields": fields,
        "submit": submit,
        "clicks": clicks,
        "url": url,
        "criteria": criteria,
    }


def _items(facts: dict) -> list[dict]:
    return [
        item
        for item in (facts or {}).get("verified") or []
        if isinstance(item, dict) and item.get("kind") == "BROWSER_ACTION"
    ]


def _states(facts: dict) -> list[dict]:
    return [
        item
        for item in (facts or {}).get("verified") or []
        if isinstance(item, dict) and item.get("kind") == "BROWSER_STATE"
    ]


def _state_before(facts: dict, moment: str) -> dict:
    if not moment:
        return (_states(facts) or [{}])[-1]
    before = [
        item
        for item in _states(facts)
        if str(item.get("timestamp") or "") < moment
    ]
    return before[-1] if before else {}


def _state_after(facts: dict, moment: str) -> dict:
    after = [
        item
        for item in _states(facts)
        if str(item.get("timestamp") or "") >= moment
    ]
    return after[-1] if after else {}


def _state_value(state: dict, name: str) -> str | None:
    """The live value of a control in an observed snapshot, or None when it is absent."""
    elements = (state or {}).get("elements") or []
    for element in elements:
        if not isinstance(element, dict):
            continue
        selector = str(element.get("selector") or "")
        if _selector_matches(selector, name):
            return str(element.get("value") if element.get("value") is not None else "")
    return None


def _state_signature(state: dict) -> tuple:
    elements = (state or {}).get("elements") or []
    return tuple(
        (
            str(item.get("selector") or ""),
            str(item.get("value") or ""),
            bool(item.get("checked")),
            str(item.get("text") or ""),
        )
        for item in elements
        if isinstance(item, dict)
    )


def _ok(item: dict) -> bool:
    return bool(item.get("ok", False))


def _norm(value) -> str:
    return str(value or "").strip().casefold()


def _selector_matches(selector: str, name: str) -> bool:
    """`#my-text`, `input[name="my-text"]` and `my-text` all name the same control.

    A plain substring test made `my-text` match `my-textarea`: filling the textarea could satisfy
    a required text input. A token matches only when it is equal, or when the extra part is a
    separator (`my-text` / `my-text-id`), never when it is another word (`my-textarea`).
    """
    needle = _norm(name).lstrip("#.")
    if not needle:
        return False
    tokens = [token for token in re.split(r"[^a-z0-9_.\-]+", _norm(selector)) if token]
    for token in tokens:
        if token == needle:
            return True
        if token.startswith(needle) and token[len(needle) :][:1] in {"-", "_", "."}:
            return True
        if needle.startswith(token) and needle[len(token) :][:1] in {"-", "_", "."}:
            return True
    return False


def _fields_done(items: list[dict], fields: list[dict], state: dict | None = None) -> list[dict]:
    """Which requested controls hold their value *now*, not merely once.

    The live snapshot is the only accepted source for the current value. A `type` call proves an
    attempt; it does not prove that the field still holds the value after a re-render, a reset or
    a validation failure.
    """
    del items
    done: list[dict] = []
    for field in fields:
        live = _state_value(state or {}, field["name"])
        if live is not None and (
            not field.get("value") or live.strip() == str(field["value"]).strip()
        ):
            done.append(field)
    return done


def _unique(actions: list[dict]) -> list[str]:
    seen: list[str] = []
    for item in actions:
        key = _norm(item.get("selector")) or _norm(item.get("url"))
        if key and key not in seen:
            seen.append(key)
    return seen


def status(facts: dict) -> dict:
    items = [item for item in _items(facts) if _ok(item)]
    typed = [item for item in items if str(item.get("operation") or "") in WRITE_OPS]
    clicks = [item for item in items if str(item.get("operation") or "") in CLICK_OPS]
    # `press` is a key event, not a clicked control. It can still *submit* (Enter) when the page
    # proves a submit event, but it does not satisfy a request to click something.
    required_clicks = [item for item in clicks if str(item.get("operation") or "") == "click"]
    pages = sorted(
        (
            item
            for item in (facts or {}).get("verified") or []
            if isinstance(item, dict)
            and item.get("kind") == "BROWSER_PAGE"
            and str(item.get("url") or "")
        ),
        key=lambda item: str(item.get("timestamp") or ""),
    )
    submitted = []
    for item in clicks:
        at = str(item.get("timestamp") or "")
        before = next(
            (page for page in reversed(pages) if str(page.get("timestamp") or "") < at),
            None,
        )
        if _is_submit_action(item, str((before or {}).get("url") or "")):
            submitted.append(item)
    return {
        "typed": len(_unique(typed)),
        "typed_actions": typed,
        "clicked": len(_unique(required_clicks)),
        "click_actions": clicks,
        "submitted": len(_unique(submitted)),
        "submit_actions": submitted,
        "actions": items,
    }


def _last_submit_time(status_state: dict) -> str:
    submitted = status_state["submit_actions"]
    return max((str(item.get("timestamp") or "") for item in submitted), default="")


def _last_write_time(items: list[dict]) -> str:
    return max(
        (
            str(item.get("timestamp") or "")
            for item in items
            if str(item.get("operation") or "") in WRITE_OPS and _ok(item)
        ),
        default="",
    )


def unmet(facts: dict, goal: dict) -> list[str]:
    state = status(facts)
    missing: list[str] = []
    fields = goal.get("fields") or []
    submitted_at = _last_submit_time(state)
    # The authoritative state is a snapshot taken *after* the last write and before the submit:
    # that is what the form actually sent. A snapshot older than the write would still show empty
    # inputs, and a post-submit page may no longer contain the inputs at all.
    last_write = _last_write_time(state["actions"])
    live_state: dict = {}
    if last_write:
        candidates = [
            item
            for item in _states(facts)
            if str(item.get("timestamp") or "") >= last_write
            and (not submitted_at or str(item.get("timestamp") or "") < submitted_at)
        ]
        live_state = candidates[-1] if candidates else {}
    elif _states(facts):
        live_state = _states(facts)[-1]
    if fields:
        done = {item["name"] for item in _fields_done(state["actions"], fields, live_state)}
        for field in fields:
            if field["name"] not in done:
                missing.append(f"browser_field:{field['name']}")
    elif goal.get("fills") and state["typed"] < int(goal["fills"]):
        missing.append(f"browser_fill:{state['typed']}/{goal['fills']}")
    # A click the user asked for is an obligation of its own; it must not be skipped merely
    # because the same sentence also asks to submit a form.
    required_clicks = int(goal.get("clicks") or 0)
    if required_clicks and state["clicked"] < required_clicks:
        missing.append(f"browser_click:{state['clicked']}/{required_clicks}")
    if goal.get("submit"):
        if not state["submitted"]:
            missing.append("browser_submit")
        elif _last_write_time(state["actions"]) > submitted_at:
            # The form was sent before the last required field was written: the submitted body
            # did not contain what the user asked for.
            missing.append("browser_submit_before_fields")
        else:
            pages = [
                item
                for item in (facts or {}).get("verified") or []
                if isinstance(item, dict) and item.get("kind") == "BROWSER_PAGE"
            ]
            before = [
                item for item in pages if str(item.get("timestamp") or "") < submitted_at
            ]
            after = [
                item for item in pages if str(item.get("timestamp") or "") >= submitted_at
            ]
            observed_page = bool(after)
            changed = False
            if before and after:
                last_before = before[-1]
                changed = any(
                    _norm(item.get("url")) != _norm(last_before.get("url"))
                    or _norm(item.get("title")) != _norm(last_before.get("title"))
                    or _norm(item.get("excerpt")) != _norm(last_before.get("excerpt"))
                    for item in after
                )
            state_before = _state_before(facts, submitted_at)
            state_after = _state_after(facts, submitted_at)
            changed_state = bool(state_before and state_after) and (
                _norm(state_before.get("url")) != _norm(state_after.get("url"))
                or _norm(state_before.get("title")) != _norm(state_after.get("title"))
                or _state_signature(state_before) != _state_signature(state_after)
            )
            # A request the application refused (4xx/5xx) is not an accepted submission, even
            # though the click really sent it and the SPA may have re-rendered an error message.
            rejected = max(
                (
                    int(action.get("submit_status") or 0)
                    for action in state["submit_actions"]
                    if isinstance(action, dict)
                    and str(action.get("timestamp") or "") >= submitted_at
                ),
                default=0,
            )
            if rejected >= 400:
                missing.append(f"browser_submit_rejected:{rejected}")
            elif not observed_page and not state_after:
                missing.append("browser_result_unobserved")
            elif before and after and not changed and not changed_state:
                # The same page came back after the click and the DOM is identical: the form
                # most likely did not submit. Ask for an observation that proves a transition.
                missing.append("browser_result_unchanged")
    return missing


def summary(facts: dict, goal: dict) -> str:
    missing = unmet(facts, goal)
    if not missing:
        return "browser goal satisfied"
    return "browser actions still missing: " + ",".join(missing[:8])
