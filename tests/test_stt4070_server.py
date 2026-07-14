import asyncio
import importlib.util
import re
import threading
import time
import uuid
from pathlib import Path

import pytest
from starlette.websockets import WebSocketDisconnect


ROOT = Path(__file__).resolve().parents[1]
SERVER_PATH = ROOT / "deploy" / "stt-4070" / "server.py"


class StubTranscriber:
    model_size = "stub-small"
    device = "stub-device"
    loaded = True

    def __init__(self):
        self.seen_audio = None

    def transcribe(self, audio: bytes):
        self.seen_audio = audio
        return {
            "text": "hello sentinel",
            "language": "en",
            "duration_s": 4.0,
            "inference_ms": 123.4,
        }


class RecordingTranscriber(StubTranscriber):
    def __init__(self):
        super().__init__()
        self.calls = []

    def transcribe(self, audio: bytes):
        self.calls.append(audio)
        return super().transcribe(audio)


class SlowRecordingTranscriber(StubTranscriber):
    def __init__(self, delay_s=0.3):
        super().__init__()
        self.delay_s = delay_s
        self.calls = []
        self._calls_changed = threading.Condition()

    def transcribe(self, audio: bytes):
        with self._calls_changed:
            self.calls.append(audio)
            self._calls_changed.notify_all()
        time.sleep(self.delay_s)
        return {
            "text": f"heard-{len(audio)}",
            "language": "en",
            "duration_s": 4.0,
            "inference_ms": self.delay_s * 1000,
        }

    def wait_for_call_count(self, count: int, timeout_s=1.0):
        with self._calls_changed:
            return self._calls_changed.wait_for(
                lambda: len(self.calls) >= count,
                timeout=timeout_s,
            )


class ConcurrentRecordingTranscriber(StubTranscriber):
    def __init__(self, delay_s=0.05):
        super().__init__()
        self.delay_s = delay_s
        self.calls = []
        self.active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    def transcribe(self, audio: bytes):
        with self._lock:
            self.calls.append(audio)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            time.sleep(self.delay_s)
            return {
                "text": audio.decode(),
                "language": "en",
                "duration_s": 1.0,
                "inference_ms": self.delay_s * 1000,
            }
        finally:
            with self._lock:
                self.active -= 1


def _load_server(monkeypatch, token_path: Path, token: str = "test-token"):
    token_path.write_text(token, encoding="utf-8")
    monkeypatch.setenv("SNTNL_STT_TOKEN_PATH", str(token_path))
    spec = importlib.util.spec_from_file_location(
        f"stt4070_server_under_test_{uuid.uuid4().hex}",
        SERVER_PATH,
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _client_for(server_module, transcriber=None):
    fastapi = pytest.importorskip("fastapi")
    pytest.importorskip("fastapi.testclient")

    from fastapi.testclient import TestClient

    assert isinstance(server_module.create_app(), fastapi.FastAPI)
    return TestClient(server_module.create_app(transcriber=transcriber))


@pytest.mark.parametrize("path,method", [("/health", "get"), ("/transcribe", "post")])
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong-token"}])
def test_routes_reject_missing_or_wrong_bearer_token(monkeypatch, tmp_path, path, method, headers):
    server = _load_server(monkeypatch, tmp_path / "token")
    client = _client_for(server, StubTranscriber())

    if method == "get":
        response = client.get(path, headers=headers)
    else:
        response = client.post(path, headers=headers, content=b"audio")

    assert response.status_code == 401


def test_health_returns_model_device_and_loaded_with_valid_token(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token", token="secret")
    client = _client_for(server, StubTranscriber())

    response = client.get("/health", headers={"Authorization": "Bearer secret"})

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "model": "stub-small",
        "device": "stub-device",
        "loaded": True,
    }


def test_transcribe_rejects_empty_body(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token", token="secret")
    client = _client_for(server, StubTranscriber())

    response = client.post("/transcribe", headers={"Authorization": "Bearer secret"}, content=b"")

    assert response.status_code == 400


def test_transcribe_returns_stub_transcription_shape(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token", token="secret")
    stub = StubTranscriber()
    client = _client_for(server, stub)

    response = client.post("/transcribe", headers={"Authorization": "Bearer secret"}, content=b"webm-bytes")

    assert response.status_code == 200
    assert response.json() == {
        "text": "hello sentinel",
        "language": "en",
        "duration_s": 4.0,
        "inference_ms": 123.4,
    }
    assert stub.seen_audio == b"webm-bytes"


@pytest.mark.parametrize(
    "first_message",
    [
        ("bytes", b"audio-without-auth"),
        ("text", '{"type":"auth","token":"wrong-token"}'),
    ],
)
def test_stream_rejects_missing_or_wrong_auth_message(monkeypatch, tmp_path, first_message):
    server = _load_server(monkeypatch, tmp_path / "token", token="secret")
    client = _client_for(server, RecordingTranscriber())

    with client.websocket_connect("/stream") as ws:
        kind, payload = first_message
        if kind == "bytes":
            ws.send_bytes(payload)
        else:
            ws.send_text(payload)

        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()

    assert exc.value.code == 1008


def test_stream_sends_partial_after_threshold_and_final_on_end(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token", token="secret")
    stub = RecordingTranscriber()
    client = _client_for(server, stub)

    with client.websocket_connect("/stream") as ws:
        ws.send_text('{"type":"auth","token":"secret"}')
        ws.send_bytes(b"a" * 10000)
        ws.send_bytes(b"b" * 5000)

        partial = ws.receive_json()
        assert partial == {"type": "partial", "text": "hello sentinel"}
        assert stub.calls[-1] == (b"a" * 10000) + (b"b" * 5000)

        ws.send_text('{"type":"end"}')
        final = ws.receive_json()
        while final["type"] == "partial":
            # A partial that completed before the server received ``end`` is
            # valid; the final still has priority over any queued partial job.
            final = ws.receive_json()

    assert final["type"] == "final"
    assert final["text"] == "hello sentinel"
    assert "inference_ms" in final
    assert stub.calls[-1] == (b"a" * 10000) + (b"b" * 5000)


def test_stream_coalesces_slow_partials_and_prioritizes_final(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token", token="secret")
    server.STREAM_PARTIAL_BYTES = 100
    stub = SlowRecordingTranscriber(delay_s=0.3)
    client = _client_for(server, stub)

    with client.websocket_connect("/stream") as ws:
        ws.send_text('{"type":"auth","token":"secret"}')

        # Hold the first pass in flight, then cross eight more thresholds. The
        # worker must collapse all of those triggers into one latest snapshot.
        ws.send_bytes(b"a" * 100)
        assert stub.wait_for_call_count(1)
        for _ in range(8):
            ws.send_bytes(b"b" * 100)

        assert ws.receive_json() == {"type": "partial", "text": "heard-100"}
        assert stub.wait_for_call_count(2)
        assert len(stub.calls[1]) == 900

        # Cross another eight thresholds during that coalesced pass, then end.
        # The queued partial is stale and must not run ahead of the final pass.
        for _ in range(8):
            ws.send_bytes(b"c" * 100)
        end_sent = time.monotonic()
        ws.send_text('{"type":"end"}')

        final = ws.receive_json()
        while final["type"] == "partial":
            final = ws.receive_json()
        final_elapsed_s = time.monotonic() - end_sent

    assert final == {
        "type": "final",
        "text": "heard-1700",
        "inference_ms": 300.0,
    }
    assert final_elapsed_s < 1.2
    assert [len(audio) for audio in stub.calls] == [100, 900, 1700]


def test_app_inference_coordinator_serializes_model_and_prioritizes_final(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token", token="secret")
    stub = ConcurrentRecordingTranscriber()
    app = server.create_app(transcriber=stub)

    async def exercise_coordinator():
        coordinator = app.state.inference
        running = coordinator.submit(
            b"running-partial",
            priority=server.INFERENCE_PRIORITY_PARTIAL,
        )
        while not stub.calls:
            # This heartbeat progresses while the synchronous fake is off-loop.
            await asyncio.sleep(0.001)

        queued_partial = coordinator.submit(
            b"queued-partial",
            priority=server.INFERENCE_PRIORITY_PARTIAL,
        )
        stale_partial = coordinator.submit(
            b"stale-partial",
            priority=server.INFERENCE_PRIORITY_PARTIAL,
        )
        stale_partial.cancel()
        request = coordinator.submit(
            b"buffered-request",
            priority=server.INFERENCE_PRIORITY_REQUEST,
        )
        final = coordinator.submit(
            b"final",
            priority=server.INFERENCE_PRIORITY_FINAL,
        )
        return await asyncio.gather(running, queued_partial, request, final)

    results = asyncio.run(exercise_coordinator())

    assert [result["text"] for result in results] == [
        "running-partial",
        "queued-partial",
        "buffered-request",
        "final",
    ]
    assert stub.calls == [
        b"running-partial",
        b"final",
        b"buffered-request",
        b"queued-partial",
    ]
    assert b"stale-partial" not in stub.calls
    assert stub.max_active == 1


def test_server_source_pins_loopback_port_and_no_transcript_logging():
    source = SERVER_PATH.read_text(encoding="utf-8")

    assert 'host="127.0.0.1"' in source
    assert "port=17011" in source
    assert "secrets.compare_digest" in source
    assert not re.search(
        r"logger\.(debug|info|warning|error|exception|critical)\([^)]*\b(text|transcript)\b",
        source,
        flags=re.IGNORECASE | re.DOTALL,
    )
