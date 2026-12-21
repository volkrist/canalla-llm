"""A failed turn must leave an explanation, never an empty assistant bubble.

The LIVE run on 2026-11-25 showed the hole: the model could not be reached, the task correctly
became `WAITING_LLM` with `price_limit`, and the chat showed an assistant message with no text at
all. An empty bubble reads as "the assistant said nothing", which is worse than a typed failure.

B1  the provider fails before emitting anything        -> a sentence, not ""
B4  the provider reports an unavailable model          -> the sentence names unavailability
B5  a partial answer is followed by an interruption    -> the partial text is kept
B6  the turn's status stays honest                     -> status is `error`, never `complete`
"""

from __future__ import annotations

from app.main import app
from app.providers import LLMError, MockLLMProvider


class SilentFailure(MockLLMProvider):
    """Fails before the first token: the exact shape that produced the empty bubble."""

    async def stream_chat(self, messages):
        raise LLMError("llm_unavailable")
        yield ""  # pragma: no cover - makes this an async generator


class CapacityFailure(MockLLMProvider):
    async def stream_chat(self, messages):
        raise LLMError("llm_timeout")
        yield ""  # pragma: no cover


class PartialThenBroken(MockLLMProvider):
    async def stream_chat(self, messages):
        yield "частичный ответ"
        raise LLMError("stream_interrupted")


def new_chat(client, headers):
    response = client.post("/chats", headers=headers, json={})
    assert response.status_code == 201
    return response.json()["id"]


def _turn(client, auth, provider):
    previous = app.state.provider
    app.state.provider = provider
    try:
        headers = auth()
        chat_id = new_chat(client, headers)
        response = client.post(f"/chats/{chat_id}/stream", headers=headers, json={"content": "привет"})
        assert "event: error" in response.text
        rows = client.get(f"/chats/{chat_id}/messages", headers=headers).json()
        return rows
    finally:
        app.state.provider = previous


def test_a_failed_turn_is_never_an_empty_bubble(client, auth):
    rows = _turn(client, auth, SilentFailure())
    assistant = rows[-1]
    assert assistant["role"] == "assistant"
    assert assistant["status"] == "error"
    assert assistant["content"].strip(), "a failed turn must explain itself"
    assert "недоступна" in assistant["content"].lower()


def test_a_timeout_names_the_wait_instead_of_staying_silent(client, auth):
    rows = _turn(client, auth, CapacityFailure())
    assistant = rows[-1]
    assert assistant["status"] == "error"
    assert assistant["content"].strip()
    assert "вовремя" in assistant["content"].lower()


def test_partial_text_is_preserved_when_the_stream_breaks(client, auth):
    rows = _turn(client, auth, PartialThenBroken())
    assistant = rows[-1]
    assert assistant["status"] == "error"
    assert assistant["content"] == "частичный ответ"


def test_the_user_message_and_the_chat_survive_a_failed_turn(client, auth):
    rows = _turn(client, auth, SilentFailure())
    roles = [row["role"] for row in rows]
    assert roles[0] == "user"
    assert rows[0]["content"] == "привет"
    assert rows[-1]["content"].strip()
