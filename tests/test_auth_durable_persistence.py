"""Chunk 3 regressions for durable, owner-only login-session storage."""

import json
import os
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import core.auth as auth_mod


def _fast_manager(tmp_path, monkeypatch):
    monkeypatch.setattr(auth_mod, "_hash_password", lambda value: f"hash:{value}")
    monkeypatch.setattr(
        auth_mod,
        "_verify_password",
        lambda value, hashed: hashed == f"hash:{value}",
    )
    manager = auth_mod.AuthManager(str(tmp_path / "auth.json"))
    assert manager.create_user("alice", "password")
    return manager


def test_concurrent_logins_all_survive_restart(tmp_path, monkeypatch):
    manager = _fast_manager(tmp_path, monkeypatch)
    login_count = 16
    start = threading.Barrier(login_count)
    real_atomic_write = auth_mod._atomic_write_json

    def delayed_atomic_write(path, data, **kwargs):
        # Force an old, smaller snapshot to finish after a newer snapshot when
        # callers do not hold the mutation lock across the write.
        if os.path.basename(path) == "sessions.json":
            time.sleep(max(0, login_count - len(data)) * 0.002)
        return real_atomic_write(path, data, **kwargs)

    monkeypatch.setattr(auth_mod, "_atomic_write_json", delayed_atomic_write)

    def login(_index):
        start.wait(timeout=5)
        return manager.create_session("alice", "password")

    with ThreadPoolExecutor(max_workers=login_count) as pool:
        tokens = list(pool.map(login, range(login_count)))

    assert all(tokens)
    assert len(set(tokens)) == login_count
    persisted = json.loads((tmp_path / "sessions.json").read_text(encoding="utf-8"))
    assert set(persisted) == set(tokens)

    restarted = auth_mod.AuthManager(str(tmp_path / "auth.json"))
    assert set(restarted._sessions) == set(tokens)


def test_second_manager_stale_prune_cannot_erase_returned_login(tmp_path, monkeypatch):
    """A startup prune and live login share one lock per canonical file."""
    live = _fast_manager(tmp_path, monkeypatch)

    # Exercise canonical-path lock lookup, not merely identical path strings.
    alias_dir = tmp_path / "alias"
    alias_dir.mkdir()
    alias_auth_path = os.path.join(str(alias_dir), "..", "auth.json")
    loader = auth_mod.AuthManager(alias_auth_path)

    sessions_path = tmp_path / "sessions.json"
    sessions_path.write_text(
        json.dumps(
            {"expired": {"username": "alice", "expiry": time.time() - 1}}
        ),
        encoding="utf-8",
    )

    real_atomic_write = auth_mod._atomic_write_json
    stale_write_started = threading.Event()
    release_stale_write = threading.Event()

    def controlled_atomic_write(path, data, **kwargs):
        if (
            os.path.basename(path) == "sessions.json"
            and not data
            and threading.current_thread().name == "stale-pruner"
        ):
            stale_write_started.set()
            assert release_stale_write.wait(timeout=5)
        return real_atomic_write(path, data, **kwargs)

    monkeypatch.setattr(auth_mod, "_atomic_write_json", controlled_atomic_write)

    prune_thread = threading.Thread(
        target=loader._load_sessions,
        name="stale-pruner",
    )
    prune_thread.start()
    assert stale_write_started.wait(timeout=5)

    login_result = {}
    login_finished = threading.Event()

    def login():
        login_result["token"] = live.create_session("alice", "password")
        login_finished.set()

    login_thread = threading.Thread(target=login, name="live-login")
    login_thread.start()

    # With the old instance-local locks the login can finish first, after which
    # the paused stale prune overwrites it. Keep that ordering deterministic so
    # this regression fails by losing the returned token rather than hanging.
    locks_are_shared = live._sessions_lock is loader._sessions_lock
    if not locks_are_shared:
        assert login_finished.wait(timeout=5)
    release_stale_write.set()

    prune_thread.join(timeout=5)
    login_thread.join(timeout=5)
    assert not prune_thread.is_alive()
    assert not login_thread.is_alive()
    assert locks_are_shared

    token = login_result["token"]
    assert token
    persisted = json.loads(sessions_path.read_text(encoding="utf-8"))
    assert token in persisted

    restarted = auth_mod.AuthManager(str(tmp_path / "auth.json"))
    assert token in restarted._sessions


def test_concurrent_logins_from_distinct_managers_share_one_snapshot(
    tmp_path, monkeypatch
):
    first = _fast_manager(tmp_path, monkeypatch)
    second = auth_mod.AuthManager(str(tmp_path / "." / "auth.json"))
    start = threading.Barrier(2)

    def login(manager):
        start.wait(timeout=5)
        return manager.create_session("alice", "password")

    with ThreadPoolExecutor(max_workers=2) as pool:
        tokens = list(pool.map(login, (first, second)))

    assert all(tokens)
    assert first._sessions is second._sessions
    persisted = json.loads(
        (tmp_path / "sessions.json").read_text(encoding="utf-8")
    )
    assert set(tokens).issubset(persisted)


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits only")
def test_new_auth_and_session_files_are_owner_only_under_022_umask(
    tmp_path, monkeypatch
):
    previous_umask = os.umask(0o022)
    try:
        manager = _fast_manager(tmp_path, monkeypatch)
        assert manager.create_session("alice", "password")
    finally:
        os.umask(previous_umask)

    assert stat.S_IMODE((tmp_path / "auth.json").stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "sessions.json").stat().st_mode) == 0o600


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits only")
def test_existing_auth_and_session_files_are_relocked_on_startup(tmp_path):
    auth_path = tmp_path / "auth.json"
    sessions_path = tmp_path / "sessions.json"
    auth_path.write_text('{"users": {}}', encoding="utf-8")
    sessions_path.write_text(
        json.dumps({"token": {"username": "alice", "expiry": time.time() + 3600}}),
        encoding="utf-8",
    )
    auth_path.chmod(0o644)
    sessions_path.chmod(0o644)

    auth_mod.AuthManager(str(auth_path))

    assert stat.S_IMODE(auth_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(sessions_path.stat().st_mode) == 0o600
