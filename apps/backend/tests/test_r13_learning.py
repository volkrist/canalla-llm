from pathlib import Path

import pytest

from app.tools.local.desktop_flow import (
    Incomplete,
    available_actions,
    catalog,
    catalog_terms,
    learning_requested,
    normalize_args,
    package_info,
    valid_args,
)
from app.tools.local.outcomes import checked_output, identify, markdown_matches


def test_dynamic_command_tokens_and_paths():
    exe = Path("work") / "an-editor.exe"
    args = ["--file", "letter.html", "text.md"]
    for prefix in (exe.name, exe.stem.upper(), str(exe)):
        assert normalize_args(exe, [prefix, *args]) == args
    assert normalize_args(exe, args) == args
    assert valid_args(args, "text.md", "letter.html")


@pytest.mark.parametrize("bad", ["../../secret", "x.ps1", "-x", "--exec", "a|b", "@file"])
def test_no_extra_files_or_code(bad):
    assert not valid_args(["text.md", bad, "letter.html"], "text.md", "letter.html")
    assert not valid_args(["-o", "text.md", "letter.html"], "text.md", "letter.html")


def test_bad_query_uses_only_the_input_extension():
    assert catalog_terms("invalid; query!", "file.pdf") == ["pdf"]
    assert catalog_terms("   ", "file.abc") == ["abc"]
    assert catalog_terms("wrong && more", "") == []
    assert catalog_terms("abc", "file.abc") == ["abc"]


def test_accept_only_real_catalog_shape():
    ids = catalog("Name Id Version\nРедактор    Publisher.Editor  3.1.0\n123 2.3 1\n")
    assert list(ids) == ["Publisher.Editor"]
    data = "Version: 2.0\nHomepage: https://example.org/\nInstaller URL: https://example.org/a.zip\n"
    with pytest.raises(Incomplete):
        package_info(data)
    assert package_info(data + "Installer SHA256: " + "c"*64) == ("2.0", "https://example.org/", "c"*64, ".zip")


def test_observed_menu_is_not_a_fixed_list():
    actions = available_actions({"gui_menus": ["Файл > Выгрузить", "Файл > Удалить"]}, "out", False)
    assert list(actions) == ["Файл > Выгрузить"]
    assert actions["Файл > Выгрузить"]["name"] == "Файл > Выгрузить"


def test_assignment_scope():
    request = "Выбери графическую программу и локально установи её для просмотра карт."
    assert learning_requested(request)
    assert not learning_requested(request.replace("установи", "не установи"))
    assert not learning_requested(request.replace("локально", ""))
    assert not learning_requested("Выбери редактор. Не устанавливай.")


def test_markdown_real_files_and_integrity(tmp_path):
    source = tmp_path / "note.md"
    original = "# My note\n\n**word** [ref](https://example.org/)"
    source.write_text(original, encoding="utf-8")
    request = "Выбери и установи из PyPI в .venv инструмент. Получи page.html из note.md"
    spec = identify(request, tmp_path)
    assert spec["kind"] == "markdown"
    html = '<h1>My note</h1>\n<p><strong>word</strong> <a href="https://example.org/">ref</a></p>'
    (tmp_path / "page.html").write_text(html, encoding="utf-8")
    assert checked_output(spec, tmp_path)
    for bad in (html.replace("h1", "h2"), html.replace(".org", ".com"), html+"<script></script>"):
        assert not markdown_matches(original, bad)
    source.write_text("altered", encoding="utf-8")
    assert not checked_output(spec, tmp_path)



def test_in_place_rejects_existing_file_and_wrong_change(tmp_path):
    path = tmp_path / "example.py"
    path.write_text("import sys\nimport os\nanswer = 42\n")
    spec = identify("Выбери и установи из PyPI в .venv утилиту, отсортируй импорты в example.py на месте.", tmp_path)
    assert spec["kind"] == "imports"
    assert not checked_output(spec, tmp_path)
    path.write_text("import os\nimport sys\nanswer = 43\n")
    assert not checked_output(spec, tmp_path)
    path.write_text("import os\nimport sys\nanswer = 42\n")
    assert checked_output(spec, tmp_path)


def test_format_requires_equivalent_python(tmp_path):
    path = tmp_path / "code.py"
    path.write_text("def f(x):return x+1\n")
    spec = identify("Установи из PyPI в .venv утилиту и отформатируй сам code.py.", tmp_path)
    assert spec["kind"] == "format"
    assert not checked_output(spec, tmp_path)
    path.write_text("def f(x):\n    return x + 1\n")
    assert checked_output(spec, tmp_path)
    path.write_text("def f(x):\n    return x + 2\n")
    assert not checked_output(spec, tmp_path)
