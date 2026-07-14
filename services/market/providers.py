"""Market data providers.

Public chart providers:
- Yahoo Finance (`/v8/finance/chart/{symbol}?range=...&interval=...`)
- Kraken public OHLC (`/0/public/OHLC?pair={pair}&interval={minutes}`)

Both providers return normalized bars:
`{t, o, h, l, c, v}` and are wrapped in payloads:
`{symbol, currency?, bars}`.

This module also provides an in-process cache with single-flight behavior: repeated
fetches for the same provider/symbol/range/interval key share one in-flight HTTP
request and use a short-lived cache entry.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Optional

import httpx

from src.constants import WEB_FETCH_USER_AGENT

# Same whitelist the watchlist enforces; applied again here so symbols arriving
# via other callers (e.g. the chart route's path parameter) can never alter the
# request URL beyond a plain ticker segment.
_PROVIDER_SYMBOL_RE = re.compile(r"^[A-Z0-9.^=:-]{1,20}$")


YAHOO_BASE_URL = "https://query1.finance.yahoo.com/v8/finance/chart"
KRAKEN_BASE_URL = "https://api.kraken.com/0/public/OHLC"

# 60s for intraday bars, 15m otherwise.
INTRADAY_CACHE_SECONDS = 60.0
_DAILY_CACHE_SECONDS = 900.0
# Hard bound for distinct provider/query payloads retained in memory. Expired
# entries are pruned first; when all entries are live, least-recently-used
# payloads are evicted to stay within this cap.
MARKET_CACHE_MAX_ENTRIES = 256
# Single-flight uses transient hash stripes rather than retaining one lock per
# arbitrary cache key. This bounds lock state even when more than the cache cap
# of unique requests are in flight simultaneously. Same-key requests always
# select the same stripe and therefore still coalesce through the cache check.

_CLIENT_TIMEOUT = httpx.Timeout(timeout=10.0, connect=5.0, read=10.0, write=10.0)


class MarketDataError(RuntimeError):
    """Normalized market-data failure used by routes and callers."""


@dataclass(frozen=True)
class MarketBar:
    t: int
    o: float
    h: float
    l: float
    c: float
    v: float

    def as_dict(self) -> Dict[str, Any]:
        return {"t": self.t, "o": self.o, "h": self.h, "l": self.l, "c": self.c, "v": self.v}


@dataclass
class _CachedPayload:
    data: Dict[str, Any]
    expires_at: float


@dataclass
class _FetchLockState:
    lock: asyncio.Lock
    users: int = 0


# Cache: (provider, symbol, range, interval) -> payload+expiry.
_MARKET_CACHE: OrderedDict[tuple[str, str, str, str], _CachedPayload] = OrderedDict()
# Hash-striped locks exist only while callers are using/waiting on a stripe.
# Reference counts make removal race-free: a stripe is dropped after its final
# participant leaves, including when a provider fetch fails or is cancelled.
_FETCH_LOCKS: Dict[int, _FetchLockState] = {}


def resolve(symbol: str) -> str:
    """Resolve the provider from a public symbol.

    Prefixing a symbol with ``KRAKEN:`` uses the Kraken OHLC endpoint. All others
    use Yahoo.
    """
    if not isinstance(symbol, str) or not symbol.strip():
        raise MarketDataError("Invalid symbol")
    if symbol.strip().upper().startswith("KRAKEN:"):
        return "kraken"
    return "yahoo"


def _to_float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _normalize_symbol(value: str) -> str:
    normalized = value.strip().upper()
    if normalized and not _PROVIDER_SYMBOL_RE.fullmatch(normalized):
        raise MarketDataError("Invalid symbol")
    return normalized


def _normalize_pair(pair: str) -> str:
    pair = _normalize_symbol(pair)
    if not pair:
        raise MarketDataError("Invalid Kraken pair")
    return pair


def _normalize_range(range_: str) -> str:
    value = ("" if range_ is None else str(range_)).strip()
    return value or "60d"


def _normalize_interval(interval: str) -> str:
    value = ("" if interval is None else str(interval)).strip()
    return value.lower() or "1d"

def _cache_key(provider: str, symbol: str, range_: str, interval: str) -> tuple[str, str, str, str]:
    return (
        str(provider).strip().lower(),
        str(symbol).strip().upper(),
        _normalize_range(range_).lower(),
        _normalize_interval(interval).lower(),
    )


def _is_intraday_interval(interval: str) -> bool:
    value = _normalize_interval(interval)
    return value.endswith("m") or value.endswith("h")


def _cache_ttl_for_interval(interval: str) -> float:
    return INTRADAY_CACHE_SECONDS if _is_intraday_interval(interval) else _DAILY_CACHE_SECONDS


def _cache_ttl_for_interval_minutes(interval_minutes: int) -> float:
    if interval_minutes <= 0:
        raise MarketDataError("Invalid interval")
    return INTRADAY_CACHE_SECONDS if interval_minutes < 1440 else _DAILY_CACHE_SECONDS


def _prune_market_cache(now: Optional[float] = None) -> None:
    """Remove expired payloads, then enforce the documented LRU size cap."""
    if now is None:
        now = time.monotonic()

    for key, cached in list(_MARKET_CACHE.items()):
        if cached.expires_at <= now:
            _MARKET_CACHE.pop(key, None)

    cap = max(0, int(MARKET_CACHE_MAX_ENTRIES))
    while len(_MARKET_CACHE) > cap:
        _MARKET_CACHE.popitem(last=False)


def _get_cached_payload(
    key: tuple[str, str, str, str],
    *,
    now: float,
) -> Optional[Dict[str, Any]]:
    _prune_market_cache(now)
    cached = _MARKET_CACHE.get(key)
    if cached is None:
        return None
    _MARKET_CACHE.move_to_end(key)
    return cached.data


def _store_cached_payload(
    key: tuple[str, str, str, str],
    data: Dict[str, Any],
    *,
    expires_at: float,
) -> None:
    if MARKET_CACHE_MAX_ENTRIES <= 0:
        _MARKET_CACHE.clear()
        return
    _MARKET_CACHE[key] = _CachedPayload(data=data, expires_at=expires_at)
    _MARKET_CACHE.move_to_end(key)
    _prune_market_cache()


def _fetch_lock_stripe(key: tuple[str, str, str, str]) -> int:
    stripe_count = max(1, int(MARKET_CACHE_MAX_ENTRIES))
    return hash(key) % stripe_count


def _join_fetch_lock(key: tuple[str, str, str, str]) -> tuple[int, _FetchLockState]:
    stripe = _fetch_lock_stripe(key)
    state = _FETCH_LOCKS.get(stripe)
    if state is None:
        state = _FetchLockState(lock=asyncio.Lock())
        _FETCH_LOCKS[stripe] = state
    state.users += 1
    return stripe, state


def _leave_fetch_lock(stripe: int, state: _FetchLockState) -> None:
    state.users -= 1
    if state.users == 0 and _FETCH_LOCKS.get(stripe) is state:
        _FETCH_LOCKS.pop(stripe, None)


def _to_payload(
    symbol: str,
    *,
    currency: Optional[str],
    bars: Iterable[MarketBar],
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "symbol": _normalize_symbol(symbol),
        "bars": [bar.as_dict() for bar in bars],
    }
    if currency:
        payload["currency"] = currency
    return payload


def _parse_yahoo_payload(symbol: str, payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise MarketDataError("Yahoo response malformed")

    chart = payload.get("chart") if isinstance(payload.get("chart"), dict) else {}
    result_list = chart.get("result") if isinstance(chart, dict) else []
    if not isinstance(result_list, list) or not result_list:
        return _to_payload(symbol, currency=None, bars=[])

    result = result_list[0]
    if not isinstance(result, dict):
        return _to_payload(symbol, currency=None, bars=[])

    meta = result.get("meta") if isinstance(result.get("meta"), dict) else {}
    currency = meta.get("currency") if isinstance(meta, dict) and isinstance(meta.get("currency"), str) else None

    timestamps = result.get("timestamp") if isinstance(result.get("timestamp"), list) else []
    indicators = result.get("indicators") if isinstance(result.get("indicators"), dict) else {}
    quote_series = indicators.get("quote") if isinstance(indicators.get("quote"), list) else []
    quote = quote_series[0] if quote_series else {}
    if not isinstance(quote, dict):
        return _to_payload(_normalize_symbol(symbol), currency=currency if isinstance(currency, str) else None, bars=[])

    opens = quote.get("open") if isinstance(quote.get("open"), list) else []
    highs = quote.get("high") if isinstance(quote.get("high"), list) else []
    lows = quote.get("low") if isinstance(quote.get("low"), list) else []
    closes = quote.get("close") if isinstance(quote.get("close"), list) else []
    volumes = quote.get("volume") if isinstance(quote.get("volume"), list) else []

    bars: list[MarketBar] = []
    for index, ts in enumerate(timestamps):
        ts_i = _to_int(ts)
        if ts_i is None:
            continue
        o = _to_float(opens[index]) if index < len(opens) else None
        h = _to_float(highs[index]) if index < len(highs) else None
        l = _to_float(lows[index]) if index < len(lows) else None
        c = _to_float(closes[index]) if index < len(closes) else None
        if o is None or h is None or l is None or c is None:
            continue
        v = _to_float(volumes[index]) if index < len(volumes) else 0.0
        if v is None:
            v = 0.0
        bars.append(MarketBar(t=ts_i, o=o, h=h, l=l, c=c, v=v))

    return _to_payload(
        symbol,
        currency=currency.upper() if isinstance(currency, str) and currency else None,
        bars=bars,
    )


def _extract_pair_payload(result: Dict[str, Any], pair: str) -> Any:
    rows = result.get(pair.upper())
    if isinstance(rows, list):
        return rows
    if not isinstance(result, dict):
        return None
    candidates = []
    for key, value in result.items():
        if key == "last":
            continue
        if isinstance(value, list):
            candidates.append((key, value))
    if not candidates:
        return None
    return candidates[0][1]


def _parse_kraken_payload(pair: str, payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise MarketDataError("Kraken response malformed")

    error = payload.get("error", [])
    if not isinstance(error, list):
        raise MarketDataError("Kraken response malformed")
    if error:
        raise MarketDataError("Kraken returned an error")

    result = payload.get("result")
    if not isinstance(result, dict):
        raise MarketDataError("Kraken response malformed")

    rows = _extract_pair_payload(result, pair)
    if not isinstance(rows, list):
        raise MarketDataError("Kraken response malformed")

    bars: list[MarketBar] = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 7:
            continue
        ts = _to_int(row[0])
        o = _to_float(row[1])
        h = _to_float(row[2])
        l = _to_float(row[3])
        c = _to_float(row[4])
        if ts is None or o is None or h is None or l is None or c is None:
            continue
        v = _to_float(row[6])
        if v is None:
            v = 0.0
        bars.append(MarketBar(t=ts, o=o, h=h, l=l, c=c, v=v))

    return _to_payload(pair, currency=None, bars=bars)


def _parse_kraken_interval(interval: str) -> int:
    raw = str(interval).strip().lower()
    if not raw:
        raise MarketDataError("Kraken interval is required")

    if raw.isdigit():
        minutes = int(raw)
    elif raw.endswith("m") and raw[:-1].isdigit():
        minutes = int(raw[:-1])
    elif raw.endswith("h") and raw[:-1].isdigit():
        minutes = int(raw[:-1]) * 60
    elif raw.endswith("d") and raw[:-1].isdigit():
        minutes = int(raw[:-1]) * 1440
    else:
        raise MarketDataError("Unsupported kraken interval")

    if minutes < 1:
        raise MarketDataError("Unsupported kraken interval")
    return minutes


async def _coalesce_cached_or_fetch(
    key: tuple[str, str, str, str],
    *,
    ttl_seconds: float,
    fetcher: Callable[[], Any],
) -> Any:
    now = time.monotonic()
    cached = _get_cached_payload(key, now=now)
    if cached is not None:
        return cached

    lock_stripe, lock_state = _join_fetch_lock(key)
    try:
        async with lock_state.lock:
            now = time.monotonic()
            cached = _get_cached_payload(key, now=now)
            if cached is not None:
                return cached

            data = await fetcher()
            if not isinstance(data, dict):
                raise MarketDataError("Market provider returned an invalid payload")
            completed_at = time.monotonic()
            _store_cached_payload(
                key,
                data,
                expires_at=completed_at + ttl_seconds,
            )
            return data
    finally:
        _leave_fetch_lock(lock_stripe, lock_state)


def _extract_kraken_pair(symbol: str) -> str:
    cleaned = symbol.strip()
    if cleaned.upper().startswith("KRAKEN:"):
        pair = cleaned.split(":", 1)[1]
        return _normalize_pair(pair)
    return _normalize_pair(cleaned)


async def _fetch_yahoo_once(
    symbol: str,
    *,
    range_: str,
    interval: str,
    client: Optional[httpx.AsyncClient] = None,
) -> Dict[str, Any]:
    owned_client = False
    if client is None:
        client = httpx.AsyncClient(timeout=_CLIENT_TIMEOUT)
        owned_client = True

    try:
        response = await client.get(
            f"{YAHOO_BASE_URL}/{symbol}",
            params={"range": _normalize_range(range_), "interval": _normalize_interval(interval)},
            headers={"User-Agent": WEB_FETCH_USER_AGENT},
        )
        response.raise_for_status()
        payload = response.json()
    except httpx.HTTPError as exc:
        raise MarketDataError("Yahoo request failed") from exc
    except ValueError as exc:
        raise MarketDataError("Yahoo response was not valid JSON") from exc
    except Exception as exc:
        raise MarketDataError("Yahoo request failed") from exc
    finally:
        if owned_client:
            await client.aclose()

    return _parse_yahoo_payload(symbol, payload)


async def fetch_yahoo(
    symbol: str,
    range_: str = "60d",
    interval: str = "1d",
    *,
    client: Optional[httpx.AsyncClient] = None,
) -> Dict[str, Any]:
    """Fetch chart bars from Yahoo for a ticker symbol."""
    normalized = _normalize_symbol(symbol)
    if not normalized:
        raise MarketDataError("Symbol must be a non-empty string")

    key = _cache_key("yahoo", normalized, range_, interval)
    ttl = _cache_ttl_for_interval(interval)

    async def _run() -> Dict[str, Any]:
        return await _fetch_yahoo_once(
            normalized,
            range_=range_,
            interval=interval,
            client=client,
        )

    return await _coalesce_cached_or_fetch(
        key,
        ttl_seconds=ttl,
        fetcher=_run,
    )


async def _fetch_kraken_once(
    pair: str,
    interval_minutes: int,
    *,
    client: Optional[httpx.AsyncClient] = None,
) -> Dict[str, Any]:
    owned_client = False
    if client is None:
        client = httpx.AsyncClient(timeout=_CLIENT_TIMEOUT)
        owned_client = True

    try:
        response = await client.get(
            KRAKEN_BASE_URL,
            params={"pair": pair, "interval": str(interval_minutes)},
        )
        response.raise_for_status()
        payload = response.json()
    except httpx.HTTPError as exc:
        raise MarketDataError("Kraken request failed") from exc
    except ValueError as exc:
        raise MarketDataError("Kraken response was not valid JSON") from exc
    except Exception as exc:
        raise MarketDataError("Kraken request failed") from exc
    finally:
        if owned_client:
            await client.aclose()

    return _parse_kraken_payload(pair, payload)


async def fetch_kraken(
    pair: str,
    interval_minutes: int = 1440,
    *,
    client: Optional[httpx.AsyncClient] = None,
) -> Dict[str, Any]:
    """Fetch chart bars from Kraken public OHLC endpoint."""
    normalized = _normalize_pair(pair)
    if not isinstance(interval_minutes, int) or interval_minutes < 1:
        raise MarketDataError("Interval must be a positive integer")

    key = _cache_key("kraken", normalized, "1d", interval_minutes)
    ttl = _cache_ttl_for_interval_minutes(interval_minutes)

    async def _run() -> Dict[str, Any]:
        return await _fetch_kraken_once(
            normalized,
            interval_minutes=interval_minutes,
            client=client,
        )

    return await _coalesce_cached_or_fetch(
        key,
        ttl_seconds=ttl,
        fetcher=_run,
    )


async def fetch(
    symbol: str,
    range_: str = "60d",
    interval: str = "1d",
    *,
    client: Optional[httpx.AsyncClient] = None,
) -> Dict[str, Any]:
    """Public provider selector (Yahoo by default, Kraken for ``KRAKEN:`` symbols)."""
    provider = resolve(symbol)

    if provider == "kraken":
        pair = _extract_kraken_pair(symbol)
        minutes = _parse_kraken_interval(interval)
        key = _cache_key("kraken", f"KRAKEN:{pair}", range_, str(minutes))
        ttl = _cache_ttl_for_interval_minutes(minutes)

        async def _run() -> Dict[str, Any]:
            return await _fetch_kraken_once(
                pair,
                interval_minutes=minutes,
                client=client,
            )

        return await _coalesce_cached_or_fetch(key, ttl_seconds=ttl, fetcher=_run)

    return await fetch_yahoo(symbol, range_=range_, interval=interval, client=client)
