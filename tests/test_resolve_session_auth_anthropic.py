"""resolve_session_auth must treat the Anthropic OAuth bearer as request-local.

Anthropic subscription endpoints share api.anthropic.com with API-key
endpoints, so the ephemeral subscription bearer is recognized by token shape
(sk-ant-oat… / JWT — see anthropic_subscription.is_oauth_token). Like the
ChatGPT Subscription bearer it is re-minted on every request and must never be
written to the plaintext sessions.headers column; API-key Anthropic endpoints
keep the normal persist-once behavior.
"""

import types

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import routes.chat_helpers as chat_helpers
import src.endpoint_resolver as endpoint_resolver
from core.database import Base, ModelEndpoint, Session as DbSession

_ANTHROPIC_BASE = "https://api.anthropic.com"


def _mem_db(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    # Match production SessionLocal (core.database) which is autoflush=False.
    TestSessionLocal = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(chat_helpers, "SessionLocal", TestSessionLocal)
    return TestSessionLocal


def _seed(TestSessionLocal, session_headers=None, endpoint_url=_ANTHROPIC_BASE):
    db = TestSessionLocal()
    try:
        db.add(ModelEndpoint(
            id="ep1", name="Anthropic", base_url=_ANTHROPIC_BASE,
            provider_auth_id="auth1", owner="alice", is_enabled=True, api_key=None,
        ))
        db.add(DbSession(
            id="sess1", name="chat", endpoint_url=endpoint_url,
            model="claude-opus-4-8", owner="alice", headers=session_headers or {},
        ))
        db.commit()
    finally:
        db.close()


def test_anthropic_oauth_bearer_is_not_written_to_sessions_table(monkeypatch):
    TestSessionLocal = _mem_db(monkeypatch)
    _seed(TestSessionLocal)

    # A live subscription bearer is minted from the local Claude login.
    monkeypatch.setattr(
        endpoint_resolver, "resolve_endpoint_runtime",
        lambda ep, owner=None: (_ANTHROPIC_BASE, "sk-ant-oat01-LIVE"),
    )

    sess = types.SimpleNamespace(
        id="sess1", endpoint_url=_ANTHROPIC_BASE, model="claude-opus-4-8",
        owner="alice", headers={},
    )
    chat_helpers.resolve_session_auth(sess, "sess1", owner="alice")

    # In-memory session got request-local OAuth auth for this request...
    assert sess.headers["Authorization"] == "Bearer sk-ant-oat01-LIVE"

    # ...but the DB row must NOT have the bearer persisted.
    db = TestSessionLocal()
    try:
        row = db.query(DbSession).filter(DbSession.id == "sess1").first()
        stored = row.headers or {}
        assert not any(k.lower() == "authorization" for k in stored), (
            f"Anthropic OAuth bearer leaked into sessions table: {stored}"
        )
    finally:
        db.close()


def test_anthropic_oauth_bearer_is_reminted_when_session_already_has_one(monkeypatch):
    """An existing (possibly expired) OAuth bearer must not short-circuit resolution."""
    TestSessionLocal = _mem_db(monkeypatch)
    _seed(TestSessionLocal)

    monkeypatch.setattr(
        endpoint_resolver, "resolve_endpoint_runtime",
        lambda ep, owner=None: (_ANTHROPIC_BASE, "sk-ant-oat01-FRESH"),
    )

    sess = types.SimpleNamespace(
        id="sess1", endpoint_url=_ANTHROPIC_BASE, model="claude-opus-4-8",
        owner="alice",
        headers={"Authorization": "Bearer sk-ant-oat01-STALE",
                 "anthropic-version": "2023-06-01"},
    )
    chat_helpers.resolve_session_auth(sess, "sess1", owner="alice")

    assert sess.headers["Authorization"] == "Bearer sk-ant-oat01-FRESH", (
        "stale Anthropic OAuth bearer was reused instead of re-minted"
    )


def test_anthropic_oauth_clears_previously_persisted_bearer(monkeypatch):
    """A bearer left at rest by an older code path is stripped on next resolve."""
    TestSessionLocal = _mem_db(monkeypatch)
    _seed(TestSessionLocal,
          session_headers={"Authorization": "Bearer sk-ant-oat01-LEAKED"})

    monkeypatch.setattr(
        endpoint_resolver, "resolve_endpoint_runtime",
        lambda ep, owner=None: (_ANTHROPIC_BASE, "sk-ant-oat01-LIVE"),
    )

    sess = types.SimpleNamespace(
        id="sess1", endpoint_url=_ANTHROPIC_BASE, model="claude-opus-4-8",
        owner="alice",
        headers={"Authorization": "Bearer sk-ant-oat01-LEAKED"},
    )
    chat_helpers.resolve_session_auth(sess, "sess1", owner="alice")

    db = TestSessionLocal()
    try:
        row = db.query(DbSession).filter(DbSession.id == "sess1").first()
        stored = row.headers or {}
        assert not any(k.lower() == "authorization" for k in stored), (
            f"stale Anthropic OAuth bearer was not cleared: {stored}"
        )
    finally:
        db.close()


def test_anthropic_api_key_auth_is_still_persisted(monkeypatch):
    """API-key Anthropic endpoints keep the normal persist-once behavior."""
    TestSessionLocal = _mem_db(monkeypatch)
    _seed(TestSessionLocal)

    monkeypatch.setattr(
        endpoint_resolver, "resolve_endpoint_runtime",
        lambda ep, owner=None: (_ANTHROPIC_BASE, "sk-ant-api03-KEY"),
    )

    sess = types.SimpleNamespace(
        id="sess1", endpoint_url=_ANTHROPIC_BASE, model="claude-opus-4-8",
        owner="alice", headers={},
    )
    chat_helpers.resolve_session_auth(sess, "sess1", owner="alice")

    # API keys go out as x-api-key and are persisted as before.
    assert sess.headers.get("x-api-key") == "sk-ant-api03-KEY"
    db = TestSessionLocal()
    try:
        row = db.query(DbSession).filter(DbSession.id == "sess1").first()
        stored = row.headers or {}
        assert stored.get("x-api-key") == "sk-ant-api03-KEY", (
            f"Anthropic API-key auth was not persisted: {stored}"
        )
    finally:
        db.close()


def test_anthropic_fallback_auth_is_not_written_to_sessions_table(monkeypatch):
    """Fallback endpoint selection must keep the OAuth bearer request-local."""
    TestSessionLocal = _mem_db(monkeypatch)
    db = TestSessionLocal()
    try:
        db.add(ModelEndpoint(
            id="ep1", name="Anthropic", base_url=_ANTHROPIC_BASE,
            provider_auth_id="auth1", owner="alice", is_enabled=True, api_key=None,
            cached_models='["claude-opus-4-8"]',
        ))
        db.add(DbSession(
            id="sess1", name="chat", endpoint_url="https://old.example/v1",
            model="old-model", owner="alice", headers={},
        ))
        db.commit()
    finally:
        db.close()

    monkeypatch.setattr(
        endpoint_resolver, "resolve_endpoint_runtime",
        lambda ep, owner=None: (_ANTHROPIC_BASE, "sk-ant-oat01-LIVE"),
    )
    # Real bases get a live /v1/models ping — stub it out.
    monkeypatch.setattr(
        "requests.get",
        lambda *a, **kw: types.SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"data": [{"id": "claude-opus-4-8"}]},
        ),
    )

    sess = types.SimpleNamespace(
        id="sess1", endpoint_url="https://old.example/v1", model="old-model",
        owner="alice", headers={},
    )
    result = chat_helpers.try_fallback_endpoint(sess, "sess1")

    assert result is not None and result["endpoint_name"] == "Anthropic"
    assert sess.headers["Authorization"] == "Bearer sk-ant-oat01-LIVE"

    db = TestSessionLocal()
    try:
        row = db.query(DbSession).filter(DbSession.id == "sess1").first()
        stored = row.headers or {}
        assert not any(k.lower() == "authorization" for k in stored), (
            f"Anthropic fallback bearer leaked into sessions table: {stored}"
        )
    finally:
        db.close()
