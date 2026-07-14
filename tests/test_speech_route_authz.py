"""Deep review 2026-07-13 P1-13 — speech routes must not run for arbitrary
bearer tokens.

STT transcription/VAD and TTS synthesis performed expensive local/remote
inference for ANY valid ``ody_`` token (the global middleware accepted it and
the handlers did no route-level check), and any token could clear the global
TTS cache.

Fix contract:
  - /api/stt/transcribe, /api/stt/vad-probe, /api/tts/synthesize require a
    browser session OR a bearer token carrying the "speech" scope.
  - /api/tts/clear-cache requires admin authority.
  - "speech" is a mintable (non-default) token scope.
"""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routes.stt_routes import setup_stt_routes
from routes.tts_routes import setup_tts_routes


class _FakeTTS:
    available = True

    def synthesize_to_base64(self, text):
        return "QUJD"

    def synthesize(self, text):
        return b"ID3fakemp3"

    def clear_cache(self):
        pass

    def get_stats(self):
        return {}


class _FakeSTT:
    available = True
    last_engine = "fake"

    def transcribe(self, audio_bytes):
        return "hello"

    def get_stats(self):
        return {}


class _FakeVAD:
    available = True

    def probe_audio(self, audio_bytes):
        return SimpleNamespace(speech=True, prob=0.9)


def _client(state: dict | None = None, *, admins=()) -> TestClient:
    app = FastAPI()

    if state is not None:
        @app.middleware("http")
        async def _stamp_auth_state(request, call_next):
            for key, value in state.items():
                setattr(request.state, key, value)
            return await call_next(request)

    app.include_router(setup_tts_routes(_FakeTTS()))
    app.include_router(setup_stt_routes(_FakeSTT(), vad_probe=_FakeVAD()))
    app.state.auth_manager = SimpleNamespace(
        is_configured=True,
        is_admin=lambda user: user in admins,
    )
    return TestClient(app)


def _token_state(scopes):
    return {
        "current_user": "api",
        "api_token": True,
        "api_token_owner": "operator",
        "api_token_scopes": list(scopes),
    }


_AUDIO = {"file": ("probe.wav", b"RIFFfakeaudio", "audio/wav")}


# ── bearer tokens without the speech scope are rejected ──────────


@pytest.mark.parametrize("call", [
    lambda c: c.post("/api/tts/synthesize", json={"text": "hi", "format": "base64"}),
    lambda c: c.post("/api/stt/transcribe", files=_AUDIO),
    lambda c: c.post("/api/stt/vad-probe", files=_AUDIO),
])
def test_chat_scoped_token_gets_403(monkeypatch, call):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    client = _client(_token_state(["chat"]))
    assert call(client).status_code == 403


# ── speech-scoped tokens and browser sessions still work ─────────


def test_speech_scoped_token_can_synthesize(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    client = _client(_token_state(["speech"]))
    resp = client.post("/api/tts/synthesize", json={"text": "hi", "format": "base64"})
    assert resp.status_code == 200
    assert resp.json() == {"audio": "QUJD"}


def test_speech_scoped_token_can_transcribe(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    client = _client(_token_state(["speech"]))
    resp = client.post("/api/stt/transcribe", files=_AUDIO)
    assert resp.status_code == 200
    assert resp.json()["text"] == "hello"


def test_cookie_session_can_use_speech_routes(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    client = _client({"current_user": "alice", "api_token": False})
    assert client.post(
        "/api/tts/synthesize", json={"text": "hi", "format": "base64"}
    ).status_code == 200
    assert client.post("/api/stt/transcribe", files=_AUDIO).status_code == 200


def test_unauthenticated_request_rejected(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    client = _client({})
    resp = client.post("/api/tts/synthesize", json={"text": "hi", "format": "base64"})
    assert resp.status_code in (401, 403)


# ── cache clearing is admin-only ─────────────────────────────────


def test_clear_cache_rejects_non_admin(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    client = _client({"current_user": "alice", "api_token": False}, admins=("boss",))
    assert client.post("/api/tts/clear-cache").status_code == 403


def test_clear_cache_rejects_bearer_tokens(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    client = _client(_token_state(["chat", "speech"]), admins=("boss",))
    assert client.post("/api/tts/clear-cache").status_code == 403


def test_clear_cache_allows_admin(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    client = _client({"current_user": "boss", "api_token": False}, admins=("boss",))
    resp = client.post("/api/tts/clear-cache")
    assert resp.status_code == 200
    assert resp.json()["success"] is True


# ── scope vocabulary ─────────────────────────────────────────────


def test_speech_scope_is_mintable_but_not_default():
    from routes.api_token_routes import ALLOWED_SCOPES, DEFAULT_SCOPES

    assert "speech" in ALLOWED_SCOPES
    assert "speech" not in DEFAULT_SCOPES
