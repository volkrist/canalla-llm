"""One search contract, two provider modes: paid key or the free public APIs.

`web_search` must not be a dead tool on an installation without a TinyFish key. The chain keeps
the paid provider as an optimisation and falls back to the free adapters, and it reports *what
answered* and *what failed* instead of returning an empty list that looks like "no such topic".

Selection is deterministic and query-driven, so a technical question asks Stack Overflow and
GitHub, a research question asks arXiv, and a general question asks Wikipedia. A domain that has
no free provider is not faked: the chain says so.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from urllib.parse import urlsplit

from ..contracts import ToolError
from ..web_router import canonical_url
from .providers import (
    AdapterError,
    ArxivAdapter,
    BingRssAdapter,
    GitHubAdapter,
    Hit,
    NvdAdapter,
    SearchAdapter,
    StackExchangeAdapter,
    WikipediaAdapter,
)

TECHNICAL = re.compile(
    r"(?i)\b(python|javascript|typescript|rust|golang|java|sql|http|https|api|json|yaml|docker|"
    r"git|regex|exception|traceback|fastapi|django|flask|react|vue|node|npm|pip|cargo|sqlite|"
    r"powershell|bash|linux|windows|async|class|function|library|framework|bug|error|install|"
    r"cli|command line|утилит\w*|командн\w+ строк\w*|установк\w*)\b"
)
SECURITY = re.compile(r"(?i)\b(cve|vulnerab|advis|security|уязвим|безопасн)\b")
RECENCY = re.compile(
    r"(?i)\b(latest|newest|recent|current|today|release notes|changelog|"
    r"(?:новейш|последн|актуальн|свеж)\w*|сегодня)\b"
)
SITE = re.compile(r"\bsite:([^\s]+)", re.I)
TOKEN = re.compile(r"[a-z0-9][a-z0-9._+-]*", re.I)
STOPWORDS = frozenset(
    "a an and are as at be by for from how in is it of on or the to what when where which who why "
    "with site http https www com org net doc docs documentation page pages".split()
)
# A domain is primary when it is the project's own documentation, its release page or an official
# advisory database. A blog post about a language is never preferred over the language's docs.
PRIMARY_HOSTS = frozenset(
    {
        "python.org",
        "docs.python.org",
        "pypi.org",
        "github.com",
        "github.blog",
        "nodejs.org",
        "npmjs.com",
        "rust-lang.org",
        "doc.rust-lang.org",
        "crates.io",
        "developer.mozilla.org",
        "learn.microsoft.com",
        "docs.docker.com",
        "kernel.org",
        "nvd.nist.gov",
        "osv.dev",
        "cisa.gov",
        "arxiv.org",
    }
)

# Official documentation that the agent can address directly. A general search engine returning
# nothing is not evidence that the documentation does not exist: the project publishes a stable
# URL for exactly this question. This resolver turns "what changed in X" into that URL, so the
# agent can open and read it instead of concluding "no relevant results".
PYTHON_VERSION = re.compile(r"\bpython\s*([0-9]+)\.([0-9]+)\b", re.I)


def official_candidates(query: str) -> list[tuple[str, str]]:
    """Stable official pages for a small set of queries that generic search often misses."""
    text = query or ""
    lowered = text.lower()
    candidates: list[tuple[str, str]] = []
    # Explicit registry intent only. A discovery URL never proves an installation.
    for registry, template in (
        ("pypi", "https://pypi.org/pypi/{}/json"),
        ("npm", "https://registry.npmjs.org/{}/latest"),
    ):
        match = re.search(rf"\b{registry}\s*[:/ ]\s*([a-z0-9][a-z0-9._-]{{0,100}})(?=\s|$)", lowered)
        if match and match[1] not in {
            "install", "package", "latest", "version", "search", "run", "release",
            "or", "and", "does", "do", "is", "what", "how", "which", "can", "the", "a", "on",
        }:
            candidates.append((template.format(match[1]), f"{registry} metadata for {match[1]}"))
    version = PYTHON_VERSION.search(text)
    if (
        not version and not candidates and re.search(r"\bpython\b", lowered)
        and RECENCY.search(text) and RELEASE_INTENT.search(text)
        and not re.search(r"\b(?:pip|library|package|библиотек\w*|пакет\w*)\b", lowered)
    ):
        candidates.append(("https://www.python.org/downloads/", "Python releases and download dates"))
    if version and "python" in lowered:
        major, minor = version.group(1), version.group(2)
        series = f"{major}.{minor}"
        candidates.extend(
            [
                (f"https://docs.python.org/{series}/whatsnew/{series}.html", f"What's New In Python {series}"),
                (f"https://docs.python.org/{series}/whatsnew/changelog.html", f"Python {series} changelog"),
                (f"https://www.python.org/downloads/release/python-{major}{minor}0/", f"Python {series} release"),
            ]
        )
    if "fastapi" in lowered and any(word in lowered for word in ("release", "changelog", "version", "latest")):
        candidates.append(
            ("https://fastapi.tiangolo.com/release-notes/", "FastAPI release notes")
        )
        candidates.append(
            ("https://github.com/fastapi/fastapi/releases", "FastAPI releases on GitHub")
        )
    if "node" in lowered and any(word in lowered for word in ("release", "changelog", "latest")):
        candidates.append(("https://nodejs.org/en/about/previous-releases", "Node.js releases"))
    if "rust" in lowered and any(word in lowered for word in ("release", "changelog", "latest")):
        candidates.append(("https://blog.rust-lang.org/", "The Rust Programming Language blog"))
    return candidates


def parse_query(query: str) -> tuple[str, list[str]]:
    """Split a `site:` operator off the query; it is a filter, not a search term.

    Passing the literal `site:python.org` to Wikipedia or Stack Exchange matched the words, not
    the domain, which is how a request about a Python release returned a comedy troupe.
    """
    sites = [match.group(1).strip().lower().lstrip(".") for match in SITE.finditer(query or "")]
    cleaned = re.sub(r"\s+", " ", SITE.sub(" ", query or "")).strip()
    return cleaned or (query or "").strip(), [site for site in sites if site]


VERSION = re.compile(r"\b(?:v)?(\d+\.\d+(?:\.\d+){0,2})\b")
CVE = re.compile(r"cve-\d{4}-\d{4,7}", re.IGNORECASE)
RELEASE_INTENT = re.compile(
    r"(?i)\b(latest|release notes?|releases?|changelog|what'?s new|whatsnew|изменени[еяй]|"
    r"релиз\w*|(?:последн|актуальн|новейш|стабильн)\w*\s+верси\w*)\b"
)
ADVISORY_INTENT = re.compile(r"(?i)\b(cve|vulnerab\w*|advisory|advisories|уязвим\w*)\b")


def intent_of(query: str) -> dict:
    """What the query is asking for, beyond its words."""
    match = VERSION.search(query or "")
    return {
        "version": match.group(1) if match else "",
        "wants_release": bool(RELEASE_INTENT.search(query or "")),
        "wants_advisory": bool(ADVISORY_INTENT.search(query or "")),
    }


def _version_named(text: str, version: str) -> bool:
    """The asked-for version, allowing the dotted and the squashed spelling.

    `3.13` appears literally on the docs page; some release URLs spell it `python-3130`. Both name
    the same release, and a different version (3.12) must not pass because it shares "python".
    """
    lowered = text.lower()
    if version.lower() in lowered:
        return True
    squashed = version.replace(".", "")
    return len(squashed) >= 3 and squashed in lowered


def _release_page(text: str, url: str) -> bool:
    lowered_url = (url or "").lower()
    if any(
        marker in lowered_url for marker in ("/releases", "/release/", "/changelog", "/whatsnew", "/news/")
    ):
        return True
    if any(marker in text for marker in ("changelog", "release notes", "what's new")):
        return True
    # A concrete version tag in the title ("fastapi 0.115.0") is a release identity too.
    if re.search(r"\bv?\d+\.\d+\.\d+\b", text):
        return True
    return False


def query_terms(query: str) -> set[str]:
    return {
        token.lower()
        for token in TOKEN.findall(query or "")
        if len(token) >= 2 and token.lower() not in STOPWORDS
    }


def subject_terms(query: str) -> set[str]:
    """The first two meaningful words: the subject, not the generic instruction.

    "FastAPI latest release notes" is about FastAPI. A page about another product's release notes
    is not relevant even though it shares `release` and `notes`.
    """
    terms = [
        token.lower()
        for token in TOKEN.findall(query or "")
        if len(token) >= 2 and token.lower() not in STOPWORDS
    ]
    return set(terms[:2])


def relevance(
    hit: Hit,
    terms: set[str],
    *,
    recency: bool,
    subject: set[str] | None = None,
    version: str = "",
    wants_release: bool = False,
    wants_advisory: bool = False,
) -> float:
    """How much of the question the hit actually answers.

    The old chain treated any non-empty provider answer as success. A page that shares one
    ambiguous word with the query is not evidence for the question, so a hit with no term
    overlap is dropped and the domain/preferred-source and recency signals order the rest.

    Three intents are checked explicitly because a term-overlap score cannot tell them apart:

    * a versioned question must name that version (the Python 3.13 query returned a generic
      downloads page and documentation for a different version);
    * a "latest release" question must reach a release/changelog page or a concrete tag (the
      FastAPI question returned the repository home and unrelated projects);
    * a vulnerability question must name an advisory identifier (one old CVE is not an answer).
    """
    if not terms:
        return 1.0
    text = f"{hit.title} {hit.excerpt} {hit.publisher} {hit.url}".lower()
    tokens = set(TOKEN.findall(text))
    overlap = terms & tokens
    if not overlap:
        return 0.0
    host = (urlsplit(hit.url).hostname or "").lower()
    is_primary = any(host == item or host.endswith("." + item) for item in PRIMARY_HOSTS)
    if wants_advisory:
        advisory = CVE.search(text) is not None or any(
            host == item or host.endswith("." + item)
            for item in ("nvd.nist.gov", "osv.dev", "cve.org", "cve.mitre.org")
        )
        if not advisory:
            return 0.0
    if version and not wants_advisory and not _version_named(text, version):
        return 0.0
    if wants_release and not _release_page(text, hit.url):
        return 0.0
    # One shared word out of a multi-word technical question is an ambiguity, not an answer.
    # "Python 3.13 release notes" must not accept a Burmese python or a comedy troupe because
    # each contains "Python". A primary source that names the actual subject is the exception:
    # the FastAPI repository is the right answer even if it does not repeat "changelog".
    if len(terms) >= 3 and len(overlap) < 2:
        if not (subject and (subject & tokens) and is_primary):
            return 0.0
    if len(terms) >= 3 and subject and not (subject & tokens):
        return 0.0
    score = len(overlap) / len(terms)
    title_tokens = set(TOKEN.findall((hit.title or "").lower()))
    score += 0.5 * (len(terms & title_tokens) / len(terms))
    if is_primary:
        score += 0.25
    if recency and hit.published_at:
        score += 0.15
    return score


@dataclass
class SearchOutcome:
    sources: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    providers: list[str] = field(default_factory=list)
    paid: bool = False

    @property
    def ok(self) -> bool:
        return bool(self.sources)


def adapters_for(query: str, domain_type: str) -> list[SearchAdapter]:
    # A general web answer is the base for every domain. Official APIs are added for the
    # specialised questions; if Bing cannot answer, the chain still has an honest source.
    if SECURITY.search(query or ""):
        return [NvdAdapter(), BingRssAdapter(), GitHubAdapter(), WikipediaAdapter()]
    if domain_type == "research_paper":
        return [ArxivAdapter(), BingRssAdapter(), WikipediaAdapter()]
    if domain_type == "news":
        return [BingRssAdapter(), WikipediaAdapter()]
    if TECHNICAL.search(query or ""):
        return [BingRssAdapter(), StackExchangeAdapter(), GitHubAdapter(), WikipediaAdapter()]
    return [BingRssAdapter(), WikipediaAdapter()]


def _host_allowed(url: str, include: list[str], exclude: list[str]) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    if not host:
        return False

    def matches(domain: str) -> bool:
        item = domain.strip().lower()
        return bool(item) and (host == item or host.endswith("." + item))

    if exclude and any(matches(item) for item in exclude):
        return False
    if include and not any(matches(item) for item in include):
        return False
    return True


def _interleave(groups: list[list[Hit]], limit: int) -> list[Hit]:
    """Take one hit from each provider per round: relevance first, diversity preserved."""
    seen: set[str] = set()
    picked: list[Hit] = []
    for index in range(max((len(group) for group in groups), default=0)):
        for group in groups:
            if index >= len(group):
                continue
            hit = group[index]
            key = canonical_url(hit.url)
            if not key or key in seen:
                continue
            seen.add(key)
            picked.append(hit)
            if len(picked) >= limit:
                return picked
    return picked


def to_source(hit: Hit) -> dict:
    return {
        "url": hit.url,
        "final_url": hit.url,
        "title": hit.title,
        "excerpt": hit.excerpt,
        "publisher": hit.publisher,
        "published_at": hit.publication_time or hit.published_at,
        "position": hit.position,
        "retrieval": "search",
        "provider": hit.provider,
    }


async def free_search(
    query: str,
    *,
    top: int = 5,
    language: str | None = None,
    domain_type: str = "web",
    include: list[str] | None = None,
    exclude: list[str] | None = None,
    adapters: list[SearchAdapter] | None = None,
    accept_date: Callable[[str | None], bool] | None = None,
    period: tuple[datetime | None, datetime] | None = None,
) -> SearchOutcome:
    clean_query, site_domains = parse_query(query)

    def permitted(url: str) -> bool:
        return _host_allowed(url, include or [], exclude or []) and _host_allowed(url, site_domains, [])

    chosen = adapters if adapters is not None else adapters_for(clean_query, domain_type)
    chosen = [adapter for adapter in chosen if adapter.available()]
    if not chosen:
        return SearchOutcome(errors=["no_free_provider"])

    prepared = []
    for adapter in chosen:
        prepare = getattr(adapter, "prepare_query", None)
        prepared.append(prepare(clean_query, site_domains) if callable(prepare) else clean_query)

    async def request(adapter, text):
        limit = max(top, 10) if accept_date else top
        if period and isinstance(adapter, (ArxivAdapter, StackExchangeAdapter)):
            return await adapter.search(text, top=limit, language=language, period=period)
        return await adapter.search(text, top=limit, language=language)

    results = await asyncio.gather(
        *(request(adapter, text) for adapter, text in zip(chosen, prepared)),
        return_exceptions=True,
    )
    outcome = SearchOutcome()
    terms = query_terms(clean_query)
    subject = subject_terms(clean_query)
    # Wikipedia search excerpts include incidental citations to unrelated tools.
    docs_query = re.search(r"(?i)\b(?:docs?|documentation|документаци\w*)\b", clean_query)
    docs_terms = terms - {"official"} if docs_query else set()
    intent = intent_of(clean_query)
    recency = bool(RECENCY.search(clean_query))
    scored: list[tuple[float, int, Hit]] = []
    seen: set[str] = set()
    for adapter, result in zip(chosen, results):
        if isinstance(result, AdapterError):
            outcome.errors.append(f"{adapter.name}:{result.code}")
            continue
        if isinstance(result, BaseException):
            outcome.errors.append(f"{adapter.name}:unavailable")
            continue
        kept = 0
        for position, hit in enumerate(result):
            if not permitted(hit.url):
                continue
            if docs_terms and (urlsplit(hit.url).hostname or "").endswith(".wikipedia.org"):
                if not docs_terms.intersection(query_terms(hit.title or "")):
                    continue
            score = relevance(
                hit,
                terms,
                recency=recency,
                subject=subject,
                version=intent["version"],
                wants_release=intent["wants_release"],
                wants_advisory=intent["wants_advisory"],
            )
            if score <= 0:
                continue
            if accept_date and not accept_date(hit.publication_time or hit.published_at):
                if "outside_or_unknown_publication_window" not in outcome.errors:
                    outcome.errors.append("outside_or_unknown_publication_window")
                continue
            key = canonical_url(hit.url)
            if not key or key in seen:
                continue
            seen.add(key)
            scored.append((score, position, hit))
            kept += 1
        if kept:
            outcome.providers.append(adapter.name)
    scored.sort(key=lambda row: (-row[0], row[1]))
    outcome.sources = [to_source(hit) for _score, _position, hit in scored[: max(1, top)]]
    candidates = official_candidates(clean_query)
    prefer_primary = not site_domains and not intent["version"] and (
        recency or re.search(r"(?i)\b(?:pypi|npm)\b", clean_query)
    )
    if not accept_date and (not outcome.sources or (domain_type == "web" and prefer_primary)):
        # Rank the official lead ahead of general results. It still needs a fetch.
        leads = []
        for position, (url, title) in enumerate(candidates):
            if not permitted(url):
                continue
            leads.append(
                {
                    "url": url,
                    "title": title,
                    "excerpt": "Official documentation address resolved from the query.",
                    "publisher": url.split("/")[2],
                    "published_at": "",
                    "position": position,
                    "retrieval": "official",
                    "provider": "official-docs",
                }
            )
        if leads:
            urls = {canonical_url(s["url"]) for s in leads}
            others = [s for s in outcome.sources if canonical_url(s["url"]) not in urls]
            outcome.sources = (leads + others)[:max(1, top)]
            outcome.providers.append("official-docs")
            outcome.errors = [error for error in outcome.errors if error != "no_relevant_results"]
    if not outcome.sources and site_domains:
        outcome.errors.append("no_results_for_site:" + ",".join(site_domains))
    elif not outcome.sources and terms:
        outcome.errors.append("no_relevant_results")
    return outcome


async def search_sources(
    query: str,
    *,
    top: int = 5,
    language: str | None = None,
    domain_type: str = "web",
    include: list[str] | None = None,
    exclude: list[str] | None = None,
    recency_minutes: int | None = None,
    after_date: date | None = None,
    before_date: date | None = None,
    accept_date: Callable[[str | None], bool] | None = None,
    period: tuple[datetime | None, datetime] | None = None,
    context=None,
) -> SearchOutcome:
    """TinyFish when a key exists, the free public APIs otherwise.

    A paid failure is not fatal: the free chain still answers, and the paid error stays in
    `errors` so the caller can say what happened.
    """
    paid_error: str | None = None
    try:
        from ..tinyfish.client import get_tinyfish_client

        if get_tinyfish_client().credentials.configured("tinyfish"):
            from ..tinyfish.web import SearchArgs, TinyFishSearchProvider

            result = await TinyFishSearchProvider().execute(
                SearchArgs(
                    query=query,
                    recency_minutes=recency_minutes,
                    after_date=after_date,
                    before_date=before_date,
                    language=language,
                    domain_type=domain_type,  # type: ignore[arg-type]
                    include_domains=include or [],
                    exclude_domains=exclude or [],
                    top_results=max(1, min(top, 10)),
                ),
                context,
            )
            _, sites = parse_query(query)
            outcome = SearchOutcome(
                sources=[
                    public_source(source) for source in result.sources or []
                    if _host_allowed(source["url"], include or [], exclude or [])
                    and _host_allowed(source["url"], sites, [])
                ],
                errors=list(result.errors or []),
                providers=["tinyfish"],
                paid=True,
            )
            if outcome.sources:
                return outcome
            paid_error = "tinyfish:empty"
    except (ToolError, ValueError) as error:
        paid_error = f"tinyfish:{getattr(error, 'code', 'invalid_arguments')}"
    except (AttributeError, TypeError, KeyError):
        # A broken adapter must not take the independent public providers down with it.
        paid_error = "tinyfish:provider_error"

    outcome = await free_search(
        query,
        top=top,
        language=language,
        domain_type=domain_type,
        include=include,
        exclude=exclude,
        accept_date=accept_date,
        period=period,
    )
    if paid_error:
        outcome.errors.insert(0, paid_error)
    return outcome


def public_source(source: dict) -> dict:
    """Copy a provider row without leaking provider-internal fields into our source contract."""
    allowed = {
        "url",
        "final_url",
        "title",
        "excerpt",
        "publisher",
        "published_at",
        "position",
        "retrieval",
        "etag",
        "last_modified",
    }
    return {key: value for key, value in dict(source).items() if key in allowed}
