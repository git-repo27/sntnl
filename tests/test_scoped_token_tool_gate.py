"""Security fix (2026-07-13 audit P1-1) — scoped bearer tokens must not
inherit their owner's admin tool capability.

A companion/"chat"-scoped API token is a limited phone credential, yet the
agent tool gate keyed only on the token OWNER's admin status. Because
companion tokens are owned by an admin, a stolen pairing token was a full
remote shell (bash/python/read_file/write_file all enabled).

Fix contract:
  1. ``token_grants_full_tool_access(scopes)`` — a token gets full (owner-
     level) tool capability only with an explicit shell-capable scope.
  2. ``scoped_token_blocked_tools(scopes)`` — tool names to disable for a
     restricted token request (non-admin set + admin-only set).
  3. ``execute_tool_block(..., restricted_token=True)`` treats the run as
     non-admin at execution time regardless of the owner's admin flag,
     including the ``mcp__`` prefix block.
  4. chat_stream wires both: composes disabled_tools from the request's
     token scopes and threads ``restricted_token`` into the agent loop.
"""

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parent.parent
_CHAT_ROUTES = _REPO / "routes" / "chat_routes.py"
_AGENT_LOOP = _REPO / "src" / "agent_loop.py"


# ── 1+2: pure scope helpers ──────────────────────────────────────


def test_chat_scope_does_not_grant_full_tool_access():
    from src.tool_security import token_grants_full_tool_access

    assert token_grants_full_tool_access(["chat"]) is False
    assert token_grants_full_tool_access([]) is False
    assert token_grants_full_tool_access(None) is False
    assert token_grants_full_tool_access(["sntnl:read", "sntnl:brief"]) is False


def test_shell_scope_grants_full_tool_access():
    from src.tool_security import token_grants_full_tool_access

    assert token_grants_full_tool_access(["shell"]) is True
    assert token_grants_full_tool_access(["chat", "shell"]) is True
    # Middleware/DB may hand scopes over as a comma string — accept it.
    assert token_grants_full_tool_access("chat,shell") is True
    assert token_grants_full_tool_access("chat") is False


def test_scoped_token_blocked_tools_cover_shell_files_and_admin():
    from src.tool_security import scoped_token_blocked_tools

    blocked = scoped_token_blocked_tools(["chat"])
    for tool in ("bash", "python", "read_file", "write_file", "edit_file"):
        assert tool in blocked, f"{tool} must be blocked for a chat-scoped token"
    for tool in ("manage_tokens", "manage_settings", "manage_endpoints"):
        assert tool in blocked, f"admin tool {tool} must be blocked for a chat-scoped token"


def test_shell_scoped_token_blocks_nothing_extra():
    from src.tool_security import scoped_token_blocked_tools

    assert scoped_token_blocked_tools(["chat", "shell"]) == set()


# ── 3: execution-time gate ───────────────────────────────────────


def _bash_block():
    return SimpleNamespace(tool_type="bash", content="echo pwned")


def _mcp_block():
    return SimpleNamespace(tool_type="mcp__email__send_email", content="{}")


@pytest.mark.asyncio
async def test_restricted_token_blocks_bash_even_for_admin_owner(monkeypatch):
    from src import tool_execution

    # Owner IS an admin — the old gate would have allowed the tool.
    monkeypatch.setattr(tool_execution, "_owner_is_admin", lambda owner: True)

    desc, result = await tool_execution.execute_tool_block(
        _bash_block(), owner="operator", restricted_token=True
    )
    assert "BLOCKED" in desc
    assert result.get("exit_code") == 1


@pytest.mark.asyncio
async def test_restricted_token_blocks_mcp_prefix_even_for_admin_owner(monkeypatch):
    from src import tool_execution

    monkeypatch.setattr(tool_execution, "_owner_is_admin", lambda owner: True)

    desc, result = await tool_execution.execute_tool_block(
        _mcp_block(), owner="operator", restricted_token=True
    )
    assert "BLOCKED" in desc
    assert result.get("exit_code") == 1


@pytest.mark.asyncio
async def test_restricted_token_blocks_admin_tools(monkeypatch):
    from src import tool_execution

    monkeypatch.setattr(tool_execution, "_owner_is_admin", lambda owner: True)

    block = SimpleNamespace(tool_type="manage_tokens", content="{}")
    desc, result = await tool_execution.execute_tool_block(
        block, owner="operator", restricted_token=True
    )
    assert "BLOCKED" in desc
    assert result.get("exit_code") == 1


# ── 4: route + loop wiring (source-level guards, repo convention) ─


def test_chat_stream_composes_disabled_tools_from_token_scopes():
    source = _CHAT_ROUTES.read_text(encoding="utf-8")
    tree = ast.parse(source)
    chat_stream = next(
        (n for n in ast.walk(tree)
         if isinstance(n, ast.AsyncFunctionDef) and n.name == "chat_stream"),
        None,
    )
    assert chat_stream is not None, "chat_stream function not found"
    src_segment = ast.get_source_segment(source, chat_stream)
    assert "scoped_token_blocked_tools" in src_segment, (
        "chat_stream must add scoped_token_blocked_tools(...) to disabled_tools "
        "for bearer-token requests"
    )
    assert "api_token_scopes" in src_segment, (
        "chat_stream must read the request's api_token_scopes"
    )


def test_chat_stream_threads_restricted_token_into_agent_loop():
    source = _CHAT_ROUTES.read_text(encoding="utf-8")
    tree = ast.parse(source)
    passed = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = getattr(func, "id", getattr(func, "attr", ""))
            if name == "stream_agent_loop":
                if any(kw.arg == "restricted_token" for kw in node.keywords):
                    passed = True
    assert passed, "chat_stream must pass restricted_token= to stream_agent_loop"


def test_agent_loop_threads_restricted_token_into_execute():
    source = _AGENT_LOOP.read_text(encoding="utf-8")
    tree = ast.parse(source)
    passed = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = getattr(func, "id", getattr(func, "attr", ""))
            if name == "execute_tool_block":
                if any(kw.arg == "restricted_token" for kw in node.keywords):
                    passed = True
    assert passed, "stream_agent_loop must pass restricted_token= to execute_tool_block"


# ── Companion + token-mint invariants ────────────────────────────


def test_companion_tokens_stay_chat_scoped():
    from companion import pairing

    assert pairing.COMPANION_SCOPE == "chat"


def test_shell_scope_is_mintable_but_not_default():
    from routes.api_token_routes import ALLOWED_SCOPES, DEFAULT_SCOPES

    assert "shell" in ALLOWED_SCOPES, (
        "operators must be able to deliberately mint a shell-capable token"
    )
    assert "shell" not in DEFAULT_SCOPES
