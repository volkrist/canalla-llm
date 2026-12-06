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

PACKAGE = re.compile(
    r"^(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*"
    r"(?:\[[a-z0-9,._-]+\])?"
    r"(?:[<>=!~]=?[0-9a-z.*+_-]+)?$",
    re.IGNORECASE,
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
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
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
    async def execute(self, args: WhichArgs, context) -> ToolResult:
        result = []
        for name in args.names:
            clean = name.strip()
            if not NAME.match(clean):
                result.append({"name": clean, "found": False, "error": "invalid_name"})
                continue
            path = shutil.which(clean)
            entry: dict = {"name": clean, "found": bool(path), "path": path or ""}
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


class InstallProvider(ToolProvider[InstallArgs]):
    async def execute(self, args: InstallArgs, context) -> ToolResult:
        package = args.package.strip()
        if not PACKAGE.match(package):
            raise ToolError("package_name_invalid")
        cwd = Path(_absolute(args.cwd))

        if args.manager == "npm":
            npm = shutil.which("npm")
            if not npm:
                raise ToolError("npm_missing")
            code, out, err = await _run([npm, "install", "--no-audit", "--no-fund", package], str(cwd), 420)
            if code != 0:
                raise ToolError("install_failed")
            installed = ""
            try:
                _c, listed, _e = await _run([npm, "ls", package, "--depth=0"], str(cwd), 60)
                installed = listed.strip()[:400]
            except (ToolError, OSError):
                installed = ""
            payload = {
                "manager": "npm",
                "package": package,
                "cwd": str(cwd),
                "installed": True,
                "verified": bool(installed),
                "detail": installed,
                "stdout": out[-1500:],
            }
            return ToolResult(text=json.dumps(payload, ensure_ascii=False), metadata=payload)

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
        verified = False
        version = ""
        if module:
            try:
                vcode, vout, _verr = await _run(
                    [
                        str(python),
                        "-c",
                        "import importlib,sys;m=importlib.import_module(sys.argv[1]);"
                        "print(getattr(m,'__version__',''))",
                        module,
                    ],
                    str(cwd),
                    90,
                )
                verified = vcode == 0
                version = vout.strip().splitlines()[-1][:80] if vout.strip() else ""
            except (ToolError, OSError):
                verified = False
        payload = {
            "manager": "pip",
            "package": package,
            "module": module,
            "interpreter": str(python),
            "installed": True,
            "verified": verified,
            "version": version,
            "stdout": out[-1500:],
        }
        return ToolResult(
            text=json.dumps(payload, ensure_ascii=False),
            metadata=payload,
            errors=[] if verified or not module else ["install_unverified"],
        )


def register_toolchain_tools(registry) -> None:
    registry.register(
        ToolDefinition(
            "which_program",
            "Find installed programs and their versions (PATH). WHEN TO USE: before installing "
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
            "specifier); never a URL or a path. WHEN TO USE: the project needs a library that is "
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
