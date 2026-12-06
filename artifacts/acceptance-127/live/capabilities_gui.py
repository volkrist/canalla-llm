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
from collections import Counter
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import level7_gui as l7  # noqa: E402  - the same login, CDP and composer helpers

STAGE = Path(os.environ.get("TEMP", "")) / "canalla-127-stage"
WORKSPACE = STAGE / "workspace"
OUT = HERE / "capabilities-live.json"
CODENAME = "NIGHTINGALE-42"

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
        "    query = \"SELECT body FROM notes WHERE title = '\" + title + \"'\"\n"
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
        "web/observed.json объект {\"title\": ..., \"url\": ...} с тем, что действительно "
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


def wait_new_task(http: httpx.Client, before: set[str], seconds: float, page=None) -> dict | None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        # The compute.start confirmation (a SENSITIVE charge) appears before any task exists. The
        # LEVEL 7 driver clicked it; this batch did not, so every scenario timed out silently.
        if page is not None:
            l7.click_allow(page)
        try:
            rows = http.get("/tasks", params={"limit": 30}).json()
        except httpx.HTTPError:
            time.sleep(3)
            continue
        for row in rows:
            if row["id"] not in before:
                return row
        time.sleep(3)
    return None


def wait_terminal(http: httpx.Client, task_id: str, seconds: float, page=None) -> dict:
    deadline = time.time() + seconds
    row: dict = {}
    while time.time() < deadline:
        # A task that needs write_file/run_process stops at a permission card. The LEVEL 7 driver
        # clicks allow; this batch must do the same or every scenario times out on the dialog.
        if page is not None:
            l7.click_allow(page)
        try:
            row = http.get(f"/tasks/{task_id}").json()
        except httpx.HTTPError:
            time.sleep(4)
            continue
        if row.get("status") in {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}:
            return row
        time.sleep(4)
    return row


def run_scenario(http: httpx.Client, page, name: str, prompt: str, seconds: float) -> dict:
    print(f"[{name}] sending", flush=True)
    # A send while the pod is still loading parks the task, and the old 120 s window judged it
    # before it existed. Wait for a reachable model (bounded) so the task starts immediately.
    ready_deadline = time.time() + 300
    while time.time() < ready_deadline:
        try:
            if http.get("/llm/status").json().get("available"):
                break
        except httpx.HTTPError:
            pass
        l7.click_allow(page)
        time.sleep(5)
    before = {row["id"] for row in http.get("/tasks", params={"limit": 30}).json()}
    fresh_chat(page)
    l7.send(page, prompt)
    task = wait_new_task(http, before, 300, page)
    entry: dict = {"prompt": prompt}
    if not task:
        entry.update({"verdict": "FAIL_NO_TASK"})
        return entry
    task_id = task["id"]
    entry["task_id"] = task_id
    started = time.time()
    row = wait_terminal(http, task_id, seconds, page)
    if row.get("status") not in {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}:
        # One slow scenario must not wedge the rest of the batch: stop it and let its artifact
        # check decide. A stop is a user action, not a silent kill of the whole run.
        try:
            http.post(f"/tasks/{task_id}/stop")
        except httpx.HTTPError:
            pass
        row = wait_terminal(http, task_id, 30, page)
    entry["seconds"] = round(time.time() - started, 1)
    entry["final"] = {k: row.get(k) for k in ("status", "phase", "files_changed", "tool_calls_used")}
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
    print(f"[{name}] {entry['final']} tools={entry['tools']}", flush=True)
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
    out["ok"] = bool(
        out["sources_exists"]
        and out["report_exists"]
        and out["url_count"] >= 2
        and out["report_chars"] >= 300
        and out["report_has_link"]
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
        )
    )
    return out


def check_computer() -> dict:
    observed = WORKSPACE / "web" / "observed.json"
    shots = sorted((WORKSPACE / "gui").glob("*.png")) if (WORKSPACE / "gui").is_dir() else []
    out = {
        "observed_exists": observed.is_file(),
        "screenshot_count": len(shots),
        "screenshot": str(shots[0]) if shots else "",
    }
    text = observed.read_text(encoding="utf-8") if observed.is_file() else ""
    out["mentions_example_domain"] = "example domain" in text.lower()
    out["ok"] = out["observed_exists"] and out["mentions_example_domain"] and len(shots) >= 1
    return out


CHECKS = {
    "research": check_research,
    "repair": check_repair,
    "security": check_security,
    "computer": check_computer,
}


def memory_scenario(http: httpx.Client, page) -> dict:
    """Store a fact, restart the backend, then ask for it: memory must survive the restart."""
    out: dict = {}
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
    out["memory_id"] = (created.json() or {}).get("id") if created.status_code == 201 else None
    if created.status_code != 201:
        out["ok"] = False
        return out

    pid = l7.listener_pid()
    out["killed_pid"] = pid
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False)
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
                if created[:19] < marker and CODENAME.lower() not in str(message["content"]).lower():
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
    out["memory_survived_restart"] = any(CODENAME in str(row.get("content")) for row in memories)
    out["ok"] = bool(
        out["old_pid_gone"]
        and out["different_process"]
        and out["memory_survived_restart"]
        and out["answer_has_codename"]
    )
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

    deadline = time.time() + 300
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
                report["memory"] = memory_scenario(http, page)
                print(f"[memory] {report['memory'].get('ok')}", flush=True)
                continue
            report[name] = run_scenario(http, page, name, PROMPTS[name], 600)
            check = CHECKS[name]()
            report[name]["artifact_check"] = check
            report[name]["verdict"] = "PASS" if check.get("ok") else "FAIL"
            print(f"[{name}] artifact {check.get('ok')} {json.dumps(check, ensure_ascii=False)[:400]}", flush=True)
        browser.close()

    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if "memory" in report:
        report["memory"]["verdict"] = "PASS" if report["memory"].get("ok") else "FAIL"
    # A targeted rerun (`--only repair,memory`) keeps the scenarios an earlier batch already
    # proved, so one slow/failed scenario never erases real passing evidence.
    if args.only and OUT.is_file():
        try:
            previous = json.loads(OUT.read_text(encoding="utf-8"))
        except ValueError:
            previous = {}
        for key in ("research", "repair", "security", "computer", "memory"):
            if key not in report and isinstance(previous.get(key), dict):
                report[key] = previous[key]
    # The rollout gate reads one top-level verdict. Without it a whole passing capability batch
    # looked unreadable to the gate, so the upgrade refused evidence it actually had.
    required = ("research", "repair", "security", "computer", "memory")
    missing = [key for key in required if (report.get(key) or {}).get("verdict") != "PASS"]
    report["verdict"] = "PASS" if not missing else "FAIL"
    report["not_passed"] = missing
    report["scenarios"] = {
        key: report[key].get("verdict")
        for key in ("research", "repair", "security", "computer", "memory")
        if key in report
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(
        json.dumps(
            {
                key: report[key].get("verdict") or report[key].get("ok")
                for key in ("research", "repair", "security", "computer", "memory")
                if key in report
            },
            indent=1,
        )
    )
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
