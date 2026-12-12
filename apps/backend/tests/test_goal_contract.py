"""The goal contract is built by the model, checked by the controller.

These tests cover the checks that must not depend on the model's final prose: a declared file
must exist with the requested content, a browser deliverable must match the live state, and an
answer deliverable must contain the value the user asked to be told.
"""

from __future__ import annotations

import asyncio
import json

from app.tools.local import goal_contract
from app.tools.local.browser_goal import goal_from_prompt
from app.tools.local.goal_contract import (
    answer_gaps,
    build,
    from_model,
    merge,
    seed,
    unmet,
)

CONTRACT_PAYLOAD = {
    "goal": "Create totals.json with the requested total and report it.",
    "constraints": ["do not change input.csv"],
    "deliverables": [
        {
            "kind": "file",
            "path": "out/totals.json",
            "description": "aggregated totals",
            "min_bytes": 2,
            "must_contain": ['"total": 42'],
        },
        {"kind": "answer", "must_mention": ["42"]},
    ],
    "required_outcomes": ["totals.json exists and is valid JSON"],
    "verification_requirements": ["read the file back"],
}


def test_a_model_contract_is_sanitised_and_paths_stay_in_scope(tmp_path):
    root = str(tmp_path)
    payload = {
        **CONTRACT_PAYLOAD,
        "deliverables": [
            *CONTRACT_PAYLOAD["deliverables"],
            {"kind": "file", "path": "../escape.txt"},
            {"kind": "file", "path": "C:/Windows/System32/drivers/etc/hosts"},
            {"kind": "not_a_kind", "path": "x"},
        ],
    }
    contract = from_model(payload, root)
    assert contract["source"] == "model"
    paths = [item["path"] for item in contract["deliverables"] if item["kind"] == "file"]
    assert paths == ["out/totals.json"]


def test_a_missing_file_is_a_gap(tmp_path):
    contract = from_model(CONTRACT_PAYLOAD, str(tmp_path))
    gaps = unmet(contract, str(tmp_path), {"verified": []})
    assert "contract_file_missing:out/totals.json" in gaps


def test_an_empty_or_wrong_file_is_a_gap(tmp_path):
    target = tmp_path / "out"
    target.mkdir()
    (target / "totals.json").write_text("{}", encoding="utf-8")
    contract = from_model(CONTRACT_PAYLOAD, str(tmp_path))
    gaps = unmet(contract, str(tmp_path), {"verified": []})
    assert "contract_file_content:out/totals.json:\"total\": 42" in gaps


def test_the_real_file_satisfies_the_deliverable(tmp_path):
    target = tmp_path / "out"
    target.mkdir()
    (target / "totals.json").write_text('{"total": 42}', encoding="utf-8")
    contract = from_model(CONTRACT_PAYLOAD, str(tmp_path))
    assert unmet(contract, str(tmp_path), {"verified": []}) == []


def test_a_browser_deliverable_uses_the_live_action_evidence(tmp_path):
    contract = from_model(
        {
            "goal": "fill and send the form",
            "deliverables": [
                {"kind": "browser_fill", "target": "email", "value": "owner@example.test"},
                {"kind": "browser_submit"},
            ],
        },
        str(tmp_path),
    )
    gaps = unmet(contract, str(tmp_path), {"verified": []})
    assert "contract_browser_fill:email" in gaps
    assert "contract_browser_submit" in gaps
    facts = {
        "verified": [
            {
                "kind": "BROWSER_ACTION",
                "operation": "type",
                "selector": "#email",
                "text": "owner@example.test",
                "ok": True,
                "timestamp": "2026-12-12T03:00:01",
            },
            {
                "kind": "BROWSER_ACTION",
                "operation": "click",
                "selector": "#send",
                "tag": "button",
                "type": "submit",
                "submit_event": True,
                "ok": True,
                "timestamp": "2026-12-12T03:00:02",
            },
            {
                "kind": "BROWSER_PAGE",
                "url": "https://example.test/thanks",
                "title": "Thanks",
                "timestamp": "2026-12-12T03:00:03",
            },
        ]
    }
    assert unmet(contract, str(tmp_path), facts) == []


def test_a_label_target_is_satisfied_by_the_exact_value_in_the_page(tmp_path):
    contract = from_model(
        {
            "goal": "fill the user-facing label",
            "deliverables": [
                {"kind": "browser_fill", "target": "Full Name", "value": "Canalla Agent"}
            ],
        },
        str(tmp_path),
    )
    facts = {
        "verified": [
            {
                "kind": "BROWSER_ACTION",
                "operation": "type",
                "selector": "#userName",
                "text": "Canalla Agent",
                "ok": True,
                "timestamp": "2026-12-12T03:00:01",
            }
        ]
    }
    assert unmet(contract, str(tmp_path), facts) == []
    facts["verified"][0]["text"] = "someone else"
    assert "contract_browser_fill:Full Name" in unmet(contract, str(tmp_path), facts)


def test_an_answer_requirement_is_checked_against_the_final_text(tmp_path):
    contract = from_model(CONTRACT_PAYLOAD, str(tmp_path))
    assert answer_gaps(contract, "Готово: 42") == []
    assert answer_gaps(contract, "Готово") == ["contract_answer:42"]


def test_the_deterministic_seed_keeps_browser_obligations():
    prompt = (
        'Open https://example.test in the browser, fill the field named email with "a@b.test", '
        "submit the form."
    )
    contract = seed(prompt, "")
    kinds = [item["kind"] for item in contract["deliverables"]]
    assert "browser_fill" in kinds and "browser_submit" in kinds
    assert contract["source"] == "deterministic"
    assert goal_from_prompt(prompt) is not None


class _FakeProvider:
    # The contract call is deliberately limited to a real model; a scripted planner is not one.
    live_model = True

    def __init__(self, payload):
        self.payload = payload

    async def plan_tools(self, messages, tools, usage):
        return {
            "tool_calls": [
                {
                    "id": "c1",
                    "function": {
                        "name": "declare_goal_contract",
                        "arguments": json.dumps(self.payload),
                    },
                }
            ]
        }


class _BrokenProvider:
    async def plan_tools(self, messages, tools, usage):
        raise RuntimeError("offline")


def test_the_model_contract_is_merged_with_the_deterministic_seed(tmp_path):
    prompt = "Open https://example.test in the browser and fill the field named email with x."
    contract = asyncio.run(
        build(
            _FakeProvider(
                {
                    "goal": "record the email",
                    "deliverables": [{"kind": "file", "path": "note.md", "must_contain": ["x"]}],
                }
            ),
            prompt,
            str(tmp_path),
            {},
            [],
        )
    )
    assert contract["source"] == "model"
    kinds = [item["kind"] for item in contract["deliverables"]]
    assert "file" in kinds and "browser_fill" in kinds


def test_a_failed_contract_call_falls_back_to_the_seed(tmp_path):
    contract = asyncio.run(build(_BrokenProvider(), "do the thing", str(tmp_path), {}, []))
    assert contract["source"] == "deterministic"
    assert contract["goal"]


def test_empty_merge_is_safe():
    contract = merge()
    assert contract["version"] == goal_contract.VERSION
    assert contract["deliverables"] == []
