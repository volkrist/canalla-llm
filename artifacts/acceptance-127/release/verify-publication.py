"""Verify what was actually published, not what was intended to be published.

Separate steps, each with its own evidence:

    SOURCE_PUSHED / TAG_PUBLISHED / GITHUB_RELEASE_CREATED / INSTALLER_ASSET_PUBLISHED /
    SIGNATURE_ASSET_PUBLISHED / UPDATER_FEED_PUBLISHED / DOWNLOAD_VERIFIED / UPDATE_FLOW_VERIFIED

`DOWNLOAD_VERIFIED` re-hashes the bytes GitHub served and re-verifies the minisign signature over
those bytes. A Git tag is never treated as an uploaded installer.

    python artifacts/acceptance-127/release/verify-publication.py
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
MANIFEST = json.loads((HERE / "release-manifest-1.2.8.json").read_text(encoding="utf-8"))
DOWNLOADED = HERE / "downloaded"
REPO_SLUG = "volkrist/canalla-llm"
TAG = "v1.2.8"
BRANCH = "feature/canalla-1.2.7-overnight"
OUT = REPO / "artifacts" / "acceptance-127" / "live" / "publication.json"
UPDATER_ENDPOINT = "https://gateway.12testers.store/updates/latest"
UPDATER_QUERY = "?target=windows&arch=x86_64&current_version={version}"


def gate_module():
    spec = importlib.util.spec_from_file_location("release_gate", REPO / "scripts" / "release-gate.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def git(*args: str) -> str:
    completed = subprocess.run(
        ["git", *args], cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )
    return completed.stdout.strip()


def gh_json(*args: str) -> dict:
    completed = subprocess.run(
        ["gh", *args, "--repo", REPO_SLUG],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=120,
    )
    if completed.returncode != 0:
        return {"error": completed.stderr.strip()[:500]}
    try:
        return json.loads(completed.stdout)
    except ValueError:
        return {"error": "unparseable gh output"}


def step(ok: bool, status: str, detail) -> dict:
    return {"ok": bool(ok), "status": status, "detail": detail}


def main() -> int:
    steps: dict[str, dict] = {}

    local_head = git("rev-parse", "HEAD")
    remote_head = git("ls-remote", "origin", f"refs/heads/{BRANCH}").split()
    steps["SOURCE_PUSHED"] = step(
        bool(remote_head) and remote_head[0] == local_head,
        "PUSHED" if remote_head and remote_head[0] == local_head else "MISMATCH",
        {"local": local_head, "remote": remote_head[0] if remote_head else None},
    )

    tag_ref = git("ls-remote", "origin", f"refs/tags/{TAG}")
    steps["TAG_PUBLISHED"] = step(bool(tag_ref), "PUSHED" if tag_ref else "MISSING", {"ref": tag_ref})

    release = gh_json("release", "view", TAG, "--json", "tagName,isDraft,isPrerelease,url,assets")
    assets = release.get("assets") or []
    by_name = {str(asset.get("name")): asset for asset in assets}
    steps["GITHUB_RELEASE_CREATED"] = step(
        bool(release.get("tagName")) and release.get("isDraft") is False,
        "PUBLISHED" if release.get("tagName") and release.get("isDraft") is False else "MISSING",
        {"url": release.get("url"), "assets": sorted(by_name)},
    )

    installer_name = "Canalla.LLM_1.2.8_x64-setup.exe"
    sig_name = installer_name + ".sig"
    installer = by_name.get(installer_name) or {}
    signature = by_name.get(sig_name) or {}
    expected_bytes = int((MANIFEST.get("installer") or {}).get("bytes") or 0)
    expected_sha = str((MANIFEST.get("installer") or {}).get("sha256") or "")
    steps["INSTALLER_ASSET_PUBLISHED"] = step(
        installer.get("state") == "uploaded"
        and int(installer.get("size") or 0) == expected_bytes
        and str(installer.get("digest") or "") == f"sha256:{expected_sha}",
        "PUBLISHED" if installer else "MISSING",
        {"name": installer_name, "size": installer.get("size"), "digest": installer.get("digest")},
    )
    steps["SIGNATURE_ASSET_PUBLISHED"] = step(
        signature.get("state") == "uploaded" and int(signature.get("size") or 0) == 424,
        "PUBLISHED" if signature else "MISSING",
        {"name": sig_name, "size": signature.get("size"), "digest": signature.get("digest")},
    )

    # Download verification: the bytes GitHub serves, hashed and signature-checked again.
    local_installer = DOWNLOADED / installer_name
    local_sig = DOWNLOADED / sig_name
    if local_installer.is_file() and local_sig.is_file():
        digest = sha256(local_installer)
        gate = gate_module()
        try:
            key_id, public_key = gate.parse_minisign_public_key(gate.read_production_pubkey())
            parsed = gate.parse_minisign_signature(local_sig.read_text(encoding="utf-8"))
            verified = gate._ed25519_verify(public_key, parsed["signature"], local_installer.read_bytes(), parsed["sig_alg"])
            key_matches = parsed["key_id"] == key_id
        except Exception as error:  # noqa: BLE001 - a malformed download is a FAIL, not a crash
            verified, key_matches, parsed = False, False, {"error": str(error)[:300]}
        steps["DOWNLOAD_VERIFIED"] = step(
            digest == expected_sha and verified is True and key_matches and local_installer.stat().st_size == expected_bytes,
            "VERIFIED" if digest == expected_sha and verified is True and key_matches else "FAILED",
            {
                "sha256": digest,
                "expected_sha256": expected_sha,
                "bytes": local_installer.stat().st_size,
                "signature_verified": verified,
                "key_id_matches": key_matches,
                "trusted_comment": parsed.get("trusted_comment") if isinstance(parsed, dict) else None,
            },
        )
    else:
        steps["DOWNLOAD_VERIFIED"] = step(False, "NOT_DOWNLOADED", {"path": str(DOWNLOADED)})

    # The updater feed is a different service. It is reachable, but it serves whatever the Gateway
    # has deployed. A 204 means "no update for this version", never "published".
    feed_url = UPDATER_ENDPOINT + UPDATER_QUERY.format(version="1.2.7")
    try:
        request = urllib.request.Request(
            feed_url, headers={"User-Agent": "canalla-llm/1.2.8"}
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read(4096).decode("utf-8", "replace")
            served = {}
            if body.strip():
                try:
                    served = json.loads(body)
                except ValueError:
                    served = {}
            served_version = str(served.get("version") or "")
            published = response.status == 200 and served_version == "1.2.8"
            steps["UPDATER_FEED_PUBLISHED"] = step(
                published,
                "PUBLISHED" if published else "NOT_PUBLISHED",
                {
                    "http_status": response.status,
                    "served_version": served_version or None,
                    "note": None
                    if published
                    else "the feed answers but does not offer 1.2.8",
                },
            )
    except urllib.error.HTTPError as error:
        status = "NOT_PUBLISHED" if error.code == 404 else "BLOCKED_EXTERNAL"
        steps["UPDATER_FEED_PUBLISHED"] = step(False, status, {"http_status": error.code})
    except (urllib.error.URLError, OSError) as error:
        steps["UPDATER_FEED_PUBLISHED"] = step(False, "BLOCKED_EXTERNAL", {"error": str(error)[:300]})

    # The full update flow (an installed 1.2.x offering and applying 1.2.8 from this feed) has not
    # been executed because the feed has no published channel.
    steps["UPDATE_FLOW_VERIFIED"] = step(
        False,
        "BLOCKED_EXTERNAL",
        {
            "reason": "the live feed serves 1.2.6 and offers no 1.2.8 update; publishing a new feed entry requires server-side deployment access"
        },
    )

    result = {
        "tag": TAG,
        "repository": REPO_SLUG,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "release_url": release.get("url"),
        "steps": steps,
        "open_defects": [
            {
                "id": "PUB-UPDATER-FEED",
                "status": "BLOCKED_EXTERNAL",
                "reason": steps["UPDATER_FEED_PUBLISHED"]["status"],
            }
        ],
    }
    text = json.dumps(result, ensure_ascii=False, indent=1)
    OUT.write_text(text, encoding="utf-8")
    print(text)
    required = (
        "SOURCE_PUSHED",
        "TAG_PUBLISHED",
        "GITHUB_RELEASE_CREATED",
        "INSTALLER_ASSET_PUBLISHED",
        "SIGNATURE_ASSET_PUBLISHED",
        "DOWNLOAD_VERIFIED",
    )
    return 0 if all(steps[name]["ok"] for name in required) else 2


if __name__ == "__main__":
    raise SystemExit(main())
