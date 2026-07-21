"""Route coverage for the S.N.T.N.L HUD shell."""

import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

pytest.importorskip("fastapi")
pytest.importorskip("starlette.testclient")

from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

# tests/conftest.py installs a lightweight src.database stub for collection.
# app.py imports src.webhook_manager at startup, which needs this re-export.
if "src.database" in sys.modules and not hasattr(sys.modules["src.database"], "Webhook"):
    sys.modules["src.database"].Webhook = MagicMock()

import app as app_module
from routes import sntnl_hud_routes as hud_routes
from routes.auth_routes import SESSION_COOKIE
import core.database as cdb
from core.database import ScheduledTask, TaskRun, WorkspaceAgentRun
from services.workspace import worktrees as workspace_worktrees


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
    def __init__(self, tasks, documents, providers=None):
        self._tasks = tasks
        self._documents = documents
        self._providers = providers or []
        self.closed = False

    def query(self, model):
        table = getattr(model, "__tablename__", "")
        if table == "scheduled_tasks":
            return _FakeQuery(self._tasks)
        if table == "documents":
            return _FakeQuery(self._documents)
        if table == "provider_auth_sessions":
            return _FakeQuery(self._providers)
        if table in ("notes", "memories"):
            return _FakeQuery([])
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
    providers = [
        SimpleNamespace(
            provider="copilot",
            label="GitHub Copilot",
            last_refresh=now,
            owner="alice",
        )
    ]
    fake_db = _FakeDb(tasks, documents, providers)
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
        "clock",
        "providers",
        "brain",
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
    assert payload["brain"] == []
    assert payload["providers"] == [
        {
            "provider": "copilot",
            "label": "GitHub Copilot",
            "last_refresh": "2026-07-06T12:00:00Z",
        }
    ]
    assert isinstance(payload["clock"]["epoch_ms"], int)
    assert isinstance(payload["clock"]["tz_offset_min"], int)
    # epoch must be current wall time, not a stale constant
    assert abs(payload["clock"]["epoch_ms"] / 1000 - time.time()) < 60
    assert fake_db.closed is True


@pytest.mark.parametrize("path", ["/api/sntnl/state", "/api/sntnl/events", "/api/sntnl/intents"])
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


def test_sntnl_intent_run_inherits_auth_rejection(monkeypatch):
    if not app_module.AUTH_ENABLED:
        pytest.skip("auth middleware was disabled when app.py was imported")

    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"alice": {"password_hash": "hash", "is_admin": True}}},
    )
    monkeypatch.setattr(app_module.auth_manager, "_sessions", {})

    client = TestClient(app_module.app, follow_redirects=False)
    response = client.post("/api/sntnl/intents/am-report/run")

    assert response.status_code == 401
    assert response.json()["error"] == "Not authenticated"


def test_sntnl_term_websocket_refuses_without_admin_session(monkeypatch):
    if not app_module.AUTH_ENABLED:
        pytest.skip("auth middleware was disabled when app.py was imported")

    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"alice": {"password_hash": "hash", "is_admin": True}}},
    )
    monkeypatch.setattr(app_module.auth_manager, "_sessions", {})

    client = TestClient(app_module.app, follow_redirects=False)

    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/api/sntnl/term"):
            pass

    assert exc.value.code == 4401


def test_sntnl_term_websocket_refuses_cross_site(authenticated_client):
    with pytest.raises(WebSocketDisconnect) as exc:
        with authenticated_client.websocket_connect(
            "/api/sntnl/term",
            headers={"sec-fetch-site": "cross-site"},
        ):
            pass

    assert exc.value.code == 4401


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


@pytest.fixture()
def sntnl_intent_db(monkeypatch, tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'sntnl-route-intents.db'}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )
    cdb.Base.metadata.create_all(engine)
    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(hud_routes, "SessionLocal", testing_session)
    return testing_session


def _hud_endpoint(scheduler, method, path):
    router = hud_routes.setup_sntnl_hud_routes(scheduler)
    for route in router.routes:
        if getattr(route, "path", None) == path and method in getattr(route, "methods", set()):
            return route.endpoint
    raise RuntimeError(f"{method} {path} not found")


def _hud_req(user="alice"):
    return SimpleNamespace(
        app=app_module.app,
        state=SimpleNamespace(current_user=user, api_token=False),
        client=SimpleNamespace(host="testclient"),
    )


@pytest.mark.asyncio
async def test_sntnl_intents_returns_registry_with_task_and_last_run(sntnl_intent_db):
    from services.sntnl_intents import ensure_intent_task

    task = ensure_intent_task(sntnl_intent_db, "am-report", owner="alice")
    now = datetime(2026, 7, 6, 13, 0, tzinfo=timezone.utc).replace(tzinfo=None)
    db = sntnl_intent_db()
    try:
        db.add(
            TaskRun(
                id="run-am-report",
                task_id=task.id,
                started_at=now,
                finished_at=now,
                status="success",
                result="Morning report: systems nominal. Priorities are clear.",
            )
        )
        db.commit()
    finally:
        db.close()

    list_intents = _hud_endpoint(SimpleNamespace(run_task_now=AsyncMock()), "GET", "/api/sntnl/intents")

    out = await list_intents(_hud_req("alice"))

    assert set(out) == {"intents"}
    assert len(out["intents"]) == 6
    rows = {row["id"]: row for row in out["intents"]}
    assert rows["am-report"]["label"] == "AM REPORT"
    assert rows["am-report"]["task_id"] == task.id
    assert rows["am-report"]["last_run"] == {
        "status": "success",
        "phase": "done",
        "started_at": "2026-07-06T13:00:00Z",
        "finished_at": "2026-07-06T13:00:00Z",
        "summary": "Morning report: systems nominal. Priorities are clear.",
    }
    assert rows["plan-today"]["task_id"] is None
    assert rows["plan-today"]["last_run"] is None


@pytest.mark.asyncio
async def test_sntnl_intent_run_unknown_intent_404(sntnl_intent_db):
    run_intent = _hud_endpoint(SimpleNamespace(run_task_now=AsyncMock()), "POST", "/api/sntnl/intents/{intent_id}/run")

    with pytest.raises(HTTPException) as exc:
        await run_intent(_hud_req("alice"), "missing")

    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_sntnl_intent_run_creates_task_and_triggers_scheduler(sntnl_intent_db):
    scheduler = SimpleNamespace(run_task_now=AsyncMock(return_value=True))
    run_intent = _hud_endpoint(scheduler, "POST", "/api/sntnl/intents/{intent_id}/run")

    out = await run_intent(_hud_req("alice"), "plan-today")

    assert out == {"task_id": out["task_id"], "status": "queued"}
    scheduler.run_task_now.assert_awaited_once_with(out["task_id"])
    db = sntnl_intent_db()
    try:
        task = db.query(ScheduledTask).filter(ScheduledTask.id == out["task_id"]).first()
        assert task is not None
        assert task.owner == "alice"
        assert task.name == "SNTNL · PLAN TODAY"
    finally:
        db.close()


@pytest.mark.asyncio
async def test_sntnl_intent_run_returns_inflight_status_without_double_fire(sntnl_intent_db):
    from services.sntnl_intents import ensure_intent_task

    task = ensure_intent_task(sntnl_intent_db, "metrics-pull", owner="alice")
    db = sntnl_intent_db()
    try:
        db.add(TaskRun(id="run-active", task_id=task.id, status="running"))
        db.commit()
    finally:
        db.close()

    scheduler = SimpleNamespace(run_task_now=AsyncMock(return_value=True))
    run_intent = _hud_endpoint(scheduler, "POST", "/api/sntnl/intents/{intent_id}/run")

    out = await run_intent(_hud_req("alice"), "metrics-pull")

    assert out == {"task_id": task.id, "status": "running"}
    scheduler.run_task_now.assert_not_awaited()


def test_sntnl_term_targets_returns_labels_only(monkeypatch, authenticated_client):
    monkeypatch.setattr(
        hud_routes,
        "_ssh_targets",
        lambda: {
            "t1": {"id": "t1", "label": "4070", "argv": ["ssh", "-tt", "h1"]},
        },
    )
    response = authenticated_client.get("/api/sntnl/term/targets")
    assert response.status_code == 200
    payload = response.json()
    assert payload == {"targets": [{"id": "t1", "label": "4070"}]}


def test_sntnl_term_targets_empty_without_config(monkeypatch, authenticated_client):
    # Hermetic: the endpoint reads the machine's real settings otherwise.
    import src.settings as settings_module

    monkeypatch.setattr(settings_module, "load_settings", lambda: {})
    response = authenticated_client.get("/api/sntnl/term/targets")
    assert response.status_code == 200
    assert response.json() == {"targets": []}


def test_sntnl_term_websocket_rejects_unknown_target(monkeypatch, authenticated_client):
    import src.settings as settings_module

    monkeypatch.setattr(settings_module, "load_settings", lambda: {})
    with pytest.raises(WebSocketDisconnect) as exc:
        with authenticated_client.websocket_connect("/api/sntnl/term?target=nope") as ws:
            ws.receive_json()
            ws.receive_json()

    assert exc.value.code == 1008


def test_sntnl_term_websocket_reports_input_limit_and_stays_open(
    monkeypatch,
    authenticated_client,
):
    class FakeSession:
        def __init__(self, output):
            self.output = output

        async def write(self, data):
            if data == "too large":
                raise hud_routes.TerminalInputError("input frame exceeds 4-byte limit")
            await self.output(f"accepted: {data}")

        async def resize(self, _rows, _cols):
            return None

    class FakeManager:
        def __init__(self):
            self.closed = False

        async def create_session(self, output, **_kwargs):
            return FakeSession(output)

        async def close_session(self, _session):
            self.closed = True

    manager = FakeManager()
    monkeypatch.setattr(hud_routes, "_TERM_MANAGER", manager)

    with authenticated_client.websocket_connect("/api/sntnl/term") as websocket:
        websocket.send_json({"type": "input", "data": "too large"})
        rejected = websocket.receive_json()
        assert rejected == {
            "type": "output",
            "data": "\r\n[terminal input rejected: input frame exceeds 4-byte limit]\r\n",
        }

        websocket.send_json({"type": "input", "data": "ok"})
        assert websocket.receive_json() == {"type": "output", "data": "accepted: ok"}

    assert manager.closed is True


def test_ssh_targets_skips_malformed_settings_entries(monkeypatch):
    monkeypatch.setattr(
        "src.settings.load_settings",
        lambda: {
            "sntnl_ssh_targets": [
                {"id": "good", "label": "Lab", "host": "lab.tail.net", "port": 22},
                {"id": "badhost", "host": "-oProxyCommand=evil"},
                {"host": "no-id.example"},
                "not-a-dict",
            ]
        },
    )
    targets = hud_routes._ssh_targets()
    assert set(targets) == {"good"}
    assert targets["good"]["label"] == "Lab"
    assert targets["good"]["argv"][0] == "ssh"


def test_brain_snapshot_merges_notes_and_memories(monkeypatch):
    """Second-brain trail: notes + memories, short labels only, deep-links."""
    now = datetime(2026, 7, 6, 12, 0, tzinfo=timezone.utc)

    class _BrainDb:
        def query(self, model):
            table = getattr(model, "__tablename__", "")
            if table == "notes":
                return _FakeQuery(
                    [
                        SimpleNamespace(
                            id="note-1",
                            title="  Groceries  ",
                            archived=False,
                            owner="alice",
                            updated_at=now,
                        )
                    ]
                )
            if table == "memories":
                return _FakeQuery(
                    [
                        SimpleNamespace(
                            id="mem-1",
                            text="Operator prefers amber theme " + "x" * 80,
                            owner="alice",
                            timestamp=int(now.timestamp()),
                        )
                    ]
                )
            raise AssertionError(f"unexpected model queried: {model!r}")

        def close(self):
            pass

    monkeypatch.setattr(hud_routes, "SessionLocal", lambda: _BrainDb(), raising=False)

    items = hud_routes._brain_snapshot("alice")

    assert {item["kind"] for item in items} == {"note", "memory"}
    note = next(item for item in items if item["kind"] == "note")
    assert note == {
        "id": "note-1",
        "kind": "note",
        "title": "Groceries",
        "updated": "2026-07-06T12:00:00Z",
        "link": "/notes",
    }
    memory = next(item for item in items if item["kind"] == "memory")
    assert memory["id"] == "mem-1"
    assert memory["link"] == "/memory"
    assert len(memory["title"]) <= 57  # content truncated, never full text
    assert memory["updated"] == "2026-07-06T12:00:00Z"


def test_workspace_roots_requires_admin(monkeypatch):
    if not app_module.AUTH_ENABLED:
        pytest.skip("auth middleware was disabled when app.py was imported")
    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"alice": {"password_hash": "hash", "is_admin": True}}},
    )
    monkeypatch.setattr(app_module.auth_manager, "_sessions", {})
    client = TestClient(app_module.app, follow_redirects=False)
    response = client.get("/api/sntnl/workspace/roots")
    assert response.status_code in (302, 401, 403)


def test_workspace_unknown_root_404(monkeypatch, authenticated_client):
    monkeypatch.setattr(hud_routes, "list_roots", lambda: {})
    response = authenticated_client.get("/api/sntnl/workspace/nope/tree")
    assert response.status_code == 404


def test_workspace_tree_and_file_roundtrip(monkeypatch, authenticated_client, tmp_path):
    (tmp_path / "hello.txt").write_text("hi\n")
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )
    tree = authenticated_client.get("/api/sntnl/workspace/r1/tree")
    assert tree.status_code == 200
    assert [e["name"] for e in tree.json()["entries"]] == ["hello.txt"]

    file_resp = authenticated_client.get("/api/sntnl/workspace/r1/file", params={"path": "hello.txt"})
    assert file_resp.status_code == 200
    assert file_resp.json()["content"] == "hi\n"

    save = authenticated_client.put(
        "/api/sntnl/workspace/r1/file",
        json={"path": "hello.txt", "content": "bye\n"},
    )
    assert save.status_code == 200
    assert (tmp_path / "hello.txt").read_text() == "bye\n"

    escape = authenticated_client.get("/api/sntnl/workspace/r1/file", params={"path": "../etc/passwd"})
    assert escape.status_code == 400


def test_workspace_worktree_requires_auth_and_admin(monkeypatch, tmp_path):
    monkeypatch.setattr(workspace_worktrees, "DATA_DIR", str(tmp_path / "data"))
    if not app_module.AUTH_ENABLED:
        pytest.skip("auth middleware was disabled when app.py was imported")
    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"bob": {"password_hash": "hash", "is_admin": False}}},
    )
    monkeypatch.setattr(app_module.auth_manager, "_sessions", {})
    client = TestClient(app_module.app, follow_redirects=False)

    unauthenticated = client.post(
        "/api/sntnl/workspace/r1/worktree", json={"run_id": "run"}
    )
    assert unauthenticated.status_code == 401

    monkeypatch.setattr(
        app_module.auth_manager,
        "_sessions",
        {_TOKEN: {"username": "bob", "expiry": time.time() + 3600}},
    )
    non_admin = client.post(
        "/api/sntnl/workspace/r1/worktree",
        cookies={SESSION_COOKIE: _TOKEN},
        json={"run_id": "run"},
    )
    assert non_admin.status_code == 403


def test_workspace_worktree_unknown_root_404(
    monkeypatch, authenticated_client, tmp_path
):
    monkeypatch.setattr(workspace_worktrees, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(hud_routes, "list_roots", lambda: {})

    response = authenticated_client.post(
        "/api/sntnl/workspace/missing/worktree", json={"run_id": "run"}
    )

    assert response.status_code == 404


def test_workspace_worktree_invalid_inputs_400(
    monkeypatch, authenticated_client, tmp_path
):
    monkeypatch.setattr(workspace_worktrees, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )

    bad_body_id = authenticated_client.post(
        "/api/sntnl/workspace/r1/worktree", json={"run_id": "bad/run"}
    )
    bad_path_id = authenticated_client.get(
        "/api/sntnl/workspace/r1/worktree/bad.run/changes"
    )
    bad_paths = authenticated_client.post(
        "/api/sntnl/workspace/r1/worktree/run/transfer",
        json={"paths": "tracked.txt", "message": "bad"},
    )

    assert bad_body_id.status_code == 400
    assert bad_body_id.json()["detail"] == "invalid run_id"
    assert bad_path_id.status_code == 400
    assert bad_path_id.json()["detail"] == "invalid run_id"
    assert bad_paths.status_code == 400
    assert bad_paths.json()["detail"] == "paths list required"


def test_workspace_worktree_routes_end_to_end(
    monkeypatch, authenticated_client, tmp_path
):
    data_dir = tmp_path / "data"
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "route@test"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Route Test"], cwd=root, check=True)
    tracked = root / "tracked.txt"
    tracked.write_text("before\n")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "initial"], cwd=root, check=True)
    monkeypatch.setattr(workspace_worktrees, "DATA_DIR", str(data_dir))
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(root)}},
    )
    status_before = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout

    created = authenticated_client.post(
        "/api/sntnl/workspace/r1/worktree", json={"run_id": "route-run"}
    )
    assert created.status_code == 200
    worktree = created.json()["path"]
    with open(os.path.join(worktree, "tracked.txt"), "w") as fh:
        fh.write("after\n")

    listed = authenticated_client.get("/api/sntnl/workspace/r1/worktrees")
    assert listed.status_code == 200
    assert listed.json() == [{"run_id": "route-run", "path": worktree}]

    changed = authenticated_client.get(
        "/api/sntnl/workspace/r1/worktree/route-run/changes"
    )
    assert changed.status_code == 200
    assert [row["path"] for row in changed.json()["files"]] == ["tracked.txt"]
    assert "after" in changed.json()["files"][0]["diff"]
    assert tracked.read_text() == "before\n"
    assert subprocess.run(
        ["git", "status", "--porcelain=v1", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout == status_before

    transferred = authenticated_client.post(
        "/api/sntnl/workspace/r1/worktree/route-run/transfer",
        json={"paths": ["tracked.txt"], "message": "route transfer"},
    )
    assert transferred.status_code == 200
    assert transferred.json()["paths"] == ["tracked.txt"]
    assert tracked.read_text() == "after\n"
    assert subprocess.run(
        ["git", "show", "-s", "--format=%s", "HEAD"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip() == "route transfer"

    removed = authenticated_client.delete(
        "/api/sntnl/workspace/r1/worktree/route-run"
    )
    assert removed.status_code == 200
    assert removed.json() == {"removed": True}
    assert not os.path.exists(worktree)


def test_workspace_checkpoint_requires_auth_and_admin(monkeypatch):
    if not app_module.AUTH_ENABLED:
        pytest.skip("auth middleware was disabled when app.py was imported")

    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"bob": {"password_hash": "hash", "is_admin": False}}},
    )
    monkeypatch.setattr(app_module.auth_manager, "_sessions", {})
    client = TestClient(app_module.app, follow_redirects=False)
    unauthenticated = client.post(
        "/api/sntnl/workspace/r1/checkpoint", json={"run_id": "run", "seq": 0}
    )
    assert unauthenticated.status_code == 401

    monkeypatch.setattr(
        app_module.auth_manager,
        "_sessions",
        {_TOKEN: {"username": "bob", "expiry": time.time() + 3600}},
    )
    non_admin = client.post(
        "/api/sntnl/workspace/r1/checkpoint",
        cookies={SESSION_COOKIE: _TOKEN},
        json={"run_id": "run", "seq": 0},
    )
    assert non_admin.status_code == 403


def test_workspace_checkpoint_unknown_root_404(monkeypatch, authenticated_client):
    monkeypatch.setattr(hud_routes, "list_roots", lambda: {})
    response = authenticated_client.post(
        "/api/sntnl/workspace/nope/checkpoint", json={"run_id": "run", "seq": 0}
    )
    assert response.status_code == 404


def test_workspace_checkpoint_invalid_inputs_400(monkeypatch, authenticated_client, tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )

    bad_run = authenticated_client.post(
        "/api/sntnl/workspace/r1/checkpoint", json={"run_id": "bad/run", "seq": 0}
    )
    bad_ref = authenticated_client.post(
        "/api/sntnl/workspace/r1/checkpoint-restore", json={"ref": "HEAD"}
    )

    assert bad_run.status_code == 400
    assert bad_run.json()["detail"] == "invalid checkpoint run_id"
    assert bad_ref.status_code == 400
    assert bad_ref.json()["detail"] == "invalid checkpoint ref"


def test_workspace_checkpoint_routes_end_to_end(monkeypatch, authenticated_client, tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "route@test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Route Test"], cwd=tmp_path, check=True)
    tracked = tmp_path / "tracked.txt"
    tracked.write_text("before\n")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "initial"], cwd=tmp_path, check=True)
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )

    before = authenticated_client.post(
        "/api/sntnl/workspace/r1/checkpoint", json={"run_id": "route-run", "seq": 0}
    )
    assert before.status_code == 200
    tracked.write_text("after\n")
    created = tmp_path / "created.txt"
    created.write_text("new\n")
    after = authenticated_client.post(
        "/api/sntnl/workspace/r1/checkpoint", json={"run_id": "route-run", "seq": 1}
    )
    assert after.status_code == 200

    diff = authenticated_client.get(
        "/api/sntnl/workspace/r1/checkpoint-diff",
        params={"from_ref": before.json()["ref"], "to_ref": after.json()["ref"]},
    )
    assert diff.status_code == 200
    assert {row["path"] for row in diff.json()["files"]} == {"tracked.txt", "created.txt"}

    listed = authenticated_client.get(
        "/api/sntnl/workspace/r1/checkpoints", params={"run_id": "route-run"}
    )
    assert listed.status_code == 200
    assert [row["seq"] for row in listed.json()] == [0, 1]

    restored = authenticated_client.post(
        "/api/sntnl/workspace/r1/checkpoint-restore", json={"ref": before.json()["ref"]}
    )
    assert restored.status_code == 200
    assert tracked.read_text() == "before\n"
    assert not created.exists()
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=tmp_path, check=True, capture_output=True
    )
    assert status.stdout == b""


@pytest.fixture()
def workspace_run_db(monkeypatch, tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'workspace-runs.db'}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )
    cdb.Base.metadata.create_all(engine)
    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(hud_routes, "SessionLocal", testing_session)
    return testing_session


def test_workspace_agent_run_model_roundtrip_and_retention(
    monkeypatch, authenticated_client, workspace_run_db, tmp_path
):
    started = datetime(2026, 7, 1, 12, 0)
    before = "refs/sntnl/ckpt/oldest/0"
    after = "refs/sntnl/ckpt/oldest/1"
    db = workspace_run_db()
    try:
        oldest = WorkspaceAgentRun(
            id="oldest",
            root_id="r1",
            root_path=str(tmp_path),
            instruction="old instruction",
            status="done",
            started_at=started,
            finished_at=started,
            session_id="session-old",
            ckpt_before=before,
            ckpt_after=after,
            files_touched='["old.py"]',
            log_tail="old log",
            meta='{"source":"test"}',
        )
        db.add(oldest)
        for index in range(1, 50):
            db.add(
                WorkspaceAgentRun(
                    id=f"kept-{index:02d}",
                    root_id="r1",
                    root_path=str(tmp_path),
                    instruction=f"instruction {index}",
                    started_at=started.replace(minute=index),
                )
            )
        db.commit()
        loaded = db.query(WorkspaceAgentRun).filter(WorkspaceAgentRun.id == "oldest").one()
        assert loaded.root_path == str(tmp_path)
        assert loaded.files_touched == '["old.py"]'
        assert loaded.meta == '{"source":"test"}'
    finally:
        db.close()

    delete_refs = AsyncMock(return_value={"deleted": [before, after]})
    monkeypatch.setattr(hud_routes, "delete_checkpoint_refs", delete_refs)
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )

    created = authenticated_client.post(
        "/api/sntnl/workspace/r1/runs",
        json={
            "run_id": "newest",
            "instruction": "new instruction",
            "session_id": "session-new",
            "ckpt_before": "refs/sntnl/ckpt/newest/0",
        },
    )

    assert created.status_code == 200
    assert created.json()["status"] == "running"
    db = workspace_run_db()
    try:
        assert db.query(WorkspaceAgentRun).filter(WorkspaceAgentRun.root_id == "r1").count() == 50
        assert db.query(WorkspaceAgentRun).filter(WorkspaceAgentRun.id == "oldest").first() is None
        assert db.query(WorkspaceAgentRun).filter(WorkspaceAgentRun.id == "newest").one().root_path == str(tmp_path)
    finally:
        db.close()
    delete_refs.assert_awaited_once_with(str(tmp_path), [before, after])


def test_workspace_run_lifecycle_duplicate_and_invalid_status(
    monkeypatch, authenticated_client, workspace_run_db, tmp_path
):
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )
    body = {
        "run_id": "run-life",
        "instruction": "update the widget",
        "session_id": "session-life",
        "ckpt_before": "refs/sntnl/ckpt/run-life/0",
    }

    created = authenticated_client.post("/api/sntnl/workspace/r1/runs", json=body)
    duplicate = authenticated_client.post("/api/sntnl/workspace/r1/runs", json=body)
    invalid = authenticated_client.post(
        "/api/sntnl/workspace/runs/run-life/finish",
        json={"status": "success", "ckpt_after": None, "files_touched": [], "log_tail": ""},
    )
    finished = authenticated_client.post(
        "/api/sntnl/workspace/runs/run-life/finish",
        json={
            "status": "done",
            "ckpt_after": "refs/sntnl/ckpt/run-life/1",
            "files_touched": ["one.py", "two.js"],
            "log_tail": "completed cleanly",
        },
    )
    listed = authenticated_client.get("/api/sntnl/workspace/r1/runs")
    single = authenticated_client.get("/api/sntnl/workspace/runs/run-life")

    assert created.status_code == 200
    assert created.json()["status"] == "running"
    assert duplicate.status_code == 409
    assert invalid.status_code == 400
    assert finished.status_code == 200
    assert finished.json()["status"] == "done"
    assert finished.json()["files_touched"] == ["one.py", "two.js"]
    assert finished.json()["log_tail"] == "completed cleanly"
    assert finished.json()["finished_at"] is not None
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["runs"][0]["id"] == "run-life"
    assert single.status_code == 200
    # The single-run GET adds `active` (server-side liveness for detached
    # clients, 2026-07-21 sol-review fix) on top of the run payload.
    single_payload = single.json()
    assert single_payload.pop("active") is False
    assert single_payload == finished.json()

    db = workspace_run_db()
    try:
        stored = db.query(WorkspaceAgentRun).filter(WorkspaceAgentRun.id == "run-life").one()
        assert stored.status == "done"
        assert stored.ckpt_after == "refs/sntnl/ckpt/run-life/1"
    finally:
        db.close()


def test_workspace_run_create_meta_roundtrip_and_validation(
    monkeypatch, authenticated_client, workspace_run_db, tmp_path
):
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )
    meta = {"run_mode": "plan", "skills": ["Formatter", "Tests"]}

    created = authenticated_client.post(
        "/api/sntnl/workspace/r1/runs",
        json={
            "run_id": "run-meta",
            "instruction": "plan the widget",
            "session_id": "session-meta",
            "ckpt_before": None,
            "meta": meta,
        },
    )
    fetched = authenticated_client.get("/api/sntnl/workspace/runs/run-meta")
    rejected = authenticated_client.post(
        "/api/sntnl/workspace/r1/runs",
        json={
            "run_id": "run-bad-meta",
            "instruction": "bad metadata",
            "meta": ["not", "an", "object"],
        },
    )

    assert created.status_code == 200
    assert created.json()["meta"] == meta
    assert fetched.status_code == 200
    assert fetched.json()["meta"] == meta
    assert rejected.status_code == 400
    assert rejected.json()["detail"] == "invalid meta"

    db = workspace_run_db()
    try:
        stored = db.query(WorkspaceAgentRun).filter(WorkspaceAgentRun.id == "run-meta").one()
        assert stored.meta == json.dumps(meta)
    finally:
        db.close()


def test_workspace_run_routes_require_admin(monkeypatch):
    if not app_module.AUTH_ENABLED:
        pytest.skip("auth middleware was disabled when app.py was imported")

    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"bob": {"password_hash": "hash", "is_admin": False}}},
    )
    monkeypatch.setattr(
        app_module.auth_manager,
        "_sessions",
        {_TOKEN: {"username": "bob", "expiry": time.time() + 3600}},
    )
    client = TestClient(app_module.app, follow_redirects=False)

    response = client.post(
        "/api/sntnl/workspace/r1/runs",
        cookies={SESSION_COOKIE: _TOKEN},
        json={"run_id": "guarded", "instruction": "no", "session_id": None, "ckpt_before": None},
    )

    assert response.status_code == 403


def test_workspace_run_404s_and_run_id_validation(
    monkeypatch, authenticated_client, workspace_run_db
):
    monkeypatch.setattr(hud_routes, "list_roots", lambda: {})

    unknown_root = authenticated_client.post(
        "/api/sntnl/workspace/missing/runs",
        json={"run_id": "new", "instruction": "x", "session_id": None, "ckpt_before": None},
    )
    unknown_finish = authenticated_client.post(
        "/api/sntnl/workspace/runs/missing/finish",
        json={"status": "done", "ckpt_after": None, "files_touched": [], "log_tail": ""},
    )
    unknown_get = authenticated_client.get("/api/sntnl/workspace/runs/missing")
    unknown_delete = authenticated_client.delete("/api/sntnl/workspace/runs/missing")
    invalid_id = authenticated_client.get("/api/sntnl/workspace/runs/bad.run")

    assert unknown_root.status_code == 404
    assert unknown_finish.status_code == 404
    assert unknown_get.status_code == 404
    assert unknown_delete.status_code == 404
    assert invalid_id.status_code == 400


def test_workspace_run_list_aborts_orphan_and_persists(
    monkeypatch, authenticated_client, workspace_run_db, tmp_path
):
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )
    monkeypatch.setattr(hud_routes.agent_runs, "is_active", lambda session_id: False)
    db = workspace_run_db()
    try:
        db.add(
            WorkspaceAgentRun(
                id="orphan",
                root_id="r1",
                root_path=str(tmp_path),
                instruction="unfinished work",
                status="running",
                session_id="lost-session",
            )
        )
        db.commit()
    finally:
        db.close()

    response = authenticated_client.get("/api/sntnl/workspace/r1/runs")

    assert response.status_code == 200
    assert response.json()["runs"][0]["status"] == "aborted"
    assert response.json()["runs"][0]["finished_at"] is not None
    db = workspace_run_db()
    try:
        stored = db.query(WorkspaceAgentRun).filter(WorkspaceAgentRun.id == "orphan").one()
        assert stored.status == "aborted"
        assert stored.finished_at is not None
    finally:
        db.close()


def test_workspace_run_delete_removes_row_and_refs(
    monkeypatch, authenticated_client, workspace_run_db, tmp_path
):
    before = "refs/sntnl/ckpt/delete-me/0"
    after = "refs/sntnl/ckpt/delete-me/1"
    db = workspace_run_db()
    try:
        db.add(
            WorkspaceAgentRun(
                id="delete-me",
                root_id="vanished",
                root_path=str(tmp_path),
                instruction="temporary run",
                ckpt_before=before,
                ckpt_after=after,
            )
        )
        db.commit()
    finally:
        db.close()
    delete_refs = AsyncMock(return_value={"deleted": [before, after]})
    monkeypatch.setattr(hud_routes, "delete_checkpoint_refs", delete_refs)
    monkeypatch.setattr(hud_routes, "list_roots", lambda: {})

    response = authenticated_client.delete("/api/sntnl/workspace/runs/delete-me")

    assert response.status_code == 200
    assert response.json() == {"deleted": "delete-me"}
    db = workspace_run_db()
    try:
        assert db.query(WorkspaceAgentRun).filter(WorkspaceAgentRun.id == "delete-me").first() is None
    finally:
        db.close()
    delete_refs.assert_awaited_once_with(str(tmp_path), [before, after])


def test_workspace_run_finish_keeps_log_tail_and_caps_files(
    monkeypatch, authenticated_client, workspace_run_db, tmp_path
):
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )
    created = authenticated_client.post(
        "/api/sntnl/workspace/r1/runs",
        json={"run_id": "large", "instruction": "lots", "session_id": "s", "ckpt_before": None},
    )
    assert created.status_code == 200
    oversized = "discard-me" + ("x" * 32768)
    files = [f"file-{index}.txt" for index in range(205)]

    response = authenticated_client.post(
        "/api/sntnl/workspace/runs/large/finish",
        json={"status": "error", "ckpt_after": None, "files_touched": files, "log_tail": oversized},
    )

    assert response.status_code == 200
    assert response.json()["log_tail"] == "x" * 32768
    assert response.json()["files_touched"] == files[:200]


def test_workspace_run_meta_merge_roundtrip_and_validation(
    monkeypatch, authenticated_client, workspace_run_db, tmp_path
):
    """Review comments merge into run meta without clobbering existing keys."""
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )
    created = authenticated_client.post(
        "/api/sntnl/workspace/r1/runs",
        json={
            "run_id": "review",
            "instruction": "review me",
            "session_id": "s",
            "ckpt_before": None,
            "meta": {"run_mode": "edit"},
        },
    )
    assert created.status_code == 200

    comments = [{"path": "a.py", "line": 3, "kind": "add", "lineText": "+x", "text": "rename x"}]
    merged = authenticated_client.post(
        "/api/sntnl/workspace/runs/review/meta",
        json={"merge": {"comments": comments}},
    )
    assert merged.status_code == 200
    payload = merged.json()["meta"]
    assert payload["comments"] == comments
    assert payload["run_mode"] == "edit"  # merge, not replace

    assert (
        authenticated_client.post(
            "/api/sntnl/workspace/runs/review/meta", json={"merge": "nope"}
        ).status_code
        == 400
    )
    assert (
        authenticated_client.post(
            "/api/sntnl/workspace/runs/missing/meta", json={"merge": {}}
        ).status_code
        == 404
    )
    oversized = {"merge": {"blob": "y" * 33000}}
    assert (
        authenticated_client.post(
            "/api/sntnl/workspace/runs/review/meta", json=oversized
        ).status_code
        == 400
    )


def test_workspace_chat_hierarchy_create_constraints_and_delete_cascade(
    monkeypatch, authenticated_client, workspace_run_db, tmp_path
):
    """folder → chat → sub-chat, depth capped; delete cascades nodes only."""
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )
    post = lambda body: authenticated_client.post(  # noqa: E731
        "/api/sntnl/workspace/r1/chats", json=body
    )
    folder = post({"title": "Arc plans", "kind": "folder"})
    assert folder.status_code == 200 and folder.json()["kind"] == "folder"
    chat = post({"title": "Voice v2 plan", "parent_id": folder.json()["id"]})
    assert chat.status_code == 200
    sub = post({"title": "Execution 1", "parent_id": chat.json()["id"]})
    assert sub.status_code == 200

    # constraints
    assert post({"title": "x", "kind": "folder", "parent_id": folder.json()["id"]}).status_code == 400
    assert post({"title": "too deep", "parent_id": sub.json()["id"]}).status_code == 400
    assert post({"title": "", "kind": "chat"}).status_code == 400
    assert post({"title": "orphan", "parent_id": "wcmissing00000"}).status_code == 404

    listed = authenticated_client.get("/api/sntnl/workspace/r1/chats").json()["chats"]
    assert {c["title"] for c in listed} == {"Arc plans", "Voice v2 plan", "Execution 1"}

    deleted = authenticated_client.delete(
        f"/api/sntnl/workspace/chats/{folder.json()['id']}"
    )
    assert deleted.status_code == 200
    assert len(deleted.json()["deleted"]) == 3  # folder + chat + sub-chat
    assert authenticated_client.get("/api/sntnl/workspace/r1/chats").json()["chats"] == []


def test_workspace_chat_routes_require_admin(monkeypatch):
    if not app_module.AUTH_ENABLED:
        pytest.skip("auth middleware was disabled when app.py was imported")

    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"bob": {"password_hash": "hash", "is_admin": False}}},
    )
    monkeypatch.setattr(
        app_module.auth_manager,
        "_sessions",
        {_TOKEN: {"username": "bob", "expiry": time.time() + 3600}},
    )
    client = TestClient(app_module.app, follow_redirects=False)
    assert client.post(
        "/api/sntnl/workspace/r1/chats",
        cookies={SESSION_COOKIE: _TOKEN},
        json={"title": "x"},
    ).status_code == 403
    assert client.delete(
        "/api/sntnl/workspace/chats/wcabc123", cookies={SESSION_COOKIE: _TOKEN}
    ).status_code == 403


def test_brain_search_merges_kinds_and_keeps_labels_short(monkeypatch):
    """Second-brain search (B1): notes + memories + documents by text match,
    same short-label + deep-link row shape as the trail."""
    now = datetime(2026, 7, 6, 12, 0, tzinfo=timezone.utc)

    class _SearchDb:
        def query(self, model):
            table = getattr(model, "__tablename__", "")
            if table == "notes":
                return _FakeQuery(
                    [
                        SimpleNamespace(
                            id="note-1",
                            title="Amber theme ideas",
                            archived=False,
                            owner="alice",
                            updated_at=now,
                        )
                    ]
                )
            if table == "memories":
                return _FakeQuery(
                    [
                        SimpleNamespace(
                            id="mem-1",
                            text="Operator prefers amber theme " + "x" * 80,
                            owner="alice",
                            timestamp=int(now.timestamp()),
                        )
                    ]
                )
            if table == "sessions":
                return _FakeQuery(
                    [
                        SimpleNamespace(
                            id="sess-1",
                            name="Amber HUD polish",
                            owner="alice",
                            archived=False,
                            updated_at=now,
                        )
                    ]
                )
            if table == "documents":
                return _FakeQuery(
                    [
                        SimpleNamespace(
                            id="doc-1",
                            title="Amber palette notes",
                            owner="alice",
                            updated_at=now,
                            created_at=now,
                        )
                    ]
                )
            raise AssertionError(f"unexpected model queried: {model!r}")

        def close(self):
            pass

    monkeypatch.setattr(hud_routes, "SessionLocal", lambda: _SearchDb(), raising=False)
    monkeypatch.setattr(hud_routes, "_owner_session_filter", lambda q, user: q, raising=False)
    # vault rows come from the chroma-backed indexer — stubbed here so the
    # unit test never depends on a live service (covered in test_vault_index).
    monkeypatch.setattr(
        hud_routes,
        "_vault_rows",
        lambda q: [{"id": "v.md", "kind": "vault", "title": "v.md", "updated": None, "link": "/sntnl"}],
        raising=False,
    )

    rows = hud_routes._brain_search("alice", "amber")

    assert {row["kind"] for row in rows} == {"note", "memory", "document", "session", "vault"}
    session = next(r for r in rows if r["kind"] == "session")
    assert session["link"] == "/classic#session-sess-1"
    for row in rows:
        assert set(row) == {"id", "kind", "title", "updated", "link"}
        assert len(row["title"]) <= 57
    note = next(r for r in rows if r["kind"] == "note")
    assert note["link"] == "/notes"
    doc = next(r for r in rows if r["kind"] == "document")
    assert doc["link"] == "/documents"


def test_brain_search_rejects_blank_and_tiny_queries():
    assert hud_routes._brain_search("alice", "") == []
    assert hud_routes._brain_search("alice", " a ") == []


def test_brain_search_route_requires_auth():
    if not app_module.AUTH_ENABLED:
        pytest.skip("auth middleware was disabled when app.py was imported")
    client = TestClient(app_module.app, follow_redirects=False)
    response = client.get("/api/sntnl/brain/search", params={"q": "amber"})
    assert response.status_code in (307, 401, 403)


# ── 2026-07-21 QA sweep: contract tests for the enhancement-pass routes ──

def test_workspace_files_and_search_require_auth(monkeypatch):
    if not app_module.AUTH_ENABLED:
        pytest.skip("auth middleware was disabled when app.py was imported")
    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"alice": {"password_hash": "hash", "is_admin": True}}},
    )
    monkeypatch.setattr(app_module.auth_manager, "_sessions", {})
    client = TestClient(app_module.app, follow_redirects=False)
    assert client.get("/api/sntnl/workspace/r1/files").status_code in (302, 401, 403)
    assert client.get("/api/sntnl/workspace/r1/search", params={"q": "abc"}).status_code in (302, 401, 403)
    assert client.get("/api/sntnl/fuel").status_code in (302, 401, 403)
    assert client.post("/api/sntnl/workspace/runs/x1/explain").status_code in (302, 401, 403)


def test_workspace_files_lists_and_prunes_heavy_dirs(monkeypatch, authenticated_client, tmp_path):
    (tmp_path / "a.txt").write_text("alpha\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("beta\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "junk.js").write_text("nope\n")
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )
    resp = authenticated_client.get("/api/sntnl/workspace/r1/files")
    assert resp.status_code == 200
    payload = resp.json()
    assert "a.txt" in payload["files"]
    assert "sub/b.py" in payload["files"]
    assert all("node_modules" not in f for f in payload["files"])
    assert payload["truncated"] is False


def test_workspace_search_finds_line_and_validates_query(monkeypatch, authenticated_client, tmp_path):
    (tmp_path / "notes.txt").write_text("first line\nthe amber needle here\nlast\n")
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01needle")
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )
    resp = authenticated_client.get("/api/sntnl/workspace/r1/search", params={"q": "Amber Needle"})
    assert resp.status_code == 200
    matches = resp.json()["matches"]
    assert {"path": "notes.txt", "line": 2, "text": "the amber needle here"} in matches
    # binary files never match
    assert all(m["path"] != "blob.bin" for m in matches)
    # bounds: too-short query rejected
    assert authenticated_client.get(
        "/api/sntnl/workspace/r1/search", params={"q": "a"}
    ).status_code == 400


def test_run_explain_guards(monkeypatch, authenticated_client, workspace_run_db):
    resp = authenticated_client.post("/api/sntnl/workspace/runs/nope404/explain")
    assert resp.status_code == 404


def test_autopilot_require_gate_persists_and_validates(
    monkeypatch, authenticated_client, workspace_run_db
):
    from core.database import WorkspaceChat
    session = workspace_run_db()
    try:
        session.merge(WorkspaceChat(id="qagate1", root_id="r1", kind="chat", title="qa"))
        session.commit()
    finally:
        session.close()
    bad = authenticated_client.post(
        "/api/sntnl/workspace/chats/qagate1/autopilot",
        json={"on": True, "require_gate": "yes"},
    )
    assert bad.status_code == 400
    ok = authenticated_client.post(
        "/api/sntnl/workspace/chats/qagate1/autopilot",
        json={"on": True, "require_gate": True},
    )
    assert ok.status_code == 200
    assert ok.json()["meta"]["autopilot"]["require_gate"] is True
    # omitting require_gate preserves the previous value
    keep = authenticated_client.post(
        "/api/sntnl/workspace/chats/qagate1/autopilot", json={"on": False}
    )
    assert keep.status_code == 200
    assert keep.json()["meta"]["autopilot"]["require_gate"] is True


def test_fuel_shape(monkeypatch, authenticated_client):
    resp = authenticated_client.get("/api/sntnl/fuel")
    assert resp.status_code == 200
    payload = resp.json()
    assert "codex" in payload and "anthropic" in payload
