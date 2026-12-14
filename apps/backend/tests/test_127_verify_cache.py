"""Re-proving a result the controller already proved is wasted money.

A live run called `verify_result` four times for the same checks against the same unchanged files,
and every extra turn re-sends the whole transcript to the model. The verifier now reuses a passing
run while the state it described is unchanged, and never reuses a failed one or one whose files
have been rewritten.
"""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace

from app.database import SessionLocal
from app.tools.agent_tools import VerifyArgs, VerifyProvider
from app.tools.models import LocalTask


def _task(db, user_id, chat_id, root):
    row = LocalTask(
        user_id=user_id,
        chat_id=chat_id,
        status="VERIFYING",
        current_phase="VERIFYING",
        title="verify",
        original_user_request="verify the output",
        facts={"scope": {"primary_root": str(root)}},
    )
    db.add(row)
    db.commit()
    return row


def _context(row_id, root):
    settings = SimpleNamespace(workspace_roots=[str(root)])
    workspace = SimpleNamespace(primary_root=str(root))
    return SimpleNamespace(
        task_id=row_id,
        user_id="u",
        chat_id="c",
        secrets=(),
        settings=settings,
        workspace=workspace,
        origin="model",
    )


def _run(provider, context, checks):
    return asyncio.run(provider.execute(VerifyArgs(checks=checks), context))


def test_an_identical_passing_verification_is_reused_not_rerun(client, auth, tmp_path):
    headers = auth("verify-cache@example.com")
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    output = tmp_path / "report.md"
    output.write_text("done\n", encoding="utf-8")

    with SessionLocal() as db:
        row = _task(db, user_id, chat_id, tmp_path)
        task_id = row.id

    provider = VerifyProvider()
    context = _context(task_id, tmp_path)
    checks = [{"kind": "file_exists", "target": str(output)}]

    first = _run(provider, context, checks)
    assert first.metadata.get("cached") is not True
    assert json.loads(first.text)["ok"] is True

    second = _run(provider, context, checks)
    assert second.metadata.get("cached") is True, second.metadata
    assert json.loads(second.text)["ok"] is True

    # Rewriting the file invalidates the cached pass: the evidence described older bytes.
    os.utime(output, None)
    output.write_text("changed and larger\n", encoding="utf-8")
    third = _run(provider, context, checks)
    assert third.metadata.get("cached") is not True


def test_a_failed_verification_is_never_reused(client, auth, tmp_path):
    headers = auth("verify-cache-fail@example.com")
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    with SessionLocal() as db:
        row = _task(db, user_id, chat_id, tmp_path)
        task_id = row.id

    provider = VerifyProvider()
    context = _context(task_id, tmp_path)
    checks = [{"kind": "file_exists", "target": str(tmp_path / "absent.txt")}]

    first = _run(provider, context, checks)
    assert json.loads(first.text)["ok"] is False
    second = _run(provider, context, checks)
    assert second.metadata.get("cached") is not True
