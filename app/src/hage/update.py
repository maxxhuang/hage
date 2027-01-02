"""`hage update`: the drain that holds new prompts, the install, the restart, the rollback, and
what the restart resumes (#687, #688).

The daemon holds the drain and its held prompts. This module runs the command, installs the new
code for the install channel, writes the marker that tells the next daemon to resume, restarts
the daemon through its supervisor or by hand, and rolls back when the new code does not answer.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from . import dependencies, install, launch_agent, update_check, upgrade, version_check
from .agents import registry
from .client import (
    Client,
    DaemonUnreachable,
    RemoteError,
    connect_or_start,
    launchctl_kickstart,
    ping,
    poll_until,
)
from .discovery import stop_process
from .install import InstallChannel, install_channel
from .paths import Paths
from .upgrade import Installed, InstallError

# How long a soft restart waits for the busy sessions before it asks, or refuses.
DRAIN_LIMIT = 600.0
# The daemon ends the drain when no update process has polled it for this long.
DRAIN_LEASE = 30.0
DRAIN_POLL = 1.0
# The new hage must answer with its new version within this long, or the update rolls back.
RESTART_LIMIT = 30.0
# The last `*.service` on a cgroup line: the unit this process runs in.
SYSTEMD_UNIT = re.compile(r"/([^/]+\.service)$", re.MULTILINE)
NOW_FROM_DRIVEN = (
    "hage update: --now is refused in a driven session, because it would cut other sessions."
    " Run `hage update` here, which waits for them, or run `hage update --now` from a terminal."
    " Nothing changed."
)
UNMANAGED = (
    "this hage was not installed by uv, so it cannot be upgraded. Upgrade it with the tool that"
    " installed it. To use uv, run `uv tool install hage` (a release) or `uv tool install"
    " --editable <checkout>/app` (a checkout)."
)


class CheckFailed(RuntimeError):
    pass


@dataclass(frozen=True)
class Supervisor:
    """The job that keeps the daemon running: `name` is its launchd label or systemd unit."""

    kind: Literal["launchd", "systemd"]
    name: str

    @classmethod
    def from_json(cls, found: dict[str, str] | None) -> Supervisor | None:
        """Parse the wire dict of `update.status` and of the stopped marker."""
        if found is None:
            return None
        if found["kind"] == "launchd":
            return cls("launchd", found["label"])
        return cls("systemd", found["unit"])

    def to_json(self) -> dict[str, str]:
        return {"kind": self.kind, "label" if self.kind == "launchd" else "unit": self.name}


@dataclass(frozen=True)
class Daemon:
    """The running daemon: its version, its busy sessions and its supervisor."""

    version: str | None
    busy: list[dict[str, Any]]
    supervisor: Supervisor | None
    # When the daemon loaded its code; None for a daemon too old to say.
    loaded_at: float | None = None


@dataclass(frozen=True)
class Plan:
    """What `hage update` would do now, from a fresh check."""

    channel: InstallChannel
    installed: str
    # release: the newer version on PyPI, else None.
    target: str | None = None
    # source: the commits that origin/main is ahead of HEAD.
    behind: int = 0
    # The companions off their pin, as lines.
    companions: tuple[str, ...] = ()
    # source: what the checkout declares and the tool venv lacks.
    dependencies: tuple[str, ...] = ()
    # None: no daemon runs.
    daemon: Daemon | None = None

    @property
    def label(self) -> str:
        return self.channel.describe(self.installed)

    @property
    def skipped_pull(self) -> str | None:
        """Why `hage update` does not pull this checkout, or None when it can."""
        return install.pull_skip(self.channel)

    @property
    def result(self) -> str:
        return "something to do" if self.has_work else "nothing to do"

    @property
    def new_code(self) -> bool:
        if self.channel.channel == "release":
            return self.target is not None
        return self.behind > 0 and self.skipped_pull is None

    @property
    def mismatch(self) -> dict[str, Any] | None:
        if self.daemon is None:
            return None
        return version_check.mismatch(self.daemon.version, self.daemon.loaded_at)

    @property
    def has_work(self) -> bool:
        return (
            self.new_code
            or bool(self.companions)
            or bool(self.dependencies)
            or self.mismatch is not None
        )


async def plan(paths: Paths) -> Plan:
    """The fresh check, the companions and the daemon, as one plan. Raises CheckFailed when the
    check cannot run."""
    record = await update_check.run_check(paths)
    if error := record.get("error"):
        raise CheckFailed(error)
    channel = install_channel()
    if channel.channel == "unmanaged":
        raise CheckFailed(UNMANAGED)
    installed = version_check.installed()
    newer = update_check.what_is_new(record, installed) is not None
    return Plan(
        channel=channel,
        installed=installed,
        target=record.get("latest") if channel.channel == "release" and newer else None,
        behind=int(record.get("behind") or 0),
        companions=tuple(await _companions(paths)),
        dependencies=tuple(await asyncio.to_thread(dependencies.source_problems, channel)),
        daemon=await _daemon(paths),
    )


async def _companions(paths: Paths) -> list[str]:
    try:
        adapters, _ = await asyncio.to_thread(registry, paths)
        return await asyncio.to_thread(upgrade.companion_plans, adapters)
    except Exception as exc:  # noqa: BLE001 - a companion that cannot be read keeps the update
        return [f"warning: could not read the companions: {exc}"]


def daemon_status(paths: Paths, timeout: float = 5.0) -> dict[str, Any] | None:
    """The running daemon's `update.status`, read over its socket from a plain thread; None when
    no daemon listens. For an extension's check, which runs outside the daemon's loop."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(timeout)
        try:
            conn.connect(str(paths.socket))
        except FileNotFoundError, ConnectionRefusedError:
            return None
        request = {"jsonrpc": "2.0", "id": 1, "method": "update.status", "params": {}}
        conn.sendall(json.dumps(request).encode() + b"\n")
        reply = json.loads(conn.makefile("rb").readline())
    result = reply.get("result")
    if not isinstance(result, dict):
        raise RuntimeError(f"update.status did not answer: {reply.get('error')}")
    return result


async def _daemon(paths: Paths) -> Daemon | None:
    try:
        client = await Client.connect(paths)
    except OSError:
        return None
    try:
        answer = await client.call("daemon.ping")
        status = await client.call("update.status", {})
    except DaemonUnreachable, RemoteError, OSError:
        return None
    finally:
        await client.close()
    return Daemon(
        version=answer.get("version"),
        busy=status["busy"],
        supervisor=Supervisor.from_json(status["supervisor"]),
        loaded_at=answer.get("codeLoadedAt"),
    )


async def check(paths: Paths, args: Any) -> int:
    """`hage update --check`: what an update would do, and changes nothing. It starts no daemon.
    Exit 0: nothing to do; 1: something to do; 2: the check could not run."""
    try:
        upgrade.check_uv()
        found = await plan(paths)
    except (CheckFailed, InstallError) as exc:
        if args.json:
            print(json.dumps({"result": "could not check", "error": str(exc)}))
        else:
            _say(f"hage update: could not check: {exc}")
        return 2
    if args.json:
        print(json.dumps(_plan_fields(found, paths)))
    else:
        print("\n".join(_plan_lines(found, paths)))
    return 1 if found.has_work else 0


async def _up_to_date(paths: Paths) -> bool:
    """Whether `hage update` has nothing to install, restart or drain for. A check that cannot
    run does not stop an update, as before."""
    try:
        found = await plan(paths)
    except CheckFailed:
        return False
    if found.has_work:
        return False
    text = f"hage is up to date: {found.label}."
    if found.behind and found.skipped_pull:
        text += (
            f" origin/main is {found.behind} commits ahead, but the pull is skipped:"
            f" {found.skipped_pull}."
        )
    _say(text)
    return True


def _plan_lines(found: Plan, paths: Paths) -> list[str]:
    lines = [f"target: {_target(found)}"]
    if skipped := found.skipped_pull:
        lines.append(f"pull: skipped, {skipped}")
    if found.dependencies:
        lines.append(f"dependencies out of date: {'; '.join(found.dependencies)}")
    lines += [f"companion: {line}" for line in found.companions]
    if found.daemon is None:
        lines.append("daemon: not running; nothing waits and nothing restarts")
    else:
        busy = found.daemon.busy
        if busy:
            count = len(busy)
            noun = "session" if count == 1 else "sessions"
            lines.append(
                f"busy: {count} {noun} to wait for: {_busy_text(busy)}. Cut them with"
                " `hage update --now`."
            )
        else:
            lines.append("busy: none")
        lines.append(f"restart: {_restart_text(found.daemon.supervisor)}")
        if mismatch := found.mismatch:
            running = found.daemon.version or "an older version"
            lines.append(
                f"version: the daemon runs {running}, {mismatch['why']}: restarting to load the"
                " installed code"
            )
    if off := update_check.off_reason(paths):
        lines.append(f"auto check: off ({off}); this check ran anyway")
    lines.append(f"{found.result}: run `hage update`" if found.has_work else found.result)
    return lines


def _target(found: Plan) -> str:
    if found.channel.channel == "release":
        if found.target:
            return f"{found.installed} -> {found.target} (release)"
        return f"up to date, {found.label}"
    if found.behind:
        unit = "commit" if found.behind == 1 else "commits"
        return f"{found.behind} {unit} behind origin/main, checkout {found.label}"
    return f"up to date, {found.label}"


def _restart_text(supervisor: Supervisor | None) -> str:
    if supervisor is None:
        return "hage stops the daemon and starts it again"
    if supervisor.kind == "launchd":
        return f"launchd {supervisor.name} (launchctl kickstart)"
    return f"systemd {supervisor.name}"


def _plan_fields(found: Plan, paths: Paths) -> dict[str, Any]:
    daemon = found.daemon
    return {
        "result": found.result,
        "channel": found.channel.channel,
        "installed": found.installed,
        "target": found.target,
        "behind": found.behind,
        "pullSkipped": found.skipped_pull,
        "companions": list(found.companions),
        "dependencies": list(found.dependencies),
        "mismatch": found.mismatch is not None,
        "autoCheck": update_check.off_reason(paths) or "on",
        "daemon": None
        if daemon is None
        else {
            "version": daemon.version,
            "busy": daemon.busy,
            "restart": "hage" if daemon.supervisor is None else daemon.supervisor.kind,
        },
    }


class Drain:
    """Prompts are held while a drain is on. Each update process renews it; a drain that is not
    renewed for `DRAIN_LEASE` seconds ends, so a killed update cannot hold prompts for good."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._renewed: float | None = None

    @property
    def active(self) -> bool:
        return self._renewed is not None

    def begin(self) -> None:
        self._renewed = self._clock()

    def renew(self) -> None:
        if self._renewed is not None:
            self._renewed = self._clock()

    def end(self) -> None:
        self._renewed = None

    def lapsed(self) -> bool:
        return self._renewed is not None and self._clock() - self._renewed > DRAIN_LEASE


def write_marker(paths: Paths, *, resume: bool) -> None:
    """Left for the next daemon: whether it resumes the sessions the restart interrupted."""
    paths.update_marker.write_text(json.dumps({"resume": resume}))


def read_marker(paths: Paths) -> dict[str, Any] | None:
    try:
        return json.loads(paths.update_marker.read_text())
    except FileNotFoundError:
        return None
    except ValueError:
        return {"resume": False}


def clear_marker(paths: Paths) -> None:
    paths.update_marker.unlink(missing_ok=True)


def supervisor(
    env: dict[str, str] | None = None, cgroup: Path = Path("/proc/self/cgroup")
) -> Supervisor | None:
    """The job that keeps this daemon running, if one does: launchd sets `XPC_SERVICE_NAME`
    to its label ("0" when no launchd job runs the process), systemd sets `INVOCATION_ID`."""
    env = os.environ if env is None else env
    label = env.get("XPC_SERVICE_NAME", "")
    if label not in ("", "0"):
        return Supervisor("launchd", label)
    if env.get("INVOCATION_ID"):
        with contextlib.suppress(OSError):
            units = SYSTEMD_UNIT.findall(cgroup.read_text())
            if units:
                return Supervisor("systemd", units[-1])
    return None


def supervised_by_web_job(env: dict[str, str] | None = None) -> bool:
    """True when the web LaunchAgent runs this process: its job restarts `hage web` on update."""
    return supervisor(env) == Supervisor("launchd", launch_agent.WEB_LABEL)


def restart_command(supervisor: Supervisor, uid: int) -> list[str]:
    if supervisor.kind == "launchd":
        return launchctl_kickstart(supervisor.name, uid, replace=True)
    return ["systemctl", "--user", "restart", supervisor.name]


def restart_web(home: Path) -> bool:
    """Restart `hage web` through its LaunchAgent (#908). False when the job does not serve
    `home`, or no web job is installed or loaded, so there is no web job to restart. Raises when
    launchctl cannot restart it."""
    if not launch_agent.web_job_installed(home):
        return False
    done = subprocess.run(
        launchctl_kickstart(launch_agent.WEB_LABEL, os.getuid(), replace=True),
        capture_output=True,
        text=True,
        timeout=RESTART_LIMIT,
        check=False,
    )
    if done.returncode != 0:
        # launchctl documents no exit code for a kickstart of a job that is not loaded.
        if launch_agent.print_job(launch_agent.WEB_LABEL)[0] == launch_agent.NOT_LOADED:
            return False
        detail = (done.stderr or done.stdout).strip()
        raise RuntimeError(f"launchctl kickstart exited {done.returncode}: {detail}")
    return True


def restarted_since(first_instance: str, ping: dict[str, Any]) -> bool:
    """A daemon that an update started, and not the one `hage web` first saw."""
    return ping.get("restartedByUpdate") is True and ping.get("instance") != first_instance


def install_new_code(paths: Paths) -> Installed:
    """The install step, between the drain and the restart (#688). It runs in a thread."""
    before = install_channel()
    if before.channel == "release":
        installed = Installed(before, note=upgrade.install_release())
    elif before.channel == "source":
        installed = upgrade.install_source(before)
    else:
        raise InstallError(UNMANAGED)
    return replace(installed, companions=tuple(_companions_in_new_hage(paths)))


def _companions_in_new_hage(paths: Paths) -> list[str]:
    """The companions, upgraded by a new process of the installed hage. This process loaded the
    old code, so its pins are the old ones (#688)."""
    command = [sys.executable, "-m", "hage", "--home", str(paths.home), "update-companions"]
    try:
        done = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=upgrade.COMMAND_LIMIT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [f"warning: could not upgrade the companions: {exc}"]
    if done.returncode != 0:
        tail = (done.stderr or "").strip().splitlines()[-1:] or [str(done.returncode)]
        return [f"warning: could not upgrade the companions: {tail[0]}"]
    return done.stdout.splitlines()


def print_companions(paths: Paths) -> int:
    """`hage update-companions`: the companion step of `hage update`, run by the new hage."""
    adapters, _ = registry(paths)
    for line in upgrade.install_companions(adapters):
        print(line)
    return 0


async def restart_daemon(
    paths: Paths, *, pid: int | None, supervisor: Supervisor | None, expected: str
) -> None:
    """Stop the daemon `pid` and start it again, then wait for a daemon that runs `expected`.
    Under a supervisor, the supervisor restarts it; otherwise hage sends SIGTERM and the next
    command starts a daemon."""
    if supervisor is None:
        await _stop(pid)
        client = await connect_or_start(paths)
        await client.close()
    else:
        await asyncio.to_thread(
            subprocess.run,
            restart_command(supervisor, os.getuid()),
            check=True,
            timeout=RESTART_LIMIT,
        )
    await _wait_until(
        lambda: _running_since(paths, pid, expected),
        RESTART_LIMIT,
        f"hage did not start with version {expected} in {int(RESTART_LIMIT)} s",
    )


async def _stop(pid: int | None) -> None:
    """SIGTERM to the daemon `pid`, if its command is a hage daemon; raises if it does not stop."""
    if pid is None:
        return
    if not await asyncio.to_thread(stop_process, pid, "daemon"):
        raise RuntimeError("the daemon did not stop")


async def _running_since(paths: Paths, pid: int | None, expected: str) -> bool:
    answer = await ping(paths)
    return answer is not None and answer.get("pid") != pid and answer.get("version") == expected


async def _wait_until(check: Callable[[], Awaitable[bool]], limit: float, failure: str) -> None:
    if not await poll_until(check, limit):
        raise RuntimeError(failure)


async def run(client: Client, paths: Paths, args: Any) -> int:
    """`hage update`: the command, as a person or a driven session runs it."""
    channel = install_channel()
    if channel.channel == "unmanaged":
        _say(f"hage update: {UNMANAGED}")
        return 1
    try:
        upgrade.check_uv()
    except InstallError as exc:
        _say(f"hage update: {exc}.")
        return 1
    caller = args.caller if args.detached else await _caller_session(client)
    if args.now and caller is not None:
        _say(NOW_FROM_DRIVEN)
        return 1
    if await _up_to_date(paths):
        return 0
    if args.no_restart:
        return await _install_only(paths)
    if args.detached or (caller is None and not supervised_by_web_job()):
        return await _update(client, paths, args, caller=caller)
    return _detach(paths, args, caller)


async def stranded(paths: Paths) -> bool:
    """No daemon runs, and its start would refuse for the checkout's dependencies (#910): the
    install is what lets it start."""
    if await ping(paths) is not None:
        return False
    return await asyncio.to_thread(dependencies.start_problem, "hage daemon") is not None


async def run_without_daemon(paths: Paths, args: Any) -> int:
    """`hage update` for a stranded daemon: nothing runs to drain, so install, then start it."""
    try:
        upgrade.check_uv()
    except InstallError as exc:
        _say(f"hage update: {exc}.")
        return 1
    try:
        installed = await asyncio.to_thread(install_new_code, paths)
    except (InstallError, OSError, subprocess.SubprocessError) as exc:
        _say(f"hage update: the install failed: {exc}. Nothing was restarted.")
        return 1
    _report_install(installed)
    if args.no_restart:
        _say("Not restarted (--no-restart). No daemon runs; the next command starts it.")
        return 0
    try:
        client = await connect_or_start(paths)
    except DaemonUnreachable as exc:
        _say(f"hage update: the new code is installed, but the daemon did not start: {exc}")
        return 1
    await client.close()
    _say("hage started the daemon with the new code.")
    await _finish(paths)
    return 0


async def _caller_session(client: Client) -> str | None:
    who = await client.call("session.whoami", {})
    return who["sessionId"] if who.get("known") else None


def _detach(paths: Paths, args: Any, caller: str | None) -> int:
    """A driven session's update, or one that the web job runs, goes on in a new process, so the
    restart does not stop it. The log keeps what it prints."""
    command = [sys.executable, "-m", "hage", "--home", str(paths.home), "update", "--detached"]
    if caller is not None:
        command += ["--caller", caller]
    if args.no_resume:
        command.append("--no-resume")
    if args.now:
        command.append("--now")
    if args.yes:
        command.append("--yes")
    with paths.update_log.open("ab") as log:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    who = "this session stops and resumes after the update" if caller else "hage restarts"
    print(f"Updating: {who}. Log: {paths.update_log}")
    return 0


async def _install_only(paths: Paths) -> int:
    try:
        installed = await asyncio.to_thread(install_new_code, paths)
    except (InstallError, OSError, subprocess.SubprocessError) as exc:
        _say(f"hage update: the install failed: {exc}. Nothing was restarted.")
        return 1
    _report_install(installed)
    _say("Not restarted (--no-restart). The running hage keeps its code until `hage update`.")
    await _finish(paths)
    return 0


@dataclass(frozen=True)
class DrainOptions:
    """The flags that the busy-session rules read, and the command that names itself in their text."""

    now: bool
    yes: bool
    command: str


async def drain(
    client: Client, options: DrainOptions, caller: str | None, interactive: bool
) -> dict[str, Any] | None:
    """Hold new prompts and wait for the busy sessions, or cut them, as `hage update` does. None
    when the wait is refused: the drain has ended, and nothing changed."""
    status = await client.call("update.begin", {"caller": caller})
    keep = asyncio.ensure_future(_renew(client, caller))
    try:
        if not options.now:
            status = await _wait_idle(client, status, caller, options)
        if status["busy"]:
            if not await _may_cut(status, options, interactive):
                await _end(client)
                return None
        if status["busy"] and options.now:
            _say(
                f"{options.command}: stopping now: {_turns(status)} will be cut and not sent"
                " again. They resume after it."
            )
    except asyncio.CancelledError:
        await _end(client)
        _say(f"{options.command}: cancelled. Held prompts are sent now.")
        raise
    finally:
        if not keep.done():
            keep.cancel()
    return status


async def _update(client: Client, paths: Paths, args: Any, caller: str | None) -> int:
    interactive = sys.stdin.isatty() and not args.detached
    status = await drain(
        client, DrainOptions(now=args.now, yes=args.yes, command="hage update"), caller, interactive
    )
    if status is None:
        return 1

    keep = asyncio.ensure_future(_renew(client, caller))
    backups_before = upgrade.backups(paths)
    try:
        installed = await asyncio.to_thread(install_new_code, paths)
    except (InstallError, OSError, subprocess.SubprocessError) as exc:
        await _end(client)
        _say(f"hage update: the install failed: {exc}. Nothing was restarted.")
        return 1
    finally:
        keep.cancel()

    new_version = version_check.installed()
    _report_install(installed)
    write_marker(paths, resume=not args.no_resume)
    try:
        await restart_daemon(
            paths,
            pid=status["pid"],
            supervisor=Supervisor.from_json(status["supervisor"]),
            expected=new_version,
        )
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        return await _roll_back(client, paths, args, installed, status, exc, backups_before)
    try:
        await asyncio.to_thread(restart_web, paths.home)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        _say(f"hage web did not restart: {exc}. Run `hage web uninstall`, then `hage web install`.")
    _say("hage restarted with the new code. The held prompts are sent after the resume.")
    await _finish(paths)
    return 0


async def _roll_back(
    client: Client,
    paths: Paths,
    args: Any,
    installed: Installed,
    status: dict[str, Any],
    exc: Exception,
    backups_before: set[str],
) -> int:
    """The new code did not answer with its version in time. A release goes back to the old
    version, and the store to its backup when this start migrated it. A source install stays
    stopped: its checkout is the person's to move back (#688)."""
    if installed.before.channel == "source":
        _say(_stays_stopped(paths, installed, exc))
        return 1
    old = installed.before.version
    answer = await ping(paths)
    new_pid = answer.get("pid") if answer else None
    try:
        await _stop(new_pid)
        await asyncio.to_thread(upgrade.reinstall_release, old)
        backup = upgrade.migrated_backup(paths, backups_before, answer)
        if backup is not None:
            await asyncio.to_thread(upgrade.restore_backup, paths, backup)
        write_marker(paths, resume=not args.no_resume)
        await restart_daemon(
            paths,
            pid=None,
            supervisor=Supervisor.from_json(status["supervisor"]),
            expected=old,
        )
    except (RuntimeError, OSError, subprocess.SubprocessError, InstallError) as failed:
        clear_marker(paths)
        _say(
            f"hage update: {exc}. The rollback to {old} failed too: {failed}. Run"
            f" `uv tool install hage=={old}`, then `hage update`. See {paths.log}."
        )
        return 1
    _say(
        f"hage update: {exc}. hage is back on {old}, and the sessions resume. The update did not"
        f" finish. See {paths.log} and {paths.update_log}."
    )
    return 1


def _stays_stopped(paths: Paths, installed: Installed, exc: Exception) -> str:
    lines = [f"hage update: {exc}. hage stays stopped: the new code did not start."]
    if installed.before_sha and installed.pulled and installed.root:
        lines.append(
            f"The checkout was at {installed.before_sha[:12]} before the pull. To go back:"
            f" git -C {installed.root} reset --hard {installed.before_sha}"
        )
    if installed.reinstalled and installed.before.checkout:
        spec = upgrade.editable_spec(installed.before.checkout)
        lines.append(f"Then: uv tool install --reinstall --editable {spec}")
    lines.append(f"Then run any hage command to start it. See {paths.log} and {paths.update_log}.")
    return "\n".join(lines)


def _report_install(installed: Installed) -> None:
    old, new = installed.before.version, version_check.installed()
    _say(f"hage {old} -> {new} ({installed.before.channel}): {installed.note}")
    for line in installed.companions:
        _say(line)


async def _finish(paths: Paths) -> None:
    from .cli import doctor

    await doctor(paths, problems=True)


async def _renew(client: Client, caller: str | None) -> None:
    while True:
        await asyncio.sleep(DRAIN_LEASE / 3)
        with contextlib.suppress(DaemonUnreachable, RemoteError, OSError):
            await client.call("update.status", {"caller": caller})


async def _wait_idle(
    client: Client, status: dict[str, Any], caller: str | None, options: DrainOptions
) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + DRAIN_LIMIT
    shown: str | None = None
    while status["busy"] and loop.time() < deadline:
        text = _busy_text(status["busy"])
        if text != shown:
            count = len(status["busy"])
            noun = "session" if count == 1 else "sessions"
            _say(
                f"Waiting for {count} {noun} to finish: {text}. Ctrl-C to cancel, or run"
                f" `{options.command} --now` to stop them."
            )
            shown = text
        await asyncio.sleep(DRAIN_POLL)
        status = await client.call("update.status", {"caller": caller})
    return status


async def _may_cut(status: dict[str, Any], options: DrainOptions, interactive: bool) -> bool:
    """Whether the command goes on with busy sessions. A soft restart that timed out, and a hard
    restart, ask on a terminal; with no terminal they refuse, and change nothing."""
    if options.yes:
        return True
    command = options.command
    if not interactive:
        if options.now:
            _say(
                f"{command}: stopping now cuts {_turns(status)}. Add --yes to cut them."
                " Nothing changed."
            )
        else:
            _say(
                f"{command}: {_turns(status)} still busy after"
                f" {int(DRAIN_LIMIT // 60)} min. Nothing changed. Run `{command} --now` to"
                " cut them and go on."
            )
        return False
    if not options.now:
        _say(f"Busy after {int(DRAIN_LIMIT // 60)} min: {_busy_text(status['busy'])}.")
    answer = await asyncio.to_thread(input, f"Cut {_turns(status)} now? [y/N] ")
    if answer.strip().lower() in ("y", "yes"):
        return True
    _say(f"{command}: cancelled. Held prompts are sent now.")
    return False


async def _end(client: Client) -> None:
    with contextlib.suppress(DaemonUnreachable, RemoteError, OSError):
        await client.call("update.end", {})


def _busy_text(busy: list[dict[str, Any]]) -> str:
    return ", ".join(f"{b['name']} ({', '.join(b['reasons'])})" for b in busy)


def _turns(status: dict[str, Any]) -> str:
    count = sum("turn running" in b["reasons"] for b in status["busy"])
    return f"{count} turn{'s' if count != 1 else ''}"


def _say(text: str) -> None:
    print(text, file=sys.stderr)
