"""Bearer-token verification must not monopolize the application event loop."""

import asyncio
import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import FastAPI


@pytest.mark.asyncio
async def test_slow_bearer_check_does_not_block_exempt_request(monkeypatch):
    """Exercise the real AuthMiddleware with two requests on the same loop."""

    # The shared test harness installs a lightweight compatibility module;
    # app assembly's webhook manager needs this one model re-export.
    if "src.database" in sys.modules and not hasattr(
        sys.modules["src.database"], "Webhook"
    ):
        monkeypatch.setattr(
            sys.modules["src.database"],
            "Webhook",
            MagicMock(),
            raising=False,
        )
    import app as app_module

    assert app_module.AUTH_ENABLED is True

    auth_manager = SimpleNamespace(is_configured=True, users={})
    monkeypatch.setattr(app_module, "auth_manager", auth_manager)
    monkeypatch.setattr(app_module.app.state, "_token_cache_dirty", False)

    raw_token = "ody_" + ("a" * 43)
    prefix = raw_token[:8]
    monkeypatch.setitem(
        app_module._token_cache,
        prefix,
        [("token-id", "$2b$fake", "alice", ["chat"])],
    )

    started = threading.Event()
    released = threading.Event()
    finished = threading.Event()

    def slow_checkpw(_raw: bytes, _hashed: bytes) -> bool:
        started.set()
        released.wait(timeout=1.0)
        finished.set()
        return False

    monkeypatch.setattr(app_module._bcrypt, "checkpw", slow_checkpw)

    test_app = FastAPI()
    test_app.state.auth_manager = auth_manager

    @test_app.get("/api/health")
    async def _health():
        return {"status": "ok"}

    @test_app.get("/protected")
    async def _protected():
        return {"ok": True}

    test_app.add_middleware(app_module.AuthMiddleware)

    transport = httpx.ASGITransport(app=test_app)
    token_task = None
    try:
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            token_task = asyncio.create_task(
                client.get(
                    "/protected",
                    headers={"Authorization": f"Bearer {raw_token}"},
                )
            )

            deadline = asyncio.get_running_loop().time() + 0.5
            while not started.is_set() and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.001)

            assert started.is_set(), "bearer verification never started"
            assert not finished.is_set(), "slow bcrypt ran inline and blocked the loop"

            health = await asyncio.wait_for(client.get("/api/health"), timeout=0.25)
            assert health.status_code == 200
            assert health.json() == {"status": "ok"}
            assert not finished.is_set(), "health completed only after bcrypt finished"

            released.set()
            token_response = await asyncio.wait_for(token_task, timeout=1.0)
            assert token_response.status_code == 401
    finally:
        released.set()
        if token_task is not None and not token_task.done():
            await asyncio.gather(token_task, return_exceptions=True)
