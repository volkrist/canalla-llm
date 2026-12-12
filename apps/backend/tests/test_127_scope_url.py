"""A URL is not a Windows workspace root.

The browser task was bound to `s:\\www.selenium.dev\\selenium\\web` because the `/` in `https://`
was read as a POSIX path and normalised onto the current drive. That made every browser task carry
a nonsense filesystem scope.
"""

from __future__ import annotations

from app.tools.local.scope import infer_primary


def test_a_url_is_not_a_path(tmp_path):
    root = str(tmp_path / "workspace")
    (tmp_path / "workspace").mkdir()
    prompt = "Open https://www.selenium.dev/selenium/web/web-form.html in the browser."
    assert infer_primary(prompt, [root]) == root


def test_a_real_path_next_to_a_url_still_wins(tmp_path):
    root = str(tmp_path / "workspace")
    target = tmp_path / "workspace" / "app"
    target.mkdir(parents=True)
    prompt = f"Open https://example.com in the browser, then fix {target}"
    assert infer_primary(prompt, [root]) == str(target)
