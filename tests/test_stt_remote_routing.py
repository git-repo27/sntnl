import pytest

from services.stt import stt_service as stt_module
from services.stt.stt_service import STTService


class FakeClock:
    def __init__(self, current=100.0):
        self.current = current

    def monotonic(self):
        return self.current

    def advance(self, seconds):
        self.current += seconds


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"status {self.status_code}")


def _settings(token_path, enabled=True, url="http://gpu-stt:17010"):
    return {
        "stt_enabled": True,
        "stt_provider": "local",
        "stt_model": "base",
        "stt_language": "en",
        "stt_remote_enabled": enabled,
        "stt_remote_url": url,
        "stt_remote_token_path": str(token_path),
    }


def _write_token(tmp_path, value="secret-token"):
    token_path = tmp_path / "stt-token"
    token_path.write_text(value, encoding="utf-8")
    return token_path


def test_healthy_remote_transcribes_records_remote_provider_and_stats(monkeypatch, tmp_path):
    service = STTService()
    clock = FakeClock()
    token_path = _write_token(tmp_path)

    monkeypatch.setattr(stt_module, "time", clock, raising=False)
    monkeypatch.setattr(service, "_load_settings", lambda: _settings(token_path))
    monkeypatch.setattr(service, "_get_whisper", lambda: object())
    monkeypatch.setattr(
        service,
        "_transcribe_local",
        lambda *_args, **_kwargs: pytest.fail("healthy remote should not use local fallback"),
    )

    health_calls = []
    post_calls = []

    def fake_get(url, headers=None, timeout=None):
        health_calls.append((url, headers, timeout))
        return FakeResponse(200, {"status": "ok", "model": "small", "device": "cuda", "loaded": True})

    def fake_post(url, headers=None, content=None, timeout=None):
        post_calls.append((url, headers, content, timeout))
        clock.advance(0.042)
        return FakeResponse(200, {"text": "remote text", "language": "en", "duration_s": 2.5, "inference_ms": 42})

    monkeypatch.setattr(stt_module.httpx, "get", fake_get)
    monkeypatch.setattr(stt_module.httpx, "post", fake_post)

    assert service.transcribe(b"utterance bytes") == "remote text"
    assert service.last_engine == "4070"

    assert health_calls == [
        ("http://gpu-stt:17010/health", {"Authorization": "Bearer secret-token"}, pytest.approx(0.2))
    ]
    assert post_calls == [
        ("http://gpu-stt:17010/transcribe", {"Authorization": "Bearer secret-token"}, b"utterance bytes", pytest.approx(1.5))
    ]

    run = list(service._latency_runs)[0]
    assert run["provider"] == "remote"
    assert run["audio_s"] == 2.5

    stats = service.get_stats()
    assert stats["engine"] == "4070"
    assert stats["remote_available"] is True
    assert stats["remote_model"] == "small"


@pytest.mark.parametrize(
    "post_result",
    [
        "http_500",
        "timeout",
        "connect_error",
    ],
)
def test_remote_transcribe_failure_falls_back_to_local_with_same_audio_and_marks_down(
    monkeypatch, tmp_path, post_result
):
    service = STTService()
    clock = FakeClock()
    token_path = _write_token(tmp_path)
    local_audio = []

    monkeypatch.setattr(stt_module, "time", clock, raising=False)
    monkeypatch.setattr(service, "_load_settings", lambda: _settings(token_path))
    monkeypatch.setattr(service, "_get_whisper", lambda: object())

    def fake_local(audio_bytes, language=""):
        local_audio.append((audio_bytes, language))
        clock.advance(0.25)
        return "local fallback"

    def fake_get(_url, headers=None, timeout=None):
        return FakeResponse(200, {"status": "ok", "model": "small", "device": "cuda", "loaded": True})

    def fake_post(_url, headers=None, content=None, timeout=None):
        assert content == b"do not lose this"
        if post_result == "http_500":
            return FakeResponse(500, {"detail": "unavailable"})
        if post_result == "timeout":
            raise stt_module.httpx.TimeoutException("remote timed out")
        raise stt_module.httpx.ConnectError("remote refused connection")

    monkeypatch.setattr(stt_module.httpx, "get", fake_get)
    monkeypatch.setattr(stt_module.httpx, "post", fake_post)
    monkeypatch.setattr(service, "_transcribe_local", fake_local)

    assert service.transcribe(b"do not lose this") == "local fallback"
    assert local_audio == [(b"do not lose this", "en")]
    assert service.last_engine == "local"
    assert service._remote_state["ok"] is False

    run = list(service._latency_runs)[0]
    assert run["provider"] == "local"
    assert service.get_stats()["remote_available"] is False


def test_down_cooldown_skips_remote_health_until_window_expires(monkeypatch, tmp_path):
    service = STTService()
    clock = FakeClock()
    token_path = _write_token(tmp_path)
    health_calls = []

    monkeypatch.setattr(stt_module, "time", clock, raising=False)
    monkeypatch.setattr(service, "_load_settings", lambda: _settings(token_path))
    monkeypatch.setattr(service, "_get_whisper", lambda: object())
    monkeypatch.setattr(service, "_transcribe_local", lambda audio_bytes, language="": f"local {audio_bytes.decode()}")

    def fake_get(url, headers=None, timeout=None):
        health_calls.append(url)
        return FakeResponse(500, {"detail": "down"})

    def fake_post(*_args, **_kwargs):
        pytest.fail("remote POST should not run when health is down")

    monkeypatch.setattr(stt_module.httpx, "get", fake_get)
    monkeypatch.setattr(stt_module.httpx, "post", fake_post)

    assert service.transcribe(b"one") == "local one"
    clock.advance(5.0)
    assert service.transcribe(b"two") == "local two"

    assert health_calls == ["http://gpu-stt:17010/health"]
    assert service.last_engine == "local"


def test_healthy_ttl_reuses_remote_health_verdict(monkeypatch, tmp_path):
    service = STTService()
    clock = FakeClock()
    token_path = _write_token(tmp_path)
    health_calls = []
    post_bodies = []

    monkeypatch.setattr(stt_module, "time", clock, raising=False)
    monkeypatch.setattr(service, "_load_settings", lambda: _settings(token_path))
    monkeypatch.setattr(service, "_get_whisper", lambda: object())
    monkeypatch.setattr(
        service,
        "_transcribe_local",
        lambda *_args, **_kwargs: pytest.fail("healthy cached remote should not use local fallback"),
    )

    def fake_get(url, headers=None, timeout=None):
        health_calls.append(url)
        return FakeResponse(200, {"status": "ok", "model": "small", "device": "cuda", "loaded": True})

    def fake_post(_url, headers=None, content=None, timeout=None):
        post_bodies.append(content)
        return FakeResponse(200, {"text": f"remote {len(post_bodies)}", "duration_s": 1.0})

    monkeypatch.setattr(stt_module.httpx, "get", fake_get)
    monkeypatch.setattr(stt_module.httpx, "post", fake_post)

    assert service.transcribe(b"one") == "remote 1"
    clock.advance(5.0)
    assert service.transcribe(b"two") == "remote 2"

    assert health_calls == ["http://gpu-stt:17010/health"]
    assert post_bodies == [b"one", b"two"]
    assert service.last_engine == "4070"


@pytest.mark.parametrize("token_case", ["missing", "unreadable"])
def test_missing_or_unreadable_token_uses_local_without_http(monkeypatch, tmp_path, token_case):
    service = STTService()
    clock = FakeClock()
    token_path = tmp_path / "stt-token"
    if token_case == "unreadable":
        token_path.mkdir()

    monkeypatch.setattr(stt_module, "time", clock, raising=False)
    monkeypatch.setattr(service, "_load_settings", lambda: _settings(token_path))
    monkeypatch.setattr(service, "_get_whisper", lambda: object())
    monkeypatch.setattr(service, "_transcribe_local", lambda audio_bytes, language="": "local only")
    monkeypatch.setattr(stt_module.httpx, "get", lambda *_args, **_kwargs: pytest.fail("health should not be called"))
    monkeypatch.setattr(stt_module.httpx, "post", lambda *_args, **_kwargs: pytest.fail("post should not be called"))

    assert service.transcribe(b"audio") == "local only"
    assert service.last_engine == "local"

    stats = service.get_stats()
    assert stats["engine"] == "local"
    assert stats["remote_available"] is False
    assert stats["remote_model"] is None


def test_transcribe_route_includes_engine_in_additive_response():
    fastapi = pytest.importorskip("fastapi")
    pytest.importorskip("fastapi.testclient")

    from fastapi.testclient import TestClient
    from routes.stt_routes import setup_stt_routes

    class FakeSTT:
        available = True
        last_engine = "4070"
        seen_audio = None

        def transcribe(self, audio_bytes):
            self.seen_audio = audio_bytes
            return "route transcript"

    service = FakeSTT()
    app = fastapi.FastAPI()

    # The route requires an authenticated session (2026-07-13 P1-13 fix).
    @app.middleware("http")
    async def _stamp_session(request, call_next):
        request.state.current_user = "tester"
        request.state.api_token = False
        return await call_next(request)

    app.include_router(setup_stt_routes(service))

    response = TestClient(app).post(
        "/api/stt/transcribe",
        files={"file": ("voice.webm", b"route audio", "audio/webm")},
    )

    assert response.status_code == 200
    assert response.json() == {"text": "route transcript", "engine": "4070"}
    assert service.seen_audio == b"route audio"
