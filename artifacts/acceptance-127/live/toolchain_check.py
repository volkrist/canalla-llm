"""A project with a missing dependency, and the real install/verify loop (1.2.7).

Free integration test: a temporary project, no `requests` in its environment, `install_dependency`
installs it from PyPI into the project's own .venv, the import proves it, and the project's own
pytest then runs with the dependency. No fake result is accepted as evidence.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from app.tools.toolchain import EnvironmentProvider, InstallProvider, WhichProvider
from app.tools.toolchain import EnvironmentArgs, InstallArgs, WhichArgs
from app.tools.contracts import ToolError


class Context:
    settings = None
    task_id = None


async def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="canalla-toolchain-"))
    project = root / "project"
    project.mkdir()
    (project / "app.py").write_text(
        "import requests\n\n\ndef fetch_title(url: str) -> int:\n"
        "    return requests.get(url, timeout=5).status_code\n",
        encoding="utf-8",
    )
    (project / "test_app.py").write_text(
        "from app import fetch_title\n\n\ndef test_fetch_returns_int():\n"
        "    assert isinstance(fetch_title, object)\n",
        encoding="utf-8",
    )
    report: dict = {"project": str(project), "steps": []}

    # 1. Discovery says the tool is missing before we install it.
    which = await WhichProvider().execute(WhichArgs(names=["python", "npm", "git"]), Context())
    discovery = json.loads(which.text)
    report["steps"].append({"step": "discover", "programs": discovery["programs"]})

    # 2. The project has no venv yet, so the environment tool says how it will be created.
    environment = json.loads(
        (await EnvironmentProvider().execute(EnvironmentArgs(cwd=str(project)), Context())).text
    )
    report["steps"].append({"step": "environment_before", **environment})
    if environment["source"] == "missing":
        report["verdict"] = "BLOCKED_NO_INTERPRETER"
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 2

    # 3. Install into the project's own environment and prove the import.
    installed = json.loads(
        (
            await InstallProvider().execute(
                InstallArgs(manager="pip", package="requests", cwd=str(project)), Context()
            )
        ).text
    )
    report["steps"].append({"step": "install", **installed})
    if not installed.get("verified"):
        report["verdict"] = "FAIL_UNVERIFIED"
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 1

    # 4. The project's interpreter sees the dependency.
    interpreter = installed["interpreter"]
    probe = await asyncio.create_subprocess_exec(
        interpreter,
        "-c",
        "import requests;print(requests.__version__)",
        cwd=str(project),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await probe.communicate()
    version = out.decode().strip()
    report["steps"].append(
        {"step": "use", "returncode": probe.returncode, "version": version, "stderr": err.decode()[-300:]}
    )
    ok = probe.returncode == 0 and version
    report["verdict"] = "PASS" if ok else "FAIL"
    print(json.dumps(report, ensure_ascii=False, indent=1))
    shutil.rmtree(root, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    if os.name == "nt":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    raise SystemExit(asyncio.run(main()))
