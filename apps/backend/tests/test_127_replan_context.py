"""Blocked repeats must say what was tried and require a different method."""

from __future__ import annotations

from app.tools.local.progress import replan_context, should_block, signature


def test_repeating_the_same_test_command_is_no_progress():
    args = {"argv": ["python", "-m", "unittest", "discover", "-v"], "cwd": "C:/Work"}
    digest = signature("run_process", args)
    facts = {
        "action_signatures": [
            {"tool": "run_process", "digest": digest, "novelty": False},
            {"tool": "run_process", "digest": digest, "novelty": False},
        ]
    }
    assert should_block(facts, "run_process", args) == "no_progress"


def test_a_changed_test_output_stays_novel():
    args = {"argv": ["python", "-m", "unittest"], "cwd": "C:/Work"}
    digest = signature("run_process", args)
    facts = {
        "action_signatures": [
            {"tool": "run_process", "digest": digest, "novelty": False},
            {"tool": "run_process", "digest": digest, "novelty": True},
        ]
    }
    assert should_block(facts, "run_process", args) is None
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
