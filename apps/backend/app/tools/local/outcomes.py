"""Bounded independent checks for work with an explicit source and destination."""
import hashlib
import json
import re
from html.parser import HTMLParser
from pathlib import Path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def identify(prompt, root):
    if not root or not prompt:
        return None
    # Never infer a destination from a path in a different directory or from a URL.
    def unique(pattern):
        names = set(re.findall(pattern, prompt, re.I))
        return names.pop() if len(names) == 1 else ""

    src = unique(r"(?<![\w./\\-])([\w-]+\.zip)\b")
    dest = unique(r'(?:распакуй|извлеки|распаковать|extract)\b[^\n]{0,80}?(?:\bв\s+(?:(?:новую\s+)?папку\s+)?|into\s+)[«"]?([\w-]+)(?=[»"\s,]|[.](?:$|\s)|$)')
    kind = ""
    if (src and dest and re.search(r"(?i)\b(?:установи|разверни|install)\b", prompt)
            and re.search(r"(?i)интерфейс|через меню|графическ|\bGUI\b", prompt)
            and re.search(r"(?i)локально|переносну|portable|только в (?:этой|рабочей) папке", prompt)
            and not re.search(r"(?i)\bне\s+(?:установ|распаков|распакуй|извлек|скачив)|\b(?:tar|winrar|tor|тор)\b|парол|кроме|только файл", prompt)):
        kind = "extract"
    elif re.search(r"(?i)подсветк|highlight", prompt) and ".venv" in prompt and re.search(
        r"(?i)встроенн\w* стил|inline css", prompt
    ):
        src = unique(r"(?i)(?:из|from)\s+([\w-]+\.(?:py|js|ts|java|cpp|rs|css))\b")
        dest = unique(r"(?<![\w./\\-])([\w-]+\.html?)\b")
        kind = "highlight"
    elif (".venv" in prompt and re.search(r"(?i)\b(?:установи|install)\b", prompt)
          and re.search(r"(?i)\.md\b", prompt)):
        src = unique(r"(?<![\w./\\-])([\w-]+\.md)\b")
        dest = unique(r"(?<![\w./\\-])([\w-]+\.html?)\b")
        kind = "markdown"
    elif re.search(r"(?i)исправ\w*|repair|fix", prompt) and re.search(r"\btest_\w+\.py\b", prompt):
        src = unique(r"(?i)(?:из|from)\s+([\w-]+\.(?:csv|tsv))\b")
        dest = unique(r"(?i)(?:получить|получи|создай|создать|produce|generate)\s+([\w-]+\.json)\b")
        kind = "report"
    elif (".venv" in prompt and re.search(r"(?i)\bpypi\b", prompt)
          and re.search(r"(?i)\b(?:установи|install)\b", prompt)
          and re.search(r"(?i)на месте|сам файл|сам [\w-]+\.py|in.place", prompt)
          and re.search(r"(?i)отформатируй|отсортируй|format|sort", prompt)
          and not re.search(r"(?i)не меняй|не изменяй|не установ|не трогай|do not|don't", prompt)):
        src = dest = unique(r"(?<![\w./\\-])([\w-]+\.py)\b")
        kind = "imports" if re.search(r"(?i)импорт|imports", prompt) else "format"
    if not (kind and src and dest) or re.search(r"(?i)\b(?:также|ещё|ещё один|additionally|also)\b", prompt):
        return None
    folder = Path(root).resolve()
    source, target = folder / src, folder / dest
    try:
        if ((target.exists() and src != dest) or target.is_symlink() or not source.is_file()
                or source.is_symlink() or source.resolve().parent != folder
                or source.stat().st_size > 32_000_000 or target.is_reserved()):
            return None
        if kind in {"format", "imports"}:
            if source.stat().st_nlink != 1 or source.stat().st_size > 250000:
                return None
            return dict(kind=kind, source=src, dest=dest, sha256=digest(source), tree=structure(source, kind))
        return dict(kind=kind, source=src, dest=dest, sha256=digest(source))
    except (OSError, SyntaxError, ValueError, RecursionError):
        return None


def structure(path, kind, check=False):
    import ast

    tree = ast.parse(path.read_text("utf-8-sig"))
    if kind == "imports":
        imports = [node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))]
        ordered = sorted(imports, key=lambda node: ast.unparse(node).casefold())
        if check and (not imports or ordered != imports):
            return ""
        tree.body = ordered + [node for node in tree.body if node not in imports]
    return hashlib.sha256(ast.dump(tree).encode()).hexdigest()


class Highlight(HTMLParser):
    def __init__(self):
        super().__init__()
        self.pre = self.style = self.spans = 0
        self.line_numbers = False
        self.content, self.css = [], []
        self.remote = False

    def handle_starttag(self, tag, attrs):
        if tag == "td":
            self.line_numbers = dict(attrs).get("class") == "linenos"
        self.pre += tag == "pre"
        self.style += tag == "style"
        if tag == "span" and self.pre:
            self.spans += 1
            self.css.append(dict(attrs).get("style") or "")
        self.remote |= tag in {"script", "iframe", "link", "img", "object", "embed"}

    def handle_endtag(self, tag):
        if tag == "td":
            self.line_numbers = False
        self.pre -= tag == "pre"
        self.style -= tag == "style"

    def handle_data(self, data):
        if self.pre and not self.line_numbers:
            self.content.append(data)
        if self.style:
            self.css.append(data)


class Document(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text, self.tags, self.links = [], [], []
        self.active = []
        self.unsafe = False

    def handle_starttag(self, tag, attrs):
        self.unsafe |= tag in {"script", "iframe", "link", "img", "object", "embed"} or any(
            k.startswith("on") for k, _ in attrs)
        if tag == "a":
            self.links.append(dict(attrs).get("href"))
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6", "strong", "a"}:
            self.active.append((tag, len(self.text)))

    def handle_data(self, data):
        self.text.append(data)

    def handle_endtag(self, tag):
        if self.active and tag == self.active[-1][0]:
            _, i = self.active.pop()
            self.tags.append((tag, "".join(self.text[i:]).strip()))


def markdown_matches(source, result):
    doc = Document()
    doc.feed(result)
    doc.close()
    if doc.unsafe or doc.active or not source.strip():
        return False
    links = re.findall(r"\[([^]]+)\]\((https?://[^)\s]+)\)", source)
    bold = re.findall(r"\*\*([^*]+)\*\*", source)
    headings = re.findall(r"^(#{1,6})\s+(.+)$", source, re.M)
    expected = [("h" + str(len(h)), t.strip()) for h, t in headings]
    expected += [("strong", t) for t in bold] + [("a", label) for label, _ in links]
    plain = re.sub(r"(?m)^#{1,6}\s+", "", source).replace("**", "")
    plain = re.sub(r"\[([^]]+)\]\((https?://[^)\s]+)\)", r"\1", plain)
    return (bool(expected) and sorted(expected) == sorted(doc.tags) and doc.links == [v for _, v in links]
            and plain.split() == "".join(doc.text).split())


def checked_output(spec, root):
    if not spec or not root:
        return None
    folder = Path(root).resolve()
    a, b = folder / spec["source"], folder / spec["dest"]
    if spec["kind"] in {"imports", "format"}:
        try:
            if a.resolve() != a or not a.is_file() or a.stat().st_nlink != 1 or a.stat().st_size > 500000:
                return None
            current = digest(a)
            if current != spec["sha256"] and structure(a, spec["kind"], True) == spec["tree"]:
                return current
        except (ValueError, OSError, SyntaxError, RecursionError):
            pass
        return None
    try:
        if (any(p.is_symlink() or p.resolve().parent != folder for p in (a, b))
                or not b.is_file() or b.stat().st_size > 8_000_000 or digest(a) != spec["sha256"]):
            return None
        raw = b.read_bytes()
        text = raw.decode("utf-8-sig")
        if spec["kind"] == "report":
            obj = json.loads(text)
            if not isinstance(obj, (dict, list)) or not obj:
                return None
        elif spec["kind"] == "markdown":
            if not markdown_matches(a.read_text(encoding="utf-8-sig"), text):
                return None
        elif spec["kind"] == "highlight":
            html = Highlight()
            html.feed(text)
            html.close()
            css = "".join(html.css).lower()
            expected = a.read_text(encoding="utf-8-sig").rstrip("\r\n")
            if (html.pre or html.remote or not html.spans or "color:" not in css.replace(" ", "")
                    or "url(" in css or "@import" in css or not expected
                    or "".join(html.content).replace("\r\n", "\n").rstrip("\r\n") != expected):
                return None
        else:
            return None
        return hashlib.sha256(raw).hexdigest()
    except (ValueError, OSError, RecursionError, AssertionError):
        return None


def ready(row):
    facts, verification = row.facts or {}, row.verification or {}
    spec = facts.get("output_spec")
    root = (facts.get("scope") or {}).get("primary_root")
    if not spec or not root or facts.get("verification_stale") or not verification.get("evidence_ok"):
        return False
    if spec["kind"] == "extract":
        from .desktop_flow import extraction_verified

        return extraction_verified(spec, root, facts)
    if spec["kind"] == "report":
        if not (facts.get("tests_passed") and verification.get("tests") == "passed"
                and facts.get("file_hashes") and facts.get("output_process")):
            return False
    elif not any(
        x.get("kind") == "PROJECT_DEPENDENCY" and x.get("version") and x.get("source_tool_run_id")
        for x in facts.get("verified", [])
    ) or not facts.get("output_process"):
        return False
    return bool(facts.get("checked_digest") and checked_output(spec, root) == facts["checked_digest"])



def next_hint(facts, prompt):
    spec = facts.get("output_spec") or {}
    items = facts.get("verified") or []
    if spec.get("kind") in {"report", "highlight", "markdown"}:
        if spec["kind"] == "report":
            if not facts.get("file_hashes"):
                step = "Inspect the input and tests. Fix the program using patch_file or write_file."
            elif not facts.get("tests_passed"):
                step = "Run the project's real test suite with -m unittest or -m pytest. Fix failures."
            elif not facts.get("output_process"):
                step = "Execute the corrected report in the workspace to produce the requested JSON."
            else:
                step = "Read back the generated JSON. Resolve only recorded verification failures."
        elif not any(x.get("kind") == "PROJECT_DEPENDENCY" for x in items):
            step = "Use install_dependency for the chosen package after requested research."
        elif not facts.get("output_process"):
            step = "Read the installed console tool help, then run it with the observed options."
        else:
            step = "Verify the requested output format and content against the original."
        return (f"Output: {spec['dest']}. Next: {step} The controller checks the original input and output. "
                "Do not invent tests, extra scripts, git requirements or declare another contract.")
    if facts.get("application_learned") and not facts.get("application_used"):
        return ("The application is installed. Help and reading files are not execution. Use the selected "
                "program on the requested input now, then verify_result. Do not redefine the goal or search again.")
    if items and items[-1].get("kind") == "PROJECT_DEPENDENCY" and items[-1].get("executables"):
        return ("Installation verified. Choose a command and read --help once. Follow the actual usage: "
                + json.dumps(items[-1]["executables"], ensure_ascii=False))
    if not re.search(r"(?i)графическ|интерфейс|меню|desktop app|\bGUI\b", prompt or ""):
        return ""
    for entry in reversed(items):
        if entry.get("kind") == "WINDOW_ACTED" and entry.get("ok"):
            if entry.get("action") == "expand":
                return "Choose the exact command from the observed menu. Do not guess keyboard shortcuts."
            return ("Observe the effect before another action. Use window_inspect list_elements on the same "
                    "handle. A dialog can be a child Window. Use its handle and observed automation_id. "
                    "If the result is on disk, verify that file instead of repeating the action.")
        if entry.get("kind") == "WINDOW_OBSERVED":
            return ("Use the observed window handle. Prefer an exact automation_id or a visible menu command. "
                    "Inspect an unknown menu using window_act expand, then invoke the observed label.")
        if entry.get("kind") == "PROCESS_STARTED" and entry.get("pid"):
            return f"Wait for the requested window, check process {entry['pid']}, then list_elements."
        if entry.get("kind") == "SOFTWARE_INSTALLED":
            return "Find the verified executable and launch with run_process wait=false before inspecting it."
    return ""


def verified_answer(facts, sources=()):
    """Use measured values, not another model generation, for a checked export."""
    spec = facts.get("output_spec") or {}
    root = (facts.get("scope") or {}).get("primary_root")
    if not spec or not root or not facts.get("checked_digest"):
        return ""
    path = Path(root) / spec["dest"]
    if not path.is_file() or path.is_symlink() or path.resolve().parent != Path(root).resolve():
        return "Файл результата больше недоступен."
    try:
        if checked_output(spec, root) != facts["checked_digest"]:
            return "После проверки данные изменились. Итог не подтверждён."
        if spec["kind"] == "report":
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != facts["checked_digest"]:
                return "После проверки файл изменился. Итог не подтверждён."
            result = json.loads(raw.decode("utf-8-sig"))
            values = ""
            if isinstance(result, dict) and len(result) <= 60 and all(
                re.fullmatch(r"[\w .-]{1,70}", key) and isinstance(value, (int, float))
                and not isinstance(value, bool) for key, value in result.items()
            ):
                values = "\n\n" + "\n".join(f"- {key} — {value}" for key, value in result.items())
            return f"Программа исправлена. Тесты прошли. Исходные данные сохранены. Отчёт — {path}.{values}"
        if spec["kind"] in {"imports", "format"}:
            receipt = facts.get("software_receipt") or {}
            if receipt.get("verified"):
                result = "Проверил порядок импортов" if spec["kind"] == "imports" else "Проверил форматирование"
                return (f"Обновил {path} с помощью {receipt['package']} {receipt['version']}. "
                        f"{result} и структуру кода. Источник — {receipt['url']}")
        if spec["kind"] in {"highlight", "markdown"}:
            dependency = next((entry for entry in reversed(facts.get("verified") or [])
                               if entry.get("kind") == "PROJECT_DEPENDENCY" and entry.get("version")), None)
            if not dependency:
                return ""
            receipt = facts.get("software_receipt") or {}
            name = receipt.get("package") or dependency["package"]
            urls = [s.get("final_url") or s.get("url") for s in sources
                    if s.get("kind") == "fetch" and (s.get("final_url") or s.get("url"))]
            urls.sort(key=lambda url: ("pypi.org/" in url or "npmjs.com/" in url,
                                       str(name).casefold() not in url.casefold()))
            url = receipt.get("url") or (urls[0] if urls else "")
            link = f"\n\nИсточник — {url}" if url else ""
            checked = ("структуру и содержимое HTML" if spec["kind"] == "markdown"
                       else "встроенные стили и совпадение кода с исходником")
            return (f"Установил {name} {dependency['version']} в окружение проекта. "
                    f"Создал {path}. Проверил {checked}.{link}")
    except (OSError, ValueError):
        return "Не удалось повторно прочитать результат."
    return ""
