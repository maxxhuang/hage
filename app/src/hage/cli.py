"""The CLI: a thin client of the daemon's socket. It never opens the store."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import math
import os
import select
import shutil
import signal
import socket
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import (
    control,
    dependencies,
    discovery,
    grants,
    launch_agent,
    session_window,
    uninstall,
    update_check,
    version_check,
    web_agent,
)
from . import update as hage_update
from .adapters.base import SESSION_ID_ENV
from .adapters.hook_files import InstallWrite, file_kind
from .client import (  # noqa: F401 - re-exported
    Client,
    DaemonUnreachable,
    RemoteError,
    connect_or_start,
    ping,
    poll_until,
)
from .herdr import drop_pane_identity
from .install import install_channel
from .jsonrpc import METHOD_NOT_FOUND
from .paths import Paths, SocketPathTooLong
from .shown_model import MODEL_KEYS, PANE_CONFIG_REFUSAL, shown
from .store import AGENT, EXTENSION, RULE
from .version_check import mismatch as version_mismatch


def _leave_pane() -> None:
    """The daemon and the bridge are not the agent of the pane they were started in, and
    every process they start inherits their environment (#203)."""
    kept = drop_pane_identity(os.environ)
    for key in os.environ.keys() - kept.keys():
        del os.environ[key]


async def _web(paths: Paths, port: int, open_browser: bool) -> int:
    if dependencies.start_refused("hage web"):
        return 1
    from . import web

    web.setup_log()
    try:
        sock = web_agent.listen(port)
    except OSError as exc:
        if uninstall.web_pid_names(paths.home, port, os.getpid()):
            uninstall.remove_web_files(paths.home, port)
        own = web_agent.serving(paths, port)
        reason = f"already runs on port {port}" if own else web_agent.refusal_text(port, exc)
        print(f"hage web: {reason}", file=sys.stderr)
        return 1
    try:
        await asyncio.to_thread(_write_web_files, paths.ensure(), port)
        await _serve_web(paths, port, sock, open_browser)
    finally:
        if uninstall.web_pid_names(paths.home, port, os.getpid()):
            uninstall.remove_web_files(paths.home, port)
        sock.close()
    return 0


def _write_web_files(paths: Paths, port: int) -> None:
    """The pid file goes last: it says that this process listens on the port."""
    info = {
        "startedAt": time.time(),
        "codePath": version_check.CODE_PATH,
        "version": version_check.RUNNING,
        "codeLoadedAt": version_check.LOADED_AT,
    }
    uninstall.web_info_path(paths.home, port).write_text(json.dumps(info))
    uninstall.web_pid_path(paths.home, port).write_text(str(os.getpid()))


async def _serve_web(paths: Paths, port: int, sock: socket.socket, open_browser: bool) -> None:
    from . import web

    # Start the daemon if it is absent, once. If it dies later the page says so.
    first: str | None = None
    try:
        client = await connect_or_start(paths)
        first = (await client.call("daemon.ping")).get("instance")
        await client.close()
    except (DaemonUnreachable, RemoteError) as exc:
        print(f"hage: {exc}; serving the page anyway", file=sys.stderr)
    server, url = web.build_server(paths, port=port)
    print(url, flush=True)
    if open_browser:
        import webbrowser

        webbrowser.open(url)
    # The web LaunchAgent restarts this process on update, so it must not also run itself again.
    follow = None
    if not hage_update.supervised_by_web_job():
        follow = asyncio.ensure_future(_rerun_after_update(paths, port, first))
    try:
        await server.serve(sockets=[sock])
    finally:
        if follow is not None:
            follow.cancel()


async def _rerun_after_update(paths: Paths, port: int, first: str | None) -> None:
    """`hage update` restarts the daemon, not this server: the server runs itself again, on the
    new code, at the same port. Its pages reload when it answers (#687)."""
    seen = first
    while True:
        await asyncio.sleep(2)
        try:
            answer = await ping(paths)
            if answer is None:
                continue
            if seen is None:
                seen = answer.get("instance")
            elif hage_update.restarted_since(seen, answer):
                _run_again(paths, port)
        except Exception as exc:  # noqa: BLE001 - a daemon that restarts must not end the watch
            print(f"hage web: cannot run again after the update: {exc}", file=sys.stderr)


def _run_again(paths: Paths, port: int) -> None:
    sys.stdout.flush()
    sys.stderr.flush()
    command = [sys.executable, "-m", "hage", "--home", str(paths.home), "web", "--port", str(port)]
    os.execv(sys.executable, command)


def _config_from(args: Any) -> dict[str, str]:
    """Only what the caller stated. An option nobody chose is never pinned."""
    config: dict[str, str] = {}
    if getattr(args, "model", None):
        config["model"] = args.model
    for item in getattr(args, "set", []) or []:
        key, _, value = item.partition("=")
        if not value:
            raise SystemExit(f"hage: --set expects KEY=VALUE, got {item!r}")
        config[key] = value
    return config


CONFIG_STATUS = {
    "applied": "applied",
    "held": "held: applies when the running turn ends",
    "failed": "not applied",
}


def _config_change(args: Any) -> dict[str, str | None]:
    """`hage config`: what to change; None is the agent's default."""
    change: dict[str, str | None] = dict(_config_from(args))
    for key in args.unset or []:
        if key in change:
            raise SystemExit(f"hage: {key} is both set and unset")
        change[key] = None
    return change


def _print_config(result: dict[str, Any]) -> None:
    """A change prints one line with its status; a read prints the stated config, the
    reported model and a held change. A pane or foreign session has only its report."""
    config, held, status = result["config"], result.get("held") or {}, result.get("status")
    if status:
        line = f"{result['sessionId']}: {_render_config(config).strip() or 'agent default'}"
        if status == "held" and not held:
            line += " (applies when the session resumes)"
        else:
            line += f" ({CONFIG_STATUS.get(status, status)})"
        print(line)
        return
    print(result["sessionId"])
    observed = result.get("runsIn") == "pane" or (result.get("origin") == "foreign" and not config)
    if not observed:
        print(f"  stated: {_render_config(config).strip() or 'agent default'}")
    print(f"  reported: {_reported_line(result)}")
    if held:
        pending = " ".join(f"{k}={v or 'agent default'}" for k, v in sorted(held.items()))
        print(f"  held for the end of the running turn: {pending}")
    if result.get("runsIn") == "pane":
        print(f"  {PANE_CONFIG_REFUSAL}")


def _reported_line(result: dict[str, Any]) -> str:
    reported = result.get("reported")
    if not reported:
        return "nothing yet"
    value = "/".join(v for v in (reported.get("model"), reported.get("effort")) if v)
    at = reported.get("at")
    notes = ["just now" if not at or time.time() - at < 60 else f"{_ago(at).strip()} ago"]
    rule = shown({**result, "heldConfig": result.get("held")})
    if rule.mark == "stated":
        notes.append("differs from stated")
    elif rule.mark == "applying":
        notes.append("applying: " + _render_config(rule.target).strip())
    return f"{value} ({'; '.join(notes)})"


def _render_config(config: dict[str, str] | None) -> str:
    if not config:
        return ""
    return " " + " ".join(f"{k}={v}" for k, v in sorted(config.items()))


OWN_SESSION_HELP = "the session; left out, the session that runs this command"
# A session read from a lossy copy (`fidelity`, #807): one word for `ls`, one note for `read`.
REDUCED_FIDELITY = "reduced fidelity"
REDUCED_NOTE = "hage reads a lossy copy, not the full record"

LS_WINDOW = 7 * 24 * 3600
_AGE_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
# What a prompt sent during a turn did.
DURING_TURN = {
    "steered": "steered the running turn",
    "queued": "queued as the next turn",
    "interrupted": "interrupted the turn, then sent",
    "started": "started a turn",
    "held": "held: hage is updating; it is sent after the update",
}


# `hage models` waits this long for a refresh, inside the daemon's 30 s method limit.
MODELS_WAIT = 25.0


def _age(text: str | None) -> float | None:
    """`--since 24h`. `all` is 0 rather than None, because None means "use the default"
    and the difference between them is a whole fleet."""
    if text is None:
        return None
    if text.strip().lower() in ("all", "any", "0"):
        return 0.0
    body, unit = text[:-1], text[-1].lower()
    if unit not in _AGE_UNITS or not body.replace(".", "").isdigit():
        raise SystemExit(f"hage: --since wants a duration like 24h or 7d, got {text!r}")
    return float(body) * _AGE_UNITS[unit]


def _ago(when: float | None) -> str:
    """An adjective computed at the moment of reading. Never stored: a stored one drifts
    away from the thing it describes, while a timestamp cannot."""
    if not when:
        return "        -"
    seconds = max(0.0, time.time() - when)
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds / size:7.0f}{unit}"
    return f"{seconds:7.0f}s"


def _staleness(result: dict[str, Any]) -> str:
    """Say what was read and what was not. "The file grew" is never reported as
    "caught up"."""
    read = time.strftime("%H:%M:%S", time.localtime(result["readAt"]))
    wrote = _ago(result["activityAt"]).strip()
    where = (
        f"journal seq {result['offset']}/{result['size']}"
        if result.get("journal")
        else f"{result['offset']}/{result['size']} bytes"
    )
    line = f"[read at {read}; agent last wrote {wrote} ago; {where}"
    if result["truncated"]:
        line += "; TRUNCATED at the read budget, more remains"
    if result.get("inFlight"):
        line += f"; {len(result['inFlight'])} tool call(s) started and unfinished"
    return line + "]"


def _warn_gate(gate: dict[str, Any] | None) -> None:
    """A partial gate is stated at creation, not left to be discovered. The app never
    claims coverage it does not have."""
    if gate and gate.get("note"):
        print(f"  gate={gate.get('coverage')}: {gate['note']}", file=sys.stderr)


# What an agent reports about itself, not about the conversation.
QUIET_KINDS = frozenset(
    {
        "usage_update",
        "available_commands_update",
        "session_info_update",
        "current_mode_update",
        "config_option_update",
    }
)
STREAMED = ("agent_message_chunk", "agent_thought_chunk", "user_message_chunk")

BOLD_CYAN, DIM, DIM_ITALIC, YELLOW, BOLD_RED, GREEN, RED = (
    "1;36",
    "2",
    "2;3",
    "33",
    "1;31",
    "32",
    "31",
)


class UpdatePrinter:
    """Prints `session.update`s as a person reads them. The answer stays plain."""

    def __init__(self, write: Any, *, color: bool) -> None:
        self.write = write
        self.color = color
        self.streaming: str | None = None

    def paint(self, style: str, text: str) -> str:
        return f"\x1b[{style}m{text}\x1b[0m" if self.color and text else text

    def line(self, text: str) -> None:
        self.write(("\n" if self.streaming else "") + text + "\n")
        self.streaming = None

    def __call__(self, params: dict[str, Any]) -> None:
        update = params.get("update") or {}
        kind = update.get("sessionUpdate", "?")
        replay = bool(params.get("replay"))
        if kind in QUIET_KINDS:
            return
        if kind in STREAMED:
            text = (update.get("content") or {}).get("text", "")
            style = {"agent_thought_chunk": DIM_ITALIC, "user_message_chunk": BOLD_CYAN}.get(kind)
            if replay:
                # A replayed frame is a whole message, not a chunk of one.
                self.line(
                    self.paint(DIM, "history | ") + (self.paint(style, text) if style else text)
                )
                return
            if self.streaming and self.streaming != kind:
                self.write("\n")
            self.streaming = kind
            self.write(self.paint(style, text) if style else text)
        elif kind == "permission_requested":
            tc = update.get("toolCall") or {}
            raw = tc.get("rawInput") or {}
            what = raw.get("command") or tc.get("title") or tc.get("name") or ""
            ask = update.get("askId")
            self.line(
                "\n"
                + self.paint(BOLD_RED, f"[blocked on you] {ask}  {tc.get('kind') or ''}  {what}")
                + f"\n  hage show {ask}  |  hage allow … | hage deny …"
            )
        elif kind == "permission_resolved":
            answer = update.get("optionId") or "no answer"
            self.line(self.paint(BOLD_RED, f"[answered] {update.get('askId')}  {answer}"))
        elif kind == "turn_started":
            self.line(
                "\n" + self.paint(BOLD_CYAN, f"▶ ({update.get('from')}) {update.get('prompt', '')}")
            )
            line = update.get("handoffLine")
            if isinstance(line, str) and line:
                self.line(f"  handoff: {line}")
        elif kind == "turn_ended":
            how = update.get("stopReason") or f"outcome {update.get('outcome')}"
            if update.get("error"):
                how = f"{how}: {update['error']}"
            self.line(
                self.paint(GREEN if how == "end_turn" else RED, f"■ turn ended: {how}") + "\n"
            )
        elif kind == "tool_call":
            title = update.get("title") or update.get("rawInput") or ""
            self.line(self.paint(YELLOW, f"{'history | ' if replay else ''}⚙ {title}"))
        elif kind == "config_update":
            stated = _render_config(update.get("config")).strip() or "agent default"
            how = CONFIG_STATUS.get(update.get("status") or "", update.get("status"))
            error = f": {update['error']}" if update.get("error") else ""
            self.line(self.paint(DIM, f"[config] {stated} ({how}{error})"))
        elif kind == "tool_call_update":
            if update.get("status") == "failed":
                title = update.get("title") or update.get("toolCallId") or ""
                self.line(self.paint(RED, f"✗ failed {title}"))
        else:
            self.line(self.paint(DIM, f"[{kind}]"))


def _stdout(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


_printer: UpdatePrinter | None = None


def _render_update(params: dict[str, Any]) -> None:
    global _printer
    if _printer is None:
        color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
        _printer = UpdatePrinter(_stdout, color=color)
    _printer(params)


class _VersionAction(argparse.Action):
    def __init__(self, option_strings, dest=argparse.SUPPRESS, help=None):
        super().__init__(option_strings=option_strings, dest=dest, nargs=0, help=help)

    def __call__(self, parser, namespace, values, option_string=None):
        channel = install_channel()
        print(f"hage {channel.version} ({channel.label()})")
        parser.exit()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hage", description="Manage coding-agent sessions.")
    parser.add_argument("--home", default=None, help="state directory (default ~/.hage)")
    parser.add_argument(
        "--version", action=_VersionAction, help="show the version and the install channel"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_daemon = sub.add_parser(
        "daemon",
        help="run the daemon in the foreground; start, stop, restart or status it; or install or"
        " uninstall its LaunchAgent",
    )
    p_daemon.add_argument("action", nargs="?", choices=("install", "uninstall", *control.ACTIONS))
    p_daemon.add_argument("--json", action="store_true", help="with status: the facts as JSON")
    p_daemon.add_argument("--now", action="store_true", help="with restart: cut the running turns")
    p_daemon.add_argument("--yes", action="store_true", help="answer yes to a question about cuts")
    p_daemon.add_argument(
        "--no-resume", action="store_true", help="with restart: leave the interrupted sessions"
    )
    p_daemon.add_argument(
        "--force",
        action="store_true",
        help="with install: replace a LaunchAgent plist that differs (the old one is kept as .bak)",
    )
    p_doctor = sub.add_parser(
        "doctor", help="check everything hage needs on this machine, and say the fix"
    )
    p_doctor.add_argument(
        "--problems",
        action="store_true",
        help="only the failing and warning rows, or 'all checks pass'",
    )

    p_setup = sub.add_parser(
        "setup", help="set hage up for the coding agents this machine has: adapters, hooks, Toad"
    )
    p_setup.add_argument(
        "--no-service",
        action="store_true",
        help="leave the LaunchAgents of the daemon and hage web alone",
    )
    p_setup.add_argument(
        "--yes",
        action="store_true",
        help="answer yes to every question (also HAGE_YES=1)",
    )

    p_update = sub.add_parser(
        "update",
        help="install the new hage and restart it, after the busy sessions finish",
    )
    p_update.add_argument(
        "--now", action="store_true", help="cut the running turns and restart at once"
    )
    p_update.add_argument("--yes", action="store_true", help="answer yes to a question about cuts")
    p_update.add_argument(
        "--no-resume", action="store_true", help="leave the interrupted sessions interrupted"
    )
    p_update.add_argument(
        "--no-restart", action="store_true", help="only install the new code; do not restart"
    )
    p_update.add_argument(
        "--check",
        action="store_true",
        help="show what an update would do and change nothing; exit 0 nothing to do, 1 something"
        " to do, 2 the check could not run",
    )
    p_update.add_argument("--json", action="store_true", help="with --check: the plan as JSON")
    p_update.add_argument("--detached", action="store_true", help=argparse.SUPPRESS)
    p_update.add_argument("--caller", default=None, help=argparse.SUPPRESS)

    sub.add_parser("update-companions")

    p_uninstall = sub.add_parser(
        "uninstall", help="stop hage, remove what it wrote into each agent and the tool"
    )
    p_uninstall.add_argument("--dry-run", action="store_true", help="list what would go")
    p_uninstall.add_argument("--purge", action="store_true", help="also remove ~/.hage")
    p_uninstall.add_argument("--yes", action="store_true", help="do not ask")

    p_web = sub.add_parser(
        "web",
        help="serve the fleet view to a browser on this machine; start, stop, restart or status"
        " it; or install or uninstall its LaunchAgent",
    )
    p_web.add_argument("action", nargs="?", choices=("install", "uninstall", *control.ACTIONS))
    p_web.add_argument(
        "--port",
        type=int,
        default=None,
        help="the port (default 8765; a LaunchAgent keeps its own)",
    )
    p_web.add_argument("--json", action="store_true", help="with status: the facts as JSON")
    p_web.add_argument("--detached", action="store_true", help=argparse.SUPPRESS)
    p_web.add_argument("--open", action="store_true", help="open it in the default browser")
    p_web.add_argument(
        "--force",
        action="store_true",
        help="with install: replace a LaunchAgent plist that differs (the old one is kept as .bak)",
    )

    p_new = sub.add_parser("new", help="create a session")
    # Not a fixed list: the daemon owns the adapter registry and answers for an
    # agent it does not have. A second copy here would drift the moment one is added.
    p_new.add_argument(
        "--agent", default=None, help="the agent to start (default: the daemon's default agent)"
    )
    p_new.add_argument("--cwd", default=None)
    p_new.add_argument("--task", default=None, help="file this session under a task")
    p_new.add_argument(
        "--parent", default=None, help="spawn from this session: its directory, its task"
    )
    p_new.add_argument(
        "--start",
        choices=("fork", "seed", "blank"),
        default=None,
        help="how a child starts: fork the parent's conversation, seed it with the parent's"
        " context as text, or blank (default: fork where the agent can, else seed)",
    )
    p_new.add_argument("--description", default=None, help="the session, in your own words")
    p_new.add_argument(
        "--name",
        default=None,
        help="a short name to address the session (default for a child: <parent>-child-<n>)",
    )
    p_new.add_argument("--mode", default=None, help="permission mode (always stated explicitly)")
    p_new.add_argument("--model", default=None, help="model, re-stated on every resume")
    p_new.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="session config option (effort, fast, ...), re-stated on every resume",
    )

    p_prompt = sub.add_parser(
        "prompt",
        help="send a prompt and wait for the turn to end; during a turn, steer it"
        " (or queue, or interrupt, by agent) and return",
    )
    p_prompt.add_argument("session")
    p_prompt.add_argument("text")
    p_prompt.add_argument("--watch", action="store_true", help="stream updates while it answers")

    p_watch = sub.add_parser("watch", help="replay a session's journal, then stream its updates")
    p_watch.add_argument("session")
    p_watch.add_argument("--no-replay", action="store_true", help="only what comes from now")
    p_watch.add_argument(
        "--since",
        type=int,
        default=0,
        metavar="SEQ",
        help="replay only what comes after this seq (printed when a watch ends)",
    )
    p_watch.add_argument("--no-follow", action="store_true", help="print what is buffered and exit")

    p_proxy = sub.add_parser(
        "acp-proxy",
        help="be an ACP agent on stdio that is a view of a session hage drives,"
        " for any ACP client (Toad)",
    )
    p_proxy.add_argument(
        "session", nargs="?", help="the session to attach to; without it, the client picks one"
    )
    p_proxy.add_argument(
        "--view",
        default=None,
        help="a name for this view; its own prompts are not echoed back to it",
    )
    p_proxy.add_argument(
        "--full-history",
        action="store_true",
        help="replay the whole session, not only from its latest compaction",
    )

    p_resume = sub.add_parser(
        "resume", help="bring a session back in a new process, continuing the conversation"
    )
    p_resume.add_argument("session", nargs="?")
    p_resume.add_argument(
        "--interrupted",
        action="store_true",
        help="resume each session a daemon stop ended, instead of one",
    )
    p_resume.add_argument(
        "--replay",
        action="store_true",
        help="re-emit the conversation history (one frame per message, no limit)",
    )
    p_resume.add_argument(
        "--model", help="the model this resume starts with, one the agent lists (kept after)"
    )
    p_resume.add_argument(
        "--effort", help="the effort this resume starts with, one the model offers (kept after)"
    )

    p_stop = sub.add_parser("stop", help="stop a session")
    p_stop.add_argument("session")

    p_cancel = sub.add_parser("cancel", help="interrupt the current turn")
    p_cancel.add_argument("session")

    p_ls = sub.add_parser("ls", help="list sessions, grouped by task")
    p_ls.add_argument("--all", action="store_true", help="include sessions with no recent activity")
    p_ls.add_argument("--task", default=None, help="only this task")
    p_ls.add_argument("--unassigned", action="store_true", help="only sessions with no task")
    p_ls.add_argument("--archived", action="store_true", help="include archived sessions")
    p_ls.add_argument(
        "--temp", action="store_true", help="include sessions whose cwd is a temp folder"
    )
    p_ls.add_argument(
        "--interrupted",
        action="store_true",
        help="only the sessions a daemon stop ended, of any age",
    )
    p_ls.add_argument(
        "--json",
        action="store_true",
        help="the listed sessions as JSON, with the raw config and reported model",
    )

    p_discover = sub.add_parser("discover", help="sweep for agents this app did not start")
    p_discover.add_argument(
        "--since",
        default=None,
        metavar="AGE",
        help="how far back to adopt (e.g. 24h, 7d, all); default 7d",
    )

    p_read = sub.add_parser("read", help="read a session's transcript from disk")
    p_read.add_argument("session")
    p_read.add_argument("--rewind", action="store_true", help="read from the beginning")
    p_read.add_argument("--peek", action="store_true", help="do not advance the stored cursor")
    p_read.add_argument(
        "--budget",
        type=int,
        default=None,
        metavar="BYTES",
        help="transcript bytes to read; default 16384 for an agent session, else 2 MiB",
    )

    p_activity = sub.add_parser(
        "activity", help="a session's Activity history: one entry per turn, newest last"
    )
    p_activity.add_argument("session")
    p_activity.add_argument(
        "--limit",
        type=int,
        default=None,
        help="how many entries; default: the History entries setting",
    )
    p_activity.add_argument(
        "--before",
        type=int,
        default=None,
        metavar="OFFSET",
        help="entries older than this one (the offset hage prints)",
    )
    p_activity.add_argument(
        "--all",
        action="store_true",
        help="infer the text of every entry, after an estimate, then print all",
    )
    p_activity.add_argument("--yes", action="store_true", help="with --all: do not ask")

    p_subagents = sub.add_parser(
        "subagents", help="a session's subagents: one line each, with state and last step"
    )
    p_subagents.add_argument("session")
    p_subagents.add_argument("--json", action="store_true", help="the reply as JSON")

    p_jobs = sub.add_parser(
        "jobs", help="a session's background jobs: one line each, with state, how and age"
    )
    p_jobs.add_argument("session")
    p_skills = sub.add_parser(
        "skills", help="a session's skill uses, in time order: when, who started it, which skill"
    )
    p_skills.add_argument("session")
    p_skills.add_argument("--json", action="store_true", help="the reply as JSON")
    p_plan = sub.add_parser(
        "plan", help="a session's plan, as its agent keeps it: done of total, and each item"
    )
    p_plan.add_argument("session")
    p_plan.add_argument("--json", action="store_true", help="the reply as JSON")

    p_whoami = sub.add_parser(
        "whoami", help="the agent session that runs this command: id, name, task, access"
    )
    p_whoami.add_argument("--json", action="store_true", help="the reply as JSON")

    p_models = sub.add_parser(
        "models", help="an agent's model catalog: its models, the efforts of each, the default"
    )
    p_models.add_argument("agent")
    p_models.add_argument("--refresh", action="store_true", help="ask the agent for its list now")
    p_models.add_argument("--json", action="store_true", help="the reply as JSON")

    p_config = sub.add_parser(
        "config",
        help="a driven session's model and effort: print them, or change them from the next turn",
    )
    p_config.add_argument("session")
    p_config.add_argument("--model", help="the model from the next turn on")
    p_config.add_argument(
        "--set", action="append", metavar="KEY=VALUE", help="effort=VALUE (repeatable)"
    )
    p_config.add_argument(
        "--unset",
        action="append",
        choices=MODEL_KEYS,
        help="back to the agent's default (repeatable)",
    )

    p_forget = sub.add_parser("forget", help="retain a session outside the fleet until restored")
    p_forget.add_argument("session")

    sub.add_parser("forgotten", help="list sessions forgotten on purpose")

    p_unforget = sub.add_parser(
        "unforget", help="restore a forgotten session under its original id"
    )
    p_unforget.add_argument("session", help="the original id, reserved name, or agent's own id")

    p_inventory = sub.add_parser(
        "inventory", help="list an existing on-disk snapshot; --scan explicitly refreshes it"
    )
    p_inventory.add_argument("--scan", action="store_true", help="scan all dates without adopting")
    p_inventory.add_argument("--inventory", help="use this snapshot id")
    p_inventory.add_argument("--offset", type=int, default=0)
    p_inventory.add_argument("--limit", type=int, default=50)
    p_inventory.add_argument("--json", action="store_true", help="the reply as JSON")
    inventory_sub = p_inventory.add_subparsers(dest="inventory_command")
    p_adopt = inventory_sub.add_parser("adopt", help="adopt only this snapshot selection")
    p_adopt.add_argument("agent")
    p_adopt.add_argument("native_id")
    p_adopt.add_argument("--inventory", required=True)
    p_adopt.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_name = sub.add_parser(
        "name",
        help="give a session a short name to address it; a former name still reaches it."
        " With no name, print its name, or the advised one; --suggest asks a model",
    )
    p_name.add_argument("session", nargs="?", default=None, help=OWN_SESSION_HELP)
    p_name.add_argument("name", nargs="?", default=None)
    p_name.add_argument(
        "--self",
        dest="self_name",
        default=None,
        metavar="NAME",
        help="give the session that runs this command the name NAME",
    )
    p_name.add_argument("--clear", action="store_true", help="take the name away")
    p_name.add_argument(
        "--release",
        default=None,
        metavar="OLD",
        help="human only: free a reserved name, including one held by a forgotten session",
    )
    p_name.add_argument(
        "--suggest",
        action="store_true",
        help="print a name a model suggests from the session's short sources; saves nothing",
    )

    p_describe = sub.add_parser(
        "describe",
        help="set a session's description (its line in the views); with no text, print it",
    )
    p_describe.add_argument(
        "words",
        nargs="*",
        metavar="[SESSION] TEXT",
        help="TEXT sets the description of the session that runs this command;"
        " SESSION TEXT sets that session's",
    )
    p_describe.add_argument(
        "--session", default=None, help="the session to read, set or --clear, not your own"
    )
    p_describe.add_argument(
        "--clear",
        action="store_true",
        help="take the description away; --clear SESSION takes that session's",
    )

    p_archive = sub.add_parser(
        "archive", help="hide a session from the default view; it keeps updating"
    )
    p_archive.add_argument("session")

    p_unarchive = sub.add_parser("unarchive", help="bring an archived session back")
    p_unarchive.add_argument("session")

    p_assign = sub.add_parser("assign", help="put a session under a task, or take it out")
    p_assign.add_argument("session")
    p_assign.add_argument("task", nargs="?", default=None)
    p_assign.add_argument("--none", action="store_true", help="unassign it")

    p_task = sub.add_parser("task", help="the units of work everything is grouped by")
    task_sub = p_task.add_subparsers(dest="task_command", required=True)

    p_task_new = task_sub.add_parser("new", help="declare a task, in your own words")
    p_task_new.add_argument("description")
    p_task_new.add_argument("--name", default=None, help="override the derived handle")
    p_task_new.add_argument(
        "--root",
        action="append",
        default=[],
        metavar="PATH",
        help="a directory whose discovered sessions file themselves here",
    )
    p_task_new.add_argument(
        "--cwd", default=None, help="default directory for sessions started under it"
    )

    p_task_ls = task_sub.add_parser("ls", help="list tasks")
    p_task_ls.add_argument("--archived", action="store_true")
    p_task_ls.add_argument("--json", action="store_true", help="the reply as JSON")

    p_task_show = task_sub.add_parser("show", help="one task in full, with its history")
    p_task_show.add_argument("task")
    p_task_show.add_argument("--json", action="store_true", help="the reply as JSON")

    p_task_rename = task_sub.add_parser("rename", help="rename a task; the id does not move")
    p_task_rename.add_argument("task")
    p_task_rename.add_argument("name")

    p_task_set = task_sub.add_parser("set", help="edit a task without re-keying it")
    p_task_set.add_argument("task")
    p_task_set.add_argument("--description", default=None)
    p_task_set.add_argument("--add-root", action="append", default=[], metavar="PATH")
    p_task_set.add_argument("--rm-root", action="append", default=[], metavar="PATH")
    p_task_set.add_argument("--cwd", default=None)
    p_task_set.add_argument("--no-cwd", action="store_true")

    p_task_rm = task_sub.add_parser("rm", help="delete a task; its sessions become unassigned")
    p_task_rm.add_argument("task")

    p_task_archive = task_sub.add_parser("archive", help="hide a task; it stops collecting")
    p_task_archive.add_argument("task")
    p_task_unarchive = task_sub.add_parser("unarchive", help="bring an archived task back")
    p_task_unarchive.add_argument("task")

    p_hook = sub.add_parser("hook", help="the approval hook for sessions this app did not start")
    hook_sub = p_hook.add_subparsers(dest="hook_command", required=True)
    p_hook_install = hook_sub.add_parser(
        "install", help="install the hook (backs up settings.json first)"
    )
    p_hook_install.add_argument("--agent", default=None, help="default: the default agent")
    p_hook_uninstall = hook_sub.add_parser("uninstall", help="remove exactly this app's entry")
    p_hook_uninstall.add_argument("--agent", default=None, help="default: the default agent")
    p_hook_prune = hook_sub.add_parser(
        "prune", help="remove the entries whose shim file is gone (backs up the hook file first)"
    )
    p_hook_prune.add_argument("--agent", default=None, help="default: every agent")
    hook_sub.add_parser("status", help="say whether a foreign prompt would reach this app")

    p_pending = sub.add_parser("pending", help="list permission asks waiting on you")
    p_pending.add_argument("--session", default=None)
    p_pending.add_argument("--json", action="store_true", help="the reply as JSON")

    p_show = sub.add_parser("show", help="show one ask in full, verbatim")
    p_show.add_argument("ask")
    p_show.add_argument("--json", action="store_true", help="the reply as JSON")

    p_allow = sub.add_parser("allow", help="allow one ask, by its id")
    p_allow.add_argument("ask")
    p_allow.add_argument(
        "--always",
        action="store_true",
        help="pick the agent's standing-grant option, if it offered one",
    )

    p_deny = sub.add_parser("deny", help="deny one ask, by its id")
    p_deny.add_argument("ask")
    p_deny.add_argument("--always", action="store_true")
    p_deny.add_argument(
        "-m",
        "--feedback",
        default=None,
        help="text the agent reads with the deny, e.g. what to change (hook asks only)",
    )

    p_handback = sub.add_parser(
        "handback", help="let go of a subagent's ask, so the agent shows its own dialog"
    )
    p_handback.add_argument("ask")

    p_answer = sub.add_parser(
        "answer", help="answer a Question, by its id: hage answer <ask> 1=Blue 2='Red,Green'"
    )
    p_answer.add_argument("ask")
    p_answer.add_argument(
        "picks",
        nargs="+",
        metavar="N=ANSWER",
        help="question number = a choice, several choices joined by commas, or your own words",
    )

    p_ext = sub.add_parser(
        "ext", help="call a method of a hage extension; with no method, list them"
    )
    p_ext.add_argument("id", help="the extension's id")
    p_ext.add_argument("method", nargs="?")
    p_ext.add_argument("params", nargs="?", help="the params, as JSON")

    p_art = sub.add_parser(
        "artifacts",
        help="files and URLs the sessions made or named; keep or dismiss them",
        usage="hage artifacts [<session> | --task T | --all] [--kind K] [--status S]\n"
        "       hage artifacts keep|dismiss|delete <id>... | keep --session S\n"
        "       hage artifacts <session> --look-back [--extractor E]",
    )
    p_art.add_argument("words", nargs="*", metavar="session | keep|dismiss|delete <id>...")
    p_art.add_argument("--task", help="the artifacts of one task's sessions")
    p_art.add_argument("--all", action="store_true", help="every session's (the default)")
    p_art.add_argument("--kind", choices=("file", "url", "inline"))
    p_art.add_argument(
        "--status",
        choices=("found", "kept", "dismissed", "hidden", "all"),
        help="kept and found by default; dismissed and hidden ones are not shown",
    )
    p_art.add_argument(
        "--forgotten", action="store_true", help="also the kept artifacts of forgotten sessions"
    )
    p_art.add_argument(
        "--session",
        help="with keep: keep all found of this session;"
        " with delete: all of this forgotten session",
    )
    p_art.add_argument(
        "--look-back",
        action="store_true",
        help="read the session again from its start, and try its gaps again",
    )
    p_art.add_argument("--extractor", help="with --look-back: only this extractor (<ext>.<key>)")

    p_exts = sub.add_parser(
        "extensions", help="list hage extensions; reload them, or switch one on or off"
    )
    p_exts.add_argument("action", nargs="?", choices=("reload", "on", "off", "contract"))
    p_exts.add_argument("id", nargs="?", help="for on, off and contract")
    p_exts.add_argument("--json", action="store_true", help="the list as JSON")

    return parser


def core_commands(parser: argparse.ArgumentParser | None = None) -> set[str]:
    """The core's own `hage <command>` names."""
    return set(
        next(
            a for a in (parser or _parser())._actions if isinstance(a, argparse._SubParsersAction)
        ).choices
    )


def asks_help(argv: list[str]) -> bool:
    """`help`, `-h` or `--help` as the first word, or `-h` or `--help` before a `--`."""
    words = argv[: argv.index("--")] if "--" in argv else argv
    return words[:1] in (["help"], ["-h"], ["--help"]) or "-h" in words or "--help" in words


def _command_at(argv: list[str], core: set[str]) -> int | None:
    """Where `hage <name>` is an extension's command: the first word after `--home`, when
    it is not a core command."""
    i = 0
    while i < len(argv):
        if argv[i] == "--home":
            i += 2
        elif argv[i].startswith("--home="):
            i += 1
        else:
            break
    if i < len(argv) and not argv[i].startswith("-") and argv[i] not in core:
        return i
    return None


# An agent's shell can leave stdin open with nothing in it: wait this long for the first
# byte or the end, else read it as empty. A slow writer is not waited for.
STDIN_WAIT = 2.0
# After the first byte, a pause this long with no end is an error, not a partial text.
STDIN_IDLE = 10.0
# The pause between two calls of a streaming command (`CommandResult.cursor`).
STREAM_EVERY = 0.5
STDIN_LIMIT = 4 * 1024 * 1024


class StdinProblem(Exception):
    pass


def _read_stdin() -> str:
    """For a command that asks: `""` for a terminal, no stdin, or an open stdin that gives
    nothing in `STDIN_WAIT`."""
    stream = sys.stdin
    try:
        if stream is None or stream.isatty():
            return ""
        fd = stream.fileno()
    except OSError, ValueError:
        return ""
    chunks: list[bytes] = []
    size, wait = 0, STDIN_WAIT
    while True:
        if not select.select([fd], [], [], wait)[0]:
            if not chunks:
                return ""
            raise StdinProblem(
                f"stdin stayed open after its text for {STDIN_IDLE:g} s:"
                " close it, or give the text as words"
            )
        data = os.read(fd, 65536)
        if not data:
            return b"".join(chunks).decode("utf-8", errors="replace")
        chunks.append(data)
        size += len(data)
        if size > STDIN_LIMIT:
            raise StdinProblem(f"stdin is over {STDIN_LIMIT // (1024 * 1024)} MiB")
        wait = STDIN_IDLE


WHOAMI_UNKNOWN = (
    "hage cannot tell which session runs this command. It finds an agent session by the"
    " agent's session variable or by an agent process above the command. If you run in an"
    " agent that hage did not start, run `hage discover` so hage adopts your session, then"
    " run `hage whoami` again."
)


def _output(result: Any, as_json: bool, show: Callable[[Any], None]) -> None:
    if as_json:
        print(json.dumps(result, indent=2))
    else:
        show(result)


def _print_whoami(result: dict[str, Any], as_json: bool) -> int:
    if not result["known"]:
        print(json.dumps({"known": False, "fix": WHOAMI_UNKNOWN}) if as_json else WHOAMI_UNKNOWN)
        return 1
    if as_json:
        print(json.dumps(result, indent=2))
        return 0
    print(f"session  {result['sessionId']}")
    print(f"name     {result['name'] or '(no name)'}")
    print(f"task     {result['task'] or '(no task)'}")
    print(f"access   {', '.join(result['access']) or '(none)'}")
    return 0


async def _caller_facts(client: Client) -> dict[str, Any]:
    """What the daemon needs to find the agent session that runs this command, if any: the
    pid, and each agent's session variable that is set (the daemon names them)."""
    names = [SESSION_ID_ENV, *(await client.call("agent.sessionEnv"))["names"]]
    return {"pid": os.getpid(), "env": {k: os.environ[k] for k in names if k in os.environ}}


UPDATING_LINE = "hage is updating. New prompts are held and sent after the update."

# The update notice of the daemon the command talked to; main() prints it after the output.
_UPDATE_NOTICE: list[tuple[Paths, dict[str, str]]] = []


class _CommandClient:
    """The client of one command. It reaches the daemon, and starts it when none runs, at the
    first call: a command that refuses its arguments before it asks anything starts none."""

    def __init__(self, paths: Paths) -> None:
        self._paths = paths
        self._client: Client | None = None

    async def connect(self) -> Client:
        if self._client is None:
            self._client = await _cli_client(self._paths)
        return self._client

    async def call(
        self, method: str, params: dict[str, Any] | None = None, on_notification: Any = None
    ) -> Any:
        return await (await self.connect()).call(method, params, on_notification)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()


async def _cli_client(paths: Paths) -> Client:
    """A connected client for one command, with the caller's facts. One stderr line when the
    running daemon is not the installed hage."""
    client = await connect_or_start(paths)
    client.facts = await _caller_facts(client)
    try:
        ping = await client.call("daemon.ping")
    except RemoteError:
        return client
    if found := version_mismatch(ping.get("version"), ping.get("codeLoadedAt")):
        print(found["text"], file=sys.stderr)
    if ping.get("draining"):
        print(UPDATING_LINE, file=sys.stderr)
    if notice := ping.get("updateNotice"):
        _UPDATE_NOTICE[:] = [(paths, notice)]
    return client


async def _session_or_own(client: Client, session: str | None) -> str:
    """`session`, else the session that runs this command (`session.caller`)."""
    if session is not None:
        return session
    try:
        own = await client.call("session.caller", await _caller_facts(client))
    except RemoteError as exc:
        raise SystemExit(f"hage: {exc}") from None
    if not own["sessionId"]:
        raise SystemExit(f"hage: {own['why']}: name the session")
    return own["sessionId"]


async def _extension_command(paths: Paths, name: str, argv: list[str]) -> int | None:
    """Run it; `None` when no loaded extension has it, so argparse says the usual error.
    A help call is answered from the extension folders, with or without a daemon, and starts
    none; so is a name that no folder gives, when no daemon runs (#1274). stdin is read only
    when the command asks for it, and then it runs again. A command that streams (its result has
    a `cursor`) is called again with it until a result has none."""
    # Not imported at the top: it imports this module.
    from . import extension_host

    commands: dict[str, Any] | None = None
    if not argv or asks_help(argv) or asks_help(argv[1:]):
        commands = await asyncio.to_thread(extension_host.offline_commands, paths)
        manifest = commands.get(name)
        if manifest is None and asks_help(argv):
            return None
        help_text = (
            await asyncio.to_thread(extension_host.command_help, manifest, name, argv)
            if manifest
            else None
        )
        if help_text is not None:
            _command_text(help_text, 0, newline=True)
            return 0
    if await ping(paths) is None:
        if commands is None:
            commands = await asyncio.to_thread(extension_host.offline_commands, paths)
        if name not in commands:
            return None
    client = await _cli_client(paths)
    params: dict[str, Any] = {"name": name, "argv": argv}
    try:
        result = await client.call("extensions.command", params)
        if (result or {}).get("stdin"):
            try:
                params["stdin"] = await asyncio.to_thread(_read_stdin)
            except StdinProblem as exc:
                sys.stderr.write(f"hage {name}: {exc}\n")
                return 2
            result = await client.call("extensions.command", params)
        while (result or {}).get("cursor") is not None and (result or {}).get("exit", 0) == 0:
            _command_text(result.get("text") or "", 0, newline=False)
            params["cursor"] = result["cursor"]
            await asyncio.sleep(STREAM_EVERY)
            result = await client.call("extensions.command", params)
    except RemoteError as exc:
        if exc.code == METHOD_NOT_FOUND and str(exc) == f"no command {name!r}":
            return None
        raise
    finally:
        await client.close()
    text, code = (result or {}).get("text") or "", (result or {}).get("exit", 0)
    _command_text(text, code, newline=True)
    return code


def _command_text(text: str, code: int, *, newline: bool) -> None:
    if not text:
        return
    stream = sys.stdout if code == 0 else sys.stderr
    stream.write(text + ("\n" if newline and not text.endswith("\n") else ""))
    stream.flush()


async def _launch_agent(paths: Paths, action: str, *, force: bool = False) -> int:
    """`hage daemon install|uninstall` (#764): the LaunchAgent that keeps the daemon up."""
    if not launch_agent.supported():
        print(
            f"hage daemon {action}: a LaunchAgent is macOS only. On Linux, keep `hage daemon`"
            " up with a systemd user unit.",
            file=sys.stderr,
        )
        return 1
    if action == "uninstall":
        return await _uninstall_launch_agent(paths)
    job = launch_agent.install_job(paths)
    if refused := launch_agent.install_refusal(paths, job, force=force):
        print(f"hage daemon install: {refused}", file=sys.stderr)
        return 1
    control.clear_stopped(paths)
    client = await connect_or_start(paths)
    client.facts = await _caller_facts(client)
    try:
        return await _install_launch_agent(paths, client, force=force)
    finally:
        await client.close()


async def _install_launch_agent(paths: Paths, client: Client, *, force: bool = False) -> int:
    supervisor = (await client.call("update.status")).get("supervisor")
    pid = (await client.call("daemon.ping"))["pid"]
    written = await client.call(
        "launchd.install",
        {
            "path": os.environ.get("PATH", ""),
            "python": sys.executable,
            "agentEnv": launch_agent.agent_env(os.environ),
            "force": force,
        },
    )
    await client.close()
    if written["backup"]:
        print(
            f"hage daemon install: replaced {written['plist']} (it differed in"
            f" {', '.join(written['changed'])}); the old file is at {written['backup']}."
        )
    if supervisor is None and not await asyncio.to_thread(discovery.stop_process, pid, "daemon"):
        print(
            f"hage daemon install: the daemon (pid {pid}) did not stop; the plist is at"
            f" {written['plist']}, not loaded",
            file=sys.stderr,
        )
        return 1
    unloaded, text = await asyncio.to_thread(launch_agent.unload)
    if not unloaded:
        print(f"hage daemon install: launchctl did not unload the job ({text})", file=sys.stderr)
        return 1
    loaded, text = await asyncio.to_thread(launch_agent.load)
    if not loaded:
        print(
            f"hage daemon install: launchctl did not load {written['plist']} ({text})",
            file=sys.stderr,
        )
        return 1
    if not await poll_until(lambda: ping(paths), launch_agent.START_WAIT):
        print(
            f"hage daemon install: launchd did not bring the daemon up; see {paths.log}"
            f" and {paths.daemon_stderr}",
            file=sys.stderr,
        )
        return 1
    print(f"hage daemon install: launchd runs the daemon now ({written['plist']}).")
    return 0


async def _uninstall_launch_agent(paths: Paths) -> int:
    """Unload the job, then remove its plist. A daemon that is up first checks the caller (an agent
    may not uninstall). None is started: with no daemon, no agent session it drives can run this."""
    if not launch_agent.serves(paths.home):
        print(f"hage daemon uninstall: {launch_agent.DEFAULT_HOME_ONLY}", file=sys.stderr)
        return 1
    if await ping(paths) is not None:
        client = await connect_or_start(paths)
        client.facts = await _caller_facts(client)
        try:
            await client.call("launchd.uninstall")
        finally:
            await client.close()
    path = launch_agent.plist_path()
    unloaded, text = await asyncio.to_thread(launch_agent.unload)
    if not unloaded:
        print(f"hage daemon uninstall: launchctl did not unload the job ({text})", file=sys.stderr)
        return 1
    if await asyncio.to_thread(launch_agent.remove_plist):
        print(f"removed {path}")
    else:
        print("no LaunchAgent was installed")
    print("launchd no longer starts or keeps up the daemon.")
    return 0


async def _uninstall(paths: Paths, args: Any) -> int:
    """A daemon that is up first checks the caller (an agent may not uninstall). None is started
    for a refusal that needs no daemon (#1281)."""
    ask = (lambda q: input(q).strip().lower() in ("y", "yes")) if sys.stdin.isatty() else None
    client: Client | None = None
    try:
        if await ping(paths) is not None:
            client = await connect_or_start(paths, ignore_stop=True)
            client.facts = await _caller_facts(client)
            await client.call("uninstall.agents", {"dryRun": True})
        if not uninstall.confirmed(
            paths, dry_run=args.dry_run, purge=args.purge, yes=args.yes, ask=ask
        ):
            return 1
        if client is None:
            client = await connect_or_start(paths, ignore_stop=True)
            client.facts = await _caller_facts(client)
        return await uninstall.run(paths, client.call, dry_run=args.dry_run, purge=args.purge)
    except RemoteError as exc:
        print(f"hage: {exc}", file=sys.stderr)
        return 1
    finally:
        if client is not None:
            await client.close()


async def _main(argv: list[str]) -> int:
    parser = _parser()
    at = _command_at(argv, core_commands(parser))
    if at is not None:
        home = argparse.ArgumentParser(add_help=False)
        home.add_argument("--home", default=None)
        code = await _extension_command(
            Paths.resolve(home.parse_args(argv[:at]).home), argv[at], argv[at + 1 :]
        )
        if code is not None:
            return code
    args = parser.parse_args(argv)
    paths = Paths.resolve(args.home)

    if args.command in ("daemon", "web"):
        _leave_pane()
    if args.command == "daemon" and args.action in control.ACTIONS:
        return await control.daemon(
            paths,
            args.action,
            caller_facts=_caller_facts,
            as_json=args.json,
            now=args.now,
            yes=args.yes,
            no_resume=args.no_resume,
        )
    if args.command == "daemon" and args.action:
        return await _launch_agent(paths, args.action, force=args.force)
    if args.command == "web" and args.action in control.ACTIONS:
        return await control.web(
            paths,
            args.action,
            port=args.port,
            caller_facts=_caller_facts,
            as_json=args.json,
            detached=args.detached,
        )
    if args.command == "web" and args.action:
        return await web_agent.run(
            paths,
            args.action,
            port=web_agent.DEFAULT_PORT if args.port is None else args.port,
            force=args.force,
            caller_facts=_caller_facts,
        )
    if args.command == "daemon":
        if dependencies.start_refused("hage daemon"):
            return 1
        from . import daemon as daemon_module
        from . import daemon_log
        from .store import StoreTooNew

        try:
            await daemon_module.run(paths, on_locked=lambda: daemon_log.setup(paths))
        except StoreTooNew as exc:
            print(exc, file=sys.stderr)
            return 1
        return 0
    if args.command == "web":
        port = web_agent.DEFAULT_PORT if args.port is None else args.port
        if refused := web_agent.port_refusal(port):
            print(f"hage web: {refused}", file=sys.stderr)
            return 1
        return await _web(paths, port, args.open)
    if args.command == "doctor":
        return await doctor(paths, problems=args.problems)
    if args.command == "setup":
        from . import setup as hage_setup

        return await hage_setup.run(paths, _caller_facts, service=not args.no_service, yes=args.yes)
    if args.command == "update-companions":
        return hage_update.print_companions(paths)
    if args.command == "update" and args.json and not args.check:
        parser.error("--json needs --check")
    if args.command == "update" and args.check:
        return await hage_update.check(paths, args)
    if args.command == "uninstall":
        return await _uninstall(paths, args)
    if args.command == "acp-proxy":
        await (await connect_or_start(paths)).close()
        from . import acp_proxy

        await acp_proxy.serve(
            paths, args.session, args.view or f"acp-{os.getpid()}", full_history=args.full_history
        )
        return 0

    if args.command == "resume":
        if bool(args.session) == args.interrupted:
            raise SystemExit("hage resume: name a session, or give --interrupted")
        if args.interrupted and (args.model or args.effort):
            raise SystemExit(
                "hage resume: --model and --effort name one session, not --interrupted"
            )

    if args.command == "update" and await hage_update.stranded(paths):
        return await hage_update.run_without_daemon(paths, args)
    client = _CommandClient(paths)
    try:
        if args.command == "new":
            # Precedence the CLI can settle: an explicit --cwd, else the shell's
            # directory — unless a task was named, in which case the task's own default
            # is the daemon's to apply and the shell's directory must not pre-empt it.
            if args.cwd:
                cwd = str(Path(args.cwd).expanduser().resolve())
            elif args.task or args.parent:
                cwd = None
            else:
                cwd = str(Path.cwd())
            config = _config_from(args)
            result = await client.call(
                "session.new",
                {
                    "agent": args.agent,
                    "cwd": cwd,
                    "mode": args.mode,
                    "config": config,
                    "task": args.task,
                    "parent": args.parent,
                    "start": args.start,
                    "description": args.description,
                    "name": args.name,
                    "from": "cli",
                },
            )
            print(result["sessionId"])
            if result.get("name"):
                print(f"  name={result['name']}", file=sys.stderr)
            if result.get("parentId"):
                print(f"  parent={result['parentId']} ({result.get('start')})", file=sys.stderr)
            if result.get("task"):
                print(f"  task={result['task']}", file=sys.stderr)
            print(
                f"  agent={result['agent']} mode={result['mode']}"
                f"{_render_config(result.get('config'))}"
                f" agentSessionId={result['agentSessionId']}",
                file=sys.stderr,
            )
            _warn_gate(result.get("gate"))
        elif args.command == "prompt":
            handler = (lambda m, p: _render_update(p)) if args.watch else None
            if args.watch:
                await client.connect()
                asyncio.ensure_future(_background_watch(paths, args.session))
            result = await client.call(
                "session.prompt",
                {"sessionId": args.session, "text": args.text, "from": "cli"},
                on_notification=handler,
            )
            if result.get("resumed"):
                print(
                    "\n  (resumed: a new agent process is continuing this conversation)",
                    file=sys.stderr,
                )
            if "stopReason" in result:
                print(f"\nstopReason={result['stopReason']}", file=sys.stderr)
            else:
                print(f"{result['sessionId']} {DURING_TURN[result['sent']]}", file=sys.stderr)
        elif args.command == "update":
            code = await hage_update.run(client, paths, args)
            if code == 0:
                _UPDATE_NOTICE.clear()
            return code
        elif args.command == "watch":
            if not args.no_follow:
                print(f'(read-only: to send, hage prompt {args.session} "…")', file=sys.stderr)
            result = await client.call(
                "session.watch",
                {
                    "sessionId": args.session,
                    "since": args.since,
                    "replay": not args.no_replay,
                    "follow": not args.no_follow,
                },
                on_notification=lambda m, p: _render_update(p),
            )
            print(
                f"\nseq={result['seq']}" + ("  (the session ended)" if result["ended"] else ""),
                file=sys.stderr,
            )
        elif args.command == "resume":
            if args.interrupted:
                await _resume_interrupted(client, args.replay)
            else:
                choice = {"model": args.model, "effort": args.effort}
                params = {"sessionId": args.session, "replay": args.replay}
                resumed = await client.call(
                    "session.resume", {**params, **{k: v for k, v in choice.items() if v}}
                )
                if resumed.get("warning"):
                    print(f"warning: {resumed['warning']}", file=sys.stderr)
                _print_resumed(resumed)
        elif args.command == "stop":
            result = await client.call("session.stop", {"sessionId": args.session})
            print(f"{result['sessionId']} {result['liveness']}")
        elif args.command == "cancel":
            result = await client.call("session.cancel", {"sessionId": args.session})
            print(f"{result['sessionId']} cancelled")
            for text in result.get("notSent") or []:
                print(f"  not sent: {text}", file=sys.stderr)
        elif args.command == "discover":
            result = await client.call("session.discover", {"since": _age(args.since)})
            print(f"{len(result['adopted'])} newly adopted, {result['live']} live")
            for agent, count in sorted(result["unattributed"].items()):
                print(
                    f"  {count} live {agent} process(es) could not be matched to a session",
                    file=sys.stderr,
                )
        elif args.command == "read":
            result = await client.call(
                "session.read",
                {
                    "sessionId": args.session,
                    "rewind": args.rewind,
                    "peek": args.peek,
                    "budget": args.budget,
                },
            )
            if result["reset"]:
                print(
                    "[the transcript changed under the cursor — compacted or rotated;"
                    " re-read from the start]",
                    file=sys.stderr,
                )
            if result.get("fidelity"):
                print(f"[{REDUCED_FIDELITY}: {REDUCED_NOTE}]", file=sys.stderr)
            for update in result["updates"]:
                _render_update({"update": update})
            if result["truncated"]:
                print(
                    f"\n[more remains: run `hage read {args.session}` again for the next part,"
                    f" or `hage read {args.session} --rewind` to start over]"
                )
            print("\n" + _staleness(result), file=sys.stderr)
        elif args.command == "activity" and args.all:
            if args.limit is not None or args.before is not None:
                print(
                    "hage: --all prints every entry; it does not go with --limit or --before",
                    file=sys.stderr,
                )
                return 2
            return await _activity_all(client, args.session, ask=not args.yes)
        elif args.command == "activity":
            params: dict[str, Any] = {"sessionId": args.session}
            if args.limit is not None:
                params["limit"] = args.limit
            if args.before is not None:
                params["before"] = args.before
            result = await client.call("session.activity", params)
            _print_activity(result, await _activity_now(client, result))
        elif args.command == "subagents":
            result = await client.call("session.subagents", {"sessionId": args.session})
            _output(result, args.json, _print_subagents)
        elif args.command == "jobs":
            _print_jobs(await client.call("session.backgroundJobs", {"sessionId": args.session}))
        elif args.command == "skills":
            result = await client.call("session.skills", {"sessionId": args.session})
            _output(result, args.json, _print_skills)
        elif args.command == "models":
            result = await _models(client, args.agent, args.refresh)
            _output(result, args.json, _print_models)
        elif args.command == "config":
            change = _config_change(args)
            if change:
                result = await client.call(
                    "session.setConfig", {"sessionId": args.session, "config": change}
                )
            else:
                result = await client.call("session.config", {"sessionId": args.session})
            _print_config(result)
        elif args.command == "plan":
            result = await client.call("session.plan", {"sessionId": args.session})
            _output(result, args.json, lambda r: _print_plan(r["plan"]))
        elif args.command == "whoami":
            return _print_whoami(await client.call("session.whoami"), args.json)
        elif args.command == "forget":
            result = await client.call("session.forget", {"sessionId": args.session})
            print(f"{result['sessionId']} forgotten (the agent's own files are untouched)")
            if result["entombed"]:
                print(
                    "  it stays forgotten through later sweeps; hage unforget lifts that",
                    file=sys.stderr,
                )
        elif args.command == "ext":
            await _ext(client, args)
        elif args.command == "extensions":
            await _extensions(client, args)
        elif args.command == "artifacts":
            return await _artifacts(client, args)
        elif args.command == "forgotten":
            stones = (await client.call("session.forgotten"))["tombstones"]
            if not stones:
                print("nothing forgotten")
            for t in stones:
                print(
                    f"{t['sessionId']}  {t['agent']:<8} {_ago(t['forgottenAt'])}  "
                    f"{t.get('name') or '(no name)'}  {t['cwd'] or '(no folder)'}"
                )
        elif args.command == "unforget":
            result = await client.call("session.unforget", {"sessionId": args.session})
            print(
                f"{result['sessionId']} restored  {result.get('name') or '(no name)'}  "
                f"{result.get('cwd') or '(no folder)'}"
            )
            for warning in result.get("warnings", []):
                print(f"warning: {warning}", file=sys.stderr)
            if result.get("missingMetadata"):
                print(f"missing metadata: {result['missingMetadata']}", file=sys.stderr)
            for kind, reference in result.get("missingReferences", {}).items():
                if reference is not None:
                    label = (
                        reference.get("name")
                        or reference.get("sessionId")
                        or reference.get("taskId")
                    )
                    print(f"missing {kind}: {label}", file=sys.stderr)
            if not result.get("resumable", False):
                print(
                    "Resume unavailable: "
                    + (result.get("notResumableReason") or "conversation unavailable"),
                    file=sys.stderr,
                )
        elif args.command == "inventory":
            await _inventory(client, args)
        elif args.command == "name":
            await _name_session(client, args)
        elif args.command == "describe":
            await _describe_session(client, args)
        elif args.command in ("archive", "unarchive"):
            result = await client.call(
                "session.archive",
                {"sessionId": args.session, "undo": args.command == "unarchive"},
            )
            print(f"{result['sessionId']} {'archived' if result['archived'] else 'unarchived'}")
        elif args.command == "assign":
            if not args.task and not args.none:
                raise SystemExit("hage: name a task, or pass --none to unassign")
            result = await client.call(
                "session.assign",
                {"sessionId": args.session, "task": None if args.none else args.task},
            )
            print(
                f"{result['sessionId']} -> {result['task']}"
                if result["task"]
                else f"{result['sessionId']} unassigned"
            )
        elif args.command == "task":
            await _task_command(client, args)
        elif args.command == "ls":
            result = await client.call(
                "session.list", {"tempCwd": "show" if args.temp or args.interrupted else "hide"}
            )
            rows = result["sessions"]
            if args.interrupted:
                rows = [r for r in rows if r.get("interrupted")]
            elif not args.all:
                rows = [
                    r
                    for r in rows
                    if r["live"]
                    or r["origin"] != "foreign"
                    or (r.get("lastActivityAt") or 0) > time.time() - LS_WINDOW
                ]
            if not (args.all or args.archived or args.interrupted):
                rows = [r for r in rows if not r["archived"]]
            if args.task:
                rows = [r for r in rows if r["task"] == args.task]
            if args.unassigned:
                rows = [r for r in rows if not r["task"]]
            if args.json:
                print(json.dumps({"sessions": sorted(rows, key=_group_key)}, indent=2))
                return 0
            if not rows:
                print(
                    "no session was ended by a daemon stop" if args.interrupted else "no sessions"
                )
            hidden = 0 if args.interrupted else len(result["sessions"]) - len(rows)
            rows.sort(key=_group_key)
            name_width = max([4] + [len(r.get("name") or "") for r in rows]) + 2
            models = {r["sessionId"]: shown(r).text for r in rows}
            model_width = max([5, *map(len, models.values())]) + 2
            group = object()
            for r in rows:
                if _group_key(r) != group:
                    group = _group_key(r)
                    heading = r["task"] or "Unassigned"
                    print(f"\n{heading}")
                    print(
                        f"{'SESSION':<16}{'NAME':<{name_width}}{'NATIVE':<38}{'AGENT':<9}"
                        f"{'MODEL':<{model_width}}{'STATE':<25}{'MODE':<11}"
                        f"{'GATE':<16}{'ACTIVE':>8}  CWD"
                    )
                state = "live" if r["live"] else r["liveness"]
                if r["live"] and r.get("noTerminal"):
                    state = "live, no terminal"
                if not r["live"] and r["resumable"]:
                    state += "/resumable"
                if session_window.silent(r["liveness"], r.get("lastActivityAt"), time.time()):
                    state += " silent"
                if r.get("attention") == "blocked-on-you":
                    state += " !blocked-on-you"
                if r.get("fidelity"):
                    state += f" {REDUCED_FIDELITY}"
                gate = (r.get("gate") or {}).get("coverage", "unknown")
                origin = (
                    " (Herdr pane)"
                    if r.get("runsIn") == "pane"
                    else ""
                    if r["origin"] == "created"
                    else " (foreign)"
                )
                if r["taskAssignedBy"] in (RULE, EXTENSION, AGENT):
                    origin += f" [by {r['taskAssignedBy']}]"
                if r.get("nameFixed"):
                    origin += " [fixed name]"
                if r["archived"]:
                    origin += " [archived]"
                print(
                    f"{r['sessionId']}  {r.get('name') or '-':<{name_width}}"
                    f"{r.get('agentSessionId') or '-':<37} {r['agent']:<8}"
                    f" {models[r['sessionId']]:<{model_width - 1}}"
                    f" {state:<24}"
                    f" {r['mode'] or '-':<10} gate={gate:<10}"
                    f" {_ago(r.get('lastActivityAt'))}  {r['cwd']}{origin}"
                )
                note = (r.get("gate") or {}).get("note")
                if note:
                    print(f"{'':<16}{note}")
                # Boilerplate on every adopted row would drown the ones that say
                # something specific, and `unknown (foreign)` already carries it.
                if not r["live"] and r["livenessReason"] and r["origin"] == "created":
                    print(f"{'':<16}{r['livenessReason']}")
                if (r.get("interrupted") or {}).get("turnCut"):
                    print(f"{'':<16}the daemon stop cut a turn: check it before you go on")
                if r.get("standingGrant"):
                    print(f"{'':<16}a standing grant was given in this session")
            swept = result.get("sweptAt")
            if swept and time.time() - swept > 90:
                print(
                    f"(fleet last swept {_ago(swept).strip()} ago; hage discover refreshes)",
                    file=sys.stderr,
                )
            if hidden:
                print(
                    f"({hidden} older adopted session(s) hidden; --all shows them)", file=sys.stderr
                )
            interrupted = sum(1 for r in result["sessions"] if r.get("interrupted"))
            if interrupted and not args.interrupted:
                print(
                    f"({interrupted} session(s) a daemon stop ended; hage ls --interrupted"
                    f" lists them, hage resume --interrupted resumes them)",
                    file=sys.stderr,
                )
            if result.get("hiddenTempCwd") and not args.interrupted:
                print(
                    f"({result['hiddenTempCwd']} session(s) in temp folders hidden;"
                    f" --temp shows them)",
                    file=sys.stderr,
                )
            for agent, count in sorted((result.get("unattributed") or {}).items()):
                print(
                    f"({count} live {agent} process(es) not matched to any session)",
                    file=sys.stderr,
                )
            _warn_hooks(result.get("hooks") or {}, rows)
        elif args.command == "hook":
            await _hook(client, args)
        elif args.command == "pending":
            result = await client.call(
                "ask.pending", {"sessionId": args.session} if args.session else {}
            )
            if args.json:
                print(json.dumps(result, indent=2))
                return 0
            asks = result["asks"]
            if not asks:
                print("nothing waiting on you")
            for a in asks:
                print(
                    _one_line(
                        f"{a['askId']}  {a['sessionId']}  {a['kind'] or '-':<8} ", _ask_label(a)
                    )
                )
                kinds = [k for k in a["kinds"] if k]
                if a.get("subagent"):
                    print(f"{'':<16}{_subagent_line(a['subagent'])}")
                if a.get("handedBackAt"):
                    print(f"{'':<16}{HANDED_BACK}")
                    continue
                print(
                    f"{'':<16}offers: {', '.join(kinds)}"
                    if kinds
                    else f"{'':<16}answer it in the agent's own terminal"
                )
                if a.get("askRule"):
                    print(f"{'':<16}{_rule_line(a['askRule'])}")
                if a.get("agentPolicy"):
                    print(f"{'':<16}{_policy_line(a['agentPolicy'])}")
                if a.get("canHandBack") and a.get("agentPolicy"):
                    print(f"{'':<16}or let the agent's policy decide: hage handback {a['askId']}")
                elif a.get("canHandBack"):
                    print(
                        f"{'':<16}or answer it at the agent's own dialog:"
                        f" hage handback {a['askId']}"
                    )
                if a.get("deadlineAt"):
                    left = max(0, math.ceil(a["deadlineAt"] - time.time()))
                    print(f"{'':<16}no answer in {left} s: the agent's own policy decides")
            _report_missed(result.get("recentlyResolved") or [])
        elif args.command == "show":
            result = await client.call("ask.show", {"askId": args.ask})
            _output(result, args.json, _print_ask)
        elif args.command == "handback":
            result = await client.call("ask.handBack", {"askId": args.ask})
            print(f"{result['askId']} handed back: answer it at the agent's own dialog")
        elif args.command in ("allow", "deny"):
            kind = _kind_for(args.command, args.always)
            if args.command == "allow":
                ask = await client.call("ask.show", {"askId": args.ask})
                if _questions(ask) is not None:
                    print(
                        f"hage: {ask['askId']} is a Question; answer it with"
                        f" hage answer {ask['askId']} 1=<choice> ...",
                        file=sys.stderr,
                    )
                    return 2
            params = {"askId": args.ask, "kind": kind, "answeredBy": "cli"}
            if getattr(args, "feedback", None) is not None:
                params["feedback"] = args.feedback
            result = await client.call("ask.answer", params)
            print(f"{result['askId']} {result['kind']} ({result['optionId']})")
        elif args.command == "answer":
            ask = await client.call("ask.show", {"askId": args.ask})
            questions = _questions(ask)
            if questions is None:
                print(
                    f"hage: {ask['askId']} is not a Question; use hage allow or hage deny",
                    file=sys.stderr,
                )
                return 2
            answers, problem = _answers_for(questions, args.picks)
            if problem:
                print(f"hage: {problem}; nothing was sent", file=sys.stderr)
                return 2
            result = await client.call(
                "ask.answer",
                {
                    "askId": ask["askId"],
                    "kind": "answer",
                    "answers": answers,
                    "answeredBy": "cli",
                },
            )
            print(f"{result['askId']} {result['kind']} ({result['optionId']})")
    finally:
        await client.close()
    return 0


_POLL = 1.0


def _estimate_text(est: dict[str, Any]) -> str:
    noun = "call" if est["calls"] == 1 else "calls"
    cost = est["costUsd"]
    if cost is None:
        money = "cost unknown"
    elif cost >= 0.01:
        money = f"≈ ${cost:.2f} API-equivalent"
    else:
        money = "< $0.01 API-equivalent"
    secs = est["seconds"]
    took = (
        f"≈ {secs} s"
        if secs < 60
        else f"≈ {round(secs / 60)} min"
        if secs < 3600
        else f"≈ {secs // 3600} h {round(secs % 3600 / 60)} min"
    )
    return f"≈ {est['calls']} {noun}, {money}, {took}" + (" (rough)" if est["rough"] else "")


async def _activity_all(client: Client, session: str, *, ask: bool) -> int:
    """The Whole-session read: estimate, consent, progress until done, then every entry.
    Ctrl-C stops a read; the calls already running finish."""
    got = await client.call("session.activity", {"sessionId": session, "limit": 1})
    session = got["sessionId"]
    whole = got["wholeSession"]
    if whole["read"] and whole["read"]["running"] and not whole["read"]["stopped"]:
        print("a read of this session is running; joining the read", file=sys.stderr)
    elif whole["estimate"]["calls"]:
        print(f"Read whole session: {_estimate_text(whole['estimate'])}", file=sys.stderr)
        if ask:
            try:
                yes = input("Read it? [y/N] ").strip().lower() in ("y", "yes")
            except EOFError:
                yes = False
            if not yes:
                print("nothing was read", file=sys.stderr)
                return 1
        await client.call("session.activity.read", {"sessionId": session})
    else:
        print("every entry has its text already", file=sys.stderr)
        await _print_all(client, session)
        return 0
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGINT, stop.set)
    try:
        read = await _wait_for_read(client, session, stop)
    finally:
        loop.remove_signal_handler(signal.SIGINT)
    if stop.is_set():
        read = (await client.call("session.activity.stop", {"sessionId": session}))["read"]
        print(
            f"\nstopped: {read['done']} of {read['total']} read; the calls running finish",
            file=sys.stderr,
        )
        return 130
    if read:
        failed = f", {read['failed']} failed" if read["failed"] else ""
        print(f"Read {read['done']} of {read['total']}{failed}", file=sys.stderr)
    await _print_all(client, session)
    return 0


async def _print_all(client: Client, session: str) -> None:
    first = await client.call("session.activity", {"sessionId": session, "limit": 1})
    result = await client.call(
        "session.activity", {"sessionId": session, "limit": 1 + first["olderUnread"]}
    )
    _print_activity(result, await _activity_now(client, result))


async def _wait_for_read(
    client: Client, session: str, stop: asyncio.Event
) -> dict[str, Any] | None:
    shown = None
    while True:
        read = (await client.call("session.activity", {"sessionId": session, "limit": 1}))[
            "wholeSession"
        ]["read"]
        if not read or not read["running"]:
            if shown and sys.stderr.isatty():
                print(file=sys.stderr)
            return read
        progress = f"Reading {read['done']} of {read['total']}… (Ctrl-C stops)"
        if progress != shown:
            print(
                f"\r{progress}" if sys.stderr.isatty() else progress,
                file=sys.stderr,
                end="" if sys.stderr.isatty() else "\n",
                flush=True,
            )
            shown = progress
        try:
            await asyncio.wait_for(stop.wait(), _POLL)
            return read
        except TimeoutError:
            pass


async def _activity_now(client: Client, result: dict[str, Any]) -> str | None:
    """An open turn's line is the session's Activity, from the `inferred` extension."""
    if not any((e["latest"] if e["kind"] == "group" else e)["open"] for e in result["entries"]):
        return None
    rows = (await client.call("session.list", {"tempCwd": "show"}))["sessions"]
    row = next((x for x in rows if x["sessionId"] == result["sessionId"]), None)
    return ((row or {}).get("ext") or {}).get("inferred", {}).get("activity")


def _print_activity(result: dict[str, Any], now: str | None = None) -> None:
    pending = "(not inferred yet; run again)" if result["inferring"] else "(model is off)"
    if not result["entries"]:
        print("no turns in this session's transcript")
    for e in result["entries"]:
        turn = e["latest"] if e["kind"] == "group" else e
        start = e["from"] if e["kind"] == "group" else e["startedAt"]
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(start)) if start else "?"
        ended = turn["endedAt"]
        to = time.strftime("%H:%M", time.localtime(ended)) if ended else "open"
        head = f"{when} → {to}  {turn['endReason'] or 'in progress'}"
        if turn.get("journal"):
            print(head)
            print(f"  asked: {e['request'] or '(no prompt)'}")
            if turn.get("error"):
                print(f"  error: {turn['error']}")
            end = -turn["endOffset"] if turn["endOffset"] else "end"
            print(f"  evidence: journal seq {-e['startOffset']}–{end}")
            continue
        if e["kind"] == "group":
            head = f"{when} → {to}  ×{e['count']} scheduled, same prompt"
        if turn["source"] == "unknown":
            head += "  (may not be from a human)"
        elif turn["source"] in ("skill", "scheduled") and e["kind"] == "turn":
            head += f"  ({turn['source']})"
        elif turn["source"] == "extension":
            head += f"  (from {turn.get('sender') or turn.get('ext')})"
        elif turn["source"] == "session":
            head += f"  (from {turn.get('senderLabel') or turn.get('sender')})"
        print(head)
        print(f"  asked (inferred): {e['request'] or pending}")
        if turn.get("sessionAsk"):
            print(f"  session ask (inferred): {turn['sessionAsk']}")
        if turn["open"]:
            print(f"  now (inferred): {now or pending}")
        else:
            print(f"  line (inferred): {e['line'] or pending}")
        print(f"  evidence: offsets {e['startOffset']}–{turn['endOffset'] or 'end'}")
    older = result["olderUnread"]
    if older:
        noun = "entry" if older == 1 else "entries"
        first = result["entries"][0]["startOffset"]
        print(f"\n{older} older {noun}: hage activity {result['sessionId']} --before {first}")


async def _ext(client: Client, args: Any) -> None:
    # Also before a call: `extensions.contract` is Never for an agent caller, so is `hage ext`.
    try:
        contract = await client.call("extensions.contract", {"id": args.id})
    except RemoteError as exc:
        # The refusal names `extensions.contract`'s own command; the caller typed `hage ext`.
        if isinstance(exc.data, dict) and exc.data.get("operation") == "extensions":
            refused = grants.NotGranted("ext", exc.data.get("level"), exc.data.get("reason"))
            raise RemoteError(exc.code, str(refused), refused.data()) from None
        raise
    if args.method is None:
        for wire, m in contract["methods"].items():
            said = [w for w in ("web", "public") if m[w]]
            fields = list((m["params"] or {}).get("properties") or {})
            print(f"{wire}{'  (' + ', '.join(said) + ')' if said else ''}")
            print(f"    params: {', '.join(fields) if fields else 'none'}")
        return
    try:
        params = json.loads(args.params) if args.params else None
    except ValueError as exc:
        raise SystemExit(f"hage ext: the params are not JSON: {exc}") from None
    result = await client.call(f"ext.{args.id}.{args.method}", params)
    print(json.dumps(result, indent=2))


async def _extensions(client: Client, args: Any) -> None:
    if args.action in ("on", "off", "contract") and not args.id:
        raise SystemExit(f"hage extensions {args.action}: name an extension")
    if args.action is None:
        listed = await client.call("extensions.list")
        if args.json:
            print(json.dumps(listed, indent=2))
            return
        if not listed["extensions"]:
            print("no hage extensions found")
        for row in listed["extensions"]:
            print("\n".join(_extension_lines(row)))
    elif args.action == "contract":
        print(json.dumps(await client.call("extensions.contract", {"id": args.id}), indent=2))
    elif args.action == "reload":
        _print_load(await client.call("extensions.reload"))
    else:
        _print_load(
            await client.call("extensions.setOn", {"id": args.id, "on": args.action == "on"})
        )


def _extension_lines(row: dict[str, Any]) -> list[str]:
    source = "local, shadows built-in" if row["shadows"] else row["source"]
    lines = [
        f"{row['id']:<20}{row['version'] or '-':<5}{source:<25}"
        f"{', '.join(row['halves']) or '-':<15}{row['status']}"
    ]
    if row["reason"]:
        lines.append(f"    {row['reason']}")
    if row.get("restartNeeded"):
        lines.append(
            "    restart needed: it registers a coding agent, and the daemon takes the"
            " change at its next start"
        )
    if row.get("commands") and row["status"] == "loaded":
        lines.append("    commands: " + ", ".join(f"hage {c}" for c in row["commands"]))
    lines += [f"    {said}" for said in _extension_trouble(row)]
    return lines


def _extension_trouble(row: dict[str, Any]) -> list[str]:
    out = []
    counts = row.get("handlerFailures")
    if counts:
        n, t = counts["failures"], counts["timeouts"]
        said = [f"{n} handler failure{'s' if n != 1 else ''}"] if n else []
        said += [f"{t} handler timeout{'s' if t != 1 else ''}"] if t else []
        out.append(f"{', '.join(said)} since the last load; last: {counts['last']}")
    for x in row.get("extractors") or []:
        n, t, gaps = x["failures"], x["timeouts"], x["gaps"]
        if not (n or t or gaps or x.get("stuck")):
            continue
        said = ["a batch still runs past its timeout and holds a thread"] if x.get("stuck") else []
        said += [f"{n} failed batch{'es' if n != 1 else ''}"] if n else []
        said += [f"{t} batch timeout{'s' if t != 1 else ''}"] if t else []
        said += (
            [
                f"{gaps} gap{'s' if gaps != 1 else ''} (hage artifacts <session> --look-back"
                " tries again)"
            ]
            if gaps
            else []
        )
        last = f"; last: {x['last']}" if x["last"] else ""
        out.append(f"extractor {x['id']}: {', '.join(said)}{last}")
    page = row.get("pageFailure")
    if page:
        at = time.strftime("%H:%M:%S", time.localtime(page["at"]))
        out.append(f"page half failed in the browser: {page['error']} ({at})")
    return out


def _print_load(result: dict[str, Any]) -> None:
    print(f"loaded: {', '.join(result['loaded']) or 'none'}")
    for status in ("failed", "skipped"):
        for r in result[status]:
            print(f"{status}: {r['id']}: {r['reason']}")
    for r in result["off"]:
        print(f"off: {r['id']}")


async def doctor(paths: Paths, problems: bool = False) -> int:
    """Local, so it still answers when the daemon cannot start."""
    from . import preflight

    running, runs_agents = await _running_daemon(paths)
    diagnosis = preflight.diagnose(paths, running=runs_agents)
    width = max(len(d.feature.words) for d in diagnosis.features) + 2
    out: list[str] = []
    for group, features in preflight.groups(diagnosis.features).items():
        if group in diagnosis.absent:
            if not problems:
                out += [group, _not_installed_line(group, diagnosis.absent[group])]
            continue
        rows = [d for d in features if not problems or d.state not in _PASSING]
        if rows:
            out.append(group)
            for d in rows:
                out += _feature_lines(d, width, paths)
    present = {a: v for a, v in diagnosis.agents.items() if a not in diagnosis.absent}
    out += _doctor_models(paths, present, problems)
    out += _doctor_tested_versions(preflight.tested_versions(diagnosis), problems)
    extension_lines, extensions_failed = _doctor_extensions(
        diagnosis, running, runs_agents, problems
    )
    out += extension_lines
    if problems and not out:
        print("all checks pass")
        return 0
    failed = len(preflight.failed(diagnosis)) + extensions_failed
    if out:
        print("\n".join(out))
    if not problems:
        print(f"\ndaemon log: {paths.log}")
    if failed:
        print(
            f"\n{failed} required feature(s) unavailable; run the fixes above, then run hage"
            " doctor again."
        )
    return 1 if failed else 0


_DOCTOR_FLAGS = {"available": "ok", "off": "off", "not applicable": "n/a"}
_PASSING = ("available", "off", "not applicable", "not installed")


def _not_installed_line(agent: str, looked_for: str) -> str:
    return f"  {'--':<6}not installed ({looked_for}); nothing to do if you do not use {agent}"


def _feature_lines(d: Any, width: int, paths: Paths) -> list[str]:
    from . import preflight

    lines = [
        f"  {_DOCTOR_FLAGS.get(d.state) or ('FAIL' if d.feature.level == 'required' else 'warn'):<6}"
        f"{d.feature.words:<{width}}{d.off_by or ''}".rstrip()
    ]
    if d.feature.gap:
        lines.append(f"{'':<8}gap: {d.feature.gap}")
    if d.state in ("unavailable", "unknown"):
        lines.append(f"{'':<8}without it, {d.feature.impact}")
    rows = [*d.unmet, *(d.met if d.feature.show_found else ())]
    for u in rows:
        said = f" ({u.reason})" if u.reason else ""
        lines.append(
            f"{'':<8}{u.check.id}: {u.state}{said}; looked for {u.found.looked_for},"
            f" found {u.found.found}"
        )
        if u.state in preflight.FAILED or (u.state == "unknown" and u.found.fix is not None):
            fix = preflight.shown_fix(u.fix, paths)
            lines.append(
                f"{'':<8}fix: {fix.text}"
                + (f", or set {fix.override} to its location" if fix.override else "")
            )
            lines += [f"{'':<10}{command}" for command in fix.commands]
    return lines


def _doctor_models(paths: Paths, agents: dict[str, Any], problems: bool = False) -> list[str]:
    """What the store knows of each agent's model catalog. Read only: no refresh."""
    from .store import read_model_catalogs

    if not agents:
        return []
    stored = read_model_catalogs(paths.db)
    lines: list[str] = []
    for agent, adapter in agents.items():
        row = stored.get(agent, {})
        models = len((row.get("catalog") or {}).get("models") or [])
        if models:
            known = f"{models}, refreshed {_ago(row['refreshedAt']).strip()} ago"
        elif adapter.model_catalog is None:
            known = "none yet; it fills from driven sessions"
        else:
            known = f"none yet; the daemon lists them at its start, or run `hage models {agent} --refresh`"
        flag = "warn" if row.get("lastError") else "ok" if models else "--"
        if problems and flag != "warn":
            continue
        lines.append(f"  {flag:<6}models known for {agent}: {known}")
        if row.get("lastError"):
            lines.append(
                f"{'':<8}last refresh failed {_ago(row['lastAttemptAt']).strip()} ago:"
                f" {row['lastError']}"
            )
    return ["models", *lines] if lines else []


_TESTED_FLAGS = {"newer": "warn", "tested": "ok", "older": "ok"}


def _doctor_tested_versions(rows: list[Any], problems: bool = False) -> list[str]:
    """Each installed agent against the version hage was last tested with."""
    lines: list[str] = []
    for row in rows:
        flag = _TESTED_FLAGS.get(row.state, "--")
        if problems and flag != "warn":
            continue
        tested = row.tested
        installed = row.found_version or "could not read its version"
        if row.state == "newer":
            text = f"{installed} is newer than {tested.version}, tested {tested.date}"
        elif row.state in ("tested", "older"):
            relation = "the same as" if row.state == "tested" else "older than"
            text = f"{installed} is {relation} {tested.version}, tested {tested.date}"
        elif row.state == "unknown":
            text = f"{installed}; tested with {tested.version} ({tested.date})"
        else:
            text = f"{installed}; not tested yet"
        lines.append(f"  {flag:<6}{row.agent}: {text}")
        if row.state == "newer":
            lines.append(
                f"{'':<8}fix: it works, but hage was not tested with this version;"
                " report a problem at https://github.com/maxxhuang/hage/issues"
            )
    return ["tested versions", *lines] if lines else []


async def _running_daemon(paths: Paths) -> tuple[dict[str, dict[str, Any]] | None, set[str]]:
    """A running daemon's extension rows by id, and the extensions whose agents it runs.
    Each call can fail alone: an agent caller may read `agent.list` but not `extensions.list`."""
    rows: dict[str, dict[str, Any]] | None = None
    runs_agents: set[str] = set()
    with contextlib.suppress(OSError, DaemonUnreachable):
        client = await Client.connect(paths)
        try:
            with contextlib.suppress(RemoteError):
                listed = await client.call("extensions.list")
                rows = {r["id"]: r for r in listed["extensions"]}
            with contextlib.suppress(RemoteError):
                forms = [a["form"] for a in (await client.call("agent.list"))["agents"]]
                runs_agents = {f["extension"] for f in forms if f["extension"]}
        finally:
            await client.close()
    return rows, runs_agents


def _doctor_extensions(
    diagnosis: Any,
    running: dict[str, dict[str, Any]] | None,
    runs_agents: set[str],
    problems: bool = False,
) -> tuple[list[str], int]:
    """The `extensions` group: a line for each extension that is not simply ok. Handler
    counts come from a running daemon. Returns the lines and how many are FAIL."""
    rows = [r for r in diagnosis.extensions if r["status"] != "shadowed"]
    if not rows:
        return [], 0
    lines, failed = [], 0
    for r in rows:
        said = list(_extension_trouble(running.get(r["id"], {}))) if running else []
        if r["status"] == "failed":
            flag = "FAIL" if r["source"] == "built-in" else "warn"
            failed += flag == "FAIL"
            said.insert(0, f"failed: {r['reason']}")
        elif r["status"] == "skipped":
            flag = "warn"
            said.insert(0, r["reason"])
        elif r["status"] == "off":
            flag = "off"
            if r["id"] in runs_agents:
                said.insert(
                    0, "off at the next daemon start; until then the daemon runs its agents"
                )
        elif r["shadows"] or said:
            flag = "warn"
            if r["shadows"]:
                said.insert(0, "a local copy shadows the built-in")
        else:
            continue
        if r["status"] in ("failed", "skipped") and r["id"] in runs_agents:
            said.insert(
                1, "not loaded at the next daemon start; until then the daemon runs its agents"
            )
        if problems and flag == "off":
            continue
        lines.append(f"  {flag:<6}{r['id']}")
        lines += [f"{'':<8}{s}" for s in said]
    if running is None and (lines or not problems):
        lines.append(f"{'':<8}the daemon is not running: no handler counts")
    if not lines:
        return [], failed
    return ["extensions", *lines], failed


_WRITTEN = {
    InstallWrite.CREATED: "(created)",
    InstallWrite.REWRITTEN: "(rewritten)",
    InstallWrite.CURRENT: "(already current)",
}


def _count(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


async def _hook(client: Client, args: Any) -> None:
    if args.hook_command == "status":
        for agent, state in sorted((await client.call("hook.status"))["hooks"].items()):
            print(f"{agent}: {_hook_line(agent, state)}")
            print(f"  settings  {state['settings']}")
            print(
                f"  {file_kind(state):<10}{state['shim']}"
                + ("" if state["shimPresent"] else "  (missing)")
                + ("  (stale — reinstall)" if state["stale"] else "")
            )
            if skill := state.get("skill"):
                print(f"  skill     {skill['path']}" + _skill_note(skill))
        return
    if args.hook_command == "install":
        result = await client.call("hook.install", {"agent": args.agent})
        written = result.get("written")
        if written is not None:
            print(f"installed: {result['shim']} {_WRITTEN[InstallWrite(written)]}")
        else:
            print(f"installed: {result['shim']}")
            print(
                f"  {result['settings']}"
                + (f" (backup {result['backup']})" if result["backup"] else " (created)")
            )
        if result.get("skill"):
            print(f"  skill     {result['skill']}")
        if result["state"].get("reach") not in ("liveness", "events"):
            print("  a prompt stays answerable here for as long as the agent waits")
        _warn_hooks({args.agent: result["state"]}, [])
        return
    if args.hook_command == "prune":
        pruned = (await client.call("hook.prune", {"agent": args.agent}))["pruned"]
        if not any(r["removed"] for r in pruned.values()):
            print("no dead hook entries")
        for agent, result in pruned.items():
            if not result["removed"]:
                continue
            print(
                f"{agent}: {_count(result['removed'], 'dead hook entry', 'dead hook entries')} removed"
                + (f" (backup {result['backup']})" if result["backup"] else "")
            )
            for home in result["homes"]:
                print(f"  {home}")
        return
    result = await client.call("hook.uninstall", {"agent": args.agent})
    print(
        f"{_count(result['removed'], 'hook entry', 'hook entries')} removed"
        + (f", {file_kind(result['state'])} deleted" if result["shim"] else "")
        + (", skill removed" if result.get("skill") else "")
        + (f" (backup {result['backup']})" if result["backup"] else "")
    )


def _skill_note(skill: dict[str, Any]) -> str:
    if not skill["owned"]:
        return "  (only the default home writes it)"
    if not skill["present"]:
        return "  (missing)"
    return "" if skill["current"] else "  (stale — reinstall)"


def _hook_line(agent: str, state: dict[str, Any]) -> str:
    """`installed` is not what is being asked. A hook under `disableAllHooks` is
    configured and dead, and reporting it as installed would be the app claiming a
    reach it does not have."""
    if state.get("disabledBy"):
        return f"UNAVAILABLE — {state['disabledBy']}"
    if not state.get("installed"):
        if state.get("reach") == "liveness":
            return "not installed — a session started outside hage is never seen live"
        if state.get("reach") == "events":
            return "not installed — a session started outside hage shows only what its files hold"
        return "not installed — prompts stay in their own terminal"
    if not state.get("shimPresent"):
        return f"installed but the {file_kind(state)} is missing — reinstall"
    if state.get("problem"):
        return f"NOT TRUSTED — {state['problem']}"
    if state.get("reach") == "liveness":
        return "available — sessions started outside hage are seen live"
    if state.get("reach") == "events":
        if state.get("partial"):
            return (
                f"PARTIAL — some events are not installed; run `hage hook install --agent {agent}`"
            )
        return "available — tool events and standing text reach this app"
    if state.get("partial"):
        return (
            "PARTIAL — prompts reach this app, but it cannot see answers given at the"
            f" agent's own dialog; run `hage hook install --agent {agent}`"
        )
    return "available — prompts in foreign sessions reach this app"


def _warn_hooks(hooks: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    """Only where it would actually cost something: a foreign session of that agent is
    on screen and its prompts have nowhere to arrive."""
    for agent, state in sorted(hooks.items()):
        if state.get("available") or not any(
            r["agent"] == agent and r["origin"] == "foreign" for r in rows
        ):
            continue
        print(f"({agent}: {_hook_line(agent, state)})", file=sys.stderr)


def _print_resumed(result: dict[str, Any]) -> None:
    print(result["sessionId"])
    print(
        f"  a new process is continuing this conversation"
        f" ({result['seconds']}s) mode={result['mode']}"
        f"{_render_config(result.get('config'))}"
        + (" history replayed" if result["replayed"] else ""),
        file=sys.stderr,
    )


async def _resume_interrupted(client: Client, replay: bool) -> None:
    rows = [
        r
        for r in (await client.call("session.list", {"tempCwd": "show"}))["sessions"]
        if r.get("interrupted")
    ]
    if not rows:
        print("no session was ended by a daemon stop", file=sys.stderr)
    for r in rows:
        try:
            _print_resumed(
                await client.call("session.resume", {"sessionId": r["sessionId"], "replay": replay})
            )
        except RemoteError as exc:
            print(f"{r['sessionId']} not resumed: {exc}", file=sys.stderr)
            continue
        if r["interrupted"].get("turnCut"):
            print("  the daemon stop cut a turn: check it before you go on", file=sys.stderr)


async def _task_command(client: Client, args: Any) -> None:
    verb = args.task_command
    if verb == "new":
        result = await client.call(
            "task.new",
            {
                "description": args.description,
                "name": args.name,
                "roots": args.root,
                "cwd": args.cwd,
            },
        )
        print(result["name"])
        _print_task_detail(result)
        if result["filed"]:
            print(
                f"  filed {len(result['filed'])} already-known session(s) by its roots",
                file=sys.stderr,
            )
        if result.get("joined"):
            print(f"  this session {result['joined']} joined the task", file=sys.stderr)
    elif verb == "ls":
        listed = await client.call("task.list", {"archived": args.archived})
        if args.json:
            print(json.dumps(listed, indent=2))
            return
        rows = listed["tasks"]
        if not rows:
            print("no tasks")
        for t in rows:
            flag = " (archived)" if t["archived"] else ""
            print(f"{t['name']:<34}{t['sessions']:>4} session(s){flag}  {t['description']}")
            for root in t["roots"]:
                print(f"{'':<34}  root {root}")
    elif verb == "show":
        result = await client.call("task.show", {"task": args.task})
        if args.json:
            print(json.dumps(result, indent=2))
            return
        print(f"task    {result['name']}  ({result['taskId']})")
        _print_task_detail(result)
        print(f"\nsessions ({len(result['sessions'])}):")
        for session_id in result["sessions"]:
            print(f"  {session_id}")
        print("\nhistory:")
        for event in result["events"]:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(event["at"]))
            detail = event["detail"] or ""
            target = f" {event['sessionId']}" if event["sessionId"] else ""
            print(f"  {when}  {event['kind']}{target}  {detail}")
    elif verb == "rename":
        result = await client.call("task.rename", {"task": args.task, "name": args.name})
        print(f"{result['name']}  ({result['taskId']} — unchanged, so nothing lost it)")
    elif verb == "set":
        result = await client.call(
            "task.set",
            {
                "task": args.task,
                "description": args.description,
                "addRoots": args.add_root,
                "rmRoots": args.rm_root,
                "cwd": args.cwd,
                "noCwd": args.no_cwd,
            },
        )
        print(result["name"])
        _print_task_detail(result)
        if result["filed"]:
            print(
                f"  filed {len(result['filed'])} unassigned session(s) by its roots",
                file=sys.stderr,
            )
    elif verb == "rm":
        result = await client.call("task.remove", {"task": args.task})
        print(
            f"{result['task']} deleted; {len(result['unassigned'])} session(s) unassigned"
            " (none were touched)"
        )
    else:
        result = await client.call("task.archive", {"task": args.task, "undo": verb == "unarchive"})
        print(f"{result['name']} {'archived' if result['archived'] else 'unarchived'}")


def _print_task_detail(task: dict[str, Any]) -> None:
    """The description is printed as written. It is the one thing here the app did not
    derive, and it is never rewritten."""
    print(f"  {task['description']}")
    for root in task["roots"]:
        print(f"  root {root}")
    if task["launchCwd"]:
        print(f"  launch cwd {task['launchCwd']}")


def _group_key(row: dict[str, Any]) -> tuple[int, str]:
    """Unassigned sorts last, and it is a *view*: sessions with no task, not a task
    called Unassigned. A task whose description the app invented would be
    indistinguishable from one a human wrote."""
    return (1, "") if not row.get("task") else (0, row["task"])


ADVICE_SOURCES = {
    "description": "description",
    "subject": "subject",
    "reportedTitle": "reported title",
    "firstMessage": "first message",
    "directory": "directory",
}


async def _suggest_name(client: Any, session: str) -> None:
    try:
        result = await client.call("ext.inferred.suggestName", {"sessionId": session})
    except RemoteError as exc:
        if exc.code == METHOD_NOT_FOUND:
            raise SystemExit("hage name: no model: the inferred extension is off") from None
        raise
    if not result["name"]:
        raise SystemExit(f"hage name: {result['error']}")
    print(f"{result['name']} (suggested by a model)")


async def _inventory(client: Any, args: argparse.Namespace) -> None:
    if args.inventory_command == "adopt":
        if args.scan or args.offset != 0 or args.limit != 50:
            raise SystemExit("hage inventory adopt: scan and paging options are for listing")
        result = await client.call(
            "session.inventoryAdopt",
            {
                "inventoryId": args.inventory,
                "agent": args.agent,
                "agentSessionId": args.native_id,
            },
        )
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            state = "adopted" if result["adopted"] else "already stored"
            print(f"{result['sessionId']} {state} ({result['agentSessionId']})")
        return
    if args.offset < 0 or not 1 <= args.limit <= 200:
        raise SystemExit("hage inventory: offset must be nonnegative; limit must be 1..200")
    params: dict[str, Any] = {"offset": args.offset, "limit": args.limit}
    if args.inventory:
        params["inventoryId"] = args.inventory
    if args.scan:
        params["scan"] = True
    result = await client.call("session.inventory", params)
    if args.scan:
        if result["scanning"] and not args.json:
            print(f"scanning inventory {result['inventoryId']}…", file=sys.stderr)
        while result["scanning"]:
            await asyncio.sleep(0.1)
            result = await client.call(
                "session.inventory",
                {
                    "inventoryId": result["inventoryId"],
                    "offset": args.offset,
                    "limit": args.limit,
                },
            )
    if args.json:
        print(json.dumps(result, indent=2))
        return
    state = "scanning" if result["scanning"] else "complete"
    print(f"inventory {result['inventoryId']} ({state}; {result['total']} sessions)")
    for item in result["items"]:
        label = item.get("agentTitle") or item.get("firstPrompt") or "(untitled)"
        print(
            f"{item['agent']:<8} {item['agentSessionId']}  "
            f"{item.get('cwd') or '(no folder)'}  {label}"
        )
    if result.get("nextOffset") is not None:
        print(f"next: --inventory {result['inventoryId']} --offset {result['nextOffset']}")
    for error in result.get("errors", []):
        print(f"warning: {error['agent']}: {error['error']}", file=sys.stderr)


def _describe_target(args: argparse.Namespace) -> tuple[str | None, str | None]:
    """The session (`None`: the caller's) and the new text (`None`: read or clear)."""
    words, session = args.words, args.session
    if args.clear:
        if len(words) > 1 or (words and session):
            raise SystemExit("hage describe: --clear takes at most one SESSION")
        return session or (words[0] if words else None), None
    if len(words) > (1 if session else 2):
        raise SystemExit("hage describe: give [SESSION] TEXT, or --session SESSION [TEXT]")
    if len(words) == 2:
        return words[0], words[1]
    return session, words[0] if words else None


async def _describe_session(client: Any, args: argparse.Namespace) -> None:
    target, text = _describe_target(args)
    session = await _session_or_own(client, target)
    if text is None and not args.clear:
        result = await client.call("session.describe", {"sessionId": session, "read": True})
    else:
        result = await client.call("session.describe", {"sessionId": session, "description": text})
    sid, description = result["sessionId"], result["description"]
    print(f"{sid} {description}" if description else f"{sid} has no description")


async def _name_session(client: Any, args: argparse.Namespace) -> None:
    name = args.name
    if args.self_name is not None:
        if args.session is not None:
            raise SystemExit("hage name: --self names your own session; give no SESSION")
        name = args.self_name
    asked = sum((name is not None, args.clear, args.release is not None, args.suggest))
    if asked > 1:
        raise SystemExit("hage name: give a name, --clear, --release OLD or --suggest")
    session = await _session_or_own(client, args.session)
    if args.suggest and asked == 1:
        await _suggest_name(client, session)
        return
    if asked == 0:
        advice = await client.call("session.name", {"sessionId": session, "advise": True})
        if advice["current"]:
            print(advice["current"])
        elif advice["name"]:
            print(f"no name; advised: {advice['name']} (from {ADVICE_SOURCES[advice['source']]})")
        else:
            print("no name; no advice")
        return
    result = await client.call(
        "session.name",
        {
            "sessionId": session,
            "name": name,
            "clear": args.clear,
            "release": args.release,
        },
    )
    sid, saved = result["sessionId"], result["name"]
    if args.release is not None:
        print(f"{sid} {saved or '(no name)'} ({args.release.lower()} released)")
    else:
        print(f"{sid} {saved}" if saved else f"{sid} has no name")
    if result.get("warning"):
        # No prompt: an agent runs this with no terminal.
        print(result["warning"], file=sys.stderr)


def _report_missed(resolved: list[dict[str, Any]]) -> None:
    """An ask this app can no longer reach is the one case where "nothing waiting on you"
    is misleading: the agent is probably still sitting at its own dialog, and the person
    reading this can see that it is."""
    lost = [a for a in resolved if a["state"] in ("unreachable", "expired-to-terminal")]
    if not lost:
        return
    print(
        f"\n({len(lost)} ask(s) stopped being answerable from here in the last 30 min —"
        f" that agent may still be waiting at its own dialog)",
        file=sys.stderr,
    )
    for a in lost:
        print(
            _one_line(f"  {a['askId']}  {_ago(a['createdAt']).strip()} ago  ", _ask_label(a)),
            file=sys.stderr,
        )


def _ask_label(ask: dict[str, Any]) -> str:
    return ask["command"] or ask["title"] or ask["name"] or ""


def _one_line(prefix: str, text: str) -> str:
    """A list row, not the payload: `hage show` is where an ask is read verbatim."""
    width = shutil.get_terminal_size((100, 24)).columns
    first, *rest = text.strip().splitlines() or [""]
    more = f" (+{len(rest)} lines)" if rest else ""
    room = max(width - len(prefix) - len(more), 1)
    if len(first) > room:
        first = first[: room - 1] + "…"
    return prefix + first + more


def _kind_for(verb: str, always: bool) -> str:
    if verb == "allow":
        return "allow_always" if always else "allow_once"
    return "reject_always" if always else "reject_once"


def _questions(ask: dict[str, Any]) -> list[dict[str, Any]] | None:
    option = next((o for o in ask["options"] if o.get("kind") == "answer"), None)
    return None if option is None else list(option.get("questions") or [])


def _answers_for(
    questions: list[dict[str, Any]], picks: list[str]
) -> tuple[dict[str, str], str | None]:
    """A value that is not one of the choices goes as the human's own words, as an agent's
    own "Other" does. Several choices are joined with ", ", as an agent's dialog joins them."""
    given: dict[int, str] = {}
    for pick in picks:
        number, sep, value = pick.partition("=")
        if not sep or not number.strip().isdigit() or not value.strip():
            return {}, f"{pick!r} is not N=ANSWER"
        n = int(number)
        if not 1 <= n <= len(questions):
            return {}, f"there is no question {n}; this ask has {len(questions)}"
        given[n] = value.strip()
    missing = [str(n) for n in range(1, len(questions) + 1) if n not in given]
    if missing:
        return {}, "every question needs an answer; not answered: " + ", ".join(missing)
    answers = {}
    for n, q in enumerate(questions, 1):
        value = given[n]
        if q.get("multiSelect"):
            value = ", ".join(part.strip() for part in value.split(",") if part.strip())
        answers[q["question"]] = value
    return answers, None


def _rule_line(rule: dict[str, Any]) -> str:
    return (
        f"the rule {rule['rule']} in {rule['file']} makes the agent ask at its own dialog:"
        " allow it there; hage can only deny it"
    )


def _policy_line(policy: dict[str, Any]) -> str:
    said = f"the agent's policy {policy.get('policy') or '(unknown)'} ({policy.get('source')})"
    if policy.get("gate") == "gating":
        return f"{said} decides an allow at its own dialog: hage can only deny it"
    return f"{said} is not known: hage can deny it, or let the agent decide"


HANDED_BACK = "handed back: answer it at the agent's own dialog, in its terminal"


ARTIFACT_ACTIONS = {"keep": "kept", "dismiss": "dismissed", "delete": None}


async def _artifacts(client: Any, args: argparse.Namespace) -> int:
    words = args.words
    if words and words[0] in ARTIFACT_ACTIONS:
        action, ids = words[0], words[1:]
        if bool(ids) == bool(args.session) or (args.session and action == "dismiss"):
            raise SystemExit(
                f"hage artifacts {action}: name artifact ids"
                + (", or --session" if action != "dismiss" else "")
            )
        bad = [i for i in ids if not i.isdigit()]
        if bad:
            raise SystemExit(
                f"hage artifacts {action}: {', '.join(bad)}: not an artifact id"
                " (a number, as `hage artifacts` lists it)"
            )
        method = "artifacts.delete" if action == "delete" else "artifacts.status"
        status = ARTIFACT_ACTIONS[action]
        if args.session:
            result = await client.call(method, {"sessionId": args.session, "status": status})
            print(
                f"{args.session}: {len(result['changed'])} kept"
                if status
                else f"{args.session}: {result['deleted']} deleted"
            )
            return 0
        await client.call(method, {"ids": [int(i) for i in ids], "status": status})
        for artifact_id in ids:
            print(f"{artifact_id} {status or 'deleted'}")
        return 0
    if len(words) > 1 or sum((bool(words), bool(args.task), args.all)) > 1:
        raise SystemExit("hage artifacts: name one session, or --task, or --all")
    if args.look_back:
        if not words:
            raise SystemExit("hage artifacts --look-back: name one session")
        started = await client.call(
            "messages.lookBack", {"sessionId": words[0], "extractor": args.extractor}
        )
        print(
            f"{started['sessionId']}: look-back started for"
            f" {', '.join(started['extractors']) or 'no extractor'}"
        )
        return 0
    params: dict[str, Any] = {"kind": args.kind, "forgotten": args.forgotten}
    if words:
        params["sessionId"] = words[0]
    if args.task:
        params["task"] = args.task
    if args.status:
        params["status"] = args.status
    result = await client.call("artifacts.list", params)
    _print_artifacts(result)
    return 0


def _print_artifacts(result: dict[str, Any]) -> None:
    if not result["artifacts"]:
        print("no artifacts")
    for a in result["artifacts"]:
        label = result["sessions"].get(a["sessionId"]) or {}
        who = label.get("name") or label.get("cwd") or ""
        gone = " (forgotten)" if label.get("forgottenAt") else ""
        context = f"  · {a['context']}" if a.get("context") else ""
        print(
            f"{a['id']:>5} {a['status']:<9} {a['kind']:<6} {_ago(a['lastAt'])}  {a['value']}"
            f"{context}  [{a['sessionId']} {who}{gone}]"
        )
        if a.get("description"):
            print(f"{'':>6}{a['description']}")
        if a["status"] == "hidden" and a.get("how"):
            print(f"{'':>6}{a['how']}")
    if result.get("hidden") and not any(a["status"] == "hidden" for a in result["artifacts"]):
        print(
            f"  {result['hidden']} hidden by earlier marks or Jev:"
            " hage artifacts --status hidden; hage artifacts keep <id> puts one back",
            file=sys.stderr,
        )
    for g in result.get("gaps") or []:
        print(
            f"  gap: {g['extractor']} in {g['sessionId']} skipped a batch: {g['error']}",
            file=sys.stderr,
        )


def _print_subagents(result: dict[str, Any]) -> None:
    if not result.get("readable", True):
        print("no transcript yet: subagents not readable")
        return
    found = result["subagents"]
    if not found:
        print("no subagents")
        return
    for level, sub in _nested(found):
        state = sub.get("state") or "running"
        step = sub.get("lastStep") or ("starting…" if state == "running" else "—")
        kind = f" ({sub['type']})" if sub.get("type") else ""
        lead = "  " * (level - 1) + "└ " if level else ""
        print(
            f"{state:<8} {'bg' if sub.get('background') else '  '}  {_ran(sub):>9}  "
            f"{lead}{_name(sub)}{kind}  {step}"
        )


def _print_jobs(result: dict[str, Any]) -> None:
    if not result.get("readable", True):
        print("no transcript yet: background jobs not readable")
        return
    found = result["backgroundJobs"]
    if not found:
        print("no background jobs")
        return
    for job in found:
        code = job.get("exitCode")
        tail = f"  (exit {code})" if code not in (None, 0) else ""
        if job.get("kind") == "process":
            tail = f"  [process]{tail}"
        if job.get("note"):
            tail += f"  ({job['note']})"
        if job.get("subagentId"):
            tail += f"  (in subagent {job['subagentLabel']})"
        print(
            f"{job.get('state') or 'running':<8} {job.get('how') or '':<5}  {_ran(job):>9}  "
            f"{job.get('label') or job.get('id')}{tail}"
        )


async def _models(client: Any, agent: str, refresh: bool) -> dict[str, Any]:
    """The catalog after a refresh that runs, waited for within the method limit."""
    result = await client.call("agent.models", {"agent": agent, "refresh": refresh})
    deadline = time.monotonic() + MODELS_WAIT
    while result["refreshing"] and time.monotonic() < deadline:
        await asyncio.sleep(0.2)
        result = await client.call("agent.models", {"agent": agent})
    return result


def _print_models(result: dict[str, Any]) -> None:
    agent, models = result["agent"], result["models"]
    if models:
        age = _ago(result["refreshedAt"]).strip()
        print(f"{agent}: {len(models)} models from {result['source']}, refreshed {age} ago")
    else:
        print(f"{agent}: no models known yet")
    ids = max((len(m["id"]) for m in models), default=0)
    labels = max((len(m["label"]) for m in models), default=0)
    for m in models:
        efforts = " ".join(m["efforts"]) if m["efforts"] else "not known"
        if m["defaultEffort"]:
            efforts += f" (default {m['defaultEffort']})"
        mark = "*" if m["default"] else " "
        print(f"{mark} {m['id']:<{ids}}  {m['label']:<{labels}}  efforts: {efforts}")
    if any(m["default"] for m in models):
        print("* the default")
    if result["lastError"]:
        age = _ago(result["lastAttemptAt"]).strip()
        print(f"last refresh failed {age} ago: {result['lastError']}")
    if result["refreshing"]:
        print(f"a refresh still runs: `hage models {agent}` shows its result")


def _print_skills(result: dict[str, Any]) -> None:
    if not result.get("readable", True):
        print("no transcript yet: skill uses not readable")
        return
    found = result["skills"]
    if not found:
        print("no skill uses")
        return
    for skill in found:
        at = skill.get("at")
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)) if at else "-"
        tail = f"  (in subagent {skill['subagentLabel']})" if skill.get("subagentId") else ""
        print(f"{when:<19}  {skill['origin']:<9}  {skill['name']}{tail}")


_PLAN_MARK = {"completed": "x", "in_progress": "/", "blocked": "!"}


def _print_plan(plan: dict[str, Any] | None) -> None:
    if not plan:
        print("no plan")
        return
    head = f"{plan['done']}/{plan['total']}"
    if plan.get("current"):
        head += f"  now: {plan['current']}"
    if plan.get("stale"):
        head += "  (the newest turn did not change it)"
    print(head)
    for item in plan["items"]:
        print(f"  [{_PLAN_MARK.get(item['status'], ' ')}] {item['text']}")


def _nested(found: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
    """In start order, each subagent's own subagents under it (#253); one whose parent is not
    listed stands at the top."""
    ids = {sub.get("id") for sub in found}
    ordered = sorted(found, key=lambda sub: sub.get("startedAt") or float("inf"))
    out: list[tuple[int, dict[str, Any]]] = []
    seen: set[int] = set()

    def walk(parent: str | None, level: int) -> None:
        for sub in ordered:
            top = not sub.get("parentId") or sub.get("parentId") not in ids
            if id(sub) not in seen and (top if parent is None else sub.get("parentId") == parent):
                seen.add(id(sub))
                out.append((level, sub))
                walk(sub.get("id"), level + 1)

    walk(None, 0)
    return out


def _ran(sub: dict[str, Any]) -> str:
    """How long it has run; for an ended one, how long it ran."""
    start, end = sub.get("startedAt"), sub.get("endedAt")
    if not start:
        return "-"
    if end:
        return f"ran {_span(end - start)}"
    return _span(time.time() - start)


def _span(seconds: float) -> str:
    seconds = max(0.0, seconds)
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds / size:.0f} {unit}"
    return f"{seconds:.0f} s"


def _name(sub: dict[str, Any]) -> str:
    return sub.get("description") or sub.get("type") or sub.get("id") or "unknown"


def _subagent_line(sub: dict[str, Any]) -> str:
    return f"asked by subagent: {_name(sub)}" + (" (background)" if sub.get("background") else "")


def _print_ask(ask: dict[str, Any]) -> None:
    """Verbatim, and marked where the terminal cannot hold it. Never summarized: an
    approval payload is the one thing in this app that is never rewritten for reading."""
    tool_call = ask["toolCall"]
    raw = tool_call.get("rawInput") or {}
    print(f"ask     {ask['askId']}  ({ask['state']})")
    print(f"session {ask['sessionId']}")
    print(f"tool    {tool_call.get('name') or '-'}  kind={tool_call.get('kind') or '-'}")
    if tool_call.get("subagent"):
        print(_subagent_line(tool_call["subagent"]))
    if ask.get("handedBackAt") and ask["state"] == "pending":
        print(HANDED_BACK)
    if tool_call.get("title"):
        print(f"title   {tool_call['title']}")
    if tool_call.get("askRule"):
        print(_rule_line(tool_call["askRule"]))
    if tool_call.get("agentPolicy"):
        print(_policy_line(tool_call["agentPolicy"]))
    if raw.get("command"):
        print("\ncommand (verbatim):")
        print(raw["command"])
    if isinstance(raw.get("plan"), str):
        print("\nplan (verbatim):")
        print(raw["plan"])
    for block in tool_call.get("content") or []:
        if block.get("type") == "diff":
            print(f"\ndiff {block.get('path', '')}:")
            if block.get("oldText"):
                print("--- old ---")
                print(block["oldText"])
            print("--- new ---")
            print(block.get("newText", ""))
    other = {
        k: v for k, v in raw.items() if k != "command" and not (k == "plan" and isinstance(v, str))
    }
    if other:
        print("\nrawInput (remaining keys):")
        print(json.dumps(other, indent=2))
    questions = _questions(ask)
    if questions is not None:
        print("\nquestions:")
        for n, q in enumerate(questions, 1):
            many = "  (pick one or more)" if q.get("multiSelect") else ""
            print(f"  {n}. {q.get('question')}{many}")
            for choice in q.get("choices") or []:
                print(f"       - {choice}")
    if ask["options"]:
        print("\noptions the agent offered:")
    for option in ask["options"]:
        print(f"  {option.get('kind'):<14} {option.get('name', '')}")
    if not ask["options"]:
        if ask["state"] == "pending":
            print("\nhage only observes this ask: answer it at the agent's own dialog")
    elif questions is not None:
        print(
            f"\nanswer with:  hage answer {ask['askId']} 1=<choice> ..."
            f"   |   hage deny {ask['askId']}"
        )
    else:
        print("\nanswer with:  hage allow " + ask["askId"] + "   |   hage deny " + ask["askId"])
    if any(o.get("takesFeedback") for o in ask["options"]) and ask["state"] == "pending":
        print(f"deny with text the agent reads:  hage deny {ask['askId']} -m '<what to change>'")
    if ask.get("chosenKind"):
        print(f"\nalready answered: {ask['chosenKind']} by {ask['answeredBy']}")
        for question, value in (ask.get("answers") or {}).items():
            print(f"  {question} → {value}")
        if ask.get("feedback"):
            print(f"  feedback: {ask['feedback']}")
    elif ask["state"] != "pending":
        print(f"\n{ask['state']}: {ask.get('note') or '-'}")
    if ask.get("endedBy") or ask.get("result"):
        print(f"ended by: {ask.get('endedBy') or '-'}   result: {ask.get('result') or '-'}")
    if ask.get("outcome"):
        outcome = ask["outcome"]
        print(f"what it did: {outcome.get('status')}  {str(outcome.get('rawOutput') or '')[:200]}")


async def _background_watch(paths: Paths, session: str) -> None:
    watcher = await Client.connect(paths)
    await watcher.call(
        "session.watch",
        {"sessionId": session, "replay": False},
        on_notification=lambda m, p: _render_update(p),
    )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        code = asyncio.run(_main(args))
    except KeyboardInterrupt:
        return 130
    except (DaemonUnreachable, RemoteError) as exc:
        print(f"hage: {exc}", file=sys.stderr)
        return 1
    except SocketPathTooLong as exc:
        print(f"hage: {exc}", file=sys.stderr)
        return 2
    for paths, notice in _UPDATE_NOTICE:
        line = update_check.cli_line(
            paths,
            notice,
            tty=sys.stderr.isatty(),
            as_json="--json" in args,
            in_session=bool(os.environ.get(SESSION_ID_ENV)),
        )
        if line:
            print(line, file=sys.stderr)
            update_check.mark_cli_shown(paths)
    return code
