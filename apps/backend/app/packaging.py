"""Packaged vs source resource resolver. Mutable user data stays in data_paths."""

from __future__ import annotations

import json
import os
import sys
from functools import lru_cache
from pathlib import Path

PACKAGED_CORS = '["https://tauri.localhost","tauri://localhost"]'


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def is_packaged() -> bool:
    return os.environ.get("ALEX_PACKAGED", "").strip() == "1" or is_frozen()


def app_resource_root() -> Path:
    override = (os.environ.get("ALEX_APP_RESOURCE_DIR") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def apply_runtime_environment() -> None:
    if not is_packaged():
        return
    os.environ["ALEX_PACKAGED"] = "1"
    os.environ.setdefault("APP_ENV", "production")
    os.environ.setdefault("CORS_ORIGINS", PACKAGED_CORS)
    os.environ.setdefault("LLM_PROVIDER", "llamacpp")
    os.environ.setdefault("LLM_CONNECTION_MODE", "runpod")


def alembic_config():
    from alembic.config import Config

    root = app_resource_root()
    ini = root / "alembic.ini"
    if not ini.is_file():
        ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    scripts = root / "alembic"
    if not scripts.is_dir():
        scripts = ini.parent / "alembic"
    if not ini.is_file() or not scripts.is_dir():
        raise FileNotFoundError("alembic_resources_missing")
    config = Config(str(ini))
    config.set_main_option("script_location", str(scripts.resolve()))
    return config


@lru_cache(maxsize=1)
def build_info() -> dict:
    """Non-secret build identity of the running sidecar, for an honest acceptance binding.

    An acceptance harness must be able to prove that the backend it talked to is the artifact it
    certifies. The stamp carries hashes and a source digest, never a credential.
    """
    candidates = [
        app_resource_root() / "build-stamp.json",
        app_resource_root().parent / "build-stamp.json",
        Path(__file__).resolve().parents[2]
        / "desktop"
        / "src-tauri"
        / "sidecar"
        / "alex-backend"
        / "build-stamp.json",
    ]
    for path in candidates:
        try:
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                return {
                    "version": str(data.get("version") or data.get("product_version") or ""),
                    "source_digest": str(data.get("source_digest") or ""),
                    "backend_exe_sha256": str(data.get("backend_exe_sha256") or ""),
                    "source_files": int(data.get("source_files") or 0),
                }
        except (OSError, ValueError, TypeError):
            continue
    return {}


def package_file(*parts: str) -> Path:
    candidates = [
        app_resource_root().joinpath(*parts),
        Path(__file__).resolve().parents[1].joinpath(*parts),
    ]
    if parts and parts[0] == "app":
        candidates.append(Path(__file__).resolve().parent.joinpath(*parts[1:]))
    for path in candidates:
        if path.is_file():
            return path
    raise FileNotFoundError("/".join(parts))
