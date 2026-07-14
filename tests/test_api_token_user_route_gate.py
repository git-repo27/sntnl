import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src import auth_helpers


def _request(*, current_user="api", api_token=True, api_token_owner="alice", api_token_scopes=None):
    return SimpleNamespace(
        state=SimpleNamespace(
            current_user=current_user,
            api_token=api_token,
            api_token_owner=api_token_owner,
            api_token_scopes=list(api_token_scopes or []),
        ),
        app=SimpleNamespace(
            state=SimpleNamespace(
                auth_manager=SimpleNamespace(is_configured=True),
            ),
        ),
        client=SimpleNamespace(host="203.0.113.10"),
    )


def test_require_user_rejects_api_token_pseudo_user(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    req = _request()

    with pytest.raises(HTTPException) as exc:
        auth_helpers.require_user(req)

    assert exc.value.status_code == 403


def test_require_authenticated_request_allows_api_token_owner(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    req = _request()

    assert auth_helpers.require_authenticated_request(req) == "alice"


def test_codex_as_owner_can_call_nested_user_routes(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    from routes.codex_routes import _as_owner

    req = _request()

    async def nested_handler(request):
        return auth_helpers.require_user(request)

    assert asyncio.run(_as_owner(req, "alice", nested_handler, req)) == "alice"
    assert req.state.current_user == "api"
    assert req.state.api_token is True


def test_codex_plugin_downloads_use_general_authenticated_gate():
    source = Path("routes/codex_routes.py").read_text(encoding="utf-8")

    assert "require_authenticated_request" in source
    assert source.count("require_authenticated_request(request)") == 2


def _route_endpoint(router, method: str, path: str):
    for route in router.routes:
        if getattr(route, "path", "") == path and method in getattr(route, "methods", set()):
            return route.endpoint
    raise AssertionError(f"{method} {path} route missing")


async def _call(handler, *args, **kwargs):
    result = handler(*args, **kwargs)
    if asyncio.iscoroutine(result):
        return await result
    return result


def _token_read_request(scopes=None):
    return _request(api_token_scopes=scopes or ["sntnl:read"])


def _browser_request():
    return _request(current_user="alice", api_token=False, api_token_owner=None)


def test_sntnl_tui_profile_exposes_read_and_brief_scopes():
    from routes.api_token_routes import ALLOWED_SCOPES, TOKEN_PROFILES

    assert "sntnl:read" in ALLOWED_SCOPES
    assert "sntnl:brief" in ALLOWED_SCOPES
    assert TOKEN_PROFILES["sntnl_tui"] == ["sntnl:read", "sntnl:brief"]


@pytest.mark.asyncio
async def test_sntnl_read_scope_allows_exact_tui_read_routes(monkeypatch):
    import routes.market_routes as market_routes
    import routes.monitoring_routes as monitoring_routes
    import routes.sntnl_hud_routes as hud_routes
    from routes.stt_routes import setup_stt_routes
    from routes.tts_routes import setup_tts_routes

    class _Collector:
        async def snapshot(self):
            return {
                "available": True,
                "sample": {"cpu": {"percent": 12.0}},
                "history": {"cpu_percent": [[1.0, 12.0]]},
            }

    monkeypatch.setattr(monitoring_routes, "_collector", _Collector())
    monitoring_snapshot = _route_endpoint(
        monitoring_routes.setup_monitoring_routes(),
        "GET",
        "/api/monitoring/snapshot",
    )

    monkeypatch.setattr(hud_routes, "_state_snapshot", lambda user: {"user": user})
    monkeypatch.setattr(hud_routes, "serialize_intents", lambda _session, user: [{"owner": user}])
    monkeypatch.setattr(hud_routes, "_brain_search", lambda user, q: [{"owner": user, "q": q}])
    hud_router = hud_routes.setup_sntnl_hud_routes()
    sntnl_state = _route_endpoint(hud_router, "GET", "/api/sntnl/state")
    sntnl_intents = _route_endpoint(hud_router, "GET", "/api/sntnl/intents")
    sntnl_brain = _route_endpoint(hud_router, "GET", "/api/sntnl/brain/search")

    market_owners = []

    def _watchlist(owner):
        market_owners.append(owner)
        return ["SPY"]

    monkeypatch.setattr(market_routes, "get_watchlist", _watchlist)

    async def _fetch(symbol, range_, interval):
        return {"symbol": symbol, "bars": [{"c": 100.0}, {"c": 101.0}]}

    monkeypatch.setattr(market_routes, "fetch", _fetch)
    market_quotes = _route_endpoint(market_routes.setup_market_routes(), "GET", "/api/market/quotes")

    stt_stats = _route_endpoint(
        setup_stt_routes(SimpleNamespace(get_stats=lambda: {"service": "stt"})),
        "GET",
        "/api/stt/stats",
    )
    tts_stats = _route_endpoint(
        setup_tts_routes(SimpleNamespace(get_stats=lambda: {"service": "tts"})),
        "GET",
        "/api/tts/stats",
    )

    request = _token_read_request()

    assert await _call(monitoring_snapshot, request=request) == {
        "available": True,
        "sample": {"cpu": {"percent": 12.0}},
        "history": {"cpu_percent": [[1.0, 12.0]]},
    }
    assert await _call(sntnl_state, request=request) == {"user": "alice"}
    assert await _call(sntnl_intents, request=request) == {"intents": [{"owner": "alice"}]}
    assert await _call(sntnl_brain, request=request, q="amber") == {
        "query": "amber",
        "results": [{"owner": "alice", "q": "amber"}],
    }
    assert await _call(market_quotes, request=request) == {
        "quotes": [
            {
                "symbol": "SPY",
                "latest": {"c": 101.0},
                "prev_close": 100.0,
                "delta_pct": 1.0,
            }
        ]
    }
    assert market_owners == ["alice"]
    assert await _call(stt_stats, request=request) == {"service": "stt"}
    assert await _call(tts_stats, request=request) == {"service": "tts"}


@pytest.mark.asyncio
async def test_sntnl_read_routes_reject_api_token_without_scope(monkeypatch):
    import routes.market_routes as market_routes
    import routes.monitoring_routes as monitoring_routes
    import routes.sntnl_hud_routes as hud_routes
    from routes.stt_routes import setup_stt_routes
    from routes.tts_routes import setup_tts_routes

    class _Collector:
        async def snapshot(self):
            return {"available": True, "sample": {}, "history": {}}

    monkeypatch.setattr(monitoring_routes, "_collector", _Collector())
    monkeypatch.setattr(hud_routes, "_state_snapshot", lambda user: {"user": user})
    monkeypatch.setattr(hud_routes, "serialize_intents", lambda _session, user: [])
    monkeypatch.setattr(hud_routes, "_brain_search", lambda user, q: [])
    monkeypatch.setattr(market_routes, "get_watchlist", lambda owner: [])

    handlers = [
        (lambda request: _route_endpoint(monitoring_routes.setup_monitoring_routes(), "GET", "/api/monitoring/snapshot")(request=request), {}),
        (lambda request: _route_endpoint(hud_routes.setup_sntnl_hud_routes(), "GET", "/api/sntnl/state")(request=request), {}),
        (lambda request: _route_endpoint(hud_routes.setup_sntnl_hud_routes(), "GET", "/api/sntnl/intents")(request=request), {}),
        (lambda request: _route_endpoint(hud_routes.setup_sntnl_hud_routes(), "GET", "/api/sntnl/brain/search")(request=request, q="amber"), {}),
        (lambda request: _route_endpoint(market_routes.setup_market_routes(), "GET", "/api/market/quotes")(request=request), {}),
        (lambda request: _route_endpoint(setup_stt_routes(SimpleNamespace(get_stats=lambda: {})), "GET", "/api/stt/stats")(request=request), {}),
        (lambda request: _route_endpoint(setup_tts_routes(SimpleNamespace(get_stats=lambda: {})), "GET", "/api/tts/stats")(request=request), {}),
    ]

    request = _token_read_request(scopes=["chat"])

    for make_call, _ in handlers:
        with pytest.raises(HTTPException) as exc:
            await _call(make_call, request)
        assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_sntnl_brief_scope_allows_only_brief_run(monkeypatch):
    import routes.sntnl_hud_routes as hud_routes
    from services.briefing import runner

    async def _run_full(*, user):
        return {"status": "ok", "note_id": f"note-{user}", "title": "# MARKET BRIEF", "markdown": "# MARKET BRIEF\nBody"}

    monkeypatch.setattr(runner, "run_full", _run_full)
    run_brief = _route_endpoint(
        hud_routes.setup_sntnl_hud_routes(),
        "POST",
        "/api/sntnl/brief/run",
    )

    out = await _call(run_brief, request=_request(api_token_scopes=["sntnl:brief"]))

    assert out == {"status": "ok", "note_id": "note-alice", "title": "# MARKET BRIEF"}

    with pytest.raises(HTTPException) as exc:
        await _call(run_brief, request=_request(api_token_scopes=["sntnl:read"]))
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_browser_sessions_still_use_require_user_on_tui_routes(monkeypatch):
    import routes.sntnl_hud_routes as hud_routes

    monkeypatch.setattr(hud_routes, "_state_snapshot", lambda user: {"user": user})
    endpoint = _route_endpoint(hud_routes.setup_sntnl_hud_routes(), "GET", "/api/sntnl/state")

    assert await _call(endpoint, request=_browser_request()) == {"user": "alice"}

    anonymous = _request(current_user=None, api_token=False, api_token_owner=None)
    with pytest.raises(HTTPException) as exc:
        await _call(endpoint, request=anonymous)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_sntnl_read_token_still_rejected_by_unrelated_require_user_route(monkeypatch):
    import routes.monitoring_routes as monitoring_routes

    class _Collector:
        available = False

    monkeypatch.setattr(monitoring_routes, "_collector", _Collector())
    stream = _route_endpoint(monitoring_routes.setup_monitoring_routes(), "GET", "/api/monitoring/stream")

    with pytest.raises(HTTPException) as exc:
        await _call(stream, request=_token_read_request())

    assert exc.value.status_code == 403
