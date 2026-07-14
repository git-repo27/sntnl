import json
from types import SimpleNamespace
from unittest.mock import MagicMock

from core.models import ChatMessage
from core.session_manager import SessionManager
import core.session_manager as SM
from routes.chat_helpers import message_persistence_error_event


def _manager_with(sessions):
    manager = SessionManager.__new__(SessionManager)
    manager.sessions = dict(sessions)
    return manager


def _session_local(parent_row):
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = parent_row
    db.query.return_value.filter.return_value.count.return_value = 1
    return MagicMock(return_value=db), db


def test_persist_message_drops_write_when_parent_session_is_gone(monkeypatch):
    session_local, db = _session_local(None)
    monkeypatch.setattr(SM, "SessionLocal", session_local)

    manager = _manager_with({"deleted": SimpleNamespace(history=[])})
    message = ChatMessage("assistant", "late token")

    manager._persist_message("deleted", message)

    assert "deleted" not in manager.sessions
    db.add.assert_not_called()
    db.commit.assert_not_called()
    db.rollback.assert_not_called()


def test_persist_message_still_writes_when_parent_session_exists(monkeypatch):
    parent = SimpleNamespace(message_count=0, last_accessed=None, last_message_at=None)
    session_local, db = _session_local(parent)
    monkeypatch.setattr(SM, "SessionLocal", session_local)

    message = ChatMessage("user", "hello")
    manager = _manager_with({"sid": SimpleNamespace(history=[message])})

    manager._persist_message("sid", message)

    db.add.assert_called_once()
    db.commit.assert_called_once()
    assert parent.message_count == 1
    assert parent.last_accessed is not None
    assert parent.last_message_at is not None
    assert message.metadata["_db_id"]
    assert message.metadata["timestamp"].endswith("Z")


def test_persist_message_retries_once_then_marks_success(monkeypatch):
    parent = SimpleNamespace(message_count=0, last_accessed=None, last_message_at=None)
    session_local, db = _session_local(parent)
    db.commit.side_effect = [RuntimeError("database is locked"), None]
    monkeypatch.setattr(SM, "SessionLocal", session_local)

    message = ChatMessage("assistant", "durable after retry")
    manager = _manager_with({"sid": SimpleNamespace(history=[message])})

    assert manager._persist_message("sid", message) is True

    assert db.commit.call_count == 2
    db.rollback.assert_called_once()
    assert message.metadata["_db_id"]
    assert "unsaved" not in message.metadata
    assert "persistence_error" not in message.metadata


def test_commit_failure_emits_stream_error_and_marks_message_unsaved(monkeypatch):
    parent = SimpleNamespace(message_count=0, last_accessed=None, last_message_at=None)
    session_local, db = _session_local(parent)
    db.commit.side_effect = RuntimeError("forced commit failure")
    monkeypatch.setattr(SM, "SessionLocal", session_local)

    message = ChatMessage("assistant", "visible but not durable")
    manager = _manager_with({"sid": SimpleNamespace(history=[message])})

    assert manager._persist_message("sid", message) is False

    # The retry is bounded and no DB id claims a row was saved.
    assert db.commit.call_count == 2
    assert db.rollback.call_count == 2
    assert message.metadata["unsaved"] is True
    assert message.metadata["persistence_error"] == {
        "type": "RuntimeError",
        "message": "forced commit failure",
        "attempts": 2,
    }
    assert "_db_id" not in message.metadata

    stream_output = message_persistence_error_event(message)
    assert stream_output.startswith("event: error\n")
    payload = json.loads(stream_output.split("data: ", 1)[1])
    assert payload["code"] == "message_persistence_failed"
    assert payload["role"] == "assistant"
    assert payload["unsaved"] is True
    assert payload["status"] == 500
    assert "message_saved" not in stream_output
