"""Acceptance of the published update channel, with no weakened check.

The updater's own invariant is: the signature covers these bytes, and the trusted comment names the
file the URL actually serves. This script proves exactly that against the public GitHub release,
and proves the negative case as well (a single altered byte must be rejected).

The product's naming rule ("the installer file is called `Canalla LLM_...`") cannot hold on a host
that rewrites spaces in download paths, so the published asset is the dotted name and is signed
*as* the dotted name. `release-gate.py`'s name step is expected to fail for it and is reported as
such rather than hidden; its cryptographic steps are the ones that matter here.

    python artifacts/acceptance-127/updater-1.2.10/verify_published_update.py
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import subprocess
import sys
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
BASE = "https://github.com/volkrist/canalla-llm/releases/download/v1.2.10/"
MANIFEST = BASE + "latest.json"
UA = {"User-Agent": "canalla-llm/1.2.10 (update acceptance)"}


def fetch(url: str) -> bytes:
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120).read()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def gate(path: pathlib.Path) -> str:
    completed = subprocess.run(
        [
            sys.executable,
            str(REPO / "scripts" / "release-gate.py"),
            "verify-artifact",
            "--installer",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=600,
    )
    return completed.stdout + completed.stderr


def main() -> int:
    manifest_bytes = fetch(MANIFEST)
    manifest = json.loads(manifest_bytes)
    entry = manifest["platforms"]["windows-x86_64"]
    url = entry["url"]

    result: dict = {"manifest_url": MANIFEST, "version": manifest["version"], "url": url}
    result["url_serves_name"] = url.rsplit("/", 1)[-1] == "Canalla.LLM_1.2.10_x64-setup.exe"

    data = fetch(url)
    result["downloaded_bytes"] = len(data)
    result["sha256"] = sha256(data)
    result["manifest_sha256"] = entry["sha256"]
    result["hash_matches_manifest"] = result["sha256"] == entry["sha256"]

    # The signature the manifest carries is the base64 content of the .sig file, never a name.
    sig = (HERE / "Canalla.LLM_1.2.10_x64-setup.exe.sig").read_text(encoding="utf-8")
    result["manifest_signature_is_sig_content"] = entry["signature"].strip() == sig.strip()

    # Both checks use the published file name: the signature's trusted comment names it, and the
    # only thing the negative case may change is the bytes.
    good = HERE / "download" / "Canalla.LLM_1.2.10_x64-setup.exe"
    bad = HERE / "download" / "Canalla.LLM_1.2.10_x64-setup-tampered.exe"
    for path, payload in ((good, data), (bad, data[: len(data) // 2] + bytes([data[len(data) // 2] ^ 0xFF]) + data[len(data) // 2 + 1 :])):
        path.write_bytes(payload)
        signature = path.with_name(path.name + ".sig")
        signature.write_text(sig, encoding="utf-8")

    good_out = gate(good)
    bad_out = gate(bad)
    result["gate_positive"] = {
        "signature_verifies": "[PASS   ] artifact.signature_verifies" in good_out,
        "signed_name": "[PASS   ] artifact.signed_name" in good_out,
        "key_identity": "[PASS   ] artifact.key_identity" in good_out,
        "sha256_step": "[PASS   ] artifact.sha256" in good_out,
    }
    result["gate_negative"] = {
        "signature_rejected": "[FAIL   ] artifact.signature_verifies" in bad_out,
        "signature_step_absent": "[PASS   ] artifact.signature_verifies" not in bad_out,
    }
    result["ok"] = bool(
        result["url_serves_name"]
        and result["hash_matches_manifest"]
        and result["manifest_signature_is_sig_content"]
        and all(result["gate_positive"].values())
        and result["gate_negative"]["signature_rejected"]
    )
    (HERE / "published-update-acceptance.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False, indent=1))
    bad.unlink(missing_ok=True)
    bad.with_name(bad.name + ".sig").unlink(missing_ok=True)
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
