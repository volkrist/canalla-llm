"""The model may correct its own goal contract while the task runs.

A contract declared once, before the model has inspected anything, can contain a requirement it
then discovers it cannot express observably. With no way to revise it, the controller legitimately
refuses to finish and the model has no legal move: a live run declared `code-fix` with no check,
was told the requirement was unverified on every turn, retried `verify_result` with the wrong
schema and ended without a result.

Revision never weakens the user's goal: the goal sentence and every seeded obligation are kept, and
`replace` only swaps the model's own entries. The controller still decides whether the merged
contract is satisfied.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..contracts import ToolError, ToolProvider, ToolResult


class ContractArgs(BaseModel):
    model_config = ConfigDict(extra="allow")
    mode: Literal["merge", "replace"] = "merge"
    goal: str | None = None
    constraints: list[dict[str, Any]] = Field(default_factory=list)
    deliverables: list[dict[str, Any]] = Field(default_factory=list)
    required_outcomes: list[dict[str, Any]] = Field(default_factory=list)
    verification_requirements: list[dict[str, Any]] = Field(default_factory=list)
    subtasks: list[dict[str, Any]] = Field(default_factory=list)


class ContractProvider(ToolProvider[ContractArgs]):
    async def execute(self, args: ContractArgs, context) -> ToolResult:
        from ...database import SessionLocal
        from ..models import LocalTask
        from . import goal_contract
        from .journal import append_event

        task_id = getattr(context, "task_id", None)
        if not task_id:
            raise ToolError("no_task", "a goal contract can only be revised inside a task")
        payload = args.model_dump(mode="json", exclude_none=True)
        with SessionLocal() as db:
            row = db.get(LocalTask, task_id)
            if row is None:
                raise ToolError("no_task")
            facts = dict(row.facts or {})
            current = facts.get("goal_contract") or {}
            seed = facts.get("goal_contract_seed") or None
            root = str((facts.get("scope") or {}).get("primary_root") or row.workspace or "")
            if facts.get("output_spec"):
                raise ToolError("invalid_arguments", "Named output checks are already fixed. Complete the next "
                                "missing action; do not redeclare the goal.")
            model_contract = goal_contract.from_model(payload, root)
            if model_contract is None:
                raise ToolError("invalid_arguments", "the contract declared no goal and no deliverables")
            request = row.original_user_request or ""
            problem = goal_contract.model_check_error(model_contract, request, facts, root=root)
            if problem:
                raise ToolError("invalid_arguments", problem)
            model_contract["source"] = "model"
            if args.mode == "replace":
                # `replace` exists to fix entries the model cannot express observably. It must not
                # quietly drop a concrete deliverable (a file, a browser result, a required answer)
                # that came from the user's assignment. Concrete entries and already-checkable
                # requirements survive; only the unverifiable ones are replaced.
                kept = {
                    "version": current.get("version") or goal_contract.VERSION,
                    "source": current.get("source") or "model",
                    "goal": current.get("goal") or "",
                    "deliverables": [
                        item
                        for item in current.get("deliverables") or []
                        # A model's own unverifiable working deliverable may be replaced; a user's
                        # requirement never is, whatever its kind.
                        if str(item.get("kind") or "") != "custom"
                        or str(item.get("source") or "") == "user"
                    ],
                    "constraints": [
                        item
                        for item in current.get("constraints") or []
                        # A user requirement is never dropped by a model revision, even when the
                        # model cannot (yet) express a check for it. Its provenance is the
                        # authority, not the presence of a check.
                        if item.get("check") or str(item.get("source") or "") == "user"
                    ],
                    "required_outcomes": [
                        item
                        for item in current.get("required_outcomes") or []
                        if item.get("check") or str(item.get("source") or "") == "user"
                    ],
                    "verification_requirements": [
                        item
                        for item in current.get("verification_requirements") or []
                        if str(item.get("source") or "") == "user"
                    ],
                }
                base = goal_contract.merge(seed, kept)
            else:
                base = current
            merged = goal_contract.merge(base, model_contract)
            # The user's own goal sentence is never replaced by a later restatement.
            merged["goal"] = str(current.get("goal") or merged.get("goal") or "")[:800]
            original_request = str(
                current.get("original_request") or merged.get("original_request") or ""
            )
            if original_request:
                merged["original_request"] = original_request
            merged["observations"] = list(current.get("observations") or [])
            merged["recovery_state"] = dict(current.get("recovery_state") or {})
            unresolved = [str(item) for item in current.get("unresolved_obligations") or []]
            merged["unresolved_obligations"] = [
                *unresolved,
                *[
                    str(item)
                    for item in model_contract.get("unresolved_obligations") or []
                    if item not in unresolved
                ],
            ]
            history = list(facts.get("goal_contract_history") or [])[-49:]
            history.append(
                {
                    "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "mode": args.mode,
                    "goal": merged.get("goal") or "",
                    "deliverables": [
                        str(item.get("id") or "") for item in merged.get("deliverables") or []
                    ][:50],
                    "outcomes": [
                        str(item.get("id") or "")
                        for item in merged.get("required_outcomes") or []
                    ][:50],
                    "constraints": [
                        str(item.get("id") or "") for item in merged.get("constraints") or []
                    ][:50],
                }
            )
            row.facts = {**facts, "goal_contract": merged, "goal_contract_history": history}
            if any(
                str((item.get("check") or {}).get("kind") or "") == "tests_unchanged"
                for item in merged.get("constraints") or []
            ) and not facts.get("baseline_test_hashes"):
                # Captured the first time the requirement exists; never re-captured afterwards,
                # because re-capturing would accept a modified test file as the baseline.
                row.facts["baseline_test_hashes"] = goal_contract.test_baseline(root)
            append_event(
                db,
                row.id,
                "CONTRACT_REVISED",
                {
                    "mode": args.mode,
                    "deliverables": len(merged.get("deliverables") or []),
                    "outcomes": len(merged.get("required_outcomes") or []),
                },
                getattr(context, "secrets", ()),
            )
            row.updated_at = datetime.now(timezone.utc)
            db.commit()
        return ToolResult(
            text=goal_contract.render(merged, limit=12),
            metadata={
                "origin": getattr(context, "origin", "model"),
                "deliverables": len(merged.get("deliverables") or []),
            },
        )
