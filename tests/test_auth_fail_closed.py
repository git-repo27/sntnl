"""Deep review 2026-07-13 P1-03 — a damaged auth.json must not reopen
public first-run admin setup.

An existing but corrupt/unreadable auth.json was treated exactly like a
never-configured installation: ``_load`` swallowed the error, ``_config``
became ``{}``, ``is_configured`` went False, and the publicly-exempt
``/api/auth/setup`` accepted a brand-new admin — letting an attacker take
over an instance whose credential store could otherwise be recovered.

Fix contract:
  - AuthManager distinguishes "file missing" (first run) from "file exists
    but failed to load" (``load_failed=True``).
  - ``setup()`` refuses while load_failed.
  - ``_save`` refuses to overwrite the damaged store, so no code path can
    clobber a recoverable auth.json.
  - The /api/auth/setup route returns 503 with a recovery hint.
"""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.auth import AuthManager


def _corrupt_auth(tmp_path):
    auth_path = tmp_path / "auth.json"
    auth_path.write_text('{"users": {"admin": TRUNCATED', encoding="utf-8")
    return auth_path


def test_corrupt_auth_json_is_not_first_run(tmp_path):
    auth_path = _corrupt_auth(tmp_path)
    mgr = AuthManager(auth_path=str(auth_path))

    assert mgr.load_failed is True
    # No users are loadable, but this must NOT count as a fresh install.
    assert mgr.setup("attacker", "hunter2hunter2") is False
    assert mgr.users == {}


def test_missing_auth_json_is_still_first_run(tmp_path):
    auth_path = tmp_path / "auth.json"
    mgr = AuthManager(auth_path=str(auth_path))

    assert mgr.load_failed is False
    assert mgr.setup("operator", "hunter2hunter2") is True
    assert "operator" in mgr.users
    assert json.loads(auth_path.read_text(encoding="utf-8"))["users"]


def test_damaged_store_is_never_overwritten(tmp_path):
    auth_path = _corrupt_auth(tmp_path)
    original_bytes = auth_path.read_bytes()
    mgr = AuthManager(auth_path=str(auth_path))

    # Any mutating operation must refuse rather than clobber the file.
    try:
        created = mgr.create_user("someone", "hunter2hunter2")
    except Exception:
        created = False
    assert created is False
    assert auth_path.read_bytes() == original_bytes


def test_setup_route_returns_recovery_error_for_damaged_store(tmp_path):
    from routes.auth_routes import setup_auth_routes

    auth_path = _corrupt_auth(tmp_path)
    mgr = AuthManager(auth_path=str(auth_path))

    app = FastAPI()
    app.include_router(setup_auth_routes(mgr))
    client = TestClient(app)

    resp = client.post(
        "/api/auth/setup",
        json={"username": "attacker", "password": "hunter2hunter2"},
    )
    assert resp.status_code == 503
    detail = str(resp.json().get("detail", "")).lower()
    assert "auth" in detail


def test_setup_route_still_works_on_true_first_run(tmp_path):
    from routes.auth_routes import setup_auth_routes

    auth_path = tmp_path / "auth.json"
    mgr = AuthManager(auth_path=str(auth_path))

    app = FastAPI()
    app.include_router(setup_auth_routes(mgr))
    client = TestClient(app)

    resp = client.post(
        "/api/auth/setup",
        json={"username": "operator", "password": "hunter2hunter2"},
    )
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
