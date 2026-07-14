"""Market route tests with mocked provider calls and auth-path checks."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from routes import market_routes as routes
from services.market import providers


def _find_route(method: str, path_fragment: str):
    router = routes.setup_market_routes()
    for route in router.routes:
        if path_fragment in route.path and method.upper() in route.methods:
            return route.endpoint
    raise AssertionError(f"route missing: {method} {path_fragment}")


def _request(*, user: str | None = "alice", configured: bool = True, host: str = "203.0.113.7"):
    state = SimpleNamespace(current_user=user)
    app_state = SimpleNamespace(auth_manager=SimpleNamespace(is_configured=configured))
    app = SimpleNamespace(state=app_state)
    return SimpleNamespace(state=state, app=app, client=SimpleNamespace(host=host))


@pytest.mark.asyncio
async def test_market_routes_reject_anonymous_users(monkeypatch):
    get_quotes = _find_route("GET", "/quotes")
    with pytest.raises(HTTPException) as exc:
        await get_quotes(request=_request(user=None, configured=True))
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_watchlist_routes_get_and_put_shapes(monkeypatch):
    get_watch = _find_route("GET", "/watchlist")
    put_watch = _find_route("PUT", "/watchlist")

    seen = []

    def fake_get_watchlist(owner):
        seen.append(("get", owner))
        return ["SPY", "QQQ"]

    monkeypatch.setattr(routes, "get_watchlist", fake_get_watchlist)
    assert await get_watch(request=_request()) == {"symbols": ["SPY", "QQQ"]}

    monkeypatch.setattr(
        routes,
        "set_watchlist",
        lambda symbols, owner: seen.append(("set", owner)) or ["SPY", "QQQ", "KRAKEN:XBTUSD"],
    )
    assert await put_watch(request=_request(), payload={"symbols": ["SPY", "QQQ", "KRAKEN:XBTUSD"]}) == {
        "symbols": ["SPY", "QQQ", "KRAKEN:XBTUSD"],
    }

    with pytest.raises(HTTPException) as exc:
        await put_watch(request=_request(), payload={"symbols": "not-list"})
    assert exc.value.status_code == 400
    assert seen == [("get", "alice"), ("set", "alice")]


@pytest.mark.asyncio
async def test_quotes_returns_latest_and_partial_failures(monkeypatch):
    quotes_route = _find_route("GET", "/quotes")

    async def fake_fetch(symbol, range_="60d", interval="1d", client=None):
        if symbol == "KRAKEN:XBTUSD":
            raise providers.MarketDataError("provider down")
        return {
            "symbol": symbol,
            "bars": [
                {"t": 1700000000, "o": 10.0, "h": 10.5, "l": 9.8, "c": 10.0, "v": 100.0},
                {"t": 1700003600, "o": 10.0, "h": 11.0, "l": 10.0, "c": 11.0, "v": 120.0},
            ],
        }

    owners = []

    def fake_get_watchlist(owner):
        owners.append(owner)
        return ["SPY", "KRAKEN:XBTUSD"]

    monkeypatch.setattr(routes, "get_watchlist", fake_get_watchlist)
    monkeypatch.setattr(routes, "fetch", fake_fetch)

    result = await quotes_route(request=_request())
    assert result["quotes"][0]["symbol"] == "SPY"
    assert result["quotes"][0]["latest"]["c"] == 11.0
    assert result["quotes"][0]["delta_pct"] == 10.0
    assert result["quotes"][1] == {"symbol": "KRAKEN:XBTUSD", "error": "provider down"}
    assert owners == ["alice"]


@pytest.mark.asyncio
async def test_quotes_symbols_param_overrides_watchlist(monkeypatch):
    quotes_route = _find_route("GET", "/quotes")
    calls = []

    async def fake_fetch(symbol, range_="60d", interval="1d", client=None):
        calls.append((symbol, range_, interval))
        return {
            "symbol": symbol,
            "bars": [
                {"t": 1700000000, "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.0, "v": 10.0},
                {"t": 1700003600, "o": 100.0, "h": 103.0, "l": 100.0, "c": 102.0, "v": 12.0},
            ],
        }

    monkeypatch.setattr(routes, "get_watchlist", lambda owner: ["SHOULDNOTFETCH"])
    monkeypatch.setattr(routes, "fetch", fake_fetch)

    result = await quotes_route(request=_request(), symbols="spy,QQQ,^VIX,GC=F,BTC-USD")

    assert [quote["symbol"] for quote in result["quotes"]] == ["SPY", "QQQ", "^VIX", "GC=F", "BTC-USD"]
    assert calls == [
        ("SPY", "60d", "1d"),
        ("QQQ", "60d", "1d"),
        ("^VIX", "60d", "1d"),
        ("GC=F", "60d", "1d"),
        ("BTC-USD", "60d", "1d"),
    ]


@pytest.mark.asyncio
async def test_quotes_symbols_param_rejects_bad_symbol(monkeypatch):
    quotes_route = _find_route("GET", "/quotes")

    monkeypatch.setattr(routes, "get_watchlist", lambda owner: ["SPY"])

    async def fake_fetch(symbol, range_="60d", interval="1d", client=None):
        raise AssertionError("bad symbols must fail before provider fetch")

    monkeypatch.setattr(routes, "fetch", fake_fetch)

    with pytest.raises(HTTPException) as exc:
        await quotes_route(request=_request(), symbols="SPY,BAD!")

    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_quotes_symbols_param_rejects_more_than_twelve_symbols(monkeypatch):
    quotes_route = _find_route("GET", "/quotes")
    symbols = ",".join(f"S{i:02d}" for i in range(13))

    monkeypatch.setattr(routes, "get_watchlist", lambda owner: ["SPY"])

    async def fake_fetch(symbol, range_="60d", interval="1d", client=None):
        raise AssertionError("too many symbols must fail before provider fetch")

    monkeypatch.setattr(routes, "fetch", fake_fetch)

    with pytest.raises(HTTPException) as exc:
        await quotes_route(request=_request(), symbols=symbols)

    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_chart_proxies_range_and_interval_to_provider(monkeypatch):
    chart_route = _find_route("GET", "/chart/{symbol}")
    calls = []

    async def fake_fetch(symbol, range_="60d", interval="1d", client=None):
        calls.append((symbol, range_, interval))
        return {
            "symbol": symbol,
            "bars": [],
            "currency": "USD",
        }

    monkeypatch.setattr(routes, "fetch", fake_fetch)
    payload = await chart_route(request=_request(), symbol="KRAKEN:XBTUSD", range_="1d", interval="5m")
    assert payload["symbol"] == "KRAKEN:XBTUSD"
    assert payload["bars"] == []
    assert calls == [("KRAKEN:XBTUSD", "1d", "5m")]


@pytest.mark.asyncio
async def test_terminal_chart_renders_from_provider_bars(monkeypatch):
    async def fake_fetch(symbol, range_="60d", interval="1d", client=None):
        # Two bars a day apart so the renderer has a real series.
        return {
            "symbol": symbol,
            "bars": [
                {"t": 1_700_000_000, "o": 100.0, "h": 105.0, "l": 99.0, "c": 104.0, "v": 1000.0},
                {"t": 1_700_086_400, "o": 104.0, "h": 108.0, "l": 103.0, "c": 106.0, "v": 1500.0},
            ],
        }

    monkeypatch.setattr(routes, "fetch", fake_fetch)
    endpoint = _find_route("GET", "/chart/{symbol}/terminal")
    result = await endpoint(_request(), "SPY", range_="30d", interval="1d", width=80, height=12, color=False)
    assert result["symbol"] == "SPY"
    assert isinstance(result["text"], str) and result["text"]
    assert "\x1b[" not in result["text"]  # color=False strips ANSI


@pytest.mark.asyncio
async def test_terminal_chart_404_on_empty_bars(monkeypatch):
    async def fake_fetch(symbol, range_="60d", interval="1d", client=None):
        return {"symbol": symbol, "bars": []}

    monkeypatch.setattr(routes, "fetch", fake_fetch)
    endpoint = _find_route("GET", "/chart/{symbol}/terminal")
    with pytest.raises(HTTPException) as exc:
        await endpoint(_request(), "SPY", range_="30d", interval="1d", width=80, height=12, color=False)
    assert exc.value.status_code == 404
