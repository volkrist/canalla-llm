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
    assert provider.estimate_prompt_tokens(_message(60000)) > provider.estimate_prompt_tokens(
        _message(30000)
    )


def test_tools_are_counted_in_the_estimate():
    provider = _provider()
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]
    assert provider.estimate_prompt_tokens(_message(1000), tools) > provider.estimate_prompt_tokens(
        _message(1000)
    )


def test_without_an_observation_the_estimate_is_the_labelled_char_ratio():
    provider = LlamaCppProvider(get_settings())
    assert provider.estimate_prompt_tokens(_message(3000)) == 1000
