"""Anthropic (Claude) subscription: header routing, token resolution, provisioning."""

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.database import Base, ModelEndpoint, ProviderAuthSession
from src import anthropic_subscription as a
from src.endpoint_resolver import build_headers
from src.llm_core import _build_anthropic_headers
import routes.anthropic_subscription_routes as asr


# ── OAuth-token detection + header routing ───────────────────────────────────

@pytest.mark.parametrize("tok,expected", [
    ("sk-ant-oat01-abc", True),
    ("eyJhbGciOiJ.x.y", True),
    ("sk-ant-api03-xyz", False),
    ("", False),
    (None, False),
])
def test_is_oauth_token(tok, expected):
    assert a.is_oauth_token(tok) is expected


def test_build_anthropic_headers_api_key_uses_x_api_key():
    h = _build_anthropic_headers({"Authorization": "Bearer sk-ant-api03-KEY"})
    assert h["x-api-key"] == "sk-ant-api03-KEY"
    assert "Authorization" not in h
    assert "anthropic-beta" not in h


def test_build_anthropic_headers_oauth_keeps_bearer_and_beta():
    h = _build_anthropic_headers({"Authorization": "Bearer sk-ant-oat01-TOK"})
    assert h["Authorization"] == "Bearer sk-ant-oat01-TOK"
    assert h["anthropic-beta"] == a.ANTHROPIC_OAUTH_BETA
    assert "x-api-key" not in h


def test_build_anthropic_headers_oauth_in_x_api_key_is_normalized():
    h = _build_anthropic_headers({"x-api-key": "sk-ant-oat01-TOK"})
    assert h["Authorization"] == "Bearer sk-ant-oat01-TOK"
    assert h["anthropic-beta"] == a.ANTHROPIC_OAUTH_BETA
    assert "x-api-key" not in h


def test_build_anthropic_headers_preserves_and_dedups_beta():
    h = _build_anthropic_headers(
        {"Authorization": "Bearer sk-ant-oat01-T", "anthropic-beta": "foo, oauth-2025-04-20"}
    )
    assert h["anthropic-beta"] == "foo, oauth-2025-04-20"


def test_endpoint_resolver_build_headers_anthropic_api_key():
    bh = build_headers("sk-ant-api03-KEY", "https://api.anthropic.com")
    assert bh["x-api-key"] == "sk-ant-api03-KEY"
    assert "Authorization" not in bh


def test_endpoint_resolver_build_headers_anthropic_oauth():
    bh = build_headers("sk-ant-oat01-TOK", "https://api.anthropic.com")
    assert bh["Authorization"] == "Bearer sk-ant-oat01-TOK"
    assert bh["anthropic-beta"] == a.ANTHROPIC_OAUTH_BETA
    assert "x-api-key" not in bh


# ── Local-login token resolution ─────────────────────────────────────────────

def test_resolve_access_token_prefers_ant(monkeypatch):
    monkeypatch.setattr(a, "_ant_token", lambda: "sk-ant-oat01-ANT")
    monkeypatch.setattr(a, "_claude_code_token", lambda: "sk-ant-oat01-CC")
    assert a.resolve_access_token() == "sk-ant-oat01-ANT"


def test_resolve_access_token_falls_back_to_claude_code(monkeypatch):
    monkeypatch.setattr(a, "_ant_token", lambda: None)
    monkeypatch.setattr(a, "_claude_code_token", lambda: "sk-ant-oat01-CC")
    assert a.resolve_access_token() == "sk-ant-oat01-CC"


def test_resolve_access_token_raises_when_no_login(monkeypatch):
    monkeypatch.setattr(a, "_ant_token", lambda: None)
    monkeypatch.setattr(a, "_claude_code_token", lambda: None)
    with pytest.raises(a.AnthropicSubscriptionReauthRequired):
        a.resolve_access_token()


def test_claude_code_token_reads_unexpired(monkeypatch, tmp_path):
    creds = tmp_path / ".credentials.json"
    creds.write_text(json.dumps({
        "claudeAiOauth": {"accessToken": "sk-ant-oat01-CC", "expiresAt": 9999999999999}
    }))
    monkeypatch.setattr(a, "CLAUDE_CODE_CREDENTIALS_PATH", creds)
    assert a._claude_code_token() == "sk-ant-oat01-CC"


def test_claude_code_token_none_when_expired(monkeypatch, tmp_path):
    creds = tmp_path / ".credentials.json"
    creds.write_text(json.dumps({
        "claudeAiOauth": {"accessToken": "sk-ant-oat01-CC", "expiresAt": 1}
    }))
    monkeypatch.setattr(a, "CLAUDE_CODE_CREDENTIALS_PATH", creds)
    assert a._claude_code_token() is None


def test_claude_code_token_none_when_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(a, "CLAUDE_CODE_CREDENTIALS_PATH", tmp_path / "nope.json")
    assert a._claude_code_token() is None


# ── Provisioning ─────────────────────────────────────────────────────────────

def _mem_db(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    TestSessionLocal = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(asr, "SessionLocal", TestSessionLocal)
    return TestSessionLocal


def test_provision_creates_owner_scoped_auth_and_endpoint_without_storing_token(monkeypatch):
    TestSessionLocal = _mem_db(monkeypatch)
    monkeypatch.setattr(asr.anthropic_subscription, "resolve_access_token", lambda: "sk-ant-oat01-T")
    monkeypatch.setattr(asr.anthropic_subscription, "fetch_available_models", lambda tok: ["claude-opus-4-8"])

    res = asr._provision_endpoint("alice")
    assert res["name"] == "Anthropic"
    assert res["models"] == ["claude-opus-4-8"]

    db = TestSessionLocal()
    try:
        auth = db.query(ProviderAuthSession).filter(
            ProviderAuthSession.provider == a.ANTHROPIC_SUBSCRIPTION_PROVIDER
        ).one()
        assert auth.owner == "alice"
        assert auth.label == "Anthropic"
        assert auth.auth_mode == a.ANTHROPIC_SUBSCRIPTION_PROVIDER
        assert not auth.access_token  # token is never persisted
        assert not auth.refresh_token

        ep = db.query(ModelEndpoint).filter(ModelEndpoint.provider_auth_id == auth.id).one()
        assert ep.name == "Anthropic"
        assert ep.api_key is None
        assert json.loads(ep.cached_models) == ["claude-opus-4-8"]
    finally:
        db.close()


def test_provision_reconnect_is_idempotent(monkeypatch):
    TestSessionLocal = _mem_db(monkeypatch)
    monkeypatch.setattr(asr.anthropic_subscription, "resolve_access_token", lambda: "sk-ant-oat01-T")
    monkeypatch.setattr(asr.anthropic_subscription, "fetch_available_models", lambda tok: ["claude-opus-4-8"])

    asr._provision_endpoint("alice")
    asr._provision_endpoint("alice")

    db = TestSessionLocal()
    try:
        assert db.query(ProviderAuthSession).count() == 1
        assert db.query(ModelEndpoint).count() == 1
    finally:
        db.close()


def test_provision_raises_reauth_when_no_login(monkeypatch):
    _mem_db(monkeypatch)

    def _boom():
        raise a.AnthropicSubscriptionReauthRequired("no login")

    monkeypatch.setattr(asr.anthropic_subscription, "resolve_access_token", _boom)
    with pytest.raises(a.AnthropicSubscriptionReauthRequired):
        asr._provision_endpoint("alice")


# ── Model discovery (model_routes probe path) ────────────────────────────────

def _capture_probe(monkeypatch):
    import types
    import routes.model_routes as mr

    captured = {}

    def _fake_get(url, headers=None, **kw):
        captured["url"] = url
        captured["headers"] = dict(headers or {})
        return types.SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"data": [{"id": "claude-fable-5"}]},
        )

    monkeypatch.setattr(mr.httpx, "get", _fake_get)
    return mr, captured


def test_probe_endpoint_oauth_token_sends_bearer_and_beta(monkeypatch):
    mr, captured = _capture_probe(monkeypatch)
    models = mr._probe_endpoint("https://api.anthropic.com", "sk-ant-oat01-T")
    assert models == ["claude-fable-5"]
    h = captured["headers"]
    assert h.get("Authorization") == "Bearer sk-ant-oat01-T"
    assert a.ANTHROPIC_OAUTH_BETA in h.get("anthropic-beta", "")
    assert "x-api-key" not in h


def test_probe_endpoint_api_key_sends_x_api_key(monkeypatch):
    mr, captured = _capture_probe(monkeypatch)
    models = mr._probe_endpoint("https://api.anthropic.com", "sk-ant-api03-K")
    assert models == ["claude-fable-5"]
    h = captured["headers"]
    assert h.get("x-api-key") == "sk-ant-api03-K"
    assert "Authorization" not in h


def test_row_probe_key_resolves_provider_auth_rows(monkeypatch):
    import types
    import routes.model_routes as mr

    monkeypatch.setattr(mr, "_resolve_probe_key", lambda ep: "sk-ant-oat01-MINTED")
    sub_row = types.SimpleNamespace(provider_auth_id="auth1", api_key=None)
    assert mr._row_probe_key(sub_row) == "sk-ant-oat01-MINTED"

    plain_row = types.SimpleNamespace(provider_auth_id=None, api_key="sk-plain")
    assert mr._row_probe_key(plain_row) == "sk-plain"
