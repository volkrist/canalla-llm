"""Store what the user explicitly asked to be remembered.

The recall side already existed — memories are selected, budgeted and injected into the prompt by
`ContextBuilder` — but nothing ever *wrote* a memory from a conversation. A live check said
«Запомни навсегда: … SIGMA-77, REL-4402 …», the assistant confirmed, and the next chat answered
with an invented project name: the table was empty.

This is the cheap, deterministic half of the feature: an explicit instruction in the user's own
message becomes a memory row, with no extra model call. Implicit extraction stays out of scope —
guessing what a user "meant to be remembered" is how a false memory gets written.
"""

from __future__ import annotations

import re

from .models import Memory, now

REMEMBER = re.compile(r"(?i)\b(запомни(?:те)?|remember)\b")
LEADING = re.compile(
    r"(?i)^(?:навсегда|на долгую память|это|что|that|this|for this project|для этого проекта)\b[\s:,.-]*"
)
MIN_FACT_CHARS = 12
MAX_FACT_CHARS = 600
# Sentences that are pure instruction carry no fact.
INSTRUCTION_ONLY = re.compile(r"(?i)^(что запомнил|подтверди|ничего не создавай|just confirm)")


def explicit_fact(text: str) -> str | None:
    """The fact part of a "remember this" message, or None when the message is not one."""
    match = REMEMBER.search(text or "")
    if not match:
        return None
    body = str(text)[match.end() :].strip()
    body = LEADING.sub("", body).strip(" \t:;,.—-")
    if len(body) < MIN_FACT_CHARS:
        return None
    if INSTRUCTION_ONLY.match(body):
        return None
    # Only the sentence that carries the fact is the memory. A following instruction ("ничего не
    # создавай") is not a fact to recall later, and a version number like 0.29.0 has no space
    # after its dots, so this cut does not damage one.
    body = re.split(r"\.\s", body, maxsplit=1)[0].strip()
    return body[:MAX_FACT_CHARS] or None


def capture(db, *, user_id: str, chat_id: str | None, message_id: str | None, text: str) -> str | None:
    """Write one memory for an explicit instruction. Returns its id, or None when nothing applies.

    Duplicates are refused by content so a repeated instruction does not multiply rows, and the
    write is committed by the caller's session.
    """
    fact = explicit_fact(text)
    if not fact:
        return None
    existing = (
        db.query(Memory)  # type: ignore[attr-defined]
        .filter(Memory.user_id == user_id, Memory.content == fact, Memory.is_active.is_(True))
        .first()
    )
    if existing is not None:
        existing.updated_at = now()
        return existing.id
    row = Memory(
        user_id=user_id,
        category="fact",
        content=fact,
        importance=4,
        source_chat_id=chat_id,
        source_message_id=message_id,
    )
    db.add(row)
    db.flush()
    return row.id
