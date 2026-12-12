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

BROWSER = re.compile(r"(?i)(\bbrowser\b|\bбраузер|https?://)")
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
    """Was this click a form submission rather than an option inside the form?

    A radio button, a checkbox and the submit button are all `click`. Treating every click as
    a submit let a run complete after ticking two options without ever sending the form.
    A click that actually moved the browser is a submission regardless of the element metadata.
    """
    current = _norm(item.get("url"))
    if current and before_url and current != _norm(before_url):
        return True
    if str(item.get("operation") or "") == "press":
        # Enter in a field submits the form it belongs to.
        return True
    tag = str(item.get("tag") or "").casefold()
    kind = str(item.get("type") or "").casefold()
    label = str(item.get("label") or "").casefold()
    selector = str(item.get("selector") or "").casefold()
    if kind in {"submit", "image"}:
        return True
    if tag == "button":
        return kind in {"", "submit"} or any(word in label for word in SUBMIT_WORDS)
    if tag == "input":
        return kind in {"submit", "image"}
    # Older evidence carries no element descriptor: only an explicit submit-like selector counts.
    if any(word in selector for word in SUBMIT_WORDS):
        return True
    final = selector.rsplit(">", 1)[-1].strip()
    return final.startswith("button")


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
    if not name or name.casefold() in _RESERVED:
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


def goal_from_prompt(prompt: str) -> dict | None:
    text = prompt or ""
    if not BROWSER.search(text):
        return None
    fields: list[dict] = []
    for clause in _split_clauses(text):
        field = _field_from_clause(clause)
        if field and field["name"] not in {item["name"] for item in fields}:
            fields.append(field)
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


def _ok(item: dict) -> bool:
    return bool(item.get("ok", False))


def _norm(value) -> str:
    return str(value or "").strip().casefold()


def _selector_matches(selector: str, name: str) -> bool:
    """`#my-text`, `input[name="my-text"]` and `my-text` all name the same control."""
    needle = _norm(name).lstrip("#.")
    if not needle:
        return False
    tokens = [token for token in re.split(r"[^a-z0-9_.\-]+", _norm(selector)) if token]
    return any(needle in token or token in needle for token in tokens)


def _fields_done(items: list[dict], fields: list[dict]) -> list[dict]:
    done: list[dict] = []
    for field in fields:
        match = next(
            (
                item
                for item in items
                if _ok(item)
                and str(item.get("operation") or "") in WRITE_OPS
                and _selector_matches(str(item.get("selector") or ""), field["name"])
                and (not field.get("value") or _norm(item.get("text")) == _norm(field["value"]))
            ),
            None,
        )
        if match:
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
        "clicked": len(_unique(clicks)),
        "click_actions": clicks,
        "submitted": len(_unique(submitted)),
        "submit_actions": submitted,
        "actions": items,
    }


def _last_submit_time(status_state: dict) -> str:
    submitted = status_state["submit_actions"]
    return max((str(item.get("timestamp") or "") for item in submitted), default="")


def unmet(facts: dict, goal: dict) -> list[str]:
    state = status(facts)
    missing: list[str] = []
    fields = goal.get("fields") or []
    if fields:
        done = {item["name"] for item in _fields_done(state["actions"], fields)}
        for field in fields:
            if field["name"] not in done:
                missing.append(f"browser_field:{field['name']}")
    elif goal.get("fills") and state["typed"] < int(goal["fills"]):
        missing.append(f"browser_fill:{state['typed']}/{goal['fills']}")
    submitted_at = _last_submit_time(state)
    if goal.get("submit"):
        if not state["submitted"]:
            missing.append("browser_submit")
        else:
            before = [
                item
                for item in (facts or {}).get("verified") or []
                if isinstance(item, dict)
                and item.get("kind") == "BROWSER_PAGE"
                and str(item.get("timestamp") or "") < submitted_at
            ]
            after = [
                item
                for item in (facts or {}).get("verified") or []
                if isinstance(item, dict)
                and item.get("kind") == "BROWSER_PAGE"
                and str(item.get("timestamp") or "") >= submitted_at
            ]
            if not after:
                missing.append("browser_result_unobserved")
            elif before:
                last_before = before[-1]
                changed = any(
                    _norm(item.get("url")) != _norm(last_before.get("url"))
                    or _norm(item.get("title")) != _norm(last_before.get("title"))
                    for item in after
                )
                if not changed:
                    # The same page came back after the click: the form most likely did not
                    # submit. Ask for an observation that proves a transition.
                    missing.append("browser_result_unchanged")
    elif goal.get("clicks") and state["clicked"] < int(goal["clicks"]):
        missing.append(f"browser_click:{state['clicked']}/{goal['clicks']}")
    return missing


def summary(facts: dict, goal: dict) -> str:
    missing = unmet(facts, goal)
    if not missing:
        return "browser goal satisfied"
    return "browser actions still missing: " + ",".join(missing[:8])
