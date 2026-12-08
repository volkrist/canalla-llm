"""The executor-side scope must honour the owner's access mode (A20)."""

from __future__ import annotations

import pytest

from app.tools.contracts import ToolError
from app.tools.local.scope import assert_scope, build_scope


def _layout(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    documents = tmp_path / "Documents"
    documents.mkdir()
    return workspace, documents, documents / "note.txt"


def test_all_user_files_allows_an_ordinary_path_outside_the_workspace(tmp_path):
    workspace, documents, target = _layout(tmp_path)
    scope = build_scope(
        "сохрани заметку", [str(workspace)], "task-all", access_mode="all_user_files"
    )
    assert scope.access_mode == "all_user_files"
    assert scope.write_outside_scope is True
    # No ToolError: this is the owner's explicit whole-profile grant.
    assert_scope("write_file", {"path": str(target)}, scope)
    assert_scope("run_python", {"cwd": str(documents), "argv": []}, scope)


def test_workspace_mode_still_refuses_outside_the_trusted_roots(tmp_path):
    workspace, _documents, target = _layout(tmp_path)
    scope = build_scope("save the note", [str(workspace)], "task-ws", access_mode="workspace")
    assert scope.write_outside_scope is False
    with pytest.raises(ToolError) as error:
        assert_scope("write_file", {"path": str(target)}, scope)
    assert error.value.code == "workspace_scope"


def test_selected_mode_allows_only_the_declared_paths(tmp_path):
    workspace, documents, target = _layout(tmp_path)
    other = tmp_path / "elsewhere"
    other.mkdir()
    scope = build_scope(
        "save the note",
        [str(workspace)],
        "task-selected",
        access_mode="selected",
        allowed_paths=[str(documents)],
    )
    assert_scope("write_file", {"path": str(target)}, scope)
    with pytest.raises(ToolError):
        assert_scope("write_file", {"path": str(other / "x.txt")}, scope)


def test_all_user_files_without_a_named_path_still_has_a_stable_key():
    """An empty workspace key made every saved category rule unmatchable."""
    scope = build_scope("сделай работу", [], "task-key", access_mode="all_user_files")
    assert scope.primary_root
    assert scope.write_outside_scope is True
    assert scope.access_mode == "all_user_files"


def test_the_scope_records_the_mode_for_a_resumed_task(tmp_path):
    workspace, documents, target = _layout(tmp_path)
    scope = build_scope(
        "save the note", [str(workspace)], "task-resume", access_mode="all_user_files"
    )
    stored = {"primary_root": scope.primary_root, "access_mode": scope.access_mode}
    assert stored["access_mode"] == "all_user_files"
    # _bind_runtime applies the stored mode; the same call must stay allowed after resume.
    assert_scope("write_file", {"path": str(target)}, scope)
    assert documents.is_dir()
