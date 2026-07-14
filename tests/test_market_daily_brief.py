"""Deterministic daily market brief (feature 2, briefs half)."""

import asyncio
from datetime import datetime, timezone

import pytest

from services.market import daily_brief


def test_summarize_bars_computes_moves_and_range_position():
    bars = [{"c": c} for c in (100.0, 102.0, 101.0, 104.0, 106.0)]  # MarketBar.as_dict shape

    s = daily_brief.summarize_bars("SPY", bars)

    assert s["symbol"] == "SPY"
    assert s["last"] == 106.0
    assert s["day_pct"] == 1.92        # 104 -> 106
    assert s["week_pct"] == 6.0        # 100 -> 106
    assert s["range_pos"] == 100       # closed at the 5d high


def test_summarize_bars_handles_empty():
    assert daily_brief.summarize_bars("SPY", []) is None
    assert daily_brief.summarize_bars("SPY", [{"c": None}]) is None


def test_render_brief_is_deterministic_markdown():
    rows = [
        {"symbol": "SPY", "last": 106.0, "day_pct": 1.92, "week_pct": 6.0, "range_pos": 100},
        {"symbol": "QQQ", "last": 400.0, "day_pct": -2.5, "week_pct": -1.0, "range_pos": 10},
    ]
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)

    text = daily_brief.render_brief(rows, errors=["KRAKEN:XBTUSD"], now=now)

    assert text.startswith("# MARKET BRIEF · 2026-07-06")
    assert "**Top mover:** QQQ ▼ -2.50%" in text       # biggest absolute move
    assert "- **SPY** 106 · day ▲ +1.92% · 5d ▲ +6.00% · 100% of 5d range" in text
    assert "_Unreachable: KRAKEN:XBTUSD_" in text
    assert "Deterministic market data" in text


def test_build_daily_brief_survives_provider_failures(monkeypatch):
    async def _boom(symbol, range_="5d", interval="1d", **kw):
        raise RuntimeError("offline")

    monkeypatch.setattr("services.market.providers.fetch", _boom)
    owners = []

    def _watchlist(owner):
        owners.append(owner)
        return ["SPY"]

    monkeypatch.setattr("services.market.watchlist.get_watchlist", _watchlist)

    text = asyncio.run(daily_brief.build_daily_brief("alice"))

    assert "No watchlist data reachable" in text
    assert "SPY" in text  # listed as unreachable
    assert owners == ["alice"]
