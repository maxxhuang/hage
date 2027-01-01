"""`hage doctor`: the diagnosis of what this machine lets hage do.

A check looks at one thing outside hage, one time, and holds its fix. A feature is what a
person gets from hage, and its requirements name the checks it needs. Core checks and
features are here; each adapter extension declares its own with `hage.doctor.declare`. hage never installs
anything; it prints the command.
"""

from __future__ import annotations

import contextlib
import glob
import json
import os
import plistlib
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Collection, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from . import dependencies, discovery, install, launch_agent, toad, update_check, version_check
from . import store as store_module
from .adapters.base import AgentAdapter, ProcessHandle, ProcessSignature, TestedWith
from .adapters.hook_files import file_kind
from .agent_skill import AgentSkill
from .autofix import AutoFix, hook_fix, service_fix, toad_fix, update_check_fix, xcode_fix
from .paths import Paths, SocketPathTooLong, is_default_home
from .upgrade import UV_MINIMUM

PROBE_TIMEOUT = 5.0

ANY_OS = ("darwin", "linux")
_APT = shutil.which("apt-get") is not None
# macOS ships `git` and `python3` here as stubs that open the command-line tools install dialog.
_XCODE_STUBS = Path("/usr/bin") if sys.platform == "darwin" else None
# Best first: a requirement that one of several checks meets takes the best of their states.
CHECK_STATES = ("ok", "unknown", "not applicable", "untested", "too old", "broken", "missing")
# `untested`: a version above a range hage was tested on; the feature is unavailable until it is.
FAILED = ("missing", "untested", "too old", "broken")


@dataclass(frozen=True)
class Fix:
    text: str
    commands: tuple[str, ...] = ()
    # The variable that points hage at another location.
    override: str | None = None
    # What `hage setup` does for it. A row with one prints `hage setup`, not the commands.
    auto: AutoFix | None = None


@dataclass(frozen=True)
class Found:
    state: str
    looked_for: str
    found: str = "nothing"
    version: str | None = None
    reason: str | None = None
    # The fix for this state, over the check's own (Herdr is installed but its server is down).
    fix: Fix | None = None


@dataclass(frozen=True)
class Check:
    id: str
    kind: str  # binary, file, folder, os, server, process
    fix: Fix
    probe: Callable[[Paths], Found]
    systems: tuple[str, ...] = ANY_OS
    # Why the person switched it off; each feature that needs it is off too.
    off: Callable[[Paths], str | None] | None = None


@dataclass(frozen=True)
class Requirement:
    # One of these checks.
    checks: tuple[str, ...]
    at_least: tuple[int, ...] | None = None
    # The newest version known to work, for a feature on an undocumented format.
    at_most: tuple[int, ...] | None = None


def needs(
    *checks: str, at_least: tuple[int, ...] | None = None, at_most: tuple[int, ...] | None = None
) -> Requirement:
    return Requirement(checks, at_least, at_most)


@dataclass(frozen=True)
class Feature:
    id: str
    words: str
    level: str  # required, optional
    group: str
    # What the person loses without it.
    impact: str
    requirements: tuple[Requirement, ...]
    # Why the person switched it off; None while it is on.
    off: Callable[[Paths], str | None] | None = None
    # A known limit that stays when every requirement is met; doctor always says it.
    gap: str | None = None
    # doctor also prints what each met check found, not only the unmet ones.
    show_found: bool = False


@dataclass(frozen=True)
class Unmet:
    check: Check
    found: Found
    # Per requirement: one Herdr can be too old for one feature and new enough for another.
    state: str
    reason: str | None
    fix: Fix


@dataclass(frozen=True)
class Diagnosed:
    feature: Feature
    # available, unavailable, unknown, not applicable, off, not installed
    state: str
    unmet: tuple[Unmet, ...] = ()
    off_by: str | None = None
    met: tuple[Unmet, ...] = ()


@dataclass(frozen=True)
class Diagnosis:
    found: dict[str, Found]
    features: list[Diagnosed]
    # The found hage extensions with their load status, from a `register`-only load.
    extensions: list[dict[str, Any]] = field(default_factory=list)
    # The agents that are on, by name, in the agents' order.
    agents: dict[str, Any] = field(default_factory=dict)
    # The agents with no binary and no data here, with what hage looked for.
    absent: dict[str, str] = field(default_factory=dict)


# -- checks ----------------------------------------------------------------------------


def binary(
    name: str,
    fix: Fix,
    args: tuple[str, ...] | None = ("--version",),
    systems: tuple[str, ...] = ANY_OS,
    version_of: Callable[[str], str | None] | None = None,
    xcode_stub: bool = False,
) -> Check:
    """`args` proves it runs; None: on PATH is enough. `version_of` reads the version from the
    install, for a binary whose `--version` prints none. `xcode_stub`: on macOS the `/usr/bin`
    copy is a stub until the command-line tools are installed, and running it opens a dialog."""
    return Check(
        name,
        "binary",
        fix,
        lambda paths: _binary(name, fix.override, args, version_of, xcode_stub=xcode_stub),
        systems,
    )


def hook(name: str, agent: str, state_of: Callable[[Path], dict[str, Any]]) -> Check:
    fix = Fix(
        f"install hage's {agent} hook",
        (f"hage hook install --agent {agent}",),
        auto=hook_fix(agent),
    )
    return Check(name, "file", fix, lambda paths: _hook(state_of(paths.home)))


def extension_loaded(
    name: str,
    agent: str,
    signature: ProcessSignature,
    extension_of: Callable[[Path], Path],
) -> Check:
    """The agent's processes that started before its hage extension file last changed: they
    run the extension from before the update until they restart (#685)."""
    fix = Fix(f"restart each old {agent} process; hage never stops a process it does not drive")
    return Check(
        name,
        "process",
        fix,
        lambda paths: _extension_loaded(agent, signature, extension_of(paths.home)),
    )


def _extension_loaded(agent: str, signature: ProcessSignature, extension: Path) -> Found:
    looked_for = f"{agent} processes, and the hage extension they load"
    rows = discovery.table()
    if rows is None:
        return Found("unknown", looked_for, reason="`ps` did not answer")
    try:
        changed = extension.stat().st_mtime
    except OSError:
        return Found("ok", looked_for, "no extension installed")
    running = [p for p in rows if signature.matches(ProcessHandle(p.pid, p.argv))]
    if not running:
        return Found("ok", looked_for, "none running")
    now = time.time()
    old = [f"pid {p.pid}" for p in running if now - p.age < changed]
    if old:
        return Found(
            "too old",
            looked_for,
            f"{len(running)} running",
            reason=f"started before its hage extension changed: {', '.join(old)}",
        )
    return Found("ok", looked_for, f"{len(running)} running")


def dead_hooks(agent: str, dead_of: Callable[[], list[Path]]) -> tuple[Check, Feature]:
    """hage entries in the agent's hook file whose shim is gone: the agent runs each one in
    every session, and each fails."""
    fix = Fix(
        f"remove the dead hage entries from the {agent} hook file",
        (f"hage hook prune --agent {agent}",),
    )

    def probe(paths: Paths) -> Found:
        looked_for = f"hage's {agent} hook entries whose shim file is gone"
        dead = dead_of()
        if not dead:
            return Found("ok", looked_for, "none")
        homes = ", ".join(str(h) for h in dead)
        return Found(
            "broken",
            looked_for,
            homes,
            reason=f"{agent} runs hage hook entries for {len(dead)} home(s) whose shim is missing",
        )

    check = Check(f"{agent}-dead-hooks", "file", fix, probe)
    return check, Feature(
        f"{agent}-no-dead-hooks",
        f"No dead hage hook entries in {agent}",
        "optional",
        agent,
        f"every {agent} session runs hook commands that fail",
        (needs(check.id),),
    )


def channel(name: str, agent: str, state_of: Callable[[Path], dict[str, Any]]) -> Check:
    """The live-delivery frame in hage's omp or pi extension: in the file, and in each running
    agent process, which keeps the file it loaded at its start."""
    fix = Fix(
        f"reinstall hage's {agent} extension, then restart each {agent} process that"
        " loaded the old one",
        (f"hage hook install --agent {agent}",),
        auto=hook_fix(agent),
    )
    return Check(name, "file", fix, lambda paths: _channel(agent, state_of(paths.home), paths))


def terminal_standing(
    agent: str, state_of: Callable[[Path], dict[str, Any]], *also: Requirement
) -> tuple[Check, Feature]:
    """The standing text in sessions hage did not start (#531): hage's hook or extension has
    the standing route. `also`: what else the route runs on (the shim's `python3`)."""
    fix = Fix(
        f"install hage's {agent} hook, which carries the standing route",
        (f"hage hook install --agent {agent}",),
        auto=hook_fix(agent),
    )

    def probe(paths: Paths) -> Found:
        state = state_of(paths.home)
        looked_for = f"hage's standing route in {state['settings']}"
        if not state.get("installed"):
            return Found("missing", looked_for, reason="hage's hook is not installed")
        if not state.get("standing"):
            return Found(
                "too old",
                looked_for,
                state["settings"],
                reason="hage's hook is from before the standing route; reinstall",
            )
        return Found("ok", looked_for, state["settings"])

    check = Check(f"{agent}-standing-route", "file", fix, probe)
    return check, Feature(
        f"{agent}-terminal-standing",
        f"Standing text in {agent} sessions hage did not start",
        "optional",
        agent,
        TERMINAL_STANDING_LOSS,
        (needs(check.id), *also),
        hook_off(state_of),
    )


def agent_skill(skill: AgentSkill) -> tuple[Check, Feature]:
    """The hage skill in the agent's own skill root (#532)."""
    agent = skill.agent
    fix = Fix(
        f"install hage's {agent} hook, which writes the hage skill",
        (f"hage hook install --agent {agent}",),
        auto=hook_fix(agent),
    )

    def probe(paths: Paths) -> Found:
        state = skill.state(paths.home)
        looked_for = f"the hage skill at {state['path']}"
        if not state["owned"]:
            return Found(
                "not applicable",
                looked_for,
                reason=f"only the default home writes it, or one that sets {skill.root_env}",
            )
        if not state["present"]:
            return Found("missing", looked_for, reason="the hage skill is not installed")
        if not state["current"]:
            return Found(
                "too old",
                looked_for,
                state["path"],
                reason="the hage skill is from another hage version; reinstall",
            )
        return Found("ok", looked_for, state["path"])

    check = Check(f"{agent}-skill-file", "file", fix, probe)
    return check, Feature(
        f"{agent}-hage-skill",
        f"The hage skill in {agent}",
        "optional",
        agent,
        SKILL_LOSS,
        (needs(check.id),),
    )


def hook_off(state_of: Callable[[Path], dict[str, Any]]) -> Callable[[Paths], str | None]:
    return lambda paths: state_of(paths.home).get("disabledBy")


def hook_of_agent_off(
    agent: str,
    state_of: Callable[[Path], dict[str, Any]],
) -> tuple[Check, Feature]:
    """An agent whose adapter extension is off: its hook stays installed and fails open."""
    fix = Fix(
        f"remove hage's {agent} hook, or turn the extension {agent} on and restart the daemon",
        (f"hage hook uninstall --agent {agent}",),
    )

    def probe(paths: Paths) -> Found:
        state = state_of(paths.home)
        looked_for = f"hage's entry in {state['settings']}"
        if not state.get("installed"):
            return Found("ok", looked_for, f"no hage entry in {state['settings']}")
        return Found(
            "broken",
            looked_for,
            f"installed in {state['settings']}",
            reason=f"hook installed, agent off: the {agent} hook lets every call through",
        )

    check = Check(f"{agent}-hook-off", "file", fix, probe)
    return check, Feature(
        f"{agent}-off",
        f"{agent} is off",
        "optional",
        agent,
        f"hage does not see {agent} sessions",
        (needs(check.id),),
    )


def folder(name: str, root: str, fix: Fix) -> Check:
    return Check(name, "folder", fix, lambda paths: _folder(root))


FORMAT_LOSS = (
    "hage reads on, but it was not tested on this format: parts of these sessions can show wrong"
    " or not at all"
)


def format_marker(looked_for: str, found: str | None, tested: str, matches: bool) -> Found:
    """The format marker of an agent's undocumented file against the value hage was tested on.
    A mismatch, or a file with no marker (`found` None), is `unknown`: a warning under an
    optional feature, never a failure. The reader reads on."""
    shown = "no marker" if found is None else found
    if found is not None and matches:
        return Found("ok", looked_for, shown, reason=f"tested {tested}")
    return Found("unknown", looked_for, shown, reason=f"found {shown}, tested {tested}")


FORMAT_FIX = Fix(
    "nothing to do: hage reads on; report it at https://github.com/maxxhuang/hage/issues"
)


def newest_file(patterns: Iterable[str]) -> str | None:
    """The file with the latest mtime among the glob matches of `patterns`, else None."""
    stamped: list[tuple[float, str]] = []
    for pattern in patterns:
        for path in glob.glob(os.path.expanduser(pattern)):
            with contextlib.suppress(OSError):
                stamped.append((os.path.getmtime(path), path))
    return max(stamped)[1] if stamped else None


def first_json_record(path: str) -> dict[str, Any] | None:
    """The first non-empty line of a JSONL file, when it is a JSON object; else None."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            line = next((x for x in fh if x.strip()), "")
        record = json.loads(line) if line else None
    except OSError, ValueError:
        return None
    return record if isinstance(record, dict) else None


def version_in(found: str | None, lowest: str, newest: str) -> bool:
    """`found` is a dotted version from `lowest` to `newest`, both included."""
    release = version_check.numbers(found)
    low, high = version_check.numbers(lowest), version_check.numbers(newest)
    return release is not None and low is not None and high is not None and low <= release <= high


def not_found(feature: Feature, check: Check, command: str) -> str:
    """The create error: what is missing, what that costs, and how to get it."""
    where = "was not found" if os.path.sep in command else "is not on PATH"
    fix = check.fix
    how = f"Install it with `{' && '.join(fix.commands)}`" if fix.commands else _sentence(fix.text)
    if fix.override:
        how += f", or set {fix.override} to its location"
    return f"{command!r} {where}, so {feature.impact}. {how}; `hage doctor` checks everything hage needs"


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def _binary(
    name: str,
    override: str | None,
    args: tuple[str, ...] | None,
    version_of: Callable[[str], str | None] | None = None,
    *,
    xcode_stub: bool = False,
) -> Found:
    command = (os.environ.get(override) if override else None) or name
    looked_for = f"{command} on PATH" if os.path.sep not in command else command
    if override:
        looked_for += f" ({override} overrides)"
    path = shutil.which(command)
    if path is None:
        return Found("missing", looked_for)
    if xcode_stub and _is_xcode_stub(path, name):
        return Found(
            "missing",
            looked_for,
            path,
            reason="a macOS stub: the command-line tools are not installed",
        )
    if args is None:
        return Found("ok", looked_for, path, version_of(path) if version_of else None)
    state, _, said = _run([path, *args])
    if state != "ok":
        return Found(state, looked_for, path, reason=said)
    if version_of:
        return Found("ok", looked_for, path, version_of(path))
    if args != ("--version",):
        return Found("ok", looked_for, path)
    version = _VERSION.search(said)
    return Found(
        "ok",
        looked_for,
        f"{path} ({said})" if said else path,
        version.group(0) if version else None,
    )


def _is_xcode_stub(path: str, name: str) -> bool:
    if _XCODE_STUBS is None or Path(path).parent != _XCODE_STUBS:
        return False
    state, out, _ = _run(["xcode-select", "-p"])
    return state != "ok" or not os.access(Path(out.strip()) / "usr" / "bin" / name, os.X_OK)


def _xcode() -> AutoFix | None:
    return xcode_fix() if sys.platform == "darwin" else None


def os_install(package: str, system: str = sys.platform, apt: bool = _APT) -> tuple[str, ...]:
    if system == "darwin":
        return ("xcode-select --install",)
    if apt:
        return (f"sudo apt install {package}",)
    return ()


def _run(argv: list[str]) -> tuple[str, str, str]:
    """State, output and the first line said. A binary that cannot answer is broken."""
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except OSError as exc:
        return "broken", "", f"could not run: {exc}"
    try:
        out, err = proc.communicate(timeout=PROBE_TIMEOUT)
    except subprocess.TimeoutExpired:
        # The whole group: a child still holding the pipe would block communicate().
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        return "unknown", "", f"did not answer `{' '.join(argv[1:])}` in {PROBE_TIMEOUT:g} s"
    said = _first_line(out) or _first_line(err)
    if proc.returncode != 0:
        return "broken", out, f"exited {proc.returncode}" + (f": {said}" if said else "")
    return "ok", out, said


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")[:80]


_VERSION = re.compile(r"\d+(?:\.\d+)+")


def _hook(state: dict[str, Any]) -> Found:
    looked_for = f"hage's entry in {state['settings']}"
    if not state.get("installed"):
        return Found("missing", looked_for, f"no hage entry in {state['settings']}")
    if not state.get("shimPresent"):
        return Found(
            "broken",
            looked_for,
            f"installed in {state['settings']}",
            reason=f"the {file_kind(state)} {state['shim']} is missing",
        )
    if state.get("problem"):
        return Found(
            "broken", looked_for, f"installed in {state['settings']}", reason=state["problem"]
        )
    if state.get("shimCurrent") is False:
        return Found(
            "too old",
            looked_for,
            f"installed in {state['settings']}",
            reason=f"hage's {file_kind(state)} is out of date; reinstall",
        )
    if state.get("partial"):
        return Found(
            "too old",
            looked_for,
            f"installed in {state['settings']}",
            reason="PARTIAL: some events hage observes are not installed; reinstall",
        )
    return Found("ok", looked_for, f"installed in {state['settings']}")


def _channel(agent: str, state: dict[str, Any], paths: Paths) -> Found:
    from .live_channel import PROMPT_FRAME

    looked_for = f"the frame {PROMPT_FRAME} in hage's {agent} extension"
    old = sorted(
        str(h.get("pid") or h["sessionId"])
        for h in _held_channels(paths)
        if h.get("agent") == agent and PROMPT_FRAME not in h.get("frames", ())
    )
    if old:
        return Found(
            "broken",
            looked_for,
            f"{len(old)} running {agent} process(es) without it",
            reason=f"{agent} {', '.join(old)} loaded an older hage extension;"
            " restart the agent process",
        )
    if not state.get("shimPresent"):
        return Found("missing", looked_for, reason="hage's extension is not installed")
    if state.get("stale"):
        return Found(
            "too old",
            looked_for,
            state["shim"],
            reason=f"hage's {file_kind(state)} is out of date; reinstall",
        )
    return Found("ok", looked_for, state["shim"])


def _held_channels(paths: Paths) -> list[dict[str, Any]]:
    """What a running daemon says each held extension reads; [] when none answers."""
    held = (_ask_daemon(paths, "hook.channels") or {}).get("sessions")
    return held if isinstance(held, list) else []


def _ask_daemon(paths: Paths, method: str) -> dict[str, Any] | None:
    """A running daemon's answer to `method`; None when none answers."""
    import socket

    from . import jsonrpc

    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(PROBE_TIMEOUT)
            conn.connect(str(paths.socket))
            conn.sendall(jsonrpc.request(1, method))
            buffer = b""
            while b"\n" not in buffer:
                chunk = conn.recv(65536)
                if not chunk:
                    return None
                buffer += chunk
        result = json.loads(buffer.split(b"\n", 1)[0]).get("result")
    except OSError, ValueError, AttributeError, SocketPathTooLong:
        return None
    return result if isinstance(result, dict) else None


def _standing_cap(paths: Paths) -> Found:
    from .extension_host import STANDING_LIMIT

    looked_for = f"standing texts dropped at the {STANDING_LIMIT:,}-char limit"
    answer = _ask_daemon(paths, "standing.drops")
    if answer is None:
        return Found("not applicable", looked_for, reason="no daemon runs")
    drops = answer.get("drops") or []
    if not drops:
        return Found("ok", looked_for)
    said = ", ".join(f"{d['extension']} ({d['chars']} chars, {d['count']}x)" for d in drops)
    return Found(
        "broken",
        looked_for,
        said,
        reason=f"sessions did not get the standing text of {said}",
    )


def _missed_hints(paths: Paths) -> Found:
    looked_for = "row changes the fleet page got only by its full read"
    answer = _ask_daemon(paths, "hints.missed")
    if answer is None:
        return Found("not applicable", looked_for, reason="no daemon runs")
    missed, failed = answer.get("missed") or 0, answer.get("failedReads") or 0
    if not missed and not failed:
        return Found("ok", looked_for)
    fields = ", ".join(sorted({f"{m['field']}" for m in answer.get("last") or []}))
    said = f"{missed} missed, {failed} failed hint read(s)" + (f" ({fields})" if fields else "")
    return Found("broken", looked_for, said, reason=f"{said} since the daemon started")


def _folder(root: str) -> Found:
    path = os.path.expanduser(root)
    return Found("ok", path, path) if os.path.isdir(path) else Found("missing", path)


def _socket(paths: Paths) -> Found:
    looked_for = f"a socket path under {paths.home}"
    try:
        socket = paths.socket
    except SocketPathTooLong as exc:
        return Found("broken", looked_for, str(paths.home), reason=str(exc))
    return Found("ok", looked_for, f"{socket} ({len(str(socket).encode())} bytes)")


HERDR_START = Fix("start Herdr: run `herdr` in a terminal, or `herdr server` for a headless server")


def _herdr(paths: Paths) -> Found:
    looked_for = "herdr on PATH, and its server"
    path = shutil.which("herdr")
    if path is None:
        return Found("missing", looked_for)
    state, out, said = _run([path, "status", "--json"])
    if state != "ok":
        return Found(state, looked_for, path, reason=said)
    try:
        server = json.loads(out).get("server") or {}
    except ValueError, AttributeError:
        return Found("unknown", looked_for, path, reason=f"`herdr status --json` said {said!r}")
    if not server.get("running"):
        return Found(
            "broken", looked_for, path, reason="its server is not running", fix=HERDR_START
        )
    version = server.get("version")
    return Found("ok", looked_for, f"{path} (server {version})", version)


def _herdr_pane_env(paths: Paths) -> Found:
    looked_for = "--env in `herdr tab create --help`"
    path = shutil.which("herdr")
    if path is None:
        return Found("missing", looked_for)
    state, out, said = _run([path, "tab", "create", "--help"])
    if state != "ok":
        return Found(state, looked_for, path, reason=said)
    if "--env" not in out:
        return Found("missing", looked_for, path, reason="this Herdr sets no pane environment")
    return Found("ok", looked_for, path)


VIEWS = ("watch", "acp-proxy")


def _watch_views(paths: Paths) -> Found:
    looked_for = "hage watch and acp-proxy processes, and the hage code they run"
    listing = discovery.table()
    if listing is None:
        return Found("unknown", looked_for, reason="`ps` did not answer")
    views = [(p.pid, sub, p.age) for p in listing if (sub := _view_of(p.argv))]
    if not views:
        return Found("ok", looked_for, "none running")
    changed = version_check.code_changed_at()
    if changed is None:
        return Found("unknown", looked_for, reason="could not tell when hage's code changed")
    now = time.time()
    old = [f"{sub} (pid {pid})" for pid, sub, age in views if now - age < changed]
    if old:
        return Found(
            "too old",
            looked_for,
            f"{len(views)} running",
            reason=f"started before hage's code changed: {', '.join(old)}",
        )
    return Found("ok", looked_for, f"{len(views)} running")


def _view_of(argv: tuple[str, ...]) -> str | None:
    """The view a hage process runs: `watch`, or the `acp-proxy` that Toad runs. A process
    that only names hage in its arguments, such as Toad, is not one."""
    if not argv or not _runs_python_or_hage(argv[0]):
        return None
    for k in range(min(3, len(argv))):
        if os.path.basename(argv[k]) == "hage":
            rest = iter(argv[k + 1 :])
            for token in rest:
                if token == "--home":
                    next(rest, None)
                elif not token.startswith("-"):
                    return token if token in VIEWS else None
            return None
    return None


def _runs_python_or_hage(program: str) -> bool:
    # macOS names the framework binary `Python`.
    name = os.path.basename(program).lower()
    return name == "hage" or name.startswith("python")


def _git(paths: Paths) -> Found:
    if install.install_channel().channel != "source":
        return Found("not applicable", "git on PATH", reason="only a source install pulls")
    return _binary("git", None, ("--version",), xcode_stub=True)


def _store(paths: Paths) -> Found:
    looked_for = "the store, hage.db"
    try:
        version = store_module.stored_version(paths.db)
    except sqlite3.Error as exc:
        return Found("broken", looked_for, reason=f"could not read it: {exc}")
    if version is None:
        return Found("ok", looked_for, "not created yet")
    if version > store_module.SCHEMA_VERSION:
        return Found(
            "broken",
            looked_for,
            f"schema version {version}",
            reason=(
                f"hage.db is schema version {version}, but this hage reads version"
                f" {store_module.SCHEMA_VERSION}. Install a newer hage, or restore a backup"
                f" from {paths.home / 'backups'}."
            ),
        )
    return Found("ok", looked_for, f"schema version {version}")


def _update_check(paths: Paths) -> Found:
    looked_for = "the update check of this install"
    if install.install_channel().channel == "unmanaged":
        return Found(
            "not applicable",
            looked_for,
            "unmanaged",
            reason="hage was installed some other way, so it cannot check for a newer version",
        )
    record = update_check.load(paths)
    if record is None:
        return Found(
            "unknown",
            looked_for,
            "not checked yet",
            reason="no check has run",
            fix=Fix("run the first update check", ("hage setup",), auto=update_check_fix()),
        )
    if record.get("error"):
        return Found(
            "broken", looked_for, "failed", reason=f"the last check failed: {record['error']}"
        )
    installed = version_check.installed()
    if news := update_check.what_is_new(record, installed):
        return Found("too old", looked_for, installed, installed, news["text"])
    return Found("ok", looked_for, installed, installed)


def _install(paths: Paths) -> Found:
    looked_for = "the install channel"
    channel = install.install_channel()
    label = channel.describe(channel.version)
    if channel.channel == "unmanaged":
        return Found(
            "broken",
            looked_for,
            label,
            reason="hage was not installed by uv, so `hage update` cannot update it",
        )
    if blocked := install.pull_skip(channel):
        return Found(
            "broken",
            looked_for,
            label,
            reason=f"hage update will not pull this checkout: {blocked}",
        )
    return Found("ok", looked_for, label)


def _web_launch_agent(paths: Paths) -> Found:
    return _launch_agent_found(
        paths, launch_agent.WEB_LABEL, "web", paths.web_stopped_marker, WEB_SERVICE_FIX
    )


def _daemon_launch_agent(paths: Paths) -> Found:
    return _launch_agent_found(
        paths, launch_agent.LABEL, "daemon", paths.stopped_marker, DAEMON_SERVICE_FIX
    )


def _launch_agent_found(paths: Paths, label: str, name: str, stopped: Path, fix: Fix) -> Found:
    """`none installed` is not applicable: a person who never ran the install is not warned, but
    the found state carries the fix that `hage setup` runs."""
    looked_for = f"the {name} LaunchAgent, {label}"
    if not launch_agent.serves(paths.home):
        return Found(
            "not applicable", looked_for, reason="a LaunchAgent serves the default home only"
        )
    plist = launch_agent.plist_path(label)
    if not plist.exists():
        return Found("not applicable", looked_for, reason="none installed", fix=fix)
    if stopped.exists():
        return Found(
            "not applicable",
            looked_for,
            str(plist),
            reason=f"stopped on purpose by `hage {name} stop`; `hage {name} start` starts it",
        )
    replace = Fix(
        f"replace the plist with the one this hage writes: run `hage {name} install --force`",
        (f"hage {name} install --force",),
    )
    try:
        body = plistlib.loads(plist.read_bytes())
    except OSError, ValueError:
        return Found(
            "broken",
            looked_for,
            str(plist),
            reason=f"{plist} is not a readable plist",
            fix=replace,
        )
    arguments = body.get("ProgramArguments") if isinstance(body, dict) else None
    program = arguments[0] if isinstance(arguments, list) and arguments else None
    if program != sys.executable:
        return Found(
            "broken",
            looked_for,
            str(plist),
            reason=f"it runs {program}, not this hage ({sys.executable})",
            fix=replace,
        )
    code, _ = launch_agent.print_job(label)
    if code == launch_agent.NOT_LOADED:
        return Found(
            "broken",
            looked_for,
            str(plist),
            reason=f"the job is not loaded, so launchd does not run hage {name}",
        )
    if code != 0:
        return Found("unknown", looked_for, str(plist), reason=f"launchctl exited {code}")
    return Found("ok", looked_for, f"{plist} (loaded)")


def _daemon_stopped(paths: Paths) -> Found:
    looked_for = "the daemon is not stopped on purpose"
    if not paths.stopped_marker.exists():
        return Found("not applicable", looked_for, reason="hage daemon stop did not run")
    return Found(
        "broken",
        looked_for,
        str(paths.stopped_marker),
        reason="hage daemon stop ran, so no command starts the daemon",
    )


def _dependencies(paths: Paths) -> Found:
    looked_for = "the checkout's dependencies in the tool venv"
    channel = install.install_channel()
    if channel.channel != "source":
        return Found("not applicable", looked_for, reason="only a source install has a checkout")
    label = channel.describe(channel.version)
    if named := dependencies.source_problems(channel):
        return Found("broken", looked_for, label, reason="; ".join(named))
    return Found("ok", looked_for, label)


ITERM_APPS = ("/Applications/iTerm.app", "~/Applications/iTerm.app")


def _iterm(paths: Paths) -> Found:
    looked_for = " or ".join(ITERM_APPS)
    there = next((p for p in map(os.path.expanduser, ITERM_APPS) if os.path.isdir(p)), None)
    return Found("ok", looked_for, there) if there else Found("missing", looked_for)


def _model_probe(paths: Paths) -> Found:
    from .inference import inference_provider

    if inference_provider() == "codex":
        return replace(
            _binary("codex", "HAGE_CODEX", ("--version",)),
            fix=Fix("install Codex CLI and sign in for `codex exec`", override="HAGE_CODEX"),
        )
    return _binary("claude", None, ("--version",))


def _model_off(paths: Paths) -> str | None:
    from .inference import inference_from_env, inference_provider

    if inference_from_env(is_default_home(paths.home)) is not None:
        return None
    if inference_provider() not in ("claude", "codex"):
        return "invalid HAGE_INFERENCE_PROVIDER (choose claude or codex)"
    if os.environ.get("HAGE_INFERENCE"):
        return f"HAGE_INFERENCE={os.environ['HAGE_INFERENCE']}"
    return "off outside the default home; HAGE_INFERENCE=on turns it on"


WEB_SERVICE_FIX = Fix(
    "run `hage web install` to write the web LaunchAgent and load it",
    ("hage web install",),
    auto=service_fix("web"),
)
DAEMON_SERVICE_FIX = Fix(
    "run `hage daemon install` to write the daemon LaunchAgent and load it",
    ("hage daemon install",),
    auto=service_fix("daemon"),
)

CHECKS = (
    Check(
        "hage-home",
        "folder",
        Fix(
            "set HAGE_HOME (or pass --home) to a shorter path, such as ~/.hage",
            override="HAGE_HOME",
        ),
        _socket,
    ),
    binary("ps", Fix("install ps", ("apt install procps",)), ("-o", "pid=", "-p", "1")),
    Check(
        "update-check",
        "file",
        Fix(
            "run `hage update` when a newer version is out; a failed check runs again at the next"
            " daemon start or within a day",
            ("hage update",),
        ),
        _update_check,
        off=update_check.off_reason,
    ),
    Check(
        "install",
        "file",
        Fix(
            "for a checkout: commit or stash the tracked changes, then `git switch main`; for"
            " another copy: install a release with `curl -LsSf"
            " https://github.com/maxxhuang/hage/releases/latest/download/install.sh | sh`"
        ),
        _install,
    ),
    Check(
        "watch-views",
        "process",
        Fix("close each old Watch in Herdr tab, then open Watch in Herdr again"),
        _watch_views,
    ),
    binary("lsof", Fix("install lsof", ("apt install lsof",)), ("-v",)),
    binary(
        "python3",
        Fix(
            "install Python 3 so that `python3` is on PATH; hook shims run with it",
            os_install("python3"),
            auto=_xcode(),
        ),
        xcode_stub=True,
    ),
    binary(
        "uv",
        Fix(
            "install uv 0.9.13 or later, so that `hage update` can install",
            ("curl -LsSf https://astral.sh/uv/install.sh | sh",),
        ),
    ),
    Check(
        "git",
        "binary",
        Fix(
            "install git so that `hage update` can pull a checkout",
            os_install("git"),
            auto=_xcode(),
        ),
        _git,
    ),
    Check(
        "store",
        "file",
        Fix("install a newer hage, or restore a backup of hage.db from the backups folder"),
        _store,
    ),
    Check(
        "herdr", "server", Fix("install Herdr so that `herdr` is on PATH, then start it"), _herdr
    ),
    Check(
        "herdr-pane-env",
        "binary",
        Fix("update Herdr to a version whose `herdr tab create` takes --env"),
        _herdr_pane_env,
    ),
    binary("osascript", Fix("osascript comes with macOS"), None, ("darwin",)),
    Check(
        "iterm2",
        "os",
        Fix(
            "install iTerm2; hage can raise no other terminal's window",
            ("brew install --cask iterm2",),
        ),
        _iterm,
        ("darwin",),
    ),
    binary("toad", Fix("install Toad", (shlex.join(toad.INSTALL),), auto=toad_fix())),
    binary(
        "uvx",
        Fix(
            "install uv, so that hage runs the pinned Toad with uvx",
            ("curl -LsSf https://astral.sh/uv/install.sh | sh",),
        ),
    ),
    Check(
        "standing-cap",
        "server",
        Fix(
            "switch off or shorten the standing text of an extension that `hage doctor` names;"
            " the daemon log says each drop"
        ),
        _standing_cap,
    ),
    Check(
        "missed-hints",
        "server",
        Fix(
            "report a hage bug with the daemon log's `missed hint` lines: a row change sent"
            " no event (#733)"
        ),
        _missed_hints,
    ),
    Check(
        "model",
        "binary",
        Fix(
            "install Claude Code; the model runs as `claude -p`",
            ("npm install -g @anthropic-ai/claude-code",),
        ),
        _model_probe,
        off=_model_off,
    ),
    Check("web-launch-agent", "file", WEB_SERVICE_FIX, _web_launch_agent, ("darwin",)),
    Check("daemon-launch-agent", "file", DAEMON_SERVICE_FIX, _daemon_launch_agent, ("darwin",)),
    Check(
        "dependencies",
        "file",
        Fix(
            "run `hage update`, which installs the dependencies that the checkout declares",
            ("hage update",),
        ),
        _dependencies,
    ),
    Check(
        "daemon-stopped",
        "file",
        Fix("run `hage daemon start` to start the daemon again", ("hage daemon start",)),
        _daemon_stopped,
    ),
)

# Before 0.9.1 `agent focus` moved only the server's focus, never an attached client's view.
FOCUS_MOVES_VIEW = (0, 9, 1)

# What each agent's `<agent>-standing` feature loses (#349).
STANDING_LOSS = "sessions hage drives get no standing text from hage extensions"
TERMINAL_STANDING_LOSS = (
    "sessions you start in a terminal get no standing text from hage extensions, so they"
    " do not learn hage commands such as `hage message`"
)
SKILL_LOSS = (
    "the agent has no hage skill, so it learns hage commands only from the standing text and"
    " `--help`"
)
QUESTION_LOSS = "the agent asks its questions in prose; no Question ask reaches you"
LIVE_DELIVERY_LOSS = (
    "an agent message to a live {agent} session hage does not drive waits until hage drives it"
)

CORE = (
    Feature(
        "daemon-socket",
        "The daemon's socket",
        "required",
        "core",
        "the daemon cannot start, so no hage command works",
        (needs("hage-home"),),
    ),
    Feature(
        "see-live-agents",
        "See live agents",
        "required",
        "core",
        "discovery cannot see live agents, so no session shows as live",
        (needs("ps"),),
    ),
    Feature(
        "match-live-sessions",
        "Match live sessions to their process",
        "required",
        "core",
        "live sessions that an agent's open file names are not matched to their process",
        (needs("lsof"),),
    ),
    Feature(
        "newest-version",
        "Newest version",
        "optional",
        "core",
        "hage does not say when a newer version is out, and no update notice is shown",
        (needs("update-check"),),
    ),
    Feature(
        "store-version",
        "The store is one this hage reads",
        "required",
        "core",
        "the daemon cannot start, so no hage command works",
        (needs("store"),),
    ),
    Feature(
        "hage-update",
        "Install a new hage with `hage update`",
        "optional",
        "core",
        "`hage update` cannot install the new version, and says that uv is too old or missing",
        (needs("uv", at_least=UV_MINIMUM),),
    ),
    Feature(
        "source-update",
        "Pull a source checkout with `hage update`",
        "optional",
        "core",
        "`hage update` cannot pull the checkout, so a source install stays at its commit",
        (needs("git"),),
    ),
    Feature(
        "hage-install",
        "Update this install with `hage update`",
        "optional",
        "core",
        "`hage update` cannot upgrade this install, so it stays at its version or commit",
        (needs("install"),),
        show_found=True,
    ),
    Feature(
        "web-launch-agent",
        "Keep hage web up at login, with its LaunchAgent",
        "optional",
        "core",
        "`hage web` does not start at login, and launchd does not bring it back after a crash",
        (needs("web-launch-agent"),),
        show_found=True,
    ),
    Feature(
        "daemon-launch-agent",
        "Keep the daemon up at login, with its LaunchAgent",
        "optional",
        "core",
        "the daemon does not start at login, and launchd does not bring it back after a crash",
        (needs("daemon-launch-agent"),),
        show_found=True,
    ),
    Feature(
        "daemon-stopped",
        "The daemon is started, not stopped on purpose",
        "required",
        "core",
        "no hage command starts the daemon, so none runs until `hage daemon start`",
        (needs("daemon-stopped"),),
    ),
    Feature(
        "source-dependencies",
        "The checkout's dependencies are installed",
        "required",
        "core",
        "a command runs the checkout's code with a dependency missing or too old, and can fail"
        " with a traceback; `hage update` installs them",
        (needs("dependencies"),),
    ),
    Feature(
        "agent-grant-check",
        "Check the access level of each command from an agent session",
        "optional",
        "core",
        "hage finds an agent session that runs a command only by its session variable,"
        " so a session of an agent with no session variable runs every command, and can"
        " answer an ask",
        (needs("ps"),),
        gap="a caller hage cannot identify counts as the human: an agent with no session"
        " variable, in a process hage does not know, can still run every command and answer"
        " an ask. The commands that never reach the daemon (daemon, web, doctor,"
        " acp-proxy) have no grant check",
    ),
    Feature(
        "standing-text-whole",
        "The whole standing text reaches sessions",
        "optional",
        "core",
        "a session does not get the standing text of each extension: the joined text was over"
        " its limit, so hage left out whole extension texts from the end",
        (needs("standing-cap"),),
    ),
    Feature(
        "fleet-hints",
        "Row changes reach the fleet page at once",
        "optional",
        "core",
        "a change to a session row reached the fleet page only at its full read, up to"
        " 10 minutes late",
        (needs("missed-hints"),),
    ),
)

TOOLS = (
    Feature(
        "history-text",
        "History text",
        "optional",
        "inference",
        "hage writes no History text",
        (needs("model"),),
    ),
    Feature(
        "focus-pane",
        "Focus in Herdr",
        "optional",
        "herdr",
        "Focus in Herdr does not move your Herdr view to the session's pane",
        (needs("herdr", at_least=FOCUS_MOVES_VIEW),),
    ),
    Feature(
        "raise-window",
        "Raise the terminal window of the pane",
        "optional",
        "herdr",
        "Focus and Open leave the terminal window behind the browser",
        (needs("osascript"), needs("iterm2")),
    ),
    Feature(
        "run-in-pane",
        "Run a session in a Herdr pane",
        "optional",
        "herdr",
        "hage web cannot start a session in a Herdr pane, or open one there",
        (needs("herdr"),),
    ),
    Feature(
        "watch-in-herdr",
        "Watch in Herdr",
        "optional",
        "herdr",
        "hage web cannot open a session's view in a Herdr tab",
        (needs("herdr"),),
    ),
    Feature(
        "move-to-herdr",
        "Move to Herdr",
        "optional",
        "herdr",
        "hage web cannot move a session it drives into a Herdr pane",
        (needs("herdr"),),
    ),
    Feature(
        "watch-views-current",
        "Watch in Herdr tabs run this hage",
        "optional",
        "herdr",
        "a Watch in Herdr tab that is open runs the hage code from before the update",
        (needs("watch-views"),),
    ),
    Feature(
        "pane-session-id",
        "A Herdr pane names its hage session",
        "optional",
        "herdr",
        "a Herdr pane that hage opens gets no HAGE_SESSION_ID; `hage describe` and `hage name`"
        " in it find the session by its parent processes only",
        (needs("herdr"), needs("herdr-pane-env")),
    ),
    Feature(
        "watch-opens-toad",
        "Watch in Herdr opens Toad",
        "optional",
        "toad",
        "Watch in Herdr opens hage watch instead of Toad",
        (needs("toad", "uvx"), needs("herdr")),
    ),
    Feature(
        "conversation-tab",
        "The Conversation tab in hage web",
        "optional",
        "toad",
        "hage web has no Conversation tab",
        (needs("toad", "uvx"),),
    ),
    Feature(
        "toad-pin",
        f"Toad is the pinned version {toad.VERSION}",
        "optional",
        "toad",
        "the Conversation tab and Watch in Herdr run a Toad that hage was not tested with",
        (
            needs(
                "toad",
                at_least=version_check.numbers(toad.VERSION),
                at_most=version_check.numbers(toad.VERSION),
            ),
        ),
    ),
)


# -- the diagnosis ---------------------------------------------------------------------


def declared(
    adapters: dict[str, Any],
    extensions: tuple[list[Check], list[Feature]] = ([], []),
) -> tuple[dict[str, Check], list[Feature]]:
    """Two sources: core, and what extensions registered (each adapter extension's checks
    among them). Each agent's group comes in the agents' order."""
    checks, features = list(CHECKS), list(CORE)
    from_extensions = list(extensions[1])
    for name in adapters:
        features += [f for f in from_extensions if f.group == name]
    features += TOOLS
    checks += extensions[0]
    features += [f for f in from_extensions if f.group not in adapters]
    by_id: dict[str, Check] = {}
    for check in checks:
        if check.id in by_id:
            raise ValueError(f"two checks are named {check.id!r}")
        by_id[check.id] = check
    return by_id, features


def diagnose(
    paths: Paths, adapters: dict[str, AgentAdapter] | None = None, running: Collection[str] = ()
) -> Diagnosis:
    """`running`: the extensions whose agents a running daemon runs; one that is off on disk
    stays on until the daemon's next start."""
    from .agents import ordered
    from .extension_host import ExtensionHost

    host = ExtensionHost(paths)
    host.load(register_off=True)
    view = host.as_running(running)
    if adapters is None:
        adapters = ordered({}, host.agents(view))
    checks, features = declared(adapters, host.doctor_declared(view))
    # An extension may name a check that no source declares.
    for f in features:
        for r in f.requirements:
            for c in r.checks:
                if c not in checks:
                    checks[c] = Check(
                        c,
                        "other",
                        Fix(f"no check is named {c!r}"),
                        lambda paths, c=c: Found("unknown", c, reason="no check has this id"),
                    )
    checks_off = {c.id: c.off(paths) for c in checks.values() if c.off}
    off = {
        f.id: (f.off(paths) if f.off else None) or _off_by_checks(f, checks_off) for f in features
    }
    found = _probe(sorted(_presence_checks(adapters, checks)), checks, paths, {})
    absent = _absent(adapters, found)
    wanted = sorted(
        {
            c
            for f in features
            if not off[f.id] and f.group not in absent
            for r in f.requirements
            for c in r.checks
        }
    )
    found = _probe(wanted, checks, paths, found)
    return Diagnosis(
        found,
        [
            Diagnosed(f, "not installed")
            if f.group in absent
            else Diagnosed(f, "off", off_by=off[f.id])
            if off[f.id]
            else _feature(f, checks, found)
            for f in features
        ],
        host.rows(),
        dict(adapters),
        absent,
    )


def _probe(
    wanted: Iterable[str], checks: dict[str, Check], paths: Paths, found: dict[str, Found]
) -> dict[str, Found]:
    new = [c for c in wanted if c not in found]
    with ThreadPoolExecutor(max_workers=max(1, len(new))) as pool:
        looks = pool.map(lambda c: _look(checks[c], paths), new)
        return {**found, **dict(zip(new, looks, strict=True))}


def _presence_checks(adapters: dict[str, AgentAdapter], checks: dict[str, Check]) -> set[str]:
    return {
        c
        for adapter in adapters.values()
        if adapter.presence is not None
        for c in adapter.presence.checks
        if c in checks
    }


def _absent(adapters: dict[str, AgentAdapter], found: dict[str, Found]) -> dict[str, str]:
    absent: dict[str, str] = {}
    for name, adapter in adapters.items():
        presence = adapter.presence
        if presence is None:
            continue
        looks = [found[c] for c in presence.checks if c in found]
        if any(f.state != "missing" for f in looks) or len(looks) != len(presence.checks):
            continue
        data = list(presence.data())
        if any(path.exists() for path in data):
            continue
        absent[name] = ", ".join(
            [f"no {_OVERRIDES.sub('', f.looked_for)}" for f in looks]
            + [f"no {_tilde(path)}" for path in data]
        )
    return absent


_OVERRIDES = re.compile(r" \(\w+ overrides\)")


def _tilde(path: Path) -> str:
    home = Path.home()
    return f"~/{path.relative_to(home)}" if path.is_relative_to(home) else str(path)


def diagnose_feature(paths: Paths, checks: Iterable[Check], feature: Feature) -> Diagnosed:
    """Diagnose one declared feature with the same rules as the full diagnosis."""
    by_id = {check.id: check for check in checks}
    checks_off = {c.id: c.off(paths) for c in by_id.values() if c.off}
    off = (feature.off(paths) if feature.off else None) or _off_by_checks(feature, checks_off)
    if off:
        return Diagnosed(feature, "off", off_by=off)
    wanted = {c for requirement in feature.requirements for c in requirement.checks}
    found = {c: _look(by_id[c], paths) for c in wanted}
    return _feature(feature, by_id, found)


def _off_by_checks(feature: Feature, checks_off: dict[str, str | None]) -> str | None:
    """A requirement whose every check is switched off turns the feature off."""
    for requirement in feature.requirements:
        reasons = [checks_off.get(c) for c in requirement.checks]
        if all(reasons):
            return reasons[0]
    return None


def _look(check: Check, paths: Paths) -> Found:
    if sys.platform not in check.systems:
        return Found("not applicable", check.id, "", reason=f"only on {', '.join(check.systems)}")
    return check.probe(paths)


def _feature(feature: Feature, checks: dict[str, Check], found: dict[str, Found]) -> Diagnosed:
    states, unmet, met = [], [], []
    for requirement in feature.requirements:
        each = [_meets(checks[c], found[c], requirement) for c in requirement.checks]
        best = min((u.state for u in each), key=CHECK_STATES.index)
        states.append(best)
        if best != "ok":
            unmet += each
        else:
            met += [u for u in each if u.state == "ok"]
    if any(s in FAILED for s in states):
        state = "unavailable"
    elif "unknown" in states:
        state = "unknown"
    elif "not applicable" in states:
        state = "not applicable"
    else:
        state = "available"
    return Diagnosed(feature, state, tuple(unmet), met=tuple(met))


UNTESTED_FIX = Fix(
    "nothing to install: hage turns this feature on after a test with this version; report it at"
    " https://github.com/maxxhuang/hage/issues"
)


def shown_fix(fix: Fix, paths: Paths) -> Fix:
    auto = fix.auto
    if auto is None:
        return fix
    if (why := auto.blocked(paths)) is not None:
        return Fix(why, override=fix.override)
    return Fix(fix.text, ("hage setup",), fix.override)


def _meets(check: Check, found: Found, requirement: Requirement) -> Unmet:
    at_least, at_most = requirement.at_least, requirement.at_most
    fix = found.fix or check.fix
    if found.state != "ok" or (at_least is None and at_most is None):
        return Unmet(check, found, found.state, found.reason, fix)
    lowest = ".".join(map(str, at_least or ()))
    newest = ".".join(map(str, at_most or ()))
    release = version_check.numbers(found.version)
    if release is None:
        wanted = f"{lowest} or later" if at_most is None else lowest
        if at_most is not None and newest != lowest:
            wanted = f"{lowest} to {newest}"
        return Unmet(
            check, found, "unknown", f"could not read its version; {wanted} is needed", fix
        )
    if at_least is not None and release < at_least:
        return Unmet(check, found, "too old", f"{found.version} is older than {lowest}", fix)
    if at_most is not None and release > at_most:
        reason = f"{found.version} is newer than {newest}, the newest version"
        if at_least != at_most:
            return Unmet(check, found, "untested", f"{reason} tested", UNTESTED_FIX)
        return Unmet(check, found, "broken", f"{reason} measured", fix)
    return Unmet(check, found, "ok", None, fix)


def failed(diagnosis: Diagnosis) -> list[Diagnosed]:
    """The required features that are not available."""
    return [
        d
        for d in diagnosis.features
        if d.feature.level == "required" and d.state in ("unavailable", "unknown")
    ]


@dataclass(frozen=True)
class TestedRow:
    """An installed agent set against the version hage was last tested with. `state`: newer
    (the only warning), tested, older, unknown (the installed version cannot be read) or
    not tested (no tested version yet)."""

    agent: str
    state: str
    found_version: str | None
    tested: TestedWith


def tested_versions(diagnosis: Diagnosis) -> list[TestedRow]:
    """One row for each agent whose binary was found working. It changes no feature state."""
    rows: list[TestedRow] = []
    for agent, adapter in diagnosis.agents.items():
        tested = adapter.tested_with
        found = diagnosis.found.get(tested.check) if tested else None
        if tested is None or found is None or found.state != "ok":
            continue
        installed = version_check.numbers(found.version)
        wanted = version_check.numbers(tested.version)
        if wanted is None:
            state = "not tested"
        elif installed is None:
            state = "unknown"
        else:
            state = "newer" if installed > wanted else "tested" if installed == wanted else "older"
        rows.append(TestedRow(agent, state, found.version, tested))
    return rows


def groups(features: Iterable[Diagnosed]) -> dict[str, list[Diagnosed]]:
    out: dict[str, list[Diagnosed]] = {}
    for d in features:
        out.setdefault(d.feature.group, []).append(d)
    return out
