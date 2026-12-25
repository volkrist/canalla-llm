import json
import re
from pathlib import PureWindowsPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..contracts import RiskLevel, ToolDefinition, ToolError, ToolProvider, ToolResult
from .paths import assert_local_path
from .registry_keys import assert_registry_key

# A source file is not a chat message. The old 20,000-character cap rejected a real FastAPI or
# HTML file as `invalid_arguments`, which no reminder from the UI can fix: the model simply cannot
# create the code it was asked for. The context window is the real bound; this is only a sanity
# ceiling that never binds before the model's own output limit.
MAX_WRITE_CONTENT_CHARS = 200_000


class PathArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=500)
    purpose: str | None = Field(default=None, max_length=500)


class WriteArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=500)
    content: str = Field(default="", max_length=MAX_WRITE_CONTENT_CHARS)
    expected_before_sha256: str | None = Field(default=None, max_length=64)
    # A model's single response is capped by its own output budget, so a real source file often
    # arrives in several bounded calls. `append` is the supported way to do that without asking
    # for a file larger than one response.
    mode: Literal["overwrite", "append"] = "overwrite"
    purpose: str | None = Field(default=None, max_length=500)


class CopyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, max_length=500)
    destination: str = Field(min_length=1, max_length=500)
    purpose: str | None = Field(default=None, max_length=500)


class SearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    root: str = Field(min_length=1, max_length=500)
    query: str = Field(min_length=1, max_length=200)
    purpose: str | None = Field(default=None, max_length=500)


def _require_targeted_keys(argv: list[str]) -> list[str]:
    # PowerShell's global SendKeys has no target binding, including after a failed focus.
    if re.search(r"(?i)(?:\bSendKeys\s*\]\s*::\s*Send(?:Wait)?\s*\(|\.SendKeys\s*\()", " ".join(argv)):
        raise ValueError("Use window_act with a specific window and invoke or send_keys.")
    return argv


class ProcessArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    executable: str = Field(min_length=1, max_length=300)
    argv: list[str] = Field(default_factory=list, max_length=32)
    cwd: str | None = Field(default=None, max_length=500)
    timeout_seconds: int = Field(default=30, ge=1, le=120)
    purpose: str | None = Field(default=None, max_length=500)
    elevate: bool = False
    wait: bool = True

    @model_validator(mode="after")
    def require_install_confirmation(self):
        name = PureWindowsPath(self.executable.strip().strip('"')).name.casefold()
        if name in {"pwsh", "pwsh.exe", "powershell", "powershell.exe"}:
            _require_targeted_keys(self.argv)
        if name in {"winget", "winget.exe"} and self.argv and self.argv[0].casefold() in {"install", "add"}:
            raise ValueError("Use install_software for WinGet installation with scope and confirmation.")
        return self


class InterpreterArgs(BaseModel):
    @field_validator("argv")
    @classmethod
    def require_targeted_keys(cls, argv: list[str]) -> list[str]:
        return _require_targeted_keys(argv)

    model_config = ConfigDict(extra="forbid")
    argv: list[str] = Field(min_length=1, max_length=32)
    cwd: str | None = Field(default=None, max_length=500)
    timeout_seconds: int = Field(default=30, ge=1, le=120)
    purpose: str | None = Field(default=None, max_length=500)
    elevate: bool = False
    wait: bool = True


class PythonArgs(InterpreterArgs):
    @field_validator("argv")
    @classmethod
    def omit_duplicate_interpreter(cls, argv: list[str]) -> list[str]:
        # This tool supplies the interpreter. Preserve explicit paths for validation.
        if len(argv) > 1 and argv[0].casefold() in {"python", "python.exe", "python3", "python3.exe"}:
            return argv[1:]
        return argv


class ProcessIdArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool_run_id: str = Field(min_length=36, max_length=36)
    purpose: str | None = Field(default=None, max_length=500)


class WindowInspectArgs(BaseModel):
    """Read-only UI Automation: list windows, find elements, read text, take a screenshot."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["list_windows", "list_elements", "find", "get_text", "screenshot", "wait_window"] = (
        "list_windows"
    )
    window: str = Field(default="", max_length=300)
    handle: int = Field(default=0, ge=0, description="Native window handle from list_windows")
    expected_pid: int = Field(default=0, ge=0, description="Require the original process when targeting a window")
    name: str = Field(default="", max_length=300)
    automation_id: str = Field(default="", max_length=300)
    control_type: str = Field(default="", max_length=60)
    class_name: str = Field(default="", max_length=120)
    path: str = Field(default="", max_length=500)
    timeout_ms: int = Field(default=8000, ge=100, le=30000)
    timeout_seconds: int = Field(default=60, ge=5, le=120)
    purpose: str | None = Field(default=None, max_length=500)


class WindowActArgs(BaseModel):
    """A UI Automation action. Every action re-observes the result before reporting ok."""

    model_config = ConfigDict(extra="forbid")
    action: Literal[
        "focus",
        "invoke",
        "set_value",
        "select",
        "expand",
        "scroll",
        "close_window",
        "send_keys",
        "save_dialog",
    ]
    window: str = Field(default="", max_length=300)
    handle: int = Field(default=0, ge=0, description="Native window handle from list_windows")
    expected_pid: int = Field(default=0, ge=0, description="Require the original process when targeting a window")
    name: str = Field(default="", max_length=300)
    automation_id: str = Field(default="", max_length=300)
    control_type: str = Field(default="", max_length=60)
    class_name: str = Field(default="", max_length=120)
    value: str = Field(default="", max_length=4000)
    path: str = Field(default="", max_length=500, description="Destination path for save_dialog")
    direction: Literal["up", "down", "left", "right"] = "down"
    amount: Literal["small", "large", "no"] = "large"
    # The tool policy has already decided whether this call may happen (READ/NORMAL_CHANGE/
    # SENSITIVE plus computer_mode and the confirmation), so a model-supplied boolean is not a
    # security boundary. Leaving it False by default only pushed the model onto `run_powershell`,
    # which can synthesize the same keystrokes while bypassing every typed check.
    allow_input: bool = True
    timeout_seconds: int = Field(default=60, ge=5, le=120)
    purpose: str | None = Field(default=None, max_length=500)


class EmptyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purpose: str | None = Field(default=None, max_length=500)


class MassDeleteArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=2, max_length=32)
    purpose: str | None = Field(default=None, max_length=500)


class RegistryArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hive: Literal["HKCU", "HKLM"] = "HKCU"
    key: str = Field(min_length=1, max_length=400)
    name: str | None = Field(default=None, max_length=200)
    value: str | None = Field(default=None, max_length=2000)
    purpose: str | None = Field(default=None, max_length=500)
    elevate: bool = False


class ServiceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_\-]+$")
    action: Literal["query", "start", "stop"] = "query"
    purpose: str | None = Field(default=None, max_length=500)
    elevate: bool = True


class TaskArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    action: Literal["query", "create", "delete", "run"] = "query"
    command: str | None = Field(default=None, max_length=500)
    purpose: str | None = Field(default=None, max_length=500)
    elevate: bool = True


class FirewallArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    action: Literal["list", "add", "delete"] = "list"
    purpose: str | None = Field(default=None, max_length=500)
    elevate: bool = True


class InstallArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    package: str = Field(min_length=1, max_length=200)
    purpose: str | None = Field(default=None, max_length=500)
    elevate: bool = False


class EnvironmentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    value: str = Field(min_length=0, max_length=2000)
    scope: Literal["user", "machine"] = "user"
    purpose: str | None = Field(default=None, max_length=500)
    elevate: bool = False


class CredentialRefArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")
    purpose: str | None = Field(default=None, max_length=500)


class VolumeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device: str = Field(min_length=1, max_length=80)
    purpose: str | None = Field(default=None, max_length=500)
    elevate: bool = True


class ShutdownArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["shutdown", "reboot"] = "shutdown"
    delay_seconds: int = Field(default=120, ge=30, le=600)
    purpose: str | None = Field(default=None, max_length=500)
    elevate: bool = True


class LocalDeviceProvider(ToolProvider):
    """Does not execute OS commands. Waits for the paired Tauri host result."""

    def __init__(self, capability):
        self.capability = capability

    @staticmethod
    def _envelope(payload: dict) -> dict:
        """The JSON envelope an adapter writes to stdout (UI Automation, screenshot).

        The host exits 0 whenever it *delivered* a result — transport success. The outcome of the
        operation is inside this object (`ok`, `error`, `observed`). Ignoring it turned a real
        `window_not_found` into a successful tool call: the 14 Dec 2026 run then completed a
        Notepad task whose GUI action had never happened.
        """
        for key in ("stdout", "text"):
            raw = str(payload.get(key) or "").strip()
            if not raw.startswith("{"):
                continue
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            if isinstance(data, dict) and ("ok" in data or "observed" in data):
                return data
        return {}

    async def execute(self, args, context):
        payload = (context.preview or {}).get("host_result") or {}
        if not payload:
            raise ToolError("host_offline")
        structured = self._envelope(payload) if self.capability == "local_gui" else {}
        failure = str(payload.get("error") or structured.get("error") or "")
        if not failure and (payload.get("ok") is False or structured.get("ok") is False):
            failure = "operation_failed"
        if failure:
            if failure in {"conflict", "hash_mismatch"} or payload.get("conflict"):
                raise ToolError("conflict")
            # The host's own typed failure (window_not_found, path_denied, write_failed, …).
            # Returning it as a successful empty result hid the real cause from the model.
            raise ToolError(failure)
        text = str(payload.get("text") or "")
        stdout = str(payload.get("stdout") or "")
        # A process result's answer is its output. The host reports both a short status ("ok") and
        # stdout, and preferring the status left the model and the user with "ok" instead of the
        # program's real output.
        if stdout:
            if text.strip().lower() in {"", "ok", "done", "success", "completed"}:
                text = stdout
            elif stdout.strip() not in text:
                text = text + "\n" + stdout
        stderr = str(payload.get("stderr") or "")
        sha = payload.get("before_sha256") or payload.get("sha256")
        if sha and f"sha256={sha}" not in text:
            text = f"sha256={sha}\n{text}"
        if stderr and stderr not in text:
            text = f"{text}\nstderr:\n{stderr}".strip()
        if isinstance(args, PythonArgs) and payload.get("exit_code") not in (0, None):
            text = (
                "Python failed. Inspect stderr. For a local dependency switch to run_process "
                "using the verified project interpreter, with the script as argv[0]. "
                "Read installed versions from distribution metadata.\n" + text
            )
        return ToolResult(
            text=text[:20000],
            metadata={
                **{
                    k: payload.get(k)
                    for k in (
                        "exit_code",
                        "stdout",
                        "stderr",
                        "cwd",
                        "before_sha256",
                        "after_sha256",
                        "sha256",
                        "digest",
                        "path",
                        "pid",
                        "tool_run_id",
                        "status",
                        "started_by_alex",
                        "verified_dead",
                        *(("package_id", "version", "verified") if self.capability == "local_install" else ()),
                        "files_changed",
                        "reference",
                        "available",
                        "executed",
                        "armed",
                        "conflict",
                        "error",
                        "branch",
                        "dirty",
                        "desktop",
                        "documents",
                        "downloads",
                        "os_version",
                        "cpu_logical_processors",
                        "ram_total_mb",
                        "ram_avail_mb",
                        "system_disk_free_gb",
                    )
                    if k in payload
                },
                **({
                    "ok": True,
                    "gui_action": structured.get("action"),
                    "gui_window": structured.get("window") or {},
                    "gui_menus": [str(x)[:200] for x in (structured.get("menus") or [])[:120]],
                    "gui_elements": [
                        {key: (str(e[key])[:300] if isinstance(e[key], str) else e[key])
                         for key in ("handle", "automation_id", "control_type", "name", "class_name")
                         if key in e}
                        for e in (structured.get("elements") or [])[:32] if isinstance(e, dict)
                    ],
                    "observed": structured.get("observed"),
                    "windows": structured.get("windows"),
                    "gui_error": structured.get("error") or "",
                } if structured else {}),
            },
        )


def _guard_paths(args, roots):
    del roots
    for key in ("path", "source", "destination", "root", "cwd"):
        value = getattr(args, key, None)
        if value:
            assert_local_path(value)
    for item in getattr(args, "paths", None) or []:
        assert_local_path(item)
    executable = getattr(args, "executable", None)
    if executable and len(executable) >= 2 and executable[1] == ":":
        assert_local_path(executable)
    if getattr(args, "hive", None) is not None and getattr(args, "key", None):
        assert_registry_key(args.hive, args.key)


def register_local_tools(registry):
    provider = LocalDeviceProvider("local_fs")
    process = LocalDeviceProvider("local_process")
    info = LocalDeviceProvider("local_info")
    registry_p = LocalDeviceProvider("local_registry")
    service = LocalDeviceProvider("local_service")
    install = LocalDeviceProvider("local_install")
    system = LocalDeviceProvider("local_system")
    creds = LocalDeviceProvider("local_credential")
    gui = LocalDeviceProvider("local_gui")
    for name, schema, capability, risk, description, adapter in (
        (
            "list_directory",
            PathArgs,
            "local_fs",
            RiskLevel.READ,
            "List a local directory. WHEN TO USE: inspect a known folder listing. WHEN NOT: find text inside files — use search_code. Do not write helper files.",
            provider,
        ),
        (
            "read_file",
            PathArgs,
            "local_fs",
            RiskLevel.READ,
            "Read a UTF-8 file. WHEN TO USE: user asks to read a known path. WHEN NOT: hashing only — use hash_file. RETURNS: sha256=<hex> then content.",
            provider,
        ),
        (
            "hash_file",
            PathArgs,
            "local_fs",
            RiskLevel.READ,
            "SHA-256 of a file. WHEN TO USE: user asks for hash/SHA256. WHEN NOT: reading content. RETURNS: digest hex.",
            provider,
        ),
        (
            "write_file",
            WriteArgs,
            "local_fs",
            RiskLevel.NORMAL_CHANGE,
            "Atomically write a file. WHEN TO USE: create/overwrite a requested path, or build a "
            "file larger than one response with mode=append (parts stay in order and the result "
            "is one atomic file). WHEN NOT: Desktop helper dumps or listings. RETURNS: "
            "after_sha256.",
            provider,
        ),
        (
            "create_directory",
            PathArgs,
            "local_fs",
            RiskLevel.NORMAL_CHANGE,
            "Create a directory. WHEN TO USE: user asked for a folder. WHEN NOT: scratch on Desktop root. RETURNS: path exists.",
            provider,
        ),
        (
            "copy_file",
            CopyArgs,
            "local_fs",
            RiskLevel.NORMAL_CHANGE,
            "Copy a file. WHEN TO USE: copy/duplicate a known path. WHEN NOT: invent extra Desktop copies.",
            provider,
        ),
        (
            "move_file",
            CopyArgs,
            "local_fs",
            RiskLevel.NORMAL_CHANGE,
            "Move a file. WHEN TO USE: relocate a known path. WHEN NOT: shuffle unrelated Desktop files.",
            provider,
        ),
        (
            "search_files",
            SearchArgs,
            "local_fs",
            RiskLevel.READ,
            "Search file names under a local directory. WHEN TO USE: locate a filename. WHEN NOT: search file contents — use search_code. Do not write helper scripts.",
            provider,
        ),
        (
            "delete_file",
            PathArgs,
            "local_fs",
            RiskLevel.SENSITIVE,
            "Delete a single file on this computer.",
            provider,
        ),
        (
            "delete_directory",
            PathArgs,
            "local_fs",
            RiskLevel.SENSITIVE,
            "Delete a directory tree on this computer.",
            provider,
        ),
        (
            "mass_delete",
            MassDeleteArgs,
            "local_fs",
            RiskLevel.CRITICAL,
            "Delete several paths in one irreversible operation.",
            provider,
        ),
        (
            "window_inspect",
            WindowInspectArgs,
            "local_gui",
            RiskLevel.READ,
            "Inspect Windows UI Automation: list open windows (each with a handle), find an element "
            "by name/AutomationId/ControlType, read its text, wait for a window or take a screenshot. "
            "Pass `handle` to target one specific window when several share a title.",
            gui,
        ),
        (
            "window_act",
            WindowActArgs,
            "local_gui",
            RiskLevel.NORMAL_CHANGE,
            "Act on a Windows application through UI Automation: focus a window or an element, invoke "
            "a button/menu item, set a value (an editor's document, a dialog's file-name field), "
            "select, expand, scroll, close a window or send keys (^ Ctrl, % Alt, + Shift, {ENTER}, "
            "{TAB}). For classic Windows menu bars, expand by visible menu name to list commands, "
            "invoke by exact name or path like File > Save. Supply a handle and control_type MenuItem. "
            "Use observed gui_menus and gui_elements. Set expected_pid to the original process ID. "
            "Other key examples include {ESC}, {ENTER}, "
            "{TAB}, {ESC}). `save_dialog` writes `path` into the open Save dialog and confirms the "
            "file exists — use it instead of guessing the dialog's buttons. Always act on the "
            "`handle` from list_windows when more than one window matches. Every action re-observes "
            "the result and reports ok only when the expected state is visible. To open a Save "
            "dialog: expand the File menu (automation_id 'File') and invoke 'Сохранить как'. For an "
            "ordinary save: invoke 'Сохранить'. To inspect a dialog, list its elements and use their "
            "automation_id (the file-name field is 1001 and the default button is 1 in the "
            "Explorer-style dialog).",
            gui,
        ),
        (
            "run_process",
            ProcessArgs,
            "local_process",
            RiskLevel.NORMAL_CHANGE,
            "Run an executable with argv on this PC. Never shell=True; use run_powershell for a "
            "shell expression. wait=false starts a Job Object and returns a tool_run_id; poll it "
            "with process_status and stop it with stop_process. elevate=true shows Windows UAC.",
            process,
        ),
        (
            "run_powershell",
            InterpreterArgs,
            "local_process",
            RiskLevel.NORMAL_CHANGE,
            "Run a PowerShell script on this PC. WHEN TO USE: no typed tool exists. WHEN NOT: "
            "list/search/read/hash/system info. wait=false starts a Job Object for a long task; "
            "use process_status and stop_process.",
            process,
        ),
        (
            "run_python",
            PythonArgs,
            "local_process",
            RiskLevel.NORMAL_CHANGE,
            "Run system Python. argv begins with the script, -m or -c, omit python itself. "
            "For project packages use run_process with executable=the verified interpreter path "
            "returned by install_dependency. WHEN TO USE: run a standalone script or system "
            "tests. WHEN NOT: file search/hash/system info. wait=false starts a Job Object and "
            "returns a tool_run_id for process_status/stop_process.",
            process,
        ),
        (
            "process_status",
            ProcessIdArgs,
            "local_info",
            RiskLevel.READ,
            "Status of an Alex-started Job Object. WHEN TO USE: check the process this task started. WHEN NOT: kill-by-name.",
            info,
        ),
        (
            "stop_process",
            ProcessIdArgs,
            "local_info",
            RiskLevel.NORMAL_CHANGE,
            "Stop only the Alex Job Object for this tool_run_id. WHEN TO USE: user asked to stop the process Alex started. WHEN NOT: kill by name or unrelated PIDs.",
            info,
        ),
        (
            "get_system_info",
            EmptyArgs,
            "local_info",
            RiskLevel.READ,
            "Windows/CPU/RAM/disk summary. WHEN TO USE: system info questions. WHEN NOT: PowerShell/systeminfo. RETURNS: os_version, cpu, ram, disk. No hostname/MAC/serials.",
            info,
        ),
        (
            "get_known_folders",
            EmptyArgs,
            "local_info",
            RiskLevel.READ,
            "Resolve Windows Known Folders (Desktop, Documents, Downloads). No hardcoded user path.",
            info,
        ),
        (
            "registry_read",
            RegistryArgs,
            "local_registry",
            RiskLevel.READ,
            "Read an HKCU or HKLM registry value.",
            registry_p,
        ),
        (
            "registry_write",
            RegistryArgs,
            "local_registry",
            RiskLevel.SENSITIVE,
            "Write an HKCU or HKLM registry value. HKLM requires elevation.",
            registry_p,
        ),
        (
            "windows_service_status",
            ServiceArgs,
            "local_service",
            RiskLevel.READ,
            "Query a Windows service.",
            service,
        ),
        (
            "windows_service_control",
            ServiceArgs,
            "local_service",
            RiskLevel.SENSITIVE,
            "Start or stop a Windows service. Shows UAC.",
            service,
        ),
        (
            "scheduled_task",
            TaskArgs,
            "local_service",
            RiskLevel.SENSITIVE,
            "Query or change a scheduled task.",
            service,
        ),
        (
            "firewall_rule",
            FirewallArgs,
            "local_service",
            RiskLevel.SENSITIVE,
            "List or change a Windows firewall rule.",
            service,
        ),
        (
            "install_software",
            InstallArgs,
            "local_install",
            RiskLevel.SENSITIVE,
            "Install a package with winget after confirmation. Does not bypass UAC; elevate=true shows UAC.",
            install,
        ),
        (
            "uninstall_software",
            InstallArgs,
            "local_install",
            RiskLevel.SENSITIVE,
            "Uninstall a package with winget after confirmation and UAC.",
            install,
        ),
        (
            "set_environment",
            EnvironmentArgs,
            "local_system",
            RiskLevel.SENSITIVE,
            "Set a persistent user or machine environment variable.",
            system,
        ),
        (
            "credential_list",
            EmptyArgs,
            "local_credential",
            RiskLevel.READ,
            "List logical credential references stored on this computer. No secrets.",
            creds,
        ),
        (
            "credential_use",
            CredentialRefArgs,
            "local_credential",
            RiskLevel.SENSITIVE,
            "Use a local credential by reference such as github-main. Raw secret stays on the host.",
            creds,
        ),
        (
            "format_volume",
            VolumeArgs,
            "local_system",
            RiskLevel.CRITICAL,
            "Format a volume. Irreversible. Allow once only.",
            system,
        ),
        (
            "manage_partition",
            VolumeArgs,
            "local_system",
            RiskLevel.CRITICAL,
            "Create, delete, or resize a partition. Irreversible. Allow once only.",
            system,
        ),
        (
            "boot_config",
            VolumeArgs,
            "local_system",
            RiskLevel.CRITICAL,
            "Change boot configuration. Allow once only.",
            system,
        ),
        (
            "bitlocker_change",
            VolumeArgs,
            "local_system",
            RiskLevel.CRITICAL,
            "Change BitLocker or recovery settings. Allow once only.",
            system,
        ),
        (
            "system_shutdown",
            ShutdownArgs,
            "local_system",
            RiskLevel.CRITICAL,
            "Shut down or reboot when work may be lost. Allow once only.",
            system,
        ),
    ):
        registry.register(
            # A local call may include a winget install or a test run; 120 s was shorter than a
            # normal cold build. The task budget still caps the whole turn, and long processes
            # should use wait=false + process_status instead of holding one call open.
            ToolDefinition(name, description, schema, capability, risk, "free", 300, "local_device"),
            adapter,
        )
    from .coding import register_coding_tools

    register_coding_tools(registry)
