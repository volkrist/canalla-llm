"""`web_search` and `web_fetch` as tools that work without a paid key.

The registry used to bind both tools to the TinyFish provider, so an installation with no key had
two advertised tools that could only answer `provider_not_configured`. The model then had to
explain a credential problem to the user on a question the product could have answered. The
providers here keep the paid path when it exists and give the free path real work to do when it
does not.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, time, timedelta, timezone
from urllib.parse import unquote, urlsplit

from ...agent.research import plain_text
from ...agent.webclient import FetchError, fetch_page
from ..contracts import ToolError, ToolProvider, ToolResult
from ..security import validate_url
from ..tinyfish.web import FetchArgs, SearchArgs, bounded_excerpt
from .chain import search_sources

TITLE = re.compile(r"(?is)<title[^>]*>(.*?)</title>")
TEXT_LIMIT = 6000


def _html_title(markup: str) -> str:
    found = TITLE.search(markup or "")
    return plain_text(found.group(1))[:300] if found else ""


def _is_html(content_type: str) -> bool:
    lowered = (content_type or "").lower()
    return "html" in lowered or "xml" in lowered


def _period(args: SearchArgs, now: datetime) -> tuple[datetime | None, datetime] | None:
    if not (args.recency_minutes or args.after_date or args.before_date):
        return None
    start = datetime.combine(args.after_date, time.min, timezone.utc) if args.after_date else None
    if args.recency_minutes:
        start = now - timedelta(minutes=args.recency_minutes)
    end = min(now, datetime.combine(args.before_date, time.max, timezone.utc)) if args.before_date else now
    return start, end


def _within_window(value, args: SearchArgs, now: datetime) -> bool:
    period = _period(args, now)
    if not period:
        return True
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return False
    if args.recency_minutes and stamp.tzinfo is None:
        return False
    stamp = stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    start, end = period
    return (start is None or stamp >= start) and stamp <= end


class WebSearchProvider(ToolProvider[SearchArgs]):
    async def execute(self, args: SearchArgs, context):
        now = datetime.now(timezone.utc)
        period = _period(args, now)
        if period and period[0] and period[0] > period[1]:
            raise ToolError("freshness_unverified")
        outcome = await search_sources(
            args.query,
            top=args.top_results,
            language=args.language,
            domain_type=args.domain_type,
            include=args.include_domains,
            exclude=args.exclude_domains,
            recency_minutes=args.recency_minutes,
            after_date=args.after_date,
            before_date=args.before_date,
            accept_date=(lambda value: _within_window(value, args, now)) if period else None,
            period=period,
            context=context,
        )
        resolver = getattr(context, "resolver", None) if context is not None else None
        sources, errors = [], list(outcome.errors)
        for source in outcome.sources:
            if not _within_window(source.get("published_at"), args, now):
                errors.append("outside_or_unknown_publication_window")
                continue
            try:
                await validate_url(str(source.get("url") or ""), resolver)
            except ToolError:
                errors.append("unsafe_source")
                continue
            sources.append(source)
        if not sources:
            if "outside_or_unknown_publication_window" in errors:
                raise ToolError("freshness_unverified")
            detail = "; ".join(errors[:4]) or "no provider returned a result"
            raise ToolError("search_unavailable", detail=detail)
        return ToolResult(
            sources=sources,
            errors=errors,
            cost_estimate=None if outcome.paid else 0,
            metadata={"providers": outcome.providers, "paid": outcome.paid},
        )


def _section(markup: str, url: str) -> str:
    """Scope reference docs to an explicit ID before HTML-to-text drops anchors."""
    fragment = unquote(urlsplit(url).fragment)
    if not fragment or len(fragment) > 240:
        return markup
    anchor = re.search(
        r"""<(?P<tag>[\w:-]+)\b[^<>]*?\sid\s*=\s*(["'])""" + re.escape(fragment) + r"\2[^<>]*>",
        markup,
    )
    if not anchor:
        return markup
    tag = anchor["tag"].lower()
    boundary = r"<(?:h[1-6]|section)\b"
    if tag == "dt":
        boundary = r"<dt\b|</dl>"
    elif tag == "section":
        boundary = r"</section>"
    elif re.fullmatch("h[1-6]", tag):
        boundary = rf"<h[1-{tag[1]}]\b"
    tail = markup[anchor.end():]
    stop = re.search(boundary, tail, re.IGNORECASE)
    focus = tail[:stop.start()] if stop else tail
    return focus if plain_text(focus) else markup


def _registry_summary(url: str, body: str) -> str:
    """Keep registry version, release time and project links ahead of large descriptions."""
    pypi = re.fullmatch(r"https://pypi\.org/pypi/([\w.-]+)/json", url)
    npm = re.fullmatch(r"https://registry\.npmjs\.org/([\w.-]+)/latest", url)
    if not (pypi or npm):
        return ""
    try:
        data = json.loads(body)
        info = data["info"] if pypi else data
        name, version = info["name"], info["version"]
        expected = (pypi or npm)[1]
        if re.sub(r"[-_.]+", "-", name.lower()) != re.sub(r"[-_.]+", "-", expected.lower()):
            return ""
        if not re.fullmatch(r"\d+(?:\.\d+)+(?:\.post\d+)?", version) or info.get("yanked"):
            return ""
        summary = {"name": name, "version": version}
        if pypi:
            dates = [r["upload_time_iso_8601"] for r in data["urls"] if not r.get("yanked")]
            if not dates:
                return ""
            summary["first_upload_utc"] = min(dates)
            summary["requires_python"] = info.get("requires_python")
        summary["project_urls"] = info.get("project_urls") or info.get("homepage")
        summary["description"] = str(info.get("summary") or info.get("description") or "")[:400]
        return json.dumps(summary, ensure_ascii=False)
    except (KeyError, TypeError, ValueError, AttributeError):
        return ""


class WebFetchProvider(ToolProvider[FetchArgs]):
    """The paid reader when a key exists, the product's own bounded reader otherwise."""

    def __init__(self):
        self._tinyfish = None

    async def execute(self, args: FetchArgs, context):
        from ..tinyfish.client import get_tinyfish_client

        if get_tinyfish_client().credentials.configured("tinyfish"):
            from ..tinyfish.web import TinyFishFetchProvider

            if self._tinyfish is None:
                self._tinyfish = TinyFishFetchProvider()
            return await self._tinyfish.execute(args, context)

        resolver = getattr(context, "resolver", None) if context is not None else None
        for url in args.urls:
            await validate_url(url, resolver)
        sources, errors = [], []
        for url in args.urls:
            try:
                page = await asyncio.to_thread(fetch_page, url, timeout=25)
            except FetchError as error:
                errors.append(f"fetch_failed:{error}")
                continue
            html = _is_html(page.content_type)
            section = _section(page.text, url) if html else page.text
            text = plain_text(section) if html else section
            # Use user context only for local ranking. Do not send it to a provider.
            purpose = args.purpose or getattr(context, "user_prompt", "")
            summary = _registry_summary(page.url, text)
            if summary:
                text = summary
            sources.append(
                {
                    "url": url,
                    "final_url": page.url,
                    "title": _html_title(page.text) if _is_html(page.content_type) else "",
                    "excerpt": bounded_excerpt(text, purpose, TEXT_LIMIT),
                    "publisher": "",
                    "published_at": None,
                    "retrieval": "fetch",
                    "needs_browser": html and len(text.strip()) < 200 and section == page.text,
                }
            )
        if not sources:
            raise ToolError("fetch_failed", detail="; ".join(errors[:3]) or "empty page")
        return ToolResult(sources=sources, errors=errors, cost_estimate=0)
