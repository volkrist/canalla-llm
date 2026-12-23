"""Deterministic Local Computer routing. Weak model does not rediscover obvious maps."""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .paths import native_path
from .plan import looks_like_computer
from .targets import extract_absolute_paths, extract_filename, last_file_target, resolve_target

PATH = re.compile(r'(?:[A-Za-z]:\\|\\\\)[^\s"<>|*?]{3,240}')
MARKER = re.compile(r"ALEX_[A-Z0-9_]{4,}")
CONTENT_PHRASE = re.compile(
    r"(?i)(?:"
    r"с текстом|with(?: the)? text|containing|содерж(?:ащ(?:им|ий|ее)?|ит)"
    r")\s+(?:[«\"']([^\"'«»]+)[»\"']|(\S+))"
)
# An explicit body phrase may contain spaces and quotes: ``content is exactly print(2 + 2)``.
# The old heuristic then fell through to the first quoted token in the prompt, which in a coding
# request is the *filename* used by ``argv`` (``["agent_hello.py"]``), so the controller wrote the
# filename into the file. The body phrase is the only trustworthy source here.
EXACT_CONTENT = re.compile(
    r"(?i)(?:"
    r"content\s*(?:is|:|=)|"
    r"содержим(?:ое|ым)(?:\s+файла)?\s*(?:—|:|=)?|"
    r"содержит"
    r")\s*(?:exactly\s+|ровно\s+|буквально\s+)?"
)


@dataclass(frozen=True)
class LocalDecision:
    action: str | None
    arguments: dict = field(default_factory=dict)
    reason: str = ""
    extra: tuple = ()


def quoted_path(prompt: str) -> str:
    match = re.search(r"[«\"']([^\"'«»]{3,240})[»\"']", prompt or "")
    if match and (
        "\\" in match.group(1) or "/" in match.group(1) or re.search(r"\.\w{1,8}$", match.group(1))
    ):
        return native_path(match.group(1))
    files = [
        item
        for item in extract_absolute_paths(prompt)
        if extract_filename(item) or "." in native_path(item).rsplit(os.sep, 1)[-1]
    ]
    if files:
        return files[-1]
    return ""


def filename(prompt: str) -> str:
    return extract_filename(prompt)


def marker(prompt: str) -> str:
    match = MARKER.search(prompt or "")
    return match.group(0) if match else ""


def _balanced_sentence(rest: str) -> str:
    """The body expression after a phrase, without swallowing the next sentence."""
    value = re.split(r"(?:\.\s|\.$|;\s|\n)", rest, maxsplit=1)[0]
    depth = 0
    for index, character in enumerate(value):
        if character in "([{":
            depth += 1
        elif character in ")]}":
            depth = max(0, depth - 1)
        elif character == "," and depth == 0 and value[index + 1 : index + 2] == " ":
            value = value[:index]
            break
    return value.strip(" \t\r\n«»\"',;.")


def _exact_content(text: str) -> str:
    match = EXACT_CONTENT.search(text)
    if not match:
        return ""
    # «подтверди, что содержимое совпадает» is a comparison, not a file body. The deterministic
    # route used to read the word after «содержимое» and write it to the requested file before the
    # model acted: the 14 Dec 2026 installed-build run pre-wrote notes.txt containing «совпадает».
    prefix_sentence = re.split(r"(?:[.!?;]\s|\n)", text[: match.start()])[-1]
    if re.search(
        r"(?i)(подтверд|проверь|проверить|сравн|убедись|verify|confirm|check|compare)",
        prefix_sentence,
    ):
        return ""
    rest = text[match.end() :]
    if rest.startswith("`"):
        end = rest.find("`", 1)
        if end > 0:
            return rest[1:end].strip()
    if rest[:1] in {'"', "'", "«"}:
        close = {'"': '"', "'": "'", "«": "»"}[rest[:1]]
        end = rest.find(close, 1)
        if end > 0:
            return rest[1:end].strip()
    value = _balanced_sentence(rest)
    if re.fullmatch(
        r"(?i)(совпада\w*|верн\w*|корректн\w*|правильн\w*|такое же|то же|"
        r"identical|the same|matches?|correct|true)",
        value.strip(" \t\r\n.,;:!?"),
    ):
        return ""
    return value


def requested_file_content(prompt: str) -> str:
    text = prompt or ""
    value = _exact_content(text)
    if value:
        return value
    match = CONTENT_PHRASE.search(text)
    if match:
        value = (match.group(1) or match.group(2) or "").strip(" «»\"',.;:")
        if value and not re.search(r"[\\/]", value):
            return value
    token = marker(text)
    if token:
        return token
    # No quoted-token fallback: in a coding request the quoted token is usually the filename or an
    # argv entry. An unknown body must be supplied by the model, never guessed from the path.
    return ""


def _join(root: str, name: str) -> str:
    if not name:
        return root or ""
    if re.match(r"(?:[A-Za-z]:[\\/]|\\\\|/)", name):
        return native_path(name)
    if root:
        return os.path.join(native_path(root).rstrip(os.sep), native_path(name))
    return name


def asks_system_info(prompt: str) -> bool:
    return bool(re.search(
        r"(?i)\b(?:cpu|ram|system info|system information|get_system_info)\b|свободное место|"
        r"информаци.{0,12}компьютер|верси\w*\s+(?:ос\s+)?windows|"
        r"windows\s+(?:version|build)|version of windows|какая (?:у меня )?windows",
        prompt or "",
    ))


def requests_winget_install(prompt: str) -> bool:
    text = prompt or ""
    if re.search(r"(?i)\b(?:не\s+устан|без установки|не нужно устанавливать|do not install|don't install|how to install|как установить)", text):
        return False
    return bool(re.search(r"(?i)\bwinget\b", text) and re.search(r"(?i)\b(?:установи|install)\b", text))


def select_local_route(prompt: str, context=None) -> LocalDecision:
    text = prompt or ""
    if requests_winget_install(text) and re.search(
        r"(?i)найди|выбери|изучи|используй|прочитай|research|choose|find|then use", text
    ):
        return LocalDecision(None, {}, "multi_step_install")
    if not looks_like_computer(text) and not re.search(
        r"(?i)прочитай файл|прочитай .{0,80}\.\w{1,8}|read .{0,80}\.\w{1,8}|"
        r"создай .{0,80}\.\w{1,8}|create .{0,40}file|write .{0,20}file|"
        r"with(?: the)? text|с текстом|sha256|get_system_info|останови процесс|"
        r"найди в этой папке|перечитай|hash .{0,80}\.\w{1,8}|посчитай.{0,24}хеш|winget",
        text,
    ):
        return LocalDecision(None, {}, "not_local")
    scope = getattr(context, "task_scope", None)
    root = getattr(scope, "primary_root", "") if scope else ""
    settings = getattr(context, "settings", None) if context is not None else None
    roots = list(getattr(settings, "workspace_roots", None) or [])
    if not root and roots:
        root = roots[0]
    previous = last_file_target(getattr(context, "verified_facts", None)) or getattr(
        context, "last_file_target", None
    )
    resolved = resolve_target(
        text,
        workspace_root=root,
        roots=roots,
        previous_file=previous,
        expect="file",
    )
    path = quoted_path(text)
    name = filename(text)
    target = resolved.path if resolved.kind == "file" else (path or (_join(root, name) if name else ""))
    if resolved.kind == "file":
        target = resolved.path
        name = resolved.target_file or name
    token = marker(text)
    if re.search(r"(?i)останови процесс|stop (the )?process", text):
        owned = getattr(context, "owned_process", None) if context is not None else None
        run_id = (owned or {}).get("tool_run_id") if isinstance(owned, dict) else None
        if run_id:
            return LocalDecision(
                "stop_process", {"tool_run_id": run_id, "purpose": "stop owned process"}, "owned_process_stop"
            )
        return LocalDecision(None, {}, "owned_process_unknown")
    if re.search(r"(?i)запусти.{0,40}(процесс|python|sleep)|start-sleep", text):
        return LocalDecision(
            "run_python",
            {
                "argv": ["-c", "import time; time.sleep(30)"],
                "timeout_seconds": 35,
                "wait": False,
                "purpose": "start harmless owned process",
            },
            "start_harmless_process",
        )
    if re.search(r"(?i)sha256|посчитай.{0,24}хеш|hash", text) and resolved.kind == "file":
        return LocalDecision("hash_file", {"path": resolved.path, "purpose": "sha256"}, "hash_file")
    if asks_system_info(text):
        return LocalDecision("get_system_info", {"purpose": "host summary"}, "system_info")
    if token and re.search(r"(?i)найди|find", text):
        match = PATH.search(text)
        search_root = root or path or (match.group(0) if match else "")
        if search_root:
            return LocalDecision(
                "search_code",
                {"root": search_root, "query": token, "purpose": "find marker"},
                "search_marker",
            )
    if re.search(r"(?i)скопируй", text) and path:
        dest = filename(text) or "copy.txt"
        dest_path = dest if "\\" in dest or "/" in dest else _join(root, dest)
        return LocalDecision(
            "copy_file", {"source": path, "destination": dest_path, "purpose": "copy"}, "copy_file"
        )
    if re.search(r"(?i)перемест", text) and path:
        dest = filename(text) or path
        return LocalDecision(
            "move_file", {"source": path, "destination": dest, "purpose": "move"}, "move_file"
        )
    creating_file = bool(
        re.search(
            r"(?i)создай.{0,80}файл|write_file|запис.{0,40}файл|create.{0,40}file|с текстом|with(?: the)? text",
            text,
        )
        and (resolved.kind == "file" or name)
    )
    if creating_file:
        content = requested_file_content(text)
        if not content:
            # The filename is not a body. Let the planner/model supply the real content instead of
            # writing a path into the file and calling that a completed action.
            return LocalDecision(None, {}, "content_unknown")
        path_write = resolved.path if resolved.kind == "file" else _join(root, name)
        extra: list[tuple[str, dict[str, Any]]] = [
            ("read_file", {"path": path_write, "purpose": "verify write"})
        ]
        if path_write.lower().endswith(".py") and re.search(
            r"(?i)run_python|запусти|выполни|execute|run (?:the )?(?:script|file|program)", text
        ):
            # The prompt asked for the script to be executed. A write plus a read is not that
            # action; the deterministic route must run the file it just wrote.
            extra.append(
                (
                    "run_python",
                    {
                        "argv": [os.path.basename(path_write)],
                        "cwd": os.path.dirname(path_write) or root,
                        "purpose": "run written script",
                    },
                )
            )
        return LocalDecision(
            "write_file",
            {"path": path_write, "content": content, "purpose": "create file"},
            "write_file",
            tuple(extra),
        )
    # "Создай в этой папке проект" asks to create files *inside* a folder, not to create a folder
    # named after the first file in the sentence. That ambiguity turned `calc.py` into a directory
    # before the controller ever wrote it, and the real file write then failed on a path the user
    # never asked for. The route now needs an explicit folder object and a name that is not a file.
    folder_request = re.search(
        r"(?i)(?:создай|создайте|create)\s+(?:новую\s+|a\s+|the\s+)?"
        r"(?:папку|каталог|директорию|folder|directory)\b",
        text,
    )
    creating_in_folder = re.search(
        r"(?i)(?:в\s+(?:этой\s+|указанной\s+)?папке|in\s+(?:this\s+|the\s+)?(?:folder|directory))",
        text,
    )
    if folder_request and not creating_in_folder and not re.search(r"(?i)файл|\.txt", text):
        absolute = extract_absolute_paths(text)
        folder = path or (_join(root, name) if name else (absolute[0] if absolute else target))
        # A folder request that resolves to something with a file extension is not a folder. The
        # user asked to create files inside the folder, not a directory named `calc.py`.
        if folder and not Path(native_path(folder)).suffix:
            return LocalDecision(
                "create_directory", {"path": folder, "purpose": "create folder"}, "create_directory"
            )
    # Only an explicitly named package is an install request. The old rule fired on any sentence
    # that merely contained "установи" - including "установи необходимые зависимости" - and
    # decided on its own to install an unrelated tool. That server-policy step blocked a paid LIVE
    # for five minutes and lost the attempt before the model could answer.
    explicit = re.search(
        r"(?i)(?:установи(?:ть)?|install)\s+(?:пакет\s+|package\s+|the\s+)?(jq|oh-?my-?posh)\b",
        text,
    ) or re.search(r"(?i)winget\s+install\s+(jq|oh-?my-?posh)\b", text)
    if explicit:
        package = "jqlang.jq" if explicit.group(1).lower() == "jq" else "JanDeDobbeleer.OhMyPosh"
        return LocalDecision(
            "install_software",
            {"package": package, "purpose": "install requested package"},
            "install_software",
        )
    if re.search(r"(?i)перечитай|прочитай|что внутри|что записано|read (the )?file", text) and (
        resolved.kind == "file" or (previous and re.search(r"(?i)перечитай|re-?read", text))
    ):
        read_path = resolved.path if resolved.kind == "file" else previous
        if read_path:
            return LocalDecision(
                "read_file", {"path": read_path, "purpose": "read requested file"}, "read_file"
            )
    if re.search(r"(?i)удали(ть)? файл|delete (the )?file", text) and resolved.kind == "file":
        return LocalDecision(
            "delete_file", {"path": resolved.path, "purpose": "delete requested file"}, "delete_file"
        )
    return LocalDecision(None, {}, "ambiguous_local")
