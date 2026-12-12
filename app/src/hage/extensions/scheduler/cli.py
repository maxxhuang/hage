"""The `hage schedule` command (#714): its words, its output and its exit codes, over `Verbs`.
Exit 2 is a usage error, exit 1 a refusal (the text says why)."""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from hage.agent_api import MINUTE, UNIT_SECONDS, local_zone, wall_time
from hage.extension_api import CommandResult

from .verbs import INTERNAL, Refused, Verbs, action_text, when_text

USAGE = """usage: hage schedule <verb> [args] [--json]

  ls [--done | --all]                  schedules (active by default)
  show <schedule>                      one schedule, its next fire and its last run
  add (--prompt S | --message S | --new-session AGENT | --kept-session AGENT | --command CMD)
      --text T|--cwd D ...
      when: --at "YYYY-MM-DD HH:MM" | --every 1h | --cron "0 9 * * 1-5"
      options: --name N --zone Z --ends "YYYY-MM-DD HH:MM" --max-runs N
               --missed catch-up|skip --grace 30m --timeout 20m
               --new-session, --kept-session (--spawn AGENT is --new-session):
                 --model M --effort E --mode M --session-name N --fork S
                 --end forget|archive|leave (when the run succeeds, or the schedule ends)
               command: --cwd D --env KEY=VALUE (repeat)
  edit <schedule> [when, --name, --missed, --grace, --timeout, --text, --command, --cwd,
                   prompt or message: --session S; new or kept session: --agent, --model,
                   --effort, --mode, --fork S (empty clears), --end]
  rename <schedule> <name>
  delete <schedule>                    cancels a run in progress first, and says what stays
  pause <schedule> [--reason R]
  resume <schedule>
  run now <schedule>                   fire it once, now; refused while a run is in progress
  runs <schedule>                      its run history
  run <run-id> [--follow]              one run and its output; --follow waits for its end
  cancel <run-id>                      stop a run in progress; the text says what stays
  ask-cancel <session> <schedule>      ask the session's agent to cancel one of its own
                                       schedules (a session cron of claude); the session
                                       must be live and idle, and hage must drive it
  on | off                             the Schedules switch (human only)
  help                                 this text

A schedule is named by its name or its id. A session is named as `hage ls` names it."""

DURATION = re.compile(r"(\d+)([smhd])")
UNIT = UNIT_SECONDS
WALL = "%Y-%m-%d %H:%M"


class Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise Usage(message)

    def exit(self, status: int = 0, message: str | None = None) -> None:
        raise Usage(message or "")


def duration(text: str) -> int:
    """Seconds from `30s`, `20m`, `1h` or `2d`."""
    m = DURATION.fullmatch(text)
    if m is None:
        raise ValueError(f"{text!r}: a number and a unit, as 30m, 1h, 2d or 90s")
    return int(m[1]) * UNIT[m[2]]


def _parser() -> _Parser:
    top = _Parser(prog="hage schedule", add_help=False)
    sub = top.add_subparsers(dest="verb", parser_class=_Parser)

    def verb(name: str, *, json_out: bool = True) -> _Parser:
        p = sub.add_parser(name, add_help=False)
        if json_out:
            p.add_argument("--json", action="store_true")
        return p

    def when_args(p: _Parser) -> None:
        p.add_argument("--at")
        p.add_argument("--every", type=duration)
        p.add_argument("--cron")
        p.add_argument("--zone")
        p.add_argument("--ends")
        p.add_argument("--max-runs", type=int, dest="max_runs")

    p = verb("ls")
    p.add_argument("--done", action="store_true")
    p.add_argument("--all", action="store_true")
    verb("show").add_argument("schedule")

    p = verb("add")
    p.add_argument("--name")
    when_args(p)
    p.add_argument("--prompt")
    p.add_argument("--message")
    p.add_argument("--spawn")
    p.add_argument("--new-session", dest="new_session")
    p.add_argument("--kept-session", dest="kept_session")
    p.add_argument("--end", choices=("forget", "archive", "leave"))
    p.add_argument("--command")
    p.add_argument("--text")
    p.add_argument("--cwd")
    p.add_argument("--env", action="append", default=[])
    p.add_argument("--model")
    p.add_argument("--effort")
    p.add_argument("--mode")
    p.add_argument("--session-name", dest="session_name")
    p.add_argument("--fork")
    p.add_argument("--missed", choices=("catch-up", "skip"))
    p.add_argument("--grace", type=duration)
    p.add_argument("--timeout", type=duration)
    p.add_argument("--owner")

    p = verb("edit")
    p.add_argument("schedule")
    p.add_argument("--name")
    when_args(p)
    p.add_argument("--missed", choices=("catch-up", "skip"))
    p.add_argument("--grace", type=duration)
    p.add_argument("--timeout", type=duration)
    p.add_argument("--text")
    p.add_argument("--session")
    p.add_argument("--command")
    p.add_argument("--cwd")
    p.add_argument("--agent")
    p.add_argument("--model")
    p.add_argument("--effort")
    p.add_argument("--mode")
    p.add_argument("--fork")
    p.add_argument("--end", choices=("forget", "archive", "leave"))
    p.add_argument("--owner")

    p = verb("rename")
    p.add_argument("schedule")
    p.add_argument("name")
    verb("delete").add_argument("schedule")
    p = verb("pause")
    p.add_argument("schedule")
    p.add_argument("--reason")
    verb("resume").add_argument("schedule")
    p = verb("run")
    p.add_argument("first")
    p.add_argument("second", nargs="?")
    p.add_argument("--follow", action="store_true")
    verb("runs").add_argument("schedule")
    verb("cancel").add_argument("run_id")
    verb("new-kept").add_argument("schedule")
    p = verb("ask-cancel")
    p.add_argument("session")
    p.add_argument("schedule")
    verb("on", json_out=False)
    verb("off", json_out=False)
    return top


def _when(args: argparse.Namespace, zone: str | None) -> dict[str, Any] | None:
    """The `when` of an add or an edit. `zone` None leaves an edited schedule's zone as it is;
    a time given with --at is read in the machine's zone then. None when no flag is given."""
    kinds = [k for k in ("at", "every", "cron") if getattr(args, k) is not None]
    if len(kinds) > 1:
        raise Usage("one of --at, --every, --cron")
    where = zone or local_zone()
    extra = {
        k: v
        for k, v in (
            ("zone", zone),
            ("ends", wall_time(datetime.strptime(args.ends, WALL), where) if args.ends else None),
            ("maxRuns", args.max_runs),
        )
        if v is not None
    }
    if not kinds:
        return extra or None
    kind = kinds[0]
    if kind == "at":
        at = wall_time(datetime.strptime(args.at, WALL), where)
        return {"kind": "once", "at": at, "zone": where}
    if kind == "every":
        if args.every < MINUTE:
            raise ValueError("an interval is at least one minute")
        return {"kind": "interval", "every": args.every, **extra}
    return {"kind": "cron", "cron": args.cron, **extra}


def _missed(args: argparse.Namespace) -> dict[str, Any] | None:
    if args.missed is None and args.grace is None:
        return None
    policy = "skip" if args.missed == "skip" else "catchUp"
    return {"policy": policy, "grace": args.grace}


def _env(pairs: list[str]) -> dict[str, str]:
    out = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise Usage(f"--env takes KEY=VALUE, not {pair!r}")
        out[key] = value
    return out


def _add_spec(args: argparse.Namespace) -> dict[str, Any]:
    zone = args.zone or local_zone()
    session = args.spawn or args.new_session or args.kept_session
    chosen = [k for k in ("prompt", "message", "command") if getattr(args, k)]
    if session:
        chosen.append("session")
    if len(chosen) != 1:
        raise Usage(
            "add takes one of --prompt, --message, --new-session, --kept-session, --command"
        )
    when = _when(args, zone)
    if when is None or "kind" not in when:
        raise Usage("add needs one of --at, --every, --cron")
    if args.prompt or args.message or session:
        if not args.text:
            raise Usage("add needs --text")
    if args.end and not session:
        raise Usage("--end is for a new or kept session")
    if args.prompt:
        action = {
            "kind": "prompt",
            "session": args.prompt,
            "text": args.text,
            "model": args.model,
            "effort": args.effort,
            "mode": args.mode,
            "forkOf": args.fork,
        }
    elif args.message:
        action = {"kind": "message", "to": args.message, "text": args.text}
    elif session:
        if not args.cwd:
            raise Usage("add --new-session, --kept-session and --spawn need --cwd")
        action = {
            "kind": "prompt",
            "target": "kept" if args.kept_session else "new",
            "agent": session,
            "cwd": args.cwd,
            "text": args.text,
            "model": args.model,
            "effort": args.effort,
            "mode": args.mode,
            "sessionName": args.session_name,
            "forkOf": args.fork,
            "end": args.end or "forget",
        }
    else:
        if not args.cwd:
            raise Usage("add --command needs --cwd")
        action = {
            "kind": "command",
            "command": args.command,
            "cwd": args.cwd,
            "env": _env(args.env),
        }
    spec: dict[str, Any] = {"when": when, "action": action}
    spec.update({k: v for k, v in (("name", args.name), ("missed", _missed(args))) if v})
    if args.timeout is not None:
        spec["timeout"] = args.timeout
    if args.owner is not None:
        spec["owner"] = _owner(args.owner)
    return spec


def _owner(text: str) -> dict[str, Any]:
    """`global`, `task:<id>` or `session:<handle>` (#169)."""
    if text == "global":
        return {"kind": "global"}
    kind, _, handle = text.partition(":")
    if kind not in ("task", "session") or not handle:
        raise Usage("--owner is global, task:<id> or session:<handle>")
    return {"kind": kind, "id": handle}


def _edit_changes(args: argparse.Namespace) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    if (when := _when(args, args.zone)) is not None:
        changes["when"] = when
    for key in (
        "name",
        "text",
        "session",
        "command",
        "cwd",
        "agent",
        "model",
        "effort",
        "mode",
        "fork",
        "end",
    ):
        if getattr(args, key) is not None:
            changes[key] = getattr(args, key)
    if (missed := _missed(args)) is not None:
        changes["missed"] = missed
    if args.timeout is not None:
        changes["timeout"] = args.timeout
    if args.owner is not None:
        changes["owner"] = _owner(args.owner)
    if not changes:
        raise Usage("edit needs a change")
    return changes


def _local(t: float) -> str:
    return f"{datetime.fromtimestamp(t).astimezone():%Y-%m-%d %H:%M:%S %Z}"


def _at(t: float | None, zone: str) -> str:
    return "-" if t is None else f"{datetime.fromtimestamp(t, ZoneInfo(zone)):%Y-%m-%d %H:%M}"


def _line(s: dict[str, Any]) -> str:
    zone = s["when"]["zone"]
    return (
        f"{s['id']}  {s['name']}  [{s['state']}]  {when_text(s['when'])}  {action_text(s['action'])}"
        f"  next {_at(s['next'], zone)}"
    )


def _card(s: dict[str, Any]) -> str:
    zone = s["when"]["zone"]
    lines = [
        f"{s['name']}  ({s['id']})",
        f"  state    {s['state']}" + (f": {s['paused']['reason']}" if s["paused"] else ""),
        f"  when     {when_text(s['when'])}",
        f"  action   {action_text(s['action'])}",
        f"  next     {_at(s['next'], zone)}",
        f"  missed   {s['missed']['policy']}"
        + (f", grace {s['missed']['grace']} s" if s["missed"]["grace"] else ""),
        f"  owner    {s['owner']['kind']}" + (f" {s['owner']['id']}" if s["owner"]["id"] else ""),
    ]
    lines += [f"  env      {k}={v}" for k, v in (s["action"].get("env") or {}).items()]
    if s.get("lastRun"):
        r = s["lastRun"]
        lines.append(f"  last run {r['id']}  {r['state']}")
    if s.get("problem"):
        lines.append(f"  problem  {s['problem']['code']}  {s['problem']['text']}")
    return "\n".join(lines)


def _run_card(r: dict[str, Any]) -> str:
    lines = [
        f"{r['id']}  schedule {r['name']}  [{r['state']}]  trigger {r['trigger']}",
    ]
    for key in (
        "startedAt",
        "endedAt",
        "fireTime",
        "sessionId",
        "turnId",
        "exitCode",
        "error",
        "reason",
    ):
        if r.get(key) is not None:
            value = _local(r[key]) if key in ("startedAt", "endedAt", "fireTime") else r[key]
            lines.append(f"  {key}: {value}")
    lines += [f"  env: {k}={v}" for k, v in (r.get("action", {}).get("env") or {}).items()]
    if r.get("excerpt"):
        lines.append(f"  reply: {r['excerpt']}")
    if r.get("output") is not None:
        lines.append(f"  output:\n{r['output'].rstrip()}")
    return "\n".join(lines)


def _json(value: Any) -> CommandResult:
    return CommandResult(text=json.dumps(value, indent=1, default=str))


def _follow(
    verbs: Verbs, caller: str | None, run_id: str, cursor: Any, as_json: bool
) -> CommandResult:
    """One step of `run --follow` (#738): the output so far, streamed as the command writes it,
    then the run's card. `--json` prints nothing until the run ends, then the run as `run` gives it."""
    step = _call(verbs, caller, "follow", run=run_id, cursor=cursor)
    if not step["done"]:
        return CommandResult(text="" if as_json else step["text"], cursor=step["cursor"])
    if as_json:
        return _json(_call(verbs, caller, "run", run=run_id))
    text = step["text"]
    separator = "" if not text or text.endswith("\n") else "\n"
    return CommandResult(text=text + separator + _run_card(step["run"]))


def _call(verbs: Verbs, caller: str | None, method: str, **params: Any) -> Any:
    return verbs.call(method, {**params, "caller": caller}, INTERNAL)


def run_command(
    verbs: Verbs, argv: list[str], caller: str | None, cursor: Any = None
) -> CommandResult:
    if not argv or argv[0] in ("help", "-h", "--help"):
        return CommandResult(text=USAGE)
    try:
        args = _parser().parse_args(argv)
        return _dispatch(verbs, args, caller, cursor)
    except Usage as e:
        return CommandResult(text=f"{e}\n\n{USAGE}", exit=2)
    except (Refused, ValueError) as e:
        return CommandResult(text=str(e).splitlines()[0] if str(e) else "refused", exit=1)


def _dispatch(
    verbs: Verbs, args: argparse.Namespace, caller: str | None, cursor: Any = None
) -> CommandResult:
    as_json = getattr(args, "json", False)

    def out(value: Any, text: str) -> CommandResult:
        return _json(value) if as_json else CommandResult(text=text)

    if args.verb is None:
        return CommandResult(text=USAGE)
    if args.verb == "ls":
        which = "all" if args.all else "done" if args.done else "active"
        rows = _call(verbs, caller, "ls", which=which)
        if not rows:
            return out([], "no schedules")
        return out(rows, "\n".join(_line(s) for s in rows))
    if args.verb == "show":
        s = _call(verbs, caller, "show", schedule=args.schedule)
        return out(s, _card(s))
    if args.verb == "add":
        s = _call(verbs, caller, "add", spec=_add_spec(args))
        return out(s, _card(s))
    if args.verb == "edit":
        s = _call(verbs, caller, "edit", schedule=args.schedule, changes=_edit_changes(args))
        return out(s, _card(s))
    if args.verb == "rename":
        s = _call(verbs, caller, "rename", schedule=args.schedule, name=args.name)
        return out(s, _card(s))
    if args.verb == "delete":
        return CommandResult(text=_call(verbs, caller, "delete", schedule=args.schedule))
    if args.verb == "pause":
        s = _call(verbs, caller, "pause", schedule=args.schedule, reason=args.reason)
        return out(s, _card(s))
    if args.verb == "resume":
        s = _call(verbs, caller, "resume", schedule=args.schedule)
        return out(s, _card(s))
    if args.verb == "run":
        if args.first == "now":
            if not args.second:
                raise Usage("run now takes a schedule")
            r = _call(verbs, caller, "run-now", schedule=args.second)
            if r["state"] == "waiting":
                return out(r, f"run {r['id']} of schedule {r['name']} waits: {r['reason']}")
            return out(r, f"started run {r['id']} of schedule {r['name']}")
        if args.second is not None:
            raise Usage("run takes a run id, or now and a schedule")
        if args.follow:
            return _follow(verbs, caller, args.first, cursor, as_json)
        r = _call(verbs, caller, "run", run=args.first)
        return out(r, _run_card(r))
    if args.verb == "runs":
        rows = _call(verbs, caller, "runs", schedule=args.schedule)
        if not rows:
            return out([], "no runs")
        return out(rows, "\n".join(f"{r['id']}  {r['state']}  {r['trigger']}" for r in rows))
    if args.verb == "cancel":
        return CommandResult(text=_call(verbs, caller, "cancel", run=args.run_id))
    if args.verb == "new-kept":
        s = _call(verbs, caller, "new-kept", schedule=args.schedule)
        return out(s, _card(s))
    if args.verb == "ask-cancel":
        asked = _call(verbs, caller, "ask-cancel", session=args.session, schedule=args.schedule)
        return out(
            asked,
            f"Asked the agent of {asked['sessionId']} to cancel its schedule {asked['scheduleId']}."
            " The schedule ends when the agent's record shows the cancel.",
        )
    if args.verb in ("on", "off"):
        value = _call(verbs, caller, "on" if args.verb == "on" else "off")
        text = (
            "Schedules are on."
            if value["on"]
            else "Schedules are off: no new firing starts; a run in progress keeps going."
        )
        return CommandResult(text=text)
    raise Usage(f"no verb {args.verb!r}")
