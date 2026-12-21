"""A small, honest web client for research: bounded, robots-aware, SSRF-safe.

Only `http`/`https`, only public addresses (loopback is opt-in for tests), a byte cap, a timeout,
and `robots.txt` is honoured per host and cached for the process. Nothing here executes page
content; the caller turns bytes into text.
"""

from __future__ import annotations

import ipaddress
import socket
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

USER_AGENT = "CanallaResearch/1.2.7 (+https://github.com/volkrist/canalla-llm)"
MAX_BYTES = 2_000_000
TIMEOUT = 20.0


def _ssl_context() -> ssl.SSLContext | None:
    """The CA bundle the product ships with, not whatever the host happens to have.

    A packaged backend cannot rely on a machine's root store: on a clean Windows host the default
    context failed every HTTPS fetch with `unable to get local issuer certificate`, so research
    was dead in the installed product while every offline test passed. `certifi` is a pinned
    dependency and is bundled, so its file is the deterministic answer; if it is missing the
    default context is used rather than disabling verification.
    """
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # pragma: no cover - certifi is a pinned dependency
        return None


SSL_CONTEXT = _ssl_context()


class FetchError(Exception):
    pass


@dataclass
class _Robots:
    disallow: list[str] = field(default_factory=list)
    allow: list[str] = field(default_factory=list)

    def permitted(self, path: str) -> bool:
        longest_allow = max((len(p) for p in self.allow if path.startswith(p)), default=-1)
        longest_disallow = max((len(p) for p in self.disallow if path.startswith(p)), default=-1)
        return longest_allow >= longest_disallow


_ROBOTS_CACHE: dict[str, _Robots] = {}


def _public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as error:
        raise FetchError("dns_failed") from error
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved:
            return False
    return True


def _robots_for(origin: str, timeout: float) -> _Robots:
    if origin in _ROBOTS_CACHE:
        return _ROBOTS_CACHE[origin]
    robots = _Robots()
    try:
        request = urllib.request.Request(f"{origin}/robots.txt", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=timeout, context=SSL_CONTEXT) as response:
            if response.status == 200:
                current = None
                for raw in response.read(200_000).decode("utf-8", "replace").splitlines():
                    line = raw.split("#", 1)[0].strip()
                    if not line or ":" not in line:
                        continue
                    key, value = line.split(":", 1)
                    key, value = key.strip().lower(), value.strip()
                    if key == "user-agent":
                        current = value
                    elif current in {"*", "canallaresearch", "canalla"} and key == "disallow" and value:
                        robots.disallow.append(value)
                    elif current in {"*", "canallaresearch", "canalla"} and key == "allow" and value:
                        robots.allow.append(value)
    except (urllib.error.URLError, OSError):
        pass
    _ROBOTS_CACHE[origin] = robots
    return robots


@dataclass
class Page:
    url: str
    status: int
    content_type: str
    text: str
    bytes: int


def _api_view(url: str) -> str | None:
    """A machine-readable view of a page whose HTML is only a JavaScript shell.

    NVD's CVE page and GitHub's advisory page are real, official sources, but their HTML contains
    no advisory text until client-side JavaScript runs. The same organisations publish the exact
    record as JSON. Reading that JSON is still reading the primary source — and it is the only
    honest way to give the model the content without a browser.
    """
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    path = parts.path or ""
    if host == "nvd.nist.gov" and "/vuln/detail/" in path:
        identifier = path.rstrip("/").rsplit("/", 1)[-1].upper()
        if identifier.startswith("CVE-"):
            return f"https://services.nvd.nist.gov/rest/json/cves/2.0?cveId={identifier}"
    if host == "github.com" and "/advisories/" in path:
        identifier = path.rstrip("/").rsplit("/", 1)[-1]
        if identifier.startswith("GHSA-"):
            return f"https://api.github.com/advisories/{identifier}"
    return None


def fetch_page(
    url: str,
    *,
    timeout: float = TIMEOUT,
    max_bytes: int = MAX_BYTES,
    allow_local: bool = False,
) -> Page:
    parts = urlsplit(url or "")
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise FetchError("unsupported_scheme")
    if not allow_local and not _public_host(parts.hostname):
        raise FetchError("private_address")
    api_view = _api_view(url)
    target = api_view or url
    target_parts = urlsplit(target)
    origin = f"{target_parts.scheme}://{target_parts.netloc}"
    if not allow_local and not _robots_for(origin, timeout).permitted(target_parts.path or "/"):
        raise FetchError("robots_disallow")
    request = urllib.request.Request(
        target,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json" if api_view else "text/*",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=SSL_CONTEXT) as response:
            content_type = response.headers.get("Content-Type", "")
            if "text" not in content_type and "html" not in content_type and "json" not in content_type:
                raise FetchError("unsupported_content")
            payload = response.read(max_bytes + 1)
            if len(payload) > max_bytes:
                payload = payload[:max_bytes]
            charset = response.headers.get_content_charset() or "utf-8"
            return Page(
                url=url if api_view else response.geturl(),
                status=response.status,
                content_type=content_type,
                text=payload.decode(charset, "replace"),
                bytes=len(payload),
            )
    except urllib.error.HTTPError as error:
        if api_view and error.code == 429:
            raise FetchError("rate_limited") from error
        raise FetchError(f"http_{error.code}") from error
    except (urllib.error.URLError, OSError) as error:
        raise FetchError(type(error).__name__) from error


def resolve(base: str, link: str) -> str | None:
    if not link:
        return None
    if link.startswith(("http://", "https://")):
        return link
    if link.startswith(("#", "mailto:", "javascript:")):
        return None
    joined = urljoin(base, link)
    return joined if joined.startswith(("http://", "https://")) else None
