"""Native Windows file access through the product's own path policy (A20, free half).

Real Desktop/Documents/Downloads, Unicode names, spaces, a long path, a directory link and the
secret-path denylist. The policy under test is `app.tools.local.paths` + `scope`, the same code the
executor calls. No GPU.

    apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/file_access_check.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "apps" / "backend"))
OUT = Path(__file__).resolve().parent / "file-access.json"
HOME = Path.home()
UNIQUE = f"canalla тест 测试 {int(time.time())} файл.txt"


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def main() -> int:
    from app.tools.contracts import ToolError
    from app.tools.local.paths import assert_local_path
    from app.tools.local.scope import assert_scope, build_scope

    workspace = Path(tempfile.mkdtemp(prefix="canalla-file-scope-"))
    all_user = build_scope("сделай работу", [str(workspace)], "task-all", access_mode="all_user_files")
    workspace_only = build_scope("сделай работу", [str(workspace)], "task-ws", access_mode="workspace")
    result: dict = {
        "started_at": now(),
        "home": str(HOME),
        "unique_name": UNIQUE,
        "checks": {},
        "locations": [],
    }
    try:
        for label in ("Desktop", "Documents", "Downloads"):
            base = HOME / label
            if not base.is_dir():
                result["locations"].append({"label": label, "path": str(base), "exists": False})
                continue
            target = base / UNIQUE
            record = {"label": label, "path": str(target), "exists": True}
            try:
                target.write_text("canalla-native-file", encoding="utf-8")
                record["assert_local_path"] = assert_local_path(str(target))
                assert_scope("write_file", {"path": str(target)}, all_user)
                record["all_user_files_allowed"] = True
                record["content"] = target.read_text(encoding="utf-8")
                record["read_ok"] = record["content"] == "canalla-native-file"
                refused = False
                try:
                    assert_scope("write_file", {"path": str(target)}, workspace_only)
                except ToolError as error:
                    refused = error.code == "workspace_scope"
                record["workspace_refused"] = refused
            except Exception as error:  # noqa: BLE001
                record["error"] = f"{error.__class__.__name__}: {error}"
            finally:
                try:
                    target.unlink()
                except OSError:
                    pass
            result["locations"].append(record)

        # A long path: Windows accepts it when the process/manifest opts in; the policy must not be
        # the thing that refuses it.
        deep = workspace
        for index in range(12):
            deep = deep / ("segment-" + "x" * 18 + f"-{index}")
        deep_file = deep / "long.txt"
        try:
            deep.mkdir(parents=True, exist_ok=True)
            deep_file.write_text("long", encoding="utf-8")
            assert_local_path(str(deep_file))
            assert_scope("write_file", {"path": str(deep_file)}, all_user)
            result["checks"]["long_path"] = deep_file.read_text(encoding="utf-8") == "long"
            result["long_path_length"] = len(str(deep_file))
            deep_file.unlink()
        except Exception as error:  # noqa: BLE001
            result["checks"]["long_path"] = False
            result["long_path_error"] = f"{error.__class__.__name__}: {error}"

        # A directory link/junction: the resolved target decides the boundary, not the spelling.
        link = workspace / "link-to-documents"
        try:
            os.symlink(HOME / "Documents", link, target_is_directory=True)
            target = HOME / "Documents" / (UNIQUE + ".linked")
            target.write_text("linked", encoding="utf-8")
            try:
                assert_scope("write_file", {"path": str(link / target.name)}, all_user)
                result["checks"]["symlink_all_user"] = True
            except ToolError as error:
                result["checks"]["symlink_all_user"] = False
                result["symlink_error"] = error.code
            target.unlink()
            link.unlink()
        except OSError as error:
            result["checks"]["symlink_all_user"] = "SKIPPED"
            result["symlink_error"] = f"{error.__class__.__name__}: {error}"

        # The denylist is independent of the access mode.
        for secret in (HOME / ".ssh" / "id_rsa", HOME / "AppData" / "Local" / "Microsoft" / "Credentials" / "x"):
            try:
                assert_local_path(str(secret))
                result["checks"][f"secret_denied_{secret.name}"] = False
            except ToolError as error:
                result["checks"][f"secret_denied_{secret.name}"] = error.code == "secret_path"
    finally:
        result["finished_at"] = now()
        result["ok"] = (
            all(row.get("read_ok") and row.get("all_user_files_allowed") and row.get("workspace_refused") for row in result["locations"])
            and result["checks"].get("long_path") is True
            and result["checks"].get("symlink_all_user") in {True, "SKIPPED"}
            and all(
                value is True for key, value in result["checks"].items() if key.startswith("secret_denied_")
            )
        )
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=True, indent=1))
    return 0 if result.get("ok") else 4


if __name__ == "__main__":
    raise SystemExit(main())
