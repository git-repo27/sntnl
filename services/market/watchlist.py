"""Owner-scoped persisted watchlists for market symbols.

The on-disk format mirrors the repository's per-user preferences store::

    {"_users": {"alice": ["SPY", "QQQ"]}}

Older releases wrote one global list (or ``{"symbols": [...]}``) to the same
file.  That legacy value is migrated lazily to the first configured admin (or
the first configured user when no admin flag exists), so it is preserved
without becoming visible to every account.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any, List, Optional

from core.atomic_io import atomic_write_json
from src.constants import AUTH_FILE as _AUTH_FILE
from src.constants import DATA_DIR

WATCHLIST_FILE = Path(DATA_DIR) / "watchlist.json"
AUTH_FILE = Path(_AUTH_FILE)
DEFAULT_WATCHLIST = ["SPY", "QQQ", "KRAKEN:XBTUSD"]
MAX_WATCHLIST_SYMBOLS = 12
_SYMBOL_RE = re.compile(r"^[A-Z0-9.^=:-]{1,20}$")
_USERS_KEY = "_users"
_WATCHLIST_LOCK = threading.RLock()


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


def _normalize_owner(owner: Optional[str]) -> str:
    return str(owner or "").strip().lower()


def _primary_owner() -> str:
    """Return the first configured admin, falling back to the first user."""
    try:
        parsed = json.loads(AUTH_FILE.read_text(encoding="utf-8"))
        users = parsed.get("users") if isinstance(parsed, dict) else None
        if not isinstance(users, dict) or not users:
            return ""
        for username, details in users.items():
            if isinstance(details, dict) and details.get("is_admin") is True:
                return _normalize_owner(username)
        return _normalize_owner(next(iter(users)))
    except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError):
        return ""


def _read_payload() -> Any:
    try:
        return json.loads(WATCHLIST_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None


def _symbols_from_value(value: Any) -> Optional[List[str]]:
    if isinstance(value, dict):
        value = value.get("symbols")
    if not isinstance(value, list):
        return None
    try:
        normalized = _normalize_symbols(value)
    except ValueError:
        return None
    if not normalized:
        return None
    return normalized[:MAX_WATCHLIST_SYMBOLS]


def _owner_value(users: dict[str, Any], owner: str) -> Any:
    """Find an owner entry while tolerating pre-normalization key casing."""
    if owner in users:
        return users[owner]
    for key, value in users.items():
        if _normalize_owner(key) == owner:
            return value
    return None


def _legacy_symbols(payload: Any) -> Optional[List[str]]:
    if isinstance(payload, list):
        return _symbols_from_value(payload)
    if isinstance(payload, dict) and _USERS_KEY not in payload:
        return _symbols_from_value(payload)
    return None


def _migration_owner(requested_owner: str) -> str:
    # Configured multi-user installs always assign legacy state to the primary
    # account.  Before setup (or with auth disabled), the first actual caller
    # becomes the owner; an empty key preserves the historical local mode.
    return _primary_owner() or requested_owner


def _migrate_legacy(payload: Any, requested_owner: str) -> Optional[dict[str, Any]]:
    symbols = _legacy_symbols(payload)
    if symbols is None:
        return None
    migrated = {_USERS_KEY: {_migration_owner(requested_owner): symbols}}
    WATCHLIST_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(str(WATCHLIST_FILE), migrated, indent=2)
    return migrated


def _load_users(payload: Any, requested_owner: str) -> Optional[dict[str, Any]]:
    if isinstance(payload, dict) and isinstance(payload.get(_USERS_KEY), dict):
        return payload[_USERS_KEY]
    migrated = _migrate_legacy(payload, requested_owner)
    if migrated is None:
        return None
    return migrated[_USERS_KEY]


def _claim_local_watchlist(users: dict[str, Any], requested_owner: str) -> dict[str, Any]:
    """Move auth-disabled legacy state to the first eligible real owner.

    A legacy read before first-run setup is stored under the empty owner key.
    Once auth is configured, only the primary owner may claim that value. If
    there is still no auth config, the first named caller becomes its owner.
    """
    if not requested_owner or "" not in users:
        return users
    primary = _primary_owner()
    if primary and requested_owner != primary:
        return users

    claimed = dict(users)
    local_value = claimed.pop("")
    claimed.setdefault(requested_owner, local_value)
    atomic_write_json(str(WATCHLIST_FILE), {_USERS_KEY: claimed}, indent=2)
    return claimed


def get_watchlist(owner: Optional[str] = None) -> List[str]:
    """Return ``owner``'s persisted watchlist, or the built-in defaults."""
    requested_owner = _normalize_owner(owner)
    with _WATCHLIST_LOCK:
        users = _load_users(_read_payload(), requested_owner)
        if not users:
            return DEFAULT_WATCHLIST.copy()
        users = _claim_local_watchlist(users, requested_owner or _primary_owner())

        if requested_owner:
            value = _owner_value(users, requested_owner)
        else:
            # Auth-disabled/local callers have no username.  Match the prefs
            # store's backward-compatible behavior by selecting the primary
            # user's entry, then the first entry if no auth config is present.
            primary = _primary_owner()
            value = _owner_value(users, primary) if primary else next(iter(users.values()), None)

        symbols = _symbols_from_value(value)
        return symbols if symbols is not None else DEFAULT_WATCHLIST.copy()


def set_watchlist(symbols: List[str], owner: Optional[str] = None) -> List[str]:
    """Validate and persist a watchlist for one owner without changing others."""
    if not isinstance(symbols, list):
        raise ValueError("symbols must be a list")
    if len(symbols) > MAX_WATCHLIST_SYMBOLS:
        raise ValueError(f"Maximum of {MAX_WATCHLIST_SYMBOLS} symbols allowed")

    normalized = _normalize_symbols(symbols)
    if len(normalized) > MAX_WATCHLIST_SYMBOLS:
        raise ValueError(f"Maximum of {MAX_WATCHLIST_SYMBOLS} symbols allowed")

    requested_owner = _normalize_owner(owner)
    with _WATCHLIST_LOCK:
        payload = _read_payload()
        users = _load_users(payload, requested_owner)
        if users is None:
            users = {}
        else:
            # Copy before mutation so the persisted object is always a clean
            # snapshot even when a test double returns a shared mapping.
            users = dict(users)
        owner_key = requested_owner or _primary_owner()
        users = _claim_local_watchlist(users, owner_key)
        users[owner_key] = normalized
        WATCHLIST_FILE.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(str(WATCHLIST_FILE), {_USERS_KEY: users}, indent=2)
    return normalized


def rename_watchlist_owner(old_owner: str, new_owner: str) -> bool:
    """Move one persisted owner entry during an authenticated user rename.

    This helper intentionally does not assign a legacy flat watchlist. The
    route calls it only after the SQL owner migration succeeds; a still-flat
    legacy file will be assigned correctly on its next normal read using the
    already-renamed auth configuration.
    """
    old_key = _normalize_owner(old_owner)
    new_key = _normalize_owner(new_owner)
    if not old_key or not new_key or old_key == new_key:
        return False

    with _WATCHLIST_LOCK:
        payload = _read_payload()
        if not isinstance(payload, dict) or not isinstance(payload.get(_USERS_KEY), dict):
            return False
        users = dict(payload[_USERS_KEY])
        stored_old_key = old_key if old_key in users else next(
            (key for key in users if _normalize_owner(key) == old_key),
            None,
        )
        if stored_old_key is None:
            return False

        value = users[stored_old_key]
        # A stale entry for a previously deleted account must not be inherited
        # when the auth layer has confirmed that this username is available.
        for key in list(users):
            if _normalize_owner(key) in {old_key, new_key}:
                users.pop(key)
        users[new_key] = value
        atomic_write_json(str(WATCHLIST_FILE), {_USERS_KEY: users}, indent=2)
        return True
