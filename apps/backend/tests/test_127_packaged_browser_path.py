"""A frozen sidecar must find the per-user Playwright browser cache."""

from __future__ import annotations

import sys

from app.tools.tinyfish import browser


def test_a_frozen_sidecar_points_playwright_at_the_user_cache(tmp_path, monkeypatch):
    cache = tmp_path / "ms-playwright"
    cache.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert browser.local_playwright_browsers() == str(cache)
    assert browser.os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(cache)


def test_an_explicit_browsers_path_is_never_overridden(tmp_path, monkeypatch):
    cache = tmp_path / "ms-playwright"
    cache.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "custom"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert browser.local_playwright_browsers() == str(tmp_path / "custom")
    assert browser.os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(tmp_path / "custom")
