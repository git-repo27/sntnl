"""Deterministic daily market brief (Jarvis feature 2, briefs half).

Compiles the operator's watchlist into a tight markdown brief — last
close, day move, 5-session move, range position — computed from the
market providers' own bar data. No LLM anywhere: this is the analysis
floor that always works; the AM REPORT intent adds narrative synthesis
whenever a model is plugged in. The brief lands as a note
(source="market-brief"), so it shows in the Second Brain trail and is
searchable like everything else.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

BRIEF_SOURCE = "market-brief"
BRIEF_RANGE = "5d"
BRIEF_INTERVAL = "1d"


def _pct(new: Optional[float], old: Optional[float]) -> Optional[float]:
    if new is None or old in (None, 0):
        return None
    return round((new - old) / old * 100, 2)


def _fmt_pct(value: Optional[float]) -> str:
    if value is None:
        return "n/a"
    arrow = "▲" if value > 0 else ("▼" if value < 0 else "→")
    return f"{arrow} {value:+.2f}%"


def summarize_bars(symbol: str, bars: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Reduce a bar list (MarketBar.as_dict rows — close lives in "c") to
    brief numbers."""
    closes = [b.get("c") for b in bars if b.get("c") is not None]
    if not closes:
        return None
    last = closes[-1]
    prev = closes[-2] if len(closes) > 1 else None
    first = closes[0]
    low, high = min(closes), max(closes)
    range_pos = None
    if high != low:
        range_pos = round((last - low) / (high - low) * 100)
    return {
        "symbol": symbol,
        "last": last,
        "day_pct": _pct(last, prev),
        "week_pct": _pct(last, first),
        "range_pos": range_pos,
    }


def render_brief(rows: List[Dict[str, Any]], errors: List[str], now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    lines = [f"# MARKET BRIEF · {now.strftime('%Y-%m-%d')}", ""]
    if rows:
        movers = sorted(
            (r for r in rows if r.get("day_pct") is not None),
            key=lambda r: abs(r["day_pct"]),
            reverse=True,
        )
        if movers:
            lines.append(
                f"**Top mover:** {movers[0]['symbol']} {_fmt_pct(movers[0]['day_pct'])}"
            )
            lines.append("")
        for r in rows:
            pos = f" · {r['range_pos']}% of 5d range" if r.get("range_pos") is not None else ""
            lines.append(
                f"- **{r['symbol']}** {r['last']:g} · day {_fmt_pct(r['day_pct'])}"
                f" · 5d {_fmt_pct(r['week_pct'])}{pos}"
            )
    else:
        lines.append("_No watchlist data reachable._")
    if errors:
        lines.append("")
        lines.append(f"_Unreachable: {', '.join(errors)}_")
    lines.append("")
    # Caption must read correctly both standalone and as the lead section of
    # the composed RSS brief (where narrative sections follow it).
    lines.append("_Deterministic market data — provider numbers, no model._")
    return "\n".join(lines)


async def build_daily_brief(owner: Optional[str] = None) -> str:
    """Fetch one owner's watchlist and render the brief markdown."""
    from services.market.watchlist import get_watchlist
    from services.market import providers

    rows: List[Dict[str, Any]] = []
    errors: List[str] = []
    for symbol in get_watchlist(owner):
        try:
            payload = await providers.fetch(symbol, range_=BRIEF_RANGE, interval=BRIEF_INTERVAL)
            summary = summarize_bars(symbol, payload.get("bars") or [])
            if summary:
                rows.append(summary)
            else:
                errors.append(symbol)
        except Exception as e:
            logger.warning("brief fetch failed for %s: %s", symbol, e)
            errors.append(symbol)
    return render_brief(rows, errors)


def publish_brief(owner: Optional[str], content: str) -> str:
    """Store the brief as a note so it reaches the Second Brain. Returns id."""
    import json as _json
    import uuid
    from core.database import Note, SessionLocal

    title = content.splitlines()[0].lstrip("# ").strip() if content else "MARKET BRIEF"
    db = SessionLocal()
    try:
        note = Note(
            id=str(uuid.uuid4()),
            owner=owner,
            title=title,
            content=content,
            items=None,
            note_type="note",
            source=BRIEF_SOURCE,
            repeat="none",
            sort_order=0,
        )
        db.add(note)
        db.commit()
        return note.id
    finally:
        db.close()
