import asyncio
import json
import queue
import threading

import pytest
import websockets
from starlette.websockets import WebSocketDisconnect

from routes.auth_routes import SESSION_COOKIE
from routes.stt_routes import setup_stt_routes
from services.stt.stt_service import STTService


class FakeAuthManager:
    def validate_token(self, token):
        return token == "session-token"

    def get_username_for_token(self, token):
        return "alice" if token == "session-token" else None


class FakeSttService:
    available = True
    last_engine = "4070"

    def __init__(self, *, remote_ready=True, remote_url="http://127.0.0.1:17010", token="remote-token"):
        self.remote_ready = remote_ready
        self.remote_url = remote_url
        self.token = token

    def _remote_ready(self):
        return self.remote_ready

    def _remote_url(self):
        return self.remote_url

    def _read_remote_token(self):
        return self.token

    def get_stats(self):
        return {"available": True}


class FakeRemoteServer:
    def __init__(self):
        self.auth_messages = []
        self.binary_messages = []
        self._ready = queue.Queue()
        self._thread = None
        self._loop = None
        self._stop_future = None

    def __enter__(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        item = self._ready.get(timeout=5)
        if isinstance(item, BaseException):
            raise item
        self.port = item
        return self

    def __exit__(self, _exc_type, _exc, _tb):
        if self._loop and self._stop_future:
            self._loop.call_soon_threadsafe(self._stop_future.set_result, None)
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self):
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        self._stop_future = loop.create_future()
        try:
            loop.run_until_complete(self._serve())
        except BaseException as exc:
            self._ready.put(exc)
        finally:
            loop.close()

    async def _serve(self):
        async with websockets.serve(self._handle, "127.0.0.1", 0) as server:
            sock = server.sockets[0]
            self._ready.put(sock.getsockname()[1])
            await self._stop_future

    async def _handle(self, websocket):
        self.auth_messages.append(await websocket.recv())
        first = await websocket.recv()
        self.binary_messages.append(first)
        await websocket.send(json.dumps({"type": "partial", "text": "hello"}))

        async for message in websocket:
            if isinstance(message, bytes):
                self.binary_messages.append(message)
                continue
            if json.loads(message).get("type") == "end":
                await websocket.send(json.dumps({"type": "final", "text": "hello world", "inference_ms": 12.3}))
                await websocket.close()
                return


def _client_for(service):
    fastapi = pytest.importorskip("fastapi")
    pytest.importorskip("fastapi.testclient")

    from fastapi.testclient import TestClient

    app = fastapi.FastAPI()
    app.state.auth_manager = FakeAuthManager()
    app.include_router(setup_stt_routes(service))
    return TestClient(app, cookies={SESSION_COOKIE: "session-token"})


def test_stream_proxy_rejects_unauthenticated_client():
    fastapi = pytest.importorskip("fastapi")
    pytest.importorskip("fastapi.testclient")

    from fastapi.testclient import TestClient

    app = fastapi.FastAPI()
    app.state.auth_manager = FakeAuthManager()
    app.include_router(setup_stt_routes(FakeSttService()))
    client = TestClient(app)

    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/api/stt/stream"):
            pass

    assert exc.value.code == 1008


def test_stream_proxy_closes_with_try_again_later_when_remote_down():
    client = _client_for(FakeSttService(remote_ready=False))

    with client.websocket_connect("/api/stt/stream") as ws:
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()

    assert exc.value.code == 1013


def test_stream_proxy_passes_binary_frames_end_and_remote_text_frames():
    with FakeRemoteServer() as remote:
        service = FakeSttService(remote_url=f"http://127.0.0.1:{remote.port}")
        client = _client_for(service)

        with client.websocket_connect("/api/stt/stream") as ws:
            ws.send_bytes(b"chunk-a")
            ws.send_bytes(b"chunk-b")
            ws.send_text('{"type":"end"}')

            assert json.loads(ws.receive_text()) == {"type": "partial", "text": "hello"}
            assert json.loads(ws.receive_text()) == {
                "type": "final",
                "text": "hello world",
                "inference_ms": 12.3,
            }

    assert json.loads(remote.auth_messages[0]) == {"type": "auth", "token": "remote-token"}
    assert remote.binary_messages == [b"chunk-a", b"chunk-b"]


def _settings(provider="local", remote_enabled=True):
    return {
        "stt_enabled": True,
        "stt_provider": provider,
        "stt_model": "base",
        "stt_language": "",
        "stt_remote_enabled": remote_enabled,
    }


def test_stats_streaming_true_only_for_ready_local_remote(monkeypatch):
    service = STTService()
    monkeypatch.setattr(service, "_load_settings", lambda: _settings())
    monkeypatch.setattr(service, "_get_whisper", lambda: object())
    monkeypatch.setattr(service, "_read_remote_token", lambda: "remote-token")
    monkeypatch.setattr(service, "_remote_ready", lambda: True)

    assert service.get_stats()["streaming"] is True


@pytest.mark.parametrize(
    "settings",
    [
        _settings(remote_enabled=False),
        _settings(provider="browser"),
        _settings(provider="endpoint:voice"),
    ],
)
def test_stats_streaming_false_without_local_remote(monkeypatch, settings):
    service = STTService()
    monkeypatch.setattr(service, "_load_settings", lambda: settings)
    monkeypatch.setattr(service, "_get_whisper", lambda: object())
    monkeypatch.setattr(service, "_read_remote_token", lambda: "remote-token")
    monkeypatch.setattr(
        service,
        "_remote_ready",
        lambda: (_ for _ in ()).throw(AssertionError("_remote_ready should not be called")),
    )

    assert service.get_stats()["streaming"] is False
