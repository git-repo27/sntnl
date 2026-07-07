import socket

import src.host_docker_access as runtime


def _settings(value):
    return lambda key, default=None: value if key == "container_runtime" else default


def test_resolver_honors_docker_override_when_available(monkeypatch):
    monkeypatch.setattr(runtime, "running_in_container", lambda: False)
    monkeypatch.setattr(runtime.shutil, "which", lambda binary: f"/usr/bin/{binary}")

    assert runtime.resolve_container_runtime(_settings("docker")) == "docker"


def test_resolver_prefers_podman_without_override(monkeypatch):
    monkeypatch.setattr(runtime, "running_in_container", lambda: False)
    monkeypatch.setattr(runtime.shutil, "which", lambda binary: f"/usr/bin/{binary}")

    assert runtime.resolve_container_runtime(_settings("")) == "podman"


def test_resolver_falls_back_to_podman_when_docker_override_unavailable(monkeypatch):
    monkeypatch.setattr(runtime, "running_in_container", lambda: False)
    monkeypatch.setattr(
        runtime.shutil,
        "which",
        lambda binary: "/usr/bin/podman" if binary == "podman" else None,
    )

    assert runtime.resolve_container_runtime(_settings("docker")) == "podman"


def test_resolver_falls_back_to_docker_when_podman_unavailable(monkeypatch):
    monkeypatch.setattr(runtime, "running_in_container", lambda: False)
    monkeypatch.setattr(
        runtime.shutil,
        "which",
        lambda binary: "/usr/bin/docker" if binary == "docker" else None,
    )

    assert runtime.resolve_container_runtime(_settings("")) == "docker"


def test_resolver_returns_none_when_no_runtime_is_available(monkeypatch):
    monkeypatch.setattr(runtime, "running_in_container", lambda: False)
    monkeypatch.setattr(runtime.shutil, "which", lambda binary: None)

    assert runtime.resolve_container_runtime(_settings("")) is None


def test_podman_in_container_requires_rootless_socket(monkeypatch, tmp_path):
    socket_path = tmp_path / "podman.sock"
    monkeypatch.setattr(
        runtime,
        "rootless_podman_socket_path",
        lambda environ=None: str(socket_path),
    )

    assert runtime.local_podman_available(cli_available=True, in_container=True) is False

    with socket.socket(socket.AF_UNIX) as unix_socket:
        unix_socket.bind(str(socket_path))
        assert runtime.local_podman_available(cli_available=True, in_container=True) is True


def test_podman_cli_is_required_even_when_socket_exists(monkeypatch, tmp_path):
    socket_path = tmp_path / "podman.sock"
    monkeypatch.setattr(
        runtime,
        "rootless_podman_socket_path",
        lambda environ=None: str(socket_path),
    )

    with socket.socket(socket.AF_UNIX) as unix_socket:
        unix_socket.bind(str(socket_path))
        assert runtime.local_podman_available(cli_available=False, in_container=True) is False
