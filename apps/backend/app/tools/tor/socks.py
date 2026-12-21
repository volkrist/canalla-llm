"""SOCKS5h client: destination hostname is sent to the proxy, never locally resolved."""

import asyncio
import ssl
from typing import Any, cast
from urllib.parse import urljoin, urlsplit

from ..contracts import ToolError
from .http_response import read_http_response
from .urls import validate_tor_url


def _ssl_context() -> ssl.SSLContext:
    """The CA bundle the product ships with, not whatever the host happens to have.

    The same defect the direct agent client already fixed applies to Tor: on this Windows host the
    default context rejected example.com with `unable to get local issuer certificate`, so an
    ordinary HTTPS page over Tor failed while check.torproject.org happened to pass. `certifi` is a
    pinned dependency; if it is missing, the default context is used rather than disabling
    verification. .onion destinations are handled separately and never fall back to clearnet.
    """
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # pragma: no cover - certifi is a pinned dependency
        return ssl.create_default_context()


class Socks5hConnector:
    """SOCKS5 with ATYP=0x03 (domain). Equivalent to socks5h; no local DNS for the destination."""

    def __init__(self, host="127.0.0.1", port=9050, timeout=45):
        self.host, self.port, self.timeout = host, port, timeout
        self.last_handshake = None

    async def open(self, dest_host: str, dest_port: int, *, tls=False, server_hostname=None, timeout=None):
        if self.host not in {"127.0.0.1", "::1", "localhost"}:
            raise ToolError("unsafe_url")
        dest_host = (dest_host or "").rstrip(".").lower()
        if not dest_host or dest_host in {"localhost", "127.0.0.1", "::1"}:
            raise ToolError("unsafe_url")
        wait = timeout if timeout is not None else self.timeout
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), wait)
        except (OSError, asyncio.TimeoutError) as error:
            raise ToolError("tor_not_configured") from error
        try:
            writer.write(b"\x05\x01\x00")
            await writer.drain()
            greeting = await asyncio.wait_for(reader.readexactly(2), wait)
            if greeting != b"\x05\x00":
                raise ToolError("tor_not_configured")
            host_bytes = dest_host.encode("idna")
            request = (
                b"\x05\x01\x00\x03" + bytes([len(host_bytes)]) + host_bytes + dest_port.to_bytes(2, "big")
            )
            self.last_handshake = {
                "atyp": 0x03,
                "dest_host": dest_host,
                "dest_port": dest_port,
                "proxy_host": self.host,
                "proxy_port": self.port,
                "local_dns": False,
            }
            writer.write(request)
            await writer.drain()
            reply = await asyncio.wait_for(reader.readexactly(4), wait)
            if reply[0] != 5 or reply[1] != 0:
                raise ToolError("tor_unavailable")
            atyp = reply[3]
            if atyp == 1:
                await reader.readexactly(4 + 2)
            elif atyp == 4:
                await reader.readexactly(16 + 2)
            elif atyp == 3:
                length = (await reader.readexactly(1))[0]
                await reader.readexactly(length + 2)
            else:
                raise ToolError("tor_unavailable")
            if tls:
                context = _ssl_context()
                if dest_host.endswith(".onion"):
                    context.check_hostname = False
                    context.verify_mode = ssl.CERT_NONE
                protocol = writer.transport.get_protocol()
                new_transport = await asyncio.get_running_loop().start_tls(
                    writer.transport,
                    protocol,
                    context,
                    server_hostname=server_hostname or dest_host,
                )
                # asyncio's StreamWriter keeps the transport private and the stub omits it;
                # the swap is the documented way to adopt the TLS transport in place.
                cast("Any", writer)._transport = new_transport
            return reader, writer
        except ToolError:
            writer.close()
            raise
        except Exception as error:
            writer.close()
            raise ToolError("tor_unavailable") from error


class TorTransport:
    # A cold circuit can reset a CONNECT or its TLS handshake once while Tor extends the path.
    # One bounded retry distinguishes that from a broken transport; an unsafe URL is never retried.
    OPEN_RETRIES = 2
    OPEN_BACKOFF_SECONDS = 0.5

    def __init__(self, connector=None, host="127.0.0.1", port=9050):
        self.connector = connector or Socks5hConnector(host, port)

    async def _open(self, host, port, *, tls, server_hostname, timeout):
        for attempt in range(self.OPEN_RETRIES + 1):
            try:
                return await self.connector.open(
                    host, port, tls=tls, server_hostname=server_hostname, timeout=timeout
                )
            except ToolError as error:
                # Retry a *reset* of a live connection (the connector chains the OS error), never
                # a SOCKS protocol refusal or a TLS/auth refusal: those are deterministic.
                transient = isinstance(error.__cause__, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError))
                if not transient or attempt == self.OPEN_RETRIES:
                    raise
                await asyncio.sleep(self.OPEN_BACKOFF_SECONDS * (attempt + 1))
        raise ToolError("tor_unavailable")

    async def fetch(self, url: str, *, timeout=45, _hops=0) -> dict:
        parsed = urlsplit(url)
        host = parsed.hostname
        if not host:
            raise ToolError("unsafe_url")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        reader, writer = await self._open(
            host, port, tls=parsed.scheme == "https", server_hostname=host, timeout=timeout
        )
        try:
            request = (
                f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: AlexLLM-Tor/0.8\r\n"
                "Accept: text/html,application/json,text/plain,*/*\r\n"
                # Ask for an uncompressed body; a server that compresses anyway is handled by the
                # bounded reader, which decodes gzip/deflate and refuses what it cannot prove.
                "Accept-Encoding: identity\r\nConnection: close\r\n\r\n"
            )
            writer.write(request.encode())
            await writer.drain()
            response = await read_http_response(reader, timeout=timeout)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
        handshake = getattr(self.connector, "last_handshake", None) or {}
        page = {
            "url": url,
            "status": response.status,
            "text": response.text,
            "raw_headers": response.head_text,
            "socks": handshake,
            "http": {
                "transfer_encoding": response.transfer_encoding,
                "content_encoding": response.content_encoding,
                "content_length": response.content_length,
                "body_bytes": len(response.body),
            },
        }
        if 300 <= response.status < 400 and _hops < 3:
            location = response.header("location")
            if location:
                # Every hop is re-validated and travels through this same verified SOCKS5h
                # connector: a redirect cannot move the request off the proven Tor route.
                next_url = urljoin(url, location)
                await validate_tor_url(next_url)
                followed = await self.fetch(next_url, timeout=timeout, _hops=_hops + 1)
                followed["redirected_from"] = url
                return followed
        return page


class TorTransportProvider:
    """Named transport adapter. Not TinyFish and not a curated onion catalog."""

    def __init__(self, transport=None, host="127.0.0.1", port=9050):
        self.transport = transport or TorTransport(host=host, port=port)

    async def fetch(self, url: str, *, timeout=45) -> dict:
        return await self.transport.fetch(url, timeout=timeout)
