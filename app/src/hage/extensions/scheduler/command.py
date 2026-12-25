"""The command action's process and its output file (#713)."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO

HEAD = 512 * 1024
CAP = 1024 * 1024
# Room for the line that says how much was left out.
MARKER_ROOM = 64
TAIL = CAP - HEAD - MARKER_ROOM
KILL_AFTER = 10.0


class Output:
    """The stored output: its first `head` bytes, then the latest `tail` bytes, with a line that
    says how many bytes were left out. The file is written as it comes, so a view can tail it.
    Once the output passes `cap`, the file is rewritten at each write and never grows past it."""

    def __init__(self, path: Path, *, head: int = HEAD, tail: int = TAIL, cap: int = CAP):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._head_size, self._tail_size, self._cap = head, tail, cap
        self._fh: BinaryIO | None = path.open("wb")
        self._head = bytearray()
        self._tail = bytearray()
        self._total = 0

    def write(self, data: bytes) -> None:
        self._total += len(data)
        self._head += data[: self._head_size - len(self._head)]
        self._tail += data
        if len(self._tail) > self._tail_size:
            del self._tail[: len(self._tail) - self._tail_size]
        if self._fh is not None and self._total <= self._cap:
            self._fh.write(data)
            self._fh.flush()
            return
        self._rewrite()

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    @property
    def total(self) -> int:
        return self._total

    def _rewrite(self) -> None:
        self.close()
        dropped = self._total - len(self._head) - len(self._tail)
        marker = f"\n[... {dropped} bytes not shown ...]\n".encode()
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_bytes(bytes(self._head) + marker + bytes(self._tail))
        os.replace(tmp, self.path)


class CommandRun:
    """A command in its own process group, its output in an `Output` file. `on_end(self)`
    runs once, on the watch thread, when the process has ended."""

    def __init__(
        self,
        *,
        argv: list[str],
        cwd: str,
        env: dict[str, str],
        output: Path,
        timeout: float,
        on_end: Callable[[CommandRun], Any],
        kill_after: float = KILL_AFTER,
    ) -> None:
        self._argv, self._cwd, self._env = argv, cwd, env
        self.output_path = output
        self.timeout = timeout
        self._on_end = on_end
        self._kill_after = kill_after
        self._proc: subprocess.Popen[bytes] | None = None
        self._out: Output | None = None
        self._watcher: threading.Thread | None = None
        self._start_done = threading.Event()
        self.exit_code: int | None = None
        self.timed_out = False
        self.cancelled = False
        self.stopped = False

    def start(self) -> None:
        try:
            self._start()
        finally:
            self._start_done.set()

    def _start(self) -> None:
        self._out = Output(self.output_path)
        try:
            self._proc = subprocess.Popen(
                self._argv,
                cwd=self._cwd,
                env=self._env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as e:
            self._out.close()
            raise RuntimeError(f"cannot start the command: {e.strerror or e}") from e
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        self._watcher = threading.Thread(target=self._watch, daemon=True)
        self._watcher.start()
        if self.cancelled or self.stopped:
            self._terminate()

    def written(self) -> int:
        return self._out.total if self._out is not None else 0

    def wait(self, timeout: float) -> bool:
        """Until `on_end` has returned, or `timeout` seconds; True once it has returned, or once
        `start` has failed. It waits for `start` first."""
        deadline = time.monotonic() + timeout
        if not self._start_done.wait(timeout):
            return False
        if self._watcher is not None:
            self._watcher.join(max(0.0, deadline - time.monotonic()))
        return self._watcher is None or not self._watcher.is_alive()

    def cancel(self) -> None:
        self.cancelled = True
        self._terminate()

    def stop(self) -> None:
        self.stopped = True
        self._terminate()

    def _read(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None and self._out is not None
        try:
            while chunk := self._proc.stdout.read1(65536):
                self._out.write(chunk)
        finally:
            self._out.close()

    def _watch(self) -> None:
        assert self._proc is not None
        try:
            code = self._proc.wait(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            self.timed_out = True
            self._terminate()
            code = self._proc.wait()
        self._reader.join(timeout=self._kill_after)
        self.exit_code = code
        self._on_end(self)

    def _terminate(self) -> None:
        # Before `start`, which terminates the process once it has started.
        if self._proc is None:
            return
        self._signal(signal.SIGTERM)
        timer = threading.Timer(self._kill_after, self._kill)
        timer.daemon = True
        timer.start()

    def _kill(self) -> None:
        assert self._proc is not None
        if self._proc.poll() is None:
            self._signal(signal.SIGKILL)

    def _signal(self, sig: signal.Signals) -> None:
        assert self._proc is not None
        try:
            os.killpg(self._proc.pid, sig)
        except ProcessLookupError, PermissionError:
            pass


def read_span(path: str, start: int, end: int) -> bytes:
    try:
        with open(path, "rb") as fh:
            fh.seek(start)
            return fh.read(max(0, end - start))
    except OSError:
        return b""


def file_size(path: str | None) -> int:
    try:
        return os.path.getsize(path) if path else 0
    except OSError:
        return 0


def whole_chars(data: bytes) -> int:
    """The length of `data` without a partial UTF-8 character at its end."""
    for back in range(1, min(4, len(data)) + 1):
        byte = data[-back]
        if byte & 0xC0 == 0x80:
            continue
        if byte < 0x80:
            need = 1
        elif byte >> 5 == 0b110:
            need = 2
        elif byte >> 4 == 0b1110:
            need = 3
        elif byte >> 3 == 0b11110:
            need = 4
        else:
            need = 1
        return len(data) if need <= back else len(data) - back
    return len(data)
