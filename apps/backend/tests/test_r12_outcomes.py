import zipfile

import pytest

from app.tools.local.desktop_flow import Incomplete, extraction_verified, files_match, manifest
from app.tools.local.outcomes import checked_output, identify, verified_answer

REQUEST = "Локально установи программу с графическим интерфейсом. Распакуй всё из input.zip в новую папку Итог."


def test_verify_all_members_against_real_files(tmp_path):
    archive = tmp_path / "input.zip"
    with zipfile.ZipFile(archive, "w") as out:
        out.writestr("папка/ёж.txt", "данные")
        out.writestr("b.bin", bytes(range(255)))
    spec = identify(REQUEST, tmp_path)
    assert spec["dest"] == "Итог"
    hashes = manifest(archive)
    dest = tmp_path / spec["dest"]
    assert not files_match(dest, hashes)
    with zipfile.ZipFile(archive) as src:
        src.extractall(dest)
    assert files_match(dest.resolve(), hashes)
    assert not extraction_verified(spec, tmp_path, {})
    (dest / "b.bin").write_bytes(b"bad")
    assert not files_match(dest, hashes)
    assert not identify(REQUEST, tmp_path)


@pytest.mark.parametrize("name", ["../out", "x/../b", "/abs", "C:/x", "a\\b", "NUL.txt", "a:ads", "b."])
def test_unsafe_member_stops_before_launch(tmp_path, name):
    archive = tmp_path / "input.zip"
    with zipfile.ZipFile(archive, "w") as out:
        out.writestr(name, b"x")
    if name == "a\\b":
        # Windows normalizes a backslash on write. Exercise a literal backslash entry.
        archive.write_bytes(archive.read_bytes().replace(b"a/b", b"a\\b"))
    with pytest.raises(Incomplete):
        manifest(archive)


def test_verify_code_and_styles(tmp_path):
    src = tmp_path / "input.py"
    src.write_text("a < b\n", encoding="utf8")
    spec = identify("Подсветка из input.py, установи в .venv. Создай file.html, встроенные стили.", tmp_path)
    out = tmp_path / "file.html"
    html = '<style>.k{color: red}</style><pre><span class="k">a</span> &lt; b</pre>'
    for bad in [html.replace("lt", "gt"), html.replace("color", "width"), html + "<script></script>"]:
        out.write_text(bad, encoding="utf8")
        assert not checked_output(spec, tmp_path)
    out.write_text(html, encoding="utf8")
    assert checked_output(spec, tmp_path)
    src.write_text("a > b", encoding="utf8")
    assert not checked_output(spec, tmp_path)


def test_report_rejects_wrong_format_and_changed_source(tmp_path):
    data = tmp_path / "prices.csv"
    data.write_text("name,price\na,1")
    prompt = "Исправь main.py, проверь test_main.py и запусти, чтобы получить out.json из prices.csv."
    spec = identify(prompt, tmp_path)
    out = tmp_path / "out.json"
    for bad in ["", "{", "[]", "null", "false"]:
        out.write_text(bad)
        assert not checked_output(spec, tmp_path)
    out.write_text('{"a": 1}')
    assert checked_output(spec, tmp_path)
    data.write_text("x")
    assert not checked_output(spec, tmp_path)


def test_answer_is_derived_from_fresh_file(tmp_path):
    (tmp_path / "prices.csv").write_text("place,total\nNewport,17.23")
    prompt = "Исправь main.py, проверь test_main.py и запусти, чтобы получить out.json из prices.csv."
    spec = identify(prompt, tmp_path)
    out = tmp_path / "out.json"
    out.write_text('{"Newport": 17.23}')
    facts = {"scope": {"primary_root": str(tmp_path)}, "output_spec": spec,
             "checked_digest": checked_output(spec, tmp_path)}
    assert "Newport — 17.23" in verified_answer(facts)
    out.write_text('{"Newport": 12}')
    assert "Newport" not in verified_answer(facts)

def test_line_numbers_are_separate_from_source(tmp_path):
    (tmp_path / "doc.py").write_text("price = 139", encoding="utf8")
    spec = identify("Подсветка из doc.py в .venv, встроенные стили, нужен doc.html.", tmp_path)
    out = tmp_path / "doc.html"
    page = ('<style>.n{color:red}</style><table><tr><td class="linenos"><pre>1</pre></td>'
            '<td><pre><span class="n">price</span> = 139</pre></td></tr></table>')
    out.write_text(page, encoding="utf8")
    assert checked_output(spec, tmp_path)
    out.write_text(page.replace("139", "999"), encoding="utf8")
    assert not checked_output(spec, tmp_path)
