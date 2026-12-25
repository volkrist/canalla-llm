"""Publish one signed installer to the Gateway's updater feed, safely.

The feed was never broken: it was serving 1.2.6, so an installed 1.2.11 correctly received 204.
This tool builds the manifest the deployed Gateway expects, validates it with the Gateway's own
parser, and with `--apply` uploads the installer and signature, backs up the old manifest and
replaces it atomically.

    python scripts/publish-gateway-update.py --installer <exe> --signature <sig> --version 1.2.12 \
        --notes-file artifacts/release-notes-1.2.12.md --dry-run
    python scripts/publish-gateway-update.py ... --apply --current-version 1.2.11

No secret is read or printed: the manifest is public data (URL, signature, digest).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import shlex
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "apps" / "gateway"))

BASE_URL = "https://gateway.12testers.store"
PLATFORM = "windows-x86_64"
REMOTE_DOWNLOADS = "/srv/canalla-downloads"
REMOTE_MANIFEST = "/var/lib/alex-gateway/updates/updates-manifest.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def build_manifest(
    *, installer: Path, signature: Path, version: str, notes: str, base_url: str
) -> dict:
    name = installer.name
    if name != f"Canalla LLM_{version}_x64-setup.exe":
        raise SystemExit(f"installer name {name!r} does not carry version {version}")
    sig_b64 = signature.read_text(encoding="utf-8").strip()
    try:
        decoded = base64.b64decode(sig_b64, validate=True).decode("utf-8")
    except Exception as error:  # noqa: BLE001 - the message is the diagnosis
        raise SystemExit(f"signature is not base64 minisign text: {error}") from error
    if not decoded.startswith("untrusted comment:") or "trusted comment:" not in decoded:
        raise SystemExit("signature does not contain a minisign trusted comment")
    encoded = urllib.parse.quote(name)
    return {
        "version": version,
        "pub_date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "channel": "stable",
        "notes": notes,
        "platforms": {
            PLATFORM: {
                "url": f"{base_url}/downloads/{encoded}",
                "signature": sig_b64,
                "sha256": sha256(installer),
            }
        },
    }


def validate(manifest: dict, version: str, current_version: str) -> None:
    """Parse the manifest with the deployed Gateway code, exactly as a client would."""
    from gateway import updates  # noqa: PLC0415 - path is set above

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False)
        path = handle.name
    try:
        status, body = updates.latest(
            path=path, inline="", platform=PLATFORM, current_version=current_version
        )
        if current_version == version:
            if status != 204:
                raise SystemExit(f"an equal version must not be offered (got {status})")
        else:
            if status != 200 or not body or body.get("version") != version:
                raise SystemExit(f"manifest refused for {current_version}: status={status} body={body}")
    finally:
        Path(path).unlink(missing_ok=True)


def remote(host: str, command: str) -> str:
    completed = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", host, command],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise SystemExit(f"remote command failed ({completed.returncode}): {completed.stderr.strip()[:400]}")
    return completed.stdout.strip()


def upload(host: str, source: Path, destination: str) -> None:
    completed = subprocess.run(
        ["scp", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", str(source), f"{host}:{destination}"],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise SystemExit(f"upload failed: {completed.stderr.strip()[:400]}")


def http_json(url: str) -> tuple[int, dict | None]:
    request = urllib.request.Request(url, headers={"User-Agent": "Canalla-Release/1.2.12"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.status == 204:
                return 204, None
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        if error.code == 204:
            return 204, None
        raise


def verify_published(manifest: dict, current_version: str) -> None:
    url = (
        f"{BASE_URL}/updates/latest?target=windows&arch=x86_64&current_version={current_version}"
    )
    status, body = http_json(url)
    if status != 200 or not body or body.get("version") != manifest["version"]:
        raise SystemExit(f"published feed did not offer {manifest['version']}: {status} {body}")
    artifact = body["platforms"][PLATFORM]
    digest = hashlib.sha256()
    request = urllib.request.Request(artifact["url"], headers={"User-Agent": "Canalla-Release/1.2.12"})
    with urllib.request.urlopen(request, timeout=120) as response:
        for block in iter(lambda: response.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != manifest["platforms"][PLATFORM]["sha256"]:
        raise SystemExit("the published installer bytes do not match the manifest digest")
    print(json.dumps({"feed": "200", "version": body["version"], "download_sha256": digest.hexdigest()}))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--installer", required=True, type=Path)
    parser.add_argument("--signature", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--notes-file", required=True, type=Path)
    parser.add_argument("--base-url", default=BASE_URL)
    parser.add_argument("--host", default="distance")
    parser.add_argument("--current-version", default="")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="validate and print only (default)")
    args = parser.parse_args()

    notes = args.notes_file.read_text(encoding="utf-8")
    manifest = build_manifest(
        installer=args.installer,
        signature=args.signature,
        version=args.version,
        notes=notes,
        base_url=args.base_url,
    )
    validate(manifest, args.version, args.version)
    validate(manifest, args.version, "0.0.0")
    print(json.dumps(manifest, ensure_ascii=False, indent=1)[:4000])
    if not args.apply:
        print("DRY RUN: manifest validated by the Gateway parser; nothing uploaded.")
        return 0
    if not args.current_version:
        raise SystemExit("--current-version is required with --apply (the version that must see the update)")

    with tempfile.TemporaryDirectory() as folder:
        local_manifest = Path(folder) / "updates-manifest.json"
        local_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        remote_installer = "/tmp/" + args.installer.name
        remote_signature = "/tmp/" + args.signature.name
        remote_manifest = "/tmp/canalla-updates-manifest.json"
        upload(args.host, args.installer, remote_installer)
        upload(args.host, args.signature, remote_signature)
        upload(args.host, local_manifest, remote_manifest)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        command = " && ".join(
            [
                "sudo -n install -o root -g root -m 0644 "
                + shlex.quote(remote_installer)
                + " "
                + shlex.quote(f"{REMOTE_DOWNLOADS}/{args.installer.name}"),
                "sudo -n install -o root -g root -m 0644 "
                + shlex.quote(remote_signature)
                + " "
                + shlex.quote(f"{REMOTE_DOWNLOADS}/{args.signature.name}"),
                "sudo -n cp "
                + shlex.quote(REMOTE_MANIFEST)
                + " "
                + shlex.quote(f"{REMOTE_MANIFEST}.bak-{stamp}"),
                "sudo -n install -o alex-gateway -g alex-gateway -m 0640 "
                + shlex.quote(remote_manifest)
                + " "
                + shlex.quote(f"{REMOTE_MANIFEST}.new"),
                "sudo -n mv -f "
                + shlex.quote(f"{REMOTE_MANIFEST}.new")
                + " "
                + shlex.quote(REMOTE_MANIFEST),
            ]
        )
        remote(args.host, command)
    verify_published(manifest, args.current_version)
    print("APPLIED and verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
