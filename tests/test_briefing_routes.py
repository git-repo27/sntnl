from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request


def _request(path="/api/briefing/run", method="GET", user="alice"):
    app = SimpleNamespace(
        state=SimpleNamespace(auth_manager=SimpleNamespace(is_configured=True, is_admin=lambda u: u == "admin"))
    )
    request = Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": [],
            "client": ("203.0.113.10", 1234),
            "app": app,
            "state": {},
        }
    )
    if user is not None:
        request.state.current_user = user
    return request


def _briefing_endpoint(path: str, method: str):
    import routes.briefing_routes as briefing_routes

    router = briefing_routes.setup_briefing_routes()
    for route in router.routes:
        if route.path == path and method in route.methods:
            return route.endpoint
    raise AssertionError(f"{method} {path} route not found")


@pytest.mark.asyncio
async def test_run_route_requires_authentication():
    endpoint = _briefing_endpoint("/api/briefing/run", "POST")

    with pytest.raises(HTTPException) as exc:
        await endpoint(_request(method="POST", user=None))

    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_run_route_returns_409_when_busy(monkeypatch):
    import routes.briefing_routes as briefing_routes

    async def busy(*, user):
        raise briefing_routes.runner.BriefingBusyError("briefing run already in progress")

    monkeypatch.setattr(briefing_routes.runner, "start_run", busy)
    endpoint = _briefing_endpoint("/api/briefing/run", "POST")

    with pytest.raises(HTTPException) as exc:
        await endpoint(_request(method="POST", user="alice"))

    assert exc.value.status_code == 409
    assert "progress" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_config_put_validates_and_requires_admin(monkeypatch, tmp_path):
    import routes.briefing_routes as briefing_routes

    monkeypatch.setenv("ODYSSEUS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(briefing_routes, "require_admin", lambda request: None)
    endpoint = _briefing_endpoint("/api/briefing/config", "PUT")

    invalid = {
        "categories": {
            "markets": {
                "feeds": ["http://127.0.0.1/feed.xml"],
                "intent": "Market-moving news.",
                "keywords": ["stocks"],
                "watchlists": {},
            }
        },
        "relevance_threshold": 6,
        "max_articles_per_category": 12,
        "summary_model_max_tokens": 900,
    }

    with pytest.raises(HTTPException) as exc:
        await endpoint(_request("/api/briefing/config", "PUT", user="admin"), invalid)

    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_status_latest_and_history_routes_delegate_to_runner(monkeypatch):
    import routes.briefing_routes as briefing_routes

    monkeypatch.setattr(briefing_routes.runner, "status", lambda: {"state": "done"})
    monkeypatch.setattr(
        briefing_routes.runner,
        "latest_brief",
        lambda: {"markdown": "# Brief", "created_at": "2026-07-07T00:00:00Z", "note_id": "n1"},
    )
    monkeypatch.setattr(
        briefing_routes.runner,
        "brief_history",
        lambda limit=10: [{"created_at": "2026-07-07T00:00:00Z", "note_id": "n1", "title": "# Brief"}],
    )

    status = await _briefing_endpoint("/api/briefing/status", "GET")(
        _request("/api/briefing/status", "GET")
    )
    latest = await _briefing_endpoint("/api/briefing/latest", "GET")(
        _request("/api/briefing/latest", "GET")
    )
    history = await _briefing_endpoint("/api/briefing/briefs", "GET")(
        _request("/api/briefing/briefs", "GET")
    )

    assert status == {"state": "done"}
    assert latest["note_id"] == "n1"
    assert history["briefs"][0]["title"] == "# Brief"


@pytest.mark.asyncio
async def test_sntnl_brief_run_delegates_to_briefing_runner(monkeypatch):
    import routes.sntnl_hud_routes as sntnl_hud_routes
    from services.briefing import runner

    called = {}

    async def fake_run_full(*, user):
        called["user"] = user
        return {"status": "ok", "note_id": "note-1", "title": "# Full Brief", "markdown": "# Full Brief"}

    monkeypatch.setattr(runner, "run_full", fake_run_full)

    router = sntnl_hud_routes.setup_sntnl_hud_routes()
    for route in router.routes:
        if route.path == "/api/sntnl/brief/run" and "POST" in route.methods:
            endpoint = route.endpoint
            break
    else:
        raise AssertionError("POST /api/sntnl/brief/run route not found")

    response = await endpoint(_request("/api/sntnl/brief/run", "POST", user="alice"))

    assert called == {"user": "alice"}
    assert response == {"status": "ok", "note_id": "note-1", "title": "# Full Brief"}
