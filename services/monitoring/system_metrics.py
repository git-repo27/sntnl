"""Focused helpers for host system metrics used by monitoring and host routes."""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Mapping
from typing import Any

try:
    import psutil
except ImportError:  # pragma: no cover - exercised through injected modules
    psutil = None


NVIDIA_GPU_QUERY = [
    "nvidia-smi",
    "--query-gpu=utilization.gpu,temperature.gpu",
    "--format=csv,noheader,nounits",
]


def optional_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def optional_int(value: Any) -> int | None:
    try:
        if value is None:
            return None
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else 0


def prime_cpu_percent(psutil_module=None) -> None:
    """Prime psutil CPU counters.

    `psutil.cpu_percent(interval=0)` is a non-blocking delta from the previous
    call, so the very first read can be a meaningless 0.0. Priming once at
    startup makes the first published sample reflect a real delta.
    """
    module = psutil_module or psutil
    if module is None:
        return
    try:
        module.cpu_percent(interval=0)
    except Exception:
        pass


def prime_process_cpu_percent(psutil_module=None) -> None:
    """Prime per-process CPU counters for the same interval=0 reason."""
    module = psutil_module or psutil
    if module is None:
        return
    try:
        processes = module.process_iter()
    except Exception:
        return
    for proc in processes:
        try:
            proc.cpu_percent(interval=0)
        except Exception:
            continue


def _temp_entry_label(entry: Any) -> str:
    return str(getattr(entry, "label", "") or "").strip().lower()


def _temp_family_name(family: Any) -> str:
    return str(family or "").strip().lower()


def cpu_temp_c_from_raw(raw_temps: Any) -> float | None:
    if not isinstance(raw_temps, Mapping):
        return None

    preferred: list[float] = []
    fallback: list[float] = []
    for family, entries in raw_temps.items():
        family_name = _temp_family_name(family)
        for entry in entries or []:
            value = optional_float(getattr(entry, "current", None))
            if value is None:
                continue
            fallback.append(value)
            label = _temp_entry_label(entry)
            if (
                "core" in family_name
                or "cpu" in family_name
                or "k10temp" in family_name
                or "zenpower" in family_name
                or "package" in label
                or "core" in label
                or "tctl" in label
                or "tdie" in label
                or "cpu" in label
            ):
                preferred.append(value)
    values = preferred or fallback
    return max(values) if values else None


def cpu_temp_c(psutil_module=None) -> float | None:
    module = psutil_module or psutil
    if module is None:
        return None
    try:
        return cpu_temp_c_from_raw(module.sensors_temperatures())
    except Exception:
        return None


def top_cpu_processes(psutil_module=None, *, limit: int = 5) -> list[dict[str, Any]]:
    module = psutil_module or psutil
    if module is None:
        return []
    try:
        processes = module.process_iter()
    except Exception:
        return []

    rows: list[dict[str, Any]] = []
    for proc in processes:
        try:
            ctx = proc.oneshot() if hasattr(proc, "oneshot") else None
            if ctx is None:
                pid = optional_int(getattr(proc, "pid", None))
                name = str(proc.name() or "").strip()
                cpu = optional_float(proc.cpu_percent(interval=0))
                memory = optional_float(proc.memory_percent())
            else:
                with ctx:
                    pid = optional_int(getattr(proc, "pid", None))
                    name = str(proc.name() or "").strip()
                    cpu = optional_float(proc.cpu_percent(interval=0))
                    memory = optional_float(proc.memory_percent())
            if pid is None:
                continue
            rows.append(
                {
                    "pid": pid,
                    "name": name or str(pid),
                    "cpu_percent": cpu if cpu is not None else 0.0,
                    "memory_percent": memory if memory is not None else 0.0,
                }
            )
        except Exception:
            continue

    rows.sort(key=lambda row: (row["cpu_percent"], row["memory_percent"], -row["pid"]), reverse=True)
    return rows[: max(0, int(limit))]


def _parse_nvidia_gpu_line(line: str) -> dict[str, float | None]:
    parts = [part.strip() for part in line.split(",")]
    percent = optional_float(parts[0]) if parts else None
    temp_c = optional_float(parts[1]) if len(parts) > 1 else None
    return {"percent": percent, "temp_c": temp_c}


def gpu_metrics(
    *,
    which: Callable[[str], str | None],
    run: Callable[..., Any] = subprocess.run,
) -> dict[str, float | None]:
    if not which("nvidia-smi"):
        return {"percent": None, "temp_c": None}
    try:
        completed = run(
            NVIDIA_GPU_QUERY,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            shell=False,
        )
    except Exception:
        return {"percent": None, "temp_c": None}
    if getattr(completed, "returncode", 1) != 0:
        return {"percent": None, "temp_c": None}
    lines = [line.strip() for line in str(getattr(completed, "stdout", "") or "").splitlines() if line.strip()]
    if not lines:
        return {"percent": None, "temp_c": None}
    return _parse_nvidia_gpu_line(lines[0])
