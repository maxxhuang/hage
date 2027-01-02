"""A client of the daemon's socket. The CLI and the web bridge share it."""

from __future__ import annotations

import asyncio
import os
import plistlib
import sys
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from . import jsonrpc, launch_agent
from .paths import Paths, default_home, is_default_home

START_TIMEOUT = 15.0
AUTOSTART_ENV = "HAGE_AUTOSTART"
STOPPED_TEXT = "the daemon was stopped with `hage daemon stop`; run `hage daemon start`"
# `session.prompt` with `wait`: the prompt was sent and its turn started, then failed.
TURN_FAILED = -32013


class DaemonUnreachable(RuntimeError):
    pass


async def poll_until(check: Callable[[], Awaitable[Any]], limit: float, step: float = 0.2) -> Any:
    """The first truthy result of `check`, polled every `step` s; None when `limit` s pass first."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit
    while True:
        if result := await check():
            return result
        if loop.time() >= deadline:
            return None
        await asyncio.sleep(step)


class RemoteError(RuntimeError):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


class Client:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader = reader
        self._writer = writer
        self._next_id = 0
        # The CLI's caller facts (`pid`, `env`), sent with each call so the daemon can find
        # an agent caller and run the grant check.
        self.facts: dict[str, Any] = {}

    @classmethod
    async def connect(cls, paths: Paths) -> Client:
        reader, writer = await asyncio.open_unix_connection(
            str(paths.socket), limit=jsonrpc.STREAM_LIMIT
        )
        return cls(reader, writer)

    async def close(self) -> None:
        self._writer.close()

    async def call(
        self, method: str, params: dict[str, Any] | None = None, on_notification: Any = None
    ) -> Any:
        self._next_id += 1
        request_id = self._next_id
        if self.facts and (params is None or isinstance(params, dict)):
            params = {**(params or {}), **self.facts}
        self._writer.write(jsonrpc.request(request_id, method, params))
        await self._writer.drain()
        while True:
            message = await jsonrpc.read_message(self._reader)
            if message is None:
                raise DaemonUnreachable("daemon closed the connection")
            if message.get("id") == request_id:
                if "error" in message:
                    raise RemoteError(
                        message["error"]["code"],
                        message["error"]["message"],
                        message["error"].get("data"),
                    )
                return message.get("result")
            if "method" in message and on_notification is not None:
                on_notification(message["method"], message.get("params") or {})


CallerFacts = Callable[[Client], Awaitable[dict[str, Any]]]

# The variables a launchd or systemd job sets for the process it runs. A daemon that a command
# starts is not that job's process, so it must not inherit them (`hage update`, #687).
SUPERVISOR_ENV = ("XPC_SERVICE_NAME", "INVOCATION_ID")


def daemon_environment(environ: Mapping[str, str]) -> dict[str, str]:
    return {k: v for k, v in environ.items() if k not in SUPERVISOR_ENV}


async def ping(paths: Paths) -> dict[str, Any] | None:
    """The daemon's `daemon.ping` answer; None when no daemon answers."""
    try:
        client = await Client.connect(paths)
    except OSError:
        return None
    try:
        return await client.call("daemon.ping")
    except DaemonUnreachable, RemoteError, OSError:
        return None
    finally:
        await client.close()


LAUNCHD_DAEMON_LABEL = launch_agent.LABEL
LAUNCHCTL_LIMIT = 10.0


def launchctl_kickstart(label: str, uid: int, *, replace: bool = False) -> list[str]:
    flags = ["-k"] if replace else []
    return ["launchctl", "kickstart", *flags, f"gui/{uid}/{label}"]


def _launchd_daemon_plist() -> dict[str, Any] | None:
    plist = launch_agent.plist_path()
    try:
        with plist.open("rb") as file:
            body = plistlib.load(file)
    except OSError, ValueError:
        return None
    return body if isinstance(body, dict) else None


def _plist_home(plist: dict[str, Any]) -> Path | None:
    environment = plist.get("EnvironmentVariables", {})
    if not isinstance(environment, dict):
        return None
    served = environment.get("HAGE_HOME", str(default_home()))
    return Path(served) if isinstance(served, str) else None


async def _kickstart_launchd_daemon(paths: Paths) -> bool:
    """True when a loaded launchd job runs this home's daemon and was kicked.

    False when no such job is loaded, so the CLI starts the daemon itself. A daemon
    started here would not get the lock, and launchd would retry it every
    ThrottleInterval (#690).
    """
    if not is_default_home(paths.home):
        return False
    plist = _launchd_daemon_plist()
    served = _plist_home(plist) if plist is not None else None
    if served is None or not is_default_home(served):
        return False
    try:
        process = await asyncio.create_subprocess_exec(
            *launchctl_kickstart(LAUNCHD_DAEMON_LABEL, os.getuid()),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return False
    try:
        code = await asyncio.wait_for(process.wait(), LAUNCHCTL_LIMIT)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise DaemonUnreachable(f"launchctl kickstart did not return; see {paths.log}") from None
    if code != 0:
        # launchctl documents no exit code for a kickstart of a job that is not loaded.
        printed, _ = await asyncio.to_thread(launch_agent.print_job, LAUNCHD_DAEMON_LABEL)
        if printed == launch_agent.NOT_LOADED:
            return False
        raise DaemonUnreachable(f"launchctl kickstart exited {code}; see {paths.log}")
    return True


async def _await_launchd_daemon(paths: Paths) -> Client:
    deadline = asyncio.get_running_loop().time() + START_TIMEOUT
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.1)
        try:
            return await Client.connect(paths)
        except FileNotFoundError, ConnectionRefusedError:
            pass
    raise DaemonUnreachable(f"launchd did not bring the daemon up; see {paths.log}")


async def connect_or_start(
    paths: Paths, autostart: bool = True, ignore_stop: bool = False
) -> Client:
    """Lazy autostart: the first CLI call brings the daemon up. No auto-restart. A daemon that
    `hage daemon stop` stopped is not started, unless `ignore_stop` (`hage uninstall`)."""
    try:
        return await Client.connect(paths)
    except FileNotFoundError, ConnectionRefusedError:
        if not autostart or os.environ.get(AUTOSTART_ENV) == "0":
            raise DaemonUnreachable("daemon is not running") from None
    if paths.stopped_marker.exists() and not ignore_stop:
        raise DaemonUnreachable(STOPPED_TEXT)

    paths.ensure()
    if await _kickstart_launchd_daemon(paths):
        return await _await_launchd_daemon(paths)
    logs = f"{paths.log} and {paths.daemon_stderr}"
    with paths.daemon_stderr.open("a") as stderr:
        daemon = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "hage",
            "daemon",
            stdout=stderr,
            stderr=stderr,
            stdin=asyncio.subprocess.DEVNULL,
            start_new_session=True,
            env={**daemon_environment(os.environ), "HAGE_HOME": str(paths.home)},
        )
    deadline = asyncio.get_running_loop().time() + START_TIMEOUT
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.1)
        try:
            return await Client.connect(paths)
        except FileNotFoundError, ConnectionRefusedError:
            if daemon.returncode not in (None, 0):
                reason = _last_line(paths.daemon_stderr) or f"see {logs}"
                raise DaemonUnreachable(f"the daemon stopped at start: {reason}") from None
    raise DaemonUnreachable(f"daemon did not come up; see {logs}")


def _last_line(path: Path) -> str | None:
    try:
        lines = [line for line in path.read_text(errors="replace").splitlines() if line.strip()]
    except OSError:
        return None
    return lines[-1].strip() if lines else None
