"""arXiv is retried once on a timeout, and only on a timeout.

A real research query returned Wikipedia because the public arXiv API stalled for its whole budget;
the next identical call answered in well under a second. One bounded retry is the product fix. A
429/403/malformed answer must never be retried: those are real answers, not stalls.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app.tools.search.providers import AdapterError, ArxivAdapter

ATOM = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry><id>http://arxiv.org/abs/2401.00001v1</id><title>A paper</title>
  <summary>About retrieval.</summary><published>2024-01-02T00:00:00Z</published></entry>
</feed>"""


def _adapter(handler) -> ArxivAdapter:
    adapter = ArxivAdapter(transport=httpx.MockTransport(handler))
    adapter.timeout = 0.5
    # The adapter paces itself; the test must not wait three seconds for that.
    ArxivAdapter._next_call = 0.0
    return adapter


def test_a_timeout_is_retried_once_then_succeeds():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.TimeoutException("stalled", request=request)
        return httpx.Response(200, content=ATOM)

    hits = asyncio.run(_adapter(handler).search("retrieval augmented generation", top=1))
    assert calls["n"] == 2
    assert hits and hits[0].publisher == "arxiv.org"


def test_a_rate_limit_is_not_retried():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(429)

    with pytest.raises(AdapterError) as error:
        asyncio.run(_adapter(handler).search("anything", top=1))
    assert error.value.code == "rate_limited"
    assert calls["n"] == 1


def test_two_timeouts_end_as_a_typed_failure():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        raise httpx.TimeoutException("stalled", request=request)

    with pytest.raises(AdapterError) as error:
        asyncio.run(_adapter(handler).search("anything", top=1))
    assert error.value.code == "timeout"
    assert calls["n"] == 2
