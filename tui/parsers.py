from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Vitals:
    available: bool
    cpu_percent: float | None
    memory_percent: float | None
    disk_percent: float | None
    net_recv_rate: float | None
    net_send_rate: float | None
    cpu_history: list[float]
    memory_history: list[float]


@dataclass(frozen=True)
class StateSummary:
    active_jobs: int
    queued_jobs: int
    active_sessions: int
    task_count: int
    document_count: int
    provider_count: int
    brain_count: int


@dataclass(frozen=True)
class IntentRow:
    id: str
    label: str
    phase: str
    phase_badge: str
    task_id: str
    summary: str


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _history_values(history: dict[str, Any], key: str) -> list[float]:
    values: list[float] = []
    for point in history.get(key) or []:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            continue
        value = _as_float(point[1])
        if value is not None:
            values.append(value)
    return values


def _disk_percent(sample: dict[str, Any]) -> float | None:
    disks = sample.get("disks")
    if not isinstance(disks, list) or not disks:
        return None
    first_valid = None
    for disk in disks:
        if not isinstance(disk, dict):
            continue
        value = _as_float(disk.get("percent"))
        if value is None:
            continue
        if first_valid is None:
            first_valid = value
        if disk.get("mount") == "/":
            return value
    return first_valid


def parse_snapshot(payload: dict[str, Any] | None) -> Vitals:
    data = payload if isinstance(payload, dict) else {}
    sample = data.get("sample") if isinstance(data.get("sample"), dict) else {}
    history = data.get("history") if isinstance(data.get("history"), dict) else {}
    cpu = sample.get("cpu") if isinstance(sample.get("cpu"), dict) else {}
    memory = sample.get("memory") if isinstance(sample.get("memory"), dict) else {}
    net = sample.get("net") if isinstance(sample.get("net"), dict) else {}
    return Vitals(
        available=bool(data.get("available", False)),
        cpu_percent=_as_float(cpu.get("percent")),
        memory_percent=_as_float(memory.get("percent")),
        disk_percent=_disk_percent(sample),
        net_recv_rate=_as_float(net.get("recv_rate")),
        net_send_rate=_as_float(net.get("send_rate")),
        cpu_history=_history_values(history, "cpu_percent"),
        memory_history=_history_values(history, "memory_percent"),
    )


def parse_state(payload: dict[str, Any] | None) -> StateSummary:
    data = payload if isinstance(payload, dict) else {}
    jobs = data.get("jobs") if isinstance(data.get("jobs"), dict) else {}
    agent = data.get("agent") if isinstance(data.get("agent"), dict) else {}
    sessions = agent.get("active_sessions")
    return StateSummary(
        active_jobs=_as_int(jobs.get("active")),
        queued_jobs=_as_int(jobs.get("queued")),
        active_sessions=len(sessions) if isinstance(sessions, list) else 0,
        task_count=len(data.get("tasks") or []) if isinstance(data.get("tasks"), list) else 0,
        document_count=len(data.get("documents") or []) if isinstance(data.get("documents"), list) else 0,
        provider_count=len(data.get("providers") or []) if isinstance(data.get("providers"), list) else 0,
        brain_count=len(data.get("brain") or []) if isinstance(data.get("brain"), list) else 0,
    )


def phase_badge(phase: str | None) -> str:
    normalized = (phase or "idle").strip().lower()
    if normalized in {"success", "done", "completed", "complete"}:
        return "[DONE]"
    if normalized in {"failed", "failure", "error"}:
        return "[FAILED]"
    if normalized in {"running", "queued", "pending", "active"}:
        return "[RUNNING]"
    return "[IDLE]"


def parse_intents(payload: dict[str, Any] | None) -> list[IntentRow]:
    data = payload if isinstance(payload, dict) else {}
    intents = data.get("intents") if isinstance(data.get("intents"), list) else []
    rows: list[IntentRow] = []
    for intent in intents:
        if not isinstance(intent, dict):
            continue
        last_run = intent.get("last_run") if isinstance(intent.get("last_run"), dict) else {}
        phase = str(last_run.get("phase") or last_run.get("status") or "idle")
        rows.append(
            IntentRow(
                id=str(intent.get("id") or ""),
                label=str(intent.get("label") or intent.get("id") or ""),
                phase=phase,
                phase_badge=phase_badge(phase),
                task_id=str(intent.get("task_id") or ""),
                summary=str(last_run.get("summary") or ""),
            )
        )
    return rows
