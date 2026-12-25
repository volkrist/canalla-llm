"""Deterministic final-answer grounding. Prompt is not the only control."""

import re

from .facts import latest, public_block, store
from .intent import asks_system_info, requests_winget_install


def _is_docs_page(item: dict) -> bool:
    from ..tinyfish.browser import is_docs_page

    return is_docs_page(str(item.get("url") or ""), str(item.get("title") or ""))


DENIAL = re.compile(
    r"(?i)("
    r"no (filesystem|file|disk|local) access|don't have (filesystem|file) access|"
    r"cannot access (the )?(file|filesystem|disk|computer)|"
    r"не (могу|имею) .{0,24}(доступ|файл|файлов(ой|ую)|диск)|"
    r"нет доступа к (файл|диск|компьютер)|"
    r"i (can't|cannot) (read|access|open) (the )?file|"
    r"run systeminfo yourself|запустите systeminfo|"
    r"you need to install jq yourself"
    r")"
)
BROWSER_DENIAL = re.compile(
    r"(?i)("
    r"don't have a browser|do not have a browser|no browser tool|"
    r"нет браузер|браузер недоступ|i (can't|cannot|don't) .{0,24}browser"
    r")"
)
HEX64 = re.compile(r"\b[a-fA-F0-9]{64}\b")


def contradiction(text: str, facts: dict) -> str | None:
    value = text or ""
    items = store(facts)
    if not items:
        return None
    if DENIAL.search(value):
        if any(
            item.get("kind")
            in {
                "FILE_READ",
                "FILE_CREATED",
                "FILE_WRITTEN",
                "HASH_RESULT",
                "SYSTEM_INFO",
                "DIRECTORY_CREATED",
                "SOFTWARE_INSTALLED",
            }
            for item in items
        ):
            return "denies_verified_local_access"
    if latest(facts, "SOFTWARE_INSTALLED") and re.search(
        r"(?i)install jq yourself|установите jq сами|you need to install", value
    ):
        return "ignores_verified_install"
    if BROWSER_DENIAL.search(value) and any(
        item.get("kind") in {"BROWSER_PAGE", "BROWSER_ERROR"} for item in items
    ):
        return "denies_verified_browser"
    return None


def editor_save(prompt: str) -> bool:
    value = prompt or ""
    return bool(
        re.search(r"(?i)блокнот|notepad|редактор|text editor", value)
        and re.search(r"(?i)\b(?:сохрани(?:ть)?|save)\b.{0,45}\b(?:меню|menu)\b", value)
        and not re.search(r"(?i)\b(?:не сохраняй|do not save|не сохрани)\b", value)
    )


def editor_gap(prompt: str, facts: dict) -> str:
    """A file read before a menu save is not evidence of the saved document."""
    if not editor_save(prompt):
        return ""
    saved = None
    for entry in store(facts):
        if not entry.get("source_tool_run_id") or entry.get("confidence") != "verified":
            continue
        if entry.get("kind") == "WINDOW_ACTED" and entry.get("ok"):
            name = str(entry.get("name") or "").split(">")[-1].strip().replace("&", "").casefold()
            if entry.get("action") == "invoke" and (
                name in {"save", "сохранить"} or entry.get("automation_id") in {"Save", "SaveButton"}
            ):
                saved = entry
            elif entry.get("action") in {"set_value", "send_keys"}:
                saved = None
        if saved and entry.get("kind") == "FILE_READ":
            filename = str(entry.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1].casefold()
            title = str(saved.get("window") or "").casefold()
            if (filename and filename in prompt.casefold() and filename in title
                    and entry.get("content_excerpt")):
                return ""
    if not saved:
        return "editor_menu_save_required"
    if re.search(r"(?i)проверь файл|чтением файла|read.{0,20}file", prompt):
        return "editor_readback_required"
    return ""


def project_install(prompt: str) -> bool:
    """Reading a source is only an intermediate step when producing a project artifact."""
    value = prompt or ""
    return bool(
        re.search(r"(?i)\b(?:установи|установить|установив|install|installing)\b", value)
        and re.search(r"(?i)\.venv\b|\bpypi\b|\bpip\b|\bnpm\b|библиотек|утилит|проект|project", value)
    )


def incomplete(text: str, facts: dict, prompt: str) -> str | None:
    value = text or ""
    asked = prompt or ""
    digest = (latest(facts, "HASH_RESULT") or {}).get("digest") or ""
    if (
        HEX64.fullmatch(str(digest))
        and re.search(r"(?i)sha256|хеш|hash", asked)
        and digest.casefold() not in value.casefold()
    ):
        return "missing_hash"
    read = latest(facts, "FILE_READ")
    excerpt = (read or {}).get("content_excerpt") or ""
    written = latest(facts, "FILE_WRITTEN") or latest(facts, "FILE_CREATED")
    written_excerpt = (written or {}).get("content_excerpt") or ""
    if (
        excerpt
        and (not project_install(asked) or re.search(r"(?i)что внутри|покажи содержимое|quote the file", asked))
        and re.search(r"(?i)прочитай|перечитай|что внутри|что записано|read (the )?file|содержим", asked)
        and excerpt[:24].strip()
        and excerpt[:24].strip() not in value
    ):
        return "missing_file_content"
    if (
        written_excerpt
        and not project_install(asked)
        and re.search(r"(?i)создай|запис|create|write|с текстом|with(?: the)? text", asked)
        and written_excerpt[:24].strip()
        and written_excerpt[:24].strip() not in value
    ):
        return "missing_file_content"
    info = latest(facts, "SYSTEM_INFO")
    if info and asks_system_info(asked):
        token = str(info.get("windows_version") or info.get("cpu") or "")
        if token and token not in value:
            return "missing_system_info"
    found = latest(facts, "FILE_FOUND")
    if found and re.search(r"(?i)найди|имя файла|which file", asked):
        name = str(found.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1]
        if name and name.casefold() not in value.casefold():
            return "missing_search_filename"
    if not facts.get("tor_research") and re.search(r"(?i)браузер|browser|заголовок|title|документ|documentation", asked):
        remaining = browser_goal_remaining(facts, asked)
        if remaining:
            return "missing_browser_title"
        pages = [item for item in store(facts) if item.get("kind") == "BROWSER_PAGE"]
        if pages:
            needed = pages
            if re.search(r"(?i)документ|documentation|docs", asked):
                docs = [item for item in pages if _is_docs_page(item)]
                if docs:
                    needed = docs
            if any(
                str(item.get("title") or "").strip()
                and str(item.get("title") or "").strip()[:16] not in value
                for item in needed
            ):
                return "missing_browser_title"
    error = latest(facts, "BROWSER_ERROR")
    if (
        error
        and re.search(r"(?i)браузер|browser", asked)
        and "browser navigation failed" not in value.casefold()
    ):
        return "missing_browser_error"
    # A contract may explicitly require a value in the answer (a confirmation message, a computed
    # number, a file path). That is checked against the user's own contract, not a generic phrase.
    from .goal_contract import answer_gaps

    contract = (facts or {}).get("goal_contract")
    if isinstance(contract, dict):
        gaps = answer_gaps(contract, value)
        if gaps:
            return gaps[0]
    # "Report the confirmation you actually see" is a deliverable, not a courtesy. When the task
    # submitted a form, the answer must quote something from the page that appeared afterwards;
    # a generic "the form was submitted" is not that observation.
    from .browser_goal import goal_from_prompt as _goal_from_prompt
    from .browser_goal import status as _browser_status

    _goal = _goal_from_prompt(asked)
    if _goal and _goal.get("submit") and re.search(
        r"(?i)report|сообщ|скаж|confirmation|подтвержд|result|результат", asked
    ):
        _submit = _browser_status(facts)["submit_actions"]
        _at = max((str(item.get("timestamp") or "") for item in _submit), default="")
        _after = [
            item
            for item in store(facts)
            if item.get("kind") == "BROWSER_PAGE"
            and str(item.get("timestamp") or "") >= _at
            and str(item.get("excerpt") or "").strip()
        ]
        if _after:
            excerpt = str(_after[-1].get("excerpt") or "")
            words = [
                word
                for word in re.findall(r"[A-Za-zА-Яа-я0-9]{5,}", excerpt)
                if word.casefold()
                not in {
                    "submit",
                    "form",
                    "input",
                    "button",
                    "value",
                    "class",
                    "style",
                    "div",
                    "span",
                    "http",
                    "https",
                    "html",
                    "body",
                    "selenium",
                }
            ][:12]
            if words and not any(word.casefold() in value.casefold() for word in words):
                return "missing_browser_result"
    return None


def issue_for(text: str, facts: dict, prompt: str) -> str | None:
    return contradiction(text, facts) or incomplete(text, facts, prompt)


def repair_prompt(facts: dict, issue: str) -> str:
    return (
        "Your response conflicts with verified tool results or omits a requested verified value "
        f"({issue}). Rewrite using VERIFIED_RESULTS only. Do not rerun actions. "
        "Do not claim lack of access.\n\n" + public_block(facts)
    )


def _control_name(selector: str) -> str:
    """A readable control name from a snapshot selector, e.g. `input[name="custname"]`."""
    match = re.search(r"\[name=[\"']?([^\"'\]]+)", selector or "")
    if match:
        return match.group(1)
    match = re.search(r"#([\w\-]+)", selector or "")
    if match:
        return match.group(1)
    tail = (selector or "").rstrip().rsplit(">", 1)[-1].strip()
    return tail or "элемент"


def fallback_answer(facts: dict, prompt: str) -> str:
    asked = prompt or ""
    lines = []
    found = latest(facts, "FILE_FOUND")
    if found and re.search(r"(?i)найди|имя файла|which file", asked):
        path = found.get("path") or ""
        name = str(path).replace("\\", "/").rsplit("/", 1)[-1]
        lines.append(f"Файл: {name}" + (f" ({path})" if path else ""))
    digest_item = latest(facts, "HASH_RESULT")
    digest = str((digest_item or {}).get("digest") or "")
    if digest_item and re.search(r"(?i)sha256|хеш|hash", asked) and HEX64.fullmatch(digest):
        lines.append(digest)
    read = latest(facts, "FILE_READ")
    if read and re.search(r"(?i)прочитай|перечитай|что внутри|что записано|read (the )?file|содержим", asked):
        content = (read.get("content_excerpt") or "").strip()
        path = read.get("path") or ""
        if path:
            lines.append(f"Прочитан файл: {path}")
        if content:
            lines.append(content)
    created = latest(facts, "FILE_CREATED") or latest(facts, "FILE_WRITTEN")
    if created and re.search(r"(?i)создай|запис|create|write|с текстом|with(?: the)? text", asked):
        lines.append(f"Создан файл: {created.get('path')}")
        excerpt = (created.get("content_excerpt") or "").strip() or (
            (read or {}).get("content_excerpt") or ""
        ).strip()
        if excerpt:
            lines.append(excerpt)
        if created.get("expected_sha256"):
            lines.append(f"sha256={created.get('expected_sha256')} verified={created.get('verified')}")
    info = latest(facts, "SYSTEM_INFO")
    if info and re.search(r"(?i)windows|cpu|ram|диск|system", asked):
        lines.append(
            f"Windows: {info.get('windows_version')}; CPU: {info.get('cpu')}; "
            f"RAM: {info.get('ram')}; disk: {info.get('disk')}"
        )
    installed = latest(facts, "SOFTWARE_INSTALLED")
    if installed:
        lines.append(f"{installed.get('package_id')} {installed.get('version')}".strip())
    stopped = latest(facts, "PROCESS_STOPPED")
    started = latest(facts, "PROCESS_STARTED")
    if stopped:
        lines.append(f"Процесс остановлен, pid={stopped.get('pid')}")
    elif started and re.search(r"(?i)запусти|процесс", asked):
        lines.append(f"Процесс запущен, pid={started.get('pid')}")
    pages = [item for item in store(facts) if item.get("kind") == "BROWSER_PAGE"]
    remaining = browser_goal_remaining(facts, asked)
    docs_pages = [item for item in pages if _is_docs_page(item)]
    actions = [item for item in store(facts) if item.get("kind") == "BROWSER_ACTION" and item.get("ok")]
    if actions:
        fields = {
            "type": "Заполнено",
            "select": "Выбрано",
            "upload": "Загружено",
        }
        for item in actions:
            if item.get("operation") in fields and (item.get("text") or item.get("file")):
                name = _control_name(item.get("selector") or "")
                value = item.get("text") or item.get("file")
                lines.append(f"{fields[item['operation']]}: {name} = {value}")
            elif item.get("operation") == "click":
                lines.append(f"Нажато: {_control_name(item.get('selector') or '')}")
            elif item.get("operation") == "download" and item.get("file"):
                lines.append(f"Скачано: {item.get('file')}")
    if pages:
        seen = set()
        for item in pages:
            title = item.get("title") or ""
            url = item.get("url") or ""
            if (title or url) and url not in seen:
                seen.add(url)
                lines.append(f"{title} {url}".strip())
        result_page = pages[-1]
        excerpt = str(result_page.get("excerpt") or "").strip()
        if excerpt and actions:
            lines.append("Содержимое итоговой страницы: " + excerpt[:700])
    from .browser_goal import goal_from_prompt as _browser_goal
    from .browser_goal import unmet as _browser_unmet

    _goal = _browser_goal(asked)
    _gaps = _browser_unmet(facts, _goal) if _goal else []
    if _goal:
        lines.append(
            "Все запрошенные браузерные действия подтверждены."
            if not _gaps
            else "Не завершено: " + ", ".join(_gaps[:6])
        )
    error = latest(facts, "BROWSER_ERROR")
    # A failed attempt inside a task that later reached its goal is history, not the result. It
    # must not appear as “navigation failed” in the final report.
    if error and (not actions or _gaps or not pages):
        lines.append(
            f"browser navigation failed: {error.get('error_code') or 'browser_error'} "
            f"status={error.get('session_status') or 'FAILED'}"
        )
    elif pages and (
        "navigate_documentation" in remaining
        or (re.search(r"(?i)документ|documentation|docs", asked) and not docs_pages)
    ):
        # Only a browser that actually opened something can say navigation failed to reach
        # the docs; with no page at all this is the caller's typed failure, not a result.
        lines.append("browser navigation failed: documentation page not loaded")
    if not lines:
        # A browser task with no page and no typed error has no verified answer. Returning a
        # made-up "no page result" sentence here hid the missing result as if it were a page.
        block = public_block(facts)
        return block or ""
    return "\n".join(line for line in lines if line).strip()


def goal_met(facts: dict, prompt: str) -> bool:
    from .browser_goal import goal_from_prompt
    from .browser_goal import unmet as browser_unmet

    asked = prompt or ""
    browser_goal = goal_from_prompt(asked)
    if browser_goal:
        # A page visit alone never satisfies "fill and submit". The goal is the requested action
        # set, checked against the actions the task actually performed.
        return not browser_unmet(facts, browser_goal)
    if editor_save(asked):
        return not editor_gap(asked, facts)
    if project_install(asked):
        # Do not discard a planned verification just because a source file was read.
        return False
    digest = str((latest(facts, "HASH_RESULT") or {}).get("digest") or "")
    if HEX64.fullmatch(digest) and re.search(r"(?i)sha256|хеш|hash", asked):
        return True
    if latest(facts, "FILE_FOUND") and re.search(r"(?i)найди|имя файла|which file", asked):
        return True
    if latest(facts, "SYSTEM_INFO") and asks_system_info(asked) and not requests_winget_install(asked):
        return True
    if latest(facts, "FILE_READ") and re.search(
        r"(?i)прочитай|перечитай|что внутри|что записано|read (the )?file|содержим", asked
    ):
        return True
    written = latest(facts, "FILE_CREATED") or latest(facts, "FILE_WRITTEN")
    if (
        written
        and written.get("verified") is not False
        and re.search(r"(?i)создай|запис|create|write|с текстом|with(?: the)? text", asked)
    ):
        return True
    if latest(facts, "PROCESS_STOPPED") and re.search(r"(?i)останови процесс|stop (the )?process", asked):
        return True
    pages = [item for item in store(facts) if item.get("kind") == "BROWSER_PAGE"]
    from ..tinyfish.classify import looks_like_browser_task

    if pages and looks_like_browser_task(asked):
        if re.search(r"(?i)документ|documentation|docs", asked):
            docs = [item for item in pages if _is_docs_page(item)]
            return bool(docs) and any(not _is_docs_page(item) for item in pages)
        return True
    return False


def browser_goal_remaining(facts: dict, prompt: str) -> list[str]:
    asked = prompt or ""
    if not re.search(r"(?i)браузер|browser|открой.{0,40}python|python\.org", asked):
        return []
    pages = [item for item in store(facts) if item.get("kind") == "BROWSER_PAGE"]
    remaining = []
    if not pages:
        remaining.append("open_start")
    if re.search(r"(?i)документ|documentation|docs", asked):
        docs = [item for item in pages if _is_docs_page(item)]
        if not docs:
            remaining.append("navigate_documentation")
        elif re.search(r"(?i)заголовок|title", asked) and not any(item.get("title") for item in docs):
            remaining.append("read_docs_title")
    return remaining


def simple_factual(prompt: str) -> bool:
    if requests_winget_install(prompt) or project_install(prompt) or editor_save(prompt):
        return False
    return bool(
        re.search(
            r"(?i)("
            r"прочитай|перечитай|что внутри|что записано|sha256|хеш|hash|"
            r"версию windows|cpu|ram|свободное место|"
            r"найди в этой папке|имя файла|"
            r"создай файл|create .{0,40}file|с текстом|with(?: the)? text|"
            r"создай файл.{0,80}прочитай|"
            r"останови процесс|запусти.{0,40}(процесс|python|sleep)|"
            r"открой в браузере|посмотри страницу в браузере|перейди по ссылке"
            r")",
            prompt or "",
        )
    )
