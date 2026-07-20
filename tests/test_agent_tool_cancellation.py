"""A cancelled agent stream must cancel and await its in-flight tool task."""

import asyncio
import json

import pytest

import src.agent_loop as agent_loop


@pytest.mark.asyncio
async def test_cancelling_stream_cancels_in_flight_tool(monkeypatch):
    monkeypatch.setattr(
        agent_loop, "get_setting", lambda key, default=None: default, raising=False
    )
    monkeypatch.setattr(agent_loop, "get_mcp_manager", lambda: None, raising=False)
    monkeypatch.setattr(
        agent_loop, "estimate_tokens", lambda *args, **kwargs: 10, raising=False
    )

    async def fake_stream(_candidates, messages, **kwargs):
        call = {"name": "bash", "arguments": json.dumps({"command": "slow"})}
        yield f'data: {json.dumps({"type": "tool_calls", "calls": [call]})}\n\n'
        yield "data: [DONE]\n\n"

    tool_started = asyncio.Event()
    tool_cancelled = asyncio.Event()
    allow_tool_cleanup = asyncio.Event()
    tool_cleanup_finished = asyncio.Event()
    tool_reached_end = asyncio.Event()

    async def slow_tool(block, *args, **kwargs):
        tool_started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            tool_cancelled.set()
            await allow_tool_cleanup.wait()
            tool_cleanup_finished.set()
            raise
        tool_reached_end.set()
        return "bash", {"output": "should not finish", "exit_code": 0}

    monkeypatch.setattr(
        agent_loop, "stream_llm_with_fallback", fake_stream, raising=False
    )
    monkeypatch.setattr(agent_loop, "execute_tool_block", slow_tool, raising=False)

    stream = agent_loop.stream_agent_loop(
        "https://api.openai.com/v1",
        "gpt-4o",
        [{"role": "user", "content": "Run the slow tool."}],
        relevant_tools={"bash"},
        _is_teacher_run=True,
    )

    async def consume():
        async for _chunk in stream:
            pass

    consumer = asyncio.create_task(consume())
    await asyncio.wait_for(tool_started.wait(), timeout=10)

    consumer.cancel()
    await asyncio.wait_for(tool_cancelled.wait(), timeout=10)
    consumer_waited_for_tool = not consumer.done()
    allow_tool_cleanup.set()
    await asyncio.wait_for(tool_cleanup_finished.wait(), timeout=10)
    with pytest.raises(asyncio.CancelledError):
        await consumer

    assert consumer_waited_for_tool
    assert not tool_reached_end.is_set()
