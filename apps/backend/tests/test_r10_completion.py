from pathlib import Path

from app.agent.verifier import Verifier
from app.security_assessment.scope import looks_like_security
from app.tools.local.facts import from_tool
from app.tools.local.goal_contract import unmet
from app.tools.local.progress import fetch_id, should_block
from app.tools.tor.router import http_urls_from_prompt


def test_windows_folder_is_not_an_audit_request():
    assert not looks_like_security(r"В папке C:\work\audit исправь отчёт из sales.csv")
    assert looks_like_security("security audit")


def test_office_filenames_are_not_sites():
    urls = http_urls_from_prompt("Сделай price.xlsx из input.csv. Открой https://example.org/a.xlsx")
    assert urls == ["https://example.org/a.xlsx"]


def test_only_matching_fetched_source_can_verify_reading():
    contract = {"verification_requirements": [{"source": "model", "text": "Read docs"}]}
    source = {"kind": "fetch", "url": "https://example.org/manual", "excerpt": "Read me"}
    facts = from_tool({}, "tor_browser", {"sources": [source]}, tool_run_id="run")
    report = {"report": {"sources": facts["verified"]}}
    assert not unmet(contract, "", facts, verification=report)
    assert unmet(contract, "", facts, verification={})
    search = from_tool({}, "tor_browser", {"sources": [dict(source, kind="search")]}, tool_run_id="run")
    assert unmet(contract, "", search, verification=report)
    contract["verification_requirements"][0]["source"] = "user"
    assert unmet(contract, "", facts, verification=report)


def test_command_argv_without_target_and_freshness():
    check = {"kind": "command", "target": "python report.py"}
    contract = {"required_outcomes": [{"id": "report", "check": check}]}
    record = {"kind": "command", "detail": {"argv": ["python", "report.py"]}, "ok": True}
    verification = {"evidence": [record]}
    assert not unmet(contract, "", {}, verification=verification)
    verification["evidence"].append(dict(record, ok=False))
    assert unmet(contract, "", {}, verification=verification)
    check["target"] = "python report.py --other"
    assert unmet(contract, "", {}, verification={"evidence": [record]})


def test_environment_needs_verified_install_and_real_project(tmp_path: Path):
    import venv

    root = tmp_path / "project"
    env = root / ".venv"
    venv.EnvBuilder(with_pip=False).create(env)
    python = env / "Scripts/python.exe"
    if not python.exists():
        python = env / "bin/python"
    item = {"source": "model", "check": {"kind": "command", "target": "py -m venv .venv"}}
    contract = {"constraints": [item], "original_request": "Install locally in .venv"}
    meta = dict(verified=True, installed=True, manager="pip", package="pip", version="1", interpreter=str(python))
    assert unmet(contract, str(root), {})
    facts = from_tool({}, "install_dependency", {"metadata": meta}, {"package": "pip"}, "run")
    assert not unmet(contract, str(root), facts)
    assert unmet(contract, str(tmp_path / "other"), facts)
    assert unmet(dict(contract, original_request="Run py -m venv .venv"), str(root), facts)
    item["source"] = "user"
    assert unmet(contract, str(root), facts)


def test_binary_is_not_a_failed_text_requirement(tmp_path):
    f = tmp_path / "image.png"
    f.write_bytes(b"\x89PNG\r\n\x1a\n")
    verdict = Verifier().check({"kind": "file_contains", "target": str(f), "text": "word"})
    assert not verdict.ok and verdict.kind == "CHECK_INVALID"
    f.write_text("text", encoding="utf-8")
    verdict = Verifier().check({"kind": "file_contains", "target": str(f), "text": "word"})
    assert not verdict.ok and verdict.kind == "file_contains"


def test_missing_page_is_not_retried_with_different_purpose():
    first = {"urls": ["https://example.org/missing"], "purpose": "manual"}
    facts = {"missing_pages": [fetch_id("web_fetch", first)]}
    assert should_block(facts, "web_fetch", dict(first, purpose="read again")) == "page_not_found"
    assert not should_block(facts, "web_fetch", {"urls": ["https://example.org/other"]})
    assert not should_block(facts, "tor_fetch", first)



def test_classic_powershell_sendkeys_requires_a_targeted_tool():
    import pytest
    from pydantic import ValidationError

    from app.tools.local.provider import InterpreterArgs, ProcessArgs

    args = ["-Command", "[System.Windows.Forms.SendKeys]::SendWait('ABC')"]
    with pytest.raises(ValidationError, match="window_act"):
        ProcessArgs(executable="powershell.exe", argv=args)
    with pytest.raises(ValidationError, match="window_act"):
        InterpreterArgs(argv=["-Command", "$shell.SendKeys('ABC')"])
    assert InterpreterArgs(argv=["-Command", "Get-Date"]).argv[-1] == "Get-Date"


def test_highlighted_code_uses_contiguous_preformatted_text(tmp_path):
    f = tmp_path / "highlight.html"
    f.write_text("<pre><span>def</span> <span>test</span>() -&gt; int:</pre>", encoding="utf-8")
    check = {"kind": "file_contains", "target": str(f), "text": "def test() -> int:"}
    result = Verifier().check(check)
    assert result.ok and result.detail["highlighted_text"]
    assert not Verifier().check(dict(check, text="def wrong")).ok
    f.write_text("<pre><span>def</span> </pre><pre>test() -&gt; int:</pre>", encoding="utf-8")
    assert not Verifier().check(check).ok


def test_native_and_hash_rules_apply_before_initial_merge():
    from app.tools.local.goal_contract import model_check_error

    contract = {"deliverables": [{"kind": "browser_click", "target": "editor_save"}]}
    assert model_check_error(contract, "Открой в Блокноте и сохрани через меню")
    assert not model_check_error(contract, "Открой в браузере редактор сайта")
    command = "python -c 'import hashlib; print(hashlib.sha256())'"
    other = {"constraints": [{"check": {"kind": "command", "target": command}}]}
    assert model_check_error(other, "Сохрани исходник без изменений")
    assert not model_check_error(other, "Запусти " + command)


def test_completion_does_not_report_planned_git_actions_as_facts():
    from app.tools.local.public_text import completion_summary

    result = completion_summary({"tests_passed": True}, "Completed: Final git status and git diff reviewed")
    assert "git" not in result and "Тесты пройдены" in result
