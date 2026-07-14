import sys
import time
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

# tests/conftest.py provides this lightweight compatibility module. app.py's
# webhook setup needs the model re-export while assembling the full router.
if "src.database" in sys.modules and not hasattr(sys.modules["src.database"], "Webhook"):
    sys.modules["src.database"].Webhook = MagicMock()

import app as app_module
from core.models import ChatMessage
from routes.auth_routes import SESSION_COOKIE
import routes.session_routes as session_routes


class _FakeSessionManager:
    def __init__(self, session):
        self.session = session
        self.replaced_messages = None

    def get_session(self, session_id):
        if session_id != self.session.id:
            raise KeyError(session_id)
        return self.session

    def replace_messages(self, session_id, messages):
        if session_id != self.session.id:
            return False
        self.replaced_messages = list(messages)
        self.session.history = list(messages)
        self.session.message_count = len(messages)
        return True


class _FakeSession:
    id = "session-1"
    name = "Tool session"
    endpoint_url = "http://example.test/v1"
    model = "test-model"
    headers = {}
    owner = "session-owner"

    def __init__(self, history):
        self.history = history
        self.message_count = len(history)


def _iter_app_routes(routes):
    """Flatten FastAPI's lazy included-router wrappers for route assertions."""
    for route in routes:
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            yield from _iter_app_routes(original_router.routes)
        else:
            yield route


def _full_app_compact_response(monkeypatch, history, active_run=False):
    captured = {}

    async def fake_llm_call_async(endpoint_url, model, messages, **kwargs):
        captured["messages"] = messages
        return "Summary text"

    monkeypatch.setattr(session_routes, "_verify_session_owner", lambda request, session_id: None)

    import src.agent_runs as agent_runs
    import src.endpoint_resolver as endpoint_resolver
    import src.llm_core as llm_core

    monkeypatch.setattr(agent_runs, "is_active", lambda session_id: active_run)
    def fake_resolve_endpoint(kind, owner=None):
        captured.setdefault("resolve_calls", []).append((kind, owner))
        return None, None, {}

    monkeypatch.setattr(endpoint_resolver, "resolve_endpoint", fake_resolve_endpoint)
    monkeypatch.setattr(llm_core, "llm_call_async", fake_llm_call_async)

    session = _FakeSession(history)
    manager = _FakeSessionManager(session)
    monkeypatch.setattr(app_module.session_manager, "get_session", manager.get_session)
    monkeypatch.setattr(app_module.session_manager, "replace_messages", manager.replace_messages)

    token = "compact-route-test-token"
    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"session-owner": {"password_hash": "unused", "is_admin": True}}},
    )
    monkeypatch.setattr(
        app_module.auth_manager,
        "_sessions",
        {token: {"username": "session-owner", "expiry": time.time() + 3600}},
    )

    response = TestClient(
        app_module.app,
        cookies={SESSION_COOKIE: token},
        follow_redirects=False,
    ).post("/api/session/session-1/compact")
    return response, captured, manager


def test_full_app_registers_one_manual_compact_route():
    compact_routes = [
        route
        for route in _iter_app_routes(app_module.app.routes)
        if getattr(route, "path", None) == "/api/session/{session_id}/compact"
        and "POST" in getattr(route, "methods", set())
    ]

    assert len(compact_routes) == 1
    assert compact_routes[0].endpoint.__module__ == "routes.session_routes"


def test_full_app_manual_compact_tolerates_chatmessage_with_none_content(monkeypatch):
    response, captured, manager = _full_app_compact_response(
        monkeypatch,
        [
            ChatMessage(role="user", content="start"),
            ChatMessage(role="assistant", content=None),
            ChatMessage(role="tool", content="tool result"),
            ChatMessage(role="assistant", content="done"),
            ChatMessage(role="user", content="next"),
            ChatMessage(role="assistant", content="final"),
        ],
    )

    assert response.status_code == 200
    assert response.json()["ok"] is True
    compact_prompt = captured["messages"][1]["content"]
    assert "ASSISTANT: None" not in compact_prompt
    assert "ASSISTANT: " in compact_prompt
    assert manager.replaced_messages is not None


def test_full_app_manual_compact_tolerates_dict_message_with_none_content(monkeypatch):
    response, captured, manager = _full_app_compact_response(
        monkeypatch,
        [
            {"role": "user", "content": "start"},
            {"role": "assistant", "content": None},
            ChatMessage(role="tool", content="tool result"),
            ChatMessage(role="assistant", content="done"),
            ChatMessage(role="user", content="next"),
            ChatMessage(role="assistant", content="final"),
        ],
    )

    assert response.status_code == 200
    assert response.json()["ok"] is True
    compact_prompt = captured["messages"][1]["content"]
    assert "ASSISTANT: None" not in compact_prompt
    assert "ASSISTANT: " in compact_prompt
    assert manager.replaced_messages is not None


def test_full_app_manual_compact_route_uses_session_owner(monkeypatch):
    response, captured, manager = _full_app_compact_response(
        monkeypatch,
        [
            ChatMessage(role="user", content="start"),
            ChatMessage(role="assistant", content="tool call"),
            ChatMessage(role="tool", content="tool result"),
            ChatMessage(role="assistant", content="done"),
            ChatMessage(role="user", content="next"),
            ChatMessage(role="assistant", content="final"),
        ],
    )

    assert response.status_code == 200
    assert manager.replaced_messages is not None
    assert ("utility", "session-owner") in captured["resolve_calls"]


def test_full_app_manual_compact_route_rejects_active_agent_run(monkeypatch):
    response, captured, manager = _full_app_compact_response(
        monkeypatch,
        [
            ChatMessage(role="user", content="start"),
            ChatMessage(role="assistant", content="tool call"),
            ChatMessage(role="tool", content="tool result"),
            ChatMessage(role="assistant", content="done"),
            ChatMessage(role="user", content="next"),
            ChatMessage(role="assistant", content="final"),
        ],
        active_run=True,
    )

    assert response.status_code == 409
    assert "active run" in response.text
    assert captured == {}
    assert manager.replaced_messages is None
