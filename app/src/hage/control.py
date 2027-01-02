"""`hage daemon start|stop|restart|status` and `hage web start|stop|restart|status` (#909).

The logic runs in the CLI process, not in the daemon: the daemon may be down, and a stop must not
depend on it. The daemon checks only the caller, through its `control.daemon` and `control.web`
methods."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import dependencies, discovery, launch_agent, uninstall, update, version_check, web_agent
from .client import (
    CallerFacts,
    Client,
    DaemonUnreachable,
    RemoteError,
    connect_or_start,
    launchctl_kickstart,
    ping,
    poll_until,
)
from .paths import Paths

ACTIONS = ("start", "stop", "restart", "status")
WEB_LABEL = launch_agent.WEB_LABEL
STOP_WAIT = 15.0
CHECK_WAIT = 1.0
CALLER_WAIT = 10.0
STILL_THERE = {
    "answers": "the daemon still answers after its stop.",
    "silent": "the daemon still takes connections after its stop, but does not answer them.",
}


def mark_stopped(paths: Paths, supervisor: update.Supervisor | None) -> None:
    """Left by `hage daemon stop`: no command starts the daemon until `hage daemon start`."""
    found = supervisor.to_json() if supervisor else None
    paths.ensure().stopped_marker.write_text(json.dumps({"supervisor": found}))


def clear_stopped(paths: Paths) -> None:
    paths.stopped_marker.unlink(missing_ok=True)


def stopped_mark(paths: Paths) -> dict[str, Any] | None:
    try:
        return json.loads(paths.stopped_marker.read_text())
    except FileNotFoundError:
        return None
    except ValueError:
        return {"supervisor": None}


def spawn_detached(command: list[str], log: Path) -> None:
    """Start a process in a session of its own: a restart of the job that ran the caller spares it."""
    with log.open("ab") as out:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


async def _answers_in_time(step: Callable[[], Awaitable[None]]) -> bool:
    try:
        async with asyncio.timeout(CALLER_WAIT):
            await step()
    except TimeoutError:
        return False
    return True


async def _granted(paths: Paths, caller_facts: CallerFacts, method: str) -> bool:
    """Asks the daemon whether this caller may run the verb. A caller is checked only when a
    daemon runs: with none, no agent session can be running. False when no answer comes in time."""

    async def step() -> None:
        if await ping(paths) is not None:
            await _caller_check(paths, caller_facts, method)

    return await _answers_in_time(step)


async def _caller_granted(paths: Paths, caller_facts: CallerFacts, method: str) -> bool:
    return await _answers_in_time(lambda: _caller_check(paths, caller_facts, method))


def _recovery(paths: Paths) -> str:
    text = f"To recover, find its pid with `lsof -t {paths.lock}`, then run `kill <pid>`."
    if (
        launch_agent.supported()
        and launch_agent.serves(paths.home)
        and launch_agent.plist_path(launch_agent.LABEL).exists()
    ):
        kickstart = " ".join(launchctl_kickstart(launch_agent.LABEL, os.getuid(), replace=True))
        text += f" Under launchd, `{kickstart}` restarts it."
    return text


def _unanswered(command: str, paths: Paths) -> int:
    print(
        f"{command}: the daemon does not answer the caller check within {CALLER_WAIT:g} s, so the"
        f" command is refused. {_recovery(paths)}",
        file=sys.stderr,
    )
    return 1


async def _caller_check(paths: Paths, caller_facts: CallerFacts, method: str) -> None:
    client = await Client.connect(paths)
    try:
        client.facts = await caller_facts(client)
        await client.call(method)
    finally:
        await client.close()


async def daemon(
    paths: Paths,
    action: str,
    *,
    caller_facts: CallerFacts,
    as_json: bool = False,
    now: bool = False,
    yes: bool = False,
    no_resume: bool = False,
) -> int:
    if action in ("start", "restart"):
        if not await _granted(paths, caller_facts, "control.daemon"):
            return _unanswered(f"hage daemon {action}", paths)
    if action == "start":
        return await _start(paths)
    if action == "stop":
        return await _stop(paths, caller_facts)
    if action == "restart":
        return await _restart(paths, caller_facts, Options(now=now, yes=yes, no_resume=no_resume))
    if action == "status":
        return await _status(paths, as_json)
    raise NotImplementedError(action)


@dataclass(frozen=True)
class Options:
    """The flags of `hage daemon restart` that the busy-session rules of `hage update` read."""

    now: bool = False
    yes: bool = False
    no_resume: bool = False


async def _restart(paths: Paths, caller_facts: CallerFacts, args: Options) -> int:
    if await ping(paths) is None:
        return await _start(paths)
    client = await Client.connect(paths)
    client.facts = await caller_facts(client)
    drain = update.DrainOptions(now=args.now, yes=args.yes, command="hage daemon restart")
    try:
        status = await update.drain(client, drain, None, sys.stdin.isatty())
    finally:
        await client.close()
    if status is None:
        return 1
    update.write_marker(paths, resume=not args.no_resume)
    try:
        await update.restart_daemon(
            paths,
            pid=status["pid"],
            supervisor=update.Supervisor.from_json(status["supervisor"]),
            expected=version_check.installed(),
        )
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        update.clear_marker(paths)
        print(f"hage daemon restart: {exc}. See {paths.log}.", file=sys.stderr)
        return 1
    print("hage daemon restart: the daemon restarted. The interrupted sessions resume.")
    return 0


async def _start(paths: Paths) -> int:
    if dependencies.start_refused("hage daemon"):
        return 1
    mark = stopped_mark(paths) or {}
    facts = await _daemon_facts(paths, CALLER_WAIT)
    if facts["answers"] is False:
        print(_silent_text("hage daemon start", CALLER_WAIT, paths), file=sys.stderr)
        return 1
    clear_stopped(paths)
    if facts["running"]:
        print(_daemon_text(facts))
        return 0
    job = update.Supervisor.from_json(mark.get("supervisor"))
    if job is not None and job.kind == "systemd":
        code, text = await asyncio.to_thread(_systemctl, "start", job.name)
        if code != 0:
            print(
                f"hage daemon start: systemctl --user start {job.name} exited {code} ({text})",
                file=sys.stderr,
            )
            return 1
        return await _job_up(paths, "systemd unit " + job.name)
    if launch_agent.supported() and launch_agent.serves(paths.home):
        if launch_agent.plist_path(launch_agent.LABEL).exists():
            return await _start_job(paths)
    client = await connect_or_start(paths)
    await client.close()
    print("hage daemon start: the daemon started.")
    return 0


async def _start_job(paths: Paths) -> int:
    loaded, _ = await asyncio.to_thread(launch_agent.load, launch_agent.LABEL)
    if not loaded:
        await asyncio.to_thread(
            subprocess.run, launchctl_kickstart(launch_agent.LABEL, os.getuid()), check=False
        )
    return await _job_up(paths, "launchd")


async def _job_up(paths: Paths, owner: str) -> int:
    if await _wait_running(paths) is None:
        print(
            f"hage daemon start: {owner} did not bring the daemon up; see {paths.log}",
            file=sys.stderr,
        )
        return 1
    print(f"hage daemon start: {owner} runs the daemon now.")
    return 0


async def _wait_running(paths: Paths) -> dict[str, Any] | None:
    return await poll_until(lambda: ping(paths), STOP_WAIT, 0.1)


async def _status(paths: Paths, as_json: bool) -> int:
    facts = await _daemon_facts(paths, CHECK_WAIT)
    if as_json:
        print(json.dumps(facts))
    elif facts["answers"] is False:
        print(_silent_text("hage daemon status", CHECK_WAIT, paths), file=sys.stderr)
    else:
        print(_daemon_text(facts))
    return 1 if facts["answers"] is False else 0


def _silent_text(command: str, wait: float, paths: Paths) -> str:
    return (
        f"{command}: the daemon takes connections but does not answer them within {wait:g} s."
        f" {_recovery(paths)}"
    )


async def _daemon_facts(paths: Paths, wait: float) -> dict[str, Any]:
    mark = stopped_mark(paths)
    facts: dict[str, Any] = {
        "running": False,
        "answers": None,
        "stoppedOnPurpose": mark is not None,
        "pid": None,
        "version": None,
        "startedAt": None,
        "codePath": None,
        "installedCodePath": version_check.CODE_PATH,
        "matchesInstalled": None,
        "notInstalledReason": None,
        "owner": None,
    }
    try:
        async with asyncio.timeout(wait):
            answer = await ping(paths)
    except TimeoutError:
        return {**facts, "running": True, "answers": False}
    if answer is None:
        return facts
    reason = _install_check(
        answer.get("codePath"), answer.get("version"), answer.get("codeLoadedAt")
    )
    facts.update(
        running=True,
        answers=True,
        pid=answer.get("pid"),
        version=answer.get("version"),
        startedAt=answer.get("codeLoadedAt"),
        codePath=answer.get("codePath"),
        matchesInstalled=reason is None,
        notInstalledReason=reason,
    )
    with contextlib.suppress(TimeoutError, DaemonUnreachable, OSError, RemoteError):
        async with asyncio.timeout(CHECK_WAIT):
            facts["owner"] = _owner(await _supervisor(paths))
    return facts


async def _supervisor(paths: Paths) -> update.Supervisor | None:
    client = await Client.connect(paths)
    try:
        reply = await client.call("update.status", {})
        return update.Supervisor.from_json(reply.get("supervisor"))
    finally:
        await client.close()


async def _supervisor_or_unknown(paths: Paths) -> update.Supervisor | None:
    try:
        async with asyncio.timeout(CHECK_WAIT):
            return await _supervisor(paths)
    except TimeoutError:
        return None


def _owner(supervisor: update.Supervisor | None) -> str:
    if supervisor is None:
        return "none: a command started it, and the next command that finds none starts it"
    if supervisor.kind == "launchd":
        return f"launchd job {supervisor.name}"
    return f"systemd unit {supervisor.name}"


def _started_text(stamp: float | None) -> str:
    if stamp is None:
        return "unknown"
    return time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(stamp))


def _install_check(code: str | None, running: str | None, loaded_at: float | None) -> str | None:
    """Why the code that runs is not the installed hage, or None when it is: another folder, or
    the version check's reason."""
    if code != version_check.CODE_PATH:
        return version_check.CODE_PATH
    found = version_check.mismatch(running, loaded_at)
    return found["why"] if found else None


def _installed_text(matches: bool | None, reason: str | None, restart: str) -> str:
    if matches is None:
        return "unknown: it does not say which code it runs"
    if matches:
        return "matches the installed hage"
    return f"NOT the installed hage ({reason}). Run `{restart}` to load it."


def _owner_unknown() -> str:
    return (
        "unknown: the job check got no answer (none within"
        f" {CHECK_WAIT:g} s, or the daemon closed the connection)"
    )


def _daemon_text(facts: dict[str, Any]) -> str:
    if not facts["running"]:
        if facts["stoppedOnPurpose"]:
            return "daemon: not running; stopped on purpose (`hage daemon start` starts it)"
        return "daemon: not running; the next command starts it"
    lines = [
        "daemon: running",
        f"  {'pid':<12}{facts['pid']}",
        f"  {'version':<12}{facts['version']}",
        f"  {'started':<12}{_started_text(facts['startedAt'])}",
        f"  {'code':<12}{facts['codePath']}",
        f"  {'installed':<12}"
        + _installed_text(
            facts["matchesInstalled"], facts["notInstalledReason"], "hage daemon restart"
        ),
        f"  {'owner':<12}{facts['owner'] or _owner_unknown()}",
    ]
    return "\n".join(lines)


def _interrupted_text(count: int) -> str:
    if count == 0:
        return "It interrupted no session."
    if count == 1:
        return "It interrupted 1 session; `hage resume --interrupted` resumes it."
    return f"It interrupted {count} sessions; `hage resume --interrupted` resumes them."


async def _stop(paths: Paths, caller_facts: CallerFacts) -> int:
    try:
        async with asyncio.timeout(CHECK_WAIT):
            answer = await ping(paths)
    except TimeoutError:
        print(
            "hage daemon stop: the daemon takes connections but does not answer them, so the"
            f" command sends it no signal. {_recovery(paths)}",
            file=sys.stderr,
        )
        return 1
    if answer is not None and not await _caller_granted(paths, caller_facts, "control.daemon"):
        return _unanswered("hage daemon stop", paths)
    job = _job_of(paths, await _supervisor_or_unknown(paths) if answer is not None else None)
    mark_stopped(paths, job)
    if job is not None and not await _job_stopped(paths, job):
        return 1
    if answer is None:
        print(
            "hage daemon stop: the daemon was not running. No command starts it until `hage daemon"
            " start`."
        )
        return 0
    if not await asyncio.to_thread(discovery.stop_process, answer["pid"], "daemon"):
        clear_stopped(paths)
        print(f"hage daemon stop: the daemon (pid {answer['pid']}) did not stop.", file=sys.stderr)
        return 1
    if (seen := await _seen_after_stop(paths)) is not None:
        print(f"hage daemon stop: {STILL_THERE[seen]}", file=sys.stderr)
        return 1
    interrupted = _interrupted_text(answer.get("drivenSessions", 0))
    print(
        f"hage daemon stop: the daemon stopped. {interrupted} No command starts the daemon until"
        " `hage daemon start`."
    )
    return 0


async def _seen_after_stop(paths: Paths) -> str | None:
    """None once no daemon takes a connection; else what the last check saw, after STOP_WAIT s."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + STOP_WAIT
    while (seen := await _stop_check(paths)) is not None and loop.time() < deadline:
        await asyncio.sleep(0.1)
    return seen


async def _stop_check(paths: Paths) -> str | None:
    # asyncio can leave a connection open with no answer when it accepts it as the server closes.
    try:
        async with asyncio.timeout(CHECK_WAIT):
            return None if await ping(paths) is None else "answers"
    except TimeoutError:
        return "silent"


async def _job_stopped(paths: Paths, job: update.Supervisor) -> bool:
    """Unload the launchd job or stop the systemd unit, so the job does not start the daemon again."""
    if job.kind == "launchd":
        ok, text = await asyncio.to_thread(launch_agent.stop, launch_agent.LABEL)
        if ok:
            return True
        message = f"launchctl did not unload the job ({text})"
    else:
        code, text = await asyncio.to_thread(_systemctl, "stop", job.name)
        if code == 0:
            return True
        message = f"systemctl --user stop {job.name} exited {code} ({text})"
    clear_stopped(paths)
    print(f"hage daemon stop: {message}", file=sys.stderr)
    return False


def _systemctl(verb: str, unit: str) -> tuple[int, str]:
    try:
        done = subprocess.run(
            ["systemctl", "--user", verb, unit],
            capture_output=True,
            text=True,
            timeout=launch_agent.LAUNCHCTL_LIMIT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, str(exc)
    return done.returncode, (done.stderr or done.stdout).strip()


def _job_of(paths: Paths, supervisor: update.Supervisor | None) -> update.Supervisor | None:
    """The job that keeps the daemon up: the one that runs it, else the installed LaunchAgent."""
    if supervisor is not None:
        return supervisor
    if launch_agent.supported() and launch_agent.serves(paths.home):
        if launch_agent.plist_path(launch_agent.LABEL).exists():
            return update.Supervisor("launchd", launch_agent.LABEL)
    return None


PID_IN_PRINT = re.compile(r"\bpid = (\d+)")


async def web(
    paths: Paths,
    action: str,
    *,
    port: int | None,
    caller_facts: CallerFacts,
    as_json: bool = False,
    detached: bool = False,
) -> int:
    if action == "status":
        return _web_status(paths, as_json)
    takes_port = action != "stop" and port is not None
    if takes_port and (refused := web_agent.port_refusal(port)):
        print(f"hage web {action}: {refused}", file=sys.stderr)
        return 1
    if not detached and not await _granted(paths, caller_facts, "control.web"):
        return _unanswered(f"hage web {action}", paths)
    if action == "stop":
        return _web_stop(paths)
    if (
        launch_agent.web_job_installed(paths.home)
        and (job_port := launch_agent.plist_port(WEB_LABEL)) is not None
    ):
        if port is not None and port != job_port:
            print(
                f"hage web {action}: the web LaunchAgent runs on port {job_port}, not {port}."
                f" Run `hage web install --port {port} --force` to move it.",
                file=sys.stderr,
            )
            return 1
        port = job_port
    if port is None:
        port = web_agent.DEFAULT_PORT
    if action in ("start", "restart") and (refused := web_agent.held_refusal(paths, port)):
        print(f"hage web {action}: {refused}", file=sys.stderr)
        return 1
    if action == "start":
        return await _web_start(paths, port)
    return await _web_restart(paths, port, detached)


def _launchd_pid() -> int | None:
    code, text = launch_agent.print_job(WEB_LABEL)
    found = PID_IN_PRINT.search(text) if code == 0 else None
    return int(found.group(1)) if found else None


def _web_running(paths: Paths) -> list[dict[str, Any]]:
    """Each running `hage web`, with the reason it is not the installed hage, if it is not."""
    job_pid = _launchd_pid() if launch_agent.web_job_installed(paths.home) else None
    rows = []
    for file, pid in uninstall.web_processes(paths.home):
        port = uninstall.port_of(file)
        info = uninstall.web_info(paths.home, port) or {}
        code = info.get("codePath")
        reason = (
            None
            if code is None
            else _install_check(code, info.get("version"), info.get("codeLoadedAt"))
        )
        rows.append(
            {
                "port": port,
                "pid": pid,
                "owner": "launchd job " + WEB_LABEL if pid == job_pid else "a command started it",
                "startedAt": info.get("startedAt"),
                "codePath": code,
                "matchesInstalled": None if code is None else reason is None,
                "notInstalledReason": reason,
            }
        )
    return rows


def _web_status(paths: Paths, as_json: bool) -> int:
    running = _web_running(paths)
    if as_json:
        print(
            json.dumps(
                {
                    "running": running,
                    "launchdJob": launch_agent.web_job_installed(paths.home),
                    "installedCodePath": version_check.CODE_PATH,
                }
            )
        )
        return 0
    if not running:
        print("web: not running")
    for row in running:
        print(f"web: running on port {row['port']} (pid {row['pid']}), owner: {row['owner']}")
        print(f"  {'started':<12}{_started_text(row['startedAt'])}")
        print(f"  {'code':<12}{row['codePath'] or 'unknown'}")
        print(
            f"  {'installed':<12}"
            + _installed_text(
                row["matchesInstalled"], row["notInstalledReason"], "hage web restart"
            )
        )
    return 0


def _web_stop(paths: Paths) -> int:
    if launch_agent.web_job_installed(paths.home):
        stopped, text = launch_agent.stop(WEB_LABEL)
        if not stopped:
            print(f"hage web stop: launchctl did not unload the job ({text})", file=sys.stderr)
            return 1
    found = uninstall.web_processes(paths.home)
    if failed := uninstall.stop_web_processes(paths.home):
        print(f"hage web stop: hage web (pid {failed[0]}) did not stop.", file=sys.stderr)
        return 1
    paths.ensure().web_stopped_marker.write_text("{}")
    print(
        "hage web stop: hage web stopped." if found else "hage web stop: hage web was not running."
    )
    return 0


async def _web_start(paths: Paths, port: int) -> int:
    if web_agent.serving(paths, port):
        print(f"hage web start: hage web already runs on port {port}.")
        return 0
    if dependencies.start_refused("hage web"):
        return 1
    try:
        client = await connect_or_start(paths)
        await client.close()
    except DaemonUnreachable as exc:
        print(f"hage web start: {exc}; the page shows it.", file=sys.stderr)
    paths.web_stopped_marker.unlink(missing_ok=True)
    if launch_agent.web_job_installed(paths.home):
        loaded, _ = await asyncio.to_thread(launch_agent.load, WEB_LABEL)
        if not loaded:
            await asyncio.to_thread(
                subprocess.run, launchctl_kickstart(WEB_LABEL, os.getuid()), check=False
            )
        owner = f"launchd job {WEB_LABEL}"
    else:
        command = [
            sys.executable,
            "-m",
            "hage",
            "--home",
            str(paths.home),
            "web",
            "--port",
            str(port),
        ]
        spawn_detached(command, paths.web_stderr)
        owner = "a detached process"
    if not await _web_serving(paths, port):
        print(
            f"hage web start: hage web did not come up on port {port}; see {paths.web_stderr}",
            file=sys.stderr,
        )
        return 1
    print(f"hage web start: running on port {port} ({owner}).")
    return 0


async def _web_serving(paths: Paths, port: int) -> bool:
    answer = await poll_until(
        lambda: asyncio.to_thread(web_agent.serving, paths, port), STOP_WAIT, 0.2
    )
    return bool(answer)


async def _web_restart(paths: Paths, port: int, detached: bool) -> int:
    if not detached and update.supervised_by_web_job():
        command = [
            sys.executable,
            "-m",
            "hage",
            "--home",
            str(paths.home),
            "web",
            "restart",
            "--port",
            str(port),
            "--detached",
        ]
        spawn_detached(command, paths.control_log)
        print(f"hage web restart: restarting in a detached process. Log: {paths.control_log}")
        return 0
    if launch_agent.web_job_installed(paths.home):
        try:
            restarted = await asyncio.to_thread(update.restart_web, paths.home)
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            print(f"hage web restart: {exc}", file=sys.stderr)
            return 1
        if restarted:
            if not await _web_serving(paths, port):
                print(
                    f"hage web restart: hage web did not come up on port {port}.", file=sys.stderr
                )
                return 1
            print(f"hage web restart: launchd restarted hage web on port {port}.")
            return 0
    if (stopped := _web_stop(paths)) != 0:
        return stopped
    return await _web_start(paths, port)
