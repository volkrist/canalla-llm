import os
import tempfile
import threading

import pytest
from fastapi.testclient import TestClient

_tmp = tempfile.TemporaryDirectory(prefix="alex-tests-")
_live_web_key = os.environ.get("TINYFISH_API_KEY", "") if os.environ.get("ALEX_LIVE_WEB") == "1" else ""
os.environ["APP_ENV"] = "test"
os.environ["JWT_SECRET"] = "test-only-secret-not-for-deployment-" + "a" * 32
os.environ["DATABASE_URL"] = "sqlite:///" + _tmp.name.replace("\\", "/") + "/test.db"
os.environ["LLM_PROVIDER"] = "mock"
os.environ["MOCK_DELAY"] = "0"
os.environ["RUNPOD_API_KEY"] = ""
os.environ["TINYFISH_API_KEY"] = ""
os.environ["COMPUTE_BACKGROUND_ENABLED"] = "false"
os.environ["TOR_BROWSER_AUTOMATION_ENABLED"] = "false"
os.environ["ADMIN_EMAILS"] = "[]"
os.environ["ALLOW_USER_COMPUTE_START"] = "false"
# The unit suite never rents a Pod, so the fail-closed guard would only refuse everywhere.
os.environ["LEASE_GUARD_REQUIRED"] = "false"
os.environ["DOCUMENT_STORAGE_DIR"] = _tmp.name + "/documents"
os.environ["ALEX_LLM_DATA_DIR"] = _tmp.name + "/app-data"

from app.database import Base, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def close_database():
    yield
    engine.dispose()
    _tmp.cleanup()


@pytest.fixture
def live_web_key():
    return _live_web_key


@pytest.fixture(scope="session")
def template_database(tmp_path_factory):
    """A migrated SQLite database that backup/upgrade tests copy into their own roots.

    Built once per session with the real alembic history, so every fixture database in
    those tests is a genuine product database rather than a hand-made schema.
    """
    import subprocess
    import sys

    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = tmp_path_factory.mktemp("alembic-template") / "alex.db"
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=backend,
        env={**os.environ, "DATABASE_URL": "sqlite:///" + path.as_posix()},
        check=True,
        capture_output=True,
    )
    return path


@pytest.fixture(autouse=True)
def database():
    Base.metadata.create_all(engine)
    yield
    # Confirmation replies start a delayed resume. Let it see the original
    # task before dropping this test's tables or removing the temporary DB.
    for timer in threading.enumerate():
        if not isinstance(timer, threading.Timer):
            continue
        callback = timer.function
        if (
            getattr(callback, "__module__", "") == "app.tools.routes"
            and getattr(callback, "__qualname__", "").startswith("_schedule_resume.")
        ):
            timer.join(timeout=8)
            assert not timer.is_alive(), "confirmation resume did not finish"
    Base.metadata.drop_all(engine)
    app.state.generating.clear()


@pytest.fixture(autouse=True)
def manual_off_latch():
    """The manual Stop/Disconnect latch is on disk by design, so isolate it per test."""
    from pathlib import Path

    path = Path(os.environ["ALEX_LLM_DATA_DIR"]) / "runtime" / "compute.manual_off"
    path.unlink(missing_ok=True)
    yield
    path.unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def isolated_runtime_environment():
    """Undo the process-wide writes a packaged-environment test makes.

    ``apply_runtime_environment()`` legitimately writes ``LLM_PROVIDER``,
    ``LLM_CONNECTION_MODE``, ``APP_ENV`` and ``CORS_ORIGINS`` into ``os.environ`` — that is what
    the packaged product needs. ``monkeypatch`` only restores the variables the test named, so one
    test's writes could reach every later chat turn (100 failures, all downstream of one file).

    The environment is restored, not the settings cache: several suites bind a fake Gateway by
    mutating the cached ``Settings`` instance, so clearing the cache would silently detach them
    from the app under test.
    """
    snapshot = dict(os.environ)
    yield
    # On Windows rewriting an inherited empty value can unset it for child processes.
    # In particular Git requires every indexed GIT_CONFIG_VALUE to remain present.
    for key in set(os.environ) - snapshot.keys():
        del os.environ[key]
    for key, value in snapshot.items():
        if os.environ.get(key) != value:
            os.environ[key] = value


@pytest.fixture
def client():
    with TestClient(app) as client:
        yield client


@pytest.fixture
def auth(client):
    def register(email="alice@example.com"):
        response = client.post("/auth/register", json={"email": email, "password": "test-password-123"})
        assert response.status_code == 201
        return {"Authorization": "Bearer " + response.json()["access_token"]}

    return register


@pytest.fixture
def route_service(request):
    """Bind a fake Tor service as the active one; the app's own service comes back at teardown.

    Uses the production seam (``set_active_service``), so a test never touches the service the
    lifespan installed and the tools resolve their endpoint and their proof exactly as at runtime.

    The caller passes the fake: ``service = route_service(FakeTorService(server.endpoint))``.
    """
    from app.tools.tor.service import active_service, set_active_service

    def bind(service):
        previous = active_service()
        set_active_service(service)
        request.addfinalizer(lambda: set_active_service(previous))
        return service

    return bind
