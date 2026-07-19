from __future__ import annotations

import hashlib
import ipaddress
import logging
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, Header, HTTPException

try:
    import psutil
except ImportError:  # pragma: no cover - psutil is installed by the bundle
    psutil = None


TOKEN_PATH = Path(os.environ.get("SNTNL_JOBS_TOKEN_PATH", "~/.config/sntnl/jobs-token")).expanduser()
PORT = int(os.environ.get("SNTNL_JOBS_PORT", "17015"))
LOG_DIR = Path(os.environ.get("SNTNL_JOBS_LOG_DIR", "~/sntnl-jobs/logs")).expanduser()
GPU_METRICS_ARGV = [
    "nvidia-smi",
    "--query-gpu=utilization.gpu,temperature.gpu",
    "--format=csv,noheader,nounits",
]
GPU_APPS_ARGV = [
    "nvidia-smi",
    "--query-compute-apps=pid,process_name,used_memory",
    "--format=csv,noheader,nounits",
]

_REPO_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")
_REVISION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SHA256_RE = re.compile(r"^[A-Fa-f0-9]{64}$")
_INCLUDE_RE = re.compile(r"^[A-Za-z0-9._\-*?/\[\]]+$")
_PICKLE_INCLUDE_RE = re.compile(r"\.(?:bin|pt|pth|pkl|ckpt)(?:$|[*?\[\]/])", re.IGNORECASE)
_SAFE_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]{0,240}$")
_OLLAMA_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,200}$")
_LOCAL_DIR_RE = re.compile(r"^~?(?:/[\w. -]*)+$|^~$")

logger = logging.getLogger("sntnl.jobs4070")


def _detect_gpu() -> dict[str, Any]:
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total",
                "--format=csv,noheader,nounits",
            ],
            timeout=2,
            capture_output=True,
            text=True,
        )
    except Exception:
        return {"gpu": "", "vram_mb": 0}
    if proc.returncode != 0:
        return {"gpu": "", "vram_mb": 0}
    line = (proc.stdout or "").splitlines()[0:1]
    if not line:
        return {"gpu": "", "vram_mb": 0}
    parts = [p.strip() for p in line[0].split(",", 1)]
    if len(parts) != 2:
        return {"gpu": parts[0], "vram_mb": 0}
    try:
        vram_mb = int(float(parts[1]))
    except ValueError:
        vram_mb = 0
    return {"gpu": parts[0], "vram_mb": vram_mb}


def _token_matches(supplied: str | None) -> bool:
    try:
        expected = TOKEN_PATH.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        expected = ""
    return bool(expected and supplied and secrets.compare_digest(expected, supplied))


def _check_token(authorization: str | None) -> None:
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not _token_matches(supplied):
        raise HTTPException(401, "bad token")


def _bad(detail: str) -> HTTPException:
    return HTTPException(422, detail)


def _optional_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_int(value: Any) -> int | None:
    try:
        if value is None:
            return None
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else 0


def _cpu_temp_c_from_raw(raw_temps: Any) -> float | None:
    if not isinstance(raw_temps, dict):
        return None
    preferred: list[float] = []
    fallback: list[float] = []
    for family, entries in raw_temps.items():
        family_name = str(family or "").lower()
        for entry in entries or []:
            value = _optional_float(getattr(entry, "current", None))
            if value is None:
                continue
            fallback.append(value)
            label = str(getattr(entry, "label", "") or "").lower()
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


def _cpu_percent() -> float | None:
    if psutil is None:
        return None
    try:
        return _optional_float(psutil.cpu_percent(interval=0))
    except Exception:
        return None


def _memory_percent() -> float | None:
    if psutil is None:
        return None
    try:
        return _optional_float(psutil.virtual_memory().percent)
    except Exception:
        return None


def _cpu_temp_c() -> float | None:
    if psutil is None:
        return None
    try:
        return _cpu_temp_c_from_raw(psutil.sensors_temperatures())
    except Exception:
        return None


def _top_cpu_processes(limit: int = 5) -> list[dict[str, Any]]:
    if psutil is None:
        return []
    try:
        processes = psutil.process_iter()
    except Exception:
        return []
    rows: list[dict[str, Any]] = []
    for proc in processes:
        try:
            ctx = proc.oneshot() if hasattr(proc, "oneshot") else None
            if ctx is None:
                pid = _optional_int(getattr(proc, "pid", None))
                name = str(proc.name() or "").strip()
                cpu = _optional_float(proc.cpu_percent(interval=0))
                memory = _optional_float(proc.memory_percent())
            else:
                with ctx:
                    pid = _optional_int(getattr(proc, "pid", None))
                    name = str(proc.name() or "").strip()
                    cpu = _optional_float(proc.cpu_percent(interval=0))
                    memory = _optional_float(proc.memory_percent())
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


def _run_nvidia_smi(argv: list[str]):
    if not shutil.which("nvidia-smi"):
        return None
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            shell=False,
        )
    except Exception:
        return None
    if completed.returncode != 0:
        return None
    return completed


def _gpu_metrics() -> dict[str, float | None]:
    completed = _run_nvidia_smi(GPU_METRICS_ARGV)
    if completed is None:
        return {"percent": None, "temp_c": None}
    line = next((row.strip() for row in (completed.stdout or "").splitlines() if row.strip()), "")
    if not line:
        return {"percent": None, "temp_c": None}
    parts = [part.strip() for part in line.split(",")]
    return {
        "percent": _optional_float(parts[0]) if parts else None,
        "temp_c": _optional_float(parts[1]) if len(parts) > 1 else None,
    }


def _top_gpu_processes(limit: int = 5) -> list[dict[str, Any]]:
    completed = _run_nvidia_smi(GPU_APPS_ARGV)
    if completed is None:
        return []
    rows: list[dict[str, Any]] = []
    for line in (completed.stdout or "").splitlines():
        parts = [part.strip() for part in line.split(",", 2)]
        if len(parts) != 3:
            continue
        pid = _optional_int(parts[0])
        used = _optional_int(parts[2])
        if pid is None or used is None:
            continue
        rows.append(
            {
                "pid": pid,
                "name": parts[1] or str(pid),
                "used_memory_mb": used,
            }
        )
    rows.sort(key=lambda row: (row["used_memory_mb"], -row["pid"]), reverse=True)
    return rows[: max(0, int(limit))]


def _metrics_snapshot() -> dict[str, Any]:
    return {
        "cpu": {"percent": _cpu_percent(), "temp_c": _cpu_temp_c()},
        "memory": {"percent": _memory_percent()},
        "gpu": _gpu_metrics(),
        "top_cpu": _top_cpu_processes(limit=5),
        "top_gpu": _top_gpu_processes(limit=5),
    }


# Host-panel listings (containers/ports) — same row shapes as the ThinkPad's
# /api/host endpoints so the HUD renders both hosts identically.
_PS_FORMAT = "{{.Names}}\t{{.Image}}\t{{.Status}}"


def _resolved_container_runtime() -> str | None:
    for candidate in ("docker", "podman"):
        if shutil.which(candidate):
            return candidate
    return None


def _container_listing() -> dict[str, Any]:
    runtime = _resolved_container_runtime()
    if runtime is None:
        return {"runtime": None, "containers": []}
    try:
        completed = subprocess.run(
            [runtime, "ps", "--format", _PS_FORMAT],
            capture_output=True,
            text=True,
            timeout=3,
            shell=False,
            check=False,
        )
    except (subprocess.SubprocessError, OSError):
        return {"runtime": runtime, "containers": []}
    containers: list[dict[str, str]] = []
    for line in (completed.stdout or "").splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0].strip():
            containers.append(
                {"name": parts[0].strip(), "image": parts[1].strip(), "status": parts[2].strip()}
            )
    return {"runtime": runtime, "containers": containers}


def _is_loopback_address(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def _listening_ports() -> list[dict[str, Any]]:
    listen_status = getattr(psutil, "CONN_LISTEN", "LISTEN")
    try:
        connections = psutil.net_connections(kind="inet")
    except Exception:
        return []
    rows: list[dict[str, Any]] = []
    for conn in connections:
        if getattr(conn, "status", None) != listen_status:
            continue
        laddr = getattr(conn, "laddr", None)
        address = getattr(laddr, "ip", None)
        port = getattr(laddr, "port", None)
        if address is None and isinstance(laddr, tuple) and len(laddr) == 2:
            address, port = laddr
        if port is None:
            continue
        pid = getattr(conn, "pid", None)
        try:
            pid = int(pid) if pid is not None else None
        except (TypeError, ValueError):
            pid = None
        process = None
        if pid is not None:
            try:
                process = str(psutil.Process(pid).name())
            except Exception:
                process = None
        rows.append(
            {
                "port": int(port),
                "address": str(address or ""),
                "pid": pid,
                "process": process,
                "cmd": None,
                "hint": None,
                "loopback": _is_loopback_address(str(address or "")),
            }
        )
    rows.sort(key=lambda row: (row["port"], row["address"], row["pid"] or -1))
    return rows


def _validate_pid_payload(payload: Any) -> int:
    if not isinstance(payload, dict):
        raise HTTPException(400, "invalid payload")
    raw = payload.get("pid")
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise HTTPException(400, "invalid pid")
    pid = raw
    if pid < 1:
        raise HTTPException(400, "invalid pid")
    return pid


def _guard_kill_pid(pid: int) -> None:
    if pid == 1 or pid == os.getpid():
        raise HTTPException(400, "protected pid")


def _snapshot_contains_pid(snapshot: dict[str, Any], pid: int) -> bool:
    for key in ("top_cpu", "top_gpu"):
        rows = snapshot.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                if int(row.get("pid")) == pid:
                    return True
            except (TypeError, ValueError):
                continue
    return False


def _kill_pid_from_snapshot(pid: int, snapshot: dict[str, Any]) -> None:
    _guard_kill_pid(pid)
    if not _snapshot_contains_pid(snapshot, pid):
        raise HTTPException(404, "process not found")
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError as exc:
        raise HTTPException(404, "process not found") from exc
    except PermissionError as exc:
        raise HTTPException(403, "permission denied") from exc
    except OSError as exc:
        raise HTTPException(502, "process kill failed") from exc


def _validate_repo_id(value: Any) -> str:
    if not isinstance(value, str) or not _REPO_ID_RE.fullmatch(value):
        raise _bad("invalid repo_id")
    return value


def _validate_revision(value: Any) -> str:
    if not isinstance(value, str) or not _REVISION_RE.fullmatch(value):
        raise _bad("invalid revision")
    return value


def _validate_include(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise _bad("include must be a list")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item or not _INCLUDE_RE.fullmatch(item):
            raise _bad("invalid include pattern")
        if _PICKLE_INCLUDE_RE.search(item):
            raise _bad("pickle-class weight formats are not allowed")
        out.append(item)
    return out


def _validate_sha(value: Any) -> str:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise _bad("invalid sha256")
    return value.lower()


def _validate_file_path(value: Any) -> str:
    if not isinstance(value, str) or not value or not _SAFE_FILE_RE.fullmatch(value):
        raise _bad("invalid file path")
    if value.startswith("/") or "/../" in f"/{value}/" or any(part.startswith("-") for part in value.split("/")):
        raise _bad("invalid file path")
    return value


def _validate_cache_root(value: Any) -> str:
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or not _LOCAL_DIR_RE.fullmatch(value):
        raise _bad("invalid cache_root")
    if any(part.startswith("-") for part in value.split("/") if part):
        raise _bad("invalid cache_root")
    return value.rstrip("/") or "/"


def _validate_ollama_model(value: Any) -> str:
    if not isinstance(value, str) or not _OLLAMA_MODEL_ID_RE.fullmatch(value):
        raise _bad("invalid model")
    return value


def _validate_hf_job(payload: dict[str, Any]) -> dict[str, Any]:
    expected = {"kind", "repo_id", "revision", "include", "files", "cache_root"}
    if set(payload) != expected:
        raise _bad("invalid hf-download fields")
    raw_files = payload.get("files")
    if not isinstance(raw_files, dict):
        raise _bad("files must be an object")
    files = {_validate_file_path(path): _validate_sha(sha) for path, sha in raw_files.items()}
    return {
        "kind": "hf-download",
        "repo_id": _validate_repo_id(payload.get("repo_id")),
        "revision": _validate_revision(payload.get("revision")),
        "include": _validate_include(payload.get("include")),
        "files": files,
        "cache_root": _validate_cache_root(payload.get("cache_root")),
    }


def _parse_ollama_registry_ref(model_id: str) -> tuple[str, str] | None:
    """(repo_path, tag) for a registry.ollama.ai ref; None for anything else.

    Mirrors the ThinkPad-side parser: "qwen2.5:7b" -> ("library/qwen2.5",
    "7b"); "ns/name:tag" -> ("ns/name", "tag"); bare names get "latest";
    domain-prefixed refs (hf.co/...) and @digest suffixes are rejected.
    """
    ref = (model_id or "").strip()
    if not ref or "@" in ref:
        return None
    name, _, tag = ref.partition(":")
    tag = tag or "latest"
    if not tag or ":" in tag or "/" in tag:
        return None
    parts = name.split("/")
    if len(parts) == 1 and parts[0]:
        return f"library/{parts[0]}", tag
    if len(parts) == 2 and all(parts) and "." not in parts[0]:
        return name, tag
    return None


def _validate_ollama_job(payload: dict[str, Any]) -> dict[str, Any]:
    expected = {"kind", "model", "digest"}
    if set(payload) != expected:
        raise _bad("invalid ollama-pull fields")
    model = _validate_ollama_model(payload.get("model"))
    # Digest is REQUIRED: pulls on this host are always pinned (the ThinkPad
    # resolves the registry digest before dispatching the job) and verified
    # against the stored manifest after the pull.
    digest = _validate_sha(payload.get("digest"))
    if _parse_ollama_registry_ref(model) is None:
        raise _bad("model ref is not pinnable from registry.ollama.ai")
    return {
        "kind": "ollama-pull",
        "model": model,
        "digest": digest,
    }


def _validate_job(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise _bad("job payload must be an object")
    kind = payload.get("kind")
    if kind == "hf-download":
        return _validate_hf_job(payload)
    if kind == "ollama-pull":
        return _validate_ollama_job(payload)
    raise _bad("unknown job kind")


JOB_TIMEOUT_S = int(os.environ.get("SNTNL_JOBS_TIMEOUT_S", "7200"))


def _default_runner(argv: list[str], *, env: dict[str, str], log_path: Path) -> int:
    with log_path.open("ab") as log:
        try:
            proc = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
                timeout=JOB_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            # A hung transfer must not jam the single-job runner forever.
            log.write(f"\nJOB TIMEOUT after {JOB_TIMEOUT_S}s\n".encode())
            return 124
    return int(proc.returncode)


class JobManager:
    def __init__(
        self,
        *,
        runner: Callable[[list[str]], int] | Callable[..., int] | None = None,
        log_dir: Path | None = None,
    ):
        self.runner = runner or _default_runner
        self.log_dir = Path(log_dir or LOG_DIR)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._running: str | None = None
        self._jobs: dict[str, dict[str, Any]] = {}

    def start(self, spec: dict[str, Any]) -> str:
        with self._lock:
            if self._running:
                raise HTTPException(409, "job already running")
            job_id = f"job-{uuid.uuid4().hex[:12]}"
            log_path = self.log_dir / f"{job_id}.log"
            self._jobs[job_id] = {
                "status": "running",
                "exit_code": None,
                "log_path": log_path,
                "spec": spec,
            }
            self._running = job_id
        thread = threading.Thread(target=self._run, args=(job_id, spec), daemon=True)
        thread.start()
        return job_id

    def status(self, job_id: str) -> dict[str, Any]:
        job = self._jobs.get(job_id)
        if not job:
            raise HTTPException(404, "job not found")
        log_path = Path(job["log_path"])
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-4096:]
        except OSError:
            tail = ""
        return {
            "status": job["status"],
            "exit_code": job["exit_code"],
            "log_tail": tail,
        }

    def _run(self, job_id: str, spec: dict[str, Any]) -> None:
        job = self._jobs[job_id]
        log_path = Path(job["log_path"])
        exit_code = 1
        try:
            if spec["kind"] == "hf-download":
                exit_code = self._run_hf(spec, log_path)
            elif spec["kind"] == "ollama-pull":
                exit_code = self._run_ollama(spec, log_path)
            else:
                self._append(log_path, f"unknown job kind: {spec.get('kind')}\n")
                exit_code = 1
        except Exception as exc:
            logger.exception("job %s failed", job_id)
            self._append(log_path, f"JOB ERROR {exc}\n")
            exit_code = 1
        finally:
            with self._lock:
                job["exit_code"] = exit_code
                job["status"] = "done" if exit_code == 0 else "failed"
                if self._running == job_id:
                    self._running = None

    def _run_hf(self, spec: dict[str, Any], log_path: Path) -> int:
        argv = ["hf", "download", spec["repo_id"], "--revision", spec["revision"]]
        for pattern in spec["include"]:
            argv.extend(["--include", pattern])
        env = os.environ.copy()
        cache_root = spec.get("cache_root") or ""
        if cache_root:
            env["HF_HOME"] = cache_root
            env["HUGGINGFACE_HUB_CACHE"] = f"{cache_root}/hub"
            env["HF_HUB_CACHE"] = f"{cache_root}/hub"
        self._append(log_path, "RUN " + " ".join(argv) + "\n")
        exit_code = int(self.runner(argv, env=env, log_path=log_path))
        if exit_code != 0:
            return exit_code
        return self._verify_hf_manifest(spec["repo_id"], spec["files"], env, log_path)

    def _run_ollama(self, spec: dict[str, Any], log_path: Path) -> int:
        # Pull the TAG, then verify the stored manifest hash against the pin:
        # `ollama pull name@sha256:...` is rejected by real ollama (verified
        # on 0.31.1), so pull-then-verify is the only working pinned form.
        model = spec["model"]
        digest = spec["digest"]
        argv = ["ollama", "pull", model]
        self._append(log_path, "RUN " + " ".join(argv) + "\n")
        exit_code = int(self.runner(argv, env=os.environ.copy(), log_path=log_path))
        if exit_code != 0:
            return exit_code
        return self._verify_ollama_manifest(model, digest, log_path)

    def _verify_ollama_manifest(self, model: str, digest: str, log_path: Path) -> int:
        parsed = _parse_ollama_registry_ref(model)
        if parsed is None:
            self._append(log_path, f"VERIFY FAIL {model} not a registry.ollama.ai ref\n")
            return 1
        repo, tag = parsed
        models_dir = Path(os.environ.get("OLLAMA_MODELS") or "~/.ollama/models").expanduser()
        manifest = models_dir / "manifests" / "registry.ollama.ai" / repo / tag
        if not manifest.is_file():
            self._append(log_path, f"VERIFY FAIL {model} manifest not found at {manifest}\n")
            return 1
        actual = self._sha256_file(manifest)
        if actual != digest.lower():
            self._append(
                log_path,
                f"VERIFY FAIL {model} manifest digest mismatch (expected sha256:{digest} got sha256:{actual})\n",
            )
            return 1
        self._append(log_path, f"VERIFY OK {model} digest pinned\n")
        return 0

    def _verify_hf_manifest(self, repo_id: str, files: dict[str, str], env: dict[str, str], log_path: Path) -> int:
        if not files:
            return 0
        hub = Path(
            env.get("HF_HUB_CACHE")
            or env.get("HUGGINGFACE_HUB_CACHE")
            or str(Path(env.get("HF_HOME") or "~/.cache/huggingface").expanduser() / "hub")
        ).expanduser()
        repo_cache = "models--" + repo_id.replace("/", "--")
        count = 0
        for rel_path, expected in sorted(files.items()):
            blob = hub / repo_cache / "blobs" / expected
            if not blob.is_file() or blob.stat().st_size <= 0:
                blob = self._find_blob(hub, expected)
            if blob is None or not blob.is_file() or blob.stat().st_size <= 0:
                self._append(log_path, f"VERIFY FAIL {rel_path}\n")
                return 1
            actual = self._sha256_file(blob)
            if actual != expected:
                self._append(log_path, f"VERIFY FAIL {rel_path} sha256 mismatch\n")
                return 1
            count += 1
        self._append(log_path, f"VERIFY OK {count} files\n")
        return 0

    def _find_blob(self, hub: Path, sha: str) -> Path | None:
        try:
            for candidate in hub.rglob(f"blobs/{sha}"):
                if candidate.is_file() and candidate.stat().st_size > 0:
                    return candidate
        except OSError:
            return None
        return None

    def _sha256_file(self, path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest().lower()

    def _append(self, log_path: Path, text: str) -> None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(text)


def create_app(*, runner=None, gpu_info: dict[str, Any] | None = None, log_dir: Path | None = None) -> FastAPI:
    app = FastAPI()
    app.state.gpu_info = dict(gpu_info or _detect_gpu())
    app.state.manager = JobManager(runner=runner, log_dir=log_dir)

    @app.get("/health")
    def health(authorization: str | None = Header(default=None)):
        _check_token(authorization)
        info = app.state.gpu_info
        return {"ok": True, "gpu": str(info.get("gpu") or ""), "vram_mb": int(info.get("vram_mb") or 0)}

    @app.get("/metrics")
    def metrics(authorization: str | None = Header(default=None)):
        _check_token(authorization)
        return _metrics_snapshot()

    @app.post("/kill")
    def kill_process(payload: dict[str, Any], authorization: str | None = Header(default=None)):
        _check_token(authorization)
        pid = _validate_pid_payload(payload)
        snapshot = _metrics_snapshot()
        _kill_pid_from_snapshot(pid, snapshot)
        return {"ok": True, "pid": pid}

    @app.get("/containers")
    def containers(authorization: str | None = Header(default=None)):
        _check_token(authorization)
        return _container_listing()

    @app.get("/ports")
    def ports(authorization: str | None = Header(default=None)):
        _check_token(authorization)
        if psutil is None:
            return {"available": False, "ports": [], "reason": "psutil unavailable"}
        return {"available": True, "ports": _listening_ports()}

    @app.post("/jobs")
    def create_job(payload: dict[str, Any], authorization: str | None = Header(default=None)):
        _check_token(authorization)
        spec = _validate_job(payload)
        job_id = app.state.manager.start(spec)
        return {"ok": True, "job_id": job_id}

    @app.get("/jobs/{job_id}")
    def job_status(job_id: str, authorization: str | None = Header(default=None)):
        _check_token(authorization)
        return app.state.manager.status(job_id)

    return app


app = create_app()


if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=PORT)
