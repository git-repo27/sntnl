"""Host-control route contracts for the HUD uplinks panel."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import routes.host_routes as host_routes


def _route_endpoint(path: str, method: str):
    router = host_routes.setup_host_routes()
    for route in router.routes:
        if getattr(route, "path", "") == path and method in getattr(route, "methods", set()):
            return route.endpoint
    raise AssertionError(f"{method} {path} endpoint missing")


def _fake_request(*, user: str | None = "admin", admin: bool = True):
    auth_manager = SimpleNamespace(
        is_configured=True,
        is_admin=lambda current_user: admin and current_user == user,
    )
    return SimpleNamespace(
        state=SimpleNamespace(current_user=user),
        app=SimpleNamespace(state=SimpleNamespace(auth_manager=auth_manager)),
        headers={},
    )


class _Completed:
    def __init__(self, stdout: str = "", returncode: int = 0, stderr: str = ""):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr


def test_container_ps_parse_extracts_name_image_and_status(monkeypatch):
    calls = []

    def _run(argv, **kwargs):
        calls.append((argv, kwargs))
        return _Completed("chromadb\tghcr.io/chroma-core/chroma:latest\tUp 7 minutes\n")

    monkeypatch.setattr(host_routes, "_resolved_container_runtime", lambda: "podman")
    monkeypatch.setattr(host_routes.subprocess, "run", _run)
    target = _route_endpoint("/api/host/containers", "GET")

    out = asyncio.run(target(request=_fake_request()))

    assert out == {
        "runtime": "podman",
        "containers": [
            {
                "name": "chromadb",
                "image": "ghcr.io/chroma-core/chroma:latest",
                "status": "Up 7 minutes",
            }
        ],
    }
    assert calls[0][0][:3] == ["podman", "ps", "--format"]
    assert calls[0][1]["timeout"] == 3
    assert calls[0][1]["shell"] is False


def test_container_list_returns_empty_without_runtime(monkeypatch):
    monkeypatch.setattr(host_routes, "_resolved_container_runtime", lambda: None)
    target = _route_endpoint("/api/host/containers", "GET")

    out = asyncio.run(target(request=_fake_request()))

    assert out == {"runtime": None, "containers": []}


@pytest.mark.parametrize("bad_name", [";rm", "bad/name", "ok;podman", "-starts-bad", ""])
def test_stop_container_refuses_injection_names(monkeypatch, bad_name):
    monkeypatch.setattr(host_routes, "_resolved_container_runtime", lambda: "podman")
    target = _route_endpoint("/api/host/containers/{name}/stop", "POST")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(name=bad_name, request=_fake_request()))

    assert exc.value.status_code == 400


def test_stop_container_404s_when_name_not_in_fresh_ps(monkeypatch):
    calls = []

    def _run(argv, **kwargs):
        calls.append(argv)
        return _Completed("chromadb\tchroma\tUp\n")

    monkeypatch.setattr(host_routes, "_resolved_container_runtime", lambda: "docker")
    monkeypatch.setattr(host_routes.subprocess, "run", _run)
    target = _route_endpoint("/api/host/containers/{name}/stop", "POST")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(name="not-running", request=_fake_request()))

    assert exc.value.status_code == 404
    assert len(calls) == 1
    assert calls[0][:3] == ["docker", "ps", "--format"]


def test_stop_container_uses_fresh_ps_listing_before_stop(monkeypatch):
    calls = []

    def _run(argv, **kwargs):
        calls.append(argv)
        if argv[:2] == ["podman", "ps"]:
            return _Completed("chromadb\tchroma\tUp\n")
        if argv == ["podman", "stop", "chromadb"]:
            return _Completed("chromadb\n")
        raise AssertionError(f"unexpected argv: {argv}")

    monkeypatch.setattr(host_routes, "_resolved_container_runtime", lambda: "podman")
    monkeypatch.setattr(host_routes.subprocess, "run", _run)
    target = _route_endpoint("/api/host/containers/{name}/stop", "POST")

    out = asyncio.run(target(name="chromadb", request=_fake_request()))

    assert out == {"ok": True, "name": "chromadb"}
    assert calls[0][:3] == ["podman", "ps", "--format"]
    assert calls[1] == ["podman", "stop", "chromadb"]


def test_containers_and_ports_proxy_to_4070_when_host_selected(monkeypatch):
    calls = []

    async def _fake_get(path):
        calls.append(path)
        return {"available": True, "ports": [], "runtime": "docker", "containers": []}

    monkeypatch.setattr(host_routes, "_jobs_4070_get", _fake_get)

    containers = _route_endpoint("/api/host/containers", "GET")
    ports = _route_endpoint("/api/host/ports", "GET")
    asyncio.run(containers(request=_fake_request(), host="4070"))
    asyncio.run(ports(request=_fake_request(), host="4070"))

    assert calls == ["/containers", "/ports"]


@pytest.mark.parametrize("path", ["/api/host/containers", "/api/host/ports"])
def test_host_listings_reject_unknown_host(monkeypatch, path):
    target = _route_endpoint(path, "GET")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(request=_fake_request(), host="laptop"))

    assert exc.value.status_code == 400


def test_ports_route_degrades_without_psutil(monkeypatch):
    monkeypatch.setattr(host_routes, "psutil", None)
    target = _route_endpoint("/api/host/ports", "GET")

    out = asyncio.run(target(request=_fake_request()))

    assert out == {"available": False, "ports": []}


def test_ports_shape_process_name_and_loopback_flag(monkeypatch):
    conn_loopback = SimpleNamespace(status="LISTEN", laddr=("127.0.0.1", 7000), pid=123)
    conn_exposed = SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(ip="0.0.0.0", port=8100), pid=456)
    conn_other = SimpleNamespace(status="ESTABLISHED", laddr=("127.0.0.1", 9000), pid=789)

    class _Psutil:
        CONN_LISTEN = "LISTEN"

        @staticmethod
        def net_connections(kind):
            assert kind == "inet"
            return [conn_exposed, conn_loopback, conn_other]

        class Process:
            def __init__(self, pid):
                self.pid = pid

            def name(self):
                return {123: "python", 456: "chromadb"}[self.pid]

    monkeypatch.setattr(host_routes, "psutil", _Psutil)
    target = _route_endpoint("/api/host/ports", "GET")

    out = asyncio.run(target(request=_fake_request()))

    assert out["available"] is True
    assert out["ports"] == [
        {
            "port": 7000,
            "address": "127.0.0.1",
            "pid": 123,
            "process": "python",
            "cmd": None,
            "hint": None,
            "loopback": True,
        },
        {
            "port": 8100,
            "address": "0.0.0.0",
            "pid": 456,
            "process": "chromadb",
            "cmd": None,
            "hint": "chromadb",
            "loopback": False,
        },
    ]


def test_ports_without_visible_owner_carry_well_known_hint(monkeypatch):
    conn_dns = SimpleNamespace(status="LISTEN", laddr=("127.0.0.53", 53), pid=None)

    class _Psutil:
        CONN_LISTEN = "LISTEN"

        @staticmethod
        def net_connections(kind):
            return [conn_dns]

    monkeypatch.setattr(host_routes, "psutil", _Psutil)
    target = _route_endpoint("/api/host/ports", "GET")

    out = asyncio.run(target(request=_fake_request()))

    row = out["ports"][0]
    assert row["pid"] is None
    assert row["process"] is None
    assert row["hint"] == "dns"


def test_kill_process_rejects_non_int_pid(monkeypatch):
    monkeypatch.setattr(host_routes, "_current_top_cpu_processes", lambda: [], raising=False)
    target = _route_endpoint("/api/host/processes/{pid}/kill", "POST")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(pid="abc", request=_fake_request()))

    assert exc.value.status_code == 400


def test_kill_process_404s_when_pid_not_in_fresh_top_sample(monkeypatch):
    monkeypatch.setattr(
        host_routes,
        "_current_top_cpu_processes",
        lambda: [{"pid": 123, "name": "python", "cpu_percent": 80.0, "memory_percent": 4.0}],
        raising=False,
    )
    target = _route_endpoint("/api/host/processes/{pid}/kill", "POST")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(pid="456", request=_fake_request()))

    assert exc.value.status_code == 404


@pytest.mark.parametrize("protected_pid", [1, 999, 998])
def test_kill_process_guards_pid_1_and_app_process(monkeypatch, protected_pid):
    killed = []
    monkeypatch.setattr(
        host_routes,
        "_current_top_cpu_processes",
        lambda: [{"pid": protected_pid, "name": "protected", "cpu_percent": 99.0, "memory_percent": 1.0}],
        raising=False,
    )
    monkeypatch.setattr(
        host_routes,
        "os",
        SimpleNamespace(getpid=lambda: 999, getppid=lambda: 998, kill=lambda pid, sig: killed.append((pid, sig))),
        raising=False,
    )
    monkeypatch.setattr(host_routes, "signal", SimpleNamespace(SIGTERM=15), raising=False)
    target = _route_endpoint("/api/host/processes/{pid}/kill", "POST")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(pid=str(protected_pid), request=_fake_request()))

    assert exc.value.status_code == 400
    assert killed == []


def test_kill_process_uses_current_top_sample_then_sigterm(monkeypatch):
    killed = []
    monkeypatch.setattr(
        host_routes,
        "_current_top_cpu_processes",
        lambda: [{"pid": 321, "name": "python", "cpu_percent": 73.0, "memory_percent": 6.0}],
        raising=False,
    )
    monkeypatch.setattr(
        host_routes,
        "os",
        SimpleNamespace(getpid=lambda: 999, getppid=lambda: 998, kill=lambda pid, sig: killed.append((pid, sig))),
        raising=False,
    )
    monkeypatch.setattr(host_routes, "signal", SimpleNamespace(SIGTERM=15), raising=False)
    target = _route_endpoint("/api/host/processes/{pid}/kill", "POST")

    out = asyncio.run(target(pid="321", request=_fake_request()))

    assert out == {"ok": True, "pid": 321}
    assert killed == [(321, 15)]


def _port_row(port: int, pid: int | None, *, address: str = "127.0.0.1") -> dict:
    return {
        "port": port,
        "address": address,
        "pid": pid,
        "process": "python" if pid else None,
        "cmd": None,
        "hint": None,
        "loopback": True,
    }


@pytest.mark.parametrize("bad_port", ["abc", "0", "-1", "65536"])
def test_close_port_rejects_invalid_port(monkeypatch, bad_port):
    target = _route_endpoint("/api/host/ports/{port}/close", "POST")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(port=bad_port, request=_fake_request()))

    assert exc.value.status_code == 400


def test_close_port_404s_when_port_not_in_fresh_listing(monkeypatch):
    monkeypatch.setattr(host_routes, "_listening_ports", lambda: [_port_row(7322, 123)])
    target = _route_endpoint("/api/host/ports/{port}/close", "POST")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(port="9999", request=_fake_request()))

    assert exc.value.status_code == 404


def test_close_port_409s_when_owner_not_visible(monkeypatch):
    killed = []
    monkeypatch.setattr(host_routes, "_listening_ports", lambda: [_port_row(53, None)])
    monkeypatch.setattr(
        host_routes,
        "os",
        SimpleNamespace(getpid=lambda: 999, getppid=lambda: 998, kill=lambda pid, sig: killed.append((pid, sig))),
        raising=False,
    )
    target = _route_endpoint("/api/host/ports/{port}/close", "POST")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(port="53", request=_fake_request()))

    assert exc.value.status_code == 409
    assert killed == []


def test_close_port_guards_protected_pids(monkeypatch):
    killed = []
    monkeypatch.setattr(host_routes, "_listening_ports", lambda: [_port_row(7000, 999)])
    monkeypatch.setattr(
        host_routes,
        "os",
        SimpleNamespace(getpid=lambda: 999, getppid=lambda: 998, kill=lambda pid, sig: killed.append((pid, sig))),
        raising=False,
    )
    target = _route_endpoint("/api/host/ports/{port}/close", "POST")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(port="7000", request=_fake_request()))

    assert exc.value.status_code == 400
    assert killed == []


def test_close_port_sigterms_every_visible_owner_from_fresh_listing(monkeypatch):
    killed = []
    monkeypatch.setattr(
        host_routes,
        "_listening_ports",
        lambda: [
            _port_row(7322, 321),
            _port_row(7322, 322, address="::1"),
            _port_row(8100, 456),
        ],
    )
    monkeypatch.setattr(
        host_routes,
        "os",
        SimpleNamespace(getpid=lambda: 999, getppid=lambda: 998, kill=lambda pid, sig: killed.append((pid, sig))),
        raising=False,
    )
    monkeypatch.setattr(host_routes, "signal", SimpleNamespace(SIGTERM=15), raising=False)
    target = _route_endpoint("/api/host/ports/{port}/close", "POST")

    out = asyncio.run(target(port="7322", request=_fake_request()))

    assert out == {"ok": True, "port": 7322, "pids": [321, 322]}
    assert killed == [(321, 15), (322, 15)]


_SS_SAMPLE = """\
LISTEN 0 4096 127.0.0.53%lo:53 0.0.0.0:* users:(("systemd-resolve",pid=743,fd=18))
LISTEN 0 511 *:80 *:* users:(("nginx",pid=1200,fd=6),("nginx",pid=1201,fd=6))
LISTEN 0 128 [::1]:631 [::]:* users:(("cupsd",pid=901,fd=7))
LISTEN 0 128 0.0.0.0:22 0.0.0.0:*
"""


def test_parse_ss_owner_map_handles_scopes_wildcards_and_missing_owners():
    owners = host_routes._parse_ss_owner_map(_SS_SAMPLE)

    assert owners[("127.0.0.53", 53)] == {"process": "systemd-resolve", "pid": 743}
    assert owners[("", 80)] == {"process": "nginx", "pid": 1200}
    assert owners[("::1", 631)] == {"process": "cupsd", "pid": 901}
    assert ("0.0.0.0", 22) not in owners  # no users:() field -> no owner claim


def test_merge_port_owners_fills_only_unowned_rows_and_flags_them():
    rows = [
        _port_row(53, None, address="127.0.0.53"),
        _port_row(80, None, address="0.0.0.0"),
        _port_row(7000, 123),
    ]
    owners = host_routes._parse_ss_owner_map(_SS_SAMPLE)

    merged = host_routes._merge_port_owners(rows, owners)

    assert merged[0]["pid"] == 743
    assert merged[0]["process"] == "systemd-resolve"
    assert merged[0]["identified"] is True
    assert merged[1]["pid"] == 1200  # wildcard listener matches concrete address
    assert merged[2]["pid"] == 123
    assert "identified" not in merged[2]


@pytest.fixture()
def _clear_identify_failures():
    host_routes._IDENTIFY_FAILURES.clear()
    yield
    host_routes._IDENTIFY_FAILURES.clear()


def test_identify_requires_password(_clear_identify_failures):
    target = _route_endpoint("/api/host/ports/identify", "POST")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(payload={}, request=_fake_request()))

    assert exc.value.status_code == 400


def test_identify_wrong_password_403s_and_counts_failure(monkeypatch, _clear_identify_failures):
    async def _fail_scan(password):
        return 1, ""

    monkeypatch.setattr(host_routes, "_run_identify_scan", _fail_scan)
    target = _route_endpoint("/api/host/ports/identify", "POST")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(payload={"password": "nope"}, request=_fake_request()))

    assert exc.value.status_code == 403
    assert len(host_routes._IDENTIFY_FAILURES) == 1


def test_identify_throttles_after_repeated_failures(monkeypatch, _clear_identify_failures):
    async def _fail_scan(password):
        return 1, ""

    monkeypatch.setattr(host_routes, "_run_identify_scan", _fail_scan)
    target = _route_endpoint("/api/host/ports/identify", "POST")

    for _ in range(3):
        with pytest.raises(HTTPException):
            asyncio.run(target(payload={"password": "nope"}, request=_fake_request()))

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(payload={"password": "nope"}, request=_fake_request()))

    assert exc.value.status_code == 429


def test_identify_success_merges_owners_into_fresh_listing(monkeypatch, _clear_identify_failures):
    async def _ok_scan(password):
        assert password == "hunter2"
        return 0, _SS_SAMPLE

    monkeypatch.setattr(host_routes, "_run_identify_scan", _ok_scan)
    monkeypatch.setattr(
        host_routes,
        "_listening_ports",
        lambda: [_port_row(53, None, address="127.0.0.53"), _port_row(7322, 321)],
    )
    monkeypatch.setattr(host_routes, "psutil", object())
    target = _route_endpoint("/api/host/ports/identify", "POST")

    out = asyncio.run(target(payload={"password": "hunter2"}, request=_fake_request()))

    assert out["elevated"] is True
    assert out["ports"][0]["pid"] == 743
    assert out["ports"][0]["identified"] is True
    assert out["ports"][1]["pid"] == 321
    assert not host_routes._IDENTIFY_FAILURES


def test_4070_metrics_proxy_connection_refused_degrades_to_not_installed(monkeypatch):
    import httpx

    class _AsyncClient:
        def __init__(self, *args, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url, *, headers):
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(host_routes, "_read_jobs_token", lambda: "secret", raising=False)
    monkeypatch.setattr(
        host_routes,
        "httpx",
        SimpleNamespace(AsyncClient=_AsyncClient, RequestError=httpx.RequestError, ConnectError=httpx.ConnectError),
        raising=False,
    )
    target = _route_endpoint("/api/host/4070/metrics", "GET")

    out = asyncio.run(target(request=_fake_request()))

    assert out == {"available": False, "reason": "not installed"}


@pytest.mark.parametrize(
    ("path", "method", "kwargs"),
    [
        ("/api/host/containers", "GET", {}),
        ("/api/host/containers/{name}/stop", "POST", {"name": "chromadb"}),
        ("/api/host/ports", "GET", {}),
        ("/api/host/ports/identify", "POST", {"payload": {"password": "x"}}),
        ("/api/host/ports/{port}/close", "POST", {"port": "7000"}),
        ("/api/host/processes/{pid}/kill", "POST", {"pid": "123"}),
        ("/api/host/4070/metrics", "GET", {}),
        ("/api/host/4070/kill", "POST", {"payload": {"pid": 123}}),
    ],
)
def test_host_routes_require_admin(monkeypatch, path, method, kwargs):
    monkeypatch.setattr(host_routes, "_resolved_container_runtime", lambda: None)
    target = _route_endpoint(path, method)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(target(request=_fake_request(user=None, admin=False), **kwargs))

    assert exc.value.status_code == 403


def test_app_wires_host_routes_like_monitoring():
    source = Path(__file__).resolve().parent.parent.joinpath("app.py").read_text(encoding="utf-8")

    assert "from routes.host_routes import setup_host_routes" in source
    assert "app.include_router(setup_host_routes())" in source
