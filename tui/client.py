from __future__ import annotations

import os
import stat
import sys
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

import httpx


DEFAULT_BASE_URL = "http://127.0.0.1:7000"
AUTH_GUIDANCE = "create an API token with the sntnl_tui profile in classic settings"


class ConnectionStatus(Enum):
    LIVE = "LIVE"
    OFFLINE = "OFFLINE"
    AUTH_NEEDED = "AUTH NEEDED"


@dataclass
class FetchResult:
    status: ConnectionStatus
    data: dict[str, Any] | None
    latency_ms: float
    message: str = ""
    retry_after_s: float = 0.0


def default_token_path() -> Path:
    return Path.home() / ".config" / "sntnl" / "token"


def load_token(
    *,
    environ: Mapping[str, str] | None = None,
    token_path: Path | None = None,
) -> str | None:
    env = environ or os.environ
    env_token = (env.get("SNTNL_TOKEN") or "").strip()
    if env_token:
        return env_token

    path = token_path or default_token_path()
    try:
        if not path.exists():
            return None
        mode = path.stat().st_mode
        if mode & (stat.S_IRGRP | stat.S_IROTH):
            print(
                f"warning: {path} is group/world-readable; restrict it to 0600",
                file=sys.stderr,
            )
        token = path.read_text(encoding="utf-8").strip()
        return token or None
    except OSError as exc:
        print(f"warning: could not read S.N.T.N.L token file {path}: {exc}", file=sys.stderr)
        return None


class SntnlClient:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        token: str | None = None,
        token_path: Path | None = None,
        transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
        timeout_s: float = 3.0,
    ):
        self.base_url = (base_url or os.getenv("SNTNL_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.token = token if token is not None else load_token(token_path=token_path)
        self.transport = transport
        self.timeout = httpx.Timeout(timeout_s)
        self.retry_after_s = 0.0
        self._offline_attempts = 0

    def _headers(self) -> dict[str, str]:
        if not self.token:
            return {}
        return {"Authorization": f"Bearer {self.token}"}

    def _mark_live(self) -> float:
        self._offline_attempts = 0
        self.retry_after_s = 0.0
        return self.retry_after_s

    def _mark_offline(self) -> float:
        self._offline_attempts += 1
        self.retry_after_s = min(30.0, 1.5 * (2 ** (self._offline_attempts - 1)))
        return self.retry_after_s

    async def request_json(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
    ) -> FetchResult:
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                headers=self._headers(),
                timeout=self.timeout,
                transport=self.transport,
                follow_redirects=False,
            ) as client:
                response = await client.request(method, path, params=params)
        except httpx.TransportError as exc:
            latency_ms = (time.perf_counter() - started) * 1000.0
            retry_after_s = self._mark_offline()
            return FetchResult(
                status=ConnectionStatus.OFFLINE,
                data=None,
                latency_ms=latency_ms,
                message=str(exc),
                retry_after_s=retry_after_s,
            )

        latency_ms = (time.perf_counter() - started) * 1000.0
        if response.status_code in (401, 403):
            self._mark_live()
            return FetchResult(
                status=ConnectionStatus.AUTH_NEEDED,
                data=None,
                latency_ms=latency_ms,
                message=AUTH_GUIDANCE,
            )
        if response.status_code >= 400:
            retry_after_s = self._mark_offline()
            return FetchResult(
                status=ConnectionStatus.OFFLINE,
                data=None,
                latency_ms=latency_ms,
                message=f"HTTP {response.status_code}",
                retry_after_s=retry_after_s,
            )

        self._mark_live()
        try:
            data = response.json()
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        return FetchResult(
            status=ConnectionStatus.LIVE,
            data=data,
            latency_ms=latency_ms,
        )

    async def get_snapshot(self) -> FetchResult:
        return await self.request_json("GET", "/api/monitoring/snapshot")

    async def get_state(self) -> FetchResult:
        return await self.request_json("GET", "/api/sntnl/state")

    async def get_intents(self) -> FetchResult:
        return await self.request_json("GET", "/api/sntnl/intents")

    async def search_brain(self, query: str) -> FetchResult:
        return await self.request_json("GET", "/api/sntnl/brain/search", params={"q": query})

    async def get_market_quotes(self) -> FetchResult:
        return await self.request_json("GET", "/api/market/quotes")

    async def run_brief(self) -> FetchResult:
        return await self.request_json("POST", "/api/sntnl/brief/run")
