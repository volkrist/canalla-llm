"""What the task promised, kept as data instead of as a sentence in the transcript.

A real run read `TASK.md`, listed a directory, answered with the text of `TASK.md` and was marked
COMPLETED: no `index.md`, no `totals.json`. The review only knew about tests and "did anything run",
so an answer that quoted the instructions was indistinguishable from work.

The first guard looked for a create-verb and a file name in the *prompt*. That is one case of a
larger one. A task's obligations can come from the prompt, from a specification the task was told to
follow, from an attachment, or from a correction the user makes later. They have to survive
compaction and they have to be *checked*, not asserted by the model.

This module keeps them small and honest:

``artifact``     a file the task promised to produce — existence, non-emptiness, valid JSON where
                 the name says JSON
``constraint``   an input the task must not change — a content digest taken when the task opened
``verification`` a claim the task must be able to support — recorded, not guessed

Nothing here invents obligations: an artifact needs an explicit create-verb and a file name in the
same clause, and a constraint needs an explicit "do not modify" form. A false "you forgot a file"
costs as much as a false "done".
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

CREATE_VERB = (
    r"(?:созда\w*|сдела\w*|запиш\w*|запис\w*|сохран\w*|сгенерир\w*|постро\w*|собер\w*|"
    r"create|creates|make|write|writes|save|saves|generate|generates|produce|produces|build|builds)"
)
# Cyrillic names, spaces and a nested path are all real (`Отчёт финал.md`, `docs/notes.md`).
# A *bare* name is one token: letting the character class swallow spaces made the extractor record
# phrases as files — a real run demanded a file literally named "его содержимое в t4l_out.txt" and
# a correct task was marked FAILED. A name that really contains a space is quoted, and the quoted
# form keeps it whole.
EXTENSIONS = r"(?:md|json|txt|csv|ya?ml|py|html?|xml|ini|cfg|toml|log|pdf|docx|xlsx)"
QUOTED_FILE = re.compile(
    r"[`\"'«\u2018\u201c]([^`\"'»\u2019\u201d\n]{1,140}\." + EXTENSIONS + r")[`\"'»\u2019\u201d]",
    re.IGNORECASE,
)
BARE_FILE = re.compile(
    r"(?<![\w./\\-])([A-Za-z\u0410-\u042f\u0430-\u044f\u0401\u04510-9_./@\\-]+\." + EXTENSIONS + r")(?![\w])",
    re.IGNORECASE,
)
NAME_TOKEN = re.compile(r"[^\s]+")
TRAILING_PUNCT = ".,;:!?)]}»\"'"
EXTENSION_END = re.compile(r"\." + EXTENSIONS + r"$", re.IGNORECASE)
WORD_ONLY = re.compile(r"^[^\W\d_][\w-]*$", re.IGNORECASE)


def _bare_names_in(window: str) -> list[str]:
    """A token that ends with a known extension, plus the Capitalized words before it.

    A file name really can contain a space (`Отчёт финал.md`), and that name begins with a
    capital. A phrase does not: the words before a real name are lowercase (`его содержимое в
    t4l_out.txt`, `модуль calc.py`), so the extension token is the whole name. Extending only over
    title-case words keeps both true without a dictionary.
    """
    tokens = [match.group(0).rstrip(TRAILING_PUNCT) for match in NAME_TOKEN.finditer(window or "")]
    names: list[str] = []
    for index, token in enumerate(tokens):
        if not EXTENSION_END.search(token):
            continue
        parts = [token]
        cursor = index - 1
        while cursor >= 0:
            candidate = tokens[cursor]
            if not WORD_ONLY.match(candidate) or not candidate[:1].isupper():
                break
            parts.insert(0, candidate)
            cursor -= 1
        names.append(" ".join(parts))
    return names


WINDOW_CHARS = 160
CLAUSE_END = re.compile(r"\n|\.\s")

CONSTRAINT = re.compile(
    r"(?i)(?:не\s+(?:меня\w*|изменя\w*|трога\w*|редактир\w*|перезапис\w*)|do\s+not\s+"
    r"(?:modify|change|edit|touch|overwrite)|don't\s+(?:modify|change|edit|touch))\s+"
    r"(:?[^\n.]{1,120})"
)
SPEC_HINT = re.compile(
    r"(?i)(?:выполни\w*\s+(?:его|их|все|шаги)?[^\n.]{0,40}|follow\s+[^\n.]{0,30})?"
    r"(TASK\.md|README\.md|SPEC\.md|INSTRUCTIONS\.md)"
)
MAX_SPEC_CHARS = 20000


@dataclass
class Obligation:
    kind: str
    target: str
    source: str
    detail: str = ""
    baseline: str = ""
    met: bool | None = None

    def as_dict(self) -> dict:
        return asdict(self)


PREPOSITION = re.compile(r"(?i)^(?:в|во|на|из|для|in|into|inside|within|the|at)\s+")


def _clean(name: str) -> str:
    value = PREPOSITION.sub("", name.strip())
    value = value.strip().strip("`'\"").replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    return value


def artifacts_in(text: str, *, source: str = "prompt") -> list[Obligation]:
    """Files an explicit create-verb asks for, within one clause of the verb."""
    found: list[Obligation] = []
    seen: set[str] = set()
    for verb in re.finditer(CREATE_VERB, text or "", re.IGNORECASE):
        window = text[verb.end() : verb.end() + WINDOW_CHARS]
        cut = CLAUSE_END.search(window)
        if cut:
            window = window[: cut.start()]
        candidates: list[str] = []
        for match in QUOTED_FILE.finditer(window):
            candidates.extend(re.split(r"\s+(?:и|and|or|либо)\s+", match.group(1)))
        quoted = {item.casefold() for item in candidates}
        for bare in _bare_names_in(window):
            # `Отчёт финал.md` also contains the bare token `финал.md`; the quoted name wins.
            if any(item.endswith(bare.casefold()) for item in quoted):
                continue
            candidates.append(bare)
        for part in candidates:
            name = _clean(part)
            if not name or "/" in name and " " in name.strip("/"):
                continue
            if name.casefold() in seen:
                continue
            seen.add(name.casefold())
            found.append(Obligation(kind="artifact", target=name, source=source))
    return found


def constraints_in(text: str, *, source: str = "prompt") -> list[Obligation]:
    """Inputs the request says must not change."""
    found: list[Obligation] = []
    for match in CONSTRAINT.finditer(text or ""):
        phrase = match.group(1)
        # `inbox/ и legacy/` is two constraints, and a bare directory carries no extension.
        for token in re.split(r",|\s+и\s+|\s+and\s+|\s+or\s+|\s+либо\s+|;", phrase):
            name = _clean(re.sub(r"[^\wА-Яа-яЁё./@ -]", "", token))
            name = name.strip(" .")
            if not name or len(name) < 2:
                continue
            if name.casefold() in {"the", "it", "это", "его", "их", "тесты", "tests"}:
                continue
            # "anything in inbox/" is a phrase: the target is the last token.
            if " " in name:
                name = name.split()[-1]
            found.append(Obligation(kind="constraint", target=name, source=source))
    return found


def spec_obligations(text: str, *, source: str) -> list[Obligation]:
    """Artifacts a specification asks for. The same rule, applied to the spec's own text."""
    return artifacts_in(text, source=source)


def digest_path(path: Path) -> str:
    """A content digest of a file or a whole directory tree (empty when it does not exist)."""
    if not path.exists():
        return ""
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    rows = []
    for item in sorted(path.rglob("*")):
        if item.is_file():
            rows.append(
                f"{item.relative_to(path).as_posix()}:{hashlib.sha256(item.read_bytes()).hexdigest()}"
            )
    return hashlib.sha256(chr(10).join(rows).encode()).hexdigest()


def collect(request: str, root: str | Path, *, read_specs: bool = True) -> list[dict]:
    """Every obligation this request implies, with a baseline for the constraints."""
    base = Path(root).resolve() if root else None
    obligations = artifacts_in(request)
    obligations += constraints_in(request)
    if read_specs and base is not None:
        for match in SPEC_HINT.finditer(request or ""):
            name = match.group(1)
            path = base / name
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")[:MAX_SPEC_CHARS]
            except OSError:
                continue
            known = {item.target.casefold() for item in obligations if item.kind == "artifact"}
            for item in spec_obligations(text, source=f"spec:{name}"):
                if item.target.casefold() not in known:
                    obligations.append(item)
            for item in constraints_in(text, source=f"spec:{name}"):
                if all(
                    not (other.kind == item.kind and other.target == item.target) for other in obligations
                ):
                    obligations.append(item)
    if base is not None:
        for item in obligations:
            if item.kind == "constraint":
                item.baseline = digest_path(base / item.target)
    return [item.as_dict() for item in obligations]


def unmet(obligations: list[dict], root: str | Path) -> list[str]:
    """Which obligations are demonstrably not satisfied, named for the model and the user."""
    base = Path(root).resolve() if root else None
    missing: list[str] = []
    for item in obligations or []:
        kind, target = item.get("kind"), str(item.get("target") or "")
        if not target:
            continue
        if kind == "artifact":
            path = (base / target).resolve() if base else None
            if path is None:
                missing.append(target)
                continue
            try:
                path.relative_to(base)  # type: ignore[arg-type]
            except (ValueError, TypeError):
                missing.append(target)
                continue
            if not path.is_file() or path.stat().st_size == 0:
                missing.append(target)
                continue
            if path.suffix.lower() == ".json":
                try:
                    json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    missing.append(f"invalid_json:{target}")
        elif kind == "constraint":
            current = digest_path(base / target) if base else ""
            if item.get("baseline") and current != item["baseline"]:
                missing.append(f"changed:{target}")
    return missing


def unresolved(obligations: list[dict]) -> int:
    return sum(1 for item in obligations or [] if item.get("met") is not True)


def reminder(items: list[str], *, russian: bool = True) -> str:
    """What the model is told when it stops with an obligation still open.

    This names the *work*, never the answer: a reminder that supplied the expected content would
    turn a check into a hint. The loop may send it a bounded number of times and then let the
    honest FAILED verdict stand.
    """
    listing = ", ".join(items[:8])
    if russian:
        return (
            f"Система: обязательства задачи ещё не выполнены: {listing}. "
            "Продолжайте работу инструментами и проверьте результат. Не сообщайте о завершении, "
            "пока этого нет."
        )
    return (
        f"System: the task's obligations are not met yet: {listing}. "
        "Continue with tools and verify the result; do not report completion until they exist."
    )


@dataclass
class ObligationSet:
    """The task's promise as a value that can be carried through compaction."""

    items: list[dict] = field(default_factory=list)

    def add(self, extra: list[dict], *, root: str | Path) -> int:
        known = {(item["kind"], item["target"].casefold()) for item in self.items}
        added = 0
        base = Path(root).resolve() if root else None
        for item in extra:
            key = (item["kind"], str(item["target"]).casefold())
            if key in known:
                continue
            if item["kind"] == "constraint" and base is not None and not item.get("baseline"):
                item["baseline"] = digest_path(base / item["target"])
            self.items.append(item)
            known.add(key)
            added += 1
        return added

    def summary(self) -> list[str]:
        return [
            f"{item.get('kind')}: {item.get('target')}"
            + (f" ({item.get('source')})" if item.get("source") not in {None, "", "prompt"} else "")
            for item in self.items
        ]
