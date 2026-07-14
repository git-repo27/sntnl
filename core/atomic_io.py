"""Atomic JSON file writes.

Use this everywhere a JSON config file is persisted. A plain `open("w") +
json.dump` truncates the file on first write and only fills it with new
content afterwards — a kill -9 / power loss / OOM in between produces a
truncated or empty file. For password DBs (`auth.json`) and live state
(`sessions.json`, `settings.json`, `integrations.json`, `cookbook_state.json`),
that's a data-loss event.

`atomic_write_json` writes to a unique sibling tmp file, fsyncs, then
`os.replace`s into place. On POSIX `os.replace` is atomic on the same
filesystem. Callers persisting secrets can request an explicit owner-only
mode without changing the ordinary umask-based behavior for other files.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from typing import Any, Callable, Optional, TextIO


def _open_unique_tmp(path: str, mode: Optional[int]) -> tuple[str, int]:
    """Create a collision-free sibling temp file and return ``(path, fd)``."""
    directory = os.path.dirname(path) or "."
    basename = os.path.basename(path)
    create_mode = 0o666 if mode is None else mode

    # UUIDs make concurrent writers in one process safe; PID and thread ID
    # keep the filenames useful when diagnosing an interrupted write.
    while True:
        tmp = os.path.join(
            directory,
            f"{basename}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}",
        )
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, create_mode)
        except FileExistsError:  # pragma: no cover - UUID collision is theoretical
            continue
        try:
            if mode is not None:
                # Apply the requested mode exactly rather than allowing an
                # unusual process umask to strip owner permissions.
                if hasattr(os, "fchmod"):
                    os.fchmod(fd, mode)
                else:  # pragma: no cover - Windows has no POSIX mode contract
                    os.chmod(tmp, mode)
            return tmp, fd
        except Exception:
            os.close(fd)
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


def _atomic_write(
    path: str,
    writer: Callable[[TextIO], None],
    *,
    mode: Optional[int],
) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp, fd = _open_unique_tmp(path, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            fd = -1  # ownership transferred to the file object
            writer(f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(
    path: str,
    data: Any,
    *,
    indent: Optional[int] = None,
    mode: Optional[int] = None,
) -> None:
    """Atomically persist `data` as JSON at `path`.

    ``mode`` applies an exact permission mode to the replacement file. Leave
    it unset for the normal process-umask behavior used by non-secret config.
    """
    _atomic_write(path, lambda f: json.dump(data, f, indent=indent), mode=mode)


def atomic_write_text(path: str, text: str, *, mode: Optional[int] = None) -> None:
    if not isinstance(text, str):
        raise TypeError("atomic_write_text expects a string")
    _atomic_write(path, lambda f: f.write(text), mode=mode)
