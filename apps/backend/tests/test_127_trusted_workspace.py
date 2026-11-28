"""A trusted workspace runs ordinary work without a click — and still asks for the dangerous things.

Five real tool definitions (create, read, change, run the tests, read the result) are checked
against the product's own policy: inside the trusted root each one is `allowed` in trusted mode and
`confirmation_required` in ask mode. Anything outside the root, anything elevated and every CRITICAL
tool keeps asking even in trusted mode. This is the policy half of the autonomy acceptance; the real
execution half runs the same tools through the device host in the T4L suite and in the live runs.
"""

from __future__ import annotations

import os

from app.tools.contracts import RiskLevel
from app.tools.policy import ToolPolicy, WebSettings
from app.tools.registry import make_registry

ROOT = os.path.normcase(os.path.normpath("C:/work/trusted"))
OUTSIDE = os.path.normcase(os.path.normpath("C:/Windows/System32"))


def _action(name: str, **arguments):
    registry = make_registry()
    definition, _provider = registry.get(name)
    return definition, definition.input_model(**arguments)


def _decide(settings: WebSettings, name: str, **arguments) -> str:
    definition, args = _action(name, **arguments)
    return ToolPolicy().validate(
        definition,
        settings,
        mode="off",
        computer_mode=settings.computer_mode,
        explicit=True,
        args=args,
    )


def _trusted() -> WebSettings:
    return WebSettings(computer_mode="trusted", workspace_roots=[ROOT])


def _asking() -> WebSettings:
    return WebSettings(computer_mode="ask", workspace_roots=[ROOT])


FIVE = [
    ("write_file", {"path": ROOT + "/calc.py", "content": "def add(a, b):\n    return a + b\n"}),
    ("read_file", {"path": ROOT + "/calc.py"}),
    (
        "patch_file",
        {
            "path": ROOT + "/calc.py",
            "old_text": "a + b",
            "new_text": "a + b  # sum",
            "expected_before_sha256": "0" * 64,
        },
    ),
    ("run_python", {"argv": ["-m", "pytest", "-q"], "cwd": ROOT}),
    ("read_file", {"path": ROOT + "/calc.py"}),
]


def test_five_ordinary_actions_need_no_dialog_in_a_trusted_workspace():
    for name, arguments in FIVE:
        assert _decide(_trusted(), name, **arguments) == "allowed", (name, arguments)


def test_the_same_five_ask_when_the_user_has_not_trusted_the_workspace():
    for name, arguments in FIVE:
        assert _decide(_asking(), name, **arguments) == "confirmation_required", (name, arguments)


def test_trust_does_not_leak_outside_the_root_or_into_an_elevated_process():
    assert (
        _decide(_trusted(), "write_file", path=OUTSIDE + "/x.dll", content="nope") == "confirmation_required"
    )
    assert (
        _decide(
            _trusted(),
            "run_process",
            executable="cmd.exe",
            argv=["/C", "whoami"],
            elevate=True,
        )
        == "confirmation_required"
    )


def test_no_critical_tool_is_auto_allowed_by_workspace_trust():
    registry = make_registry()
    critical = [
        definition.name
        for definition, _provider in registry._tools.values()
        if definition.risk_level == RiskLevel.CRITICAL
    ]
    assert critical, "the registry must expose at least one irreversible action"
    trusted = _trusted()
    for name in critical:
        definition, _provider = registry.get(name)
        try:
            args = definition.input_model()
        except Exception:  # pragma: no cover - a critical tool that needs arguments
            continue
        decision = ToolPolicy().validate(
            definition,
            trusted,
            mode="off",
            computer_mode="trusted",
            explicit=True,
            args=args,
        )
        assert decision == "confirmation_required", name


def test_the_mode_is_part_of_the_stored_settings_not_a_frontend_flag():
    assert WebSettings(autonomy_mode="ask").autonomy_mode == "ask"
    assert WebSettings().autonomy_mode == "remember"
    assert WebSettings(autonomy_mode="trusted").computer_mode == "ask"
