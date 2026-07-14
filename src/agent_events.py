"""Shared public event contract for agent-loop SSE streams."""

import json
from typing import Any


# Public typed events produced (or deliberately passed through) by
# ``stream_agent_loop``. The chat-route proxy forwards exactly this set.
AGENT_STREAM_EVENT_TYPES = frozenset(
    {
        "agent_prep",
        "agent_step",
        "ask_user",
        "budget_exceeded",
        "doc_stream_delta",
        "doc_stream_open",
        "doc_suggestions",
        "doc_update",
        "fallback",
        "metrics",
        "model_actual",
        "plan_update",
        "rounds_exhausted",
        "tool_output",
        "tool_progress",
        "tool_start",
        "ui_control",
        "web_sources",
    }
)

# LLM transport events consumed by the agent loop rather than exposed to the
# browser. Keeping this explicit lets the contract test distinguish intentional
# internals from accidentally dropped public events.
AGENT_INTERNAL_EVENT_TYPES = frozenset(
    {
        "tool_call_delta",
        "tool_calls",
        "usage",
    }
)


def agent_sse_event(event_type: str, **payload: Any) -> str:
    """Encode one public typed agent event and reject contract drift."""
    if event_type not in AGENT_STREAM_EVENT_TYPES:
        raise ValueError(f"Unknown public agent event type: {event_type}")
    if "type" in payload:
        raise ValueError("Agent event payload cannot override its declared type")
    return f"data: {json.dumps({'type': event_type, **payload})}\n\n"
