"""Ask for a tool the current task did not start with (1.2.13).

The planner used to receive every tool the prompt heuristics could justify — 29 tools and about
23 000 characters of JSON schema on *every* turn of a Notepad task, of which the model used seven.
The full registry holds 84 tools and ~56 000 characters. Sending that on each turn costs the same
prefill again and dilutes the model's attention.

The default surface is now the task's own core. This tool is how the model asks for the rest: it
searches the real registry (name, description, capability), returns compact definitions with their
parameter schema, and enables the matches for the rest of the task. The enabled names are stored in
the task's own facts, so a resumed task keeps them, and the journal records the request as model
provenance.

Discovery is *not* an authorisation. Execution still goes through the same risk policy: a sensitive
or irreversible tool found here remains gated by the prompt/permission rules that apply to it.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .contracts import RiskLevel, ToolDefinition, ToolProvider, ToolResult

# A task may grow its surface, but not to the whole registry: a model that asks for everything is
# asking for the problem this tool removed.
ENABLE_LIMIT = 12
MAX_ROWS = 12
DESCRIPTION_CHARS = 400


class FindToolsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(
        min_length=2,
        max_length=300,
        description=(
            "What you need to do, in plain words ('edit a git branch', 'read a spreadsheet', "
            "'query sqlite', 'send an email'). Names from the current tool list work too."
        ),
    )
    limit: int = Field(default=5, ge=1, le=MAX_ROWS)


def _words(query: str) -> list[str]:
    return [word for word in re.findall(r"[a-zа-яё0-9_]{3,}", (query or "").casefold()) if word]


# Match Russian stems to capabilities. Only registered definitions can receive a score.
_RU_TERMS = {
    "git_status": ("репозит", "изменен", "статус", "состояни"),
    "git_diff": ("разниц", "изменен", "сравн"),
    "install_dependency": ("установ", "зависим", "пакет", "библиотек"),
    "install_software": ("установ", "программ", "приложен"),
    "which_program": ("найти", "программ", "утилит", "исполняем"),
    "web_browser": ("браузер", "откры", "страниц", "вкладк"),
    "deep_research": ("изуч", "документац", "исслед", "источник"),
    "web_search": ("поиск", "интернет", "найти", "источник"),
    "read_file": ("прочит", "файл", "содержим"),
    "list_directory": ("папк", "каталог", "список"),
    "window_inspect": ("осмотр", "окно", "элемент"),
}


def _score(definition: ToolDefinition, words: list[str]) -> int:
    name = definition.name.casefold()
    description = definition.description.casefold()
    score = 0
    for word in words:
        if any(word.startswith(term) for term in _RU_TERMS.get(name, ())):
            score += 4
        if word == name:
            score += 20
        elif word in name:
            score += 5
        elif word in description:
            score += 1
    return score


def _row(definition: ToolDefinition) -> dict[str, Any]:
    return {
        "name": definition.name,
        "capability": definition.capability,
        "risk": str(getattr(definition.risk_level, "value", definition.risk_level)),
        "description": " ".join(definition.description.split())[:DESCRIPTION_CHARS],
        "parameters": definition.input_schema,
        # The catalog answers the questions a model asks before calling: what it needs, what it
        # costs, how long it may take and what a successful call returns.
        "permission": {
            "capability": definition.capability,
            "risk": str(getattr(definition.risk_level, "value", definition.risk_level)),
            "cost": getattr(definition, "cost_class", "free"),
            "provider": getattr(definition, "provider", ""),
        },
        "limits": {
            "timeout_seconds": getattr(definition, "timeout", 0),
            "auto_route": bool(getattr(definition, "auto_route", True)),
        },
        "expected_result": (
            "tool text (truncated) plus structured metadata; a refused or failed operation is a "
            "typed ToolError, not a successful empty result"
        ),
        "availability": "inspect the risk/cost fields; the tool is callable from the next turn",
    }


class FindToolsProvider(ToolProvider[FindToolsArgs]):
    def __init__(self, registry) -> None:
        self.registry = registry

    async def execute(self, args: FindToolsArgs, context) -> ToolResult:
        words = _words(args.query)
        scored = [
            (_score(definition, words), definition)
            for definition in self.registry.definitions()
            if definition.name != "find_tools"
        ]
        matches = sorted(
            ((score, definition) for score, definition in scored if score > 0),
            key=lambda item: (-item[0], item[1].name),
        )[: args.limit]
        if not matches:
            names = ", ".join(
                definition.name
                for definition in self.registry.definitions()
                if definition.name != "find_tools"
            )
            return ToolResult(
                text=(
                    "No registered tool matches that description. Available tools: "
                    + names[:4000]
                    + "\nIf nothing fits, use run_process/run_python (any CLI or script) or "
                    "install_dependency for a library."
                ),
                errors=["no_tool_match"],
            )

        selected = [definition for _score_value, definition in matches]
        enabled = [definition.name for definition in selected]
        current = list(getattr(context, "discovered_tools", ()) or ())
        # Newest first, so a full surface never permanently locks out a later discovery: the oldest
        # entry is rotated out instead. The old `current + enabled [:12]` silently dropped every new
        # tool once twelve had been enabled, and the model could never find another one.
        merged = list(dict.fromkeys([*enabled, *current]))[:ENABLE_LIMIT]
        evicted = [name for name in dict.fromkeys([*enabled, *current]) if name not in merged]
        context.discovered_tools = merged
        self._persist(context, merged, args.query, enabled)

        payload = {
            "enabled": enabled,
            "available_on_next_turn": merged,
            "evicted": evicted,
            "tools": [_row(definition) for definition in selected],
        }
        return ToolResult(
            text=json.dumps(payload, ensure_ascii=False)[:12000],
            metadata={"origin": "model", "enabled": enabled, "discovered": merged},
        )

    @staticmethod
    def _persist(context, merged: list[str], query: str, enabled: list[str]) -> None:
        task_id = getattr(context, "task_id", None)
        if not task_id:
            return
        from ..database import SessionLocal
        from .local.journal import append_event
        from .models import LocalTask

        with SessionLocal() as db:
            row = db.get(LocalTask, task_id)
            if row is None:
                return
            facts = dict(row.facts or {})
            facts["discovered_tools"] = merged
            row.facts = facts
            append_event(
                db,
                task_id,
                "TOOLS_DISCOVERED",
                {"query": query[:200], "enabled": enabled, "total": len(merged)},
                getattr(context, "secrets", ()),
            )
            db.commit()


def register_discovery_tool(registry) -> None:
    """Registered last: the provider reads the same registry object, at call time."""
    registry.register(
        ToolDefinition(
            "find_tools",
            "Find and enable a tool this task did not start with. Call it when no current tool "
            "fits: 'edit a git branch', 'read a spreadsheet', 'query a database', 'send an email'. "
            "Returns the tool's real parameter schema; the tool is callable from your next turn "
            "for the rest of this task. It grants nothing by itself — risky actions still ask.",
            FindToolsArgs,
            "discovery",
            RiskLevel.READ,
            "free",
            30,
            "agent",
        ),
        FindToolsProvider(registry),
    )
