"""Tests for the interactive terminal PTY service."""

import asyncio
import errno
import os
import shutil
import threading
import time

import pytest

from services.terminal import (
    PTY_SUPPORTED,
    TerminalCapacityError,
    TerminalInputError,
    TerminalSession,
    TerminalSessionManager,
    ssh_argv,
)


pytestmark = pytest.mark.skipif(not PTY_SUPPORTED, reason="PTY is not supported on this platform")


def _cat_argv() -> list[str]:
    cat = shutil.which("cat")
    if not cat:
        pytest.skip("cat is required for PTY bridge tests")
    return [cat]


async def _wait_for(predicate, timeout: float = 8.0):
    # Generous upper bound: the predicate polls every 20ms so fast runs stay
    # fast; the margin only matters under load (parallel rigs, service
    # restarts), where PTY spawns have starved 1-3s deadlines before.
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out waiting for condition")


@pytest.mark.asyncio
async def test_terminal_session_opens_bridges_input_resizes_and_closes_child():
    output: list[str] = []

    async def capture(data: str) -> None:
        output.append(data)

    session = TerminalSession(capture, argv=_cat_argv(), idle_timeout_s=30)
    await session.start()
    fd = session.master_fd

    assert session.pid is not None
    assert session.is_running is True
    assert fd is not None

    await session.resize(33, 120)
    await session.write("hello from pty\n")
    await _wait_for(lambda: "hello from pty" in "".join(output))

    await session.close()

    assert session.closed is True
    assert session.is_running is False
    with pytest.raises(OSError):
        os.fstat(fd)


@pytest.mark.asyncio
async def test_terminal_session_declares_color_terminal_env():
    # Under systemd there is no TERM in the service env; the PTY must declare
    # its own capabilities or shells render colorless (the no-ls-colors bug).
    output: list[str] = []

    async def capture(data: str) -> None:
        output.append(data)

    sh = shutil.which("sh")
    if not sh:
        pytest.skip("sh is required")
    session = TerminalSession(
        capture, argv=[sh, "-c", 'printf "T=%s C=%s\\n" "$TERM" "$COLORTERM"'],
        idle_timeout_s=30,
    )
    await session.start()
    try:
        await _wait_for(lambda: "T=xterm-256color C=truecolor" in "".join(output))
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_terminal_session_idle_timeout_closes_inactive_child():
    output: list[str] = []

    async def capture(data: str) -> None:
        output.append(data)

    session = TerminalSession(capture, argv=_cat_argv(), idle_timeout_s=0.05)
    await session.start()

    await _wait_for(lambda: session.closed, timeout=1.0)

    assert "idle timeout" in "".join(output).lower()


@pytest.mark.asyncio
async def test_terminal_manager_enforces_concurrent_session_cap_and_releases_slots():
    async def discard(_data: str) -> None:
        return None

    manager = TerminalSessionManager(max_sessions=1, idle_timeout_s=30)
    first = await manager.create_session(discard, argv=_cat_argv())

    with pytest.raises(TerminalCapacityError):
        await manager.create_session(discard, argv=_cat_argv())

    await manager.close_session(first)
    second = await manager.create_session(discard, argv=_cat_argv())
    await manager.close_session(second)


@pytest.mark.asyncio
async def test_terminal_write_retries_eagain_and_partial_writes(monkeypatch):
    import services.terminal as terminal_module

    session = TerminalSession(lambda _data: None)
    session.master_fd = 123456
    received = bytearray()
    write_calls = 0
    writable_waits = 0

    def fake_write(fd, data):
        nonlocal write_calls
        assert fd == 123456
        write_calls += 1
        if write_calls == 2:
            raise BlockingIOError(errno.EAGAIN, "try again")
        chunk = bytes(data[:3])
        received.extend(chunk)
        return len(chunk)

    def fake_wait_writable(fd, timeout_s=0.2):
        nonlocal writable_waits
        assert fd == 123456
        assert timeout_s == 0.2
        writable_waits += 1
        return True

    monkeypatch.setattr(terminal_module.os, "write", fake_write)
    monkeypatch.setattr(terminal_module, "_wait_writable", fake_wait_writable)

    payload = b"the complete terminal payload"
    await session.write(payload)

    assert bytes(received) == payload
    assert write_calls > 2
    assert writable_waits == 1
    assert session.closed is False
    assert session.master_fd == 123456
    assert session.pending_input_bytes == 0
    session.master_fd = None


@pytest.mark.asyncio
async def test_terminal_write_serializes_concurrent_writers(monkeypatch):
    import services.terminal as terminal_module

    session = TerminalSession(lambda _data: None)
    session.master_fd = 123456
    received = bytearray()
    state_lock = threading.Lock()
    active = 0
    max_active = 0

    def slow_partial_write(_fd, data):
        nonlocal active, max_active
        with state_lock:
            active += 1
            max_active = max(max_active, active)
        try:
            time.sleep(0.005)
            chunk = bytes(data[:1])
            received.extend(chunk)
            return len(chunk)
        finally:
            with state_lock:
                active -= 1

    monkeypatch.setattr(terminal_module.os, "write", slow_partial_write)

    await asyncio.gather(session.write(b"AAAA"), session.write(b"BBBB"))

    assert max_active == 1
    assert bytes(received) in (b"AAAABBBB", b"BBBBAAAA")
    assert session.pending_input_bytes == 0
    session.master_fd = None


@pytest.mark.asyncio
async def test_terminal_write_cancellation_joins_worker_before_unlocking(monkeypatch):
    import services.terminal as terminal_module

    session = TerminalSession(lambda _data: None)
    session.master_fd = 123456
    first_payload = b"first-write"
    second_payload = b"second-write"
    first_entered = threading.Event()
    release_writes = threading.Event()
    state_lock = threading.Lock()
    received: list[bytes] = []
    active = 0
    max_active = 0

    def held_write(_fd, data):
        nonlocal active, max_active
        payload = bytes(data)
        with state_lock:
            active += 1
            max_active = max(max_active, active)
        try:
            if payload == first_payload:
                first_entered.set()
            if not release_writes.wait(timeout=2.0):
                raise AssertionError("timed out waiting to release fake PTY write")
            received.append(payload)
            return len(payload)
        finally:
            with state_lock:
                active -= 1

    monkeypatch.setattr(terminal_module.os, "write", held_write)
    first = asyncio.create_task(session.write(first_payload))
    second = None
    try:
        assert await asyncio.to_thread(first_entered.wait, 1.0)
        assert session.pending_input_bytes == len(first_payload)

        first.cancel()
        second = asyncio.create_task(session.write(second_payload))
        await _wait_for(
            lambda: session.pending_input_bytes
            == len(first_payload) + len(second_payload)
        )

        with state_lock:
            assert active == 1
            assert max_active == 1

        release_writes.set()
        with pytest.raises(asyncio.CancelledError):
            await first
        await second

        assert received == [first_payload, second_payload]
        assert session.pending_input_bytes == 0
        with state_lock:
            assert max_active == 1
    finally:
        release_writes.set()
        tasks = [task for task in (first, second) if task is not None]
        await asyncio.gather(*tasks, return_exceptions=True)
        session.master_fd = None


@pytest.mark.asyncio
async def test_terminal_write_rejects_oversized_frame_without_closing():
    session = TerminalSession(lambda _data: None, max_input_frame_bytes=4)
    session.master_fd = 123456

    with pytest.raises(TerminalInputError, match="4-byte limit"):
        await session.write("abcde")

    assert session.closed is False
    assert session.master_fd == 123456
    assert session.pending_input_bytes == 0
    session.master_fd = None


@pytest.mark.asyncio
async def test_terminal_write_bounds_concurrent_pending_input(monkeypatch):
    session = TerminalSession(
        lambda _data: None,
        max_input_frame_bytes=4,
        max_pending_input_bytes=5,
    )
    session.master_fd = 123456
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_write_all(_fd, _payload):
        started.set()
        await release.wait()

    monkeypatch.setattr(session, "_write_all", slow_write_all)
    first = asyncio.create_task(session.write(b"1234"))
    await started.wait()

    with pytest.raises(TerminalInputError, match="input buffer exceeds 5-byte limit"):
        await session.write(b"56")

    assert session.pending_input_bytes == 4
    assert session.closed is False
    release.set()
    await first
    assert session.pending_input_bytes == 0
    session.master_fd = None


# ── ssh_argv (sub-project E) ──

def test_ssh_argv_builds_interactive_command_with_port_and_user():
    argv = ssh_argv("thinkpad.tail.net", 2222, "operator")
    assert argv[0] == "ssh"
    assert "-tt" in argv
    assert argv[-1] == "thinkpad.tail.net"
    assert argv[argv.index("-p") + 1] == "2222"
    assert argv[argv.index("-l") + 1] == "operator"


def test_ssh_argv_default_port_omits_port_flag():
    argv = ssh_argv("host-1", "22")
    assert "-p" not in argv
    assert "-l" not in argv


@pytest.mark.parametrize("host", ["", "  ", "-oProxyCommand=evil", "host name", "host;rm", None])
def test_ssh_argv_rejects_invalid_hosts(host):
    with pytest.raises(ValueError):
        ssh_argv(host)


@pytest.mark.parametrize("port", ["0", "65536", "abc", "-1"])
def test_ssh_argv_rejects_invalid_ports(port):
    with pytest.raises(ValueError):
        ssh_argv("host", port)


@pytest.mark.parametrize("user", ["-badflag", "user name", "u;id"])
def test_ssh_argv_rejects_invalid_users(user):
    with pytest.raises(ValueError):
        ssh_argv("host", None, user)
