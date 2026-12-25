"""Self-provisioning: discover a tool, install a trusted dependency, verify, use it (1.2.7).

The product used to rely on the model improvising `pip install` inside a shell command. That gave
no verification, no version check and no typed failure. These three tools make the loop explicit:

    which_program        → what exists, where, which version
    install_dependency   → pip/npm install into the project's own environment, then prove it
    python_environment   → which interpreter a project really uses

Safety is structural, not a promise:

* the package argument must match a strict package grammar (no URLs, no paths, no flags, no
  shell metacharacters) — a model cannot turn an install into an arbitrary command;
* no shell is used and no installer script is piped anywhere;
* pip runs only in the project's environment (an existing `.venv`/`venv`, or one created with a
  real interpreter), never into the system site-packages;
* npm runs with `--no-audit --no-fund` in the project directory;
* TLS verification, Defender, UAC and the firewall are untouched;
* the result reports the version and a real import/`npm ls` check, so "installed" is not a claim.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from .contracts import RiskLevel, ToolDefinition, ToolError, ToolProvider, ToolResult
from .local.env import BLOCKED_ENV

PACKAGE = re.compile(
    r"^(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*"
    r"(?:\[[a-z0-9,._-]+\])?"
    r"(?:[<>=!~]=?[0-9a-z.*+_-]+)?$",
    re.IGNORECASE,
)
NPM_PACKAGE = re.compile(
    r"(?P<name>(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*)"
    r"(?:@(?P<version>\d+\.\d+\.\d+))?", re.IGNORECASE,
)
NAME = re.compile(r"^[a-z0-9][a-z0-9._+-]*$", re.IGNORECASE)


class WhichArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    names: list[str] = Field(min_length=1, max_length=12)
    purpose: str | None = Field(default=None, max_length=500)


class InstallArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    manager: str = Field(pattern="^(pip|npm)$")
    package: str = Field(min_length=1, max_length=120)
    cwd: str = Field(min_length=1, max_length=500)
    create_venv: bool = True
    purpose: str | None = Field(default=None, max_length=500)


class EnvironmentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cwd: str = Field(min_length=1, max_length=500)
    purpose: str | None = Field(default=None, max_length=500)


async def _run(argv: list[str], cwd: str, timeout: float = 240) -> tuple[int, str, str]:
    # Version probes and package installers are external programs. They do not
    # need the backend's credentials, even when launched in its environment.
    env = {
        key: value for key, value in os.environ.items()
        if key.upper() not in BLOCKED_ENV
        and not key.upper().endswith(("_SECRET", "_TOKEN", "_API_KEY", "_PASSWORD"))
        and key.upper() != "DATABASE_URL"
    }
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.communicate()
        raise ToolError("install_timeout") from None
    return (
        int(process.returncode or 0),
        out.decode("utf-8", "replace")[-8000:],
        err.decode("utf-8", "replace")[-8000:],
    )


def _absolute(cwd: str) -> str:
    value = str(cwd or "").strip()
    if not value:
        raise ToolError("path_invalid")
    path = Path(value)
    if not path.is_absolute():
        raise ToolError("path_not_absolute")
    if not path.exists():
        raise ToolError("path_missing")
    return str(path)


def _venv_python(cwd: Path) -> Path | None:
    for folder in (".venv", "venv"):
        for relative in ("Scripts/python.exe", "bin/python"):
            candidate = cwd / folder / relative
            if candidate.is_file():
                return candidate
    return None


def _system_python() -> str | None:
    found = shutil.which("python") or shutil.which("python3")
    if found:
        return found
    if os.name == "nt" and shutil.which("py"):
        return shutil.which("py")
    # A packaged backend cannot use its own executable as an interpreter.
    if not getattr(sys, "frozen", False):
        return sys.executable
    return None


def _module_of(package: str) -> str:
    base = package.split("[", 1)[0]
    base = re.split(r"[<>=!~]", base, 1)[0]
    if base.startswith("@"):
        return ""
    return base.replace("-", "_").replace(".", "_")


class WhichProvider(ToolProvider[WhichArgs]):
    @staticmethod
    def _windows_candidates(name: str, path: str | None) -> list[str]:
        """A new installer may leave an older executable on this process's PATH."""
        exe = name if name.lower().endswith(".exe") else name + ".exe"
        seen = {Path(path)} if path else set()
        candidates: list[str] = []

        def consider(directory: Path) -> None:
            candidate = directory / exe
            if candidate not in seen and candidate.is_file():
                seen.add(candidate)
                candidates.append(str(candidate))

        roots = [Path(os.environ.get(key, "")) for key in ("ProgramFiles", "ProgramFiles(x86)")]
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        if local.is_absolute() and len(local.drive) == 2:
            consider(local / "Microsoft" / "WinGet" / "Links")
            roots.append(local / "Programs")
        for root in roots:
            if not root.is_absolute() or len(root.drive) != 2:
                continue
            try:
                for app in root.iterdir():
                    if app.is_symlink() or app.is_junction() or not app.is_dir():
                        continue
                    for directory in (app, app / "bin"):
                        if not directory.is_symlink() and not directory.is_junction():
                            consider(directory)
                        if len(candidates) >= 5:
                            return candidates
            except OSError:
                continue
        return candidates

    async def execute(self, args: WhichArgs, context) -> ToolResult:
        result = []
        for name in args.names:
            clean = name.strip()
            if not NAME.fullmatch(clean) or ".." in clean:
                result.append({"name": clean, "found": False, "error": "invalid_name"})
                continue
            path = shutil.which(clean)
            entry: dict = {"name": clean, "found": bool(path), "path": path or ""}
            if os.name == "nt":
                entry["candidates"] = self._windows_candidates(clean, path)
            if path:
                for flag in ("--version", "-v"):
                    try:
                        code, out, err = await _run([path, flag], str(Path(path).parent), 15)
                    except (ToolError, OSError):
                        continue
                    text = (out or err).strip().splitlines()
                    if code == 0 and text:
                        entry["version"] = text[0][:120]
                        break
            result.append(entry)
        return ToolResult(
            text=json.dumps({"programs": result}, ensure_ascii=False),
            metadata={"found": [item["name"] for item in result if item["found"]]},
        )


class EnvironmentProvider(ToolProvider[EnvironmentArgs]):
    async def execute(self, args: EnvironmentArgs, context) -> ToolResult:
        cwd = Path(_absolute(args.cwd))
        venv = _venv_python(cwd)
        system = _system_python()
        chosen = str(venv or system or "")
        version = ""
        if chosen:
            try:
                code, out, err = await _run([chosen, "--version"], str(cwd), 20)
                version = (out or err).strip()[:120]
            except (ToolError, OSError):
                version = ""
        payload = {
            "cwd": str(cwd),
            "venv": str(venv) if venv else "",
            "interpreter": chosen,
            "version": version,
            "npm": shutil.which("npm") or "",
            "source": "venv" if venv else ("system" if system else "missing"),
            "guidance": (
                "Install the project into its own .venv and use that interpreter."
                if venv
                else "No project venv. Run install_dependency with manager=pip; it creates .venv "
                "with the system interpreter when one exists."
            ),
        }
        return ToolResult(text=json.dumps(payload, ensure_ascii=False), metadata=payload)


def _npm_version(package: str, code: int, listing: str) -> str:
    if code != 0:
        return ""
    try:
        entry = json.loads(listing)["dependencies"][package]
        if entry.get("invalid") or entry.get("missing") or entry.get("problems"):
            return ""
        version = entry.get("version")
        return version if isinstance(version, str) else ""
    except (ValueError, TypeError, KeyError, AttributeError):
        return ""


def _npm_executables(cwd: Path, name: str, version: str) -> list[str]:
    modules = cwd / "node_modules"
    manifest = modules / name / "package.json"
    try:
        if not manifest.resolve().is_relative_to(cwd.resolve()) or manifest.stat().st_size > 1_000_000:
            return []
        info = json.loads(manifest.read_text(encoding="utf-8"))
        if info.get("name") != name or info.get("version") != version:
            return []
        bins = info.get("bin")
        names = [name.split("/")[-1]] if isinstance(bins, str) else list(bins) if isinstance(bins, dict) else []
        paths = []
        for command in names[:32]:
            if not NAME.fullmatch(command):
                continue
            launcher = modules / ".bin" / (command + ".cmd" if os.name == "nt" else command)
            if launcher.is_file() and launcher.resolve().is_relative_to(modules.resolve()):
                paths.append(str(launcher))
        return paths
    except (OSError, ValueError, AttributeError, RuntimeError):
        return []


class InstallProvider(ToolProvider[InstallArgs]):
    async def execute(self, args: InstallArgs, context) -> ToolResult:
        package = args.package.strip()
        npm_spec = NPM_PACKAGE.fullmatch(package) if args.manager == "npm" else None
        if not (npm_spec if args.manager == "npm" else PACKAGE.fullmatch(package)):
            raise ToolError("package_name_invalid")
        cwd = Path(_absolute(args.cwd))

        if npm_spec:
            name = npm_spec["name"]
            npm = shutil.which("npm")
            if not npm:
                raise ToolError("npm_missing")
            code, out, err = await _run([npm, "install", "--no-audit", "--no-fund", package], str(cwd), 420)
            if code != 0:
                raise ToolError("install_failed")
            installed = ""
            try:
                status, listed, _ = await _run([npm, "ls", name, "--depth=0", "--json"], str(cwd), 60)
                installed = _npm_version(name, status, listed)
                if npm_spec["version"] and installed != npm_spec["version"]:
                    installed = ""
            except (ToolError, OSError):
                installed = ""
            payload = {
                "manager": "npm",
                "package": package,
                "cwd": str(cwd),
                "installed": True,
                "verified": bool(installed),
                "detail": installed,
                "version": installed,
                "executables": _npm_executables(cwd, name, installed) if installed else [],
                "stdout": out[-1500:],
            }
            return ToolResult(
                text=json.dumps(payload, ensure_ascii=False),
                metadata=payload,
                errors=[] if installed else ["install_unverified"],
            )

        python = _venv_python(cwd)
        if python is None:
            base = _system_python()
            if not base:
                raise ToolError("interpreter_missing")
            if not args.create_venv:
                raise ToolError("venv_missing")
            code, out, err = await _run([base, "-m", "venv", str(cwd / ".venv")], str(cwd), 300)
            if code != 0:
                raise ToolError("venv_create_failed")
            python = _venv_python(cwd)
            if python is None:
                raise ToolError("venv_create_failed")

        code, out, err = await _run(
            [
                str(python),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-input",
                package,
            ],
            str(cwd),
            600,
        )
        if code != 0:
            raise ToolError("install_failed")

        module = _module_of(package)
        executables: list[str] = []
        verified = False
        version = ""
        if module:
            try:
                vcode, vout, _verr = await _run(
                    [
                        str(python),
                        "-I",
                        "-c",
                        "import importlib,sys,re,json;from importlib import metadata as md;"
                        "norm=lambda s:re.sub('[-_.]+','-',s).lower();"
                        "name=sys.argv[1];dist=md.distribution(name);"
                        "mods=[m for m,ds in md.packages_distributions().items() "
                        "if any(norm(d)==norm(name) for d in ds) and m.isidentifier() and not m.startswith('_')];"
                        "mod=sys.argv[2] if sys.argv[2] in mods else next(iter(sorted(mods)));"
                        "importlib.import_module(mod);"
                        "scripts=[p.name for p in dist.entry_points if p.group=='console_scripts'];"
                        "print(json.dumps([mod,dist.version,scripts]))",
                        re.split(r"[<>=!~\[]", package, 1)[0],
                        module,
                    ],
                    str(cwd),
                    90,
                )
                if vcode == 0 and vout.strip():
                    module, version, scripts = json.loads(vout.strip().splitlines()[-1])
                    for name in scripts[:32]:
                        if not NAME.fullmatch(name):
                            continue
                        launcher = python.parent / (name + ".exe" if os.name == "nt" else name)
                        if launcher.is_file() and launcher.resolve().parent == python.parent.resolve():
                            executables.append(str(launcher))
                    verified = bool(module and version)
            except (ToolError, OSError, ValueError, TypeError):
                verified = False
        payload = {
            "manager": "pip",
            "package": package,
            "module": module,
            "interpreter": str(python),
            "executables": executables,
            "installed": True,
            "verified": verified,
            "version": version,
            "stdout": out[-1500:],
        }
        return ToolResult(
            text=json.dumps({
                **payload,
                "next_action": (
                    "Use run_process with executable set to interpreter and argv starting with the script "
                    "or -c. Use version above for the installed distribution. A module may lack __version__."
                    if verified else "Check the distribution and import before using this dependency."
                ),
            }, ensure_ascii=False),
            metadata=payload,
            errors=[] if verified or not module else ["install_unverified"],
        )


def register_toolchain_tools(registry) -> None:
    registry.register(
        ToolDefinition(
            "which_program",
            "Find installed programs and their versions (PATH). Windows candidates are alternate "
            "absolute paths, never executed here. Verify the new binary by path after installation "
            "even if PATH finds an older copy. WHEN TO USE: before installing "
            "anything, or to choose an interpreter/package manager that already exists. "
            "WHEN NOT: for files — use list_directory/search_files.",
            WhichArgs,
            "local_info",
            RiskLevel.READ,
            "free",
            60,
            "backend",
        ),
        WhichProvider(),
    )
    registry.register(
        ToolDefinition(
            "python_environment",
            "Show the interpreter a project really uses (its .venv, else the system Python), the "
            "npm path, and what to do when neither exists.",
            EnvironmentArgs,
            "local_info",
            RiskLevel.READ,
            "free",
            60,
            "backend",
        ),
        EnvironmentProvider(),
    )
    registry.register(
        ToolDefinition(
            "install_dependency",
            "Install one trusted dependency from PyPI into the project's own .venv, or from npm "
            "into the project, then prove it imports. Package names only (name, extras, a version "
            "specifier for pip, name@x.y.z for npm). Returns local CLI paths in executables. "
            "Never a URL or a path. WHEN TO USE: the project needs a library that is "
            "missing. WHEN NOT: to reinstall a broken system application — use install_software.",
            InstallArgs,
            "local_install",
            RiskLevel.NORMAL_CHANGE,
            "free",
            660,
            "backend",
        ),
        InstallProvider(),
    )
