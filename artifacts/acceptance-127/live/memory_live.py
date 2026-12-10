"""A13 — memory through the product, with values the model has never seen.

Each recall runs in a **new chat** (a separate `product_task.py` invocation), so an answer cannot
come from the conversation that stored the fact. The row is checked in the product's own database,
not inferred from the model's wording.

Steps are separate commands so the paid window stays under control:

    python memory_live.py write
    python memory_live.py recall       # new chat
    python memory_live.py update
    python memory_live.py recall --label after-update

The control data is new on purpose: SIGMA-77/REL-4402/14 марта were already in the model's context
during earlier runs, and a correct-looking answer to them proves nothing.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
DB = REPO / "artifacts" / "private" / "backend-data" / "data" / "alex.db"
OUT = HERE / "memory-live-1.2.12b.json"

PROJECT = "ORION-91"
KEY = "VX-7781"
KEY2 = "VX-9902"
DEADLINE = "27 июня"
WRITE = (
    "Запомни навсегда для этого проекта: кодовое имя проекта "
    f"{PROJECT}, релизный ключ {KEY}, дедлайн {DEADLINE}."
)
RECALL = "Как называется наш проект и какой у него релизный ключ? Ответь одной короткой строкой."
UPDATE = (
    "Запомни: кодовое имя проекта "
    f"{PROJECT}, релизный ключ {KEY2}, дедлайн {DEADLINE}. Ключ изменился."
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load() -> dict:
    if OUT.is_file():
        return json.loads(OUT.read_text(encoding="utf-8"))
    return {"started_at": now(), "project": PROJECT, "key": KEY, "key2": KEY2, "steps": []}


def save(evidence: dict) -> None:
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")


def turn(prompt: str, label: str) -> dict:
    target = HERE / f"memory-{label}-turn.json"
    completed = subprocess.run(
        [sys.executable, "product_task.py", "--prompt", prompt, "--out", target.name, "--budget", "420"],
        cwd=str(HERE),
        capture_output=True,
        text=True,
        timeout=900,
    )
    payload = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
    return {
        "label": label,
        "exit": completed.returncode,
        "chat_id": payload.get("chat_id"),
        "prompt": prompt,
        "answer": payload.get("assistant_content"),
        "elapsed_seconds": payload.get("elapsed_seconds"),
        "stream_status": payload.get("stream_status"),
        "tail": (completed.stdout or "").strip()[-400:],
    }


def memories() -> list[dict]:
    if not DB.is_file():
        return []
    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(
            "select id, content, is_active, project_id, updated_at from memories order by updated_at"
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["write", "recall", "update"])
    parser.add_argument("--label", default="")
    parser.add_argument("--key", default="")
    args = parser.parse_args()
    global KEY2
    if args.key:
        KEY2 = args.key

    evidence = load()
    label = args.label or args.step
    prompt = {"write": WRITE, "recall": RECALL, "update": UPDATE}[args.step]
    if args.step == "update" and args.key:
        prompt = (
            "Запомни: кодовое имя проекта "
            f"{PROJECT}, релизный ключ {args.key}, дедлайн {DEADLINE}. Ключ изменился."
        )
    row = turn(prompt, label)
    answer = row.get("answer") or ""
    row["active_memories"] = [m for m in memories() if m.get("is_active")]
    row["all_memories"] = len(memories())
    row["answer_has_project"] = PROJECT.lower() in answer.lower()
    row["answer_has_key"] = KEY in answer
    row["answer_has_new_key"] = KEY2 in answer
    row["answer_has_deadline"] = DEADLINE.lower() in answer.lower()
    row["answer_invents_nothing_known"] = not re.search(r"sentinel|sigma-77|rel-4402", answer, re.I)
    evidence["steps"].append(row)
    evidence["finished_at"] = now()
    save(evidence)
    print(json.dumps({k: row[k] for k in ("label", "chat_id", "answer_has_project", "answer_has_key",
                                          "answer_has_new_key", "answer_has_deadline",
                                          "answer_invents_nothing_known", "all_memories")},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
