"""LEVEL 7 through the real window: real model, real kill, real resume, one completion.

Chain proved, every assertion read back from the product's own API:
a real Qwen starts a task in the real desktop window and writes real files through the host loop;
the owned backend process is killed (a different PID serves afterwards, the log rotates); the
window brings a backend back on the same data root and adopts the same Pod; the same task id is
resumed; after that resume the model produces new responses and new tool results; the tests pass;
verification has evidence; exactly one COMPLETED exists.

Capacity is watched read-only first: the flow starts only while a compatible card is actually
bookable, and a task that ends in a capacity conclusion is retried only as a new user request.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

import scenario_contract as contract

API = "http://127.0.0.1:8000"
CDP = "http://127.0.0.1:9243"
HERE = Path(__file__).resolve().parent
STAGE = Path(__file__).resolve().parents[1] / "staging"
REPO = HERE.parents[2]
BUILD = contract.load_build(
    REPO, Path(os.environ.get("TEMP", "")) / "canalla-127-stage" / "alex-llm.exe"
)
EMAIL = "staging-owner-127@example.com"
PASSWORD = "stage-password-127"
# The owner's final authorization of 26 Nov 2026: at most $2.19/hour, one Pod, and the real
# balance is the only cumulative limit. There is deliberately **no** separate acceptance session
# cap: the $2/$3/$5/$7/$8.50 caps were cancelled, and a long task must not be stopped by a test
# constant. The technical maximum is used, so the Gateway's balance/one-Pod rules and the
# independent watchdog are the real limits.
AUTHORIZED_MAX_HOURLY = Decimal("2.19")
AUTHORIZED_SESSION_BUDGET = Decimal("1000")
PROMPT = (
    "Создай в workspace проект ledger: файл ledger.py с классом Ledger и файл "
    "test_ledger.py с pytest-тестом. Запусти pytest, исправь найденные ошибки и покажи результат."
)


def api(timeout_s: float = 90) -> httpx.Client:
    """A logged-in client, tolerating a backend that is still coming back.

    After the forced kill the owned backend is replaced by the desktop. ``/health`` can answer from
    the process that is already dying, so the very next login may hit a closed port; aborting the
    whole proof on that race loses a real run (it did on 26 Nov). Retrying inside a bound keeps the
    assertion honest — the client only exists once a backend actually answered a login.
    """
    deadline = time.time() + timeout_s
    last: str = "no attempt"
    while time.time() < deadline:
        try:
            http = httpx.Client(base_url=API, timeout=40)
            response = http.post(
                "/auth/login", json={"email": EMAIL, "password": PASSWORD}
            )
            response.raise_for_status()
            token = response.json()["access_token"]
            http.headers["Authorization"] = f"Bearer {token}"
            return http
        except (httpx.HTTPError, KeyError, ValueError) as error:
            last = f"{type(error).__name__}: {error}"[:200]
            time.sleep(2)
    raise SystemExit(f"api_unavailable: {last}")


def healthy(timeout: float = 3.0) -> bool:
    try:
        return httpx.get(f"{API}/health", timeout=timeout).status_code == 200
    except httpx.HTTPError:
        return False


def _backend_identity(http: httpx.Client) -> dict:
    """The non-secret build identity of the sidecar that answered."""
    try:
        payload = http.get("/health").json()
    except (httpx.HTTPError, ValueError):
        return {}
    return dict(payload.get("build") or {})


def wait_health(seconds: int) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if healthy():
            return True
        time.sleep(2)
    return False


def listener_pid() -> int | None:
    out = subprocess.run(
        ["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, check=False
    ).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(":8000") and parts[3] == "LISTENING":
            return int(parts[4])
    return None


def pid_alive(pid: int) -> bool:
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return str(pid) in out


def get_json(
    http: httpx.Client,
    path: str,
    *,
    params: dict | None = None,
    tries: int = 20,
    pause: float = 3.0,
):
    """A read that tolerates the backend being replaced under it.

    The harness itself kills the owned backend mid-run, and the product's own watchdog may restart
    it too. A single unguarded GET in that window used to abort the whole proof with ConnectError
    (26 Nov 2026, mid-kill), losing a paid attempt. Reads therefore retry; a real refusal still
    surfaces once the bounded attempts are spent.
    """
    last: Exception | None = None
    for _ in range(tries):
        try:
            return http.get(path, params=params).json()
        except (httpx.HTTPError, ValueError) as error:
            last = error
            time.sleep(pause)
    raise SystemExit(f"api_unavailable:{path}:{type(last).__name__}:{last}")


def pod_id(http: httpx.Client) -> str | None:
    return (
        (get_json(http, "/compute/status").get("session") or {}).get("pod_id")
    ) or None


def bookable(http: httpx.Client) -> list[dict]:
    options = http.get("/compute/options").json()["options"]
    return [
        {"name": row["name"], "rate": row["hourly_rate"]}
        for row in options
        if row["vram_gb"] >= 48 and row.get("selectable")
    ]


def capacity_ready(http: httpx.Client) -> bool:
    """Green light to send: a reachable model, a warm compute session, or a bookable card.

    `/llm/status.available` is the same question the composer asks, so a staging run whose
    inference needs no Pod (the deterministic fake model) is ready without any compute at all.
    """
    try:
        if http.get("/llm/status").json().get("available"):
            return True
    except httpx.HTTPError:
        pass
    try:
        state = http.get("/compute/status").json().get("state")
    except httpx.HTTPError:
        state = None
    if state in {"ready", "generating", "starting", "starting_pod", "loading_model"}:
        return True
    return bool(bookable(http))


def launch_window() -> None:
    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(STAGE / "launch-stage.ps1"),
            "-Live",
        ],
        capture_output=True,
        check=False,
    )


def page_of(browser):
    pages = [p for c in browser.contexts for p in c.pages if not p.is_closed()]
    return pages[0] if pages else None


def click_allow(page) -> None:
    allow = page.get_by_role("button", name="Разрешить один раз")
    if allow.count():
        try:
            allow.first.click()
        except Exception:  # noqa: BLE001 - the dialog can settle itself
            pass


def send(page, prompt: str) -> None:
    """Send one message as the user would, from a fresh chat.

    A restored chat can still show a failed prior task and swallow the new send; starting a new
    chat is what a user does and it keeps the LEVEL 7 proof on its own task.
    """
    button = page.get_by_role("button", name="New Chat")
    if button.count():
        try:
            button.first.click(force=True)
            page.wait_for_timeout(1200)
        except Exception:  # noqa: BLE001 - the composer check below is the fallback
            pass
    if not page.get_by_role("textbox", name="Сообщение", exact=True).count():
        page.reload()
        page.wait_for_timeout(4000)
    box = page.get_by_role("textbox", name="Сообщение", exact=True)
    box.fill(prompt)
    page.wait_for_timeout(700)
    button = page.get_by_role("button", name="Send", exact=True)
    if button.count() and button.first.is_enabled():
        button.first.click()
    else:
        box.press("Enter")
    page.wait_for_timeout(1500)


def finish_after_kill(http: httpx.Client, now, report: dict, task_id: str) -> int:
    """Kill the owned backend, let the window bring it back, resume, and prove the chain."""
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = page_of(browser)
        pid = listener_pid()
        report["killed_pid"] = pid
        if pid:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False
            )
        gone = False
        for _ in range(20):
            if pid and not pid_alive(pid):
                gone = True
                break
            time.sleep(0.5)
        report["old_pid_gone"] = gone
        report["backend_dead_instant"] = not healthy(1.5)
        page.screenshot(path=str(HERE / "shots" / "l7-02-killed.png"))

        restarted = wait_health(150)
        if not restarted and page is not None:
            page.reload()
            restarted = wait_health(120)
        if not restarted:
            launch_window()
            restarted = wait_health(180)
        report["backend_back"] = restarted
        report["new_pid"] = listener_pid()
        report["different_process"] = (
            bool(report["new_pid"]) and report["new_pid"] != pid
        )
        browser.close()

    if not restarted:
        report["verdict"] = "FAIL_BACKEND_DID_NOT_RETURN"
        (HERE / "level7-live.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=1, default=str),
            encoding="utf-8",
        )
        print(json.dumps(report, ensure_ascii=False, indent=1, default=str)[:2000])
        return 1

    fresh = api()
    report["backend"] = _backend_identity(fresh)
    report["pod_after_restart"] = pod_id(fresh)
    report["same_pod"] = report["pod_after_restart"] == report["pod_before_kill"]
    row = get_json(fresh, f"/tasks/{task_id}")
    report["after_restart_row"] = {
        k: row.get(k) for k in ("status", "phase", "files_changed", "tool_calls_used")
    }
    report["resume_marker"] = now()

    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = page_of(browser)
        for _ in range(20):
            if page.get_by_role("textbox", name="Сообщение", exact=True).count():
                break
            page.reload()
            page.wait_for_timeout(4000)

        chats = page.locator(".chat-item .chat-select")
        for index in range(min(chats.count(), 8)):
            try:
                chats.nth(index).click()
            except Exception:  # noqa: BLE001
                continue
            page.wait_for_timeout(2000)
            panel = page.locator("[aria-label='Статус задачи']")
            if panel.count() and "Прервано" in panel.inner_text():
                break
        resume = page.get_by_role("button", name="Resume")
        report["resume_visible"] = resume.count()
        report["resumed_from_window"] = False
        if resume.count():
            try:
                resume.first.click()
                report["resumed_from_window"] = True
                report["resume_marker"] = now()
            except Exception:  # noqa: BLE001
                pass
        page.screenshot(path=str(HERE / "shots" / "l7-03-resumed.png"))

        deadline, task = time.time() + 900, {}
        while time.time() < deadline:
            click_allow(page)
            try:
                task = fresh.get(f"/tasks/{task_id}").json()
            except httpx.HTTPError:
                time.sleep(5)
                continue
            if task.get("status") in {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}:
                break
            page.wait_for_timeout(5000)
        page.screenshot(path=str(HERE / "shots" / "l7-04-final.png"))
        browser.close()

    detail = fresh.get(f"/tasks/{task_id}", params={"include_events": "true"}).json()
    events = detail.get("events") or []
    marker = report["resume_marker"]
    after = [e for e in events if str(e.get("created_at") or "") >= marker]
    kind = lambda rows, name: [e for e in rows if e["kind"] == name]  # noqa: E731
    verification = detail.get("verification") or {}
    if isinstance(verification, str):
        try:
            verification = json.loads(verification)
        except ValueError:
            verification = {}

    report["final"] = {
        k: detail.get(k)
        for k in ("id", "status", "phase", "files_changed", "tool_calls_used")
    }
    report["verification"] = {
        "tests": verification.get("tests"),
        "evidence_ok": verification.get("evidence_ok"),
        "evidence_count": len(verification.get("evidence") or []),
    }
    report["completed_events"] = len(kind(events, "COMPLETED"))
    report["model_responses_total"] = len(kind(events, "MODEL_RESPONSE"))
    report["tool_results_total"] = len(kind(events, "TOOL_RESULT"))
    before_ids = set(
        (report.get("ledger_before_kill") or {}).get("tool_call_ids") or []
    )
    after_ids = [
        str((e.get("payload") or {}).get("tool_call_id"))
        for e in kind(after, "TOOL_RESULT")
    ]
    fresh_ids = [
        call_id for call_id in after_ids if call_id and call_id not in before_ids
    ]
    report["after_resume"] = {
        "model_responses": len(kind(after, "MODEL_RESPONSE")),
        "tool_results": len(kind(after, "TOOL_RESULT")),
        "checkpoints": len(kind(after, "CHECKPOINT_CREATED")),
        "completed": len(kind(after, "COMPLETED")),
        "verify_passed": len(kind(after, "VERIFY_PASSED")),
        # A replayed event carries the id it already had; a real new tool call cannot.
        "new_tool_call_ids": fresh_ids,
    }
    report["same_task"] = detail.get("id") == task_id
    report["mode"] = "live" if report.get("pod_before_kill") else "offline"

    checks = {
        "backend_process_killed": bool(report.get("old_pid_gone")),
        "backend_really_restarted": bool(report.get("backend_back"))
        and bool(report.get("different_process")),
        "same_task_id": bool(report["same_task"]),
        # Offline (fake model, no Pod) this is not applicable: requiring the id keeps PASS
        # reserved for a real GPU run instead of letting an empty Pod id satisfy it.
        "same_pod_adopted": bool(report.get("same_pod"))
        and bool(report.get("pod_before_kill")),
        "new_model_response_after_restart": report["after_resume"]["model_responses"]
        >= 1,
        "new_tool_result_after_restart": report["after_resume"]["tool_results"] >= 1,
        "new_tool_call_id_after_restart": bool(
            report["after_resume"]["new_tool_call_ids"]
        ),
        "tests_passed": report["verification"]["tests"] == "passed",
        "evidence_ok": report["verification"]["evidence_ok"] is True,
        "exactly_one_completed": report["completed_events"] == 1,
        "task_completed": detail.get("status") == "COMPLETED",
    }
    report["checks"] = checks
    report["final"] = {"status": detail.get("status")}
    report["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    measured = _seconds_between(report.get("started_at"), report["finished_at"])
    if measured is not None:
        report["seconds"] = measured
    # The stored PASS string is not the authority: the shared contract recomputes it from the raw
    # checks, the build binding and the product's terminal status.
    result = contract.evaluate_level7(report, BUILD)
    report["contract"] = result
    report["verdict"] = result["scenario_verdict"]
    (HERE / "level7-live.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "verdict": report["verdict"],
                "checks": checks,
                "task": task_id,
                "status": detail.get("status"),
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return 0 if report["verdict"] == contract.PASS else 1


def run_attached(http: httpx.Client, now, report: dict, task_id: str) -> int:
    """LEVEL 7 for a task the product already started (its Pod is already paid for).

    Used when capacity appears for a request that was already waiting: the same proof is taken,
    but the acquisition step is skipped instead of spending another booking.
    """
    report["attached"] = True
    report["task_id"] = task_id

    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = page_of(browser)
        deadline = time.time() + 900
        while time.time() < deadline:
            click_allow(page)
            row = http.get(f"/tasks/{task_id}").json()
            if int(row.get("files_changed") or 0) >= 2:
                break
            if row.get("status") in {"FAILED", "STOPPED", "CANCELLED"}:
                break
            page.wait_for_timeout(3000)
        row = http.get(f"/tasks/{task_id}").json()
        report["before_kill"] = {
            k: row.get(k)
            for k in (
                "status",
                "phase",
                "files_changed",
                "tool_calls_used",
                "last_error",
            )
        }
        worked = (
            int(row.get("tool_calls_used") or 0) >= 2
            or int(row.get("files_changed") or 0) >= 1
        )
        if not worked:
            report["verdict"] = "FAIL_TASK_NEVER_WROTE"
            (HERE / "level7-live.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=1, default=str),
                encoding="utf-8",
            )
            page.screenshot(path=str(HERE / "shots" / "l7-00-attach-failed.png"))
            browser.close()
            print(json.dumps(report, ensure_ascii=False, indent=1, default=str)[:2000])
            return 1
        pre = (
            get_json(http, f"/tasks/{task_id}", params={"include_events": "true"}).get(
                "events"
            )
            or []
        )
        report["events_before_kill"] = {
            kind: sum(1 for e in pre if e["kind"] == kind)
            for kind in (
                "MODEL_RESPONSE",
                "TOOL_RESULT",
                "CHECKPOINT_CREATED",
                "COMPLETED",
            )
        }
        report["pod_before_kill"] = pod_id(http)
        page.screenshot(path=str(HERE / "shots" / "l7-01-working.png"))
        browser.close()

    return finish_after_kill(http, now, report, task_id)


def _seconds_between(start: str | None, end: str | None) -> float | None:
    from datetime import timezone as _tz

    try:
        first = datetime.fromisoformat(str(start or ""))
        last = datetime.fromisoformat(str(end or ""))
    except ValueError:
        return None
    if first.tzinfo is None:
        first = first.replace(tzinfo=_tz.utc)
    if last.tzinfo is None:
        last = last.replace(tzinfo=_tz.utc)
    return round((last - first).total_seconds(), 1)


def explicit_start(http: httpx.Client) -> dict:
    """Press the product's own «Запустить AI» (an explicit Compute search) if it is off.

    A manual Stop is owner-gated: the next chat message must not silently resurrect compute. A
    harness that previously stopped a Pod therefore has to start it the same way a user does, or
    every task parks with `manual_disconnect` and zero tool calls. Direct mode only; shared mode
    raises 409 and is left to the Gateway's own prewarm.
    """
    try:
        status = http.get("/compute/status").json()
    except (httpx.HTTPError, ValueError):
        return {"state": "unknown", "started": False}
    state = str(status.get("state") or "")
    live = {
        "ready",
        "generating",
        "starting",
        "starting_pod",
        "loading_model",
        "creating",
        "searching",
        "waiting_capacity",
    }
    if state in live:
        return {"state": state, "started": False}
    prefs = status.get("preferences") or {}
    body = {
        "selection": prefs.get("selection") or "automatic",
        "strategy": prefs.get("strategy") or "balanced",
        "min_vram_gb": int(prefs.get("min_vram_gb") or 48),
        "max_hourly_price": str(prefs.get("max_hourly_price") or AUTHORIZED_MAX_HOURLY),
        "session_budget": str(prefs.get("session_budget") or AUTHORIZED_SESSION_BUDGET),
        "auto_stop_minutes": int(prefs.get("auto_stop_minutes") or 10),
        "gpu_id": prefs.get("gpu_id"),
        "auto_connect": True,
        "auto_search": True,
        "search_interval": int(prefs.get("search_interval") or 30),
        "allow_community": False,
        "wait_for_capacity": bool(prefs.get("wait_for_capacity")),
        "background_start": bool(prefs.get("background_start")),
    }
    try:
        response = http.post("/compute/search", json=body, timeout=120)
        return {
            "state": state,
            "started": response.status_code < 400,
            "status": response.status_code,
            "body": response.text[:300],
        }
    except (httpx.HTTPError, ValueError) as error:
        return {"state": state, "started": False, "error": type(error).__name__}


def ensure_authorized_policy(http: httpx.Client) -> dict:
    """Apply the owner's authorized window through the product's own preferences API.

    The run may book a card up to $2.19/hour, and the product only books inside the user's own
    ceiling. Leaving an older, lower ceiling in place would make the window fail with ``price_limit``
    for no reason; raising it beyond the authorization is not allowed. This sets it to exactly the
    authorized value and refuses to start if the product will not accept it.
    """
    current = http.get("/compute/preferences").json()
    body = {
        "selection": current.get("selection") or "automatic",
        "strategy": current.get("strategy") or "balanced",
        "min_vram_gb": max(48, int(current.get("min_vram_gb") or 48)),
        "max_hourly_price": str(AUTHORIZED_MAX_HOURLY),
        "session_budget": str(AUTHORIZED_SESSION_BUDGET),
        "auto_stop_minutes": current.get("auto_stop_minutes", 10),
        "gpu_id": current.get("gpu_id"),
        "auto_connect": bool(current.get("auto_connect")),
        "auto_search": bool(current.get("auto_search", True)),
        "search_interval": current.get("search_interval", 30),
        "allow_community": False,
        "wait_for_capacity": bool(current.get("wait_for_capacity")),
        "background_start": False,
    }
    updated = http.put("/compute/preferences", json=body).json()
    if Decimal(str(updated.get("max_hourly_price"))) != AUTHORIZED_MAX_HOURLY:
        raise SystemExit(f"policy_not_applied: {updated.get('max_hourly_price')!r}")
    return {
        "before_max_hourly_price": str(current.get("max_hourly_price")),
        "after_max_hourly_price": str(updated.get("max_hourly_price")),
        "session_budget": str(updated.get("session_budget")),
        "min_vram_gb": updated.get("min_vram_gb"),
        "allow_community": updated.get("allow_community"),
    }


def main() -> int:
    now = lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")  # noqa: E731
    http = api()
    report: dict = {
        "prompt": PROMPT,
        "started_at": now(),
        "run_id": uuid.uuid4().hex,
        "build": BUILD,
        "backend": _backend_identity(http),
    }
    attach = os.environ.get("LEVEL7_TASK_ID", "").strip()
    if attach:
        return run_attached(http, now, report, attach)

    # --- 0a. the app's own money policy is set to the authorized ceiling before any booking ------
    try:
        report["policy"] = ensure_authorized_policy(http)
    except httpx.HTTPError as error:
        raise SystemExit(f"policy_not_applied: {error}") from None
    report["explicit_start"] = explicit_start(http)

    # --- 0. one opportunistic capacity read, hard-bounded to 60 s -----------------------------
    report["capacity"] = {"waited_from": now(), "attempts": []}
    # Read-only polling is free: no Pod exists and nothing is billed. The 60-second rule bounds a
    # *paid* capacity attempt once a request is sent; waiting for a card to appear in the catalogue
    # is not that. Poll every 30 s, as the owner's directive requires, and stop after 15 minutes.
    capacity_deadline = time.time() + 900
    while time.time() < capacity_deadline:
        try:
            free = bookable(http)
        except httpx.HTTPError as error:
            free = []
            report["capacity"]["attempts"].append(
                {"at": now(), "error": str(error)[:120]}
            )
        if free:
            report["capacity"]["bookable"] = free
            break
        report["capacity"]["attempts"].append({"at": now(), "bookable": []})
        time.sleep(30)
    report["capacity"]["started_at"] = now()
    capacity_seen = bool(report["capacity"].get("bookable"))

    # --- 1. a real task from the real window ---------------------------------------------------
    # Capacity in this account appears in short windows, and a request that arrives outside one
    # ends as a capacity conclusion without creating a task. Each retry below is a *new* user
    # request driven through the real window — never an automatic loop inside the product.
    attempts: list[dict] = []
    report["attempts"] = attempts

    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = page_of(browser)
        if page is None:
            raise SystemExit("no window page on CDP")
        task = None
        for attempt in range(1, 4):
            # Use the card the outer (free, read-only) wait already saw. Re-reading a moment later
            # raced the same short capacity window and skipped an L40S that was bookable when the
            # decision was made.
            free = (
                report["capacity"].get("bookable")
                if attempt == 1 and capacity_seen
                else bookable(http)
            )
            if not free and not capacity_ready(http):
                attempts.append(
                    {"attempt": attempt, "at": now(), "skipped": "no_capacity"}
                )
                break
            attempts.append(
                {"attempt": attempt, "at": now(), "capacity": free or "ready"}
            )
            # The snapshot belongs to *this* send. Taken once before the loop, it raced a request
            # still in flight from an earlier run: that task was created after the snapshot and
            # was silently ignored, while it ran to completion and burned a paid Pod. Taken here,
            # any task that appears after this send is adopted and driven through the same proof.
            before_ids = {
                row["id"] for row in get_json(http, "/tasks", params={"limit": 30})
            }
            try:
                send(page, PROMPT)
            except Exception as error:  # noqa: BLE001 - a busy composer is an attempt, not a crash
                attempts[-1]["send_error"] = f"{type(error).__name__}: {error}"[:160]
                continue
            deadline = time.time() + 150
            while time.time() < deadline:
                click_allow(page)
                task = next(
                    (
                        r
                        for r in get_json(http, "/tasks", params={"limit": 15})
                        if r["id"] not in before_ids
                    ),
                    None,
                )
                if task:
                    break
                page.wait_for_timeout(3000)
            if task:
                attempts[-1]["task"] = task["id"]
                break
            attempts[-1]["no_task"] = True
            try:
                state = http.get("/compute/status").json()
                attempts[-1]["compute_state"] = state.get("state")
                attempts[-1]["compute_error"] = state.get("error_code")
            except (httpx.HTTPError, ValueError):
                pass
            time.sleep(30)

        if task:
            # The kill has to land while the agent is really working. `files_changed` alone is not a
            # signal: a model that writes through `run_python` leaves the counter at zero while the
            # work happens. Tool calls plus an executing task are what "in the middle of the work"
            # means here.
            # The kill is triggered by the task's own tool ledger, never by a timer: two *executed*
            # tool results with the plan still open. A late interruption leaves nothing to do after
            # the resume, and the proof needs new tool calls after the restart.
            deadline = time.time() + 780
            while time.time() < deadline:
                click_allow(page)
                detail = get_json(
                    http, f"/tasks/{task['id']}", params={"include_events": "true"}
                )
                task = {k: v for k, v in detail.items() if k != "events"}
                executed = [
                    e
                    for e in (detail.get("events") or [])
                    if e["kind"] == "TOOL_RESULT"
                    and str((e.get("payload") or {}).get("executed")) == "True"
                ]
                steps_done = sum(
                    1
                    for e in (detail.get("events") or [])
                    if e["kind"] == "STEP_COMPLETED"
                )
                steps_total = (
                    int(((detail.get("plan") or {}).get("steps") or 0))
                    if isinstance(detail.get("plan"), dict)
                    else 0
                )
                report["ledger_before_kill"] = {
                    "executed_tool_results": len(executed),
                    "steps_done": steps_done,
                    "steps_total": steps_total,
                    "tool_call_ids": [
                        str((e.get("payload") or {}).get("tool_call_id"))
                        for e in executed
                    ],
                }
                remaining_work = (
                    steps_total == 0 or steps_done < steps_total or len(executed) < 3
                )
                if len(executed) >= 2 and remaining_work:
                    break
                if detail.get("status") in {
                    "COMPLETED",
                    "STOPPED",
                    "FAILED",
                    "CANCELLED",
                }:
                    break
                page.wait_for_timeout(2500)

        if not task:
            report["verdict"] = "FAIL_NO_TASK"
            (HERE / "level7-live.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=1, default=str),
                encoding="utf-8",
            )
            print(json.dumps({"verdict": report["verdict"]}, indent=1))
            return 1
        task_id = task["id"]
        report["task_id"] = task_id
        # A freshly created task has not executed anything yet, and reading the list row once made a
        # healthy start look like a capacity conclusion. Wait (bounded) for the agent to actually
        # work or to end, and only then judge the attempt.
        deadline = time.time() + 180
        task = get_json(http, f"/tasks/{task_id}")
        while time.time() < deadline:
            if (
                int(task.get("tool_calls_used") or 0) >= 1
                or int(task.get("files_changed") or 0) >= 1
                or task.get("status") in {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}
            ):
                break
            page.wait_for_timeout(3000)
            task = get_json(http, f"/tasks/{task_id}")
        report["before_kill"] = {
            k: task.get(k)
            for k in (
                "status",
                "phase",
                "files_changed",
                "tool_calls_used",
                "last_error",
            )
        }
        worked = (
            int(task.get("tool_calls_used") or 0) >= 1
            or int(task.get("files_changed") or 0) >= 1
        )
        if not worked:
            # The product reached a capacity conclusion: this attempt spent nothing and cannot
            # produce a LEVEL 7 proof. It is recorded, not retried in a loop.
            detail = http.get(
                f"/tasks/{task_id}", params={"include_events": "true"}
            ).json()
            report["events"] = [
                {"kind": e["kind"], "payload": e.get("payload")}
                for e in (detail.get("events") or [])[:6]
            ]
            report["verdict"] = "BLOCKED_EXTERNAL_CAPACITY"
            page.screenshot(path=str(HERE / "shots" / "l7-00-no-capacity.png"))
            browser.close()
            (HERE / "level7-live.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=1, default=str),
                encoding="utf-8",
            )
            print(
                json.dumps(
                    {
                        "verdict": report["verdict"],
                        "task": task_id,
                        "error": task.get("last_error"),
                    },
                    indent=1,
                )
            )
            return 2

        pre = (
            get_json(http, f"/tasks/{task_id}", params={"include_events": "true"}).get(
                "events"
            )
            or []
        )
        report["events_before_kill"] = {
            kind: sum(1 for e in pre if e["kind"] == kind)
            for kind in (
                "MODEL_RESPONSE",
                "TOOL_RESULT",
                "CHECKPOINT_CREATED",
                "COMPLETED",
            )
        }
        report["pod_before_kill"] = pod_id(http)
        page.screenshot(path=str(HERE / "shots" / "l7-01-working.png"))

        # --- 2. the owned backend process is really killed -------------------------------------
        pid = listener_pid()
        report["killed_pid"] = pid
        stamp = STAGE.parent / "root" / "logs" / "backend.log"
        report["log_size_before"] = stamp.stat().st_size if stamp.exists() else None
        if pid:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False
            )
        gone = False
        for _ in range(15):
            if pid and not pid_alive(pid):
                gone = True
                break
            time.sleep(0.5)
        report["old_pid_gone"] = gone
        report["backend_dead_instant"] = not healthy(1.5)
        page.screenshot(path=str(HERE / "shots" / "l7-02-killed.png"))

        # --- 3. a backend comes back (the desktop owns it) -------------------------------------
        restarted = wait_health(150)
        if not restarted:
            page.reload()
            restarted = wait_health(120)
        if not restarted:
            launch_window()
            restarted = wait_health(180)
        report["backend_back"] = restarted
        report["new_pid"] = listener_pid()
        report["different_process"] = (
            bool(report["new_pid"]) and report["new_pid"] != pid
        )
        browser.close()

    if not restarted:
        report["verdict"] = "FAIL_BACKEND_DID_NOT_RETURN"
        (HERE / "level7-live.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=1, default=str),
            encoding="utf-8",
        )
        print(json.dumps(report, ensure_ascii=False, indent=1, default=str))
        return 1

    http = api()
    report["pod_after_restart"] = pod_id(http)
    report["same_pod"] = report["pod_after_restart"] == report["pod_before_kill"]
    row = get_json(http, f"/tasks/{task_id}")
    report["after_restart_row"] = {
        k: row.get(k) for k in ("status", "phase", "files_changed", "tool_calls_used")
    }
    report["resume_marker"] = now()

    # --- 4. resume the same task from the window ----------------------------------------------
    with sync_playwright() as play:
        browser = play.chromium.connect_over_cdp(CDP)
        page = page_of(browser)
        if page is None:
            launch_window()
            wait_health(120)
            browser = play.chromium.connect_over_cdp(CDP)
            page = page_of(browser)
        for _ in range(20):
            if page.get_by_role("textbox", name="Сообщение", exact=True).count():
                break
            page.reload()
            page.wait_for_timeout(4000)

        chats = page.locator(".chat-item .chat-select")
        for index in range(min(chats.count(), 8)):
            try:
                chats.nth(index).click()
            except Exception:  # noqa: BLE001
                continue
            page.wait_for_timeout(2000)
            panel = page.locator("[aria-label='Статус задачи']")
            if panel.count() and "Прервано" in panel.inner_text():
                break
        resume = page.get_by_role("button", name="Resume")
        report["resume_visible"] = resume.count()
        report["resumed_from_window"] = False
        if resume.count():
            try:
                resume.first.click()
                report["resumed_from_window"] = True
                report["resume_marker"] = now()
            except Exception:  # noqa: BLE001
                pass
        page.screenshot(path=str(HERE / "shots" / "l7-03-resumed.png"))

        deadline, task = time.time() + 900, {}
        while time.time() < deadline:
            click_allow(page)
            try:
                task = http.get(f"/tasks/{task_id}").json()
            except httpx.HTTPError:
                time.sleep(5)
                continue
            if task.get("status") in {"COMPLETED", "FAILED", "STOPPED", "CANCELLED"}:
                break
            page.wait_for_timeout(5000)
        page.screenshot(path=str(HERE / "shots" / "l7-04-final.png"))
        browser.close()

    # --- 5. prove it, from the product's own records -------------------------------------------
    detail: dict = {}
    for _ in range(
        30
    ):  # the backend can be rebooting after a stall; never lose the evidence
        try:
            detail = http.get(
                f"/tasks/{task_id}", params={"include_events": "true"}
            ).json()
            break
        except httpx.HTTPError:
            wait_health(30)
            http = api()
            time.sleep(3)
    events = detail.get("events") or []
    marker = report["resume_marker"]
    after = [e for e in events if str(e.get("created_at") or "") >= marker]
    kind = lambda rows, name: [e for e in rows if e["kind"] == name]  # noqa: E731
    verification = detail.get("verification") or {}
    if isinstance(verification, str):
        try:
            verification = json.loads(verification)
        except ValueError:
            verification = {}

    report["final"] = {
        k: detail.get(k)
        for k in ("id", "status", "phase", "files_changed", "tool_calls_used")
    }
    report["verification"] = {
        "tests": verification.get("tests"),
        "evidence_ok": verification.get("evidence_ok"),
        "evidence_count": len(verification.get("evidence") or []),
    }
    report["completed_events"] = len(kind(events, "COMPLETED"))
    report["model_responses_total"] = len(kind(events, "MODEL_RESPONSE"))
    report["tool_results_total"] = len(kind(events, "TOOL_RESULT"))
    before_ids = set(
        (report.get("ledger_before_kill") or {}).get("tool_call_ids") or []
    )
    after_ids = [
        str((e.get("payload") or {}).get("tool_call_id"))
        for e in kind(after, "TOOL_RESULT")
    ]
    fresh_ids = [
        call_id for call_id in after_ids if call_id and call_id not in before_ids
    ]
    report["after_resume"] = {
        "model_responses": len(kind(after, "MODEL_RESPONSE")),
        "tool_results": len(kind(after, "TOOL_RESULT")),
        "checkpoints": len(kind(after, "CHECKPOINT_CREATED")),
        "completed": len(kind(after, "COMPLETED")),
        "verify_passed": len(kind(after, "VERIFY_PASSED")),
        # A replayed event carries the id it already had; a real new tool call cannot.
        "new_tool_call_ids": fresh_ids,
    }
    report["same_task"] = detail.get("id") == task_id
    report["mode"] = "live" if report.get("pod_before_kill") else "offline"

    checks = {
        "backend_process_killed": bool(report.get("old_pid_gone")),
        "backend_really_restarted": bool(report.get("backend_back"))
        and bool(report.get("different_process")),
        "same_task_id": bool(report["same_task"]),
        # Offline (fake model, no Pod) this is not applicable: requiring the id keeps PASS
        # reserved for a real GPU run instead of letting an empty Pod id satisfy it.
        "same_pod_adopted": bool(report.get("same_pod"))
        and bool(report.get("pod_before_kill")),
        "new_model_response_after_restart": report["after_resume"]["model_responses"]
        >= 1,
        "new_tool_result_after_restart": report["after_resume"]["tool_results"] >= 1,
        "new_tool_call_id_after_restart": bool(
            report["after_resume"]["new_tool_call_ids"]
        ),
        "tests_passed": report["verification"]["tests"] == "passed",
        "evidence_ok": report["verification"]["evidence_ok"] is True,
        "exactly_one_completed": report["completed_events"] == 1,
        "task_completed": detail.get("status") == "COMPLETED",
    }
    report["checks"] = checks
    report["final"] = {"status": detail.get("status")}
    report["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    measured = _seconds_between(report.get("started_at"), report["finished_at"])
    if measured is not None:
        report["seconds"] = measured
    # The stored PASS string is not the authority: the shared contract recomputes it from the raw
    # checks, the build binding and the product's terminal status.
    result = contract.evaluate_level7(report, BUILD)
    report["contract"] = result
    report["verdict"] = result["scenario_verdict"]
    (HERE / "level7-live.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "verdict": report["verdict"],
                "checks": checks,
                "task": task_id,
                "status": detail.get("status"),
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return 0 if report["verdict"] == contract.PASS else 1


if __name__ == "__main__":
    sys.exit(main())
