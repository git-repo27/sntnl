import json

from src import model_lock


def test_model_lock_missing_file_loads_empty(tmp_path):
    path = tmp_path / "models.lock.json"

    assert model_lock.load(path=path) == {}
    assert model_lock.get("Qwen/Qwen3-8B", path=path) is None


def test_model_lock_round_trip_records_model_by_id(tmp_path):
    path = tmp_path / "models.lock.json"
    entry = {
        "model_id": "Qwen/Qwen3-8B",
        "kind": "hf",
        "repo_id": "Qwen/Qwen3-8B",
        "revision": "abc123",
        "files": {"model.safetensors": "f" * 64},
        "pinned_at": "2026-07-07T12:00:00Z",
        "target_host": "local",
        "cache_root": "",
    }

    model_lock.record(entry, path=path)

    assert model_lock.get("Qwen/Qwen3-8B", path=path) == entry
    assert model_lock.load(path=path) == {"Qwen/Qwen3-8B": entry}
    assert json.loads(path.read_text(encoding="utf-8")) == {"Qwen/Qwen3-8B": entry}


def test_model_lock_atomic_write_does_not_leave_partial_file(tmp_path, monkeypatch):
    path = tmp_path / "models.lock.json"
    model_lock.record(
        {
            "model_id": "stable/model",
            "kind": "hf",
            "repo_id": "stable/model",
            "revision": "old",
            "files": {},
            "pinned_at": "2026-07-07T12:00:00Z",
            "target_host": "local",
            "cache_root": "",
        },
        path=path,
    )

    original_replace = model_lock.os.replace

    def fail_replace(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(model_lock.os, "replace", fail_replace)
    try:
        try:
            model_lock.record(
                {
                    "model_id": "stable/model",
                    "kind": "hf",
                    "repo_id": "stable/model",
                    "revision": "new",
                    "files": {"model.gguf": "a" * 64},
                    "pinned_at": "2026-07-07T12:01:00Z",
                    "target_host": "local",
                    "cache_root": "",
                },
                path=path,
            )
        except OSError:
            pass
    finally:
        monkeypatch.setattr(model_lock.os, "replace", original_replace)

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["stable/model"]["revision"] == "old"
    assert not any(p.name.startswith("models.lock.json.tmp") for p in tmp_path.iterdir())
