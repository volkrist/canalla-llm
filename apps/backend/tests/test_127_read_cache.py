"""A read cache must never serve stale bytes.

The previous rule was "a file was read and the product did not record its own write, therefore the
content is still current". That is wrong: an editor, a Python script, a GUI save, a git checkout or a
restored backup can rewrite a file with the same size and no FILE_WRITTEN fact. The cache is now
validated against the digest the read recorded, and any mutating tool after the read invalidates it.

No model, no GPU: `should_block` is the whole system under test.
"""

from __future__ import annotations

import hashlib

from app.tools.local.progress import should_block


def _facts(path, *, digest: str | None = None, history=None, timestamp="2026-12-10T00:00:00"):
    # The recorded digest is the digest of the bytes that were actually read; on Windows a text
    # write translates \n to \r\n, so hashing a Python string would describe a different file.
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    return {
        "verified": [
            {
                "kind": "FILE_READ",
                "path": str(path),
                "sha256": actual if digest is None else digest,
                "content_excerpt": path.read_text(encoding="utf-8")[:1500],
                "timestamp": timestamp,
            }
        ],
        "action_signatures": history
        if history is not None
        else [{"tool": "read_file", "digest": "d", "novelty": True}],
    }


def _read(path):
    return should_block(_facts(path), "read_file", {"path": str(path)})


def test_an_unchanged_file_is_reused(tmp_path):
    target = tmp_path / "note.txt"
    target.write_text("token: OR-1\n", encoding="utf-8")
    assert _read(target) == "duplicate_readonly"


def test_an_external_change_with_the_same_size_is_read_again(tmp_path):
    target = tmp_path / "note.txt"
    target.write_text("token: OR-1\n", encoding="utf-8")
    facts = _facts(target)
    target.write_text("token: OR-2\n", encoding="utf-8")  # same length, different bytes
    assert should_block(facts, "read_file", {"path": str(target)}) is None


def test_a_changed_file_read_through_run_python_is_read_again(tmp_path):
    target = tmp_path / "note.txt"
    target.write_text("token: OR-1\n", encoding="utf-8")
    facts = _facts(
        target,
        history=[
            {"tool": "read_file", "digest": "d", "novelty": True},
            {"tool": "run_python", "digest": "p", "novelty": True},
        ],
    )
    # The script rewrote the file; the action history alone would not know, the digest does.
    target.write_text("token: OR-3\n", encoding="utf-8")
    assert should_block(facts, "read_file", {"path": str(target)}) is None


def test_a_gui_action_after_the_read_invalidates_the_cache(tmp_path):
    target = tmp_path / "note.txt"
    target.write_text("token: OR-1\n", encoding="utf-8")
    facts = _facts(
        target,
        history=[
            {"tool": "read_file", "digest": "d", "novelty": True},
            {"tool": "window_act", "digest": "g", "novelty": True},
        ],
    )
    # A GUI save changed the document without any file tool running.
    target.write_text("token: OR-4\n", encoding="utf-8")
    assert should_block(facts, "read_file", {"path": str(target)}) is None


def test_a_product_write_invalidates_the_cache(tmp_path):
    target = tmp_path / "note.txt"
    target.write_text("token: OR-1\n", encoding="utf-8")
    facts = _facts(
        target,
        history=[
            {"tool": "read_file", "digest": "d", "novelty": True},
            {"tool": "write_file", "digest": "w", "novelty": True},
        ],
    )
    target.write_text("token: OR-5\n", encoding="utf-8")
    assert should_block(facts, "read_file", {"path": str(target)}) is None


def test_a_deleted_file_is_read_again_so_the_tool_reports_it(tmp_path):
    target = tmp_path / "note.txt"
    target.write_text("token: OR-1\n", encoding="utf-8")
    facts = _facts(target)
    target.unlink()
    assert should_block(facts, "read_file", {"path": str(target)}) is None


def test_a_renamed_file_is_a_new_path(tmp_path):
    target = tmp_path / "note.txt"
    target.write_text("token: OR-1\n", encoding="utf-8")
    facts = _facts(target)
    renamed = tmp_path / "renamed.txt"
    target.rename(renamed)
    assert should_block(facts, "read_file", {"path": str(renamed)}) is None


def test_a_verification_read_is_never_blocked(tmp_path):
    target = tmp_path / "note.txt"
    target.write_text("token: OR-1\n", encoding="utf-8")
    assert (
        should_block(
            _facts(target),
            "read_file",
            {"path": str(target), "purpose": "проверь результат"},
        )
        is None
    )
    assert (
        should_block(
            _facts(target),
            "read_file",
            {"path": str(target), "purpose": "verify the written file"},
        )
        is None
    )


def test_an_unprovable_freshness_allows_the_read(tmp_path):
    target = tmp_path / "note.txt"
    target.write_text("token: OR-1\n", encoding="utf-8")
    facts = _facts(target, digest="")
    assert should_block(facts, "read_file", {"path": str(target)}) is None


def test_no_recorded_read_is_not_a_cache_hit(tmp_path):
    target = tmp_path / "note.txt"
    target.write_text("token: OR-1\n", encoding="utf-8")
    assert should_block({"verified": []}, "read_file", {"path": str(target)}) is None


def test_a_restart_forgets_the_in_memory_history_but_not_the_digest(tmp_path):
    """`facts` is the durable cache: the digest check still decides after a restart."""
    target = tmp_path / "note.txt"
    target.write_text("token: OR-1\n", encoding="utf-8")
    facts = _facts(target, history=[])
    assert should_block(facts, "read_file", {"path": str(target)}) == "duplicate_readonly"
    target.write_text("token: OR-2\n", encoding="utf-8")
    assert should_block(facts, "read_file", {"path": str(target)}) is None
