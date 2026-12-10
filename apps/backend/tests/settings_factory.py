"""Test-only ``Settings`` factory.

pydantic-settings fills required fields from the environment and accepts the
``_env_file`` switch at runtime; the ``__init__`` pydantic synthesises exposes neither
to a type checker, so the constructor is reached through an explicitly typed callable.
"""

from collections.abc import Callable
from typing import Any, cast

from app.config import Settings


def make_settings(**values: Any) -> Settings:
    """Build ``Settings`` the way the app does, with no values invented.

    The lease guard is fail-closed by default, which is right for a paid deployment and wrong for a
    unit test that rents nothing: a test that exercises Pod creation must not have to know about the
    guard. A test that *is* about the guard passes ``lease_guard_required=True`` explicitly.
    """
    values.setdefault("lease_guard_required", False)
    return cast("Callable[..., Settings]", Settings)(**values)
