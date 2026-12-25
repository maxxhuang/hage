#!/usr/bin/env python3
"""Refuse a vh call that names a session this instance did not create.

A test daemon recognizes only agent processes whose files are under its own HOME. A foreign row
can still appear, and it can be a real conversation. A call that drives it adds a second writer.
Usage:
  vh_guard.py cli <sessions.json> <asks.json> <arg>...   (`hage ls --json`, `hage pending --json`)
  vh_guard.py rpc <sessions.json> <asks.json> <method> <params-json>   (web `session.list`, `ask.pending`)
  vh_guard.py processes   (only the process check below)
The rpc check and an ask check read the instance's HOME from HV_HOME and its daemon's pid from
HV_DAEMON_PID (vh passes the lock holder of the instance home).
With HV_ROOT set, every mode first checks the processes of the instance: none may use an OpenCode
folder or a service port of the user. A process of the instance has an instance path in its env, or
its program is OpenCode and it runs under HV_DAEMON_PID, HV_DAEMON_UP_PID or HV_WEB_PID (the
daemon and the web that vh started, each while it runs the instance home).
A `read` (cli) or `session.read` (rpc) of a foreign session whose `transcript` is under HV_HOME
is allowed.
Exit 0 allows the call; exit 3 refuses it and says why on stderr.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

# They end or move a terminal's process: never right on a test instance.
NEVER_RPC = {"session.takeOver"}
# Ends the chat's writer process: allowed only when that process runs with the instance's HOME.
OWN_PROCESS_RPC = {"session.moveToHerdr"}
ASK_VERBS = {"allow", "deny", "answer", "handback", "show"}
# They only read a session: no second writer, so a foreign row is fine.
READ_VERBS = {"plan", "skills", "subagents", "jobs"}
READ_RPC = {"session.subagents", "session.backgroundJobs"}
# Reads a session whose store is in the instance home (`transcript` under HV_HOME): read only.
STORE_READ_VERBS = {"read"}
STORE_READ_RPC = {"session.read"}


def refuse(why: str) -> None:
    print(f"vh: refused: {why}", file=sys.stderr)
    sys.exit(3)


def load(path: str, key: str) -> list[dict]:
    with open(path) as f:
        data = json.load(f)
    return (data.get("result") or data).get(key, [])


def foreign_handles(sessions: list[dict]) -> dict[str, str]:
    handles: dict[str, str] = {}
    for row in sessions:
        if row.get("origin") == "created":
            continue
        for h in (row.get("sessionId"), row.get("agentSessionId"), row.get("name"),
                  *(row.get("formerNames") or [])):
            if h:
                handles[h.lower()] = row["sessionId"]
    return handles


def store_read_sessions(sessions: list[dict]) -> set[str]:
    """The foreign sessions whose store is under HV_HOME: a read of one changes no other home."""
    home = os.environ.get("HV_HOME")
    if not home:
        return set()
    root = os.path.realpath(home)
    return {r["sessionId"] for r in sessions
            if r.get("origin") != "created" and r.get("transcript") and inside(r["transcript"], root)}


def check_handle(value: str, handles: dict[str, str], allowed: set[str] = frozenset()) -> None:
    v = value.lower()
    if len(v) < 3:
        return
    for handle, sid in handles.items():
        if sid in allowed:
            continue
        if handle == v or (handle.startswith(v) and (handle.startswith("s_") or "-" in handle)):
            refuse(f"{value!r} names {sid}, a session this instance did not create")


def env_pid(name: str) -> int | None:
    value = os.environ.get(name, "")
    if not value:
        return None
    if not (value.isascii() and value.isdigit()):
        refuse(f"{name} is {value!r}, not a pid")
    return int(value)


def process_homes(pid: int) -> list[str]:
    """Every HOME value in the env of a process."""
    procs = read_processes([pid], refuse_on_error=False)
    return procs[0][3].get("HOME", []) if procs else []


def runs_in_instance(row: dict, instance_home: str | None, daemon_pid: int | None) -> bool:
    # A chat hage drives is written by a child of its daemon, which runs with the instance's HOME.
    hage_driven = row.get("origin") == "created" and row.get("drives")
    pid = row.get("pid") or (daemon_pid if hage_driven else None)
    if not (instance_home and pid):
        return False
    homes = process_homes(pid)
    return bool(homes) and all(h == instance_home for h in homes)


def check_own_process(session_id: str | None, sessions: list[dict], instance_home: str | None,
                      daemon_pid: int | None) -> None:
    row = next((r for r in sessions if r.get("sessionId") == session_id), None)
    if row is None:
        refuse(f"{session_id!r} is not a session this instance lists")
    if not runs_in_instance(row, instance_home, daemon_pid):
        refuse(f"{session_id} runs a process outside this instance's HOME")


def ask_session(ask_id: str, asks: list[dict]) -> str | None:
    for ask in asks:
        if ask.get("askId", "").startswith(ask_id) or ask.get("id", "").startswith(ask_id):
            return ask.get("sessionId")
    return None


def check_ask(ask_id: str, asks: list[dict], sessions: list[dict], created: set[str]) -> None:
    """A walk may answer the asks of a foreign agent it started: its process has the instance's
    HOME."""
    sid = ask_session(ask_id, asks)
    if not sid or sid in created:
        return
    row = next((r for r in sessions if r.get("sessionId") == sid), None)
    if row and runs_in_instance(row, os.environ.get("HV_HOME"), env_pid("HV_DAEMON_PID")):
        return
    refuse(f"ask {ask_id} belongs to {sid}, a session this instance did not create")


# The four folders OpenCode keeps its files in, with their default under HOME.
OPENCODE_FOLDERS = {
    "XDG_CONFIG_HOME": ".config",
    "XDG_DATA_HOME": ".local/share",
    "XDG_STATE_HOME": ".local/state",
    "XDG_CACHE_HOME": ".cache",
}
# The port a user's `opencode serve --service` takes first.
USER_SERVICE_PORT = 49374
# An env value can hold a space: the env splits only where a space starts the next NAME=. A value
# with ` NAME=` text in it gives a second value of NAME, so every name keeps all its values.
ENV_SPLIT = re.compile(r"\s+(?=[A-Za-z_][A-Za-z0-9_]*=)")
ENV_TOKEN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.DOTALL)


def ps_lines(with_env: bool, pids: list[int] | None,
             refuse_on_error: bool) -> dict[int, tuple[int, str]]:
    """pid -> (ppid, command), of every process or only of `pids`."""
    which = ["-p", ",".join(map(str, pids))] if pids else ["-A"]
    cmd = ["ps", *(["eww"] if with_env else []), "-ww", *which, "-o", "pid=,ppid=,command="]
    try:
        run = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        if not refuse_on_error:
            return {}
        refuse(f"the process table could not be read ({type(e).__name__}), so the check could not run")
    if run.returncode != 0 and refuse_on_error:
        refuse(f"`ps -A` exited {run.returncode}, so the process check could not run")
    lines: dict[int, tuple[int, str]] = {}
    for line in run.stdout.splitlines():
        pid, ppid, command = (line.strip().split(None, 2) + ["", ""])[:3]
        if pid.isdigit() and ppid.isdigit():
            lines[int(pid)] = (int(ppid), command)
    return lines


Env = dict[str, list[str]]


def read_processes(pids: list[int] | None = None, refuse_on_error: bool = True
                   ) -> list[tuple[int, int, list[str], Env]]:
    """Every process (or only `pids`) as (pid, ppid, argv tokens, env). `ps eww` prints the
    environment after the argv, so a second read without `e` gives the argv alone; the env is what
    follows it. A process that changed between the reads is skipped: the next call sees it."""
    with_env = ps_lines(True, pids, refuse_on_error)
    plain = ps_lines(False, pids, refuse_on_error)
    procs = []
    for pid, (ppid, argv) in plain.items():
        _, full = with_env.get(pid, (0, ""))
        if not argv or not full.startswith(argv):
            continue
        rest = full[len(argv):]
        if rest and not rest[0].isspace():
            continue
        env: Env = {}
        for token in ENV_SPLIT.split(rest.strip()):
            m = ENV_TOKEN.match(token)
            if m:
                env.setdefault(m.group(1), []).append(m.group(2))
        procs.append((pid, ppid, argv.split(), env))
    return procs


def inside(path: str, root: str) -> bool:
    real = os.path.realpath(path)
    return real == root or real.startswith(root + os.sep)


def is_instance(env: Env, root: str) -> bool:
    names = ("HOME", "HAGE_HOME", *OPENCODE_FOLDERS)
    return any(v and inside(v, root) for n in names for v in env.get(n, []))


def descendants(procs: list[tuple[int, int, list[str], Env]],
                roots: set[int]) -> set[int]:
    children: dict[int, list[int]] = {}
    for pid, ppid, _, _ in procs:
        children.setdefault(ppid, []).append(pid)
    found: set[int] = set()
    todo = [r for r in roots if r > 1]
    while todo:
        for child in children.get(todo.pop(), []):
            if child not in found:
                found.add(child)
                todo.append(child)
    return found


OPENCODE_NAMES = ("opencode", "opencode-cli")


def names_opencode(argv: list[str]) -> bool:
    """The program is OpenCode. Wider than hage's `extensions/opencode/processes.py` `_program`: any
    split piece that ends in `/opencode` or `/opencode-cli` counts, so the check stays fail-closed."""
    if not argv:
        return False
    if os.path.basename(argv[0]) in OPENCODE_NAMES:
        return True
    if not argv[0].startswith("/"):
        return False
    # `ps` joins argv with spaces, so a path with a space (the desktop's) comes in pieces.
    for token in argv[1:]:
        if token.startswith(("-", "/")):
            return False
        if token.endswith(tuple("/" + name for name in OPENCODE_NAMES)):
            return True
    return False


def lsof(args: list[str]) -> str:
    """lsof exits 1 when it finds nothing."""
    try:
        run = subprocess.run(["lsof", "-nP", *args], capture_output=True, text=True,
                             errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        refuse(f"lsof failed ({type(e).__name__}), so the port check could not run")
    if run.returncode not in (0, 1):
        refuse(f"lsof exited {run.returncode}, so the port check could not run")
    return run.stdout


def port_of(end: str) -> int | None:
    port = end.rsplit(":", 1)[-1]
    return int(port) if port.isdigit() else None


def listen_ports(pids: list[int]) -> set[int]:
    if not pids:
        return set()
    out = lsof(["-a", "-iTCP", "-sTCP:LISTEN", "-p", ",".join(map(str, pids)), "-F", "n"])
    return {p for line in out.splitlines() if line.startswith("n")
            if (p := port_of(line[1:])) is not None}


def instance_sockets(pids: list[int]) -> tuple[set[int], set[int]]:
    """(local ports of the listening sockets, remote ports of the connected ones)."""
    listening: set[int] = set()
    remote: set[int] = set()
    if not pids:
        return listening, remote
    out = lsof(["-a", "-iTCP", "-p", ",".join(map(str, pids)), "-F", "nT"])
    name = ""
    for line in out.splitlines():
        if line.startswith("n"):
            name = line[1:]
            _, arrow, far = name.partition("->")
            if arrow and (port := port_of(far)) is not None:
                remote.add(port)
        elif line == "TST=LISTEN" and "->" not in name and (port := port_of(name)) is not None:
            listening.add(port)
    return listening, remote


def foreign_listener_of_default_port(instance_pids: set[int]) -> bool:
    out = lsof(["-iTCP:%d" % USER_SERVICE_PORT, "-sTCP:LISTEN", "-F", "p"])
    pids = {int(line[1:]) for line in out.splitlines() if line[1:].isdigit() and line[0] == "p"}
    return bool(pids - instance_pids)


def check_processes(root: str) -> None:
    """Refuse when a process of the instance can use the user's OpenCode folders or service."""
    root = os.path.realpath(root)
    procs = read_processes()
    # A process the daemon or web starts with a reduced env is still theirs; only an OpenCode one
    # is taken, so a short-lived helper child gives no false refusal.
    roots = (env_pid("HV_DAEMON_PID"), env_pid("HV_DAEMON_UP_PID"), env_pid("HV_WEB_PID"))
    started = descendants(procs, {p for p in roots if p is not None})
    ours = [(pid, env) for pid, _, argv, env in procs
            if is_instance(env, root) or (pid in started and names_opencode(argv))]
    for pid, env in ours:
        for var, default in OPENCODE_FOLDERS.items():
            folders = [f for f in env.get(var, []) if f] or [
                os.path.join(h, default) for h in env.get("HOME", []) if h]
            if not folders:
                refuse(f"process {pid} has neither {var} nor HOME, so its OpenCode folder is unknown")
            for folder in folders:
                if not inside(folder, root):
                    refuse(f"process {pid} uses {folder} for {var}, outside the instance {root}")
    instance_pids = [pid for pid, _ in ours]
    foreign_services = [pid for pid, _, argv, _ in procs if "serve" in argv
                        and "--service" in argv and pid not in instance_pids]
    service_ports = listen_ports(foreign_services)
    listening, remote = instance_sockets(instance_pids)
    used = listening & (service_ports | {USER_SERVICE_PORT})
    # The default port is in the ephemeral range: as a remote port it counts only when a
    # process outside the instance listens on it.
    if USER_SERVICE_PORT in remote and foreign_listener_of_default_port(set(instance_pids)):
        service_ports.add(USER_SERVICE_PORT)
    used |= remote & service_ports
    if used:
        refuse(f"a process of the instance uses port {min(used)} of the user's OpenCode service")


def main() -> None:
    if os.environ.get("HV_ROOT"):
        check_processes(os.environ["HV_ROOT"])
    if sys.argv[1:2] == ["processes"]:
        if not os.environ.get("HV_ROOT"):
            refuse("HV_ROOT is not set, so the process check could not run")
        return
    mode, sessions_file, asks_file, *rest = sys.argv[1:]
    sessions = load(sessions_file, "sessions")
    asks = load(asks_file, "asks")
    handles = foreign_handles(sessions)
    created = {r["sessionId"] for r in sessions if r.get("origin") == "created"}
    if mode == "cli":
        args = [a for a in rest if not a.startswith("-")]
        if rest and rest[0] in READ_VERBS:
            return
        allowed = store_read_sessions(sessions) if rest and rest[0] in STORE_READ_VERBS else set()
        for a in args:
            check_handle(a, handles, allowed)
        if rest and rest[0] in ASK_VERBS and len(args) > 1:
            check_ask(args[1], asks, sessions, created)
    else:
        method, params_json = rest
        if method in NEVER_RPC:
            refuse(f"{method} ends or moves a real terminal process")
        params = json.loads(params_json)
        if method in READ_RPC:
            return
        if method in STORE_READ_RPC and params.get("sessionId") in store_read_sessions(sessions):
            return
        if method in OWN_PROCESS_RPC:
            check_own_process(params.get("sessionId"), sessions, os.environ.get("HV_HOME"),
                              env_pid("HV_DAEMON_PID"))
            return
        for key in ("sessionId", "parentSessionId", "parent"):
            if isinstance(params.get(key), str):
                check_handle(params[key], handles)
        for sid in params.get("sessionIds") or []:
            check_handle(sid, handles)
        if method in ("ask.answer", "ask.handBack", "ask.show") and params.get("askId"):
            check_ask(params["askId"], asks, sessions, created)


if __name__ == "__main__":
    main()
