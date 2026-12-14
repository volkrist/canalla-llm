"""Deterministic actionable TaskPlan. Does not invent bug causes."""

from .targets import extract_filename, looks_like_file_path
from .workspace import looks_like_coding

RESEARCH_HINT = (
    r"(?i)(документац|official|актуальн|latest docs|fastapi|интернет|"
    r"web search|посмотри.*docs|найди.*источник)"
)
COMPUTER_HINT = (
    r"(?i)("
    r"рабоч(ий|ем)\s+стол|desktop|"
    r"alex-llm-e2e|hello\.txt|grounded\.txt|"
    r"создай.*(папк|файл|директор)|создай .{0,80}\.\w{1,8}|create.{0,40}file|"
    r"create .{0,80}\.\w{1,8}|write_file|patch_file|run_python|run_process|"
    r"with(?: the)? text|с текстом|"
    r"установи.*(jq|winget|програм)|"
    r"посчитай.*(sha256|хеш|hash)|sha256|hash_file|"
    r"перечитай|скопируй файл|перемест|"
    r"найди.*файл|найди в этой папке|информаци.*(компьютер|windows)|"
    r"версию windows|свободное место|"
    r"прочитай файл|прочитай .{0,80}\.\w{1,8}|read .{0,80}\.\w{1,8}|что внутри|"
    r"удалить.*delete-me|открой тестовую форму|"
    r"оформи тестовый|тестов(ую|ый)\s+(форм|товар)|"
    r"start-sleep|запусти.*(процесс|powershell)|останови.*(процесс|его)|"
    r"открой.{0,40}(прилож|программ|окно)|закрой.{0,30}(программ|приложен)|"
    r"нажми.{0,30}кнопк|введи.{0,30}текст|выбери.{0,30}(вкладк|пункт)|"
    r"ui automation|automationid|элемент.{0,20}интерфейс"
    r")"
)
WRITE_HINT = (
    r"(?i)("
    r"создай|запиши|сохрани|допиши|измени|добавь|скопируй|перемест|удал|"
    r"исправ|commit|закоммить|install|установи|patch|write|"
    r"checkout|отправ|submit|оформи"
    r")"
)
COMMIT_HINT = r"(?i)(\bgit\s+commit\b|\bcommit\b|закоммить|сделай commit)"
PUSH_HINT = r"(?i)(\bgit\s+push\b|\bpush\b|запуш|отправь.*(remote|репозитор))"
GREENFIELD_HINT = (
    r"(?i)("
    r"(создай|создайте|сделай|сделайте|create|build|scaffold|напиши|write)"
    r")"
)
GREENFIELD_NOUN = (
    r"(?i)(проект|project|cli|пакет|package|программ|program|приложени|application|\bapp\b)"
)
# «Создай в папке проекта файл notes.txt» is a file task: the word «проект» names where the file
# goes, not the thing being built. A file/folder noun between the verb and the project noun means
# the sentence is not greenfield, and treating it as one put an unrelated scaffold+test plan (and
# `tests_not_verified`) on a Notepad task in the 14 Dec 2026 live run.
REPAIR_HINT = r"(?i)(исправ|fix|refactor|рефактор|debug|найди (причин|ошиб)|failing test|почини)"
# A request that both creates a project and fixes a defect in it is a build task, not a repair of
# somebody else's repository. Only these phrases say the work is an existing codebase.
REPAIR_SCOPE_HINT = (
    r"(?i)(в (этом|текущем) (проект|репозитор)|existing (project|repository|repo)|"
    r"this (repo|repository|project)|failing tests|падают тест|сломанн\w* (тест|сборк))"
)
AUTONOMY_HINT = (
    r"(?i)("
    r"полностью|пока не|не заверш|дай отч[её]т|"
    r"найди причин|исправ(ь|ьте).*(проект|тест|код|ошиб)|"
    r"run until|inspect (the )?project|"
    r"проверь.*(проект|тест).*(исправ|почини)"
    r")"
)
# A concrete file operation is a task even when the wording matches none of the autonomy
# phrases. «В папке … открой t4l.txt, сохрани … в t4l_out.txt» used to arrive as a plain chat
# turn, so no LocalTask row was ever created and T4 LIVE lost the task its resume needs
# (2026-11-11). The file name is resolved by the same contract the file tools use, so the
# classifier and the tools cannot disagree about what looks like a file.
FILE_TASK_ACTION = (
    r"(?i)(?<![\w-])("
    r"открой|откройте|прочитай|прочитайте|перечитай|"
    r"сохрани|сохраните|запиши|запишите|допиши|"
    r"скопируй|скопируйте|перемести|переместите|переименуй|"
    r"удали|удалите|"
    r"read|open|save|write|copy|move|rename|delete|append"
    r")(?![\w-])"
)


def needs_research(prompt: str) -> bool:
    import re

    return bool(re.search(RESEARCH_HINT, prompt or ""))


def looks_like_computer(prompt: str) -> bool:
    import re

    return bool(re.search(COMPUTER_HINT, prompt or ""))


def looks_like_write(prompt: str) -> bool:
    import re

    return bool(re.search(WRITE_HINT, prompt or ""))


def looks_like_file_task(prompt: str) -> bool:
    """A durable operation on a named file: read → write → read, copy, rename, delete.

    A named file plus an imperative verb is a task the controller owns, not a question. It is
    deliberately narrower than «mentions a file»: a question about a file («как открыть
    main.py») must still be answered without a task, a plan or a workspace lock.
    """
    import re

    text = prompt or ""
    if not re.search(FILE_TASK_ACTION, text):
        return False
    return looks_like_file_path(extract_filename(text))


def looks_like_commit_request(prompt: str) -> bool:
    import re

    return bool(re.search(COMMIT_HINT, prompt or ""))


def looks_like_push_request(prompt: str) -> bool:
    import re

    return bool(re.search(PUSH_HINT, prompt or ""))


def looks_like_greenfield(prompt: str) -> bool:
    """A build from scratch, not a repair of an existing project.

    «Создай приложение TaskDesk … исправь найденный дефект» is a build: the defect is inside the
    thing being created. The previous rule saw the word «исправь» and chose the repair plan, so
    the model was told to run baseline tests on a project that did not exist yet.
    """
    import re

    text = prompt or ""
    if re.search(REPAIR_SCOPE_HINT, text):
        return False
    location = r"(?i)(файл|file|папк|folder|каталог|директор|directory|документ|document)"
    for match in re.finditer(GREENFIELD_HINT, text):
        window = text[match.end() : match.end() + 120]
        cut = re.search(location, window)
        if cut:
            window = window[: cut.start()]
        if re.search(GREENFIELD_NOUN, window):
            return True
    return False


def looks_like_autonomous(prompt: str) -> bool:
    import re

    if looks_like_coding(prompt) or looks_like_file_task(prompt) or looks_like_greenfield(prompt):
        return True
    # An explicit browser assignment is a task even when it uses none of the phrases above.
    # Without this, «open the page, fill the form, submit» never created a LocalTask at all: the
    # turn ran as plain chat and the model's URL answer was the whole result.
    from .browser_goal import goal_from_prompt

    if goal_from_prompt(prompt):
        return True
    if re.search(r"(?i)(\bbrowser\b|\bбраузер)", prompt or "") and re.search(
        r"(?i)\b(open|navigate|visit|go to|открой|перейди)\b", prompt or ""
    ):
        return True
    return bool(re.search(AUTONOMY_HINT, prompt or ""))


def is_coding_request(prompt: str) -> bool:
    """A coding task is a repair *or* a build from scratch.

    The plan and the completion gate used `looks_like_coding` alone, so «создай приложение …
    с тестами» produced a generic three-step plan and the task could complete after two files.
    """
    return looks_like_coding(prompt) or looks_like_greenfield(prompt)


def default_plan(
    prompt: str, *, coding: bool, research: bool, tor: bool, security: bool = False
) -> list[dict]:
    if security:
        # A security assessment is its own workflow: the scope is decided first, the evidence is
        # collected, and the task cannot close until a *fresh* assessment is clean. It is not a
        # repair plan with extra prose.
        return [
            _step(
                "scope",
                "Confirm the authorized scope",
                "Record the allowed workspace roots, the checks that may run and what is forbidden.",
                "plan",
            ),
            _step(
                "inventory",
                "Inventory the project",
                "List the project and read its manifests inside the approved scope only.",
                "local_fs",
            ),
            _step(
                "advisories",
                "Check dependencies against advisories",
                "Match the exact installed versions against OSV advisories.",
                "verify",
            ),
            _step(
                "review",
                "Review code and configuration",
                "Apply the static rules and record file, line and evidence for every finding.",
                "verify",
            ),
            _step(
                "fix",
                "Fix confirmed findings",
                "Change only what the evidence proves; do not rewrite the project.",
                "local_fs",
            ),
            _step(
                "retest",
                "Re-run the assessment and the tests",
                "A fix is not done until the assessment is re-run on the changed files.",
                "local_process",
                verify=True,
            ),
            _step(
                "report",
                "Security report",
                "Report scope, confirmed findings, fixes, retest results and remaining risks.",
                "verify",
                verify=True,
            ),
        ]
    steps = []
    if coding and looks_like_greenfield(prompt):
        # A build from scratch is not a repair plan. The repair steps ("run baseline tests",
        # "edit failing source") led a live model to stop after one package file; these steps
        # name the whole deliverable and the exact verifications the user asked for.
        return [
            _step(
                "inspect",
                "Inspect the workspace",
                "List the target directory so the new project starts from a known state.",
                "local_fs",
            ),
            _step(
                "scaffold",
                "Create every requested file",
                "Create the package directory and EACH file the user listed (package modules, "
                "tests and README). One file is not the project; do not stop after the package init.",
                "local_fs",
            ),
            _step(
                "implement",
                "Implement the code",
                "Write the real implementation for every module, not a placeholder.",
                "local_fs",
            ),
            _step(
                "tests",
                "Write the tests",
                "Create the test files the user asked for and make them assert the required output.",
                "local_fs",
            ),
            _step(
                "readme",
                "Write the README",
                "Document install and usage exactly as requested.",
                "local_fs",
            ),
            _step(
                "run_cli",
                "Run the program",
                "Execute the CLI command the user named and capture its real stdout.",
                "local_process",
                verify=True,
            ),
            _step(
                "run_tests",
                "Run the tests",
                "Execute the test command the user named (for Python, run_python -m pytest) and "
                "fix failures until it passes.",
                "local_process",
                verify=True,
            ),
            _step(
                "report",
                "Final report",
                "Summarize the created files, the real stdout and the test result.",
                "verify",
                verify=True,
            ),
        ]
    if coding:
        steps.extend(
            [
                _step(
                    "inspect", "Inspect project", "List the workspace and read project metadata.", "local_fs"
                ),
                _step(
                    "git", "Inspect git state", "Record HEAD, branch, status and current diff.", "local_git"
                ),
                _step(
                    "discover",
                    "Identify test and build commands",
                    "Read pyproject.toml, package.json, Cargo.toml or README for test/lint commands.",
                    "local_fs",
                ),
                _step(
                    "baseline",
                    "Run baseline tests",
                    "Run the project test command and record failing test names.",
                    "local_process",
                    verify=True,
                ),
                _step(
                    "diagnose",
                    "Diagnose failures",
                    "Read the failing source and test output. Do not assume a root cause yet.",
                    "local_fs",
                ),
            ]
        )
        if research or tor:
            steps.append(
                _step(
                    "research",
                    "Research official documentation",
                    "Fetch current official docs only if the failure needs an external API or library contract.",
                    "search" if not tor else "tor_search",
                )
            )
        steps.extend(
            [
                _step(
                    "fix",
                    "Edit failing source",
                    "Patch the failing files in place using expected_before_sha256 from read_file.",
                    "local_fs",
                ),
                _step(
                    "retest",
                    "Re-run affected tests",
                    "Run the same test command and check that previously failing tests pass.",
                    "local_process",
                    verify=True,
                ),
                _step(
                    "review",
                    "Review git diff",
                    "Inspect git status and git diff for unintended file changes.",
                    "local_git",
                    verify=True,
                ),
                _step(
                    "report",
                    "Final verification and report",
                    "Confirm success criteria, summarize files changed, tests and remaining limits.",
                    "verify",
                    verify=True,
                ),
            ]
        )
        return steps
    if research or tor:
        channel = "tor_search" if tor else "search"
        return [
            _step(
                "clarify",
                "Clarify the research question",
                "Restate the question and success criteria.",
                "plan",
            ),
            _step(
                "search",
                "Search primary sources",
                "Search official documentation and primary sources, not an arbitrary large set of pages.",
                channel,
            ),
            _step("read", "Read selected sources", "Fetch a small number of authoritative pages.", "fetch"),
            _step(
                "check",
                "Cross-check collected sources",
                "Confirm claims against collected D/W/T labels before answering.",
                "verify",
                verify=True,
            ),
            _step(
                "report",
                "Write the source-backed report",
                "Cite sources and list remaining limits.",
                "verify",
                verify=True,
            ),
        ]
    return [
        _step("inspect", "Inspect the request", "Identify the goal and the next safe action.", "plan"),
        _step("act", "Execute required tools", "Call only tools that advance the current step.", "execute"),
        _step(
            "verify",
            "Verify the result",
            "Check that success criteria hold before completing.",
            "verify",
            verify=True,
        ),
    ]


def _step(key, title, description, category, verify=False):
    return {
        "key": key,
        "title": title,
        "description": description,
        "tool_category": category,
        "verification_required": verify,
        "status": "PENDING",
        "depends_on": [],
        "max_attempts": 3,
    }


def revision_steps(reason: str) -> list[dict]:
    return [
        _step(
            "investigate",
            "Investigate new failure",
            "Read the new error, test name and path. " + (reason or "")[:200],
            "local_fs",
        ),
        _step(
            "fix_again",
            "Fix the newly found issue",
            "Edit the newly identified source, then re-run the affected checks.",
            "local_fs",
        ),
        _step(
            "retest_again",
            "Re-run verification after the extra fix",
            "Run the affected tests again and do not complete until they pass.",
            "local_process",
            verify=True,
        ),
    ]
