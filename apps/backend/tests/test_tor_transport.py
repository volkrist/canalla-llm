import asyncio
import json
import socket

import pytest
from fakes_tor import FakeSocks5hServer, FakeTorService, closed_port, dns_tripwire

from app.tools.contracts import ToolError
from app.tools.tor.classify import OFFICIAL_AND_REACHABLE, REACHABLE_UNVERIFIED, classify_authority
from app.tools.tor.provider import (
    TorFetchArgs,
    TorFetchProvider,
    TorSearchArgs,
    TorSearchProvider,
    extract_search_hits,
)
from app.tools.tor.socks import Socks5hConnector, TorTransport
from app.tools.tor.urls import validate_tor_url
from tests.settings_factory import make_settings

ONION = "duckduckgogg42xjoc72x3sjasowoarfbgcmvfimaftt6twagswzczad.onion"
OTHER = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.onion"


class Settings:
    tor_official_mapping = [
        {
            "name": "Example Official",
            "clearnet": "https://official.example",
            "onion": f"http://{ONION}",
        }
    ]


async def _handle(reader, writer, received):
    await reader.readexactly(3)
    writer.write(b"\x05\x00")
    await writer.drain()
    header = await reader.readexactly(4)
    assert header[0] == 5 and header[3] == 3  # ATYP domain — remote DNS
    length = (await reader.readexactly(1))[0]
    name = await reader.readexactly(length)
    port = int.from_bytes(await reader.readexactly(2), "big")
    received.append((name.decode(), port, header[3]))
    writer.write(b"\x05\x00\x00\x01" + b"\x00\x00\x00\x00" + b"\x00\x00")
    await writer.drain()
    rest = await reader.read(4096)
    if rest.startswith(b"GET "):
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\nhello onion")
        await writer.drain()
    writer.close()


def test_onion_never_uses_local_dns(monkeypatch):
    onion_lookups = []
    real = socket.getaddrinfo

    def guarded(host, *args, **kwargs):
        if ".onion" in str(host).lower():
            onion_lookups.append(host)
            raise AssertionError("local DNS must not resolve .onion")
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", guarded)

    async def run():
        loop = asyncio.get_running_loop()
        original = loop.getaddrinfo

        async def loop_guarded(host, *args, **kwargs):
            if ".onion" in str(host).lower():
                onion_lookups.append(host)
                raise AssertionError("local DNS must not resolve .onion")
            return await original(host, *args, **kwargs)

        loop.getaddrinfo = loop_guarded
        received = []
        server = await asyncio.start_server(lambda r, w: _handle(r, w, received), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            page = await TorTransport(host="127.0.0.1", port=port).fetch(f"http://{ONION}/")
        assert page["text"] == "hello onion"
        assert received == [(ONION, 80, 3)]
        assert page["socks"]["atyp"] == 3
        assert page["socks"]["local_dns"] is False
        assert page["socks"]["dest_host"] == ONION
        with pytest.raises(ToolError, match="tor_not_configured"):
            await Socks5hConnector("127.0.0.1", 1).open(ONION, 80)

    asyncio.run(run())
    assert onion_lookups == []


def test_validate_onion_and_authority():
    onion = f"http://{ONION}/"
    assert asyncio.run(validate_tor_url(onion))
    assert classify_authority(onion, True, Settings()) == OFFICIAL_AND_REACHABLE
    assert classify_authority(f"http://{OTHER}", True, Settings()) == REACHABLE_UNVERIFIED


def test_tor_search_requires_configured_provider(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "tor_search_providers", [])
    with pytest.raises(ToolError, match="tor_search_not_configured"):
        asyncio.run(TorSearchProvider().execute(TorSearchArgs(query="test"), None))


def test_tor_provider_json_allows_query_placeholder():
    from app.config import Settings

    raw = '[{"name":"ahmia","url_template":"http://example.onion/search/?q={query}"}]'
    parsed = Settings.parse_json_object_list(raw)
    assert parsed[0]["url_template"].endswith("{query}")
    alt = Settings.parse_json_object_list(
        '[{"name":"ahmia","url_template":"http://example.onion/search/?q=__QUERY__"}]'
    )
    assert alt[0]["url_template"].endswith("__QUERY__")


def test_tor_providers_file_loads_when_env_list_empty(tmp_path, monkeypatch):
    from app.config import get_settings

    path = tmp_path / "providers.json"
    path.write_text(
        json.dumps(
            [
                {
                    "name": "ahmia",
                    "url_template": "http://juhanurmihxlp77nkq76byazcldy2hlmovfu2epvl5ankdibsot4csyd.onion/search/?q=__QUERY__",
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.delenv("TOR_SEARCH_PROVIDERS", raising=False)
    monkeypatch.setenv("TOR_SEARCH_PROVIDERS_FILE", str(path))
    get_settings.cache_clear()
    settings = make_settings()
    assert settings.tor_search_providers[0]["name"] == "ahmia"
    get_settings.cache_clear()


class _FakeTorTransport:
    def __init__(self):
        self.urls = []

    async def fetch(self, url, timeout=45):
        self.urls.append(url)
        return {
            "status": 200,
            "text": (
                '<a href="http://2gzyxa5ihm7nsggfxnu52rck2vv4rvmdlkiu3zzui5du4xyclen53wid.onion/">'
                "Tor Project</a>"
            ),
            "socks": {
                "atyp": 3,
                "local_dns": False,
                "dest_host": "juhanurmihxlp77nkq76byazcldy2hlmovfu2epvl5ankdibsot4csyd.onion",
                "proxy_host": "127.0.0.1",
                "proxy_port": 9050,
            },
        }


def test_tor_search_configured_template_uses_transport(monkeypatch, route_service):
    from app.config import get_settings

    transport = _FakeTorTransport()
    route_service(FakeTorService(("127.0.0.1", 9050), verified=True))
    monkeypatch.setattr(
        get_settings(),
        "tor_search_providers",
        [
            {
                "name": "ahmia",
                "url_template": "http://juhanurmihxlp77nkq76byazcldy2hlmovfu2epvl5ankdibsot4csyd.onion/search/?q=__QUERY__",
            }
        ],
    )
    result = asyncio.run(
        TorSearchProvider(transport=transport).execute(TorSearchArgs(query="Tor Project"), None)
    )
    assert transport.urls and "Tor%20Project" in transport.urls[0]
    assert "__QUERY__" not in transport.urls[0]
    assert "{query}" not in transport.urls[0]
    assert result.sources
    assert result.metadata["transport"] == "tor-socks5h"
    assert result.metadata["socks"]["atyp"] == 3
    assert result.metadata["socks"]["local_dns"] is False


def test_search_hits_follow_relative_redirects_and_onions():
    html = (
        '<a href="https://ahmia.fi/about/">About</a>'
        '<a href="/search/redirect?search_term=Tor+Project&amp;redirect_url=http://'
        '2gzyxa5ihm7nsggfxnu52rck2vv4rvmdlkiu3zzui5du4xyclen53wid.onion/">Tor Project</a>'
        "<p>also juhanurmihxlp77nkq76byazcldy2hlmovfu2epvl5ankdibsot4csyd.onion</p>"
    )
    hits = extract_search_hits("http://example.search.onion/search/?q=tor", html)
    assert hits[0][0].startswith("http://2gzyxa5ihm7nsggfxnu52rck2vv4rvmdlkiu3zzui5du4xyclen53wid.onion")
    assert any("juhanurmihxlp77nkq76byazcldy2hlmovfu2epvl5ankdibsot4csyd.onion" in url for url, _ in hits)
    assert all(".onion" in url for url, _ in hits)


def test_search_hits_skip_provider_host_nav_links():
    ahmia = "http://juhanurmihxlp77nkq76byazcldy2hlmovfu2epvl5ankdibsot4csyd.onion"
    html = (
        f'<a href="{ahmia}/">Home</a>'
        * 8
        + '<a href="/search/redirect?search_term=x&amp;redirect_url=http://'
        '2gzyxa5ihm7nsggfxnu52rck2vv4rvmdlkiu3zzui5du4xyclen53wid.onion/">Tor Project</a>'
        + "<cite>duckduckgogg42xjoc72x3sjasowoarfbgcmvfimaftt6twagswzczad.onion</cite>"
    )
    hits = extract_search_hits(ahmia + "/search/?q=x", html)
    assert hits[0][0].startswith("http://2gzyxa5ihm7nsggfxnu52rck2vv4rvmdlkiu3zzui5du4xyclen53wid.onion")
    assert not any("juhanurmihxl" in url for url, _ in hits)
    assert any("duckduckgogg" in url for url, _ in hits)


def test_hidden_search_form_fields_are_appended():
    from app.tools.tor.provider import apply_search_form_fields, extract_hidden_fields

    html = (
        '<form action="/search/" method="get">'
        '<input id="id_q" type="search" name="q">'
        '<input type="hidden" name="abc123" value="tok789">'
        "</form>"
    )
    assert extract_hidden_fields(html) == {"abc123": "tok789"}
    url = apply_search_form_fields(
        "http://juhanurmihxlp77nkq76byazcldy2hlmovfu2epvl5ankdibsot4csyd.onion/search/?q=Tor",
        html,
    )
    assert "q=Tor" in url
    assert "abc123=tok789" in url


class _TokenTransport:
    def __init__(self):
        self.urls = []

    async def fetch(self, url, timeout=45):
        self.urls.append(url)
        if "/search/" not in url:
            return {
                "status": 200,
                "text": '<input type="hidden" name="tokfld" value="live-token">',
                "socks": {
                    "atyp": 3,
                    "local_dns": False,
                    "dest_host": "juhanurmihxlp77nkq76byazcldy2hlmovfu2epvl5ankdibsot4csyd.onion",
                    "proxy_host": "127.0.0.1",
                    "proxy_port": 9050,
                },
            }
        assert "tokfld=live-token" in url
        return {
            "status": 200,
            "url": url,
            "text": (
                '<a href="http://2gzyxa5ihm7nsggfxnu52rck2vv4rvmdlkiu3zzui5du4xyclen53wid.onion/">'
                "Tor Project</a>"
            ),
            "socks": {
                "atyp": 3,
                "local_dns": False,
                "dest_host": "juhanurmihxlp77nkq76byazcldy2hlmovfu2epvl5ankdibsot4csyd.onion",
                "proxy_host": "127.0.0.1",
                "proxy_port": 9050,
            },
        }


def test_tor_search_uses_public_form_token(monkeypatch, route_service):
    from app.config import get_settings

    transport = _TokenTransport()
    route_service(FakeTorService(("127.0.0.1", 9050), verified=True))
    monkeypatch.setattr(
        get_settings(),
        "tor_search_providers",
        [
            {
                "name": "ahmia",
                "url_template": "http://juhanurmihxlp77nkq76byazcldy2hlmovfu2epvl5ankdibsot4csyd.onion/search/?q=__QUERY__",
                "form_url": "http://juhanurmihxlp77nkq76byazcldy2hlmovfu2epvl5ankdibsot4csyd.onion/",
            }
        ],
    )
    result = asyncio.run(
        TorSearchProvider(transport=transport).execute(TorSearchArgs(query="Tor Project"), None)
    )
    assert any("/search/" in url and "tokfld=live-token" in url for url in transport.urls)
    assert result.sources
    assert result.sources[0]["url"].startswith("http://2gzyxa5")
    assert result.metadata["socks"]["atyp"] == 3
    assert result.metadata["socks"]["local_dns"] is False


def test_tor_search_empty_hits_are_failed_not_unconfigured(monkeypatch, route_service):
    from app.config import get_settings

    class EmptyTransport:
        async def fetch(self, url, timeout=45):
            return {"status": 200, "text": "<html><body>no onions here</body></html>", "socks": {}}

    route_service(FakeTorService(("127.0.0.1", 9050), verified=True))
    monkeypatch.setattr(
        get_settings(),
        "tor_search_providers",
        [{"name": "ahmia", "url_template": "http://example.onion/search/?q=__QUERY__"}],
    )
    with pytest.raises(ToolError, match="tor_search_failed"):
        asyncio.run(TorSearchProvider(transport=EmptyTransport()).execute(TorSearchArgs(query="test"), None))


async def _handle_redirect(reader, writer, received):
    await reader.readexactly(3)
    writer.write(b"\x05\x00")
    await writer.drain()
    header = await reader.readexactly(4)
    assert header[0] == 5 and header[3] == 3
    length = (await reader.readexactly(1))[0]
    name = await reader.readexactly(length)
    port = int.from_bytes(await reader.readexactly(2), "big")
    received.append((name.decode(), port, header[3]))
    writer.write(b"\x05\x00\x00\x01" + b"\x00\x00\x00\x00" + b"\x00\x00")
    await writer.drain()
    rest = await reader.read(4096)
    if rest.startswith(b"GET /start"):
        location = f"http://{ONION}/final"
        writer.write(f"HTTP/1.1 302 Found\r\nLocation: {location}\r\n\r\n".encode())
        await writer.drain()
    elif rest.startswith(b"GET /final"):
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\nland")
        await writer.drain()
    writer.close()


def test_fetch_follows_http_redirect_over_socks5h(monkeypatch):
    onion_lookups = []
    real = socket.getaddrinfo

    def guarded(host, *args, **kwargs):
        if ".onion" in str(host).lower():
            onion_lookups.append(host)
            raise AssertionError("local DNS must not resolve .onion")
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", guarded)

    async def run():
        loop = asyncio.get_running_loop()
        original = loop.getaddrinfo

        async def loop_guarded(host, *args, **kwargs):
            if ".onion" in str(host).lower():
                onion_lookups.append(host)
                raise AssertionError("local DNS must not resolve .onion")
            return await original(host, *args, **kwargs)

        loop.getaddrinfo = loop_guarded
        received = []
        server = await asyncio.start_server(lambda r, w: _handle_redirect(r, w, received), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            page = await TorTransport(host="127.0.0.1", port=port).fetch(f"http://{ONION}/start")
        assert page["text"] == "land"
        assert page["url"].endswith("/final")
        assert page.get("redirected_from", "").endswith("/start")
        assert received[0][2] == 3
        assert all(item[0] == ONION for item in received)

    asyncio.run(run())
    assert onion_lookups == []


# ------------------------------------------------------------------- clearnet over SOCKS5h


def test_clearnet_host_is_fetched_over_socks5h_without_local_dns(monkeypatch):
    """A clearnet destination travels as a hostname to the proxy: ATYP 3, no local resolution."""
    attempts, install_loop_guard = dns_tripwire(monkeypatch)

    async def run():
        await install_loop_guard()
        with FakeSocks5hServer() as server:
            page = await TorTransport(host="127.0.0.1", port=server.port).fetch("http://example.com/")
            requests = list(server.requests)
            proxy_port = server.port
        assert requests == [("example.com", 80, 3)]
        assert page["text"].startswith("<html>")
        assert page["socks"]["atyp"] == 3
        assert page["socks"]["local_dns"] is False
        assert page["socks"]["dest_host"] == "example.com"
        assert page["socks"]["proxy_port"] == proxy_port

    asyncio.run(run())
    assert attempts == []


def test_https_clearnet_destination_is_a_name_and_fails_closed(monkeypatch):
    """Even an https clearnet destination is only a name on the wire — and a route that cannot serve
    it fails with the typed code instead of falling back to the direct network."""
    attempts, install_loop_guard = dns_tripwire(monkeypatch)

    async def run():
        await install_loop_guard()
        with FakeSocks5hServer() as server:
            with pytest.raises(ToolError, match="tor_unavailable"):
                await TorTransport(host="127.0.0.1", port=server.port).fetch("https://example.com/")
            requests = list(server.requests)
        # A reset is retried (bounded), so more than one CONNECT is expected; every attempt must
        # still carry the name to the proxy and none may fall back to the direct network.
        assert requests
        assert all(request == ("example.com", 443, 3) for request in requests)

    asyncio.run(run())
    assert attempts == []


def test_closed_tor_listener_fails_the_fetch_with_a_typed_code(monkeypatch, route_service):
    """No SOCKS listener: one bounded recovery, then the typed code — never a clearnet fetch."""
    attempts, install_loop_guard = dns_tripwire(monkeypatch)
    service = route_service(FakeTorService(("127.0.0.1", closed_port()), verified=False))

    async def run():
        await install_loop_guard()
        with pytest.raises(ToolError) as failure:
            await TorFetchProvider().execute(TorFetchArgs(urls=["https://example.com/"]), None)
        return failure.value.code

    assert asyncio.run(run()) == "tor_unavailable"
    assert service.recovery_calls == 1
    # One attempt, inside a bounded budget: a recovery may not hang the action either.
    assert 0 < service.deadlines[0] <= 60
    # Nothing was reached, so nothing claims a proof either.
    assert service.snapshot_calls == 0
    assert attempts == []


@pytest.mark.parametrize("status", [404, 503])
def test_tor_fetch_http_error_is_not_a_reachable_document(route_service, status):
    body = '<title>Wrong page</title><script>ignored()</script><a href="/other">untrusted</a>'
    with FakeSocks5hServer(status=status, body=body) as server:
        service = route_service(FakeTorService(server.endpoint, verified=True))
        result = asyncio.run(TorFetchProvider().execute(TorFetchArgs(urls=["http://example.com/"]), None))
    source = result.sources[0]
    assert source["status"] == status
    assert source["reachable"] is False
    assert source["authority"] not in (REACHABLE_UNVERIFIED, OFFICIAL_AND_REACHABLE)
    assert source["excerpt"] == f"HTTP {status}"
    assert not source["links"] and not source["needs_browser"]
    assert service.recovery_calls == 0


def test_tor_fetch_visible_html_preserves_links_and_plain_code(route_service):
    html = (
        "<html><head><title>Manual</title><style>"
        + "body{color:red}" * 600
        + '</style></head><body><p>A &amp; B</p><a href="/more">More</a></body></html>'
    )
    code = "if left < value and value > right:\n    print('&amp;')"

    def responder(host, port, request):
        mime, text = ("text/plain", code) if request.startswith(b"GET /code ") else ("text/html", html)
        body = text.encode()
        return (
            f"HTTP/1.1 200 OK\r\nContent-Type: {mime}; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\n\r\n".encode()
            + body
        )

    with FakeSocks5hServer(responder=responder) as server:
        route_service(FakeTorService(server.endpoint, verified=True))
        args = TorFetchArgs(urls=["http://example.com/", "http://example.com/code"])
        document, plain = asyncio.run(TorFetchProvider().execute(args, None)).sources
    assert document["title"] == "Manual"
    assert document["excerpt"] == "Manual A & B More"
    assert document["links"][0]["url"] == "http://example.com/more"
    assert plain["excerpt"] == code


def test_partial_tor_failure_keeps_the_unreachable_source(route_service):
    """One URL refused, one served: the action returns what it has (with the wording the executor
    reads ``reachable`` from) instead of failing as a whole."""
    with FakeSocks5hServer(refuse=["refused.example"]) as server:
        service = route_service(FakeTorService(server.endpoint, verified=True))
        result = asyncio.run(
            TorFetchProvider().execute(
                TorFetchArgs(urls=["http://refused.example/", "http://example.com/"]), None
            )
        )
        requests = list(server.requests)

    assert requests == [("refused.example", 80, 3), ("example.com", 80, 3)]
    assert [source["url"] for source in result.sources] == [
        "http://refused.example/",
        "http://example.com/",
    ]
    assert "not reachable" in result.sources[0]["excerpt"].lower()
    assert result.sources[1]["reachable"] is True
    assert result.errors == ["tor_unavailable"]
    assert result.metadata["transport"] == "tor-socks5h"
    assert result.metadata["verified_chain"] is True
    # The route was asked to recover once for the refused URL, and the action carried on.
    assert service.recovery_calls == 1


def test_result_redirects_are_extracted_only_from_the_provider_host():
    """OnionLand hides each result behind /r?s=..., so it is resolved, never guessed."""
    from app.tools.tor.provider import extract_result_redirects

    base = "http://3bbad7fauom4d6sgppalyqddsqbf5u5p56b5k5uk2zxsy3d6ey2jobad.onion/search?q=tor"
    markup = (
        '<a href="/">Home</a>'
        '<a href="/search?q=other">Other search</a>'
        '<a href="/r?s=token-1">Tor Project Forum</a>'
        '<a href="http://elsewhere.onion/r?s=x">External redirector</a>'
        '<a href="/r?s=token-2">Tor Project: Jobs</a>'
    )
    rows = extract_result_redirects(base, markup, limit=5)
    assert [label for _url, label in rows] == ["Tor Project Forum", "Tor Project: Jobs"]
    assert all(url.startswith(base.split("?")[0].rsplit("/", 1)[0] + "/r?s=") for url, _ in rows)


def test_a_transient_tor_reset_is_retried(monkeypatch):
    """A cold circuit can reset CONNECT/TLS once; that must not fail the tool."""

    class Flaky:
        def __init__(self):
            self.calls = 0
            self.last_handshake = None

        async def open(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise ToolError("tor_unavailable") from ConnectionResetError()
            return "reader", "writer"

    connector = Flaky()
    transport = TorTransport(connector=connector)
    monkeypatch.setattr(transport, "OPEN_BACKOFF_SECONDS", 0)
    reader, writer = asyncio.run(
        transport._open("example.com", 443, tls=True, server_hostname="example.com", timeout=5)
    )
    assert (reader, writer) == ("reader", "writer")
    assert connector.calls == 2


def test_a_non_transient_refusal_is_never_retried(monkeypatch):
    class Unsafe:
        def __init__(self):
            self.calls = 0
            self.last_handshake = None

        async def open(self, *args, **kwargs):
            self.calls += 1
            raise ToolError("unsafe_url")

    connector = Unsafe()
    transport = TorTransport(connector=connector)
    monkeypatch.setattr(transport, "OPEN_BACKOFF_SECONDS", 0)
    with pytest.raises(ToolError) as error:
        asyncio.run(transport._open("127.0.0.1", 80, tls=False, server_hostname=None, timeout=5))
    assert error.value.code == "unsafe_url"
    assert connector.calls == 1


def test_the_retry_is_bounded(monkeypatch):
    class Dead:
        def __init__(self):
            self.calls = 0
            self.last_handshake = None

        async def open(self, *args, **kwargs):
            self.calls += 1
            raise ToolError("tor_unavailable") from ConnectionResetError()

    connector = Dead()
    transport = TorTransport(connector=connector)
    monkeypatch.setattr(transport, "OPEN_BACKOFF_SECONDS", 0)
    with pytest.raises(ToolError) as error:
        asyncio.run(transport._open("example.com", 443, tls=True, server_hostname="example.com", timeout=5))
    assert error.value.code == "tor_unavailable"
    assert connector.calls == transport.OPEN_RETRIES + 1


def test_a_socks_protocol_refusal_is_not_retried(monkeypatch):
    """A deterministic refusal has no transport cause; retrying it only wastes the budget."""

    class Refused:
        def __init__(self):
            self.calls = 0
            self.last_handshake = None

        async def open(self, *args, **kwargs):
            self.calls += 1
            raise ToolError("tor_unavailable")

    connector = Refused()
    transport = TorTransport(connector=connector)
    monkeypatch.setattr(transport, "OPEN_BACKOFF_SECONDS", 0)
    with pytest.raises(ToolError):
        asyncio.run(transport._open("example.com", 443, tls=True, server_hostname="example.com", timeout=5))
    assert connector.calls == 1


def test_the_tor_tls_context_uses_the_bundled_ca_bundle():
    """An arbitrary HTTPS page must not depend on the host's root store."""
    import ssl

    from app.tools.tor.socks import _ssl_context

    context = _ssl_context()
    assert context.cert_store_stats()["x509_ca"] > 0
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
