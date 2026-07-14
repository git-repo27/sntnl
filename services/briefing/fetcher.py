"""RSS/Atom fetching with SSRF validation and timeout-bounded network calls."""

from __future__ import annotations

import ipaddress
import logging
import re
import ssl
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urljoin, urlparse

import httpcore
import httpx

try:  # Optional only; tests and runtime must work without it.
    import feedparser  # type: ignore
except ImportError:  # pragma: no cover - depends on local venv contents
    feedparser = None

from .security import resolve_public_ips, sanitize_log, validate_url
from .store import article_id

logger = logging.getLogger(__name__)

FEED_TIMEOUT = 15
FEED_MAX_BYTES = 2_000_000
MAX_FEED_REDIRECTS = 5
USER_AGENT = "sntnl-briefing/1.0"
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class _PinnedBackend(httpcore.NetworkBackend):
    """Route TCP connections to one SSRF-approved address.

    The original request URL remains unchanged, so httpcore still derives the
    Host header and TLS server name from the feed hostname. Only the socket
    destination is replaced with the already-validated address.
    """

    def __init__(self, ip: ipaddress.IPv4Address | ipaddress.IPv6Address):
        self._ip = str(ip)
        self._real = httpcore.SyncBackend()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options=None,
    ):
        return self._real.connect_tcp(
            self._ip, port, timeout, local_address, socket_options
        )

    def connect_unix_socket(self, path, timeout=None, socket_options=None):
        return self._real.connect_unix_socket(path, timeout, socket_options)

    def sleep(self, seconds: float) -> None:
        return self._real.sleep(seconds)


_HTTPCORE_TO_HTTPX_EXC = {
    httpcore.ConnectError: httpx.ConnectError,
    httpcore.ConnectTimeout: httpx.ConnectTimeout,
    httpcore.LocalProtocolError: httpx.LocalProtocolError,
    httpcore.NetworkError: httpx.NetworkError,
    httpcore.PoolTimeout: httpx.PoolTimeout,
    httpcore.ProtocolError: httpx.ProtocolError,
    httpcore.ProxyError: httpx.ProxyError,
    httpcore.ReadError: httpx.ReadError,
    httpcore.ReadTimeout: httpx.ReadTimeout,
    httpcore.RemoteProtocolError: httpx.RemoteProtocolError,
    httpcore.TimeoutException: httpx.TimeoutException,
    httpcore.UnsupportedProtocol: httpx.UnsupportedProtocol,
    httpcore.WriteError: httpx.WriteError,
    httpcore.WriteTimeout: httpx.WriteTimeout,
}


class _PinnedTransport(httpx.BaseTransport):
    """HTTP/1.1 transport whose TCP backend is pinned to a validated IP."""

    def __init__(
        self,
        ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
        *,
        max_bytes: int = FEED_MAX_BYTES,
    ):
        self._max_bytes = max_bytes
        self._pool = httpcore.ConnectionPool(
            ssl_context=ssl.create_default_context(),
            http1=True,
            http2=False,
            network_backend=_PinnedBackend(ip),
        )

    def __enter__(self):
        self._pool.__enter__()
        return self

    def __exit__(self, exc_type=None, exc_value=None, traceback=None) -> None:
        self._pool.__exit__(exc_type, exc_value, traceback)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        core_request = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        try:
            core_response = self._pool.handle_request(core_request)
            try:
                chunks: list[bytes] = []
                remaining = self._max_bytes
                if core_response.status not in _REDIRECT_STATUSES:
                    for chunk in core_response.iter_stream():
                        if remaining <= 0:
                            break
                        chunks.append(chunk[:remaining])
                        remaining -= len(chunks[-1])
                content = b"".join(chunks)
            finally:
                core_response.close()
        except Exception as exc:
            mapped = _HTTPCORE_TO_HTTPX_EXC.get(type(exc))
            if mapped is not None:
                raise mapped(str(exc)) from exc
            raise

        return httpx.Response(
            status_code=core_response.status,
            headers=core_response.headers,
            content=content,
            extensions=core_response.extensions,
        )

    def close(self) -> None:
        self._pool.close()


def _strip_html(text: object, *, limit: int = 4000) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", str(text or ""))
    return re.sub(r"\s+", " ", cleaned).strip()[:limit]


def _parse_date(value: object) -> datetime | None:
    if not value:
        return None
    raw = str(value).strip()
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        normalized = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _fetch_bytes(
    url: str,
    *,
    timeout: int = FEED_TIMEOUT,
    max_redirects: int = MAX_FEED_REDIRECTS,
) -> bytes:
    """Fetch a feed with DNS pinning and validation at every redirect hop."""

    current = url
    for hop in range(max_redirects + 1):
        pinned_ips = resolve_public_ips(
            current,
            context=f"feed hop {hop + 1}",
            require_https=True,
        )
        with httpx.Client(
            headers={
                "User-Agent": USER_AGENT,
                "Connection": "close",
                "Accept-Encoding": "identity",
            },
            timeout=timeout,
            follow_redirects=False,
            transport=_PinnedTransport(pinned_ips[0]),
        ) as client:
            response = client.get(current)

        if response.status_code in _REDIRECT_STATUSES:
            location = response.headers.get("location")
            if not location:
                raise ValueError("Feed redirect did not include a Location header")
            current = urljoin(str(response.url), location)
            continue

        response.raise_for_status()
        return response.content

    raise ValueError("Too many feed redirects")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _first_text(element: ET.Element, names: tuple[str, ...]) -> str:
    for child in element.iter():
        if child is element:
            continue
        if _local_name(child.tag) in names and child.text:
            return child.text
    return ""


def _entry_link(element: ET.Element) -> str:
    for child in element.iter():
        if child is element:
            continue
        if _local_name(child.tag) != "link":
            continue
        href = child.attrib.get("href")
        if href:
            return href
        if child.text:
            return child.text
    return ""


def _parse_xml_feed(raw: bytes, *, feed_url: str, source: str) -> list[dict[str, Any]]:
    root = ET.fromstring(raw)
    root_name = _local_name(root.tag)
    entries: list[ET.Element]
    is_atom = root_name == "feed"
    if is_atom:
        entries = [child for child in root if _local_name(child.tag) == "entry"]
    else:
        entries = [child for child in root.iter() if _local_name(child.tag) == "item"]

    parsed: list[dict[str, Any]] = []
    for entry in entries:
        title = _first_text(entry, ("title",)) or "Untitled"
        link = _entry_link(entry)
        pub = (
            _first_text(entry, ("published", "updated", "pubDate", "date"))
            or datetime.now(timezone.utc).isoformat()
        )
        content = _first_text(entry, ("encoded", "content", "summary", "description"))
        parsed.append(
            {
                "title": title[:500],
                "link": link[:2000],
                "published": pub,
                "summary": content,
                "source": source or urlparse(feed_url).hostname or feed_url,
            }
        )
    return parsed


def _parse_with_feedparser(raw: bytes, *, feed_url: str, source: str) -> list[dict[str, Any]]:
    parsed = feedparser.parse(raw)  # type: ignore[union-attr]
    if getattr(parsed, "bozo", False) and not getattr(parsed, "entries", []):
        raise ValueError(str(getattr(parsed, "bozo_exception", "failed to parse feed")))
    rows: list[dict[str, Any]] = []
    for entry in parsed.entries:
        published = None
        if getattr(entry, "published_parsed", None):
            published = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc).isoformat()
        elif getattr(entry, "updated_parsed", None):
            published = datetime(*entry.updated_parsed[:6], tzinfo=timezone.utc).isoformat()
        content = ""
        if getattr(entry, "content", None):
            content = entry.content[0].get("value", "")
        elif hasattr(entry, "summary"):
            content = entry.get("summary", "")
        rows.append(
            {
                "title": str(entry.get("title", "Untitled"))[:500],
                "link": str(entry.get("link", ""))[:2000],
                "published": published or datetime.now(timezone.utc).isoformat(),
                "summary": content,
                "source": source or str(getattr(parsed.feed, "title", "") or urlparse(feed_url).hostname or feed_url),
            }
        )
    return rows


def _source_name(url: str) -> str:
    host = urlparse(url).hostname or url
    return host.removeprefix("www.")


def fetch_feeds(
    config: dict[str, Any],
    *,
    lookback_hours: int = 24,
    per_feed_timeout: int = FEED_TIMEOUT,
) -> list[dict[str, Any]]:
    """Fetch configured feeds and return normalized article dictionaries."""

    cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
    max_per = int(config.get("max_articles_per_category", 12))
    articles: list[dict[str, Any]] = []

    for category, category_cfg in (config.get("categories") or {}).items():
        for feed_url in category_cfg.get("feeds", []):
            source = _source_name(feed_url)
            if not validate_url(feed_url, context=f"feed {source}", require_https=True):
                logger.warning("Skipping blocked feed: %s", sanitize_log(source))
                continue
            logger.info("Fetching [%s] %s", sanitize_log(category), sanitize_log(source))
            try:
                raw = _fetch_bytes(feed_url, timeout=per_feed_timeout)
                if feedparser is not None:
                    entries = _parse_with_feedparser(raw, feed_url=feed_url, source=source)
                else:
                    entries = _parse_xml_feed(raw, feed_url=feed_url, source=source)
            except Exception as exc:
                logger.warning("Feed fetch failed for %s: %s", sanitize_log(source), sanitize_log(exc))
                continue

            count = 0
            for entry in entries:
                pub_dt = _parse_date(entry.get("published")) or datetime.now(timezone.utc)
                if pub_dt < cutoff:
                    continue
                link = str(entry.get("link") or "")[:2000]
                if link and not validate_url(link, context=f"article link in {source}"):
                    link = ""
                title = str(entry.get("title") or "Untitled")[:500]
                summary = _strip_html(entry.get("summary"), limit=4000)
                articles.append(
                    {
                        "id": article_id(link, title),
                        "title": title,
                        "url": link,
                        "source": source,
                        "category": str(category),
                        "published": pub_dt.isoformat(),
                        "fetched": datetime.now(timezone.utc).isoformat(),
                        "summary": summary,
                        "full_text": summary,
                        "tags": [],
                        "watchlist_hits": [],
                        "alert_level": "none",
                        "relevance_score": 0,
                        "include_in_brief": False,
                    }
                )
                count += 1
                if count >= max_per:
                    break
    return articles
