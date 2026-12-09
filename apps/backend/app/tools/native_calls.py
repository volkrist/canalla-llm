"""Parse the model's native tool-call format when the server returns it as text.

The served model (`orcarouter-qwen38-27b-q5km`) has two ways to ask for a tool: the OpenAI
`tool_calls` channel, which llama.cpp returns when its chat template agrees, and its own XML
dialect, which arrives inside `message.content`:

    <tool_call>
    <function=read_file>
    <parameter=file_path>/app/calc/tests/test_stats.py</parameter>
    </function>
    </tool_call>

On the coding path the second form was observed twice in a row on a real Pod. The product counted
zero tool calls, the planner "answered" with markup, and the turn ended `tests_not_verified` —
with the model having done exactly what it was asked. Recognizing the dialect is the difference
between a working agent and an expensive no-op.

The parser is deliberately strict about shape and lenient about whitespace: anything it cannot read
completely stays text, because a half-parsed call must never be executed.
"""

from __future__ import annotations

import hashlib
import json
import re

OPEN = re.compile(r"<tool_call>\s*<function\s*=\s*([A-Za-z_][A-Za-z0-9_.-]*)\s*>", re.S)
OPEN_ATTR = re.compile(r"<tool_call>\s*<function\s+name\s*=\s*\"([A-Za-z_][A-Za-z0-9_.-]*)\"\s*>", re.S)
PARAM = re.compile(r"<parameter\s*=\s*([A-Za-z_][A-Za-z0-9_.-]*)\s*>(.*?)</parameter>", re.S)
CLOSE_BLOCK = "</tool_call>"
CLOSE_FUNC = "</function>"
_THINK = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.S)


def _call_id(name: str, index: int, payload: str) -> str:
    digest = hashlib.sha256(f"{name}:{index}:{payload}".encode("utf-8")).hexdigest()[:16]
    return f"call_native_{digest}"


def _coerce(value: str):
    """Keep strings as strings; turn only whole-number/boolean payloads into JSON scalars.

    A path is never reinterpreted, and `true` stays the string `"true"` unless the tool schema
    says otherwise — the tool layer validates its own arguments.
    """
    stripped = value.strip()
    if stripped in {"true", "false"}:
        return stripped == "true"
    if re.fullmatch(r"-?\d+", stripped) and len(stripped) <= 12:
        return int(stripped)
    return value


def parse_native_tool_calls(content: str) -> list[dict] | None:
    """Every complete native call in ``content``, as OpenAI tool calls. ``None`` when there are none.

    An incomplete block (a truncated response) yields ``None`` for the whole string: executing the
    calls that happen to be complete while dropping one the model meant to send is worse than
    asking again with a smaller payload.
    """
    if not content or "<tool_call>" not in content:
        return None
    text = _THINK.sub("", content)
    calls: list[dict] = []
    index = 0
    position = 0
    while True:
        match = OPEN.search(text, position) or OPEN_ATTR.search(text, position)
        if not match:
            break
        name = match.group(1)
        body_start = match.end()
        body_end = text.find(CLOSE_BLOCK, body_start)
        if body_end == -1:
            return None
        func_end = text.find(CLOSE_FUNC, body_start)
        if func_end == -1 or func_end > body_end:
            return None
        body = text[body_start:func_end]
        arguments: dict[str, object] = {}
        for param in PARAM.finditer(body):
            key, raw = param.group(1), param.group(2)
            if key in arguments:
                return None
            arguments[key] = _coerce(raw)
        if not arguments and body.strip():
            return None
        payload = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
        calls.append(
            {
                "id": _call_id(name, index, payload),
                "type": "function",
                "function": {"name": name, "arguments": payload},
                "_native": True,
            }
        )
        index += 1
        position = body_end + len(CLOSE_BLOCK)
    return calls or None


def strip_native_tool_calls(content: str) -> str:
    """The answer with the markup removed, for the turn that consumed those calls as tools."""
    if not content or "<tool_call>" not in content:
        return content
    return re.sub(r"<tool_call>.*?</tool_call>", "", content, flags=re.S).strip()
