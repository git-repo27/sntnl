"""Market routes for watchlist and HUD chart endpoints."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Query, Request

from services.market.providers import MarketDataError, fetch
from services.market.terminal_chart import render_chart
from services.market.watchlist import get_watchlist, set_watchlist
from src.auth_helpers import require_user, require_user_or_scope

# Colon + 20 chars: provider symbols like KRAKEN:XBTUSD are legitimate
# watchlist members (the no-param quotes path always served them).
_QUOTE_SYMBOL_RE = re.compile(r"^[A-Za-z0-9.^=:-]{1,20}$")
_MAX_QUOTE_SYMBOLS = 12


def _parse_quote_symbols(raw_symbols: str | None, *, owner: str = "") -> list[str]:
    if raw_symbols is None:
        return get_watchlist(owner)

    symbols = [symbol.strip() for symbol in raw_symbols.split(",")]
    if not symbols or any(not symbol for symbol in symbols):
        raise HTTPException(status_code=400, detail="symbols must be a comma-separated list")
    if len(symbols) > _MAX_QUOTE_SYMBOLS:
        raise HTTPException(status_code=400, detail=f"Maximum of {_MAX_QUOTE_SYMBOLS} symbols allowed")

    normalized = []
    for symbol in symbols:
        if not _QUOTE_SYMBOL_RE.fullmatch(symbol):
            raise HTTPException(status_code=400, detail=f"Invalid symbol: {symbol!r}")
        normalized.append(symbol.upper())
    return normalized


def _bars_to_rows(bars: Any) -> list:
    """Adapt provider bars ({t,o,h,l,c,v}, epoch seconds) to the renderer's
    (datetime, o, h, l, c, v) row tuples."""
    rows = []
    if not isinstance(bars, list):
        return rows
    for bar in bars:
        if not isinstance(bar, dict):
            continue
        t = bar.get("t")
        try:
            when = datetime.fromtimestamp(float(t), tz=timezone.utc)
        except (TypeError, ValueError, OSError):
            continue
        rows.append((when, bar.get("o"), bar.get("h"), bar.get("l"), bar.get("c"), bar.get("v")))
    return rows


def _coalesce_delta(payload: Dict[str, Any]) -> Dict[str, Any]:
    symbol = payload.get("symbol")
    if not isinstance(symbol, str):
        symbol = ""

    bars = payload.get("bars")
    if not isinstance(bars, list):
        return {
            "symbol": symbol,
            "latest": None,
            "prev_close": None,
            "delta_pct": None,
        }

    if len(bars) == 0:
        return {
            "symbol": symbol,
            "latest": None,
            "prev_close": None,
            "delta_pct": None,
        }

    latest = bars[-1]
    if not isinstance(latest, dict):
        return {
            "symbol": symbol,
            "latest": None,
            "prev_close": None,
            "delta_pct": None,
        }

    latest_close = latest.get("c")
    prev_close = None
    delta_pct = None

    if len(bars) > 1 and isinstance(bars[-2], dict):
        prev = bars[-2].get("c")
        if isinstance(prev, (int, float)):
            prev_close = float(prev)
    if isinstance(latest_close, (int, float)) and prev_close not in (None, 0.0):
        delta_pct = ((float(latest_close) - prev_close) / prev_close) * 100.0

    return {
        "symbol": symbol,
        "latest": latest,
        "prev_close": prev_close,
        "delta_pct": delta_pct,
    }


def setup_market_routes():
    router = APIRouter(prefix="/api/market", tags=["market"])

    @router.get("/watchlist")
    async def list_watchlist(request: Request):
        owner = require_user(request)
        return {"symbols": get_watchlist(owner)}

    @router.put("/watchlist")
    async def update_watchlist(request: Request, payload: Dict[str, Any]):
        owner = require_user(request)

        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Request body must be an object")

        symbols = payload.get("symbols")
        if not isinstance(symbols, list):
            raise HTTPException(status_code=400, detail="symbols must be a list")

        try:
            symbols = set_watchlist(symbols, owner)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {"symbols": symbols}

    @router.get("/quotes")
    async def get_quotes(request: Request, symbols: str | None = None):
        owner = require_user_or_scope(request, "sntnl:read")
        symbols = _parse_quote_symbols(symbols, owner=owner)

        async def _entry(symbol: str):
            try:
                payload = await fetch(symbol, range_="60d", interval="1d")
                return _coalesce_delta(payload)
            except MarketDataError as exc:
                return {"symbol": symbol, "error": str(exc)}

        quotes = await asyncio.gather(*(_entry(symbol) for symbol in symbols))
        return {"quotes": quotes}

    @router.get("/chart/{symbol}")
    async def get_chart(
        request: Request,
        symbol: str,
        range_: str = Query("60d", alias="range"),
        interval: str = "1d",
    ):
        require_user(request)
        try:
            return await fetch(symbol, range_=range_, interval=interval)
        except MarketDataError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @router.get("/chart/{symbol}/terminal")
    async def get_terminal_chart(
        request: Request,
        symbol: str,
        range_: str = Query("60d", alias="range"),
        interval: str = "1d",
        width: int = Query(120, ge=40, le=400),
        height: int = Query(24, ge=8, le=60),
        color: bool = True,
    ):
        """Render the Unicode terminal chart for the HUD dock `chart` command."""
        require_user(request)
        try:
            payload = await fetch(symbol, range_=range_, interval=interval)
        except MarketDataError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        rows = _bars_to_rows(payload.get("bars"))
        if not rows:
            raise HTTPException(status_code=404, detail="No chart data for symbol")
        text = render_chart(
            rows,
            ticker=str(payload.get("symbol") or symbol),
            chart_height=height,
            interval=interval,
            width=width,
            color=color,
        )
        return {"symbol": payload.get("symbol") or symbol, "text": text}

    return router
