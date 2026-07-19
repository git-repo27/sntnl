"""Admin host-control routes for the SNTNL HUD."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import os
import re
import shutil
import signal
import subprocess
import time
from collections import deque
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


def _process_cmdline(pid: int | None) -> str | None:
    if psutil is None or pid is None:
        return None
    try:
        parts = psutil.Process(pid).cmdline()
    except Exception:
        return None
    joined = " ".join(part for part in parts if part)[:160].strip()
    return joined or None


# Service hints for ports whose owner psutil cannot see (root/system daemons
# are invisible to an unprivileged scan) — identification only, not proof.
_WELL_KNOWN_PORTS: dict[int, str] = {
    22: "ssh",
    25: "smtp",
    53: "dns",
    80: "http",
    111: "rpcbind",
    443: "https",
    631: "cups",
    2222: "ssh-alt",
    3306: "mysql",
    5353: "mdns",
    5432: "postgres",
    6379: "redis",
    8100: "chromadb",
    11434: "ollama",
}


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
                "cmd": _process_cmdline(pid),
                "hint": _WELL_KNOWN_PORTS.get(port),
                "loopback": _is_loopback_address(address),
            }
        )
    rows.sort(key=lambda row: (row["port"], row["address"], row["pid"] or -1))
    return rows


# ---- elevated owner identification (operator-chosen design: manual unlock,
# password per scan, nothing stored) -----------------------------------------
#
# The password is read from the request, written once to sudo's stdin, and
# discarded. sudo runs with -k (ignore cached credentials) and the timestamp
# is explicitly killed afterwards, so no grant outlives the single scan. The
# command is pinned read-only (`ss -tlnpH`) — never a shell. Failures are
# throttled so this endpoint cannot be used to brute-force the password.

_SS_OWNER_RE = re.compile(r'\("([^"]+)",pid=(\d+)')
_IDENTIFY_FAILURES: deque[float] = deque(maxlen=8)
_IDENTIFY_WINDOW_S = 60.0
_IDENTIFY_MAX_FAILURES = 3


def _identify_throttled() -> bool:
    now = time.monotonic()
    recent = [t for t in _IDENTIFY_FAILURES if now - t < _IDENTIFY_WINDOW_S]
    return len(recent) >= _IDENTIFY_MAX_FAILURES


def _parse_ss_owner_map(output: str) -> dict[tuple[str, int], dict[str, Any]]:
    """Map (address, port) -> owning process from `ss -tlnpH` output."""
    owners: dict[tuple[str, int], dict[str, Any]] = {}
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        address, _, port_raw = parts[3].rpartition(":")
        try:
            port = int(port_raw)
        except ValueError:
            continue
        address = address.strip("[]").split("%", 1)[0]
        if address == "*":
            address = ""
        match = _SS_OWNER_RE.search(line)
        if not match:
            continue
        owners[(address, port)] = {"process": match.group(1), "pid": int(match.group(2))}
    return owners


def _merge_port_owners(
    rows: list[dict[str, Any]], owners: dict[tuple[str, int], dict[str, Any]]
) -> list[dict[str, Any]]:
    by_port: dict[int, list[tuple[str, dict[str, Any]]]] = {}
    for (address, port), entry in owners.items():
        by_port.setdefault(port, []).append((address, entry))
    for row in rows:
        if row.get("pid"):
            continue
        entry = owners.get((str(row.get("address") or ""), int(row.get("port") or 0)))
        if entry is None:
            candidates = by_port.get(int(row.get("port") or 0), [])
            wildcards = [e for address, e in candidates if address == ""]
            if len(candidates) == 1:
                entry = candidates[0][1]
            elif wildcards:
                entry = wildcards[0]
        if entry:
            row["pid"] = entry["pid"]
            row["process"] = entry["process"]
            row["identified"] = True
    return rows


async def _run_identify_scan(password: str) -> tuple[int, str]:
    sudo_bin = shutil.which("sudo")
    ss_bin = shutil.which("ss")
    if not sudo_bin or not ss_bin:
        raise HTTPException(status_code=503, detail="sudo/ss unavailable on host")
    proc = await asyncio.create_subprocess_exec(
        sudo_bin, "-k", "-S", "-p", "", "--", ss_bin, "-tlnpH",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, _err = await asyncio.wait_for(
            proc.communicate((password + "\n").encode()), timeout=15
        )
    except asyncio.TimeoutError as exc:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        raise HTTPException(status_code=504, detail="Scan timed out") from exc
    finally:
        # Kill any credential timestamp so no grant outlives this scan.
        with contextlib.suppress(Exception):
            killer = await asyncio.create_subprocess_exec(
                sudo_bin, "-K",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
    return proc.returncode or 0, out.decode("utf-8", errors="replace")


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
    if pid == 1 or pid == os.getpid() or pid == os.getppid():
        raise HTTPException(status_code=400, detail="Refusing to kill protected process")


def _parse_port(raw: Any) -> int:
    if isinstance(raw, bool):
        raise HTTPException(status_code=400, detail="Invalid port")
    try:
        port = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid port") from None
    if not 1 <= port <= 65535:
        raise HTTPException(status_code=400, detail="Invalid port")
    return port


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
    async def host_containers(request: Request, host: str = "") -> dict[str, Any]:
        require_admin(request)
        if host == "4070":
            return await _jobs_4070_get("/containers")
        if host:
            raise HTTPException(status_code=400, detail="Unknown host")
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
    async def host_ports(request: Request, host: str = "") -> dict[str, Any]:
        require_admin(request)
        if host == "4070":
            return await _jobs_4070_get("/ports")
        if host:
            raise HTTPException(status_code=400, detail="Unknown host")
        if psutil is None:
            return {"available": False, "ports": []}
        return {"available": True, "ports": _listening_ports()}

    @router.post("/api/host/ports/identify")
    async def identify_host_ports(payload: dict[str, Any], request: Request) -> dict[str, Any]:
        require_admin(request)
        password = str((payload or {}).get("password") or "")
        if not password:
            raise HTTPException(status_code=400, detail="Password required")
        if _identify_throttled():
            raise HTTPException(
                status_code=429, detail="Too many failed attempts — wait a minute"
            )
        if psutil is None:
            raise HTTPException(status_code=503, detail="Port scan unavailable")
        returncode, output = await _run_identify_scan(password)
        password = ""
        if returncode != 0:
            _IDENTIFY_FAILURES.append(time.monotonic())
            # Never forward sudo's stderr — reveal nothing beyond the outcome.
            raise HTTPException(status_code=403, detail="Authentication failed")
        rows = _merge_port_owners(_listening_ports(), _parse_ss_owner_map(output))
        return {"available": True, "elevated": True, "ports": rows}

    @router.post("/api/host/ports/{port}/close")
    async def close_host_port(port: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        parsed_port = _parse_port(port)
        if psutil is None:
            raise HTTPException(status_code=503, detail="Port scan unavailable")
        rows = [row for row in _listening_ports() if row["port"] == parsed_port]
        if not rows:
            raise HTTPException(status_code=404, detail="Port is not listening")
        pids = sorted({row["pid"] for row in rows if row["pid"]})
        if not pids:
            raise HTTPException(
                status_code=409,
                detail="Owner not visible (system process) — close it from a root shell",
            )
        for owner_pid in pids:
            _guard_kill_pid(owner_pid)
        for owner_pid in pids:
            _kill_process(owner_pid)
        return {"ok": True, "port": parsed_port, "pids": pids}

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
