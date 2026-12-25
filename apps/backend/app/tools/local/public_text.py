"""User-visible assistant text. Never surface raw tool protocol."""

import json
import math
import re
from pathlib import PureWindowsPath

TOOL_PROTOCOL = re.compile(
    r"(?is)("
    r"<tool_call\b.*?(?:</tool_call>|$)|"
    r"</?function(?:_call)?\b.*|"
    r"```(?:json|xml|tool)?\s*\{\s*\"tool_calls\".*"
    r")"
)
TOOL_START = re.compile(
    r"(?is)(<tool_call\b|</?function(?:_call)?\b|```(?:json|xml|tool)?\s*\{\s*\"tool_calls\")"
)

HALT_MESSAGES = {
    "task_paused": "Paused while preparing next action.",
    "waiting_workspace": "Workspace занят другой задачей. Эта задача в очереди.",
    "waiting_confirmation": "Waiting for confirmation.",
    "host_offline": "Device offline. Task will continue after the computer reconnects.",
    "llm_unavailable": "LLM unavailable. Task will continue after recovery.",
    "tools_unsupported": (
        "Сервер модели отклонил следующий вызов инструментов (tools_unsupported). "
        "Ход остановлен; выполненные действия и их результаты сохранены в истории задачи."
    ),
    "prompt_too_long": (
        "Запрос перестал помещаться в окно модели (prompt_too_long). Задача остановлена; "
        "выполненные действия сохранены, задачу можно продолжить."
    ),
    "browser_no_page_result": (
        "Страница не получена: браузерный инструмент не вернул результат (browser_no_page_result)."
    ),
    "completion_blocked": (
        "Задача не завершена: контроллер всё ещё видит невыполненные обязательства. "
        "Выполненные действия, браузерная сессия и список недостающего сохранены; "
        "задачу можно продолжить без повторения уже сделанного."
    ),
    "task_stopped": "Task stopped.",
    "empty_model_answer": (
        "Модель завершила ход без итогового текста. Действия инструментов сохранены; "
        "проверьте историю и продолжите задачу."
    ),
    "tool_call_in_final_answer": (
        "Модель вызвала инструмент вместо итогового текста. Действия инструментов сохранены; "
        "проверьте историю и продолжите задачу."
    ),
}

# The technical cause, named honestly, without pretending the work did not happen.
HALT_REASONS = {
    "llm_unavailable": "модель не ответила вовремя (llm_stalled)",
    "host_offline": "потеряна связь с Computer host (host_offline)",
    "empty_model_answer": "модель завершила ход без текста",
    "tool_call_in_final_answer": "модель вызвала инструмент вместо итогового текста",
    "prompt_too_long": "запрос перестал помещаться в окно модели (prompt_too_long)",
}

# Sent once when the model answers with a tool call instead of prose. It names the real state so
# the model cannot pretend the work is finished, and it forbids another protocol block.
FINAL_PROSE_PROMPT = (
    "Инструменты уже выполнены, новых вызовов в этом ответе быть не должно. "
    "Напиши итоговый ответ обычным текстом по-русски: что реально сделано, что проверено и что "
    "осталось незавершённым. Не выводи JSON, XML, <tool_call> или блоки вызова функций. "
    "Если проверка не пройдена или задача не завершена — скажи это прямо, без слова «успешно»."
)


def strip_tool_protocol(text: str) -> str:
    value = str(text or "")
    value = TOOL_PROTOCOL.sub("", value)
    if TOOL_START.search(value):
        value = TOOL_START.split(value, maxsplit=1)[0]
    return value.strip()


def carries_tool_protocol(text: str) -> bool:
    """True when the model emitted a tool call where prose was expected.

    The final answer is a plain completion: no `tools` array is sent, so a model that has just
    finished a tool round can keep writing its tool protocol as text. The protocol must never
    reach the chat, and the prefix before it is not a finished answer either.
    """
    return bool(TOOL_START.search(str(text or "")))


def final_answer_problem(text: str) -> str | None:
    """Typed reason a completion cannot be published as the final answer."""
    if carries_tool_protocol(text):
        return "tool_call_in_final_answer"
    if not strip_tool_protocol(text).strip():
        return "empty_model_answer"
    return None


def _verified_lines(facts: dict, limit: int = 6) -> list[str]:
    """A short, user-facing list of what real tools already did.

    Only verified facts are used. The line never repeats the same path for the same kind, and no
    file content is quoted: this text appears in the chat next to a recoverable task.
    """
    from .facts import store

    labels = {
        "FILE_CREATED": "создан файл",
        "FILE_WRITTEN": "изменён файл",
        "FILE_READ": "прочитан файл",
        "DIRECTORY_CREATED": "создана папка",
        "SOFTWARE_INSTALLED": "установлено ПО",
    }
    seen = set()
    out: list[str] = []
    for item in reversed(store(facts or {})):
        kind = str(item.get("kind") or "")
        label = labels.get(kind)
        if label and item.get("path"):
            target = str(item.get("path"))
        elif (kind == "PROJECT_DEPENDENCY" and item.get("confidence") == "verified"
              and item.get("source_tool_run_id") and item.get("package") and item.get("version")):
            label, target = "зависимость проекта", f"{item['package']} {item['version']}"
        elif kind == "PROCESS_STARTED" and item.get("pid"):
            label, target = "запущен процесс", f"pid={item.get('pid')}"
        elif kind == "BROWSER_PAGE" and item.get("url"):
            label, target = "открыта страница", str(item.get("url"))
        elif kind == "RESEARCH_SOURCE" and item.get("url"):
            label, target = "прочитан источник", str(item.get("url"))
        else:
            continue
        key = (label, target.casefold())
        if key in seen:
            continue
        seen.add(key)
        out.append(f"{label}: {target}")
        if len(out) >= limit:
            break
    return list(reversed(out))


FAILURE_LABELS = {
    "verification_required": "не подтверждена проверка изменений (verification_required)",
    "tests_not_verified": "тесты не подтвердили изменение (tests_not_verified)",
    "artifact_missing": "запрошенный файл не создан (artifact_missing)",
    "no_effective_change": "изменения не были внесены (no_effective_change)",
    "git_not_reviewed": "не проверен git diff (git_not_reviewed)",
    "sources_missing": "не подтверждены источники (sources_missing)",
    "task_budget": "исчерпан бюджет инструментов (task_budget)",
    "task_runtime_limit": "исчерпано время задачи (task_runtime_limit)",
    "task_file_limit": "исчерпан лимит изменённых файлов (task_file_limit)",
    "task_stopped": "задача остановлена (task_stopped)",
    "browser_field": "не все запрошенные поля заполнены в браузере (browser_field)",
    "browser_fill": "запрошенные поля не заполнены (browser_fill)",
    "browser_submit": "форма не отправлена (browser_submit)",
    "browser_click": "запрошенные нажатия не выполнены (browser_click)",
    "browser_result_unobserved": "результат отправки не наблюдён (browser_result_unobserved)",
    "browser_result_unchanged": "страница после отправки не изменилась (browser_result_unchanged)",
}


FAILURE_ACKNOWLEDGED = re.compile(
    r"(?i)ошибк|не заверш|не подтвер|не удалось|не выполнен|не пройд|failed|failure|incomplete"
)

# A final answer that only repeats a tool result is not a report. The live LA run ended with
# `Процесс запущен, pid=13696` while the controller had completed the whole project.
# `Процесс завершён, exit_code=0` is the same defect one step later: the tool finished, and the
# model echoed that instead of reporting what the task achieved.
TOOL_ECHO = re.compile(
    r"(?i)^\s*(процесс запущен|запущен процесс|процесс заверш|завершён процесс|команда выполнена|"
    r"прочитан файл|создан файл|изменён файл|выполнено|process (started|finished|exited)|"
    r"file (created|read|written)|path=|sha256=|exit[_ ]code\s*[=:])"
)


def is_tool_echo(text: str, limit: int = 240) -> bool:
    """Does the answer merely repeat one tool result instead of reporting the work?

    A single short clause that starts with a tool-result phrase is an echo. As soon as the model
    adds an explanation, a caveat or a second sentence it is prose and is kept as it is.
    """
    value = str(text or "").strip()
    if not TOOL_ECHO.match(value) or len(value) > limit:
        return False
    return not re.search(r"[.!?;]\s|\s[—–]\s", value)


def acknowledges_failure(text: str) -> bool:
    """Does the answer already tell the user that the task did not complete?"""
    return bool(FAILURE_ACKNOWLEDGED.search(str(text or "")))


def failure_summary(facts: dict, code: str | None, *, missing_answer: bool = False) -> str:
    """The truthful text for a task that did not complete.

    The verified actions are real and worth keeping, but nothing here claims success, and the
    task is not described as continuing on its own: a FAILED task waits for the user.
    """
    detail = FAILURE_LABELS.get((code or "").split(":", 1)[0]) or (code or "причина не указана")
    head = f"Задача завершилась с ошибкой: {detail}."
    if missing_answer:
        head += " Итоговый текст модели не сохранён: вместо ответа она вызвала инструмент."
    lines = _verified_lines(facts)
    outstanding = [
        str(item)
        for item in (facts.get("completion_missing") or [])
        if str(item).strip()
    ]
    note = ""
    if outstanding:
        note = "Не выполнено: " + ", ".join(outstanding[:8]) + "."
    if not lines:
        return head + (" " + note if note else "") + " Инструменты не зафиксировали завершённых действий."
    body = "\n".join(f"• {line}" for line in lines)
    return f"{head}" + ("\n" + note if note else "") + f"\nЧто реально выполнено инструментами (результаты сохранены):\n{body}"


def _numeric_report(facts: dict) -> str:
    """Summarize only a requested, independently read numeric JSON result."""
    contract = facts.get("goal_contract") or {}
    request = str(contract.get("original_request") or "")
    if not re.search(r"(?i)\b(?:сумм\w*|итог\w*|totals?|amounts?)\b", request):
        return ""
    root = (facts.get("scope") or {}).get("primary_root")
    if not root:
        return ""
    targets = {
        PureWindowsPath(root, item["path"])
        for item in contract.get("deliverables") or []
        if item.get("kind") == "file" and str(item.get("path") or "").lower().endswith(".json")
    }
    for item in reversed(facts.get("verified") or []):
        if item.get("kind") != "FILE_READ" or item.get("confidence") != "verified":
            continue
        path = PureWindowsPath(item.get("path") or "")
        if path not in targets or path.name.casefold() not in request.casefold():
            continue
        if not path.is_relative_to(root) or ".." in path.parts or not item.get("source_tool_run_id"):
            continue
        try:
            values = json.loads(item.get("content_excerpt") or "")
        except (ValueError, TypeError, RecursionError):
            return ""
        if not isinstance(values, dict) or not 1 <= len(values) <= 20:
            return ""
        if not all(
            re.fullmatch(r"[\w .-]{1,40}", key)
            and not re.search(r"(?i)password|secret|token|key|pin|код|парол", key)
            and type(value) in (int, float) and abs(value) < 10**15 and math.isfinite(value)
            for key, value in values.items()
        ):
            return ""
        return f"{path.name} — " + ", ".join(f"{key} {value}" for key, value in values.items())
    return ""


def completion_summary(facts: dict, detail: str | None = None) -> str:
    """A short report the controller can stand behind when the model wrote only an echo."""
    lines = _verified_lines(facts, limit=8)
    numeric = _numeric_report(facts)
    if numeric:
        lines.insert(0, numeric)
    if facts.get("tests_passed") is True and not facts.get("verification_stale"):
        lines.insert(0, "Тесты пройдены.")
    head = "Задача завершена."
    # final_review's "Completed: ..." is a copy of the planned success criteria,
    # not a list of observed actions (e.g. an unperformed git diff).
    if detail and not detail.lstrip().startswith("Completed:"):
        head = f"Задача завершена: {detail}."
    if not lines:
        return head
    body = "\n".join(f"• {line}" for line in lines)
    return f"{head}\nЧто выполнено инструментами:\n{body}"


def final_summary_for_task(
    status: str | None, facts: dict, code: str | None, detail: str | None = None
) -> str:
    """The truthful answer when the model left no usable prose.

    The controller already decided whether the task completed. The answer must carry that
    decision, not a generic "tool call instead of text" note: a completed task gets its verified
    report, a failed one gets the typed reason, and neither is allowed to claim the other.
    """
    if status == "COMPLETED":
        return completion_summary(facts, detail)
    if status == "FAILED":
        return failure_summary(facts, code, missing_answer=True)
    return public_assistant_text("", "tool_call_in_final_answer", facts)


def annotate_failed_answer(answer: str, facts: dict, code: str | None) -> str:
    """Keep a true model sentence but never let it read as a finished task.

    The live LA answer was `Процесс запущен, pid=26724` for a task the controller had just failed.
    The sentence is kept (the process really started) and the real outcome is appended.
    """
    text = str(answer or "").strip()
    if acknowledges_failure(text):
        return text
    summary = (
        failure_summary(facts, code)
        if code
        else public_assistant_text("", "tool_call_in_final_answer", facts)
    )
    return (text + "\n\n" + summary).strip() if text else summary


def progress_summary(facts: dict, halt: str | None) -> str:
    lines = _verified_lines(facts)
    if not lines:
        return ""
    reason = HALT_REASONS.get(halt or "")
    head = "Задача сохранена и продолжится автоматически."
    if reason:
        head = f"Итоговый текст не сформирован: {reason}. {head}"
    body = "\n".join(f"• {line}" for line in lines)
    return (
        f"{head}\n"
        "Уже выполнено настоящими инструментами, результаты сохранены:\n"
        f"{body}\n"
        "Итоговый ответ появится в этом чате после восстановления — повторять действия не нужно."
    )


def public_assistant_text(text: str, halt: str | None = None, facts: dict | None = None) -> str:
    if halt in {"llm_unavailable", "host_offline", "empty_model_answer"}:
        summary = progress_summary(facts or {}, halt)
        if summary:
            return summary
    if halt in HALT_MESSAGES:
        return HALT_MESSAGES[halt]
    cleaned = strip_tool_protocol(text)
    return cleaned
