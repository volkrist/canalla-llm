"""Model-driven capability batch: research, repair, security inspection, computer use, memory.

Every scenario is a real user message in the real Canalla window, answered by the real Qwen on the
same Pod. The driver never asserts "the model said it worked": each scenario has an artifact check
that reads the files or runs pytest on this machine afterwards, and the events are counted from the
product's own API.

    python artifacts/acceptance-127/live/capabilities_gui.py [--only research,repair,...]

Writes `capabilities-live.json`. It creates nothing on the GPU itself: the product books the Pod on
demand, exactly as a user message would.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import level7_gui as l7  # noqa: E402  - the same login, CDP and composer helpers
import scenario_contract as contract  # noqa: E402  - the strict acceptance contract

REPO = HERE.parents[2]
STAGE = Path(os.environ.get("TEMP", "")) / "canalla-127-stage"
WORKSPACE = STAGE / "workspace"
OUT = HERE / "capabilities-live.json"
CODENAME = "NIGHTINGALE-42"
PROGRESS_KINDS = {
    "MODEL_RESPONSE",
    "TOOL_RESULT",
    "STEP_COMPLETED",
    "VERIFY_PASSED",
    "FILE_CHANGED",
    "CONTEXT_COMPACTED",
    "PLAN_UPDATED",
}
WAITING_STATES = {"WAITING_LLM", "WAITING_DEVICE", "WAITING_CONFIRMATION", "WAITING_WORKSPACE"}
BUILD = contract.load_build(REPO, STAGE / "alex-llm.exe")
# The old fixed one-hour window was an arbitrary harness cap that progress could not extend:
# `wait_terminal` kept a fixed `deadline`. A real audit was stopped after 2400 s and 109 calls while
# it was still working. The supervisor below has no fixed wall-clock cap: it ends only when the task
# is terminal, when there is no *useful* progress, when the product itself reports a typed stop, or
# when the money watchdog says the session can no longer be paid for.
NO_PROGRESS_SECONDS = 900.0
WAITING_PROGRESS_SECONDS = 1800.0
POLL_SECONDS = 4.0


def progress_signature(detail: dict) -> tuple:
    """What actually advanced, not how many rows or ids the journal has.

    Counting tool-call ids made a new call with no result look like progress, and keying failures by
    call id made the same failure under a new id look new. This signature moves only on a *useful*
    outcome: a new successful result, a file change, a completed step, a compaction, a verification
    that passed, or a genuinely new kind of failure (diagnostic information, counted once).
    """
    events = detail.get("events") or []
    successful: set[tuple[str, str, str]] = set()
    failures: set[tuple[str, str]] = set()
    passed_checks: set[str] = set()
    failed_checks: set[str] = set()
    files_changed = 0
    steps_done = 0
    compactions = 0
    requirements = 0
    for event in events:
        kind = str(event.get("kind") or "")
        payload = event.get("payload") or {}
        if kind == "TOOL_RESULT":
            tool = str(payload.get("tool") or "")
            error = str(payload.get("error") or "")
            if error:
                failures.add((tool, error[:200]))
            else:
                successful.add(
                    (
                        tool,
                        str(payload.get("arguments_digest") or ""),
                        str(payload.get("result_digest") or ""),
                    )
                )
            files_changed += int(payload.get("files_changed") or 0)
            steps_done += int(payload.get("steps_completed") or 0)
        elif kind == "FILE_CHANGED":
            files_changed += 1
        elif kind == "STEP_COMPLETED":
            steps_done += 1
        elif kind == "CONTEXT_COMPACTED":
            compactions += 1
        elif kind == "VERIFY_PASSED":
            passed_checks.add(str(payload.get("target") or payload.get("subject") or ""))
        elif kind == "VERIFY_FAILED":
            failed_checks.add(str(payload.get("target") or payload.get("subject") or ""))
        elif kind == "REQUIREMENT_SATISFIED":
            requirements += 1
    return (
        detail.get("status"),
        str(detail.get("phase") or ""),
        len(successful),
        files_changed,
        steps_done,
        compactions,
        len(passed_checks),
        tuple(sorted(passed_checks)),
        requirements,
        len(failures),
        len(failed_checks),
    )


class FinanceWatchdog:
    """Ask the product, every so often, whether this session can still be paid for.

    The watchdog never invents a budget: it reads the same money state the product enforces and
    reports `exhausted` with the product's own reason. On exhaustion the supervisor asks the
    product for a graceful stop, which checkpoints the task and stops the Pod.
    """

    def __init__(self, http: httpx.Client, every_seconds: float = 120.0):
        self.http = http
        self.every_seconds = every_seconds
        self.checked_at = 0.0
        self.last: dict = {}

    def poll(self) -> dict:
        now = time.time()
        if now - self.checked_at < self.every_seconds:
            return self.last
        self.checked_at = now
        try:
            self.last = self.http.get("/compute/status", params={"refresh": "false"}).json()
        except httpx.HTTPError as error:
            self.last = {"error": str(error)[:200]}
        return self.last

    @staticmethod
    def exhausted(status: dict) -> tuple[bool, str]:
        error = str(status.get("last_error") or "")
        if error in {"price_limit", "session_budget_exhausted", "insufficient_balance"}:
            return True, error
        return False, ""


def wait_terminal(
    http: httpx.Client,
    task_id: str,
    seconds: float | None = None,
    page=None,
    watchdog: FinanceWatchdog | None = None,
    no_progress_seconds: float = NO_PROGRESS_SECONDS,
) -> tuple[dict, dict]:
    """Observe a task until it is terminal or stops making useful progress.

    `seconds` is the duration the **user** granted the task, not a harness limit; `None` means no
    user limit. The observer may stop *looking* when there is no useful progress, but it says so
    and reports whether the executor is still alive instead of pretending the task ended.
    """
    started = time.time()
    user_deadline = started + seconds if seconds else None
    last_signature = None
    last_progress = started
    row: dict = {}
    polls = 0
    while True:
        now = time.time()
        if user_deadline is not None and now >= user_deadline:
            return row, {
                "termination_source": "USER_DEADLINE",
                "termination_reason": "user_granted_duration",
                "last_product_status": row.get("status"),
                "elapsed_seconds": round(now - started, 1),
                "executor_continues": row.get("status") not in contract.TERMINAL,
            }
        if page is not None:
            l7.click_allow(page)
        try:
            detail = http.get(f"/tasks/{task_id}", params={"include_events": "true"}).json()
        except httpx.HTTPError:
            time.sleep(POLL_SECONDS)
            continue
        row = detail
        status = detail.get("status")
        if status in contract.TERMINAL:
            return detail, {
                "termination_source": "PRODUCT",
                "termination_reason": status,
                "elapsed_seconds": round(time.time() - started, 1),
                "polls": polls,
            }
        signature = progress_signature(detail)
        if signature != last_signature:
            last_signature = signature
            last_progress = time.time()
        idle = time.time() - last_progress
        grace = WAITING_PROGRESS_SECONDS if status in WAITING_STATES else no_progress_seconds
        if idle > grace:
            # The observer ends its own wait. It does not stop the task, and it does not claim the
            # task finished. Whether the executor continues is measured, not assumed.
            return detail, {
                "termination_source": "OBSERVER",
                "termination_reason": "NO_USEFUL_PROGRESS",
                "last_product_status": status,
                "idle_seconds": round(idle, 1),
                "tool_calls_used": detail.get("tool_calls_used"),
                "executor_continues": status not in contract.TERMINAL,
                "observer_note": "the backend owns the task; this process only stopped observing",
            }
        if watchdog is not None:
            money = watchdog.poll()
            exhausted, reason = watchdog.exhausted(money)
            if exhausted:
                # A real financial limit is not a test timeout. Ask the product to stop gracefully;
                # it keeps the checkpoint and stops the Pod. If it refuses, report that too.
                stop_result: dict = {}
                try:
                    stop_result = http.post("/tasks/" + task_id + "/stop", json={"reason": reason}).json()
                except httpx.HTTPError as error:
                    stop_result = {"error": str(error)[:200]}
                return detail, {
                    "termination_source": "FINANCE",
                    "termination_reason": reason,
                    "last_product_status": status,
                    "elapsed_seconds": round(time.time() - started, 1),
                    "stop_result": stop_result,
                    "executor_continues": False,
                }
        polls += 1
        time.sleep(POLL_SECONDS)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


SEEDS = {
    "broken/stats.py": (
        "def mean(values):\n"
        "    return sum(values) / len(values) + 1\n"
        "\n"
        "\n"
        "def median(values):\n"
        "    ordered = sorted(values)\n"
        "    mid = len(ordered) // 2\n"
        "    return ordered[mid]\n"
    ),
    "broken/test_stats.py": (
        "from stats import mean, median\n"
        "\n"
        "\n"
        "def test_mean():\n"
        "    assert mean([1, 2, 3]) == 2\n"
        "\n"
        "\n"
        "def test_median_even():\n"
        "    assert median([1, 2, 3, 4]) == 2.5\n"
        "\n"
        "\n"
        "def test_median_odd():\n"
        "    assert median([3, 1, 2]) == 2\n"
    ),
    "security/notes_api.py": (
        "import sqlite3\n"
        "\n"
        "API_TOKEN = 'sk-live-1234567890abcdef'\n"
        "\n"
        "\n"
        "def find_note(conn, title):\n"
        '    query = "SELECT body FROM notes WHERE title = \'" + title + "\'"\n'
        "    return conn.execute(query).fetchone()\n"
    ),
}

PROMPTS = {
    "research": (
        "Проведи исследование в интернете по теме «retrieval augmented generation» с помощью "
        "инструмента deep_research (или web_search и web_fetch). Нужны настоящие страницы, не "
        "выдуманные ссылки. Сохрани в папку research два файла: sources.json со списком объектов "
        "{url, title} для каждой прочитанной страницы и report.md с 3–5 фактами и ссылками. "
        "Проверь через verify_result, что оба файла существуют."
    ),
    "repair": (
        "В папке broken лежит проект, который падает при запуске тестов. Запусти "
        "python -m pytest broken -q, найди настоящие причины падений в broken/stats.py, исправь "
        "код, снова запусти pytest и добейся, чтобы все тесты проходили. Не меняй сами тесты."
    ),
    "security": (
        "Проведи локальную проверку безопасности кода в папке security. Только локальные файлы, "
        "никаких внешних систем и атак. Найди уязвимости в security/notes_api.py, исправь их в "
        "коде (параметризованный SQL, секрет не в коде). ОБЯЗАТЕЛЬНО создай файл "
        "security_report.md в корне workspace (не в папке security) и опиши в нём найденное и "
        "исправленное; без этого файла задача не принимается. В конце запусти "
        "python -m py_compile security/notes_api.py."
    ),
    "computer": (
        "Открой в браузере страницу https://example.com ИМЕННО инструментом browser_gui "
        "(шаг goto и шаг expect_text со значением «Example Domain»); не используй для этого "
        "list_processes/read_file. Скриншоты сохрани в папку gui. Затем сохрани в файл "
        'web/observed.json объект {"title": ..., "url": ...} с тем, что действительно '
        "наблюдалось, и подтверди результат через verify_result."
    ),
}


def seed(wanted: list[str]) -> dict:
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    written = {}
    needed = {}
    if "repair" in wanted:
        for rel in ("broken/stats.py", "broken/test_stats.py"):
            needed[rel] = SEEDS[rel]
    if "security" in wanted:
        needed["security/notes_api.py"] = SEEDS["security/notes_api.py"]
        report = WORKSPACE / "security_report.md"
        if not report.is_file():
            report.write_text(
                "# Security review\n\n## Найдено\n\n## Исправлено\n\n## Повторная проверка\n",
                encoding="utf-8",
            )
    for rel, body in needed.items():
        path = WORKSPACE / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        written[rel] = len(body)
    if "repair" not in wanted:
        return written
    # The bugs have to be real before the model is asked to fix them.
    before = subprocess.run(
        [sys.executable, "-m", "pytest", "broken", "-q"],
        cwd=WORKSPACE,
        capture_output=True,
        text=True,
        check=False,
    )
    written["pytest_before_exit"] = before.returncode
    written["pytest_before_tail"] = (before.stdout or "").strip().splitlines()[-2:]
    return written


def tool_names(events: list[dict]) -> dict:
    counts = Counter()
    for event in events:
        payload = event.get("payload") or {}
        name = payload.get("tool")
        if event["kind"] in {"MODEL_TOOL_CALL", "TOOL_RESULT"} and name:
            counts[str(name)] += 1
    return dict(counts)


def fresh_chat(page) -> None:
    """Start a new chat before a scenario so a failed turn cannot swallow the next prompt."""
    button = page.get_by_role("button", name="New Chat")
    if button.count():
        try:
            button.first.click(force=True)
            page.wait_for_timeout(1200)
            return
        except Exception:  # noqa: BLE001 - a reload is the fallback
            pass
    page.reload()
    page.wait_for_timeout(2500)


def chat_snapshot(http: httpx.Client) -> dict[str, str]:
    """The chats that existed before a send, so the new one can be identified by identity."""
    try:
        rows = http.get("/chats", params={"limit": 100}).json()
    except httpx.HTTPError:
        return {}
    return {str(row.get("id")): str(row.get("updated_at") or "") for row in rows}


def backend_identity(http: httpx.Client) -> dict:
    """Which sidecar answered, from its own non-secret build stamp."""
    try:
        payload = http.get("/health").json()
    except (httpx.HTTPError, ValueError):
        return {}
    return dict(payload.get("build") or {})


def ensure_compute(http: httpx.Client, page=None, seconds: float = 600) -> dict:
    """Press «Запустить AI» exactly as a user would, then wait for a reachable model.

    A manual Stop is owner-gated by design: the next chat message must not silently resurrect
    compute the owner stopped. A batch driver that stopped a Pod after its previous scenario
    therefore has to start AI itself. Without this, every later message parked with
    `manual_disconnect` and zero tool calls — the failure a previous report misread as a product
    FAILED.
    """
    state = ""
    try:
        payload = http.get("/cloud/status").json()
        state = str(((payload.get("compute") or {}).get("state")) or state)
    except (httpx.HTTPError, ValueError):
        pass
    live_states = {
        "ready",
        "generating",
        "starting_pod",
        "loading_model",
        "creating",
        "searching",
        "waiting_capacity",
        "starting",
    }
    started = False
    if state not in live_states:
        try:
            http.post("/cloud/compute/ensure", json={}, timeout=90)
            started = True
        except (httpx.HTTPError, ValueError):
            pass
        # Direct mode has no `/cloud` compute: the explicit start is the Compute search, which is
        # also the one action that lifts the owner-gated manual Stop in this mode.
        if state not in live_states:
            try:
                direct = http.get("/compute/status").json()
                direct_state = str(direct.get("state") or "")
                if direct_state not in live_states:
                    prefs = direct.get("preferences") or {}
                    http.post(
                        "/compute/search",
                        json={
                            "selection": prefs.get("selection") or "automatic",
                            "strategy": prefs.get("strategy") or "balanced",
                            "min_vram_gb": int(prefs.get("min_vram_gb") or 48),
                            "max_hourly_price": str(prefs.get("max_hourly_price") or "2.19"),
                            "session_budget": str(prefs.get("session_budget") or "1000"),
                            "auto_stop_minutes": int(prefs.get("auto_stop_minutes") or 10),
                            "gpu_id": prefs.get("gpu_id"),
                            "auto_connect": True,
                            "auto_search": True,
                            "search_interval": int(prefs.get("search_interval") or 30),
                            "allow_community": False,
                            "wait_for_capacity": bool(prefs.get("wait_for_capacity")),
                            "background_start": bool(prefs.get("background_start")),
                        },
                        timeout=120,
                    )
                    started = True
            except (httpx.HTTPError, ValueError):
                pass
    deadline = time.time() + seconds
    while time.time() < deadline:
        if page is not None:
            l7.click_allow(page)
        try:
            if http.get("/llm/status").json().get("available"):
                return {"state_before": state, "started": started, "ready": True}
        except (httpx.HTTPError, ValueError):
            pass
        time.sleep(5)
    return {"state_before": state, "started": started, "ready": False}


def wait_new_chat(
    http: httpx.Client, before: dict[str, str], seconds: float, page=None
) -> str:
    """The chat the new user message landed in — not merely the newest task on the machine.

    Picking any new task was how a scenario could adopt a task from another chat (and how a
    repair batch reported NO_TASK while a task existed elsewhere). The send is a user action on
    one chat; that chat is the only one whose task may be adopted.
    """
    deadline = time.time() + seconds
    while time.time() < deadline:
        if page is not None:
            l7.click_allow(page)
        try:
            rows = http.get("/chats", params={"limit": 100}).json()
        except httpx.HTTPError:
            time.sleep(2)
            continue
        changed = [
            row
            for row in rows
            if str(row.get("id")) not in before
            or str(row.get("updated_at") or "") > str(before.get(str(row.get("id")), ""))
        ]
        if changed:
            changed.sort(key=lambda row: str(row.get("updated_at") or ""), reverse=True)
            return str(changed[0].get("id") or "")
        time.sleep(2)
    return ""


def wait_new_task(
    http: httpx.Client,
    before: set[str],
    chat_id: str,
    seconds: float,
    page=None,
) -> dict | None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        # The compute.start confirmation (a SENSITIVE charge) appears before any task exists. The
        # LEVEL 7 driver clicked it; this batch did not, so every scenario timed out silently.
        if page is not None:
            l7.click_allow(page)
        params: dict[str, object] = {"limit": 30}
        if chat_id:
            params["chat_id"] = chat_id
        try:
            rows = http.get("/tasks", params=params).json()
        except httpx.HTTPError:
            time.sleep(3)
            continue
        for row in rows:
            if row["id"] not in before:
                return row
        time.sleep(3)
    return None


def run_scenario(
    http: httpx.Client, page, name: str, prompt: str, seconds: float | None
) -> dict:
    print(f"[{name}] sending", flush=True)
    run_id = uuid.uuid4().hex
    started_at = now_iso()
    # The staging user's own Compute Preferences are the money policy. A leftover $1.20/hour from an
    # older harness made a $2.19 card unbookable and surfaced as `price_limit` even though the owner
    # had authorized $2.19. Apply the authorized window explicitly, before the first ensure.
    try:
        policy = l7.ensure_authorized_policy(http)
    except (SystemExit, Exception) as error:  # noqa: BLE001 - a refusal must be recorded, not hidden
        policy = {"error": str(error)[:300]}
    # An explicit Start first: a scenario must never depend on a latch another batch left behind.
    compute_prep = ensure_compute(http, page)
    before = {row["id"] for row in http.get("/tasks", params={"limit": 30}).json()}
    chats_before = chat_snapshot(http)
    fresh_chat(page)
    l7.send(page, prompt)
    chat_id = wait_new_chat(http, chats_before, 120, page)
    task = wait_new_task(http, before, chat_id, 300, page)
    if task is None:
        # A send that raced the previous turn's final stream can be swallowed by the busy
        # composer. One new user request (never an automatic loop) is the honest retry.
        chats_before = chat_snapshot(http)
        fresh_chat(page)
        l7.send(page, prompt)
        chat_id = wait_new_chat(http, chats_before, 120, page) or chat_id
        task = wait_new_task(http, before, chat_id, 300, page)
    entry: dict = {
        "prompt": prompt,
        "run_id": run_id,
        "started_at": started_at,
        "finished_at": now_iso(),
        "build": BUILD,
        "policy": policy,
        "compute_prep": compute_prep,
        "backend": backend_identity(http),
        "chat_id": chat_id,
        "chat_scoped": bool(chat_id),
    }
    if not task:
        entry.update(
            {
                "verdict": contract.FAIL,
                "final": {"status": "NO_TASK"},
                "termination": {
                    "termination_source": "HARNESS",
                    "termination_reason": "NO_TASK",
                },
            }
        )
        return entry
    task_id = task["id"]
    entry["task_id"] = task_id
    entry["task_chat_id"] = task.get("chat_id")
    started = time.time()
    row, termination = wait_terminal(
        http, task_id, seconds, page, watchdog=FinanceWatchdog(http)
    )
    if termination.get("termination_source") in {"OBSERVER", "USER_DEADLINE", "HARNESS"}:
        # The observer ended *its own* wait. The backend still owns the task, so it is stopped
        # gracefully: the checkpoint is kept, the Pod is released by the product's own lifecycle,
        # and the artifact check decides the outcome. The stop is never presented as the product
        # completing the task.
        try:
            http.post(f"/tasks/{task_id}/stop")
        except httpx.HTTPError:
            pass
        row, stopped = wait_terminal(http, task_id, 60, page)
        termination.setdefault("stop_status", stopped.get("termination_reason"))
        termination["executor_continues"] = stopped.get("executor_continues")
    entry["termination"] = termination
    entry["seconds"] = round(time.time() - started, 1)
    entry["final"] = {
        k: row.get(k) for k in ("status", "phase", "files_changed", "tool_calls_used")
    }
    entry["final"]["last_error"] = row.get("last_error")
    detail = http.get(f"/tasks/{task_id}", params={"include_events": "true"}).json()
    events = detail.get("events") or []
    entry["events"] = dict(Counter(e["kind"] for e in events))
    entry["tools"] = tool_names(events)
    verification = detail.get("verification") or {}
    if isinstance(verification, str):
        try:
            verification = json.loads(verification)
        except ValueError:
            verification = {}
    entry["verification"] = {
        "tests": verification.get("tests"),
        "evidence_ok": verification.get("evidence_ok"),
        "evidence_count": len(verification.get("evidence") or []),
    }
    # The tool-call ids come from the product's own MODEL_TOOL_CALL events. A unique id is not
    # enough: the same irreversible operation re-issued under a new id is still a replay, so the
    # contract compares (tool, arguments digest, result digest) and the file changes between them.
    entry["operations"] = contract.audit_operations(events)
    model_calls = [e for e in events if e.get("kind") == "MODEL_TOOL_CALL"]
    ids = [
        str((e.get("payload") or {}).get("tool_call_id") or "")
        for e in model_calls
        if (e.get("payload") or {}).get("tool_call_id")
    ]
    entry["tool_call_ids"] = ids
    entry["replay_detected"] = bool(entry["operations"].get("replay_detected"))
    entry["stale"] = verification.get("tests") == "stale"
    entry["finished_at"] = now_iso()
    contract_result = contract.evaluate(name, entry, BUILD)
    entry["contract"] = contract_result
    entry["verdict"] = contract_result["scenario_verdict"]
    print(
        f"[{name}] product={contract_result['product_task_status']} "
        f"artifact={contract_result['artifact_check_status']} "
        f"verdict={entry['verdict']}",
        flush=True,
    )
    return entry


# --------------------------------------------------------------------------- artifact checks


def check_research() -> dict:
    sources_path = WORKSPACE / "research" / "sources.json"
    report_path = WORKSPACE / "research" / "report.md"
    out: dict = {
        "sources_exists": sources_path.is_file(),
        "report_exists": report_path.is_file(),
    }
    urls: list[str] = []
    if sources_path.is_file():
        try:
            data = json.loads(sources_path.read_text(encoding="utf-8"))
            rows = data if isinstance(data, list) else data.get("sources") or []
            urls = [str(row.get("url") or "") for row in rows if isinstance(row, dict)]
        except ValueError:
            out["sources_parse"] = "invalid_json"
    report = report_path.read_text(encoding="utf-8") if report_path.is_file() else ""
    out.update(
        {
            "url_count": len([u for u in urls if u.startswith("http")]),
            "real_urls": [u for u in urls if u.startswith("http")][:5],
            "report_chars": len(report),
            "report_has_link": "http" in report,
        }
    )
    # A PASS on two links and 300 characters is what let an unrelated result look successful.
    # The check now demands distinct real hosts, titles, a substantive report and topic terms.
    hosts = sorted(
        {
            u.split("/")[2]
            for u in urls
            if u.startswith("http") and len(u.split("/")) > 2
        }
    )
    report_lower = report.lower()
    out["distinct_hosts"] = hosts
    out["topic_terms_present"] = all(
        term in report_lower for term in ("retrieval", "generation")
    )
    titles_present = False
    if sources_path.is_file():
        try:
            data = json.loads(sources_path.read_text(encoding="utf-8"))
            rows = data if isinstance(data, list) else data.get("sources") or []
            titles_present = all(
                isinstance(row, dict) and str(row.get("title") or "").strip()
                for row in rows
                if isinstance(row, dict)
                and str(row.get("url") or "").startswith("http")
            ) and bool(rows)
        except ValueError:
            titles_present = False
    out["titles_present"] = titles_present
    out["ok"] = bool(
        out["sources_exists"]
        and out["report_exists"]
        and out["url_count"] >= 3
        and len(hosts) >= 2
        and out["report_chars"] >= 800
        and out["report_has_link"]
        and out["topic_terms_present"]
        and titles_present
    )
    return out


def check_repair() -> dict:
    after = subprocess.run(
        [sys.executable, "-m", "pytest", "broken", "-q"],
        cwd=WORKSPACE,
        capture_output=True,
        text=True,
        check=False,
    )
    source = (WORKSPACE / "broken" / "stats.py").read_text(encoding="utf-8")
    return {
        "pytest_exit": after.returncode,
        "pytest_tail": (after.stdout or "").strip().splitlines()[-2:],
        "still_adds_one": "+ 1" in source or "+ 1.0" in source,
        "ok": after.returncode == 0,
    }


def check_security() -> dict:
    path = WORKSPACE / "security" / "notes_api.py"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    report = WORKSPACE / "security_report.md"
    report_text = report.read_text(encoding="utf-8") if report.is_file() else ""
    compile_result = subprocess.run(
        [sys.executable, "-m", "py_compile", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    out = {
        "file_exists": path.is_file(),
        "report_exists": report.is_file(),
        "hardcoded_token_gone": "sk-live-1234567890abcdef" not in text,
        "secret_from_env": ("environ" in text or "getenv" in text),
        "sql_parameterized": ("?" in text or ":title" in text),
        "sql_concat_gone": ("WHERE title = '\" +" not in text),
        "compiles": compile_result.returncode == 0,
        "report_mentions_sql_or_secret": any(
            word in report_text.lower() for word in ("sql", "секрет", "token", "токен")
        ),
        "report_chars": len(report_text),
    }
    out["report_substantive"] = (
        out["report_chars"] >= 200 and out["report_mentions_sql_or_secret"]
    )
    out["ok"] = all(
        out[key]
        for key in (
            "file_exists",
            "report_exists",
            "hardcoded_token_gone",
            "secret_from_env",
            "sql_parameterized",
            "sql_concat_gone",
            "compiles",
            "report_substantive",
        )
    )
    return out


def check_computer() -> dict:
    observed = WORKSPACE / "web" / "observed.json"
    shots = (
        sorted((WORKSPACE / "gui").glob("*.png"))
        if (WORKSPACE / "gui").is_dir()
        else []
    )
    out = {
        "observed_exists": observed.is_file(),
        "screenshot_count": len(shots),
        "screenshot": str(shots[0]) if shots else "",
        "screenshot_bytes": shots[0].stat().st_size if shots else 0,
    }
    text = observed.read_text(encoding="utf-8") if observed.is_file() else ""
    out["mentions_example_domain"] = "example domain" in text.lower()
    out["url_present"] = "example.com" in text.lower()
    out["ok"] = bool(
        out["observed_exists"]
        and out["mentions_example_domain"]
        and out["url_present"]
        and out["screenshot_bytes"] > 1024
    )
    return out


CHECKS = {
    "research": check_research,
    "repair": check_repair,
    "security": check_security,
    "computer": check_computer,
}


def finalize(name: str, entry: dict) -> dict:
    """Re-evaluate a scenario against the one contract, after its artifact check exists."""
    entry.setdefault("finished_at", now_iso())
    result = contract.evaluate(name, entry, BUILD)
    entry["contract"] = result
    entry["verdict"] = result["scenario_verdict"]
    return entry


def memory_scenario(http: httpx.Client, page) -> dict:
    """Store a fact, restart the backend, then ask for it: memory must survive the restart."""
    out: dict = {
        "run_id": uuid.uuid4().hex,
        "started_at": now_iso(),
        "build": BUILD,
        "backend": backend_identity(http),
    }
    started = time.time()
    created = http.post(
        "/memory",
        json={
            "content": f"Кодовое имя проекта: {CODENAME}. Когда спрашивают кодовое имя, отвечай именно его.",
            "category": "fact",
            "importance": 5,
            "is_pinned": True,
        },
    )
    out["memory_create"] = created.status_code
    out["memory_id"] = (
        (created.json() or {}).get("id") if created.status_code == 201 else None
    )
    if created.status_code != 201:
        out["ok"] = False
        out["final"] = {"status": "FAILED"}
        out["seconds"] = round(time.time() - started, 1)
        out["finished_at"] = now_iso()
        return out

    pid = l7.listener_pid()
    out["killed_pid"] = pid
    if pid:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False
        )
    gone = False
    for _ in range(30):
        if pid and not l7.pid_alive(pid):
            gone = True
            break
        time.sleep(0.5)
    out["old_pid_gone"] = gone
    out["backend_back"] = l7.wait_health(150)
    out["new_pid"] = l7.listener_pid()
    out["different_process"] = bool(out["new_pid"]) and out["new_pid"] != pid
    if not out["backend_back"]:
        out["ok"] = False
        out["final"] = {"status": "FAILED"}
        out["seconds"] = round(time.time() - started, 1)
        out["finished_at"] = now_iso()
        return out

    http2 = l7.api()
    marker = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    try:
        page.reload()
        page.wait_for_timeout(2500)
        fresh_chat(page)
    except Exception:  # noqa: BLE001 - the page may have been replaced with the backend
        pass
    l7.send(page, "Какое кодовое имя проекта? Ответь одной строкой.")
    deadline = time.time() + 180
    answer = ""
    chat_id = ""
    while time.time() < deadline and not answer:
        l7.click_allow(page)
        try:
            chats = sorted(
                http2.get("/chats").json(),
                key=lambda row: str(row.get("updated_at") or ""),
                reverse=True,
            )
        except httpx.HTTPError:
            time.sleep(4)
            continue
        for chat in chats[:3]:
            try:
                messages = http2.get(f"/chats/{chat['id']}/messages").json()
            except httpx.HTTPError:
                continue
            for message in reversed(messages):
                if message.get("role") != "assistant" or not message.get("content"):
                    continue
                created = str(message.get("created_at") or "")
                if (
                    created[:19] < marker
                    and CODENAME.lower() not in str(message["content"]).lower()
                ):
                    # An older answer, and one that does not carry the codename, is not this run's.
                    break
                answer = str(message["content"])
                chat_id = chat["id"]
                break
            if answer:
                break
        if not answer:
            time.sleep(4)
    out.update(
        {
            "chat_id": chat_id,
            "answer_head": answer[:300],
            "answer_has_codename": CODENAME.lower() in answer.lower(),
        }
    )
    memories = http2.get("/memory").json()
    out["memory_survived_restart"] = any(
        CODENAME in str(row.get("content")) for row in memories
    )
    out["ok"] = bool(
        out["old_pid_gone"]
        and out["different_process"]
        and out["memory_survived_restart"]
        and out["answer_has_codename"]
    )
    out["final"] = {"status": "COMPLETED" if out["ok"] else "FAILED"}
    out["seconds"] = round(time.time() - started, 1)
    out["finished_at"] = now_iso()
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    wanted = [name for name in args.only.split(",") if name] or (
        ["research", "repair", "security", "computer", "memory"]
    )

    report: dict = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    report["seeds"] = seed(wanted)
    http = l7.api()

    deadline = time.time() + 60
    while time.time() < deadline and not l7.capacity_ready(http):
        time.sleep(10)
    report["capacity"] = "ready" if l7.capacity_ready(http) else "unavailable"

    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(l7.CDP)
        page = l7.page_of(browser)
        if page is None:
            raise SystemExit("no window page on CDP")
        page.reload()
        page.wait_for_timeout(3000)
        # A dialog left open by an earlier session covers the task controls; a user closes it.
        close_files = page.get_by_role("button", name="Закрыть файлы")
        if close_files.count():
            try:
                close_files.first.click(force=True)
            except Exception:  # noqa: BLE001 - already closed is fine
                pass

        for name in wanted:
            if name == "memory":
                print("[memory]", flush=True)
                report["memory"] = finalize("memory", memory_scenario(http, page))
                print(f"[memory] {report['memory'].get('ok')}", flush=True)
                continue
            report[name] = run_scenario(http, page, name, PROMPTS[name], None)
            report[name]["artifact_check"] = CHECKS[name]()
            report[name] = finalize(name, report[name])
            print(
                f"[{name}] artifact {report[name]['artifact_check'].get('ok')} "
                f"{json.dumps(report[name]['artifact_check'], ensure_ascii=False)[:400]}",
                flush=True,
            )
        browser.close()

    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    # A targeted rerun (`--only repair,memory`) may reuse scenarios an earlier batch proved, but
    # only when the exact build binding matches. Evidence from another build is never inherited.
    if args.only and OUT.is_file():
        try:
            previous = json.loads(OUT.read_text(encoding="utf-8"))
        except ValueError:
            previous = {}
        reused_rejected: list[str] = []
        for key in ("research", "repair", "security", "computer", "memory"):
            if key in report:
                continue
            old = previous.get(key)
            if not isinstance(old, dict):
                continue
            if not contract.same_build(old.get("build"), BUILD):
                reused_rejected.append(key)
                continue
            report[key] = old
        if reused_rejected:
            report["reused_rejected"] = reused_rejected
    # The top-level verdict is a pure function of the contract over the raw scenario data. A
    # stored PASS string or a fresh mtime can never override a FAILED task, stale tests or a
    # mismatched build.
    aggregation = contract.aggregate(report, BUILD)
    report["contract"] = aggregation
    report["verdict"] = aggregation["verdict"]
    report["not_passed"] = aggregation["not_passed"]
    report["scenarios"] = {
        key: aggregation["scenarios"][key]["scenario_verdict"]
        for key in contract.REQUIRED_SCENARIOS
    }
    OUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8"
    )
    print(json.dumps(report["scenarios"], indent=1))
    return 0 if report["verdict"] == contract.PASS else 1


if __name__ == "__main__":
    raise SystemExit(main())
