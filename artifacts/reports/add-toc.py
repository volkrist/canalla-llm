"""Add a table of contents to a rendered report (self-contained, no external assets)."""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path


def main(source: Path, target: Path) -> int:
    text = source.read_text(encoding="utf-8")
    headings = list(re.finditer(r"<h2>(.*?)</h2>", text, re.S))
    if not headings:
        target.write_text(text, encoding="utf-8")
        return 0
    entries = []
    pieces = []
    cursor = 0
    for index, match in enumerate(headings, start=1):
        title = re.sub(r"<[^>]+>", "", match.group(1)).strip()
        slug = f"section-{index}"
        pieces.append(text[cursor : match.start()])
        pieces.append(f'<h2 id="{slug}">{match.group(1)}</h2>')
        cursor = match.end()
        entries.append(f'<li><a href="#{slug}">{html.escape(title)}</a></li>')
    pieces.append(text[cursor:])
    text = "".join(pieces)
    toc = (
        '<nav class="toc"><h2>Оглавление</h2><ol>'
        + "".join(entries)
        + "</ol></nav>"
    )
    style = (
        "<style>.toc{background:#f8fafc;border:1px solid #e3e7ec;border-radius:12px;"
        "padding:10px 22px;margin:24px 0}.toc h2{border:0;margin:8px 0 6px;font-size:1.1rem}"
        ".toc ol{margin:6px 0 10px}.toc a{text-decoration:none}</style>"
    )
    # Put the TOC after the first horizontal rule (the summary ends there).
    marker = text.find("<hr")
    insert_at = text.find(">", marker) + 1 if marker >= 0 else text.find("</h1>") + 5
    text = text[:insert_at] + style + toc + text[insert_at:]
    target.write_text(text, encoding="utf-8")
    print(f"toc entries={len(entries)} -> {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
