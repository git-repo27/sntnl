"""Codex bridge chunk 1: external run registration + document routes.

External prompts/logs are UNTRUSTED DATA — served for display and (later)
parsed for telemetry, never followed. Paths are confined to workspace
roots (+ the conductor's codex scratch dir) with the sensitive-path deny
list applied.
"""
import time

import pytest
from starlette.testclient import TestClient

from tests.test_sntnl_hud_routes import (  # noqa: F401  (fixtures re-exported)
    SESSION_COOKIE,
    _TOKEN,
    authenticated_client,
    workspace_run_db,
)

import app as app_module
from routes import sntnl_hud_routes as hud_routes


@pytest.fixture()
def bridge_root(monkeypatch, tmp_path):
    (tmp_path / "task-prompt.txt").write_text("ENVIRONMENT\n- repo …\n")
    (tmp_path / "task-codex-run.log").write_text(
        "OpenAI Codex v0.142.5\nexec\n/bin/bash -lc \"ls\" in /tmp\n succeeded in 1ms:\n"
    )
    monkeypatch.setattr(
        hud_routes,
        "list_roots",
        lambda: {"r1": {"id": "r1", "label": "R1", "path": str(tmp_path)}},
    )
    return tmp_path


def _register(client, root, **overrides):
    body = {
        "instruction": "harden session refresh",
        "prompt_path": str(root / "task-prompt.txt"),
        "log_path": str(root / "task-codex-run.log"),
        "model": "gpt-5.6-sol",
        "effort": "ultra",
    }
    body.update(overrides)
    return client.post("/api/sntnl/workspace/r1/external-runs", json=body)


def test_external_run_registers_with_meta_and_docs(
    authenticated_client, workspace_run_db, bridge_root
):
    created = _register(authenticated_client, bridge_root)
    assert created.status_code == 200
    run = created.json()
    assert run["id"].startswith("xc")
    assert run["status"] == "done" and run["finished_at"]
    meta = run["meta"]
    assert meta["external"]["engine"] == "codex"
    assert meta["model"] == "gpt-5.6-sol" and meta["effort"] == "ultra"
    assert meta["run_mode"] == "external"

    doc = authenticated_client.get(
        f"/api/sntnl/workspace/runs/{run['id']}/external-doc?kind=prompt"
    )
    assert doc.status_code == 200
    assert "ENVIRONMENT" in doc.json()["text"]
    log = authenticated_client.get(
        f"/api/sntnl/workspace/runs/{run['id']}/external-doc?kind=log"
    ).json()
    assert "exec" in log["text"] and log["truncated"] is False


def test_external_run_validation_and_confinement(
    authenticated_client, workspace_run_db, bridge_root
):
    # Outside every allowed root → refused.
    assert _register(
        authenticated_client, bridge_root, prompt_path="/etc/hostname", log_path=None
    ).status_code == 400
    # Sensitive paths refused even if someone allowlists a broad root.
    assert _register(
        authenticated_client, bridge_root,
        prompt_path=str(bridge_root / ".ssh" / "id_rsa"), log_path=None,
    ).status_code == 400
    # Missing file, empty instruction, bad status, no docs at all.
    assert _register(
        authenticated_client, bridge_root, prompt_path=str(bridge_root / "nope.txt")
    ).status_code == 400
    assert _register(authenticated_client, bridge_root, instruction="").status_code == 400
    assert _register(authenticated_client, bridge_root, status="paused").status_code == 400
    assert _register(
        authenticated_client, bridge_root, prompt_path=None, log_path=None
    ).status_code == 400


def test_external_doc_route_guards(authenticated_client, workspace_run_db, bridge_root):
    run = _register(authenticated_client, bridge_root, log_path=None).json()
    assert authenticated_client.get(
        f"/api/sntnl/workspace/runs/{run['id']}/external-doc?kind=log"
    ).status_code == 404
    assert authenticated_client.get(
        f"/api/sntnl/workspace/runs/{run['id']}/external-doc?kind=weird"
    ).status_code == 400
    assert authenticated_client.get(
        "/api/sntnl/workspace/runs/missing000/external-doc?kind=prompt"
    ).status_code == 404


def test_external_routes_require_admin(monkeypatch):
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
    assert client.post(
        "/api/sntnl/workspace/r1/external-runs",
        cookies={SESSION_COOKIE: _TOKEN},
        json={"instruction": "x"},
    ).status_code == 403
    assert client.get(
        "/api/sntnl/workspace/runs/xcabc/external-doc",
        cookies={SESSION_COOKIE: _TOKEN},
    ).status_code == 403


def test_frontend_links_and_engine_tag_pins():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "static" / "sntnl" / "js" / "code.js").read_text(
        encoding="utf-8"
    )
    assert "function externalDocLinks(run)" in src
    assert "external-doc?kind=" in src
    # Engine tag leads with the external engine (codex · model · effort).
    assert "meta?.external?.engine" in src
