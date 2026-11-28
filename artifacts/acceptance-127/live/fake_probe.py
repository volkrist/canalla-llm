"""Does the staging model answer a planner-shaped request right now?"""

from __future__ import annotations

import json

import httpx

BODY = {
    "model": "fake-qwen",
    "messages": [
        {"role": "system", "content": "You are Canalla LLM."},
        {"role": "user", "content": "Создай приложение TaskDesk в workspace: база и тесты, прогони pytest."},
    ],
    "stream": False,
    "tools": [
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "write",
                "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
            },
        }
    ],
    "tool_choice": "auto",
    "max_tokens": 64,
}

with httpx.Client(timeout=30) as client:
    for url in ("http://127.0.0.1:18081/v1/chat/completions", "http://127.0.0.1:18081/v1/models"):
        try:
            response = client.post(url, json=BODY) if "completions" in url else client.get(url)
            print(url, response.status_code, response.text[:300])
        except Exception as error:  # noqa: BLE001
            print(url, "ERROR", type(error).__name__, error)
