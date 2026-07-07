"""Small JSON lockfile for pinned model downloads."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any


def _lock_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    return Path(os.environ.get("DATA_DIR", "data")) / "models.lock.json"


def load(*, path: str | Path | None = None) -> dict[str, dict[str, Any]]:
    lock_path = _lock_path(path)
    if not lock_path.exists():
        return {}
    data = json.loads(lock_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict)}


def get(model_id: str, *, path: str | Path | None = None) -> dict[str, Any] | None:
    return load(path=path).get(model_id)


def record(entry: dict[str, Any], *, path: str | Path | None = None) -> None:
    model_id = str(entry.get("model_id") or entry.get("repo_id") or "").strip()
    if not model_id:
        raise ValueError("model lock entry requires model_id")
    lock_path = _lock_path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    data = load(path=lock_path)
    data[model_id] = dict(entry)
    tmp_path = lock_path.with_name(f"{lock_path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex}")
    try:
        tmp_path.write_text(
            json.dumps(data, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp_path, lock_path)
    finally:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception:
            pass
