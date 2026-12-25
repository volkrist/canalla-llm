import re
import time
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .contracts import RiskLevel, ToolError
from .local.paths import inside_trusted
from .models import ToolPreferences


def owner_auto_approval(settings, context, *, external: bool = False):
    """Machine-local opt-in, independent of model input and exported preferences."""
    if getattr(settings, "computer_mode", "") != "trusted" or getattr(settings, "autonomy_mode", "") != "trusted":
        return False
    user = getattr(context, "user_id", None)
    if not user:
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Canalla LLM") as key:
            if winreg.QueryValueEx(key, "AutoApproveUser")[0] != str(user):
                return False
            return not external or winreg.QueryValueEx(key, "AutoApproveExternalUser")[0] == str(user)
    except (ImportError, OSError):
        return False


class WebSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    search_enabled: bool = True
    fetch_enabled: bool = True
    default_mode: Literal["off", "auto", "on"] = "auto"
    agent_mode: Literal["off", "auto", "on"] = "auto"
    agent_enabled: bool = True
    agent_run_budget: float = Field(default=0.25, gt=0, le=10)
    agent_daily_budget: float = Field(default=1, gt=0, le=50)
    agent_max_runtime: int = Field(default=120, ge=10, le=600)
    agent_max_runs: int = Field(default=2, ge=1, le=8)
    agent_max_steps: int = Field(default=20, ge=1, le=50)
    browser_mode: Literal["off", "auto", "on"] = "auto"
    browser_enabled: bool = True
    tinyfish_paid_task_budget_usd: float = Field(default=1.0, gt=0, le=2)
    browser_max_sessions: int = Field(default=2, ge=1, le=8)
    browser_max_minutes: float = Field(default=10, ge=1, le=30)
    tor_mode: Literal["off", "auto", "on"] = "auto"
    tor_enabled: bool = True
    tor_browser_mode: Literal["off", "auto", "on"] = "auto"
    computer_mode: Literal["off", "ask", "trusted"] = "ask"
    # How a required confirmation is answered (1.2.7).
    #   ask      — every sensitive action asks, saved rules are kept but not applied;
    #   remember — a saved rule answers the same tool in the same workspace (default);
    #   trusted  — rules as in ``remember``, and ordinary in-workspace computer actions run
    #              without a click (``computer_mode`` is moved to ``trusted`` by the panel).
    # CRITICAL actions and anything outside the trusted roots still always ask.
    autonomy_mode: Literal["ask", "remember", "trusted"] = "remember"
    workspace_roots: list[str] = Field(default_factory=list, max_length=8)
    device_display_name: str = Field(default="", max_length=80)
    auto_commit: bool = False
    allow_push: bool = False
    # Task limits the owner controls. None = no fixed limit: the executor has nothing to compare
    # with and must not end a task because of a budget. Real limits (context window, disk, money,
    # a stalled task, a stop request) still apply.
    task_max_tools: int | None = Field(default=None, ge=1)
    task_max_files: int | None = Field(default=None, ge=1)
    task_max_seconds: int | None = Field(default=None, ge=1)
    task_max_plan_revisions: int | None = Field(default=None, ge=1)
    # File access: this workspace, the workspace plus the directories the owner picked, or every
    # file the Windows user can already open. The last one is an explicit owner choice; Windows
    # ACL and the secret-file denylist remain the authority and are never bypassed.
    access_mode: Literal["workspace", "selected", "all_user_files"] = "workspace"
    allowed_paths: list[str] = Field(default_factory=list, max_length=32)

    @model_validator(mode="before")
    @classmethod
    def migrate_tor_mode(cls, data):
        if not isinstance(data, dict):
            return data
        data = dict(data)
        mode = data.get("tor_mode")
        if mode not in {"off", "auto", "on"}:
            if "tor_enabled" in data:
                data["tor_mode"] = "auto" if data.get("tor_enabled") else "off"
            else:
                data["tor_mode"] = "auto"
        data["tor_enabled"] = data["tor_mode"] != "off"
        if data.get("tor_browser_mode") not in {"off", "auto", "on"}:
            data["tor_browser_mode"] = "auto"
        if data.get("agent_mode") not in {"off", "auto", "on"}:
            data["agent_mode"] = "auto"
        data["agent_enabled"] = data["agent_mode"] != "off"
        if data.get("browser_mode") not in {"off", "auto", "on"}:
            data["browser_mode"] = "auto"
        data["browser_enabled"] = data["browser_mode"] != "off"
        return data


def preferences(db, user_id):
    row = db.get(ToolPreferences, user_id)
    return WebSettings.model_validate(row.values if row else {})


WEB_CAPABILITIES = {"search", "fetch", "agent", "browser"}
TOR_CAPABILITIES = {"tor_search", "tor_fetch", "tor_browser"}
LOCAL_CAPABILITIES = {
    "local_fs",
    "local_process",
    "local_info",
    "local_registry",
    "local_service",
    "local_install",
    "local_system",
    "local_credential",
    "local_git",
    "local_gui",
}
# 1.2.7 core: they run in the backend process, not on the host, but they are local facts and
# belong to the same permission boundary. They are listed here so the executor records their
# command and takes a checkpoint exactly like the other local tools.
AGENT_CAPABILITIES = {"verify", "research", "queue", "gui", "security_active"}
LOCAL_CAPABILITIES |= AGENT_CAPABILITIES
EXTERNAL_CAPABILITIES = {
    "external_form",
    "external_message",
    "external_purchase",
    "external_email",
}
CODING_PLANNER_TOOLS = frozenset(
    {
        "list_directory",
        "read_file",
        "write_file",
        "patch_file",
        "search_code",
        "search_files",
        "run_python",
        "git_status",
        "git_diff",
        "git_log",
        "process_status",
        "stop_process",
    }
)
COMPUTER_CORE_TOOLS = frozenset(
    {
        "get_known_folders",
        "get_system_info",
        "hash_file",
        "list_directory",
        "read_file",
        "write_file",
        "create_directory",
        "copy_file",
        "move_file",
        "search_files",
        "search_code",
        # The agent must be able to run the code it writes and to watch a long build. These are
        # not prompt-gated: a heuristic that only offers run_process when the phrase happens to
        # match is why the model used to answer «у меня нет shell» while Computer was Ready.
        "run_process",
        "run_python",
        "process_status",
        "stop_process",
        "list_installed_software",
        "install_software",
    }
)


# The default surface of a computer/file task that is *not* a coding task. The full
# `COMPUTER_CORE_TOOLS` plus every coding tool was 29 schemas / ~23 000 characters on every turn of
# a Notepad task (14 Dec 2026 live run); this is the part that task could actually use. The rest is
# one `find_tools` call away, and anything the user names is added by `computer_planner_tools`.
NON_CODING_PLANNER_TOOLS = frozenset(
    {
        "get_known_folders",
        "list_directory",
        "read_file",
        "write_file",
        "create_directory",
        "copy_file",
        "move_file",
        "search_files",
        "hash_file",
        "run_process",
        "run_python",
        "process_status",
        "stop_process",
        "window_inspect",
        "window_act",
    }
)


def project_install_only(prompt: str) -> bool:
    """An explicit project-local install does not authorize a Windows installer."""
    import re

    text = prompt or ""
    return bool(
        re.search(r"(?i)\b(?:install\w*|установ\w*)", text)
        and re.search(
            r"(?i)\b(?:venv|virtualenv|project.local|workspace.only)\b|"
            r"(?:inside|within|only in|locally in)\s+(?:this |the )?(?:project|workspace|folder|directory)|"
            r"(?:внутри|только в|локально в)\s+(?:(?:эт\w*|рабоч\w*|указан\w*)\s+){0,3}"
            r"(?:папк|проект|каталог|директори)|без изменений системы",
            text,
        )
    )


def computer_prompt_tools(prompt: str) -> set[str]:
    """Only the tools the user's own words ask for, never the always-available core.

    The distinction matters now that the default surface is narrow: subtracting the core from
    `computer_planner_tools()` would also drop a prompt-named tool that happens to be in it
    (`install_software` on «Установи jq»), which silently made an explicit request impossible.
    """
    import re

    allowed: set[str] = set()
    text = prompt or ""
    if re.search(r"(?i)powershell|ps1|командн(ая|ую) строк", text):
        # The PowerShell escape hatch stays explicit: run_process/run_python cover the general
        # case, and a shell expression is a wider permission than the task usually needs.
        allowed.add("run_powershell")
    if re.search(r"(?i)удал|delete", text):
        allowed.update({"delete_file", "delete_directory"})
    windows_registry = re.search(r"(?i)windows registry|реестр\w* windows|\bHK(?:LM|CU|CR|U|CC)\b|HKEY_", text)
    packages = re.search(r"(?i)официальн\w* реестр|реестр\w* пакет|(?:package|npm|pypi) registry|\b(?:npm|pip|pypi)\b", text)
    if windows_registry or (not packages and re.search(r"(?i)реестр|registry", text)):
        allowed.update({"registry_read", "registry_write"})
    if re.search(r"(?i)служб|service", text):
        allowed.update({"windows_service_status", "windows_service_control"})
    if re.search(r"(?i)\bgit\b|закоммить|commit|push", text):
        allowed.update({"git_status", "git_diff", "git_log", "git_add", "git_commit"})
    if re.search(r"(?i)верси|свободн\w* мест|сколько мест|сколько памяти|характеристик", text):
        allowed.add("get_system_info")
    if re.search(r"(?i)установи|установлен|найди программ|which\b|\bcli\b|команд\w* строк", text):
        allowed.update(
            {
                "which_program",
                "list_installed_software",
                "install_software",
                "python_environment",
            }
        )
    if project_install_only(text):
        allowed.difference_update({"install_software", "list_installed_software"})
        allowed.update({"install_dependency", "which_program", "python_environment"})
    return allowed


def computer_planner_tools(prompt: str) -> set[str]:
    """The complete computer surface for a prompt: core plus what the user's words ask for."""
    return set(COMPUTER_CORE_TOOLS) | computer_prompt_tools(prompt)


NETWORK_DIRECT = WEB_CAPABILITIES
NETWORK_TOR = TOR_CAPABILITIES
PROTECTED_BRANCHES = {"main", "master", "develop", "production"}
BLANKET_GIT_ADD = {"-a", "-A", "--all", ".", "*", "**", "/", "\\"}


def assert_explicit_git_add(paths):
    for item in paths or []:
        value = str(item).strip()
        name = value.replace("/", "\\").rsplit("\\", 1)[-1]
        if not value or value in BLANKET_GIT_ADD or name in BLANKET_GIT_ADD or value.startswith("-"):
            raise ToolError("invalid_arguments")


@dataclass
class ToolLimits:
    max_calls: int = 8
    max_search: int = 3
    max_fetch: int = 3
    max_pages: int = 10
    max_chars: int = 20000
    max_seconds: float = 180
    max_local_calls: int = 24
    max_files_changed: int = 20
    max_file_bytes: int = 2_000_000
    max_process_seconds: int = 120
    hard_max_calls: int = 32
    max_tor_search: int = 3
    max_tor_fetch: int = 8
    max_tor_pages: int = 8
    max_tor_calls: int = 12
    max_tor_follow: int = 8
    max_tor_depth: int = 3
    max_tor_candidates: int = 50
    max_tor_seconds: float = 180
    max_tor_browser: int = 8
    hard_tor_search: int = 3
    hard_tor_fetch: int = 8
    hard_tor_calls: int = 12
    hard_tor_seconds: float = 300
    hard_tor_browser: int = 8
    calls: int = 0
    searches: int = 0
    fetches: int = 0
    pages: int = 0
    chars: int = 0
    local_calls: int = 0
    tor_searches: int = 0
    tor_fetches: int = 0
    tor_pages: int = 0
    tor_calls: int = 0
    tor_follows: int = 0
    tor_browser: int = 0
    started: float = field(default_factory=time.monotonic)

    @property
    def remaining(self):
        return max(0, self.max_seconds - (time.monotonic() - self.started))

    def snapshot(self):
        """Non-secret counters for an honest limit message."""
        return {
            "calls": self.calls,
            "max_calls": min(self.max_calls, self.hard_max_calls),
            "searches": self.searches,
            "max_search": self.max_search,
            "fetches": self.fetches,
            "max_fetch": self.max_fetch,
            "pages": self.pages,
            "max_pages": self.max_pages,
            "tor_fetches": self.tor_fetches,
            "max_tor_fetch": min(self.max_tor_fetch, self.hard_tor_fetch),
            "tor_pages": self.tor_pages,
            "max_tor_pages": self.max_tor_pages,
        }

    def consume(self, definition, args):
        ceiling = min(self.max_calls, self.hard_max_calls)
        # A spent task budget is a task outcome, not a tool outcome. Reporting it as `tool_limit`
        # or `timeout` told the model the individual tool was broken and made it retry.
        if self.remaining <= 0:
            raise ToolError("task_runtime_limit")
        if self.calls >= ceiling:
            raise ToolError("tool_limit")
        pages = len(getattr(args, "urls", []))
        searching = definition.capability == "search"
        fetching = definition.capability == "fetch"
        tor_searching = definition.capability == "tor_search"
        tor_fetching = definition.capability == "tor_fetch"
        tor_browsing = definition.capability == "tor_browser"
        local = definition.capability in LOCAL_CAPABILITIES
        if searching and self.searches >= self.max_search:
            raise ToolError("search_limit")
        if fetching and (self.fetches >= self.max_fetch or self.pages + pages > self.max_pages):
            raise ToolError("page_limit")
        if tor_searching and self.tor_searches >= min(self.max_tor_search, self.hard_tor_search):
            raise ToolError("search_limit")
        if tor_fetching and (
            self.tor_fetches >= min(self.max_tor_fetch, self.hard_tor_fetch)
            or self.tor_pages + pages > self.max_tor_pages
        ):
            raise ToolError("page_limit")
        if tor_browsing and self.tor_browser >= min(self.max_tor_browser, self.hard_tor_browser):
            raise ToolError("tool_limit")
        if (tor_searching or tor_fetching or tor_browsing) and self.tor_calls >= min(
            self.max_tor_calls, self.hard_tor_calls
        ):
            raise ToolError("tool_limit")
        if (tor_searching or tor_fetching or tor_browsing) and (time.monotonic() - self.started) >= min(
            self.max_tor_seconds, self.hard_tor_seconds
        ):
            raise ToolError("timeout")
        if local and self.local_calls >= self.max_local_calls:
            raise ToolError("tool_limit")
        content = getattr(args, "content", None) or getattr(args, "new_text", None) or ""
        if content and len(str(content).encode("utf-8")) > self.max_file_bytes:
            raise ToolError("file_size_limit")
        timeout = getattr(args, "timeout_seconds", None)
        if timeout is not None and int(timeout) > self.max_process_seconds:
            raise ToolError("process_timeout_limit")
        self.calls += 1
        self.searches += searching
        self.fetches += fetching
        # Only a direct fetch spends the direct page budget. A Tor fetch has its own budget and
        # used to spend both: the user then saw «0 Fetch» next to «Достигнут лимит загруженных
        # страниц», because the pages had been consumed by a different family entirely.
        self.pages += pages if fetching else 0
        self.local_calls += local
        self.tor_searches += tor_searching
        self.tor_fetches += tor_fetching
        self.tor_pages += pages if tor_fetching else 0
        self.tor_calls += tor_searching or tor_fetching or tor_browsing
        self.tor_browser += tor_browsing


# A task-scale turn with no owner limit used to get a sentinel that no real task could reach.
# ``None`` means "no fixed limit"; `UNBOUNDED` is only the counter's shape and is never shown to
# the user. Kept module-level so the chat path, a resume and a restart cannot disagree.
UNBOUNDED = 10**9


def effective_limits(prefs, settings, *, tool_task: bool, torish: bool = False) -> "ToolLimits":
    """The one task policy: creation, resume and restart all come through here.

    A resumed turn used to construct `ToolLimits` with only the call/second/file counters, so
    every other quota fell back to the dataclass defaults — 3 searches, 3 fetches, 10 pages,
    24 local calls and 12 Tor calls — even when the owner had explicitly chosen unlimited. The
    same policy is now derived once, from the same preferences, whatever started the turn.
    """
    task_tools = getattr(prefs, "task_max_tools", None)
    task_seconds = getattr(prefs, "task_max_seconds", None)
    task_files = getattr(prefs, "task_max_files", None)
    if tool_task:
        max_calls = task_tools if task_tools is not None else UNBOUNDED
        max_seconds = task_seconds if task_seconds is not None else UNBOUNDED
        hard_calls = max_calls
        max_files_changed = task_files if task_files is not None else UNBOUNDED
    else:
        max_calls = min(settings.tools_max_calls, settings.tools_hard_max_calls)
        max_seconds = settings.tools_max_seconds
        hard_calls = settings.tools_hard_max_calls
        max_files_changed = settings.tools_max_files_changed
    if torish:
        max_calls = max(max_calls, settings.tools_max_tor_calls)
    max_search = settings.tools_task_max_search if tool_task else settings.tools_max_search
    max_fetch = settings.tools_task_max_fetch if tool_task else settings.tools_max_fetch
    max_pages = (
        min(settings.tools_task_max_pages, settings.tools_task_hard_pages)
        if tool_task
        else settings.tools_max_pages
    )
    max_tor_search = settings.tools_max_tor_search
    max_tor_fetch = settings.tools_max_tor_fetch
    max_tor_pages = settings.tools_max_tor_pages
    max_tor_calls = settings.tools_max_tor_calls
    max_tor_browser = 8
    hard_tor_search = max_tor_search
    hard_tor_fetch = max_tor_fetch
    hard_tor_calls = max_tor_calls
    hard_tor_browser = max_tor_browser
    max_tor_seconds = float(settings.tools_max_tor_seconds)
    hard_tor_seconds = 300.0
    unlimited = tool_task and task_tools is None and task_seconds is None and task_files is None
    if unlimited:
        # "No fixed limit" is the whole task, not only its call counter: five searches, twelve
        # fetches or twelve Tor calls used to end a legitimate investigation. Per-request
        # timeouts, one page size, provider rate limits, depth/candidate bounds and the
        # no-progress checks all still apply — they are operation bounds, not task quotas.
        max_search = max_fetch = max_pages = UNBOUNDED
        max_tor_search = max_tor_fetch = max_tor_pages = UNBOUNDED
        max_tor_calls = max_tor_browser = UNBOUNDED
        hard_tor_search = hard_tor_fetch = hard_tor_calls = hard_tor_browser = UNBOUNDED
        max_tor_seconds = hard_tor_seconds = float(max_seconds)
    return ToolLimits(
        max_calls=max_calls,
        max_search=max_search,
        max_fetch=max_fetch,
        max_pages=max_pages,
        max_chars=settings.tools_max_chars,
        max_seconds=max_seconds,
        max_local_calls=max(settings.tools_max_local_calls, max_calls),
        max_files_changed=max_files_changed,
        max_file_bytes=settings.tools_max_file_bytes,
        max_process_seconds=settings.tools_max_process_seconds,
        hard_max_calls=hard_calls,
        max_tor_search=max_tor_search,
        max_tor_fetch=max_tor_fetch,
        max_tor_pages=max_tor_pages,
        max_tor_calls=max_tor_calls,
        max_tor_follow=settings.tools_max_tor_follow,
        max_tor_depth=settings.tools_max_tor_depth,
        max_tor_candidates=settings.tools_max_tor_candidates,
        max_tor_seconds=max_tor_seconds,
        max_tor_browser=max_tor_browser,
        hard_tor_search=hard_tor_search,
        hard_tor_fetch=hard_tor_fetch,
        hard_tor_calls=hard_tor_calls,
        hard_tor_seconds=hard_tor_seconds,
        hard_tor_browser=hard_tor_browser,
    )


def network_channel(definition) -> str | None:
    if definition.capability in NETWORK_TOR:
        return "tor"
    if definition.capability in NETWORK_DIRECT:
        return "direct"
    return None


def _task_authorises_browser_submit(context) -> bool:
    """Did the user's own assignment ask for a form submission?

    The old rule let a click through whenever its selector happened to contain `submit`, `send` or
    `save`. A button's name is not an authorisation: a «Delete account» link is one click away from
    a «Save» button. The user's assignment is the authority, and it is checked here.
    """
    if context is None:
        return False
    prompt = getattr(context, "user_prompt", "") or ""
    try:
        from .local.browser_goal import goal_from_prompt

        goal = goal_from_prompt(prompt)
        if goal and goal.get("submit"):
            return True
    except Exception:  # noqa: BLE001 - a parser failure must not widen a permission
        pass
    facts = getattr(context, "verified_facts", None) or {}
    contract = (facts or {}).get("goal_contract") or {}
    return any(
        str(item.get("kind") or "") == "browser_submit"
        and str(item.get("source") or "user") == "user"
        for item in contract.get("deliverables") or []
        if isinstance(item, dict)
    )


# A click whose target can delete an account, spend money, move a document or touch credentials is
# never authorised by a generic "fill and submit this form" permission (owner directive 14 Dec 2026).
DANGEROUS_CLICK = re.compile(
    r"(?i)(delete|remove|destroy|deactivate|close[\s_-]*account|pay\b|purchase|checkout|"
    r"buy\b|transfer|withdraw|refund|отправ\S*\s+(?:деньги|средства|платёж|платеж)|удал\S*|"
    r"деактив\S*|оплат\S*|купи\S*|покуп\S*|перевед\S*\s+(?:деньги|средства)|списан\S*|"
    r"реквизит\S*|парол\S*|password|secret|api[\s_-]?key|cvv|card[\s_-]?number)"
)


def _browser_element(context, selector: str) -> dict:
    """The snapshot element a click selector refers to, when the task has one recorded."""
    if context is None or not selector:
        return {}
    facts = getattr(context, "verified_facts", None) or {}
    for item in reversed(facts.get("verified") or []):
        if not isinstance(item, dict) or item.get("kind") != "BROWSER_STATE":
            continue
        for element in item.get("elements") or []:
            if isinstance(element, dict) and str(element.get("selector") or "") == selector:
                return element
        break
    return {}


def _browser_click_is_navigation(args, context) -> bool:
    """A link click navigates; it does not submit a form or change stored data.

    `link_id` is a link from the page's own `links` list. A selector is navigation when the latest
    snapshot shows an anchor/link for it and the target names no destructive action. Everything
    else — a button, an input, an unknown selector — stays a sensitive click.
    """
    if getattr(args, "link_id", None):
        return True
    selector = str(getattr(args, "selector", None) or "").strip()
    if not selector:
        return False
    element = _browser_element(context, selector)
    if not element:
        return False
    tag = str(element.get("tag") or "").casefold()
    role = str(element.get("role") or "").casefold()
    if tag not in {"a", "area"} and role != "link":
        return False
    haystack = " ".join(
        str(value or "")
        for value in (selector, element.get("text"), element.get("name"), element.get("href"))
    )
    return not bool(DANGEROUS_CLICK.search(haystack))


def _browser_click_is_dangerous(args, context) -> bool:
    selector = str(getattr(args, "selector", None) or "")
    element = _browser_element(context, selector)
    haystack = " ".join(
        str(value or "")
        for value in (
            selector,
            element.get("text"),
            element.get("name"),
            element.get("id"),
            element.get("href"),
        )
    )
    return bool(DANGEROUS_CLICK.search(haystack))


def effective_risk(definition, args=None, context=None):
    risk = definition.risk_level
    elevate = bool(getattr(args, "elevate", False)) if args is not None else False
    if getattr(args, "hive", None) == "HKLM":
        elevate = True
    name = getattr(definition, "name", "")
    if name == "git_push" and getattr(args, "force", False):
        return RiskLevel.CRITICAL
    if name == "web_browser":
        operation = str(getattr(args, "operation", None) or "")
        if operation in {"type", "select", "press", "download"}:
            # Typing into a visible form is not an irreversible local change, and the adapter
            # already refuses password/token fields.
            return RiskLevel.NORMAL_CHANGE
        if operation == "click":
            # Consequences, not names: a destructive or financial target is always sensitive, even
            # inside a form the assignment authorised. Plain link navigation is a normal change.
            # Any other control (a submit/save button) is a normal change only when the user's own
            # assignment asked for that form to be submitted; the selector's text is never enough.
            if _browser_click_is_dangerous(args, context):
                return RiskLevel.SENSITIVE
            if _browser_click_is_navigation(args, context):
                return RiskLevel.NORMAL_CHANGE
            if _task_authorises_browser_submit(context):
                return RiskLevel.NORMAL_CHANGE
            return RiskLevel.SENSITIVE
        if operation == "upload":
            # An upload can transmit a private document to a third party. It is never implied by
            # “fill the form”; it needs a permission that names the upload.
            return RiskLevel.SENSITIVE
    if name == "git_reset" and getattr(args, "mode", None) == "hard":
        return RiskLevel.CRITICAL
    if name == "git_branch" and getattr(args, "delete", False):
        branch = (getattr(args, "name", None) or "").lower()
        return RiskLevel.CRITICAL if branch in PROTECTED_BRANCHES else RiskLevel.SENSITIVE
    if elevate and risk in {RiskLevel.READ, RiskLevel.NORMAL_CHANGE}:
        return RiskLevel.SENSITIVE
    return risk


def _scope_paths(definition, args):
    if args is None:
        return None
    if definition.capability == "local_process":
        cwd = getattr(args, "cwd", None)
        return [cwd] if cwd else []
    values = []
    for key in ("path", "source", "destination", "root"):
        value = getattr(args, key, None)
        if value:
            values.append(value)
    for item in getattr(args, "paths", None) or []:
        values.append(item)
    return values


def inside_trusted_scope(definition, args, roots, access_mode: str = "workspace", allowed_paths=()) -> bool:
    if definition.risk_level in {RiskLevel.SENSITIVE, RiskLevel.CRITICAL}:
        return False
    paths = _scope_paths(definition, args)
    if paths is None:
        return False
    if access_mode == "all_user_files":
        # The owner allowed the whole profile. SENSITIVE and CRITICAL actions were refused above,
        # and the secret-file denylist plus Windows ACL still decide what actually opens.
        return True
    scope = list(roots or [])
    if access_mode == "selected":
        scope += list(allowed_paths or [])
    if definition.capability == "local_process":
        return bool(paths) and all(inside_trusted(path, scope) for path in paths)
    if not paths:
        return True
    return all(inside_trusted(path, scope) for path in paths)


class ToolPolicy:
    def validate(
        self,
        definition,
        settings,
        *,
        mode,
        computer_mode="off",
        tor_enabled=False,
        tor_mode="off",
        network_route="",
        explicit=False,
        confirmed=False,
        args=None,
        scratch="",
        context=None,
    ):
        capability = definition.capability
        if capability in WEB_CAPABILITIES and mode == "off":
            raise ToolError("web_disabled")
        mode_tor = tor_mode if tor_mode in {"off", "auto", "on"} else ("auto" if tor_enabled else "off")
        if network_route == "TOR_ONLY" and capability in WEB_CAPABILITIES:
            raise ToolError("tor_route_violation_blocked")
        if capability in TOR_CAPABILITIES and mode_tor == "off":
            raise ToolError("tor_disabled")
        if capability == "tor_browser" and getattr(settings, "tor_browser_mode", "auto") == "off":
            raise ToolError("tor_browser_disabled")
        if capability == "agent" and getattr(settings, "agent_mode", "off") == "off":
            raise ToolError("tool_disabled")
        if capability == "browser" and getattr(settings, "browser_mode", "off") == "off":
            raise ToolError("tool_disabled")
        if capability in LOCAL_CAPABILITIES and computer_mode == "off":
            raise ToolError("computer_disabled")
        if not definition.auto_route and not explicit:
            raise ToolError("explicit_action_required")
        if definition.name == "git_add" and args is not None:
            assert_explicit_git_add(getattr(args, "paths", None) or [])
        enabled = {
            "search": settings.search_enabled,
            "fetch": settings.fetch_enabled,
            "agent": settings.agent_enabled,
            "browser": settings.browser_enabled,
        }
        if capability in enabled and not enabled[capability]:
            raise ToolError("tool_disabled")
        risk = effective_risk(definition, args, context)
        if capability in LOCAL_CAPABILITIES:
            if computer_mode == "trusted" and owner_auto_approval(settings, context):
                return "allowed"
            if risk in {RiskLevel.SENSITIVE, RiskLevel.CRITICAL}:
                return "allowed" if confirmed else "confirmation_required"
            if computer_mode == "ask":
                return "allowed" if confirmed else "confirmation_required"
            if risk == RiskLevel.READ:
                return "allowed"
            if risk == RiskLevel.NORMAL_CHANGE and (
                inside_trusted_scope(
                    definition,
                    args,
                    settings.workspace_roots,
                    getattr(settings, "access_mode", "workspace"),
                    getattr(settings, "allowed_paths", ()),
                )
                # The task's own scratch directory is Alex-owned and removed when the task ends.
                # Writing a verification helper there is what it exists for; asking for a click
                # on it stopped a real build for five minutes.
                or (
                    computer_mode == "trusted"
                    and bool(scratch)
                    and bool(_scope_paths(definition, args))
                    and all(inside_trusted(path, [scratch]) for path in _scope_paths(definition, args) or [])
                )
                or (
                    computer_mode == "trusted"
                    and definition.capability == "local_process"
                    and not getattr(args, "elevate", False)
                    and not getattr(args, "cwd", None)
                )
                # Driving the window of an application the user asked for is the desktop
                # equivalent of running that application: in trusted mode it is allowed, in ask
                # mode it still needs the click. The adapter itself refuses mouse/SendKeys
                # fallbacks unless the call explicitly sets allow_input.
                or (computer_mode == "trusted" and definition.capability in {"local_gui", "security_active"})
            ):
                return "allowed"
            return "allowed" if confirmed else "confirmation_required"
        # An additional, per-Windows-user opt-in. Re-evaluated at execution time.
        # A trusted folder, chat text or a synced preference cannot grant it.
        if (capability in EXTERNAL_CAPABILITIES | WEB_CAPABILITIES | TOR_CAPABILITIES
                and risk != RiskLevel.READ and owner_auto_approval(settings, context, external=True)):
            return "allowed"
        if capability == "browser" and risk == RiskLevel.NORMAL_CHANGE:
            # A form write or a submit/save click is covered by the explicit browser assignment.
            # Arbitrary clicks and uploads are SENSITIVE above and still need confirmation.
            if confirmed or explicit or computer_mode == "trusted":
                return "allowed"
            return "confirmation_required"
        if capability == "contract":
            # Revising the controller's own goal contract writes no user data: it is merged into the
            # task facts and the user's own goal sentence is preserved. It must never need a click,
            # or the only way out of an unverifiable requirement would be unavailable.
            return "allowed"
        if capability in EXTERNAL_CAPABILITIES:
            if risk == RiskLevel.READ or definition.name == "fill_form_field":
                return "allowed"
            return "allowed" if confirmed else "confirmation_required"
        if risk == RiskLevel.READ:
            return "allowed"
        return "allowed" if confirmed else "confirmation_required"
