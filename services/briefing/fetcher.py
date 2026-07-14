"""RSS/Atom fetching with SSRF validation and timeout-bounded network calls."""

from __future__ import annotations

import logging
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse

try:  # Optional only; tests and runtime must work without it.
    import feedparser  # type: ignore
except ImportError:  # pragma: no cover - depends on local venv contents
    feedparser = None

from .security import sanitize_log, validate_url
from .store import article_id

logger = logging.getLogger(__name__)

FEED_TIMEOUT = 15
USER_AGENT = "sntnl-briefing/1.0"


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


def _fetch_bytes(url: str, *, timeout: int = FEED_TIMEOUT) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Connection": "close"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:  # noqa: S310 - URL prevalidated.
        return response.read(2_000_000)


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
