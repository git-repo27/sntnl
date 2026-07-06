"""Market routes for watchlist and HUD chart endpoints."""

from __future__ import annotations

import asyncio
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Query, Request

from services.market.providers import MarketDataError, fetch
from services.market.watchlist import get_watchlist, set_watchlist
from src.auth_helpers import require_user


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
        require_user(request)
        return {"symbols": get_watchlist()}

    @router.put("/watchlist")
    async def update_watchlist(request: Request, payload: Dict[str, Any]):
        require_user(request)

        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Request body must be an object")

        symbols = payload.get("symbols")
        if not isinstance(symbols, list):
            raise HTTPException(status_code=400, detail="symbols must be a list")

        try:
            symbols = set_watchlist(symbols)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {"symbols": symbols}

    @router.get("/quotes")
    async def get_quotes(request: Request):
        require_user(request)
        symbols = get_watchlist()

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

    return router
