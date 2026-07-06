"""Market provider + watchlist service tests.

These tests avoid any outbound network calls by injecting fake httpx-like clients
and by pointing persistence to a temporary path.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from services.market import providers
from services.market import watchlist


def _reset_provider_caches():
    providers._MARKET_CACHE.clear()
    providers._FETCH_LOCKS.clear()


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            request = SimpleNamespace(url="https://example.test", method="GET")
            raise httpx.HTTPStatusError(f"{self.status_code}", request=request, response=self)


class _FakeClient:
    def __init__(self, payload, status_code=200):
        self.response = _FakeResponse(payload, status_code)
        self.get_calls = []
        self.aclose_calls = 0

    async def get(self, url, *, params=None, headers=None):
        self.get_calls.append((url, params, headers))
        return self.response

    async def aclose(self):
        self.aclose_calls += 1


def _single_fire_client(payload, first_started, release):
    calls = []

    class _Client:
        def __init__(self):
            self.get_calls = 0

        async def get(self, url, *, params=None, headers=None):
            calls.append((url, params, headers))
            self.get_calls += 1
            if self.get_calls == 1:
                first_started.set()
                await release.wait()
            return _FakeResponse(payload)

        async def aclose(self):
            return None

    return _Client(), calls


@pytest.fixture(autouse=True)
def _clear_cache(monkeypatch):
    _reset_provider_caches()


@pytest.fixture
def _yahoo_payload():
    return {
        "chart": {
            "result": [
                {
                    "meta": {"symbol": "AAPL", "currency": "USD"},
                    "timestamp": [1700000000, 1700000100],
                    "indicators": {
                        "quote": [
                            {
                                "open": [10.0, 11.0],
                                "high": [10.5, 11.5],
                                "low": [9.8, 10.7],
                                "close": [10.2, 11.1],
                                "volume": [1000, 1200],
                            }
                        ]
                    },
                }
            ]
        }
    }


@pytest.fixture
def _kraken_payload():
    return {
        "error": [],
        "result": {
            "XBTUSD": [
                [1700000000, 100.0, 110.0, 90.0, 105.0, 105.1, 1000.0, 120],
                [1700000100, 105.0, 115.0, 95.0, 108.0, 108.1, 2000.0, 80],
            ],
            "last": 1700000100,
        },
    }


def test_resolve_routes_symbol_prefix_to_provider():
    assert providers.resolve("AAPL") == "yahoo"
    assert providers.resolve("kraken:xbtusd") == "kraken"


@pytest.mark.asyncio
async def test_fetch_yahoo_parses_valid_payload(_yahoo_payload):
    client = _FakeClient(_yahoo_payload)
    data = await providers.fetch_yahoo("aapl", range_="1d", interval="1m", client=client)

    assert data["symbol"] == "AAPL"
    assert data["currency"] == "USD"
    assert data["bars"][0] == {"t": 1700000000, "o": 10.0, "h": 10.5, "l": 9.8, "c": 10.2, "v": 1000.0}
    assert data["bars"][1] == {"t": 1700000100, "o": 11.0, "h": 11.5, "l": 10.7, "c": 11.1, "v": 1200.0}
    assert client.get_calls[0][0] == f"{providers.YAHOO_BASE_URL}/AAPL"


@pytest.mark.asyncio
async def test_fetch_yahoo_tolerates_missing_bar_fields():
    payload = {
        "chart": {
            "result": [
                {
                    "meta": {"currency": "usd"},
                    "timestamp": [1700000000, 1700000100],
                    "indicators": {
                        "quote": [
                            {
                                "open": [10.0, 11.0],
                                "high": [10.5, None],
                                "low": [9.8, 10.6],
                                "close": [10.2, None],
                                "volume": [1000, 1200],
                            }
                        ]
                    },
                }
            ]
        }
    }
    data = await providers.fetch_yahoo("AAPL", client=_FakeClient(payload))
    assert len(data["bars"]) == 1
    assert data["bars"][0]["c"] == 10.2


@pytest.mark.asyncio
async def test_fetch_yahoo_invalid_http_status_maps_to_market_error(_yahoo_payload):
    with pytest.raises(providers.MarketDataError, match="Yahoo request failed"):
        await providers.fetch_yahoo("AAPL", client=_FakeClient(_yahoo_payload, status_code=500))


@pytest.mark.asyncio
async def test_fetch_kraken_parses_valid_payload(_kraken_payload):
    data = await providers.fetch_kraken("XBTUSD", interval_minutes=1, client=_FakeClient(_kraken_payload))

    assert data["symbol"] == "XBTUSD"
    assert data["bars"][0] == {"t": 1700000000, "o": 100.0, "h": 110.0, "l": 90.0, "c": 105.0, "v": 1000.0}
    assert data["bars"][1]["c"] == 108.0


@pytest.mark.asyncio
async def test_fetch_kraken_skips_invalid_rows_and_raises_on_error_payload(_kraken_payload):
    with pytest.raises(providers.MarketDataError, match="Kraken returned an error"):
        bad = dict(_kraken_payload)
        bad["error"] = ["EGeneral:Unknown"]
        await providers.fetch_kraken("XBTUSD", client=_FakeClient(bad))

    sparse = {
        "error": [],
        "result": {
            "XBTUSD": [
                [1700000000, 100.0],
                ["bad", "oops", "h", "l", "c", "v", "w"],
                [1700000100, 105.0, 115.0, 95.0, 108.0, 108.1, 2000.0, 80],
            ]
        },
    }
    parsed = await providers.fetch_kraken("XBTUSD", client=_FakeClient(sparse))
    assert parsed["bars"] == [{"t": 1700000100, "o": 105.0, "h": 115.0, "l": 95.0, "c": 108.0, "v": 2000.0}]


@pytest.mark.asyncio
async def test_provider_cache_ttl_and_no_network_when_warm(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(providers.time, "monotonic", lambda: now[0])

    client = _FakeClient(
        {
            "chart": {
                "result": [
                    {
                        "timestamp": [1],
                        "indicators": {
                            "quote": [{}],
                        },
                    }
                ]
            }
        }
    )
    await providers.fetch_yahoo("MSFT", range_="60d", interval="1m", client=client)
    assert len(client.get_calls) == 1

    now[0] = 30.0
    await providers.fetch_yahoo("MSFT", range_="60d", interval="1m", client=client)
    assert len(client.get_calls) == 1

    now[0] = 61.0
    await providers.fetch_yahoo("MSFT", range_="60d", interval="1m", client=client)
    assert len(client.get_calls) == 2


@pytest.mark.asyncio
async def test_provider_single_flight_reuses_inflight_request():
    started = asyncio.Event()
    release = asyncio.Event()
    payload = {
        "chart": {
            "result": [
                {
                    "timestamp": [1],
                    "indicators": {
                        "quote": [{}],
                    },
                }
            ]
        }
    }
    client, calls = _single_fire_client(payload, started, release)

    first = asyncio.create_task(providers.fetch_yahoo("MSFT", interval="1m", client=client))
    second = asyncio.create_task(providers.fetch_yahoo("MSFT", interval="1m", client=client))

    await started.wait()
    release.set()

    await first
    await second

    assert len(calls) == 1
    assert client.get_calls == 1


def test_watchlist_get_returns_default_when_file_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(watchlist, "WATCHLIST_FILE", tmp_path / "watchlist.json")
    assert watchlist.get_watchlist() == watchlist.DEFAULT_WATCHLIST


def test_watchlist_set_and_persists_with_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(watchlist, "WATCHLIST_FILE", tmp_path / "watchlist.json")
    saved = watchlist.set_watchlist(["spy", "qqq", "KRAKEN:xbtusd", "spy"])

    assert saved == ["SPY", "QQQ", "KRAKEN:XBTUSD"]
    assert watchlist.get_watchlist() == ["SPY", "QQQ", "KRAKEN:XBTUSD"]


@pytest.mark.parametrize("symbols", [["bad$"], ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m", "n"]])
def test_watchlist_validation_rejects_bad_input(symbols, tmp_path, monkeypatch):
    monkeypatch.setattr(watchlist, "WATCHLIST_FILE", tmp_path / "watchlist.json")
    with pytest.raises(ValueError):
        watchlist.set_watchlist(symbols)


def test_watchlist_malformed_file_falls_back_to_default(tmp_path, monkeypatch):
    path = tmp_path / "watchlist.json"
    path.write_text("not-json", encoding="utf-8")
    monkeypatch.setattr(watchlist, "WATCHLIST_FILE", path)

    assert watchlist.get_watchlist() == watchlist.DEFAULT_WATCHLIST


@pytest.mark.asyncio
async def test_fetch_rejects_symbols_outside_whitelist():
    # Path-altering or otherwise malformed symbols must fail closed before any
    # request is built (the symbol lands in the Yahoo URL path).
    from services.market import providers

    for bad in ("A/B", "../etc", "AAPL?x=1", "a b", "X" * 21):
        with pytest.raises(providers.MarketDataError):
            await providers.fetch(bad)
