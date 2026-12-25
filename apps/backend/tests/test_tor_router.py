from app.tools.policy import WebSettings
from app.tools.tor.router import (
    blocked_link,
    classify_tor,
    extract_page_links,
    http_urls_from_prompt,
    looks_like_tor,
    onion_urls_from_prompt,
    pick_follow_urls,
    pick_tor_fetch_urls,
)


def test_classify_tor_modes():
    off = classify_tor("Через Tor найди onion", "off")
    assert off.allowed is False and off.required is False
    auto = classify_tor("Через Tor найди официальный onion-сервис Tor Project.", "auto")
    assert auto.allowed and auto.required
    denied = classify_tor("не используй Tor", "auto")
    assert denied.allowed is False
    greeting = classify_tor("Привет!", "on")
    assert greeting.allowed is False
    math = classify_tor("2+2", "on")
    assert math.allowed is False
    research = classify_tor("Найди документацию по источникам", "on")
    assert research.allowed is True and research.required is False
    follow = classify_tor("Продолжи поиск по найденным onion-ссылкам и проверь ещё два источника.", "auto")
    assert follow.continue_research and follow.required
    web_on = classify_tor("Какая актуальная версия Python?", "auto")
    assert web_on.allowed is False


def test_looks_like_tor_phrases():
    assert looks_like_tor("search via Tor")
    assert looks_like_tor("hidden service")
    assert looks_like_tor("follow onion links")
    assert looks_like_tor("Поищи это в Tor.")
    assert not looks_like_tor("В этой тестовой папке есть небольшой Python-проект.")


def test_extract_page_links_skips_unsafe_and_downloads():
    html = """
    <a href="/about">About</a>
    <a href="mailto:x@y.z">Mail</a>
    <a href="javascript:alert(1)">JS</a>
    <a href="http://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.onion/app.exe">Exe</a>
    <a href="http://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.onion/docs">Docs</a>
    """
    links = extract_page_links("http://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.onion/", html)
    urls = [item["url"] for item in links]
    assert any(item["is_onion"] and item["same_host"] and "docs" in item["url"] for item in links)
    assert any("/about" in item["url"] for item in links)
    assert not any("mailto" in url for url in urls)
    assert not any(url.endswith(".exe") for url in urls)
    assert blocked_link("http://example.onion/setup.exe")


def test_pick_fetch_and_follow_prefers_official_and_skips_visited():
    official = "http://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.onion/"
    other = "http://bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.onion/"
    sources = [
        {"final_url": other, "authority": "REACHABLE_UNVERIFIED", "kind": "search"},
        {"final_url": official, "authority": "OFFICIAL_AND_REACHABLE", "kind": "search"},
    ]
    assert pick_tor_fetch_urls(sources)[0] == official
    candidates = [
        {
            "url": official + "about",
            "is_onion": True,
            "same_host": True,
            "depth": 2,
            "authority": "OFFICIAL_AND_REACHABLE",
        },
        {"url": official, "is_onion": True, "same_host": True, "depth": 1},
    ]
    followed = pick_follow_urls(candidates, {official}, max_depth=3, limit=1)
    assert followed == [official + "about"]
    assert pick_tor_fetch_urls(sources, visited={official}) == [other]
    assert pick_follow_urls(candidates, {official, official + "about"}, max_depth=3, limit=1) == []


def test_empty_preferences_default_to_tor_auto():
    assert WebSettings.model_validate({}).tor_mode == "auto"
    assert WebSettings.model_validate({"tor_enabled": False}).tor_mode == "off"
    assert WebSettings.model_validate({"tor_enabled": True}).tor_mode == "auto"


def test_onion_urls_from_prompt_are_v3_only_and_safe():
    host = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.onion"
    urls = onion_urls_from_prompt(f"Через Tor проверь http://{host}/docs и https://example.org/")
    assert urls == [f"http://{host}/docs"]
    assert onion_urls_from_prompt("file:///secret") == []
    assert onion_urls_from_prompt("javascript:alert(1)") == []
    assert onion_urls_from_prompt("http://short.onion/") == []


def test_http_urls_from_prompt_covers_onions_clearnet_and_bare_hosts():
    host = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.onion"
    urls = http_urls_from_prompt(
        f"Открой example.com/docs и https://example.org/x и http://{host}/docs через Tor"
    )
    assert urls == [
        f"http://{host}/docs",
        "https://example.org/x",
        "https://example.com/docs",
    ]
    assert http_urls_from_prompt("Открой example.com через Tor") == ["https://example.com"]
    # The .onion-only contract of the sibling helper is untouched.
    assert onion_urls_from_prompt("Открой example.com через Tor") == []


def test_http_urls_from_prompt_drops_unsafe_file_like_and_duplicate_candidates():
    assert http_urls_from_prompt("Открой file:///secret через Tor") == []
    assert http_urls_from_prompt("javascript:alert(1) через tor") == []
    assert http_urls_from_prompt("запусти calculator.py, затем очисти temp.log") == []
    assert http_urls_from_prompt("http://short.onion/ через tor") == []
    assert http_urls_from_prompt("https://user:pw@example.com/ через tor") == []
    assert http_urls_from_prompt("http://example.com:8443/ через tor") == []
    assert http_urls_from_prompt("проверь example.com/docs и example.com/docs/ через tor") == [
        "https://example.com/docs"
    ]
    assert http_urls_from_prompt("проверь example.com/setup.exe через tor") == []


def test_tor_research_does_not_fetch_class_method_as_a_host():
    prompt = "В Tor Browser найди в документации Python параметры Path.mkdir на docs.python.org"
    assert http_urls_from_prompt(prompt) == ["https://docs.python.org"]
    assert http_urls_from_prompt("Python API https://Example.dev") == ["https://Example.dev"]


def test_tor_research_contract_is_separate_from_local_work():
    from types import SimpleNamespace

    from app.tools.orchestrator import _tor_read_only

    ctx = SimpleNamespace(tor_mode="on", computer_mode="trusted")
    assert _tor_read_only(ctx, "В Tor Browser найди в документации Python параметры Path.mkdir. Только чтение.")
    assert not _tor_read_only(ctx, "Исправь report.py и запусти тесты.")
    ctx.tor_mode = "off"
    assert not _tor_read_only(ctx, "В Tor Browser найди документацию. Только чтение.")
