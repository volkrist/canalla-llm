"""Step accounting: a failure may only fail the step the tool belongs to.

The desktop staging run of 22 Nov 2026 exposed this: the agent asked for the TaskDesk build, the
controller issued its own `web_search` to find a start URL, the free chain found nothing for a long
Russian prompt, and the failure was charged to the current "Inspect the workspace" step. Three of
those and the whole build was marked FAILED — the local work never had a chance to run.

An auxiliary call cannot fail a step it does not belong to. A genuine failure of the step's own tool
must still fail it, so both directions are pinned here.
"""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import select

from app.database import SessionLocal
from app.tools.local import machine
from app.tools.local.task import LocalTaskController
from app.tools.models import LocalTask, TaskEvent, TaskStep


def _context(user_id, chat_id, task_id=None):
    async def emit(event, value):
        return None

    return SimpleNamespace(
        user_id=user_id,
        chat_id=chat_id,
        generation_id=None,
        user_prompt="Создай приложение TaskDesk",
        limits=SimpleNamespace(calls=1, max_calls=40, max_seconds=900, remaining=900),
        settings=SimpleNamespace(workspace_roots=[]),
        secrets=(),
        sources=[],
        completed_tool_calls=0,
        task_id=task_id,
        autonomous=True,
        emit=emit,
    )


def _task_with_step(db, user_id, chat_id, *, key, category, attempts=1, max_attempts=3):
    row = LocalTask(
        user_id=user_id,
        chat_id=chat_id,
        status=machine.EXECUTING,
        current_phase=machine.EXECUTING,
        title="TaskDesk",
        original_user_request="Создай приложение TaskDesk",
        facts={},
    )
    db.add(row)
    db.flush()
    step = TaskStep(
        task_id=row.id,
        position=0,
        title="Inspect the workspace",
        key=key,
        status="RUNNING",
        tool_category=category,
        attempts=attempts,
        max_attempts=max_attempts,
    )
    db.add(step)
    db.commit()
    return row, step


def _kinds(db, task_id):
    return [item.kind for item in db.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id)).all()]


def test_an_auxiliary_search_failure_does_not_fail_the_current_step(client, auth):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    controller = LocalTaskController()
    with SessionLocal() as db:
        row, step = _task_with_step(db, user_id, chat_id, key="inspect", category="local_fs")
        context = _context(user_id, chat_id, row.id)

        controller.observe_tool(
            db, context, "web_search", {"error": "search_unavailable"}, error="search_unavailable"
        )
        db.commit()

        stored = db.get(TaskStep, step.id)
        assert stored is not None
        assert stored.status == "RUNNING", stored.status
        assert "STEP_FAILED" not in _kinds(db, row.id)


def test_the_step_itself_still_completes_after_that_search_failure(client, auth):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    controller = LocalTaskController()
    with SessionLocal() as db:
        row, step = _task_with_step(db, user_id, chat_id, key="inspect", category="local_fs")
        context = _context(user_id, chat_id, row.id)

        controller.observe_tool(
            db, context, "web_search", {"error": "search_unavailable"}, error="search_unavailable"
        )
        controller.observe_tool(db, context, "list_directory", {"text": "workspace listed"}, arguments={})
        db.commit()

        stored = db.get(TaskStep, step.id)
        assert stored is not None
        assert stored.status == "COMPLETED", stored.status


def test_a_failure_of_the_steps_own_tool_still_fails_it(client, auth):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    controller = LocalTaskController()
    with SessionLocal() as db:
        row, step = _task_with_step(
            db, user_id, chat_id, key="inspect", category="local_fs", attempts=3, max_attempts=3
        )
        context = _context(user_id, chat_id, row.id)

        controller.observe_tool(db, context, "list_directory", {"error": "path_denied"}, error="path_denied")
        db.commit()

        stored = db.get(TaskStep, step.id)
        assert stored is not None
        assert stored.status == "FAILED", stored.status
        assert "STEP_FAILED" in _kinds(db, row.id)


def test_an_unrelated_failure_cannot_close_a_verification_step(client, auth):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    controller = LocalTaskController()
    with SessionLocal() as db:
        row, step = _task_with_step(
            db, user_id, chat_id, key="run_tests", category="verify", attempts=3, max_attempts=3
        )
        context = _context(user_id, chat_id, row.id)

        # `web_search` is not a verify tool: its failure says nothing about the test run.
        controller.observe_tool(
            db, context, "web_search", {"error": "search_unavailable"}, error="search_unavailable"
        )
        db.commit()

        stored = db.get(TaskStep, step.id)
        assert stored is not None
        assert stored.status == "RUNNING", stored.status
        assert "STEP_FAILED" not in _kinds(db, row.id)
