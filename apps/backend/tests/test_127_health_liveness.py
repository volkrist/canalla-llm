"""`/health` must never wait for the model.

A real A100 LIVE on 26 Nov 2026 exposed the defect: `/health` awaited `provider.health()`, which
probes `/v1/models` with a 5 s timeout. While a Pod was loading, every probe of the desktop's
supervisor (400 ms budget) timed out, so the supervisor killed a perfectly healthy backend and
started another — ten times, about every 50 seconds — destroying the generation a Resume had just
started. Without a Pod the same kill produced exactly one restart, because a fast-failing model
endpoint keeps `/health` fast.

These tests pin liveness: a slow model endpoint cannot delay `/health`, and readiness still catches
up from the background refresh.
"""

from __future__ import annotations

import asyncio
import time

from app.providers import LlamaCppProvider
from tests.settings_factory import make_settings


def _slow_provider(delay: float = 0.3, result: str = "ready", calls: list[int] | None = None):
    provider = LlamaCppProvider(make_settings(_env_file=None))

    async def status():
        if calls is not None:
            calls.append(1)
        await asyncio.sleep(delay)
        return result

    provider.status = status  # type: ignore[method-assign]
    return provider


def test_health_answers_from_cache_without_waiting_for_the_model():
    calls: list[int] = []
    provider = _slow_provider(delay=0.3, calls=calls)

    async def scenario():
        started = time.perf_counter()
        first = await provider.health()
        elapsed = time.perf_counter() - started
        return first, elapsed

    first, elapsed = asyncio.run(scenario())
    assert elapsed < 0.05, f"health waited {elapsed:.3f}s for the model endpoint"
    assert first is False, "the first answer is the cached value, not a synchronous probe"


def test_readiness_catches_up_from_the_background_refresh():
    provider = _slow_provider(delay=0.2)

    async def scenario():
        assert await provider.health() is False
        await asyncio.sleep(0.35)
        return await provider.health()

    assert asyncio.run(scenario()) is True


def test_concurrent_health_calls_share_one_probe():
    calls: list[int] = []
    provider = _slow_provider(delay=0.2, calls=calls)

    async def scenario():
        results = await asyncio.gather(*(provider.health() for _ in range(20)))
        await asyncio.sleep(0.3)
        return results

    results = asyncio.run(scenario())
    assert all(value is False for value in results)
    assert len(calls) == 1, f"expected one background probe, saw {len(calls)}"


def test_a_failing_probe_is_not_ready_and_never_raises():
    provider = _slow_provider(delay=0.05, result="offline")

    async def scenario():
        assert await provider.health() is False
        await asyncio.sleep(0.2)
        return await provider.health()

    assert asyncio.run(scenario()) is False
