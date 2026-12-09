"""Prove which Desktop EXE the signed installer will install.

Tauri's NSIS bundler rewrites one three-byte constant in the compiled binary:

    __TAURI_BUNDLE_TYPE_VAR_UNK  ->  __TAURI_BUNDLE_TYPE_VAR_NSS

so the installed `alex-llm.exe` is *not* byte-identical to `target/release/alex-llm.exe`. That is
expected bundler behaviour, not a reproducibility defect — but "same size and version" is not proof.
This tool applies exactly that substitution to the compiled image and reports the hash the installed
file must have, plus every byte it changed. Anything else is a real difference.

    python scripts/desktop-exe-identity.py expected --compiled <exe>
    python scripts/desktop-exe-identity.py verify --compiled <exe> --installed <exe>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys

UNK = b"__TAURI_BUNDLE_TYPE_VAR_UNK"
NSS = b"__TAURI_BUNDLE_TYPE_VAR_NSS"


def substitutions(blob: bytes) -> list[dict]:
    out = []
    start = 0
    while True:
        index = blob.find(UNK, start)
        if index < 0:
            return out
        out.append(
            {
                "offset": index + len(UNK) - 3,
                "before_hex": "554e4b",
                "after_hex": "4e5353",
                "meaning": "__TAURI_BUNDLE_TYPE_VAR_UNK -> __TAURI_BUNDLE_TYPE_VAR_NSS",
            }
        )
        start = index + 1


def expected_installed(compiled: bytes) -> tuple[str, list[dict]]:
    """The exact image the bundler should install, and the bytes it is allowed to change."""
    found = substitutions(compiled)
    patched = compiled.replace(UNK, NSS)
    return hashlib.sha256(patched).hexdigest(), found


def digest(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("expected", "verify"):
        item = sub.add_parser(name)
        item.add_argument("--compiled", required=True)
        if name == "verify":
            item.add_argument("--installed", required=True)
        item.add_argument("--json", action="store_true")
    args = parser.parse_args()

    compiled = open(args.compiled, "rb").read()
    expected, found = expected_installed(compiled)
    result = {
        "compiled_sha256": digest(compiled),
        "compiled_bytes": len(compiled),
        "expected_installed_sha256": expected,
        "substitutions": found,
    }
    if args.command == "expected":
        print(json.dumps(result, indent=1))
        return 0

    installed = open(args.installed, "rb").read()
    result["installed_sha256"] = digest(installed)
    result["installed_bytes"] = len(installed)
    # A full-file comparison is the only honest check: same length, and every differing byte must
    # belong to a declared substitution.
    differing = [i for i in range(min(len(compiled), len(installed))) if compiled[i] != installed[i]]
    allowed = set()
    for item in found:
        allowed.update(range(item["offset"], item["offset"] + 3))
    result["differing_bytes"] = len(differing)
    result["undeclared_bytes"] = sorted(set(differing) - allowed)
    result["ok"] = (
        len(compiled) == len(installed)
        and digest(installed) == expected
        and not result["undeclared_bytes"]
    )
    print(json.dumps(result, indent=1))
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    sys.exit(main())
