"""Tor Search is configured out of the box, through Tor only (1.2.7)."""

from __future__ import annotations

from app.config import Settings


def test_tor_search_has_a_real_default_provider():
    settings = Settings()
    providers = settings.tor_search_providers
    assert providers, "an empty list made every Tor search say 'not configured'"
    templates = [item.get("url_template", "") for item in providers if isinstance(item, dict)]
    assert templates
    for template in templates:
        assert "{query}" in template
        assert template.startswith(("http://", "https://"))


def test_a_provider_file_still_wins_over_the_default(tmp_path):
    path = tmp_path / "providers.json"
    path.write_text(
        '[{"name": "custom", "url_template": "http://example.onion/search?q={query}"}]',
        encoding="utf-8",
    )
    settings = Settings(tor_search_providers=[], tor_search_providers_file=str(path))
    providers = settings.tor_search_providers
    assert [item["name"] for item in providers] == ["custom"]
