"""Verify the published 1.2.9 assets by downloading them again."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
MANIFEST = json.loads((HERE / "release-manifest-1.2.9.json").read_text(encoding="utf-8"))
NAME = "Canalla.LLM_1.2.9_x64-setup.exe"
TAG = "v1.2.9"
REPO_SLUG = "volkrist/canalla-llm"
OUT = REPO / "artifacts" / "acceptance-127" / "live" / "publication-1.2.9.json"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def gate():
    spec = importlib.util.spec_from_file_location("release_gate", REPO / "scripts" / "release-gate.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def main() -> int:
    release = json.loads(
        subprocess.run(
            ["gh", "release", "view", TAG, "--repo", REPO_SLUG, "--json", "tagName,isDraft,assets,url"],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout
    )
    assets = {row["name"]: row for row in release["assets"]}
    installer = assets.get(NAME) or {}
    signature = assets.get(NAME + ".sig") or {}
    download = HERE / "downloaded"
    download.mkdir(exist_ok=True)
    for name in (NAME, NAME + ".sig"):
        subprocess.run(
            ["gh", "release", "download", TAG, "--repo", REPO_SLUG, "--pattern", name, "--dir", str(download), "--clobber"],
            check=True, capture_output=True,
        )
    local = download / NAME
    local_sig = download / (NAME + ".sig")
    digest = sha256(local)
    public_key_id, public_key = gate().parse_minisign_public_key(gate().read_production_pubkey())
    parsed = gate().parse_minisign_signature(local_sig.read_text(encoding="utf-8"))
    verified = gate()._ed25519_verify(public_key, parsed["signature"], local.read_bytes(), parsed["sig_alg"])
    expected = MANIFEST["installer"]
    steps = {
        "SOURCE_PUSHED": {
            "ok": subprocess.run(
                ["git", "ls-remote", "origin", "refs/tags/" + TAG],
                cwd=REPO, capture_output=True, text=True, check=False,
            ).stdout.strip().endswith("refs/tags/" + TAG),
            "detail": "tag ref present on origin",
        },
        "TAG_PUBLISHED": {"ok": bool(release["tagName"]), "detail": release["tagName"]},
        "GITHUB_RELEASE_CREATED": {"ok": not release["isDraft"] and bool(release["tagName"]), "detail": release["url"]},
        "INSTALLER_ASSET_PUBLISHED": {
            "ok": installer.get("state") == "uploaded"
            and int(installer.get("size") or 0) == int(expected["bytes"])
            and installer.get("digest") == f"sha256:{expected['sha256']}",
            "detail": {"size": installer.get("size"), "digest": installer.get("digest")},
        },
        "SIGNATURE_ASSET_PUBLISHED": {"ok": signature.get("state") == "uploaded", "detail": signature.get("size")},
        "DOWNLOAD_VERIFIED": {
            "ok": digest == expected["sha256"] and verified is True and parsed["key_id"] == public_key_id,
            "detail": {"sha256": digest, "signature_verified": verified, "key_id_matches": parsed["key_id"] == public_key_id},
        },
    }
    result = {
        "tag": TAG,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "release_url": release["url"],
        "steps": steps,
        "ok": all(step["ok"] for step in steps.values()),
    }
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
