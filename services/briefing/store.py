"""SQLite persistence for briefing articles, run state, and published briefs."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import data_dir


def db_path(path: str | Path | None = None) -> Path:
    return Path(path) if path is not None else data_dir() / "briefing.db"


def init_db(path: str | Path | None = None) -> sqlite3.Connection:
    target = db_path(path)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)

    old_umask = os.umask(0o077)
    try:
        conn = sqlite3.connect(str(target))
    finally:
        os.umask(old_umask)
    if target.exists():
        target.chmod(0o600)

    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS articles (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            url TEXT,
            source TEXT,
            category TEXT,
            published TEXT,
            fetched TEXT,
            summary TEXT,
            full_text TEXT,
            tags TEXT DEFAULT '[]',
            watchlist_hits TEXT DEFAULT '[]',
            alert_level TEXT DEFAULT 'none',
            relevance_score INTEGER DEFAULT 0,
            include_in_brief INTEGER DEFAULT 0,
            briefing_date TEXT,
            starred INTEGER DEFAULT 0
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_briefing_category ON articles(category)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_briefing_published ON articles(published)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_briefing_alert ON articles(alert_level)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_briefing_date ON articles(briefing_date)")
    conn.execute(
        """CREATE VIRTUAL TABLE IF NOT EXISTS articles_fts
           USING fts5(title, full_text, summary, tags, content=articles, content_rowid=rowid)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS briefing_runs (
            id TEXT PRIMARY KEY,
            user TEXT,
            state TEXT,
            status TEXT,
            started_at TEXT,
            finished_at TEXT,
            error TEXT,
            counts_json TEXT DEFAULT '{}',
            result_json TEXT DEFAULT '{}'
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_briefing_runs_started ON briefing_runs(started_at)")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS briefs (
            id TEXT PRIMARY KEY,
            user TEXT,
            note_id TEXT,
            title TEXT,
            markdown TEXT,
            created_at TEXT
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_briefs_created ON briefs(created_at)")
    conn.commit()
    return conn


def article_id(url: str, title: str) -> str:
    return hashlib.sha256(f"{url or ''}{title}".encode()).hexdigest()[:16]


def article_exists(conn: sqlite3.Connection, aid: str) -> bool:
    return conn.execute("SELECT 1 FROM articles WHERE id = ?", (aid,)).fetchone() is not None


def insert_article(conn: sqlite3.Connection, article: dict[str, Any]) -> None:
    conn.execute(
        """INSERT OR IGNORE INTO articles
           (id, title, url, source, category, published, fetched, summary,
            full_text, tags, watchlist_hits, alert_level, relevance_score,
            include_in_brief, briefing_date)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            article["id"],
            article.get("title") or "Untitled",
            article.get("url", ""),
            article.get("source", ""),
            article.get("category", ""),
            article.get("published", ""),
            article.get("fetched", ""),
            article.get("summary", ""),
            article.get("full_text", ""),
            json.dumps(article.get("tags", [])),
            json.dumps(article.get("watchlist_hits", [])),
            article.get("alert_level", "none"),
            int(article.get("relevance_score") or 0),
            1 if article.get("include_in_brief") else 0,
            article.get("briefing_date", ""),
        ),
    )


def rebuild_fts(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO articles_fts(articles_fts) VALUES('rebuild')")
    conn.commit()


def record_run(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    user: str | None,
    state: str,
    status: str,
    started_at: str,
    finished_at: str | None = None,
    error: str | None = None,
    counts: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        """INSERT INTO briefing_runs
           (id, user, state, status, started_at, finished_at, error, counts_json, result_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
             state=excluded.state,
             status=excluded.status,
             finished_at=excluded.finished_at,
             error=excluded.error,
             counts_json=excluded.counts_json,
             result_json=excluded.result_json""",
        (
            run_id,
            user,
            state,
            status,
            started_at,
            finished_at,
            error,
            json.dumps(counts or {}),
            json.dumps(result or {}),
        ),
    )
    conn.commit()


def latest_run(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM briefing_runs ORDER BY started_at DESC LIMIT 1").fetchone()
    if row is None:
        return None
    data = dict(row)
    data["counts"] = json.loads(data.pop("counts_json") or "{}")
    data["result"] = json.loads(data.pop("result_json") or "{}")
    return data


def record_brief(conn: sqlite3.Connection, *, user: str | None, note_id: str, markdown: str) -> dict[str, str]:
    created_at = datetime.now(timezone.utc).isoformat()
    title = (markdown.splitlines()[0] if markdown else "# Brief").lstrip("# ").strip()
    brief_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO briefs (id, user, note_id, title, markdown, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (brief_id, user, note_id, title, markdown, created_at),
    )
    conn.commit()
    return {"id": brief_id, "note_id": note_id, "title": title, "created_at": created_at}


def latest_brief(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute("SELECT markdown, created_at, note_id, title FROM briefs ORDER BY created_at DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def brief_history(conn: sqlite3.Connection, *, limit: int = 10) -> list[dict[str, Any]]:
    safe_limit = max(1, min(int(limit or 10), 50))
    rows = conn.execute(
        "SELECT created_at, note_id, title FROM briefs ORDER BY created_at DESC LIMIT ?",
        (safe_limit,),
    ).fetchall()
    return [dict(row) for row in rows]
