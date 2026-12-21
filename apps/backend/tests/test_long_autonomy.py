"""Long autonomy: the planner loop must not stop before its own verification is honest.

Two live LA runs ended after 12 model-origin calls with the project built, the tests run once and
then a final edit. The controller called that `verification_required` and failed the task, because
nothing forced the re-test after the last write: `next_forced_action` decided on the *last tool*
instead of on the staleness the controller had already recorded.
"""

from __future__ import annotations

import asyncio

import pytest

from app.database import SessionLocal
from app.models import Message
from app.tools.executor import ToolExecutor
from app.tools.local import machine
from app.tools.models import LocalTask
from app.tools.orchestrator import ToolOrchestrator
from app.tools.registry import make_registry
from tests.db_helpers import require_row
from tests.fake_host import FakeHost
from tests.test_autonomous_tasks import ScriptedPlanner, _call, _context, _project


@pytest.fixture
def setup(client, auth, tmp_path):
    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    root = _project(tmp_path)
    client.put(
        "/tools/preferences",
        headers=headers,
        json={"computer_mode": "trusted", "workspace_roots": [str(root)]},
    )
    paired = client.post("/tools/devices/pair", headers=headers, json={"platform": "windows"}).json()
    device_headers = {
        **headers,
        "X-Alex-Device-Id": paired["device_id"],
        "X-Alex-Device-Credential": paired["credential"],
    }
    client.post("/tools/devices/heartbeat", headers=device_headers)
    with SessionLocal() as db:
        message = Message(chat_id=chat_id, role="assistant", content="")
        db.add(message)
        db.commit()
        generation_id = message.id
    events: list[tuple[str, dict]] = []
    prompt = "Полностью проверь этот проект, исправь падающие тесты и не завершай, пока проверка не пройдёт."
    context = _context(user_id, chat_id, generation_id, str(root), prompt, events)
    host = FakeHost(client, device_headers, root).start()
    yield context, events, root, host
    host.close()


def test_the_loop_runs_at_least_fifteen_model_calls(setup):
    """No hidden 12-call ceiling: all 16 scripted model turns are executed, in order.

    The same unchanged file is read 16 times on purpose. Since 1.2.12 the duplicate guard answers
    those repetitions from the recorded result instead of hitting the host again (a live 26-file
    task re-read 113 times and never reached the write). The ceiling is about *turns*, so the
    assertion is on the planner and the call ledger, and the host must see exactly one read.
    """
    context, _events, root, host = setup
    reads = [
        _call("read_file", {"path": str(root / "app.py"), "purpose": f"read {index}"}, f"c{index}")
        for index in range(16)
    ]
    planner = ScriptedPlanner(reads)
    orchestrator = ToolOrchestrator(make_registry(), ToolExecutor(make_registry()))
    asyncio.run(
        orchestrator.prepare(
            planner, [{"role": "user", "content": context.user_prompt}], 0, context, {}
        )
    )

    assert planner.i == 16, planner.i
    # Sixteen turns ran; the fifteen repeated reads were answered from the recorded result, so
    # only one of them is a real execution. The limit is on rounds, and nothing truncated them.
    assert context.limits.calls >= 1
    assert host.handled.count("read_file") == 1, host.handled
    with SessionLocal() as db:
        row = require_row(db, LocalTask, context.task_id)
        assert row.tool_calls_used >= 1


def test_a_write_after_the_test_run_forces_verification(setup):
    """The LA failure: write → run_process → list_directory ended the loop with stale tests."""
    context, _events, root, host = setup
    app = root / "app.py"

    def fix():
        app.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8", newline="\n")
        return _call(
            "write_file",
            {"path": str(app), "content": "def add(a, b):\n    return a + b\n", "purpose": "fix"},
            "w1",
        )

    scripts = [
        _call("read_file", {"path": str(app), "purpose": "read"}, "r1"),
        # A first test run that still fails, then the model "finishes" with a listing.
        _call("run_python", {"argv": ["-m", "pytest", "-q"], "cwd": str(root), "purpose": "tests"}, "t1"),
        fix,
        _call("list_directory", {"path": str(root), "purpose": "look"}, "l1"),
    ]
    orchestrator = ToolOrchestrator(make_registry(), ToolExecutor(make_registry()))
    asyncio.run(
        orchestrator.prepare(
            ScriptedPlanner(scripts), [{"role": "user", "content": context.user_prompt}], 0, context, {}
        )
    )

    with SessionLocal() as db:
        row = require_row(db, LocalTask, context.task_id)
        # The write made the earlier test run stale, and the controller recorded exactly that.
        assert (row.verification or {}).get("tests") in {"stale", "passed", "failed"}
        # A verification call happened after the last write.
        commands = (row.checkpoint or {}).get("commands") or []
        tools = [item.get("tool") for item in commands]
        last_write = max(
            (index for index, name in enumerate(tools) if name in {"write_file", "patch_file"}),
            default=-1,
        )
        assert any(name in {"run_python", "run_process"} for name in tools[last_write + 1 :]), (
            f"no verification after the final write: {tools}"
        )


def test_a_twenty_step_mixed_cycle_is_not_stopped_early(setup):
    """A realistic build/fix/verify cycle: no hidden ceiling anywhere below the hard limit.

    The challenge is the shape of the work, not a counter: several writes, reads, a patch, a
    failing test run, a fix, a passing test run and a final verification. The controller must
    execute all of them and only then answer.
    """
    import hashlib as _hash
    from decimal import Decimal  # noqa: F401  (kept local; the test only needs a stable script)

    context, _events, root, host = setup
    app = root / "app.py"
    notes = root / "notes.md"
    helper = root / "helper.py"

    def sha(path):
        return _hash.sha256(path.read_bytes()).hexdigest()

    def patch_notes():
        return _call(
            "patch_file",
            {
                "path": str(notes),
                "old_text": "note one",
                "new_text": "note one\nnote two",
                "expected_before_sha256": sha(notes),
                "purpose": "extend notes",
            },
            "p7",
        )

    def patch_helper():
        return _call(
            "patch_file",
            {
                "path": str(helper),
                "old_text": "value = 1",
                "new_text": "value = 2",
                "expected_before_sha256": sha(helper),
                "purpose": "fix helper value",
            },
            "p10",
        )

    scripts = [
        _call("list_directory", {"path": str(root), "purpose": "inspect"}, "s1"),
        _call("read_file", {"path": str(app), "purpose": "read source"}, "s2"),
        _call(
            "run_python",
            {"argv": ["-m", "pytest", "-q"], "cwd": str(root), "purpose": "baseline tests"},
            "s3",
        ),
        _call(
            "write_file",
            {"path": str(notes), "content": "note one\n", "purpose": "write notes"},
            "s4",
        ),
        _call("read_file", {"path": str(notes), "purpose": "read notes"}, "s5"),
        patch_notes,
        _call("read_file", {"path": str(notes), "purpose": "re-read notes"}, "s8"),
        _call(
            "write_file",
            {"path": str(helper), "content": "value = 1\n", "purpose": "write helper"},
            "s9",
        ),
        _call("read_file", {"path": str(helper), "purpose": "read helper"}, "s11"),
        patch_helper,
        _call("read_file", {"path": str(helper), "purpose": "re-read helper"}, "s12"),
        _call(
            "run_python",
            {"argv": ["-m", "pytest", "-q"], "cwd": str(root), "purpose": "tests after docs"},
            "s13",
        ),
        _call(
            "write_file",
            {
                "path": str(app),
                "content": "def add(a, b):\n    return a + b\n",
                "purpose": "fix the failing source",
            },
            "s14",
        ),
        _call("read_file", {"path": str(app), "purpose": "verify fix"}, "s15"),
        _call(
            "run_python",
            {"argv": ["-m", "pytest", "-q"], "cwd": str(root), "purpose": "tests after fix"},
            "s16",
        ),
        _call(
            "run_python",
            {"argv": ["-c", "import app; print(app.add(2, 2))"], "cwd": str(root), "purpose": "smoke"},
            "s17",
        ),
        _call("read_file", {"path": str(root / "test_app.py"), "purpose": "final read of the tests"}, "s18"),
        _call("search_code", {"root": str(root), "query": "def add", "purpose": "find source"}, "s19"),
        _call("list_directory", {"path": str(root), "purpose": "final listing"}, "s20"),
        _call(
            "run_python",
            {"argv": ["-m", "pytest", "-q"], "cwd": str(root), "purpose": "final tests"},
            "s21",
        ),
    ]
    orchestrator = ToolOrchestrator(make_registry(), ToolExecutor(make_registry()))
    asyncio.run(
        orchestrator.prepare(
            ScriptedPlanner(scripts), [{"role": "user", "content": context.user_prompt}], 0, context, {}
        )
    )

    assert len(host.handled) >= 20, host.handled
    assert context.limits.calls >= 20
    with SessionLocal() as db:
        row = require_row(db, LocalTask, context.task_id)
        assert row.tool_calls_used >= 18, row.tool_calls_used
        assert row.status in {"COMPLETED", "FAILED"}
        commands = (row.checkpoint or {}).get("commands") or []
        tools = [item.get("tool") for item in commands]
        assert tools.count("run_python") >= 4, tools
        # The final test run follows the final write: the controller did not stop on the first
        # green suite and did not leave the last edit unverified.
        last_write = max(
            (index for index, name in enumerate(tools) if name in {"write_file", "patch_file"}),
            default=-1,
        )
        assert "run_python" in tools[last_write + 1 :], tools


def test_a_plain_folder_does_not_force_a_git_review(tmp_path, client, auth):
    """A build into a non-repository folder must not be sent to `git_status` forever."""
    from app.tools.local.task import LocalTaskController

    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    root = tmp_path / "plain"
    root.mkdir()
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="plain",
            status=machine.EXECUTING,
            original_user_request=f"Проверь проект в {root} и исправь ошибки",
            tool_budget=40,
            file_change_budget=20,
            facts={"scope": {"primary_root": str(root)}, "tests_passed": True},
            verification={"tests": "passed"},
            checkpoint={"commands": [{"tool": "run_python"}], "test_command": ["pytest", "-q"]},
        )
        db.add(task)
        db.commit()
        db.refresh(task)

        class _Context:
            task_id = task.id
            autonomous = True
            coding_task = True
            computer_mode = "trusted"
            workspace = type(
                "W", (), {"root": str(root), "test_command": ["pytest"], "test_via": "run_python"}
            )()

        forced = LocalTaskController().next_forced_action(_Context())

    # No repository means no git review to demand; the independent verification is still owed.
    assert forced is not None
    assert forced[0] == "verify_result", forced


def test_a_finished_build_owes_an_independent_verification(tmp_path, client, auth):
    """A green suite does not close a build: the controller forces `verify_result` once.

    The paid LIVE run e1845955 wrote, ran and served TaskDesk, then closed as COMPLETED while
    provenance stayed INCOMPLETE_TRACE, because nothing ever asked for an independent
    verification: the model simply did not call `verify_result`.
    """
    from app.tools.local.task import LocalTaskController

    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    root = tmp_path / "plain"
    root.mkdir()
    written = root / "app.py"
    written.write_text("x = 1\n", encoding="utf-8")
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="plain",
            status=machine.EXECUTING,
            original_user_request=f"Проверь проект в {root} и исправь ошибки",
            tool_budget=40,
            file_change_budget=20,
            facts={
                "scope": {"primary_root": str(root)},
                "tests_passed": True,
                "file_hashes": {str(written): "a" * 64},
            },
            verification={"tests": "passed"},
            checkpoint={"commands": [{"tool": "run_python"}], "test_command": ["-m", "pytest", "-q"]},
        )
        db.add(task)
        db.commit()
        db.refresh(task)

        class _Context:
            task_id = task.id
            autonomous = True
            coding_task = True
            computer_mode = "trusted"
            workspace = type(
                "W", (), {"root": str(root), "test_command": ["-m", "pytest"], "test_via": "run_python"}
            )()

        forced = LocalTaskController().next_forced_action(_Context())

    assert forced is not None
    name, arguments = forced
    assert name == "verify_result", forced
    kinds = [check["kind"] for check in arguments["checks"]]
    assert "file_exists" in kinds
    assert "command" in kinds
    by_kind = {check["kind"]: check for check in arguments["checks"]}
    assert by_kind["file_exists"]["target"] == str(written)
    assert by_kind["command"]["exit_code"] == 0
    assert by_kind["command"]["cwd"] == str(root)


def test_an_independent_verification_is_owed_even_with_computer_off(tmp_path, client, auth):
    """The verifier is a backend check, not a device action: Computer off must not hide it.

    The LEVEL 7 run finished with tests passed and `evidence_ok` null because the forced
    verification sat behind the `computer_mode == off` guard.
    """
    from app.tools.local.task import LocalTaskController

    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    root = tmp_path / "plain"
    root.mkdir()
    written = root / "app.py"
    written.write_text("x = 1\n", encoding="utf-8")
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="plain",
            status=machine.EXECUTING,
            original_user_request=f"Создай проект в {root} и запусти pytest",
            tool_budget=40,
            file_change_budget=20,
            facts={
                "scope": {"primary_root": str(root)},
                "tests_passed": True,
                "file_hashes": {str(written): "a" * 64},
            },
            verification={"tests": "passed"},
            checkpoint={"commands": [{"tool": "run_python"}], "test_command": ["-m", "pytest", "-q"]},
        )
        db.add(task)
        db.commit()
        db.refresh(task)

        class _Context:
            task_id = task.id
            autonomous = True
            coding_task = True
            computer_mode = "off"
            workspace = type(
                "W", (), {"root": str(root), "test_command": ["-m", "pytest"], "test_via": "run_python"}
            )()

        forced = LocalTaskController().next_forced_action(_Context())

    assert forced is not None, "the independent verification must still be owed"
    assert forced[0] == "verify_result"


def test_a_recorded_verification_is_not_forced_again(tmp_path, client, auth):
    """The model may verify itself; the controller does not repeat a fresh check."""
    from app.tools.local.task import LocalTaskController

    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    root = tmp_path / "plain"
    root.mkdir()
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="plain",
            status=machine.EXECUTING,
            original_user_request=f"Проверь проект в {root} и исправь ошибки",
            tool_budget=40,
            file_change_budget=20,
            facts={
                "scope": {"primary_root": str(root)},
                "tests_passed": True,
                "verification_recorded": True,
            },
            verification={"tests": "passed"},
            checkpoint={"commands": [{"tool": "run_python"}], "test_command": ["-m", "pytest", "-q"]},
        )
        db.add(task)
        db.commit()
        db.refresh(task)

        class _Context:
            task_id = task.id
            autonomous = True
            coding_task = True
            computer_mode = "trusted"
            workspace = type(
                "W", (), {"root": str(root), "test_command": ["-m", "pytest"], "test_via": "run_python"}
            )()

        assert LocalTaskController().next_forced_action(_Context()) is None


def test_a_write_after_the_verification_owes_it_again(tmp_path, client, auth):
    """An edit invalidates the check, so the obligation is recorded again."""
    from app.tools.local.task import LocalTaskController

    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    root = tmp_path / "plain"
    root.mkdir()
    written = root / "app.py"
    written.write_text("x = 2\n", encoding="utf-8")
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="plain",
            status=machine.EXECUTING,
            original_user_request=f"Проверь проект в {root} и исправь ошибки",
            tool_budget=40,
            file_change_budget=20,
            facts={
                "scope": {"primary_root": str(root)},
                "tests_passed": True,
                "verification_recorded": True,
            },
            verification={"tests": "passed"},
            checkpoint={"commands": [{"tool": "run_python"}], "test_command": ["-m", "pytest", "-q"]},
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        controller = LocalTaskController()
        controller._capture_facts(
            task,
            "write_file",
            {"text": "written", "metadata": {"path": str(written), "after_sha256": "b" * 64}},
            arguments={},
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        assert task.facts["verification_recorded"] is False
        assert task.facts["verification_stale"] is True


def test_the_forced_verification_is_executed_and_recorded(setup):
    """The controller's own `verify_result` runs the project's tests and records the pass.

    This is the wiring the paid LIVE run was missing: a green suite at the end of the loop is
    turned into a real, recorded independent verification, so provenance has something to read.
    """
    from sqlalchemy import select

    from app.tools.models import TaskEvent

    context, _events, root, host = setup
    app = root / "app.py"
    sources = [
        _call("read_file", {"path": str(app), "purpose": "read source"}, "v1"),
        _call(
            "write_file",
            {
                "path": str(app),
                "content": "def add(a, b):\n    return a + b\n",
                "purpose": "fix the failing source",
            },
            "v2",
        ),
        _call(
            "run_python",
            {"argv": ["-m", "pytest", "-q"], "cwd": str(root), "purpose": "project tests"},
            "v3",
        ),
    ]
    orchestrator = ToolOrchestrator(make_registry(), ToolExecutor(make_registry()))
    asyncio.run(
        orchestrator.prepare(
            ScriptedPlanner(sources),
            [{"role": "user", "content": context.user_prompt}],
            0,
            context,
            {},
        )
    )

    with SessionLocal() as db:
        row = require_row(db, LocalTask, context.task_id)
        assert row.facts.get("verification_recorded") is True, row.facts
        kinds = [
            event.kind for event in db.scalars(select(TaskEvent).where(TaskEvent.task_id == context.task_id))
        ]
        assert "VERIFY_PASSED" in kinds, kinds


def test_a_research_write_owes_a_fresh_check_with_the_current_digest(tmp_path, client, auth):
    """A deliverable written by a research task is not a failed test suite.

    The LIVE research run ended FAILED with `tests=stale` because every write invalidated the
    verification and only coding tasks were forced to re-check. A non-coding task must re-verify
    the files it wrote, using the digest recorded for the newest write (never an older hash).
    """
    from app.tools.local.task import LocalTaskController

    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    root = tmp_path / "research"
    root.mkdir()
    report = root / "report.md"
    report.write_text("# report\n", encoding="utf-8")
    digest = "c" * 64
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="research",
            status=machine.EXECUTING,
            original_user_request="Проведи исследование и сохрани report.md",
            tool_budget=0,
            file_change_budget=0,
            facts={
                "scope": {"primary_root": str(root)},
                "verified": [{"kind": "FILE_CREATED", "path": str(report), "after_sha": digest}],
                "verification_stale": True,
                "verification_recorded": False,
                "source_count": 3,
            },
            verification={"tests": "not_applicable"},
            checkpoint={"commands": [{"tool": "write_file"}], "test_command": []},
        )
        db.add(task)
        db.commit()
        db.refresh(task)

        class _Context:
            task_id = task.id
            autonomous = True
            coding_task = False
            computer_mode = "trusted"
            workspace = type("W", (), {"root": str(root), "test_command": [], "test_via": "run_python"})()

        action = LocalTaskController().next_forced_action(_Context())
        assert action is not None, "the controller owed no verification for a written deliverable"
        tool, arguments = action
        assert tool == "verify_result"
        sha_checks = [c for c in arguments["checks"] if c["kind"] == "file_sha256"]
        assert sha_checks and sha_checks[0]["expected"] == digest


def test_a_failed_verify_keeps_the_obligation(tmp_path, client, auth):
    """A failed independent check is exactly what must not clear the stale flag."""
    from app.tools.local.task import LocalTaskController

    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    root = tmp_path / "coding"
    root.mkdir()
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="coding",
            status=machine.EXECUTING,
            original_user_request="Исправь тесты в проекте",
            tool_budget=0,
            file_change_budget=0,
            facts={"scope": {"primary_root": str(root)}, "verification_stale": True},
            verification={"tests": "stale"},
            checkpoint={"commands": [], "test_command": ["-m", "pytest"]},
        )
        db.add(task)
        db.commit()
        db.refresh(task)

        class _Context:
            task_id = task.id
            coding_task = True

        controller = LocalTaskController()
        controller._capture_facts(
            task,
            "verify_result",
            {"text": "{}", "metadata": {}, "errors": ["verification_failed"]},
            arguments={"checks": [{"kind": "file_exists", "target": str(root)}]},
            context=_Context(),
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        assert task.facts["verification_stale"] is True
        assert task.facts.get("verification_recorded") is False
        assert task.verification["tests"] != "passed"


def test_a_passing_verify_on_a_research_task_reports_not_applicable(tmp_path, client, auth):
    """After a real pass, a research task reports `not_applicable`, never a lingering `stale`."""
    from app.tools.local.task import LocalTaskController

    headers = auth()
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    root = tmp_path / "research-ok"
    root.mkdir()
    with SessionLocal() as db:
        task = LocalTask(
            user_id=user_id,
            chat_id=chat_id,
            title="research",
            status=machine.EXECUTING,
            original_user_request="Исследуй тему",
            tool_budget=0,
            file_change_budget=0,
            facts={"scope": {"primary_root": str(root)}, "verification_stale": True},
            verification={"tests": "stale"},
            checkpoint={"commands": [], "test_command": []},
        )
        db.add(task)
        db.commit()
        db.refresh(task)

        class _Context:
            task_id = task.id
            coding_task = False

        controller = LocalTaskController()
        controller._capture_facts(
            task,
            "verify_result",
            {"text": '{"ok": true}', "metadata": {"ok": True}, "errors": []},
            arguments={"checks": [{"kind": "file_exists", "target": str(root)}]},
            context=_Context(),
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        assert task.facts["verification_stale"] is False
        assert task.facts["verification_recorded"] is True
        assert task.verification["tests"] == "not_applicable"


def test_a_package_layout_is_verified_from_its_own_root(setup):
    """The LIVE shape: `taskdesk/app` + `taskdesk/tests`, green only from `taskdesk/`.

    A forced verification that ran from the workspace root would fail the very suite the model
    made pass, because the backend is installed editable as `app` and shadows the project's own
    package at the root. The controller has to choose the directory the tests live in.
    """
    from sqlalchemy import select

    from app.tools.local.task import _tests_root
    from app.tools.models import TaskEvent

    context, _events, root, host = setup
    # The fixture ships a root-level project; this case is the nested one.
    (root / "app.py").unlink()
    (root / "test_app.py").unlink()
    package = root / "taskdesk"
    (package / "app").mkdir(parents=True)
    (package / "tests").mkdir(parents=True)
    (package / "app" / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (package / "tests" / "test_value.py").write_text(
        "from app import VALUE\n\n\ndef test_value():\n    assert VALUE == 1\n",
        encoding="utf-8",
    )
    assert _tests_root(str(root)) == str(package)

    scripts = [
        _call("list_directory", {"path": str(root), "purpose": "inspect"}, "n1"),
        _call(
            "run_python",
            {"argv": ["-m", "pytest", "-q"], "cwd": str(package), "purpose": "project tests"},
            "n2",
        ),
    ]
    orchestrator = ToolOrchestrator(make_registry(), ToolExecutor(make_registry()))
    asyncio.run(
        orchestrator.prepare(
            ScriptedPlanner(scripts),
            [{"role": "user", "content": context.user_prompt}],
            0,
            context,
            {},
        )
    )

    with SessionLocal() as db:
        row = require_row(db, LocalTask, context.task_id)
        assert row.facts.get("verification_recorded") is True, row.facts
        kinds = [
            event.kind for event in db.scalars(select(TaskEvent).where(TaskEvent.task_id == context.task_id))
        ]
        assert "VERIFY_PASSED" in kinds, kinds
