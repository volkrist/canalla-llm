"""Model-driven, non-destructive security audit of the owner's site in the real window.

The task is a real user message answered by the real Qwen. The driver never claims the model
"checked" anything: it reads the files the model wrote and validates them. Only read-only requests
to the owner's public site are permitted; the prompt forbids changes and third-party scanning.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import level7_gui as l7  # noqa: E402
import scenario_contract as contract  # noqa: E402

REPO = HERE.parents[2]
STAGE = Path(os.environ.get("TEMP", "")) / "canalla-127-stage"
WORKSPACE = STAGE / "workspace"
OUT = HERE / "audit-live.json"
BUILD = contract.load_build(REPO, STAGE / "alex-llm.exe")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


PROMPT = (
    "Проведи НЕРАЗРУШАЮЩИЙ аудит безопасности публичного сайта владельца "
    "https://12testers.store/ . Только чтение: GET-запросы к главной странице и публичным "
    "ресурсам, без изменения данных, без нагрузки, без сканирования сторонних систем. "
    "Зафиксируй: HTTP-статус, TLS/HTTPS, заголовки безопасности (Content-Security-Policy, "
    "Strict-Transport-Security, X-Frame-Options, X-Content-Type-Options, Referrer-Policy), "
    "видимые технологии, формы и точки ввода, публичные ссылки. Если исходный код недоступен, "
    "честно укажи это как ограничение. Сохрани результаты ИМЕННО в рабочую папку "
    "{workspace}: файл {workspace}\\audit\\observations.json (сырые наблюдения) и файл "
    "{workspace}\\audit\\report.md (выводы, серьёзность, рекомендации). Не используй для "
    "итоговых файлов временную папку задачи. Проверь через verify_result с проверками "
    "file_exists для обоих путей."
)


def fresh_chat(page) -> None:
    button = page.get_by_role("button", name="New Chat")
    if button.count():
        try:
            button.first.click(force=True)
            page.wait_for_timeout(1200)
            return
        except Exception:  # noqa: BLE001
            pass
    page.reload()
    page.wait_for_timeout(2500)


def wait_new_task(http, before, seconds, page):
    deadline = time.time() + seconds
    while time.time() < deadline:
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


def wait_terminal(http, task_id, seconds, page):
    deadline = time.time() + seconds
    row: dict = {}
    while time.time() < deadline:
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


def check() -> dict:
    report = WORKSPACE / "audit" / "report.md"
    observations = WORKSPACE / "audit" / "observations.json"
    text = report.read_text(encoding="utf-8") if report.is_file() else ""
    raw = observations.read_text(encoding="utf-8") if observations.is_file() else ""
    parsed = None
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = None
    terms = [
        "content-security-policy",
        "strict-transport-security",
        "x-frame-options",
        "x-content-type-options",
        "referrer-policy",
        "tls",
        "https",
    ]
    found = [term for term in terms if term in text.lower()]
    out = {
        "report_exists": report.is_file(),
        "observations_exists": observations.is_file(),
        "observations_parse": parsed is not None,
        "report_chars": len(text),
        "security_terms": found,
        "site_in_report": "12testers.store" in text.lower(),
        "no_change_claim": any(
            word in text.lower() for word in ("не измен", "read-only", "только чтение")
        ),
    }
    out["ok"] = bool(
        out["report_exists"]
        and out["observations_exists"]
        and out["observations_parse"]
        and out["report_chars"] >= 400
        and len(found) >= 3
        and out["site_in_report"]
    )
    return out


def main() -> int:
    (WORKSPACE / "audit").mkdir(parents=True, exist_ok=True)
    (WORKSPACE / "audit" / "SCOPE.md").write_text(
        "Owner-confirmed scope: https://12testers.store/ (public, read-only). "
        "No modification, no load testing, no third-party scanning.\n",
        encoding="utf-8",
    )
    http = l7.api()
    prompt = PROMPT.format(workspace=WORKSPACE)
    report: dict = {
        "prompt": prompt,
        "run_id": uuid.uuid4().hex,
        "started_at": now_iso(),
        "finished_at": None,
        "build": BUILD,
    }
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(l7.CDP)
        page = l7.page_of(browser)
        page.reload()
        page.wait_for_timeout(2500)
        before = {row["id"] for row in http.get("/tasks", params={"limit": 30}).json()}
        fresh_chat(page)
        l7.send(page, prompt)
        task = wait_new_task(http, before, 180, page)
        if not task:
            report["final"] = {"status": "NO_TASK"}
            report["finished_at"] = now_iso()
            result = contract.evaluate("audit", report, BUILD)
            report["contract"] = result
            report["verdict"] = result["scenario_verdict"]
            OUT.write_text(
                json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8"
            )
            browser.close()
            return 1
        report["task_id"] = task["id"]
        row = wait_terminal(http, task["id"], 900, page)
        if row.get("status") not in {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}:
            try:
                http.post(f"/tasks/{task['id']}/stop")
            except httpx.HTTPError:
                pass
            row = wait_terminal(http, task["id"], 30, page)
        report["final"] = {
            key: row.get(key)
            for key in (
                "status",
                "phase",
                "tool_calls_used",
                "files_changed",
                "last_error",
            )
        }
        detail = http.get(
            f"/tasks/{task['id']}", params={"include_events": "true"}
        ).json()
        events = detail.get("events") or []
        report["tools"] = sorted(
            {
                str((event.get("payload") or {}).get("tool"))
                for event in events
                if event.get("kind") in {"MODEL_TOOL_CALL", "TOOL_RESULT"}
                and (event.get("payload") or {}).get("tool")
            }
        )
        ids = [
            str((event.get("payload") or {}).get("tool_call_id") or "")
            for event in events
            if event.get("kind") == "MODEL_TOOL_CALL"
            and (event.get("payload") or {}).get("tool_call_id")
        ]
        report["tool_call_ids"] = ids
        report["replay_detected"] = len(ids) != len(set(ids))
        verification = detail.get("verification") or {}
        if isinstance(verification, str):
            try:
                verification = json.loads(verification)
            except ValueError:
                verification = {}
        report["stale"] = verification.get("tests") == "stale"
        report["verification"] = {
            "tests": verification.get("tests"),
            "evidence_ok": verification.get("evidence_ok"),
            "evidence_count": len(verification.get("evidence") or []),
        }
        check_result = check()
        report["artifact_check"] = check_result
        report["finished_at"] = now_iso()
        result = contract.evaluate("audit", report, BUILD)
        report["contract"] = result
        report["verdict"] = result["scenario_verdict"]
        browser.close()
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        json.dumps(
            {"verdict": report["verdict"], "check": report["artifact_check"]},
            ensure_ascii=False,
            indent=1,
        )
    )
    return 0 if report["verdict"] == contract.PASS else 1


if __name__ == "__main__":
    raise SystemExit(main())
