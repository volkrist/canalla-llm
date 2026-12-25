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

import csv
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
            # A format descriptor such as "HTML-страницы" or "JSON-файл"
            # is not part of the following file name. Quoted names stay literal.
            if re.fullmatch(
                EXTENSIONS + r"(?:[-‑–](?:страниц\w*|файл\w*|документ\w*|отч[её]т\w*|page|file))?",
                candidate,
                re.IGNORECASE,
            ):
                break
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

# A specification that shows a JSON shape is stating a contract, not an example. These are the
# *structural* parts a deterministic check can verify without knowing the values: the required
# top-level keys, and for a list artefact the number of records the source implies.
JSON_OBJECT = re.compile(r"\{[^{}]{0,600}\}", re.S)
KEY_NAME = re.compile(r"[\"'`]([A-Za-z_][A-Za-z0-9_-]{1,40})[\"'`]\s*:")
ONE_PER_FILE = re.compile(
    r"(?i)(?:(?:one|1)\s+(?:line|row|entry|record)\s+(?:per|for each|for every)\s+"
    r"(?:(?P<dir1>[A-Za-z0-9_./\\-]+)\s+)?(?:file|item|record)s?"
    r"(?:\s+in\s+[`\"']?(?P<dir2>[A-Za-z0-9_./\\-]+)[`\"']?)?"
    r"|(?:одна|один|1)\s+(?:строка|строку|запись)\s+(?:на|для)\s+(?:каждый|каждого|каждые)\s+"
    r"(?:(?P<dir3>[A-Za-z0-9_./\\-]+)\s+)?(?:файл|файла|файлов)"
    r"(?:\s+в\s+[`\"']?(?P<dir4>[A-Za-z0-9_./\\-]+)[`\"']?)?)"
)
DEFAULT_INPUT_DIRS = ("inbox", "input", "inputs", "data", "src", "files", "docs")
# "For each file in `legacy/`, count its rows" is a *coverage* rule for the JSON map that follows.
FOR_EACH_FILE = re.compile(
    r"(?i)(?:for|for each|for every)\s+file\s+in\s+[`\"']?([A-Za-z0-9_./\\-]+)[`\"']?"
    r"|(?:для|по)\s+каждого\s+файла\s+в\s+[`\"']?([A-Za-z0-9_./\\-]+)[`\"']?"
)
# "count its data rows" is an arithmetic rule the product can recompute from the inputs.
COUNT_ROWS = re.compile(
    r"(?i)count\s+(?:its\s+|the\s+)?(?:data\s+)?rows|посчита\w*\s+(?:в\s+н[её]м\s+)?строк"
)
# A request that reads a directory and then asks for a file is asking for a *derived* artefact. Its
# content must come from those inputs, not from the request text repeated back.
READ_HINT = re.compile(
    r"(?i)прочит|разбер|собер|из файл|данны|read|parse|collect|derive|analyse|analyze|summary|итог"
)
SOURCE_DIR = re.compile(r"[`\"']?([A-Za-z0-9_.][A-Za-z0-9_./\\-]{1,80})/[`\"']?")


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


def _json_block(window: str) -> str:
    """The first balanced {...} in the text, bounded. Nested objects are part of the shape."""
    start = window.find("{")
    if start < 0:
        return ""
    depth = 0
    for offset, character in enumerate(window[start : start + 900]):
        if character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                return window[start : start + offset + 1]
    return ""


def _json_shape_near(text: str, name: str) -> list[str]:
    """Top-level keys of a JSON object the text shows next to this artefact."""
    position = text.casefold().find(name.casefold())
    if position < 0:
        return []
    block = _json_block(text[position : position + 900])
    if not block:
        return []
    keys: list[str] = []
    depth = 0
    for index, character in enumerate(block):
        if character in "{[":
            depth += 1
            if depth == 1 and character == "{":
                found = re.match(
                    r"\s*[\"']([A-Za-z_][A-Za-z0-9_-]{1,40})[\"']\s*:", block[index + 1 :]
                )
                if found and found.group(1) not in keys:
                    keys.append(found.group(1))
        elif character in "}]":
            depth -= 1
        elif depth == 1 and character == ",":
            found = re.match(
                r"\s*[\"']([A-Za-z_][A-Za-z0-9_-]{1,40})[\"']\s*:", block[index + 1 :]
            )
            if found and found.group(1) not in keys:
                keys.append(found.group(1))
    return keys[:12]


def _one_per_directory(text: str, base: Path | None) -> tuple[str, int] | None:
    """The directory a "one line per file" rule is about, and how many files it holds.

    Both word orders occur in real requests and specifications: "one line per inbox file",
    "one line per file in `inbox/`", «одна строка на каждый файл в `inbox/`». When the rule names
    no directory, the conventional input directory that actually exists is used; a rule that cannot
    be attached to a real directory is not a check and is ignored.
    """
    match = ONE_PER_FILE.search(text or "")
    if not match or base is None:
        return None
    groups = match.groupdict()
    directory = next(
        (groups.get(key) for key in ("dir1", "dir2", "dir3", "dir4") if groups.get(key)),
        None,
    )
    candidates = [directory] if directory else list(DEFAULT_INPUT_DIRS)
    for candidate in candidates:
        name = str(candidate).strip("`'\"").strip("./")
        if not name:
            continue
        try:
            path = base / name
            if not path.is_dir():
                continue
            files = [item for item in path.iterdir() if item.is_file()]
        except OSError:
            continue
        return name, len(files)
    return None


def _coverage_key(
    text: str, name: str, keys: list[str], base: Path | None
) -> tuple[str, str] | None:
    """The JSON map that must have one entry per file in a directory the text names.

    A specification says "For each file in `legacy/`, count its data rows" and then shows a shape
    with `legacy_rows: {<file name>: <rows>}`. The key that names the directory is the map under
    test; its entries must cover every real file. This is a coverage rule, not a value guess.
    """
    if base is None or not keys:
        return None
    match = FOR_EACH_FILE.search(text or "")
    if not match:
        return None
    directory = next((group for group in match.groups() if group), None)
    if not directory:
        return None
    name_only = str(directory).strip("`'\"").strip("./")
    try:
        if not (base / name_only).is_dir():
            return None
    except OSError:
        return None
    stem = name_only.casefold().rstrip("s")
    key = next((candidate for candidate in keys if stem in candidate.casefold()), None)
    if not key:
        return None
    return key, name_only


def _near_name(text: str, name: str, span: int = 320) -> str:
    """The clause that talks about this artifact.

    A rule belongs to the artifact it is stated for. Searching the whole document made "one line
    per inbox file" apply to `REPORT.md` as well, so a correct short report was judged to have 5
    lines instead of 20. The line containing the name is the clause; a multi-line paragraph falls
    back to a bounded window.
    """
    position = text.casefold().find(name.casefold())
    if position < 0:
        return text
    start = text.rfind("\n", 0, position) + 1
    end = text.find("\n", position)
    if end < 0:
        end = len(text)
    line = text[start:end]
    if len(line.strip()) >= len(name) + 8:
        return line
    return text[max(0, position - span) : position + span]


def _near_name_window(text: str, name: str, span: int = 600) -> str:
    """A wider window for a coverage rule: "for each file in `legacy/`" may sit one line above
    the JSON shape it governs, so a single line is too narrow."""
    position = text.casefold().find(name.casefold())
    if position < 0:
        return text
    return text[max(0, position - span) : position + span]


def artifacts_in(text: str, *, source: str = "prompt", base: Path | None = None) -> list[Obligation]:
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
            # "Create output.json from input.csv" names one output, not two.
            # A source must never need a write just to make verification succeed.
            mentions = list(re.finditer(r"(?<![\w./-])" + re.escape(name) + r"(?![\w/-])", window, re.I))
            if mentions and all(
                re.search(
                    r"(?i)\b(?:из|from)\s+(?:(?:файла|the file|file)\s+)?[«`'\"“]?$",
                    window[:hit.start()],
                )
                for hit in mentions
            ):
                if re.search(
                    r"(?i)\b(?:не (?:меняй|изменяй|изменять) (?:исходные данные|входные файлы)|"
                    r"do not (?:modify|change) (?:the )?(?:inputs|source files))\b",
                    text,
                ):
                    found.append(Obligation(kind="constraint", target=name, source=source))
                continue
            seen.add(name.casefold())
            detail: dict = {}
            local = _near_name(text, name)
            if name.casefold().endswith(".json"):
                keys = _json_shape_near(text, name)
                if keys:
                    detail["required_keys"] = keys
                coverage = _coverage_key(_near_name_window(text, name), name, keys, base)
                if coverage:
                    detail["per_file_key"], detail["per_file_dir"] = coverage
                    if COUNT_ROWS.search(local):
                        detail["per_file_value"] = "row_count"
            elif name.casefold().endswith((".md", ".txt", ".csv")):
                rule = _one_per_directory(local, base)
                if rule:
                    detail["one_per_directory"], detail["min_lines"] = rule
            found.append(
                Obligation(
                    kind="artifact",
                    target=name,
                    source=source,
                    detail=json.dumps(detail, ensure_ascii=True) if detail else "",
                )
            )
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


def spec_obligations(text: str, *, source: str, base: Path | None = None) -> list[Obligation]:
    """Artifacts a specification asks for. The same rule, applied to the spec's own text."""
    return artifacts_in(text, source=source, base=base)


def _csv_data_rows(path: Path) -> int | None:
    """Count data rows with a real CSV parser, not by counting newline characters.

    A quoted field may contain a newline, a UTF-8 BOM may prefix the header, and CRLF is normal on
    Windows. Counting non-empty physical lines therefore over-counts a legitimate file and made the
    model's correct answer look wrong. The first logical row is the header; every later non-empty
    record is data. A malformed file returns None so the caller reports it instead of guessing.
    """
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            first = True
            data_rows = 0
            for row in reader:
                if not any(cell.strip() for cell in row):
                    continue
                if first:
                    first = False
                    continue
                data_rows += 1
    except (OSError, UnicodeError, csv.Error):
        return None
    return data_rows


def _directory_contents(path: Path, prefix: str = "") -> dict[str, str]:
    """Content digest of every file that exists now, keyed relative to the task root."""
    skip_dirs = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".git"}
    skip_suffixes = {".pyc", ".pyo"}
    contents: dict[str, str] = {}
    base = prefix.strip("/")
    for item in sorted(path.rglob("*")):
        if not item.is_file():
            continue
        relative = item.relative_to(path)
        if any(part in skip_dirs for part in relative.parts):
            continue
        if item.suffix.lower() in skip_suffixes:
            continue
        key = relative.as_posix()
        contents[f"{base}/{key}" if base else key] = hashlib.sha256(item.read_bytes()).hexdigest()
    return contents


def digest_path(path: Path) -> str:
    """A content digest of a file or a whole directory tree (empty when it does not exist).

    A test run writes `__pycache__`, `.pytest_cache` and `*.pyc` into the tree. Those are not a
    user change, and including them made a protected `tests/` input look modified merely because
    the task ran its own tests. Generator a canonical source digest has the same rule.
    """
    if not path.exists():
        return ""
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    skip_dirs = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".git"}
    skip_suffixes = {".pyc", ".pyo"}
    rows = []
    for item in sorted(path.rglob("*")):
        if not item.is_file():
            continue
        relative = item.relative_to(path)
        if any(part in skip_dirs for part in relative.parts):
            continue
        if item.suffix.lower() in skip_suffixes:
            continue
        rows.append(f"{relative.as_posix()}:{hashlib.sha256(item.read_bytes()).hexdigest()}")
    return hashlib.sha256(chr(10).join(rows).encode()).hexdigest()


def collect(
    request: str, root: str | Path, *, read_specs: bool = True, record_baseline: bool = True
) -> list[dict]:
    """Every obligation this request implies, with a baseline for the constraints."""
    base = Path(root).resolve() if root else None
    obligations = artifacts_in(request, base=base)
    obligations += constraints_in(request)
    obligations += gui_in(request)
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
            known = {item.target.casefold(): item for item in obligations if item.kind == "artifact"}
            for item in spec_obligations(text, source=f"spec:{name}", base=base):
                existing = known.get(item.target.casefold())
                if existing is None:
                    obligations.append(item)
                    known[item.target.casefold()] = item
                    continue
                # The prompt often names the file while the specification carries the *rules*
                # ("one line per inbox file", the JSON shape, "for each file in legacy/"). The
                # first version dropped the specification for a target the prompt already named,
                # so a partial result had no content check to fail. Merge the rules instead.
                try:
                    merged = json.loads(existing.detail or "{}")
                except (TypeError, ValueError):
                    merged = {}
                if not isinstance(merged, dict):
                    merged = {}
                try:
                    extra = json.loads(item.detail or "{}")
                except (TypeError, ValueError):
                    extra = {}
                if isinstance(extra, dict):
                    merged.update(extra)
                existing.detail = json.dumps(merged, ensure_ascii=True) if merged else ""
            for item in constraints_in(text, source=f"spec:{name}"):
                if all(
                    not (other.kind == item.kind and other.target == item.target) for other in obligations
                ):
                    obligations.append(item)
    if base is not None:
        for item in obligations:
            if item.kind == "constraint":
                target_path = base / item.target
                if target_path.is_dir():
                    # A protected *directory* means its existing files must stay intact. Adding a
                    # new file (a test the request also asked for) is not a change to them; the
                    # old whole-tree digest counted the new entry and failed a legitimate task
                    # with `changed:tests`.
                    item.baseline = json.dumps(
                        _directory_contents(target_path, prefix=item.target), sort_keys=True
                    )
                else:
                    item.baseline = digest_path(target_path)
            elif item.kind == "artifact" and item.target and record_baseline:
                # A file that already existed is not automatically this task's result. Its digest is
                # recorded before any work, so `unmet` can tell "produced now" from "was already
                # there" and reject a pre-existing file that no content rule vouches for. The
                # review fallback for a task opened before obligations existed has no "before", so
                # it passes `record_baseline=False` and is judged by content only.
                try:
                    target_path = base / item.target
                    if target_path.is_file():
                        item.baseline = digest_path(target_path)
                except OSError:
                    pass
    if base is not None and READ_HINT.search(request or "") and _source_dirs(request, base):
        for item in obligations:
            if item.kind != "artifact":
                continue
            try:
                detail = json.loads(item.detail or "{}")
            except (TypeError, ValueError):
                detail = {}
            if not isinstance(detail, dict):
                detail = {}
            detail["derived"] = True
            item.detail = json.dumps(detail, ensure_ascii=True)
    return [item.as_dict() for item in obligations]


GUI_VERB = re.compile(
    r"(?i)(?<![\w-])(открой(?:те)?|открыть|запусти(?:те)?|запустить|open|launch|start)\s+"
    r"(?:(?:программу|приложение|программу-приложение|программу\s+приложение|app|application|program|the\s+app|the\s+program)\s+)?"
    r"([A-Za-zА-Яа-яЁё][\w.+-]{1,30})"
)
GUI_APP_WORD = re.compile(
    r"(?i)(программу|приложение|app|application|program)\s+([A-Za-zА-Яа-яЁё][\w.+-]{1,30})"
)
GUI_STOP = frozenset(
    {
        "файл", "файла", "файл.", "папку", "папка", "каталог", "проект", "репозиторий",
        "документ", "страницу", "сайт", "ссылку", "url", "ссыл", "браузер",
        "file", "folder", "directory", "project", "repo", "repository", "document", "page",
        "site", "link", "browser", "в", "во", "на", "из", "и", "the", "a", "an", "to",
        "меня", "нас", "его", "ее", "её", "эту", "этот", "это", "этот", "же",
        # The generic noun itself is never an application: «Запусти приложение (бэкенд…» must not
        # create an obligation no window can satisfy.
        "приложение", "приложения", "приложением", "программу", "программа", "программы",
        "app", "application", "program",
    }
)
GUI_KNOWN = {
    "блокнот": ("блокнот", "notepad"),
    "notepad": ("notepad", "блокнот"),
    "калькулятор": ("калькулятор", "calculator", "calc"),
    "calculator": ("calculator", "калькулятор", "calc"),
    "проводник": ("проводник", "explorer"),
    "explorer": ("explorer", "проводник"),
    "paint": ("paint",),
    "wordpad": ("wordpad",),
    "word": ("word",),
    "excel": ("excel",),
    "powerpoint": ("powerpoint",),
    "outlook": ("outlook",),
    "terminal": ("terminal", "терминал"),
    "терминал": ("терминал", "terminal"),
    "powershell": ("powershell",),
    "cmd": ("cmd", "command prompt"),
    "chrome": ("chrome", "chromium"),
    "edge": ("edge",),
    "firefox": ("firefox",),
    "opera": ("opera",),
    "vscode": ("visual studio code", "vscode"),
    "telegram": ("telegram",),
    "discord": ("discord",),
    "zoom": ("zoom",),
    "vlc": ("vlc",),
    "7-zip": ("7-zip", "7zip"),
    # Windows' DirectX Diagnostic Tool: its window title is localized ("Средство диагностики
    # DirectX"), so the executable name alone would never prove the window appeared.
    "dxdiag": ("dxdiag", "directx", "диагностик", "diagnostic"),
    "directx": ("directx", "dxdiag", "диагностик", "diagnostic"),
}


def _app_terms(name: str) -> tuple[str, ...]:
    value = name.strip("\"'«».,;:").casefold()
    if value.endswith((".exe", ".txt", ".md", ".png", ".json", ".py")):
        return ()
    if value in GUI_KNOWN:
        return GUI_KNOWN[value]
    return (value,) if value else ()


def _app_matches(name: str, haystack: str) -> bool:
    text = haystack.casefold()
    return any(term and term in text for term in _app_terms(name))


def gui_in(text: str, *, source: str = "prompt") -> list[Obligation]:
    """An explicit request to open or use an application window.

    A file that the task also asks for does not satisfy «Открой Блокнот», and the 14 Dec 2026 run
    was marked COMPLETED with no app window at all. Only the user's own explicit launch/open
    request becomes an obligation; a generic «открой файл» is not one.
    """
    found: list[Obligation] = []
    seen: set[str] = set()
    for match in GUI_VERB.finditer(text or ""):
        token = match.group(2).rstrip(".,;:")
        explicit = bool(re.search(r"(?i)(программ|приложен|\bapp\b|application|program)", match.group(0)))
        low = token.casefold()
        if low in GUI_STOP or len(token) < 2 or re.search(r"\.[A-Za-z]{2,5}$", token):
            continue
        if not explicit and low not in GUI_KNOWN and not token[:1].isupper():
            continue
        if low in seen:
            continue
        seen.add(low)
        found.append(Obligation(kind="gui", target=token, source=source))
    return found


def _gui_met(target: str, facts: dict | None, verification: dict | None) -> bool:
    items = (facts or {}).get("verified") or []
    for item in reversed(items):
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        if kind == "WINDOW_OBSERVED" and item.get("ok") is not False:
            hay = " ".join(
                str(window.get("title") or "") + " " + str(window.get("class_name") or "")
                for window in item.get("windows") or []
                if isinstance(window, dict)
            ).casefold()
            if _app_matches(target, hay):
                return True
        if kind == "WINDOW_ACTED" and item.get("ok") is True:
            hay = " ".join(
                str(item.get(key) or "") for key in ("window", "name", "observed")
            ).casefold()
            if _app_matches(target, hay):
                return True
    for evidence in (verification or {}).get("evidence") or []:
        if (
            isinstance(evidence, dict)
            and str(evidence.get("kind") or "") == "window_present"
            and evidence.get("ok") is True
        ):
            hay = (str(evidence.get("target") or "") + " " + str(evidence.get("observed") or "")).casefold()
            if _app_matches(target, hay):
                return True
    return False


def _source_dirs(request: str, base: Path) -> list[str]:
    found: list[str] = []
    for match in SOURCE_DIR.finditer(request or ""):
        name = match.group(1).strip("./")
        if not name or name.startswith("http"):
            continue
        try:
            if (base / name).is_dir() and name not in found:
                found.append(name)
        except OSError:
            continue
    return found


def unmet(
    obligations: list[dict],
    root: str | Path,
    *,
    request: str = "",
    facts: dict | None = None,
    verification: dict | None = None,
) -> list[str]:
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
            try:
                size = path.stat().st_size if path.is_file() else 0
            except OSError:
                # A check that cannot read the file is a failed check, not a pass.
                missing.append(target)
                continue
            if size == 0:
                missing.append(target)
                continue
            try:
                detail = json.loads(item.get("detail") or "{}")
            except (TypeError, ValueError):
                detail = {}
            if not isinstance(detail, dict):
                detail = {}
            semantic = bool(detail.get("required_keys") or detail.get("min_lines"))
            if path.suffix.lower() == ".json":
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    missing.append(f"invalid_json:{target}")
                else:
                    required = [str(key) for key in detail.get("required_keys") or [] if key]
                    if required and isinstance(payload, dict):
                        # A key is present when it has a value of the stated kind. An empty list or
                        # object is a legitimate value (no records found); null and "" are not.
                        absent = [
                            key
                            for key in required
                            if key not in payload or payload[key] in (None, "")
                        ]
                        if absent:
                            missing.append(f"json_keys:{target}:{','.join(absent[:5])}")
                    elif required:
                        missing.append(f"json_keys:{target}")
                    coverage_key = str(detail.get("per_file_key") or "")
                    coverage_dir = str(detail.get("per_file_dir") or "")
                    if coverage_key and coverage_dir and base is not None:
                        try:
                            wanted = {
                                item.name
                                for item in (base / coverage_dir).iterdir()
                                if item.is_file()
                            }
                        except OSError:
                            wanted = set()
                        value = payload.get(coverage_key) if isinstance(payload, dict) else None
                        if not isinstance(value, dict):
                            missing.append(f"json_coverage:{target}:{coverage_key}")
                        else:
                            absent = sorted(wanted - set(value))
                            if absent or (wanted and len(value) != len(wanted)):
                                missing.append(f"json_coverage:{target}:{coverage_key}")
                            elif detail.get("per_file_value") == "row_count":
                                wrong = []
                                for filename in sorted(wanted):
                                    counted = _csv_data_rows(base / coverage_dir / filename)
                                    raw = value.get(filename)
                                    try:
                                        stated = int(str(raw))
                                    except (TypeError, ValueError):
                                        wrong.append(filename)
                                        continue
                                    if counted is None or stated != counted:
                                        wrong.append(filename)
                                if wrong:
                                    missing.append(
                                        f"json_values:{target}:{coverage_key}:{','.join(wrong[:5])}"
                                    )
            minimum = int(detail.get("min_lines") or 0)
            if minimum > 0:
                try:
                    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
                except OSError:
                    lines = []
                if len(lines) < minimum:
                    missing.append(f"too_few_lines:{target}:{len(lines)}/{minimum}")
            if detail.get("derived") and request:
                try:
                    content = path.read_text(encoding="utf-8")
                except OSError:
                    content = ""
                if content and _restates(content, request):
                    missing.append(f"restates_request:{target}")
            baseline = str(item.get("baseline") or "")
            if baseline and not semantic and not _counted(missing, target):
                # No content rule proves this file is the requested result rather than a file that
                # merely happens to be there. Then the only honest evidence is that it changed.
                try:
                    current = digest_path(path)
                except OSError:
                    current = ""
                if current == baseline:
                    missing.append(f"pre_existing:{target}")
        elif kind == "gui":
            # An explicitly requested application window. A file that the task also asked for is
            # not evidence that the app was opened or driven.
            if not _gui_met(target, facts, verification):
                missing.append(f"gui_not_proven:{target}")
        elif kind == "constraint":
            baseline = str(item.get("baseline") or "")
            if not baseline:
                continue
            if baseline.startswith("{"):
                try:
                    expected = json.loads(baseline)
                except ValueError:
                    expected = {}
                changed = []
                for relative, wanted in (expected or {}).items():
                    key = str(relative).replace("\\", "/")
                    target_prefix = target.strip("/") + "/"
                    candidate = (
                        base / key
                        if base and key.startswith(target_prefix)
                        else (base / target / key if base else None)
                    )
                    current = digest_path(candidate) if candidate is not None else ""
                    if current != wanted:
                        changed.append(relative)
                if changed:
                    missing.append(f"changed:{target}")
            else:
                try:
                    current = digest_path(base / target) if base else ""
                except OSError:
                    current = ""
                if current != baseline:
                    missing.append(f"changed:{target}")
    return missing


def _counted(missing: list[str], target: str) -> bool:
    return any(entry == target or f":{target}:" in entry or entry.endswith(":" + target) for entry in missing)


def _restates(content: str, request: str) -> bool:
    """Is the artefact a paraphrase of the instruction instead of work on the inputs?"""
    lines = [" ".join(line.split()) for line in content.splitlines() if len(line.strip()) >= 12]
    if len(lines) < 3:
        return False
    haystack = " ".join(request.split()).casefold()
    if not haystack:
        return False
    verbatim = sum(1 for line in lines if line.casefold() in haystack)
    return verbatim >= max(3, int(len(lines) * 0.8))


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


def intervention(
    items: list[str],
    collected: list[dict],
    *,
    round: int = 1,
    russian: bool = True,
    max_total_chars: int = 12000,
) -> str:
    """The message that turns collected inputs into a deliverable.

    A real run read all 26 inputs correctly, a compaction dropped them, and every later turn
    re-read the same files until the window closed. A reminder that only names the missing files
    cannot break that loop: the model no longer holds the *data*. This message is the product's
    working memory — the model's own recorded results, consolidated and bounded — followed by the
    explicit instruction to produce. It never contains a computed answer.
    """
    listing = ", ".join(items[:8])
    lines: list[str] = []
    if russian:
        lines.append(
            f"Система: данные уже собраны, но обязательства не выполнены: {listing}. "
            "Ниже — ваши собственные результаты чтения (сокращённые). "
            "Не читайте эти файлы снова; на их основе создайте результат."
        )
    else:
        lines.append(
            f"System: the inputs are collected but the obligations are unmet: {listing}. "
            "Below are your own recorded read results (excerpts). "
            "Do not read these files again; produce the result from them."
        )
    budget = max_total_chars
    shown = 0
    for entry in collected:
        excerpt = str(entry.get("excerpt") or "").strip()
        path = str(entry.get("path") or "")
        sha = str(entry.get("sha256") or "")[:12]
        if not path or not excerpt:
            continue
        block = f"- {path} (sha256={sha}): {excerpt}"
        if len(block) > budget:
            break
        lines.append(block)
        budget -= len(block)
        shown += 1
    if russian:
        if round == 1:
            lines.append(
                "Сейчас создайте требуемые файлы: write_file с полным содержимым или один скрипт "
                "run_python, который их запишет, а затем проверьте результат."
            )
        elif round == 2:
            lines.append(
                "Повторное чтение не добавляет информации. Составьте результат из данных выше и "
                "запишите его (write_file или run_python). Затем проверьте созданные файлы."
            )
        else:
            lines.append(
                "Последняя попытка: немедленно запишите требуемые файлы из данных выше. Если это "
                "невозможно, объясните конкретную причину, а не повторяйте чтение."
            )
    else:
        lines.append(
            "Create the required files now: write_file with the full content, or one run_python "
            "script that writes them, then verify the result. Reading again adds nothing."
            if round == 1
            else "Writing is the next action; repeated reads cannot satisfy the obligation."
        )
    lines.append(f"(collected inputs shown: {shown})")
    return "\n".join(lines)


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
