"""Message commit failures must be visible in the live chat stream."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import core.session_manager as session_manager_module
from core.models import ChatMessage
from core.session_manager import SessionManager
import routes.chat_routes as chat_routes
from fastapi import HTTPException
from src.request_models import ChatRequest


class _LiveSession:
    def __init__(self, persistence_manager):
        self._persistence_manager = persistence_manager
        self.id = "sid"
        self.name = "Chat"
        self.endpoint_url = "https://model.example/v1"
        self.model = "test-model"
        self.headers = {}
        self.history = []
        self.owner = "alice"
        self.transient = False

    def add_message(self, message):
        self.history.append(message)
        self._persistence_manager._persist_message(self.id, message)

    def get_context_messages(self):
        return [message.to_dict() for message in self.history]


class _Request:
    headers = {}

    def __init__(self):
        self.state = SimpleNamespace(api_token=False)
        self.app = SimpleNamespace(state=SimpleNamespace(auth_manager=None))

    async def form(self):
        return {
            "message": "hello",
            "session": "sid",
            "mode": "chat",
            # Direct stream avoids the detached-run subscriber machinery; the
            # generator and SSE bytes are otherwise exactly the route's own.
            "compare_mode": "true",
        }


class _Policy:
    block_all_tool_calls = False

    @staticmethod
    def blocks(_name):
        return False

    @staticmethod
    def all_disabled_names():
        return set()

    @staticmethod
    def reason_for(_name):
        return ""


def test_browser_keeps_persistence_warning_visible_and_continues_stream():
    source = (
        Path(__file__).resolve().parents[1] / "static" / "js" / "chat.js"
    ).read_text(encoding="utf-8")
    branch = source.index("if (json.code === 'message_persistence_failed')")
    continuation = source.index("continue;", branch)
    generic_break = source.index("break;", continuation)
    assert "message-persistence-warning" in source[branch:continuation]
    assert "chatBox.appendChild(note)" in source[branch:continuation]
    assert continuation < generic_break


@pytest.mark.asyncio
async def test_nonstream_chat_rejects_unsaved_user_before_model_call(monkeypatch):
    session = SimpleNamespace(
        id="sid",
        name="Chat",
        endpoint_url="https://model.example/v1",
        model="test-model",
        headers={},
        history=[],
        owner="alice",
        transient=False,
    )
    manager = SimpleNamespace(get_session=lambda session_id: session)

    class ChatHandler:
        async def handle_memory_command(self, sess, message):
            return None

    async def fake_context(*args, **kwargs):
        return SimpleNamespace(
            user_message=ChatMessage(
                "user", "hello", metadata={"unsaved": True}
            )
        )

    model_called = False

    async def fake_model(*args, **kwargs):
        nonlocal model_called
        model_called = True
        return "reply"

    monkeypatch.setattr(chat_routes, "_set_user_time_from_request", lambda request: None)
    monkeypatch.setattr(chat_routes, "_verify_session_owner", lambda request, session_id: None)
    monkeypatch.setattr(chat_routes, "effective_user", lambda request: "alice")
    monkeypatch.setattr(chat_routes, "_clear_orphaned_session_endpoint", lambda *args, **kwargs: False)
    monkeypatch.setattr(chat_routes, "_recover_empty_session_model", lambda *args, **kwargs: False)
    monkeypatch.setattr(chat_routes, "_enforce_chat_privileges", lambda *args, **kwargs: None)
    monkeypatch.setattr(chat_routes, "build_effective_tool_policy", lambda **kwargs: _Policy())
    monkeypatch.setattr(chat_routes, "build_chat_context", fake_context)
    monkeypatch.setattr(chat_routes, "llm_call_async", fake_model)

    router = chat_routes.setup_chat_routes(
        manager,
        chat_handler=ChatHandler(),
        chat_processor=SimpleNamespace(),
        memory_manager=None,
        research_handler=SimpleNamespace(),
        upload_handler=None,
    )
    endpoint = next(route.endpoint for route in router.routes if route.path == "/api/chat")
    with pytest.raises(HTTPException) as error:
        await endpoint(
            SimpleNamespace(),
            ChatRequest(message="hello", session="sid"),
        )

    assert error.value.status_code == 500
    assert error.value.detail["code"] == "message_persistence_failed"
    assert error.value.detail["role"] == "user"
    assert model_called is False


@pytest.mark.asyncio
async def test_rewrite_commit_failure_emits_error_and_marks_live_entry(monkeypatch):
    assistant = ChatMessage(
        "assistant", "old answer", metadata={"_db_id": "message-1"}
    )
    session = SimpleNamespace(
        id="sid",
        endpoint_url="https://model.example/v1",
        model="test-model",
        headers={},
        history=[assistant],
        transient=False,
    )
    manager = SimpleNamespace(
        get_session=lambda session_id: session,
        save_sessions=lambda: None,
    )

    async def fake_rewrite_stream(*args, **kwargs):
        yield 'data: {"delta": "new answer"}\n\n'
        yield "data: [DONE]\n\n"

    transactions = []

    def failing_session():
        db = MagicMock()
        query = db.query.return_value
        query.filter.return_value = query
        query.order_by.return_value = query
        query.first.return_value = SimpleNamespace(content="old answer")
        db.commit.side_effect = RuntimeError("forced rewrite commit failure")
        transactions.append(db)
        return db

    class RewriteRequest:
        async def json(self):
            return {
                "session_id": "sid",
                "original_text": "old answer",
                "instruction": "make it shorter",
            }

    monkeypatch.setattr(chat_routes, "_verify_session_owner", lambda *args: None)
    monkeypatch.setattr(chat_routes, "stream_llm", fake_rewrite_stream)
    monkeypatch.setattr(chat_routes, "SessionLocal", failing_session)

    router = chat_routes.setup_chat_routes(
        manager,
        chat_handler=SimpleNamespace(),
        chat_processor=SimpleNamespace(),
        memory_manager=None,
        research_handler=SimpleNamespace(),
        upload_handler=None,
    )
    endpoint = next(route.endpoint for route in router.routes if route.path == "/api/rewrite")
    response = await endpoint(RewriteRequest())
    chunks = [chunk async for chunk in response.body_iterator]
    output = "".join(
        chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
        for chunk in chunks
    )

    assert len(transactions) == 2
    assert all(db.rollback.call_count == 1 for db in transactions)
    assert '"code": "message_persistence_failed"' in output
    assert output.endswith("data: [DONE]\n\n")
    assert assistant.content == "new answer"
    assert assistant.metadata["unsaved"] is True
    assert assistant.metadata["persistence_error"]["attempts"] == 2


@pytest.mark.asyncio
async def test_commit_failure_is_emitted_by_chat_stream_without_saved_state(monkeypatch):
    parent_row = SimpleNamespace(message_count=0, last_accessed=None, last_message_at=None)
    persistence_db = MagicMock()
    persistence_db.query.return_value.filter.return_value.first.return_value = parent_row
    persistence_db.commit.side_effect = RuntimeError("forced commit failure")
    monkeypatch.setattr(session_manager_module, "SessionLocal", lambda: persistence_db)

    persistence_manager = SessionManager.__new__(SessionManager)
    session = _LiveSession(persistence_manager)
    persistence_manager.sessions = {session.id: session}
    route_manager = SimpleNamespace(
        get_session=lambda session_id: session,
        save_sessions=lambda: None,
    )

    async def fake_build_context(*args, **kwargs):
        user_message = ChatMessage("user", kwargs["message"])
        session.add_message(user_message)
        return SimpleNamespace(
            preface=[],
            rag_sources=[],
            web_sources=[],
            used_memories=[],
            messages=session.get_context_messages(),
            context_length=4096,
            was_compacted=False,
            user="alice",
            uprefs={},
            preset=SimpleNamespace(
                temperature=0.1,
                max_tokens=100,
                character_name=None,
            ),
            preprocessed=SimpleNamespace(attachment_meta=[]),
            auto_opened_docs=[],
            uploaded_files=[],
            user_message=user_message,
        )

    async def fake_model_stream(*args, **kwargs):
        yield 'data: {"delta": "hello back"}\n\n'
        yield "data: [DONE]\n\n"

    route_db = MagicMock()
    filtered = route_db.query.return_value.filter.return_value
    filtered.first.return_value = None
    filtered.order_by.return_value.first.return_value = None

    monkeypatch.setattr(chat_routes, "_set_user_time_from_request", lambda request: None)
    monkeypatch.setattr(
        chat_routes,
        "coerce_message_and_session",
        lambda body, message, session_id, manager, **kwargs: (message, session_id),
    )
    monkeypatch.setattr(chat_routes, "_verify_session_owner", lambda request, session_id: None)
    monkeypatch.setattr(chat_routes, "effective_user", lambda request: "alice")
    monkeypatch.setattr(chat_routes, "_clear_orphaned_session_endpoint", lambda *args, **kwargs: False)
    monkeypatch.setattr(chat_routes, "_recover_empty_session_model", lambda *args, **kwargs: False)
    monkeypatch.setattr(chat_routes, "_enforce_chat_privileges", lambda *args, **kwargs: None)
    monkeypatch.setattr(chat_routes, "resolve_session_auth", lambda *args, **kwargs: None)
    monkeypatch.setattr(chat_routes, "_classify_tool_intent", lambda message: None)
    monkeypatch.setattr(chat_routes, "_resolve_request_workspace", lambda *args: ("", ""))
    monkeypatch.setattr(chat_routes, "build_chat_context", fake_build_context)
    monkeypatch.setattr(chat_routes, "SessionLocal", lambda: route_db)
    monkeypatch.setattr(chat_routes, "_owner_session_filter", lambda query, owner: query)
    monkeypatch.setattr(chat_routes, "get_session_mode", lambda session_id: None)
    monkeypatch.setattr(chat_routes, "set_session_mode", lambda session_id, mode: True)
    monkeypatch.setattr(chat_routes, "build_effective_tool_policy", lambda **kwargs: _Policy())
    monkeypatch.setattr(chat_routes, "_is_image_generation_session", lambda *args, **kwargs: False)
    monkeypatch.setattr(chat_routes, "stream_llm_with_fallback", fake_model_stream)
    monkeypatch.setattr(chat_routes, "run_post_response_tasks", lambda *args, **kwargs: None)
    monkeypatch.setattr(chat_routes, "estimate_tokens", lambda messages: 5)

    import src.endpoint_resolver as endpoint_resolver
    import src.settings as settings

    monkeypatch.setattr(endpoint_resolver, "resolve_chat_fallback_candidates", lambda owner=None: [])
    monkeypatch.setattr(settings, "get_setting", lambda key, default=None: default)

    router = chat_routes.setup_chat_routes(
        route_manager,
        chat_handler=SimpleNamespace(),
        chat_processor=SimpleNamespace(),
        memory_manager=None,
        research_handler=SimpleNamespace(),
        upload_handler=None,
    )
    endpoint = next(route.endpoint for route in router.routes if route.path == "/api/chat_stream")
    response = await endpoint(_Request())
    chunks = [chunk async for chunk in response.body_iterator]
    output = "".join(
        chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
        for chunk in chunks
    )

    assert output.count("event: error\n") == 2
    assert output.count('"code": "message_persistence_failed"') == 2
    assert '"role": "user"' in output
    assert '"role": "assistant"' in output
    assert "message_saved" not in output
    assert output.endswith("data: [DONE]\n\n")

    assert persistence_db.commit.call_count == 4  # two bounded attempts per message
    assert len(session.history) == 2
    assert all(message.metadata["unsaved"] is True for message in session.history)
    assert all("_db_id" not in message.metadata for message in session.history)
