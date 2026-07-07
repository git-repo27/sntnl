import json

import pytest
from fastapi import HTTPException
from starlette.requests import Request

import routes.cookbook_routes as cookbook_routes
from routes.cookbook_helpers import ModelDownloadRequest, _validate_include
from src import model_lock


def _model_download_endpoint():
    router = cookbook_routes.setup_cookbook_routes()
    for route in router.routes:
        if route.path == "/api/model/download" and "POST" in route.methods:
            return route.endpoint
    raise AssertionError("POST /api/model/download route not found")


def _admin_request() -> Request:
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/model/download",
            "headers": [],
            "state": {},
        }
    )
    request.state.current_user = "admin"
    return request


class _FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeHttpx:
    def __init__(self, *, revision="abc123", tree=None, fail_on_get=False):
        self.revision = revision
        self.tree = tree or []
        self.fail_on_get = fail_on_get
        self.calls = []

    def Client(self, *args, **kwargs):
        outer = self

        class _Client:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def get(self, url):
                if outer.fail_on_get:
                    raise AssertionError(f"unexpected HF API call: {url}")
                outer.calls.append(url)
                if "/tree/" in url:
                    return _FakeResponse(200, outer.tree)
                return _FakeResponse(200, {"sha": outer.revision})

        return _Client()


class _Stderr:
    async def read(self):
        return b""


class _Process:
    returncode = 0
    stderr = _Stderr()

    async def wait(self):
        return None


def _latest_download_script(tmp_path):
    scripts = sorted(p for p in tmp_path.glob("cookbook-*.sh") if "_run" not in p.name)
    assert scripts
    return max(scripts, key=lambda p: p.stat().st_mtime_ns).read_text(encoding="utf-8")


def _prepare_download_route(monkeypatch, tmp_path, fake_httpx=None):
    launched = []

    async def binary_available(binary, remote, ssh_port, **kwargs):
        return True

    async def launch(command, **kwargs):
        launched.append(command)
        return _Process()

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(cookbook_routes, "require_admin", lambda request: None)
    monkeypatch.setattr(cookbook_routes, "TMUX_LOG_DIR", tmp_path)
    monkeypatch.setattr(cookbook_routes, "IS_WINDOWS", False)
    monkeypatch.setattr(cookbook_routes, "_binary_available", binary_available)
    monkeypatch.setattr(cookbook_routes.asyncio, "create_subprocess_shell", launch)
    monkeypatch.setattr(cookbook_routes, "load_stored_hf_token", lambda **kwargs: "")
    monkeypatch.setattr(cookbook_routes, "_local_ollama_docker_fallback_available", lambda: False)
    monkeypatch.setattr(cookbook_routes, "_local_ollama_docker_access_blocked", lambda: False)
    if fake_httpx is not None:
        monkeypatch.setattr(cookbook_routes, "httpx", fake_httpx, raising=False)
    return _model_download_endpoint(), launched


@pytest.mark.asyncio
async def test_hf_download_pins_revision_records_lock_and_reuses_without_api(monkeypatch, tmp_path):
    tree = [
        {
            "path": "model.safetensors",
            "size": 123,
            "lfs": {"oid": "f" * 64},
        },
        {"path": "config.json", "size": 12},
    ]
    fake_httpx = _FakeHttpx(revision="revabc", tree=tree)
    endpoint, _launched = _prepare_download_route(monkeypatch, tmp_path, fake_httpx)

    response = await endpoint(
        _admin_request(),
        ModelDownloadRequest(repo_id="TestOrg/TestModel", local_dir="/models/cache"),
    )

    assert response["ok"] is True
    script = _latest_download_script(tmp_path)
    assert "hf download TestOrg/TestModel --revision revabc" in script
    assert "VERIFY OK" in script
    assert "VERIFY FAIL" in script
    assert 'sha256sum "$_odysseus_blob"' in script
    assert "sha256 mismatch" in script
    assert "model.safetensors" in script
    assert "f" * 64 in script
    assert len(fake_httpx.calls) == 2

    locked = model_lock.get("TestOrg/TestModel")
    assert locked["revision"] == "revabc"
    assert locked["files"] == {"model.safetensors": "f" * 64}
    assert locked["target_host"] == "local"
    assert locked["cache_root"] == "/models/cache"

    second_httpx = _FakeHttpx(fail_on_get=True)
    monkeypatch.setattr(cookbook_routes, "httpx", second_httpx, raising=False)
    await endpoint(
        _admin_request(),
        ModelDownloadRequest(repo_id="TestOrg/TestModel", local_dir="/models/cache"),
    )

    second_script = _latest_download_script(tmp_path)
    assert "hf download TestOrg/TestModel --revision revabc" in second_script
    assert second_httpx.calls == []


@pytest.mark.asyncio
async def test_hf_pickle_only_repo_is_rejected_with_diagnosis(monkeypatch, tmp_path):
    endpoint, _launched = _prepare_download_route(
        monkeypatch,
        tmp_path,
        _FakeHttpx(
            revision="revpickle",
            tree=[{"path": "pytorch_model.bin", "size": 123, "lfs": {"oid": "a" * 64}}],
        ),
    )

    with pytest.raises(HTTPException) as exc:
        await endpoint(_admin_request(), ModelDownloadRequest(repo_id="Bad/PickleOnly"))

    assert exc.value.status_code == 422
    assert "pickle" in str(exc.value.detail).lower()
    assert "GGUF" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_hf_mixed_repo_forces_safe_include_filter(monkeypatch, tmp_path):
    endpoint, _launched = _prepare_download_route(
        monkeypatch,
        tmp_path,
        _FakeHttpx(
            revision="revmixed",
            tree=[
                {"path": "model.safetensors", "size": 123, "lfs": {"oid": "b" * 64}},
                {"path": "pytorch_model.bin", "size": 456, "lfs": {"oid": "c" * 64}},
                {"path": "tokenizer.json", "size": 12},
            ],
        ),
    )

    response = await endpoint(_admin_request(), ModelDownloadRequest(repo_id="Mixed/Repo"))

    assert response["ok"] is True
    script = _latest_download_script(tmp_path)
    assert "--include '*.safetensors'" in script
    assert "--include '*.gguf'" in script
    assert "--include '*.bin'" not in script


def test_validate_include_rejects_pickle_class_extensions():
    for pattern in ["*.bin", "weights.pt", "model.pth", "archive.pkl", "checkpoint.ckpt"]:
        with pytest.raises(HTTPException):
            _validate_include(pattern)


@pytest.mark.asyncio
async def test_ollama_download_emits_digest_probe_and_reuses_digest_pin(monkeypatch, tmp_path):
    endpoint, _launched = _prepare_download_route(monkeypatch, tmp_path)

    response = await endpoint(
        _admin_request(),
        ModelDownloadRequest(repo_id="qwen2.5:7b", backend="ollama"),
    )

    assert response["ok"] is True
    script = _latest_download_script(tmp_path)
    assert "ollama pull qwen2.5:7b" in script
    assert "OLLAMA_DIGEST qwen2.5:7b" in script

    model_lock.record(
        {
            "model_id": "qwen2.5:7b",
            "kind": "ollama",
            "repo_id": "qwen2.5:7b",
            "digest": "d" * 64,
            "files": {},
            "pinned_at": "2026-07-07T12:00:00Z",
            "target_host": "local",
            "cache_root": "",
        }
    )

    await endpoint(
        _admin_request(),
        ModelDownloadRequest(repo_id="qwen2.5:7b", backend="ollama"),
    )

    pinned_script = _latest_download_script(tmp_path)
    assert "ollama pull qwen2.5:7b@sha256:" + ("d" * 64) in pinned_script
