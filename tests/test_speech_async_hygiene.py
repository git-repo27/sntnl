"""Async speech routes offload and bound their synchronous service calls."""

import asyncio
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from routes.stt_routes import setup_stt_routes
from routes.tts_routes import setup_tts_routes


class _ThreadRecordingTTS:
    def __init__(self):
        self.threads = {}

    def _record(self, name):
        self.threads.setdefault(name, []).append(threading.get_ident())

    @property
    def browser_mode(self):
        self._record("browser_mode")
        return False

    @property
    def server_available(self):
        self._record("server_available")
        return True

    def get_stats(self):
        self._record("get_stats")
        return {"available": True}

    def synthesize(self, _text):
        self._record("synthesize")
        return b"ID3audio"

    def synthesize_to_base64(self, _text):
        self._record("synthesize_to_base64")
        return "SUQzYXVkaW8="

    def clear_cache(self):
        self._record("clear_cache")


class _ThreadRecordingSTT:
    last_engine = "fake"

    def __init__(self):
        self.threads = {}

    def _record(self, name):
        self.threads.setdefault(name, []).append(threading.get_ident())

    @property
    def browser_mode(self):
        self._record("browser_mode")
        return False

    @property
    def server_available(self):
        self._record("server_available")
        return True

    def get_stats(self):
        self._record("get_stats")
        return {"available": True}

    def transcribe(self, _audio):
        self._record("transcribe")
        return "hello"


class _ThreadRecordingVAD:
    def __init__(self):
        self.threads = {}

    def _record(self, name):
        self.threads.setdefault(name, []).append(threading.get_ident())

    @property
    def available(self):
        self._record("available")
        return True

    def probe_audio(self, _audio):
        self._record("probe_audio")
        return SimpleNamespace(speech=True, prob=0.75)


def _speech_app(tts, stt, vad):
    app = FastAPI()

    @app.middleware("http")
    async def _session(request, call_next):
        request.state.current_user = "alice"
        request.state.api_token = False
        return await call_next(request)

    app.state.auth_manager = SimpleNamespace(
        is_configured=True,
        is_admin=lambda user: user == "alice",
    )
    app.include_router(setup_tts_routes(tts))
    app.include_router(setup_stt_routes(stt, vad_probe=vad))
    return app


@pytest.mark.asyncio
async def test_all_sync_speech_service_calls_run_off_loop():
    loop_thread = threading.get_ident()
    tts = _ThreadRecordingTTS()
    stt = _ThreadRecordingSTT()
    vad = _ThreadRecordingVAD()
    transport = httpx.ASGITransport(app=_speech_app(tts, stt, vad))

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        responses = [
            await client.get("/api/tts/stats"),
            await client.post("/api/tts/synthesize", json={"text": "hi"}),
            await client.post(
                "/api/tts/synthesize",
                json={"text": "hi", "format": "base64"},
            ),
            await client.post("/api/tts/clear-cache"),
            await client.get("/api/stt/stats"),
            await client.post(
                "/api/stt/transcribe",
                files={"file": ("voice.wav", b"audio", "audio/wav")},
            ),
            await client.post(
                "/api/stt/vad-probe",
                files={"file": ("voice.wav", b"audio", "audio/wav")},
            ),
        ]

    assert [response.status_code for response in responses] == [200] * len(responses)
    expected_tts = {
        "browser_mode",
        "server_available",
        "get_stats",
        "synthesize",
        "synthesize_to_base64",
        "clear_cache",
    }
    expected_stt = {"browser_mode", "server_available", "get_stats", "transcribe"}
    assert expected_tts <= set(tts.threads)
    assert expected_stt <= set(stt.threads)
    assert {"available", "probe_audio"} <= set(vad.threads)
    assert all(
        thread_id != loop_thread
        for calls in (tts.threads, stt.threads, vad.threads)
        for thread_ids in calls.values()
        for thread_id in thread_ids
    )


@pytest.mark.asyncio
async def test_concurrent_tts_requests_serialize_model_service_calls():
    class _RaceDetectingTTS(_ThreadRecordingTTS):
        def __init__(self):
            super().__init__()
            self.guard = threading.Lock()
            self.active = 0
            self.max_active = 0

        def _record(self, name):
            with self.guard:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
            try:
                time.sleep(0.01)
                super()._record(name)
            finally:
                with self.guard:
                    self.active -= 1

    tts = _RaceDetectingTTS()
    transport = httpx.ASGITransport(
        app=_speech_app(tts, _ThreadRecordingSTT(), _ThreadRecordingVAD())
    )
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        responses = await asyncio.gather(
            client.post("/api/tts/synthesize", json={"text": "one"}),
            client.post("/api/tts/synthesize", json={"text": "two"}),
        )

    assert [response.status_code for response in responses] == [200, 200]
    assert tts.max_active == 1


@pytest.mark.asyncio
async def test_concurrent_stt_responses_capture_their_own_engine_atomically():
    loop_thread = threading.get_ident()

    class _EngineSwitchingSTT:
        def __init__(self):
            self._last_engine = "unset"
            self.engine_read_threads = []

        @property
        def browser_mode(self):
            return False

        @property
        def server_available(self):
            return True

        @property
        def last_engine(self):
            thread_id = threading.get_ident()
            self.engine_read_threads.append(thread_id)
            if thread_id == loop_thread:
                return "raced-after-lock-release"
            return self._last_engine

        def transcribe(self, audio):
            marker = audio.decode()
            self._last_engine = f"engine-{marker}"
            time.sleep(0.01)
            return f"text-{marker}"

        def get_stats(self):
            return {"available": True}

    service = _EngineSwitchingSTT()
    transport = httpx.ASGITransport(
        app=_speech_app(_ThreadRecordingTTS(), service, _ThreadRecordingVAD())
    )
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        first, second = await asyncio.gather(
            client.post(
                "/api/stt/transcribe",
                files={"file": ("first.wav", b"first", "audio/wav")},
            ),
            client.post(
                "/api/stt/transcribe",
                files={"file": ("second.wav", b"second", "audio/wav")},
            ),
        )

    assert first.json() == {"text": "text-first", "engine": "engine-first"}
    assert second.json() == {"text": "text-second", "engine": "engine-second"}
    assert len(service.engine_read_threads) == 2
    assert all(thread_id != loop_thread for thread_id in service.engine_read_threads)


@pytest.mark.asyncio
async def test_timed_out_worker_keeps_lock_without_leaving_stale_waiters():
    from routes.tts_routes import _call_sync

    lock = asyncio.Lock()
    started = threading.Event()
    released = threading.Event()
    finished = threading.Event()
    stale_call_ran = threading.Event()

    def _slow_started_call():
        started.set()
        released.wait(timeout=0.5)
        finished.set()

    try:
        with pytest.raises(asyncio.TimeoutError):
            await _call_sync(_slow_started_call, timeout=0.01, lock=lock)
        assert started.is_set()
        assert lock.locked(), "timed-out thread released the model lock too early"

        with pytest.raises(asyncio.TimeoutError):
            await _call_sync(stale_call_ran.set, timeout=0.01, lock=lock)
        assert not stale_call_ran.is_set()
    finally:
        released.set()

    deadline = asyncio.get_running_loop().time() + 0.5
    while lock.locked() and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.001)

    assert finished.is_set()
    assert not lock.locked()
    assert not stale_call_ran.is_set(), "timed-out queued call ran later"


@pytest.mark.asyncio
@pytest.mark.parametrize("service_kind", ["stt", "tts"])
async def test_speech_inference_has_an_explicit_route_timeout(monkeypatch, service_kind):
    import routes.stt_routes as stt_routes
    import routes.tts_routes as tts_routes

    finished = threading.Event()

    class _SlowTTS(_ThreadRecordingTTS):
        def synthesize(self, _text):
            time.sleep(0.1)
            finished.set()
            return b"ID3late"

    class _SlowSTT(_ThreadRecordingSTT):
        def transcribe(self, _audio):
            time.sleep(0.1)
            finished.set()
            return "late"

    tts = _SlowTTS() if service_kind == "tts" else _ThreadRecordingTTS()
    stt = _SlowSTT() if service_kind == "stt" else _ThreadRecordingSTT()
    monkeypatch.setattr(tts_routes, "TTS_SERVICE_CALL_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(stt_routes, "STT_SERVICE_CALL_TIMEOUT_SECONDS", 0.02)

    transport = httpx.ASGITransport(app=_speech_app(tts, stt, _ThreadRecordingVAD()))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        if service_kind == "tts":
            response = await client.post(
                "/api/tts/synthesize",
                json={"text": "slow"},
            )
        else:
            response = await client.post(
                "/api/stt/transcribe",
                files={"file": ("voice.wav", b"audio", "audio/wav")},
            )

    assert response.status_code == 504
    assert "timed out" in str(response.json()).lower()

    deadline = asyncio.get_running_loop().time() + 0.5
    while not finished.is_set() and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.001)
    assert finished.is_set()
