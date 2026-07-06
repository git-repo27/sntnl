"""Tests for the interactive terminal PTY service."""

import asyncio
import os
import shutil

import pytest

from services.terminal import (
    PTY_SUPPORTED,
    TerminalCapacityError,
    TerminalSession,
    TerminalSessionManager,
)


pytestmark = pytest.mark.skipif(not PTY_SUPPORTED, reason="PTY is not supported on this platform")


def _cat_argv() -> list[str]:
    cat = shutil.which("cat")
    if not cat:
        pytest.skip("cat is required for PTY bridge tests")
    return [cat]


async def _wait_for(predicate, timeout: float = 1.0):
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
