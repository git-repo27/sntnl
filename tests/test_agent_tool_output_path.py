"""The settled tool trace exposes a file result's path to SSE clients."""

import asyncio
import json

import src.agent_loop as agent_loop


def _collect(gen):
    async def _run():
        return [chunk async for chunk in gen]

    return asyncio.run(_run())


def test_tool_output_includes_file_result_path(monkeypatch):
    monkeypatch.setattr(
        agent_loop, "get_setting", lambda key, default=None: default, raising=False
    )
    monkeypatch.setattr(agent_loop, "get_mcp_manager", lambda: None, raising=False)
    monkeypatch.setattr(
        agent_loop, "estimate_tokens", lambda *args, **kwargs: 10, raising=False
    )

    async def fake_stream(_candidates, messages, **kwargs):
        call = {
            "name": "write_file",
            "arguments": json.dumps({"path": "src/example.py", "content": "value = 1\n"}),
        }
        yield f'data: {json.dumps({"type": "tool_calls", "calls": [call]})}\n\n'
        yield "data: [DONE]\n\n"

    async def fake_execute(block, *args, **kwargs):
        return (
            "write_file",
            {
                "success": True,
                "path": "src/example.py",
                "size": 10,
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
            [{"role": "user", "content": "Write the example file."}],
            relevant_tools={"write_file"},
            max_rounds=1,
            _is_teacher_run=True,
        )
    )
    events = [
        json.loads(chunk[6:])
        for chunk in chunks
        if chunk.startswith("data: ") and not chunk.startswith("data: [DONE]")
    ]

    tool_output = next(
        event for event in events if event.get("type") == "tool_output"
    )
    assert tool_output["path"] == "src/example.py"
