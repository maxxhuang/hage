#!/usr/bin/env python3
"""Refuse a vh call that names a session this instance did not create.

A test daemon recognizes only agent processes whose files are under its own HOME. A foreign row
can still appear, and it can be a real conversation. A call that drives it adds a second writer.
Usage:
  vh_guard.py cli <sessions.json> <asks.json> <arg>...   (`hage ls --json`, `hage pending --json`)
  vh_guard.py rpc <sessions.json> <asks.json> <method> <params-json>   (web `session.list`, `ask.pending`)
The rpc check and an ask check read the instance's HOME from HV_HOME and its daemon's pid from
HV_DAEMON_PID.
Exit 0 allows the call; exit 3 refuses it and says why on stderr.
"""

from __future__ import annotations

import json
import os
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


def check_handle(value: str, handles: dict[str, str]) -> None:
    v = value.lower()
    if len(v) < 3:
        return
    for handle, sid in handles.items():
        if handle == v or (handle.startswith(v) and (handle.startswith("s_") or "-" in handle)):
            refuse(f"{value!r} names {sid}, a session this instance did not create")


def process_home(pid: int) -> str | None:
    """The HOME of a process, from `ps eww`: its environment is printed after its argv."""
    try:
        out = subprocess.run(["ps", "eww", "-o", "command=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    homes = [t[len("HOME="):] for t in out.split() if t.startswith("HOME=")]
    return homes[-1] if homes else None


def runs_in_instance(row: dict, instance_home: str | None, daemon_pid: str | None) -> bool:
    # A chat hage drives is written by a child of its daemon, which runs with the instance's HOME.
    hage_driven = row.get("origin") == "created" and row.get("drives")
    pid = row.get("pid") or (int(daemon_pid) if hage_driven and daemon_pid else None)
    return bool(instance_home and pid and process_home(pid) == instance_home)


def check_own_process(session_id: str | None, sessions: list[dict], instance_home: str | None,
                      daemon_pid: str | None) -> None:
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
    if row and runs_in_instance(row, os.environ.get("HV_HOME"), os.environ.get("HV_DAEMON_PID")):
        return
    refuse(f"ask {ask_id} belongs to {sid}, a session this instance did not create")


def main() -> None:
    mode, sessions_file, asks_file, *rest = sys.argv[1:]
    sessions = load(sessions_file, "sessions")
    asks = load(asks_file, "asks")
    handles = foreign_handles(sessions)
    created = {r["sessionId"] for r in sessions if r.get("origin") == "created"}
    if mode == "cli":
        args = [a for a in rest if not a.startswith("-")]
        if rest and rest[0] in READ_VERBS:
            return
        for a in args:
            check_handle(a, handles)
        if rest and rest[0] in ASK_VERBS and len(args) > 1:
            check_ask(args[1], asks, sessions, created)
    else:
        method, params_json = rest
        if method in NEVER_RPC:
            refuse(f"{method} ends or moves a real terminal process")
        params = json.loads(params_json)
        if method in READ_RPC:
            return
        if method in OWN_PROCESS_RPC:
            check_own_process(params.get("sessionId"), sessions, os.environ.get("HV_HOME"),
                              os.environ.get("HV_DAEMON_PID"))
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
