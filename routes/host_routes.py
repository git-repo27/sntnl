"""Admin host-control routes for the SNTNL HUD."""

from __future__ import annotations

import ipaddress
import json
import re
import subprocess
from collections.abc import Iterable, Mapping
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from core.middleware import require_admin
from src.host_docker_access import resolve_container_runtime

try:
    import psutil
except ImportError:  # pragma: no cover - exercised by injected mocks in tests
    psutil = None


_CONTAINER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_PS_FORMAT = "{{.Names}}\t{{.Image}}\t{{.Status}}"


def _settings_getter(key: str, default=None):
    from src.settings import get_setting

    return get_setting(key, default)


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

    return router
