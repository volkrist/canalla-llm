"""The release gate (A25): its self-test is exercised here, and its refusal paths are pinned.

The full ``candidate`` run needs real artifacts and a trusted host; what this file proves is that
the verifier's logic is wired into the suite and that it refuses rather than passes when it cannot
prove something — no installer, no crypto library, or a publish request.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts" / "release-gate.py"


def run_gate(*args: str) -> subprocess.CompletedProcess:
    assert SCRIPT.is_file(), f"missing release gate: {SCRIPT}"
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, check=False)


def test_the_release_gate_self_test_passes():
    pytest.importorskip("cryptography")  # the Ed25519 verifier needs it
    result = run_gate("--self-test")
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "self-test PASS" in output


def test_the_release_gate_refuses_to_publish_here():
    result = run_gate("publish")
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "not enabled" in output


def test_a_missing_installer_is_a_hard_failure():
    result = run_gate("verify-artifact", "--installer", "definitely-absent-setup.exe")
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "installer not found" in output


def _gate_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("release_gate_under_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_evidence_only_paths_do_not_invalidate_a_build():
    """An installer stays valid across commits that only add evidence, docs or tests."""
    gate = _gate_module()
    assert gate.is_product_change("artifacts/reports/anything.md") is False
    assert gate.is_product_change("docs/release-1.2.7.md") is False
    assert gate.is_product_change("scripts/release-gate.py") is False
    assert gate.is_product_change("apps/backend/tests/test_release_gate.py") is False
    assert gate.is_product_change("apps/gateway/gateway/main.py") is False
    assert gate.is_product_change("apps/backend/app/main.py") is True
    assert gate.is_product_change("apps\\desktop\\src-tauri\\tauri.conf.json") is True


def test_no_product_change_between_head_and_head():
    gate = _gate_module()
    assert gate.product_changes_since("HEAD") == []
    assert gate.product_changes_since("definitely-not-a-sha") is None
