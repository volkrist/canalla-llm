"""What the user asked to be *created*, so "done" cannot mean "I described it".

A real task asked for `index.md` and `totals.json` and was marked COMPLETED after three tool calls
that read `TASK.md` and listed a directory. Nothing was written, and the task said it was done. The
final review only knew about tests and "did anything run", so an answer that quoted the instructions
back was indistinguishable from work.

This module extracts the deliverable names an explicit request names, and the review refuses to
complete while one of them is missing. It is deliberately narrow: a create verb and a file name with
a known extension have to appear in the same clause, because a false "you forgot a file" is as
expensive as a false "done".
"""

from __future__ import annotations

import re
from pathlib import Path

CREATE_VERB = (
    r"(?:созда\w*|сдела\w*|запиш\w*|запис\w*|сохран\w*|сгенерир\w*|постро\w*|собер\w*|"
    r"create|creates|make|write|writes|save|saves|generate|generates|produce|produces|build|builds)"
)
FILE_NAME = re.compile(
    r"`?([A-Za-z0-9_./@-]+\.(?:md|json|txt|csv|ya?ml|py|html?|xml|ini|cfg|toml|log))`?",
    re.IGNORECASE,
)
# A window after the verb, not a sentence: `index.md` itself contains the period that a sentence
# splitter would use, and the second deliverable usually follows the first.
WINDOW_CHARS = 140
CLAUSE_END = re.compile(r"\n|\.\s")


def deliverables(request: str) -> list[str]:
    """File names the request explicitly asks to create, in order, without duplicates."""
    if not request:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for verb in re.finditer(CREATE_VERB, request, re.IGNORECASE):
        window = request[verb.end() : verb.end() + WINDOW_CHARS]
        cut = CLAUSE_END.search(window)
        if cut:
            window = window[: cut.start()]
        for match in FILE_NAME.finditer(window):
            name = match.group(1).replace("\\", "/")
            if name.startswith("./"):
                name = name[2:]
            key = name.casefold()
            if key in seen:
                continue
            seen.add(key)
            found.append(name)
    return found


def missing_deliverables(request: str, root: str | Path) -> list[str]:
    """Which of the requested files do not exist (or are empty) under ``root``.

    A path that escapes the workspace is reported as missing: a deliverable outside the workspace
    is not something this product can prove it wrote.
    """
    base = Path(root).resolve() if root else None
    missing: list[str] = []
    for name in deliverables(request):
        if base is None:
            missing.append(name)
            continue
        candidate = (base / name).resolve()
        try:
            candidate.relative_to(base)
        except ValueError:
            missing.append(name)
            continue
        if not candidate.is_file() or candidate.stat().st_size == 0:
            missing.append(name)
    return missing
