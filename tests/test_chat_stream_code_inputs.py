"""CODE chat-stream inputs: pinned skills and edit/plan run modes."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from core.models import ChatMessage
import routes.chat_routes as chat_routes


class _Request:
    headers = {}

    def __init__(self, form):
        self._form = form
        self.state = SimpleNamespace(api_token=False)
        self.app = SimpleNamespace(state=SimpleNamespace(auth_manager=None))

    async def form(self):
        return self._form


class _Policy:
    block_all_tool_calls = False

    def __init__(self, disabled=None):
        self.disabled = set(disabled or ())

    def blocks(self, name):
        return name in self.disabled

    def all_disabled_names(self):
        return set(self.disabled)

    @staticmethod
    def reason_for(_name):
        return ""


@pytest.fixture()
def code_stream(monkeypatch):
    session = SimpleNamespace(
        id="sid",
        name="CODE",
        endpoint_url="https://model.example/v1",
        model="test-model",
        headers={},
        history=[],
        owner="alice",
        transient=False,
    )
    manager = SimpleNamespace(
        get_session=lambda session_id: session,
        save_sessions=lambda: None,
    )
    captured = {"build_messages": [], "agent_calls": [], "chat_calls": []}

    async def fake_build_context(*args, **kwargs):
        original = kwargs["message"]
        user_message = ChatMessage("user", original)
        captured["build_messages"].append(original)
        captured["user_message"] = user_message
        return SimpleNamespace(
            preface=[],
            rag_sources=[],
            web_sources=[],
            used_memories=[],
            messages=[{"role": "user", "content": original}],
            context_length=4096,
            was_compacted=False,
            user="alice",
            uprefs={},
            preset=SimpleNamespace(
                temperature=0.1,
                max_tokens=100,
                character_name=None,
            ),
            preprocessed=SimpleNamespace(
                enhanced_message=original,
                attachment_meta=[],
            ),
            auto_opened_docs=[],
            uploaded_files=[],
            user_message=user_message,
        )

    async def fake_agent_stream(_url, _model, messages, **kwargs):
        captured["agent_calls"].append(
            {"messages": messages, "disabled_tools": kwargs.get("disabled_tools")}
        )
        yield "data: [DONE]\n\n"

    async def fake_chat_stream(_candidates, messages, **kwargs):
        captured["chat_calls"].append({"messages": messages})
        yield "data: [DONE]\n\n"

    route_db = MagicMock()
    query = route_db.query.return_value
    query.filter.return_value = query
    query.order_by.return_value = query
    query.first.return_value = None

    monkeypatch.setattr(chat_routes, "_set_user_time_from_request", lambda request: None)
    monkeypatch.setattr(
        chat_routes,
        "coerce_message_and_session",
        lambda body, message, session_id, manager, **kwargs: (message, session_id),
    )
    monkeypatch.setattr(chat_routes, "_verify_session_owner", lambda *args: None)
    monkeypatch.setattr(chat_routes, "effective_user", lambda request: "alice")
    monkeypatch.setattr(chat_routes, "_clear_orphaned_session_endpoint", lambda *args, **kwargs: False)
    monkeypatch.setattr(chat_routes, "_recover_empty_session_model", lambda *args, **kwargs: False)
    monkeypatch.setattr(chat_routes, "_enforce_chat_privileges", lambda *args, **kwargs: None)
    monkeypatch.setattr(chat_routes, "resolve_session_auth", lambda *args, **kwargs: None)
    monkeypatch.setattr(chat_routes, "_classify_tool_intent", lambda message: None)
    monkeypatch.setattr(
        chat_routes,
        "_resolve_request_workspace",
        lambda request, value: (str(value or ""), ""),
    )
    monkeypatch.setattr(chat_routes, "build_chat_context", fake_build_context)
    monkeypatch.setattr(chat_routes, "SessionLocal", lambda: route_db)
    monkeypatch.setattr(chat_routes, "_owner_session_filter", lambda query, owner: query)
    monkeypatch.setattr(chat_routes, "get_session_mode", lambda session_id: None)
    monkeypatch.setattr(chat_routes, "set_session_mode", lambda session_id, mode: True)
    monkeypatch.setattr(
        chat_routes,
        "build_effective_tool_policy",
        lambda **kwargs: _Policy(kwargs.get("disabled_tools")),
    )
    monkeypatch.setattr(chat_routes, "_is_image_generation_session", lambda *args, **kwargs: False)
    monkeypatch.setattr(chat_routes, "stream_agent_loop", fake_agent_stream)
    monkeypatch.setattr(chat_routes, "stream_llm_with_fallback", fake_chat_stream)
    monkeypatch.setattr(chat_routes, "run_post_response_tasks", lambda *args, **kwargs: None)
    monkeypatch.setattr(chat_routes, "estimate_tokens", lambda messages: 5)

    import src.endpoint_resolver as endpoint_resolver
    import src.settings as settings

    monkeypatch.setattr(endpoint_resolver, "resolve_chat_fallback_candidates", lambda owner=None: [])
    monkeypatch.setattr(settings, "get_setting", lambda key, default=None: default)

    async def invoke(form, skills_manager=None):
        payload = {
            "message": "fix the widget",
            "session": "sid",
            "mode": "agent",
            "workspace": "/repo",
            "compare_mode": "true",
            **form,
        }
        router = chat_routes.setup_chat_routes(
            manager,
            chat_handler=SimpleNamespace(),
            chat_processor=SimpleNamespace(),
            memory_manager=None,
            research_handler=SimpleNamespace(),
            upload_handler=None,
            skills_manager=skills_manager,
        )
        endpoint = next(route.endpoint for route in router.routes if route.path == "/api/chat_stream")
        response = await endpoint(_Request(payload))
        _ = [chunk async for chunk in response.body_iterator]
        return captured

    return invoke, captured


@pytest.mark.asyncio
async def test_code_skills_reach_context_but_not_persisted_message(code_stream):
    invoke, captured = code_stream

    class Skills:
        calls = []

        def read_skill_md(self, name, owner=None):
            self.calls.append((name, owner))
            return "# Formatter\nKeep formatting stable." if name == "Formatter" else None

    skills = Skills()
    await invoke({"skills": json.dumps(["Formatter", "Missing"])}, skills)

    processed = captured["agent_calls"][-1]["messages"][-1]["content"]
    assert processed.startswith("NOTE: skills not found: Missing\n")
    assert "=== OPERATOR-PINNED SKILL: Formatter ===\n# Formatter" in processed
    assert processed.endswith("\n\nfix the widget")
    assert skills.calls == [("Formatter", "alice"), ("Missing", "alice")]
    assert captured["build_messages"][-1] == "fix the widget"
    assert captured["user_message"].content == "fix the widget"


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", ["{", '"Formatter"', json.dumps(["a", "b", "c", "d", "e", "f"])])
async def test_invalid_code_skills_are_ignored(code_stream, raw):
    invoke, captured = code_stream
    skills = MagicMock()

    await invoke({"skills": raw}, skills)

    assert captured["agent_calls"][-1]["messages"][-1]["content"] == "fix the widget"
    skills.read_skill_md.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("form", "call_key"),
    [
        ({"mode": "chat", "skills": '["Formatter"]'}, "chat_calls"),
        ({"workspace": "", "skills": '["Formatter"]'}, "agent_calls"),
    ],
)
async def test_code_skills_are_ignored_outside_agent_workspace(code_stream, form, call_key):
    invoke, captured = code_stream
    skills = MagicMock()

    await invoke(form, skills)

    assert captured[call_key][-1]["messages"][-1]["content"] == "fix the widget"
    skills.read_skill_md.assert_not_called()


def test_pinned_skill_cap_keeps_only_whole_blocks():
    bodies = {
        "first": "small",
        "oversized": "x" * chat_routes._PINNED_SKILL_CHARS,
        "later": "also small",
    }
    manager = SimpleNamespace(read_skill_md=lambda name, owner=None: bodies[name])

    prefix = chat_routes._load_pinned_skill_prefix(
        ["first", "oversized", "later"], manager, "alice"
    )

    assert "OPERATOR-PINNED SKILL: first" in prefix
    assert "OPERATOR-PINNED SKILL: oversized" not in prefix
    assert "OPERATOR-PINNED SKILL: later" not in prefix
    assert prefix.endswith("=== END SKILL ===")
    assert len(prefix) <= chat_routes._PINNED_SKILL_CHARS


@pytest.mark.asyncio
async def test_plan_run_prepends_preamble_and_disables_mutating_tools(code_stream):
    invoke, captured = code_stream

    await invoke({"run_mode": "plan"})

    call = captured["agent_calls"][-1]
    assert call["messages"][-1]["content"].startswith(chat_routes._CODE_PLAN_PREAMBLE + "\n\n")
    assert {"write_file", "bash", "python"} <= set(call["disabled_tools"])


@pytest.mark.asyncio
async def test_plan_run_without_workspace_has_no_effect(code_stream):
    invoke, captured = code_stream

    await invoke({"run_mode": "plan", "workspace": ""})

    call = captured["agent_calls"][-1]
    assert call["messages"][-1]["content"] == "fix the widget"
    assert not ({"write_file", "bash", "python"} & set(call["disabled_tools"] or ()))


@pytest.mark.asyncio
async def test_invalid_run_mode_returns_400(code_stream):
    invoke, _captured = code_stream

    with pytest.raises(HTTPException) as error:
        await invoke({"run_mode": "review"})

    assert error.value.status_code == 400
    assert error.value.detail == "invalid run_mode"
