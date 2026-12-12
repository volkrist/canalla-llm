"""A universal, model-built contract for what an assignment must actually deliver.

The deterministic parsers in `browser_goal` and `obligations` are useful, but an arbitrary
request is not a list of known phrases. This module stores a structured goal that the product
model itself proposes (goal, constraints, deliverables, required outcomes, verification) and
that the controller — not the model — checks before a task may be called complete.

The model may *propose* the contract; it may never *satisfy* it by writing prose. Every check
below is either a real observation (a file on disk, a live browser state, a recorded action) or
a value that must appear in a final answer.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

VERSION = 1

DELIVERABLE_KINDS = {
    "file",
    "directory",
    "browser_fill",
    "browser_click",
    "browser_submit",
    "browser_result",
    "answer",
    "tests",
    "custom",
}

CONTRACT_TOOL = {
    "type": "function",
    "function": {
        "name": "declare_goal_contract",
        "description": (
            "Record the user's assignment as a checkable contract. Call this once, before acting. "
            "Name only outcomes the user actually asked for; do not invent extra requirements."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "One sentence restating the end result."},
                "constraints": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Limits the user stated: paths, formats, things not to touch.",
                },
                "deliverables": {
                    "type": "array",
                    "description": "Concrete, observable outputs.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "kind": {"type": "string", "enum": sorted(DELIVERABLE_KINDS)},
                            "description": {"type": "string"},
                            "path": {"type": "string"},
                            "target": {"type": "string"},
                            "value": {"type": "string"},
                            "must_contain": {"type": "array", "items": {"type": "string"}},
                            "min_bytes": {"type": "integer"},
                            "must_mention": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["kind"],
                    },
                },
                "required_outcomes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "What must be true when the task ends.",
                },
                "verification_requirements": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "How the result can be checked independently.",
                },
                "subtasks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "The first decomposition; it may change later.",
                },
            },
            "required": ["goal", "deliverables"],
        },
    },
}

CONTRACT_POLICY = """You are the planning layer of an autonomous agent.
Read the user's assignment and declare its contract as a tool call.
Rules:
- The contract must describe the user's end result, not a sequence of tool names.
- Every deliverable must be observable: a file, a directory, a browser field value, a click,
  a form submission, an observed page result, a required answer value, or a test outcome.
- Use relative paths for files; they are resolved inside the workspace.
- Name a constraint only when the user stated one.
- Do not add requirements the user did not ask for. Do not omit a stated requirement.
- Reply with the `declare_goal_contract` tool call only.
"""


def _text(value, limit: int = 400) -> str:
    return " ".join(str(value or "").split())[:limit]


def _list(value, limit: int = 12) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    result = []
    for item in value[:limit]:
        text = _text(item, 300)
        if text and text not in result:
            result.append(text)
    return result


def _safe_relative(path: str, root: str) -> str:
    """A workspace-relative path, or "" when the model named something outside the root."""
    value = str(path or "").strip().replace("\\", "/")
    if not value or "\x00" in value:
        return ""
    if value.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", value):
        candidate = Path(os.path.normpath(value))
        try:
            base = Path(os.path.normpath(root or os.getcwd()))
            return str(candidate.relative_to(base)).replace("\\", "/")
        except (ValueError, OSError):
            return ""
    if any(part == ".." for part in Path(value).parts):
        return ""
    return value


def _deliverable(item: dict, root: str) -> dict | None:
    kind = _text(item.get("kind"), 32).lower()
    if kind not in DELIVERABLE_KINDS:
        return None
    entry: dict = {"kind": kind, "description": _text(item.get("description"), 300)}
    if kind in {"file", "directory"}:
        raw_path = str(item.get("path") or item.get("target") or "")
        path = _safe_relative(raw_path, root)
        if not path:
            return None
        entry["path"] = path
        entry["min_bytes"] = max(0, min(int(item.get("min_bytes") or 0), 10_000_000))
        entry["must_contain"] = _list(item.get("must_contain"))
    elif kind in {"browser_fill", "browser_click"}:
        target = _text(item.get("target"), 120)
        if not target:
            return None
        entry["target"] = target
        if kind == "browser_fill":
            entry["value"] = _text(item.get("value"), 300)
    elif kind == "answer":
        entry["must_mention"] = _list(item.get("must_mention"))
        if not entry["must_mention"]:
            return None
    elif kind == "tests":
        entry["description"] = entry["description"] or "the project's own tests pass"
    return entry


def from_model(payload: dict, root: str) -> dict | None:
    if not isinstance(payload, dict):
        return None
    goal = _text(payload.get("goal"))
    deliverables = payload.get("deliverables")
    if not isinstance(deliverables, list):
        return None
    cleaned = [
        item
        for item in (_deliverable(raw, root) for raw in deliverables[:16] if isinstance(raw, dict))
        if item
    ]
    if not goal and not cleaned:
        return None
    return {
        "version": VERSION,
        "source": "model",
        "goal": goal,
        "constraints": _list(payload.get("constraints")),
        "deliverables": cleaned,
        "required_outcomes": _list(payload.get("required_outcomes")),
        "verification_requirements": _list(payload.get("verification_requirements")),
        "subtasks": _list(payload.get("subtasks"), limit=16),
        "observations": [],
        "unresolved_obligations": [],
        "recovery_state": {},
    }


def from_browser_goal(goal: dict | None, root: str) -> list[dict]:
    if not goal:
        return []
    result: list[dict] = []
    for field in goal.get("fields") or []:
        target = _text(field.get("name"), 120)
        if target:
            result.append(
                {
                    "kind": "browser_fill",
                    "target": target,
                    "value": _text(field.get("value"), 300),
                    "description": f"fill {target}",
                }
            )
    if goal.get("submit"):
        result.append({"kind": "browser_submit", "description": "submit the form"})
    if goal.get("clicks"):
        for index in range(int(goal["clicks"])):
            result.append(
                {"kind": "browser_click", "target": f"requested control {index + 1}", "description": "click"}
            )
    return result


def seed(prompt: str, root: str) -> dict:
    """A deterministic contract from the parsers, used alone when no model is available."""
    from .browser_goal import goal_from_prompt

    browser = goal_from_prompt(prompt)
    return {
        "version": VERSION,
        "source": "deterministic",
        "goal": _text(prompt),
        "constraints": [],
        "deliverables": from_browser_goal(browser, root),
        "required_outcomes": _list((browser or {}).get("criteria")),
        "verification_requirements": [],
        "subtasks": [],
        "observations": [],
        "unresolved_obligations": [],
        "recovery_state": {},
    }


def merge(*contracts: dict | None) -> dict:
    """Combine a deterministic seed with the model's contract without losing either."""
    valid = [item for item in contracts if isinstance(item, dict)]
    if not valid:
        return seed("", "")
    base = dict(valid[0])
    base["deliverables"] = list(base.get("deliverables") or [])
    for extra in valid[1:]:
        if extra.get("source") == "model":
            base["source"] = "model"
            base["goal"] = extra.get("goal") or base.get("goal") or ""
        for key in ("constraints", "required_outcomes", "verification_requirements", "subtasks"):
            merged = list(base.get(key) or [])
            for item in extra.get(key) or []:
                if item not in merged:
                    merged.append(item)
            base[key] = merged[:16]
        for deliverable in extra.get("deliverables") or []:
            if deliverable not in base["deliverables"]:
                base["deliverables"].append(deliverable)
    base["deliverables"] = base["deliverables"][:24]
    base.setdefault("observations", [])
    base.setdefault("unresolved_obligations", [])
    base.setdefault("recovery_state", {})
    return base


def render(contract: dict, limit: int = 20) -> str:
    """The compact text the model sees. It is state, not a second system prompt."""
    if not contract:
        return ""
    lines = ["GOAL CONTRACT (authoritative; the controller checks these, not your prose):"]
    if contract.get("goal"):
        lines.append("goal: " + _text(contract["goal"], 400))
    for key in ("constraints", "required_outcomes", "verification_requirements"):
        values = contract.get(key) or []
        if values:
            lines.append(f"{key}: " + "; ".join(str(item) for item in values[:8]))
    deliverables = contract.get("deliverables") or []
    if deliverables:
        lines.append("deliverables:")
        for item in deliverables[:limit]:
            kind = item.get("kind")
            if kind in {"file", "directory"}:
                lines.append(f"- {kind}: {item.get('path')} {item.get('description') or ''}".rstrip())
            elif kind == "browser_fill":
                lines.append(f"- browser_fill: {item.get('target')} = {item.get('value')}")
            elif kind in {"browser_click", "browser_submit"}:
                lines.append(f"- {kind}: {item.get('description') or item.get('target') or ''}".rstrip())
            elif kind == "answer":
                lines.append("- answer must mention: " + ", ".join(item.get("must_mention") or []))
            else:
                lines.append(f"- {kind}: {item.get('description') or ''}".rstrip())
    unresolved = contract.get("unresolved_obligations") or []
    if unresolved:
        lines.append("unresolved: " + ", ".join(str(item) for item in unresolved[:8]))
    return "\n".join(lines)


def _resolve(path: str, root: str) -> Path | None:
    if not root:
        # Without a workspace boundary a relative path has no trustworthy meaning; checking it
        # against the process cwd would be a different directory than the user meant.
        return None
    relative = _safe_relative(path, root)
    if not relative:
        return None
    base = Path(root or os.getcwd())
    candidate = (base / relative).resolve()
    try:
        candidate.relative_to(base.resolve())
    except (ValueError, OSError):
        return None
    return candidate


def unmet(
    contract: dict,
    root: str,
    facts: dict,
    *,
    verification: dict | None = None,
    final_text: str | None = None,
) -> list[str]:
    """Everything the contract still requires, named individually."""
    if not isinstance(contract, dict):
        return []
    from .browser_goal import status as browser_status

    missing: list[str] = []
    browser = browser_status(facts or {})
    for item in contract.get("deliverables") or []:
        kind = item.get("kind")
        if kind in {"file", "directory"} and not root:
            # There is no workspace boundary to resolve a relative path against. Reporting a
            # permanent gap would make an otherwise correct task impossible; the file does not
            # belong to a task scope at all.
            continue
        if kind == "file":
            path = _resolve(item.get("path") or "", root)
            if path is None:
                missing.append(f"contract_file_outside_scope:{item.get('path')}")
                continue
            if not path.is_file():
                missing.append(f"contract_file_missing:{item.get('path')}")
                continue
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                content = ""
            if item.get("min_bytes") and path.stat().st_size < int(item["min_bytes"]):
                missing.append(f"contract_file_too_small:{item.get('path')}")
                continue
            absent = [needle for needle in item.get("must_contain") or [] if needle not in content]
            if absent:
                missing.append(
                    f"contract_file_content:{item.get('path')}:{','.join(absent[:3])}"
                )
        elif kind == "directory":
            path = _resolve(item.get("path") or "", root)
            if path is None or not path.is_dir():
                missing.append(f"contract_directory_missing:{item.get('path')}")
        elif kind == "browser_fill":
            target = item.get("target") or ""
            goal = {"fields": [{"name": target, "value": item.get("value") or ""}]}
            gaps = _missing_browser(facts, goal)
            if gaps and not _value_was_typed(facts, item.get("value") or ""):
                # A user-facing label (“Full Name”) is not an HTML id. When the exact requested
                # value was written into the page, the label does not need to match a selector;
                # the value is the stronger, label-agnostic proof.
                missing.append(f"contract_browser_fill:{target}")
        elif kind == "browser_click":
            target = item.get("target") or ""
            if not browser["click_actions"]:
                missing.append(f"contract_browser_click:{target}")
        elif kind == "browser_submit":
            if not browser["submitted"]:
                missing.append("contract_browser_submit")
        elif kind == "browser_result":
            pages = [
                entry
                for entry in (facts or {}).get("verified") or []
                if isinstance(entry, dict) and entry.get("kind") == "BROWSER_PAGE"
            ]
            if not pages or not str(pages[-1].get("excerpt") or "").strip():
                missing.append("contract_browser_result")
        elif kind == "answer" and final_text is not None:
            absent = [
                needle
                for needle in item.get("must_mention") or []
                if str(needle).casefold() not in str(final_text).casefold()
            ]
            if absent:
                missing.append("contract_answer:" + ",".join(absent[:3]))
        elif kind == "tests":
            state = (verification or {}).get("tests")
            if state not in {"passed", "not_required"}:
                missing.append("contract_tests_not_verified")
    # `required_outcomes` are the model's semantic restatement. They are context for the model
    # and are not turned into permanent gaps: a controller cannot honestly prove a sentence. The
    # observable deliverables above are the gate, which is what stops a prose-only completion.
    return missing


def _missing_browser(facts: dict, goal: dict) -> list[str]:
    from .browser_goal import unmet as browser_unmet

    return browser_unmet(facts or {}, goal)


def _value_was_typed(facts: dict, value: str) -> bool:
    """Was this exact value written into the live page, whatever the control is called?"""
    needle = str(value or "").strip()
    if not needle:
        return False
    from .browser_goal import status as browser_status

    state = browser_status(facts or {})
    if any(str(item.get("text") or "").strip() == needle for item in state["typed_actions"]):
        return True
    for entry in (facts or {}).get("verified") or []:
        if not isinstance(entry, dict) or entry.get("kind") != "BROWSER_STATE":
            continue
        for element in entry.get("elements") or []:
            if str(element.get("value") or "").strip() == needle:
                return True
    return False


def answer_gaps(contract: dict, text: str) -> list[str]:
    """Values the user asked to be told, which the final answer does not contain."""
    if not isinstance(contract, dict):
        return []
    value = str(text or "").casefold()
    gaps = []
    for item in contract.get("deliverables") or []:
        if item.get("kind") != "answer":
            continue
        absent = [
            needle
            for needle in item.get("must_mention") or []
            if str(needle).casefold() not in value
        ]
        if absent:
            gaps.append("contract_answer:" + ",".join(absent[:3]))
    return gaps


def unmet_outcomes_only(contract: dict, satisfied: list[str]) -> list[str]:
    """Outcomes the model itself listed, minus the ones the controller observed as done."""
    done = {str(item).casefold() for item in satisfied or []}
    return [
        f"contract_outcome:{_text(item, 160)}"
        for item in contract.get("required_outcomes") or []
        if _text(item, 160).casefold() not in done
    ]


def from_tool_calls(decision: dict) -> dict | None:
    """Read the contract from the model's forced tool call, or from JSON content."""
    for call in (decision or {}).get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        function = call.get("function") or {}
        if str(function.get("name") or "") != "declare_goal_contract":
            continue
        raw = function.get("arguments")
        if isinstance(raw, dict):
            return raw
        try:
            value = json.loads(str(raw or "{}"))
        except ValueError:
            return None
        return value if isinstance(value, dict) else None
    content = str((decision or {}).get("content") or "")
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if match:
        try:
            value = json.loads(match.group(0))
        except ValueError:
            return None
        return value if isinstance(value, dict) else None
    return None


async def build(provider, prompt: str, root: str, usage: dict, plan_titles=()) -> dict:
    """Ask the product model for the contract once; fall back to the deterministic seed."""
    seeded = seed(prompt, root)
    # A scripted or mock planner is not a model: asking it for the contract would consume the
    # scripted tool call meant for the task itself (and a mock has no opinion to offer).
    if provider is None or not getattr(provider, "live_model", False):
        return seeded
    plan = "; ".join(str(item) for item in (plan_titles or [])[:16])
    messages = [
        {"role": "system", "content": CONTRACT_POLICY},
        {
            "role": "user",
            "content": "ASSIGNMENT\n"
            + str(prompt or "")[:4000]
            + (f"\n\nINITIAL PLAN\n{plan}" if plan else "")
            + (f"\n\nWORKSPACE ROOT\n{root}" if root else ""),
        },
    ]
    try:
        decision = await provider.plan_tools(messages, [CONTRACT_TOOL], usage)
    except Exception:
        return seeded
    payload = from_tool_calls(decision)
    model = from_model(payload, root) if payload else None
    return merge(seeded, model) if model else seeded
