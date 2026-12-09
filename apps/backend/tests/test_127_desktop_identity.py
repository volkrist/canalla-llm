"""The installed Desktop EXE is the compiled one plus one declared bundler substitution.

"Same size and same version" is not proof. This pins the actual mechanism: Tauri's NSIS bundler
rewrites `__TAURI_BUNDLE_TYPE_VAR_UNK` to `__TAURI_BUNDLE_TYPE_VAR_NSS` (three bytes), and nothing
else may differ between the compiled image and the installed one.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

import importlib.util  # noqa: E402

SPEC = Path(__file__).resolve().parents[3] / "scripts" / "desktop-exe-identity.py"
MODULE = importlib.util.spec_from_file_location("desktop_exe_identity", SPEC)
identity = importlib.util.module_from_spec(MODULE)
MODULE.loader.exec_module(identity)


def test_the_bundler_substitution_is_the_only_change():
    compiled = b"\x00" * 32 + b"__TAURI_BUNDLE_TYPE_VAR_UNK" + b"\x00" * 32
    installed = compiled.replace(b"__TAURI_BUNDLE_TYPE_VAR_UNK", b"__TAURI_BUNDLE_TYPE_VAR_NSS")
    expected, found = identity.expected_installed(compiled)
    assert expected == identity.digest(installed)
    assert len(found) == 1
    assert found[0]["before_hex"] == "554e4b"
    assert found[0]["after_hex"] == "4e5353"


def test_an_undeclared_difference_changes_the_hash():
    compiled = b"\x00" * 16 + b"__TAURI_BUNDLE_TYPE_VAR_UNK" + b"\x00" * 16
    tampered = compiled.replace(b"__TAURI_BUNDLE_TYPE_VAR_UNK", b"__TAURI_BUNDLE_TYPE_VAR_NSS")
    tampered = tampered[:-1] + b"\x01"
    expected, _ = identity.expected_installed(compiled)
    assert identity.digest(tampered) != expected


def test_an_image_without_the_marker_is_left_alone():
    blob = b"no marker here"
    expected, found = identity.expected_installed(blob)
    assert found == []
    assert expected == identity.digest(blob)
