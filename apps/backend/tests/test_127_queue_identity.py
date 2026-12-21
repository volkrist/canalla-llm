"""The queue must describe the build that exists, not the one that existed two releases ago.

`INSTALLED_BUILD` and `PUBLISHED_RELEASE` were literals (`1.2.9`) and stayed there after 1.2.10 and
1.2.11 were installed and published. The values are now derived from the installed stamp, the
release manifests and the publication records.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("execution_queue", REPO / "scripts" / "execution_queue.py")
queue_module = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = queue_module
_spec.loader.exec_module(queue_module)


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_the_scopes_come_from_their_own_files(tmp_path: Path, monkeypatch):
    live = tmp_path / "artifacts" / "acceptance-127" / "live"
    _write(
        live / "publication-1.2.11.json",
        {
            "version": "1.2.11",
            "steps": {
                name: {"ok": True}
                for name in (
                    "SOURCE_PUSHED",
                    "TAG_PUBLISHED",
                    "GITHUB_RELEASE_CREATED",
                    "INSTALLER_ASSET_PUBLISHED",
                    "SIGNATURE_ASSET_PUBLISHED",
                    "DOWNLOAD_VERIFIED",
                )
            },
        },
    )
    _write(
        live / "publication-1.2.10.json",
        {"version": "1.2.10", "steps": {"SOURCE_PUSHED": {"ok": True}}},
    )
    _write(
        tmp_path / "artifacts" / "acceptance-127" / "release-manifest-1.2.11.json",
        {"version": "1.2.11"},
    )
    monkeypatch.setattr(queue_module, "REPO", tmp_path)
    monkeypatch.setattr(queue_module, "installed_stamp", lambda: {"product_version": "1.2.11"})
    queue: dict = {"build_identity": {"STAGING_BUILD": "stage-7"}}
    queue_module.refresh_build_identity(queue)
    scopes = queue["build_identity"]
    assert scopes["INSTALLED_BUILD"] == "1.2.11"
    assert scopes["RELEASE_CANDIDATE"] == "1.2.11"
    assert scopes["PUBLISHED_RELEASE"] == "v1.2.11"
    assert scopes["STAGING_BUILD"] == "stage-7"


def test_an_incomplete_publication_is_not_a_published_release(tmp_path: Path, monkeypatch):
    live = tmp_path / "artifacts" / "acceptance-127" / "live"
    _write(live / "publication-9.9.9.json", {"version": "9.9.9", "steps": {"SOURCE_PUSHED": {"ok": False}}})
    monkeypatch.setattr(queue_module, "REPO", tmp_path)
    assert queue_module.published_release() is None
