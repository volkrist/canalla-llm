from app.tools.local.goal_contract import model_check_error, verified_outputs
from app.tools.local.public_text import completion_summary


def test_new_stop_requires_all_targets_and_fresh_readback(tmp_path):
    contract = {"deliverables": [{"kind": "file", "path": "out.txt"}]}
    path = tmp_path / "out.txt"
    path.write_text("actual", encoding="utf8")
    fact = {"kind": "FILE_READ", "confidence": "verified", "source_tool_run_id": "1", "path": str(path)}
    facts = {"verified": [fact]}
    check = {"kind": "file_contains", "ok": True, "target": str(path)}
    verification = {"evidence_ok": True, "evidence": [check]}

    def ready():
        return verified_outputs(contract, str(tmp_path), facts, verification)

    assert ready()
    check["ok"] = False
    assert not ready()
    check["ok"] = True
    facts["verification_stale"] = True
    assert not ready()
    facts["verification_stale"] = False
    fact["path"] = "other.txt"
    assert not ready()
    facts["tests_passed"] = True
    verification["tests"] = "passed"
    assert ready()
    contract["deliverables"].append({"kind": "file", "path": "second.txt"})
    assert not ready()


def test_constraints_do_not_invent_shell():
    command = 'python -c "print(1)"'
    contract = {"constraints": [{"check": {"kind": "command", "target": command}}]}
    assert model_check_error(contract, "Работай только в этой папке")
    assert not model_check_error(contract, "Запусти " + command)


def test_fallback_version_requires_tool_evidence():
    fact = {"kind": "PROJECT_DEPENDENCY", "package": "pack", "version": "1.0",
            "confidence": "verified", "source_tool_run_id": "42"}
    assert "pack 1.0" in completion_summary({"verified": [fact]})
    fact["confidence"] = "unverified"
    assert "pack 1.0" not in completion_summary({"verified": [fact]})



def test_readonly_tor_goal_requires_result_not_search():
    from app.tools.local.facts import from_tool
    from app.tools.local.goal_contract import unmet

    request = "В Tor Browser найди документацию. Открой результат. Только чтение."
    item = {"kind": "browser_result", "id": "source", "source": "model"}
    contract = {"original_request": request, "deliverables": [item]}

    def observe(facts, op, url, body):
        return from_tool(
            facts, "tor_browser",
            {"sources": [{"url": url, "kind": "fetch", "excerpt": body}]},
            {"operation": op}, tool_run_id=op,
        )

    search = observe({}, "search", "https://search.example/", "links")
    assert unmet(contract, "", search)
    assert unmet(contract, "", observe(search, "click", "https://docs.example/", ""))
    read = observe(search, "click", "https://docs.example/", "documentation")
    assert not unmet(contract, "", read)
    assert unmet(dict(contract, original_request=request + " Заполни форму."), "", read)
    item["must_mention"] = ["missing phrase"]
    assert unmet(contract, "", read)




def test_project_research_is_not_a_file_echo():
    from app.tools.local.grounding import goal_met, incomplete, simple_factual

    prompt = "Прочитай документацию, установи утилиту в .venv и создай файл с отчётом."
    facts = {"verified": [{"kind": "FILE_READ", "content_excerpt": "source code", "path": "src.py"}]}
    assert not simple_factual(prompt)
    assert not goal_met(facts, prompt)
    assert not incomplete("Создан отчёт", facts, prompt)
    assert simple_factual("Прочитай файл и скажи что внутри")
    assert incomplete("готово", facts, "Прочитай файл и скажи что внутри") == "missing_file_content"




def test_editor_requires_menu_then_readback():
    from app.tools.local.facts import from_tool
    from app.tools.local.grounding import editor_gap, goal_met, simple_factual

    request = "В Блокноте отредактируй a.txt, прочитай текст, сохрани через меню. Проверь файл."
    facts = from_tool({}, "read_file", {"text": "old"}, {"path": "a.txt"}, "first")
    assert not simple_factual(request)
    assert not goal_met(facts, request)
    assert editor_gap(request, facts) == "editor_menu_save_required"
    facts = from_tool(facts, "window_act", {"metadata": {"gui_window": {"title": "a.txt - Notepad"}}},
                      {"action": "invoke", "name": "Сохранить"}, "save")
    assert editor_gap(request, facts) == "editor_readback_required"
    other = from_tool(facts, "read_file", {"text": "new"}, {"path": "b.txt"}, "other")
    assert not goal_met(other, request)
    facts = from_tool(facts, "read_file", {"text": "new"}, {"path": "a.txt"}, "last")
    assert goal_met(facts, request)




def test_verification_uses_project_directory(tmp_path):
    import asyncio
    import sys
    from types import SimpleNamespace

    from app.tools.agent_tools import VerifyArgs, VerifyProvider

    root = tmp_path / "project"
    root.mkdir()
    (root / "input.txt").write_text("local", encoding="utf8")
    context = SimpleNamespace(
        settings=SimpleNamespace(workspace_roots=[str(tmp_path)]),
        workspace=SimpleNamespace(primary_root=str(root)),
        task_id=None,
    )
    command = "from pathlib import Path; assert Path('input.txt').read_text() == 'local'"
    args = VerifyArgs(checks=[{"kind": "command", "argv": [sys.executable, "-c", command]}])
    result = asyncio.run(VerifyProvider().execute(args, context))
    assert result.metadata["ok"] is True




def test_plain_folder_proves_inputs_without_git(tmp_path):
    from app.tools.local.goal_contract import seed, test_baseline, unmet

    request = "Сделай отчёт из input.csv. Не меняй исходные данные и тесты."
    source = tmp_path / "input.csv"
    source.write_text("a,1", encoding="utf8")
    suite = tmp_path / "test_job.py"
    suite.write_text("assert True", encoding="utf8")
    contract = seed(request, str(tmp_path))
    facts = {"baseline_test_hashes": test_baseline(str(tmp_path))}
    assert not unmet(contract, str(tmp_path), facts)
    source.write_text("a,2", encoding="utf8")
    assert unmet(contract, str(tmp_path), facts)
    source.write_text("a,1", encoding="utf8")
    suite.write_text("assert False", encoding="utf8")
    assert unmet(contract, str(tmp_path), facts)
    check = {"kind": "command", "target": "git status --porcelain"}
    model = {"required_outcomes": [{"check": check}]}
    assert model_check_error(model, request)
    assert not model_check_error(model, "Выполни git status --porcelain")




def test_inspecting_output_is_not_a_test_suite():
    request = "Установи утилиту в .venv и проверь готовый файл."
    model = {"deliverables": [{"kind": "tests", "source": "model"}]}
    assert model_check_error(model, request)
    assert not model_check_error(model, request + " Запусти тесты.")
    assert not model_check_error(model, "Исправь проект.")




def test_install_target_is_a_scope():
    item = {"kind": "installation", "target": r"C:\work\example\.venv"}
    model = {"deliverables": [item]}
    assert model_check_error(model, "Установи в .venv")
    item["target"] = "project"
    assert not model_check_error(model, "Установи в .venv")




def test_model_needs_observed_digest_and_a_binary_reader(tmp_path):
    import hashlib

    from app.tools.local.goal_contract import seed, unmet

    prompt = "Из data.csv сделай report.xlsx, установи библиотеку в .venv. Исходник не меняй."
    path = tmp_path / "data.csv"
    path.write_bytes(b"col\n1\n")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    check = {"kind": "file_sha256", "path": "data.csv", "sha256": digest}
    model = {"constraints": [{"check": check}]}
    assert model_check_error(model, prompt)
    observed = {"kind": "FILE_READ", "source_tool_run_id": "1", "confidence": "verified",
                "sha256": digest, "path": str(path)}
    assert not model_check_error(model, prompt, {"verified": [observed]})
    assert not model_check_error(model, prompt + " SHA256 " + digest)
    contract = seed(prompt, str(tmp_path))
    assert "contract_installation_missing:project" in unmet(contract, str(tmp_path), {})
    path.write_bytes(b"changed")
    assert any("file_sha256" in gap for gap in unmet(contract, str(tmp_path), {}))
    check.update(kind="file_contains", path="report.xlsx", text="Heading")
    assert model_check_error(model, prompt)
    check.update(kind="command", target='python -c "import package"')
    assert model_check_error(model, prompt)




def test_folder_is_not_a_required_window():
    model = {"constraints": [{"check": {"kind": "window_present", "target": r"C:\work"}}]}
    assert model_check_error(model, r"Работай только в папке C:\work")
    assert not model_check_error(model, r"Открой окно Проводника в C:\work")




def test_documentation_about_files_is_not_desktop_control():
    from types import SimpleNamespace

    from app.tools.orchestrator import _tor_read_only

    context = SimpleNamespace(tor_mode="on", computer_mode="off")
    prompt = "В Tor Browser найди в документации Python, как открыть файл. Открой результат. Только чтение."
    assert _tor_read_only(context, prompt)
    assert model_check_error({"deliverables": [{"kind": "browser_click"}]}, prompt)
    context.tor_mode = "off"
    assert not _tor_read_only(context, prompt)
