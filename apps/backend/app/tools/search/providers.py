"""Free, official search APIs, one adapter each.

The paid provider is an optimisation, not a requirement: research has to work on an installation
that has no search key at all. Every adapter here speaks a public API that documents a free tier
with no key — Wikipedia's MediaWiki API, arXiv's Atom API, the Stack Exchange API and the GitHub
REST API — returns the same `Hit` shape, and never invents a row.

Each adapter is deliberately small. A provider that cannot answer raises `AdapterError` with a
short typed code, so the chain can say *which* provider was unavailable instead of pretending the
query had no results.
"""

from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote
from xml.etree import ElementTree

import httpx

from ...agent.webclient import USER_AGENT

MAX_BODY = 1_000_000
VERSION_HINT = re.compile(r"\b(\d+\.\d+(?:\.\d+)?)\b")
TAG = re.compile(r"<[^>]+>")
SPACE = re.compile(r"\s+")
CYRILLIC = re.compile(r"[А-Яа-яЁё]")


class AdapterError(Exception):
    """A typed provider failure. `code` is short and non-secret."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Hit:
    url: str
    title: str
    excerpt: str = ""
    publisher: str = ""
    published_at: str | None = None
    position: int | None = None
    provider: str = ""
    publication_time: str | None = None


def plain(markup: str, limit: int = 1500) -> str:
    text = TAG.sub(" ", markup or "")
    text = html.unescape(text)
    return SPACE.sub(" ", text).strip()[:limit]


def query_language(query: str, language: str | None) -> str:
    """The Wikipedia subdomain to ask.

    An explicit `language` wins. Otherwise Cyrillic asks the Russian edition and everything else
    asks English — a wrong guess returns nothing, which the chain reports honestly rather than
    silently substituting a different question.
    """
    if language:
        return language.split("-", 1)[0].lower()
    return "ru" if CYRILLIC.search(query or "") else "en"


class SearchAdapter:
    name = "adapter"
    kinds: frozenset[str] = frozenset({"web"})
    timeout = 8.0

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self.transport = transport

    def available(self) -> bool:
        return True

    def prepare_query(self, query: str, sites: list[str] | None = None) -> str:
        """A provider-specific form of the same question.

        A `site:` restriction is a real operator on a general web index, but it is noise in an
        API that indexes repositories. Each adapter says how it wants the filter expressed instead
        of the chain silently searching the literal text.
        """
        return query

    async def search(self, query: str, *, top: int, language: str | None = None) -> list[Hit]:
        raise NotImplementedError

    async def _get(self, url: str, params: dict, headers: dict | None = None):
        request_headers = {"User-Agent": USER_AGENT, "Accept": "application/json, application/atom+xml"}
        request_headers.update(headers or {})
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout, connect=5),
                follow_redirects=False,
                transport=self.transport,
                headers=request_headers,
            ) as client:
                response = await client.get(url, params=params)
        except httpx.TimeoutException:
            raise AdapterError("timeout") from None
        except httpx.HTTPError:
            raise AdapterError("unavailable") from None
        if response.status_code == 429:
            raise AdapterError("rate_limited")
        if response.status_code in {401, 403}:
            raise AdapterError("forbidden")
        if response.status_code != 200:
            raise AdapterError(f"http_{response.status_code}")
        if len(response.content) > MAX_BODY:
            raise AdapterError("too_large")
        return response


class WikipediaAdapter(SearchAdapter):
    name = "wikipedia"
    kinds = frozenset({"web", "research_paper", "news"})

    async def search(self, query: str, *, top: int, language: str | None = None) -> list[Hit]:
        lang = query_language(query, language)
        response = await self._get(
            f"https://{lang}.wikipedia.org/w/api.php",
            {
                "action": "query",
                "list": "search",
                "srsearch": query,
                "srlimit": str(top),
                "srprop": "snippet|timestamp|wordcount",
                "format": "json",
                "formatversion": "2",
                "utf8": "1",
            },
        )
        try:
            payload = response.json()
        except ValueError:
            raise AdapterError("malformed") from None
        rows = ((payload.get("query") or {}).get("search") or []) if isinstance(payload, dict) else []
        hits: list[Hit] = []
        for index, row in enumerate(rows[:top]):
            if not isinstance(row, dict):
                continue
            title = str(row.get("title") or "").strip()
            if not title:
                continue
            hits.append(
                Hit(
                    url=f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'), safe='')}",
                    title=title,
                    excerpt=plain(str(row.get("snippet") or "")),
                    publisher="wikipedia.org",
                    # Wikipedia timestamps describe edits, not original publication.
                    position=index + 1,
                    provider=self.name,
                )
            )
        return hits


class ArxivAdapter(SearchAdapter):
    """arXiv asks for one request every three seconds; the cool-down is process-wide."""

    name = "arxiv"
    kinds = frozenset({"research_paper"})
    timeout = 12.0
    _next_call = 0.0

    async def search(
        self, query: str, *, top: int, language: str | None = None,
        period: tuple[datetime | None, datetime] | None = None,
    ) -> list[Hit]:
        now = time.monotonic()
        wait = ArxivAdapter._next_call - now
        if wait > 0:
            import asyncio

            await asyncio.sleep(min(wait, 3.0))
        ArxivAdapter._next_call = time.monotonic() + 3.0
        params = {
            "search_query": f"all:{query}",
            "start": "0",
            "max_results": str(max(1, min(top, 20))),
            "sortBy": "relevance",
        }
        if period:
            start, end = period
            lower = start or datetime(1991, 1, 1, tzinfo=timezone.utc)
            dates = f"submittedDate:[{lower:%Y%m%d%H%M} TO {end:%Y%m%d%H%M}]"
            params.update(search_query=f"(all:{query}) AND {dates}", sortBy="submittedDate", sortOrder="descending")
        headers = {"Accept": "application/atom+xml"}
        # A single bounded retry on a timeout. The public arXiv API answers in well under a second
        # when it is healthy and occasionally stalls for the whole budget; a research task that
        # gave up on the first stall returned Wikipedia instead of papers twice in a row here.
        # Only a timeout is retried: a 429, a 403 or a malformed body is a real answer.
        last: AdapterError | None = None
        response = None
        for attempt in range(2):
            try:
                response = await self._get(
                    "https://export.arxiv.org/api/query", params, headers=headers
                )
                break
            except AdapterError as error:
                last = error
                if error.code != "timeout" or attempt:
                    raise
        if response is None:
            raise last or AdapterError("unavailable")
        try:
            root = ElementTree.fromstring(response.content)
        except ElementTree.ParseError:
            raise AdapterError("malformed") from None
        namespace = {"atom": "http://www.w3.org/2005/Atom"}
        hits: list[Hit] = []
        for index, entry in enumerate(root.findall("atom:entry", namespace)[:top]):
            identifier = (entry.findtext("atom:id", "", namespace) or "").strip()
            title = SPACE.sub(" ", (entry.findtext("atom:title", "", namespace) or "")).strip()
            if not identifier or not title:
                continue
            hits.append(
                Hit(
                    url=identifier.replace("http://", "https://", 1),
                    title=title[:300],
                    excerpt=SPACE.sub(" ", (entry.findtext("atom:summary", "", namespace) or ""))[:1500],
                    publisher="arxiv.org",
                    published_at=(entry.findtext("atom:published", "", namespace) or "")[:10] or None,
                    publication_time=entry.findtext("atom:published", "", namespace) or None,
                    position=index + 1,
                    provider=self.name,
                )
            )
        return hits


class StackExchangeAdapter(SearchAdapter):
    name = "stackexchange"
    kinds = frozenset({"web"})

    async def search(
        self, query: str, *, top: int, language: str | None = None,
        period: tuple[datetime | None, datetime] | None = None,
    ) -> list[Hit]:
        dates = {}
        if period:
            start, end = period
            dates["todate"] = str(int(end.timestamp()))
            if start:
                dates["fromdate"] = str(int(start.timestamp()))
        response = await self._get(
            "https://api.stackexchange.com/2.3/search/advanced",
            {
                "order": "desc",
                "sort": "creation" if period else "relevance",
                **dates,
                "q": query,
                "site": "stackoverflow",
                "pagesize": str(max(1, min(top, 10))),
                "filter": "default",
            },
        )
        try:
            payload = response.json()
        except ValueError:
            raise AdapterError("malformed") from None
        rows = (payload.get("items") or []) if isinstance(payload, dict) else []
        hits: list[Hit] = []
        for index, row in enumerate(rows[:top]):
            if not isinstance(row, dict):
                continue
            url = str(row.get("link") or "")
            title = plain(str(row.get("title") or ""), 300)
            if not url or not title:
                continue
            tags = ",".join(str(tag) for tag in (row.get("tags") or [])[:5])
            created = row.get("creation_date")
            published = None
            if isinstance(created, (int, float)):
                published = datetime.fromtimestamp(created, tz=timezone.utc).isoformat()
            hits.append(
                Hit(
                    url=url,
                    title=title,
                    excerpt=f"score={row.get('score')}; answered={bool(row.get('is_answered'))}; tags={tags}",
                    publisher="stackoverflow.com",
                    published_at=published,
                    position=index + 1,
                    provider=self.name,
                )
            )
        return hits


class BingRssAdapter(SearchAdapter):
    """General web results from Bing's public RSS answer.

    No key and no scraping of the interactive page: the documented `format=rss` response is a
    plain RSS document. A 403/429 is reported as a typed provider failure and never retried in a
    loop, so a blocked or rate-limited deployment degrades honestly to the official APIs.
    """

    name = "bing"
    kinds = frozenset({"web", "news"})
    timeout = 10.0

    def prepare_query(self, query: str, sites: list[str] | None = None) -> str:
        if sites:
            return query + " " + " ".join(f"site:{site}" for site in sites)
        return query

    async def search(self, query: str, *, top: int, language: str | None = None) -> list[Hit]:
        params = {"q": query, "format": "rss", "count": str(max(1, min(top, 20)))}
        if language:
            params["setlang"] = language.split("-", 1)[0]
        response = await self._get(
            "https://www.bing.com/search", params, headers={"Accept": "application/rss+xml"}
        )
        try:
            root = ElementTree.fromstring(response.content)
        except ElementTree.ParseError:
            raise AdapterError("malformed") from None
        hits: list[Hit] = []
        for index, item in enumerate(root.findall(".//item")[:top]):
            link = (item.findtext("link") or "").strip()
            title = plain(item.findtext("title") or "", 300)
            if not link.startswith("http") or not title:
                continue
            published = None
            raw_date = (item.findtext("pubDate") or "").strip()
            if raw_date:
                try:
                    published = parsedate_to_datetime(raw_date).isoformat()
                except (TypeError, ValueError):
                    published = None
            hits.append(
                Hit(
                    url=link,
                    title=title,
                    excerpt=plain(item.findtext("description") or ""),
                    publisher=(urlsplit_host(link) or "bing.com"),
                    published_at=published,
                    position=index + 1,
                    provider=self.name,
                )
            )
        return hits


def _version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", value)[:4])


def _in_range(version: str, match: dict) -> bool:
    current = _version_tuple(version)
    if not current:
        return False
    start = _version_tuple(str(match.get("versionStartIncluding") or ""))
    start_ex = _version_tuple(str(match.get("versionStartExcluding") or ""))
    end = _version_tuple(str(match.get("versionEndIncluding") or ""))
    end_ex = _version_tuple(str(match.get("versionEndExcluding") or ""))
    if start and current < start:
        return False
    if start_ex and current <= start_ex:
        return False
    if end and current > end:
        return False
    if end_ex and current >= end_ex:
        return False
    return bool(start or start_ex or end or end_ex)


def _cve_affected(row: dict, version: str) -> bool:
    """Does this record's own configuration cover the installed version?

    One old CVE is not an answer to "is 2.2.1 affected". The record has to say so itself, either
    by naming the version or by a CPE range that contains it.
    """
    cve = (row.get("cve") or {}) if isinstance(row, dict) else {}
    if not version:
        return False
    for item in cve.get("descriptions") or []:
        if isinstance(item, dict) and version in str(item.get("value") or ""):
            return True
        if isinstance(item, dict) and re.search(
            rf"(?:before|prior to|through|up to|<=|<)\s*v?{re.escape(version)}",
            str(item.get("value") or ""),
            re.IGNORECASE,
        ):
            return True
    for configuration in cve.get("configurations") or []:
        if not isinstance(configuration, dict):
            continue
        for node in configuration.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            for match in node.get("cpeMatch") or []:
                if not isinstance(match, dict) or match.get("vulnerable") is False:
                    continue
                if _in_range(version, match):
                    return True
    return False


def _invert_date(value: str) -> int:
    """Newest published first inside each applicability bucket."""
    digits = re.sub(r"\D", "", value)[:14]
    try:
        return -int(digits.ljust(14, "0"))
    except ValueError:
        return 0


class NvdAdapter(SearchAdapter):
    """Official CVE records for the security-advisory scenario.

    NVD's 2.0 API is keyless (rate-limited without an API key). A rate limit is a typed answer,
    not an empty result: the chain reports `nvd:rate_limited` and the caller can retry later.
    """

    name = "nvd"
    kinds = frozenset({"web", "news"})
    timeout = 15.0

    def prepare_query(self, query: str, sites: list[str] | None = None) -> str:
        # Keep the version: `search` uses it to separate advisories that actually affect the
        # installed release from the historical ones the index returns first.
        cleaned = re.sub(
            r"(?i)\b(latest|release notes?|changelog|vulnerability|advisory|advisories|cve)\b",
            " ",
            query or "",
        )
        return re.sub(r"\s+", " ", cleaned).strip() or query

    async def search(self, query: str, *, top: int, language: str | None = None) -> list[Hit]:
        wanted = VERSION_HINT.search(query or "")
        installed = wanted.group(1) if wanted else ""
        keyword = re.sub(r"\s+", " ", VERSION_HINT.sub(" ", query or "")).strip() or query
        response = await self._get(
            "https://services.nvd.nist.gov/rest/json/cves/2.0",
            {
                "keywordSearch": keyword,
                # One page is not an exhaustive list; ask for enough records to find the ones
                # that apply to the installed version instead of the oldest historical entries.
                "resultsPerPage": "100",
                "noRejected": "",
            },
        )
        try:
            payload = response.json()
        except ValueError:
            raise AdapterError("malformed") from None
        rows = (payload.get("vulnerabilities") or []) if isinstance(payload, dict) else []
        # Applicable first, then the most recent; never the accidental oldest record.
        rows = sorted(
            rows,
            key=lambda row: (
                0 if _cve_affected(row, installed) else 1,
                _invert_date(str(((row.get("cve") or {}).get("published") or ""))),
            ),
        )
        hits: list[Hit] = []
        for index, row in enumerate(rows[:top]):
            cve = (row.get("cve") or {}) if isinstance(row, dict) else {}
            identifier = str(cve.get("id") or "")
            if not identifier:
                continue
            descriptions = cve.get("descriptions") or []
            summary = next(
                (
                    str(item.get("value") or "")
                    for item in descriptions
                    if isinstance(item, dict) and item.get("lang") == "en"
                ),
                "",
            )
            metrics = cve.get("metrics") or {}
            severity = ""
            for key in ("cvssMetricV31", "cvssMetricV30", "cvssMetricV2"):
                entries = metrics.get(key) or []
                if entries and isinstance(entries[0], dict):
                    severity = str((entries[0].get("cvssData") or {}).get("baseSeverity") or "")
                    if severity:
                        break
            hits.append(
                Hit(
                    url=f"https://nvd.nist.gov/vuln/detail/{identifier}",
                    title=f"{identifier} {severity}".strip(),
                    excerpt=summary[:1500],
                    publisher="nvd.nist.gov",
                    published_at=str(cve.get("published") or "")[:10] or None,
                    position=index + 1,
                    provider=self.name,
                )
            )
        return hits


def urlsplit_host(url: str) -> str:
    from urllib.parse import urlsplit

    return (urlsplit(url).hostname or "").lower()


class GitHubAdapter(SearchAdapter):
    name = "github"
    kinds = frozenset({"web"})

    def prepare_query(self, query: str, sites: list[str] | None = None) -> str:
        # Repository search matches tokens, and includes every word of a long natural-language
        # question. The product name is the useful query; the rest is instruction.
        words = [
            token
            for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9._+-]*", query or "")
            if len(token) >= 2
            and token.lower()
            not in {
                "latest",
                "release",
                "releases",
                "changelog",
                "notes",
                "note",
                "site",
                "www",
                "cve",
                "vulnerability",
                "advisory",
            }
        ]
        return " ".join(words[:3]) or query

    async def search(self, query: str, *, top: int, language: str | None = None) -> list[Hit]:
        # A version token is a release target, not part of a repository name: `q=Python 3.13`
        # matched unrelated playground repositories instead of `python/cpython`. The repository
        # query keeps the product name; the version is used to pick the matching release below.
        wanted = VERSION_HINT.search(query or "")
        repo_query = re.sub(r"\s+", " ", VERSION_HINT.sub(" ", query or "")).strip() or query
        response = await self._get(
            "https://api.github.com/search/repositories",
            {
                "q": repo_query,
                "per_page": str(max(1, min(top, 10))),
                # Best-ranked by stars, not by an arbitrary recency order: the canonical project
                # for a product name (`python/cpython`) must be reachable.
                "sort": "stars",
                "order": "desc",
            },
            headers={"Accept": "application/vnd.github+json"},
        )
        try:
            payload = response.json()
        except ValueError:
            raise AdapterError("malformed") from None
        rows = (payload.get("items") or []) if isinstance(payload, dict) else []
        hits: list[Hit] = []
        # A repository home page is not a release answer. When the best match has a latest
        # release, the release page (tag, date, notes) is the hit the question actually asks for.
        # One extra request, only when a repository matched.
        release_hits: list[Hit] = []
        if rows and isinstance(rows[0], dict):
            full_name = str(rows[0].get("full_name") or "")
            if full_name:
                wanted = VERSION_HINT.search(query or "")
                wanted_version = wanted.group(1) if wanted else ""
                release = None
                try:
                    if wanted_version:
                        # "Python 3.13 release notes" must not answer with the repository's newest
                        # release (3.14). List the releases and take the one whose tag names the
                        # asked-for version.
                        listed = await self._get(
                            f"https://api.github.com/repos/{full_name}/releases",
                            {"per_page": "50"},
                            headers={"Accept": "application/vnd.github+json"},
                        )
                        candidates = listed.json()
                        if isinstance(candidates, list):
                            for item in candidates:
                                if not isinstance(item, dict):
                                    continue
                                tag = str(item.get("tag_name") or item.get("name") or "")
                                if wanted_version in tag:
                                    release = item
                                    break
                    if release is None:
                        release_response = await self._get(
                            f"https://api.github.com/repos/{full_name}/releases/latest",
                            {},
                            headers={"Accept": "application/vnd.github+json"},
                        )
                        release = release_response.json()
                except (AdapterError, ValueError):
                    release = None
                if isinstance(release, dict) and release.get("html_url"):
                    tag = str(release.get("tag_name") or release.get("name") or "")
                    release_hits.append(
                        Hit(
                            url=str(release["html_url"]),
                            title=f"{full_name} {tag}".strip()[:300],
                            excerpt=(
                                f"{str(release.get('name') or '')[:200]} "
                                f"{str(release.get('body') or '')[:400]}"
                            ).strip(),
                            publisher="github.com",
                            published_at=str(release.get("published_at") or "") or None,
                            position=0,
                            provider=self.name,
                        )
                    )
        for index, row in enumerate(rows[:top]):
            if not isinstance(row, dict):
                continue
            url = str(row.get("html_url") or "")
            if not url:
                continue
            hits.append(
                Hit(
                    url=url,
                    title=str(row.get("full_name") or url)[:300],
                    excerpt=(
                        f"{str(row.get('description') or '')[:400]} "
                        f"(stars={row.get('stargazers_count')}, language={row.get('language')})"
                    ).strip(),
                    publisher="github.com",
                    # Repository activity is not evidence of a new release.
                    position=index + 1,
                    provider=self.name,
                )
            )
        return release_hits + hits


ADAPTERS: tuple[type[SearchAdapter], ...] = (
    BingRssAdapter,
    WikipediaAdapter,
    ArxivAdapter,
    StackExchangeAdapter,
    GitHubAdapter,
    NvdAdapter,
)
