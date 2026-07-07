"""Voice conversation route: local-first endpoint resolution, short spoken
replies, honest failures (operator 2026-07-07)."""
import pathlib

import pytest

_REPO = pathlib.Path(__file__).resolve().parent.parent
_ROUTES = _REPO / "routes" / "sntnl_hud_routes.py"


def _src() -> str:
    return _ROUTES.read_text(encoding="utf-8")


def test_converse_route_prefers_tunnel_local_endpoints():
    src = _src()
    assert '"/api/sntnl/converse"' in src
    # local-first: the auto-resolver only matches the reserved tunnel range
    assert '"127.0.0.1:170" in (row.base_url or "")' in src
    # no silent cloud fallback — absence is a 503, not a provider call
    assert "No local model endpoint configured" in src


def test_converse_route_uses_configured_endpoint_and_short_replies():
    src = _src()
    assert "sntnl_converse_endpoint_id" in src
    assert "llm_call_async" in src
    # spoken-style, capped replies
    assert "max_tokens=160" in src
    assert "one or two short sentences" in src


def test_converse_defaults_present():
    from src.settings import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["sntnl_converse_endpoint_id"] == ""
