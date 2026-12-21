import asyncio
import json
import logging
import os
import re
import secrets
import sys
import time
from contextlib import suppress
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Literal, cast
from urllib.parse import quote, urljoin, urlsplit

import anyio
from pydantic import BaseModel, ConfigDict, Field

from ...database import SessionLocal
from ...models import now
from ..contracts import ToolError, ToolProvider, ToolResult
from ..models import ToolRun
from ..security import digest, sanitized, validate_url
from .client import BROWSER, get_tinyfish_client

logger = logging.getLogger(__name__)

UNSAFE_HREF_PREFIXES = ("#", "javascript:", "mailto:", "data:", "file:", "vbscript:")
# A useful multi-step browser assignment must not be cut off mid-task. The session is extended by
# activity (the watchdog only ends an *idle* page) and the hard ceiling exists for safety, not as
# an arbitrary work limit. Paid supplier minutes keep their own per-minute budget.
BROWSER_SESSION_HARD_SECONDS = 4 * 3600
BROWSER_SESSION_IDLE_SECONDS = 600
DOCS_TEXT = re.compile(r"(?i)^\s*(documentation|docs|python docs|документ(аци[яи])?)\s*$")
DOCS_HREF = re.compile(r"(?i)(/docs?(/|$|\?)|docs\.python|documentation)")


def absolute_http_url(base: str, href: str) -> str:
    raw = (href or "").strip()
    if not raw or raw.lower().startswith(UNSAFE_HREF_PREFIXES):
        return ""
    value = urljoin(base or "", raw)
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return value


def looks_like_docs_target(text: str = "", url: str = "", href: str = "") -> bool:
    if DOCS_TEXT.search(text or ""):
        return True
    return bool(DOCS_HREF.search(f"{text or ''} {url or ''} {href or ''}"))


def is_docs_page(url: str = "", title: str = "") -> bool:
    return looks_like_docs_target(title or "", url or "", "")


def normalize_browser_link(page_url: str, raw_href: str, text: str, index: int, token: str) -> dict | None:
    resolved = absolute_http_url(page_url, raw_href)
    if not resolved:
        return None
    parsed = urlsplit(resolved)
    page = urlsplit(page_url or "")
    return {
        "id": token,
        "text": text or "",
        "raw_href": (raw_href or "")[:2048],
        "href": (raw_href or "")[:2048],
        "resolved_url": resolved[:2048],
        "url": resolved[:2048],
        "scheme": parsed.scheme,
        "same_origin": bool(page.netloc and parsed.netloc.lower() == page.netloc.lower()),
        "source_page_url": page_url or "",
        "index": index,
    }


def docs_link_candidates(links, prompt="", current_url=""):
    exact, hrefs, seen = [], [], set()

    def add(bucket, token, url):
        target = (url or "").strip()
        if not target or target in seen:
            return
        seen.add(target)
        bucket.append((str(token or ""), target))

    for link in links or []:
        token = str(link.get("id") or "")
        url = link.get("resolved_url") or link.get("url") or ""
        href = link.get("raw_href") or link.get("href") or ""
        text = str(link.get("text") or "")
        if not url:
            continue
        if looks_like_docs_target(text, url, href):
            add(exact if DOCS_TEXT.search(text) else hrefs, token, url)
    if re.search(r"(?i)doc|документ", prompt or "") and current_url:
        for rel in ("/doc/", "/docs/", "/documentation/"):
            add(hrefs, "", urljoin(current_url, rel))
    return exact + hrefs


class BrowserStartArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(max_length=2048)


class BrowserReadArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(max_length=160)
    action: Literal["navigate", "read", "wait", "screenshot", "extract", "snapshot", "scroll"]
    url: str | None = Field(default=None, max_length=2048)
    selector: str = Field(default="body", max_length=300)
    seconds: float = Field(default=1, ge=0, le=5)
    amount: int = Field(default=600, ge=-5000, le=5000)
    frame: str | None = Field(default=None, max_length=8)


class BrowserWriteArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(max_length=160)
    action: Literal["click", "type", "press", "select", "download", "upload"]
    selector: str = Field(min_length=1, max_length=300)
    text: str = Field(default="", max_length=1000)
    frame: str | None = Field(default=None, max_length=300)
    path: str | None = Field(default=None, max_length=1024)


class WebBrowserArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal[
        "open",
        "read",
        "links",
        "click",
        "back",
        "wait",
        "close",
        "snapshot",
        "scroll",
        "type",
        "select",
        "press",
        "tabs",
        "tab",
        "download",
        "upload",
    ]
    url: str | None = Field(default=None, max_length=2048)
    link_id: str | None = Field(default=None, max_length=8)
    seconds: float = Field(default=1, ge=0, le=5)
    amount: int = Field(default=600, ge=-5000, le=5000)
    # A snapshot returns a stable selector for each control; these fields let the model act on it
    # without a separate hidden `browser_write` tool (which is not in the planner surface).
    selector: str | None = Field(default=None, max_length=300)
    text: str | None = Field(default=None, max_length=1000)
    # A control inside an iframe is addressed by the frame index plus the control's relative
    # selector, exactly as returned by `snapshot` (`frames[i].index`).
    frame: str | None = Field(default=None, max_length=8)
    path: str | None = Field(default=None, max_length=1024)


@dataclass
class BrowserSession:
    session_id: str
    user_id: str
    run_id: str
    cdp_url: str
    base_url: str
    started: float
    max_seconds: float
    playwright: object
    browser: object
    page: object
    task: object = None
    active: bool = True
    allow_write: bool = False
    write_budget: int = 0
    image: bytes | None = None
    stopped: float | None = None
    task_id: str | None = None
    started_by_alex: bool = True
    supplier: str = "tinyfish"
    last_activity: float = 0.0
    links: list | None = None
    context_obj: object = None
    downloads: list | None = None
    last_click: dict = field(default_factory=dict)


@dataclass
class BrowserTaskState:
    session_id: str = ""
    current_url: str = ""
    current_title: str = ""
    available_links: list = field(default_factory=list)
    navigation_history: list = field(default_factory=list)
    goal_remaining: list = field(default_factory=list)
    source_ids: list = field(default_factory=list)


class BrowserController:
    """Typed Playwright only. Page/model input is never evaluated as JavaScript."""

    # The page is inspected with a fixed expression, never with model-supplied JavaScript. Every
    # element carries a selector the model can pass back to click/type/select.
    SNAPSHOT_JS = """() => {
      const esc = (v) => (window.CSS && CSS.escape ? CSS.escape(v) : v);
      const path = (el) => {
        if (el.id) return '#' + esc(el.id);
        const parts = [];
        while (el && el.nodeType === 1 && parts.length < 6) {
          let part = el.tagName.toLowerCase();
          const name = el.getAttribute('name');
          if (name) part += '[name="' + name.replace(/"/g, '\\"') + '"]';
          const parent = el.parentElement;
          if (parent) {
            const same = Array.from(parent.children).filter((c) => c.tagName === el.tagName);
            if (same.length > 1) part += ':nth-of-type(' + (same.indexOf(el) + 1) + ')';
          }
          parts.unshift(part);
          el = parent;
        }
        return parts.join(' > ');
      };
      const sel = 'a[href],button,input,select,textarea,[role="button"],[role="link"],[role="tab"],[role="checkbox"],[contenteditable="true"]';
      return Array.from(document.querySelectorAll(sel)).slice(0, 150).map((el, index) => {
        const r = el.getBoundingClientRect();
        const visible = r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden';
        const text = (el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('placeholder') || '').trim().slice(0, 140);
        const validity = el.validity || {};
        return {
          index,
          tag: el.tagName.toLowerCase(),
          type: (el.getAttribute('type') || '').slice(0, 24),
          role: (el.getAttribute('role') || '').slice(0, 24),
          name: (el.getAttribute('name') || '').slice(0, 80),
          id: (el.id || '').slice(0, 80),
          text,
          value: String(el.value === undefined ? '' : el.value).slice(0, 200),
          placeholder: (el.getAttribute('placeholder') || '').slice(0, 120),
          href: (el.getAttribute('href') || '').slice(0, 300),
          checked: Boolean(el.checked),
          disabled: Boolean(el.disabled),
          required: Boolean(el.required),
          invalid: Boolean(validity && validity.valid === false),
          validation_message: (el.validationMessage || '').slice(0, 200),
          selector: path(el),
          visible,
        };
      }).filter((item) => item.visible);
    }"""

    # A form submission is a *page event*, not a tag name. The hook records the real `submit`
    # event so a SPA that neither changes the URL nor navigates can still prove it sent the form,
    # and the network listener below catches the navigations the hook cannot survive.
    SUBMIT_HOOK_JS = """() => {
      if (window.__canallaSubmit) return;
      window.__canallaSubmit = { count: 0, action: '', method: '', target: '' };
      document.addEventListener('submit', (event) => {
        try {
          window.__canallaSubmit.count += 1;
          const form = event.target;
          window.__canallaSubmit.action = String((form && form.action) || '');
          window.__canallaSubmit.method = String((form && form.method) || '').toUpperCase();
          window.__canallaSubmit.target = String((form && form.target) || '');
        } catch (error) {}
      }, true);
    }"""

    # Frames the page exposes. Each descriptor carries the selector the model must pass back as
    # `frame`, so a control inside an iframe is addressable without guessing.
    FRAMES_JS = """() => Array.from(document.querySelectorAll('iframe,frame')).map((el) => ({
      url: String(el.src || '').slice(0, 300),
      name: String(el.name || '').slice(0, 80),
      id: String(el.id || '').slice(0, 80),
      selector: (el.id ? '#' + (window.CSS && CSS.escape ? CSS.escape(el.id) : el.id) : (el.name ? 'iframe[name="' + el.name.replace(/"/g, '\\"') + '"]' : 'iframe:nth-of-type(' + (Array.from(el.parentElement ? el.parentElement.children : []).filter((c) => c.tagName === el.tagName).indexOf(el) + 1) + ')'))
    }));"""

    def _compact(self, items: list[dict]) -> list[dict]:
        """Keep what the model acts on and drop the empty keys; a snapshot is not a dump."""
        compact = []
        for item in (items or [])[:80]:
            row = {
                key: item.get(key)
                for key in ("tag", "type", "role", "name", "id", "text", "value", "selector")
                if item.get(key)
            }
            if item.get("href"):
                row["href"] = item["href"]
            if item.get("placeholder"):
                row["placeholder"] = item["placeholder"]
            if item.get("tag") in {"input", "button"} or item.get("role") in {"checkbox", "radio"}:
                row["checked"] = bool(item.get("checked"))
            for key in ("disabled", "required", "invalid"):
                if item.get(key):
                    row[key] = True
            if item.get("validation_message"):
                row["validation_message"] = item["validation_message"]
            if item.get("selector"):
                compact.append(row)
        return compact

    async def execute(self, session, args, resolver=None, download_dir=None):
        page = session.page
        if not session.active:
            raise ToolError("browser_stopped")
        if args.action == "navigate":
            if not args.url:
                raise ToolError("invalid_arguments")
            await validate_url(args.url, resolver)
            await page.goto(args.url, wait_until="domcontentloaded", timeout=20000)
            await validate_url(page.url, resolver)
            return await page.locator("body").inner_text(timeout=5000)
        if args.action in {"read", "extract"}:
            await validate_url(page.url, resolver)
            target = self._locator(session, args)
            return await target.inner_text(timeout=5000)
        if args.action == "snapshot":
            await validate_url(page.url, resolver)
            if getattr(args, "frame", None) not in {None, ""}:
                frame = self._frame_object(page, args.frame)
                if frame is None:
                    raise ToolError("invalid_arguments")
                items = await frame.evaluate(self.SNAPSHOT_JS)
                return json.dumps(
                    {"frame": int(args.frame), "url": frame.url, "elements": self._compact(items)},
                    ensure_ascii=False,
                )
            items = await page.evaluate(self.SNAPSHOT_JS)
            frames = await self._frames(session, resolver)
            return json.dumps(
                {
                    "url": page.url,
                    "title": await page.title(),
                    "elements": self._compact(items),
                    "frames": frames,
                },
                ensure_ascii=False,
            )
        if args.action == "scroll":
            await validate_url(page.url, resolver)
            await page.evaluate("(y) => window.scrollBy(0, y)", args.amount)
            return f"Scrolled by {args.amount}px."
        if args.action == "wait":
            await asyncio.sleep(args.seconds)
            return "Wait completed."
        if args.action == "screenshot":
            session.image = await page.screenshot(type="png", full_page=False, timeout=10000)
            return "Screenshot available in the application."
        locator = self._locator(session, args).first
        session.last_click = {}
        evidence: dict = {}

        def no_detach():
            return None

        detach_action = no_detach
        if args.action in {"click", "press"}:
            # The element itself is evidence. A radio button and a submit button are both
            # `click`, but only one of them can finish a form; the goal contract must be able to
            # tell them apart. Each read is independent: one unsupported attribute must not
            # discard the whole descriptor.
            descriptor = {}
            with suppress(Exception):
                descriptor["clicked_tag"] = str(
                    await locator.evaluate("el => el.tagName.toLowerCase()")
                )[:24]
            with suppress(Exception):
                descriptor["clicked_type"] = str(await locator.get_attribute("type") or "")[:24]
            with suppress(Exception):
                descriptor["clicked_label"] = " ".join(
                    str(
                        await locator.evaluate(
                            "el => el.innerText || el.value || el.getAttribute('aria-label') || ''"
                        )
                        or ""
                    ).split()
                )[:120]
            with suppress(Exception):
                descriptor["clicked_form"] = bool(
                    await locator.evaluate("el => Boolean(el.form || el.closest('form'))")
                )
            evidence, detach_action = await self._watch_action(page)
            session.last_click = {**descriptor, **evidence}
        if args.action == "type":
            attributes = " ".join(
                [(await locator.get_attribute(key) or "") for key in ("type", "name", "autocomplete")]
            )
            if re.search(r"(?i)password|passwd|token|secret|one-time-code|cc-number|credit", attributes):
                raise ToolError("credentials_not_supported")
        try:
            session.allow_write = True
            session.write_budget = 1
            if args.action == "click":
                await locator.click(timeout=10000)
            elif args.action == "type":
                await locator.fill(args.text, timeout=10000)
            elif args.action == "press":
                if not args.text:
                    raise ToolError("invalid_arguments")
                await locator.press(args.text, timeout=10000)
            elif args.action == "select":
                await locator.select_option(args.text, timeout=10000)
            elif args.action == "upload":
                if not args.path:
                    raise ToolError("invalid_arguments")
                await locator.set_input_files(args.path, timeout=10000)
            elif args.action == "download":
                if not download_dir:
                    raise ToolError("download_dir_unavailable")
                os.makedirs(download_dir, exist_ok=True)
                async with page.expect_download(timeout=30000) as pending:
                    await locator.click(timeout=10000)
                download = await pending.value
                name = re.sub(r"[^\w.\- ()\[\]]+", "_", download.suggested_filename or "download")
                target = os.path.join(download_dir, name[:120] or "download")
                stem, suffix = os.path.splitext(target)
                counter = 1
                while os.path.exists(target):
                    target = f"{stem}-{counter}{suffix}"
                    counter += 1
                await download.save_as(target)
                return json.dumps(
                    {
                        "saved_to": target,
                        "suggested_filename": download.suggested_filename,
                        "size": os.path.getsize(target) if os.path.exists(target) else 0,
                    },
                    ensure_ascii=False,
                )
            else:
                raise ToolError("invalid_arguments")
        finally:
            session.allow_write = False
            session.write_budget = 0
        if args.action in {"click", "press"}:
            # A click may navigate. Wait for the new document (already-loaded pages return at
            # once), then re-check the URL before it is reported.
            with suppress(Exception):
                await page.wait_for_load_state("domcontentloaded", timeout=8000)
            await validate_url(page.url, resolver)
            detach_action()
            evidence.update(await self._read_action_evidence(page, evidence))
            session.last_click = {**(session.last_click or {}), **evidence}
        return "Confirmed action completed."

    async def _watch_action(self, page):
        """Install the listeners that prove whether an action submitted a form.

        A tag name is a hint; the page event is the fact. A submit may keep the URL (SPA), may
        navigate (classic form), or may issue an XHR. All three are observed here, and the
        evidence survives the navigation because the network/navigation listeners live in Python.
        """
        evidence = {
            "url_before": str(getattr(page, "url", "") or "")[:2048],
            "navigated": False,
            "document_requests": 0,
            "submit_requests": 0,
            "submit_event": False,
            "submit_status": 0,
            "form_method": "",
            "form_action": "",
        }

        def _is_submit_request(request) -> bool:
            method = str(request.method or "").upper()
            if method not in {"POST", "PUT", "PATCH"}:
                return False
            headers = {str(k).lower(): str(v) for k, v in (request.headers or {}).items()}
            content_type = headers.get("content-type", "")
            return request.resource_type == "document" or "form" in content_type

        def on_request(request):
            try:
                if request.resource_type == "document":
                    evidence["document_requests"] += 1
                if _is_submit_request(request):
                    evidence["submit_requests"] += 1
            except Exception:
                pass

        def on_response(response):
            # The HTTP status of the submitted request separates "sent" from "accepted": a 4xx/5xx
            # is the application refusing the submission, not a successful result.
            try:
                if _is_submit_request(response.request):
                    evidence["submit_status"] = int(response.status)
            except Exception:
                pass

        def on_navigated(frame):
            try:
                if frame == page.main_frame and str(frame.url or "") != evidence["url_before"]:
                    evidence["navigated"] = True
            except Exception:
                pass

        with suppress(Exception):
            page.on("request", on_request)
            page.on("response", on_response)
            page.on("framenavigated", on_navigated)
            await page.evaluate(self.SUBMIT_HOOK_JS)

        def detach():
            with suppress(Exception):
                page.remove_listener("request", on_request)
                page.remove_listener("response", on_response)
                page.remove_listener("framenavigated", on_navigated)

        return evidence, detach

    async def _read_action_evidence(self, page, evidence: dict) -> dict:
        result = {key: value for key, value in (evidence or {}).items() if key != "url_before"}
        with suppress(Exception):
            hook = await page.evaluate("() => window.__canallaSubmit || null")
            if isinstance(hook, dict):
                result["submit_event"] = int(hook.get("count") or 0) > 0
                result["form_method"] = str(hook.get("method") or "")[:16]
                result["form_action"] = sanitized(str(hook.get("action") or ""), (), 300)
        return result

    def _frame_object(self, page, value):
        try:
            index = int(str(value))
        except (TypeError, ValueError):
            return None
        try:
            frames = [frame for frame in getattr(page, "frames", []) if frame is not page.main_frame]
        except Exception:
            return None
        return frames[index] if 0 <= index < len(frames) else None

    def _locator(self, session, args):
        if getattr(args, "frame", None) not in {None, ""}:
            frame = self._frame_object(session.page, args.frame)
            if frame is None:
                raise ToolError("invalid_arguments")
            return frame.locator(args.selector)
        return session.page.locator(args.selector)

    async def _frames(self, session, resolver=None):
        page = session.page
        try:
            descriptors = await page.evaluate(self.FRAMES_JS)
        except Exception:
            descriptors = []
        frames = []
        try:
            main = page.main_frame
            playwright_frames = [frame for frame in getattr(page, "frames", []) if frame is not main]
        except Exception:
            playwright_frames = []
        for index, descriptor in enumerate(descriptors[:8]):
            frame = playwright_frames[index] if index < len(playwright_frames) else None
            entry = {
                "index": index,
                **descriptor,
            }
            if frame is not None:
                try:
                    await validate_url(frame.url, resolver)
                    entry["url"] = frame.url
                except Exception:
                    pass
            frames.append(entry)
        return frames


def local_playwright_browsers() -> str:
    """The per-user Playwright browser cache a frozen sidecar must use.

    Playwright's Python transport forces `PLAYWRIGHT_BROWSERS_PATH=0` when `sys.frozen` is true
    (PyInstaller/Nuitka), which makes the driver look inside the sidecar's own `_internal` folder.
    The installed 1.2.15 build then failed every local browser call with `local_browser_failed`: an
    executable that does not exist inside the package. The standard per-user cache is where the
    browser actually lives, so set the variable before the driver starts (setdefault in the
    transport then leaves it alone).
    """
    existing = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if existing:
        return existing
    if not getattr(sys, "frozen", False):
        return ""
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if not local:
        return ""
    candidate = Path(local) / "ms-playwright"
    if candidate.is_dir():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(candidate)
        return str(candidate)
    return ""


class TinyFishBrowserProvider(ToolProvider[BrowserStartArgs | WebBrowserArgs]):
    def __init__(self, client=None, playwright_factory=None):
        self.client = client or get_tinyfish_client()
        self.playwright_factory = playwright_factory
        self.sessions = {}
        self.controller = BrowserController()
        self.locks = {}
        self.start_lock = asyncio.Lock()
        self.last_url = {}

    def owned(self, session_id, user_id):
        session = self.sessions.get(session_id)
        if not session or session.user_id != user_id:
            raise ToolError("not_found")
        if not session.active:
            raise ToolError("browser_stopped")
        return session

    async def execute(self, args, context):
        if isinstance(args, WebBrowserArgs):
            return await self.web_execute(args, context)
        async with self.start_lock:
            return await self.start(args, context)

    async def start(self, args: BrowserStartArgs, context):
        await validate_url(args.url, context.resolver)
        if any(s.active and s.user_id == context.user_id for s in self.sessions.values()):
            raise ToolError("browser_already_active")
        if not self.playwright_factory:
            from playwright.async_api import async_playwright

            factory = async_playwright
        else:
            factory = self.playwright_factory
        # A local Chromium is the fallback when no TinyFish key is configured (or explicitly
        # requested). It is the same controller, guards and typed actions; only the browser host
        # differs, so Browser Computer Use remains usable without paid browser minutes.
        configured = bool(self.client.settings.tinyfish_api_key.get_secret_value())
        logger.info(
            "browser start: local_env=%r configured=%s factory=%s",
            os.environ.get("ALEX_BROWSER_LOCAL"),
            configured,
            bool(self.playwright_factory),
        )
        if os.environ.get("ALEX_BROWSER_LOCAL") == "1" or (
            not configured and self.playwright_factory is None
        ):
            return await self._start_local(args, context, factory)
        price = self.client.settings.tinyfish_browser_minute_price
        seconds = min(
            context.settings.agent_max_runtime,
            context.settings.agent_run_budget / price * 60 if price else context.settings.agent_max_runtime,
        )
        if seconds < 5:
            raise ToolError("run_budget")
        # Start blank so the local controller installs network guards before any navigation.
        try:
            value = await self.client.request(
                "POST", BROWSER, body={"timeout_seconds": max(5, int(seconds))}, retry=False, timeout=60
            )
        except ToolError as error:
            # A supplier outage is not a reason to lose Browser Computer Use. The local Chromium
            # runs the same controller and guards; the model sees a working browser instead of
            # repeating a cloud call it cannot fix.
            if error.code in {"provider_unavailable", "provider_error", "tinyfish_unavailable"}:
                await context.progress(supplier_state="LOCAL_FALLBACK", supplier_stop_confirmed=True)
                return await self._start_local(args, context, factory)
            await context.progress(supplier_state="UNKNOWN", supplier_stop_confirmed=False)
            raise
        except asyncio.CancelledError:
            await context.progress(supplier_state="UNKNOWN", supplier_stop_confirmed=False)
            raise
        session_id, cdp_url, base_url = value.get("session_id"), value.get("cdp_url"), value.get("base_url")
        if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", session_id):
            raise ToolError("malformed_browser_session")
        playwright = browser = None
        attached = False
        try:
            if not isinstance(cdp_url, str) or urlsplit(cdp_url).scheme != "wss":
                raise ToolError("malformed_browser_session")
            await validate_url(cdp_url.replace("wss://", "https://", 1), context.resolver)
            # The supplier field is untyped JSON: an absent base_url is a malformed session,
            # not a supplier outage, so it must fail like the sibling session_id/cdp_url checks.
            if not isinstance(base_url, str):
                raise ToolError("malformed_browser_session")
            await validate_url(base_url, context.resolver)
            playwright = await factory().start()
            browser = await playwright.chromium.connect_over_cdp(cdp_url, timeout=30000)
            browser_context = await browser.new_context(service_workers="block", accept_downloads=False)
            session = BrowserSession(
                session_id,
                context.user_id,
                context.run_id,
                cdp_url,
                base_url,
                time.monotonic(),
                seconds,
                playwright,
                browser,
                None,
                task_id=getattr(context, "task_id", None),
                last_activity=time.monotonic(),
                context_obj=browser_context,
            )

            async def guard(route):
                # TinyFish CDP sessions are proxied. route.continue_ breaks the tunnel
                # (net::ERR_TUNNEL_CONNECTION_FAILED). Safe methods use fallback.
                try:
                    method = route.request.method
                    if method in {"GET", "HEAD", "OPTIONS"}:
                        await validate_url(route.request.url, context.resolver)
                        await route.fallback()
                        return
                    await validate_url(route.request.url, context.resolver)
                    if not session.active or not session.allow_write or session.write_budget <= 0:
                        raise ToolError("browser_write_not_confirmed")
                    session.write_budget -= 1
                    await route.fallback()
                except ToolError:
                    await route.abort()

            if self.playwright_factory is not None:
                await browser_context.route("**/*", guard)
                await browser_context.route_web_socket("**/*", lambda socket: socket.close())
            page = browser_context.pages[0] if browser_context.pages else await browser_context.new_page()
            session.page = page
            self.sessions[session_id] = session
            self.locks[session_id] = asyncio.Lock()
            try:
                await page.goto(args.url, wait_until="domcontentloaded", timeout=20000)
            except ToolError:
                raise
            except Exception:
                raise ToolError("browser_navigation_failed") from None
            await validate_url(page.url, context.resolver)
            session.task = asyncio.create_task(self.watchdog(session_id, context.user_id, seconds))
            attached = True
            await context.progress(
                event_kind="BROWSER_STARTED",
                session_id=session_id,
                supplier_state="RUNNING",
            )
            await context.progress(event_kind="BROWSER_CONNECTED", session_id=session_id)
            return ToolResult(
                text="Advanced browser session started.",
                provider_run_id=session_id,
                metadata={
                    "session_id": session_id,
                    "supplier_state": "RUNNING",
                    "started_by_alex": True,
                    "session_created": True,
                    "max_runtime_seconds": int(seconds),
                    "budget_enforcement": "local_soft",
                },
            )
        finally:
            if not attached:
                with anyio.CancelScope(shield=True):
                    if browser:
                        with suppress(Exception):
                            await browser.close()
                    if playwright:
                        with suppress(Exception):
                            await playwright.stop()
                    try:
                        terminated = await self.terminate_supplier(session_id)
                        await context.progress(
                            supplier_stop_confirmed=terminated,
                            supplier_state="TERMINATED" if terminated else "UNKNOWN",
                        )
                    finally:
                        self.sessions.pop(session_id, None)
                        self.locks.pop(session_id, None)

    async def _start_local(self, args: BrowserStartArgs, context, factory):
        playwright = browser = None
        attached = False
        session_id = "local-" + secrets.token_hex(8)
        seconds = float(BROWSER_SESSION_HARD_SECONDS)
        try:
            local_playwright_browsers()
            playwright = await factory().start()
            browser = await playwright.chromium.launch(
                headless=True, args=["--disable-dev-shm-usage", "--no-first-run"]
            )
            context_options = {
                "service_workers": "block",
                "accept_downloads": True,
                "ignore_https_errors": False,
            }
            # An owner-provided authorised session is loaded through Playwright's own storage-state
            # mechanism. The file is read by the browser, never by the model, never logged and
            # never copied into the workspace; no cookie or token is ever returned as tool text.
            storage_state = os.environ.get("ALEX_BROWSER_STORAGE_STATE", "").strip()
            if storage_state and os.path.isfile(storage_state):
                context_options["storage_state"] = storage_state
            browser_context = await browser.new_context(**context_options)
            page = await browser_context.new_page()
            session = BrowserSession(
                session_id,
                context.user_id,
                context.run_id,
                "",
                "",
                time.monotonic(),
                seconds,
                playwright,
                browser,
                page,
                task_id=getattr(context, "task_id", None),
                last_activity=time.monotonic(),
                supplier="local",
                context_obj=browser_context,
            )

            async def guard(route):
                # The local Chromium used to trust the page: a redirect, an iframe or a subresource
                # could reach a private address that the cloud route guard refuses. The same rule
                # now applies to *every* request the browser makes, including redirects and
                # subresources, so the protection does not depend on which host runs the browser.
                try:
                    await validate_url(route.request.url, context.resolver)
                    method = route.request.method
                    if method in {"GET", "HEAD", "OPTIONS"}:
                        await route.continue_()
                        return
                    if not session.active or not session.allow_write or session.write_budget <= 0:
                        raise ToolError("browser_write_not_confirmed")
                    session.write_budget -= 1
                    await route.continue_()
                except ToolError:
                    await route.abort()
                except Exception:
                    await route.abort()

            await browser_context.route("**/*", guard)
            await browser_context.route_web_socket("**/*", lambda socket: asyncio.ensure_future(socket.close()))
            self.sessions[session_id] = session
            self.locks[session_id] = asyncio.Lock()
            await page.goto(args.url, wait_until="domcontentloaded", timeout=20000)
            await validate_url(page.url, context.resolver)
            session.task = asyncio.create_task(self.watchdog(session_id, context.user_id, seconds))
            attached = True
            await context.progress(
                event_kind="BROWSER_STARTED",
                session_id=session_id,
                supplier_state="LOCAL",
            )
            return ToolResult(
                text="Local Chromium browser session started.",
                provider_run_id=session_id,
                metadata={
                    "session_id": session_id,
                    "supplier_state": "LOCAL",
                    "started_by_alex": True,
                    "session_created": True,
                    "max_runtime_seconds": int(seconds),
                    "budget_enforcement": "local",
                },
            )
        except ToolError:
            raise
        except Exception as error:
            logger.exception("local browser could not start")
            raise ToolError("local_browser_failed", f"{type(error).__name__}: {error}") from None
        finally:
            if not attached:
                with anyio.CancelScope(shield=True):
                    if browser:
                        with suppress(Exception):
                            await browser.close()
                    if playwright:
                        with suppress(Exception):
                            await playwright.stop()
                    self.sessions.pop(session_id, None)
                    self.locks.pop(session_id, None)

    async def terminate_supplier(self, session_id):
        if not self.client.settings.tinyfish_browser_delete_supported:
            return False
        for _ in range(3):
            try:
                value = await self.client.request(
                    "DELETE", BROWSER + "/" + quote(session_id, safe=""), timeout=10
                )
                if value.get("terminated") is True:
                    return True
            except ToolError:
                continue
        return False

    async def watchdog(self, session_id, owner, seconds):
        started = time.monotonic()
        idle = BROWSER_SESSION_IDLE_SECONDS
        ceiling = float(seconds)
        while True:
            await asyncio.sleep(5)
            session = self.sessions.get(session_id)
            if not session or not session.active:
                return
            now = time.monotonic()
            if now - started >= ceiling:
                break
            if now - (session.last_activity or session.started) > idle:
                break
        await self.stop(session_id, owner)

    async def stop(self, session_id, owner):
        session = self.sessions.get(session_id)
        if not session or session.user_id != owner:
            raise ToolError("not_found")
        session.active = False
        session.stopped = session.stopped or time.monotonic()
        if session.task and session.task is not asyncio.current_task():
            session.task.cancel()
        terminated = False
        with anyio.CancelScope(shield=True):
            with suppress(Exception):
                await session.browser.close()
            with suppress(Exception):
                await session.playwright.stop()
            if session.supplier == "tinyfish":
                terminated = await self.terminate_supplier(session_id)
            else:
                terminated = True
        duration = (session.stopped - session.started) if session.stopped else 0
        cost = duration / 60 * self.client.settings.tinyfish_browser_minute_price
        with suppress(Exception):
            with SessionLocal() as db:
                row = db.get(ToolRun, session.run_id)
                if row:
                    row.cost_estimate = Decimal(str(cost))
                    row.result_metadata = {
                        **row.result_metadata,
                        "supplier_stop_confirmed": terminated,
                        "supplier_state": "TERMINATED" if terminated else "UNKNOWN",
                        "local_controller_stopped": True,
                        "duration_seconds": duration,
                        "estimated_provider_cost": cost,
                    }
                    row.finished_at = now()
                    db.commit()
        session.image = None
        session.cdp_url = ""
        self.sessions.pop(session_id, None)
        self.locks.pop(session_id, None)
        return {
            "local_controller_stopped": True,
            "supplier_stop_confirmed": terminated,
            "supplier_state": "TERMINATED" if terminated else "UNKNOWN",
            "cost_estimate": cost,
            "duration_seconds": duration,
            "session_status": "CLOSED",
            "delete_attempted": True,
            "delete_status": "terminated" if terminated else "unknown",
            "registry_removed": True,
        }

    async def action(self, args, context):
        session = self.owned(args.session_id, context.user_id)
        async with self.locks[args.session_id]:
            try:
                text = await self.controller.execute(session, args, context.resolver)
                return ToolResult(
                    text=sanitized(text, context.secrets, 6000),
                    metadata={
                        "session_id": session.session_id,
                        "screenshot_available": args.action == "screenshot",
                    },
                )
            except asyncio.CancelledError:
                await self.stop(session.session_id, context.user_id)
                raise

    async def close_all(self):
        for session in list(self.sessions.values()):
            if session.active:
                await self.stop(session.session_id, session.user_id)

    def _owned_session(self, user_id):
        for session in self.sessions.values():
            if session.active and session.user_id == user_id:
                return session
        return None

    def _download_dir(self, context) -> str:
        workspace = getattr(context, "workspace", None)
        root = str(getattr(workspace, "primary_root", "") or "")
        if root and os.path.isdir(root):
            return os.path.join(root, "downloads")
        task_id = getattr(context, "task_id", None)
        if task_id:
            from ..local.scope import scratch_dir

            return os.path.join(scratch_dir(task_id), "downloads")
        return ""

    def _upload_path(self, context, value: str) -> str:
        from ..local.scope import within

        path = os.path.abspath(str(value))
        workspace = getattr(context, "workspace", None)
        roots = list(getattr(workspace, "allowed_roots", []) or [])
        if not within(path, roots):
            raise ToolError("workspace_scope")
        if not os.path.isfile(path):
            raise ToolError("file_not_found")
        return path

    async def _snapshot(self, session, resolver=None):
        page = session.page
        current = page.url
        try:
            await validate_url(current, resolver)
        except ToolError:
            current = ""
        title = sanitized(await page.title(), (), 400)
        text = sanitized(await page.locator("body").inner_text(timeout=5000), (), 6000) if current else ""
        # A navigation or hydration can replace the DOM between count() and nth().
        # Capture the href, label and index in one browser turn.
        anchors = await page.locator("a[href]").evaluate_all(
            """nodes => nodes.slice(0, 120).map(node =>
                [(node.getAttribute('href') || '').slice(0, 4096), (node.innerText || '').slice(0, 500)])"""
        ) if current else []
        docs, other = [], []
        for index, (raw, label) in enumerate(anchors):
            if len(raw) >= 4096:
                continue
            label = sanitized(label, (), 120)
            item = normalize_browser_link(current, raw, label, index, "L0")
            if not item:
                continue
            try:
                await validate_url(item["resolved_url"], resolver)
            except ToolError:
                continue
            (docs if looks_like_docs_target(item["text"], item["url"], item["raw_href"]) else other).append(
                item
            )
            if len(docs) + len(other) >= 80:
                break
        ranked = docs + other[: max(0, 32 - len(docs))]
        links = []
        for item in ranked:
            item = {**item, "id": f"L{len(links) + 1}"}
            links.append(item)
        session.links = links
        session.last_activity = time.monotonic()
        session.task_state = BrowserTaskState(
            session_id=session.session_id,
            current_url=current,
            current_title=title,
            available_links=self._public_links(links),
            navigation_history=[
                *(getattr(getattr(session, "task_state", None), "navigation_history", None) or []),
                current,
            ]
            if current
            else list(getattr(getattr(session, "task_state", None), "navigation_history", None) or []),
        )
        return title, text, links, current

    def _public_links(self, links):
        return [{key: value for key, value in item.items() if key != "index"} for item in links or []]

    def _source(self, url, title, text, links, session_id):
        return {
            "url": url,
            "final_url": url,
            "title": title,
            "excerpt": text,
            "retrieval": "browser",
            "rendered": True,
            "links": self._public_links(links),
            "browser_session_id": session_id,
        }

    def _result_meta(self, session, extra=None, *, status="READY", error_code=None):
        payload = {
            "session_id": session.session_id if session else "",
            "session_status": status,
            "error_code": error_code,
        }
        if extra:
            payload.update(extra)
        return {key: value for key, value in payload.items() if value is not None}

    async def web_execute(self, args: WebBrowserArgs, context):
        if args.operation == "open":
            if not args.url:
                raise ToolError("invalid_arguments")
            self.last_url[context.user_id] = args.url
            existing = self._owned_session(context.user_id)
            if existing:
                async with self.locks[existing.session_id]:
                    text = await self.controller.execute(
                        existing,
                        BrowserReadArgs(session_id=existing.session_id, action="navigate", url=args.url),
                        context.resolver,
                    )
                    title, snapshot, links, url = await self._snapshot(existing, context.resolver)
                    return ToolResult(
                        text=sanitized(f"{title}\n{snapshot}", context.secrets, 6000),
                        sources=[self._source(url, title, snapshot, links, existing.session_id)],
                        provider_run_id=existing.session_id,
                        metadata=self._result_meta(
                            existing,
                            {
                                "links": self._public_links(links)[:32],
                                "current_url": url,
                                "title": title,
                                "page_text_excerpt": snapshot[:1500],
                                "navigation_history": [url] if url else [],
                            },
                        ),
                    )
            started = await self.execute(BrowserStartArgs(url=args.url), context)
            session = self.owned(started.metadata["session_id"], context.user_id)
            title, snapshot, links, url = await self._snapshot(session, context.resolver)
            return ToolResult(
                text=sanitized(f"{title}\n{snapshot}", context.secrets, 6000),
                sources=[self._source(url, title, snapshot, links, session.session_id)],
                provider_run_id=session.session_id,
                metadata=self._result_meta(
                    session,
                    {
                        **started.metadata,
                        "links": self._public_links(links)[:32],
                        "started_by_alex": True,
                        "current_url": url,
                        "title": title,
                        "page_text_excerpt": snapshot[:1500],
                        "navigation_history": [url] if url else [],
                    },
                ),
            )
        if args.operation == "close":
            session = self._owned_session(context.user_id)
            if not session:
                raise ToolError("not_found")
            stopped = await self.stop(session.session_id, context.user_id)
            return ToolResult(
                text="Browser session closed.",
                metadata={**stopped, "session_status": "CLOSED", "error_code": None},
            )
        session = self._owned_session(context.user_id)
        if not session:
            # The watchdog may have closed an idle session while the model was still working.
            # Re-open the last page once instead of making the model understand `not_found`.
            last = self.last_url.get(context.user_id)
            if last and args.operation not in {"close"}:
                await self.web_execute(WebBrowserArgs(operation="open", url=last), context)
                session = self._owned_session(context.user_id)
            if not session:
                raise ToolError("browser_session_lost")
        async with self.locks[session.session_id]:
            if args.operation == "tabs":
                pages = list(getattr(session.context_obj, "pages", None) or [session.page])
                items = []
                for index, item in enumerate(pages):
                    try:
                        await validate_url(item.url, context.resolver)
                    except ToolError:
                        continue
                    items.append(
                        {
                            "index": index,
                            "url": item.url,
                            "title": sanitized(await item.title(), (), 200),
                            "active": item == session.page,
                        }
                    )
                return ToolResult(
                    text=json.dumps(items, ensure_ascii=False),
                    metadata=self._result_meta(
                        session, {"current_url": session.page.url, "tabs": items}
                    ),
                )
            if args.operation == "tab":
                pages = list(getattr(session.context_obj, "pages", None) or [session.page])
                index = int(args.amount)
                if index < 0 or index >= len(pages):
                    raise ToolError("invalid_arguments")
                session.page = pages[index]
                session.last_activity = time.monotonic()
                await validate_url(session.page.url, context.resolver)
                title, page_text, links, url = await self._snapshot(session, context.resolver)
                return ToolResult(
                    text=sanitized(f"{title}\n{page_text}", context.secrets, 8000),
                    sources=[self._source(url, title, page_text, links, session.session_id)],
                    provider_run_id=session.session_id,
                    metadata=self._result_meta(
                        session, {"current_url": url, "title": title, "page_text_excerpt": page_text[:1500]}
                    ),
                )
            if args.operation == "snapshot" and args.frame not in {None, ""}:
                read = BrowserReadArgs(
                    session_id=session.session_id, action="snapshot", frame=args.frame
                )
                text = await self.controller.execute(session, read, context.resolver)
                return ToolResult(
                    text=sanitized(text, context.secrets, 12000),
                    provider_run_id=session.session_id,
                    metadata=self._result_meta(session, {"current_url": session.page.url}),
                )
            if args.operation in {"snapshot", "scroll"}:
                read = BrowserReadArgs(
                    session_id=session.session_id,
                    action="snapshot" if args.operation == "snapshot" else "scroll",
                    amount=args.amount,
                )
                text = await self.controller.execute(session, read, context.resolver)
                title, page_text, links, url = await self._snapshot(session, context.resolver)
                return ToolResult(
                    text=sanitized(text, context.secrets, 12000),
                    sources=[self._source(url, title, page_text, links, session.session_id)],
                    provider_run_id=session.session_id,
                    metadata=self._result_meta(
                        session,
                        {
                            "links": self._public_links(links)[:32],
                            "current_url": url,
                            "title": title,
                            "page_text_excerpt": page_text[:1500],
                        },
                    ),
                )
            if args.operation in {"type", "select", "press", "click", "download", "upload"} and args.selector:
                if args.operation in {"download", "upload"} and session.supplier != "local":
                    raise ToolError("local_browser_required")
                path = args.path
                if args.operation == "upload":
                    if not path:
                        raise ToolError("invalid_arguments")
                    path = self._upload_path(context, path)
                write = BrowserWriteArgs(
                    session_id=session.session_id,
                    # The `in {...}` above is the runtime guard; the cast is the same fact for the
                    # type checker, which does not narrow a `Literal` through a set membership.
                    action=cast(
                        Literal["click", "type", "press", "select", "download", "upload"],
                        args.operation,
                    ),
                    selector=args.selector,
                    text=args.text or "",
                    frame=args.frame,
                    path=path,
                )
                download_dir = self._download_dir(context) if args.operation == "download" else None
                text = await self.controller.execute(
                    session, write, context.resolver, download_dir=download_dir
                )
                title, page_text, links, url = await self._snapshot(session, context.resolver)
                extra = {
                    "links": self._public_links(links)[:32],
                    "current_url": url,
                    "title": title,
                    "page_text_excerpt": page_text[:1500],
                }
                # A write is only proven by the *current* state it leaves behind. Record a
                # compact snapshot with the result so the controller does not have to trust the
                # attempt or wait for a second model turn to inspect it.
                try:
                    observed = await self.controller.execute(
                        session,
                        BrowserReadArgs(session_id=session.session_id, action="snapshot"),
                        context.resolver,
                    )
                    parsed = json.loads(observed)
                    if isinstance(parsed, dict) and isinstance(parsed.get("elements"), list):
                        extra["elements"] = parsed["elements"]
                except Exception:
                    pass
                if args.operation in {"click", "press"}:
                    # Enter can submit a form; the page event is the evidence for either verb.
                    extra.update(getattr(session, "last_click", {}) or {})
                if args.operation == "download":
                    try:
                        extra["download_path"] = json.loads(text).get("saved_to") or ""
                    except (TypeError, ValueError):
                        extra["download_path"] = ""
                return ToolResult(
                    text=sanitized(f"{text}\n{page_text}", context.secrets, 8000),
                    sources=[self._source(url, title, page_text, links, session.session_id)],
                    provider_run_id=session.session_id,
                    metadata=self._result_meta(session, extra),
                )
            method, target = "click", ""
            if args.operation == "wait":
                await asyncio.sleep(args.seconds)
            elif args.operation == "back":
                await session.page.go_back(wait_until="domcontentloaded", timeout=20000)
            elif args.operation == "click":
                token = (args.link_id or "").upper()
                match = next((item for item in session.links or [] if item.get("id") == token), None)
                if not match:
                    raise ToolError("invalid_arguments")
                target = (
                    match.get("resolved_url")
                    or match.get("url")
                    or absolute_http_url(session.page.url, match.get("raw_href") or match.get("href") or "")
                )
                if not target:
                    raise ToolError("invalid_arguments")
                await validate_url(target, context.resolver)
                session.allow_write = True
                session.write_budget = 1
                try:
                    try:
                        anchor = session.page.locator("a[href]").nth(int(match.get("index", 0)))
                        href = await anchor.get_attribute("href", timeout=2000)
                        if absolute_http_url(session.page.url, href or "") != target:
                            method = "goto"
                            await session.page.goto(target, wait_until="domcontentloaded", timeout=20000)
                        else:
                            await anchor.click(timeout=10000)
                    except Exception:
                        method = "goto"
                        await session.page.goto(target, wait_until="domcontentloaded", timeout=20000)
                finally:
                    session.allow_write = False
                    session.write_budget = 0
            title, snapshot, links, url = await self._snapshot(session, context.resolver)
            if url:
                self.last_url[context.user_id] = url
            text = snapshot if args.operation != "links" else json.dumps(links, ensure_ascii=False)
            extra = {
                "links": self._public_links(links)[:32],
                "current_url": url,
                "title": title,
                "page_text_excerpt": snapshot[:1500],
                "navigation_history": list(
                    getattr(getattr(session, "task_state", None), "navigation_history", None) or [url]
                ),
            }
            if args.operation == "click":
                extra.update(
                    {
                        "navigation_method": method,
                        "requested_url": target,
                        "final_url": url,
                    }
                )
            return ToolResult(
                text=sanitized(text, context.secrets, 6000),
                sources=[self._source(url, title, snapshot, links, session.session_id)],
                provider_run_id=session.session_id,
                metadata=self._result_meta(session, extra),
            )


class BrowserActionProvider(ToolProvider[BrowserReadArgs | BrowserWriteArgs]):
    def __init__(self, browser):
        self.browser = browser

    async def preview(self, args, context):
        session = self.browser.owned(args.session_id, context.user_id)
        target = {"url": session.page.url, "selector": args.selector, "action": args.action}
        if isinstance(args, BrowserWriteArgs):
            locator = session.page.locator(args.selector).first
            target["label"] = sanitized(await locator.inner_text(timeout=5000), context.secrets, 200)
            target["href"] = await locator.get_attribute("href")
            target["type"] = await locator.get_attribute("type")
        context.action_fingerprint = digest(target)
        return {"site": urlsplit(session.page.url).netloc, "target": target.get("label", args.selector)}

    async def execute(self, args, context):
        expected = context.action_fingerprint
        await self.preview(args, context)
        if expected != context.action_fingerprint:
            raise ToolError("browser_target_changed")
        return await self.browser.action(args, context)
