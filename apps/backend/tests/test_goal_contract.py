"""The goal contract is built by the model, checked by the controller.

These tests cover the checks that must not depend on the model's final prose: a declared file
must exist with the requested content, a browser deliverable must match the live state, and an
answer deliverable must contain the value the user asked to be told.
"""

from __future__ import annotations

import asyncio
import hashlib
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

INPUT = 'a,b\n1,2\n'
CONTRACT_PAYLOAD = {
    "goal": "Create totals.json with the requested total and report it.",
    "constraints": [
        {
            "text": "do not change input.csv",
            # A constraint without a check used to be skipped entirely; the honest form is a check.
            "check": {
                "kind": "file_sha256",
                "path": "input.csv",
                "sha256": hashlib.sha256(INPUT.encode()).hexdigest(),
            },
        }
    ],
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
    "required_outcomes": [
        {
            "text": "totals.json exists and is valid JSON",
            "check": {"kind": "file_exists", "path": "out/totals.json"},
        }
    ],
    "verification_requirements": ["read the file back"],
}


def _verification():
    return {
        "evidence_ok": True,
        "evidence": [
            {"kind": "file_exists", "target": "out/totals.json", "ok": True, "observed": "exists"}
        ],
    }


def _ready(tmp_path):
    """The workspace state the contract describes, plus the evidence it says it needs."""
    (tmp_path / "input.csv").write_text(INPUT, encoding="utf-8", newline="")
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "totals.json").write_text('{"total": 42}', encoding="utf-8")
    return from_model(CONTRACT_PAYLOAD, str(tmp_path))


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
    files = [item for item in contract["deliverables"] if item["kind"] == "file"]
    assert files[0]["path"] == "out/totals.json"
    # An out-of-scope requirement is kept and reported, never silently dropped.
    unscoped = [item for item in files if item.get("unscoped")]
    assert len(unscoped) == 2


def test_a_missing_file_is_a_gap(tmp_path):
    contract = from_model(CONTRACT_PAYLOAD, str(tmp_path))
    gaps = unmet(contract, str(tmp_path), {"verified": []})
    assert any(g.startswith("contract_file_missing:") and "out/totals.json" in g for g in gaps)


def test_an_empty_or_wrong_file_is_a_gap(tmp_path):
    target = tmp_path / "out"
    target.mkdir()
    (target / "totals.json").write_text("{}", encoding="utf-8")
    contract = from_model(CONTRACT_PAYLOAD, str(tmp_path))
    gaps = unmet(contract, str(tmp_path), {"verified": []})
    assert any(
        g.startswith("contract_file_content:")
        and "out/totals.json" in g
        and '"total": 42' in g
        for g in gaps
    )


def test_the_real_file_satisfies_the_deliverable(tmp_path):
    contract = _ready(tmp_path)
    assert unmet(contract, str(tmp_path), {"verified": []}, verification=_verification()) == []


def test_a_user_constraint_without_a_check_is_never_silently_skipped(tmp_path):
    contract = _ready(tmp_path)
    contract["constraints"] = [
        {"id": "c1", "text": "do not change input.csv", "check": None, "source": "user"}
    ]
    gaps = unmet(contract, str(tmp_path), {"verified": []}, verification=_verification())
    assert any(gap.startswith("contract_constraint_unverified:c1") for gap in gaps), gaps


def test_a_model_note_without_a_check_does_not_block_the_user_goal(tmp_path):
    contract = _ready(tmp_path)
    contract["constraints"] = [
        {"id": "c2", "text": "remember that divmod keeps the remainder", "check": None, "source": "model"}
    ]
    gaps = unmet(contract, str(tmp_path), {"verified": []}, verification=_verification())
    assert not any(gap.startswith("contract_constraint_unverified") for gap in gaps), gaps


def test_declared_verification_requires_real_evidence(tmp_path):
    contract = _ready(tmp_path)
    gaps = unmet(contract, str(tmp_path), {"verified": []}, verification={"tests": "passed"})
    assert any(gap.startswith("contract_verification_missing") for gap in gaps), gaps


def test_a_tampered_constrained_file_is_a_gap(tmp_path):
    contract = _ready(tmp_path)
    (tmp_path / "input.csv").write_text("changed\n", encoding="utf-8", newline="")
    gaps = unmet(contract, str(tmp_path), {"verified": []}, verification=_verification())
    assert any(gap.startswith("contract_file_sha256") for gap in gaps), gaps


def test_an_unrecorded_overflow_is_unfinished_work(tmp_path):
    contract = _ready(tmp_path)
    contract["unresolved_obligations"] = ["contract_overflow:7"]
    gaps = unmet(contract, str(tmp_path), {"verified": []}, verification=_verification())
    assert "contract_overflow:7" in gaps, gaps


def test_a_verifier_kind_is_checked_from_recorded_evidence_not_re_run(tmp_path):
    contract = _ready(tmp_path)
    contract["required_outcomes"].append(
        {
            "id": "o9",
            "text": "the app answers on its port",
            "check": {"kind": "port_open", "target": "127.0.0.1:8000"},
        }
    )
    # No evidence yet: the outcome is not satisfied by hope.
    gaps = unmet(contract, str(tmp_path), {"verified": []}, verification=_verification())
    assert any(gap.startswith("contract_evidence_missing:o9") for gap in gaps), gaps
    # The verifier's recorded pass satisfies it without another model turn or another run.
    evidence = _verification()
    evidence["evidence"].append(
        {"kind": "port_open", "target": "127.0.0.1:8000", "ok": True, "observed": "open"}
    )
    gaps = unmet(contract, str(tmp_path), {"verified": []}, verification=evidence)
    assert not any(gap.startswith("contract_evidence") for gap in gaps), gaps


def test_the_users_do_not_touch_the_tests_rule_is_proven_by_content(tmp_path):
    (tmp_path / "test_app.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    contract = seed("Не меняй тесты и исправь падающий код в проекте.", str(tmp_path))
    assert contract["constraints"], contract
    rule = contract["constraints"][0]
    assert rule["source"] == "user"
    assert rule["check"]["kind"] == "tests_unchanged"

    # No baseline yet: the rule cannot be claimed as satisfied.
    gaps = unmet(contract, str(tmp_path), {"verified": []}, verification=_verification())
    assert "contract_tests_baseline_missing" in gaps, gaps

    baseline = goal_contract.test_baseline(str(tmp_path))
    assert "test_app.py" in baseline
    facts = {"verified": [], "baseline_test_hashes": baseline}
    gaps = unmet(contract, str(tmp_path), facts, verification=_verification())
    assert "contract_tests_baseline_missing" not in gaps
    assert not any(gap.startswith("contract_tests_changed") for gap in gaps), gaps

    # A modified test file is a real, named violation.
    (tmp_path / "test_app.py").write_text("def test_a():\n    assert 1 == 2\n", encoding="utf-8")
    gaps = unmet(contract, str(tmp_path), facts, verification=_verification())
    assert any(gap.startswith("contract_tests_changed") for gap in gaps), gaps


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
    assert any(g.startswith("contract_browser_fill:") and "email" in g for g in gaps)
    assert any(g.startswith("contract_browser_submit") for g in gaps)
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
                "kind": "BROWSER_STATE",
                "url": "https://example.test/form",
                "timestamp": "2026-12-12T03:00:01.5",
                "elements": [
                    {"selector": "#email", "name": "email", "value": "owner@example.test"}
                ],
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
            },
            {
                "kind": "BROWSER_STATE",
                "url": "https://example.test/form",
                "timestamp": "2026-12-12T03:00:02",
                "elements": [
                    {"selector": "#userName", "text": "Full Name", "value": "Canalla Agent"}
                ],
            },
        ]
    }
    assert unmet(contract, str(tmp_path), facts) == []
    facts["verified"][1]["elements"][0]["value"] = "someone else"
    assert any(g.startswith("contract_browser_fill:") for g in unmet(contract, str(tmp_path), facts))


def test_no_silent_truncation_and_stable_ids(tmp_path):
    payload = {
        "goal": "many files",
        "deliverables": [
            {"kind": "file", "path": f"out/file-{index}.txt", "must_contain": ["x"]}
            for index in range(30)
        ],
    }
    contract = from_model(payload, str(tmp_path))
    assert len(contract["deliverables"]) == 30
    assert contract["deliverables"][0]["id"] == "d1"
    assert contract["deliverables"][-1]["id"] == "d30"
    merged = merge(contract, contract)
    assert len(merged["deliverables"]) == 30
    assert [item["id"] for item in merged["deliverables"]][:3] == ["d1", "d2", "d3"]


def test_a_file_outside_the_workspace_is_a_scope_blocker_not_a_pass(tmp_path):
    contract = from_model(
        {
            "goal": "outside",
            "deliverables": [{"kind": "file", "path": "C:/Windows/System32/drivers/etc/hosts"}],
        },
        str(tmp_path),
    )
    gaps = unmet(contract, "", {"verified": []}, roots=[str(tmp_path)])
    assert any("scope_unknown" in gap or "outside_scope" in gap for gap in gaps)


def test_an_absolute_file_inside_an_allowed_root_is_checked(tmp_path):
    target = tmp_path / "result.json"
    target.write_text('{"ok": true}', encoding="utf-8")
    contract = from_model(
        {
            "goal": "absolute",
            "deliverables": [{"kind": "file", "path": str(target), "must_contain": ['"ok": true']}],
        },
        "",
    )
    assert unmet(contract, "", {"verified": []}, roots=[str(tmp_path)]) == []


def test_not_required_tests_do_not_satisfy_a_requested_test(tmp_path):
    contract = from_model(
        {"goal": "tests", "deliverables": [{"kind": "tests"}]},
        str(tmp_path),
    )
    gaps = unmet(contract, str(tmp_path), {"verified": []}, verification={"tests": "not_required"})
    assert "contract_tests_not_verified" in gaps


def test_an_empty_contract_has_no_enforced_obligation():
    from app.tools.local.goal_contract import has_enforced

    assert has_enforced({"goal": "x", "deliverables": []}) is False
    assert has_enforced({"goal": "x", "deliverables": [{"kind": "file", "path": "a.txt"}]}) is True


def test_a_browser_result_must_be_observed_after_a_real_submit(tmp_path):
    contract = from_model(
        {
            "goal": "result",
            "deliverables": [{"kind": "browser_result", "must_mention": ["Thanks"]}],
        },
        str(tmp_path),
    )
    facts = {
        "verified": [
            {"kind": "BROWSER_PAGE", "url": "https://x/form", "title": "Form", "timestamp": "1"},
            {
                "kind": "BROWSER_ACTION",
                "operation": "click",
                "selector": "#submit",
                "tag": "button",
                "label": "Submit",
                "in_form": True,
                "ok": True,
                "timestamp": "2",
            },
            {
                "kind": "BROWSER_PAGE",
                "url": "https://x/form",
                "title": "Form",
                "excerpt": "Nope",
                "timestamp": "3",
            },
        ]
    }
    gaps = unmet(contract, str(tmp_path), facts)
    assert any("contract_browser_result" in gap for gap in gaps)


def test_a_value_typed_in_another_field_does_not_satisfy_a_fill(tmp_path):
    contract = from_model(
        {
            "goal": "fill email",
            "deliverables": [{"kind": "browser_fill", "target": "email", "value": "a@b.test"}],
        },
        str(tmp_path),
    )
    facts = {
        "verified": [
            {
                "kind": "BROWSER_STATE",
                "timestamp": "1",
                "elements": [{"selector": "#nickname", "value": "a@b.test"}],
            }
        ]
    }
    assert any("contract_browser_fill" in gap for gap in unmet(contract, str(tmp_path), facts))


def test_a_required_click_must_match_its_target(tmp_path):
    contract = from_model(
        {
            "goal": "click save",
            "deliverables": [{"kind": "browser_click", "target": "Save"}],
        },
        str(tmp_path),
    )
    facts = {
        "verified": [
            {
                "kind": "BROWSER_ACTION",
                "operation": "click",
                "selector": "#cancel",
                "label": "Cancel",
                "ok": True,
                "timestamp": "1",
            }
        ]
    }
    assert any("contract_browser_click" in gap for gap in unmet(contract, str(tmp_path), facts))


def test_an_answer_requirement_is_checked_against_the_final_text(tmp_path):
    contract = from_model(CONTRACT_PAYLOAD, str(tmp_path))
    assert answer_gaps(contract, "Готово: 42") == []
    assert any("42" in gap for gap in answer_gaps(contract, "Готово"))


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


def test_the_seed_keeps_the_full_original_request(tmp_path):
    prompt = "x" * 2000
    contract = seed(prompt, str(tmp_path))
    assert contract["original_request"] == prompt
    assert len(contract["goal"]) <= 800


def test_overflow_is_counted_for_every_contract_list(tmp_path):
    payload = {
        "goal": "many constraints",
        "constraints": [
            {"text": f"rule {index}"} for index in range(goal_contract.MAX_ENTRIES + 1)
        ],
    }
    contract = from_model(payload, str(tmp_path))
    assert "contract_overflow:1" in contract["unresolved_obligations"]
    gaps = unmet(contract, str(tmp_path), {"verified": []}, verification=_verification())
    assert "contract_overflow:1" in gaps


def test_verification_requirements_keep_their_provenance(tmp_path):
    contract = from_model(
        {
            "goal": "check provenance",
            "verification_requirements": [
                {"text": "prove it with evidence", "source": "user"},
            ],
        },
        str(tmp_path),
    )
    assert contract["verification_requirements"][0]["source"] == "user"
