"""Market provider + watchlist service tests.

These tests avoid any outbound network calls by injecting fake httpx-like clients
and by pointing persistence to a temporary path.
"""

from __future__ import annotations

import asyncio
import json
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
async def test_provider_cache_is_bounded_and_fetch_locks_are_released(monkeypatch):
    monkeypatch.setattr(providers, "MARKET_CACHE_MAX_ENTRIES", 3)
    monkeypatch.setattr(providers.time, "monotonic", lambda: 100.0)

    async def payload(index):
        return {"symbol": f"S{index}", "bars": []}

    for index in range(20):
        key = providers._cache_key("yahoo", f"S{index}", "60d", "1d")
        await providers._coalesce_cached_or_fetch(
            key,
            ttl_seconds=60.0,
            fetcher=lambda index=index: payload(index),
        )

    assert len(providers._MARKET_CACHE) == providers.MARKET_CACHE_MAX_ENTRIES
    assert list(providers._MARKET_CACHE) == [
        providers._cache_key("yahoo", "S17", "60d", "1d"),
        providers._cache_key("yahoo", "S18", "60d", "1d"),
        providers._cache_key("yahoo", "S19", "60d", "1d"),
    ]
    assert providers._FETCH_LOCKS == {}


@pytest.mark.asyncio
async def test_fetch_lock_stripes_stay_bounded_while_unique_fetches_are_blocked():
    release = asyncio.Event()
    task_count = providers.MARKET_CACHE_MAX_ENTRIES + 17

    async def blocked_payload(index):
        await release.wait()
        return {"symbol": f"BLOCK{index}", "bars": []}

    tasks = []
    for index in range(task_count):
        key = providers._cache_key("yahoo", f"BLOCK{index}", "60d", "1d")
        tasks.append(asyncio.create_task(providers._coalesce_cached_or_fetch(
            key,
            ttl_seconds=60.0,
            fetcher=lambda index=index: blocked_payload(index),
        )))

    try:
        # Wait until every task is either fetching or queued on its stripe, so
        # the size assertion observes the peak concurrent lock state.
        for _ in range(100):
            if sum(state.users for state in providers._FETCH_LOCKS.values()) == task_count:
                break
            await asyncio.sleep(0)
        assert sum(state.users for state in providers._FETCH_LOCKS.values()) == task_count
        assert len(providers._FETCH_LOCKS) <= providers.MARKET_CACHE_MAX_ENTRIES
    finally:
        release.set()
        await asyncio.gather(*tasks)

    assert providers._FETCH_LOCKS == {}
    assert len(providers._MARKET_CACHE) <= providers.MARKET_CACHE_MAX_ENTRIES


@pytest.mark.asyncio
async def test_provider_cache_prunes_expired_entries(monkeypatch):
    monkeypatch.setattr(providers.time, "monotonic", lambda: 50.0)
    expired_key = providers._cache_key("yahoo", "OLD", "60d", "1d")
    live_key = providers._cache_key("yahoo", "LIVE", "60d", "1d")
    new_key = providers._cache_key("yahoo", "NEW", "60d", "1d")
    providers._MARKET_CACHE[expired_key] = providers._CachedPayload(
        data={"symbol": "OLD", "bars": []},
        expires_at=49.0,
    )
    providers._MARKET_CACHE[live_key] = providers._CachedPayload(
        data={"symbol": "LIVE", "bars": []},
        expires_at=51.0,
    )

    async def fetch_new():
        return {"symbol": "NEW", "bars": []}

    await providers._coalesce_cached_or_fetch(
        new_key,
        ttl_seconds=60.0,
        fetcher=fetch_new,
    )

    assert expired_key not in providers._MARKET_CACHE
    assert live_key in providers._MARKET_CACHE
    assert new_key in providers._MARKET_CACHE


@pytest.mark.asyncio
async def test_provider_fetch_failure_does_not_retain_key_lock():
    async def fail():
        raise RuntimeError("offline")

    for index in range(20):
        key = providers._cache_key("yahoo", f"FAIL{index}", "60d", "1d")
        with pytest.raises(RuntimeError, match="offline"):
            await providers._coalesce_cached_or_fetch(
                key,
                ttl_seconds=60.0,
                fetcher=fail,
            )

    assert providers._FETCH_LOCKS == {}
    assert providers._MARKET_CACHE == {}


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
    assert providers._FETCH_LOCKS == {}


def test_watchlist_get_returns_default_when_file_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(watchlist, "WATCHLIST_FILE", tmp_path / "watchlist.json")
    monkeypatch.setattr(watchlist, "AUTH_FILE", tmp_path / "auth.json")
    assert watchlist.get_watchlist() == watchlist.DEFAULT_WATCHLIST


def test_watchlist_set_and_persists_with_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(watchlist, "WATCHLIST_FILE", tmp_path / "watchlist.json")
    monkeypatch.setattr(watchlist, "AUTH_FILE", tmp_path / "auth.json")
    saved = watchlist.set_watchlist(["spy", "qqq", "KRAKEN:xbtusd", "spy"], "alice")

    assert saved == ["SPY", "QQQ", "KRAKEN:XBTUSD"]
    assert watchlist.get_watchlist("alice") == ["SPY", "QQQ", "KRAKEN:XBTUSD"]


@pytest.mark.parametrize("symbols", [["bad$"], ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m", "n"]])
def test_watchlist_validation_rejects_bad_input(symbols, tmp_path, monkeypatch):
    monkeypatch.setattr(watchlist, "WATCHLIST_FILE", tmp_path / "watchlist.json")
    monkeypatch.setattr(watchlist, "AUTH_FILE", tmp_path / "auth.json")
    with pytest.raises(ValueError):
        watchlist.set_watchlist(symbols, "alice")


def test_watchlist_malformed_file_falls_back_to_default(tmp_path, monkeypatch):
    path = tmp_path / "watchlist.json"
    path.write_text("not-json", encoding="utf-8")
    monkeypatch.setattr(watchlist, "WATCHLIST_FILE", path)
    monkeypatch.setattr(watchlist, "AUTH_FILE", tmp_path / "auth.json")

    assert watchlist.get_watchlist("alice") == watchlist.DEFAULT_WATCHLIST


def test_watchlists_are_independent_between_owners(tmp_path, monkeypatch):
    monkeypatch.setattr(watchlist, "WATCHLIST_FILE", tmp_path / "watchlist.json")
    monkeypatch.setattr(watchlist, "AUTH_FILE", tmp_path / "auth.json")

    watchlist.set_watchlist(["SPY", "AAPL"], "alice")
    watchlist.set_watchlist(["QQQ", "MSFT"], "bob")

    assert watchlist.get_watchlist("alice") == ["SPY", "AAPL"]
    assert watchlist.get_watchlist("bob") == ["QQQ", "MSFT"]


def test_legacy_watchlist_migrates_only_to_first_admin(tmp_path, monkeypatch):
    path = tmp_path / "watchlist.json"
    path.write_text('["dia", "iwm"]', encoding="utf-8")
    auth_path = tmp_path / "auth.json"
    # The admin is deliberately second to prove the admin flag wins over file
    # order; a normal user must never inherit the old machine-wide list.
    auth_path.write_text(
        '{"users": {"bob": {"is_admin": false}, "alice": {"is_admin": true}}}',
        encoding="utf-8",
    )
    monkeypatch.setattr(watchlist, "WATCHLIST_FILE", path)
    monkeypatch.setattr(watchlist, "AUTH_FILE", auth_path)

    assert watchlist.get_watchlist("bob") == watchlist.DEFAULT_WATCHLIST
    assert watchlist.get_watchlist("alice") == ["DIA", "IWM"]
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "_users": {"alice": ["DIA", "IWM"]}
    }


def test_auth_disabled_legacy_watchlist_is_claimed_after_setup(tmp_path, monkeypatch):
    path = tmp_path / "watchlist.json"
    path.write_text('["dia", "iwm"]', encoding="utf-8")
    auth_path = tmp_path / "auth.json"
    monkeypatch.setattr(watchlist, "WATCHLIST_FILE", path)
    monkeypatch.setattr(watchlist, "AUTH_FILE", auth_path)

    # Before setup there is no named owner, so the migrated legacy value uses
    # the local empty key.
    assert watchlist.get_watchlist() == ["DIA", "IWM"]
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "_users": {"": ["DIA", "IWM"]}
    }

    auth_path.write_text(
        '{"users": {"alice": {"is_admin": true}, "bob": {"is_admin": false}}}',
        encoding="utf-8",
    )

    assert watchlist.get_watchlist("bob") == watchlist.DEFAULT_WATCHLIST
    assert watchlist.get_watchlist() == ["DIA", "IWM"]
    assert watchlist.get_watchlist("alice") == ["DIA", "IWM"]
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "_users": {"alice": ["DIA", "IWM"]}
    }


@pytest.mark.asyncio
async def test_fetch_rejects_symbols_outside_whitelist():
    # Path-altering or otherwise malformed symbols must fail closed before any
    # request is built (the symbol lands in the Yahoo URL path).
    from services.market import providers

    for bad in ("A/B", "../etc", "AAPL?x=1", "a b", "X" * 21):
        with pytest.raises(providers.MarketDataError):
            await providers.fetch(bad)
