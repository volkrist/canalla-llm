"""Parser subprocess boundary: time bounded, no network, bounded output."""

import json
import logging
import re
import subprocess
import sys
import zipfile
from abc import ABC, abstractmethod
from pathlib import Path


class ExtractionError(Exception):
    pass


class DocumentExtractor(ABC):
    @abstractmethod
    def extract(self, path: Path, extension: str, max_chars: int) -> list[dict]: ...


class LocalExtractor(DocumentExtractor):
    def extract(self, path, extension, max_chars):
        try:
            result = subprocess.run(
                [sys.executable, "-m", "app.documents.extract", str(path), extension, str(max_chars)],
                capture_output=True,
                timeout=45,
                check=False,
            )
            if result.returncode != 0:
                # The public message is for the user; the parser's own stderr is the diagnosis an
                # operator needs. It is bounded and contains no secret (a local file parse).
                logging.getLogger(__name__).warning(
                    "document_extract_failed returncode=%s stderr=%s",
                    result.returncode,
                    (result.stderr or b"")[-800:].decode("utf-8", "replace"),
                )
                raise ExtractionError(
                    "Не удалось извлечь текст. Проверьте формат, размер и наличие текста; OCR не поддерживается."
                )
            return json.loads(result.stdout)
        except (subprocess.TimeoutExpired, ValueError) as error:
            raise ExtractionError("Извлечение текста превысило лимит ресурсов.") from error


def extract_local(path, extension, max_chars):
    parts, size = [], 0

    def append(text, page=None, section=None):
        nonlocal size
        text = re.sub(r"[^\S\n]+", " ", text.replace("\x00", "")).strip()
        text = re.sub(r"\n{3,}", "\n\n", text)
        size += len(text)
        if size > max_chars:
            raise ExtractionError("Text limit")
        if text:
            parts.append({"content": text, "page_number": page, "section_title": section})

    if extension in {"txt", "md"} or extension in {
        "xml",
        "toml",
        "ini",
        "cfg",
        "conf",
        "env",
        "log",
        "py",
        "js",
        "mjs",
        "cjs",
        "ts",
        "tsx",
        "jsx",
        "rs",
        "go",
        "java",
        "kt",
        "c",
        "h",
        "cpp",
        "hpp",
        "cs",
        "rb",
        "php",
        "sh",
        "bash",
        "ps1",
        "sql",
        "html",
        "css",
        "scss",
        "vue",
        "svelte",
        "dockerfile",
        "makefile",
        "gitignore",
    }:
        text = Path(path).read_bytes().decode("utf-8-sig", errors="strict")
        section = None
        for paragraph in re.split(r"\n\s*\n", text):
            if extension == "md" and re.match(r"^#{1,6} ", paragraph):
                section = paragraph.splitlines()[0].lstrip("# ")[:255]
            append(paragraph, section=section)
    elif extension == "csv":
        import csv

        with open(path, "r", encoding="utf-8-sig", errors="strict", newline="") as handle:
            rows = csv.reader(handle)
            header = next(rows, None)
            if header:
                append(" | ".join(cell.strip() for cell in header), section="header")
            for index, row in enumerate(rows):
                if index >= 20000:
                    append("(truncated at 20000 data rows)")
                    break
                append(" | ".join(cell.strip() for cell in row))
    elif extension in {"json", "ipynb"}:
        import json as json_module

        payload = json_module.loads(Path(path).read_text(encoding="utf-8-sig"))
        append(json_module.dumps(payload, ensure_ascii=False, indent=2))
    elif extension in {"yaml", "yml"}:
        try:
            import yaml

            payload = yaml.safe_load(Path(path).read_text(encoding="utf-8-sig"))
            append(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False))
        except Exception:  # noqa: BLE001 - a malformed file is still readable as text
            append(Path(path).read_text(encoding="utf-8-sig", errors="replace"))
    elif extension == "pdf":
        from pypdf import PdfReader

        reader = PdfReader(path)
        if reader.is_encrypted or len(reader.pages) > 500:
            raise ExtractionError("Unsupported PDF")
        for index, page in enumerate(reader.pages):
            append(page.extract_text(), index + 1)
    elif extension == "docx":
        from docx import Document

        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 2000 or sum(x.file_size for x in entries) > 50 * 1024 * 1024:
                raise ExtractionError("Archive limit")
            if any(
                x.file_size > 10 * 1024 * 1024 or x.file_size / max(x.compress_size, 1) > 200 for x in entries
            ):
                raise ExtractionError("Archive ratio limit")
            if "word/document.xml" not in archive.namelist():
                raise ExtractionError("Not DOCX")
        document = Document(path)
        section = None
        for paragraph in document.paragraphs:
            if paragraph.style and (paragraph.style.name or "").startswith("Heading"):
                section = paragraph.text[:255]
            append(paragraph.text, section=section)
        for table in document.tables:
            for row in table.rows:
                append(" | ".join(cell.text for cell in row.cells))
    elif extension == "xlsx":
        from openpyxl import load_workbook

        # Attachments are stored under a key with no extension, and openpyxl infers the format
        # from the path suffix. A file object carries the content, not the name.
        with open(path, "rb") as handle:
            workbook = load_workbook(handle, read_only=True, data_only=True)
            try:
                for sheet in workbook.worksheets:
                    append(f"[sheet: {sheet.title}]", section=sheet.title)
                    for row in sheet.iter_rows(values_only=True):
                        values = ["" if value is None else str(value) for value in row]
                        if any(value.strip() for value in values):
                            append(" | ".join(values))
            finally:
                workbook.close()
    else:
        raise ExtractionError("Unsupported format")
    if not parts:
        raise ExtractionError("No extractable text")
    return parts


if __name__ == "__main__":
    try:
        from .parser_limits import limit_parser_memory

        limit_parser_memory()
        sys.stdout.buffer.write(
            json.dumps(extract_local(sys.argv[1], sys.argv[2], int(sys.argv[3])), ensure_ascii=False).encode(
                "utf-8"
            )
        )
    except Exception as error:  # noqa: BLE001 - the message is the operator's only diagnosis
        sys.stderr.write(f"{type(error).__name__}: {error}\n")
        sys.exit(1)
