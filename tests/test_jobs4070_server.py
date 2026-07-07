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
