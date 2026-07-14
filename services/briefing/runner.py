"""Async orchestration for hardened briefing runs."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from . import config as briefing_config
from . import extractor, fetcher, publish, qualify, store, summarize
from .security import sanitize_log

logger = logging.getLogger(__name__)

_RUN_LOCK = asyncio.Lock()
_CURRENT: dict[str, Any] | None = None
_OWNED_RUN_TASKS: set[asyncio.Task] = set()


class BriefingBusyError(RuntimeError):
    pass


class BriefingRunError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fetch_and_extract(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Run the blocking, timeout-bounded web ingestion pipeline."""

    articles = fetcher.fetch_feeds(
        config,
        per_feed_timeout=fetcher.FEED_TIMEOUT,
    )
    return [
        extractor.extract_full_text(
            article,
            timeout=extractor.ARTICLE_FETCH_TIMEOUT,
        )
        for article in articles
    ]


async def _fetch_and_extract_async(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Offload the complete synchronous ingestion stage."""

    return await asyncio.to_thread(_fetch_and_extract, config)


def _set_current(
    *,
    run_id: str,
    user: str | None,
    state: str,
    status: str,
    started_at: str,
    counts: dict[str, Any],
    error: str | None = None,
    result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    global _CURRENT
    _CURRENT = {
        "job_id": run_id,
        "user": user,
        "state": state,
        "status": status,
        "started_at": started_at,
        "updated_at": _now(),
        "counts": dict(counts),
        "error": error,
        "result": result or {},
    }
    return _CURRENT


def _record(
    conn,
    *,
    run_id: str,
    user: str | None,
    state: str,
    status: str,
    started_at: str,
    counts: dict[str, Any],
    error: str | None = None,
    result: dict[str, Any] | None = None,
    finished_at: str | None = None,
) -> None:
    _set_current(
        run_id=run_id,
        user=user,
        state=state,
        status=status,
        started_at=started_at,
        counts=counts,
        error=error,
        result=result,
    )
    store.record_run(
        conn,
        run_id=run_id,
        user=user,
        state=state,
        status=status,
        started_at=started_at,
        finished_at=finished_at,
        error=error,
        counts=counts,
        result=result,
    )


async def start_run(*, user: str | None) -> dict[str, Any]:
    """Start a background run; raise BriefingBusyError if one is active."""

    if _RUN_LOCK.locked():
        raise BriefingBusyError("briefing run already in progress")
    await _RUN_LOCK.acquire()
    run_id = str(uuid.uuid4())
    asyncio.create_task(_background_run(run_id=run_id, user=user))
    return {"status": "running", "job_id": run_id}


async def run_full(*, user: str | None) -> dict[str, Any]:
    """Run to completion for the legacy SNTNL endpoint."""

    if _RUN_LOCK.locked():
        raise BriefingBusyError("briefing run already in progress")
    await _RUN_LOCK.acquire()

    async def _owned_run() -> dict[str, Any]:
        try:
            return await _execute_run(run_id=str(uuid.uuid4()), user=user)
        finally:
            _RUN_LOCK.release()

    try:
        run_task = asyncio.create_task(_owned_run())
    except BaseException:
        _RUN_LOCK.release()
        raise
    _OWNED_RUN_TASKS.add(run_task)
    run_task.add_done_callback(_OWNED_RUN_TASKS.discard)
    try:
        # The request-facing task may be cancelled by the 45s HTTP timeout,
        # but the already-started briefing owns its DB connection and run lock
        # until it reaches a real done/failed terminal state.
        return await asyncio.shield(run_task)
    except asyncio.CancelledError:
        def _consume_detached_result(task: asyncio.Task) -> None:
            try:
                task.result()
            except asyncio.CancelledError:
                logger.info("Detached briefing run was cancelled during shutdown")
            except Exception as exc:
                logger.warning("Detached briefing run failed: %s", sanitize_log(exc))

        run_task.add_done_callback(_consume_detached_result)
        raise


async def _background_run(*, run_id: str, user: str | None) -> None:
    try:
        await _execute_run(run_id=run_id, user=user)
    except Exception as exc:
        logger.warning("Briefing background run failed: %s", sanitize_log(exc))
    finally:
        _RUN_LOCK.release()


async def _execute_run(*, run_id: str, user: str | None) -> dict[str, Any]:
    started_at = _now()
    counts: dict[str, Any] = {
        "fetched": 0,
        "qualified": 0,
        "included": 0,
        "summarized_categories": 0,
        "published": 0,
    }
    conn = store.init_db()
    try:
        _record(conn, run_id=run_id, user=user, state="fetching", status="running", started_at=started_at, counts=counts)
        cfg = briefing_config.load_config()
        qualify.resolve_local_runtime(user=user)
        # urllib feed/article fetches are synchronous. Offload the complete
        # ingestion stage as one unit; each individual network call retains
        # its explicit 15-second timeout.
        articles = await _fetch_and_extract_async(cfg)
        counts["fetched"] = len(articles)

        _record(conn, run_id=run_id, user=user, state="qualifying", status="running", started_at=started_at, counts=counts)
        by_category: dict[str, list[dict[str, Any]]] = {}
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        for category, category_cfg in cfg.get("categories", {}).items():
            category_articles = [article for article in articles if article.get("category") == category]
            for article in category_articles:
                qualify.apply_keyword_rules(article, category_cfg)
            gated = await qualify.relevance_gate(
                category_articles,
                category=category,
                intent=category_cfg.get("intent", ""),
                threshold=int(cfg.get("relevance_threshold", 6)),
                user=user,
                max_tokens=int(cfg.get("summary_model_max_tokens", 900)),
            )
            for article in gated:
                article["briefing_date"] = today
                store.insert_article(conn, article)
            by_category[category] = gated
        conn.commit()
        store.rebuild_fts(conn)
        counts["qualified"] = sum(len(items) for items in by_category.values())
        counts["included"] = sum(1 for items in by_category.values() for article in items if article.get("include_in_brief"))

        _record(conn, run_id=run_id, user=user, state="summarizing", status="running", started_at=started_at, counts=counts)
        category_summaries: dict[str, str] = {}
        for category, category_articles in by_category.items():
            category_cfg = cfg["categories"].get(category, {})
            category_summaries[category] = await summarize.summarize_category(
                category=category,
                intent=category_cfg.get("intent", ""),
                articles=category_articles,
                user=user,
                max_tokens=int(cfg.get("summary_model_max_tokens", 900)),
            )
        counts["summarized_categories"] = len(category_summaries)

        _record(conn, run_id=run_id, user=user, state="publishing", status="running", started_at=started_at, counts=counts)
        result = await publish.publish_briefing(
            user=user,
            category_summaries=category_summaries,
            articles_by_category=by_category,
        )
        counts["published"] = 1
        store.record_brief(conn, user=user, note_id=result["note_id"], markdown=result["markdown"])
        finished_at = _now()
        _record(
            conn,
            run_id=run_id,
            user=user,
            state="done",
            status="ok",
            started_at=started_at,
            finished_at=finished_at,
            counts=counts,
            result={key: value for key, value in result.items() if key != "markdown"},
        )
        return result
    except Exception as exc:
        error = sanitize_log(str(exc) or exc.__class__.__name__)
        finished_at = _now()
        _record(
            conn,
            run_id=run_id,
            user=user,
            state="failed",
            status="failed",
            started_at=started_at,
            finished_at=finished_at,
            counts=counts,
            error=error,
        )
        raise BriefingRunError(error) from exc
    finally:
        conn.close()


def status() -> dict[str, Any]:
    if _CURRENT is not None and _CURRENT.get("state") not in {"done", "failed"}:
        return dict(_CURRENT)
    conn = store.init_db()
    try:
        last = store.latest_run(conn)
    finally:
        conn.close()
    if last:
        last["job_id"] = last.pop("id")
        return last
    return {"state": "idle", "status": "idle", "counts": {}}


def latest_brief() -> dict[str, Any] | None:
    conn = store.init_db()
    try:
        return store.latest_brief(conn)
    finally:
        conn.close()


def brief_history(*, limit: int = 10) -> list[dict[str, Any]]:
    conn = store.init_db()
    try:
        return store.brief_history(conn, limit=limit)
    finally:
        conn.close()
