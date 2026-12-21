"""A git review is owed only by a workspace that is itself a repository.

The live run put an assignment inside the Canalla checkout. The controller walked up, found the
parent `.git`, demanded `git_diff`, and failed a task whose own data artifacts were correct. A
workspace nested in someone else's checkout is not a repository to review.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.tools.local.task import LocalTaskController


def _row(root):
    return SimpleNamespace(facts={"scope": {"primary_root": str(root)}})


def test_a_repository_root_owes_a_review(tmp_path):
    (tmp_path / ".git").mkdir()
    assert LocalTaskController._has_git_workspace(_row(tmp_path)) is True


def test_a_folder_inside_a_parent_checkout_does_not(tmp_path):
    repository = tmp_path / "repo"
    (repository / ".git").mkdir(parents=True)
    workspace = repository / "acceptance" / "workspace"
    workspace.mkdir(parents=True)
    assert LocalTaskController._has_git_workspace(_row(workspace)) is False


def test_a_plain_folder_does_not(tmp_path):
    workspace = tmp_path / "plain"
    workspace.mkdir()
    assert LocalTaskController._has_git_workspace(_row(workspace)) is False
