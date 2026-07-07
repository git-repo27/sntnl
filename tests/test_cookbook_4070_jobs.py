import json
from pathlib import Path

import pytest
from starlette.requests import Request

import routes.cookbook_routes as cookbook_routes
from routes.cookbook_helpers import ModelDownloadRequest
from src import model_lock


ROOT = Path(__file__).resolve().parents[1]
COOKBOOK_JS = ROOT / "static" / "js" / "cookbook.js"
HWFIT_JS = ROOT / "static" / "js" / "cookbook-hwfit.js"


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text if text is not None else json.dumps(self._payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeHfHttpx:
    def __init__(self):
        self.calls = []

    def Client(self, *args, **kwargs):
        outer = self

        class _Client:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def get(self, url):
                outer.calls.append(url)
                if "/tree/" in url:
                    return _FakeResponse(
                        200,
                        [
                            {"path": "model.safetensors", "size": 123, "lfs": {"oid": "c" * 64}},
                            {"path": "config.json", "size": 12},
                        ],
                    )
                return _FakeResponse(200, {"sha": "rev4070"})

        return _Client()


class _FakeAsyncClient:
    posts = []
    gets = []

    def __init__(self, *args, **kwargs):
        self.kwargs = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        return _FakeResponse(200, {"job_id": "job-4070"})

    async def get(self, url, **kwargs):
        self.gets.append((url, kwargs))
        return _FakeResponse(200, {"status": "done", "exit_code": 0, "log_tail": "VERIFY OK 1 files\nDOWNLOAD_OK"})


class _FakeRouteHttpx(_FakeHfHttpx):
    AsyncClient = _FakeAsyncClient


def _route_endpoint(path: str, method: str):
    router = cookbook_routes.setup_cookbook_routes()
    for route in router.routes:
        if route.path == path and method in route.methods:
            return route.endpoint
    raise AssertionError(f"{method} {path} route not found")


def _admin_request(path="/api/model/download", method="POST") -> Request:
    request = Request({"type": "http", "method": method, "path": path, "headers": [], "state": {}})
    request.state.current_user = "admin"
    return request


def _prepare_route(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    token_path = tmp_path / "jobs-token"
    token_path.write_text("jobs-secret", encoding="utf-8")
    monkeypatch.setattr(cookbook_routes, "require_admin", lambda request: None)
    monkeypatch.setattr(cookbook_routes, "TMUX_LOG_DIR", tmp_path)
    monkeypatch.setattr(cookbook_routes, "load_stored_hf_token", lambda **kwargs: "")
    monkeypatch.setattr(cookbook_routes, "_settings_getter", lambda key, default=None: str(token_path) if key == "cookbook_jobs_token_path" else default)
    monkeypatch.setattr(cookbook_routes, "httpx", _FakeRouteHttpx(), raising=False)
    _FakeAsyncClient.posts = []
    _FakeAsyncClient.gets = []
    return _route_endpoint("/api/model/download", "POST")


@pytest.mark.asyncio
async def test_target_4070_posts_pinned_hf_job_and_writes_lock_without_runner_or_ssh(monkeypatch, tmp_path):
    endpoint = _prepare_route(monkeypatch, tmp_path)

    response = await endpoint(
        _admin_request(),
        ModelDownloadRequest(repo_id="Org/Repo", target="4070", local_dir="/models/cache"),
    )

    assert response == {"ok": True, "session_id": "job-4070", "job_id": "job-4070", "target": "4070"}
    assert _FakeAsyncClient.posts == [
        (
            "http://127.0.0.1:17014/jobs",
            {
                "headers": {"Authorization": "Bearer jobs-secret"},
                "json": {
                    "kind": "hf-download",
                    "repo_id": "Org/Repo",
                    "revision": "rev4070",
                    "include": ["*.gguf", "*.safetensors", "*.json", "*.txt", "*.model"],
                    "files": {"model.safetensors": "c" * 64},
                    "cache_root": "/models/cache",
                },
            },
        )
    ]
    locked = model_lock.get("Org/Repo")
    assert locked["target_host"] == "4070"
    assert locked["revision"] == "rev4070"
    assert locked["cache_root"] == "/models/cache"
    assert list(tmp_path.glob("cookbook-*.sh")) == []


@pytest.mark.asyncio
async def test_target_4070_posts_ollama_job_with_digest_pin(monkeypatch, tmp_path):
    endpoint = _prepare_route(monkeypatch, tmp_path)
    model_lock.record(
        {
            "model_id": "qwen2.5:7b",
            "kind": "ollama",
            "repo_id": "qwen2.5:7b",
            "digest": "d" * 64,
            "files": {},
            "pinned_at": "2026-07-07T12:00:00Z",
            "target_host": "4070",
            "cache_root": "",
        }
    )

    response = await endpoint(
        _admin_request(),
        ModelDownloadRequest(repo_id="qwen2.5:7b", backend="ollama", target="4070"),
    )

    assert response["ok"] is True
    assert _FakeAsyncClient.posts[0][1]["json"] == {
        "kind": "ollama-pull",
        "model": "qwen2.5:7b",
        "digest": "d" * 64,
    }


@pytest.mark.asyncio
async def test_target_4070_resolves_registry_digest_when_unlocked(monkeypatch, tmp_path):
    endpoint = _prepare_route(monkeypatch, tmp_path)
    monkeypatch.setattr(
        cookbook_routes, "_resolve_ollama_registry_digest", lambda model_id: "e" * 64
    )

    response = await endpoint(
        _admin_request(),
        ModelDownloadRequest(repo_id="qwen2.5:7b", backend="ollama", target="4070"),
    )

    assert response["ok"] is True
    assert _FakeAsyncClient.posts[0][1]["json"]["digest"] == "e" * 64
    locked = model_lock.get("qwen2.5:7b")
    assert locked["digest"] == "e" * 64
    assert locked["target_host"] == "4070"


@pytest.mark.asyncio
async def test_target_4070_refuses_unpinnable_ollama_ref(monkeypatch, tmp_path):
    endpoint = _prepare_route(monkeypatch, tmp_path)

    response = await endpoint(
        _admin_request(),
        ModelDownloadRequest(repo_id="hf.co/org/repo:Q4_K_M", backend="ollama", target="4070"),
    )

    assert response["ok"] is False
    assert "digest-pinned" in response["error"] or "pinnable" in response["error"]
    assert _FakeAsyncClient.posts == []


@pytest.mark.asyncio
async def test_4070_status_branch_consumes_job_status(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    token_path = tmp_path / "jobs-token"
    token_path.write_text("jobs-secret", encoding="utf-8")
    state_path = tmp_path / "cookbook_state.json"
    state_path.write_text(
        json.dumps(
            {
                "tasks": [
                    {
                        "sessionId": "job-4070",
                        "type": "download",
                        "name": "Repo",
                        "status": "running",
                        "payload": {"target": "4070", "repo_id": "Org/Repo", "local_dir": "/models/cache"},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(cookbook_routes, "COOKBOOK_STATE_FILE", str(state_path))
    monkeypatch.setattr(cookbook_routes, "require_admin", lambda request: None)
    monkeypatch.setattr(cookbook_routes, "_settings_getter", lambda key, default=None: str(token_path) if key == "cookbook_jobs_token_path" else default)

    class _StatusClient:
        def __init__(self, *args, **kwargs):
            self.kwargs = kwargs

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get(self, url, **kwargs):
            _FakeAsyncClient.gets.append((url, kwargs))
            return _FakeResponse(200, {"status": "done", "exit_code": 0, "log_tail": "VERIFY OK 1 files\nDOWNLOAD_OK"})

    monkeypatch.setattr(cookbook_routes.httpx, "Client", _StatusClient)
    _FakeAsyncClient.gets = []

    endpoint = _route_endpoint("/api/cookbook/tasks/status", "GET")
    response = await endpoint(_admin_request("/api/cookbook/tasks/status", "GET"))

    assert _FakeAsyncClient.gets[0][0] == "http://127.0.0.1:17014/jobs/job-4070"
    task = response["tasks"][0]
    assert task["status"] == "completed"
    assert task["output_tail"] == "VERIFY OK 1 files\nDOWNLOAD_OK"
    assert task["remote"] == "4070"


@pytest.mark.asyncio
async def test_cookbook_state_env_includes_4070_health(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    token_path = tmp_path / "jobs-token"
    token_path.write_text("jobs-secret", encoding="utf-8")
    state_path = tmp_path / "cookbook_state.json"
    state_path.write_text(json.dumps({"env": {}}), encoding="utf-8")
    monkeypatch.setattr(cookbook_routes, "COOKBOOK_STATE_FILE", str(state_path))
    monkeypatch.setattr(cookbook_routes, "require_admin", lambda request: None)
    monkeypatch.setattr(cookbook_routes, "_settings_getter", lambda key, default=None: str(token_path) if key == "cookbook_jobs_token_path" else default)

    class _HealthClient:
        def __init__(self, *args, **kwargs):
            self.kwargs = kwargs

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get(self, url, **kwargs):
            assert url == "http://127.0.0.1:17014/health"
            assert kwargs["headers"] == {"Authorization": "Bearer jobs-secret"}
            return _FakeResponse(200, {"ok": True, "gpu": "RTX 4070", "vram_mb": 12282})

    monkeypatch.setattr(cookbook_routes.httpx, "Client", _HealthClient)

    endpoint = _route_endpoint("/api/cookbook/state", "GET")
    response = await endpoint(_admin_request("/api/cookbook/state", "GET"))

    assert response["env"]["target4070Available"] is True
    assert response["env"]["target4070Gpu"] == {"gpu": "RTX 4070", "vram_mb": 12282}


def test_download_target_selector_contract():
    source = COOKBOOK_JS.read_text(encoding="utf-8")

    assert 'id="cookbook-download-target"' in source
    assert "System:" in source
    assert 'value="4070"' in source
    assert "target4070Available" in source
    assert 'payload.target = "4070"' in source


def test_hwfit_uses_4070_gpu_when_target_selected():
    source = HWFIT_JS.read_text(encoding="utf-8")

    assert "target4070Gpu" in source
    assert "cookbook-download-target" in source
    assert "_systemForSelectedDownloadTarget" in source
