"""Optional full-text extraction, with RSS summary fallback."""

from __future__ import annotations

import logging
import re
import urllib.request
from typing import Any

try:
    import trafilatura  # type: ignore
except ImportError:  # pragma: no cover - depends on local venv contents
    trafilatura = None

try:
    from newspaper import Article as NewsArticle  # type: ignore
except ImportError:  # pragma: no cover - depends on local venv contents
    NewsArticle = None

from .security import validate_url

logger = logging.getLogger(__name__)

ARTICLE_FETCH_TIMEOUT = 15


def _clean_summary(text: object) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", str(text or ""))
    return re.sub(r"\s+", " ", cleaned).strip()[:4000]


def extract_full_text(article: dict[str, Any], *, timeout: int = ARTICLE_FETCH_TIMEOUT) -> dict[str, Any]:
    """Return article with best available text, never requiring optional deps."""

    article["full_text"] = _clean_summary(article.get("full_text") or article.get("summary", ""))
    url = article.get("url") or ""
    if not url or len(article.get("full_text", "")) > 500:
        return article
    if not validate_url(str(url), context="article fetch"):
        return article

    if trafilatura is not None:
        try:
            req = urllib.request.Request(str(url), headers={"User-Agent": "sntnl-briefing/1.0", "Connection": "close"})
            with urllib.request.urlopen(req, timeout=timeout) as response:  # noqa: S310 - URL prevalidated.
                downloaded = response.read(2_000_000).decode("utf-8", errors="replace")
            text = trafilatura.extract(downloaded, include_comments=False, include_tables=False)  # type: ignore[union-attr]
            if text and len(text) > len(article.get("full_text", "")):
                article["full_text"] = _clean_summary(text)
        except Exception:
            logger.debug("trafilatura extraction failed", exc_info=True)
        return article

    if NewsArticle is not None:
        try:
            news_article = NewsArticle(url)
            # newspaper3k otherwise defaults to its own request timeout and
            # ignores this function's explicit per-article budget.
            news_article.config.request_timeout = timeout
            news_article.download()
            news_article.parse()
            if news_article.text and len(news_article.text) > len(article.get("full_text", "")):
                article["full_text"] = _clean_summary(news_article.text)
        except Exception:
            logger.debug("newspaper extraction failed", exc_info=True)

    return article
