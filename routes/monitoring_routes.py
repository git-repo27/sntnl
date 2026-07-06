"""Monitoring API routes."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from services.monitoring.collector import Collector
from src.auth_helpers import require_user, require_user_or_scope


_collector = Collector()


def _event(payload):
    return f"event: sample\ndata: {json.dumps(payload)}\n\n"


def _heartbeat(payload):
    return f"event: heartbeat\ndata: {json.dumps(payload)}\n\n"


def setup_monitoring_routes():
    router = APIRouter(tags=["monitoring"])

    @router.get("/api/monitoring/snapshot")
    async def monitoring_snapshot(request: Request) -> dict:
        require_user_or_scope(request, "sntnl:read")
        snapshot = await _collector.snapshot()
        return {
            "available": snapshot["available"],
            "sample": snapshot["sample"],
            "history": snapshot["history"],
        }

    @router.get("/api/monitoring/stream")
    async def monitoring_stream(request: Request):
        require_user(request)

        if not _collector.available:
            async def _heartbeat_stream():
                payload = {"available": False}
                while True:
                    if await request.is_disconnected():
                        return
                    yield _heartbeat(payload)
                    await asyncio.sleep(_collector.sample_interval)

            return StreamingResponse(
                _heartbeat_stream(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        await _collector.refresh_if_stale()
        last_id = await _collector.subscribe()

        async def _stream():
            nonlocal last_id
            try:
                latest = await _collector.snapshot()
                if latest["sample_id"]:
                    last_id = latest["sample_id"]
                    yield _event({
                        "sample_id": last_id,
                        "sample": latest["sample"],
                    })

                while True:
                    if await request.is_disconnected():
                        return

                    next_id = await _collector.wait_for_new_sample(
                        last_id,
                        timeout=_collector.sample_interval * 2,
                    )
                    if next_id is None:
                        yield _heartbeat({"available": True})
                        continue

                    latest = await _collector.snapshot()
                    last_id = next_id
                    yield _event({
                        "sample_id": latest["sample_id"],
                        "sample": latest["sample"],
                    })
            finally:
                await _collector.unsubscribe()

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return router
