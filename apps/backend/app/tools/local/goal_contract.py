"""A universal, model-built contract for what an assignment must actually deliver.

The model proposes the contract; the controller checks it. Every check is a real observation
(a file on disk, a live browser state, a recorded action, a recorded test result) or a value in
the final answer. A prose claim can never satisfy a deliverable.

Contract v2 adds stable obligation ids, hierarchical subtasks, explicit checks for required
outcomes, and no silent truncation. A list too large for one prompt is *decomposed* in rendering,
never dropped from storage; an overflow is reported as an unresolved obligation.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

VERSION = 2
# A hard physical bound, not a product limit. Exceeding it is surfaced as an unresolved obligation
# instead of silently discarding the user's requirements.
MAX_ENTRIES = 500

DELIVERABLE_KINDS = {
    "file",
    "directory",
    "browser_fill",
    "browser_click",
    "browser_submit",
    "installation",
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
            "Name only outcomes the user actually asked for; do not invent extra requirements. "
            "Every required outcome should carry a `check` the controller can observe."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "One sentence restating the end result."},
                "constraints": {
                    "type": "array",
                    "description": "Limits the user stated. `check` is optional but preferred.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "text": {"type": "string"},
                            "check": {"type": "object"},
                        },
                        "required": ["text"],
                    },
                },
                "deliverables": {
                    "type": "array",
                    "description": "Concrete, observable outputs. Use stable ids when re-declaring.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "kind": {"type": "string", "enum": sorted(DELIVERABLE_KINDS)},
                            "description": {"type": "string"},
                            "path": {"type": "string"},
                            "target": {"type": "string"},
                            "value": {"type": "string"},
                            "must_contain": {"type": "array", "items": {"type": "string"}},
                            "must_mention": {"type": "array", "items": {"type": "string"}},
                            "min_bytes": {"type": "integer"},
                            "subtask_id": {"type": "string"},
                            "check": {"type": "object"},
                        },
                        "required": ["kind"],
                    },
                },
                "required_outcomes": {
                    "type": "array",
                    "description": (
                        "What must be true when the task ends. Each outcome needs a check the "
                        "controller can observe, written as `check` (the alias `verification` is "
                        "accepted). Kinds and fields: file_exists{path}, "
                        "file_contains{path,text}, file_sha256{path,sha256}, "
                        "browser_value{target,value}, tests_passed{}, answer_contains{text}, "
                        "command{target} (or argv), http_ok{target}, port_open{target}, "
                        "process_alive{target}, db_row{target}, window_present{target}. "
                        "Without a usable check the outcome stays unverified and is reported."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "text": {"type": "string"},
                            "check": {"type": "object"},
                            "verification": {"type": "object"},
                        },
                        "required": ["text"],
                    },
                },
                "verification_requirements": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"id": {"type": "string"}, "text": {"type": "string"}},
                        "required": ["text"],
                    },
                },
                "subtasks": {
                    "type": "array",
                    "description": "The first decomposition; it may change later.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "title": {"type": "string"},
                            "parent_id": {"type": "string"},
                        },
                        "required": ["title"],
                    },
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
- Every required outcome should carry a check the controller can observe, written as `check`
  (the alias `verification` is accepted):
  file_exists {path}, file_contains {path,text}, file_sha256 {path,sha256},
  browser_value {target,value}, tests_passed, answer_contains {text},
  command {target}, http_ok {target}, port_open {target}, window_present {target}.
- If the user delegates selection of a program, use kind=installation (target=system for a
  Windows install, project for project-only, otherwise any). It requires a verified install.
  Do not pin a command, package, report file or version before research. If the user names
  a required program, keep its exact command check. Output in chat uses kind=answer;
  never turn input files into requested outputs. must_mention is only for verbatim strings
  explicitly required by the user, not English labels for answers in other languages.
- For read-only documentation search use kind=answer, not browser_result or browser_click.
  The research tools prove which source was read. Never require a form submission for search.
- For a native editor or desktop application, browser_* and DOM checks are invalid. Verify
  the saved document via file_contains and use the actual native window for UI actions.
- For binary files (PNG, XLSX, PDF or ZIP), file_exists proves presence only. Never use
  file_contains or must_contain there. Use a format-aware reader in verify_result after creation.
- Checking a generated file is not a project test suite. For a tool installation and conversion,
  use file checks and independent inspection, never kind=tests unless the user asks for tests.
- A folder restriction is a scope constraint. Do not require window_present for a directory.
- Do not assume the workspace uses Git. Never require git status or git diff unless requested.
- For input integrity never invent hash commands or hashes. Record the constraint in plain text
  until you have read the original file. Then use file_sha256 with the original digest.
- Only require command if the user requested a particular command. Never invent shell snippets.
- Use relative paths for files; they are resolved inside the workspace. Do not include any
  parent of the workspace, or repeat its name. Preserve exact absolute paths supplied by the user.
- Name a constraint only when the user stated one.
- Do not add requirements the user did not ask for. Do not omit a stated requirement.
- If the assignment has many parts, add subtasks; do not drop a part.
- Reply with the `declare_goal_contract` tool call only.
"""


def _text(value, limit: int = 400) -> str:
    return " ".join(str(value or "").split())[:limit]


def _items(value) -> list[dict]:
    """Accept the old string form and the structured form without losing anything."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    result: list[dict] = []
    for item in value:
        if isinstance(item, str):
            text = _text(item, 500)
            if text:
                result.append({"text": text})
        elif isinstance(item, dict):
            result.append(dict(item))
    return result


def _strings(value, limit: int = 500) -> list[str]:
    result: list[str] = []
    for item in _items(value):
        text = _text(item.get("text") or item.get("title") or item.get("description"), limit)
        if text and text not in result:
            result.append(text)
    return result


def _assign_ids(entries: list[dict], prefix: str) -> list[dict]:
    seen: set[str] = set()
    result: list[dict] = []
    for index, entry in enumerate(entries):
        token = re.sub(r"[^A-Za-z0-9_.-]+", "", str(entry.get("id") or ""))
        if not token or token in seen:
            token = f"{prefix}{index + 1}"
        while token in seen:
            token = f"{prefix}{index + 1}_{len(seen)}"
        seen.add(token)
        result.append({**entry, "id": token})
    return result


def _check(value) -> dict | None:
    """A check the controller can actually evaluate, or None.

    A model may invent a check kind (`no-test-edit`, `rc`, a raw sha256 field) that no verifier
    implements. Keeping it would block completion forever with a gap the model cannot resolve;
    dropping it silently would lose the user's requirement. It is therefore normalised here and a
    check the controller cannot evaluate becomes a *missing* check, which the intervention names
    and tells the model how to express.

    The two schemas must agree: `verify_result` names the text of a `file_contains` check
    `expected`/`contains` while the contract stores it as `text`, and a real model writes
    `verification:` instead of `check:`. Every spelling is accepted here and rewritten to one
    canonical shape, so a correct intention is never turned into CHECK_INVALID or a silent gap.
    """
    if not isinstance(value, dict):
        return None
    kind = str(value.get("kind") or "").strip().lower()
    allowed = {
        "file_exists": (),
        "file_contains": (),
        "file_sha256": (),
        "browser_value": (),
        "tests_passed": (),
        "tests_unchanged": (),
        "answer_contains": (),
        # The verifier's own kinds, evaluated from its recorded evidence (one vocabulary for both
        # schemas; CHECK_INVALID in a live run came from them disagreeing).
        "command": (),
        "http_ok": (),
        "port_open": (),
        "process_alive": (),
        "db_row": (),
        "window_present": (),
    }
    if kind not in allowed:
        return None
    normalised = {**value, "kind": kind}
    path = str(value.get("path") or value.get("target") or "").strip()
    text = str(
        value.get("text") or value.get("contains") or value.get("expected") or ""
    ).strip()
    target = str(value.get("target") or "").strip()
    if kind in {"file_exists", "file_contains", "file_sha256"}:
        if not path:
            return None
        normalised["path"] = path
        if kind == "file_contains":
            if not text:
                return None
            normalised["text"] = text
        if kind == "file_sha256":
            digest = str(
                value.get("sha256") or value.get("expected") or value.get("digest") or ""
            ).strip().lower()
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                return None
            normalised["sha256"] = digest
        return normalised
    if kind == "answer_contains":
        if not text:
            return None
        normalised["text"] = text
        return normalised
    if kind == "browser_value":
        if not target or not str(value.get("value") or "").strip():
            return None
        normalised["target"] = target
        normalised["value"] = str(value.get("value") or "").strip()
        return normalised
    if kind in {"command", "http_ok", "port_open", "process_alive", "db_row", "window_present"}:
        if not (target or (kind == "command" and value.get("argv"))):
            return None
        if target:
            normalised["target"] = target
        return normalised
    return normalised


def check_of(item: dict) -> dict | None:
    """The check an entry declares, under either spelling the product uses."""
    return _check(item.get("check") or item.get("verification"))


def _safe_relative(path: str, root: str) -> str:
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
    entry: dict = {
        "id": str(item.get("id") or ""),
        "kind": kind,
        "description": _text(item.get("description"), 300),
        "subtask_id": _text(item.get("subtask_id"), 64),
        "source": _text(item.get("source"), 16) or "model",
    }
    if kind in {"file", "directory"}:
        raw_path = str(item.get("path") or item.get("target") or "")
        path = _safe_relative(raw_path, root)
        if not path:
            # Keep it as an explicitly unresolved deliverable rather than dropping the user's
            # requirement. The controller can then ask for a scope instead of pretending it is done.
            entry["path"] = _text(raw_path, 500)
            entry["unscoped"] = True
            return entry
        entry["path"] = path
        entry["min_bytes"] = max(0, min(int(item.get("min_bytes") or 0), 100_000_000))
        entry["must_contain"] = _strings(item.get("must_contain"))
    elif kind in {"browser_fill", "browser_click"}:
        target = _text(item.get("target"), 160)
        if not target:
            return None
        entry["target"] = target
        if kind == "browser_fill":
            entry["value"] = _text(item.get("value"), 500)
    elif kind == "answer":
        entry["must_mention"] = _strings(item.get("must_mention"))
        if not entry["must_mention"]:
            return None
    elif kind == "browser_result":
        # The user's “report the confirmation you see” is a value the observed page must contain.
        entry["must_mention"] = _strings(item.get("must_mention"))
    elif kind == "installation":
        entry["target"] = _text(item.get("target"), 32).lower() or "any"
    elif kind == "tests":
        entry["description"] = entry["description"] or "the project's own tests pass"
        # `tests_passed` only satisfies an explicitly requested test check.
        entry["required"] = bool(item.get("required", True))
    elif kind == "custom":
        entry["check"] = check_of(item)
    if item.get("check") or item.get("verification"):
        entry["check"] = check_of(item)
    return entry


def from_model(payload: dict, root: str, source: str = "model") -> dict | None:
    if not isinstance(payload, dict):
        return None
    goal = _text(payload.get("goal"), 800)
    raw_deliverables = [
        item
        for item in (_deliverable({**raw, "source": source}, root) for raw in (payload.get("deliverables") or []) if isinstance(raw, dict))
        if item
    ]
    if not goal and not raw_deliverables:
        return None
    prepared_constraints = [
        {
            **item,
            "text": _text(item.get("text") or item.get("description"), 500),
            "check": check_of(item),
            "source": _text(item.get("source"), 16) or source,
        }
        for item in _items(payload.get("constraints"))
        if _text(item.get("text") or item.get("description"), 500)
    ]
    prepared_outcomes = [
        {
            **item,
            "text": _text(item.get("text") or item.get("description"), 500),
            "check": check_of(item),
            "source": _text(item.get("source"), 16) or source,
        }
        for item in _items(payload.get("required_outcomes"))
        if _text(item.get("text") or item.get("description"), 500)
    ]
    prepared_verification = [
        {
            "text": _text(item.get("text") or item.get("description"), 500),
            "source": _text(item.get("source"), 16) or source,
        }
        for item in _items(payload.get("verification_requirements"))
        if _text(item.get("text") or item.get("description"), 500)
    ]
    prepared_subtasks = [
        {
            "title": _text(item.get("title") or item.get("text"), 300),
            "parent_id": _text(item.get("parent_id"), 64),
            "status": _text(item.get("status") or "pending", 24),
        }
        for item in _items(payload.get("subtasks"))
        if _text(item.get("title") or item.get("text"), 300)
    ]
    # Every list is bounded by the same physical entry limit, and anything that does not fit is
    # recorded as unresolved work `unmet()` reports — never silently dropped from storage.
    overflow = sum(
        max(0, len(prepared) - MAX_ENTRIES)
        for prepared in (
            raw_deliverables,
            prepared_constraints,
            prepared_outcomes,
            prepared_verification,
            prepared_subtasks,
        )
    )
    deliverables = _assign_ids(raw_deliverables[:MAX_ENTRIES], "d")
    constraints = _assign_ids(prepared_constraints[:MAX_ENTRIES], "c")
    outcomes = _assign_ids(prepared_outcomes[:MAX_ENTRIES], "o")
    verification = _assign_ids(prepared_verification[:MAX_ENTRIES], "v")
    subtasks = _assign_ids(prepared_subtasks[:MAX_ENTRIES], "s")
    unresolved = [f"contract_overflow:{overflow}"] if overflow else []
    return {
        "version": VERSION,
        "source": source,
        "goal": goal,
        "constraints": constraints,
        "deliverables": deliverables,
        "required_outcomes": outcomes,
        "verification_requirements": verification,
        "subtasks": subtasks,
        "observations": [],
        "unresolved_obligations": unresolved,
        "recovery_state": {},
    }


def from_browser_goal(goal: dict | None, root: str) -> list[dict]:
    del root
    if not goal:
        return []
    result: list[dict] = []
    for field in goal.get("fields") or []:
        target = _text(field.get("name"), 160)
        if target:
            result.append(
                {
                    "kind": "browser_fill",
                    "target": target,
                    "value": _text(field.get("value"), 500),
                    "description": f"fill {target}",
                    "source": "user",
                }
            )
    if goal.get("submit"):
        result.append({"kind": "browser_submit", "description": "submit the form", "source": "user"})
    if goal.get("clicks"):
        for index in range(int(goal["clicks"])):
            result.append(
                {
                    "kind": "browser_click",
                    "target": f"requested control {index + 1}",
                    "description": "click",
                    "source": "user",
                }
            )
    return _assign_ids(result, "d")


def test_baseline(root: str, limit: int = 10000) -> dict[str, str]:
    """Digests of the test files a task promises not to modify.

    Recorded once, at contract time, so "the tests were not changed" is a fact the controller can
    check instead of a sentence the model can assert.
    """
    import hashlib
    from pathlib import Path

    base = Path(os.path.normpath(root)) if root else None
    if base is None or not base.is_dir():
        return {}
    seen: dict[str, str] = {}
    excluded = {".git", ".venv", "venv", "node_modules", "target", "dist", "__pycache__"}
    errors: list[OSError] = []
    for parent, dirs, names in os.walk(base, onerror=errors.append):
        here = Path(parent)
        dirs[:] = [
            sub for sub in dirs
            if sub not in excluded and not (here / sub).is_symlink() and not (here / sub).is_junction()
        ]
        for name in names:
            path = here / name
            rel = path.relative_to(base)
            in_tests = any(part.casefold() in {"tests", "test", "__tests__"} for part in rel.parts[:-1])
            if not (
                (in_tests and path.suffix.lower() in {".py", ".ts", ".tsx", ".js", ".jsx", ".rs", ".java"})
                or re.search(r"(?i)(^test_.*[.]py$|_test[.](py|go)$|[.](test|spec)[.][cm]?[jt]sx?$)", name)
            ):
                continue
            if len(seen) >= limit or path.is_symlink():
                return {}  # An incomplete baseline cannot substantiate tests_unchanged.
            try:
                with path.open("rb") as stream:
                    seen[rel.as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
            except OSError:
                return {}
    return {} if errors else seen


def seed(prompt: str, root: str) -> dict:
    from .browser_goal import goal_from_prompt

    browser = goal_from_prompt(prompt)
    constraints: list[dict] = []
    # The user's own prohibition, captured deterministically. Its check compares the test files to
    # the digests recorded when the task starts, so "tests unchanged" is proven by content.
    if re.search(
        r"(?i)(не\s+(?:меняй|менять|трогай|изменяй|редактир\w*)\s+тест|"
        r"не\s+(?:меняй|изменяй|трогай)\s+(?:исходные\s+)?данные\s+и\s+тест|"
        r"тесты\s+(?:менять\s+)?нельзя|остав\w*\s+тест\w*\s+без\s+изменений|"
        r"tests?\s+(?:must|should|may)\s+not\s+(?:be\s+)?(?:chang|modif|edit|touch)\w*"
        r"|do\s+not\s+(?:change|modify|touch|edit)\s+(?:the\s+)?tests?\b)",
        prompt or "",
    ):
        constraints.append(
            {
                "text": "the project's tests must not be modified",
                "check": {"kind": "tests_unchanged"},
                "source": "user",
            }
        )
    if root and re.search(
        r"(?i)не\s+(?:меняй|изменяй|трогай)\s+(?:исходные\s+)?данные\b|"
        r"исходник\s+(?:не\s+(?:меняй|изменяй|трогай)|без изменений)", prompt or ""
    ):
        import hashlib

        # Capture explicitly named input data before planning. git status cannot
        # establish file integrity in an ordinary folder or for an untracked file.
        names = re.findall(r"(?i)\bиз\s+([\w.-]+\.(?:csv|tsv|jsonl?|xlsx|py))\b", prompt or "")
        for name in sorted(set(names)):
            path = _resolve(name, root)
            if not path or path.is_symlink() or not path.is_file():
                continue
            try:
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
            except OSError:
                continue
            constraints.append({
                "text": f"preserve the input file {name}",
                "check": {"kind": "file_sha256", "path": name, "sha256": digest},
                "source": "user",
            })
    from .grounding import project_install
    from .intent import requests_winget_install

    deliverables = from_browser_goal(browser, root)
    if (project_install(prompt) and re.search(r"(?i)\.venv\b|только в эту папку", prompt)
            and not re.search(r"(?i)не\s+установ|do not install|don't install", prompt)):
        deliverables.append({"kind": "installation", "target": "project", "source": "user"})
    if requests_winget_install(prompt):
        deliverables.append({"kind": "installation", "target": "system", "source": "user"})
    return {
        "version": VERSION,
        "source": "deterministic",
        "goal": _text(prompt, 800),
        # The full original assignment is kept verbatim next to the short goal sentence so a
        # revision can never lose the user's actual words, however long the request is.
        "original_request": str(prompt or ""),
        "constraints": _assign_ids(constraints, "c"),
        "deliverables": _assign_ids(deliverables, "d"),
        "required_outcomes": [],
        "verification_requirements": [],
        "subtasks": [],
        "observations": [],
        "unresolved_obligations": [],
        "recovery_state": {},
    }


def _deliverable_key(item: dict) -> tuple:
    return (
        str(item.get("kind") or ""),
        str(item.get("path") or ""),
        str(item.get("target") or ""),
        str(item.get("value") or ""),
        tuple(item.get("must_contain") or []),
        tuple(item.get("must_mention") or []),
    )


def _merge_list(base: list[dict], extra: list[dict], key) -> list[dict]:
    seen = {key(item) for item in base}
    merged = list(base)
    for item in extra:
        token = key(item)
        if token not in seen:
            seen.add(token)
            merged.append(item)
            continue
        # The same requirement declared twice keeps the stronger provenance: a model restatement
        # may never downgrade a user requirement to a working hypothesis.
        for existing in merged:
            if key(existing) == token and existing.get("source") == "user":
                item = {**item, "source": "user"}
                merged[merged.index(existing)] = {**existing, **item, "source": "user"}
                break
    return merged


def merge(*contracts: dict | None) -> dict:
    """Combine contracts without dropping an obligation. Stable ids are preserved."""
    valid = [item for item in contracts if isinstance(item, dict)]
    if not valid:
        return seed("", "")
    base = {**valid[0]}
    for key in (
        "deliverables",
        "constraints",
        "required_outcomes",
        "verification_requirements",
        "subtasks",
        "unresolved_obligations",
    ):
        base[key] = list(base.get(key) or [])
    for extra in valid[1:]:
        if extra.get("source") == "model":
            base["source"] = "model"
            base["goal"] = extra.get("goal") or base.get("goal") or ""
        base["deliverables"] = _merge_list(base["deliverables"], extra.get("deliverables") or [], _deliverable_key)
        base["constraints"] = _merge_list(
            base["constraints"], extra.get("constraints") or [], lambda item: str(item.get("text") or "")
        )
        base["required_outcomes"] = _merge_list(
            base["required_outcomes"], extra.get("required_outcomes") or [], lambda item: str(item.get("text") or "")
        )
        base["verification_requirements"] = _merge_list(
            base["verification_requirements"],
            extra.get("verification_requirements") or [],
            lambda item: str(item.get("text") or ""),
        )
        base["subtasks"] = _merge_list(
            base["subtasks"], extra.get("subtasks") or [], lambda item: str(item.get("title") or "")
        )
        base["unresolved_obligations"] = list(
            dict.fromkeys([*base["unresolved_obligations"], *(extra.get("unresolved_obligations") or [])])
        )
    base["version"] = VERSION
    if re.search(r"(?i)\b(?:без (?:пере)?установки|не (?:пере)?устанавливай|without reinstalling)\b",
                 base.get("original_request") or ""):
        base["deliverables"] = [
            item for item in base["deliverables"]
            if item.get("kind") != "installation" or item.get("source") != "model"
        ]
    base["deliverables"] = _assign_ids(base["deliverables"], "d")
    base["constraints"] = _assign_ids(base["constraints"], "c")
    base["required_outcomes"] = _assign_ids(base["required_outcomes"], "o")
    base["verification_requirements"] = _assign_ids(base["verification_requirements"], "v")
    base["subtasks"] = _assign_ids(base["subtasks"], "s")
    base.setdefault("observations", [])
    base.setdefault("recovery_state", {})
    return base


def _describe(item: dict) -> str:
    kind = item.get("kind")
    if kind in {"file", "directory"}:
        return f"{kind}: {item.get('path')} {item.get('description') or ''}".rstrip()
    if kind == "browser_fill":
        return f"browser_fill: {item.get('target')} = {item.get('value')}"
    if kind in {"browser_click", "browser_submit"}:
        return f"{kind}: {item.get('description') or item.get('target') or ''}".rstrip()
    if kind == "answer":
        return "answer must mention: " + ", ".join(item.get("must_mention") or [])
    return f"{kind}: {item.get('description') or ''}".rstrip()


def render(contract: dict, limit: int = 24, unmet: list[str] | None = None) -> str:
    """The compact state the model sees: unresolved obligations first, never silently dropped."""
    if not contract:
        return ""
    gaps = set(unmet or [])
    lines = ["GOAL CONTRACT (authoritative; the controller checks these, not your prose):"]
    if contract.get("goal"):
        lines.append("goal: " + _text(contract["goal"], 800))
    for key in ("constraints", "required_outcomes", "verification_requirements"):
        values = contract.get(key) or []
        if values:
            rendered = []
            for item in values[:12]:
                token = str(item.get("text") or item)
                status = "unverified" if str(item.get("id") or "") and any(
                    gap.endswith(str(item.get("id"))) for gap in gaps
                ) else "required"
                rendered.append(f"{token} [{status}]")
            suffix = f" … and {len(values) - 12} more (stored/checked)" if len(values) > 12 else ""
            lines.append(f"{key}: " + "; ".join(rendered) + suffix)
    deliverables = contract.get("deliverables") or []
    if deliverables:
        # Unmet items are never the ones cut off by the prompt budget.
        ordered = sorted(
            deliverables,
            key=lambda item: 0
            if any(str(item.get("id") or "") in gap for gap in gaps)
            else 1,
        )
        lines.append("deliverables:")
        for item in ordered[:limit]:
            lines.append(f"- [{item.get('id') or '?'}] {_describe(item)}")
        if len(ordered) > limit:
            lines.append(f"- … and {len(ordered) - limit} more stored and checked")
    unresolved = contract.get("unresolved_obligations") or []
    if unresolved:
        lines.append("unresolved: " + ", ".join(str(item) for item in unresolved[:12]))
    return "\n".join(lines)


def _inside(candidate: Path, roots: list[str]) -> bool:
    for root in roots:
        if not root:
            continue
        try:
            candidate.resolve().relative_to(Path(root).resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def _resolve(path: str, root: str, roots: list[str] | None = None) -> Path | None:
    value = str(path or "").strip()
    if not value:
        return None
    scope = [item for item in [root, *(roots or [])] if item]
    absolute = Path(os.path.normpath(value))
    if absolute.is_absolute():
        return absolute if not scope or _inside(absolute, scope) else None
    for base in scope:
        candidate = Path(os.path.normpath(os.path.join(base, value)))
        if _inside(candidate, [base]):
            return candidate
    return None


def _file_gap(item: dict, roots: list[str]) -> str | None:
    path = _resolve(item.get("path") or "", "", roots)
    if path is None:
        return f"contract_file_scope_unknown:{item.get('id') or item.get('path')}:{item.get('path')}"
    if not path.is_file():
        return f"contract_file_missing:{item.get('id') or ''}:{item.get('path')}".replace("::", ":")
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return f"contract_file_unreadable:{item.get('id') or ''}:{item.get('path')}".replace("::", ":")
    if item.get("min_bytes") and path.stat().st_size < int(item["min_bytes"]):
        return f"contract_file_too_small:{item.get('id') or ''}:{item.get('path')}".replace("::", ":")
    absent = [needle for needle in item.get("must_contain") or [] if needle not in content]
    if absent:
        return f"contract_file_content:{item.get('id') or ''}:{item.get('path')}:{','.join(absent[:3])}".replace(
            "::", ":"
        )
    return None


def _browser_matches(value: str, target: str) -> bool:
    from .browser_goal import _selector_matches

    return _selector_matches(str(value or ""), str(target or ""))


def _live_value(facts: dict, target: str) -> tuple[str, str]:
    """The value in the control that matches `target`, and the selector that held it."""
    from .browser_goal import _selector_matches

    for entry in reversed((facts or {}).get("verified") or []):
        if not isinstance(entry, dict) or entry.get("kind") != "BROWSER_STATE":
            continue
        for element in entry.get("elements") or []:
            selector = str(element.get("selector") or "")
            label = " ".join(
                str(element.get(key) or "") for key in ("name", "id", "text")
            )
            if _selector_matches(selector, target) or any(
                word and word.casefold() in label.casefold()
                for word in re.findall(r"[A-Za-z]{3,}", str(target))
            ):
                return str(element.get("value") or ""), selector
    return "", ""


def _browser_fill_gap(item: dict, facts: dict) -> str | None:
    target = str(item.get("target") or "")
    expected = str(item.get("value") or "").strip()
    live, selector = _live_value(facts, target)
    if selector:
        return (
            None
            if live.strip() == expected
            else f"contract_browser_fill:{item.get('id') or ''}:{target}".replace("::", ":")
        )
    # No live state for this control: a typed action is not proof of the current value.
    return f"contract_browser_fill:{item.get('id') or ''}:{target}".replace("::", ":")


def _browser_click_gap(item: dict, facts: dict) -> str | None:
    from .browser_goal import status as browser_status

    target = str(item.get("target") or "")
    clicks = browser_status(facts or {})["click_actions"]
    if not clicks:
        return f"contract_browser_click:{item.get('id') or ''}:{target}".replace("::", ":")
    if target.startswith("requested control"):
        return None
    for action in clicks:
        if _browser_matches(str(action.get("selector") or ""), target) or _browser_matches(
            str(action.get("label") or ""), target
        ):
            return None
    return f"contract_browser_click:{item.get('id') or ''}:{target}".replace("::", ":")


def _tor_result_read(item: dict, facts: dict, request: str) -> bool:
    """A Tor Browser result is a fetched link from a search, not a form submission."""
    if (item.get("source") != "model" or item.get("must_mention")
            or not re.search(r"(?i)\b(?:tor|тор)\b", request)
            or not re.search(r"(?i)\b(?:только чтение|read[ -]only)\b", request)
            or not re.search(r"(?i)найди|поиск|find|search", request)
            or re.search(r"(?i)https?://|\b(?:отправ|введ|заполн|нажм|сохран|подтверд|форм|"
                         r"зарегистр|оплат|измен|submit|send|fill|click|save|upload|post|form|"
                         r"register|confirm|pay|enter|type|edit)", request)):
        return False
    search = None
    for entry in (facts or {}).get("verified") or []:
        if (entry.get("kind") != "RESEARCH_SOURCE" or entry.get("tool") != "tor_browser"
                or entry.get("confidence") != "verified" or not entry.get("page_read")
                or not entry.get("source_tool_run_id") or not entry.get("url")):
            continue
        if entry.get("operation") == "search":
            search = entry
        if (search and entry.get("operation") == "click"
                and entry["source_tool_run_id"] != search["source_tool_run_id"]
                and entry["url"].split("?")[0] != search["url"].split("?")[0]):
            return True
    return False


def _browser_result_gap(item: dict, facts: dict, request: str = "") -> str | None:
    from .browser_goal import status as browser_status

    verified = (facts or {}).get("verified") or []
    pages = [entry for entry in verified if isinstance(entry, dict) and entry.get("kind") == "BROWSER_PAGE"]
    states = [entry for entry in verified if isinstance(entry, dict) and entry.get("kind") == "BROWSER_STATE"]
    submit = browser_status(facts or {})["submit_actions"]
    if not submit and _tor_result_read(item, facts, request):
        return None
    if not pages and not states:
        return f"contract_browser_result:{item.get('id') or ''}"
    # A model can choose browser_result even for an explicitly read-only request.
    # Limit the exception to one exact target and a recorded browser observation.
    urls = re.findall(r"https?://[^\s<>\"']+", request)
    intent = re.sub(r"https?://\S+", "", request).casefold()
    if (
        item.get("source") == "model"
        and len(urls) == 1
        and re.search(r"\b(?:только чтение|read[ -]only)\b", intent)
        and not re.search(
            r"\b(?:отправ|введ|заполн|нажм|сохран|подтверд|форм|зарегистр|оплат|измен|"
            r"submit|send|fill|click|save|upload|post|form|register|confirm|pay|enter|type|edit)", intent
        )
    ):
        if submit:
            return f"contract_browser_result:{item.get('id') or ''}:unexpected_submit"
        target = urls[0].rstrip(".,;)")
        observations = [
            entry for entry in pages
            if entry.get("url") == target and entry.get("verified") is True
            and entry.get("source_tool_run_id") and str(entry.get("excerpt") or "").strip()
        ]
        if not observations:
            return f"contract_browser_result:{item.get('id') or ''}:unobserved"
        blob = " ".join(str(e.get("title") or "") + " " + str(e["excerpt"]) for e in observations).casefold()
        if any(str(value).casefold() not in blob for value in item.get("must_mention") or []):
            return f"contract_browser_result:{item.get('id') or ''}:missing_content"
        return None
    if not submit:
        return f"contract_browser_result:{item.get('id') or ''}:not_submitted"
    at = max(str(action.get("timestamp") or "") for action in submit)
    after_pages = [entry for entry in pages if str(entry.get("timestamp") or "") >= at]
    after_states = [entry for entry in states if str(entry.get("timestamp") or "") >= at]
    if not after_pages and not after_states:
        return f"contract_browser_result:{item.get('id') or ''}:unobserved"
    expected = [str(value) for value in item.get("must_mention") or [] if str(value).strip()]
    if expected:
        blob = " ".join(
            str(entry.get("excerpt") or "")
            + " "
            + " ".join(str(element.get("text") or "") + " " + str(element.get("value") or "") for element in entry.get("elements") or [])
            for entry in [*after_pages, *after_states]
        ).casefold()
        absent = [value for value in expected if value.casefold() not in blob]
        if absent:
            return f"contract_browser_result:{item.get('id') or ''}:missing:{','.join(absent[:3])}"
    return None


def _check_gap(check: dict, facts: dict, roots: list[str], verification: dict | None) -> str | None:
    kind = str(check.get("kind") or "").lower()
    if kind == "file_exists":
        item = {"path": check.get("path"), "id": check.get("id")}
        return _file_gap(item, roots)
    if kind == "file_contains":
        item = {
            "path": check.get("path"),
            "id": check.get("id"),
            "must_contain": [str(check.get("text") or "")],
        }
        return _file_gap(item, roots)
    if kind == "file_sha256":
        # Proven integrity of a file the task must leave untouched (for example the test suite).
        import hashlib

        path = _resolve(str(check.get("path") or ""), "", roots)
        label = check.get("id") or check.get("path")
        if path is None:
            return f"contract_file_sha256:{label}:{check.get('path')}"
        if not path.is_file():
            return f"contract_file_sha256:{label}:{check.get('path')}"
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            return f"contract_file_sha256:{label}:{check.get('path')}"
        expected = str(check.get("sha256") or check.get("expected") or "").strip().lower()
        return None if digest == expected else f"contract_file_sha256:{label}:{check.get('path')}"
    if kind == "browser_value":
        return _browser_fill_gap(
            {"target": check.get("target"), "value": check.get("value"), "id": check.get("id")},
            facts,
        )
    if kind == "tests_passed":
        return None if (verification or {}).get("tests") == "passed" else "contract_tests_not_verified"
    if kind == "tests_unchanged":
        # The user's "do not touch the tests" proven by content, not by the model's word.
        baseline = (facts or {}).get("baseline_test_hashes")
        if not isinstance(baseline, dict) or not baseline:
            return "contract_tests_baseline_missing"
        import hashlib

        changed = []
        for path, digest in baseline.items():
            candidate = _resolve(str(path), "", roots)
            if candidate is None or not candidate.is_file():
                changed.append(str(path))
                continue
            try:
                actual = hashlib.sha256(candidate.read_bytes()).hexdigest()
            except OSError:
                changed.append(str(path))
                continue
            if actual != str(digest):
                changed.append(str(path))
        return "contract_tests_changed:" + ",".join(changed[:3]) if changed else None
    if kind == "answer_contains":
        # Checked after the answer exists; at conclusion time it is not yet observable.
        return None
    if kind in EVIDENCE_CHECK_KINDS:
        # The same kinds `verify_result` already runs. The controller reuses the recorded evidence
        # instead of asking the model to prove the same fact again, and the two schemas finally
        # agree on one vocabulary.
        return _evidence_gap(check, verification)
    return f"contract_check_unverified:{check.get('id') or kind or 'unknown'}"


EVIDENCE_CHECK_KINDS = frozenset(
    {"command", "http_ok", "port_open", "process_alive", "db_row", "window_present"}
)


def _evidence_gap(check: dict, verification: dict | None) -> str | None:
    kind = str(check.get("kind") or "").lower()
    target = str(check.get("target") or "")
    label = check.get("id") or target or kind
    evidence = [
        item
        for item in (verification or {}).get("evidence") or []
        if isinstance(item, dict) and str(item.get("kind") or "").lower() == kind
    ]
    matching = [
        item
        for item in evidence
        if not target or str(item.get("target") or "") == target
        or (
            kind == "command" and not item.get("target")
            and isinstance((item.get("detail") or {}).get("argv"), list)
            and subprocess.list2cmdline([str(x) for x in item["detail"]["argv"]]) == target
        )
    ]
    if not matching:
        return f"contract_evidence_missing:{label}:{kind}"
    if matching[-1].get("ok") is not True:
        return f"contract_evidence_failed:{label}:{kind}"
    expected = str(check.get("text") or "").strip()
    if expected:
        blob = " ".join(
            str(item.get("observed") or "") + " " + str(item.get("detail") or "")
            for item in matching[-1:]
        )
        if expected not in blob:
            return f"contract_evidence_value:{label}:{kind}"
    return None


def _project_setup_proven(item: dict, contract: dict, facts: dict, scope: list[str]) -> bool:
    # install_dependency creates the environment itself. Only a model's inferred setup
    # step may be fulfilled that way. An explicit command remains an exact requirement.
    check = item.get("check") or {}
    if item.get("source") != "model" or check.get("kind") != "command" or check.get("text"):
        return False
    if not re.fullmatch(r"(?:py|python3?)\s+-m\s+venv\s+\.venv", check.get("target") or ""):
        return False
    request = contract.get("original_request") or ""
    if not scope or not request or re.search(r"(?i)-m\s+venv\b", request):
        return False
    for fact in facts.get("verified") or []:
        if (fact.get("kind") != "PROJECT_DEPENDENCY" or fact.get("confidence") != "verified"
                or fact.get("manager") != "pip" or not fact.get("version") or not fact.get("package")):
            continue
        interpreter = Path(str(fact.get("location") or ""))
        if interpreter.parent.parent.name == ".venv" and _inside(interpreter, scope[:1]):
            if interpreter.is_file() and (interpreter.parent.parent / "pyvenv.cfg").is_file():
                return True
    return False


def _page_evidence(contract: dict, facts: dict, verification: dict) -> bool:
    requirements = contract.get("verification_requirements") or []
    if any(i.get("source") != "model" for i in requirements):
        return False
    if any(
        i.get("kind") != "answer"
        and not (i.get("kind") == "browser_result"
                 and _tor_result_read(i, facts, contract.get("original_request") or ""))
        for i in contract.get("deliverables") or []
    ):
        return False
    read = {
        (item.get("source_tool_run_id"), item.get("url"))
        for item in facts.get("verified") or []
        if item.get("kind") == "RESEARCH_SOURCE" and item.get("page_read")
        and item.get("source_tool_run_id") and item.get("url")
    }
    return any(
        isinstance(item, dict) and (item.get("source_tool_run_id"), item.get("url")) in read
        for item in (verification.get("report") or {}).get("sources") or []
    )


def unmet(
    contract: dict,
    root: str,
    facts: dict,
    *,
    verification: dict | None = None,
    final_text: str | None = None,
    roots: list[str] | None = None,
) -> list[str]:
    """Everything the contract still requires, named individually."""
    if not isinstance(contract, dict):
        return []
    scope = [item for item in [root, *(roots or [])] if item]
    missing: list[str] = []
    for item in contract.get("deliverables") or []:
        kind = item.get("kind")
        if kind == "file":
            gap = _file_gap(item, scope)
            if gap:
                missing.append(gap)
        elif kind == "directory":
            path = _resolve(item.get("path") or "", "", scope)
            if path is None:
                missing.append(f"contract_directory_scope_unknown:{item.get('id') or item.get('path')}")
            elif not path.is_dir():
                missing.append(f"contract_directory_missing:{item.get('id') or item.get('path')}")
        elif kind == "browser_fill":
            gap = _browser_fill_gap(item, facts)
            if gap:
                missing.append(gap)
        elif kind == "browser_click":
            gap = _browser_click_gap(item, facts)
            if gap:
                missing.append(gap)
        elif kind == "browser_submit":
            from .browser_goal import status as browser_status

            if not browser_status(facts or {})["submitted"]:
                missing.append(f"contract_browser_submit:{item.get('id') or ''}".rstrip(":"))
        elif kind == "browser_result":
            gap = _browser_result_gap(item, facts, str(contract.get("original_request") or ""))
            if gap:
                missing.append(gap)
        elif kind == "answer" and final_text is not None:
            absent = [
                needle
                for needle in item.get("must_mention") or []
                if str(needle).casefold() not in str(final_text).casefold()
            ]
            if absent:
                missing.append("contract_answer:" + ",".join(absent[:3]))
        elif kind == "installation":
            target = item.get("target") or "any"
            accepted = {
                "system": {"SOFTWARE_INSTALLED"},
                "user": {"SOFTWARE_INSTALLED"},
                "project": {"PROJECT_DEPENDENCY"},
                "any": {"SOFTWARE_INSTALLED", "PROJECT_DEPENDENCY"},
            }.get(target, set())
            if not any(
                fact.get("kind") in accepted and fact.get("confidence") == "verified"
                and (target != "user" or fact.get("scope") == "user")
                and fact.get("version") and (fact.get("package_id") or fact.get("package"))
                for fact in (facts or {}).get("verified", []) if isinstance(fact, dict)
            ):
                missing.append(f"contract_installation_missing:{target}")
            if item.get("check"):
                gap = _check_gap(item["check"], facts, scope, verification)
                if gap:
                    missing.append(gap)
        elif kind == "tests":
            state = (verification or {}).get("tests")
            if item.get("required", True) and state != "passed":
                missing.append("contract_tests_not_verified")
        elif kind == "custom":
            check = item.get("check")
            if not check:
                if str(item.get("source") or "model") == "model":
                    # The model's own working requirement without a check. It stays in the contract
                    # as a note; it does not block a result the user asked for and the controller
                    # can already prove. Only a *user* requirement may do that.
                    continue
                label = str(item.get("description") or "")[:80]
                missing.append(
                    f"contract_custom_unverified:{item.get('id') or ''}" + (f":{label}" if label else "")
                )
            else:
                gap = _check_gap(check, facts, scope, verification)
                if gap:
                    missing.append(f"{gap}:{item.get('id') or ''}".rstrip(":"))
    for item in contract.get("constraints") or []:
        check = item.get("check")
        if check:
            gap = _check_gap({**check, "id": item.get("id")}, facts, scope, verification)
            if gap and not _project_setup_proven(item, contract, facts, scope):
                missing.append(gap)
        elif str(item.get("source") or "model") != "model":
            # A *user* constraint without a check used to be skipped entirely, so "do not touch the
            # tests" silently stopped constraining anything. A model note is allowed to stay
            # unverified; the user's own prohibition is not.
            label = str(item.get("text") or "")[:80]
            missing.append(
                f"contract_constraint_unverified:{item.get('id') or ''}" + (f":{label}" if label else "")
            )
    for item in contract.get("required_outcomes") or []:
        check = item.get("check")
        if not check:
            if str(item.get("source") or "model") == "model":
                continue
            # The user's requirement stays explicit and unverified; it is never silently dropped.
            label = str(item.get("text") or "")[:80]
            missing.append(
                f"contract_outcome_unverified:{item.get('id') or ''}" + (f":{label}" if label else "")
            )
        else:
            gap = _check_gap({**check, "id": item.get("id")}, facts, scope, verification)
            if gap and not _project_setup_proven(item, contract, facts, scope):
                missing.append(gap)
    # Declared verification requirements are not decoration: the task must have produced at least
    # one independent piece of evidence before it may claim them.
    requirements = contract.get("verification_requirements") or []
    if requirements:
        evidence = [
            item for item in (verification or {}).get("evidence") or [] if isinstance(item, dict)
        ]
        observed = bool((verification or {}).get("evidence_ok")) or bool(evidence)
        if not observed and not _page_evidence(contract, facts, verification or {}):
            missing.append(f"contract_verification_missing:{len(requirements)}")
    # Anything the contract could not even record (a physical entry bound) is real unfinished work,
    # never a silent truncation.
    for item in contract.get("unresolved_obligations") or []:
        text = str(item)
        if text.startswith("contract_overflow") and text not in missing:
            missing.append(text)
    return missing


def has_enforced(contract: dict) -> bool:
    """Does the contract contain anything the controller can actually observe?"""
    if not isinstance(contract, dict):
        return False
    return bool(
        contract.get("deliverables")
        or any(item.get("check") for item in contract.get("required_outcomes") or [])
        or any(item.get("check") for item in contract.get("constraints") or [])
    )


def answer_gaps(contract: dict, text: str) -> list[str]:
    value = str(text or "").casefold()
    gaps: list[str] = []
    for item in contract.get("deliverables") or []:
        if item.get("kind") != "answer":
            continue
        absent = [
            needle
            for needle in item.get("must_mention") or []
            if str(needle).casefold() not in value
        ]
        if absent:
            gaps.append(f"contract_answer:{item.get('id') or ''}:{','.join(absent[:3])}".replace("::", ":"))
    for item in contract.get("required_outcomes") or []:
        check = item.get("check") or {}
        if str(check.get("kind") or "") == "answer_contains":
            needle = str(check.get("text") or "")
            if needle and needle.casefold() not in value:
                gaps.append(f"contract_answer:{item.get('id') or ''}:{needle}".replace("::", ":"))
    return gaps


def from_tool_calls(decision: dict) -> dict | None:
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


def verified_outputs(contract: dict, root: str, facts: dict, verification: dict) -> bool:
    """Extra stop signal after full review, never a substitute for review."""
    if not root or facts.get("verification_stale") or not verification.get("evidence_ok"):
        return False
    files = [item for item in contract.get("deliverables") or [] if item.get("kind") == "file"]
    if not files:
        return False
    targets = {_resolve(item.get("path"), root) for item in files}
    if None in targets:
        return False
    checked = {
        _resolve(item.get("target"), root)
        for item in verification.get("evidence") or []
        if isinstance(item, dict) and item.get("ok") is True
        and item.get("kind") in {"file_contains", "file_sha256", "json_valid", "json_equals"}
    }
    if not targets <= checked:
        return False
    if facts.get("tests_passed") and verification.get("tests") == "passed":
        return True
    read = {
        _resolve(item.get("path"), root)
        for item in facts.get("verified") or []
        if item.get("kind") == "FILE_READ" and item.get("confidence") == "verified"
        and item.get("source_tool_run_id")
    }
    return targets <= read


def model_check_error(
    model_contract: dict, request: str, facts: dict | None = None, *, root: str = ""
) -> str:
    """Apply the same sanity checks to the initial plan and to revisions."""
    from .grounding import project_install

    conversion = project_install(request) and not re.search(
        r"(?i)\b(?:тест\w*|автотест\w*|tests?|pytest|unittest|specs?)\b", request
    )
    native = re.search(r"(?i)блокнот|notepad|окн[оеа]|редактор|desktop app", request) and not re.search(
        r"(?i)https?://|браузер|browser|веб-|сайт|web page", request
    )
    for field in ("deliverables", "constraints", "required_outcomes"):
        for item in model_contract.get(field) or []:
            check = item.get("check") or {}
            if (item.get("kind") == "browser_click"
                    and re.search(r"(?i)\b(?:tor|тор)\b", request)
                    and re.search(r"(?i)\b(?:только чтение|read[ -]only)\b", request)
                    and re.search(r"(?i)результат|search result", request)
                    and not re.search(r"(?i)кнопк|нажм|button|submit|form", request)):
                return (
                    "For a read-only Tor search use an answer with a source. The tor_browser "
                    "search and result click are recorded as research, not a browser DOM action."
                )
            if (check.get("kind") == "window_present"
                    and not re.search(r"(?i)окн[аоеу]|window\b|проводник|explorer|редактор|desktop app", request)):
                return (
                    "A folder or file scope is not a window. Preserve that restriction in text. "
                    "Use file checks only for the requested files."
                )
            if check.get("kind") == "file_sha256":
                digest = str(check.get("sha256") or check.get("expected") or "").casefold()
                observed = any(
                    value.get("kind") in {"FILE_READ", "HASH_RESULT"}
                    and value.get("source_tool_run_id") and value.get("confidence") == "verified"
                    and str(value.get("digest") or value.get("sha256") or "").casefold() == digest
                    for value in (facts or {}).get("verified") or []
                )
                # Revisions may provide a real digest of a generated result even if it
                # wasn't read_file that computed it. Verify it inside the task root.
                if (not observed and root and field == "deliverables"
                        and re.fullmatch(r"[0-9a-f]{64}", digest)):
                    observed = _check_gap(check, facts or {}, [root], None) is None
                if not digest or (digest not in request.casefold() and not observed):
                    return "Use a digest from a real read_file or hash_file result, never a guessed hash."
            path = str(check.get("path") or item.get("path") or "")
            if (Path(path).suffix.casefold() in {".xlsx", ".xls", ".png", ".jpg", ".jpeg", ".pdf", ".zip"}
                    and (check.get("kind") == "file_contains" or item.get("must_contain"))):
                return "Use a format-aware reader for binary files, not file_contains or must_contain."
            if (item.get("kind") == "installation"
                    and item.get("target") not in {"system", "user", "project", "any"}):
                return (
                    "Installation target is a scope, not a path or a package name. Use project "
                    "for a local dependency, user for a user install or system for a machine install."
                )
            if conversion and (item.get("kind") == "tests" or check.get("kind") == "tests_passed"):
                return (
                    "Verify the generated artifact with verify_result, not the project's test suite. "
                    "Use the file's reader to inspect its contents and properties."
                )
            if native and any(str(kind or "").startswith("browser_") for kind in (
                item.get("kind"), check.get("kind")
            )):
                return (
                    "Native windows have no browser DOM. Use window_act and window_inspect, "
                    "then verify the saved file with file_contains or the window with window_present."
                )
            command = str(check.get("target") or "")
            if (conversion and check.get("kind") == "command" and command and command not in request
                    and re.search(r"(?i)\s(?:-c|-command)\s|\bpip\s+(?:show|install)\b", command)
                    and not re.search(r"(?i)\b(?:команду|command|powershell|shell)\b", request)):
                return "Use a project installation check and verify the output, not a guessed command."
            if (check.get("kind") == "command"
                    and re.match(r"(?i)^\s*git(?:\.exe)?\s+(?:diff|status)\b", command)
                    and not re.search(r"(?i)\bgit\b|репозитори|коммит|commit", request)):
                return (
                    "Do not assume a Git repository. Check preserved inputs with file_sha256 "
                    "and the original digest, and use tests_unchanged for tests."
                )
            if (field == "constraints" and check.get("kind") == "command"
                    and command and command not in request
                    and re.search(r"(?i)\s(?:-c|-command)\s", command)
                    and not re.search(r"(?i)команд|command|powershell|shell|хеш|хэш|hash", request)):
                return (
                    "Do not invent shell commands for user constraints. Preserve the constraint "
                    "in text and use a file check with the observed path and digest for integrity."
                )
            if (check.get("kind") == "command" and command and command not in request
                    and re.search(r"(?i)hashlib\.sha256|Get-FileHash|sha256sum", command)
                    and not re.search(r"(?i)sha-?256|hashlib|get-filehash|хеш|хэш|hash", request)):
                return (
                    "Do not require a guessed hash command. Read the original file first, then "
                    "use file_sha256 with its actual path and original digest."
                )
    return ""


async def build(provider, prompt: str, root: str, usage: dict, plan_titles=()) -> dict:
    """Ask the product model for the contract once; fall back to the deterministic seed."""
    seeded = seed(prompt, root)
    if provider is None or not getattr(provider, "live_model", False):
        return seeded
    plan = "; ".join(str(item) for item in (plan_titles or [])[:32])
    messages = [
        {"role": "system", "content": CONTRACT_POLICY},
        {
            "role": "user",
            "content": "ASSIGNMENT\n"
            + str(prompt or "")[:8000]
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
    if model and model_check_error(model, prompt):
        # Never bind the task to a check the native tool cannot produce. Retain the
        # immutable user seed; the model can add a valid contract on its next turn.
        return seeded
    return merge(seeded, model) if model else seeded
