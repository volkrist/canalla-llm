"""The model must be able to repair a contract entry the controller cannot verify.

Live evidence (13 Dec 2026, A100, `inventory` task): the model declared `code-fix` and
`no-test-edit` as custom requirements with no usable check, fixed the real bug and passed the real
tests, then had no legal move — the controller kept reporting `contract_custom_unverified`, the
model retried `verify_result` with the wrong schema and the task never completed. These tests pin
the repair path: a supported check makes the requirement provable, and revision never touches the
user's own goal sentence or the seeded obligations.
"""

from __future__ import annotations

import asyncio
import hashlib
from types import SimpleNamespace

from app.database import SessionLocal
from app.tools.local import goal_contract
from app.tools.local.contract_tool import ContractArgs, ContractProvider
from app.tools.models import LocalTask, TaskEvent


def _task(db, user_id, chat_id, root):
    row = LocalTask(
        user_id=user_id,
        chat_id=chat_id,
        status="EXECUTING",
        current_phase="EXECUTING",
        title="inventory",
        original_user_request="Найди настоящую причину, исправь код приложения, проверь тесты.",
        facts={"scope": {"primary_root": str(root)}, "goal_contract": {}},
    )
    db.add(row)
    db.commit()
    return row


def _context(row_id):
    return SimpleNamespace(
        task_id=row_id,
        user_id="u",
        chat_id="c",
        secrets=(),
        origin="model",
    )


def test_a_model_requirement_without_a_usable_check_blocks_and_the_revision_unblocks_it(client, auth, tmp_path):
    headers = auth("contract-revision@example.com")
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]
    source = tmp_path / "inventory.py"
    source.write_text("WANTED = 'fixed'\n", encoding="utf-8")

    with SessionLocal() as db:
        row = _task(db, user_id, chat_id, tmp_path)
        row.facts = {
            **dict(row.facts or {}),
            "goal_contract": goal_contract.from_model(
                {
                    "goal": "Fix the real cause and prove the tests pass.",
                    "deliverables": [
                        {
                            "kind": "custom",
                            "description": "code-fix",
                            # The model invented a check nobody implements.
                            "check": {"kind": "no-test-edit"},
                        }
                    ],
                },
                str(tmp_path),
            ),
            "goal_contract_seed": {"version": 2, "source": "deterministic", "goal": "seed", "deliverables": []},
        }
        db.commit()
        task_id = row.id

    contract = dict(_row_facts(task_id)["goal_contract"])
    # The invented check is not kept as if it were evaluable...
    assert contract["deliverables"][0].get("check") is None
    # ...and because it is the model's own note it does not block the user's goal.
    gaps = goal_contract.unmet(contract, str(tmp_path), {}, roots=[str(tmp_path)])
    assert not any(gap.startswith("contract_custom_unverified") for gap in gaps), gaps

    # A *user* requirement without a check is different: it blocks, and the model can repair it.
    contract["deliverables"].append(
        {
            "id": "d9",
            "kind": "custom",
            "description": "code-fix",
            "source": "user",
            "check": None,
        }
    )
    gaps = goal_contract.unmet(contract, str(tmp_path), {}, roots=[str(tmp_path)])
    assert any(gap.startswith("contract_custom_unverified:d9") for gap in gaps), gaps

    # ...but the model can replace it with a check the controller really runs.
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    revision = ContractArgs(
        mode="replace",
        goal="Fix the real cause and prove the tests pass.",
        deliverables=[
            {
                "kind": "custom",
                "description": "code-fix",
                "check": {"kind": "file_sha256", "path": "inventory.py", "sha256": digest},
            }
        ],
    )
    result = asyncio.run(ContractProvider().execute(revision, _context(task_id)))
    assert "code-fix" in result.text

    facts = _row_facts(task_id)
    revised = dict(facts["goal_contract"])
    # The user's own goal sentence is never replaced by a later restatement.
    assert revised["goal"].startswith("Fix the real cause")
    assert goal_contract.unmet(revised, str(tmp_path), {}, roots=[str(tmp_path)]) == []

    # A file that no longer matches the declared digest is still a real, reported gap.
    source.write_text("WANTED = 'changed'\n", encoding="utf-8")
    gaps = goal_contract.unmet(revised, str(tmp_path), {}, roots=[str(tmp_path)])
    assert any(gap.startswith("contract_file_sha256") for gap in gaps), gaps

    with SessionLocal() as db:
        kinds = [item.kind for item in db.query(TaskEvent).filter(TaskEvent.task_id == task_id)]
    assert "CONTRACT_REVISED" in kinds


def test_a_revision_cannot_erase_a_seeded_obligation(client, auth, tmp_path):
    headers = auth("contract-seed@example.com")
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]

    seed = goal_contract.from_model(
        {
            "goal": "Write the report.",
            "deliverables": [{"kind": "file", "path": "report.md", "min_bytes": 10}],
        },
        str(tmp_path),
    )
    seed["source"] = "deterministic"
    with SessionLocal() as db:
        row = _task(db, user_id, chat_id, tmp_path)
        row.facts = {**dict(row.facts or {}), "goal_contract": seed, "goal_contract_seed": seed}
        db.commit()
        task_id = row.id

    revision = ContractArgs(mode="replace", goal="Everything is fine.", deliverables=[])
    asyncio.run(ContractProvider().execute(revision, _context(task_id)))

    revised = dict(_row_facts(task_id)["goal_contract"])
    paths = [item.get("path") for item in revised["deliverables"]]
    assert "report.md" in paths, revised
    assert revised["goal"].startswith("Write the report")


def test_a_revision_cannot_drop_a_user_requirement_whatever_its_kind(client, auth, tmp_path):
    headers = auth("contract-user-keep@example.com")
    user_id = client.get("/auth/me", headers=headers).json()["id"]
    chat_id = client.post("/chats", headers=headers, json={}).json()["id"]

    seed = goal_contract.from_model(
        {
            "goal": "Write the report and keep the user's rule.",
            "deliverables": [
                {"kind": "custom", "description": "open the app through its window"}
            ],
            "verification_requirements": [
                {"text": "prove the window was opened", "source": "user"}
            ],
        },
        str(tmp_path),
    )
    seed["deliverables"][0]["source"] = "user"
    with SessionLocal() as db:
        row = _task(db, user_id, chat_id, tmp_path)
        row.facts = {**dict(row.facts or {}), "goal_contract": seed}
        db.commit()
        task_id = row.id

    revision = ContractArgs(mode="replace", goal="Everything is fine.", deliverables=[])
    asyncio.run(ContractProvider().execute(revision, _context(task_id)))

    facts = _row_facts(task_id)
    revised = dict(facts["goal_contract"])
    assert any(
        item.get("description") == "open the app through its window"
        for item in revised["deliverables"]
    ), revised
    assert any(
        item.get("text") == "prove the window was opened"
        for item in revised["verification_requirements"]
    ), revised
    assert facts["goal_contract_history"][-1]["mode"] == "replace"


def _row_facts(task_id):
    with SessionLocal() as db:
        row = db.get(LocalTask, task_id)
        assert row is not None
        return dict(row.facts or {})
