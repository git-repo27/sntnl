import importlib.util
import time
import uuid
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SERVER_PATH = ROOT / "deploy" / "jobs-4070" / "server.py"
GOOD_SHA = "a" * 64


def _load_server(monkeypatch, token_path: Path, token: str = "secret"):
    token_path.write_text(token, encoding="utf-8")
    monkeypatch.setenv("SNTNL_JOBS_TOKEN_PATH", str(token_path))
    spec = importlib.util.spec_from_file_location(
        f"jobs4070_server_under_test_{uuid.uuid4().hex}",
        SERVER_PATH,
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _client_for(server_module, runner, tmp_path):
    fastapi = pytest.importorskip("fastapi")
    pytest.importorskip("fastapi.testclient")
    from fastapi.testclient import TestClient

    app = server_module.create_app(
        runner=runner,
        gpu_info={"gpu": "RTX 4070", "vram_mb": 12282},
        log_dir=tmp_path / "logs",
    )
    assert isinstance(app, fastapi.FastAPI)
    return TestClient(app)


class RecordingRunner:
    def __init__(self, *, exit_code=0, delay=0.0):
        self.exit_code = exit_code
        self.delay = delay
        self.calls = []

    def __call__(self, argv, *, env, log_path):
        self.calls.append((list(argv), dict(env), Path(log_path)))
        if self.delay:
            time.sleep(self.delay)
        Path(log_path).write_text("runner output\n", encoding="utf-8")
        return self.exit_code


def _auth(token="secret"):
    return {"Authorization": f"Bearer {token}"}


def _wait_for_terminal(client, job_id):
    for _ in range(50):
        status = client.get(f"/jobs/{job_id}", headers=_auth()).json()
        if status["status"] != "running":
            return status
        time.sleep(0.01)
    return status


def test_token_required_for_health_and_jobs(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token")
    client = _client_for(server, RecordingRunner(), tmp_path)

    assert client.get("/health").status_code == 401
    assert client.post("/jobs", json={"kind": "ollama-pull", "model": "qwen2.5:7b", "digest": ""}).status_code == 401


def test_health_returns_cached_gpu_info(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token")
    client = _client_for(server, RecordingRunner(), tmp_path)

    response = client.get("/health", headers=_auth())

    assert response.status_code == 200
    assert response.json() == {"ok": True, "gpu": "RTX 4070", "vram_mb": 12282}


def test_unknown_kind_returns_422(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token")
    client = _client_for(server, RecordingRunner(), tmp_path)

    response = client.post("/jobs", headers=_auth(), json={"kind": "shell", "cmd": "date"})

    assert response.status_code == 422


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "hf-download", "repo_id": "bad", "revision": "rev1", "include": ["*.gguf"], "files": {"model.gguf": GOOD_SHA}, "cache_root": ""},
        {"kind": "hf-download", "repo_id": "Org/Repo", "revision": "../main", "include": ["*.gguf"], "files": {"model.gguf": GOOD_SHA}, "cache_root": ""},
        {"kind": "hf-download", "repo_id": "Org/Repo", "revision": "rev1", "include": ["*.gguf;rm"], "files": {"model.gguf": GOOD_SHA}, "cache_root": ""},
        {"kind": "hf-download", "repo_id": "Org/Repo", "revision": "rev1", "include": ["*.gguf"], "files": {"model.gguf": "bad"}, "cache_root": ""},
    ],
)
def test_hf_download_field_validation(monkeypatch, tmp_path, payload):
    server = _load_server(monkeypatch, tmp_path / "token")
    client = _client_for(server, RecordingRunner(), tmp_path)

    response = client.post("/jobs", headers=_auth(), json=payload)

    assert response.status_code == 422


def test_hf_download_builds_list_argv_and_verify_failure_marks_failed(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token")
    runner = RecordingRunner(exit_code=0)
    client = _client_for(server, runner, tmp_path)
    payload = {
        "kind": "hf-download",
        "repo_id": "Org/Repo",
        "revision": "rev-1",
        "include": ["*.safetensors", "config.json"],
        "files": {"model.safetensors": GOOD_SHA},
        "cache_root": str(tmp_path / "hf-cache"),
    }

    response = client.post("/jobs", headers=_auth(), json=payload)

    assert response.status_code == 200
    job_id = response.json()["job_id"]
    status = _wait_for_terminal(client, job_id)
    assert status["status"] == "failed"
    assert status["exit_code"] == 1
    assert "VERIFY FAIL model.safetensors" in status["log_tail"]
    assert runner.calls[0][0] == [
        "hf",
        "download",
        "Org/Repo",
        "--revision",
        "rev-1",
        "--include",
        "*.safetensors",
        "--include",
        "config.json",
    ]
    assert runner.calls[0][1]["HF_HOME"] == str(tmp_path / "hf-cache")
    assert "shell=True" not in SERVER_PATH.read_text(encoding="utf-8")


def test_ollama_pull_requires_digest_and_pinnable_ref(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token")
    client = _client_for(server, RecordingRunner(), tmp_path)

    missing_digest = client.post(
        "/jobs",
        headers=_auth(),
        json={"kind": "ollama-pull", "model": "qwen2.5:7b", "digest": ""},
    )
    unpinnable_ref = client.post(
        "/jobs",
        headers=_auth(),
        json={"kind": "ollama-pull", "model": "hf.co/org/repo:Q4_K_M", "digest": "b" * 64},
    )

    assert missing_digest.status_code == 422
    assert unpinnable_ref.status_code == 422


def test_ollama_pull_pulls_tag_and_verifies_manifest(monkeypatch, tmp_path):
    import hashlib

    server = _load_server(monkeypatch, tmp_path / "token")
    models_dir = tmp_path / "ollama-models"
    manifest = models_dir / "manifests" / "registry.ollama.ai" / "library" / "qwen2.5" / "7b"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(b"manifest-bytes")
    digest = hashlib.sha256(b"manifest-bytes").hexdigest()
    monkeypatch.setenv("OLLAMA_MODELS", str(models_dir))
    runner = RecordingRunner()
    client = _client_for(server, runner, tmp_path)

    ok = client.post(
        "/jobs",
        headers=_auth(),
        json={"kind": "ollama-pull", "model": "qwen2.5:7b", "digest": digest},
    )
    assert ok.status_code == 200
    status = _wait_for_terminal(client, ok.json()["job_id"])
    assert status["status"] == "done"
    assert "VERIFY OK qwen2.5:7b digest pinned" in status["log_tail"]
    # The tag is pulled plain: ollama rejects name@sha256 pull syntax
    # (verified on 0.31.1); the pin is enforced by the manifest hash above.
    assert runner.calls[0][0] == ["ollama", "pull", "qwen2.5:7b"]

    mismatched = client.post(
        "/jobs",
        headers=_auth(),
        json={"kind": "ollama-pull", "model": "qwen2.5:7b", "digest": "c" * 64},
    )
    status = _wait_for_terminal(client, mismatched.json()["job_id"])
    assert status["status"] == "failed"
    assert "manifest digest mismatch" in status["log_tail"]


def test_single_job_at_a_time(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token")
    runner = RecordingRunner(delay=0.2)
    client = _client_for(server, runner, tmp_path)

    first = client.post(
        "/jobs",
        headers=_auth(),
        json={"kind": "ollama-pull", "model": "qwen2.5:7b", "digest": "b" * 64},
    )
    second = client.post(
        "/jobs",
        headers=_auth(),
        json={"kind": "ollama-pull", "model": "llama3.2:latest", "digest": "c" * 64},
    )

    assert first.status_code == 200
    assert second.status_code == 409


class _FakeProcess:
    def __init__(self, pid, name, cpu_percent, memory_percent):
        self.pid = pid
        self._name = name
        self._cpu_percent = cpu_percent
        self._memory_percent = memory_percent

    def oneshot(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def name(self):
        return self._name

    def cpu_percent(self, interval=0):
        assert interval == 0
        return self._cpu_percent

    def memory_percent(self):
        return self._memory_percent


def test_metrics_returns_cpu_memory_gpu_and_top_processes(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token")
    calls = []

    fake_psutil = type(
        "FakePsutil",
        (),
        {
            "cpu_percent": staticmethod(lambda interval=0: 55.5),
            "virtual_memory": staticmethod(lambda: type("Mem", (), {"percent": 61.2})()),
            "sensors_temperatures": staticmethod(
                lambda: {
                    "coretemp": [
                        type("Temp", (), {"label": "Core 0", "current": 60.0})(),
                        type("Temp", (), {"label": "Package id 0", "current": 68.0})(),
                    ]
                }
            ),
            "process_iter": staticmethod(
                lambda attrs=None: [
                    _FakeProcess(222, "python", 71.5, 4.2),
                    _FakeProcess(333, "ollama", 12.0, 2.3),
                ]
            ),
        },
    )

    class _Completed:
        def __init__(self, stdout):
            self.returncode = 0
            self.stdout = stdout
            self.stderr = ""

    def _run(argv, **kwargs):
        calls.append((argv, kwargs))
        if "--query-gpu=utilization.gpu,temperature.gpu" in argv:
            return _Completed("87, 54\n")
        if "--query-compute-apps=pid,process_name,used_memory" in argv:
            return _Completed("444, python, 2048\n555, blender, 1024\n")
        raise AssertionError(f"unexpected argv: {argv}")

    monkeypatch.setattr(server, "psutil", fake_psutil, raising=False)
    monkeypatch.setattr(server, "shutil", type("Shutil", (), {"which": staticmethod(lambda name: "/usr/bin/nvidia-smi")}), raising=False)
    monkeypatch.setattr(server.subprocess, "run", _run)
    client = _client_for(server, RecordingRunner(), tmp_path)

    response = client.get("/metrics", headers=_auth())

    assert response.status_code == 200
    assert response.json() == {
        "cpu": {"percent": 55.5, "temp_c": 68.0},
        "memory": {"percent": 61.2},
        "gpu": {"percent": 87.0, "temp_c": 54.0},
        "top_cpu": [
            {"pid": 222, "name": "python", "cpu_percent": 71.5, "memory_percent": 4.2},
            {"pid": 333, "name": "ollama", "cpu_percent": 12.0, "memory_percent": 2.3},
        ],
        "top_gpu": [
            {"pid": 444, "name": "python", "used_memory_mb": 2048},
            {"pid": 555, "name": "blender", "used_memory_mb": 1024},
        ],
    }
    assert all(call[1]["timeout"] == 3 for call in calls)
    assert all(call[1]["shell"] is False for call in calls)


def test_kill_requires_pid_in_own_snapshot_and_guards_protected_pids(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token")
    client = _client_for(server, RecordingRunner(), tmp_path)
    killed = []
    monkeypatch.setattr(server.os, "getpid", lambda: 999)
    monkeypatch.setattr(server.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    monkeypatch.setattr(server, "signal", type("Signal", (), {"SIGTERM": 15}), raising=False)

    monkeypatch.setattr(
        server,
        "_metrics_snapshot",
        lambda: {"top_cpu": [{"pid": 321, "name": "python"}], "top_gpu": []},
        raising=False,
    )
    ok = client.post("/kill", headers=_auth(), json={"pid": 321})
    missing = client.post("/kill", headers=_auth(), json={"pid": 654})
    bad = client.post("/kill", headers=_auth(), json={"pid": "321"})

    assert ok.status_code == 200
    assert ok.json() == {"ok": True, "pid": 321}
    assert killed == [(321, 15)]
    assert missing.status_code == 404
    assert bad.status_code == 400

    monkeypatch.setattr(
        server,
        "_metrics_snapshot",
        lambda: {"top_cpu": [{"pid": 1, "name": "init"}, {"pid": 999, "name": "server"}], "top_gpu": []},
        raising=False,
    )
    assert client.post("/kill", headers=_auth(), json={"pid": 1}).status_code == 400
    assert client.post("/kill", headers=_auth(), json={"pid": 999}).status_code == 400
    assert killed == [(321, 15)]


def test_containers_endpoint_is_token_gated_and_lists_runtime(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token")
    client = _client_for(server, RecordingRunner(), tmp_path)
    monkeypatch.setattr(
        server,
        "_container_listing",
        lambda: {"runtime": "docker", "containers": [{"name": "emu", "image": "android", "status": "Up"}]},
        raising=False,
    )

    denied = client.get("/containers")
    ok = client.get("/containers", headers=_auth())

    assert denied.status_code == 401
    assert ok.status_code == 200
    assert ok.json()["runtime"] == "docker"
    assert ok.json()["containers"][0]["name"] == "emu"


def test_ports_endpoint_is_token_gated_and_mirrors_local_shape(monkeypatch, tmp_path):
    server = _load_server(monkeypatch, tmp_path / "token")
    client = _client_for(server, RecordingRunner(), tmp_path)
    monkeypatch.setattr(
        server,
        "_listening_ports",
        lambda: [{
            "port": 11434, "address": "127.0.0.1", "pid": 42, "process": "ollama",
            "cmd": None, "hint": None, "loopback": True,
        }],
        raising=False,
    )

    denied = client.get("/ports")
    ok = client.get("/ports", headers=_auth())

    assert denied.status_code == 401
    assert ok.status_code == 200
    payload = ok.json()
    assert payload["available"] is True
    assert payload["ports"][0]["port"] == 11434
    assert set(payload["ports"][0]) == {"port", "address", "pid", "process", "cmd", "hint", "loopback"}
