"""Attachment formats beyond PDF/DOCX/TXT/MD must be real, structured text.

CSV, JSON, YAML, source/config files and XLSX are rendered into text the model can read. The upload
route accepts them with the right MIME and still rejects an unsupported extension or a lying type.
"""

from __future__ import annotations

import json

from app.documents.extract import extract_local


def _text(parts) -> str:
    return "\n".join(part["content"] for part in parts)


def test_csv_becomes_rows_of_cells(tmp_path):
    path = tmp_path / "data.csv"
    path.write_text("name,value\nAurora,42\nBanana,7\n", encoding="utf-8")
    rendered = _text(extract_local(str(path), "csv", 10000))
    assert "name | value" in rendered
    assert "Aurora | 42" in rendered
    assert "Banana | 7" in rendered


def test_json_is_pretty_printed(tmp_path):
    path = tmp_path / "data.json"
    path.write_text(json.dumps({"project": "Canalla", "sentinel": 4242}), encoding="utf-8")
    rendered = _text(extract_local(str(path), "json", 10000))
    assert '"sentinel": 4242' in rendered


def test_yaml_is_normalised(tmp_path):
    path = tmp_path / "data.yaml"
    path.write_text("sentinel: 4242\nproject: Canalla\n", encoding="utf-8")
    rendered = _text(extract_local(str(path), "yaml", 10000))
    assert "sentinel: 4242" in rendered


def test_source_code_is_read_as_text(tmp_path):
    path = tmp_path / "module.py"
    path.write_text('SENTINEL = "canalla-4242"\n', encoding="utf-8")
    assert "canalla-4242" in _text(extract_local(str(path), "py", 10000))


def test_xlsx_cells_are_rendered_per_sheet(tmp_path):
    from openpyxl import Workbook

    path = tmp_path / "table.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Report"
    sheet.append(["name", "value"])
    sheet.append(["Aurora", 42])
    workbook.save(path)
    before = path.read_bytes()
    assert before.startswith(b"PK")
    rendered = _text(extract_local(str(path), "xlsx", 10000))
    assert "[sheet: Report]" in rendered
    assert "Aurora | 42" in rendered


def test_xlsx_is_read_from_a_storage_path_without_a_suffix(tmp_path):
    """Documents are stored under a key with no extension; openpyxl infers the type from the name."""
    from openpyxl import Workbook

    source = tmp_path / "table.xlsx"
    workbook = Workbook()
    workbook.active.append(["document", "sentinel"])
    workbook.active.append(["xlsx", "ATTACH-XLSX-2266"])
    workbook.save(source)
    stored = tmp_path / "1f02e18d6d1241a382e255024d12c6b7"
    stored.write_bytes(source.read_bytes())
    rendered = _text(extract_local(str(stored), "xlsx", 10000))
    assert "ATTACH-XLSX-2266" in rendered


def test_the_upload_route_accepts_the_text_formats(client, auth):
    headers = auth("attach-formats@example.com")
    cases = [
        ("data.csv", b"name,value\nAurora,42\n", "text/csv"),
        ("data.json", b'{"sentinel": 4242}', "application/json"),
        ("data.yaml", b"sentinel: 4242\n", "application/x-yaml"),
        ("module.py", b"SENTINEL = 4242\n", "text/plain"),
    ]
    for name, content, mime in cases:
        response = client.post("/documents", headers=headers, files={"file": (name, content, mime)})
        assert response.status_code == 201, (name, response.status_code, response.text)


def test_an_unsupported_extension_is_refused(client, auth):
    headers = auth("an-unsupported-extension-is-refused@example.com")
    response = client.post(
        "/documents", headers=headers, files={"file": ("payload.exe", b"MZ", "application/octet-stream")}
    )
    assert response.status_code == 422


def test_a_lying_mime_type_is_refused(client, auth):
    headers = auth("a-lying-mime-type-is-refused@example.com")
    response = client.post(
        "/documents", headers=headers, files={"file": ("data.csv", b"a,b\n1,2\n", "application/pdf")}
    )
    assert response.status_code == 422


def test_an_xlsx_without_a_zip_signature_is_refused(client, auth):
    headers = auth("an-xlsx-without-a-zip-signature-is-refused@example.com")
    response = client.post(
        "/documents",
        headers=headers,
        files={
            "file": (
                "table.xlsx",
                b"not a zip",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert response.status_code == 422
