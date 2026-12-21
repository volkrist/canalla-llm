from datetime import datetime, timezone

import pytest

from app.tools.search.chain import RECENCY, TECHNICAL, intent_of
from app.tools.tinyfish.web import SearchArgs, bounded_excerpt


@pytest.mark.parametrize("stamp, expected", [
    ("2026-12-20T11:59:00Z", True),
    ("2026-12-20T14:58:00+03:00", True),
    ("2026-12-20T11:54:59Z", False),
    ("2026-12-20T12:00:01Z", False),
    (None, False),
    ("2026-12-20", False),
    ("bad date", False),
])
def test_minutes(stamp, expected):
    from app.tools.search.provider import _within_window
    now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
    assert _within_window(stamp, SearchArgs(query="release", recency_minutes=5), now) is expected


def test_dates_and_unconstrained_search():
    from app.tools.search.provider import _within_window
    now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
    args = SearchArgs(query="release", after_date="2026-12-01", before_date="2026-12-05")
    assert _within_window("2026-12-03", args, now)
    assert not _within_window("2026-11-30", args, now)
    assert not _within_window("2026-12-06", args, now)
    assert _within_window(None, SearchArgs(query="tutorial"), now)


def test_definition_before_navigation():
    doc = "Index Data.read_record " + "words " * 1800
    doc += "Data.read_record(separator)\n\nChanged in version 8.2: separator added." + "suffix " * 3000
    part = bounded_excerpt(doc, "Что поменялось в Data.read_record?", 6000)
    assert len(part) <= 6000
    assert "separator added" in part[:2000]


def test_query_routing():
    question = "последняя стабильная версия Python"
    assert RECENCY.search(question)
    assert intent_of(question)["wants_release"]
    assert TECHNICAL.search("Pygments CLI documentation")
    assert TECHNICAL.search("установка утилиты")


def test_publication_period_utc_boundaries():
    from app.tools.search.provider import _period, _within_window

    now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
    args = SearchArgs(query="release", recency_minutes=60)
    assert _period(args, now) == (now.replace(hour=11), now)
    assert _within_window("2026-12-20T14:00:00+03:00", args, now)
    assert not _within_window("2026-12-20T13:59:59+03:00", args, now)
    day = SearchArgs(query="release", after_date="2026-12-17", before_date="2026-12-17")
    assert _within_window("2026-12-18T00:01:00+01:00", day, now)
    assert not _within_window("2026-12-16T23:59:00Z", day, now)


def test_discovery_snippet_does_not_substitute_for_a_read():
    from app.agent.research import READ, DeepResearch, Source

    page = Source(url="https://example.org", state=READ, snippet="The version is 1.2.3 according to a snippet.")
    facts = {}
    DeepResearch._use(page, ["version"], facts)
    assert not facts


def test_priority_matches_domain_boundaries():
    from app.agent.research import Source, _rank

    real = Source(url="https://python.org/", publisher="www.python.org")
    unrelated = Source(url="https://example.org/", publisher="python.org.example.org")
    assert _rank(real) < _rank(unrelated)
