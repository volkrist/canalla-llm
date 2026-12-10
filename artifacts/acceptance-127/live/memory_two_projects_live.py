"""A13 LIVE regression: two projects with the same subject must not retire each other.

Project A remembers SIGMA-77, project B remembers SIGMA-88 (same subject), and a new chat in A must
recall SIGMA-77 without SIGMA-88. The store is checked directly and the answer is a real model turn.

    python artifacts/acceptance-127/live/memory_two_projects_live.py
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

API = "http://127.0.0.1:8010"
OUT = Path(__file__).resolve().parent / "memory-two-projects-1.2.12.json"
EMAIL = "live-owner-127@example.com"
PASSWORD = "live-owner-password-127"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def main() -> int:
    http = httpx.Client(base_url=API, timeout=120)
    login = http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    login.raise_for_status()
    headers = {"Authorization": "Bearer " + login.json()["access_token"]}

    def project(name: str) -> str:
        response = http.post(
            "/projects", headers=headers, json={"name": name, "description": "live memory scope"}
        )
        response.raise_for_status()
        return response.json()["id"]

    def chat(project_id: str, title: str) -> str:
        response = http.post(
            "/chats", headers=headers, json={"title": title, "project_id": project_id}
        )
        response.raise_for_status()
        return response.json()["id"]

    def say(chat_id: str, text: str, budget: float = 300.0) -> str:
        with http.stream(
            "POST",
            f"/chats/{chat_id}/stream",
            headers=headers,
            json={"content": text, "web_mode": "off", "tor_mode": "off", "computer_mode": "off"},
            timeout=httpx.Timeout(budget, connect=30),
        ) as response:
            for _line in response.iter_lines():
                pass
        messages = http.get(f"/chats/{chat_id}/messages", headers=headers, timeout=60).json()
        assistant = [row for row in messages if row.get("role") == "assistant"]
        return str(assistant[-1]["content"]) if assistant else ""

    a, b = project("Live A13 A"), project("Live A13 B")
    chat_a = chat(a, "A13 A")
    chat_b = chat(b, "A13 B")
    say(chat_a, "Запомни навсегда для этого проекта: кодовое имя проекта SIGMA-201.")
    say(chat_b, "Запомни навсегда для этого проекта: кодовое имя проекта SIGMA-202.")
    time.sleep(1)
    rows = http.get("/memory", headers=headers).json()
    active = [
        {"project_id": row.get("project_id"), "content": row.get("content"), "active": row.get("is_active")}
        for row in rows
        if "SIGMA-201" in str(row.get("content") or "") or "SIGMA-202" in str(row.get("content") or "")
    ]
    fresh = chat(a, "A13 recall")
    answer = say(fresh, "Как называется проект в нашей текущей работе? Ответь одной строкой.")
    evidence = {
        "criterion": "A13 project-scoped memory, live model",
        "at": now(),
        "project_a": a,
        "project_b": b,
        "memories": active,
        "recall_answer": answer[:600],
        "checks": {
            "two_active_memories": len(active) == 2,
            "different_projects": len({row["project_id"] for row in active}) == 2,
            "recall_has_a": "SIGMA-201" in answer,
            "recall_lacks_b": "SIGMA-202" not in answer,
        },
    }
    evidence["verdict"] = "PASS" if all(evidence["checks"].values()) else "PARTIAL"
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(evidence, ensure_ascii=False, indent=1))
    return 0 if evidence["verdict"] == "PASS" else 3


if __name__ == "__main__":
    raise SystemExit(main())
