"""TTS provider readiness must describe the server endpoint honestly."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routes.tts_routes import setup_tts_routes
from services.tts.tts_service import TTSService


def _browser_settings():
    return {
        "tts_enabled": True,
        "tts_provider": "browser",
        "tts_model": "tts-1",
        "tts_voice": "alloy",
        "tts_speed": "1",
    }


def test_browser_tts_stats_separate_browser_mode_from_server_readiness(monkeypatch, tmp_path):
    service = TTSService(cache_dir=str(tmp_path))
    monkeypatch.setattr(service, "_load_settings", _browser_settings)

    stats = service.get_stats()

    assert stats["provider"] == "browser"
    assert stats["browser_mode"] is True
    assert stats["server_available"] is False
    assert stats["available"] is False
    assert stats["ready"] is False


def test_browser_tts_server_endpoint_returns_clear_503(monkeypatch, tmp_path):
    service = TTSService(cache_dir=str(tmp_path))
    monkeypatch.setattr(service, "_load_settings", _browser_settings)
    app = FastAPI()

    @app.middleware("http")
    async def _browser_session(request, call_next):
        request.state.current_user = "alice"
        request.state.api_token = False
        return await call_next(request)

    app.include_router(setup_tts_routes(service))

    response = TestClient(app).post("/api/tts/synthesize", json={"text": "hello"})

    assert response.status_code == 503
    message = response.json()["detail"]["message"].lower()
    assert "browser tts" in message
    assert "server synthesis endpoint" in message


def test_tts_stats_use_one_settings_snapshot(monkeypatch, tmp_path):
    service = TTSService(cache_dir=str(tmp_path))
    calls = 0

    def alternating_settings():
        nonlocal calls
        calls += 1
        if calls == 1:
            return _browser_settings()
        return {
            **_browser_settings(),
            "tts_provider": "endpoint:voice",
        }

    monkeypatch.setattr(service, "_load_settings", alternating_settings)

    stats = service.get_stats()

    assert calls == 1
    assert stats["browser_mode"] is True
    assert stats["server_available"] is False
