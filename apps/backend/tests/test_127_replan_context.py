"""Blocked repeats must say what was tried and require a different method."""

from __future__ import annotations

from app.tools.local.progress import replan_context


def test_the_diagnosis_names_recent_tools_and_failed_ones():
    facts = {
        "action_signatures": [
            {"tool": "read_file", "digest": "a", "novelty": False},
            {"tool": "search_files", "digest": "b", "novelty": False},
            {"tool": "write_file", "digest": "c", "novelty": True},
        ]
    }
    context = replan_context(facts, "read_file")
    assert context["blocked_tool"] == "read_file"
    assert context["failed_tools"] == ["read_file", "search_files"]
    assert context["recent_actions"][-1] == {"tool": "write_file", "novelty": True}
    assert "Do not repeat" in context["instruction"]
