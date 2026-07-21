"""CONDUCTOR P3: autopilot flag, needs-you queue, request_decision tool.

Backend routes are exercised against a real (temp) database through the
authenticated test client; the agent tool is called directly the way the
agent loop calls it. Frontend seams are pinned as source strings in
test_sntnl_conductor_p3_frontend assertions below (same convention as
test_sntnl_code_review_queue.py).
"""
import asyncio
import json
import time
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from starlette.testclient import TestClient

# Import the standing harness FIRST — its module installs the src.database
# stub shim app.py needs, then imports app itself.
from tests.test_sntnl_hud_routes import (  # noqa: F401  (fixtures re-exported)
    SESSION_COOKIE,
    _TOKEN,
    authenticated_client,
    workspace_run_db,
)

import app as app_module
import core.database as cdb
from core.database import SntnlNeedsYou, WorkspaceAgentRun
from routes import sntnl_hud_routes as hud_routes

_REPO = Path(__file__).resolve().parent.parent
_CODE_JS = _REPO / "static" / "sntnl" / "js" / "code.js"


def _roots(monkeypatch, tmp_path):
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )


def test_chat_autopilot_toggle_roundtrip(
    monkeypatch, authenticated_client, workspace_run_db, tmp_path
):
    _roots(monkeypatch, tmp_path)
    chat = authenticated_client.post(
        "/api/sntnl/workspace/r1/chats", json={"title": "auth-hardening"}
    ).json()
    assert chat["meta"] == {}

    granted = authenticated_client.post(
        f"/api/sntnl/workspace/chats/{chat['id']}/autopilot", json={"on": True}
    )
    assert granted.status_code == 200
    autopilot = granted.json()["meta"]["autopilot"]
    assert autopilot["on"] is True
    assert autopilot["at"]  # the grant is timestamped

    paused = authenticated_client.post(
        f"/api/sntnl/workspace/chats/{chat['id']}/autopilot", json={"on": False}
    )
    assert paused.json()["meta"]["autopilot"]["on"] is False

    folder = authenticated_client.post(
        "/api/sntnl/workspace/r1/chats", json={"title": "plans", "kind": "folder"}
    ).json()
    assert (
        authenticated_client.post(
            f"/api/sntnl/workspace/chats/{folder['id']}/autopilot", json={"on": True}
        ).status_code
        == 400
    )
    assert (
        authenticated_client.post(
            "/api/sntnl/workspace/chats/wcmissing0000/autopilot", json={"on": True}
        ).status_code
        == 404
    )
    assert (
        authenticated_client.post(
            f"/api/sntnl/workspace/chats/{chat['id']}/autopilot", json={"on": "yes"}
        ).status_code
        == 400
    )


def test_chat_meta_merge_roundtrip(
    monkeypatch, authenticated_client, workspace_run_db, tmp_path
):
    _roots(monkeypatch, tmp_path)
    chat = authenticated_client.post(
        "/api/sntnl/workspace/r1/chats", json={"title": "arc"}
    ).json()
    merged = authenticated_client.post(
        f"/api/sntnl/workspace/chats/{chat['id']}/meta",
        json={"merge": {"session_id": "sess-42"}},
    )
    assert merged.status_code == 200
    assert merged.json()["meta"]["session_id"] == "sess-42"
    # merge, not replace — autopilot flag survives a later session stamp
    authenticated_client.post(
        f"/api/sntnl/workspace/chats/{chat['id']}/autopilot", json={"on": True}
    )
    again = authenticated_client.post(
        f"/api/sntnl/workspace/chats/{chat['id']}/meta",
        json={"merge": {"session_id": "sess-43"}},
    ).json()
    assert again["meta"]["autopilot"]["on"] is True
    assert again["meta"]["session_id"] == "sess-43"
    assert (
        authenticated_client.post(
            f"/api/sntnl/workspace/chats/{chat['id']}/meta", json={"merge": "x"}
        ).status_code
        == 400
    )


def test_run_reuses_chat_session_and_live_rescan_pins():
    src = _CODE_JS.read_text(encoding="utf-8")
    # A chat's runs share its persistent session; chat-less runs stay fresh.
    assert "let sessionId = state.activeChat?.meta?.session_id || ''" in src
    assert 'JSON.stringify({ merge: { session_id: sessionId } })' in src
    # Settled writes trigger a debounced rescan — live CHANGES, no button.
    # Widened 2026-07-21: bash/python write too (echo >, open().write), so any
    # settled mutating-capable tool refreshes CHANGES.
    assert "if (['write_file', 'edit_file', 'bash', 'python'].includes(chunk.tool)) scheduleLiveRescan();" in src
    # True totals recorded next to the capped file list.
    assert "total: stats.length," in src


def test_needs_you_create_list_resolve(
    monkeypatch, authenticated_client, workspace_run_db, tmp_path
):
    _roots(monkeypatch, tmp_path)
    created = authenticated_client.post(
        "/api/sntnl/workspace/r1/needs-you",
        json={"kind": "decision", "text": "keep 48h history?", "run_id": "tl9"},
    )
    assert created.status_code == 200
    item = created.json()
    assert item["status"] == "open" and item["run_id"] == "tl9"

    listed = authenticated_client.get("/api/sntnl/workspace/r1/needs-you").json()["items"]
    assert [i["id"] for i in listed] == [item["id"]]

    resolved = authenticated_client.post(
        f"/api/sntnl/workspace/needs-you/{item['id']}/resolve", json={}
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolved_at"]
    assert authenticated_client.get("/api/sntnl/workspace/r1/needs-you").json()["items"] == []

    # validation
    assert (
        authenticated_client.post(
            "/api/sntnl/workspace/r1/needs-you", json={"kind": "vibe", "text": "x"}
        ).status_code
        == 400
    )
    assert (
        authenticated_client.post(
            "/api/sntnl/workspace/r1/needs-you", json={"kind": "gate", "text": ""}
        ).status_code
        == 400
    )
    assert (
        authenticated_client.post(
            "/api/sntnl/workspace/needs-you/nymissing0000/resolve", json={}
        ).status_code
        == 404
    )


def test_needs_you_requires_admin(monkeypatch):
    if not app_module.AUTH_ENABLED:
        pytest.skip("auth middleware was disabled when app.py was imported")
    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"bob": {"password_hash": "hash", "is_admin": False}}},
    )
    monkeypatch.setattr(
        app_module.auth_manager,
        "_sessions",
        {_TOKEN: {"username": "bob", "expiry": time.time() + 3600}},
    )
    client = TestClient(app_module.app, follow_redirects=False)
    assert client.get(
        "/api/sntnl/workspace/r1/needs-you", cookies={SESSION_COOKIE: _TOKEN}
    ).status_code == 403
    assert client.post(
        "/api/sntnl/workspace/chats/wcabc123/autopilot",
        cookies={SESSION_COOKIE: _TOKEN},
        json={"on": True},
    ).status_code == 403


def test_request_decision_tool_records_open_item(monkeypatch, tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'tool.db'}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )
    cdb.Base.metadata.create_all(engine)
    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(cdb, "SessionLocal", testing_session)

    db = testing_session()
    db.add(
        WorkspaceAgentRun(
            id="runA",
            root_id="r1",
            root_path=str(tmp_path),
            instruction="wire oauth",
            started_at=datetime(2026, 7, 20, 12, 0),
            session_id="sess-1",
            meta='{"chat_id": "wcarc1"}',
        )
    )
    db.commit()
    db.close()

    from src.agent_tools.interaction_tools import RequestDecisionTool

    tool = RequestDecisionTool()
    desc, result = asyncio.run(
        tool.execute(json.dumps({"question": "keep 48h history?"}), {"session_id": "sess-1"})
    )
    assert result.get("exit_code") == 0
    assert "NEEDS YOU" in result["output"]

    db = testing_session()
    try:
        rows = db.query(SntnlNeedsYou).all()
        assert len(rows) == 1
        item = rows[0]
        assert item.kind == "decision"
        assert item.status == "open"
        assert item.root_id == "r1"
        assert item.run_id == "runA"
        assert item.chat_id == "wcarc1"
        assert item.text == "keep 48h history?"
    finally:
        db.close()

    # No run for the session → the tool refuses instead of writing an orphan.
    _desc, missing = asyncio.run(
        tool.execute(json.dumps({"question": "hello?"}), {"session_id": "sess-none"})
    )
    assert missing.get("exit_code") == 1
    # Empty question → refused.
    _desc, empty = asyncio.run(tool.execute("", {"session_id": "sess-1"}))
    assert empty.get("exit_code") == 1


def test_request_decision_registered_and_plan_mode_safe():
    from src.agent_tools import TOOL_HANDLERS, TOOL_TAGS
    from src.tool_schemas import FUNCTION_TOOL_SCHEMAS
    from src.tool_security import PLAN_MODE_READONLY_TOOLS, plan_mode_disabled_tools

    assert "request_decision" in TOOL_HANDLERS
    assert "request_decision" in TOOL_TAGS
    names = {(s.get("function") or {}).get("name") for s in FUNCTION_TOOL_SCHEMAS}
    assert "request_decision" in names
    assert "request_decision" in PLAN_MODE_READONLY_TOOLS
    assert "request_decision" not in plan_mode_disabled_tools()


def test_code_path_forces_request_decision_tool():
    src = (_REPO / "routes" / "chat_routes.py").read_text(encoding="utf-8")
    assert '_forced_tools = (_forced_tools or set()) | {"request_decision"}' in src


# ── frontend seams (source-string pins, same convention as the P2 file) ──

def _js() -> str:
    return _CODE_JS.read_text(encoding="utf-8")


def test_autopilot_capture_and_auto_apply_guards():
    src = _js()
    # Captured at launch, sub-chats inherit the parent grant.
    assert "const runAutopilot = chatAutopilotFor(state.activeChat)" in src
    # Auto-apply only for a finished, non-isolated edit run.
    # 2026-07-21 polish: early-stopped runs (budget/rounds) never auto-commit.
    assert "runAutopilot && runStatus === 'done' && !runStoppedEarly && !runIsolated && runMode === 'edit'" in src
    # Scoped commit, attributed to the run, never a blanket apply.
    apply_fn = src[src.index("async function autopilotApply(") : src.index("function openQueueReview(")]
    assert "JSON.stringify({ paths, message: `auto: ${runPreview(instruction)}` })" in apply_fn
    assert "recordCommitRev(result.rev, runId)" in apply_fn


def test_gate_telemetry_is_never_faked():
    src = _js()
    # Only bash commands whose exit code actually arrived can count.
    assert "exitKnown: succeeded || failed" in src
    assert "c.exitKnown && GATE_COMMAND_RE.test(String(c.command || ''))" in src
    # Extracted to a shared detector 2026-07-21 (gate-first autopilot uses
    # the same honest rule as the persisted telemetry).
    assert "function detectRunGate(calls)" in src
    assert "merge.gate = lastGate" in src
    assert "return { cmd: last.command, ok: last.ok }" in src


def test_conductor_fetches_needs_you_with_runs():
    src = _js()
    load = src[src.index("async function loadRuns()") : src.index("async function toggleRuns()")]
    assert "encodeURIComponent(rootId)}/needs-you`" in load
