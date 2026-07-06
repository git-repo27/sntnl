import io
import struct
import sys
import types
import wave

import pytest

from services.tts import tts_service as tts_module
from services.tts.tts_service import TTSService


class FakeClock:
    def __init__(self, current=100.0):
        self.current = current

    def monotonic(self):
        return self.current

    def advance(self, seconds):
        self.current += seconds


def _settings(provider="local", model="tts-1", voice="af_heart", speed="1.25"):
    return {
        "tts_enabled": True,
        "tts_provider": provider,
        "tts_model": model,
        "tts_voice": voice,
        "tts_speed": speed,
    }


def _wav(samples, sample_rate=24000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"".join(struct.pack("<h", sample) for sample in samples))
    return buf.getvalue()


def _wav_samples(data):
    with wave.open(io.BytesIO(data), "rb") as wf:
        frames = wf.readframes(wf.getnframes())
    return list(struct.unpack(f"<{len(frames) // 2}h", frames))


def test_local_provider_falls_back_to_cpu_onnx_when_cuda_pipeline_is_unavailable(monkeypatch, tmp_path):
    service = TTSService(cache_dir=str(tmp_path))
    monkeypatch.setattr(service, "_load_settings", lambda: _settings())
    constructed = []

    class UnavailableCuda:
        available = False
        model_load_ms = None

    class AvailableOnnx:
        available = True
        supports_speed = True
        model_load_ms = 1200.0
        label = "Kokoro ONNX CPU"

        def synthesize_raw(self, text, voice, speed=1.0):
            constructed.append(("synthesize", text, voice, speed))
            return _wav([321])

    onnx = AvailableOnnx()

    def make_cuda():
        constructed.append("cuda")
        return UnavailableCuda()

    def make_onnx():
        constructed.append("onnx")
        return onnx

    monkeypatch.setattr(tts_module, "_KokoroPipeline", make_cuda)
    monkeypatch.setattr(tts_module, "_KokoroOnnxPipeline", make_onnx, raising=False)

    assert service.available is True
    assert service._get_kokoro() is onnx
    assert _wav_samples(service.synthesize("ready", use_cache=False)) == [321]
    assert constructed == ["cuda", "onnx", ("synthesize", "ready", "af_heart", 1.25)]
    assert service.get_stats()["model"] == "Kokoro ONNX CPU"
    assert service.get_stats()["model_load_ms"] == pytest.approx(1200.0)


def test_local_provider_prefers_available_cuda_pipeline(monkeypatch, tmp_path):
    service = TTSService(cache_dir=str(tmp_path))
    monkeypatch.setattr(service, "_load_settings", lambda: _settings(speed="1"))
    constructed = []

    class AvailableCuda:
        available = True

        def synthesize_raw(self, text, voice):
            constructed.append(("cuda_synthesize", text, voice))
            return _wav([123])

    def make_cuda():
        constructed.append("cuda")
        return AvailableCuda()

    def make_onnx():
        raise AssertionError("ONNX fallback should not load when CUDA is available")

    monkeypatch.setattr(tts_module, "_KokoroPipeline", make_cuda)
    monkeypatch.setattr(tts_module, "_KokoroOnnxPipeline", make_onnx, raising=False)

    assert service.available is True
    assert _wav_samples(service.synthesize("ready", use_cache=False)) == [123]
    assert constructed == ["cuda", ("cuda_synthesize", "ready", "af_heart")]


def test_local_synthesize_splits_sentences_and_concatenates_wav_chunks(monkeypatch, tmp_path):
    service = TTSService(cache_dir=str(tmp_path))
    monkeypatch.setattr(service, "_load_settings", lambda: _settings(speed="1.5"))

    class FakeLocal:
        available = True
        supports_speed = True

        def __init__(self):
            self.calls = []

        def synthesize_raw(self, text, voice, speed=1.0):
            self.calls.append((text, voice, speed))
            sample = {"Alpha.": 100, "Beta?": 200, "Gamma!": 300}[text]
            return _wav([sample])

    local = FakeLocal()
    monkeypatch.setattr(service, "_get_kokoro", lambda: local)

    audio = service.synthesize("Alpha. Beta? Gamma!", use_cache=False)

    assert local.calls == [
        ("Alpha.", "af_heart", 1.5),
        ("Beta?", "af_heart", 1.5),
        ("Gamma!", "af_heart", 1.5),
    ]
    assert _wav_samples(audio) == [100, 200, 300]


def test_tts_synthesis_latency_ring_keeps_last_20_and_averages(monkeypatch, tmp_path):
    service = TTSService(cache_dir=str(tmp_path))
    clock = FakeClock()
    monkeypatch.setattr(tts_module, "time", clock, raising=False)
    monkeypatch.setattr(
        service,
        "_load_settings",
        lambda: _settings(provider="endpoint:voice", model="tts-1", voice="alloy", speed="1"),
    )
    latencies_ms = iter(range(1, 22))

    def fake_api(_text, _endpoint_id, _model, _voice, _speed=1.0):
        latency_ms = next(latencies_ms)
        clock.advance(latency_ms / 1000)
        return b"ID3" + bytes([latency_ms])

    monkeypatch.setattr(service, "_synthesize_api", fake_api)

    for _ in range(21):
        assert service.synthesize("ack", use_cache=False).startswith(b"ID3")

    stats = service.get_stats()
    assert stats["runs"] == 20
    assert stats["last_latency_ms"] == pytest.approx(21.0)
    assert stats["avg_latency_ms"] == pytest.approx(11.5)
    assert stats["model_load_ms"] is None
    assert [run["ms"] for run in service._latency_runs] == pytest.approx(list(range(2, 22)))
    assert {run["provider"] for run in service._latency_runs} == {"endpoint:voice"}
    assert {run["model"] for run in service._latency_runs} == {"tts-1"}


def test_tts_stats_route_includes_latency_fields(monkeypatch, tmp_path):
    fastapi = pytest.importorskip("fastapi")
    pytest.importorskip("fastapi.testclient")

    from fastapi.testclient import TestClient
    from routes.tts_routes import setup_tts_routes

    service = TTSService(cache_dir=str(tmp_path))
    monkeypatch.setattr(service, "_load_settings", lambda: _settings())

    class FakeLocal:
        available = True
        label = "Kokoro ONNX CPU"
        model_load_ms = 12.3

    monkeypatch.setattr(service, "_get_kokoro", lambda: FakeLocal())

    app = fastapi.FastAPI()

    @app.middleware("http")
    async def _browser_session(request, call_next):
        request.state.current_user = "alice"
        request.state.api_token = False
        return await call_next(request)

    app.include_router(setup_tts_routes(service))

    body = TestClient(app).get("/api/tts/stats").json()

    assert body["available"] is True
    assert body["provider"] == "local"
    assert body["model"] == "Kokoro ONNX CPU"
    assert body["last_latency_ms"] is None
    assert body["avg_latency_ms"] is None
    assert body["runs"] == 0
    assert body["model_load_ms"] == pytest.approx(12.3)


def test_onnx_pipeline_missing_model_files_is_unavailable_without_importing_engine(tmp_path, caplog):
    assert hasattr(tts_module, "_KokoroOnnxPipeline")

    caplog.set_level("WARNING")
    pipeline = tts_module._KokoroOnnxPipeline(
        model_path=tmp_path / "missing.onnx",
        voices_path=tmp_path / "missing.bin",
    )

    assert pipeline.available is False
    assert pipeline.synthesize_raw("hello") is None
    assert "Kokoro ONNX TTS model files missing" in caplog.text
    assert "no download attempted" in caplog.text


def test_onnx_pipeline_uses_system_espeak_data_path_and_records_model_load(monkeypatch, tmp_path):
    assert hasattr(tts_module, "_KokoroOnnxPipeline")

    model_path = tmp_path / "kokoro-v1.0.onnx"
    voices_path = tmp_path / "voices-v1.0.bin"
    model_path.write_bytes(b"model")
    voices_path.write_bytes(b"voices")
    clock = FakeClock()
    seen = {}

    class FakeEspeakConfig:
        def __init__(self, lib_path=None, data_path=None):
            self.lib_path = lib_path
            self.data_path = data_path

    class FakeKokoro:
        def __init__(self, model_path_arg, voices_path_arg, espeak_config=None):
            seen["model_path"] = model_path_arg
            seen["voices_path"] = voices_path_arg
            seen["espeak_config"] = espeak_config
            clock.advance(1.2)

    monkeypatch.setattr(tts_module, "time", clock, raising=False)
    monkeypatch.setitem(sys.modules, "kokoro_onnx", types.SimpleNamespace(Kokoro=FakeKokoro))
    monkeypatch.setitem(sys.modules, "kokoro_onnx.config", types.SimpleNamespace(EspeakConfig=FakeEspeakConfig))
    monkeypatch.setitem(sys.modules, "espeakng_loader", types.SimpleNamespace(get_library_path=lambda: "/wheel/libespeak-ng.so"))

    pipeline = tts_module._KokoroOnnxPipeline(model_path=model_path, voices_path=voices_path)

    assert pipeline.available is True
    assert pipeline.model_load_ms == pytest.approx(1200.0)
    assert seen["model_path"] == str(model_path)
    assert seen["voices_path"] == str(voices_path)
    assert seen["espeak_config"].lib_path == "/wheel/libespeak-ng.so"
    assert seen["espeak_config"].data_path == "/usr/lib/x86_64-linux-gnu/espeak-ng-data"
