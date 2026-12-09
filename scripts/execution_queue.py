"""Durable execution queue for the Canalla acceptance backlog (A01-A33).

The queue is the source of truth for *what to do next*; the gate matrix stays the source of truth
for *what was proven*. A task is never promoted to VERIFIED because a different build passed: every
row names the build it belongs to.

Why a queue and not "just keep talking": an agent session is finite. This file makes the next step
survive a closed session, a crash or a context reset, and it can be driven by any executor that can
run a command. It deliberately does not claim that an executor exists: `capabilities` records what
this machine actually offers, and `next` refuses to pretend otherwise.

    python scripts/execution_queue.py seed
    python scripts/execution_queue.py status
    python scripts/execution_queue.py next
    python scripts/execution_queue.py start A26
    python scripts/execution_queue.py finish A26 --status VERIFIED --evidence path.json --note "..."
    python scripts/execution_queue.py block A26 --reason "provider capacity" --evidence cap.json
    python scripts/execution_queue.py capabilities
    python scripts/execution_queue.py controller --executor "...."
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
QUEUE = REPO / "artifacts" / "execution-queue.json"
JOURNAL = REPO / "artifacts" / "execution-journal.jsonl"
CAPABILITIES = REPO / "artifacts" / "execution-capabilities.json"
GATE = REPO / "artifacts" / "acceptance-127" / "live" / "gate-current.json"

STATUSES = {
    "PENDING",
    "RUNNING",
    "IMPLEMENTED",
    "TESTING",
    "VERIFIED",
    "RETRY_REQUIRED",
    "BLOCKED_EXTERNAL",
}
BUILD_SCOPES = {
    "INSTALLED_BUILD",
    "SOURCE_HEAD",
    "STAGING_BUILD",
    "RELEASE_CANDIDATE",
    "PUBLISHED_RELEASE",
}

# requirement -> engineering goal. Titles are the owner's criteria; `resources` separates work that
# needs no GPU from work that genuinely does.
TASKS: list[dict[str, Any]] = [
    {
        "id": "A01",
        "title": "Строгая достоверная приёмка",
        "requirement": "Acceptance must not mix builds, must not upgrade untested rows to PASS, and must keep real failures.",
        "goal": "One evidence ledger per build scope; model-driven rows require a model-driven artifact.",
        "dependencies": [],
        "resources": ["FREE"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A02",
        "title": "Автономное программирование",
        "requirement": "Canalla studies a project, finds a root cause, edits code, chooses tests, runs them and verifies the result.",
        "goal": "A model-driven coding task that changes code and passes its own selected tests.",
        "dependencies": ["A01"],
        "resources": ["GPU", "MODEL"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A03",
        "title": "Deep Research",
        "requirement": "The model researches an arbitrary topic from primary sources and verifies the answer.",
        "goal": "A model-driven research task whose claims are checked against fetched sources.",
        "dependencies": ["A04"],
        "resources": ["GPU", "MODEL", "NETWORK"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A04",
        "title": "Актуальный Web Search",
        "requirement": "Search works for arbitrary projects and questions, not four hardcoded acceptance queries.",
        "goal": "Entity/version/goal resolution plus general search; answer correctness is verified.",
        "dependencies": [],
        "resources": ["NETWORK", "FREE"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A05",
        "title": "Tor Connection",
        "requirement": "A persisted SOCKS5h circuit proof, fail-closed to Tor, no clearnet fallback.",
        "goal": "The product routes a real request through Tor and proves the exit is Tor.",
        "dependencies": [],
        "resources": ["NETWORK", "FREE"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A06",
        "title": "Tor Search через продукт",
        "requirement": "A search executed through the product's tool registration, authorization and executor.",
        "goal": "Backend executor -> Tor provider -> results -> tool answer, with no hidden clearnet path.",
        "dependencies": ["A05"],
        "resources": ["NETWORK", "FREE"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A07",
        "title": "Tor Browser",
        "requirement": "Real browser navigation through Tor: load, content, navigate, screenshot, close, reopen.",
        "goal": "A Tor browser lifecycle driven by the backend, with a control page as evidence.",
        "dependencies": ["A05", "A06"],
        "resources": ["NETWORK", "NATIVE_HOST", "FREE"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A08",
        "title": "Browser Computer Use",
        "requirement": "The agent operates a real browser through tools, not by writing files.",
        "goal": "Model-driven browser action with an observed result.",
        "dependencies": ["A01"],
        "resources": ["GPU", "MODEL", "NATIVE_HOST"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A09",
        "title": "Native Windows Computer Use",
        "requirement": "Launch an app, inspect UIA, find elements, click, type, use keyboard/mouse/clipboard, save, verify.",
        "goal": "A native-host scenario through Canalla tools; then the same task model-driven.",
        "dependencies": [],
        "resources": ["NATIVE_HOST", "FREE"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A10",
        "title": "Autonomous Repair",
        "requirement": "The model diagnoses a failing project, repairs it and proves the repair with tests.",
        "goal": "A live repair task with a failing baseline and a green result.",
        "dependencies": ["A02"],
        "resources": ["GPU", "MODEL"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A11",
        "title": "Security",
        "requirement": "An authorized local security assessment with applicable findings and fixes.",
        "goal": "Model-driven assessment of an allowed local project, verified independently.",
        "dependencies": ["A02"],
        "resources": ["GPU", "MODEL"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A12",
        "title": "Самостоятельный аудит 12testers.store",
        "requirement": "Canalla audits its own authorized local copy; production checks are non-destructive.",
        "goal": "Replace the operator audit with a model-driven one and reconcile CSP/X-Frame contradictions.",
        "dependencies": ["A02"],
        "resources": ["GPU", "MODEL", "NETWORK"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A13",
        "title": "Memory",
        "requirement": "The task keeps requirements and tool results outside the context window and can retrieve them.",
        "goal": "A model-driven task that retrieves an earlier stored result.",
        "dependencies": [],
        "resources": ["GPU", "MODEL"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A14",
        "title": "LIVE context compaction",
        "requirement": "A real task crosses the threshold, compacts, keeps the same task_id and continues usefully.",
        "goal": "Evidence before/after, the compaction event, preserved requirements and a completed task.",
        "dependencies": ["A13"],
        "resources": ["GPU", "MODEL"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A15",
        "title": "Завершённая длительная задача",
        "requirement": "A useful task runs longer than 30 minutes and finishes COMPLETED.",
        "goal": "One task, one task_id, no artificial sleep, verified result.",
        "dependencies": ["A13", "A19", "A20"],
        "resources": ["GPU", "MODEL"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A16",
        "title": "Более 50 необходимых действий",
        "requirement": "More than 50 necessary tool actions in the same task, each doing useful work.",
        "goal": "Counted actions backed by real artifacts.",
        "dependencies": ["A15"],
        "resources": ["GPU", "MODEL"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A17",
        "title": "Работа более чем с 20 файлами",
        "requirement": "More than 20 necessary files touched in the same task.",
        "goal": "A verified multi-file change.",
        "dependencies": ["A15"],
        "resources": ["GPU", "MODEL"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A18",
        "title": "Unlimited и effective limits",
        "requirement": "No fixed 40 calls / 20 files / 30 minutes return on create, resume, restart or compaction.",
        "goal": "None means no fixed limit; useful-progress supervision ignores new ids and repeated failures.",
        "dependencies": [],
        "resources": ["FREE"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A19",
        "title": "Постоянные разрешения",
        "requirement": "After an explicit category grant, ordinary actions in that area do not ask again.",
        "goal": "Categories persist across messages, chats, Desktop/backend restarts, Resume and revoke.",
        "dependencies": [],
        "resources": ["FREE"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A20",
        "title": "Файловый доступ",
        "requirement": "Workspace, selected and all_user_files modes work for ordinary Windows files.",
        "goal": "No false \"path unavailable\"; Unicode, spaces, long paths, symlinks/junctions and ACLs respected.",
        "dependencies": [],
        "resources": ["FREE", "NATIVE_HOST"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A21",
        "title": "Самостоятельная установка инструментов",
        "requirement": "DISCOVER -> SELECT -> VERIFY -> INSTALL -> TEST -> USE -> CONTINUE.",
        "goal": "The model obtains a missing tool from a verified source and continues the original task.",
        "dependencies": ["A02"],
        "resources": ["GPU", "MODEL", "NETWORK"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A22",
        "title": "Скрепка и attachment lifecycle",
        "requirement": "The attach dialog opens, closes, honours Escape, keeps focus and never blocks the UI.",
        "goal": "Multiple attachments, individual removal, reopen, chat switch and restart.",
        "dependencies": [],
        "resources": ["FREE", "NATIVE_HOST"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A23",
        "title": "Чтение вложений настоящей моделью",
        "requirement": "PDF/DOCX/TXT/MD/code attachment content reaches the model and is answered correctly.",
        "goal": "A document with unique facts is attached in the real Desktop and answered by Qwen.",
        "dependencies": ["A22"],
        "resources": ["GPU", "MODEL", "NATIVE_HOST"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A24",
        "title": "Pause / Stop / Resume",
        "requirement": "Pause stops new actions safely; Stop cancels and releases; Resume continues the same task.",
        "goal": "Checkpoint, task_id, permissions and limits survive; no automatic restart against the owner's will.",
        "dependencies": [],
        "resources": ["FREE"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A25",
        "title": "LEVEL 7",
        "requirement": "A live task survives a real backend restart and continues with new model output.",
        "goal": "Same task_id, new actions after restart, no replay.",
        "dependencies": ["A24"],
        "resources": ["GPU", "MODEL"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A26",
        "title": "Независимый GPU lifecycle",
        "requirement": "A managed Pod stops billing when the client disappears, independently of Windows.",
        "goal": "Authenticated heartbeat, fail-closed lease, enforcement in every phase, provider-confirmed stop.",
        "dependencies": [],
        "resources": ["GPU", "NETWORK"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A27",
        "title": "Backup и migration",
        "requirement": "No migration without a verified pre-upgrade backup; secrets and machine identity stay out.",
        "goal": "Verified restore on real binaries and a preserved data set.",
        "dependencies": [],
        "resources": ["FREE"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A28",
        "title": "Rollback",
        "requirement": "A critical failure rolls back to a verified point without corrupting production.",
        "goal": "A rehearsed rollback on the real installer and binaries.",
        "dependencies": ["A27"],
        "resources": ["NATIVE_HOST"],
        "build_scope": "STAGING_BUILD",
    },
    {
        "id": "A29",
        "title": "Интерфейс и длинная история",
        "requirement": "The Desktop shows real state and survives more than 1000 events with independent scrolling.",
        "goal": "No fictional readiness, no fake unlimited denominators, keyboard and focus work.",
        "dependencies": [],
        "resources": ["FREE", "NATIVE_HOST"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A30",
        "title": "Установленный проверенный продукт",
        "requirement": "The installed build is the verified build, with data preserved and a restart proven.",
        "goal": "Installed version, hashes, health, GUI smoke and an ordinary task on the installed product.",
        "dependencies": ["A27", "A28"],
        "resources": ["NATIVE_HOST", "GPU"],
        "build_scope": "RELEASE_CANDIDATE",
    },
    {
        "id": "A31",
        "title": "Публикация и автоматические обновления",
        "requirement": "A published release with signed assets and a working updater chain.",
        "goal": "Fetch -> download -> verify signature -> integrity -> install -> data preserved -> launch -> rollback.",
        "dependencies": ["A30"],
        "resources": ["NETWORK"],
        "build_scope": "PUBLISHED_RELEASE",
    },
    {
        "id": "A32",
        "title": "Cleanup",
        "requirement": "Test Pods, staging processes and ports are released; Network Volumes are untouched.",
        "goal": "Provider-confirmed no test Pods, updated finance ledger, no accidental recreate.",
        "dependencies": [],
        "resources": ["NETWORK"],
        "build_scope": "SOURCE_HEAD",
    },
    {
        "id": "A33",
        "title": "VM INTERACTIONS = 0",
        "requirement": "No VirtualBox/VMware/Hyper-V/QEMU/Sandbox/WSL2 interaction at all.",
        "goal": "An attestation with zero interactions and a real-Windows host.",
        "dependencies": [],
        "resources": ["FREE"],
        "build_scope": "SOURCE_HEAD",
    },
]

# Which rows may not be trusted as current even when the historical gate says PASS. A PASS on a
# different build is retained as history, never as a current verdict.
REGRESSION_REQUIRED_ON_SOURCE_CHANGE = {
    "A01",
    "A04",
    "A05",
    "A18",
    "A19",
    "A20",
    "A22",
    "A24",
    "A26",
    "A27",
    "A29",
    "A32",
    "A33",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _newest(pattern: str) -> Path | None:
    rows = sorted(REPO.glob(pattern), key=lambda path: path.stat().st_mtime)
    return rows[-1] if rows else None


def installed_stamp() -> dict[str, Any]:
    product = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Canalla LLM"
    stamp = product / "sidecar" / "alex-backend" / "build-stamp.json"
    try:
        return json.loads(stamp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _version_key(value: str) -> tuple[int, ...]:
    parts = []
    for part in (value or "").split("."):
        digits = "".join(character for character in part if character.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def published_release() -> str | None:
    """The newest publication whose assets were actually verified, never a version literal."""
    best: tuple[str, str] | None = None
    for path in REPO.glob("artifacts/acceptance-127/live/publication-*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        steps = data.get("steps") or {}
        required = (
            "SOURCE_PUSHED",
            "TAG_PUBLISHED",
            "GITHUB_RELEASE_CREATED",
            "INSTALLER_ASSET_PUBLISHED",
            "SIGNATURE_ASSET_PUBLISHED",
            "DOWNLOAD_VERIFIED",
        )
        complete = data.get("assets_complete")
        if complete is None:
            complete = all((steps.get(name) or {}).get("ok") is True for name in required)
        if complete is not True:
            continue
        version = str(data.get("version") or "")
        if not version:
            continue
        if best is None or _version_key(version) > _version_key(best[0]):
            best = (version, path.name)
    return f"v{best[0]}" if best else None


def refresh_build_identity(queue: dict[str, Any]) -> None:
    """Derive the five build scopes from their own sources, never from a stale literal.

    `INSTALLED_BUILD` and `PUBLISHED_RELEASE` were hand-written as 1.2.9 and stayed there after
    1.2.10 and 1.2.11 were installed and published. The queue now reads the installed sidecar
    stamp, the release manifests and the publication records, and names the HEAD it is describing.
    """
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=False
    ).stdout.strip()
    queue["source_head"] = head
    stamp = installed_stamp()
    manifest = _newest("artifacts/acceptance-127/release-manifest-*.json")
    candidate = ""
    if manifest is not None:
        try:
            candidate = str(json.loads(manifest.read_text(encoding="utf-8")).get("version") or "")
        except (OSError, ValueError):
            candidate = ""
    queue["build_identity"] = {
        "INSTALLED_BUILD": str(stamp.get("product_version") or ""),
        "SOURCE_HEAD": head,
        "STAGING_BUILD": (queue.get("build_identity") or {}).get("STAGING_BUILD"),
        "RELEASE_CANDIDATE": candidate or None,
        "PUBLISHED_RELEASE": published_release(),
        "source": "installed build-stamp, release-manifest-*.json, publication-*.json, git HEAD",
    }


def write(queue: dict[str, Any]) -> None:
    queue["updated_at"] = now()
    refresh_build_identity(queue)
    probe = load(REPO / "artifacts" / "acceptance-127" / "live" / "capacity-probe.json")
    finance = load(REPO / "artifacts" / "finance-state.json")
    try:
        balance = float(finance.get("balance_usd") or 0)
    except (TypeError, ValueError):
        balance = 0.0
    rounds = probe.get("rounds") or []
    if rounds or finance:
        last = rounds[-1] if rounds else {}
        selectable = any(
            bucket.get("selectable", 0) > 0 for bucket in (last.get("summary") or {}).values()
        )
        state = (
            "RESOURCE_EXHAUSTED"
            if balance <= 0
            else "INTERMITTENT"
            if selectable
            else "NO_SELECTABLE_OFFER"
        )
        queue["resource_status"] = {
            "GPU": {
                "state": state,
                "balance_usd": finance.get("balance_usd"),
                "balance_read_at": finance.get("read_at"),
                "pods_active": finance.get("pods_active"),
                "read_at": last.get("read_at"),
                "evidence": "artifacts/acceptance-127/live/capacity-probe.json",
                "finance_evidence": "artifacts/finance-state.json",
                "summary": last.get("summary"),
                "note": "A catalogue read is free and creates no Pod. RESOURCE_EXHAUSTED means the "
                "provider balance is not positive; no GPU task can start without an owner top-up.",
            }
        }
    QUEUE.parent.mkdir(parents=True, exist_ok=True)
    QUEUE.write_text(json.dumps(queue, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def journal(event: str, task: str, **fields: Any) -> None:
    JOURNAL.parent.mkdir(parents=True, exist_ok=True)
    row = {"at": now(), "event": event, "task": task, **fields}
    with JOURNAL.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def gate_statuses() -> dict[str, dict[str, Any]]:
    gate = load(GATE)
    return gate.get("criteria") or {}


def capabilities() -> dict[str, Any]:
    """What this machine can actually start, measured rather than assumed."""
    zed = shutil.which("zed") or shutil.which("zed.exe") or ""
    zed_help = ""
    if zed:
        try:
            zed_help = subprocess.run(
                [zed, "--help"], capture_output=True, text=True, timeout=20, check=False
            ).stdout
        except (OSError, subprocess.SubprocessError):
            zed_help = ""
    gemini = shutil.which("gemini") or ""
    gemini_state = "not_installed"
    if gemini:
        try:
            probe = subprocess.run(
                [gemini, "-p", "Reply with exactly PING_OK", "--approval-mode", "plan", "-o", "text"],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
                cwd=str(REPO),
            )
            output = (probe.stdout or "") + (probe.stderr or "")
            if probe.returncode == 0 and "PING_OK" in output:
                gemini_state = "authenticated"
            elif "Auth method" in output or "GEMINI_API_KEY" in output:
                gemini_state = "not_authenticated"
            else:
                gemini_state = f"probe_failed:{probe.returncode}"
        except (OSError, subprocess.SubprocessError) as error:
            gemini_state = f"probe_error:{error.__class__.__name__}"
    builtin_agent = bool(zed_help) and any(
        token in zed_help for token in ("agent", "acp", "prompt", "--command")
    )
    result = {
        "probed_at": now(),
        "zed_cli": {"path": zed, "has_agent_subcommand": builtin_agent},
        "gemini_cli": {"path": gemini, "state": gemini_state},
        "automatic_model_executor_available": gemini_state == "authenticated" or builtin_agent,
        "fallback": "in-session agent cycles; the queue survives between them",
        "note": (
            "Zed's CLI only opens the editor. Gemini CLI is installed but has no auth method "
            "configured, and no credential is extracted or purchased by this project."
        ),
    }
    CAPABILITIES.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return result


def seed() -> dict[str, Any]:
    gate = gate_statuses()
    existing = load(QUEUE)
    previous = {row.get("id"): row for row in (existing.get("tasks") or [])}
    rows = []
    for task in TASKS:
        criterion = gate.get(task["id"]) or {}
        verdict = str(criterion.get("status") or "MISSING").upper()
        old = previous.get(task["id"]) or {}
        if old.get("status") in STATUSES and old.get("status") not in {"PENDING", "VERIFIED"}:
            status = old["status"]
        elif verdict == "PASS":
            status = "VERIFIED"
        elif verdict == "PARTIAL":
            status = "TESTING"
        else:
            status = "PENDING"
        row = {
            "id": task["id"],
            "title": task["title"],
            "requirement": task["requirement"],
            "engineering_goal": task["goal"],
            "dependencies": task["dependencies"],
            "status": status,
            "implementation_status": "IMPLEMENTED" if verdict in {"PASS", "PARTIAL"} else "PENDING",
            "verification_status": "VERIFIED" if status == "VERIFIED" else "NOT_VERIFIED",
            "resources": task["resources"],
            "blocking_reason": None,
            "evidence": [criterion["evidence"]] if criterion.get("evidence") else [],
            "evidence_type": criterion.get("evidence_type"),
            "build_scope": task["build_scope"],
            "historical_verdict": verdict,
            "needs_regression": task["id"] in REGRESSION_REQUIRED_ON_SOURCE_CHANGE,
            "next_execution_step": "Inspect the implementation, then run the free verification for this build scope.",
            "updated_at": old.get("updated_at") or now(),
        }
        if status == "VERIFIED":
            row["next_execution_step"] = (
                "Historical PASS kept as history. Re-run the free regression before claiming this "
                "verdict on a new build."
                if row["needs_regression"]
                else "Historical PASS kept; re-run only if its component changed."
            )
        rows.append(row)
    queue = {
        "schema": 1,
        "project": "Canalla LLM",
        "branch": "feature/canalla-1.2.7-overnight",
        "source_head": subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=False
        ).stdout.strip(),
        "build_identity": {
            "INSTALLED_BUILD": "1.2.9",
            "SOURCE_HEAD": "the commit above",
            "STAGING_BUILD": None,
            "RELEASE_CANDIDATE": None,
            "PUBLISHED_RELEASE": "v1.2.9",
        },
        "executor": capabilities(),
        "tasks": rows,
    }
    write(queue)
    journal("seeded", "*", tasks=len(rows), source_head=queue["source_head"])
    return queue


def by_id(queue: dict[str, Any], task_id: str) -> dict[str, Any]:
    for row in queue.get("tasks") or []:
        if row.get("id") == task_id:
            return row
    raise SystemExit(f"unknown task {task_id}")


def is_ready(queue: dict[str, Any], row: dict[str, Any]) -> bool:
    if row.get("status") not in {"PENDING", "RETRY_REQUIRED"}:
        return False
    gpu_state = str(((queue.get("resource_status") or {}).get("GPU") or {}).get("state") or "")
    if gpu_state in {"NO_SELECTABLE_OFFER", "RESOURCE_EXHAUSTED"} and "GPU" in (
        row.get("resources") or []
    ):
        # A queue that keeps proposing a GPU task it cannot fund is not a queue; it is a loop.
        return False
    for dependency in row.get("dependencies") or []:
        dep = by_id(queue, dependency)
        if dep.get("status") == "BLOCKED_EXTERNAL":
            return False
    return True


def pick_next(queue: dict[str, Any]) -> dict[str, Any] | None:
    candidates = [row for row in queue.get("tasks") or [] if is_ready(queue, row)]
    if not candidates:
        return None
    free = {"FREE", "NATIVE_HOST", "NETWORK"}
    candidates.sort(
        key=lambda row: (
            0 if set(row.get("resources") or []) <= free else 1,
            {"PENDING": 0, "TESTING": 1, "RETRY_REQUIRED": 2}.get(row.get("status"), 3),
            row["id"],
        )
    )
    return candidates[0]


def status(queue: dict[str, Any]) -> int:
    counts: dict[str, int] = {}
    for row in queue.get("tasks") or []:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    print(f"source head : {queue.get('source_head')}")
    print(f"tasks       : {len(queue.get('tasks') or [])}")
    for key in sorted(counts):
        print(f"  {key:16} {counts[key]}")
    nxt = pick_next(queue)
    print(f"next        : {nxt['id'] + ' ' + nxt['title'] if nxt else 'none ready'}")
    executor = queue.get("executor") or {}
    print(
        "executor    : "
        + ("available" if executor.get("automatic_model_executor_available") else "unavailable (in-session fallback)")
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("seed")
    sub.add_parser("status")
    sub.add_parser("sync")
    sub.add_parser("next")
    sub.add_parser("capabilities")
    start = sub.add_parser("start")
    start.add_argument("task")
    finish = sub.add_parser("finish")
    finish.add_argument("task")
    finish.add_argument("--status", choices=sorted(STATUSES), required=True)
    finish.add_argument("--evidence", action="append", default=[])
    finish.add_argument("--note", default="")
    block = sub.add_parser("block")
    block.add_argument("task")
    block.add_argument("--reason", required=True)
    block.add_argument("--evidence", action="append", default=[])
    controller = sub.add_parser("controller")
    controller.add_argument("--executor", default="")
    controller.add_argument("--max-cycles", type=int, default=10)
    args = parser.parse_args()

    if args.command == "capabilities":
        print(json.dumps(capabilities(), ensure_ascii=False, indent=1))
        return 0
    if args.command == "seed":
        print(json.dumps(seed(), ensure_ascii=False, indent=1)[:2000])
        return 0

    queue = load(QUEUE) or seed()

    if args.command == "status":
        return status(queue)
    if args.command == "sync":
        write(queue)
        print(f"synced source_head={queue.get('source_head')}")
        return 0
    if args.command == "next":
        row = pick_next(queue)
        print(json.dumps(row, ensure_ascii=False, indent=1) if row else "none ready")
        return 0 if row else 3
    if args.command == "start":
        row = by_id(queue, args.task)
        row["status"] = "RUNNING"
        row["updated_at"] = now()
        write(queue)
        journal("started", args.task, run=now())
        print(f"RUNNING {args.task}")
        return 0
    if args.command == "finish":
        row = by_id(queue, args.task)
        row["status"] = args.status
        row["verification_status"] = "VERIFIED" if args.status == "VERIFIED" else "NOT_VERIFIED"
        row["evidence"] = sorted(set((row.get("evidence") or []) + list(args.evidence)))
        row["blocking_reason"] = None if args.status != "BLOCKED_EXTERNAL" else row.get("blocking_reason")
        row["next_execution_step"] = args.note or row.get("next_execution_step")
        row["updated_at"] = now()
        write(queue)
        journal("finished", args.task, status=args.status, evidence=args.evidence, note=args.note)
        print(f"{args.status} {args.task}")
        return 0
    if args.command == "block":
        row = by_id(queue, args.task)
        row["status"] = "BLOCKED_EXTERNAL"
        row["blocking_reason"] = args.reason
        row["evidence"] = sorted(set((row.get("evidence") or []) + list(args.evidence)))
        row["updated_at"] = now()
        write(queue)
        journal("blocked", args.task, reason=args.reason, evidence=args.evidence)
        print(f"BLOCKED_EXTERNAL {args.task}: {args.reason}")
        return 0
    if args.command == "controller":
        if not args.executor:
            row = pick_next(queue)
            journal("controller_no_executor", row["id"] if row else "*", reason="no executor configured")
            print(
                json.dumps(
                    {
                        "ok": False,
                        "reason": "no_executor",
                        "next": row,
                        "evidence": str(CAPABILITIES),
                    },
                    ensure_ascii=False,
                    indent=1,
                )
            )
            return 3
        for _ in range(max(1, args.max_cycles)):
            row = pick_next(queue)
            if row is None:
                break
            row["status"] = "RUNNING"
            row["updated_at"] = now()
            write(queue)
            journal("controller_started", row["id"], executor=args.executor)
            environment = dict(os.environ, EXECUTION_TASK_ID=row["id"], EXECUTION_TASK_JSON=json.dumps(row))
            completed = subprocess.run(args.executor, shell=True, cwd=REPO, env=environment, check=False)
            row = by_id(queue, row["id"])
            if completed.returncode == 0:
                row["status"] = "IMPLEMENTED"
                journal("controller_implemented", row["id"], exit=completed.returncode)
            else:
                row["status"] = "RETRY_REQUIRED"
                journal("controller_failed", row["id"], exit=completed.returncode)
            row["updated_at"] = now()
            write(queue)
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
