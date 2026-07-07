"""Briefing feed config load/seed/validation."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

from .security import ensure_inside_base, validate_url

ALERT_LEVELS = {"medium", "high", "critical"}


def data_dir() -> Path:
    return Path(os.environ.get("ODYSSEUS_DATA_DIR", "data"))


def config_path(path: str | Path | None = None) -> Path:
    base = data_dir()
    target = Path(path) if path is not None else base / "briefing-feeds.json"
    if not target.is_absolute():
        target = base / target if path is not None else target
    return ensure_inside_base(target, base)


# Seeded from the operator's tuned standalone-briefing config (categories,
# watchlists, intents) with every feed LIVE-VERIFIED 2026-07-07 — the old
# list had 7/17 dead endpoints (both Reuters feeds, Bloomberg Commodities,
# the feedburner bridges) silently starving categories.
_GOLD_MOVERS = {
    "keywords": ["fed rate", "interest rate", "inflation", "CPI", "gold price", "central bank buying", "de-dollarization", "BRICS", "treasury yield", "safe haven", "bullion"],
    "alert_level": "medium",
}
_OIL_MOVERS = {
    "keywords": ["OPEC", "production cut", "barrel", "crude", "shale", "pipeline", "refinery", "strategic reserve", "SPR", "supply disruption"],
    "alert_level": "medium",
}
_WAR_ESCALATION = {
    "keywords": ["iran", "strait of hormuz", "nuclear deal", "JCPOA", "sanctions", "military strike", "proxy war", "houthi", "hezbollah", "oil embargo", "naval blockade"],
    "alert_level": "high",
}
_MACRO_SIGNALS = {
    "keywords": ["recession", "GDP", "unemployment", "jobs report", "quantitative easing", "QE", "balance sheet", "yield curve", "inverted", "debt ceiling", "default", "stagflation"],
    "alert_level": "medium",
}
_BLACK_SWAN = {
    "keywords": ["bank failure", "systemic risk", "contagion", "margin call", "liquidity crisis", "flash crash", "circuit breaker", "emergency meeting", "capital controls"],
    "alert_level": "critical",
}
_POLICY_MOVES = {
    "keywords": ["executive order", "tariff", "trade war", "trade deal", "china tariff", "tax cut", "deregulation", "energy dominance", "LNG export", "crypto reserve", "bitcoin reserve", "federal reserve chair"],
    "alert_level": "high",
}


def default_config() -> dict[str, Any]:
    return {
        "categories": {
            "markets": {
                "feeds": [
                    "https://feeds.bloomberg.com/markets/news.rss",
                    "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain",
                    "https://feeds.content.dowjones.io/public/rss/mw_topstories",
                    "https://www.cnbc.com/id/20910258/device/rss/rss.html",
                    "https://finance.yahoo.com/news/rssindex",
                    "https://www.ft.com/rss/home",
                ],
                "intent": "Broad market direction: equities, rates, FX, volatility — anything that signals risk-on/risk-off or could move major indices.",
                "keywords": ["stocks", "equities", "S&P", "nasdaq", "volatility", "VIX", "treasury yield", "dollar"],
                "watchlists": {"black_swan": dict(_BLACK_SWAN), "macro_signals": dict(_MACRO_SIGNALS)},
            },
            "gold": {
                "feeds": [
                    "https://feeds.bloomberg.com/markets/news.rss",
                    "https://www.investing.com/rss/news.rss",
                    "https://feeds.content.dowjones.io/public/rss/mw_topstories",
                ],
                "intent": "Gold price drivers: central bank policy, inflation data, safe-haven flows, physical demand, de-dollarization, mining supply.",
                "keywords": ["gold", "bullion", "precious metal", "XAU", "safe haven", "central bank buying"],
                "watchlists": {"gold_movers": dict(_GOLD_MOVERS)},
            },
            "energy": {
                "feeds": [
                    "https://www.eia.gov/rss/todayinenergy.xml",
                    "https://feeds.bloomberg.com/markets/news.rss",
                    "https://www.investing.com/rss/news.rss",
                ],
                "intent": "Oil and energy supply/demand: OPEC decisions, production and inventory data, geopolitical supply risk, demand signals.",
                "keywords": ["OPEC", "crude", "barrel", "shale", "pipeline", "refinery", "SPR", "LNG"],
                "watchlists": {"oil_movers": dict(_OIL_MOVERS), "war_escalation": dict(_WAR_ESCALATION)},
            },
            "geopolitics": {
                "feeds": [
                    "https://www.aljazeera.com/xml/rss/all.xml",
                    "https://feeds.bbci.co.uk/news/world/rss.xml",
                    "https://www.middleeasteye.net/rss",
                ],
                "intent": "Events that could impact commodity markets, trade flows, or trigger sanctions or embargoes; any military escalation.",
                "keywords": ["sanctions", "military", "escalation", "embargo", "strait of hormuz", "conflict"],
                "watchlists": {"war_escalation": dict(_WAR_ESCALATION), "black_swan": dict(_BLACK_SWAN)},
            },
            "economics": {
                "feeds": [
                    "https://wolfstreet.com/feed/",
                    "https://fredblog.stlouisfed.org/feed/",
                    "https://www.federalreserve.gov/feeds/press_all.xml",
                    "https://feeds.content.dowjones.io/public/rss/socialeconomyfeed",
                    "https://www.cnbc.com/id/10000664/device/rss/rss.html",
                    "https://www.economist.com/finance-and-economics/rss.xml",
                    "https://feeds.bloomberg.com/economics/news.rss",
                    "https://cms.zerohedge.com/fullrss2.xml",
                ],
                "intent": "Macro indicators: employment, inflation, GDP, central bank policy, and fiscal policy changes that signal market direction.",
                "keywords": ["inflation", "CPI", "GDP", "unemployment", "FOMC", "rate", "recession", "yield curve"],
                "watchlists": {"macro_signals": dict(_MACRO_SIGNALS), "black_swan": dict(_BLACK_SWAN)},
            },
            "crypto": {
                "feeds": [
                    "https://www.coindesk.com/arc/outboundfeeds/rss/",
                    "https://cointelegraph.com/rss",
                ],
                "intent": "Crypto regulatory changes, institutional adoption, reserve policy, and correlation with traditional safe-haven assets.",
                "keywords": ["bitcoin", "ethereum", "BTC", "ETH", "stablecoin", "SEC", "ETF"],
                "watchlists": {"policy_moves": dict(_POLICY_MOVES)},
            },
            "washington": {
                "feeds": [
                    "https://moxie.foxnews.com/google-publisher/politics.xml",
                    "https://feeds.bloomberg.com/politics/news.rss",
                    "https://feeds.npr.org/1014/rss.xml",
                ],
                "intent": "Executive-branch and policy moves that impact markets: tariffs, trade deals, tax and energy policy, Fed pressure, regulatory shifts.",
                "keywords": ["executive order", "tariff", "trade war", "tax cut", "deregulation", "federal reserve chair"],
                "watchlists": {"policy_moves": dict(_POLICY_MOVES), "black_swan": dict(_BLACK_SWAN)},
            },
        },
        "relevance_threshold": 6,
        "max_articles_per_category": 12,
        "summary_model_max_tokens": 900,
    }


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise ValueError("briefing config must be an object")
    categories = config.get("categories")
    if not isinstance(categories, dict) or not categories:
        raise ValueError("briefing config requires categories")

    for name, category in categories.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("category names must be non-empty strings")
        if not isinstance(category, dict):
            raise ValueError(f"category {name!r} must be an object")
        feeds = category.get("feeds")
        if not isinstance(feeds, list) or not feeds:
            raise ValueError(f"category {name!r} requires feeds")
        for url in feeds:
            if not isinstance(url, str) or not url.strip():
                raise ValueError(f"category {name!r} has an invalid feed URL")
            if not validate_url(url, context=f"feed {name}", require_https=True):
                raise ValueError(f"feed URL for {name!r} is blocked by SSRF/https validation: {url}")
        intent = category.get("intent")
        if not isinstance(intent, str) or not intent.strip():
            raise ValueError(f"category {name!r} requires an intent")
        keywords = category.get("keywords", [])
        if not isinstance(keywords, list) or not all(isinstance(item, str) for item in keywords):
            raise ValueError(f"category {name!r} keywords must be a list of strings")
        watchlists = category.get("watchlists", {})
        if not isinstance(watchlists, dict):
            raise ValueError(f"category {name!r} watchlists must be an object")
        for wl_name, wl in watchlists.items():
            if not isinstance(wl_name, str) or not wl_name.strip() or not isinstance(wl, dict):
                raise ValueError(f"category {name!r} has an invalid watchlist")
            wl_keywords = wl.get("keywords", [])
            if not isinstance(wl_keywords, list) or not all(isinstance(item, str) for item in wl_keywords):
                raise ValueError(f"watchlist {wl_name!r} keywords must be a list of strings")
            if wl.get("alert_level", "medium") not in ALERT_LEVELS:
                raise ValueError(f"watchlist {wl_name!r} alert_level must be medium, high, or critical")

    threshold = config.get("relevance_threshold", 6)
    if not isinstance(threshold, int) or not 0 <= threshold <= 10:
        raise ValueError("relevance_threshold must be an integer from 0 to 10")
    max_articles = config.get("max_articles_per_category", 12)
    if not isinstance(max_articles, int) or not 1 <= max_articles <= 100:
        raise ValueError("max_articles_per_category must be an integer from 1 to 100")
    max_tokens = config.get("summary_model_max_tokens", 900)
    if not isinstance(max_tokens, int) or not 1 <= max_tokens <= 8000:
        raise ValueError("summary_model_max_tokens must be an integer from 1 to 8000")
    return config


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex}")
    try:
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    target = config_path(path)
    if not target.exists():
        cfg = default_config()
        validate_config(cfg)
        _atomic_write_json(target, cfg)
        return cfg
    data = json.loads(target.read_text(encoding="utf-8"))
    return validate_config(data)


def save_config(config: dict[str, Any], path: str | Path | None = None) -> dict[str, Any]:
    cfg = validate_config(config)
    _atomic_write_json(config_path(path), cfg)
    return cfg
