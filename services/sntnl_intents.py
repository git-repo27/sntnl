"""Command Deck intent registry and backing ScheduledTask helpers."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from core.database import ScheduledTask, TaskRun


@dataclass(frozen=True)
class SntnlIntent:
    label: str
    description: str
    prompt: str
    max_steps: int
    marker: str


def _prompt(marker: str, body: str) -> str:
    return f"{marker}\n\n{body.strip()}"


INTENTS: dict[str, SntnlIntent] = {
    "am-report": SntnlIntent(
        label="AM REPORT",
        description="Concise morning report from tasks, calendar, inbox, and runner health.",
        marker="[SNTNL_INTENT:am-report]",
        max_steps=10,
        prompt=_prompt(
            "[SNTNL_INTENT:am-report]",
            """
            Compose a concise morning report for today. Check today's scheduled
            tasks/directives, calendar events, unread email overview if reachable,
            background job and agent-run health, and recent task-run failures.
            Final answer must be tight markdown with: Now, Watch, and 3 Suggested
            Priorities. Prefer concrete dates, counts, and blockers over generic
            advice.
            """,
        ),
    ),
    "plan-today": SntnlIntent(
        label="PLAN TODAY",
        description="Prioritized day plan from scheduled tasks and calendar pressure.",
        marker="[SNTNL_INTENT:plan-today]",
        max_steps=8,
        prompt=_prompt(
            "[SNTNL_INTENT:plan-today]",
            """
            Build a prioritized plan for today from scheduled tasks/directives,
            calendar events, active or queued jobs, and any obvious blockers.
            Final answer must be tight markdown: Top Priorities, Time Blocks,
            Delegations/Deferrals, and Risks. Keep it practical and ordered.
            """,
        ),
    ),
    "inbox-brief": SntnlIntent(
        label="INBOX BRIEF",
        description="Recent unread email summary with action items when email is reachable.",
        marker="[SNTNL_INTENT:inbox-brief]",
        max_steps=8,
        prompt=_prompt(
            "[SNTNL_INTENT:inbox-brief]",
            """
            Summarize recent unread email if email tools are reachable. Do not
            mark messages read, move mail, archive mail, send replies, or mutate
            mailbox state. Final answer must be tight markdown with Urgent,
            Awaiting Response, FYI, and Suggested Replies/Actions.
            """,
        ),
    ),
    "wk-review": SntnlIntent(
        label="WK REVIEW",
        description="Weekly change review across tasks, documents, notes, and jobs.",
        marker="[SNTNL_INTENT:wk-review]",
        max_steps=12,
        prompt=_prompt(
            "[SNTNL_INTENT:wk-review]",
            """
            Review what changed this week across scheduled tasks, documents or
            notes, background jobs, and task run history. Look for shipped work,
            failed/aborted work, stale follow-ups, and repeated blockers. Final
            answer must be tight markdown: Wins, Changes, Open Loops, Risks, and
            Next Week Candidates.
            """,
        ),
    ),
    "metrics-pull": SntnlIntent(
        label="METRICS PULL",
        description="Current system, job, and agent-run status summary.",
        marker="[SNTNL_INTENT:metrics-pull]",
        max_steps=6,
        prompt=_prompt(
            "[SNTNL_INTENT:metrics-pull]",
            """
            Pull a current operational metrics summary. Cover active and queued
            jobs, recent completed/failed task runs, agent-run health, scheduler
            health signals, and any obvious anomalies. Final answer must be tight
            markdown with counts first, then short notes.
            """,
        ),
    ),
    "vault-clean": SntnlIntent(
        label="VAULT CLEAN",
        description="Proposals-only audit for stale or duplicate documents and notes.",
        marker="[SNTNL_INTENT:vault-clean]",
        max_steps=10,
        prompt=_prompt(
            "[SNTNL_INTENT:vault-clean]",
            """
            Audit documents, notes, and library metadata for stale, duplicate, or
            low-value items. This is proposals only. Use read/list/search style
            tools only. Do not call tools that create, update, move, archive,
            mark, send, modify, or delete content. Never modify anything. Never delete
            anything. Final answer must be tight markdown with proposed
            cleanup items, evidence, confidence, and a human approval checkbox.
            """,
        ),
    ),
}

_ACTIVE_PHASES = {"queued", "running"}
_DONE_STATUSES = {"success", "done", "completed", "skipped"}
_ERROR_STATUSES = {"error", "failed", "aborted", "stopped", "cancelled", "canceled"}


def _owner_value(owner: str | None) -> str | None:
    return owner or None


def _session_factory(scheduler_or_db: Any) -> Callable[[], Any]:
    if callable(scheduler_or_db):
        return scheduler_or_db
    session_factory = getattr(scheduler_or_db, "SessionLocal", None)
    if callable(session_factory):
        return session_factory
    raise TypeError("ensure_intent_task requires a SQLAlchemy session factory")


def _owner_filter(query: Any, owner: str | None) -> Any:
    owner = _owner_value(owner)
    if owner is None:
        return query.filter(ScheduledTask.owner.is_(None))
    return query.filter(ScheduledTask.owner == owner)


def _to_iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        else:
            value = value.astimezone(timezone.utc)
        return value.isoformat().replace("+00:00", "Z")
    return str(value)


def _summary_text(run: TaskRun | None, limit: int = 500) -> str:
    if not run:
        return ""
    raw = run.result if run.result else run.error
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "..."


def phase_for_status(status: str | None) -> str:
    normalized = str(status or "").strip().lower()
    if normalized in _ACTIVE_PHASES:
        return normalized
    if normalized in _DONE_STATUSES:
        return "done"
    if normalized in _ERROR_STATUSES:
        return "error"
    return "queued" if not normalized else "error"


def is_inflight_status(status: str | None) -> bool:
    return phase_for_status(status) in _ACTIVE_PHASES


def _intent_task_query(db: Any, intent: SntnlIntent, owner: str | None) -> Any:
    q = db.query(ScheduledTask).filter(ScheduledTask.prompt.contains(intent.marker))
    return _owner_filter(q, owner)


def find_intent_task(db: Any, intent_id: str, owner: str | None) -> ScheduledTask | None:
    intent = INTENTS.get(intent_id)
    if not intent:
        return None
    return _intent_task_query(db, intent, owner).order_by(ScheduledTask.created_at.asc()).first()


def latest_run(db: Any, task_id: str | None) -> TaskRun | None:
    if not task_id:
        return None
    return (
        db.query(TaskRun)
        .filter(TaskRun.task_id == task_id)
        .order_by(TaskRun.started_at.desc(), TaskRun.finished_at.desc(), TaskRun.id.desc())
        .first()
    )


def run_payload(run: TaskRun | None) -> dict[str, Any] | None:
    if not run:
        return None
    return {
        "status": run.status,
        "phase": phase_for_status(run.status),
        "started_at": _to_iso(run.started_at),
        "finished_at": _to_iso(run.finished_at),
        "summary": _summary_text(run),
    }


def _apply_intent_config(task: ScheduledTask, intent: SntnlIntent, owner: str | None) -> None:
    task.owner = _owner_value(owner)
    task.name = f"SNTNL · {intent.label}"
    task.prompt = intent.prompt
    task.task_type = "llm"
    task.action = None
    task.schedule = None
    task.scheduled_time = None
    task.scheduled_day = None
    task.scheduled_date = None
    task.cron_expression = None
    task.trigger_type = "manual"
    task.trigger_event = None
    task.trigger_count = None
    task.trigger_counter = 0
    task.next_run = None
    task.status = "active"
    task.output_target = "session"
    task.max_steps = intent.max_steps
    task.notifications_enabled = True


def ensure_intent_task(scheduler_or_db: Any, intent_id: str, owner: str | None) -> ScheduledTask:
    intent = INTENTS[intent_id]
    make_session = _session_factory(scheduler_or_db)
    db = make_session()
    try:
        task = find_intent_task(db, intent_id, owner)
        if task is None:
            task = ScheduledTask(id=str(uuid.uuid4()))
            db.add(task)
        _apply_intent_config(task, intent, owner)
        db.commit()
        db.refresh(task)
        db.expunge(task)
        return task
    finally:
        db.close()


def serialize_intents(scheduler_or_db: Any, owner: str | None) -> list[dict[str, Any]]:
    make_session = _session_factory(scheduler_or_db)
    db = make_session()
    try:
        rows: list[dict[str, Any]] = []
        for intent_id, intent in INTENTS.items():
            task = find_intent_task(db, intent_id, owner)
            run = latest_run(db, task.id if task else None)
            rows.append(
                {
                    "id": intent_id,
                    "label": intent.label,
                    "description": intent.description,
                    "prompt": intent.prompt,
                    "max_steps": intent.max_steps,
                    "task_id": task.id if task else None,
                    "last_run": run_payload(run),
                }
            )
        return rows
    finally:
        db.close()


def intent_event_snapshot(scheduler_or_db: Any, owner: str | None) -> dict[str, dict[str, Any]]:
    make_session = _session_factory(scheduler_or_db)
    db = make_session()
    try:
        events: dict[str, dict[str, Any]] = {}
        for intent_id, intent in INTENTS.items():
            task = find_intent_task(db, intent_id, owner)
            if not task:
                continue
            run = latest_run(db, task.id)
            payload = run_payload(run)
            if not payload:
                continue
            event = {
                "intent_id": intent_id,
                "phase": payload["phase"],
                "task_id": task.id,
            }
            if payload["summary"]:
                event["summary"] = payload["summary"]
            events[intent_id] = event
        return events
    finally:
        db.close()
