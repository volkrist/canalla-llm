"""A protected input directory is not changed by the task's own test run.

Running pytest writes `__pycache__` and `*.pyc` into `tests/`. Including those in the constraint
digest made a correct task look like it had modified a protected input, and the model then tried
to "restore" tests that were never changed.
"""

from __future__ import annotations

from app.tools.local.obligations import digest_path


def test_pytest_caches_do_not_change_a_directory_digest(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_one.py").write_text("def test_one():\n    assert True\n", encoding="utf-8")
    before = digest_path(tests)
    cache = tests / "__pycache__"
    cache.mkdir()
    (cache / "test_one.cpython-312.pyc").write_bytes(b"bytecode")
    (tests / ".pytest_cache").mkdir()
    (tests / ".pytest_cache" / "state").write_text("ran", encoding="utf-8")
    assert digest_path(tests) == before


def test_a_real_source_change_is_still_detected(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_one.py").write_text("def test_one():\n    assert True\n", encoding="utf-8")
    before = digest_path(tests)
    (tests / "test_one.py").write_text("def test_one():\n    assert False\n", encoding="utf-8")
    assert digest_path(tests) != before
