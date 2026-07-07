import importlib.util
import re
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

    assert final["type"] == "final"
    assert final["text"] == "hello sentinel"
    assert "inference_ms" in final
    assert stub.calls[-1] == (b"a" * 10000) + (b"b" * 5000)


def test_server_source_pins_loopback_port_and_no_transcript_logging():
    source = SERVER_PATH.read_text(encoding="utf-8")

    assert 'host="127.0.0.1"' in source
    assert "port=17010" in source
    assert "secrets.compare_digest" in source
    assert not re.search(
        r"logger\.(debug|info|warning|error|exception|critical)\([^)]*\b(text|transcript)\b",
        source,
        flags=re.IGNORECASE | re.DOTALL,
    )
