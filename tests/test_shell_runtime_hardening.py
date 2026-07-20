"""Acceptance coverage for foreground shell lifecycle and output bounds."""

import asyncio
import json
import os
import shlex
import signal
import sys
import tracemalloc
from pathlib import Path
from types import SimpleNamespace

import pytest

import routes.shell_routes as shell_routes


class _ConnectedRequest:
    async def is_disconnected(self):
        return False


class _DisconnectAfterFirstPoll:
    def __init__(self):
        self.calls = 0

    async def is_disconnected(self):
        self.calls += 1
        return self.calls > 1


class _DisconnectAfterStreamEof:
    def __init__(self):
        self.calls = 0

    async def is_disconnected(self):
        self.calls += 1
        return self.calls >= 3


def _event(chunk):
    if isinstance(chunk, bytes):
        chunk = chunk.decode()
    return json.loads(chunk.removeprefix("data: ").strip())


async def _wait_for_path(path: Path, timeout: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not path.exists():
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError(f"command did not create {path}")
        await asyncio.sleep(0.01)


async def _wait_for_group_exit(pgid: int, timeout: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while shell_routes._process_group_exists(pgid):
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError(f"process group {pgid} survived cleanup")
        await asyncio.sleep(0.02)


def _force_group_cleanup(pgid: int | None) -> None:
    if (
        pgid is None
        or pgid == os.getpgrp()
        or not shell_routes._process_group_exists(pgid)
    ):
        return
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _tree_command(
    pgid_path: Path, *, ready: bool = False, ignore_term: bool = False
) -> str:
    ready_command = "printf 'ready\\n'; " if ready else ""
    trap_command = "trap '' TERM; " if ignore_term else ""
    return (
        f"{trap_command}ps -o pgid= -p \"$$\" > {shlex.quote(str(pgid_path))}; "
        f"sleep 30 & {ready_command}wait"
    )


def _closed_stdio_command(pgid_path: Path) -> str:
    return (
        f"ps -o pgid= -p \"$$\" > {shlex.quote(str(pgid_path))}; "
        "exec </dev/null >/dev/null 2>&1; sleep 30"
    )


POSIX_GROUPS = pytest.mark.skipif(
    shell_routes.IS_WINDOWS or not hasattr(os, "killpg"),
    reason="POSIX process-group acceptance test",
)


@POSIX_GROUPS
async def test_exec_timeout_kills_spawned_child_process_group(tmp_path):
    pgid_path = tmp_path / "exec-pgid"
    pgid = None
    try:
        result = await shell_routes._exec_shell(
            _tree_command(pgid_path), timeout=0.15
        )
        await _wait_for_path(pgid_path)
        pgid = int(pgid_path.read_text())
        assert pgid != os.getpgrp()

        assert result == {
            "stdout": "",
            "stderr": "Command timed out after 0.15s",
            "exit_code": -1,
        }
        await _wait_for_group_exit(pgid)
    finally:
        _force_group_cleanup(pgid)


@POSIX_GROUPS
async def test_pipe_stream_task_cancellation_kills_spawned_child_group(tmp_path):
    pgid_path = tmp_path / "cancel-pgid"
    ready = asyncio.Event()
    pgid = None

    async def consume():
        async for chunk in shell_routes._generate_pipe(
            _tree_command(pgid_path, ready=True, ignore_term=True),
            30,
            _ConnectedRequest(),
        ):
            if _event(chunk).get("data") == "ready":
                ready.set()

    task = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(ready.wait(), timeout=2)
        await _wait_for_path(pgid_path)
        pgid = int(pgid_path.read_text())
        assert pgid != os.getpgrp()
        task.cancel()
        asyncio.get_running_loop().call_later(0.01, task.cancel)
        with pytest.raises(asyncio.CancelledError):
            await task

        await _wait_for_group_exit(pgid)
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        _force_group_cleanup(pgid)


@POSIX_GROUPS
async def test_pipe_stream_disconnect_kills_spawned_child_group(tmp_path):
    pgid_path = tmp_path / "disconnect-pgid"
    pgid = None
    try:
        events = [
            _event(chunk)
            async for chunk in shell_routes._generate_pipe(
                _tree_command(pgid_path, ready=True),
                30,
                _DisconnectAfterFirstPoll(),
            )
        ]
        await _wait_for_path(pgid_path)
        pgid = int(pgid_path.read_text())
        assert pgid != os.getpgrp()

        assert {event.get("data") for event in events} >= {"ready"}
        await _wait_for_group_exit(pgid)
    finally:
        _force_group_cleanup(pgid)


@POSIX_GROUPS
async def test_pipe_timeout_still_applies_after_both_streams_reach_eof(tmp_path):
    pgid_path = tmp_path / "pipe-eof-pgid"
    pgid = None
    try:
        events = await asyncio.wait_for(
            _collect_events(
                shell_routes._generate_pipe(
                    _closed_stdio_command(pgid_path), 0.1, _ConnectedRequest()
                )
            ),
            timeout=2,
        )
        await _wait_for_path(pgid_path)
        pgid = int(pgid_path.read_text())

        assert events == [
            {"stream": "stderr", "data": "Command timed out after 0.1s"},
            {"exit_code": -1},
        ]
        await _wait_for_group_exit(pgid)
    finally:
        _force_group_cleanup(pgid)


@POSIX_GROUPS
async def test_pipe_disconnect_still_applies_after_both_streams_reach_eof(
    tmp_path,
):
    pgid_path = tmp_path / "pipe-eof-disconnect-pgid"
    pgid = None
    request = _DisconnectAfterStreamEof()
    try:
        events = await asyncio.wait_for(
            _collect_events(
                shell_routes._generate_pipe(
                    _closed_stdio_command(pgid_path), 30, request
                )
            ),
            timeout=2,
        )
        await _wait_for_path(pgid_path)
        pgid = int(pgid_path.read_text())

        assert events == []
        assert request.calls >= 3
        await _wait_for_group_exit(pgid)
    finally:
        _force_group_cleanup(pgid)


@POSIX_GROUPS
@pytest.mark.skipif(not shell_routes.PTY_SUPPORTED, reason="PTY unavailable")
async def test_pty_timeout_kills_spawned_child_process_group(monkeypatch, tmp_path):
    pgid_path = tmp_path / "pty-pgid"
    pgid = None
    monkeypatch.setattr(shell_routes, "_pty_read", lambda _fd: None)
    try:
        events = [
            _event(chunk)
            async for chunk in shell_routes._generate_pty(
                _tree_command(pgid_path), 0.05, _ConnectedRequest()
            )
        ]
        assert events[-2:] == [
            {"stream": "stderr", "data": "Command timed out after 0.05s"},
            {"exit_code": -1},
        ]
        # The generator completing means the group was killed and reaped, so
        # the pgid file's state is FINAL — no waiting. Under load the 0.05s
        # timeout can kill the shell mid-first-statement: either the file was
        # never created, or the redirect created it EMPTY before `ps` wrote.
        # Both mean `sleep 30 &` never ran — nothing spawned, nothing to
        # leak; the timeout events above prove the kill path fired.
        raw = pgid_path.read_text().strip() if pgid_path.exists() else ""
        if not raw:
            return
        pgid = int(raw)
        assert pgid != os.getpgrp()
        await _wait_for_group_exit(pgid)
    finally:
        _force_group_cleanup(pgid)


@POSIX_GROUPS
@pytest.mark.skipif(not shell_routes.PTY_SUPPORTED, reason="PTY unavailable")
async def test_pty_timeout_still_applies_after_pty_reaches_eof(tmp_path):
    pgid_path = tmp_path / "pty-eof-pgid"
    pgid = None
    try:
        events = await asyncio.wait_for(
            _collect_events(
                shell_routes._generate_pty(
                    _closed_stdio_command(pgid_path), 0.1, _ConnectedRequest()
                )
            ),
            timeout=2,
        )
        await _wait_for_path(pgid_path)
        pgid = int(pgid_path.read_text())

        assert events[-2:] == [
            {"stream": "stderr", "data": "Command timed out after 0.1s"},
            {"exit_code": -1},
        ]
        await _wait_for_group_exit(pgid)
    finally:
        _force_group_cleanup(pgid)


async def test_exec_huge_output_is_capped_and_reports_truncation():
    byte_count = shell_routes.MAX_OUTPUT * 4
    code = f"import os; os.write(1, b'x' * {byte_count})"
    command = f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"

    result = await shell_routes._exec_shell(command, timeout=10)

    assert result["exit_code"] == 0
    assert result["truncated"] is True
    assert len(result["stdout"].encode()) <= shell_routes.MAX_OUTPUT
    assert result["stdout"].endswith("[output truncated]")


async def test_capped_drain_does_not_accumulate_discarded_bytes():
    class _RepeatingStream:
        chunk = b"x" * 65_536

        def __init__(self):
            self.remaining = 32 * 1024 * 1024

        async def read(self, _size):
            if self.remaining <= 0:
                return b""
            self.remaining -= len(self.chunk)
            return self.chunk

    tracemalloc.start()
    try:
        output, truncated = await shell_routes._read_capped(_RepeatingStream())
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert truncated is True
    assert len(output) == shell_routes.MAX_OUTPUT
    assert output.endswith(shell_routes.OUTPUT_TRUNCATION_MARKER)
    assert peak < shell_routes.MAX_OUTPUT * 8


async def test_stream_splits_an_oversized_unterminated_line():
    byte_count = shell_routes.STREAM_LINE_BYTES * 2 + 7
    code = f"import os; os.write(1, b'z' * {byte_count})"
    command = f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"

    events = [
        _event(chunk)
        async for chunk in shell_routes._generate_pipe(
            command, 10, _ConnectedRequest()
        )
    ]
    pieces = [event["data"] for event in events if event.get("stream") == "stdout"]

    assert "".join(pieces) == "z" * byte_count
    assert max(len(piece.encode()) for piece in pieces) <= shell_routes.STREAM_LINE_BYTES
    assert events[-1] == {"exit_code": 0}


def test_incremental_log_tail_never_reprocesses_prior_bytes(tmp_path):
    log_path = tmp_path / "tmux.log"
    log_path.write_bytes(b"old line\npartial")

    offset, first = shell_routes._read_log_increment(log_path, 0)
    pending, first_lines = shell_routes._consume_stream_buffer(first)
    log_path.write_bytes(log_path.read_bytes() + b" completed\nnew line\n")
    next_offset, second = shell_routes._read_log_increment(log_path, offset)
    pending, second_lines = shell_routes._consume_stream_buffer(pending + second)
    final_offset, repeated = shell_routes._read_log_increment(log_path, next_offset)

    assert first_lines == ["old line"]
    assert second == b" completed\nnew line\n"
    assert second_lines == ["partial completed", "new line"]
    assert pending == b""
    assert final_offset == next_offset
    assert repeated == b""


async def _collect_events(generator):
    return [_event(chunk) async for chunk in generator]


async def test_tmux_final_drain_consumes_each_bounded_chunk(monkeypatch, tmp_path):
    session_id = "cookbook-abcdef12"
    log_path = tmp_path / f"{session_id}.log"
    payload = b"x\n" * 1_000 + b":::EXIT_CODE:::0\n"
    create_calls = 0

    class _FakeProcess:
        def __init__(self, returncode, *, write_log=False):
            self.returncode = returncode
            self.stderr = SimpleNamespace(read=self._read_stderr)
            self._write_log = write_log

        async def _read_stderr(self):
            return b""

        async def wait(self):
            if self._write_log:
                log_path.write_bytes(payload)
            return self.returncode

    async def fake_create_subprocess_shell(*_args, **_kwargs):
        nonlocal create_calls
        create_calls += 1
        return _FakeProcess(0 if create_calls == 1 else 1, write_log=create_calls > 1)

    real_consume = shell_routes._consume_stream_buffer
    consume_sizes = []

    def tracking_consume(buf, *, final=False):
        consume_sizes.append(len(buf))
        return real_consume(buf, final=final)

    real_sleep = asyncio.sleep

    async def no_sleep(_delay):
        await real_sleep(0)

    monkeypatch.setattr(shell_routes, "TMUX_LOG_DIR", tmp_path)
    monkeypatch.setattr(shell_routes, "TMUX_READ_BYTES", 64)
    monkeypatch.setattr(
        shell_routes.uuid, "uuid4", lambda: SimpleNamespace(hex="abcdef12ffff")
    )
    monkeypatch.setattr(
        shell_routes.asyncio,
        "create_subprocess_shell",
        fake_create_subprocess_shell,
    )
    monkeypatch.setattr(shell_routes, "_consume_stream_buffer", tracking_consume)
    monkeypatch.setattr(shell_routes.asyncio, "sleep", no_sleep)

    events = await _collect_events(
        shell_routes._generate_tmux("unused", _ConnectedRequest())
    )

    assert sum(event.get("data") == "x" for event in events) == 1_000
    assert events[-1] == {"exit_code": 0}
    assert max(consume_sizes) <= 64 + shell_routes.STREAM_LINE_BYTES


async def test_windows_detached_final_drain_consumes_each_bounded_chunk(
    monkeypatch, tmp_path
):
    session_id = "cookbook-abcdef12"
    log_path = tmp_path / f"{session_id}.log"
    exit_path = tmp_path / f"{session_id}.exit"
    payload = b"x\n" * 1_000
    real_read_increment = shell_routes._read_log_increment
    read_calls = 0

    def delayed_log_read(path, offset):
        nonlocal read_calls
        read_calls += 1
        if read_calls == 1:
            log_path.write_bytes(payload)
            exit_path.write_text("0")
            return offset, b""
        return real_read_increment(path, offset)

    real_consume = shell_routes._consume_stream_buffer
    consume_sizes = []

    def tracking_consume(buf, *, final=False):
        consume_sizes.append(len(buf))
        return real_consume(buf, final=final)

    real_sleep = asyncio.sleep

    async def no_sleep(_delay):
        await real_sleep(0)

    monkeypatch.setattr(shell_routes, "TMUX_LOG_DIR", tmp_path)
    monkeypatch.setattr(shell_routes, "TMUX_READ_BYTES", 64)
    monkeypatch.setattr(
        shell_routes.uuid, "uuid4", lambda: SimpleNamespace(hex="abcdef12ffff")
    )
    monkeypatch.setattr(shell_routes, "find_bash", lambda: None)
    monkeypatch.setattr(shell_routes.subprocess, "Popen", lambda *_a, **_kw: None)
    monkeypatch.setattr(shell_routes, "_read_log_increment", delayed_log_read)
    monkeypatch.setattr(shell_routes, "_consume_stream_buffer", tracking_consume)
    monkeypatch.setattr(shell_routes.asyncio, "sleep", no_sleep)

    events = await _collect_events(
        shell_routes._generate_win_detached("unused", _ConnectedRequest())
    )

    assert sum(event.get("data") == "x" for event in events) == 1_000
    assert events[-1] == {"exit_code": 0}
    assert max(consume_sizes) <= 64 + shell_routes.STREAM_LINE_BYTES


async def test_windows_cleanup_escalates_taskkill_tree_and_reaps_leader(monkeypatch):
    tree_calls = []
    leader_done = asyncio.Event()

    class _TaskkillProcess:
        returncode = 0

        async def wait(self):
            return self.returncode

        def kill(self):
            raise AssertionError("bounded taskkill helper should exit normally")

    class _LeaderProcess:
        pid = 4242
        returncode = None
        terminate_calls = 0
        kill_calls = 0
        wait_calls = 0

        async def wait(self):
            self.wait_calls += 1
            await leader_done.wait()
            return self.returncode

        def terminate(self):
            self.terminate_calls += 1

        def kill(self):
            self.kill_calls += 1
            self.returncode = -9
            leader_done.set()

    leader = _LeaderProcess()

    async def fake_create_subprocess_exec(*argv, **_kwargs):
        tree_calls.append(argv)
        if "/F" in argv:
            leader.returncode = -9
            leader_done.set()
        return _TaskkillProcess()

    monkeypatch.setattr(shell_routes, "IS_WINDOWS", True)
    monkeypatch.setattr(
        shell_routes.asyncio,
        "create_subprocess_exec",
        fake_create_subprocess_exec,
    )

    await shell_routes._terminate_process_group(leader, grace=0.01)

    assert tree_calls == [
        ("taskkill", "/PID", "4242", "/T"),
        ("taskkill", "/PID", "4242", "/T", "/F"),
    ]
    assert leader.wait_calls == 1
    assert leader.terminate_calls == 0
    assert leader.kill_calls == 0


async def test_live_shell_stream_endpoint_uses_hardened_generator():
    router = shell_routes.setup_shell_routes()
    endpoint = next(
        route.endpoint for route in router.routes if route.path == "/api/shell/stream"
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace()),
        state=SimpleNamespace(),
        is_disconnected=_ConnectedRequest().is_disconnected,
    )

    response = await endpoint(
        request,
        shell_routes.ShellExecRequest(command="printf 'canonical\\n'"),
    )
    events = [_event(chunk) async for chunk in response.body_iterator]

    assert events == [
        {"stream": "stdout", "data": "canonical"},
        {"exit_code": 0},
    ]
