"""Brief markdown assembly and Second Brain publishing."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any

from services.market.daily_brief import build_daily_brief, publish_brief

from .security import escape_md, sanitize_url_for_md


def _category_title(category: str) -> str:
    return str(category).replace("_", " ").title()


def _sources_footer(articles_by_category: dict[str, list[dict[str, Any]]]) -> str:
    lines = ["## Sources", ""]
    for category, articles in articles_by_category.items():
        if not articles:
            continue
        lines.append(f"### {_category_title(category)}")
        counts = Counter(str(article.get("source") or "unknown") for article in articles)
        for source, count in sorted(counts.items(), key=lambda item: item[0].casefold()):
            lines.append(f"- {escape_md(source)}: {count}")
        lines.append("")
        lines.append("<details><summary>Articles</summary>")
        lines.append("")
        for article in articles:
            title = escape_md(article.get("title") or "Untitled")
            source = escape_md(article.get("source") or "unknown")
            url = sanitize_url_for_md(str(article.get("url") or ""))
            lines.append(f"- [{title}]({url}) - *{source}*")
        lines.append("")
        lines.append("</details>")
        lines.append("")
    return "\n".join(lines).rstrip()


async def publish_briefing(
    *,
    user: str | None,
    category_summaries: dict[str, str],
    articles_by_category: dict[str, list[dict[str, Any]]],
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    title = f"# SNTNL Market Brief - {now.strftime('%Y-%m-%d')}"
    deterministic = (await build_daily_brief(user)).strip()

    lines = [title, "", deterministic, ""]
    for category, summary in category_summaries.items():
        text = str(summary or "").strip()
        if not text:
            continue
        if not text.lstrip().startswith("#"):
            lines.append(f"## {_category_title(category)}")
            lines.append("")
        lines.append(text)
        lines.append("")
    footer = _sources_footer(articles_by_category)
    if footer:
        lines.append(footer)
        lines.append("")

    markdown = "\n".join(lines).strip() + "\n"
    note_id = publish_brief(user, markdown)
    return {
        "status": "ok",
        "note_id": note_id,
        "title": markdown.splitlines()[0],
        "markdown": markdown,
        "created_at": now.isoformat(),
    }
