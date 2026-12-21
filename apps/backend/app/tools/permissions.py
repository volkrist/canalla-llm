"""Persistent, revocable permission for one tool inside one trusted workspace (1.2.7).

The brief is precise about scope: a saved choice belongs to a real user, a trusted workspace, one
action type and its significant parameters. It must never spread to another workspace, and an
irreversible (CRITICAL) action is never covered by a general rule. Two mechanisms implement that:

* ``ToolPermission`` — a durable rule the user can list, inspect and revoke;
* an ephemeral grant stored in the task's own facts — the approval of one exact payload for one
  task, so a resumed task does not ask the same question again after a reconnect, while a changed
  payload still needs a fresh decision.

Both are checks *before* the click: they only downgrade "confirmation required" to "allowed", never
weaken a policy refusal (disabled tool, outside the workspace, elevated action).
"""

from __future__ import annotations

import os
from datetime import timedelta
from urllib.parse import urlsplit

from sqlalchemy import select

from ..models import now
from .contracts import RiskLevel
from .local.paths import inside_trusted
from .models import ToolPermission

# Approval of one exact payload survives the request that asked for it. Fifteen minutes covers a
# backend restart, a Resume and a slow model; after that the same question is asked again.
EPHEMERAL_TTL = timedelta(minutes=15)
EPHEMERAL_KEY = "approved_tools"

READ_TOOLS = {
    "read_file",
    "list_directory",
    "hash_file",
    "search_files",
    "search_code",
    "read_document",
    "list_documents",
    "stat_path",
}
WRITE_TOOLS = {
    "write_file",
    "append_file",
    "create_directory",
    "patch_file",
    "copy_file",
    "move_file",
    "delete_file",
    "delete_directory",
}

# Categories the owner may allow ahead of time. One approval per category and workspace is what
# makes a long build run without a click per command. Categories that describe an irreversible
# action, a credential or a system-privilege change are deliberately absent: those always ask,
# even when the whole workspace is trusted.
AUTO_CATEGORIES = {
    "read",
    "write",
    "python",
    "command",
    "test",
    "git",
    "install",
    "browser",
    "network",
    "gui",
    "security",
    "gpu",
}
CATEGORY_LABELS = {
    "read": "чтение файлов",
    "write": "запись файлов",
    "python": "запуск Python",
    "command": "обычные команды",
    "test": "запуск тестов",
    "git": "Git-операции",
    "install": "установка зависимостей",
    "browser": "браузерные действия",
    "network": "сетевые запросы",
    "gui": "управление окнами",
    "security": "инструменты анализа безопасности",
    "gpu": "управление GPU",
}

# A category is ordinary trust, so it never covers SENSITIVE or CRITICAL actions — with one
# explicit exception the owner asked for: "installation of trusted tools" is its own category and
# must not ask for every package. Uninstalling, deleting and credential use stay per-action.
SENSITIVE_CATEGORY_TOOLS = {
    "install": frozenset({"install_software"}),
}


def category_of_name(name: str, capability: str = "", risk_level: str = "") -> str:
    """The action category a tool belongs to, as the owner sees it in the dialog.

    Derived from the name first, so a run row (which stores the name, not the definition) can be
    classified too. `capability` and `risk_level` are the fallbacks.
    """
    name = str(name or "")
    risk_text = str(getattr(risk_level, "value", risk_level) or "").upper()
    if name in READ_TOOLS:
        return "read"
    if name in WRITE_TOOLS:
        return "write"
    if name == "verify_result":
        return "test"
    if name.startswith("git_"):
        return "git"
    if name.startswith(("install_", "package_", "dependency_")):
        return "install"
    if name.startswith(("browser_",)):
        return "browser"
    if name.startswith(("web_", "tor_")):
        return "network"
    if name.startswith(("computer_", "gui_")) or name in {"screenshot", "click", "type_text"}:
        return "gui"
    if name.startswith(("security_", "scan_")):
        return "security"
    if name in {"run_python"}:
        return "python"
    if name in {"run_tests", "pytest"} or "test" in name:
        return "test"
    if name in {"run_process", "run_command", "powershell", "start_process", "kill_process"}:
        return "command"
    if name.startswith(("compute_", "gpu_")):
        return "gpu"
    capability = str(capability or "")
    if capability == "local_fs":
        return "read" if risk_text == "READ" else "write"
    if capability == "local_process":
        return "command"
    if capability == "local_git":
        return "git"
    if capability == "local_install":
        return "install"
    if capability in {"local_gui", "security_active"}:
        return "gui"
    if capability in {"browser", "agent"}:
        return "browser"
    if capability in {"search", "fetch", "tor_search", "tor_fetch", "tor_browser"}:
        return "network"
    if capability in {"local_registry", "local_service", "local_system", "local_credential"}:
        return "system"
    return "other"


def category_of(definition) -> str:
    return category_of_name(
        getattr(definition, "name", ""),
        getattr(definition, "capability", ""),
        getattr(definition, "risk_level", ""),
    )


def normalize_workspace(path: str | None) -> str:
    value = (path or "").strip()
    if not value:
        return ""
    return os.path.normcase(os.path.normpath(value))


def host_of(value) -> str:
    """The host an action targets, from a URL, a list of URLs or a bare host string."""
    if isinstance(value, (list, tuple)):
        for item in value:
            found = host_of(item)
            if found:
                return found
        return ""
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text.lstrip("/")
    try:
        return (urlsplit(text).hostname or "").lower()
    except ValueError:  # pragma: no cover - defensive
        return ""


def scope_host(payload: dict | None) -> str:
    """The significant target of an external action, as a rule stores it.

    A saved rule is not a blanket yes for a tool: "click on example.com once" must not become
    "click anywhere". The host is the parameter that matters and it is the one we can read both
    from a run's safe preview and from the arguments of a later call.
    """
    values = payload or {}
    for key in ("url", "urls", "site", "host"):
        found = host_of(values.get(key))
        if found:
            return found
    return ""


def workspace_of(context) -> str:
    """The task's own primary workspace, never a client-supplied path."""
    scope = getattr(context, "task_scope", None)
    root = getattr(scope, "primary_root", "") if scope is not None else ""
    if not root:
        facts = getattr(context, "verified_facts", None) or {}
        stored = facts.get("scope") or {}
        root = stored.get("primary_root") or ""
    return normalize_workspace(root)


def task_workspace(task) -> str:
    facts = dict(task.facts or {}) if task is not None else {}
    return normalize_workspace((facts.get("scope") or {}).get("primary_root") or "")


def active_rule(db, *, user_id: str, workspace: str, tool_name: str):
    return db.scalar(
        select(ToolPermission)
        .where(
            ToolPermission.user_id == user_id,
            ToolPermission.workspace == workspace,
            ToolPermission.tool_name == tool_name,
            ToolPermission.revoked_at.is_(None),
        )
        .order_by(ToolPermission.created_at.desc())
        .limit(1)
    )


def active_category_rule(db, *, user_id: str, workspace: str, category: str):
    return db.scalar(
        select(ToolPermission)
        .where(
            ToolPermission.user_id == user_id,
            ToolPermission.workspace == workspace,
            ToolPermission.kind == "category",
            ToolPermission.capability == category,
            ToolPermission.revoked_at.is_(None),
        )
        .order_by(ToolPermission.created_at.desc())
        .limit(1)
    )


def covering_rule(db, *, user_id: str, workspace: str, definition, payload=None):
    """The rule that already answers this call, exact tool first, then its category.

    Returning the rule rather than a boolean keeps the revalidation honest: the executor records
    *which* rule allowed the call and later re-proves the same one still exists.
    """
    if not workspace:
        return None
    rule = active_rule(db, user_id=user_id, workspace=workspace, tool_name=definition.name)
    if rule_allows(rule, definition, workspace, payload=payload):
        return rule
    category = category_of(definition)
    if category not in AUTO_CATEGORIES:
        return None
    rule = active_category_rule(db, user_id=user_id, workspace=workspace, category=category)
    if category_rule_allows(rule, definition, workspace, payload=payload):
        return rule
    return None


def remember(
    db,
    *,
    user_id: str,
    workspace: str,
    tool_name: str,
    capability: str = "",
    constraints=None,
    kind: str = "tool",
):
    """Create or refresh the rule. One row per (user, workspace, tool) — or per category."""
    if not workspace or not tool_name:
        return None
    if kind == "category":
        row = active_category_rule(db, user_id=user_id, workspace=workspace, category=capability)
    else:
        row = active_rule(db, user_id=user_id, workspace=workspace, tool_name=tool_name)
    if row is not None:
        row.constraints = dict(constraints or {})
        row.capability = capability
        row.last_used_at = now()
        db.commit()
        return row
    row = ToolPermission(
        user_id=user_id,
        workspace=workspace,
        tool_name=tool_name,
        capability=capability,
        kind=kind,
        constraints=dict(constraints or {}),
        last_used_at=now(),
    )
    db.add(row)
    db.commit()
    return row


def revoke(db, *, user_id: str, rule_id: str) -> bool:
    row = db.scalar(
        select(ToolPermission).where(ToolPermission.id == rule_id, ToolPermission.user_id == user_id)
    )
    if row is None:
        return False
    if row.revoked_at is None:
        row.revoked_at = now()
        db.commit()
    return True


def revoke_all(db, *, user_id: str) -> int:
    rows = db.scalars(
        select(ToolPermission).where(ToolPermission.user_id == user_id, ToolPermission.revoked_at.is_(None))
    ).all()
    for row in rows:
        row.revoked_at = now()
    if rows:
        db.commit()
    return len(rows)


def rule_allows(rule, definition, workspace: str, payload: dict | None = None) -> bool:
    """Whether an active rule covers this exact call. Never for an irreversible action."""
    if rule is None or rule.revoked_at is not None:
        return False
    if getattr(rule, "kind", "tool") == "category":
        return category_rule_allows(rule, definition, workspace, payload=payload)
    if not workspace or rule.workspace != workspace:
        return False
    if rule.tool_name != definition.name:
        return False
    if definition.risk_level == RiskLevel.CRITICAL:
        return False
    # A per-action "remember" is the owner's explicit choice for this one tool, so a SENSITIVE
    # action may keep its own rule. A *category* rule is broad trust and never covers SENSITIVE
    # or CRITICAL actions (see `category_rule_allows`).
    # A rule saved for one site never covers another one. A call that names no host at all (for
    # example a browser click inside the user's own session) keeps the tool-and-workspace scope.
    stored = str((rule.constraints or {}).get("host") or "")
    incoming = scope_host(payload)
    if stored and incoming and stored != incoming:
        return False
    return True


def category_rule_allows(rule, definition, workspace: str, payload: dict | None = None) -> bool:
    """A category rule covers ordinary, reversible actions of that category in this workspace.

    It never covers CRITICAL or SENSITIVE actions, a credential or a system tool, and a process
    that names a working directory outside the workspace it was approved for.
    """
    if rule is None or rule.revoked_at is not None:
        return False
    if getattr(rule, "kind", "tool") != "category":
        return False
    if not workspace or rule.workspace != workspace:
        return False
    category = category_of(definition)
    if category not in AUTO_CATEGORIES or rule.capability != category:
        return False
    if definition.risk_level == RiskLevel.CRITICAL:
        return False
    if definition.risk_level == RiskLevel.SENSITIVE and definition.name not in SENSITIVE_CATEGORY_TOOLS.get(
        category, frozenset()
    ):
        return False
    cwd = str((payload or {}).get("cwd") or "")
    if cwd and not inside_trusted(cwd, [workspace]):
        return False
    stored = str((rule.constraints or {}).get("host") or "")
    incoming = scope_host(payload)
    if stored and incoming and stored != incoming:
        return False
    return True


def touch(db, rule) -> None:
    if rule is None:
        return
    rule.uses = int(rule.uses or 0) + 1
    rule.last_used_at = now()
    db.commit()


def _grant_key(tool_name: str, digest_value: str) -> str:
    return f"{tool_name}:{digest_value}"


def grant_for_task(db, task, *, tool_name: str, digest_value: str) -> None:
    """One approved payload for one task, so a resumed retry is not asked again."""
    if task is None or not digest_value:
        return
    facts = dict(task.facts or {})
    grants = [g for g in (facts.get(EPHEMERAL_KEY) or []) if isinstance(g, dict)]
    entry = {
        "key": _grant_key(tool_name, digest_value),
        "expires_at": (now() + EPHEMERAL_TTL).isoformat(),
    }
    if not any(g.get("key") == entry["key"] for g in grants):
        grants.append(entry)
    facts[EPHEMERAL_KEY] = grants[-8:]
    task.facts = facts
    db.commit()


def consume_for_task(db, task, *, tool_name: str, digest_value: str) -> bool:
    """True exactly once for the approved payload; the grant is removed when it is used."""
    if task is None or not digest_value:
        return False
    facts = dict(task.facts or {})
    grants = [g for g in (facts.get(EPHEMERAL_KEY) or []) if isinstance(g, dict)]
    wanted = _grant_key(tool_name, digest_value)
    keep: list[dict] = []
    hit = False
    for grant in grants:
        try:
            expired = str(grant.get("expires_at") or "") < now().isoformat()
        except (TypeError, ValueError):  # pragma: no cover - defensive
            expired = True
        if grant.get("key") == wanted and not expired and not hit:
            hit = True
            continue
        if not expired:
            keep.append(grant)
    if not hit:
        return False
    facts[EPHEMERAL_KEY] = keep
    task.facts = facts
    db.commit()
    return True
