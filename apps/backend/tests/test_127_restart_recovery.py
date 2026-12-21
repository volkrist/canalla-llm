"""A controlled backend restart must continue the same task, not lose or duplicate it."""

from __future__ import annotations

from app.database import SessionLocal
from app.tools.executor import reconcile_tools
from app.tools.local.continue_task import recover_orphaned_tasks
from app.tools.local import machine
from app.tools.models import LocalTask, TaskEvent, ToolRun


def test_an_orphaned_active_task_is_recovered_with_the_same_id(client, auth):
    headers = auth("restart-recovery@example.com")
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    with SessionLocal() as db:
        row = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            status=machine.EXECUTING,
            current_phase=machine.EXECUTING,
            title="long task",
            original_user_request="Fix the project and run the tests.",
            facts={"scope": {"primary_root": "C:/ws"}, "goal_contract": {"goal": "x"}},
            verification={"tests": "passed"},
            checkpoint={"commands": [{"tool": "write_file"}]},
            tool_calls_used=3,
        )
        db.add(row)
        db.commit()
        run = ToolRun(
            user_id=user_id,
            chat_id=chat_id,
            tool_name="run_process",
            provider="local_device",
            risk_level="normal_change",
            status="running",
            input_digest="a" * 64,
            task_id=row.id,
        )
        db.add(run)
        db.commit()
        task_id = row.id
        run_id = run.id

    recovered = recover_orphaned_tasks()
    assert task_id in recovered

    with SessionLocal() as db:
        row = db.get(LocalTask, task_id)
        assert row is not None
        assert row.status == machine.READY
        facts = dict(row.facts or {})
        assert facts["auto_continue"] is True
        assert facts["interrupted_by_restart"]["in_flight"] == ["run_process"]
        assert facts["goal_contract"] == {"goal": "x"}
        assert row.original_user_request == "Fix the project and run the tests."
        assert row.checkpoint == {"commands": [{"tool": "write_file"}]}
        run = db.get(ToolRun, run_id)
        assert run is not None
        assert run.status == "interrupted"
        assert run.error_code == "backend_restart"
        kinds = [item.kind for item in db.query(TaskEvent).filter(TaskEvent.task_id == task_id)]
        assert "RECOVERED" in kinds

    # Running recovery again is a no-op: the task is READY, not orphaned.
    assert recover_orphaned_tasks() == []


def test_a_completed_task_and_a_confirmation_wait_are_not_touched(client, auth):
    headers = auth("restart-recovery-safe@example.com")
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    with SessionLocal() as db:
        done = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            status=machine.COMPLETED,
            current_phase=machine.COMPLETED,
            title="done",
            original_user_request="done",
            facts={},
            verification={},
            checkpoint={},
        )
        waiting = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            status=machine.WAITING_CONFIRMATION,
            current_phase=machine.WAITING_CONFIRMATION,
            title="needs approval",
            original_user_request="click something",
            facts={},
            verification={},
            checkpoint={},
        )
        db.add_all([done, waiting])
        db.commit()
        done_id, waiting_id = done.id, waiting.id

    recovered = recover_orphaned_tasks()
    assert done_id not in recovered and waiting_id not in recovered
    with SessionLocal() as db:
        assert db.get(LocalTask, done_id).status == machine.COMPLETED
        assert db.get(LocalTask, waiting_id).status == machine.WAITING_CONFIRMATION


def test_the_real_startup_reconcile_keeps_a_recovered_task_ready_for_continuation(client, auth):
    """The 1.2.16 live restart lost auto-continuation to an ordering bug; this is that path.

    `reconcile_tools()` used to call `recover_interrupted()` first, which marked the active task
    INTERRUPTED; the later orphan recovery only scanned active phases, so it found nothing and
    the queue monitor never continued the same task. Startup recovery must happen first and the
    recovered task (READY + auto_continue) must survive the generic sweep and a second pass.
    """
    headers = auth("restart-startup-order@example.com")
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    with SessionLocal() as db:
        row = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            status=machine.INSPECTING,
            current_phase=machine.INSPECTING,
            title="in flight at restart",
            original_user_request="Inspect the project and fix the defect.",
            facts={"goal_contract": {"goal": "fix"}},
            verification={},
            checkpoint={"commands": [{"tool": "read_file"}]},
            tool_calls_used=17,
        )
        db.add(row)
        db.commit()
        run = ToolRun(
            user_id=user_id,
            chat_id=chat_id,
            tool_name="read_file",
            provider="local_device",
            risk_level="normal_change",
            status="running",
            input_digest="b" * 64,
            task_id=row.id,
        )
        db.add(run)
        db.commit()
        task_id, run_id = row.id, run.id

    reconcile_tools()
    reconcile_tools()

    with SessionLocal() as db:
        row = db.get(LocalTask, task_id)
        assert row is not None
        assert row.status == machine.READY, "auto-continuation must survive the interrupted sweep"
        assert row.current_phase == machine.READY
        assert (row.facts or {}).get("auto_continue") is True
        assert row.original_user_request == "Inspect the project and fix the defect."
        assert row.tool_calls_used == 17
        run = db.get(ToolRun, run_id)
        assert run is not None
        assert run.status == "interrupted"
        assert run.error_code == "backend_restart"
        kinds = [item.kind for item in db.query(TaskEvent).filter(TaskEvent.task_id == task_id)]
        assert kinds.count("RECOVERED") == 1
