"""Regression coverage for exactly-once AI-driven UI actions.

The standalone ``ui_control`` SSE event is the live action channel. Settled
``tool_output`` events are presentation/history data and must not carry a
second actionable copy.
"""

import asyncio
import json
from pathlib import Path

import src.agent_loop as agent_loop


ROOT = Path(__file__).resolve().parents[1]


def _collect(gen):
    async def _run():
        return [chunk async for chunk in gen]

    return asyncio.run(_run())


def _events(chunks):
    return [
        json.loads(chunk[6:])
        for chunk in chunks
        if chunk.startswith("data: ") and not chunk.startswith("data: [DONE]")
    ]


def test_ui_control_has_one_action_bearing_sse_event(monkeypatch):
    stream_calls = 0

    monkeypatch.setattr(
        agent_loop, "get_setting", lambda key, default=None: default, raising=False
    )
    monkeypatch.setattr(agent_loop, "get_mcp_manager", lambda: None, raising=False)
    monkeypatch.setattr(
        agent_loop, "estimate_tokens", lambda *args, **kwargs: 10, raising=False
    )

    async def fake_stream(_candidates, messages, **kwargs):
        nonlocal stream_calls
        stream_calls += 1
        if stream_calls == 1:
            call = {
                "name": "ui_control",
                "arguments": json.dumps(
                    {
                        "action": "open_email_reply",
                        "uid": "42",
                        "folder": "INBOX",
                        "body": "Draft once",
                    }
                ),
            }
            yield f'data: {json.dumps({"type": "tool_calls", "calls": [call]})}\n\n'
        else:
            yield f'data: {json.dumps({"delta": "Draft opened."})}\n\n'
        yield "data: [DONE]\n\n"

    async def fake_execute(block, *args, **kwargs):
        return (
            "ui_control",
            {
                "ui_event": "open_email_reply",
                "uid": "42",
                "folder": "INBOX",
                "body": "Draft once",
                "output": "Opened reply draft.",
                "exit_code": 0,
            },
        )

    monkeypatch.setattr(
        agent_loop, "stream_llm_with_fallback", fake_stream, raising=False
    )
    monkeypatch.setattr(
        agent_loop, "execute_tool_block", fake_execute, raising=False
    )

    chunks = _collect(
        agent_loop.stream_agent_loop(
            "https://api.openai.com/v1",
            "gpt-4o",
            [{"role": "user", "content": "Draft a reply."}],
            relevant_tools={"ui_control"},
            _is_teacher_run=True,
        )
    )
    events = _events(chunks)

    actionable = [
        event
        for event in events
        if event.get("type") == "ui_control" or event.get("ui_event")
    ]
    assert actionable == [
        {
            "type": "ui_control",
            "data": {
                "ui_event": "open_email_reply",
                "uid": "42",
                "folder": "INBOX",
                "body": "Draft once",
                "output": "Opened reply draft.",
                "exit_code": 0,
            },
        }
    ]

    tool_output = next(
        event for event in events if event.get("type") == "tool_output"
    )
    assert "ui_event" not in tool_output


def test_browser_applies_only_the_standalone_ui_control_event():
    """The monolithic browser stream needs a narrow source contract here.

    There is no DOM test harness for its private SSE dispatch loop; pinning the
    sole call site prevents tool_output from becoming a second action path.
    """

    chat = (ROOT / "static" / "js" / "chat.js").read_text(encoding="utf-8")
    sessions = (ROOT / "static" / "js" / "sessions.js").read_text(
        encoding="utf-8"
    )

    assert chat.count("chatStream.handleUIControl(") == 1
    assert "chatStream.handleUIControl(json.data || {})" in chat
    assert "chatStream.handleUIControl(json)" not in chat
    assert "handleUIControl" not in sessions
