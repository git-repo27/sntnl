"""Chunk 3 acceptance coverage for transient chats and DB-backed sidebars."""

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

import core.database as cdb
import core.session_manager as session_manager_module
from core.database import ChatMessage as DbChatMessage
from core.database import Session as DbSession
from core.models import (
    ChatMessage,
    get_session_manager_instance,
    set_session_manager_instance,
)
from core.session_manager import SessionManager
import routes.session_routes as session_routes
import routes.chat_routes as chat_routes
import routes.history.history_routes as history_routes


@pytest.fixture
def session_db(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'sessions.db'}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )
    cdb.Base.metadata.create_all(engine)
    local = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    monkeypatch.setattr(session_manager_module, "SessionLocal", local)
    monkeypatch.setattr(session_routes, "SessionLocal", local)
    monkeypatch.setattr(history_routes, "SessionLocal", local)

    previous_manager = get_session_manager_instance()
    manager = SessionManager(load_sessions=False)
    set_session_manager_instance(manager)
    yield local, manager
    set_session_manager_instance(previous_manager)
    engine.dispose()


def _route(router, path: str, method: str):
    return next(
        route.endpoint
        for route in router.routes
        if getattr(route, "path", "") == path
        and method in getattr(route, "methods", set())
    )


def _list_sessions(monkeypatch, manager, user: str, *, active_ids=()):
    from src import agent_runs

    monkeypatch.setattr(session_routes, "effective_user", lambda request: user)
    monkeypatch.setattr(session_routes, "_auth_disabled", lambda: False)
    monkeypatch.setattr(
        agent_runs,
        "is_active",
        lambda session_id: session_id in set(active_ids),
    )
    endpoint = _route(
        session_routes.setup_session_routes(manager, {}),
        "/api/sessions",
        "GET",
    )
    return endpoint(request=SimpleNamespace())


def test_incognito_turn_keeps_messages_in_memory_only(session_db, monkeypatch):
    local, manager = session_db
    monkeypatch.setattr(session_routes, "effective_user", lambda request: "alice")

    import src.event_bus as event_bus

    monkeypatch.setattr(event_bus, "fire_event", lambda *args, **kwargs: None)
    create = _route(
        session_routes.setup_session_routes(manager, {}),
        "/api/session",
        "POST",
    )
    response = create(
        request=SimpleNamespace(),
        name="Nobody",
        endpoint_url="",
        model="model-a",
        rag=None,
        skip_validation="true",
        api_key="",
        endpoint_id="",
        transient="true",
    )

    assert response.transient is True
    session = manager.sessions[response.id]
    session.add_message(ChatMessage("user", "private question"))
    session.add_message(ChatMessage("assistant", "private answer"))

    assert [message.content for message in session.history] == [
        "private question",
        "private answer",
    ]
    assert all(not (message.metadata or {}).get("unsaved") for message in session.history)

    db = local()
    try:
        row = db.query(DbSession).filter(DbSession.id == response.id).one()
        assert row.transient is True
        assert row.message_count == 0
        assert db.query(DbChatMessage).filter(
            DbChatMessage.session_id == response.id
        ).count() == 0
    finally:
        db.close()


def test_later_success_does_not_count_an_earlier_unsaved_message(
    session_db,
    monkeypatch,
):
    local, manager = session_db
    session = manager.create_session(
        "durable-count",
        "Chat",
        "http://model.test",
        "model-a",
        owner="alice",
    )

    transactions = []

    def sometimes_failing_session():
        db = local()
        transactions.append(db)
        if len(transactions) <= 2:
            db.commit = lambda: (_ for _ in ()).throw(
                RuntimeError("forced commit failure")
            )
        return db

    monkeypatch.setattr(
        session_manager_module, "SessionLocal", sometimes_failing_session
    )
    first = ChatMessage("user", "live only")
    second = ChatMessage("assistant", "durable")

    assert session.add_message(first) is False
    assert first.metadata["unsaved"] is True
    assert session.add_message(second) is True
    assert second.metadata.get("_db_id")
    assert len({id(transaction) for transaction in transactions}) == 3

    db = local()
    try:
        row = db.query(DbSession).filter(DbSession.id == session.id).one()
        assert row.message_count == 1
        assert db.query(DbChatMessage).filter(
            DbChatMessage.session_id == session.id
        ).count() == 1
    finally:
        db.close()


def test_recent_transient_session_survives_other_users_list_request(
    session_db,
    monkeypatch,
):
    local, manager = session_db
    session = manager.create_session(
        "alice-live",
        "Nobody",
        "http://model.test",
        "model-a",
        owner="alice",
        transient=True,
    )
    session.add_message(ChatMessage("user", "still here"))

    manager.create_session(
        "alice-expired",
        "Nobody",
        "http://model.test",
        "model-a",
        owner="alice",
        transient=True,
    )
    old = cdb.utcnow_naive() - timedelta(
        minutes=session_routes.TRANSIENT_SESSION_LEASE_MINUTES + 1
    )
    recent = cdb.utcnow_naive()
    db = local()
    try:
        live = db.query(DbSession).filter(DbSession.id == "alice-live").one()
        live.created_at = old
        live.last_accessed = recent
        expired = db.query(DbSession).filter(DbSession.id == "alice-expired").one()
        expired.created_at = old
        expired.last_accessed = old
        db.commit()
    finally:
        db.close()

    returned = _list_sessions(monkeypatch, manager, "bob")
    assert returned == []

    db = local()
    try:
        assert db.query(DbSession).filter(DbSession.id == "alice-live").one().transient
        # Bob may not purge even an actually expired transient row owned by Alice.
        assert db.query(DbSession).filter(DbSession.id == "alice-expired").one()
    finally:
        db.close()

    _list_sessions(monkeypatch, manager, "alice")
    db = local()
    try:
        # Alice's old-but-recently-active chat survives; only her expired one goes.
        assert db.query(DbSession).filter(DbSession.id == "alice-live").one()
        assert db.query(DbSession).filter(
            DbSession.id == "alice-expired"
        ).first() is None
    finally:
        db.close()


@pytest.mark.asyncio
async def test_paginated_transient_history_comes_from_live_memory_only(
    session_db,
    monkeypatch,
):
    local, manager = session_db
    session = manager.create_session(
        "alice-private-history",
        "Nobody",
        "http://model.test",
        "model-a",
        owner="alice",
        transient=True,
    )
    session.add_message(ChatMessage("user", "private question"))
    session.add_message(ChatMessage("assistant", "private answer"))

    monkeypatch.setattr(
        history_routes, "_verify_session_owner", lambda request, session_id: None
    )
    endpoint = _route(
        history_routes.setup_history_routes(manager),
        "/api/history/{session_id}",
        "GET",
    )
    payload = await endpoint(
        request=SimpleNamespace(),
        session_id=session.id,
        limit=50,
        offset=None,
    )

    assert [entry["content"] for entry in payload["history"]] == [
        "private question",
        "private answer",
    ]
    assert payload["total"] == 2
    db = local()
    try:
        assert db.query(DbChatMessage).filter(
            DbChatMessage.session_id == session.id
        ).count() == 0
    finally:
        db.close()


def test_abandoned_owner_transient_session_is_purged(session_db, monkeypatch):
    local, manager = session_db
    manager.create_session(
        "alice-abandoned",
        "Nobody",
        "http://model.test",
        "model-a",
        owner="alice",
        transient=True,
    )
    old = cdb.utcnow_naive() - timedelta(
        minutes=session_routes.TRANSIENT_SESSION_LEASE_MINUTES + 1
    )
    db = local()
    try:
        row = db.query(DbSession).filter(DbSession.id == "alice-abandoned").one()
        row.created_at = old
        row.last_accessed = old
        db.commit()
    finally:
        db.close()

    assert _list_sessions(monkeypatch, manager, "alice") == []

    db = local()
    try:
        assert db.query(DbSession).filter(
            DbSession.id == "alice-abandoned"
        ).first() is None
    finally:
        db.close()
    assert "alice-abandoned" not in manager.sessions


def test_expired_transient_session_with_active_run_is_not_purged(
    session_db,
    monkeypatch,
):
    local, manager = session_db
    manager.create_session(
        "alice-running",
        "Nobody",
        "http://model.test",
        "model-a",
        owner="alice",
        transient=True,
    )
    old = cdb.utcnow_naive() - timedelta(hours=1)
    db = local()
    try:
        row = db.query(DbSession).filter(DbSession.id == "alice-running").one()
        row.created_at = old
        row.last_accessed = old
        db.commit()
    finally:
        db.close()

    _list_sessions(monkeypatch, manager, "alice", active_ids={"alice-running"})

    db = local()
    try:
        assert db.query(DbSession).filter(DbSession.id == "alice-running").one()
    finally:
        db.close()


def test_sidebar_reads_all_owner_sessions_from_db_after_manager_restart(
    session_db,
    monkeypatch,
):
    local, _manager = session_db
    now = cdb.utcnow_naive()
    db = local()
    try:
        for index in range(105):
            db.add(DbSession(
                id=f"alice-{index:03d}",
                owner="alice",
                name=f"Alice chat {index:03d}",
                endpoint_url="http://model.test",
                model="model-a",
                archived=False,
                transient=False,
                message_count=1,
                last_accessed=now - timedelta(seconds=index),
                last_message_at=now - timedelta(seconds=index),
            ))
        for index in range(7):
            db.add(DbSession(
                id=f"bob-{index:03d}",
                owner="bob",
                name=f"Bob chat {index:03d}",
                endpoint_url="http://model.test",
                model="model-b",
                archived=False,
                transient=False,
                message_count=1,
                last_accessed=now - timedelta(seconds=index),
                last_message_at=now - timedelta(seconds=index),
            ))
        db.commit()
    finally:
        db.close()

    restarted = SessionManager(load_sessions=True)
    assert len(restarted.sessions) == 100  # startup cache remains only a subset

    alice_rows = _list_sessions(monkeypatch, restarted, "alice")
    bob_rows = _list_sessions(monkeypatch, restarted, "bob")
    assert {row["id"] for row in alice_rows} == {
        f"alice-{index:03d}" for index in range(105)
    }
    assert {row["id"] for row in bob_rows} == {
        f"bob-{index:03d}" for index in range(7)
    }


def test_transient_column_migration_scrubs_legacy_rows_only_once(
    tmp_path,
    monkeypatch,
):
    db_path = tmp_path / "legacy-incognito.db"
    engine = create_engine(f"sqlite:///{db_path}")
    monkeypatch.setattr(cdb, "engine", engine)

    with engine.begin() as db:
        db.exec_driver_sql(
            "CREATE TABLE sessions ("
            "id VARCHAR PRIMARY KEY, name VARCHAR NOT NULL, owner VARCHAR, "
            "last_accessed DATETIME)"
        )
        db.exec_driver_sql(
            "CREATE TABLE chat_messages ("
            "id VARCHAR PRIMARY KEY, session_id VARCHAR NOT NULL, content TEXT)"
        )
        db.exec_driver_sql(
            "INSERT INTO sessions VALUES "
            "('legacy-private', 'Nobody', 'alice', CURRENT_TIMESTAMP), "
            "('durable', 'Project notes', 'alice', CURRENT_TIMESTAMP)"
        )
        db.exec_driver_sql(
            "INSERT INTO chat_messages VALUES "
            "('private-message', 'legacy-private', 'secret'), "
            "('durable-message', 'durable', 'keep')"
        )

    cdb._migrate_add_session_transient_column_and_scrub()

    with engine.begin() as db:
        columns = {
            row[1] for row in db.exec_driver_sql("PRAGMA table_info(sessions)")
        }
        assert "transient" in columns
        assert db.exec_driver_sql(
            "SELECT id FROM sessions ORDER BY id"
        ).scalars().all() == ["durable"]
        assert db.exec_driver_sql(
            "SELECT id FROM chat_messages ORDER BY id"
        ).scalars().all() == ["durable-message"]
        # This is a normal post-upgrade row whose title happens to match the
        # old convention; a later startup must not scrub it by name.
        db.exec_driver_sql(
            "INSERT INTO sessions (id, name, owner, last_accessed, transient) "
            "VALUES ('named-incognito', 'Incognito', 'alice', CURRENT_TIMESTAMP, 0)"
        )

    cdb._migrate_add_session_transient_column_and_scrub()

    with engine.connect() as db:
        assert db.exec_driver_sql(
            "SELECT COUNT(*) FROM sessions WHERE id = 'named-incognito'"
        ).scalar_one() == 1
    engine.dispose()


def test_frontend_sends_and_trusts_explicit_transient_flag():
    repo = Path(__file__).resolve().parents[1]
    source = (
        repo / "static" / "js" / "sessions.js"
    ).read_text(encoding="utf-8")
    assert "fd.append('transient', isIncognito ? 'true' : 'false')" in source
    assert "if (payload.transient && payload.id)" in source
    assert "if (payload.transient) Storage.remove('lastSessionId')" in source
    assert "if (incognitoChk?.checked)" in source

    app_source = (repo / "static" / "app.js").read_text(encoding="utf-8")
    assert "ws.classList.contains('hidden') && !chk.checked" in app_source

    for relative in (
        "static/js/compare/index.js",
        "static/js/compare/stream.js",
        "static/js/compare/panes.js",
    ):
        compare_source = (repo / relative).read_text(encoding="utf-8")
        assert "fd.append('transient', 'true')" in compare_source


def test_client_cannot_label_a_durable_session_as_incognito():
    with pytest.raises(HTTPException) as error:
        chat_routes._resolve_transient_mode(SimpleNamespace(transient=False), True)
    assert getattr(error.value, "status_code", None) == 409
    assert chat_routes._resolve_transient_mode(
        SimpleNamespace(transient=True), False
    ) is True
