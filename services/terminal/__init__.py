"""Interactive local PTY sessions for the S.N.T.N.L HUD terminal."""

from __future__ import annotations

import asyncio
import errno
import inspect
import logging
import os
import re
import select
import signal
import struct
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

try:
    import fcntl
    import pty
    import termios
except ImportError as exc:
    fcntl = None
    pty = None
    termios = None
    _PTY_IMPORT_ERROR = exc
else:
    _PTY_IMPORT_ERROR = None


logger = logging.getLogger(__name__)

PTY_SUPPORTED = pty is not None and fcntl is not None and termios is not None and hasattr(os, "setsid")
PTY_UNSUPPORTED_ERROR = "pty_unsupported"

DEFAULT_MAX_SESSIONS = 4
DEFAULT_IDLE_TIMEOUT_S = 600.0
DEFAULT_ROWS = 24
DEFAULT_COLS = 80
MAX_ROWS = 200
MAX_COLS = 500
DEFAULT_MAX_INPUT_FRAME_BYTES = 64 * 1024
DEFAULT_MAX_PENDING_INPUT_BYTES = 256 * 1024

OutputCallback = Callable[[str], Awaitable[None] | None]


class TerminalError(RuntimeError):
    """Base error for terminal session failures."""


class TerminalUnsupportedError(TerminalError):
    """Raised when the platform cannot provide a POSIX PTY."""


class TerminalCapacityError(TerminalError):
    """Raised when the terminal manager is at its concurrent-session cap."""


class TerminalInputError(TerminalError):
    """Raised when terminal input exceeds the session's bounded buffer."""


def unsupported_message() -> str:
    msg = "PTY terminal is not supported on this platform"
    if _PTY_IMPORT_ERROR:
        msg += f": {_PTY_IMPORT_ERROR}"
    return msg


def _default_shell_argv(shell: str | None = None) -> list[str]:
    selected = (shell or os.environ.get("SHELL") or "/bin/bash").strip() or "/bin/bash"
    return [selected, "-l"]


# SSH targets (sub-project E). Hosts/users come from server-side settings,
# never from the client — these validators are the last line of defense
# against argv injection if a config value is malformed.
_SSH_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
_SSH_USER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_SSH_PORT_RE = re.compile(r"^\d{1,5}$")


def ssh_argv(host: str, port: str | int | None = None, user: str | None = None) -> list[str]:
    """Build an interactive ssh argv. Raises ValueError on any invalid part."""
    host = str(host or "").strip()
    if not host or not _SSH_HOST_RE.match(host):
        raise ValueError("invalid ssh host")
    argv = [
        "ssh",
        "-tt",
        "-o", "ConnectTimeout=8",
        "-o", "ServerAliveInterval=30",
        "-o", "ServerAliveCountMax=3",
    ]
    if port is not None and str(port).strip() not in ("", "22"):
        port_s = str(port).strip()
        if not _SSH_PORT_RE.match(port_s) or not (1 <= int(port_s) <= 65535):
            raise ValueError("invalid ssh port")
        argv += ["-p", port_s]
    if user:
        user_s = str(user).strip()
        if not _SSH_USER_RE.match(user_s):
            raise ValueError("invalid ssh user")
        argv += ["-l", user_s]
    argv.append(host)
    return argv


def _read_ready(fd: int) -> bytes | None:
    try:
        ready, _, _ = select.select([fd], [], [], 0.2)
    except (OSError, ValueError):
        return b""
    if not ready:
        return None
    try:
        return os.read(fd, 4096)
    except BlockingIOError:
        return None
    except OSError:
        return b""


def _wait_writable(fd: int, timeout_s: float = 0.2) -> bool:
    """Wait briefly for a PTY fd to accept more input."""
    try:
        _, writable, _ = select.select([], [fd], [], timeout_s)
    except InterruptedError:
        return False
    except ValueError as exc:
        raise OSError(errno.EBADF, "invalid PTY file descriptor") from exc
    return bool(writable)


class TerminalSession:
    """One interactive PTY-backed child process."""

    def __init__(
        self,
        output: OutputCallback,
        *,
        argv: Sequence[str] | None = None,
        shell: str | None = None,
        cwd: Path | str | None = None,
        idle_timeout_s: float = DEFAULT_IDLE_TIMEOUT_S,
        rows: int = DEFAULT_ROWS,
        cols: int = DEFAULT_COLS,
        max_input_frame_bytes: int = DEFAULT_MAX_INPUT_FRAME_BYTES,
        max_pending_input_bytes: int = DEFAULT_MAX_PENDING_INPUT_BYTES,
    ) -> None:
        self._output = output
        self.argv = list(argv) if argv is not None else _default_shell_argv(shell)
        self.cwd = Path(cwd) if cwd is not None else Path.home()
        self.idle_timeout_s = float(idle_timeout_s)
        self.rows = rows
        self.cols = cols
        self.max_input_frame_bytes = max(1, int(max_input_frame_bytes))
        self.max_pending_input_bytes = max(1, int(max_pending_input_bytes))
        self.master_fd: int | None = None
        self.process: asyncio.subprocess.Process | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._last_activity = 0.0
        self._closing = False
        self._closed = False
        self._close_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._pending_input_bytes = 0

    @property
    def pid(self) -> int | None:
        return self.process.pid if self.process else None

    @property
    def is_running(self) -> bool:
        return bool(self.process and self.process.returncode is None and not self._closed)

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def pending_input_bytes(self) -> int:
        return self._pending_input_bytes

    async def start(self) -> None:
        if self.process is not None:
            return
        if not PTY_SUPPORTED:
            msg = unsupported_message()
            self._closed = True
            raise TerminalUnsupportedError(msg)
        if not self.argv:
            raise TerminalError("No terminal command configured")

        loop = asyncio.get_running_loop()
        self._last_activity = loop.time()
        master_fd, slave_fd = pty.openpty()
        self.master_fd = master_fd
        try:
            flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
            fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)
            await self.resize(self.rows, self.cols)
            # Declare terminal capabilities like a real emulator: under
            # systemd there is no TERM at all, so shells and ls/dircolors
            # render colorless. xterm.js speaks xterm-256color + truecolor.
            env = dict(os.environ)
            env["TERM"] = "xterm-256color"
            env["COLORTERM"] = "truecolor"
            self.process = await asyncio.create_subprocess_exec(
                *self.argv,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                cwd=str(self.cwd),
                env=env,
                preexec_fn=os.setsid,
            )
        except Exception:
            self._close_fd()
            raise
        finally:
            try:
                os.close(slave_fd)
            except OSError:
                pass

        self._read_task = asyncio.create_task(self._read_loop(), name="terminal-pty-read")
        self._tasks = {
            self._read_task,
            asyncio.create_task(self._wait_process(), name="terminal-process-wait"),
            asyncio.create_task(self._idle_watchdog(), name="terminal-idle-watchdog"),
        }

    async def write(self, data: str | bytes) -> None:
        if self._closed or self.master_fd is None:
            return
        if isinstance(data, bytes):
            payload = data
        else:
            text = data if isinstance(data, str) else str(data)
            # UTF-8 is never shorter than its character count. Avoid encoding
            # a clearly invalid, arbitrarily large frame just to reject it.
            if len(text) > self.max_input_frame_bytes:
                raise TerminalInputError(
                    f"input frame exceeds {self.max_input_frame_bytes}-byte limit"
                )
            payload = text.encode()
        if not payload:
            return

        size = len(payload)
        if size > self.max_input_frame_bytes:
            raise TerminalInputError(
                f"input frame exceeds {self.max_input_frame_bytes}-byte limit"
            )
        if self._pending_input_bytes + size > self.max_pending_input_bytes:
            raise TerminalInputError(
                f"input buffer exceeds {self.max_pending_input_bytes}-byte limit; retry later"
            )

        # There is no await between the bound check and reservation, so these
        # updates are atomic with respect to other tasks on this event loop.
        self._pending_input_bytes += size
        self._touch()
        try:
            async with self._write_lock:
                fd = self.master_fd
                if self._closed or fd is None:
                    return
                await self._write_all(fd, payload)
        except OSError:
            await self.close()
        finally:
            self._pending_input_bytes -= size

    async def _write_all(self, fd: int, payload: bytes) -> None:
        remaining = memoryview(payload)
        while remaining:
            if self._closed or self.master_fd != fd:
                return
            try:
                written = await self._write_once(fd, remaining)
            except InterruptedError:
                continue
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                    raise
                # The PTY master is intentionally nonblocking. A full kernel
                # buffer is transient, so wait off-loop instead of treating it
                # as a terminal failure.
                await asyncio.to_thread(_wait_writable, fd)
                continue

            if written <= 0:
                raise OSError(errno.EIO, "PTY write made no progress")
            remaining = remaining[written:]

    async def _write_once(self, fd: int, data: memoryview) -> int:
        """Run one write off-loop without abandoning it on cancellation.

        Cancelling an ``asyncio.to_thread`` await does not stop its worker.
        Keep awaiting the shielded task so the write lock and pending-byte
        reservation remain held until the underlying syscall has returned.
        """
        write_task = asyncio.create_task(
            asyncio.to_thread(os.write, fd, data),
            name="terminal-pty-write",
        )
        cancellation: asyncio.CancelledError | None = None
        while not write_task.done():
            try:
                await asyncio.shield(write_task)
            except asyncio.CancelledError as exc:
                cancellation = exc
            except BaseException:
                break

        if cancellation is not None:
            # Retrieve any worker exception before cancellation wins. A later
            # write/read will handle a genuinely broken descriptor, while the
            # caller still observes the cancellation it requested.
            try:
                write_task.result()
            except BaseException:
                logger.debug("PTY write failed during caller cancellation", exc_info=True)
            raise cancellation
        return write_task.result()

    async def resize(self, rows: int, cols: int) -> None:
        rows = max(1, min(MAX_ROWS, int(rows)))
        cols = max(1, min(MAX_COLS, int(cols)))
        self.rows = rows
        self.cols = cols
        if self.master_fd is None or not PTY_SUPPORTED:
            return
        self._touch()
        size = struct.pack("HHHH", rows, cols, 0, 0)
        await asyncio.to_thread(fcntl.ioctl, self.master_fd, termios.TIOCSWINSZ, size)

    async def close(self) -> None:
        async with self._close_lock:
            if self._closed:
                return
            self._closing = True
            proc = self.process
            if proc and proc.returncode is None:
                await self._terminate_process(proc)

            current = asyncio.current_task()
            read_task = getattr(self, "_read_task", None)
            # The read loop is never cancelled outright: cancelling it while
            # its os.read thread holds freshly-read bytes discards them (the
            # thread outlives the cancelled task). After the child dies the
            # loop drains the PTY and exits on EOF by itself — await that,
            # cancel only if it wedges.
            if read_task is not None and read_task is not current and not read_task.done():
                try:
                    await asyncio.wait_for(asyncio.shield(read_task), timeout=1.5)
                except (asyncio.TimeoutError, Exception):
                    read_task.cancel()
                    await asyncio.gather(read_task, return_exceptions=True)
            pending = [
                task for task in self._tasks
                if task is not current and task is not read_task and not task.done()
            ]
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            self._tasks.clear()
            # Drain output the child wrote just before exiting: the
            # process-exit path can reach here before the read loop picked
            # up the tail, and closing the fd would drop it (fast commands
            # otherwise lose their final lines ~40% of the time).
            fd = self.master_fd
            if fd is not None:
                for _ in range(32):
                    try:
                        chunk = await asyncio.to_thread(_read_ready, fd)
                    except Exception:
                        break
                    if not chunk:
                        break
                    await self._emit(chunk.decode(errors="replace"))
            self._close_fd()
            self._closed = True

    async def _terminate_process(self, proc: asyncio.subprocess.Process) -> None:
        try:
            if hasattr(os, "killpg") and proc.pid:
                os.killpg(proc.pid, signal.SIGHUP)
            else:
                proc.terminate()
        except ProcessLookupError:
            return
        except Exception:
            logger.debug("Failed to send terminal SIGHUP", exc_info=True)

        try:
            await asyncio.wait_for(proc.wait(), timeout=1.0)
            return
        except asyncio.TimeoutError:
            pass

        try:
            if hasattr(os, "killpg") and proc.pid:
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except ProcessLookupError:
            return
        except Exception:
            logger.debug("Failed to kill terminal process", exc_info=True)

        try:
            await asyncio.wait_for(proc.wait(), timeout=1.0)
        except asyncio.TimeoutError:
            logger.warning("Timed out waiting for terminal process to exit")

    async def _read_loop(self) -> None:
        try:
            while not self._closed:
                fd = self.master_fd
                if fd is None:
                    return
                chunk = await asyncio.to_thread(_read_ready, fd)
                if chunk is None:
                    continue
                if chunk == b"":
                    return
                self._touch()
                await self._emit(chunk.decode(errors="replace"))
        finally:
            if not self._closing:
                await self.close()

    async def _wait_process(self) -> None:
        proc = self.process
        if not proc:
            return
        try:
            await proc.wait()
        finally:
            if not self._closing:
                await self.close()

    async def _idle_watchdog(self) -> None:
        if self.idle_timeout_s <= 0:
            return
        loop = asyncio.get_running_loop()
        try:
            while not self._closed:
                remaining = self.idle_timeout_s - (loop.time() - self._last_activity)
                if remaining <= 0:
                    await self._emit("\r\n[terminal idle timeout]\r\n")
                    await self.close()
                    return
                await asyncio.sleep(min(remaining, 1.0))
        except asyncio.CancelledError:
            raise

    async def _emit(self, data: str) -> None:
        try:
            result = self._output(data)
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.debug("Terminal output callback failed", exc_info=True)

    def _touch(self) -> None:
        try:
            self._last_activity = asyncio.get_running_loop().time()
        except RuntimeError:
            pass

    def _close_fd(self) -> None:
        fd = self.master_fd
        self.master_fd = None
        if fd is None:
            return
        try:
            os.close(fd)
        except OSError:
            pass


class TerminalSessionManager:
    """Capacity guard and lifecycle wrapper for terminal sessions."""

    def __init__(
        self,
        *,
        max_sessions: int = DEFAULT_MAX_SESSIONS,
        idle_timeout_s: float = DEFAULT_IDLE_TIMEOUT_S,
    ) -> None:
        self.max_sessions = max(1, int(max_sessions))
        self.idle_timeout_s = float(idle_timeout_s)
        self._sessions: set[TerminalSession] = set()
        self._lock = asyncio.Lock()

    @property
    def active_count(self) -> int:
        return sum(1 for session in self._sessions if not session.closed)

    async def create_session(self, output: OutputCallback, **kwargs: Any) -> TerminalSession:
        async with self._lock:
            self._reap_closed()
            if len(self._sessions) >= self.max_sessions:
                raise TerminalCapacityError("Terminal session limit reached")
            kwargs.setdefault("idle_timeout_s", self.idle_timeout_s)
            session = TerminalSession(output, **kwargs)
            await session.start()
            self._sessions.add(session)
            return session

    async def close_session(self, session: TerminalSession | None) -> None:
        if session is None:
            return
        async with self._lock:
            self._sessions.discard(session)
        await session.close()

    async def close_all(self) -> None:
        async with self._lock:
            sessions = list(self._sessions)
            self._sessions.clear()
        await asyncio.gather(*(session.close() for session in sessions), return_exceptions=True)

    def _reap_closed(self) -> None:
        self._sessions = {session for session in self._sessions if not session.closed}
