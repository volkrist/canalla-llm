"""Task workspace scope and Alex-owned scratch. Desktop is not a dump."""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from ...data_paths import default_root
from ..contracts import ToolError
from .paths import longest_existing_path, native_path

WRITE_TOOLS = {
    "write_file",
    "create_directory",
    "copy_file",
    "move_file",
    "delete_file",
    "delete_directory",
    "patch_file",
    "run_python",
    "run_powershell",
    "run_process",
}

HELPER_NAME = re.compile(r"(?i)^(alex_out|alex_test_folders|__listdir)")


@dataclass
class TaskScope:
    primary_root: str = ""
    allowed_roots: list[str] = field(default_factory=list)
    read_outside_scope: bool = False
    write_outside_scope: bool = False
    scratch: str = ""
    access_mode: str = "workspace"


def _norm(path: str) -> str:
    """The real, case-normalized path: junctions, symlinks and ``..`` are resolved.

    The workspace boundary must compare what the filesystem will actually touch, not the
    spelling of the argument. A link inside the allowed directory that points elsewhere resolves
    outside the real root and is refused.
    """
    value = native_path(path).strip()
    if not value:
        return ""
    try:
        value = os.path.realpath(value)
    except OSError:
        pass
    extended = os.sep * 2 + "?" + os.sep
    if value.startswith(extended):
        value = value[len(extended) :]
    return os.path.normcase(os.path.normpath(value))


def _inside(path: str, root: str) -> bool:
    if not path or not root:
        return False
    child, base = _norm(path), _norm(root)
    return child == base or child.startswith(base.rstrip(os.sep) + os.sep)


def within(path: str, roots: list[str] | tuple[str, ...]) -> bool:
    """Public membership test used by browser upload/download handling."""
    return any(_inside(path, root) for root in roots or ())


def scratch_dir(task_id: str, *, create: bool = True) -> str:
    if not task_id or task_id == "pending":
        return ""
    path = default_root() / "tasks" / task_id / "tmp"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return str(path)


def cleanup_scratch(task_id: str):
    path = Path(scratch_dir(task_id, create=False))
    if not path or not path.exists():
        return
    for item in path.rglob("*"):
        if item.is_file():
            try:
                item.unlink()
            except OSError:
                pass


def _longest_existing_path(text: str, start: int) -> str:
    """Kept as the module-local name; the implementation is shared with the target resolver."""
    return longest_existing_path(text, start)


def infer_primary(prompt: str, roots: list[str], known_desktop: str = "") -> str:
    text = prompt or ""
    # A URL is not a filesystem path. The slash in `https://` is preceded by a colon, so the POSIX
    # path branch used to turn `https://www.selenium.dev/...` into `s:\www.selenium.dev\...` and
    # bind an entire browser task to a nonexistent Windows root. Strip URL spans first; a real
    # path elsewhere in the same sentence is still inferred.
    text = re.sub(r"https?://\S+", " ", text, flags=re.IGNORECASE)
    # A drive path and a POSIX path are both absolute; the platform's own separator is applied by
    # `native_path` later. Recognising only `C:\` made every task on Linux fall back to the first
    # trusted root (or to the empty string) even when the prompt named a real directory.
    absolute = r"(?:[A-Za-z]:[\\/]|/)"
    # In free text a POSIX path only starts a token: the slash in `archive/notes.txt` belongs to a
    # relative name and must not be read as `/notes.txt`.
    token_absolute = r"(?:[A-Za-z]:[\\/]|(?<![A-Za-z0-9])/)"
    # A quoted path is unambiguous even when it contains spaces.
    quoted = re.search(r"[\"«'](" + absolute + r"[^\"»']{2,240})[\"»']", text)
    if quoted:
        value = quoted.group(1).rstrip(".,;")
        path = Path(native_path(value))
        if path.exists():
            return str(path.parent) if path.is_file() else str(path)
        return str(path.parent) if path.suffix else value
    # Prefer the longest prefix that exists. This keeps directory names with spaces intact
    # without guessing where the path ends in free-form text. A POSIX path only counts when it
    # starts a token, so prose and URLs do not turn into candidates.
    for match in re.finditer(r"(?:[A-Za-z]:[\\/]|(?<![A-Za-z0-9])/)", text):
        value = _longest_existing_path(text, match.start())
        if value:
            path = Path(native_path(value))
            return str(path.parent) if path.is_file() else value
    match = re.search(r"(" + token_absolute + r"[^\s\"«»]{3,200})", text)
    if match:
        value = match.group(1).rstrip(".,;")
        path = Path(native_path(value))
        if path.exists():
            return str(path.parent) if path.is_file() else str(path)
        if path.suffix:
            return str(path.parent)
        return value
    for root in roots or []:
        name = Path(native_path(root)).name
        if name and name.casefold() in text.casefold():
            return root
    folder = re.search(r"(Alex-LLM-E2E[\\/\w.\-]*)", text, re.I)
    if folder and known_desktop:
        return str(Path(known_desktop) / native_path(folder.group(1)))
    if re.search(r"(?i)этой папке|this folder", text) and roots:
        return roots[0]
    return (roots or [""])[0]


def build_scope(
    prompt: str,
    roots: list[str],
    task_id: str,
    known_desktop: str = "",
    *,
    access_mode: str = "workspace",
    allowed_paths: tuple[str, ...] | list[str] = (),
) -> TaskScope:
    """The task's allowed roots, derived from the owner's access mode.

    The policy layer already honours ``all_user_files`` and ``selected``; without the same mode
    here the executor refused the very paths policy had authorized, which is what produced the
    user-visible "path unavailable or forbidden" for ordinary Desktop/Documents work. Secret
    files are still denied by ``deny_secret`` and SENSITIVE/CRITICAL actions still ask.
    """
    primary = infer_primary(prompt, roots, known_desktop)
    if not primary and access_mode == "all_user_files":
        # A whole-profile grant still needs a stable workspace key: an empty key meant a saved
        # category rule could never match, so the owner was asked again for every action.
        primary = os.path.expanduser("~")
    if not primary and access_mode == "selected" and allowed_paths:
        primary = str(allowed_paths[0])
    scratch = scratch_dir(task_id) if task_id and task_id != "pending" else ""
    allowed = [item for item in [primary, scratch, *(roots or [])] if item]
    if access_mode == "selected":
        allowed += [item for item in (allowed_paths or []) if item]
    return TaskScope(
        primary_root=primary,
        allowed_roots=allowed,
        # "all_user_files" is the owner's explicit grant over the whole profile. It is not a
        # credential bypass: deny_secret, UAC and the SENSITIVE/CRITICAL confirmation still apply.
        write_outside_scope=access_mode == "all_user_files",
        scratch=scratch,
        access_mode=access_mode,
    )


def _is_absolute_path_argument(text: str) -> bool:
    """An argv token that is a real path, not a command-line switch.

    On Windows `os.path.isabs('/c')` is true, so `cmd /c dir <workspace>` was refused as a path
    outside the workspace and the model could not run even a read-only directory listing. A short
    `/Switch` token (no second separator) is an option, not a path.
    """
    if not os.path.isabs(text):
        return False
    if re.fullmatch(r"/[A-Za-z?]+", text):
        return False
    return True


def _is_installed_program(text: str) -> bool:
    """An executable that belongs to Windows or an installed application.

    Launching Notepad is not a workspace write: the 14 Dec 2026 run had `run_process notepad.exe`
    refused as `workspace_scope` because its absolute program path is outside the task folder. A
    script or a data file outside the task folder is still refused — only an installed/system
    executable is allowed.
    """
    try:
        path = Path(native_path(text))
    except (OSError, ValueError):
        return False
    if path.suffix.lower() not in {".exe", ".com", ".bat", ".cmd"}:
        return False
    roots = []
    for name in ("WINDIR", "SystemRoot", "ProgramFiles", "ProgramFiles(x86)"):
        value = os.environ.get(name)
        if value:
            roots.append(Path(value))
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "Programs")
    for root in roots:
        try:
            path.resolve().relative_to(root.resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def assert_scope(name: str, arguments: dict, scope: TaskScope | None):
    if scope is None or not scope.primary_root:
        return
    paths = []
    for key in ("path", "destination", "cwd", "root"):
        value = (arguments or {}).get(key)
        if value:
            paths.append(str(value))
    if name == "copy_file":
        paths = [str((arguments or {}).get("destination") or "")]
    for path in paths:
        if HELPER_NAME.search(Path(path).name or ""):
            if not _inside(path, scope.scratch):
                raise ToolError("workspace_scope")
        if name not in WRITE_TOOLS:
            continue
        if any(_inside(path, root) for root in scope.allowed_roots):
            continue
        if scope.write_outside_scope:
            continue
        raise ToolError("workspace_scope")
    if name in {"run_python", "run_process", "run_powershell"}:
        # A script passed by absolute path is a workspace action even when cwd is inside the
        # task directory; it must resolve inside an allowed root too.
        for item in (arguments or {}).get("argv") or []:
            text = str(item)
            if not _is_absolute_path_argument(text):
                continue
            if any(_inside(text, root) for root in scope.allowed_roots):
                continue
            if _is_installed_program(text):
                # Launching a system/installed application is not a write outside the workspace.
                continue
            if scope.write_outside_scope:
                continue
            raise ToolError("workspace_scope")
