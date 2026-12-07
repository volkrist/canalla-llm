"""Regression: one effective task policy for creation, resume and restart.

F11/D07: `continue_task` rebuilt `ToolLimits` with only the call/second/file counters, so the
search, fetch, page, local and Tor quotas silently fell back to dataclass defaults. A resumed
unlimited task was therefore capped at 3 searches / 12 Tor calls while the original turn was not.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.tools.policy import UNBOUNDED, effective_limits


def settings(**overrides):
    values = dict(
        tools_max_calls=8,
        tools_hard_max_calls=32,
        tools_max_seconds=180,
        tools_max_files_changed=20,
        tools_max_chars=20000,
        tools_max_local_calls=24,
        tools_max_file_bytes=2_000_000,
        tools_max_process_seconds=120,
        tools_max_search=3,
        tools_max_fetch=3,
        tools_max_pages=10,
        tools_task_max_search=5,
        tools_task_max_fetch=12,
        tools_task_max_pages=36,
        tools_task_hard_pages=60,
        tools_max_tor_search=3,
        tools_max_tor_fetch=8,
        tools_max_tor_pages=8,
        tools_max_tor_calls=12,
        tools_max_tor_follow=8,
        tools_max_tor_depth=3,
        tools_max_tor_candidates=50,
        tools_max_tor_seconds=180,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def prefs(**overrides):
    values = dict(
        task_max_tools=None,
        task_max_seconds=None,
        task_max_files=None,
        tor_enabled=True,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def test_unlimited_lifts_every_task_quota_not_only_the_call_counter():
    limits = effective_limits(prefs(), settings(), tool_task=True, torish=True)
    assert limits.max_calls == UNBOUNDED
    assert limits.max_search == UNBOUNDED
    assert limits.max_fetch == UNBOUNDED
    assert limits.max_pages == UNBOUNDED
    assert limits.max_local_calls == UNBOUNDED
    assert limits.max_tor_search == UNBOUNDED
    assert limits.max_tor_fetch == UNBOUNDED
    assert limits.max_tor_calls == UNBOUNDED
    assert limits.hard_tor_calls == UNBOUNDED


def test_unlimited_is_stable_for_a_resumed_task():
    original = effective_limits(prefs(), settings(), tool_task=True, torish=True)
    resumed = effective_limits(prefs(), settings(), tool_task=True, torish=True)
    assert original.snapshot() == resumed.snapshot()
    assert original.max_tor_fetch == resumed.max_tor_fetch == UNBOUNDED


def test_an_explicit_owner_limit_is_honoured_and_not_widened():
    limited = prefs(task_max_tools=40, task_max_seconds=1800, task_max_files=20)
    limits = effective_limits(limited, settings(), tool_task=True, torish=True)
    assert limits.max_calls == 40
    assert limits.hard_max_calls == 40
    assert limits.max_seconds == 1800
    assert limits.max_files_changed == 20
    assert limits.max_search == 5
    assert limits.max_tor_calls == 12


def test_a_plain_chat_turn_keeps_the_small_budget():
    limits = effective_limits(prefs(), settings(), tool_task=False, torish=False)
    assert limits.max_calls == 8
    assert limits.max_seconds == 180
    assert limits.max_search == 3
    assert limits.max_tor_calls == 12


def test_changing_the_owner_policy_changes_the_resumed_policy():
    resumed_default = effective_limits(prefs(), settings(), tool_task=True, torish=True)
    resumed_limited = effective_limits(prefs(task_max_tools=50), settings(), tool_task=True, torish=True)
    assert resumed_default.max_calls == UNBOUNDED
    assert resumed_limited.max_calls == 50
