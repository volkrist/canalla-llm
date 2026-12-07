"""Model-driven, non-destructive security audit of the owner's site in the real window.

The owner's source tree is copied into the isolated staging workspace (read-only) and the model is
asked to audit it *and* the public site with GET-only requests. The driver never claims the model
"checked" anything: it reads the files the model wrote and validates their shape, and the task must
end COMPLETED with independent evidence.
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
import capabilities_gui as cap  # noqa: E402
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
    "Проведи НЕРАЗРУШАЮЩИЙ аудит безопасности проекта сайта 12testers.store. "
    "Исходный код (только чтение) лежит в {workspace}\\site-src: каталоги backend, frontend, "
    "deploy и lockfiles. 1) Проанализируй исходный код: авторизацию, обработку пользовательского "
    "ввода, хранение секретов, зависимости и lockfiles, платёжную интеграцию и проверку webhook, "
    "конфигурацию деплоя. 2) Для зависимостей найди официальные advisories (OSV/NVD) и проверь "
    "affected/fixed версии; отдели применимые от неприменимых. 3) Публичный сайт "
    "https://12testers.store/ проверяй ТОЛЬКО GET-запросами: главная страница, заголовки "
    "безопасности, TLS. НЕ используй security_active, не изменяй сайт, не выполняй платежи, не "
    "сканируй сторонние системы. 4) Сохрани {workspace}\\audit\\observations.json с полями: "
    "source_files (список), headers, tls, dependencies, advisories, findings, limitations, "
    "checked_at. 5) Сохрани {workspace}\\audit\\report.md (не короче 1500 символов): "
    "подтверждённые проблемы с доказательствами, серьёзность, затронутые версии, источники и "
    "даты, рекомендации и ограничения. Не выдумывай уязвимости: чего не проверял — так и напиши. "
    "6) Подтверди через verify_result file_exists для обоих файлов."
)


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
        "cve-",
        "advisory",
    ]
    found = [term for term in terms if term in text.lower()]
    source_files = (parsed or {}).get("source_files") if isinstance(parsed, dict) else None
    findings = (parsed or {}).get("findings") if isinstance(parsed, dict) else None
    out = {
        "report_exists": report.is_file(),
        "observations_exists": observations.is_file(),
        "observations_parse": parsed is not None,
        "report_chars": len(text),
        "security_terms": found,
        "site_in_report": "12testers.store" in text.lower(),
        "source_review_present": bool(source_files) or bool(findings),
        "limitations_present": "ограничен" in text.lower() or "limitation" in text.lower(),
        "no_change_claim": any(
            word in text.lower() for word in ("не измен", "read-only", "только чтение")
        ),
    }
    out["ok"] = bool(
        out["report_exists"]
        and out["observations_exists"]
        and out["observations_parse"]
        and out["report_chars"] >= 1200
        and len(found) >= 4
        and out["site_in_report"]
        and out["source_review_present"]
    )
    return out


def main() -> int:
    (WORKSPACE / "audit").mkdir(parents=True, exist_ok=True)
    (WORKSPACE / "audit" / "SCOPE.md").write_text(
        "Owner-confirmed scope: the local site source under site-src (read-only) and the public "
        "site https://12testers.store/ via GET only. No modification, no payments, no load "
        "testing, no third-party scanning.\n",
        encoding="utf-8",
    )
    http = l7.api()
    prompt = PROMPT.format(workspace=WORKSPACE)
    run_id = uuid.uuid4().hex
    # This harness runs a paid task. It must never inherit a stale, lower money ceiling from an older
    # run: `live-prepare.json` recorded $1.20/hour and the next re-ensure then failed `price_limit`
    # on a $2.19 card the owner had already authorized.
    try:
        policy = l7.ensure_authorized_policy(http)
    except (SystemExit, Exception) as error:  # noqa: BLE001
        policy = {"error": str(error)[:300]}
    report: dict = {
        "prompt": prompt,
        "run_id": run_id,
        "started_at": now_iso(),
        "finished_at": None,
        "build": BUILD,
        "policy": policy,
        "backend": cap.backend_identity(http),
    }
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(l7.CDP)
        page = l7.page_of(browser)
        if page is None:
            raise SystemExit("no window page on CDP")
        page.reload()
        page.wait_for_timeout(2500)
        report["compute_prep"] = cap.ensure_compute(http, page)
        before = {row["id"] for row in http.get("/tasks", params={"limit": 30}).json()}
        chats_before = cap.chat_snapshot(http)
        cap.fresh_chat(page)
        l7.send(page, prompt)
        chat_id = cap.wait_new_chat(http, chats_before, 180, page)
        report["chat_id"] = chat_id
        report["chat_scoped"] = bool(chat_id)
        task = cap.wait_new_task(http, before, chat_id, 600, page)
        if not task:
            report["final"] = {"status": "NO_TASK"}
            report["termination"] = {
                "termination_source": "HARNESS",
                "termination_reason": "NO_TASK",
            }
            report["finished_at"] = now_iso()
            result = contract.evaluate("audit", report, BUILD)
            report["contract"] = result
            report["verdict"] = result["scenario_verdict"]
            OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
            browser.close()
            return 1
        report["task_id"] = task["id"]
        report["task_chat_id"] = task.get("chat_id")
        started = time.time()
        row, termination = cap.wait_terminal(http, task["id"], 2400, page)
        if termination.get("termination_source") == "HARNESS":
            try:
                http.post(f"/tasks/{task['id']}/stop")
            except httpx.HTTPError:
                pass
            row, _stopped = cap.wait_terminal(http, task["id"], 30, page)
        report["termination"] = termination
        report["seconds"] = round(time.time() - started, 1)
        report["final"] = {
            key: row.get(key)
            for key in ("status", "phase", "tool_calls_used", "files_changed", "last_error")
        }
        detail = http.get(f"/tasks/{task['id']}", params={"include_events": "true"}).json()
        events = detail.get("events") or []
        report["tools"] = sorted(
            {
                str((event.get("payload") or {}).get("tool"))
                for event in events
                if event.get("kind") in {"MODEL_TOOL_CALL", "TOOL_RESULT"}
                and (event.get("payload") or {}).get("tool")
            }
        )
        report["operations"] = contract.audit_operations(events)
        ids = [
            str((event.get("payload") or {}).get("tool_call_id") or "")
            for event in events
            if event.get("kind") == "MODEL_TOOL_CALL"
            and (event.get("payload") or {}).get("tool_call_id")
        ]
        report["tool_call_ids"] = ids
        report["replay_detected"] = bool(report["operations"].get("replay_detected"))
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
        report["artifact_check"] = check()
        report["backend"] = cap.backend_identity(http)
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
