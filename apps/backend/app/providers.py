import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, AsyncIterator

import httpx

from .config import Settings
from .tools.local.plan import looks_like_autonomous, needs_research
from .tools.local.workspace import looks_like_coding
from .tools.tor.browser import browser_target_from_prompt, looks_like_tor_browser
from .tools.tor.router import classify_tor
from .tools.web_router import classify_web

logger = logging.getLogger(__name__)

# A planner turn must be able to carry a real code change, not just a tool name. 1200 tokens cut a
# normal source file off mid-JSON, and the model then saw `invalid_arguments` with no way to know
# why. The bound is clamped to the served window so a long conversation never overflows it.
PLANNER_MAX_TOKENS = 2048
PLANNER_MIN_TOKENS = 512


async def _first_line(
    iterator: AsyncIterator[str],
    *,
    first_line_seconds: float,
    stall_seconds: float,
    what: str,
    started_at: float,
) -> str:
    """The first event, with one bounded allowance for a cold prefill.

    A warm start delivers the first event 0.5-5.5 s after the headers, so the initial budget
    still catches the lost-response class quickly. A model that has just become ready is alive
    but still prefilling: it produces no bytes for tens of seconds. Because nothing was produced,
    waiting once more on the *same* request cannot replay anything, and the second wait is bounded
    by the stall budget instead of the transport read budget.
    """
    # The pending read is shielded: cancelling the *wait* must not close the async generator, or
    # the extension would have nothing left to wait on and the cold request would be lost.
    pending = asyncio.ensure_future(iterator.__anext__())
    try:
        try:
            return await asyncio.wait_for(asyncio.shield(pending), timeout=max(0.001, first_line_seconds))
        except TimeoutError:
            logger.warning(
                "llm_stream_first_line_timeout what=%s elapsed_ms=%d timeout_s=%s stage=initial",
                what,
                int((time.monotonic() - started_at) * 1000),
                first_line_seconds,
            )
        try:
            return await asyncio.wait_for(asyncio.shield(pending), timeout=max(0.001, stall_seconds))
        except TimeoutError:
            logger.warning(
                "llm_stream_first_line_timeout what=%s elapsed_ms=%d timeout_s=%s stage=extended",
                what,
                int((time.monotonic() - started_at) * 1000),
                stall_seconds,
            )
            raise LLMError("llm_timeout") from None
    finally:
        if not pending.done():
            pending.cancel()


async def iter_stream_lines(
    lines: AsyncIterator[str],
    *,
    stall_seconds: float,
    what: str,
    slow_gap_seconds: float = 5.0,
    first_line_seconds: float | None = None,
) -> AsyncGenerator[str, None]:
    """Yield SSE lines and turn a silent stream into a typed stall.

    The first line may legitimately take longer than a later one: the Gateway admits the
    request and the model may still be prefilling. ``first_line_seconds`` bounds only that
    wait *after* the response headers arrived; measured warm starts deliver the first event
    0.5-5.5 s after the headers, so a much longer silence means the bytes never left the
    Gateway (the 25 Oct lost-response class) and holding the turn for the full transport
    read budget wastes most of a scenario. When the argument is ``None`` the first line
    keeps the transport read budget, which is what direct llama.cpp mode wants.

    Once an event has arrived, a gap longer than ``stall_seconds`` means no further chunk is
    coming; waiting for the full read budget would look like a dead provider instead of a
    stalled stream. A first-line timeout raises ``llm_timeout`` (nothing was produced, so one
    retry is safe) while a mid-stream stall raises ``llm_stalled`` (partial output exists and
    must never be replayed).

    Every gap above ``slow_gap_seconds`` is logged with the request id, the line index and
    the silence duration. Those lines are what separates "the upstream stopped sending"
    from "the client stopped reading" when the next stall is investigated.
    """
    iterator = lines.__aiter__()
    started_at = time.monotonic()
    last_at = started_at
    first_line_at: float | None = None
    count = 0
    while True:
        try:
            if count == 0 and first_line_seconds is not None:
                line = await _first_line(
                    iterator,
                    first_line_seconds=first_line_seconds,
                    stall_seconds=stall_seconds,
                    what=what,
                    started_at=started_at,
                )
            elif count == 0:
                line = await iterator.__anext__()
            else:
                line = await asyncio.wait_for(iterator.__anext__(), timeout=max(0.001, stall_seconds))
        except StopAsyncIteration:
            return
        except TimeoutError:
            now_at = time.monotonic()
            logger.warning(
                "llm_stream_stalled what=%s lines=%d elapsed_ms=%d silent_ms=%d timeout_s=%s "
                "first_line_ms=%s",
                what,
                count,
                int((now_at - started_at) * 1000),
                int((now_at - last_at) * 1000),
                stall_seconds,
                "none" if first_line_at is None else int((first_line_at - started_at) * 1000),
            )
            raise LLMError("llm_stalled") from None
        now_at = time.monotonic()
        if first_line_at is None:
            first_line_at = now_at
        gap = now_at - last_at
        if count and gap >= slow_gap_seconds:
            logger.warning(
                "llm_stream_gap what=%s after_line=%d gap_ms=%d elapsed_ms=%d chars=%d",
                what,
                count,
                int(gap * 1000),
                int((now_at - started_at) * 1000),
                len(line or ""),
            )
        count += 1
        last_at = now_at
        yield line


def _mock_tool_call(name, args, call_id):
    return {
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
            }
        ]
    }


def _mock_coding_plan(prompt, previous, names, policy):
    if not looks_like_coding(prompt) and not looks_like_autonomous(prompt):
        return None
    if "list_directory" not in names and "read_file" not in names:
        return None
    mode = "auto"
    if "Web mode=on" in policy:
        mode = "on"
    elif "Web mode=off" in policy:
        mode = "off"
    web_needed = needs_research(prompt) or classify_web(prompt, mode).required
    done = []
    last = {}
    for message in previous:
        try:
            last = json.loads(message.get("content") or "{}")
        except (ValueError, TypeError):
            last = {}
        done.append(last.get("tool") or ("web" if last.get("sources") else "other"))
    if web_needed:
        if not any(item in done for item in ("web_search", "web_fetch", "web")):
            return None
        if "web_search" in done and "web_fetch" not in done:
            return None
    root = "C:\\AlexWorkspace"
    match = re.search(r"CodingWorkspace root=([^;]+)", policy or "")
    if match and match.group(1).strip() and match.group(1).strip() != "(not set)":
        root = match.group(1).strip()
    if "list_directory" in names and "list_directory" not in done:
        return _mock_tool_call("list_directory", {"path": root, "purpose": "Inspect project"}, "mock-list")
    if "git_status" in names and "git_status" not in done:
        return _mock_tool_call("git_status", {"cwd": root, "purpose": "Inspect git"}, "mock-git")
    if "run_python" in names and "run_python" not in done:
        return _mock_tool_call(
            "run_python",
            {"argv": ["-m", "pytest", "-q"], "cwd": root, "purpose": "Run baseline tests"},
            "mock-pytest",
        )
    if last.get("metadata", {}).get("exit_code") not in (None, 0) or last.get("failures"):
        text = str(last.get("text") or "")
        path_match = re.search(r"([\w./\\-]+\.py)", text)
        rel = path_match.group(1) if path_match else "app.py"
        target = rel if ":" in rel or rel.startswith("\\") or rel.startswith("/") else str(Pathish(root, rel))
        if "read_file" in names and done.count("read_file") < 3:
            return _mock_tool_call(
                "read_file", {"path": target, "purpose": "Read failing source"}, "mock-read-fail"
            )
    if "git_diff" in names and "git_diff" not in done and last.get("metadata", {}).get("exit_code") == 0:
        return _mock_tool_call("git_diff", {"cwd": root, "purpose": "Review diff"}, "mock-diff")
    return {"tool_calls": []}


def Pathish(root, rel):
    return root.rstrip("\\/") + "\\" + rel.replace("/", "\\").lstrip("\\")


class LLMProvider(ABC):
    supports_tools = False
    # Provenance is opt-in: an adapter that does not declare itself live is recorded as `unknown`
    # and never counts as a real model in an acceptance trace.
    provenance_name = "unknown"
    live_model = False

    async def plan_tools(self, messages, tools, usage) -> dict:
        raise LLMError("tools_unsupported")

    @abstractmethod
    def stream_chat(self, messages: list[dict[str, str]]) -> AsyncGenerator[str, None]: ...

    async def chat(self, messages: list[dict[str, str]]) -> str:
        return "".join([part async for part in self.stream_chat(messages)])

    async def stream_with_usage(self, messages, usage):
        iterator = self.stream_chat(messages)
        try:
            async for part in iterator:
                yield part
        finally:
            await iterator.aclose()

    @abstractmethod
    async def health(self) -> bool: ...


class MockLLMProvider(LLMProvider):
    supports_tools = True
    provenance_name = "mock"
    live_model = False

    async def plan_tools(self, messages, tools, usage):
        # Deterministic mock-only planner. Production decisions come from llama.cpp.
        prompt = next((m.get("content", "") for m in reversed(messages) if m["role"] == "user"), "")
        previous = [m for m in messages if m["role"] == "tool"]
        names = {item.get("function", {}).get("name") for item in tools if isinstance(item, dict)}
        policy = str(messages[0].get("content", "")) if messages else ""
        coding_plan = _mock_coding_plan(prompt, previous, names, policy)
        if coding_plan is not None:
            return coding_plan
        if "tor_browser" in names and looks_like_tor_browser(prompt) and not previous:
            url = browser_target_from_prompt(prompt) or "https://check.torproject.org/"
            return {
                "tool_calls": [
                    {
                        "id": "mock-tor-browser-open",
                        "type": "function",
                        "function": {
                            "name": "tor_browser",
                            "arguments": json.dumps(
                                {"operation": "open", "url": url, "wait_ms": 500},
                                ensure_ascii=False,
                            ),
                        },
                    }
                ]
            }
        if previous:
            last = json.loads(previous[-1]["content"])
            if "tor_browser" in names and (
                last.get("needs_browser")
                or last.get("retrieval") == "browser"
                or any(item.get("needs_browser") for item in last.get("sources") or [])
                or looks_like_tor_browser(prompt)
            ):
                links = last.get("links") or []
                token = next(
                    (
                        str(item.get("id") or "")
                        for item in links
                        if str(item.get("id") or "").upper().startswith("L")
                    ),
                    "",
                )
                if token and last.get("retrieval") == "browser" and len(previous) == 1:
                    return {
                        "tool_calls": [
                            {
                                "id": "mock-tor-browser-click",
                                "type": "function",
                                "function": {
                                    "name": "tor_browser",
                                    "arguments": json.dumps({"operation": "click", "link_id": token}),
                                },
                            }
                        ]
                    }
                url = (last.get("sources") or [{}])[0].get("final_url") or (last.get("sources") or [{}])[
                    0
                ].get("url")
                if url and last.get("retrieval") != "browser":
                    return {
                        "tool_calls": [
                            {
                                "id": "mock-tor-browser",
                                "type": "function",
                                "function": {
                                    "name": "tor_browser",
                                    "arguments": json.dumps(
                                        {"operation": "open", "url": url, "wait_ms": 500}
                                    ),
                                },
                            }
                        ]
                    }
            if (
                len(previous) == 1
                and last.get("sources")
                and not last.get("error")
                and last.get("retrieval") != "browser"
            ):
                url = last["sources"][0].get("final_url")
                fetch_name = "tor_fetch" if "tor_fetch" in names else "web_fetch"
                if last.get("origin") == "server_policy" and "tor_fetch" in names:
                    fetch_name = "tor_fetch"
                if (url or "").endswith(".onion") or ".onion/" in (url or ""):
                    fetch_name = "tor_fetch" if "tor_fetch" in names else fetch_name
                return {
                    "tool_calls": [
                        {
                            "id": "mock-fetch",
                            "type": "function",
                            "function": {
                                "name": fetch_name,
                                "arguments": json.dumps({"urls": [url], "fresh": True}),
                            },
                        }
                    ]
                }
            if (
                len(previous) == 2
                and "tor_fetch" in names
                and last.get("links")
                and any(item.get("is_onion") for item in last.get("links") or [])
            ):
                onion = next(item["url"] for item in last["links"] if item.get("is_onion"))
                return {
                    "tool_calls": [
                        {
                            "id": "mock-tor-follow",
                            "type": "function",
                            "function": {
                                "name": "tor_fetch",
                                "arguments": json.dumps({"urls": [onion], "fresh": True}),
                            },
                        }
                    ]
                }
            return {"tool_calls": []}
        mode = "auto"
        if "Web mode=on" in policy:
            mode = "on"
        elif "Web mode=off" in policy:
            mode = "off"
        tor_mode = "off"
        if "tor_mode=on" in policy:
            tor_mode = "on"
        elif "tor_mode=auto" in policy:
            tor_mode = "auto"
        if "tor_mode=off" in policy:
            tor_mode = "off"
        elif "tor_enabled=True" in policy:
            tor_mode = "auto"
        tor_intent = classify_tor(prompt, tor_mode)
        if "Previously seen Tor URLs" in policy and "tor_fetch" in names:
            seen = [
                item.rstrip(".;")
                for item in re.findall(
                    r"https?://[^\s;]+",
                    policy.split("Previously seen Tor URLs:", 1)[-1],
                )
                if ".onion" in item
            ]
            if seen:
                return {
                    "tool_calls": [
                        {
                            "id": "mock-tor-continue",
                            "type": "function",
                            "function": {
                                "name": "tor_fetch",
                                "arguments": json.dumps({"urls": seen[:1], "fresh": True}),
                            },
                        }
                    ]
                }
        if tor_intent.required and "tor_search" in names:
            return {
                "tool_calls": [
                    {
                        "id": "mock-tor",
                        "type": "function",
                        "function": {
                            "name": "tor_search",
                            "arguments": json.dumps({"query": tor_intent.query}, ensure_ascii=False),
                        },
                    }
                ]
            }
        intent = classify_web(prompt, mode)
        if not intent.required:
            return {"tool_calls": []}
        urls = re.findall(r"https?://[^\s<>]+", prompt)
        name, args = (
            ("web_fetch", {"urls": urls[:1], "fresh": intent.fresh})
            if urls
            else (
                "web_search",
                {"query": intent.query},
            )
        )
        return {
            "tool_calls": [
                {
                    "id": "mock-web",
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": json.dumps(args, ensure_ascii=False),
                    },
                }
            ]
        }

    def __init__(self, delay: float = 0.035):
        self.delay = delay

    async def health(self):
        return True

    async def stream_chat(self, messages):
        prompt = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "Hello")
        response = (
            "Это **Canalla LLM**, демонстрационный ответ mock-провайдера.\n\n"
            f"Вы написали: {prompt}\n\n"
            "Авторизация, история и потоковая передача уже работают без GPU. "
            "Этот ответ генерируется локальным шаблоном, а не языковой моделью.\n\n"
            "Пример кода:\n\n```python\ndef greet(name: str) -> str:\n"
            '    return f"Hello, {name}!"\n\nprint(greet("Canalla LLM"))\n```\n'
        )
        if any(m["content"].startswith("[Untrusted reference material — documents:") for m in messages):
            response += "\nВ запрос передан контекст документов. Это проверка доставки контекста; mock не делает выводы по источникам.\n"
        for message in messages:
            if message.get("content", "").startswith("[Untrusted reference material — web/tools]"):
                labels = sorted(set(re.findall(r"\[(?:W|T)\d+\]", message["content"])))
                response += "\nWeb-контекст передан mock-провайдеру: " + " ".join(labels) + ".\n"
        for start in range(0, len(response), 7):
            await asyncio.sleep(self.delay)
            yield response[start : start + 7]


class LlamaCppProvider(LLMProvider):
    """Backend-only adapter. base_url points to the server root or its /v1 path."""

    supports_tools = True
    provenance_name = "llamacpp"
    live_model = True

    # `/health` is the desktop's liveness probe, with a 400 ms budget. A model endpoint that is
    # loading answers `/v1/models` in seconds, so awaiting readiness there made the supervisor time
    # out, kill a serving backend and start another — a ~50 s restart loop while a Pod was live.
    # Readiness is therefore served from a cache refreshed in the background, never awaited.
    READY_TTL_SECONDS = 2.0

    def _request_chars(self, messages, tools=None) -> int:
        """The characters the server will actually receive for this request."""
        chars = 0
        for message in messages or []:
            if not isinstance(message, dict):
                continue
            chars += len(str(message.get("content") or ""))
            for call in message.get("tool_calls") or []:
                chars += len(str(call))
        if tools:
            chars += len(json.dumps(tools, ensure_ascii=False))
        return chars

    def estimate_prompt_tokens(self, messages, tools=None) -> int:
        """A conservative size for the *whole* request, not just the visible transcript.

        The planner used to size `planning[2:]` and ignore the system prompt and the tool schema,
        so a request that llama.cpp refused looked small to the product. Tool schemas are a large
        constant that was never counted. `chars // 3` stays a labelled estimate; the last real
        `prompt_tokens` calibrates it by the measured token/character ratio of that same request.

        The previous request's absolute token count is *not* used as a floor. It stayed large after
        a compaction, so the product kept believing the shrunken transcript still overflowed and
        could compact again or refuse to proceed.
        """
        chars = self._request_chars(messages, tools)
        observed = int(getattr(self, "_last_prompt_tokens", 0) or 0)
        observed_chars = int(getattr(self, "_last_prompt_chars", 0) or 0)
        if observed and observed_chars > 0:
            # 5 % headroom: token boundaries do not scale exactly with characters.
            calibrated = int(chars * (observed / observed_chars) * 1.05) + 1
            return max(chars // 3, calibrated)
        # Uncalibrated: nothing has told us this deployment's real ratio yet. `chars // 3` is the
        # ratio of plain English prose and it is *optimistic* for JSON, XML tool schemas and
        # Russian text, which is most of a planner request. The first planner call of a task was
        # measured at 33014 tokens against a 32768 window while this function said it fit, and a
        # 400 is a whole paid turn. Until one real `prompt_tokens` arrives, assume 2 characters per
        # token: an over-estimate costs one early compaction, an under-estimate costs the turn.
        return max(chars // 2, observed)

    def planned_tokens(self, messages, tools=None, reserve: int = PLANNER_MAX_TOKENS) -> int:
        """The estimate plus the generation reserve, which is what the server will actually need."""
        return self.estimate_prompt_tokens(messages, tools) + reserve

    def fits(self, messages, tools=None, reserve: int = PLANNER_MAX_TOKENS) -> bool:
        """Whether the request plus its generation reserve still fits the served window."""
        return self.planned_tokens(messages, tools, reserve) < self.context_window

    def _planner_tokens(self, messages) -> int:
        """How much room a tool call may use without pushing the request past the served window."""
        estimate = self.estimate_prompt_tokens(messages)
        room = self.context_window - estimate - 512
        return max(PLANNER_MIN_TOKENS, min(PLANNER_MAX_TOKENS, room))

    def _chat_payload(self, messages, **extra):
        payload = {
            "model": self.model,
            "messages": messages,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        payload.update(extra)
        return payload

    def _tool_error_code(self, status: int, body: str) -> str:
        """Name a planner failure for what it is.

        Every 400 used to become `tools_unsupported`, so a prompt that had simply outgrown the
        served window was reported as "the model rejected tool calling" — and the halt message
        went on to claim no tool had run, while the journal held thirty-four executed calls.
        """
        lowered = (body or "").lower()
        if any(
            marker in lowered
            for marker in (
                "exceed_context_size",
                "exceeds the available context size",
                "context length",
                "too many tokens",
                "prompt is too long",
            )
        ):
            return "prompt_too_long"
        if status == 413:
            return "prompt_too_long"
        return "tools_unsupported" if status == 400 else "llm_unavailable"

    async def plan_tools(self, messages, tools, usage):
        if not self.fits(messages, tools):
            # Refuse locally what the endpoint would refuse with a 400. The caller's
            # `prompt_too_long` recovery (forced compaction, then a named diagnostic) is the same,
            # but this costs nothing and is measured against the same window the server enforces.
            # Repeating an over-window payload at full price was a measured defect: 33014 tokens
            # against a 32768 window, twice in one task.
            logger.warning(
                "plan_refused_locally estimated_tokens=%s window=%s",
                self.estimate_prompt_tokens(messages, tools),
                self.context_window,
            )
            raise LLMError("prompt_too_long")
        request_id = uuid.uuid4().hex
        started = time.monotonic()
        sent_chars = self._request_chars(messages, tools)
        try:
            async with self.client(httpx.Timeout(90, connect=10)) as client:
                response = await client.post(
                    self.endpoint() + "/chat/completions",
                    json=self._chat_payload(
                        messages,
                        stream=False,
                        tools=tools,
                        tool_choice="auto",
                        max_tokens=self._planner_tokens(messages),
                    ),
                )
                if not response.is_success:
                    body = " ".join(response.text[:300].split())
                    logger.warning("model_plan_failed status=%s body=%s", response.status_code, body)
                    raise LLMError(self._tool_error_code(response.status_code, response.text))
                if len(response.content) > 256000:
                    raise LLMError("malformed_response")
                value = response.json()
                choice = value["choices"][0]
                message = choice["message"]
                if not isinstance(message, dict) or not isinstance(message.get("tool_calls", []), list):
                    raise LLMError("malformed_response")
                # The model also answers with its own XML dialect, which the server delivers as
                # plain content. Without this the loop saw zero tool calls, treated the markup as
                # the answer and ended `tests_not_verified` while the model had done as asked.
                if not message.get("tool_calls"):
                    from .tools.native_calls import (
                        parse_native_tool_calls,
                        strip_native_tool_calls,
                    )

                    native = parse_native_tool_calls(str(message.get("content") or ""))
                    if native:
                        message = {
                            **message,
                            "tool_calls": native,
                            "content": strip_native_tool_calls(str(message.get("content") or "")),
                        }
                        logger.info("model_native_tool_calls parsed=%s", len(native))
                usage["_planner_calls"] = usage.get("_planner_calls", 0) + 1
                finish_reason = str(choice.get("finish_reason") or "")
                reported = value.get("usage") or {}
                call_limits: dict = {}
                for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    count = reported.get(key)
                    if isinstance(count, int) and count >= 0:
                        usage[key] = usage.get(key, 0) + count
                        call_limits[key] = count
                        if key == "prompt_tokens":
                            self._last_prompt_tokens = count
                            self._last_prompt_chars = sent_chars
                    else:
                        usage["_planner_usage_incomplete"] = True
                elapsed_ms = int((time.monotonic() - started) * 1000)
                # llama.cpp reports its own timings, including how many prompt tokens came from the
                # prefix cache. Without them a "slow turn" cannot be told from a cache miss; these
                # are read from the server, never guessed.
                timings = value.get("timings") if isinstance(value.get("timings"), dict) else {}
                cached_tokens = timings.get("cache_n")
                if cached_tokens is None:
                    details = reported.get("prompt_tokens_details")
                    if isinstance(details, dict):
                        cached_tokens = details.get("cached_tokens")
                prompt_n = timings.get("prompt_n")
                prompt_ms = timings.get("prompt_ms")
                prefill_rate = (
                    round(float(prompt_n) / (float(prompt_ms) / 1000), 2)
                    if isinstance(prompt_n, (int, float)) and isinstance(prompt_ms, (int, float)) and prompt_ms
                    else None
                )
                if finish_reason == "length":
                    # A completion cut by the token bound is a different failure from a slow
                    # model; the journal keeps that distinction for the next investigation.
                    usage["_planner_truncated"] = usage.get("_planner_truncated", 0) + 1
                if finish_reason == "length":
                    # The response was cut off mid-call. Saying so lets the caller explain the
                    # failure to the model instead of reporting a bare `invalid_arguments`.
                    logger.warning(
                        "model_plan_truncated tool_calls=%s chat_id=?", len(message.get("tool_calls") or [])
                    )
                # The server's own answer id is the strongest available link to this exact turn.
                # It is recorded with the decision; the orchestrator seals it into the task journal.
                return {
                    **message,
                    **({"_truncated": True} if finish_reason == "length" else {}),
                    "_provenance": {
                        "model_request_id": request_id,
                        "provider": "llamacpp",
                        "model": str(value.get("model") or self.model),
                        "response_id": str(value.get("id") or request_id),
                        "live": True,
                        "runtime": "llama.cpp",
                        "finish_reason": finish_reason or None,
                        "endpoint_fingerprint": hashlib.sha256(
                            self.base.encode("utf-8", "replace")
                        ).hexdigest()[:12],
                        "elapsed_ms": elapsed_ms,
                        "telemetry": {
                            **call_limits,
                            "finish_reason": finish_reason or None,
                            "truncated": finish_reason == "length",
                            "tool_calls": len(message.get("tool_calls") or []),
                            "request_chars": sent_chars,
                            "estimated_prompt_tokens": self.estimate_prompt_tokens(messages, tools),
                            "context_window": self.context_window,
                            "elapsed_ms": elapsed_ms,
                            # Observed by the runtime itself.
                            "prompt_n": prompt_n,
                            "cache_n": cached_tokens,
                            "prompt_ms": prompt_ms,
                            "predicted_n": timings.get("predicted_n"),
                            "predicted_ms": timings.get("predicted_ms"),
                            "prefill_tokens_per_second": prefill_rate,
                            "cache_reuse_ratio": (
                                round(int(cached_tokens) / int(call_limits["prompt_tokens"]), 3)
                                if isinstance(cached_tokens, int)
                                and isinstance(call_limits.get("prompt_tokens"), int)
                                and call_limits.get("prompt_tokens")
                                else None
                            ),
                            # A derived, observed rate — no invented timing. It distinguishes "the
                            # model is slow" from "the model stopped" on the next investigation.
                            "completion_tokens_per_second": (
                                round(int(call_limits.get("completion_tokens") or 0) / (elapsed_ms / 1000), 2)
                                if elapsed_ms > 0 and call_limits.get("completion_tokens")
                                else None
                            ),
                        },
                    },
                }
        except httpx.TimeoutException:
            raise LLMError("llm_timeout") from None
        except httpx.HTTPError:
            raise LLMError("llm_unavailable") from None
        except (ValueError, KeyError, IndexError, TypeError):
            raise LLMError("malformed_response") from None

    def __init__(self, settings: Settings, target=None, transport=None):
        self.base = settings.llm_base_url.rstrip("/")
        self.api = self.base if self.base.endswith("/v1") else self.base + "/v1"
        self.model = settings.llm_model
        self.headers = {"Authorization": f"Bearer {settings.llm_api_key}"} if settings.llm_api_key else {}
        self.target = target
        self.transport = transport
        self.stall_seconds = settings.llm_stream_stall_seconds
        self.first_line_seconds = settings.llm_stream_first_line_seconds
        self.context_window = int(getattr(settings, "llm_context_window", 32768) or 32768)
        self._last_prompt_tokens = 0
        self._last_prompt_chars = 0
        self._ready = False
        self._ready_checked_at = 0.0
        self._ready_refresh = None

    def endpoint(self):
        base = self.target() if self.target else self.base
        if not base:
            raise LLMError("offline")
        return base.rstrip("/") if base.rstrip("/").endswith("/v1") else base.rstrip("/") + "/v1"

    def client(self, timeout):
        kwargs = {"timeout": timeout, "headers": self.headers, "follow_redirects": False}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        return httpx.AsyncClient(**kwargs)

    async def status(self):
        try:
            endpoint = self.endpoint()
            async with self.client(5) as client:
                response = await client.get(endpoint + "/models")
                if response.status_code == 503:
                    return "loading_model"
                if response.status_code in (401, 403):
                    return "connection_auth_failed"
                if not response.is_success:
                    return "offline"
                data = response.json()
                if not isinstance(data, dict) or not isinstance(data.get("data"), list):
                    return "malformed_response"
                if not any(isinstance(row, dict) and row.get("id") == self.model for row in data["data"]):
                    return "model_mismatch"
                return "ready"
        except (httpx.HTTPError, LLMError):
            return "offline"
        except (ValueError, TypeError):
            return "malformed_response"

    async def health(self):
        """The cached answer, with a bounded background refresh behind it.

        Never awaits the model: a slow upstream must not make liveness slow, because the desktop
        kills and respawns a backend whose `/health` exceeds its 400 ms probe.
        """
        loop = asyncio.get_running_loop()
        stale = loop.time() - self._ready_checked_at >= self.READY_TTL_SECONDS
        if stale and (self._ready_refresh is None or self._ready_refresh.done()):
            self._ready_refresh = asyncio.create_task(self._refresh_readiness())
        return self._ready

    async def _refresh_readiness(self) -> None:
        try:
            self._ready = await self.status() == "ready"
        except Exception:  # noqa: BLE001 - a failed probe is "not ready", never an exception
            self._ready = False
        finally:
            try:
                self._ready_checked_at = asyncio.get_running_loop().time()
            except RuntimeError:
                self._ready_checked_at = 0.0

    async def stream_chat(self, messages):
        iterator = self.stream_with_usage(messages, {})
        try:
            async for part in iterator:
                yield part
        finally:
            await iterator.aclose()

    async def stream_with_usage(self, messages, usage):
        iterator = self._stream(messages, usage)
        try:
            async for part in iterator:
                yield part
        except httpx.TimeoutException:
            raise LLMError("llm_timeout") from None
        except httpx.HTTPError:
            raise LLMError("stream_interrupted") from None
        except (ValueError, TypeError, KeyError, AttributeError):
            raise LLMError("malformed_response") from None
        finally:
            await iterator.aclose()

    async def _stream(self, messages, usage):
        endpoint = self.endpoint()
        async with self.client(httpx.Timeout(120, connect=10)) as client:
            async with client.stream(
                "POST",
                endpoint + "/chat/completions",
                json=self._chat_payload(
                    messages,
                    stream=True,
                    stream_options={"include_usage": True},
                ),
            ) as response:
                if response.status_code == 503:
                    raise LLMError("loading_model")
                if response.status_code in (401, 403):
                    raise LLMError("connection_auth_failed")
                if not response.is_success:
                    # A non-2xx here used to vanish into the generic code. The status and a bounded
                    # body are what tell an over-window request apart from a dead server.
                    body = " ".join((await response.aread()).decode("utf-8", "replace")[:300].split())
                    logger.warning("model_stream_failed status=%s body=%s", response.status_code, body)
                    raise LLMError("llm_unavailable")
                async for line in iter_stream_lines(
                    response.aiter_lines(),
                    stall_seconds=self.stall_seconds,
                    what="local_stream",
                    first_line_seconds=self.first_line_seconds,
                ):
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    event = json.loads(data)
                    if not isinstance(event, dict):
                        raise LLMError("malformed_response")
                    if "error" in event:
                        raise LLMError("llm_unavailable")
                    reported = event.get("usage")
                    if isinstance(reported, dict):
                        for upstream, column in (
                            ("prompt_tokens", "input_tokens"),
                            ("completion_tokens", "output_tokens"),
                            ("total_tokens", "total_tokens"),
                        ):
                            value = reported.get(upstream)
                            if (
                                isinstance(value, int)
                                and not isinstance(value, bool)
                                and 0 <= value <= 2**31 - 1
                            ):
                                usage[column] = value
                    choices = event.get("choices", [])
                    if not isinstance(choices, list):
                        raise LLMError("malformed_response")
                    if choices:
                        content = choices[0].get("delta", {}).get("content")
                        if content:
                            if not isinstance(content, str):
                                raise LLMError("malformed_response")
                            yield content
                raise LLMError("stream_interrupted")


class LLMError(RuntimeError):
    def __init__(self, code):
        self.code = code
        messages = {
            "offline": "AI выключен или недоступен.",
            "loading_model": "Модель загружается. Дождитесь AI Ready.",
            "connection_auth_failed": "Не удалось авторизовать защищённое подключение AI.",
            "malformed_response": "AI вернул неподдерживаемый ответ.",
            "llm_timeout": "AI не ответил вовремя.",
            "stream_interrupted": "Поток AI прерван до completion marker. Полученный текст сохранён.",
            "llm_stalled": ("AI перестал присылать ответ. Запрос прерван. Отправьте сообщение ещё раз."),
            "llm_unavailable": "AI временно недоступен.",
            # A capacity search that ran out of its 60-second window is a typed external blocker,
            # not a broken model: the user is told what is missing and may simply ask again.
            "gpu_capacity_unavailable": (
                "Подходящих GPU сейчас нет в наличии. Попробуйте отправить сообщение ещё раз."
            ),
            "gateway_not_connected": "Canalla Cloud не подключён.",
            "price_limit": "Подходящий GPU существует, но превышает ваш лимит.",
            "no_compatible_gpu": "Подходящих GPU сейчас нет.",
            "startup_timeout": "AI не успел запуститься вовремя. Попробуйте ещё раз.",
            "model_unavailable": "Модель перестала отвечать. Отправьте сообщение ещё раз.",
            "gateway_request_conflict": (
                "Идентификатор запроса уже использован для другого запроса. Начните новый запрос."
            ),
            # A manual Stop/Disconnect is a deliberate state, not a transient outage: the chat
            # says so instead of silently re-creating compute.
            "manual_disconnect": ("AI остановлен вручную. Нажмите «Запустить AI», чтобы включить его снова."),
            # The model endpoint refused the tool schema itself. Never dressed as a network fault,
            # and never claiming that no tool ran: a late refusal can follow real work.
            "tools_unsupported": (
                "Сервер модели отклонил следующий вызов инструментов (tools_unsupported). "
                "Ход остановлен; выполненные действия сохранены в истории задачи."
            ),
            # The request itself outgrew the served window. A different failure from a refused
            # tool schema, and the one that actually happens after a long tool loop.
            "prompt_too_long": (
                "Запрос перестал помещаться в окно модели (prompt_too_long). "
                "Задача остановлена; выполненные действия сохранены."
            ),
        }
        super().__init__(messages.get(code, messages["llm_unavailable"]))


def make_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "mock":
        return MockLLMProvider(settings.mock_delay)
    return LlamaCppProvider(settings)
