"""The model's native XML tool-call dialect, and the two live turns that needed it.

On the coding path the served Qwen answered with `<tool_call><function=...><parameter=...>` inside
`message.content`. The product counted zero tool calls, streamed the markup as the answer and ended
`tests_not_verified`. These are the shapes it really produced, plus the ones that must stay text.
"""

from __future__ import annotations

import json

from app.tools.native_calls import parse_native_tool_calls, strip_native_tool_calls

REAL = """I'll start by exploring the project structure and reading the relevant files.

<tool_call>
<function=list_directory>
<parameter=path>/app/calc</parameter>
</function>
</tool_call>
"""

TWO = """<tool_call>
<function=read_file>
<parameter=file_path>/app/calc/tests/test_stats.py</parameter>
</function>
</tool_call>
<tool_call>
<function=read_file>
<parameter=file_path>/app/calc/calc/stats.py</parameter>
</function>
</tool_call>"""


def test_a_real_native_call_becomes_an_openai_tool_call():
    calls = parse_native_tool_calls(REAL)
    assert calls and len(calls) == 1
    call = calls[0]
    assert call["type"] == "function"
    assert call["function"]["name"] == "list_directory"
    assert json.loads(call["function"]["arguments"]) == {"path": "/app/calc"}
    assert call["id"].startswith("call_native_")
    assert call["_native"] is True


def test_two_calls_in_one_message_keep_their_order():
    calls = parse_native_tool_calls(TWO)
    assert [c["function"]["name"] for c in calls] == ["read_file", "read_file"]
    assert json.loads(calls[0]["function"]["arguments"])["file_path"].endswith("test_stats.py")
    assert json.loads(calls[1]["function"]["arguments"])["file_path"].endswith("calc/stats.py")


def test_plain_prose_is_left_alone():
    assert parse_native_tool_calls("391") is None
    assert parse_native_tool_calls("I will read the file now.") is None
    assert parse_native_tool_calls("") is None


def test_a_truncated_block_is_not_partially_executed():
    truncated = "<tool_call>\n<function=read_file>\n<parameter=file_path>/app/a.py</parameter>"
    assert parse_native_tool_calls(truncated) is None
    missing_function_close = (
        "<tool_call>\n<function=read_file>\n<parameter=file_path>/app/a.py</parameter>\n</tool_call>"
    )
    assert parse_native_tool_calls(missing_function_close) is None


def test_values_keep_newlines_equals_signs_and_unicode():
    content = (
        "<tool_call><function=write_file>"
        "<parameter=path>/app/out.txt</parameter>"
        "<parameter=content>a=1\nстрока два</parameter>"
        "</function></tool_call>"
    )
    calls = parse_native_tool_calls(content)
    arguments = json.loads(calls[0]["function"]["arguments"])
    assert arguments["content"] == "a=1\nстрока два"


def test_scalars_are_typed_but_paths_are_not():
    content = (
        "<tool_call><function=run_process>"
        "<parameter=command>python -m pytest -q</parameter>"
        "<parameter=timeout>120</parameter>"
        "<parameter=check>true</parameter>"
        "<parameter=note>true-ish stays text</parameter>"
        "</function></tool_call>"
    )
    arguments = json.loads(parse_native_tool_calls(content)[0]["function"]["arguments"])
    assert arguments["timeout"] == 120
    assert arguments["check"] is True
    assert arguments["note"] == "true-ish stays text"


def test_the_attr_form_the_server_sometimes_emits_is_accepted():
    content = '<tool_call><function name="read_file"><parameter=file_path>/app/x.py</parameter></function></tool_call>'
    calls = parse_native_tool_calls(content)
    assert calls and calls[0]["function"]["name"] == "read_file"


def test_think_blocks_do_not_confuse_the_parser():
    content = "<think>maybe I should read it</think>\n" + REAL
    calls = parse_native_tool_calls(content)
    assert calls and len(calls) == 1


def test_the_consumed_markup_is_removed_from_the_answer():
    assert strip_native_tool_calls(REAL).startswith("I'll start by exploring")
    assert "<tool_call>" not in strip_native_tool_calls(REAL)
    assert strip_native_tool_calls("391") == "391"


def test_the_provider_returns_them_as_tool_calls_not_as_an_answer():
    """The whole point: the planner decision must be a call, and the answer must be clean."""
    import asyncio
    import json as _json

    import httpx

    from app.config import get_settings
    from app.providers import LlamaCppProvider

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "resp-1",
                "model": "orcarouter-qwen38-27b-q5km",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": REAL, "tool_calls": []},
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            },
        )

    provider = LlamaCppProvider(get_settings())
    provider.transport = httpx.MockTransport(handler)
    decision = asyncio.run(provider.plan_tools([{"role": "user", "content": "fix the tests"}], [], {}))
    assert len(decision["tool_calls"]) == 1
    call = decision["tool_calls"][0]
    assert call["function"]["name"] == "list_directory"
    assert _json.loads(call["function"]["arguments"]) == {"path": "/app/calc"}
    assert "<tool_call>" not in (decision.get("content") or "")
    assert decision["_provenance"]["live"] is True


def test_the_bare_form_without_the_wrapper_is_the_shape_the_live_model_really_used():
    """Captured from a real coding turn: no opening tag, parameters, closing function tag."""
    live = (
        "I'll start by exploring the working directory to find the `calc` project and the test file."
        '<function=Bash><parameter=command>find / -type d -name "calc" 2>/dev/null | head -20</parameter>'
        "<parameter=description>Find calc directory</parameter></function></tool_call>"
    )
    calls = parse_native_tool_calls(live)
    assert calls and len(calls) == 1
    assert calls[0]["function"]["name"] == "Bash"
    arguments = json.loads(calls[0]["function"]["arguments"])
    assert arguments["command"].startswith("find / -type d")
    assert arguments["description"] == "Find calc directory"
    stripped = strip_native_tool_calls(live)
    assert "<function" not in stripped and "exploring the working directory" in stripped


def test_a_bare_truncated_block_is_still_not_executed():
    assert parse_native_tool_calls('<function=Bash><parameter=command>ls -la') is None
