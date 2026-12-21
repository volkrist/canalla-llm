"""Files a *process* tool changed are counted, without trusting the model's report.

`write_file` reports a digest, so the ledger counted it. `run_python` wrote the same files and left
`files_changed` at zero — the work was real, the number was not. The counter now comes from a
before/after snapshot of the task workspace.

C1  write_file's own report still counts
C2  a process that creates a file          -> 1
C3  a process that modifies a file         -> 1
C4  a process that changes nothing         -> 0
C5  re-running the same no-op             -> 0 (no double counting)
C6  a process that wrote then failed       -> still counted
C7  deletion and rename are seen
C9  a link inside the workspace is never followed out of it
"""

from __future__ import annotations

import os

import pytest

from app.tools.local import workspace_diff
from app.tools.local.task import LocalTaskController


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    return root


def test_write_file_still_counts_through_its_own_report():
    """C1: the digest path is untouched by the snapshot path."""
    from types import SimpleNamespace

    controller = LocalTaskController()
    context = SimpleNamespace(files_changed=0, limits=SimpleNamespace(max_files_changed=50), task_id=None)
    controller.note_command(context, "write_file", "digest", {"after_sha256": "a" * 64})
    assert context.files_changed == 1


def test_a_process_that_creates_a_file_is_counted(workspace):
    """C2."""
    before = workspace_diff.snapshot(str(workspace))
    (workspace / "impl.py").write_text("print('hi')\n", encoding="utf-8")
    assert workspace_diff.changed_count(before, workspace_diff.snapshot(str(workspace))) == 1


def test_a_process_that_modifies_a_file_is_counted(workspace):
    """C3."""
    path = workspace / "impl.py"
    path.write_text("one\n", encoding="utf-8")
    before = workspace_diff.snapshot(str(workspace))
    path.write_text("one\ntwo\n", encoding="utf-8")
    assert workspace_diff.changed_count(before, workspace_diff.snapshot(str(workspace))) == 1


def test_a_process_that_changes_nothing_is_not_counted(workspace):
    """C4."""
    (workspace / "impl.py").write_text("one\n", encoding="utf-8")
    before = workspace_diff.snapshot(str(workspace))
    assert workspace_diff.changed_count(before, workspace_diff.snapshot(str(workspace))) == 0


def test_rewriting_identical_bytes_is_not_a_change(workspace):
    """C5: the same file written twice is one result, not two."""
    path = workspace / "impl.py"
    path.write_text("one\n", encoding="utf-8")
    before = workspace_diff.snapshot(str(workspace))
    path.write_text("one\n", encoding="utf-8")  # new mtime, identical content
    assert workspace_diff.changed_count(before, workspace_diff.snapshot(str(workspace))) == 0


def test_deleting_and_renaming_are_seen(workspace):
    """C7: a rename reads as two paths (one gone, one new)."""
    old = workspace / "old.py"
    old.write_text("x\n", encoding="utf-8")
    before = workspace_diff.snapshot(str(workspace))
    old.rename(workspace / "new.py")
    assert workspace_diff.changed_count(before, workspace_diff.snapshot(str(workspace))) == 2

    before = workspace_diff.snapshot(str(workspace))
    (workspace / "new.py").unlink()
    assert workspace_diff.changed_count(before, workspace_diff.snapshot(str(workspace))) == 1


def test_a_failed_process_that_already_wrote_is_still_counted(workspace):
    """C6: the run raised, but the workspace really changed."""
    from types import SimpleNamespace

    before = workspace_diff.snapshot(str(workspace))
    (workspace / "partial.py").write_text("half", encoding="utf-8")
    count = workspace_diff.changed_count(before, workspace_diff.snapshot(str(workspace)))
    assert count == 1

    controller = LocalTaskController()
    context = SimpleNamespace(files_changed=0, limits=SimpleNamespace(max_files_changed=50), task_id=None)
    controller.note_files(context, count)
    assert context.files_changed == 1


def test_caches_are_not_user_results(workspace):
    """C8: test caches and build output never enter the count."""
    before = workspace_diff.snapshot(str(workspace))
    cache = workspace / "__pycache__"
    cache.mkdir()
    (cache / "impl.cpython-312.pyc").write_bytes(b"\x00" * 16)
    pytest_cache = workspace / ".pytest_cache"
    pytest_cache.mkdir()
    (pytest_cache / "lastfailed").write_text("{}", encoding="utf-8")
    assert workspace_diff.changed_count(before, workspace_diff.snapshot(str(workspace))) == 0


def test_a_link_inside_the_workspace_is_never_followed(workspace, tmp_path):
    """C9: a symlink cannot widen the scan past the allowed root."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    link = workspace / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available to this account")
    snapshot = workspace_diff.snapshot(str(workspace))
    assert snapshot is not None
    assert not any("secret" in path for path in snapshot)


def test_a_missing_root_is_unknown_not_zero():
    """A root that cannot be read is 'unknown', never a made-up zero."""
    assert workspace_diff.snapshot(None) is None
    assert workspace_diff.snapshot("Z:/definitely-not-here") is None
    assert workspace_diff.changed_count(None, {}) == 0


def test_the_executor_puts_the_observed_count_on_the_result(workspace):
    """The wiring the unit tests above sit under: snapshot -> metadata -> the task ledger."""
    from types import SimpleNamespace

    from app.tools.contracts import ToolResult
    from app.tools.executor import ToolExecutor

    before = workspace_diff.snapshot(str(workspace))
    (workspace / "made.py").write_text("x\n", encoding="utf-8")

    result = ToolResult(text="ok", metadata={})
    context = SimpleNamespace(
        files_changed=0,
        limits=SimpleNamespace(max_files_changed=50),
        task_id=None,
    )
    executor = ToolExecutor.__new__(ToolExecutor)  # the helper is pure: no orchestrator needed
    count = executor._note_process_changes(context, before, str(workspace), result=result)
    assert count == 1
    assert result.metadata["files_changed"] == 1
    assert result.metadata["files_source"] == "workspace_diff"

    LocalTaskController().note_command(context, "run_python", "digest", result.metadata)
    assert context.files_changed == 1
