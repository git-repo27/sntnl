"""Admin host-control routes for the SNTNL HUD."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import signal
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request

from core.middleware import require_admin
from services.monitoring import system_metrics
from src.host_docker_access import resolve_container_runtime

try:
    import psutil
except ImportError:  # pragma: no cover - exercised by injected mocks in tests
    psutil = None


_CONTAINER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_PS_FORMAT = "{{.Names}}\t{{.Image}}\t{{.Status}}"
_JOBS_4070_URL = "http://127.0.0.1:17014"


def _settings_getter(key: str, default=None):
    from src.settings import get_setting

    return get_setting(key, default)


def _read_jobs_token() -> str | None:
    token_path = Path(_settings_getter("cookbook_jobs_token_path", "~/.config/sntnl/jobs-token")).expanduser()
    try:
        token = token_path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return token or None


def _jobs_headers() -> dict[str, str] | None:
    token = _read_jobs_token()
    if not token:
        return None
    return {"Authorization": f"Bearer {token}"}


def _resolved_container_runtime() -> str | None:
    return resolve_container_runtime(settings_getter=_settings_getter)


def _container_ps_argv(runtime: str) -> list[str]:
    return [runtime, "ps", "--format", _PS_FORMAT]


def _container_row(name: Any, image: Any, status: Any) -> dict[str, str] | None:
    if isinstance(name, list):
        name = name[0] if name else ""
    name_s = str(name or "").strip()
    if not name_s:
        return None
    return {
        "name": name_s,
        "image": str(image or "").strip(),
        "status": str(status or "").strip(),
    }


def _json_container_row(row: Mapping[str, Any]) -> dict[str, str] | None:
    return _container_row(
        row.get("Names") or row.get("Name") or row.get("names") or row.get("name"),
        row.get("Image") or row.get("image"),
        row.get("Status") or row.get("State") or row.get("status") or row.get("state"),
    )


def _parse_json_containers(output: str) -> list[dict[str, str]] | None:
    text = output.strip()
    if not text:
        return []

    try:
        decoded = json.loads(text)
    except json.JSONDecodeError:
        decoded = None

    if isinstance(decoded, list):
        rows = [_json_container_row(row) for row in decoded if isinstance(row, Mapping)]
        return [row for row in rows if row is not None]
    if isinstance(decoded, Mapping):
        row = _json_container_row(decoded)
        return [row] if row is not None else []

    rows: list[dict[str, str]] = []
    for line in text.splitlines():
        try:
            decoded_line = json.loads(line)
        except json.JSONDecodeError:
            return None
        if not isinstance(decoded_line, Mapping):
            return None
        row = _json_container_row(decoded_line)
        if row is not None:
            rows.append(row)
    return rows


def _parse_container_ps(output: str) -> list[dict[str, str]]:
    json_rows = _parse_json_containers(output)
    if json_rows is not None:
        return json_rows

    rows: list[dict[str, str]] = []
    for line in output.splitlines():
        line = line.rstrip("\n")
        if not line.strip():
            continue
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        row = _container_row(parts[0], parts[1], parts[2])
        if row is not None:
            rows.append(row)
    return rows


def _run_container_ps(runtime: str) -> list[dict[str, str]]:
    try:
        completed = subprocess.run(
            _container_ps_argv(runtime),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(status_code=504, detail="Container listing timed out") from exc
    except OSError as exc:
        raise HTTPException(status_code=502, detail="Container runtime failed") from exc

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "Container runtime returned an error").strip()
        raise HTTPException(status_code=502, detail=detail)
    return _parse_container_ps(completed.stdout or "")


def _validate_container_name(name: str) -> None:
    if not _CONTAINER_NAME_RE.match(name or ""):
        raise HTTPException(status_code=400, detail="Invalid container name")


def _stop_container(runtime: str, name: str) -> None:
    try:
        completed = subprocess.run(
            [runtime, "stop", name],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(status_code=504, detail="Container stop timed out") from exc
    except OSError as exc:
        raise HTTPException(status_code=502, detail="Container runtime failed") from exc

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "Container stop returned an error").strip()
        raise HTTPException(status_code=502, detail=detail)


def _laddr_parts(laddr: Any) -> tuple[str, int] | None:
    if not laddr:
        return None
    if hasattr(laddr, "ip") and hasattr(laddr, "port"):
        address = str(getattr(laddr, "ip") or "")
        port = getattr(laddr, "port")
    elif isinstance(laddr, tuple) and len(laddr) >= 2:
        address = str(laddr[0] or "")
        port = laddr[1]
    else:
        return None
    try:
        port_i = int(port)
    except (TypeError, ValueError):
        return None
    return address, port_i


def _is_loopback_address(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def _process_name(pid: int | None) -> str | None:
    if psutil is None or pid is None:
        return None
    try:
        return str(psutil.Process(pid).name())
    except Exception:
        return None


def _listening_ports() -> list[dict[str, Any]]:
    if psutil is None:
        return []

    listen_status = getattr(psutil, "CONN_LISTEN", "LISTEN")
    try:
        connections: Iterable[Any] = psutil.net_connections(kind="inet")
    except Exception:
        return []

    rows: list[dict[str, Any]] = []
    for conn in connections:
        if getattr(conn, "status", None) != listen_status:
            continue
        parts = _laddr_parts(getattr(conn, "laddr", None))
        if parts is None:
            continue
        address, port = parts
        pid = getattr(conn, "pid", None)
        try:
            pid = int(pid) if pid is not None else None
        except (TypeError, ValueError):
            pid = None
        rows.append(
            {
                "port": port,
                "address": address,
                "pid": pid,
                "process": _process_name(pid),
                "loopback": _is_loopback_address(address),
            }
        )
    rows.sort(key=lambda row: (row["port"], row["address"], row["pid"] or -1))
    return rows


def _current_top_cpu_processes() -> list[dict[str, Any]]:
    return system_metrics.top_cpu_processes(psutil, limit=5)


def _parse_pid(raw: Any) -> int:
    if isinstance(raw, bool):
        raise HTTPException(status_code=400, detail="Invalid pid")
    try:
        pid = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid pid") from None
    if pid < 1:
        raise HTTPException(status_code=400, detail="Invalid pid")
    return pid


def _guard_kill_pid(pid: int) -> None:
    if pid == 1 or pid == os.getpid():
        raise HTTPException(status_code=400, detail="Refusing to kill protected process")


def _pid_in_top_processes(pid: int, processes: Iterable[Mapping[str, Any]]) -> bool:
    for row in processes:
        try:
            if int(row.get("pid")) == pid:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _kill_process(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError as exc:
        raise HTTPException(status_code=404, detail="Process not found") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Permission denied") from exc
    except OSError as exc:
        raise HTTPException(status_code=502, detail="Process kill failed") from exc


def _offline_4070(reason: str = "not installed") -> dict[str, Any]:
    return {"available": False, "reason": reason}


async def _jobs_4070_get(path: str) -> dict[str, Any]:
    headers = _jobs_headers()
    if not headers:
        return _offline_4070("token not configured")
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.get(f"{_JOBS_4070_URL}{path}", headers=headers)
    except httpx.RequestError:
        return _offline_4070()
    if response.status_code >= 400:
        raise HTTPException(status_code=502, detail=(response.text or f"HTTP {response.status_code}")[-500:])
    try:
        payload = response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="4070 returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="4070 returned invalid payload")
    return {"available": True, **payload}


async def _jobs_4070_post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    headers = _jobs_headers()
    if not headers:
        return _offline_4070("token not configured")
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.post(f"{_JOBS_4070_URL}{path}", headers=headers, json=payload)
    except httpx.RequestError:
        return _offline_4070()
    if response.status_code in {400, 404}:
        try:
            detail = response.json().get("detail")
        except Exception:
            detail = response.text or f"HTTP {response.status_code}"
        raise HTTPException(status_code=response.status_code, detail=detail)
    if response.status_code >= 400:
        raise HTTPException(status_code=502, detail=(response.text or f"HTTP {response.status_code}")[-500:])
    try:
        data = response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="4070 returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise HTTPException(status_code=502, detail="4070 returned invalid payload")
    return {"available": True, **data}


def setup_host_routes() -> APIRouter:
    router = APIRouter(tags=["host"])

    @router.get("/api/host/containers")
    async def host_containers(request: Request) -> dict[str, Any]:
        require_admin(request)
        runtime = _resolved_container_runtime()
        if runtime is None:
            return {"runtime": None, "containers": []}
        return {"runtime": runtime, "containers": _run_container_ps(runtime)}

    @router.post("/api/host/containers/{name}/stop")
    async def stop_host_container(name: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        _validate_container_name(name)
        runtime = _resolved_container_runtime()
        if runtime is None:
            raise HTTPException(status_code=404, detail="Container not found")
        containers = _run_container_ps(runtime)
        if name not in {container["name"] for container in containers}:
            raise HTTPException(status_code=404, detail="Container not found")
        _stop_container(runtime, name)
        return {"ok": True, "name": name}

    @router.get("/api/host/ports")
    async def host_ports(request: Request) -> dict[str, Any]:
        require_admin(request)
        if psutil is None:
            return {"available": False, "ports": []}
        return {"available": True, "ports": _listening_ports()}

    @router.post("/api/host/processes/{pid}/kill")
    async def kill_host_process(pid: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        parsed_pid = _parse_pid(pid)
        _guard_kill_pid(parsed_pid)
        processes = _current_top_cpu_processes()
        if not _pid_in_top_processes(parsed_pid, processes):
            raise HTTPException(status_code=404, detail="Process not found")
        _kill_process(parsed_pid)
        return {"ok": True, "pid": parsed_pid}

    @router.get("/api/host/4070/metrics")
    async def host_4070_metrics(request: Request) -> dict[str, Any]:
        require_admin(request)
        return await _jobs_4070_get("/metrics")

    @router.post("/api/host/4070/kill")
    async def kill_4070_process(payload: dict[str, Any], request: Request) -> dict[str, Any]:
        require_admin(request)
        pid = _parse_pid((payload or {}).get("pid"))
        return await _jobs_4070_post("/kill", {"pid": pid})

    return router
