"""Policy checks for explicit host Docker access from a container."""

import os
import shutil
import stat
from collections.abc import Mapping


HOST_DOCKER_ENV_VAR = "ODYSSEUS_ENABLE_HOST_DOCKER"
HOST_DOCKER_SOCKET_PATH = "/var/run/docker.sock"
HOST_PODMAN_SOCKET_RELATIVE_PATH = "podman/podman.sock"

HOST_DOCKER_ACCESS_HINT = (
    "Local Docker daemon access is disabled inside the Odysseus container; a "
    "Docker CLI alone is not enough. Default Docker Compose intentionally does "
    "not mount the host Docker socket. Raw socket access is high-trust and can "
    "grant broad control over the host Docker daemon. If you accept that risk, "
    "enable docker/host-docker.yml. Remote server Docker workflows over SSH "
    "remain preferred."
)


def _is_unix_socket(path: str) -> bool:
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return False
    return stat.S_ISSOCK(mode)


def running_in_container(
    dockerenv_path: str = "/.dockerenv",
    cgroup_path: str = "/proc/1/cgroup",
) -> bool:
    if os.path.exists(dockerenv_path):
        return True
    try:
        with open(cgroup_path, "r", encoding="utf-8") as handle:
            contents = handle.read()
    except OSError:
        return False
    return any(token in contents for token in ("docker", "containerd", "kubepods"))


def host_docker_access_enabled(
    socket_path: str = HOST_DOCKER_SOCKET_PATH,
    *,
    environ: Mapping[str, str] | None = None,
) -> bool:
    env = os.environ if environ is None else environ
    if env.get(HOST_DOCKER_ENV_VAR, "").strip().lower() != "true":
        return False
    return _is_unix_socket(socket_path)


def rootless_podman_socket_path(
    *,
    environ: Mapping[str, str] | None = None,
    uid: int | None = None,
) -> str:
    env = os.environ if environ is None else environ
    xdg_runtime_dir = (env.get("XDG_RUNTIME_DIR") or "").strip()
    if xdg_runtime_dir:
        return os.path.join(xdg_runtime_dir, HOST_PODMAN_SOCKET_RELATIVE_PATH)
    user_id = os.getuid() if uid is None else uid
    return f"/run/user/{user_id}/{HOST_PODMAN_SOCKET_RELATIVE_PATH}"


def host_podman_access_enabled(
    *,
    environ: Mapping[str, str] | None = None,
    socket_path: str | None = None,
) -> bool:
    path = socket_path or rootless_podman_socket_path(environ=environ)
    return _is_unix_socket(path)


def local_docker_available(
    *,
    cli_available: bool,
    in_container: bool | None = None,
    environ: Mapping[str, str] | None = None,
    socket_path: str = HOST_DOCKER_SOCKET_PATH,
) -> bool:
    if not cli_available:
        return False
    containerized = running_in_container() if in_container is None else in_container
    if not containerized:
        return True
    return host_docker_access_enabled(socket_path, environ=environ)


def local_podman_available(
    *,
    cli_available: bool,
    in_container: bool | None = None,
    environ: Mapping[str, str] | None = None,
    socket_path: str | None = None,
) -> bool:
    if not cli_available:
        return False
    containerized = running_in_container() if in_container is None else in_container
    if not containerized:
        return True
    return host_podman_access_enabled(environ=environ, socket_path=socket_path)


def _runtime_setting(settings_getter) -> str:
    if settings_getter is None:
        return ""
    try:
        value = settings_getter("container_runtime", "")
    except TypeError:
        try:
            settings = settings_getter()
        except Exception:
            return ""
        value = settings.get("container_runtime", "") if isinstance(settings, Mapping) else ""
    except Exception:
        return ""
    return str(value or "").strip().lower()


def resolve_container_runtime(settings_getter=None) -> str | None:
    """Resolve the local sidecar container runtime.

    User choice wins when the selected runtime is available. Otherwise prefer
    Podman because local Ollama sidecars may be parked there on Linux hosts,
    then fall back to Docker for existing deployments.
    """
    podman_available = local_podman_available(
        cli_available=shutil.which("podman") is not None,
    )
    docker_available = local_docker_available(
        cli_available=shutil.which("docker") is not None,
    )
    requested = _runtime_setting(settings_getter)

    if requested == "podman" and podman_available:
        return "podman"
    if requested == "docker" and docker_available:
        return "docker"
    if podman_available:
        return "podman"
    if docker_available:
        return "docker"
    return None
