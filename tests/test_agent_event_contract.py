"""The agent producer and chat proxy share one explicit SSE event contract."""

import ast
import re
from pathlib import Path

from src.agent_events import (
    AGENT_INTERNAL_EVENT_TYPES,
    AGENT_STREAM_EVENT_TYPES,
    agent_sse_event,
)


ROOT = Path(__file__).resolve().parents[1]


def test_every_typed_agent_event_is_declared():
    source = (ROOT / "src" / "agent_loop.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    emitted = set()
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "agent_sse_event"
        ):
            continue
        assert node.args and isinstance(node.args[0], ast.Constant), (
            "agent_sse_event calls must use a literal event type so this contract "
            "can enumerate the producer"
        )
        emitted.add(node.args[0].value)

    assert emitted == AGENT_STREAM_EVENT_TYPES

    consumed_transport_types = set(
        re.findall(r'data\.get\("type"\)\s*==\s*"([a-z_]+)"', source)
    )
    assert consumed_transport_types <= (
        AGENT_STREAM_EVENT_TYPES | AGENT_INTERNAL_EVENT_TYPES
    )


def test_chat_proxy_uses_the_shared_allowlist():
    source = (ROOT / "routes" / "chat_routes.py").read_text(encoding="utf-8")

    assert "from src.agent_events import AGENT_STREAM_EVENT_TYPES" in source
    assert "data.get(\"type\") in AGENT_STREAM_EVENT_TYPES" in source
    for required in ("agent_prep", "tool_progress", "budget_exceeded"):
        assert required in AGENT_STREAM_EVENT_TYPES


def test_event_encoder_rejects_undeclared_types():
    try:
        agent_sse_event("accidental_new_event")
    except ValueError as exc:
        assert "accidental_new_event" in str(exc)
    else:
        raise AssertionError("undeclared agent event was encoded")
