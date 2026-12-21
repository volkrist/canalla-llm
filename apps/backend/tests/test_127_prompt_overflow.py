"""A long task must compact *before* the request that would overflow, not after it.

A real 34-tool run exposed both halves of this defect. The planner request outgrew the served
window, llama.cpp answered 400, the provider called every 400 `tools_unsupported`, and the user
was told "the model rejected tool calling; no tool was executed" while the journal held 34 executed
calls. Compaction could not help because it was only evaluated after a successful response.
"""

from __future__ import annotations

from app.compute.runtime import LABELS  # noqa: F401  (import cost shared with the provider tests)
from app.providers import LlamaCppProvider, LLMError
from app.tools.local import public_text
from app.tools.local.compaction import content_chars, should_compact


def test_a_context_overflow_is_not_reported_as_a_refused_tool_schema() -> None:
    provider = LlamaCppProvider.__new__(LlamaCppProvider)
    body = (
        '{"error":{"code":400,"message":"the request exceeds the available context size, '
        'try increasing it","type":"exceed_context_size_error"}}'
    )
    assert provider._tool_error_code(400, body) == "prompt_too_long"
    assert provider._tool_error_code(413, "") == "prompt_too_long"
    assert provider._tool_error_code(400, '{"error":"unknown tool schema"}') == "tools_unsupported"
    assert provider._tool_error_code(503, "") == "llm_unavailable"


def test_the_refusal_message_does_not_claim_that_nothing_ran() -> None:
    text = public_text.HALT_MESSAGES["tools_unsupported"]
    assert "Ни один инструмент не выполнялся" not in text
    assert "сохранены" in text
    assert "prompt_too_long" in public_text.HALT_MESSAGES


def test_the_overflow_message_is_typed_and_keeps_the_work() -> None:
    error = LLMError("prompt_too_long")
    assert "окно модели" in str(error)
    assert "prompt_too_long" in str(error)


def test_compaction_is_due_well_before_the_served_window() -> None:
    window = 32768
    below = [{"role": "tool", "content": "x" * 20_000}]
    assert should_compact(below, window=window) is False
    above = [{"role": "tool", "content": "x" * 90_000}]
    assert should_compact(above, window=window) is True
    # The product's own size estimate counts tool-call arguments too, not only content.
    assert content_chars([{"role": "assistant", "content": None, "tool_calls": [{"a": "b" * 60}]}]) > 60
