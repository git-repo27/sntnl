"""Persisted watchlist state for market symbols.

The list is intentionally tiny and validated with a strict whitelist for symbols.
"""

import json
import re
from pathlib import Path
from typing import List

from core.atomic_io import atomic_write_json
from src.constants import DATA_DIR

WATCHLIST_FILE = Path(DATA_DIR) / "watchlist.json"
DEFAULT_WATCHLIST = ["SPY", "QQQ", "KRAKEN:XBTUSD"]
MAX_WATCHLIST_SYMBOLS = 12
_SYMBOL_RE = re.compile(r"^[A-Z0-9.^=:-]{1,20}$")


def _normalize_symbol(value: str) -> str:
    return value.strip().upper()


def _validate_symbol(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Each symbol must be a string")
    normalized = _normalize_symbol(value)
    if not _SYMBOL_RE.fullmatch(normalized):
        raise ValueError(f"Invalid symbol: {value!r}")
    return normalized


def _normalize_symbols(symbols: List[str]) -> List[str]:
    seen = set()
    output: List[str] = []
    for symbol in symbols:
        normalized = _validate_symbol(symbol)
        if normalized in seen:
            continue
        seen.add(normalized)
        output.append(normalized)
    return output


def _load_payload() -> List[str]:
    try:
        raw = WATCHLIST_FILE.read_text(encoding="utf-8")
        parsed = json.loads(raw)
    except (FileNotFoundError, json.JSONDecodeError):
        return DEFAULT_WATCHLIST.copy()

    if isinstance(parsed, list):
        values = parsed
    elif isinstance(parsed, dict):
        values = parsed.get("symbols")
    else:
        return DEFAULT_WATCHLIST.copy()

    if not isinstance(values, list):
        return DEFAULT_WATCHLIST.copy()

    try:
        normalized = _normalize_symbols(values)
    except ValueError:
        return DEFAULT_WATCHLIST.copy()

    if not normalized:
        return DEFAULT_WATCHLIST.copy()

    return normalized[:MAX_WATCHLIST_SYMBOLS]


def get_watchlist() -> List[str]:
    """Return the persisted watchlist if valid, else defaults."""
    return _load_payload()


def set_watchlist(symbols: List[str]) -> List[str]:
    """Validate and persist a watchlist."""
    if not isinstance(symbols, list):
        raise ValueError("symbols must be a list")
    if len(symbols) > MAX_WATCHLIST_SYMBOLS:
        raise ValueError(f"Maximum of {MAX_WATCHLIST_SYMBOLS} symbols allowed")

    normalized = _normalize_symbols(symbols)
    if len(normalized) > MAX_WATCHLIST_SYMBOLS:
        raise ValueError(f"Maximum of {MAX_WATCHLIST_SYMBOLS} symbols allowed")

    WATCHLIST_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(str(WATCHLIST_FILE), normalized, indent=2)
    return normalized
