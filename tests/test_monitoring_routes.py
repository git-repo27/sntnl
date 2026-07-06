"""Monitoring route tests."""

import asyncio
import json
from types import SimpleNamespace
import pytest

from fastapi import HTTPException

import routes.monitoring_routes as monitoring_routes


def _route_endpoint(path: str):
    router = monitoring_routes.setup_monitoring_routes()
    for route in router.routes:
        if getattr(route, "path", "") == path and "GET" in getattr(route, "methods", set()):
            return route.endpoint
    raise AssertionError(f"{path} GET endpoint missing")


def _fake_request(
    *,
    user: str | None = "alice",
    configured: bool = False,
    client_host: str = "127.0.0.1",
    disconnects=None,
):
    calls = {"count": 0}

    async def _is_disconnected():
        calls["count"] += 1
        if disconnects is None:
            return False
        if isinstance(disconnects, bool):
            return disconnects
        if calls["count"] <= len(disconnects):
            return bool(disconnects[calls["count"] - 1])
        return bool(disconnects[-1])

    state = SimpleNamespace(current_user=user)
    app_state = SimpleNamespace(auth_manager=SimpleNamespace(is_configured=configured))
    return SimpleNamespace(
        state=state,
        client=SimpleNamespace(host=client_host),
        app=SimpleNamespace(state=app_state),
        is_disconnected=_is_disconnected,
    )


def test_snapshot_route_returns_expected_shape(monkeypatch):
    async def _snapshot():
        return {
            "available": True,
            "sample_id": 7,
            "sample": {"cpu": {"percent": 12.5}},
            "history": {"cpu_percent": [[1.0, 12.5]]},
        }

    class _Collector:
        available = True

        async def snapshot(self):
            return await _snapshot()

    monkeypatch.setattr(monitoring_routes, "_collector", _Collector())
    request = _fake_request()
    target = _route_endpoint("/api/monitoring/snapshot")

    out = asyncio.run(target(request=request))

    assert out["available"] is True
    assert out["sample"]["cpu"]["percent"] == 12.5
    assert out["history"] == {"cpu_percent": [[1.0, 12.5]]}


def test_snapshot_still_works_when_sampler_unavailable(monkeypatch):
    class _Collector:
        available = False

        async def snapshot(self):
            return {
                "available": False,
                "sample_id": 0,
                "sample": {"timestamp": 0.0},
                "history": {},
            }

    monkeypatch.setattr(monitoring_routes, "_collector", _Collector())
    request = _fake_request()
    target = _route_endpoint("/api/monitoring/snapshot")

    out = asyncio.run(target(request=request))
    assert out["available"] is False
    assert out["history"] == {}


def test_stream_endpoint_works_when_sampler_unavailable(monkeypatch):
    class _Collector:
        available = False
        sample_interval = 0.001

    monkeypatch.setattr(monitoring_routes, "_collector", _Collector())
    request = _fake_request(disconnects=[False, True])
    target = _route_endpoint("/api/monitoring/stream")
    response = asyncio.run(target(request=request))
    response_iterator = response.body_iterator

    async def _first_event():
        return await anext(response_iterator)

    first = asyncio.run(_first_event())
    event_name, payload = _parse_sse(first)
    asyncio.run(response_iterator.aclose())

    assert response.media_type == "text/event-stream"
    assert event_name == "heartbeat"
    assert payload["available"] is False


def _parse_sse(chunk: bytes | str):
    text = chunk.decode() if isinstance(chunk, bytes) else chunk
    lines = text.strip().splitlines()
    assert len(lines) >= 2
    return lines[0].removeprefix("event: "), json.loads(lines[1].removeprefix("data: "))


def test_stream_endpoint_emits_sample_event_first(monkeypatch):
    seen = {"subscribe": 0, "unsubscribe": 0}

    class _Collector:
        available = True
        sample_interval = 0.001

        async def refresh_if_stale(self):
            return None

        async def subscribe(self):
            seen["subscribe"] += 1
            return 0

        async def unsubscribe(self):
            seen["unsubscribe"] += 1

        async def snapshot(self):
            return {
                "available": True,
                "sample_id": 3,
                "sample": {"cpu": {"percent": 15.0}, "timestamp": 1.0},
                "history": {},
            }

        async def wait_for_new_sample(self, *args, **kwargs):
            return None

    monkeypatch.setattr(monitoring_routes, "_collector", _Collector())
    request = _fake_request(disconnects=[False, True])
    target = _route_endpoint("/api/monitoring/stream")
    response = asyncio.run(target(request=request))
    response_iterator = response.body_iterator

    async def _first_event():
        return await anext(response_iterator)

    first = asyncio.run(_first_event())
    event_name, payload = _parse_sse(first)

    assert response.media_type == "text/event-stream"
    assert event_name == "sample"
    assert payload["sample"]["cpu"]["percent"] == 15.0
    asyncio.run(response_iterator.aclose())
    assert seen["subscribe"] == 1
    assert seen["unsubscribe"] >= 1


def test_stream_endpoint_rejects_unauthenticated():
    request = _fake_request(user=None, configured=True, client_host="203.0.113.7")
    target = _route_endpoint("/api/monitoring/stream")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(request=request))
    assert exc.value.status_code == 401


def test_snapshot_endpoint_rejects_unauthenticated():
    request = _fake_request(user=None, configured=True, client_host="203.0.113.7")
    target = _route_endpoint("/api/monitoring/snapshot")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(request=request))
    assert exc.value.status_code == 401
