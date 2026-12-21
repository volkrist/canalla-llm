"""The token estimate must follow the request, not the previous request's absolute size.

A large `prompt_tokens` from before a compaction pinned the estimate high, so a shrunken transcript
still looked like an overflow. The estimate is now calibrated by the measured token/character ratio
of that earlier request and scales with the current characters.
"""

from __future__ import annotations

from app.config import get_settings
from app.providers import LlamaCppProvider


def _provider(tokens: int = 30000, chars: int = 90000) -> LlamaCppProvider:
    provider = LlamaCppProvider(get_settings())
    provider._last_prompt_tokens = tokens
    provider._last_prompt_chars = chars
    return provider


def _message(chars: int) -> list[dict]:
    return [{"role": "system", "content": "x" * chars}]


def test_the_estimate_falls_when_the_request_shrinks():
    provider = _provider()
    big = provider.estimate_prompt_tokens(_message(90000))
    small = provider.estimate_prompt_tokens(_message(9000))
    assert big > 30000
    assert small < 5000, small
    assert small < big


def test_a_shrunken_request_fits_even_after_a_large_observation():
    provider = _provider(tokens=32000, chars=96000)
    assert provider.fits(_message(9000), reserve=2048) is True


def test_the_estimate_grows_with_the_request():
    provider = _provider(tokens=10000, chars=30000)
    assert provider.estimate_prompt_tokens(_message(60000)) > provider.estimate_prompt_tokens(_message(30000))


def test_tools_are_counted_in_the_estimate():
    provider = _provider()
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]
    assert provider.estimate_prompt_tokens(_message(1000), tools) > provider.estimate_prompt_tokens(
        _message(1000)
    )


def test_without_an_observation_the_estimate_is_conservative():
    """`chars // 3` is the ratio of English prose, and a planner request is not English prose.

    The first planner call of a task was measured at 33014 tokens against a 32768 window while the
    optimistic ratio said it fit; llama.cpp answered 400 and the turn was paid for nothing. Until
    one real `prompt_tokens` calibrates the ratio, the estimate assumes 2 characters per token.
    """
    provider = LlamaCppProvider(get_settings())
    assert provider.estimate_prompt_tokens(_message(3000)) == 1500


def test_the_conservative_estimate_refuses_an_over_window_request():
    provider = LlamaCppProvider(get_settings())
    provider.context_window = 32768
    # 40 000 characters is ~20 000 tokens by the conservative ratio, ~13 300 by the optimistic one.
    # Either way this one fits, so the refusal below is about the tool schema and the window.
    assert provider.fits(_message(40000), reserve=2048) is True
    assert provider.fits(_message(80000), reserve=2048) is False


async def _never_called(*_args, **_kwargs):  # pragma: no cover - the point is that it is not run
    raise AssertionError("plan_tools must not reach the network for an over-window request")


def test_plan_tools_refuses_locally_instead_of_spending_a_turn():
    import asyncio

    import pytest

    from app.providers import LLMError

    provider = _provider(tokens=10000, chars=30000)
    provider.context_window = 4096
    with pytest.raises(LLMError) as refusal:
        asyncio.run(provider.plan_tools(_message(30000), None, {}))
    assert refusal.value.code == "prompt_too_long"
