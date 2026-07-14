"""Upgrade fixtures for the data-preserving Chunk 2 database migrations."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import core.database as cdb


_NOW = "2026-07-13 10:00:00"


@pytest.fixture
def upgrade_database(tmp_path, monkeypatch):
    db_path = tmp_path / "legacy.db"
    database_url = f"sqlite:///{db_path}"
    test_engine = create_engine(
        database_url,
        connect_args={"check_same_thread": False},
    )
    monkeypatch.setattr(cdb, "DATABASE_URL", database_url)
    monkeypatch.setattr(cdb, "engine", test_engine)
    monkeypatch.setattr(
        cdb,
        "SessionLocal",
        sessionmaker(autocommit=False, autoflush=False, bind=test_engine),
    )
    monkeypatch.setattr(cdb, "_initialized_database_key", None)
    yield db_path, test_engine
    test_engine.dispose()


def _unique_index_columns(connection, table_name: str) -> set[tuple[str, ...]]:
    indexes = connection.exec_driver_sql(f'PRAGMA index_list("{table_name}")').fetchall()
    return {
        tuple(
            row[2]
            for row in connection.exec_driver_sql(
                f'PRAGMA index_info("{index[1]}")'
            ).fetchall()
        )
        for index in indexes
        if index[2]
    }


def test_legacy_scheduled_tasks_upgrade_preserves_tasks_runs_schema_and_fk(upgrade_database):
    db_path, engine = upgrade_database
    connection = sqlite3.connect(db_path)
    connection.executescript(
        """
        PRAGMA foreign_keys=ON;
        CREATE TABLE scheduled_tasks (
            id VARCHAR PRIMARY KEY,
            owner VARCHAR,
            name VARCHAR NOT NULL,
            prompt TEXT NOT NULL,
            schedule VARCHAR NOT NULL,
            scheduled_time VARCHAR NOT NULL,
            scheduled_day INTEGER,
            scheduled_date DATETIME,
            next_run DATETIME,
            last_run DATETIME,
            status VARCHAR,
            output_target VARCHAR,
            session_id VARCHAR,
            model VARCHAR,
            endpoint_url VARCHAR,
            run_count INTEGER,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        );
        CREATE TABLE task_runs (
            id VARCHAR PRIMARY KEY,
            task_id VARCHAR NOT NULL,
            started_at DATETIME NOT NULL,
            finished_at DATETIME,
            status VARCHAR,
            result TEXT,
            error TEXT,
            tokens_used INTEGER,
            steps TEXT,
            FOREIGN KEY(task_id) REFERENCES scheduled_tasks(id) ON DELETE CASCADE
        );
        CREATE INDEX ix_task_runs_task ON task_runs(task_id, started_at);
        """
    )
    connection.execute(
        "INSERT INTO scheduled_tasks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "task-1", "alice", "Legacy task", "keep prompt", "daily", "09:30",
            None, None, None, None, "active", "session", None, "model-a",
            "https://models.example/v1", 3, _NOW, _NOW,
        ),
    )
    connection.execute(
        "INSERT INTO task_runs VALUES (?,?,?,?,?,?,?,?,?)",
        (
            "run-1", "task-1", _NOW, _NOW, "success", "history survives",
            None, 321, '[{"tool":"calendar"}]',
        ),
    )
    connection.commit()
    connection.close()

    cdb.init_db()

    with engine.connect() as db:
        task = db.exec_driver_sql(
            "SELECT id, name, prompt, model, endpoint_url, run_count, "
            "email_results, notifications_enabled FROM scheduled_tasks"
        ).one()
        run = db.exec_driver_sql(
            "SELECT id, task_id, result, tokens_used, steps FROM task_runs"
        ).one()
        assert tuple(task[:6]) == (
            "task-1", "Legacy task", "keep prompt", "model-a",
            "https://models.example/v1", 3,
        )
        assert tuple(task[6:]) == (1, 1)
        assert tuple(run) == (
            "run-1", "task-1", "history survives", 321,
            '[{"tool":"calendar"}]',
        )

        task_columns = {
            row[1] for row in db.exec_driver_sql("PRAGMA table_info(scheduled_tasks)")
        }
        assert task_columns == {
            column.name for column in cdb.ScheduledTask.__table__.columns
        }
        task_indexes = {
            row[1] for row in db.exec_driver_sql("PRAGMA index_list(scheduled_tasks)")
        }
        assert {index.name for index in cdb.ScheduledTask.__table__.indexes} <= task_indexes
        assert ("webhook_token",) in _unique_index_columns(db, "scheduled_tasks")

        foreign_keys = db.exec_driver_sql("PRAGMA foreign_key_list(task_runs)").fetchall()
        assert any(
            row[2] == "scheduled_tasks"
            and row[3] == "task_id"
            and row[4] == "id"
            and row[6].upper() == "CASCADE"
            for row in foreign_keys
        )
        assert db.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
        assert db.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1


def test_failed_scheduled_task_rebuild_rolls_back_without_losing_history(upgrade_database):
    db_path, engine = upgrade_database
    connection = sqlite3.connect(db_path)
    connection.executescript(
        """
        PRAGMA foreign_keys=ON;
        CREATE TABLE scheduled_tasks (
            id VARCHAR PRIMARY KEY,
            name VARCHAR NOT NULL,
            prompt TEXT NOT NULL,
            schedule VARCHAR NOT NULL,
            scheduled_time VARCHAR NOT NULL,
            webhook_token VARCHAR,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        );
        CREATE TABLE task_runs (
            id VARCHAR PRIMARY KEY,
            task_id VARCHAR NOT NULL,
            started_at DATETIME NOT NULL,
            result TEXT,
            FOREIGN KEY(task_id) REFERENCES scheduled_tasks(id) ON DELETE CASCADE
        );
        """
    )
    for suffix in ("a", "b"):
        connection.execute(
            "INSERT INTO scheduled_tasks VALUES (?,?,?,?,?,?,?,?)",
            (
                f"task-{suffix}", f"Task {suffix}", "prompt", "daily", "09:00",
                "duplicate-token", _NOW, _NOW,
            ),
        )
        connection.execute(
            "INSERT INTO task_runs VALUES (?,?,?,?)",
            (f"run-{suffix}", f"task-{suffix}", _NOW, f"result-{suffix}"),
        )
    connection.commit()
    connection.close()

    with pytest.raises(sqlite3.IntegrityError, match="webhook_token"):
        cdb.init_db()

    with engine.connect() as db:
        assert db.exec_driver_sql("SELECT COUNT(*) FROM scheduled_tasks").scalar_one() == 2
        assert db.exec_driver_sql("SELECT COUNT(*) FROM task_runs").scalar_one() == 2
        assert db.exec_driver_sql(
            "SELECT result FROM task_runs ORDER BY id"
        ).scalars().all() == ["result-a", "result-b"]
        prompt_info = {
            row[1]: row for row in db.exec_driver_sql("PRAGMA table_info(scheduled_tasks)")
        }
        assert prompt_info["prompt"][3] == 1
        tables = {
            row[0]
            for row in db.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "_new_scheduled_tasks" not in tables
        assert "_new_task_runs" not in tables
        assert db.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1


def test_legacy_model_endpoints_upgrade_maps_url_and_preserves_rows(upgrade_database):
    db_path, engine = upgrade_database
    connection = sqlite3.connect(db_path)
    connection.executescript(
        """
        CREATE TABLE model_endpoints (
            id VARCHAR PRIMARY KEY,
            name VARCHAR NOT NULL,
            url VARCHAR NOT NULL,
            api_key TEXT,
            is_enabled BOOLEAN,
            hidden_models TEXT,
            cached_models TEXT,
            model_type VARCHAR,
            owner VARCHAR,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        );
        """
    )
    connection.executemany(
        "INSERT INTO model_endpoints VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [
            (
                "endpoint-1", "Primary", "https://one.example/v1", "provider-key-1",
                1, '["hidden-a"]', '["model-a"]', "llm", "alice", _NOW, _NOW,
            ),
            (
                "endpoint-2", "Images", "https://two.example/v1", "provider-key-2",
                0, "[]", '["image-a"]', "image", "bob", _NOW, _NOW,
            ),
        ],
    )
    connection.commit()
    connection.close()

    cdb.init_db()

    session = cdb.SessionLocal()
    try:
        endpoints = session.query(cdb.ModelEndpoint).order_by(cdb.ModelEndpoint.id).all()
        assert [endpoint.id for endpoint in endpoints] == ["endpoint-1", "endpoint-2"]
        assert [endpoint.name for endpoint in endpoints] == ["Primary", "Images"]
        assert [endpoint.base_url for endpoint in endpoints] == [
            "https://one.example/v1", "https://two.example/v1",
        ]
        assert [endpoint.api_key for endpoint in endpoints] == [
            "provider-key-1", "provider-key-2",
        ]
        assert [endpoint.is_enabled for endpoint in endpoints] == [True, False]
        assert [endpoint.hidden_models for endpoint in endpoints] == ['["hidden-a"]', "[]"]
        assert [endpoint.cached_models for endpoint in endpoints] == ['["model-a"]', '["image-a"]']
        assert [endpoint.model_type for endpoint in endpoints] == ["llm", "image"]
        assert [endpoint.owner for endpoint in endpoints] == ["alice", "bob"]
    finally:
        session.close()

    with engine.connect() as db:
        columns = {row[1] for row in db.exec_driver_sql("PRAGMA table_info(model_endpoints)")}
        assert "url" not in columns
        assert columns == {column.name for column in cdb.ModelEndpoint.__table__.columns}


def test_legacy_calendar_events_gain_surrogate_ids_and_calendar_scoped_uniqueness(
    upgrade_database,
):
    db_path, engine = upgrade_database
    connection = sqlite3.connect(db_path)
    connection.executescript(
        """
        PRAGMA foreign_keys=ON;
        CREATE TABLE calendars (
            id VARCHAR PRIMARY KEY,
            owner VARCHAR,
            name VARCHAR NOT NULL,
            color VARCHAR,
            source VARCHAR,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        );
        CREATE TABLE calendar_events (
            uid VARCHAR PRIMARY KEY,
            calendar_id VARCHAR NOT NULL,
            summary VARCHAR NOT NULL,
            description TEXT,
            location VARCHAR,
            dtstart DATETIME NOT NULL,
            dtend DATETIME NOT NULL,
            all_day BOOLEAN,
            rrule VARCHAR,
            color VARCHAR,
            status VARCHAR,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            FOREIGN KEY(calendar_id) REFERENCES calendars(id)
        );
        CREATE TABLE caldav_deleted_events (
            uid VARCHAR PRIMARY KEY,
            owner VARCHAR,
            calendar_id VARCHAR,
            remote_href VARCHAR,
            remote_etag VARCHAR,
            caldav_base_url VARCHAR,
            summary VARCHAR,
            last_error TEXT,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        );
        """
    )
    connection.executemany(
        "INSERT INTO calendars VALUES (?,?,?,?,?,?,?)",
        [
            ("cal-a", "alice", "Account A", "#111111", "caldav", _NOW, _NOW),
            ("cal-b", "alice", "Account B", "#222222", "caldav", _NOW, _NOW),
        ],
    )
    connection.execute(
        "INSERT INTO calendar_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "shared@service", "cal-a", "Existing event", "details", "Room 1",
            _NOW, _NOW, 0, "", "#111111", "confirmed", _NOW, _NOW,
        ),
    )
    connection.execute(
        "INSERT INTO caldav_deleted_events VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            "deleted@service", "alice", "cal-a", "https://dav/a/deleted.ics",
            '"etag-a"', "https://dav/a/", "Deleted event", None, _NOW, _NOW,
        ),
    )
    connection.commit()
    connection.close()

    cdb.init_db()

    with engine.begin() as db:
        migrated = db.exec_driver_sql(
            "SELECT id, uid, calendar_id, summary, description, location "
            "FROM calendar_events"
        ).one()
        assert isinstance(migrated.id, int)
        assert tuple(migrated[1:]) == (
            "shared@service", "cal-a", "Existing event", "details", "Room 1",
        )
        tombstone = db.exec_driver_sql(
            "SELECT id, uid, calendar_id, remote_href FROM caldav_deleted_events"
        ).one()
        assert isinstance(tombstone.id, int)
        assert tuple(tombstone[1:]) == (
            "deleted@service", "cal-a", "https://dav/a/deleted.ics",
        )

        event_primary_key = {
            row[1] for row in db.exec_driver_sql("PRAGMA table_info(calendar_events)")
            if row[5]
        }
        assert event_primary_key == {"id"}
        assert ("calendar_id", "uid") in _unique_index_columns(db, "calendar_events")
        assert ("calendar_id", "uid") in _unique_index_columns(db, "caldav_deleted_events")

        db.exec_driver_sql(
            "INSERT INTO calendar_events "
            "(uid, calendar_id, summary, dtstart, dtend, is_utc, created_at, updated_at) "
            "VALUES ('shared@service', 'cal-b', 'Same UID, other calendar', "
            "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        )
        assert db.exec_driver_sql(
            "SELECT COUNT(*) FROM calendar_events WHERE uid='shared@service'"
        ).scalar_one() == 2


def test_importing_core_database_does_not_create_database_file(tmp_path):
    database_path = tmp_path / "import-only.db"
    data_path = tmp_path / "data"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{database_path}"
    env["ODYSSEUS_DATA_DIR"] = str(data_path)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import core; "
            "assert core.constants.__name__ == 'core.constants'; "
            "assert core.database.__name__ == 'core.database'; "
            "assert core.platform_compat.__name__ == 'core.platform_compat'; "
            "import core.atomic_io; "
            "from core import AuthManager, SessionManager",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert not database_path.exists()
    assert not data_path.exists()


def test_app_startup_initializes_database_before_table_and_session_use(tmp_path):
    """The real app startup coroutine must initialize before its first DB use.

    Run this in an isolated interpreter because importing ``app`` constructs its
    process-wide managers and route graph. Chroma-backed managers are replaced
    with inert stand-ins before that import, and startup deliberately stops at
    session hydration, before any background task or external service starts.
    """
    database_path = tmp_path / "startup-order.db"
    data_path = tmp_path / "data"
    env = os.environ.copy()
    env.update({
        "AUTH_ENABLED": "false",
        "DATABASE_URL": f"sqlite:///{database_path}",
        "ODYSSEUS_DATA_DIR": str(data_path),
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    script = textwrap.dedent(
        """
        import asyncio
        import socket

        def _forbid_network(*args, **kwargs):
            raise AssertionError("startup-order test attempted network access")

        socket.create_connection = _forbid_network

        import src.rag_singleton as rag_singleton
        rag_singleton.get_rag_manager = lambda: None

        import src.memory_vector as memory_vector

        class _OfflineVectorStore:
            healthy = False

            def __init__(self, *args, **kwargs):
                pass

        memory_vector.MemoryVectorStore = _OfflineVectorStore

        import app as app_module
        import core.database as database

        events = []

        def _init_db():
            events.append("init_db")

        class _Query:
            def filter(self, *args, **kwargs):
                return self

            def all(self):
                return []

            def delete(self):
                raise AssertionError("empty incognito query unexpectedly deleted rows")

        class _DatabaseSession:
            def query(self, *args, **kwargs):
                return _Query()

            def close(self):
                pass

        def _session_factory():
            assert events == ["init_db"], events
            events.append("table_use")
            return _DatabaseSession()

        class _StopAfterHydration(Exception):
            pass

        def _load_sessions():
            assert events == ["init_db", "table_use"], events
            events.append("session_load")
            raise _StopAfterHydration

        app_module.init_db = _init_db
        app_module.webhook_manager.set_loop = lambda loop: None
        database.SessionLocal = _session_factory
        app_module.session_manager.load_sessions = _load_sessions

        try:
            asyncio.run(app_module._startup_event())
        except _StopAfterHydration:
            pass
        else:
            raise AssertionError("startup did not reach deferred session hydration")

        assert events == ["init_db", "table_use", "session_load"], events
        """
    )
    subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


def test_session_manager_can_defer_database_load(monkeypatch):
    from core import session_manager as session_manager_module

    def _unexpected_database_access():
        raise AssertionError("SessionManager touched the database before startup init")

    monkeypatch.setattr(session_manager_module, "SessionLocal", _unexpected_database_access)
    manager = session_manager_module.SessionManager(load_sessions=False)
    assert manager.sessions == {}
