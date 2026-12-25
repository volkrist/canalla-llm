import logging
import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..contracts import ToolError, ToolProvider, ToolResult
from ..security import validate_url
from .classify import markdown_needs_browser
from .client import FETCH, SEARCH, get_tinyfish_client

logger = logging.getLogger(__name__)


def bounded_excerpt(text, purpose, limit=6000):
    text = str(text)
    if len(text) <= limit:
        return text
    # Keep a definition and its following version notes together, ahead of navigation.
    symbols = re.findall(r"\b[A-Za-z]\w*(?:[._]\w+)+", (purpose or "")[:2000])
    best = None
    for symbol in sorted(set(symbols), key=lambda s: (-len(s), s))[:8]:
        name = symbol.rsplit(".", 1)[-1]
        if len(name) < 3:
            continue
        for hit in re.finditer(r"(?i)(?<!\w)" + re.escape(name) + r"(?!\w)", text):
            pos = hit.start()
            context = text[pos : pos + 1100]
            score = (
                bool(re.match(r"\s*\(", text[hit.end() : hit.end() + 10])),
                bool(re.search(r"(?i)versionchanged|changed in version|versionadded|added in version", context)),
                symbol.casefold() in text[max(0, hit.end() - len(symbol)) : hit.end()].casefold(),
            )
            if best is None or score > best[0]:
                best = (score, pos)
    if best and limit >= 500:
        start = max(0, best[1] - 160)
        return text[start : start + limit - 22] + "\n[excerpt truncated]"
    terms = set(re.findall(r"[^\W_]{3,}", (purpose or "").casefold()))
    if not terms:
        return text[: limit - 22] + "\n[excerpt truncated]"
    block_size = min(1800, max(1, limit - 26))
    blocks = [
        part
        for paragraph in text.split("\n\n")
        for start in range(0, len(paragraph), block_size)
        if (part := paragraph[start : start + block_size])
    ]
    scored = sorted(
        enumerate(blocks),
        key=lambda pair: (-len(terms & set(re.findall(r"[^\W_]{3,}", pair[1].casefold()))), pair[0]),
    )
    selected, size = [], 22
    for index, block in scored:
        if size + len(block) + 2 <= limit:
            selected.append((index, block))
            size += len(block) + 2
    return "\n\n".join(block for _, block in sorted(selected)) + "\n[excerpt truncated]"


class SearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=500)
    purpose: str | None = Field(default=None, max_length=2000)
    language: str | None = Field(default=None, pattern=r"^[a-z]{2}(-[A-Z]{2})?$")
    location: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    recency_minutes: int | None = Field(default=None, ge=1, le=5256000)
    after_date: date | None = None
    before_date: date | None = None
    domain_type: Literal["web", "news", "research_paper"] = "web"
    include_domains: list[str] = Field(default_factory=list, max_length=10)
    exclude_domains: list[str] = Field(default_factory=list, max_length=10)
    page: int = Field(default=0, ge=0, le=10)
    top_results: int = Field(default=5, ge=1, le=10)

    @model_validator(mode="after")
    def dates(self):
        if self.recency_minutes and (self.after_date or self.before_date):
            raise ValueError("Choose recency or date range")
        if self.after_date and self.before_date and self.after_date > self.before_date:
            raise ValueError("Invalid date range")
        return self


class FetchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    urls: list[str] = Field(min_length=1, max_length=3)
    purpose: str | None = Field(default=None, max_length=2000)
    fresh: bool = False


class TinyFishSearchProvider(ToolProvider[SearchArgs]):
    def __init__(self, client=None):
        self.client = client or get_tinyfish_client()

    async def execute(self, args: SearchArgs, context):
        params = args.model_dump(
            mode="json", exclude_none=True, exclude={"top_results", "language", "location"}
        )
        for key in ("include_domains", "exclude_domains"):
            for domain in params[key]:
                if "/" in domain or ":" in domain:
                    raise ToolError("unsafe_url")
                await validate_url("https://" + domain, getattr(context, "resolver", None))
            params[key] = ",".join(params[key])
            if not params[key]:
                del params[key]
        if args.language:
            params["language"] = args.language
        if args.location:
            params["location"] = args.location
        value = await self.client.request("GET", SEARCH, params=params)
        rows = value.get("results", [])
        if not isinstance(rows, list):
            raise ToolError("malformed_provider_result")
        sources, errors = [], ["search_failed"] * min(10, len(value.get("errors") or []))
        for row in rows[: args.top_results]:
            if not isinstance(row, dict):
                errors.append("malformed_search_result")
                continue
            try:
                await validate_url(row.get("url", ""), getattr(context, "resolver", None))
            except ToolError:
                errors.append("unsafe_source")
                continue
            sources.append(
                {
                    "url": row["url"],
                    "final_url": row["url"],
                    "title": row.get("title", ""),
                    "excerpt": str(row.get("snippet", ""))[:1500],
                    "publisher": row.get("publisher") or row.get("site_name"),
                    "published_at": row.get("date"),
                    "position": row.get("position"),
                    "retrieval": "search",
                }
            )
        if not sources:
            # An empty answer with no provider error is still not a successful search.
            logger.warning(
                "tinyfish_search_empty query_chars=%d provider_errors=%d",
                len(args.query or ""),
                len(value.get("errors") or []),
            )
            raise ToolError("search_failed")
        return ToolResult(
            sources=sources,
            errors=errors,
            cost_estimate=0 if self.client.settings.tinyfish_search_fetch_free else None,
        )


class TinyFishFetchProvider(ToolProvider[FetchArgs]):
    def __init__(self, client=None):
        self.client = client or get_tinyfish_client()

    async def execute(self, args: FetchArgs, context):
        resolver = getattr(context, "resolver", None)
        for url in args.urls:
            await validate_url(url, resolver)
        body = {
            "urls": args.urls,
            "format": "markdown",
            "ttl": 0 if args.fresh else 3600,
            "links": False,
            "image_links": False,
            "per_url_timeout_ms": 25000,
            "include_etag_and_last_modified": True,
        }
        if args.purpose:
            body["purpose"] = args.purpose
        value = await self.client.request("POST", FETCH, body=body, timeout=35)
        rows = value.get("results", [])
        if not isinstance(rows, list):
            raise ToolError("malformed_provider_result")
        sources, errors = [], ["fetch_failed"] * min(10, len(value.get("errors") or []))
        for row in rows[:10]:
            if not isinstance(row, dict) or row.get("url") not in args.urls:
                errors.append("malformed_fetch_result")
                continue
            try:
                await validate_url(row.get("final_url") or row["url"], resolver)
            except ToolError:
                errors.append("unsafe_redirect")
                continue
            purpose = args.purpose or getattr(context, "user_prompt", "")
            excerpt = bounded_excerpt(row.get("text", ""), purpose)
            sources.append(
                {
                    "url": row["url"],
                    "final_url": row.get("final_url") or row["url"],
                    "title": row.get("title", ""),
                    "excerpt": excerpt,
                    "publisher": row.get("author"),
                    "published_at": row.get("published_date"),
                    "etag": row.get("etag"),
                    "last_modified": row.get("last_modified"),
                    "retrieval": "fetch",
                    "needs_browser": markdown_needs_browser(excerpt),
                }
            )
        if not sources:
            # An empty answer is not a successful fetch: the page text is the product. A provider
            # that answers with no result (an empty 200, or a 204 termination) must be a typed
            # failure so the UI never shows a green «Завершено» over nothing.
            logger.warning(
                "tinyfish_fetch_empty urls=%d terminated=%s provider_errors=%d",
                len(args.urls),
                bool(value.get("terminated")),
                len(value.get("errors") or []),
            )
            raise ToolError("fetch_failed")
        return ToolResult(
            sources=sources,
            errors=errors,
            cost_estimate=0 if self.client.settings.tinyfish_search_fetch_free else None,
        )
