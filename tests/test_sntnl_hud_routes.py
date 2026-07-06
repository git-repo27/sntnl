"""Route coverage for the S.N.T.N.L HUD shell."""

import sys
import time
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("starlette.testclient")

from starlette.testclient import TestClient

# tests/conftest.py installs a lightweight src.database stub for collection.
# app.py imports src.webhook_manager at startup, which needs this re-export.
if "src.database" in sys.modules and not hasattr(sys.modules["src.database"], "Webhook"):
    sys.modules["src.database"].Webhook = MagicMock()

import app as app_module
from routes.auth_routes import SESSION_COOKIE


_TOKEN = "sntnl-test-session"


@pytest.fixture()
def authenticated_client(monkeypatch):
    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"alice": {"password_hash": "hash", "is_admin": True}}},
    )
    monkeypatch.setattr(
        app_module.auth_manager,
        "_sessions",
        {_TOKEN: {"username": "alice", "expiry": time.time() + 3600}},
    )
    return TestClient(
        app_module.app,
        cookies={SESSION_COOKIE: _TOKEN},
        follow_redirects=False,
    )


def test_root_serves_sntnl_hud(authenticated_client):
    response = authenticated_client.get("/")

    assert response.status_code == 200
    assert "S . N . T . N . L" in response.text
    assert 'id="core-stage"' in response.text
    assert 'id="result-card-template"' in response.text


def test_sntnl_route_serves_hud(authenticated_client):
    response = authenticated_client.get("/sntnl")

    assert response.status_code == 200
    assert "SENTINEL NEURAL TERMINAL" in response.text
    assert 'id="deck-grid"' in response.text


def test_classic_route_serves_existing_index(authenticated_client):
    response = authenticated_client.get("/classic")

    assert response.status_code == 200
    assert "<title>Odysseus Chat</title>" in response.text
    assert "S . N . T . N . L" not in response.text


@pytest.mark.parametrize("path", ["/", "/classic", "/sntnl"])
def test_sntnl_shell_routes_inherit_auth_redirect(monkeypatch, path):
    if not app_module.AUTH_ENABLED:
        pytest.skip("auth middleware was disabled when app.py was imported")

    monkeypatch.setattr(
        app_module.auth_manager,
        "_config",
        {"users": {"alice": {"password_hash": "hash", "is_admin": True}}},
    )
    monkeypatch.setattr(app_module.auth_manager, "_sessions", {})

    client = TestClient(app_module.app, follow_redirects=False)
    response = client.get(path)

    assert response.status_code == 302
    assert response.headers["location"] == "/login"


@pytest.mark.parametrize(
    "path",
    ["/notes", "/calendar", "/cookbook", "/email", "/memory", "/gallery", "/tasks", "/library"],
)
def test_spa_deep_links_serve_classic_shell(authenticated_client, path):
    """Per-tool deep links belong to the classic SPA (its JS auto-opens the
    matching modal from pathname) — the HUD taking over "/" must not capture
    them."""
    response = authenticated_client.get(path)

    assert response.status_code == 200
    assert "<title>Odysseus Chat</title>" in response.text
    assert "S . N . T . N . L" not in response.text
