import sys
import types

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


def _settings(provider="local", model="base", language="en"):
    return {
        "stt_enabled": True,
        "stt_provider": provider,
        "stt_model": model,
        "stt_language": language,
    }


def test_local_transcribe_records_latency_audio_duration_and_stats(monkeypatch):
    service = STTService()
    clock = FakeClock()
    monkeypatch.setattr(stt_module, "time", clock, raising=False)
    monkeypatch.setattr(service, "_load_settings", lambda: _settings())

    class Segment:
        text = " hello "

    class Info:
        language = "en"
        language_probability = 0.99
        duration = 2.75

    class MockWhisper:
        def transcribe(self, _path, **_kwargs):
            clock.advance(1.25)
            return [Segment()], Info()

    monkeypatch.setattr(service, "_get_whisper", lambda: MockWhisper())

    assert service.transcribe(b"audio") == "hello"

    stats = service.get_stats()
    assert stats["last_latency_ms"] == pytest.approx(1250.0)
    assert stats["avg_latency_ms"] == pytest.approx(1250.0)
    assert stats["runs"] == 1
    assert stats["model_load_ms"] is None
    assert stats["model_loaded"] is True

    run = list(service._latency_runs)[0]
    assert run["ms"] == pytest.approx(1250.0)
    assert run["audio_s"] == 2.75
    assert run["provider"] == "local"
    assert run["model"] == "base"
    assert run["ts"] == pytest.approx(clock.current)


def test_transcription_latency_ring_keeps_last_20_and_averages(monkeypatch):
    service = STTService()
    clock = FakeClock()
    monkeypatch.setattr(stt_module, "time", clock, raising=False)
    monkeypatch.setattr(service, "_load_settings", lambda: _settings(provider="endpoint:voice", model="whisper-1", language=""))

    latencies_ms = iter(range(1, 22))

    def fake_api(_audio_bytes, _endpoint_id, _model, _language=""):
        latency_ms = next(latencies_ms)
        clock.advance(latency_ms / 1000)
        return f"transcript {latency_ms}"

    monkeypatch.setattr(service, "_transcribe_api", fake_api)

    for _ in range(21):
        assert service.transcribe(b"audio").startswith("transcript")

    stats = service.get_stats()
    assert stats["runs"] == 20
    assert stats["last_latency_ms"] == pytest.approx(21.0)
    assert stats["avg_latency_ms"] == pytest.approx(11.5)
    assert [run["ms"] for run in service._latency_runs] == pytest.approx(list(range(2, 22)))
    assert {run["audio_s"] for run in service._latency_runs} == {None}
    assert {run["provider"] for run in service._latency_runs} == {"endpoint:voice"}
    assert {run["model"] for run in service._latency_runs} == {"whisper-1"}


def test_get_whisper_records_cold_model_load_once(monkeypatch):
    service = STTService()
    clock = FakeClock()
    monkeypatch.setattr(stt_module, "time", clock, raising=False)
    monkeypatch.setattr(service, "_load_settings", lambda: _settings(model="tiny"))

    class FakeCuda:
        @staticmethod
        def is_available():
            return False

    class FakeWhisperModel:
        def __init__(self, model_size, device, compute_type, **_kwargs):
            self.model_size = model_size
            self.device = device
            self.compute_type = compute_type
            clock.advance(2.5)

    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=FakeCuda))
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=FakeWhisperModel))

    model = service._get_whisper()

    assert model.model_size == "tiny"
    assert model.device == "cpu"
    assert service.get_stats()["model_load_ms"] == pytest.approx(2500.0)

    clock.advance(10)
    assert service._get_whisper() is model
    assert service.get_stats()["model_load_ms"] == pytest.approx(2500.0)


def test_stt_stats_route_includes_latency_fields(monkeypatch):
    fastapi = pytest.importorskip("fastapi")
    pytest.importorskip("fastapi.testclient")

    from fastapi.testclient import TestClient
    from routes.stt_routes import setup_stt_routes

    service = STTService()
    monkeypatch.setattr(service, "_load_settings", lambda: _settings())
    monkeypatch.setattr(service, "_get_whisper", lambda: object())

    app = fastapi.FastAPI()

    @app.middleware("http")
    async def _browser_session(request, call_next):
        request.state.current_user = "alice"
        request.state.api_token = False
        return await call_next(request)

    app.include_router(setup_stt_routes(service))

    body = TestClient(app).get("/api/stt/stats").json()

    assert body["available"] is True
    assert body["provider"] == "local"
    assert body["model"] == "base"
    assert body["language"] == "en"
    assert body["model_loaded"] is True
    assert body["last_latency_ms"] is None
    assert body["avg_latency_ms"] is None
    assert body["runs"] == 0
    assert body["model_load_ms"] is None
