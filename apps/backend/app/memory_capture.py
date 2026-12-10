"""Store what the user explicitly asked to be remembered — and nothing else.

The recall side already existed: memories are selected, budgeted and injected by `ContextBuilder`.
Nothing ever *wrote* one. A live check said «Запомни навсегда: … SIGMA-77, REL-4402 …», the assistant
confirmed, the table stayed empty, and the next chat invented a project name.

Rules, learned from what that test got wrong:

* **A negative request is not a request.** «Не запоминай это», «не нужно сохранять», «забудь»
  must not create a row, and «забудь X» should deactivate the memory it names.
* **Several facts in one message are several facts.** The whole sentence is kept, not its first
  clause, because «запомни: проект X, ключ Y, дедлайн Z» is one instruction with three values.
* **A secret is never stored just because it was mentioned.** A message carrying a credential is
  refused rather than helpfully persisted.
* **An unconfirmed write is not a confirmation.** `capture` returns a result the caller can act on,
  so the turn can tell the model that nothing was saved instead of letting it say «Запомнил».
* **Updating is not appending.** A repeat of the same fact keeps one row; a changed value for the
  same subject supersedes the old row instead of leaving two contradictory active memories.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .models import Memory, now

REMEMBER = re.compile(r"(?i)\b(запомни(?:те)?|remember)\b")
FORGET = re.compile(r"(?i)\b(забудь(?:те)?|forget)\b")
NEGATION_BEFORE = re.compile(
    r"(?i)(не\s+(?:надо|нужно|стоит|запоминать|сохраняй\w*|запомин\w*)|"
    r"нет\s+необходимости|do\s+not\s+remember|don't\s+remember|do\s+not\s+save|"
    r"don't\s+save|no\s+need\s+to\s+(?:remember|save))"
)
LEADING = re.compile(
    r"(?i)^(?:навсегда|на долгую память|это|что|that|this|for this project|для этого проекта)\b[\s:,.-]*"
)
MIN_FACT_CHARS = 4
MAX_FACT_CHARS = 1200
INSTRUCTION_ONLY = re.compile(r"(?i)^(что запомнил|подтверди|ничего не создавай|just confirm)")

# A credential is not a fact to recall later. The product already refuses to log one; it must not
# write one into a table the model reads on every turn.
SECRET = re.compile(
    r"(?i)(sk-[A-Za-z0-9]{16,}|rpa_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?:password|passwd|пароль|токен|token|api[_ -]?key|секрет)\s*[:=]\s*\S{6,})"
)


@dataclass
class CaptureResult:
    stored: bool = False
    memory_id: str | None = None
    reason: str = ""
    forgotten: int = 0


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", text or "") if part.strip()]


def explicit_fact(text: str) -> str | None:
    """The fact part of a "remember this" message, or None when the message is not one."""
    if not text:
        return None
    match = REMEMBER.search(text)
    if not match:
        return None
    if NEGATION_BEFORE.search(text[: match.start()]):
        return None
    body = str(text)[match.end() :].strip()
    if NEGATION_BEFORE.search(body[:24]):
        return None
    body = LEADING.sub("", body).strip(" \t:;,.—-")
    if len(body) < MIN_FACT_CHARS:
        return None
    if INSTRUCTION_ONLY.match(body):
        return None
    # Keep every sentence that carries a value: «проект X. Ключ Y.» is one instruction.
    kept = [part for part in _sentences(body) if not INSTRUCTION_ONLY.match(part)]
    fact = " ".join(kept).strip()
    if len(fact) < MIN_FACT_CHARS:
        return None
    if SECRET.search(fact):
        return f"__secret__{fact}"
    return fact[:MAX_FACT_CHARS]


def forget_subject(text: str) -> str | None:
    """What a «забудь …» message refers to, or None when it is not a forget instruction."""
    match = FORGET.search(text or "")
    if not match:
        return None
    if NEGATION_BEFORE.search(text[: match.start()]):
        return None
    body = str(text)[match.end() :].strip(" \t:;,.—-!")
    return body[:200] or "*"


def _supersede(db, user_id: str, fact: str) -> int:
    """Deactivate an older memory that restates the same subject with a different value.

    «проект SIGMA-77» then «проект SIGMA-88» are one fact with two values, not two facts. The
    subject is the text before the first separator, which is as precise as this heuristic can be.
    """
    subject = re.split(r"[:=,;—–-]", fact, maxsplit=1)[0].strip().casefold()
    if len(subject) < 4:
        return 0
    rows = db.query(Memory).filter(Memory.user_id == user_id, Memory.is_active.is_(True)).all()
    retired = 0
    for row in rows:
        other = re.split(r"[:=,;—–-]", row.content or "", maxsplit=1)[0].strip().casefold()
        if other == subject and (row.content or "").strip() != fact:
            row.is_active = False
            row.updated_at = now()
            retired += 1
    return retired


def capture(
    db,
    *,
    user_id: str,
    chat_id: str | None,
    message_id: str | None,
    text: str,
    project_id: str | None = None,
) -> CaptureResult:
    """Store one fact for an explicit instruction. Never raises for a user-level refusal."""
    target = forget_subject(text)
    if target is not None:
        rows = db.query(Memory).filter(Memory.user_id == user_id, Memory.is_active.is_(True)).all()
        removed = 0
        needle = target.casefold()
        words = [word for word in re.findall(r"[^\W_]{4,}", needle)]
        for row in rows:
            content = (row.content or "").casefold()
            # A subject matches when its own words appear in the stored fact.
            if target == "*" or needle in content or (words and all(word in content for word in words)):
                row.is_active = False
                row.updated_at = now()
                removed += 1
        if removed:
            db.flush()
            return CaptureResult(forgotten=removed, reason="forgotten")
        return CaptureResult(forgotten=0, reason="nothing_to_forget")

    fact = explicit_fact(text)
    if not fact:
        return CaptureResult(reason="no_explicit_instruction")
    if fact.startswith("__secret__"):
        return CaptureResult(reason="refused_secret")

    existing = (
        db.query(Memory)
        .filter(Memory.user_id == user_id, Memory.content == fact, Memory.is_active.is_(True))
        .first()
    )
    if existing is not None:
        existing.updated_at = now()
        return CaptureResult(stored=True, memory_id=existing.id, reason="already_known")

    _supersede(db, user_id, fact)
    row = Memory(
        user_id=user_id,
        project_id=project_id,
        category="fact",
        content=fact,
        importance=4,
        source_chat_id=chat_id,
        source_message_id=message_id,
    )
    db.add(row)
    db.flush()
    return CaptureResult(stored=True, memory_id=row.id, reason="stored")
