"""Route coverage for the S.N.T.N.L HUD shell."""

import asyncio
import sys
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("starlette.testclient")

from starlette.testclient import TestClient

# tests/conftest.py installs a lightweight src.database stub for collection.
# app.py imports src.webhook_manager at startup, which needs this re-export.
if "src.database" in sys.modules and not hasattr(sys.modules["src.database"], "Webhook"):
    sys.modules["src.database"].Webhook = MagicMock()

import app as app_module
from routes import sntnl_hud_routes as hud_routes
from routes.auth_routes import SESSION_COOKIE


_TOKEN = "sntnl-test-session"


@pytest.fixture()
def authenticated_client(monkeypatch):
    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"alice": {"password_hash": "hash", "is_admin": True}}},
    )
    monkeypatch.setattr(
        app_module.auth_manager,
        "_sessions",
        {_TOKEN: {"username": "alice", "expiry": time.time() + 3600}},
    )
    return TestClient(
        app_module.app,
        cookies={SESSION_COOKIE: _TOKEN},
        follow_redirects=False,
    )


def test_root_serves_sntnl_hud(authenticated_client):
    response = authenticated_client.get("/")

    assert response.status_code == 200
    assert "S . N . T . N . L" in response.text
    assert 'id="core-stage"' in response.text
    assert 'id="result-card-template"' in response.text


def test_sntnl_route_serves_hud(authenticated_client):
    response = authenticated_client.get("/sntnl")

    assert response.status_code == 200
    assert "SENTINEL NEURAL TERMINAL" in response.text
    assert 'id="deck-grid"' in response.text


def test_classic_route_serves_existing_index(authenticated_client):
    response = authenticated_client.get("/classic")

    assert response.status_code == 200
    assert "<title>Odysseus Chat</title>" in response.text
    assert "S . N . T . N . L" not in response.text


@pytest.mark.parametrize("path", ["/", "/classic", "/sntnl"])
def test_sntnl_shell_routes_inherit_auth_redirect(monkeypatch, path):
    if not app_module.AUTH_ENABLED:
        pytest.skip("auth middleware was disabled when app.py was imported")

    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"alice": {"password_hash": "hash", "is_admin": True}}},
    )
    monkeypatch.setattr(app_module.auth_manager, "_sessions", {})

    client = TestClient(app_module.app, follow_redirects=False)
    response = client.get(path)

    assert response.status_code == 302
    assert response.headers["location"] == "/login"


@pytest.mark.parametrize(
    "path",
    ["/notes", "/calendar", "/cookbook", "/email", "/memory", "/gallery", "/tasks", "/library"],
)
def test_spa_deep_links_serve_classic_shell(authenticated_client, path):
    """Per-tool deep links belong to the classic SPA (its JS auto-opens the
    matching modal from pathname) — the HUD taking over "/" must not capture
    them."""
    response = authenticated_client.get(path)

    assert response.status_code == 200
    assert "<title>Odysseus Chat</title>" in response.text
    assert "S . N . T . N . L" not in response.text


class _FakeQuery:
    def __init__(self, rows):
        self._rows = list(rows)
        self._limit = None

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, value):
        self._limit = value
        return self

    def all(self):
        if self._limit is None:
            return list(self._rows)
        return list(self._rows[: self._limit])


class _FakeDb:
    def __init__(self, tasks, documents):
        self._tasks = tasks
        self._documents = documents
        self.closed = False

    def query(self, model):
        table = getattr(model, "__tablename__", "")
        if table == "scheduled_tasks":
            return _FakeQuery(self._tasks)
        if table == "documents":
            return _FakeQuery(self._documents)
        raise AssertionError(f"unexpected model queried: {model!r}")

    def close(self):
        self.closed = True


def _install_sntnl_state_fakes(monkeypatch):
    now = datetime(2026, 7, 6, 12, 0, tzinfo=timezone.utc)
    fake_jobs = {
        "job-running": {
            "id": "job-running",
            "session_id": "sess-a",
            "command": "sleep 20",
            "status": "running",
            "started_at": 1783348750.0,
            "ended_at": None,
            "exit_code": None,
        },
        "job-queued": {
            "id": "job-queued",
            "session_id": "sess-a",
            "command": "echo queued",
            "status": "queued",
            "started_at": 1783348760.0,
            "ended_at": None,
            "exit_code": None,
        },
        "job-done": {
            "id": "job-done",
            "session_id": "sess-b",
            "command": "echo done",
            "status": "done",
            "started_at": 1783348600.0,
            "ended_at": 1783348660.0,
            "exit_code": 0,
        },
    }
    monkeypatch.setattr(
        hud_routes,
        "bg_jobs",
        SimpleNamespace(refresh=lambda: fake_jobs),
        raising=False,
    )
    monkeypatch.setattr(
        hud_routes,
        "agent_runs",
        SimpleNamespace(
            _RUNS={"sess-a": object(), "sess-c": object()},
            get_status=lambda session_id: {"sess-a": "running", "sess-c": "done"}[session_id],
            is_active=lambda session_id: session_id == "sess-a",
        ),
        raising=False,
    )

    tasks = [
        SimpleNamespace(
            id="task-1",
            name="Morning Sweep",
            next_run=now,
            status="active",
            updated_at=now,
            created_at=now,
        )
    ]
    documents = [
        SimpleNamespace(
            id="doc-1",
            title="ops-snapshot.md",
            updated_at=now,
            created_at=now,
            is_active=True,
            archived=False,
            owner="alice",
        )
    ]
    fake_db = _FakeDb(tasks, documents)
    monkeypatch.setattr(hud_routes, "SessionLocal", lambda: fake_db, raising=False)
    return fake_db


def _iter_app_routes(routes):
    for route in routes:
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            yield from _iter_app_routes(original_router.routes)
        else:
            yield route


def test_sntnl_state_returns_live_snapshot_shape(monkeypatch, authenticated_client):
    fake_db = _install_sntnl_state_fakes(monkeypatch)

    response = authenticated_client.get("/api/sntnl/state")

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {
        "jobs",
        "agent",
        "tasks",
        "documents",
        "uptime_s",
        "server_time",
    }
    assert payload["jobs"]["active"] == 1
    assert payload["jobs"]["queued"] == 1
    assert {job["id"] for job in payload["jobs"]["recent"]} == {
        "job-running",
        "job-queued",
        "job-done",
    }
    assert payload["agent"] == {
        "active_sessions": ["sess-a"],
        "statuses": {"sess-a": "running", "sess-c": "done"},
    }
    assert payload["tasks"] == [
        {
            "id": "task-1",
            "name": "Morning Sweep",
            "next_run": "2026-07-06T12:00:00Z",
            "status": "active",
        }
    ]
    assert payload["documents"] == [
        {
            "id": "doc-1",
            "title": "ops-snapshot.md",
            "updated": "2026-07-06T12:00:00Z",
        }
    ]
    assert isinstance(payload["uptime_s"], (int, float))
    assert payload["server_time"].endswith("Z")
    assert fake_db.closed is True


@pytest.mark.parametrize("path", ["/api/sntnl/state", "/api/sntnl/events"])
def test_sntnl_api_routes_inherit_auth_rejection(monkeypatch, path):
    if not app_module.AUTH_ENABLED:
        pytest.skip("auth middleware was disabled when app.py was imported")

    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"alice": {"password_hash": "hash", "is_admin": True}}},
    )
    monkeypatch.setattr(app_module.auth_manager, "_sessions", {})

    client = TestClient(app_module.app, follow_redirects=False)
    response = client.get(path)

    assert response.status_code == 401
    assert response.json()["error"] == "Not authenticated"


@pytest.mark.asyncio
async def test_sntnl_events_yields_heartbeat(monkeypatch):
    _install_sntnl_state_fakes(monkeypatch)

    route = next(
        route
        for route in _iter_app_routes(app_module.app.routes)
        if getattr(route, "path", None) == "/api/sntnl/events"
        and "GET" in getattr(route, "methods", set())
    )

    request = SimpleNamespace(
        app=app_module.app,
        state=SimpleNamespace(current_user="alice", api_token=False),
        client=SimpleNamespace(host="testclient"),
        is_disconnected=lambda: False,
    )
    response = await route.endpoint(request)

    assert response.media_type == "text/event-stream"
    body = response.body_iterator
    first_event = await asyncio.wait_for(body.__anext__(), timeout=0.5)
    await body.aclose()

    assert first_event.startswith("event: heartbeat\n")
    assert '"uptime_s"' in first_event
