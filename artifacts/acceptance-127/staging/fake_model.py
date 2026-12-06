"""Deterministic OpenAI-compatible inference for the desktop staging run.

Only inference is fake. Everything else in the staging window is the real product: the Tauri host,
the packaged backend, its SQLite, the task controller, the tools, the checkpoint and the verifier.

The project branch is *transcript-driven*: the next action is derived from the tool calls and their
results already present in the conversation, so it does not matter how many planning calls the
controller makes before each step, and a restarted backend continues exactly where it was.

    GET  /v1/models
    POST /v1/chat/completions     (stream and non-stream)
"""

from __future__ import annotations

import json
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WORKSPACE: Path | None = None

APP = '''"""TaskDesk — a tiny task service used to stage the autonomous loop."""

from __future__ import annotations

import sqlite3
from pathlib import Path

DB = Path(__file__).with_name("taskdesk.db")


def connect() -> sqlite3.Connection:
    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row
    connection.execute(
        "CREATE TABLE IF NOT EXISTS tasks ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0)"
    )
    return connection


def add_task(title: str) -> int:
    with connect() as connection:
        cursor = connection.execute("INSERT INTO tasks (title) VALUES (?)", (title,))
        return int(cursor.lastrowid)


def list_tasks() -> list[dict]:
    with connect() as connection:
        rows = connection.execute("SELECT id, title, done FROM tasks ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def complete(task_id: int) -> bool:
    with connect() as connection:
        cursor = connection.execute("UPDATE tasks SET done = 1 WHERE id = ?", (task_id,))
        return cursor.rowcount > 0
'''

TEST = '''from app.database import add_task, complete, list_tasks


def test_add_and_list(tmp_path, monkeypatch):
    monkeypatch.setattr("app.database.DB", tmp_path / "tasks.db")
    assert list_tasks() == []
    first = add_task("write the report")
    second = add_task("ship the release")
    rows = list_tasks()
    assert [row["id"] for row in rows] == [first, second]
    assert rows[0]["title"] == "write the report"


def test_complete(tmp_path, monkeypatch):
    monkeypatch.setattr("app.database.DB", tmp_path / "tasks.db")
    task_id = add_task("one")
    assert complete(task_id) is True
    assert list_tasks()[0]["done"] == 1
    assert complete(9999) is False
'''

INIT = '"""TaskDesk application package."""\n'

README = """# TaskDesk

A minimal task service: `app/database.py` holds the SQLite store, `tests/` proves it.

    python -m pytest -q
"""

DEMO = """## Демонстрационный ответ

Это детерминированный ответ стенда: настоящие здесь окно, backend, SQLite и инструменты,
а не текст.

```python
def greet(name: str) -> str:
    return f"Привет, {name}!"
```

1. сообщение доставлено в backend;
2. ответ пришёл потоком;
3. история сохранена в базе.
"""

TASK_RE = re.compile(r"taskdesk|создай приложение|create an application", re.I)
LONG_RE = re.compile(r"long_task|long task", re.I)
LONG_FILES = 45
LONG_UNIT = '''"""Unit {index} of the long-run scenario."""


def value_{index}() -> int:
    return {index}
'''


def transcript(request: dict) -> str:
    parts: list[str] = []
    for message in request.get("messages") or []:
        content = message.get("content")
        if isinstance(content, str):
            parts.append(content)
        for call in message.get("tool_calls") or []:
            parts.append(json.dumps(call, ensure_ascii=False))
    return "\n".join(parts)


def has(text: str, needle: str) -> bool:
    return needle.lower() in text.lower()


def _norm(path: object) -> str:
    return str(path or "").replace("\\", "/").rstrip("/").lower()


def history(request: dict) -> tuple[set[str], set[str], bool, bool, bool, str]:
    """What the conversation already did, read structurally.

    Arguments arrive as a JSON string inside the message, so a substring search over the raw text
    does not see the path the way the tool did — the `"` and `\\` are escaped again. Parsing the
    call is the only reliable way to know whether a directory or file has been handled, and getting
    this wrong is what made the staging model ask for the same directory forever.
    """
    created: set[str] = set()
    written: set[str] = set()
    ran_pytest = False
    slept = False
    verified = False
    outputs: list[str] = []
    for message in request.get("messages") or []:
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            name = str(function.get("name") or "")
            raw = function.get("arguments")
            try:
                args = json.loads(raw) if isinstance(raw, str) else (raw or {})
            except ValueError:
                args = {}
            if name == "create_directory":
                created.add(_norm(args.get("path")))
            elif name == "write_file":
                written.add(_norm(args.get("path")))
            elif name == "run_python":
                argv = " ".join(str(item) for item in (args.get("argv") or []))
                if "pytest" in argv:
                    ran_pytest = True
                if "time.sleep" in argv:
                    slept = True
            elif name == "verify_result":
                verified = True
        if message.get("role") == "tool" and isinstance(message.get("content"), str):
            outputs.append(message["content"])
    return created, written, ran_pytest, slept, verified, "\n".join(outputs)


def next_action(request: dict) -> tuple[str, dict] | None:
    root = WORKSPACE or Path(".")
    text = transcript(request)
    if LONG_RE.search(text):
        return long_action(request)
    base = root / "taskdesk"
    created, written, ran_pytest, slept, verified, outputs = history(request)
    files = {
        "app/__init__.py": INIT,
        "app/database.py": APP,
        "tests/test_database.py": TEST,
        "README.md": README,
    }
    # 1. Directories, in the order the project needs them.
    for folder in (base, base / "app", base / "tests"):
        if _norm(folder) not in created:
            return "create_directory", {"path": str(folder)}
    # 2. Sources: each file is written once; the transcript is the record of what was written.
    for rel, content in files.items():
        target = base / rel
        if _norm(target) not in written:
            return "write_file", {"path": str(target), "content": content}
    # 3. A deliberate pause the recovery scenario can interrupt: a real tool call that holds the
    # task in EXECUTING long enough for the backend to be killed while it is genuinely working.
    if not slept:
        return (
            "run_python",
            {
                "argv": ["-c", "import time; time.sleep(20)"],
                "cwd": str(base),
                "purpose": "hold the task open for the recovery scenario",
                "timeout_seconds": 60,
            },
        )
    # 4. The project's own tests, run where the tests live.
    if not ran_pytest and "test session starts" not in outputs and "no tests ran" not in outputs:
        return (
            "run_python",
            {
                "argv": ["-m", "pytest", "-q"],
                "cwd": str(base),
                "purpose": "run the project's own tests",
                "timeout_seconds": 120,
            },
        )
    # 5. The controller owes an independent check; no write may follow it.
    if not verified:
        return (
            "verify_result",
            {
                "checks": [
                    {"kind": "file_exists", "target": str(base / "app" / "database.py")},
                    {"kind": "file_exists", "target": str(base / "tests" / "test_database.py")},
                ],
                "purpose": "independent verification of the produced project",
            },
        )
    return None


FINAL = (
    "TaskDesk создан: исходники записаны, тесты проекта прошли, независимая проверка выполнена."
)


def long_action(request: dict) -> tuple[str, dict] | None:
    """A long but finite task: one directory, 45 files, one verification.

    It exists to prove the product no longer stops at 40 tool calls or 20 files. It is a
    regression driver, not a claim of model-driven autonomy.
    """
    root = WORKSPACE or Path(".")
    base = root / "longtask"
    created, written, _ran, _slept, verified, _outputs = history(request)
    # After a context compaction the transcript is a summary, not the tool calls. A real model
    # reads the "FILES CHANGED" section and continues; this deterministic one does the same, so
    # the regression measures the product and not the staging model's memory.
    for match in re.findall(r"([A-Za-z]:[^\n\r]*?unit_\d{2}\.py)", transcript(request)):
        written.add(_norm(match))
    if _norm(base) not in created:
        return "create_directory", {"path": str(base)}
    for index in range(LONG_FILES):
        target = base / f"unit_{index:02d}.py"
        if _norm(target) not in written:
            return "write_file", {
                "path": str(target),
                "content": LONG_UNIT.format(index=index),
            }
    if not verified:
        return (
            "verify_result",
            {
                "checks": [
                    {"kind": "file_exists", "target": str(base / "unit_00.py")},
                    {"kind": "file_exists", "target": str(base / f"unit_{LONG_FILES - 1:02d}.py")},
                ],
                "purpose": "verify the long run produced the files it claims",
            },
        )
    return None


LONG_FINAL = "Длинная задача завершена: все файлы записаны и проверены."


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003 - quiet server
        return

    def _json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _sse(self, text: str) -> None:
        chunks = [text[index : index + 24] for index in range(0, len(text), 24)] or [""]
        lines: list[str] = []
        for chunk in chunks:
            payload = {"choices": [{"delta": {"content": chunk}, "index": 0}]}
            lines.append("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n")
            time.sleep(0.03)
        lines.append("data: [DONE]\n\n")
        body = "".join(lines).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path.rstrip("/") in {"/v1/models", "/models"}:
            self._json({"object": "list", "data": [{"id": "fake-qwen", "object": "model"}]})
            return
        self._json({"error": "not_found"}, 404)

    def do_POST(self):  # noqa: N802
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._json({"error": "not_found"}, 404)
            return
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            request = json.loads(raw or b"{}")
        except ValueError:
            self._json({"error": "bad_json"}, 400)
            return

        text = transcript(request)
        wants_project = bool(TASK_RE.search(text))
        wants_long = bool(LONG_RE.search(text))

        if request.get("stream"):
            self._sse(DEMO if not (wants_project or wants_long) else (LONG_FINAL if wants_long else FINAL))
            return

        step = next_action(request) if (wants_project or wants_long) else None
        if not (wants_project or wants_long):
            message = {"role": "assistant", "content": DEMO, "tool_calls": []}
            finish = "stop"
        elif step is None:
            message = {
                "role": "assistant",
                "content": LONG_FINAL if wants_long else FINAL,
                "tool_calls": [],
            }
            finish = "stop"
        else:
            tool, arguments = step
            message = {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": f"call_{abs(hash(tool + json.dumps(arguments))) % 100000}",
                        "type": "function",
                        "function": {"name": tool, "arguments": json.dumps(arguments)},
                    }
                ],
            }
            finish = "tool_calls"
        self._json(
            {
                "id": "chatcmpl-staging",
                "object": "chat.completion",
                "model": "fake-qwen",
                "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }
        )


def main() -> int:
    global WORKSPACE
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18081
    if len(sys.argv) > 3:
        WORKSPACE = Path(sys.argv[3])
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(json.dumps({"fake_model": "ready", "port": port, "workspace": str(WORKSPACE)}), flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
