"""Regression tests for registry lookup and independently confirmed installation."""
import json
import os

import pytest

from app.tools.local.facts import from_tool, latest
from app.tools.search.chain import official_candidates
from app.tools.search.provider import _registry_summary


@pytest.mark.parametrize(("query", "expected"), [
    ("последняя стабильная версия Python", "https://www.python.org/downloads/"),
    ("PyPI: Pillow последняя версия", "https://pypi.org/pypi/pillow/json"),
    ("npm: typescript latest", "https://registry.npmjs.org/typescript/latest"),
])
def test_primary_lead(query, expected):
    assert official_candidates(query)[0][0] == expected


def test_registry_no_executable_query():
    assert not official_candidates("npm install library")
    assert not official_candidates("PyPI: ../outside")
    assert not official_candidates("PyPI: https://other.invalid")


def test_registry_content_requires_matching_stable_release():
    url = "https://pypi.org/pypi/my-lib/json"
    data = {"info": {"name": "my_lib", "version": "1.2.3"},
            "urls": [{"upload_time_iso_8601": "2026-11-05T01:00:00Z"}]}
    summary = json.loads(_registry_summary(url, json.dumps(data)))
    assert summary["first_upload_utc"] == data["urls"][0]["upload_time_iso_8601"]
    assert not _registry_summary(url.replace("my-lib", "other"), json.dumps(data))
    for key, value in [("yanked", True), ("version", "2.0rc1")]:
        updated = {**data, "info": {**data["info"], key: value}}
        assert not _registry_summary(url, json.dumps(updated))


def test_winget_exit_is_not_proof():
    args = {"package": "Git.Git"}
    for meta in [{}, {"verified": True, "version": "1", "package_id": "Other"}]:
        facts = from_tool({}, "install_software", {"metadata": meta}, args)
        assert not latest(facts, "SOFTWARE_INSTALLED")
    meta = {"verified": True, "package_id": "Git.Git", "version": "2.56.0.3"}
    facts = from_tool({}, "install_software", {"metadata": meta}, args)
    assert latest(facts, "SOFTWARE_INSTALLED")["version"] == "2.56.0.3"

def test_section_respects_exact_id_and_boundaries():
    from app.tools.search.provider import _section

    markup = '<dl><dt id="X.first">first</dt><dd>A</dd><dt id="X.next">next</dt><dd>B</dd></dl>'
    assert _section(markup, "https://example.org/#X.first") == "first</dt><dd>A</dd>"
    assert _section(markup, "https://example.org/#X.next") == "next</dt><dd>B</dd>"
    assert _section(markup, "https://example.org/#missing") == markup

@pytest.mark.parametrize("value", ["typescript@1.2.3", "@scope/pkg@2.0.0", "lodash"])
def test_npm_local_versions(value):
    from app.tools.toolchain import NPM_PACKAGE

    assert NPM_PACKAGE.fullmatch(value)


@pytest.mark.parametrize("value", ["x@https://a", "../a", "--prefix", "x & y", "name@1.0.0 && echo"])
def test_npm_rejects_non_registry_input(value):
    from app.tools.toolchain import NPM_PACKAGE

    assert not NPM_PACKAGE.fullmatch(value)


@pytest.mark.skipif(os.name != "nt", reason="Windows install locations")
def test_windows_which_lists_only_matching_candidates_without_running_them(tmp_path, monkeypatch):
    import asyncio
    import shutil
    from pathlib import Path

    from app.tools import toolchain

    program_files, local = tmp_path / "Program Files", tmp_path / "Local"
    monkeypatch.setenv("ProgramFiles", str(program_files))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "Other"))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    directories = [
        program_files / "Example" / "bin",
        program_files / "Another",
        local / "Microsoft" / "WinGet" / "Links",
        local / "Programs" / "App" / "bin",
    ]
    for directory in directories + [program_files / "Example" / "nested" / "bin"]:
        directory.mkdir(parents=True)
        for name in ("where.exe", "canalla-not-on-path.exe", "unrelated.exe"):
            (directory / name).touch()
    original_path = os.environ["PATH"]
    old = shutil.which("where.exe")
    assert old
    probe = toolchain._run

    async def guard(argv, cwd, timeout):
        assert argv[0] == old, "candidate was executed"
        return await probe(argv, cwd, timeout)

    monkeypatch.setattr(toolchain, "_run", guard)
    args = toolchain.WhichArgs(names=["where.exe", "canalla-not-on-path", r"..\where", "../where"])
    output = asyncio.run(toolchain.WhichProvider().execute(args, None))
    present, absent, *invalid = json.loads(output.text)["programs"]
    assert present["path"] == old and present["found"]
    assert not absent["path"] and not absent["found"]
    for item, name in [(present, "where.exe"), (absent, "canalla-not-on-path.exe")]:
        assert set(map(Path, item["candidates"])) == {d / name for d in directories}
    assert all(item["error"] == "invalid_name" for item in invalid)
    assert os.environ["PATH"] == original_path
    for i in range(6):
        app = program_files / f"App{i}"
        app.mkdir()
        (app / "where.exe").touch()
    paths = toolchain.WhichProvider._windows_candidates("where.exe", str(directories[2] / "where.exe"))
    assert len(paths) == 5 and str(directories[2] / "where.exe") not in paths


def test_toolchain_child_does_not_inherit_backend_credentials(tmp_path, monkeypatch):
    import asyncio
    import sys

    from app.tools.toolchain import _run

    monkeypatch.setenv("CANALLA_TEST_API_KEY", "test-only")
    monkeypatch.setenv("CANALLA_TEST_FLAG", "present")
    probe = (
        "import os; assert os.getenv('CANALLA_TEST_FLAG') == 'present'; "
        "assert not {'JWT_SECRET', 'DATABASE_URL', 'CANALLA_TEST_API_KEY'} & os.environ.keys()"
    )
    code, _, _ = asyncio.run(_run([sys.executable, "-I", "-c", probe], str(tmp_path)))
    assert code == 0


def test_coding_task_can_call_the_project_installer_it_discovered():
    from tests.test_127_tool_surface import _surface

    names, _ = _surface("Fix tests in the project", coding=True, discovered=("install_dependency",))
    assert "install_dependency" in names


def test_project_only_install_does_not_offer_windows_or_registry_changes():
    from tests.test_127_tool_surface import _surface

    prompt = "Установи утилиту внутри этой папки из официального реестра для обработки кода."
    for coding in (True, False):
        names, _ = _surface(prompt, coding=coding, discovered=("install_software", "install_dependency"))
        assert "install_dependency" in names
        assert not {"registry_write", "install_software", "uninstall_software"} & set(names)


def test_small_excerpt_budget_keeps_relevant_command_documentation():
    from app.tools.tinyfish.web import bounded_excerpt

    body = "intro " * 350 + "convert --standalone output" + " tail" * 1000
    sample = bounded_excerpt(body, "convert standalone output", 950)
    assert "convert --standalone" in sample and len(sample) <= 950


def test_dependency_survives_context_rotation_and_reinstall():
    from app.tools.local.facts import public_block, record

    meta = {"package": "sample", "manager": "pip", "installed": True, "verified": True,
            "version": "1.0", "interpreter": "env/python"}
    args = {"package": "sample"}
    assert not from_tool({}, "install_dependency", {"metadata": meta}, {"package": "other"})
    assert not from_tool({}, "install_dependency", {"metadata": dict(meta, verified=False)}, args)
    facts = from_tool({}, "install_dependency", {"metadata": meta}, args)
    for i in range(30):
        facts = record(facts, "FILE_READ", {"path": str(i)})
    assert "version=1.0 location=env/python" in public_block(facts)
    facts = from_tool(facts, "install_dependency", {"metadata": dict(meta, version="2.0")}, args)
    assert "version=2.0" in public_block(facts)
    assert "version=1.0" not in public_block(facts)


def test_report_success_marker_is_not_direct_evidence(tmp_path):
    import asyncio

    from app.tools.agent_tools import VerifyArgs, VerifyProvider

    path = tmp_path / "check_report.txt"
    path.write_text("ALL_OK", encoding="utf8")
    args = VerifyArgs(checks=[{"kind": "file_contains", "target": str(path), "expected": "ALL_OK"}])
    result = asyncio.run(VerifyProvider().execute(args, None))
    assert result.metadata["ok"] is False
    assert result.metadata["refused_detail"][0]["reason"] == "self_report_only"


def test_normalize_python_argv_before_execution():
    from app.tools.local.provider import InterpreterArgs, PythonArgs

    assert PythonArgs(argv=["python", "tool.py"]).argv == ["tool.py"]
    assert PythonArgs(argv=["python.exe", "-m", "pip"]).argv == ["-m", "pip"]
    assert PythonArgs(argv=["-c", "print(1)"]).argv == ["-c", "print(1)"]
    assert InterpreterArgs(argv=["python", "tool.py"]).argv == ["python", "tool.py"]


def test_project_install_compaction_retains_evidence_and_excludes_output():
    from app.tools.local.compact import compact_tool_output
    from app.tools.local.facts import public_block

    meta = {"package": "sample[extra]", "manager": "pip", "installed": True, "verified": True,
            "version": "1.2.0", "interpreter": "venv/python", "stdout": "excluded"}
    packed = compact_tool_output("install_dependency", {"metadata": meta})
    assert "stdout" not in packed["metadata"]
    result = from_tool({}, "install_dependency", packed, {"package": "sample[extra]"})
    assert "version=1.2.0 location=venv/python" in public_block(result)


def test_exact_registry_lead_precedes_unrelated_repo():
    from app.agent.research import Source, _rank

    registry = Source(url="https://pypi.org/pypi/sample/json", publisher="pypi.org")
    github = Source(url="https://github.com/other/library", publisher="github.com")
    assert _rank(registry) < _rank(github)


def test_negated_form_steps_never_become_positive_goals():
    from app.tools.local.browser_goal import goal_from_prompt
    from app.tools.local.goal_contract import seed

    for prompt in (
        "Найди тарифы на сайте. Не входи в аккаунты, не отправляй формы и не меняй сайт.",
        "Open the page but don't submit the form.",
        "В браузере не заполняй поля и не нажимай кнопки.",
        "On the site do not click or submit.",
    ):
        assert goal_from_prompt(prompt) is None
        assert not any(d.get("kind") == "browser_submit" for d in seed(prompt, "")["deliverables"])
    goal = goal_from_prompt('In the browser fill the field named x with "no thanks" but do not submit.')
    assert goal["fills"] == 1 and goal["submit"] is False
    assert goal_from_prompt("На сайте заполни поля и отправь форму.")["submit"]


def test_registry_ignores_english_question_words():
    assert not official_candidates("npm: does this package support Windows?")
    assert not official_candidates("npm or PyPI")


def test_installation_goal_requires_proof_for_requested_scope():
    from app.tools.local.goal_contract import from_model, unmet

    def pending(target, facts):
        contract = from_model({"goal": "Install a program", "deliverables": [
            {"kind": "installation", "target": target}
        ]}, "")
        return unmet(contract, "", facts)

    meta = {"package": "sample", "manager": "pip", "installed": True, "verified": True,
            "version": "2.0", "interpreter": "venv/python"}
    project = from_tool({}, "install_dependency", {"metadata": meta}, {"package": "sample"})
    assert pending("system", project)
    assert not pending("project", project)
    assert not pending("any", project)
    assert pending("any", {})
    win = {"exit_code": 0, "package_id": "Vendor.App", "version": "3.2", "verified": True}
    args = {"package": "Vendor.App"}
    system = from_tool({}, "install_software", {"metadata": win}, args)
    assert not pending("system", system)
    assert not pending("user", system)
    assert pending("user", project)
    assert pending("user", from_tool({}, "install_software", {"metadata": win}, dict(args, elevate=True)))
    assert pending("project", system)
    assert pending("system", from_tool({}, "install_software", {"metadata": dict(win, exit_code=1)}, args))


def test_windows_install_survives_long_task_compaction():
    from app.tools.local.facts import public_block, record

    meta = {"exit_code": 0, "package_id": "Vendor.App", "version": "3.2", "verified": True}
    facts = from_tool({}, "install_software", {"metadata": meta}, {"package": "Vendor.App"})
    for i in range(100):
        facts = record(facts, "FILE_CREATED", {"path": f"file-{i}"})
    assert facts["verified_count"] == 80
    assert latest(facts, "FILE_CREATED")["path"] == "file-99"
    assert public_block(facts).count("software_installed package=Vendor.App version=3.2") == 1


def test_windows_install_is_not_a_host_summary_or_a_file_read():
    from app.tools.local.goal_contract import seed, unmet
    from app.tools.local.grounding import goal_met, simple_factual
    from app.tools.local.intent import select_local_route

    prompt = "Найди инструмент для Windows, установи через WinGet и прочитай файл sample.dat"
    assert not select_local_route(prompt).action
    assert not simple_factual(prompt)
    facts = {"verified": [{"kind": "SYSTEM_INFO", "windows_version": "11"}]}
    assert not goal_met(facts, prompt)
    assert "contract_installation_missing:system" in unmet(seed(prompt, ""), "", facts)
    for question in ("Как установить через WinGet?", "Не установи пакет через winget", "Версия Windows"):
        assert not unmet(seed(question, ""), "", {})


def test_tor_research_does_not_require_every_page_title():
    from app.tools.local.grounding import issue_for

    facts = {"tor_research": True, "verified": [{"kind": "BROWSER_PAGE", "title": "Site title"}]}
    assert not issue_for("Пересказ страницы", facts, "Прочитай через Tor, для чего нужен браузер")
    error = {"sources": [{"url": "https://example.org", "reachable": False, "excerpt": "HTTP 404"}]}
    assert not latest(from_tool({}, "tor_fetch", error, {}), "RESEARCH_SOURCE")


def test_winget_install_requires_dedicated_confirmation_but_search_and_list_work():
    from app.tools.local.provider import ProcessArgs

    for action in ("search", "list", "show"):
        assert ProcessArgs(executable="winget", argv=[action, "Vendor.App"])
    for command in ("install", "add"):
        with pytest.raises(ValueError, match="install_software"):
            ProcessArgs(executable=r"C:\WindowsApps\WinGet.EXE", argv=[command, "Vendor.App"])
