"""Browser STT is a client capability, never server endpoint readiness."""

from pathlib import Path

import pytest

from services.stt.stt_service import STTService


_REPO = Path(__file__).resolve().parent.parent
_VOICE_CORE_JS = _REPO / "static" / "shared" / "voiceCore.js"


def _settings(provider: str) -> dict:
    return {
        "stt_enabled": True,
        "stt_provider": provider,
        "stt_model": "base",
        "stt_language": "",
        "stt_remote_enabled": False,
    }


def test_stt_stats_distinguish_server_readiness_from_browser_mode(monkeypatch):
    service = STTService()
    monkeypatch.setattr(service, "_load_settings", lambda: _settings("browser"))

    stats = service.get_stats()

    assert stats["provider"] == "browser"
    assert stats["available"] is False
    assert stats["server_available"] is False
    assert stats["browser_mode"] is True
    assert service.available is False
    assert service.server_available is False
    assert service.browser_mode is True


def test_stt_stats_report_server_provider_separately(monkeypatch):
    service = STTService()
    monkeypatch.setattr(service, "_load_settings", lambda: _settings("local"))
    monkeypatch.setattr(service, "_get_whisper", lambda: object())

    stats = service.get_stats()

    assert stats["available"] is True
    assert stats["server_available"] is True
    assert stats["browser_mode"] is False


class _BrowserStt:
    browser_mode = True
    server_available = False
    available = False

    def transcribe(self, _audio_bytes):
        raise AssertionError("browser mode must not call server transcription")


class _UnusedVad:
    available = True

    def probe_audio(self, _audio_bytes):
        raise AssertionError("browser mode must not call the server VAD probe")


def _browser_client():
    fastapi = pytest.importorskip("fastapi")
    pytest.importorskip("fastapi.testclient")
    from fastapi.testclient import TestClient
    from routes.stt_routes import setup_stt_routes

    app = fastapi.FastAPI()

    @app.middleware("http")
    async def _stamp_session(request, call_next):
        request.state.current_user = "tester"
        request.state.api_token = False
        return await call_next(request)

    app.include_router(setup_stt_routes(_BrowserStt(), vad_probe=_UnusedVad()))
    return TestClient(app)


@pytest.mark.parametrize("path", ["/api/stt/transcribe", "/api/stt/vad-probe"])
def test_browser_mode_server_endpoints_return_clear_503(path):
    response = _browser_client().post(
        path,
        files={"file": ("voice.webm", b"audio", "audio/webm")},
    )

    assert response.status_code == 503
    message = response.json()["detail"]["message"]
    assert "Browser STT is client-side only" in message
    assert "server" in message.lower()


def test_shared_voice_core_requires_server_availability_and_rejects_browser_mode():
    source = _VOICE_CORE_JS.read_text(encoding="utf-8")

    assert (
        "state.available = stats.server_available === true && stats.browser_mode !== true;"
        in source
    )
    assert "state.available = Boolean(stats.available);" not in source
    assert "state.streamingAvailable = state.available && Boolean(stats.streaming);" in source
    assert "setStatus(state.available ? 'READY' : 'NOT READY');" in source
