"""Anthropic (Claude) subscription auth helpers.

Parity with the ChatGPT-subscription provider, but instead of running its own
OAuth device flow, this provider **reuses the Claude login already present on the
host** — the ``ant`` CLI profile (preferred: official refresh) or, failing that,
the Claude Code credential store. A fresh subscription bearer is resolved at
request time and **never persisted**; requests carry it as
``Authorization: Bearer …`` plus ``anthropic-beta: oauth-2025-04-20`` (an OAuth
subscription token must NOT be sent as ``x-api-key``).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional

import httpx
from fastapi import HTTPException

ANTHROPIC_SUBSCRIPTION_PROVIDER = "anthropic-subscription"
DEFAULT_ANTHROPIC_SUBSCRIPTION_BASE_URL = (
    os.getenv("ANTHROPIC_SUBSCRIPTION_BASE_URL", "").strip().rstrip("/")
    or "https://api.anthropic.com"
)
# OAuth subscription tokens must go out as Bearer + this beta header.
ANTHROPIC_OAUTH_BETA = "oauth-2025-04-20"
# Anthropic serves subscription (OAuth) bearers only to Claude-Code-shaped
# requests: premium models return a bare 429 rate_limit_error (no rate-limit
# headers) unless `system` is a block LIST whose FIRST block is exactly this
# string. String-concatenated or non-first placement is rejected. Haiku is
# exempt. Verified empirically 2026-07-06 against /v1/messages.
ANTHROPIC_OAUTH_IDENTITY = "You are Claude Code, Anthropic's official CLI for Claude."
ANTHROPIC_VERSION = "2023-06-01"
# Claude Code's on-disk OAuth credential store.
CLAUDE_CODE_CREDENTIALS_PATH = Path(
    os.getenv("CLAUDE_CODE_CREDENTIALS", str(Path.home() / ".claude" / ".credentials.json"))
)


class AnthropicSubscriptionError(RuntimeError):
    """Base error for Anthropic subscription provider failures."""


class AnthropicSubscriptionReauthRequired(AnthropicSubscriptionError):
    """No usable local Claude login (missing, logged out, or expired beyond refresh)."""


class AnthropicSubscriptionAuthNotFound(AnthropicSubscriptionError):
    """No matching owner-scoped auth session exists."""


_REAUTH_HINT = (
    "No usable Claude login found on this machine. Sign in on the SNTNL host with "
    "`ant auth login` (recommended), or refresh your Claude Code login, then reconnect."
)


def is_oauth_token(token: Optional[str]) -> bool:
    """True if ``token`` looks like an Anthropic OAuth subscription token.

    OAuth access tokens are prefixed ``sk-ant-oat`` (vs API keys' ``sk-ant-api``)
    or are JWTs (``eyJ…``). Used to decide Bearer + oauth beta vs ``x-api-key``.
    """
    t = (token or "").strip()
    return t.startswith("sk-ant-oat") or t.startswith("eyJ")


# ── Local login sources ──────────────────────────────────────────────────────

def _ant_token() -> Optional[str]:
    """Fresh access token from the `ant` CLI profile (auto-refreshing), or None."""
    if not shutil.which("ant"):
        return None
    try:
        proc = subprocess.run(
            ["ant", "auth", "print-credentials", "--access-token"],
            capture_output=True, text=True, timeout=20,
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    token = (proc.stdout or "").strip()
    return token or None


def _claude_code_token() -> Optional[str]:
    """Current, unexpired access token from the Claude Code credential store, or None.

    We do not attempt an OAuth refresh here (that needs Anthropic's private client
    internals, which we will not fabricate). Claude Code keeps this token fresh as
    it is used; an expired token yields a clear reauth message instead.
    """
    path = CLAUDE_CODE_CREDENTIALS_PATH
    try:
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    oauth = data.get("claudeAiOauth") if isinstance(data.get("claudeAiOauth"), dict) else data
    token = oauth.get("accessToken") or oauth.get("access_token")
    if not isinstance(token, str) or not token.strip():
        return None
    expires_at = oauth.get("expiresAt") or oauth.get("expires_at")
    if isinstance(expires_at, (int, float)) and expires_at > 0:
        # Claude Code stores milliseconds since epoch; treat 10-digit values as seconds.
        exp_ms = float(expires_at) if float(expires_at) > 1e12 else float(expires_at) * 1000.0
        if exp_ms <= time.time() * 1000.0:
            return None  # expired — cannot refresh without private client internals
    return token.strip()


def local_login_available() -> bool:
    """Non-secret check: is a local Claude login source present at all?"""
    if shutil.which("ant"):
        return True
    try:
        return CLAUDE_CODE_CREDENTIALS_PATH.is_file()
    except Exception:
        return False


def resolve_access_token() -> str:
    """Return a fresh subscription bearer from the local Claude login.

    Order: `ant` CLI (official refresh) → Claude Code credential store. Never
    persisted. Raises :class:`AnthropicSubscriptionReauthRequired` if neither
    yields a usable token.
    """
    token = _ant_token() or _claude_code_token()
    if not token:
        raise AnthropicSubscriptionReauthRequired(_REAUTH_HINT)
    return token


# ── HTTP helpers ─────────────────────────────────────────────────────────────

def apply_oauth_identity(payload: Dict[str, Any], headers: Dict[str, str]) -> Dict[str, Any]:
    """Prepend the Claude Code identity system block when auth is an OAuth bearer.

    No-op for API keys and non-Anthropic auth. Idempotent: an already-first
    identity block is not duplicated. A plain-string ``system`` is converted to
    the block-list form the gate requires.
    """
    auth = str(headers.get("Authorization") or "")
    if not (auth.startswith("Bearer ") and is_oauth_token(auth[len("Bearer "):])):
        return payload
    system = payload.get("system")
    if isinstance(system, str):
        system = [{"type": "text", "text": system}] if system.strip() else []
    elif not isinstance(system, list):
        system = []
    first = system[0] if system else None
    if not (isinstance(first, dict) and first.get("text") == ANTHROPIC_OAUTH_IDENTITY):
        system = [{"type": "text", "text": ANTHROPIC_OAUTH_IDENTITY}, *system]
    payload["system"] = system
    return payload


def anthropic_subscription_headers(access_token: Optional[str]) -> Dict[str, str]:
    headers = {
        "anthropic-version": ANTHROPIC_VERSION,
        "anthropic-beta": ANTHROPIC_OAUTH_BETA,
    }
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    return headers


def fetch_available_models(access_token: str, timeout: float = 10.0) -> list[str]:
    """Discover models via Anthropic /v1/models; fall back to the known list."""
    models: list[str] = []
    if access_token:
        try:
            resp = httpx.get(
                f"{DEFAULT_ANTHROPIC_SUBSCRIPTION_BASE_URL}/v1/models?limit=100",
                headers=anthropic_subscription_headers(access_token),
                timeout=timeout,
            )
            if resp.status_code == 200:
                data = resp.json()
                entries = data.get("data", []) if isinstance(data, dict) else []
                for item in entries:
                    if isinstance(item, dict) and isinstance(item.get("id"), str):
                        models.append(item["id"])
        except Exception:
            models = []
    if not models:
        try:
            from src.llm_core import ANTHROPIC_MODELS
            models = list(ANTHROPIC_MODELS)
        except Exception:
            models = []
    return models


# ── Runtime credential resolution (called by endpoint_resolver) ──────────────

def resolve_runtime_credentials(auth_id: str, owner: Optional[str] = None) -> Dict[str, Any]:
    """Resolve a stored anthropic-subscription auth session to runtime creds.

    Tokens are NOT stored on the row — they are minted live from the local Claude
    login. The row only records that the provider is connected + its base URL.
    """
    from core.database import ProviderAuthSession, SessionLocal

    db = SessionLocal()
    try:
        q = db.query(ProviderAuthSession).filter(
            ProviderAuthSession.id == auth_id,
            ProviderAuthSession.provider == ANTHROPIC_SUBSCRIPTION_PROVIDER,
        )
        if owner:
            q = q.filter(ProviderAuthSession.owner == owner)
        row = q.first()
        if row is None:
            raise AnthropicSubscriptionAuthNotFound(
                "Anthropic subscription credentials were not found for this user."
            )
        base = (row.base_url or DEFAULT_ANTHROPIC_SUBSCRIPTION_BASE_URL).rstrip("/")
    finally:
        db.close()

    return {
        "provider": ANTHROPIC_SUBSCRIPTION_PROVIDER,
        "base_url": base,
        "api_key": resolve_access_token(),  # live, never persisted
        "auth_mode": ANTHROPIC_SUBSCRIPTION_PROVIDER,
    }


def to_http_exception(exc: Exception) -> HTTPException:
    if isinstance(exc, (AnthropicSubscriptionReauthRequired, AnthropicSubscriptionAuthNotFound)):
        return HTTPException(401, str(exc))
    return HTTPException(502, str(exc))
